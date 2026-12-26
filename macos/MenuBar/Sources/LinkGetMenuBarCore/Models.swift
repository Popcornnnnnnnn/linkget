import Foundation

public enum QuickSaveMode: String, CaseIterable, Codable, Sendable, Identifiable {
    case auto
    case video
    case photo
    case audio
    case article
    case read
    case sniff

    public var id: String { rawValue }

    public var label: String {
        L10n.modeLabel(self, lang: .en)
    }

    public var symbolName: String {
        switch self {
        case .auto: return "sparkles"
        case .video: return "film"
        case .photo: return "photo.on.rectangle"
        case .audio: return "waveform"
        case .article: return "doc.richtext"
        case .read: return "text.magnifyingglass"
        case .sniff: return "antenna.radiowaves.left.and.right"
        }
    }
}

public enum SaveDestination: String, CaseIterable, Codable, Sendable, Identifiable {
    case photos
    case folder

    public var id: String { rawValue }

    public var label: String {
        L10n.destinationLabel(self, lang: .en)
    }
}

public enum VideoQuality: String, CaseIterable, Codable, Sendable, Identifiable {
    case best
    case uhd4k = "4k"
    case q1440p = "1440p"
    case q1080p = "1080p"
    case q720p = "720p"
    case q480p = "480p"
    case audio

    public var id: String { rawValue }

    public var label: String {
        L10n.qualityLabel(self, lang: .en)
    }
}

public enum VideoCodec: String, CaseIterable, Codable, Sendable, Identifiable {
    case compat
    case size
    case quality
    case h264
    case h265
    case av1
    case vp9

    public var id: String { rawValue }

    public var label: String {
        L10n.codecLabel(self, lang: .en)
    }
}

public enum SubfolderMode: String, CaseIterable, Codable, Sendable, Identifiable {
    case none
    case site
    case siteAuthor = "site-author"

    public var id: String { rawValue }
}

/// Places other parts of the app can open. The first two are the home page, the others the settings page.
public enum WorkspaceSection: Sendable {
    case inbox
    case library
    case accounts
    case settings
}

public enum InboxPicker: String, CaseIterable, Codable, Sendable, Identifiable {
    case pan
    case torrent
    case telegram

    public var id: String { rawValue }
}

public enum TelegramMediaFilter: String, CaseIterable, Codable, Sendable, Identifiable {
    case all
    case video
    case audio
    case document

    public var id: String { rawValue }
}

public enum LibrarySortOrder: String, CaseIterable, Codable, Sendable, Identifiable {
    case newest
    case largest
    case title

    public var id: String { rawValue }
}

public enum DoctorLoadState: String, Codable, Sendable, Equatable {
    case unknown
    case checking
    case ready
    case failed
}

public enum InboxInspectorTab: String, CaseIterable, Codable, Sendable, Identifiable {
    case formats
    case gallery
    case collection

    public var id: String { rawValue }
}

public struct QuickSaveOptions: Equatable, Codable, Sendable {
    public var mode: QuickSaveMode
    public var destination: SaveDestination
    public var folderPath: String
    public var quality: VideoQuality
    public var codec: VideoCodec
    public var subfolder: SubfolderMode
    public var allowHDR: Bool
    public var saveCover: Bool
    public var embedCover: Bool
    public var saveSubs: Bool
    public var subLangs: String
    public var embedSubs: Bool
    public var gif: Bool
    public var danmaku: Bool
    public var gdriveBackup: Bool
    public var proxy: String
    public var selectedItems: String
    public var selectedFormatID: String

    /// Photos cannot hold audio or articles. They go to a folder instead.
    public var savesToPhotos: Bool { destination == .photos && mode != .audio && mode != .article }
    public var otherFolder: String { folderPath.isEmpty ? NSHomeDirectory() + "/Downloads" : folderPath }

    public init(
        mode: QuickSaveMode = .auto,
        destination: SaveDestination = .photos,
        folderPath: String = "",
        quality: VideoQuality = .best,
        codec: VideoCodec = .compat,
        subfolder: SubfolderMode = .none,
        allowHDR: Bool = true,
        saveCover: Bool = false,
        embedCover: Bool = false,
        saveSubs: Bool = false,
        subLangs: String = "zh,orig",
        embedSubs: Bool = false,
        gif: Bool = false,
        danmaku: Bool = false,
        gdriveBackup: Bool = false,
        proxy: String = "",
        selectedItems: String = "",
        selectedFormatID: String = ""
    ) {
        self.mode = mode
        self.destination = destination
        self.folderPath = folderPath
        self.quality = quality
        self.codec = codec
        self.subfolder = subfolder
        self.allowHDR = allowHDR
        self.saveCover = saveCover
        self.embedCover = embedCover
        self.saveSubs = saveSubs
        self.subLangs = subLangs
        self.embedSubs = embedSubs
        self.gif = gif
        self.danmaku = danmaku
        self.gdriveBackup = gdriveBackup
        self.proxy = proxy
        self.selectedItems = selectedItems
        self.selectedFormatID = selectedFormatID
    }
}

public enum TaskStatus: String, Codable, Sendable, Equatable {
    case queued
    case running
    case completed
    case failed
    case cancelled

    public var isTerminal: Bool {
        switch self {
        case .completed, .failed, .cancelled: return true
        case .queued, .running: return false
        }
    }
}

public struct DownloadTaskItem: Identifiable, Equatable, Codable, Sendable {
    public let id: String
    public let url: String
    public var title: String
    public var site: String
    public var mode: QuickSaveMode
    public var status: TaskStatus
    public var progress: Double
    public var speedText: String
    public var etaText: String
    public var sizeText: String
    /// The step the CLI is on while the task runs, such as "Downloading". Not stored.
    public var phase = ""
    public var outputPath: String?
    public var errorMessage: String?
    public var diagnosisCode: String?
    public var replayArguments: [String]
    public var destinationLabel: String
    public var scopeSummary: String
    public var proxyOverride: String
    /// Where audio and articles from this task go when it saves to Photos, which cannot hold them.
    public var otherFolder: String
    public var thumbnailURL: String?
    public let createdAt: Date
    public var updatedAt: Date

