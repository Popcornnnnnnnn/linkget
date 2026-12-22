// LinkGet Showcase Interactivity: 2-state theme toggle, EN/zh-Hans switcher,
// constraint-safe command/route builder, accessible tabs & toolbar,
// clipboard copy with aria-live feedback, and progressive scroll reveal fallback.

const PRESETS = {
  video: {
    url: 'https://www.bilibili.com/video/BV1bK411W797/',
    site: 'bilibili / youtube',
    defaultDest: 'folder',
    defaultMode: 'video',
    defaultKind: 'video',
    allowedDests: ['photos', 'folder'],
    allowedModes: ['auto', 'video', 'audio'],
    engines: {
      photos: 'yt-dlp + FastDL -> Photos import',
      folder: 'yt-dlp + FastDL + ffprobe',
    },
    notes: {
      en: {
        photos: 'Downloads with Bilibili PCDN avoidance (--no-pcdn), validates streams via ffprobe, imports to Apple Photos, and verifies bytes before cleanup.',
        folder: 'Avoids throttled Bilibili PCDN nodes, selects a compatible codec, validates streams with ffprobe, and saves into ~/Downloads.',
        video: 'Avoids throttled Bilibili PCDN nodes, selects a compatible codec, validates streams with ffprobe, and saves into ~/Downloads.',
        audio: 'Extracts tagged audio into ~/Music via --audio (music.youtube.com auto-enables audio; --photos is disabled for audio).',
      },
      'zh-Hans': {
        photos: '开启 --no-pcdn 避开 B 站限速节点，经 ffprobe 校验码流完整性并写入 Apple 照片，字节核对无误后自动清理暂存。',
        folder: '自动避开 B 站 PCDN 限速节点、优选兼容编码并经 ffprobe 完整性校验后写入 ~/Downloads。',
        video: '显式走视频下载链路，避开 PCDN 限速并优选兼容编码存入 ~/Downloads。',
        audio: '通过 --audio 提取带标签音轨到 ~/Music（music.youtube.com 会自动走音频模式；音频不支持写入照片图库）。',
      },
    },
  },
  xarticle: {
    url: 'https://x.com/USER/article/ID',
    site: 'x',
    defaultDest: 'photos',
    defaultMode: 'auto',
    defaultKind: 'article',
    allowedDests: ['photos', 'folder'],
    allowedModes: ['auto', 'article'],
    engines: {
      photos: 'x-article-photos (offline Chromium)',
      folder: 'x-article-archive',
    },
    notes: {
      en: {
        photos: 'Renders the X Article locally inside a network-disabled Chromium window and imports a high-resolution PNG into Apple Photos.',
        folder: 'Exports the X Article into an Obsidian-ready folder with article.md, standalone article.html, content.json, and local assets/.',
      },
      'zh-Hans': {
        photos: '在禁网 Headless Chromium 中本地渲染 X Article 长文，并将高清长图 PNG 导入 Apple 照片。',
        folder: '将 X Article 导出为 Obsidian 可直接读取的离线目录，包含 article.md、独立 article.html、content.json 与本地 assets/。',
      },
    },
  },
  pan: {
    url: 'https://pan.baidu.com/s/1EXAMPLE',
    site: 'pan-engine (cloud / bt / tg)',
    defaultDest: 'folder',
    defaultMode: 'auto',
    defaultKind: 'pan',
    isPan: true,
    allowedDests: ['folder'],
    allowedModes: ['auto'],
    engines: {
      folder: 'Go pan-engine (Baidu/Quark/123/Mega/PikPak · BT · TG)',
    },
    notes: {
      en: {
        folder: 'Routes cloud drive shares (Baidu, Quark, 123Pan, Mega, PikPak), no-upload magnet/.torrent links, and read-only Telegram media through the native Go pan-engine.',
      },
      'zh-Hans': {
        folder: '由原生 Go pan-engine 统一处理五大网盘分享（百度/夸克/123/Mega/PikPak）、严格零上传 BT/磁力，以及只读 Telegram 频道媒体。',
      },
    },
  },
  read: {
    url: 'https://www.youtube.com/watch?v=dQw4w9WgXcQ',
    site: 'ai read (whisper + vision)',
    defaultDest: 'folder',
    defaultMode: 'auto',
    defaultKind: 'read',
    isRead: true,
    allowedDests: ['folder'],
    allowedModes: ['auto'],
    engines: {
      folder: 'linkget read (Whisper ASR + macOS Vision OCR)',
    },
    notes: {
      en: {
        folder: 'Runs in the background to extract subtitles, Whisper speech transcripts, keyframes, and Vision OCR — ready for linkget read summarize or translate.',
      },
      'zh-Hans': {
        folder: '后台异步提取字幕、Whisper 语音转录、关键帧与 macOS Vision OCR，完成后可直接执行 summarize 摘要或 translate 翻译。',
      },
    },
  },
  live: {
    url: 'https://v.douyin.com/EXAMPLE/',
    site: 'douyin',
    defaultDest: 'photos',
    defaultMode: 'auto',
    defaultKind: 'photo',
    allowedDests: ['photos', 'folder'],
    allowedModes: ['auto', 'photo', 'video', 'audio'],
    engines: {
      photos: 'native-douyin + LivePhoto',
      folder: 'native-douyin',
    },
    notes: {
      en: {
        photos: 'Downloads still frames + paired motion tracks, verifies complete motion metadata, packages Live Photos, and checks Photos library bytes.',
        folder: 'Saves still frames and videos into your local folder (add --live-photos to package Live Photos/ pairs on disk).',
        photo: 'Saves still images only via --as photo (videos and Live Photo pairing are excluded; use Auto for Live Photos).',
        video: 'Routes explicitly through single-video resolution (--as video) without packaging Live Photos.',
        audio: 'Extracts audio into a local folder via ffmpeg (--audio cannot target Apple Photos).',
      },
      'zh-Hans': {
        photos: '下载静图与配对动态视频、校验实况元数据完整性后封装为实况照片，并在字节级核对写入 Apple 照片后清理临时目录。',
        folder: '将静图与视频保存至本地目录（若需同时生成本地实况配对目录可附加 --live-photos）。',
        photo: '通过 --as photo 仅保存静态图片（不含视频与实况照片封装；如需实况照片请使用自动识别）。',
        video: '通过 --as video 显式按视频方式下载清理后的播放源，不做实况封装。',
        audio: '通过 ffmpeg 提取本地音频文件（音频文件不支持导入 Apple 照片）。',
      },
    },
  },
  batch: {
    url: "'https://x.com/USER/status/1' 'https://www.youtube.com/watch?v=ID'",
    site: 'multi-site batch',
    defaultDest: 'folder',
    defaultMode: 'auto',
    defaultKind: 'auto',
    isBatch: true,
    allowedDests: ['photos', 'folder'],
    allowedModes: ['auto', 'video', 'audio'],
    engines: {
      photos: 'batch worker pool (max 3)',
      folder: 'batch worker pool (max 3)',
    },
    notes: {
      en: {
        photos: 'Runs up to 3 workers (1 active per site with pacing), checkpoints per-item state, and preserves --photos on linkget retry.',
        folder: 'Concurrently saves multiple URLs to your target folder; unfinished items resume via linkget retry keeping original flags.',
        video: 'Applies --as video across all batch entries when overridden explicitly.',
        audio: 'Applies --audio across all batch links and writes audio files into your local folder (--photos is disabled for audio).',
      },
      'zh-Hans': {
        photos: '批量任务默认并发 3 个 worker（同站点限流间隔），断连项可用 linkget retry 原参数续传进 Apple 照片。',
        folder: '并发下载多个链接至目标目录；单条失败不影响已成功条目，随后直接执行 linkget retry 续传。',
        video: '为整批链接统一指定 --as video 按视频规则处理。',
        audio: '为整批链接开启 --audio 统一导出本地音频（音频不支持 --photos）。',
      },
    },
  },
};

