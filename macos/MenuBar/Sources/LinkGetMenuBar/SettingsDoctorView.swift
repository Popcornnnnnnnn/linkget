import LinkGetMenuBarCore
import SwiftUI

struct SettingsDoctorView: View {
    @Environment(\.lgPalette) private var palette
    @Environment(\.displayScale) private var displayScale
    @ObservedObject var model: AppModel
    @State private var showAdvancedDevTools: Bool = false

    private var hairline: CGFloat { 1.0 / max(1.0, displayScale) }

    private var filteredHelpTopics: [HelpTopic] {
        HelpCatalog.search(model.helpSearchQuery, lang: model.lang)
    }

    var body: some View {
        ScrollView(.vertical, showsIndicators: false) {
            VStack(alignment: .leading, spacing: 18) {
                WorkspacePageHeader(
                    title: model.t(.navSettings),
                    subtitle: model.t(.settingsSubtitle)
                ) {
                    Button {
                        model.reopenOnboarding()
                    } label: {
                        HStack(spacing: 5) {
                            Image(systemName: "sparkles")
                            Text(model.t(.settingsReopenWelcome))
                        }
                    }
                    .buttonStyle(LinearGhostButtonStyle(compact: true))
                }

                // General & Appearance Preferences
                LinearSurfaceCard(elevated: false, padding: 14) {
                    VStack(spacing: 12) {
                        settingRow(title: model.t(.settingsLanguage)) {
                            LinearSegmentedControl(
                                options: [
                                    LinearSegmentedOption(value: AppLanguage.system, title: model.t(.langSystem)),
                                    LinearSegmentedOption(value: AppLanguage.zh, title: model.t(.langZh)),
                                    LinearSegmentedOption(value: AppLanguage.en, title: model.t(.langEn)),
                                ],
                                selection: Binding(
                                    get: { model.state.settings.language },
                                    set: {
                                        model.state.settings.language = $0
                                        model.saveSettings()
                                    }
                                ),
                                compact: true
                            )
                        }

                        LinearHairlineDivider()

                        settingRow(title: model.t(.settingsTheme)) {
                            LinearSegmentedControl(
                                options: [
                                    LinearSegmentedOption(value: AppThemeMode.system, title: model.t(.themeSystem)),
                                    LinearSegmentedOption(value: AppThemeMode.dark, title: model.t(.themeDark)),
                                    LinearSegmentedOption(value: AppThemeMode.light, title: model.t(.themeLight)),
                                ],
                                selection: Binding(
                                    get: { model.state.settings.theme },
                                    set: {
                                        model.state.settings.theme = $0
                                        model.saveSettings()
                                    }
                                ),
                                compact: true
                            )
                        }

                        LinearHairlineDivider()

                        // Launch at Login (consumer prose, zero SMAppService jargon)
                        settingRow(title: model.t(.settingsLaunchAtLogin), subtitle: model.t(.settingsLaunchAtLoginHint)) {
                            Toggle("", isOn: Binding(
                                get: { model.state.settings.launchAtLogin },
                                set: { model.setLaunchAtLogin($0) }
                            ))
                            .labelsHidden()
                            .toggleStyle(LinearSwitchToggleStyle())
                        }

                        LinearHairlineDivider()

                        // Global Hotkey
                        settingRow(title: model.t(.settingsGlobalHotkey)) {
                            HStack(spacing: 8) {
                                ForEach(HotkeyConfig.presets) { preset in
                                    let active = model.state.settings.hotkey == preset
                                    Button {
                                        model.state.settings.hotkey = preset
                                        model.saveSettings()
                                    } label: {
                                        Text(preset.displayLabel)
                                            .font(.system(size: 11, weight: active ? .semibold : .medium, design: .rounded))
                                            .monospacedDigit()
                                            .foregroundStyle(active ? palette.accentText : palette.textSecondary)
                                            .padding(.horizontal, 8)
                                            .padding(.vertical, 4)
                                            .background(active ? palette.accentSoft : palette.elevated)
                                            .clipShape(RoundedRectangle(cornerRadius: LGRadius.xs, style: .continuous))
                                            .overlay(
                                                RoundedRectangle(cornerRadius: LGRadius.xs, style: .continuous)
                                                    .strokeBorder(active ? palette.accentRing : palette.border, lineWidth: active ? 1.5 : hairline)
                                            )
                                    }
                                    .buttonStyle(.plain)
                                }

                                Toggle("", isOn: Binding(
                                    get: { model.state.settings.hotkeyEnabled },
                                    set: {
                                        model.state.settings.hotkeyEnabled = $0
                                        model.saveSettings()
                                    }
                                ))
                                .labelsHidden()
                                .toggleStyle(LinearSwitchToggleStyle())
                            }
                        }

                        LinearHairlineDivider()

                        // Network Proxy
                        VStack(alignment: .leading, spacing: 6) {
                            Text(model.t(.settingsProxy))
                                .font(.system(size: 12, weight: .medium))
                                .foregroundStyle(palette.textPrimary)
                            TextField(
                                "",
                                text: Binding(
                                    get: { model.state.settings.proxyOverride },
                                    set: { model.state.settings.proxyOverride = $0; model.saveSettings() }
                                ),
                                prompt: Text(model.t(.settingsProxyPlaceholder)).foregroundColor(palette.textTertiary)
                            )
                            .textFieldStyle(.plain)
                            .font(.system(size: 12, design: .monospaced))
                            .foregroundStyle(palette.textPrimary)
                            .padding(.horizontal, 9)
                            .padding(.vertical, 7.5)
                            .background(palette.elevated)
                            .clipShape(RoundedRectangle(cornerRadius: LGRadius.xs, style: .continuous))
                            .overlay(RoundedRectangle(cornerRadius: LGRadius.xs, style: .continuous).strokeBorder(palette.border, lineWidth: hairline))
                        }
                    }
                }

                // Capture & Notifications (consistent vertical switch rows with Indigo tint)
                LinearSurfaceCard(elevated: false, padding: 14) {
                    VStack(alignment: .leading, spacing: 12) {
                        Text(model.t(.captureAndNotifications))
                            .font(.system(size: 13, weight: .semibold))
                            .foregroundStyle(palette.textPrimary)

                        settingRow(title: model.t(.settingsClipboardWatch)) {
                            Toggle("", isOn: Binding(
                                get: { model.state.settings.clipboardWatchEnabled },
                                set: { model.state.settings.clipboardWatchEnabled = $0; model.saveSettings() }
                            ))
                            .labelsHidden()
                            .toggleStyle(LinearSwitchToggleStyle())
                        }

                        LinearHairlineDivider()

                        settingRow(title: model.t(.settingsNotifications)) {
                            Toggle("", isOn: Binding(
                                get: { model.state.settings.notificationsEnabled },
                                set: { model.state.settings.notificationsEnabled = $0; model.saveSettings() }
                            ))
                            .labelsHidden()
                            .toggleStyle(LinearSwitchToggleStyle())
                        }

                        LinearHairlineDivider()

                        settingRow(title: model.t(.settingsCompletionSound)) {
                            Toggle("", isOn: Binding(
                                get: { model.state.settings.completionSoundEnabled },
                                set: { model.state.settings.completionSoundEnabled = $0; model.saveSettings() }
                            ))
                            .labelsHidden()
                            .toggleStyle(LinearSwitchToggleStyle())
                        }
                    }
                }

                // Honest Environment Doctor (Zero False-Positive Green Checks)
                LinearSurfaceCard(elevated: false, padding: 14) {
                    VStack(alignment: .leading, spacing: 12) {
                        HStack(spacing: 8) {
                            Text(model.t(.doctorTitle))
                                .font(.system(size: 13.5, weight: .semibold))
                                .foregroundStyle(palette.textPrimary)
                            doctorStateBadge
                            Spacer()
                            Button(model.t(.doctorRunCheck)) {
                                Task { await model.runDoctor() }
                            }
                            .buttonStyle(LinearPrimaryButtonStyle(compact: true))
                            .disabled(model.doctorLoadState == .checking)
                        }

                        if model.doctorLoadState == .checking {
                            HStack(spacing: 8) {
                                ProgressView().controlSize(.small)
                                Text(model.t(.doctorChecking))
                                    .font(.system(size: 12))
                                    .foregroundStyle(palette.textSecondary)
                            }
                            .padding(.vertical, 10)
                        } else if let doc = model.doctorStatus, !doc.checks.isEmpty {
                            LazyVGrid(
                                columns: [
                                    GridItem(.flexible(), spacing: 8),
                                    GridItem(.flexible(), spacing: 8),
                                    GridItem(.flexible(), spacing: 8),
                                ],
                                spacing: 8
                            ) {
                                ForEach(doc.checks) { check in
                                    HStack(spacing: 8) {
                                        Circle()
                                            .fill(check.ok ? palette.green : palette.red)
                                            .frame(width: 7, height: 7)
                                        VStack(alignment: .leading, spacing: 1) {
                                            Text(check.name)
                                                .font(.system(size: 11.5, weight: .semibold, design: .monospaced))
                                                .foregroundStyle(palette.textPrimary)
                                            Text(check.detail)
                                                .font(.system(size: 10.5))
                                                .foregroundStyle(palette.textTertiary)
                                                .lineLimit(1)
                                        }
                                        Spacer()
                                    }
                                    .padding(9)
                                    .background(palette.elevated)
                                    .clipShape(RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous))
                                    .overlay(
                                        RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous)
                                            .strokeBorder(palette.border, lineWidth: hairline)
                                    )
                                }
                            }
                        } else {
                            // Honest unchecked state before Doctor runs
                            HStack(spacing: 10) {
                                Image(systemName: "stethoscope")
                                    .font(.system(size: 14))
                                    .foregroundStyle(palette.textTertiary)
                                Text(model.lang.isChinese
                                     ? "点击右上角「立即体检」检测本机组件状态。"
                                     : "Click Run Check to inspect local media tools and network readiness.")
                                    .font(.system(size: 12))
                                    .foregroundStyle(palette.textSecondary)
                                Spacer()
                            }
                            .padding(11)
                            .background(palette.elevated)
                            .clipShape(RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous))
                        }

                        LinearHairlineDivider()

                        // Collapsible Advanced & Developer Tools (CLI override + Cloud Engine repair)
                        DisclosureGroup(isExpanded: $showAdvancedDevTools) {
                            VStack(alignment: .leading, spacing: 12) {
                                VStack(alignment: .leading, spacing: 5) {
                                    Text(model.t(.settingsCLIPath))
                                        .font(.system(size: 11.5, weight: .medium))
                                        .foregroundStyle(palette.textSecondary)
                                    TextField(
                                        "",
                                        text: Binding(
                                            get: { model.state.settings.cliPathOverride },
                                            set: { model.state.settings.cliPathOverride = $0; model.saveSettings() }
                                        ),
                                        prompt: Text(model.t(.settingsCLIPathPlaceholder)).foregroundColor(palette.textTertiary)
                                    )
                                    .textFieldStyle(.plain)
                                    .font(.system(size: 11.5, design: .monospaced))
                                    .foregroundStyle(palette.textPrimary)
                                    .padding(8)
                                    .background(palette.elevated)
                                    .clipShape(RoundedRectangle(cornerRadius: LGRadius.xs, style: .continuous))
                                    .overlay(RoundedRectangle(cornerRadius: LGRadius.xs, style: .continuous).strokeBorder(palette.border, lineWidth: hairline))
                                }

                                HStack {
                                    VStack(alignment: .leading, spacing: 2) {
                                        Text(model.t(.doctorBuildPanEngine))
                                            .font(.system(size: 12, weight: .medium))
                                            .foregroundStyle(palette.textPrimary)
                                        Text(model.lang.isChinese
                                             ? "当网盘、磁力或 Telegram 引擎缺失时可重新安装或修复"
                                             : "Install or repair the local Cloud, Magnet & Telegram transfer engine")
                                            .font(.system(size: 11))
                                            .foregroundStyle(palette.textSecondary)
                                    }
                                    Spacer()
                                    Button {
                                        Task { await model.buildPanEngine() }
                                    } label: {
                                        HStack(spacing: 4) {
                                            Image(systemName: "wrench.and.screwdriver")
                                            Text(model.t(.doctorBuildPanEngine))
                                        }
                                    }
                                    .buttonStyle(LinearGhostButtonStyle(compact: true))
                                }
                            }
                            .padding(.top, 10)
                        } label: {
                            Text(model.t(.advancedDevTools))
                                .font(.system(size: 12, weight: .medium))
                                .foregroundStyle(palette.textSecondary)
                        }
                    }
                }