    public init(
        id: String = UUID().uuidString,
        url: String,
        title: String,
        site: String,
        mode: QuickSaveMode = .auto,
        status: TaskStatus = .queued,
        progress: Double = 0,
        speedText: String = "",
        etaText: String = "",
        sizeText: String = "",
        outputPath: String? = nil,
        errorMessage: String? = nil,
        diagnosisCode: String? = nil,
        replayArguments: [String] = [],
        destinationLabel: String = "",
        scopeSummary: String = "",
        proxyOverride: String = "",
        otherFolder: String = "",
        thumbnailURL: String? = nil,
        createdAt: Date = Date(),
        updatedAt: Date = Date()
    ) {
        self.id = id
        self.url = url
        self.title = title
        self.site = site
        self.mode = mode
        self.status = status
        self.progress = min(max(progress, 0), 1)
        self.speedText = speedText
        self.etaText = etaText
        self.sizeText = sizeText
        self.outputPath = outputPath
        self.errorMessage = errorMessage
        self.diagnosisCode = diagnosisCode
        self.replayArguments = replayArguments
        self.destinationLabel = destinationLabel
        self.scopeSummary = scopeSummary
        self.proxyOverride = proxyOverride
        self.otherFolder = otherFolder
        self.thumbnailURL = thumbnailURL
        self.createdAt = createdAt
        self.updatedAt = updatedAt
    }

    enum CodingKeys: String, CodingKey {
        case id, url, title, site, mode, status, progress, speedText, etaText, sizeText
        case outputPath, errorMessage, diagnosisCode
        case replayArguments, destinationLabel, scopeSummary, proxyOverride, otherFolder, thumbnailURL
        case createdAt, updatedAt
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        self.id = try c.decode(String.self, forKey: .id)
        self.url = try c.decode(String.self, forKey: .url)
        self.title = try c.decode(String.self, forKey: .title)
        self.site = try c.decode(String.self, forKey: .site)
        self.mode = try c.decodeIfPresent(QuickSaveMode.self, forKey: .mode) ?? .auto
        self.status = try c.decodeIfPresent(TaskStatus.self, forKey: .status) ?? .queued
        self.progress = min(max(try c.decodeIfPresent(Double.self, forKey: .progress) ?? 0, 0), 1)
        self.speedText = try c.decodeIfPresent(String.self, forKey: .speedText) ?? ""
        self.etaText = try c.decodeIfPresent(String.self, forKey: .etaText) ?? ""
        self.sizeText = try c.decodeIfPresent(String.self, forKey: .sizeText) ?? ""
        self.outputPath = try c.decodeIfPresent(String.self, forKey: .outputPath)
        self.errorMessage = try c.decodeIfPresent(String.self, forKey: .errorMessage)
        self.diagnosisCode = try c.decodeIfPresent(String.self, forKey: .diagnosisCode)
        self.replayArguments = try c.decodeIfPresent([String].self, forKey: .replayArguments) ?? []
        self.destinationLabel = try c.decodeIfPresent(String.self, forKey: .destinationLabel) ?? ""
        self.scopeSummary = try c.decodeIfPresent(String.self, forKey: .scopeSummary) ?? ""
        self.proxyOverride = try c.decodeIfPresent(String.self, forKey: .proxyOverride) ?? ""
        self.otherFolder = try c.decodeIfPresent(String.self, forKey: .otherFolder) ?? ""
        self.thumbnailURL = try c.decodeIfPresent(String.self, forKey: .thumbnailURL)
        self.createdAt = try c.decodeIfPresent(Date.self, forKey: .createdAt) ?? Date()
        self.updatedAt = try c.decodeIfPresent(Date.self, forKey: .updatedAt) ?? Date()
    }
}

public struct HistoryEntry: Identifiable, Equatable, Codable, Sendable {
    public let id: String
    public let title: String
    public let site: String
    public let url: String
    public let author: String
    public let mediaType: String
    public let folder: String
    public let status: String
    public let qualitySummary: String
    public let durationSeconds: Double?
    public let filesizeBytes: Int64?
    public let outputPath: String?
    public let createdAt: String
    public let coverPath: String?
    public let previewMarkdown: String?
    public let transcriptSummary: String?

    public init(
        id: String,
        title: String,
        site: String,
        url: String,
        author: String = "",
        mediaType: String = "video",
        folder: String = "",
        status: String = "completed",
        qualitySummary: String = "",
        durationSeconds: Double? = nil,
        filesizeBytes: Int64? = nil,
        outputPath: String? = nil,
        createdAt: String = "",
        coverPath: String? = nil,
        previewMarkdown: String? = nil,
        transcriptSummary: String? = nil
    ) {
        self.id = id
        self.title = title
        self.site = site
        self.url = url
        self.author = author
        self.mediaType = mediaType
        self.folder = folder
        self.status = status
        self.qualitySummary = qualitySummary
        self.durationSeconds = durationSeconds
        self.filesizeBytes = filesizeBytes
        self.outputPath = outputPath
        self.createdAt = createdAt
        self.coverPath = coverPath
        self.previewMarkdown = previewMarkdown
        self.transcriptSummary = transcriptSummary
    }

    /// Photos saves are the only completed media left without a file path (see `parseHistoryJSON`).
    public var isInPhotos: Bool {
        status == "completed" && (outputPath ?? "").isEmpty && ["video", "photo"].contains(mediaType)
    }
}

public struct FormatEntry: Identifiable, Equatable, Codable, Sendable {
    public let id: String
    public let label: String
    public let height: Int?
    public let fps: Int?
    public let vcodec: String?
    public let hdrTag: String?
    public let filesizeBytes: Int64?
    public let isRecommended: Bool

    public init(
        id: String,
        label: String,
        height: Int? = nil,
        fps: Int? = nil,
        vcodec: String? = nil,
        hdrTag: String? = nil,
        filesizeBytes: Int64? = nil,
        isRecommended: Bool = false
    ) {
        self.id = id
        self.label = label
        self.height = height
        self.fps = fps
        self.vcodec = vcodec
        self.hdrTag = hdrTag
        self.filesizeBytes = filesizeBytes
        self.isRecommended = isRecommended
    }
}

public struct GalleryMediaItem: Identifiable, Equatable, Codable, Sendable {
    public let id: String
    public let index: Int
    public let label: String
    public let mediaType: String
    public let dimensions: String
    public let accentHex: String

    public init(
        id: String? = nil,
        index: Int,
        label: String,
        mediaType: String = "photo",
        dimensions: String = "1920×1080",
        accentHex: String = "#5E6AD2"
    ) {
        self.id = id ?? "gallery-\(index)"
        self.index = index
        self.label = label
        self.mediaType = mediaType
        self.dimensions = dimensions
        self.accentHex = accentHex
    }
}

public struct CollectionEpisode: Identifiable, Equatable, Codable, Sendable {
    public let id: String
    public let index: Int
    public let title: String
    public let durationText: String
    public let url: String
    public let isCurrent: Bool

    public init(
        id: String? = nil,
        index: Int,
        title: String,
        durationText: String = "",
        url: String = "",
        isCurrent: Bool = false
    ) {
        self.id = id ?? "ep-\(index)"
        self.index = index
        self.title = title
        self.durationText = durationText
        self.url = url
        self.isCurrent = isCurrent
    }
}

public struct CollectionSummary: Equatable, Codable, Sendable {
    public let title: String
    public let site: String
    public let url: String
    public let currentIndex: Int?
    public let episodes: [CollectionEpisode]

