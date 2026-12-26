import AppKit
import LinkGetMenuBarCore
import SwiftUI

/// Menu bar panel: paste, choose where it goes, watch it save.
struct PopoverView: View {
    @Environment(\.isGlass) private var glass
    @ObservedObject private var systemAppearance = SystemAppearanceMonitor.shared
    @ObservedObject var model: AppModel
    var forcedPalette: LinkGetPalette?
    var onDismissPopover: () -> Void = {}
    @FocusState private var inputFocused: Bool

    private var solid: LinkGetPalette {
        forcedPalette ?? LinkGetPalette.resolve(model.state.settings.theme, systemIsDark: systemAppearance.isDark)
    }
    private var palette: LinkGetPalette { glass ? solid.onGlass : solid }

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            LinkInput(model: model, focused: $inputFocused) {
                if model.isSearching { model.openWorkspace() } else { model.startQuickSave() }
            }
            VStack(spacing: 0) {
                Notices(model: model)
                if model.isBatch { BatchLinks(model: model).padding(.top, 2).padding(.bottom, 8) }
                else if model.hasLink && model.inboxPicker == nil { linkPreview.padding(.bottom, 8) }
                SaveOptionRows(model: model)
            }.padding(.horizontal, 14)
            DiagnosisSlot(model: model)
            JobList(model: model, limit: 4)
            footer.padding(.horizontal, 4).padding(.bottom, 4)
        }
        .padding(8)
        .frame(width: 360)
        .fixedSize(horizontal: false, vertical: true)
        .overlay(alignment: .bottom) { Toast(model: model) }
        .background { if glass { solid.glassBase } else if forcedPalette != nil { solid.canvas } }
        .onDrop(of: [.fileURL, .url, .plainText], isTargeted: $model.isDropTargeted) { model.handleDrop(providers: $0) }
        .onAppear {
            model.onPopoverAppear()
            guard !model.isHeadlessCapture else { return }
            DispatchQueue.main.asyncAfter(deadline: .now() + 0.05) { inputFocused = true }
        }
        .background(WindowAppearanceSync(theme: forcedPalette == nil ? model.state.settings.theme : (solid.isDark ? .dark : .light)))
        .environment(\.lgPalette, palette)
        .preferredColorScheme(forcedPalette != nil ? (solid.isDark ? .dark : .light) : (model.state.settings.theme == .system ? nil : (solid.isDark ? .dark : .light)))
    }

    private var linkPreview: some View {
        let summary = model.visiblePreview
        let site = LinkDetector.localizedSiteName(summary?.site ?? model.detectedInputLink?.site ?? "", lang: model.lang)
        let detail = summary.map { [site, $0.author, $0.durationText].filter { !$0.isEmpty }.joined(separator: " · ") }
            ?? (model.previewLoading ? model.t(.loadingPreview) : site)
        return HStack(spacing: 11) {
            MediaCover(title: summary?.title ?? "", kind: summary?.kind ?? "", thumbnail: summary?.thumbnailURL,
                       proxy: model.state.settings.proxyOverride, demo: model.isHeadlessCapture ? 0 : nil, radius: 8)
                .frame(width: 80, height: 50)
            VStack(alignment: .leading, spacing: 3) {
                Text(summary.map(\.title).flatMap { $0.isEmpty ? nil : $0 } ?? LinkDetector.compactDisplayToken(for: model.currentNormalizedURL))
                    .font(.system(size: 13, weight: .semibold)).foregroundStyle(palette.textPrimary).lineLimit(2)
                Text(detail).font(.system(size: 11.5)).foregroundStyle(palette.textSecondary).lineLimit(1)
            }
            Spacer(minLength: 0)
        }
    }

    private var footer: some View {
        HStack(spacing: 8) {
            Button { model.openWorkspace(section: .inbox) } label: {
                Label(model.tr("打开主窗口", "Open Window"), systemImage: "macwindow").font(.system(size: 13))
                    .foregroundStyle(palette.textPrimary).padding(.horizontal, 13).frame(height: 32)
                    .raised(16, interactive: true)
            }
            .shapedButton(Capsule())
            .keyboardShortcut("w", modifiers: [.command, .shift]).help("⌘⇧W")
            Spacer()
            let expired = model.accounts.contains { $0.state == .expired }
            GlassIconButton(symbol: "gearshape", label: model.tr("设置（⌘,）", "Settings (⌘,)"), showsDot: expired) {
                model.openWorkspace(section: expired ? .accounts : .settings)
            }
            .keyboardShortcut(",", modifiers: .command)
            Menu {
                ContentOptions(model: model)
                Divider()
                Button(model.t(.scanClipboardQR)) { Task { await model.scanClipboardQR() } }
                Divider()
                Button(model.tr("退出 LinkGet", "Quit LinkGet")) { model.shutdownAndQuit() }.keyboardShortcut("q", modifiers: .command)
            } label: { GlassIcon(symbol: "ellipsis").menuArea() }
                .fixedSize().menuButton(model.tr("更多", "More")).help(model.tr("更多", "More"))
        }
    }
}
