import LinkGetMenuBarCore
import SwiftUI
import UniformTypeIdentifiers

// MARK: - U08: 24-Code Human Error Diagnosis Card

struct ErrorDiagnosisCardView: View {
    @Environment(\.lgPalette) private var palette
    let card: DiagnosisCard
    let lang: ResolvedLanguage
    var compact: Bool = false
    let onFix: () -> Void
    let onCopyCommand: () -> Void
    var onDismiss: (() -> Void)? = nil

    var body: some View {
        VStack(alignment: .leading, spacing: compact ? 8 : 10) {
            HStack(alignment: .center, spacing: 8) {
                LinearPillBadge(
                    text: L10n.text(.diagnosisBadge, lang: lang),
                    symbol: "exclamationmark.triangle.fill",
                    tint: palette.amber,
                    background: palette.amberSoft
                )
                Text(card.code)
                    .font(.system(size: 10, weight: .medium, design: .monospaced))
                    .foregroundStyle(palette.textSubtle)
                    .lineLimit(1)
                Spacer()
                if card.retryable {
                    LinearPillBadge(
                        text: L10n.text(.diagnosisRetryable, lang: lang),
                        tint: palette.textMuted,
                        background: palette.hover
                    )
                }
                if let onDismiss {
                    Button(action: onDismiss) {
                        Image(systemName: "xmark")
                            .font(.system(size: 10, weight: .semibold))
                            .foregroundStyle(palette.textSubtle)
                    }
                    .buttonStyle(.plain)
                }
            }

            VStack(alignment: .leading, spacing: 4) {
                Text(card.title)
                    .font(.system(size: compact ? 12.5 : 13.5, weight: .semibold))
                    .foregroundStyle(palette.textPrimary)
                    .fixedSize(horizontal: false, vertical: true)

                Text(card.plainReason)
                    .font(.system(size: compact ? 11 : 12))
                    .foregroundStyle(palette.textSecondary)
                    .fixedSize(horizontal: false, vertical: true)
            }

            if !compact && !card.steps.isEmpty {
                VStack(alignment: .leading, spacing: 4) {
                    Text(L10n.text(.diagnosisStepsTitle, lang: lang))
                        .font(.system(size: 10.5, weight: .semibold))
                        .foregroundStyle(palette.textMuted)
                    ForEach(Array(card.steps.enumerated()), id: \.offset) { idx, step in
                        HStack(alignment: .top, spacing: 6) {
                            Text("\(idx + 1).")
                                .font(.system(size: 11, weight: .medium))
                                .monospacedDigit()
                                .foregroundStyle(palette.accent)
                            Text(step)
                                .font(.system(size: 11.5))
                                .foregroundStyle(palette.textSecondary)
                                .fixedSize(horizontal: false, vertical: true)
                        }
                    }
                }
                .padding(.top, 2)
            }

            HStack(spacing: 8) {
                Button(action: onFix) {
                    HStack(spacing: 5) {
                        Image(systemName: "wand.and.stars")
                            .font(.system(size: 11))
                        Text(L10n.text(.diagnosisOneClickFix, lang: lang))
                    }
                }
                .buttonStyle(LinearPrimaryButtonStyle(compact: true))

                Button(action: onCopyCommand) {
                    HStack(spacing: 4) {
                        Image(systemName: "terminal")
                            .font(.system(size: 10.5))
                        Text(compact ? L10n.text(.diagnosisCopyCommand, lang: lang) : card.suggestedCommand)
                            .font(.system(size: 10.5, design: compact ? .default : .monospaced))
                            .lineLimit(1)
                    }
                }
                .buttonStyle(LinearGhostButtonStyle(compact: true))
                Spacer()
            }
        }
        .padding(compact ? 10 : 14)
        .background(palette.elevated)
        .clipShape(RoundedRectangle(cornerRadius: LGRadius.md, style: .continuous))
        .overlay(
            RoundedRectangle(cornerRadius: LGRadius.md, style: .continuous)
                .stroke(palette.amber.opacity(0.40), lineWidth: 1)
        )
    }
}

// MARK: - U04: Global ⌘K Command Palette Overlay

struct CommandPaletteOverlay: View {
    @Environment(\.lgPalette) private var palette
    @ObservedObject var model: AppModel
    @State private var selectedIndex: Int = 0
    @FocusState private var isSearchFocused: Bool

    private var items: [PaletteItem] {
        model.commandPaletteItems(matching: model.commandPaletteQuery)
    }

