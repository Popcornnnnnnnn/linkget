import AppKit
import LinkGetMenuBarCore
import SwiftUI

/// Floating card for the selected library item. Reading mode gives the text the whole page.
struct LibraryDetailView: View {
    @Environment(\.lgPalette) private var palette
    @ObservedObject var model: AppModel
    let entry: HistoryEntry
    @Binding var reading: Bool
    @Binding var preview: URL?
    @StateObject private var lookup = FileLookup()

    private var target: FileTarget { FileTarget(id: entry.id, path: entry.outputPath) }
    private var hasText: Bool { entry.previewMarkdown?.isEmpty == false }

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 11) {
                if !reading {
                    MediaCover(title: entry.title, kind: entry.mediaType, entry: entry,
                               duration: entry.durationSeconds.map { ByteFormatting.formatDuration($0) } ?? "",
                               demo: model.isHeadlessCapture ? 0 : nil, radius: 13)
                        .aspectRatio(1.6, contentMode: .fit)
                }
                Text(entry.title).font(.system(size: reading ? 22 : 16, weight: .semibold))
                    .fixedSize(horizontal: false, vertical: true)
                VStack(alignment: .leading, spacing: 4) {
                    Text([entry.author, String(entry.createdAt.prefix(10))].filter { !$0.isEmpty }.joined(separator: " · "))
                    Text([LinkDetector.localizedSiteName(entry.site, lang: model.lang),
                          QualityFormatting.caption(entry.qualitySummary, detailed: true, lang: model.lang),
                          entry.filesizeBytes.map(ByteFormatting.formatBytes) ?? ""].filter { !$0.isEmpty }.joined(separator: " · "))
                }.font(.system(size: 12.5)).foregroundStyle(palette.textSecondary)
                actions.padding(.vertical, 3)
                if let summary = entry.transcriptSummary {
                    Text(model.t(.summary)).font(.system(size: 13, weight: .semibold))
                    Text(summary).font(.system(size: 13)).lineSpacing(5)
                }
                if let text = entry.previewMarkdown, hasText {
                    RichMarkdownArticleView(markdown: text)
                }
            }
            .textSelection(.enabled)
            .frame(maxWidth: reading ? 620 : .infinity, alignment: .leading)
            .padding(reading ? 28 : 13).frame(maxWidth: .infinity)
        }
        .foregroundStyle(palette.textPrimary)
        .overlay(alignment: .topTrailing) {
            HStack(spacing: 6) {
                if hasText {
                    cornerButton(reading ? "arrow.down.right.and.arrow.up.left" : "arrow.up.left.and.arrow.down.right",
                                 reading ? model.tr("收起", "Shrink") : model.tr("读全文", "Read")) { reading.toggle() }
                }
                cornerButton("xmark", model.tr("关闭", "Close")) { model.selectedHistoryID = nil }
                    .keyboardShortcut(.cancelAction)
            }.padding(20)
        }
        .clipShape(RoundedRectangle(cornerRadius: 22, style: .continuous))
        .raised(22)
        .modifier(LocalFileMonitor(target: target, lookup: lookup))
    }

    @ViewBuilder private var actions: some View {
        let file = lookup.file(for: target)
        HStack(spacing: 8) {
            if let file {
                Button(["video", "audio"].contains(entry.mediaType) ? model.tr("播放", "Play") : model.t(.openAction)) {
                    NSWorkspace.shared.open(file)
                }.buttonStyle(PrimaryButtonStyle(height: 34, wide: !reading))
                roundButton("folder", model.t(.revealInFinder)) { NSWorkspace.shared.activateFileViewerSelecting([file]) }
            } else if entry.isInPhotos {
                Button(model.t(.openPhotos), action: openPhotos).buttonStyle(PrimaryButtonStyle(height: 34, wide: !reading))
            } else {
                Button(model.t(.libraryOpenOriginal)) { model.openExternalURL(entry.url) }
                    .buttonStyle(PrimaryButtonStyle(height: 34, wide: !reading))
            }
            Menu {
                if let file { Button(model.t(.quickLook)) { preview = file } }
                Button(model.t(.libraryOpenOriginal)) { model.openExternalURL(entry.url) }
                Button(model.t(.copyLink)) { model.copyToClipboard(entry.url) }
            } label: { roundIcon("ellipsis") }
                .menuStyle(.button).buttonStyle(.plain).menuIndicator(.hidden).fixedSize()
                .accessibilityLabel(model.tr("更多", "More"))
        }
        if file == nil, !entry.isInPhotos, entry.outputPath != nil {
            Text(model.t(.fileUnavailable)).font(.system(size: 12)).foregroundStyle(palette.textSecondary)
        }
    }

    private func roundIcon(_ symbol: String) -> some View {
        Image(systemName: symbol).font(.system(size: 13.5, weight: .medium)).foregroundStyle(palette.textPrimary)
            .frame(width: 34, height: 34).background(palette.elevated, in: Circle()).contentShape(Circle())
    }

    private func roundButton(_ symbol: String, _ label: String, action: @escaping () -> Void) -> some View {
        Button(action: action) { roundIcon(symbol) }.buttonStyle(.plain).help(label).accessibilityLabel(label)
    }

    private func cornerButton(_ symbol: String, _ label: String, action: @escaping () -> Void) -> some View {
        Button(action: action) {
            Image(systemName: symbol).font(.system(size: 10, weight: .bold)).foregroundStyle(.white)
                .frame(width: 24, height: 24).background(.black.opacity(0.45), in: Circle()).contentShape(Circle())
        }.buttonStyle(.plain).help(label).accessibilityLabel(label)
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
