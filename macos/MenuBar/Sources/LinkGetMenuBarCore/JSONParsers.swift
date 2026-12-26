import Foundation

public enum JSONParseError: Error, Equatable, LocalizedError {
    case invalidJSON
    case unexpectedShape(String)

    public var errorDescription: String? {
        switch self {
        case .invalidJSON:
            return "CLI output is not valid JSON."
        case .unexpectedShape(let detail):
            return "Unexpected CLI JSON shape: \(detail)"
        }
    }
}

public enum JSONParsers {
    private static func jsonObject(with data: Data) throws -> Any {
        do {
            return try JSONSerialization.jsonObject(with: data, options: [])
        } catch {
            throw JSONParseError.invalidJSON
        }
    }

    private static func stringValue(_ raw: Any?) -> String {
        if let s = raw as? String { return s }
        if let n = raw as? NSNumber { return n.stringValue }
        return ""
    }

    private static func intValue(_ raw: Any?) -> Int? {
        if let n = raw as? Int { return n }
        if let n = raw as? NSNumber { return n.intValue }
        if let s = raw as? String { return Int(s) }
        return nil
    }

    private static func int64Value(_ raw: Any?) -> Int64? {
        if let n = raw as? Int64 { return n }
        if let n = raw as? NSNumber { return n.int64Value }
        if let s = raw as? String { return Int64(s) }
        return nil
    }

    private static func doubleValue(_ raw: Any?) -> Double? {
        if let d = raw as? Double { return d }
        if let n = raw as? NSNumber { return n.doubleValue }
        if let s = raw as? String { return Double(s) }
        return nil
    }

    private static func boolValue(_ raw: Any?, default fallback: Bool = false) -> Bool {
        if let b = raw as? Bool { return b }
        if let n = raw as? NSNumber { return n.boolValue }
        if let s = raw as? String {
            switch s.lowercased() {
            case "true", "1", "ok", "yes", "pass", "connected", "ready": return true
            case "false", "0", "no", "fail", "disconnected": return false
            default: return fallback
            }
        }
        return fallback
    }

    public struct QRInitPayload: Equatable, Sendable {
        public let qrURL: String
        public let qrIsImage: Bool
        public let sessionID: String
        public let expiresIn: Int
        public let userCode: String
        public let status: String
        public let accountLabel: String

        public init(
            qrURL: String,
            qrIsImage: Bool = false,
            sessionID: String = "",
            expiresIn: Int = 180,
            userCode: String = "",
            status: String = "waiting",
            accountLabel: String = ""
        ) {
            self.qrURL = qrURL
            self.qrIsImage = qrIsImage
            self.sessionID = sessionID
            self.expiresIn = expiresIn
            self.userCode = userCode
            self.status = status
            self.accountLabel = accountLabel
        }
    }

    public struct QRPollPayload: Equatable, Sendable {
        public let phase: QRPollingPhase
        public let accountLabel: String
        public let message: String

        public init(phase: QRPollingPhase, accountLabel: String = "", message: String = "") {
            self.phase = phase
            self.accountLabel = accountLabel
            self.message = message
        }
    }

    public enum QRStreamEvent: Equatable, Sendable {
        case qr(qrURL: String, qrIsImage: Bool, sessionID: String, expiresIn: Int, userCode: String)
        case status(phase: QRPollingPhase, accountLabel: String, message: String)
        case error(message: String)
    }

    public static func parseQRStreamLine(_ line: String) -> QRStreamEvent? {
        let trimmed = line.trimmingCharacters(in: .whitespacesAndNewlines)
        guard trimmed.hasPrefix("{"),
              let data = trimmed.data(using: .utf8),
              let dict = try? jsonObject(with: data) as? [String: Any] else {
            return nil
        }

        let eventType = stringValue(dict["event"]).lowercased()
        let accountDict = dict["account"] as? [String: Any]
        let accountLabel = firstNonEmpty(
            stringValue(dict["account_label"]),
            stringValue(dict["uname"]),
            stringValue(accountDict?["name"]),
            stringValue(accountDict?["nickname"]),
            stringValue(accountDict?["account_id"]),
            stringValue(dict["mid"])
        )
        let message = LinkDetector.redactSensitive(firstNonEmpty(
            stringValue(dict["error"]),
            stringValue(dict["message"])
        ))

        switch eventType {
        case "qr":
            let qrURL = firstNonEmpty(
                stringValue(dict["qr_url"]),
                stringValue(dict["login_url"]),
                stringValue(dict["url"])
            )
            let qrIsImage = boolValue(dict["qr_is_image"], default: false)
            let sessionID = firstNonEmpty(
                stringValue(dict["session_id"]),
                stringValue(dict["qrcode_key"]),
                stringValue(dict["auth_code"])
            )
            let expiresIn = intValue(dict["expires_in"]) ?? 180
            let userCode = stringValue(dict["user_code"]).trimmingCharacters(in: .whitespacesAndNewlines)
            return .qr(qrURL: qrURL, qrIsImage: qrIsImage, sessionID: sessionID, expiresIn: expiresIn, userCode: userCode)

        case "status":
            let rawStatus = stringValue(dict["status"]).lowercased()
            let authenticated = boolValue(dict["authenticated"], default: false)
            let phase: QRPollingPhase
            if authenticated || rawStatus == "confirmed" || rawStatus == "authorized" || rawStatus == "connected" || rawStatus == "success" {
                phase = .confirmed
            } else if rawStatus == "scanned" || rawStatus == "confirming" {
                phase = .scanned
            } else if rawStatus == "expired" || rawStatus == "timeout" {
                phase = .expired
            } else if rawStatus == "failed" || rawStatus == "error" || rawStatus == "needs_2fa" || (dict["ok"] != nil && !boolValue(dict["ok"], default: true)) {
                phase = .failed
            } else {
                phase = .waiting
            }
            return .status(phase: phase, accountLabel: accountLabel, message: message)

        case "error":
            return .error(message: message.isEmpty ? "QR login error" : message)

        default:
            let qrURL = firstNonEmpty(
                stringValue(dict["qr_url"]),
                stringValue(dict["login_url"]),
                stringValue(dict["url"])
            )
            if !qrURL.isEmpty {
                let qrIsImage = boolValue(dict["qr_is_image"], default: false)
                let sessionID = firstNonEmpty(
                    stringValue(dict["session_id"]),
                    stringValue(dict["qrcode_key"]),
                    stringValue(dict["auth_code"])
                )
                let expiresIn = intValue(dict["expires_in"]) ?? 180
                let userCode = stringValue(dict["user_code"]).trimmingCharacters(in: .whitespacesAndNewlines)
                return .qr(qrURL: qrURL, qrIsImage: qrIsImage, sessionID: sessionID, expiresIn: expiresIn, userCode: userCode)
            }
            if dict["status"] != nil || dict["authenticated"] != nil {
                if let poll = try? parseQRPollJSON(data) {
                    return .status(phase: poll.phase, accountLabel: poll.accountLabel.isEmpty ? accountLabel : poll.accountLabel, message: poll.message)
                }
            }
            if !message.isEmpty || (dict["ok"] != nil && !boolValue(dict["ok"], default: true)) {
                return .error(message: message.isEmpty ? "QR login failed" : message)
            }
            return nil
        }
    }

