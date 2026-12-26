import Foundation

public enum CommandBuilderError: Error, Equatable, LocalizedError {
    case emptyInput(String)
    case unsafeArgument(String)
    case missingFolderPath
    case invalidCredentials(String)
    case emptySelection(String)

    public var errorDescription: String? {
        switch self {
        case .emptyInput(let field):
            return "\(field) cannot be empty."
        case .unsafeArgument(let detail):
            return "Rejected unsafe CLI argument: \(detail)"
        case .missingFolderPath:
            return "Destination folder path is required when saving to Folder."
        case .invalidCredentials(let detail):
            return detail
        case .emptySelection(let detail):
            return detail
        }
    }
}

public enum CommandBuilder {
    private static func validateNoControlChars(_ value: String, field: String) throws -> String {
        let trimmed = value.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else {
            throw CommandBuilderError.emptyInput(field)
        }
        for scalar in trimmed.unicodeScalars {
            if scalar.value < 0x20 || scalar.value == 0x7F {
                throw CommandBuilderError.unsafeArgument("\(field) contains control characters")
            }
        }
        return trimmed
    }

    private static func validateFlagValue(_ value: String, field: String) throws -> String {
        let clean = try validateNoControlChars(value, field: field)
        if clean.hasPrefix("-") {
            throw CommandBuilderError.unsafeArgument("\(field) must not start with '-'")
        }
        return clean
    }

    private static func validateTargetURL(_ rawURL: String) throws -> String {
        let clean = try validateNoControlChars(rawURL, field: "URL")
        if clean.hasPrefix("-") {
            throw CommandBuilderError.unsafeArgument("URL must not start with '-'")
        }
        let lower = clean.lowercased()
        guard lower.hasPrefix("http://")
            || lower.hasPrefix("https://")
            || lower.hasPrefix("magnet:?")
            || lower.hasPrefix("thunder://") else {
            throw CommandBuilderError.unsafeArgument("URL must start with http://, https://, magnet:?, or thunder://")
        }
        return clean
    }

    private static func validateFilePath(_ rawPath: String, field: String) throws -> String {
        let clean = try validateFlagValue(rawPath, field: field)
        return clean
    }

    /// Build safe argv array for Quick Save across all 7 modes. Always separates positional URL with `--`.
    public static func buildQuickSaveArguments(
        url: String,
        options: QuickSaveOptions = QuickSaveOptions()
    ) throws -> [String] {
        let safeURL = try validateTargetURL(url)
        let cleanProxy = options.proxy.trimmingCharacters(in: .whitespacesAndNewlines)
        let validatedProxy: String? = cleanProxy.isEmpty ? nil : try validateFlagValue(cleanProxy, field: "proxy")

        switch options.mode {
        case .sniff:
            return ["sniff", "--json", "--", safeURL]

        case .read:
            var args = ["read", "--json"]
            if options.danmaku {
                args.append("--danmaku")
            }
            args.append(contentsOf: ["--", safeURL])
            return args

        case .auto, .photo, .video, .audio, .article:
            var args: [String] = []
            if options.mode == .audio {
                args.append("--audio")
            } else if options.mode == .article {
                args.append("--article")
            } else if options.mode == .photo {
                args.append(contentsOf: ["--as", "photo"])
            } else if options.mode == .video {
                args.append(contentsOf: ["--as", "video"])
            }

            if options.destination == .folder {
                let folder = options.folderPath.trimmingCharacters(in: .whitespacesAndNewlines)
                guard !folder.isEmpty else {
                    throw CommandBuilderError.missingFolderPath
                }
                let safeFolder = try validateFlagValue(folder, field: "folder")
                args.append(contentsOf: ["--folder", safeFolder])
                if options.subfolder != .none {
                    args.append(contentsOf: ["--subfolder", options.subfolder.rawValue])
                }
            } else if options.savesToPhotos {
                args.append("--photos")
            } else {
                args.append(contentsOf: ["--folder", try validateFlagValue(options.otherFolder, field: "folder")])
            }

            let chosenFormat = options.selectedFormatID.trimmingCharacters(in: .whitespacesAndNewlines)
            if !chosenFormat.isEmpty && options.mode != .audio && options.mode != .photo {
                let safeFormat = try validateFlagValue(chosenFormat, field: "quality")
                args.append(contentsOf: ["--quality", safeFormat])
            } else if options.quality != .best && options.mode != .audio {
                args.append(contentsOf: ["--quality", options.quality.rawValue])
            }

            if options.codec != .compat && options.mode != .audio && options.mode != .photo {
                args.append(contentsOf: ["--codec", options.codec.rawValue])
            }
            if !options.allowHDR {
                args.append("--no-hdr")
            }
            if options.saveCover {
                args.append("--save-cover")
            }
            if options.embedCover {
                args.append("--embed-cover")
            }
            if options.saveSubs {
                args.append("--save-subs")
                let langs = options.subLangs.trimmingCharacters(in: .whitespacesAndNewlines)
                if !langs.isEmpty {
                    let safeLangs = try validateFlagValue(langs, field: "subLangs")
                    args.append(contentsOf: ["--sub-langs", safeLangs])
                }
            }
            if options.embedSubs {
                args.append("--embed-subs")
            }
            if options.gif {
                args.append("--gif")
            }
            if options.danmaku {
                args.append(contentsOf: ["--danmaku", "ass"])
            }
            if options.gdriveBackup {
                args.append("--upload-gdrive")
            }
            let itemsSpec = options.selectedItems.trimmingCharacters(in: .whitespacesAndNewlines)
            if !itemsSpec.isEmpty {
                let safeItems = try validateFlagValue(itemsSpec, field: "items")
                args.append(contentsOf: ["--items", safeItems])
            }
            if let proxy = validatedProxy {
                args.append(contentsOf: ["--proxy", proxy])
            }

            args.append(contentsOf: ["--", safeURL])
            return args
        }
    }

