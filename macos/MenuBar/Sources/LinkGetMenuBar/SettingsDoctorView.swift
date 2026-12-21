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
                            Image(systemName: "arrow.counterclockwise")
                                .font(.system(size: 11))
                            Text(model.t(.settingsReopenWelcome))
                        }
                    }
                    .buttonStyle(LinearGhostButtonStyle(compact: true))
                }

                // General & Appearance Preferences
                LinearSurfaceCard(elevated: false, padding: 14) {
                    VStack(spacing: 12) {
                        settingRow(title: model.t(.settingsLanguage), icon: ("globe", Color(hex: 0x007AFF))) {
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

                        settingRow(title: model.t(.settingsTheme), icon: ("circle.lefthalf.filled", Color(hex: 0xAF52DE))) {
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

                        // Launch at Login (concise consumer prose, no repeated wording)
                        settingRow(title: model.t(.settingsLaunchAtLogin), subtitle: model.t(.settingsLaunchAtLoginHint), icon: ("bolt.fill", Color(hex: 0x34C759))) {
                            Toggle("", isOn: Binding(
                                get: { model.state.settings.launchAtLogin },
                                set: { model.setLaunchAtLogin($0) }
                            ))
                            .labelsHidden()
                            .accessibilityLabel(model.t(.settingsLaunchAtLogin))
                            .toggleStyle(LinearSwitchToggleStyle(lang: model.lang))
                        }

                        LinearHairlineDivider()

                        // Global Hotkey: unified LinearSegmentedControl separated 16pt from Switch
                        settingRow(title: model.t(.settingsGlobalHotkey), icon: ("command", Color(hex: 0xFF9500))) {
                            HStack(spacing: 16) {
                                LinearSegmentedControl(
                                    options: HotkeyConfig.presets.map { preset in
                                        LinearSegmentedOption(value: preset, title: preset.displayLabel)
                                    },
                                    selection: Binding(
                                        get: { model.state.settings.hotkey },
                                        set: {
                                            model.state.settings.hotkey = $0
                                            model.saveSettings()
                                        }
                                    ),
                                    compact: true
                                )

                                Toggle("", isOn: Binding(
                                    get: { model.state.settings.hotkeyEnabled },
                                    set: {
                                        model.state.settings.hotkeyEnabled = $0
                                        model.saveSettings()
                                    }
                                ))
                                .labelsHidden()
                                .accessibilityLabel(model.t(.settingsGlobalHotkey))
                                .toggleStyle(LinearSwitchToggleStyle(lang: model.lang))
                            }
                        }

                        LinearHairlineDivider()

                        // Network Proxy: inline horizontal 260pt input matching the 4 rows above it
                        settingRow(
                            title: model.t(.settingsProxy),
                            subtitle: model.lang.isChinese ? "留空默认跟随系统代理" : "Leave empty to follow system proxy",
                            icon: ("network", Color(hex: 0x0EA5E9))
                        ) {
                            LinearTextField(
                                placeholder: "http://127.0.0.1:7890",
                                text: Binding(
                                    get: { model.state.settings.proxyOverride },
                                    set: { model.state.settings.proxyOverride = $0; model.saveSettings() }
                                ),
                                font: .system(size: 12, design: .monospaced)
                            )
                            .padding(.horizontal, 9)
                            .padding(.vertical, 6.5)
                            .frame(width: 260)
                            .background(palette.secondaryControlFill)
                            .clipShape(RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous))
                            .overlay(
                                RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous)
                                    .strokeBorder(palette.secondaryControlBorder, lineWidth: palette.isDark ? hairline : 1.0)
                            )
                        }
                    }
                }

                // Capture & Notifications (consistent vertical switch rows with localized VoiceOver)
                LinearSurfaceCard(elevated: false, padding: 14) {
                    VStack(alignment: .leading, spacing: 12) {
                        Text(model.t(.captureAndNotifications))
                            .font(.system(size: 13, weight: .semibold))
                            .foregroundStyle(palette.textPrimary)

                        settingRow(title: model.t(.settingsClipboardWatch), icon: ("doc.on.clipboard.fill", Color(hex: 0x007AFF))) {
                            Toggle("", isOn: Binding(
                                get: { model.state.settings.clipboardWatchEnabled },
                                set: { model.state.settings.clipboardWatchEnabled = $0; model.saveSettings() }
                            ))
                            .labelsHidden()
                            .accessibilityLabel(model.t(.settingsClipboardWatch))
                            .toggleStyle(LinearSwitchToggleStyle(lang: model.lang))
                        }

                        LinearHairlineDivider()

                        settingRow(title: model.t(.settingsNotifications), icon: ("bell.badge.fill", Color(hex: 0xFF3B30))) {
                            Toggle("", isOn: Binding(
                                get: { model.state.settings.notificationsEnabled },
                                set: { model.state.settings.notificationsEnabled = $0; model.saveSettings() }
                            ))
                            .labelsHidden()
                            .accessibilityLabel(model.t(.settingsNotifications))
                            .toggleStyle(LinearSwitchToggleStyle(lang: model.lang))
                        }

                        LinearHairlineDivider()

                        settingRow(title: model.t(.settingsCompletionSound), icon: ("speaker.wave.2.fill", Color(hex: 0xFF2D55))) {
                            Toggle("", isOn: Binding(
                                get: { model.state.settings.completionSoundEnabled },
                                set: { model.state.settings.completionSoundEnabled = $0; model.saveSettings() }
                            ))
                            .labelsHidden()
                            .accessibilityLabel(model.t(.settingsCompletionSound))
                            .toggleStyle(LinearSwitchToggleStyle(lang: model.lang))
                        }
                    }
                }

                // Honest Environment Doctor (Clean 2-line cards + compact path + full tooltip)
                LinearSurfaceCard(elevated: false, padding: 14) {
                    VStack(alignment: .leading, spacing: 12) {
                        HStack(spacing: 12) {
                            let checks = model.doctorStatus?.checks ?? []
                            let okCount = checks.filter(\.ok).count
                            let score = checks.isEmpty ? (model.cliLoadState == .ready ? 1.0 : 0.0) : Double(okCount) / Double(checks.count)
                            StatsGaugeRing(
                                progress: score,
                                color: score >= 0.99 ? Color(hex: 0x34C759) : Color(hex: 0xFF9F0A),
                                centerText: checks.isEmpty ? (model.cliLoadState == .ready ? "OK" : "—") : "\(okCount)/\(checks.count)",
                                secondaryColor: score >= 0.99 ? Color(hex: 0x30B0C7) : Color(hex: 0xFFCC00),
                                size: 42,
                                lineWidth: 4.5
                            )
                            VStack(alignment: .leading, spacing: 3) {
                                HStack(spacing: 8) {
                                    Text(model.t(.doctorTitle))
                                        .font(.system(size: 13.5, weight: .semibold))
                                        .foregroundStyle(palette.textPrimary)
                                    doctorStateBadge
                                }
                                Text(model.lang.isChinese
                                     ? "实时监控媒体提取、转码与网盘引擎状态"
                                     : "Live health of media extractors, FFmpeg & cloud engine")
                                    .font(.system(size: 11))
                                    .foregroundStyle(palette.textSecondary)
                            }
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
                                    let formatted = compactDoctorLines(check.detail)
                                    VStack(alignment: .leading, spacing: 4) {
                                        HStack(spacing: 6) {
                                            Circle()
                                                .fill(check.ok ? palette.green : palette.red)
                                                .frame(width: 7, height: 7)
                                            Text(check.name)
                                                .font(.system(size: 11.5, weight: .semibold, design: .monospaced))
                                                .foregroundStyle(palette.textPrimary)
                                                .lineLimit(1)
                                            Spacer(minLength: 4)
                                            if !formatted.version.isEmpty {
                                                Text(formatted.version)
                                                    .font(.system(size: 10.5, weight: .medium, design: .monospaced))
                                                    .monospacedDigit()
                                                    .foregroundStyle(palette.textSecondary)
                                                    .lineLimit(1)
                                            }
                                        }
                                        Text(formatted.subline)
                                            .font(.system(size: 10.5, design: formatted.isPath ? .monospaced : .default))
                                            .foregroundStyle(palette.textTertiary)
                                            .lineLimit(1)
                                            .truncationMode(.middle)
                                    }
                                    .padding(10)
                                    .frame(maxWidth: .infinity, alignment: .leading)
                                    .background(palette.elevated)
                                    .clipShape(RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous))
                                    .overlay(
                                        RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous)
                                            .strokeBorder(palette.border, lineWidth: hairline)
                                    )
                                    .help(check.detail)
                                }
                            }
                        } else if model.cliLoadState == .failed && model.resolvedCLIPath == nil {
                            HStack(alignment: .top, spacing: 10) {
                                Image(systemName: "exclamationmark.triangle.fill")
                                    .font(.system(size: 14))
                                    .foregroundStyle(palette.amberText)
                                    .padding(.top, 1)
                                VStack(alignment: .leading, spacing: 3) {
                                    Text(model.t(.doctorEngineMissing))
                                        .font(.system(size: 12.5, weight: .semibold))
                                        .foregroundStyle(palette.textPrimary)
                                    Text(model.t(.doctorEngineMissingHint))
                                        .font(.system(size: 11.5))
                                        .foregroundStyle(palette.textSecondary)
                                        .fixedSize(horizontal: false, vertical: true)
                                }
                                Spacer(minLength: 0)
                            }
                            .padding(11)
                            .background(palette.amberSoft)
                            .clipShape(RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous))
                            .overlay(
                                RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous)
                                    .strokeBorder(palette.amber.opacity(0.35), lineWidth: hairline)
                            )
                        } else {
                            HStack(spacing: 10) {
                                Image(systemName: "stethoscope")
                                    .font(.system(size: 14))
                                    .foregroundStyle(palette.textSecondary)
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

                        // Collapsible Advanced & Developer Tools
                        DisclosureGroup(isExpanded: $showAdvancedDevTools) {
                            VStack(alignment: .leading, spacing: 12) {
                                VStack(alignment: .leading, spacing: 5) {
                                    Text(model.t(.settingsCLIPath))
                                        .font(.system(size: 11.5, weight: .medium))
                                        .foregroundStyle(palette.textSecondary)
                                    LinearTextField(
                                        placeholder: model.t(.settingsCLIPathPlaceholder),
                                        text: Binding(
                                            get: { model.state.settings.cliPathOverride },
                                            set: { model.state.settings.cliPathOverride = $0; model.saveSettings() }
                                        ),
                                        font: .system(size: 11.5, design: .monospaced)
                                    )
                                    .padding(8)
                                    .background(palette.secondaryControlFill)
                                    .clipShape(RoundedRectangle(cornerRadius: LGRadius.xs, style: .continuous))
                                    .overlay(
                                        RoundedRectangle(cornerRadius: LGRadius.xs, style: .continuous)
                                            .strokeBorder(palette.secondaryControlBorder, lineWidth: palette.isDark ? hairline : 1.0)
                                    )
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
                                    .foregroundStyle(palette.textSecondary)
                                LinearTextField(
                                    placeholder: model.t(.helpSearchPlaceholder),
                                    text: $model.helpSearchQuery,
                                    font: .system(size: 11.5)
                                )
                                .frame(width: 210)
                            }
                            .padding(.horizontal, 8)
                            .padding(.vertical, 5.5)
                            .background(palette.secondaryControlFill)
                            .clipShape(RoundedRectangle(cornerRadius: LGRadius.xs, style: .continuous))
                            .overlay(
                                RoundedRectangle(cornerRadius: LGRadius.xs, style: .continuous)
                                    .strokeBorder(palette.secondaryControlBorder, lineWidth: palette.isDark ? hairline : 1.0)
                            )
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
                                    }
                                    .buttonStyle(LinearGhostButtonStyle(compact: true))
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

    private func compactDoctorLines(_ detail: String) -> (version: String, subline: String, isPath: Bool) {
        let parts = detail.components(separatedBy: " · ").map { $0.trimmingCharacters(in: .whitespacesAndNewlines) }
        if parts.count >= 2 {
            let ver = parts[0]
            let rest = parts.dropFirst().joined(separator: " · ")
            if rest.hasPrefix("/") {
                return (ver, compactPath(rest), true)
            }
            return (ver, rest, false)
        }
        if detail.hasPrefix("/") {
            return ("", compactPath(detail), true)
        }
        return ("", detail, false)
    }

    private func compactPath(_ path: String) -> String {
        let components = path.split(separator: "/").map(String.init)
        guard components.count >= 3 else { return path }
        return "/\(components[0])/…/\(components.last ?? "")"
    }

    @ViewBuilder
    private var doctorStateBadge: some View {
        if model.doctorLoadState == .unknown && model.cliLoadState == .failed && model.resolvedCLIPath == nil {
            LinearPillBadge(
                text: model.t(.doctorEngineMissing),
                symbol: "exclamationmark.triangle.fill",
                tint: palette.amberText,
                background: palette.amberSoft
            )
        } else {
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
    }

    private func settingRow<Control: View>(
        title: String,
        subtitle: String? = nil,
        icon: (symbol: String, color: Color)? = nil,
        @ViewBuilder control: () -> Control
    ) -> some View {
        HStack(spacing: 11) {
            if let icon {
                MacIconTile(symbol: icon.symbol, color: icon.color, size: 24, iconScale: 0.50)
            }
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
