import AppKit
import LinkGetMenuBarCore
import SwiftUI
import UniformTypeIdentifiers

/// Form 1 — Native macOS Frosted-Glass Menu Bar Popover (Maccy × Stats UX)
/// • 348pt nimble native width backed by real `NSVisualEffectView(.popover)` vibrancy
/// • Auto-focused capture bar on open (Paste + Enter to save in < 1s)
/// • 1-click Maccy clipboard suggestion row when a supported link is on the clipboard
/// • Single airy Stats control row (`Photos | Folder`, `Auto ▾`, `Best ▾`, subtle `⋯` advanced toggle)
/// • Clean Stats-style live download queue with thin progress bars & hover actions
/// • Maccy full-width hover-highlighted native footer menu (`Open Workspace`, `Settings`, `Quit`)
struct PopoverView: View {
    @Environment(\.dismiss) private var dismiss
    @Environment(\.displayScale) private var displayScale
    @ObservedObject private var systemAppearance = SystemAppearanceMonitor.shared
    @ObservedObject var model: AppModel
    var forcedPalette: LinkGetPalette? = nil
    var onDismissPopover: (() -> Void)? = nil

    @FocusState private var isURLFocused: Bool
    @State private var showAdvancedOptions: Bool = false
    @State private var hoveredTaskID: String? = nil
    @State private var isClipboardHovered: Bool = false

    private var palette: LinkGetPalette {
        forcedPalette ?? LinkGetPalette.resolve(model.state.settings.theme, systemIsDark: systemAppearance.isDark)
    }

    private var hairline: CGFloat { 1.0 / max(1.0, displayScale) }
    private var isZh: Bool { model.lang.isChinese }
    private var hasURL: Bool { !model.currentNormalizedURL.isEmpty }

    var body: some View {
        VStack(spacing: 0) {
            // 1. Maccy-style Top Quick Capture Bar (auto-focused immediately on open)
            captureInputSection
                .padding(.horizontal, 10)
                .padding(.top, 10)
                .padding(.bottom, 8)

            // 2. Smart 1-click Maccy Clipboard Row (only shown when clipboard holds a new link)
            if let pending = model.state.pendingClipboardLink, pending.url != model.urlInput {
                clipboardSuggestionRow(pending)
                    .padding(.horizontal, 8)
                    .padding(.bottom, 6)
            }

            // 3. Compact 1-Line Stats Control Strip (Destination + Mode + Quality + Advanced toggle)
            controlStrip
                .padding(.horizontal, 10)
                .padding(.bottom, 8)

            // 4. Optional Collapsible Advanced Options (hidden by default for zero visual noise)
            if showAdvancedOptions {
                popoverDivider
                advancedOptionsPanel
                    .padding(.horizontal, 10)
                    .padding(.vertical, 8)
            }

            // 5. Inline Diagnosis Card (only shown when a failure needs human action)
            if let diag = model.activeDiagnosis {
                popoverDivider
                ErrorDiagnosisCardView(
                    card: diag,
                    lang: model.lang,
                    compact: true,
                    linkedTaskTitle: model.activeDiagnosisTaskTitle,
                    onFix: {
                        onDismissPopover?()
                        dismiss()
                        model.executeDiagnosisFix(diag)
                    },
                    onCopyCommand: { model.copyToClipboard(diag.suggestedCommand) },
                    onDismiss: {
                        model.activeDiagnosis = nil
                        model.activeDiagnosisTaskTitle = nil
                    }
                )
                .padding(10)
            }

            popoverDivider

            // 6. Stats-style Live Queue & Recent Transfers (zero nested boxes)
            liveQueueSection
                .padding(.vertical, 6)

            popoverDivider

            // 7. Maccy-style Native Hover Menu Footer
            nativeMenuFooter
                .padding(.horizontal, 6)
                .padding(.vertical, 6)
        }
        .frame(width: 348)
        .fixedSize(horizontal: false, vertical: true)
        .background {
            if forcedPalette != nil || model.isHeadlessCapture {
                palette.canvas
            } else {
                // Let NSPopover's own native macOS frosted glass material shine cleanly (zero double-blending)
                Color.clear
            }
        }
        .overlay {
            if model.isDropTargeted {
                dropHighlightOverlay
            }
        }
        .onDrop(of: [UTType.fileURL, UTType.url, UTType.plainText], isTargeted: $model.isDropTargeted) { providers in
            model.handleDrop(providers: providers)
        }
        .onAppear {
            model.onPopoverAppear()
            DispatchQueue.main.asyncAfter(deadline: .now() + 0.05) {
                isURLFocused = true
            }
        }
        .background(WindowAppearanceSync(theme: forcedPalette == nil ? model.state.settings.theme : (palette.isDark ? .dark : .light)))
        .environment(\.lgPalette, palette)
        .preferredColorScheme(forcedPalette != nil ? (palette.isDark ? .dark : .light) : (model.state.settings.theme == .system ? nil : (palette.isDark ? .dark : .light)))
    }

