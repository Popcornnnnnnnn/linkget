import LinkGetMenuBarCore
import SwiftUI

/// Form 2 — Ice-Grade Native macOS Workspace Window (`980 × 680`, real `.sidebar` vibrancy + sticky titlebar)
struct WorkspaceView: View {
    @ObservedObject private var systemAppearance = SystemAppearanceMonitor.shared
    @ObservedObject var model: AppModel
    var forcedPalette: LinkGetPalette? = nil
    @State private var hoveredSection: WorkspaceSection? = nil

    private var palette: LinkGetPalette {
        forcedPalette ?? LinkGetPalette.resolve(model.state.settings.theme, systemIsDark: systemAppearance.isDark)
    }

    private var useLiveVibrancy: Bool { forcedPalette == nil && !model.isHeadlessCapture }

    var body: some View {
        ZStack {
            HStack(spacing: 0) {
                sidebar
                    .frame(width: 178)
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
                    .background(palette.canvas)
                    .ignoresSafeArea()

                VStack(spacing: 0) {
                    // Ice-style sticky 50pt macOS titlebar (calm typography, no rainbow icon tile)
                    HStack(spacing: 8) {
                        Text(model.workspaceSection.title(lang: model.lang))
                            .font(.system(size: 14, weight: .semibold))
                            .foregroundStyle(palette.textPrimary)
                            .lineLimit(1)

                        Spacer()
                        if model.workspaceSection == .library {
                            LibraryToolbar(model: model)
                        } else if model.workspaceSection == .settings {
                            Picker(model.t(.navSettings), selection: $model.showMCP) {
                                Text(model.t(.general)).tag(false)
                                Text(model.t(.navMCP)).tag(true)
                            }.labelsHidden().pickerStyle(.segmented).fixedSize()
                            Spacer()
                        }

                        if model.workspaceSection != .library {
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
                            .accessibilityLabel(model.t(.commandPalette))
                            .help(model.t(.commandPalette))
                        }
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
            // Global Workspace Keyboard Shortcuts (⌘K + ⌘1–⌘4)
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
                Button("") { model.workspaceSection = .accounts }.keyboardShortcut("3", modifiers: .command)
                Button("") { model.showMCP = false; model.workspaceSection = .settings }.keyboardShortcut("4", modifiers: .command)
            }
            .opacity(0)
            .frame(width: 0, height: 0)
        }
        .background(WindowAppearanceSync(theme: forcedPalette == nil ? model.state.settings.theme : (palette.isDark ? .dark : .light)))
        .environment(\.lgPalette, palette)
        .preferredColorScheme(forcedPalette != nil ? (palette.isDark ? .dark : .light) : (model.state.settings.theme == .system ? nil : (palette.isDark ? .dark : .light)))
    }

    // MARK: - Sidebar

    private var sidebar: some View {
        VStack(alignment: .leading, spacing: 0) {
            VStack(spacing: 2) {
                ForEach(WorkspaceSection.allCases.dropLast()) { section in
                    sidebarItem(section)
                }
            }
            .padding(.horizontal, 10)
            .padding(.top, 48)

            Spacer()
            sidebarItem(.settings)
                .padding(.horizontal, 10)
                .padding(.bottom, 14)

            if model.cliLoadState == .checking || model.cliLoadState == .failed || (model.cliLoadState == .ready && model.resolvedCLIPath == nil) {

                LinearHairlineDivider()

                // Quiet native status footer (clicking jumps straight to Environment Doctor)
                Button {
                    model.showMCP = false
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
                if section == .settings { model.showMCP = false }
                model.workspaceSection = section
            }
        } label: {
            HStack(spacing: 9) {
                Image(systemName: section.symbolName)
                    .font(.system(size: 13.5, weight: active ? .semibold : .regular))
                    .foregroundStyle(active ? palette.accent : palette.textSecondary)
                    .frame(width: 18, alignment: .center)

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
        case .accounts:
            AccountsView(model: model)
        case .settings:
            if model.showMCP { MCPHubView(model: model) } else { SettingsDoctorView(model: model) }
        }
    }
}
