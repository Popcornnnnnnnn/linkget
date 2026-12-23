import LinkGetMenuBarCore
import SwiftUI
import UniformTypeIdentifiers

// MARK: - U08: 24-Code Human Error Diagnosis Card (Consumer-First Actions, CLI Details Inside Disclosure)

private struct DiagnosisCardSurface: ViewModifier {
    @Environment(\.lgPalette) private var palette
    let glass: Bool
    let hairline: CGFloat

    func body(content: Content) -> some View {
        if glass {
            content.liquidGlass(in: RoundedRectangle(cornerRadius: 18, style: .continuous), fill: palette.glassFill)
        } else {
            content
                .background(palette.surface)
                .clipShape(RoundedRectangle(cornerRadius: LGRadius.md, style: .continuous))
                .overlay(
                    RoundedRectangle(cornerRadius: LGRadius.md, style: .continuous)
                        .strokeBorder(palette.amber.opacity(0.40), lineWidth: hairline)
                )
                .shadow(color: palette.isDark ? Color.clear : Color.black.opacity(0.04), radius: 3, y: 1)
        }
    }
}

struct ErrorDiagnosisCardView: View {
    @Environment(\.isGlassPanel) private var glass
    @Environment(\.lgPalette) private var palette
    @Environment(\.displayScale) private var displayScale
    let card: DiagnosisCard
    let lang: ResolvedLanguage
    var compact: Bool = false
    var linkedTaskTitle: String? = nil
    let onFix: () -> Void
    let onCopyCommand: () -> Void
    var onDismiss: (() -> Void)? = nil
    @State private var showTechnicalDetails: Bool = false

    private var hairline: CGFloat { 1.0 / max(1.0, displayScale) }

    var body: some View {
        VStack(alignment: .leading, spacing: compact ? 9 : 11) {
            HStack(alignment: .center, spacing: 8) {
                LinearPillBadge(
                    text: card.badgeTitle(lang: lang),
                    symbol: "exclamationmark.triangle.fill",
                    tint: palette.amberText,
                    background: palette.amberSoft
                )
                Spacer()
                if card.retryable {
                    LinearPillBadge(
                        text: L10n.text(.diagnosisRetryable, lang: lang),
                        tint: palette.textSecondary,
                        background: palette.hover
                    )
                }
                if let onDismiss {
                    Button(action: onDismiss) {
                        Image(systemName: "xmark")
                            .font(.system(size: 10, weight: .semibold))
                            .foregroundStyle(palette.textTertiary)
                    }
                    .buttonStyle(.plain)
                }
            }

            if let linkedTaskTitle, !linkedTaskTitle.isEmpty {
                HStack(spacing: 5) {
                    Image(systemName: "doc.text")
                        .font(.system(size: 10))
                        .foregroundStyle(palette.textTertiary)
                    Text(linkedTaskTitle)
                        .font(.system(size: 11, weight: .medium))
                        .foregroundStyle(palette.textSecondary)
                        .lineLimit(1)
                }
            }

            VStack(alignment: .leading, spacing: 4) {
                Text(card.title)
                    .font(.system(size: compact ? 12.5 : 13.5, weight: .semibold))
                    .foregroundStyle(palette.textPrimary)
                    .fixedSize(horizontal: false, vertical: true)

                Text(card.plainReason)
                    .font(.system(size: compact ? 11.5 : 12))
                    .foregroundStyle(palette.textSecondary)
                    .fixedSize(horizontal: false, vertical: true)
            }

            if !compact && !card.steps.isEmpty {
                VStack(alignment: .leading, spacing: 5) {
                    Text(L10n.text(.diagnosisStepsTitle, lang: lang))
                        .font(.system(size: 11, weight: .semibold))
                        .foregroundStyle(palette.textSecondary)
                    ForEach(Array(card.steps.enumerated()), id: \.offset) { idx, step in
                        HStack(alignment: .top, spacing: 6) {
                            Text("\(idx + 1).")
                                .font(.system(size: 11, weight: .semibold))
                                .monospacedDigit()
                                .foregroundStyle(palette.accentText)
                            Text(step)
                                .font(.system(size: 11.5))
                                .foregroundStyle(palette.textSecondary)
                                .fixedSize(horizontal: false, vertical: true)
                        }
                    }
                }
                .padding(.top, 2)
            }

            // Consumer-first action row: concrete primary CTA + quiet Dismiss, with channel caption subtly below
            VStack(alignment: .leading, spacing: 5) {
                HStack(alignment: .center, spacing: 8) {
                    Button(action: onFix) {
                        HStack(spacing: 5) {
                            Image(systemName: card.primaryActionSymbol)
                                .font(.system(size: 11))
                            Text(card.primaryActionLabel(lang: lang))
                                .lineLimit(1)
                        }
                    }
                    .buttonStyle(LinearPrimaryButtonStyle(compact: true))

                    if let onDismiss {
                        Button(L10n.text(.dismissLater, lang: lang), action: onDismiss)
                            .buttonStyle(LinearGhostButtonStyle(compact: true))
                    }

                    Spacer(minLength: 0)
                }

                if let sub = card.primaryActionSubtitle(lang: lang) {
                    Text(sub)
                        .font(.system(size: 10.5))
                        .foregroundStyle(palette.textTertiary)
                        .lineLimit(1)
                }
            }

            // Technical details + Copy Command neatly tucked inside DisclosureGroup
            DisclosureGroup(isExpanded: $showTechnicalDetails) {
                VStack(alignment: .leading, spacing: 6) {
                    HStack(spacing: 6) {
                        Text(lang.isChinese ? "错误标识：" : "Code:")
                            .font(.system(size: 10.5))
                            .foregroundStyle(palette.textTertiary)
                        Text(card.code)
                            .font(.system(size: 10.5, design: .monospaced))
                            .foregroundStyle(palette.textSecondary)
                    }
                    HStack(spacing: 6) {
                        Text(lang.isChinese ? "终端命令：" : "Command:")
                            .font(.system(size: 10.5))
                            .foregroundStyle(palette.textTertiary)
                        Text(card.suggestedCommand)
                            .font(.system(size: 10.5, design: .monospaced))
                            .foregroundStyle(palette.textSecondary)
                            .lineLimit(1)
                            .truncationMode(.middle)
                        Spacer(minLength: 4)
                        Button(action: onCopyCommand) {
                            HStack(spacing: 4) {
                                Image(systemName: "doc.on.doc")
                                    .font(.system(size: 9.5))
                                Text(L10n.text(.diagnosisCopyCommand, lang: lang))
                                    .font(.system(size: 10.5, weight: .medium))
                            }
                        }
                        .buttonStyle(LinearGhostButtonStyle(compact: true))
                    }
                }
                .padding(.top, 6)
            } label: {
                Text(L10n.text(.technicalDetails, lang: lang))
                    .font(.system(size: 11, weight: .medium))
                    .foregroundStyle(palette.textTertiary)
            }
        }
        .padding(compact ? (glass ? 14 : 11) : 14)
        .modifier(DiagnosisCardSurface(glass: glass, hairline: hairline))
    }
}

// MARK: - U04: Global ⌘K Command Palette Overlay (High-Contrast Placeholder + Decoupled Hover + Indigo Accent Bar)

/// Pure Command Palette Card (used both inside the standalone floating `NSPanel` and headless screenshot overlays).
struct CommandPaletteCardView: View {
    @Environment(\.displayScale) private var displayScale
    @ObservedObject private var systemAppearance = SystemAppearanceMonitor.shared
    @ObservedObject var model: AppModel
    var forcedPalette: LinkGetPalette? = nil
    var standaloneWindow: Bool = false
    @State private var selectedIndex: Int = 0
    @State private var hoveredIndex: Int? = nil
    @FocusState private var isSearchFocused: Bool

    private var palette: LinkGetPalette {
        forcedPalette ?? LinkGetPalette.resolve(model.state.settings.theme, systemIsDark: systemAppearance.isDark)
    }

    private var hairline: CGFloat { 1.0 / max(1.0, displayScale) }

    private var items: [PaletteItem] {
        model.commandPaletteItems(matching: model.commandPaletteQuery)
    }

