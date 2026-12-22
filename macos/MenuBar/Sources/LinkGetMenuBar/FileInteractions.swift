import AppKit
import LinkGetMenuBarCore
import QuickLook
import SwiftUI

struct FileActions: ViewModifier {
    @ObservedObject var model: AppModel
    let path: String?
    let original: String
    @Binding var preview: URL?
    var inPhotos = false
    var retry: (() -> Void)? = nil
    var diagnosis: (() -> Void)? = nil
    @StateObject private var lookup = FileLookup()
    private var target: FileTarget { FileTarget(id: original, path: path) }
    private var file: URL? { lookup.file(for: target) }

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
            if inPhotos {
                Button(model.t(.openPhotos), action: openPhotos)
            } else if retry == nil {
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
        .modifier(LocalFileMonitor(target: target, lookup: lookup))
    }
}

@MainActor
func openPhotos() {
    guard let app = NSWorkspace.shared.urlForApplication(withBundleIdentifier: "com.apple.Photos") else { return }
    NSWorkspace.shared.open(app)
}

struct FileTarget: Equatable {
    let id: String?
    let path: String?
}

/// A refresh, including an activation notification, supersedes the previous
/// lookup. The path check also covers the render before onChange fires.
@MainActor
final class FileLookup: ObservableObject {
    private let resolve: @Sendable (String) -> URL?
    private var task: Task<Void, Never>?
    @Published private var resolved: (FileTarget, URL?)?

    init(resolve: @escaping @Sendable (String) -> URL? = { existingFile($0) }) {
        self.resolve = resolve
    }

    func file(for target: FileTarget) -> URL? {
        resolved?.0 == target ? resolved?.1 : nil
    }

    func cancel() {
        task?.cancel()
        task = nil
    }

    @discardableResult
    func refresh(_ target: FileTarget, show: ((URL?) -> Void)? = nil) -> Task<Void, Never> {
        cancel()
        let request = Task { [weak self, resolve] in
            guard !Task.isCancelled else { return }
            let url = await Task.detached { target.path.flatMap(resolve) }.value
            guard !Task.isCancelled, let self else { return }
            self.resolved = (target, url)
            self.task = nil
            show?(url)
        }
        task = request
        return request
    }
}

struct LocalFileMonitor: ViewModifier {
    let target: FileTarget
    let lookup: FileLookup

    func body(content: Content) -> some View {
        content
            .onAppear { lookup.refresh(target) }
            .onChange(of: target) { lookup.refresh($0) }
            .onDisappear { lookup.cancel() }
            .onReceive(NotificationCenter.default.publisher(for: NSApplication.didBecomeActiveNotification)) { _ in
                lookup.refresh(target)
            }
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

struct MediaGrid {
    let sections: [[String]]
    let columns: Int

    func move(from selection: String?, key: UInt16) -> String? {
        let ids = sections.flatMap { $0 }
        guard let selection, let current = ids.firstIndex(of: selection) else { return ids.first }
        if key == 123 || key == 124 {
            return ids[min(max(0, current + (key == 123 ? -1 : 1)), ids.count - 1)]
        }
        let rows = sections.flatMap { section in
            stride(from: 0, to: section.count, by: columns).map {
                section[$0..<min($0 + columns, section.count)]
            }
        }
        guard let row = rows.firstIndex(where: { $0.contains(selection) }),
              let index = rows[row].firstIndex(of: selection) else { return nil }
        let next = row + (key == 125 ? 1 : -1)
        guard rows.indices.contains(next) else { return selection }
        let column = index - rows[row].startIndex
        return rows[next][rows[next].startIndex + min(column, rows[next].count - 1)]
    }
}

private struct MediaNavigation: ViewModifier {
    @ObservedObject var model: AppModel
    let grid: MediaGrid
    @Binding var selection: String?
    let path: String?
    @Binding var preview: URL?
    let scroll: ScrollViewProxy
    @StateObject private var lookup = FileLookup()

    func body(content: Content) -> some View {
        let target = FileTarget(id: selection, path: path)
        content.background(MediaKeys { key in
            guard !model.isCommandPaletteOpen, !model.isOnboardingVisible, model.activeSheet == nil else { return false }
            if key == 49 {
                guard !model.isHeadlessCapture, target.path != nil, selection == target.id else { return false }
                lookup.refresh(target) { url in
                    if selection == target.id { preview = url }
                }
            } else {
                guard let id = grid.move(from: selection, key: key) else { return false }
                lookup.cancel()
                selection = id
                scroll.scrollTo(id)
            }
            return true
        })
        .onChange(of: target) { _ in lookup.cancel() }
        .onDisappear { lookup.cancel() }
        .quickLookPreview($preview)
    }
}

extension View {
    func mediaKeys(model: AppModel, sections: [[String]], selection: Binding<String?>, columns: Int,
                   path: String?, preview: Binding<URL?>, scroll: ScrollViewProxy) -> some View {
        modifier(MediaNavigation(model: model, grid: MediaGrid(sections: sections, columns: columns),
                                 selection: selection, path: path, preview: preview, scroll: scroll))
    }
}