    private var popoverDivider: some View {
        Rectangle()
            .fill(palette.isDark ? Color.white.opacity(0.10) : Color.black.opacity(0.08))
            .frame(height: hairline)
    }

    // MARK: - 1. Maccy Auto-Focused Quick Capture Input

    private var captureInputSection: some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack(spacing: 7) {
                Image(systemName: model.detectedInputLink?.symbolName ?? "link")
                    .font(.system(size: 12.5, weight: .medium))
                    .foregroundStyle(model.detectedInputLink != nil ? palette.accentText : palette.textSecondary)
                    .frame(width: 16)

                LinearTextField(
                    placeholder: isZh ? "粘贴链接、磁力链或分享文案，回车即存…" : "Paste URL, magnet, or share text…",
                    text: $model.urlInput,
                    font: .system(size: 12.5),
                    onSubmit: {
                        if hasURL { model.startQuickSave() }
                    }
                )
                .focused($isURLFocused)

                if !model.urlInput.isEmpty {
                    Button {
                        model.urlInput = ""
                    } label: {
                        Image(systemName: "xmark.circle.fill")
                            .font(.system(size: 12))
                            .foregroundStyle(palette.textTertiary)
                    }
                    .buttonStyle(.plain)
                }

                // Inline QR scan icon
                Button {
                    Task { await model.scanClipboardQR() }
                } label: {
                    Image(systemName: "qrcode.viewfinder")
                        .font(.system(size: 12.5, weight: .medium))
                        .foregroundStyle(palette.textSecondary)
                        .frame(width: 24, height: 24)
                        .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                .help(model.t(.scanClipboardQR))

                // Compact inline primary Save trigger (lights up in Apple Blue when a link is ready)
                Button {
                    model.startQuickSave()
                } label: {
                    Image(systemName: "arrow.down.circle.fill")
                        .font(.system(size: 18, weight: .medium))
                        .foregroundStyle(hasURL ? palette.accent : palette.textTertiary.opacity(0.55))
                }
                .buttonStyle(.plain)
                .disabled(!hasURL)
                .keyboardShortcut(.return, modifiers: .command)
                .help(model.primarySaveButtonTitle)
            }
            .padding(.leading, 9)
            .padding(.trailing, 6)
            .padding(.vertical, 6)
            .background(
                RoundedRectangle(cornerRadius: 8, style: .continuous)
                    .fill(palette.isDark ? Color.white.opacity(0.08) : Color.black.opacity(0.055))
            )
            .overlay(
                RoundedRectangle(cornerRadius: 8, style: .continuous)
                    .strokeBorder(
                        isURLFocused ? palette.accent.opacity(0.65) : Color.clear,
                        lineWidth: 1.5
                    )
            )

            // Subtle inline site/passcode pill ONLY when a link is detected
            if let detected = model.detectedInputLink {
                HStack(spacing: 6) {
                    Image(systemName: detected.symbolName)
                        .font(.system(size: 10, weight: .semibold))
                        .foregroundStyle(palette.accentText)
                    Text(detected.localizedSiteName(lang: model.lang))
                        .font(.system(size: 11, weight: .medium))
                        .foregroundStyle(palette.accentText)
                    if let code = detected.passcode, !code.isEmpty {
                        Text("· \(model.t(.passcodeBadge)) \(code)")
                            .font(.system(size: 10.5, design: .monospaced))
                            .foregroundStyle(palette.textSecondary)
                    }
                    Spacer()
                    Button {
                        model.startQuickSave()
                    } label: {
                        Text(isZh ? "回车保存 ↩" : "Save ↩")
                            .font(.system(size: 10.5, weight: .semibold))
                            .foregroundStyle(palette.accentText)
                    }
                    .buttonStyle(.plain)
                }
                .padding(.horizontal, 4)
            }
        }
    }

    // MARK: - 2. Maccy-Style 1-Click Clipboard Suggestion Row

    private func clipboardSuggestionRow(_ pending: DetectedLink) -> some View {
        let localizedSite = pending.localizedSiteName(lang: model.lang)
        return Button {
            model.applyPendingClipboardLink()
            isURLFocused = true
        } label: {
            HStack(spacing: 8) {
                Image(systemName: pending.symbolName)
                    .font(.system(size: 11.5, weight: .medium))
                    .foregroundStyle(isClipboardHovered ? .white : palette.accentText)
                    .frame(width: 16)

                VStack(alignment: .leading, spacing: 1) {
                    Text(isZh ? "剪贴板 · \(localizedSite)" : "Clipboard · \(localizedSite)")
                        .font(.system(size: 11.5, weight: .medium))
                        .foregroundStyle(isClipboardHovered ? .white : palette.textPrimary)
                        .lineLimit(1)
                    Text(LinkDetector.compactDisplayToken(for: pending.url))
                        .font(.system(size: 10.5))
                        .foregroundStyle(isClipboardHovered ? Color.white.opacity(0.82) : palette.textSecondary)
                        .lineLimit(1)
                        .truncationMode(.middle)
                }

                Spacer(minLength: 6)

                Text(isZh ? "填入" : "Paste")
                    .font(.system(size: 10.5, weight: .semibold))
                    .foregroundStyle(isClipboardHovered ? .white : palette.accentText)
                    .padding(.horizontal, 7)
                    .padding(.vertical, 2.5)
                    .background(
                        Capsule()
                            .fill(isClipboardHovered ? Color.white.opacity(0.22) : palette.accentSoft)
                    )
            }
            .padding(.horizontal, 8)
            .padding(.vertical, 5.5)
            .background(
                RoundedRectangle(cornerRadius: 7, style: .continuous)
                    .fill(isClipboardHovered ? palette.accent : (palette.isDark ? Color.white.opacity(0.06) : Color.black.opacity(0.04)))
            )
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .onHover { isClipboardHovered = $0 }
    }

    // MARK: - 3. Single-Line Stats Control Strip

    private var controlStrip: some View {
        HStack(spacing: 6) {
            // Destination pill: Photos | Folder
            HStack(spacing: 2) {
                destinationSegment(.photos, symbol: "photo", label: isZh ? "照片" : "Photos")
                destinationSegment(.folder, symbol: "folder", label: isZh ? "文件夹" : "Folder")
            }
            .padding(2)
            .background(
                RoundedRectangle(cornerRadius: 6, style: .continuous)
                    .fill(palette.isDark ? Color.white.opacity(0.07) : Color.black.opacity(0.055))
            )

            Spacer(minLength: 4)

            // Type dropdown menu (Auto / Video / Photo / Audio / Article / AI Read / Web Media)
            Menu {
                ForEach(QuickSaveMode.allCases) { mode in
                    Button {
                        model.options.mode = mode
                    } label: {
                        HStack {
                            Text(L10n.modeLabel(mode, lang: model.lang))
                            if model.options.mode == mode {
                                Image(systemName: "checkmark")
                            }
                        }
                    }
                }
            } label: {
                compactMenuChip(title: L10n.modeLabel(model.options.mode, lang: model.lang))
            }
            .menuStyle(.button)
            .buttonStyle(.plain)
            .menuIndicator(.hidden)

            // Quality dropdown menu (Best / 4K / 1080p / 720p + Inspect Formats)
            Menu {
                ForEach(VideoQuality.allCases) { q in
                    Button {
                        model.options.quality = q
                        model.selectedFormatID = ""
                    } label: {
                        HStack {
                            Text(L10n.qualityLabel(q, lang: model.lang))
                            if model.options.quality == q && model.selectedFormatID.isEmpty {
                                Image(systemName: "checkmark")
                            }
                        }
                    }
                }
                if hasURL {
                    Divider()
                    Button(isZh ? "在主窗口选择详细画质…" : "Inspect Formats in Workspace…") {
                        onDismissPopover?()
                        dismiss()
                        model.openWorkspace(section: .inbox)
                        Task { await model.runInspect() }
                    }
                }
            } label: {
                compactMenuChip(title: L10n.qualityLabel(model.options.quality, lang: model.lang))
            }
            .menuStyle(.button)
            .buttonStyle(.plain)
            .menuIndicator(.hidden)

            // Subtle advanced options toggle
            Button {
                withAnimation(.easeOut(duration: 0.14)) {
                    showAdvancedOptions.toggle()
                }
            } label: {
                Image(systemName: "slider.horizontal.3")
                    .font(.system(size: 11, weight: .medium))
                    .foregroundStyle(showAdvancedOptions ? palette.accentText : palette.textSecondary)
                    .frame(width: 24, height: 22)
                    .background(
                        RoundedRectangle(cornerRadius: 6, style: .continuous)
                            .fill(showAdvancedOptions
                                  ? palette.accentSoft
                                  : (palette.isDark ? Color.white.opacity(0.07) : Color.black.opacity(0.055)))
                    )
            }
            .buttonStyle(.plain)
            .help(model.t(.advancedOptions))
        }
    }

    private func destinationSegment(_ dest: SaveDestination, symbol: String, label: String) -> some View {
        let active = model.options.destination == dest
        return Button {
            withAnimation(.easeOut(duration: 0.12)) {
                model.options.destination = dest
                model.state.settings.defaultDestination = dest
                model.saveSettings()
            }
        } label: {
            HStack(spacing: 3.5) {
                Image(systemName: symbol)
                    .font(.system(size: 10, weight: active ? .semibold : .regular))
                Text(label)
                    .font(.system(size: 11, weight: active ? .semibold : .medium))
                    .lineLimit(1)
            }
            .foregroundStyle(active ? palette.textPrimary : palette.textSecondary)
            .padding(.horizontal, 7)
            .padding(.vertical, 3.5)
            .background(
                RoundedRectangle(cornerRadius: 4.5, style: .continuous)
                    .fill(active ? palette.segmentedThumb : Color.clear)
            )
            .shadow(color: (active && !palette.isDark) ? Color.black.opacity(0.08) : .clear, radius: 1.5, y: 0.5)
        }
        .buttonStyle(.plain)
    }

    private func compactMenuChip(title: String) -> some View {
        HStack(spacing: 3.5) {
            Text(title)
                .font(.system(size: 11, weight: .medium))
                .foregroundStyle(palette.textPrimary)
                .lineLimit(1)
            Image(systemName: "chevron.down")
                .font(.system(size: 8.5, weight: .semibold))
                .foregroundStyle(palette.textTertiary)
        }
        .padding(.horizontal, 7.5)
        .padding(.vertical, 4)
        .background(
            RoundedRectangle(cornerRadius: 6, style: .continuous)
                .fill(palette.isDark ? Color.white.opacity(0.07) : Color.black.opacity(0.055))
        )
    }

    // MARK: - 4. Compact Advanced Options Panel

    private var advancedOptionsPanel: some View {
        VStack(alignment: .leading, spacing: 8) {
            if model.options.destination == .folder {
                HStack(spacing: 6) {
                    Image(systemName: "folder")
                        .font(.system(size: 11))
                        .foregroundStyle(palette.textSecondary)
                    Text(model.options.folderPath.isEmpty ? "~/Downloads" : (model.options.folderPath as NSString).abbreviatingWithTildeInPath)
                        .font(.system(size: 11, design: .monospaced))
                        .foregroundStyle(palette.textSecondary)
                        .lineLimit(1)
                        .truncationMode(.middle)
                    Spacer()
                    Button(isZh ? "选择…" : "Choose…") {
                        model.chooseDestinationFolder()
                    }
                    .buttonStyle(LinearGhostButtonStyle(compact: true))
                }
            }

            HStack(spacing: 12) {
                Toggle(isZh ? "封面" : "Cover", isOn: $model.options.saveCover)
                    .toggleStyle(.checkbox)
                    .font(.system(size: 11.5))
                Toggle(isZh ? "字幕" : "Subs", isOn: $model.options.saveSubs)
                    .toggleStyle(.checkbox)
                    .font(.system(size: 11.5))
                Toggle(isZh ? "弹幕" : "Danmaku", isOn: $model.options.danmaku)
                    .toggleStyle(.checkbox)
                    .font(.system(size: 11.5))
                Toggle("GIF", isOn: $model.options.gif)
                    .toggleStyle(.checkbox)
                    .font(.system(size: 11.5))
            }
            .foregroundStyle(palette.textPrimary)

            HStack(spacing: 8) {
                Text(isZh ? "编码" : "Codec")
                    .font(.system(size: 11))
                    .foregroundStyle(palette.textSecondary)
                LinearSegmentedControl(
                    options: [VideoCodec.compat, .size, .quality].map {
                        LinearSegmentedOption(value: $0, title: L10n.codecLabel($0, lang: model.lang))
                    },
                    selection: $model.options.codec,
                    compact: true
                )
            }
        }
    }

    // MARK: - 5. Stats-Style Live Queue & Recent Activity

    private var liveQueueSection: some View {
        VStack(alignment: .leading, spacing: 2) {
            HStack {
                Text(isZh ? "下载队列" : "Downloads")
                    .font(.system(size: 10.5, weight: .semibold))
                    .foregroundStyle(palette.textTertiary)
                    .textCase(.uppercase)
                Spacer()
                if model.state.activeTaskCount > 0 {
                    Text(isZh ? "\(model.state.activeTaskCount) 项进行中" : "\(model.state.activeTaskCount) active")
                        .font(.system(size: 10.5, weight: .medium))
                        .monospacedDigit()
                        .foregroundStyle(palette.accentText)
                } else if !model.state.tasks.isEmpty {
                    Button(isZh ? "清除已完成" : "Clear") {
                        model.state.clearFinishedTasks()
                    }
                    .font(.system(size: 10.5))
                    .foregroundStyle(palette.textTertiary)
                    .buttonStyle(.plain)
                }
            }
            .padding(.horizontal, 12)
            .padding(.bottom, 3)

            if model.state.tasks.isEmpty {
                HStack(spacing: 7) {
                    Image(systemName: "tray")
                        .font(.system(size: 11))
                        .foregroundStyle(palette.textTertiary)
                    Text(isZh ? "暂无下载 · 可直接拖入链接或 .torrent" : "No downloads · Drop links or .torrent here")
                        .font(.system(size: 11.5))
                        .foregroundStyle(palette.textTertiary)
                        .lineLimit(1)
                    Spacer()
                }
                .padding(.horizontal, 12)
                .padding(.vertical, 6)
            } else {
                VStack(spacing: 1) {
                    ForEach(model.state.tasks.prefix(4)) { task in
                        queueRow(task)
                    }
                }
                .padding(.horizontal, 6)
            }
        }
    }

    private func queueRow(_ task: DownloadTaskItem) -> some View {
        let hovered = hoveredTaskID == task.id
        return VStack(alignment: .leading, spacing: 4) {
            HStack(spacing: 8) {
                Circle()
                    .fill(statusColor(for: task.status))
                    .frame(width: 6.5, height: 6.5)

                VStack(alignment: .leading, spacing: 1) {
                    Text(task.title)
                        .font(.system(size: 12, weight: .medium))
                        .foregroundStyle(palette.textPrimary)
                        .lineLimit(1)
                        .truncationMode(.middle)
                    Text(statusSubtitle(for: task))
                        .font(.system(size: 10.5))
                        .monospacedDigit()
                        .foregroundStyle(task.status == .failed ? palette.redText : palette.textSecondary)
                        .lineLimit(1)
                }

                Spacer(minLength: 6)

                if task.status == .running || task.status == .queued {
                    if task.progress > 0 {
                        Text("\(Int(task.progress * 100))%")
                            .font(.system(size: 10.5, weight: .semibold))
                            .monospacedDigit()
                            .foregroundStyle(palette.accentText)
                    }
                    Button {
                        model.cancelTask(task)
                    } label: {
                        Image(systemName: "xmark.circle.fill")
                            .font(.system(size: 12.5))
                            .foregroundStyle(palette.textTertiary)
                    }
                    .buttonStyle(.plain)
                    .help(model.t(.cancelAction))
                } else if task.status == .completed, let path = task.outputPath {
                    Button {
                        model.revealInFinder(path: path)
                    } label: {
                        Image(systemName: "folder")
                            .font(.system(size: 11.5))
                            .foregroundStyle(palette.textSecondary)
                            .frame(width: 22, height: 22)
                    }
                    .buttonStyle(.plain)
                    .help(model.t(.revealInFinder))
                } else if task.status == .failed {
                    Button {
                        model.retryTask(task)
                    } label: {
                        Image(systemName: "arrow.clockwise")
                            .font(.system(size: 11.5, weight: .medium))
                            .foregroundStyle(palette.accentText)
                            .frame(width: 22, height: 22)
                    }
                    .buttonStyle(.plain)
                    .help(model.t(.retryAction))
                }
            }

            if task.status == .running {
                GeometryReader { geo in
                    ZStack(alignment: .leading) {
                        Capsule()
                            .fill(palette.isDark ? Color.white.opacity(0.10) : Color.black.opacity(0.08))
                        Capsule()
                            .fill(palette.accent)
                            .frame(width: max(12, geo.size.width * CGFloat(max(0.12, task.progress))))
                    }
                }
                .frame(height: 3)
                .padding(.leading, 14)
            }
        }
        .padding(.horizontal, 8)
        .padding(.vertical, 5.5)
        .background(
            RoundedRectangle(cornerRadius: 6, style: .continuous)
                .fill(hovered ? (palette.isDark ? Color.white.opacity(0.07) : Color.black.opacity(0.045)) : Color.clear)
        )
        .onHover { hoveredTaskID = $0 ? task.id : (hoveredTaskID == task.id ? nil : hoveredTaskID) }
    }

    private func statusColor(for status: TaskStatus) -> Color {
        switch status {
        case .queued, .running: return palette.accent
        case .completed: return palette.green
        case .failed: return palette.red
        case .cancelled: return palette.textTertiary
        }
    }

    private func statusSubtitle(for task: DownloadTaskItem) -> String {
        switch task.status {
        case .queued:
            return "\(task.site) · \(isZh ? "排队中" : "Queued")"
        case .running:
            let detail = [task.speedText, task.etaText].filter { !$0.isEmpty }.joined(separator: " · ")
            return "\(task.site) · \(detail.isEmpty ? (isZh ? "下载中" : "Downloading") : detail)"
        case .completed:
            return "\(task.site) · \(isZh ? "已完成" : "Completed")"
        case .failed:
            return "\(task.site) · \(isZh ? "失败" : "Failed")"
        case .cancelled:
            return "\(task.site) · \(isZh ? "已取消" : "Cancelled")"
        }
    }

    // MARK: - 6. Maccy-Style Native Hover Menu Footer

    private var nativeMenuFooter: some View {
        VStack(spacing: 1) {
            MaccyMenuRow(
                title: isZh ? "打开 LinkGet 主窗口…" : "Open Workspace…",
                symbol: "macwindow",
                shortcut: "⌘⇧W"
            ) {
                onDismissPopover?()
                dismiss()
                model.openWorkspace()
            }
            .keyboardShortcut("w", modifiers: [.command, .shift])

            MaccyMenuRow(
                title: isZh ? "偏好设置…" : "Settings…",
                symbol: "gearshape",
                shortcut: "⌘,"
            ) {
                onDismissPopover?()
                dismiss()
                model.openWorkspace(section: .settings)
            }
            .keyboardShortcut(",", modifiers: .command)

            MaccyMenuRow(
                title: isZh ? "退出 LinkGet" : "Quit LinkGet",
                symbol: "power",
                shortcut: "⌘Q"
            ) {
                NSApplication.shared.terminate(nil)
            }
            .keyboardShortcut("q", modifiers: .command)
        }
    }

    private var dropHighlightOverlay: some View {
        RoundedRectangle(cornerRadius: 10, style: .continuous)
            .strokeBorder(palette.accent, style: StrokeStyle(lineWidth: 2, dash: [6, 4]))
            .background(palette.accentSoft.clipShape(RoundedRectangle(cornerRadius: 10, style: .continuous)))
            .overlay(
                VStack(spacing: 6) {
                    Image(systemName: "arrow.down.doc.fill")
                        .font(.system(size: 22))
                        .foregroundStyle(palette.accentText)
                    Text(isZh ? "松开以导入链接、种子或二维码" : "Drop URL, .torrent, or QR image")
                        .font(.system(size: 12, weight: .semibold))
                        .foregroundStyle(palette.textPrimary)
                }
            )
            .padding(6)
    }
}