    var body: some View {
        VStack(spacing: 0) {
            HStack(spacing: 10) {
                Image(systemName: "magnifyingglass")
                    .font(.system(size: 14, weight: .medium))
                    .foregroundStyle(palette.textSecondary)

                LinearTextField(
                    placeholder: model.t(.paletteSearchPlaceholder),
                    text: $model.commandPaletteQuery,
                    font: .system(size: 13.5),
                    onSubmit: { executeSelected() }
                )
                .focused($isSearchFocused)

                Button {
                    model.isCommandPaletteOpen = false
                } label: {
                    LinearKeyCap(label: "ESC")
                }
                .buttonStyle(.plain)
            }
            .padding(.horizontal, 16)
            .padding(.vertical, 12)

            LinearHairlineDivider()

            if items.isEmpty {
                LinearEmptyState(symbol: "magnifyingglass", message: model.t(.paletteNoMatches))
            } else {
                ScrollViewReader { proxy in
                    ScrollView(.vertical, showsIndicators: false) {
                        LazyVStack(alignment: .leading, spacing: 2) {
                            ForEach(Array(items.enumerated()), id: \.element.id) { idx, item in
                                if idx == 0 || items[idx - 1].group != item.group {
                                    Text(model.t(item.group))
                                        .font(.system(size: 10.5, weight: .semibold))
                                        .foregroundStyle(palette.textTertiary)
                                        .padding(.horizontal, 12)
                                        .padding(.top, idx == 0 ? 5 : 9)
                                        .padding(.bottom, 2)
                                }

                                let isSelected = idx == selectedIndex
                                let isHovered = hoveredIndex == idx && !isSelected
                                Button {
                                    item.action()
                                } label: {
                                    HStack(spacing: 10) {
                                        RoundedRectangle(cornerRadius: 1)
                                            .fill(isSelected ? palette.accent : Color.clear)
                                            .frame(width: 2, height: 18)

                                        Image(systemName: item.symbol)
                                            .font(.system(size: 12.5, weight: .medium))
                                            .foregroundStyle(isSelected ? palette.accentText : palette.textSecondary)
                                            .frame(width: 18)

                                        VStack(alignment: .leading, spacing: 1) {
                                            Text(item.title)
                                                .font(.system(size: 12.5, weight: isSelected ? .semibold : .medium))
                                                .foregroundStyle(palette.textPrimary)
                                                .lineLimit(1)
                                            if !item.subtitle.isEmpty {
                                                Text(item.subtitle)
                                                    .font(.system(size: 10.5))
                                                    .foregroundStyle(palette.textSecondary)
                                                    .lineLimit(1)
                                            }
                                        }
                                        Spacer(minLength: 8)
                                        if let shortcut = item.shortcut {
                                            LinearKeyCap(label: shortcut)
                                        } else if isSelected {
                                            LinearKeyCap(label: "↵")
                                        }
                                    }
                                    .padding(.leading, 8)
                                    .padding(.trailing, 12)
                                    .frame(minHeight: item.subtitle.isEmpty ? 34 : 40)
                                    .background(
                                        isSelected
                                            ? (palette.isDark ? Color.white.opacity(0.09) : palette.accent.opacity(0.10))
                                            : (isHovered ? palette.hover.opacity(0.55) : Color.clear)
                                    )
                                    .clipShape(RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous))
                                }
                                .buttonStyle(.plain)
                                .id(item.id)
                                .onHover { inside in
                                    hoveredIndex = inside ? idx : (hoveredIndex == idx ? nil : hoveredIndex)
                                }
                            }
                        }
                        .padding(.horizontal, 8)
                        .padding(.vertical, 6)
                    }
                    .scrollIndicators(.never)
                    .frame(maxHeight: 362)
                    .onChange(of: selectedIndex) { newIdx in
                        guard items.indices.contains(newIdx) else { return }
                        withAnimation(.easeOut(duration: 0.12)) {
                            proxy.scrollTo(items[newIdx].id, anchor: .center)
                        }
                    }
                }
            }

            LinearHairlineDivider()

            HStack(spacing: 14) {
                HStack(spacing: 4) {
                    LinearKeyCap(label: "↑↓")
                    Text(model.lang.isChinese ? "选择" : "Navigate")
                        .font(.system(size: 10.5))
                        .foregroundStyle(palette.textSecondary)
                }
                HStack(spacing: 4) {
                    LinearKeyCap(label: "↵")
                    Text(model.lang.isChinese ? "执行" : "Run")
                        .font(.system(size: 10.5))
                        .foregroundStyle(palette.textSecondary)
                }
                Spacer()
                Text(model.lang.isChinese ? "\(items.count) 项命令" : "\(items.count) commands")
                    .font(.system(size: 10.5))
                    .monospacedDigit()
                    .foregroundStyle(palette.textSecondary)
            }
            .padding(.horizontal, 14)
            .padding(.vertical, 8)
            .background(palette.sidebar)
        }
        .frame(width: 560)
        .background(palette.surface)
        .clipShape(RoundedRectangle(cornerRadius: LGRadius.lg, style: .continuous))
        .overlay(alignment: .top) {
            if palette.isDark {
                Rectangle()
                    .fill(Color.white.opacity(0.10))
                    .frame(height: 1)
                    .padding(.horizontal, LGRadius.lg)
            }
        }
        .overlay(
            RoundedRectangle(cornerRadius: LGRadius.lg, style: .continuous)
                .strokeBorder(palette.borderHover, lineWidth: standaloneWindow ? 1.0 : hairline)
        )
        .shadow(color: standaloneWindow ? .clear : Color.black.opacity(palette.isDark ? 0.60 : 0.18), radius: 32, y: 16)
        .environment(\.lgPalette, palette)
        .preferredColorScheme(forcedPalette != nil ? (palette.isDark ? .dark : .light) : (model.state.settings.theme == .system ? nil : (palette.isDark ? .dark : .light)))
        .onAppear {
            selectedIndex = 0
            hoveredIndex = nil
            DispatchQueue.main.async {
                isSearchFocused = true
            }
        }
        .onChange(of: model.commandPaletteQuery) { _ in
            selectedIndex = 0
            hoveredIndex = nil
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

    private func moveSelection(_ delta: Int) {
        let count = items.count
        guard count > 0 else { return }
        selectedIndex = (selectedIndex + delta + count) % count
    }

    private func executeSelected() {
        let list = items
        guard list.indices.contains(selectedIndex) else { return }
        list[selectedIndex].action()
    }
}

struct CommandPaletteOverlay: View {
    @Environment(\.lgPalette) private var palette
    @ObservedObject var model: AppModel

    var body: some View {
        ZStack {
            Color.black.opacity(palette.isDark ? 0.62 : 0.28)
                .ignoresSafeArea()
                .onTapGesture {
                    model.isCommandPaletteOpen = false
                }

            CommandPaletteCardView(model: model, forcedPalette: palette, standaloneWindow: false)
        }
    }
}

// MARK: - U06: Consumer-First 3-Step Welcome Overlay (Uniform Modal Height + Compact Step 3 Cards)

struct OnboardingOverlay: View {
    @Environment(\.lgPalette) private var palette
    @Environment(\.displayScale) private var displayScale
    @ObservedObject var model: AppModel
    @State private var showComponentDetails: Bool = false
    @State private var showProxySection: Bool = false

    private var hairline: CGFloat { 1.0 / max(1.0, displayScale) }

    private var isEnvHealthy: Bool {
        model.doctorLoadState == .ready && (model.doctorStatus?.healthy == true)
    }

