import Foundation

public enum DetectedLinkKind: String, Codable, Sendable, Equatable {
    case socialMedia
    case weixinChannels
    case magnet
    case thunder
    case panShare
    case telegram
    case torrentFile
    case genericWeb
}

public struct DetectedLink: Equatable, Codable, Sendable {
    public let url: String
    public let kind: DetectedLinkKind
    public let site: String
    public let passcode: String?
    public let isSupportedByDefault: Bool

    public init(
        url: String,
        kind: DetectedLinkKind,
        site: String,
        passcode: String? = nil,
        isSupportedByDefault: Bool = true
    ) {
        self.url = url
        self.kind = kind
        self.site = site
        self.passcode = passcode
        self.isSupportedByDefault = isSupportedByDefault
    }

    public var symbolName: String {
        switch kind {
        case .socialMedia: return "play.circle"
        case .weixinChannels: return "play.rectangle.on.rectangle"
        case .magnet, .torrentFile: return "bolt.ring.closed"
        case .thunder: return "bolt.fill"
        case .panShare: return "cloud"
        case .telegram: return "paperplane"
        case .genericWeb: return "globe"
        }
    }

    public func localizedSiteName(lang: ResolvedLanguage) -> String {
        LinkDetector.localizedSiteName(site, lang: lang)
    }

    public func localizedKindLabel(lang: ResolvedLanguage) -> String {
        let zh = lang.isChinese
        switch kind {
        case .socialMedia: return zh ? "音视频平台" : "Media"
        case .weixinChannels: return zh ? "视频号" : "WeChat Channels"
        case .magnet: return zh ? "磁力链接" : "Magnet"
        case .thunder: return zh ? "迅雷链接" : "Thunder"
        case .panShare: return zh ? "网盘分享" : "Cloud Share"
        case .telegram: return zh ? "Telegram 频道" : "Telegram"
        case .torrentFile: return zh ? "BT 种子" : "Torrent"
        case .genericWeb: return zh ? "网页链接" : "Web Page"
        }
    }
}