    public init(
        title: String,
        site: String,
        url: String,
        currentIndex: Int? = nil,
        episodes: [CollectionEpisode] = []
    ) {
        self.title = title
        self.site = site
        self.url = url
        self.currentIndex = currentIndex
        self.episodes = episodes
    }
}

public struct InspectSummary: Equatable, Codable, Sendable {
    public let url: String
    public let site: String
    public let title: String
    public let author: String
    public let durationText: String
    public let kind: String
    public let thumbnailURL: String?
    public let probeStatus: String
    public let formats: [FormatEntry]
    public let galleryItems: [GalleryMediaItem]
    public let collection: CollectionSummary?

    public init(
        url: String,
        site: String,
        title: String,
        author: String = "",
        durationText: String = "",
        kind: String = "",
        thumbnailURL: String? = nil,
        probeStatus: String = "",
        formats: [FormatEntry] = [],
        galleryItems: [GalleryMediaItem] = [],
        collection: CollectionSummary? = nil
    ) {
        self.url = url
        self.site = site
        self.title = title
        self.author = author
        self.durationText = durationText
        self.kind = kind
        self.thumbnailURL = thumbnailURL
        self.probeStatus = probeStatus
        self.formats = formats
        self.galleryItems = galleryItems
        self.collection = collection
    }

    public var isCollectionHint: Bool {
        let lowerKind = kind.lowercased()
        let lowerStatus = probeStatus.lowercased()
        return lowerKind == "collection"
            || lowerKind == "playlist"
            || lowerStatus == "rejected_collection"
    }

    public func shouldFetchCollection(forURL rawURL: String) -> Bool {
        if collection != nil { return false }
        if isCollectionHint { return true }
        return Self.urlSuggestsCollection(rawURL)
    }

    public static func urlSuggestsCollection(_ rawURL: String) -> Bool {
        let lower = rawURL.lowercased()
        guard let components = URLComponents(string: rawURL) else {
            return lower.contains("list=") || lower.contains("?p=") || lower.contains("&p=")
        }
        let host = (components.host ?? "").lowercased()
        let path = components.path.lowercased()
        let queryNames = Set((components.queryItems ?? []).map { $0.name.lowercased() })
        if host.contains("bilibili.com") && (queryNames.contains("p") || path.contains("/lists/") || host.hasPrefix("space.")) {
            return true
        }
        if (host.contains("youtube.com") || host.contains("youtu.be")) && (queryNames.contains("list") || path.contains("/playlist")) {
            return true
        }
        if path.contains("/playlist") || path.contains("/collection") {
            return true
        }
        return false
    }

    public func mergingCollection(_ newCollection: CollectionSummary) -> InspectSummary {
        let mergedTitle = (title.isEmpty || title == url) ? newCollection.title : title
        let mergedSite = site.isEmpty ? newCollection.site : site
        return InspectSummary(
            url: url.isEmpty ? newCollection.url : url,
            site: mergedSite,
            title: mergedTitle,
            author: author,
            durationText: durationText,
            kind: kind.isEmpty ? "collection" : kind,
            thumbnailURL: thumbnailURL,
            probeStatus: probeStatus,
            formats: formats,
            galleryItems: galleryItems,
            collection: newCollection
        )
    }
}

public struct CloudFileEntry: Identifiable, Equatable, Codable, Sendable {
    public let id: String
    public let index: Int
    public let selectIndex: Int?
    public let name: String
    public let path: String
    public let isDir: Bool
    public let sizeBytes: Int64
    public let modifiedAt: String

    public var isSelectable: Bool {
        guard !isDir, let selIdx = selectIndex else { return false }
        return selIdx > 0
    }

    public init(
        id: String? = nil,
        index: Int,
        selectIndex: Int? = nil,
        name: String,
        path: String,
        isDir: Bool = false,
        sizeBytes: Int64 = 0,
        modifiedAt: String = ""
    ) {
        self.id = id ?? "cf-\(index)-\(path)"
        self.index = index
        if isDir {
            self.selectIndex = nil
        } else if let explicit = selectIndex, explicit > 0 {
            self.selectIndex = explicit
        } else {
            self.selectIndex = nil
        }
        self.name = name
        self.path = path
        self.isDir = isDir
        self.sizeBytes = sizeBytes
        self.modifiedAt = modifiedAt
    }

    enum CodingKeys: String, CodingKey {
        case id, index, selectIndex, name, path, isDir, sizeBytes, modifiedAt
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        let decodedIndex = try c.decode(Int.self, forKey: .index)
        let decodedPath = try c.decode(String.self, forKey: .path)
        let decodedIsDir = try c.decodeIfPresent(Bool.self, forKey: .isDir) ?? false
        let decodedSelect = try c.decodeIfPresent(Int.self, forKey: .selectIndex)
        self.id = try c.decodeIfPresent(String.self, forKey: .id) ?? "cf-\(decodedIndex)-\(decodedPath)"
        self.index = decodedIndex
        if decodedIsDir {
            self.selectIndex = nil
        } else if let explicit = decodedSelect, explicit > 0 {
            self.selectIndex = explicit
        } else {
            self.selectIndex = nil
        }
        self.name = try c.decode(String.self, forKey: .name)
        self.path = decodedPath
        self.isDir = decodedIsDir
        self.sizeBytes = try c.decodeIfPresent(Int64.self, forKey: .sizeBytes) ?? 0
        self.modifiedAt = try c.decodeIfPresent(String.self, forKey: .modifiedAt) ?? ""
    }
}

public struct CloudTreeResult: Equatable, Codable, Sendable {
    public let provider: String
    public let shareTitle: String
    public let shareURL: String
    public let passcode: String
    public let files: [CloudFileEntry]

    public var selectableIndices: Set<Int> {
        Set(files.compactMap { $0.isSelectable ? $0.selectIndex : nil })
    }

    /// Most shares have no title of their own, so they go by the names of their files.
    public func displayTitle(lang: ResolvedLanguage) -> String {
        shareTitle.isEmpty ? Self.title(of: files, lang: lang) : shareTitle
    }

    public func saveTitle(for selection: Set<Int>, lang: ResolvedLanguage) -> String {
        Self.title(of: files.filter { $0.selectIndex.map(selection.contains) ?? false }, lang: lang)
    }

    private static func title(of files: [CloudFileEntry], lang: ResolvedLanguage) -> String {
        let names = files.map(\.name)
        guard let first = names.first else { return "" }
        if names.count == 1 { return first }
        return lang.isChinese ? "\(first) 等 \(names.count) 个文件" : "\(first) and \(names.count - 1) more"
    }

