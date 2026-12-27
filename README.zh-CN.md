# LinkGet

[English](README.md) · **简体中文**

**官网：** [linkget.popcornnn.xyz](https://linkget.popcornnn.xyz) · **社区：** [LINUX DO](https://linux.do/)

[![LINUX DO](https://img.shields.io/badge/LINUX-DO-FFB003.svg)](https://linux.do/) [![License: MIT](https://img.shields.io/badge/License-MIT-5E6AD2.svg)](LICENSE)

**面向 macOS 的本地优先媒体、网盘、离线文章与 AI 阅读工作台**（`MIT` · `v0.5.1`），基于**三叉戟架构（Trident Architecture）**构建——无云端托管、零遥测、macOS 钥匙串 AES-GCM 会话加密，且 Apple 照片导入均经过字节级一致性校验。

```mermaid
flowchart TB
    subgraph TRIDENT["三叉戟架构（Trident Architecture）— 三大核心入口"]
        direction LR
        M["1. macOS 菜单栏应用 (LinkGet)\n全民主力入口 · 剪贴板监听与拖放\n原生工作区 · 可视化扫码 · 一键复制 MCP"]
        C["2. CLI 与暗色 TUI (linkget / linkget tui)\n极客工作台 · 多线程提速 · 网页嗅探 · 录播 · 评论\n离线文章 · AI 阅读 · Go pan-engine 网盘/BT/TG"]
        A["3. 原生 MCP 服务 (linkget mcp)\nAI 时代护城河 · 20 个标准 stdio JSON-RPC 工具\nClaude Desktop · Cursor · Codex · T3 Code"]
    end

    subgraph CORE["本地优先核心引擎（零遥测）"]
        direction LR
        E1["媒体与文章\nyt-dlp · gallery-dl · 原生解析 · 嗅探 · Chromium"]
        E2["Go pan-engine\n百度网盘 · 夸克网盘 · 123云盘 · Mega · PikPak · BT · Telegram"]
        E3["AI 阅读与本地库\nWhisper 语音 · Vision OCR/二维码 · SQLite FTS5 · 钥匙串"]
    end

    M --> CORE
    C --> CORE
    A --> CORE
    CORE --> D1["Apple 照片（含实况照片与 X Article 高清长图）"]
    CORE --> D2["本地文件夹 / Obsidian 笔记库 / Google Drive"]
```

---

## 三叉戟架构

### 1. macOS 菜单栏应用（`LinkGet`）— 面向所有 macOS 用户的主入口

使用 SwiftUI 原生开发（支持 macOS 13+，`LSUIElement` 常驻菜单栏不占程序坞），轻量菜单栏弹窗搭配按需呼出的主窗口：

主窗口只有一个输入框：粘贴链接按回车就保存，输入文字就搜索保存过的内容。粘贴媒体链接后自动预览画质和封面（可能会通过 HTTPS 加载缩略图），不用等预览完成也能保存，还可以改存储位置、画质，或选图选集。网盘、磁力和 Telegram 链接会直接列出文件。点加号可识别剪贴板二维码、打开种子文件，或输入频道名和 `saved` 查看收藏。

保存过的内容按日期显示在下面，可以看封面或列表。选中一项就能看详情、离线读文章，或按空格键快速查看。封面以小尺寸 JPEG 缓存在本机，导入照片或移走原文件后仍可显示。账号、偏好、AI 工具和帮助都在同一个设置页（**⌘,**）。**⌘F** 回到输入框，**⌘K** 搜索命令。macOS 26 及以上，两个窗口都使用液态玻璃外观。

- **零门槛捕获：** 剪贴板自动识别、URL/文件拖放、全局快捷键（`⌥⌘L`），以及基于 Apple Vision 的**一键识别剪贴板二维码**。
- **可视化扫码与零 F12 登录：** 图形化二维码登录（B站及网盘），以及**无需打开 F12** 的视频号独立浏览器登录（`weixin`）。
- **人话级错误诊断：** 自动对凭据脱敏，将晦涩的解析器、网络与 Cookie 报错翻译为清晰的排查与修复建议。
- **让 AI 自己装好：** 在「设置 → AI 工具」复制一段 prompt，发给任意 AI agent，它会自己接好 LinkGet。
- **一条命令安装（Apple 芯片）：**
  ```sh
  linkget install-menubar
  ```
  源码构建与打包细节请参阅 [macos/MenuBar/README.md](macos/MenuBar/README.md)。

### 2. CLI 与暗色 TUI（`linkget` / `linkget tui`）— 面向进阶用户与自动化

所有能力均可在**暗色终端界面（Dark TUI）**（`linkget tui`）中交互操作，也可通过命令行脚本化调用（`--non-interactive --json`）：

- **全能高速媒体下载：** 多连接分片下载与断点续传（`--connections`、`--fragment-threads`）、B站避开 PCDN 限速节点（`--no-pcdn`）、画质/编码/HDR 精细控制（`--quality`、`--codec`、`--no-hdr`）、帧级精准裁剪（`--clip --clip-accurate`）、封面与字幕保存/内嵌（`--save-cover`、`--embed-cover`、`--save-subs`、`--embed-subs`）、X ≤1MB GIF 自动压制（`--gif`、`--gif-max-size`）、图集按序号筛选（`--items`），以及自定义子目录与命名模板（`--subfolder`、`--filename-template`）。
- **视频号与网页媒体嗅探：** 零 F12 视频号登录（`linkget auth weixin --browser-login`），以及静态/动态网页媒体流嗅探（`linkget sniff URL`、`--sniff`），直接捕获视频、音频、HLS 与 DASH 流。
- **合集列表、直播录制、弹幕与评论：** 浏览筛选并下载播放列表、频道与 B站空间/收藏夹/多 P 合集（`linkget list URL`）；防崩溃分片 MP4 直播录播（`linkget record URL`）；B站 ASS 弹幕与硬烧录（`--danmaku ass|burn`）；B站/YouTube 评论导出 HTML、XLSX、CSV、Markdown（`linkget comments URL`）。
- **离线长文归档与 Obsidian 剪藏：** 自动离线归档 **X Articles**、**微信公众号**、**今日头条**、**知乎**及公开网页文章，输出 `article.md`、自包含 `article.html`、`content.json` 与本地 `assets/`；X Articles 还支持渲染高清长图直接导入 Apple 照片（`--photos`）。
- **AI 内容阅读（`linkget read`）：** 后台管线提取字幕、Whisper 语音转录（ASR）、macOS Vision OCR、视频关键帧，以及附带原文定位的 `summarize` 摘要与 `translate` 翻译（[docs/READ.md](docs/READ.md)）。
- **安全加密、Vision 二维码、SQLite FTS5 媒体库与云备份：** macOS 钥匙串 AES-GCM 会话加密（`linkget auth --encrypt-sessions`）、Apple Vision 二维码识别（`linkget qr --clipboard`）、本地 SQLite FTS5 全文检索媒体库（`linkget search`、`linkget history`、`linkget folders`、`linkget info`）及 Google Drive 备份（`linkget cloud`、`--upload-gdrive`）。
- **Go `pan-engine`（网盘 · BT/磁力 · Telegram）：** 内置高性能 Go 传输引擎并与 `linkget` 无缝联动：
  - **五大网盘（`linkget pan`）：** 百度网盘、夸克网盘、123云盘、Mega、PikPak（链接识别、分享解析、登录、浏览搜索与下载）。
  - **BT / 磁力 / 迅雷（`linkget bt`）：** 严格零上传（no-upload）解析与下载 `.torrent`、`magnet:`、`thunder://`。
  - **Telegram（`linkget tg`）：** 只读浏览频道、群组与收藏夹（Saved Messages），支持扫描与媒体导出。

### 3. 原生 MCP 服务（`linkget mcp`，20 个工具）— AI 时代的护城河

零额外依赖的 Python 标准库 JSON-RPC 2.0 stdio MCP 服务，原生暴露 **20 个工具**，让 **Claude Desktop**、**Cursor**、**Codex** 与 **T3 Code** 直接调用 LinkGet 完成链接探测、媒体下载、流嗅探、网盘/BT/TG 解析、音视频与文章阅读、本地库检索及报错诊断：

| 分类 | 工具列表（共 20 个） |
| --- | --- |
| **探测与媒体下载** | `inspect_url`、`download_media`、`batch_download`、`sniff_media`、`list_collection`、`record_live`、`fetch_comments` |
| **AI 阅读与本地库** | `read_content`、`scan_qr`、`search_library`、`get_history` |
| **Go `pan-engine`（网盘 / BT / TG）** | `pan_providers`、`pan_detect`、`pan_parse_share` |
| **任务管理、健康与引导** | `get_task`、`retry_task`、`clean_stages`、`doctor`、`get_setup_guide`、`diagnose_error` |

把这段话发给你的 AI agent，它会自己接好 LinkGet。菜单栏应用的「设置 → AI 工具」里也能一键复制。

```text
请把 LinkGet 接到你自己身上。装好以后，我发链接给你，你就能直接下载、阅读和搜索。

LinkGet 是这台 Mac 上的命令行工具，自带 MCP server（stdio）：
- 命令：linkget
- 参数：mcp

请你自己完成，不要让我手动改文件：
1. 确认命令能运行。如果找不到，先执行 brew install Popcornnnnnnnn/tap/linkget，再用装好的路径。如果你运行不了这台 Mac 上的命令，直接告诉我，到此为止。
2. 判断你自己是哪个 AI 工具（只装给你自己，不管电脑上的其他工具），用它自己的方式添加这个 MCP server：名字叫 linkget，对所有项目生效。先看它有没有添加命令（例如 claude mcp add --scope user、codex mcp add、opencode mcp add）；没有就改它的配置文件，改之前先备份，只动 linkget 这一项。已经添加过就更新，不要重复。需要权限就向我申请，不要直接放弃。
3. 如果这个工具不支持 MCP，就在它的全局说明文件里加一小段：处理链接时运行 linkget，每次带上 --non-interactive --json，用法看 linkget --help。
4. 检查结果：确认配置已生效，并且这个 MCP server 能启动、能列出工具。先不要下载任何东西。
5. 最后简单告诉我：装好了没有，改了哪个文件，要不要重启或新开对话。
```

想手动配置，可以运行 `linkget mcp-config`，或把下面这段加进工具的 MCP 配置：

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

## 安装

需要 macOS 与 [Homebrew](https://brew.sh/)（会自动安装 Python、`gallery-dl`、`yt-dlp`、`ffmpeg` 与 `deno`）：

```sh
brew install Popcornnnnnnnn/tap/linkget
linkget install-menubar   # 安装 macOS 应用（Apple 芯片）
linkget setup             # 可选：中英双语首次向导（--lang zh|en）
```

关于 wheel 安装、升级与卸载说明，请参阅 [docs/INSTALL.md](docs/INSTALL.md)。

从 0.5.7 开始，Apple 芯片 Mac 上的正式版可以在「设置 → 版本与更新」检查 App 更新，也可以开启每天检查。安装前会询问你。要同时更新命令行工具，请选「同步升级 CLI + App」。

## 快速开始

```sh
# 启动 macOS 菜单栏应用或暗色 TUI
open ~/Applications/LinkGet.app
linkget tui

# 媒体下载（Apple 照片、实况照片、画质/编码、精准裁剪、GIF、音频）
linkget 'PHOTO_URL' --as photo --photos
linkget 'https://v.douyin.com/EXAMPLE/' --photos --live-photos
linkget 'https://www.bilibili.com/video/BV1bK411W797/' --no-pcdn --codec compat --danmaku ass --folder ~/Downloads
linkget 'https://www.youtube.com/watch?v=dQw4w9WgXcQ' --clip 0:30-1:00 --clip-accurate --embed-subs --folder ~/Downloads
linkget 'https://x.com/USER/status/ID' --gif --gif-max-size 1MB --folder ~/Downloads
linkget 'https://soundcloud.com/artist/track' --folder ~/Music

# 视频号（零 F12）、网页嗅探、合集、直播录制与评论导出
linkget auth weixin --browser-login
linkget sniff 'https://example.com/watch' --json
linkget list 'https://www.youtube.com/playlist?list=ID' --items 1-5 --folder ~/Downloads
linkget record 'LIVE_STREAM_URL' --folder ~/Downloads
linkget comments 'https://www.bilibili.com/video/BV1bK411W797/' --format md

# 离线文章与 AI 内容阅读
linkget 'https://x.com/USER/status/ID' --folder ~/Vault/Clippings     # X Article -> Markdown/HTML
linkget 'https://x.com/USER/article/ID' --photos                      # X Article -> 高清长图导入 Apple 照片
linkget 'https://mp.weixin.qq.com/s/ARTICLE_ID' --folder ~/Articles   # 公众号 / 头条 / 知乎 / 网页
linkget read 'URL' --folder ./notes                                   # Whisper 语音、OCR、关键帧、摘要与翻译

# Go pan-engine：网盘、BT/磁力与只读 Telegram
linkget pan providers
linkget pan get 'CLOUD_SHARE_URL' --folder ~/Downloads
linkget bt get 'magnet:?xt=urn:btih:...' --folder ~/Downloads
linkget tg dialogs

# 本地库、二维码识别、批量、续传与云备份
linkget qr --clipboard
linkget search '关键词'
linkget batch --jobs 3
linkget retry
linkget cloud status
```

> 请始终使用直立 ASCII 引号（`'...'` 或 `"..."`）包裹 URL，避免 Shell 解析 `&` 或 `?`。

## 操作演示

**将视频片段保存到本地文件夹。** 示例视频为 [Blender 的《Big Buck Bunny》](https://vimeo.com/1084537)。

![终端演示：LinkGet 将五秒 Vimeo 视频片段保存为 MP4](docs/demos/save-video.gif)

**将网页归档以供离线阅读。** 输出 `article.md`、自包含 `article.html`、`content.json` 与本地 `assets/`。

![终端演示：LinkGet 归档网页并列出保存的文件](docs/demos/save-article.gif)

## 核心命令

| 命令 | 用途 |
| --- | --- |
| `linkget install-menubar` | 安装或原子升级（`--upgrade`）原生 macOS 菜单栏应用（`LinkGet.app`） |
| `linkget sync [status\|enable\|now\|set-passphrase]` | 通过 iCloud Drive 在多台 Mac 间同步资料库、跨机偏好设置与端到端加密账号登录态 |
| `linkget tui` | 启动交互式暗色终端界面（Dark TUI） |
| `linkget mcp` | 运行 20 工具标准库 JSON-RPC 2.0 stdio MCP 服务 |
| `linkget setup [TOPIC]` / `linkget guide [TOPIC]` | 首次向导（`--lang zh\|en`）与分场景操作指南 |
| `linkget inspect URL` / `linkget sniff URL` | 无副作用链接路由预检，或网页视频/音频/HLS/DASH 流嗅探 |
| `linkget list URL` / `linkget record URL` | 列表/合集筛选下载，或将直播流录制为防崩溃分片 MP4 |
| `linkget comments URL` | 拉取并导出 B站 / YouTube 评论（HTML、XLSX、CSV、Markdown） |
| `linkget read URL --folder DIR` | 后台 Whisper 转录、字幕、Vision OCR、关键帧、`summarize`、`translate`（[docs/READ.md](docs/READ.md)） |
| `linkget pan` / `linkget bt` / `linkget tg` | Go `pan-engine`：百度网盘/夸克网盘/123云盘/Mega/PikPak、零上传 BT/磁力/迅雷、只读 Telegram |
| `linkget qr IMAGE\|--clipboard` | 通过 Apple Vision 识别本地图片或剪贴板中的二维码 |
| `linkget search` / `history` / `folders` / `info` | 检索与管理本地 SQLite FTS5 媒体库 |
| `linkget batch` / `tasks` / `retry` / `recover` | 并发批量下载、任务查询、断点续传与已校验暂存恢复 |
| `linkget auth [SITE]` / `linkget logout [SITE\|all]` | 管理站点登录、扫码登录（`--qr`）、零 F12 浏览器登录（`--browser-login`）、直接用 Chrome、Edge、Brave 里已有的登录（`--use-browser`）与钥匙串加密（`--encrypt-sessions`） |
| `linkget config` / `doctor` / `clean` / `cloud` / `upgrade` | 默认配置、本地体检、只读预览清理、Google Drive 备份与版本升级 |

> 自动化 / AI 智能体调用：可传入 `--non-interactive --json`（或在 `read` 中使用 `--stdout`），或直接接入 `linkget mcp`。详见 [智能体技能说明](docs/AGENT_SKILL.md)。

## 支持站点与来源

| 来源 | 支持内容 | 说明 |
| --- | --- | --- |
| **X / Twitter** | 图片、视频、GIF（`--gif`）、**X Articles 长文** | 自动识别 `/status/ID` 与 `/article/ID` 长文（输出 Markdown/HTML 目录，或 `--photos` 渲染高清长图进 Apple 照片） |
| **微信公众号 / 今日头条 / 知乎 / 网页** | 离线文章（`article.md`、`article.html`、`assets/`） | 适配 Obsidian 笔记库；`--no-assets` 跳过插图下载 |
| **视频号** | 短视频与流媒体 | 零 F12 独立浏览器登录（`linkget auth weixin --browser-login`） |
| **B站** | 视频（`BV`/`av`）、多 P/空间/收藏夹、专栏 Opus、音频（`au`）、弹幕、评论 | `--no-pcdn` 避开 PCDN 限速；支持扫码登录（`linkget auth bilibili --qr`）与 ASS/硬烧录弹幕 |
| **YouTube / YouTube Music** | 单个视频、Shorts、播放列表（`list`）、直播（`record`）、评论、音乐单曲 | `music.youtube.com` 自动提取音频；支持精准裁剪、封面与字幕内嵌 |
| **Instagram / TikTok / 抖音** | 图片、实况照片、视频、Reels | 图集完整度核对；抖音无水印优选与实况静动图配对 |
| **小红书 / 微博 / 快手** | 图集、图片、视频 | 小红书需保留 `xsec_token`；微博无水印优选（[审计报告](docs/WEIBO_IMAGE_AUDIT.md)）；快手优先 HEVC |
| **Vimeo / Dailymotion / SoundCloud / Bandcamp** | 视频与音乐单曲 | 音乐单曲支持自动写入元数据标签与封面 |
| **Reddit / LOFTER / Pixiv / Pinterest** | 图片、图集、Pin、视频 | 通过 `gallery-dl` 支持，可用 `--items` 按序号截取 |
| **Facebook 与其他视频网站** | 单个公开视频、音频 | 已安装的 yt-dlp 认识的网站都会自动尝试，例如 TED、Twitch 剪辑、Niconico；能否成功取决于 yt-dlp 与网站本身，暂不支持登录 |
| **网页媒体嗅探（`sniff`）** | 直链 MP4/WebM/音频、HLS（`.m3u8`）、DASH（`.mpd`） | 静态解析 + 动态浏览器嗅探公开网页媒体流 |
| **主流网盘（`pan`）** | 百度网盘、夸克网盘、123云盘、Mega、PikPak | 由原生 Go `pan-engine` 驱动 |
| **BT 与 Telegram（`bt`、`tg`）** | `.torrent`、`magnet:`、`thunder://`；Telegram 频道/群组/收藏夹 | 严格零上传 BT 与只读 Telegram |

## 可选生态集成

LinkGet 的三大核心入口（菜单栏应用、CLI/TUI、MCP 服务）完全独立运行，不依赖任何第三方启动器。如果你日常使用 Raycast 或 macOS 访达快速操作，仓库同样内置了可选扩展：

- **Raycast 扩展（`raycast/`）** — 基于 `linkget` 的轻量双命令可选启动器封装（[raycast/README.md](raycast/README.md)）：
  - **Save Link (`lg`)** — 快速粘贴单条或批量链接，切换保存类型/目标，或放入后台追踪。
  - **Status Board (`lgs`)** — 查看近期下载与文章、内置 Markdown 阅读器、失败重试及本地诊断。
- **macOS 分享 / 快速操作（`macos/`）** — 可选访达与系统分享面板集成（[docs/MAC_SHARE.md](docs/MAC_SHARE.md)）。

## 隐私、安全与开发

- **完全本地运行、零遥测：** 无托管服务器、无埋点上报；传入 `--browser none` 可彻底禁止读取本地浏览器。
- **凭据加密与脱敏：** 支持 macOS 钥匙串 + AES-GCM 会话加密（`linkget auth --encrypt-sessions`），错误诊断输出自动对 Cookie/Token 脱敏。
- **Apple 照片字节级校验：** 照片模式仅在确认托管照片图库副本与本地文件字节完全一致后，才清理 `~/Library/Application Support/linkget/` 暂存目录。

```sh
PYTHONPATH=src python3 -m unittest discover -s tests -q
uv build
```

## 文档索引

- [详细用法与参考](docs/USAGE_REFERENCE.md) — 批量面板规则、任务恢复、`--report`、`--live-photos`、浏览器认证与各站点策略
- [安装指南](docs/INSTALL.md) · [macOS 菜单栏应用](macos/MenuBar/README.md) · [阅读模式](docs/READ.md) · [智能体技能](docs/AGENT_SKILL.md) · [macOS 分享集成](docs/MAC_SHARE.md) · [Raycast（可选）](raycast/README.md)
- [测试范围](docs/TESTING.md) · [可靠性](docs/RELIABILITY.md) · [媒体校验](docs/MEDIA_VALIDATION.md) · [兼容性说明](docs/COMPATIBILITY.md)
- 缺陷反馈与支持：[GitHub Issues](https://github.com/Popcornnnnnnnn/linkget/issues)（请附上 `linkget --version` 与 `linkget doctor` 输出；切勿附上 Cookie）
