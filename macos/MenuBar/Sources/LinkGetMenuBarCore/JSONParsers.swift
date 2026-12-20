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

    public static func parseInspectJSON(_ data: Data) throws -> InspectSummary {
        guard let dict = try jsonObject(with: data) as? [String: Any] else {
            throw JSONParseError.unexpectedShape("inspect payload must be an object")
        }
        let url = stringValue(dict["url"] ?? dict["reference"])
        let site = stringValue(dict["site"])
        let title = stringValue(dict["title"])
        let author = stringValue(dict["author"] ?? dict["uploader"])
        let durationSec = doubleValue(dict["duration_seconds"] ?? dict["duration"])
        let durationText = durationSec.map { ByteFormatting.formatDuration($0) } ?? stringValue(dict["duration_text"])

        var formats: [FormatEntry] = []
        if let rawFormats = dict["formats"] as? [[String: Any]] {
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
        }

        var galleryItems: [GalleryMediaItem] = []
        if let rawGallery = (dict["gallery"] ?? dict["items"] ?? dict["media_items"]) as? [[String: Any]] {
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
        }

        return InspectSummary(
            url: url,
            site: site,
            title: title.isEmpty ? url : title,
            author: author,
            durationText: durationText,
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

    public static func parseHistoryJSON(_ data: Data) throws -> [HistoryEntry] {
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
            let id = stringValue(row["id"] ?? row["media_id"])
            let url = stringValue(row["url"] ?? row["canonical_url"])
            let title = stringValue(row["display_title"] ?? row["title"] ?? row["original_title"])
            let site = stringValue(row["site"])
            let author = stringValue(row["author"] ?? row["uploader"])
            let mediaType = stringValue(row["media_type"])
            let folder = stringValue(row["folder"] ?? row["folder_name"])
            let status = stringValue(row["status"])
            let qualitySummary = stringValue(row["quality_summary"])
            let durationSeconds = doubleValue(row["duration_seconds"])
            let filesizeBytes = int64Value(row["filesize_bytes"])
            let outputPath = (row["output_path"] ?? row["local_path"] ?? row["path"]) as? String
            let createdAt = stringValue(row["updated_at"] ?? row["created_at"])
            let previewMarkdown = row["preview_markdown"] as? String ?? row["article_markdown"] as? String
            let transcriptSummary = row["transcript_summary"] as? String ?? row["summary"] as? String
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
                previewMarkdown: previewMarkdown,
                transcriptSummary: transcriptSummary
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

    public static func parseAuthStatusJSON(_ data: Data) throws -> [String: Bool] {
        guard let dict = try jsonObject(with: data) as? [String: Any] else {
            throw JSONParseError.unexpectedShape("auth payload must be an object")
        }
        var result: [String: Bool] = [:]
        if let sites = (dict["sites"] ?? dict["accounts"] ?? dict["providers"] ?? dict["platforms"]) as? [String: Any] {
            for (k, v) in sites {
                if let sub = v as? [String: Any] {
                    result[k.lowercased()] = boolValue(sub["ready"] ?? sub["connected"] ?? sub["authenticated"] ?? sub["ok"])
                } else {
                    result[k.lowercased()] = boolValue(v)
                }
            }
        } else if let list = (dict["platforms"] ?? dict["sites"] ?? dict["accounts"]) as? [[String: Any]] {
            for row in list {
                let key = stringValue(row["key"] ?? row["site"] ?? row["id"] ?? row["name"]).lowercased()
                if !key.isEmpty {
                    result[key] = boolValue(row["ready"] ?? row["connected"] ?? row["authenticated"] ?? row["ok"])
                }
            }
        } else if let site = dict["site"] as? String {
            result[site.lowercased()] = boolValue(dict["ready"] ?? dict["authenticated"] ?? dict["ok"])
        }
        return result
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

    public static func parsePanTreeJSON(_ data: Data) throws -> CloudTreeResult {
        guard let dict = try jsonObject(with: data) as? [String: Any] else {
            throw JSONParseError.unexpectedShape("pan tree payload must be an object")
        }
        let provider = stringValue(dict["provider"])
        let shareTitle = stringValue(dict["title"] ?? dict["share_title"])
        let shareURL = stringValue(dict["url"] ?? dict["share_url"])
        let passcode = stringValue(dict["passcode"])
        let rawFiles = (dict["files"] ?? dict["entries"] ?? dict["items"]) as? [[String: Any]] ?? []
        let files = rawFiles.enumerated().map { idx, row in
            let name = stringValue(row["name"] ?? row["file_name"])
            let path = stringValue(row["path"] ?? row["full_path"])
            return CloudFileEntry(
                index: intValue(row["index"]) ?? (idx + 1),
                name: name.isEmpty ? path : name,
                path: path.isEmpty ? "/\(name)" : path,
                isDir: boolValue(row["is_dir"] ?? row["isdir"]),
                sizeBytes: int64Value(row["size"] ?? row["size_bytes"]) ?? 0,
                modifiedAt: stringValue(row["modified_at"] ?? row["mtime"])
            )
        }
        return CloudTreeResult(
            provider: provider.isEmpty ? "Cloud" : provider,
            shareTitle: shareTitle.isEmpty ? shareURL : shareTitle,
            shareURL: shareURL,
            passcode: passcode,
            files: files
        )
    }

    public static func parseTorrentInspectJSON(_ data: Data) throws -> TorrentInspectResult {
        guard let dict = try jsonObject(with: data) as? [String: Any] else {
            throw JSONParseError.unexpectedShape("torrent payload must be an object")
        }
        let inner = (dict["torrent"] as? [String: Any]) ?? dict
        let name = stringValue(inner["name"] ?? inner["title"])
        let infoHash = stringValue(inner["info_hash"] ?? inner["infohash"])
        let isPrivate = boolValue(inner["is_private"] ?? inner["private"])
        let noSeed = boolValue(inner["no_seed"] ?? inner["no_upload"], default: true)
        let rawFiles = (inner["files"] as? [[String: Any]]) ?? []
        var computedTotal: Int64 = 0
        let files = rawFiles.enumerated().map { idx, row -> TorrentFileEntry in
            let size = int64Value(row["size"] ?? row["length"] ?? row["size_bytes"]) ?? 0
            computedTotal += size
            let path = stringValue(row["path"] ?? row["name"])
            return TorrentFileEntry(
                index: intValue(row["index"]) ?? (idx + 1),
                path: path.isEmpty ? "file-\(idx + 1)" : path,
                sizeBytes: size
            )
        }
        let totalBytes = int64Value(inner["total_bytes"] ?? inner["total_size"]) ?? computedTotal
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

    public static func parseMCPConfigJSON(_ data: Data) throws -> (command: String, args: [String]) {
        guard let dict = try jsonObject(with: data) as? [String: Any] else {
            throw JSONParseError.unexpectedShape("mcp config payload must be an object")
        }
        if let servers = dict["mcpServers"] as? [String: Any],
           let lg = servers["linkget"] as? [String: Any] {
            let cmd = stringValue(lg["command"])
            let args = (lg["args"] as? [String]) ?? []
            return (cmd, args)
        }
        if let mcp = dict["mcp"] as? [String: Any],
           let servers = mcp["servers"] as? [String: Any],
           let lg = servers["linkget"] as? [String: Any] {
            let cmd = stringValue(lg["command"])
            let args = (lg["args"] as? [String]) ?? []
            return (cmd, args)
        }
        throw JSONParseError.unexpectedShape("missing linkget MCP server entry")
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
}
