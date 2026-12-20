import LinkGetMenuBarCore
import SwiftUI

struct AccountsView: View {
    @Environment(\.lgPalette) private var palette
    @ObservedObject var model: AppModel

    var body: some View {
        ScrollView(.vertical, showsIndicators: false) {
            VStack(alignment: .leading, spacing: 16) {
                HStack(alignment: .firstTextBaseline) {
                    VStack(alignment: .leading, spacing: 3) {
                        Text(model.t(.navAccounts))
                            .font(.system(size: 18, weight: .semibold))
                            .foregroundStyle(palette.textPrimary)
                        Text(model.t(.accountsSubtitle))
                            .font(.system(size: 12))
                            .foregroundStyle(palette.textMuted)
                    }
                    Spacer()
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

                LazyVGrid(columns: [GridItem(.flexible(), spacing: 12), GridItem(.flexible(), spacing: 12), GridItem(.flexible(), spacing: 12)], spacing: 12) {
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
                HStack(spacing: 8) {
                    RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous)
                        .fill(account.state == .connected ? palette.accentSoft : palette.elevated)
                        .frame(width: 30, height: 30)
                        .overlay(
                            Image(systemName: account.symbolName)
                                .font(.system(size: 13, weight: .medium))
                                .foregroundStyle(account.state == .connected ? palette.accent : palette.textMuted)
                        )

                    VStack(alignment: .leading, spacing: 1) {
                        Text(account.displayName(lang: model.lang))
                            .font(.system(size: 13, weight: .semibold))
                            .foregroundStyle(palette.textPrimary)
                            .lineLimit(1)
                        if !account.accountLabel.isEmpty {
                            Text(account.accountLabel)
                                .font(.system(size: 10.5, design: .monospaced))
                                .foregroundStyle(palette.textMuted)
                                .lineLimit(1)
                        }
                    }
                    Spacer()
                }

                HStack(spacing: 6) {
                    statusPill(account.state)
                    if account.encryptedAtRest {
                        LinearPillBadge(
                            text: model.t(.accountEncryptedBadge),
                            symbol: "lock.fill",
                            tint: palette.textSubtle,
                            background: palette.elevated
                        )
                    }
                }

                Text(account.detail(lang: model.lang))
                    .font(.system(size: 11.5))
                    .foregroundStyle(palette.textMuted)
                    .lineLimit(2)
                    .frame(minHeight: 30, alignment: .topLeading)

                Spacer(minLength: 0)

                actionRow(for: account)
            }
            .frame(minHeight: 144, alignment: .topLeading)
        }
    }

    private func statusPill(_ state: AccountConnectionState) -> some View {
        switch state {
        case .connected:
            return LinearPillBadge(
                text: model.t(.accountConnected),
                symbol: "checkmark.circle.fill",
                tint: palette.green,
                background: palette.greenSoft
            )
        case .disconnected:
            return LinearPillBadge(
                text: model.t(.accountDisconnected),
                symbol: "circle",
                tint: palette.textMuted,
                background: palette.elevated
            )
        case .needsSetup:
            return LinearPillBadge(
                text: model.t(.accountNeedsSetup),
                symbol: "wrench.and.screwdriver",
                tint: palette.amber,
                background: palette.amberSoft
            )
        }
    }

    @ViewBuilder
    private func actionRow(for account: PlatformAccountStatus) -> some View {
        switch account.authKind {
        case .weixinZeroF12:
            Button {
                Task { await model.triggerWeixinZeroF12Login() }
            } label: {
                HStack(spacing: 5) {
                    Image(systemName: "qrcode")
                    Text(model.t(.weixinZeroF12Action))
                        .lineLimit(1)
                }
                .frame(maxWidth: .infinity)
            }
            .buttonStyle(LinearPrimaryButtonStyle(compact: true))

        case .qrLogin:
            Button {
                model.startQRLogin(for: account.key)
            } label: {
                HStack(spacing: 5) {
                    Image(systemName: "qrcode.viewfinder")
                    Text(model.t(.qrLoginAction))
                }
                .frame(maxWidth: .infinity)
            }
            .buttonStyle(LinearGhostButtonStyle(compact: true))

        case .telegramDual:
            HStack(spacing: 6) {
                Button {
                    model.startQRLogin(for: "telegram")
                } label: {
                    HStack(spacing: 4) {
                        Image(systemName: "qrcode")
                        Text(model.t(.qrLoginAction))
                    }
                    .frame(maxWidth: .infinity)
                }
                .buttonStyle(LinearPrimaryButtonStyle(compact: true))

                Button(model.t(.setupWizardAction)) {
                    model.activeSheet = .telegramWizard
                }
                .buttonStyle(LinearGhostButtonStyle(compact: true))
            }

        case .gdriveWizard:
            Button {
                model.activeSheet = .gdriveWizard
            } label: {
                HStack(spacing: 5) {
                    Image(systemName: "wand.and.stars")
                    Text(model.t(.setupWizardAction))
                }
                .frame(maxWidth: .infinity)
            }
            .buttonStyle(LinearGhostButtonStyle(compact: true))
        }
    }
}
