import AppKit
import CFNetwork
import ImageIO
import LinkGetMenuBarCore
import QuickLookThumbnailing
import SwiftUI

private final class NoRedirect: NSObject, URLSessionTaskDelegate {
    func urlSession(_ session: URLSession, task: URLSessionTask, willPerformHTTPRedirection response: HTTPURLResponse,
                    newRequest request: URLRequest, completionHandler: @escaping (URLRequest?) -> Void) {
        completionHandler(nil)
    }
}

struct CoverRequest: Equatable {
    let sources: [MediaCoverSource]
    let version: String
    let proxy: String
}

actor CoverLoader {
    static let previewLimit = 5_000_000
    static let shared = CoverLoader()
    private let cache = NSCache<NSString, NSImage>()

    private init() { cache.countLimit = 96 }

    private static func preview(_ url: URL, proxy: String) async throws -> Data? {
        let config = URLSessionConfiguration.ephemeral
        config.httpShouldSetCookies = false
        config.urlCredentialStorage = nil
        config.timeoutIntervalForResource = 8
        let env = ProcessInfo.processInfo.environment
        let inherited = env["HTTPS_PROXY"] ?? env["https_proxy"] ?? env["ALL_PROXY"] ?? env["all_proxy"] ?? ""
        let override = (proxy.isEmpty ? inherited : proxy).trimmingCharacters(in: .whitespacesAndNewlines)
        if !override.isEmpty {
            guard let proxyURL = URL(string: override), let host = proxyURL.host,
                  let scheme = proxyURL.scheme?.lowercased(), proxyURL.user == nil else { return nil }
            switch scheme {
            case "http":
                config.connectionProxyDictionary = [kCFNetworkProxiesHTTPSEnable as String: 1, kCFNetworkProxiesHTTPSProxy as String: host, kCFNetworkProxiesHTTPSPort as String: proxyURL.port ?? 80]
            case "socks5", "socks5h", "socks":
                config.connectionProxyDictionary = [kCFNetworkProxiesSOCKSEnable as String: 1, kCFNetworkProxiesSOCKSProxy as String: host, kCFNetworkProxiesSOCKSPort as String: proxyURL.port ?? 1080]
            default: return nil
            }
        }
        let session = URLSession(configuration: config, delegate: NoRedirect(), delegateQueue: nil)
        defer { session.invalidateAndCancel() }
        let (bytes, response) = try await session.bytes(from: url)
        guard (response as? HTTPURLResponse)?.statusCode == 200, response.mimeType?.hasPrefix("image/") == true else { return nil }
        guard response.expectedContentLength <= previewLimit else { return nil }
        return try await readPreview(bytes, limit: previewLimit)
    }

    // Stream off the cache actor, including when the response has no length.
    static func readPreview<Bytes: AsyncSequence>(_ bytes: Bytes, limit: Int) async throws -> Data? where Bytes.Element == UInt8 {
        var data = Data()
        for try await byte in bytes {
            guard data.count < limit else { return nil }
            data.append(byte)
        }
        return data
    }

    func image(for sources: [MediaCoverSource], proxy: String, version: String) async -> NSImage? {
        for source in sources {
            guard !Task.isCancelled else { return nil }
            let key = "\(source)\n\(version)" as NSString
            if let cached = cache.object(forKey: key) { return cached }
            let image: NSImage?
            switch source {
            case .cached(let path):
                image = decode(try? Data(contentsOf: URL(fileURLWithPath: path)))
            case .local(let path):
                guard let url = existingFile(path) else { continue }
                let request = QLThumbnailGenerator.Request(fileAt: url, size: CGSize(width: 640, height: 640),
                                                          scale: 1, representationTypes: .thumbnail)
                image = try? await QLThumbnailGenerator.shared.generateBestRepresentation(for: request).nsImage
            case .preview(let url):
                image = decode(try? await Self.preview(url, proxy: proxy))
            case .article, .placeholder: return nil
            }
            if let image {
                cache.setObject(image, forKey: key)
                return image
            }
        }
        return nil
    }

    private func decode(_ data: Data?) -> NSImage? {
        guard let data, let source = CGImageSourceCreateWithData(data as CFData, nil),
              let cg = CGImageSourceCreateThumbnailAtIndex(source, 0, [
                kCGImageSourceCreateThumbnailFromImageAlways: true,
                kCGImageSourceCreateThumbnailWithTransform: true,
                kCGImageSourceShouldCacheImmediately: true,
                kCGImageSourceThumbnailMaxPixelSize: 640
              ] as CFDictionary) else { return nil }
        return NSImage(cgImage: cg, size: .zero)
    }
}

