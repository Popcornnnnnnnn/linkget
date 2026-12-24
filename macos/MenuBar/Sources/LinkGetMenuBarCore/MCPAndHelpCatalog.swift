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

    /// A message for any AI agent. It connects LinkGet to itself, so nobody has to edit a config file.
    public static func setupPrompt(binaryPath: String, lang: ResolvedLanguage) -> String {
        lang.isChinese ? """
        请把 LinkGet 接到你自己身上。装好以后，我发链接给你，你就能直接下载、阅读和搜索。

        LinkGet 是这台 Mac 上的命令行工具，自带 MCP server（stdio）：
        - 命令：\(binaryPath)
        - 参数：mcp

        请你自己完成，不要让我手动改文件：
        1. 确认命令能运行。如果找不到，先执行 brew install Popcornnnnnnnn/tap/linkget，再用装好的路径。如果你运行不了这台 Mac 上的命令，直接告诉我，到此为止。
        2. 判断你自己是哪个 AI 工具（只装给你自己，不管电脑上的其他工具），用它自己的方式添加这个 MCP server：名字叫 linkget，对所有项目生效。先看它有没有添加命令（例如 claude mcp add --scope user、codex mcp add、opencode mcp add）；没有就改它的配置文件，改之前先备份，只动 linkget 这一项。已经添加过就更新，不要重复。需要权限就向我申请，不要直接放弃。
        3. 如果这个工具不支持 MCP，就在它的全局说明文件里加一小段：处理链接时运行 linkget，每次带上 --non-interactive --json，用法看 linkget --help。
        4. 检查结果：确认配置已生效，并且这个 MCP server 能启动、能列出工具。先不要下载任何东西。
        5. 最后简单告诉我：装好了没有，改了哪个文件，要不要重启或新开对话。
        """ : """
        Connect LinkGet to yourself. After that I can send you a link and you can download, read or search it for me.

        LinkGet is a command-line tool on this Mac with a built-in MCP server (stdio):
        - Command: \(binaryPath)
        - Arguments: mcp

        Do this yourself. Don't ask me to edit files:
        1. Check that the command runs. If it is missing, run brew install Popcornnnnnnnn/tap/linkget and use the installed path. If you can't run commands on this Mac, tell me and stop.
        2. Work out which AI tool you are (set up only yourself, not other tools on this Mac), and add this MCP server the way that tool expects: name it linkget and make it available in every project. Look for an add command first (for example claude mcp add --scope user, codex mcp add or opencode mcp add). Otherwise edit its config file: back it up first and change only the linkget entry. If linkget is already there, update it instead of adding a second one. If you need permission, ask me for it rather than giving up.
        3. If the tool doesn't support MCP, add a short note to its global instructions file: for links, run linkget with --non-interactive --json, and see linkget --help for usage.
        4. Check the result: the configuration is in effect, and the MCP server starts and lists its tools. Don't download anything yet.
        5. Then tell me briefly whether it worked, which file changed, and whether I need to restart or open a new chat.
        """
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
            summaryZH: "在「设置 → 账号」用微信扫码一次即可解析视频号，无需额外工具，凭据安全保存在本机钥匙串。",
            summaryEN: "Scan once with WeChat in Settings → Accounts to save Channels videos without any browser DevTools.",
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
            summaryZH: "粘贴网盘或磁力链接，也可从加号菜单打开种子。选好文件再下载。私有种子隔离，不做种。",
            summaryEN: "Paste a share or magnet link, or open a .torrent from +. Select files before downloading. Private torrents stay isolated with uploads disabled.",
            commandExample: "linkget bt get --select 1,3-5 --folder ~/Downloads -- <magnet>"
        ),
        HelpTopic(
            id: "help-telegram",
            categoryZH: "隐私安全",
            categoryEN: "Privacy",
            titleZH: "Telegram 频道与收藏",
            titleEN: "Telegram Channel Scanner & 1:1 DM Privacy Shield",
            summaryZH: "粘贴 t.me 链接，或点加号后输入频道名或 saved。可按类型筛选，不读取一对一私聊。",
            summaryEN: "Paste a t.me link, or choose Telegram from + and enter a channel name or saved. Private DMs are blocked.",
            commandExample: "linkget tg scan t.me/channel --type video --json"
        ),
        HelpTopic(
            id: "help-ai-read",
            categoryZH: "AI 阅读",
            categoryEN: "AI Read",
            titleZH: "离线文章归档、语音转写与 MCP 集成",
            titleEN: "Offline Articles, Whisper ASR & MCP Server",
            summaryZH: "粘贴链接后，在「保存什么」里选 AI 阅读。在「设置 → AI 工具」复制 Prompt 发给你的 AI，它会自己接好 LinkGet。",
            summaryEN: "Paste a link and choose AI Read under What to Save. Open Settings → AI Tools to copy a prompt that lets your AI connect LinkGet on its own.",
            commandExample: "linkget read --json -- <url>"
        ),
        HelpTopic(
            id: "help-photos",
            categoryZH: "Apple 照片",
            categoryEN: "Apple Photos",
            titleZH: "安全导入照片与原件保护",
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
            summaryZH: "⌘F 保存或搜索，⌘, 打开设置，⌘K 打开命令面板，空格键快速查看。⌥⌘L 捕获剪贴板，⌘⇧W 打开主窗口。",
            summaryEN: "⌘F saves or searches, ⌘, opens Settings, ⌘K opens commands and Space shows Quick Look. ⌥⌘L captures the clipboard and ⌘⇧W opens the main window.",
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