    public static func parseQRInitJSON(_ data: Data) throws -> QRInitPayload {
        guard let dict = try jsonObject(with: data) as? [String: Any] else {
            throw JSONParseError.unexpectedShape("qr init payload must be an object")
        }
        let qrURL = firstNonEmpty(
            stringValue(dict["qr_url"]),
            stringValue(dict["login_url"]),
            stringValue(dict["url"])
        ).trimmingCharacters(in: .whitespacesAndNewlines)
        let qrIsImage = boolValue(dict["qr_is_image"], default: false)
        let sessionID = firstNonEmpty(
            stringValue(dict["session_id"]),
            stringValue(dict["qrcode_key"]),
            stringValue(dict["auth_code"])
        ).trimmingCharacters(in: .whitespacesAndNewlines)
        let expiresIn = intValue(dict["expires_in"]) ?? 180
        let userCode = stringValue(dict["user_code"]).trimmingCharacters(in: .whitespacesAndNewlines)
        let status = stringValue(dict["status"]).lowercased()
        let accountDict = dict["account"] as? [String: Any]
        let accountLabel = firstNonEmpty(
            stringValue(dict["account_label"]),
            stringValue(dict["uname"]),
            stringValue(accountDict?["name"]),
            stringValue(accountDict?["nickname"]),
            stringValue(dict["mid"])
        )
        return QRInitPayload(
            qrURL: qrURL,
            qrIsImage: qrIsImage,
            sessionID: sessionID,
            expiresIn: expiresIn,
            userCode: userCode,
            status: status.isEmpty ? "waiting" : status,
            accountLabel: accountLabel
        )
    }

    public static func parseQRPollJSON(_ data: Data) throws -> QRPollPayload {
        guard let dict = try jsonObject(with: data) as? [String: Any] else {
            throw JSONParseError.unexpectedShape("qr poll payload must be an object")
        }
        let rawStatus = stringValue(dict["status"]).lowercased()
        let authenticated = boolValue(dict["authenticated"], default: false)
        let accountDict = dict["account"] as? [String: Any]
        let label = firstNonEmpty(
            stringValue(dict["uname"]),
            stringValue(accountDict?["name"]),
            stringValue(accountDict?["nickname"]),
            stringValue(accountDict?["account_id"]),
            stringValue(dict["mid"])
        )
        let message = firstNonEmpty(
            stringValue(dict["message"]),
            stringValue(dict["error"])
        )

        let phase: QRPollingPhase
        if authenticated || rawStatus == "confirmed" || rawStatus == "authorized" || rawStatus == "connected" || rawStatus == "success" {
            phase = .confirmed
        } else if rawStatus == "scanned" || rawStatus == "confirming" {
            phase = .scanned
        } else if rawStatus == "expired" || rawStatus == "timeout" {
            phase = .expired
        } else if rawStatus == "failed" || rawStatus == "error" || rawStatus == "needs_2fa" || (dict["ok"] != nil && !boolValue(dict["ok"], default: true)) {
            phase = .failed
        } else {
            phase = .waiting
        }
        return QRPollPayload(phase: phase, accountLabel: label, message: LinkDetector.redactSensitive(message))
    }

    private static func firstNonEmpty(_ candidates: String...) -> String {
        for c in candidates {
            let trimmed = c.trimmingCharacters(in: .whitespacesAndNewlines)
            if !trimmed.isEmpty { return trimmed }
        }
        return ""
    }

