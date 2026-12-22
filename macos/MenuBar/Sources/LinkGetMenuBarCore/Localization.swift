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
    case navAccounts
    case navMCP
    case navSettings

    // Workspace controls
    case general
    case searchShortcut
    case lastSevenDays
    case earlier
    case summary
    case quickLook
    case fileUnavailable
    case savedInPhotos
    case openPhotos
    case copyLink
    case openTorrent
    case scanTelegram
    case addSource
    case inboxPrompt
    case showFiles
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
    case pasteSuggestion
    case episodePosition
    case loadingPreview
    case previewFailed
    case magnetMetadata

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
    case cloudPasscodePlaceholder
    case cloudParseButton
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

    // Round 2 Polish & State-Honest Keys
    case engineReady
    case engineMissing
    case engineChecking
    case readOnlyBadge
    case dirLabel
    case moreModes
    case useClipboardAction
    case manageAction
    case reloginAction
    case disconnectAction
    case technicalDetails
    case advancedDevTools
    case captureAndNotifications
    case doctorChecking
    case doctorUnchecked
    case qrStateLoading
    case qrStateFailed
    case qrExpiresSuffix
    case sortNewest
    case sortLargest
    case sortTitle
    case proxyOptionalLabel
    case componentDetails
    case envReadySummary

    // Round 3 Flagship Polish Keys
    case dismissLater
    case chooseAllFormatsInWorkspace
    case accountSectionContent
    case accountSectionCloud
    case accountSectionBackup
    case accountSignInAction
    case accountNoSignInNeeded
    case accountNoSignInBadge
    case mcpStdioReady
    case dropHintOneLine
    case networkProxySettings

    // Round 4 Final Polish Keys
    case libraryEmptyTitle
    case libraryEmptySubtitle
    case libraryGoToInbox
    case inboxEmptyHint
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
        .searchShortcut: "搜索  ⌘F",
        .lastSevenDays: "最近七天",
        .earlier: "更早",
        .summary: "摘要",
        .quickLook: "快速查看",
        .fileUnavailable: "没有可用的本地文件",
        .savedInPhotos: "已存入 Apple 照片",
        .openPhotos: "打开 Apple 照片",
        .copyLink: "复制链接",
        .openTorrent: "打开 .torrent…",
        .scanTelegram: "扫描 Telegram 收藏或频道…",
        .addSource: "添加来源",
        .inboxPrompt: "粘贴链接，或拖入种子和二维码",
        .showFiles: "查看文件",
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
        .showInLibrary: "在媒体库中查看",
        .current: "当前",
        .emptyTorrent: "未获取到文件列表。请打开本地种子文件重试。",
        .pasteSuggestion: "粘贴剪贴板里的%@链接",
        .episodePosition: "·  合集第 %d 集，共 %d 集",
        .loadingPreview: "正在加载预览…",
        .previewFailed: "暂时无法预览，仍可保存。",
        .magnetMetadata: "联网获取文件列表",

        .appName: "LinkGet",
        .openWorkspace: "打开工作区",
        .commandPalette: "命令面板",
        .quitApp: "退出 LinkGet",
        .navInbox: "收件箱",
        .navLibrary: "媒体库",
        .navAccounts: "账号",
        .navMCP: "AI & MCP",
        .navSettings: "设置",

        .modeAuto: "自动",
        .modeVideo: "视频",
        .modePhoto: "图片",
        .modeAudio: "音频",
        .modeArticle: "文章",
        .modeRead: "AI 阅读",
        .modeSniff: "网页资源",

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

        .formatCardsTitle: "可选画质与编码",
        .galleryGridTitle: "图集多选",
        .gallerySelectAll: "全选",
        .galleryClearSelection: "清空",
        .gallerySelectedCount: "已选",
        .collectionTitle: "合集选集",
        .collectionFilterPlaceholder: "筛选分集…",
        .collectionAfterCurrent: "当前之后",
        .queueSectionTitle: "下载队列",
        .downloadSelected: "下载所选",
        .taskStatusQueued: "排队中",
        .taskStatusRunning: "下载中",
        .taskStatusCompleted: "已完成",
        .taskStatusFailed: "失败",
        .taskStatusCancelled: "已取消",

        .diagnosisBadge: "需要处理",
        .diagnosisOneClickFix: "立即修复",
        .diagnosisCopyCommand: "复制终端命令",
        .diagnosisStepsTitle: "排查步骤",
        .diagnosisRetryable: "可重试",

        .librarySubtitle: "已保存媒体与离线阅读",
        .librarySearchPlaceholder: "搜索标题、作者、正文或摘要…",
        .libraryAllSites: "全部平台",
        .libraryAllFolders: "全部收藏夹",
        .libraryViewList: "列表",
        .libraryViewGrid: "封面网格",
        .libraryEmpty: "暂无匹配的媒体库条目",
        .libraryInspectorTitle: "条目详情",
        .libraryArticlePreview: "离线文章阅读",
        .libraryTranscriptSummary: "AI 阅读摘要",
        .libraryOpenOriginal: "打开原链接",

        .cloudPasscodePlaceholder: "自动识别",
        .cloudParseButton: "查看文件",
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
        .accountDisconnected: "未连接",
        .accountNeedsSetup: "待配置",
        .accountEncryptedBadge: "凭据保存在本机钥匙串",
        .accountRefreshAll: "刷新状态",
        .weixinZeroF12Action: "微信扫码登录",
        .qrLoginAction: "扫码登录",
        .setupWizardAction: "开始配置",
        .qrSheetTitle: "手机扫码授权登录",
        .qrStateWaiting: "等待扫码",
        .qrStateScanned: "已扫码，请在手机端确认",
        .qrStateConfirmed: "已连接成功",
        .qrStateExpired: "二维码已过期，请刷新",
        .qrCountdownSuffix: "后过期",
        .qrSimulateConfirm: "刷新二维码",
        .tgWizardTitle: "Telegram 凭据配置向导",
        .tgWizardSubtitle: "仅在未内置凭据时需要；凭据将加密保存在本机钥匙串。",
        .tgWizardOpenSite: "打开 my.telegram.org/apps",
        .tgWizardApiIdLabel: "App api_id（纯数字）",
        .tgWizardApiHashLabel: "App api_hash（32 位十六进制）",
        .tgWizardBuiltinHint: "提示：若已内置凭据，可直接返回点击「扫码登录」。",
        .tgWizardSaveAction: "校验并加密保存",
        .gdriveWizardTitle: "Google Drive 备份向导",
        .gdriveWizardSubtitle: "仅授权专属备份目录，自动同步下载记录，不读取网盘内其他文件。",
        .gdriveWizardOpenConsole: "打开 Google Cloud Console",
        .gdriveWizardDropClientJSON: "将下载的 client_secret.json 拖放至此处",
        .gdriveWizardSelectFile: "或点击选择 JSON 文件",
        .gdriveWizardValidBadge: "格式校验通过",
        .gdriveWizardInvalidBadge: "JSON 格式不合法（缺少客户端凭据）",
        .gdriveWizardScopeNote: "仅限 LinkGet 专属目录，最小权限授权",

        .mcpToolsCountBadge: "20 项工具",
        .mcpCopyConfig: "复制配置",
        .mcpConfigCopied: "已复制配置",
        .mcpDetectedBinary: "已检测路径",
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
        .doctorTitle: "环境体检",
        .doctorRunCheck: "立即体检",
        .doctorHealthy: "运行环境正常",
        .doctorNeedsAttention: "存在待处理项",
        .doctorBuildPanEngine: "安装 / 修复网盘组件",
        .helpCenterTitle: "帮助中心",
        .helpSearchPlaceholder: "搜索常见问题或排障指南…",

        .onboardingTitle: "欢迎使用 LinkGet",
        .onboardingStep1Title: "粘贴任意链接，一键保存到照片或文件夹",
        .onboardingStep1Desc: "在收件箱粘贴视频、网盘或频道链接。媒体会自动预览，按回车保存或查看文件。",
        .onboardingStep2Title: "选择默认保存位置",
        .onboardingStep2Desc: "随时可在菜单栏或设置中切换，不会修改原有图库文件。",
        .onboardingStep3Title: "按需连接平台账号（可选）",
        .onboardingStep3Desc: "无需登录即可直接保存公开内容；扫码连接后可解锁 4K 画质与网盘分享。",
        .onboardingPhotosDesc: "直接归档至 Apple 照片，自动保留 Live Photo 与原画质视频。",
        .onboardingFolderDesc: "保存到本地文件夹，支持按平台或作者自动归类。",
        .onboardingHotkeyTip: "任意界面按下 ⌥⌘L 立即捕获剪贴板链接",
        .onboardingDropTip: "直接拖入 .torrent 种子、二维码截图或网址",
        .onboardingSkip: "稍后再说",
        .onboardingGetStarted: "开始使用 LinkGet",

        .paletteSearchPlaceholder: "搜索视图、快捷操作、账号、帮助或历史记录…",
        .paletteNoMatches: "未找到匹配命令",
        .paletteGroupNavigation: "工作区视图",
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
        .engineChecking: "正在检测引擎…",
        .readOnlyBadge: "只读",
        .dirLabel: "文件夹",
        .moreModes: "更多",
        .useClipboardAction: "替换",
        .manageAction: "管理",
        .reloginAction: "重新登录",
        .disconnectAction: "退出登录",
        .technicalDetails: "查看技术详情",
        .advancedDevTools: "高级与开发者工具",
        .captureAndNotifications: "捕获与通知",
        .doctorChecking: "正在检测…",
        .doctorUnchecked: "尚未检测",
        .qrStateLoading: "正在获取二维码…",
        .qrStateFailed: "获取二维码失败",
        .qrExpiresSuffix: "后过期",
        .sortNewest: "最新保存",
        .sortLargest: "体积最大",
        .sortTitle: "按标题",
        .proxyOptionalLabel: "网络代理（可选 · 默认跟随系统）",
        .componentDetails: "查看组件详情",
        .envReadySummary: "运行环境正常",

        .dismissLater: "稍后处理",
        .chooseAllFormatsInWorkspace: "在工作区选择全部格式…",
        .accountSectionContent: "内容平台",
        .accountSectionCloud: "网盘服务",
        .accountSectionBackup: "云端备份",
        .accountSignInAction: "账号登录",
        .accountNoSignInNeeded: "无需登录",
        .accountNoSignInBadge: "免登录",
        .mcpStdioReady: "stdio 就绪",
        .dropHintOneLine: "支持拖入 .torrent 种子或二维码截图",
        .networkProxySettings: "网络代理设置",

        .libraryEmptyTitle: "媒体库为空",
        .libraryEmptySubtitle: "在收件箱粘贴链接即可保存媒体与离线文章",
        .libraryGoToInbox: "前往收件箱",
        .inboxEmptyHint: "复制链接后按 ⌥⌘L，或直接粘贴到上方",
        .doneAction: "完成",
        .qrExpiredShort: "已过期",
        .qrConfirmedShort: "已授权",
        .doctorEngineMissing: "缺少下载组件",
        .doctorEngineMissingHint: "未检测到 linkget 下载组件。请先安装 linkget CLI，或在下方「高级与开发者工具」中指定路径后重新体检。",
    ]

    private static let enTable: [L10nKey: String] = [
        .general: "General",
        .searchShortcut: "Search  ⌘F",
        .lastSevenDays: "Last 7 Days",
        .earlier: "Earlier",
        .summary: "Summary",
        .quickLook: "Quick Look",
        .fileUnavailable: "No local file available",
        .savedInPhotos: "Saved in Apple Photos",
        .openPhotos: "Open Apple Photos",
        .copyLink: "Copy Link",
        .openTorrent: "Open .torrent…",
        .scanTelegram: "Scan Telegram Saved Messages or Channel…",
        .addSource: "Add Source",
        .inboxPrompt: "Paste a link or drop a torrent or QR image",
        .showFiles: "Show Files",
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
        .showInLibrary: "Show in Library",
        .current: "Current",
        .emptyTorrent: "No files found. Try opening a local .torrent file.",
        .pasteSuggestion: "Paste %@ link from clipboard",
        .episodePosition: "·  Episode %d of %d",
        .loadingPreview: "Loading preview…",
        .previewFailed: "Preview unavailable. You can still save.",
        .magnetMetadata: "Fetch Metadata",

        .appName: "LinkGet",
        .openWorkspace: "Open Workspace",
        .commandPalette: "Command Palette",
        .quitApp: "Quit LinkGet",
        .navInbox: "Inbox",
        .navLibrary: "Library",
        .navAccounts: "Accounts",
        .navMCP: "AI & MCP",
        .navSettings: "Settings",

        .modeAuto: "Auto",
        .modeVideo: "Video",
        .modePhoto: "Photo",
        .modeAudio: "Audio",
        .modeArticle: "Article",
        .modeRead: "AI Read",
        .modeSniff: "Web Media",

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

        .formatCardsTitle: "Quality & Format",
        .galleryGridTitle: "Gallery Selection",
        .gallerySelectAll: "Select All",
        .galleryClearSelection: "Clear",
        .gallerySelectedCount: "Selected",
        .collectionTitle: "Episodes",
        .collectionFilterPlaceholder: "Filter episodes…",
        .collectionAfterCurrent: "After Current",
        .queueSectionTitle: "Download Queue",
        .downloadSelected: "Download Selected",
        .taskStatusQueued: "Queued",
        .taskStatusRunning: "Downloading",
        .taskStatusCompleted: "Completed",
        .taskStatusFailed: "Failed",
        .taskStatusCancelled: "Cancelled",

        .diagnosisBadge: "Action Needed",
        .diagnosisOneClickFix: "Fix Now",
        .diagnosisCopyCommand: "Copy Command",
        .diagnosisStepsTitle: "Fix Steps",
        .diagnosisRetryable: "Can retry",

        .librarySubtitle: "Saved media, articles & AI notes",
        .librarySearchPlaceholder: "Search titles, authors, text, or summaries…",
        .libraryAllSites: "All Sites",
        .libraryAllFolders: "All Folders",
        .libraryViewList: "List",
        .libraryViewGrid: "Grid",
        .libraryEmpty: "No matching library items",
        .libraryInspectorTitle: "Inspector",
        .libraryArticlePreview: "Archived Article",
        .libraryTranscriptSummary: "AI Summary",
        .libraryOpenOriginal: "Open Original",

        .cloudPasscodePlaceholder: "Auto",
        .cloudParseButton: "Show Files",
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
        .accountDisconnected: "Not Connected",
        .accountNeedsSetup: "Setup Needed",
        .accountEncryptedBadge: "Stored locally in macOS Keychain",
        .accountRefreshAll: "Refresh",
        .weixinZeroF12Action: "WeChat QR",
        .qrLoginAction: "QR Sign-In",
        .setupWizardAction: "Set Up",
        .qrSheetTitle: "Scan QR to Sign In",
        .qrStateWaiting: "Waiting for scan",
        .qrStateScanned: "Scanned · Confirm on phone",
        .qrStateConfirmed: "Connected",
        .qrStateExpired: "QR expired · Refresh",
        .qrCountdownSuffix: "left",
        .qrSimulateConfirm: "Refresh QR",
        .tgWizardTitle: "Telegram API Setup",
        .tgWizardSubtitle: "Only needed when built-in credentials are unavailable. Stored encrypted in Keychain.",
        .tgWizardOpenSite: "Open my.telegram.org/apps",
        .tgWizardApiIdLabel: "App api_id (digits)",
        .tgWizardApiHashLabel: "App api_hash (32-char hex)",
        .tgWizardBuiltinHint: "Tip: If built-in credentials are available, go back and use QR Sign-In directly.",
        .tgWizardSaveAction: "Validate & Save",
        .gdriveWizardTitle: "Google Drive Backup Setup",
        .gdriveWizardSubtitle: "Only accesses its dedicated LinkGet backup folder and keeps download records synced.",
        .gdriveWizardOpenConsole: "Open Google Cloud Console",
        .gdriveWizardDropClientJSON: "Drop downloaded client_secret.json here",
        .gdriveWizardSelectFile: "Or choose JSON file",
        .gdriveWizardValidBadge: "Valid Desktop OAuth JSON",
        .gdriveWizardInvalidBadge: "Invalid JSON (missing client credentials)",
        .gdriveWizardScopeNote: "Minimal permission: dedicated LinkGet folder only",

        .mcpToolsCountBadge: "20 Tools",
        .mcpCopyConfig: "Copy Configuration",
        .mcpConfigCopied: "Copied",
        .mcpDetectedBinary: "Detected Path",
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
        .doctorTitle: "Environment Doctor",
        .doctorRunCheck: "Run Check",
        .doctorHealthy: "Ready",
        .doctorNeedsAttention: "Needs Attention",
        .doctorBuildPanEngine: "Install / Repair Cloud Engine",
        .helpCenterTitle: "Help Center",
        .helpSearchPlaceholder: "Search topics or troubleshooting…",

        .onboardingTitle: "Welcome to LinkGet",
        .onboardingStep1Title: "Paste Any Link, Save to Photos or Folder",
        .onboardingStep1Desc: "Paste a video, share or channel link in Inbox. Media previews automatically. Press Return to save or list files.",
        .onboardingStep2Title: "Default Save Destination",
        .onboardingStep2Desc: "Switch anytime from the menu bar or Settings without touching existing libraries.",
        .onboardingStep3Title: "Optional Accounts & Shortcuts",
        .onboardingStep3Desc: "Save public links right away, or connect platforms anytime for 4K and cloud shares.",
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
        .paletteActionDoctor: "Run Environment Check",
        .paletteActionBuildPan: "Install / Repair Cloud Engine",
        .paletteActionToggleTheme: "Toggle Dark / Light Appearance",
        .paletteActionToggleLang: "Switch Language (ZH / EN)",
        .paletteActionOpenWelcome: "Open First-Run Welcome",

        .engineReady: "Engine Ready",
        .engineMissing: "Engine missing",
        .engineChecking: "Checking Engine…",
        .readOnlyBadge: "Read-only",
        .dirLabel: "Folder",
        .moreModes: "More",
        .useClipboardAction: "Replace",
        .manageAction: "Manage",
        .reloginAction: "Sign In Again",
        .disconnectAction: "Sign Out",
        .technicalDetails: "Technical Details",
        .advancedDevTools: "Advanced & Developer Tools",
        .captureAndNotifications: "Capture & Notifications",
        .doctorChecking: "Checking…",
        .doctorUnchecked: "Not Checked",
        .qrStateLoading: "Loading QR code…",
        .qrStateFailed: "Failed to load QR code",
        .qrExpiresSuffix: "left",
        .sortNewest: "Newest",
        .sortLargest: "Largest",
        .sortTitle: "Title",
        .proxyOptionalLabel: "Network Proxy (Optional · System Default)",
        .componentDetails: "View Component Details",
        .envReadySummary: "Environment Ready",

        .dismissLater: "Dismiss",
        .chooseAllFormatsInWorkspace: "Choose All Formats in Workspace…",
        .accountSectionContent: "Content Platforms",
        .accountSectionCloud: "Cloud Drives",
        .accountSectionBackup: "Cloud Backup",
        .accountSignInAction: "Account Sign-In",
        .accountNoSignInNeeded: "No Sign-In Needed",
        .accountNoSignInBadge: "No Sign-In",
        .mcpStdioReady: "stdio Ready",
        .dropHintOneLine: "Drop .torrent files or QR screenshots here",
        .networkProxySettings: "Network Proxy Settings",

        .libraryEmptyTitle: "Your library is empty",
        .libraryEmptySubtitle: "Paste a link in Inbox to save videos, articles, or AI notes",
        .libraryGoToInbox: "Go to Inbox",
        .inboxEmptyHint: "Copy any link and press ⌥⌘L, or paste above",
        .doneAction: "Done",
        .qrExpiredShort: "Expired",
        .qrConfirmedShort: "Authorized",
        .doctorEngineMissing: "Downloader Missing",
        .doctorEngineMissingHint: "LinkGet CLI binary not found. Install it or set a custom path under Advanced & Developer Tools below, then click Run Check.",
    ]
}