    var body: some View {
        ZStack {
            Color.black.opacity(palette.isDark ? 0.62 : 0.28)
                .ignoresSafeArea()

            VStack(alignment: .leading, spacing: 18) {
                // Header + High-contrast 3-bar step indicator
                HStack(spacing: 10) {
                    LinkGetLogoGlyph(size: 26)
                    Text(model.t(.onboardingTitle))
                        .font(.system(size: 16, weight: .semibold))
                        .foregroundStyle(palette.textPrimary)
                    Spacer()
                    HStack(spacing: 6) {
                        ForEach(0..<3, id: \.self) { step in
                            Capsule()
                                .fill(
                                    step == model.onboardingStep
                                        ? palette.accent
                                        : (palette.isDark ? Color.white.opacity(0.24) : Color.black.opacity(0.14))
                                )
                                .frame(width: step == model.onboardingStep ? 24 : 10, height: 4)
                        }
                    }
                }

                LinearHairlineDivider()

                // Step content (consistent natural height across Steps 1–3, zero vertical bloat!)
                Group {
                    if model.onboardingStep == 0 {
                        step1ConsumerWelcome
                    } else if model.onboardingStep == 1 {
                        step2Destination
                    } else {
                        step3OptionalAccounts
                    }
                }
                .frame(minHeight: 236, alignment: .topLeading)

                LinearHairlineDivider()

                // Footer controls (no redundant "稍后再说" on Step 3)
                HStack {
                    if model.onboardingStep < 2 {
                        Button(model.t(.onboardingSkip)) {
                            model.completeOnboarding()
                        }
                        .buttonStyle(LinearGhostButtonStyle())
                    }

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
            .fixedSize(horizontal: false, vertical: true)
            .background(palette.surface)
            .clipShape(RoundedRectangle(cornerRadius: LGRadius.lg, style: .continuous))
            .overlay(alignment: .top) {
                if palette.isDark {
                    Rectangle()
                        .fill(Color.white.opacity(0.10))
                        .frame(height: 1)
                        .padding(.horizontal, LGRadius.lg)
                }
            }
            .overlay(
                RoundedRectangle(cornerRadius: LGRadius.lg, style: .continuous)
                    .strokeBorder(palette.borderHover, lineWidth: hairline)
            )
            .shadow(color: Color.black.opacity(palette.isDark ? 0.60 : 0.18), radius: 32, y: 16)
            .onAppear {
                if !isEnvHealthy && model.doctorLoadState == .failed {
                    showComponentDetails = true
                }
                if !model.state.settings.proxyOverride.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                    showProxySection = true
                }
            }
        }
    }

    private var step1ConsumerWelcome: some View {
        VStack(alignment: .leading, spacing: 12) {
            VStack(alignment: .leading, spacing: 4) {
                Text(model.t(.onboardingStep1Title))
                    .font(.system(size: 14.5, weight: .semibold))
                    .foregroundStyle(palette.textPrimary)
                Text(model.t(.onboardingStep1Desc))
                    .font(.system(size: 12))
                    .foregroundStyle(palette.textSecondary)
            }

            // Quick try-it guidance card (no misused AI sparkles)
            LinearSurfaceCard(elevated: true, padding: 12) {
                HStack(spacing: 10) {
                    Image(systemName: "link.badge.plus")
                        .font(.system(size: 14))
                        .foregroundStyle(palette.accentText)
                    VStack(alignment: .leading, spacing: 2) {
                        Text(model.lang.isChinese ? "复制任意链接即可开始" : "Copy any link to try it right away")
                            .font(.system(size: 12, weight: .medium))
                            .foregroundStyle(palette.textPrimary)
                        Text(model.lang.isChinese ? "按 ⌥⌘L 或打开菜单栏弹窗，支持拖入 .torrent 与二维码截图" : "Press ⌥⌘L or open the menu bar popover; drop .torrent or QR screenshots anytime")
                            .font(.system(size: 11))
                            .foregroundStyle(palette.textSecondary)
                    }
                    Spacer()
                }
            }

            // Calm environment status row with right-aligned chevron (`查看组件详情 ›`, drop `(6/6)` jargon)
            VStack(alignment: .leading, spacing: 8) {
                if let doc = model.doctorStatus, model.doctorLoadState == .ready, doc.healthy {
                    Button {
                        withAnimation(.easeOut(duration: 0.16)) {
                            showComponentDetails.toggle()
                        }
                    } label: {
                        HStack(spacing: 8) {
                            Circle()
                                .fill(palette.green)
                                .frame(width: 7.5, height: 7.5)
                            Text(model.t(.envReadySummary))
                                .font(.system(size: 12, weight: .medium))
                                .foregroundStyle(palette.textPrimary)
                            Spacer()
                            HStack(spacing: 4) {
                                Text(model.t(.componentDetails))
                                    .font(.system(size: 11))
                                    .foregroundStyle(palette.textSecondary)
                                Image(systemName: showComponentDetails ? "chevron.down" : "chevron.right")
                                    .font(.system(size: 9.5, weight: .semibold))
                                    .foregroundStyle(palette.textSecondary)
                            }
                        }
                        .contentShape(Rectangle())
                    }
                    .buttonStyle(.plain)

                    if showComponentDetails {
                        componentGrid(doc.checks)
                            .padding(.top, 4)
                    }
                } else if model.doctorLoadState == .checking {
                    HStack(spacing: 8) {
                        ProgressView().controlSize(.small)
                        Text(model.t(.doctorChecking))
                            .font(.system(size: 12))
                            .foregroundStyle(palette.textSecondary)
                    }
                } else if let doc = model.doctorStatus, model.doctorLoadState == .failed {
                    VStack(alignment: .leading, spacing: 8) {
                        HStack(spacing: 8) {
                            LinearPillBadge(
                                text: model.t(.doctorNeedsAttention),
                                symbol: "exclamationmark.triangle.fill",
                                tint: palette.amberText,
                                background: palette.amberSoft
                            )
                            Spacer()
                            Button(model.t(.doctorRunCheck)) {
                                Task { await model.runDoctor() }
                            }
                            .buttonStyle(LinearGhostButtonStyle(compact: true))
                        }
                        componentGrid(doc.checks)
                    }
                } else {
                    HStack(spacing: 10) {
                        LinearPillBadge(
                            text: model.t(.doctorUnchecked),
                            symbol: "circle.dashed",
                            tint: palette.textSecondary,
                            background: palette.elevated
                        )
                        Spacer()
                        Button(model.t(.doctorRunCheck)) {
                            Task { await model.runDoctor() }
                        }
                        .buttonStyle(LinearGhostButtonStyle(compact: true))
                    }
                }
            }
            .padding(11)
            .background(palette.elevated.opacity(0.7))
            .clipShape(RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous))
            .overlay(
                RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous)
                    .strokeBorder(palette.border, lineWidth: hairline)
            )

            // Collapsible Network Proxy Settings (empty default, never contradicts "默认跟随系统")
            VStack(alignment: .leading, spacing: 8) {
                Button {
                    withAnimation(.easeOut(duration: 0.16)) {
                        showProxySection.toggle()
                    }
                } label: {
                    HStack(spacing: 8) {
                        Image(systemName: "network")
                            .font(.system(size: 11.5))
                            .foregroundStyle(palette.textSecondary)
                        Text(model.t(.networkProxySettings))
                            .font(.system(size: 12, weight: .medium))
                            .foregroundStyle(palette.textPrimary)
                        Text(model.lang.isChinese ? "· 默认跟随系统" : "· System default")
                            .font(.system(size: 11))
                            .foregroundStyle(palette.textTertiary)
                        Spacer()
                        Image(systemName: showProxySection ? "chevron.down" : "chevron.right")
                            .font(.system(size: 9.5, weight: .semibold))
                            .foregroundStyle(palette.textSecondary)
                    }
                    .contentShape(Rectangle())
                }
                .buttonStyle(.plain)

                if showProxySection {
                    HStack(spacing: 8) {
                        LinearTextField(
                            placeholder: model.t(.settingsProxyPlaceholder),
                            text: $model.state.settings.proxyOverride,
                            font: .system(size: 12, design: .monospaced)
                        )
                    }
                    .padding(.horizontal, 10)
                    .padding(.vertical, 7.5)
                    .background(palette.secondaryControlFill)
                    .clipShape(RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous))
                    .overlay(
                        RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous)
                            .strokeBorder(palette.secondaryControlBorder, lineWidth: palette.isDark ? hairline : 1.0)
                    )
                }
            }
            .padding(11)
            .background(palette.elevated.opacity(0.7))
            .clipShape(RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous))
            .overlay(
                RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous)
                    .strokeBorder(palette.border, lineWidth: hairline)
            )
        }
    }

    private func componentGrid(_ checks: [DoctorCheck]) -> some View {
        LazyVGrid(columns: [GridItem(.flexible()), GridItem(.flexible())], spacing: 8) {
            ForEach(checks.prefix(6)) { check in
                HStack(spacing: 8) {
                    Circle()
                        .fill(check.ok ? palette.green : palette.amber)
                        .frame(width: 6.5, height: 6.5)
                    VStack(alignment: .leading, spacing: 1) {
                        Text(check.name)
                            .font(.system(size: 11.5, weight: .medium, design: .monospaced))
                            .foregroundStyle(palette.textPrimary)
                        Text(check.detail)
                            .font(.system(size: 10.5))
                            .foregroundStyle(palette.textTertiary)
                            .lineLimit(1)
                            .truncationMode(.middle)
                    }
                    Spacer()
                }
                .padding(8)
                .background(palette.surface)
                .clipShape(RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous))
                .overlay(
                    RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous)
                        .strokeBorder(palette.border, lineWidth: hairline)
                )
            }
        }
    }

    private var step2Destination: some View {
        VStack(alignment: .leading, spacing: 14) {
            VStack(alignment: .leading, spacing: 4) {
                Text(model.t(.onboardingStep2Title))
                    .font(.system(size: 14.5, weight: .semibold))
                    .foregroundStyle(palette.textPrimary)
                Text(model.t(.onboardingStep2Desc))
                    .font(.system(size: 12))
                    .foregroundStyle(palette.textSecondary)
            }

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
                        .strokeBorder(palette.border, lineWidth: hairline)
                )
            } else {
                HStack(spacing: 8) {
                    Image(systemName: "checkmark.shield")
                        .font(.system(size: 12))
                        .foregroundStyle(palette.greenText)
                    Text(model.lang.isChinese
                         ? "首次保存到「照片」时，macOS 会请求一次自动化授权，可随时在系统设置中管理。"
                         : "macOS asks once for Photos automation permission on your first save.")
                        .font(.system(size: 11.5))
                        .foregroundStyle(palette.textSecondary)
                }
                .padding(10)
                .frame(maxWidth: .infinity, alignment: .leading)
                .background(palette.elevated)
                .clipShape(RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous))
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
                        .foregroundStyle(selected ? palette.accentText : palette.textSecondary)
                    Spacer()
                    Image(systemName: selected ? "checkmark.circle.fill" : "circle")
                        .foregroundStyle(selected ? palette.accent : palette.textTertiary)
                }
                Text(title)
                    .font(.system(size: 13, weight: .semibold))
                    .foregroundStyle(palette.textPrimary)
                Text(desc)
                    .font(.system(size: 11.5))
                    .foregroundStyle(palette.textSecondary)
                    .fixedSize(horizontal: false, vertical: true)
            }
            .padding(14)
            .frame(maxWidth: .infinity, minHeight: 124, maxHeight: 136, alignment: .topLeading)
            .background(selected ? palette.selectedCardFill : palette.elevated)
            .clipShape(RoundedRectangle(cornerRadius: LGRadius.md, style: .continuous))
            .overlay(
                RoundedRectangle(cornerRadius: LGRadius.md, style: .continuous)
                    .strokeBorder(selected ? palette.accentRing : palette.border, lineWidth: selected ? 1.5 : hairline)
            )
        }
        .buttonStyle(.plain)
    }

    private func isPlatformConnected(_ keys: [String]) -> Bool {
        model.accounts.contains { keys.contains($0.key) && $0.state == .connected }
    }

    private var step3OptionalAccounts: some View {
        VStack(alignment: .leading, spacing: 12) {
            VStack(alignment: .leading, spacing: 4) {
                Text(model.t(.onboardingStep3Title))
                    .font(.system(size: 14.5, weight: .semibold))
                    .foregroundStyle(palette.textPrimary)
                Text(model.t(.onboardingStep3Desc))
                    .font(.system(size: 12))
                    .foregroundStyle(palette.textSecondary)
            }

            HStack(spacing: 10) {
                optionalPlatformCard(
                    symbol: "play.rectangle.on.rectangle",
                    title: model.lang.isChinese ? "视频号" : "WeChat Channels",
                    desc: model.lang.isChinese ? "微信扫码一次即可保存" : "One-time QR for Channels",
                    actionLabel: model.t(.weixinZeroF12Action),
                    isConnected: isPlatformConnected(["weixin"])
                ) {
                    model.completeOnboarding()
                    model.openWorkspace(section: .accounts)
                }
                optionalPlatformCard(
                    symbol: "tv",
                    title: model.lang.isChinese ? "B站 4K" : "Bilibili 4K",
                    desc: model.lang.isChinese ? "扫码解锁 4K 与大会员" : "Unlock 4K HDR & VIP",
                    actionLabel: model.t(.qrLoginAction),
                    isConnected: isPlatformConnected(["bilibili"])
                ) {
                    model.completeOnboarding()
                    model.openWorkspace(section: .accounts)
                }
                optionalPlatformCard(
                    symbol: "cloud",
                    title: model.lang.isChinese ? "网盘分享" : "Cloud Drives",
                    desc: model.lang.isChinese ? "百度网盘、夸克网盘等" : "Baidu Pan, Quark Pan & more",
                    actionLabel: model.t(.setupWizardAction),
                    isConnected: isPlatformConnected(["baidu", "quark", "pan123"])
                ) {
                    model.completeOnboarding()
                    model.openWorkspace(section: .accounts)
                }
            }

            HStack(spacing: 14) {
                HStack(spacing: 6) {
                    LinearKeyCap(label: model.state.settings.hotkey.displayLabel)
                    Text(model.lang.isChinese ? "全局捕获链接" : "Global capture")
                        .font(.system(size: 11.5))
                        .foregroundStyle(palette.textSecondary)
                }
                HStack(spacing: 6) {
                    LinearKeyCap(label: "⌘K")
                    Text(model.lang.isChinese ? "打开命令面板" : "Command Palette")
                        .font(.system(size: 11.5))
                        .foregroundStyle(palette.textSecondary)
                }
                Spacer()
            }
            .padding(.horizontal, 12)
            .padding(.vertical, 9)
            .background(palette.elevated)
            .clipShape(RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous))
        }
    }

    private func optionalPlatformCard(
        symbol: String,
        title: String,
        desc: String,
        actionLabel: String,
        isConnected: Bool,
        action: @escaping () -> Void
    ) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            Image(systemName: symbol)
                .font(.system(size: 15, weight: .medium))
                .frame(height: 18)
                .foregroundStyle(isConnected ? palette.greenText : palette.accentText)
            Text(title)
                .font(.system(size: 12.5, weight: .semibold))
                .foregroundStyle(palette.textPrimary)
                .lineLimit(1)
            Text(desc)
                .font(.system(size: 11))
                .foregroundStyle(palette.textSecondary)
                .lineLimit(2)
                .frame(height: 28, alignment: .topLeading)

            if isConnected {
                LinearPillBadge(
                    text: model.t(.accountConnected),
                    symbol: "checkmark.circle.fill",
                    tint: palette.greenText,
                    background: palette.greenSoft
                )
            } else {
                Button(actionLabel, action: action)
                    .buttonStyle(LinearGhostButtonStyle(compact: true))
            }
        }
        .padding(12)
        .frame(maxWidth: .infinity, minHeight: 132, maxHeight: 150, alignment: .topLeading)
        .background(palette.elevated)
        .clipShape(RoundedRectangle(cornerRadius: LGRadius.md, style: .continuous))
        .overlay(
            RoundedRectangle(cornerRadius: LGRadius.md, style: .continuous)
                .strokeBorder(isConnected ? palette.green.opacity(0.35) : palette.border, lineWidth: hairline)
        )
    }
}