    public static func parseInspectJSON(_ data: Data) throws -> InspectSummary {
        guard let dict = try jsonObject(with: data) as? [String: Any] else {
            throw JSONParseError.unexpectedShape("inspect payload must be an object")
        }
        let metadata = dict["metadata"] as? [String: Any]
        let url = firstNonEmpty(
            stringValue(dict["url"]),
            stringValue(dict["canonical_url"]),
            stringValue(dict["reference"])
        )
        let site = stringValue(dict["site"])
        let kind = firstNonEmpty(stringValue(dict["kind"]), stringValue(metadata?["media_type"]))
        let probeStatus = firstNonEmpty(
            stringValue(dict["probe_status"]),
            stringValue(dict["status"])
        )
        let title = firstNonEmpty(
            stringValue(dict["title"]),
            stringValue(metadata?["title"])
        )
        let author = firstNonEmpty(
            stringValue(dict["author"]),
            stringValue(dict["uploader"]),
            stringValue(metadata?["author"]),
            stringValue(metadata?["uploader"]),
            stringValue(metadata?["artist"])
        )
        let durationSec = doubleValue(
            dict["duration_seconds"]
                ?? dict["duration"]
                ?? metadata?["duration_seconds"]
                ?? metadata?["duration"]
        )
        let durationText = durationSec.map { ByteFormatting.formatDuration($0) }
            ?? firstNonEmpty(stringValue(dict["duration_text"]), stringValue(metadata?["duration_text"]))

        var formats: [FormatEntry] = []
        let rawFormats = (dict["formats"] as? [[String: Any]]) ?? (metadata?["formats"] as? [[String: Any]]) ?? []
        for (idx, item) in rawFormats.enumerated() {
            let fid = stringValue(item["format_id"] ?? item["id"])
            let label = stringValue(item["label"])
            let height = intValue(item["height"])
            let fps = intValue(item["fps"])
            let vcodec = item["vcodec"] as? String
            let hdrTag = (item["hdr"] as? String) ?? (boolValue(item["is_hdr"]) ? "HDR" : nil)
            let size = int64Value(item["filesize_bytes"] ?? item["estimated_bytes"] ?? item["filesize"])
            let fallbackLabel = height.map { "\($0)p" } ?? (fid.isEmpty ? "Format \(idx + 1)" : fid)
            formats.append(FormatEntry(
                id: fid.isEmpty ? "fmt-\(idx)" : fid,
                label: label.isEmpty ? fallbackLabel : label,
                height: height,
                fps: fps,
                vcodec: vcodec,
                hdrTag: hdrTag,
                filesizeBytes: size,
                isRecommended: idx == 0 || boolValue(item["recommended"])
            ))
        }

        var galleryItems: [GalleryMediaItem] = []
        let rawGallery = (dict["gallery"] ?? dict["items"] ?? dict["media_items"] ?? metadata?["gallery"] ?? metadata?["items"]) as? [[String: Any]] ?? []
        for (idx, item) in rawGallery.enumerated() {
            let itemIdx = intValue(item["index"]) ?? (idx + 1)
            let label = stringValue(item["label"] ?? item["title"])
            let mediaType = stringValue(item["media_type"] ?? item["type"])
            let dims = stringValue(item["dimensions"])
            galleryItems.append(GalleryMediaItem(
                index: itemIdx,
                label: label.isEmpty ? "#\(itemIdx)" : label,
                mediaType: mediaType.isEmpty ? "photo" : mediaType,
                dimensions: dims.isEmpty ? "Original" : dims
            ))
        }

        return InspectSummary(
            url: url,
            site: site,
            title: title.isEmpty ? url : title,
            author: author,
            durationText: durationText,
            kind: kind,
            thumbnailURL: metadata?["thumbnail_url"] as? String,
            probeStatus: probeStatus,
            formats: formats,
            galleryItems: galleryItems
        )
    }

    public static func parseCollectionJSON(_ data: Data) throws -> CollectionSummary {
        guard let dict = try jsonObject(with: data) as? [String: Any] else {
            throw JSONParseError.unexpectedShape("collection payload must be an object")
        }
        let title = stringValue(dict["title"] ?? dict["collection_title"])
        let site = stringValue(dict["site"])
        let url = stringValue(dict["url"])
        let currentIndex = intValue(dict["current_index"])
        let rawEntries = (dict["entries"] ?? dict["items"] ?? dict["episodes"]) as? [[String: Any]] ?? []
        let episodes = rawEntries.enumerated().map { idx, row in
            let epIdx = intValue(row["index"]) ?? (idx + 1)
            let epTitle = stringValue(row["title"])
            let dur = doubleValue(row["duration_seconds"] ?? row["duration"])
            let durText = dur.map { ByteFormatting.formatDuration($0) } ?? stringValue(row["duration_text"])
            let epURL = stringValue(row["url"])
            return CollectionEpisode(
                index: epIdx,
                title: epTitle.isEmpty ? "Episode \(epIdx)" : epTitle,
                durationText: durText,
                url: epURL,
                isCurrent: (currentIndex != nil && currentIndex == epIdx) || boolValue(row["is_current"])
            )
        }
        return CollectionSummary(
            title: title.isEmpty ? url : title,
            site: site,
            url: url,
            currentIndex: currentIndex,
            episodes: episodes
        )
    }

    /// Safely reads a local `.md`/`.markdown`/`.txt` preview from disk (refuses symlinks & files > 256KB).
    public static func loadSafeLocalPreview(from paths: [String], maxBytes: Int = 256 * 1024) -> String? {
        let fm = FileManager.default
        let allowedExtensions: Set<String> = ["md", "markdown", "txt"]
        for rawPath in paths {
            let trimmed = rawPath.trimmingCharacters(in: .whitespacesAndNewlines)
            guard !trimmed.isEmpty else { continue }
            let expanded = (trimmed as NSString).expandingTildeInPath
            let url = URL(fileURLWithPath: expanded)
            guard allowedExtensions.contains(url.pathExtension.lowercased()) else { continue }
            guard let attrs = try? fm.attributesOfItem(atPath: url.path),
                  let fileType = attrs[.type] as? FileAttributeType,
                  fileType == .typeRegular,
                  let size = (attrs[.size] as? NSNumber)?.intValue,
                  size > 0,
                  size <= maxBytes,
                  let content = try? String(contentsOf: url, encoding: .utf8) else {
                continue
            }
            let clean = content.trimmingCharacters(in: .whitespacesAndNewlines)
            if !clean.isEmpty {
                return clean
            }
        }
        return nil
    }