    var body: some View {
        ZStack {
            Color.black.opacity(palette.isDark ? 0.58 : 0.24)
                .ignoresSafeArea()
                .onTapGesture {
                    model.isCommandPaletteOpen = false
                }

            VStack(spacing: 0) {
                HStack(spacing: 10) {
                    Image(systemName: "magnifyingglass")
                        .font(.system(size: 14, weight: .medium))
                        .foregroundStyle(palette.textMuted)

                    TextField(model.t(.paletteSearchPlaceholder), text: $model.commandPaletteQuery)
                        .textFieldStyle(.plain)
                        .font(.system(size: 14))
                        .foregroundStyle(palette.textPrimary)
                        .focused($isSearchFocused)
                        .onSubmit {
                            executeSelected()
                        }

                    LinearKeyCap(label: "ESC")
                }
                .padding(.horizontal, 16)
                .padding(.vertical, 13)

                LinearHairlineDivider()

                if items.isEmpty {
                    LinearEmptyState(symbol: "magnifyingglass", message: model.t(.paletteNoMatches))
                } else {
                    ScrollView {
                        LazyVStack(alignment: .leading, spacing: 2) {
                            ForEach(Array(items.prefix(12).enumerated()), id: \.element.id) { idx, item in
                                if idx == 0 || items[idx - 1].group != item.group {
                                    Text(model.t(item.group))
                                        .font(.system(size: 10.5, weight: .semibold))
                                        .foregroundStyle(palette.textSubtle)
                                        .padding(.horizontal, 12)
                                        .padding(.top, idx == 0 ? 6 : 10)
                                        .padding(.bottom, 3)
                                }

                                let isSelected = idx == selectedIndex
                                Button {
                                    item.action()
                                } label: {
                                    HStack(spacing: 10) {
                                        Image(systemName: item.symbol)
                                            .font(.system(size: 12.5, weight: .medium))
                                            .foregroundStyle(isSelected ? palette.accent : palette.textMuted)
                                            .frame(width: 18)

                                        VStack(alignment: .leading, spacing: 1) {
                                            Text(item.title)
                                                .font(.system(size: 12.5, weight: .medium))
                                                .foregroundStyle(palette.textPrimary)
                                                .lineLimit(1)
                                            Text(item.subtitle)
                                                .font(.system(size: 10.5))
                                                .foregroundStyle(palette.textSubtle)
                                                .lineLimit(1)
                                        }
                                        Spacer()
                                        if let shortcut = item.shortcut {
                                            LinearKeyCap(label: shortcut)
                                        } else if isSelected {
                                            LinearKeyCap(label: "↵")
                                        }
                                    }
                                    .padding(.horizontal, 12)
                                    .padding(.vertical, 7)
                                    .background(isSelected ? palette.hover : Color.clear)
                                    .clipShape(RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous))
                                }
                                .buttonStyle(.plain)
                                .onHover { inside in
                                    if inside { selectedIndex = idx }
                                }
                            }
                        }
                        .padding(8)
                    }
                    .frame(maxHeight: 330)
                }

                LinearHairlineDivider()

                HStack(spacing: 14) {
                    HStack(spacing: 4) {
                        LinearKeyCap(label: "↑↓")
                        Text(model.lang.isChinese ? "选择" : "Navigate")
                            .font(.system(size: 10.5))
                            .foregroundStyle(palette.textSubtle)
                    }
                    HStack(spacing: 4) {
                        LinearKeyCap(label: "↵")
                        Text(model.lang.isChinese ? "执行" : "Run")
                            .font(.system(size: 10.5))
                            .foregroundStyle(palette.textSubtle)
                    }
                    Spacer()
                    Text("\(items.count)")
                        .font(.system(size: 10.5))
                        .monospacedDigit()
                        .foregroundStyle(palette.textSubtle)
                }
                .padding(.horizontal, 14)
                .padding(.vertical, 8)
                .background(palette.sidebar)
            }
            .frame(width: 540)
            .background(palette.surface)
            .clipShape(RoundedRectangle(cornerRadius: LGRadius.lg, style: .continuous))
            .overlay(
                RoundedRectangle(cornerRadius: LGRadius.lg, style: .continuous)
                    .stroke(palette.borderHover, lineWidth: 1)
            )
            .shadow(color: Color.black.opacity(palette.isDark ? 0.55 : 0.16), radius: 28, y: 12)
            .onAppear {
                selectedIndex = 0
                isSearchFocused = true
            }
            .onChange(of: model.commandPaletteQuery) { _ in
                selectedIndex = 0
            }
            .background {
                Group {
                    Button("") { moveSelection(-1) }.keyboardShortcut(.upArrow, modifiers: [])
                    Button("") { moveSelection(1) }.keyboardShortcut(.downArrow, modifiers: [])
                    Button("") { model.isCommandPaletteOpen = false }.keyboardShortcut(.escape, modifiers: [])
                }
                .opacity(0)
                .frame(width: 0, height: 0)
            }
        }
    }

    private func moveSelection(_ delta: Int) {
        let count = min(items.count, 12)
        guard count > 0 else { return }
        selectedIndex = (selectedIndex + delta + count) % count
    }

    private func executeSelected() {
        let list = Array(items.prefix(12))
        guard list.indices.contains(selectedIndex) else { return }
        list[selectedIndex].action()
    }
}

