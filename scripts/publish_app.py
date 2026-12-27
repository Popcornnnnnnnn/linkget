#!/usr/bin/env python3
"""Publish a release from the maintainer's Mac: add the signed, notarized LinkGet.app to the draft made by release.yml.

Usage: scripts/publish_app.py NOTES.md   (run it again after a failure; finished work is reused)
"""
import hashlib
import json
import os
from pathlib import Path
import plistlib
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from linkget.commands_onboarding import RELEASE_APP_SIGNER, RELEASE_APP_ZIP, RELEASE_TEAM_ID  # noqa: E402
from linkget.version import VERSION  # noqa: E402

REPO = "Popcornnnnnnnn/linkget"
TAG = f"v{VERSION}"
APP_FILES = (RELEASE_APP_ZIP, "LinkGet-macOS-arm64.dmg", "appcast.xml")
CI_FILES = (f"linkget-{VERSION}-py3-none-any.whl", f"linkget-{VERSION}.tar.gz",
            *(f"linkget-pan-{target}.tar.gz" for target in ("darwin-arm64", "darwin-amd64", "linux-amd64")))
SUMS = "SHA256SUMS.txt"


def run(*command, **kwargs):
    return subprocess.run([str(part) for part in command], check=True, cwd=ROOT, **kwargs)


def output(*command):
    return run(*command, capture_output=True, text=True).stdout.strip()


def api(path, *options):
    text = output("gh", "api", path if path.startswith("https://") else f"repos/{REPO}/{path}", *options)
    return json.loads(text) if text else None


def write(path, text):
    """Never leave half a file behind for the next run."""
    temporary = path.with_suffix(".tmp")
    temporary.write_text(text)
    temporary.replace(path)


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def check_tag():
    """The local commit, the local tag and the tag on GitHub must be the same code."""
    head = output("git", "rev-parse", "HEAD")
    if output("git", "rev-parse", f"{TAG}^{{commit}}") != head or api(f"commits/{TAG}")["sha"] != head:
        raise SystemExit(f"HEAD is not {TAG} on GitHub.")
    return head


def find_draft(head):
    """The only release for this tag must be the draft that GitHub built from this commit."""
    found = [item for page in api("releases?per_page=100", "--paginate", "--slurp") for item in page if item["tag_name"] == TAG]
    if len(found) != 1 or not found[0]["draft"] or found[0]["prerelease"] or head not in (found[0]["body"] or ""):
        raise SystemExit(f"Expected one draft release for {TAG} built from {head}, found {[(item['id'], item['draft']) for item in found]}.")
    return found[0]["id"]


def read_draft(release):
    """Return the draft's files by name. Everything below uses this one release ID."""
    data = api(f"releases/{release}")
    if not data["draft"] or data["tag_name"] != TAG:
        raise SystemExit(f"Release {release} is no longer the draft for {TAG}.")
    return {item["name"]: item for item in data["assets"]}


def ci_checksums(out, assets):
    """Download the files built by GitHub and check them against the list GitHub made."""
    unexpected = set(assets) - {*CI_FILES, *APP_FILES, SUMS}
    if unexpected or not set(CI_FILES) <= set(assets):
        raise SystemExit(f"The draft must hold {sorted(CI_FILES)}; it holds {sorted(assets)}.")
    listing = out / "ci-SHA256SUMS.txt"
    if not listing.is_file():
        write(listing, output("gh", "api", assets[SUMS]["url"], "-H", "Accept: application/octet-stream"))
    expected = {name: digest for digest, name in (line.split() for line in listing.read_text().splitlines())}
    for name in CI_FILES:
        if assets[name]["digest"] != f"sha256:{expected.get(name)}":
            raise SystemExit(f"{name} does not match the checksum from GitHub Actions.")
    return {name: expected[name] for name in CI_FILES}


