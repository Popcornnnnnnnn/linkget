# LinkGet

**English** · [简体中文](README.zh-CN.md)

**Website:** [linkget.popcornnn.xyz](https://linkget.popcornnn.xyz) · **Community:** [LINUX DO](https://linux.do/)

[![LINUX DO](https://img.shields.io/badge/LINUX-DO-FFB003.svg)](https://linux.do/) [![License: MIT](https://img.shields.io/badge/License-MIT-5E6AD2.svg)](LICENSE)

**A local-first macOS media, cloud, offline-article, and AI-reading workstation** (`MIT` · `v0.5.1`) built on the **Trident Architecture** — zero hosted backend, zero telemetry, macOS Keychain AES-GCM session encryption, and byte-verified Apple Photos imports.

```mermaid
flowchart TB
    subgraph TRIDENT["Trident Architecture — Three First-Class Surfaces"]
        direction LR
        M["1. macOS Menu Bar App (LinkGet)\nPrimary Entry · Clipboard & Drag-Drop\nNative Workspace · Visual QR · 1-Click MCP"]
        C["2. CLI & Dark TUI (linkget / linkget tui)\nPower Users · FastDL · Sniffer · Live · Comments\nOffline Articles · AI Read · Go pan-engine"]
        A["3. Native MCP Server (linkget mcp)\nAI-Era Moat · 20 Tools over stdio JSON-RPC 2.0\nClaude Desktop · Cursor · Codex · T3 Code"]
    end

    subgraph CORE["Local-First Core Engine (Zero Telemetry)"]
        direction LR
        E1["Media & Articles\nyt-dlp · gallery-dl · Native · Sniffer · Chromium"]
        E2["Go pan-engine\nBaidu Pan · Quark Pan · 123Pan · Mega · PikPak · BT · Telegram"]
        E3["AI Reading & Library\nWhisper ASR · Vision OCR/QR · SQLite FTS5 · Keychain"]
    end

    M --> CORE
    C --> CORE
    A --> CORE
    CORE --> D1["Apple Photos (+ Live Photos & X Article PNG)"]
    CORE --> D2["Local Folder / Obsidian Vault / Google Drive"]
```

---

## The Trident Architecture

### 1. macOS Menu Bar App (`LinkGet`) — Primary Entry for All macOS Users

Built natively in SwiftUI for macOS 13+ (`LSUIElement`, stays out of your Dock until you need it), with a lightweight menu bar popover and an on-demand main window.

The main window has one input. Paste a link and press Return to save it, or type words to search everything you saved. A single media link is previewed automatically and may load an HTTPS thumbnail; you can save before the preview finishes, or choose where to save, the quality, and the range of images or episodes. Cloud shares, torrents and Telegram links list their files in place. Use **+** to scan a QR code, open a local torrent, or enter a Telegram channel name or `saved`.

Saved items appear below as a dated cover grid or a list. Select one to see its details, read an article offline, or press Space for Quick Look. A private JPEG cache keeps covers available after Photos import or local file removal. Accounts, preferences, AI tools and help share one settings page (**⌘,**). **⌘F** jumps to the input and **⌘K** searches commands. On macOS 26 and later both windows use Liquid Glass.

- **Zero-friction capture:** Clipboard watcher, drag-and-drop URLs/files, global hotkey (`⌥⌘L`), and 1-click **Scan Clipboard QR** via Apple Vision.
- **Visual QR & zero-F12 login:** Guided visual QR sign-in (Bilibili & cloud drives) and zero-F12 isolated browser login for WeChat Channels (`weixin`).
- **Human-readable error diagnosis:** Translates raw extractor, network, and cookie failures into plain-language recovery steps with credentials redacted.
- **Let your AI set itself up:** **Settings → AI Tools** copies a prompt. Send it to any AI agent and it connects LinkGet on its own.
- **One-command install (Apple Silicon):**
  ```sh
  linkget install-menubar
  ```
  See [macos/MenuBar/README.md](macos/MenuBar/README.md) for Swift source build options.

### 2. CLI & Dark TUI (`linkget` / `linkget tui`) — Power-User Workstation

Every workflow works interactively in the **Dark TUI** (`linkget tui`) or scriptably from your shell (`--non-interactive --json`):

- **Fast, reliable media downloads:** Multi-connection segmented HTTP/HLS/DASH downloads (`--connections`, `--fragment-threads`) with resume, Bilibili PCDN avoidance (`--no-pcdn`), quality/codec/HDR selection (`--quality`, `--codec`, `--no-hdr`), frame-accurate clipping (`--clip --clip-accurate`), cover & subtitle saving/embedding (`--save-cover`, `--embed-cover`, `--save-subs`, `--embed-subs`), X ≤1MB GIF export (`--gif`, `--gif-max-size`), gallery item slicing (`--items`), and output templates (`--subfolder`, `--filename-template`).
- **WeChat Channels & web media sniffer:** Zero-F12 WeChat Channels authentication (`linkget auth weixin --browser-login`) and static/dynamic web media stream sniffing (`linkget sniff URL`, `--sniff`) for direct video, audio, HLS, and DASH streams.
- **Collections, live streams, danmaku & comments:** Filter and download playlists, channels, and Bilibili spaces/favlists/multi-P (`linkget list URL`), record live streams to crash-safe fragmented MP4 (`linkget record URL`), fetch/burn Bilibili danmaku (`--danmaku ass|burn`), and export Bilibili/YouTube comments to HTML, XLSX, CSV, or Markdown (`linkget comments URL`).
- **Offline articles & Obsidian clipping:** Auto-archives **X Articles**, **WeChat Official Accounts**, **Toutiao**, **Zhihu**, and public web articles into `article.md`, standalone `article.html`, `content.json`, and local `assets/` — or renders X Articles as high-res PNGs into Apple Photos (`--photos`).
- **AI content reading (`linkget read`):** Background pipeline for subtitles, Whisper ASR transcription, macOS Vision OCR, video keyframes, source-cited `summarize`, and `translate` ([docs/READ.md](docs/READ.md)).
- **Security, Vision QR, SQLite FTS5 library & cloud backup:** macOS Keychain AES-GCM session encryption (`linkget auth --encrypt-sessions`), Apple Vision QR decoding (`linkget qr --clipboard`), full-text local media library (`linkget search`, `linkget history`, `linkget folders`, `linkget info`), and Google Drive backup (`linkget cloud`, `--upload-gdrive`).
- **Go `pan-engine` (Cloud Drives · BT/Magnet · Telegram):** Native Go transfer engine wired directly into `linkget`:
  - **Cloud drives (`linkget pan`):** Baidu Pan, Quark Pan, 123Pan, Mega, and PikPak (detect, share parse, login, browse/search, download).
  - **BitTorrent / Magnet / Thunder (`linkget bt`):** Strict no-upload `.torrent`, `magnet:`, and `thunder://` inspection and downloads.
  - **Telegram (`linkget tg`):** Read-only channel, group, and Saved Messages browsing, scanning, and media export.

### 3. Native MCP Server (`linkget mcp`, 20 Tools) — The AI-Era Moat

A zero-dependency stdlib JSON-RPC 2.0 stdio MCP server exposing **20 native tools** so **Claude Desktop**, **Cursor**, **Codex**, and **T3 Code** can inspect links, download media, sniff streams, parse cloud/BT/TG shares, read videos/articles, search your local library, and diagnose errors directly:

| Category | Tools (20 Total) |
| --- | --- |
| **Inspect & Download** | `inspect_url`, `download_media`, `batch_download`, `sniff_media`, `list_collection`, `record_live`, `fetch_comments` |
| **AI Reading & Library** | `read_content`, `scan_qr`, `search_library`, `get_history` |
| **Go `pan-engine` (Cloud / BT / TG)** | `pan_providers`, `pan_detect`, `pan_parse_share` |
| **Tasks, Health & Onboarding** | `get_task`, `retry_task`, `clean_stages`, `doctor`, `get_setup_guide`, `diagnose_error` |

Send this to your AI agent and it connects LinkGet on its own. The menu bar app copies the same prompt from **Settings → AI Tools**.

```text
Connect LinkGet to yourself. After that I can send you a link and you can download, read or search it for me.

LinkGet is a command-line tool on this Mac with a built-in MCP server (stdio):
- Command: linkget
- Arguments: mcp

Do this yourself. Don't ask me to edit files:
1. Check that the command runs. If it is missing, run brew install Popcornnnnnnnn/tap/linkget and use the installed path. If you can't run commands on this Mac, tell me and stop.
2. Work out which AI tool you are (set up only yourself, not other tools on this Mac), and add this MCP server the way that tool expects: name it linkget and make it available in every project. Look for an add command first (for example claude mcp add --scope user, codex mcp add or opencode mcp add). Otherwise edit its config file: back it up first and change only the linkget entry. If linkget is already there, update it instead of adding a second one. If you need permission, ask me for it rather than giving up.
3. If the tool doesn't support MCP, add a short note to its global instructions file: for links, run linkget with --non-interactive --json, and see linkget --help for usage.
4. Check the result: the configuration is in effect, and the MCP server starts and lists its tools. Don't download anything yet.
5. Then tell me briefly whether it worked, which file changed, and whether I need to restart or open a new chat.
```

To do it by hand, run `linkget mcp-config`, or add this to your tool's MCP configuration:

```json
{
  "mcpServers": {
    "linkget": {
      "command": "linkget",
      "args": ["mcp"]
    }
  }
}
```

---

## Install

Requires macOS and [Homebrew](https://brew.sh/) (installs Python, `gallery-dl`, `yt-dlp`, `ffmpeg`, and `deno`):

```sh
brew install Popcornnnnnnnn/tap/linkget
linkget install-menubar   # add the macOS app (Apple Silicon)
linkget setup             # optional guided first-run setup (zh/en)
```

See [docs/INSTALL.md](docs/INSTALL.md) for wheel installation, upgrades, and uninstall instructions.

Starting with 0.5.6, Apple silicon release builds offer app updates in Settings → Version & Updates. Daily checks are optional and installation requires confirmation. Choose **Upgrade CLI + App** to update both together.

## Quick Start

```sh
# Launch the macOS Menu Bar App or Dark TUI
open ~/Applications/LinkGet.app
linkget tui

# Media downloads (Apple Photos, Live Photos, video quality/codec, accurate clip, audio)
linkget 'PHOTO_URL' --as photo --photos
linkget 'https://v.douyin.com/EXAMPLE/' --photos --live-photos
linkget 'https://www.bilibili.com/video/BV1bK411W797/' --no-pcdn --codec compat --danmaku ass --folder ~/Downloads
linkget 'https://www.youtube.com/watch?v=dQw4w9WgXcQ' --clip 0:30-1:00 --clip-accurate --embed-subs --folder ~/Downloads
linkget 'https://x.com/USER/status/ID' --gif --gif-max-size 1MB --folder ~/Downloads
linkget 'https://soundcloud.com/artist/track' --folder ~/Music

# WeChat Channels (zero-F12), Web Sniffer, Playlists, Live Recording & Comments
linkget auth weixin --browser-login
linkget sniff 'https://example.com/watch' --json
linkget list 'https://www.youtube.com/playlist?list=ID' --items 1-5 --folder ~/Downloads
linkget record 'LIVE_STREAM_URL' --folder ~/Downloads
linkget comments 'https://www.bilibili.com/video/BV1bK411W797/' --format md

# Offline Articles & AI Reading
linkget 'https://x.com/USER/status/ID' --folder ~/Vault/Clippings     # X Article -> Markdown/HTML
linkget 'https://x.com/USER/article/ID' --photos                      # X Article -> high-res PNG in Apple Photos
linkget 'https://mp.weixin.qq.com/s/ARTICLE_ID' --folder ~/Articles   # WeChat / Toutiao / Zhihu / Web
linkget read 'URL' --folder ./notes                                   # Whisper ASR, OCR, keyframes, summarize, translate

# Go pan-engine: Cloud Drives, BitTorrent/Magnet & Read-Only Telegram
linkget pan providers
linkget pan get 'CLOUD_SHARE_URL' --folder ~/Downloads
linkget bt get 'magnet:?xt=urn:btih:...' --folder ~/Downloads
linkget tg dialogs

# Library, QR, Batch, Recovery & Cloud Backup
linkget qr --clipboard
linkget search 'keyword'
linkget batch --jobs 3
linkget retry
linkget cloud status
```

> Always wrap URLs in straight ASCII quotes (`'...'` or `"..."`) so the shell does not split `&` or `?`.

## Demos

**Save a video clip to a local folder.** Recorded using [Blender’s Big Buck Bunny](https://vimeo.com/1084537).

![Terminal recording of LinkGet saving a five-second Vimeo clip as an MP4](docs/demos/save-video.gif)

**Archive a web page for offline reading.** Writes `article.md`, standalone `article.html`, `content.json`, and local `assets/`.

![Terminal recording of LinkGet archiving a web page and listing the saved files](docs/demos/save-article.gif)

## Core Commands

| Command | Purpose |
| --- | --- |
| `linkget install-menubar` | Install or upgrade (`--upgrade`) the native macOS Menu Bar App (`LinkGet.app`) |
| `linkget sync [status\|enable\|now\|set-passphrase]` | Sync library, portable preferences, and E2E-encrypted account logins across Macs via iCloud Drive |
| `linkget tui` | Launch the interactive Dark TUI |
| `linkget mcp` | Run the 20-tool stdio JSON-RPC 2.0 MCP server for AI agents |
| `linkget setup [TOPIC]` / `linkget guide [TOPIC]` | Guided setup wizard (`--lang zh\|en`) & step-by-step feature guides |
| `linkget inspect URL` / `linkget sniff URL` | Side-effect-free URL routing probe or web media stream sniffer |
| `linkget list URL` / `linkget record URL` | List/download playlists & collections, or record live streams to fragmented MP4 |
| `linkget comments URL` | Fetch and export Bilibili / YouTube comments (HTML, XLSX, CSV, Markdown) |
| `linkget read URL --folder DIR` | Background Whisper ASR, subtitles, Vision OCR, keyframes, `summarize`, `translate` ([docs/READ.md](docs/READ.md)) |
| `linkget pan` / `linkget bt` / `linkget tg` | Go `pan-engine` for Baidu Pan/Quark Pan/123Pan/Mega/PikPak, no-upload BT/Magnet/Thunder, and read-only Telegram |
| `linkget qr IMAGE\|--clipboard` | Decode QR codes with Apple Vision and classify links |
| `linkget search` / `history` / `folders` / `info` | Query and organize the local SQLite FTS5 media library |
| `linkget batch` / `tasks` / `retry` / `recover` | Concurrent downloads, task inspection, checkpointed retry, and staged recovery |
| `linkget auth [SITE]` / `linkget logout [SITE\|all]` | Connect/disconnect logins, QR auth (`--qr`), zero-F12 browser login (`--browser-login`), the login already in your Chrome, Edge or Brave (`--use-browser`), Keychain encryption (`--encrypt-sessions`) |
| `linkget config` / `doctor` / `clean` / `cloud` / `upgrade` | Defaults, local diagnostics, dry-run stage cleanup, Google Drive backup, and self-upgrade |

> Automation / AI agents: pass `--non-interactive --json` (or `--stdout` on `read`), or connect directly over `linkget mcp`. See [Agent Skill](docs/AGENT_SKILL.md).

## Supported Sites & Sources

| Source | Supported Content | Notes |
| --- | --- | --- |
| **X / Twitter** | Photos, videos, GIFs (`--gif`), **X Articles** | Auto-detects Articles on `/status/ID` & `/article/ID` (Markdown/HTML folder or high-res PNG to Apple Photos via `--photos`) |
| **WeChat / Toutiao / Zhihu / Web** | Offline articles (`article.md`, `article.html`, `assets/`) | Obsidian-ready output; `--no-assets` skips media |
| **WeChat Channels** | Short videos & streams | Zero-F12 isolated browser login (`linkget auth weixin --browser-login`) |
| **Bilibili** | Video (`BV`/`av`), multi-P, spaces/favlists, Opus, Audio (`au`), danmaku, comments | `--no-pcdn` avoids PCDN throttling; QR login (`linkget auth bilibili --qr`); ASS/burned danmaku |
| **YouTube / YouTube Music** | Videos, Shorts, playlists (`list`), live (`record`), comments, Music tracks | `music.youtube.com` auto-audio; accurate clip, cover & subtitle embed |
| **Instagram / TikTok / Douyin** | Photos, Live Photos, videos, Reels | Completeness checks; Douyin clean playback & Live Photo pairing |
| **Xiaohongshu / Weibo / Kuaishou** | Image sets, photos, videos | Keep `xsec_token` for XHS; Weibo watermark-free heuristic ([audit](docs/WEIBO_IMAGE_AUDIT.md)); Kuaishou HEVC preference |
| **Vimeo / Dailymotion / SoundCloud / Bandcamp** | Videos & single music tracks | Audio tag & cover embedding on music tracks |
| **Reddit / LOFTER / Pixiv / Pinterest** | Photos, galleries, pins, videos | Via `gallery-dl` (`--items` gallery slicing supported) |
| **Facebook & other video sites** | Single public videos and audio | Any site your installed yt-dlp knows, such as TED, Twitch clips and Niconico. Each depends on yt-dlp and the site; no sign-in support |
| **Web Media Sniffer (`sniff`)** | Direct MP4/WebM/audio, HLS (`.m3u8`), DASH (`.mpd`) | Static + dynamic browser sniffing across arbitrary public web pages |
| **Cloud Drives (`pan`)** | Baidu Pan, Quark Pan, 123Pan, Mega, PikPak | Powered by native Go `pan-engine` |
| **BitTorrent & Telegram (`bt`, `tg`)** | `.torrent`, `magnet:`, `thunder://`; Telegram channels/groups/Saved | Strict no-upload BT and read-only Telegram |

## Optional Ecosystem Integrations

LinkGet's three core surfaces (Menu Bar App, CLI/TUI, and MCP Server) work standalone with zero third-party launcher dependencies. If you already live in Raycast or macOS Finder Services, optional integrations are bundled:

- **Raycast Extension (`raycast/`)** — Optional two-command launcher wrapper over `linkget` ([raycast/README.md](raycast/README.md)):
  - **Save Link (`lg`)** — Quick form for single/batch links, mode/destination override, and background tracking.
  - **Status Board (`lgs`)** — Recent downloads & articles, inline Markdown reader, retry failures, and diagnostics.
- **macOS Share / Quick Action (`macos/`)** — Optional Finder/Share sheet integration ([docs/MAC_SHARE.md](docs/MAC_SHARE.md)).

## Privacy, Security & Development

- **Local only & zero telemetry:** No hosted server, no analytics. `--browser none` disables all browser reads.
- **Encrypted credentials:** macOS Keychain + AES-GCM session encryption (`linkget auth --encrypt-sessions`) and credential-redacted diagnostics.
- **Byte-verified Apple Photos imports:** Staged downloads (`~/Library/Application Support/linkget/`) are removed only after byte-for-byte verification inside the managed Photos library.

```sh
PYTHONPATH=src python3 -m unittest discover -s tests -q
uv build
```

## Documentation

- [Detailed Usage & Reference](docs/USAGE_REFERENCE.md) — batch rules, recovery, `--report`, `--live-photos`, browser auth, and site heuristics
- [Installation](docs/INSTALL.md) · [macOS Menu Bar App](macos/MenuBar/README.md) · [Reading Mode](docs/READ.md) · [Agent Skill](docs/AGENT_SKILL.md) · [macOS Share](docs/MAC_SHARE.md) · [Raycast (Optional)](raycast/README.md)
- [Testing Scope](docs/TESTING.md) · [Reliability](docs/RELIABILITY.md) · [Media Validation](docs/MEDIA_VALIDATION.md) · [Compatibility](docs/COMPATIBILITY.md)
- Bugs & support: [GitHub Issues](https://github.com/Popcornnnnnnnn/linkget/issues) (include `linkget --version` and `linkget doctor`; never attach cookies)
