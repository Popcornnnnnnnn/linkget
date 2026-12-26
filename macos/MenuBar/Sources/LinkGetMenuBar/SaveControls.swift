import AppKit
import LinkGetMenuBarCore
import SwiftUI
import UniformTypeIdentifiers

// Controls shared by the menu bar panel and the main window.

/// Header row of a group card. With an action it opens and closes its group.
struct GroupBar<Trailing: View>: View {
    @Environment(\.lgPalette) private var palette
    let symbol: String
    let title: String
    var expanded: Bool?
    var action: (() -> Void)?
    @ViewBuilder let trailing: Trailing

    var body: some View {
        HStack(spacing: 11) {
            HStack(spacing: 11) {
                Image(systemName: symbol).font(.system(size: 15, weight: .medium)).frame(width: 20)
                Text(title).font(.system(size: 14, weight: .medium)).lineLimit(1)
                Spacer(minLength: 8)
            }.allowsHitTesting(false).accessibilityHidden(action != nil)
            trailing.font(.system(size: 13)).foregroundStyle(palette.textSecondary)
            if let expanded {
                Image(systemName: "chevron.right").font(.system(size: 11, weight: .semibold))
                    .rotationEffect(.degrees(expanded ? 90 : 0)).frame(width: 18)
                    .foregroundStyle(palette.textSecondary).allowsHitTesting(false).accessibilityHidden(true)
            }
        }
        .foregroundStyle(palette.textPrimary)
        .padding(.horizontal, 14)
        .frame(height: 42)
        // Behind the content, so a button in `trailing` still gets its own clicks.
        .background {
            if let action {
                Button(action: action) { Color.clear }
                    .rowButton(outset: 0, radius: 14, inset: 4)
                    .accessibilityLabel(title).accessibilityAddTraits(expanded == true ? .isSelected : [])
            }
        }
    }
}

/// "Name … value ⌃⌄". The whole row opens the menu.
struct MenuRow<Options: View>: View {
    @Environment(\.lgPalette) private var palette
    let symbol: String
    let title: String
    let value: String
    /// Shows a green check instead of the value, which VoiceOver still reads.
    var ready = false
    var height: CGFloat = 32
    @ViewBuilder let options: Options

    var body: some View {
        Menu { options } label: {
            HStack(spacing: 11) {
                Image(systemName: symbol).font(.system(size: 13)).symbolRenderingMode(.monochrome).frame(width: 20)
                Text(title).fixedSize()
                Spacer(minLength: 12)
                if ready { ReadyMark() } else {
                    Text(value).foregroundStyle(palette.textSecondary).lineLimit(1).truncationMode(.middle)
                }
                Image(systemName: "chevron.up.chevron.down").font(.system(size: 9, weight: .semibold))
                    .foregroundStyle(palette.textTertiary)
            }
            .font(.system(size: 13)).foregroundStyle(palette.textPrimary)
            .frame(maxWidth: .infinity, minHeight: height).menuArea(outset: 8)
        }
        .menuButton(title, value: value, shape: RoundedRectangle(cornerRadius: 10, style: .continuous), outset: 8)
    }
}

/// Menu items of which one is checked. An inline picker with a hidden label would hide every item.
struct MenuChoices<Value: Hashable>: View {
    @Binding var selection: Value
    let options: [(Value, String)]

    var body: some View {
        ForEach(options, id: \.0) { value, name in
            Toggle(name, isOn: Binding(get: { selection == value }, set: { _ in selection = value }))
        }
    }
}

/// Green check for an account that works.
struct ReadyMark: View {
    @Environment(\.lgPalette) private var palette

    var body: some View {
        Image(systemName: "checkmark.circle.fill").font(.system(size: 13)).foregroundStyle(palette.green).accessibilityHidden(true)
    }
}

/// Quiet capsule next to a row.
struct RowButtonStyle: ButtonStyle {
    func makeBody(configuration: Configuration) -> some View {
        configuration.label.modifier(RowCapsule())
            .feedback(Capsule(), pressed: configuration.isPressed)
            .pressScale(configuration.isPressed)
            .contentShape(Rectangle())
    }
}

