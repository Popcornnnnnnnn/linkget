import Foundation

public enum AppLanguage: String, CaseIterable, Codable, Sendable, Identifiable {
    case system
    case zh
    case en

    public var id: String { rawValue }

    public func resolved(preferredLanguages: [String] = Locale.preferredLanguages) -> ResolvedLanguage {
        switch self {
        case .zh: return .zh
        case .en: return .en
        case .system:
            if let first = preferredLanguages.first?.lowercased(), first.hasPrefix("zh") {
                return .zh
            }
            return .en
        }
    }
}

public enum ResolvedLanguage: String, CaseIterable, Codable, Sendable {
    case zh
    case en

    public var isChinese: Bool { self == .zh }
}

public enum AppThemeMode: String, CaseIterable, Codable, Sendable, Identifiable {
    case system
    case dark
    case light

    public var id: String { rawValue }
}

public enum L10nKey: String, CaseIterable, Sendable {
    // App & Navigation
    case appName
    case openWorkspace
    case commandPalette
    case quitApp
    case navInbox
    case navLibrary
    case navCloud
    case navAccounts
    case navMCP
    case navSettings

    // Modes
    case modeAuto
    case modeVideo
    case modePhoto
    case modeAudio
    case modeArticle
    case modeRead
    case modeSniff

    // Destination & Quality
    case destPhotos
    case destFolder
    case chooseFolder
    case qualityBest
    case quality4K
    case quality1440p
    case quality1080p
    case quality720p
    case quality480p
    case qualityAudio
    case codecCompat
    case codecSize
    case codecQuality
    case subfolderNone
    case subfolderSite
    case subfolderSiteAuthor

    // Popover & Input
    case inputPlaceholder
    case clipboardNewLinkBadge
    case scanClipboardQR
    case dropHintTitle
    case dropHintSubtitle
    case passcodeBadge
    case advancedOptions
    case startSave
    case inspectFormats
    case allowHDR
    case saveCover
    case embedCover
    case saveSubs
    case embedSubs
    case xGifUnder1MB
    case danmakuASS
    case gdriveBackup
    case subfolderLabel
    case codecLabel
    case qualityLabel
    case liveQueue
    case noActiveTasks
    case revealInFinder
    case cancelAction
    case retryAction
    case copyAction
    case copiedToast
    case clearAction
    case openAction
    case closeAction
    case backAction
    case nextAction
    case finishAction

    // Inbox & Interactive Selectors (U11-U13)
    case inboxSubtitle
    case formatCardsTitle
    case galleryGridTitle
    case gallerySelectAll
    case galleryClearSelection
    case gallerySelectedCount
    case collectionTitle
    case collectionFilterPlaceholder
    case collectionAfterCurrent
    case queueSectionTitle
    case downloadSelected
    case taskStatusQueued
    case taskStatusRunning
    case taskStatusCompleted
    case taskStatusFailed
    case taskStatusCancelled

    // Diagnosis (U08)
    case diagnosisBadge
    case diagnosisOneClickFix
    case diagnosisCopyCommand
    case diagnosisStepsTitle
    case diagnosisRetryable

    // Library & Reader (U15)
    case librarySubtitle
    case librarySearchPlaceholder
    case libraryAllSites
    case libraryAllFolders
    case libraryViewList
    case libraryViewGrid
    case libraryEmpty
    case libraryInspectorTitle
    case libraryArticlePreview
    case libraryTranscriptSummary
    case libraryOpenOriginal

    // Cloud / BT / TG (U14)
    case cloudSubtitle
    case cloudTabPan
    case cloudTabTorrent
    case cloudTabTelegram
    case cloudInputPlaceholder
    case cloudPasscodePlaceholder
    case cloudParseButton
    case cloudSearchFilesPlaceholder
    case torrentDropLabel
    case torrentPrivateShield
    case torrentNoSeedBadge
    case tgPrivacyShieldTitle
    case tgPrivacyShieldBody
    case tgFilterAll
    case tgFilterVideo
    case tgFilterAudio
    case tgFilterDocument
    case tgScanPlaceholder
    case tgScanButton