// MARK: - U07: Honest Native CoreImage QR Login Sheet (Zero Fake QR, Hides Green Pill on Loading/Failed)

struct QRLoginSheetView: View {
    @Environment(\.lgPalette) private var palette
    @Environment(\.displayScale) private var displayScale
    let session: QRLoginSessionState
    let lang: ResolvedLanguage
    var cardWidth: CGFloat = 340
    let onRefresh: () -> Void
    let onClose: () -> Void

    private var hairline: CGFloat { 1.0 / max(1.0, displayScale) }

    private var phaseLabel: String {
        switch session.phase {
        case .loading: return L10n.text(.qrStateLoading, lang: lang)
        case .waiting: return L10n.text(.qrStateWaiting, lang: lang)
        case .scanned: return L10n.text(.qrStateScanned, lang: lang)
        case .confirmed: return L10n.text(.qrStateConfirmed, lang: lang)
        case .expired: return L10n.text(.qrStateExpired, lang: lang)
        case .failed: return L10n.text(.qrStateFailed, lang: lang)
        }
    }

    private var phaseDotColor: Color {
        switch session.phase {
        case .loading, .waiting: return palette.accent
        case .scanned: return palette.amber
        case .confirmed: return palette.green
        case .expired, .failed: return palette.red
        }
    }

    private var countdownText: String {
        let formatted = session.formattedCountdown
        return lang.isChinese ? "\(formatted) 后过期" : "Expires in \(formatted)"
    }