/// Looks like a button. In a row that is one button, it names what a click does.
struct RowCapsule: ViewModifier {
    @Environment(\.lgPalette) private var palette
    var minWidth: CGFloat?

    func body(content: Content) -> some View {
        content
            .font(.system(size: 12, weight: .medium)).lineLimit(1).fixedSize()
            .foregroundStyle(palette.textPrimary)
            .padding(.horizontal, 12).frame(minWidth: minWidth, minHeight: 26, maxHeight: 26)
            .background(palette.elevated, in: Capsule())
    }
}

/// The one blue button on screen.
struct PrimaryButtonStyle: ButtonStyle {
    @Environment(\.lgPalette) private var palette
    @Environment(\.isEnabled) private var isEnabled
    var height: CGFloat = 30
    var wide = false

    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .font(.system(size: 13, weight: .semibold)).lineLimit(1)
            .foregroundStyle(isEnabled ? Color.white : palette.textTertiary)
            .padding(.horizontal, 13)
            .frame(maxWidth: wide ? .infinity : nil).frame(height: height)
            .background(isEnabled ? AnyShapeStyle(palette.accent.gradient) : AnyShapeStyle(palette.elevated), in: Capsule())
            .feedback(Capsule(), pressed: configuration.isPressed, onColor: true)
            .pressScale(configuration.isPressed)
            .contentShape(Rectangle())
    }
}

/// Paste a link to save it. In the main window, words search the library.
struct LinkInput: View {
    @Environment(\.lgPalette) private var palette
    @ObservedObject var model: AppModel
    var focused: FocusState<Bool>.Binding
    var inWindow = false
    let submit: () -> Void

    private var placeholder: String {
        if model.telegramMode { return model.t(.tgScanPlaceholder) }
        return inWindow ? model.tr("粘贴链接保存，或输入文字搜索", "Paste a link to save, or type to search")
            : model.tr("粘贴链接，回车即存", "Paste a link, press Return")
    }

    private var symbol: String {
        inWindow && model.isSearching ? "magnifyingglass" : "link"
    }

    private var actionLabel: String {
        if model.isBatch { return model.tr("保存 \(model.batchLinks.count) 个", "Save \(model.batchLinks.count)") }
        switch model.inboxPicker {
        case .pan, .torrent: return model.tr("查看文件", "Show Files")
        case .telegram: return model.t(.tgScanButton)
        case nil: return model.t(.save)
        }
    }

    var body: some View {
        HStack(spacing: 9) {
            if inWindow { sources } else {
                Image(systemName: symbol).font(.system(size: 14, weight: .medium)).foregroundStyle(palette.textSecondary)
            }
            LinearTextField(placeholder: placeholder,
                            text: Binding(get: { model.urlInput }, set: model.enterInboxText),
                            font: .system(size: 14), onSubmit: submit)
                .focused(focused)
                .modifier(ClearOnEscape(model: model, active: inWindow))
            if !model.urlInput.isEmpty || model.telegramMode {
                Button {
                    model.telegramMode = false
                    model.urlInput = ""
                    focused.wrappedValue = true
                } label: { Image(systemName: "xmark.circle.fill").font(.system(size: 13)) }
                    .iconButton().foregroundStyle(palette.textTertiary)
                    .accessibilityLabel(model.t(.clearAction))
            }
            if inWindow && model.isInboxBusy { ProgressView().controlSize(.small) }
            if !inWindow || model.hasLink {
                Button(actionLabel, action: submit)
                    .buttonStyle(PrimaryButtonStyle())
                    .disabled(!model.canStartQuickSave || (inWindow && model.isInboxBusy))
                    .help(model.primarySaveButtonTitle)
            }
        }
        .padding(.leading, 14).padding(.trailing, 6)
        .frame(height: inWindow ? 42 : 44)
        // The icon and the space around the text also start typing.
        .contentShape(Rectangle()).onTapGesture { focused.wrappedValue = true }
        .raised(inWindow ? 21 : 18)
        .overlay {
            if model.isDropTargeted {
                RoundedRectangle(cornerRadius: inWindow ? 21 : 18, style: .continuous).strokeBorder(palette.accentRing, lineWidth: 2)
            }
        }
    }