// MARK: - U06: First-Run 3-Step Welcome Overlay

struct OnboardingOverlay: View {
    @Environment(\.lgPalette) private var palette
    @ObservedObject var model: AppModel

    var body: some View {
        ZStack {
            Color.black.opacity(palette.isDark ? 0.62 : 0.25)
                .ignoresSafeArea()

            VStack(alignment: .leading, spacing: 18) {
                // Header + Step indicator
                HStack(spacing: 10) {
                    LinkGetLogoGlyph(size: 26)
                    VStack(alignment: .leading, spacing: 2) {
                        Text(model.t(.onboardingTitle))
                            .font(.system(size: 16, weight: .semibold))
                            .foregroundStyle(palette.textPrimary)
                        Text(model.lang.isChinese ? "第 \(model.onboardingStep + 1) / 3 步" : "Step \(model.onboardingStep + 1) / 3")
                            .font(.system(size: 11, weight: .medium))
                            .monospacedDigit()
                            .foregroundStyle(palette.textMuted)
                    }
                    Spacer()
                    HStack(spacing: 6) {
                        ForEach(0..<3, id: \.self) { step in
                            Capsule()
                                .fill(step == model.onboardingStep ? palette.accent : palette.hover)
                                .frame(width: step == model.onboardingStep ? 24 : 10, height: 4)
                        }
                    }
                }

                LinearHairlineDivider()

                // Step content
                Group {
                    if model.onboardingStep == 0 {
                        step1Environment
                    } else if model.onboardingStep == 1 {
                        step2Destination
                    } else {
                        step3Tips
                    }
                }
                .frame(minHeight: 210, alignment: .topLeading)

                LinearHairlineDivider()

                // Footer controls
                HStack {
                    Button(model.t(.onboardingSkip)) {
                        model.completeOnboarding()
                    }
                    .buttonStyle(LinearGhostButtonStyle())

                    Spacer()

                    if model.onboardingStep > 0 {
                        Button(model.t(.backAction)) {
                            withAnimation(.easeOut(duration: 0.16)) {
                                model.onboardingStep -= 1
                            }
                        }
                        .buttonStyle(LinearGhostButtonStyle())
                    }

                    if model.onboardingStep < 2 {
                        Button(model.t(.nextAction)) {
                            withAnimation(.easeOut(duration: 0.16)) {
                                model.onboardingStep += 1
                            }
                        }
                        .buttonStyle(LinearPrimaryButtonStyle())
                    } else {
                        Button(model.t(.onboardingGetStarted)) {
                            model.completeOnboarding()
                        }
                        .buttonStyle(LinearPrimaryButtonStyle())
                    }
                }
            }
            .padding(24)
            .frame(width: 560)
            .background(palette.surface)
            .clipShape(RoundedRectangle(cornerRadius: LGRadius.lg, style: .continuous))
            .overlay(
                RoundedRectangle(cornerRadius: LGRadius.lg, style: .continuous)
                    .stroke(palette.borderHover, lineWidth: 1)
            )
            .shadow(color: Color.black.opacity(palette.isDark ? 0.55 : 0.16), radius: 30, y: 14)
        }
    }