    public static func buildInspectArguments(url: String) throws -> [String] {
        let safeURL = try validateTargetURL(url)
        return ["inspect", "--json", "--", safeURL]
    }

    public static func buildCollectionListArguments(
        url: String,
        filter: String = "",
        afterCurrent: Bool = false,
        select: String = ""
    ) throws -> [String] {
        let safeURL = try validateTargetURL(url)
        var args = ["list", "--json"]
        let cleanFilter = filter.trimmingCharacters(in: .whitespacesAndNewlines)
        if !cleanFilter.isEmpty {
            args.append(contentsOf: ["--filter", try validateFlagValue(cleanFilter, field: "filter")])
        }
        if afterCurrent {
            args.append("--after-current")
        }
        let cleanSelect = select.trimmingCharacters(in: .whitespacesAndNewlines)
        if !cleanSelect.isEmpty {
            args.append(contentsOf: ["--select", try validateFlagValue(cleanSelect, field: "select")])
        }
        args.append(contentsOf: ["--", safeURL])
        return args
    }

    public static func buildCollectionDownloadArguments(
        url: String,
        filter: String = "",
        afterCurrent: Bool = false,
        select: String = "",
        folderPath: String = ""
    ) throws -> [String] {
        let safeURL = try validateTargetURL(url)
        var args = ["list", "--json", "--download"]
        let cleanFilter = filter.trimmingCharacters(in: .whitespacesAndNewlines)
        if !cleanFilter.isEmpty {
            args.append(contentsOf: ["--filter", try validateFlagValue(cleanFilter, field: "filter")])
        }
        if afterCurrent {
            args.append("--after-current")
        }
        let cleanSelect = select.trimmingCharacters(in: .whitespacesAndNewlines)
        if !cleanSelect.isEmpty {
            args.append(contentsOf: ["--select", try validateFlagValue(cleanSelect, field: "select")])
        }
        let cleanFolder = folderPath.trimmingCharacters(in: .whitespacesAndNewlines)
        if !cleanFolder.isEmpty {
            args.append(contentsOf: ["--folder", try validateFlagValue(cleanFolder, field: "folder")])
        }
        args.append(contentsOf: ["--", safeURL])
        return args
    }

    public static func buildSniffArguments(url: String, allowDynamic: Bool = true) throws -> [String] {
        let safeURL = try validateTargetURL(url)
        var args = ["sniff", "--json"]
        if !allowDynamic {
            args.append("--no-dynamic")
        }
        args.append(contentsOf: ["--", safeURL])
        return args
    }

    public static func buildQrClipboardArguments() -> [String] {
        ["qr", "--clipboard", "--json"]
    }

    public static func buildQrImageArguments(imagePath: String) throws -> [String] {
        let safePath = try validateFilePath(imagePath, field: "imagePath")
        return ["qr", "--json", "--", safePath]
    }