    public static func parseHistoryJSON(_ data: Data, loadLocalPreviews: Bool = true) throws -> [HistoryEntry] {
        let root = try jsonObject(with: data)
        let rows: [[String: Any]]
        if let array = root as? [[String: Any]] {
            rows = array
        } else if let dict = root as? [String: Any],
                  let array = (dict["items"] ?? dict["results"] ?? dict["history"]) as? [[String: Any]] {
            rows = array
        } else {
            throw JSONParseError.unexpectedShape("history/search payload must be an array or object with items/results")
        }

        return rows.enumerated().map { idx, row in
            let metadata = row["metadata"] as? [String: Any]
            let id = stringValue(row["id"] ?? row["media_id"])
            let url = firstNonEmpty(
                stringValue(row["url"]),
                stringValue(row["canonical_url"])
            )
            let title = firstNonEmpty(
                stringValue(row["effective_title"]),
                stringValue(row["display_title"]),
                stringValue(row["title"]),
                stringValue(row["original_title"])
            )
            let site = stringValue(row["site"])
            let author = firstNonEmpty(
                stringValue(row["author"]),
                stringValue(row["uploader"]),
                stringValue(metadata?["author"]),
                stringValue(metadata?["uploader"])
            )
            let mediaType = firstNonEmpty(
                stringValue(row["media_type"]),
                stringValue(metadata?["media_type"])
            )
            let folder = firstNonEmpty(
                stringValue(row["folder_name"]),
                stringValue(row["folder"])
            )
            let status = stringValue(row["status"])
            let qualitySummary = firstNonEmpty(
                stringValue(row["quality_summary"]),
                stringValue(metadata?["quality_summary"]),
                stringValue(metadata?["formats_summary"])
            )
            let durationSeconds = doubleValue(row["duration_seconds"] ?? metadata?["duration_seconds"] ?? metadata?["duration"])
            let filesizeBytes = int64Value(row["filesize_bytes"] ?? metadata?["filesize_bytes"])
            // Files inside the Photos library belong to Photos: never open, drag or preview them.
            func outsidePhotos(_ path: String) -> Bool { !path.lowercased().contains(".photoslibrary/") }
            let localPaths = ((row["local_paths"] as? [String]) ?? []).filter(outsidePhotos)
            let explicitOutputPath = [
                stringValue(row["output_path"]),
                stringValue(row["local_path"]),
                stringValue(row["path"]),
                localPaths.first ?? ""
            ].first { !$0.isEmpty && outsidePhotos($0) } ?? ""
            var outputPath: String? = explicitOutputPath.isEmpty ? nil : explicitOutputPath
            if loadLocalPreviews && localPaths.count > 1 {
                // A gallery or article can outlive the first path in its receipt.
                outputPath = ([explicitOutputPath] + localPaths).first { path in
                    var directory: ObjCBool = false
                    return FileManager.default.fileExists(atPath: (path as NSString).expandingTildeInPath,
                                                           isDirectory: &directory) && !directory.boolValue
                } ?? outputPath
            }
            let createdAt = firstNonEmpty(
                stringValue(row["downloaded_at"]),
                stringValue(row["updated_at"]),
                stringValue(row["created_at"])
            )
            var previewMarkdown = firstNonEmpty(
                stringValue(row["preview_markdown"]),
                stringValue(row["article_markdown"]),
                stringValue(metadata?["preview_markdown"]),
                stringValue(metadata?["article_markdown"])
            )
            if previewMarkdown.isEmpty && loadLocalPreviews {
                var candidatePaths = localPaths
                if let outputPath, !candidatePaths.contains(outputPath) {
                    candidatePaths.append(outputPath)
                }
                if let diskPreview = loadSafeLocalPreview(from: candidatePaths) {
                    previewMarkdown = diskPreview
                }
            }
            let transcriptSummary = firstNonEmpty(
                stringValue(row["transcript_summary"]),
                stringValue(row["summary"]),
                stringValue(metadata?["transcript_summary"]),
                stringValue(metadata?["summary"]),
                stringValue(row["notes"])
            )
            return HistoryEntry(
                id: id.isEmpty ? "hist-\(idx)" : id,
                title: title.isEmpty ? url : title,
                site: site,
                url: url,
                author: author,
                mediaType: mediaType.isEmpty ? "video" : mediaType,
                folder: folder,
                status: status.isEmpty ? "completed" : status,
                qualitySummary: qualitySummary,
                durationSeconds: durationSeconds,
                filesizeBytes: filesizeBytes,
                outputPath: outputPath,
                createdAt: createdAt,
                coverPath: row["cover_path"] as? String,
                previewMarkdown: previewMarkdown.isEmpty ? nil : previewMarkdown,
                transcriptSummary: transcriptSummary.isEmpty ? nil : transcriptSummary
            )
        }
    }

    public static func parseTasksJSON(_ data: Data) throws -> [DownloadTaskItem] {
        let root = try jsonObject(with: data)
        let rows: [[String: Any]]
        if let array = root as? [[String: Any]] {
            rows = array
        } else if let dict = root as? [String: Any],
                  let array = (dict["tasks"] ?? dict["items"]) as? [[String: Any]] {
            rows = array
        } else {
            throw JSONParseError.unexpectedShape("tasks payload must be an array or object with tasks/items")
        }

        return rows.enumerated().map { idx, row in
            let id = stringValue(row["id"] ?? row["task_id"])
            let url = stringValue(row["url"])
            let title = stringValue(row["title"])
            let site = stringValue(row["site"])
            let rawStatus = stringValue(row["status"]).lowercased()
            let status = TaskStatus(rawValue: rawStatus) ?? (rawStatus == "done" ? .completed : .queued)
            let rawProgress = doubleValue(row["progress"] ?? row["percent"]) ?? 0
            let normalizedProgress = rawProgress > 1.0 ? min(1.0, rawProgress / 100.0) : max(0.0, rawProgress)
            let speed = stringValue(row["speed"] ?? row["speed_text"])
            let eta = stringValue(row["eta"] ?? row["eta_text"])
            let outputPath = (row["output_path"] ?? row["path"]) as? String
            let errorMessage = (row["error"] ?? row["failure"]) as? String
            let diagCode = row["diagnosis_code"] as? String
            return DownloadTaskItem(
                id: id.isEmpty ? "task-\(idx)" : id,
                url: url,
                title: title.isEmpty ? url : title,
                site: site,
                status: status,
                progress: normalizedProgress,
                speedText: speed,
                etaText: eta,
                outputPath: outputPath,
                errorMessage: errorMessage.map(LinkDetector.redactSensitive),
                diagnosisCode: diagCode
            )
        }
    }

