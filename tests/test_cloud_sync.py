"""Offline unit tests for iCloud Drive multi-Mac cloud sync and version-parity upgrade flow."""
from __future__ import annotations

import io
import json
import os
from pathlib import Path
import plistlib
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from linkget import cloud_sync, commands_onboarding, commands_sync, diagnostics, library_db, secure_store, update  # noqa: E402


class CloudSyncTwoMacTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.sync_dir = self.base / "iCloudDrive" / "LinkGet"
        self.mac_a_home = self.base / "mac_a_home"
        self.mac_b_home = self.base / "mac_b_home"
        self.mac_a_home.mkdir()
        self.mac_b_home.mkdir()
        self.mac_a_keys = secure_store.MemoryKeyProvider()
        self.mac_b_keys = secure_store.MemoryKeyProvider()

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _seed_library_item(
        self,
        home: Path,
        url: str,
        *,
        site: str,
        title: str,
        local_paths: list[str],
        folder: str,
        notes: str = "",
        tags: list[str] | None = None,
        cover: bytes | None = None,
    ) -> library_db.LibraryItem:
        with library_db.LibraryDB(home / "library.db") as db:
            item = db.record_download(
                url,
                local_paths=local_paths,
                site=site,
                title=title,
                folder=folder,
                notes=notes,
                tags=tags or [],
            )
            if cover is not None:
                db.store_cover(item, cover)
            return item

    def test_two_macs_sync_library_covers_and_preserve_machine_local_paths(self) -> None:
        fake_jpeg = b"\xff\xd8\xff\xe0" + b"0" * 64 + b"\xff\xd9"
        self._seed_library_item(
            self.mac_a_home,
            "https://www.douyin.com/video/111",
            site="Douyin",
            title="Mac A Clip",
            local_paths=["/Users/alice/Downloads/clip1.mp4"],
            folder="Favorites",
            notes="great lighting",
            tags=["design", "motion"],
            cover=fake_jpeg,
        )
        self._seed_library_item(
            self.mac_b_home,
            "https://x.com/user/status/222",
            site="X",
            title="Mac B Post",
            local_paths=["/Users/bob/Downloads/post2.mp4"],
            folder="SavedX",
        )

        # Enable sync on Mac A, then Mac B, then pull back on Mac A.
        cloud_sync.enable(
            sync_dir=self.sync_dir,
            sync_accounts=False,
            root=self.mac_a_home,
            key_provider=self.mac_a_keys,
        )
        res_mac_b = cloud_sync.enable(
            sync_dir=self.sync_dir,
            sync_accounts=False,
            root=self.mac_b_home,
            key_provider=self.mac_b_keys,
        )
        self.assertEqual(res_mac_b["library"]["items_added"], 1)
        self.assertEqual(res_mac_b["library"]["covers_pulled"], 1)

        res_mac_a = cloud_sync.sync_now(root=self.mac_a_home, key_provider=self.mac_a_keys)
        self.assertEqual(res_mac_a["library"]["items_added"], 1)
        self.assertEqual(res_mac_a["devices_count"], 2)

        # Verify both Macs have both items and covers, while local_paths stay machine-local.
        with library_db.LibraryDB(self.mac_b_home / "library.db") as db:
            items = {it.canonical_url: it for it in db.search(limit=20)}
            self.assertEqual(set(items), {"https://www.douyin.com/video/111", "https://x.com/user/status/222"})
            synced = items["https://www.douyin.com/video/111"]
            self.assertEqual(synced.original_title, "Mac A Clip")
            self.assertEqual(synced.folder_name, "Favorites")
            self.assertEqual(synced.notes, "great lighting")
            self.assertEqual(synced.tags, ("design", "motion"))
            self.assertEqual(synced.local_paths, ())  # Never copies /Users/alice/... to Mac B
            self.assertIsNotNone(synced.cover_path)
            self.assertEqual(items["https://x.com/user/status/222"].local_paths, ("/Users/bob/Downloads/post2.mp4",))

        with library_db.LibraryDB(self.mac_a_home / "library.db") as db:
            items = {it.canonical_url: it for it in db.search(limit=20)}
            self.assertEqual(
                items["https://www.douyin.com/video/111"].local_paths,
                ("/Users/alice/Downloads/clip1.mp4",),
            )
            self.assertEqual(items["https://x.com/user/status/222"].local_paths, ())

    def test_deletion_tombstone_propagates_and_does_not_resurrect(self) -> None:
        self._seed_library_item(
            self.mac_a_home,
            "https://example.com/item-1",
            site="Web",
            title="Item 1",
            local_paths=[],
            folder="Web",
        )
        cloud_sync.enable(sync_dir=self.sync_dir, sync_accounts=False, root=self.mac_a_home, key_provider=self.mac_a_keys)
        cloud_sync.enable(sync_dir=self.sync_dir, sync_accounts=False, root=self.mac_b_home, key_provider=self.mac_b_keys)

        # Delete on Mac B and sync.
        with library_db.LibraryDB(self.mac_b_home / "library.db") as db:
            items = db.search(limit=10)
            self.assertEqual(len(items), 1)
            db.delete_item(items[0].id)

        cloud_sync.sync_now(root=self.mac_b_home, key_provider=self.mac_b_keys)
        res_mac_a = cloud_sync.sync_now(root=self.mac_a_home, key_provider=self.mac_a_keys)
        self.assertEqual(res_mac_a["library"]["items_deleted"], 1)

        with library_db.LibraryDB(self.mac_a_home / "library.db") as db:
            self.assertEqual(db.search(limit=10), [])
        # A follow-up sync on Mac B must not resurrect the deleted item.
        cloud_sync.sync_now(root=self.mac_b_home, key_provider=self.mac_b_keys)
        with library_db.LibraryDB(self.mac_b_home / "library.db") as db:
            self.assertEqual(db.search(limit=10), [])

    def test_portable_preferences_sync_excludes_machine_specific_paths(self) -> None:
        (self.mac_a_home / "menubar-settings.json").write_text(
            json.dumps(
                {
                    "language": "zh",
                    "theme": "dark",
                    "defaultQuality": "1080p",
                    "cliPathOverride": "/Users/alice/.local/bin/linkget",
                    "defaultFolderPath": "/Users/alice/Downloads",
                    "launchAtLogin": True,
                    "proxyOverride": "http://127.0.0.1:7890",
                }
            ),
            encoding="utf-8",
        )
        (self.mac_a_home / "preferences.json").write_text(
            json.dumps(
                {
                    "browser": "chrome",
                    "reader_browser": "neo",
                    "destination": {"mode": "photos"},
                    "gdrive_client_secret": "/Users/alice/Downloads/secret.json",
                }
            ),
            encoding="utf-8",
        )
        (self.mac_b_home / "menubar-settings.json").write_text(
            json.dumps(
                {
                    "cliPathOverride": "/opt/homebrew/bin/linkget",
                    "defaultFolderPath": "/Users/bob/Movies",
                    "launchAtLogin": False,
                }
            ),
            encoding="utf-8",
        )

        cloud_sync.enable(sync_dir=self.sync_dir, sync_accounts=False, root=self.mac_a_home, key_provider=self.mac_a_keys)
        cloud_sync.enable(sync_dir=self.sync_dir, sync_accounts=False, root=self.mac_b_home, key_provider=self.mac_b_keys)

        mac_b_mb = json.loads((self.mac_b_home / "menubar-settings.json").read_text(encoding="utf-8"))
        self.assertEqual(mac_b_mb["language"], "zh")
        self.assertEqual(mac_b_mb["theme"], "dark")
        self.assertEqual(mac_b_mb["defaultQuality"], "1080p")
        # Machine-local settings stay untouched on Mac B!
        self.assertEqual(mac_b_mb["cliPathOverride"], "/opt/homebrew/bin/linkget")
        self.assertEqual(mac_b_mb["defaultFolderPath"], "/Users/bob/Movies")
        self.assertEqual(mac_b_mb["launchAtLogin"], False)
        self.assertNotIn("proxyOverride", mac_b_mb)

        mac_b_cli = json.loads((self.mac_b_home / "preferences.json").read_text(encoding="utf-8"))
        self.assertEqual(mac_b_cli["browser"], "chrome")
        self.assertEqual(mac_b_cli["reader_browser"], "neo")
        self.assertEqual(mac_b_cli["destination"], {"mode": "photos"})
        self.assertNotIn("gdrive_client_secret", mac_b_cli)

    def test_e2e_encrypted_accounts_sync_reencrypts_under_peer_keychain_and_rejects_wrong_passphrase(self) -> None:
        # Seed a browser cookie file, a Keychain-encrypted secret, and a pan-state file on Mac A.
        (self.mac_a_home / "sessions").mkdir()
        cookie_secret = "SESSDATA=super-secret-bili-cookie-999"
        (self.mac_a_home / "sessions" / "bilibili.com.txt").write_text(
            f"# Netscape HTTP Cookie File\n.bilibili.com\tTRUE\t/\tFALSE\t0\tSESSDATA\t{cookie_secret}\n",
            encoding="utf-8",
        )
        mac_a_store = secure_store.SecretStore(self.mac_a_home / "secure_sessions", key_provider=self.mac_a_keys)
        mac_a_store.save_secret("baidu_pan_auth", json.dumps({"bduss": "TOP_SECRET_BDUSS_VALUE_12345"}).encode("utf-8"))
        (self.mac_a_home / "pan-state").mkdir()
        (self.mac_a_home / "pan-state" / "baidu.json").write_text('{"uid": "baidu-secret-uid-42"}', encoding="utf-8")

        passphrase = "correct-horse-battery-staple"
        cloud_sync.enable(
            sync_dir=self.sync_dir,
            sync_accounts=True,
            passphrase=passphrase,
            root=self.mac_a_home,
            key_provider=self.mac_a_keys,
        )

        # Ensure NO plaintext secret exists anywhere in the iCloud Drive sync folder!
        for path in self.sync_dir.rglob("*"):
            if path.is_file():
                blob = path.read_bytes()
                self.assertNotIn(b"super-secret-bili-cookie-999", blob, f"Plaintext leaked in {path}")
                self.assertNotIn(b"TOP_SECRET_BDUSS_VALUE_12345", blob, f"Plaintext leaked in {path}")
                self.assertNotIn(b"baidu-secret-uid-42", blob, f"Plaintext leaked in {path}")

        # Wrong passphrase on Mac B must fail immediately before touching local data.
        with self.assertRaises(cloud_sync.SyncPassphraseError):
            cloud_sync.set_passphrase(
                "wrong-passphrase-999",
                sync_dir=self.sync_dir,
                root=self.mac_b_home,
                key_provider=self.mac_b_keys,
            )

        # Correct passphrase decrypts on Mac B and re-encrypts secrets under Mac B's OWN Keychain key!
        res_mac_b = cloud_sync.enable(
            sync_dir=self.sync_dir,
            sync_accounts=True,
            passphrase=passphrase,
            root=self.mac_b_home,
            key_provider=self.mac_b_keys,
        )
        self.assertTrue(res_mac_b["accounts"]["accounts_synced"])
        self.assertEqual(res_mac_b["accounts"]["accounts_updated"], 3)

        self.assertIn(cookie_secret, (self.mac_b_home / "sessions" / "bilibili.com.txt").read_text(encoding="utf-8"))
        mac_b_store = secure_store.SecretStore(self.mac_b_home / "secure_sessions", key_provider=self.mac_b_keys)
        self.assertEqual(json.loads(mac_b_store.load_secret("baidu_pan_auth").decode("utf-8")), {"bduss": "TOP_SECRET_BDUSS_VALUE_12345"})
        self.assertEqual(
            json.loads((self.mac_b_home / "pan-state" / "baidu.json").read_text(encoding="utf-8")),
            {"uid": "baidu-secret-uid-42"},
        )
        # Prove Mac B's secret file is genuinely encrypted with Mac B's own key, not Mac A's.
        self.assertNotEqual(self.mac_a_keys.get_or_create_key(), self.mac_b_keys.get_or_create_key())
        self.assertNotEqual(
            (self.mac_a_home / "secure_sessions" / "baidu_pan_auth.lgk").read_bytes(),
            (self.mac_b_home / "secure_sessions" / "baidu_pan_auth.lgk").read_bytes(),
        )

    def test_review_regressions_vault_safety_tombstones_folder_rename_and_folder_dest(self) -> None:
        # R1 & R2: single atomic vault.bin holds salt + keycheck together (no salt-only deadlock),
        # and refuses initialization if peer accounts.enc already exists while vault.bin is missing.
        cloud_sync.enable(
            sync_dir=self.sync_dir,
            sync_accounts=True,
            passphrase="vault-passphrase-123",
            root=self.mac_a_home,
            key_provider=self.mac_a_keys,
        )
        vault_path = self.sync_dir / "vault.bin"
        self.assertTrue(vault_path.is_file())
        orig_vault = vault_path.read_bytes()
        vault_path.unlink()
        with self.assertRaises(cloud_sync.CloudSyncError):
            cloud_sync.set_passphrase(
                "vault-passphrase-123",
                sync_dir=self.sync_dir,
                root=self.mac_b_home,
                key_provider=self.mac_b_keys,
            )
        self.assertFalse(vault_path.exists())
        vault_path.write_bytes(orig_vault)

        # R9: enable with wrong passphrase must NOT leave enabled=True persisted.
        with self.assertRaises(cloud_sync.SyncPassphraseError):
            cloud_sync.enable(
                sync_dir=self.sync_dir,
                sync_accounts=True,
                passphrase="wrong-passphrase-000",
                root=self.mac_b_home,
                key_provider=self.mac_b_keys,
            )
        self.assertFalse(cloud_sync.load_state(self.mac_b_home)["enabled"])

        # R6: defaultDestination="folder" on Mac A must NOT break Mac B with empty defaultFolderPath.
        (self.mac_a_home / "menubar-settings.json").write_text(
            json.dumps({"defaultDestination": "folder", "defaultFolderPath": "/Users/alice/Movies", "theme": "dark"}),
            encoding="utf-8",
        )
        cloud_sync.sync_now(root=self.mac_a_home, key_provider=self.mac_a_keys)
        cloud_sync.enable(
            sync_dir=self.sync_dir,
            sync_accounts=True,
            passphrase="vault-passphrase-123",
            root=self.mac_b_home,
            key_provider=self.mac_b_keys,
        )
        mac_b_mb = json.loads((self.mac_b_home / "menubar-settings.json").read_text(encoding="utf-8"))
        self.assertEqual(mac_b_mb.get("theme"), "dark")
        self.assertNotEqual(mac_b_mb.get("defaultDestination"), "folder")

        # R5: Renaming a folder on Mac A must keep items in the renamed folder on Mac B.
        self._seed_library_item(
            self.mac_a_home,
            "https://example.com/renamed-folder-item",
            site="Web",
            title="Folder Item",
            local_paths=[],
            folder="OldFolder",
        )
        cloud_sync.sync_now(root=self.mac_a_home, key_provider=self.mac_a_keys)
        cloud_sync.sync_now(root=self.mac_b_home, key_provider=self.mac_b_keys)
        with library_db.LibraryDB(self.mac_a_home / "library.db") as db:
            db.rename_folder("OldFolder", "NewFolder")
        cloud_sync.sync_now(root=self.mac_a_home, key_provider=self.mac_a_keys)
        cloud_sync.sync_now(root=self.mac_b_home, key_provider=self.mac_b_keys)
        with library_db.LibraryDB(self.mac_b_home / "library.db") as db:
            items = db.search(limit=10)
            self.assertEqual(len(items), 1)
            self.assertEqual(items[0].folder_name, "NewFolder")

        # R4: Deleting local library.db on Mac B AND reopening it (as `linkget history` does on launch)
        # must still detect the new DB identity and restore from Mac A instead of wiping Mac A!
        for suffix in ("", "-wal", "-shm"):
            Path(str(self.mac_b_home / "library.db") + suffix).unlink(missing_ok=True)
        with library_db.LibraryDB(self.mac_b_home / "library.db") as recreated_db:
            self.assertEqual(recreated_db.search(limit=10), [])
        cloud_sync.sync_now(root=self.mac_b_home, key_provider=self.mac_b_keys)
        cloud_sync.sync_now(root=self.mac_a_home, key_provider=self.mac_a_keys)
        with library_db.LibraryDB(self.mac_b_home / "library.db") as db:
            self.assertEqual(len(db.search(limit=10)), 1)
        with library_db.LibraryDB(self.mac_a_home / "library.db") as db:
            self.assertEqual(len(db.search(limit=10)), 1)

        # R3: Unreadable secret (e.g. wrong/locked Keychain on Mac B) must NOT tombstone Mac A's secret!
        mac_a_store = secure_store.SecretStore(self.mac_a_home / "secure_sessions", key_provider=self.mac_a_keys)
        mac_a_store.save_secret("xhs_token", b"token-secret-xyz")
        cloud_sync.sync_now(root=self.mac_a_home, key_provider=self.mac_a_keys)
        cloud_sync.sync_now(root=self.mac_b_home, key_provider=self.mac_b_keys)
        # Corrupt local xhs_token.lgk on Mac B so load_secret raises; sync must skip tombstoning it.
        (self.mac_b_home / "secure_sessions" / "xhs_token.lgk").write_bytes(b"corrupt")
        res_b = cloud_sync.sync_now(root=self.mac_b_home, key_provider=self.mac_b_keys)
        self.assertTrue(any("skipped deletion propagation" in w for w in res_b["warnings"]))
        cloud_sync.sync_now(root=self.mac_a_home, key_provider=self.mac_a_keys)
        self.assertEqual(mac_a_store.load_secret("xhs_token"), b"token-secret-xyz")


