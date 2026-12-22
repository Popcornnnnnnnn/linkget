import Foundation
import XCTest
@testable import LinkGetMenuBarCore

final class WorkspaceTests: XCTestCase {
    func testInboxRoutingAndTelegramNames() {
        for input in ["magnet:?xt=urn:btih:0123456789abcdef", "thunder://QUFhWlo=", "/example/sample.torrent",
                      "file:///example/sample.torrent", "https://example.org/file.torrent?download=1"] {
            XCTAssertEqual(LinkDetector.inboxPicker(for: input), .torrent, input)
        }
        for input in ["saved", "me", "t.me/studio", "https://t.me/c/44", "@studio"] {
            XCTAssertEqual(LinkDetector.inboxPicker(for: input), .telegram, input)
        }
        XCTAssertEqual(LinkDetector.inboxPicker(for: "studio", telegramMode: true), .telegram)
        XCTAssertEqual(LinkDetector.telegramTarget("@studio"), "t.me/studio")
        XCTAssertEqual(LinkDetector.telegramTarget("studio"), "t.me/studio")
        XCTAssertEqual(LinkDetector.telegramTarget("saved"), "saved")
        XCTAssertEqual(LinkDetector.telegramTarget("t.me/c/44"), "t.me/c/44")
        XCTAssertEqual(LinkDetector.inboxPicker(for: "https://pan.baidu.com/s/demo 提取码 abcd", telegramMode: true), .pan)
        XCTAssertNil(LinkDetector.inboxPicker(for: "https://www.bilibili.com/video/demo", telegramMode: true))
        XCTAssertNil(LinkDetector.inboxPicker(for: "https://t.me.example.org/"))
    }

    func testAutoPreviewOnlyAcceptsOneCompleteMediaLink() {
        for url in ["https://youtu.be/abc", "https://www.bilibili.com/video/BVdemo?p=2",
                    "https://weixin.qq.com/sph/abc", "https://vimeo.com/42", "https://example.org/v.mp4?q=1"] {
            XCTAssertEqual(InspectSessionState.previewURL(in: " \(url)\n"), url)
        }
        for input in ["", "https://", "https://youtube.com/", "https://youtube.com", "https://youtube.com/watch", "https://youtube.com/watch?v=", "saved", "@studio",
                      "https://pan.baidu.com/s/abc", "https://mega.nz/file/abc", "https://t.me/channel/1",
                      "magnet:?xt=urn:btih:0123456789abcdef", "https://example.org/albums/a.torrent",
                      "/tmp/a.torrent", "thunder://QUFhWlo=", "https://example.org/page",
                      "https://youtu.be/abc https://youtu.be/def", "Watch https://youtu.be/abc",
                      "https://user:pass@youtube.com/watch?v=abc"] {
            XCTAssertNil(InspectSessionState.previewURL(in: input), input)
        }
    }

    func testAutoPreviewDeduplicatesAndRejectsStaleResultsEvenAfterReturningToURL() throws {
        var session = InspectSessionState()
        let url = "https://youtu.be/abc"
        let summary = InspectSummary(url: url, site: "YouTube", title: "Demo")
        session.setURL(url)  // shared input alone must not start an inspection
        XCTAssertNil(session.inspectedURL)
        let old = try XCTUnwrap(session.beginAutomaticPreview(for: url))
        session.setURL(" \(url)\n")
        XCTAssertNil(session.beginAutomaticPreview(for: url))
        XCTAssertEqual(session.requestID, old)
        XCTAssertFalse(session.isBound)
        XCTAssertTrue(try session.buildSaveArguments(options: QuickSaveOptions()).contains(url))
        session.setURL("https://youtu.be/def")
        session.setURL(url)
        XCTAssertFalse(session.applyInspectResult(summary, forURL: url, requestID: old))
        let new = try XCTUnwrap(session.beginAutomaticPreview(for: url))
        XCTAssertTrue(session.applyInspectResult(summary, forURL: url, requestID: new))
        XCTAssertNil(session.beginAutomaticPreview(for: url))
    }

    func testInternationalBrandNamesRemainIntact() {
        for site in ["Telegram", "Google Drive", "Mega", "PikPak", "YouTube", "Instagram", "X", "Vimeo", "TikTok"] {
            XCTAssertEqual(LinkDetector.localizedSiteName(site.lowercased(), lang: .zh), site)
        }
    }

