import Foundation

/// Pure testable clipboard watcher state: tracks pasteboard `changeCount` and deduplicates links.
public struct ClipboardTracker: Equatable, Sendable {
    public private(set) var lastChangeCount: Int
    public private(set) var lastDetectedURLs: [String] = []

    public init(initialChangeCount: Int = -1) {
        self.lastChangeCount = initialChangeCount
    }

    /// Inspect a clipboard snapshot; returns the supported links only when they were newly copied.
    public mutating func poll(
        changeCount: Int,
        contents: String?,
        includeGenericWeb: Bool = false
    ) -> [DetectedLink] {
        guard changeCount != lastChangeCount else {
            return []
        }
        lastChangeCount = changeCount
        let links = LinkDetector.detectAll(in: contents ?? "").filter { includeGenericWeb || $0.isSupportedByDefault }
        guard !links.isEmpty, links.map(\.url) != lastDetectedURLs else {
            return []
        }
        lastDetectedURLs = links.map(\.url)
        return links
    }

    public mutating func resetDeduplication() {
        lastDetectedURLs = []
    }
}
