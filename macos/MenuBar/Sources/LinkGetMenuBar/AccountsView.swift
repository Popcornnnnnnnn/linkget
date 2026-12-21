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
                }

                // Stats-style Visual Account Readiness Overview (Ring Gauge + Segmented Breakdown Bar)
                accountReadinessSummaryCard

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

    private var accountReadinessSummaryCard: some View {
        let isZh = model.lang.isChinese
        let connectedCount = model.accounts.filter { $0.state == .connected && $0.authKind != .noLoginNeeded }.count
        let noLoginCount = model.accounts.filter { $0.authKind == .noLoginNeeded }.count
        let expiredCount = model.accounts.filter { $0.state == .expired }.count
        let setupCount = model.accounts.filter { $0.state == .needsSetup }.count
        let disconnectedCount = model.accounts.filter { $0.state == .disconnected }.count
        let readyTotal = connectedCount + noLoginCount
        let total = max(1, model.accounts.count)
        let ratio = Double(readyTotal) / Double(total)

        return LinearSurfaceCard(elevated: false, padding: 14) {
            VStack(alignment: .leading, spacing: 9) {
                HStack(alignment: .firstTextBaseline) {
                    Text(isZh ? "平台就绪状态" : "Platform Readiness")
                        .font(.system(size: 12.5, weight: .semibold))
                        .foregroundStyle(palette.textPrimary)
                    Text("\(readyTotal)/\(total)")
                        .font(.system(size: 12, weight: .semibold, design: .rounded))
                        .monospacedDigit()
                        .foregroundStyle(palette.textSecondary)
                    Spacer()
                    if expiredCount > 0 {
                        Text(isZh ? "\(expiredCount) 个账号已过期" : "\(expiredCount) expired")
                            .font(.system(size: 11.5, weight: .medium))
                            .foregroundStyle(palette.amberText)
                    } else {
                        Text(isZh ? "已登录 \(connectedCount) · 免登录 \(noLoginCount) · 待配置 \(setupCount) · 未连接 \(disconnectedCount)"
                             : "\(connectedCount) signed in · \(noLoginCount) open · \(setupCount) setup · \(disconnectedCount) disconnected")
                            .font(.system(size: 11))
                            .monospacedDigit()
                            .foregroundStyle(palette.textSecondary)
                    }
                }

                GeometryReader { geo in
                    ZStack(alignment: .leading) {
                        Capsule()
                            .fill(palette.isDark ? Color.white.opacity(0.09) : Color.black.opacity(0.07))
                        Capsule()
                            .fill(expiredCount > 0 ? palette.amber : palette.accent)
                            .frame(width: max(8, geo.size.width * CGFloat(ratio)))
                    }
                }
                .frame(height: 5)
            }
        }
    }

    private func accountCard(_ account: PlatformAccountStatus) -> some View {
        let isExpired = account.state == .expired
        return LinearSurfaceCard(elevated: false, highlighted: isExpired, padding: 12) {
            VStack(alignment: .leading, spacing: 8) {
                // Row 1: Calm monochrome icon container + Status pill
                HStack(alignment: .center, spacing: 8) {
                    Image(systemName: account.symbolName)
                        .font(.system(size: 13.5, weight: .medium))
                        .foregroundStyle(isExpired ? palette.amberText : palette.textPrimary)
                        .frame(width: 28, height: 28)
                        .background(
                            RoundedRectangle(cornerRadius: 7, style: .continuous)
                                .fill(isExpired ? palette.amberSoft : palette.elevated)
                        )
                        .overlay(
                            RoundedRectangle(cornerRadius: 7, style: .continuous)
                                .strokeBorder(isExpired ? palette.amber.opacity(0.30) : palette.border, lineWidth: hairline)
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
                            .font(.system(size: 10.5, weight: isExpired ? .medium : .regular))
                            .foregroundStyle(isExpired ? palette.amberText : palette.textTertiary)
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
