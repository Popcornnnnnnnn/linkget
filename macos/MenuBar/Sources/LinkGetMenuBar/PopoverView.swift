import AppKit
import LinkGetMenuBarCore
import SwiftUI
import UniformTypeIdentifiers

/// Form 1 — Stats × Maccy Frosted-Glass Menu Bar Control Center (`356pt` wide)
/// • Authentic `Stats`-style top telemetry ring + 3 instant semantic KPIs (Active / Library / Accounts)
/// • Auto-focused quick capture bar with brand-colored platform tiles & 1-click clipboard fill
/// • Color-coded single-line destination & quality strip (`Photos` / `Folder`, `Auto ▾`, `Best ▾`)
/// • Vivid Stats-style live download queue with colored progress bars & hover actions
/// • Maccy native hover-highlighted footer menu (`Open Workspace`, `Settings`, `Quit`)
struct PopoverView: View {
    @Environment(\.dismiss) private var dismiss
    @Environment(\.displayScale) private var displayScale
    @Environment(\.isGlassPanel) private var glass
    @ObservedObject private var systemAppearance = SystemAppearanceMonitor.shared
    @ObservedObject var model: AppModel
    var forcedPalette: LinkGetPalette? = nil
    var onDismissPopover: (() -> Void)? = nil

    @FocusState private var isURLFocused: Bool
    @State private var showAdvancedOptions: Bool = false
    @State private var hoveredTaskID: String? = nil
    @State private var isClipboardHovered: Bool = false
    @State private var hoveredControl: String? = nil

    private var palette: LinkGetPalette {
        forcedPalette ?? LinkGetPalette.resolve(model.state.settings.theme, systemIsDark: systemAppearance.isDark)
    }

    private var hairline: CGFloat { 1.0 / max(1.0, displayScale) }
    private var isZh: Bool { model.lang.isChinese }
    private var hasURL: Bool { !model.currentNormalizedURL.isEmpty }

    private var connectedAccountCount: Int {
        model.accounts.filter { $0.state == .connected }.count
    }

    private var activeAverageProgress: Double {
        let running = model.state.tasks.filter { $0.status == .running || $0.status == .queued }
        guard !running.isEmpty else { return 0 }
        let sum = running.reduce(0.0) { $0 + max(0.08, $1.progress) }
        return sum / Double(running.count)
    }

    private var doctorScore: Double {
        guard let checks = model.doctorStatus?.checks, !checks.isEmpty else {
            return model.cliLoadState == .ready ? 1.0 : 0.25
        }
        let ok = checks.filter(\.ok).count
        return Double(ok) / Double(checks.count)
    }