    private var sources: some View {
        Menu {
            Button(model.t(.scanClipboardQR)) { Task { await model.scanClipboardQR() } }
            Button(model.t(.openTorrent)) {
                let panel = NSOpenPanel()
                panel.allowedContentTypes = [UTType(filenameExtension: "torrent") ?? .data]
                if panel.runModal() == .OK, let file = panel.url { Task { await model.handleDroppedFile(file) } }
            }
            Button(model.t(.scanTelegram)) {
                model.telegramMode = true
                model.urlInput = "saved"
                focused.wrappedValue = true
            }
        } label: {
            Image(systemName: model.isSearching ? "magnifyingglass" : model.hasLink ? "link" : "plus")
                .font(.system(size: 14, weight: .medium)).foregroundStyle(palette.textSecondary)
                .frame(width: 32, height: 32).menuArea()
        }
        .fixedSize().menuButton(model.t(.addSource), outset: 7).help(model.t(.addSource))
    }
}

/// Esc empties the input first, then closes the details. The panel keeps Esc for closing itself.
private struct ClearOnEscape: ViewModifier {
    @ObservedObject var model: AppModel
    let active: Bool

    func body(content: Content) -> some View {
        if active {
            content.onExitCommand {
                if !model.urlInput.isEmpty || model.telegramMode {
                    model.telegramMode = false
                    model.urlInput = ""
                } else {
                    model.selectedHistoryID = nil
                }
            }
        } else { content }
    }
}

/// The links that one click saves together.
struct BatchLinks: View {
    @Environment(\.lgPalette) private var palette
    @ObservedObject var model: AppModel
    var limit = 4

    var body: some View {
        let links = model.batchLinks
        let later = model.pickerLinks.count
        VStack(alignment: .leading, spacing: 7) {
            Text(model.tr("\(links.count) 个链接", "\(links.count) links")).font(.system(size: 13, weight: .semibold))
                .foregroundStyle(palette.textPrimary)
            ForEach(links.prefix(limit), id: \.url) { link in
                HStack(spacing: 9) {
                    Image(systemName: link.symbolName).font(.system(size: 12)).foregroundStyle(palette.textSecondary).frame(width: 18)
                    Text(link.localizedSiteName(lang: model.lang)).fixedSize()
                    Text(LinkDetector.compactDisplayToken(for: link.url)).foregroundStyle(palette.textSecondary)
                        .lineLimit(1).truncationMode(.middle)
                }.font(.system(size: 12.5)).foregroundStyle(palette.textPrimary)
            }
            if links.count > limit {
                Text(model.tr("还有 \(links.count - limit) 个", "\(links.count - limit) more"))
                    .font(.system(size: 12)).foregroundStyle(palette.textSecondary).padding(.leading, 27)
            }
            if later > 0 {
                Text(model.tr("另外 \(later) 个链接要先选文件，会留在输入框里", later == 1 ? "1 other link stays in the input, so you can choose its files" : "\(later) other links stay in the input, so you can choose their files"))
                    .font(.system(size: 12)).foregroundStyle(palette.textSecondary).fixedSize(horizontal: false, vertical: true)
            }
        }.frame(maxWidth: .infinity, alignment: .leading)
    }
}

/// Where and how to save. The same rows appear in the panel and the window.
struct SaveOptionRows: View {
    @ObservedObject var model: AppModel
    var showsRange = false
    @State private var rangePicker: InboxInspectorTab?

    private var summary: InspectSummary? { model.visiblePreview }

    var body: some View {
        VStack(spacing: 0) {
            MenuRow(symbol: "square.and.arrow.down", title: model.t(.saveTo), value: destinationName) {
                DestinationOptions(model: model)
            }
            if model.inspectorTab != .collection || !showsRange {
                MenuRow(symbol: "sparkles.tv", title: model.t(.pictureQuality), value: qualityName) { qualityOptions }
            }
            if showsRange, let summary, !summary.galleryItems.isEmpty || !(summary.collection?.episodes.isEmpty ?? true) {
                MenuRow(symbol: "rectangle.stack", title: model.t(.range), value: rangeName(summary)) { rangeOptions(summary) }
                    .popover(item: $rangePicker) { RangePicker(model: model, tab: $0, summary: summary) }
            }
            if showsRange {
                MenuRow(symbol: "slider.horizontal.3", title: model.tr("保存什么", "What to Save"), value: contentName) {
                    ContentOptions(model: model)
                }
            }
        }
    }

