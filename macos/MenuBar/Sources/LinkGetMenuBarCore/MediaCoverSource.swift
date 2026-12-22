import Foundation

public enum MediaCoverSource: Equatable, Sendable {
    case cached(String)
    case local(String)
    case preview(URL)
    case article
    case placeholder

    public static func candidates(cover: String?, file: String?, article: Bool, inspectedThumbnail: String? = nil) -> [Self] {
        var result: [Self] = []
        if let cover, cover.hasPrefix("/") { result.append(.cached(cover)) }
        if let file, !file.isEmpty { result.append(.local(file)) }
        // Bilibili reports http:// covers that its CDN also serves over TLS; never load plain http.
        if let raw = inspectedThumbnail, var parts = URLComponents(string: raw),
           ["https", "http"].contains(parts.scheme?.lowercased() ?? ""), parts.port == nil || parts.scheme?.lowercased() == "https",
           parts.host?.isEmpty == false, parts.user == nil, parts.password == nil {
            parts.scheme = "https"
            if let url = parts.url { result.append(.preview(url)) }
        }
        result.append(article ? .article : .placeholder)
        return result
    }
}
