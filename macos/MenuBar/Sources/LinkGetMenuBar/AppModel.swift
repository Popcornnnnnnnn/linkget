import AppKit
import Foundation
import LinkGetMenuBarCore
import SwiftUI
import UniformTypeIdentifiers

enum ActiveModalSheet: Identifiable, Equatable {
    case qrLogin(platformKey: String)
    case telegramWizard
    case gdriveWizard
    case syncPassphrase

    var id: String {
        switch self {
        case .qrLogin(let key): return "qr-\(key)"
        case .telegramWizard: return "tg-wizard"
        case .gdriveWizard: return "gdrive-wizard"
        case .syncPassphrase: return "sync-passphrase"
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

enum SettingsGroup: Hashable {
    case accounts, saving, sync, general, updates, ai, doctor, help
}

struct SettingsJump: Equatable {
    let group: SettingsGroup
    private let id = UUID()
}

@MainActor
final class AppModel: ObservableObject {
    // Navigation & dual-form coordination
    @Published var workspaceSection: WorkspaceSection = .inbox
    @Published var settingsJump: SettingsJump?
    @Published var inputFocusRequest = 0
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
    @Published var isDropTargeted: Bool = false
    @Published var inspectSession = InspectSessionState()
    @Published var previewLoading = false
    @Published var previewFailed = false
    private var previewTask: Task<Void, Never>?
    @Published var activeDiagnosis: DiagnosisCard? {
        didSet { (activeDiagnosisTaskTitle, activeDiagnosisTaskID) = (nil, nil) } // Set both after the card.
    }
    @Published var activeDiagnosisTaskTitle: String?
    private(set) var activeDiagnosisTaskID: String?
    @Published var statusBanner: String? {
        didSet {
            bannerTask?.cancel()
            guard statusBanner != nil, !isHeadlessCapture else { return }
            bannerTask = Task { [weak self] in
                do { try await Task.sleep(for: .seconds(4)) } catch { return }
                self?.statusBanner = nil
            }
        }
    }
    private var bannerTask: Task<Void, Never>?
    @Published var isBusy: Bool = false

    // Direct bindings into tested `InspectSessionState`
    var inspectedURL: String? { inspectSession.inspectedURL }
    var inspectSummary: InspectSummary? { inspectSession.summary }
    var inspectorTab: InboxInspectorTab {
        get { inspectSession.inspectorTab }
        set { inspectSession.inspectorTab = newValue }
    }
    var selectedFormatID: String {
        get { inspectSession.selectedFormatID }
        set { inspectSession.selectedFormatID = newValue }
    }
    var selectedGalleryIndices: Set<Int> {
        get { inspectSession.selectedGalleryIndices }
        set { inspectSession.selectedGalleryIndices = newValue }
    }
    var collectionFilter: String {
        get { inspectSession.collectionFilter }
        set { inspectSession.collectionFilter = newValue }
    }
    var collectionAfterCurrent: Bool {
        get { inspectSession.collectionAfterCurrent }
        set { inspectSession.collectionAfterCurrent = newValue }
    }
    var selectedEpisodeIndices: Set<Int> {
        get { inspectSession.selectedEpisodeIndices }
        set { inspectSession.selectedEpisodeIndices = newValue }
    }

    // U15 Library & Reader
    @Published var libraryQuery: String = "" {
        didSet { if oldValue != libraryQuery { searchResults = nil } }
    }
    @Published private var searchResults: [HistoryEntry]?
    @Published var librarySiteFilter: String = ""
    @Published var libraryFolderFilter: String = ""
    @Published var librarySortOrder: LibrarySortOrder = .newest
    @Published var libraryGridMode: Bool = true
    @Published var selectedHistoryID: String?

    // Cloud Sync & Version Parity
    @Published var cloudSyncStatus: CloudSyncStatus?
    @Published var isSyncing: Bool = false
    @Published var syncStatusMessage: String?
    @Published var syncPassphraseError: String?
    @Published var isSavingPassphrase: Bool = false
    @Published var upgradeCheck: UpgradeCheckStatus?
    @Published var isCheckingUpdates: Bool = false
    @Published var isUpgrading: Bool = false
    @Published var upgradeMessage: String?
    private var autoSyncTask: Task<Void, Never>?

    var appBundleVersion: String {
        (Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String) ?? ""
    }

    var appBundleCommit: String? {
        guard let commit = Bundle.main.object(forInfoDictionaryKey: "LinkGetGitCommit") as? String,
              !commit.isEmpty, commit != "unknown" else { return nil }
        return commit
    }

    var appBundleChannel: String {
        (Bundle.main.object(forInfoDictionaryKey: "LinkGetBuildChannel") as? String) ?? "dev"
    }

    var hasVersionAttention: Bool {
        if let check = upgradeCheck {
            return check.needsAttention
        }
        return false
    }

    // U14 Cloud / BT / TG
    @Published var telegramMode = false
    /// Every link in the input. With several, those that need no choice of files are saved together.
    @Published private(set) var inputLinks: [DetectedLink] = []
    var batchLinks: [DetectedLink] {
        inputLinks.count > 1 ? inputLinks.filter { LinkDetector.inboxPicker(for: $0.url) == nil } : []
    }
    var pickerLinks: [DetectedLink] { inputLinks.filter { LinkDetector.inboxPicker(for: $0.url) != nil } }
    var isBatch: Bool { !batchLinks.isEmpty }
    var inboxPicker: InboxPicker? {
        isBatch ? nil : LinkDetector.inboxPicker(for: detectedInputLink?.url ?? urlInput, telegramMode: telegramMode)
    }
    var isSearching: Bool { LinkDetector.isSearch(urlInput, telegramMode: telegramMode) }
    var hasLink: Bool { !currentNormalizedURL.isEmpty && !isSearching }
    private var searchTask: Task<Void, Never>?
    @Published var cloudInputURL: String = "" {
        didSet {
            guard !isSeedingSample, oldValue != cloudInputURL else { return }
            invalidateCloudAndTorrentResults()
        }
    }
    @Published var cloudPasscode: String = "" {
        didSet {
            guard !isSeedingSample, oldValue != cloudPasscode else { return }
            invalidateCloudAndTorrentResults()
        }
    }
    @Published var cloudFileSearch: String = ""
    @Published var cloudTree: CloudTreeResult?
    @Published var selectedCloudFileIndices: Set<Int> = []
    @Published var expandedCloudFolders: Set<String> = []
    @Published var torrentResult: TorrentInspectResult?
    @Published var selectedTorrentIndices: Set<Int> = []
    @Published var tgTargetInput: String = "" {
        didSet {
            guard !isSeedingSample, oldValue != tgTargetInput else { return }
            invalidateTelegramResults()
        }
    }
    @Published var tgMediaFilter: TelegramMediaFilter = .all {
        didSet {
            guard !isSeedingSample, oldValue != tgMediaFilter else { return }
            invalidateTelegramResults()
        }
    }
    @Published var tgKeywordFilter = ""
    @Published var tgScanResult: TelegramScanResult?
    @Published var selectedTgIndices: Set<Int> = []
    @Published var cloudError: String?
    @Published var cloudDiagnosis: DiagnosisCard?

    // U07 Accounts, QR & Wizards
    @Published var accounts: [PlatformAccountStatus] = PlatformAccountStatus.defaultCatalog()
    @Published var qrSession: QRLoginSessionState?
    @Published var tgApiIDInput: String = ""
    @Published var tgApiHashInput: String = ""
    @Published var tgWizardError: String?
    @Published var telegramAPIConfigured: Bool = false
    @Published var gdriveClientPath: String = ""
    @Published var gdriveJSONValid: Bool? = nil
    @Published var gdriveClientConfigured: Bool = false
    @Published var gdriveAuthInProgress: Bool = false
    @Published var gdriveAuthError: String? = nil
    @Published var gdriveDetectedDownloadsFile: URL? = nil
    @Published var authActivityBanner: String? = nil

    // U19 MCP
    @Published var agentPromptCopied = false

    // U09, U10, U17 Settings, Doctor, Help
    @Published var doctorStatus: DoctorStatus?
    @Published var doctorLoadState: DoctorLoadState = .unknown
    @Published var resolvedCLIPath: String?
    @Published var cliLoadState: DoctorLoadState = .unknown
    @Published var helpSearchQuery: String = ""

    var onOpenWorkspaceWindow: (() -> Void)?

    private let runner = CLIRunner()
    /// Their errors say nothing about a cloud drive session.
    private var quickSaveIDs: Set<String> = []
    private let hotkeyManager = GlobalHotkeyManager()
    private var scannedImageChange = NSPasteboard.general.changeCount
    private var clipboardTracker = ClipboardTracker(initialChangeCount: NSPasteboard.general.changeCount)
    private var clipboardTimer: Timer?
    private var qrCountdownTimer: Timer?
    private var qrTask: Task<Void, Never>?
    @Published private(set) var browserSignInTask: Task<Void, Never>?
    private var activeQRTaskID: String?
    private var activeGDriveAuthTaskID: String?
    private var gdriveAuthTask: Task<Void, Never>?
    private var qrLineContinuation: AsyncStream<String>.Continuation?
    private var qrRequestID: UInt64 = 0
    private var historyRequestID: UInt64 = 0
    private var doctorRequestID: UInt64 = 0
    @Published private var pickerTask: Task<Void, Never>?
    var isInboxBusy: Bool { isBusy || pickerTask != nil }
    private var lastCLIPathOverride: String = ""
    /// A failed task to run again once its own site is signed in.
    private var pendingAuthRetry: (taskID: String, account: String)?
    private var isSeedingSample: Bool = false
    let isHeadlessCapture: Bool

    init(isHeadlessCapture: Bool = false) {
        self.isHeadlessCapture = isHeadlessCapture
        let loadedSettings = isHeadlessCapture ? MenuBarSettings() : SettingsStorage.load()
        self.state = MenuBarState(settings: loadedSettings)
        self.lastCLIPathOverride = loadedSettings.cliPathOverride
        self.options.destination = loadedSettings.defaultDestination
        self.options.folderPath = loadedSettings.defaultFolderPath
        self.options.subfolder = loadedSettings.defaultSubfolder
        self.options.quality = loadedSettings.defaultQuality
        self.options.proxy = loadedSettings.proxyOverride
        let detectedPath = isHeadlessCapture ? nil : CLIRunner.resolveBinary(overridePath: loadedSettings.cliPathOverride)?.path
        self.resolvedCLIPath = detectedPath
        self.cliLoadState = isHeadlessCapture ? .unknown : (detectedPath != nil ? .ready : .failed)

        if !isHeadlessCapture {
            self.isOnboardingVisible = !loadedSettings.hasCompletedOnboarding
            Notifier.requestPermissionIfBundled()
            configureClipboardWatcher()
            configureGlobalHotkey()
            Task { @MainActor in
                await self.bootstrapLiveState()
            }
        }
    }

    private func bootstrapLiveState() async {
        async let doc: Void = runDoctor()
        async let acc: Void = refreshAccountsStatus()
        async let hist: Void = refreshHistory()
        async let sync: Void = refreshCloudSyncStatus(autoSyncIfEnabled: true)
        if Bundle.main.object(forInfoDictionaryKey: "SUFeedURL") == nil {
            await checkForUpdates(silent: true)
        }
        _ = await (doc, acc, hist, sync)
    }

    private func invalidateCloudAndTorrentResults() {
        cancelPicker()
        cloudTree = nil
        selectedCloudFileIndices = []
        expandedCloudFolders = []
        torrentResult = nil
        selectedTorrentIndices = []
        cloudError = nil
        cloudDiagnosis = nil
    }

    private func invalidateTelegramResults() {
        cancelPicker()
        tgScanResult = nil
        selectedTgIndices = []
        cloudError = nil
        cloudDiagnosis = nil
    }

    var lang: ResolvedLanguage {
        state.settings.language.resolved()
    }

    func t(_ key: L10nKey) -> String {
        L10n.text(key, lang: lang)
    }

    func tr(_ zh: String, _ en: String) -> String { lang.isChinese ? zh : en }

    var detectedInputLink: DetectedLink? {
        inputLinks.first
    }

    var currentNormalizedURL: String {
        detectedInputLink?.url ?? urlInput.trimmingCharacters(in: .whitespacesAndNewlines)
    }

    var isInspectBoundToCurrentURL: Bool {
        inspectSession.isBound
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
        inspectSession.filteredEpisodes
    }

    var effectiveSelectedEpisodeIndices: Set<Int> {
        inspectSession.effectiveSelectedEpisodeIndices
    }

    var canStartQuickSave: Bool {
        guard hasLink else { return false }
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
        if isBatch { return tr("保存这 \(batchLinks.count) 个链接", "Save These \(batchLinks.count) Links") }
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
        inputLinks = LinkDetector.detectAll(in: urlInput)
        let previous = inspectSession.currentURL
        // Several links share the plain options. A preview and its choices belong to one link.
        inspectSession.setURL(isBatch ? "" : currentNormalizedURL)
        if previous != inspectSession.currentURL || (previewTask != nil && InspectSessionState.previewURL(in: urlInput) == nil) {
            previewTask?.cancel()
            previewTask = nil
            previewLoading = false
            previewFailed = false
            if previous == inspectSession.currentURL { inspectSession.clearInspection() }
        }
        updateSearch()
        guard !isSeedingSample else { return }
        if detectedInputLink != nil { telegramMode = false }
        let picker = inboxPicker
        let target = currentNormalizedURL
        let share = picker == .pan || picker == .torrent ? target : ""
        if cloudInputURL != share {
            cloudInputURL = share
            cloudFileSearch = ""
        }
        cloudPasscode = detectedInputLink?.passcode ?? ""
        let telegram = picker == .telegram ? LinkDetector.telegramTarget(target) : ""
        if tgTargetInput != telegram {
            tgTargetInput = telegram
            tgKeywordFilter = ""
        }
    }

    /// Words typed into the main input search the library: the loaded items at once, then the whole library.
    private func updateSearch() {
        let query = isSearching ? urlInput.trimmingCharacters(in: .whitespacesAndNewlines) : ""
        guard query != libraryQuery else { return }
        libraryQuery = query
        searchTask?.cancel()
        guard !query.isEmpty, !isHeadlessCapture else { return }
        searchTask = Task { [weak self] in
            do { try await Task.sleep(for: .milliseconds(350)) } catch { return }
            await self?.refreshHistory(search: true)
        }
    }

    func enterInboxText(_ text: String) {
        // The field shows one line, so links pasted as a list go next to each other.
        urlInput = text.contains(where: \.isNewline) ? text.split(whereSeparator: \.isNewline).joined(separator: " ") : text
        guard !isHeadlessCapture, !isBatch, let id = inspectSession.beginAutomaticPreview(for: text) else { return }
        schedulePreview(id: id, debounce: true)
    }

    var badgeCount: Int {
        state.menuBarBadgeCount
    }

    var selectedHistoryEntry: HistoryEntry? {
        guard let id = selectedHistoryID else { return nil }
        return filteredLibraryEntries.first { $0.id == id }
    }

    var filteredLibraryEntries: [HistoryEntry] {
        var library = state
        if let searchResults { library.replaceHistory(searchResults) }
        let base = library.filteredHistory(query: searchResults == nil ? libraryQuery : "", site: librarySiteFilter, folder: libraryFolderFilter)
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
        Array(Set((searchResults ?? state.history).map(\.site).filter { !$0.isEmpty })).sorted()
    }

    var availableLibraryFolders: [String] {
        Array(Set((searchResults ?? state.history).map(\.folder).filter { !$0.isEmpty })).sorted()
    }

    // MARK: - Lifecycle & Settings

    func onPopoverAppear() {
        state.markClipboardSeen()
        refreshCLIResolution()
        // A link copied just before opening the panel only needs Return. Setting the text directly
        // skips the preview, so opening the panel never contacts a website.
        if urlInput.isEmpty, !telegramMode, !state.pendingClipboardLinks.isEmpty {
            urlInput = LinkDetector.inputText(for: state.pendingClipboardLinks)
            state.clearPendingClipboard()
        }
    }

    func openWorkspace(section: WorkspaceSection? = nil) {
        if let section { show(section) }
        onOpenWorkspaceWindow?()
    }

    /// Saving and the library share one page. Accounts are a group on the settings page.
    func show(_ section: WorkspaceSection) {
        if showsSettings != (section == .accounts || section == .settings) { activeDiagnosis = nil }
        workspaceSection = section
        switch section {
        case .inbox: inputFocusRequest += 1
        case .library: if isSearching { urlInput = "" }
        case .accounts: settingsJump = SettingsJump(group: .accounts)
        case .settings: settingsJump = nil
        }
    }

    var showsSettings: Bool { workspaceSection == .accounts || workspaceSection == .settings }

    func openSettings(_ group: SettingsGroup) {
        if !showsSettings { activeDiagnosis = nil }
        workspaceSection = .settings
        settingsJump = SettingsJump(group: group)
        onOpenWorkspaceWindow?()
    }

    func showInLibrary(_ entry: HistoryEntry) {
        libraryFolderFilter = ""
        librarySiteFilter = ""
        selectedHistoryID = entry.id
        openWorkspace(section: .library)
    }

    func refreshCLIResolution() {
        guard !isHeadlessCapture else { return }
        let path = CLIRunner.resolveBinary(overridePath: state.settings.cliPathOverride)?.path
        resolvedCLIPath = path
        cliLoadState = path != nil ? .ready : .failed
    }

    func saveSettings() {
        guard !isHeadlessCapture else { return }
        if state.settings.cliPathOverride != lastCLIPathOverride {
            lastCLIPathOverride = state.settings.cliPathOverride
            doctorRequestID &+= 1
            doctorStatus = nil
            doctorLoadState = .unknown
            CLIRunner.clearBinaryVerificationCache()
        }
        try? SettingsStorage.save(state.settings)
        options.proxy = state.settings.proxyOverride
        options.destination = state.settings.defaultDestination
        options.folderPath = state.settings.defaultFolderPath
        options.subfolder = state.settings.defaultSubfolder
        refreshCLIResolution()
        configureClipboardWatcher()
        configureGlobalHotkey()
        scheduleAutoSync()
    }

    func setDestination(_ destination: SaveDestination) {
        options.destination = destination
        state.settings.defaultDestination = destination
        saveSettings()
    }

    /// Picking a quality for a link applies to that link only.
    func setQuality(_ quality: VideoQuality) {
        options.quality = quality
        selectedFormatID = ""
        guard !hasLink else { return }
        state.settings.defaultQuality = quality
        saveSettings()
    }

    func setLaunchAtLogin(_ enabled: Bool) {
        state.settings.launchAtLogin = enabled
        guard !isHeadlessCapture else { return }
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
        let copied = clipboardTracker.poll(changeCount: pasteboard.changeCount, contents: text)
        if !copied.isEmpty {
            state.recordClipboardDetection(copied)
        } else if pasteboard.changeCount != scannedImageChange, text == nil {
            scannedImageChange = pasteboard.changeCount
            guard let image = pasteboard.data(forType: .png) ?? pasteboard.data(forType: .tiff) else { return }
            Task { [weak self] in
                let link = await Task.detached { Self.qrLink(in: image) }.value
                guard let self, let link, NSPasteboard.general.changeCount == self.scannedImageChange else { return }
                self.state.recordClipboardDetection([link])
            }
        }
    }

    /// A copied QR code works like a copied link.
    nonisolated static func qrLink(in image: Data) -> DetectedLink? {
        guard let image = CIImage(data: image),
              let detector = CIDetector(ofType: CIDetectorTypeQRCode, context: nil, options: [CIDetectorAccuracy: CIDetectorAccuracyHigh]) else { return nil }
        return detector.features(in: image).lazy
            .compactMap { ($0 as? CIQRCodeFeature)?.messageString }
            .compactMap { LinkDetector.detect(in: $0) }.first { $0.isSupportedByDefault }
    }

    func applyPendingClipboardLink() {
        guard !state.pendingClipboardLinks.isEmpty else { return }
        enterInboxText(LinkDetector.inputText(for: state.pendingClipboardLinks))
        state.clearPendingClipboard()
    }

    func pasteFromClipboard() {
        let text = NSPasteboard.general.string(forType: .string) ?? ""
        let links = LinkDetector.detectAll(in: text)
        if !links.isEmpty {
            if InspectSessionState.previewURL(in: text) != nil {
                enterInboxText(links[0].url)
            } else {
                urlInput = LinkDetector.inputText(for: links)
            }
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
        // Copied prose is not a link to save and would turn into a search.
        if !LinkDetector.isSearch(NSPasteboard.general.string(forType: .string) ?? "") { pasteFromClipboard() }
        openWorkspace(section: .inbox)
    }

    // MARK: - Drag & Drop (.torrent, QR PNG/JPG, URLs)

    func handleDrop(providers: [NSItemProvider]) -> Bool {
        let previewSingleDrop = providers.count == 1
        if !previewSingleDrop { urlInput = "" }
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
                        if previewSingleDrop {
                            self?.enterInboxText(url.absoluteString)
                        } else {
                            self?.addDroppedLinks(url.absoluteString)
                        }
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
                        if previewSingleDrop {
                            self?.enterInboxText(text)
                        } else {
                            self?.addDroppedLinks(text)
                        }
                    }
                }
            }
        }
        return accepted
    }

