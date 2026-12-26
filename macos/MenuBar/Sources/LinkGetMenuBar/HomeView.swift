import AppKit
import LinkGetMenuBarCore
import SwiftUI

/// Everything saved, with the link in the input and current saves above it.
struct HomeView: View {
    @Environment(\.lgPalette) private var palette
    @ObservedObject var model: AppModel
    @State private var preview: URL?
    @State private var reading = false

    var body: some View {
        HStack(alignment: .top, spacing: 14) {
            if !(reading && detail != nil) { page }
            if let entry = detail {
                LibraryDetailView(model: model, entry: entry, reading: $reading, preview: $preview)
                    .frame(maxWidth: reading ? .infinity : 268)
                    .id(entry.id)
                    .padding(.top, 10).padding(.bottom, 14)
                    .transition(.move(edge: .trailing).combined(with: .opacity))
            }
        }
        .padding(.horizontal, 14)
        .animation(.easeOut(duration: 0.16), value: model.selectedHistoryID == nil)
        .onChange(of: model.selectedHistoryID) { _ in reading = false }
        .task { await model.refreshHistory() }
    }

    private var detail: HistoryEntry? { model.inboxPicker == nil ? model.selectedHistoryEntry : nil }

    private var page: some View {
        GeometryReader { geo in
            let columns = model.libraryGridMode ? max(2, Int((geo.size.width + 12) / 172)) : 1
            let sections = sections
            ScrollViewReader { scroll in
                ScrollView {
                    VStack(alignment: .leading, spacing: 16) {
                        if !model.isSearching {
                            Notices(model: model, inWindow: true).padding(.horizontal, 14)
                            if let picker = model.inboxPicker {
                                CloudBtTgView(model: model, picker: picker)
                            } else if model.hasLink {
                                LinkCard(model: model, narrow: geo.size.width < 520)
                            }
                            DiagnosisSlot(model: model)
                            JobList(model: model, inWindow: true)
                        }
                        if model.inboxPicker == nil { library(sections, columns: columns) }
                    }
                    .padding(.top, 10).padding(.bottom, 20).padding(.horizontal, 14)
                    .frame(maxWidth: .infinity, minHeight: geo.size.height, alignment: .top)
                    .background {
                        Color.clear.contentShape(Rectangle()).onTapGesture {
                            NSApp.keyWindow?.makeFirstResponder(nil)
                            model.selectedHistoryID = nil
                        }
                    }
                }
                .scrollIndicators(.never)
                .mask { ScrollEdgeFade() }
                .padding(.horizontal, -14) // Room for the shadows of the cards.
                .mediaKeys(model: model, sections: sections.map { $0.items.map(\.id) },
                           selection: $model.selectedHistoryID,
                           columns: columns, path: model.selectedHistoryEntry?.outputPath, preview: $preview, scroll: scroll)
            }
        }
    }

    // MARK: - Library

    private var sections: [(label: String, items: [HistoryEntry])] {
        let items = model.filteredLibraryEntries
        guard model.librarySortOrder == .newest, !model.isSearching else { return [("", items)] }
        let now = model.isHeadlessCapture ? Date(timeIntervalSince1970: 1797768000) : Date()
        let formatter = DateFormatter()
        formatter.locale = Locale(identifier: "en_US_POSIX")
        formatter.dateFormat = "yyyy-MM-dd"
        let recent = formatter.string(from: Calendar.current.date(byAdding: .day, value: -6, to: now) ?? now)
        let groups = [("", items.filter { $0.createdAt >= recent }), (model.t(.earlier), items.filter { $0.createdAt < recent })]
            .filter { !$0.1.isEmpty }
        return groups.count == 2 ? groups : [("", items)]
    }

    private var isFiltered: Bool { !model.libraryFolderFilter.isEmpty || !model.librarySiteFilter.isEmpty }

