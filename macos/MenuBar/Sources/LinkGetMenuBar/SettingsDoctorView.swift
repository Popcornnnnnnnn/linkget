import LinkGetMenuBarCore
import SwiftUI

struct SettingsDoctorView: View {
    @Environment(\.lgPalette) private var palette
    @ObservedObject var model: AppModel

    private var filteredHelpTopics: [HelpTopic] {
        HelpCatalog.search(model.helpSearchQuery, lang: model.lang)
    }

    var body: some View {
        ScrollView(.vertical, showsIndicators: false) {
            VStack(alignment: .leading, spacing: 18) {
                HStack(alignment: .firstTextBaseline) {
                    VStack(alignment: .leading, spacing: 3) {
                        Text(model.t(.navSettings))
                            .font(.system(size: 18, weight: .semibold))
                            .foregroundStyle(palette.textPrimary)
                        Text(model.t(.settingsSubtitle))
                            .font(.system(size: 12))
                            .foregroundStyle(palette.textMuted)
                    }
                    Spacer()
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
                        // Language switcher
                        settingRow(title: model.t(.settingsLanguage)) {
                            segmentedControl(
                                options: [
                                    (AppLanguage.system, model.t(.langSystem)),
                                    (AppLanguage.zh, model.t(.langZh)),
                                    (AppLanguage.en, model.t(.langEn)),
                                ],
                                selection: model.state.settings.language
                            ) { lang in
                                model.state.settings.language = lang
                                model.saveSettings()
                            }
                        }

                        LinearHairlineDivider()

                        // Theme switcher
                        settingRow(title: model.t(.settingsTheme)) {
                            segmentedControl(
                                options: [
                                    (AppThemeMode.system, model.t(.themeSystem)),
                                    (AppThemeMode.dark, model.t(.themeDark)),
                                    (AppThemeMode.light, model.t(.themeLight)),
                                ],
                                selection: model.state.settings.theme
                            ) { theme in
                                model.state.settings.theme = theme
                                model.saveSettings()
                            }
                        }

                        LinearHairlineDivider()

                        // Launch at Login (SMAppService.mainApp)
                        settingRow(title: model.t(.settingsLaunchAtLogin), subtitle: model.t(.settingsLaunchAtLoginHint)) {
                            Toggle("", isOn: Binding(
                                get: { model.state.settings.launchAtLogin },
                                set: { model.setLaunchAtLogin($0) }
                            ))
                            .labelsHidden()
                            .toggleStyle(.switch)
                            .tint(palette.accent)
                            .controlSize(.small)
                        }

                        LinearHairlineDivider()

                        // Global Hotkey & Clipboard Watcher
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
                                            .foregroundStyle(active ? palette.accent : palette.textMuted)
                                            .padding(.horizontal, 8)
                                            .padding(.vertical, 4)
                                            .background(active ? palette.accentSoft : palette.elevated)
                                            .clipShape(RoundedRectangle(cornerRadius: LGRadius.xs, style: .continuous))
                                            .overlay(
                                                RoundedRectangle(cornerRadius: LGRadius.xs, style: .continuous)
                                                    .stroke(active ? palette.accentRing : palette.border, lineWidth: 1)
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
                                .toggleStyle(.switch)
                                .tint(palette.accent)
                                .controlSize(.small)
                            }
                        }

                        LinearHairlineDivider()

                        // Clipboard + Notifications + Sound
                        HStack(spacing: 18) {
                            Toggle(model.t(.settingsClipboardWatch), isOn: Binding(
                                get: { model.state.settings.clipboardWatchEnabled },
                                set: { model.state.settings.clipboardWatchEnabled = $0; model.saveSettings() }
                            ))
                            Toggle(model.t(.settingsNotifications), isOn: Binding(
                                get: { model.state.settings.notificationsEnabled },
                                set: { model.state.settings.notificationsEnabled = $0; model.saveSettings() }
                            ))
                            Toggle(model.t(.settingsCompletionSound), isOn: Binding(
                                get: { model.state.settings.completionSoundEnabled },
                                set: { model.state.settings.completionSoundEnabled = $0; model.saveSettings() }
                            ))
                            Spacer()
                        }
                        .font(.system(size: 11.5))
                        .foregroundStyle(palette.textSecondary)
                        .toggleStyle(.checkbox)
                        .controlSize(.small)

                        LinearHairlineDivider()

                        // Proxy & CLI Override
                        HStack(spacing: 12) {
                            VStack(alignment: .leading, spacing: 4) {
                                Text(model.t(.settingsProxy))
                                    .font(.system(size: 11, weight: .medium))
                                    .foregroundStyle(palette.textMuted)
                                TextField(model.t(.settingsProxyPlaceholder), text: Binding(
                                    get: { model.state.settings.proxyOverride },
                                    set: { model.state.settings.proxyOverride = $0; model.saveSettings() }
                                ))
                                .textFieldStyle(.plain)
                                .font(.system(size: 11.5, design: .monospaced))
                                .foregroundStyle(palette.textPrimary)
                                .padding(7)
                                .background(palette.elevated)
                                .clipShape(RoundedRectangle(cornerRadius: LGRadius.xs, style: .continuous))
                                .overlay(RoundedRectangle(cornerRadius: LGRadius.xs, style: .continuous).stroke(palette.border, lineWidth: 1))
                            }

                            VStack(alignment: .leading, spacing: 4) {
                                Text(model.t(.settingsCLIPath))
                                    .font(.system(size: 11, weight: .medium))
                                    .foregroundStyle(palette.textMuted)
                                TextField(model.t(.settingsCLIPathPlaceholder), text: Binding(
                                    get: { model.state.settings.cliPathOverride },
                                    set: { model.state.settings.cliPathOverride = $0; model.saveSettings() }
                                ))
                                .textFieldStyle(.plain)
                                .font(.system(size: 11.5, design: .monospaced))
                                .foregroundStyle(palette.textPrimary)
                                .padding(7)
                                .background(palette.elevated)
                                .clipShape(RoundedRectangle(cornerRadius: LGRadius.xs, style: .continuous))
                                .overlay(RoundedRectangle(cornerRadius: LGRadius.xs, style: .continuous).stroke(palette.border, lineWidth: 1))
                            }
                        }
                    }
                }

                // Environment Doctor + 1-Click Build pan-engine
                LinearSurfaceCard(elevated: false, padding: 14) {
                    VStack(alignment: .leading, spacing: 12) {
                        HStack {
                            Text(model.t(.doctorTitle))
                                .font(.system(size: 13.5, weight: .semibold))
                                .foregroundStyle(palette.textPrimary)
                            if let doc = model.doctorStatus {
                                LinearPillBadge(
                                    text: doc.healthy ? model.t(.doctorHealthy) : model.t(.doctorNeedsAttention),
                                    symbol: doc.healthy ? "checkmark.circle.fill" : "exclamationmark.triangle.fill",
                                    tint: doc.healthy ? palette.green : palette.amber,
                                    background: doc.healthy ? palette.greenSoft : palette.amberSoft
                                )
                            }
                            Spacer()
                            Button {
                                Task { await model.buildPanEngine() }
                            } label: {
                                HStack(spacing: 4) {
                                    Image(systemName: "hammer")
                                    Text(model.t(.doctorBuildPanEngine))
                                }
                            }
                            .buttonStyle(LinearGhostButtonStyle(compact: true))

                            Button(model.t(.doctorRunCheck)) {
                                Task { await model.runDoctor() }
                            }
                            .buttonStyle(LinearPrimaryButtonStyle(compact: true))
                        }

                        let checks = model.doctorStatus?.checks ?? [
                            DoctorCheck(name: "linkget", ok: model.resolvedCLIPath != nil, detail: model.resolvedCLIPath ?? "Not checked"),
                            DoctorCheck(name: "ffmpeg", ok: true, detail: "Pending check"),
                            DoctorCheck(name: "yt-dlp", ok: true, detail: "Pending check"),
                            DoctorCheck(name: "gallery-dl", ok: true, detail: "Pending check"),
                            DoctorCheck(name: "deno", ok: true, detail: "Pending check"),
                            DoctorCheck(name: "linkget-pan", ok: true, detail: "Go pan-engine"),
                        ]

                        LazyVGrid(columns: [GridItem(.flexible(), spacing: 8), GridItem(.flexible(), spacing: 8), GridItem(.flexible(), spacing: 8)], spacing: 8) {
                            ForEach(checks) { check in
                                HStack(spacing: 8) {
                                    Circle()
                                        .fill(check.ok ? palette.green : palette.red)
                                        .frame(width: 7, height: 7)
                                    VStack(alignment: .leading, spacing: 1) {
                                        Text(check.name)
                                            .font(.system(size: 11.5, weight: .semibold, design: .monospaced))
                                            .foregroundStyle(palette.textPrimary)
                                        Text(check.detail)
                                            .font(.system(size: 10))
                                            .foregroundStyle(palette.textSubtle)
                                            .lineLimit(1)
                                    }
                                    Spacer()
                                }
                                .padding(9)
                                .background(palette.elevated)
                                .clipShape(RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous))
                                .overlay(
                                    RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous)
                                        .stroke(palette.border, lineWidth: 1)
                                )
                            }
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
                                    .foregroundStyle(palette.textSubtle)
                                TextField(model.t(.helpSearchPlaceholder), text: $model.helpSearchQuery)
                                    .textFieldStyle(.plain)
                                    .font(.system(size: 11.5))
                                    .foregroundStyle(palette.textPrimary)
                                    .frame(width: 210)
                            }
                            .padding(.horizontal, 8)
                            .padding(.vertical, 5)
                            .background(palette.elevated)
                            .clipShape(RoundedRectangle(cornerRadius: LGRadius.xs, style: .continuous))
                            .overlay(RoundedRectangle(cornerRadius: LGRadius.xs, style: .continuous).stroke(palette.border, lineWidth: 1))
                        }

