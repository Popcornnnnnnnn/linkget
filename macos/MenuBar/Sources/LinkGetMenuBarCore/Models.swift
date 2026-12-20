import Foundation

public enum QuickSaveMode: String, CaseIterable, Codable, Sendable, Identifiable {
    case auto
    case photo
    case video
    case audio
    case article
    case read
    case sniff

    public var id: String { rawValue }

    public var label: String {
        switch self {
        case .auto: return "Auto"
        case .photo: return "Photo"
        case .video: return "Video"
        case .audio: return "Audio"
        case .article: return "Article"
        case .read: return "Read"
        case .sniff: return "Sniff"
        }
    }
}

public enum SaveDestination: String, CaseIterable, Codable, Sendable, Identifiable {
    case photos
    case folder

    public var id: String { rawValue }

    public var label: String {
        switch self {
        case .photos: return "Photos"
        case .folder: return "Folder"
        }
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
        switch self {
        case .best: return "Best"
        case .uhd4k: return "4K"
        case .q1440p: return "1440p"
        case .q1080p: return "1080p"
        case .q720p: return "720p"
        case .q480p: return "480p"
        case .audio: return "Audio"
        }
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
        switch self {
        case .compat: return "Compat (H.264)"
        case .size: return "Smallest"
        case .quality: return "Max Quality"
        case .h264: return "H.264"
        case .h265: return "H.265"
        case .av1: return "AV1"
        case .vp9: return "VP9"
        }
    }
}

public struct QuickSaveOptions: Equatable, Codable, Sendable {
    public var mode: QuickSaveMode
    public var destination: SaveDestination
    public var folderPath: String
    public var quality: VideoQuality
    public var codec: VideoCodec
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

    public init(
        mode: QuickSaveMode = .auto,
        destination: SaveDestination = .photos,
        folderPath: String = "",
        quality: VideoQuality = .best,
        codec: VideoCodec = .compat,
        allowHDR: Bool = true,
        saveCover: Bool = false,
        embedCover: Bool = false,
        saveSubs: Bool = false,
        subLangs: String = "zh,orig",
        embedSubs: Bool = false,
        gif: Bool = false,
        danmaku: Bool = false,
        gdriveBackup: Bool = false,
        proxy: String = ""
    ) {
        self.mode = mode
        self.destination = destination
        self.folderPath = folderPath
        self.quality = quality
        self.codec = codec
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
    public var outputPath: String?
    public var errorMessage: String?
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
        outputPath: String? = nil,
        errorMessage: String? = nil,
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
        self.outputPath = outputPath
        self.errorMessage = errorMessage
        self.createdAt = createdAt
        self.updatedAt = updatedAt
    }
}

public struct HistoryEntry: Identifiable, Equatable, Codable, Sendable {
    public let id: String
    public let title: String
    public let site: String
    public let url: String
    public let folder: String
    public let status: String
    public let outputPath: String?
    public let createdAt: String

    public init(
        id: String,
        title: String,
        site: String,
        url: String,
        folder: String = "",
        status: String = "completed",
        outputPath: String? = nil,
        createdAt: String = ""
    ) {
        self.id = id
        self.title = title
        self.site = site
        self.url = url
        self.folder = folder
        self.status = status
        self.outputPath = outputPath
        self.createdAt = createdAt
    }
}

public struct FormatEntry: Identifiable, Equatable, Codable, Sendable {
    public let id: String
    public let label: String
    public let height: Int?
    public let vcodec: String?
    public let filesizeBytes: Int64?

    public init(
        id: String,
        label: String,
        height: Int? = nil,
        vcodec: String? = nil,
        filesizeBytes: Int64? = nil
    ) {
        self.id = id
        self.label = label
        self.height = height
        self.vcodec = vcodec
        self.filesizeBytes = filesizeBytes
    }
}

public struct InspectSummary: Equatable, Codable, Sendable {
    public let url: String
    public let site: String
    public let title: String
    public let author: String
    public let formats: [FormatEntry]

    public init(
        url: String,
        site: String,
        title: String,
        author: String = "",
        formats: [FormatEntry] = []
    ) {
        self.url = url
        self.site = site
        self.title = title
        self.author = author
        self.formats = formats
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
    public let checks: [DoctorCheck]

    public init(healthy: Bool, version: String = "", checks: [DoctorCheck] = []) {
        self.healthy = healthy
        self.version = version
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
    public let status: TaskStatus?
    public let outputPath: String?

    public init(
        progress: Double? = nil,
        speedText: String? = nil,
        etaText: String? = nil,
        status: TaskStatus? = nil,
        outputPath: String? = nil
    ) {
        self.progress = progress
        self.speedText = speedText
        self.etaText = etaText
        self.status = status
        self.outputPath = outputPath
    }
}

public struct HotkeyConfig: Equatable, Hashable, Codable, Sendable, Identifiable {
    public var id: String { "\(keyCode)-\(modifiers)" }
    public let keyCode: UInt32
    public let modifiers: UInt32
    public let displayLabel: String

    // Carbon modifier masks: cmdKey = 256 (0x0100), shiftKey = 512 (0x0200), optionKey = 2048 (0x0800), controlKey = 4096 (0x1000)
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
        defaultFolderPath: String = ""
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
    }
}