const I18N = {
  en: {
    'meta.title': 'LinkGet — Local-First macOS Menu Bar App, CLI/TUI & 20-Tool MCP Workstation',
    'nav.skip': 'Skip to main content',
    'nav.showcase': 'App',
    'nav.trident': 'Trident',
    'nav.router': 'Router',
    'nav.demos': 'Demos',
    'nav.sites': 'Sources',
    'nav.install': 'Install',
    'nav.studio': 'Studio',
    'controls.langLabel': '中文',
    'controls.langAria': 'Switch interface language to Chinese',
    'controls.toLight': 'Switch to light theme',
    'controls.toDark': 'Switch to dark theme',
    'copy.btn': 'Copy',
    'copy.done': 'Copied!',
    'copy.fail': 'Clipboard permission unavailable',
    'hero.eyebrow': 'TRIDENT ARCHITECTURE · LOCAL-FIRST macOS · MIT',
    'hero.title': 'One local macOS workstation for media, cloud drives, articles, and AI agents.',
    'hero.sub': 'Start from the native macOS Menu Bar App, go deeper with CLI & Dark TUI plus Go pan-engine, or hand all 20 tools to Claude Desktop, Cursor, Codex, and T3 Code over stdio MCP — zero telemetry, Keychain encrypted.',
    'hero.ctaPrimary': 'Explore Trident',
    'hero.ctaRouter': 'Command Router',
    'hero.ctaRepo': 'GitHub Repo',
    'hero.ctaRelease': 'Releases',
    'hl.h1Title': '1. macOS Menu Bar App',
    'hl.h1Sub': 'Native popover & workspace · QR login · 1-click MCP',
    'hl.h2Title': '2. CLI & Dark TUI',
    'hl.h2Sub': 'FastDL · Sniffer · Live · Danmaku · FTS5',
    'hl.h3Title': '3. Native MCP (20 Tools)',
    'hl.h3Sub': 'Claude Desktop · Cursor · Codex · T3 Code',
    'hl.h4Title': 'Go pan-engine & AI Read',
    'hl.h4Sub': '5 clouds · BT · TG · Whisper ASR · Vision OCR',
    'flow.k1': '01 · macOS Menu Bar App (Primary Entry)',
    'flow.v1': 'Lightweight native menu bar popover + on-demand workspace with clipboard watcher, drag-and-drop, visual QR login, zero-F12 WeChat Channels, human error diagnosis, and 1-click MCP copy.',
    'flow.k2': '02 · CLI, Dark TUI & Go pan-engine',
    'flow.v2': 'Segmented FastDL, Bilibili PCDN avoidance, web sniffer, live recording, danmaku/comments, offline articles, Whisper/Vision reading, SQLite FTS5, Keychain AES-GCM, plus Baidu/Quark/123/Mega/PikPak, BT & TG.',
    'flow.k3': '03 · 20-Tool Native MCP & Verified Output',
    'flow.v3': 'Zero-dependency stdio JSON-RPC 2.0 MCP server for AI agents, plus byte-verified Apple Photos imports, Obsidian Markdown archives, and optional Google Drive backup.',
    'showcase.heading': 'Native macOS Menu Bar & Workspace',
    'showcase.sub': 'Real 2× Retina captures of LinkGet.app — staying quietly in your menu bar for instant link capture, expanding on demand for format inspection, offline reading, and 1-click MCP setup. Automatically adapts to your language and light/dark theme.',
    'showcase.tDual': 'Menu Bar + Inbox',
    'showcase.tLibrary': 'Library & AI Reader',
    'showcase.tMcp': '20-Tool MCP Hub',
    'showcase.cInboxTitle': 'LinkGet · Inbox & Format Inspector',
    'showcase.cInboxDesc': 'Inspect 4K HDR formats, pick gallery items or multi-part episodes, and watch live download progress in one focused window.',
    'showcase.cPopTitle': 'Menu Bar Popover',
    'showcase.cPopDesc': 'Zero-clutter menu bar entry: paste or press Enter to save straight to Apple Photos or a folder.',
    'showcase.cLibraryTitle': 'LinkGet · Local Library & Offline AI Reader',
    'showcase.cLibraryDesc': 'Search every archived post, article, transcript, and video note offline with instant SQLite FTS5 and rendered Markdown.',
    'showcase.cMcpTitle': 'LinkGet · 20-Tool Native MCP Hub',
    'showcase.cMcpDesc': 'Copy ready-to-paste stdio MCP config for Claude Desktop, Cursor, Codex, or T3 Code and browse all 20 built-in tools.',
    'showcase.altInbox': 'LinkGet macOS workspace showing 4K HDR format selection, Apple Photos routing, and live download queue',
    'showcase.altPopover': 'LinkGet menu bar popover with instant URL paste, clipboard detection, inline Photos/Folder options, and live queue',
    'showcase.altLibrary': 'LinkGet offline library showing full-text search, saved X Articles, Markdown preview, and AI summary',
    'showcase.altMcp': 'LinkGet MCP Hub with 1-click client configuration copy and 20 categorized native agent tools',
    'surfaces.heading': 'The Trident Architecture',
    'surfaces.sub': 'Three first-class surfaces powered by one local-first engine: native macOS Menu Bar App for everyone, CLI & Dark TUI for power users, and a 20-tool MCP server built as an AI-era moat.',
    'surfaces.tMenu': '1. macOS Menu Bar App',
    'surfaces.tCli': '2. CLI & Dark TUI',
    'surfaces.tMcp': '3. MCP Server (20 Tools)',
    'surf.tagPrimary': 'PRIMARY ENTRY · macOS 13+',
    'surf.tagCapture': 'CAPTURE & VISION QR',
    'surf.tagLogin': 'ZERO-F12 & DIAGNOSIS',
    'surf.tagMcpCopy': '1-CLICK AGENT BRIDGE',
    'surf.mb1Title': 'Menu Bar + Native Workspace',
    'surf.mb1Desc': 'Native SwiftUI LSUIElement app stays quietly in your menu bar and expands into a focused native workspace whenever you manage queues, history, or presets.',
    'surf.mb2Title': 'Clipboard, Drag-Drop & Visual QR',
    'surf.mb2Desc': 'Auto-detects social links, WeChat Channels, magnets, and cloud shares (with passcodes), accepts drag-and-drop URLs/files, and decodes clipboard QR codes with Apple Vision.',
    'surf.mb3Title': 'Visual QR Login & Human Error Diagnosis',
    'surf.mb3Desc': 'Sign in visually with QR codes or zero-F12 isolated browser login for WeChat Channels, and read plain-language, credential-redacted recovery advice when a site changes.',
    'surf.mb4Title': '1-Click MCP Config Copy & Health',
    'surf.mb4Desc': 'Copy ready-to-paste MCP server JSON for Claude Desktop, Cursor, Codex, or T3 Code in one click, and run live engine/session diagnostics from Settings.',
    'surf.tagFast': 'FASTDL & PRECISION',
    'surf.tagStreams': 'SNIFFER · LIVE · COMMENTS',
    'surf.tagRead': 'OFFLINE ARTICLES & AI READ',
    'surf.tagPan': 'GO PAN-ENGINE & LIBRARY',
    'surf.cli1Title': 'Segmented FastDL, Codec, Clips & GIF',
    'surf.cli1Desc': 'Multi-connection segmented downloads with resume, Bilibili PCDN avoidance (--no-pcdn), quality/codec/HDR controls, frame-accurate clips, cover/sub embed, X ≤1MB GIFs, --items slicing, and naming templates.',
    'surf.cli2Title': 'Web Sniffer, Collections, Live & Danmaku',
    'surf.cli2Desc': 'Sniff direct/HLS/DASH streams from web pages, filter playlists and Bilibili spaces/multi-P, record live streams to crash-safe fragmented MP4, burn ASS danmaku, and export Bili/YT comments.',
    'surf.cli3Title': 'Articles, Whisper ASR & Vision OCR',
    'surf.cli3Desc': 'Archive X Articles (Markdown or Apple Photos PNG), WeChat, Toutiao, Zhihu, and web pages offline, or run background Whisper transcription, keyframes, Vision OCR, summarize, and translate.',
    'surf.cli4Title': '5 Cloud Drives, BT, TG, Keychain & FTS5',
    'surf.cli4Desc': 'Native Go pan-engine for Baidu, Quark, 123Pan, Mega, and PikPak plus no-upload BT/Magnet/Thunder and read-only Telegram, paired with Keychain AES-GCM, SQLite FTS5 search, and Google Drive backup.',
    'surf.tagMcp1': 'MEDIA & STREAMS · 7 TOOLS',
    'surf.tagMcp2': 'AI READING & LIBRARY · 4 TOOLS',
    'surf.tagMcp3': 'GO PAN-ENGINE · 3 TOOLS',
    'surf.tagMcp4': 'TASKS & ONBOARDING · 6 TOOLS',
    'surf.mcp1Desc': 'Plus sniff_media, list_collection, record_live, and fetch_comments — letting AI agents probe routes, download single/batch media, sniff HLS/DASH streams, record live feeds, and export comments.',
    'surf.mcp2Desc': 'Extract subtitles, Whisper transcripts, Vision OCR keyframes, and offline articles; decode QR codes via Apple Vision; and run SQLite FTS5 queries across your local archive.',
    'surf.mcp3Desc': 'Classify and inspect Baidu, Quark, 123Pan, Mega, and PikPak shares alongside .torrent, magnet, thunder://, and read-only Telegram links directly from agent workflows.',
    'surf.mcp4Desc': 'Plus get_setup_guide and diagnose_error — monitor background jobs, resume failures, preview stage cleanup, check local engines, and translate errors into plain-language fixes.',
    'eco.label': 'Optional Ecosystem Integrations',
    'eco.desc': 'Already live in Raycast or Finder Services? LinkGet also bundles an optional two-command Raycast extension (lg / lgs) and macOS Share / Quick Action support.',
    'eco.raycast': 'Raycast Extension (Optional)',
    'eco.share': 'macOS Share Sheet',
    'router.heading': 'Interactive Command & Route Builder',
    'router.sub': 'Pick a real workflow and switch destination or save type to see the exact CLI invocation, routing engine, and expected output layout.',
    'router.pVideo': 'Bilibili / YouTube FastDL',
    'router.pXArticle': 'X Article → Photos / Vault',
    'router.pPan': 'Cloud / BT / TG (pan-engine)',
    'router.pRead': 'AI Read (Whisper + Vision)',
    'router.pLive': 'Douyin / XHS → Live Photos',
    'router.pBatch': 'Batch + Retry',
    'router.destLabel': 'Destination',
    'router.destPhotos': 'Apple Photos',
    'router.destFolder': 'Local Folder',
    'router.modeLabel': 'Save As',
    'router.modeAuto': 'Auto',
    'router.modePhoto': 'Photo',
    'router.modeVideo': 'Video',
    'router.modeArticle': 'Article',
    'router.modeAudio': 'Audio',
    'router.cmdTitle': 'Generated Shell Command',
    'router.inspectTitle': 'Inspect Route & Expected Output',
    'router.previewTag': 'Simulated Preview',
    'router.kSite': 'Source',
    'router.kEngine': 'Engine',
    'router.kDest': 'Destination',
    'router.kSafety': 'Safety Gate',
    'demos.heading': 'Live Terminal Recordings',
    'demos.sub': 'Recorded from real runs clipping a five-second Vimeo video and archiving a web article offline.',
    'demos.vTitle': 'Save a video clip to a folder',
    'demos.vDesc': "Downloads Blender's Big Buck Bunny test clip via yt-dlp, verifies streams with ffprobe, and saves a standalone MP4.",
    'demos.aTitle': 'Archive a web article offline',
    'demos.aDesc': 'Extracts article content, downloads embedded media into local assets/, and writes article.md alongside standalone article.html.',
    'guards.heading': 'Four Local-First Guarantees',
    'guards.sub': 'Engineered so media never vanishes mid-failure, cloud/BT transfers stay strictly controlled, and secrets never leave your Mac.',
    'guards.g1Tag': 'APPLE PHOTOS & LIVE PHOTOS',
    'guards.g1Title': 'Byte-Verified Stage Cleanup',
    'guards.g1Desc': 'Media is staged under ~/Library/Application Support/linkget/ and verified inside the managed Apple Photos library byte-for-byte before owned staging files are removed — keeping shared originals and recovery receipts protected under formal TLA+ lifecycle invariants.',
    'guards.g2Tag': 'ARTICLES & AI READING',
    'guards.g2Title': 'Offline Archives, Chromium PNGs & Whisper/Vision',
    'guards.g2Desc': 'Save X, WeChat, Toutiao, Zhihu, and web articles to Obsidian-ready Markdown or network-disabled Chromium PNGs, and run local Whisper ASR, Vision OCR, keyframes, summarize, and translate.',
    'guards.g3Tag': 'GO PAN-ENGINE',
    'guards.g3Title': '5 Cloud Drives · No-Upload BT · Read-Only TG',
    'guards.g3Desc': 'Unified Go transfer engine for Baidu, Quark, 123Pan, Mega, and PikPak plus strict no-upload BitTorrent/Magnet/Thunder and read-only Telegram channel/group/Saved access.',
    'guards.g4Tag': 'SECURITY & PRIVACY',
    'guards.g4Title': 'Keychain AES-GCM · Zero Telemetry',
    'guards.g4Desc': 'Encrypt saved sessions with macOS Keychain AES-GCM, redact credentials automatically in error diagnosis, pass --browser none to block browser reads, and rely on zero hosted services.',
    'sites.heading': 'Supported Sites & Transfer Sources',
    'sites.sub': 'Social media, video platforms, offline articles, web stream sniffing, cloud drives, BitTorrent, and Telegram in LinkGet v0.5.0. Filter by category.',
    'sites.tableAria': 'Supported sources table',
    'sites.fAll': 'All Sources',
    'sites.fPhotos': 'Photos',
    'sites.fVideos': 'Videos',
    'sites.fArticles': 'Articles',
    'sites.fAudio': 'Audio',
    'sites.fCloud': 'Cloud / BT / TG',
    'sites.caption': 'Media, article, sniffer, and Go pan-engine sources in LinkGet v0.5.0',
    'sites.colSite': 'Source',
    'sites.colOutputs': 'Supported Content',
    'sites.colStatus': 'Engine / Tier',
    'sites.colNotes': 'Notes',
    'sites.sStable': 'Stable',
    'sites.sTrial': 'Trial',
    'sites.sDev': 'Development',
    'sites.sZeroF12': 'Zero-F12',
    'sites.sSniffer': 'Sniffer',
    'sites.sGoEngine': 'Go pan-engine',
    'sites.sWebName': 'WeChat / Toutiao / Zhihu / Web',
    'sites.sWxChanName': 'WeChat Channels',
    'sites.sSniffName': 'Web Media Sniffer (sniff)',
    'sites.sPanName': 'Baidu / Quark / 123Pan / Mega / PikPak',
    'sites.sBtName': 'BitTorrent / Magnet / Thunder',
    'sites.oX': 'Photos, videos, GIFs, X Articles',
    'sites.nX': 'Auto-detects Articles (Markdown folder or PNG via --photos); supports ≤1MB GIF export (--gif).',
    'sites.oWeb': 'Offline articles',
    'sites.nWeb': 'Writes Obsidian-ready article.md, standalone article.html, content.json, and assets/.',
    'sites.oWxChan': 'Short videos & streams',
    'sites.nWxChan': 'Isolated browser sign-in (linkget auth weixin --browser-login) with zero manual DevTools capture.',
    'sites.oBili': 'Video, multi-P/spaces, Opus, Audio, danmaku, comments',
    'sites.nBili': '--no-pcdn avoids PCDN throttling; visual QR login, ASS/burned danmaku, and comment exports.',
    'sites.oYt': 'Videos, Shorts, playlists, live, comments, Music',
    'sites.nYt': 'Playlist listing (list), live recording (record), comment exports, and auto-audio on music.youtube.com.',
    'sites.oIg': 'Photos, videos, Reels',
    'sites.nIg': 'Completeness check counts source photos and videos across carousels and Reels.',
    'sites.oDy': 'Photo posts, Live Photos, videos',
    'sites.nDy': 'Ranks clean playback streams, pairs still + motion into Live Photos, supports neo/Chrome fallback.',
    'sites.oTt': 'Photo posts, videos',
    'sites.nTt': 'Supports short share links and batch queues.',
    'sites.oXhs': 'Image sets, videos',
    'sites.nXhs': 'Keep full URL including xsec_token query parameters; checkpoints multi-image posts on retry.',
    'sites.oWb': 'Photos, videos',
    'sites.nWb': 'Heuristic selection prefers watermark-free JPEG originals when available.',
    'sites.oSniff': 'Direct MP4/WebM/audio, HLS (.m3u8), DASH (.mpd)',
    'sites.nSniff': 'Static + dynamic browser stream capture across arbitrary public web pages.',
    'sites.oPan': 'Cloud drive shares, folders & files',
    'sites.nPan': 'Detect, parse shares (with passcodes), browse/search, and download via linkget pan.',
    'sites.oBt': '.torrent, magnet:, thunder://',
    'sites.nBt': 'Strict no-upload inspection and file transfers via linkget bt.',
    'sites.oTg': 'Channels, groups & Saved Messages',
    'sites.nTg': 'Read-only dialog browsing, media scanning, and downloads via linkget tg.',
    'sites.oMusic': 'Single tracks with tags & cover',
    'sites.nMusic': 'Public tracks and shares; embeds metadata tags and cover art automatically.',
    'sites.oVimeo': 'Public single videos',
    'sites.nVimeo': 'Supports vimeo.com, player.vimeo.com, dailymotion.com, and dai.ly links.',
    'sites.oGallery': 'Galleries, artworks, pins, short videos',
    'sites.nGallery': 'Supports --items gallery slicing, Kuaishou HEVC preference, and gallery-dl extractors.',
    'sites.footnote': 'Video mode and web sniffing also extend to additional sites supported by your local yt-dlp and browser engine. See the repository README for full details.',
    'install.heading': 'Install & Quick Setup',
    'install.sub': 'Install via Homebrew, launch the native macOS Menu Bar App with one command, or wire the 20-tool MCP server directly into your AI coding agent.',
    'install.tBrew': 'Menu Bar + Homebrew',
    'install.tDefaults': 'CLI, TUI & Defaults',
    'install.tMcp': 'MCP Server (20 Tools)',
    'install.tRay': 'Optional: Raycast',
    'footer.brand': 'LinkGet v0.5.0 · MIT License',
    'footer.note': ' — Local-first macOS Trident workstation. Zero cloud services or telemetry.',
    'footer.home': 'popcornnn.xyz',
    'footer.repo': 'GitHub',
    'footer.release': 'Releases',
    'footer.menubar': 'Menu Bar App',
    'footer.raycast': 'Raycast (Optional)',
    'footer.issues': 'Issues',
    'footer.linuxdo': 'LINUX DO',
  },
  'zh-Hans': {
    'meta.title': 'LinkGet — 本地优先 macOS 菜单栏应用、CLI/暗色 TUI 与 20 工具 MCP 工作台',
    'nav.skip': '跳到正文',
    'nav.showcase': '原生界面',
    'nav.trident': '三叉戟架构',
    'nav.router': '命令路由',
    'nav.demos': '实际录屏',
    'nav.sites': '支持来源',
    'nav.install': '安装配置',
    'nav.studio': '主页',
    'controls.langLabel': 'EN',
    'controls.langAria': '切换界面语言为英文',
    'controls.toLight': '切换到浅色模式',
    'controls.toDark': '切换到深色模式',
    'copy.btn': '复制',
    'copy.done': '已复制',
    'copy.fail': '剪贴板权限不可用',
    'hero.eyebrow': '三叉戟架构 · 本地优先 macOS · MIT',
    'hero.title': '一站式本地 macOS 媒体、网盘、离线文章与 AI Agent 工作台。',
    'hero.sub': '以原生 macOS 菜单栏应用作为主入口，进阶可直入 CLI 与暗色 TUI（内置 Go pan-engine），更通过 20 工具原生 MCP 服务接入 Claude Desktop、Cursor、Codex 与 T3 Code——零遥测、钥匙串加密。',
    'hero.ctaPrimary': '了解三叉戟架构',
    'hero.ctaRouter': '试用命令路由器',
    'hero.ctaRepo': 'GitHub 仓库',
    'hero.ctaRelease': '版本发布',
    'hl.h1Title': '1. macOS 菜单栏应用',
    'hl.h1Sub': '原生弹窗与工作台 · 扫码登录 · 一键复制 MCP',
    'hl.h2Title': '2. CLI 与暗色 TUI',
    'hl.h2Sub': '多线程提速 · 嗅探 · 录播 · 弹幕 · FTS5',
    'hl.h3Title': '3. 原生 MCP（20 工具）',
    'hl.h3Sub': 'Claude Desktop · Cursor · Codex · T3 Code',
    'hl.h4Title': 'Go pan-engine 与 AI 阅读',
    'hl.h4Sub': '五大网盘 · BT · TG · Whisper 语音 · Vision OCR',
    'flow.k1': '01 · macOS 菜单栏应用（全民主力入口）',
    'flow.v1': '轻量原生菜单栏弹窗 + 按需展开的工作台：剪贴板监听、拖放链接、可视化扫码、零 F12 微信视频号、人话错误诊断与一键复制 MCP 配置。',
    'flow.k2': '02 · CLI、暗色 TUI 与 Go pan-engine',
    'flow.v2': '多分片高速下载、B 站避开 PCDN、网页流嗅探、直播录制、弹幕与评论、离线长文、Whisper/Vision 阅读、SQLite FTS5、钥匙串加密，以及百度/夸克/123/Mega/PikPak、BT 与 TG。',
    'flow.k3': '03 · 20 工具原生 MCP 与校验输出',
    'flow.v3': '零外部依赖 stdio JSON-RPC 2.0 MCP 服务直接赋能 AI Agent，并保证 Apple 照片字节级校验、Obsidian 离线归档与可选 Google Drive 备份。',
    'showcase.heading': '原生 macOS 菜单栏与工作台实拍',
    'showcase.sub': 'LinkGet.app 2× Retina 真机实拍：平时安静常驻菜单栏一键保存链接，按需展开工作台管理画质、离线阅读库与 20 工具 MCP 配置，并自动跟随当前语言与深浅色主题切换。',
    'showcase.tDual': '菜单栏 + 收件箱',
    'showcase.tLibrary': '媒体库与 AI 阅读',
    'showcase.tMcp': '20 工具 MCP 中心',
    'showcase.cInboxTitle': 'LinkGet · 收件箱与画质解析',
    'showcase.cInboxDesc': '一键解析 4K HDR 画质、勾选图集或合集分 P，并在同一视窗内实时掌控下载进度。',
    'showcase.cPopTitle': '菜单栏极速弹窗',
    'showcase.cPopDesc': '零多余干扰的菜单栏入口：粘贴链接回车即存至 Apple 照片或指定本地文件夹。',
    'showcase.cLibraryTitle': 'LinkGet · 本地媒体库与离线 AI 阅读',
    'showcase.cLibraryDesc': '本地 SQLite FTS5 毫秒级全文检索已归档长文、语音转录与视频笔记，内置 Markdown 阅读视图。',
    'showcase.cMcpTitle': 'LinkGet · 20 工具原生 MCP 中心',
    'showcase.cMcpDesc': '一键复制适配 Claude Desktop、Cursor、Codex、T3 Code 的标准 stdio MCP 配置，随时查阅全部 20 个工具。',
    'showcase.altInbox': 'LinkGet macOS 工作台实拍：4K HDR 画质选择、Apple 照片目标切换与实时下载队列',
    'showcase.altPopover': 'LinkGet 菜单栏弹窗实拍：粘贴链接、剪贴板自动识别、行内保存目标选择与实时队列',
    'showcase.altLibrary': 'LinkGet 本地媒体库实拍：全文检索、离线长文归档、Markdown 预览与 AI 摘要',
    'showcase.altMcp': 'LinkGet MCP 中心实拍：一键复制客户端配置与 20 个分组原生工具总览',
    'surfaces.heading': '三叉戟架构（Trident Architecture）',
    'surfaces.sub': '三大一等公民入口共享同一套本地引擎：面向所有 macOS 用户的菜单栏应用、面向极客的 CLI 与暗色 TUI，以及面向 AI 时代的 20 工具原生 MCP 护城河。',
    'surfaces.tMenu': '1. macOS 菜单栏应用',
    'surfaces.tCli': '2. CLI 与暗色 TUI',
    'surfaces.tMcp': '3. MCP 服务（20 工具）',
    'surf.tagPrimary': '全民主力入口 · macOS 13+',
    'surf.tagCapture': '零门槛捕获与 Vision 二维码',
    'surf.tagLogin': '零 F12 与人话诊断',
    'surf.tagMcpCopy': '一键接入 AI Agent',
    'surf.mb1Title': '菜单栏常驻 + 原生工作台',
    'surf.mb1Desc': '原生 SwiftUI（LSUIElement）常驻菜单栏不占程序坞，需要管理队列、历史或参数时一键展开简洁的原生工作台。',
    'surf.mb2Title': '剪贴板监听、拖放与 Vision 扫码',
    'surf.mb2Desc': '自动识别社媒分享、微信视频号、磁力与带提取码的网盘链接，支持直接拖放 URL/文件，并可一键调用 Apple Vision 解析剪贴板二维码。',
    'surf.mb3Title': '可视化扫码登录与人话错误诊断',
    'surf.mb3Desc': '内置可视化二维码登录与零 F12 微信视频号独立登录；遇到网络、限速或 Cookie 失效时自动脱敏并给出人话修复建议。',
    'surf.mb4Title': '一键复制 MCP 配置与本地体检',
    'surf.mb4Desc': '直接复制适用于 Claude Desktop、Cursor、Codex、T3 Code 的标准 MCP 配置 JSON，并可在设置内实时查看引擎与登录态健康度。',
    'surf.tagFast': '高速分片与精细控制',
    'surf.tagStreams': '嗅探 · 合集 · 录播 · 弹幕',
    'surf.tagRead': '离线长文与 AI 阅读',
    'surf.tagPan': 'Go pan-engine 与本地库',
    'surf.cli1Title': '多线程提速、编码/HDR、精准裁剪与 GIF',
    'surf.cli1Desc': '多连接分片续传、B 站避开 PCDN（--no-pcdn）、画质/编码/HDR 优选、帧级精准裁剪、封面/字幕内嵌、X ≤1MB GIF 导出、--items 图集筛选与自定义模板。',
    'surf.cli2Title': '网页嗅探、播放列表、直播录制与评论',
    'surf.cli2Desc': '静态/动态嗅探网页直链与 HLS/DASH 流，筛选下载合集与 B 站空间/多 P，防崩溃分片 MP4 录播，烧录 ASS 弹幕，导出 B 站/YouTube 评论。',
    'surf.cli3Title': '离线长文、Whisper 语音与 Vision OCR',
    'surf.cli3Desc': '离线归档 X Articles（Markdown 或 Apple 照片长图）、公众号、头条、知乎与网页，或后台运行 Whisper 转录、关键帧、Vision OCR、摘要与翻译。',
    'surf.cli4Title': '五大网盘、BT、TG、钥匙串加密与 FTS5',
    'surf.cli4Desc': '原生 Go pan-engine 支持百度/夸克/123/Mega/PikPak、严格零上传 BT/磁力/迅雷与只读 Telegram，搭配钥匙串 AES-GCM、SQLite FTS5 全文检索与 Google Drive 备份。',
    'surf.tagMcp1': '媒体与流抓取 · 7 个工具',
    'surf.tagMcp2': 'AI 阅读与本地库 · 4 个工具',
    'surf.tagMcp3': 'Go pan-engine · 3 个工具',
    'surf.tagMcp4': '任务、诊断与引导 · 6 个工具',
    'surf.mcp1Desc': '以及 sniff_media、list_collection、record_live 与 fetch_comments——让 AI Agent 直接探测链接、下载单条/批量媒体、嗅探流、录制直播并导出评论。',
    'surf.mcp2Desc': '提取字幕、Whisper 语音转录、Vision OCR 关键帧与离线文章，调用 Apple Vision 解码二维码，并在本地 SQLite FTS5 媒体库中执行全文检索。',
    'surf.mcp3Desc': '在 Agent 工作流中直接识别与解析百度、夸克、123 云盘、Mega、PikPak 分享链接，以及 .torrent、magnet、thunder:// 与只读 Telegram 链接。',
    'surf.mcp4Desc': '搭配 get_setup_guide 与 diagnose_error——实时查询后台任务、原参数重试、预览暂存清理、体检本地环境，并将报错翻译为清晰的人话方案。',
    'eco.label': '可选生态集成',
    'eco.desc': '习惯在 Raycast 或访达快速操作中启动？LinkGet 同样内置了可选的双命令 Raycast 扩展（lg / lgs）与 macOS 系统分享集成。',
    'eco.raycast': 'Raycast 扩展（可选）',
    'eco.share': 'macOS 分享面板',
    'router.heading': '交互式命令与路由生成器',
    'router.sub': '选择常见场景并切换目标位置或保存类型，实时查看完整的 CLI 命令、路由引擎与预期文件布局。',
    'router.pVideo': 'B 站 / YouTube 提速下载',
    'router.pXArticle': 'X 长文 → 照片 / 笔记库',
    'router.pPan': '网盘 / BT / TG (pan-engine)',
    'router.pRead': 'AI 阅读 (Whisper + Vision)',
    'router.pLive': '抖音 / 小红书实况',
    'router.pBatch': '批量与断点续传',
    'router.destLabel': '保存目标',
    'router.destPhotos': 'Apple 照片',
    'router.destFolder': '本地文件夹',
    'router.modeLabel': '保存类型',
    'router.modeAuto': '自动识别',
    'router.modePhoto': '图片',
    'router.modeVideo': '视频',
    'router.modeArticle': '文章',
    'router.modeAudio': '音频',
    'router.cmdTitle': '生成的 Shell 命令',
    'router.inspectTitle': '路由摘要与预期输出',
    'router.previewTag': '效果预览',
    'router.kSite': '来源',
    'router.kEngine': '路由引擎',
    'router.kDest': '目标位置',
    'router.kSafety': '安全校验',
    'demos.heading': '真实终端录屏',
    'demos.sub': '以下两条录屏直接来自实际运行：分别裁剪保存五秒 Vimeo 视频与离线归档网页文章。',
    'demos.vTitle': '将视频片段保存到本地文件夹',
    'demos.vDesc': '通过 yt-dlp 下载 Blender 《Big Buck Bunny》五秒测试片段，经 ffprobe 检查音画流后写入 MP4。',
    'demos.aTitle': '将网页文章离线归档',
    'demos.aDesc': '抽取正文结构，将插图下载至本地 assets/，并生成 article.md 与独立 article.html。',
    'guards.heading': '四项本地优先保证',
    'guards.sub': '避免半途失败丢失媒体，严控网盘与 BT 传输边界，并确保所有会话凭据绝不离开你的 Mac。',
    'guards.g1Tag': 'APPLE 照片与实况图',
    'guards.g1Title': '字节级核对后清理暂存',
    'guards.g1Desc': '媒体先保存在 ~/Library/Application Support/linkget/ 暂存区，经 Apple 照片托管库逐字节校验并配合 TLA+ 形式化不变量保护后，才清理所属临时副本，同时完整保留共享原文件与恢复回执。',
    'guards.g2Tag': '离线文章与 AI 阅读',
    'guards.g2Title': 'Markdown 归档、禁网长图与 Whisper/Vision',
    'guards.g2Desc': '将 X、公众号、头条、知乎与网页保存为 Obsidian 目录或禁网 Chromium 高清长图，并支持本地 Whisper 转录、Vision OCR、关键帧、摘要与翻译。',
    'guards.g3Tag': 'GO PAN-ENGINE',
    'guards.g3Title': '五大网盘 · 零上传 BT · 只读 Telegram',
    'guards.g3Desc': '统一 Go 传输引擎支持百度、夸克、123 云盘、Mega、PikPak，配合严格零上传 BT/磁力/迅雷与只读 Telegram 频道/群组/收藏夹访问。',
    'guards.g4Tag': '安全与隐私边界',
    'guards.g4Title': '钥匙串 AES-GCM 加密 · 零遥测',
    'guards.g4Desc': '支持 macOS 钥匙串 AES-GCM 加密保存登录态，错误诊断自动脱敏凭据；随时可用 --browser none 关闭浏览器读取，无任何云端服务端。',
    'sites.heading': '支持站点与传输来源',
    'sites.sub': 'LinkGet v0.5.0 覆盖主流社媒、视频平台、离线文章、网页嗅探、五大网盘、BT 与 Telegram，可按类别筛选。',
    'sites.tableAria': '支持来源明细表',
    'sites.fAll': '全部来源',
    'sites.fPhotos': '图片',
    'sites.fVideos': '视频',
    'sites.fArticles': '离线文章',
    'sites.fAudio': '音频 / 音乐',
    'sites.fCloud': '网盘 / BT / TG',
    'sites.caption': 'LinkGet v0.5.0 支持的媒体、文章、嗅探与 Go pan-engine 来源明细',
    'sites.colSite': '来源 / 平台',
    'sites.colOutputs': '支持内容',
    'sites.colStatus': '引擎 / 级别',
    'sites.colNotes': '说明',
    'sites.sStable': '稳定',
    'sites.sTrial': '试验支持',
    'sites.sDev': '开发中',
    'sites.sZeroF12': '零 F12',
    'sites.sSniffer': '嗅探器',
    'sites.sGoEngine': 'Go pan-engine',
    'sites.sWebName': '微信公众号 / 头条 / 知乎 / 网页',
    'sites.sWxChanName': '微信视频号',
    'sites.sSniffName': '网页媒体嗅探 (sniff)',
    'sites.sPanName': '百度 / 夸克 / 123 云盘 / Mega / PikPak',
    'sites.sBtName': 'BitTorrent / 磁力 / 迅雷',
    'sites.oX': '图片、视频、GIF、X Articles 长文',
    'sites.nX': '自动识别长文（输出 Markdown 目录或 --photos 渲染长图）；支持 ≤1MB GIF 压制（--gif）。',
    'sites.oWeb': '离线文章存档',
    'sites.nWeb': '生成适配 Obsidian 的 article.md、独立 article.html、content.json 与本地 assets/。',
    'sites.oWxChan': '短视频与媒体流',
    'sites.nWxChan': '独立浏览器零 F12 登录（linkget auth weixin --browser-login），无需手动抓包。',
    'sites.oBili': '视频、多 P/空间、专栏 Opus、音频、弹幕、评论',
    'sites.nBili': '--no-pcdn 避开限速节点；支持可视化扫码登录、ASS/硬烧录弹幕与评论导出。',
    'sites.oYt': '视频、Shorts、播放列表、直播、评论、Music',
    'sites.nYt': '支持合集列表（list）、直播录播（record）、评论导出与 music.youtube.com 自动音频。',
    'sites.oIg': '图片、视频、Reels',
    'sites.nIg': '图集与 Reels 会在下载前后核对源条目数量，防止漏图。',
    'sites.oDy': '图集、实况照片、视频',
    'sites.nDy': '优选无水印播放流，静动图严格配对封装实况照片，支持 neo / Chrome 回退。',
    'sites.oTt': '图文帖、短视频',
    'sites.nTt': '直接支持客户端短分享链接与并发批量队列。',
    'sites.oXhs': '图集、视频',
    'sites.nXhs': '请保留包含 xsec_token 的完整链接；多图帖按资源设检查点以支持续传。',
    'sites.oWb': '图片、视频',
    'sites.nWb': '按启发式规则优先挑选无水印 JPEG 原图。',
    'sites.oSniff': '直链 MP4/WebM/音频、HLS (.m3u8)、DASH (.mpd)',
    'sites.nSniff': '静态解析 + 动态浏览器嗅探公开网页中的音视频流。',
    'sites.oPan': '网盘分享、目录与文件',
    'sites.nPan': '通过 linkget pan 实现链接识别、带密码解析、目录浏览搜索与高速下载。',
    'sites.oBt': '.torrent、magnet:、thunder://',
    'sites.nBt': '通过 linkget bt 进行严格零上传（no-upload）解析与下载。',
    'sites.oTg': '频道、群组与收藏夹（Saved）',
    'sites.nTg': '通过 linkget tg 只读浏览会话、扫描媒体与导出文件。',
    'sites.oMusic': '单曲音频（自动写入标签与封面）',
    'sites.nMusic': '支持公开单曲与分享链接，自动嵌入元数据标签与专辑封面。',
    'sites.oVimeo': '公开单个视频',
    'sites.nVimeo': '支持 vimeo.com、player.vimeo.com、dailymotion.com 与 dai.ly 链接。',
    'sites.oGallery': '图集、插画、Pin、短视频',
    'sites.nGallery': '支持 --items 图集按序号截取、快手 HEVC 优先与 gallery-dl 解析器。',
    'sites.footnote': '视频模式与网页嗅探同样可扩展至本机 yt-dlp 与浏览器引擎支持的其他公开网站。完整说明请参阅仓库 README。',
    'install.heading': '安装与快速上手',
    'install.sub': '一条 Homebrew 命令安装完成，随后一条命令装好原生 macOS 菜单栏应用，或直接将 20 工具 MCP 服务接入你的 AI 编程助手。',
    'install.tBrew': '菜单栏 + Homebrew',
    'install.tDefaults': 'CLI、TUI 与默认项',
    'install.tMcp': 'MCP 服务（20 工具）',
    'install.tRay': '可选：Raycast 扩展',
    'footer.brand': 'LinkGet v0.5.0 · MIT 开源协议',
    'footer.note': ' — 本地优先 macOS 三叉戟工作台。无云端服务，零遥测。',
    'footer.home': 'popcornnn.xyz',
    'footer.repo': 'GitHub',
    'footer.release': '版本发布',
    'footer.menubar': '菜单栏应用',
    'footer.raycast': 'Raycast（可选）',
    'footer.issues': '反馈 Issue',
    'footer.linuxdo': 'LINUX DO',
  },
};