    var body: some View {
        let isCompactCard = cardWidth < 310
        return VStack(spacing: isCompactCard ? 10 : 14) {
            HStack(alignment: .top) {
                VStack(alignment: .leading, spacing: 2) {
                    Text(session.platformTitle)
                        .font(.system(size: 14.5, weight: .semibold))
                        .foregroundStyle(palette.textPrimary)
                    Text(L10n.text(.qrSheetTitle, lang: lang))
                        .font(.system(size: 11.5))
                        .foregroundStyle(palette.textSecondary)
                }
                Spacer()
                // Show green Keychain pill ONLY on `.confirmed` (never mislead during `.waiting`/`.loading`/`.expired`/`.failed`)
                if session.phase == .confirmed {
                    LinearPillBadge(
                        text: lang.isChinese ? "钥匙串加密" : "Keychain",
                        symbol: "lock.shield",
                        tint: palette.greenText,
                        background: palette.greenSoft
                    )
                } else {
                    LinearPillBadge(
                        text: headerNeutralBadgeText,
                        tint: palette.textSecondary,
                        background: palette.elevated
                    )
                }
            }

            // Honest phase-driven center visual
            qrStageView

            // Status & countdown (uniform height across states so multi-card grids align cleanly)
            VStack(spacing: 4) {
                HStack(spacing: 6) {
                    Circle()
                        .fill(phaseDotColor)
                        .frame(width: 7.5, height: 7.5)
                    Text(phaseLabel)
                        .font(.system(size: 12, weight: .medium))
                        .foregroundStyle(palette.textPrimary)
                        .lineLimit(1)
                }

                if (session.phase == .waiting || session.phase == .scanned) && session.remainingSeconds > 0 {
                    Text(platformScanTip)
                        .font(.system(size: 11))
                        .foregroundStyle(palette.textSecondary)
                        .multilineTextAlignment(.center)
                        .lineLimit(2)
                    Text(countdownText)
                        .font(.system(size: 10.5))
                        .monospacedDigit()
                        .foregroundStyle(palette.textTertiary)
                } else if session.phase == .confirmed, !session.accountLabel.isEmpty {
                    Text(session.accountLabel)
                        .font(.system(size: 11.5, weight: .medium))
                        .foregroundStyle(palette.greenText)
                } else if session.phase == .failed, !session.errorMessage.isEmpty {
                    Text(session.errorMessage)
                        .font(.system(size: 11))
                        .foregroundStyle(palette.redText)
                        .multilineTextAlignment(.center)
                        .lineLimit(2)
                } else {
                    Text(" ")
                        .font(.system(size: 11))
                        .hidden()
                }
            }
            .frame(minHeight: 34)

            HStack(spacing: 10) {
                if session.phase == .confirmed {
                    Spacer()
                    Button(L10n.text(.doneAction, lang: lang), action: onClose)
                        .buttonStyle(LinearPrimaryButtonStyle(compact: true))
                        .keyboardShortcut(.defaultAction)
                } else {
                    if session.phase == .expired || session.phase == .failed {
                        Button(session.phase == .failed ? L10n.text(.retryAction, lang: lang) : L10n.text(.qrSimulateConfirm, lang: lang), action: onRefresh)
                            .buttonStyle(LinearPrimaryButtonStyle(compact: true))
                    } else if session.phase == .waiting || session.phase == .scanned {
                        Button(L10n.text(.qrSimulateConfirm, lang: lang), action: onRefresh)
                            .buttonStyle(LinearGhostButtonStyle(compact: true))
                    }

                    Spacer()

                    // Close is ALWAYS a quiet secondary button with cancelAction shortcut
                    Button(L10n.text(.closeAction, lang: lang), action: onClose)
                        .buttonStyle(LinearGhostButtonStyle(compact: true))
                        .keyboardShortcut(.cancelAction)
                }
            }
        }
        .padding(isCompactCard ? 14 : 18)
        .frame(width: cardWidth)
        .background(palette.surface)
        .clipShape(RoundedRectangle(cornerRadius: LGRadius.lg, style: .continuous))
        .overlay(
            RoundedRectangle(cornerRadius: LGRadius.lg, style: .continuous)
                .strokeBorder(palette.borderHover, lineWidth: hairline)
        )
    }

    private var platformScanTip: String {
        switch session.platformKey.lowercased() {
        case "bilibili":
            return lang.isChinese ? "打开手机上的 B站 App → 扫一扫完成登录" : "Scan with the Bilibili mobile app"
        case "baidu":
            return lang.isChinese ? "打开手机百度网盘 App → 扫一扫" : "Scan with the Baidu Pan app"
        case "quark":
            return lang.isChinese ? "打开手机夸克 App → 扫一扫" : "Scan with the Quark mobile app"
        case "pan123":
            return lang.isChinese ? "打开手机 123云盘 App → 扫一扫" : "Scan with the 123Pan mobile app"
        case "telegram":
            return lang.isChinese ? "手机 Telegram → 设置 → 设备 → 关联桌面设备" : "Telegram app → Settings → Devices → Link Desktop Device"
        default:
            return lang.isChinese ? "请使用对应手机 App 扫一扫" : "Scan with the platform's mobile app"
        }
    }

    private var headerNeutralBadgeText: String {
        switch session.phase {
        case .loading: return lang.isChinese ? "连接中" : "Connecting"
        case .waiting: return lang.isChinese ? "等待扫码" : "Waiting"
        case .scanned: return lang.isChinese ? "已扫码" : "Scanned"
        case .expired: return L10n.text(.qrExpiredShort, lang: lang)
        case .failed: return lang.isChinese ? "未连接" : "Not Connected"
        case .confirmed: return lang.isChinese ? "钥匙串加密" : "Keychain"
        }
    }

    @ViewBuilder
    private var qrStageView: some View {
        let boxSide: CGFloat = cardWidth < 310 ? 140 : 184
        switch session.phase {
        case .loading:
            qrPlaceholderBox(side: boxSide) {
                ProgressView()
                    .controlSize(.regular)
                Text(L10n.text(.qrStateLoading, lang: lang))
                    .font(.system(size: 11.5))
                    .foregroundStyle(palette.textSecondary)
            }
        case .waiting, .scanned:
            if session.hasValidPayload {
                if session.qrIsImage {
                    RemoteQRImageView(urlString: session.qrPayloadURL, size: boxSide - 24)
                } else {
                    QRCodeImageView(payload: session.qrPayloadURL, size: boxSide - 24)
                }
            } else {
                qrPlaceholderBox(side: boxSide) {
                    Image(systemName: "exclamationmark.triangle")
                        .font(.system(size: 24))
                        .foregroundStyle(palette.amberText)
                    Text(L10n.text(.qrStateFailed, lang: lang))
                        .font(.system(size: 11.5))
                        .foregroundStyle(palette.textSecondary)
                }
            }
        case .expired:
            qrPlaceholderBox(side: boxSide) {
                Image(systemName: "clock.badge.exclamationmark")
                    .font(.system(size: 28, weight: .light))
                    .foregroundStyle(palette.amberText)
                Text(L10n.text(.qrExpiredShort, lang: lang))
                    .font(.system(size: 12, weight: .medium))
                    .foregroundStyle(palette.textPrimary)
                    .multilineTextAlignment(.center)
            }
        case .failed:
            qrPlaceholderBox(side: boxSide) {
                Image(systemName: "wifi.exclamationmark")
                    .font(.system(size: 28, weight: .light))
                    .foregroundStyle(palette.redText)
                Text(L10n.text(.qrStateFailed, lang: lang))
                    .font(.system(size: 11.5, weight: .medium))
                    .foregroundStyle(palette.textPrimary)
            }
        case .confirmed:
            qrPlaceholderBox(side: boxSide) {
                Image(systemName: "checkmark.circle.fill")
                    .font(.system(size: 36))
                    .foregroundStyle(palette.green)
                Text(L10n.text(.qrConfirmedShort, lang: lang))
                    .font(.system(size: 12.5, weight: .semibold))
                    .foregroundStyle(palette.textPrimary)
            }
        }
    }

    private func qrPlaceholderBox<Content: View>(side: CGFloat, @ViewBuilder content: () -> Content) -> some View {
        VStack(spacing: 10) {
            content()
        }
        .padding(12)
        .frame(width: side, height: side)
        .background(palette.elevated)
        .clipShape(RoundedRectangle(cornerRadius: LGRadius.md, style: .continuous))
        .overlay(
            RoundedRectangle(cornerRadius: LGRadius.md, style: .continuous)
                .strokeBorder(palette.border, lineWidth: hairline)
        )
    }
}

// MARK: - U07: Interactive Telegram 2-Step Guided Wizard Sheet

struct TelegramWizardSheetView: View {
    @Environment(\.lgPalette) private var palette
    @Environment(\.displayScale) private var displayScale
    @ObservedObject var model: AppModel
    @State private var showGuideSteps: Bool = true

    private var hairline: CGFloat { 1.0 / max(1.0, displayScale) }

