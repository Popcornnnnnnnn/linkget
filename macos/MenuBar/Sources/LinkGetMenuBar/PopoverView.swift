import LinkGetMenuBarCore
import SwiftUI
import UniformTypeIdentifiers

/// Form 1 — Linear-Grade Menu Bar Popover (400pt wide, content-adaptive height capped safely at 560pt)
struct PopoverView: View {
    @Environment(\.dismiss) private var dismiss
    @Environment(\.displayScale) private var displayScale
    @ObservedObject private var systemAppearance = SystemAppearanceMonitor.shared
    @ObservedObject var model: AppModel
    var forcedPalette: LinkGetPalette? = nil
    var onDismissPopover: (() -> Void)? = nil
    @FocusState private var isURLFocused: Bool
    @State private var isCancelHovered: Bool = false

    private var palette: LinkGetPalette {
        forcedPalette ?? LinkGetPalette.resolve(model.state.settings.theme, systemIsDark: systemAppearance.isDark)
    }

    private var hairline: CGFloat { 1.0 / max(1.0, displayScale) }

    private static let primaryModes: [QuickSaveMode] = [.auto, .video, .photo, .audio, .article]
    private static let secondaryModes: [QuickSaveMode] = [.read, .sniff]

    private var isSecondaryModeActive: Bool {
        Self.secondaryModes.contains(model.options.mode)
    }

