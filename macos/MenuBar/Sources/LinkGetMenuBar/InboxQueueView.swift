import AppKit
import LinkGetMenuBarCore
import SwiftUI
import UniformTypeIdentifiers

struct InboxQueueView: View {
    @Environment(\.lgPalette) private var palette
    @ObservedObject var model: AppModel
    @FocusState private var isURLFocused: Bool
    @State private var rangePicker: InboxInspectorTab?
    @State private var selectedID: String?
    @State private var preview: URL?
    @Environment(\.displayScale) private var displayScale
    private var hairline: CGFloat { 1 / max(1, displayScale) }

    var body: some View {
        ScrollViewReader { scroll in
            ScrollView {
                VStack(alignment: .leading, spacing: 18) {
                    input
                    if let picker = model.inboxPicker {
                        CloudBtTgView(model: model, picker: picker)
                    } else if let summary = model.inspectSummary, model.inspectedURL == model.currentNormalizedURL {
                        resolvedPreview(summary)
                    } else if model.previewLoading {
                        HStack(spacing: 20) {
                            RoundedRectangle(cornerRadius: 7).fill(palette.elevated)
                                .frame(width: 246, height: 157)
                            Text(model.t(.loadingPreview)).foregroundStyle(palette.textSecondary)
                        }.font(.system(size: 12))
                    } else {
                        HStack(spacing: 16) {
                            qualityMenu([])
                            typeMenu
                            destination
                        }.font(.system(size: 12))
                    }

                    if let diag = model.activeDiagnosis, model.cloudDiagnosis == nil,
                       !model.state.tasks.contains(where: { $0.status == .failed && $0.title == model.activeDiagnosisTaskTitle && $0.diagnosisCode == diag.code }) {
                        diagnosis(diag)
                    }
                    if model.previewFailed {
                        HStack(spacing: 8) {
                            Text(model.t(.previewFailed)).foregroundStyle(palette.textSecondary)
                            Button(model.t(.retryAction)) { model.runInspect() }
                                .buttonStyle(.link).foregroundStyle(palette.accentText)
                        }.font(.system(size: 12))
                    }

                    VStack(spacing: 0) {
                        LinearHairlineDivider()
                        if model.state.tasks.isEmpty {
                            LinearEmptyState(symbol: "tray", message: model.t(.noActiveTasks), subtitle: model.t(.inboxEmptyHint))
                                .padding(.top, 52)
                        }
                        ForEach(model.state.tasks) { task in
                            queueRow(task).id(task.id)
                            LinearHairlineDivider()
                        }
                    }
                }.padding(.horizontal, 24).padding(.vertical, 20)
            }
            .mediaKeys(model: model, sections: [model.state.tasks.map(\.id)], selection: $selectedID, columns: 1,
                       path: selectedPath, preview: $preview, scroll: scroll)
        }
        .foregroundStyle(palette.textPrimary)
        .onDrop(of: [UTType.fileURL, .url, .plainText], isTargeted: $model.isDropTargeted) { model.handleDrop(providers: $0, inWorkspace: true) }
    }

    private var selectedPath: String? {
        guard let task = model.state.tasks.first(where: { $0.id == selectedID && $0.status == .completed }) else { return nil }
        return task.outputPath ?? history(task)?.outputPath
    }

    private func history(_ task: DownloadTaskItem) -> HistoryEntry? {
        model.state.history.first { $0.url == task.url }
    }

