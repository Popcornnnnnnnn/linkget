import LinkGetMenuBarCore
import SwiftUI
import UniformTypeIdentifiers

struct CloudBtTgView: View {
    @Environment(\.lgPalette) private var palette
    @Environment(\.displayScale) private var displayScale
    @ObservedObject var model: AppModel
    @State private var isTorrentDropTarget = false
    @FocusState private var isCloudURLFocused: Bool

    private var hairline: CGFloat { 1.0 / max(1.0, displayScale) }

    var body: some View {
        ScrollView(.vertical, showsIndicators: false) {
            VStack(alignment: .leading, spacing: 16) {
                WorkspacePageHeader(
                    title: model.t(.navCloud),
                    subtitle: model.t(.cloudSubtitle)
                )

                LinearSegmentedControl(
                    options: [
                        LinearSegmentedOption(value: CloudSubTab.pan, title: model.t(.cloudTabPan), symbol: "cloud"),
                        LinearSegmentedOption(value: CloudSubTab.torrent, title: model.t(.cloudTabTorrent), symbol: "bolt.ring.closed"),
                        LinearSegmentedOption(value: CloudSubTab.telegram, title: model.t(.cloudTabTelegram), symbol: "paperplane"),
                    ],
                    selection: $model.cloudSubTab,
                    expand: true
                )

                if let diag = model.cloudDiagnosis {
                    ErrorDiagnosisCardView(
                        card: diag,
                        lang: model.lang,
                        compact: true,
                        onFix: { model.executeDiagnosisFix(diag) },
                        onCopyCommand: { model.copyToClipboard(diag.suggestedCommand) },
                        onDismiss: {
                            model.cloudDiagnosis = nil
                            model.cloudError = nil
                        }
                    )
                } else if let err = model.cloudError, !err.isEmpty {
                    HStack(spacing: 8) {
                        Image(systemName: "exclamationmark.triangle.fill")
                            .font(.system(size: 12))
                            .foregroundStyle(palette.amberText)
                        Text(err)
                            .font(.system(size: 11.5))
                            .foregroundStyle(palette.textPrimary)
                            .lineLimit(2)
                        Spacer()
                        Button {
                            model.cloudError = nil
                        } label: {
                            Image(systemName: "xmark")
                                .font(.system(size: 10, weight: .semibold))
                                .foregroundStyle(palette.textSecondary)
                        }
                        .buttonStyle(.plain)
                    }
                    .padding(10)
                    .background(palette.amberSoft)
                    .clipShape(RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous))
                    .overlay(
                        RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous)
                            .strokeBorder(palette.amber.opacity(0.35), lineWidth: hairline)
                    )
                }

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

    // MARK: - 1. Cloud Drive Share Tree (Baidu / Quark / 123Pan / Mega / PikPak)

    private var panShareBrowser: some View {
        VStack(alignment: .leading, spacing: 14) {
            LinearSurfaceCard(elevated: false, padding: 12) {
                VStack(alignment: .leading, spacing: 9) {
                    HStack(spacing: 8) {
                        LinearTextField(
                            placeholder: model.t(.cloudInputPlaceholder),
                            text: $model.cloudInputURL,
                            font: .system(size: 12.5),
                            onSubmit: { Task { await model.parseCloudShare() } }
                        )
                        .focused($isCloudURLFocused)
                        .padding(8)
                        .background(palette.isDark ? palette.elevated : palette.surface)
                        .clipShape(RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous))
                        .overlay(
                            RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous)
                                .strokeBorder(
                                    isCloudURLFocused ? palette.accentRing : palette.secondaryControlBorder,
                                    lineWidth: isCloudURLFocused ? 1.5 : (palette.isDark ? hairline : 1.0)
                                )
                        )

                        // Persistent "提取码" / "Passcode" prefix label inside passcode box
                        HStack(spacing: 6) {
                            Text(model.t(.passcodeBadge))
                                .font(.system(size: 11, weight: .medium))
                                .foregroundStyle(palette.textSecondary)
                                .fixedSize()
                            LinearTextField(
                                placeholder: model.t(.cloudPasscodePlaceholder),
                                text: $model.cloudPasscode,
                                font: .system(size: 12, design: .monospaced)
                            )
                        }
                        .frame(width: 146)
                        .padding(.horizontal, 8)
                        .padding(.vertical, 8)
                        .background(palette.isDark ? palette.elevated : palette.surface)
                        .clipShape(RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous))
                        .overlay(
                            RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous)
                                .strokeBorder(palette.secondaryControlBorder, lineWidth: palette.isDark ? hairline : 1.0)
                        )

                        Button(model.t(.cloudParseButton)) {
                            Task { await model.parseCloudShare() }
                        }
                        .buttonStyle(LinearPrimaryButtonStyle(compact: true))
                        .disabled(model.cloudInputURL.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
                    }

                    Text(model.lang.isChinese
                         ? "支持：百度网盘 · 夸克 · 123云盘 · Mega · PikPak"
                         : "Supports: Baidu Pan · Quark · 123Pan · Mega · PikPak")
                        .font(.system(size: 11))
                        .foregroundStyle(palette.textTertiary)
                        .lineLimit(1)
                }
            }