    private var apiIDValid: Bool {
        model.tgApiIDInput.trimmingCharacters(in: .whitespacesAndNewlines)
            .range(of: #"^\d{1,12}$"#, options: .regularExpression) != nil
    }

    private var apiHashValid: Bool {
        model.tgApiHashInput.trimmingCharacters(in: .whitespacesAndNewlines)
            .range(of: #"^[0-9a-fA-F]{32}$"#, options: .regularExpression) != nil
    }

    private var isZh: Bool { model.lang.isChinese }

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            // Pinned Header (close button ALWAYS visible)
            HStack(alignment: .top) {
                VStack(alignment: .leading, spacing: 2) {
                    Text(model.t(.tgWizardTitle))
                        .font(.system(size: 15, weight: .semibold))
                        .foregroundStyle(palette.textPrimary)
                    Text(isZh ? "仅需一次配置，之后扫码即可直接下载频道与收藏夹媒体" : "One-time setup, then scan QR to browse channels & Saved Messages")
                        .font(.system(size: 11.5))
                        .foregroundStyle(palette.textSecondary)
                }
                Spacer()
                LinearIconButton(symbol: "xmark") { model.dismissActiveSheet() }
            }
            .padding(.horizontal, 20)
            .padding(.vertical, 14)

            LinearHairlineDivider()

            ScrollView(.vertical, showsIndicators: true) {
                VStack(alignment: .leading, spacing: 14) {
                    // 2-Step Progress Strip
                    HStack(spacing: 8) {
                        wizardStepPill(
                            step: 1,
                            title: isZh ? "填写 API 凭据" : "API Credentials",
                            done: model.telegramAPIConfigured,
                            active: !model.telegramAPIConfigured
                        )
                        Image(systemName: "chevron.right")
                            .font(.system(size: 9.5, weight: .semibold))
                            .foregroundStyle(palette.textTertiary)
                        wizardStepPill(
                            step: 2,
                            title: isZh ? "扫码登录" : "QR Sign-In",
                            done: false,
                            active: model.telegramAPIConfigured
                        )
                        Spacer()
                    }

                    // Step-by-step exact click instructions for my.telegram.org
                    VStack(alignment: .leading, spacing: 8) {
                        Button {
                            withAnimation(.easeOut(duration: 0.14)) { showGuideSteps.toggle() }
                        } label: {
                            HStack(spacing: 7) {
                                Image(systemName: "list.number")
                                    .font(.system(size: 11.5))
                                    .foregroundStyle(palette.accentText)
                                Text(isZh ? "如何获取 api_id 和 api_hash（约 1 分钟）" : "How to get api_id & api_hash (~1 min)")
                                    .font(.system(size: 12, weight: .semibold))
                                    .foregroundStyle(palette.textPrimary)
                                Spacer()
                                Image(systemName: showGuideSteps ? "chevron.down" : "chevron.right")
                                    .font(.system(size: 9.5, weight: .semibold))
                                    .foregroundStyle(palette.textSecondary)
                            }
                            .contentShape(Rectangle())
                        }
                        .buttonStyle(.plain)

                        if showGuideSteps {
                            VStack(alignment: .leading, spacing: 5) {
                                guideBullet("1", isZh ? "点下方按钮打开 my.telegram.org，输入手机号并用 Telegram 收到的一次性验证码登录。" : "Open my.telegram.org below and log in with your phone number & Telegram code.")
                                guideBullet("2", isZh ? "点击「API development tools」进入创建应用页面。" : "Click \"API development tools\".")
                                guideBullet("3", isZh ? "App title 填 LinkGet、Short name 填 linkgetmac、Platform 选 Desktop，点「Create application」。" : "Fill App title (LinkGet), Short name (linkgetmac), choose Desktop, then click Create application.")
                                guideBullet("4", isZh ? "把生成的纯数字 api_id 与 32 位 api_hash 复制粘贴到下方。" : "Copy the numeric api_id and 32-char api_hash into the fields below.")
                            }
                            .padding(.top, 2)

                            Button {
                                model.openExternalURL("https://my.telegram.org/apps")
                            } label: {
                                HStack(spacing: 6) {
                                    Image(systemName: "arrow.up.right.square")
                                        .font(.system(size: 11))
                                    Text(isZh ? "直达 my.telegram.org/apps 创建页面" : "Open my.telegram.org/apps directly")
                                }
                            }
                            .buttonStyle(LinearGhostButtonStyle(compact: true))
                            .padding(.top, 2)
                        }
                    }
                    .padding(11)
                    .background(palette.elevated)
                    .clipShape(RoundedRectangle(cornerRadius: LGRadius.md, style: .continuous))
                    .overlay(
                        RoundedRectangle(cornerRadius: LGRadius.md, style: .continuous)
                            .strokeBorder(palette.border, lineWidth: hairline)
                    )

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
                        LinearTextField(
                            placeholder: isZh ? "例如 20401234（纯数字）" : "e.g. 20401234 (digits only)",
                            text: $model.tgApiIDInput,
                            font: .system(size: 12.5, design: .monospaced)
                        )
                        .padding(9)
                        .background(palette.secondaryControlFill)
                        .clipShape(RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous))
                        .overlay(
                            RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous)
                                .strokeBorder(palette.secondaryControlBorder, lineWidth: palette.isDark ? hairline : 1.0)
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
                        LinearSecureField(
                            placeholder: isZh ? "32 位字母数字组合" : "32-character hex string",
                            text: $model.tgApiHashInput,
                            font: .system(size: 12.5, design: .monospaced)
                        )
                        .padding(9)
                        .background(palette.secondaryControlFill)
                        .clipShape(RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous))
                        .overlay(
                            RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous)
                                .strokeBorder(palette.secondaryControlBorder, lineWidth: palette.isDark ? hairline : 1.0)
                        )
                    }

                    if let err = model.tgWizardError {
                        Text(err)
                            .font(.system(size: 11.5))
                            .foregroundStyle(palette.redText)
                    }
                }
                .padding(.horizontal, 20)
                .padding(.vertical, 14)
            }
            .frame(maxHeight: 400)

            LinearHairlineDivider()

            // Pinned Footer (Cancel & Primary Action ALWAYS visible)
            HStack(spacing: 8) {
                if model.telegramAPIConfigured {
                    Button {
                        model.startQRLogin(for: "telegram")
                    } label: {
                        HStack(spacing: 5) {
                            Image(systemName: "qrcode.viewfinder")
                            Text(isZh ? "已有凭据 · 直接扫码" : "Skip to QR Sign-In")
                        }
                    }
                    .buttonStyle(LinearSoftAccentButtonStyle(compact: true))
                }
                Spacer()
                Button(model.t(.cancelAction)) { model.dismissActiveSheet() }
                    .buttonStyle(LinearGhostButtonStyle())
                    .keyboardShortcut(.cancelAction)
                Button(isZh ? "保存并继续扫码" : "Save & Scan QR") {
                    Task { await model.saveTelegramWizardCredentials() }
                }
                .buttonStyle(LinearPrimaryButtonStyle())
                .disabled(!(apiIDValid && apiHashValid))
            }
            .padding(.horizontal, 20)
            .padding(.vertical, 12)
        }
        .frame(width: 500)
        .background(palette.surface)
        .onAppear {
            if model.telegramAPIConfigured {
                showGuideSteps = false
            }
        }
    }

    private func wizardStepPill(step: Int, title: String, done: Bool, active: Bool) -> some View {
        HStack(spacing: 5) {
            Image(systemName: done ? "checkmark.circle.fill" : "\(step).circle.fill")
                .font(.system(size: 11.5))
                .foregroundStyle(done ? palette.green : (active ? palette.accent : palette.textTertiary))
            Text(title)
                .font(.system(size: 11.5, weight: active || done ? .semibold : .medium))
                .foregroundStyle(done ? palette.greenText : (active ? palette.textPrimary : palette.textSecondary))
        }
        .padding(.horizontal, 8.5)
        .padding(.vertical, 4)
        .background(done ? palette.greenSoft : (active ? palette.accentSoft : palette.elevated))
        .clipShape(Capsule())
    }

    private func guideBullet(_ num: String, _ text: String) -> some View {
        HStack(alignment: .top, spacing: 6) {
            Text("\(num).")
                .font(.system(size: 11, weight: .semibold))
                .monospacedDigit()
                .foregroundStyle(palette.accentText)
                .frame(width: 14, alignment: .trailing)
            Text(text)
                .font(.system(size: 11.5))
                .foregroundStyle(palette.textSecondary)
                .fixedSize(horizontal: false, vertical: true)
        }
    }
}

