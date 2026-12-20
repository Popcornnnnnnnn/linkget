import Foundation
import XCTest
@testable import LinkGetMenuBarCore

final class LinkGetMenuBarTests: XCTestCase {
    // MARK: - Link & Share Text Detection

    func testDetectsSocialShareTextChannelsMagnetThunderAndPanWithPasscode() {
        let bilibiliShare = "【精选教程】https://www.bilibili.com/video/BV1xx411c7mD/ 复制打开"
        let bili = LinkDetector.detect(in: bilibiliShare)
        XCTAssertEqual(bili?.kind, .socialMedia)
        XCTAssertEqual(bili?.site, "Bilibili")
        XCTAssertEqual(bili?.url, "https://www.bilibili.com/video/BV1xx411c7mD/")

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

    func testRedactsSensitiveQueryParamsCookiesAndCredentials() {
        let raw = "Error fetching https://user:secretpass@api.example.com/v?SESSDATA=abc123&hy_token=tok999&ok=1 Cookie: bili_jct=csrf888"
        let redacted = LinkDetector.redactSensitive(raw)
        XCTAssertFalse(redacted.contains("secretpass"))
        XCTAssertFalse(redacted.contains("abc123"))
        XCTAssertFalse(redacted.contains("tok999"))
        XCTAssertFalse(redacted.contains("csrf888"))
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
            allowHDR: false,
            saveCover: true,
            embedCover: true,
            saveSubs: true,
            subLangs: "zh,orig",
            embedSubs: true,
            gif: true,
            danmaku: true,
            gdriveBackup: true,
            proxy: "http://127.0.0.1:7890"
        )
        let args = try CommandBuilder.buildQuickSaveArguments(
            url: "https://www.bilibili.com/video/BV1xx411c7mD",
            options: opts
        )
        XCTAssertEqual(args, [
            "--as", "video",
            "--folder", "/Users/test/Downloads",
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
            "--proxy", "http://127.0.0.1:7890",
            "--", "https://www.bilibili.com/video/BV1xx411c7mD",
        ])

        let photoPhotosArgs = try CommandBuilder.buildQuickSaveArguments(
            url: "https://x.com/user/status/1",
            options: QuickSaveOptions(mode: .photo, destination: .photos)
        )
        XCTAssertEqual(photoPhotosArgs, ["--as", "photo", "--photos", "--", "https://x.com/user/status/1"])

        let autoPhotosArgs = try CommandBuilder.buildQuickSaveArguments(
            url: "https://x.com/user/status/2",
            options: QuickSaveOptions(mode: .auto, destination: .photos)
        )
        XCTAssertEqual(autoPhotosArgs, ["--photos", "--", "https://x.com/user/status/2"])

        let audioArgs = try CommandBuilder.buildQuickSaveArguments(
            url: "https://www.youtube.com/watch?v=abc",
            options: QuickSaveOptions(mode: .audio, destination: .photos)
        )
        XCTAssertEqual(audioArgs, ["--audio", "--", "https://www.youtube.com/watch?v=abc"])

        let readArgs = try CommandBuilder.buildQuickSaveArguments(
            url: "https://www.youtube.com/watch?v=abc",
            options: QuickSaveOptions(mode: .read, danmaku: true)
        )
        XCTAssertEqual(readArgs, ["read", "--json", "--danmaku", "--", "https://www.youtube.com/watch?v=abc"])

        let sniffArgs = try CommandBuilder.buildSniffArguments(url: "https://example.com/watch", allowDynamic: false)
        XCTAssertEqual(sniffArgs, ["sniff", "--json", "--no-dynamic", "--", "https://example.com/watch"])
    }

    func testCommandBuilderRejectsFlagInjectionAndControlChars() {
        XCTAssertThrowsError(try CommandBuilder.buildQuickSaveArguments(url: "--exec=id")) { error in
            XCTAssertTrue(error is CommandBuilderError)
        }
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

        // History search separates query cleanly with `--` even if query starts with `-`
        let searchArgs = try? CommandBuilder.buildHistoryArguments(query: "-foo", site: "bilibili", limit: 25)
        XCTAssertEqual(searchArgs, ["search", "--json", "--limit", "25", "--site", "bilibili", "--", "-foo"])

        let qrArgs = CommandBuilder.buildQrClipboardArguments()
        XCTAssertEqual(qrArgs, ["qr", "--clipboard", "--json"])
    }

