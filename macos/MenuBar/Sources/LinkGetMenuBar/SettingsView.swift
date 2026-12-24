import LinkGetMenuBarCore
import SwiftUI

/// Accounts, defaults and tools on one page. Each group opens in place.
struct SettingsView: View {
    @Environment(\.lgPalette) private var palette
    @ObservedObject var model: AppModel
    @State private var open: Set<SettingsGroup> = [.accounts, .saving, .general]
    @State private var showsTools = false
    @FocusState private var focusedField: String?

    var body: some View {
        ScrollViewReader { scroll in
            ScrollView {
                VStack(alignment: .leading, spacing: 8) {
                    DiagnosisSlot(model: model)
                    group(.accounts, "person.crop.circle", model.t(.navAccounts), status: { accountStatus }) { accounts }
                    group(.saving, "square.and.arrow.down", model.tr("保存", "Saving"), status: { EmptyView() }) { saving }
                    group(.general, "gearshape", model.t(.general), status: { EmptyView() }) { general }
                    group(.ai, "sparkles", model.tr("AI 工具", "AI Tools"),
                          status: { Text(model.tr("让 Claude 等直接调用", "Use from Claude and others")).allowsHitTesting(false) }) { aiTools }
                    group(.doctor, "wrench.and.screwdriver", model.tr("运行检查", "Health Check"), status: { doctorStatus.allowsHitTesting(false) }) { doctor }
                    group(.help, "questionmark.circle", model.t(.helpCenterTitle), status: { EmptyView() }) { help }
                }
                .frame(maxWidth: 660)
                .padding(.horizontal, 14).padding(.top, 10).padding(.bottom, 24)
                .frame(maxWidth: .infinity)
            }
            .scrollIndicators(.never)
            .mask { ScrollEdgeFade() }
            .onAppear { jump(scroll) }
            .onChange(of: model.settingsJump) { _ in jump(scroll) }
        }
        .font(.system(size: 13)).foregroundStyle(palette.textPrimary)
        .toggleStyle(.switch).controlSize(.small).tint(palette.accent)
        .task { if !model.isHeadlessCapture { await model.refreshAccountsStatus(verify: true) } }
    }

    private func jump(_ scroll: ScrollViewProxy) {
        guard let group = model.settingsJump?.group else { return }
        open.insert(group)
        DispatchQueue.main.async { withAnimation(.easeOut(duration: 0.2)) { scroll.scrollTo(group, anchor: .top) } }
    }

    private func group<Status: View, Content: View>(
        _ id: SettingsGroup, _ symbol: String, _ title: String,
        @ViewBuilder status: () -> Status, @ViewBuilder content: () -> Content
    ) -> some View {
        let isOpen = open.contains(id)
        return VStack(spacing: 0) {
            GroupBar(symbol: symbol, title: title, expanded: isOpen, action: {
                withAnimation(.easeOut(duration: 0.16)) { if isOpen { open.remove(id) } else { open.insert(id) } }
            }, trailing: status)
            if isOpen { VStack(spacing: 0) { content() }.padding(.horizontal, 14).padding(.bottom, 8) }
        }
        .raised(18)
        .id(id)
    }

    private func row<Control: View>(_ symbol: String, _ title: String, @ViewBuilder control: () -> Control) -> some View {
        HStack(spacing: 11) {
            Image(systemName: symbol).frame(width: 20)
            Text(title).lineLimit(1)
            Spacer(minLength: 12)
            control()
        }.frame(minHeight: 34)
    }

    private func toggle(_ symbol: String, _ title: String, _ isOn: Binding<Bool>) -> some View {
        Toggle(isOn: isOn) { row(symbol, title) { EmptyView() } }.toggleStyle(RowSwitchStyle()).accessibilityLabel(title)
    }

    private func setting<Value>(_ path: WritableKeyPath<MenuBarSettings, Value>) -> Binding<Value> {
        Binding(get: { model.state.settings[keyPath: path] },
                set: { model.state.settings[keyPath: path] = $0; model.saveSettings() })
    }

    private func field(_ symbol: String, _ title: String, _ placeholder: String, _ path: WritableKeyPath<MenuBarSettings, String>) -> some View {
        row(symbol, title) {
            LinearTextField(placeholder: placeholder, text: setting(path), font: .system(size: 12.5))
                .focused($focusedField, equals: title)
                .padding(.horizontal, 11).frame(width: 260, height: 26)
                .background(palette.elevated, in: Capsule())
        }.rowTap { focusedField = title }
    }