let activeLang = 'en';
const routerState = {
  preset: 'video',
  dest: 'folder',
  mode: 'video',
};

function allowedDestsForState(presetKey, mode) {
  const preset = PRESETS[presetKey] || PRESETS.video;
  if (mode === 'audio') {
    return preset.allowedDests.filter((d) => d !== 'photos');
  }
  return preset.allowedDests.slice();
}

function allowedModesForState(presetKey) {
  const preset = PRESETS[presetKey] || PRESETS.video;
  return preset.allowedModes.slice();
}

function announce(msg) {
  const region = document.getElementById('live-status');
  if (!region) return;
  region.textContent = '';
  window.setTimeout(() => {
    region.textContent = msg;
  }, 20);
}

function resolveRouterNote(presetKey, dict, dest, mode) {
  if (mode === 'photo' || mode === 'video' || mode === 'audio') {
    return dict[mode] || dict[dest] || dict.folder;
  }
  if (presetKey === 'xarticle' || presetKey === 'live' || presetKey === 'video' || presetKey === 'batch') {
    return dest === 'photos' ? dict.photos : dict.folder;
  }
  return dict.folder;
}

function buildCommandAndPreview() {
  const preset = PRESETS[routerState.preset] || PRESETS.video;
  const lang = activeLang === 'zh-Hans' ? 'zh-Hans' : 'en';
  const isZh = lang === 'zh-Hans';

  // Enforce valid constraints defensively
  const validModes = allowedModesForState(routerState.preset);
  if (!validModes.includes(routerState.mode)) {
    routerState.mode = preset.defaultMode;
  }
  const validDests = allowedDestsForState(routerState.preset, routerState.mode);
  if (!validDests.includes(routerState.dest)) {
    routerState.dest = validDests[0] || 'folder';
  }

  const mode = routerState.mode;
  const dest = routerState.dest;
  const effectiveMode = mode === 'auto' ? (preset.defaultKind || 'auto') : mode;
  const folderPath =
    effectiveMode === 'article'
      ? '~/Vault/Clippings'
      : effectiveMode === 'audio'
        ? '~/Music'
        : effectiveMode === 'read'
          ? './notes'
          : '~/Downloads';

  let cmd = '';
  if (preset.isPan) {
    cmd =
      `linkget pan get '${preset.url}' --folder ${folderPath}\n` +
      `# Also supports strict no-upload BT and read-only Telegram:\n` +
      `linkget bt get 'magnet:?xt=urn:btih:...' --folder ${folderPath}\n` +
      `linkget tg dialogs`;
  } else if (preset.isRead) {
    cmd =
      `linkget read '${preset.url}' --folder ${folderPath}\n` +
      `# Summarize or translate once background Whisper + Vision finishes:\n` +
      `linkget read summarize ${folderPath}`;
  } else if (preset.isBatch) {
    const parts = ['linkget batch', preset.url];
    if (mode === 'audio') parts.push('--audio');
    else if (mode !== 'auto') parts.push(`--as ${mode}`);
    parts.push(dest === 'photos' ? '--photos' : `--folder ${folderPath}`);
    cmd = parts.join(' ') + '\n# If any link times out, resume with preserved flags:\nlinkget retry';
  } else if (routerState.preset === 'live' && dest === 'photos' && mode === 'auto') {
    cmd = `linkget '${preset.url}' --photos --live-photos`;
  } else if (routerState.preset === 'video' && mode !== 'audio') {
    const parts = ['linkget', `'${preset.url}'`];
    if (mode !== 'auto') parts.push(`--as ${mode}`);
    parts.push('--no-pcdn', '--codec compat');
    parts.push(dest === 'photos' ? '--photos' : `--folder ${folderPath}`);
    cmd = parts.join(' ');
  } else {
    const parts = ['linkget', `'${preset.url}'`];
    if (mode === 'audio') {
      parts.push('--audio');
    } else if (mode !== 'auto') {
      parts.push(`--as ${mode}`);
    }
    if (dest === 'photos') {
      parts.push('--photos');
    } else {
      parts.push(`--folder ${folderPath}`);
    }
    cmd = parts.join(' ');
  }

  const cmdEl = document.getElementById('router-command');
  const noteEl = document.getElementById('router-note');
  const siteEl = document.getElementById('router-site');
  const engineEl = document.getElementById('router-engine');
  const badgeEl = document.getElementById('router-engine-badge');
  const destEl = document.getElementById('router-dest');
  const safetyEl = document.getElementById('router-safety');
  const outEl = document.getElementById('router-output');

  if (cmdEl) cmdEl.textContent = cmd;
  if (siteEl) siteEl.textContent = preset.site;

  let engineLabel = preset.engines[dest] || preset.engines.folder;
  if (mode === 'audio' && !preset.isBatch) engineLabel = 'yt-dlp + ffmpeg audio';
  else if (mode === 'video' && !preset.isBatch && routerState.preset !== 'video') {
    engineLabel = dest === 'photos' ? 'yt-dlp -> Photos import' : 'yt-dlp + ffprobe';
  } else if (routerState.preset === 'live' && mode === 'photo') {
    engineLabel = 'native-douyin';
  }
  if (engineEl) engineEl.textContent = engineLabel;
  if (badgeEl) {
    const tag = preset.isPan ? 'pan / bt / tg' : preset.isRead ? 'read · background' : dest === 'photos' ? '--photos' : '--folder';
    badgeEl.textContent = `${preset.site} · ${tag}`;
  }

  if (noteEl) {
    const dict = preset.notes[lang] || preset.notes.en;
    noteEl.textContent = resolveRouterNote(routerState.preset, dict, dest, mode);
  }

  const xArticlePhotos = routerState.preset === 'xarticle' && dest === 'photos';
  const livePhotosActive = routerState.preset === 'live' && dest === 'photos' && mode === 'auto';

  if (destEl) {
    if (dest === 'photos') {
      destEl.textContent = isZh ? 'Apple 照片图库（macOS Photos）' : 'Apple Photos Library';
    } else {
      destEl.textContent = folderPath;
    }
  }

  if (safetyEl) {
    if (preset.isPan) {
      safetyEl.textContent = isZh ? '零上传 BT · 只读 TG · 钥匙串加密凭据' : 'no-upload BT · read-only TG · Keychain AES-GCM';
    } else if (preset.isRead) {
      safetyEl.textContent = isZh ? '后台检查点单调性 · 断连可 read retry' : 'monotonic read checkpoints · resumable via read retry';
    } else if (preset.isBatch) {
      safetyEl.textContent = isZh ? '单站限流 + 保留原参数 retry' : 'per-site rate cap + checkpointed retry';
    } else if (xArticlePhotos) {
      safetyEl.textContent = isZh ? '禁网 Chromium 渲染 + 字节校验清理' : 'network-disabled Chromium + byte-verified cleanup';
    } else if (dest === 'photos') {
      safetyEl.textContent = isZh ? '托管副本字节一致性校验' : 'byte-for-byte Photos library verification';
    } else {
      safetyEl.textContent = isZh ? 'ffprobe 完整度检查 + SQLite FTS5 入库' : 'ffprobe completeness check + SQLite FTS5 index';
    }
  }

  if (outEl) {
    if (preset.isPan) {
      outEl.textContent = isZh
        ? `${folderPath}/\n├─ 来自百度/夸克/123/Mega/PikPak、BT 或 TG 的文件\n└─ 自动写入本地 SQLite FTS5 媒体库，支持 linkget search 检索`
        : `${folderPath}/\n├─ Verified files from Baidu/Quark/123/Mega/PikPak, BT, or TG\n└─ Indexed in local SQLite FTS5 library (linkget search)`;
    } else if (preset.isRead) {
      outEl.textContent = isZh
        ? `${folderPath}/<Task>/\n├─ transcript.md（Whisper ASR / 字幕）\n├─ keyframes/（关键帧 + Apple Vision OCR）\n└─ content.json（供 summarize / translate 与 MCP 读取）`
        : `${folderPath}/<Task>/\n├─ transcript.md (Whisper ASR / subtitles)\n├─ keyframes/ (frames + Apple Vision OCR)\n└─ content.json (ready for summarize, translate, or MCP)`;
    } else if (preset.isBatch) {
      outEl.textContent = isZh
        ? `任务回执 + 分条目检查点\n├─ ${dest === 'photos' ? 'Apple 照片导入清单' : `${folderPath}/`}\n└─ 若出现暂时性限流，linkget retry 自动沿用 ${dest === 'photos' ? '--photos' : `--folder ${folderPath}`}`
        : `Job receipt + per-item checkpoints\n├─ ${dest === 'photos' ? 'Apple Photos verified imports' : `${folderPath}/`}\n└─ Transient errors resume via linkget retry keeping ${dest === 'photos' ? '--photos' : `--folder ${folderPath}`}`;
    } else if (xArticlePhotos) {
      outEl.textContent = isZh
        ? 'Apple 照片图库\n└─ 2026-11-27-user-article.png（禁网 Chromium 本地渲染）\n逐字节核对后，仅删除 Linkget 创建的临时副本。'
        : 'Apple Photos Library\n└─ 2026-11-27-user-article.png (offline Chromium render)\nOnly Linkget’s temporary copy is removed after byte verification.';
    } else if (effectiveMode === 'article') {
      outEl.textContent = `${folderPath}/<Article Title>/\n├─ article.md\n├─ article.html\n├─ content.txt\n├─ content.json\n├─ assets/\n└─ source/`;
    } else if (effectiveMode === 'audio') {
      outEl.textContent = `${folderPath}/\n└─ Track Title (tagged audio stream + embedded cover)`;
    } else if (livePhotosActive) {
      outEl.textContent = isZh
        ? 'Apple 照片图库\n├─ Live_Photo_01.HEIC + .MOV（已配对实况）\n└─ Live_Photo_02.HEIC + .MOV\n逐字节核对后，仅删除 Linkget 创建的临时副本。'
        : 'Apple Photos Library\n├─ Live_Photo_01.HEIC + .MOV (paired motion)\n└─ Live_Photo_02.HEIC + .MOV\nOnly Linkget’s temporary copy is removed after byte verification.';
    } else if (dest === 'photos') {
      outEl.textContent = isZh
        ? 'Apple 照片图库\n└─ 已导入 Apple 照片并逐字节核对'
        : 'Apple Photos Library\n└─ Imported asset verified byte-for-byte in managed library';
    } else {
      outEl.textContent = `${folderPath}/\n└─ media_file.${effectiveMode === 'video' ? 'mp4' : 'jpg'} (completeness verified + FTS5 indexed)`;
    }
  }
}

