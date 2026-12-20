import AppKit
import Foundation
import LinkGetMenuBarCore
import SwiftUI

enum PopoverTab: String, CaseIterable, Identifiable {
    case quickSave = "Quick Save"
    case queue = "Queue"
    case history = "History"
    case settings = "Settings"

    var id: String { rawValue }
}

@MainActor
final class AppModel: ObservableObject {
    @Published var selectedTab: PopoverTab = .quickSave
    @Published var state: MenuBarState
    @Published var urlInput: String = ""
    @Published var options: QuickSaveOptions = QuickSaveOptions()
    @Published var inspectSummary: InspectSummary?
    @Published var statusBanner: String?
    @Published var isBusy: Bool = false

    // History filters
    @Published var historyQuery: String = ""
    @Published var historySiteFilter: String = ""
    @Published var historyFolderFilter: String = ""

    // Doctor health
    @Published var doctorStatus: DoctorStatus?
    @Published var resolvedCLIPath: String?

    private let runner = CLIRunner()
    private let hotkeyManager = GlobalHotkeyManager()
    private var clipboardTracker = ClipboardTracker(initialChangeCount: NSPasteboard.general.changeCount)
    private var clipboardTimer: Timer?

    init() {
        let loadedSettings = SettingsStorage.load()
        self.state = MenuBarState(settings: loadedSettings)
        self.options.destination = loadedSettings.defaultDestination
        self.options.folderPath = loadedSettings.defaultFolderPath
        self.options.proxy = loadedSettings.proxyOverride
        self.resolvedCLIPath = CLIRunner.resolveBinary(overridePath: loadedSettings.cliPathOverride)?.path

        Notifier.requestPermissionIfBundled()
        configureClipboardWatcher()
        configureGlobalHotkey()
    }

