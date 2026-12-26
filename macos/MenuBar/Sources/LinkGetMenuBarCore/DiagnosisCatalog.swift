import Foundation

public enum DiagnosisFixAction: String, Codable, Sendable, Equatable {
    case openProxySettings
    case loginWeixin
    case loginBilibiliQR
    case openTelegramWizard
    case openGDriveWizard
    case openAccounts
    case runDoctor
    case buildPanEngine
    case retryTask
    case openOriginal
    case copySuggestedCommand
}

public struct DiagnosisCard: Identifiable, Equatable, Codable, Sendable {
    public var id: String { code }
    public let code: String
    public let title: String
    public let plainReason: String
    public let steps: [String]
    public let suggestedCommand: String
    public let docsURL: String?
    public let retryable: Bool
    public let fixAction: DiagnosisFixAction

    public init(
        code: String,
        title: String,
        plainReason: String,
        steps: [String],
        suggestedCommand: String,
        docsURL: String? = nil,
        retryable: Bool = false,
        fixAction: DiagnosisFixAction = .copySuggestedCommand
    ) {
        self.code = code
        self.title = title
        self.plainReason = plainReason
        self.steps = steps
        self.suggestedCommand = suggestedCommand
        self.docsURL = docsURL
        self.retryable = retryable
        self.fixAction = fixAction
    }

    public func primaryActionLabel(lang: ResolvedLanguage) -> String {
        let zh = lang.isChinese
        switch fixAction {
        case .openProxySettings: return zh ? "打开代理设置" : "Open Proxy Settings"
        case .loginWeixin: return zh ? "微信扫码授权" : "Sign in with WeChat"
        case .loginBilibiliQR: return zh ? "扫码登录 B站" : "Sign in to Bilibili"
        case .openTelegramWizard: return zh ? "配置 Telegram" : "Set Up Telegram"
        case .openGDriveWizard: return zh ? "配置 Google Drive" : "Set Up Google Drive"
        case .openAccounts: return zh ? "去登录" : "Sign In"
        case .runDoctor: return zh ? "运行环境体检" : "Run Diagnostics"
        case .buildPanEngine: return zh ? "安装 / 修复网盘组件" : "Install Cloud Engine"
        case .retryTask: return zh ? "重试任务" : "Retry Download"
        case .openOriginal: return zh ? "打开原链接" : "Open Link"
        case .copySuggestedCommand: return zh ? "复制终端命令" : "Copy Command"
        }
    }

    /// Fits on a button next to the task that failed.
    public func shortActionLabel(lang: ResolvedLanguage) -> String {
        let zh = lang.isChinese
        switch fixAction {
        case .openProxySettings: return zh ? "设置代理" : "Set Proxy"
        case .loginWeixin: return zh ? "扫码授权" : "Sign In"
        case .loginBilibiliQR: return zh ? "扫码登录" : "Sign In"
        case .openTelegramWizard, .openGDriveWizard: return zh ? "去配置" : "Set Up"
        case .openAccounts: return zh ? "去登录" : "Sign In"
        case .runDoctor: return zh ? "运行检查" : "Run Check"
        case .buildPanEngine: return zh ? "修复组件" : "Repair"
        case .retryTask: return zh ? "重试" : "Retry"
        case .openOriginal: return zh ? "打开原链接" : "Open Link"
        case .copySuggestedCommand: return zh ? "复制命令" : "Copy Command"
        }
    }

    public func primaryActionSubtitle(lang: ResolvedLanguage) -> String? {
        let zh = lang.isChinese
        switch fixAction {
        case .loginWeixin:
            return zh ? "通过腾讯元宝授权通道" : "via Tencent Yuanbao"
        default:
            return nil
        }
    }

    public var primaryActionSymbol: String {
        switch fixAction {
        case .openProxySettings: return "network"
        case .loginWeixin, .loginBilibiliQR: return "qrcode"
        case .openTelegramWizard, .openGDriveWizard, .openAccounts: return "slider.horizontal.3"
        case .runDoctor: return "stethoscope"
        case .buildPanEngine: return "wrench.and.screwdriver"
        case .retryTask: return "arrow.clockwise"
        case .openOriginal: return "safari"
        case .copySuggestedCommand: return "doc.on.doc"
        }
    }

    public func badgeTitle(lang: ResolvedLanguage) -> String {
        let zh = lang.isChinese
        switch code {
        case "proxy_overseas_timeout", "proxy_gfw_timeout", "generic_network_error", "generic_rate_limit", "telegram_flood_wait":
            return zh ? "连接问题" : "Connection Issue"
        case "no_media_found":
            return zh ? "没有媒体" : "No Media"
        default:
            return zh ? "需要处理" : "Action Needed"
        }
    }
}