function initRouter() {
  const presetTabs = Array.from(document.querySelectorAll('#router-presets [role="tab"]'));
  const destButtons = Array.from(document.querySelectorAll('[data-dest]'));
  const modeButtons = Array.from(document.querySelectorAll('[data-mode]'));
  const routerPanel = document.getElementById('router-panel');

  function syncRouterButtons() {
    const validModes = allowedModesForState(routerState.preset);
    if (!validModes.includes(routerState.mode)) {
      routerState.mode = PRESETS[routerState.preset].defaultMode;
    }
    const validDests = allowedDestsForState(routerState.preset, routerState.mode);
    if (!validDests.includes(routerState.dest)) {
      routerState.dest = validDests[0] || 'folder';
    }

    presetTabs.forEach((tab) => {
      const active = tab.getAttribute('data-preset') === routerState.preset;
      tab.setAttribute('aria-selected', active ? 'true' : 'false');
      tab.tabIndex = active ? 0 : -1;
      if (active && routerPanel) {
        routerPanel.setAttribute('aria-labelledby', tab.id);
      }
    });
    destButtons.forEach((btn) => {
      const dest = btn.getAttribute('data-dest');
      const allowed = dest ? validDests.includes(dest) : false;
      btn.disabled = !allowed;
      btn.setAttribute('aria-pressed', allowed && dest === routerState.dest ? 'true' : 'false');
    });
    modeButtons.forEach((btn) => {
      const mode = btn.getAttribute('data-mode');
      const allowed = mode ? validModes.includes(mode) : false;
      btn.disabled = !allowed;
      btn.setAttribute('aria-pressed', allowed && mode === routerState.mode ? 'true' : 'false');
    });
    buildCommandAndPreview();
  }

  presetTabs.forEach((tab, idx) => {
    tab.addEventListener('click', () => {
      const key = tab.getAttribute('data-preset');
      if (!key || !PRESETS[key]) return;
      routerState.preset = key;
      routerState.dest = PRESETS[key].defaultDest;
      routerState.mode = PRESETS[key].defaultMode;
      syncRouterButtons();
    });
    tab.addEventListener('keydown', (ev) => {
      let next = -1;
      if (ev.key === 'ArrowRight') next = (idx + 1) % presetTabs.length;
      else if (ev.key === 'ArrowLeft') next = (idx - 1 + presetTabs.length) % presetTabs.length;
      else if (ev.key === 'Home') next = 0;
      else if (ev.key === 'End') next = presetTabs.length - 1;
      if (next >= 0) {
        ev.preventDefault();
        presetTabs[next].click();
        presetTabs[next].focus();
      }
    });
  });

  destButtons.forEach((btn) => {
    btn.addEventListener('click', () => {
      if (btn.disabled) return;
      const dest = btn.getAttribute('data-dest');
      if (!dest) return;
      routerState.dest = dest;
      syncRouterButtons();
    });
  });

  modeButtons.forEach((btn) => {
    btn.addEventListener('click', () => {
      if (btn.disabled) return;
      const mode = btn.getAttribute('data-mode');
      if (!mode) return;
      routerState.mode = mode;
      syncRouterButtons();
    });
  });

  syncRouterButtons();
}

