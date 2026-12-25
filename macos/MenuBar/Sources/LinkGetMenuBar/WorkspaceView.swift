import LinkGetMenuBarCore
import SwiftUI

/// Main window: one input for saving and searching, the library below it, settings behind the gear.
struct WorkspaceView: View {
    @ObservedObject private var systemAppearance = SystemAppearanceMonitor.shared
    @Environment(\.isGlass) private var glass
    @ObservedObject var model: AppModel
    var forcedPalette: LinkGetPalette?
    @FocusState private var inputFocused: Bool

    private var solid: LinkGetPalette {
        forcedPalette ?? LinkGetPalette.resolve(model.state.settings.theme, systemIsDark: systemAppearance.isDark)
    }
    private var palette: LinkGetPalette { glass ? solid.onGlass : solid }
    private var showsSettings: Bool { model.showsSettings }

    var body: some View {
        ZStack {
            VStack(spacing: 0) {
                HStack(spacing: 10) {
                    // Room for the window buttons.
                    Color.clear.frame(width: 70, height: 42)
                    if showsSettings { settingsHeader } else { homeHeader }
                }
                .padding(.horizontal, 14).padding(.top, 5)
                if showsSettings { SettingsView(model: model) } else { HomeView(model: model) }
            }
            .disabled(model.isOnboardingVisible)

            Group {
                if model.isCommandPaletteOpen { CommandPaletteOverlay(model: model).transition(.opacity) }
                if model.isOnboardingVisible { OnboardingOverlay(model: model).transition(.opacity) }
            }
            // See-through cards on top of other text cannot be read.
            .environment(\.lgPalette, solid)
            .environment(\.isGlass, false)
        }
        .overlay(alignment: .bottom) { Toast(model: model).animation(.easeOut(duration: 0.16), value: model.statusBanner) }
        .frame(minWidth: 680, maxWidth: .infinity, minHeight: 480, maxHeight: .infinity)
        .background { if glass { solid.glassBase } else { solid.canvas } }
        .ignoresSafeArea()
        .onDrop(of: [.fileURL, .url, .plainText], isTargeted: $model.isDropTargeted) { model.handleDrop(providers: $0) }
        .sheet(item: $model.activeSheet, onDismiss: model.dismissActiveSheet) { sheet in
            Group {
                switch sheet {
                case .qrLogin:
                    if let session = model.qrSession {
                        QRLoginSheetView(session: session, lang: model.lang,
                                         onRefresh: { model.startQRLogin(for: session.platformKey) },
                                         onClose: { model.dismissActiveSheet() })
                    }
                case .telegramWizard: TelegramWizardSheetView(model: model)
                case .gdriveWizard: GDriveWizardSheetView(model: model)
                case .syncPassphrase: SyncPassphraseSheetView(model: model)
                }
            }
            .environment(\.lgPalette, solid)
            .environment(\.isGlass, false)
            .preferredColorScheme(solid.isDark ? .dark : .light)
        }
        .background { shortcuts }
        .background(WindowAppearanceSync(theme: forcedPalette == nil ? model.state.settings.theme : (solid.isDark ? .dark : .light)))
        .environment(\.lgPalette, palette)
        .preferredColorScheme(forcedPalette != nil ? (solid.isDark ? .dark : .light) : (model.state.settings.theme == .system ? nil : (solid.isDark ? .dark : .light)))
        .onAppear { focusInput() }
        .onChange(of: model.inputFocusRequest) { _ in focusInput() }
    }

    private func focusInput() {
        guard !model.isHeadlessCapture, !showsSettings, !model.isOnboardingVisible else { return }
        DispatchQueue.main.async { inputFocused = true }
    }

    private var homeHeader: some View {
        Group {
            LinkInput(model: model, focused: $inputFocused, inWindow: true) {
                if model.isSearching {
                    Task {
                        await model.refreshHistory(search: true)
                        guard model.isSearching, let first = model.filteredLibraryEntries.first else { return }
                        model.selectedHistoryID = first.id
                        inputFocused = false // Arrow keys now move through the results.
                    }
                } else if model.canStartQuickSave, !model.isInboxBusy {
                    if model.inboxPicker != nil { model.inspectPicker() } else { model.startQuickSave() }
                }
            }
            GlassIconButton(symbol: "gearshape", label: model.t(.navSettings), size: 42,
                            showsDot: model.accounts.contains { $0.state == .expired } || model.hasVersionAttention) {
                model.show(model.accounts.contains { $0.state == .expired } ? .accounts : .settings)
            }
        }
    }

    private var settingsHeader: some View {
        Group {
            GlassIconButton(symbol: "chevron.left", label: model.tr("返回", "Back"), size: 42) { model.show(.inbox) }
                .keyboardShortcut("[", modifiers: .command)
            Text(model.t(.navSettings)).font(.system(size: 16, weight: .semibold)).foregroundStyle(palette.textPrimary)
                .padding(.leading, 4)
            Spacer()
        }
    }

    private var shortcuts: some View {
        Group {
            Button("") {
                withAnimation(.easeOut(duration: 0.14)) {
                    model.commandPaletteQuery = ""
                    model.isCommandPaletteOpen.toggle()
                }
            }.keyboardShortcut("k")
            Button("") { model.show(.inbox) }.keyboardShortcut("f")
            Button("") { model.show(.settings) }.keyboardShortcut(",")
            // While typing, the field handles Esc itself, so an input method can use it first.
            if !inputFocused, !showsSettings, !model.urlInput.isEmpty || model.selectedHistoryID != nil,
               !model.isCommandPaletteOpen, model.activeSheet == nil {
                Button("") {
                    if model.selectedHistoryID != nil { model.selectedHistoryID = nil } else { model.urlInput = ""; inputFocused = true }
                }.keyboardShortcut(.escape, modifiers: [])
            }
        }
        .opacity(0).frame(width: 0, height: 0).accessibilityHidden(true)
    }
}