class VersionParityUpgradeTests(unittest.TestCase):
    def test_installed_app_info_and_upgrade_check_reports_app_drift(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            app = Path(tmp) / "LinkGet.app"
            (app / "Contents").mkdir(parents=True)
            (app / "Contents" / "Info.plist").write_bytes(
                plistlib.dumps(
                    {
                        "CFBundleShortVersionString": "0.5.0",
                        "CFBundleVersion": "500",
                        "LinkGetGitCommit": "abcdef123456",
                        "LinkGetBuildChannel": "release",
                    }
                )
            )
            info = diagnostics.installed_app_info([app])
            self.assertTrue(info["installed"])
            self.assertEqual(info["version"], "0.5.0")
            self.assertEqual(info["git_commit"], "abcdef123456")
            self.assertEqual(info["channel"], "release")

            out = io.StringIO()
            err = io.StringIO()
            fake_release = update.ReleaseInfo(
                tag_name="v0.5.2",
                version="0.5.2",
                release_url="https://github.com/Popcornnnnnnnn/linkget/releases/tag/v0.5.2",
                wheel_url="https://example.invalid/linkget-0.5.2-py3-none-any.whl",
                app_zip_url="https://example.invalid/LinkGet-macOS-arm64.app.zip",
            )
            code = update.run_upgrade(
                ["--check", "--json"],
                current_version="0.5.1",
                cache_path=Path(tmp) / "update-check.json",
                fetch_fn=lambda timeout=10.0: fake_release,
                stdout=out,
                stderr=err,
                app_info_fn=lambda: info,
            )
            self.assertEqual(code, 0)
            payload = json.loads(out.getvalue())
            self.assertTrue(payload["update_available"])
            self.assertTrue(payload["app_installed"])
            self.assertEqual(payload["app_version"], "0.5.0")
            self.assertTrue(payload["app_update_available"])
            self.assertTrue(payload["app_version_drift"])

    def test_upgrade_updates_both_cli_and_app_in_lockstep(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            commands_run: list[list[str]] = []

            def fake_runner(cmd, check=False):
                commands_run.append(list(cmd))
                return subprocess.CompletedProcess(cmd, 0)

            fake_release = update.ReleaseInfo(
                tag_name="v0.5.2",
                version="0.5.2",
                release_url="https://github.com/Popcornnnnnnnn/linkget/releases/tag/v0.5.2",
                wheel_url="https://example.invalid/linkget-0.5.2-py3-none-any.whl",
                app_zip_url="https://example.invalid/LinkGet-macOS-arm64.app.zip",
            )
            fake_app = {
                "installed": True,
                "path": f"{tmp}/LinkGet.app",
                "version": "0.5.1",
                "build": "501",
                "git_commit": "1234567890ab",
                "channel": "release",
            }
            out = io.StringIO()
            err = io.StringIO()
            with mock.patch.object(update.sys, "platform", "darwin"):
                code = update.run_upgrade(
                    [],
                    current_version="0.5.1",
                    cache_path=Path(tmp) / "update-check.json",
                    fetch_fn=lambda timeout=10.0: fake_release,
                    runner=fake_runner,
                    stdout=out,
                    stderr=err,
                    file_path="/opt/homebrew/Cellar/linkget/0.5.1/libexec/linkget/update.py",
                    app_info_fn=lambda: fake_app,
                )
            self.assertEqual(code, 0, err.getvalue())
            self.assertEqual(commands_run[0], ["brew", "update"])
            self.assertEqual(commands_run[1], ["brew", "upgrade", "Popcornnnnnnnn/tap/linkget"])
            self.assertEqual(commands_run[2][-5:], ["install-menubar", "--upgrade", "--non-interactive", "--dest", tmp])

    def test_atomic_swap_app_replaces_existing_and_rolls_back_on_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp)
            target = dest / "LinkGet.app"
            target.mkdir()
            (target / "marker.txt").write_text("old", encoding="utf-8")

            staged = dest / "staged.app"
            staged.mkdir()
            (staged / "marker.txt").write_text("new", encoding="utf-8")

            with mock.patch.object(commands_onboarding, "_is_menubar_running", return_value=False):
                out = commands_onboarding._atomic_swap_app(staged, target, allow_upgrade=True, relaunch=False)
            self.assertEqual(out, target)
            self.assertEqual((target / "marker.txt").read_text(encoding="utf-8"), "new")

            # Rollback test when staged rename fails.
            missing_staged = dest / "does-not-exist.app"
            with mock.patch.object(commands_onboarding, "_is_menubar_running", return_value=False):
                with self.assertRaises(OSError):
                    commands_onboarding._atomic_swap_app(missing_staged, target, allow_upgrade=True, relaunch=False)
            self.assertTrue(target.is_dir())
            self.assertEqual((target / "marker.txt").read_text(encoding="utf-8"), "new")


if __name__ == "__main__":
    unittest.main()