function getRenderedTheme() {
  const meta = document.querySelector('meta[name="color-scheme"]');
  if (meta && (meta.content === 'dark' || meta.content === 'light')) {
    return meta.content;
  }
  return window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light';
}

function syncShowcaseAssets() {
  const langCode = activeLang === 'zh-Hans' ? 'zh' : 'en';
  const theme = getRenderedTheme();
  const dict = I18N[activeLang] || I18N.en;
  document.querySelectorAll('img[data-showcase]').forEach((img) => {
    const key = img.getAttribute('data-showcase');
    if (!key) return;
    const nextSrc = `./assets/showcase/${key}-${langCode}-${theme}.webp?v=0.5.0`;
    if (img.getAttribute('src') !== nextSrc) {
      img.setAttribute('src', nextSrc);
    }
    const altKey = img.getAttribute('data-alt-key');
    if (altKey && Object.hasOwn(dict, altKey)) {
      img.setAttribute('alt', dict[altKey]);
    }
  });
}

function initThemeToggle() {
  const btn = document.getElementById('theme-toggle');
  const meta = document.querySelector('meta[name="color-scheme"]');
  if (!btn || !meta) return;

  const systemDarkMQ = window.matchMedia('(prefers-color-scheme: dark)');

  function syncThemeAria() {
    const dict = I18N[activeLang] || I18N.en;
    const isDark = getRenderedTheme() === 'dark';
    btn.setAttribute('aria-label', isDark ? dict['controls.toLight'] : dict['controls.toDark']);
    syncShowcaseAssets();
  }

  btn.addEventListener('click', () => {
    const sys = systemDarkMQ.matches ? 'dark' : 'light';
    const next = getRenderedTheme() === 'dark' ? 'light' : 'dark';
    try {
      if (next !== sys) {
        localStorage.setItem('linkget.theme', next);
        meta.content = next;
      } else {
        localStorage.removeItem('linkget.theme');
        meta.content = 'light dark';
      }
    } catch {
      meta.content = next;
    }
    syncThemeAria();
    const isZh = activeLang === 'zh-Hans';
    announce(
      next === 'dark'
        ? (isZh ? '已切换到深色模式' : 'Dark theme enabled')
        : (isZh ? '已切换到浅色模式' : 'Light theme enabled')
    );
  });

  systemDarkMQ.addEventListener('change', syncThemeAria);

  window.addEventListener('storage', (ev) => {
    if (ev.key !== 'linkget.theme') return;
    meta.content = ev.newValue === 'light' || ev.newValue === 'dark' ? ev.newValue : 'light dark';
    syncThemeAria();
  });

  syncThemeAria();
}