    private var destinationName: String {
        if model.options.savesToPhotos { return model.t(.destPhotos) }
        let name = (model.options.folderPath as NSString).lastPathComponent
        return name.isEmpty ? model.tr("下载文件夹", "Downloads") : name
    }

    private var qualityName: String {
        summary?.formats.first { $0.id == model.selectedFormatID }.map(formatName)
            ?? L10n.qualityLabel(model.options.quality, lang: model.lang)
    }

    private func formatName(_ format: FormatEntry) -> String {
        var parts = [format.label]
        if let hdr = format.hdrTag, !hdr.isEmpty, !format.label.contains(hdr), !format.label.contains(" DV") { parts.append(hdr) }
        if let bytes = format.filesizeBytes, format.label.range(of: #"[0-9] (?:[KMGT]?B)$"#, options: .regularExpression) == nil {
            parts.append(ByteFormatting.formatBytes(bytes))
        }
        return parts.joined(separator: " · ")
    }

    @ViewBuilder private var qualityOptions: some View {
        if let formats = summary?.formats, !formats.isEmpty {
            ForEach(formats) { item in
                Toggle(formatName(item), isOn: Binding(get: { model.selectedFormatID == item.id },
                                                       set: { _ in model.selectedFormatID = item.id }))
            }
            Divider()
        }
        QualityOptions(model: model)
    }

    private var contentName: String {
        var parts = [L10n.modeLabel(model.options.mode, lang: model.lang)]
        if model.options.saveCover { parts.append(model.tr("封面", "Cover")) }
        if model.options.saveSubs { parts.append(model.tr("字幕", "Subtitles")) }
        if model.options.danmaku { parts.append(model.tr("弹幕", "Danmaku")) }
        if model.options.gif { parts.append("GIF") }
        return parts.joined(separator: " · ")
    }

    private func rangeName(_ summary: InspectSummary) -> String {
        switch model.inspectorTab {
        case .gallery: return model.tr("已选 \(model.selectedGalleryIndices.count) 张", "\(model.selectedGalleryIndices.count) selected")
        case .collection: return model.tr("已选 \(model.effectiveSelectedEpisodeIndices.count) 集", "\(model.effectiveSelectedEpisodeIndices.count) selected")
        case .formats:
            guard let collection = summary.collection else { return model.t(.allItems) }
            let count = collection.episodes.count
            return model.t(.thisEpisode) + (count > 1 ? model.tr(" · 共 \(count) 集", " of \(count)") : "")
        }
    }

    @ViewBuilder private func rangeOptions(_ summary: InspectSummary) -> some View {
        if !summary.isCollectionHint || !summary.formats.isEmpty {
            Button(model.t(summary.collection == nil ? .allItems : .thisEpisode)) { model.inspectorTab = .formats }
        }
        if !summary.galleryItems.isEmpty {
            Button(model.t(.chooseImages) + "…") { model.inspectorTab = .gallery; rangePicker = .gallery }
        }
        if !(summary.collection?.episodes.isEmpty ?? true) {
            Button(model.t(.chooseEpisodes) + "…") { model.inspectorTab = .collection; rangePicker = .collection }
        }
    }
}

struct DestinationOptions: View {
    @ObservedObject var model: AppModel

    var body: some View {
        let folder = (model.options.folderPath as NSString).lastPathComponent
        Toggle(model.t(.destPhotos), isOn: Binding(get: { model.options.destination == .photos },
                                                   set: { _ in model.setDestination(.photos) }))
        Toggle(folder.isEmpty ? model.tr("下载文件夹", "Downloads") : folder,
               isOn: Binding(get: { model.options.destination == .folder }, set: { _ in model.setDestination(.folder) }))
        Divider()
        Button(model.t(.chooseDestination)) { if model.chooseDestinationFolder() { model.setDestination(.folder) } }
    }
}

struct QualityOptions: View {
    @ObservedObject var model: AppModel

