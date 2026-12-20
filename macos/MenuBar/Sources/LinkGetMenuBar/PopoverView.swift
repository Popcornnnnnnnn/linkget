import LinkGetMenuBarCore
import SwiftUI
import UniformTypeIdentifiers

/// Form 1 — Linear-Grade Menu Bar Popover (400pt wide, content-adaptive height with zero dead void)
struct PopoverView: View {
    @Environment(\.colorScheme) private var systemScheme
    @Environment(\.displayScale) private var displayScale
    @ObservedObject var model: AppModel
    var forcedPalette: LinkGetPalette? = nil
    @FocusState private var isURLFocused: Bool
    @State private var isCancelHovered: Bool = false

    private var palette: LinkGetPalette {
        forcedPalette ?? LinkGetPalette.resolve(model.state.settings.theme, systemScheme: systemScheme)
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

                VStack(alignment: .leading, spacing: 11) {
                    commandInputBox
                    smartDetectionRow
                    modeStrip
                    destinationAndQualityRow
                    advancedOptionsDisclosure
                    primaryActionRow

                    // Subtle drop affordance bar (12pt breathing room above Live Queue)
                    HStack(spacing: 8) {
                        Image(systemName: "arrow.down.doc")
                            .font(.system(size: 11))
                            .foregroundStyle(palette.textTertiary)
                        Text(model.t(.dropHintSubtitle))
                            .font(.system(size: 11))
                            .foregroundStyle(palette.textTertiary)
                            .lineLimit(1)
                        Spacer()
                        LinearKeyCap(label: model.state.settings.hotkey.displayLabel)
                    }
                    .padding(.horizontal, 10)
                    .padding(.vertical, 7)
                    .background(palette.surface.opacity(palette.isDark ? 0.72 : 0.85))
                    .clipShape(RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous))
                    .overlay(
                        RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous)
                            .strokeBorder(palette.border, style: StrokeStyle(lineWidth: hairline, dash: [4, 3]))
                    )

