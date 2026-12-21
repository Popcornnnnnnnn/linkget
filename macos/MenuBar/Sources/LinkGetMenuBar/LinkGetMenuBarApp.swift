import AppKit
import Combine
import LinkGetMenuBarCore
import SwiftUI

/// Native AppKit `NSStatusItem` + `NSPopover(.transient)` host.
/// Guarantees the menu bar popover auto-closes immediately when opening Workspace,
/// clicking outside, or pressing Escape, and stays strictly menu-bar-only (`LSUIElement = true`).
@MainActor
final class MenuBarAppDelegate: NSObject, NSApplicationDelegate, NSPopoverDelegate {
    private var statusItem: NSStatusItem?
    private let popover = NSPopover()
    private let model = AppModel()
    private var workspaceController: WorkspaceWindowController?
    private var paletteController: CommandPalettePanelController?
    private var cancellables: Set<AnyCancellable> = []

    func applicationDidFinishLaunching(_ notification: Notification) {
        NSApplication.shared.setActivationPolicy(.accessory)

        let controller = WorkspaceWindowController(model: model)
        self.workspaceController = controller
        let palette = CommandPalettePanelController(model: model)
        self.paletteController = palette

        model.onOpenWorkspaceWindow = { [weak self] in
            self?.closePopover()
            self?.paletteController?.close()
            self?.workspaceController?.showOrFocus()
        }

        model.$isCommandPaletteOpen
            .removeDuplicates()
            .receive(on: RunLoop.main)
            .sink { [weak self] open in
                guard let self else { return }
                if open {
                    self.closePopover()
                    self.paletteController?.show()
                } else {
                    self.paletteController?.close()
                }
            }
            .store(in: &cancellables)

        popover.behavior = .transient
        popover.animates = true
        popover.delegate = self
        let hosting = NSHostingController(
            rootView: PopoverView(
                model: model,
                onDismissPopover: { [weak self] in
                    self?.closePopover()
                }
            )
        )
        hosting.sizingOptions = .preferredContentSize
        popover.contentViewController = hosting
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
                self?.paletteController?.syncAppearance()
            }
            .store(in: &cancellables)
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool {
        false
    }

    @objc private func togglePopover(_ sender: AnyObject?) {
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
        if popover.isShown {
            popover.performClose(nil)
        }
    }

    private func syncPopoverAppearance() {
        switch model.state.settings.theme {
        case .system:
            popover.appearance = nil
        case .dark:
            popover.appearance = NSAppearance(named: .darkAqua)
        case .light:
            popover.appearance = NSAppearance(named: .aqua)
        }
    }

    private func updateStatusItemButton() {
        guard let button = statusItem?.button else { return }
        let symbolName = model.menuBarSymbolName
        let image = NSImage(systemSymbolName: symbolName, accessibilityDescription: "LinkGet")
        image?.isTemplate = true
        button.image = image
        button.imagePosition = model.badgeCount > 0 ? .imageLeading : .imageOnly
        button.title = model.badgeCount > 0 ? " \(model.badgeCount)" : ""
        button.toolTip = "LinkGet"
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
