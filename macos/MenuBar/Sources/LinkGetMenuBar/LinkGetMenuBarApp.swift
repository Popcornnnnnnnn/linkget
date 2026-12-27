import AppKit
import Combine
import LinkGetMenuBarCore
import SwiftUI

/// `NSStatusItem` host: a Liquid Glass panel on macOS 26 and later, an `NSPopover` before that.
/// Guarantees the menu bar popover auto-closes immediately when opening Workspace,
/// clicking outside, or pressing Escape, and stays strictly menu-bar-only (`LSUIElement = true`).
@MainActor
final class MenuBarAppDelegate: NSObject, NSApplicationDelegate, NSPopoverDelegate {
    private var statusItem: NSStatusItem?
    private let popover = NSPopover()
    private var glassPanel: GlassPanelController?
    private let model = AppModel()
    private var workspaceController: WorkspaceWindowController?
    private var cancellables: Set<AnyCancellable> = []

    func applicationDidFinishLaunching(_ notification: Notification) {
        NSApplication.shared.setActivationPolicy(.accessory)
        UpdateChecker.shared.start()
        model.$state.map { $0.settings.language.resolved() }.removeDuplicates()
            .sink { NSApplication.shared.mainMenu = MainMenu.make(lang: $0) }
            .store(in: &cancellables)

        let controller = WorkspaceWindowController(model: model)
        self.workspaceController = controller

        model.onOpenWorkspaceWindow = { [weak self] in
            self?.closePopover()
            self?.workspaceController?.showOrFocus()
        }

        let content = PopoverView(model: model, onDismissPopover: { [weak self] in self?.closePopover() })
        if LiquidGlass.isAvailable {
            let panel = GlassPanelController(content: content.environment(\.isGlass, true))
            panel.onClose = { [weak self] in self?.statusItem?.button?.highlight(false) }
            glassPanel = panel
        } else {
            popover.behavior = .transient
            popover.animates = true
            popover.delegate = self
            let hosting = NSHostingController(rootView: content)
            hosting.sizingOptions = .preferredContentSize
            popover.contentViewController = hosting
        }
        syncPopoverAppearance()

        let item = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
        self.statusItem = item
        if let button = item.button {
            button.target = self
            button.action = #selector(togglePopover(_:))
            button.sendAction(on: [.leftMouseUp, .rightMouseUp])
            updateStatusItemButton()
        }

        model.$state
            .receive(on: RunLoop.main)
            .sink { [weak self] _ in
                self?.updateStatusItemButton()
                self?.syncPopoverAppearance()
            }
            .store(in: &cancellables)
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool {
        false
    }

    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        if !flag {
            workspaceController?.showOrFocus()
        }
        return true
    }

    @objc private func togglePopover(_ sender: AnyObject?) {
        if let glassPanel {
            if glassPanel.isShown {
                glassPanel.close()
            } else if !glassPanel.justClosed, let button = statusItem?.button {
                syncPopoverAppearance()
                model.onPopoverAppear()
                glassPanel.show(below: button)
                DispatchQueue.main.async { button.highlight(glassPanel.isShown) }
            }
            return
        }
        if popover.isShown {
            closePopover()
            return
        }
        guard let button = statusItem?.button else { return }
        syncPopoverAppearance()
        model.onPopoverAppear()
        popover.show(relativeTo: button.bounds, of: button, preferredEdge: .minY)
        popover.contentViewController?.view.window?.makeKey()
    }

    func closePopover() {
        glassPanel?.close()
        if popover.isShown {
            popover.performClose(nil)
        }
    }

    private func syncPopoverAppearance() {
        let appearance: NSAppearance?
        switch model.state.settings.theme {
        case .system: appearance = nil
        case .dark: appearance = NSAppearance(named: .darkAqua)
        case .light: appearance = NSAppearance(named: .aqua)
        }
        popover.appearance = appearance
        glassPanel?.appearance = appearance
    }

    private func updateStatusItemButton() {
        guard let button = statusItem?.button else { return }
        button.image = MenuBarIcon.image(showsDot: model.state.hasUnreadDetection)
        button.imagePosition = model.badgeCount > 0 ? .imageLeading : .imageOnly
        button.title = model.badgeCount > 0 ? " \(model.badgeCount)" : ""
        button.toolTip = "LinkGet"
    }
}

/// Without an Edit menu AppKit ignores ⌘V, ⌘C and ⌘A in text fields.
@MainActor
enum MainMenu {
    static func make(lang: ResolvedLanguage) -> NSMenu {
        let zh = lang.isChinese
        func menu(_ title: String, _ items: [(String, Selector, String)]) -> NSMenuItem {
            let item = NSMenuItem()
            let menu = NSMenu(title: title)
            for (name, action, key) in items { menu.addItem(withTitle: name, action: action, keyEquivalent: key) }
            item.submenu = menu
            return item
        }
        let main = NSMenu()
        main.addItem(menu("LinkGet", [
            (zh ? "隐藏 LinkGet" : "Hide LinkGet", #selector(NSApplication.hide(_:)), "h"),
            (zh ? "退出 LinkGet" : "Quit LinkGet", #selector(NSApplication.terminate(_:)), "q"),
        ]))
        main.addItem(menu(zh ? "编辑" : "Edit", [
            (zh ? "撤销" : "Undo", Selector(("undo:")), "z"),
            (zh ? "重做" : "Redo", Selector(("redo:")), "Z"),
            (zh ? "剪切" : "Cut", #selector(NSText.cut(_:)), "x"),
            (zh ? "拷贝" : "Copy", #selector(NSText.copy(_:)), "c"),
            (zh ? "粘贴" : "Paste", #selector(NSText.paste(_:)), "v"),
            (zh ? "全选" : "Select All", #selector(NSText.selectAll(_:)), "a"),
        ]))
        main.addItem(menu(zh ? "窗口" : "Window", [
            (zh ? "最小化" : "Minimize", #selector(NSWindow.performMiniaturize(_:)), "m"),
            (zh ? "关闭" : "Close", #selector(NSWindow.performClose(_:)), "w"),
        ]))
        return main
    }
}

enum LinkGetMenuBarLauncher {
    @MainActor
    static func run() {
        let app = NSApplication.shared
        let delegate = MenuBarAppDelegate()
        app.delegate = delegate
        app.run()
    }
}