// MARK: - U07: Interactive Google Drive 3-Step Guided Wizard Sheet (Direct Deep-Links + Auto-Scan + Explicit Browser Auth)

struct GDriveWizardSheetView: View {
    @Environment(\.lgPalette) private var palette
    @Environment(\.displayScale) private var displayScale
    @ObservedObject var model: AppModel
    @State private var isDropOver = false
    @State private var showCloudConsoleSteps = false

    private var hairline: CGFloat { 1.0 / max(1.0, displayScale) }
    private var isZh: Bool { model.lang.isChinese }

    private var isConnected: Bool {
        model.accounts.first(where: { $0.key == "gdrive" })?.state == .connected
    }

    private var hasValidClientJSON: Bool {
        isConnected || model.gdriveClientConfigured || model.gdriveJSONValid == true
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            // Pinned Header (close button ALWAYS visible even when Step 1 is expanded!)
            HStack(alignment: .top) {
                VStack(alignment: .leading, spacing: 2) {
                    Text(model.t(.gdriveWizardTitle))
                        .font(.system(size: 15, weight: .semibold))
                        .foregroundStyle(palette.textPrimary)
                    Text(isZh ? "仅访问 LinkGet 专属备份文件夹，全程三步完成" : "Only accesses its dedicated LinkGet folder — 3 clear steps")
                        .font(.system(size: 11.5))
                        .foregroundStyle(palette.textSecondary)
                }
                Spacer()
                LinearIconButton(symbol: "xmark") { model.dismissActiveSheet() }
            }
            .padding(.horizontal, 20)
            .padding(.vertical, 14)

            LinearHairlineDivider()

            // Scrollable Middle Body (never clips header or footer buttons!)
            ScrollView(.vertical, showsIndicators: true) {
                VStack(alignment: .leading, spacing: 12) {
                    // Clear 3-Step Status Bar
                    HStack(spacing: 6) {
                        stepBadge(num: 1, label: isZh ? "创建凭据" : "Create Client", done: hasValidClientJSON, active: !hasValidClientJSON)
                        Image(systemName: "chevron.right").font(.system(size: 9)).foregroundStyle(palette.textTertiary)
                        stepBadge(num: 2, label: isZh ? "导入 JSON" : "Import JSON", done: hasValidClientJSON, active: !hasValidClientJSON)
                        Image(systemName: "chevron.right").font(.system(size: 9)).foregroundStyle(palette.textTertiary)
                        stepBadge(num: 3, label: isZh ? "Google 授权" : "Sign In", done: isConnected, active: hasValidClientJSON && !isConnected)
                        Spacer()
                    }

                    // Step 1: Collapsible exact deep-link guide
                    VStack(alignment: .leading, spacing: 8) {
                        Button {
                            withAnimation(.easeOut(duration: 0.14)) { showCloudConsoleSteps.toggle() }
                        } label: {
                            HStack(spacing: 7) {
                                Image(systemName: hasValidClientJSON ? "checkmark.circle.fill" : "1.circle.fill")
                                    .font(.system(size: 12.5))
                                    .foregroundStyle(hasValidClientJSON ? palette.green : palette.accent)
                                Text(hasValidClientJSON
                                     ? (isZh ? "第 1 步：创建桌面端 OAuth 凭据（已完成，可展开查看）" : "Step 1: Create Desktop OAuth Client (Done)")
                                     : (isZh ? "第 1 步：按顺序点以下 3 个直达入口获取 JSON" : "Step 1: Open these 3 direct links in order"))
                                    .font(.system(size: 12, weight: .semibold))
                                    .foregroundStyle(palette.textPrimary)
                                Spacer()
                                Image(systemName: showCloudConsoleSteps ? "chevron.down" : "chevron.right")
                                    .font(.system(size: 9.5, weight: .semibold))
                                    .foregroundStyle(palette.textSecondary)
                            }
                            .contentShape(Rectangle())
                        }
                        .buttonStyle(.plain)

                        if showCloudConsoleSteps {
                            VStack(alignment: .leading, spacing: 7) {
                                deepLinkStepRow(
                                    badge: "①",
                                    title: isZh ? "启用 Google Drive API" : "Enable Google Drive API",
                                    hint: isZh ? "打开后点击蓝色的「启用 / Enable」按钮" : "Click the blue Enable button",
                                    buttonTitle: isZh ? "直达 API 页" : "Open API",
                                    url: "https://console.cloud.google.com/apis/library/drive.googleapis.com"
                                )
                                deepLinkStepRow(
                                    badge: "②",
                                    title: isZh ? "添加自己为测试用户" : "Add Yourself as Test User",
                                    hint: isZh ? "选「外部」→ 在「测试用户」加入你的 Gmail" : "Audience → External → add your Gmail to Test Users",
                                    buttonTitle: isZh ? "直达权限页" : "Consent",
                                    url: "https://console.cloud.google.com/apis/credentials/consent"
                                )
                                deepLinkStepRow(
                                    badge: "③",
                                    title: isZh ? "创建「桌面应用」并下载 JSON" : "Create \"Desktop app\" & Download JSON",
                                    hint: isZh ? "点顶部「+ 创建凭据」→「OAuth 客户端 ID」→ 选「桌面应用」→ 下载 JSON" : "+ Create Credentials → OAuth client ID → Desktop app → Download JSON",
                                    buttonTitle: isZh ? "直达凭据页" : "Credentials",
                                    url: "https://console.cloud.google.com/apis/credentials"
                                )
                            }
                            .padding(.top, 2)
                        }
                    }
                    .padding(11)
                    .background(palette.elevated)
                    .clipShape(RoundedRectangle(cornerRadius: LGRadius.md, style: .continuous))
                    .overlay(
                        RoundedRectangle(cornerRadius: LGRadius.md, style: .continuous)
                            .strokeBorder(palette.border, lineWidth: hairline)
                    )

                    // Step 2: Import JSON
                    VStack(alignment: .leading, spacing: 8) {
                        HStack(spacing: 7) {
                            Image(systemName: hasValidClientJSON ? "checkmark.circle.fill" : "2.circle.fill")
                                .font(.system(size: 12.5))
                                .foregroundStyle(hasValidClientJSON ? palette.green : palette.accent)
                            Text(isZh ? "第 2 步：导入下载好的 client_secret.json" : "Step 2: Import client_secret.json")
                                .font(.system(size: 12, weight: .semibold))
                                .foregroundStyle(palette.textPrimary)
                            Spacer()
                            if hasValidClientJSON {
                                Button(isZh ? "更换 JSON" : "Replace JSON") {
                                    model.chooseGDriveClientJSON()
                                }
                                .buttonStyle(LinearGhostButtonStyle(compact: true))
                            }
                        }

                        if hasValidClientJSON {
                            HStack(spacing: 8) {
                                Image(systemName: "checkmark.shield.fill")
                                    .foregroundStyle(palette.green)
                                Text(isZh ? "已保存有效的桌面端 OAuth JSON，可以直接进行第 3 步授权。" : "Valid Desktop OAuth JSON is saved. Proceed to Step 3 below.")
                                    .font(.system(size: 11.5))
                                    .foregroundStyle(palette.greenText)
                                Spacer()
                            }
                            .padding(10)
                            .background(palette.greenSoft)
                            .clipShape(RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous))
                        } else {
                            if let detected = model.gdriveDetectedDownloadsFile {
                                HStack(spacing: 8) {
                                    Image(systemName: "doc.text.fill")
                                        .foregroundStyle(palette.accentText)
                                    VStack(alignment: .leading, spacing: 1) {
                                        Text(isZh ? "在「下载」目录发现了你的凭据文件" : "Found OAuth JSON in ~/Downloads")
                                            .font(.system(size: 11.5, weight: .semibold))
                                            .foregroundStyle(palette.textPrimary)
                                        Text(detected.lastPathComponent)
                                            .font(.system(size: 10.5, design: .monospaced))
                                            .foregroundStyle(palette.textSecondary)
                                            .lineLimit(1)
                                            .truncationMode(.middle)
                                    }
                                    Spacer()
                                    Button(isZh ? "一键导入" : "Import Now") {
                                        model.validateAndLoadGDriveJSON(url: detected)
                                    }
                                    .buttonStyle(LinearPrimaryButtonStyle(compact: true))
                                }
                                .padding(10)
                                .background(palette.accentSoft)
                                .clipShape(RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous))
                                .overlay(
                                    RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous)
                                        .strokeBorder(palette.accent.opacity(0.32), lineWidth: hairline)
                                )
                            }

                            VStack(spacing: 7) {
                                Image(systemName: "doc.badge.plus")
                                    .font(.system(size: 20, weight: .light))
                                    .foregroundStyle(isDropOver ? palette.accentText : palette.textSecondary)
                                Text(model.t(.gdriveWizardDropClientJSON))
                                    .font(.system(size: 12, weight: .medium))
                                    .foregroundStyle(palette.textPrimary)
                                Button(model.t(.gdriveWizardSelectFile)) {
                                    model.chooseGDriveClientJSON()
                                }
                                .buttonStyle(LinearGhostButtonStyle(compact: true))
                            }
                            .frame(maxWidth: .infinity)
                            .padding(.vertical, 14)
                            .background(isDropOver ? palette.selectedCardFill : palette.surface)
                            .clipShape(RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous))
                            .overlay(
                                RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous)
                                    .strokeBorder(isDropOver ? palette.accentRing : palette.borderHover, style: StrokeStyle(lineWidth: hairline, dash: [5, 4]))
                            )
                            .onDrop(of: [UTType.fileURL], isTargeted: $isDropOver) { providers in
                                model.handleDrop(providers: providers)
                            }
                        }

                        if model.gdriveJSONValid == false {
                            HStack(spacing: 6) {
                                Image(systemName: "exclamationmark.triangle.fill")
                                    .foregroundStyle(palette.red)
                                Text(model.t(.gdriveWizardInvalidBadge))
                                    .font(.system(size: 11.5))
                                    .foregroundStyle(palette.redText)
                            }
                        }
                    }
                    .padding(11)
                    .background(palette.elevated)
                    .clipShape(RoundedRectangle(cornerRadius: LGRadius.md, style: .continuous))
                    .overlay(
                        RoundedRectangle(cornerRadius: LGRadius.md, style: .continuous)
                            .strokeBorder(palette.border, lineWidth: hairline)
                    )

                    // Step 3: Explicit Browser OAuth Authorization
                    VStack(alignment: .leading, spacing: 8) {
                        HStack(spacing: 7) {
                            Image(systemName: isConnected ? "checkmark.circle.fill" : "3.circle.fill")
                                .font(.system(size: 12.5))
                                .foregroundStyle(isConnected ? palette.green : (hasValidClientJSON ? palette.accent : palette.textTertiary))
                            Text(isZh ? "第 3 步：在浏览器授权 Google 账号" : "Step 3: Authorize with Google in Browser")
                                .font(.system(size: 12, weight: .semibold))
                                .foregroundStyle(palette.textPrimary)
                            Spacer()
                        }

                        if isConnected {
                            HStack(spacing: 8) {
                                Image(systemName: "checkmark.circle.fill")
                                    .foregroundStyle(palette.green)
                                Text(isZh ? "Google Drive 已连接！现在可以一键备份媒体与记录。" : "Google Drive is connected and ready for backup.")
                                    .font(.system(size: 11.5, weight: .medium))
                                    .foregroundStyle(palette.greenText)
                                Spacer()
                            }
                        } else if model.gdriveAuthInProgress {
                            HStack(spacing: 10) {
                                ProgressView().controlSize(.small)
                                Text(isZh ? "浏览器授权已启动，请在 Google 页面点击「允许」…" : "Waiting for browser approval — click Allow in Google…")
                                    .font(.system(size: 11.5))
                                    .foregroundStyle(palette.textSecondary)
                                Spacer()
                                Button(model.t(.cancelAction)) {
                                    model.cancelGDriveBrowserAuth()
                                }
                                .buttonStyle(LinearGhostButtonStyle(compact: true))
                            }
                        } else {
                            Text(hasValidClientJSON
                                 ? (isZh ? "点击下方按钮将自动打开浏览器，登录你的 Google 账号并点「允许」即完成全部配置。" : "Click below to open Google in your browser, click Allow, and setup will finish automatically.")
                                 : (isZh ? "完成第 2 步导入 JSON 后，即可在此一键打开 Google 授权。" : "Import your client_secret.json in Step 2 first to unlock Sign in with Google."))
                                .font(.system(size: 11.5))
                                .foregroundStyle(palette.textSecondary)
                        }

                        if let err = model.gdriveAuthError {
                            Text(err)
                                .font(.system(size: 11.5))
                                .foregroundStyle(palette.redText)
                                .fixedSize(horizontal: false, vertical: true)
                        }
                    }
                    .padding(11)
                    .background(isConnected ? palette.greenSoft : palette.elevated)
                    .clipShape(RoundedRectangle(cornerRadius: LGRadius.md, style: .continuous))
                    .overlay(
                        RoundedRectangle(cornerRadius: LGRadius.md, style: .continuous)
                            .strokeBorder(isConnected ? palette.green.opacity(0.35) : (hasValidClientJSON ? palette.accent.opacity(0.35) : palette.border), lineWidth: hairline)
                    )
                }
                .padding(.horizontal, 20)
                .padding(.vertical, 14)
            }
            .frame(maxHeight: 410)

            LinearHairlineDivider()

            // Pinned Footer (Close & Sign in with Google ALWAYS visible!)
            HStack {
                Text(model.t(.gdriveWizardScopeNote))
                    .font(.system(size: 10.5))
                    .foregroundStyle(palette.textTertiary)
                    .lineLimit(1)
                Spacer()
                if isConnected {
                    Button(model.t(.doneAction)) { model.dismissActiveSheet() }
                        .buttonStyle(LinearPrimaryButtonStyle())
                        .keyboardShortcut(.defaultAction)
                } else {
                    Button(model.t(.closeAction)) { model.dismissActiveSheet() }
                        .buttonStyle(LinearGhostButtonStyle())
                        .keyboardShortcut(.cancelAction)

                    Button {
                        model.startGDriveBrowserAuth()
                    } label: {
                        HStack(spacing: 6) {
                            Image(systemName: "arrow.up.right.square")
                                .font(.system(size: 11.5))
                            Text(model.gdriveAuthInProgress
                                 ? (isZh ? "等待授权中…" : "Authorizing…")
                                 : (isZh ? "前往浏览器完成授权" : "Sign in with Google"))
                        }
                    }
                    .buttonStyle(LinearPrimaryButtonStyle())
                    .disabled(!hasValidClientJSON || model.gdriveAuthInProgress)
                }
            }
            .padding(.horizontal, 20)
            .padding(.vertical, 12)
        }
        .frame(width: 520)
        .background(palette.surface)
        .onAppear {
            model.scanDownloadsForGDriveClientJSON()
            showCloudConsoleSteps = !hasValidClientJSON
        }
    }

    private func stepBadge(num: Int, label: String, done: Bool, active: Bool) -> some View {
        HStack(spacing: 4) {
            Image(systemName: done ? "checkmark.circle.fill" : "\(num).circle.fill")
                .font(.system(size: 11))
                .foregroundStyle(done ? palette.green : (active ? palette.accent : palette.textTertiary))
            Text(label)
                .font(.system(size: 11, weight: active || done ? .semibold : .medium))
                .foregroundStyle(done ? palette.greenText : (active ? palette.textPrimary : palette.textSecondary))
                .lineLimit(1)
        }
        .padding(.horizontal, 8)
        .padding(.vertical, 3.5)
        .background(done ? palette.greenSoft : (active ? palette.accentSoft : palette.elevated))
        .clipShape(Capsule())
    }

    private func deepLinkStepRow(badge: String, title: String, hint: String, buttonTitle: String, url: String) -> some View {
        HStack(alignment: .center, spacing: 8) {
            Text(badge)
                .font(.system(size: 12, weight: .semibold))
                .foregroundStyle(palette.accentText)
            VStack(alignment: .leading, spacing: 1) {
                Text(title)
                    .font(.system(size: 11.5, weight: .medium))
                    .foregroundStyle(palette.textPrimary)
                Text(hint)
                    .font(.system(size: 10.5))
                    .foregroundStyle(palette.textSecondary)
                    .lineLimit(2)
            }
            Spacer(minLength: 6)
            Button {
                model.openExternalURL(url)
            } label: {
                HStack(spacing: 4) {
                    Text(buttonTitle)
                    Image(systemName: "arrow.up.right")
                        .font(.system(size: 9.5))
                }
            }
            .buttonStyle(LinearGhostButtonStyle(compact: true))
            .fixedSize(horizontal: true, vertical: false)
        }
        .padding(8)
        .background(palette.surface)
        .clipShape(RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous))
        .overlay(
            RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous)
                .strokeBorder(palette.border, lineWidth: hairline)
        )
    }
}
