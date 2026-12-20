import LinkGetMenuBarCore
import SwiftUI

/// Form 2 — On-Demand Floating Linear Workspace Window (`940 × 640`, ultra-thin `208px` sidebar)
struct WorkspaceView: View {
    @Environment(\.colorScheme) private var systemScheme
    @ObservedObject var model: AppModel
    var forcedPalette: LinkGetPalette? = nil

    private var palette: LinkGetPalette {
        forcedPalette ?? LinkGetPalette.resolve(model.state.settings.theme, systemScheme: systemScheme)
    }

    var body: some View {
        ZStack {
            HStack(spacing: 0) {
                sidebar
                    .frame(width: 208)
                    .background(palette.sidebar)

                LinearHairlineDivider(vertical: true)

                mainDetail
                    .frame(maxWidth: .infinity, maxHeight: .infinity)
                    .background(palette.canvas)
            }

            if model.isCommandPaletteOpen {
                CommandPaletteOverlay(model: model)
                    .transition(.opacity)
            }

            if model.isOnboardingVisible {
                OnboardingOverlay(model: model)
                    .transition(.opacity)
            }
        }
        .frame(minWidth: 860, minHeight: 580)
        .background(palette.canvas)
        .sheet(item: $model.activeSheet) { sheet in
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
            // Global Workspace Keyboard Shortcuts
            Group {
                Button("") {
                    withAnimation(.easeOut(duration: 0.14)) {
                        model.commandPaletteQuery = ""
                        model.isCommandPaletteOpen.toggle()
                    }
                }
                .keyboardShortcut("k", modifiers: .command)
            }
            .opacity(0)
            .frame(width: 0, height: 0)
        }
        .environment(\.lgPalette, palette)
        .preferredColorScheme(palette.isDark ? .dark : .light)
    }

    // MARK: - Ultra-Thin 208px Linear Sidebar

    private var sidebar: some View {
        VStack(alignment: .leading, spacing: 0) {
            // Window traffic-light top padding + brand lockup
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
            .padding(.top, 36)
            .padding(.bottom, 14)

            VStack(spacing: 3) {
                ForEach(WorkspaceSection.allCases) { section in
                    sidebarItem(section)
                }
            }
            .padding(.horizontal, 10)

            Spacer()

            LinearHairlineDivider()

            // Compact footer status
            VStack(alignment: .leading, spacing: 6) {
                HStack(spacing: 6) {
                    Circle()
                        .fill(model.resolvedCLIPath != nil ? palette.green : palette.amber)
                        .frame(width: 6, height: 6)
                    Text(model.resolvedCLIPath != nil
                         ? (model.lang.isChinese ? "CLI 就绪" : "CLI Ready")
                         : (model.lang.isChinese ? "未找到 CLI" : "CLI Missing"))
                        .font(.system(size: 10.5, weight: .medium))
                        .foregroundStyle(palette.textMuted)
                    Spacer()
                    LinearKeyCap(label: model.state.settings.hotkey.displayLabel)
                }
            }
            .padding(.horizontal, 14)
            .padding(.vertical, 12)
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
                    .foregroundStyle(active ? palette.accent : palette.textMuted)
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
                        .foregroundStyle(palette.accent)
                        .padding(.horizontal, 6)
                        .padding(.vertical, 1.5)
                        .background(palette.accentSoft)
                        .clipShape(Capsule())
                }
            }
            .padding(.horizontal, 10)
            .padding(.vertical, 7)
            .background(active ? palette.sidebarActiveFill : Color.clear)
            .clipShape(RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous))
            .overlay(
                RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous)
                    .stroke(active ? palette.border : Color.clear, lineWidth: 1)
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