    /// Items dropped together arrive one by one.
    private func addDroppedLinks(_ text: String) {
        let links = LinkDetector.detectAll(in: text)
        if links.isEmpty {
            if urlInput.isEmpty { urlInput = text.trimmingCharacters(in: .whitespacesAndNewlines) }
        } else {
            urlInput = LinkDetector.inputText(for: inputLinks + links)
        }
    }

    func handleDroppedFile(_ fileURL: URL) async {
        let ext = fileURL.pathExtension.lowercased()
        if ext == "torrent" {
            urlInput = fileURL.path
            openWorkspace(section: .inbox)
            inspectPicker()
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

        if inboxPicker != nil {
            openWorkspace(section: .inbox)
            if detectedInputLink?.kind == .torrentFile { inspectPicker() }
            return
        }

        var effectiveOptions = options
        if let overrideMode {
            effectiveOptions.mode = overrideMode
        }
        if effectiveOptions.proxy.isEmpty {
            effectiveOptions.proxy = state.settings.proxyOverride
        }

        let bound = isInspectBoundToCurrentURL
        let destLabel = effectiveOptions.savesToPhotos
            ? t(.destPhotos)
            : (effectiveOptions.folderPath.isEmpty ? "~/Downloads" : (effectiveOptions.folderPath as NSString).lastPathComponent)

        if isBatch {
            saveBatch(options: effectiveOptions, destinationLabel: destLabel)
            return
        }

        if bound,
           inspectorTab == .collection,
           let collection = inspectSummary?.collection,
           !collection.episodes.isEmpty {
            let selected = effectiveSelectedEpisodeIndices
            guard !selected.isEmpty else { return }
            do {
                let args = try inspectSession.buildSaveArguments(
                    options: effectiveOptions,
                    defaultFolderPath: state.settings.defaultFolderPath
                )
                let queued = runDedicatedTransfer(
                    url: targetRaw,
                    title: "\(collection.title) (\(selected.count))",
                    site: detectedInputLink?.site ?? collection.site,
                    mode: effectiveOptions.mode,
                    arguments: args,
                    destinationLabel: destLabel,
                    scopeSummary: lang.isChinese ? "合集 \(selected.count) 集" : "\(selected.count) episodes",
                    proxyOverride: effectiveOptions.proxy,
                    thumbnailURL: inspectSummary?.thumbnailURL
                )
                if queued { urlInput = "" }
            } catch {
                statusBanner = error.localizedDescription
            }
            return
        }

        let scopeSummary: String
        if bound && inspectorTab == .gallery && !selectedGalleryIndices.isEmpty {
            scopeSummary = lang.isChinese ? "图集 \(selectedGalleryIndices.count) 张" : "\(selectedGalleryIndices.count) items"
        } else if bound && !selectedFormatID.isEmpty {
            scopeSummary = inspectSummary?.formats.first(where: { $0.id == selectedFormatID })?.label ?? selectedFormatID
        } else {
            scopeSummary = L10n.qualityLabel(effectiveOptions.quality, lang: lang)
        }

        guard let executable = CLIRunner.resolveBinary(overridePath: state.settings.cliPathOverride) else {
            activeDiagnosis = ErrorDiagnoser.card(for: "missing_dependency_tool", lang: lang)
            activeDiagnosisTaskTitle = bound ? (inspectSummary?.title ?? targetRaw) : targetRaw
            return
        }

        let arguments: [String]
        do {
            arguments = try inspectSession.buildSaveArguments(
                options: effectiveOptions,
                defaultFolderPath: state.settings.defaultFolderPath
            )
        } catch {
            statusBanner = error.localizedDescription
            return
        }

        let taskTitle = bound ? (inspectSummary?.title ?? targetRaw) : targetRaw
        enqueue(executable: executable, url: targetRaw, title: taskTitle,
                site: detectedInputLink?.site ?? (bound ? inspectSummary?.site : nil) ?? "Web",
                options: effectiveOptions, arguments: arguments, destinationLabel: destLabel, scopeSummary: scopeSummary,
                thumbnailURL: bound ? inspectSummary?.thumbnailURL : nil)
        // The queued task keeps the link and its options for retry.
        finishQuickSave(remaining: "")
    }

    /// Saves every link that needs no choice of files. The others stay in the input.
    private func saveBatch(options batchOptions: QuickSaveOptions, destinationLabel: String) {
        guard let executable = CLIRunner.resolveBinary(overridePath: state.settings.cliPathOverride) else {
            activeDiagnosis = ErrorDiagnoser.card(for: "missing_dependency_tool", lang: lang)
            return
        }
        var remaining = pickerLinks
        var failure: String?
        for link in batchLinks {
            do {
                let arguments = try CommandBuilder.buildQuickSaveArguments(url: link.url, options: batchOptions)
                enqueue(executable: executable, url: link.url, title: link.url, site: link.site, options: batchOptions,
                        arguments: arguments, destinationLabel: destinationLabel,
                        scopeSummary: L10n.qualityLabel(batchOptions.quality, lang: lang))
            } catch {
                remaining.append(link)
                failure = error.localizedDescription
            }
        }
        finishQuickSave(remaining: LinkDetector.inputText(for: remaining))
        statusBanner = failure
    }

    private func finishQuickSave(remaining: String) {
        urlInput = remaining
        options.quality = state.settings.defaultQuality
        activeDiagnosis = nil
        statusBanner = nil
    }

    private func enqueue(executable: URL, url: String, title: String, site: String, options: QuickSaveOptions,
                         arguments: [String], destinationLabel: String, scopeSummary: String, thumbnailURL: String? = nil) {
        let task = state.enqueueTask(
            url: url,
            title: title,
            site: site,
            mode: options.mode,
            replayArguments: arguments,
            destinationLabel: destinationLabel,
            scopeSummary: scopeSummary,
            proxyOverride: options.proxy,
            otherFolder: options.otherFolder,
            thumbnailURL: thumbnailURL
        )
        quickSaveIDs.insert(task.id)
        startQueuedTasks(executable: executable)
    }

    func executeDiagnosisFix(_ card: DiagnosisCard, forTaskID taskID: String? = nil) {
        let linkedTaskID = taskID
            ?? state.tasks.first(where: { $0.status == .failed && $0.diagnosisCode == card.code })?.id
            ?? state.tasks.first(where: { $0.status == .failed })?.id

        switch card.fixAction {
        case .openProxySettings:
            openSettings(.general)
        case .loginWeixin:
            retryAfterSignIn(linkedTaskID, "weixin")
            openWorkspace()
            signInWithBrowser("weixin")
        case .loginBilibiliQR:
            retryAfterSignIn(linkedTaskID, "bilibili")
            openWorkspace()
            startQRLogin(for: "bilibili")
        case .openTelegramWizard:
            retryAfterSignIn(linkedTaskID, "telegram")
            openWorkspace()
            activeSheet = .telegramWizard
        case .openGDriveWizard:
            retryAfterSignIn(linkedTaskID, "gdrive")
            openWorkspace()
            activeSheet = .gdriveWizard
        case .openAccounts:
            openSettings(.accounts)
            let link = state.tasks.first { $0.id == linkedTaskID }?.url ?? ""
            if let key = PlatformAccountStatus.key(forURL: LinkDetector.detect(in: link)?.url ?? link),
               let account = accounts.first(where: { $0.key == key }) {
                retryAfterSignIn(linkedTaskID, key)
                signIn(account)
            }
        case .runDoctor:
            openSettings(.doctor)
            Task { await runDoctor() }
        case .buildPanEngine:
            openSettings(.doctor)
            Task { await buildPanEngine() }
        case .retryTask:
            if let id = linkedTaskID, let failed = state.tasks.first(where: { $0.id == id }) {
                retryTask(failed)
            } else if let failed = state.tasks.first(where: { $0.status == .failed }) {
                retryTask(failed)
            } else {
                startQuickSave()
            }
        case .openOriginal:
            if let raw = state.tasks.first(where: { $0.id == linkedTaskID })?.url {
                openExternalURL(LinkDetector.detect(in: raw)?.url ?? raw)
            }
        case .copySuggestedCommand:
            copyToClipboard(card.suggestedCommand)
        }
    }

    private func cancelPicker() {
        pickerTask?.cancel()
        pickerTask = nil
    }

    func inspectPicker() {
        guard !isInboxBusy, let picker = inboxPicker else { return }
        let target = (picker == .telegram ? tgTargetInput : cloudInputURL).trimmingCharacters(in: .whitespacesAndNewlines)
        guard !target.isEmpty else { return }
        let passcode = cloudPasscode.trimmingCharacters(in: .whitespacesAndNewlines)
        let proxy = state.settings.proxyOverride
        let override = state.settings.cliPathOverride
        let filter = tgMediaFilter
        cloudError = nil
        cloudDiagnosis = nil
        pickerTask = Task {
            // Invalidation releases the old task immediately. Its completion
            // must never unlock a newer picker or publish an old diagnosis.
            defer { if !Task.isCancelled { pickerTask = nil } }
            let binary = await Task.detached { CLIRunner.resolveBinary(overridePath: override) }.value
            guard !Task.isCancelled else { return }
            guard let binary else {
                cloudDiagnosis = ErrorDiagnoser.card(for: "missing_dependency_tool", lang: lang)
                return
            }
            do {
                let args: [String]
                switch picker {
                case .pan:
                    args = try CommandBuilder.buildPanListArguments(url: target, passcode: passcode)
                case .torrent:
                    let kind = LinkDetector.detect(in: target)?.kind
                    let remote = ["http", "https"].contains(URLComponents(string: target)?.scheme?.lowercased() ?? "")
                    args = try CommandBuilder.buildTorrentInspectArguments(
                        target: target, fetchRemote: remote || kind == .magnet || kind == .thunder)
                case .telegram:
                    args = try CommandBuilder.buildTelegramScanArguments(target: target, mediaType: filter, proxy: proxy)
                }
                let result = try await runner.run(executable: binary, arguments: args, proxyOverride: proxy,
                                                  interruptOnCancel: true)
                guard !Task.isCancelled else { return }
                guard result.exitCode == 0 else {
                    let message = result.failureMessage("Exited with code \(result.exitCode)")
                    cloudDiagnosis = ErrorDiagnoser.diagnose(rawError: message, url: target, lang: lang)
                    if picker == .pan { handlePotentialSessionExpiry(rawError: message, url: target) }
                    return
                }
                switch picker {
                case .pan:
                    let tree = try JSONParsers.parsePanListJSON(result.stdout, sourceURL: target, sourcePasscode: passcode)
                    cloudTree = tree
                    selectedCloudFileIndices = tree.selectableIndices
                case .torrent:
                    let torrent = try JSONParsers.parseTorrentInspectJSON(result.stdout)
                    torrentResult = torrent
                    selectedTorrentIndices = Set(torrent.files.compactMap(\.selectIndex))
                case .telegram:
                    let scan = try JSONParsers.parseTelegramScanJSON(result.stdout)
                    tgScanResult = scan
                    selectedTgIndices = Set(scan.items.map(\.index))
                }
            } catch {
                guard !Task.isCancelled else { return }
                cloudDiagnosis = ErrorDiagnoser.diagnose(rawError: error.localizedDescription, url: target, lang: lang)
            }
        }
    }

    func runInspect() {
        guard !isHeadlessCapture, !currentNormalizedURL.isEmpty else { return }
        if inboxPicker != nil {
            inspectPicker()
            return
        }
        guard !previewLoading else { return }
        schedulePreview(id: inspectSession.beginInspect(), debounce: false)
    }

    var visiblePreview: InspectSummary? {
        inspectedURL == currentNormalizedURL ? inspectSummary : nil
    }

    func schedulePreview(id: UInt64, debounce: Bool) {
        previewTask?.cancel()
        previewFailed = false
        previewLoading = true
        let target = inspectSession.currentURL
        previewTask = Task { [weak self] in
            if debounce {
                do { try await Task.sleep(for: .milliseconds(600)) } catch { return }
            }
            guard let self, !Task.isCancelled, self.inspectSession.requestID == id else { return }
            let success = await self.loadPreview(target: target, id: id)
            guard !Task.isCancelled, self.inspectSession.requestID == id else { return }
            self.previewTask = nil
            self.previewLoading = false
            self.previewFailed = !success
        }
    }

    /// True once this request put a preview on screen, even if its episode list then fails.
    private func loadPreview(target: String, id: UInt64) async -> Bool {
        var shown = false
        let override = state.settings.cliPathOverride
        let binary = await Task.detached { CLIRunner.resolveBinary(overridePath: override) }.value
        guard let binary, !Task.isCancelled, id == inspectSession.requestID else { return false }
        let proxy = state.settings.proxyOverride
        do {
            let result = try await runner.run(executable: binary,
                                              arguments: CommandBuilder.buildInspectArguments(url: target),
                                              proxyOverride: proxy)
            guard !Task.isCancelled, id == inspectSession.requestID else { return false }
            let summary = try JSONParsers.parseInspectJSON(result.stdout)
            guard result.exitCode == 0 || summary.isCollectionHint,
                  !["failed", "login_required", "missing_tool"].contains(summary.probeStatus) else { return false }

            // A rejected playlist has no usable preview until list succeeds.
            if !summary.isCollectionHint || summary.collection != nil {
                guard inspectSession.applyInspectResult(summary, forURL: target, requestID: id,
                                                       manualQualityPreset: options.quality) else { return false }
                shown = true
            }
            guard summary.shouldFetchCollection(forURL: target) else { return true }
            let list = try await runner.run(executable: binary,
                                            arguments: CommandBuilder.buildCollectionListArguments(url: target),
                                            proxyOverride: proxy)
            guard !Task.isCancelled, id == inspectSession.requestID, list.exitCode == 0 else { return shown }
            let collection = try JSONParsers.parseCollectionJSON(list.stdout)
            guard !collection.episodes.isEmpty else { return shown }
            if !inspectSession.isBound {
                inspectSession.applyInspectResult(summary, forURL: target, requestID: id,
                                                  manualQualityPreset: options.quality)
            }
            return inspectSession.mergeCollection(collection, forURL: target, requestID: id) || shown
        } catch {
            return shown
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
        } else {
            statusBanner = scan.message
        }
    }

    // MARK: - Cloud / BT / TG Actions

    @discardableResult
    private func runDedicatedTransfer(
        url: String,
        title: String,
        site: String,
        mode: QuickSaveMode = .auto,
        arguments: [String],
        destinationLabel: String = "",
        scopeSummary: String = "",
        proxyOverride: String? = nil,
        otherFolder: String = "",
        thumbnailURL: String? = nil
    ) -> Bool {
        guard let executable = CLIRunner.resolveBinary(overridePath: state.settings.cliPathOverride) else {
            let card = ErrorDiagnoser.card(for: "missing_dependency_tool", lang: lang)
            activeDiagnosis = card
            activeDiagnosisTaskTitle = title
            return false
        }
        state.enqueueTask(
            url: url,
            title: title,
            site: site,
            mode: mode,
            replayArguments: arguments,
            destinationLabel: destinationLabel,
            scopeSummary: scopeSummary,
            proxyOverride: proxyOverride ?? state.settings.proxyOverride,
            otherFolder: otherFolder.isEmpty ? options.otherFolder : otherFolder,
            thumbnailURL: thumbnailURL
        )
        activeDiagnosis = nil
        cloudError = nil
        cloudDiagnosis = nil
        statusBanner = nil
        startQueuedTasks(executable: executable)
        return true
    }

    /// Runs waiting tasks while there is room. Called whenever a task is added or ends.
    private func startQueuedTasks(executable: URL? = nil) {
        for task in state.startQueuedTasks() {
            Task { [weak self] in
                await self?.run(task, executable: executable)
                self?.startQueuedTasks()
            }
        }
    }

    private func run(_ task: DownloadTaskItem, executable: URL?) async {
        var binary = executable
        if binary == nil {
            let override = state.settings.cliPathOverride
            binary = await Task.detached { CLIRunner.resolveBinary(overridePath: override) }.value
        }
        func isCancelled() -> Bool { state.tasks.first { $0.id == task.id }?.status == .cancelled }
        guard !isCancelled() else { return }
        guard let binary else {
            state.failTask(taskID: task.id, error: "linkget not found", diagnosisCode: "missing_dependency_tool")
            return
        }
        do {
            let result = try await runner.run(
                executable: binary,
                arguments: task.replayArguments,
                taskID: task.id,
                proxyOverride: task.proxyOverride,
                otherFolder: task.otherFolder
            ) { [weak self] line in
                if let update = JSONParsers.parseProgressLine(line) {
                    Task { @MainActor [weak self] in
                        self?.state.applyProgress(taskID: task.id, update: update)
                    }
                }
            }
            guard !isCancelled() else { return }
            if result.exitCode == 0 {
                let title = task.title == task.url ? JSONParsers.completedTitle(result.stdout) : nil
                state.completeTask(taskID: task.id, outputPath: JSONParsers.completedFilePath(result.stdout), title: title,
                                   folder: JSONParsers.completedFolder(result.stdout))
                // The next one need not wait for the library to reload.
                startQueuedTasks()
                Notifier.notify(
                    title: "LinkGet",
                    body: title ?? task.title,
                    enabled: state.settings.notificationsEnabled,
                    playSound: state.settings.completionSoundEnabled,
                    soundName: state.settings.soundName
                )
                await refreshHistory()
            } else {
                let message = result.failureMessage("Exited with code \(result.exitCode)")
                let card = ErrorDiagnoser.diagnose(rawError: message, url: task.url, lang: lang)
                state.failTask(taskID: task.id, error: message, diagnosisCode: card.code)
                if !quickSaveIDs.contains(task.id) { handlePotentialSessionExpiry(rawError: message, url: task.url) }
            }
        } catch is CancellationError {
            return
        } catch {
            guard !isCancelled() else { return }
            let card = ErrorDiagnoser.diagnose(rawError: error.localizedDescription, url: task.url, lang: lang)
            state.failTask(taskID: task.id, error: error.localizedDescription, diagnosisCode: card.code)
        }
    }

    func toggleCloudFileSelection(_ file: CloudFileEntry) {
        selectedCloudFileIndices = CloudTreeResult.togglingSelection(file, in: selectedCloudFileIndices)
    }

    func selectAllCloudFiles() {
        selectedCloudFileIndices = cloudTree?.selectableIndices ?? []
    }

    /// Other links that wait for a choice of files come next.
    private func dropFinishedLink() {
        urlInput = inputLinks.count > 1 ? LinkDetector.inputText(for: Array(inputLinks.dropFirst())) : ""
    }

    func downloadSelectedCloudFiles() {
        guard let tree = cloudTree else { return }
        let validSelection = selectedCloudFileIndices.intersection(tree.selectableIndices)
        guard !validSelection.isEmpty else { return }
        let shareURL = tree.shareURL.isEmpty ? cloudInputURL.trimmingCharacters(in: .whitespacesAndNewlines) : tree.shareURL
        let selectSpec = ByteFormatting.compactIndexRange(validSelection)
        let folder = options.folderPath.isEmpty ? state.settings.defaultFolderPath : options.folderPath
        let effectivePasscode = cloudPasscode.isEmpty ? tree.passcode : cloudPasscode
        do {
            let args = try CommandBuilder.buildPanDownloadArguments(
                url: shareURL,
                passcode: effectivePasscode,
                select: selectSpec,
                explicitSelection: true,
                folderPath: folder
            )
            let queued = runDedicatedTransfer(
                url: shareURL,
                title: tree.saveTitle(for: validSelection, lang: lang),
                site: tree.provider,
                arguments: args,
                destinationLabel: folder.isEmpty ? "~/Downloads" : (folder as NSString).lastPathComponent,
                scopeSummary: lang.isChinese ? "网盘 \(validSelection.count) 项" : "\(validSelection.count) files"
            )
            if queued { dropFinishedLink() }
        } catch {
            cloudError = error.localizedDescription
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
                explicitSelection: true,
                folderPath: folder
            )
            let queued = runDedicatedTransfer(
                url: target,
                title: "\(torrent.name) (\(selectedTorrentIndices.count))",
                site: "BitTorrent",
                arguments: args,
                destinationLabel: folder.isEmpty ? "~/Downloads" : (folder as NSString).lastPathComponent,
                scopeSummary: lang.isChinese ? "种子 \(selectedTorrentIndices.count) 项" : "\(selectedTorrentIndices.count) files"
            )
            if queued { dropFinishedLink() }
        } catch {
            cloudError = error.localizedDescription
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
                arguments: args,
                destinationLabel: folder.isEmpty ? "~/Downloads" : (folder as NSString).lastPathComponent,
                scopeSummary: lang.isChinese ? "TG \(selectedTgIndices.count) 项" : "\(selectedTgIndices.count) items"
            )
        } catch {
            cloudError = error.localizedDescription
        }
    }

    // MARK: - Accounts, QR Login & Wizards

    func handlePotentialSessionExpiry(rawError: String, url: String) {
        let lower = "\(rawError) \(url)".lowercased()
        let looksExpired = lower.contains("authentication required")
            || lower.contains("session expired")
            || lower.contains("session invalid")
            || lower.contains("-32003")
            || lower.contains("login_expired")
            || lower.contains("hy_token")
            || lower.contains("bduss")
        guard looksExpired else { return }

        let matchedKey: String?
        if lower.contains("baidu") || lower.contains("pan.baidu.com") || lower.contains("bduss") {
            matchedKey = "baidu"
        } else if lower.contains("quark") || lower.contains("pan.quark.cn") {
            matchedKey = "quark"
        } else if lower.contains("123pan") || lower.contains("pan123") || lower.contains("123684") || lower.contains("123865") {
            matchedKey = "pan123"
        } else if lower.contains("pikpak") {
            matchedKey = "pikpak"
        } else if lower.contains("weixin") || lower.contains("yuanbao") || lower.contains("hy_token") {
            matchedKey = "weixin"
        } else if lower.contains("bilibili") || lower.contains("b23.tv") {
            matchedKey = "bilibili"
        } else {
            matchedKey = nil
        }

        if let key = matchedKey {
            updateAccount(
                key: key,
                state: .expired,
                label: lang.isChinese ? "登录态已失效，请重新登录" : "Session expired · Re-sign in"
            )
        }
        Task { [weak self] in
            await self?.refreshAccountsStatus(verify: false)
        }
    }

    func refreshAccountsStatus(verify: Bool = false) async {
        guard let executable = CLIRunner.resolveBinary(overridePath: state.settings.cliPathOverride) else { return }
        isBusy = true
        defer { isBusy = false }
        if let result = try? await runner.run(
            executable: executable,
            arguments: CommandBuilder.buildAuthStatusArguments(verify: verify),
            proxyOverride: state.settings.proxyOverride
        ),
           result.exitCode == 0,
           let detailMap = try? JSONParsers.parseAuthStatusDetailJSON(result.stdout) {
            if let gdriveSnap = detailMap["gdrive"] {
                gdriveClientConfigured = gdriveSnap.ready || gdriveSnap.clientConfigured
                if gdriveClientConfigured && gdriveJSONValid == nil {
                    gdriveJSONValid = true
                }
            }
            if let tgSnap = detailMap["telegram"] {
                telegramAPIConfigured = tgSnap.ready || tgSnap.apiConfigured
            }
            for idx in accounts.indices {
                let key = accounts[idx].key.lowercased()
                if accounts[idx].authKind == .noLoginNeeded {
                    accounts[idx].state = .connected
                    continue
                }
                if let snap = detailMap[key] {
                    if snap.ready {
                        accounts[idx].state = .connected
                        if accounts[idx].accountLabel == "登录态已失效，请重新登录" || accounts[idx].accountLabel == "Session expired · Re-sign in" {
                            accounts[idx].accountLabel = ""
                        }
                        if !snap.accountLabel.isEmpty { accounts[idx].accountLabel = snap.accountLabel }
                        if let verified = snap.verified { accounts[idx].check = verified ? .confirmed(Date()) : .unconfirmed }
                    } else if snap.state == "expired" || snap.state == "invalid" {
                        accounts[idx].state = .expired
                        accounts[idx].accountLabel = lang.isChinese ? "登录态已失效，请重新登录" : "Session expired · Re-sign in"
                    } else if key == "gdrive" && snap.clientConfigured {
                        accounts[idx].state = .needsSetup
                        accounts[idx].accountLabel = lang.isChinese ? "凭据已导入 · 待授权" : "JSON Ready · Sign In"
                    } else if key == "telegram" && snap.apiConfigured {
                        accounts[idx].state = .needsSetup
                        accounts[idx].accountLabel = lang.isChinese ? "API 已就绪 · 待扫码" : "API Ready · Scan QR"
                    } else {
                        accounts[idx].state = (accounts[idx].authKind == .telegramDual || accounts[idx].authKind == .gdriveWizard) ? .needsSetup : .disconnected
                        accounts[idx].accountLabel = ""
                    }
                }
            }
        }
    }

    func signIn(_ account: PlatformAccountStatus) {
        switch account.authKind {
        case .weixinZeroF12: signInWithBrowser(account.key)
        case .browserSignIn: signInWithBrowser(account.key, using: Self.ownBrowser)
        case .qrLogin: startQRLogin(for: account.key)
        case .accountSignIn: Task { await startPikPakAccountSignIn() }
        case .telegramDual:
            if telegramAPIConfigured { startQRLogin(for: "telegram") } else { activeSheet = .telegramWizard }
        case .gdriveWizard: activeSheet = .gdriveWizard
        case .noLoginNeeded: break
        }
    }

    /// The user's own browser for sign-ins, or nil if none of the supported ones is installed.
    static let ownBrowser = SignInBrowser.preferred(
        defaultBundleID: URL(string: "https://example.com").flatMap(NSWorkspace.shared.urlForApplication(toOpen:))
            .flatMap(Bundle.init(url:))?.bundleIdentifier,
        isInstalled: { NSWorkspace.shared.urlForApplication(withBundleIdentifier: $0.bundleID) != nil })

    /// Uses the login in `browser`, or opens a separate window when it is nil.
    func signInWithBrowser(_ key: String, using browser: SignInBrowser? = nil) {
        guard authActivityBanner == nil, browserSignInTask == nil else { return }
        browserSignInTask = Task {
            await runBrowserSignIn(key, using: browser)
            browserSignInTask = nil
        }
    }

    /// Hands the keyboard to the sign-in window. macOS does not bring forward an app started by a helper process.
    private func bringSignInWindowForward() async {
        for _ in 0..<60 {
            guard (try? await Task.sleep(nanoseconds: 250_000_000)) != nil else { return }
            guard let window = NSWorkspace.shared.runningApplications.first(where: { app in
                SignInBrowser.allCases.contains { $0.bundleID == app.bundleIdentifier }
                    && RunningProcess.arguments(of: app.processIdentifier).contains { $0.hasPrefix("--user-data-dir=") && $0.contains("/Application Support/linkget/browser-profile/") }
            }), window.isFinishedLaunching else { continue }
            // Once the user has moved to another app, leave it in front.
            if window.isActive || !NSApp.isActive { return }
            if #available(macOS 14, *) {
                NSApp.yieldActivation(to: window)
                window.activate(from: .current)
            } else {
                window.activate(options: .activateIgnoringOtherApps)
            }
        }
    }

    func cancelBrowserSignIn() { browserSignInTask?.cancel() }

    private func runBrowserSignIn(_ key: String, using browser: SignInBrowser?) async {
        let weixin = key == "weixin"
        let name = accounts.first { $0.key == key }?.displayName(lang: lang) ?? key
        guard let executable = CLIRunner.resolveBinary(overridePath: state.settings.cliPathOverride) else {
            activeDiagnosis = ErrorDiagnoser.card(for: "missing_dependency_tool", lang: lang)
            return
        }
        isBusy = true
        authActivityBanner = browser.map {
            tr("正在读取 \($0.name) 里的 \(name) 登录。macOS 要密码时，输入开机密码再点「允许」…",
               "Reading the \(name) login from \($0.name). If macOS asks, enter your Mac password and click Allow…")
        } ?? (weixin
            ? tr("请在打开的窗口里用微信扫码。没看到二维码就点右上角「登录」，登录成功后窗口会自动关闭…",
                 "Scan the QR code with WeChat in the window that opens. No QR code? Click Log In at the top right. The window closes on its own after you sign in…")
            : tr("请在打开的窗口里登录 \(name)，成功后窗口会自动关闭…",
                 "Sign in to \(name) in the window that opens. It closes on its own after you sign in…"))
        let forward = browser == nil ? Task { await bringSignInWindowForward() } : nil
        defer {
            forward?.cancel()
            isBusy = false
            authActivityBanner = nil
        }
        do {
            let result = try await runner.run(
                executable: executable,
                arguments: CommandBuilder.buildBrowserLoginArguments(platform: key, browser: browser),
                proxyOverride: weixin ? "" : state.settings.proxyOverride,
                // Lets the CLI close its window and delete the cookies it was checking.
                interruptOnCancel: true,
                onLine: { [weak self] line in
                    guard let browser, line.contains("\"sign_in_page_opened\"") else { return }
                    Task { @MainActor in
                        guard let self, self.authActivityBanner != nil else { return }
                        self.authActivityBanner = self.tr(
                            "\(browser.name) 里还没有登录 \(name)。请在刚打开的网页里登录，登录后这里会自动完成…",
                            "\(browser.name) is not signed in to \(name). Sign in on the page that just opened, and LinkGet will continue on its own…")
                    }
                }
            )
            await refreshAccountsStatus()
            switch JSONParsers.browserSignInOutcome(result.stdout, exitCode: result.exitCode) {
            case .connected:
                updateAccount(key: key, state: .connected)
                statusBanner = t(.accountConnected)
                retryPendingTask(for: key)
            case .notCompleted:
                statusBanner = weixin
                    ? tr("没有完成微信扫码，视频号未登录", "Not signed in: the WeChat scan was not completed")
                    : tr("没有完成登录，\(name) 未登录", "Not signed in to \(name): the sign-in was not completed")
            case .unconfirmed:
                statusBanner = lang.isChinese ? "暂时无法确认登录状态，请检查网络后重试" : "Could not confirm the sign-in. Check your network and try again"
            case .unavailable:
                statusBanner = browser.map {
                    tr("没能读取 \($0.name) 里的登录。请重试并点「允许」，或改用单独窗口登录",
                       "Could not read the login from \($0.name). Try again and click Allow, or sign in in a separate window")
                } ?? tr("没能保存 \(name) 的登录，请重试", "Could not save the \(name) sign-in. Try again")
            case .failed(let message):
                activeDiagnosis = ErrorDiagnoser.diagnose(rawError: message.isEmpty ? result.stderr : message, url: weixin ? "https://yuanbao.tencent.com" : "", lang: lang)
            }
        } catch is CancellationError {
            statusBanner = tr("已取消登录", "Sign-in cancelled")
        } catch {
            statusBanner = LinkDetector.redactSensitive(error.localizedDescription)
        }
    }

    func startPikPakAccountSignIn() async {
        guard authActivityBanner == nil else { return }
        guard let executable = CLIRunner.resolveBinary(overridePath: state.settings.cliPathOverride) else {
            activeDiagnosis = ErrorDiagnoser.card(for: "missing_dependency_tool", lang: lang)
            return
        }
        isBusy = true
        authActivityBanner = lang.isChinese
            ? "请在弹出的页面登录 PikPak，然后返回 LinkGet…"
            : "Opening PikPak account sign-in; complete authorization and return to LinkGet…"
        defer {
            isBusy = false
            authActivityBanner = nil
        }
        do {
            let result = try await runner.run(
                executable: executable,
                arguments: CommandBuilder.buildPikPakAccountLoginArguments(),
                proxyOverride: state.settings.proxyOverride
            )
            if result.exitCode == 0 {
                await refreshAccountsStatus()
                statusBanner = t(.accountConnected)
                retryPendingTask(for: "pikpak")
            } else {
                activeDiagnosis = ErrorDiagnoser.diagnose(rawError: result.failureMessage(""), url: "https://mypikpak.com", lang: lang)
            }
        } catch {
            statusBanner = LinkDetector.redactSensitive(error.localizedDescription)
        }
    }

    private func retryAfterSignIn(_ taskID: String?, _ account: String) {
        pendingAuthRetry = taskID.map { ($0, account) }
    }

    private func retryPendingTask(for account: String) {
        guard let pending = pendingAuthRetry, pending.account == account else { return }
        pendingAuthRetry = nil
        if let failedTask = state.tasks.first(where: { $0.id == pending.taskID && $0.status == .failed }) {
            retryTask(failedTask)
        }
    }

    func startQRLogin(for platformKey: String) {
        // Never offer fake QR for non-QR platforms (PikPak uses account sign-in; Mega needs no sign-in)
        if let account = accounts.first(where: { $0.key == platformKey }) {
            if account.authKind == .noLoginNeeded { return }
            if account.authKind == .accountSignIn {
                Task { await startPikPakAccountSignIn() }
                return
            }
        }

        cancelActiveQRProcess()
        qrRequestID &+= 1
        let requestID = qrRequestID
        let qrTaskID = "qr-login-\(requestID)"
        activeQRTaskID = qrTaskID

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
                errorMessage: lang.isChinese ? "下载组件未就绪，请先前往「设置」检查环境。" : "Downloader not ready. Open Settings to check your environment."
            )
            return
        }

        qrTask = Task { [weak self] in
            guard let self else { return }
            let streamArgs: [String]
            do {
                if platformKey == "bilibili" {
                    streamArgs = try CommandBuilder.buildBilibiliQRLoginArguments(stream: true)
                } else if platformKey == "telegram" {
                    streamArgs = CommandBuilder.buildTelegramLoginQRArguments(stream: true)
                } else {
                    streamArgs = try CommandBuilder.buildPanLoginQRArguments(provider: platformKey, stream: true)
                }
            } catch {
                guard requestID == self.qrRequestID, !Task.isCancelled else { return }
                self.failQRSession(
                    platformKey: platformKey,
                    platformTitle: title,
                    message: self.lang.isChinese ? "暂不支持该平台的扫码登录" : "QR sign-in is not available for this platform."
                )
                return
            }

            let (lineStream, lineContinuation) = AsyncStream<String>.makeStream()
            self.qrLineContinuation = lineContinuation
            let runner = self.runner
            let proxyOverride = self.state.settings.proxyOverride
            let procTask = Task<CLIExecutionResult, Error> {
                defer { lineContinuation.finish() }
                return try await runner.runStreaming(
                    executable: executable,
                    arguments: streamArgs,
                    taskID: qrTaskID,
                    proxyOverride: proxyOverride
                ) { line in
                    lineContinuation.yield(line)
                }
            }

            defer {
                runner.cancel(taskID: qrTaskID)
                procTask.cancel()
                lineContinuation.finish()
                if self.activeQRTaskID == qrTaskID {
                    self.activeQRTaskID = nil
                }
                self.qrLineContinuation = nil
            }

            for await line in lineStream {
                guard requestID == self.qrRequestID, !Task.isCancelled else { return }
                await self.handleQRStreamLine(
                    line,
                    platformKey: platformKey,
                    platformTitle: title,
                    requestID: requestID
                )
            }

            do {
                let res = try await procTask.value
                guard requestID == self.qrRequestID, !Task.isCancelled else { return }

                // If process exited without reaching confirmed/expired/failed, immediately mark failed (NEVER leave a fake countdown!)
                let currentPhase = self.qrSession?.phase
                if currentPhase != .confirmed && currentPhase != .expired && currentPhase != .failed {
                    let rawErr = res.stderr.trimmingCharacters(in: .whitespacesAndNewlines)
                    let fallback = self.lang.isChinese
                        ? "登录流程已中断，请点击重试重新获取二维码。"
                        : "QR sign-in ended before confirmation. Click Retry for a fresh code."
                    let cleanErr: String
                    if rawErr.contains("usage: linkget") || rawErr.contains("unrecognized arguments") {
                        cleanErr = self.lang.isChinese
                            ? "检测到旧版 LinkGet 命令行引擎，请前往「设置」检查路径或更新后重试。"
                            : "Detected an older LinkGet CLI binary. Update LinkGet or check its path in Settings."
                    } else {
                        cleanErr = rawErr.isEmpty ? fallback : LinkDetector.redactSensitive(rawErr)
                    }
                    self.failQRSession(platformKey: platformKey, platformTitle: title, message: cleanErr)
                }
            } catch is CancellationError {
                return
            } catch {
                guard requestID == self.qrRequestID, !Task.isCancelled else { return }
                self.failQRSession(
                    platformKey: platformKey,
                    platformTitle: title,
                    message: LinkDetector.redactSensitive(error.localizedDescription)
                )
            }
        }
    }

    private func humanizeQRError(_ raw: String, platformTitle: String) -> String {
        let trimmed = LinkDetector.redactSensitive(raw).trimmingCharacters(in: .whitespacesAndNewlines)
        let lower = trimmed.lowercased()
        if trimmed.isEmpty {
            return lang.isChinese
                ? "获取二维码失败，请稍后重试。"
                : "Failed to load QR code. Please retry."
        }
        if lower.contains("usage: linkget") || lower.contains("unrecognized arguments") {
            return lang.isChinese
                ? "检测到旧版 LinkGet 命令行引擎，请前往「设置」检查路径后重试。"
                : "Detected an older LinkGet CLI binary. Check its path in Settings and retry."
        }
        if let range = trimmed.range(of: "sign-in rejected (code=") {
            let code = trimmed[range.upperBound...].prefix { $0.isNumber || $0 == "-" }
            return lang.isChinese
                ? "\(platformTitle)没有通过这次扫码（代码 \(code)）。请点重试，用新的二维码再扫一次。"
                : "\(platformTitle) did not accept this scan (code \(code)). Click Retry and scan the new code."
        }
        if lower.contains("context deadline exceeded")
            || lower.contains("timed out")
            || lower.contains("timeout")
            || lower.contains("request failed")
            || lower.contains("connection refused")
            || lower.contains("no such host")
            || lower.contains("eof") {
            return lang.isChinese
                ? "连接\(platformTitle)登录服务超时，请检查网络或「设置」中的代理后点击重试。"
                : "Timed out reaching \(platformTitle). Check your network or Proxy in Settings and retry."
        }
        if lower.contains("429") || lower.contains("too many") || lower.contains("rate limit") || lower.contains("flood") {
            return lang.isChinese
                ? "请求过于频繁，请稍等片刻后点击重试。"
                : "Too many requests. Wait a moment and retry."
        }
        if lower.contains("json-rpc error") {
            return lang.isChinese
                ? "连接\(platformTitle)失败，请检查网络或代理设置后重试。"
                : "Could not reach \(platformTitle). Check your network or proxy settings and retry."
        }
        return trimmed
    }

    private func failQRSession(platformKey: String, platformTitle: String, message: String) {
        qrCountdownTimer?.invalidate()
        qrCountdownTimer = nil
        qrSession = QRLoginSessionState(
            platformKey: platformKey,
            platformTitle: platformTitle,
            qrPayloadURL: "",
            qrIsImage: false,
            phase: .failed,
            remainingSeconds: 0,
            errorMessage: humanizeQRError(message, platformTitle: platformTitle)
        )
    }

    private func handleQRStreamLine(
        _ line: String,
        platformKey: String,
        platformTitle: String,
        requestID: UInt64
    ) async {
        guard requestID == qrRequestID, !Task.isCancelled else { return }
        guard let event = JSONParsers.parseQRStreamLine(line) else { return }

        switch event {
        case .qr(let qrURL, let qrIsImage, let sessionID, let expiresIn, let userCode):
            let session = QRLoginSessionState(
                platformKey: platformKey,
                platformTitle: platformTitle,
                qrPayloadURL: qrURL,
                qrIsImage: qrIsImage,
                sessionID: sessionID,
                userCode: userCode,
                phase: .waiting,
                remainingSeconds: expiresIn
            )
            if session.hasValidPayload {
                qrSession = session
                startQRCountdown()
            } else {
                failQRSession(
                    platformKey: platformKey,
                    platformTitle: platformTitle,
                    message: lang.isChinese ? "未能获取到有效的登录二维码，请稍后重试。" : "Could not fetch a valid QR code. Please retry."
                )
            }

        case .status(let phase, let accountLabel, let message):
            let base = qrSession ?? QRLoginSessionState(
                platformKey: platformKey,
                platformTitle: platformTitle,
                qrPayloadURL: ""
            )
            var updated = base
            updated.phase = phase
            if !accountLabel.isEmpty {
                updated.accountLabel = accountLabel
            }
            if phase == .failed {
                updated.errorMessage = message.isEmpty
                    ? (lang.isChinese ? "扫码授权失败，请重试。" : "QR authorization failed. Please retry.")
                    : message
            }
            qrSession = updated

            switch phase {
            case .confirmed:
                qrCountdownTimer?.invalidate()
                qrCountdownTimer = nil
                updateAccount(key: platformKey, state: .connected, label: accountLabel)
                await refreshAccountsStatus()
                retryPendingTask(for: platformKey)
            case .expired, .failed:
                qrCountdownTimer?.invalidate()
                qrCountdownTimer = nil
            case .loading, .waiting, .scanned:
                break
            }

        case .error(let message):
            let cleanErr = message.isEmpty
                ? (lang.isChinese ? "获取二维码失败，请稍后重试。" : "Failed to load QR code. Please retry.")
                : message
            failQRSession(platformKey: platformKey, platformTitle: platformTitle, message: cleanErr)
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

    private func cancelActiveQRProcess() {
        if let taskID = activeQRTaskID {
            runner.cancel(taskID: taskID)
            activeQRTaskID = nil
        }
        qrLineContinuation?.finish()
        qrLineContinuation = nil
        qrTask?.cancel()
        qrTask = nil
        qrCountdownTimer?.invalidate()
        qrCountdownTimer = nil
    }

    func dismissActiveSheet() {
        cancelActiveQRProcess()
        cancelGDriveBrowserAuth()
        qrRequestID &+= 1
        activeSheet = nil
    }

    func disconnectAccount(key: String) {
        if isHeadlessCapture {
            if let idx = accounts.firstIndex(where: { $0.key == key }) {
                let nextState: AccountConnectionState = (accounts[idx].authKind == .telegramDual || accounts[idx].authKind == .gdriveWizard) ? .needsSetup : .disconnected
                accounts[idx].state = nextState
                accounts[idx].accountLabel = ""
            }
            return
        }

        Task { [weak self] in
            guard let self else { return }
            guard let executable = CLIRunner.resolveBinary(overridePath: self.state.settings.cliPathOverride) else {
                self.activeDiagnosis = ErrorDiagnoser.card(for: "missing_dependency_tool", lang: self.lang)
                return
            }
            guard let logoutArgs = try? CommandBuilder.buildAuthLogoutArguments(platform: key) else { return }
            self.isBusy = true
            defer { self.isBusy = false }
            do {
                var result = try await self.runner.run(executable: executable, arguments: logoutArgs)
                if result.exitCode != 0 && result.stderr.localizedCaseInsensitiveContains("use linkget auth") {
                    result = try await self.runner.run(executable: executable, arguments: ["logout", key, "--json"])
                }
                if result.exitCode == 0 {
                    if let idx = self.accounts.firstIndex(where: { $0.key == key }) {
                        let nextState: AccountConnectionState = (self.accounts[idx].authKind == .telegramDual || self.accounts[idx].authKind == .gdriveWizard) ? .needsSetup : .disconnected
                        self.accounts[idx].state = nextState
                        self.accounts[idx].accountLabel = ""
                    }
                    await self.refreshAccountsStatus()
                } else {
                    self.statusBanner = LinkDetector.redactSensitive(result.failureMessage("Sign out failed"))
                }
            } catch {
                self.statusBanner = LinkDetector.redactSensitive(error.localizedDescription)
            }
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
                    telegramAPIConfigured = true
                    updateAccount(
                        key: "telegram",
                        state: .needsSetup,
                        label: lang.isChinese ? "API 已就绪 · 待扫码" : "API Ready · Scan QR"
                    )
                    // Seamlessly transition from Step 1 (API credentials) into Step 2 (Telegram QR login)
                    startQRLogin(for: "telegram")
                } else {
                    tgWizardError = LinkDetector.redactSensitive(result.failureMessage("Failed to save Telegram API credentials."))
                }
            } else {
                tgWizardError = lang.isChinese ? "未检测到 LinkGet 下载引擎，请先前往「设置」检查环境。" : "LinkGet CLI engine not found. Check Settings first."
            }
        } catch {
            tgWizardError = error.localizedDescription
        }
    }

    func scanDownloadsForGDriveClientJSON() {
        guard !isHeadlessCapture else { return }
        let downloads = FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent("Downloads")
        guard let urls = try? FileManager.default.contentsOfDirectory(
            at: downloads,
            includingPropertiesForKeys: [.contentModificationDateKey],
            options: [.skipsHiddenFiles]
        ) else {
            gdriveDetectedDownloadsFile = nil
            return
        }
        let matching = urls
            .filter { $0.pathExtension.lowercased() == "json" && $0.lastPathComponent.lowercased().contains("client_secret") }
            .sorted { a, b in
                let da = (try? a.resourceValues(forKeys: [.contentModificationDateKey]).contentModificationDate) ?? .distantPast
                let db = (try? b.resourceValues(forKeys: [.contentModificationDateKey]).contentModificationDate) ?? .distantPast
                return da > db
            }
        for candidate in matching {
            if let data = try? Data(contentsOf: candidate), CommandBuilder.validateGDriveClientJSON(data) {
                gdriveDetectedDownloadsFile = candidate
                return
            }
        }
        gdriveDetectedDownloadsFile = nil
    }

    func validateAndLoadGDriveJSON(url: URL) {
        gdriveClientPath = url.path
        gdriveAuthError = nil
        if let data = try? Data(contentsOf: url) {
            let valid = CommandBuilder.validateGDriveClientJSON(data)
            gdriveJSONValid = valid
            if valid {
                Task { await persistGDriveClientSecret(path: url.path) }
            }
        } else {
            gdriveJSONValid = false
        }
    }

    private func persistGDriveClientSecret(path: String) async {
        guard let executable = CLIRunner.resolveBinary(overridePath: state.settings.cliPathOverride),
              let setupArgs = try? CommandBuilder.buildGDriveSetupArguments(clientSecretPath: path) else {
            gdriveAuthError = lang.isChinese ? "未检测到 LinkGet 引擎，请先前往「设置」检查环境。" : "LinkGet CLI engine not found. Check Settings first."
            return
        }
        guard let setupRes = try? await runner.run(executable: executable, arguments: setupArgs),
              setupRes.exitCode == 0 else {
            gdriveAuthError = lang.isChinese ? "保存 JSON 凭据失败，请确认文件格式正确后重试。" : "Failed to save OAuth JSON. Verify the file and try again."
            return
        }
        gdriveClientConfigured = true
        gdriveJSONValid = true
        gdriveAuthError = nil
        updateAccount(
            key: "gdrive",
            state: .needsSetup,
            label: lang.isChinese ? "凭据已导入 · 待授权" : "JSON Ready · Sign In"
        )
    }

    func startGDriveBrowserAuth() {
        guard !isHeadlessCapture else { return }
        guard let executable = CLIRunner.resolveBinary(overridePath: state.settings.cliPathOverride) else {
            gdriveAuthError = lang.isChinese ? "未检测到 LinkGet 引擎，请先前往「设置」检查环境。" : "LinkGet CLI engine not found."
            return
        }
        cancelGDriveBrowserAuth()
        let taskID = "gdrive-auth-\(UUID().uuidString)"
        activeGDriveAuthTaskID = taskID
        gdriveAuthInProgress = true
        gdriveAuthError = nil

        gdriveAuthTask = Task { [weak self] in
            guard let self else { return }
            defer {
                if self.activeGDriveAuthTaskID == taskID {
                    self.activeGDriveAuthTaskID = nil
                    self.gdriveAuthInProgress = false
                }
            }
            do {
                let loginRes = try await self.runner.run(
                    executable: executable,
                    arguments: CommandBuilder.buildGDriveLoginArguments(),
                    taskID: taskID,
                    proxyOverride: self.state.settings.proxyOverride
                )
                guard !Task.isCancelled else { return }
                let authenticated: Bool = {
                    guard loginRes.exitCode == 0,
                          let dict = try? JSONSerialization.jsonObject(with: loginRes.stdout) as? [String: Any] else {
                        return false
                    }
                    return (dict["authenticated"] as? Bool) ?? (dict["ok"] as? Bool) ?? false
                }()
                if authenticated {
                    self.gdriveClientConfigured = true
                    self.gdriveAuthError = nil
                    self.updateAccount(key: "gdrive", state: .connected, label: "Google Drive")
                    await self.refreshAccountsStatus()
                    self.retryPendingTask(for: "gdrive")
                } else {
                    let combined = "\(String(data: loginRes.stdout, encoding: .utf8) ?? "") \(loginRes.stderr)"
                    if combined.localizedCaseInsensitiveContains("access_denied") {
                        self.gdriveAuthError = self.lang.isChinese
                            ? "Google 拒绝了授权：请点击上方「② 添加测试用户」，将你的 Gmail 加入测试用户列表后再点授权。"
                            : "Google denied access: open Step ② above, add your Gmail under Test Users, then try again."
                    } else if combined.localizedCaseInsensitiveContains("timeout") || combined.localizedCaseInsensitiveContains("timed out") {
                        self.gdriveAuthError = self.lang.isChinese
                            ? "等待浏览器授权超时，请重新点击下方按钮在浏览器中点「允许」。"
                            : "Timed out waiting for browser approval. Click Sign in with Google again."
                    } else {
                        self.gdriveAuthError = self.lang.isChinese
                            ? "授权未完成，请确认代理可用并在浏览器点击「允许」后重试。"
                            : "Authorization did not complete. Check proxy/browser approval and try again."
                    }
                }
            } catch is CancellationError {
                return
            } catch {
                guard !Task.isCancelled else { return }
                self.gdriveAuthError = LinkDetector.redactSensitive(error.localizedDescription)
            }
        }
    }

    func cancelGDriveBrowserAuth() {
        if let taskID = activeGDriveAuthTaskID {
            runner.cancel(taskID: taskID)
            activeGDriveAuthTaskID = nil
        }
        gdriveAuthTask?.cancel()
        gdriveAuthTask = nil
        gdriveAuthInProgress = false
    }

    func updateAccount(key: String, state newState: AccountConnectionState, label: String = "") {
        if let idx = accounts.firstIndex(where: { $0.key == key }) {
            accounts[idx].state = newState
            accounts[idx].check = newState == .connected ? .confirmed(Date()) : nil
            if !label.isEmpty {
                accounts[idx].accountLabel = label
            }
        }
    }

    // MARK: - Queue, Library, Doctor, MCP, Clipboard

    func cancelTask(_ task: DownloadTaskItem) {
        let running = state.tasks.first { $0.id == task.id }?.status == .running
        state.cancelTask(taskID: task.id)
        if running { runner.cancel(taskID: task.id) }
        startQueuedTasks()
    }

    /// Removes one failed task, or every finished one, with the explanation that belongs to it.
    func dismissTasks(_ task: DownloadTaskItem? = nil) {
        if let task { state.removeTask(taskID: task.id) } else { state.clearFinishedTasks() }
        activeDiagnosis = nil
    }

    func explainFailure(of task: DownloadTaskItem, card: DiagnosisCard) {
        activeDiagnosis = card
        activeDiagnosisTaskTitle = task.title
        activeDiagnosisTaskID = task.id
    }

    func retryTask(_ task: DownloadTaskItem) {
        if !task.replayArguments.isEmpty {
            let queued = runDedicatedTransfer(
                url: task.url,
                title: task.title,
                site: task.site,
                mode: task.mode,
                arguments: task.replayArguments,
                destinationLabel: task.destinationLabel,
                scopeSummary: task.scopeSummary,
                proxyOverride: task.proxyOverride,
                otherFolder: task.otherFolder,
                thumbnailURL: task.thumbnailURL
            )
            if queued { state.removeTask(taskID: task.id) }
            return
        }
        urlInput = task.url
        options.mode = task.mode
        startQuickSave(overrideMode: task.mode)
    }

    func revealInFinder(path: String?) {
        guard let path, !path.isEmpty else { return }
        Task {
            if let file = await Task.detached(operation: { existingFile(path) }).value {
                NSWorkspace.shared.activateFileViewerSelecting([file])
            }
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

    func copyAgentPrompt() {
        copyToClipboard(MCPToolCatalog.setupPrompt(binaryPath: resolvedCLIPath ?? "linkget", lang: lang))
        agentPromptCopied = true
        Task { [weak self] in
            try? await Task.sleep(nanoseconds: 1_500_000_000)
            self?.agentPromptCopied = false
        }
    }

    @discardableResult
    func chooseDestinationFolder() -> Bool {
        let panel = NSOpenPanel()
        panel.canChooseDirectories = true
        panel.canChooseFiles = false
        panel.allowsMultipleSelection = false
        if panel.runModal() == .OK, let url = panel.url {
            options.folderPath = url.path
            state.settings.defaultFolderPath = url.path
            saveSettings()
            return true
        }
        return false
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

    func refreshHistory(search: Bool = false) async {
        guard !isHeadlessCapture else { return }
        guard let executable = CLIRunner.resolveBinary(overridePath: state.settings.cliPathOverride) else { return }
        do {
            historyRequestID &+= 1
            let request = historyRequestID
            let query = search ? libraryQuery : ""
            let args = try CommandBuilder.buildHistoryArguments(
                query: query,
                limit: 80
            )
            let result = try await runner.run(executable: executable, arguments: args)
            if result.exitCode == 0 {
                let entries = try await Task.detached { try JSONParsers.parseHistoryJSON(result.stdout) }.value
                guard request == historyRequestID else { return }
                if query.isEmpty {
                    state.replaceHistory(entries)
                } else if query == libraryQuery {
                    searchResults = entries
                }
                selectedHistoryID = selectedHistoryEntry?.id
            }
        } catch {
            // Retain existing local list on transient errors
        }
    }

    func runDoctor() async {
        doctorRequestID &+= 1
        let reqID = doctorRequestID
        refreshCLIResolution()
        doctorLoadState = .checking
        guard let executable = CLIRunner.resolveBinary(overridePath: state.settings.cliPathOverride) else {
            guard reqID == doctorRequestID else { return }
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
            guard reqID == doctorRequestID else { return }
            // Always parse structured stdout JSON first — `linkget doctor --json` exits 1 when any tool is missing!
            if !result.stdout.isEmpty,
               let parsed = try? JSONParsers.parseDoctorJSON(result.stdout) {
                doctorStatus = parsed
                doctorLoadState = (result.exitCode == 0 && parsed.healthy) ? .ready : .failed
            } else {
                let rawErr = result.stderr.trimmingCharacters(in: .whitespacesAndNewlines)
                let fallbackMsg = rawErr.isEmpty ? "Exited with code \(result.exitCode)" : LinkDetector.redactSensitive(rawErr)
                doctorStatus = DoctorStatus(
                    healthy: false,
                    version: "",
                    checks: [DoctorCheck(name: "doctor", ok: false, detail: fallbackMsg)]
                )
                doctorLoadState = .failed
            }
        } catch is CancellationError {
            return
        } catch {
            guard reqID == doctorRequestID else { return }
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

    // MARK: - Cloud Sync & Version Updates

    func scheduleAutoSync() {
        guard !isHeadlessCapture, cloudSyncStatus?.enabled == true else { return }
        autoSyncTask?.cancel()
        autoSyncTask = Task { [weak self] in
            do { try await Task.sleep(for: .seconds(2.5)) } catch { return }
            await self?.syncNow(silent: true)
        }
    }

    func refreshCloudSyncStatus(autoSyncIfEnabled: Bool = false) async {
        guard !isHeadlessCapture else { return }
        guard let executable = CLIRunner.resolveBinary(overridePath: state.settings.cliPathOverride) else { return }
        do {
            let result = try await runner.run(executable: executable, arguments: CommandBuilder.buildSyncStatusArguments())
            if result.exitCode == 0, let parsed = try? JSONParsers.parseCloudSyncStatusJSON(result.stdout) {
                cloudSyncStatus = parsed
                if autoSyncIfEnabled && parsed.enabled {
                    await syncNow(silent: true)
                }
            }
        } catch {
            // Keep existing status on transient CLI failures
        }
    }

    func toggleCloudSync(_ enabled: Bool) {
        guard !isHeadlessCapture, !isSyncing else { return }
        isSyncing = true
        syncStatusMessage = nil
        Task { [weak self] in
            guard let self else { return }
            defer { self.isSyncing = false }
            guard let executable = CLIRunner.resolveBinary(overridePath: self.state.settings.cliPathOverride) else { return }
            let args = enabled
                ? CommandBuilder.buildSyncEnableArguments(
                    syncLibrary: self.cloudSyncStatus?.syncLibrary ?? true,
                    syncPreferences: self.cloudSyncStatus?.syncPreferences ?? true,
                    syncAccounts: self.cloudSyncStatus?.syncAccounts ?? true
                )
                : CommandBuilder.buildSyncDisableArguments()
            do {
                let result = try await self.runner.run(executable: executable, arguments: args)
                if result.exitCode == 0 {
                    if let parsed = try? JSONParsers.parseCloudSyncStatusJSON(result.stdout) {
                        self.cloudSyncStatus = parsed
                    } else {
                        await self.refreshCloudSyncStatus()
                    }
                    if enabled {
                        self.reloadSyncedSettingsFromDisk()
                        await self.refreshHistory()
                        await self.refreshAccountsStatus()
                        self.statusBanner = self.tr("已开启 iCloud 云同步", "iCloud Sync enabled")
                    } else {
                        self.statusBanner = self.tr("已关闭 iCloud 云同步", "iCloud Sync disabled")
                    }
                } else {
                    self.syncStatusMessage = result.failureMessage("Sync failed (\(result.exitCode))")
                }
            } catch {
                self.syncStatusMessage = LinkDetector.redactSensitive(error.localizedDescription)
            }
        }
    }

    func toggleSyncAccounts(_ enabled: Bool) {
        guard !isHeadlessCapture, !isSyncing else { return }
        isSyncing = true
        Task { [weak self] in
            guard let self else { return }
            defer { self.isSyncing = false }
            guard let executable = CLIRunner.resolveBinary(overridePath: self.state.settings.cliPathOverride) else { return }
            let args = CommandBuilder.buildSyncEnableArguments(
                syncLibrary: self.cloudSyncStatus?.syncLibrary ?? true,
                syncPreferences: self.cloudSyncStatus?.syncPreferences ?? true,
                syncAccounts: enabled
            )
            do {
                let result = try await self.runner.run(executable: executable, arguments: args)
                if result.exitCode == 0 {
                    await self.refreshCloudSyncStatus()
                    if enabled && self.cloudSyncStatus?.accountKeyConfigured == false {
                        self.openSyncPassphraseSheet()
                    }
                } else {
                    self.syncStatusMessage = result.failureMessage("Sync update failed")
                }
            } catch {
                self.syncStatusMessage = LinkDetector.redactSensitive(error.localizedDescription)
            }
        }
    }

    func syncNow(silent: Bool = false) async {
        guard !isHeadlessCapture, !isSyncing else { return }
        guard let executable = CLIRunner.resolveBinary(overridePath: state.settings.cliPathOverride) else { return }
        isSyncing = true
        if !silent { syncStatusMessage = nil }
        defer { isSyncing = false }
        do {
            let result = try await runner.run(executable: executable, arguments: CommandBuilder.buildSyncNowArguments())
            if result.exitCode == 0 {
                await refreshCloudSyncStatus()
                reloadSyncedSettingsFromDisk()
                await refreshHistory()
                if cloudSyncStatus?.accountKeyConfigured == true {
                    await refreshAccountsStatus()
                }
                if !silent {
                    statusBanner = tr("iCloud 云同步已完成", "iCloud Sync complete")
                }
            } else if !silent {
                syncStatusMessage = result.failureMessage("Sync failed (\(result.exitCode))")
            }
        } catch {
            if !silent {
                syncStatusMessage = LinkDetector.redactSensitive(error.localizedDescription)
            }
        }
    }

    private func reloadSyncedSettingsFromDisk() {
        let latest = SettingsStorage.load()
        if latest != state.settings {
            state.settings = latest
            options.destination = latest.defaultDestination
            options.folderPath = latest.defaultFolderPath
            options.subfolder = latest.defaultSubfolder
            options.quality = latest.defaultQuality
            options.proxy = latest.proxyOverride
            configureClipboardWatcher()
            configureGlobalHotkey()
        }
    }

    func openSyncPassphraseSheet() {
        syncPassphraseError = nil
        activeSheet = .syncPassphrase
    }

    func submitSyncPassphrase(_ passphrase: String) {
        guard !isHeadlessCapture else { return }
        let trimmed = passphrase.trimmingCharacters(in: .whitespacesAndNewlines)
        guard trimmed.count >= 6 else {
            syncPassphraseError = tr("同步口令至少需要 6 个字符。", "Passphrase must be at least 6 characters.")
            return
        }
        Task { [weak self] in
            guard let self else { return }
            guard let executable = CLIRunner.resolveBinary(overridePath: self.state.settings.cliPathOverride) else { return }
            self.isSavingPassphrase = true
            self.syncPassphraseError = nil
            defer { self.isSavingPassphrase = false }
            do {
                let result = try await self.runner.run(
                    executable: executable,
                    arguments: CommandBuilder.buildSyncPassphraseArguments(),
                    stdinText: passphrase + "\n"
                )
                if result.exitCode == 0 {
                    self.activeSheet = nil
                    await self.refreshCloudSyncStatus()
                    if self.cloudSyncStatus?.enabled == true {
                        await self.syncNow(silent: true)
                    }
                    self.statusBanner = self.tr("账号端到端同步密钥已存入钥匙串", "Encrypted sync key saved to Keychain")
                } else {
                    self.syncPassphraseError = result.failureMessage(
                        self.tr("口令不匹配或保存失败，请检查后重试。", "Passphrase mismatch or failed to save.")
                    )
                }
            } catch {
                self.syncPassphraseError = LinkDetector.redactSensitive(error.localizedDescription)
            }
        }
    }

    func checkForUpdates(silent: Bool = false) async {
        guard !isHeadlessCapture else { return }
        guard let executable = CLIRunner.resolveBinary(overridePath: state.settings.cliPathOverride) else { return }
        isCheckingUpdates = true
        if !silent { upgradeMessage = nil }
        defer { isCheckingUpdates = false }
        do {
            let result = try await runner.run(executable: executable, arguments: CommandBuilder.buildUpgradeCheckArguments())
            if result.exitCode == 0, let parsed = try? JSONParsers.parseUpgradeCheckJSON(result.stdout) {
                upgradeCheck = parsed
                if !silent {
                    if parsed.updateAvailable || parsed.appUpdateAvailable {
                        upgradeMessage = tr("发现新版本 v\(parsed.latestVersion)", "Update available: v\(parsed.latestVersion)")
                    } else if parsed.appVersionDrift {
                        upgradeMessage = tr("检测到 App 与 CLI 版本不一致，可一键对齐", "App and CLI versions differ; click Upgrade to align")
                    } else {
                        upgradeMessage = tr("当前已是最新版本 v\(parsed.currentCLI)", "Already up to date (v\(parsed.currentCLI))")
                    }
                }
            } else if !silent {
                upgradeMessage = result.failureMessage(tr("检查更新失败", "Update check failed"))
            }
        } catch {
            if !silent {
                upgradeMessage = LinkDetector.redactSensitive(error.localizedDescription)
            }
        }
    }

    func runUpgrade(appOnly: Bool = false) async {
        guard !isHeadlessCapture, !isUpgrading, !UpdateChecker.shared.sessionInProgress else { return }
        guard let executable = CLIRunner.resolveBinary(overridePath: state.settings.cliPathOverride) else { return }
        UpdateChecker.shared.upgradingCLI = true
        defer { UpdateChecker.shared.upgradingCLI = false }
        isUpgrading = true
        upgradeMessage = tr("正在同步升级 CLI 与 LinkGet.app…", "Upgrading CLI and LinkGet.app…")
        defer { isUpgrading = false }
        do {
            let result = try await runner.run(
                executable: executable,
                arguments: CommandBuilder.buildUpgradeRunArguments(appOnly: appOnly)
            )
            if result.exitCode == 0 {
                upgradeMessage = tr("升级完成", "Upgrade complete")
                statusBanner = tr("LinkGet 已更新到最新版本", "LinkGet upgraded to latest")
                await checkForUpdates(silent: true)
                await runDoctor()
            } else {
                upgradeMessage = result.failureMessage(tr("升级失败，请查看终端输出或重试", "Upgrade failed"))
            }
        } catch {
            upgradeMessage = LinkDetector.redactSensitive(error.localizedDescription)
        }
    }

    // MARK: - Command Palette Catalog

    func commandPaletteItems(matching query: String) -> [PaletteItem] {
        var items: [PaletteItem] = []

        items.append(PaletteItem(
            id: "nav-home", group: .paletteGroupNavigation, title: t(.navHome),
            subtitle: "", symbol: "tray.and.arrow.down", shortcut: "⌘F",
            action: { [weak self] in
                self?.openWorkspace(section: .inbox)
                self?.isCommandPaletteOpen = false
            }
        ))
        items.append(PaletteItem(
            id: "nav-settings", group: .paletteGroupNavigation, title: t(.navSettings),
            subtitle: "", symbol: "gearshape", shortcut: "⌘,",
            action: { [weak self] in
                self?.openWorkspace(section: .settings)
                self?.isCommandPaletteOpen = false
            }
        ))
        items.append(PaletteItem(
            id: "nav-mcp", group: .paletteGroupNavigation, title: tr("AI 工具", "AI Tools"),
            subtitle: "", symbol: "cpu", shortcut: nil,
            action: { [weak self] in
                self?.openSettings(.ai)
                self?.isCommandPaletteOpen = false
            }
        ))

        // Quick Actions
        items.append(PaletteItem(
            id: "act-qr",
            group: .paletteGroupActions,
            title: t(.paletteActionScanQR),
            subtitle: lang.isChinese ? "识别剪贴板图片中的链接" : "Decode link from clipboard image",
            symbol: "qrcode.viewfinder",
            shortcut: nil,
            action: { [weak self] in
                self?.openWorkspace(section: .inbox)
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
                self?.openSettings(.doctor)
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
                self?.openSettings(.doctor)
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
                    self?.openSettings(.help)
                    self?.isCommandPaletteOpen = false
                }
            ))
        }

        // Recent history (uncapped so every saved item is discoverable via ⌘K)
        for entry in state.history {
            items.append(PaletteItem(
                id: "hist-\(entry.id)",
                group: .paletteGroupHistory,
                title: entry.title,
                subtitle: [entry.site, entry.folder].filter { !$0.isEmpty }.map { LinkDetector.localizedSiteName($0, lang: lang) }.joined(separator: " · "),
                symbol: "clock.arrow.circlepath",
                shortcut: nil,
                action: { [weak self] in
                    self?.showInLibrary(entry)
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
        previewTask?.cancel()
        cancelPicker()
        runner.cancelAll()
        NSApplication.shared.terminate(nil)
    }

    // MARK: - Realistic Deterministic Sample Fixtures (Driven by Real CLI JSON Parsers)

    func seedPicker(_ picker: InboxPicker) {
        guard isHeadlessCapture else { return }
        isSeedingSample = true
        defer { isSeedingSample = false }
        state.clearPendingClipboard()
        state.clearFinishedTasks()
        switch picker {
        case .pan: urlInput = cloudInputURL
        case .torrent: urlInput = "magnet:?xt=urn:btih:" + (torrentResult?.infoHash ?? "")
        case .telegram: urlInput = tgTargetInput
        }
    }

    static func makeSample(lang: ResolvedLanguage, theme: AppThemeMode, articleFile: URL? = nil) -> AppModel {
        let model = AppModel(isHeadlessCapture: true)
        model.isSeedingSample = true
        defer { model.isSeedingSample = false }
        let zh = lang.isChinese
        model.state.settings.language = zh ? .zh : .en
        model.state.settings.theme = theme
        model.state.settings.hasCompletedOnboarding = true
        model.state.settings.launchAtLogin = true
        model.state.settings.proxyOverride = ""
        model.resolvedCLIPath = "/opt/homebrew/bin/linkget"
        model.cliLoadState = .ready
        model.doctorLoadState = .ready

        let samplePrimaryURL = zh
            ? "https://www.bilibili.com/video/BV1xx411c7mD/?p=2"
            : "https://youtu.be/LocalCraft2?list=PLcraft&index=2"
        let sampleSite = zh ? "Bilibili" : "YouTube"
        model.urlInput = samplePrimaryURL
        if zh {
            model.state.recordClipboardDetection([DetectedLink(
                url: "https://pan.baidu.com/s/1LinearDesignDemo?pwd=lg26",
                kind: .panShare,
                site: "Baidu Pan",
                passcode: "lg26"
            )])
        } else {
            model.state.recordClipboardDetection([DetectedLink(
                url: "https://x.com/systems_weekly/article/2026-local-first",
                kind: .socialMedia,
                site: "X"
            )])
        }

        // 1. Real Python `inspect --json` (nested `metadata`) + `list --json` fixtures
        let inspectTitle = zh
            ? "【4K HDR 杜比视界】本地优先桌面应用工程实战"
            : "[4K HDR Dolby] Local-First macOS App Engineering Deep Dive"
        let inspectAuthor = zh ? "工程手记实验室" : "Systems Craft Lab"
        let inspectFixture = """
        {
          "schema_version": "1",
          "ok": true,
          "url": "\(samplePrimaryURL)",
          "site": "\(sampleSite)",
          "kind": "video",
          "probe_status": "probed_metadata",
          "metadata": {
            "title": "\(inspectTitle)",
            "uploader": "\(inspectAuthor)",
            "duration": 1122,
            "formats": [
              {"format_id": "4k-hdr", "label": "4K UHD", "height": 2160, "fps": 60, "vcodec": "HEVC", "hdr": "Dolby", "filesize_bytes": 412800000, "recommended": true},
              {"format_id": "1080p60", "label": "1080p High", "height": 1080, "fps": 60, "vcodec": "H.264", "filesize_bytes": 168400000},
              {"format_id": "1080p-av1", "label": "1080p AV1", "height": 1080, "fps": 60, "vcodec": "AV1", "hdr": "HDR10", "filesize_bytes": 112900000},
              {"format_id": "audio-flac", "label": "Hi-Res FLAC", "vcodec": "FLAC", "filesize_bytes": 48200000},
              {"format_id": "720p60", "label": "720p60", "height": 720, "fps": 60, "vcodec": "H.264", "filesize_bytes": 84500000},
              {"format_id": "480p", "label": "480p", "height": 480, "fps": 30, "vcodec": "H.264", "filesize_bytes": 41200000}
            ]
          },
          "gallery": [
            {"index": 1, "label": "\(zh ? "封面原图" : "Cover Art")", "media_type": "photo", "dimensions": "3840×2160"},
            {"index": 2, "label": "\(zh ? "架构总览" : "Architecture")", "media_type": "photo", "dimensions": "2880×1800"},
            {"index": 3, "label": "\(zh ? "并发流程" : "Concurrency")", "media_type": "gif", "dimensions": "1280×720"},
            {"index": 4, "label": "\(zh ? "性能基准" : "Benchmarks")", "media_type": "photo", "dimensions": "3200×1800"},
            {"index": 5, "label": "\(zh ? "数据模型" : "Data Model")", "media_type": "photo", "dimensions": "2560×1440"},
            {"index": 6, "label": "\(zh ? "快捷键表" : "Shortcuts")", "media_type": "photo", "dimensions": "2400×1500"}
          ]
        }
        """.data(using: .utf8)!

        let listFixture = """
        {
          "schema_version": "1",
          "ok": true,
          "command": "list",
          "site": "\(sampleSite)",
          "kind": "collection",
          "title": "\(zh ? "macOS 桌面工程系列" : "macOS Desktop Engineering Series")",
          "url": "\(samplePrimaryURL)",
          "current_index": 2,
          "total_count": 4,
          "filtered_count": 4,
          "items": [
            {"index": 1, "title": "\(zh ? "01. 异步进程管理与取消信号处理" : "01. Async Subprocess Cancellation")", "duration_seconds": 860, "url": "\(zh ? "https://www.bilibili.com/video/BV1xx411c7mD/?p=1" : "https://www.youtube.com/watch?v=aqz-KE-bpKQ&index=1")"},
            {"index": 2, "title": "\(zh ? "02. 本地优先状态同步与持久化实践" : "02. Local-First State & Persistence")", "duration_seconds": 1122, "url": "\(samplePrimaryURL)"},
            {"index": 3, "title": "\(zh ? "03. 菜单栏双形态窗口与全局快捷键" : "03. Dual-Form Menu Bar & Hotkeys")", "duration_seconds": 1275, "url": "\(zh ? "https://www.bilibili.com/video/BV1xx411c7mD/?p=3" : "https://www.youtube.com/watch?v=aqz-KE-bpKQ&index=3")"},
            {"index": 4, "title": "\(zh ? "04. 钥匙串安全与二维码识别实战" : "04. Keychain Security & Vision QR")", "duration_seconds": 968, "url": "\(zh ? "https://www.bilibili.com/video/BV1xx411c7mD/?p=4" : "https://www.youtube.com/watch?v=aqz-KE-bpKQ&index=4")"}
          ]
        }
        """.data(using: .utf8)!

        if let parsedInspect = try? JSONParsers.parseInspectJSON(inspectFixture),
           let parsedList = try? JSONParsers.parseCollectionJSON(listFixture) {
            model.inspectSession.setURL(model.urlInput)
            let sampleReq = model.inspectSession.beginInspect()
            _ = model.inspectSession.applyInspectResult(parsedInspect, forURL: model.urlInput, requestID: sampleReq)
            _ = model.inspectSession.mergeCollection(parsedList, forURL: model.urlInput, requestID: sampleReq)
        }
        model.inspectorTab = .formats
        model.selectedFormatID = "4k-hdr"
        model.selectedGalleryIndices = [1, 2, 4, 5]
        model.selectedEpisodeIndices = [2, 3, 4]
        model.collectionAfterCurrent = true

        // Active & Completed Queue Tasks
        model.state.replaceTasks([
            DownloadTaskItem(
                id: "t-run-1",
                url: samplePrimaryURL,
                title: zh ? "02. 本地数据同步与持久化" : "02. Local State & Sync",
                site: sampleSite,
                mode: .video,
                status: .running,
                progress: 0.68,
                speedText: "18.4 MB/s",
                etaText: "00:09",
                sizeText: "280.7 / 412.8 MB",
                replayArguments: ["--as", "video", "--photos", "--quality", "4k-hdr", "--", samplePrimaryURL],
                destinationLabel: zh ? "照片" : "Photos",
                scopeSummary: "4K UHD"
            ),
            DownloadTaskItem(
                id: "t-fail-1",
                url: zh ? "https://weixin.qq.com/sph/AbCdEf987654" : "https://www.instagram.com/p/C9localFirstDemo/",
                title: zh ? "独立开发者访谈实录" : "Inside the Studio",
                site: zh ? "WeChat Channels" : "Instagram",
                mode: zh ? .video : .photo,
                status: .failed,
                progress: 0.0,
                errorMessage: zh ? "weixin hy_token missing" : "session login required",
                diagnosisCode: zh ? "weixin_hy_token_missing" : "generic_login_required_or_expired",
                replayArguments: ["--as", zh ? "video" : "photo", "--photos", "--", zh ? "https://weixin.qq.com/sph/AbCdEf987654" : "https://www.instagram.com/p/C9localFirstDemo/"],
                destinationLabel: zh ? "照片" : "Photos",
                scopeSummary: zh ? "最高画质" : "Best"
            ),
            DownloadTaskItem(
                id: "t-done-1",
                url: zh ? "https://mp.weixin.qq.com/s/local_notes" : "https://x.com/systems_weekly/status/19001234",
                title: zh ? "本地优先架构笔记" : "Local-First Notes",
                site: zh ? "WeChat" : "X",
                mode: .article,
                status: .completed,
                progress: 1.0,
                speedText: "",
                etaText: "",
                sizeText: "4.2 MB",
                outputPath: articleFile?.path,
                replayArguments: ["--article", "--photos", "--", "https://x.com/systems_weekly/status/1899123456"],
                destinationLabel: zh ? "照片" : "Photos",
                scopeSummary: zh ? "文章" : "Article"
            ),
        ])

        // 2. Real Python `history --json` fixture (realistic editorial/tech content, zero self-referential copy)
        let articleMD = zh
            ? "# 三个原则\\n\\n资料只存在云端时，账号变动就可能让人失去多年的笔记。把文件留在自己的硬盘上，就能随时打开。\\n\\n- 先写入本机，再同步到云端。\\n- 优先使用开放格式。\\n- 断网时也能搜索全文。"
            : "# Three principles\\n\\nA change to a cloud account can lock you out of years of notes. Local files stay within reach.\\n\\n- Save first, then sync.\\n- Choose open formats.\\n- Keep search available offline."
        let articleSummary = zh ? "原文件保存在本机，断网也能查阅。" : "Save originals locally for offline reading."

        let localPaths = articleFile.map { [$0.path] } ?? []
        let pathsJSON = (try? JSONEncoder().encode(localPaths)).flatMap { String(data: $0, encoding: .utf8) } ?? "[]"
        let historyFixture = """
        {
          "schema_version": "1",
          "ok": true,
          "command": "history",
          "count": 6,
          "items": [
            {
              "id": 101,
              "canonical_url": "\(zh ? "https://mp.weixin.qq.com/s/local_notes" : "https://x.com/systems_weekly/status/19001234")",
              "site": "\(zh ? "WeChat" : "X")",
              "media_type": "article",
              "effective_title": "\(zh ? "本地优先架构笔记" : "Local-First Notes")",
              "author": "\(zh ? "工程手记" : "@systems_weekly")",
              "status": "completed",
              "folder_name": "\(zh ? "技术研究" : "Engineering")",
              "local_paths": \(pathsJSON),
              "filesize_bytes": 4390000,
              "quality_summary": "\(zh ? "离线图文" : "Article")",
              "downloaded_at": "2026-12-20 22:14",
              "metadata": {
                "preview_markdown": "\(articleMD)",
                "summary": "\(articleSummary)"
              }
            },
            {
              "id": 102,
              "canonical_url": "\(zh ? "https://www.bilibili.com/video/BV1swift2026" : "https://www.youtube.com/watch?v=swift_concurrency_2026")",
              "site": "\(sampleSite)",
              "media_type": "read",
              "effective_title": "\(zh ? "高性能并发与低功耗调度" : "Concurrency and Power")",
              "author": "\(zh ? "开发者讲堂" : "Developer Sessions")",
              "status": "completed",
              "folder_name": "\(zh ? "技术研究" : "Engineering")",
              "local_paths": [],
              "duration_seconds": 1845,
              "filesize_bytes": 18400000,
              "quality_summary": "\(zh ? "含转写" : "Transcript")",
              "downloaded_at": "2026-12-20 19:40",
              "metadata": {
                "transcript_summary": "\(zh ? "[00:02:14] 避免在主线程阻塞读取子进程管道。\\n[00:11:30] 使用结构化并发配合任务取消处理器及时回收子进程。\\n[00:24:05] 降低后台定时器频率以减少电池唤醒。" : "[00:02:14] Avoid blocking the main thread on pipe reads.\\n[00:11:30] Pair structured concurrency with cancellation handlers.\\n[00:24:05] Coalesce background timers to minimize wakeups.")"
              }
            },
            {
              "id": 103,
              "canonical_url": "\(zh ? "https://www.bilibili.com/video/BV1craft2026" : "https://vimeo.com/12026100")",
              "site": "\(zh ? "Bilibili" : "Vimeo")",
              "media_type": "video",
              "effective_title": "\(zh ? "胶片调色与杜比视界实拍" : "Film Grading in HDR")",
              "author": "\(zh ? "光影工坊" : "Cinema Craft")",
              "status": "completed",
              "folder_name": "\(zh ? "影像素材" : "Media Archive")",
              "local_paths": [],
              "duration_seconds": 612,
              "filesize_bytes": 342100000,
              "quality_summary": "4K HDR",
              "downloaded_at": "2026-12-19 16:05",
              "metadata": {}
            },
            {
              "id": 104, "canonical_url": "\(samplePrimaryURL)", "site": "\(sampleSite)",
              "media_type": "video", "effective_title": "\(zh ? "本地优先桌面应用实战" : "Building Local Apps")",
              "author": "\(inspectAuthor)", "quality_summary": "4K HDR", "duration_seconds": 1122,
              "downloaded_at": "2026-12-12 15:00", "filesize_bytes": 412800000
            },
            {
              "id": 106, "canonical_url": "\(zh ? "https://weixin.qq.com/sph/IndieDemo" : "https://www.instagram.com/p/IndieDemo/")",
              "site": "\(zh ? "WeChat Channels" : "Instagram")",
              "media_type": "video", "effective_title": "\(zh ? "独立开发者访谈实录" : "An Indie Developer’s Day")",
              "duration_seconds": 2530, "downloaded_at": "2026-12-11 14:00"
            },
            {
              "id": 107,
              "canonical_url": "\(zh ? "https://mp.weixin.qq.com/s/edge_ai_2026" : "https://x.com/terminalweekly/article/20261210")",
              "site": "\(zh ? "WeChat" : "X")",
              "media_type": "article",
              "effective_title": "\(zh ? "端侧语音转写复盘" : "Offline Transcription")",
              "author": "\(zh ? "终端前沿" : "Terminal Weekly")",
              "status": "completed",
              "folder_name": "\(zh ? "技术研究" : "Engineering")",
              "local_paths": [],
              "filesize_bytes": 2890000,
              "quality_summary": "\(zh ? "离线包" : "Offline Bundle")",
              "downloaded_at": "2026-12-10 11:22",
              "metadata": {"summary":"\(zh ? "先在手机上转写，再校对时间轴。" : "Transcribe on device, then check timing.")"}
            }
          ]
        }
        """.data(using: .utf8)!

        if let parsedHistory = try? JSONParsers.parseHistoryJSON(historyFixture, loadLocalPreviews: false) {
            model.state.replaceHistory(parsedHistory)
            model.selectedHistoryID = parsedHistory.first?.id
        }

        // 3. Real Python `pan ls --json` fixture (0-based Go indices, omits `url` in JSON -> preserved via `sourceURL`)
        model.cloudInputURL = zh ? "https://pan.baidu.com/s/1LinearDesignDemo" : "https://mega.nz/folder/StudioDemo"
        model.cloudPasscode = zh ? "lg26" : ""
        let sampleFolder = zh ? "/正片" : "/Film"
        let panFixture = """
        {
          "schema_version": "1",
          "ok": true,
          "command": "pan ls",
          "provider": "\(zh ? "baidu" : "mega")",
          "share_id": "1LinearDesignDemo",
          "title": "\(zh ? "2026 纪录片母带与无损配乐包" : "Documentary Masters")",
          "count": 4,
          "items": [
            {"index": 0, "name": "\(zh ? "正片" : "Film")", "path": "\(sampleFolder)", "is_dir": true},
            {"index": 1, "select_index": 1, "name": "\(zh ? "纪录片母带.mp4" : "Documentary Master.mp4")", "path": "\(sampleFolder)/Master.mp4", "size": 1480000000},
            {"index": 2, "select_index": 2, "name": "\(zh ? "制作手记.pdf" : "Production Notes.pdf")", "path": "/Notes.pdf", "size": 24600000},
            {"index": 3, "select_index": 3, "name": "\(zh ? "原声配乐.zip" : "Original Score.zip")", "path": "/Score.zip", "size": 318400000}
          ]
        }
        """.data(using: .utf8)!

        if let parsedPan = try? JSONParsers.parsePanListJSON(
            panFixture,
            sourceURL: model.cloudInputURL,
            sourcePasscode: model.cloudPasscode
        ) {
            model.cloudTree = parsedPan
        }
        model.selectedCloudFileIndices = [1, 2]
        model.expandedCloudFolders = [sampleFolder]

        model.torrentResult = TorrentInspectResult(
            name: zh ? "山间日记 · 4K 原片与配乐" : "Mountain Journal · 4K Masters",
            infoHash: "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b",
            isPrivate: true,
            noSeedEnforced: true,
            totalBytes: 2_890_400_000,
            files: [
                TorrentFileEntry(index: 1, path: zh ? "正片/山间日记_4K.mkv" : "Film/Mountain_Journal_4K.mkv", sizeBytes: 2_640_000_000),
                TorrentFileEntry(index: 2, path: zh ? "字幕/简体中文.srt" : "Subtitles/English.srt", sizeBytes: 142_000),
                TorrentFileEntry(index: 3, path: zh ? "字幕/英文.srt" : "Subtitles/French.srt", sizeBytes: 128_000),
                TorrentFileEntry(index: 4, path: zh ? "配乐/电影原声.flac" : "Soundtrack/Original_Score.flac", sizeBytes: 250_130_000),
            ]
        )
        model.selectedTorrentIndices = [1, 2]

        model.tgTargetInput = "t.me/systems_engineering_archive"
        model.tgScanResult = TelegramScanResult(
            dialogTitle: zh ? "系统工程公开频道 (@systems_engineering_archive)" : "Systems Engineering Channel (@systems_engineering_archive)",
            dialogKind: "channel",
            privateDMRefused: true,
            items: [
                TelegramMediaItem(index: 1, fileName: zh ? "并发编程.mp4" : "macOS_Concurrency_60fps.mp4", kind: "video", sizeBytes: 86_400_000, durationText: "04:18", caption: zh ? "结构化并发中的任务取消" : "Structured task cancellation demo", dateText: "2026-12-20"),
                TelegramMediaItem(index: 2, fileName: zh ? "播客_第42期.m4a" : "Podcast_Ep42_LocalFirst.m4a", kind: "audio", sizeBytes: 42_100_000, durationText: "38:12", caption: zh ? "本地优先软件架构" : "Local-first software architecture", dateText: "2026-12-19"),
                TelegramMediaItem(index: 3, fileName: zh ? "视频编解码速查表.pdf" : "FFmpeg_Codec_CheatSheet.pdf", kind: "document", sizeBytes: 6_800_000, durationText: "", caption: zh ? "HEVC 与 AV1 编码指南" : "HEVC / AV1 encoding guide", dateText: "2026-12-18"),
            ]
        )
        model.selectedTgIndices = [1, 3]

        // Accounts live state (concise labels so zero ellipsis next to status badge)
        model.accounts = PlatformAccountStatus.defaultCatalog()
        model.updateAccount(key: "weixin", state: .connected, label: zh ? "腾讯元宝" : "Yuanbao")
        model.updateAccount(key: "bilibili", state: .connected, label: zh ? "大会员" : "VIP 4K")
        model.updateAccount(key: "baidu", state: .connected, label: zh ? "超级会员" : "SVIP")
        model.updateAccount(key: "quark", state: .connected, label: zh ? "夸克账号" : "Active")
        model.updateAccount(key: "mega", state: .connected, label: "")
        model.updateAccount(key: "telegram", state: .needsSetup, label: "")
        model.updateAccount(key: "gdrive", state: .connected, label: zh ? "专属备份" : "Backup")

        // Doctor status
        model.doctorStatus = DoctorStatus(
            healthy: true,
            version: "2.4.0",
            proxyURL: "",
            checks: [
                DoctorCheck(name: "linkget", ok: true, detail: "v2.4.0 · /opt/homebrew/bin/linkget"),
                DoctorCheck(name: "ffmpeg", ok: true, detail: "7.1.1 · Hardware HEVC/AV1"),
                DoctorCheck(name: "yt-dlp", ok: true, detail: "2026.12.18 · Latest"),
                DoctorCheck(name: "gallery-dl", ok: true, detail: "1.29.4 · Ready"),
                DoctorCheck(name: "deno", ok: true, detail: "2.2.1 · JS Runtime"),
                DoctorCheck(name: "linkget-pan", ok: true, detail: zh ? "网盘与磁力组件就绪" : "Cloud & Magnet ready"),
            ]
        )
        model.cloudSyncStatus = CloudSyncStatus(
            enabled: true,
            syncDir: "~/Library/Mobile Documents/com~apple~CloudDocs/LinkGet",
            icloudDriveAvailable: true,
            deviceName: "MacBook Pro",
            syncLibrary: true,
            syncPreferences: true,
            syncAccounts: true,
            accountKeyConfigured: true,
            vaultInitialized: true,
            lastSyncAt: "2026-12-25T14:00:00Z",
            devicesCount: 2,
            devices: [
                CloudSyncDevice(deviceID: "aaaa1111bbbb2222", deviceName: "MacBook Pro", cliVersion: "0.5.2"),
                CloudSyncDevice(deviceID: "cccc3333dddd4444", deviceName: "MacBook Air", cliVersion: "0.5.2"),
            ]
        )
        model.upgradeCheck = UpgradeCheckStatus(
            currentCLI: "0.5.1",
            latestVersion: "0.5.2",
            updateAvailable: true,
            appInstalled: true,
            appVersion: "0.5.1",
            appCommit: "202a565",
            appUpdateAvailable: true,
            appVersionDrift: false,
            installDrift: false,
            installMethod: "homebrew",
            releaseURL: "https://github.com/Popcornnnnnnnn/linkget/releases/tag/v0.5.2"
        )

        return model
    }

    static func makeEmptySample(lang: ResolvedLanguage, theme: AppThemeMode, engineReady: Bool = true) -> AppModel {
        let model = AppModel(isHeadlessCapture: true)
        model.isSeedingSample = true
        defer { model.isSeedingSample = false }
        let zh = lang.isChinese
        model.state.settings.language = zh ? .zh : .en
        model.state.settings.theme = theme
        model.state.settings.hasCompletedOnboarding = true
        model.state.settings.proxyOverride = ""
        model.accounts = PlatformAccountStatus.defaultCatalog()

        if engineReady {
            model.resolvedCLIPath = "/opt/homebrew/bin/linkget"
            model.cliLoadState = .ready
            model.doctorLoadState = .ready
            model.doctorStatus = DoctorStatus(
                healthy: true,
                version: "2.4.0",
                checks: [
                    DoctorCheck(name: "linkget", ok: true, detail: "v2.4.0 · /opt/homebrew/bin/linkget"),
                    DoctorCheck(name: "ffmpeg", ok: true, detail: "7.1.1 · Hardware HEVC/AV1"),
                    DoctorCheck(name: "yt-dlp", ok: true, detail: "2026.12.18 · Latest"),
                    DoctorCheck(name: "gallery-dl", ok: true, detail: "1.29.4 · Ready"),
                    DoctorCheck(name: "deno", ok: true, detail: "2.2.1 · JS Runtime"),
                    DoctorCheck(name: "linkget-pan", ok: true, detail: zh ? "网盘与磁力组件就绪" : "Cloud & Magnet ready"),
                ]
            )
        } else {
            model.resolvedCLIPath = nil
            model.cliLoadState = .failed
            model.doctorLoadState = .unknown
            model.doctorStatus = nil
        }
        return model
    }

    /// Clean empty-inbox backdrop specifically for Onboarding Steps 1–3 (never over sample failed tasks).
    static func makeOnboardingBackdropSample(lang: ResolvedLanguage, theme: AppThemeMode, step: Int) -> AppModel {
        let model = makeEmptySample(lang: lang, theme: theme, engineReady: true)
        model.workspaceSection = .inbox
        model.isOnboardingVisible = true
        model.onboardingStep = step
        // Show one already-connected account on Step 3 to demonstrate state-aware `✓ 已连接`
        if step == 2 {
            model.updateAccount(key: "bilibili", state: .connected, label: lang.isChinese ? "大会员 · 4K HDR" : "VIP · 4K HDR")
        }
        return model
    }
}