    // Accounts & Wizards (U07)
    case accountsSubtitle
    case accountConnected
    case accountDisconnected
    case accountNeedsSetup
    case accountEncryptedBadge
    case accountRefreshAll
    case weixinZeroF12Action
    case qrLoginAction
    case setupWizardAction
    case qrSheetTitle
    case qrStateWaiting
    case qrStateScanned
    case qrStateConfirmed
    case qrStateExpired
    case qrCountdownSuffix
    case qrSimulateConfirm
    case tgWizardTitle
    case tgWizardSubtitle
    case tgWizardOpenSite
    case tgWizardApiIdLabel
    case tgWizardApiHashLabel
    case tgWizardBuiltinHint
    case tgWizardSaveAction
    case gdriveWizardTitle
    case gdriveWizardSubtitle
    case gdriveWizardOpenConsole
    case gdriveWizardDropClientJSON
    case gdriveWizardSelectFile
    case gdriveWizardValidBadge
    case gdriveWizardInvalidBadge
    case gdriveWizardScopeNote

    // MCP Hub (U19)
    case mcpSubtitle
    case mcpToolsCountBadge
    case mcpCopyConfig
    case mcpConfigCopied
    case mcpDetectedBinary
    case mcpGroupMedia
    case mcpGroupArticles
    case mcpGroupAIRead
    case mcpGroupCloud
    case mcpGroupDiagnostics

    // Settings & Doctor & Help (U09, U10, U17)
    case settingsSubtitle
    case settingsLanguage
    case langSystem
    case langZh
    case langEn
    case settingsTheme
    case themeSystem
    case themeDark
    case themeLight
    case settingsLaunchAtLogin
    case settingsLaunchAtLoginHint
    case settingsGlobalHotkey
    case settingsClipboardWatch
    case settingsProxy
    case settingsProxyPlaceholder
    case settingsCLIPath
    case settingsCLIPathPlaceholder
    case settingsNotifications
    case settingsCompletionSound
    case settingsReopenWelcome
    case doctorTitle
    case doctorRunCheck
    case doctorHealthy
    case doctorNeedsAttention
    case doctorBuildPanEngine
    case helpCenterTitle
    case helpSearchPlaceholder

    // Onboarding (U06)
    case onboardingTitle
    case onboardingStep1Title
    case onboardingStep1Desc
    case onboardingStep2Title
    case onboardingStep2Desc
    case onboardingStep3Title
    case onboardingStep3Desc
    case onboardingPhotosDesc
    case onboardingFolderDesc
    case onboardingHotkeyTip
    case onboardingDropTip
    case onboardingSkip
    case onboardingGetStarted

    // Command Palette (U04)
    case paletteSearchPlaceholder
    case paletteNoMatches
    case paletteGroupNavigation
    case paletteGroupActions
    case paletteGroupAccounts
    case paletteGroupHelp
    case paletteGroupHistory
    case paletteActionScanQR
    case paletteActionDoctor
    case paletteActionBuildPan
    case paletteActionToggleTheme
    case paletteActionToggleLang
    case paletteActionOpenWelcome
}

public enum L10n {
    public static func text(_ key: L10nKey, lang: ResolvedLanguage) -> String {
        switch lang {
        case .zh: return zhTable[key] ?? enTable[key] ?? key.rawValue
        case .en: return enTable[key] ?? zhTable[key] ?? key.rawValue
        }
    }

    public static func modeLabel(_ mode: QuickSaveMode, lang: ResolvedLanguage) -> String {
        switch mode {
        case .auto: return text(.modeAuto, lang: lang)
        case .video: return text(.modeVideo, lang: lang)
        case .photo: return text(.modePhoto, lang: lang)
        case .audio: return text(.modeAudio, lang: lang)
        case .article: return text(.modeArticle, lang: lang)
        case .read: return text(.modeRead, lang: lang)
        case .sniff: return text(.modeSniff, lang: lang)
        }
    }

    public static func destinationLabel(_ dest: SaveDestination, lang: ResolvedLanguage) -> String {
        switch dest {
        case .photos: return text(.destPhotos, lang: lang)
        case .folder: return text(.destFolder, lang: lang)
        }
    }

    public static func qualityLabel(_ quality: VideoQuality, lang: ResolvedLanguage) -> String {
        switch quality {
        case .best: return text(.qualityBest, lang: lang)
        case .uhd4k: return text(.quality4K, lang: lang)
        case .q1440p: return text(.quality1440p, lang: lang)
        case .q1080p: return text(.quality1080p, lang: lang)
        case .q720p: return text(.quality720p, lang: lang)
        case .q480p: return text(.quality480p, lang: lang)
        case .audio: return text(.qualityAudio, lang: lang)
        }
    }