    var body: some View {
        ZStack {
            VStack(spacing: 0) {
                headerBar
                LinearHairlineDivider()

                ViewThatFits(in: .vertical) {
                    popoverMainBody
                    ScrollView(.vertical, showsIndicators: false) {
                        popoverMainBody
                    }
                    .frame(maxHeight: 470)
                }

                LinearHairlineDivider()
                liveQueueFooter
            }
            .frame(width: 400)
            .frame(maxHeight: 610)
            .fixedSize(horizontal: false, vertical: true)
            .background(palette.canvas)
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
            }
        }
        .background(WindowAppearanceSync(theme: forcedPalette == nil ? model.state.settings.theme : (palette.isDark ? .dark : .light)))
        .environment(\.lgPalette, palette)
        .preferredColorScheme(forcedPalette != nil ? (palette.isDark ? .dark : .light) : (model.state.settings.theme == .system ? nil : (palette.isDark ? .dark : .light)))
    }

    private var popoverMainBody: some View {
        VStack(alignment: .leading, spacing: 11) {
            commandInputBox
            smartDetectionRow
            modeStrip
            destinationAndQualityRow
            advancedOptionsDisclosure
            primaryActionRow

            // Calm 1-line drop hint (hidden when inline diagnosis card is active so action buttons stay above fold)
            if model.activeDiagnosis == nil {
                HStack(spacing: 6) {
                    Image(systemName: "arrow.down.doc")
                        .font(.system(size: 10.5))
                        .foregroundStyle(palette.textTertiary)
                    Text(model.t(.dropHintOneLine))
                        .font(.system(size: 11))
                        .foregroundStyle(palette.textTertiary)
                        .lineLimit(1)
                    Spacer()
                }
                .padding(.horizontal, 2)
                .padding(.top, 1)
            }

            if let diag = model.activeDiagnosis {
                ErrorDiagnosisCardView(
                    card: diag,
                    lang: model.lang,
                    compact: true,
                    linkedTaskTitle: model.activeDiagnosisTaskTitle,
                    onFix: { model.executeDiagnosisFix(diag) },
                    onCopyCommand: { model.copyToClipboard(diag.suggestedCommand) },
                    onDismiss: {
                        model.activeDiagnosis = nil
                        model.activeDiagnosisTaskTitle = nil
                    }
                )
            }
        }
        .padding(.horizontal, 14)
        .padding(.top, 12)
        .padding(.bottom, 12)
    }

    // MARK: - Compact Header

    private var headerBar: some View {
        HStack(spacing: 8) {
            LinkGetLogoGlyph(size: 20)
            Text(model.t(.appName))
                .font(.system(size: 13.5, weight: .semibold))
                .foregroundStyle(palette.textPrimary)

            if model.state.activeTaskCount > 0 {
                LinearPillBadge(
                    text: "\(model.state.activeTaskCount)",
                    symbol: "arrow.down",
                    tint: palette.accentText,
                    background: palette.accentSoft
                )
            }

            Spacer()

            Button {
                onDismissPopover?()
                dismiss()
                model.commandPaletteQuery = ""
                model.isCommandPaletteOpen = true
            } label: {
                HStack(spacing: 4) {
                    Image(systemName: "magnifyingglass")
                        .font(.system(size: 10.5))
                    Text("⌘K")
                        .font(.system(size: 10.5, weight: .medium))
                        .monospacedDigit()
                }
                .foregroundStyle(palette.textSecondary)
                .padding(.horizontal, 7.5)
                .padding(.vertical, 4)
                .background(palette.secondaryControlFill)
                .clipShape(RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous))
                .overlay(
                    RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous)
                        .strokeBorder(palette.secondaryControlBorder, lineWidth: palette.isDark ? hairline : 1.0)
                )
                .shadow(color: palette.isDark ? .clear : Color.black.opacity(0.04), radius: 2, y: 1)
            }
            .buttonStyle(.plain)
            .keyboardShortcut("k", modifiers: .command)
            .help(model.t(.commandPalette))

            Button {
                onDismissPopover?()
                dismiss()
                model.openWorkspace()
            } label: {
                HStack(spacing: 5) {
                    Image(systemName: "macwindow")
                        .font(.system(size: 10.5, weight: .medium))
                    Text(model.t(.openWorkspace))
                        .font(.system(size: 11, weight: .medium))
                        .lineLimit(1)
                    Text("⌘⇧W")
                        .font(.system(size: 10.5, weight: .medium))
                        .foregroundStyle(palette.textSecondary)
                        .monospacedDigit()
                }
                .foregroundStyle(palette.textPrimary)
                .padding(.horizontal, 8.5)
                .padding(.vertical, 4)
                .background(palette.secondaryControlFill)
                .clipShape(RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous))
                .overlay(
                    RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous)
                        .strokeBorder(palette.secondaryControlBorder, lineWidth: palette.isDark ? hairline : 1.0)
                )
                .shadow(color: palette.isDark ? .clear : Color.black.opacity(0.04), radius: 2, y: 1)
            }
            .buttonStyle(.plain)
            .keyboardShortcut("w", modifiers: [.command, .shift])
        }
        .padding(.horizontal, 14)
        .padding(.vertical, 10)
        .background(palette.surface)
    }

    // MARK: - Command-Bar Input + Localized Clipboard Banner + QR Scan

    private var commandInputBox: some View {
        VStack(alignment: .leading, spacing: 8) {
            if let pending = model.state.pendingClipboardLink, pending.url != model.urlInput {
                let localizedSite = pending.localizedSiteName(lang: model.lang)
                let bannerText = model.lang.isChinese
                    ? "剪贴板中有\(localizedSite)链接"
                    : "\(localizedSite) link on clipboard"

                HStack(spacing: 8) {
                    Circle()
                        .fill(palette.accent)
                        .frame(width: 6, height: 6)
                    Text(bannerText)
                        .font(.system(size: 11.5, weight: .medium))
                        .foregroundStyle(palette.textPrimary)
                        .lineLimit(1)
                    Spacer(minLength: 6)
                    Button {
                        model.applyPendingClipboardLink()
                    } label: {
                        Text(model.urlInput.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
                             ? (model.lang.isChinese ? "填入" : "Paste")
                             : model.t(.useClipboardAction))
                            .font(.system(size: 10.5, weight: .semibold))
                            .foregroundStyle(palette.accentText)
                            .padding(.horizontal, 9)
                            .padding(.vertical, 3)
                            .background(Capsule().fill(palette.isDark ? palette.accent.opacity(0.24) : palette.surface))
                            .overlay(
                                Capsule()
                                    .strokeBorder(palette.accent.opacity(0.35), lineWidth: hairline)
                            )
                            .clipShape(Capsule())
                    }
                    .buttonStyle(.plain)
                }
                .padding(.horizontal, 10)
                .padding(.vertical, 6)
                .background(palette.accentSoft)
                .clipShape(RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous))
                .overlay(
                    RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous)
                        .strokeBorder(palette.accent.opacity(0.28), lineWidth: hairline)
                )
            }

            HStack(spacing: 6) {
                Image(systemName: model.detectedInputLink?.symbolName ?? "link")
                    .font(.system(size: 12.5, weight: .medium))
                    .foregroundStyle(model.detectedInputLink != nil ? palette.accentText : palette.textSecondary)
                    .frame(width: 16)

                Group {
                    if isURLFocused || model.urlInput.isEmpty {
                        LinearTextField(
                            placeholder: model.t(.inputPlaceholder),
                            text: $model.urlInput,
                            font: .system(size: 12.5),
                            onSubmit: { model.startQuickSave() }
                        )
                        .focused($isURLFocused)
                        .padding(.trailing, 4)
                    } else {
                        Text(LinkDetector.compactDisplayToken(for: model.urlInput))
                            .font(.system(size: 12.5, weight: .medium))
                            .foregroundStyle(palette.textPrimary)
                            .lineLimit(1)
                            .truncationMode(.middle)
                            .frame(maxWidth: .infinity, alignment: .leading)
                            .contentShape(Rectangle())
                            .onTapGesture {
                                isURLFocused = true
                            }
                    }
                }
                .frame(minHeight: 18)

                if !model.urlInput.isEmpty {
                    Button {
                        model.urlInput = ""
                    } label: {
                        Image(systemName: "xmark.circle.fill")
                            .font(.system(size: 12.5))
                            .foregroundStyle(palette.textTertiary)
                    }
                    .buttonStyle(.plain)
                }

                LinearIconButton(
                    symbol: "qrcode.viewfinder",
                    help: model.t(.scanClipboardQR)
                ) {
                    Task { await model.scanClipboardQR() }
                }
            }
            .padding(.leading, 10)
            .padding(.trailing, 6)
            .padding(.vertical, 6)
            .background(palette.surface)
            .clipShape(RoundedRectangle(cornerRadius: LGRadius.md, style: .continuous))
            .overlay(
                RoundedRectangle(cornerRadius: LGRadius.md, style: .continuous)
                    .strokeBorder(
                        (isURLFocused || model.isDropTargeted) ? palette.accentRing : palette.secondaryControlBorder,
                        lineWidth: (isURLFocused || model.isDropTargeted) ? 1.5 : (palette.isDark ? hairline : 1.0)
                    )
            )
        }
    }

    // MARK: - Smart Detection Pill (No Redundant Kind Chip, Inspect Merged into Quality Menu)

    @ViewBuilder
    private var smartDetectionRow: some View {
        if let detected = model.detectedInputLink {
            HStack(spacing: 6) {
                LinearPillBadge(
                    text: detected.localizedSiteName(lang: model.lang),
                    symbol: detected.symbolName,
                    tint: palette.accentText,
                    background: palette.accentSoft
                )

                if detected.kind == .panShare || detected.kind == .telegram || detected.kind == .torrentFile {
                    LinearPillBadge(
                        text: detected.localizedKindLabel(lang: model.lang),
                        tint: palette.textSecondary,
                        background: palette.elevated
                    )
                }

                if let code = detected.passcode, !code.isEmpty {
                    let sep = model.lang.isChinese ? "：" : ": "
                    LinearPillBadge(
                        text: "\(model.t(.passcodeBadge))\(sep)\(code)",
                        symbol: "key",
                        tint: palette.textSecondary,
                        background: palette.elevated,
                        borderColor: palette.border
                    )
                }

                Spacer(minLength: 4)
            }
        }
    }

    // MARK: - Unified LinearSegmentedControl Mode Strip + Compact More Menu

    private var modeStrip: some View {
        HStack(spacing: 6) {
            LinearSegmentedControl(
                options: Self.primaryModes.map { mode in
                    LinearSegmentedOption(value: mode, title: L10n.modeLabel(mode, lang: model.lang))
                },
                selection: $model.options.mode,
                expand: true,
                compact: true
            )

            Menu {
                ForEach(Self.secondaryModes) { mode in
                    Button {
                        model.options.mode = mode
                    } label: {
                        Label(L10n.modeLabel(mode, lang: model.lang), systemImage: mode.symbolName)
                    }
                }
            } label: {
                HStack(spacing: 4) {
                    Text(isSecondaryModeActive ? L10n.modeLabel(model.options.mode, lang: model.lang) : model.t(.moreModes))
                        .font(.system(size: 11, weight: isSecondaryModeActive ? .semibold : .medium))
                        .lineLimit(1)
                    Image(systemName: "chevron.down")
                        .font(.system(size: 8.5, weight: .semibold))
                        .foregroundStyle(isSecondaryModeActive ? palette.accentText : palette.textSecondary)
                }
                .foregroundStyle(isSecondaryModeActive ? palette.accentText : palette.textPrimary)
                .padding(.horizontal, 8.5)
                .padding(.vertical, 5)
                .background(
                    RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous)
                        .fill(isSecondaryModeActive ? palette.accentSoft : palette.secondaryControlFill)
                )
                .overlay(
                    RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous)
                        .strokeBorder(
                            isSecondaryModeActive ? palette.accent.opacity(0.4) : palette.secondaryControlBorder,
                            lineWidth: palette.isDark ? hairline : 1.0
                        )
                )
                .shadow(color: palette.isDark ? .clear : Color.black.opacity(0.04), radius: 2, y: 1)
            }
            .menuStyle(.button)
            .buttonStyle(.plain)
            .menuIndicator(.hidden)
            .fixedSize()
        }
    }

    // MARK: - Destination Segmented Control & Quality Menu (with Inspect Formats Merged)

    private var destinationAndQualityRow: some View {
        HStack(spacing: 8) {
            LinearSegmentedControl(
                options: [
                    LinearSegmentedOption(value: SaveDestination.photos, title: model.t(.destPhotos), symbol: "photo"),
                    LinearSegmentedOption(value: SaveDestination.folder, title: model.t(.destFolder), symbol: "folder"),
                ],
                selection: $model.options.destination,
                compact: true
            )

            Spacer(minLength: 4)

            Menu {
                ForEach(VideoQuality.allCases) { q in
                    Button {
                        model.setPopoverQuality(q)
                    } label: {
                        if model.options.quality == q && model.selectedFormatID.isEmpty {
                            Label(L10n.qualityLabel(q, lang: model.lang), systemImage: "checkmark")
                        } else {
                            Text(L10n.qualityLabel(q, lang: model.lang))
                        }
                    }
                }
                if !model.currentNormalizedURL.isEmpty {
                    Divider()
                    Button {
                        onDismissPopover?()
                        dismiss()
                        Task { await model.runInspect(openWorkspaceOnComplete: true) }
                    } label: {
                        Label(model.t(.chooseAllFormatsInWorkspace), systemImage: "slider.horizontal.3")
                    }
                }
            } label: {
                HStack(spacing: 5) {
                    Image(systemName: "slider.horizontal.3")
                        .font(.system(size: 10.5))
                        .foregroundStyle(palette.textSecondary)
                    Text(L10n.qualityLabel(model.options.quality, lang: model.lang))
                        .font(.system(size: 11, weight: .medium))
                        .foregroundStyle(palette.textPrimary)
                        .lineLimit(1)
                    Image(systemName: "chevron.down")
                        .font(.system(size: 8.5, weight: .semibold))
                        .foregroundStyle(palette.textSecondary)
                }
                .padding(.horizontal, 9)
                .padding(.vertical, 5)
                .background(palette.secondaryControlFill)
                .clipShape(RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous))
                .overlay(
                    RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous)
                        .strokeBorder(palette.secondaryControlBorder, lineWidth: palette.isDark ? hairline : 1.0)
                )
                .shadow(color: palette.isDark ? .clear : Color.black.opacity(0.04), radius: 2, y: 1)
            }
            .menuStyle(.button)
            .buttonStyle(.plain)
            .menuIndicator(.hidden)
            .fixedSize()
        }
    }

    // MARK: - Collapsible Advanced Options

    private var advancedOptionsDisclosure: some View {
        VStack(alignment: .leading, spacing: 8) {
            Button {
                withAnimation(.easeOut(duration: 0.16)) {
                    model.showAdvancedOptions.toggle()
                }
            } label: {
                HStack(spacing: 6) {
                    Image(systemName: model.showAdvancedOptions ? "chevron.down" : "chevron.right")
                        .font(.system(size: 9.5, weight: .semibold))
                        .foregroundStyle(palette.textTertiary)
                    Text(model.t(.advancedOptions))
                        .font(.system(size: 11.5, weight: .medium))
                        .foregroundStyle(palette.textSecondary)
                    Spacer()
                    if model.options.destination == .folder {
                        Text(model.options.folderPath.isEmpty ? "~/Downloads" : (model.options.folderPath as NSString).lastPathComponent)
                            .font(.system(size: 10.5, design: .monospaced))
                            .foregroundStyle(palette.textTertiary)
                            .lineLimit(1)
                    }
                }
            }
            .buttonStyle(.plain)

            if model.showAdvancedOptions {
                LinearSurfaceCard(elevated: false, padding: 10) {
                    VStack(alignment: .leading, spacing: 8) {
                        HStack(spacing: 8) {
                            Text(model.t(.codecLabel))
                                .font(.system(size: 11))
                                .foregroundStyle(palette.textSecondary)
                            Spacer()
                            Picker("", selection: $model.options.codec) {
                                ForEach(VideoCodec.allCases) { codec in
                                    Text(L10n.codecLabel(codec, lang: model.lang)).tag(codec)
                                }
                            }
                            .labelsHidden()
                            .controlSize(.small)
                            .frame(width: 150)
                        }

                        HStack(spacing: 8) {
                            Text(model.t(.subfolderLabel))
                                .font(.system(size: 11))
                                .foregroundStyle(palette.textSecondary)
                            Spacer()
                            Picker("", selection: $model.options.subfolder) {
                                ForEach(SubfolderMode.allCases) { mode in
                                    Text(L10n.subfolderLabel(mode, lang: model.lang)).tag(mode)
                                }
                            }
                            .labelsHidden()
                            .controlSize(.small)
                            .frame(width: 150)
                        }

                        LazyVGrid(columns: [GridItem(.flexible()), GridItem(.flexible())], alignment: .leading, spacing: 6) {
                            compactToggle(model.t(.allowHDR), isOn: $model.options.allowHDR)
                            compactToggle(model.t(.saveCover), isOn: $model.options.saveCover)
                            compactToggle(model.t(.saveSubs), isOn: $model.options.saveSubs)
                            compactToggle(model.t(.xGifUnder1MB), isOn: $model.options.gif)
                            compactToggle(model.t(.danmakuASS), isOn: $model.options.danmaku)
                            compactToggle(model.t(.gdriveBackup), isOn: $model.options.gdriveBackup)
                        }
                    }
                }
            }
        }
    }

    private func compactToggle(_ title: String, isOn: Binding<Bool>) -> some View {
        Toggle(isOn: isOn) {
            Text(title)
                .font(.system(size: 11))
                .foregroundStyle(palette.textSecondary)
                .lineLimit(1)
        }
        .toggleStyle(.checkbox)
        .tint(palette.accent)
        .controlSize(.small)
    }

    // MARK: - Primary Indigo CTA

    private var primaryActionRow: some View {
        Button {
            model.startQuickSave()
        } label: {
            HStack(spacing: 6) {
                Image(systemName: "arrow.down.circle.fill")
                    .font(.system(size: 13))
                Text(model.primarySaveButtonTitle)
                    .font(.system(size: 12.5, weight: .semibold))
                Spacer()
                Text("⌘↵")
                    .font(.system(size: 10.5, weight: .medium))
                    .monospacedDigit()
                    .foregroundStyle(Color.white.opacity(0.82))
            }
            .frame(maxWidth: .infinity)
        }
        .buttonStyle(LinearPrimaryButtonStyle())
        .keyboardShortcut(.return, modifiers: .command)
        .disabled(!model.canStartQuickSave)
    }

    // MARK: - Compact Live Queue Footer (Consistent Canvas + Elevated Surface Card in Light & Dark)

    private var liveQueueFooter: some View {
        VStack(alignment: .leading, spacing: 7) {
            HStack {
                Text(model.t(.liveQueue))
                    .font(.system(size: 11, weight: .semibold))
                    .foregroundStyle(palette.textSecondary)
                Spacer()
                if let banner = model.statusBanner, !banner.isEmpty {
                    Text(banner)
                        .font(.system(size: 10.5))
                        .foregroundStyle(palette.accentText)
                        .lineLimit(1)
                }
                Button {
                    onDismissPopover?()
                    dismiss()
                    model.openWorkspace(section: .settings)
                } label: {
                    Image(systemName: "gearshape")
                        .font(.system(size: 11.5))
                        .foregroundStyle(palette.textSecondary)
                }
                .buttonStyle(.plain)
            }

            if let active = model.state.tasks.first {
                VStack(alignment: .leading, spacing: 6) {
                    HStack(spacing: 6) {
                        Circle()
                            .fill(taskDotColor(active.status))
                            .frame(width: 6, height: 6)
                        Text(active.title)
                            .font(.system(size: 11.5, weight: .medium))
                            .foregroundStyle(palette.textPrimary)
                            .lineLimit(1)
                        Spacer()
                        if active.status == .running {
                            Text("\(Int((active.progress * 100).rounded()))%")
                                .font(.system(size: 11, weight: .semibold))
                                .monospacedDigit()
                                .foregroundStyle(palette.accentText)
                        }
                    }

                    if active.status == .running {
                        LinearProgressBar(progress: active.progress)
                            .padding(.leading, 12)
                        HStack(spacing: 8) {
                            Text(active.speedText.isEmpty ? "--" : active.speedText)
                                .monospacedDigit()
                            if !active.etaText.isEmpty {
                                Text("ETA \(active.etaText)")
                                    .monospacedDigit()
                            }
                            Spacer()
                            Button(model.t(.cancelAction)) {
                                model.cancelTask(active)
                            }
                            .buttonStyle(.plain)
                            .foregroundStyle(isCancelHovered ? palette.redText : palette.textSecondary)
                            .onHover { isCancelHovered = $0 }
                        }
                        .font(.system(size: 10.5))
                        .foregroundStyle(palette.textSecondary)
                        .padding(.leading, 12)
                    } else {
                        HStack(spacing: 8) {
                            let siteText = LinkDetector.localizedSiteName(active.site, lang: model.lang)
                            let statusLabel = L10n.taskStatusLabel(active.status, lang: model.lang)
                            let failDetail = active.status == .failed
                                ? ErrorDiagnoser.shortFailureReason(for: active.diagnosisCode, lang: model.lang)
                                : nil
                            Text(failDetail != nil ? "\(siteText) · \(statusLabel) · \(failDetail!)" : "\(siteText) · \(statusLabel)")
                                .font(.system(size: 10.5))
                                .foregroundStyle(active.status == .failed ? palette.redText : palette.textSecondary)
                                .lineLimit(1)
                            Spacer()
                            if active.status == .completed, active.outputPath != nil {
                                Button(model.t(.revealInFinder)) {
                                    model.revealInFinder(path: active.outputPath)
                                }
                                .buttonStyle(LinearGhostButtonStyle(compact: true))
                            } else if active.status == .failed {
                                Button(model.t(.retryAction)) {
                                    model.retryTask(active)
                                }
                                .buttonStyle(LinearGhostButtonStyle(compact: true))
                            }
                        }
                        .padding(.leading, 12)
                    }
                }
                .padding(10)
                .background(palette.surface)
                .clipShape(RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous))
                .overlay(
                    RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous)
                        .strokeBorder(palette.secondaryControlBorder, lineWidth: palette.isDark ? hairline : 1.0)
                )
                .shadow(color: palette.isDark ? .clear : Color.black.opacity(0.05), radius: 3, y: 1)
            } else {
                Text(model.t(.noActiveTasks))
                    .font(.system(size: 11))
                    .foregroundStyle(palette.textTertiary)
                    .padding(.vertical, 4)
            }
        }
        .padding(.horizontal, 14)
        .padding(.vertical, 10)
        .background(palette.canvas)
    }

    private var dropHighlightOverlay: some View {
        ZStack {
            palette.canvas.opacity(0.92)
            VStack(spacing: 8) {
                Image(systemName: "arrow.down.doc.fill")
                    .font(.system(size: 26))
                    .foregroundStyle(palette.accent)
                Text(model.t(.dropHintTitle))
                    .font(.system(size: 13.5, weight: .semibold))
                    .foregroundStyle(palette.textPrimary)
                Text(model.t(.dropHintSubtitle))
                    .font(.system(size: 11.5))
                    .foregroundStyle(palette.textSecondary)
            }
            .padding(24)
            .background(palette.surface)
            .clipShape(RoundedRectangle(cornerRadius: LGRadius.lg, style: .continuous))
            .overlay(
                RoundedRectangle(cornerRadius: LGRadius.lg, style: .continuous)
                    .strokeBorder(palette.accentRing, lineWidth: 1.5)
            )
        }
    }

    private func taskDotColor(_ status: TaskStatus) -> Color {
        switch status {
        case .running, .queued: return palette.accent
        case .completed: return palette.green
        case .failed: return palette.red
        case .cancelled: return palette.textTertiary
        }
    }
}