    var body: some View {
        VStack(spacing: 0) {
            // 1. Quiet 1-Line Native Header (no bloated 100% ring)
            compactHeader
                .padding(.horizontal, glass ? 20 : 12)
                .padding(.top, glass ? 15 : 10)
                .padding(.bottom, glass ? 11 : 8)

            // 2. Maccy Auto-Focused Quick Capture Input
            captureInputSection
                .padding(.horizontal, glass ? 12 : 10)
                .padding(.bottom, 8)

            // 3. Quiet 1-Click Clipboard Row
            if let pending = model.state.pendingClipboardLink, pending.url != model.urlInput {
                clipboardSuggestionRow(pending)
                    .padding(.horizontal, glass ? 12 : 10)
                    .padding(.bottom, 8)
            }

            // 4. Airy Borderless Inline Option Line (Raycast / Linear / Apple Native style)
            controlStrip
                .padding(.horizontal, glass ? 14 : 10)
                .padding(.bottom, glass ? 10 : 7)

            if showAdvancedOptions {
                popoverDivider
                advancedOptionsPanel
                    .padding(.horizontal, glass ? 14 : 10)
                    .padding(.vertical, 8)
            }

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
                .padding(.horizontal, glass ? 12 : 10)
                .padding(.vertical, glass ? 2 : 10)
            }

            popoverDivider

            // 5. Stats-Style Live Download Queue
            liveQueueSection
                .padding(.vertical, 6)

            popoverDivider

            // 6. Maccy Native Footer Menu
            if glass {
                glassFooter
                    .padding(.horizontal, 14)
                    .padding(.top, 6)
                    .padding(.bottom, 14)
            } else {
                nativeMenuFooter
                    .padding(.horizontal, 6)
                    .padding(.vertical, 6)
            }
        }
        .frame(width: 356)
        .fixedSize(horizontal: false, vertical: true)
        .background {
            if glass {
                palette.glassBase
            } else if forcedPalette != nil || model.isHeadlessCapture {
                palette.canvas
            } else {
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

    @ViewBuilder private var popoverDivider: some View {
        if !glass {
            Rectangle()
                .fill(palette.isDark ? Color.white.opacity(0.10) : Color.black.opacity(0.08))
                .frame(height: hairline)
        }
    }

    /// Glass shows whatever is behind the panel, so small text needs the stronger grey.
    private var quietText: Color { glass ? palette.textSecondary : palette.textTertiary }

    // MARK: - 1. Quiet 1-Line Native Header

    private var compactHeader: some View {
        let isDownloading = model.state.activeTaskCount > 0
        let expiredCount = model.accounts.filter { $0.state == .expired }.count
        let statusDotColor: Color = isDownloading
            ? palette.accent
            : (model.cliLoadState == .ready ? palette.green : palette.amber)

        return HStack(spacing: 7) {
            Circle()
                .fill(statusDotColor)
                .frame(width: 6.5, height: 6.5)

            Text(isDownloading
                 ? (isZh ? "正在保存 · \(Int(activeAverageProgress * 100))%" : "Saving · \(Int(activeAverageProgress * 100))%")
                 : (model.cliLoadState == .ready
                    ? (isZh ? "LinkGet 就绪" : "LinkGet Ready")
                    : (isZh ? "组件待检查" : "Check Engine")))
                .font(.system(size: 12, weight: .semibold))
                .foregroundStyle(palette.textPrimary)
                .lineLimit(1)

            Spacer(minLength: 6)

            if expiredCount > 0 {
                Button {
                    onDismissPopover?()
                    dismiss()
                    model.openWorkspace(section: .accounts)
                } label: {
                    HStack(spacing: 3) {
                        Image(systemName: "exclamationmark.triangle.fill")
                            .font(.system(size: 9.5))
                        Text(isZh ? "\(expiredCount) 个账号过期" : "\(expiredCount) expired")
                            .font(.system(size: 10.5, weight: .medium))
                    }
                    .foregroundStyle(palette.amberText)
                    .padding(.horizontal, 6.5)
                    .padding(.vertical, 2)
                    .background(Capsule().fill(palette.amberSoft))
                }
                .buttonStyle(.plain)
            } else {
                Text(isZh
                     ? "媒体库 \(model.state.history.count) · 账号 \(connectedAccountCount)/\(model.accounts.count)"
                     : "\(model.state.history.count) saved · \(connectedAccountCount)/\(model.accounts.count)")
                    .font(.system(size: 10.5, weight: .medium))
                    .monospacedDigit()
                    .foregroundStyle(quietText)
                    .lineLimit(1)
            }
        }
    }

    // MARK: - 2. Quick Capture Input

    private var captureInputSection: some View {
        return VStack(alignment: .leading, spacing: 6) {
            HStack(spacing: 7) {
                Image(systemName: model.detectedInputLink?.symbolName ?? "link")
                    .font(.system(size: 12, weight: .medium))
                    .foregroundStyle(model.detectedInputLink != nil ? palette.accent : palette.textTertiary)
                    .frame(width: 18)

                LinearTextField(
                    placeholder: isZh ? "粘贴链接、磁力链或分享文案，回车即存" : "Paste link, magnet, or share text",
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
                    .accessibilityLabel(model.t(.clearAction))
                }

                Button {
                    model.startQuickSave()
                } label: {
                    Image(systemName: "arrow.down.circle.fill")
                        .font(.system(size: 18, weight: .medium))
                        .foregroundStyle(hasURL ? palette.accent : palette.textTertiary.opacity(0.42))
                }
                .buttonStyle(.plain)
                .disabled(!hasURL)
                .keyboardShortcut(.return, modifiers: .command)
                .help(model.primarySaveButtonTitle)
                .accessibilityLabel(model.primarySaveButtonTitle)
            }
            .padding(.leading, glass ? 12 : 9)
            .padding(.trailing, 6)
            .padding(.vertical, glass ? 8 : 6)
            .background {
                if !glass {
                    RoundedRectangle(cornerRadius: 8, style: .continuous)
                        .fill(palette.isDark ? Color.white.opacity(0.07) : Color.white.opacity(0.88))
                }
            }
            .overlay {
                if !glass {
                    RoundedRectangle(cornerRadius: 8, style: .continuous)
                        .strokeBorder(
                            isURLFocused ? palette.accent.opacity(0.65) : (palette.isDark ? Color.white.opacity(0.10) : Color.black.opacity(0.09)),
                            lineWidth: isURLFocused ? 1.25 : hairline
                        )
                }
            }
            .modifier(GlassIsland(enabled: glass, shape: Capsule()))

            if let detected = model.detectedInputLink {
                HStack(spacing: 6) {
                    Circle()
                        .fill(palette.accent)
                        .frame(width: 5.5, height: 5.5)
                    Text(detected.localizedSiteName(lang: model.lang))
                        .font(.system(size: 11, weight: .medium))
                        .foregroundStyle(palette.textPrimary)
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
                .padding(.horizontal, glass ? 10 : 4)
            }
        }
    }

    // MARK: - 3. Quiet 1-Click Clipboard Row

    private func clipboardSuggestionRow(_ pending: DetectedLink) -> some View {
        let localizedSite = pending.localizedSiteName(lang: model.lang)
        return Button {
            model.applyPendingClipboardLink()
            isURLFocused = true
        } label: {
            HStack(spacing: 8) {
                Image(systemName: pending.symbolName)
                    .font(.system(size: 12, weight: .medium))
                    .foregroundStyle(isClipboardHovered ? .white : palette.textSecondary)
                    .frame(width: 22, height: 22)
                    .background(
                        RoundedRectangle(cornerRadius: 5.5, style: .continuous)
                            .fill(isClipboardHovered ? Color.white.opacity(0.18) : (palette.isDark ? Color.white.opacity(0.07) : Color.black.opacity(0.05)))
                    )

                VStack(alignment: .leading, spacing: 1) {
                    Text(isZh ? "剪贴板 · \(localizedSite)" : "Clipboard · \(localizedSite)")
                        .font(.system(size: 11.5, weight: .medium))
                        .foregroundStyle(isClipboardHovered ? .white : palette.textPrimary)
                        .lineLimit(1)
                    Text(LinkDetector.compactDisplayToken(for: pending.url))
                        .font(.system(size: 10.5))
                        .foregroundStyle(isClipboardHovered ? Color.white.opacity(0.85) : palette.textSecondary)
                        .lineLimit(1)
                        .truncationMode(.middle)
                }

                Spacer(minLength: 6)

                Text(isZh ? "填入" : "Paste")
                    .font(.system(size: 10.5, weight: .medium))
                    .foregroundStyle(isClipboardHovered ? .white : palette.textSecondary)
                    .padding(.horizontal, 7.5)
                    .padding(.vertical, 2.5)
                    .background(
                        Capsule()
                            .fill(isClipboardHovered ? Color.white.opacity(0.22) : (palette.isDark ? Color.white.opacity(0.08) : Color.black.opacity(0.06)))
                    )
            }
            .padding(.horizontal, 8)
            .padding(.vertical, 5.5)
            .background(
                RoundedRectangle(cornerRadius: glass ? 14 : 7.5, style: .continuous)
                    .fill(isClipboardHovered ? palette.accent : (glass ? palette.glassFill.opacity(0.6) : palette.isDark ? Color.white.opacity(0.05) : Color.black.opacity(0.035)))
            )
            .overlay(
                RoundedRectangle(cornerRadius: glass ? 14 : 7.5, style: .continuous)
                    .strokeBorder(isClipboardHovered ? Color.clear : (palette.isDark ? Color.white.opacity(0.07) : Color.black.opacity(0.06)), lineWidth: hairline)
            )
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .onHover { isClipboardHovered = $0 }
    }

    // MARK: - 4. Airy Borderless Inline Option Line (Zero Box Clutter)

    private var controlStrip: some View {
        HStack(spacing: 2) {
            // Destination menu (Apple Photos / Local Folder)
            Menu {
                Button {
                    setDestination(.photos)
                } label: {
                    HStack {
                        Label(isZh ? "Apple 照片" : "Apple Photos", systemImage: "photo")
                        if model.options.destination == .photos { Image(systemName: "checkmark") }
                    }
                }
                Button {
                    setDestination(.folder)
                } label: {
                    HStack {
                        Label(isZh ? "本地文件夹" : "Local Folder", systemImage: "folder")
                        if model.options.destination == .folder { Image(systemName: "checkmark") }
                    }
                }
                Divider()
                Button(isZh ? "选择保存文件夹…" : "Choose Folder…") {
                    setDestination(.folder)
                    model.chooseDestinationFolder()
                }
            } label: {
                inlineOptionChip(
                    id: "dest",
                    symbol: model.options.destination == .photos ? "photo" : "folder",
                    title: model.options.destination == .photos
                        ? (isZh ? "存至照片" : "Photos")
                        : (isZh ? "存至文件夹" : "Folder")
                )
            }
            .menuStyle(.button)
            .buttonStyle(.plain)
            .menuIndicator(.hidden)

            inlineDot

            // Mode menu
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
                inlineOptionChip(
                    id: "mode",
                    symbol: nil,
                    title: L10n.modeLabel(model.options.mode, lang: model.lang)
                )
            }
            .menuStyle(.button)
            .buttonStyle(.plain)
            .menuIndicator(.hidden)

            inlineDot

            // Quality menu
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
                        model.runInspect()
                    }
                }
            } label: {
                inlineOptionChip(
                    id: "quality",
                    symbol: nil,
                    title: L10n.qualityLabel(model.options.quality, lang: model.lang)
                )
            }
            .menuStyle(.button)
            .buttonStyle(.plain)
            .menuIndicator(.hidden)

            Spacer(minLength: 4)

            // Quiet disclosure toggle for Advanced Options (same visual grammar!)
            Button {
                withAnimation(.easeOut(duration: 0.14)) {
                    showAdvancedOptions.toggle()
                }
            } label: {
                HStack(spacing: 3) {
                    Text(isZh ? "更多" : "More")
                        .font(.system(size: 11.5, weight: .medium))
                        .foregroundStyle(showAdvancedOptions ? palette.accentText : palette.textSecondary)
                    Image(systemName: showAdvancedOptions ? "chevron.up" : "chevron.down")
                        .font(.system(size: 8.5, weight: .semibold))
                        .foregroundStyle(showAdvancedOptions ? palette.accentText : palette.textTertiary)
                }
                .padding(.horizontal, 6)
                .frame(height: 22)
                .background(
                    RoundedRectangle(cornerRadius: glass ? 11 : 5, style: .continuous)
                        .fill(showAdvancedOptions
                              ? palette.accentSoft
                              : (hoveredControl == "more"
                                 ? (palette.isDark ? Color.white.opacity(0.08) : Color.black.opacity(0.055))
                                 : Color.clear))
                )
                .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .onHover { hoveredControl = $0 ? "more" : (hoveredControl == "more" ? nil : hoveredControl) }
            .help(model.t(.advancedOptions))
        }
        .frame(height: 22)
    }

    private func setDestination(_ dest: SaveDestination) {
        withAnimation(.easeOut(duration: 0.12)) {
            model.options.destination = dest
            model.state.settings.defaultDestination = dest
            model.saveSettings()
        }
    }

    private var inlineDot: some View {
        Text("·")
            .font(.system(size: 11, weight: .semibold))
            .foregroundStyle(palette.textTertiary.opacity(0.65))
    }

    private func inlineOptionChip(id: String, symbol: String?, title: String) -> some View {
        let hovered = hoveredControl == id
        return HStack(spacing: 3.5) {
            if let symbol {
                Image(systemName: symbol)
                    .font(.system(size: 10.5, weight: .medium))
                    .foregroundStyle(hovered ? palette.textPrimary : palette.textSecondary)
            }
            Text(title)
                .font(.system(size: 11.5, weight: .medium))
                .foregroundStyle(hovered ? palette.textPrimary : palette.textSecondary)
                .lineLimit(1)
            Image(systemName: "chevron.down")
                .font(.system(size: 8, weight: .semibold))
                .foregroundStyle(palette.textTertiary)
        }
        .padding(.horizontal, 6)
        .frame(height: 22)
        .background(
            RoundedRectangle(cornerRadius: glass ? 11 : 5, style: .continuous)
                .fill(hovered ? (palette.isDark ? Color.white.opacity(0.08) : Color.black.opacity(0.055)) : Color.clear)
        )
        .contentShape(Rectangle())
        .onHover { hoveredControl = $0 ? id : (hoveredControl == id ? nil : hoveredControl) }
    }

    // MARK: - 5. Compact Advanced Options Panel

    private var advancedOptionsPanel: some View {
        VStack(alignment: .leading, spacing: 8) {
            if model.options.destination == .folder {
                HStack(spacing: 6) {
                    Image(systemName: "folder.fill")
                        .font(.system(size: 11))
                        .foregroundStyle(Color(hex: 0x007AFF))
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

            HStack {
                Button {
                    Task { await model.scanClipboardQR() }
                } label: {
                    HStack(spacing: 5) {
                        Image(systemName: "qrcode.viewfinder")
                            .font(.system(size: 11, weight: .medium))
                            .foregroundStyle(palette.textSecondary)
                        Text(isZh ? "识别剪贴板二维码图片" : "Decode Clipboard QR Image")
                            .font(.system(size: 11.5, weight: .medium))
                    }
                }
                .buttonStyle(LinearGhostButtonStyle(compact: true))
                Spacer()
            }
        }
    }

    // MARK: - 6. Stats-Style Live Queue

    private var liveQueueSection: some View {
        VStack(alignment: .leading, spacing: 3) {
            HStack {
                Text(isZh ? "实时队列" : "Activity")
                    .font(.system(size: 10.5, weight: .semibold))
                    .foregroundStyle(quietText)
                    .textCase(.uppercase)
                Spacer()
                if model.state.activeTaskCount > 0 {
                    Text(isZh ? "\(model.state.activeTaskCount) 项进行中" : "\(model.state.activeTaskCount) active")
                        .font(.system(size: 10.5, weight: .semibold))
                        .monospacedDigit()
                        .foregroundStyle(glass ? palette.accentText : Color(hex: 0x007AFF))
                } else if !model.state.tasks.isEmpty {
                    Button(isZh ? "清除已完成" : "Clear") {
                        model.state.clearFinishedTasks()
                    }
                    .font(.system(size: 10.5))
                    .foregroundStyle(quietText)
                    .buttonStyle(.plain)
                }
            }
            .padding(.horizontal, glass ? 20 : 12)
            .padding(.bottom, 2)

            if model.state.tasks.isEmpty {
                HStack(spacing: 7) {
                    Text(isZh ? "暂无任务 · 拖入链接、.torrent 或二维码即可保存" : "Idle · Drop any link, .torrent, or QR image")
                        .font(.system(size: 11.5))
                        .foregroundStyle(quietText)
                        .lineLimit(1)
                    Spacer()
                }
                .padding(.horizontal, glass ? 20 : 12)
                .padding(.vertical, 5)
            } else {
                VStack(spacing: 2) {
                    ForEach(model.state.tasks.prefix(4)) { task in
                        queueRow(task)
                    }
                }
                .padding(.horizontal, glass ? 12 : 6)
            }
        }
    }

    private func queueRow(_ task: DownloadTaskItem) -> some View {
        let hovered = hoveredTaskID == task.id
        let barColor = statusColor(for: task.status)
        return VStack(alignment: .leading, spacing: 4) {
            HStack(spacing: 8) {
                Circle()
                    .fill(barColor)
                    .frame(width: 7, height: 7)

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
                            .font(.system(size: 11, weight: .semibold, design: .rounded))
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
                    .accessibilityLabel(model.t(.cancelAction))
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
                    .accessibilityLabel(model.t(.revealInFinder))
                    .help(model.t(.revealInFinder))
                } else if task.status == .failed {
                    Button {
                        model.retryTask(task)
                    } label: {
                        Image(systemName: "arrow.clockwise")
                            .font(.system(size: 11.5, weight: .medium))
                            .foregroundStyle(palette.textSecondary)
                            .frame(width: 22, height: 22)
                    }
                    .buttonStyle(.plain)
                    .accessibilityLabel(model.t(.retryAction))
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
                .frame(height: 3.5)
                .padding(.leading, 15)
            }
        }
        .padding(.horizontal, 8)
        .padding(.vertical, 5.5)
        .background(
            RoundedRectangle(cornerRadius: glass ? 12 : 7, style: .continuous)
                .fill(hovered ? (palette.isDark ? Color.white.opacity(0.07) : Color.black.opacity(0.045)) : Color.clear)
        )
        .onHover { hoveredTaskID = $0 ? task.id : (hoveredTaskID == task.id ? nil : hoveredTaskID) }
    }

    private func statusColor(for status: TaskStatus) -> Color {
        switch status {
        case .queued, .running: return Color(hex: 0x007AFF)
        case .completed: return Color(hex: 0x34C759)
        case .failed: return Color(hex: 0xFF3B30)
        case .cancelled: return palette.textTertiary
        }
    }

    private func statusSubtitle(for task: DownloadTaskItem) -> String {
        let site = LinkDetector.localizedSiteName(task.site, lang: model.lang)
        switch task.status {
        case .queued:
            return "\(site) · \(isZh ? "排队中" : "Queued")"
        case .running:
            let detail = [task.speedText, task.etaText].filter { !$0.isEmpty }.joined(separator: " · ")
            return "\(site) · \(detail.isEmpty ? (isZh ? "下载中" : "Downloading") : detail)"
        case .completed:
            return "\(site) · \(isZh ? "已完成" : "Completed")"
        case .failed:
            return "\(site) · \(ErrorDiagnoser.shortFailureReason(for: task.diagnosisCode, lang: model.lang) ?? (isZh ? "失败" : "Failed"))"
        case .cancelled:
            return "\(site) · \(isZh ? "已取消" : "Cancelled")"
        }
    }

    // MARK: - 7. Maccy Native Footer Menu (Monochrome SF Symbols)

    private var nativeMenuFooter: some View {
        VStack(spacing: 1) {
            MaccyMenuRow(
                title: isZh ? "打开 LinkGet 主窗口…" : "Open Workspace…",
                symbol: "macwindow",
                tint: palette.textSecondary,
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
                tint: palette.textSecondary,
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
                tint: palette.textSecondary,
                shortcut: "⌘Q"
            ) {
                NSApplication.shared.terminate(nil)
            }
            .keyboardShortcut("q", modifiers: .command)
        }
    }

    private var glassFooter: some View {
        HStack(spacing: 8) {
            Button {
                onDismissPopover?()
                model.openWorkspace()
            } label: {
                Label(isZh ? "打开主窗口" : "Open Window", systemImage: "macwindow")
                    .font(.system(size: 12, weight: .medium))
                    .foregroundStyle(palette.textPrimary)
                    .padding(.horizontal, 13)
                    .frame(height: 30)
                    .contentShape(Capsule())
            }
            .buttonStyle(.plain)
            .liquidGlass(in: Capsule(), fill: palette.glassFill, interactive: true)
            .keyboardShortcut("w", modifiers: [.command, .shift])
            .help("⌘⇧W")

            Spacer(minLength: 8)

            GlassIconButton(symbol: "gearshape", label: isZh ? "偏好设置（⌘,）" : "Settings (⌘,)") {
                onDismissPopover?()
                model.openWorkspace(section: .settings)
            }
            .keyboardShortcut(",", modifiers: .command)

            GlassIconButton(symbol: "power", label: isZh ? "退出 LinkGet（⌘Q）" : "Quit LinkGet (⌘Q)") {
                NSApplication.shared.terminate(nil)
            }
            .keyboardShortcut("q", modifiers: .command)
        }
    }

    private var dropHighlightOverlay: some View {
        RoundedRectangle(cornerRadius: glass ? 20 : 10, style: .continuous)
            .strokeBorder(palette.accent, style: StrokeStyle(lineWidth: 2, dash: [6, 4]))
            .background(palette.accentSoft.clipShape(RoundedRectangle(cornerRadius: glass ? 20 : 10, style: .continuous)))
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
