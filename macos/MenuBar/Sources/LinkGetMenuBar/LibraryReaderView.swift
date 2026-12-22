import LinkGetMenuBarCore
import SwiftUI

struct LibraryToolbar: View {
    @ObservedObject var model: AppModel
    @FocusState private var searching: Bool

    var body: some View {
        HStack(spacing: 10) {
            Menu {
                Picker(model.t(.libraryAllFolders), selection: $model.libraryFolderFilter) {
                    Text(model.t(.libraryAllFolders)).tag("")
                    ForEach(model.availableLibraryFolders, id: \.self) { Text(site($0)).tag($0) }
                }.pickerStyle(.inline)
                Divider()
                Picker(model.t(.libraryAllSites), selection: $model.librarySiteFilter) {
                    Text(model.t(.libraryAllSites)).tag("")
                    ForEach(model.availableLibrarySites, id: \.self) { Text(site($0)).tag($0) }
                }.pickerStyle(.inline)
            } label: {
                let filter = model.libraryFolderFilter.isEmpty ? model.librarySiteFilter : model.libraryFolderFilter
                Text(filter.isEmpty ? model.t(.libraryAllFolders) : site(filter))
                .lineLimit(1)
            }.frame(maxWidth: 128).fixedSize(horizontal: true, vertical: false)
            Menu {
                Picker(model.t(.sortNewest), selection: $model.librarySortOrder) {
                    ForEach(LibrarySortOrder.allCases) { Text(sortLabel($0)).tag($0) }
                }.pickerStyle(.inline)
            } label: { Text(sortLabel(model.librarySortOrder)) }.fixedSize()
            Picker(model.t(.navLibrary), selection: $model.libraryGridMode) {
                Image(systemName: "square.grid.2x2").accessibilityLabel(model.t(.libraryViewGrid)).tag(true)
                Image(systemName: "list.bullet").accessibilityLabel(model.t(.libraryViewList)).tag(false)
            }.labelsHidden().pickerStyle(.segmented).fixedSize()
            WorkspaceField(placeholder: model.t(.searchShortcut), text: $model.libraryQuery,
                           clearLabel: model.t(.clearAction),
                           onSubmit: { Task { await model.refreshHistory(search: true) } })
                .frame(width: 138)
                .focused($searching)
                .background(Button("") { searching = true }.keyboardShortcut("f").opacity(0).frame(width: 0, height: 0))
        }.menuStyle(.borderlessButton).font(.system(size: 12))
    }

    private func site(_ name: String) -> String { LinkDetector.localizedSiteName(name, lang: model.lang) }
    private func sortLabel(_ order: LibrarySortOrder) -> String {
        switch order {
        case .newest: return model.t(.sortNewest)
        case .largest: return model.t(.sortLargest)
        case .title: return model.t(.sortTitle)
        }
    }
}

struct LibraryReaderView: View {
    @Environment(\.lgPalette) private var palette
    @ObservedObject var model: AppModel
    @State private var preview: URL?

    private var groups: [(label: String, items: [HistoryEntry])] {
        let items = model.filteredLibraryEntries
        guard model.librarySortOrder == .newest else { return [("", items)] }
        let calendar = Calendar.current
        let now = model.isHeadlessCapture ? Date(timeIntervalSince1970: 1797768000) : Date()
        let formatter = DateFormatter()
        formatter.locale = Locale(identifier: "en_US_POSIX")
        formatter.dateFormat = "yyyy-MM-dd"
        let cutoff = calendar.date(byAdding: .day, value: -6, to: now) ?? now
        let recent = formatter.string(from: cutoff)
        return [(model.t(.lastSevenDays), items.filter { $0.createdAt >= recent }),
                (model.t(.earlier), items.filter { $0.createdAt < recent })].filter { !$0.1.isEmpty }
    }

    var body: some View {
        Group {
            if let selected = model.selectedHistoryEntry {
                HStack(spacing: 0) {
                    browser(selected)
                    LinearHairlineDivider(vertical: true)
                    inspector(selected).frame(width: 265).id(selected.id)
                }
            } else {
                let filtered = !model.libraryQuery.isEmpty || !model.libraryFolderFilter.isEmpty || !model.librarySiteFilter.isEmpty
                VStack(spacing: 14) {
                    LinearEmptyState(symbol: filtered ? "magnifyingglass" : "books.vertical",
                                     message: model.t(filtered ? .libraryEmpty : .libraryEmptyTitle),
                                     subtitle: filtered ? nil : model.t(.libraryEmptySubtitle))
                    if filtered {
                        Button(model.t(.clearAction)) {
                            model.libraryFolderFilter = ""
                            model.librarySiteFilter = ""
                            model.libraryQuery = ""
                        }
                    } else {
                        Button(model.t(.libraryGoToInbox)) { model.workspaceSection = .inbox }
                    }
                }
            }
        }
        .foregroundStyle(palette.textPrimary)
        .task { await model.refreshHistory() }
    }

