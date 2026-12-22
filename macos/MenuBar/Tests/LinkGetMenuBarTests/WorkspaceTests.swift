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
        for url in ["http://example.org/a.jpg", "file:///a.jpg", "https://user@example.org/a.jpg"] {
            XCTAssertEqual(MediaCoverSource.candidates(cover: nil, file: nil, article: false, inspectedThumbnail: url), [.placeholder])
        }
        let url = URL(string: "https://example.org/a.jpg")!
        XCTAssertEqual(MediaCoverSource.candidates(cover: nil, file: nil, article: false, inspectedThumbnail: url.absoluteString),
                       [.preview(url), .placeholder])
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
