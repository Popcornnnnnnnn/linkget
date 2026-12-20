# LinkGet Menu Bar (macOS 13+)

Lightweight, menu-bar-only SwiftUI companion app (`LSUIElement = true`, no Dock icon) for `linkget`.

## Features

- **Quick Save**: Detects social/video share text, WeChat Channels (`/sph/`), `magnet:`, `thunder://`, and cloud/pan share links (with passcode extraction), supports `Auto` / `Photo` / `Video` / `Audio` / `Article` / `Read` / `Sniff`, destination (`Photos` / `Folder`), quality/codec/HDR, cover/subtitles/GIF/danmaku/Google Drive toggles, and 1-click **Scan Clipboard QR** (`linkget qr --clipboard --json`).
- **Clipboard Watcher & Global Hotkey**: Opt-in clipboard polling (`NSPasteboard.changeCount` with URL deduplication) and configurable Carbon global hotkey (default `⌥⌘L`).
- **Queue**: Live progress bars, speed/ETA, Cancel, Retry, and Reveal in Finder.
- **History**: Instant search (`linkget search --json` / `linkget history --json`) with site/folder filters and 1-click Copy / Reveal.
- **Settings**: Auto-discovers `linkget` (`/opt/homebrew/bin/linkget`, `/usr/local/bin/linkget`, `PATH`, or custom override), proxy override, notifications + completion sound, and live `linkget doctor --json` health check.

## Build, Test, and Run

```sh
cd macos/MenuBar
swift test
swift build
swift run LinkGetMenuBar
```

## Create an Ad-Hoc Signed `.app` Bundle

Builds a release binary and packages `LinkGetMenuBar.app` (`LSUIElement = true`, `com.popcorn.linkget.menubar`) into an output folder without touching `/Applications`:

```sh
python3 macos/MenuBar/build.py /tmp/linkget-menubar-dist
```