    private func browser(_ selected: HistoryEntry) -> some View {
        let sections = groups
        return GeometryReader { geo in
            let columns = model.libraryGridMode ? max(2, Int((geo.size.width - 20) / 145)) : 1
            ScrollViewReader { scroll in
                ScrollView {
                    VStack(alignment: .leading, spacing: 22) {
                        ForEach(sections, id: \.label) { section in
                            VStack(alignment: .leading, spacing: 11) {
                                if !section.label.isEmpty {
                                    Text(section.label).font(.system(size: 12, weight: .semibold)).foregroundStyle(palette.textSecondary)
                                }
                                LazyVGrid(columns: Array(repeating: GridItem(.flexible(), spacing: 14, alignment: .top), count: columns),
                                          spacing: model.libraryGridMode ? 18 : 3) {
                                    ForEach(section.items) { item in
                                        tile(item, selected: item.id == selected.id).id(item.id)
                                    }
                                }
                            }
                        }
                    }.padding(20)
                }
                .mediaKeys(model: model, sections: sections.map { $0.items.map(\.id) },
                           selection: Binding(get: { model.selectedHistoryEntry?.id }, set: { model.selectedHistoryID = $0 }),
                           columns: columns, path: selected.outputPath, preview: $preview, scroll: scroll)
            }
        }
    }

    private func tile(_ item: HistoryEntry, selected: Bool) -> some View {
        let grid = model.libraryGridMode
        let layout = grid ? AnyLayout(VStackLayout(alignment: .leading, spacing: 8)) : AnyLayout(HStackLayout(spacing: 10))
        let duration = item.durationSeconds.map { ByteFormatting.formatDuration($0) } ?? ""
        return layout {
            MediaCover(title: item.title, kind: item.mediaType, entry: item, duration: duration,
                       demo: model.isHeadlessCapture ? ["102": 3, "103": 1, "106": 2][item.id, default: 0] : nil)
                .aspectRatio(1.62, contentMode: .fit).frame(width: grid ? nil : 70)
                .overlay {
                    if selected && grid {
                        RoundedRectangle(cornerRadius: 9).stroke(palette.accent, lineWidth: 2).padding(-3)
                    }
                }
            VStack(alignment: .leading, spacing: 4) {
                Text(item.title).font(.system(size: 12.5, weight: .medium)).lineLimit(2)
                Text([LinkDetector.localizedSiteName(item.site, lang: model.lang),
                      QualityFormatting.caption(item.qualitySummary, detailed: false, lang: model.lang)]
                    .filter { !$0.isEmpty }.joined(separator: " · "))
                    .font(.system(size: 11)).foregroundStyle(palette.textSecondary).lineLimit(2)
            }.frame(maxWidth: .infinity, alignment: .leading)
            if !grid, let bytes = item.filesizeBytes {
                Text(ByteFormatting.formatBytes(bytes)).font(.caption).foregroundStyle(palette.textSecondary)
            }
        }
        .padding(grid ? 0 : 7)
        .background(selected && !grid ? palette.selectedCardFill : .clear, in: RoundedRectangle(cornerRadius: 7))
        .contentShape(Rectangle())
        .onTapGesture { NSApp.keyWindow?.makeFirstResponder(nil); model.selectedHistoryID = item.id }
        .accessibilityElement(children: .combine).accessibilityAddTraits(selected ? [.isSelected, .isButton] : .isButton)
        .accessibilityAction { model.selectedHistoryID = item.id }
        .modifier(FileActions(model: model, path: item.outputPath, original: item.url, preview: $preview, inPhotos: item.isInPhotos))
    }

    private func inspector(_ entry: HistoryEntry) -> some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 14) {
                Text(entry.title).font(.system(size: 16, weight: .semibold)).fixedSize(horizontal: false, vertical: true)
                VStack(alignment: .leading, spacing: 5) {
                    Text([entry.author, String(entry.createdAt.prefix(10))].filter { !$0.isEmpty }.joined(separator: " · "))
                    Text([LinkDetector.localizedSiteName(entry.site, lang: model.lang),
                          QualityFormatting.caption(entry.qualitySummary, detailed: true, lang: model.lang),
                          entry.filesizeBytes.map(ByteFormatting.formatBytes) ?? ""].filter { !$0.isEmpty }.joined(separator: " · "))
                }.font(.system(size: 12)).foregroundStyle(palette.textSecondary)
                if let summary = entry.transcriptSummary {
                    VStack(alignment: .leading, spacing: 6) {
                        Text(model.t(.summary)).font(.headline)
                        Text(summary).font(.system(size: 13)).lineSpacing(4)
                    }
                }
                if let text = entry.previewMarkdown { RichMarkdownArticleView(markdown: text) }
                InspectorLinks(model: model, entry: entry)
            }
            .textSelection(.enabled).frame(maxWidth: .infinity, alignment: .leading).padding(20)
        }
    }
}

private struct InspectorLinks: View {
    @Environment(\.lgPalette) private var palette
    @ObservedObject var model: AppModel
    let entry: HistoryEntry
    @StateObject private var lookup = FileLookup()
    private var target: FileTarget { FileTarget(id: entry.id, path: entry.outputPath) }

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            if let file = lookup.file(for: target) {
                HStack(spacing: 14) {
                    Button(model.t(.openAction)) { NSWorkspace.shared.open(file) }
                    Button(model.t(.revealInFinder)) { NSWorkspace.shared.activateFileViewerSelecting([file]) }
                }
            } else if entry.isInPhotos {
                Text(model.t(.savedInPhotos)).foregroundStyle(palette.textSecondary)
                Button(model.t(.openPhotos), action: openPhotos)
            } else {
                Text(model.t(.fileUnavailable)).foregroundStyle(palette.textSecondary)
            }
            Button(model.t(.libraryOpenOriginal)) { model.openExternalURL(entry.url) }
        }
        .font(.system(size: 12)).buttonStyle(.link).foregroundStyle(palette.accentText)
        .modifier(LocalFileMonitor(target: target, lookup: lookup))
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