    private var step1Environment: some View {
        VStack(alignment: .leading, spacing: 12) {
            Text(model.t(.onboardingStep1Title))
                .font(.system(size: 14, weight: .semibold))
                .foregroundStyle(palette.textPrimary)
            Text(model.t(.onboardingStep1Desc))
                .font(.system(size: 12))
                .foregroundStyle(palette.textSecondary)

            let checks = model.doctorStatus?.checks ?? [
                DoctorCheck(name: "linkget", ok: model.resolvedCLIPath != nil, detail: model.resolvedCLIPath ?? "Auto"),
                DoctorCheck(name: "ffmpeg", ok: true, detail: "Media muxing"),
                DoctorCheck(name: "yt-dlp", ok: true, detail: "Video engine"),
                DoctorCheck(name: "linkget-pan", ok: true, detail: "Cloud / BT / TG"),
            ]

            LazyVGrid(columns: [GridItem(.flexible()), GridItem(.flexible())], spacing: 8) {
                ForEach(checks.prefix(6)) { check in
                    HStack(spacing: 8) {
                        Circle()
                            .fill(check.ok ? palette.green : palette.amber)
                            .frame(width: 7, height: 7)
                        VStack(alignment: .leading, spacing: 1) {
                            Text(check.name)
                                .font(.system(size: 12, weight: .medium, design: .monospaced))
                                .foregroundStyle(palette.textPrimary)
                            Text(check.detail)
                                .font(.system(size: 10.5))
                                .foregroundStyle(palette.textSubtle)
                                .lineLimit(1)
                        }
                        Spacer()
                    }
                    .padding(10)
                    .background(palette.elevated)
                    .clipShape(RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous))
                    .overlay(
                        RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous)
                            .stroke(palette.border, lineWidth: 1)
                    )
                }
            }

            HStack(spacing: 8) {
                Image(systemName: "network")
                    .foregroundStyle(palette.accent)
                TextField(model.t(.settingsProxyPlaceholder), text: $model.state.settings.proxyOverride)
                    .textFieldStyle(.plain)
                    .font(.system(size: 12, design: .monospaced))
                    .foregroundStyle(palette.textPrimary)
            }
            .padding(9)
            .background(palette.elevated)
            .clipShape(RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous))
            .overlay(
                RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous)
                    .stroke(palette.border, lineWidth: 1)
            )
        }
    }

    private var step2Destination: some View {
        VStack(alignment: .leading, spacing: 12) {
            Text(model.t(.onboardingStep2Title))
                .font(.system(size: 14, weight: .semibold))
                .foregroundStyle(palette.textPrimary)
            Text(model.t(.onboardingStep2Desc))
                .font(.system(size: 12))
                .foregroundStyle(palette.textSecondary)

            HStack(spacing: 12) {
                destinationOptionCard(
                    dest: .photos,
                    symbol: "photo.on.rectangle.angled",
                    title: model.t(.destPhotos),
                    desc: model.t(.onboardingPhotosDesc)
                )
                destinationOptionCard(
                    dest: .folder,
                    symbol: "folder",
                    title: model.t(.destFolder),
                    desc: model.t(.onboardingFolderDesc)
                )
            }

            if model.state.settings.defaultDestination == .folder {
                HStack(spacing: 8) {
                    Text(model.state.settings.defaultFolderPath.isEmpty ? "~/Downloads" : model.state.settings.defaultFolderPath)
                        .font(.system(size: 11.5, design: .monospaced))
                        .foregroundStyle(palette.textSecondary)
                        .lineLimit(1)
                    Spacer()
                    Button(model.t(.chooseFolder)) {
                        model.chooseDestinationFolder()
                    }
                    .buttonStyle(LinearGhostButtonStyle(compact: true))
                }
                .padding(10)
                .background(palette.elevated)
                .clipShape(RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous))
                .overlay(
                    RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous)
                        .stroke(palette.border, lineWidth: 1)
                )
            }
        }
    }

    private func destinationOptionCard(dest: SaveDestination, symbol: String, title: String, desc: String) -> some View {
        let selected = model.state.settings.defaultDestination == dest
        return Button {
            model.state.settings.defaultDestination = dest
            model.options.destination = dest
            model.saveSettings()
        } label: {
            VStack(alignment: .leading, spacing: 8) {
                HStack {
                    Image(systemName: symbol)
                        .font(.system(size: 16, weight: .medium))
                        .foregroundStyle(selected ? palette.accent : palette.textMuted)
                    Spacer()
                    Image(systemName: selected ? "checkmark.circle.fill" : "circle")
                        .foregroundStyle(selected ? palette.accent : palette.textSubtle)
                }
                Text(title)
                    .font(.system(size: 13, weight: .semibold))
                    .foregroundStyle(palette.textPrimary)
                Text(desc)
                    .font(.system(size: 11.5))
                    .foregroundStyle(palette.textMuted)
                    .fixedSize(horizontal: false, vertical: true)
            }
            .padding(14)
            .frame(maxWidth: .infinity, minHeight: 122, alignment: .topLeading)
            .background(selected ? palette.accentSoft : palette.elevated)
            .clipShape(RoundedRectangle(cornerRadius: LGRadius.md, style: .continuous))
            .overlay(
                RoundedRectangle(cornerRadius: LGRadius.md, style: .continuous)
                    .stroke(selected ? palette.accentRing : palette.border, lineWidth: 1)
            )
        }
        .buttonStyle(.plain)
    }

    private var step3Tips: some View {
        VStack(alignment: .leading, spacing: 12) {
            Text(model.t(.onboardingStep3Title))
                .font(.system(size: 14, weight: .semibold))
                .foregroundStyle(palette.textPrimary)
            Text(model.t(.onboardingStep3Desc))
                .font(.system(size: 12))
                .foregroundStyle(palette.textSecondary)

            LinearSurfaceCard(elevated: true, padding: 12) {
                HStack(spacing: 12) {
                    LinearKeyCap(label: model.state.settings.hotkey.displayLabel)
                    Text(model.t(.onboardingHotkeyTip))
                        .font(.system(size: 12))
                        .foregroundStyle(palette.textPrimary)
                    Spacer()
                }
            }

            LinearSurfaceCard(elevated: true, padding: 12) {
                HStack(spacing: 12) {
                    Image(systemName: "arrow.down.doc")
                        .font(.system(size: 14))
                        .foregroundStyle(palette.accent)
                    Text(model.t(.onboardingDropTip))
                        .font(.system(size: 12))
                        .foregroundStyle(palette.textPrimary)
                    Spacer()
                }
            }

            LinearSurfaceCard(elevated: true, padding: 12) {
                HStack(spacing: 12) {
                    LinearKeyCap(label: "⌘K")
                    Text(model.lang.isChinese ? "随时唤起全局命令面板，秒切视图与账号" : "Open Command Palette anytime to jump across views and tools")
                        .font(.system(size: 12))
                        .foregroundStyle(palette.textPrimary)
                    Spacer()
                }
            }
        }
    }
}