    var body: some View {
        ForEach(VideoQuality.allCases) { quality in
            Toggle(L10n.qualityLabel(quality, lang: model.lang),
                   isOn: Binding(get: { model.options.quality == quality && model.selectedFormatID.isEmpty },
                                 set: { _ in model.setQuality(quality) }))
        }
    }
}

/// What to keep besides the video itself.
struct ContentOptions: View {
    @ObservedObject var model: AppModel

    var body: some View {
        Picker(model.t(.mediaType), selection: $model.options.mode) {
            ForEach(QuickSaveMode.allCases) { Text(L10n.modeLabel($0, lang: model.lang)).tag($0) }
        }.pickerStyle(.inline)
        Divider()
        Toggle(model.tr("同时保存封面", "Also Save Cover"), isOn: $model.options.saveCover)
        Toggle(model.tr("同时保存字幕", "Also Save Subtitles"), isOn: $model.options.saveSubs)
        Toggle(model.tr("同时保存弹幕", "Also Save Danmaku"), isOn: $model.options.danmaku)
        Toggle(model.tr("转成 GIF", "Convert to GIF"), isOn: $model.options.gif)
        Picker(model.tr("编码", "Codec"), selection: $model.options.codec) {
            ForEach([VideoCodec.compat, .size, .quality]) { Text(L10n.codecLabel($0, lang: model.lang)).tag($0) }
        }
    }
}

/// Current and unfinished saves. Finished ones move to the library.
struct JobList: View {
    @Environment(\.lgPalette) private var palette
    @ObservedObject var model: AppModel
    var inWindow = false
    var limit = Int.max

    private var jobs: [DownloadTaskItem] {
        model.state.orderedTasks.filter { task in
            switch task.status {
            case .queued, .running, .failed: return true
            case .completed: return !inWindow || model.state.historyEntry(for: task) == nil
            case .cancelled: return false
            }
        }
    }

    var body: some View {
        let jobs = jobs
        let active = model.state.activeTaskCount
        let queued = model.state.queuedTaskCount
        let failed = jobs.filter { $0.status == .failed }.count
        if !jobs.isEmpty {
            VStack(spacing: 0) {
                GroupBar(symbol: active > 0 ? "arrow.down.circle" : failed > 0 ? "exclamationmark.circle" : "checkmark.circle",
                         title: active > 0 ? model.tr("正在保存", "Saving")
                             : failed > 0 ? model.tr("没有保存成功", "Not Saved") : model.tr("已保存", "Saved")) {
                    if active > 0 {
                        Text(active == jobs.count && queued == 0 ? model.tr("\(active) 个", "\(active)") : [
                            model.tr("\(active - queued) 个进行中", "\(active - queued) in progress"),
                            queued > 0 ? model.tr("\(queued) 个排队", "\(queued) waiting") : "",
                            failed > 0 ? model.tr("\(failed) 个没成功", "\(failed) failed") : "",
                        ].filter { !$0.isEmpty }.joined(separator: " · ")).monospacedDigit().lineLimit(1)
                    } else {
                        Button(model.tr("清除", "Clear")) { model.dismissTasks() }.quietButton()
                    }
                }
                VStack(spacing: 0) {
                    ForEach(jobs.prefix(limit)) { JobRow(model: model, task: $0, large: inWindow) }
                    if jobs.count > limit {
                        Button(model.tr("还有 \(jobs.count - limit) 个", "\(jobs.count - limit) more")) { model.openWorkspace(section: .inbox) }
                            .quietButton().font(.system(size: 12)).foregroundStyle(palette.textSecondary).padding(.vertical, 3)
                    }
                }.padding(.horizontal, 14).padding(.bottom, 6)
            }
            .raised(18)
        }
    }
}

struct JobRow: View {
    @Environment(\.lgPalette) private var palette
    @ObservedObject var model: AppModel
    let task: DownloadTaskItem
    let large: Bool
    @State private var preview: URL?

    private var record: HistoryEntry? { task.status == .completed ? model.state.historyEntry(for: task) : nil }

    private var card: DiagnosisCard {
        task.diagnosisCode.map { ErrorDiagnoser.card(for: $0, lang: model.lang) }
            ?? ErrorDiagnoser.diagnose(rawError: task.errorMessage ?? "", url: task.url, lang: model.lang)
    }

