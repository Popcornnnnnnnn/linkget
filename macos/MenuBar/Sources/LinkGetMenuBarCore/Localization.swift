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
    case openWorkspace
    case navHome
    case navAccounts
    case navSettings

    // Workspace controls
    case general
    case earlier
    case summary
    case quickLook
    case fileUnavailable
    case openPhotos
    case copyLink
    case openTorrent
    case scanTelegram
    case addSource
    case save
    case pictureQuality
    case range
    case mediaType
    case saveTo
    case chooseDestination
    case allItems
    case thisEpisode
    case chooseImages
    case chooseEpisodes
    case showInLibrary
    case current
    case emptyTorrent
    case episodePosition
    case loadingPreview
    case previewFailed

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
    case scanClipboardQR
    case passcodeBadge
    case startSave
    case allowHDR
    case saveCover
    case embedCover
    case saveSubs
    case embedSubs
    case gdriveBackup
    case codecLabel
    case qualityLabel
    case revealInFinder
    case cancelAction
    case retryAction
    case copiedToast
    case clearAction
    case openAction
    case closeAction
    case backAction
    case nextAction

    // Inbox & Interactive Selectors (U11-U13)
    case gallerySelectAll
    case galleryClearSelection
    case collectionFilterPlaceholder
    case collectionAfterCurrent
    case downloadSelected
    case taskStatusQueued
    case taskStatusRunning
    case taskStatusCompleted
    case taskStatusFailed
    case taskStatusCancelled

    // Diagnosis (U08)
    case diagnosisBadge
    case diagnosisCopyCommand

    // Library & Reader (U15)
    case librarySubtitle
    case libraryAllSites
    case libraryAllFolders
    case libraryViewList
    case libraryViewGrid
    case libraryEmpty
    case libraryOpenOriginal

    // Cloud / BT / TG (U14)
    case cloudPasscodePlaceholder
    case cloudSearchFilesPlaceholder
    case torrentDropLabel
    case torrentPrivateShield
    case torrentNoSeedBadge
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
    case accountExpired
    case accountNeedsSetup
    case accountRefreshAll
    case weixinZeroF12Action
    case qrLoginAction
    case setupWizardAction
    case qrSheetTitle
    case qrStateWaiting
    case qrStateScanned
    case qrStateConfirmed
    case qrStateExpired
    case qrSimulateConfirm
    case tgWizardTitle
    case tgWizardApiIdLabel
    case tgWizardApiHashLabel
    case gdriveWizardTitle
    case gdriveWizardDropClientJSON
    case gdriveWizardSelectFile
    case gdriveWizardInvalidBadge
    case gdriveWizardScopeNote

    // MCP Hub (U19)
    case mcpCopyConfig
    case mcpConfigCopied
    case mcpGroupMedia
    case mcpGroupArticles
    case mcpGroupAIRead
    case mcpGroupCloud
    case mcpGroupDiagnostics

    // Settings & Doctor & Help (U09, U10, U17)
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
    case doctorRunCheck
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

    // Round 2 Polish & State-Honest Keys
    case engineReady
    case engineMissing
    case readOnlyBadge
    case dirLabel
    case reloginAction
    case disconnectAction
    case technicalDetails
    case doctorChecking
    case doctorUnchecked
    case qrStateLoading
    case qrStateFailed
    case sortNewest
    case sortLargest
    case sortTitle
    case componentDetails
    case envReadySummary

    // Round 3 Flagship Polish Keys
    case dismissLater
    case accountNoSignInNeeded
    case networkProxySettings

    // Round 4 Final Polish Keys
    case doneAction
    case qrExpiredShort
    case qrConfirmedShort
    case doctorEngineMissing
    case doctorEngineMissingHint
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
        .general: "通用",
        .earlier: "更早保存",
        .summary: "摘要",
        .quickLook: "快速查看",
        .fileUnavailable: "没有可用的本地文件",
        .openPhotos: "打开照片",
        .copyLink: "复制链接",
        .openTorrent: "打开 .torrent…",
        .scanTelegram: "扫描 Telegram 收藏或频道…",
        .addSource: "添加来源",
        .save: "保存",
        .pictureQuality: "画质",
        .range: "范围",
        .mediaType: "类型",
        .saveTo: "存到",
        .chooseDestination: "选择文件夹…",
        .allItems: "全部",
        .thisEpisode: "仅这一集",
        .chooseImages: "选择图片",
        .chooseEpisodes: "选择分集",
        .showInLibrary: "在主窗口中查看",
        .current: "当前",
        .emptyTorrent: "未获取到文件列表。请打开本地种子文件重试。",
        .episodePosition: "合集第 %d 集，共 %d 集",
        .loadingPreview: "正在加载预览…",
        .previewFailed: "暂时无法预览，仍可保存。",
        .openWorkspace: "打开主窗口",
        .navHome: "保存与搜索",
        .navAccounts: "账号",
        .navSettings: "设置",

        .modeAuto: "自动识别",
        .modeVideo: "视频",
        .modePhoto: "图片",
        .modeAudio: "音频",
        .modeArticle: "文章",
        .modeRead: "AI 阅读",
        .modeSniff: "网页资源",

        .destPhotos: "照片",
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
        .scanClipboardQR: "扫剪贴板二维码",
        .passcodeBadge: "提取码",
        .startSave: "开始保存",
        .allowHDR: "保留 HDR / 杜比视界",
        .saveCover: "保存封面",
        .embedCover: "内嵌封面",
        .saveSubs: "下载字幕",
        .embedSubs: "内嵌字幕",
        .gdriveBackup: "备份到 Google Drive",
        .codecLabel: "编码策略",
        .qualityLabel: "清晰度",
        .revealInFinder: "在访达中显示",
        .cancelAction: "取消",
        .retryAction: "重试",
        .copiedToast: "已复制到剪贴板",
        .clearAction: "清空",
        .openAction: "打开",
        .closeAction: "关闭",
        .backAction: "上一步",
        .nextAction: "下一步",
        .gallerySelectAll: "全选",
        .galleryClearSelection: "清空",
        .collectionFilterPlaceholder: "筛选分集…",
        .collectionAfterCurrent: "当前之后",
        .downloadSelected: "下载所选",
        .taskStatusQueued: "排队中",
        .taskStatusRunning: "下载中",
        .taskStatusCompleted: "已完成",
        .taskStatusFailed: "失败",
        .taskStatusCancelled: "已取消",

        .diagnosisBadge: "需要处理",
        .diagnosisCopyCommand: "复制终端命令",

        .librarySubtitle: "已保存媒体与离线阅读",
        .libraryAllSites: "全部平台",
        .libraryAllFolders: "全部收藏夹",
        .libraryViewList: "列表",
        .libraryViewGrid: "封面网格",
        .libraryEmpty: "没有找到匹配的内容",
        .libraryOpenOriginal: "打开原链接",

        .cloudPasscodePlaceholder: "自动识别",
        .cloudSearchFilesPlaceholder: "搜索文件名…",
        .torrentDropLabel: "拖入 .torrent 文件或粘贴 magnet:? 链接",
        .torrentPrivateShield: "私有种子保护已启用",
        .torrentNoSeedBadge: "严格零上传 · 不做种",
        .tgPrivacyShieldBody: "只扫描频道、群组、机器人和收藏，不读取一对一私聊。",
        .tgFilterAll: "全部",
        .tgFilterVideo: "视频",
        .tgFilterAudio: "音频",
        .tgFilterDocument: "文档",
        .tgScanPlaceholder: "输入 t.me/频道名 或 saved…",
        .tgScanButton: "扫描媒体",

        .accountsSubtitle: "平台登录与云端备份",
        .accountConnected: "已连接",
        .accountExpired: "登录已过期",
        .accountNeedsSetup: "待配置",
        .accountRefreshAll: "刷新状态",
        .weixinZeroF12Action: "微信扫码登录",
        .qrLoginAction: "扫码登录",
        .setupWizardAction: "开始配置",
        .qrSheetTitle: "手机扫码授权登录",
        .qrStateWaiting: "等待扫码",
        .qrStateScanned: "已扫码，请在手机端确认",
        .qrStateConfirmed: "已连接成功",
        .qrStateExpired: "二维码已过期，请刷新",
        .qrSimulateConfirm: "刷新二维码",
        .tgWizardTitle: "Telegram 凭据配置向导",
        .tgWizardApiIdLabel: "App api_id（纯数字）",
        .tgWizardApiHashLabel: "App api_hash（32 位十六进制）",
        .gdriveWizardTitle: "Google Drive 备份向导",
        .gdriveWizardDropClientJSON: "将下载的 client_secret.json 拖放至此处",
        .gdriveWizardSelectFile: "或点击选择 JSON 文件",
        .gdriveWizardInvalidBadge: "JSON 格式不合法（缺少客户端凭据）",
        .gdriveWizardScopeNote: "仅限 LinkGet 专属目录，最小权限授权",
        .mcpCopyConfig: "复制配置",
        .mcpConfigCopied: "已复制配置",
        .mcpGroupMedia: "音视频与嗅探",
        .mcpGroupArticles: "文章与评论",
        .mcpGroupAIRead: "AI 内容阅读",
        .mcpGroupCloud: "网盘与磁力",
        .mcpGroupDiagnostics: "体检与排障",

        .settingsLanguage: "界面语言",
        .langSystem: "跟随系统",
        .langZh: "简体中文",
        .langEn: "English",
        .settingsTheme: "主题外观",
        .themeSystem: "跟随系统",
        .themeDark: "深色",
        .themeLight: "浅色",
        .settingsLaunchAtLogin: "开机自动启动",
        .settingsLaunchAtLoginHint: "常驻菜单栏，不占用 Dock",
        .settingsGlobalHotkey: "全局捕获快捷键",
        .settingsClipboardWatch: "自动监测剪贴板链接",
        .settingsProxy: "网络代理",
        .settingsProxyPlaceholder: "留空默认跟随系统代理，如 http://127.0.0.1:7890",
        .settingsCLIPath: "自定义引擎路径",
        .settingsCLIPathPlaceholder: "留空自动探测系统路径",
        .settingsNotifications: "下载完成系统通知",
        .settingsCompletionSound: "完成提示音",
        .settingsReopenWelcome: "重新打开引导",
        .doctorRunCheck: "立即体检",
        .doctorNeedsAttention: "存在待处理项",
        .doctorBuildPanEngine: "安装 / 修复网盘组件",
        .helpCenterTitle: "帮助中心",
        .helpSearchPlaceholder: "搜索常见问题或排障指南…",

        .onboardingTitle: "欢迎使用 LinkGet",
        .onboardingStep1Title: "粘贴任意链接，一键保存到照片或文件夹",
        .onboardingStep1Desc: "粘贴视频、网盘或频道链接，按回车就会保存。网盘和频道会先列出文件给你选。",
        .onboardingStep2Title: "选择默认保存位置",
        .onboardingStep2Desc: "随时可在菜单栏或设置中切换，不会修改原有图库文件。",
        .onboardingStep3Title: "按需连接平台账号（可选）",
        .onboardingStep3Desc: "无需登录即可直接保存公开内容；扫码连接后可解锁 4K 画质与网盘分享。",
        .onboardingPhotosDesc: "直接归档至 Apple 照片，自动保留 Live Photo 与原画质视频。",
        .onboardingFolderDesc: "保存到本地文件夹，支持按平台或作者自动归类。",
        .onboardingSkip: "稍后再说",
        .onboardingGetStarted: "开始使用 LinkGet",

        .paletteSearchPlaceholder: "搜索视图、快捷操作、账号、帮助或历史记录…",
        .paletteNoMatches: "未找到匹配命令",
        .paletteGroupNavigation: "前往",
        .paletteGroupActions: "快捷操作",
        .paletteGroupAccounts: "账号登录",
        .paletteGroupHelp: "帮助主题",
        .paletteGroupHistory: "最近保存",
        .paletteActionScanQR: "扫描剪贴板二维码",
        .paletteActionDoctor: "运行环境体检",
        .paletteActionBuildPan: "安装 / 修复网盘组件",
        .paletteActionToggleTheme: "切换深色 / 浅色外观",
        .paletteActionToggleLang: "切换中文 / English 语言",
        .paletteActionOpenWelcome: "打开首次欢迎引导",

        .engineReady: "引擎就绪",
        .engineMissing: "缺少下载组件",
        .readOnlyBadge: "只读",
        .dirLabel: "文件夹",
        .reloginAction: "重新登录",
        .disconnectAction: "退出登录",
        .technicalDetails: "查看技术详情",
        .doctorChecking: "正在检测…",
        .doctorUnchecked: "尚未检测",
        .qrStateLoading: "正在获取二维码…",
        .qrStateFailed: "获取二维码失败",
        .sortNewest: "最新保存",
        .sortLargest: "体积最大",
        .sortTitle: "按标题",
        .componentDetails: "查看组件详情",
        .envReadySummary: "运行环境正常",

        .dismissLater: "稍后处理",
        .accountNoSignInNeeded: "无需登录",
        .networkProxySettings: "网络代理设置",
        .doneAction: "完成",
        .qrExpiredShort: "已过期",
        .qrConfirmedShort: "已授权",
        .doctorEngineMissing: "缺少下载组件",
        .doctorEngineMissingHint: "未检测到 linkget 下载组件。请先安装 linkget CLI，或在下方指定它的路径，再重新检查。",
    ]

    private static let enTable: [L10nKey: String] = [
        .general: "General",
        .earlier: "Earlier",
        .summary: "Summary",
        .quickLook: "Quick Look",
        .fileUnavailable: "No local file available",
        .openPhotos: "Open Photos",
        .copyLink: "Copy Link",
        .openTorrent: "Open .torrent…",
        .scanTelegram: "Scan Telegram Saved Messages or Channel…",
        .addSource: "Add Source",
        .save: "Save",
        .pictureQuality: "Quality",
        .range: "Range",
        .mediaType: "Type",
        .saveTo: "Save to",
        .chooseDestination: "Choose Folder…",
        .allItems: "All items",
        .thisEpisode: "This episode",
        .chooseImages: "Choose images",
        .chooseEpisodes: "Choose episodes",
        .showInLibrary: "Show in Main Window",
        .current: "Current",
        .emptyTorrent: "No files found. Try opening a local .torrent file.",
        .episodePosition: "Episode %d of %d",
        .loadingPreview: "Loading preview…",
        .previewFailed: "Preview unavailable. You can still save.",
        .openWorkspace: "Open Main Window",
        .navHome: "Save & Search",
        .navAccounts: "Accounts",
        .navSettings: "Settings",

        .modeAuto: "Automatic",
        .modeVideo: "Video",
        .modePhoto: "Photo",
        .modeAudio: "Audio",
        .modeArticle: "Article",
        .modeRead: "AI Read",
        .modeSniff: "Web Media",

        .destPhotos: "Photos",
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
        .scanClipboardQR: "Scan Clipboard QR",
        .passcodeBadge: "Passcode",
        .startSave: "Save Now",
        .allowHDR: "Allow HDR / Dolby Vision",
        .saveCover: "Save Cover",
        .embedCover: "Embed Cover",
        .saveSubs: "Save Subtitles",
        .embedSubs: "Embed Subtitles",
        .gdriveBackup: "Backup to Google Drive",
        .codecLabel: "Codec",
        .qualityLabel: "Quality",
        .revealInFinder: "Reveal in Finder",
        .cancelAction: "Cancel",
        .retryAction: "Retry",
        .copiedToast: "Copied to clipboard",
        .clearAction: "Clear",
        .openAction: "Open",
        .closeAction: "Close",
        .backAction: "Back",
        .nextAction: "Next",
        .gallerySelectAll: "Select All",
        .galleryClearSelection: "Clear",
        .collectionFilterPlaceholder: "Filter episodes…",
        .collectionAfterCurrent: "After Current",
        .downloadSelected: "Download Selected",
        .taskStatusQueued: "Queued",
        .taskStatusRunning: "Downloading",
        .taskStatusCompleted: "Completed",
        .taskStatusFailed: "Failed",
        .taskStatusCancelled: "Cancelled",

        .diagnosisBadge: "Action Needed",
        .diagnosisCopyCommand: "Copy Command",

        .librarySubtitle: "Saved media, articles & AI notes",
        .libraryAllSites: "All Sites",
        .libraryAllFolders: "All Folders",
        .libraryViewList: "List",
        .libraryViewGrid: "Grid",
        .libraryEmpty: "Nothing matches your search",
        .libraryOpenOriginal: "Open Original",

        .cloudPasscodePlaceholder: "Auto",
        .cloudSearchFilesPlaceholder: "Search filenames…",
        .torrentDropLabel: "Drop a .torrent file or paste a magnet:? URI",
        .torrentPrivateShield: "Private Torrent Shield Active",
        .torrentNoSeedBadge: "Strict No-Seed · 0 Upload",
        .tgPrivacyShieldBody: "Only channels, groups, bots and Saved Messages are scanned. Private chats are blocked.",
        .tgFilterAll: "All",
        .tgFilterVideo: "Video",
        .tgFilterAudio: "Audio",
        .tgFilterDocument: "Document",
        .tgScanPlaceholder: "Enter t.me/channel or saved…",
        .tgScanButton: "Scan Media",

        .accountsSubtitle: "Platform sign-ins & cloud backup",
        .accountConnected: "Connected",
        .accountExpired: "Expired",
        .accountNeedsSetup: "Setup Needed",
        .accountRefreshAll: "Refresh",
        .weixinZeroF12Action: "WeChat QR",
        .qrLoginAction: "QR Sign-In",
        .setupWizardAction: "Set Up",
        .qrSheetTitle: "Scan QR to Sign In",
        .qrStateWaiting: "Waiting for scan",
        .qrStateScanned: "Scanned · Confirm on phone",
        .qrStateConfirmed: "Connected",
        .qrStateExpired: "QR expired · Refresh",
        .qrSimulateConfirm: "Refresh QR",
        .tgWizardTitle: "Telegram API Setup",
        .tgWizardApiIdLabel: "App api_id (digits)",
        .tgWizardApiHashLabel: "App api_hash (32-char hex)",
        .gdriveWizardTitle: "Google Drive Backup Setup",
        .gdriveWizardDropClientJSON: "Drop downloaded client_secret.json here",
        .gdriveWizardSelectFile: "Or choose JSON file",
        .gdriveWizardInvalidBadge: "Invalid JSON (missing client credentials)",
        .gdriveWizardScopeNote: "Minimal permission: dedicated LinkGet folder only",
        .mcpCopyConfig: "Copy Configuration",
        .mcpConfigCopied: "Copied",
        .mcpGroupMedia: "Media & Sniffing",
        .mcpGroupArticles: "Articles & Comments",
        .mcpGroupAIRead: "AI Content Reading",
        .mcpGroupCloud: "Cloud & Magnet",
        .mcpGroupDiagnostics: "Diagnostics & Setup",

        .settingsLanguage: "Language",
        .langSystem: "System",
        .langZh: "简体中文",
        .langEn: "English",
        .settingsTheme: "Appearance",
        .themeSystem: "System",
        .themeDark: "Dark",
        .themeLight: "Light",
        .settingsLaunchAtLogin: "Launch at Login",
        .settingsLaunchAtLoginHint: "Stay quietly in the menu bar without a Dock icon",
        .settingsGlobalHotkey: "Global Capture Hotkey",
        .settingsClipboardWatch: "Watch Clipboard for Links",
        .settingsProxy: "Network Proxy",
        .settingsProxyPlaceholder: "Follow system proxy by default, e.g. http://127.0.0.1:7890",
        .settingsCLIPath: "Custom Engine Path",
        .settingsCLIPathPlaceholder: "Leave empty to auto-detect",
        .settingsNotifications: "Completion Notifications",
        .settingsCompletionSound: "Completion Sound",
        .settingsReopenWelcome: "Reopen Welcome",
        .doctorRunCheck: "Run Check",
        .doctorNeedsAttention: "Needs Attention",
        .doctorBuildPanEngine: "Install / Repair Cloud Engine",
        .helpCenterTitle: "Help Center",
        .helpSearchPlaceholder: "Search topics or troubleshooting…",

        .onboardingTitle: "Welcome to LinkGet",
        .onboardingStep1Title: "Paste Any Link, Save to Photos or Folder",
        .onboardingStep1Desc: "Paste a video, share or channel link and press Return to save it. Shares and channels list their files first.",
        .onboardingStep2Title: "Default Save Destination",
        .onboardingStep2Desc: "Switch anytime from the menu bar or Settings without touching existing libraries.",
        .onboardingStep3Title: "Optional Accounts & Shortcuts",
        .onboardingStep3Desc: "Save public links right away, or connect platforms anytime for 4K and cloud shares.",
        .onboardingPhotosDesc: "Archive directly to Apple Photos with Live Photo and original-quality support.",
        .onboardingFolderDesc: "Save to a local directory with optional platform/author subfolder organization.",
        .onboardingSkip: "Skip for Now",
        .onboardingGetStarted: "Start Using LinkGet",

        .paletteSearchPlaceholder: "Search views, quick actions, accounts, help, or history…",
        .paletteNoMatches: "No matching commands",
        .paletteGroupNavigation: "Go To",
        .paletteGroupActions: "Quick Actions",
        .paletteGroupAccounts: "Accounts",
        .paletteGroupHelp: "Help Topics",
        .paletteGroupHistory: "Recent History",
        .paletteActionScanQR: "Scan Clipboard QR Code",
        .paletteActionDoctor: "Run Environment Check",
        .paletteActionBuildPan: "Install / Repair Cloud Engine",
        .paletteActionToggleTheme: "Toggle Dark / Light Appearance",
        .paletteActionToggleLang: "Switch Language (ZH / EN)",
        .paletteActionOpenWelcome: "Open First-Run Welcome",

        .engineReady: "Engine Ready",
        .engineMissing: "Engine missing",
        .readOnlyBadge: "Read-only",
        .dirLabel: "Folder",
        .reloginAction: "Sign In Again",
        .disconnectAction: "Sign Out",
        .technicalDetails: "Technical Details",
        .doctorChecking: "Checking…",
        .doctorUnchecked: "Not Checked",
        .qrStateLoading: "Loading QR code…",
        .qrStateFailed: "Failed to load QR code",
        .sortNewest: "Newest",
        .sortLargest: "Largest",
        .sortTitle: "Title",
        .componentDetails: "View Component Details",
        .envReadySummary: "Environment Ready",

        .dismissLater: "Dismiss",
        .accountNoSignInNeeded: "No Sign-In Needed",
        .networkProxySettings: "Network Proxy Settings",
        .doneAction: "Done",
        .qrExpiredShort: "Expired",
        .qrConfirmedShort: "Authorized",
        .doctorEngineMissing: "Downloader Missing",
        .doctorEngineMissingHint: "LinkGet CLI binary not found. Install it or set a custom path under Advanced & Developer Tools below, then click Run Check.",
    ]
}
