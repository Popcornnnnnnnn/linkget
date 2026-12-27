import AppKit
import Combine
import Sparkle

@MainActor
final class UpdateChecker: NSObject, ObservableObject, @MainActor SPUStandardUserDriverDelegate, @MainActor SPUUpdaterDelegate {
    static let shared = UpdateChecker()
    @Published private(set) var canCheck = false
    @Published private(set) var automatic = false
    @Published private(set) var availableVersion: String?
    @Published private(set) var sessionInProgress = false
    private var controller: SPUStandardUpdaterController?

    var upgradingCLI = false

    func updater(_ updater: SPUUpdater, mayPerform updateCheck: SPUUpdateCheck) throws {
        if upgradingCLI { throw CocoaError(.userCancelled) }
    }

    func start() {
        guard controller == nil else { return }
        guard Bundle.main.object(forInfoDictionaryKey: "SUFeedURL") != nil else { return }
        let driver = SPUStandardUpdaterController(
            startingUpdater: false, updaterDelegate: self, userDriverDelegate: self)
        controller = driver
        driver.startUpdater()
        driver.updater.publisher(for: \.sessionInProgress).assign(to: &$sessionInProgress)
        driver.updater.publisher(for: \.canCheckForUpdates).assign(to: &$canCheck)
        driver.updater.publisher(for: \.automaticallyChecksForUpdates).assign(to: &$automatic)
    }

    func setAutomatic(_ enabled: Bool) {
        controller?.updater.automaticallyChecksForUpdates = enabled
    }

    func checkNow() {
        controller?.checkForUpdates(nil)
    }

    // A scheduled check should never bring a menu bar utility to the foreground.
    var supportsGentleScheduledUpdateReminders: Bool { true }

    func standardUserDriverShouldHandleShowingScheduledUpdate(
        _ update: SUAppcastItem, andInImmediateFocus immediateFocus: Bool
    ) -> Bool { false }

    func standardUserDriverWillHandleShowingUpdate(
        _ handleShowingUpdate: Bool, forUpdate update: SUAppcastItem, state: SPUUserUpdateState
    ) {
        if !handleShowingUpdate { availableVersion = update.displayVersionString }
    }

    func standardUserDriverWillFinishUpdateSession() { availableVersion = nil }
}
