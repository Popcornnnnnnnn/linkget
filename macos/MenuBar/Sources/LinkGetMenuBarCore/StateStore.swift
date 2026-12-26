import Foundation

/// Pure state store managing task queue transitions, unread clipboard detections, history filters, and settings persistence.
public struct MenuBarState: Equatable, Sendable {
    public private(set) var tasks: [DownloadTaskItem]
    public private(set) var history: [HistoryEntry]
    public private(set) var pendingClipboardLinks: [DetectedLink]
    public private(set) var hasUnreadDetection: Bool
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
        self.pendingClipboardLinks = []
        self.hasUnreadDetection = false
        self.settings = settings
        self.maxRetainedTasks = max(5, maxRetainedTasks)
    }

    public var activeTaskCount: Int {
        tasks.filter { !$0.status.isTerminal }.count
    }

    public var menuBarBadgeCount: Int {
        tasks.filter { $0.status == .running }.count
    }

    public var queuedTaskCount: Int {
        tasks.filter { $0.status == .queued }.count
    }

    /// Tasks as the list shows them: running and waiting ones in the order they started, others newest first.
    public var orderedTasks: [DownloadTaskItem] {
        func with(_ statuses: TaskStatus...) -> [DownloadTaskItem] { tasks.filter { statuses.contains($0.status) } }
        return with(.running).reversed() + with(.failed) + with(.queued).reversed() + with(.completed, .cancelled)
    }

    public mutating func recordClipboardDetection(_ links: [DetectedLink]) {
        pendingClipboardLinks = links
        hasUnreadDetection = true
    }

    public mutating func clearPendingClipboard() {
        pendingClipboardLinks = []
        hasUnreadDetection = false
    }

    public mutating func markClipboardSeen() {
        hasUnreadDetection = false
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
        replayArguments: [String] = [],
        destinationLabel: String = "",
        scopeSummary: String = "",
        proxyOverride: String = "",
        otherFolder: String = "",
        thumbnailURL: String? = nil,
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
            status: .queued,
            progress: 0,
            replayArguments: replayArguments,
            destinationLabel: destinationLabel,
            scopeSummary: scopeSummary,
            proxyOverride: proxyOverride,
            otherFolder: otherFolder,
            thumbnailURL: thumbnailURL,
            createdAt: now,
            updatedAt: now
        )
        tasks.insert(item, at: 0)
        // Only finished tasks make room for new ones.
        while tasks.count > maxRetainedTasks, let oldest = tasks.lastIndex(where: { $0.status.isTerminal }) {
            tasks.remove(at: oldest)
        }
        return item
    }

    /// Marks the longest waiting tasks as running while fewer than `limit` run, and returns them.
    public mutating func startQueuedTasks(limit: Int = 3, now: Date = Date()) -> [DownloadTaskItem] {
        var started: [DownloadTaskItem] = []
        while tasks.filter({ $0.status == .running }).count < limit,
              let next = tasks.lastIndex(where: { $0.status == .queued }) {
            tasks[next].status = .running
            tasks[next].updatedAt = now
            started.append(tasks[next])
        }
        return started
    }

    public mutating func applyProgress(taskID: String, update: ProgressUpdate, now: Date = Date()) {
        guard let idx = tasks.firstIndex(where: { $0.id == taskID }) else { return }
        guard !tasks[idx].status.isTerminal else { return }
        if let p = update.progress {
            // Sound comes after the picture as a second download. The bar must not start over.
            tasks[idx].progress = max(tasks[idx].progress, min(max(p, 0), 1))
        }
        tasks[idx].speedText = update.speedText ?? ""
        tasks[idx].etaText = update.etaText ?? ""
        tasks[idx].sizeText = update.sizeText ?? ""
        tasks[idx].phase = update.phase ?? ""
        if let st = update.status, st != .queued {
            tasks[idx].status = st
        }
        tasks[idx].updatedAt = now
    }

    public mutating func completeTask(taskID: String, outputPath: String? = nil, title: String? = nil, folder: String? = nil, now: Date = Date()) {
        guard let idx = tasks.firstIndex(where: { $0.id == taskID }) else { return }
        if tasks[idx].status == .cancelled { return }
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
        // A link saved to Photos can turn out to be sound only or an article.
        if let folder, tasks[idx].replayArguments.contains("--photos") {
            tasks[idx].destinationLabel = (folder as NSString).lastPathComponent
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

    public mutating func removeTask(taskID: String) {
        tasks.removeAll { $0.id == taskID && $0.status.isTerminal }
    }

    public mutating func clearFinishedTasks() {
        tasks.removeAll { $0.status.isTerminal }
    }

    /// The Library entry a finished task produced. Short links are recorded under their full
    /// address, so fall back to the title the save reported, if only one entry has it.
    public func historyEntry(for task: DownloadTaskItem) -> HistoryEntry? {
        if let exact = history.first(where: { $0.url == task.url }) { return exact }
        func key(_ title: String) -> String { title.filter { $0.isLetter || $0.isNumber } }
        let title = key(task.title)
        guard task.title != task.url, !title.isEmpty else { return nil }
        let site = LinkDetector.localizedSiteName(task.site, lang: .en)
        let matches = history.filter {
            LinkDetector.localizedSiteName($0.site, lang: .en) == site && key($0.title) == title
        }
        return matches.count == 1 ? matches[0] : nil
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

/// Pure, URL-bound inspection & collection selection state machine with monotonic stale-response guarding.
public struct InspectSessionState: Equatable, Sendable {
    public private(set) var currentURL: String = ""
    public private(set) var inspectedURL: String? = nil
    public private(set) var requestID: UInt64 = 0
    public private(set) var summary: InspectSummary? = nil
    public var inspectorTab: InboxInspectorTab = .formats
    public var selectedFormatID: String = ""
    public var selectedGalleryIndices: Set<Int> = []
    public var collectionFilter: String = ""
    public var collectionAfterCurrent: Bool = false
    public var selectedEpisodeIndices: Set<Int> = []

    public init() {}

    public mutating func setURL(_ rawURL: String) {
        let normalized = LinkDetector.detect(in: rawURL)?.url ?? rawURL.trimmingCharacters(in: .whitespacesAndNewlines)
        if normalized != currentURL {
            currentURL = normalized
            clearInspection()
        }
    }

    /// Only accept a complete single link entered in Inbox. Shared popover and
    /// programmatic updates use setURL alone and never schedule network work.
    public mutating func beginAutomaticPreview(for input: String) -> UInt64? {
        guard !previewRequested, !isBound, Self.previewURL(in: input) == currentURL else { return nil }
        return beginInspect()
    }

    public static func previewURL(in input: String) -> String? {
        let trimmed = input.trimmingCharacters(in: .whitespacesAndNewlines)
        guard let link = LinkDetector.detect(in: trimmed), link.url == trimmed,
              trimmed.components(separatedBy: "://").count == 2,
              let url = URLComponents(string: trimmed), url.user == nil, url.password == nil,
              !url.path.split(separator: "/").isEmpty || url.queryItems?.contains(where: { $0.value?.isEmpty == false }) == true else { return nil }
        if link.site == "YouTube", ["/watch", "/playlist"].contains(url.path) {
            guard url.queryItems?.contains(where: { ["v", "list"].contains($0.name) && $0.value?.isEmpty == false }) == true else { return nil }
        }
        switch link.kind {
        case .socialMedia, .weixinChannels:
            return link.url
        case .genericWeb:
            let ext = (url.path as NSString).pathExtension.lowercased()
            return ["mp4", "mov", "mkv", "webm", "m3u8", "m4a", "mp3", "flac", "wav", "jpg", "jpeg", "png", "webp", "gif"].contains(ext) ? link.url : nil
        default:
            return nil
        }
    }

    private var previewRequested = false

    public mutating func clearInspection() {
        previewRequested = false
        requestID &+= 1
        inspectedURL = nil
        summary = nil
        inspectorTab = .formats
        selectedFormatID = ""
        selectedGalleryIndices = []
        selectedEpisodeIndices = []
        collectionFilter = ""
        collectionAfterCurrent = false
    }

    public mutating func beginInspect() -> UInt64 {
        previewRequested = true
        requestID &+= 1
        return requestID
    }

    @discardableResult
    public mutating func applyInspectResult(
        _ newSummary: InspectSummary,
        forURL targetURL: String,
        requestID incomingID: UInt64,
        manualQualityPreset: VideoQuality = .best
    ) -> Bool {
        guard incomingID == requestID, currentURL == targetURL else { return false }
        summary = newSummary
        inspectedURL = targetURL
        if manualQualityPreset == .best {
            selectedFormatID = newSummary.formats.first(where: \.isRecommended)?.id ?? newSummary.formats.first?.id ?? ""
        } else {
            selectedFormatID = ""
        }
        selectedGalleryIndices = Set(newSummary.galleryItems.map(\.index))
        selectedEpisodeIndices = Set(newSummary.collection?.episodes.map(\.index) ?? [])
        if !newSummary.formats.isEmpty {
            inspectorTab = .formats
        } else if !newSummary.galleryItems.isEmpty {
            inspectorTab = .gallery
        } else if !(newSummary.collection?.episodes.isEmpty ?? true) {
            inspectorTab = .collection
        }
        return true
    }

    @discardableResult
    public mutating func mergeCollection(
        _ collection: CollectionSummary,
        forURL targetURL: String,
        requestID incomingID: UInt64
    ) -> Bool {
        guard incomingID == requestID, currentURL == targetURL else { return false }
        let base = summary ?? InspectSummary(
            url: targetURL,
            site: collection.site,
            title: collection.title,
            kind: "collection"
        )
        let merged = base.mergingCollection(collection)
        summary = merged
        inspectedURL = targetURL
        selectedEpisodeIndices = Set(collection.episodes.map(\.index))
        if merged.formats.isEmpty && merged.galleryItems.isEmpty {
            inspectorTab = .collection
        }
        return true
    }

    public var isBound: Bool {
        guard let summary, let inspectedURL, !inspectedURL.isEmpty, inspectedURL == currentURL else { return false }
        return !summary.formats.isEmpty || !summary.galleryItems.isEmpty || !(summary.collection?.episodes.isEmpty ?? true)
    }

    public var filteredEpisodes: [CollectionEpisode] {
        guard let collection = summary?.collection else { return [] }
        let q = collectionFilter.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        return collection.episodes.filter { ep in
            if collectionAfterCurrent, let cur = collection.currentIndex, ep.index < cur {
                return false
            }
            if !q.isEmpty && !ep.title.lowercased().contains(q) {
                return false
            }
            return true
        }
    }

    public var effectiveSelectedEpisodeIndices: Set<Int> {
        selectedEpisodeIndices.intersection(Set(filteredEpisodes.map(\.index)))
    }

    public func buildSaveArguments(options: QuickSaveOptions, defaultFolderPath: String = "") throws -> [String] {
        if isBound,
           inspectorTab == .collection,
           let collection = summary?.collection,
           !collection.episodes.isEmpty {
            let selected = effectiveSelectedEpisodeIndices
            let selectSpec = ByteFormatting.compactIndexRange(selected)
            let effectiveFolder = options.destination == .folder
                ? (options.folderPath.isEmpty ? defaultFolderPath : options.folderPath)
                : ""
            return try CommandBuilder.buildCollectionDownloadArguments(
                url: currentURL,
                filter: collectionFilter,
                afterCurrent: collectionAfterCurrent,
                select: selectSpec,
                folderPath: effectiveFolder
            )
        }
        var effective = options
        if isBound && inspectorTab == .gallery && !selectedGalleryIndices.isEmpty {
            effective.selectedItems = ByteFormatting.compactIndexRange(selectedGalleryIndices)
            effective.selectedFormatID = ""
        } else if isBound && !selectedFormatID.isEmpty {
            effective.selectedFormatID = selectedFormatID
            effective.selectedItems = ""
        } else {
            effective.selectedFormatID = ""
            effective.selectedItems = ""
        }
        return try CommandBuilder.buildQuickSaveArguments(url: currentURL, options: effective)
    }
}
