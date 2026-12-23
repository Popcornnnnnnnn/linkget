import AppKit
import SwiftUI

/// Hosts the main window. LinkGet has a Dock icon only while it is open.
@MainActor
final class WorkspaceWindowController: NSObject, NSWindowDelegate {
    private static let cornerRadius: CGFloat = 26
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

        let win = WorkspaceWindow(
            contentRect: NSRect(x: 0, y: 0, width: 860, height: 640),
            styleMask: [.titled, .closable, .miniaturizable, .resizable, .fullSizeContentView],
            backing: .buffered,
            defer: false
        )
        win.onPaste = { [weak model] in model?.pasteFromClipboard() }
        win.title = "LinkGet"
        win.titleVisibility = .hidden
        win.titlebarAppearsTransparent = true
        // An empty toolbar gives the window the larger corners and a taller title bar.
        win.toolbar = NSToolbar()
        win.toolbarStyle = .unified
        win.isMovableByWindowBackground = true
        win.isReleasedWhenClosed = false
        win.collectionBehavior = [.managed, .fullScreenPrimary]
        win.minSize = NSSize(width: 680, height: 480)
        let hosting = NSHostingView(rootView: WorkspaceView(model: model).environment(\.isGlass, LiquidGlass.isAvailable))
        hosting.sizingOptions = []
        if LiquidGlass.isAvailable {
            win.isOpaque = false
            win.backgroundColor = .clear
        }
        win.contentView = LiquidGlass.container(around: hosting, radius: Self.cornerRadius)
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

    func windowWillEnterFullScreen(_ notification: Notification) {
        LiquidGlass.setRadius(0, of: window?.contentView)
    }

    func windowDidExitFullScreen(_ notification: Notification) {
        LiquidGlass.setRadius(Self.cornerRadius, of: window?.contentView)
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

/// ⌘V works anywhere in the window. Text fields handle it first.
private final class WorkspaceWindow: NSWindow {
    var onPaste: (() -> Void)?
    @objc func paste(_ sender: Any?) { onPaste?() }
}
