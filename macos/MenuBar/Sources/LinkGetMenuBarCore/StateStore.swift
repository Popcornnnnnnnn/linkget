import Foundation

/// Pure state store managing task queue transitions, unread clipboard detections, history filters, and settings persistence.
public struct MenuBarState: Equatable, Sendable {
    public private(set) var tasks: [DownloadTaskItem]
    public private(set) var history: [HistoryEntry]
    public private(set) var pendingClipboardLink: DetectedLink?
    public private(set) var unreadDetectionCount: Int
    public var settings: MenuBarSettings
    public let maxRetainedTasks: Int

    public init(
        tasks: [DownloadTaskItem] = [],
        history: [HistoryEntry] = [],
        settings: MenuBarSettings = MenuBarSettings(),
        maxRetainedTasks: Int = 50
    ) {
        self.tasks = tasks
        self.history = history
        self.pendingClipboardLink = nil
        self.unreadDetectionCount = 0
        self.settings = settings
        self.maxRetainedTasks = max(5, maxRetainedTasks)
    }

    public var activeTaskCount: Int {
        tasks.filter { !$0.status.isTerminal }.count
    }

    public var menuBarBadgeCount: Int {
        activeTaskCount + unreadDetectionCount
    }

    public mutating func recordClipboardDetection(_ link: DetectedLink) {
        pendingClipboardLink = link
        unreadDetectionCount += 1
    }

    public mutating func clearPendingClipboard() {
        pendingClipboardLink = nil
        unreadDetectionCount = 0
    }

    public mutating func markClipboardSeen() {
        unreadDetectionCount = 0
    }

    public mutating func replaceTasks(_ items: [DownloadTaskItem]) {
        tasks = Array(items.prefix(maxRetainedTasks))
    }

    @discardableResult
    public mutating func enqueueTask(
        id: String = UUID().uuidString,
        url: String,
        title: String? = nil,
        site: String = "",
        mode: QuickSaveMode = .auto,
        now: Date = Date()
    ) -> DownloadTaskItem {
        let detected = LinkDetector.detect(in: url)
        let resolvedSite = site.isEmpty ? (detected?.site ?? "Web") : site
        let resolvedTitle = (title?.isEmpty == false) ? title! : url
        let item = DownloadTaskItem(
            id: id,
            url: url,
            title: resolvedTitle,
            site: resolvedSite,
            mode: mode,
            status: .running,
            progress: 0,
            createdAt: now,
            updatedAt: now
        )
        tasks.insert(item, at: 0)
        if tasks.count > maxRetainedTasks {
            tasks = Array(tasks.prefix(maxRetainedTasks))
        }
        return item
    }

    public mutating func applyProgress(taskID: String, update: ProgressUpdate, now: Date = Date()) {
        guard let idx = tasks.firstIndex(where: { $0.id == taskID }) else { return }
        guard !tasks[idx].status.isTerminal else { return }
        if let p = update.progress {
            tasks[idx].progress = min(max(p, 0), 1)
        }
        if let s = update.speedText, !s.isEmpty {
            tasks[idx].speedText = s
        }
        if let e = update.etaText, !e.isEmpty {
            tasks[idx].etaText = e
        }
        if let st = update.status {
            tasks[idx].status = st
        }
        if let out = update.outputPath, !out.isEmpty {
            tasks[idx].outputPath = out
        }
        tasks[idx].updatedAt = now
    }

    public mutating func completeTask(taskID: String, outputPath: String? = nil, title: String? = nil, now: Date = Date()) {
        guard let idx = tasks.firstIndex(where: { $0.id == taskID }) else { return }
        tasks[idx].status = .completed
        tasks[idx].progress = 1.0
        tasks[idx].etaText = ""
        tasks[idx].errorMessage = nil
        tasks[idx].diagnosisCode = nil
        if let outputPath, !outputPath.isEmpty {
            tasks[idx].outputPath = outputPath
        }
        if let title, !title.isEmpty {
            tasks[idx].title = title
        }
        tasks[idx].updatedAt = now
    }

    public mutating func failTask(taskID: String, error: String, diagnosisCode: String? = nil, now: Date = Date()) {
        guard let idx = tasks.firstIndex(where: { $0.id == taskID }) else { return }
        if tasks[idx].status == .cancelled { return }
        tasks[idx].status = .failed
        let cleanError = LinkDetector.redactSensitive(error)
        tasks[idx].errorMessage = cleanError
        tasks[idx].diagnosisCode = diagnosisCode ?? ErrorDiagnoser.diagnose(rawError: cleanError, url: tasks[idx].url, lang: .en).code
        tasks[idx].etaText = ""
        tasks[idx].updatedAt = now
    }

    public mutating func cancelTask(taskID: String, now: Date = Date()) {
        guard let idx = tasks.firstIndex(where: { $0.id == taskID }) else { return }
        if tasks[idx].status.isTerminal { return }
        tasks[idx].status = .cancelled
        tasks[idx].etaText = ""
        tasks[idx].updatedAt = now
    }

    public mutating func replaceHistory(_ entries: [HistoryEntry]) {
        history = entries
    }

    public func filteredHistory(query: String = "", site: String = "", folder: String = "") -> [HistoryEntry] {
        let q = query.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        let s = site.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        let f = folder.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        return history.filter { item in
            if !s.isEmpty && item.site.lowercased() != s { return false }
            if !f.isEmpty && item.folder.lowercased() != f { return false }
            if !q.isEmpty {
                let hay = "\(item.title) \(item.author) \(item.site) \(item.url) \(item.folder) \(item.previewMarkdown ?? "") \(item.transcriptSummary ?? "")".lowercased()
                if !hay.contains(q) { return false }
            }
            return true
        }
    }
}

public enum SettingsStorage {
    public static func defaultURL() -> URL {
        let appSupport = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask).first
            ?? URL(fileURLWithPath: NSHomeDirectory()).appendingPathComponent("Library/Application Support")
        return appSupport
            .appendingPathComponent("linkget", isDirectory: true)
            .appendingPathComponent("menubar-settings.json")
    }

    public static func load(from url: URL = defaultURL()) -> MenuBarSettings {
        guard let data = try? Data(contentsOf: url),
              let decoded = try? JSONDecoder().decode(MenuBarSettings.self, from: data) else {
            return MenuBarSettings()
        }
        return decoded
    }

    public static func save(_ settings: MenuBarSettings, to url: URL = defaultURL()) throws {
        let dir = url.deletingLastPathComponent()
        try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        let encoder = JSONEncoder()
        encoder.outputFormatting = [.prettyPrinted, .sortedKeys]
        let data = try encoder.encode(settings)
        try data.write(to: url, options: .atomic)
    }
}