    var detectedInputLink: DetectedLink? {
        LinkDetector.detect(in: urlInput)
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

    func onPopoverAppear() {
        state.markClipboardSeen()
        if urlInput.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty,
           let pending = state.pendingClipboardLink {
            urlInput = pending.url
        }
        refreshCLIResolution()
    }

    func refreshCLIResolution() {
        resolvedCLIPath = CLIRunner.resolveBinary(overridePath: state.settings.cliPathOverride)?.path
    }

    func saveSettings() {
        try? SettingsStorage.save(state.settings)
        options.proxy = state.settings.proxyOverride
        refreshCLIResolution()
        configureClipboardWatcher()
        configureGlobalHotkey()
    }

    func configureClipboardWatcher() {
        clipboardTimer?.invalidate()
        clipboardTimer = nil
        guard state.settings.clipboardWatchEnabled else { return }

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
            if urlInput.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                urlInput = detected.url
            }
            statusBanner = "Detected \(detected.site) link from clipboard"
        }
    }

    func pasteFromClipboard() {
        let text = NSPasteboard.general.string(forType: .string) ?? ""
        if let detected = LinkDetector.detect(in: text) {
            urlInput = detected.url
            statusBanner = "Pasted \(detected.site) link"
        } else if !text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
            urlInput = text.trimmingCharacters(in: .whitespacesAndNewlines)
        }
    }

    func configureGlobalHotkey() {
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
        selectedTab = .quickSave
    }

    func startQuickSave(overrideMode: QuickSaveMode? = nil) {
        let targetRaw = detectedInputLink?.url ?? urlInput.trimmingCharacters(in: .whitespacesAndNewlines)
        var effectiveOptions = options
        if let overrideMode {
            effectiveOptions.mode = overrideMode
        }
        if effectiveOptions.proxy.isEmpty {
            effectiveOptions.proxy = state.settings.proxyOverride
        }

        guard let executable = CLIRunner.resolveBinary(overridePath: state.settings.cliPathOverride) else {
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
            title: inspectSummary?.title ?? targetRaw,
            site: detectedInputLink?.site ?? inspectSummary?.site ?? "Web",
            mode: effectiveOptions.mode
        )
        selectedTab = .queue
        statusBanner = nil

        Task { [weak self] in
            guard let self else { return }
            do {
                let result = try await self.runner.run(executable: executable, arguments: arguments, taskID: taskItem.id) { [weak self] line in
                    if let update = JSONParsers.parseProgressLine(line) {
                        Task { @MainActor [weak self] in
                            self?.state.applyProgress(taskID: taskItem.id, update: update)
                        }
                    }
                }
                if result.exitCode == 0 {
                    self.state.completeTask(taskID: taskItem.id)
                    Notifier.notify(
                        title: "LinkGet Complete",
                        body: taskItem.title,
                        enabled: self.state.settings.notificationsEnabled,
                        playSound: self.state.settings.completionSoundEnabled,
                        soundName: self.state.settings.soundName
                    )
                    await self.refreshHistory()
                } else {
                    let message = result.stderr.isEmpty ? "Exited with code \(result.exitCode)" : result.stderr
                    self.state.failTask(taskID: taskItem.id, error: message)
                }
            } catch {
                self.state.failTask(taskID: taskItem.id, error: error.localizedDescription)
            }
        }
    }

    func runInspect() async {
        let targetRaw = detectedInputLink?.url ?? urlInput.trimmingCharacters(in: .whitespacesAndNewlines)
        guard let executable = CLIRunner.resolveBinary(overridePath: state.settings.cliPathOverride) else {
            statusBanner = CLIRunnerError.binaryNotFound.localizedDescription
            return
        }
        let arguments: [String]
        do {
            arguments = try CommandBuilder.buildInspectArguments(url: targetRaw, proxy: state.settings.proxyOverride)
        } catch {
            statusBanner = error.localizedDescription
            return
        }

        isBusy = true
        defer { isBusy = false }
        do {
            let result = try await runner.run(executable: executable, arguments: arguments)
            guard result.exitCode == 0 else {
                statusBanner = result.stderr.isEmpty ? "Inspect failed (\(result.exitCode))" : result.stderr
                return
            }
            inspectSummary = try JSONParsers.parseInspectJSON(result.stdout)
            statusBanner = "Inspected \(inspectSummary?.formats.count ?? 0) format(s)"
        } catch {
            statusBanner = LinkDetector.redactSensitive(error.localizedDescription)
        }
    }

    func scanClipboardQR() async {
        guard let executable = CLIRunner.resolveBinary(overridePath: state.settings.cliPathOverride) else {
            statusBanner = CLIRunnerError.binaryNotFound.localizedDescription
            return
        }
        isBusy = true
        defer { isBusy = false }
        do {
            let result = try await runner.run(
                executable: executable,
                arguments: CommandBuilder.buildQrClipboardArguments()
            )
            guard result.exitCode == 0 else {
                statusBanner = result.stderr.isEmpty ? "QR scan failed (\(result.exitCode))" : result.stderr
                return
            }
            let scan = try JSONParsers.parseQrScanJSON(result.stdout)
            if let first = scan.payloads.first(where: { $0.supported && ($0.url?.isEmpty == false) }),
               let qrURL = first.url {
                urlInput = qrURL
                statusBanner = "QR decoded (\(first.kind))"
            } else {
                statusBanner = scan.message.isEmpty ? "No supported link found in clipboard QR" : scan.message
            }
        } catch {
            statusBanner = LinkDetector.redactSensitive(error.localizedDescription)
        }
    }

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

    func copyToClipboard(_ text: String) {
        NSPasteboard.general.clearContents()
        NSPasteboard.general.setString(text, forType: .string)
        statusBanner = "Copied to clipboard"
    }

    func refreshHistory() async {
        guard let executable = CLIRunner.resolveBinary(overridePath: state.settings.cliPathOverride) else {
            return
        }
        do {
            let args = try CommandBuilder.buildHistoryArguments(
                query: historyQuery,
                site: historySiteFilter,
                folder: historyFolderFilter,
                limit: 50
            )
            let result = try await runner.run(executable: executable, arguments: args)
            if result.exitCode == 0 {
                let entries = try JSONParsers.parseHistoryJSON(result.stdout)
                state.replaceHistory(entries)
            }
        } catch {
            // Keep existing local history on transient CLI errors.
        }
    }

    func runDoctor() async {
        refreshCLIResolution()
        guard let executable = CLIRunner.resolveBinary(overridePath: state.settings.cliPathOverride) else {
            doctorStatus = DoctorStatus(
                healthy: false,
                version: "",
                checks: [DoctorCheck(name: "linkget CLI", ok: false, detail: "Not found")]
            )
            return
        }
        isBusy = true
        defer { isBusy = false }
        do {
            let result = try await runner.run(
                executable: executable,
                arguments: CommandBuilder.buildDoctorArguments()
            )
            if result.exitCode == 0 {
                doctorStatus = try JSONParsers.parseDoctorJSON(result.stdout)
            } else {
                doctorStatus = DoctorStatus(
                    healthy: false,
                    version: "",
                    checks: [DoctorCheck(name: "doctor", ok: false, detail: result.stderr)]
                )
            }
        } catch {
            doctorStatus = DoctorStatus(
                healthy: false,
                version: "",
                checks: [DoctorCheck(name: "doctor", ok: false, detail: error.localizedDescription)]
            )
        }
    }

    func shutdownAndQuit() {
        clipboardTimer?.invalidate()
        hotkeyManager.unregister()
        runner.cancelAll()
        NSApplication.shared.terminate(nil)
    }
}
