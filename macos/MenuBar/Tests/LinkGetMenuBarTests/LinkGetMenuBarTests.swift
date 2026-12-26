import Foundation
import XCTest
@testable import LinkGetMenuBarCore

final class LinkGetMenuBarTests: XCTestCase {
    func testMenuBarBadgeCountsOnlyRunningDownloads() {
        var state = MenuBarState()
        let link = DetectedLink(url: "https://example.org/video", kind: .genericWeb, site: "Example")
        state.recordClipboardDetection([link])
        XCTAssertEqual(state.menuBarBadgeCount, 0)

        let statuses: [TaskStatus] = [.queued, .running, .running, .completed, .failed, .cancelled]
        state.replaceTasks(statuses.map {
            DownloadTaskItem(url: link.url, title: "Video", site: link.site, status: $0)
        })
        state.recordClipboardDetection([link])
        XCTAssertEqual(state.menuBarBadgeCount, 2)
        state.markClipboardSeen()
        XCTAssertEqual(state.menuBarBadgeCount, 2)
        XCTAssertEqual(state.pendingClipboardLinks, [link])
    }

    // MARK: - Localization (U05)

    func testLocalizationCoversEveryKeyInBothChineseAndEnglish() {
        for key in L10nKey.allCases {
            let zh = L10n.text(key, lang: .zh)
            let en = L10n.text(key, lang: .en)
            XCTAssertFalse(zh.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty, "Missing ZH for \(key)")
            XCTAssertFalse(en.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty, "Missing EN for \(key)")
        }

        XCTAssertEqual(AppLanguage.system.resolved(preferredLanguages: ["zh-Hans-CN", "en-US"]), .zh)
        XCTAssertEqual(AppLanguage.system.resolved(preferredLanguages: ["en-US"]), .en)
        XCTAssertEqual(AppLanguage.zh.resolved(preferredLanguages: ["en-US"]), .zh)
        XCTAssertEqual(AppLanguage.en.resolved(preferredLanguages: ["zh-Hans-CN"]), .en)
    }

    // MARK: - Link & Share Text Detection

    func testDetectsSocialShareTextChannelsMagnetThunderTorrentTelegramAndPanWithPasscode() {
        let bilibiliShare = "【精选教程】https://www.bilibili.com/video/BV1xx411c7mD/ 复制打开"
        let bili = LinkDetector.detect(in: bilibiliShare)
        XCTAssertEqual(bili?.kind, .socialMedia)
        XCTAssertEqual(bili?.site, "Bilibili")
        XCTAssertEqual(bili?.url, "https://www.bilibili.com/video/BV1xx411c7mD/")
        XCTAssertEqual(bili?.localizedKindLabel(lang: .zh), "音视频平台")
        XCTAssertEqual(bili?.localizedKindLabel(lang: .en), "Media")

        let channels = LinkDetector.detect(in: "看这个视频号 https://weixin.qq.com/sph/AbCdEf123456。")
        XCTAssertEqual(channels?.kind, .weixinChannels)
        XCTAssertEqual(channels?.site, "WeChat Channels")
        XCTAssertEqual(channels?.url, "https://weixin.qq.com/sph/AbCdEf123456")

        let magnet = LinkDetector.detect(in: "magnet:?xt=urn:btih:0123456789abcdef0123456789abcdef01234567&dn=Sample")
        XCTAssertEqual(magnet?.kind, .magnet)
        XCTAssertEqual(magnet?.site, "Magnet")

        let thunder = LinkDetector.detect(in: "thunder://QUFodHRwOi8vZXhhbXBsZS5jb20vYS5tcDRaWg==")
        XCTAssertEqual(thunder?.kind, .thunder)
        XCTAssertEqual(thunder?.site, "Thunder")

        let torrent = LinkDetector.detect(in: "/Users/test/Downloads/sample.torrent")
        XCTAssertEqual(torrent?.kind, .torrentFile)
        XCTAssertEqual(torrent?.site, "BitTorrent")

        let tg = LinkDetector.detect(in: "https://t.me/design_engineering_archive/42")
        XCTAssertEqual(tg?.kind, .telegram)
        XCTAssertEqual(tg?.site, "Telegram")

        let baidu = LinkDetector.detect(in: "链接: https://pan.baidu.com/s/1AbCdEfGhIj 提取码: ab9x 复制这段内容")
        XCTAssertEqual(baidu?.kind, .panShare)
        XCTAssertEqual(baidu?.site, "Baidu Pan")
        XCTAssertEqual(baidu?.url, "https://pan.baidu.com/s/1AbCdEfGhIj")
        XCTAssertEqual(baidu?.passcode, "ab9x")

        let quark = LinkDetector.detect(in: "https://pan.quark.cn/s/9876543210ab?pwd=xy12")
        XCTAssertEqual(quark?.kind, .panShare)
        XCTAssertEqual(quark?.site, "Quark Pan")
        XCTAssertEqual(quark?.passcode, "xy12")

        // Generic web URL is detected as genericWeb (not auto-triggered by default clipboard watcher)
        let web = LinkDetector.detect(in: "https://example.org/blog/post")
        XCTAssertEqual(web?.kind, .genericWeb)
        XCTAssertEqual(web?.isSupportedByDefault, false)

        // Unsafe schemes rejected
        XCTAssertNil(LinkDetector.detect(in: "file:///etc/passwd"))
        XCTAssertNil(LinkDetector.detect(in: "javascript:alert(1)"))
        XCTAssertNil(LinkDetector.detect(in: "plain note without links"))
    }

    func testRedactsSensitiveQueryParamsCookiesJSONAndCredentials() {
        let raw = #"Error https://user:secretpass@api.example.com/v?SESSDATA=abc123&hy_token=tok999&ok=1 Cookie: bili_jct=csrf888 {"api_hash":"deadbeef12345678"} Bearer jwt_secret_token"#
        let redacted = LinkDetector.redactSensitive(raw)
        XCTAssertFalse(redacted.contains("secretpass"))
        XCTAssertFalse(redacted.contains("abc123"))
        XCTAssertFalse(redacted.contains("tok999"))
        XCTAssertFalse(redacted.contains("csrf888"))
        XCTAssertFalse(redacted.contains("deadbeef12345678"))
        XCTAssertFalse(redacted.contains("jwt_secret_token"))
        XCTAssertTrue(redacted.contains("<redacted>"))
        XCTAssertTrue(redacted.contains("ok=1"))
    }

    // MARK: - CLI Command Builder

