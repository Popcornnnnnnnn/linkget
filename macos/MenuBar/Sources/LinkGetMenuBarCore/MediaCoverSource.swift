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
        if let raw = inspectedThumbnail, let url = URL(string: raw),
           url.scheme?.lowercased() == "https", url.host != nil, url.user == nil, url.password == nil {
            result.append(.preview(url))
        }
        result.append(article ? .article : .placeholder)
        return result
    }
}
