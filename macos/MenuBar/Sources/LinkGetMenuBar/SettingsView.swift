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
                          status: { Text(model.tr("让 AI 帮你存链接", "Let your AI save links")).allowsHitTesting(false) }) { aiTools }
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
            Image(systemName: symbol).symbolRenderingMode(.monochrome).frame(width: 20)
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
        Text(model.tr("大多数公开链接不用登录，直接粘贴就能存。", "Most public links need no sign-in. Just paste them."))
            .foregroundStyle(palette.textSecondary).fixedSize(horizontal: false, vertical: true)
            .frame(maxWidth: .infinity, alignment: .leading).padding(.top, 2).padding(.bottom, 6)
        // Problems first, then what works, then what can be added.
        let rank = { (account: PlatformAccountStatus) in
            account.state == .expired ? 0 : account.authKind == .noLoginNeeded ? 2 : account.state == .connected ? 1
                : account.authKind == .browserSignIn ? 4 : 3
        }
        ForEach((0...3).flatMap { group in model.accounts.filter { rank($0) == group } }) { account in
            accountRow(account)
                .help(account.detail(lang: model.lang))
        }
        let others = model.accounts.filter { rank($0) == 4 }
        if !others.isEmpty {
            MenuRow(symbol: "plus.circle", title: model.tr("登录其他网站", "Sign In to Another Site"),
                    value: model.tr("Instagram、小红书等", "Instagram, X and more"), height: 34) {
                ForEach(others) { account in
                    Button(account.displayName(lang: model.lang)) { model.signIn(account) }
                }
            }
        }
    }

    @ViewBuilder private func accountRow(_ account: PlatformAccountStatus) -> some View {
        let name = account.displayName(lang: model.lang)
        if account.authKind == .noLoginNeeded {
            row(account.symbolName, name) {
                ReadyMark()
                // Keeps the check in line with the rows that have a menu.
                Image(systemName: "chevron.up.chevron.down").font(.system(size: 9, weight: .semibold)).hidden()
            }
            .accessibilityElement(children: .combine).accessibilityValue(model.t(.accountNoSignInNeeded))
        } else if account.state == .connected {
            MenuRow(symbol: account.symbolName, title: name,
                    value: [account.accountLabel, model.tr("已登录", "Signed In")].filter { !$0.isEmpty }.joined(separator: " · "), ready: true, height: 34) {
                // Details stay in here; the row itself only shows the check.
                let details = [account.accountLabel, checkText(account)].filter { !$0.isEmpty }
                ForEach(details, id: \.self) { Text($0) }
                if !details.isEmpty { Divider() }
                Button(model.t(.reloginAction)) { model.signIn(account) }
                Button(model.t(.disconnectAction), role: .destructive) { model.disconnectAccount(key: account.key) }
            }
        } else {
            Button { model.signIn(account) } label: {
                row(account.symbolName, name) {
                    switch account.state {
                    case .expired: Text(model.tr("登录已过期", "Session expired")).foregroundStyle(palette.amberText)
                    case .needsSetup where !account.accountLabel.isEmpty: Text(account.accountLabel).foregroundStyle(palette.textSecondary)
                    default: EmptyView() // The button says it.
                    }
                    Text(account.state == .expired ? model.t(.reloginAction) : signInLabel(account))
                        .modifier(RowCapsule(minWidth: model.lang.isChinese ? 76 : 114))
                }
            }.rowButton()
        }
    }

    private func checkText(_ account: PlatformAccountStatus) -> String {
        switch account.check {
        case .confirmed(let date):
            let style = Date.FormatStyle(date: Calendar.current.isDateInToday(date) ? .omitted : .abbreviated, time: .shortened)
                .locale(Locale(identifier: model.lang.isChinese ? "zh_CN" : "en_US"))
            return model.tr("网站已确认登录 · \(date.formatted(style))", "Confirmed by the site · \(date.formatted(style))")
        case .unconfirmed: return model.tr("这次没能向网站确认，显示的是上次的状态", "Could not confirm with the site. Showing the last known state")
        case nil: return ""
        }
    }

    private func signInLabel(_ account: PlatformAccountStatus) -> String {
        switch account.authKind {
        case .weixinZeroF12, .qrLogin: return model.tr("扫码登录", "Scan to Sign In")
        case .telegramDual: return model.telegramAPIConfigured ? model.tr("扫码登录", "Scan to Sign In") : model.tr("去配置", "Set Up")
        case .gdriveWizard: return model.gdriveClientConfigured ? model.tr("登录", "Sign In") : model.tr("去配置", "Set Up")
        case .accountSignIn, .browserSignIn, .noLoginNeeded: return model.tr("登录", "Sign In")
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
        Button { model.copyAgentPrompt() } label: {
            row("text.bubble", model.tr("发给你的 AI，它会自己装好", "Send this to your AI and it sets itself up")) {
                Text(model.agentPromptCopied ? model.tr("已复制", "Copied") : model.tr("复制 Prompt", "Copy Prompt")).modifier(RowCapsule())
            }
        }.rowButton()
        Button { showsTools.toggle() } label: {
            row("hammer", model.tr("它能做什么", "What It Can Do")) {
                Text(model.tr("\(MCPToolCatalog.tools.count) 个工具", "\(MCPToolCatalog.tools.count) tools")).foregroundStyle(palette.textSecondary)
                Image(systemName: showsTools ? "chevron.down" : "chevron.right").font(.system(size: 11, weight: .semibold)).frame(width: 12)
            }
        }.rowButton()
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
