import AppKit
import SwiftUI

/// Hosts Form 2 (`980 × 680` Workspace window) as a first-class macOS application window.
/// Dynamically switches `NSApp.activationPolicy` between `.regular` (while open, so macOS
/// Stage Manager gives LinkGet its own isolated stage instead of stacking it over other apps)
/// and `.accessory` (when closed, so LinkGet returns quietly to the menu bar with zero Dock icon).
@MainActor
final class WorkspaceWindowController: NSObject, NSWindowDelegate {
    private var window: NSWindow?
    private weak var model: AppModel?

    init(model: AppModel) {
        self.model = model
        super.init()
    }

    var isVisible: Bool {
        window?.isVisible == true
    }

    func showOrFocus() {
        dismissMenuBarPopoverWindows()

        // Promote to a regular app while the Workspace window is open so Stage Manager
        // treats LinkGet as an independent application stage (never stacked over other apps).
        if NSApp.activationPolicy() != .regular {
            NSApp.setActivationPolicy(.regular)
        }

        if let existing = window {
            applyAppearance(to: existing)
            if existing.isMiniaturized {
                existing.deminiaturize(nil)
            }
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
        win.collectionBehavior = [.managed, .fullScreenPrimary]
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
        model?.isCommandPaletteOpen = false
        window?.orderOut(nil)
        // Return quietly to menu-bar-only accessory mode once the Workspace window closes.
        DispatchQueue.main.async { [weak self] in
            guard self?.window?.isVisible != true else { return }
            if NSApp.activationPolicy() != .accessory {
                NSApp.setActivationPolicy(.accessory)
            }
        }
    }
}