            if let tree = model.cloudTree {
                let filteredFiles = tree.files.filter { file in
                    let q = model.cloudFileSearch.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
                    return q.isEmpty || file.name.lowercased().contains(q) || file.path.lowercased().contains(q)
                }

                LinearSurfaceCard(elevated: false, padding: 12) {
                    VStack(alignment: .leading, spacing: 10) {
                        HStack(spacing: 8) {
                            LinearPillBadge(
                                text: LinkDetector.localizedSiteName(tree.provider, lang: model.lang),
                                symbol: "cloud",
                                tint: palette.accentText,
                                background: palette.accentSoft
                            )
                            Text(tree.shareTitle)
                                .font(.system(size: 13, weight: .semibold))
                                .foregroundStyle(palette.textPrimary)
                                .lineLimit(1)
                            if !tree.passcode.isEmpty {
                                let sep = model.lang.isChinese ? "：" : ": "
                                LinearPillBadge(
                                    text: "\(model.t(.passcodeBadge))\(sep)\(tree.passcode)",
                                    tint: palette.textSecondary,
                                    background: palette.elevated,
                                    borderColor: palette.border
                                )
                            }
                            Spacer(minLength: 6)

                            // Crisp recessed search box inside file-tree header (>= 5.0:1 placeholder contrast)
                            HStack(spacing: 6) {
                                Image(systemName: "magnifyingglass")
                                    .font(.system(size: 11))
                                    .foregroundStyle(palette.textSecondary)
                                LinearTextField(
                                    placeholder: model.t(.cloudSearchFilesPlaceholder),
                                    text: $model.cloudFileSearch,
                                    font: .system(size: 11.5)
                                )
                                .frame(width: 140)
                            }
                            .padding(.horizontal, 8)
                            .padding(.vertical, 5)
                            .background(palette.isDark ? palette.canvas : palette.elevated)
                            .clipShape(RoundedRectangle(cornerRadius: LGRadius.xs, style: .continuous))
                            .overlay(
                                RoundedRectangle(cornerRadius: LGRadius.xs, style: .continuous)
                                    .strokeBorder(palette.secondaryControlBorder, lineWidth: palette.isDark ? hairline : 1.0)
                            )

                            Button("\(model.t(.downloadSelected)) (\(model.selectedCloudFileIndices.count))") {
                                model.downloadSelectedCloudFiles()
                            }
                            .buttonStyle(LinearPrimaryButtonStyle(compact: true))
                            .disabled(model.selectedCloudFileIndices.isEmpty)
                        }

                        LinearHairlineDivider()

                        VStack(spacing: 4) {
                            ForEach(filteredFiles) { file in
                                let checked = file.selectIndex.map { model.selectedCloudFileIndices.contains($0) } ?? false
                                let expanded = model.expandedCloudFolders.contains(file.path)
                                HStack(spacing: 10) {
                                    // Downloadable files toggle by 1-based `selectIndex`; directories show disclosure chevron;
                                    // unmapped files (`selectIndex == nil`) render no checkbox and cannot be selected.
                                    if file.isDir {
                                        Image(systemName: expanded ? "chevron.down" : "chevron.right")
                                            .font(.system(size: 9.5, weight: .semibold))
                                            .foregroundStyle(palette.textTertiary)
                                            .frame(width: 18, height: 18)
                                    } else if file.isSelectable {
                                        Button {
                                            model.toggleCloudFileSelection(file)
                                        } label: {
                                            Image(systemName: checked ? "checkmark.square.fill" : "square")
                                                .font(.system(size: 12.5))
                                                .foregroundStyle(checked ? palette.accent : palette.textSecondary)
                                                .frame(width: 18, height: 18)
                                        }
                                        .buttonStyle(.plain)
                                    } else {
                                        Image(systemName: "minus")
                                            .font(.system(size: 10, weight: .medium))
                                            .foregroundStyle(palette.textTertiary)
                                            .frame(width: 18, height: 18)
                                    }

                                    // Row body: for folders, toggles folder disclosure; for selectable files, toggles 1-based `selectIndex`
                                    Button {
                                        if file.isDir {
                                            if expanded {
                                                model.expandedCloudFolders.remove(file.path)
                                            } else {
                                                model.expandedCloudFolders.insert(file.path)
                                            }
                                        } else if file.isSelectable {
                                            model.toggleCloudFileSelection(file)
                                        }
                                    } label: {
                                        HStack(spacing: 10) {
                                            Image(systemName: file.isDir ? (expanded ? "folder.fill.badge.minus" : "folder.fill") : "doc")
                                                .font(.system(size: 12.5))
                                                .foregroundStyle(file.isDir ? palette.accentText : palette.textSecondary)
                                                .frame(width: 20, alignment: .center)
                                            VStack(alignment: .leading, spacing: 1) {
                                                Text(file.name)
                                                    .font(.system(size: 12, weight: .medium))
                                                    .foregroundStyle(palette.textPrimary)
                                                    .lineLimit(1)
                                                let dirPath = directoryOnlyPath(file.path)
                                                if !dirPath.isEmpty {
                                                    Text(dirPath)
                                                        .font(.system(size: 10.5, design: .monospaced))
                                                        .foregroundStyle(palette.textTertiary)
                                                        .lineLimit(1)
                                                }
                                            }
                                            Spacer()
                                            if file.isDir {
                                                Text(model.t(.dirLabel))
                                                    .font(.system(size: 11))
                                                    .foregroundStyle(palette.textSecondary)
                                            } else {
                                                Text(ByteFormatting.formatBytes(file.sizeBytes))
                                                    .font(.system(size: 11))
                                                    .monospacedDigit()
                                                    .foregroundStyle(palette.textSecondary)
                                            }
                                        }
                                        .contentShape(Rectangle())
                                    }
                                    .buttonStyle(.plain)
                                    .disabled(!file.isDir && !file.isSelectable)
                                }
                                .padding(.horizontal, 8)
                                .padding(.vertical, 6.5)
                                .background(checked ? palette.elevated : Color.clear)
                                .clipShape(RoundedRectangle(cornerRadius: LGRadius.xs, style: .continuous))
                            }
                        }
                    }
                }
            } else {
                LinearSurfaceCard(elevated: false, padding: 12) {
                    LinearEmptyState(
                        symbol: "cloud",
                        message: model.lang.isChinese ? "粘贴网盘分享链接并点击「解析文件树」查看内容" : "Paste a cloud share link and click Parse Tree"
                    )
                }
            }
        }
    }

    private func directoryOnlyPath(_ fullPath: String) -> String {
        let dir = (fullPath as NSString).deletingLastPathComponent
        return dir.isEmpty ? "/" : dir
    }

    // MARK: - 2. BitTorrent / Magnet File Tree (Private Shield + Strict No-Seed)

    private var torrentBrowser: some View {
        VStack(alignment: .leading, spacing: 14) {
            LinearSurfaceCard(elevated: false, highlighted: isTorrentDropTarget, padding: 14) {
                HStack(spacing: 12) {
                    Image(systemName: "bolt.ring.closed")
                        .font(.system(size: 18))
                        .foregroundStyle(palette.accentText)
                    VStack(alignment: .leading, spacing: 2) {
                        Text(model.t(.torrentDropLabel))
                            .font(.system(size: 12.5, weight: .medium))
                            .foregroundStyle(palette.textPrimary)
                        Text("magnet:? · .torrent · thunder://")
                            .font(.system(size: 11, design: .monospaced))
                            .foregroundStyle(palette.textTertiary)
                    }
                    Spacer()
                    LinearPillBadge(
                        text: model.t(.torrentNoSeedBadge),
                        symbol: "hand.raised.fill",
                        tint: palette.greenText,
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
                                    .foregroundStyle(palette.textTertiary)
                            }
                            Spacer()
                            if torrent.isPrivate {
                                LinearPillBadge(
                                    text: model.t(.torrentPrivateShield),
                                    symbol: "lock.shield.fill",
                                    tint: palette.amberText,
                                    background: palette.amberSoft
                                )
                            }
                            if torrent.noSeedEnforced {
                                LinearPillBadge(
                                    text: "0 B/s UP",
                                    symbol: "arrow.up.slash",
                                    tint: palette.greenText,
                                    background: palette.greenSoft
                                )
                            }
                        }

                        LinearHairlineDivider()

                        VStack(spacing: 4) {
                            ForEach(torrent.files) { file in
                                let selIdx = file.selectIndex
                                let checked = selIdx.map { model.selectedTorrentIndices.contains($0) } ?? false
                                Button {
                                    guard let selIdx else { return }
                                    if checked {
                                        model.selectedTorrentIndices.remove(selIdx)
                                    } else {
                                        model.selectedTorrentIndices.insert(selIdx)
                                    }
                                } label: {
                                    HStack(spacing: 10) {
                                        Image(systemName: checked ? "checkmark.square.fill" : "square")
                                            .font(.system(size: 12))
                                            .foregroundStyle(checked ? palette.accent : palette.textSecondary)
                                        Text(file.path)
                                            .font(.system(size: 12, design: .monospaced))
                                            .foregroundStyle(palette.textPrimary)
                                            .lineLimit(1)
                                        Spacer()
                                        Text(ByteFormatting.formatBytes(file.sizeBytes))
                                            .font(.system(size: 11))
                                            .monospacedDigit()
                                            .foregroundStyle(palette.textSecondary)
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
                                .foregroundStyle(palette.textSecondary)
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
            HStack(alignment: .top, spacing: 10) {
                Image(systemName: "checkmark.shield.fill")
                    .font(.system(size: 15))
                    .foregroundStyle(palette.greenText)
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
                    .strokeBorder(palette.green.opacity(0.32), lineWidth: hairline)
            )

            LinearSurfaceCard(elevated: false, padding: 12) {
                HStack(spacing: 8) {
                    LinearTextField(
                        placeholder: model.t(.tgScanPlaceholder),
                        text: $model.tgTargetInput,
                        font: .system(size: 12.5),
                        onSubmit: { Task { await model.scanTelegramChannel() } }
                    )
                    .padding(8)
                    .background(palette.isDark ? palette.elevated : palette.surface)
                    .clipShape(RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous))
                    .overlay(
                        RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous)
                            .strokeBorder(palette.secondaryControlBorder, lineWidth: palette.isDark ? hairline : 1.0)
                    )

                    LinearSegmentedControl(
                        options: TelegramMediaFilter.allCases.map { f in
                            LinearSegmentedOption(value: f, title: tgFilterLabel(f))
                        },
                        selection: $model.tgMediaFilter,
                        compact: true
                    )

                    Button(model.t(.tgScanButton)) {
                        Task { await model.scanTelegramChannel() }
                    }
                    .buttonStyle(LinearPrimaryButtonStyle(compact: true))
                    .disabled(model.tgTargetInput.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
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
                                            .foregroundStyle(checked ? palette.accent : palette.textSecondary)
                                        Image(systemName: item.kind == "video" ? "film" : (item.kind == "audio" ? "waveform" : "doc"))
                                            .font(.system(size: 12))
                                            .foregroundStyle(palette.accentText)
                                            .frame(width: 20, alignment: .center)
                                        VStack(alignment: .leading, spacing: 1) {
                                            Text(item.fileName)
                                                .font(.system(size: 12, weight: .medium))
                                                .foregroundStyle(palette.textPrimary)
                                            if !item.caption.isEmpty {
                                                Text(item.caption)
                                                    .font(.system(size: 10.5))
                                                    .foregroundStyle(palette.textSecondary)
                                                    .lineLimit(1)
                                            }
                                        }
                                        Spacer()
                                        if !item.durationText.isEmpty {
                                            Text(item.durationText)
                                                .font(.system(size: 10.5))
                                                .monospacedDigit()
                                                .foregroundStyle(palette.textTertiary)
                                        }
                                        Text(ByteFormatting.formatBytes(item.sizeBytes))
                                            .font(.system(size: 11))
                                            .monospacedDigit()
                                            .foregroundStyle(palette.textSecondary)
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
