import Foundation

public enum MCPToolGroup: String, CaseIterable, Codable, Sendable, Identifiable {
    case media
    case articles
    case aiRead
    case cloud
    case diagnostics

    public var id: String { rawValue }

    public func title(lang: ResolvedLanguage) -> String {
        switch self {
        case .media: return L10n.text(.mcpGroupMedia, lang: lang)
        case .articles: return L10n.text(.mcpGroupArticles, lang: lang)
        case .aiRead: return L10n.text(.mcpGroupAIRead, lang: lang)
        case .cloud: return L10n.text(.mcpGroupCloud, lang: lang)
        case .diagnostics: return L10n.text(.mcpGroupDiagnostics, lang: lang)
        }
    }

    public var symbolName: String {
        switch self {
        case .media: return "film.stack"
        case .articles: return "doc.richtext"
        case .aiRead: return "sparkles"
        case .cloud: return "externaldrive.connected.to.line.below"
        case .diagnostics: return "stethoscope"
        }
    }
}

public struct MCPToolDescriptor: Identifiable, Equatable, Codable, Sendable {
    public var id: String { name }
    public let name: String
    public let group: MCPToolGroup
    public let readOnly: Bool
    public let summaryZH: String
    public let summaryEN: String

    public func summary(lang: ResolvedLanguage) -> String {
        lang.isChinese ? summaryZH : summaryEN
    }
}

public enum MCPToolCatalog {
    /// All 20 native MCP tools exposed by `linkget mcp`.
    public static let tools: [MCPToolDescriptor] = [
        // Media (6)
        MCPToolDescriptor(name: "inspect_url", group: .media, readOnly: true, summaryZH: "无副作用解析链接路由、清晰度、编码与会话状态", summaryEN: "Side-effect-free URL/file inspection & format probing"),
        MCPToolDescriptor(name: "download_media", group: .media, readOnly: false, summaryZH: "下载视频、音频、动图或离线文章，支持剪辑与上限保护", summaryEN: "Download video/audio/GIF/article with clip & safety caps"),
        MCPToolDescriptor(name: "batch_download", group: .media, readOnly: false, summaryZH: "并发批量下载多条链接（1-50 条，自动限流）", summaryEN: "Concurrent batch download for 1–50 URLs"),
        MCPToolDescriptor(name: "sniff_media", group: .media, readOnly: true, summaryZH: "嗅探网页直链、HLS 与 DASH 音视频流", summaryEN: "Sniff direct media, HLS & DASH streams from web pages"),
        MCPToolDescriptor(name: "list_collection", group: .media, readOnly: true, summaryZH: "列出合集、播放列表、UP 主空间与多 P 分集", summaryEN: "List playlists, Bilibili spaces/multi-P & collections"),
        MCPToolDescriptor(name: "record_live", group: .media, readOnly: false, summaryZH: "崩溃安全分片 MP4 录制直播流", summaryEN: "Record live streams to crash-safe fragmented MP4"),

        // Articles & Comments (3)
        MCPToolDescriptor(name: "fetch_comments", group: .articles, readOnly: false, summaryZH: "拉取并导出 B站 / YouTube 评论（HTML/XLSX/CSV/MD）", summaryEN: "Fetch & export Bilibili / YouTube comments"),
        MCPToolDescriptor(name: "search_library", group: .articles, readOnly: true, summaryZH: "秒级全文检索已保存的视频、文章与 AI 摘要", summaryEN: "Instant full-text search across saved videos, articles & summaries"),
        MCPToolDescriptor(name: "get_history", group: .articles, readOnly: true, summaryZH: "按平台、收藏夹与状态查询历史下载记录", summaryEN: "Query recent parsed and downloaded library items"),

        // AI Read (4)
        MCPToolDescriptor(name: "read_content", group: .aiRead, readOnly: false, summaryZH: "Whisper 语音转写、Vision OCR、关键帧与文章提取", summaryEN: "Whisper ASR, Vision OCR, keyframes & article reader"),
        MCPToolDescriptor(name: "get_task", group: .aiRead, readOnly: true, summaryZH: "查询异步阅读任务状态、日志与产物路径", summaryEN: "Check detached read-task status, logs & outputs"),
        MCPToolDescriptor(name: "retry_task", group: .aiRead, readOnly: false, summaryZH: "从断点恢复或重试失败的阅读任务", summaryEN: "Resume or retry a failed/interrupted read task"),
        MCPToolDescriptor(name: "scan_qr", group: .aiRead, readOnly: true, summaryZH: "Apple Vision 识别本地图片或剪贴板二维码", summaryEN: "Apple Vision QR decoder for image files & clipboard"),

        // Cloud / BT / TG (3)
        MCPToolDescriptor(name: "pan_providers", group: .cloud, readOnly: true, summaryZH: "查询五大网盘、BT 与 Telegram 引擎能力", summaryEN: "List cloud drive, BT/Magnet & Telegram providers"),
        MCPToolDescriptor(name: "pan_detect", group: .cloud, readOnly: true, summaryZH: "识别网盘链接、提取码、磁力与迅雷链接", summaryEN: "Detect cloud shares, passcodes, magnet & thunder URIs"),
        MCPToolDescriptor(name: "pan_parse_share", group: .cloud, readOnly: true, summaryZH: "解析网盘文件树、.torrent 种子与只读 TG 频道", summaryEN: "Parse cloud share trees, .torrent & read-only TG links"),

        // Diagnostics & Setup (4)
        MCPToolDescriptor(name: "doctor", group: .diagnostics, readOnly: true, summaryZH: "全面环境体检（ffmpeg/yt-dlp/deno 与网盘组件）", summaryEN: "Inspect local runtime tools & environment health"),
        MCPToolDescriptor(name: "get_setup_guide", group: .diagnostics, readOnly: true, summaryZH: "获取双语零术语平台配置向导", summaryEN: "Return bilingual step-by-step platform setup guides"),
        MCPToolDescriptor(name: "diagnose_error", group: .diagnostics, readOnly: true, summaryZH: "将原始错误翻译为 24 类可操作诊断卡片", summaryEN: "Translate raw failures into 24 actionable diagnosis cards"),
        MCPToolDescriptor(name: "clean_stages", group: .diagnostics, readOnly: false, summaryZH: "安全清理临时暂存文件（严格保护照片原件）", summaryEN: "Safely prune staging files while protecting Photos originals"),
    ]

