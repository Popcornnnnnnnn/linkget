import AppKit
import Foundation
import LinkGetMenuBarCore
import SwiftUI
import UniformTypeIdentifiers

enum ActiveModalSheet: Identifiable, Equatable {
    case qrLogin(platformKey: String)
    case telegramWizard
    case gdriveWizard

    var id: String {
        switch self {
        case .qrLogin(let key): return "qr-\(key)"
        case .telegramWizard: return "tg-wizard"
        case .gdriveWizard: return "gdrive-wizard"
        }
    }
}

struct PaletteItem: Identifiable {
    let id: String
    let group: L10nKey
    let title: String
    let subtitle: String
    let symbol: String
    let shortcut: String?
    let action: @MainActor () -> Void
}

@MainActor
final class AppModel: ObservableObject {
    // Navigation & dual-form coordination
    @Published var workspaceSection: WorkspaceSection = .inbox
    @Published var isCommandPaletteOpen: Bool = false
    @Published var commandPaletteQuery: String = ""
    @Published var isOnboardingVisible: Bool = false
    @Published var onboardingStep: Int = 0
    @Published var activeSheet: ActiveModalSheet?

    // Core state & quick save
    @Published var state: MenuBarState
    @Published var urlInput: String = "" {
        didSet {
            handleURLInputDidChange()
        }
    }
    @Published var options: QuickSaveOptions = QuickSaveOptions()
    @Published var showAdvancedOptions: Bool = false
    @Published var isDropTargeted: Bool = false
    @Published var inspectedURL: String? = nil
    @Published var inspectSummary: InspectSummary?
    @Published var inspectorTab: InboxInspectorTab = .formats
    @Published var activeDiagnosis: DiagnosisCard?
    @Published var statusBanner: String?
    @Published var isBusy: Bool = false

    // U11–U13 Interactive selectors
    @Published var selectedFormatID: String = ""
    @Published var selectedGalleryIndices: Set<Int> = []
    @Published var collectionFilter: String = ""
    @Published var collectionAfterCurrent: Bool = false
    @Published var selectedEpisodeIndices: Set<Int> = []

    // U15 Library & Reader
    @Published var libraryQuery: String = ""
    @Published var librarySiteFilter: String = ""
    @Published var libraryFolderFilter: String = ""
    @Published var librarySortOrder: LibrarySortOrder = .newest
    @Published var libraryGridMode: Bool = false
    @Published var selectedHistoryID: String?

    // U14 Cloud / BT / TG
    @Published var cloudSubTab: CloudSubTab = .pan
    @Published var cloudInputURL: String = ""
    @Published var cloudPasscode: String = ""
    @Published var cloudFileSearch: String = ""
    @Published var cloudTree: CloudTreeResult?
    @Published var selectedCloudFileIndices: Set<Int> = []
    @Published var torrentResult: TorrentInspectResult?
    @Published var selectedTorrentIndices: Set<Int> = []
    @Published var tgTargetInput: String = ""
    @Published var tgMediaFilter: TelegramMediaFilter = .all
    @Published var tgKeywordFilter: String = ""
    @Published var tgScanResult: TelegramScanResult?
    @Published var selectedTgIndices: Set<Int> = []

    // U07 Accounts, QR & Wizards
    @Published var accounts: [PlatformAccountStatus] = PlatformAccountStatus.defaultCatalog()
    @Published var qrSession: QRLoginSessionState?
    @Published var tgApiIDInput: String = ""
    @Published var tgApiHashInput: String = ""
    @Published var tgWizardError: String?
    @Published var gdriveClientPath: String = ""
    @Published var gdriveJSONValid: Bool? = nil

    // U19 MCP
    @Published var selectedMCPClient: MCPClientTarget = .claudeDesktop
    @Published var mcpCopiedFlash: Bool = false

    // U09, U10, U17 Settings, Doctor, Help
    @Published var doctorStatus: DoctorStatus?
    @Published var doctorLoadState: DoctorLoadState = .unknown
    @Published var resolvedCLIPath: String?
    @Published var cliLoadState: DoctorLoadState = .unknown
    @Published var helpSearchQuery: String = ""

    var onOpenWorkspaceWindow: (() -> Void)?

    private let runner = CLIRunner()
    private let hotkeyManager = GlobalHotkeyManager()
    private var clipboardTracker = ClipboardTracker(initialChangeCount: NSPasteboard.general.changeCount)
    private var clipboardTimer: Timer?
    private var qrCountdownTimer: Timer?
    private var qrTask: Task<Void, Never>?
    private var qrRequestID: UInt64 = 0
    private var inspectRequestID: UInt64 = 0
    private let isHeadlessCapture: Bool

    init(isHeadlessCapture: Bool = false) {
        self.isHeadlessCapture = isHeadlessCapture
        let loadedSettings = isHeadlessCapture ? MenuBarSettings() : SettingsStorage.load()
        self.state = MenuBarState(settings: loadedSettings)
        self.options.destination = loadedSettings.defaultDestination
        self.options.folderPath = loadedSettings.defaultFolderPath
        self.options.subfolder = loadedSettings.defaultSubfolder
        self.options.proxy = loadedSettings.proxyOverride
        let detectedPath = isHeadlessCapture ? nil : CLIRunner.resolveBinary(overridePath: loadedSettings.cliPathOverride)?.path
        self.resolvedCLIPath = detectedPath
        self.cliLoadState = isHeadlessCapture ? .unknown : (detectedPath != nil ? .ready : .failed)

        if !isHeadlessCapture {
            self.isOnboardingVisible = !loadedSettings.hasCompletedOnboarding
            Notifier.requestPermissionIfBundled()
            configureClipboardWatcher()
            configureGlobalHotkey()
        }
    }

    var lang: ResolvedLanguage {
        state.settings.language.resolved()
    }

    func t(_ key: L10nKey) -> String {
        L10n.text(key, lang: lang)
    }

    var detectedInputLink: DetectedLink? {
        LinkDetector.detect(in: urlInput)
    }

    var currentNormalizedURL: String {
        detectedInputLink?.url ?? urlInput.trimmingCharacters(in: .whitespacesAndNewlines)
    }

    var isInspectBoundToCurrentURL: Bool {
        guard let summary = inspectSummary, let bound = inspectedURL, !bound.isEmpty else {
            return false
        }
        return currentNormalizedURL == bound && (
            !summary.formats.isEmpty
            || !summary.galleryItems.isEmpty
            || !(summary.collection?.episodes.isEmpty ?? true)
        )
    }

    var availableInspectorTabs: [InboxInspectorTab] {
        guard isInspectBoundToCurrentURL, let summary = inspectSummary else { return [] }
        var tabs: [InboxInspectorTab] = []
        if !summary.formats.isEmpty { tabs.append(.formats) }
        if !summary.galleryItems.isEmpty { tabs.append(.gallery) }
        if let col = summary.collection, !col.episodes.isEmpty { tabs.append(.collection) }
        return tabs
    }

    var filteredCollectionEpisodes: [CollectionEpisode] {
        guard let collection = inspectSummary?.collection else { return [] }
        let q = collectionFilter.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        return collection.episodes.filter { ep in
            if collectionAfterCurrent, let cur = collection.currentIndex, ep.index < cur {
                return false
            }
            if !q.isEmpty && !ep.title.lowercased().contains(q) {
                return false
            }
            return true
        }
    }

    var effectiveSelectedEpisodeIndices: Set<Int> {
        let visible = Set(filteredCollectionEpisodes.map(\.index))
        return selectedEpisodeIndices.intersection(visible)
    }

    var canStartQuickSave: Bool {
        guard !currentNormalizedURL.isEmpty else { return false }
        guard isInspectBoundToCurrentURL, let summary = inspectSummary else { return true }
        switch inspectorTab {
        case .gallery where !summary.galleryItems.isEmpty:
            return !selectedGalleryIndices.isEmpty
        case .collection where !(summary.collection?.episodes.isEmpty ?? true):
            return !effectiveSelectedEpisodeIndices.isEmpty
        default:
            return true
        }
    }

    var primarySaveButtonTitle: String {
        guard isInspectBoundToCurrentURL, let summary = inspectSummary else {
            return t(.startSave)
        }
        switch inspectorTab {
        case .collection where !(summary.collection?.episodes.isEmpty ?? true):
            let count = effectiveSelectedEpisodeIndices.count
            if count == 0 {
                return lang.isChinese ? "请选择分集" : "Select Episodes"
            }
            return lang.isChinese ? "保存所选 \(count) 集" : "Save \(count) Episodes"
        case .gallery where !summary.galleryItems.isEmpty:
            let count = selectedGalleryIndices.count
            if count == 0 {
                return lang.isChinese ? "请选择图片" : "Select Items"
            }
            return lang.isChinese ? "保存所选 \(count) 张" : "Save \(count) Items"
        default:
            return t(.startSave)
        }
    }

