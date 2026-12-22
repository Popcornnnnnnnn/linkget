import Foundation
import XCTest
import LinkGetMenuBarCore
@testable import LinkGetMenuBar

final class PickerTests: XCTestCase {
    @MainActor private func model(script: String) throws -> (AppModel, URL) {
        let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        try FileManager.default.createDirectory(at: root, withIntermediateDirectories: true)
        addTeardownBlock { try FileManager.default.removeItem(at: root) }
        let tool = root.appendingPathComponent("linkget")
        let body = """
        #!/bin/sh
        if [ "$1" = --version ]; then echo linkget; exit 0; fi
        cd "$(/usr/bin/dirname "$0")" || exit 1
        \(script)
        """
        try body.write(to: tool, atomically: true, encoding: .utf8)
        try FileManager.default.setAttributes([.posixPermissions: 0o700], ofItemAtPath: tool.path)
        let model = AppModel(isHeadlessCapture: true)
        model.state.settings.cliPathOverride = tool.path
        return (model, root)
    }

    @MainActor private func waitFor(_ ready: () -> Bool) async throws {
        let deadline = ContinuousClock.now + .seconds(5)
        while !ready() {
            if ContinuousClock.now > deadline { throw URLError(.timedOut) }
            try await Task.sleep(for: .milliseconds(20))
        }
    }

    @MainActor func testChangingPasscodeClearsOnlyPickerDiagnosis() async throws {
        let (model, _) = try model(script: "echo 'invalid passcode' >&2; exit 1")
        model.urlInput = "https://pan.baidu.com/s/demo"
        model.inspectPicker()
        try await waitFor { model.cloudDiagnosis != nil }
        model.cloudPasscode = "abcd"
        XCTAssertNil(model.cloudDiagnosis)
        XCTAssertNil(model.activeDiagnosis)
        model.urlInput = "https://youtu.be/demo"
        XCTAssertNil(model.activeDiagnosis)
    }

    @MainActor func testFailedEpisodeListKeepsWorkingPreview() async throws {
        for (inspect, failed) in [("echo '{\"ok\":true,\"probe_status\":\"probed_metadata\",\"metadata\":{\"title\":\"Clip\"}}'", false),
                                  ("exit 1", true)] {
            let (model, _) = try model(script: "[ \"$1\" = inspect ] || exit 1\n\(inspect)")
            model.urlInput = "https://www.bilibili.com/video/BVdemo?p=1"
            model.schedulePreview(id: model.inspectSession.beginInspect(), debounce: false)
            try await waitFor { !model.previewLoading }
            XCTAssertEqual(model.inspectSummary == nil, failed)
            XCTAssertEqual(model.previewFailed, failed)
        }
    }

    @MainActor func testFailedRecheckOfSameLinkIsReported() async throws {
        let (model, root) = try model(script: """
        [ "$1" = inspect ] && [ ! -e again ] || exit 1
        touch again
        echo '{"ok":true,"probe_status":"probed_metadata","metadata":{"title":"Clip"}}'
        """)
        model.urlInput = "https://youtu.be/demo"
        for failed in [false, true] {
            model.schedulePreview(id: model.inspectSession.beginInspect(), debounce: false)
            try await waitFor { !model.previewLoading }
            XCTAssertEqual(model.previewFailed, failed)
        }
        XCTAssertTrue(FileManager.default.fileExists(atPath: root.appendingPathComponent("again").path))
    }

    @MainActor func testSavingClearsInputAndQueueKeepsLink() async throws {
        let (model, _) = try model(script: "exit 1")
        model.urlInput = "https://youtu.be/demo"
        model.startQuickSave()
        XCTAssertEqual(model.urlInput, "")
        try await waitFor { model.state.tasks.first?.status == .failed }
        let task = try XCTUnwrap(model.state.tasks.first)
        XCTAssertEqual(task.url, "https://youtu.be/demo")
        XCTAssertTrue(task.replayArguments.contains("https://youtu.be/demo"))
    }

    @MainActor func testRemoteTorrentArgumentsAndProxy() async throws {
        let (model, _) = try model(script: """
        [ "$*" = "bt inspect --json --fetch-remote -- https://example.org/a.torrent?rev=2" ] || exit 1
        [ "$HTTPS_PROXY" = "http://127.0.0.1:5555" ] || exit 1
        echo '{"torrent":{"torrent":{"files":[{"path":"a.txt","select_index":1}]}}}'
        """)
        model.state.settings.proxyOverride = "http://127.0.0.1:5555"
        model.urlInput = "https://example.org/a.torrent?rev=2"
        model.inspectPicker()
        try await waitFor { model.torrentResult != nil || model.cloudDiagnosis != nil }
        XCTAssertEqual(model.selectedTorrentIndices, [1])
    }

    @MainActor func testChangingInputCancelsAbandonedPicker() async throws {
        for target in ["https://pan.baidu.com/s/demo", "magnet:?xt=urn:btih:0123456789abcdef", "https://t.me/studio"] {
            let (model, root) = try model(script: """
            trap 'touch cancelled; exit 0' INT
            touch started
            for i in 1 2 3 4 5 6 7 8 9 10; do sleep 0.1; done
            exit 1
            """)
            model.urlInput = target
            model.inspectPicker()
            try await waitFor { FileManager.default.fileExists(atPath: root.appendingPathComponent("started").path) }
            XCTAssertTrue(model.isInboxBusy)
            model.urlInput = "https://youtu.be/demo"
            XCTAssertFalse(model.isInboxBusy, target)
            XCTAssertTrue(model.canStartQuickSave)
            try await waitFor { FileManager.default.fileExists(atPath: root.appendingPathComponent("cancelled").path) }
            XCTAssertNil(model.cloudDiagnosis)
        }
    }
}
