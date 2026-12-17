# linkget

[English](README.md) · **简体中文**

**官网：** [linkget.popcornnn.xyz](https://linkget.popcornnn.xyz) · **社区：** [LINUX DO](https://linux.do/)

[![LINUX DO](https://img.shields.io/badge/LINUX-DO-FFB003.svg)](https://linux.do/)

将帖子或音乐链接中的图片、视频与音频保存到 **macOS 照片**或本地文件夹。
一个本地优先的 macOS CLI（`MIT` · 当前稳定版本 `v0.4.1`），支持复用浏览器登录态、完整性校验且无需任何托管服务。

```mermaid
flowchart LR
    A["帖子 / 音乐链接 · 批量 · 分享文本"] --> B["链接解析与可选浏览器登录态"]
    B --> C["下载引擎 (gallery-dl · yt-dlp · 原生适配)"]
    C --> D["ffprobe 与完整性检查 (+ 可选音频提取/标签)"]
    D -->|"--photos"| E["macOS 照片 (字节级校验后清理)"]
    D -->|"--folder / --audio"| F["本地文件夹 (+ 实况照片或带标签音频)"]
```

## 让 AI Agent 帮你安装

直接把下面这段话发给 **Claude Code、Codex、Cursor 或任意编程 Agent**，让它帮你装好 `linkget`、信任 Homebrew tap、配好默认保存路径（以及可选的 `linkget mcp` / Raycast 扩展），并用 `linkget doctor` 验证：

```text
帮我在 Mac 上安装并配置 https://github.com/Popcornnnnnnnn/linkget。按仓库里的 README.zh-CN.md 和 docs/INSTALL.md 执行：通过 Homebrew 信任并安装 Popcornnnnnnnn/tap/linkget，问我偏好的默认保存路径（照片 / 文件夹 / 文章目录）以及是否需要接入 `linkget mcp`，最后运行 `linkget doctor` 验证可用。
```

<details>
<summary><strong>手动安装与 CLI 快速开始（供 Agent 或手动排查参考）</strong></summary>

## 安装

需要 macOS 与 [Homebrew](https://brew.sh/)（会自动安装 Python、`gallery-dl`、`yt-dlp`、`ffmpeg` 与 `deno`）：

```sh
brew install Popcornnnnnnnn/tap/linkget
linkget
```

关于 wheel 安装、升级与卸载说明，请参阅 [docs/INSTALL.md](docs/INSTALL.md)。

## 快速开始

```sh
linkget                                              # 交互式输入（默认保存至照片）
linkget 'https://www.bilibili.com/video/BV1bK411W797/' --folder ~/Downloads
linkget 'PHOTO_URL' --as photo --photos              # 将静态图片保存到 Apple 照片
linkget 'VIDEO_URL' --as video --folder ~/Downloads  # 通过 yt-dlp 保存单个视频
linkget 'https://www.youtube.com/watch?v=dQw4w9WgXcQ' --audio --folder ~/Music
linkget 'https://soundcloud.com/artist/track'        # 音乐链接会自动下载音频
linkget 'https://x.com/USER/status/ID' --folder ~/Articles   # 自动离线归档 X Articles
linkget 'https://x.com/USER/article/ID' --photos             # 将 X Article 渲染为高清长图导入 Apple 照片
linkget 'https://example.com/post' --as article --folder ~/Articles
linkget --photos --live-photos                       # 封装静态图 + 动态视频为实况照片
linkget batch                                        # 每行粘贴一个链接，空行开始下载
linkget retry                                        # 重试最近一次任务中未完成的条目
linkget read 'URL' --folder ./notes                  # 在后台提取字幕、语音转录与正文文本
```

> 请始终使用直立 ASCII 引号（`'...'` 或 `"..."`）包裹 URL，避免 Shell 解析 `&` 或 `?`。

开发版默认自动识别链接内容。可用 `--as photo`、`--as video` 或 `--as article` 指定要保存的内容，再用 `--photos` 选择 Apple 照片，或用 `--folder PATH` 选择本地文件夹。文章默认保存到文件夹（可通过 `linkget config --article-folder ~/path/to/Vault/Clippings` 直接归档至 Obsidian 等笔记库），X Articles 也可通过 `--photos` 或 `linkget config --x-article-photos` 渲染为高清长图并导入 Apple 照片。`--video` 和 `--article` 仍可作为快捷选项。

视频模式可以尝试列表以外的网站。可用性取决于安装的 yt-dlp 版本和网站提供的 MP4 格式。

</details>

## 操作演示

**将视频片段保存到本地文件夹。** 此演示使用开发版，示例视频为 [Blender 的《Big Buck Bunny》](https://vimeo.com/1084537)。

![终端演示：LinkGet 将五秒 Vimeo 视频片段保存为 MP4](docs/demos/save-video.gif)

**将网页归档以供离线阅读。** 保存的文件夹包含 HTML、Markdown 和纯文本。

![终端演示：LinkGet 归档网页并列出保存的文件](docs/demos/save-article.gif)

终端下载时会显示当前文件的进度，图集可按已完成的文件数显示进度。总量未知时，活动条旁会显示已写入的大小。Raycast 的 Save Link 和 Status Board 也会显示进度。对于没有附件的普通 X 帖子，LinkGet 会检查它直接引用的帖子。

## 核心命令

| 命令 | 用途 |
| --- | --- |
| `linkget help` / `linkget COMMAND --help` | 查看总览用法或子命令选项 |
| `linkget sites` / `linkget doctor` | 列出支持的站点，或检查本地工具与登录态 |
| `linkget inspect URL` | 不执行下载，仅检查路由、元数据、工具与登录态 |
| `linkget config [--photos \| --folder [PATH] \| --audio-folder [PATH] \| --article-folder [PATH] \| --x-article-photos]` | 查看或修改媒体、音频、文章、X Article 照片及阅读器浏览器的默认配置 |
| `linkget batch [URL ...]` | 并发下载多个帖子或文章（`--jobs N`） |
| `linkget tasks [TASK]` | 查看下载与后台阅读任务状态 |
| `linkget retry [TASK]` / `linkget recover [TASK]` | 恢复失败任务或保存已校验的暂存媒体 |
| `linkget clean [--apply] [--older-than 7d]` | 预览或清理旧的已完成临时暂存目录 |
| `linkget mcp` | 运行基于标准库的 JSON-RPC 2.0 stdio MCP 服务器（`inspect_url`、`download_media`、`batch_download`、`read_content`、`get_task`、`retry_task`、`clean_stages`、`doctor`） |
| `linkget read URL --folder DIR` | 提取正文/字幕/语音识别/关键帧、网页与微信文章，支持 `wait`、`show`、`summarize` 或 `translate`（[docs/READ.md](docs/READ.md)） |
| `linkget auth [SITE]` / `linkget logout [SITE\|all]` | 查看、连接或断开可选站点登录 |
| `linkget upgrade [--check]` | 检查更新并升级 linkget |

> 自动化 / AI 智能体调用：请传入 `--non-interactive --json`（或在 `read` 中使用 `--stdout`）。详见 [智能体技能说明](docs/AGENT_SKILL.md)。

## 支持站点（单条帖子）

| 站点 | 支持媒体 | 说明 |
| --- | --- | --- |
| Instagram | 图片、视频、Reels | — |
| X / Twitter | 图片、视频、**X Articles** | 自动识别 `/status/ID` 与 `/article/ID` 文章（`--folder` / `--article-folder` 会写入 `article.md`、`article.html`、`content.json` 及本地 `assets/`；`--photos` 或 `config --x-article-photos` 可渲染为高清长图导入 Apple 照片） |
| 微信 / 头条 / 知乎 / 网页*（文章）* | 离线文章（`article.md`、`article.html`、资源文件） | 微信/头条/知乎/公开网页文章默认自动开启（`--article` 强制检查 X `/status/ID`；`--no-assets` 跳过媒体下载） |
| Bilibili | 视频（`BV`/`av`）、图文 Opus、音频（`au`） | 登录后可获取更高画质；每次仅下载单个分 P 或单曲 |
| TikTok | 图文帖、视频 | 支持分享短链 |
| 抖音 | 图文帖、视频 | 优先无水印播放源；可选 BrowserOS neo / Chrome 回退 |
| 小红书 *（试用）* | 图集、视频 | 请保留包含 `xsec_token` 的完整链接 |
| 微博 | 图片、视频 | 启发式无水印 JPEG 优选（[审计报告](docs/WEIBO_IMAGE_AUDIT.md)） |
| YouTube / YouTube Music | 单个视频、Shorts、音乐单曲 | 不支持纯播放列表链接与直播流；`music.youtube.com` 自动提取音频 |
| Vimeo（开发版） | 单个可公开嵌入的视频 | 支持 `vimeo.com/ID` 和 `player.vimeo.com/video/ID` |
| Dailymotion（开发版） | 单个视频 | 支持 `dailymotion.com/video/ID` 和 `dai.ly/ID` |
| Pornhub（开发版，试用） | 单个视频 | 支持 `view_video.php?viewkey=ID` 和 `/embed/ID`；可用性取决于 yt-dlp 和所在地区，暂不支持账号登录 |
| SoundCloud | 单曲 | 支持公开单曲与 `on.soundcloud.com` 分享链接；不支持合集 |
| Bandcamp | 单曲 | 支持公开 `/track/` 链接；不支持整张专辑 |
| Reddit *（试用）* | 图片、图集、视频 | 通过 `gallery-dl` 支持 |
| 快手 *（试用）* | `/short-video/` 视频 | 同分辨率下优先 HEVC |
| LOFTER *（试用）* | 图片、视频 | 通过 `gallery-dl` 支持 |
| Pixiv *（试用）* | 静态插画作品 | 不支持动图（Ugoira）与画集 |
| Pinterest *（试用）* | Pin 与画板 | 通过 `gallery-dl` 支持 |

## 隐私与开发

- **仅在本地运行：** 零遥测。保存的会话与任务回执仅保存在本地且采用仅当前用户可读权限；`--browser none` 会禁用所有浏览器读取。
- **校验后入库：** 照片模式会在删除暂存下载文件（`~/Library/Application Support/linkget/`）前，逐字节校验照片图库中的托管原件副本。

```sh
PYTHONPATH=src python3 -m unittest discover -s tests -q
uv build
```

## Raycast 扩展

可使用仓库内置的 [Raycast 扩展](raycast/README.md)（`raycast/`），通过专注的双命令 macOS 启动器界面操作 `linkget`（图片/视频默认存入 **Apple 照片**，文章默认存入 **`~/Downloads`**）：

- **Save Link (`lg`)** — 粘贴一个或多个链接，预览要保存的内容和位置，按需调整类型或目标位置（支持多链接批量粘贴与 X Article → Apple 照片）。可直接保存，也可在后台保存并通过 Status Board 查看进度。
- **Status Board (`lgs`)** — 统一看板，查看近期下载与已保存文章（封面与 Markdown 预览、行内阅读器、复制文章 Markdown、打开 `article.html`、重试失败项），以及 CLI 默认设置、引擎、站点登录态和 `linkget clean`。

## 文档索引

- [详细用法与参考](docs/USAGE_REFERENCE.md) — 批量面板规则、任务恢复、`--report`、`--live-photos`、浏览器认证与各站点策略
- [安装指南](docs/INSTALL.md) · [阅读模式](docs/READ.md) · [智能体技能](docs/AGENT_SKILL.md) · [测试范围](docs/TESTING.md) · [可靠性](docs/RELIABILITY.md) · [媒体校验](docs/MEDIA_VALIDATION.md)
- 缺陷反馈与支持：[GitHub Issues](https://github.com/Popcornnnnnnnn/linkget/issues)（请附上 `linkget --version` 与 `linkget doctor` 输出；切勿附上 Cookie）