    public static func tools(in group: MCPToolGroup) -> [MCPToolDescriptor] {
        tools.filter { $0.group == group }
    }

    public static func generateConfig(for client: MCPClientTarget, binaryPath: String) -> String {
        let resolvedBinary = binaryPath.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
            ? "/opt/homebrew/bin/linkget"
            : binaryPath.trimmingCharacters(in: .whitespacesAndNewlines)

        let escaped = resolvedBinary
            .replacingOccurrences(of: "\\", with: "\\\\")
            .replacingOccurrences(of: "\"", with: "\\\"")

        switch client {
        case .claudeDesktop:
            return """
            {
              "mcpServers": {
                "linkget": {
                  "command": "\(escaped)",
                  "args": ["mcp"]
                }
              }
            }
            """
        case .cursor:
            return """
            {
              "mcpServers": {
                "linkget": {
                  "command": "\(escaped)",
                  "args": ["mcp"],
                  "env": {
                    "LINKGET_NON_INTERACTIVE": "1"
                  }
                }
              }
            }
            """
        case .codex:
            return """
            [mcp_servers.linkget]
            command = "\(escaped)"
            args = ["mcp"]
            """
        case .t3Code:
            return """
            {
              "mcp": {
                "servers": {
                  "linkget": {
                    "transport": "stdio",
                    "command": "\(escaped)",
                    "args": ["mcp"]
                  }
                }
              }
            }
            """
        }
    }

    public static func configPathHint(for client: MCPClientTarget) -> String {
        switch client {
        case .claudeDesktop:
            return "~/Library/Application Support/Claude/claude_desktop_config.json"
        case .cursor:
            return "~/.cursor/mcp.json"
        case .codex:
            return "~/.codex/config.toml"
        case .t3Code:
            return "~/.t3/mcp.json"
        }
    }
}

public struct HelpTopic: Identifiable, Equatable, Codable, Sendable {
    public let id: String
    public let categoryZH: String
    public let categoryEN: String
    public let titleZH: String
    public let titleEN: String
    public let summaryZH: String
    public let summaryEN: String
    public let commandExample: String

    public func category(lang: ResolvedLanguage) -> String { lang.isChinese ? categoryZH : categoryEN }
    public func title(lang: ResolvedLanguage) -> String { lang.isChinese ? titleZH : titleEN }
    public func summary(lang: ResolvedLanguage) -> String { lang.isChinese ? summaryZH : summaryEN }
}

