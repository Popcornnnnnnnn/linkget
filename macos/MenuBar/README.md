# LinkGet for macOS (SwiftUI 5.9+, macOS 13+)

Linear-grade, dual-form macOS application (`LSUIElement = true`, no Dock icon) for `linkget` featuring **Obsidian Dark** & **Swiss Light** design DNA and full **Bilingual (简体中文 / English)** support.

## Dual-Form Architecture

1. **Menu Bar Popover (`400 × 540`)**:
   - On macOS 26 and later it is a Liquid Glass panel (`Glass.swift`); earlier systems, and builds with an SDK older than macOS 26, use the solid `NSPopover`.
   - Linear Command-bar input with clipboard detection badge, 1-click **Scan Clipboard QR**, and drag-and-drop (`.torrent`, QR PNG/JPG screenshots, URLs).
   - Smart Detection Pill with auto-extracted passcode badge, 7-mode strip (`Auto` / `Video` / `Photo` / `Audio` / `Article` / `AI Read` / `Sniff`), Destination pill (`Apple Photos` / `Local Folder`), Quality preset, collapsible Advanced Options, inline Error Diagnosis Card, and Live Queue Strip.
2. **Workspace** (`⌘⇧W`, minimum 920 × 620)
   - **Inbox (⌘1)** accepts links and dropped files. Inbox automatically previews a single media link. Press Return to save at any time, or choose Quality, Range (including galleries and episodes), Type and Save to. Inspection may fetch a single HTTPS thumbnail using the configured proxy. Failed queue rows offer a fix, with diagnosis and retry in the context menu.
   - Cloud shares, magnet links, Thunder links, torrents and Telegram links show their pickers in Inbox. Use **+** for clipboard QR, local torrents and Telegram Saved Messages or channel names. Fetching magnet metadata requires network access. Private torrent isolation, no-seed enforcement and Telegram 1:1 DM blocking still apply.
   - **Library (⌘2)** shows a cover grid or list with search (⌘F), folders, sorting and an article reader. Arrow keys select items. Use Space for Quick Look, right-click for file and link actions, or drag a local file to Finder. Completed queue rows support the same actions when a file is available. Saved covers live in the private `covers/` directory beside the library database. Missing covers fall back to Quick Look, article titles or media icons.
   - **Accounts (⌘3)** manages platform sign-ins, QR login and the Telegram and Google Drive setup wizards.
   - **Settings (⌘4)** includes preferences, engine status, diagnostics, help and onboarding. **AI & MCP** lists all 20 tools and copies configurations for Claude Desktop, Cursor, Codex and T3 Code.

Use **⌘K** to search views, actions, accounts, help and history.

## Build, Test, and Screenshot Harness

```sh
cd macos/MenuBar
swift test
swift build
.build/debug/LinkGetMenuBar --capture-screens /tmp/lg-ui-smoke --theme dark --lang zh
.build/debug/LinkGetMenuBar --capture-screens /tmp/lg-ui-small --theme light --lang en --minimum-size
```

## Package `LinkGet.app` & `LinkGet-macOS.dmg`

```sh
python3 macos/MenuBar/build.py /tmp/linkget-dist --dmg
```

This signs the app ad hoc for local use.

## Release

The Developer ID certificate and notary credentials stay on the maintainer's Mac. GitHub Actions never holds them.

1. Push the tag `vX.Y.Z`. `release.yml` creates a draft release with the Python package and `linkget-pan`.
2. Check out the tag and run `scripts/publish_app.py /tmp/notes.md`. It builds, signs and notarizes the app and DMG, adds them and the checksums to the draft, and publishes it once every file matches. If a step fails, run it again.

`LINKGET_NOTARY_PROFILE` names the `notarytool` keychain profile (default: `port-tools-notary`).