    func testQuickSaveCommandBuilderIncludesAllFlagsAndDoubleDashSeparator() throws {
        let opts = QuickSaveOptions(
            mode: .video,
            destination: .folder,
            folderPath: "/Users/test/Downloads",
            quality: .q1080p,
            codec: .size,
            subfolder: .siteAuthor,
            allowHDR: false,
            saveCover: true,
            embedCover: true,
            saveSubs: true,
            subLangs: "zh,orig",
            embedSubs: true,
            gif: true,
            danmaku: true,
            gdriveBackup: true,
            proxy: "http://127.0.0.1:7890",
            selectedItems: "1,3-5"
        )
        let args = try CommandBuilder.buildQuickSaveArguments(
            url: "https://www.bilibili.com/video/BV1xx411c7mD",
            options: opts
        )
        XCTAssertEqual(args, [
            "--as", "video",
            "--folder", "/Users/test/Downloads",
            "--subfolder", "site-author",
            "--quality", "1080p",
            "--codec", "size",
            "--no-hdr",
            "--save-cover",
            "--embed-cover",
            "--save-subs",
            "--sub-langs", "zh,orig",
            "--embed-subs",
            "--gif",
            "--danmaku", "ass",
            "--upload-gdrive",
            "--items", "1,3-5",
            "--proxy", "http://127.0.0.1:7890",
            "--", "https://www.bilibili.com/video/BV1xx411c7mD",
        ])

        let photoPhotosArgs = try CommandBuilder.buildQuickSaveArguments(
            url: "https://x.com/user/status/1",
            options: QuickSaveOptions(mode: .photo, destination: .photos)
        )
        XCTAssertEqual(photoPhotosArgs, ["--as", "photo", "--photos", "--", "https://x.com/user/status/1"])

        let listArgs = try CommandBuilder.buildCollectionListArguments(
            url: "https://www.bilibili.com/video/BV1xx411c7mD",
            filter: "SwiftUI",
            afterCurrent: true,
            select: "2-4"
        )
        XCTAssertEqual(listArgs, [
            "list", "--json", "--filter", "SwiftUI", "--after-current", "--select", "2-4", "--",
            "https://www.bilibili.com/video/BV1xx411c7mD",
        ])

        let listDownloadArgs = try CommandBuilder.buildCollectionDownloadArguments(
            url: "https://www.bilibili.com/video/BV1xx411c7mD",
            filter: "SwiftUI",
            afterCurrent: true,
            select: "2-4",
            folderPath: "/tmp/episodes"
        )
        XCTAssertEqual(listDownloadArgs, [
            "list", "--json", "--download", "--filter", "SwiftUI", "--after-current", "--select", "2-4",
            "--folder", "/tmp/episodes", "--", "https://www.bilibili.com/video/BV1xx411c7mD",
        ])

        let panArgs = try CommandBuilder.buildPanListArguments(
            url: "https://pan.baidu.com/s/1abc",
            passcode: "ab12",
            keyword: "design"
        )
        XCTAssertEqual(panArgs, ["pan", "search", "--json", "--passcode", "ab12", "--", "https://pan.baidu.com/s/1abc", "design"])

        let btArgs = try CommandBuilder.buildTorrentDownloadArguments(
            target: "magnet:?xt=urn:btih:0123456789abcdef0123456789abcdef01234567",
            select: "1,2",
            folderPath: "/tmp/out"
        )
        XCTAssertEqual(btArgs, [
            "bt", "get", "--json", "--select", "1,2", "--folder", "/tmp/out", "--",
            "magnet:?xt=urn:btih:0123456789abcdef0123456789abcdef01234567",
        ])

        let tgArgs = try CommandBuilder.buildTelegramScanArguments(
            target: "t.me/sample_channel",
            mediaType: .video,
            keyword: "keynote"
        )
        XCTAssertEqual(tgArgs, ["tg", "scan", "--json", "--type", "video", "--keyword", "keynote", "--", "t.me/sample_channel"])

        let tgGetArgs = try CommandBuilder.buildTelegramDownloadArguments(
            target: "t.me/sample_channel",
            select: "1,3-5",
            folderPath: "/tmp/tg-out",
            mediaType: .video,
            proxy: "http://127.0.0.1:7890"
        )
        XCTAssertEqual(tgGetArgs, [
            "tg", "get", "--json", "--type", "video", "--select", "1,3-5", "--folder", "/tmp/tg-out",
            "--proxy", "http://127.0.0.1:7890", "--", "t.me/sample_channel",
        ])

        // sniff, read, and inspect must NOT pass --proxy (unsupported CLI flag; proxy is passed via env)
        let sniffWithProxy = try CommandBuilder.buildQuickSaveArguments(
            url: "https://example.com/watch",
            options: QuickSaveOptions(mode: .sniff, proxy: "http://127.0.0.1:7890")
        )
        XCTAssertEqual(sniffWithProxy, ["sniff", "--json", "--", "https://example.com/watch"])

        let readWithProxy = try CommandBuilder.buildQuickSaveArguments(
            url: "https://www.youtube.com/watch?v=abc",
            options: QuickSaveOptions(mode: .read, danmaku: true, proxy: "http://127.0.0.1:7890")
        )
        XCTAssertEqual(readWithProxy, ["read", "--json", "--danmaku", "--", "https://www.youtube.com/watch?v=abc"])

        let inspectArgs = try CommandBuilder.buildInspectArguments(url: "https://www.youtube.com/watch?v=abc")
        XCTAssertEqual(inspectArgs, ["inspect", "--json", "--", "https://www.youtube.com/watch?v=abc"])
        XCTAssertEqual(CommandBuilder.buildGDriveLoginArguments(), ["cloud", "login", "--json"])
    }

    func testCommandBuilderRejectsFlagInjectionAndValidatesCredentials() {
        XCTAssertThrowsError(try CommandBuilder.buildQuickSaveArguments(url: "--exec=id"))
        XCTAssertThrowsError(try CommandBuilder.buildQuickSaveArguments(url: "file:///etc/passwd"))
        XCTAssertThrowsError(try CommandBuilder.buildQuickSaveArguments(
            url: "https://example.com/v",
            options: QuickSaveOptions(destination: .folder, folderPath: "")
        )) { error in
            XCTAssertEqual(error as? CommandBuilderError, .missingFolderPath)
        }
        XCTAssertThrowsError(try CommandBuilder.buildQuickSaveArguments(
            url: "https://example.com/v",
            options: QuickSaveOptions(proxy: "--bad-flag")
        ))
        XCTAssertThrowsError(try CommandBuilder.buildQuickSaveArguments(
            url: "https://example.com/v\n--evil"
        ))
        XCTAssertThrowsError(try CommandBuilder.buildTorrentInspectArguments(target: "--evil"))
        XCTAssertThrowsError(try CommandBuilder.buildTelegramSetupArguments(apiID: "abc", apiHash: "short"))

        let validTg = try? CommandBuilder.buildTelegramSetupArguments(
            apiID: "20401234",
            apiHash: "0123456789abcdef0123456789abcdef"
        )
        XCTAssertEqual(validTg, [
            "tg", "setup", "--api-id", "20401234", "--api-hash", "0123456789abcdef0123456789abcdef", "--json",
        ])

        let validGDrive = #"{"installed":{"client_id":"123.apps.googleusercontent.com"}}"#.data(using: .utf8)!
        let invalidGDrive = #"{"foo":"bar"}"#.data(using: .utf8)!
        XCTAssertTrue(CommandBuilder.validateGDriveClientJSON(validGDrive))
        XCTAssertFalse(CommandBuilder.validateGDriveClientJSON(invalidGDrive))
    }

    // MARK: - Diagnosis Engine & 20-Tool MCP Catalog

    func testErrorDiagnoserCoversAllCodesBilingually() {
        for code in ErrorDiagnoser.allCodes {
            let zh = ErrorDiagnoser.card(for: code, lang: .zh)
            let en = ErrorDiagnoser.card(for: code, lang: .en)
            XCTAssertEqual(zh.code, code)
            XCTAssertEqual(en.code, code)
            XCTAssertFalse(zh.title.isEmpty)
            XCTAssertFalse(en.title.isEmpty)
            XCTAssertFalse(zh.steps.isEmpty)
            XCTAssertFalse(en.steps.isEmpty)
        }
        let weixinDiag = ErrorDiagnoser.diagnose(rawError: "weixin hy_token missing", lang: .zh)
        XCTAssertEqual(weixinDiag.code, "weixin_hy_token_missing")
        XCTAssertEqual(weixinDiag.fixAction, .loginWeixin)
        XCTAssertEqual(weixinDiag.primaryActionLabel(lang: .zh), "微信扫码授权")
        XCTAssertEqual(weixinDiag.primaryActionSubtitle(lang: .zh), "通过腾讯元宝授权通道")
        XCTAssertEqual(weixinDiag.primaryActionSymbol, "qrcode")
        XCTAssertEqual(weixinDiag.badgeTitle(lang: .zh), "需要处理")
        XCTAssertFalse(weixinDiag.plainReason.contains("免抓包"))
        XCTAssertTrue(weixinDiag.plainReason.contains("无需额外工具"))

        let proxyDiag = ErrorDiagnoser.diagnose(rawError: "connection timed out", url: "https://www.youtube.com/watch?v=1", lang: .zh)
        XCTAssertEqual(proxyDiag.code, "proxy_overseas_timeout")
        XCTAssertEqual(proxyDiag.primaryActionLabel(lang: .zh), "打开代理设置")
        XCTAssertEqual(proxyDiag.primaryActionSymbol, "network")
        XCTAssertEqual(proxyDiag.badgeTitle(lang: .zh), "连接问题")
        XCTAssertTrue(proxyDiag.steps.joined().contains("「设置」"))
        XCTAssertFalse(proxyDiag.steps.joined().contains("设置与体检"))
        XCTAssertTrue(ErrorDiagnoser.allCodes.contains("proxy_overseas_timeout"))
        XCTAssertFalse(ErrorDiagnoser.allCodes.contains("proxy_gfw_timeout"))

        let ytdlpDiag = ErrorDiagnoser.card(for: "ytdlp_outdated_extractor", lang: .en)
        XCTAssertEqual(ytdlpDiag.suggestedCommand, "linkget upgrade --engines")
    }