// MARK: - U07: Native CoreImage QR Login Sheet

struct QRLoginSheetView: View {
    @Environment(\.lgPalette) private var palette
    let session: QRLoginSessionState
    let lang: ResolvedLanguage
    let onRefresh: () -> Void
    let onClose: () -> Void

    private var phaseLabel: String {
        switch session.phase {
        case .waiting: return L10n.text(.qrStateWaiting, lang: lang)
        case .scanned: return L10n.text(.qrStateScanned, lang: lang)
        case .confirmed: return L10n.text(.qrStateConfirmed, lang: lang)
        case .expired: return L10n.text(.qrStateExpired, lang: lang)
        }
    }

    private var phaseColor: Color {
        switch session.phase {
        case .waiting: return palette.accent
        case .scanned: return palette.amber
        case .confirmed: return palette.green
        case .expired: return palette.red
        }
    }

    var body: some View {
        VStack(spacing: 16) {
            HStack {
                VStack(alignment: .leading, spacing: 2) {
                    Text(session.platformTitle)
                        .font(.system(size: 15, weight: .semibold))
                        .foregroundStyle(palette.textPrimary)
                    Text(L10n.text(.qrSheetTitle, lang: lang))
                        .font(.system(size: 11.5))
                        .foregroundStyle(palette.textMuted)
                }
                Spacer()
                LinearPillBadge(
                    text: L10n.text(.accountEncryptedBadge, lang: lang),
                    symbol: "lock.shield",
                    tint: palette.green,
                    background: palette.greenSoft
                )
            }

            QRCodeImageView(payload: session.qrPayloadURL, size: 176)

            // Polling status & countdown
            VStack(spacing: 6) {
                HStack(spacing: 6) {
                    Circle()
                        .fill(phaseColor)
                        .frame(width: 8, height: 8)
                    Text(phaseLabel)
                        .font(.system(size: 12.5, weight: .medium))
                        .foregroundStyle(palette.textPrimary)
                }

                if session.phase != .confirmed {
                    Text("\(session.remainingSeconds)\(L10n.text(.qrCountdownSuffix, lang: lang))")
                        .font(.system(size: 11))
                        .monospacedDigit()
                        .foregroundStyle(palette.textMuted)
                } else if !session.accountLabel.isEmpty {
                    Text(session.accountLabel)
                        .font(.system(size: 11.5, design: .monospaced))
                        .foregroundStyle(palette.green)
                }
            }

            HStack(spacing: 10) {
                Button(L10n.text(.qrSimulateConfirm, lang: lang), action: onRefresh)
                    .buttonStyle(LinearGhostButtonStyle())
                Spacer()
                Button(L10n.text(.closeAction, lang: lang), action: onClose)
                    .buttonStyle(LinearPrimaryButtonStyle())
            }
        }
        .padding(20)
        .frame(width: 360)
        .background(palette.surface)
        .clipShape(RoundedRectangle(cornerRadius: LGRadius.lg, style: .continuous))
        .overlay(
            RoundedRectangle(cornerRadius: LGRadius.lg, style: .continuous)
                .stroke(palette.borderHover, lineWidth: 1)
        )
    }
}