    private func handleURLInputDidChange() {
        let current = currentNormalizedURL
        if let bound = inspectedURL, bound != current {
            clearBoundInspection()
        }
    }

    func clearBoundInspection() {
        inspectRequestID &+= 1
        inspectedURL = nil
        inspectSummary = nil
        inspectorTab = .formats
        selectedFormatID = ""
        selectedGalleryIndices = []
        selectedEpisodeIndices = []
        collectionFilter = ""
        collectionAfterCurrent = false
    }

    var badgeCount: Int {
        state.menuBarBadgeCount
    }

    var menuBarSymbolName: String {
        if state.activeTaskCount > 0 {
            return "arrow.down.circle.fill"
        }
        if state.unreadDetectionCount > 0 {
            return "link.badge.plus"
        }
        return "arrow.down.circle"
    }

    var selectedHistoryEntry: HistoryEntry? {
        let filtered = filteredLibraryEntries
        if let id = selectedHistoryID, let found = filtered.first(where: { $0.id == id }) {
            return found
        }
        return filtered.first
    }

    var filteredLibraryEntries: [HistoryEntry] {
        let base = state.filteredHistory(query: libraryQuery, site: librarySiteFilter, folder: libraryFolderFilter)
        switch librarySortOrder {
        case .newest:
            return base
        case .largest:
            return base.sorted { ($0.filesizeBytes ?? 0) > ($1.filesizeBytes ?? 0) }
        case .title:
            return base.sorted { $0.title.localizedCaseInsensitiveCompare($1.title) == .orderedAscending }
        }
    }

    var availableLibrarySites: [String] {
        Array(Set(state.history.map(\.site).filter { !$0.isEmpty })).sorted()
    }

    var availableLibraryFolders: [String] {
        Array(Set(state.history.map(\.folder).filter { !$0.isEmpty })).sorted()
    }

    // MARK: - Lifecycle & Settings

    func onPopoverAppear() {
        state.markClipboardSeen()
        refreshCLIResolution()
    }

    func openWorkspace(section: WorkspaceSection? = nil) {
        if let section {
            workspaceSection = section
        }
        onOpenWorkspaceWindow?()
    }

    func refreshCLIResolution() {
        guard !isHeadlessCapture else { return }
        let path = CLIRunner.resolveBinary(overridePath: state.settings.cliPathOverride)?.path
        resolvedCLIPath = path
        cliLoadState = path != nil ? .ready : .failed
    }

    func saveSettings() {
        guard !isHeadlessCapture else { return }
        try? SettingsStorage.save(state.settings)
        options.proxy = state.settings.proxyOverride
        options.destination = state.settings.defaultDestination
        options.folderPath = state.settings.defaultFolderPath
        options.subfolder = state.settings.defaultSubfolder
        refreshCLIResolution()
        configureClipboardWatcher()
        configureGlobalHotkey()
    }

    func setLaunchAtLogin(_ enabled: Bool) {
        state.settings.launchAtLogin = enabled
        _ = LaunchAtLoginService.setEnabled(enabled)
        saveSettings()
    }

    func completeOnboarding() {
        state.settings.hasCompletedOnboarding = true
        isOnboardingVisible = false
        saveSettings()
    }

    func reopenOnboarding() {
        onboardingStep = 0
        isOnboardingVisible = true
        openWorkspace()
    }

    // MARK: - Clipboard & Hotkey

    func configureClipboardWatcher() {
        clipboardTimer?.invalidate()
        clipboardTimer = nil
        guard !isHeadlessCapture, state.settings.clipboardWatchEnabled else { return }

        clipboardTimer = Timer.scheduledTimer(withTimeInterval: 1.0, repeats: true) { [weak self] _ in
            Task { @MainActor [weak self] in
                self?.pollClipboardOnce()
            }
        }
    }

    func pollClipboardOnce() {
        let pasteboard = NSPasteboard.general
        let text = pasteboard.string(forType: .string)
        if let detected = clipboardTracker.poll(changeCount: pasteboard.changeCount, contents: text) {
            state.recordClipboardDetection(detected)
        }
    }

    func applyPendingClipboardLink() {
        guard let pending = state.pendingClipboardLink else { return }
        urlInput = pending.url
        if let code = pending.passcode {
            cloudPasscode = code
        }
        state.clearPendingClipboard()
    }