    private var title: String {
        task.title == task.url ? LinkDetector.compactDisplayToken(for: task.url) : task.title
    }

    private var detail: String {
        switch task.status {
        case .failed: return ErrorDiagnoser.shortFailureReason(for: task.diagnosisCode, lang: model.lang) ?? card.title
        case .completed: return task.destinationLabel.isEmpty ? model.tr("已保存", "Saved")
            : model.tr("已存到\(task.destinationLabel)", "Saved to \(task.destinationLabel)")
        case .queued: return L10n.taskStatusLabel(.queued, lang: model.lang)
        default:
            let eta = ByteFormatting.remaining(task.etaText, lang: model.lang)
            let parts = (large ? [task.sizeText, task.speedText, eta] : [task.speedText, eta]).filter { !$0.isEmpty }
            return parts.isEmpty ? model.tr("正在读取…", "Reading…") : parts.joined(separator: " · ")
        }
    }

    var body: some View {
        let failed = task.status == .failed
        let path = failed ? nil : task.outputPath ?? record?.outputPath
        let row = HStack(spacing: large ? 13 : 11) {
            MediaCover(title: title, kind: task.mode.rawValue, entry: record, file: path, thumbnail: task.thumbnailURL,
                       proxy: model.state.settings.proxyOverride,
                       demo: model.isHeadlessCapture ? (failed ? 2 : 1) : nil, radius: 7)
                .frame(width: large ? 70 : 56, height: large ? 44 : 36)
            VStack(alignment: .leading, spacing: 3) {
                Text(title).font(.system(size: large ? 13.5 : 13, weight: .medium)).lineLimit(1)
                Text(detail).font(.system(size: large ? 12 : 11.5)).monospacedDigit().lineLimit(1)
                    .foregroundStyle(failed ? palette.amberText : palette.textSecondary)
                    .help(failed ? card.plainReason : "")
                if task.status == .running { LinearProgressBar(progress: task.progress).padding(.top, 1) }
            }.frame(maxWidth: .infinity, alignment: .leading)
            trailing(path)
        }
        .foregroundStyle(palette.textPrimary)
        .frame(height: large ? 58 : 50)

        if task.status.isTerminal {
            let open: (() -> Void)? = failed ? { model.explainFailure(of: task, card: card) }
                : record.map { record in { model.showInLibrary(record) } } ?? path.map { path in { model.revealInFinder(path: path) } }
            Group { if let open { row.rowTap(perform: open) } else { row } }.modifier(FileActions(model: model, path: path, original: task.url, preview: $preview, inPhotos: record?.isInPhotos ?? false,
                                     retry: failed ? { model.retryTask(task) } : nil,
                                     diagnosis: failed ? { model.explainFailure(of: task, card: card) } : nil))
                .quickLookPreview($preview)
        } else { row }
    }

    @ViewBuilder private func trailing(_ path: String?) -> some View {
        switch task.status {
        case .queued:
            closeButton(model.tr("不下载了", "Remove from Queue")) { model.cancelTask(task) }
        case .running:
            if task.progress > 0 {
                Text("\(Int(task.progress * 100))%").font(.system(size: 12.5, weight: .medium)).monospacedDigit()
                    .foregroundStyle(palette.textSecondary)
            }
            closeButton(model.tr("停止下载", "Stop Download"), symbol: "stop.fill") { model.cancelTask(task) }
        case .failed:
            // Without a real fix, the button explains what happened.
            Button(card.fixAction == .copySuggestedCommand ? model.tr("查看原因", "Why") : card.shortActionLabel(lang: model.lang)) {
                if card.fixAction == .copySuggestedCommand { model.explainFailure(of: task, card: card) } else { model.executeDiagnosisFix(card, forTaskID: task.id) }
            }
            .buttonStyle(RowButtonStyle())
            closeButton(model.tr("移除这条记录", "Remove from List")) { model.dismissTasks(task) }
        case .completed:
            if let record {
                Button(model.tr("查看", "View")) { model.showInLibrary(record) }.buttonStyle(RowButtonStyle())
            } else if path != nil {
                Button(model.tr("显示", "Show")) { model.revealInFinder(path: path) }.buttonStyle(RowButtonStyle())
            } else {
                Image(systemName: "checkmark").font(.system(size: 12, weight: .semibold)).foregroundStyle(palette.textSecondary)
            }
        case .cancelled: EmptyView()
        }
    }

