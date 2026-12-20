import LinkGetMenuBarCore
import SwiftUI
import UniformTypeIdentifiers

/// Form 1 — Linear-Grade Menu Bar Popover (`400 × 540`)
struct PopoverView: View {
    @Environment(\.colorScheme) private var systemScheme
    @ObservedObject var model: AppModel
    var forcedPalette: LinkGetPalette? = nil

    private var palette: LinkGetPalette {
        forcedPalette ?? LinkGetPalette.resolve(model.state.settings.theme, systemScheme: systemScheme)
    }

    var body: some View {
        ZStack {
            VStack(spacing: 0) {
                headerBar
                LinearHairlineDivider()

                ScrollView(.vertical, showsIndicators: false) {
                    VStack(alignment: .leading, spacing: 11) {
                        commandInputBox
                        smartDetectionRow
                        modeStrip
                        destinationAndQualityRow
                        advancedOptionsDisclosure
                        primaryActionRow

                        // Subtle drop affordance bar (keeps 400x540 balanced & discoverable)
                        HStack(spacing: 8) {
                            Image(systemName: "arrow.down.doc")
                                .font(.system(size: 11))
                                .foregroundStyle(palette.textSubtle)
                            Text(model.t(.dropHintSubtitle))
                                .font(.system(size: 11))
                                .foregroundStyle(palette.textSubtle)
                                .lineLimit(1)
                            Spacer()
                            LinearKeyCap(label: model.state.settings.hotkey.displayLabel)
                        }
                        .padding(.horizontal, 10)
                        .padding(.vertical, 8)
                        .background(palette.surface.opacity(0.65))
                        .clipShape(RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous))
                        .overlay(
                            RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous)
                                .stroke(palette.border, style: StrokeStyle(lineWidth: 1, dash: [4, 3]))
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
                    .padding(14)
                }

                LinearHairlineDivider()
                liveQueueFooter
            }
            .frame(width: 400, height: 540)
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
                    tint: palette.accent,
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
                .foregroundStyle(palette.textMuted)
                .padding(.horizontal, 7)
                .padding(.vertical, 4)
                .background(palette.elevated)
                .clipShape(RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous))
                .overlay(
                    RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous)
                        .stroke(palette.border, lineWidth: 1)
                )
            }
            .buttonStyle(.plain)
            .help(model.t(.commandPalette))

            Button {
                model.openWorkspace()
            } label: {
                HStack(spacing: 5) {
                    Image(systemName: "macwindow")
                        .font(.system(size: 10.5, weight: .medium))
                    Text(model.t(.openWorkspace))
                        .font(.system(size: 11, weight: .medium))
                    Text("⌘⇧W")
                        .font(.system(size: 9.5, weight: .medium))
                        .foregroundStyle(palette.textSubtle)
                        .monospacedDigit()
                }
                .foregroundStyle(palette.textSecondary)
                .padding(.horizontal, 8)
                .padding(.vertical, 4)
                .background(palette.elevated)
                .clipShape(RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous))
                .overlay(
                    RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous)
                        .stroke(palette.border, lineWidth: 1)
                )
            }
            .buttonStyle(.plain)
            .keyboardShortcut("w", modifiers: [.command, .shift])
        }
        .padding(.horizontal, 14)
        .padding(.vertical, 10)
        .background(palette.surface)
    }

    // MARK: - Command-Bar Input + Clipboard Badge + QR Scan

    private var commandInputBox: some View {
        VStack(alignment: .leading, spacing: 8) {
            if let pending = model.state.pendingClipboardLink, pending.url != model.urlInput {
                Button {
                    model.applyPendingClipboardLink()
                } label: {
                    HStack(spacing: 6) {
                        Circle()
                            .fill(palette.accent)
                            .frame(width: 6, height: 6)
                        Text(model.t(.clipboardNewLinkBadge))
                            .font(.system(size: 11, weight: .medium))
                            .foregroundStyle(palette.textPrimary)
                        Text("· \(pending.site)")
                            .font(.system(size: 11))
                            .foregroundStyle(palette.accent)
                        Spacer()
                        Image(systemName: "arrow.down.left")
                            .font(.system(size: 10, weight: .semibold))
                            .foregroundStyle(palette.accent)
                    }
                    .padding(.horizontal, 10)
                    .padding(.vertical, 6)
                    .background(palette.accentSoft)
                    .clipShape(RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous))
                    .overlay(
                        RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous)
                            .stroke(palette.accent.opacity(0.35), lineWidth: 1)
                    )
                }
                .buttonStyle(.plain)
            }

            HStack(spacing: 8) {
                Image(systemName: model.detectedInputLink?.symbolName ?? "link")
                    .font(.system(size: 12.5, weight: .medium))
                    .foregroundStyle(model.detectedInputLink != nil ? palette.accent : palette.textSubtle)

                TextField(model.t(.inputPlaceholder), text: $model.urlInput)
                    .textFieldStyle(.plain)
                    .font(.system(size: 12.5))
                    .foregroundStyle(palette.textPrimary)
                    .onSubmit {
                        model.startQuickSave()
                    }

                if !model.urlInput.isEmpty {
                    Button {
                        model.urlInput = ""
                    } label: {
                        Image(systemName: "xmark.circle.fill")
                            .font(.system(size: 12))
                            .foregroundStyle(palette.textSubtle)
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
            .padding(.horizontal, 10)
            .padding(.vertical, 8)
            .background(palette.surface)
            .clipShape(RoundedRectangle(cornerRadius: LGRadius.md, style: .continuous))
            .overlay(
                RoundedRectangle(cornerRadius: LGRadius.md, style: .continuous)
                    .stroke(model.isDropTargeted ? palette.accentRing : palette.borderHover, lineWidth: 1)
            )
        }
    }

    // MARK: - Smart Detection Pill

    @ViewBuilder
    private var smartDetectionRow: some View {
        if let detected = model.detectedInputLink {
            HStack(spacing: 6) {
                LinearPillBadge(
                    text: detected.site,
                    symbol: detected.symbolName,
                    tint: palette.accent,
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
                        tint: palette.green,
                        background: palette.greenSoft
                    )
                }

                Spacer()

                Button {
                    Task { await model.runInspect() }
                } label: {
                    Text(model.t(.inspectFormats))
                        .font(.system(size: 10.5, weight: .medium))
                        .foregroundStyle(palette.textMuted)
                }
                .buttonStyle(.plain)
            }
        }
    }

    // MARK: - 7-Mode Segmented Strip

    private var modeStrip: some View {
        HStack(spacing: 3) {
            ForEach(QuickSaveMode.allCases) { mode in
                let selected = model.options.mode == mode
                Button {
                    withAnimation(.easeOut(duration: 0.14)) {
                        model.options.mode = mode
                    }
                } label: {
                    Text(L10n.modeLabel(mode, lang: model.lang))
                        .font(.system(size: 11, weight: selected ? .semibold : .medium))
                        .foregroundStyle(selected ? palette.textPrimary : palette.textMuted)
                        .frame(maxWidth: .infinity)
                        .padding(.vertical, 5)
                        .background(selected ? palette.hover : Color.clear)
                        .clipShape(RoundedRectangle(cornerRadius: LGRadius.xs, style: .continuous))
                        .overlay(
                            RoundedRectangle(cornerRadius: LGRadius.xs, style: .continuous)
                                .stroke(selected ? palette.borderHover : Color.clear, lineWidth: 1)
                        )
                }
                .buttonStyle(.plain)
            }
        }
        .padding(3)
        .background(palette.surface)
        .clipShape(RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous))
        .overlay(
            RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous)
                .stroke(palette.border, lineWidth: 1)
        )
    }

    // MARK: - Destination Pill & Quality Preset

    private var destinationAndQualityRow: some View {
        HStack(spacing: 8) {
            // Destination pill toggle
            HStack(spacing: 2) {
                ForEach(SaveDestination.allCases) { dest in
                    let active = model.options.destination == dest
                    Button {
                        withAnimation(.easeOut(duration: 0.14)) {
                            model.options.destination = dest
                        }
                    } label: {
                        HStack(spacing: 4) {
                            Image(systemName: dest == .photos ? "photo" : "folder")
                                .font(.system(size: 10))
                            Text(L10n.destinationLabel(dest, lang: model.lang))
                                .font(.system(size: 11, weight: active ? .semibold : .medium))
                                .lineLimit(1)
                        }
                        .foregroundStyle(active ? palette.textPrimary : palette.textMuted)
                        .padding(.horizontal, 8)
                        .padding(.vertical, 5)
                        .background(active ? palette.hover : Color.clear)
                        .clipShape(Capsule())
                    }
                    .buttonStyle(.plain)
                }
            }
            .padding(2)
            .background(palette.surface)
            .clipShape(Capsule())
            .overlay(Capsule().stroke(palette.border, lineWidth: 1))

            Spacer()

            // Quality menu
            Menu {
                ForEach(VideoQuality.allCases) { q in
                    Button(L10n.qualityLabel(q, lang: model.lang)) {
                        model.options.quality = q
                    }
                }
            } label: {
                HStack(spacing: 5) {
                    Image(systemName: "sparkles.tv")
                        .font(.system(size: 10.5))
                        .foregroundStyle(palette.textMuted)
                    Text(L10n.qualityLabel(model.options.quality, lang: model.lang))
                        .font(.system(size: 11, weight: .medium))
                        .foregroundStyle(palette.textSecondary)
                    Image(systemName: "chevron.up.chevron.down")
                        .font(.system(size: 8.5))
                        .foregroundStyle(palette.textSubtle)
                }
                .padding(.horizontal, 9)
                .padding(.vertical, 5)
                .background(palette.surface)
                .clipShape(RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous))
                .overlay(
                    RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous)
                        .stroke(palette.border, lineWidth: 1)
                )
            }
            .menuStyle(.borderlessButton)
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
                        .foregroundStyle(palette.textSubtle)
                    Text(model.t(.advancedOptions))
                        .font(.system(size: 11.5, weight: .medium))
                        .foregroundStyle(palette.textMuted)
                    Spacer()
                    if model.options.destination == .folder {
                        Text(model.options.folderPath.isEmpty ? "~/Downloads" : (model.options.folderPath as NSString).lastPathComponent)
                            .font(.system(size: 10.5, design: .monospaced))
                            .foregroundStyle(palette.textSubtle)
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
                                .foregroundStyle(palette.textMuted)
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
                                .foregroundStyle(palette.textMuted)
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
        .controlSize(.small)
    }

    // MARK: - Primary Indigo CTA

    private var primaryActionRow: some View {
        HStack(spacing: 8) {
            Button {
                model.startQuickSave()
            } label: {
                HStack(spacing: 6) {
                    Image(systemName: "arrow.down.circle.fill")
                        .font(.system(size: 13))
                    Text(model.t(.startSave))
                        .font(.system(size: 12.5, weight: .semibold))
                    Spacer()
                    Text("⌘↵")
                        .font(.system(size: 10.5, weight: .medium))
                        .monospacedDigit()
                        .foregroundStyle(Color.white.opacity(0.75))
                }
                .frame(maxWidth: .infinity)
            }
            .buttonStyle(LinearPrimaryButtonStyle())
            .keyboardShortcut(.return, modifiers: .command)
            .disabled(model.urlInput.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
        }
    }

    // MARK: - Compact Live Queue Footer

    private var liveQueueFooter: some View {
        VStack(alignment: .leading, spacing: 7) {
            HStack {
                Text(model.t(.liveQueue))
                    .font(.system(size: 10.5, weight: .semibold))
                    .foregroundStyle(palette.textSubtle)
                Spacer()
                if let banner = model.statusBanner, !banner.isEmpty {
                    Text(banner)
                        .font(.system(size: 10.5))
                        .foregroundStyle(palette.accent)
                        .lineLimit(1)
                }
                Button {
                    model.openWorkspace(section: .settings)
                } label: {
                    Image(systemName: "gearshape")
                        .font(.system(size: 11))
                        .foregroundStyle(palette.textMuted)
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
                                .foregroundStyle(palette.accent)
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
                            .foregroundStyle(palette.red)
                        }
                        .font(.system(size: 10.5))
                        .foregroundStyle(palette.textMuted)
                    } else {
                        HStack(spacing: 8) {
                            Text("\(active.site) · \(L10n.taskStatusLabel(active.status, lang: model.lang))")
                                .font(.system(size: 10.5))
                                .foregroundStyle(palette.textMuted)
                            Spacer()
                            if active.status == .completed, active.outputPath != nil {
                                Button(model.t(.revealInFinder)) {
                                    model.revealInFinder(path: active.outputPath)
                                }
                                .buttonStyle(.plain)
                                .font(.system(size: 10.5, weight: .medium))
                                .foregroundStyle(palette.accent)
                            } else if active.status == .failed {
                                Button(model.t(.retryAction)) {
                                    model.retryTask(active)
                                }
                                .buttonStyle(.plain)
                                .font(.system(size: 10.5, weight: .medium))
                                .foregroundStyle(palette.amber)
                            }
                        }
                    }
                }
                .padding(9)
                .background(palette.elevated)
                .clipShape(RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous))
                .overlay(
                    RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous)
                        .stroke(palette.border, lineWidth: 1)
                )
            } else {
                Text(model.t(.noActiveTasks))
                    .font(.system(size: 11))
                    .foregroundStyle(palette.textSubtle)
                    .padding(.vertical, 4)
            }
        }
        .padding(.horizontal, 14)
        .padding(.vertical, 10)
        .background(palette.surface)
    }

    private var dropHighlightOverlay: some View {
        ZStack {
            palette.canvas.opacity(0.90)
            VStack(spacing: 8) {
                Image(systemName: "arrow.down.doc.fill")
                    .font(.system(size: 26))
                    .foregroundStyle(palette.accent)
                Text(model.t(.dropHintTitle))
                    .font(.system(size: 13.5, weight: .semibold))
                    .foregroundStyle(palette.textPrimary)
                Text(model.t(.dropHintSubtitle))
                    .font(.system(size: 11.5))
                    .foregroundStyle(palette.textMuted)
            }
            .padding(24)
            .background(palette.surface)
            .clipShape(RoundedRectangle(cornerRadius: LGRadius.lg, style: .continuous))
            .overlay(
                RoundedRectangle(cornerRadius: LGRadius.lg, style: .continuous)
                    .stroke(palette.accentRing, lineWidth: 1.5)
            )
        }
    }

    private func taskDotColor(_ status: TaskStatus) -> Color {
        switch status {
        case .running, .queued: return palette.accent
        case .completed: return palette.green
        case .failed: return palette.red
        case .cancelled: return palette.textSubtle
        }
    }
}