function applyLanguage(lang, { rebuildRouter = true } = {}) {
  const next = lang === 'zh-Hans' ? 'zh-Hans' : 'en';
  activeLang = next;
  document.documentElement.lang = next;
  const dict = I18N[next];
  if (dict['meta.title']) {
    document.title = dict['meta.title'];
  }
  document.querySelectorAll('[data-i18n]').forEach((el) => {
    const key = el.getAttribute('data-i18n');
    if (key && Object.hasOwn(dict, key)) {
      el.textContent = dict[key];
    }
  });
  const langBtn = document.getElementById('lang-toggle');
  if (langBtn && dict['controls.langAria']) {
    langBtn.setAttribute('aria-label', dict['controls.langAria']);
  }
  const tableRegion = document.getElementById('sites-table-region');
  if (tableRegion && dict['sites.tableAria']) {
    tableRegion.setAttribute('aria-label', dict['sites.tableAria']);
  }
  const themeBtn = document.getElementById('theme-toggle');
  const meta = document.querySelector('meta[name="color-scheme"]');
  if (themeBtn && meta) {
    const sysDark = window.matchMedia('(prefers-color-scheme: dark)').matches;
    const isDark = meta.content === 'dark' || (meta.content !== 'light' && sysDark);
    themeBtn.setAttribute('aria-label', isDark ? dict['controls.toLight'] : dict['controls.toDark']);
  }
  if (rebuildRouter) {
    buildCommandAndPreview();
  }
  syncShowcaseAssets();
}

