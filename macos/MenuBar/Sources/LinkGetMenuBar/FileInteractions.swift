import AppKit
import LinkGetMenuBarCore
import QuickLook
import SwiftUI

struct FileActions: ViewModifier {
    @ObservedObject var model: AppModel
    let path: String?
    let original: String
    @Binding var preview: URL?
    var retry: (() -> Void)? = nil
    var diagnosis: (() -> Void)? = nil
    @State private var file: URL?

    private var sourceLink: String {
        original.lowercased().hasPrefix("t.me/") ? "https://" + original : original
    }

    func body(content: Content) -> some View {
        Group {
            if let file {
                content.onDrag { NSItemProvider(object: file as NSURL) }
            } else {
                content
            }
        }
        .contextMenu {
            if retry == nil {
                Group {
                    Button(model.t(.openAction)) { if let file { NSWorkspace.shared.open(file) } }
                    Button(model.t(.revealInFinder)) { if let file { NSWorkspace.shared.activateFileViewerSelecting([file]) } }
                    Button(model.t(.quickLook)) { preview = file }
                }.disabled(file == nil)
                if file == nil {
                    Text(model.t(.fileUnavailable))
                }
            }
            if let retry { Button(model.t(.retryAction), action: retry) }
            if let diagnosis { Button(model.t(.diagnosisBadge), action: diagnosis) }
            Divider()
            Button(model.t(.copyLink)) { model.copyToClipboard(original) }
            Button(model.t(.libraryOpenOriginal)) { model.openExternalURL(sourceLink) }
                .disabled(!["https", "http"].contains(URL(string: sourceLink)?.scheme?.lowercased() ?? ""))
        }
        .modifier(LocalFileMonitor(path: path, file: $file))
    }
}

struct LocalFileMonitor: ViewModifier {
    let path: String?
    @Binding var file: URL?

    func body(content: Content) -> some View {
        content
            .task(id: path) { await refresh() }
            .onReceive(NotificationCenter.default.publisher(for: NSApplication.didBecomeActiveNotification)) { _ in
                Task { await refresh() }
            }
    }

    @MainActor private func refresh() async {
        let value = await Task.detached { [path] in existingFile(path) }.value
        if !Task.isCancelled { file = value }
    }
}

/// Scope unmodified navigation keys to this particular workspace window.
struct MediaKeys: NSViewRepresentable {
    let action: (UInt16) -> Bool
    func makeNSView(context: Context) -> Monitor {
        let view = Monitor()
        view.action = action
        return view
    }
    func updateNSView(_ view: Monitor, context: Context) { view.action = action }

    final class Monitor: NSView {
        var action: ((UInt16) -> Bool)?
        private var token: Any?
        override func viewDidMoveToWindow() {
            super.viewDidMoveToWindow()
            if let token { NSEvent.removeMonitor(token); self.token = nil }
            guard window != nil else { return }
            token = NSEvent.addLocalMonitorForEvents(matching: .keyDown) { [weak self] event in
                guard let self, let window, window.isKeyWindow, event.window === window,
                      !(window.firstResponder is NSTextView), !(window.firstResponder is NSTextField),
                      event.modifierFlags.intersection([.command, .option, .control, .shift]).isEmpty,
                      [49, 123, 124, 125, 126].contains(event.keyCode),
                      action?(event.keyCode) == true else { return event }
                return nil
            }
        }
        deinit { if let token { NSEvent.removeMonitor(token) } }
    }
}

extension View {
    func mediaKeys(model: AppModel, ids: [String], selection: Binding<String?>, columns: Int,
                   path: String?, preview: Binding<URL?>, scroll: ScrollViewProxy) -> some View {
        background(MediaKeys { key in
            guard !ids.isEmpty, !model.isCommandPaletteOpen, !model.isOnboardingVisible, model.activeSheet == nil else { return false }
            if key == 49 {
                guard !model.isHeadlessCapture, let path else { return false }
                Task { @MainActor in preview.wrappedValue = await Task.detached { existingFile(path) }.value }
            } else {
                let current = selection.wrappedValue.flatMap { ids.firstIndex(of: $0) }
                let step = key == 125 ? columns : key == 126 ? -columns : key == 123 ? -1 : 1
                let id = ids[current.map { min(max(0, $0 + step), ids.count - 1) } ?? 0]
                selection.wrappedValue = id
                scroll.scrollTo(id)
            }
            return true
        }).quickLookPreview(preview)
    }
}