    func pasteFromClipboard() {
        let text = NSPasteboard.general.string(forType: .string) ?? ""
        if let detected = LinkDetector.detect(in: text) {
            urlInput = detected.url
            if let code = detected.passcode {
                cloudPasscode = code
            }
            statusBanner = "\(detected.site)"
        } else if !text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
            urlInput = text.trimmingCharacters(in: .whitespacesAndNewlines)
        }
    }

    func configureGlobalHotkey() {
        guard !isHeadlessCapture else { return }
        if state.settings.hotkeyEnabled {
            hotkeyManager.register(config: state.settings.hotkey) { [weak self] in
                Task { @MainActor [weak self] in
                    self?.handleGlobalHotkey()
                }
            }
        } else {
            hotkeyManager.unregister()
        }
    }

    private func handleGlobalHotkey() {
        NSApp.activate(ignoringOtherApps: true)
        pasteFromClipboard()
        openWorkspace(section: .inbox)
    }

    // MARK: - Drag & Drop (.torrent, QR PNG/JPG, URLs)

    func handleDrop(providers: [NSItemProvider]) -> Bool {
        var accepted = false
        for provider in providers {
            if provider.hasItemConformingToTypeIdentifier(UTType.fileURL.identifier) {
                accepted = true
                provider.loadItem(forTypeIdentifier: UTType.fileURL.identifier, options: nil) { [weak self] item, _ in
                    let resolvedURL: URL?
                    if let data = item as? Data {
                        resolvedURL = URL(dataRepresentation: data, relativeTo: nil)
                    } else if let url = item as? URL {
                        resolvedURL = url
                    } else {
                        resolvedURL = nil
                    }
                    guard let fileURL = resolvedURL else { return }
                    Task { @MainActor [weak self] in
                        await self?.handleDroppedFile(fileURL)
                    }
                }
            } else if provider.hasItemConformingToTypeIdentifier(UTType.url.identifier) {
                accepted = true
                provider.loadItem(forTypeIdentifier: UTType.url.identifier, options: nil) { [weak self] item, _ in
                    let resolvedURL: URL?
                    if let data = item as? Data {
                        resolvedURL = URL(dataRepresentation: data, relativeTo: nil)
                    } else if let url = item as? URL {
                        resolvedURL = url
                    } else {
                        resolvedURL = nil
                    }
                    guard let url = resolvedURL else { return }
                    Task { @MainActor [weak self] in
                        self?.urlInput = url.absoluteString
                    }
                }
            } else if provider.hasItemConformingToTypeIdentifier(UTType.plainText.identifier) {
                accepted = true
                provider.loadItem(forTypeIdentifier: UTType.plainText.identifier, options: nil) { [weak self] item, _ in
                    let text: String?
                    if let data = item as? Data {
                        text = String(data: data, encoding: .utf8)
                    } else if let str = item as? String {
                        text = str
                    } else {
                        text = nil
                    }
                    guard let text else { return }
                    Task { @MainActor [weak self] in
                        if let detected = LinkDetector.detect(in: text) {
                            self?.urlInput = detected.url
                        } else {
                            self?.urlInput = text.trimmingCharacters(in: .whitespacesAndNewlines)
                        }
                    }
                }
            }
        }
        return accepted
    }

    func handleDroppedFile(_ fileURL: URL) async {
        let ext = fileURL.pathExtension.lowercased()
        if ext == "torrent" {
            urlInput = fileURL.path
            cloudInputURL = fileURL.path
            cloudSubTab = .torrent
            await inspectTorrent(target: fileURL.path)
            return
        }
        if ["png", "jpg", "jpeg", "webp", "heic"].contains(ext) {
            await scanQRImage(path: fileURL.path)
            return
        }
        if ext == "json" {
            validateAndLoadGDriveJSON(url: fileURL)
        }
    }

    // MARK: - Quick Save, Inspect, QR, Diagnosis

    func startQuickSave(overrideMode: QuickSaveMode? = nil) {
        let targetRaw = currentNormalizedURL
        guard !targetRaw.isEmpty, canStartQuickSave else { return }

        if let detected = detectedInputLink {
            if detected.kind == .torrentFile {
                cloudInputURL = detected.url
                cloudSubTab = .torrent
                openWorkspace(section: .cloud)
                Task { await inspectTorrent(target: detected.url) }
                return
            }
        }

        var effectiveOptions = options
        if let overrideMode {
            effectiveOptions.mode = overrideMode
        }
        if effectiveOptions.proxy.isEmpty {
            effectiveOptions.proxy = state.settings.proxyOverride
        }

        let bound = isInspectBoundToCurrentURL
        if bound,
           inspectorTab == .collection,
           let collection = inspectSummary?.collection,
           !collection.episodes.isEmpty {
            let selected = effectiveSelectedEpisodeIndices
            guard !selected.isEmpty else { return }
            let selectSpec = ByteFormatting.compactIndexRange(selected)
            let effectiveFolder = effectiveOptions.destination == .folder
                ? (effectiveOptions.folderPath.isEmpty ? state.settings.defaultFolderPath : effectiveOptions.folderPath)
                : ""
            do {
                let args = try CommandBuilder.buildCollectionDownloadArguments(
                    url: targetRaw,
                    filter: collectionFilter,
                    afterCurrent: collectionAfterCurrent,
                    select: selectSpec,
                    folderPath: effectiveFolder
                )
                runDedicatedTransfer(
                    url: targetRaw,
                    title: "\(collection.title) (\(selected.count))",
                    site: detectedInputLink?.site ?? collection.site,
                    arguments: args
                )
            } catch {
                statusBanner = error.localizedDescription
            }
            return
        }

        if bound && inspectorTab == .gallery && !selectedGalleryIndices.isEmpty {
            effectiveOptions.selectedItems = ByteFormatting.compactIndexRange(selectedGalleryIndices)
            effectiveOptions.selectedFormatID = ""
        } else if bound && !selectedFormatID.isEmpty {
            effectiveOptions.selectedFormatID = selectedFormatID
            effectiveOptions.selectedItems = ""
        } else {
            effectiveOptions.selectedFormatID = ""
            effectiveOptions.selectedItems = ""
        }

        guard let executable = CLIRunner.resolveBinary(overridePath: state.settings.cliPathOverride) else {
            activeDiagnosis = ErrorDiagnoser.card(for: "missing_dependency_tool", lang: lang)
            statusBanner = CLIRunnerError.binaryNotFound.localizedDescription
            return
        }

        let arguments: [String]
        do {
            arguments = try CommandBuilder.buildQuickSaveArguments(url: targetRaw, options: effectiveOptions)
        } catch {
            statusBanner = error.localizedDescription
            return
        }

        let taskItem = state.enqueueTask(
            url: targetRaw,
            title: bound ? (inspectSummary?.title ?? targetRaw) : targetRaw,
            site: detectedInputLink?.site ?? (bound ? inspectSummary?.site : nil) ?? "Web",
            mode: effectiveOptions.mode
        )
        activeDiagnosis = nil
        statusBanner = nil

        Task { [weak self] in
            guard let self else { return }
            do {
                let result = try await self.runner.run(
                    executable: executable,
                    arguments: arguments,
                    taskID: taskItem.id,
                    proxyOverride: effectiveOptions.proxy
                ) { [weak self] line in
                    if let update = JSONParsers.parseProgressLine(line) {
                        Task { @MainActor [weak self] in
                            self?.state.applyProgress(taskID: taskItem.id, update: update)
                        }
                    }
                }
                if result.exitCode == 0 {
                    self.state.completeTask(taskID: taskItem.id)
                    Notifier.notify(
                        title: "LinkGet",
                        body: taskItem.title,
                        enabled: self.state.settings.notificationsEnabled,
                        playSound: self.state.settings.completionSoundEnabled,
                        soundName: self.state.settings.soundName
                    )
                    await self.refreshHistory()
                } else {
                    let message = result.stderr.isEmpty ? "Exited with code \(result.exitCode)" : result.stderr
                    let card = ErrorDiagnoser.diagnose(rawError: message, url: targetRaw, lang: self.lang)
                    self.activeDiagnosis = card
                    self.state.failTask(taskID: taskItem.id, error: message, diagnosisCode: card.code)
                }
            } catch {
                let card = ErrorDiagnoser.diagnose(rawError: error.localizedDescription, url: targetRaw, lang: self.lang)
                self.activeDiagnosis = card
                self.state.failTask(taskID: taskItem.id, error: error.localizedDescription, diagnosisCode: card.code)
            }
        }
    }

    func executeDiagnosisFix(_ card: DiagnosisCard) {
        switch card.fixAction {
        case .openProxySettings:
            openWorkspace(section: .settings)
        case .loginWeixin:
            openWorkspace(section: .accounts)
            Task { await triggerWeixinZeroF12Login() }
        case .loginBilibiliQR:
            openWorkspace(section: .accounts)
            startQRLogin(for: "bilibili")
        case .openTelegramWizard:
            openWorkspace(section: .accounts)
            activeSheet = .telegramWizard
        case .openGDriveWizard:
            openWorkspace(section: .accounts)
            activeSheet = .gdriveWizard
        case .openAccounts:
            openWorkspace(section: .accounts)
        case .runDoctor:
            openWorkspace(section: .settings)
            Task { await runDoctor() }
        case .buildPanEngine:
            openWorkspace(section: .settings)
            Task { await buildPanEngine() }
        case .retryTask:
            if let failed = state.tasks.first(where: { $0.status == .failed }) {
                retryTask(failed)
            } else {
                startQuickSave()
            }
        case .copySuggestedCommand:
            copyToClipboard(card.suggestedCommand)
        }
    }

    func runInspect() async {
        let targetRaw = currentNormalizedURL
        guard !targetRaw.isEmpty else { return }
        guard let executable = CLIRunner.resolveBinary(overridePath: state.settings.cliPathOverride) else {
            activeDiagnosis = ErrorDiagnoser.card(for: "missing_dependency_tool", lang: lang)
            return
        }
        inspectRequestID &+= 1
        let reqID = inspectRequestID
        do {
            let args = try CommandBuilder.buildInspectArguments(url: targetRaw)
            isBusy = true
            defer { isBusy = false }
            let result = try await runner.run(
                executable: executable,
                arguments: args,
                proxyOverride: state.settings.proxyOverride
            )
            guard reqID == inspectRequestID, currentNormalizedURL == targetRaw else { return }
            guard result.exitCode == 0 else {
                activeDiagnosis = ErrorDiagnoser.diagnose(rawError: result.stderr, url: targetRaw, lang: lang)
                return
            }
            let summary = try JSONParsers.parseInspectJSON(result.stdout)
            guard reqID == inspectRequestID, currentNormalizedURL == targetRaw else { return }
            inspectSummary = summary
            inspectedURL = targetRaw
            selectedFormatID = summary.formats.first?.id ?? ""
            selectedGalleryIndices = Set(summary.galleryItems.map(\.index))
            selectedEpisodeIndices = Set(summary.collection?.episodes.map(\.index) ?? [])
            if !summary.formats.isEmpty {
                inspectorTab = .formats
            } else if !summary.galleryItems.isEmpty {
                inspectorTab = .gallery
            } else if !(summary.collection?.episodes.isEmpty ?? true) {
                inspectorTab = .collection
            }
            activeDiagnosis = nil
        } catch {
            guard reqID == inspectRequestID else { return }
            activeDiagnosis = ErrorDiagnoser.diagnose(rawError: error.localizedDescription, url: targetRaw, lang: lang)
        }
    }

    func scanClipboardQR() async {
        guard let executable = CLIRunner.resolveBinary(overridePath: state.settings.cliPathOverride) else {
            activeDiagnosis = ErrorDiagnoser.card(for: "missing_dependency_tool", lang: lang)
            return
        }
        isBusy = true
        defer { isBusy = false }
        do {
            let result = try await runner.run(executable: executable, arguments: CommandBuilder.buildQrClipboardArguments())
            guard result.exitCode == 0 else {
                statusBanner = result.stderr
                return
            }
            applyQRScanOutput(result.stdout)
        } catch {
            statusBanner = LinkDetector.redactSensitive(error.localizedDescription)
        }
    }

    func scanQRImage(path: String) async {
        guard let executable = CLIRunner.resolveBinary(overridePath: state.settings.cliPathOverride) else { return }
        isBusy = true
        defer { isBusy = false }
        do {
            let args = try CommandBuilder.buildQrImageArguments(imagePath: path)
            let result = try await runner.run(executable: executable, arguments: args)
            if result.exitCode == 0 {
                applyQRScanOutput(result.stdout)
            }
        } catch {
            statusBanner = LinkDetector.redactSensitive(error.localizedDescription)
        }
    }

    private func applyQRScanOutput(_ data: Data) {
        guard let scan = try? JSONParsers.parseQrScanJSON(data) else { return }
        if let first = scan.payloads.first(where: { $0.supported && ($0.url?.isEmpty == false) }),
           let qrURL = first.url {
            urlInput = qrURL
            if let code = first.passcode {
                cloudPasscode = code
            }
            statusBanner = "QR · \(first.kind)"
        } else {
            statusBanner = scan.message
        }
    }

    // MARK: - Cloud / BT / TG Actions

    func parseCloudShare() async {
        guard let executable = CLIRunner.resolveBinary(overridePath: state.settings.cliPathOverride) else {
            activeDiagnosis = ErrorDiagnoser.card(for: "missing_dependency_tool", lang: lang)
            return
        }
        do {
            let args = try CommandBuilder.buildPanListArguments(
                url: cloudInputURL,
                passcode: cloudPasscode,
                keyword: cloudFileSearch
            )
            isBusy = true
            defer { isBusy = false }
            let result = try await runner.run(executable: executable, arguments: args)
            guard result.exitCode == 0 else {
                activeDiagnosis = ErrorDiagnoser.diagnose(rawError: result.stderr, url: cloudInputURL, lang: lang)
                return
            }
            let parsed = try JSONParsers.parsePanTreeJSON(result.stdout)
            cloudTree = parsed
            selectedCloudFileIndices = Set(parsed.files.filter { !$0.isDir }.map(\.index))
        } catch {
            activeDiagnosis = ErrorDiagnoser.diagnose(rawError: error.localizedDescription, url: cloudInputURL, lang: lang)
        }
    }

    func inspectTorrent(target: String) async {
        guard let executable = CLIRunner.resolveBinary(overridePath: state.settings.cliPathOverride) else { return }
        do {
            let args = try CommandBuilder.buildTorrentInspectArguments(target: target)
            isBusy = true
            defer { isBusy = false }
            let result = try await runner.run(executable: executable, arguments: args)
            guard result.exitCode == 0 else {
                activeDiagnosis = ErrorDiagnoser.diagnose(rawError: result.stderr, url: target, lang: lang)
                return
            }
            let parsed = try JSONParsers.parseTorrentInspectJSON(result.stdout)
            torrentResult = parsed
            selectedTorrentIndices = Set(parsed.files.map(\.index))
        } catch {
            activeDiagnosis = ErrorDiagnoser.diagnose(rawError: error.localizedDescription, url: target, lang: lang)
        }
    }

    func scanTelegramChannel() async {
        guard let executable = CLIRunner.resolveBinary(overridePath: state.settings.cliPathOverride) else { return }
        do {
            let args = try CommandBuilder.buildTelegramScanArguments(
                target: tgTargetInput,
                mediaType: tgMediaFilter,
                keyword: tgKeywordFilter,
                proxy: state.settings.proxyOverride
            )
            isBusy = true
            defer { isBusy = false }
            let result = try await runner.run(executable: executable, arguments: args, proxyOverride: state.settings.proxyOverride)
            guard result.exitCode == 0 else {
                activeDiagnosis = ErrorDiagnoser.diagnose(rawError: result.stderr, url: tgTargetInput, lang: lang)
                return
            }
            let parsed = try JSONParsers.parseTelegramScanJSON(result.stdout)
            tgScanResult = parsed
            selectedTgIndices = Set(parsed.items.map(\.index))
        } catch {
            activeDiagnosis = ErrorDiagnoser.diagnose(rawError: error.localizedDescription, url: tgTargetInput, lang: lang)
        }
    }

    private func runDedicatedTransfer(
        url: String,
        title: String,
        site: String,
        arguments: [String]
    ) {
        guard let executable = CLIRunner.resolveBinary(overridePath: state.settings.cliPathOverride) else {
            activeDiagnosis = ErrorDiagnoser.card(for: "missing_dependency_tool", lang: lang)
            statusBanner = CLIRunnerError.binaryNotFound.localizedDescription
            return
        }
        let taskItem = state.enqueueTask(url: url, title: title, site: site, mode: .auto)
        activeDiagnosis = nil
        statusBanner = nil

        Task { [weak self] in
            guard let self else { return }
            do {
                let result = try await self.runner.run(
                    executable: executable,
                    arguments: arguments,
                    taskID: taskItem.id,
                    proxyOverride: self.state.settings.proxyOverride
                ) { [weak self] line in
                    if let update = JSONParsers.parseProgressLine(line) {
                        Task { @MainActor [weak self] in
                            self?.state.applyProgress(taskID: taskItem.id, update: update)
                        }
                    }
                }
                if result.exitCode == 0 {
                    self.state.completeTask(taskID: taskItem.id)
                    Notifier.notify(
                        title: "LinkGet",
                        body: taskItem.title,
                        enabled: self.state.settings.notificationsEnabled,
                        playSound: self.state.settings.completionSoundEnabled,
                        soundName: self.state.settings.soundName
                    )
                    await self.refreshHistory()
                } else {
                    let message = result.stderr.isEmpty ? "Exited with code \(result.exitCode)" : result.stderr
                    let card = ErrorDiagnoser.diagnose(rawError: message, url: url, lang: self.lang)
                    self.activeDiagnosis = card
                    self.state.failTask(taskID: taskItem.id, error: message, diagnosisCode: card.code)
                }
            } catch {
                let card = ErrorDiagnoser.diagnose(rawError: error.localizedDescription, url: url, lang: self.lang)
                self.activeDiagnosis = card
                self.state.failTask(taskID: taskItem.id, error: error.localizedDescription, diagnosisCode: card.code)
            }
        }
    }

    func downloadSelectedCloudFiles() {
        guard let tree = cloudTree, !selectedCloudFileIndices.isEmpty else { return }
        let selectSpec = ByteFormatting.compactIndexRange(selectedCloudFileIndices)
        let folder = options.folderPath.isEmpty ? state.settings.defaultFolderPath : options.folderPath
        let effectivePasscode = cloudPasscode.isEmpty ? tree.passcode : cloudPasscode
        do {
            let args = try CommandBuilder.buildPanDownloadArguments(
                url: tree.shareURL,
                passcode: effectivePasscode,
                select: selectSpec,
                folderPath: folder
            )
            runDedicatedTransfer(
                url: tree.shareURL,
                title: "\(tree.shareTitle) (\(selectedCloudFileIndices.count))",
                site: tree.provider,
                arguments: args
            )
        } catch {
            statusBanner = error.localizedDescription
        }
    }

    func downloadSelectedTorrentFiles() {
        guard let torrent = torrentResult, !selectedTorrentIndices.isEmpty else { return }
        let target = cloudInputURL.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
            ? torrent.infoHash
            : cloudInputURL.trimmingCharacters(in: .whitespacesAndNewlines)
        let selectSpec = ByteFormatting.compactIndexRange(selectedTorrentIndices)
        let folder = options.folderPath.isEmpty ? state.settings.defaultFolderPath : options.folderPath
        do {
            let args = try CommandBuilder.buildTorrentDownloadArguments(
                target: target,
                select: selectSpec,
                folderPath: folder
            )
            runDedicatedTransfer(
                url: target,
                title: "\(torrent.name) (\(selectedTorrentIndices.count))",
                site: "BitTorrent",
                arguments: args
            )
        } catch {
            statusBanner = error.localizedDescription
        }
    }

    func downloadSelectedTelegramItems() {
        guard let scan = tgScanResult, !selectedTgIndices.isEmpty else { return }
        let target = tgTargetInput.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !target.isEmpty else { return }
        let selectSpec = ByteFormatting.compactIndexRange(selectedTgIndices)
        let folder = options.folderPath.isEmpty ? state.settings.defaultFolderPath : options.folderPath
        do {
            let args = try CommandBuilder.buildTelegramDownloadArguments(
                target: target,
                select: selectSpec,
                folderPath: folder,
                mediaType: tgMediaFilter,
                proxy: state.settings.proxyOverride
            )
            runDedicatedTransfer(
                url: target,
                title: "\(scan.dialogTitle) (\(selectedTgIndices.count))",
                site: "Telegram",
                arguments: args
            )
        } catch {
            statusBanner = error.localizedDescription
        }
    }

    // MARK: - Accounts, QR Login & Wizards

    func refreshAccountsStatus() async {
        guard let executable = CLIRunner.resolveBinary(overridePath: state.settings.cliPathOverride) else { return }
        isBusy = true
        defer { isBusy = false }
        if let result = try? await runner.run(executable: executable, arguments: CommandBuilder.buildAuthStatusArguments()),
           result.exitCode == 0,
           let statusMap = try? JSONParsers.parseAuthStatusJSON(result.stdout) {
            for idx in accounts.indices {
                let key = accounts[idx].key.lowercased()
                if let ready = statusMap[key] {
                    accounts[idx].state = ready ? .connected : .disconnected
                }
            }
        }
    }

    func triggerWeixinZeroF12Login() async {
        guard let executable = CLIRunner.resolveBinary(overridePath: state.settings.cliPathOverride) else {
            activeDiagnosis = ErrorDiagnoser.card(for: "missing_dependency_tool", lang: lang)
            return
        }
        isBusy = true
        defer { isBusy = false }
        do {
            let result = try await runner.run(executable: executable, arguments: CommandBuilder.buildWeixinBrowserLoginArguments())
            if result.exitCode == 0 {
                updateAccount(key: "weixin", state: .connected, label: "Yuanbao Keychain")
                statusBanner = t(.accountConnected)
            } else {
                activeDiagnosis = ErrorDiagnoser.diagnose(rawError: result.stderr, url: "https://yuanbao.tencent.com", lang: lang)
            }
        } catch {
            statusBanner = LinkDetector.redactSensitive(error.localizedDescription)
        }
    }

    func startQRLogin(for platformKey: String) {
        qrTask?.cancel()
        qrTask = nil
        qrCountdownTimer?.invalidate()
        qrCountdownTimer = nil
        qrRequestID &+= 1
        let requestID = qrRequestID

        let account = accounts.first(where: { $0.key == platformKey })
        let title = account?.displayName(lang: lang) ?? platformKey

        qrSession = QRLoginSessionState(
            platformKey: platformKey,
            platformTitle: title,
            qrPayloadURL: "",
            phase: .loading,
            remainingSeconds: 0
        )
        activeSheet = .qrLogin(platformKey: platformKey)

        guard !isHeadlessCapture else { return }

        guard let executable = CLIRunner.resolveBinary(overridePath: state.settings.cliPathOverride) else {
            qrSession = QRLoginSessionState(
                platformKey: platformKey,
                platformTitle: title,
                qrPayloadURL: "",
                phase: .failed,
                remainingSeconds: 0,
                errorMessage: lang.isChinese ? "未检测到 LinkGet 引擎，请先前往「设置与体检」检查环境。" : "LinkGet engine not detected. Open Settings to check your environment."
            )
            return
        }

        qrTask = Task { [weak self] in
            guard let self else { return }
            let args: [String]
            if platformKey == "bilibili" {
                args = CommandBuilder.buildBilibiliQRLoginArguments()
            } else if platformKey == "telegram" {
                args = CommandBuilder.buildTelegramLoginQRArguments(noPoll: true)
            } else if let panArgs = try? CommandBuilder.buildPanLoginQRArguments(provider: platformKey, noPoll: true) {
                args = panArgs
            } else {
                guard requestID == self.qrRequestID, !Task.isCancelled else { return }
                self.qrSession = QRLoginSessionState(
                    platformKey: platformKey,
                    platformTitle: title,
                    qrPayloadURL: "",
                    phase: .failed,
                    remainingSeconds: 0,
                    errorMessage: self.lang.isChinese ? "暂不支持该平台的扫码登录" : "QR sign-in is not available for this platform."
                )
                return
            }

            do {
                let res = try await self.runner.run(
                    executable: executable,
                    arguments: args,
                    proxyOverride: self.state.settings.proxyOverride
                )
                guard requestID == self.qrRequestID, !Task.isCancelled else { return }
                if res.exitCode == 0,
                   let dict = try? JSONSerialization.jsonObject(with: res.stdout) as? [String: Any],
                   let qrURL = (dict["qr_url"] ?? dict["url"]) as? String {
                    let trimmed = qrURL.trimmingCharacters(in: .whitespacesAndNewlines)
                    let session = QRLoginSessionState(
                        platformKey: platformKey,
                        platformTitle: title,
                        qrPayloadURL: trimmed,
                        phase: .waiting,
                        remainingSeconds: (dict["expires_in"] as? Int) ?? 180
                    )
                    if session.hasValidPayload {
                        self.qrSession = session
                        self.startQRCountdown()
                        return
                    }
                }
                let rawErr = res.stderr.trimmingCharacters(in: .whitespacesAndNewlines)
                let cleanErr = rawErr.isEmpty
                    ? (self.lang.isChinese ? "未能获取到有效的登录二维码，请稍后重试。" : "Could not fetch a valid QR code. Please retry.")
                    : LinkDetector.redactSensitive(rawErr)
                self.qrSession = QRLoginSessionState(
                    platformKey: platformKey,
                    platformTitle: title,
                    qrPayloadURL: "",
                    phase: .failed,
                    remainingSeconds: 0,
                    errorMessage: cleanErr
                )
            } catch {
                guard requestID == self.qrRequestID, !Task.isCancelled else { return }
                self.qrSession = QRLoginSessionState(
                    platformKey: platformKey,
                    platformTitle: title,
                    qrPayloadURL: "",
                    phase: .failed,
                    remainingSeconds: 0,
                    errorMessage: LinkDetector.redactSensitive(error.localizedDescription)
                )
            }
        }
    }

    private func startQRCountdown() {
        qrCountdownTimer?.invalidate()
        guard !isHeadlessCapture else { return }
        qrCountdownTimer = Timer.scheduledTimer(withTimeInterval: 1.0, repeats: true) { [weak self] _ in
            Task { @MainActor [weak self] in
                guard let self, var session = self.qrSession else { return }
                if session.phase != .waiting && session.phase != .scanned { return }
                if session.remainingSeconds > 0 {
                    session.remainingSeconds -= 1
                } else {
                    session.phase = .expired
                    self.qrCountdownTimer?.invalidate()
                    self.qrCountdownTimer = nil
                }
                self.qrSession = session
            }
        }
    }

    func dismissActiveSheet() {
        qrTask?.cancel()
        qrTask = nil
        qrRequestID &+= 1
        qrCountdownTimer?.invalidate()
        qrCountdownTimer = nil
        activeSheet = nil
    }

    func disconnectAccount(key: String) {
        if let idx = accounts.firstIndex(where: { $0.key == key }) {
            let nextState: AccountConnectionState = (accounts[idx].authKind == .telegramDual || accounts[idx].authKind == .gdriveWizard) ? .needsSetup : .disconnected
            accounts[idx].state = nextState
            accounts[idx].accountLabel = ""
        }
    }

    func saveTelegramWizardCredentials() async {
        do {
            let args = try CommandBuilder.buildTelegramSetupArguments(apiID: tgApiIDInput, apiHash: tgApiHashInput)
            tgWizardError = nil
            if let executable = CLIRunner.resolveBinary(overridePath: state.settings.cliPathOverride) {
                isBusy = true
                defer { isBusy = false }
                let result = try await runner.run(executable: executable, arguments: args)
                if result.exitCode == 0 {
                    updateAccount(key: "telegram", state: .connected, label: "API #\(tgApiIDInput)")
                    dismissActiveSheet()
                } else {
                    tgWizardError = result.stderr
                }
            } else {
                updateAccount(key: "telegram", state: .connected, label: "API #\(tgApiIDInput)")
                dismissActiveSheet()
            }
        } catch {
            tgWizardError = error.localizedDescription
        }
    }

    func validateAndLoadGDriveJSON(url: URL) {
        gdriveClientPath = url.path
        if let data = try? Data(contentsOf: url) {
            gdriveJSONValid = CommandBuilder.validateGDriveClientJSON(data)
            if gdriveJSONValid == true {
                Task { await applyGDriveSetup(path: url.path) }
            }
        } else {
            gdriveJSONValid = false
        }
    }

    private func applyGDriveSetup(path: String) async {
        guard let executable = CLIRunner.resolveBinary(overridePath: state.settings.cliPathOverride),
              let setupArgs = try? CommandBuilder.buildGDriveSetupArguments(clientSecretPath: path) else {
            return
        }
        guard let setupRes = try? await runner.run(executable: executable, arguments: setupArgs),
              setupRes.exitCode == 0 else {
            return
        }

        // `cloud setup` only persists client_secret.json; verify/trigger `cloud login --json` before marking `.connected`.
        let loginRes = try? await runner.run(
            executable: executable,
            arguments: CommandBuilder.buildGDriveLoginArguments(),
            proxyOverride: state.settings.proxyOverride
        )
        let authenticated: Bool = {
            guard let data = loginRes?.stdout,
                  loginRes?.exitCode == 0,
                  let dict = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
                  let auth = dict["authenticated"] as? Bool else {
                return false
            }
            return auth
        }()

        if authenticated {
            updateAccount(key: "gdrive", state: .connected, label: "drive.file PKCE")
        } else {
            updateAccount(
                key: "gdrive",
                state: .needsSetup,
                label: lang.isChinese ? "凭据已保存 · 待浏览器授权" : "Client Saved · Authorize"
            )
        }
    }

    func updateAccount(key: String, state newState: AccountConnectionState, label: String = "") {
        if let idx = accounts.firstIndex(where: { $0.key == key }) {
            accounts[idx].state = newState
            if !label.isEmpty {
                accounts[idx].accountLabel = label
            }
        }
    }

    // MARK: - Queue, Library, Doctor, MCP, Clipboard

    func cancelTask(_ task: DownloadTaskItem) {
        runner.cancel(taskID: task.id)
        state.cancelTask(taskID: task.id)
    }

    func retryTask(_ task: DownloadTaskItem) {
        urlInput = task.url
        options.mode = task.mode
        startQuickSave(overrideMode: task.mode)
    }

    func revealInFinder(path: String?) {
        guard let path, !path.isEmpty else { return }
        let fileURL = URL(fileURLWithPath: path)
        if FileManager.default.fileExists(atPath: fileURL.path) {
            NSWorkspace.shared.activateFileViewerSelecting([fileURL])
        }
    }

    func openExternalURL(_ raw: String) {
        guard let url = URL(string: raw),
              let scheme = url.scheme?.lowercased(),
              scheme == "https" || scheme == "http" else {
            return
        }
        NSWorkspace.shared.open(url)
    }

    func copyToClipboard(_ text: String) {
        NSPasteboard.general.clearContents()
        NSPasteboard.general.setString(text, forType: .string)
        statusBanner = t(.copiedToast)
    }

    func copyMCPConfig() {
        let snippet = MCPToolCatalog.generateConfig(
            for: selectedMCPClient,
            binaryPath: resolvedCLIPath ?? "/opt/homebrew/bin/linkget"
        )
        copyToClipboard(snippet)
        mcpCopiedFlash = true
        Task { [weak self] in
            try? await Task.sleep(nanoseconds: 1_500_000_000)
            self?.mcpCopiedFlash = false
        }
    }

    func chooseDestinationFolder() {
        let panel = NSOpenPanel()
        panel.canChooseDirectories = true
        panel.canChooseFiles = false
        panel.allowsMultipleSelection = false
        if panel.runModal() == .OK, let url = panel.url {
            options.folderPath = url.path
            state.settings.defaultFolderPath = url.path
            saveSettings()
        }
    }

    func chooseGDriveClientJSON() {
        let panel = NSOpenPanel()
        panel.canChooseFiles = true
        panel.canChooseDirectories = false
        panel.allowedContentTypes = [.json]
        if panel.runModal() == .OK, let url = panel.url {
            validateAndLoadGDriveJSON(url: url)
        }
    }

    func refreshHistory() async {
        guard let executable = CLIRunner.resolveBinary(overridePath: state.settings.cliPathOverride) else { return }
        do {
            let args = try CommandBuilder.buildHistoryArguments(
                query: libraryQuery,
                site: librarySiteFilter,
                folder: libraryFolderFilter,
                limit: 80
            )
            let result = try await runner.run(executable: executable, arguments: args)
            if result.exitCode == 0 {
                let entries = try JSONParsers.parseHistoryJSON(result.stdout)
                state.replaceHistory(entries)
            }
        } catch {
            // Retain existing local list on transient errors
        }
    }

    func runDoctor() async {
        refreshCLIResolution()
        doctorLoadState = .checking
        guard let executable = CLIRunner.resolveBinary(overridePath: state.settings.cliPathOverride) else {
            doctorStatus = DoctorStatus(
                healthy: false,
                version: "",
                checks: [DoctorCheck(name: "linkget", ok: false, detail: lang.isChinese ? "未检测到可执行文件" : "Binary not found")]
            )
            doctorLoadState = .failed
            return
        }
        isBusy = true
        defer { isBusy = false }
        do {
            let result = try await runner.run(executable: executable, arguments: CommandBuilder.buildDoctorArguments())
            if result.exitCode == 0 {
                let parsed = try JSONParsers.parseDoctorJSON(result.stdout)
                doctorStatus = parsed
                doctorLoadState = parsed.healthy ? .ready : .failed
            } else {
                doctorStatus = DoctorStatus(
                    healthy: false,
                    version: "",
                    checks: [DoctorCheck(name: "doctor", ok: false, detail: LinkDetector.redactSensitive(result.stderr))]
                )
                doctorLoadState = .failed
            }
        } catch {
            doctorStatus = DoctorStatus(
                healthy: false,
                version: "",
                checks: [DoctorCheck(name: "doctor", ok: false, detail: LinkDetector.redactSensitive(error.localizedDescription))]
            )
            doctorLoadState = .failed
        }
    }

    func buildPanEngine() async {
        guard let executable = CLIRunner.resolveBinary(overridePath: state.settings.cliPathOverride) else { return }
        isBusy = true
        defer { isBusy = false }
        let result = try? await runner.run(executable: executable, arguments: CommandBuilder.buildPanBuildArguments())
        if result?.exitCode == 0 {
            statusBanner = "pan-engine ready"
            await runDoctor()
        } else if let err = result?.stderr {
            activeDiagnosis = ErrorDiagnoser.diagnose(rawError: err, lang: lang)
        }
    }

    // MARK: - Command Palette Catalog

    func commandPaletteItems(matching query: String) -> [PaletteItem] {
        var items: [PaletteItem] = []

        // Navigation (compact single-line rows with ⌘1-⌘6 shortcuts)
        for (idx, section) in WorkspaceSection.allCases.enumerated() {
            items.append(PaletteItem(
                id: "nav-\(section.rawValue)",
                group: .paletteGroupNavigation,
                title: section.title(lang: lang),
                subtitle: "",
                symbol: section.symbolName,
                shortcut: "⌘\(idx + 1)",
                action: { [weak self] in
                    self?.openWorkspace(section: section)
                    self?.isCommandPaletteOpen = false
                }
            ))
        }

        // Quick Actions
        items.append(PaletteItem(
            id: "act-qr",
            group: .paletteGroupActions,
            title: t(.paletteActionScanQR),
            subtitle: lang.isChinese ? "识别剪贴板图片中的链接" : "Decode link from clipboard image",
            symbol: "qrcode.viewfinder",
            shortcut: nil,
            action: { [weak self] in
                self?.isCommandPaletteOpen = false
                Task { await self?.scanClipboardQR() }
            }
        ))
        items.append(PaletteItem(
            id: "act-doctor",
            group: .paletteGroupActions,
            title: t(.paletteActionDoctor),
            subtitle: lang.isChinese ? "检测核心组件与网络状态" : "Verify tools & network health",
            symbol: "stethoscope",
            shortcut: nil,
            action: { [weak self] in
                self?.openWorkspace(section: .settings)
                self?.isCommandPaletteOpen = false
                Task { await self?.runDoctor() }
            }
        ))
        items.append(PaletteItem(
            id: "act-pan-build",
            group: .paletteGroupActions,
            title: t(.paletteActionBuildPan),
            subtitle: lang.isChinese ? "自动安装或修复网盘下载组件" : "Install or repair cloud engine",
            symbol: "hammer",
            shortcut: nil,
            action: { [weak self] in
                self?.openWorkspace(section: .settings)
                self?.isCommandPaletteOpen = false
                Task { await self?.buildPanEngine() }
            }
        ))
        items.append(PaletteItem(
            id: "act-theme",
            group: .paletteGroupActions,
            title: t(.paletteActionToggleTheme),
            subtitle: state.settings.theme == .dark ? t(.themeLight) : t(.themeDark),
            symbol: "circle.lefthalf.filled",
            shortcut: nil,
            action: { [weak self] in
                guard let self else { return }
                self.state.settings.theme = self.state.settings.theme == .dark ? .light : .dark
                self.saveSettings()
                self.isCommandPaletteOpen = false
            }
        ))
        items.append(PaletteItem(
            id: "act-lang",
            group: .paletteGroupActions,
            title: t(.paletteActionToggleLang),
            subtitle: lang.isChinese ? "English" : "简体中文",
            symbol: "globe",
            shortcut: nil,
            action: { [weak self] in
                guard let self else { return }
                self.state.settings.language = self.lang.isChinese ? .en : .zh
                self.saveSettings()
                self.isCommandPaletteOpen = false
            }
        ))
        items.append(PaletteItem(
            id: "act-welcome",
            group: .paletteGroupActions,
            title: t(.paletteActionOpenWelcome),
            subtitle: t(.onboardingTitle),
            symbol: "sparkles",
            shortcut: nil,
            action: { [weak self] in
                self?.isCommandPaletteOpen = false
                self?.reopenOnboarding()
            }
        ))

        // Accounts
        for acc in accounts {
            items.append(PaletteItem(
                id: "acc-\(acc.key)",
                group: .paletteGroupAccounts,
                title: acc.displayName(lang: lang),
                subtitle: acc.detail(lang: lang),
                symbol: acc.symbolName,
                shortcut: nil,
                action: { [weak self] in
                    self?.openWorkspace(section: .accounts)
                    self?.isCommandPaletteOpen = false
                }
            ))
        }

        // Help Topics
        for topic in HelpCatalog.topics {
            items.append(PaletteItem(
                id: topic.id,
                group: .paletteGroupHelp,
                title: topic.title(lang: lang),
                subtitle: topic.commandExample,
                symbol: "questionmark.circle",
                shortcut: nil,
                action: { [weak self] in
                    self?.helpSearchQuery = topic.title(lang: self?.lang ?? .zh)
                    self?.openWorkspace(section: .settings)
                    self?.isCommandPaletteOpen = false
                }
            ))
        }

        // Recent history
        for entry in state.history.prefix(6) {
            items.append(PaletteItem(
                id: "hist-\(entry.id)",
                group: .paletteGroupHistory,
                title: entry.title,
                subtitle: "\(entry.site) · \(entry.folder.isEmpty ? entry.mediaType : entry.folder)",
                symbol: "clock.arrow.circlepath",
                shortcut: nil,
                action: { [weak self] in
                    self?.selectedHistoryID = entry.id
                    self?.openWorkspace(section: .library)
                    self?.isCommandPaletteOpen = false
                }
            ))
        }

        let q = query.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        guard !q.isEmpty else { return items }
        return items.filter {
            $0.title.lowercased().contains(q) || $0.subtitle.lowercased().contains(q)
        }
    }

    func shutdownAndQuit() {
        clipboardTimer?.invalidate()
        qrCountdownTimer?.invalidate()
        qrTask?.cancel()
        hotkeyManager.unregister()
        runner.cancelAll()
        NSApplication.shared.terminate(nil)
    }

    // MARK: - Realistic Deterministic Sample Fixture (for --capture-screens)

    static func makeSample(lang: ResolvedLanguage, theme: AppThemeMode) -> AppModel {
        let model = AppModel(isHeadlessCapture: true)
        let zh = lang.isChinese
        model.state.settings.language = zh ? .zh : .en
        model.state.settings.theme = theme
        model.state.settings.hasCompletedOnboarding = true
        model.state.settings.launchAtLogin = true
        model.state.settings.proxyOverride = "http://127.0.0.1:7890"
        model.resolvedCLIPath = "/opt/homebrew/bin/linkget"
        model.cliLoadState = .ready
        model.doctorLoadState = .ready

        model.urlInput = "https://www.bilibili.com/video/BV1xx411c7mD/?p=2"
        model.state.recordClipboardDetection(DetectedLink(
            url: "https://pan.baidu.com/s/1LinearDesignDemo?pwd=lg26",
            kind: .panShare,
            site: "Baidu Pan",
            passcode: "lg26"
        ))

        // Formats + Gallery + Collection (bound to active URL)
        model.inspectSummary = InspectSummary(
            url: model.urlInput,
            site: "Bilibili",
            title: zh ? "【4K HDR 杜比视界】极简设计系统与 SwiftUI 架构精讲 · 全 4 集" : "[4K HDR Dolby] Minimal Design Systems & SwiftUI Architecture · Ep 2/4",
            author: zh ? "设计工程实验室" : "Design Engineering Lab",
            durationText: "18:42",
            formats: [
                FormatEntry(id: "4k-hdr", label: "4K UHD", height: 2160, fps: 60, vcodec: "HEVC", hdrTag: "Dolby", filesizeBytes: 412_800_000, isRecommended: true),
                FormatEntry(id: "1080p60", label: "1080p High", height: 1080, fps: 60, vcodec: "H.264", hdrTag: nil, filesizeBytes: 168_400_000),
                FormatEntry(id: "1080p-av1", label: "1080p AV1", height: 1080, fps: 60, vcodec: "AV1", hdrTag: "HDR10", filesizeBytes: 112_900_000),
                FormatEntry(id: "audio-flac", label: "Hi-Res FLAC", height: nil, fps: nil, vcodec: "FLAC", hdrTag: nil, filesizeBytes: 48_200_000),
            ],
            galleryItems: [
                GalleryMediaItem(index: 1, label: zh ? "封面原图" : "Cover Art", mediaType: "photo", dimensions: "3840×2160", accentHex: "#5E6AD2"),
                GalleryMediaItem(index: 2, label: zh ? "色彩令牌表" : "Color Tokens", mediaType: "photo", dimensions: "2880×1800", accentHex: "#46A758"),
                GalleryMediaItem(index: 3, label: zh ? "动效演示" : "Motion Demo", mediaType: "gif", dimensions: "1280×720", accentHex: "#E5A00D"),
                GalleryMediaItem(index: 4, label: zh ? "深浅对比" : "Dark / Light", mediaType: "photo", dimensions: "3200×1800", accentHex: "#5E6AD2"),
                GalleryMediaItem(index: 5, label: zh ? "架构图" : "Architecture", mediaType: "photo", dimensions: "2560×1440", accentHex: "#6D78E0"),
                GalleryMediaItem(index: 6, label: zh ? "快捷键卡片" : "Shortcut Card", mediaType: "photo", dimensions: "2400×1500", accentHex: "#46A758"),
            ],
            collection: CollectionSummary(
                title: zh ? "macOS 桌面应用打磨系列" : "macOS Craftsmanship Series",
                site: "Bilibili",
                url: model.urlInput,
                currentIndex: 2,
                episodes: [
                    CollectionEpisode(index: 1, title: zh ? "01. 为什么桌面工具需要克制的视觉层级" : "01. Why Desktop Tools Need Restrained Hierarchy", durationText: "14:20"),
                    CollectionEpisode(index: 2, title: zh ? "02. 深色层级与 1px 发丝边框实战" : "02. Dark Luminance & 1px Whisper Hairlines", durationText: "18:42", isCurrent: true),
                    CollectionEpisode(index: 3, title: zh ? "03. 菜单栏双形态窗口架构与快捷键" : "03. Dual-Form Menu Bar Architecture & Hotkeys", durationText: "21:15"),
                    CollectionEpisode(index: 4, title: zh ? "04. 二维码识别与本机钥匙串安全" : "04. QR Detection & Keychain Security", durationText: "16:08"),
                ]
            )
        )
        model.inspectedURL = model.urlInput
        model.inspectorTab = .formats
        model.selectedFormatID = "4k-hdr"
        model.selectedGalleryIndices = [1, 2, 4, 5]
        model.selectedEpisodeIndices = [2, 3, 4]
        model.collectionAfterCurrent = true

        // Active & Completed Queue Tasks
        model.state.replaceTasks([
            DownloadTaskItem(
                id: "t-run-1",
                url: "https://www.bilibili.com/video/BV1xx411c7mD/?p=2",
                title: zh ? "02. 深色层级与 1px 发丝边框实战 (4K HDR)" : "02. Dark Luminance & 1px Hairlines (4K HDR)",
                site: "Bilibili",
                mode: .video,
                status: .running,
                progress: 0.68,
                speedText: "18.4 MB/s",
                etaText: "00:09",
                sizeText: "280.7 / 412.8 MB"
            ),
            DownloadTaskItem(
                id: "t-done-1",
                url: "https://x.com/design_craft/status/1899123456",
                title: zh ? "X 长文归档：为什么好的工具从不打扰用户" : "X Article: Why Great Tools Stay Quiet",
                site: "X",
                mode: .article,
                status: .completed,
                progress: 1.0,
                speedText: "",
                etaText: "",
                sizeText: "4.2 MB",
                outputPath: "~/Downloads/LinkGet/x-article.md"
            ),
            DownloadTaskItem(
                id: "t-fail-1",
                url: "https://weixin.qq.com/sph/AbCdEf987654",
                title: zh ? "微信视频号：独立开发者访谈实录" : "WeChat Channels: Indie Builder Interview",
                site: "WeChat Channels",
                mode: .video,
                status: .failed,
                progress: 0.0,
                errorMessage: "weixin hy_token missing",
                diagnosisCode: "weixin_hy_token_missing"
            ),
        ])

        // Library & Reader entries
        model.state.replaceHistory([
            HistoryEntry(
                id: "h-1",
                title: zh ? "为什么顶级 macOS 工具选择克制的深色层级与发丝边框" : "Why Top macOS Tools Choose Restrained Dark Surfaces & Hairlines",
                site: "X",
                url: "https://x.com/linear_craft/status/19001234",
                author: "@linear_craft",
                mediaType: "article",
                folder: zh ? "设计参考" : "Design Craft",
                status: "completed",
                qualitySummary: zh ? "离线图文 · 6 图" : "Offline Article · 6 Images",
                durationSeconds: nil,
                filesizeBytes: 4_390_000,
                outputPath: "~/Downloads/LinkGet/articles/obsidian-dark.md",
                createdAt: "2026-12-20 22:14",
                previewMarkdown: zh
                    ? "# 克制的桌面设计哲学\n\n优秀的桌面应用应该退居内容之后。通过深色画布、微浮卡片与 `1px` 发丝边框建立清晰层级，同时将**靛蓝主色**严格保留给焦点与主操作。\n\n- 所有进度、速率、时长强制使用等宽数字\n- 严格遵循 `4 / 6 / 8 / 12` 圆角阶梯\n- 离线文章与图片完整保存在本地，随时可查"
                    : "# The Restraint of Desktop Craft\n\nGreat desktop tools step back behind the user's content. Combine layered surfaces with `1px` hairline borders while reserving **Indigo** strictly for focus and primary actions.\n\n- Enforce monospaced digits on every live metric\n- Follow a strict `4 / 6 / 8 / 12` radius ladder\n- Archive articles and images locally for instant offline reading",
                transcriptSummary: zh
                    ? "核心提炼：1) 亮度层级优于装饰渐变；2) 信息密度高但保持清晰留白；3) 快捷键与命令面板显著降低操作摩擦。"
                    : "Key takeaways: 1) Luminance hierarchy beats decorative gradients; 2) High density with crisp breathing room; 3) Global hotkeys & ⌘K minimize friction."
            ),
            HistoryEntry(
                id: "h-2",
                title: zh ? "【AI 阅读】WWDC 演讲：SwiftUI 高性能渲染与并发模型" : "[AI Read] High-Performance SwiftUI Rendering & Concurrency",
                site: "YouTube",
                url: "https://www.youtube.com/watch?v=swiftui_perf",
                author: "Apple Developer",
                mediaType: "read",
                folder: zh ? "工程研究" : "Engineering",
                status: "completed",
                qualitySummary: zh ? "语音转写 · 12 张关键帧" : "Transcript · 12 Keyframes",
                durationSeconds: 1845,
                filesizeBytes: 18_400_000,
                outputPath: "~/Downloads/LinkGet/reads/swiftui-perf.md",
                createdAt: "2026-12-20 19:40",
                previewMarkdown: nil,
                transcriptSummary: zh
                    ? "[00:02:14] 避免在主线程同步阻塞子进程输出。\n[00:11:30] 使用结构化值类型承载状态流转，保持界面响应流畅。\n[00:24:05] 等宽数字消除进度条更新时的水平抖动。"
                    : "[00:02:14] Never block the main thread reading subprocess pipes.\n[00:11:30] Model pure state transitions in value types for smooth rendering.\n[00:24:05] Monospaced digits eliminate horizontal jitter during live progress updates."
            ),
            HistoryEntry(
                id: "h-3",
                title: zh ? "极简桌面工作流实拍 4K 60fps" : "Minimal Desk Workflow 4K 60fps",
                site: "Bilibili",
                url: "https://www.bilibili.com/video/BV1craft2026",
                author: zh ? "像素工坊" : "Pixel Atelier",
                mediaType: "video",
                folder: zh ? "设计参考" : "Design Craft",
                status: "completed",
                qualitySummary: "4K HEVC · HDR",
                durationSeconds: 612,
                filesizeBytes: 342_100_000,
                outputPath: "~/Downloads/LinkGet/desk-4k.mp4",
                createdAt: "2026-12-19 16:05"
            ),
            HistoryEntry(
                id: "h-4",
                title: zh ? "微信公众号：2026 本地优先 AI 工具生态观察" : "WeChat Article: 2026 Local-First AI Tooling",
                site: "WeChat",
                url: "https://mp.weixin.qq.com/s/localfirst2026",
                author: zh ? "终端前沿" : "Terminal Weekly",
                mediaType: "article",
                folder: zh ? "工程研究" : "Engineering",
                status: "completed",
                qualitySummary: zh ? "离线包" : "Offline Bundle",
                durationSeconds: nil,
                filesizeBytes: 2_890_000,
                outputPath: "~/Downloads/LinkGet/wechat/local-first.md",
                createdAt: "2026-12-18 11:22"
            ),
        ])
        model.selectedHistoryID = "h-1"

        // Cloud / BT / TG populated state
        model.cloudInputURL = "https://pan.baidu.com/s/1LinearDesignDemo"
        model.cloudPasscode = "lg26"
        model.cloudTree = CloudTreeResult(
            provider: "Baidu Pan",
            shareTitle: zh ? "2026 设计系统与无损素材包" : "2026 Design Systems & Lossless Assets",
            shareURL: model.cloudInputURL,
            passcode: "lg26",
            files: [
                CloudFileEntry(index: 1, name: "01-Keynote-4K-Master.mp4", path: "/Videos/01-Keynote-4K-Master.mp4", isDir: false, sizeBytes: 1_480_000_000, modifiedAt: "2026-12-19"),
                CloudFileEntry(index: 2, name: "02-UI-Tokens-Guide.pdf", path: "/Docs/02-UI-Tokens-Guide.pdf", isDir: false, sizeBytes: 24_600_000, modifiedAt: "2026-12-18"),
                CloudFileEntry(index: 3, name: "03-Sound-Effects-FLAC.zip", path: "/Audio/03-Sound-Effects-FLAC.zip", isDir: false, sizeBytes: 318_400_000, modifiedAt: "2026-12-15"),
                CloudFileEntry(index: 4, name: "04-SwiftUI-Demos", path: "/Code/04-SwiftUI-Demos", isDir: true, sizeBytes: 0, modifiedAt: "2026-12-12"),
            ]
        )
        model.selectedCloudFileIndices = [1, 2]

        model.torrentResult = TorrentInspectResult(
            name: "Blender.Open.Movie.4K.HDR.Lossless.Archive",
            infoHash: "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b",
            isPrivate: true,
            noSeedEnforced: true,
            totalBytes: 2_890_400_000,
            files: [
                TorrentFileEntry(index: 1, path: "Movie/Charge_4K_HDR_60fps.mkv", sizeBytes: 2_640_000_000),
                TorrentFileEntry(index: 2, path: "Subtitles/zh-Hans.srt", sizeBytes: 142_000),
                TorrentFileEntry(index: 3, path: "Subtitles/en.srt", sizeBytes: 128_000),
                TorrentFileEntry(index: 4, path: "Soundtrack/Original_Score.flac", sizeBytes: 250_130_000),
            ]
        )
        model.selectedTorrentIndices = [1, 2]

        model.tgTargetInput = "t.me/design_engineering_archive"
        model.tgScanResult = TelegramScanResult(
            dialogTitle: zh ? "设计工程公开频道 (@design_engineering_archive)" : "Design Engineering Channel (@design_engineering_archive)",
            dialogKind: "channel",
            privateDMRefused: true,
            items: [
                TelegramMediaItem(index: 1, fileName: "macOS_Motion_Patterns_60fps.mp4", kind: "video", sizeBytes: 86_400_000, durationText: "04:18", caption: "Fluid spring curves & 1px borders", dateText: "2026-12-20"),
                TelegramMediaItem(index: 2, fileName: "Podcast_Ep42_LocalFirst.m4a", kind: "audio", sizeBytes: 42_100_000, durationText: "38:12", caption: "Local-first software architecture", dateText: "2026-12-19"),
                TelegramMediaItem(index: 3, fileName: "Typography_Grid_CheatSheet.pdf", kind: "document", sizeBytes: 6_800_000, durationText: "", caption: "4pt/8pt desktop grid specs", dateText: "2026-12-18"),
            ]
        )
        model.selectedTgIndices = [1, 3]

        // Accounts live state (clean localized labels)
        model.accounts = PlatformAccountStatus.defaultCatalog()
        model.updateAccount(key: "weixin", state: .connected, label: zh ? "腾讯元宝 · 已授权" : "Yuanbao · Active")
        model.updateAccount(key: "bilibili", state: .connected, label: zh ? "大会员 · 4K HDR" : "VIP · 4K HDR")
        model.updateAccount(key: "baidu", state: .connected, label: zh ? "超级会员 · 已连接" : "SVIP · Active")
        model.updateAccount(key: "quark", state: .connected, label: zh ? "夸克 · 已连接" : "Quark · Active")
        model.updateAccount(key: "mega", state: .connected, label: zh ? "公开链接就绪" : "Public Share Ready")
        model.updateAccount(key: "telegram", state: .needsSetup, label: "")
        model.updateAccount(key: "gdrive", state: .connected, label: zh ? "专属目录 · 已同步" : "Backup Folder · Active")

        // Doctor status
        model.doctorStatus = DoctorStatus(
            healthy: true,
            version: "2.4.0",
            proxyURL: "http://127.0.0.1:7890",
            checks: [
                DoctorCheck(name: "linkget", ok: true, detail: "v2.4.0 · /opt/homebrew/bin/linkget"),
                DoctorCheck(name: "ffmpeg", ok: true, detail: "7.1.1 · Hardware HEVC/AV1"),
                DoctorCheck(name: "yt-dlp", ok: true, detail: "2026.12.18 · Latest"),
                DoctorCheck(name: "gallery-dl", ok: true, detail: "1.29.4 · Ready"),
                DoctorCheck(name: "deno", ok: true, detail: "2.2.1 · JS Runtime"),
                DoctorCheck(name: "linkget-pan", ok: true, detail: zh ? "网盘与磁力引擎就绪" : "Cloud & Magnet engine ready"),
            ]
        )

        return model
    }

    static func makeEmptySample(lang: ResolvedLanguage, theme: AppThemeMode) -> AppModel {
        let model = AppModel(isHeadlessCapture: true)
        model.state.settings.language = lang.isChinese ? .zh : .en
        model.state.settings.theme = theme
        model.state.settings.hasCompletedOnboarding = true
        model.resolvedCLIPath = nil
        model.cliLoadState = .failed
        model.doctorLoadState = .unknown
        model.doctorStatus = nil
        return model
    }
}
