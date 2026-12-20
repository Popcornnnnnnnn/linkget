import LinkGetMenuBarCore
import SwiftUI
import UniformTypeIdentifiers

struct CloudBtTgView: View {
    @Environment(\.lgPalette) private var palette
    @ObservedObject var model: AppModel
    @State private var isTorrentDropTarget = false

    var body: some View {
        ScrollView(.vertical, showsIndicators: false) {
            VStack(alignment: .leading, spacing: 16) {
                headerBar
                subModeSwitcher

                switch model.cloudSubTab {
                case .pan:
                    panShareBrowser
                case .torrent:
                    torrentBrowser
                case .telegram:
                    telegramScanner
                }
            }
            .padding(22)
        }
        .background(palette.canvas)
    }

    private var headerBar: some View {
        VStack(alignment: .leading, spacing: 3) {
            Text(model.t(.navCloud))
                .font(.system(size: 18, weight: .semibold))
                .foregroundStyle(palette.textPrimary)
            Text(model.t(.cloudSubtitle))
                .font(.system(size: 12))
                .foregroundStyle(palette.textMuted)
        }
    }

    private var subModeSwitcher: some View {
        HStack(spacing: 4) {
            subTabButton(.pan, symbol: "cloud", title: model.t(.cloudTabPan))
            subTabButton(.torrent, symbol: "bolt.ring.closed", title: model.t(.cloudTabTorrent))
            subTabButton(.telegram, symbol: "paperplane", title: model.t(.cloudTabTelegram))
        }
        .padding(3)
        .background(palette.surface)
        .clipShape(RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous))
        .overlay(
            RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous)
                .stroke(palette.border, lineWidth: 1)
        )
    }

    private func subTabButton(_ tab: CloudSubTab, symbol: String, title: String) -> some View {
        let active = model.cloudSubTab == tab
        return Button {
            withAnimation(.easeOut(duration: 0.14)) {
                model.cloudSubTab = tab
            }
        } label: {
            HStack(spacing: 6) {
                Image(systemName: symbol)
                    .font(.system(size: 11.5))
                Text(title)
                    .font(.system(size: 12, weight: active ? .semibold : .medium))
            }
            .foregroundStyle(active ? palette.textPrimary : palette.textMuted)
            .frame(maxWidth: .infinity)
            .padding(.vertical, 6)
            .background(active ? palette.hover : Color.clear)
            .clipShape(RoundedRectangle(cornerRadius: LGRadius.xs, style: .continuous))
            .overlay(
                RoundedRectangle(cornerRadius: LGRadius.xs, style: .continuous)
                    .stroke(active ? palette.borderHover : Color.clear, lineWidth: 1)
            )
        }
        .buttonStyle(.plain)
    }

    // MARK: - 1. Cloud Drive Share Tree (Baidu / Quark / 123Pan / Mega / PikPak)

    private var panShareBrowser: some View {
        VStack(alignment: .leading, spacing: 14) {
            LinearSurfaceCard(elevated: false, padding: 12) {
                VStack(spacing: 10) {
                    HStack(spacing: 8) {
                        TextField(model.t(.cloudInputPlaceholder), text: $model.cloudInputURL)
                            .textFieldStyle(.plain)
                            .font(.system(size: 12.5))
                            .foregroundStyle(palette.textPrimary)
                            .padding(8)
                            .background(palette.elevated)
                            .clipShape(RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous))
                            .overlay(RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous).stroke(palette.border, lineWidth: 1))

                        TextField(model.t(.cloudPasscodePlaceholder), text: $model.cloudPasscode)
                            .textFieldStyle(.plain)
                            .font(.system(size: 12, design: .monospaced))
                            .foregroundStyle(palette.textPrimary)
                            .frame(width: 118)
                            .padding(8)
                            .background(palette.elevated)
                            .clipShape(RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous))
                            .overlay(RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous).stroke(palette.border, lineWidth: 1))

                        Button(model.t(.cloudParseButton)) {
                            Task { await model.parseCloudShare() }
                        }
                        .buttonStyle(LinearPrimaryButtonStyle(compact: true))
                    }

                    HStack(spacing: 8) {
                        Image(systemName: "magnifyingglass")
                            .font(.system(size: 11.5))
                            .foregroundStyle(palette.textSubtle)
                        TextField(model.t(.cloudSearchFilesPlaceholder), text: $model.cloudFileSearch)
                            .textFieldStyle(.plain)
                            .font(.system(size: 12))
                            .foregroundStyle(palette.textPrimary)
                        Spacer()
                        HStack(spacing: 6) {
                            ForEach(["Baidu", "Quark", "123Pan", "Mega", "PikPak"], id: \.self) { label in
                                Text(label)
                                    .font(.system(size: 10, weight: .medium))
                                    .foregroundStyle(palette.textSubtle)
                                    .padding(.horizontal, 6)
                                    .padding(.vertical, 2)
                                    .background(palette.elevated)
                                    .clipShape(Capsule())
                            }
                        }
                    }
                }
            }

            if let tree = model.cloudTree {
                let filteredFiles = tree.files.filter { file in
                    let q = model.cloudFileSearch.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
                    return q.isEmpty || file.name.lowercased().contains(q) || file.path.lowercased().contains(q)
                }

                LinearSurfaceCard(elevated: false, padding: 12) {
                    VStack(alignment: .leading, spacing: 10) {
                        HStack {
                            LinearPillBadge(text: tree.provider, symbol: "cloud", tint: palette.accent, background: palette.accentSoft)
                            Text(tree.shareTitle)
                                .font(.system(size: 13, weight: .semibold))
                                .foregroundStyle(palette.textPrimary)
                                .lineLimit(1)
                            if !tree.passcode.isEmpty {
                                LinearPillBadge(text: "\(model.t(.passcodeBadge)): \(tree.passcode)", tint: palette.green, background: palette.greenSoft)
                            }
                            Spacer()
                            Button("\(model.t(.downloadSelected)) (\(model.selectedCloudFileIndices.count))") {
                                model.downloadSelectedCloudFiles()
                            }
                            .buttonStyle(LinearPrimaryButtonStyle(compact: true))
                            .disabled(model.selectedCloudFileIndices.isEmpty)
                        }

                        LinearHairlineDivider()

                        VStack(spacing: 4) {
                            ForEach(filteredFiles) { file in
                                let checked = model.selectedCloudFileIndices.contains(file.index)
                                Button {
                                    if checked {
                                        model.selectedCloudFileIndices.remove(file.index)
                                    } else {
                                        model.selectedCloudFileIndices.insert(file.index)
                                    }
                                } label: {
                                    HStack(spacing: 10) {
                                        Image(systemName: checked ? "checkmark.square.fill" : "square")
                                            .font(.system(size: 12))
                                            .foregroundStyle(checked ? palette.accent : palette.textSubtle)
                                        Image(systemName: file.isDir ? "folder.fill" : "doc")
                                            .font(.system(size: 12))
                                            .foregroundStyle(file.isDir ? palette.amber : palette.textMuted)
                                        VStack(alignment: .leading, spacing: 1) {
                                            Text(file.name)
                                                .font(.system(size: 12, weight: .medium))
                                                .foregroundStyle(palette.textPrimary)
                                            Text(file.path)
                                                .font(.system(size: 10, design: .monospaced))
                                                .foregroundStyle(palette.textSubtle)
                                        }
                                        Spacer()
                                        Text(file.isDir ? "DIR" : ByteFormatting.formatBytes(file.sizeBytes))
                                            .font(.system(size: 11))
                                            .monospacedDigit()
                                            .foregroundStyle(palette.textMuted)
                                    }
                                    .padding(.horizontal, 8)
                                    .padding(.vertical, 6)
                                    .background(checked ? palette.elevated : Color.clear)
                                    .clipShape(RoundedRectangle(cornerRadius: LGRadius.xs, style: .continuous))
                                }
                                .buttonStyle(.plain)
                            }
                        }
                    }
                }
            }
        }
    }

    // MARK: - 2. BitTorrent / Magnet File Tree (Private Shield + Strict No-Seed)

    private var torrentBrowser: some View {
        VStack(alignment: .leading, spacing: 14) {
            LinearSurfaceCard(elevated: false, highlighted: isTorrentDropTarget, padding: 14) {
                HStack(spacing: 12) {
                    Image(systemName: "bolt.ring.closed")
                        .font(.system(size: 18))
                        .foregroundStyle(palette.accent)
                    VStack(alignment: .leading, spacing: 2) {
                        Text(model.t(.torrentDropLabel))
                            .font(.system(size: 12.5, weight: .medium))
                            .foregroundStyle(palette.textPrimary)
                        Text("magnet:? · .torrent · thunder://")
                            .font(.system(size: 11, design: .monospaced))
                            .foregroundStyle(palette.textSubtle)
                    }
                    Spacer()
                    LinearPillBadge(
                        text: model.t(.torrentNoSeedBadge),
                        symbol: "hand.raised.fill",
                        tint: palette.green,
                        background: palette.greenSoft
                    )
                }
            }
            .onDrop(of: [UTType.fileURL, UTType.plainText], isTargeted: $isTorrentDropTarget) { providers in
                model.handleDrop(providers: providers)
            }

            if let torrent = model.torrentResult {
                LinearSurfaceCard(elevated: false, padding: 12) {
                    VStack(alignment: .leading, spacing: 10) {
                        HStack(spacing: 8) {
                            VStack(alignment: .leading, spacing: 3) {
                                Text(torrent.name)
                                    .font(.system(size: 13.5, weight: .semibold))
                                    .foregroundStyle(palette.textPrimary)
                                Text("infohash: \(torrent.infoHash)")
                                    .font(.system(size: 10.5, design: .monospaced))
                                    .foregroundStyle(palette.textSubtle)
                            }
                            Spacer()
                            if torrent.isPrivate {
                                LinearPillBadge(
                                    text: model.t(.torrentPrivateShield),
                                    symbol: "lock.shield.fill",
                                    tint: palette.amber,
                                    background: palette.amberSoft
                                )
                            }
                            if torrent.noSeedEnforced {
                                LinearPillBadge(
                                    text: "0 B/s UP",
                                    symbol: "arrow.up.slash",
                                    tint: palette.green,
                                    background: palette.greenSoft
                                )
                            }
                        }

                        LinearHairlineDivider()

                        VStack(spacing: 4) {
                            ForEach(torrent.files) { file in
                                let checked = model.selectedTorrentIndices.contains(file.index)
                                Button {
                                    if checked {
                                        model.selectedTorrentIndices.remove(file.index)
                                    } else {
                                        model.selectedTorrentIndices.insert(file.index)
                                    }
                                } label: {
                                    HStack(spacing: 10) {
                                        Image(systemName: checked ? "checkmark.square.fill" : "square")
                                            .font(.system(size: 12))
                                            .foregroundStyle(checked ? palette.accent : palette.textSubtle)
                                        Text(file.path)
                                            .font(.system(size: 12, design: .monospaced))
                                            .foregroundStyle(palette.textPrimary)
                                            .lineLimit(1)
                                        Spacer()
                                        Text(ByteFormatting.formatBytes(file.sizeBytes))
                                            .font(.system(size: 11))
                                            .monospacedDigit()
                                            .foregroundStyle(palette.textMuted)
                                    }
                                    .padding(.horizontal, 8)
                                    .padding(.vertical, 6)
                                    .background(checked ? palette.elevated : Color.clear)
                                    .clipShape(RoundedRectangle(cornerRadius: LGRadius.xs, style: .continuous))
                                }
                                .buttonStyle(.plain)
                            }
                        }

                        HStack {
                            Text(ByteFormatting.formatBytes(torrent.totalBytes))
                                .font(.system(size: 11.5, weight: .medium))
                                .monospacedDigit()
                                .foregroundStyle(palette.textMuted)
                            Spacer()
                            Button("\(model.t(.downloadSelected)) (\(model.selectedTorrentIndices.count))") {
                                model.downloadSelectedTorrentFiles()
                            }
                            .buttonStyle(LinearPrimaryButtonStyle(compact: true))
                            .disabled(model.selectedTorrentIndices.isEmpty)
                        }
                    }
                }
            }
        }
    }

    // MARK: - 3. Telegram Channel Media Scanner (+ 1:1 Private DM Privacy Shield)

    private var telegramScanner: some View {
        VStack(alignment: .leading, spacing: 14) {
            // Privacy shield banner
            HStack(alignment: .top, spacing: 10) {
                Image(systemName: "checkmark.shield.fill")
                    .font(.system(size: 15))
                    .foregroundStyle(palette.green)
                VStack(alignment: .leading, spacing: 2) {
                    Text(model.t(.tgPrivacyShieldTitle))
                        .font(.system(size: 12.5, weight: .semibold))
                        .foregroundStyle(palette.textPrimary)
                    Text(model.t(.tgPrivacyShieldBody))
                        .font(.system(size: 11.5))
                        .foregroundStyle(palette.textSecondary)
                }
                Spacer()
            }
            .padding(12)
            .background(palette.greenSoft)
            .clipShape(RoundedRectangle(cornerRadius: LGRadius.md, style: .continuous))
            .overlay(
                RoundedRectangle(cornerRadius: LGRadius.md, style: .continuous)
                    .stroke(palette.green.opacity(0.35), lineWidth: 1)
            )

            LinearSurfaceCard(elevated: false, padding: 12) {
                HStack(spacing: 8) {
                    TextField(model.t(.tgScanPlaceholder), text: $model.tgTargetInput)
                        .textFieldStyle(.plain)
                        .font(.system(size: 12.5))
                        .foregroundStyle(palette.textPrimary)
                        .padding(8)
                        .background(palette.elevated)
                        .clipShape(RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous))
                        .overlay(RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous).stroke(palette.border, lineWidth: 1))

                    HStack(spacing: 3) {
                        ForEach(TelegramMediaFilter.allCases) { f in
                            let active = model.tgMediaFilter == f
                            Button {
                                model.tgMediaFilter = f
                            } label: {
                                Text(tgFilterLabel(f))
                                    .font(.system(size: 11, weight: active ? .semibold : .medium))
                                    .foregroundStyle(active ? palette.textPrimary : palette.textMuted)
                                    .padding(.horizontal, 8)
                                    .padding(.vertical, 5)
                                    .background(active ? palette.hover : Color.clear)
                                    .clipShape(RoundedRectangle(cornerRadius: LGRadius.xs, style: .continuous))
                            }
                            .buttonStyle(.plain)
                        }
                    }
                    .padding(2)
                    .background(palette.elevated)
                    .clipShape(RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous))
                    .overlay(RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous).stroke(palette.border, lineWidth: 1))

                    Button(model.t(.tgScanButton)) {
                        Task { await model.scanTelegramChannel() }
                    }
                    .buttonStyle(LinearPrimaryButtonStyle(compact: true))
                }
            }

            if let scan = model.tgScanResult {
                let items = scan.items.filter { item in
                    model.tgMediaFilter == .all || item.kind.lowercased() == model.tgMediaFilter.rawValue
                }

                LinearSurfaceCard(elevated: false, padding: 12) {
                    VStack(alignment: .leading, spacing: 10) {
                        HStack {
                            Text(scan.dialogTitle)
                                .font(.system(size: 13, weight: .semibold))
                                .foregroundStyle(palette.textPrimary)
                            Spacer()
                            Button("\(model.t(.downloadSelected)) (\(model.selectedTgIndices.count))") {
                                model.downloadSelectedTelegramItems()
                            }
                            .buttonStyle(LinearPrimaryButtonStyle(compact: true))
                            .disabled(model.selectedTgIndices.isEmpty)
                        }

                        LinearHairlineDivider()

                        VStack(spacing: 4) {
                            ForEach(items) { item in
                                let checked = model.selectedTgIndices.contains(item.index)
                                Button {
                                    if checked {
                                        model.selectedTgIndices.remove(item.index)
                                    } else {
                                        model.selectedTgIndices.insert(item.index)
                                    }
                                } label: {
                                    HStack(spacing: 10) {
                                        Image(systemName: checked ? "checkmark.square.fill" : "square")
                                            .font(.system(size: 12))
                                            .foregroundStyle(checked ? palette.accent : palette.textSubtle)
                                        Image(systemName: item.kind == "video" ? "film" : (item.kind == "audio" ? "waveform" : "doc"))
                                            .font(.system(size: 12))
                                            .foregroundStyle(palette.accent)
                                        VStack(alignment: .leading, spacing: 1) {
                                            Text(item.fileName)
                                                .font(.system(size: 12, weight: .medium))
                                                .foregroundStyle(palette.textPrimary)
                                            if !item.caption.isEmpty {
                                                Text(item.caption)
                                                    .font(.system(size: 10.5))
                                                    .foregroundStyle(palette.textMuted)
                                                    .lineLimit(1)
                                            }
                                        }
                                        Spacer()
                                        if !item.durationText.isEmpty {
                                            Text(item.durationText)
                                                .font(.system(size: 10.5))
                                                .monospacedDigit()
                                                .foregroundStyle(palette.textSubtle)
                                        }
                                        Text(ByteFormatting.formatBytes(item.sizeBytes))
                                            .font(.system(size: 11))
                                            .monospacedDigit()
                                            .foregroundStyle(palette.textMuted)
                                    }
                                    .padding(.horizontal, 8)
                                    .padding(.vertical, 6)
                                    .background(checked ? palette.elevated : Color.clear)
                                    .clipShape(RoundedRectangle(cornerRadius: LGRadius.xs, style: .continuous))
                                }
                                .buttonStyle(.plain)
                            }
                        }
                    }
                }
            }
        }
    }

    private func tgFilterLabel(_ f: TelegramMediaFilter) -> String {
        switch f {
        case .all: return model.t(.tgFilterAll)
        case .video: return model.t(.tgFilterVideo)
        case .audio: return model.t(.tgFilterAudio)
        case .document: return model.t(.tgFilterDocument)
        }
    }
}
