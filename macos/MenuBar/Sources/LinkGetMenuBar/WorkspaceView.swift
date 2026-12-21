import LinkGetMenuBarCore
import SwiftUI

/// Form 2 — Ice-Grade Native macOS Workspace Window (`980 × 680`, real `.sidebar` vibrancy + sticky titlebar)
struct WorkspaceView: View {
    @Environment(\.displayScale) private var displayScale
    @ObservedObject private var systemAppearance = SystemAppearanceMonitor.shared
    @ObservedObject var model: AppModel
    var forcedPalette: LinkGetPalette? = nil
    @State private var hoveredSection: WorkspaceSection? = nil

    private var palette: LinkGetPalette {
        forcedPalette ?? LinkGetPalette.resolve(model.state.settings.theme, systemIsDark: systemAppearance.isDark)
    }

    private var hairline: CGFloat { 1.0 / max(1.0, displayScale) }
    private var useLiveVibrancy: Bool { forcedPalette == nil && !model.isHeadlessCapture }

    var body: some View {
        ZStack {
            HStack(spacing: 0) {
                sidebar
                    .frame(width: 212)
                    .background {
                        if useLiveVibrancy {
                            VisualEffectBlur(material: .sidebar, blendingMode: .behindWindow)
                                .ignoresSafeArea()
                        } else {
                            palette.sidebar
                                .ignoresSafeArea()
                        }
                    }

                LinearHairlineDivider(vertical: true)
                    .ignoresSafeArea()

                VStack(spacing: 0) {
                    // Ice-style sticky 50pt macOS titlebar with colorful section badge
                    HStack(spacing: 10) {
                        MacIconTile(
                            symbol: model.workspaceSection.symbolName,
                            color: StatsBrandColors.forSection(model.workspaceSection),
                            size: 22,
                            iconScale: 0.50
                        )
                        Text(model.workspaceSection.title(lang: model.lang))
                            .font(.system(size: 14, weight: .semibold))
                            .foregroundStyle(palette.textPrimary)
                            .lineLimit(1)

                        Spacer()

                        Button {
                            withAnimation(.easeOut(duration: 0.14)) {
                                model.commandPaletteQuery = ""
                                model.isCommandPaletteOpen = true
                            }
                        } label: {
                            HStack(spacing: 4) {
                                Image(systemName: "magnifyingglass")
                                    .font(.system(size: 10.5, weight: .medium))
                                Text("⌘K")
                                    .font(.system(size: 10.5, weight: .medium))
                                    .monospacedDigit()
                            }
                            .foregroundStyle(palette.textSecondary)
                            .padding(.horizontal, 8)
                            .padding(.vertical, 4)
                            .background(palette.elevated.opacity(0.85))
                            .clipShape(RoundedRectangle(cornerRadius: 6, style: .continuous))
                        }
                        .buttonStyle(.plain)
                        .help(model.t(.commandPalette))
                    }
                    .padding(.horizontal, 22)
                    .frame(height: 50)
                    .background(
                        palette.surface.opacity(palette.isDark ? 0.65 : 0.80)
                            .ignoresSafeArea(edges: .top)
                    )

                    LinearHairlineDivider()

                    mainDetail
                        .frame(maxWidth: .infinity, maxHeight: .infinity)
                        .clipped()
                }
                .background(palette.canvas.ignoresSafeArea())
            }
            .ignoresSafeArea(.container, edges: .top)

            if model.isCommandPaletteOpen {
                CommandPaletteOverlay(model: model)
                    .transition(.opacity)
            }

            if model.isOnboardingVisible {
                OnboardingOverlay(model: model)
                    .transition(.opacity)
            }
        }
        .frame(minWidth: 920, idealWidth: 980, minHeight: 620, idealHeight: 680)
        .background(Color.clear)
        .sheet(item: $model.activeSheet, onDismiss: {
            model.dismissActiveSheet()
        }) { sheet in
            Group {
                switch sheet {
                case .qrLogin:
                    if let session = model.qrSession {
                        QRLoginSheetView(
                            session: session,
                            lang: model.lang,
                            onRefresh: { model.startQRLogin(for: session.platformKey) },
                            onClose: { model.dismissActiveSheet() }
                        )
                    }
                case .telegramWizard:
                    TelegramWizardSheetView(model: model)
                case .gdriveWizard:
                    GDriveWizardSheetView(model: model)
                }
            }
            .environment(\.lgPalette, palette)
            .preferredColorScheme(palette.isDark ? .dark : .light)
        }
        .background {
            // Global Workspace Keyboard Shortcuts (⌘K + ⌘1–⌘6)
            Group {
                Button("") {
                    withAnimation(.easeOut(duration: 0.14)) {
                        model.commandPaletteQuery = ""
                        model.isCommandPaletteOpen.toggle()
                    }
                }
                .keyboardShortcut("k", modifiers: .command)

                Button("") { model.workspaceSection = .inbox }.keyboardShortcut("1", modifiers: .command)
                Button("") { model.workspaceSection = .library }.keyboardShortcut("2", modifiers: .command)
                Button("") { model.workspaceSection = .cloud }.keyboardShortcut("3", modifiers: .command)
                Button("") { model.workspaceSection = .accounts }.keyboardShortcut("4", modifiers: .command)
                Button("") { model.workspaceSection = .mcp }.keyboardShortcut("5", modifiers: .command)
                Button("") { model.workspaceSection = .settings }.keyboardShortcut("6", modifiers: .command)
            }
            .opacity(0)
            .frame(width: 0, height: 0)
        }
        .background(WindowAppearanceSync(theme: forcedPalette == nil ? model.state.settings.theme : (palette.isDark ? .dark : .light)))
        .environment(\.lgPalette, palette)
        .preferredColorScheme(forcedPalette != nil ? (palette.isDark ? .dark : .light) : (model.state.settings.theme == .system ? nil : (palette.isDark ? .dark : .light)))
    }

