import LinkGetMenuBarCore
import SwiftUI

struct LibraryReaderView: View {
    @Environment(\.lgPalette) private var palette
    @ObservedObject var model: AppModel

    var body: some View {
        VStack(spacing: 0) {
            // Top bar with FTS5 search & filters
            VStack(alignment: .leading, spacing: 12) {
                HStack(alignment: .firstTextBaseline) {
                    VStack(alignment: .leading, spacing: 3) {
                        Text(model.t(.navLibrary))
                            .font(.system(size: 18, weight: .semibold))
                            .foregroundStyle(palette.textPrimary)
                        Text(model.t(.librarySubtitle))
                            .font(.system(size: 12))
                            .foregroundStyle(palette.textMuted)
                    }
                    Spacer()

                    // List / Cover-Grid toggle
                    HStack(spacing: 2) {
                        viewToggleButton(symbol: "list.bullet", label: model.t(.libraryViewList), active: !model.libraryGridMode) {
                            model.libraryGridMode = false
                        }
                        viewToggleButton(symbol: "square.grid.2x2", label: model.t(.libraryViewGrid), active: model.libraryGridMode) {
                            model.libraryGridMode = true
                        }
                    }
                    .padding(2)
                    .background(palette.surface)
                    .clipShape(RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous))
                    .overlay(
                        RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous)
                            .stroke(palette.border, lineWidth: 1)
                    )
                }

                HStack(spacing: 8) {
                    // FTS5 search input
                    HStack(spacing: 7) {
                        Image(systemName: "magnifyingglass")
                            .font(.system(size: 12))
                            .foregroundStyle(palette.textSubtle)
                        TextField(model.t(.librarySearchPlaceholder), text: $model.libraryQuery)
                            .textFieldStyle(.plain)
                            .font(.system(size: 12.5))
                            .foregroundStyle(palette.textPrimary)
                            .onSubmit {
                                Task { await model.refreshHistory() }
                            }
                        if !model.libraryQuery.isEmpty {
                            Button {
                                model.libraryQuery = ""
                            } label: {
                                Image(systemName: "xmark.circle.fill")
                                    .font(.system(size: 11.5))
                                    .foregroundStyle(palette.textSubtle)
                            }
                            .buttonStyle(.plain)
                        }
                    }
                    .padding(.horizontal, 10)
                    .padding(.vertical, 7)
                    .background(palette.surface)
                    .clipShape(RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous))
                    .overlay(
                        RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous)
                            .stroke(palette.border, lineWidth: 1)
                    )