    public static func codecLabel(_ codec: VideoCodec, lang: ResolvedLanguage) -> String {
        switch codec {
        case .compat: return text(.codecCompat, lang: lang)
        case .size: return text(.codecSize, lang: lang)
        case .quality: return text(.codecQuality, lang: lang)
        case .h264: return "H.264"
        case .h265: return "H.265"
        case .av1: return "AV1"
        case .vp9: return "VP9"
        }
    }

    public static func subfolderLabel(_ mode: SubfolderMode, lang: ResolvedLanguage) -> String {
        switch mode {
        case .none: return text(.subfolderNone, lang: lang)
        case .site: return text(.subfolderSite, lang: lang)
        case .siteAuthor: return text(.subfolderSiteAuthor, lang: lang)
        }
    }

    public static func taskStatusLabel(_ status: TaskStatus, lang: ResolvedLanguage) -> String {
        switch status {
        case .queued: return text(.taskStatusQueued, lang: lang)
        case .running: return text(.taskStatusRunning, lang: lang)
        case .completed: return text(.taskStatusCompleted, lang: lang)
        case .failed: return text(.taskStatusFailed, lang: lang)
        case .cancelled: return text(.taskStatusCancelled, lang: lang)
        }
    }

    private static let zhTable: [L10nKey: String] = [
        .appName: "LinkGet",
        .openWorkspace: "打开工作区",
        .commandPalette: "命令面板",
        .quitApp: "退出 LinkGet",
        .navInbox: "收件箱与队列",
        .navLibrary: "媒体库与阅读",
        .navCloud: "网盘 · 磁力 · TG",
        .navAccounts: "账号与引导",
        .navMCP: "AI & MCP 接入",
        .navSettings: "设置与体检",

        .modeAuto: "自动",
        .modeVideo: "视频",
        .modePhoto: "图片",
        .modeAudio: "音频",
        .modeArticle: "文章",
        .modeRead: "AI阅读",
        .modeSniff: "嗅探",

        .destPhotos: "Apple 照片",
        .destFolder: "本地文件夹",
        .chooseFolder: "选择文件夹",
        .qualityBest: "最高画质",
        .quality4K: "4K 超清",
        .quality1440p: "2K 1440p",
        .quality1080p: "1080p 高清",
        .quality720p: "720p 标清",
        .quality480p: "480p 流畅",
        .qualityAudio: "仅音频",
        .codecCompat: "兼容优先 (H.264)",
        .codecSize: "体积最小",
        .codecQuality: "极限画质",
        .subfolderNone: "不分子目录",
        .subfolderSite: "按平台分目录",
        .subfolderSiteAuthor: "按平台/作者分目录",

        .inputPlaceholder: "粘贴链接、分享文案、磁力、网盘或拖入 .torrent / 二维码截图…",
        .clipboardNewLinkBadge: "检测到新链接 · 点击填入",
        .scanClipboardQR: "扫剪贴板二维码",
        .dropHintTitle: "松开即可识别导入",
        .dropHintSubtitle: "支持 .torrent 种子、二维码截图或链接",
        .passcodeBadge: "提取码",
        .advancedOptions: "高级选项",
        .startSave: "开始保存",
        .inspectFormats: "解析画质",
        .allowHDR: "保留 HDR / 杜比视界",
        .saveCover: "保存封面",
        .embedCover: "内嵌封面",
        .saveSubs: "下载字幕",
        .embedSubs: "内嵌字幕",
        .xGifUnder1MB: "X 动图 ≤1MB GIF",
        .danmakuASS: "B站弹幕 (.ass)",
        .gdriveBackup: "备份到 Google Drive",
        .subfolderLabel: "目录归档",
        .codecLabel: "编码策略",
        .qualityLabel: "清晰度",
        .liveQueue: "实时队列",
        .noActiveTasks: "暂无进行中的下载任务",
        .revealInFinder: "在访达中显示",
        .cancelAction: "取消",
        .retryAction: "重试",
        .copyAction: "复制",
        .copiedToast: "已复制到剪贴板",
        .clearAction: "清空",
        .openAction: "打开",
        .closeAction: "关闭",
        .backAction: "上一步",
        .nextAction: "下一步",
        .finishAction: "完成设置",

        .inboxSubtitle: "极速捕获音视频、图文、合集与离线文章，实时流式追踪进度。",
        .formatCardsTitle: "可选画质与编码",
        .galleryGridTitle: "图集多选",
        .gallerySelectAll: "全选",
        .galleryClearSelection: "清空",
        .gallerySelectedCount: "已选",
        .collectionTitle: "合集 / 播放列表选集",
        .collectionFilterPlaceholder: "按关键词筛选分集…",
        .collectionAfterCurrent: "当前之后",
        .queueSectionTitle: "下载队列",
        .downloadSelected: "下载所选",
        .taskStatusQueued: "排队中",
        .taskStatusRunning: "下载中",
        .taskStatusCompleted: "已完成",
        .taskStatusFailed: "失败",
        .taskStatusCancelled: "已取消",

        .diagnosisBadge: "智能错误诊断",
        .diagnosisOneClickFix: "一键修复",
        .diagnosisCopyCommand: "复制命令",
        .diagnosisStepsTitle: "排查步骤",
        .diagnosisRetryable: "可重试",

        .librarySubtitle: "SQLite FTS5 秒级全文检索，内置离线文章与 AI 阅读转写预览。",
        .librarySearchPlaceholder: "搜索标题、作者、正文或转写内容…",
        .libraryAllSites: "全部平台",
        .libraryAllFolders: "全部收藏夹",
        .libraryViewList: "列表",
        .libraryViewGrid: "封面网格",
        .libraryEmpty: "暂无匹配的媒体库条目",
        .libraryInspectorTitle: "条目详情",
        .libraryArticlePreview: "离线文章预览",
        .libraryTranscriptSummary: "AI 阅读摘要与转写",
        .libraryOpenOriginal: "打开原链接",

        .cloudSubtitle: "统一浏览五大网盘分享树、无做种 BT/磁力文件树与只读 Telegram 频道媒体。",
        .cloudTabPan: "网盘分享",
        .cloudTabTorrent: "磁力与种子",
        .cloudTabTelegram: "Telegram 频道",
        .cloudInputPlaceholder: "粘贴百度/夸克/123/Mega/PikPak 链接或 magnet: / .torrent 路径…",
        .cloudPasscodePlaceholder: "提取码 (自动识别)",
        .cloudParseButton: "解析文件树",
        .cloudSearchFilesPlaceholder: "递归搜索文件名…",
        .torrentDropLabel: "拖入 .torrent 文件或粘贴 magnet:? 链接",
        .torrentPrivateShield: "私有种子保护已启用",
        .torrentNoSeedBadge: "严格零上传 · 不做种",
        .tgPrivacyShieldTitle: "1:1 私聊隐私保护已启用",
        .tgPrivacyShieldBody: "LinkGet 仅支持只读扫描公开/已加入频道、群组、Bot 与收藏夹，内核级拒绝访问任何 1:1 私人私聊。",
        .tgFilterAll: "全部",
        .tgFilterVideo: "视频",
        .tgFilterAudio: "音频",
        .tgFilterDocument: "文档",
        .tgScanPlaceholder: "输入 t.me/频道名 或 saved…",
        .tgScanButton: "扫描媒体",

        .accountsSubtitle: "零 F12 扫码与可视化向导，所有登录态均经 macOS Keychain AES-GCM 加密存储。",
        .accountConnected: "已连接",
        .accountDisconnected: "未连接",
        .accountNeedsSetup: "待配置",
        .accountEncryptedBadge: "Keychain 加密",
        .accountRefreshAll: "刷新全部状态",
        .weixinZeroF12Action: "微信扫码登录 (腾讯元宝)",
        .qrLoginAction: "扫码登录",
        .setupWizardAction: "配置向导",
        .qrSheetTitle: "手机扫码授权登录",
        .qrStateWaiting: "等待扫码",
        .qrStateScanned: "已扫码，请在手机端确认",
        .qrStateConfirmed: "已连接成功",
        .qrStateExpired: "二维码已过期，请刷新",
        .qrCountdownSuffix: "秒后过期",
        .qrSimulateConfirm: "刷新二维码",
        .tgWizardTitle: "Telegram 凭据配置向导",
        .tgWizardSubtitle: "仅在 pan-engine 未内置凭据时需要；凭据将加密写入本地密钥库。",
        .tgWizardOpenSite: "打开 my.telegram.org/apps",
        .tgWizardApiIdLabel: "App api_id (纯数字)",
        .tgWizardApiHashLabel: "App api_hash (32 位十六进制)",
        .tgWizardBuiltinHint: "提示：若 linkget-pan 已内置凭据，可直接返回点击「扫码登录」。",
        .tgWizardSaveAction: "校验并加密保存",
        .gdriveWizardTitle: "Google Drive 备份向导",
        .gdriveWizardSubtitle: "仅申请最小 drive.file 权限（只读写 LinkGet 自己创建的文件），通过 OAuth2 PKCE 授权。",
        .gdriveWizardOpenConsole: "打开 Google Cloud Console",
        .gdriveWizardDropClientJSON: "将下载的 client_secret.json 拖放至此处",
        .gdriveWizardSelectFile: "或点击选择 JSON 文件",
        .gdriveWizardValidBadge: "格式校验通过",
        .gdriveWizardInvalidBadge: "JSON 格式不合法（缺少 installed.client_id）",
        .gdriveWizardScopeNote: "最小权限范围：https://www.googleapis.com/auth/drive.file",

        .mcpSubtitle: "原生 stdio MCP 服务端，向 Claude Desktop、Cursor、Codex 与 T3 Code 暴露全部 20 个媒体与阅读工具。",
        .mcpToolsCountBadge: "20 个原生工具",
        .mcpCopyConfig: "一键复制配置",
        .mcpConfigCopied: "已复制客户端配置",
        .mcpDetectedBinary: "已检测二进制",
        .mcpGroupMedia: "音视频与嗅探",
        .mcpGroupArticles: "文章与评论",
        .mcpGroupAIRead: "AI 内容阅读",
        .mcpGroupCloud: "网盘 · BT · TG",
        .mcpGroupDiagnostics: "体检与排障",

        .settingsSubtitle: "自定义外观、开机自启、全局快捷键、代理与环境依赖体检。",
        .settingsLanguage: "界面语言",
        .langSystem: "跟随系统",
        .langZh: "简体中文",
        .langEn: "English",
        .settingsTheme: "主题外观",
        .themeSystem: "跟随系统",
        .themeDark: "黑曜石暗色",
        .themeLight: "瑞士浅色",
        .settingsLaunchAtLogin: "登录 macOS 时自动启动",
        .settingsLaunchAtLoginHint: "通过 macOS SMAppService 注册，常驻菜单栏无 Dock 图标。",
        .settingsGlobalHotkey: "全局捕获快捷键",
        .settingsClipboardWatch: "自动监测剪贴板链接",
        .settingsProxy: "代理覆盖",
        .settingsProxyPlaceholder: "留空自动检测系统代理，如 http://127.0.0.1:7890",
        .settingsCLIPath: "linkget 可执行文件路径",
        .settingsCLIPathPlaceholder: "留空自动探测 /opt/homebrew/bin/linkget",
        .settingsNotifications: "下载完成系统通知",
        .settingsCompletionSound: "完成提示音",
        .settingsReopenWelcome: "重新打开首次引导",
        .doctorTitle: "环境体检 (Doctor)",
        .doctorRunCheck: "立即体检",
        .doctorHealthy: "环境健康",
        .doctorNeedsAttention: "存在待处理项",
        .doctorBuildPanEngine: "一键编译 pan-engine",
        .helpCenterTitle: "内置帮助中心",
        .helpSearchPlaceholder: "搜索常见问题、命令或排障指南…",

        .onboardingTitle: "欢迎使用 LinkGet",
        .onboardingStep1Title: "环境与网络代理自检",
        .onboardingStep1Desc: "自动确认核心工具与系统代理状态，确保海内外平台均可稳定保存。",
        .onboardingStep2Title: "选择默认保存位置",
        .onboardingStep2Desc: "随时可在弹窗或设置中切换，不修改您原有的媒体库文件。",
        .onboardingStep3Title: "快捷键与拖放技巧",
        .onboardingStep3Desc: "按下全局快捷键秒速呼出并粘贴，或直接将 .torrent 与二维码截图拖入弹窗。",
        .onboardingPhotosDesc: "无缝归档至系统照片 App，自动识别 Live Photo 与原画质视频。",
        .onboardingFolderDesc: "保存到指定本地目录，支持按平台/作者自动分文件夹归档。",
        .onboardingHotkeyTip: "任意界面按下 ⌥⌘L 立即捕获剪贴板链接",
        .onboardingDropTip: "直接拖入 .torrent 种子、二维码 PNG/JPG 截图或网址",
        .onboardingSkip: "稍后再说",
        .onboardingGetStarted: "开始使用 LinkGet",

        .paletteSearchPlaceholder: "搜索工作区视图、快捷操作、账号、帮助或历史记录…",
        .paletteNoMatches: "未找到匹配命令",
        .paletteGroupNavigation: "工作区视图",
        .paletteGroupActions: "快捷操作",
        .paletteGroupAccounts: "账号登录",
        .paletteGroupHelp: "帮助主题",
        .paletteGroupHistory: "最近保存",
        .paletteActionScanQR: "扫描剪贴板二维码",
        .paletteActionDoctor: "运行环境体检 (Doctor)",
        .paletteActionBuildPan: "编译 Go pan-engine 引擎",
        .paletteActionToggleTheme: "切换深色 / 浅色外观",
        .paletteActionToggleLang: "切换中文 / English 语言",
        .paletteActionOpenWelcome: "打开首次欢迎引导",
    ]