    public func visibleFiles(query: String, expanded: Set<String>) -> [CloudFileEntry] {
        let keyword = query.trimmingCharacters(in: .whitespacesAndNewlines)
        if !keyword.isEmpty {
            return files.filter { $0.name.localizedCaseInsensitiveContains(keyword) || $0.path.localizedCaseInsensitiveContains(keyword) }
        }
        let closed = Set(files.filter { $0.isDir && !expanded.contains($0.path) }.map { $0.path.trimmingCharacters(in: CharacterSet(charactersIn: "/")) })
        return files.filter { file in
            var parent = ""
            for part in file.path.split(separator: "/").dropLast() {
                parent += (parent.isEmpty ? "" : "/") + part
                if closed.contains(parent) { return false }
            }
            return true
        }
    }

    public static func togglingSelection(_ file: CloudFileEntry, in current: Set<Int>) -> Set<Int> {
        guard file.isSelectable, let selIdx = file.selectIndex else { return current }
        var updated = current
        if updated.contains(selIdx) {
            updated.remove(selIdx)
        } else {
            updated.insert(selIdx)
        }
        return updated
    }

    public init(
        provider: String,
        shareTitle: String,
        shareURL: String,
        passcode: String = "",
        files: [CloudFileEntry] = []
    ) {
        self.provider = provider
        self.shareTitle = shareTitle
        self.shareURL = shareURL
        self.passcode = passcode
        self.files = files
    }
}

public struct TorrentFileEntry: Identifiable, Equatable, Codable, Sendable {
    public let id: String
    public let index: Int
    public let selectIndex: Int?
    public let path: String
    public let sizeBytes: Int64

    public init(id: String? = nil, index: Int, selectIndex: Int? = nil, path: String, sizeBytes: Int64) {
        self.id = id ?? "tf-\(index)-\(path)"
        self.index = index
        if let explicit = selectIndex, explicit > 0 {
            self.selectIndex = explicit
        } else {
            self.selectIndex = index > 0 ? index : 1
        }
        self.path = path
        self.sizeBytes = sizeBytes
    }

    enum CodingKeys: String, CodingKey {
        case id, index, selectIndex, path, sizeBytes
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        let decodedIndex = try c.decode(Int.self, forKey: .index)
        let decodedPath = try c.decode(String.self, forKey: .path)
        let decodedSelect = try c.decodeIfPresent(Int.self, forKey: .selectIndex)
        self.id = try c.decodeIfPresent(String.self, forKey: .id) ?? "tf-\(decodedIndex)-\(decodedPath)"
        self.index = decodedIndex
        if let explicit = decodedSelect, explicit > 0 {
            self.selectIndex = explicit
        } else {
            self.selectIndex = decodedIndex > 0 ? decodedIndex : 1
        }
        self.path = decodedPath
        self.sizeBytes = try c.decodeIfPresent(Int64.self, forKey: .sizeBytes) ?? 0
    }
}

public struct TorrentInspectResult: Equatable, Codable, Sendable {
    public let name: String
    public let infoHash: String
    public let isPrivate: Bool
    public let noSeedEnforced: Bool
    public let totalBytes: Int64
    public let files: [TorrentFileEntry]

    public init(
        name: String,
        infoHash: String,
        isPrivate: Bool = false,
        noSeedEnforced: Bool = true,
        totalBytes: Int64 = 0,
        files: [TorrentFileEntry] = []
    ) {
        self.name = name
        self.infoHash = infoHash
        self.isPrivate = isPrivate
        self.noSeedEnforced = noSeedEnforced
        self.totalBytes = totalBytes
        self.files = files
    }
}

public struct TelegramMediaItem: Identifiable, Equatable, Codable, Sendable {
    public let id: String
    public let index: Int
    public let fileName: String
    public let kind: String
    public let sizeBytes: Int64
    public let durationText: String
    public let caption: String
    public let dateText: String

    public init(
        id: String? = nil,
        index: Int,
        fileName: String,
        kind: String,
        sizeBytes: Int64,
        durationText: String = "",
        caption: String = "",
        dateText: String = ""
    ) {
        self.id = id ?? "tg-\(index)"
        self.index = index
        self.fileName = fileName
        self.kind = kind
        self.sizeBytes = sizeBytes
        self.durationText = durationText
        self.caption = caption
        self.dateText = dateText
    }
}

public struct TelegramScanResult: Equatable, Codable, Sendable {
    public let dialogTitle: String
    public let dialogKind: String
    public let privateDMRefused: Bool
    public let items: [TelegramMediaItem]

    public init(
        dialogTitle: String,
        dialogKind: String = "channel",
        privateDMRefused: Bool = true,
        items: [TelegramMediaItem] = []
    ) {
        self.dialogTitle = dialogTitle
        self.dialogKind = dialogKind
        self.privateDMRefused = privateDMRefused
        self.items = items
    }
}

public enum PlatformAuthKind: String, Codable, Sendable, Equatable {
    /// Signs in on the site itself, in a separate browser window.
    case browserSignIn
    case weixinZeroF12
    case qrLogin
    case accountSignIn
    case noLoginNeeded
    case telegramDual
    case gdriveWizard
}

/// The user's own browser, whose site logins LinkGet can use. Safari and Firefox are not supported.
public enum SignInBrowser: String, CaseIterable, Sendable {
    case chrome, edge, brave

    public var bundleID: String {
        switch self {
        case .chrome: return "com.google.Chrome"
        case .edge: return "com.microsoft.edgemac"
        case .brave: return "com.brave.Browser"
        }
    }

    public var name: String { rawValue.capitalized }

    /// The default browser if it is supported, otherwise the first one installed.
    public static func preferred(defaultBundleID: String?, isInstalled: (SignInBrowser) -> Bool) -> SignInBrowser? {
        allCases.first { $0.bundleID.caseInsensitiveCompare(defaultBundleID ?? "") == .orderedSame } ?? allCases.first(where: isInstalled)
    }
}

public enum PlatformCategory: String, CaseIterable, Codable, Sendable, Identifiable {
    case content
    case cloudDrive
    case cloudBackup

    public var id: String { rawValue }
}

public enum AccountConnectionState: String, Codable, Sendable, Equatable {
    case connected
    case expired
    case disconnected
    case needsSetup
}

/// What the site said when LinkGet last asked about a saved sign-in.
public enum AccountCheck: Equatable, Codable, Sendable {
    case confirmed(Date)
    case unconfirmed
}

public struct PlatformAccountStatus: Identifiable, Equatable, Codable, Sendable {
    public let id: String
    public let key: String
    public let nameZH: String
    public let nameEN: String
    public let symbolName: String
    public let category: PlatformCategory
    public let authKind: PlatformAuthKind
    public var state: AccountConnectionState
    public var accountLabel: String
    public var check: AccountCheck?
    public var detailZH: String
    public var detailEN: String
    public var encryptedAtRest: Bool