    @ViewBuilder private func library(_ sections: [(label: String, items: [HistoryEntry])], columns: Int) -> some View {
        let count = sections.reduce(0) { $0 + $1.items.count }
        if count == 0 && !model.isSearching && !isFiltered {
            if !model.hasLink && model.state.tasks.isEmpty {
                VStack(spacing: 10) {
                    Image(systemName: "square.and.arrow.down").font(.system(size: 34, weight: .light)).foregroundStyle(palette.textSecondary)
                    Text(model.tr("在上面粘贴一个链接", "Paste a link above")).font(.system(size: 16, weight: .semibold))
                    Text(model.tr("保存过的视频、图片和文章都会出现在这里", "Videos, images and articles you save appear here"))
                        .font(.system(size: 13)).foregroundStyle(palette.textSecondary)
                }.foregroundStyle(palette.textPrimary).frame(maxWidth: .infinity).padding(.top, 130)
            }
        } else {
            VStack(alignment: .leading, spacing: 10) {
                HStack(spacing: 14) {
                    Text(model.isSearching ? model.tr("找到 \(count) 个", "\(count) found") : model.tr("最近保存", "Recently Saved"))
                        .font(.system(size: 14, weight: .semibold))
                    Spacer()
                    filterMenu
                    Button { model.libraryGridMode.toggle() } label: {
                        Image(systemName: model.libraryGridMode ? "list.bullet" : "square.grid.2x2").font(.system(size: 13))
                    }
                    .iconButton(layout: 22)
                    .help(model.t(model.libraryGridMode ? .libraryViewList : .libraryViewGrid))
                    .accessibilityLabel(model.t(model.libraryGridMode ? .libraryViewList : .libraryViewGrid))
                }.foregroundStyle(palette.textSecondary).padding(.horizontal, 6)
                if count == 0 {
                    Text(model.t(.libraryEmpty)).font(.system(size: 13)).foregroundStyle(palette.textSecondary)
                        .frame(maxWidth: .infinity).padding(.top, 60)
                }
                ForEach(sections, id: \.label) { section in
                    if !section.label.isEmpty {
                        Text(section.label).font(.system(size: 14, weight: .semibold)).foregroundStyle(palette.textSecondary)
                            .padding(.horizontal, 6).padding(.top, 10)
                    }
                    LazyVGrid(columns: Array(repeating: GridItem(.flexible(), spacing: 12, alignment: .top), count: columns),
                              alignment: .leading, spacing: model.libraryGridMode ? 15 : 2) {
                        ForEach(section.items) { tile($0).id($0.id) }
                    }
                }
            }
        }
    }

    private var filterMenu: some View {
        let filter = model.libraryFolderFilter.isEmpty ? model.librarySiteFilter : model.libraryFolderFilter
        return Menu {
            MenuChoices(selection: $model.librarySiteFilter,
                        options: [("", model.tr("全部来源", "All Sources"))] + model.availableLibrarySites.map { ($0, site($0)) })
            Divider()
            if !model.availableLibraryFolders.isEmpty {
                Picker(model.tr("收藏夹", "Folder"), selection: $model.libraryFolderFilter) {
                    Text(model.t(.libraryAllFolders)).tag("")
                    ForEach(model.availableLibraryFolders, id: \.self) { Text($0).tag($0) }
                }
            }
            Picker(model.tr("排序", "Sort"), selection: $model.librarySortOrder) {
                Text(model.t(.sortNewest)).tag(LibrarySortOrder.newest)
                Text(model.t(.sortLargest)).tag(LibrarySortOrder.largest)
                Text(model.t(.sortTitle)).tag(LibrarySortOrder.title)
            }
        } label: {
            HStack(spacing: 5) {
                Text(filter.isEmpty ? model.tr("全部来源", "All Sources") : site(filter)).font(.system(size: 13)).lineLimit(1)
                Image(systemName: "chevron.up.chevron.down").font(.system(size: 9, weight: .semibold))
            }.frame(height: 26).menuArea(outset: 9)
        }
        .fixedSize().menuButton(model.tr("筛选和排序", "Filter and Sort"), value: filter.isEmpty ? "" : site(filter), shape: Capsule(), outset: 9)
    }

    private func site(_ name: String) -> String { LinkDetector.localizedSiteName(name, lang: model.lang) }

    private func tile(_ item: HistoryEntry) -> some View {
        let grid = model.libraryGridMode
        let selected = item.id == model.selectedHistoryID
        let layout = grid ? AnyLayout(VStackLayout(alignment: .leading, spacing: 6)) : AnyLayout(HStackLayout(spacing: 12))
        return layout {
            MediaCover(title: item.title, kind: item.mediaType, entry: item,
                       duration: item.durationSeconds.map { ByteFormatting.formatDuration($0) } ?? "",
                       demo: model.isHeadlessCapture ? ["102": 3, "103": 1, "106": 2][item.id, default: 0] : nil,
                       radius: grid ? 12 : 7)
                .aspectRatio(1.6, contentMode: .fit).frame(width: grid ? nil : 64)
                .padding(grid ? 3 : 0)
                .overlay {
                    if selected && grid {
                        RoundedRectangle(cornerRadius: 15, style: .continuous).strokeBorder(palette.accent, lineWidth: 2.5)
                    }
                }
            VStack(alignment: .leading, spacing: 3) {
                Text(item.title).font(.system(size: 13, weight: .medium)).lineLimit(1)
                Text([site(item.site), QualityFormatting.caption(item.qualitySummary, detailed: false, lang: model.lang)]
                    .filter { !$0.isEmpty }.joined(separator: " · "))
                    .font(.system(size: 11.5)).foregroundStyle(palette.textSecondary).lineLimit(1)
            }.padding(.horizontal, grid ? 4 : 0).frame(maxWidth: .infinity, alignment: .leading)
            if !grid {
                Text([item.filesizeBytes.map(ByteFormatting.formatBytes) ?? "", String(item.createdAt.prefix(10))]
                    .filter { !$0.isEmpty }.joined(separator: " · "))
                    .font(.system(size: 12)).monospacedDigit().foregroundStyle(palette.textSecondary)
                    .lineLimit(1).fixedSize()
            }
        }
        .foregroundStyle(palette.textPrimary)
        .padding(grid ? 0 : 7)
        .background(selected && !grid ? palette.elevated : .clear, in: RoundedRectangle(cornerRadius: 12, style: .continuous))
        .padding(grid ? 4 : 0)
        .contentShape(Rectangle())
        .feedback(RoundedRectangle(cornerRadius: grid ? 18 : 12, style: .continuous))
        .help(item.title)
        .onTapGesture { NSApp.keyWindow?.makeFirstResponder(nil); model.selectedHistoryID = item.id }
        .simultaneousGesture(TapGesture(count: 2).onEnded { open(item) })
        .accessibilityElement(children: .combine).accessibilityAddTraits(selected ? [.isSelected, .isButton] : .isButton)
        .accessibilityAction { model.selectedHistoryID = item.id }
        .modifier(FileActions(model: model, path: item.outputPath, original: item.url, preview: $preview, inPhotos: item.isInPhotos))
        .padding(grid ? -4 : 0)
    }

