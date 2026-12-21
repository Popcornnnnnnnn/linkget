import LinkGetMenuBarCore
import SwiftUI

struct AccountsView: View {
    @Environment(\.lgPalette) private var palette
    @Environment(\.displayScale) private var displayScale
    @ObservedObject var model: AppModel

    private var hairline: CGFloat { 1.0 / max(1.0, displayScale) }

    var body: some View {
        ScrollView(.vertical, showsIndicators: false) {
            VStack(alignment: .leading, spacing: 14) {
                WorkspacePageHeader(
                    title: model.t(.navAccounts),
                    subtitle: model.t(.accountsSubtitle)
                ) {
                    HStack(spacing: 8) {
                        LinearPillBadge(
                            text: model.t(.accountEncryptedBadge),
                            symbol: "lock.fill",
                            tint: palette.textSecondary,
                            background: palette.surface,
                            borderColor: palette.secondaryControlBorder
                        )
                        Button {
                            Task { await model.refreshAccountsStatus() }
                        } label: {
                            HStack(spacing: 5) {
                                Image(systemName: "arrow.clockwise")
                                    .font(.system(size: 11))
                                Text(model.t(.accountRefreshAll))
                                    .lineLimit(1)
                            }
                            .fixedSize(horizontal: true, vertical: false)
                        }
                        .buttonStyle(LinearGhostButtonStyle(compact: true))
                        .fixedSize(horizontal: true, vertical: false)
                    }
                }

                if let banner = model.authActivityBanner {
                    HStack(spacing: 10) {
                        ProgressView().controlSize(.small)
                        Text(banner)
                            .font(.system(size: 12, weight: .medium))
                            .foregroundStyle(palette.textPrimary)
                        Spacer()
                    }
                    .padding(11)
                    .background(palette.accentSoft)
                    .clipShape(RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous))
                    .overlay(
                        RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous)
                            .strokeBorder(palette.accent.opacity(0.30), lineWidth: hairline)
                    )
                }

                ForEach(PlatformCategory.allCases) { category in
                    let groupAccounts = model.accounts.filter { $0.category == category }
                    if !groupAccounts.isEmpty {
                        VStack(alignment: .leading, spacing: 10) {
                            HStack(spacing: 6) {
                                Text(sectionTitle(for: category))
                                    .font(.system(size: 12, weight: .semibold))
                                    .foregroundStyle(palette.textSecondary)
                                LinearPillBadge(
                                    text: "\(groupAccounts.count)",
                                    tint: palette.textTertiary,
                                    background: palette.elevated
                                )
                                Spacer()
                            }

                            LazyVGrid(
                                columns: [
                                    GridItem(.flexible(), spacing: 12),
                                    GridItem(.flexible(), spacing: 12),
                                    GridItem(.flexible(), spacing: 12),
                                ],
                                spacing: 12
                            ) {
                                ForEach(groupAccounts) { account in
                                    accountCard(account)
                                }
                            }
                        }
                    }
                }
            }
            .padding(22)
        }
        .background(palette.canvas)
    }

    private func sectionTitle(for category: PlatformCategory) -> String {
        switch category {
        case .content: return model.t(.accountSectionContent)
        case .cloudDrive: return model.t(.accountSectionCloud)
        case .cloudBackup: return model.t(.accountSectionBackup)
        }
    }

    private func accountCard(_ account: PlatformAccountStatus) -> some View {
        let isActive = account.state == .connected && account.authKind != .noLoginNeeded
        return LinearSurfaceCard(elevated: false, highlighted: false, padding: 12) {
            VStack(alignment: .leading, spacing: 8) {
                // Linear Integrations 2-row header:
                // Row 1: Platform icon (left) + Status pill (right, never competes with brand name!)
                HStack(alignment: .center, spacing: 8) {
                    RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous)
                        .fill(isActive ? palette.accentSoft : palette.elevated)
                        .frame(width: 28, height: 28)
                        .overlay(
                            Image(systemName: account.symbolName)
                                .font(.system(size: 13, weight: .medium))
                                .foregroundStyle(isActive ? palette.accentText : palette.textSecondary)
                        )

                    Spacer(minLength: 6)

                    statusBadge(for: account)
                        .fixedSize()
                }

                // Row 2: Full-width Platform Name (1 line, ZERO truncation in EN or ZH!) + optional muted subtitle
                VStack(alignment: .leading, spacing: 2) {
                    Text(account.displayName(lang: model.lang))
                        .font(.system(size: 13, weight: .semibold))
                        .foregroundStyle(palette.textPrimary)
                        .lineLimit(1)
                    if !account.accountLabel.isEmpty {
                        Text(account.accountLabel)
                            .font(.system(size: 10.5))
                            .foregroundStyle(palette.textTertiary)
                            .lineLimit(1)
                    }
                }

                Text(account.detail(lang: model.lang))
                    .font(.system(size: 11.5))
                    .foregroundStyle(palette.textSecondary)
                    .lineSpacing(2)
                    .lineLimit(2)
                    .fixedSize(horizontal: false, vertical: true)
                    .frame(minHeight: 22, alignment: .topLeading)

                Spacer(minLength: 0)

                actionRow(for: account)
            }
            .frame(minHeight: 124, alignment: .topLeading)
        }
    }

    @ViewBuilder
    private func statusBadge(for account: PlatformAccountStatus) -> some View {
        if account.authKind == .noLoginNeeded {
            LinearPillBadge(
                text: model.t(.accountNoSignInBadge),
                tint: palette.textSecondary,
                background: palette.elevated
            )
        } else {
            switch account.state {
            case .connected:
                LinearPillBadge(
                    text: model.t(.accountConnected),
                    symbol: "checkmark.circle.fill",
                    tint: palette.greenText,
                    background: palette.greenSoft
                )
            case .disconnected:
                LinearPillBadge(
                    text: model.t(.accountDisconnected),
                    tint: palette.textSecondary,
                    background: palette.elevated
                )
            case .needsSetup:
                LinearPillBadge(
                    text: model.t(.accountNeedsSetup),
                    tint: palette.textSecondary,
                    background: palette.elevated
                )
            }
        }
    }

    /// Strictly state-honest, visually restrained actions:
    /// - Mega (`.noLoginNeeded`): calm muted info text (NOT a disabled-looking button box!)
    /// - PikPak (`.accountSignIn`): honest `"账号登录"` / `"Account Sign-In"` (NEVER fake QR!)
    /// - `.connected`: quiet secondary `管理 ▾` menu (`重新登录` / `退出登录` wired to real `auth logout`)
    /// - `.disconnected` / `.needsSetup`: refined Indigo-tinted bordered CTA (never 3 clashing solid bars!)
    @ViewBuilder
    private func actionRow(for account: PlatformAccountStatus) -> some View {
        if account.authKind == .noLoginNeeded {
            HStack(spacing: 5) {
                Image(systemName: "checkmark.shield")
                    .font(.system(size: 10.5))
                Text(model.t(.accountNoSignInNeeded))
                    .font(.system(size: 11, weight: .medium))
                    .lineLimit(1)
                Spacer(minLength: 0)
            }
            .foregroundStyle(palette.textTertiary)
            .frame(maxWidth: .infinity, minHeight: 26, alignment: .leading)
        } else {
            switch account.state {
            case .connected:
                Menu {
                    Button(model.t(.reloginAction)) {
                        triggerPrimaryAuth(for: account)
                    }
                    Divider()
                    Button(role: .destructive) {
                        model.disconnectAccount(key: account.key)
                    } label: {
                        Text(model.t(.disconnectAction))
                    }
                } label: {
                    HStack(spacing: 6) {
                        Image(systemName: "slider.horizontal.3")
                            .font(.system(size: 11))
                            .foregroundStyle(palette.textSecondary)
                        Text(model.t(.manageAction))
                            .font(.system(size: 11.5, weight: .medium))
                            .foregroundStyle(palette.textPrimary)
                            .lineLimit(1)
                        Spacer(minLength: 4)
                        Image(systemName: "chevron.down")
                            .font(.system(size: 9, weight: .semibold))
                            .foregroundStyle(palette.textSecondary)
                    }
                    .padding(.horizontal, 10)
                    .padding(.vertical, 5.5)
                    .frame(maxWidth: .infinity)
                    .background(palette.secondaryControlFill)
                    .clipShape(RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous))
                    .overlay(
                        RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous)
                            .strokeBorder(palette.secondaryControlBorder, lineWidth: palette.isDark ? hairline : 1.0)
                    )
                    .shadow(color: palette.isDark ? .clear : Color.black.opacity(0.04), radius: 2, y: 1)
                }
                .menuStyle(.button)
                .buttonStyle(.plain)
                .menuIndicator(.hidden)

            case .disconnected:
                Button {
                    triggerPrimaryAuth(for: account)
                } label: {
                    HStack(spacing: 5) {
                        Image(systemName: disconnectedSymbol(for: account))
                            .font(.system(size: 11))
                        Text(disconnectedLabel(for: account))
                            .lineLimit(1)
                    }
                    .frame(maxWidth: .infinity)
                }
                .buttonStyle(LinearSoftAccentButtonStyle(compact: true))

            case .needsSetup:
                Button {
                    triggerPrimaryAuth(for: account)
                } label: {
                    HStack(spacing: 5) {
                        Image(systemName: needsSetupSymbol(for: account))
                            .font(.system(size: 11))
                        Text(needsSetupLabel(for: account))
                            .lineLimit(1)
                    }
                    .frame(maxWidth: .infinity)
                }
                .buttonStyle(LinearSoftAccentButtonStyle(compact: true))
            }
        }
    }

    private func needsSetupSymbol(for account: PlatformAccountStatus) -> String {
        if account.key == "gdrive" && model.gdriveClientConfigured {
            return "person.badge.key"
        }
        if account.key == "telegram" && model.telegramAPIConfigured {
            return "qrcode.viewfinder"
        }
        return "slider.horizontal.3"
    }

    private func needsSetupLabel(for account: PlatformAccountStatus) -> String {
        if account.key == "gdrive" && model.gdriveClientConfigured {
            return model.lang.isChinese ? "授权 Google 账号" : "Sign in with Google"
        }
        if account.key == "telegram" && model.telegramAPIConfigured {
            return model.t(.qrLoginAction)
        }
        return model.t(.setupWizardAction)
    }

    private func disconnectedSymbol(for account: PlatformAccountStatus) -> String {
        switch account.authKind {
        case .weixinZeroF12: return "qrcode"
        case .qrLogin, .telegramDual: return "qrcode.viewfinder"
        case .accountSignIn: return "person.crop.circle"
        case .gdriveWizard: return "slider.horizontal.3"
        case .noLoginNeeded: return "checkmark.shield"
        }
    }

    private func disconnectedLabel(for account: PlatformAccountStatus) -> String {
        switch account.authKind {
        case .weixinZeroF12: return model.t(.weixinZeroF12Action)
        case .qrLogin, .telegramDual: return model.t(.qrLoginAction)
        case .accountSignIn: return model.t(.accountSignInAction)
        case .gdriveWizard: return model.t(.setupWizardAction)
        case .noLoginNeeded: return model.t(.accountNoSignInNeeded)
        }
    }

    private func triggerPrimaryAuth(for account: PlatformAccountStatus) {
        switch account.authKind {
        case .weixinZeroF12:
            Task { await model.triggerWeixinZeroF12Login() }
        case .qrLogin:
            model.startQRLogin(for: account.key)
        case .accountSignIn:
            Task { await model.startPikPakAccountSignIn() }
        case .telegramDual:
            if model.telegramAPIConfigured {
                model.startQRLogin(for: "telegram")
            } else {
                model.activeSheet = .telegramWizard
            }
        case .gdriveWizard:
            model.activeSheet = .gdriveWizard
        case .noLoginNeeded:
            break
        }
    }
}
