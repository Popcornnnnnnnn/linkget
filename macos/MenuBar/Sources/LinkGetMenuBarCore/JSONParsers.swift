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
            case "true", "1", "ok", "yes", "pass": return true
            case "false", "0", "no", "fail": return false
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

        var formats: [FormatEntry] = []
        if let rawFormats = dict["formats"] as? [[String: Any]] {
            for (idx, item) in rawFormats.enumerated() {
                let fid = stringValue(item["format_id"] ?? item["id"])
                let label = stringValue(item["label"])
                let height = intValue(item["height"])
                let vcodec = item["vcodec"] as? String
                let size = int64Value(item["filesize_bytes"] ?? item["estimated_bytes"] ?? item["filesize"])
                let fallbackLabel = height.map { "\($0)p" } ?? (fid.isEmpty ? "Format \(idx + 1)" : fid)
                formats.append(FormatEntry(
                    id: fid.isEmpty ? "fmt-\(idx)" : fid,
                    label: label.isEmpty ? fallbackLabel : label,
                    height: height,
                    vcodec: vcodec,
                    filesizeBytes: size
                ))
            }
        }
        return InspectSummary(
            url: url,
            site: site,
            title: title.isEmpty ? url : title,
            author: author,
            formats: formats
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
            let folder = stringValue(row["folder"] ?? row["folder_name"])
            let status = stringValue(row["status"])
            let outputPath = (row["output_path"] ?? row["local_path"] ?? row["path"]) as? String
            let createdAt = stringValue(row["updated_at"] ?? row["created_at"])
            return HistoryEntry(
                id: id.isEmpty ? "hist-\(idx)" : id,
                title: title.isEmpty ? url : title,
                site: site,
                url: url,
                folder: folder,
                status: status.isEmpty ? "completed" : status,
                outputPath: outputPath,
                createdAt: createdAt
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
                errorMessage: errorMessage.map(LinkDetector.redactSensitive)
            )
        }
    }

    public static func parseDoctorJSON(_ data: Data) throws -> DoctorStatus {
        guard let dict = try jsonObject(with: data) as? [String: Any] else {
            throw JSONParseError.unexpectedShape("doctor payload must be an object")
        }
        let version = stringValue(dict["version"])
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
        return DoctorStatus(healthy: healthy, version: version, checks: checks)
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