func existingFile(_ path: String?) -> URL? {
    guard let path, !path.isEmpty else { return nil }
    let expanded = (path as NSString).expandingTildeInPath
    var directory: ObjCBool = false
    guard expanded.hasPrefix("/"), FileManager.default.fileExists(atPath: expanded, isDirectory: &directory),
          !directory.boolValue else { return nil }
    return URL(fileURLWithPath: expanded, isDirectory: false)
}

struct MediaCover: View {
    @Environment(\.lgPalette) private var palette
    @Environment(\.displayScale) private var scale
    let title: String
    let kind: String
    var entry: HistoryEntry?
    var file: String?
    var thumbnail: String?
    var proxy = ""
    var duration = ""
    var demo: Int?
    var radius: CGFloat = 10
    @State private var image: NSImage?

    var body: some View {
        let sources = MediaCoverSource.candidates(cover: entry?.coverPath, file: file ?? entry?.outputPath,
                                                article: kind == "article", inspectedThumbnail: thumbnail)
        let version = entry?.createdAt ?? ""
        GeometryReader { geo in
            let small = geo.size.width < 105
            ZStack(alignment: .bottomTrailing) {
                palette.elevated
                if let image {
                    Image(nsImage: image).resizable().scaledToFill()
                        .frame(width: geo.size.width, height: geo.size.height).clipped()
                } else if sources.last == .article {
                    ZStack(alignment: .topLeading) {
                        Color(hex: 0xF6F1E6)
                        VStack(alignment: .leading, spacing: 6) {
                            Text(title).font(.system(size: small ? 7 : 12, weight: .medium, design: .serif))
                                .lineLimit(small ? 3 : 2)
                            if !small, let excerpt = entry?.transcriptSummary ?? entry?.previewMarkdown {
                                Text(excerpt).font(.system(size: 9, design: .serif)).opacity(0.7).lineLimit(2)
                            }
                        }.foregroundStyle(Color(hex: 0x352E25)).padding(small ? 5 : 10)
                    }
                } else if let demo {
                    SampleLandscape(index: demo)
                } else {
                    Image(systemName: ["audio": "waveform", "photo": "photo", "read": "doc.text", "video": "film"][kind] ?? "link")
                        .font(.system(size: small ? 16 : 26)).foregroundStyle(palette.textSecondary)
                        .frame(maxWidth: .infinity, maxHeight: .infinity)
                }
                if !duration.isEmpty && !small {
                    Text(duration).font(.system(size: 10, weight: .medium)).monospacedDigit()
                        .foregroundStyle(.white).padding(.horizontal, 5).padding(.vertical, 2)
                        .background(.black.opacity(0.7), in: RoundedRectangle(cornerRadius: 4)).padding(6)
                }
            }
        }
        .clipShape(RoundedRectangle(cornerRadius: radius, style: .continuous))
        .overlay {
            if image == nil && sources.last == .article {
                RoundedRectangle(cornerRadius: radius, style: .continuous).strokeBorder(.black.opacity(0.22), lineWidth: 1 / max(1, scale))
            }
        }
        .accessibilityHidden(true)
        .task(id: CoverRequest(sources: sources, version: version, proxy: proxy)) {
            image = nil
            guard demo == nil else { return }
            let loaded = await CoverLoader.shared.image(for: sources, proxy: proxy, version: version)
            if !Task.isCancelled { image = loaded }
        }
    }
}

private struct SampleLandscape: View {
    let index: Int
    var body: some View {
        Canvas { context, size in
            let colors: [(UInt32, UInt32, UInt32)] = [
                (0x193757, 0x0B1D32, 0xF0A65C), (0x633230, 0x301415, 0xFFC775),
                (0x304C40, 0x142921, 0xDFDFBE), (0x30325C, 0x14162D, 0xA0B6FF)
            ]
            let (sky, hill, sun) = colors[index % colors.count]
            let w = size.width, h = size.height
            context.fill(Path(CGRect(origin: .zero, size: size)), with: .color(Color(hex: sky)))
            let x = [0.36, 0.48, 0.64, 0.74][index % 4] * w
            let radius = h * (index.isMultiple(of: 2) ? 0.18 : 0.21)
            context.fill(Path(ellipseIn: CGRect(x: x-radius, y: h*0.42-radius, width: radius*2, height: radius*2)),
                         with: .color(Color(hex: sun)))
            var peaks = Path()
            peaks.addLines([CGPoint(x: 0, y: h*0.7), CGPoint(x: w*0.22, y: h*0.50),
                            CGPoint(x: w*0.44, y: h*0.78), CGPoint(x: w*0.68, y: h*0.53),
                            CGPoint(x: w, y: h*0.81), CGPoint(x: w, y: h), CGPoint(x: 0, y: h)])
            context.fill(peaks, with: .color(Color(hex: hill)))
        }
    }
}