    public init(
        key: String,
        nameZH: String,
        nameEN: String,
        symbolName: String,
        category: PlatformCategory = .content,
        authKind: PlatformAuthKind,
        state: AccountConnectionState = .disconnected,
        accountLabel: String = "",
        detailZH: String = "",
        detailEN: String = "",
        encryptedAtRest: Bool = true
    ) {
        self.id = key
        self.key = key
        self.nameZH = nameZH
        self.nameEN = nameEN
        self.symbolName = symbolName
        self.category = category
        self.authKind = authKind
        self.state = state
        self.accountLabel = accountLabel
        self.detailZH = detailZH
        self.detailEN = detailEN
        self.encryptedAtRest = encryptedAtRest
    }

    public func displayName(lang: ResolvedLanguage) -> String {
        lang.isChinese ? nameZH : nameEN
    }

    public func detail(lang: ResolvedLanguage) -> String {
        lang.isChinese ? detailZH : detailEN
    }

    /// The account that opens this link, if LinkGet can sign in to its site.
    public static func key(forURL raw: String) -> String? {
        guard let host = URLComponents(string: raw.contains("://") ? raw : "https://" + raw)?.host?.lowercased() else { return nil }
        let hosts = [
            "instagram": ["instagram.com"], "x": ["x.com", "twitter.com"], "youtube": ["youtube.com", "youtu.be"],
            "xiaohongshu": ["xiaohongshu.com", "xhslink.com", "xhslink.cn"], "douyin": ["douyin.com", "iesdouyin.com"],
            "weibo": ["weibo.com", "weibo.cn", "t.cn"], "tiktok": ["tiktok.com", "tiktokv.com"], "pixiv": ["pixiv.net"],
            "bilibili": ["bilibili.com", "b23.tv"], "weixin": ["weixin.qq.com"],
            "baidu": ["pan.baidu.com"], "quark": ["pan.quark.cn"], "gdrive": ["drive.google.com"],
            "pan123": ["123pan.com", "123684.com", "123865.com"],
            "pikpak": ["mypikpak.com"], "telegram": ["t.me", "telegram.me"],
        ]
        return hosts.first { $0.value.contains { host == $0 || host.hasSuffix("." + $0) } }?.key
    }

    /// Best-known first: mainland China, then the rest of the world.
    private static let pageOrder = [
        "douyin", "weixin", "bilibili", "xiaohongshu", "weibo", "baidu", "quark", "pan123",
        "youtube", "instagram", "x", "tiktok", "telegram", "gdrive",
    ]

    /// The accounts page. `others` are the less common services, which stay in a menu until used.
    public static func accountsPage(_ accounts: [PlatformAccountStatus]) -> (rows: [PlatformAccountStatus], others: [PlatformAccountStatus]) {
        let common = pageOrder.compactMap { key in accounts.first { $0.key == key } }
        let rest = accounts.filter { !pageOrder.contains($0.key) }
        let isUsed = { (account: PlatformAccountStatus) in
            account.authKind != .noLoginNeeded && (account.state == .connected || account.state == .expired)
        }
        return (common + rest.filter(isUsed), rest.filter { !isUsed($0) })
    }

    private static let browserSites: [PlatformAccountStatus] = [
        ("instagram", "Instagram", "Instagram", "camera"), ("x", "X", "X", "at"),
        ("youtube", "YouTube", "YouTube", "play.rectangle"), ("xiaohongshu", "小红书", "Xiaohongshu", "book.closed"),
        ("douyin", "抖音", "Douyin", "music.note"), ("weibo", "微博", "Weibo", "bubble.left"),
        ("tiktok", "TikTok", "TikTok", "music.note.tv"), ("pixiv", "Pixiv", "Pixiv", "paintbrush"),
    ].map { PlatformAccountStatus(key: $0.0, nameZH: $0.1, nameEN: $0.2, symbolName: $0.3, authKind: .browserSignIn) }

    public static func defaultCatalog() -> [PlatformAccountStatus] {
        browserSites + [
            PlatformAccountStatus(
                key: "weixin",
                nameZH: "视频号",
                nameEN: "WeChat Channels",
                symbolName: "play.rectangle.on.rectangle",
                category: .content,
                authKind: .weixinZeroF12,
                state: .disconnected,
                detailZH: "微信扫码一次即可保存视频号",
                detailEN: "One-time WeChat QR scan for Channels"
            ),
            PlatformAccountStatus(
                key: "bilibili",
                nameZH: "B站",
                nameEN: "Bilibili",
                symbolName: "tv",
                category: .content,
                authKind: .qrLogin,
                state: .disconnected,
                detailZH: "解锁 4K HDR、杜比音频与大会员",
                detailEN: "Unlock 4K HDR, Dolby Audio & VIP"
            ),
            PlatformAccountStatus(
                key: "telegram",
                nameZH: "Telegram",
                nameEN: "Telegram",
                symbolName: "paperplane",
                category: .content,
                authKind: .telegramDual,
                state: .needsSetup,
                detailZH: "只读频道、群组与收藏夹，不读私聊",
                detailEN: "Read-only channels, groups & Saved"
            ),
            PlatformAccountStatus(
                key: "baidu",
                nameZH: "百度网盘",
                nameEN: "Baidu Pan",
                symbolName: "cloud",
                category: .cloudDrive,
                authKind: .qrLogin,
                state: .disconnected,
                detailZH: "浏览分享目录并高速下载文件",
                detailEN: "Browse shared folders & download"
            ),
            PlatformAccountStatus(
                key: "quark",
                nameZH: "夸克网盘",
                nameEN: "Quark Pan",
                symbolName: "sparkles.rectangle.stack",
                category: .cloudDrive,
                authKind: .qrLogin,
                state: .disconnected,
                detailZH: "扫码后可浏览和下载分享文件",
                detailEN: "Scan to browse shared files"
            ),
            PlatformAccountStatus(
                key: "pan123",
                nameZH: "123云盘",
                nameEN: "123Pan",
                symbolName: "folder",
                category: .cloudDrive,
                authKind: .qrLogin,
                state: .disconnected,
                detailZH: "123云盘分享链接直连下载",
                detailEN: "Direct downloads for 123Pan shares"
            ),
            PlatformAccountStatus(
                key: "pikpak",
                nameZH: "PikPak",
                nameEN: "PikPak",
                symbolName: "bolt.horizontal.circle",
                category: .cloudDrive,
                authKind: .accountSignIn,
                state: .disconnected,
                detailZH: "账号登录浏览海外云盘分享",
                detailEN: "Account sign-in for cloud shares"
            ),
            PlatformAccountStatus(
                key: "mega",
                nameZH: "Mega",
                nameEN: "Mega",
                symbolName: "lock.icloud",
                category: .cloudDrive,
                authKind: .noLoginNeeded,
                state: .connected,
                accountLabel: "",
                detailZH: "公开加密分享免登录即可保存",
                detailEN: "Public links work without sign-in",
                encryptedAtRest: false
            ),
            PlatformAccountStatus(
                key: "gdrive",
                nameZH: "Google Drive",
                nameEN: "Google Drive",
                symbolName: "externaldrive",
                category: .cloudBackup,
                authKind: .gdriveWizard,
                state: .needsSetup,
                detailZH: "仅授权专属备份目录，自动同步",
                detailEN: "Dedicated backup folder with sync"
            ),
        ]
    }
}