    public static func parseDoctorJSON(_ data: Data) throws -> DoctorStatus {
        guard let dict = try jsonObject(with: data) as? [String: Any] else {
            throw JSONParseError.unexpectedShape("doctor payload must be an object")
        }
        let version = stringValue(dict["version"])
        let proxyURL = stringValue((dict["proxy"] as? [String: Any])?["redacted_url"] ?? dict["proxy_url"])
        var checks: [DoctorCheck] = []

        if let rawChecks = dict["checks"] as? [[String: Any]] {
            for item in rawChecks {
                let name = stringValue(item["name"] ?? item["tool"] ?? item["id"])
                let ok = boolValue(item["ok"] ?? item["available"] ?? item["installed"], default: false)
                let detail = stringValue(item["detail"] ?? item["version"] ?? item["path"] ?? item["message"])
                checks.append(DoctorCheck(name: name.isEmpty ? "check" : name, ok: ok, detail: detail))
            }
        } else if let tools = dict["tools"] as? [String: Any] {
            for key in tools.keys.sorted() {
                let val = tools[key]
                if let sub = val as? [String: Any] {
                    let ok = boolValue(sub["ok"] ?? sub["available"], default: !(stringValue(sub["path"]).isEmpty))
                    let detail = stringValue(sub["version"] ?? sub["path"] ?? sub["detail"])
                    checks.append(DoctorCheck(name: key, ok: ok, detail: detail))
                } else {
                    let text = stringValue(val)
                    checks.append(DoctorCheck(name: key, ok: !text.isEmpty, detail: text))
                }
            }
        }

        let explicitHealthy = dict["ok"] ?? dict["healthy"]
        let healthy = explicitHealthy != nil
            ? boolValue(explicitHealthy, default: false)
            : (!checks.isEmpty && checks.allSatisfy(\.ok))
        return DoctorStatus(healthy: healthy, version: version, proxyURL: proxyURL, checks: checks)
    }

    public static func parseQrScanJSON(_ data: Data) throws -> QrScanResult {
        guard let dict = try jsonObject(with: data) as? [String: Any] else {
            throw JSONParseError.unexpectedShape("qr payload must be an object")
        }
        let message = stringValue(dict["message"] ?? dict["summary"])
        let rawList: [[String: Any]] =
            (dict["payloads"] as? [[String: Any]])
            ?? (dict["items"] as? [[String: Any]])
            ?? (dict["codes"] as? [[String: Any]])
            ?? (dict["supported"] as? [[String: Any]])
            ?? []
        let payloads = rawList.enumerated().map { idx, row in
            let rawText = stringValue(row["raw"] ?? row["raw_text"] ?? row["text"] ?? row["payload"])
            let kind = stringValue(row["kind"])
            let url = (row["url"] ?? row["normalized_url"]) as? String
            let passcode = row["passcode"] as? String
            let supported = boolValue(row["supported"], default: url != nil)
            return QrPayloadItem(
                id: "qr-\(idx)",
                rawText: rawText,
                kind: kind.isEmpty ? "unknown" : kind,
                url: url,
                passcode: passcode,
                supported: supported
            )
        }
        return QrScanResult(payloads: payloads, message: message)
    }

    public enum BrowserSignInOutcome: Equatable, Sendable {
        case connected, notCompleted, unconfirmed, unavailable
        case failed(String)
    }

    /// Only a sign-in the site itself confirmed counts as connected.
    /// The reason a `--json` command printed to stdout, or what it wrote to stderr.
    public static func failureMessage(stdout: Data, stderr: String, fallback: String) -> String {
        let payload = (try? jsonObject(with: stdout)) as? [String: Any]
        let error = (payload?["error"] as? [String: Any])?["message"] ?? payload?["error"]
        return [stringValue(error), stderr].first { !$0.isEmpty } ?? fallback
    }

    public static func browserSignInOutcome(_ data: Data, exitCode: Int32) -> BrowserSignInOutcome {
        let payload = (try? jsonObject(with: data)) as? [String: Any] ?? [:]
        let state = stringValue(payload["account_state"])
        if exitCode == 0, boolValue(payload["ok"]), state == "valid" { return .connected }
        switch state {
        case "": return .failed(stringValue((payload["error"] as? [String: Any])?["message"]))
        case "unverified": return .unconfirmed
        case "unavailable": return .unavailable
        default: return .notCompleted
        }
    }

    public struct AuthPlatformSnapshot: Equatable, Sendable {
        public let ready: Bool
        public let state: String
        public let clientConfigured: Bool
        public let apiConfigured: Bool
        /// Whether the site confirmed the sign-in just now, or nil if it was not asked.
        public let verified: Bool?
        public let accountLabel: String

        public init(ready: Bool, state: String = "", clientConfigured: Bool = false, apiConfigured: Bool = false,
                    verified: Bool? = nil, accountLabel: String = "") {
            self.ready = ready
            self.state = state
            self.clientConfigured = clientConfigured
            self.apiConfigured = apiConfigured
            self.verified = verified
            self.accountLabel = accountLabel
        }
    }

