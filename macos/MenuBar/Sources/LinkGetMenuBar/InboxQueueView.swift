import LinkGetMenuBarCore
import SwiftUI
import UniformTypeIdentifiers

struct InboxQueueView: View {
    @Environment(\.lgPalette) private var palette
    @Environment(\.displayScale) private var displayScale
    @ObservedObject var model: AppModel
    @FocusState private var isURLFocused: Bool
    @State private var showAllFormats: Bool = false

    private var hairline: CGFloat { 1.0 / max(1.0, displayScale) }

    var body: some View {
        ScrollView(.vertical, showsIndicators: false) {
            VStack(alignment: .leading, spacing: 14) {
                WorkspacePageHeader(
                    title: model.t(.navInbox),
                    subtitle: model.t(.inboxSubtitle)
                ) {
                    Button {
                        Task { await model.scanClipboardQR() }
                    } label: {
                        HStack(spacing: 5) {
                            Image(systemName: "qrcode.viewfinder")
                                .font(.system(size: 11.5))
                            Text(model.t(.scanClipboardQR))
                        }
                    }
                    .buttonStyle(LinearGhostButtonStyle(compact: true))
                }

                inboxStatsStrip

                quickCaptureCard

                if let diag = model.activeDiagnosis {
                    ErrorDiagnosisCardView(
                        card: diag,
                        lang: model.lang,
                        compact: false,
                        linkedTaskTitle: model.activeDiagnosisTaskTitle,
                        onFix: { model.executeDiagnosisFix(diag) },
                        onCopyCommand: { model.copyToClipboard(diag.suggestedCommand) },
                        onDismiss: {
                            model.activeDiagnosis = nil
                            model.activeDiagnosisTaskTitle = nil
                        }
                    )
                } else if let inspectErr = model.inspectError, !inspectErr.isEmpty {
                    HStack(spacing: 8) {
                        Image(systemName: "exclamationmark.triangle.fill")
                            .font(.system(size: 12))
                            .foregroundStyle(palette.amberText)
                        Text(inspectErr)
                            .font(.system(size: 11.5))
                            .foregroundStyle(palette.textPrimary)
                            .lineLimit(2)
                        Spacer()
                        Button {
                            model.inspectError = nil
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

                if model.isInspectBoundToCurrentURL, let summary = model.inspectSummary {
                    tabbedInspectorSection(summary)
                }

                downloadQueueSection
            }
            .padding(22)
        }
        .background(palette.canvas)
    }

    // MARK: - Stats-Style Visual Telemetry Strip

    private var inboxStatsStrip: some View {
        let isZh = model.lang.isChinese
        let activeCount = model.state.activeTaskCount
        let completedCount = model.state.tasks.filter { $0.status == .completed }.count
        let savedTotal = model.state.history.count
        let readyAccounts = model.accounts.filter { $0.state == .connected }.count

        return HStack(spacing: 10) {
            inboxKpiTile(
                symbol: "arrow.down.circle.fill",
                color: Color(hex: 0x007AFF),
                label: isZh ? "进行中任务" : "Active Tasks",
                value: "\(activeCount)",
                sub: activeCount > 0 ? (isZh ? "实时下载中" : "Downloading") : (isZh ? "随时待命" : "Idle")
            )
            inboxKpiTile(
                symbol: "checkmark.circle.fill",
                color: Color(hex: 0x34C759),
                label: isZh ? "本次已完成" : "Completed",
                value: "\(completedCount)",
                sub: model.options.destination == .photos
                    ? (isZh ? "默认入照片" : "To Photos")
                    : (isZh ? "默认入文件夹" : "To Folder")
            )
            inboxKpiTile(
                symbol: "books.vertical.fill",
                color: Color(hex: 0xFF9500),
                label: isZh ? "本地媒体库" : "Library Items",
                value: "\(savedTotal)",
                sub: isZh ? "全文可检索" : "Searchable"
            )
            inboxKpiTile(
                symbol: "person.crop.circle.badge.checkmark",
                color: Color(hex: 0xAF52DE),
                label: isZh ? "已就绪平台" : "Platforms Ready",
                value: "\(readyAccounts)/\(model.accounts.count)",
                sub: isZh ? "钥匙串加密" : "Keychain"
            )
        }
    }

    private func inboxKpiTile(symbol: String, color: Color, label: String, value: String, sub: String) -> some View {
        LinearSurfaceCard(elevated: false, padding: 11) {
            HStack(spacing: 10) {
                MacIconTile(symbol: symbol, color: color, size: 30, iconScale: 0.48)
                VStack(alignment: .leading, spacing: 1) {
                    Text(label)
                        .font(.system(size: 10.5, weight: .medium))
                        .foregroundStyle(palette.textSecondary)
                        .lineLimit(1)
                    HStack(alignment: .firstTextBaseline, spacing: 5) {
                        Text(value)
                            .font(.system(size: 15, weight: .bold, design: .rounded))
                            .monospacedDigit()
                            .foregroundStyle(palette.textPrimary)
                        Text(sub)
                            .font(.system(size: 10))
                            .foregroundStyle(palette.textTertiary)
                            .lineLimit(1)
                    }
                }
                Spacer(minLength: 0)
            }
        }
        .frame(maxWidth: .infinity)
    }

    // MARK: - Quick Capture Command Card

    private var quickCaptureCard: some View {
        LinearSurfaceCard(elevated: false, highlighted: model.isDropTargeted, padding: 14) {
            VStack(alignment: .leading, spacing: 11) {
                if let pending = model.state.pendingClipboardLink, pending.url != model.urlInput {
                    let localizedSite = pending.localizedSiteName(lang: model.lang)
                    let bannerText = model.lang.isChinese
                        ? "剪贴板中检测到\(localizedSite)链接"
                        : "\(localizedSite) link detected on clipboard"
                    let buttonLabel = model.urlInput.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
                        ? (model.lang.isChinese ? "一键填入" : "Paste")
                        : model.t(.useClipboardAction)

                    HStack(spacing: 8) {
                        Circle()
                            .fill(palette.accent)
                            .frame(width: 6, height: 6)
                        Text(bannerText)
                            .font(.system(size: 11.5, weight: .medium))
                            .foregroundStyle(palette.textPrimary)
                            .lineLimit(1)
                        Text(pending.url)
                            .font(.system(size: 11, design: .monospaced))
                            .foregroundStyle(palette.textSecondary)
                            .lineLimit(1)
                            .truncationMode(.middle)
                        Spacer(minLength: 6)
                        Button {
                            model.applyPendingClipboardLink()
                        } label: {
                            Text(buttonLabel)
                                .font(.system(size: 10.5, weight: .semibold))
                                .foregroundStyle(palette.accentText)
                                .padding(.horizontal, 10)
                                .padding(.vertical, 3.5)
                                .background(Capsule().fill(palette.isDark ? palette.accent.opacity(0.24) : palette.surface))
                                .overlay(
                                    Capsule()
                                        .strokeBorder(palette.accent.opacity(0.35), lineWidth: hairline)
                                )
                                .clipShape(Capsule())
                        }
                        .buttonStyle(.plain)
                    }
                    .padding(.horizontal, 10)
                    .padding(.vertical, 6.5)
                    .background(palette.accentSoft)
                    .clipShape(RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous))
                    .overlay(
                        RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous)
                            .strokeBorder(palette.accent.opacity(0.26), lineWidth: hairline)
                    )
                }

                HStack(spacing: 8) {
                    Image(systemName: model.detectedInputLink?.symbolName ?? "link")
                        .font(.system(size: 13.5, weight: .medium))
                        .foregroundStyle(model.detectedInputLink != nil ? palette.accentText : palette.textTertiary)

                    LinearTextField(
                        placeholder: model.t(.inputPlaceholder),
                        text: $model.urlInput,
                        font: .system(size: 13),
                        onSubmit: { model.startQuickSave() }
                    )
                    .focused($isURLFocused)

                    if let detected = model.detectedInputLink {
                        LinearPillBadge(
                            text: detected.localizedSiteName(lang: model.lang),
                            symbol: detected.symbolName,
                            tint: palette.accentText,
                            background: palette.accentSoft
                        )
                        if let code = detected.passcode {
                            LinearPillBadge(
                                text: "\(model.t(.passcodeBadge)): \(code)",
                                tint: palette.textSecondary,
                                background: palette.surface,
                                borderColor: palette.border
                            )
                        }
                    }

                    Button(model.t(.inspectFormats)) {
                        Task { await model.runInspect() }
                    }
                    .buttonStyle(LinearGhostButtonStyle(compact: true))
                    .disabled(model.currentNormalizedURL.isEmpty)

                    Button {
                        model.startQuickSave()
                    } label: {
                        HStack(spacing: 5) {
                            Image(systemName: "arrow.down.circle.fill")
                                .font(.system(size: 12))
                            Text(model.primarySaveButtonTitle)
                                .lineLimit(1)
                        }
                    }
                    .buttonStyle(LinearPrimaryButtonStyle(compact: true))
                    .disabled(!model.canStartQuickSave)
                }
                .padding(.horizontal, 10)
                .padding(.vertical, 8)
                .background(palette.elevated)
                .clipShape(RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous))
                .overlay(
                    RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous)
                        .strokeBorder(isURLFocused ? palette.accentRing : palette.border, lineWidth: isURLFocused ? 1.5 : hairline)
                )

                HStack(spacing: 10) {
                    LinearSegmentedControl(
                        options: QuickSaveMode.allCases.map {
                            LinearSegmentedOption(value: $0, title: L10n.modeLabel($0, lang: model.lang))
                        },
                        selection: $model.options.mode,
                        compact: true
                    )

                    Spacer(minLength: 8)

                    LinearSegmentedControl(
                        options: [
                            LinearSegmentedOption(value: SaveDestination.photos, title: model.t(.destPhotos), symbol: "photo"),
                            LinearSegmentedOption(value: SaveDestination.folder, title: model.t(.destFolder), symbol: "folder"),
                        ],
                        selection: $model.options.destination,
                        compact: true
                    )
                }
            }
        }
        .onDrop(of: [UTType.fileURL, UTType.url, UTType.plainText], isTargeted: $model.isDropTargeted) { providers in
            model.handleDrop(providers: providers)
        }
    }

    // MARK: - Unified Tabbed Inspector (Never Stacks All 3 Pickers -> Queue Always Above the Fold)

    private func tabbedInspectorSection(_ summary: InspectSummary) -> some View {
        let tabs = model.availableInspectorTabs
        let activeTab = tabs.contains(model.inspectorTab) ? model.inspectorTab : (tabs.first ?? .formats)

        return LinearSurfaceCard(elevated: false, padding: 13) {
            VStack(alignment: .leading, spacing: 11) {
                HStack(spacing: 10) {
                    if tabs.count > 1 {
                        LinearSegmentedControl(
                            options: tabs.map { tab in
                                LinearSegmentedOption(value: tab, title: inspectorTabTitle(tab, summary: summary))
                            },
                            selection: Binding(
                                get: { activeTab },
                                set: { model.inspectorTab = $0 }
                            ),
                            compact: true
                        )
                    } else {
                        Text(inspectorTabTitle(activeTab, summary: summary))
                            .font(.system(size: 12.5, weight: .semibold))
                            .foregroundStyle(palette.textPrimary)
                    }

                    Text(summary.title)
                        .font(.system(size: 11.5))
                        .foregroundStyle(palette.textSecondary)
                        .lineLimit(1)

                    if let col = summary.collection, let cur = col.currentIndex, col.episodes.count > 1 {
                        LinearPillBadge(
                            text: model.lang.isChinese ? "第 \(cur)/\(col.episodes.count) 集" : "Ep \(cur)/\(col.episodes.count)",
                            tint: palette.textSecondary,
                            background: palette.elevated,
                            borderColor: palette.border
                        )
                    }

                    Spacer(minLength: 4)

                    if !summary.durationText.isEmpty {
                        Text(summary.durationText)
                            .font(.system(size: 11, weight: .medium))
                            .monospacedDigit()
                            .foregroundStyle(palette.textTertiary)
                    }
                }

                switch activeTab {
                case .formats:
                    formatCardsGrid(summary.formats)
                case .gallery:
                    galleryMultiSelectContent(summary.galleryItems)
                case .collection:
                    if let collection = summary.collection {
                        collectionSelectorContent(collection)
                    }
                }
            }
        }
    }

    private func inspectorTabTitle(_ tab: InboxInspectorTab, summary: InspectSummary) -> String {
        let zh = model.lang.isChinese
        switch tab {
        case .formats:
            return zh ? "画质" : "Quality"
        case .gallery:
            return zh ? "图集 (\(summary.galleryItems.count))" : "Gallery (\(summary.galleryItems.count))"
        case .collection:
            let count = summary.collection?.episodes.count ?? 0
            return zh ? "合集 (\(count))" : "Episodes (\(count))"
        }
    }

    // MARK: - U11: Interactive Quality / Format Cards (Capped to 4 + Expand Toggle)

    private func formatCardsGrid(_ formats: [FormatEntry]) -> some View {
        let visibleFormats = (showAllFormats || formats.count <= 4) ? formats : Array(formats.prefix(4))
        let cols = Array(repeating: GridItem(.flexible(), spacing: 10), count: min(2, max(1, visibleFormats.count)))
        return VStack(alignment: .leading, spacing: 8) {
            LazyVGrid(columns: cols, spacing: 10) {
                ForEach(visibleFormats) { fmt in
                    let isSelected = model.selectedFormatID == fmt.id
                    Button {
                        withAnimation(.easeOut(duration: 0.14)) {
                            model.selectedFormatID = fmt.id
                        }
                    } label: {
                        VStack(alignment: .leading, spacing: 7) {
                            HStack(spacing: 4) {
                                Text(fmt.label)
                                    .font(.system(size: 12.5, weight: .semibold))
                                    .foregroundStyle(palette.textPrimary)
                                    .lineLimit(1)
                                    .truncationMode(.tail)
                                Spacer(minLength: 4)
                                if let hdr = fmt.hdrTag {
                                    LinearPillBadge(text: hdr, tint: palette.amberText, background: palette.amberSoft)
                                } else if fmt.isRecommended {
                                    LinearPillBadge(
                                        text: model.lang.isChinese ? "推荐" : "Best",
                                        tint: palette.accentText,
                                        background: palette.accentSoft
                                    )
                                }
                            }
                            .frame(minHeight: 20, alignment: .center)

                            HStack(spacing: 5) {
                                if let codec = fmt.vcodec {
                                    Text(codec)
                                        .font(.system(size: 10.5, weight: .medium, design: .monospaced))
                                        .foregroundStyle(palette.textSecondary)
                                        .lineLimit(1)
                                }
                                if let fps = fmt.fps {
                                    Text("\(fps)fps")
                                        .font(.system(size: 10.5))
                                        .monospacedDigit()
                                        .foregroundStyle(palette.textTertiary)
                                        .lineLimit(1)
                                }
                                Spacer(minLength: 4)
                                if let bytes = fmt.filesizeBytes {
                                    Text(ByteFormatting.formatBytes(bytes))
                                        .font(.system(size: 10.5, weight: .medium))
                                        .monospacedDigit()
                                        .foregroundStyle(isSelected ? palette.accentText : palette.textSecondary)
                                        .lineLimit(1)
                                        .fixedSize(horizontal: true, vertical: false)
                                }
                            }
                            .frame(minHeight: 15, alignment: .center)
                        }
                        .padding(11)
                        .frame(maxWidth: .infinity, minHeight: 58, alignment: .leading)
                        .background(isSelected ? palette.selectedCardFill : palette.elevated)
                        .clipShape(RoundedRectangle(cornerRadius: LGRadius.md, style: .continuous))
                        .overlay(
                            RoundedRectangle(cornerRadius: LGRadius.md, style: .continuous)
                                .strokeBorder(
                                    isSelected ? palette.accentRing : palette.border,
                                    lineWidth: isSelected ? 1.5 : hairline
                                )
                        )
                    }
                    .buttonStyle(.plain)
                }
            }

            if formats.count > 4 {
                Button {
                    withAnimation(.easeOut(duration: 0.16)) {
                        showAllFormats.toggle()
                    }
                } label: {
                    HStack(spacing: 4) {
                        Image(systemName: showAllFormats ? "chevron.up" : "chevron.down")
                            .font(.system(size: 9.5, weight: .semibold))
                        Text(showAllFormats
                             ? (model.lang.isChinese ? "收起其他格式" : "Show fewer formats")
                             : (model.lang.isChinese ? "展开全部 \(formats.count) 种格式" : "Show all \(formats.count) formats"))
                            .font(.system(size: 11, weight: .medium))
                    }
                    .foregroundStyle(palette.accentText)
                }
                .buttonStyle(.plain)
            }
        }
    }

    // MARK: - U12: Gallery Multi-Select Thumbnail Grid (Zero CLI Flag Jargon)

    private func galleryMultiSelectContent(_ items: [GalleryMediaItem]) -> some View {
        let countText = model.lang.isChinese
            ? "已选 \(model.selectedGalleryIndices.count) / \(items.count) 张"
            : "\(model.selectedGalleryIndices.count) of \(items.count) selected"

        return VStack(alignment: .leading, spacing: 10) {
            HStack(spacing: 8) {
                LinearPillBadge(
                    text: countText,
                    tint: palette.accentText,
                    background: palette.accentSoft
                )
                Spacer()
                Button(model.t(.gallerySelectAll)) {
                    model.selectedGalleryIndices = Set(items.map(\.index))
                }
                .buttonStyle(LinearGhostButtonStyle(compact: true))
                Button(model.t(.galleryClearSelection)) {
                    model.selectedGalleryIndices.removeAll()
                }
                .buttonStyle(LinearGhostButtonStyle(compact: true))
            }

            LazyVGrid(columns: Array(repeating: GridItem(.flexible(), spacing: 8), count: 6), spacing: 8) {
                ForEach(items) { item in
                    let checked = model.selectedGalleryIndices.contains(item.index)
                    Button {
                        if checked {
                            model.selectedGalleryIndices.remove(item.index)
                        } else {
                            model.selectedGalleryIndices.insert(item.index)
                        }
                    } label: {
                        VStack(alignment: .leading, spacing: 6) {
                            ZStack(alignment: .topTrailing) {
                                RoundedRectangle(cornerRadius: LGRadius.xs, style: .continuous)
                                    .fill(palette.elevated)
                                    .frame(height: 50)
                                    .overlay(
                                        Image(systemName: item.mediaType == "gif" ? "play.rectangle" : "photo")
                                            .font(.system(size: 15, weight: .light))
                                            .foregroundStyle(checked ? palette.accentText : palette.textTertiary)
                                    )

                                HStack {
                                    Text("#\(item.index)")
                                        .font(.system(size: 9.5, weight: .semibold))
                                        .monospacedDigit()
                                        .foregroundStyle(palette.textSecondary)
                                        .padding(.horizontal, 5)
                                        .padding(.vertical, 2)
                                        .background(Capsule().fill(palette.surface.opacity(0.9)))
                                        .clipShape(Capsule())
                                    Spacer()
                                    Image(systemName: checked ? "checkmark.circle.fill" : "circle")
                                        .font(.system(size: 12))
                                        .foregroundStyle(checked ? palette.accent : palette.textTertiary)
                                }
                                .padding(5)
                            }

                            Text(item.label)
                                .font(.system(size: 10.5, weight: .medium))
                                .foregroundStyle(palette.textPrimary)
                                .lineLimit(1)
                            Text(item.dimensions)
                                .font(.system(size: 9.5))
                                .monospacedDigit()
                                .foregroundStyle(palette.textTertiary)
                                .lineLimit(1)
                        }
                        .padding(6)
                        .padding(.bottom, 4)
                        .background(checked ? palette.selectedCardFill : palette.surface)
                        .clipShape(RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous))
                        .overlay(
                            RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous)
                                .strokeBorder(
                                    checked ? palette.accentRing : palette.border,
                                    lineWidth: checked ? 1.5 : hairline
                                )
                        )
                    }
                    .buttonStyle(.plain)
                }
            }
        }
    }

    // MARK: - U13: Collection / Playlist Episode Selector (Wider Filter + Real Wiring)

    private func collectionSelectorContent(_ collection: CollectionSummary) -> some View {
        let filteredEpisodes = model.filteredCollectionEpisodes
        let selectedCount = model.effectiveSelectedEpisodeIndices.count
        let countText = model.lang.isChinese
            ? "已选 \(selectedCount) / \(filteredEpisodes.count) 集"
            : "\(selectedCount) of \(filteredEpisodes.count) selected"

        return VStack(alignment: .leading, spacing: 10) {
            HStack(spacing: 8) {
                LinearPillBadge(
                    text: countText,
                    tint: palette.accentText,
                    background: palette.accentSoft
                )

                Spacer()

                HStack(spacing: 6) {
                    Image(systemName: "magnifyingglass")
                        .font(.system(size: 10.5))
                        .foregroundStyle(palette.textSecondary)
                    LinearTextField(
                        placeholder: model.t(.collectionFilterPlaceholder),
                        text: $model.collectionFilter,
                        font: .system(size: 11.5)
                    )
                    .frame(minWidth: 196, maxWidth: 230)
                }
                .padding(.horizontal, 8)
                .padding(.vertical, 5)
                .background(palette.elevated)
                .clipShape(RoundedRectangle(cornerRadius: LGRadius.xs, style: .continuous))
                .overlay(
                    RoundedRectangle(cornerRadius: LGRadius.xs, style: .continuous)
                        .strokeBorder(palette.border, lineWidth: hairline)
                )

                Toggle(isOn: $model.collectionAfterCurrent) {
                    Text(model.t(.collectionAfterCurrent))
                        .font(.system(size: 11, weight: .medium))
                        .foregroundStyle(palette.textSecondary)
                }
                .toggleStyle(.checkbox)
                .tint(palette.accent)
                .controlSize(.small)
            }

            VStack(spacing: 4) {
                ForEach(filteredEpisodes) { ep in
                    let checked = model.selectedEpisodeIndices.contains(ep.index)
                    Button {
                        if checked {
                            model.selectedEpisodeIndices.remove(ep.index)
                        } else {
                            model.selectedEpisodeIndices.insert(ep.index)
                        }
                    } label: {
                        HStack(spacing: 10) {
                            Image(systemName: checked ? "checkmark.square.fill" : "square")
                                .font(.system(size: 12))
                                .foregroundStyle(checked ? palette.accent : palette.textTertiary)

                            Text(String(format: "P%02d", ep.index))
                                .font(.system(size: 10.5, weight: .semibold, design: .monospaced))
                                .monospacedDigit()
                                .foregroundStyle(ep.isCurrent ? palette.accentText : palette.textSecondary)
                                .frame(width: 28, alignment: .leading)

                            Text(ep.title)
                                .font(.system(size: 12))
                                .foregroundStyle(palette.textPrimary)
                                .lineLimit(1)

                            if ep.isCurrent {
                                LinearPillBadge(
                                    text: model.lang.isChinese ? "当前" : "Current",
                                    tint: palette.accentText,
                                    background: palette.accentSoft
                                )
                            }

                            Spacer()

                            Text(ep.durationText)
                                .font(.system(size: 11))
                                .monospacedDigit()
                                .foregroundStyle(palette.textTertiary)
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

    // MARK: - Download Queue (Always Prominently Visible Above the Fold)

    private var downloadQueueSection: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack(spacing: 8) {
                Text(model.t(.queueSectionTitle))
                    .font(.system(size: 13, weight: .semibold))
                    .foregroundStyle(palette.textPrimary)
                LinearPillBadge(
                    text: "\(model.state.tasks.count)",
                    tint: palette.textSecondary,
                    background: palette.elevated
                )
                Spacer()
            }

            if model.state.tasks.isEmpty {
                LinearSurfaceCard(elevated: false, padding: 12) {
                    LinearEmptyState(
                        symbol: "tray",
                        message: model.t(.noActiveTasks),
                        subtitle: model.t(.inboxEmptyHint)
                    )
                }
            } else {
                VStack(spacing: 8) {
                    ForEach(model.state.tasks) { task in
                        queueRow(task)
                    }
                }
            }
        }
    }

    private func queueRow(_ task: DownloadTaskItem) -> some View {
        LinearSurfaceCard(elevated: false, padding: 12) {
            VStack(alignment: .leading, spacing: 8) {
                HStack(spacing: 10) {
                    Circle()
                        .fill(statusDotColor(task.status))
                        .frame(width: 7, height: 7)

                    VStack(alignment: .leading, spacing: 2) {
                        Text(task.title)
                            .font(.system(size: 12.5, weight: .medium))
                            .foregroundStyle(palette.textPrimary)
                            .lineLimit(1)
                        HStack(spacing: 6) {
                            Text(LinkDetector.localizedSiteName(task.site, lang: model.lang))
                                .foregroundStyle(palette.textSecondary)
                            Text("·")
                                .foregroundStyle(palette.textTertiary)
                            Text(L10n.taskStatusLabel(task.status, lang: model.lang))
                                .foregroundStyle(statusTextColor(task.status))
                            if task.status == .failed,
                               let shortReason = ErrorDiagnoser.shortFailureReason(for: task.diagnosisCode, lang: model.lang) {
                                Text("·")
                                    .foregroundStyle(palette.textTertiary)
                                Text(shortReason)
                                    .foregroundStyle(palette.redText)
                                    .lineLimit(1)
                            }
                            if !task.sizeText.isEmpty {
                                Text("·")
                                    .foregroundStyle(palette.textTertiary)
                                Text(task.sizeText)
                                    .monospacedDigit()
                                    .foregroundStyle(palette.textTertiary)
                            }
                        }
                        .font(.system(size: 11))
                    }

                    Spacer()

                    if task.status == .running {
                        HStack(spacing: 10) {
                            Text(task.speedText)
                                .font(.system(size: 11, weight: .medium))
                                .monospacedDigit()
                                .foregroundStyle(palette.textSecondary)
                            if !task.etaText.isEmpty {
                                Text("ETA \(task.etaText)")
                                    .font(.system(size: 11))
                                    .monospacedDigit()
                                    .foregroundStyle(palette.textTertiary)
                            }
                            Text("\(Int((task.progress * 100).rounded()))%")
                                .font(.system(size: 11.5, weight: .semibold))
                                .monospacedDigit()
                                .foregroundStyle(palette.accentText)
                            Button(model.t(.cancelAction)) { model.cancelTask(task) }
                                .buttonStyle(LinearGhostButtonStyle(compact: true))
                        }
                    } else if task.status == .completed {
                        Button(model.t(.revealInFinder)) {
                            model.revealInFinder(path: task.outputPath)
                        }
                        .buttonStyle(LinearGhostButtonStyle(compact: true))
                    } else if task.status == .failed {
                        HStack(spacing: 6) {
                            Button(model.t(.diagnosisBadge)) {
                                let code = task.diagnosisCode ?? ErrorDiagnoser.diagnose(rawError: task.errorMessage ?? "", url: task.url, lang: model.lang).code
                                model.activeDiagnosis = ErrorDiagnoser.card(for: code, lang: model.lang)
                                model.activeDiagnosisTaskTitle = task.title
                            }
                            .buttonStyle(LinearSoftAccentButtonStyle(compact: true))

                            Button(model.t(.retryAction)) {
                                model.retryTask(task)
                            }
                            .buttonStyle(LinearGhostButtonStyle(compact: true))
                        }
                    }
                }

                if task.status == .running {
                    LinearProgressBar(progress: task.progress)
                        .padding(.leading, 17)
                }
            }
        }
    }

    private func statusDotColor(_ status: TaskStatus) -> Color {
        switch status {
        case .running, .queued: return palette.accent
        case .completed: return palette.green
        case .failed: return palette.red
        case .cancelled: return palette.textTertiary
        }
    }

    private func statusTextColor(_ status: TaskStatus) -> Color {
        switch status {
        case .running, .queued: return palette.accentText
        case .completed: return palette.greenText
        case .failed: return palette.redText
        case .cancelled: return palette.textTertiary
        }
    }
}
