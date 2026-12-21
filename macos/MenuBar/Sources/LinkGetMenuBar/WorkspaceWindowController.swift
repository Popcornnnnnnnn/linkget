import AppKit
import SwiftUI

/// Hosts Form 2 (`940 × 640` floating Workspace window) on demand and closes cleanly back to the Menu Bar.
@MainActor
final class WorkspaceWindowController: NSObject, NSWindowDelegate {
    private var window: NSWindow?
    private weak var model: AppModel?

    init(model: AppModel) {
        self.model = model
        super.init()
    }

    func showOrFocus() {
        dismissMenuBarPopoverWindows()

        if let existing = window {
            applyAppearance(to: existing)
            existing.makeKeyAndOrderFront(nil)
            NSApp.activate(ignoringOtherApps: true)
            return
        }
        guard let model else { return }

        let hosting = NSHostingController(rootView: WorkspaceView(model: model))
        if #available(macOS 13.0, *) {
            hosting.sizingOptions = [.minSize]
        }
        let win = NSWindow(
            contentRect: NSRect(x: 0, y: 0, width: 980, height: 680),
            styleMask: [.titled, .closable, .miniaturizable, .resizable, .fullSizeContentView],
            backing: .buffered,
            defer: false
        )
        win.title = "LinkGet"
        win.titleVisibility = .hidden
        win.titlebarAppearsTransparent = true
        win.isMovableByWindowBackground = true
        win.isReleasedWhenClosed = false
        win.minSize = NSSize(width: 920, height: 620)
        win.contentViewController = hosting
        win.setContentSize(NSSize(width: 980, height: 680))
        win.center()
        win.delegate = self
        applyAppearance(to: win)

        self.window = win
        win.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
    }

    private func dismissMenuBarPopoverWindows() {
        for win in NSApp.windows where win !== self.window {
            let className = NSStringFromClass(type(of: win))
            if className.contains("MenuBarExtra")
                || className.contains("StatusBarWindow")
                || win.level == .popUpMenu
                || win.level == .statusBar
            {
                win.orderOut(nil)
            }
        }
    }

    private func applyAppearance(to win: NSWindow) {
        guard let theme = model?.state.settings.theme else { return }
        switch theme {
        case .system:
            win.appearance = nil
        case .dark:
            win.appearance = NSAppearance(named: .darkAqua)
        case .light:
            win.appearance = NSAppearance(named: .aqua)
        }
    }

    func windowWillClose(_ notification: Notification) {
        // Keep app running quietly in menu bar; release controller reference on close.
        window?.orderOut(nil)
    }
}
