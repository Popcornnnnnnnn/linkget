import XCTest
@testable import LinkGetMenuBarCore

final class CloudSyncAndUpgradeTests: XCTestCase {
    func testSyncCommandBuilders() {
        XCTAssertEqual(CommandBuilder.buildSyncStatusArguments(), ["sync", "status", "--json"])
        XCTAssertEqual(CommandBuilder.buildSyncDisableArguments(), ["sync", "disable", "--json"])
        XCTAssertEqual(CommandBuilder.buildSyncNowArguments(), ["sync", "now", "--json", "--non-interactive"])
        XCTAssertEqual(
            CommandBuilder.buildSyncEnableArguments(syncDir: "/tmp/iCloud/LinkGet", syncAccounts: false),
            ["sync", "enable", "--json", "--non-interactive", "--dir", "/tmp/iCloud/LinkGet", "--no-accounts"]
        )
        XCTAssertEqual(
            CommandBuilder.buildSyncPassphraseArguments(),
            ["sync", "set-passphrase", "--passphrase-stdin", "--json", "--non-interactive"]
        )
    }

    func testUpgradeCommandBuilders() {
        XCTAssertEqual(CommandBuilder.buildUpgradeCheckArguments(), ["upgrade", "--check", "--json"])
        XCTAssertEqual(CommandBuilder.buildUpgradeRunArguments(appOnly: false), ["upgrade"])
        XCTAssertEqual(CommandBuilder.buildUpgradeRunArguments(appOnly: true), ["upgrade", "--app-only"])
    }

    func testParseCloudSyncStatusJSON() throws {
        let json = """
        {
          "ok": true,
          "enabled": true,
          "sync_dir": "/Users/alice/Library/Mobile Documents/com~apple~CloudDocs/LinkGet",
          "icloud_drive_available": true,
          "device_name": "MacBook Pro",
          "sync_library": true,
          "sync_preferences": true,
          "sync_accounts": true,
          "account_key_configured": true,
          "vault_initialized": true,
          "last_sync_at": "2026-12-25T14:00:00Z",
          "devices_count": 2,
          "devices": [
            {"device_id": "aaaa1111bbbb2222", "device_name": "MacBook Pro", "cli_version": "0.5.2"},
            {"device_id": "cccc3333dddd4444", "device_name": "MacBook Air", "cli_version": "0.5.2"}
          ]
        }
        """
        let status = try JSONParsers.parseCloudSyncStatusJSON(json)
        XCTAssertTrue(status.enabled)
        XCTAssertTrue(status.icloudDriveAvailable)
        XCTAssertTrue(status.accountKeyConfigured)
        XCTAssertEqual(status.devicesCount, 2)
        XCTAssertEqual(status.devices.map(\.deviceName), ["MacBook Pro", "MacBook Air"])
    }

    func testParseUpgradeCheckJSON() throws {
        let json = """
        {
          "current": "0.5.1",
          "latest": "0.5.2",
          "update_available": true,
          "app_installed": true,
          "app_version": "0.5.0",
          "app_commit": "202a565",
          "app_update_available": true,
          "app_version_drift": true,
          "install_drift": false,
          "install_method": "homebrew",
          "release_url": "https://github.com/Popcornnnnnnnn/linkget/releases/tag/v0.5.2"
        }
        """
        let check = try JSONParsers.parseUpgradeCheckJSON(json)
        XCTAssertEqual(check.currentCLI, "0.5.1")
        XCTAssertEqual(check.latestVersion, "0.5.2")
        XCTAssertTrue(check.updateAvailable)
        XCTAssertTrue(check.appVersionDrift)
        XCTAssertTrue(check.needsAttention)
    }
}
