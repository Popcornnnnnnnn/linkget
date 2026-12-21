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
            // 1. Stats-Style Live Telemetry Header (Ring Gauge + 3 Semantic Counters)
            statsTelemetryStrip
                .padding(.horizontal, 10)
                .padding(.top, 10)
                .padding(.bottom, 8)

            // 2. Maccy Auto-Focused Quick Capture Input
            captureInputSection
                .padding(.horizontal, 10)
                .padding(.bottom, 8)

            // 3. Brand-Colored 1-Click Clipboard Row
            if let pending = model.state.pendingClipboardLink, pending.url != model.urlInput {
                clipboardSuggestionRow(pending)
                    .padding(.horizontal, 8)
                    .padding(.bottom, 6)
            }

            // 4. Single-Line Color-Coded Control Strip
            controlStrip
                .padding(.horizontal, 10)
                .padding(.bottom, 8)

            if showAdvancedOptions {
                popoverDivider
                advancedOptionsPanel
                    .padding(.horizontal, 10)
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
                .padding(10)
            }

            popoverDivider

            // 5. Stats-Style Live Download Queue
            liveQueueSection
                .padding(.vertical, 6)

            popoverDivider

            // 6. Maccy Native Footer Menu
            nativeMenuFooter
                .padding(.horizontal, 6)
                .padding(.vertical, 6)
        }
        .frame(width: 356)
        .fixedSize(horizontal: false, vertical: true)
        .background {
            if forcedPalette != nil || model.isHeadlessCapture {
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

    private var popoverDivider: some View {
        Rectangle()
            .fill(palette.isDark ? Color.white.opacity(0.10) : Color.black.opacity(0.08))
            .frame(height: hairline)
    }

    // MARK: - 1. Stats-Style Telemetry Strip (Visual Ring + Semantic KPIs)

    private var statsTelemetryStrip: some View {
        let isDownloading = model.state.activeTaskCount > 0
        let ringColor: Color = isDownloading
            ? Color(hex: 0x007AFF)
            : (model.cliLoadState == .ready ? Color(hex: 0x34C759) : Color(hex: 0xFF9F0A))
        let ringSecondary: Color = isDownloading
            ? Color(hex: 0x32ADE6)
            : (model.cliLoadState == .ready ? Color(hex: 0x30D158) : Color(hex: 0xFFCC00))
        let ringProgress = isDownloading ? activeAverageProgress : doctorScore
        let ringText = isDownloading
            ? "\(Int(activeAverageProgress * 100))%"
            : (model.cliLoadState == .ready ? "\(Int(doctorScore * 100))%" : "!")

        return HStack(spacing: 12) {
            StatsGaugeRing(
                progress: ringProgress,
                color: ringColor,
                centerText: ringText,
                secondaryColor: ringSecondary,
                size: 46,
                lineWidth: 5.0
            )

            VStack(alignment: .leading, spacing: 5) {
                HStack(spacing: 6) {
                    Text(isDownloading
                         ? (isZh ? "正在保存媒体" : "Saving Media")
                         : (model.cliLoadState == .ready
                            ? (isZh ? "LinkGet 引擎就绪" : "LinkGet Ready")
                            : (isZh ? "组件待检查" : "Check Engine")))
                        .font(.system(size: 12.5, weight: .semibold))
                        .foregroundStyle(palette.textPrimary)
                        .lineLimit(1)
                    Spacer(minLength: 4)
                    Text(model.options.destination == .photos
                         ? (isZh ? "→ 照片" : "→ Photos")
                         : (isZh ? "→ 文件夹" : "→ Folder"))
                        .font(.system(size: 10.5, weight: .semibold))
                        .foregroundStyle(model.options.destination == .photos ? Color(hex: 0xFF2D55) : Color(hex: 0x007AFF))
                }

                HStack(spacing: 12) {
                    telemetryMetric(
                        color: Color(hex: 0x007AFF),
                        label: isZh ? "进行中" : "Active",
                        value: "\(model.state.activeTaskCount)"
                    )
                    telemetryMetric(
                        color: Color(hex: 0xFF9500),
                        label: isZh ? "媒体库" : "Saved",
                        value: "\(model.state.history.count)"
                    )
                    telemetryMetric(
                        color: Color(hex: 0x34C759),
                        label: isZh ? "账号" : "Accounts",
                        value: "\(connectedAccountCount)/\(model.accounts.count)"
                    )
                }
            }
        }
        .padding(.horizontal, 10)
        .padding(.vertical, 8)
        .background(
            RoundedRectangle(cornerRadius: 10, style: .continuous)
                .fill(palette.isDark ? Color.white.opacity(0.065) : Color.white.opacity(0.68))
        )
        .overlay(
            RoundedRectangle(cornerRadius: 10, style: .continuous)
                .strokeBorder(palette.isDark ? Color.white.opacity(0.08) : Color.black.opacity(0.06), lineWidth: hairline)
        )
    }

    private func telemetryMetric(color: Color, label: String, value: String) -> some View {
        HStack(spacing: 4) {
            Circle()
                .fill(color)
                .frame(width: 6, height: 6)
            Text(label)
                .font(.system(size: 10.5))
                .foregroundStyle(palette.textSecondary)
            Text(value)
                .font(.system(size: 11, weight: .semibold, design: .rounded))
                .monospacedDigit()
                .foregroundStyle(palette.textPrimary)
        }
    }

    // MARK: - 2. Quick Capture Input

    private var captureInputSection: some View {
        let detectedColor = model.detectedInputLink.map { StatsBrandColors.forPlatform($0.site) } ?? palette.accent
        return VStack(alignment: .leading, spacing: 6) {
            HStack(spacing: 7) {
                if let detected = model.detectedInputLink {
                    MacIconTile(symbol: detected.symbolName, color: detectedColor, size: 20, iconScale: 0.50)
                } else {
                    Image(systemName: "link")
                        .font(.system(size: 12.5, weight: .semibold))
                        .foregroundStyle(palette.accent)
                        .frame(width: 20)
                }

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
                }

                Button {
                    model.startQuickSave()
                } label: {
                    Image(systemName: "arrow.down.circle.fill")
                        .font(.system(size: 19, weight: .medium))
                        .foregroundStyle(hasURL ? detectedColor : palette.textTertiary.opacity(0.45))
                }
                .buttonStyle(.plain)
                .disabled(!hasURL)
                .keyboardShortcut(.return, modifiers: .command)
                .help(model.primarySaveButtonTitle)
            }
            .padding(.leading, 8)
            .padding(.trailing, 6)
            .padding(.vertical, 6)
            .background(
                RoundedRectangle(cornerRadius: 9, style: .continuous)
                    .fill(palette.isDark ? Color.white.opacity(0.08) : Color.white.opacity(0.85))
            )
            .overlay(
                RoundedRectangle(cornerRadius: 9, style: .continuous)
                    .strokeBorder(
                        isURLFocused ? detectedColor.opacity(0.75) : (palette.isDark ? Color.white.opacity(0.10) : Color.black.opacity(0.08)),
                        lineWidth: isURLFocused ? 1.5 : hairline
                    )
            )

            if let detected = model.detectedInputLink {
                HStack(spacing: 6) {
                    Circle()
                        .fill(detectedColor)
                        .frame(width: 6, height: 6)
                    Text(detected.localizedSiteName(lang: model.lang))
                        .font(.system(size: 11, weight: .semibold))
                        .foregroundStyle(detectedColor)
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
                            .foregroundStyle(detectedColor)
                    }
                    .buttonStyle(.plain)
                }
                .padding(.horizontal, 4)
            }
        }
    }

    // MARK: - 3. Brand-Colored 1-Click Clipboard Row

    private func clipboardSuggestionRow(_ pending: DetectedLink) -> some View {
        let localizedSite = pending.localizedSiteName(lang: model.lang)
        let brandColor = StatsBrandColors.forPlatform(pending.site)
        return Button {
            model.applyPendingClipboardLink()
            isURLFocused = true
        } label: {
            HStack(spacing: 8) {
                MacIconTile(
                    symbol: pending.symbolName,
                    color: isClipboardHovered ? Color.white.opacity(0.25) : brandColor,
                    size: 24,
                    iconScale: 0.48
                )

                VStack(alignment: .leading, spacing: 1) {
                    Text(isZh ? "剪贴板 · \(localizedSite)" : "Clipboard · \(localizedSite)")
                        .font(.system(size: 11.5, weight: .semibold))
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
                    .font(.system(size: 10.5, weight: .semibold))
                    .foregroundStyle(isClipboardHovered ? .white : brandColor)
                    .padding(.horizontal, 8)
                    .padding(.vertical, 3)
                    .background(
                        Capsule()
                            .fill(isClipboardHovered ? Color.white.opacity(0.24) : brandColor.opacity(0.14))
                    )
            }
            .padding(.horizontal, 8)
            .padding(.vertical, 5.5)
            .background(
                RoundedRectangle(cornerRadius: 8, style: .continuous)
                    .fill(isClipboardHovered ? brandColor : (palette.isDark ? brandColor.opacity(0.12) : brandColor.opacity(0.08)))
            )
            .overlay(
                RoundedRectangle(cornerRadius: 8, style: .continuous)
                    .strokeBorder(brandColor.opacity(isClipboardHovered ? 0 : 0.22), lineWidth: hairline)
            )
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .onHover { isClipboardHovered = $0 }
    }

    // MARK: - 4. Single-Line Color-Coded Control Strip

    private var controlStrip: some View {
        HStack(spacing: 6) {
            HStack(spacing: 2) {
                destinationSegment(.photos, symbol: "photo.fill", tint: Color(hex: 0xFF2D55), label: isZh ? "照片" : "Photos")
                destinationSegment(.folder, symbol: "folder.fill", tint: Color(hex: 0x007AFF), label: isZh ? "文件夹" : "Folder")
            }
            .padding(2)
            .background(
                RoundedRectangle(cornerRadius: 7, style: .continuous)
                    .fill(palette.isDark ? Color.white.opacity(0.07) : Color.black.opacity(0.055))
            )

            Spacer(minLength: 4)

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

            Button {
                withAnimation(.easeOut(duration: 0.14)) {
                    showAdvancedOptions.toggle()
                }
            } label: {
                Image(systemName: "slider.horizontal.3")
                    .font(.system(size: 11, weight: .semibold))
                    .foregroundStyle(showAdvancedOptions ? .white : palette.textSecondary)
                    .frame(width: 24, height: 22)
                    .background(
                        RoundedRectangle(cornerRadius: 6, style: .continuous)
                            .fill(showAdvancedOptions
                                  ? palette.accent
                                  : (palette.isDark ? Color.white.opacity(0.08) : Color.white.opacity(0.75)))
                    )
            }
            .buttonStyle(.plain)
            .help(model.t(.advancedOptions))
        }
    }

    private func destinationSegment(_ dest: SaveDestination, symbol: String, tint: Color, label: String) -> some View {
        let active = model.options.destination == dest
        return Button {
            withAnimation(.easeOut(duration: 0.12)) {
                model.options.destination = dest
                model.state.settings.defaultDestination = dest
                model.saveSettings()
            }
        } label: {
            HStack(spacing: 4) {
                Image(systemName: symbol)
                    .font(.system(size: 10.5, weight: .semibold))
                    .foregroundStyle(active ? tint : palette.textSecondary)
                Text(label)
                    .font(.system(size: 11, weight: active ? .semibold : .medium))
                    .foregroundStyle(active ? palette.textPrimary : palette.textSecondary)
                    .lineLimit(1)
            }
            .padding(.horizontal, 7.5)
            .padding(.vertical, 3.5)
            .background(
                RoundedRectangle(cornerRadius: 5, style: .continuous)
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
                .fill(palette.isDark ? Color.white.opacity(0.08) : Color.white.opacity(0.78))
        )
        .overlay(
            RoundedRectangle(cornerRadius: 6, style: .continuous)
                .strokeBorder(palette.isDark ? Color.white.opacity(0.08) : Color.black.opacity(0.06), lineWidth: hairline)
        )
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
                            .foregroundStyle(Color(hex: 0xAF52DE))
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
                    .foregroundStyle(palette.textTertiary)
                    .textCase(.uppercase)
                Spacer()
                if model.state.activeTaskCount > 0 {
                    Text(isZh ? "\(model.state.activeTaskCount) 项进行中" : "\(model.state.activeTaskCount) active")
                        .font(.system(size: 10.5, weight: .semibold))
                        .monospacedDigit()
                        .foregroundStyle(Color(hex: 0x007AFF))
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
            .padding(.bottom, 2)

            if model.state.tasks.isEmpty {
                HStack(spacing: 8) {
                    Circle()
                        .fill(Color(hex: 0x34C759))
                        .frame(width: 6.5, height: 6.5)
                    Text(isZh ? "空闲中 · 拖入链接、.torrent 或二维码即可保存" : "Idle · Drop any link, .torrent, or QR image")
                        .font(.system(size: 11.5))
                        .foregroundStyle(palette.textSecondary)
                        .lineLimit(1)
                    Spacer()
                }
                .padding(.horizontal, 12)
                .padding(.vertical, 6)
            } else {
                VStack(spacing: 2) {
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
        let siteColor = StatsBrandColors.forPlatform(task.site)
        let barColor = statusColor(for: task.status)
        return VStack(alignment: .leading, spacing: 4) {
            HStack(spacing: 8) {
                MacIconTile(
                    symbol: task.status == .completed ? "checkmark" : (task.status == .failed ? "exclamationmark" : "arrow.down"),
                    color: task.status == .running ? siteColor : barColor,
                    size: 22,
                    iconScale: 0.48
                )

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
                            .font(.system(size: 11, weight: .bold, design: .rounded))
                            .monospacedDigit()
                            .foregroundStyle(siteColor)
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
                        Image(systemName: "folder.fill")
                            .font(.system(size: 11.5))
                            .foregroundStyle(Color(hex: 0x007AFF))
                            .frame(width: 22, height: 22)
                    }
                    .buttonStyle(.plain)
                    .help(model.t(.revealInFinder))
                } else if task.status == .failed {
                    Button {
                        model.retryTask(task)
                    } label: {
                        Image(systemName: "arrow.clockwise")
                            .font(.system(size: 11.5, weight: .semibold))
                            .foregroundStyle(Color(hex: 0xFF9500))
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
                            .fill(
                                LinearGradient(
                                    colors: [siteColor.opacity(0.85), siteColor],
                                    startPoint: .leading,
                                    endPoint: .trailing
                                )
                            )
                            .frame(width: max(12, geo.size.width * CGFloat(max(0.12, task.progress))))
                    }
                }
                .frame(height: 4)
                .padding(.leading, 30)
            }
        }
        .padding(.horizontal, 8)
        .padding(.vertical, 5.5)
        .background(
            RoundedRectangle(cornerRadius: 7, style: .continuous)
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

    // MARK: - 7. Maccy Native Footer Menu

    private var nativeMenuFooter: some View {
        VStack(spacing: 1) {
            MaccyMenuRow(
                title: isZh ? "打开 LinkGet 主窗口…" : "Open Workspace…",
                symbol: "macwindow",
                tint: Color(hex: 0x007AFF),
                shortcut: "⌘⇧W"
            ) {
                onDismissPopover?()
                dismiss()
                model.openWorkspace()
            }
            .keyboardShortcut("w", modifiers: [.command, .shift])

            MaccyMenuRow(
                title: isZh ? "偏好设置…" : "Settings…",
                symbol: "gearshape.fill",
                tint: Color(hex: 0x64748B),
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
                tint: Color(hex: 0xFF3B30),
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
