import AppKit
import SwiftUI

final class MenuBarAppDelegate: NSObject, NSApplicationDelegate {
    func applicationDidFinishLaunching(_ notification: Notification) {
        // Menu-bar-only app (`LSUIElement = true`): never show a Dock icon even when launched via `swift run`.
        NSApplication.shared.setActivationPolicy(.accessory)
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool {
        false
    }
}

struct LinkGetMenuBarApp: App {
    @NSApplicationDelegateAdaptor(MenuBarAppDelegate.self) private var appDelegate
    @StateObject private var model: AppModel
    private let workspaceController: WorkspaceWindowController

    init() {
        let appModel = AppModel()
        let controller = WorkspaceWindowController(model: appModel)
        appModel.onOpenWorkspaceWindow = { [weak controller] in
            controller?.showOrFocus()
        }
        _model = StateObject(wrappedValue: appModel)
        self.workspaceController = controller
    }

    var body: some Scene {
        MenuBarExtra {
            PopoverView(model: model)
        } label: {
            HStack(spacing: 3) {
                Image(systemName: model.menuBarSymbolName)
                if model.badgeCount > 0 {
                    Text("\(model.badgeCount)")
                        .font(.caption2.monospacedDigit())
                }
            }
        }
        .menuBarExtraStyle(.window)
    }
}