    // MARK: - JSON Parsers

    func testParsesInspectTasksHistoryDoctorQrAndProgress() throws {
        let inspectJSON = """
        {
          "url": "https://www.youtube.com/watch?v=abc",
          "site": "youtube",
          "title": "Demo Video",
          "author": "Creator",
          "formats": [
            {"format_id": "137", "label": "1080p H.264", "height": 1080, "vcodec": "h264", "filesize_bytes": 12345678}
          ]
        }
        """.data(using: .utf8)!
        let summary = try JSONParsers.parseInspectJSON(inspectJSON)
        XCTAssertEqual(summary.title, "Demo Video")
        XCTAssertEqual(summary.formats.count, 1)
        XCTAssertEqual(summary.formats[0].height, 1080)

        let tasksJSON = """
        {"tasks": [{"id": "t1", "url": "https://x.com/a/status/1", "title": "Clip", "site": "x.com", "status": "running", "percent": 65, "speed": "4.2MB/s", "eta": "00:08"}]}
        """.data(using: .utf8)!
        let tasks = try JSONParsers.parseTasksJSON(tasksJSON)
        XCTAssertEqual(tasks.count, 1)
        XCTAssertEqual(tasks[0].progress, 0.65, accuracy: 0.001)
        XCTAssertEqual(tasks[0].speedText, "4.2MB/s")

        let historyJSON = """
        {"items": [{"id": "h1", "display_title": "Saved Clip", "site": "bilibili", "url": "https://www.bilibili.com/video/BV1", "folder_name": "Courses", "status": "completed", "output_path": "/tmp/a.mp4"}]}
        """.data(using: .utf8)!
        let history = try JSONParsers.parseHistoryJSON(historyJSON)
        XCTAssertEqual(history.count, 1)
        XCTAssertEqual(history[0].title, "Saved Clip")
        XCTAssertEqual(history[0].folder, "Courses")

        let doctorJSON = """
        {"ok": true, "version": "1.2.0", "checks": [{"name": "ffmpeg", "ok": true, "detail": "9.1"}, {"name": "yt-dlp", "ok": true, "detail": "2026.12"}]}
        """.data(using: .utf8)!
        let doctor = try JSONParsers.parseDoctorJSON(doctorJSON)
        XCTAssertTrue(doctor.healthy)
        XCTAssertEqual(doctor.checks.count, 2)

        let qrJSON = """
        {"payloads": [{"raw_text": "https://weixin.qq.com/sph/xyz", "kind": "weixin_channels", "url": "https://weixin.qq.com/sph/xyz", "supported": true}], "message": "1 code decoded"}
        """.data(using: .utf8)!
        let qr = try JSONParsers.parseQrScanJSON(qrJSON)
        XCTAssertEqual(qr.payloads.count, 1)
        XCTAssertEqual(qr.payloads[0].url, "https://weixin.qq.com/sph/xyz")

        let qrSupportedJSON = """
        {"supported": [{"raw": "https://pan.quark.cn/s/abc", "kind": "pan_share", "url": "https://pan.quark.cn/s/abc", "passcode": "9a8b"}], "summary": "1 supported"}
        """.data(using: .utf8)!
        let qrSupported = try JSONParsers.parseQrScanJSON(qrSupportedJSON)
        XCTAssertEqual(qrSupported.payloads.count, 1)
        XCTAssertEqual(qrSupported.payloads[0].rawText, "https://pan.quark.cn/s/abc")
        XCTAssertEqual(qrSupported.payloads[0].passcode, "9a8b")
        XCTAssertTrue(qrSupported.payloads[0].supported)

        let progJSON = JSONParsers.parseProgressLine(#"{"percent": 42.5, "speed": "2.1MB/s", "eta": "00:15", "status": "running"}"#)
        XCTAssertEqual(progJSON?.progress ?? 0, 0.425, accuracy: 0.001)
        XCTAssertEqual(progJSON?.speedText, "2.1MB/s")

        let progText = JSONParsers.parseProgressLine("[download] 78.0% of 12.3MiB at 3.5MB/s ETA 00:04")
        XCTAssertEqual(progText?.progress ?? 0, 0.78, accuracy: 0.001)
        XCTAssertEqual(progText?.etaText, "00:04")
    }

    // MARK: - Clipboard Dedup & State Transitions

    func testClipboardTrackerDeduplicatesChangeCountAndURL() {
        var tracker = ClipboardTracker(initialChangeCount: 10)
        // Same changeCount -> nil
        XCTAssertNil(tracker.poll(changeCount: 10, contents: "https://www.youtube.com/watch?v=1"))

        // New changeCount + supported URL -> emits once
        let first = tracker.poll(changeCount: 11, contents: "https://www.youtube.com/watch?v=1")
        XCTAssertEqual(first?.site, "YouTube")

        // New changeCount with same URL -> deduplicated
        XCTAssertNil(tracker.poll(changeCount: 12, contents: "Watch this: https://www.youtube.com/watch?v=1"))

        // Generic web URL ignored unless includeGenericWeb=true
        XCTAssertNil(tracker.poll(changeCount: 13, contents: "https://example.org/docs"))

        // Different supported URL -> emits
        let second = tracker.poll(changeCount: 14, contents: "https://x.com/user/status/42")
        XCTAssertEqual(second?.site, "X")
    }

    func testMenuBarStateQueueTransitionsAndSettingsPersistence() throws {
        var state = MenuBarState()
        let detected = DetectedLink(url: "https://www.bilibili.com/video/BV1", kind: .socialMedia, site: "Bilibili")
        state.recordClipboardDetection(detected)
        XCTAssertEqual(state.menuBarBadgeCount, 1)
        state.markClipboardSeen()
        XCTAssertEqual(state.menuBarBadgeCount, 0)

        let task = state.enqueueTask(id: "job-1", url: detected.url, title: "Demo", site: "Bilibili")
        XCTAssertEqual(state.activeTaskCount, 1)
        state.applyProgress(taskID: task.id, update: ProgressUpdate(progress: 0.5, speedText: "5MB/s", etaText: "00:10"))
        XCTAssertEqual(state.tasks[0].progress, 0.5, accuracy: 0.001)

        state.completeTask(taskID: task.id, outputPath: "/tmp/demo.mp4")
        XCTAssertEqual(state.activeTaskCount, 0)
        XCTAssertEqual(state.tasks[0].status, .completed)
        XCTAssertEqual(state.tasks[0].progress, 1.0, accuracy: 0.001)

        let failing = state.enqueueTask(id: "job-2", url: "https://x.com/u/status/2", site: "X")
        state.failTask(taskID: failing.id, error: "bad token=supersecret123")
        XCTAssertEqual(state.tasks[0].status, .failed)
        XCTAssertFalse(state.tasks[0].errorMessage?.contains("supersecret123") ?? true)

        let cancelled = state.enqueueTask(id: "job-3", url: "https://x.com/u/status/3", site: "X")
        state.cancelTask(taskID: cancelled.id)
        XCTAssertEqual(state.tasks[0].status, .cancelled)
        // Late fail after cancel must not overwrite cancelled state
        state.failTask(taskID: cancelled.id, error: "SIGTERM")
        XCTAssertEqual(state.tasks[0].status, .cancelled)

        // Settings JSON round-trip in temp dir
        let tempDir = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        defer { try? FileManager.default.removeItem(at: tempDir) }
        let settingsURL = tempDir.appendingPathComponent("menubar-settings.json")
        var settings = MenuBarSettings()
        settings.cliPathOverride = "/opt/homebrew/bin/linkget"
        settings.hotkey = .shiftCommandL
        settings.proxyOverride = "http://127.0.0.1:7890"
        try SettingsStorage.save(settings, to: settingsURL)
        let loaded = SettingsStorage.load(from: settingsURL)
        XCTAssertEqual(loaded, settings)
    }
}