function initLanguageToggle() {
  const btn = document.getElementById('lang-toggle');
  applyLanguage(document.documentElement.lang, { rebuildRouter: false });
  if (!btn) return;
  btn.addEventListener('click', () => {
    const target = activeLang === 'zh-Hans' ? 'en' : 'zh-Hans';
    try {
      localStorage.setItem('linkget.lang', target);
    } catch {}
    applyLanguage(target, { rebuildRouter: true });
    announce(target === 'zh-Hans' ? '已切换为中文' : 'Switched to English');
  });
}

function initTabs() {
  document.querySelectorAll('[data-tabs-widget]').forEach((widget) => {
    const tabs = Array.from(widget.querySelectorAll('[role="tab"]'));
    const panels = Array.from(widget.querySelectorAll(':scope > [role="tabpanel"]'));

    function selectTab(targetTab, { focusTab = false } = {}) {
      if (!targetTab) return;
      tabs.forEach((tab) => {
        const isSel = tab === targetTab;
        tab.setAttribute('aria-selected', isSel ? 'true' : 'false');
        tab.tabIndex = isSel ? 0 : -1;
        tab.toggleAttribute('focusgroupstart', isSel);
      });
      panels.forEach((panel) => {
        const match = panel.getAttribute('aria-labelledby') === targetTab.id;
        if (match) {
          panel.removeAttribute('hidden');
          panel.tabIndex = 0;
        } else {
          panel.setAttribute('hidden', 'until-found');
          panel.removeAttribute('tabindex');
        }
      });
      if (focusTab) {
        targetTab.focus();
      }
    }

    tabs.forEach((tab, idx) => {
      tab.addEventListener('click', () => selectTab(tab));
      tab.addEventListener('keydown', (ev) => {
        let nextIdx = -1;
        if (ev.key === 'ArrowRight') nextIdx = (idx + 1) % tabs.length;
        else if (ev.key === 'ArrowLeft') nextIdx = (idx - 1 + tabs.length) % tabs.length;
        else if (ev.key === 'Home') nextIdx = 0;
        else if (ev.key === 'End') nextIdx = tabs.length - 1;
        if (nextIdx >= 0) {
          ev.preventDefault();
          selectTab(tabs[nextIdx], { focusTab: true });
        }
      });
    });

    panels.forEach((panel) => {
      panel.addEventListener('beforematch', () => {
        const ownerTab = tabs.find((t) => t.id === panel.getAttribute('aria-labelledby'));
        if (ownerTab) selectTab(ownerTab);
      });
    });
  });
}