// MARK: - U07: Interactive Telegram API Credentials Wizard Sheet

struct TelegramWizardSheetView: View {
    @Environment(\.lgPalette) private var palette
    @ObservedObject var model: AppModel

    private var apiIDValid: Bool {
        model.tgApiIDInput.trimmingCharacters(in: .whitespacesAndNewlines)
            .range(of: #"^\d{1,12}$"#, options: .regularExpression) != nil
    }

    private var apiHashValid: Bool {
        model.tgApiHashInput.trimmingCharacters(in: .whitespacesAndNewlines)
            .range(of: #"^[0-9a-fA-F]{32}$"#, options: .regularExpression) != nil
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            HStack {
                VStack(alignment: .leading, spacing: 2) {
                    Text(model.t(.tgWizardTitle))
                        .font(.system(size: 15, weight: .semibold))
                        .foregroundStyle(palette.textPrimary)
                    Text(model.t(.tgWizardSubtitle))
                        .font(.system(size: 11.5))
                        .foregroundStyle(palette.textMuted)
                }
                Spacer()
                LinearIconButton(symbol: "xmark") { model.dismissActiveSheet() }
            }

            LinearSurfaceCard(elevated: true, padding: 10) {
                HStack(spacing: 10) {
                    Image(systemName: "info.circle")
                        .foregroundStyle(palette.accent)
                    Text(model.t(.tgWizardBuiltinHint))
                        .font(.system(size: 11.5))
                        .foregroundStyle(palette.textSecondary)
                    Spacer()
                }
            }

            Button {
                model.openExternalURL("https://my.telegram.org/apps")
            } label: {
                HStack(spacing: 6) {
                    Image(systemName: "arrow.up.right.square")
                    Text(model.t(.tgWizardOpenSite))
                }
            }
            .buttonStyle(LinearGhostButtonStyle())

            VStack(alignment: .leading, spacing: 6) {
                HStack {
                    Text(model.t(.tgWizardApiIdLabel))
                        .font(.system(size: 11.5, weight: .medium))
                        .foregroundStyle(palette.textSecondary)
                    Spacer()
                    if !model.tgApiIDInput.isEmpty {
                        Image(systemName: apiIDValid ? "checkmark.circle.fill" : "xmark.circle.fill")
                            .foregroundStyle(apiIDValid ? palette.green : palette.red)
                    }
                }
                TextField("e.g. 20401234", text: $model.tgApiIDInput)
                    .textFieldStyle(.plain)
                    .font(.system(size: 12.5, design: .monospaced))
                    .foregroundStyle(palette.textPrimary)
                    .padding(9)
                    .background(palette.elevated)
                    .clipShape(RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous))
                    .overlay(
                        RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous)
                            .stroke(palette.border, lineWidth: 1)
                    )
            }

            VStack(alignment: .leading, spacing: 6) {
                HStack {
                    Text(model.t(.tgWizardApiHashLabel))
                        .font(.system(size: 11.5, weight: .medium))
                        .foregroundStyle(palette.textSecondary)
                    Spacer()
                    if !model.tgApiHashInput.isEmpty {
                        Image(systemName: apiHashValid ? "checkmark.circle.fill" : "xmark.circle.fill")
                            .foregroundStyle(apiHashValid ? palette.green : palette.red)
                    }
                }
                SecureField("32-character hex", text: $model.tgApiHashInput)
                    .textFieldStyle(.plain)
                    .font(.system(size: 12.5, design: .monospaced))
                    .foregroundStyle(palette.textPrimary)
                    .padding(9)
                    .background(palette.elevated)
                    .clipShape(RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous))
                    .overlay(
                        RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous)
                            .stroke(palette.border, lineWidth: 1)
                    )
            }

            if let err = model.tgWizardError {
                Text(err)
                    .font(.system(size: 11.5))
                    .foregroundStyle(palette.red)
            }

            HStack {
                Spacer()
                Button(model.t(.cancelAction)) { model.dismissActiveSheet() }
                    .buttonStyle(LinearGhostButtonStyle())
                Button(model.t(.tgWizardSaveAction)) {
                    Task { await model.saveTelegramWizardCredentials() }
                }
                .buttonStyle(LinearPrimaryButtonStyle())
                .disabled(!(apiIDValid && apiHashValid))
            }
        }
        .padding(20)
        .frame(width: 440)
        .background(palette.surface)
    }
}

