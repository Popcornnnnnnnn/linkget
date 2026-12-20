import Foundation

/// Pure testable clipboard watcher state: tracks pasteboard `changeCount` and deduplicates URLs.
public struct ClipboardTracker: Equatable, Sendable {
    public private(set) var lastChangeCount: Int
    public private(set) var lastDetectedURL: String?

    public init(initialChangeCount: Int = -1) {
        self.lastChangeCount = initialChangeCount
        self.lastDetectedURL = nil
    }

    /// Inspect a clipboard snapshot; returns a `DetectedLink` only for a newly copied supported link.
    public mutating func poll(
        changeCount: Int,
        contents: String?,
        includeGenericWeb: Bool = false
    ) -> DetectedLink? {
        guard changeCount != lastChangeCount else {
            return nil
        }
        lastChangeCount = changeCount
        guard let contents, let detected = LinkDetector.detect(in: contents) else {
            return nil
        }
        if !includeGenericWeb && !detected.isSupportedByDefault {
            return nil
        }
        if detected.url == lastDetectedURL {
            return nil
        }
        lastDetectedURL = detected.url
        return detected
    }

    public mutating func resetDeduplication() {
        lastDetectedURL = nil
    }
}