/// Bilingual Human Error Diagnosis Engine mirroring `linkget.onboarding_guide.DIAGNOSIS_CODES`.
public enum ErrorDiagnoser {
    public static let allCodes: [String] = [
        "proxy_overseas_timeout",
        "weixin_hy_token_missing",
        "weixin_hy_token_expired",
        "bilibili_vip_or_4k_login",
        "douyin_rate_limit_captcha",
        "drm_encrypted_video",
        "photos_copy_items_unchecked",
        "photos_library_unavailable",
        "telegram_flood_wait",
        "telegram_api_credentials_missing",
        "telegram_private_dm_refused",
        "baidu_drive_full",
        "baidu_copy_refused",
        "baidu_captcha_or_svip_slow",
        "pan_passcode_required",
        "ytdlp_outdated_extractor",
        "gdrive_test_user_blocked",
        "gdrive_auth_missing_or_expired",
        "missing_dependency_tool",
        "disk_space_or_permission",
        "browser_not_found_or_permission",
        "generic_login_required_or_expired",
        "site_members_only",
        "no_media_found",
        "media_unavailable_or_deleted",
        "generic_rate_limit",
        "generic_network_error",
        "unknown_error",
    ]

    private static let copyRefused = "refused to copy the shared file to your drive "

    /// The card for a failed task. When LinkGet has no explanation of its own, it quotes the one it got.
    public static func card(for task: DownloadTaskItem, lang: ResolvedLanguage) -> DiagnosisCard {
        let error = task.errorMessage ?? ""
        let card = task.diagnosisCode.map { self.card(for: $0, lang: lang) } ?? diagnose(rawError: error, url: task.url, lang: lang)
        let zh = lang.isChinese
        var said = error.replacingOccurrences(of: #"^JSON-RPC error -?\d+: "#, with: "", options: .regularExpression)
        let reason: String
        switch card.code {
        case "baidu_copy_refused":
            said = said.range(of: copyRefused).map { String(said[$0.upperBound...]) } ?? said
            reason = card.plainReason + (zh ? "百度的回复：" : " Baidu's reply: ")
        case "unknown_error":
            reason = zh ? "LinkGet 收到的原因：" : "LinkGet was told: "
        default: return card
        }
        said = said.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !said.isEmpty else { return card }
        return DiagnosisCard(code: card.code, title: card.title, plainReason: reason + (said.count > 300 ? said.prefix(300) + "…" : said),
                             steps: card.code == "unknown_error" ? [zh ? "先重试一次。还是不行，就到「设置」里运行环境体检。" : "Try again. If it still fails, run the checks in Settings."] : card.steps,
                             suggestedCommand: card.suggestedCommand, docsURL: card.docsURL, retryable: true, fixAction: .retryTask)
    }

    public static func diagnose(rawError: String, url: String = "", lang: ResolvedLanguage) -> DiagnosisCard {
        // Keep only hosts: digits or words inside a link are not evidence of a failure.
        let lower = hostsOnly("\(rawError) \(url)").lowercased()
        func hasStatus(_ code: Int) -> Bool {
            lower.range(of: "(?<![a-z0-9_-])\(code)(?![a-z0-9_-])", options: .regularExpression) != nil
        }

        // Offer a sign-in only where the app has one.
        let host = LinkDetector.detect(in: url)?.url ?? url
        let signIn = url.isEmpty || PlatformAccountStatus.key(forURL: host) != nil
            ? "generic_login_required_or_expired" : "site_members_only"

        if lower.contains("netdisk is out of space") {
            return card(for: "baidu_drive_full", lang: lang)
        }
        if lower.contains(copyRefused) {
            return card(for: "baidu_copy_refused", lang: lang)
        }
        if lower.contains("no downloadable media") || lower.contains("no photos or videos were downloaded") || lower.contains("no audio was downloaded") {
            return card(for: "no_media_found", lang: lang)
        }
        if lower.contains("linkget cannot sign in to") {
            return card(for: "site_members_only", lang: lang)
        }
        if lower.contains("may be private or removed") {
            return card(for: "media_unavailable_or_deleted", lang: lang)
        }
        if lower.contains("hy_token") || (lower.contains("weixin") && (lower.contains("token") || lower.contains("yuanbao"))) {
            let code = (lower.contains("expired") || lower.contains("invalid") || hasStatus(401))
                ? "weixin_hy_token_expired"
                : "weixin_hy_token_missing"
            return card(for: code, lang: lang)
        }
        if lower.contains("private_dm") || lower.contains("1:1") || lower.contains("private dm") {
            return card(for: "telegram_private_dm_refused", lang: lang)
        }
        if lower.contains("flood_wait") || lower.contains("flood wait") {
            return card(for: "telegram_flood_wait", lang: lang)
        }
        if (lower.contains("telegram") || lower.contains("t.me")) && (lower.contains("api_id") || lower.contains("api_hash") || lower.contains("credentials")) {
            return card(for: "telegram_api_credentials_missing", lang: lang)
        }
        if (lower.contains("bilibili") || lower.contains("b23.tv")) && (lower.contains("vip") || lower.contains("4k") || lower.contains("login") || lower.contains("sessdata")) {
            return card(for: "bilibili_vip_or_4k_login", lang: lang)
        }
        if lower.contains("douyin") && (lower.contains("captcha") || lower.contains("verify") || lower.contains("rate")) {
            return card(for: "douyin_rate_limit_captcha", lang: lang)
        }
        if lower.contains("drm") || lower.contains("widevine") || lower.contains("fairplay") || lower.contains("encrypted") {
            return card(for: "drm_encrypted_video", lang: lang)
        }
        if lower.contains("copy items") || lower.contains("photos_copy_items") {
            return card(for: "photos_copy_items_unchecked", lang: lang)
        }
        if lower.contains("photos") && (lower.contains("library") || lower.contains("permission") || lower.contains("unavailable") || lower.contains("applescript")) {
            return card(for: "photos_library_unavailable", lang: lang)
        }
        if lower.contains("baidu") && (lower.contains("captcha") || lower.contains("svip") || lower.contains("slow") || lower.contains("bduss")) {
            return card(for: "baidu_captcha_or_svip_slow", lang: lang)
        }
        if lower.contains("passcode") || lower.contains("提取码") || lower.contains("pwd required") {
            return card(for: "pan_passcode_required", lang: lang)
        }
        if lower.contains("sign in to confirm") || lower.contains("not a bot") || lower.contains("--cookies-from-browser") {
            return card(for: signIn, lang: lang)
        }
        if lower.contains("extractor error") || lower.contains("extractor failed") || lower.contains("extraction failed") || lower.contains("unable to extract") || lower.contains("yt-dlp") && lower.contains("outdated") {
            return card(for: "ytdlp_outdated_extractor", lang: lang)
        }
        if lower.contains("access_denied") || lower.contains("test user") || lower.contains("unverified app") {
            return card(for: "gdrive_test_user_blocked", lang: lang)
        }
        if lower.contains("gdrive") || lower.contains("google drive") || lower.contains("drive.file") {
            return card(for: "gdrive_auth_missing_or_expired", lang: lang)
        }
        if lower.contains("not found") && (lower.contains("ffmpeg") || lower.contains("yt-dlp") || lower.contains("gallery-dl") || lower.contains("linkget-pan") || lower.contains("binary")) {
            return card(for: "missing_dependency_tool", lang: lang)
        }
        if lower.contains("no space") || lower.contains("enospc") || lower.contains("permission denied") || lower.contains("read-only file system") {
            return card(for: "disk_space_or_permission", lang: lang)
        }
        if lower.contains("browser") && (lower.contains("not found") || lower.contains("cdp") || lower.contains("permission")) {
            return card(for: "browser_not_found_or_permission", lang: lang)
        }
        if hasStatus(401) || hasStatus(403) || lower.contains("login required") || lower.contains("authentication required") || lower.contains("authorization required") || lower.contains("sign in") || lower.contains("cookie") {
            return card(for: signIn, lang: lang)
        }
        if hasStatus(404) || lower.contains("deleted") || lower.contains("private video") || lower.contains("unavailable") {
            return card(for: "media_unavailable_or_deleted", lang: lang)
        }
        if hasStatus(429) || lower.contains("too many requests") || lower.contains("rate limit") {
            return card(for: "generic_rate_limit", lang: lang)
        }
        if (lower.contains("timed out") || lower.contains("timeout") || lower.contains("connection reset") || lower.contains("eof"))
            && (lower.contains("youtube") || lower.contains("x.com") || lower.contains("twitter") || lower.contains("instagram") || lower.contains("t.me") || lower.contains("mega.nz")) {
            return card(for: "proxy_overseas_timeout", lang: lang)
        }
        if lower.contains("network") || lower.contains("dns") || lower.contains("timed out") || lower.contains("connection") {
            return card(for: "generic_network_error", lang: lang)
        }
        return card(for: "unknown_error", lang: lang)
    }

    private static func hostsOnly(_ text: String) -> String {
        text.replacingOccurrences(of: "(?i)\\b(https?://[^/?#\\s]+)[^\\s]*", with: "$1", options: .regularExpression)
    }

    public static func card(for code: String, lang: ResolvedLanguage) -> DiagnosisCard {
        let zh = lang.isChinese
        switch code {
        case "proxy_overseas_timeout", "proxy_gfw_timeout":
            return DiagnosisCard(
                code: "proxy_overseas_timeout",
                title: zh ? "海外平台连接超时，建议配置本地代理" : "Network Timeout — Proxy Recommended",
                plainReason: zh ? "连接海外平台超时。" : "Direct connection timed out reaching overseas platforms.",
                steps: zh
                    ? ["确认代理工具（Clash / Surge / Mihomo）已运行。", "在「设置」中填入本地代理地址（如 http://127.0.0.1:7890）。", "保存后点击重试。"]
                    : ["Ensure your local proxy (Clash / Surge / Mihomo) is running.", "Enter the proxy URL in Settings (e.g. http://127.0.0.1:7890).", "Save and retry the download."],
                suggestedCommand: "linkget setup --non-interactive",
                retryable: true,
                fixAction: .openProxySettings
            )
        case "weixin_hy_token_missing":
            return DiagnosisCard(
                code: code,
                title: zh ? "视频号需要微信授权" : "WeChat Channels Sign-In Required",
                plainReason: zh ? "微信扫码一次即可解析视频号，无需额外工具，登录凭据会安全保存在本机钥匙串中。" : "Scan once with WeChat via Tencent Yuanbao to save Channels videos—no extra tools required.",
                steps: zh
                    ? ["点击「微信扫码授权」。", "使用手机微信扫码并确认进入主界面。", "关闭窗口后将自动重试该视频号任务。"]
                    : ["Click Sign in with WeChat to open the isolated login window.", "Scan the QR code with WeChat on your phone.", "Close the window once signed in to retry automatically."],
                suggestedCommand: "linkget auth weixin --browser-login",
                docsURL: "https://yuanbao.tencent.com",
                retryable: false,
                fixAction: .loginWeixin
            )
        case "weixin_hy_token_expired":
            return DiagnosisCard(
                code: code,
                title: zh ? "视频号登录态已过期，请重新扫码" : "WeChat Channels Session Expired",
                plainReason: zh ? "腾讯元宝登录凭据已失效，重新扫码即可自动刷新。" : "Your Tencent Yuanbao session expired and needs a quick QR refresh.",
                steps: zh
                    ? ["点击「登录腾讯元宝」重新扫码登录。", "完成后旧凭据会自动替换并安全保存。"]
                    : ["Click Sign in to Yuanbao to re-authenticate via QR.", "Your local Keychain session updates automatically."],
                suggestedCommand: "linkget auth weixin --browser-login",
                docsURL: "https://yuanbao.tencent.com",
                retryable: true,
                fixAction: .loginWeixin
            )
        case "bilibili_vip_or_4k_login":
            return DiagnosisCard(
                code: code,
                title: zh ? "B站高画质 / 大会员视频需要扫码登录" : "Bilibili 4K / VIP Requires QR Sign-In",
                plainReason: zh ? "未登录状态仅能获取标清画质，扫码登录后可解锁 1080P+、4K HDR 与杜比全景声。" : "Guest sessions are capped at low quality. Scan Bilibili QR to unlock 1080p+, 4K HDR, and VIP streams.",
                steps: zh
                    ? ["点击「扫码登录 B站」弹出 B站高清二维码。", "使用手机上的 B站 App 扫码并确认。", "登录成功后会自动重试这个任务。"]
                    : ["Click Sign in to Bilibili to open the native QR sheet.", "Scan and confirm inside the Bilibili mobile app.", "Retry your download for full resolution."],
                suggestedCommand: "linkget auth bilibili --qr",
                retryable: true,
                fixAction: .loginBilibiliQR
            )
        case "douyin_rate_limit_captcha":
            return DiagnosisCard(
                code: code,
                title: zh ? "抖音触发临时风控验证" : "Douyin Rate-Limit / Captcha",
                plainReason: zh ? "短时间内请求频率过高或需要登录态验证。" : "Too many requests triggered a temporary Douyin verification challenge.",
                steps: zh
                    ? ["等待 30-60 秒后重试。", "在「账号」中登录抖音会话可大幅降低触发概率。"]
                    : ["Wait 30–60 seconds before retrying.", "Sign in under Accounts to reduce verification prompts."],
                suggestedCommand: "linkget auth douyin --browser-login",
                retryable: true,
                fixAction: .openAccounts
            )
        case "drm_encrypted_video":
            return DiagnosisCard(
                code: code,
                title: zh ? "该视频受 DRM 版权加密保护，无法下载" : "DRM-Protected Stream Cannot Be Saved",
                plainReason: zh ? "目标平台使用了 Widevine / FairPlay DRM 加密，LinkGet 严格遵守版权保护不绕过 DRM。" : "This stream uses Widevine/FairPlay DRM encryption. LinkGet does not bypass DRM.",
                steps: zh
                    ? ["请在官方客户端内离线缓存或观看。", "如仅需提取文字摘要，可尝试切换到「文章 / AI阅读」模式。"]
                    : ["Use the official app for offline playback.", "Try Article or AI Read mode if you only need text notes."],
                suggestedCommand: "linkget inspect --json",
                retryable: false,
                fixAction: .openOriginal
            )
        case "photos_copy_items_unchecked":
            return DiagnosisCard(
                code: code,
                title: zh ? "Apple 照片未勾选「将项目拷贝到照片图库」" : "Apple Photos 'Copy items to library' Disabled",
                plainReason: zh ? "未开启该选项会导致照片图库仅保存引用，临时目录清理后可能失效。" : "Importing without copying leaves dangling references once staging files clean up.",
                steps: zh
                    ? ["打开 macOS 照片 App -> 设置 -> 通用。", "勾选「导入：将项目拷贝到照片图库」。", "或将 LinkGet 保存目的地改为「本地文件夹」。"]
                    : ["Open Apple Photos -> Settings -> General.", "Check 'Importing: Copy items to the Photos library'.", "Or switch LinkGet destination to Local Folder."],
                suggestedCommand: "linkget doctor --json",
                retryable: true,
                fixAction: .runDoctor
            )
        case "photos_library_unavailable":
            return DiagnosisCard(
                code: code,
                title: zh ? "无法写入 Apple 照片图库" : "Apple Photos Library Unavailable",
                plainReason: zh ? "照片 App 未授权自动化访问，或系统图库处于锁定/不可用状态。" : "Photos automation permission is missing or the system library is unavailable.",
                steps: zh
                    ? ["前往系统设置 -> 隐私与安全性 -> 自动化，允许 LinkGet 控制照片。", "先手动打开一次「照片」App 确认图库正常。", "也可临时切换为「本地文件夹」保存。"]
                    : ["Grant Photos automation permission in System Settings -> Privacy & Security.", "Open Apple Photos once to verify the system library loads.", "Or switch destination to Local Folder."],
                suggestedCommand: "linkget doctor --json",
                retryable: true,
                fixAction: .runDoctor
            )
        case "telegram_flood_wait":
            return DiagnosisCard(
                code: code,
                title: zh ? "Telegram 请求过于频繁" : "Telegram FloodWait Cooldown",
                plainReason: zh ? "Telegram 服务器要求短暂暂停请求以避免账号限流。" : "Telegram servers requested a temporary cooldown to protect your account.",
                steps: zh
                    ? ["请稍等片刻再继续扫描或下载。", "适当降低并发通道数（lanes）。"]
                    : ["Wait briefly before scanning or downloading again.", "Use fewer parallel download lanes if needed."],
                suggestedCommand: "linkget tg dialogs --json",
                retryable: true,
                fixAction: .retryTask
            )
        case "telegram_api_credentials_missing":
            return DiagnosisCard(
                code: code,
                title: zh ? "需要配置 Telegram API 凭据" : "Telegram API Credentials Missing",
                plainReason: zh ? "当前网盘组件未内置 Telegram 凭据，需要填入您自己的 api_id 与 api_hash。" : "No built-in Telegram credentials were found; configure your own api_id and api_hash.",
                steps: zh
                    ? ["点击「配置 Telegram」。", "前往 my.telegram.org/apps 创建桌面应用。", "粘贴 api_id 与 32 位 api_hash 并加密保存。"]
                    : ["Click Set Up Telegram to launch the guided setup.", "Create a Desktop app at my.telegram.org/apps.", "Paste your api_id and 32-char api_hash to store encrypted."],
                suggestedCommand: "linkget tg setup",
                docsURL: "https://my.telegram.org/apps",
                retryable: false,
                fixAction: .openTelegramWizard
            )
        case "telegram_private_dm_refused":
            return DiagnosisCard(
                code: code,
                title: zh ? "不支持一对一私聊" : "1:1 Private DM Refused (Privacy Shield)",
                plainReason: zh ? "只读取频道、群组、机器人和收藏。" : "By design, LinkGet refuses private 1:1 DMs and only reads channels, groups, bots, and Saved Messages.",
                steps: zh
                    ? ["先把要保存的内容转到自己的收藏。", "点输入框左边的加号，选「扫描 Telegram」，输入 saved。"]
                    : ["Forward the media to your own Saved Messages.", "Click + in the input box, choose Telegram, and enter saved."],
                suggestedCommand: "linkget tg scan saved --json",
                retryable: false,
                fixAction: .copySuggestedCommand
            )
        case "baidu_drive_full":
            return DiagnosisCard(
                code: code,
                title: zh ? "你的百度网盘空间不够" : "Your Baidu Netdisk Is Full",
                plainReason: zh ? "普通账号下载分享的文件时，要先把它临时存到自己的网盘，现在剩余空间放不下。下载结束后会自动删掉这份临时文件。" : "Without SVIP, a shared file is first copied to your own drive, and there is not enough room. The copy is deleted after the download.",
                steps: zh
                    ? ["在百度网盘里删掉一些文件，并清空回收站。", "然后回来点「重试」。"]
                    : ["Delete some files in Baidu Netdisk and empty its recycle bin.", "Then click Retry here."],
                suggestedCommand: "linkget pan get URL",
                retryable: true,
                fixAction: .retryTask
            )
        case "baidu_copy_refused":
            return DiagnosisCard(
                code: code,
                title: zh ? "百度网盘不让转存这个文件" : "Baidu Netdisk Refused to Copy This File",
                plainReason: zh ? "普通账号下载分享的文件时，要先把它临时存到自己的网盘，百度拒绝了这一步。" : "Without SVIP, a shared file is first copied to your own drive, and Baidu refused that step.",
                steps: zh
                    ? ["过几分钟再点「重试」。", "还是不行，就在浏览器里打开这个分享，看看能不能手动保存到网盘。"]
                    : ["Click Retry in a few minutes.", "If it still fails, open the share in a browser and check whether you can save it to your drive there."],
                suggestedCommand: "linkget pan get URL",
                retryable: true,
                fixAction: .retryTask
            )
        case "baidu_captcha_or_svip_slow":
            return DiagnosisCard(
                code: code,
                title: zh ? "百度网盘需要重新扫码或触发限速验证" : "Baidu Pan Verification / Speed Limit",
                plainReason: zh ? "百度网盘登录态过期或触发了安全验证，免费账号大文件也可能受到平台限速。" : "Your Baidu Pan session expired or triggered verification; non-SVIP transfers may be throttled.",
                steps: zh
                    ? ["点击「一键修复」在账号页重新扫码登录百度网盘。", "如链接含提取码，请确认提取码填写正确。"]
                    : ["Click 1-Click Fix to re-authenticate Baidu Pan via QR.", "Verify the share passcode if required."],
                suggestedCommand: "linkget pan login baidu",
                retryable: true,
                fixAction: .openAccounts
            )
        case "pan_passcode_required":
            return DiagnosisCard(
                code: code,
                title: zh ? "该网盘分享需要 4 位提取码" : "Share Passcode Required",
                plainReason: zh ? "目标网盘链接已加密，未检测到有效的提取码。" : "This cloud share is protected by an extraction passcode.",
                steps: zh
                    ? ["复制包含「提取码: xxxx」的完整分享文案，LinkGet 会自动提取。", "也可在链接下方填入提取码，再点「查看文件」。"]
                    : ["Paste the full share message with passcode for automatic extraction.", "Or enter the passcode below the link and click Show Files."],
                suggestedCommand: "linkget pan ls --passcode CODE",
                retryable: true,
                fixAction: .copySuggestedCommand
            )
        case "ytdlp_outdated_extractor":
            return DiagnosisCard(
                code: code,
                title: zh ? "站点接口已更新，建议升级 yt-dlp 引擎" : "Extractor Outdated — Update yt-dlp",
                plainReason: zh ? "目标视频网站调整了页面结构，当前 yt-dlp 版本暂未适配。" : "The target platform changed its API; your local yt-dlp needs an update.",
                steps: zh
                    ? ["运行环境体检检查当前 yt-dlp 版本。", "执行 `linkget upgrade --engines` 或 `brew upgrade yt-dlp` 后重试。"]
                    : ["Run Environment Doctor to inspect your yt-dlp version.", "Run `linkget upgrade --engines` or `brew upgrade yt-dlp`, then retry."],
                suggestedCommand: "linkget upgrade --engines",
                retryable: true,
                fixAction: .runDoctor
            )
        case "gdrive_test_user_blocked":
            return DiagnosisCard(
                code: code,
                title: zh ? "Google OAuth 应用尚未将你加入测试用户" : "Google OAuth Test User Not Added",
                plainReason: zh ? "处于 Testing 状态的 Google OAuth 应用必须将你的 Gmail 账号添加到 Test Users 列表。" : "Google OAuth apps in Testing mode block sign-in until your Gmail is listed under Test Users.",
                steps: zh
                    ? ["打开 Google Cloud Console -> OAuth 同意屏幕 -> Test users。", "添加你当前登录的 Google 邮箱并保存。", "重新运行 Google Drive 备份向导授权。"]
                    : ["Open Google Cloud Console -> OAuth consent screen -> Test users.", "Add your Gmail address and save.", "Retry authorization in the Google Drive Wizard."],
                suggestedCommand: "linkget guide gdrive",
                docsURL: "https://console.cloud.google.com/",
                retryable: true,
                fixAction: .openGDriveWizard
            )
        case "gdrive_auth_missing_or_expired":
            return DiagnosisCard(
                code: code,
                title: zh ? "Google Drive 尚未完成 OAuth 授权" : "Google Drive Authorization Missing or Expired",
                plainReason: zh ? "未配置 Google 备份凭据或访问授权已过期。" : "Missing Google backup configuration or expired authorization.",
                steps: zh
                    ? ["点击「配置 Google Drive」打开备份向导。", "拖入下载的桌面端 client_secret.json 并完成授权。"]
                    : ["Click Set Up Google Drive to open the backup wizard.", "Drop your Desktop OAuth client_secret.json and authorize."],
                suggestedCommand: "linkget cloud status --json",
                docsURL: "https://console.cloud.google.com/",
                retryable: false,
                fixAction: .openGDriveWizard
            )
        case "missing_dependency_tool":
            return DiagnosisCard(
                code: code,
                title: zh ? "缺少必需的底层工具或网盘组件" : "Missing Dependency or Cloud Engine",
                plainReason: zh ? "未检测到 ffmpeg、yt-dlp 或网盘下载组件。" : "A required runtime tool (ffmpeg, yt-dlp, or cloud engine) was not found.",
                steps: zh
                    ? ["点击「安装 / 修复网盘组件」自动修复并体检。", "确认 Homebrew 目录 `/opt/homebrew/bin` 可访问。"]
                    : ["Click Install Cloud Engine to repair and run Diagnostics.", "Ensure `/opt/homebrew/bin` is installed and accessible."],
                suggestedCommand: "linkget doctor --json",
                retryable: true,
                fixAction: .buildPanEngine
            )
        case "disk_space_or_permission":
            return DiagnosisCard(
                code: code,
                title: zh ? "磁盘空间不足或目录无写入权限" : "Insufficient Disk Space or Permission Denied",
                plainReason: zh ? "目标保存目录无法创建文件，可能是空间已满或 macOS 文件夹权限受限。" : "Cannot write to the destination folder due to low disk space or permissions.",
                steps: zh
                    ? ["检查目标磁盘剩余可用空间。", "尝试更换为「下载」等具备完整读写权限的本地目录。"]
                    : ["Check free disk space on the target volume.", "Select a writable folder such as ~/Downloads."],
                suggestedCommand: "linkget doctor --json",
                retryable: true,
                fixAction: .runDoctor
            )
        case "browser_not_found_or_permission":
            return DiagnosisCard(
                code: code,
                title: zh ? "未找到可用浏览器或缺少辅助权限" : "Browser Not Found or CDP Blocked",
                plainReason: zh ? "动态页面抓取或扫码登录需要本机安装 Chrome / Edge / Brave。" : "Headless sniffing or isolated login requires Chrome, Edge, or Brave.",
                steps: zh
                    ? ["确认已安装 Google Chrome。", "若出现权限提示，请在系统设置中放行并重试。"]
                    : ["Ensure Google Chrome is installed in /Applications.", "Allow any macOS privacy prompt and retry."],
                suggestedCommand: "linkget doctor --json",
                retryable: true,
                fixAction: .runDoctor
            )
        case "generic_login_required_or_expired":
            return DiagnosisCard(
                code: code,
                title: zh ? "目标平台需要登录或会话已失效" : "Platform Login Required or Expired",
                plainReason: zh ? "该内容仅限已登录账号查看，或您保存的 Cookie 已被平台登出。" : "This content requires an authenticated session or your cookie expired.",
                steps: zh
                    ? ["点「去登录」连接这个网站。", "登录成功后会自动重试这个任务。"]
                    : ["Click Sign In to connect this site.", "The task retries by itself after you sign in."],
                suggestedCommand: "linkget auth",
                retryable: true,
                fixAction: .openAccounts
            )
        case "site_members_only":
            return DiagnosisCard(
                code: code,
                title: zh ? "这个网站不让游客看" : "This Site Refused a Guest",
                plainReason: zh ? "可能要先登录这个网站，也可能限制了地区。LinkGet 暂时还不能登录它。" : "The link may need an account or be closed to your region. LinkGet cannot sign in to this site yet.",
                steps: zh ? ["可以在浏览器里打开看看。"] : ["Open it in your browser."],
                suggestedCommand: "linkget sites",
                retryable: false,
                fixAction: .openOriginal
            )
        case "no_media_found":
            return DiagnosisCard(
                code: code,
                title: zh ? "没有找到可保存的图片、视频或音频" : "No Photos, Video or Audio Found",
                plainReason: zh ? "链接里没有可下载的媒体，通常是因为帖子只有文字。" : "This link has no media to download. The post is probably text only.",
                steps: zh
                    ? ["打开原帖，确认里面有图片、视频或音频。", "如果媒体在它引用或回复的另一条帖子里，请复制那条帖子的链接。"]
                    : ["Open the post and check that it has photos, video or audio.", "If the media is in another post it quotes or replies to, copy that post's link."],
                suggestedCommand: "linkget inspect --json",
                retryable: false,
                fixAction: .openOriginal
            )
        case "media_unavailable_or_deleted":
            return DiagnosisCard(
                code: code,
                title: zh ? "内容已被删除、设为私密或不可访问" : "Media Unavailable, Private, or Deleted",
                plainReason: zh ? "源链接返回 404 或提示作品已下架，请先在浏览器确认链接有效。" : "The source returned 404 or marked the post private/deleted.",
                steps: zh
                    ? ["在浏览器中打开原链接确认内容仍可播放。", "如为私密分享，请先登录对应账号再试。"]
                    : ["Verify the URL still opens in your browser.", "Sign in first if the media is restricted to followers."],
                suggestedCommand: "linkget inspect --json",
                retryable: false,
                fixAction: .openOriginal
            )
        case "generic_rate_limit":
            return DiagnosisCard(
                code: code,
                title: zh ? "请求过于频繁，已被平台临时限流" : "Rate Limited by Platform (HTTP 429)",
                plainReason: zh ? "短时间请求次数超出站点阈值，稍等片刻即可恢复。" : "Request volume exceeded platform limits; wait briefly before retrying.",
                steps: zh
                    ? ["等待 1-2 分钟后点击重试。", "批量下载时可适当降低并发数。"]
                    : ["Wait 1–2 minutes and retry.", "Reduce concurrent batch jobs if downloading playlists."],
                suggestedCommand: "linkget doctor --json",
                retryable: true,
                fixAction: .retryTask
            )
        case "generic_network_error":
            return DiagnosisCard(
                code: code,
                title: zh ? "网络连接中断或 DNS 解析失败" : "Network Connection Interrupted",
                plainReason: zh ? "下载过程中连接重置或无法解析目标主机。" : "The connection was reset or DNS failed while downloading.",
                steps: zh
                    ? ["检查本机 Wi-Fi 与代理节点是否在线。", "点击「重试」，LinkGet 支持断点续传无需从头开始。"]
                    : ["Verify Wi-Fi and proxy connectivity.", "Click Retry—LinkGet resumes partial downloads automatically."],
                suggestedCommand: "linkget doctor --json",
                retryable: true,
                fixAction: .retryTask
            )
        default:
            return DiagnosisCard(
                code: "unknown_error",
                title: zh ? "保存任务未能完成" : "Download Did Not Complete",
                plainReason: zh ? "发生未归类错误，建议先运行环境体检或复制命令在终端查看详细日志。" : "An unexpected error occurred. Run Doctor or inspect the CLI output.",
                steps: zh
                    ? ["点击「一键修复」运行环境体检。", "检查网络连接与目标链接是否有效后重试。"]
                    : ["Click 1-Click Fix to run Environment Doctor.", "Verify network connectivity and retry."],
                suggestedCommand: "linkget doctor --json",
                retryable: true,
                fixAction: .runDoctor
            )
        }
    }

    public static func shortFailureReason(for code: String?, lang: ResolvedLanguage) -> String? {
        guard let code, !code.isEmpty else { return nil }
        let zh = lang.isChinese
        switch code {
        case "weixin_hy_token_missing": return zh ? "需要微信授权" : "WeChat sign-in needed"
        case "weixin_hy_token_expired": return zh ? "微信授权已过期" : "WeChat session expired"
        case "bilibili_vip_or_4k_login": return zh ? "需要 B站扫码登录" : "Bilibili sign-in needed"
        case "proxy_overseas_timeout", "proxy_gfw_timeout": return zh ? "连接超时 · 建议代理" : "Timed out · Check proxy"
        case "baidu_drive_full": return zh ? "你的百度网盘空间不够" : "Your Baidu Netdisk is full"
        case "baidu_copy_refused": return zh ? "百度网盘不让转存" : "Baidu refused to copy it"
        case "pan_passcode_required": return zh ? "缺少提取码" : "Passcode required"
        case "missing_dependency_tool": return zh ? "缺少下载组件" : "Missing tool"
        case "generic_login_required_or_expired": return zh ? "需要登录" : "Sign-in required"
        case "site_members_only": return zh ? "不让游客看" : "Closed to guests"
        case "generic_network_error": return zh ? "网络连接中断" : "Network error"
        case "generic_rate_limit", "telegram_flood_wait": return zh ? "触发频率限制" : "Rate limited"
        case "drm_encrypted_video": return zh ? "受 DRM 加密保护" : "DRM protected"
        case "no_media_found": return zh ? "没有可保存的媒体" : "No media found"
        case "media_unavailable_or_deleted": return zh ? "内容不可访问" : "Unavailable"
        default: return nil
        }
    }
}
