import Foundation
import XCTest
@testable import LinkGetMenuBarCore

final class WorkspaceTests: XCTestCase {
    func testInboxRoutingAndTelegramNames() {
        for input in ["magnet:?xt=urn:btih:0123456789abcdef", "thunder://QUFhWlo=", "/example/sample.torrent",
                      "file:///example/sample.torrent", "https://example.org/file.torrent?download=1"] {
            XCTAssertEqual(LinkDetector.inboxPicker(for: input), .torrent, input)
        }
        for input in ["t.me/studio", "https://t.me/c/44", "@studio"] {
            XCTAssertEqual(LinkDetector.inboxPicker(for: input), .telegram, input)
        }
        for name in ["saved", "me", "studio"] {
            XCTAssertNil(LinkDetector.inboxPicker(for: name), name)
            XCTAssertEqual(LinkDetector.inboxPicker(for: name, telegramMode: true), .telegram, name)
        }
        XCTAssertEqual(LinkDetector.telegramTarget("@studio"), "t.me/studio")
        XCTAssertEqual(LinkDetector.telegramTarget("studio"), "t.me/studio")
        XCTAssertEqual(LinkDetector.telegramTarget("saved"), "saved")
        XCTAssertEqual(LinkDetector.telegramTarget("t.me/c/44"), "t.me/c/44")
        XCTAssertEqual(LinkDetector.inboxPicker(for: "https://pan.baidu.com/s/demo 提取码 abcd", telegramMode: true), .pan)
        XCTAssertNil(LinkDetector.inboxPicker(for: "https://www.bilibili.com/video/demo", telegramMode: true))
        XCTAssertNil(LinkDetector.inboxPicker(for: "https://t.me.example.org/"))
    }

    func testWordsSearchTheLibraryAndLinksNeverDo() {
        for input in ["本地优先", "saved", "swift concurrency", "C++", "and/or", "4K HDR"] {
            XCTAssertTrue(LinkDetector.isSearch(input), input)
            XCTAssertFalse(LinkDetector.isSearch(input, telegramMode: true), input)
        }
        for input in ["", "  ", "https://youtu.be/abc", "youtube.com/watch?v=abc", "t.me/studio", "@studio", "https://",
                      "magnet:?xt=urn:btih:0123456789abcdef", "看这个 https://youtu.be/abc 很好", "/example/sample.torrent"] {
            XCTAssertFalse(LinkDetector.isSearch(input), input)
        }
    }

    func testOnlyFinishedTasksCanBeRemoved() {
        var state = MenuBarState()
        state.enqueueTask(id: "a", url: "https://youtu.be/abc", thumbnailURL: "https://example.org/a.jpg")
        state.removeTask(taskID: "a")
        XCTAssertEqual(state.tasks.first?.thumbnailURL, "https://example.org/a.jpg")
        state.cancelTask(taskID: "a")
        state.removeTask(taskID: "a")
        XCTAssertTrue(state.tasks.isEmpty)
    }

    func testDefaultQualitySurvivesOldSettings() throws {
        var settings = MenuBarSettings()
        settings.defaultQuality = .q1080p
        var json = try XCTUnwrap(JSONSerialization.jsonObject(with: JSONEncoder().encode(settings)) as? [String: Any])
        XCTAssertEqual(try JSONDecoder().decode(MenuBarSettings.self, from: JSONSerialization.data(withJSONObject: json)).defaultQuality, .q1080p)
        json["defaultQuality"] = nil
        XCTAssertEqual(try JSONDecoder().decode(MenuBarSettings.self, from: JSONSerialization.data(withJSONObject: json)).defaultQuality, .best)
    }

