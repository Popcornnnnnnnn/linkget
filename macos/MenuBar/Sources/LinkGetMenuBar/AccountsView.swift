import LinkGetMenuBarCore
import SwiftUI

struct AccountsView: View {
    @Environment(\.lgPalette) private var palette
    @Environment(\.displayScale) private var displayScale
    @ObservedObject var model: AppModel

    private var hairline: CGFloat { 1.0 / max(1.0, displayScale) }

    var body: some View {
        ScrollView(.vertical, showsIndicators: false) {
            VStack(alignment: .leading, spacing: 16) {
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
                            borderColor: palette.border
                        )
                        Button {
                            Task { await model.refreshAccountsStatus() }
                        } label: {
                            HStack(spacing: 5) {
                                Image(systemName: "arrow.clockwise")
                                    .font(.system(size: 11))
                                Text(model.t(.accountRefreshAll))
                            }
                        }
                        .buttonStyle(LinearGhostButtonStyle(compact: true))
                    }
                }

                LazyVGrid(
                    columns: [
                        GridItem(.flexible(), spacing: 12),
                        GridItem(.flexible(), spacing: 12),
                        GridItem(.flexible(), spacing: 12),
                    ],
                    spacing: 12
                ) {
                    ForEach(model.accounts) { account in
                        accountCard(account)
                    }
                }
            }
            .padding(22)
        }
        .background(palette.canvas)
    }

    private func accountCard(_ account: PlatformAccountStatus) -> some View {
        LinearSurfaceCard(elevated: false, highlighted: false, padding: 14) {
            VStack(alignment: .leading, spacing: 10) {
                // Uniform 36pt header block so cards without accountLabel align horizontally with neighbors
                HStack(alignment: .top, spacing: 9) {
                    RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous)
                        .fill(account.state == .connected ? palette.accentSoft : palette.elevated)
                        .frame(width: 32, height: 32)
                        .overlay(
                            Image(systemName: account.symbolName)
                                .font(.system(size: 13.5, weight: .medium))
                                .foregroundStyle(account.state == .connected ? palette.accentText : palette.textSecondary)
                        )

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
                    Spacer(minLength: 4)
                }
                .frame(minHeight: 36, alignment: .top)

                statusPill(account.state)

                Text(account.detail(lang: model.lang))
                    .font(.system(size: 11.5))
                    .foregroundStyle(palette.textSecondary)
                    .lineSpacing(2)
                    .lineLimit(2)
                    .fixedSize(horizontal: false, vertical: true)
                    .frame(minHeight: 32, alignment: .topLeading)

                Spacer(minLength: 0)

                actionRow(for: account)
            }
            .frame(minHeight: 146, alignment: .topLeading)
        }
    }

    private func statusPill(_ state: AccountConnectionState) -> some View {
        switch state {
        case .connected:
            return LinearPillBadge(
                text: model.t(.accountConnected),
                symbol: "checkmark.circle.fill",
                tint: palette.greenText,
                background: palette.greenSoft
            )
        case .disconnected:
            return LinearPillBadge(
                text: model.t(.accountDisconnected),
                symbol: "circle",
                tint: palette.textSecondary,
                background: palette.elevated
            )
        case .needsSetup:
            return LinearPillBadge(
                text: model.t(.accountNeedsSetup),
                symbol: "wrench.and.screwdriver",
                tint: palette.amberText,
                background: palette.amberSoft
            )
        }
    }

    /// Strictly state-honest actions:
    /// - `.connected` -> quiet secondary Manage menu (Sign In Again / Sign Out)
    /// - `.disconnected` -> prominent Indigo QR Sign-In CTA
    /// - `.needsSetup` -> prominent Indigo Set Up CTA
    @ViewBuilder
    private func actionRow(for account: PlatformAccountStatus) -> some View {
        switch account.state {
        case .connected:
            if account.key == "mega" {
                HStack(spacing: 5) {
                    Image(systemName: "checkmark.shield")
                        .font(.system(size: 11))
                    Text(model.lang.isChinese ? "公开分享免登录" : "Ready Without Sign-In")
                        .font(.system(size: 11, weight: .medium))
                        .lineLimit(1)
                }
                .foregroundStyle(palette.textTertiary)
                .frame(maxWidth: .infinity)
                .padding(.vertical, 5)
                .background(palette.elevated.opacity(0.7))
                .clipShape(RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous))
            } else {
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
                    Label {
                        Text(model.t(.manageAction))
                            .font(.system(size: 11.5, weight: .medium))
                            .foregroundStyle(palette.textPrimary)
                    } icon: {
                        Image(systemName: "slider.horizontal.3")
                            .font(.system(size: 10.5))
                            .foregroundStyle(palette.textSecondary)
                    }
                }
                .menuStyle(.borderlessButton)
                .menuIndicator(.visible)
                .padding(.horizontal, 10)
                .padding(.vertical, 5)
                .frame(maxWidth: .infinity)
                .background(palette.isDark ? palette.elevated : palette.surface)
                .clipShape(RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous))
                .overlay(
                    RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous)
                        .strokeBorder(palette.border, lineWidth: hairline)
                )
            }

        case .disconnected:
            Button {
                triggerPrimaryAuth(for: account)
            } label: {
                HStack(spacing: 5) {
                    Image(systemName: account.authKind == .weixinZeroF12 ? "qrcode" : "qrcode.viewfinder")
                        .font(.system(size: 11))
                    Text(account.authKind == .weixinZeroF12 ? model.t(.weixinZeroF12Action) : model.t(.qrLoginAction))
                        .lineLimit(1)
                }
                .frame(maxWidth: .infinity)
            }
            .buttonStyle(LinearPrimaryButtonStyle(compact: true))

        case .needsSetup:
            if account.authKind == .telegramDual {
                HStack(spacing: 6) {
                    Button {
                        model.activeSheet = .telegramWizard
                    } label: {
                        HStack(spacing: 4) {
                            Image(systemName: "wand.and.stars")
                                .font(.system(size: 10.5))
                            Text(model.t(.setupWizardAction))
                                .lineLimit(1)
                        }
                        .frame(maxWidth: .infinity)
                    }
                    .buttonStyle(LinearPrimaryButtonStyle(compact: true))

                    Button(model.t(.qrLoginAction)) {
                        model.startQRLogin(for: "telegram")
                    }
                    .buttonStyle(LinearGhostButtonStyle(compact: true))
                }
            } else {
                Button {
                    triggerPrimaryAuth(for: account)
                } label: {
                    HStack(spacing: 5) {
                        Image(systemName: "wand.and.stars")
                            .font(.system(size: 11))
                        Text(model.t(.setupWizardAction))
                            .lineLimit(1)
                    }
                    .frame(maxWidth: .infinity)
                }
                .buttonStyle(LinearPrimaryButtonStyle(compact: true))
            }
        }
    }

    private func triggerPrimaryAuth(for account: PlatformAccountStatus) {
        switch account.authKind {
        case .weixinZeroF12:
            Task { await model.triggerWeixinZeroF12Login() }
        case .qrLogin:
            model.startQRLogin(for: account.key)
        case .telegramDual:
            model.activeSheet = .telegramWizard
        case .gdriveWizard:
            model.activeSheet = .gdriveWizard
        }
    }
}