    // MARK: - Accounts

    @ViewBuilder private var accountStatus: some View {
        let expired = model.accounts.filter { $0.state == .expired }.count
        if expired > 0 {
            Text(model.tr("\(expired) 个需要重新登录", "\(expired) to sign in again")).foregroundStyle(palette.amberText)
                .allowsHitTesting(false)
        }
        Button { Task { await model.refreshAccountsStatus(verify: true) } } label: {
            Image(systemName: "arrow.clockwise").font(.system(size: 12, weight: .medium))
        }.iconButton().help(model.t(.accountRefreshAll)).accessibilityLabel(model.t(.accountRefreshAll))
    }

    @ViewBuilder private var accounts: some View {
        if let banner = model.authActivityBanner {
            HStack(spacing: 11) {
                ProgressView().controlSize(.small).frame(width: 20)
                Text(banner).fixedSize(horizontal: false, vertical: true)
                Spacer(minLength: 0)
            }.padding(.vertical, 6)
        }
        // Problems first.
        ForEach(model.accounts.filter { $0.state == .expired } + model.accounts.filter { $0.state != .expired }) { account in
            accountRow(account)
                .help(account.detail(lang: model.lang))
        }
    }

    @ViewBuilder private func accountRow(_ account: PlatformAccountStatus) -> some View {
        let name = account.displayName(lang: model.lang)
        if account.authKind == .noLoginNeeded {
            row(account.symbolName, name) { Text(model.t(.accountNoSignInNeeded)).foregroundStyle(palette.textSecondary) }
        } else if account.state == .connected {
            MenuRow(symbol: account.symbolName, title: name,
                    value: [account.accountLabel, model.tr("已登录", "Signed In")].filter { !$0.isEmpty }.joined(separator: " · "), height: 34) {
                Button(model.t(.reloginAction)) { signIn(account) }
                Button(model.t(.disconnectAction), role: .destructive) { model.disconnectAccount(key: account.key) }
            }
        } else {
            Button { signIn(account) } label: {
                row(account.symbolName, name) {
                    switch account.state {
                    case .expired: Text(model.tr("登录已过期", "Session expired")).foregroundStyle(palette.amberText)
                    case .needsSetup where !account.accountLabel.isEmpty: Text(account.accountLabel).foregroundStyle(palette.textSecondary)
                    case .needsSetup: Text(model.t(.accountNeedsSetup)).foregroundStyle(palette.textSecondary)
                    default: Text(model.tr("未登录", "Not signed in")).foregroundStyle(palette.textSecondary)
                    }
                    Text(account.state == .expired ? model.t(.reloginAction) : signInLabel(account)).modifier(RowCapsule())
                }
            }.rowButton()
        }
    }

    private func signInLabel(_ account: PlatformAccountStatus) -> String {
        switch account.authKind {
        case .weixinZeroF12, .qrLogin: return model.tr("扫码登录", "Scan to Sign In")
        case .telegramDual: return model.telegramAPIConfigured ? model.tr("扫码登录", "Scan to Sign In") : model.tr("去配置", "Set Up")
        case .gdriveWizard: return model.gdriveClientConfigured ? model.tr("登录", "Sign In") : model.tr("去配置", "Set Up")
        case .accountSignIn, .noLoginNeeded: return model.tr("登录", "Sign In")
        }
    }

    private func signIn(_ account: PlatformAccountStatus) {
        switch account.authKind {
        case .weixinZeroF12: Task { await model.triggerWeixinZeroF12Login() }
        case .qrLogin: model.startQRLogin(for: account.key)
        case .accountSignIn: Task { await model.startPikPakAccountSignIn() }
        case .telegramDual:
            if model.telegramAPIConfigured { model.startQRLogin(for: "telegram") } else { model.activeSheet = .telegramWizard }
        case .gdriveWizard: model.activeSheet = .gdriveWizard
        case .noLoginNeeded: break
        }
    }

    // MARK: - Saving and general

