import LinkGetMenuBarCore
import SwiftUI
import UniformTypeIdentifiers

struct InboxQueueView: View {
    @Environment(\.lgPalette) private var palette
    @ObservedObject var model: AppModel

    var body: some View {
        ScrollView(.vertical, showsIndicators: false) {
            VStack(alignment: .leading, spacing: 14) {
                headerSection
                quickCaptureCard

                if let diag = model.activeDiagnosis {
                    ErrorDiagnosisCardView(
                        card: diag,
                        lang: model.lang,
                        compact: false,
                        onFix: { model.executeDiagnosisFix(diag) },
                        onCopyCommand: { model.copyToClipboard(diag.suggestedCommand) },
                        onDismiss: { model.activeDiagnosis = nil }
                    )
                }

                if let summary = model.inspectSummary {
                    if !summary.formats.isEmpty {
                        formatCardsSection(summary)
                    }
                    if !summary.galleryItems.isEmpty {
                        galleryMultiSelectSection(summary.galleryItems)
                    }
                    if let collection = summary.collection, !collection.episodes.isEmpty {
                        collectionSelectorSection(collection)
                    }
                }

                downloadQueueSection
            }
            .padding(20)
        }
        .background(palette.canvas)
    }

    // MARK: - Header

    private var headerSection: some View {
        HStack(alignment: .firstTextBaseline) {
            VStack(alignment: .leading, spacing: 3) {
                Text(model.t(.navInbox))
                    .font(.system(size: 18, weight: .semibold))
                    .foregroundStyle(palette.textPrimary)
                Text(model.t(.inboxSubtitle))
                    .font(.system(size: 12))
                    .foregroundStyle(palette.textMuted)
            }
            Spacer()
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
    }

    // MARK: - Quick Capture Command Card

    private var quickCaptureCard: some View {
        LinearSurfaceCard(elevated: false, highlighted: model.isDropTargeted, padding: 14) {
            VStack(alignment: .leading, spacing: 11) {
                HStack(spacing: 10) {
                    Image(systemName: model.detectedInputLink?.symbolName ?? "link")
                        .font(.system(size: 13.5, weight: .medium))
                        .foregroundStyle(model.detectedInputLink != nil ? palette.accent : palette.textSubtle)

                    TextField(model.t(.inputPlaceholder), text: $model.urlInput)
                        .textFieldStyle(.plain)
                        .font(.system(size: 13))
                        .foregroundStyle(palette.textPrimary)
                        .onSubmit { model.startQuickSave() }

                    if let detected = model.detectedInputLink {
                        LinearPillBadge(
                            text: detected.site,
                            symbol: detected.symbolName,
                            tint: palette.accent,
                            background: palette.accentSoft
                        )
                        if let code = detected.passcode {
                            LinearPillBadge(
                                text: "\(model.t(.passcodeBadge)): \(code)",
                                tint: palette.green,
                                background: palette.greenSoft
                            )
                        }
                    }

                    Button(model.t(.inspectFormats)) {
                        Task { await model.runInspect() }
                    }
                    .buttonStyle(LinearGhostButtonStyle(compact: true))

                    Button {
                        model.startQuickSave()
                    } label: {
                        HStack(spacing: 5) {
                            Image(systemName: "arrow.down.circle.fill")
                                .font(.system(size: 12))
                            Text(model.t(.startSave))
                        }
                    }
                    .buttonStyle(LinearPrimaryButtonStyle(compact: true))
                }
                .padding(.horizontal, 10)
                .padding(.vertical, 8)
                .background(palette.elevated)
                .clipShape(RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous))
                .overlay(
                    RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous)
                        .stroke(palette.border, lineWidth: 1)
                )

                HStack(spacing: 10) {
                    // Mode pills
                    HStack(spacing: 3) {
                        ForEach(QuickSaveMode.allCases) { mode in
                            let selected = model.options.mode == mode
                            Button {
                                model.options.mode = mode
                            } label: {
                                Text(L10n.modeLabel(mode, lang: model.lang))
                                    .font(.system(size: 11, weight: selected ? .semibold : .medium))
                                    .foregroundStyle(selected ? palette.textPrimary : palette.textMuted)
                                    .padding(.horizontal, 8)
                                    .padding(.vertical, 4)
                                    .background(selected ? palette.hover : Color.clear)
                                    .clipShape(RoundedRectangle(cornerRadius: LGRadius.xs, style: .continuous))
                            }
                            .buttonStyle(.plain)
                        }
                    }
                    .padding(2)
                    .background(palette.elevated)
                    .clipShape(RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous))
                    .overlay(
                        RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous)
                            .stroke(palette.border, lineWidth: 1)
                    )

                    Spacer()

                    // Destination pills
                    HStack(spacing: 2) {
                        ForEach(SaveDestination.allCases) { dest in
                            let active = model.options.destination == dest
                            Button {
                                model.options.destination = dest
                            } label: {
                                HStack(spacing: 4) {
                                    Image(systemName: dest == .photos ? "photo" : "folder")
                                        .font(.system(size: 10))
                                    Text(L10n.destinationLabel(dest, lang: model.lang))
                                        .font(.system(size: 11, weight: active ? .semibold : .medium))
                                }
                                .foregroundStyle(active ? palette.textPrimary : palette.textMuted)
                                .padding(.horizontal, 8)
                                .padding(.vertical, 4)
                                .background(active ? palette.hover : Color.clear)
                                .clipShape(Capsule())
                            }
                            .buttonStyle(.plain)
                        }
                    }
                    .padding(2)
                    .background(palette.elevated)
                    .clipShape(Capsule())
                    .overlay(Capsule().stroke(palette.border, lineWidth: 1))
                }
            }
        }
        .onDrop(of: [UTType.fileURL, UTType.url, UTType.plainText], isTargeted: $model.isDropTargeted) { providers in
            model.handleDrop(providers: providers)
        }
    }

    // MARK: - U11: Interactive Quality / Format Cards

    private func formatCardsSection(_ summary: InspectSummary) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack {
                Text(model.t(.formatCardsTitle))
                    .font(.system(size: 12.5, weight: .semibold))
                    .foregroundStyle(palette.textPrimary)
                Text("· \(summary.title)")
                    .font(.system(size: 11.5))
                    .foregroundStyle(palette.textMuted)
                    .lineLimit(1)
                Spacer()
                if !summary.durationText.isEmpty {
                    Text(summary.durationText)
                        .font(.system(size: 11, weight: .medium))
                        .monospacedDigit()
                        .foregroundStyle(palette.textSubtle)
                }
            }

            LazyVGrid(columns: [GridItem(.adaptive(minimum: 156), spacing: 10)], spacing: 10) {
                ForEach(summary.formats) { fmt in
                    let isSelected = model.selectedFormatID == fmt.id
                    Button {
                        withAnimation(.easeOut(duration: 0.14)) {
                            model.selectedFormatID = fmt.id
                        }
                    } label: {
                        VStack(alignment: .leading, spacing: 6) {
                            HStack {
                                Text(fmt.label)
                                    .font(.system(size: 13, weight: .semibold))
                                    .foregroundStyle(palette.textPrimary)
                                Spacer()
                                if let hdr = fmt.hdrTag {
                                    LinearPillBadge(text: hdr, tint: palette.amber, background: palette.amberSoft)
                                } else if fmt.isRecommended {
                                    LinearPillBadge(text: "REC", tint: palette.accent, background: palette.accentSoft)
                                }
                            }

                            HStack(spacing: 6) {
                                if let codec = fmt.vcodec {
                                    Text(codec)
                                        .font(.system(size: 10.5, weight: .medium, design: .monospaced))
                                        .foregroundStyle(palette.textSecondary)
                                }
                                if let fps = fmt.fps {
                                    Text("\(fps)fps")
                                        .font(.system(size: 10.5))
                                        .monospacedDigit()
                                        .foregroundStyle(palette.textMuted)
                                }
                                Spacer()
                                if let bytes = fmt.filesizeBytes {
                                    Text(ByteFormatting.formatBytes(bytes))
                                        .font(.system(size: 11, weight: .medium))
                                        .monospacedDigit()
                                        .foregroundStyle(isSelected ? palette.accent : palette.textMuted)
                                }
                            }
                        }
                        .padding(11)
                        .background(isSelected ? palette.accentSoft : palette.surface)
                        .clipShape(RoundedRectangle(cornerRadius: LGRadius.md, style: .continuous))
                        .overlay(
                            RoundedRectangle(cornerRadius: LGRadius.md, style: .continuous)
                                .stroke(isSelected ? palette.accentRing : palette.border, lineWidth: 1)
                        )
                    }
                    .buttonStyle(.plain)
                }
            }
        }
    }

    // MARK: - U12: Gallery Multi-Select Thumbnail Grid

    private func galleryMultiSelectSection(_ items: [GalleryMediaItem]) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack(spacing: 8) {
                Text(model.t(.galleryGridTitle))
                    .font(.system(size: 12.5, weight: .semibold))
                    .foregroundStyle(palette.textPrimary)

                let rangeText = ByteFormatting.compactIndexRange(model.selectedGalleryIndices)
                LinearPillBadge(
                    text: "\(model.t(.gallerySelectedCount)) \(model.selectedGalleryIndices.count)/\(items.count)" + (rangeText.isEmpty ? "" : " · --items \(rangeText)"),
                    tint: palette.accent,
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
                                    .frame(height: 52)
                                    .overlay(
                                        Image(systemName: item.mediaType == "gif" ? "sparkles.rectangle.stack" : "photo")
                                            .font(.system(size: 16, weight: .light))
                                            .foregroundStyle(checked ? palette.accent : palette.textSubtle)
                                    )

                                HStack {
                                    Text("#\(item.index)")
                                        .font(.system(size: 9.5, weight: .semibold))
                                        .monospacedDigit()
                                        .foregroundStyle(palette.textMuted)
                                        .padding(.horizontal, 5)
                                        .padding(.vertical, 2)
                                        .background(palette.surface.opacity(0.88))
                                        .clipShape(Capsule())
                                    Spacer()
                                    Image(systemName: checked ? "checkmark.circle.fill" : "circle")
                                        .font(.system(size: 12))
                                        .foregroundStyle(checked ? palette.accent : palette.textSubtle)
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
                                .foregroundStyle(palette.textSubtle)
                                .lineLimit(1)
                        }
                        .padding(6)
                        .background(checked ? palette.accentSoft : palette.surface)
                        .clipShape(RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous))
                        .overlay(
                            RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous)
                                .stroke(checked ? palette.accentRing : palette.border, lineWidth: 1)
                        )
                    }
                    .buttonStyle(.plain)
                }
            }
        }
    }

    // MARK: - U13: Collection / Playlist Episode Selector

    private func collectionSelectorSection(_ collection: CollectionSummary) -> some View {
        let filteredEpisodes = collection.episodes.filter { ep in
            if model.collectionAfterCurrent, let cur = collection.currentIndex, ep.index < cur {
                return false
            }
            let q = model.collectionFilter.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
            if !q.isEmpty && !ep.title.lowercased().contains(q) {
                return false
            }
            return true
        }

        return LinearSurfaceCard(elevated: false, padding: 12) {
            VStack(alignment: .leading, spacing: 10) {
                HStack(spacing: 8) {
                    Text(model.t(.collectionTitle))
                        .font(.system(size: 12.5, weight: .semibold))
                        .foregroundStyle(palette.textPrimary)
                    Text("· \(collection.title)")
                        .font(.system(size: 11.5))
                        .foregroundStyle(palette.textMuted)
                        .lineLimit(1)
                    Spacer()

                    HStack(spacing: 6) {
                        Image(systemName: "magnifyingglass")
                            .font(.system(size: 10.5))
                            .foregroundStyle(palette.textSubtle)
                        TextField(model.t(.collectionFilterPlaceholder), text: $model.collectionFilter)
                            .textFieldStyle(.plain)
                            .font(.system(size: 11.5))
                            .foregroundStyle(palette.textPrimary)
                            .frame(width: 150)
                    }
                    .padding(.horizontal, 8)
                    .padding(.vertical, 4)
                    .background(palette.elevated)
                    .clipShape(RoundedRectangle(cornerRadius: LGRadius.xs, style: .continuous))
                    .overlay(
                        RoundedRectangle(cornerRadius: LGRadius.xs, style: .continuous)
                            .stroke(palette.border, lineWidth: 1)
                    )

                    Toggle(isOn: $model.collectionAfterCurrent) {
                        Text(model.t(.collectionAfterCurrent))
                            .font(.system(size: 11, weight: .medium))
                            .foregroundStyle(palette.textSecondary)
                    }
                    .toggleStyle(.checkbox)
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
                                    .foregroundStyle(checked ? palette.accent : palette.textSubtle)

                                Text(String(format: "P%02d", ep.index))
                                    .font(.system(size: 10.5, weight: .semibold, design: .monospaced))
                                    .monospacedDigit()
                                    .foregroundStyle(ep.isCurrent ? palette.accent : palette.textMuted)
                                    .frame(width: 28, alignment: .leading)

                                Text(ep.title)
                                    .font(.system(size: 12))
                                    .foregroundStyle(palette.textPrimary)
                                    .lineLimit(1)

                                if ep.isCurrent {
                                    LinearPillBadge(
                                        text: model.lang.isChinese ? "当前" : "Current",
                                        tint: palette.accent,
                                        background: palette.accentSoft
                                    )
                                }

                                Spacer()

                                Text(ep.durationText)
                                    .font(.system(size: 11))
                                    .monospacedDigit()
                                    .foregroundStyle(palette.textSubtle)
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

    // MARK: - Download Queue

    private var downloadQueueSection: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack {
                Text(model.t(.queueSectionTitle))
                    .font(.system(size: 12.5, weight: .semibold))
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
                    LinearEmptyState(symbol: "tray", message: model.t(.noActiveTasks))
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
                        .fill(statusColor(task.status))
                        .frame(width: 7, height: 7)

                    VStack(alignment: .leading, spacing: 2) {
                        Text(task.title)
                            .font(.system(size: 12.5, weight: .medium))
                            .foregroundStyle(palette.textPrimary)
                            .lineLimit(1)
                        HStack(spacing: 6) {
                            Text(task.site)
                                .foregroundStyle(palette.textMuted)
                            Text("·")
                                .foregroundStyle(palette.textSubtle)
                            Text(L10n.taskStatusLabel(task.status, lang: model.lang))
                                .foregroundStyle(statusColor(task.status))
                            if !task.sizeText.isEmpty {
                                Text("·")
                                    .foregroundStyle(palette.textSubtle)
                                Text(task.sizeText)
                                    .monospacedDigit()
                                    .foregroundStyle(palette.textSubtle)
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
                                    .foregroundStyle(palette.textMuted)
                            }
                            Text("\(Int((task.progress * 100).rounded()))%")
                                .font(.system(size: 11.5, weight: .semibold))
                                .monospacedDigit()
                                .foregroundStyle(palette.accent)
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
                            }
                            .buttonStyle(LinearGhostButtonStyle(compact: true))

                            Button(model.t(.retryAction)) {
                                model.retryTask(task)
                            }
                            .buttonStyle(LinearPrimaryButtonStyle(compact: true))
                        }
                    }
                }

                if task.status == .running {
                    LinearProgressBar(progress: task.progress)
                }
            }
        }
    }

    private func statusColor(_ status: TaskStatus) -> Color {
        switch status {
        case .running, .queued: return palette.accent
        case .completed: return palette.green
        case .failed: return palette.red
        case .cancelled: return palette.textSubtle
        }
    }
}