    func testSiteNamesMatchAccountCatalog() {
        for platform in PlatformAccountStatus.defaultCatalog() {
            for lang in [ResolvedLanguage.zh, .en] {
                XCTAssertEqual(LinkDetector.localizedSiteName(platform.key, lang: lang), platform.displayName(lang: lang))
            }
        }
    }

    func testLegacyWorkspaceRoutes() throws {
        XCTAssertEqual(WorkspaceSection.allCases, [.inbox, .library, .accounts, .settings])
        for (source, destination) in [("cloud", WorkspaceSection.inbox), ("mcp", .settings), ("library", .library)] {
            let route = try XCTUnwrap(WorkspaceRoute(source))
            XCTAssertEqual(route.section, destination)
            XCTAssertEqual(route.showMCP, source == "mcp")
            XCTAssertEqual(try JSONDecoder().decode(WorkspaceSection.self, from: JSONEncoder().encode(source)), destination)
        }
        XCTAssertNil(WorkspaceRoute("missing"))
    }

    func testAdditiveCoverFieldsAndCollectionMerge() throws {
        let json = #"{"canonical_url":"https://example.org/a","metadata":{"thumbnail_url":"https://example.org/a.jpg"}}"#
        let preview = try JSONParsers.parseInspectJSON(Data(json.utf8))
        XCTAssertEqual(preview.thumbnailURL, "https://example.org/a.jpg")
        XCTAssertEqual(preview.mergingCollection(.init(title: "Series", site: "Site", url: preview.url)).thumbnailURL, preview.thumbnailURL)
        let list = #"[{"id":1,"cover_path":"/cache/a.jpg"},{"id":2}]"#
        let history = try JSONParsers.parseHistoryJSON(Data(list.utf8), loadLocalPreviews: false)
        XCTAssertEqual(history.map(\.coverPath), ["/cache/a.jpg", nil])
    }

    func testCoverOrderAndRemotePrivacy() {
        XCTAssertEqual(MediaCoverSource.candidates(cover: "/cover.jpg", file: "/clip.mp4", article: true),
                       [.cached("/cover.jpg"), .local("/clip.mp4"), .article])
        for url in ["http://example.org:8080/a.jpg", "http://user@example.org/a.jpg", "file:///a.jpg", "https://user@example.org/a.jpg"] {
            XCTAssertEqual(MediaCoverSource.candidates(cover: nil, file: nil, article: false, inspectedThumbnail: url), [.placeholder])
        }
        let url = URL(string: "https://example.org/a.jpg")!
        for raw in [url.absoluteString, "http://example.org/a.jpg"] {
            XCTAssertEqual(MediaCoverSource.candidates(cover: nil, file: nil, article: false, inspectedThumbnail: raw),
                           [.preview(url), .placeholder])
        }
    }

    func testFolderDisclosureAndSearchKeepOriginalDownloadIndex() throws {
        let json = #"{"items":[{"path":"/demo","is_dir":true},{"path":"/demo/a.mov","select_index":8}]}"#
        let tree = try JSONParsers.parsePanListJSON(Data(json.utf8))
        XCTAssertEqual(tree.visibleFiles(query: "", expanded: []).count, 1)
        XCTAssertEqual(tree.visibleFiles(query: "", expanded: ["/demo"]).count, 2)
        XCTAssertEqual(tree.visibleFiles(query: "mov", expanded: []).first?.selectIndex, 8)
    }

    func testCompletedTransferDoesNotTreatFoldersOrMultipleOutputsAsOneFile() {
        let responses = [
            #"{"ok":true,"downloaded":[{"dest_path":"/folder/a.mp4"}]}"#,
            #"{"ok":true,"downloaded":[{"output_path":"/folder/a.mp4"}]}"#,
            #"{"ok":true,"report":{"written_files":["/folder/a.mp4"]}}"#
        ]
        for response in responses {
            XCTAssertEqual(JSONParsers.completedFilePath(Data(response.utf8)), "/folder/a.mp4")
        }
        XCTAssertNil(JSONParsers.completedFilePath(Data(#"{"ok":true,"dest_dir":"/folder"}"#.utf8)))
        XCTAssertNil(JSONParsers.completedFilePath(Data(#"{"ok":true,"report":{"written_files":["a","b"]}}"#.utf8)))
    }
}
