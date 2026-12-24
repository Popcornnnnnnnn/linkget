# LinkGet for macOS (SwiftUI 5.9+, macOS 13+)

Linear-grade, dual-form macOS application (`LSUIElement = true`, no Dock icon) for `linkget` featuring **Obsidian Dark** & **Swiss Light** design DNA and full **Bilingual (简体中文 / English)** support.

## Dual-Form Architecture

1. **Menu bar panel** (`PopoverView.swift`, 360 pt wide, height follows the content)
   - On macOS 26 and later it is a Liquid Glass panel (`Glass.swift`); earlier systems, and builds with an SDK older than macOS 26, use a solid `NSPopover`.
   - One link input, a preview, where to save, quality, and the running tasks. The "…" menu holds the content options, clipboard QR and Quit.
2. **Main window** (`⌘⇧W`, 860 × 640, minimum 680 × 480)
   - **Home** (`HomeView.swift`): one input saves links and searches the library. Links show a card with destination, quality, range and content. Cloud shares, magnet links, Thunder links, torrents and Telegram links show their pickers in place. Running and failed tasks come next, then saved items as a cover grid or list. Arrow keys select, Space opens Quick Look, right-click shows file and link actions, and local files drag to Finder.
   - **Settings** (`SettingsView.swift`, ⌘,): accounts, saving, general, AI tools, diagnostics and help in one page of groups that open and close.
   - Fetching magnet metadata requires network access. Private torrent isolation, no-seed enforcement and Telegram 1:1 DM blocking always apply. Saved covers live in the private `covers/` directory beside the library database.

**⌘F** goes to the input, **⌘K** searches actions, accounts, help and history, and **⌘[** leaves settings. `SaveControls.swift` holds the rows both windows share.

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