    private func closeButton(_ label: String, symbol: String = "xmark", action: @escaping () -> Void) -> some View {
        Button(action: action) {
            Image(systemName: symbol).font(.system(size: 10.5, weight: .semibold))
        }
        .iconButton().foregroundStyle(palette.textSecondary).accessibilityLabel(label).help(label)
    }
}

/// One line for a problem that stops every save, or a link waiting on the clipboard.
struct NoticeRow: View {
    @Environment(\.lgPalette) private var palette
    let symbol: String
    let text: String
    let button: String
    var warning = false
    let action: () -> Void

    var body: some View {
        Button(action: action) {
            HStack(spacing: 11) {
                Image(systemName: symbol).font(.system(size: 13)).frame(width: 20)
                Text(text).font(.system(size: 13)).lineLimit(1)
                Spacer(minLength: 8)
                Text(button).modifier(RowCapsule())
            }
            .foregroundStyle(warning ? palette.amberText : palette.textPrimary)
            .frame(minHeight: 34)
        }.rowButton()
    }
}

/// What a running sign-in is waiting for.
struct SignInActivity: View {
    @ObservedObject var model: AppModel

    var body: some View {
        if let banner = model.authActivityBanner {
            HStack(spacing: 11) {
                ProgressView().controlSize(.small).frame(width: 20)
                Text(banner).font(.system(size: 12.5)).fixedSize(horizontal: false, vertical: true)
                Spacer(minLength: 0)
                if model.browserSignInTask != nil {
                    Button { model.cancelBrowserSignIn() } label: { Text(model.t(.cancelAction)).modifier(RowCapsule()) }
                        .shapedButton(Capsule())
                }
            }.frame(minHeight: 34)
        }
    }
}

struct Notices: View {
    @ObservedObject var model: AppModel
    var inWindow = false

    var body: some View {
        if model.cliLoadState == .failed || (model.cliLoadState == .ready && model.resolvedCLIPath == nil) {
            NoticeRow(symbol: "exclamationmark.triangle", text: model.t(.engineMissing), button: model.tr("去修复", "Fix"), warning: true) {
                model.openSettings(.doctor)
            }
        }
        let pending = model.state.pendingClipboardLinks
        if let first = pending.first, pending.map(\.url) != model.inputLinks.map(\.url) {
            let site = first.localizedSiteName(lang: model.lang)
            NoticeRow(symbol: "doc.on.clipboard",
                      text: pending.count > 1 ? model.tr("剪贴板里有 \(pending.count) 个链接", "\(pending.count) links on the clipboard")
                          : model.tr("剪贴板里有\(site)链接", "\(site) link on the clipboard"),
                      button: model.tr("填入", "Paste")) { model.applyPendingClipboardLink() }
        }
        SignInActivity(model: model)
    }
}

struct DiagnosisSlot: View {
    @ObservedObject var model: AppModel

    var body: some View {
        if let card = model.activeDiagnosis, model.cloudDiagnosis == nil {
            ErrorDiagnosisCardView(card: card, lang: model.lang, linkedTaskTitle: model.activeDiagnosisTaskTitle,
                                   onFix: { model.executeDiagnosisFix(card, forTaskID: model.activeDiagnosisTaskID) },
                                   onCopyCommand: { model.copyToClipboard(card.suggestedCommand) },
                                   onDismiss: { model.activeDiagnosis = nil })
        }
    }
}

/// Short confirmation or error at the bottom edge.
struct Toast: View {
    @Environment(\.lgPalette) private var palette
    @ObservedObject var model: AppModel

    var body: some View {
        if let text = model.statusBanner, !text.isEmpty {
            Text(text).font(.system(size: 12.5, weight: .medium)).lineLimit(2).foregroundStyle(palette.textPrimary)
                .padding(.horizontal, 16).padding(.vertical, 9).raised(18).padding(14)
                .transition(.opacity)
                .onTapGesture { model.statusBanner = nil }
        }
    }
}