    // MARK: - Ice-Style Native Frosted Glass Sidebar (212pt)

    private var sidebar: some View {
        VStack(alignment: .leading, spacing: 0) {
            // Ice-style bold wordmark cleanly positioned below macOS traffic lights
            HStack(spacing: 9) {
                LinkGetLogoGlyph(size: 22)
                Text(model.t(.appName))
                    .font(.system(size: 18, weight: .bold))
                    .foregroundStyle(palette.textPrimary)
                Spacer()
            }
            .padding(.horizontal, 16)
            .padding(.top, 38)
            .padding(.bottom, 16)

            VStack(spacing: 2) {
                ForEach(WorkspaceSection.allCases) { section in
                    sidebarItem(section)
                }
            }
            .padding(.horizontal, 10)

            Spacer()

            LinearHairlineDivider()

            // Quiet native status footer (clicking jumps straight to Environment Doctor)
            Button {
                model.workspaceSection = .settings
                if model.cliLoadState != .ready {
                    Task { await model.runDoctor() }
                }
            } label: {
                HStack(spacing: 7) {
                    Circle()
                        .fill(engineDotColor)
                        .frame(width: 6.5, height: 6.5)
                    Text(engineStatusLabel)
                        .font(.system(size: 11.5, weight: .medium))
                        .foregroundStyle(model.cliLoadState == .failed ? palette.amberText : palette.textSecondary)
                        .lineLimit(1)
                    Spacer()
                }
                .padding(.horizontal, 16)
                .padding(.vertical, 12)
                .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
        }
    }

    private var engineDotColor: Color {
        switch model.cliLoadState {
        case .ready:
            return model.resolvedCLIPath != nil ? palette.green : palette.amber
        case .checking:
            return palette.accent
        case .failed:
            return palette.amber
        case .unknown:
            return palette.textTertiary
        }
    }

    private var engineStatusLabel: String {
        switch model.cliLoadState {
        case .ready where model.resolvedCLIPath != nil:
            return model.t(.engineReady)
        case .checking:
            return model.t(.engineChecking)
        case .failed, .ready:
            return model.t(.engineMissing)
        case .unknown:
            return model.t(.doctorUnchecked)
        }
    }

    private func sidebarItem(_ section: WorkspaceSection) -> some View {
        let active = model.workspaceSection == section
        let hovered = hoveredSection == section && !active
        return Button {
            withAnimation(.easeOut(duration: 0.14)) {
                model.workspaceSection = section
            }
        } label: {
            HStack(spacing: 9) {
                MacIconTile(
                    symbol: section.symbolName,
                    color: StatsBrandColors.forSection(section),
                    size: 22,
                    iconScale: 0.50
                )
                .opacity(active ? 1.0 : 0.88)

                Text(section.title(lang: model.lang))
                    .font(.system(size: 13, weight: active ? .semibold : .regular))
                    .foregroundStyle(active ? palette.textPrimary : palette.textSecondary)
                    .lineLimit(1)

                Spacer()

                if section == .inbox && model.state.activeTaskCount > 0 {
                    Text("\(model.state.activeTaskCount)")
                        .font(.system(size: 10.5, weight: .semibold))
                        .monospacedDigit()
                        .foregroundStyle(palette.accentText)
                        .padding(.horizontal, 6.5)
                        .padding(.vertical, 1.5)
                        .background(Capsule().fill(palette.accentSoft))
                        .clipShape(Capsule())
                } else if section == .accounts {
                    let expiredCount = model.accounts.filter { $0.state == .expired }.count
                    if expiredCount > 0 {
                        HStack(spacing: 3) {
                            Image(systemName: "exclamationmark.triangle.fill")
                                .font(.system(size: 8.5))
                            Text("\(expiredCount)")
                                .font(.system(size: 10, weight: .semibold))
                                .monospacedDigit()
                        }
                        .foregroundStyle(palette.amberText)
                        .padding(.horizontal, 6)
                        .padding(.vertical, 1.5)
                        .background(Capsule().fill(palette.amberSoft))
                        .clipShape(Capsule())
                    }
                }
            }
            .padding(.horizontal, 10)
            .padding(.vertical, 7)
            .background(
                RoundedRectangle(cornerRadius: 7, style: .continuous)
                    .fill(active
                          ? palette.sidebarActiveFill
                          : (hovered ? (palette.isDark ? Color.white.opacity(0.05) : Color.black.opacity(0.04)) : Color.clear))
            )
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .onHover { hoveredSection = $0 ? section : (hoveredSection == section ? nil : hoveredSection) }
    }

    @ViewBuilder
    private var mainDetail: some View {
        switch model.workspaceSection {
        case .inbox:
            InboxQueueView(model: model)
        case .library:
            LibraryReaderView(model: model)
        case .cloud:
            CloudBtTgView(model: model)
        case .accounts:
            AccountsView(model: model)
        case .mcp:
            MCPHubView(model: model)
        case .settings:
            SettingsDoctorView(model: model)
        }
    }
}
