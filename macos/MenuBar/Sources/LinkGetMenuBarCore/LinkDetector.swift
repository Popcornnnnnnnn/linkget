import Foundation

public enum DetectedLinkKind: String, Codable, Sendable, Equatable {
    case socialMedia
    case weixinChannels
    case magnet
    case thunder
    case panShare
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
}

public enum LinkDetector {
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
        ("t.me", "Telegram"),
    ]

    private static let trailingPunctuation = CharacterSet(charactersIn: ".,;:!?)]}>\"'，。；：！？）】》」』")

    /// Detect the first actionable media/share/magnet/pan/channels link from raw clipboard or pasted text.
    public static func detect(in rawText: String) -> DetectedLink? {
        let trimmed = rawText.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return nil }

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

            // WeChat Channels
            if (host == "weixin.qq.com" || host == "www.weixin.qq.com") && components.path.hasPrefix("/sph/") {
                return DetectedLink(url: cleanURL, kind: .weixinChannels, site: "WeChat Channels")
            }
            if host == "channels.weixin.qq.com" {
                return DetectedLink(url: cleanURL, kind: .weixinChannels, site: "WeChat Channels")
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

    /// Redact credentials, cookies, and sensitive query parameters before showing logs/errors in UI.
    public static func redactSensitive(_ text: String) -> String {
        var out = text
        let patterns: [(String, String)] = [
            (#"((?:[?&]|\b)(?:SESSDATA|bili_jct|DedeUserID__ckMd5|access_token|refresh_token|hy_token|token|auth|sig|signature|key|api_key|pwd|password|cookie)=)[^;&#\s"']+"#, "$1<redacted>"),
            (#"(https?://)([^:@/\s]+):([^@/\s]+)@"#, "$1<redacted>:<redacted>@"),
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
