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

/// Borderless keyable floating NSPanel for Spotlight / Raycast-style standalone ⌘K Command Palette.
final class KeyableCommandPanel: NSPanel {
    override var canBecomeKey: Bool { true }
    override var canBecomeMain: Bool { true }
}

/// Hosts the ⌘K Command Palette as an independent floating Spotlight-style panel (never stacked on top of Workspace!).
@MainActor
final class CommandPalettePanelController: NSObject, NSWindowDelegate {
    private var panel: KeyableCommandPanel?
    private weak var model: AppModel?

    init(model: AppModel) {
        self.model = model
        super.init()
    }

    func show() {
        guard let model else { return }
        if panel == nil {
            let hosting = NSHostingController(
                rootView: CommandPaletteCardView(model: model, standaloneWindow: true)
            )
            if #available(macOS 13.0, *) {
                hosting.sizingOptions = .preferredContentSize
            }
            let p = KeyableCommandPanel(
                contentRect: NSRect(x: 0, y: 0, width: 560, height: 440),
                styleMask: [.borderless, .nonactivatingPanel],
                backing: .buffered,
                defer: false
            )
            p.isOpaque = false
            p.backgroundColor = .clear
            p.hasShadow = true
            p.level = .floating
            p.isMovableByWindowBackground = true
            p.hidesOnDeactivate = false
            p.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary]
            p.contentViewController = hosting
            p.delegate = self
            self.panel = p
        }

        guard let p = panel else { return }
        applyAppearance(to: p)
        positionUpperCenter(p)
        p.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
    }

    func close() {
        panel?.orderOut(nil)
    }

    func syncAppearance() {
        if let p = panel {
            applyAppearance(to: p)
        }
    }

    private func positionUpperCenter(_ p: NSPanel) {
        let screen = NSScreen.main ?? NSScreen.screens.first
        guard let visible = screen?.visibleFrame else {
            p.center()
            return
        }
        let size = p.frame.size
        let x = visible.midX - size.width / 2
        let y = visible.maxY - size.height - max(80, visible.height * 0.16)
        p.setFrameOrigin(NSPoint(x: round(x), y: round(y)))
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

    func windowDidResignKey(_ notification: Notification) {
        panel?.orderOut(nil)
        if model?.isCommandPaletteOpen == true {
            model?.isCommandPaletteOpen = false
        }
    }
}
