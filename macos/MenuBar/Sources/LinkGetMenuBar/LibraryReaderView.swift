import LinkGetMenuBarCore
import SwiftUI

struct LibraryReaderView: View {
    @Environment(\.lgPalette) private var palette
    @Environment(\.displayScale) private var displayScale
    @ObservedObject var model: AppModel
    @FocusState private var isSearchFocused: Bool

    private var hairline: CGFloat { 1.0 / max(1.0, displayScale) }

    private var isLibraryTrulyEmpty: Bool {
        model.state.history.isEmpty
            && model.libraryQuery.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
            && model.libraryFolderFilter.isEmpty
            && model.librarySiteFilter.isEmpty
    }

    var body: some View {
        VStack(spacing: 0) {
            // Aligned top bar with header, List/Grid toggle, search, folder chips & sort selector
            VStack(alignment: .leading, spacing: 12) {
                WorkspacePageHeader(
                    title: model.t(.navLibrary),
                    subtitle: model.t(.librarySubtitle)
                ) {
                    if !isLibraryTrulyEmpty {
                        LinearSegmentedControl(
                            options: [
                                LinearSegmentedOption(value: false, title: model.t(.libraryViewList), symbol: "list.bullet"),
                                LinearSegmentedOption(value: true, title: model.t(.libraryViewGrid), symbol: "square.grid.2x2"),
                            ],
                            selection: $model.libraryGridMode,
                            compact: true
                        )
                    }
                }

                if !isLibraryTrulyEmpty {
                    HStack(spacing: 8) {
                        // Instant search input (high-contrast LinearTextField)
                        HStack(spacing: 7) {
                            Image(systemName: "magnifyingglass")
                                .font(.system(size: 12))
                                .foregroundStyle(palette.textSecondary)
                            LinearTextField(
                                placeholder: model.t(.librarySearchPlaceholder),
                                text: $model.libraryQuery,
                                font: .system(size: 12.5),
                                onSubmit: { Task { await model.refreshHistory() } }
                            )
                            .focused($isSearchFocused)
                            if !model.libraryQuery.isEmpty {
                                Button {
                                    model.libraryQuery = ""
                                } label: {
                                    Image(systemName: "xmark.circle.fill")
                                        .font(.system(size: 11.5))
                                        .foregroundStyle(palette.textTertiary)
                                }
                                .buttonStyle(.plain)
                            }
                        }
                        .padding(.horizontal, 10)
                        .padding(.vertical, 6.5)
                        .frame(minWidth: 210, maxWidth: 280)
                        .background(palette.surface)
                        .clipShape(RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous))
                        .overlay(
                            RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous)
                                .strokeBorder(
                                    isSearchFocused ? palette.accentRing : palette.secondaryControlBorder,
                                    lineWidth: isSearchFocused ? 1.5 : (palette.isDark ? hairline : 1.0)
                                )
                        )

                        // Folder filter chips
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

                        Spacer(minLength: 4)

                        // Right-side sort selector
                        Menu {
                            ForEach(LibrarySortOrder.allCases) { order in
                                Button(sortLabel(order)) {
                                    model.librarySortOrder = order
                                }
                            }
                        } label: {
                            HStack(spacing: 5) {
                                Image(systemName: "arrow.up.arrow.down")
                                    .font(.system(size: 10))
                                    .foregroundStyle(palette.textSecondary)
                                Text(sortLabel(model.librarySortOrder))
                                    .font(.system(size: 11, weight: .medium))
                                    .foregroundStyle(palette.textPrimary)
                                    .lineLimit(1)
                                Image(systemName: "chevron.down")
                                    .font(.system(size: 8.5, weight: .semibold))
                                    .foregroundStyle(palette.textSecondary)
                            }
                            .padding(.horizontal, 9)
                            .padding(.vertical, 5)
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
                        .fixedSize()
                    }
                }
            }
            .padding(.horizontal, 22)
            .padding(.top, 22)
            .padding(.bottom, 14)

            LinearHairlineDivider()

            // Collapse 2-column split cleanly when truly empty OR when filter returns 0 matches (NEVER duplicate empty state!)
            if isLibraryTrulyEmpty {
                VStack(spacing: 12) {
                    RoundedRectangle(cornerRadius: LGRadius.md, style: .continuous)
                        .fill(palette.surface)
                        .frame(width: 48, height: 48)
                        .overlay(
                            Image(systemName: "books.vertical")
                                .font(.system(size: 20, weight: .light))
                                .foregroundStyle(palette.textSecondary)
                        )
                        .overlay(
                            RoundedRectangle(cornerRadius: LGRadius.md, style: .continuous)
                                .strokeBorder(palette.border, lineWidth: hairline)
                        )

                    VStack(spacing: 4) {
                        Text(model.t(.libraryEmptyTitle))
                            .font(.system(size: 14, weight: .semibold))
                            .foregroundStyle(palette.textPrimary)
                        Text(model.t(.libraryEmptySubtitle))
                            .font(.system(size: 12))
                            .foregroundStyle(palette.textSecondary)
                            .multilineTextAlignment(.center)
                    }

                    Button {
                        model.workspaceSection = .inbox
                    } label: {
                        HStack(spacing: 5) {
                            Image(systemName: "tray.and.arrow.down")
                                .font(.system(size: 11))
                            Text(model.t(.libraryGoToInbox))
                        }
                    }
                    .buttonStyle(LinearGhostButtonStyle())
                    .padding(.top, 4)
                }
                .frame(maxWidth: .infinity, maxHeight: .infinity)
                .padding(32)
            } else if model.filteredLibraryEntries.isEmpty {
                VStack(spacing: 10) {
                    LinearEmptyState(symbol: "magnifyingglass", message: model.t(.libraryEmpty))
                    Button(model.t(.clearAction)) {
                        model.libraryQuery = ""
                        model.libraryFolderFilter = ""
                        model.librarySiteFilter = ""
                    }
                    .buttonStyle(LinearGhostButtonStyle(compact: true))
                }
                .frame(maxWidth: .infinity, maxHeight: .infinity)
                .padding(32)
            } else {
                // Split view: List/Grid + Rich Markdown Inspector & Reader
                HStack(spacing: 0) {
                    ScrollView(.vertical, showsIndicators: false) {
                        if model.libraryGridMode {
                            LazyVGrid(columns: [GridItem(.flexible(), spacing: 10), GridItem(.flexible(), spacing: 10)], spacing: 10) {
                                ForEach(model.filteredLibraryEntries) { entry in
                                    coverCard(entry)
                                }
                            }
                            .padding(16)
                        } else {
                            LazyVStack(spacing: 8) {
                                ForEach(model.filteredLibraryEntries) { entry in
                                    listRow(entry)
                                }
                            }
                            .padding(16)
                        }
                    }
                    .frame(maxWidth: .infinity)

                    LinearHairlineDivider(vertical: true)

                    inspectorPane
                        .frame(width: 332)
                        .background(palette.surface)
                }
            }
        }
        .background(palette.canvas)
        .task {
            await model.refreshHistory()
        }
    }

    private func sortLabel(_ order: LibrarySortOrder) -> String {
        switch order {
        case .newest: return model.t(.sortNewest)
        case .largest: return model.t(.sortLargest)
        case .title: return model.t(.sortTitle)
        }
    }

    private func filterChip(title: String, active: Bool, action: @escaping () -> Void) -> some View {
        Button(action: action) {
            Text(title)
                .font(.system(size: 11, weight: active ? .semibold : .medium))
                .foregroundStyle(active ? palette.accentText : palette.textSecondary)
                .padding(.horizontal, 10)
                .padding(.vertical, 5)
                .background(Capsule().fill(active ? palette.accentSoft : palette.surface))
                .overlay(
                    Capsule()
                        .strokeBorder(active ? palette.accent.opacity(0.38) : palette.border, lineWidth: hairline)
                )
                .clipShape(Capsule())
        }
        .buttonStyle(.plain)
    }

    private func listRow(_ entry: HistoryEntry) -> some View {
        let selected = model.selectedHistoryEntry?.id == entry.id
        let tileColors = mediaTileStyle(entry.mediaType)
        return Button {
            model.selectedHistoryID = entry.id
        } label: {
            HStack(alignment: .top, spacing: 10) {
                RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous)
                    .fill(tileColors.bg)
                    .frame(width: 34, height: 34)
                    .overlay(
                        Image(systemName: mediaSymbol(entry.mediaType))
                            .font(.system(size: 13.5, weight: .medium))
                            .foregroundStyle(tileColors.fg)
                    )

                VStack(alignment: .leading, spacing: 4) {
                    Text(entry.title)
                        .font(.system(size: 12.5, weight: .medium))
                        .foregroundStyle(palette.textPrimary)
                        .lineLimit(2)
                        .multilineTextAlignment(.leading)

                    // Single composed line prevents double `...` truncation
                    composedRowSubtitle(entry)
                        .font(.system(size: 11))
                        .lineLimit(1)
                        .truncationMode(.tail)
                }

                Spacer(minLength: 6)

                VStack(alignment: .trailing, spacing: 3) {
                    if let bytes = entry.filesizeBytes {
                        Text(ByteFormatting.formatBytes(bytes))
                            .font(.system(size: 11, weight: .regular))
                            .monospacedDigit()
                            .foregroundStyle(palette.textTertiary)
                    }
                    if let dur = entry.durationSeconds {
                        Text(ByteFormatting.formatDuration(dur))
                            .font(.system(size: 10.5))
                            .monospacedDigit()
                            .foregroundStyle(palette.textTertiary)
                    }
                }
            }
            .padding(11)
            .background(selected ? (palette.isDark ? palette.elevated : palette.selectedCardFill) : palette.surface)
            .clipShape(RoundedRectangle(cornerRadius: LGRadius.md, style: .continuous))
            .overlay(
                RoundedRectangle(cornerRadius: LGRadius.md, style: .continuous)
                    .strokeBorder(selected ? palette.accentRing : palette.border, lineWidth: selected ? 1.5 : hairline)
            )
            .shadow(color: (!palette.isDark && !selected) ? Color.black.opacity(0.03) : Color.clear, radius: 2, y: 1)
        }
        .buttonStyle(.plain)
    }

    private func composedRowSubtitle(_ entry: HistoryEntry) -> Text {
        let siteText = Text(LinkDetector.localizedSiteName(entry.site, lang: model.lang))
            .foregroundColor(palette.accentText)
        var extras: [String] = []
        if !entry.author.isEmpty { extras.append(entry.author) }
        if !entry.qualitySummary.isEmpty { extras.append(entry.qualitySummary) }
        if extras.isEmpty {
            return siteText
        }
        return siteText + Text(" · " + extras.joined(separator: " · ")).foregroundColor(palette.textSecondary)
    }

    private func mediaTileStyle(_ type: String) -> (bg: Color, fg: Color) {
        switch type.lowercased() {
        case "article": return (palette.accentSoft, palette.accentText)
        case "read": return (palette.greenSoft, palette.greenText)
        case "video": return (palette.amberSoft, palette.amberText)
        case "audio": return (palette.greenSoft, palette.greenText)
        default: return (palette.elevated, palette.textSecondary)
        }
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
                                .foregroundStyle(selected ? palette.accentText : palette.textSecondary)
                            Text(LinkDetector.localizedSiteName(entry.site, lang: model.lang))
                                .font(.system(size: 10.5, weight: .medium))
                                .foregroundStyle(palette.textTertiary)
                        }
                    )

                Text(entry.title)
                    .font(.system(size: 12, weight: .medium))
                    .foregroundStyle(palette.textPrimary)
                    .lineLimit(2)

                HStack {
                    Text(entry.folder.isEmpty ? entry.mediaType : entry.folder)
                        .font(.system(size: 10.5))
                        .foregroundStyle(palette.textSecondary)
                    Spacer()
                    if let bytes = entry.filesizeBytes {
                        Text(ByteFormatting.formatBytes(bytes))
                            .font(.system(size: 11))
                            .monospacedDigit()
                            .foregroundStyle(palette.textTertiary)
                    }
                }
            }
            .padding(10)
            .background(selected ? palette.selectedCardFill : palette.surface)
            .clipShape(RoundedRectangle(cornerRadius: LGRadius.md, style: .continuous))
            .overlay(
                RoundedRectangle(cornerRadius: LGRadius.md, style: .continuous)
                    .strokeBorder(selected ? palette.accentRing : palette.border, lineWidth: selected ? 1.5 : hairline)
            )
        }
        .buttonStyle(.plain)
    }

    // MARK: - Rich Detail Inspector & Inline Rich Markdown Reader

    private var inspectorPane: some View {
        ScrollView(.vertical, showsIndicators: false) {
            if let entry = model.selectedHistoryEntry {
                VStack(alignment: .leading, spacing: 11) {
                    HStack(spacing: 6) {
                        LinearPillBadge(
                            text: LinkDetector.localizedSiteName(entry.site, lang: model.lang),
                            symbol: mediaSymbol(entry.mediaType),
                            tint: palette.accentText,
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
                        .font(.system(size: 14.5, weight: .semibold))
                        .foregroundStyle(palette.textPrimary)
                        .fixedSize(horizontal: false, vertical: true)

                    // Compact 2×2 metadata strip so Markdown + AI Summary fit cleanly without bottom clipping
                    let sizeAndDuration: String = {
                        var parts: [String] = []
                        if let bytes = entry.filesizeBytes { parts.append(ByteFormatting.formatBytes(bytes)) }
                        if let dur = entry.durationSeconds { parts.append(ByteFormatting.formatDuration(dur)) }
                        return parts.isEmpty ? "—" : parts.joined(separator: " · ")
                    }()
                    LazyVGrid(columns: [GridItem(.flexible(), spacing: 10), GridItem(.flexible(), spacing: 10)], alignment: .leading, spacing: 8) {
                        compactMetaCell(model.lang.isChinese ? "作者" : "Author", entry.author.isEmpty ? "—" : entry.author)
                        compactMetaCell(model.lang.isChinese ? "规格" : "Format", entry.qualitySummary.isEmpty ? entry.mediaType : entry.qualitySummary)
                        compactMetaCell(model.lang.isChinese ? "体积" : "Size", sizeAndDuration)
                        compactMetaCell(model.lang.isChinese ? "保存时间" : "Saved", entry.createdAt.isEmpty ? "—" : entry.createdAt)
                    }
                    .padding(10)
                    .background(palette.elevated)
                    .clipShape(RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous))
                    .overlay(
                        RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous)
                            .strokeBorder(palette.border, lineWidth: hairline)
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
                                .foregroundStyle(palette.textSecondary)
                            RichMarkdownArticleView(markdown: md)
                                .padding(12)
                                .frame(maxWidth: .infinity, alignment: .leading)
                                .background(palette.elevated)
                                .clipShape(RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous))
                                .overlay(
                                    RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous)
                                        .strokeBorder(palette.border, lineWidth: hairline)
                                )
                        }
                    }

                    if let summary = entry.transcriptSummary, !summary.isEmpty {
                        VStack(alignment: .leading, spacing: 6) {
                            Text(model.t(.libraryTranscriptSummary))
                                .font(.system(size: 11, weight: .semibold))
                                .foregroundStyle(palette.accentText)
                            Text(summary)
                                .font(.system(size: 12.5))
                                .foregroundStyle(palette.textSecondary)
                                .lineSpacing(4)
                                .textSelection(.enabled)
                                .padding(12)
                                .frame(maxWidth: .infinity, alignment: .leading)
                                .background(palette.accentSoft)
                                .clipShape(RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous))
                                .overlay(
                                    RoundedRectangle(cornerRadius: LGRadius.sm, style: .continuous)
                                        .strokeBorder(palette.accent.opacity(0.28), lineWidth: hairline)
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

    private func compactMetaCell(_ key: String, _ value: String) -> some View {
        VStack(alignment: .leading, spacing: 2) {
            Text(key)
                .font(.system(size: 10))
                .foregroundStyle(palette.textTertiary)
            Text(value)
                .font(.system(size: 11, weight: .medium))
                .monospacedDigit()
                .foregroundStyle(palette.textPrimary)
                .lineLimit(1)
        }
        .frame(maxWidth: .infinity, alignment: .leading)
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

// MARK: - Rich Markdown Renderer (Headings, Bullet Lists, Inline Styling, Zero Raw `#` / Backticks)

private enum MarkdownBlock: Identifiable {
    case heading(id: Int, level: Int, text: String)
    case bullet(id: Int, text: String)
    case paragraph(id: Int, text: String)

    var id: Int {
        switch self {
        case .heading(let id, _, _), .bullet(let id, _), .paragraph(let id, _):
            return id
        }
    }
}

struct RichMarkdownArticleView: View {
    @Environment(\.lgPalette) private var palette
    let markdown: String

    private var blocks: [MarkdownBlock] {
        var result: [MarkdownBlock] = []
        var paragraphLines: [String] = []
        var nextID = 0

        func flushParagraph() {
            guard !paragraphLines.isEmpty else { return }
            let joined = paragraphLines.joined(separator: " ")
            result.append(.paragraph(id: nextID, text: joined))
            nextID += 1
            paragraphLines.removeAll()
        }

        for rawLine in markdown.components(separatedBy: .newlines) {
            let trimmed = rawLine.trimmingCharacters(in: .whitespaces)
            if trimmed.isEmpty {
                flushParagraph()
                continue
            }
            if trimmed.hasPrefix("### ") {
                flushParagraph()
                result.append(.heading(id: nextID, level: 3, text: String(trimmed.dropFirst(4))))
                nextID += 1
            } else if trimmed.hasPrefix("## ") {
                flushParagraph()
                result.append(.heading(id: nextID, level: 2, text: String(trimmed.dropFirst(3))))
                nextID += 1
            } else if trimmed.hasPrefix("# ") {
                flushParagraph()
                result.append(.heading(id: nextID, level: 1, text: String(trimmed.dropFirst(2))))
                nextID += 1
            } else if trimmed.hasPrefix("- ") || trimmed.hasPrefix("* ") {
                flushParagraph()
                result.append(.bullet(id: nextID, text: String(trimmed.dropFirst(2))))
                nextID += 1
            } else {
                paragraphLines.append(trimmed)
            }
        }
        flushParagraph()
        return result
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            ForEach(blocks) { block in
                switch block {
                case .heading(_, let level, let text):
                    inlineText(text)
                        .font(.system(size: level == 1 ? 15 : 13.5, weight: .semibold))
                        .foregroundStyle(palette.textPrimary)
                        .lineSpacing(3)
                        .padding(.top, level == 1 ? 2 : 4)
                case .bullet(_, let text):
                    HStack(alignment: .top, spacing: 7) {
                        Text("•")
                            .font(.system(size: 13, weight: .semibold))
                            .foregroundStyle(palette.accentText)
                            .padding(.top, 0.5)
                        inlineText(text)
                            .font(.system(size: 12.5))
                            .foregroundStyle(palette.textSecondary)
                            .lineSpacing(3.5)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                    .padding(.leading, 4)
                case .paragraph(_, let text):
                    inlineText(text)
                        .font(.system(size: 12.5))
                        .foregroundStyle(palette.textSecondary)
                        .lineSpacing(3.5)
                        .fixedSize(horizontal: false, vertical: true)
                }
            }
        }
        .textSelection(.enabled)
    }

    private func inlineText(_ source: String) -> Text {
        if let attributed = try? AttributedString(
            markdown: source,
            options: AttributedString.MarkdownParsingOptions(interpretedSyntax: .inlineOnlyPreservingWhitespace)
        ) {
            return Text(attributed)
        }
        let cleaned = source.replacingOccurrences(of: "`", with: "")
        return Text(cleaned)
    }
}