public enum LinkDetector {
    /// Structured compact display token for unfocused URL bars (e.g. `bilibili.com › BV1xx411c7mD · P2`).
    public static func compactDisplayToken(for rawURL: String) -> String {
        let trimmed = rawURL.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return "" }
        guard let components = URLComponents(string: trimmed),
              let rawHost = components.host, !rawHost.isEmpty else {
            return trimmed
        }
        let host = rawHost.lowercased().hasPrefix("www.") ? String(rawHost.dropFirst(4)) : rawHost
        let pathParts = components.path.split(separator: "/").map(String.init)
        var token = host
        if let lastUseful = pathParts.last(where: { !$0.isEmpty }) {
            let candidate: String
            if lastUseful == "watch", let v = components.queryItems?.first(where: { $0.name == "v" })?.value {
                candidate = v
            } else {
                candidate = lastUseful
            }
            token += " › \(candidate)"
        }
        if let p = components.queryItems?.first(where: { $0.name.lowercased() == "p" })?.value, !p.isEmpty {
            token += " · P\(p)"
        } else if let list = components.queryItems?.first(where: { $0.name.lowercased() == "list" })?.value, !list.isEmpty {
            token += " · Playlist"
        }
        return token
    }

    public static func localizedSiteName(_ site: String, lang: ResolvedLanguage) -> String {
        let zh = lang.isChinese
        switch site.trimmingCharacters(in: .whitespacesAndNewlines).lowercased() {
        case "baidu pan", "baidu": return zh ? "百度网盘" : "Baidu Pan"
        case "quark pan", "quark": return zh ? "夸克网盘" : "Quark Pan"
        case "123pan", "pan123": return zh ? "123云盘" : "123Pan"
        case "bilibili", "bilibili video", "bilibili post", "b站", "哔哩哔哩": return zh ? "B站" : "Bilibili"
        case "douyin": return zh ? "抖音" : "Douyin"
        case "xiaohongshu": return zh ? "小红书" : "Xiaohongshu"
        case "wechat channels", "weixin", "weixin_channels", "视频号", "微信视频号": return zh ? "视频号" : "WeChat Channels"
        case "wechat", "wechat official accounts": return zh ? "微信公众号" : "WeChat"
        case "zhihu": return zh ? "知乎" : "Zhihu"
        case "toutiao": return zh ? "今日头条" : "Toutiao"
        case "kuaishou": return zh ? "快手" : "Kuaishou"
        case "weibo", "weibo video": return zh ? "微博" : "Weibo"
        case "magnet": return zh ? "磁力链接" : "Magnet"
        case "thunder": return zh ? "迅雷链接" : "Thunder"
        case "bittorrent": return zh ? "BT 种子" : "BitTorrent"
        case "x article": return zh ? "X 长文" : "X Article"
        case "google drive", "gdrive": return "Google Drive"
        case "telegram": return "Telegram"
        case "youtube": return "YouTube"
        case "youtube music": return "YouTube Music"
        case "bilibili audio": return zh ? "B站音频" : "Bilibili Audio"
        case "twitter", "x/twitter", "x / twitter", "x": return "X"
        case "vimeo": return "Vimeo"
        case "pornhub": return "Pornhub"
        case "soundcloud": return "SoundCloud"
        case "bandcamp": return "Bandcamp"
        case "reddit": return "Reddit"
        case "dailymotion": return "Dailymotion"
        case "lofter": return "LOFTER"
        case "instagram": return "Instagram"
        case "web": return zh ? "网页" : "Web"
        case "tiktok": return "TikTok"
        case "pinterest": return "Pinterest"
        case "twitch": return "Twitch"
        case "pixiv": return "Pixiv"
        case "mega": return "Mega"
        case "pikpak": return "PikPak"
        default: return site
        }
    }

    /// Plain words search the library. Anything that could be an address, or a Telegram name, is a link.
    public static func isSearch(_ text: String, telegramMode: Bool = false) -> Bool {
        let token = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !token.isEmpty, !telegramMode, detect(in: token) == nil, inboxPicker(for: token) == nil else { return false }
        return !token.contains("://")
            && token.range(of: #"^([a-z0-9-]+\.)+[a-z]{2,}/\S*$"#, options: [.regularExpression, .caseInsensitive]) == nil
    }

    public static func inboxPicker(for text: String, telegramMode: Bool = false) -> InboxPicker? {
        switch detect(in: text)?.kind {
        case .panShare: return .pan
        case .magnet, .torrentFile, .thunder: return .torrent
        case .telegram: return .telegram
        case nil:
            let token = text.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
            return telegramMode || token.hasPrefix("@") || token.hasPrefix("t.me/") ? .telegram : nil
        default: return nil
        }
    }

    public static func telegramTarget(_ text: String) -> String {
        let token = text.trimmingCharacters(in: .whitespacesAndNewlines)
        if ["me", "saved", "saved_messages"].contains(token.lowercased()) { return token }
        if token.range(of: #"^@?[A-Za-z][A-Za-z0-9_]*$"#, options: .regularExpression) != nil {
            return "t.me/" + (token.hasPrefix("@") ? String(token.dropFirst()) : token)
        }
        return token
    }

    private static let socialHosts: [(suffix: String, label: String)] = [
        ("bilibili.com", "Bilibili"),
        ("b23.tv", "Bilibili"),
        ("douyin.com", "Douyin"),
        ("iesdouyin.com", "Douyin"),
        ("xiaohongshu.com", "Xiaohongshu"),
        ("xhslink.com", "Xiaohongshu"),
        ("youtube.com", "YouTube"),
        ("youtu.be", "YouTube"),
        ("x.com", "X"),
        ("twitter.com", "X"),
        ("tiktok.com", "TikTok"),
        ("instagram.com", "Instagram"),
        ("weibo.com", "Weibo"),
        ("weibo.cn", "Weibo"),
        ("pinterest.com", "Pinterest"),
        ("pin.it", "Pinterest"),
        ("twitch.tv", "Twitch"),
        ("mp.weixin.qq.com", "WeChat"),
        ("zhihu.com", "Zhihu"),
        ("toutiao.com", "Toutiao"),
        ("kuaishou.com", "Kuaishou"),
        ("pixiv.net", "Pixiv"),
        ("vimeo.com", "Vimeo"),
        ("soundcloud.com", "SoundCloud"),
        ("bandcamp.com", "Bandcamp"),
        ("lofter.com", "LOFTER"),
        ("reddit.com", "Reddit"),
        ("redd.it", "Reddit"),
        ("dailymotion.com", "Dailymotion"),
        ("dai.ly", "Dailymotion"),
        ("pornhub.com", "Pornhub"),
    ]

    private static let panHosts: [(suffix: String, label: String)] = [
        ("pan.baidu.com", "Baidu Pan"),
        ("pan.quark.cn", "Quark Pan"),
        ("123pan.com", "123Pan"),
        ("123684.com", "123Pan"),
        ("123865.com", "123Pan"),
        ("mega.nz", "Mega"),
        ("mypikpak.com", "PikPak"),
        ("drive.google.com", "Google Drive"),
    ]

    private static let trailingPunctuation = CharacterSet(charactersIn: ".,;:!?)]}>\"'，、。；：！？）】》」』")

    /// Detect the first actionable media/share/magnet/pan/channels/telegram link from raw clipboard or pasted text.
    public static func detect(in rawText: String) -> DetectedLink? {
        let trimmed = rawText.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return nil }

        if trimmed.hasPrefix("file://"), let file = URL(string: trimmed), file.isFileURL,
           file.host?.isEmpty != false, file.pathExtension.lowercased() == "torrent" {
            return DetectedLink(url: file.path, kind: .torrentFile, site: "BitTorrent")
        }

        // Local paths are validated again by the CLI before opening.
        if trimmed.lowercased().hasSuffix(".torrent") && !trimmed.hasPrefix("-") && !trimmed.contains("://") {
            return DetectedLink(url: trimmed, kind: .torrentFile, site: "BitTorrent", passcode: nil, isSupportedByDefault: true)
        }

        // 1. Magnet URI
        if let magnet = firstMatch(
            pattern: #"magnet:\?xt=urn:(?:btih|btmh):[A-Za-z0-9]{16,}[^\s"'<>]*"#,
            in: trimmed
        ) {
            let clean = stripTrailing(magnet)
            return DetectedLink(url: clean, kind: .magnet, site: "Magnet", passcode: nil, isSupportedByDefault: true)
        }

        // 2. Thunder URI
        if let thunder = firstMatch(
            pattern: #"thunder://[A-Za-z0-9+/=]+"#,
            in: trimmed
        ) {
            return DetectedLink(url: thunder, kind: .thunder, site: "Thunder", passcode: nil, isSupportedByDefault: true)
        }

        // 3. HTTP(S) URL (including inside Chinese/English share copy)
        if let rawURL = firstMatch(
            pattern: #"https?://[^\s"'<>`]+"#,
            in: trimmed
        ) {
            let cleanURL = stripTrailing(rawURL)
            guard let components = URLComponents(string: cleanURL),
                  let scheme = components.scheme?.lowercased(),
                  scheme == "http" || scheme == "https",
                  let host = components.host?.lowercased(),
                  !host.isEmpty else {
                return nil
            }

            if components.path.lowercased().hasSuffix(".torrent") {
                return DetectedLink(url: cleanURL, kind: .torrentFile, site: "BitTorrent")
            }

            // WeChat Channels
            if (host == "weixin.qq.com" || host == "www.weixin.qq.com") && components.path.hasPrefix("/sph/") {
                return DetectedLink(url: cleanURL, kind: .weixinChannels, site: "WeChat Channels")
            }
            if host == "channels.weixin.qq.com" {
                return DetectedLink(url: cleanURL, kind: .weixinChannels, site: "WeChat Channels")
            }

            // Telegram
            if hostMatches(host, suffix: "t.me") || hostMatches(host, suffix: "telegram.me") {
                return DetectedLink(url: cleanURL, kind: .telegram, site: "Telegram")
            }

            // Cloud / Pan share links (+ optional passcode)
            for entry in panHosts where hostMatches(host, suffix: entry.suffix) {
                let code = extractPasscode(from: trimmed, urlComponents: components)
                return DetectedLink(url: cleanURL, kind: .panShare, site: entry.label, passcode: code)
            }

            // Known social/video platforms
            for entry in socialHosts where hostMatches(host, suffix: entry.suffix) {
                return DetectedLink(url: cleanURL, kind: .socialMedia, site: entry.label)
            }

            // Generic web URL (usable for Sniff / Read / Article)
            return DetectedLink(url: cleanURL, kind: .genericWeb, site: host, isSupportedByDefault: false)
        }

        return nil
    }

    /// Every different link in the text, in order. Each one gets the passcode written after it.
    public static func detectAll(in rawText: String) -> [DetectedLink] {
        // A comma or a letter right before the next "https://" ends a link. "/" and "=" do not:
        // archive and redirect links contain another address.
        let http = #"https?://(?:(?![,，、;；|]+(?:https?|magnet|thunder):|(?<=[A-Za-z0-9])https?://)[^\s"'<>`])+"#
        guard let regex = try? NSRegularExpression(pattern: #"magnet:\?[^\s"'<>]+|thunder://[A-Za-z0-9+/=]+|"# + http, options: .caseInsensitive) else { return [] }
        let starts = regex.matches(in: rawText, range: NSRange(rawText.startIndex..., in: rawText)).compactMap { Range($0.range, in: rawText)?.lowerBound }
        guard starts.count > 1 else { return detect(in: rawText).map { [$0] } ?? [] }
        var seen: Set<String> = []
        return zip(starts, starts.dropFirst() + [rawText.endIndex])
            .compactMap { detect(in: String(rawText[$0..<$1])) }
            .filter { seen.insert($0.url).inserted }
    }

    /// Links as one line of input text.
    public static func inputText(for links: [DetectedLink]) -> String {
        links.map { link in
            guard let code = link.passcode, !link.url.contains(code) else { return link.url }
            return "\(link.url) 提取码: \(code)"
        }.joined(separator: " ")
    }

    public static func extractPasscode(from text: String, urlComponents: URLComponents? = nil) -> String? {
        if let queryItems = urlComponents?.queryItems {
            for item in queryItems {
                let key = item.name.lowercased()
                if (key == "pwd" || key == "code" || key == "passcode"),
                   let value = item.value,
                   value.range(of: #"^[A-Za-z0-9]{4,8}$"#, options: .regularExpression) != nil {
                    return value
                }
            }
        }
        let pattern = #"(?:提取码|密码|访问码|pwd|code)\s*[:：=]?\s*([A-Za-z0-9]{4,8})"#
        guard let regex = try? NSRegularExpression(pattern: pattern, options: [.caseInsensitive]) else {
            return nil
        }
        let nsRange = NSRange(text.startIndex..<text.endIndex, in: text)
        guard let match = regex.firstMatch(in: text, options: [], range: nsRange),
              match.numberOfRanges >= 2,
              let range = Range(match.range(at: 1), in: text) else {
            return nil
        }
        return String(text[range])
    }

    /// Redact credentials, cookies, tokens, and sensitive query parameters before showing logs/errors in UI.
    public static func redactSensitive(_ text: String) -> String {
        var out = text
        let patterns: [(String, String)] = [
            (#"((?:[?&]|\b)(?:SESSDATA|bili_jct|DedeUserID__ckMd5|BDUSS|(?:bd)?STOKEN|BDCLND|randsk|sekey|api_hash|client_secret|access_token|refresh_token|hy_token|token|auth|sig|signature|key|api_key|pwd|password|cookie)=)[^;&#\s"']+"#, "$1<redacted>"),
            (#"("(?:hy_token|api_hash|access_token|refresh_token|client_secret|SESSDATA|BDUSS|(?:bd)?STOKEN|BDCLND|randsk|sekey|password|cookie|authorization)"\s*:\s*")[^"]*""#, "$1<redacted>\""),
            (#"(https?://)([^:@/\s]+):([^@/\s]+)@"#, "$1<redacted>:<redacted>@"),
            (#"\b(Bearer|Basic)\s+[A-Za-z0-9._~+/=-]{4,}"#, "$1 <redacted>"),
        ]
        for (pattern, replacement) in patterns {
            if let regex = try? NSRegularExpression(pattern: pattern, options: [.caseInsensitive]) {
                let range = NSRange(out.startIndex..<out.endIndex, in: out)
                out = regex.stringByReplacingMatches(in: out, options: [], range: range, withTemplate: replacement)
            }
        }
        return out
    }

    private static func hostMatches(_ host: String, suffix: String) -> Bool {
        host == suffix || host.hasSuffix("." + suffix)
    }

    private static func stripTrailing(_ raw: String) -> String {
        var result = raw
        while let last = result.unicodeScalars.last, trailingPunctuation.contains(last) {
            result.unicodeScalars.removeLast()
        }
        return result
    }

    private static func firstMatch(pattern: String, in text: String) -> String? {
        guard let regex = try? NSRegularExpression(pattern: pattern, options: [.caseInsensitive]) else {
            return nil
        }
        let range = NSRange(text.startIndex..<text.endIndex, in: text)
        guard let match = regex.firstMatch(in: text, options: [], range: range),
              let swiftRange = Range(match.range, in: text) else {
            return nil
        }
        return String(text[swiftRange])
    }
}