                    if let diag = model.activeDiagnosis {
                        ErrorDiagnosisCardView(
                            card: diag,
                            lang: model.lang,
                            compact: true,
                            onFix: { model.executeDiagnosisFix(diag) },
                            onCopyCommand: { model.copyToClipboard(diag.suggestedCommand) },
                            onDismiss: { model.activeDiagnosis = nil }
                        )
                    }
                }
                .padding(.horizontal, 14)
                .padding(.top, 12)
                .padding(.bottom, 13)

                LinearHairlineDivider()
                liveQueueFooter
            }
            .frame(width: 400)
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
        .environment(\.lgPalette, palette)
        .preferredColorScheme(palette.isDark ? .dark : .light)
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
                model.openWorkspace()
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
                .padding(.horizontal, 7)
                .padding(.vertical, 4)
                .background(palette.elevated)
                .clipShape(RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous))
                .overlay(
                    RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous)
                        .strokeBorder(palette.border, lineWidth: hairline)
                )
            }
            .buttonStyle(.plain)
            .keyboardShortcut("k", modifiers: .command)
            .help(model.t(.commandPalette))

            Button {
                model.openWorkspace()
            } label: {
                HStack(spacing: 5) {
                    Image(systemName: "macwindow")
                        .font(.system(size: 10.5, weight: .medium))
                    Text(model.t(.openWorkspace))
                        .font(.system(size: 11, weight: .medium))
                        .lineLimit(1)
                    Text("⌘⇧W")
                        .font(.system(size: 9.5, weight: .medium))
                        .foregroundStyle(palette.textTertiary)
                        .monospacedDigit()
                }
                .foregroundStyle(palette.textPrimary)
                .padding(.horizontal, 8)
                .padding(.vertical, 4)
                .background(palette.elevated)
                .clipShape(RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous))
                .overlay(
                    RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous)
                        .strokeBorder(palette.border, lineWidth: hairline)
                )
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
                        Text(model.t(.useClipboardAction))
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
                    .foregroundStyle(model.detectedInputLink != nil ? palette.accentText : palette.textTertiary)
                    .frame(width: 16)

                Group {
                    if isURLFocused || model.urlInput.isEmpty {
                        TextField(
                            "",
                            text: $model.urlInput,
                            prompt: Text(model.t(.inputPlaceholder)).foregroundColor(palette.textTertiary)
                        )
                        .textFieldStyle(.plain)
                        .font(.system(size: 12.5))
                        .foregroundStyle(palette.textPrimary)
                        .focused($isURLFocused)
                        .onSubmit { model.startQuickSave() }
                        .padding(.trailing, 4)
                        .mask(
                            LinearGradient(
                                stops: [
                                    .init(color: .black, location: 0.0),
                                    .init(color: .black, location: 0.90),
                                    .init(color: .clear, location: 1.0),
                                ],
                                startPoint: .leading,
                                endPoint: .trailing
                            )
                        )
                    } else {
                        Text(model.urlInput)
                            .font(.system(size: 12.5))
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
                        (isURLFocused || model.isDropTargeted) ? palette.accentRing : palette.borderHover,
                        lineWidth: (isURLFocused || model.isDropTargeted) ? 1.5 : hairline
                    )
            )
        }
    }

    // MARK: - Smart Detection Pill + Bordered Inspect Action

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

                LinearPillBadge(
                    text: detected.localizedKindLabel(lang: model.lang),
                    tint: palette.textSecondary,
                    background: palette.elevated
                )

                if let code = detected.passcode, !code.isEmpty {
                    LinearPillBadge(
                        text: "\(model.t(.passcodeBadge)): \(code)",
                        symbol: "key",
                        tint: palette.textSecondary,
                        background: palette.elevated,
                        borderColor: palette.border
                    )
                }

                Spacer(minLength: 4)

                Button {
                    Task { await model.runInspect() }
                } label: {
                    HStack(spacing: 4) {
                        Image(systemName: "slider.horizontal.3")
                            .font(.system(size: 10))
                        Text(model.t(.inspectFormats))
                            .font(.system(size: 11, weight: .medium))
                    }
                }
                .buttonStyle(LinearGhostButtonStyle(compact: true))
            }
        }
    }

    // MARK: - Slim 5-Mode Strip + Compact More Menu (Zero Crowding in EN/ZH)

    private var modeStrip: some View {
        HStack(spacing: 6) {
            HStack(spacing: 2) {
                ForEach(Self.primaryModes) { mode in
                    let selected = model.options.mode == mode
                    Button {
                        withAnimation(.easeOut(duration: 0.14)) {
                            model.options.mode = mode
                        }
                    } label: {
                        Text(L10n.modeLabel(mode, lang: model.lang))
                            .font(.system(size: 11, weight: selected ? .semibold : .medium))
                            .foregroundStyle(selected ? palette.textPrimary : palette.textSecondary)
                            .lineLimit(1)
                            .frame(maxWidth: .infinity)
                            .padding(.vertical, 5)
                            .background(
                                RoundedRectangle(cornerRadius: LGRadius.segThumb, style: .continuous)
                                    .fill(selected ? palette.segmentedThumb : Color.clear)
                            )
                            .overlay(
                                RoundedRectangle(cornerRadius: LGRadius.segThumb, style: .continuous)
                                    .strokeBorder(
                                        selected
                                            ? (palette.isDark ? Color.white.opacity(0.11) : Color.black.opacity(0.08))
                                            : Color.clear,
                                        lineWidth: hairline
                                    )
                            )
                            .shadow(
                                color: (selected && !palette.isDark) ? Color.black.opacity(0.06) : Color.clear,
                                radius: 1.5,
                                y: 0.5
                            )
                    }
                    .buttonStyle(.plain)
                }
            }
            .padding(2)
            .background(
                RoundedRectangle(cornerRadius: LGRadius.segOuter, style: .continuous)
                    .fill(palette.elevated)
            )
            .overlay(
                RoundedRectangle(cornerRadius: LGRadius.segOuter, style: .continuous)
                    .strokeBorder(palette.border, lineWidth: hairline)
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
                Text(isSecondaryModeActive ? L10n.modeLabel(model.options.mode, lang: model.lang) : model.t(.moreModes))
                    .font(.system(size: 11, weight: isSecondaryModeActive ? .semibold : .medium))
                    .foregroundStyle(isSecondaryModeActive ? palette.accentText : palette.textSecondary)
            }
            .menuStyle(.borderlessButton)
            .menuIndicator(.visible)
            .fixedSize()
            .padding(.horizontal, 8)
            .padding(.vertical, 5)
            .background(
                RoundedRectangle(cornerRadius: LGRadius.segOuter, style: .continuous)
                    .fill(isSecondaryModeActive ? palette.accentSoft : palette.elevated)
            )
            .overlay(
                RoundedRectangle(cornerRadius: LGRadius.segOuter, style: .continuous)
                    .strokeBorder(isSecondaryModeActive ? palette.accent.opacity(0.4) : palette.border, lineWidth: hairline)
            )
        }
    }

    // MARK: - Destination Segmented Control & Quality Menu (with crisp chevron)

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
                    Button(L10n.qualityLabel(q, lang: model.lang)) {
                        model.options.quality = q
                    }
                }
            } label: {
                Label {
                    Text(L10n.qualityLabel(model.options.quality, lang: model.lang))
                        .font(.system(size: 11, weight: .medium))
                        .foregroundStyle(palette.textPrimary)
                } icon: {
                    Image(systemName: "sparkles.tv")
                        .font(.system(size: 10.5))
                        .foregroundStyle(palette.textSecondary)
                }
            }
            .menuStyle(.borderlessButton)
            .menuIndicator(.visible)
            .fixedSize()
            .padding(.horizontal, 9)
            .padding(.vertical, 5)
            .background(palette.surface)
            .clipShape(RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous))
            .overlay(
                RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous)
                    .strokeBorder(palette.border, lineWidth: hairline)
            )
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
                    .foregroundStyle(Color.white.opacity(0.8))
            }
            .frame(maxWidth: .infinity)
        }
        .buttonStyle(LinearPrimaryButtonStyle())
        .keyboardShortcut(.return, modifiers: .command)
        .disabled(!model.canStartQuickSave)
    }

    // MARK: - Compact Live Queue Footer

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
                    model.openWorkspace(section: .settings)
                } label: {
                    Image(systemName: "gearshape")
                        .font(.system(size: 11.5))
                        .foregroundStyle(palette.textSecondary)
                }
                .buttonStyle(.plain)
            }

            if let active = model.state.tasks.first {
                VStack(alignment: .leading, spacing: 5) {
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
                    } else {
                        HStack(spacing: 8) {
                            Text("\(LinkDetector.localizedSiteName(active.site, lang: model.lang)) · \(L10n.taskStatusLabel(active.status, lang: model.lang))")
                                .font(.system(size: 10.5))
                                .foregroundStyle(palette.textSecondary)
                            Spacer()
                            if active.status == .completed, active.outputPath != nil {
                                Button(model.t(.revealInFinder)) {
                                    model.revealInFinder(path: active.outputPath)
                                }
                                .buttonStyle(.plain)
                                .font(.system(size: 10.5, weight: .medium))
                                .foregroundStyle(palette.accentText)
                            } else if active.status == .failed {
                                Button(model.t(.retryAction)) {
                                    model.retryTask(active)
                                }
                                .buttonStyle(.plain)
                                .font(.system(size: 10.5, weight: .medium))
                                .foregroundStyle(palette.amberText)
                            }
                        }
                    }
                }
                .padding(9)
                .background(palette.elevated)
                .clipShape(RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous))
                .overlay(
                    RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous)
                        .strokeBorder(palette.border, lineWidth: hairline)
                )
            } else {
                Text(model.t(.noActiveTasks))
                    .font(.system(size: 11))
                    .foregroundStyle(palette.textTertiary)
                    .padding(.vertical, 4)
            }
        }
        .padding(.horizontal, 14)
        .padding(.vertical, 10)
        .background(palette.surface)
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