                    // Folder filter pills
                    ScrollView(.horizontal, showsIndicators: false) {
                        HStack(spacing: 6) {
                            filterChip(title: model.t(.libraryAllFolders), active: model.libraryFolderFilter.isEmpty) {
                                model.libraryFolderFilter = ""
                            }
                            ForEach(model.availableLibraryFolders, id: \.self) { folder in
                                filterChip(title: folder, active: model.libraryFolderFilter == folder) {
                                    model.libraryFolderFilter = folder
                                }
                            }
                        }
                    }
                }
            }
            .padding(.horizontal, 22)
            .padding(.vertical, 16)

            LinearHairlineDivider()

            // Split view: List/Grid + Rich Inspector & Inline Reader
            HStack(spacing: 0) {
                ScrollView(.vertical, showsIndicators: false) {
                    if model.filteredLibraryEntries.isEmpty {
                        LinearEmptyState(symbol: "books.vertical", message: model.t(.libraryEmpty))
                    } else if model.libraryGridMode {
                        LazyVGrid(columns: [GridItem(.flexible(), spacing: 10), GridItem(.flexible(), spacing: 10)], spacing: 10) {
                            ForEach(model.filteredLibraryEntries) { entry in
                                coverCard(entry)
                            }
                        }
                        .padding(16)
                    } else {
                        LazyVStack(spacing: 6) {
                            ForEach(model.filteredLibraryEntries) { entry in
                                listRow(entry)
                            }
                        }
                        .padding(14)
                    }
                }
                .frame(maxWidth: .infinity)

                LinearHairlineDivider(vertical: true)

                inspectorPane
                    .frame(width: 318)
                    .background(palette.surface)
            }
        }
        .background(palette.canvas)
    }

    private func viewToggleButton(symbol: String, label: String, active: Bool, action: @escaping () -> Void) -> some View {
        Button(action: action) {
            HStack(spacing: 4) {
                Image(systemName: symbol)
                    .font(.system(size: 10.5))
                Text(label)
                    .font(.system(size: 11, weight: active ? .semibold : .medium))
            }
            .foregroundStyle(active ? palette.textPrimary : palette.textMuted)
            .padding(.horizontal, 8)
            .padding(.vertical, 4)
            .background(active ? palette.hover : Color.clear)
            .clipShape(RoundedRectangle(cornerRadius: LGRadius.xs, style: .continuous))
        }
        .buttonStyle(.plain)
    }

    private func filterChip(title: String, active: Bool, action: @escaping () -> Void) -> some View {
        Button(action: action) {
            Text(title)
                .font(.system(size: 11, weight: active ? .semibold : .medium))
                .foregroundStyle(active ? palette.accent : palette.textMuted)
                .padding(.horizontal, 9)
                .padding(.vertical, 5)
                .background(active ? palette.accentSoft : palette.surface)
                .clipShape(Capsule())
                .overlay(Capsule().stroke(active ? palette.accent.opacity(0.4) : palette.border, lineWidth: 1))
        }
        .buttonStyle(.plain)
    }

    private func listRow(_ entry: HistoryEntry) -> some View {
        let selected = model.selectedHistoryEntry?.id == entry.id
        return Button {
            model.selectedHistoryID = entry.id
        } label: {
            HStack(spacing: 10) {
                RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous)
                    .fill(selected ? palette.accentSoft : palette.elevated)
                    .frame(width: 34, height: 34)
                    .overlay(
                        Image(systemName: mediaSymbol(entry.mediaType))
                            .font(.system(size: 13.5, weight: .medium))
                            .foregroundStyle(selected ? palette.accent : palette.textMuted)
                    )

                VStack(alignment: .leading, spacing: 3) {
                    Text(entry.title)
                        .font(.system(size: 12.5, weight: .medium))
                        .foregroundStyle(palette.textPrimary)
                        .lineLimit(1)

                    HStack(spacing: 6) {
                        Text(entry.site)
                            .foregroundStyle(palette.accent)
                        if !entry.author.isEmpty {
                            Text("· \(entry.author)")
                                .foregroundStyle(palette.textMuted)
                        }
                        if !entry.qualitySummary.isEmpty {
                            Text("· \(entry.qualitySummary)")
                                .foregroundStyle(palette.textSubtle)
                        }
                    }
                    .font(.system(size: 10.5))
                    .lineLimit(1)
                }

                Spacer()

                VStack(alignment: .trailing, spacing: 2) {
                    if let bytes = entry.filesizeBytes {
                        Text(ByteFormatting.formatBytes(bytes))
                            .font(.system(size: 10.5, weight: .medium))
                            .monospacedDigit()
                            .foregroundStyle(palette.textSecondary)
                    }
                    if let dur = entry.durationSeconds {
                        Text(ByteFormatting.formatDuration(dur))
                            .font(.system(size: 10))
                            .monospacedDigit()
                            .foregroundStyle(palette.textSubtle)
                    }
                }
            }
            .padding(10)
            .background(selected ? palette.elevated : palette.surface)
            .clipShape(RoundedRectangle(cornerRadius: LGRadius.md, style: .continuous))
            .overlay(
                RoundedRectangle(cornerRadius: LGRadius.md, style: .continuous)
                    .stroke(selected ? palette.accentRing : palette.border, lineWidth: 1)
            )
        }
        .buttonStyle(.plain)
    }

    private func coverCard(_ entry: HistoryEntry) -> some View {
        let selected = model.selectedHistoryEntry?.id == entry.id
        return Button {
            model.selectedHistoryID = entry.id
        } label: {
            VStack(alignment: .leading, spacing: 8) {
                RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous)
                    .fill(palette.elevated)
                    .frame(height: 82)
                    .overlay(
                        VStack(spacing: 4) {
                            Image(systemName: mediaSymbol(entry.mediaType))
                                .font(.system(size: 20, weight: .light))
                                .foregroundStyle(selected ? palette.accent : palette.textMuted)
                            Text(entry.site)
                                .font(.system(size: 10, weight: .medium))
                                .foregroundStyle(palette.textSubtle)
                        }
                    )

                Text(entry.title)
                    .font(.system(size: 12, weight: .medium))
                    .foregroundStyle(palette.textPrimary)
                    .lineLimit(2)

                HStack {
                    Text(entry.folder.isEmpty ? entry.mediaType : entry.folder)
                        .font(.system(size: 10))
                        .foregroundStyle(palette.textMuted)
                    Spacer()
                    if let bytes = entry.filesizeBytes {
                        Text(ByteFormatting.formatBytes(bytes))
                            .font(.system(size: 10))
                            .monospacedDigit()
                            .foregroundStyle(palette.textSubtle)
                    }
                }
            }
            .padding(10)
            .background(selected ? palette.accentSoft : palette.surface)
            .clipShape(RoundedRectangle(cornerRadius: LGRadius.md, style: .continuous))
            .overlay(
                RoundedRectangle(cornerRadius: LGRadius.md, style: .continuous)
                    .stroke(selected ? palette.accentRing : palette.border, lineWidth: 1)
            )
        }
        .buttonStyle(.plain)
    }

    // MARK: - Rich Detail Inspector & Inline Reader

    private var inspectorPane: some View {
        ScrollView(.vertical, showsIndicators: false) {
            if let entry = model.selectedHistoryEntry {
                VStack(alignment: .leading, spacing: 14) {
                    HStack {
                        LinearPillBadge(
                            text: entry.site,
                            symbol: mediaSymbol(entry.mediaType),
                            tint: palette.accent,
                            background: palette.accentSoft
                        )
                        if !entry.folder.isEmpty {
                            LinearPillBadge(
                                text: entry.folder,
                                tint: palette.textSecondary,
                                background: palette.elevated
                            )
                        }
                        Spacer()
                    }

                    Text(entry.title)
                        .font(.system(size: 14, weight: .semibold))
                        .foregroundStyle(palette.textPrimary)
                        .fixedSize(horizontal: false, vertical: true)

                    // Metadata table
                    VStack(spacing: 6) {
                        metaRow(model.lang.isChinese ? "作者" : "Author", entry.author.isEmpty ? "—" : entry.author)
                        metaRow(model.lang.isChinese ? "规格" : "Format", entry.qualitySummary.isEmpty ? entry.mediaType : entry.qualitySummary)
                        if let bytes = entry.filesizeBytes {
                            metaRow(model.lang.isChinese ? "体积" : "Size", ByteFormatting.formatBytes(bytes))
                        }
                        if let dur = entry.durationSeconds {
                            metaRow(model.lang.isChinese ? "时长" : "Duration", ByteFormatting.formatDuration(dur))
                        }
                        metaRow(model.lang.isChinese ? "保存时间" : "Saved", entry.createdAt)
                    }
                    .padding(10)
                    .background(palette.elevated)
                    .clipShape(RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous))
                    .overlay(
                        RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous)
                            .stroke(palette.border, lineWidth: 1)
                    )

                    HStack(spacing: 8) {
                        Button(model.t(.revealInFinder)) {
                            model.revealInFinder(path: entry.outputPath)
                        }
                        .buttonStyle(LinearPrimaryButtonStyle(compact: true))
                        .disabled(entry.outputPath == nil)

                        Button(model.t(.libraryOpenOriginal)) {
                            model.openExternalURL(entry.url)
                        }
                        .buttonStyle(LinearGhostButtonStyle(compact: true))
                    }

                    if let md = entry.previewMarkdown, !md.isEmpty {
                        VStack(alignment: .leading, spacing: 6) {
                            Text(model.t(.libraryArticlePreview))
                                .font(.system(size: 11, weight: .semibold))
                                .foregroundStyle(palette.textMuted)
                            Text(md)
                                .font(.system(size: 11.5))
                                .foregroundStyle(palette.textSecondary)
                                .lineSpacing(3)
                                .padding(10)
                                .frame(maxWidth: .infinity, alignment: .leading)
                                .background(palette.elevated)
                                .clipShape(RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous))
                                .overlay(
                                    RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous)
                                        .stroke(palette.border, lineWidth: 1)
                                )
                        }
                    }

                    if let summary = entry.transcriptSummary, !summary.isEmpty {
                        VStack(alignment: .leading, spacing: 6) {
                            Text(model.t(.libraryTranscriptSummary))
                                .font(.system(size: 11, weight: .semibold))
                                .foregroundStyle(palette.accent)
                            Text(summary)
                                .font(.system(size: 11.5))
                                .foregroundStyle(palette.textSecondary)
                                .lineSpacing(3)
                                .padding(10)
                                .frame(maxWidth: .infinity, alignment: .leading)
                                .background(palette.accentSoft)
                                .clipShape(RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous))
                                .overlay(
                                    RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous)
                                        .stroke(palette.accent.opacity(0.3), lineWidth: 1)
                                )
                        }
                    }
                }
                .padding(16)
            } else {
                LinearEmptyState(symbol: "doc.text.magnifyingglass", message: model.t(.libraryEmpty))
                    .padding(16)
            }
        }
    }

    private func metaRow(_ key: String, _ value: String) -> some View {
        HStack {
            Text(key)
                .font(.system(size: 11))
                .foregroundStyle(palette.textSubtle)
            Spacer()
            Text(value)
                .font(.system(size: 11, weight: .medium))
                .monospacedDigit()
                .foregroundStyle(palette.textSecondary)
                .lineLimit(1)
        }
    }

    private func mediaSymbol(_ type: String) -> String {
        switch type.lowercased() {
        case "article": return "doc.richtext"
        case "read": return "text.magnifyingglass"
        case "audio": return "waveform"
        case "photo": return "photo"
        default: return "film"
        }
    }
}