    @ViewBuilder private var saving: some View {
        let folder = (model.state.settings.defaultFolderPath as NSString).lastPathComponent
        MenuRow(symbol: "photo", title: model.tr("默认存到", "Save To"),
                value: model.state.settings.defaultDestination == .photos ? model.t(.destPhotos)
                    : folder.isEmpty ? model.tr("下载文件夹", "Downloads") : folder, height: 34) { DestinationOptions(model: model) }
        MenuRow(symbol: "sparkles.tv", title: model.tr("默认画质", "Quality"),
                value: L10n.qualityLabel(model.state.settings.defaultQuality, lang: model.lang), height: 34) {
            Picker("", selection: Binding(get: { model.state.settings.defaultQuality }, set: {
                model.state.settings.defaultQuality = $0
                model.options.quality = $0
                model.saveSettings()
            })) {
                ForEach(VideoQuality.allCases) { Text(L10n.qualityLabel($0, lang: model.lang)).tag($0) }
            }.pickerStyle(.inline).labelsHidden()
        }
        toggle("doc.on.clipboard", model.t(.settingsClipboardWatch), setting(\.clipboardWatchEnabled))
        toggle("bell", model.t(.settingsNotifications), setting(\.notificationsEnabled))
        toggle("speaker.wave.2", model.t(.settingsCompletionSound), setting(\.completionSoundEnabled))
    }

    private func pickerRow<Value: Hashable>(_ symbol: String, _ title: String, _ selection: Binding<Value>,
                                            _ options: [(Value, String)]) -> some View {
        MenuRow(symbol: symbol, title: title, value: options.first { $0.0 == selection.wrappedValue }?.1 ?? "", height: 34) {
            Picker("", selection: selection) {
                ForEach(options, id: \.0) { Text($0.1).tag($0.0) }
            }.pickerStyle(.inline).labelsHidden()
        }
    }

    @ViewBuilder private var general: some View {
        pickerRow("globe", model.t(.settingsLanguage), setting(\.language),
                  [(.system, model.t(.langSystem)), (.zh, model.t(.langZh)), (.en, model.t(.langEn))])
        pickerRow("circle.lefthalf.filled", model.t(.settingsTheme), setting(\.theme),
                  [(.system, model.t(.themeSystem)), (.light, model.t(.themeLight)), (.dark, model.t(.themeDark))])
        toggle("power", model.t(.settingsLaunchAtLogin), Binding(get: { model.state.settings.launchAtLogin }, set: model.setLaunchAtLogin))
        pickerRow("command", model.t(.settingsGlobalHotkey), Binding<HotkeyConfig?>(
            get: { model.state.settings.hotkeyEnabled ? model.state.settings.hotkey : nil },
            set: {
                model.state.settings.hotkeyEnabled = $0 != nil
                if let hotkey = $0 { model.state.settings.hotkey = hotkey }
                model.saveSettings()
            }), HotkeyConfig.presets.map { (Optional($0), $0.displayLabel) } + [(nil, model.tr("关闭", "Off"))])
        field("network", model.t(.settingsProxy), model.tr("留空则跟随系统", "Empty follows the system"), \.proxyOverride)
    }

    // MARK: - AI tools

    @ViewBuilder private var aiTools: some View {
        let config = MCPToolCatalog.generateConfig(for: model.selectedMCPClient, binaryPath: model.effectiveMCPBinaryPath)
        let path = MCPToolCatalog.configPathHint(for: model.selectedMCPClient)
        pickerRow("app.connected.to.app.below.fill", model.tr("用在", "Use In"), $model.selectedMCPClient,
                  MCPClientTarget.allCases.map { ($0, $0.rawValue) })
        row("doc.text", model.tr("配置文件", "Config File")) {
            Text(path).foregroundStyle(palette.textSecondary).lineLimit(1).truncationMode(.middle).textSelection(.enabled)
        }
        Text(config).font(.system(size: 12, design: .monospaced)).foregroundStyle(palette.textSecondary).textSelection(.enabled)
            .frame(maxWidth: .infinity, alignment: .leading).padding(14)
            .background(palette.elevated, in: RoundedRectangle(cornerRadius: 14, style: .continuous))
            .padding(.vertical, 6)
        HStack {
            Button(model.tr(showsTools ? "收起工具列表" : "查看 \(MCPToolCatalog.tools.count) 个工具",
                            showsTools ? "Hide Tools" : "Show \(MCPToolCatalog.tools.count) Tools")) { showsTools.toggle() }
                .buttonStyle(RowButtonStyle())
            Spacer()
            Button(model.t(model.mcpCopiedFlash ? .mcpConfigCopied : .mcpCopyConfig)) { model.copyMCPConfig() }
                .buttonStyle(PrimaryButtonStyle())
        }.padding(.vertical, 4)
        if showsTools {
            ForEach(MCPToolCatalog.tools) { tool in
                HStack(alignment: .firstTextBaseline, spacing: 12) {
                    Text(tool.name).font(.system(size: 12, design: .monospaced)).frame(width: 150, alignment: .leading)
                    Text(tool.summary(lang: model.lang)).font(.system(size: 12.5)).foregroundStyle(palette.textSecondary)
                    Spacer(minLength: 0)
                    if tool.readOnly { Text(model.t(.readOnlyBadge)).font(.system(size: 11.5)).foregroundStyle(palette.textTertiary) }
                }.padding(.vertical, 5)
            }
        }
    }

