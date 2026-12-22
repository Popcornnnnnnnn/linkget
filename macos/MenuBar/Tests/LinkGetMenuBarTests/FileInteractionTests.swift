import Foundation
import XCTest
@testable import LinkGetMenuBar
import LinkGetMenuBarCore

final class FileInteractionTests: XCTestCase {
    func testVerticalMovementAcrossPartialDateRows() {
        let grid = MediaGrid(sections: [["a", "b", "c", "d", "e"], ["f", "g", "h", "i"]], columns: 3)
        XCTAssertEqual(grid.move(from: "d", key: 125), "f")
        XCTAssertEqual(grid.move(from: "e", key: 125), "g")
        XCTAssertEqual(grid.move(from: "g", key: 126), "e")
        XCTAssertEqual(grid.move(from: "h", key: 126), "e")
        XCTAssertEqual(grid.move(from: "e", key: 124), "f")
        XCTAssertEqual(grid.move(from: "b", key: 126), "b")
    }

    @MainActor func testRefreshAndSpaceDiscardSupersededFiles() async throws {
        let old = FileTarget(id: "a", path: "/a")
        let new = FileTarget(id: "b", path: "/b")
        let lookup = FileLookup { path in URL(fileURLWithPath: path) }
        await lookup.refresh(old).value
        XCTAssertNil(lookup.file(for: new))
        let first = lookup.refresh(old) { _ in XCTFail("Stale Quick Look") }
        let second = lookup.refresh(new)
        await second.value
        await first.value
        XCTAssertEqual(lookup.file(for: new)?.path, "/b")
        XCTAssertNil(lookup.file(for: old))
        let pending = lookup.refresh(new) { _ in XCTFail("Selection changed") }
        lookup.cancel()
        await pending.value
    }

    func testPreviewRequestIncludesProxyAndEnforcesByteLimit() async throws {
        let items: [MediaCoverSource] = [.preview(try XCTUnwrap(URL(string: "https://example.org/test.jpg")))]
        XCTAssertNotEqual(CoverRequest(sources: items, version: "", proxy: ""),
                          CoverRequest(sources: items, version: "", proxy: "http://localhost:9999"))
        XCTAssertEqual(CoverLoader.previewLimit, 5_000_000)
        func stream(_ bytes: [UInt8]) -> AsyncStream<UInt8> {
            AsyncStream { continuation in
                for byte in bytes { continuation.yield(byte) }
                continuation.finish()
            }
        }
        let exact = try await CoverLoader.readPreview(stream([1, 2, 3]), limit: 3)
        let excess = try await CoverLoader.readPreview(stream([1, 2, 3, 4]), limit: 3)
        XCTAssertEqual(exact, Data([1, 2, 3]))
        XCTAssertNil(excess)
    }
}