                // Built-in Searchable Help Center (U10)
                LinearSurfaceCard(elevated: false, padding: 14) {
                    VStack(alignment: .leading, spacing: 10) {
                        HStack {
                            Text(model.t(.helpCenterTitle))
                                .font(.system(size: 13.5, weight: .semibold))
                                .foregroundStyle(palette.textPrimary)
                            Spacer()
                            HStack(spacing: 6) {
                                Image(systemName: "magnifyingglass")
                                    .font(.system(size: 11))
                                    .foregroundStyle(palette.textTertiary)
                                TextField(
                                    "",
                                    text: $model.helpSearchQuery,
                                    prompt: Text(model.t(.helpSearchPlaceholder)).foregroundColor(palette.textTertiary)
                                )
                                .textFieldStyle(.plain)
                                .font(.system(size: 11.5))
                                .foregroundStyle(palette.textPrimary)
                                .frame(width: 210)
                            }
                            .padding(.horizontal, 8)
                            .padding(.vertical, 5)
                            .background(palette.elevated)
                            .clipShape(RoundedRectangle(cornerRadius: LGRadius.xs, style: .continuous))
                            .overlay(RoundedRectangle(cornerRadius: LGRadius.xs, style: .continuous).strokeBorder(palette.border, lineWidth: hairline))
                        }

                        VStack(spacing: 6) {
                            ForEach(filteredHelpTopics) { topic in
                                HStack(alignment: .top, spacing: 10) {
                                    LinearPillBadge(
                                        text: topic.category(lang: model.lang),
                                        tint: palette.accentText,
                                        background: palette.accentSoft
                                    )
                                    VStack(alignment: .leading, spacing: 2) {
                                        Text(topic.title(lang: model.lang))
                                            .font(.system(size: 12, weight: .semibold))
                                            .foregroundStyle(palette.textPrimary)
                                        Text(topic.summary(lang: model.lang))
                                            .font(.system(size: 11))
                                            .foregroundStyle(palette.textSecondary)
                                    }
                                    Spacer()
                                    Button {
                                        model.copyToClipboard(topic.commandExample)
                                    } label: {
                                        HStack(spacing: 4) {
                                            Image(systemName: "doc.on.doc")
                                                .font(.system(size: 9.5))
                                            Text(model.t(.diagnosisCopyCommand))
                                                .font(.system(size: 10.5, weight: .medium))
                                        }
                                        .foregroundStyle(palette.textSecondary)
                                        .padding(.horizontal, 8)
                                        .padding(.vertical, 4)
                                        .background(palette.surface)
                                        .clipShape(RoundedRectangle(cornerRadius: LGRadius.xs, style: .continuous))
                                        .overlay(RoundedRectangle(cornerRadius: LGRadius.xs, style: .continuous).strokeBorder(palette.border, lineWidth: hairline))
                                    }
                                    .buttonStyle(.plain)
                                }
                                .padding(10)
                                .background(palette.elevated)
                                .clipShape(RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous))
                            }
                        }
                    }
                }
            }
            .padding(22)
        }
        .background(palette.canvas)
    }

    @ViewBuilder
    private var doctorStateBadge: some View {
        switch model.doctorLoadState {
        case .ready where model.doctorStatus?.healthy == true:
            LinearPillBadge(
                text: model.t(.doctorHealthy),
                symbol: "checkmark.circle.fill",
                tint: palette.greenText,
                background: palette.greenSoft
            )
        case .checking:
            LinearPillBadge(
                text: model.t(.doctorChecking),
                symbol: "clock",
                tint: palette.accentText,
                background: palette.accentSoft
            )
        case .failed, .ready:
            LinearPillBadge(
                text: model.t(.doctorNeedsAttention),
                symbol: "exclamationmark.triangle.fill",
                tint: palette.amberText,
                background: palette.amberSoft
            )
        case .unknown:
            LinearPillBadge(
                text: model.t(.doctorUnchecked),
                symbol: "circle.dashed",
                tint: palette.textSecondary,
                background: palette.elevated
            )
        }
    }

    private func settingRow<Control: View>(
        title: String,
        subtitle: String? = nil,
        @ViewBuilder control: () -> Control
    ) -> some View {
        HStack(spacing: 12) {
            VStack(alignment: .leading, spacing: 2) {
                Text(title)
                    .font(.system(size: 12.5, weight: .medium))
                    .foregroundStyle(palette.textPrimary)
                if let subtitle {
                    Text(subtitle)
                        .font(.system(size: 11))
                        .foregroundStyle(palette.textSecondary)
                }
            }
            Spacer()
            control()
        }
    }
}