    public static func parseAuthStatusDetailJSON(_ data: Data) throws -> [String: AuthPlatformSnapshot] {
        guard let dict = try jsonObject(with: data) as? [String: Any] else {
            throw JSONParseError.unexpectedShape("auth payload must be an object")
        }
        var result: [String: AuthPlatformSnapshot] = [:]
        if let sites = (dict["sites"] ?? dict["accounts"] ?? dict["providers"] ?? dict["platforms"]) as? [String: Any] {
            for (k, v) in sites {
                if let sub = v as? [String: Any] {
                    let ready = boolValue(sub["ready"] ?? sub["connected"] ?? sub["authenticated"] ?? sub["ok"])
                    let state = stringValue(sub["state"]).lowercased()
                    let clientConfigured = boolValue(sub["client_configured"]) || state == "configured"
                    let apiConfigured = boolValue(sub["api_configured"])
                    result[k.lowercased()] = AuthPlatformSnapshot(
                        ready: ready,
                        state: state,
                        clientConfigured: clientConfigured,
                        apiConfigured: apiConfigured,
                        verified: sub["verified"].map { boolValue($0) },
                        accountLabel: stringValue(sub["account_label"])
                    )
                } else {
                    result[k.lowercased()] = AuthPlatformSnapshot(ready: boolValue(v))
                }
            }
        } else if let list = (dict["platforms"] ?? dict["sites"] ?? dict["accounts"]) as? [[String: Any]] {
            for row in list {
                let key = stringValue(row["key"] ?? row["site"] ?? row["id"] ?? row["name"]).lowercased()
                if !key.isEmpty {
                    let ready = boolValue(row["ready"] ?? row["connected"] ?? row["authenticated"] ?? row["ok"])
                    let state = stringValue(row["state"]).lowercased()
                    let clientConfigured = boolValue(row["client_configured"]) || state == "configured"
                    let apiConfigured = boolValue(row["api_configured"])
                    result[key] = AuthPlatformSnapshot(
                        ready: ready,
                        state: state,
                        clientConfigured: clientConfigured,
                        apiConfigured: apiConfigured,
                        verified: row["verified"].map { boolValue($0) },
                        accountLabel: stringValue(row["account_label"])
                    )
                }
            }
        } else if let site = dict["site"] as? String {
            let ready = boolValue(dict["ready"] ?? dict["authenticated"] ?? dict["ok"])
            let state = stringValue(dict["state"]).lowercased()
            result[site.lowercased()] = AuthPlatformSnapshot(
                ready: ready,
                state: state,
                clientConfigured: boolValue(dict["client_configured"]) || state == "configured",
                apiConfigured: boolValue(dict["api_configured"])
            )
        }
        return result
    }

    public static func parseAuthStatusJSON(_ data: Data) throws -> [String: Bool] {
        let detailed = try parseAuthStatusDetailJSON(data)
        return detailed.mapValues { $0.ready }
    }

    public static func parseDiagnosisJSON(_ data: Data, lang: ResolvedLanguage = .zh) throws -> DiagnosisCard {
        guard let dict = try jsonObject(with: data) as? [String: Any] else {
            throw JSONParseError.unexpectedShape("diagnosis payload must be an object")
        }
        let inner = (dict["diagnosis"] as? [String: Any]) ?? dict
        let code = stringValue(inner["code"])
        let fallback = ErrorDiagnoser.card(for: code.isEmpty ? "unknown_error" : code, lang: lang)
        let title = stringValue(inner["title"])
        let reason = stringValue(inner["plain_reason"] ?? inner["reason"])
        let steps = (inner["steps"] as? [String]) ?? fallback.steps
        let cmd = stringValue(inner["suggested_command"])
        let docsURL = inner["docs_url"] as? String ?? fallback.docsURL
        let retryable = inner["retryable"] != nil ? boolValue(inner["retryable"]) : fallback.retryable
        return DiagnosisCard(
            code: code.isEmpty ? fallback.code : code,
            title: title.isEmpty ? fallback.title : title,
            plainReason: reason.isEmpty ? fallback.plainReason : reason,
            steps: steps,
            suggestedCommand: cmd.isEmpty ? fallback.suggestedCommand : cmd,
            docsURL: docsURL,
            retryable: retryable,
            fixAction: fallback.fixAction
        )
    }

    public static func parsePanListJSON(_ data: Data, sourceURL: String = "", sourcePasscode: String = "") throws -> CloudTreeResult {
        try parsePanTreeJSON(data, sourceURL: sourceURL, sourcePasscode: sourcePasscode)
    }

    public static func parsePanTreeJSON(_ data: Data, sourceURL: String = "", sourcePasscode: String = "") throws -> CloudTreeResult {
        guard let dict = try jsonObject(with: data) as? [String: Any] else {
            throw JSONParseError.unexpectedShape("pan tree payload must be an object")
        }
        let provider = stringValue(dict["provider"])
        let rawTitle = stringValue(dict["title"] ?? dict["share_title"])
        let shareID = stringValue(dict["share_id"])
        let parsedURL = stringValue(dict["url"] ?? dict["share_url"]).trimmingCharacters(in: .whitespacesAndNewlines)
        let shareURL = parsedURL.isEmpty ? sourceURL.trimmingCharacters(in: .whitespacesAndNewlines) : parsedURL
        let parsedPasscode = stringValue(dict["passcode"]).trimmingCharacters(in: .whitespacesAndNewlines)
        let passcode = parsedPasscode.isEmpty ? sourcePasscode.trimmingCharacters(in: .whitespacesAndNewlines) : parsedPasscode
        let shareTitle = firstNonEmpty(rawTitle, shareID, shareURL)
        let rawFiles = (dict["files"] ?? dict["entries"] ?? dict["items"]) as? [[String: Any]] ?? []
        var nextFileSelectIndex = 1
        let files = rawFiles.enumerated().map { idx, row -> CloudFileEntry in
            let name = stringValue(row["name"] ?? row["file_name"])
            let path = stringValue(row["path"] ?? row["full_path"])
            let isDir = boolValue(row["is_dir"] ?? row["isdir"])
            let rawIndex = intValue(row["index"]) ?? idx
            let hasExplicitSelectIndex = row.keys.contains("select_index")
            let selectIdx: Int?
            if isDir {
                selectIdx = nil
            } else if hasExplicitSelectIndex {
                if let explicit = intValue(row["select_index"]), explicit > 0 {
                    selectIdx = explicit
                    nextFileSelectIndex = max(nextFileSelectIndex + 1, explicit + 1)
                } else {
                    selectIdx = nil
                }
            } else {
                selectIdx = nextFileSelectIndex
                nextFileSelectIndex += 1
            }
            return CloudFileEntry(
                index: rawIndex,
                selectIndex: selectIdx,
                name: name.isEmpty ? path : name,
                path: path.isEmpty ? "/\(name)" : path,
                isDir: isDir,
                sizeBytes: int64Value(row["size"] ?? row["size_bytes"]) ?? 0,
                modifiedAt: stringValue(row["modified_at"] ?? row["mtime"])
            )
        }
        return CloudTreeResult(
            provider: provider.isEmpty ? "Cloud" : provider,
            shareTitle: shareTitle,
            shareURL: shareURL,
            passcode: passcode,
            files: files
        )
    }

