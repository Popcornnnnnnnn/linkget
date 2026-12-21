# LinkGet for macOS (SwiftUI 5.9+, macOS 13+)

Linear-grade, dual-form macOS application (`LSUIElement = true`, no Dock icon) for `linkget` featuring **Obsidian Dark** & **Swiss Light** design DNA and full **Bilingual (简体中文 / English)** support.

## Dual-Form Architecture

1. **Menu Bar Popover (`400 × 540`)**:
   - Linear Command-bar input with clipboard detection badge, 1-click **Scan Clipboard QR**, and drag-and-drop (`.torrent`, QR PNG/JPG screenshots, URLs).
   - Smart Detection Pill with auto-extracted passcode badge, 7-mode strip (`Auto` / `Video` / `Photo` / `Audio` / `Article` / `AI Read` / `Sniff`), Destination pill (`Apple Photos` / `Local Folder`), Quality preset, collapsible Advanced Options, inline 24-code Error Diagnosis Card, and Live Queue Strip.
2. **On-Demand Floating Workspace (`940 × 640`, `⌘⇧W`)**:
   - **Inbox & Queue**: Interactive Quality/Format Cards, Gallery Multi-Select Thumbnail Grid, Collection/Playlist Episode Selector (`--after-current` + filter), Download Queue, and 24-Code Human Error Diagnosis Card with 1-Click Fix.
   - **Library & Reader**: SQLite FTS5 instant search, List / Cover-Grid toggle, custom folders filter, detail inspector, and inline Markdown article & `linkget read` transcript preview.
   - **Cloud · BT · TG**: Unified browser for Baidu/Quark/123Pan/Mega/PikPak share trees, `.torrent`/Magnet file tree (Private Torrent Shield + Strict No-Seed badge), and Telegram channel scanner (1:1 Private DM Privacy Shield).
   - **Accounts & Guides**: Live status for 9 platforms, zero-F12 WeChat Channels (Yuanbao), vector-sharp CoreImage `CIQRCodeGenerator` QR sheet, and interactive Telegram & Google Drive setup wizards.
   - **AI & MCP**: All 20 native MCP tools grouped cleanly + 1-Click Copy Config for Claude Desktop, Cursor, Codex, and T3 Code.
   - **Settings & Doctor**: Language, Theme, Launch at Login (`SMAppService.mainApp`), Global Hotkey (`⌥⌘L`), Proxy, Environment Doctor + 1-Click Build `pan-engine`, Built-in Searchable Help Center, and First-Run 3-Step Welcome.
   - **Global `⌘K` Command Palette** searching views, actions, accounts, help topics, and recent history.

## Build, Test, and Screenshot Harness

```sh
cd macos/MenuBar
swift test
swift build
.build/debug/LinkGetMenuBar --capture-screens /tmp/lg-ui-smoke --theme dark --lang zh
```

## Package `LinkGet.app` & `LinkGet-macOS.dmg`

```sh
python3 macos/MenuBar/build.py /tmp/linkget-dist --dmg
```
