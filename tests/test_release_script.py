"""Offline tests for scripts/release.py version bump and Homebrew Tap sync."""
from __future__ import annotations

import hashlib
import importlib.util
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile
import unittest

SCRIPT_PATH = Path(__file__).resolve().parents[1] / "scripts" / "release.py"
_spec = importlib.util.spec_from_file_location("linkget_release_script", SCRIPT_PATH)
assert _spec and _spec.loader
release = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(release)


class ReleaseScriptTests(unittest.TestCase):
    def test_read_and_write_semver(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            vfile = Path(tmp) / "version.py"
            vfile.write_text('"""Release version."""\nVERSION = "0.5.1"\n', encoding="utf-8")
            self.assertEqual(release.read_current_version(vfile), "0.5.1")
            release.write_version("0.5.2", vfile)
            self.assertEqual(release.read_current_version(vfile), "0.5.2")
            with self.assertRaises(SystemExit):
                release.parse_semver("0.5")

    def test_update_homebrew_tap_verifies_checksums_and_generates_formula(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            sdist_bytes = _build_fake_sdist(work, "0.5.2")
            pan_arm_bytes = b"arm64-pan-binary-tarball"
            pan_amd_bytes = b"amd64-pan-binary-tarball"
            sums_text = (
                f"{hashlib.sha256(sdist_bytes).hexdigest()}  linkget-0.5.2.tar.gz\n"
                f"{hashlib.sha256(pan_arm_bytes).hexdigest()}  linkget-pan-darwin-arm64.tar.gz\n"
                f"{hashlib.sha256(pan_amd_bytes).hexdigest()}  linkget-pan-darwin-amd64.tar.gz\n"
            )
            calls: list[list[str]] = []

            def fake_runner(cmd, cwd=release.ROOT, check=True, capture=False):
                calls.append(list(cmd))
                if cmd[:3] == ["gh", "release", "download"]:
                    dl_dir = Path(cmd[cmd.index("--dir") + 1])
                    (dl_dir / "linkget-0.5.2.tar.gz").write_bytes(sdist_bytes)
                    (dl_dir / "linkget-pan-darwin-arm64.tar.gz").write_bytes(pan_arm_bytes)
                    (dl_dir / "linkget-pan-darwin-amd64.tar.gz").write_bytes(pan_amd_bytes)
                    (dl_dir / "SHA256SUMS.txt").write_text(sums_text, encoding="utf-8")
                    return subprocess.CompletedProcess(cmd, 0, "", "")
                if cmd[:3] == ["gh", "repo", "clone"]:
                    tap_dir = Path(cmd[4])
                    (tap_dir / "Formula").mkdir(parents=True)
                    return subprocess.CompletedProcess(cmd, 0, "", "")
                if len(cmd) >= 2 and str(cmd[1]).endswith("make_formula.py"):
                    return subprocess.run(cmd, cwd=str(cwd), check=True, capture_output=True, text=True)
                if cmd[:2] == ["git", "status"]:
                    return subprocess.CompletedProcess(cmd, 0, " M Formula/linkget.rb\n", "")
                return subprocess.CompletedProcess(cmd, 0, "", "")

            release.update_homebrew_tap("0.5.2", dry_run=False, runner=fake_runner)
            git_commits = [c for c in calls if c[:2] == ["git", "commit"]]
            git_pushes = [c for c in calls if c[:2] == ["git", "push"]]
            self.assertEqual(git_commits, [["git", "commit", "-m", "linkget 0.5.2"]])
            self.assertEqual(git_pushes, [["git", "push", "origin", "HEAD"]])


def _build_fake_sdist(work: Path, version: str) -> bytes:
    archive_path = work / f"fake-{version}.tar.gz"
    pkg_dir = work / f"linkget-{version}"
    pkg_dir.mkdir()
    (pkg_dir / "PKG-INFO").write_text(f"Metadata-Version: 2.1\nName: linkget\nVersion: {version}\n", encoding="utf-8")
    with tarfile.open(archive_path, "w:gz") as tar:
        tar.add(pkg_dir / "PKG-INFO", arcname=f"linkget-{version}/PKG-INFO")
    return archive_path.read_bytes()


if __name__ == "__main__":
    unittest.main()