public enum QRPollingPhase: String, Codable, Sendable, Equatable {
    case loading
    case waiting
    case scanned
    case confirmed
    case expired
    case failed
}

public struct QRLoginSessionState: Equatable, Codable, Sendable {
    public let platformKey: String
    public let platformTitle: String
    public let qrPayloadURL: String
    public let qrIsImage: Bool
    public let sessionID: String
    public let userCode: String
    public var phase: QRPollingPhase
    public var remainingSeconds: Int
    public var accountLabel: String
    public var errorMessage: String

    public init(
        platformKey: String,
        platformTitle: String,
        qrPayloadURL: String,
        qrIsImage: Bool = false,
        sessionID: String = "",
        userCode: String = "",
        phase: QRPollingPhase = .loading,
        remainingSeconds: Int = 180,
        accountLabel: String = "",
        errorMessage: String = ""
    ) {
        self.platformKey = platformKey
        self.platformTitle = platformTitle
        self.qrPayloadURL = qrPayloadURL
        self.qrIsImage = qrIsImage
        self.sessionID = sessionID
        self.userCode = userCode
        self.phase = phase
        self.remainingSeconds = max(0, remainingSeconds)
        self.accountLabel = accountLabel
        self.errorMessage = errorMessage
    }

    enum CodingKeys: String, CodingKey {
        case platformKey, platformTitle, qrPayloadURL, qrIsImage, sessionID, userCode
        case phase, remainingSeconds, accountLabel, errorMessage
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        self.platformKey = try c.decode(String.self, forKey: .platformKey)
        self.platformTitle = try c.decode(String.self, forKey: .platformTitle)
        self.qrPayloadURL = try c.decode(String.self, forKey: .qrPayloadURL)
        self.qrIsImage = try c.decodeIfPresent(Bool.self, forKey: .qrIsImage) ?? false
        self.sessionID = try c.decodeIfPresent(String.self, forKey: .sessionID) ?? ""
        self.userCode = try c.decodeIfPresent(String.self, forKey: .userCode) ?? ""
        self.phase = try c.decodeIfPresent(QRPollingPhase.self, forKey: .phase) ?? .loading
        self.remainingSeconds = max(0, try c.decodeIfPresent(Int.self, forKey: .remainingSeconds) ?? 180)
        self.accountLabel = try c.decodeIfPresent(String.self, forKey: .accountLabel) ?? ""
        self.errorMessage = try c.decodeIfPresent(String.self, forKey: .errorMessage) ?? ""
    }

    public var hasValidPayload: Bool {
        let trimmed = qrPayloadURL.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty, !trimmed.contains("linkget.local") else { return false }
        if qrIsImage {
            let lower = trimmed.lowercased()
            return lower.hasPrefix("https://") || lower.hasPrefix("http://")
        }
        return trimmed.contains("://")
    }

    public var formattedCountdown: String {
        let m = remainingSeconds / 60
        let s = remainingSeconds % 60
        return String(format: "%d:%02d", m, s)
    }
}

public struct DoctorCheck: Identifiable, Equatable, Codable, Sendable {
    public let id: String
    public let name: String
    public let ok: Bool
    public let detail: String

    public init(id: String? = nil, name: String, ok: Bool, detail: String = "") {
        self.id = id ?? name
        self.name = name
        self.ok = ok
        self.detail = detail
    }
}

public struct DoctorStatus: Equatable, Codable, Sendable {
    public let healthy: Bool
    public let version: String
    public let proxyURL: String
    public let checks: [DoctorCheck]

    public init(healthy: Bool, version: String = "", proxyURL: String = "", checks: [DoctorCheck] = []) {
        self.healthy = healthy
        self.version = version
        self.proxyURL = proxyURL
        self.checks = checks
    }
}

public struct QrPayloadItem: Identifiable, Equatable, Codable, Sendable {
    public let id: String
    public let rawText: String
    public let kind: String
    public let url: String?
    public let passcode: String?
    public let supported: Bool

    public init(
        id: String = UUID().uuidString,
        rawText: String,
        kind: String,
        url: String? = nil,
        passcode: String? = nil,
        supported: Bool = true
    ) {
        self.id = id
        self.rawText = rawText
        self.kind = kind
        self.url = url
        self.passcode = passcode
        self.supported = supported
    }
}

public struct QrScanResult: Equatable, Codable, Sendable {
    public let payloads: [QrPayloadItem]
    public let message: String

    public init(payloads: [QrPayloadItem], message: String = "") {
        self.payloads = payloads
        self.message = message
    }
}

public struct ProgressUpdate: Equatable, Sendable {
    public let progress: Double?
    public let speedText: String?
    public let etaText: String?
    public let sizeText: String?
    public let phase: String?
    public let status: TaskStatus?

    public init(
        progress: Double? = nil,
        speedText: String? = nil,
        etaText: String? = nil,
        sizeText: String? = nil,
        phase: String? = nil,
        status: TaskStatus? = nil
    ) {
        self.progress = progress
        self.speedText = speedText
        self.etaText = etaText
        self.sizeText = sizeText
        self.phase = phase
        self.status = status
    }
}

public struct HotkeyConfig: Equatable, Hashable, Codable, Sendable, Identifiable {
    public var id: String { "\(keyCode)-\(modifiers)" }
    public let keyCode: UInt32
    public let modifiers: UInt32
    public let displayLabel: String

    // Carbon modifier masks: cmdKey = 256, shiftKey = 512, optionKey = 2048, controlKey = 4096
    public static let defaultOptionCommandL = HotkeyConfig(keyCode: 37, modifiers: 2048 | 256, displayLabel: "⌥⌘L")
    public static let controlOptionL = HotkeyConfig(keyCode: 37, modifiers: 4096 | 2048, displayLabel: "⌃⌥L")
    public static let shiftCommandL = HotkeyConfig(keyCode: 37, modifiers: 512 | 256, displayLabel: "⇧⌘L")

    public static let presets: [HotkeyConfig] = [
        .defaultOptionCommandL,
        .controlOptionL,
        .shiftCommandL,
    ]

    public init(keyCode: UInt32, modifiers: UInt32, displayLabel: String) {
        self.keyCode = keyCode
        self.modifiers = modifiers
        self.displayLabel = displayLabel
    }
}