    public static func parseTorrentJSON(_ data: Data) throws -> TorrentInspectResult {
        try parseTorrentInspectJSON(data)
    }

    public static func parseTorrentInspectJSON(_ data: Data) throws -> TorrentInspectResult {
        guard let dict = try jsonObject(with: data) as? [String: Any] else {
            throw JSONParseError.unexpectedShape("torrent payload must be an object")
        }
        let outer = (dict["torrent"] as? [String: Any]) ?? dict
        let inner = (outer["torrent"] as? [String: Any]) ?? outer
        let policy = (outer["policy"] as? [String: Any]) ?? (dict["policy"] as? [String: Any])
        let name = stringValue(inner["name"] ?? inner["title"] ?? outer["name"] ?? outer["title"] ?? dict["name"] ?? dict["title"])
        let infoHash = stringValue(inner["info_hash"] ?? inner["infohash"] ?? outer["info_hash"] ?? outer["infohash"] ?? dict["info_hash"] ?? dict["infohash"])
        let isPrivate = boolValue(inner["is_private"] ?? inner["private"] ?? outer["is_private"] ?? outer["private"] ?? policy?["private"] ?? dict["is_private"] ?? dict["private"])
        let noSeed = boolValue(inner["no_seed"] ?? inner["no_upload"] ?? policy?["no_upload"] ?? outer["no_seed"] ?? outer["no_upload"] ?? dict["no_seed"] ?? dict["no_upload"], default: true)
        let rawFiles = (inner["files"] as? [[String: Any]])
            ?? (outer["files"] as? [[String: Any]])
            ?? (dict["files"] as? [[String: Any]])
            ?? []
        var computedTotal: Int64 = 0
        var nextFileSelectIndex = 1
        let files = rawFiles.enumerated().map { idx, row -> TorrentFileEntry in
            let size = int64Value(row["size"] ?? row["length"] ?? row["size_bytes"]) ?? 0
            computedTotal += size
            let path = stringValue(row["path"] ?? row["name"])
            let rawIndex = intValue(row["index"]) ?? idx
            let selectIdx: Int
            if let explicit = intValue(row["select_index"]), explicit > 0 {
                selectIdx = explicit
                nextFileSelectIndex = max(nextFileSelectIndex + 1, explicit + 1)
            } else {
                selectIdx = nextFileSelectIndex
                nextFileSelectIndex += 1
            }
            return TorrentFileEntry(
                index: rawIndex,
                selectIndex: selectIdx,
                path: path.isEmpty ? "file-\(selectIdx)" : path,
                sizeBytes: size
            )
        }
        let totalBytes = int64Value(
            inner["total_bytes"] ?? inner["total_size"] ?? inner["total_length"]
                ?? outer["total_bytes"] ?? outer["total_size"] ?? outer["total_length"]
                ?? dict["total_bytes"] ?? dict["total_size"] ?? dict["total_length"]
        ) ?? computedTotal
        return TorrentInspectResult(
            name: name.isEmpty ? infoHash : name,
            infoHash: infoHash,
            isPrivate: isPrivate,
            noSeedEnforced: noSeed,
            totalBytes: totalBytes,
            files: files
        )
    }

    public static func parseTelegramScanJSON(_ data: Data) throws -> TelegramScanResult {
        guard let dict = try jsonObject(with: data) as? [String: Any] else {
            throw JSONParseError.unexpectedShape("telegram scan payload must be an object")
        }
        let dialog = dict["dialog"] as? [String: Any]
        let dialogTitle = stringValue(dialog?["title"] ?? dict["dialog_title"])
        let dialogKind = stringValue(dialog?["kind"] ?? dict["dialog_kind"])
        let dmRefused = boolValue(dict["private_dm_refused"], default: true)
        let rawItems = (dict["items"] as? [[String: Any]]) ?? []
        let items = rawItems.enumerated().map { idx, row in
            let dur = doubleValue(row["duration_seconds"] ?? row["duration"])
            return TelegramMediaItem(
                index: intValue(row["index"]) ?? (idx + 1),
                fileName: stringValue(row["file_name"] ?? row["name"]),
                kind: stringValue(row["kind"] ?? row["media_type"]),
                sizeBytes: int64Value(row["size"] ?? row["size_bytes"]) ?? 0,
                durationText: dur.map { ByteFormatting.formatDuration($0) } ?? stringValue(row["duration_text"]),
                caption: stringValue(row["caption"]),
                dateText: stringValue(row["date"] ?? row["created_at"])
            )
        }
        return TelegramScanResult(
            dialogTitle: dialogTitle.isEmpty ? "Telegram" : dialogTitle,
            dialogKind: dialogKind.isEmpty ? "channel" : dialogKind,
            privateDMRefused: dmRefused,
            items: items
        )
    }

    /// A destination directory alone does not identify a file that can be opened or dragged.
    public static func completedFilePath(_ data: Data) -> String? {
        guard let result = try? jsonObject(with: data) as? [String: Any], result["ok"] as? Bool == true else { return nil }
        let report = result["report"] as? [String: Any]
        if let paths = report?["written_files"] as? [String], paths.count == 1 { return paths.first }
        guard let files = result["downloaded"] as? [[String: Any]], files.count == 1 else { return nil }
        return (files[0]["dest_path"] ?? files[0]["output_path"]) as? String
    }

    /// The folder a save ended up in, or nil for Photos. The last "Destination" line counts.
    public static func completedFolder(_ data: Data) -> String? {
        let label = "  Destination  "
        let line = String(decoding: data, as: UTF8.self).split(separator: "\n").last { $0.hasPrefix(label) }
        let place = line?.dropFirst(label.count).trimmingCharacters(in: .whitespaces) ?? ""
        return place.hasPrefix("/") ? place : nil
    }

    /// The title a save printed as its aligned "Title" (media) or "Article" status line.
    public static func completedTitle(_ data: Data) -> String? {
        for line in String(decoding: data, as: UTF8.self).split(separator: "\n") {
            for label in ["  Title  ", "  Article  "] where line.hasPrefix(label) {
                let title = line.dropFirst(label.count).trimmingCharacters(in: .whitespaces)
                if !title.isEmpty { return title }
            }
        }
        return nil
    }