    func testDiagnosisNamesPostsWithoutMediaAndIgnoresDigitsInLinks() {
        let stderr = """
          No media found          No downloadable media on this X post or its direct quote.
          Hint                    内容已被删除、设为私密或分享链接已失效
        """
        let card = ErrorDiagnoser.diagnose(rawError: stderr, url: "https://x.com/someone/status/2135239289864966291", lang: .zh)
        XCTAssertEqual(card.code, "no_media_found")
        XCTAssertEqual(card.fixAction, .openOriginal)
        XCTAssertFalse(card.retryable)

        for id in ["2140152392898649662", "2140452392898649662", "2142952392898649662"] {
            let link = "https://x.com/someone/status/\(id)"
            XCTAssertEqual(ErrorDiagnoser.diagnose(rawError: "Failed to read \(link)", url: link, lang: .en).code, "unknown_error")
        }
        let link = "https://x.com/someone/status/1"
        XCTAssertEqual(ErrorDiagnoser.diagnose(rawError: "HTTP Error 404: gone", url: link, lang: .en).code, "media_unavailable_or_deleted")
        XCTAssertEqual(ErrorDiagnoser.diagnose(rawError: "HTTP Error 429", url: link, lang: .en).code, "generic_rate_limit")
        XCTAssertEqual(ErrorDiagnoser.diagnose(rawError: "connection timed out", url: link, lang: .en).code, "proxy_overseas_timeout")
    }

    func testHonestQRStateLocalizedSitesAndZeroConsumerJargon() {
        // Fake linkget.local payload is strictly rejected
        let fakeSession = QRLoginSessionState(
            platformKey: "bilibili",
            platformTitle: "B站",
            qrPayloadURL: "https://linkget.local/qr-login/bilibili",
            phase: .waiting,
            remainingSeconds: 164
        )
        XCTAssertFalse(fakeSession.hasValidPayload)
        XCTAssertEqual(fakeSession.formattedCountdown, "2:44")

        let validSession = QRLoginSessionState(
            platformKey: "bilibili",
            platformTitle: "B站",
            qrPayloadURL: "https://passport.bilibili.com/h5-app/passport/login/scan?qrcode_key=abc",
            phase: .waiting,
            remainingSeconds: 65
        )
        XCTAssertTrue(validSession.hasValidPayload)
        XCTAssertEqual(validSession.formattedCountdown, "1:05")

        // Localized platform names in Chinese
        XCTAssertEqual(LinkDetector.localizedSiteName("Baidu Pan", lang: .zh), "百度网盘")
        XCTAssertEqual(LinkDetector.localizedSiteName("Quark Pan", lang: .zh), "夸克网盘")
        XCTAssertEqual(LinkDetector.localizedSiteName("WeChat Channels", lang: .zh), "视频号")
        XCTAssertEqual(LinkDetector.localizedSiteName("Baidu Pan", lang: .en), "Baidu Pan")

        // Zero developer jargon in consumer localization
        XCTAssertFalse(L10n.text(.librarySubtitle, lang: .zh).contains("SQLite"))
        XCTAssertFalse(L10n.text(.settingsLaunchAtLoginHint, lang: .zh).contains("SMAppService"))
        XCTAssertFalse(L10n.text(.accountsSubtitle, lang: .zh).contains("AES-GCM"))
        XCTAssertFalse(L10n.text(.themeDark, lang: .zh).contains("黑曜石"))
        XCTAssertFalse(L10n.text(.themeLight, lang: .zh).contains("瑞士"))
        XCTAssertEqual(L10n.text(.engineReady, lang: .zh), "引擎就绪")
        XCTAssertEqual(L10n.text(.readOnlyBadge, lang: .zh), "只读")
    }

    func testMCPCatalogHasAll20Tools() {
        XCTAssertEqual(MCPToolCatalog.tools.count, 20)
    }