                        VStack(spacing: 6) {
                            ForEach(filteredHelpTopics) { topic in
                                HStack(alignment: .top, spacing: 10) {
                                    LinearPillBadge(
                                        text: topic.category(lang: model.lang),
                                        tint: palette.accent,
                                        background: palette.accentSoft
                                    )
                                    VStack(alignment: .leading, spacing: 2) {
                                        Text(topic.title(lang: model.lang))
                                            .font(.system(size: 12, weight: .semibold))
                                            .foregroundStyle(palette.textPrimary)
                                        Text(topic.summary(lang: model.lang))
                                            .font(.system(size: 11))
                                            .foregroundStyle(palette.textMuted)
                                    }
                                    Spacer()
                                    Button {
                                        model.copyToClipboard(topic.commandExample)
                                    } label: {
                                        Text(topic.commandExample)
                                            .font(.system(size: 10, design: .monospaced))
                                            .foregroundStyle(palette.textSecondary)
                                            .lineLimit(1)
                                            .padding(.horizontal, 7)
                                            .padding(.vertical, 4)
                                            .background(palette.canvas)
                                            .clipShape(RoundedRectangle(cornerRadius: LGRadius.xs, style: .continuous))
                                            .overlay(RoundedRectangle(cornerRadius: LGRadius.xs, style: .continuous).stroke(palette.border, lineWidth: 1))
                                    }
                                    .buttonStyle(.plain)
                                }
                                .padding(9)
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
                        .foregroundStyle(palette.textMuted)
                }
            }
            Spacer()
            control()
        }
    }

    private func segmentedControl<T: Equatable>(
        options: [(T, String)],
        selection: T,
        onSelect: @escaping (T) -> Void
    ) -> some View {
        HStack(spacing: 3) {
            ForEach(Array(options.enumerated()), id: \.offset) { _, pair in
                let active = pair.0 == selection
                Button {
                    withAnimation(.easeOut(duration: 0.14)) {
                        onSelect(pair.0)
                    }
                } label: {
                    Text(pair.1)
                        .font(.system(size: 11, weight: active ? .semibold : .medium))
                        .foregroundStyle(active ? palette.textPrimary : palette.textMuted)
                        .padding(.horizontal, 9)
                        .padding(.vertical, 4)
                        .background(active ? palette.hover : Color.clear)
                        .clipShape(RoundedRectangle(cornerRadius: LGRadius.xs, style: .continuous))
                        .overlay(
                            RoundedRectangle(cornerRadius: LGRadius.xs, style: .continuous)
                                .stroke(active ? palette.borderHover : Color.clear, lineWidth: 1)
                        )
                }
                .buttonStyle(.plain)
            }
        }
        .padding(2)
        .background(palette.elevated)
        .clipShape(RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous))
        .overlay(RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous).stroke(palette.border, lineWidth: 1))
    }
}