    public static func buildHistoryArguments(
        query: String = "",
        site: String = "",
        folder: String = "",
        limit: Int = 50
    ) throws -> [String] {
        let clampedLimit = max(1, min(500, limit))
        let trimmedQuery = query.trimmingCharacters(in: .whitespacesAndNewlines)
        var args = trimmedQuery.isEmpty ? ["history", "--json"] : ["search", "--json"]
        args.append(contentsOf: ["--limit", String(clampedLimit)])

        let cleanSite = site.trimmingCharacters(in: .whitespacesAndNewlines)
        if !cleanSite.isEmpty {
            args.append(contentsOf: ["--site", try validateFlagValue(cleanSite, field: "site")])
        }
        let cleanFolder = folder.trimmingCharacters(in: .whitespacesAndNewlines)
        if !cleanFolder.isEmpty {
            args.append(contentsOf: ["--folder", try validateFlagValue(cleanFolder, field: "folder")])
        }
        if !trimmedQuery.isEmpty {
            let safeQuery = try validateNoControlChars(trimmedQuery, field: "query")
            args.append(contentsOf: ["--", safeQuery])
        }
        return args
    }

    // MARK: - Cloud / Pan / BT / TG

    public static func buildPanListArguments(url: String, passcode: String = "", keyword: String = "") throws -> [String] {
        let safeURL = try validateTargetURL(url)
        let cleanKeyword = keyword.trimmingCharacters(in: .whitespacesAndNewlines)
        var args = cleanKeyword.isEmpty ? ["pan", "ls", "--json"] : ["pan", "search", "--json"]
        let cleanCode = passcode.trimmingCharacters(in: .whitespacesAndNewlines)
        if !cleanCode.isEmpty {
            args.append(contentsOf: ["--passcode", try validateFlagValue(cleanCode, field: "passcode")])
        }
        args.append(contentsOf: ["--", safeURL])
        if !cleanKeyword.isEmpty {
            args.append(try validateNoControlChars(cleanKeyword, field: "keyword"))
        }
        return args
    }

    public static func buildPanDownloadArguments(
        url: String,
        passcode: String = "",
        select: String = "",
        explicitSelection: Bool = false,
        folderPath: String = ""
    ) throws -> [String] {
        let safeURL = try validateTargetURL(url)
        var args = ["pan", "get", "--json"]
        let cleanCode = passcode.trimmingCharacters(in: .whitespacesAndNewlines)
        if !cleanCode.isEmpty {
            args.append(contentsOf: ["--passcode", try validateFlagValue(cleanCode, field: "passcode")])
        }
        let cleanSelect = select.trimmingCharacters(in: .whitespacesAndNewlines)
        if explicitSelection && cleanSelect.isEmpty {
            throw CommandBuilderError.emptySelection("Explicit file selection cannot be empty.")
        }
        if !cleanSelect.isEmpty {
            args.append(contentsOf: ["--select", try validateFlagValue(cleanSelect, field: "select")])
        }
        let cleanFolder = folderPath.trimmingCharacters(in: .whitespacesAndNewlines)
        if !cleanFolder.isEmpty {
            args.append(contentsOf: ["--folder", try validateFlagValue(cleanFolder, field: "folder")])
        }
        args.append(contentsOf: ["--", safeURL])
        return args
    }

    public static func buildPanBuildArguments() -> [String] {
        ["pan", "build", "--json"]
    }

    public static func buildPanLoginQRArguments(
        provider: String,
        stream: Bool = true,
        noPoll: Bool = false
    ) throws -> [String] {
        let safeProvider = try validateFlagValue(provider, field: "provider")
        var args = ["pan", "login"]
        if noPoll {
            args.append(contentsOf: ["--no-poll", "--json"])
        } else if stream {
            args.append(contentsOf: ["--qr-stream", "--json"])
        } else {
            args.append("--json")
        }
        args.append(contentsOf: ["--", safeProvider])
        return args
    }

    public static func buildPikPakAccountLoginArguments() -> [String] {
        ["pan", "login", "pikpak", "--json"]
    }

    public static func buildTorrentInspectArguments(target: String, fetchRemote: Bool = false) throws -> [String] {
        let trimmed = try validateNoControlChars(target, field: "target")
        if trimmed.hasPrefix("-") {
            throw CommandBuilderError.unsafeArgument("target must not start with '-'")
        }
        var args = ["bt", "inspect", "--json"]
        if fetchRemote {
            args.append("--fetch-remote")
        }
        args.append(contentsOf: ["--", trimmed])
        return args
    }