function initSitesFilter() {
  const bar = document.getElementById('sites-filters');
  const rows = Array.from(document.querySelectorAll('#sites-body tr'));
  if (!bar || !rows.length) return;
  const buttons = Array.from(bar.querySelectorAll('button[data-filter]'));

  function applyFilter(targetBtn, { focusBtn = false } = {}) {
    const filter = targetBtn.getAttribute('data-filter') || 'all';
    buttons.forEach((b) => {
      const active = b === targetBtn;
      b.setAttribute('aria-pressed', active ? 'true' : 'false');
      b.tabIndex = active ? 0 : -1;
    });
    rows.forEach((row) => {
      const cats = (row.getAttribute('data-cat') || '').split(/\s+/);
      row.hidden = filter !== 'all' && !cats.includes(filter);
    });
    if (focusBtn) {
      targetBtn.focus();
    }
  }

  buttons.forEach((btn, idx) => {
    btn.addEventListener('click', () => applyFilter(btn));
    btn.addEventListener('keydown', (ev) => {
      let nextIdx = -1;
      if (ev.key === 'ArrowRight') nextIdx = (idx + 1) % buttons.length;
      else if (ev.key === 'ArrowLeft') nextIdx = (idx - 1 + buttons.length) % buttons.length;
      else if (ev.key === 'Home') nextIdx = 0;
      else if (ev.key === 'End') nextIdx = buttons.length - 1;
      if (nextIdx >= 0) {
        ev.preventDefault();
        applyFilter(buttons[nextIdx], { focusBtn: true });
      }
    });
  });
}

function initCopyButtons() {
  const timers = new WeakMap();
  document.querySelectorAll('[data-copy-target]').forEach((btn) => {
    btn.addEventListener('click', async () => {
      const targetId = btn.getAttribute('data-copy-target');
      const target = targetId ? document.getElementById(targetId) : null;
      if (!target) return;
      const text = target.textContent || '';
      const dict = I18N[activeLang] || I18N.en;
      const origKey = btn.getAttribute('data-i18n') || 'copy.btn';
      try {
        await navigator.clipboard.writeText(text);
        btn.textContent = dict['copy.done'];
        announce(dict['copy.done']);
        const prevTimer = timers.get(btn);
        if (prevTimer) window.clearTimeout(prevTimer);
        const timer = window.setTimeout(() => {
          btn.textContent = (I18N[activeLang] || I18N.en)[origKey];
          timers.delete(btn);
        }, 1600);
        timers.set(btn, timer);
      } catch {
        announce(dict['copy.fail']);
      }
    });
  });
}

function initScrollRevealFallback() {
  const nativeSupported =
    typeof CSS !== 'undefined' &&
    typeof CSS.supports === 'function' &&
    CSS.supports('(animation-timeline: view()) and (animation-range: entry)');
  if (nativeSupported) return;
  if (!window.matchMedia('(prefers-reduced-motion: no-preference)').matches) return;

  const blocks = document.querySelectorAll('.reveal-block');
  if (!blocks.length || typeof IntersectionObserver === 'undefined') return;

  blocks.forEach((el) => el.classList.add('reveal-fallback'));
  const observer = new IntersectionObserver(
    (entries) => {
      for (const entry of entries) {
        if (entry.isIntersecting) {
          entry.target.classList.add('is-visible');
          observer.unobserve(entry.target);
        }
      }
    },
    { threshold: 0.12 }
  );
  blocks.forEach((el) => observer.observe(el));
}

document.addEventListener('DOMContentLoaded', () => {
  initLanguageToggle();
  initThemeToggle();
  initRouter();
  initTabs();
  initSitesFilter();
  initCopyButtons();
  initScrollRevealFallback();
});
