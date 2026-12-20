import Foundation

public enum CommandBuilderError: Error, Equatable, LocalizedError {
    case emptyInput(String)
    case unsafeArgument(String)
    case missingFolderPath

    public var errorDescription: String? {
        switch self {
        case .emptyInput(let field):
            return "\(field) cannot be empty."
        case .unsafeArgument(let detail):
            return "Rejected unsafe CLI argument: \(detail)"
        case .missingFolderPath:
            return "Destination folder path is required when saving to Folder."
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
            var args = ["sniff", "--json"]
            if let proxy = validatedProxy {
                args.append(contentsOf: ["--proxy", proxy])
            }
            args.append(contentsOf: ["--", safeURL])
            return args

        case .read:
            var args = ["read", "--json"]
            if options.danmaku {
                args.append("--danmaku")
            }
            if let proxy = validatedProxy {
                args.append(contentsOf: ["--proxy", proxy])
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
            } else if options.destination == .photos && (options.mode == .auto || options.mode == .photo || options.mode == .video) {
                args.append("--photos")
            }

            if options.quality != .best && options.mode != .audio {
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
            if let proxy = validatedProxy {
                args.append(contentsOf: ["--proxy", proxy])
            }

            args.append(contentsOf: ["--", safeURL])
            return args
        }
    }

    public static func buildInspectArguments(url: String, proxy: String = "") throws -> [String] {
        let safeURL = try validateTargetURL(url)
        var args = ["inspect", "--json"]
        let cleanProxy = proxy.trimmingCharacters(in: .whitespacesAndNewlines)
        if !cleanProxy.isEmpty {
            args.append(contentsOf: ["--proxy", try validateFlagValue(cleanProxy, field: "proxy")])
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

    public static func buildDoctorArguments() -> [String] {
        ["doctor", "--json"]
    }

    public static func buildCancelArguments(taskID: String) throws -> [String] {
        let safeID = try validateFlagValue(taskID, field: "taskID")
        return ["cancel", "--", safeID]
    }
}