    public static func buildTorrentDownloadArguments(
        target: String,
        select: String = "",
        explicitSelection: Bool = false,
        folderPath: String = ""
    ) throws -> [String] {
        let trimmed = try validateNoControlChars(target, field: "target")
        if trimmed.hasPrefix("-") {
            throw CommandBuilderError.unsafeArgument("target must not start with '-'")
        }
        var args = ["bt", "get", "--json"]
        let cleanSelect = select.trimmingCharacters(in: .whitespacesAndNewlines)
        if explicitSelection && cleanSelect.isEmpty {
            throw CommandBuilderError.emptySelection("Explicit torrent file selection cannot be empty.")
        }
        if !cleanSelect.isEmpty {
            args.append(contentsOf: ["--select", try validateFlagValue(cleanSelect, field: "select")])
        }
        let cleanFolder = folderPath.trimmingCharacters(in: .whitespacesAndNewlines)
        if !cleanFolder.isEmpty {
            args.append(contentsOf: ["--folder", try validateFlagValue(cleanFolder, field: "folder")])
        }
        args.append(contentsOf: ["--", trimmed])
        return args
    }

    public static func buildTelegramScanArguments(
        target: String,
        mediaType: TelegramMediaFilter = .all,
        keyword: String = "",
        proxy: String = ""
    ) throws -> [String] {
        let safeTarget = try validateFlagValue(target, field: "target")
        var args = ["tg", "scan", "--json", "--type", mediaType.rawValue]
        let cleanKeyword = keyword.trimmingCharacters(in: .whitespacesAndNewlines)
        if !cleanKeyword.isEmpty {
            args.append(contentsOf: ["--keyword", try validateFlagValue(cleanKeyword, field: "keyword")])
        }
        let cleanProxy = proxy.trimmingCharacters(in: .whitespacesAndNewlines)
        if !cleanProxy.isEmpty {
            args.append(contentsOf: ["--proxy", try validateFlagValue(cleanProxy, field: "proxy")])
        }
        args.append(contentsOf: ["--", safeTarget])
        return args
    }

    public static func buildTelegramDownloadArguments(
        target: String,
        select: String = "",
        folderPath: String = "",
        mediaType: TelegramMediaFilter = .all,
        proxy: String = ""
    ) throws -> [String] {
        let safeTarget = try validateFlagValue(target, field: "target")
        var args = ["tg", "get", "--json", "--type", mediaType.rawValue]
        let cleanSelect = select.trimmingCharacters(in: .whitespacesAndNewlines)
        if !cleanSelect.isEmpty {
            args.append(contentsOf: ["--select", try validateFlagValue(cleanSelect, field: "select")])
        }
        let cleanFolder = folderPath.trimmingCharacters(in: .whitespacesAndNewlines)
        if !cleanFolder.isEmpty {
            args.append(contentsOf: ["--folder", try validateFlagValue(cleanFolder, field: "folder")])
        }
        let cleanProxy = proxy.trimmingCharacters(in: .whitespacesAndNewlines)
        if !cleanProxy.isEmpty {
            args.append(contentsOf: ["--proxy", try validateFlagValue(cleanProxy, field: "proxy")])
        }
        args.append(contentsOf: ["--", safeTarget])
        return args
    }

    public static func buildTelegramSetupArguments(apiID: String, apiHash: String) throws -> [String] {
        let (cleanID, cleanHash) = try validateTelegramCredentials(apiID: apiID, apiHash: apiHash)
        return ["tg", "setup", "--api-id", cleanID, "--api-hash", cleanHash, "--json"]
    }

    public static func buildTelegramLoginQRArguments(
        stream: Bool = true,
        noPoll: Bool = false
    ) -> [String] {
        var args = ["tg", "login", "--qr"]
        if noPoll {
            args.append("--no-poll")
        } else if stream {
            args.append("--qr-stream")
        }
        args.append("--json")
        return args
    }

    // MARK: - Accounts, Doctor, Setup & Cancel

    public static func buildAuthStatusArguments(verify: Bool = false) -> [String] {
        verify ? ["auth", "status", "--verify", "--json"] : ["auth", "status", "--json"]
    }

    public static func buildAuthLogoutArguments(platform: String) throws -> [String] {
        let safePlatform = try validateFlagValue(platform, field: "platform")
        return ["auth", "logout", safePlatform, "--json"]
    }

