#!/usr/bin/env python3
"""End-to-end LinkGet release helper: bump version, verify, tag/push, wait for CI draft,
notarize & publish LinkGet.app, and sync Popcornnnnnnnn/homebrew-tap Formula/linkget.rb.

Usage:
  scripts/release.py 0.5.2 --notes-file /tmp/notes.md --dry-run
  scripts/release.py 0.5.2 --notes-file /tmp/notes.md --push --publish --update-tap
  scripts/release.py --update-tap-only 0.5.2
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
VERSION_FILE = ROOT / "src" / "linkget" / "version.py"
REPO = "Popcornnnnnnnn/linkget"
TAP_REPO = "Popcornnnnnnnn/homebrew-tap"
SEMVER_RE = re.compile(r"^\d+\.\d+\.\d+$")


def run(cmd: list[str], *, cwd: Path = ROOT, check: bool = True, capture: bool = False) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [str(part) for part in cmd],
        cwd=str(cwd),
        check=check,
        capture_output=capture,
        text=True,
    )


def output(cmd: list[str], *, cwd: Path = ROOT) -> str:
    return run(cmd, cwd=cwd, capture=True).stdout.strip()


def read_current_version(version_file: Path = VERSION_FILE) -> str:
    match = re.search(r'^VERSION\s*=\s*"([^"]+)"', version_file.read_text(encoding="utf-8"), re.M)
    if not match:
        raise SystemExit(f"Could not parse VERSION from {version_file}")
    return match.group(1)


def parse_semver(ver: str) -> tuple[int, int, int]:
    if not SEMVER_RE.fullmatch(ver):
        raise SystemExit(f"Version must be X.Y.Z (got {ver!r}).")
    a, b, c = ver.split(".")
    return (int(a), int(b), int(c))


def write_version(new_version: str, version_file: Path = VERSION_FILE) -> None:
    parse_semver(new_version)
    text = version_file.read_text(encoding="utf-8")
    updated, count = re.subn(
        r'^(VERSION\s*=\s*")[^"]+(")',
        rf"\g<1>{new_version}\2",
        text,
        count=1,
        flags=re.M,
    )
    if count != 1:
        raise SystemExit(f"Could not update VERSION in {version_file}")
    version_file.write_text(updated, encoding="utf-8")


def wait_for_draft_release(tag: str, head_sha: str, *, timeout_seconds: int = 900, poll_interval: int = 15) -> int:
    """Wait until release.yml creates the draft release for `tag` with all CI artifacts."""
    version = tag.lstrip("v")
    expected = {
        f"linkget-{version}-py3-none-any.whl",
        f"linkget-{version}.tar.gz",
        "linkget-pan-darwin-arm64.tar.gz",
        "linkget-pan-darwin-amd64.tar.gz",
        "linkget-pan-linux-amd64.tar.gz",
        "SHA256SUMS.txt",
    }
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        raw = output(["gh", "api", f"repos/{REPO}/releases?per_page=100", "--paginate", "--slurp"])
        releases = [item for page in json.loads(raw) for item in page]
        matches = [r for r in releases if r.get("tag_name") == tag and r.get("draft")]
        if len(matches) == 1:
            rel = matches[0]
            body = rel.get("body") or ""
            assets = {a["name"] for a in rel.get("assets") or []}
            if head_sha in body and expected <= assets:
                return int(rel["id"])
        print(f"Waiting for CI draft release {tag} ({head_sha[:12]})...", file=sys.stderr)
        time.sleep(poll_interval)
    raise SystemExit(f"Timed out waiting for draft release {tag} built from {head_sha}.")


def update_homebrew_tap(
    version: str,
    *,
    tap_repo: str = TAP_REPO,
    dry_run: bool = False,
    runner=run,
) -> Path | None:
    """Download published release artifacts, verify SHA256SUMS, regenerate Formula/linkget.rb, and push to tap."""
    parse_semver(version)
    tag = f"v{version}"
    sdist_name = f"linkget-{version}.tar.gz"
    pan_arm = "linkget-pan-darwin-arm64.tar.gz"
    pan_amd = "linkget-pan-darwin-amd64.tar.gz"
    sums_name = "SHA256SUMS.txt"
    release_url = f"https://github.com/{REPO}/releases/download/{tag}/{sdist_name}"

    with tempfile.TemporaryDirectory(prefix=f"linkget-tap-{version}-") as tmp:
        work = Path(tmp)
        dl_dir = work / "assets"
        dl_dir.mkdir()
        runner(
            [
                "gh",
                "release",
                "download",
                tag,
                "--repo",
                REPO,
                "--dir",
                str(dl_dir),
                "--pattern",
                sdist_name,
                "--pattern",
                pan_arm,
                "--pattern",
                pan_amd,
                "--pattern",
                sums_name,
            ]
        )
        sums_map = {}
        for line in (dl_dir / sums_name).read_text(encoding="utf-8").splitlines():
            parts = line.split()
            if len(parts) == 2:
                sums_map[parts[1]] = parts[0]
        for fname in (sdist_name, pan_arm, pan_amd):
            actual = hashlib.sha256((dl_dir / fname).read_bytes()).hexdigest()
            if sums_map.get(fname) != actual:
                raise SystemExit(f"Checksum mismatch for {fname}: expected {sums_map.get(fname)}, got {actual}")

        tap_dir = work / "homebrew-tap"
        runner(["gh", "repo", "clone", tap_repo, str(tap_dir), "--", "--depth", "1"])
        formula_out = tap_dir / "Formula" / "linkget.rb"
        runner(
            [
                sys.executable,
                str(ROOT / "scripts" / "make_formula.py"),
                str(dl_dir / sdist_name),
                "--url",
                release_url,
                "--pan-arm64",
                str(dl_dir / pan_arm),
                "--pan-amd64",
                str(dl_dir / pan_amd),
                "--output",
                str(formula_out),
            ]
        )
        formula_text = formula_out.read_text(encoding="utf-8")
        if f'version "{version}"' not in formula_text:
            raise SystemExit(
                f"Generated Formula/linkget.rb does not match requested version {version}; aborting tap update."
            )
        diff = runner(["git", "status", "--porcelain"], cwd=tap_dir, capture=True).stdout.strip()
        if not diff:
            print(f"Homebrew tap Formula/linkget.rb already up to date for {version}.")
            return formula_out
        if dry_run:
            print(f"[dry-run] Generated Formula/linkget.rb for {version}; not pushing to {tap_repo}.")
            return formula_out
        runner(["git", "add", "Formula/linkget.rb"], cwd=tap_dir)
        runner(["git", "commit", "-m", f"linkget {version}"], cwd=tap_dir)
        runner(["git", "push", "origin", "HEAD"], cwd=tap_dir)
        print(f"Updated {tap_repo} Formula/linkget.rb to {version}.")
        return formula_out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Versioned release & Homebrew Tap publisher for LinkGet.")
    parser.add_argument("version", nargs="?", help="New semantic version (X.Y.Z)")
    parser.add_argument("--notes-file", type=Path, default=None, help="Release notes markdown file (required with --publish)")
    parser.add_argument("--dry-run", action="store_true", help="Print planned actions without mutating git or remote repos")
    parser.add_argument("--skip-tests", action="store_true", help="Skip local Python/consistency/Swift test gates")
    parser.add_argument("--push", action="store_true", help="Push release commit and vX.Y.Z tag to origin")
    parser.add_argument("--publish", action="store_true", help="Wait for CI draft release and run scripts/publish_app.py")
    parser.add_argument("--update-tap", action="store_true", help="Regenerate and push Formula/linkget.rb to Popcornnnnnnnn/homebrew-tap")
    parser.add_argument("--update-tap-only", metavar="VERSION", default=None, help="Only sync Homebrew Tap for an already-published version")
    args = parser.parse_args(argv)

    if args.update_tap_only:
        update_homebrew_tap(args.update_tap_only, dry_run=bool(args.dry_run))
        return 0

    if not args.version:
        parser.error("Provide a version X.Y.Z or --update-tap-only VERSION.")
    new_ver = args.version.strip().lstrip("vV")
    current_ver = read_current_version()
    if parse_semver(new_ver) <= parse_semver(current_ver):
        raise SystemExit(f"New version {new_ver} must be greater than current version {current_ver}.")
    if args.publish and not args.push:
        raise SystemExit("--publish requires --push so the new tag is pushed to GitHub Actions first.")
    if args.publish and (args.notes_file is None or not args.notes_file.is_file()):
        raise SystemExit("--publish requires an existing --notes-file.")

    tag = f"v{new_ver}"
    if output(["git", "tag", "-l", tag]):
        raise SystemExit(f"Tag {tag} already exists locally.")

    if args.dry_run:
        print(
            json.dumps(
                {
                    "dry_run": True,
                    "current_version": current_ver,
                    "new_version": new_ver,
                    "tag": tag,
                    "steps": [
                        f"Update src/linkget/version.py -> {new_ver}",
                        "Run consistency, Python offline tests, and Swift tests" if not args.skip_tests else "Skip tests",
                        f"Commit & tag {tag}",
                        f"Push branch + {tag}" if args.push else "Local commit/tag only (pass --push)",
                        f"Wait for CI draft and run scripts/publish_app.py" if args.publish else "Skip publish (pass --publish)",
                        f"Update {TAP_REPO} Formula/linkget.rb" if args.update_tap else "Skip Homebrew tap update (pass --update-tap)",
                    ],
                },
                indent=2,
            )
        )
        return 0

    if output(["git", "status", "--porcelain"]):
        raise SystemExit("Working tree is not clean; commit or stash changes before running scripts/release.py.")

    original_version_text = VERSION_FILE.read_text(encoding="utf-8")
    write_version(new_ver)
    try:
        if not args.skip_tests:
            run([sys.executable, str(ROOT / "scripts" / "check_consistency.py")])
            env = dict(__import__("os").environ)
            env["PYTHONPATH"] = str(ROOT / "src")
            subprocess.run(
                [sys.executable, "-m", "unittest", "discover", "-s", "tests", "-q"],
                cwd=str(ROOT),
                env=env,
                stdin=subprocess.DEVNULL,
                check=True,
            )
            if sys.platform == "darwin":
                run(["swift", "test", "--package-path", "macos/MenuBar"])
    except BaseException:
        VERSION_FILE.write_text(original_version_text, encoding="utf-8")
        raise

    run(["git", "add", "src/linkget/version.py"])
    run(["git", "commit", "-m", f"Release LinkGet {tag}"])
    run(["git", "tag", "-a", tag, "-m", f"LinkGet {tag}"])
    head_sha = output(["git", "rev-parse", "HEAD"])
    print(f"Created commit {head_sha[:12]} and tag {tag}.")

    if args.push:
        branch = output(["git", "rev-parse", "--abbrev-ref", "HEAD"])
        run(["git", "push", "origin", branch])
        run(["git", "push", "origin", tag])

    if args.publish:
        wait_for_draft_release(tag, head_sha)
        run([sys.executable, str(ROOT / "scripts" / "publish_app.py"), str(args.notes_file)])

    if args.update_tap:
        update_homebrew_tap(new_ver)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
