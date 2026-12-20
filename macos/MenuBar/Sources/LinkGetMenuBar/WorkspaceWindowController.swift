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
        if let existing = window {
            existing.makeKeyAndOrderFront(nil)
            NSApp.activate(ignoringOtherApps: true)
            return
        }
        guard let model else { return }

        let hosting = NSHostingController(rootView: WorkspaceView(model: model))
        let win = NSWindow(
            contentRect: NSRect(x: 0, y: 0, width: 940, height: 640),
            styleMask: [.titled, .closable, .miniaturizable, .resizable, .fullSizeContentView],
            backing: .buffered,
            defer: false
        )
        win.title = "LinkGet"
        win.titleVisibility = .hidden
        win.titlebarAppearsTransparent = true
        win.isMovableByWindowBackground = true
        win.isReleasedWhenClosed = false
        win.minSize = NSSize(width: 860, height: 580)
        win.setContentSize(NSSize(width: 940, height: 640))
        win.center()
        win.contentViewController = hosting
        win.delegate = self

        self.window = win
        win.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
    }

    func windowWillClose(_ notification: Notification) {
        // Keep app running quietly in menu bar; release controller reference on close.
        window?.orderOut(nil)
    }
}
