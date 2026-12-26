import Foundation
import XCTest
import LinkGetMenuBarCore
@testable import LinkGetMenuBar

final class BatchTests: XCTestCase {
    func testFindsEveryLinkOnce() {
        func urls(_ text: String) -> [String] { LinkDetector.detectAll(in: text).map(\.url) }
        XCTAssertEqual(urls("https://b23.tv/a\nhttps://youtu.be/b\r\n看这个 https://v.douyin.com/c/ 复制打开"),
                       ["https://b23.tv/a", "https://youtu.be/b", "https://v.douyin.com/c/"])
        XCTAssertEqual(urls("https://b23.tv/a，https://youtu.be/b、https://b23.tv/a"), ["https://b23.tv/a", "https://youtu.be/b"])
        XCTAssertEqual(urls("https://b23.tv/ahttps://youtu.be/b"), ["https://b23.tv/a", "https://youtu.be/b"])
        for single in ["https://web.archive.org/web/2020/https://example.org/a", "https://example.org/go?to=https://b23.tv/a",
                       "magnet:?xt=urn:btih:0123456789abcdef0123456789abcdef01234567&tr=http://tracker.example/announce"] {
            XCTAssertEqual(urls(single), [single])
        }
        XCTAssertEqual(urls("no link here"), [])
    }

    func testEachCloudLinkKeepsItsOwnPasscode() {
        let text = "https://pan.baidu.com/s/1aaa 提取码: ab12\nhttps://pan.quark.cn/s/bbb\nhttps://pan.baidu.com/s/1ccc 提取码：cd34"
        let links = LinkDetector.detectAll(in: text)
        XCTAssertEqual(links.map(\.passcode), ["ab12", nil, "cd34"])
        XCTAssertEqual(LinkDetector.detectAll(in: LinkDetector.inputText(for: links)), links)
    }

    func testThreeRunAndTheRestWaitInOrder() {
        var state = MenuBarState(maxRetainedTasks: 5)
        for id in ["old", "a", "b", "c", "d", "e", "f"] {
            state.enqueueTask(id: id, url: "https://youtu.be/\(id)")
            if id == "old" { _ = state.startQueuedTasks(); state.completeTask(taskID: id) }
        }
        XCTAssertEqual(state.tasks.count, 6, "waiting tasks are never dropped for space")
        XCTAssertEqual(state.startQueuedTasks().map(\.id), ["a", "b", "c"])
        XCTAssertEqual(state.startQueuedTasks(), [])
        state.applyProgress(taskID: "a", update: ProgressUpdate(status: .queued))
        XCTAssertEqual(state.startQueuedTasks(), [], "a running task never goes back to waiting")
        state.failTask(taskID: "b", error: "x")
        XCTAssertEqual(state.startQueuedTasks().map(\.id), ["d"])
        XCTAssertEqual(state.orderedTasks.map(\.id), ["a", "c", "d", "b", "e", "f"])
        XCTAssertEqual(state.queuedTaskCount, 2)
    }

    @MainActor private func model(_ script: String) throws -> (AppModel, URL) {
        let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        try FileManager.default.createDirectory(at: root, withIntermediateDirectories: true)
        addTeardownBlock { try FileManager.default.removeItem(at: root) }
        let tool = root.appendingPathComponent("linkget")
        try """
        #!/bin/sh
        if [ "$1" = --version ]; then echo linkget; exit 0; fi
        cd "$(/usr/bin/dirname "$0")" || exit 1
        for url; do :; done
        name=${url##*/}
        \(script)
        """.write(to: tool, atomically: true, encoding: .utf8)
        try FileManager.default.setAttributes([.posixPermissions: 0o700], ofItemAtPath: tool.path)
        let model = AppModel(isHeadlessCapture: true)
        model.state.settings.cliPathOverride = tool.path
        return (model, root)
    }

    @MainActor private func waitFor(_ ready: () -> Bool) async throws {
        let deadline = ContinuousClock.now + .seconds(10)
        while !ready() {
            if ContinuousClock.now > deadline { throw URLError(.timedOut) }
            try await Task.sleep(for: .milliseconds(20))
        }
    }

    @MainActor func testPastedListIsSavedThreeAtATime() async throws {
        // Each save runs until its "go" file exists.
        let (model, root) = try model("touch started-$name; while [ ! -e go-$name ]; do sleep 0.05; done; [ $name = v2 ] && exit 1; exit 0")
        func started(_ n: Int) -> Bool { FileManager.default.fileExists(atPath: root.appendingPathComponent("started-v\(n)").path) }
        func finish(_ n: Int) throws { try Data().write(to: root.appendingPathComponent("go-v\(n)")) }
        func status(_ n: Int) -> TaskStatus? { model.state.tasks.first { $0.url.hasSuffix("/v\(n)") }?.status }

        model.enterInboxText((1...6).map { "https://youtu.be/v\($0)" }.joined(separator: "\n") + "\nhttps://pan.baidu.com/s/1aaa 提取码: ab12")
        XCTAssertFalse(model.urlInput.contains("\n"))
        XCTAssertNil(model.inboxPicker)
        XCTAssertTrue(model.canStartQuickSave)
        model.startQuickSave()

        XCTAssertEqual(model.urlInput, "https://pan.baidu.com/s/1aaa 提取码: ab12", "a link that needs a choice of files is kept")
        XCTAssertEqual(model.inboxPicker, .pan)
        XCTAssertEqual(model.cloudPasscode, "ab12")
        try await waitFor { started(1) && started(2) && started(3) }
        XCTAssertEqual((1...6).map(status), [.running, .running, .running, .queued, .queued, .queued])
        XCTAssertFalse(started(4))

        try finish(1)
        try await waitFor { started(4) }
        XCTAssertEqual(status(1), .completed)
        try finish(2) // Fails, which also makes room.
        try await waitFor { started(5) }
        XCTAssertEqual(status(2), .failed)

        model.cancelTask(try XCTUnwrap(model.state.tasks.first { $0.url.hasSuffix("/v6") }))
        XCTAssertEqual(status(6), .cancelled)
        model.cancelTask(try XCTUnwrap(model.state.tasks.first { $0.url.hasSuffix("/v3") }))
        try finish(4)
        try finish(5)
        try await waitFor { model.state.activeTaskCount == 0 }
        XCTAssertFalse(started(6), "a link removed from the queue never starts")
    }

    @MainActor func testAddingALinkDropsThePreviewOfTheFirst() {
        let model = AppModel.makeSample(lang: .en, theme: .light)
        XCTAssertNotNil(model.visiblePreview)
        model.enterInboxText(model.urlInput + " https://b23.tv/abc")
        XCTAssertEqual(model.batchLinks.count, 2)
        XCTAssertNil(model.visiblePreview)
        XCTAssertEqual(model.selectedFormatID, "")
        XCTAssertEqual(model.primarySaveButtonTitle, "Save These 2 Links")
    }

    @MainActor func testCopiedListFillsThePanel() {
        let model = AppModel(isHeadlessCapture: true)
        model.state.recordClipboardDetection(LinkDetector.detectAll(in: "https://b23.tv/a\nhttps://youtu.be/b"))
        model.onPopoverAppear()
        XCTAssertEqual(model.batchLinks.map(\.url), ["https://b23.tv/a", "https://youtu.be/b"])
        XCTAssertEqual(model.state.pendingClipboardLinks, [])
    }
}