    private static let enTable: [L10nKey: String] = [
        .appName: "LinkGet",
        .openWorkspace: "Open Workspace",
        .commandPalette: "Command Palette",
        .quitApp: "Quit LinkGet",
        .navInbox: "Inbox & Queue",
        .navLibrary: "Library & Reader",
        .navCloud: "Cloud · BT · TG",
        .navAccounts: "Accounts & Guides",
        .navMCP: "AI & MCP",
        .navSettings: "Settings & Doctor",

        .modeAuto: "Auto",
        .modeVideo: "Video",
        .modePhoto: "Photo",
        .modeAudio: "Audio",
        .modeArticle: "Article",
        .modeRead: "AI Read",
        .modeSniff: "Sniff",

        .destPhotos: "Apple Photos",
        .destFolder: "Local Folder",
        .chooseFolder: "Choose Folder",
        .qualityBest: "Best",
        .quality4K: "4K UHD",
        .quality1440p: "1440p QHD",
        .quality1080p: "1080p HD",
        .quality720p: "720p",
        .quality480p: "480p",
        .qualityAudio: "Audio Only",
        .codecCompat: "Compat (H.264)",
        .codecSize: "Smallest Size",
        .codecQuality: "Max Quality",
        .subfolderNone: "Flat Folder",
        .subfolderSite: "By Platform",
        .subfolderSiteAuthor: "By Platform / Author",

        .inputPlaceholder: "Paste URL, share text, magnet, cloud link, or drop .torrent / QR image…",
        .clipboardNewLinkBadge: "New link detected · Click to fill",
        .scanClipboardQR: "Scan Clipboard QR",
        .dropHintTitle: "Drop to Detect & Import",
        .dropHintSubtitle: "Supports .torrent files, QR screenshots, and URLs",
        .passcodeBadge: "Passcode",
        .advancedOptions: "Advanced Options",
        .startSave: "Save Now",
        .inspectFormats: "Inspect Formats",
        .allowHDR: "Allow HDR / Dolby Vision",
        .saveCover: "Save Cover",
        .embedCover: "Embed Cover",
        .saveSubs: "Save Subtitles",
        .embedSubs: "Embed Subtitles",
        .xGifUnder1MB: "X ≤1MB GIF",
        .danmakuASS: "Bilibili Danmaku (.ass)",
        .gdriveBackup: "Backup to Google Drive",
        .subfolderLabel: "Subfolder",
        .codecLabel: "Codec",
        .qualityLabel: "Quality",
        .liveQueue: "Live Queue",
        .noActiveTasks: "No active downloads",
        .revealInFinder: "Reveal in Finder",
        .cancelAction: "Cancel",
        .retryAction: "Retry",
        .copyAction: "Copy",
        .copiedToast: "Copied to clipboard",
        .clearAction: "Clear",
        .openAction: "Open",
        .closeAction: "Close",
        .backAction: "Back",
        .nextAction: "Next",
        .finishAction: "Finish",

        .inboxSubtitle: "Capture videos, galleries, playlists, and offline articles with live progress.",
        .formatCardsTitle: "Quality & Format Selection",
        .galleryGridTitle: "Gallery Multi-Select",
        .gallerySelectAll: "Select All",
        .galleryClearSelection: "Clear",
        .gallerySelectedCount: "Selected",
        .collectionTitle: "Collection & Playlist Selector",
        .collectionFilterPlaceholder: "Filter episodes by keyword…",
        .collectionAfterCurrent: "After Current",
        .queueSectionTitle: "Download Queue",
        .downloadSelected: "Download Selected",
        .taskStatusQueued: "Queued",
        .taskStatusRunning: "Downloading",
        .taskStatusCompleted: "Completed",
        .taskStatusFailed: "Failed",
        .taskStatusCancelled: "Cancelled",

        .diagnosisBadge: "Error Diagnosis",
        .diagnosisOneClickFix: "1-Click Fix",
        .diagnosisCopyCommand: "Copy Command",
        .diagnosisStepsTitle: "Fix Steps",
        .diagnosisRetryable: "Retryable",

        .librarySubtitle: "SQLite FTS5 instant search with inline archived articles & AI read transcripts.",
        .librarySearchPlaceholder: "Search titles, authors, article text, or transcripts…",
        .libraryAllSites: "All Sites",
        .libraryAllFolders: "All Folders",
        .libraryViewList: "List",
        .libraryViewGrid: "Cover Grid",
        .libraryEmpty: "No matching library items",
        .libraryInspectorTitle: "Inspector",
        .libraryArticlePreview: "Archived Markdown Article",
        .libraryTranscriptSummary: "AI Read Summary & Transcript",
        .libraryOpenOriginal: "Open Original URL",

        .cloudSubtitle: "Browse Baidu/Quark/123Pan/Mega/PikPak trees, zero-upload BT/Magnet files, and read-only Telegram channels.",
        .cloudTabPan: "Cloud Shares",
        .cloudTabTorrent: "Torrent & Magnet",
        .cloudTabTelegram: "Telegram Channels",
        .cloudInputPlaceholder: "Paste Baidu/Quark/123Pan/Mega/PikPak share URL or magnet: / .torrent…",
        .cloudPasscodePlaceholder: "Passcode (auto)",
        .cloudParseButton: "Parse Tree",
        .cloudSearchFilesPlaceholder: "Recursive file search…",
        .torrentDropLabel: "Drop a .torrent file or paste a magnet:? URI",
        .torrentPrivateShield: "Private Torrent Shield Active",
        .torrentNoSeedBadge: "Strict No-Seed · 0 Upload",
        .tgPrivacyShieldTitle: "1:1 Private DM Privacy Shield Active",
        .tgPrivacyShieldBody: "LinkGet only reads public/joined channels, groups, bots, and Saved Messages. Private 1:1 DMs are strictly refused by design.",
        .tgFilterAll: "All",
        .tgFilterVideo: "Video",
        .tgFilterAudio: "Audio",
        .tgFilterDocument: "Document",
        .tgScanPlaceholder: "Enter t.me/channel or saved…",
        .tgScanButton: "Scan Media",

        .accountsSubtitle: "Zero-F12 QR sign-in and guided setup wizards. All credentials are encrypted via macOS Keychain AES-GCM.",
        .accountConnected: "Connected",
        .accountDisconnected: "Not Connected",
        .accountNeedsSetup: "Setup Required",
        .accountEncryptedBadge: "Keychain AES-GCM",
        .accountRefreshAll: "Refresh All",
        .weixinZeroF12Action: "WeChat QR Login (Yuanbao)",
        .qrLoginAction: "QR Sign-In",
        .setupWizardAction: "Setup Wizard",
        .qrSheetTitle: "Scan QR to Sign In",
        .qrStateWaiting: "Waiting for scan",
        .qrStateScanned: "Scanned · Confirm on phone",
        .qrStateConfirmed: "Connected",
        .qrStateExpired: "QR expired · Refresh",
        .qrCountdownSuffix: "s remaining",
        .qrSimulateConfirm: "Refresh QR",
        .tgWizardTitle: "Telegram API Setup Wizard",
        .tgWizardSubtitle: "Only required when pan-engine lacks built-in credentials. Saved encrypted at rest.",
        .tgWizardOpenSite: "Open my.telegram.org/apps",
        .tgWizardApiIdLabel: "App api_id (digits)",
        .tgWizardApiHashLabel: "App api_hash (32-char hex)",
        .tgWizardBuiltinHint: "Tip: If linkget-pan has built-in credentials, go back and use QR Sign-In directly.",
        .tgWizardSaveAction: "Validate & Save Encrypted",
        .gdriveWizardTitle: "Google Drive Backup Wizard",
        .gdriveWizardSubtitle: "Uses minimal drive.file OAuth2 PKCE scope (accesses only files created by LinkGet).",
        .gdriveWizardOpenConsole: "Open Google Cloud Console",
        .gdriveWizardDropClientJSON: "Drop downloaded client_secret.json here",
        .gdriveWizardSelectFile: "Or choose JSON file",
        .gdriveWizardValidBadge: "Valid Desktop OAuth JSON",
        .gdriveWizardInvalidBadge: "Invalid JSON (missing installed.client_id)",
        .gdriveWizardScopeNote: "Minimal Scope: https://www.googleapis.com/auth/drive.file",

        .mcpSubtitle: "Native stdio MCP server exposing all 20 LinkGet tools to Claude Desktop, Cursor, Codex, and T3 Code.",
        .mcpToolsCountBadge: "20 Native Tools",
        .mcpCopyConfig: "1-Click Copy Config",
        .mcpConfigCopied: "Client config copied",
        .mcpDetectedBinary: "Detected Binary",
        .mcpGroupMedia: "Media & Sniffing",
        .mcpGroupArticles: "Articles & Comments",
        .mcpGroupAIRead: "AI Content Reading",
        .mcpGroupCloud: "Cloud · BT · TG",
        .mcpGroupDiagnostics: "Diagnostics & Setup",

        .settingsSubtitle: "Configure language, theme, launch at login, global hotkey, proxy, and tool health.",
        .settingsLanguage: "Language",
        .langSystem: "System",
        .langZh: "简体中文",
        .langEn: "English",
        .settingsTheme: "Appearance",
        .themeSystem: "System",
        .themeDark: "Obsidian Dark",
        .themeLight: "Swiss Light",
        .settingsLaunchAtLogin: "Launch at Login",
        .settingsLaunchAtLoginHint: "Registered via macOS SMAppService; stays quietly in the menu bar.",
        .settingsGlobalHotkey: "Global Capture Hotkey",
        .settingsClipboardWatch: "Watch Clipboard for Links",
        .settingsProxy: "Proxy Override",
        .settingsProxyPlaceholder: "Leave empty for system proxy, e.g. http://127.0.0.1:7890",
        .settingsCLIPath: "linkget Binary Path",
        .settingsCLIPathPlaceholder: "Leave empty to auto-detect /opt/homebrew/bin/linkget",
        .settingsNotifications: "Completion Notifications",
        .settingsCompletionSound: "Completion Sound",
        .settingsReopenWelcome: "Reopen First-Run Welcome",
        .doctorTitle: "Environment Doctor",
        .doctorRunCheck: "Run Doctor",
        .doctorHealthy: "Healthy",
        .doctorNeedsAttention: "Needs Attention",
        .doctorBuildPanEngine: "Build pan-engine",
        .helpCenterTitle: "Built-in Help Center",
        .helpSearchPlaceholder: "Search topics, flags, or troubleshooting…",

        .onboardingTitle: "Welcome to LinkGet",
        .onboardingStep1Title: "Environment & Proxy Check",
        .onboardingStep1Desc: "Verify core media tools and system proxy detection for reliable domestic & global downloads.",
        .onboardingStep2Title: "Default Save Destination",
        .onboardingStep2Desc: "Switch anytime from the menu bar or Settings without touching existing libraries.",
        .onboardingStep3Title: "Hotkey & Drag-Drop Tips",
        .onboardingStep3Desc: "Press your global hotkey anywhere to capture links, or drop .torrent & QR images directly.",
        .onboardingPhotosDesc: "Archive directly to Apple Photos with Live Photo and original-quality support.",
        .onboardingFolderDesc: "Save to a local directory with optional platform/author subfolder organization.",
        .onboardingHotkeyTip: "Press ⌥⌘L anywhere to capture the clipboard link",
        .onboardingDropTip: "Drop .torrent files, QR PNG/JPG screenshots, or URLs onto LinkGet",
        .onboardingSkip: "Skip for Now",
        .onboardingGetStarted: "Start Using LinkGet",

        .paletteSearchPlaceholder: "Search views, quick actions, accounts, help, or history…",
        .paletteNoMatches: "No matching commands",
        .paletteGroupNavigation: "Workspace Views",
        .paletteGroupActions: "Quick Actions",
        .paletteGroupAccounts: "Accounts",
        .paletteGroupHelp: "Help Topics",
        .paletteGroupHistory: "Recent History",
        .paletteActionScanQR: "Scan Clipboard QR Code",
        .paletteActionDoctor: "Run Environment Doctor",
        .paletteActionBuildPan: "Build Go pan-engine Binary",
        .paletteActionToggleTheme: "Toggle Dark / Light Theme",
        .paletteActionToggleLang: "Switch Language (ZH / EN)",
        .paletteActionOpenWelcome: "Open First-Run Welcome",
    ]
}
