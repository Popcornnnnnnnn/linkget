import LinkGetMenuBarCore
import SwiftUI

/// Accounts, defaults and tools on one page. Each group opens in place.
struct SettingsView: View {
    @Environment(\.lgPalette) private var palette
    @ObservedObject private var appUpdates = UpdateChecker.shared
    @ObservedObject var model: AppModel
    @State private var open: Set<SettingsGroup>
    @State private var showsTools = false
    @FocusState private var focusedField: String?

    init(model: AppModel, initialOpenGroups: Set<SettingsGroup> = [.accounts, .saving, .sync, .general, .updates]) {
        self.model = model
        _open = State(initialValue: initialOpenGroups)
    }

    var body: some View {
        ScrollViewReader { scroll in
            ScrollView {
                VStack(alignment: .leading, spacing: 8) {
                    DiagnosisSlot(model: model)
                    group(.accounts, "person.crop.circle", model.t(.navAccounts), status: { accountStatus }) { accounts }
                    group(.saving, "square.and.arrow.down", model.tr("保存", "Saving"), status: { EmptyView() }) { saving }
                    group(.sync, "icloud", model.tr("iCloud 云同步", "iCloud Sync"), status: { syncStatusBadge.allowsHitTesting(false) }) { cloudSync }
                    group(.general, "gearshape", model.t(.general), status: { EmptyView() }) { general }
                    group(.updates, "arrow.triangle.2.circlepath", model.tr("版本与更新", "Version & Updates"), status: { updateStatusBadge.allowsHitTesting(false) }) { updates }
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
        // No toggle style here: a menu item that inherits one is disabled.
        .controlSize(.small).tint(palette.accent)
        .task {
            guard !model.isHeadlessCapture else { return }
            async let acc: Void = model.refreshAccountsStatus(verify: true)
            async let sync: Void = model.refreshCloudSyncStatus()
            _ = await (acc, sync)
        }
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
        SignInActivity(model: model)
        Text(model.tr("大多数公开链接不用登录，直接粘贴就能存。", "Most public links need no sign-in. Just paste them."))
            .foregroundStyle(palette.textSecondary).fixedSize(horizontal: false, vertical: true)
            .frame(maxWidth: .infinity, alignment: .leading).padding(.top, 2).padding(.bottom, 6)
        let page = PlatformAccountStatus.accountsPage(model.accounts)
        ForEach(page.rows) { account in
            accountRow(account)
                .help(account.detail(lang: model.lang))
        }
        if !page.others.isEmpty {
            let names = page.others.prefix(2).map { $0.displayName(lang: model.lang) }
            MenuRow(symbol: "plus.circle", title: model.tr("登录其他网站", "Sign In to Another Site"),
                    value: model.tr(names.joined(separator: "、") + "等", names.joined(separator: ", ") + " and more"), height: 34) {
                ForEach(page.others) { account in
                    if account.authKind == .noLoginNeeded {
                        Text(account.displayName(lang: model.lang) + " · " + model.t(.accountNoSignInNeeded))
                    } else if offersOwnBrowser(account) {
                        Menu(account.displayName(lang: model.lang)) { signInChoices(account) }
                    } else {
                        Button(account.displayName(lang: model.lang)) { model.signIn(account) }
                    }
                }
            }
        }
    }

    @ViewBuilder private func accountRow(_ account: PlatformAccountStatus) -> some View {
        let name = account.displayName(lang: model.lang)
        if account.state == .connected {
            MenuRow(symbol: account.symbolName, title: name,
                    value: [account.accountLabel, model.tr("已登录", "Signed In")].filter { !$0.isEmpty }.joined(separator: " · "), ready: true, height: 34) {
                // Details stay in here; the row itself only shows the check.
                let details = [account.accountLabel, checkText(account)].filter { !$0.isEmpty }
                ForEach(details, id: \.self) { Text($0) }
                if !details.isEmpty { Divider() }
                if offersOwnBrowser(account) {
                    Menu(model.t(.reloginAction)) { signInChoices(account) }
                } else {
                    Button(model.t(.reloginAction)) { model.signIn(account) }
                }
                Button(model.t(.disconnectAction), role: .destructive) { model.disconnectAccount(key: account.key) }
            }
        } else if offersOwnBrowser(account) {
            Menu { signInChoices(account) } label: { signInRow(account).menuArea(outset: 8) }
                .menuButton(name, value: account.state == .expired ? model.tr("登录已过期", "Session expired") : signInLabel(account),
                            shape: RoundedRectangle(cornerRadius: 10, style: .continuous), outset: 8)
        } else {
            Button { model.signIn(account) } label: { signInRow(account) }.rowButton()
        }
    }

    private func signInRow(_ account: PlatformAccountStatus) -> some View {
        row(account.symbolName, account.displayName(lang: model.lang)) {
            switch account.state {
            case .expired: Text(model.tr("登录已过期", "Session expired")).foregroundStyle(palette.amberText)
            case .needsSetup where !account.accountLabel.isEmpty: Text(account.accountLabel).foregroundStyle(palette.textSecondary)
            default: EmptyView() // The button says it.
            }
            Text(account.state == .expired ? model.t(.reloginAction) : signInLabel(account))
                .modifier(RowCapsule(minWidth: model.lang.isChinese ? 76 : 114))
        }
    }

    private func offersOwnBrowser(_ account: PlatformAccountStatus) -> Bool {
        account.authKind == .browserSignIn && AppModel.ownBrowser != nil
    }

    @ViewBuilder private func signInChoices(_ account: PlatformAccountStatus) -> some View {
        if let browser = AppModel.ownBrowser {
            Button(model.tr("用 \(browser.name) 里的登录", "Use My \(browser.name) Login")) { model.signInWithBrowser(account.key, using: browser) }
        }
        Button(model.tr("在单独窗口登录", "Sign In in a Separate Window")) { model.signInWithBrowser(account.key) }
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
            MenuChoices(selection: Binding(get: { model.state.settings.defaultQuality }, set: {
                model.state.settings.defaultQuality = $0
                model.options.quality = $0
                model.saveSettings()
            }), options: VideoQuality.allCases.map { ($0, L10n.qualityLabel($0, lang: model.lang)) })
        }
        toggle("doc.on.clipboard", model.t(.settingsClipboardWatch), setting(\.clipboardWatchEnabled))
        toggle("bell", model.t(.settingsNotifications), setting(\.notificationsEnabled))
        toggle("speaker.wave.2", model.t(.settingsCompletionSound), setting(\.completionSoundEnabled))
    }

    private func pickerRow<Value: Hashable>(_ symbol: String, _ title: String, _ selection: Binding<Value>,
                                            _ options: [(Value, String)]) -> some View {
        MenuRow(symbol: symbol, title: title, value: options.first { $0.0 == selection.wrappedValue }?.1 ?? "", height: 34) {
            MenuChoices(selection: selection, options: options)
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

    // MARK: - iCloud Sync

    @ViewBuilder private var syncStatusBadge: some View {
        if model.isSyncing {
            Text(model.tr("正在同步…", "Syncing…"))
        } else if let sync = model.cloudSyncStatus {
            if sync.enabled {
                Text(model.tr("已开启 · \(max(1, sync.devicesCount)) 台 Mac", "On · \(max(1, sync.devicesCount)) Mac(s)"))
            } else {
                Text(model.tr("未开启", "Off"))
            }
        }
    }

    @ViewBuilder private var cloudSync: some View {
        let sync = model.cloudSyncStatus
        let isEnabled = sync?.enabled ?? false
        toggle("icloud", model.tr("通过 iCloud Drive 同步多台 Mac", "Sync across Macs via iCloud Drive"), Binding(
            get: { isEnabled },
            set: { model.toggleCloudSync($0) }
        )).disabled(model.isSyncing)
        Text(model.tr(
            "同步资料库（历史、文件夹、标签、笔记、封面）、跨机偏好设置，以及端到端加密的账号登录态。本机路径与密钥不会明文上传。",
            "Syncs your library, portable preferences, and E2E-encrypted logins via iCloud Drive. Machine-local paths never leave this Mac."
        ))
        .foregroundStyle(palette.textSecondary)
        .fixedSize(horizontal: false, vertical: true)
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(.bottom, 6)

        if isEnabled {
            toggle("lock.shield", model.tr("端到端加密同步账号登录态", "Sync E2E-encrypted account logins"), Binding(
                get: { sync?.syncAccounts ?? true },
                set: { model.toggleSyncAccounts($0) }
            )).disabled(model.isSyncing)
            Button { model.openSyncPassphraseSheet() } label: {
                row("key.horizontal", model.tr("账号同步口令", "Sync Passphrase")) {
                    let configured = sync?.accountKeyConfigured ?? false
                    let vaultExists = sync?.vaultInitialized ?? false
                    Text(configured
                         ? model.tr("已验证", "Ready")
                         : (vaultExists ? model.tr("输入口令解锁", "Unlock Vault") : model.tr("设置口令", "Set Passphrase")))
                        .modifier(RowCapsule(minWidth: model.lang.isChinese ? 76 : 104))
                }
            }.rowButton()

            if let syncDir = sync?.syncDir, !syncDir.isEmpty {
                row("folder", model.tr("同步目录", "Sync Folder")) {
                    Text((syncDir as NSString).abbreviatingWithTildeInPath)
                        .foregroundStyle(palette.textSecondary)
                        .lineLimit(1)
                        .truncationMode(.middle)
                }
            }
            if let lastSync = sync?.lastSyncAt, !lastSync.isEmpty {
                row("clock", model.tr("上次同步", "Last Synced")) {
                    Text(lastSync.prefix(19).replacingOccurrences(of: "T", with: " ") + " UTC")
                        .foregroundStyle(palette.textSecondary)
                }
            }
            if let msg = model.syncStatusMessage, !msg.isEmpty {
                Text(msg)
                    .font(.system(size: 12))
                    .foregroundStyle(palette.amberText)
                    .fixedSize(horizontal: false, vertical: true)
                    .padding(.vertical, 4)
            }
            HStack(spacing: 8) {
                Spacer()
                Button(model.isSyncing ? model.tr("同步中…", "Syncing…") : model.tr("立即同步", "Sync Now")) {
                    Task { await model.syncNow(silent: false) }
                }
                .buttonStyle(RowButtonStyle())
                .disabled(model.isSyncing)
            }.padding(.vertical, 6)
        }
    }

    // MARK: - Version & Updates

    @ViewBuilder private var updateStatusBadge: some View {
        if model.isCheckingUpdates || model.isUpgrading {
            Text(model.tr("处理中…", "Working…"))
        } else if let version = appUpdates.availableVersion {
            Text(model.tr("App 有新版 v\(version)", "App v\(version) available"))
                .foregroundStyle(palette.amberText)
        } else if let check = model.upgradeCheck {
            if check.updateAvailable || check.appUpdateAvailable {
                Text(model.tr("有新版 v\(check.latestVersion)", "v\(check.latestVersion) available"))
                    .foregroundStyle(palette.amberText)
            } else if check.appVersionDrift || check.installDrift {
                Text(model.tr("版本不一致", "Version drift"))
                    .foregroundStyle(palette.amberText)
            } else if !check.currentCLI.isEmpty {
                Text("v\(check.currentCLI)")
            }
        } else if !model.appBundleVersion.isEmpty {
            Text("v\(model.appBundleVersion)")
        }
    }

    @ViewBuilder private var updates: some View {
        let appVer = model.appBundleVersion.isEmpty ? (model.upgradeCheck?.appVersion ?? "—") : model.appBundleVersion
        let commitSuffix = model.appBundleCommit.map { " (\($0))" } ?? ""
        row("app.badge", model.tr("LinkGet.app 版本", "LinkGet.app Version")) {
            Text("v\(appVer)\(commitSuffix)")
                .foregroundStyle(palette.textSecondary)
        }
        if Bundle.main.object(forInfoDictionaryKey: "SUFeedURL") != nil {
            row("arrow.clockwise", model.tr("每天检查 App 更新", "Check for app updates daily")) {
                Toggle("", isOn: Binding(get: { appUpdates.automatic }, set: appUpdates.setAutomatic))
                    .labelsHidden().toggleStyle(.switch)
                    .accessibilityLabel(model.tr("每天检查 App 更新", "Check for app updates daily"))
                Button(appUpdates.availableVersion == nil
                    ? model.tr("检查 App 更新…", "Check App for Updates…")
                    : model.tr("查看新版…", "Show Update…")) { appUpdates.checkNow() }
                    .buttonStyle(RowButtonStyle())
                    .disabled(!appUpdates.canCheck || model.isUpgrading)
            }
        }
        row("terminal", model.tr("CLI 版本", "CLI Version")) {
            let cliVer = model.upgradeCheck?.currentCLI ?? model.doctorStatus?.version ?? "—"
            let method = model.upgradeCheck?.installMethod ?? ""
            Text(method.isEmpty ? "v\(cliVer)" : "v\(cliVer) · \(method)")
                .foregroundStyle(palette.textSecondary)
        }
        if let check = model.upgradeCheck, !check.latestVersion.isEmpty {
            row("sparkles", model.tr("最新正式版", "Latest Release")) {
                Text("v\(check.latestVersion)")
                    .foregroundStyle((check.updateAvailable || check.appUpdateAvailable) ? palette.amberText : palette.textSecondary)
            }
            if check.appVersionDrift {
                Text(model.tr(
                    "检测到 LinkGet.app (v\(check.appVersion ?? "?")) 与 CLI (v\(check.currentCLI)) 版本不一致。点击下方「同步升级」可立即对齐。",
                    "LinkGet.app (v\(check.appVersion ?? "?")) differs from CLI (v\(check.currentCLI)). Click Upgrade to align both."
                ))
                .font(.system(size: 12))
                .foregroundStyle(palette.amberText)
                .fixedSize(horizontal: false, vertical: true)
                .padding(.vertical, 4)
            }
            if check.installDrift {
                Text(model.tr(
                    "本机检测到多个 linkget 安装源（例如 Homebrew 与 uv 并存），建议保留唯一安装渠道以保证多机一致。",
                    "Multiple linkget installs detected on this Mac. Keep one install source to avoid stale builds."
                ))
                .font(.system(size: 12))
                .foregroundStyle(palette.amberText)
                .fixedSize(horizontal: false, vertical: true)
                .padding(.vertical, 4)
            }
        }
        if let msg = model.upgradeMessage, !msg.isEmpty {
            Text(msg)
                .font(.system(size: 12))
                .foregroundStyle(palette.textSecondary)
                .fixedSize(horizontal: false, vertical: true)
                .padding(.vertical, 4)
        }
        HStack(spacing: 8) {
            Button(model.tr("检查 CLI 和 App", "Check CLI and App")) {
                Task { await model.checkForUpdates(silent: false) }
            }
            .buttonStyle(RowButtonStyle())
            .disabled(model.isCheckingUpdates || model.isUpgrading)
            Spacer()
            let canUpgrade = (model.upgradeCheck?.updateAvailable == true)
                || (model.upgradeCheck?.appUpdateAvailable == true)
                || (model.upgradeCheck?.appVersionDrift == true)
            let appOnly = (model.upgradeCheck?.updateAvailable == false) && (model.upgradeCheck?.appVersionDrift == true)
            Button(model.isUpgrading
                   ? model.tr("升级中…", "Upgrading…")
                   : (appOnly ? model.tr("对齐 App 版本", "Align App Version") : model.tr("同步升级 CLI + App", "Upgrade CLI + App"))) {
                Task { await model.runUpgrade(appOnly: appOnly) }
            }
            .buttonStyle(RowButtonStyle())
            .disabled(model.isUpgrading || appUpdates.sessionInProgress || !canUpgrade)
        }.padding(.vertical, 6)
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