    func testRemainingTimeReadsAsWords() {
        XCTAssertEqual(ByteFormatting.remaining("00:09", lang: .zh), "剩 9 秒")
        XCTAssertEqual(ByteFormatting.remaining("04:50", lang: .en), "5 min left")
        XCTAssertEqual(ByteFormatting.remaining("01:02:03", lang: .zh), "剩 1 小时 2 分")
        for unknown in ["", "Unknown", "--:--"] { XCTAssertEqual(ByteFormatting.remaining(unknown, lang: .zh), "") }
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

    func testCLISiteNamesAreLocalized() {
        let expected = ["Bilibili video": "B站", "Bilibili post": "B站", "Bilibili Audio": "B站音频",
                        "Weibo video": "微博", "X / Twitter": "X", "WeChat Channels": "视频号"]
        for (site, name) in expected {
            XCTAssertEqual(LinkDetector.localizedSiteName(site, lang: .zh), name)
        }
        XCTAssertEqual(LinkDetector.localizedSiteName("Bilibili video", lang: .en), "Bilibili")
    }

    func testOnlyPathlessCompletedMediaIsInPhotos() {
        func entry(_ type: String, _ status: String, _ path: String?) -> HistoryEntry {
            HistoryEntry(id: "1", title: "", site: "", url: "", mediaType: type, status: status, outputPath: path)
        }
        XCTAssertTrue(entry("video", "completed", nil).isInPhotos)
        XCTAssertTrue(entry("photo", "completed", "").isInPhotos)
        XCTAssertFalse(entry("video", "completed", "/tmp/moved.mp4").isInPhotos)
        XCTAssertFalse(entry("video", "parsed", nil).isInPhotos)
        XCTAssertFalse(entry("article", "completed", nil).isInPhotos)
    }

    func testPhotosLibraryFilesAreNeverExposed() throws {
        let file = "/Users/me/Pictures/Photos Library.PhotosLibrary/originals/C/A.mp4"
        for paths in ["\"local_paths\": [\"\(file)\"]", "\"output_path\": \"\(file)\""] {
            let json = Data("""
            {"items": [{"canonical_url": "https://www.douyin.com/video/1", "media_type": "video", "status": "completed", \(paths)}]}
            """.utf8)
            let entry = try XCTUnwrap(JSONParsers.parseHistoryJSON(json).first)
            XCTAssertNil(entry.outputPath)
            XCTAssertTrue(entry.isInPhotos)
        }
    }

    func testFinishedShortLinkFindsItsTitleAndLibraryEntry() {
        let output = Data("  Source                  Douyin\n  Title                   西语 #meme 👨‍👩‍👧\n  Done                    1 video\n".utf8)
        XCTAssertEqual(JSONParsers.completedTitle(output), "西语 #meme 👨‍👩‍👧")
        XCTAssertNil(JSONParsers.completedTitle(Data("  Done                    1 video\n".utf8)))

        var state = MenuBarState()
        let task = state.enqueueTask(url: "https://v.douyin.com/abc/", title: "https://v.douyin.com/abc/", site: "Douyin", mode: .auto)
        state.replaceHistory([
            HistoryEntry(id: "1", title: "西语\n#meme", site: "Bilibili video", url: "https://www.bilibili.com/video/BV1"),
            HistoryEntry(id: "2", title: "西语\n#meme", site: "Douyin", url: "https://www.douyin.com/video/1"),
        ])
        XCTAssertNil(state.historyEntry(for: task))
        state.completeTask(taskID: task.id, title: "西语 #meme")
        XCTAssertEqual(state.historyEntry(for: state.tasks[0])?.id, "2")
        state.replaceHistory(state.history + [
            HistoryEntry(id: "3", title: "西语🌊 #meme", site: "Douyin", url: "https://www.douyin.com/video/2"),
        ])
        XCTAssertNil(state.historyEntry(for: state.tasks[0]), "An ambiguous title must not open another save's file")
    }

    func testQualityCaptions() {
        let cases = [
            ("1920×1080 · h264 · 25 fps · 2.83 Mbps · audio", "1080p", "1080p · H.264 · 25 fps"),
            ("1080×1920 · hevc · 60 fps · no audio", "1080p", "1080p · HEVC · 60 fps · 无声"),
            ("1920×804 · av1 · 24 fps", "1080p", "1080p · AV1 · 24 fps"),
            ("3840×2160 · hevc · 30 fps · audio", "4K", "4K · HEVC · 30 fps"),
            ("852×480 · h264 · audio", "480p", "480p · H.264"),
            ("1200×800 · mjpeg", "1200×800", "1200×800 · JPEG"),
            ("aac · 192 kbps · 44.1 kHz · 3:05", "AAC · 3:05", "AAC · 192 kbps · 44.1 kHz · 3:05"),
            ("1200×800 · mjpeg (3 files); 800×800 · png", "4 个文件", "4 个文件"),
            ("Dimensions unavailable", "", ""),
            ("No media", "", ""), ("", "", ""),
        ]
        for (raw, short, detailed) in cases {
            XCTAssertEqual(QualityFormatting.caption(raw, detailed: false, lang: .zh), short, raw)
            XCTAssertEqual(QualityFormatting.caption(raw, detailed: true, lang: .zh), detailed, raw)
        }
    }

    func testReadsTheCommandLineOfAProcess() throws {
        let process = Process()
        process.executableURL = URL(fileURLWithPath: "/bin/sleep")
        process.arguments = ["5"]
        try process.run()
        defer { process.terminate() }
        XCTAssertEqual(RunningProcess.arguments(of: process.processIdentifier).last, "5")
        XCTAssertEqual(RunningProcess.arguments(of: -5), [])
    }

    func testEverySiteWithASignInCanBeReachedFromAFailedLink() throws {
        let links = ["https://www.instagram.com/p/a/": "instagram", "https://youtu.be/a": "youtube", "https://mobile.twitter.com/a": "x",
                     "https://xhslink.com/a": "xiaohongshu", "https://v.douyin.com/a": "douyin", "https://t.cn/a": "weibo",
                     "https://www.tiktokv.com/a": "tiktok", "https://www.pixiv.net/artworks/1": "pixiv", "https://b23.tv/a": "bilibili"]
        for (link, key) in links { XCTAssertEqual(PlatformAccountStatus.key(forURL: link), key, link) }
        for link in ["https://notx.com/a", "https://www.facebook.com/reel/1", "nonsense"] { XCTAssertNil(PlatformAccountStatus.key(forURL: link), link) }
        for site in PlatformAccountStatus.defaultCatalog() where site.authKind == .browserSignIn {
            XCTAssertTrue(links.values.contains(site.key), site.key)
            XCTAssertEqual(try CommandBuilder.buildBrowserLoginArguments(platform: site.key), ["auth", site.key, "--browser-login", "--json"])
            XCTAssertEqual(try CommandBuilder.buildBrowserLoginArguments(platform: site.key, browser: .edge),
                           ["auth", site.key, "--use-browser", "--browser", "edge", "--json"])
        }
        XCTAssertEqual(SignInBrowser.preferred(defaultBundleID: "com.brave.browser") { _ in true }, .brave)
        XCTAssertEqual(SignInBrowser.preferred(defaultBundleID: "com.apple.Safari") { $0 == .edge }, .edge)
        XCTAssertNil(SignInBrowser.preferred(defaultBundleID: nil) { _ in false })
        let closed = ErrorDiagnoser.diagnose(rawError: "Login required: vidio.com shows this only to its own members. LinkGet cannot sign in to vidio.com.", lang: .en)
        XCTAssertEqual(closed.code, "site_members_only")
        XCTAssertEqual(closed.fixAction, .openOriginal)
        XCTAssertEqual(ErrorDiagnoser.diagnose(rawError: "Login required", url: "https://www.instagram.com/p/a/", lang: .en).fixAction, .openAccounts)
    }

    func testFailuresOfferASignInOnlyWhereThereIsOne() {
        func fix(_ url: String) -> DiagnosisFixAction { ErrorDiagnoser.diagnose(rawError: "Login required. Use --cookies-from-browser", url: url, lang: .en).fixAction }
        XCTAssertEqual(fix("https://tube.example/a"), .openOriginal)
        XCTAssertEqual(fix("https://t.cn/a"), .openAccounts)
        XCTAssertEqual(fix("t.me/example"), .openAccounts)
        // Commands run with --json report the reason on stdout.
        let output = Data(#"{"ok": false, "error": {"category": "login_required", "message": "Quark authentication required"}}"#.utf8)
        let message = JSONParsers.failureMessage(stdout: output, stderr: "", fallback: "Exited with code 1")
        XCTAssertEqual(message, "Quark authentication required")
        XCTAssertEqual(ErrorDiagnoser.diagnose(rawError: message, url: "https://pan.quark.cn/s/a", lang: .en).fixAction, .openAccounts)
        XCTAssertEqual(ErrorDiagnoser.diagnose(rawError: "pikpak: OAuth authorization required for this file", url: "https://mypikpak.com/s/a", lang: .en).fixAction, .openAccounts)
        XCTAssertEqual(JSONParsers.failureMessage(stdout: Data("  Source  X".utf8), stderr: "boom", fallback: ""), "boom")
    }

    func testAudioAndArticlesNeverGoToPhotos() throws {
        for mode in [QuickSaveMode.audio, .article] {
            for (folder, expected) in [("/Music", "/Music"), ("", NSHomeDirectory() + "/Downloads")] {
                let options = QuickSaveOptions(mode: mode, destination: .photos, folderPath: folder)
                let args = try CommandBuilder.buildQuickSaveArguments(url: "https://a.example/b", options: options)
                XCTAssertEqual(args.firstIndex(of: "--folder").map { args[$0 + 1] }, expected)
                XCTAssertFalse(args.contains("--photos"))
            }
        }
        var state = MenuBarState()
        let task = state.enqueueTask(url: "https://a.example/b", replayArguments: ["--photos"], destinationLabel: "Photos", otherFolder: "/Music")
        let output = Data("  Destination             Photos\n  Source                  Sound only\n  Destination             /Music\n".utf8)
        state.completeTask(taskID: task.id, folder: JSONParsers.completedFolder(output))
        XCTAssertEqual(state.tasks[0].destinationLabel, "Music")
        XCTAssertEqual(state.tasks[0].otherFolder, "/Music")
        XCTAssertNil(JSONParsers.completedFolder(Data("  Destination             Photos\n".utf8)))
    }

    func testSiteNamesMatchAccountCatalog() {
        for platform in PlatformAccountStatus.defaultCatalog() {
            for lang in [ResolvedLanguage.zh, .en] {
                XCTAssertEqual(LinkDetector.localizedSiteName(platform.key, lang: lang), platform.displayName(lang: lang))
            }
        }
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

    func testAccountsPageListsWellKnownServicesFirst() {
        var accounts = PlatformAccountStatus.defaultCatalog()
        let common = ["douyin", "weixin", "bilibili", "xiaohongshu", "weibo", "baidu", "quark", "pan123",
                      "youtube", "instagram", "x", "tiktok", "telegram", "gdrive"]
        var page = PlatformAccountStatus.accountsPage(accounts)
        XCTAssertEqual(page.rows.map(\.key), common)
        XCTAssertEqual(page.others.map(\.key), ["pixiv", "pikpak", "mega"])

        accounts[accounts.firstIndex { $0.key == "pikpak" }!].state = .connected
        page = PlatformAccountStatus.accountsPage(accounts)
        XCTAssertEqual(page.rows.map(\.key), common + ["pikpak"])
        XCTAssertEqual(page.others.map(\.key), ["pixiv", "mega"])
    }
}
