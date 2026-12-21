import LinkGetMenuBarCore
import SwiftUI

/// Form 2 — On-Demand Floating Linear Workspace Window (`940 × 640`, ultra-thin `208px` sidebar)
struct WorkspaceView: View {
    @Environment(\.displayScale) private var displayScale
    @ObservedObject private var systemAppearance = SystemAppearanceMonitor.shared
    @ObservedObject var model: AppModel
    var forcedPalette: LinkGetPalette? = nil

    private var palette: LinkGetPalette {
        forcedPalette ?? LinkGetPalette.resolve(model.state.settings.theme, systemIsDark: systemAppearance.isDark)
    }

    private var hairline: CGFloat { 1.0 / max(1.0, displayScale) }

    var body: some View {
        ZStack {
            HStack(spacing: 0) {
                sidebar
                    .frame(width: 208)
                    .background(palette.sidebar)

                LinearHairlineDivider(vertical: true)

                VStack(spacing: 0) {
                    // Clean macOS titlebar safe-area strip so scrolled content never collides with traffic lights
                    Color.clear
                        .frame(height: 24)
                    mainDetail
                        .frame(maxWidth: .infinity, maxHeight: .infinity)
                        .clipped()
                }
                .background(palette.canvas)
            }

            if model.isHeadlessCapture && model.isCommandPaletteOpen {
                CommandPaletteOverlay(model: model)
                    .transition(.opacity)
            }

            if model.isOnboardingVisible {
                OnboardingOverlay(model: model)
                    .transition(.opacity)
            }
        }
        .frame(minWidth: 920, idealWidth: 980, minHeight: 620, idealHeight: 680)
        .background(palette.canvas)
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

    // MARK: - Ultra-Thin 208px Linear Sidebar

    private var sidebar: some View {
        VStack(alignment: .leading, spacing: 0) {
            // Reserve 32pt top safe area for macOS window traffic lights
            HStack(spacing: 8) {
                LinkGetLogoGlyph(size: 20)
                Text(model.t(.appName))
                    .font(.system(size: 13.5, weight: .semibold))
                    .foregroundStyle(palette.textPrimary)
                Spacer()
                Button {
                    withAnimation(.easeOut(duration: 0.14)) {
                        model.commandPaletteQuery = ""
                        model.isCommandPaletteOpen = true
                    }
                } label: {
                    LinearKeyCap(label: "⌘K")
                }
                .buttonStyle(.plain)
                .help(model.t(.commandPalette))
            }
            .padding(.horizontal, 14)
            .padding(.top, 32)
            .padding(.bottom, 14)

            VStack(spacing: 3) {
                ForEach(WorkspaceSection.allCases) { section in
                    sidebarItem(section)
                }
            }
            .padding(.horizontal, 10)

            Spacer()

            LinearHairlineDivider()

            // Honest engine status footer (clicking jumps directly to Settings Doctor)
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
                        .font(.system(size: 11, weight: .medium))
                        .foregroundStyle(model.cliLoadState == .failed ? palette.amberText : palette.textSecondary)
                        .lineLimit(1)
                    Spacer()
                }
                .padding(.horizontal, 14)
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
        return Button {
            withAnimation(.easeOut(duration: 0.14)) {
                model.workspaceSection = section
            }
        } label: {
            HStack(spacing: 9) {
                Image(systemName: section.symbolName)
                    .font(.system(size: 12.5, weight: active ? .semibold : .regular))
                    .foregroundStyle(active ? palette.accentText : palette.textSecondary)
                    .frame(width: 18)

                Text(section.title(lang: model.lang))
                    .font(.system(size: 12.5, weight: active ? .semibold : .medium))
                    .foregroundStyle(active ? palette.textPrimary : palette.textSecondary)
                    .lineLimit(1)

                Spacer()

                if section == .inbox && model.state.activeTaskCount > 0 {
                    Text("\(model.state.activeTaskCount)")
                        .font(.system(size: 10, weight: .semibold))
                        .monospacedDigit()
                        .foregroundStyle(palette.accentText)
                        .padding(.horizontal, 6)
                        .padding(.vertical, 1.5)
                        .background(Capsule().fill(palette.accentSoft))
                        .clipShape(Capsule())
                }
            }
            .padding(.horizontal, 10)
            .padding(.vertical, 7)
            .background(active ? palette.sidebarActiveFill : Color.clear)
            .clipShape(RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous))
            .overlay(
                RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous)
                    .strokeBorder(active ? palette.border : Color.clear, lineWidth: hairline)
            )
        }
        .buttonStyle(.plain)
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
