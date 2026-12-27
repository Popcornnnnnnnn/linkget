#!/usr/bin/env python3
"""Build LinkGet.app (LSUIElement dual-form menu bar + workspace app) and optional DMG/ZIP. Signs ad hoc, or for
distribution with --identity and --notary-profile."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import platform
import plistlib
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parent
REPO_ROOT = ROOT.parent.parent
MINIMUM_MACOS = "13.0"
sys.path.insert(0, str(REPO_ROOT / "src"))
try:
    from linkget.version import VERSION
except Exception:
    VERSION = "1.0.0"


ICON_GENERATOR_SWIFT = r"""
import AppKit
import CoreGraphics
import Foundation

guard CommandLine.arguments.count == 2 else {
    fputs("Usage: icon_gen <output_1024_png>\n", stderr)
    exit(1)
}

let outPath = CommandLine.arguments[1]
let size: CGFloat = 1024
guard let ctx = CGContext(
    data: nil,
    width: Int(size),
    height: Int(size),
    bitsPerComponent: 8,
    bytesPerRow: 0,
    space: CGColorSpaceCreateDeviceRGB(),
    bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue
) else {
    exit(2)
}

ctx.setAllowsAntialiasing(true)
ctx.setShouldAntialias(true)

// macOS squircle-inspired rounded container inset for proper Dock/Finder visual scale
let inset: CGFloat = 92
let cardRect = CGRect(x: inset, y: inset, width: size - inset * 2, height: size - inset * 2)
let radius: CGFloat = 196
let cardPath = CGPath(roundedRect: cardRect, cornerWidth: radius, cornerHeight: radius, transform: nil)

// Black tile. The hairline keeps its edge visible on a dark Dock.
ctx.addPath(cardPath)
ctx.setFillColor(CGColor(srgbRed: 10/255, green: 10/255, blue: 10/255, alpha: 1))
ctx.fillPath()
let hairline: CGFloat = 8
ctx.addPath(CGPath(
    roundedRect: cardRect.insetBy(dx: hairline / 2, dy: hairline / 2),
    cornerWidth: radius - hairline / 2, cornerHeight: radius - hairline / 2, transform: nil))
ctx.setStrokeColor(CGColor(srgbRed: 1, green: 1, blue: 1, alpha: 0.16))
ctx.setLineWidth(hairline)
ctx.strokePath()

// White download arrow on a 64-unit grid, the same drawing as site/assets/favicon.svg
ctx.translateBy(x: cardRect.minX, y: cardRect.maxY)
ctx.scaleBy(x: cardRect.width / 64, y: -cardRect.height / 64)
ctx.setStrokeColor(CGColor(srgbRed: 1, green: 1, blue: 1, alpha: 1))
ctx.setLineWidth(5)
ctx.setLineCap(.round)
ctx.setLineJoin(.round)
ctx.move(to: CGPoint(x: 32, y: 16.5))
ctx.addLine(to: CGPoint(x: 32, y: 37))
ctx.move(to: CGPoint(x: 22.5, y: 28.5))
ctx.addLine(to: CGPoint(x: 32, y: 38))
ctx.addLine(to: CGPoint(x: 41.5, y: 28.5))
ctx.move(to: CGPoint(x: 21, y: 47.5))
ctx.addLine(to: CGPoint(x: 43, y: 47.5))
ctx.strokePath()