public struct MenuBarSettings: Equatable, Codable, Sendable {
    public var cliPathOverride: String
    public var clipboardWatchEnabled: Bool
    public var hotkeyEnabled: Bool
    public var hotkey: HotkeyConfig
    public var proxyOverride: String
    public var notificationsEnabled: Bool
    public var completionSoundEnabled: Bool
    public var soundName: String
    public var defaultDestination: SaveDestination
    public var defaultFolderPath: String
    public var defaultSubfolder: SubfolderMode
    public var defaultQuality: VideoQuality
    public var language: AppLanguage
    public var theme: AppThemeMode
    public var launchAtLogin: Bool
    public var hasCompletedOnboarding: Bool

    public init(
        cliPathOverride: String = "",
        clipboardWatchEnabled: Bool = true,
        hotkeyEnabled: Bool = true,
        hotkey: HotkeyConfig = .defaultOptionCommandL,
        proxyOverride: String = "",
        notificationsEnabled: Bool = true,
        completionSoundEnabled: Bool = true,
        soundName: String = "Glass",
        defaultDestination: SaveDestination = .photos,
        defaultFolderPath: String = "",
        defaultSubfolder: SubfolderMode = .none,
        defaultQuality: VideoQuality = .best,
        language: AppLanguage = .system,
        theme: AppThemeMode = .system,
        launchAtLogin: Bool = false,
        hasCompletedOnboarding: Bool = false
    ) {
        self.cliPathOverride = cliPathOverride
        self.clipboardWatchEnabled = clipboardWatchEnabled
        self.hotkeyEnabled = hotkeyEnabled
        self.hotkey = hotkey
        self.proxyOverride = proxyOverride
        self.notificationsEnabled = notificationsEnabled
        self.completionSoundEnabled = completionSoundEnabled
        self.soundName = soundName
        self.defaultDestination = defaultDestination
        self.defaultFolderPath = defaultFolderPath
        self.defaultSubfolder = defaultSubfolder
        self.defaultQuality = defaultQuality
        self.language = language
        self.theme = theme
        self.launchAtLogin = launchAtLogin
        self.hasCompletedOnboarding = hasCompletedOnboarding
    }

    enum CodingKeys: String, CodingKey {
        case cliPathOverride, clipboardWatchEnabled, hotkeyEnabled, hotkey
        case proxyOverride, notificationsEnabled, completionSoundEnabled, soundName
        case defaultDestination, defaultFolderPath, defaultSubfolder, defaultQuality
        case language, theme, launchAtLogin, hasCompletedOnboarding
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        self.cliPathOverride = try c.decodeIfPresent(String.self, forKey: .cliPathOverride) ?? ""
        self.clipboardWatchEnabled = try c.decodeIfPresent(Bool.self, forKey: .clipboardWatchEnabled) ?? true
        self.hotkeyEnabled = try c.decodeIfPresent(Bool.self, forKey: .hotkeyEnabled) ?? true
        self.hotkey = try c.decodeIfPresent(HotkeyConfig.self, forKey: .hotkey) ?? .defaultOptionCommandL
        self.proxyOverride = try c.decodeIfPresent(String.self, forKey: .proxyOverride) ?? ""
        self.notificationsEnabled = try c.decodeIfPresent(Bool.self, forKey: .notificationsEnabled) ?? true
        self.completionSoundEnabled = try c.decodeIfPresent(Bool.self, forKey: .completionSoundEnabled) ?? true
        self.soundName = try c.decodeIfPresent(String.self, forKey: .soundName) ?? "Glass"
        self.defaultDestination = try c.decodeIfPresent(SaveDestination.self, forKey: .defaultDestination) ?? .photos
        self.defaultFolderPath = try c.decodeIfPresent(String.self, forKey: .defaultFolderPath) ?? ""
        self.defaultSubfolder = try c.decodeIfPresent(SubfolderMode.self, forKey: .defaultSubfolder) ?? .none
        self.defaultQuality = try c.decodeIfPresent(VideoQuality.self, forKey: .defaultQuality) ?? .best
        self.language = try c.decodeIfPresent(AppLanguage.self, forKey: .language) ?? .system
        self.theme = try c.decodeIfPresent(AppThemeMode.self, forKey: .theme) ?? .system
        self.launchAtLogin = try c.decodeIfPresent(Bool.self, forKey: .launchAtLogin) ?? false
        self.hasCompletedOnboarding = try c.decodeIfPresent(Bool.self, forKey: .hasCompletedOnboarding) ?? false
    }
}

public struct CloudSyncDevice: Identifiable, Equatable, Sendable {
    public let deviceID: String
    public let deviceName: String
    public let updatedAt: String?
    public let cliVersion: String?
    public var id: String { deviceID }

    public init(deviceID: String, deviceName: String, updatedAt: String? = nil, cliVersion: String? = nil) {
        self.deviceID = deviceID
        self.deviceName = deviceName
        self.updatedAt = updatedAt
        self.cliVersion = cliVersion
    }
}

public struct CloudSyncStatus: Equatable, Sendable {
    public let enabled: Bool
    public let syncDir: String
    public let icloudDriveAvailable: Bool
    public let deviceName: String
    public let syncLibrary: Bool
    public let syncPreferences: Bool
    public let syncAccounts: Bool
    public let accountKeyConfigured: Bool
    public let vaultInitialized: Bool
    public let lastSyncAt: String?
    public let devicesCount: Int
    public let devices: [CloudSyncDevice]
    public let warnings: [String]

    public init(
        enabled: Bool,
        syncDir: String,
        icloudDriveAvailable: Bool,
        deviceName: String,
        syncLibrary: Bool,
        syncPreferences: Bool,
        syncAccounts: Bool,
        accountKeyConfigured: Bool,
        vaultInitialized: Bool,
        lastSyncAt: String?,
        devicesCount: Int,
        devices: [CloudSyncDevice] = [],
        warnings: [String] = []
    ) {
        self.enabled = enabled
        self.syncDir = syncDir
        self.icloudDriveAvailable = icloudDriveAvailable
        self.deviceName = deviceName
        self.syncLibrary = syncLibrary
        self.syncPreferences = syncPreferences
        self.syncAccounts = syncAccounts
        self.accountKeyConfigured = accountKeyConfigured
        self.vaultInitialized = vaultInitialized
        self.lastSyncAt = lastSyncAt
        self.devicesCount = devicesCount
        self.devices = devices
        self.warnings = warnings
    }
}

public struct UpgradeCheckStatus: Equatable, Sendable {
    public let currentCLI: String
    public let latestVersion: String
    public let updateAvailable: Bool
    public let appInstalled: Bool
    public let appVersion: String?
    public let appCommit: String?
    public let appUpdateAvailable: Bool
    public let appVersionDrift: Bool
    public let installDrift: Bool
    public let installMethod: String
    public let releaseURL: String