// MARK: - U07: Interactive Google Drive Setup Wizard Sheet

struct GDriveWizardSheetView: View {
    @Environment(\.lgPalette) private var palette
    @ObservedObject var model: AppModel
    @State private var isDropOver = false

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            HStack {
                VStack(alignment: .leading, spacing: 2) {
                    Text(model.t(.gdriveWizardTitle))
                        .font(.system(size: 15, weight: .semibold))
                        .foregroundStyle(palette.textPrimary)
                    Text(model.t(.gdriveWizardSubtitle))
                        .font(.system(size: 11.5))
                        .foregroundStyle(palette.textMuted)
                }
                Spacer()
                LinearIconButton(symbol: "xmark") { model.dismissActiveSheet() }
            }

            Button {
                model.openExternalURL("https://console.cloud.google.com/")
            } label: {
                HStack(spacing: 6) {
                    Image(systemName: "arrow.up.right.square")
                    Text(model.t(.gdriveWizardOpenConsole))
                }
            }
            .buttonStyle(LinearGhostButtonStyle())

            // Drop zone for client_secret.json
            VStack(spacing: 8) {
                Image(systemName: "doc.badge.plus")
                    .font(.system(size: 22, weight: .light))
                    .foregroundStyle(isDropOver ? palette.accent : palette.textMuted)
                Text(model.t(.gdriveWizardDropClientJSON))
                    .font(.system(size: 12.5, weight: .medium))
                    .foregroundStyle(palette.textPrimary)
                Button(model.t(.gdriveWizardSelectFile)) {
                    model.chooseGDriveClientJSON()
                }
                .buttonStyle(LinearGhostButtonStyle(compact: true))
            }
            .frame(maxWidth: .infinity)
            .padding(.vertical, 22)
            .background(isDropOver ? palette.accentSoft : palette.elevated)
            .clipShape(RoundedRectangle(cornerRadius: LGRadius.md, style: .continuous))
            .overlay(
                RoundedRectangle(cornerRadius: LGRadius.md, style: .continuous)
                    .stroke(isDropOver ? palette.accentRing : palette.borderHover, style: StrokeStyle(lineWidth: 1, dash: [5, 4]))
            )
            .onDrop(of: [UTType.fileURL], isTargeted: $isDropOver) { providers in
                model.handleDrop(providers: providers)
            }

            if let valid = model.gdriveJSONValid {
                HStack(spacing: 8) {
                    Image(systemName: valid ? "checkmark.shield.fill" : "exclamationmark.triangle.fill")
                        .foregroundStyle(valid ? palette.green : palette.red)
                    Text(valid ? model.t(.gdriveWizardValidBadge) : model.t(.gdriveWizardInvalidBadge))
                        .font(.system(size: 11.5, weight: .medium))
                        .foregroundStyle(valid ? palette.green : palette.red)
                    Spacer()
                }
            }

            Text(model.t(.gdriveWizardScopeNote))
                .font(.system(size: 10.5, design: .monospaced))
                .foregroundStyle(palette.textSubtle)

            HStack {
                Spacer()
                Button(model.t(.closeAction)) { model.dismissActiveSheet() }
                    .buttonStyle(LinearPrimaryButtonStyle())
            }
        }
        .padding(20)
        .frame(width: 460)
        .background(palette.surface)
    }
}