    public static func parseProgressLine(_ line: String) -> ProgressUpdate? {
        let trimmed = line.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return nil }

        // 1. Structured JSON progress event line
        if trimmed.hasPrefix("{"), let data = trimmed.data(using: .utf8),
           let dict = try? JSONSerialization.jsonObject(with: data) as? [String: Any] {
            let pct = doubleValue(dict["percent"] ?? dict["progress"])
            let normalized = pct.map { $0 > 1.0 ? min(1.0, $0 / 100.0) : max(0.0, $0) }
            let speed = dict["speed"] as? String ?? dict["speed_text"] as? String
            let eta = dict["eta"] as? String ?? dict["eta_text"] as? String
            let rawStatus = (dict["status"] as? String)?.lowercased()
            let status = rawStatus.flatMap(TaskStatus.init(rawValue:))
            let path = (dict["output_path"] ?? dict["path"]) as? String
            if normalized != nil || speed != nil || eta != nil || status != nil || path != nil {
                return ProgressUpdate(
                    progress: normalized,
                    speedText: speed,
                    etaText: eta,
                    status: status,
                    outputPath: path
                )
            }
        }

        // 2. Fallback percentage extraction from CLI output (e.g. "42.5% 3.2MB/s ETA 00:12")
        if let regex = try? NSRegularExpression(pattern: #"(\d{1,3}(?:\.\d+)?)\s*%"#),
           let match = regex.firstMatch(in: trimmed, range: NSRange(trimmed.startIndex..<trimmed.endIndex, in: trimmed)),
           let pctRange = Range(match.range(at: 1), in: trimmed),
           let pctVal = Double(trimmed[pctRange]) {
            let speed = extractMatch(pattern: #"(\d+(?:\.\d+)?\s*(?:[KMG]i?B/s|MB/s|KB/s))"#, in: trimmed)
            let eta = extractMatch(pattern: #"ETA\s+([0-9:]+|[0-9]+s)"#, in: trimmed)
            return ProgressUpdate(
                progress: min(max(pctVal / 100.0, 0), 1),
                speedText: speed,
                etaText: eta,
                status: .running
            )
        }

        return nil
    }

    private static func extractMatch(pattern: String, in text: String) -> String? {
        guard let regex = try? NSRegularExpression(pattern: pattern, options: [.caseInsensitive]),
              let match = regex.firstMatch(in: text, range: NSRange(text.startIndex..<text.endIndex, in: text)),
              match.numberOfRanges >= 2,
              let range = Range(match.range(at: 1), in: text) else {
            return nil
        }
        return String(text[range])
    }

    // MARK: - Cloud Sync & Upgrade Check

    public static func parseCloudSyncStatusJSON(_ raw: String) throws -> CloudSyncStatus {
        guard let data = raw.data(using: .utf8) else { throw JSONParseError.invalidJSON }
        return try parseCloudSyncStatusJSON(data)
    }

    public static func parseCloudSyncStatusJSON(_ data: Data) throws -> CloudSyncStatus {
        guard let dict = try jsonObject(with: data) as? [String: Any] else {
            throw JSONParseError.invalidJSON
        }
        let target: [String: Any]
        if let nested = dict["status"] as? [String: Any] {
            target = nested
        } else {
            target = dict
        }
        let rawDevices = (target["devices"] as? [[String: Any]]) ?? (dict["devices"] as? [[String: Any]]) ?? []
        let devices = rawDevices.compactMap { item -> CloudSyncDevice? in
            guard let id = item["device_id"] as? String, !id.isEmpty else { return nil }
            return CloudSyncDevice(
                deviceID: id,
                deviceName: (item["device_name"] as? String) ?? String(id.prefix(8)),
                updatedAt: item["updated_at"] as? String,
                cliVersion: item["cli_version"] as? String
            )
        }
        let warnings = (dict["warnings"] as? [String]) ?? []
        return CloudSyncStatus(
            enabled: boolValue(target["enabled"], default: false),
            syncDir: (target["sync_dir"] as? String) ?? "",
            icloudDriveAvailable: boolValue(target["icloud_drive_available"], default: false),
            deviceName: (target["device_name"] as? String) ?? "",
            syncLibrary: boolValue(target["sync_library"], default: true),
            syncPreferences: boolValue(target["sync_preferences"], default: true),
            syncAccounts: boolValue(target["sync_accounts"], default: true),
            accountKeyConfigured: boolValue(target["account_key_configured"], default: false),
            vaultInitialized: boolValue(target["vault_initialized"], default: false),
            lastSyncAt: (target["last_sync_at"] as? String) ?? (dict["synced_at"] as? String),
            devicesCount: intValue(target["devices_count"]) ?? devices.count,
            devices: devices,
            warnings: warnings
        )
    }

    public static func parseUpgradeCheckJSON(_ raw: String) throws -> UpgradeCheckStatus {
        guard let data = raw.data(using: .utf8) else { throw JSONParseError.invalidJSON }
        return try parseUpgradeCheckJSON(data)
    }

    public static func parseUpgradeCheckJSON(_ data: Data) throws -> UpgradeCheckStatus {
        guard let dict = try jsonObject(with: data) as? [String: Any] else {
            throw JSONParseError.invalidJSON
        }
        return UpgradeCheckStatus(
            currentCLI: (dict["current"] as? String) ?? "",
            latestVersion: (dict["latest"] as? String) ?? "",
            updateAvailable: boolValue(dict["update_available"], default: false),
            appInstalled: boolValue(dict["app_installed"], default: false),
            appVersion: dict["app_version"] as? String,
            appCommit: dict["app_commit"] as? String,
            appUpdateAvailable: boolValue(dict["app_update_available"], default: false),
            appVersionDrift: boolValue(dict["app_version_drift"], default: false),
            installDrift: boolValue(dict["install_drift"], default: false),
            installMethod: (dict["install_method"] as? String) ?? "unknown",
            releaseURL: (dict["release_url"] as? String) ?? ""
        )
    }
}