def build(out):
    """Build, sign and notarize once, then check the result the way users' Macs do. Returns the checksums."""
    done = out / "built.json"
    if not done.is_file() or any(not (out / name).is_file() or sha256(out / name) != digest
                                 for name, digest in json.loads(done.read_text()).items()):
        identities = output("security", "find-identity", "-v", "-p", "codesigning")
        match = re.search(rf'([0-9A-F]{{40}}) "Developer ID Application: .*\({RELEASE_TEAM_ID}\)"', identities)
        if not match:
            raise SystemExit(f"No Developer ID Application certificate for team {RELEASE_TEAM_ID}.")
        shutil.rmtree(out / "LinkGet.app", ignore_errors=True)  # left by a build that stopped halfway
        for name in APP_FILES:
            (out / name).unlink(missing_ok=True)
        run("swift", "test", "--package-path", "macos/MenuBar")
        run(sys.executable, "macos/MenuBar/build.py", out, "--arch", "arm64", "--with-pan", "--dmg", "--zip", "--identity",
            match[1], "--notary-profile", os.environ.get("LINKGET_NOTARY_PROFILE", "port-tools-notary"))
        run(sys.executable, "macos/MenuBar/appcast.py", "macos/MenuBar/.build/artifacts/menubar/Sparkle/bin",
            out / APP_FILES[1], out / "LinkGet.app/Contents/Info.plist", out / "appcast.xml")
        write(done, json.dumps({name: sha256(out / name) for name in APP_FILES}))
    with tempfile.TemporaryDirectory() as tmp:
        run("/usr/bin/ditto", "-x", "-k", out / RELEASE_APP_ZIP, tmp)
        app = Path(tmp) / "LinkGet.app"
        run("/usr/bin/codesign", "--verify", "--deep", "--strict", "-R", RELEASE_APP_SIGNER, app)
        run("/usr/bin/xcrun", "stapler", "validate", app)
        version = plistlib.loads((app / "Contents" / "Info.plist").read_bytes())["CFBundleShortVersionString"]
        if version != VERSION:
            raise SystemExit(f"The built app is version {version}, not {VERSION}.")
    run("/usr/bin/xcrun", "stapler", "validate", out / APP_FILES[1])
    return json.loads(done.read_text())


def upload(release, path):
    current = read_draft(release).get(path.name)
    if current and current["digest"] == f"sha256:{sha256(path)}":
        return
    if current:
        api(f"releases/assets/{current['id']}", "-X", "DELETE")
    api(f"https://uploads.github.com/repos/{REPO}/releases/{release}/assets?name={path.name}",
        "-X", "POST", "-H", "Content-Type: application/octet-stream", "--input", path)


def main(notes):
    if output("git", "status", "--porcelain"):
        raise SystemExit("Commit all changes before publishing.")
    head = check_tag()
    release = find_draft(head)
    out = ROOT / "dist" / f"release-{VERSION}-{release}-{head[:12]}"
    out.mkdir(parents=True, exist_ok=True)
    checksums = ci_checksums(out, read_draft(release))
    checksums.update(build(out))
    write(out / SUMS, "".join(f"{digest}  {name}\n" for name, digest in sorted(checksums.items())))
    for name in (*APP_FILES, SUMS):
        upload(release, out / name)

    checksums[SUMS] = sha256(out / SUMS)
    if check_tag() != head or find_draft(head) != release:
        raise SystemExit("The tag or the draft changed while this ran; nothing was published.")
    published = {name: item["digest"].removeprefix("sha256:") for name, item in read_draft(release).items()}
    if published != checksums:
        raise SystemExit(f"The draft does not match the local files, so it was not published: {published}")
    api(f"releases/{release}", "-X", "PATCH", "-F", "draft=false", "-f", "make_latest=true",
        "-f", f"name=LinkGet {TAG}", "-f", f"body={notes}")
    print(f"Published {TAG}: https://github.com/{REPO}/releases/tag/{TAG}")


if __name__ == "__main__":
    if len(sys.argv) != 2 or not Path(sys.argv[1]).read_text().strip():
        raise SystemExit(__doc__)
    main(Path(sys.argv[1]).read_text())
