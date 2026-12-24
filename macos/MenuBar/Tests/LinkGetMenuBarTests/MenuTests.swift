import AppKit
import SwiftUI
import XCTest
import LinkGetMenuBarCore
@testable import LinkGetMenuBar

/// Opens the real menus with clicks. Some SwiftUI modifiers empty or disable a menu without any warning.
final class MenuTests: XCTestCase {
    private final class KeyWindow: NSWindow {
        override var isKeyWindow: Bool { true }
        override var isMainWindow: Bool { true }
    }

    /// Clicks down the middle of the view. Returns the enabled items of each menu, after choosing `item` where it is offered.
    @MainActor private func openMenus(in view: some View, size: NSSize, choosing item: String = "") -> [[String]] {
        _ = NSApplication.shared
        let window = KeyWindow(contentRect: NSRect(origin: .zero, size: size), styleMask: [.borderless], backing: .buffered, defer: false)
        window.isReleasedWhenClosed = false
        window.contentView = NSHostingView(rootView: view)
        window.orderFrontRegardless()
        defer { window.orderOut(nil) }
        RunLoop.main.run(until: Date(timeIntervalSinceNow: 0.3))

        var menus: [[String]] = []
        let observer = NotificationCenter.default.addObserver(forName: NSMenu.didBeginTrackingNotification, object: nil, queue: nil) { note in
            guard let menu = note.object as? NSMenu else { return }
            menus.append(menu.items.filter { $0.isEnabled && !$0.isSeparatorItem }.map(\.title))
            if let index = menu.items.firstIndex(where: { $0.title == item }) { menu.performActionForItem(at: index) }
            RunLoop.main.perform(inModes: [.eventTracking, .common]) { menu.cancelTrackingWithoutAnimation() }
        }
        defer { NotificationCenter.default.removeObserver(observer) }

        // Upward, so that a group's title collapses it only after its rows had their turn.
        for y in stride(from: 8, to: size.height, by: 30) {
            for type in [NSEvent.EventType.leftMouseDown, .leftMouseUp] {
                NSApp.postEvent(NSEvent.mouseEvent(with: type, location: NSPoint(x: size.width / 2, y: y), modifierFlags: [],
                                                   timestamp: ProcessInfo.processInfo.systemUptime, windowNumber: window.windowNumber,
                                                   context: nil, eventNumber: 0, clickCount: 1, pressure: 1)!, atStart: false)
            }
            while let event = NSApp.nextEvent(matching: [.leftMouseDown, .leftMouseUp], until: Date(timeIntervalSinceNow: 0.01),
                                              inMode: .default, dequeue: true) { NSApp.sendEvent(event) }
            RunLoop.main.run(until: Date(timeIntervalSinceNow: 0.02))
        }
        return menus
    }

    @MainActor func testEverySettingsMenuOffersChoicesThatApply() {
        let model = AppModel.makeSample(lang: .en, theme: .light)
        model.accounts = [] // Their buttons start real sign-ins.
        let settings = SettingsView(model: model).environment(\.lgPalette, .resolve(.light, systemIsDark: false)).frame(width: 720, height: 1200)
        let menus = openMenus(in: settings, size: NSSize(width: 720, height: 1200), choosing: "Dark")
        for expected in ["Photos", "1080p", "English", "Dark", "Off"] {
            XCTAssertTrue(menus.contains { $0.contains { $0.contains(expected) } }, "\(expected) is missing from \(menus)")
        }
        XCTAssertEqual(menus.filter(\.isEmpty).count, 0)
        XCTAssertEqual(model.state.settings.theme, .dark)
    }

    @MainActor func testSaveOptionMenusOfferChoicesThatApply() {
        let model = AppModel.makeSample(lang: .en, theme: .light)
        let options = VStack(spacing: 0) {
            MenuRow(symbol: "photo", title: "To", value: "") { DestinationOptions(model: model) }
            MenuRow(symbol: "photo", title: "Quality", value: "") { QualityOptions(model: model) }
            MenuRow(symbol: "photo", title: "What", value: "") { ContentOptions(model: model) }
        }.padding(.horizontal, 20)
        let menus = openMenus(in: options, size: NSSize(width: 400, height: 96), choosing: "Also Save Cover")
        for expected in ["Photos", "1080p", "Also Save Cover"] {
            XCTAssertTrue(menus.contains { $0.contains { $0.contains(expected) } }, "\(expected) is missing from \(menus)")
        }
        XCTAssertTrue(model.options.saveCover)
    }
}