guard let cgImage = ctx.makeImage() else { exit(3) }
let rep = NSBitmapImageRep(cgImage: cgImage)
guard let pngData = rep.representation(using: .png, properties: [:]) else { exit(4) }
try pngData.write(to: URL(fileURLWithPath: outPath), options: .atomic)
"""


def _write_plist(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(plistlib.dumps(data))


def _run(cmd: list[str], *, cwd: Path | None = None) -> None:
    subprocess.run(cmd, cwd=cwd, stdout=sys.stderr, check=True)


USAGE_DESCRIPTIONS = {
    "NSAppleEventsUsageDescription": (
        "LinkGet saves your downloads to Photos and, when you choose browser reading, reads pages in your browser.",
        "LinkGet 需要把下载内容保存到“照片”；选择浏览器读取时，也会读取浏览器中的页面。"),
    "NSPhotoLibraryUsageDescription": (
        "LinkGet checks that your downloads were saved to Photos and avoids duplicates.",
        "LinkGet 需要确认下载内容已存入“照片”，并避免重复导入。"),
}


def _git_short_commit() -> str:
    try:
        proc = subprocess.run(
            ["git", "-C", str(REPO_ROOT), "rev-parse", "--short=12", "HEAD"],
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode == 0:
            sha = proc.stdout.strip()
            if sha:
                return sha
    except OSError:
        pass
    return "unknown"


def _codesign(path: Path, identity: str | None, *, entitlements: Path | None = None) -> None:
    command = ["/usr/bin/codesign", "--force", "--sign", identity or "-"]
    if identity:
        command += ["--options", "runtime", "--timestamp"]
        if entitlements:
            command += ["--entitlements", str(entitlements)]
    _run([*command, str(path)])


def _notarize(path: Path, profile: str) -> None:
    result = subprocess.run(
        ["/usr/bin/xcrun", "notarytool", "submit", str(path), "--keychain-profile", profile, "--wait", "--output-format", "json"],
        capture_output=True, text=True, check=False)
    report = json.loads(result.stdout or "{}")
    if report.get("status") != "Accepted":
        if report.get("id"):
            _run(["/usr/bin/xcrun", "notarytool", "log", report["id"], "--keychain-profile", profile])
        raise RuntimeError(f"Apple did not notarize {path.name}: {report.get('status') or result.stderr.strip()}")


def _staple(path: Path) -> None:
    _run(["/usr/bin/xcrun", "stapler", "staple", str(path)])
    _run(["/usr/bin/xcrun", "stapler", "validate", str(path)])


def generate_app_icon(destination_icns: Path) -> None:
    """Programmatically synthesize a Linear-grade Obsidian+Indigo .icns icon via CoreGraphics + iconutil."""
    with tempfile.TemporaryDirectory(prefix="linkget-icon-") as tmp:
        tmp_dir = Path(tmp)
        script_path = tmp_dir / "icon_gen.swift"
        master_png = tmp_dir / "icon_1024.png"
        iconset_dir = tmp_dir / "AppIcon.iconset"
        iconset_dir.mkdir(parents=True, exist_ok=True)

        script_path.write_text(ICON_GENERATOR_SWIFT, encoding="utf-8")
        _run(["/usr/bin/swift", str(script_path), str(master_png)])

        icon_specs = [
            ("icon_16x16.png", 16),
            ("icon_16x16@2x.png", 32),
            ("icon_32x32.png", 32),
            ("icon_32x32@2x.png", 64),
            ("icon_128x128.png", 128),
            ("icon_128x128@2x.png", 256),
            ("icon_256x256.png", 256),
            ("icon_256x256@2x.png", 512),
            ("icon_512x512.png", 512),
            ("icon_512x512@2x.png", 1024),
        ]
        for filename, px in icon_specs:
            target = iconset_dir / filename
            if px == 1024:
                shutil.copy2(master_png, target)
            else:
                _run(["/usr/bin/sips", "-z", str(px), str(px), str(master_png), "--out", str(target)])

        destination_icns.parent.mkdir(parents=True, exist_ok=True)
        _run(["/usr/bin/iconutil", "-c", "icns", str(iconset_dir), "-o", str(destination_icns)])


def build_bundle(
    output_dir: Path,
    *,
    create_dmg: bool = False,
    create_zip: bool = False,
    bundle_pan: Path | None = None,
    with_pan: bool = False,
    arch: str | None = None,
    identity: str | None = None,
    notary_profile: str | None = None,
) -> Path:
    output_dir = output_dir.expanduser().resolve()
    app_bundle = output_dir / "LinkGet.app"
    if app_bundle.exists():
        raise ValueError(f"Output app bundle already exists (preserving it): {app_bundle}")

    # `swift build` records the minimum macOS as the SDK. macOS then treats the app as an old one and draws
    # small window buttons and old controls, so record the SDK that really built it.
    sdk = subprocess.run(["/usr/bin/xcrun", "--sdk", "macosx", "--show-sdk-version"],
                         capture_output=True, text=True, check=True).stdout.strip()
    swift_cmd = ["swift", "build", "-c", "release"]
    for flag in ("-rpath", "@executable_path/../Frameworks", "-platform_version", "macos", MINIMUM_MACOS, sdk):
        swift_cmd += ["-Xlinker", flag]
    if arch == "universal":
        swift_cmd.extend(["--arch", "arm64", "--arch", "x86_64"])
    elif arch in ("arm64", "x86_64"):
        swift_cmd.extend(["--arch", arch])

    _run(swift_cmd, cwd=ROOT)
    bin_dir_proc = subprocess.run(
        [*swift_cmd, "--show-bin-path"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    )
    binary_src = Path(bin_dir_proc.stdout.strip()) / "LinkGetMenuBar"
    if not binary_src.is_file():
        raise FileNotFoundError(f"Release binary not found after swift build: {binary_src}")

    recorded = subprocess.run(["/usr/bin/xcrun", "vtool", "-show-build", str(binary_src)],
                              capture_output=True, text=True, check=True).stdout
    if f"sdk {sdk}" not in recorded:
        raise RuntimeError(f"The app does not record SDK {sdk}:\n{recorded}")

    macos_dir = app_bundle / "Contents" / "MacOS"
    resources_dir = app_bundle / "Contents" / "Resources"
    macos_dir.mkdir(parents=True, exist_ok=False)
    resources_dir.mkdir(parents=True, exist_ok=True)

    binary_dst = macos_dir / "LinkGetMenuBar"
    shutil.copy2(binary_src, binary_dst)
    binary_dst.chmod(0o755)

    # Optionally bundle precompiled (or freshly built) Go `linkget-pan` inside Resources/bin/
    pan_dst = resources_dir / "bin" / "linkget-pan"
    if bundle_pan is not None:
        pan_src = bundle_pan.expanduser().resolve()
        if not pan_src.is_file():
            raise FileNotFoundError(f"Requested --bundle-pan binary not found: {pan_src}")
        pan_dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(pan_src, pan_dst)
        pan_dst.chmod(0o755)
    elif with_pan:
        pan_src_dir = REPO_ROOT / "pan-engine"
        if not (pan_src_dir / "go.mod").is_file():
            raise FileNotFoundError(f"pan-engine/go.mod not found under {pan_src_dir}")
        go_bin = shutil.which("go")
        if not go_bin:
            raise FileNotFoundError("go toolchain not found in PATH for --with-pan")
        pan_dst.parent.mkdir(parents=True, exist_ok=True)
        go_build_args = [
            go_bin,
            "build",
            "-tags",
            "nowebtorrent,purego_utp,nosqlite",
            "-ldflags",
            "-s -w",
        ]
        if arch == "universal":
            with tempfile.TemporaryDirectory(prefix="linkget-pan-univ-") as pan_tmp:
                arm_bin = Path(pan_tmp) / "linkget-pan-arm64"
                amd_bin = Path(pan_tmp) / "linkget-pan-amd64"
                for goarch, out_bin in (("arm64", arm_bin), ("amd64", amd_bin)):
                    go_env = dict(os.environ)
                    go_env["CGO_ENABLED"] = "0"
                    go_env["GOOS"] = "darwin"
                    go_env["GOARCH"] = goarch
                    subprocess.run(
                        [*go_build_args, "-o", str(out_bin), "./cmd/linkget-pan"],
                        cwd=str(pan_src_dir),
                        env=go_env,
                        stdout=sys.stderr,
                        check=True,
                    )
                _run(["/usr/bin/lipo", "-create", "-output", str(pan_dst), str(arm_bin), str(amd_bin)])
        else:
            go_env = dict(os.environ)
            go_env["CGO_ENABLED"] = "0"
            go_env["GOOS"] = "darwin"
            if arch in ("arm64", "x86_64"):
                go_env["GOARCH"] = "arm64" if arch == "arm64" else "amd64"
            subprocess.run(
                [*go_build_args, "-o", str(pan_dst), "./cmd/linkget-pan"],
                cwd=str(pan_src_dir),
                env=go_env,
                stdout=sys.stderr,
                check=True,
            )
        pan_dst.chmod(0o755)

    generate_app_icon(resources_dir / "AppIcon.icns")

    info_plist = {
        "CFBundleDevelopmentRegion": "en",
        "CFBundleDisplayName": "LinkGet",
        "CFBundleExecutable": "LinkGetMenuBar",
        "CFBundleIconFile": "AppIcon",
        "CFBundleIdentifier": "com.popcorn.linkget.menubar",
        "CFBundleInfoDictionaryVersion": "6.0",
        "CFBundleName": "LinkGet",
        "CFBundlePackageType": "APPL",
        "CFBundleShortVersionString": VERSION,
        "CFBundleVersion": str(sum(int(part) * scale for part, scale in zip(VERSION.split("."), (10000, 100, 1)))),
        "LinkGetGitCommit": _git_short_commit(),
        "LinkGetBuildChannel": "release" if (identity and notary_profile) else "dev",
        "LSMinimumSystemVersion": MINIMUM_MACOS,
        "LSUIElement": True,
        "NSHighResolutionCapable": True,
        **{key: english for key, (english, _) in USAGE_DESCRIPTIONS.items()},
    }
    sparkle = ROOT / ".build/artifacts/menubar/Sparkle"
    framework = app_bundle / "Contents/Frameworks/Sparkle.framework"
    _run(["/usr/bin/ditto", str(sparkle / "Sparkle.xcframework/macos-arm64_x86_64/Sparkle.framework"),
          str(framework)])
    shutil.copyfile(sparkle / "LICENSE", resources_dir / "Sparkle-LICENSE.txt")
    current = framework / "Versions/B"
    for part in ("Headers", "PrivateHeaders", "Modules", "XPCServices"):
        (framework / part).unlink()
        shutil.rmtree(current / part)
    for nested in (current / "Autoupdate", current / "Updater.app", framework):
        _codesign(nested, identity)
    if identity and notary_profile and (arch or platform.machine()) == "arm64":
        info_plist.update({
            "SUFeedURL": "https://github.com/Popcornnnnnnnn/linkget/releases/latest/download/appcast.xml",
            "SUPublicEDKey": "GXT/BLexllQHK16t48eV4V1JgTq8/QQzg2CCtV/Kfzc=",
            "SUEnableAutomaticChecks": False,
            "SUScheduledCheckInterval": 86400,
            "SUAllowsAutomaticUpdates": False,
            "SUVerifyUpdateBeforeExtraction": True,
            "SURequireSignedFeed": True,
            "SURequireFeedBundleIdentifier": True,
            "SUSignedFeedFailureExpirationInterval": 0,
        })
    _write_plist(app_bundle / "Contents" / "Info.plist", info_plist)

    for language, index in (("en", 0), ("zh-Hans", 1)):
        _write_plist(resources_dir / f"{language}.lproj" / "InfoPlist.strings",
                     {key: texts[index] for key, texts in USAGE_DESCRIPTIONS.items()})

    if pan_dst.is_file():
        _codesign(pan_dst, identity)
    _codesign(app_bundle, identity, entitlements=ROOT / "LinkGet.entitlements")
    _run(["/usr/bin/codesign", "--verify", "--deep", "--strict", str(app_bundle)])
    if notary_profile:
        with tempfile.TemporaryDirectory(prefix="linkget-notary-") as tmp:
            submission = Path(tmp) / "LinkGet.zip"
            _run(["/usr/bin/ditto", "-c", "-k", "--keepParent", str(app_bundle), str(submission)])
            _notarize(submission, notary_profile)
        _staple(app_bundle)
        _run(["/usr/sbin/spctl", "--assess", "--type", "execute", "--verbose", str(app_bundle)])

    arch_label = arch or ("arm64" if platform.machine().lower() in ("arm64", "aarch64") else "x86_64")

    if create_zip:
        zip_path = output_dir / f"LinkGet-macOS-{arch_label}.app.zip"
        if zip_path.exists():
            raise ValueError(f"Output ZIP already exists (preserving it): {zip_path}")
        _run(["/usr/bin/ditto", "-c", "-k", "--sequesterRsrc", "--keepParent", str(app_bundle), str(zip_path)])
        print(f"ZIP created: {zip_path}", file=sys.stderr)

    if create_dmg:
        dmg_path = output_dir / f"LinkGet-macOS-{arch_label}.dmg"
        if dmg_path.exists():
            raise ValueError(f"Output DMG already exists (preserving it): {dmg_path}")
        with tempfile.TemporaryDirectory(prefix="linkget-dmg-stage-") as stage:
            stage_dir = Path(stage)
            shutil.copytree(app_bundle, stage_dir / "LinkGet.app", symlinks=True)
            (stage_dir / "Applications").symlink_to("/Applications")
            _run([
                "/usr/bin/hdiutil",
                "create",
                "-volname", "LinkGet",
                "-srcfolder", str(stage_dir),
                "-ov",
                "-format", "UDZO",
                str(dmg_path),
            ])
        if identity:
            _run(["/usr/bin/codesign", "--force", "--timestamp", "--sign", identity, str(dmg_path)])
        if notary_profile:
            _notarize(dmg_path, notary_profile)
            _staple(dmg_path)
            _run(["/usr/sbin/spctl", "--assess", "--type", "open", "--context", "context:primary-signature", "--verbose", str(dmg_path)])
        print(f"DMG created: {dmg_path}", file=sys.stderr)

    return app_bundle


def main() -> None:
    parser = argparse.ArgumentParser(description="Build LinkGet.app (and optional DMG/ZIP).")
    parser.add_argument("output", type=Path, help="Output directory where LinkGet.app will be created.")
    parser.add_argument("--dmg", action="store_true", help="Also package LinkGet-macOS-<arch>.dmg via hdiutil.")
    parser.add_argument("--zip", action="store_true", help="Also package LinkGet-macOS-<arch>.app.zip via ditto.")
    parser.add_argument("--bundle-pan", type=Path, default=None, help="Embed an existing linkget-pan binary into Contents/Resources/bin/linkget-pan.")
    parser.add_argument("--with-pan", action="store_true", help="Compile pan-engine/cmd/linkget-pan and embed it inside LinkGet.app.")
    parser.add_argument("--arch", choices=("arm64", "x86_64", "universal"), default=None, help="Target macOS architecture (default: host arch).")
    parser.add_argument("--identity", help="Developer ID Application certificate to sign with (default: ad hoc).")
    parser.add_argument("--notary-profile", help="notarytool keychain profile; notarizes and staples the app and DMG. Needs --identity.")
    args = parser.parse_args()
    if args.notary_profile and not args.identity:
        parser.error("--notary-profile needs --identity")
    app_path = build_bundle(
        args.output,
        create_dmg=bool(args.dmg),
        create_zip=bool(args.zip),
        bundle_pan=args.bundle_pan,
        with_pan=bool(args.with_pan),
        arch=args.arch,
        identity=args.identity,
        notary_profile=args.notary_profile,
    )
    print(app_path)


if __name__ == "__main__":
    main()