    /// Signs in with `browser`, or in a separate window when it is nil.
    public static func buildBrowserLoginArguments(platform: String, browser: SignInBrowser? = nil) throws -> [String] {
        ["auth", try validateFlagValue(platform, field: "platform")]
            + (browser.map { ["--use-browser", "--browser", $0.rawValue] } ?? ["--browser-login"]) + ["--json"]
    }

    public static func buildBilibiliQRLoginArguments(
        stream: Bool = true,
        noPoll: Bool = false,
        pollSessionID: String? = nil
    ) throws -> [String] {
        var args = ["auth", "bilibili", "--qr"]
        if let pollID = pollSessionID?.trimmingCharacters(in: .whitespacesAndNewlines), !pollID.isEmpty {
            args.append(contentsOf: ["--poll", try validateFlagValue(pollID, field: "sessionID"), "--json"])
            return args
        }
        if noPoll {
            args.append("--no-poll")
        } else if stream {
            args.append("--qr-stream")
        }
        args.append("--json")
        return args
    }

    public static func buildGDriveSetupArguments(clientSecretPath: String) throws -> [String] {
        let safePath = try validateFilePath(clientSecretPath, field: "clientSecretPath")
        return ["cloud", "setup", "--client-secret", safePath, "--json"]
    }

    public static func buildGDriveLoginArguments() -> [String] {
        ["cloud", "login", "--json"]
    }

    public static func buildGDriveStatusArguments() -> [String] {
        ["cloud", "status", "--json"]
    }

    public static func buildDoctorArguments() -> [String] {
        ["doctor", "--json"]
    }

    public static func buildCancelArguments(taskID: String) throws -> [String] {
        let safeID = try validateFlagValue(taskID, field: "taskID")
        return ["cancel", "--", safeID]
    }

    // MARK: - Live Credential Validators

    public static func validateTelegramCredentials(apiID: String, apiHash: String) throws -> (String, String) {
        let cleanID = apiID.trimmingCharacters(in: .whitespacesAndNewlines)
        let cleanHash = apiHash.trimmingCharacters(in: .whitespacesAndNewlines)
        guard cleanID.range(of: #"^\d{1,12}$"#, options: .regularExpression) != nil else {
            throw CommandBuilderError.invalidCredentials("Telegram api_id must be 1–12 digits.")
        }
        guard cleanHash.range(of: #"^[0-9a-fA-F]{32}$"#, options: .regularExpression) != nil else {
            throw CommandBuilderError.invalidCredentials("Telegram api_hash must be a 32-character hex string.")
        }
        return (cleanID, cleanHash)
    }

    public static func validateGDriveClientJSON(_ data: Data) -> Bool {
        guard let root = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
              let installed = (root["installed"] ?? root["web"]) as? [String: Any],
              let clientID = installed["client_id"] as? String,
              !clientID.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else {
            return false
        }
        return true
    }

    // MARK: - Cloud Sync & Version Parity

    public static func buildSyncStatusArguments() -> [String] {
        ["sync", "status", "--json"]
    }

    public static func buildSyncEnableArguments(
        syncDir: String? = nil,
        syncLibrary: Bool = true,
        syncPreferences: Bool = true,
        syncAccounts: Bool = true
    ) -> [String] {
        var args = ["sync", "enable", "--json", "--non-interactive"]
        if let dir = syncDir?.trimmingCharacters(in: .whitespacesAndNewlines), !dir.isEmpty {
            args.append(contentsOf: ["--dir", dir])
        }
        if !syncLibrary {
            args.append("--no-library")
        }
        if !syncPreferences {
            args.append("--no-preferences")
        }
        if !syncAccounts {
            args.append("--no-accounts")
        }
        return args
    }

    public static func buildSyncDisableArguments() -> [String] {
        ["sync", "disable", "--json"]
    }

    public static func buildSyncNowArguments() -> [String] {
        ["sync", "now", "--json", "--non-interactive"]
    }

    public static func buildSyncPassphraseArguments() -> [String] {
        ["sync", "set-passphrase", "--passphrase-stdin", "--json", "--non-interactive"]
    }

    public static func buildUpgradeCheckArguments() -> [String] {
        ["upgrade", "--check", "--json"]
    }

    public static func buildUpgradeRunArguments(appOnly: Bool = false) -> [String] {
        appOnly ? ["upgrade", "--app-only"] : ["upgrade"]
    }
}