    public init(
        currentCLI: String,
        latestVersion: String,
        updateAvailable: Bool,
        appInstalled: Bool,
        appVersion: String?,
        appCommit: String?,
        appUpdateAvailable: Bool,
        appVersionDrift: Bool,
        installDrift: Bool,
        installMethod: String,
        releaseURL: String
    ) {
        self.currentCLI = currentCLI
        self.latestVersion = latestVersion
        self.updateAvailable = updateAvailable
        self.appInstalled = appInstalled
        self.appVersion = appVersion
        self.appCommit = appCommit
        self.appUpdateAvailable = appUpdateAvailable
        self.appVersionDrift = appVersionDrift
        self.installDrift = installDrift
        self.installMethod = installMethod
        self.releaseURL = releaseURL
    }

    public var needsAttention: Bool {
        updateAvailable || appUpdateAvailable || appVersionDrift || installDrift
    }
}

public enum ByteFormatting {
    public static func formatBytes(_ bytes: Int64) -> String {
        guard bytes > 0 else { return "0 B" }
        let units = ["B", "KB", "MB", "GB", "TB"]
        var value = Double(bytes)
        var idx = 0
        while value >= 1024 && idx < units.count - 1 {
            value /= 1024
            idx += 1
        }
        return idx == 0 ? "\(bytes) B" : String(format: "%.1f %@", value, units[idx])
    }

    public static func formatDuration(_ seconds: Double?) -> String {
        guard let seconds, seconds > 0 else { return "--:--" }
        let total = Int(seconds.rounded())
        let h = total / 3600
        let m = (total % 3600) / 60
        let s = total % 60
        if h > 0 {
            return String(format: "%d:%02d:%02d", h, m, s)
        }
        return String(format: "%02d:%02d", m, s)
    }

    /// What a running task is doing while there are no download numbers to show.
    public static func activity(_ phase: String, lang: ResolvedLanguage) -> String {
        let zh = lang.isChinese
        switch phase {
        case "Downloading": return zh ? "正在下载…" : "Downloading…"
        case "Verifying": return zh ? "正在核对文件…" : "Verifying…"
        case "Saving", "Importing": return zh ? "正在存入…" : "Saving…"
        case "Preparing": return zh ? "正在准备…" : "Preparing…"
        case "Preparing audio", "Clipping", "Clipping (frame-accurate)", "Pairing Live Photos": return zh ? "正在处理…" : "Processing…"
        default: return zh ? "正在读取…" : "Reading…"
        }
    }

    /// "00:09" from the downloader reads as "剩 9 秒".
    public static func remaining(_ clock: String, lang: ResolvedLanguage) -> String {
        let parts = clock.split(separator: ":").map { Int($0) }
        guard !parts.isEmpty, parts.count <= 3, !parts.contains(nil) else { return "" }
        let seconds = parts.reduce(0) { $0 * 60 + ($1 ?? 0) }
        let zh = lang.isChinese
        if seconds < 60 { return zh ? "剩 \(seconds) 秒" : "\(seconds) s left" }
        let minutes = (seconds + 30) / 60
        if minutes < 60 { return zh ? "剩 \(minutes) 分钟" : "\(minutes) min left" }
        return zh ? "剩 \(minutes / 60) 小时 \(minutes % 60) 分" : "\(minutes / 60) h \(minutes % 60) min left"
    }

    public static func compactIndexRange(_ indices: Set<Int>) -> String {
        let sorted = indices.filter { $0 > 0 }.sorted()
        guard !sorted.isEmpty else { return "" }
        var parts: [String] = []
        var start = sorted[0]
        var prev = sorted[0]
        for current in sorted.dropFirst() {
            if current == prev + 1 {
                prev = current
            } else {
                parts.append(start == prev ? "\(start)" : "\(start)-\(prev)")
                start = current
                prev = current
            }
        }
        parts.append(start == prev ? "\(start)" : "\(start)-\(prev)")
        return parts.joined(separator: ",")
    }
}

/// Turns the CLI's quality evidence ("1920×1080 · h264 · 25 fps · 2.83 Mbps · audio") into a caption.
public enum QualityFormatting {
    public static func caption(_ raw: String, detailed: Bool, lang: ResolvedLanguage) -> String {
        let groups = raw.components(separatedBy: "; ").filter { !$0.isEmpty && $0 != "No media" }
        let counted = groups.map(splitCount)
        let total = counted.reduce(0) { $0 + $1.count }
        if total > 1 { return lang.isChinese ? "\(total) 个文件" : "\(total) files" }
        guard let parts = counted.first?.parts, let first = parts.first else { return "" }

        let isVideo = parts.contains { $0.hasSuffix(" fps") || $0 == "audio" || $0 == "no audio" }
        var visible: [String] = []
        if let size = dimensions(first) {
            visible.append(isVideo ? resolution(size) : first)
        } else if first != "Dimensions unavailable" {
            visible.append(codecName(first))
        }
        for part in parts.dropFirst() {
            if part == "audio" || part.hasSuffix(" Mbps") { continue }
            if part == "no audio" {
                if detailed { visible.append(lang.isChinese ? "无声" : "No audio") }
            } else if detailed || part.contains(":") {
                visible.append(codecName(part))
            }
        }
        return visible.joined(separator: " · ")
    }

    private static func splitCount(_ group: String) -> (parts: [String], count: Int) {
        var text = group
        var count = 1
        if let range = group.range(of: #" \(\d+ files\)$"#, options: .regularExpression) {
            count = Int(group[range].filter(\.isNumber)) ?? 1
            text = String(group[..<range.lowerBound])
        }
        return (text.components(separatedBy: " · "), count)
    }

    private static func dimensions(_ text: String) -> (width: Int, height: Int)? {
        let sides = text.split(separator: "×").map { Int($0) }
        guard sides.count == 2, let width = sides[0], let height = sides[1], width > 0, height > 0 else { return nil }
        return (width, height)
    }

    /// Letterboxed video keeps the tier of its long side: 1920×804 is still 1080p.
    private static func resolution(_ size: (width: Int, height: Int)) -> String {
        let long = max(size.width, size.height)
        if long >= 7680 { return "8K" }
        if long >= 3840 { return "4K" }
        return "\(max(min(size.width, size.height), long * 9 / 16))p"
    }

    private static func codecName(_ codec: String) -> String {
        switch codec.lowercased() {
        case "h264", "avc1": return "H.264"
        case "hevc", "h265": return "HEVC"
        case "mjpeg", "jpeg", "jpg": return "JPEG"
        case "av1", "vp8", "vp9", "aac", "mp3", "flac", "alac", "png", "gif", "bmp", "tiff", "heic", "avif":
            return codec.uppercased()
        case "webp": return "WebP"
        case "opus": return "Opus"
        case "vorbis": return "Vorbis"
        default: return codec
        }
    }
}