    func testReadmesCarryTheSamePromptAsTheApp() throws {
        let repo = URL(fileURLWithPath: #filePath).pathComponents.dropLast(5).joined(separator: "/")
        for (file, lang) in [("README.md", ResolvedLanguage.en), ("README.zh-CN.md", .zh)] {
            let readme = try String(contentsOfFile: "\(repo)/\(file)", encoding: .utf8)
            XCTAssertTrue(readme.contains(MCPToolCatalog.setupPrompt(binaryPath: "linkget", lang: lang)), file)
        }
    }

    // MARK: - JSON Parsers

    func testParsesInspectCollectionAuthDiagnosisCloudTorrentTelegramAndProgress() throws {
        let inspectJSON = """
        {
          "url": "https://www.youtube.com/watch?v=abc",
          "site": "youtube",
          "title": "Demo Video",
          "author": "Creator",
          "duration_seconds": 125,
          "formats": [
            {"format_id": "137", "label": "1080p H.264", "height": 1080, "fps": 60, "vcodec": "h264", "filesize_bytes": 12345678}
          ]
        }
        """.data(using: .utf8)!
        let summary = try JSONParsers.parseInspectJSON(inspectJSON)
        XCTAssertEqual(summary.title, "Demo Video")
        XCTAssertEqual(summary.durationText, "02:05")
        XCTAssertEqual(summary.formats.count, 1)
        XCTAssertEqual(summary.formats[0].fps, 60)

        let collectionJSON = """
        {"title": "Playlist", "site": "bilibili", "url": "https://www.bilibili.com/video/BV1", "current_index": 2,
         "entries": [{"index": 1, "title": "Ep 1", "duration_seconds": 60}, {"index": 2, "title": "Ep 2", "duration_seconds": 90}]}
        """.data(using: .utf8)!
        let collection = try JSONParsers.parseCollectionJSON(collectionJSON)
        XCTAssertEqual(collection.episodes.count, 2)
        XCTAssertTrue(collection.episodes[1].isCurrent)

        let authJSON = #"{"sites": {"weixin": {"ready": true}, "bilibili": {"connected": false}}}"#.data(using: .utf8)!
        let authMap = try JSONParsers.parseAuthStatusJSON(authJSON)
        XCTAssertEqual(authMap["weixin"], true)
        XCTAssertEqual(authMap["bilibili"], false)

        let authPlatformsJSON = #"{"platforms": [{"key": "weixin", "connected": true}, {"key": "telegram", "connected": false}]}"#.data(using: .utf8)!
        let authPlatformsMap = try JSONParsers.parseAuthStatusJSON(authPlatformsJSON)
        XCTAssertEqual(authPlatformsMap["weixin"], true)
        XCTAssertEqual(authPlatformsMap["telegram"], false)
        XCTAssertEqual(CommandBuilder.buildAuthStatusArguments(), ["auth", "status", "--json"])

        let diagJSON = """
        {"diagnosis": {"code": "bilibili_vip_or_4k_login", "title": "Need QR", "plain_reason": "4K requires sign-in", "steps": ["Scan QR"], "suggested_command": "linkget auth bilibili --qr", "retryable": true}}
        """.data(using: .utf8)!
        let diag = try JSONParsers.parseDiagnosisJSON(diagJSON, lang: .en)
        XCTAssertEqual(diag.code, "bilibili_vip_or_4k_login")
        XCTAssertEqual(diag.fixAction, .loginBilibiliQR)

        let panJSON = """
        {"provider": "baidu", "title": "Assets", "url": "https://pan.baidu.com/s/1", "passcode": "abcd",
         "files": [{"index": 1, "name": "video.mp4", "path": "/video.mp4", "is_dir": false, "size": 2048}]}
        """.data(using: .utf8)!
        let tree = try JSONParsers.parsePanTreeJSON(panJSON)
        XCTAssertEqual(tree.files.count, 1)
        XCTAssertEqual(tree.passcode, "abcd")

        let btJSON = """
        {"torrent": {"name": "Sample", "info_hash": "abc123", "is_private": true, "no_seed": true,
         "files": [{"index": 1, "path": "a.mkv", "size": 4096}]}}
        """.data(using: .utf8)!
        let bt = try JSONParsers.parseTorrentInspectJSON(btJSON)
        XCTAssertTrue(bt.isPrivate)
        XCTAssertTrue(bt.noSeedEnforced)
        XCTAssertEqual(bt.totalBytes, 4096)

        let tgJSON = """
        {"dialog": {"title": "Dev Channel", "kind": "channel"}, "private_dm_refused": true,
         "items": [{"index": 1, "file_name": "demo.mp4", "kind": "video", "size": 1024, "duration_seconds": 30}]}
        """.data(using: .utf8)!
        let tg = try JSONParsers.parseTelegramScanJSON(tgJSON)
        XCTAssertEqual(tg.dialogTitle, "Dev Channel")
        XCTAssertTrue(tg.privateDMRefused)
        XCTAssertEqual(tg.items[0].durationText, "00:30")

    }

    func testProgressLinesMoveTheTaskAndStayOutOfErrors() throws {
        var state = MenuBarState()
        state.enqueueTask(id: "a", url: "https://pan.baidu.com/s/1abc")
        _ = state.startQueuedTasks()
        func apply(_ json: String) throws {
            state.applyProgress(taskID: "a", update: try XCTUnwrap(JSONParsers.parseProgressLine("linkget-progress " + json)))
        }
        try apply(#"{"phase": "Preparing", "bytes": 0, "percent": null}"#)
        XCTAssertEqual(state.tasks[0].progress, 0)
        XCTAssertEqual(ByteFormatting.activity(state.tasks[0].phase, lang: .zh), "正在准备…")
        try apply(#"{"phase": "Downloading", "bytes": 1048576, "size": 4194304, "percent": 25, "speed": 524288, "eta": 75}"#)
        XCTAssertEqual(state.tasks[0].progress, 0.25)
        XCTAssertEqual(state.tasks[0].speedText, "512.0 KB/s")
        XCTAssertEqual(state.tasks[0].sizeText, "1.0 MB / 4.0 MB")
        XCTAssertEqual(ByteFormatting.remaining(state.tasks[0].etaText, lang: .zh), "剩 1 分钟")
        // The sound of a video downloads second and must not pull the bar back.
        try apply(#"{"phase": "Downloading", "bytes": 1048576, "percent": 1, "speed": 0}"#)
        XCTAssertEqual(state.tasks[0].progress, 0.25)
        XCTAssertEqual(state.tasks[0].etaText, "")
        try apply(#"{"phase": "Verifying", "bytes": 4194304, "percent": 99}"#)
        XCTAssertEqual(state.tasks[0].sizeText, "")
        XCTAssertEqual(state.tasks[0].progress, 0.99)
        XCTAssertNil(JSONParsers.parseProgressLine("  Title  Save 50% today"))
        XCTAssertEqual(JSONParsers.withoutProgress("linkget-progress {}\nError: no\nlinkget-progress {}\n"), "Error: no\n")
    }

    func testBaiduRefusalQuotesBaiduAndNamesTheFile() {
        func card(_ message: String) -> DiagnosisCard {
            var state = MenuBarState()
            state.enqueueTask(id: "a", url: "https://pan.baidu.com/s/1abc")
            state.failTask(taskID: "a", error: message)
            return ErrorDiagnoser.card(for: state.tasks[0], lang: .zh)
        }
        let refused = card("JSON-RPC error -32603: baidu: Baidu refused to copy the shared file to your drive (code 111) 当前还有未完成的任务")
        XCTAssertEqual(refused.code, "baidu_copy_refused")
        XCTAssertTrue(refused.plainReason.hasSuffix("百度的回复：(code 111) 当前还有未完成的任务"), refused.plainReason)
        XCTAssertEqual(refused.fixAction, .retryTask)
        XCTAssertEqual(card("baidu: Baidu refused to copy the shared file to your drive (code 4) too many attempts").code, "baidu_copy_refused")
        XCTAssertFalse(LinkDetector.redactSensitive("transfer?bdstoken=abc123 randsk=abc123").contains("abc123"))
        XCTAssertEqual(card("JSON-RPC error -32603: baidu: your Baidu Netdisk is out of space, so the shared file cannot be copied to it").code, "baidu_drive_full")
        let unknown = card("JSON-RPC error -32603: something odd")
        XCTAssertEqual(unknown.code, "unknown_error")
        XCTAssertEqual(unknown.plainReason, "LinkGet 收到的原因：something odd")
        XCTAssertEqual(unknown.fixAction, .retryTask)

        let files = ["a.mp4", "b.mp4"].enumerated().map { CloudFileEntry(index: $0, selectIndex: $0 + 1, name: $1, path: "/" + $1, isDir: false, sizeBytes: 1, modifiedAt: "") }
        let tree = CloudTreeResult(provider: "baidu", shareTitle: "", shareURL: "", passcode: "", files: files)
        XCTAssertEqual(tree.saveTitle(for: [2], lang: .zh), "b.mp4")
        XCTAssertEqual(tree.displayTitle(lang: .en), "a.mp4 and 1 more")
        XCTAssertEqual(tree.saveTitle(for: [1, 2], lang: .zh), "a.mp4 等 2 个文件")
    }

    // MARK: - Clipboard Dedup, Compact Range & State Store

    func testClipboardTrackerCompactRangesAndSettingsPersistence() throws {
        var tracker = ClipboardTracker(initialChangeCount: 10)
        XCTAssertEqual(tracker.poll(changeCount: 10, contents: "https://www.youtube.com/watch?v=1"), [])
        let first = tracker.poll(changeCount: 11, contents: "https://www.youtube.com/watch?v=1")
        XCTAssertEqual(first.map(\.site), ["YouTube"])
        XCTAssertEqual(tracker.poll(changeCount: 12, contents: "Watch: https://www.youtube.com/watch?v=1"), [])
        let more = tracker.poll(changeCount: 13, contents: "https://www.youtube.com/watch?v=1\nhttps://example.org/about\nhttps://b23.tv/abc")
        XCTAssertEqual(more.map(\.url), ["https://www.youtube.com/watch?v=1", "https://b23.tv/abc"])

        XCTAssertEqual(ByteFormatting.compactIndexRange([1, 2, 4, 5, 6, 9]), "1-2,4-6,9")

        var state = MenuBarState()
        let task = state.enqueueTask(id: "job-1", url: "https://weixin.qq.com/sph/abc", title: "Demo", site: "WeChat Channels")
        state.failTask(taskID: task.id, error: "weixin hy_token missing token=secret999")
        XCTAssertEqual(state.tasks[0].diagnosisCode, "weixin_hy_token_missing")
        XCTAssertFalse(state.tasks[0].errorMessage?.contains("secret999") ?? true)

        let tempDir = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        defer { try? FileManager.default.removeItem(at: tempDir) }
        let settingsURL = tempDir.appendingPathComponent("menubar-settings.json")
        var settings = MenuBarSettings()
        settings.language = .zh
        settings.theme = .dark
        settings.launchAtLogin = true
        settings.hasCompletedOnboarding = true
        settings.hotkey = .shiftCommandL
        try SettingsStorage.save(settings, to: settingsURL)
        let loaded = SettingsStorage.load(from: settingsURL)
        XCTAssertEqual(loaded, settings)
    }

    // MARK: - Round 3 P0 Real CLI Fixture Replay Tests

    func testRealPythonInspectNestedMetadataRejectedCollectionListMergeAndStaleGuard() throws {
        // 1. Real Python `inspect --json` with nested `metadata` dict (no top-level title/author/duration)
        let nestedInspectJSON = """
        {
          "schema_version": "1",
          "ok": true,
          "url": "https://www.bilibili.com/video/BV1xx411c7mD/?p=2",
          "site": "Bilibili",
          "kind": "video",
          "probe_status": "probed_metadata",
          "metadata": {
            "title": "SwiftUI Concurrency Deep Dive",
            "uploader": "Systems Lab",
            "duration": 1122,
            "formats": [
              {"format_id": "4k-hdr", "label": "4K UHD", "height": 2160, "fps": 60, "vcodec": "hevc", "filesize_bytes": 412800000, "recommended": true},
              {"format_id": "1080p", "label": "1080p", "height": 1080, "fps": 60, "vcodec": "h264", "filesize_bytes": 168400000}
            ]
          }
        }
        """.data(using: .utf8)!

        let parsedSingle = try JSONParsers.parseInspectJSON(nestedInspectJSON)
        XCTAssertEqual(parsedSingle.title, "SwiftUI Concurrency Deep Dive")
        XCTAssertEqual(parsedSingle.author, "Systems Lab")
        XCTAssertEqual(parsedSingle.durationText, "18:42")
        XCTAssertEqual(parsedSingle.formats.count, 2)
        XCTAssertTrue(parsedSingle.shouldFetchCollection(forURL: "https://www.bilibili.com/video/BV1xx411c7mD/?p=2"))

        // 2. Real Python `inspect --json` returning `probe_status: "rejected_collection"`
        let rejectedCollectionJSON = """
        {
          "schema_version": "1",
          "ok": false,
          "supported": false,
          "url": "https://www.bilibili.com/video/BV1xx411c7mD/?p=2",
          "site": "Bilibili",
          "probe_status": "rejected_collection"
        }
        """.data(using: .utf8)!
        let parsedRejected = try JSONParsers.parseInspectJSON(rejectedCollectionJSON)
        XCTAssertTrue(parsedRejected.isCollectionHint)
        XCTAssertTrue(parsedRejected.shouldFetchCollection(forURL: "https://www.bilibili.com/video/BV1xx411c7mD/?p=2"))

        // 3. Real Python `list --json` fixture
        let listJSON = """
        {
          "schema_version": "1",
          "ok": true,
          "command": "list",
          "site": "Bilibili",
          "kind": "collection",
          "title": "macOS Engineering Series",
          "url": "https://www.bilibili.com/video/BV1xx411c7mD/?p=2",
          "current_index": 2,
          "total_count": 4,
          "filtered_count": 4,
          "items": [
            {"index": 1, "title": "01. Intro to Swift", "duration_seconds": 600, "url": "https://www.bilibili.com/video/BV1xx411c7mD/?p=1"},
            {"index": 2, "title": "02. SwiftUI Concurrency", "duration_seconds": 900, "url": "https://www.bilibili.com/video/BV1xx411c7mD/?p=2"},
            {"index": 3, "title": "03. SwiftUI Layout", "duration_seconds": 800, "url": "https://www.bilibili.com/video/BV1xx411c7mD/?p=3"},
            {"index": 4, "title": "04. Keychain Security", "duration_seconds": 700, "url": "https://www.bilibili.com/video/BV1xx411c7mD/?p=4"}
          ]
        }
        """.data(using: .utf8)!
        let listing = try JSONParsers.parseCollectionJSON(listJSON)

        // 4. End-to-end replay: inspect -> merge collection -> filter -> select episodes -> save argv -> URL switch -> stale ignored
        var session = InspectSessionState()
        let urlA = "https://www.bilibili.com/video/BV1xx411c7mD/?p=2"
        session.setURL(urlA)
        let req1 = session.beginInspect()

        // Manual Popover quality preset (.q1080p) must NOT be silently overridden by formats.first
        XCTAssertTrue(session.applyInspectResult(parsedSingle, forURL: urlA, requestID: req1, manualQualityPreset: .q1080p))
        XCTAssertEqual(session.selectedFormatID, "")

        XCTAssertTrue(session.mergeCollection(listing, forURL: urlA, requestID: req1))
        session.inspectorTab = .collection
        session.collectionAfterCurrent = true
        session.collectionFilter = "SwiftUI"
        XCTAssertEqual(session.filteredEpisodes.map(\.index), [2, 3])
        session.selectedEpisodeIndices = [2, 3, 4]
        XCTAssertEqual(session.effectiveSelectedEpisodeIndices, [2, 3])

        let saveArgs = try session.buildSaveArguments(
            options: QuickSaveOptions(destination: .folder, folderPath: "/tmp/bili"),
            defaultFolderPath: "/tmp/bili"
        )
        XCTAssertEqual(saveArgs, [
            "list", "--json", "--download",
            "--filter", "SwiftUI",
            "--after-current",
            "--select", "2-3",
            "--folder", "/tmp/bili",
            "--", urlA,
        ])

        // URL switch invalidates stale inspection & selections immediately
        let urlB = "https://www.youtube.com/watch?v=other"
        session.setURL(urlB)
        XCTAssertNil(session.summary)
        XCTAssertNil(session.inspectedURL)
        XCTAssertTrue(session.selectedEpisodeIndices.isEmpty)

        // Stale response from req1 (or for urlA) MUST be ignored
        XCTAssertFalse(session.applyInspectResult(parsedSingle, forURL: urlA, requestID: req1))
        XCTAssertFalse(session.mergeCollection(listing, forURL: urlA, requestID: req1))
        XCTAssertNil(session.summary)
    }

    func testStreamingQRLoginArgumentsNDJSONParserAndAuthLogoutArguments() throws {
        // Exact single-process streaming `--qr-stream --json` commands
        XCTAssertEqual(try CommandBuilder.buildBilibiliQRLoginArguments(), ["auth", "bilibili", "--qr", "--qr-stream", "--json"])
        XCTAssertEqual(try CommandBuilder.buildPanLoginQRArguments(provider: "baidu"), ["pan", "login", "--qr-stream", "--json", "--", "baidu"])
        XCTAssertEqual(try CommandBuilder.buildPanLoginQRArguments(provider: "quark"), ["pan", "login", "--qr-stream", "--json", "--", "quark"])
        XCTAssertEqual(CommandBuilder.buildTelegramLoginQRArguments(), ["tg", "login", "--qr", "--qr-stream", "--json"])

        // Backwards-compatible non-streaming flags still valid
        XCTAssertEqual(try CommandBuilder.buildBilibiliQRLoginArguments(stream: false, noPoll: true), ["auth", "bilibili", "--qr", "--no-poll", "--json"])
        XCTAssertEqual(try CommandBuilder.buildBilibiliQRLoginArguments(stream: false, noPoll: false, pollSessionID: "bili_key_1"), ["auth", "bilibili", "--qr", "--poll", "bili_key_1", "--json"])
        XCTAssertEqual(try CommandBuilder.buildPanLoginQRArguments(provider: "baidu", stream: false, noPoll: true), ["pan", "login", "--no-poll", "--json", "--", "baidu"])
        XCTAssertEqual(CommandBuilder.buildTelegramLoginQRArguments(stream: false, noPoll: true), ["tg", "login", "--qr", "--no-poll", "--json"])

        // Real Sign Out command
        XCTAssertEqual(try CommandBuilder.buildAuthLogoutArguments(platform: "bilibili"), ["auth", "logout", "bilibili", "--json"])
        XCTAssertThrowsError(try CommandBuilder.buildAuthLogoutArguments(platform: "--all"))

        // Parse NDJSON stream events: Baidu image QR (`qr_is_image: true`) -> scanned -> confirmed
        let baiduQRLine = #"{"event":"qr","provider":"baidu","status":"waiting","qr_url":"https://passport.baidu.com/v2/api/qrcode?sign=demo123","qr_is_image":true,"session_id":"bd_sess_1","expires_in":120}"#
        let baiduEvent = JSONParsers.parseQRStreamLine(baiduQRLine)
        XCTAssertEqual(baiduEvent, .qr(
            qrURL: "https://passport.baidu.com/v2/api/qrcode?sign=demo123",
            qrIsImage: true,
            sessionID: "bd_sess_1",
            expiresIn: 120,
            userCode: ""
        ))
        let baiduSession = QRLoginSessionState(
            platformKey: "baidu",
            platformTitle: "Baidu Pan",
            qrPayloadURL: "https://passport.baidu.com/v2/api/qrcode?sign=demo123",
            qrIsImage: true,
            sessionID: "bd_sess_1",
            phase: .waiting,
            remainingSeconds: 120
        )
        XCTAssertTrue(baiduSession.qrIsImage)
        XCTAssertTrue(baiduSession.hasValidPayload)

        // Parse NDJSON stream events: Telegram / Bilibili vector QR (`qr_is_image: false`)
        let tgQRLine = #"{"event":"qr","provider":"telegram","status":"waiting","qr_url":"tg://login?token=abc","qr_is_image":false,"session_id":"tg_123","expires_in":60}"#
        XCTAssertEqual(JSONParsers.parseQRStreamLine(tgQRLine), .qr(
            qrURL: "tg://login?token=abc",
            qrIsImage: false,
            sessionID: "tg_123",
            expiresIn: 60,
            userCode: ""
        ))

        // Status transitions: scanned -> confirmed -> expired -> error
        XCTAssertEqual(
            JSONParsers.parseQRStreamLine(#"{"event":"status","provider":"bilibili","status":"scanned"}"#),
            .status(phase: .scanned, accountLabel: "", message: "")
        )
        XCTAssertEqual(
            JSONParsers.parseQRStreamLine(#"{"event":"status","provider":"bilibili","status":"confirmed","ok":true,"account_label":"CreatorVIP"}"#),
            .status(phase: .confirmed, accountLabel: "CreatorVIP", message: "")
        )
        XCTAssertEqual(
            JSONParsers.parseQRStreamLine(#"{"event":"status","provider":"baidu","status":"expired","ok":false}"#),
            .status(phase: .expired, accountLabel: "", message: "")
        )
        let errEvent = JSONParsers.parseQRStreamLine(#"{"event":"error","provider":"telegram","status":"failed","ok":false,"error":"session failed SESSDATA=secret123"}"#)
        if case .error(let msg) = errEvent {
            XCTAssertFalse(msg.contains("secret123"))
            XCTAssertTrue(msg.contains("<redacted>"))
        } else {
            XCTFail("Expected .error QRStreamEvent")
        }

        // Legacy QR init/poll parsers still work
        let biliInitJSON = #"{"ok":true,"url":"https://passport.bilibili.com/h5-app/passport/login/scan?qrcode_key=qk77","qrcode_key":"qk77"}"#.data(using: .utf8)!
        let biliInit = try JSONParsers.parseQRInitJSON(biliInitJSON)
        XCTAssertEqual(biliInit.sessionID, "qk77")
        XCTAssertFalse(biliInit.qrIsImage)

        // PikPak & Mega auth kinds must NEVER be fake QR
        let catalog = PlatformAccountStatus.defaultCatalog()
        XCTAssertEqual(catalog.first(where: { $0.key == "pikpak" })?.authKind, .accountSignIn)
        XCTAssertEqual(catalog.first(where: { $0.key == "mega" })?.authKind, .noLoginNeeded)
    }

    func testZeroBasedPanAndTorrentSelectionMappingAndExplicitSelectionGuard() throws {
        // 1. Real 0-based Go `pan ls --json` fixture WITHOUT `select_index`:
        //    index 0 = first file, index 1 = directory, index 2 = second file
        let goZeroBasedPanJSON = """
        {
          "schema_version": "1",
          "ok": true,
          "command": "pan ls",
          "provider": "baidu",
          "share_id": "1ZeroBased",
          "count": 3,
          "items": [
            {"index": 0, "name": "first.mp4", "path": "/first.mp4", "is_dir": false, "size": 1000},
            {"index": 1, "name": "Subfolder", "path": "/Subfolder", "is_dir": true, "size": 0},
            {"index": 2, "name": "second.pdf", "path": "/second.pdf", "is_dir": false, "size": 2000}
          ]
        }
        """.data(using: .utf8)!

        let parsedPan = try JSONParsers.parsePanListJSON(
            goZeroBasedPanJSON,
            sourceURL: "https://pan.baidu.com/s/1ZeroBased",
            sourcePasscode: "ab12"
        )
        XCTAssertEqual(parsedPan.files.count, 3)
        XCTAssertEqual(parsedPan.files[0].index, 0)
        XCTAssertEqual(parsedPan.files[0].selectIndex, 1)
        XCTAssertNil(parsedPan.files[1].selectIndex) // Directory has nil selectIndex!
        XCTAssertEqual(parsedPan.files[2].index, 2)
        XCTAssertEqual(parsedPan.files[2].selectIndex, 2)

        // Selecting file 0 -> `--select 1`
        let file0Sel = Set([parsedPan.files[0].selectIndex].compactMap { $0 })
        let panFile0Args = try CommandBuilder.buildPanDownloadArguments(
            url: parsedPan.shareURL,
            passcode: parsedPan.passcode,
            select: ByteFormatting.compactIndexRange(file0Sel),
            explicitSelection: true
        )
        XCTAssertEqual(panFile0Args, [
            "pan", "get", "--json", "--passcode", "ab12", "--select", "1", "--", "https://pan.baidu.com/s/1ZeroBased",
        ])

        // Selecting files 0 & 1 (index 0 and index 2) -> `--select 1-2`
        let bothFilesSel = Set([parsedPan.files[0].selectIndex, parsedPan.files[2].selectIndex].compactMap { $0 })
        let panBothArgs = try CommandBuilder.buildPanDownloadArguments(
            url: parsedPan.shareURL,
            select: ByteFormatting.compactIndexRange(bothFilesSel),
            explicitSelection: true
        )
        XCTAssertEqual(panBothArgs, [
            "pan", "get", "--json", "--select", "1-2", "--", "https://pan.baidu.com/s/1ZeroBased",
        ])

        // Selecting file 1 (second file) -> `--select 2`
        let file1Sel = Set([parsedPan.files[2].selectIndex].compactMap { $0 })
        let panFile1Args = try CommandBuilder.buildPanDownloadArguments(
            url: parsedPan.shareURL,
            select: ByteFormatting.compactIndexRange(file1Sel),
            explicitSelection: true
        )
        XCTAssertEqual(panFile1Args, [
            "pan", "get", "--json", "--select", "2", "--", "https://pan.baidu.com/s/1ZeroBased",
        ])

        // Explicit `select_index` from Python JSON is preferred when present
        let explicitPanJSON = """
        {
          "provider": "quark",
          "items": [
            {"index": 0, "name": "DirFirst", "path": "/DirFirst", "is_dir": true, "size": 0},
            {"index": 1, "select_index": 1, "name": "alpha.mkv", "path": "/alpha.mkv", "is_dir": false, "size": 5000},
            {"index": 2, "select_index": 2, "name": "beta.srt", "path": "/beta.srt", "is_dir": false, "size": 300}
          ]
        }
        """.data(using: .utf8)!
        let explicitPan = try JSONParsers.parsePanListJSON(explicitPanJSON, sourceURL: "https://pan.quark.cn/s/demo")
        XCTAssertNil(explicitPan.files[0].selectIndex)
        XCTAssertEqual(explicitPan.files[1].selectIndex, 1)
        XCTAssertEqual(explicitPan.files[2].selectIndex, 2)

        // 2. Real 0-based Go `bt inspect --json` fixture
        let goZeroBasedBTJSON = """
        {
          "torrent": {
            "name": "LinuxISO",
            "info_hash": "deadbeef",
            "files": [
              {"index": 0, "path": "distro.iso", "size": 4096},
              {"index": 1, "path": "SHA256SUMS", "size": 256}
            ]
          }
        }
        """.data(using: .utf8)!
        let bt = try JSONParsers.parseTorrentJSON(goZeroBasedBTJSON)
        XCTAssertEqual(bt.files[0].index, 0)
        XCTAssertEqual(bt.files[0].selectIndex, 1)
        XCTAssertEqual(bt.files[1].index, 1)
        XCTAssertEqual(bt.files[1].selectIndex, 2)

        // 2b. Exact real nested `linkget bt inspect --json` (`torrent.torrent.files` shape)
        let realNestedBTJSON = """
        {
          "schema_version": 1,
          "ok": true,
          "command": "bt inspect",
          "engine": "go",
          "torrent": {
            "provider": "torrent",
            "torrent": {
              "source_kind": "torrent_file",
              "name": "UbuntuPack",
              "infohash": "0123456789abcdef0123456789abcdef01234567",
              "private": true,
              "total_length": 4352,
              "files": [
                {"index": 0, "path": "UbuntuPack/ubuntu.iso", "length": 4096},
                {"index": 1, "path": "UbuntuPack/SHA256SUMS", "length": 256}
              ],
              "tree": {
                "name": "UbuntuPack",
                "path": "UbuntuPack",
                "is_dir": true,
                "children": []
              }
            },
            "policy": {
              "private": true,
              "no_upload": true,
              "drop_on_completion": true
            }
          }
        }
        """.data(using: .utf8)!
        let nestedBT = try JSONParsers.parseTorrentJSON(realNestedBTJSON)
        XCTAssertEqual(nestedBT.name, "UbuntuPack")
        XCTAssertEqual(nestedBT.infoHash, "0123456789abcdef0123456789abcdef01234567")
        XCTAssertTrue(nestedBT.isPrivate)
        XCTAssertTrue(nestedBT.noSeedEnforced)
        XCTAssertEqual(nestedBT.totalBytes, 4352)
        XCTAssertEqual(nestedBT.files.count, 2)
        XCTAssertEqual(nestedBT.files[0].index, 0)
        XCTAssertEqual(nestedBT.files[0].selectIndex, 1)
        XCTAssertEqual(nestedBT.files[0].path, "UbuntuPack/ubuntu.iso")
        XCTAssertEqual(nestedBT.files[1].index, 1)
        XCTAssertEqual(nestedBT.files[1].selectIndex, 2)
        XCTAssertEqual(nestedBT.files[1].path, "UbuntuPack/SHA256SUMS")

        let btFile0Args = try CommandBuilder.buildTorrentDownloadArguments(
            target: "magnet:?xt=urn:btih:deadbeef",
            select: ByteFormatting.compactIndexRange(Set([bt.files[0].selectIndex].compactMap { $0 })),
            explicitSelection: true
        )
        XCTAssertEqual(btFile0Args, [
            "bt", "get", "--json", "--select", "1", "--", "magnet:?xt=urn:btih:deadbeef",
        ])

        // 3. Empty explicit selection MUST throw (never silently omit --select and download ALL files!)
        XCTAssertThrowsError(try CommandBuilder.buildPanDownloadArguments(
            url: "https://pan.baidu.com/s/1ZeroBased",
            select: ByteFormatting.compactIndexRange([0]),
            explicitSelection: true
        )) { error in
            if case CommandBuilderError.emptySelection = error { return }
            XCTFail("Expected emptySelection, got \(error)")
        }

        XCTAssertThrowsError(try CommandBuilder.buildTorrentDownloadArguments(
            target: "magnet:?xt=urn:btih:deadbeef",
            select: "",
            explicitSelection: true
        )) { error in
            if case CommandBuilderError.emptySelection = error { return }
            XCTFail("Expected emptySelection, got \(error)")
        }
    }

    func testPanListPreservesSourceURLTaskReplaySnapshotCancelGuardAndRealHistoryFixture() throws {
        // 1. Real `pan ls --json` omits `url`, preserved from `sourceURL`
        let realPanJSON = """
        {
          "schema_version": "1",
          "ok": true,
          "command": "pan ls",
          "provider": "baidu",
          "share_id": "1ShareDemo",
          "count": 1,
          "items": [{"index": 1, "name": "clip.mp4", "path": "/clip.mp4", "is_dir": false, "size": 1024}]
        }
        """.data(using: .utf8)!
        let panTree = try JSONParsers.parsePanListJSON(
            realPanJSON,
            sourceURL: "https://pan.baidu.com/s/1ShareDemo",
            sourcePasscode: "xy99"
        )
        XCTAssertEqual(panTree.shareURL, "https://pan.baidu.com/s/1ShareDemo")
        XCTAssertEqual(panTree.passcode, "xy99")

        // 2. Replayable task snapshot + cancel guard prevents late complete/fail mutations
        var store = MenuBarState()
        let savedArgs = ["pan", "get", "--json", "--select", "1", "--folder", "/tmp/out", "--", "https://pan.baidu.com/s/1ShareDemo"]
        let task = store.enqueueTask(
            id: "pan-1",
            url: "https://pan.baidu.com/s/1ShareDemo",
            title: "ShareDemo (1)",
            site: "Baidu Pan",
            replayArguments: savedArgs,
            destinationLabel: "out",
            scopeSummary: "1 file"
        )
        XCTAssertEqual(task.replayArguments, savedArgs)
        XCTAssertEqual(task.destinationLabel, "out")
        XCTAssertEqual(task.scopeSummary, "1 file")

        store.cancelTask(taskID: "pan-1")
        XCTAssertEqual(store.tasks[0].status, .cancelled)
        store.completeTask(taskID: "pan-1", outputPath: "/tmp/out/clip.mp4")
        XCTAssertEqual(store.tasks[0].status, .cancelled)
        store.failTask(taskID: "pan-1", error: "late error")
        XCTAssertEqual(store.tasks[0].status, .cancelled)

        // 3. Real Python `history --json` with `local_paths`, nested `metadata`, and safe local `.md` preview loading
        let tempDir = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        try FileManager.default.createDirectory(at: tempDir, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: tempDir) }

        let mdFile = tempDir.appendingPathComponent("archived.md")
        try "# Real Offline Article\n\nSaved cleanly on disk.".write(to: mdFile, atomically: true, encoding: .utf8)

        let symlinkFile = tempDir.appendingPathComponent("link.md")
        try FileManager.default.createSymbolicLink(at: symlinkFile, withDestinationURL: mdFile)

        let escapedMDPath = mdFile.path.replacingOccurrences(of: "\\", with: "\\\\")
        let escapedSymPath = symlinkFile.path.replacingOccurrences(of: "\\", with: "\\\\")
        let realHistoryJSON = """
        {
          "schema_version": "1",
          "ok": true,
          "command": "history",
          "count": 2,
          "items": [
            {
              "id": 42,
              "canonical_url": "https://x.com/builder/status/123",
              "site": "X",
              "media_type": "article",
              "original_title": "Raw Title",
              "effective_title": "Local-First Architecture",
              "author": "@builder",
              "status": "completed",
              "folder_name": "Research",
              "local_paths": ["\(escapedMDPath)"],
              "filesize_bytes": 4096,
              "quality_summary": "Offline Bundle",
              "downloaded_at": "2026-12-20 20:00",
              "metadata": {"summary": "Concise AI takeaway"}
            },
            {
              "id": 43,
              "canonical_url": "https://example.com/sym",
              "site": "Web",
              "media_type": "article",
              "effective_title": "Symlink Test",
              "status": "completed",
              "local_paths": ["\(escapedSymPath)"],
              "metadata": {}
            }
          ]
        }
        """.data(using: .utf8)!

        let history = try JSONParsers.parseHistoryJSON(realHistoryJSON)
        XCTAssertEqual(history.count, 2)
        XCTAssertEqual(history[0].title, "Local-First Architecture")
        XCTAssertEqual(history[0].outputPath, mdFile.path)
        XCTAssertEqual(history[0].transcriptSummary, "Concise AI takeaway")
        XCTAssertTrue(history[0].previewMarkdown?.contains("Saved cleanly on disk.") ?? false)
        // Symlink MUST be refused by safe local preview loader
        XCTAssertNil(history[1].previewMarkdown)

        // 4. Compact URL display token
        XCTAssertEqual(
            LinkDetector.compactDisplayToken(for: "https://www.bilibili.com/video/BV1xx411c7mD/?p=2"),
            "bilibili.com › BV1xx411c7mD · P2"
        )
    }

    func testPanExplicitNullSelectIndexPreservedAndRefusesSelection() throws {
        // 1. Mixed items: explicit integer `select_index` alongside explicit `"select_index": null`
        //    MUST preserve `nil` on the second item and emit ONLY `--select 2`, NEVER `--select 2-3`.
        let mixedJSON = """
        {
          "schema_version": "1",
          "ok": true,
          "command": "pan search",
          "provider": "baidu",
          "share_id": "1SearchMix",
          "count": 2,
          "items": [
            {"index": 0, "select_index": 2, "name": "B.mp4", "path": "/B.mp4", "is_dir": false, "size": 200},
            {"index": 1, "select_index": null, "name": "nested-B.mp4", "path": "/sub/nested-B.mp4", "is_dir": false, "size": 200}
          ]
        }
        """.data(using: .utf8)!

        let mixed = try JSONParsers.parsePanListJSON(
            mixedJSON,
            sourceURL: "https://pan.baidu.com/s/1SearchMix"
        )
        XCTAssertEqual(mixed.files.count, 2)
        XCTAssertEqual(mixed.files[0].selectIndex, 2)
        XCTAssertTrue(mixed.files[0].isSelectable)
        XCTAssertNil(mixed.files[1].selectIndex)
        XCTAssertFalse(mixed.files[1].isSelectable)

        // Select All / toggle ignores items with selectIndex == nil
        XCTAssertEqual(mixed.selectableIndices, Set([2]))
        let afterToggleUnselectable = CloudTreeResult.togglingSelection(mixed.files[1], in: mixed.selectableIndices)
        XCTAssertEqual(afterToggleUnselectable, Set([2]))

        let mixedArgs = try CommandBuilder.buildPanDownloadArguments(
            url: mixed.shareURL,
            select: ByteFormatting.compactIndexRange(mixed.selectableIndices),
            explicitSelection: true
        )
        XCTAssertEqual(mixedArgs, [
            "pan", "get", "--json", "--select", "2", "--", "https://pan.baidu.com/s/1SearchMix",
        ])

        // Codable round-trip must also preserve selectIndex == nil
        let encoded = try JSONEncoder().encode(mixed)
        let decoded = try JSONDecoder().decode(CloudTreeResult.self, from: encoded)
        XCTAssertEqual(decoded.files[0].selectIndex, 2)
        XCTAssertNil(decoded.files[1].selectIndex)

        // 2. Single item with explicit `"select_index": null` yields nil and refuses selection
        let onlyNullJSON = """
        {
          "schema_version": "1",
          "ok": true,
          "command": "pan search",
          "provider": "baidu",
          "share_id": "1SearchNull",
          "count": 1,
          "items": [
            {"index": 0, "select_index": null, "name": "unmapped.mp4", "path": "/sub/unmapped.mp4", "is_dir": false, "size": 512}
          ]
        }
        """.data(using: .utf8)!

        let onlyNull = try JSONParsers.parsePanListJSON(
            onlyNullJSON,
            sourceURL: "https://pan.baidu.com/s/1SearchNull"
        )
        XCTAssertEqual(onlyNull.files.count, 1)
        XCTAssertNil(onlyNull.files[0].selectIndex)
        XCTAssertFalse(onlyNull.files[0].isSelectable)
        XCTAssertTrue(onlyNull.selectableIndices.isEmpty)
        XCTAssertTrue(CloudTreeResult.togglingSelection(onlyNull.files[0], in: []).isEmpty)

        XCTAssertThrowsError(try CommandBuilder.buildPanDownloadArguments(
            url: onlyNull.shareURL,
            select: ByteFormatting.compactIndexRange(onlyNull.selectableIndices),
            explicitSelection: true
        )) { error in
            if case CommandBuilderError.emptySelection = error { return }
            XCTFail("Expected emptySelection, got \(error)")
        }

        // 3. Direct CloudFileEntry(selectIndex: nil) respects explicit nil
        let directNull = CloudFileEntry(
            index: 1,
            selectIndex: nil,
            name: "direct.mp4",
            path: "/sub/direct.mp4",
            isDir: false,
            sizeBytes: 128
        )
        XCTAssertNil(directNull.selectIndex)
        XCTAssertFalse(directNull.isSelectable)
    }

    func testAuthStatusVerifyArgumentsAndExpiredAccountStateParsing() throws {
        XCTAssertEqual(CommandBuilder.buildAuthStatusArguments(), ["auth", "status", "--json"])
        XCTAssertEqual(CommandBuilder.buildAuthStatusArguments(verify: true), ["auth", "status", "--verify", "--json"])

        let expiredJSON = """
        {
          "schema_version": 1,
          "ok": true,
          "command": "auth status",
          "platforms": {
            "baidu": {"id": "baidu", "ready": false, "state": "expired"},
            "bilibili": {"id": "bilibili", "ready": true, "state": "saved"}
          }
        }
        """.data(using: .utf8)!
        let parsed = try JSONParsers.parseAuthStatusDetailJSON(expiredJSON)
        XCTAssertEqual(parsed["baidu"]?.ready, false)
        XCTAssertEqual(parsed["baidu"]?.state, "expired")
        XCTAssertEqual(parsed["bilibili"]?.ready, true)
        XCTAssertEqual(L10n.text(.accountExpired, lang: .zh), "登录已过期")
        XCTAssertEqual(L10n.text(.accountExpired, lang: .en), "Expired")
    }

    func testAuthStatusCarriesTheSiteAnswerAndAccountName() throws {
        let json = #"{"platforms": {"bilibili": {"ready": true, "state": "saved", "verified": true, "account_label": "Reader"}, "weixin": {"ready": true, "verified": false}, "telegram": {"ready": true}}}"#
        let parsed = try JSONParsers.parseAuthStatusDetailJSON(Data(json.utf8))
        XCTAssertEqual(parsed["bilibili"]?.verified, true)
        XCTAssertEqual(parsed["bilibili"]?.accountLabel, "Reader")
        XCTAssertEqual(parsed["weixin"]?.verified, false)
        XCTAssertEqual(parsed["telegram"].map { $0.verified == nil }, true)
    }

    func testBrowserSignInCountsOnlyWhenTheSiteConfirmsIt() {
        func outcome(_ json: String, _ code: Int32) -> JSONParsers.BrowserSignInOutcome {
            JSONParsers.browserSignInOutcome(Data(json.utf8), exitCode: code)
        }
        XCTAssertEqual(outcome(#"{"ok": true, "account_state": "valid"}"#, 0), .connected)
        XCTAssertEqual(outcome(#"{"ok": false, "account_state": "guest", "has_hy_token": true}"#, 1), .notCompleted)
        XCTAssertEqual(outcome(#"{"ok": false, "account_state": "missing"}"#, 1), .notCompleted)
        XCTAssertEqual(outcome(#"{"ok": false, "account_state": "unverified"}"#, 1), .unconfirmed)
        XCTAssertEqual(outcome(#"{"ok": false, "account_state": "unavailable"}"#, 1), .unavailable)
        XCTAssertEqual(outcome(#"{"ok": false, "error": {"message": "No supported browser"}}"#, 1), .failed("No supported browser"))
        XCTAssertEqual(outcome("", 1), .failed(""))
    }
}