    private var input: some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack(spacing: 10) {
                Menu {
                    Button(model.t(.scanClipboardQR)) { Task { await model.scanClipboardQR() } }
                    Button(model.t(.openTorrent)) {
                        let panel = NSOpenPanel()
                        panel.allowedContentTypes = [UTType(filenameExtension: "torrent") ?? .data]
                        if panel.runModal() == .OK, let file = panel.url {
                            Task { await model.handleDroppedFile(file) }
                        }
                    }
                    Button(model.t(.scanTelegram)) {
                        model.telegramMode = true
                        model.urlInput = "saved"
                        isURLFocused = true
                    }
                } label: { Image(systemName: "plus.circle").font(.system(size: 15)) }
                .menuIndicator(.hidden).menuStyle(.borderlessButton).fixedSize()
                .accessibilityLabel(model.t(.addSource))

                LinearTextField(placeholder: model.t(model.telegramMode ? .tgScanPlaceholder : .inboxPrompt),
                                text: Binding(get: { model.urlInput }, set: model.enterInboxText), font: .system(size: 13), onSubmit: submit)
                    .focused($isURLFocused)
                    .accessibilityLabel(model.t(.inputPlaceholder))
                    .onChange(of: model.urlInput) { _ in rangePicker = nil }

                if !model.urlInput.isEmpty || model.telegramMode {
                    Button {
                        model.telegramMode = false
                        model.urlInput = ""
                    } label: { Image(systemName: "xmark.circle.fill") }
                    .buttonStyle(.plain).foregroundStyle(palette.textSecondary).accessibilityLabel(model.t(.clearAction))
                }
                if model.isInboxBusy {
                    ProgressView().controlSize(.small)
                }
                Button(action: submit) {
                    HStack(spacing: 5) {
                        Text(actionLabel)
                        Image(systemName: "return").font(.caption)
                    }.fixedSize()
                }.buttonStyle(LinearPrimaryButtonStyle(compact: true))
                    .disabled(!model.canStartQuickSave || model.isInboxBusy)
            }
            .padding(.leading, 12).padding(.trailing, 6).padding(.vertical, 6)
            .background(palette.elevated, in: RoundedRectangle(cornerRadius: 10))
            .overlay(RoundedRectangle(cornerRadius: 10).strokeBorder(isURLFocused || model.isDropTargeted ? palette.accentRing : .clear))
            if let pending = model.state.pendingClipboardLink, pending.url != model.urlInput {
                Button { model.applyPendingClipboardLink(inWorkspace: true) } label: {
                    let site = pending.localizedSiteName(lang: model.lang)
                    Label(String(format: model.t(.pasteSuggestion), site), systemImage: "doc.on.clipboard")
                }.buttonStyle(.plain).font(.system(size: 11)).foregroundStyle(palette.textSecondary)
            }
        }
    }

    private func submit() {
        guard model.canStartQuickSave, !model.isInboxBusy else { return }
        if model.inboxPicker != nil { model.inspectPicker() } else { model.startQuickSave() }
    }

    private var actionLabel: String {
        switch model.inboxPicker {
        case .pan: return model.t(.cloudParseButton)
        case .torrent: return model.t(model.detectedInputLink?.kind == .torrentFile ? .showFiles : .magnetMetadata)
        case .telegram: return model.t(.tgScanButton)
        case nil: return model.t(.save)
        }
    }

    private func resolvedPreview(_ summary: InspectSummary) -> some View {
        HStack(alignment: .top, spacing: 20) {
            MediaCover(title: summary.title, kind: summary.kind, thumbnail: summary.thumbnailURL,
                       proxy: model.state.settings.proxyOverride, duration: summary.durationText,
                       demo: model.isHeadlessCapture ? 0 : nil)
                .frame(width: 246, height: 157)
            VStack(alignment: .leading, spacing: 6) {
                Text(summary.title.isEmpty ? LinkDetector.compactDisplayToken(for: model.currentNormalizedURL) : summary.title).font(.system(size: 16, weight: .semibold)).lineLimit(2)
                HStack(spacing: 5) {
                    Text(LinkDetector.localizedSiteName(summary.site, lang: model.lang))
                    if let collection = summary.collection, let index = collection.currentIndex {
                        Text(String(format: model.t(.episodePosition), index, collection.episodes.count))
                    } else if !summary.author.isEmpty { Text("·  " + summary.author) }
                }.foregroundStyle(palette.textSecondary).padding(.bottom, 4)
                Grid(alignment: .leading, horizontalSpacing: 16, verticalSpacing: 6) {
                    if model.inspectorTab == .formats {
                        GridRow { caption(model.t(.pictureQuality)); qualityMenu(summary.formats) }
                    }
                    if !summary.galleryItems.isEmpty || !(summary.collection?.episodes.isEmpty ?? true) {
                        GridRow { caption(model.t(.range)); rangeMenu(summary) }
                    }
                    if model.inspectorTab != .collection {
                        GridRow { caption(model.t(.mediaType)); typeMenu }
                    }
                    GridRow { caption(model.t(.saveTo)); destination }
                }
            }.font(.system(size: 12.5)).frame(maxWidth: .infinity, alignment: .leading)
        }
    }

    private func caption(_ title: String) -> some View { Text(title).foregroundStyle(palette.textSecondary) }

    private func optionMenu<Content: View>(_ title: String, @ViewBuilder options: () -> Content) -> some View {
        Menu(content: options) { Text(title).lineLimit(1).truncationMode(.middle).frame(maxWidth: 280, alignment: .leading) }
            .menuStyle(.borderlessButton).fixedSize(horizontal: true, vertical: false)
    }

    private func formatName(_ format: FormatEntry) -> String {
        var parts = [format.label]
        if let hdr = format.hdrTag, !hdr.isEmpty, !format.label.contains(hdr), !format.label.contains(" DV") { parts.append(hdr) }
        if let bytes = format.filesizeBytes, format.label.range(of: #"[0-9] (?:[KMGT]?B)$"#, options: .regularExpression) == nil {
            parts.append(ByteFormatting.formatBytes(bytes))
        }
        return parts.joined(separator: " · ")
    }

    private func qualityMenu(_ formats: [FormatEntry]) -> some View {
        let format = formats.first { $0.id == model.selectedFormatID }
        return optionMenu(format.map(formatName) ?? L10n.qualityLabel(model.options.quality, lang: model.lang)) {
            ForEach(formats) { item in
                Button(formatName(item)) { model.selectedFormatID = item.id }
            }
            if !formats.isEmpty { Divider() }
            ForEach(VideoQuality.allCases) { quality in
                Button(L10n.qualityLabel(quality, lang: model.lang)) {
                    model.selectedFormatID = ""
                    model.options.quality = quality
                }
            }
        }
    }

    private var typeMenu: some View {
        optionMenu(L10n.modeLabel(model.options.mode, lang: model.lang)) {
            ForEach(QuickSaveMode.allCases) { mode in
                Button(L10n.modeLabel(mode, lang: model.lang)) { model.options.mode = mode }
            }
        }
    }

    private var destination: some View {
        let name = (model.options.folderPath as NSString).lastPathComponent
        return optionMenu(model.options.destination == .photos ? model.t(.destPhotos) : (name.isEmpty ? model.t(.destFolder) : name)) {
            Button(model.t(.destPhotos)) { model.options.destination = .photos }
            if !name.isEmpty {
                Button(name) { model.options.destination = .folder }
            }
            Button(model.t(.chooseDestination)) {
                if model.chooseDestinationFolder() { model.options.destination = .folder }
            }
        }
    }

    private func rangeMenu(_ summary: InspectSummary) -> some View {
        let current = summary.collection == nil
            ? model.t(.allItems)
            : model.t(.thisEpisode)
        let gallery = model.t(.chooseImages)
        let episodes = model.t(.chooseEpisodes)
        let label = model.inspectorTab == .formats ? current : model.primarySaveButtonTitle
        return optionMenu(label) {
            if !summary.isCollectionHint || !summary.formats.isEmpty {
                Button(current) { model.inspectorTab = .formats }
            }
            if !summary.galleryItems.isEmpty {
                Button(gallery + "…") { model.inspectorTab = .gallery; rangePicker = .gallery }
            }
            if !(summary.collection?.episodes.isEmpty ?? true) {
                Button(episodes + "…") { model.inspectorTab = .collection; rangePicker = .collection }
            }
        }.popover(item: $rangePicker) { picker in
            ScrollView {
                if picker == .gallery { galleryMultiSelectContent(summary.galleryItems) }
                if picker == .collection, let collection = summary.collection { collectionSelectorContent(collection) }
            }.padding(16).frame(width: 600, height: 320).environment(\.lgPalette, palette)
        }
    }

    private func diagnosis(_ card: DiagnosisCard) -> some View {
        ErrorDiagnosisCardView(card: card, lang: model.lang, compact: true, linkedTaskTitle: model.activeDiagnosisTaskTitle,
                               onFix: { model.executeDiagnosisFix(card) },
                               onCopyCommand: { model.copyToClipboard(card.suggestedCommand) },
                               onDismiss: { model.activeDiagnosis = nil; model.activeDiagnosisTaskTitle = nil })
    }

    @ViewBuilder private func queueRow(_ task: DownloadTaskItem) -> some View {
        let record = task.status == .completed ? history(task) : nil
        let path = task.outputPath ?? record?.outputPath
        let site = LinkDetector.localizedSiteName(task.site, lang: model.lang)
        let failure = task.status == .failed
        let card = task.diagnosisCode.map { ErrorDiagnoser.card(for: $0, lang: model.lang) }
            ?? ErrorDiagnoser.diagnose(rawError: task.errorMessage ?? "", url: task.url, lang: model.lang)
        let row = HStack(spacing: 14) {
            MediaCover(title: task.title, kind: task.mode.rawValue, entry: record, file: path,
                       demo: model.isHeadlessCapture ? (failure ? 2 : 1) : nil)
                .frame(width: 74, height: 45)
            VStack(alignment: .leading, spacing: 4) {
                Text(task.title).font(.system(size: 13, weight: .medium)).lineLimit(1)
                if failure {
                    let reason = ErrorDiagnoser.shortFailureReason(for: task.diagnosisCode, lang: model.lang) ?? card.plainReason
                    Text(site + " · " + reason).foregroundStyle(palette.redText).lineLimit(2)
                } else if task.status == .running {
                    Text([task.sizeText, task.speedText, task.etaText].filter { !$0.isEmpty }.joined(separator: "   ·   "))
                        .foregroundStyle(palette.textSecondary).monospacedDigit()
                    LinearProgressBar(progress: task.progress)
                } else {
                    Text(site + " · " + L10n.taskStatusLabel(task.status, lang: model.lang)).foregroundStyle(palette.textSecondary)
                }
            }.font(.system(size: 11.5)).frame(maxWidth: .infinity, alignment: .leading)
            if failure {
                Button(card.primaryActionLabel(lang: model.lang)) { model.executeDiagnosisFix(card, forTaskID: task.id) }
                    .foregroundStyle(palette.accentText).fixedSize()
            } else if task.status == .running {
                Text("\(Int(task.progress * 100))%").monospacedDigit().foregroundStyle(palette.textSecondary)
                Button(model.t(.cancelAction)) { model.cancelTask(task) }.foregroundStyle(palette.accentText)
            } else if task.status == .completed, record != nil {
                Button(model.t(.showInLibrary)) {
                    model.selectedHistoryID = record?.id
                    model.libraryQuery = ""
                    model.libraryFolderFilter = ""
                    model.librarySiteFilter = ""
                    model.workspaceSection = .library
                }.foregroundStyle(palette.accentText).fixedSize()
            }
        }
        .buttonStyle(.link).tint(palette.accentText).font(.system(size: 12))
        .padding(.vertical, 12)
        .background(task.id == selectedID ? palette.selectedCardFill : .clear, in: RoundedRectangle(cornerRadius: 6))
        .contentShape(Rectangle())
        .onTapGesture { NSApp.keyWindow?.makeFirstResponder(nil); selectedID = task.id }

        if failure || task.status == .completed {
            row.modifier(FileActions(model: model, path: failure ? nil : path, original: task.url, preview: $preview,
                                     retry: failure ? { model.retryTask(task) } : nil,
                                     diagnosis: failure ? { model.activeDiagnosis = card; model.activeDiagnosisTaskTitle = nil } : nil))
        } else { row }
    }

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
                                    text: model.t(.current),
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
}