    // MARK: - Health check

    @ViewBuilder private var doctorStatus: some View {
        if model.doctorLoadState == .checking || model.cliLoadState == .checking {
            Text(model.t(.doctorChecking))
        } else if model.cliLoadState == .failed || model.resolvedCLIPath == nil {
            Text(model.t(.doctorEngineMissing)).foregroundStyle(palette.amberText)
        } else if model.doctorLoadState == .ready, model.doctorStatus?.healthy == true {
            Text(model.tr("一切正常", "All good"))
        } else if model.doctorLoadState == .unknown {
            Text(model.t(.doctorUnchecked))
        } else {
            Text(model.t(.doctorNeedsAttention)).foregroundStyle(palette.amberText)
        }
    }

    @ViewBuilder private var doctor: some View {
        if model.resolvedCLIPath == nil {
            Text(model.t(.doctorEngineMissingHint)).foregroundStyle(palette.textSecondary)
                .fixedSize(horizontal: false, vertical: true).frame(maxWidth: .infinity, alignment: .leading).padding(.vertical, 6)
        }
        ForEach(model.doctorStatus?.checks ?? []) { check in
            HStack(spacing: 11) {
                Image(systemName: check.ok ? "checkmark" : "exclamationmark.triangle.fill").frame(width: 20)
                    .foregroundStyle(check.ok ? palette.textSecondary : palette.amber)
                Text(check.name)
                Spacer(minLength: 12)
                Text(check.detail).foregroundStyle(palette.textSecondary).lineLimit(1).truncationMode(.middle)
            }.frame(minHeight: 30).help(check.detail)
        }
        field("terminal", model.t(.settingsCLIPath), model.t(.settingsCLIPathPlaceholder), \.cliPathOverride)
        HStack(spacing: 8) {
            Button(model.t(.doctorBuildPanEngine)) { Task { await model.buildPanEngine() } }.buttonStyle(RowButtonStyle())
            Spacer()
            Button(model.t(.doctorRunCheck)) { Task { await model.runDoctor() } }.buttonStyle(RowButtonStyle())
                .disabled(model.doctorLoadState == .checking)
        }.padding(.vertical, 6)
    }

    // MARK: - Help

    @ViewBuilder private var help: some View {
        HStack(spacing: 8) {
            WorkspaceField(placeholder: model.t(.helpSearchPlaceholder), text: $model.helpSearchQuery, clearLabel: model.t(.clearAction))
            Button(model.t(.settingsReopenWelcome)) { model.reopenOnboarding() }.buttonStyle(RowButtonStyle())
        }.padding(.vertical, 6)
        ForEach(HelpCatalog.search(model.helpSearchQuery, lang: model.lang)) { topic in
            Button { model.copyToClipboard(topic.commandExample) } label: {
                HStack(spacing: 12) {
                    VStack(alignment: .leading, spacing: 3) {
                        Text(topic.title(lang: model.lang))
                        Text(topic.summary(lang: model.lang)).font(.system(size: 12)).foregroundStyle(palette.textSecondary)
                            .multilineTextAlignment(.leading).fixedSize(horizontal: false, vertical: true)
                    }
                    Spacer(minLength: 0)
                    Text(model.t(.diagnosisCopyCommand)).modifier(RowCapsule())
                }.padding(.vertical, 7)
            }.rowButton().help(topic.commandExample)
        }
    }
}
