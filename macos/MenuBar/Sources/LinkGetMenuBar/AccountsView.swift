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
                HStack(spacing: 8) {
                    Spacer()
                    LinearPillBadge(
                        text: model.t(.accountEncryptedBadge),
                        symbol: "lock.fill",
                        tint: palette.textSecondary,
                        background: palette.surface,
                        borderColor: palette.secondaryControlBorder
                    )
                    Button {
                        Task { await model.refreshAccountsStatus(verify: true) }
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

                // Prominent actionable alert whenever one or more saved sessions have expired
                let expiredAccounts = model.accounts.filter { $0.state == .expired }
                if !expiredAccounts.isEmpty {
                    expiredWarningBanner(accounts: expiredAccounts)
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
                        VStack(alignment: .leading, spacing: 0) {
                            Text(sectionTitle(for: category))
                                .font(.system(size: 12, weight: .semibold))
                                .foregroundStyle(palette.textSecondary)
                                .padding(.bottom, 6)
                            ForEach(groupAccounts) { account in
                                LinearHairlineDivider()
                                accountRow(account)
                            }
                        }
                    }
                }
            }
            .padding(.horizontal, 22)
            .padding(.vertical, 14)
        }
        .background(palette.canvas)
        .task {
            if !model.isHeadlessCapture {
                await model.refreshAccountsStatus(verify: true)
            }
        }
    }

    private func expiredWarningBanner(accounts expired: [PlatformAccountStatus]) -> some View {
        let isZh = model.lang.isChinese
        let names = expired.map { $0.displayName(lang: model.lang) }.joined(separator: isZh ? "、" : ", ")
        return HStack(spacing: 10) {
            Image(systemName: "exclamationmark.triangle.fill")
                .font(.system(size: 14))
                .foregroundStyle(Color(hex: 0xFF9F0A))
            VStack(alignment: .leading, spacing: 2) {
                Text(isZh ? "\(names) 登录态已过期" : "\(names) session expired")
                    .font(.system(size: 12.5, weight: .semibold))
                    .foregroundStyle(palette.textPrimary)
                Text(isZh ? "当前凭据已失效，请重新扫码登录以恢复下载。" : "Saved credentials are no longer valid. Sign in again to restore downloads.")
                    .font(.system(size: 11.5))
                    .foregroundStyle(palette.textSecondary)
            }
            Spacer(minLength: 8)
            if let first = expired.first {
                Button {
                    triggerPrimaryAuth(for: first)
                } label: {
                    Text(isZh ? "立即重登" : "Re-sign In")
                        .lineLimit(1)
                }
                .buttonStyle(LinearPrimaryButtonStyle(compact: true))
            }
        }
        .padding(12)
        .background(palette.amberSoft)
        .clipShape(RoundedRectangle(cornerRadius: LGRadius.md, style: .continuous))
        .overlay(
            RoundedRectangle(cornerRadius: LGRadius.md, style: .continuous)
                .strokeBorder(Color(hex: 0xFF9F0A).opacity(0.45), lineWidth: 1.0)
        )
    }

    private func sectionTitle(for category: PlatformCategory) -> String {
        switch category {
        case .content: return model.t(.accountSectionContent)
        case .cloudDrive: return model.t(.accountSectionCloud)
        case .cloudBackup: return model.t(.accountSectionBackup)
        }
    }

    private func accountRow(_ account: PlatformAccountStatus) -> some View {
        HStack(spacing: 12) {
            Image(systemName: account.symbolName)
                .frame(width: 20)
                .foregroundStyle(palette.textSecondary)
            VStack(alignment: .leading, spacing: 1) {
                Text(account.displayName(lang: model.lang))
                    .font(.system(size: 13, weight: .medium))
                    .foregroundStyle(palette.textPrimary)
                if !account.accountLabel.isEmpty {
                    Text(account.accountLabel)
                        .font(.system(size: 10.5))
                        .foregroundStyle(palette.textSecondary)
                        .lineLimit(1)
                }
            }.frame(width: 130, alignment: .leading)
            Text(account.detail(lang: model.lang))
                .font(.system(size: 11.5))
                .foregroundStyle(palette.textSecondary)
                .fixedSize(horizontal: false, vertical: true)
            Spacer(minLength: 0)
            if account.authKind != .noLoginNeeded { statusBadge(for: account).fixedSize() }
            actionRow(for: account).frame(width: 144)
        }
        .frame(minHeight: 43)
    }

    @ViewBuilder
    private func statusBadge(for account: PlatformAccountStatus) -> some View {
        switch account.state {
        case .connected:
            LinearPillBadge(
                text: model.t(.accountConnected),
                symbol: "checkmark.circle.fill",
                tint: palette.greenText,
                background: palette.greenSoft
            )
        case .expired:
            LinearPillBadge(
                text: model.t(.accountExpired),
                symbol: "exclamationmark.triangle.fill",
                tint: palette.amberText,
                background: palette.amberSoft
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

            case .expired:
                Button {
                    triggerPrimaryAuth(for: account)
                } label: {
                    HStack(spacing: 5) {
                        Image(systemName: "arrow.clockwise")
                            .font(.system(size: 11, weight: .semibold))
                        Text(model.t(.reloginAction))
                            .lineLimit(1)
                    }
                    .frame(maxWidth: .infinity)
                }
                .buttonStyle(LinearPrimaryButtonStyle(compact: true))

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