public enum HelpCatalog {
    public static let topics: [HelpTopic] = [
        HelpTopic(
            id: "help-weixin",
            categoryZH: "账号登录",
            categoryEN: "Accounts",
            titleZH: "视频号一键扫码登录",
            titleEN: "One-Click WeChat Channels QR Login",
            summaryZH: "在「账号」中微信扫码一次即可解析视频号，无需额外工具，凭据安全保存在本机钥匙串。",
            summaryEN: "Scan once with WeChat in Accounts to save Channels videos without any browser DevTools.",
            commandExample: "linkget auth weixin --browser-login"
        ),
        HelpTopic(
            id: "help-bilibili",
            categoryZH: "画质与编码",
            categoryEN: "Quality",
            titleZH: "解锁 B站 4K HDR、杜比全景声与弹幕",
            titleEN: "Bilibili 4K HDR, Dolby Audio & Danmaku",
            summaryZH: "扫码登录 B站后可自动避开低速 PCDN 节点，支持 ASS 弹幕与评论区导出。",
            summaryEN: "QR sign-in unlocks 4K HDR, avoids slow PCDN edges, and supports ASS danmaku export.",
            commandExample: "linkget --quality 4k --danmaku ass -- <url>"
        ),
        HelpTopic(
            id: "help-pan-bt",
            categoryZH: "网盘与磁力",
            categoryEN: "Cloud & BT",
            titleZH: "五大网盘与严格不做种 BT 下载",
            titleEN: "5 Cloud Drives & Strict Zero-Upload BT",
            summaryZH: "在收件箱粘贴网盘或磁力链接，也可从加号菜单打开种子。选好文件再下载。私有种子隔离，不做种。",
            summaryEN: "Paste a share or magnet in Inbox, or open a .torrent from +. Select files before downloading. Private torrents stay isolated with uploads disabled.",
            commandExample: "linkget bt get --select 1,3-5 --folder ~/Downloads -- <magnet>"
        ),
        HelpTopic(
            id: "help-telegram",
            categoryZH: "隐私安全",
            categoryEN: "Privacy",
            titleZH: "Telegram 频道与收藏",
            titleEN: "Telegram Channel Scanner & 1:1 DM Privacy Shield",
            summaryZH: "在收件箱粘贴 t.me 链接，或点加号后输入频道名或 saved。可按类型筛选，不读取一对一私聊。",
            summaryEN: "Paste a t.me link in Inbox, or choose Telegram from + and enter a channel name or saved. Private DMs are blocked.",
            commandExample: "linkget tg scan t.me/channel --type video --json"
        ),
        HelpTopic(
            id: "help-ai-read",
            categoryZH: "AI 阅读",
            categoryEN: "AI Read",
            titleZH: "离线文章归档、语音转写与 MCP 集成",
            titleEN: "Offline Articles, Whisper ASR & MCP Server",
            summaryZH: "在收件箱选择 AI 阅读。在「设置 → AI & MCP」复制客户端配置，查看 20 个工具。",
            summaryEN: "Choose AI Read in Inbox. Open Settings → AI & MCP to copy a client configuration and browse all 20 tools.",
            commandExample: "linkget read --json -- <url>"
        ),
        HelpTopic(
            id: "help-photos",
            categoryZH: "Apple 照片",
            categoryEN: "Apple Photos",
            titleZH: "安全导入 Apple 照片与原件保护",
            titleEN: "Safe Apple Photos Import & Original Protection",
            summaryZH: "采用 TLA+ 形式化验证的暂存清理策略，确保已导入照片图库的原件绝不被误删。",
            summaryEN: "Uses formally verified staging cleanup so shared Photos originals are never prematurely deleted.",
            commandExample: "linkget --photos -- <url>"
        ),
        HelpTopic(
            id: "help-shortcuts",
            categoryZH: "快捷操作",
            categoryEN: "Shortcuts",
            titleZH: "全局快捷键与拖放操作",
            titleEN: "Global Hotkeys & Drag-and-Drop",
            summaryZH: "⌘1–4 切换收件箱、媒体库、账号和设置。⌘K 打开命令面板，⌘F 搜索媒体库，空格键快速查看。⌥⌘L 捕获剪贴板，⌘⇧W 切换工作区。",
            summaryEN: "⌘1–4 opens Inbox, Library, Accounts or Settings. Use ⌘K for commands, ⌘F for Library search, Space for Quick Look, ⌥⌘L for clipboard capture and ⌘⇧W for Workspace.",
            commandExample: "linkget qr --clipboard --json"
        ),
    ]

    public static func search(_ query: String, lang: ResolvedLanguage) -> [HelpTopic] {
        let q = query.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        guard !q.isEmpty else { return topics }
        return topics.filter { topic in
            let hay = "\(topic.categoryZH) \(topic.categoryEN) \(topic.titleZH) \(topic.titleEN) \(topic.summaryZH) \(topic.summaryEN) \(topic.commandExample)".lowercased()
            return hay.contains(q)
        }
    }
}