    private func open(_ item: HistoryEntry) {
        if let file = existingFile(item.outputPath) { NSWorkspace.shared.open(file) } else if item.isInPhotos { openPhotos() }
    }
}

/// Content dissolves under the input instead of being cut off.
struct ScrollEdgeFade: View {
    var body: some View {
        VStack(spacing: 0) {
            LinearGradient(colors: [.clear, .black], startPoint: .top, endPoint: .bottom).frame(height: 10)
            Color.black
        }
    }
}

/// Preview of the link in the input, with everything that can be chosen before saving.
struct LinkCard: View {
    @Environment(\.lgPalette) private var palette
    @ObservedObject var model: AppModel
    var narrow = false

    var body: some View {
        if model.isBatch {
            let layout = narrow ? AnyLayout(VStackLayout(alignment: .leading, spacing: 12)) : AnyLayout(HStackLayout(alignment: .top, spacing: 18))
            layout {
                BatchLinks(model: model, limit: 6).frame(maxWidth: narrow ? .infinity : 300)
                SaveOptionRows(model: model, showsRange: true)
            }.padding(.horizontal, 12)
        } else { card }
    }

    private var card: some View {
        let summary = model.visiblePreview
        let layout = narrow ? AnyLayout(VStackLayout(alignment: .leading, spacing: 12)) : AnyLayout(HStackLayout(alignment: .top, spacing: 18))
        return layout {
            MediaCover(title: summary?.title ?? "", kind: summary?.kind ?? "", thumbnail: summary?.thumbnailURL,
                       proxy: model.state.settings.proxyOverride, duration: summary?.durationText ?? "",
                       demo: model.isHeadlessCapture && summary != nil ? 0 : nil, radius: 13)
                .frame(width: 236, height: 148)
                .overlay { if model.previewLoading { ProgressView().controlSize(.small) } }
            VStack(alignment: .leading, spacing: 0) {
                Text(title(summary)).font(.system(size: 16, weight: .semibold)).lineLimit(2)
                subtitle(summary).font(.system(size: 12.5)).foregroundStyle(palette.textSecondary)
                    .padding(.top, 4).padding(.bottom, 8)
                SaveOptionRows(model: model, showsRange: true)
            }.frame(maxWidth: .infinity, alignment: .leading)
        }
        .foregroundStyle(palette.textPrimary)
        .padding(.horizontal, 12)
    }

    private func title(_ summary: InspectSummary?) -> String {
        if let summary, !summary.title.isEmpty { return summary.title }
        return LinkDetector.compactDisplayToken(for: model.currentNormalizedURL)
    }

    @ViewBuilder private func subtitle(_ summary: InspectSummary?) -> some View {
        if let summary {
            let site = LinkDetector.localizedSiteName(summary.site, lang: model.lang)
            if let collection = summary.collection, let index = collection.currentIndex {
                Text(site + " · " + String(format: model.t(.episodePosition), index, collection.episodes.count))
            } else {
                Text([site, summary.author].filter { !$0.isEmpty }.joined(separator: " · ")).lineLimit(1)
            }
        } else if model.previewFailed {
            HStack(spacing: 8) {
                Text(model.tr("读不到预览，仍然可以直接保存", "No preview, but you can still save"))
                Button(model.t(.retryAction)) { model.runInspect() }.buttonStyle(RowButtonStyle())
            }
        } else {
            Text(model.previewLoading ? model.t(.loadingPreview) : model.detectedInputLink?.localizedSiteName(lang: model.lang) ?? "")
        }
    }
}
