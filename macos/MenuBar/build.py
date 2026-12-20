#!/usr/bin/env python3
"""Build an ad-hoc signed LinkGetMenuBar.app (LSUIElement menu-bar-only) without modifying /Applications."""
from __future__ import annotations

import argparse
from pathlib import Path
import plistlib
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parent
REPO_ROOT = ROOT.parent.parent
sys.path.insert(0, str(REPO_ROOT / "src"))
try:
    from linkget.version import VERSION
except Exception:
    VERSION = "1.0.0"


def _write_plist(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(plistlib.dumps(data))


def _run(cmd: list[str], *, cwd: Path | None = None) -> None:
    subprocess.run(cmd, cwd=cwd, stdout=sys.stderr, check=True)


def build_bundle(output_dir: Path) -> Path:
    output_dir = output_dir.expanduser().resolve()
    app_bundle = output_dir / "LinkGetMenuBar.app"
    if app_bundle.exists():
        raise ValueError(f"Output app bundle already exists (preserving it): {app_bundle}")

    _run(["swift", "build", "-c", "release"], cwd=ROOT)
    bin_dir_proc = subprocess.run(
        ["swift", "build", "-c", "release", "--show-bin-path"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    )
    binary_src = Path(bin_dir_proc.stdout.strip()) / "LinkGetMenuBar"
    if not binary_src.is_file():
        raise FileNotFoundError(f"Release binary not found after swift build: {binary_src}")

    macos_dir = app_bundle / "Contents" / "MacOS"
    macos_dir.mkdir(parents=True, exist_ok=False)
    binary_dst = macos_dir / "LinkGetMenuBar"
    shutil.copy2(binary_src, binary_dst)
    binary_dst.chmod(0o755)

    info_plist = {
        "CFBundleDevelopmentRegion": "en",
        "CFBundleDisplayName": "LinkGet Menu Bar",
        "CFBundleExecutable": "LinkGetMenuBar",
        "CFBundleIdentifier": "com.popcorn.linkget.menubar",
        "CFBundleInfoDictionaryVersion": "6.0",
        "CFBundleName": "LinkGetMenuBar",
        "CFBundlePackageType": "APPL",
        "CFBundleShortVersionString": VERSION,
        "CFBundleVersion": "1",
        "LSMinimumSystemVersion": "13.0",
        "LSUIElement": True,
        "NSHighResolutionCapable": True,
    }
    _write_plist(app_bundle / "Contents" / "Info.plist", info_plist)

    _run(["/usr/bin/codesign", "--force", "--sign", "-", str(app_bundle)])
    _run(["/usr/bin/codesign", "--verify", "--deep", "--strict", str(app_bundle)])
    return app_bundle


def main() -> None:
    parser = argparse.ArgumentParser(description="Build ad-hoc signed LinkGetMenuBar.app into an empty output folder.")
    parser.add_argument("output", type=Path, help="Output directory where LinkGetMenuBar.app will be created.")
    args = parser.parse_args()
    app_path = build_bundle(args.output)
    print(app_path)


if __name__ == "__main__":
    main()
