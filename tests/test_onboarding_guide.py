"""Offline unit tests for LinkGet bilingual onboarding, setup wizards, and error doctor."""
from __future__ import annotations

import errno
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from linkget import (
    failures,
    gdrive_backup,
    isolated_browser,
    onboarding_guide as og,
    secure_store,
    weixin_channels,
)


class _FakeBrowserSession:
    """In-memory stand-in for isolated_browser.BrowserSession."""

    def __init__(self, *, browser: str = "chrome", running_ticks: int = 2):
        self.browser = browser
        self.cdp_port = 9222
        self._running_ticks = running_ticks
        self.closed = False

    def is_running(self) -> bool:
        if self.closed:
            return False
        if self._running_ticks > 0:
            self._running_ticks -= 1
            return True
        return False

    def close(self, grace_seconds: float = 2.0) -> None:
        self.closed = True


class SetupGuidesCatalogTests(unittest.TestCase):
    def test_all_six_guides_present_bilingual_and_json_serializable(self):
        self.assertEqual(
            tuple(og.SETUP_GUIDES.keys()),
            ("weixin", "bilibili", "telegram", "gdrive", "pan", "menubar"),
        )
        bilingual = og.list_setup_guides(lang=None)
        self.assertEqual(len(bilingual), 6)
        encoded = json.dumps(bilingual, ensure_ascii=False)
        decoded = json.loads(encoded)
        self.assertEqual(len(decoded), 6)

        for topic in og.SETUP_TOPICS:
            guide = og.get_setup_guide(topic)
            for lang in ("zh", "en"):
                item = guide.to_dict(lang=lang)
                self.assertEqual(item["topic"], topic)
                self.assertEqual(item["lang"], lang)
                self.assertTrue(item["title"].strip())
                self.assertTrue(item["summary"].strip())
                self.assertTrue(item["estimated_time"].strip())
                self.assertTrue(item["expiry_note"].strip())
                self.assertTrue(item["quick_command"].strip())
                self.assertGreaterEqual(len(item["steps"]), 2)
                for step in item["steps"]:
                    self.assertTrue(step["title"].strip())
                    self.assertTrue(step["detail"].strip())
                rendered = og.render_setup_guide_text(topic, lang=lang)
                self.assertIn(item["title"], rendered)
                self.assertIn(item["quick_command"], rendered)

    def test_key_domain_details_in_each_guide(self):
        weixin_zh = og.render_setup_guide_text("weixin", lang="zh")
        weixin_en = og.render_setup_guide_text("weixin", lang="en")
        self.assertIn("F12", weixin_zh)
        self.assertIn("hy_token", weixin_zh)
        self.assertIn("Keychain", weixin_en)
        self.assertIn(og.YUANBAO_LOGIN_URL, weixin_en)

        bili_zh = og.render_setup_guide_text("bilibili", lang="zh")
        bili_en = og.render_setup_guide_text("bilibili", lang="en")
        self.assertIn("云视听小电视", bili_zh)
        self.assertIn("180", bili_zh)
        self.assertIn("4K", bili_en)
        self.assertIn("15", bili_en)

        tg_zh = og.render_setup_guide_text("telegram", lang="zh")
        tg_en = og.render_setup_guide_text("telegram", lang="en")
        self.assertIn(og.TELEGRAM_APPS_URL, tg_zh)
        self.assertIn("不是手机短信", tg_zh)
        self.assertIn("NOT via SMS", tg_en)
        self.assertIn("Telegram", tg_en)
        self.assertIn("api_id", tg_en)
        self.assertIn("api_hash", tg_en)

        gdrive = og.get_setup_guide("gdrive")
        self.assertEqual(len(gdrive.steps), 6)
        gdrive_en = og.render_setup_guide_text("gdrive", lang="en")
        self.assertIn(og.GOOGLE_CLOUD_CONSOLE_URL, gdrive_en)
        self.assertIn("Test users", gdrive_en)
        self.assertIn("Desktop app", gdrive_en)
        self.assertIn("PKCE", gdrive_en)

        pan = og.get_setup_guide("pan")
        self.assertFalse(pan.requires_api_registration)
        pan_en = og.render_setup_guide_text("pan", lang="en")
        self.assertIn("Baidu", pan_en)
        self.assertIn("Quark", pan_en)
        self.assertIn("123Pan", pan_en)
        self.assertIn("PikPak", pan_en)
        self.assertIn("Mega", pan_en)

        menubar_en = og.render_setup_guide_text("menubar", lang="en")
        self.assertIn("linkget install-menubar", menubar_en)
        self.assertIn("Notifications", menubar_en)

    def test_topic_aliases_and_unknown_topic(self):
        self.assertEqual(og.get_setup_guide("wechat").topic, "weixin")
        self.assertEqual(og.get_setup_guide("bili").topic, "bilibili")
        self.assertEqual(og.get_setup_guide("tg").topic, "telegram")
        self.assertEqual(og.get_setup_guide("google-drive").topic, "gdrive")
        self.assertEqual(og.get_setup_guide("baidu").topic, "pan")
        self.assertEqual(og.get_setup_guide("menu-bar").topic, "menubar")
        with self.assertRaises(ValueError):
            og.get_setup_guide("nonexistent-topic")


class WeixinYuanbaoBrowserLoginTests(unittest.TestCase):
    def test_success_captures_hy_token_and_encrypts_in_secret_store(self):
        with tempfile.TemporaryDirectory() as tmp:
            store_dir = Path(tmp) / "secrets"
            key_provider = secure_store.MemoryKeyProvider()
            session = _FakeBrowserSession(browser="chrome", running_ticks=2)
            launched_urls: list[str] = []
            ticks = [0.0]

            def fake_launch(url, **kwargs):
                launched_urls.append(url)
                return session

            def fake_read_cookies(domains, **kwargs):
                self.assertEqual(tuple(domains), ("yuanbao.tencent.com",))
                return [
                    isolated_browser.BrowserCookie(
                        name="other_cookie",
                        value="abc",
                        domain=".yuanbao.tencent.com",
                    ),
                    isolated_browser.BrowserCookie(
                        name="hy_token",
                        value="hy_live_secret_token_998877",
                        domain=".yuanbao.tencent.com",
                        http_only=True,
                        secure=True,
                    ),
                ]

            def fake_sleep(dt):
                ticks[0] += dt

            result = og.login_weixin_yuanbao_browser(
                secret_store_root=store_dir,
                key_provider=key_provider,
                launch_fn=fake_launch,
                read_cookies_fn=fake_read_cookies,
                sleep_fn=fake_sleep,
                monotonic_fn=lambda: ticks[0],
                account_check_fn=lambda cookies: "valid",
                poll_interval=0.5,
                timeout_seconds=10.0,
                lang="en",
            )

            self.assertTrue(result.ok)
            self.assertTrue(result.has_hy_token)
            self.assertTrue(session.closed)
            self.assertEqual(launched_urls, [og.YUANBAO_LOGIN_URL])
            self.assertIsNotNone(result.stored_path)
            self.assertNotIn("hy_live_secret_token_998877", json.dumps(result.to_dict()))

            stored_file = Path(result.stored_path)  # type: ignore[arg-type]
            raw_bytes = stored_file.read_bytes()
            self.assertTrue(raw_bytes.startswith(secure_store.ENVELOPE_MAGIC))
            self.assertNotIn(b"hy_live_secret_token_998877", raw_bytes)

            loaded = og.load_weixin_yuanbao_token(
                secret_store_root=store_dir,
                key_provider=key_provider,
            )
            self.assertEqual(loaded, "hy_live_secret_token_998877")

    def test_missing_hy_token_returns_diagnosis_and_writes_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            store_dir = Path(tmp) / "secrets"
            key_provider = secure_store.MemoryKeyProvider()
            session = _FakeBrowserSession(browser="edge", running_ticks=0)

            result = og.login_weixin_yuanbao_browser(
                secret_store_root=store_dir,
                key_provider=key_provider,
                launch_fn=lambda url, **kw: session,
                read_cookies_fn=lambda domains, **kw: [
                    isolated_browser.BrowserCookie(
                        name="visitor_id",
                        value="anon-123",
                        domain="yuanbao.tencent.com",
                    )
                ],
                lang="zh",
            )

            self.assertFalse(result.ok)
            self.assertFalse(result.has_hy_token)
            self.assertIsNone(result.stored_path)
            self.assertIsNotNone(result.diagnosis)
            self.assertEqual(result.diagnosis["code"], "weixin_hy_token_missing")  # type: ignore[index]
            self.assertFalse(store_dir.exists())

    def test_rejects_hy_token_from_unrelated_domain_or_expired_cookie(self):
        with tempfile.TemporaryDirectory() as tmp:
            store_dir = Path(tmp) / "secrets"
            key_provider = secure_store.MemoryKeyProvider()
            session = _FakeBrowserSession(browser="brave", running_ticks=0)

            result = og.login_weixin_yuanbao_browser(
                secret_store_root=store_dir,
                key_provider=key_provider,
                launch_fn=lambda url, **kw: session,
                read_cookies_fn=lambda domains, **kw: [
                    isolated_browser.BrowserCookie(
                        name="hy_token",
                        value="wrong_domain_token",
                        domain="evil.example.com",
                    ),
                    isolated_browser.BrowserCookie(
                        name="hy_token",
                        value="expired_token",
                        domain="yuanbao.tencent.com",
                        expires=1.0,
                    ),
                ],
                lang="en",
            )
            self.assertFalse(result.ok)
            self.assertFalse(result.has_hy_token)

    def test_live_cdp_polling_auto_closes_macos_browser_and_saves_three_cookie_bundle(self):
        class _NeverExitSession:
            """Simulates macOS Chrome staying alive even after the user clicks red ×."""

            def __init__(self):
                self.browser = "chrome"
                self.cdp_port = 19222
                self.closed = False

            def is_running(self) -> bool:
                return not self.closed

            def close(self, grace_seconds: float = 2.0) -> None:
                self.closed = True

        with tempfile.TemporaryDirectory() as tmp:
            store_dir = Path(tmp) / "secrets"
            kp = secure_store.MemoryKeyProvider()
            session = _NeverExitSession()
            ticks = [0.0]
            poll_count = [0]

            def fake_live_read(domains, *, cdp_port=None, browser=None):
                self.assertEqual(cdp_port, 19222)
                poll_count[0] += 1
                if poll_count[0] < 3:
                    return []
                return [
                    isolated_browser.BrowserCookie(name="hy_token", value="tok_live_99", domain=".yuanbao.tencent.com", http_only=True, secure=True),
                    isolated_browser.BrowserCookie(name="hy_user", value="user_live_88", domain=".yuanbao.tencent.com", secure=True),
                    isolated_browser.BrowserCookie(name="hy_source", value="web", domain=".yuanbao.tencent.com", secure=True),
                ]

            def fail_post_close_read(*args, **kwargs):
                raise AssertionError("Post-close headless read should not run when live CDP already captured the bundle")

            def fake_sleep(dt):
                ticks[0] += dt

            res = og.login_weixin_yuanbao_browser(
                secret_store_root=store_dir,
                key_provider=kp,
                launch_fn=lambda url, **kw: session,
                live_read_cookies_fn=fake_live_read,
                read_cookies_fn=fail_post_close_read,
                sleep_fn=fake_sleep,
                monotonic_fn=lambda: ticks[0],
                account_check_fn=lambda cookies: "valid",
                poll_interval=1.2,
                timeout_seconds=60.0,
                lang="en",
            )

            self.assertTrue(res.ok)
            self.assertTrue(session.closed)
            self.assertEqual(poll_count[0], 3)
            self.assertTrue(res.has_hy_token)
            self.assertTrue(res.has_hy_user)
            self.assertTrue(res.has_hy_source)
            self.assertNotIn("tok_live_99", json.dumps(res.to_dict()))
            self.assertNotIn("user_live_88", json.dumps(res.to_dict()))

            bundle = og.load_weixin_yuanbao_cookies(secret_store_root=store_dir, key_provider=kp)
            self.assertEqual(
                bundle,
                {"hy_token": "tok_live_99", "hy_user": "user_live_88", "hy_source": "web"},
            )
            # Also verify raw decrypted payload includes cookie_header
            store = secure_store.SecretStore(store_dir, key_provider=kp)
            raw_record = json.loads(store.load_secret(og.WEIXIN_YUANBAO_SECRET_NAME).decode("utf-8"))
            self.assertEqual(raw_record["cookie_header"], "hy_token=tok_live_99; hy_user=user_live_88; hy_source=web")
            self.assertEqual(raw_record["cookies"], bundle)

    def _yuanbao_cookies(self, token):
        return [
            isolated_browser.BrowserCookie(name=name, value=value, domain=".yuanbao.tencent.com")
            for name, value in (("hy_token", token), ("hy_user", "u1"), ("hy_source", "web"))
        ]

    def test_guest_identity_with_all_three_cookies_is_not_a_sign_in(self):
        for account in ("guest", "invalid", "unverified"):
            with self.subTest(account=account), tempfile.TemporaryDirectory() as tmp:
                session = _FakeBrowserSession(running_ticks=3)
                arguments = dict(
                    secret_store_root=Path(tmp) / "secrets",
                    key_provider=secure_store.MemoryKeyProvider(),
                    read_cookies_fn=lambda domains, **kw: self._yuanbao_cookies("guest-token"),
                    account_check_fn=lambda cookies: account,
                    lang="en",
                )
                opened = og.login_weixin_yuanbao_browser(
                    launch_fn=lambda url, **kw: session, sleep_fn=lambda _s: None, **arguments,
                )
                imported = og.import_weixin_yuanbao_from_profile(**arguments)
                for result in (opened, imported):
                    self.assertFalse(result.ok)
                    self.assertEqual(result.account_state, account)
                    self.assertIsNone(result.stored_path)
                self.assertTrue(session.closed)
                self.assertFalse((Path(tmp) / "secrets").exists())

    def test_window_stays_open_until_the_guest_becomes_a_member(self):
        with tempfile.TemporaryDirectory() as tmp:
            store_dir, kp = Path(tmp) / "secrets", secure_store.MemoryKeyProvider()
            tokens = iter(["guest-token"] * 4 + ["member-token"] * 4)
            checked = []

            def check(cookies):
                checked.append(cookies["hy_token"])
                return "valid" if cookies["hy_token"] == "member-token" else "guest"

            result = og.login_weixin_yuanbao_browser(
                secret_store_root=store_dir,
                key_provider=kp,
                launch_fn=lambda url, **kw: _FakeBrowserSession(running_ticks=50),
                live_read_cookies_fn=lambda domains, **kw: self._yuanbao_cookies(next(tokens)),
                read_cookies_fn=lambda *a, **kw: self.fail("the confirmed live session is enough"),
                sleep_fn=lambda _s: None,
                account_check_fn=check,
                lang="en",
            )
            self.assertTrue(result.ok)
            self.assertEqual(checked, ["guest-token", "member-token"])
            self.assertEqual(og.load_weixin_yuanbao_token(secret_store_root=store_dir, key_provider=kp), "member-token")

    def test_import_weixin_yuanbao_from_profile_without_reopening_window(self):
        with tempfile.TemporaryDirectory() as tmp:
            store_dir = Path(tmp) / "secrets"
            kp = secure_store.MemoryKeyProvider()

            ok_res = og.import_weixin_yuanbao_from_profile(
                browser="chrome",
                secret_store_root=store_dir,
                key_provider=kp,
                read_cookies_fn=lambda domains, **kw: [
                    isolated_browser.BrowserCookie(name="hy_token", value="imp_tok_1", domain="yuanbao.tencent.com"),
                    isolated_browser.BrowserCookie(name="hy_user", value="imp_user_2", domain="yuanbao.tencent.com"),
                    isolated_browser.BrowserCookie(name="hy_source", value="web", domain="yuanbao.tencent.com"),
                ],
                account_check_fn=lambda cookies: "valid",
                lang="en",
            )
            self.assertTrue(ok_res.ok)
            self.assertTrue(ok_res.has_hy_token)
            self.assertTrue(ok_res.has_hy_user)
            self.assertTrue(ok_res.has_hy_source)
            self.assertEqual(
                og.load_weixin_yuanbao_cookies(secret_store_root=store_dir, key_provider=kp),
                {"hy_token": "imp_tok_1", "hy_user": "imp_user_2", "hy_source": "web"},
            )

            empty_res = og.import_weixin_yuanbao_from_profile(
                browser="chrome",
                secret_store_root=Path(tmp) / "empty_secrets",
                key_provider=kp,
                read_cookies_fn=lambda domains, **kw: [],
                lang="zh",
            )
            self.assertFalse(empty_res.ok)
            self.assertFalse(empty_res.has_hy_token)
            self.assertEqual(empty_res.diagnosis["code"], "weixin_hy_token_missing")  # type: ignore[index]


class TelegramAndGDriveValidationTests(unittest.TestCase):
    def test_telegram_credential_validation_and_encrypted_storage(self):
        api_id, api_hash = og.validate_telegram_credentials(" 12345678 ", "0123456789ABCDEF0123456789abcdef")
        self.assertEqual(api_id, 12345678)
        self.assertEqual(api_hash, "0123456789abcdef0123456789abcdef")

        for bad_id in (True, False, 0, -5, "", "abc123", "123 456"):
            with self.assertRaises(ValueError):
                og.validate_telegram_credentials(bad_id, "0123456789abcdef0123456789abcdef")  # type: ignore[arg-type]

        for bad_hash in ("", "short", "g" * 32, "0" * 31, "0" * 33, 12345):
            with self.assertRaises(ValueError):
                og.validate_telegram_credentials(12345, bad_hash)  # type: ignore[arg-type]

        with tempfile.TemporaryDirectory() as tmp:
            store_dir = Path(tmp) / "secrets"
            kp = secure_store.MemoryKeyProvider()
            raw_hash = "abcdef0123456789abcdef0123456789"
            saved = og.save_telegram_credentials(
                "246810",
                raw_hash,
                secret_store_root=store_dir,
                key_provider=kp,
            )
            self.assertTrue(saved["ok"])
            self.assertEqual(saved["api_id"], 246810)
            self.assertEqual(saved["api_hash_masked"], "****6789")
            self.assertNotIn(raw_hash, json.dumps(saved))

            raw_disk = Path(saved["stored_path"]).read_bytes()
            self.assertTrue(raw_disk.startswith(secure_store.ENVELOPE_MAGIC))
            self.assertNotIn(raw_hash.encode("utf-8"), raw_disk)

            loaded = og.load_telegram_credentials(secret_store_root=store_dir, key_provider=kp)
            self.assertEqual(loaded, {"api_id": 246810, "api_hash": raw_hash})

    def test_telegram_builtin_credential_skip_detection(self):
        with tempfile.TemporaryDirectory() as tmp:
            missing_bin = Path(tmp) / "does-not-exist"
            res_missing = og.detect_pan_engine_telegram_builtin(binary_path=missing_bin, env={})
            self.assertFalse(res_missing["available"])
            self.assertFalse(res_missing["binary_found"])
            self.assertFalse(res_missing["skip_api_wizard"])

            fake_bin = Path(tmp) / "linkget-pan"
            fake_bin.write_text("#!/bin/sh\n", encoding="utf-8")

            res_no_builtin = og.detect_pan_engine_telegram_builtin(
                binary_path=fake_bin,
                probe_fn=lambda _p: {"version": "0.2.0", "telegram_builtin_credentials": False},
                env={},
            )
            self.assertFalse(res_no_builtin["available"])
            self.assertTrue(res_no_builtin["binary_found"])

            res_builtin = og.detect_pan_engine_telegram_builtin(
                binary_path=fake_bin,
                probe_fn=lambda _p: "linkget-pan 0.3.0 telegram_builtin=true",
                env={},
            )
            self.assertTrue(res_builtin["available"])
            self.assertTrue(res_builtin["skip_api_wizard"])
            self.assertEqual(res_builtin["source"], "pan_engine_builtin")

            wizard_out = og.run_feature_wizard(
                "telegram",
                lang="en",
                non_interactive=True,
                as_json=True,
                pan_binary_path=fake_bin,
                pan_builtin_probe_fn=lambda _p: {"telegram_builtin_credentials": True},
                secret_store_root=Path(tmp) / "sec",
                env={},
            )
            self.assertTrue(wizard_out["skip_api_wizard"])
            self.assertTrue(wizard_out["ready"])
            self.assertEqual(wizard_out["next_command"], "linkget tg login --qr")

    def test_gdrive_client_json_validator_and_token_encryption(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            valid_json = root / "client_secret.json"
            valid_json.write_text(
                json.dumps(
                    {
                        "installed": {
                            "client_id": "12345-abc.apps.googleusercontent.com",
                            "client_secret": "GOCSPX-demo-secret",
                            "auth_uri": "https://accounts.google.com/o/oauth2/auth",
                            "token_uri": "https://oauth2.googleapis.com/token",
                            "redirect_uris": ["http://localhost"],
                        }
                    }
                ),
                encoding="utf-8",
            )
            report = og.validate_gdrive_client_json(valid_json)
            self.assertTrue(report["valid"])
            self.assertEqual(report["client_type"], "installed")
            self.assertTrue(report["has_client_secret"])
            self.assertEqual(report["warnings"], [])

            # Web application client JSON must be rejected with plain-language guidance
            web_json = root / "web_client.json"
            web_json.write_text(
                json.dumps({"web": {"client_id": "999.apps.googleusercontent.com"}}),
                encoding="utf-8",
            )
            with self.assertRaises(ValueError) as ctx:
                og.validate_gdrive_client_json(web_json)
            self.assertIn("Desktop app", str(ctx.exception))

            # Symlink must be rejected
            symlink_json = root / "link.json"
            symlink_json.symlink_to(valid_json)
            with self.assertRaises(ValueError):
                og.validate_gdrive_client_json(symlink_json)

            # Disallowed auth_uri host must be rejected
            with self.assertRaises(ValueError):
                og.validate_gdrive_client_json(
                    {
                        "installed": {
                            "client_id": "123.apps.googleusercontent.com",
                            "auth_uri": "https://evil.example.com/auth",
                            "token_uri": "https://oauth2.googleapis.com/token",
                        }
                    }
                )

            # Feature wizard with client_secret_path builds PKCE URL without blocking
            saved_prefs: dict = {}
            wiz = og.run_feature_wizard(
                "gdrive",
                lang="zh",
                non_interactive=True,
                as_json=True,
                client_secret_path=valid_json,
                secret_store_root=root / "sec",
                set_preferences_fn=lambda **kw: saved_prefs.update(kw),
                env={},
            )
            self.assertTrue(wiz["ok"])
            self.assertIn("https://accounts.google.com/", wiz["authorization_url"])
            self.assertEqual(wiz["scope"], gdrive_backup.GDRIVE_SCOPE)
            self.assertIn("gdrive_client_secret", saved_prefs)

            # Token encryption via SecretStore
            kp = secure_store.MemoryKeyProvider()
            tok_res = og.save_gdrive_token(
                {"access_token": "ya29.super-secret-access", "refresh_token": "1//refresh-secret"},
                secret_store_root=root / "sec",
                key_provider=kp,
            )
            self.assertTrue(tok_res["ok"])
            self.assertTrue(tok_res["has_refresh_token"])
            disk_bytes = Path(tok_res["stored_path"]).read_bytes()
            self.assertTrue(disk_bytes.startswith(secure_store.ENVELOPE_MAGIC))
            self.assertNotIn(b"ya29.super-secret-access", disk_bytes)


class NonInteractiveWizardTests(unittest.TestCase):
    def test_first_run_non_interactive_json_never_blocks_and_detects_proxy_and_tools(self):
        scutil_sample = """
        <dictionary> {
          HTTPEnable : 1
          HTTPPort : 7890
          HTTPProxy : 127.0.0.1
          HTTPSEnable : 1
          HTTPSPort : 7890
          HTTPSProxy : 127.0.0.1
          SOCKSEnable : 1
          SOCKSPort : 7891
          SOCKSProxy : 127.0.0.1
        }
        """

        def fail_if_input_called(_prompt: str = "") -> str:
            raise AssertionError("Non-interactive wizard must NEVER block on stdin!")

        fake_tools = {
            "ffmpeg": "/opt/homebrew/bin/ffmpeg",
            "yt-dlp": "/opt/homebrew/bin/yt-dlp",
            "gallery-dl": None,
            "deno": "/opt/homebrew/bin/deno",
            "go": "/opt/homebrew/bin/go",
            "swift": "/usr/bin/swift",
        }

        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch("builtins.input", side_effect=fail_if_input_called):
                result = og.run_first_run_setup(
                    lang="zh",
                    non_interactive=True,
                    as_json=True,
                    env_kwargs={
                        "which_fn": lambda name: fake_tools.get(name),
                        "scutil_output": scutil_sample,
                        "env": {},
                        "secret_store_root": Path(tmp) / "secrets",
                        "pan_binary_path": Path(tmp) / "no-pan",
                        "menubar_app_path": Path(tmp) / "NoMenuBar.app",
                        "preferences_fn": lambda: {},
                    },
                )

        # Must be strictly JSON-serializable
        encoded = json.dumps(result, ensure_ascii=False)
        parsed = json.loads(encoded)
        self.assertEqual(parsed["schema_version"], 1)
        self.assertTrue(parsed["ok"])
        self.assertEqual(parsed["mode"], "non_interactive")
        self.assertTrue(parsed["ready"])
        self.assertTrue(parsed["environment"]["proxy"]["detected"])
        self.assertEqual(parsed["environment"]["proxy"]["source"], "macos")
        self.assertEqual(parsed["environment"]["proxy"]["redacted_url"], "http://127.0.0.1:7890")
        self.assertEqual(set(parsed["environment"]["tools"].keys()), {"ffmpeg", "yt-dlp", "gallery-dl", "deno", "go", "swift"})
        self.assertEqual(len(parsed["guides"]), 6)

    def test_first_run_interactive_folder_selection_persists_preference(self):
        answers = iter(["2", "~/Downloads/LinkGetTest"])
        saved: dict = {}
        with tempfile.TemporaryDirectory() as tmp:
            res = og.run_first_run_setup(
                lang="en",
                non_interactive=False,
                as_json=False,
                input_fn=lambda _prompt: next(answers),
                output_fn=lambda _line: None,
                set_preferences_fn=lambda **kw: saved.update(kw),
                env_kwargs={
                    "which_fn": lambda name: f"/usr/bin/{name}",
                    "scutil_output": "",
                    "env": {},
                    "secret_store_root": Path(tmp) / "secrets",
                    "pan_binary_path": Path(tmp) / "no-pan",
                    "menubar_app_path": Path(tmp) / "NoMenuBar.app",
                    "preferences_fn": lambda: {},
                },
            )
        self.assertEqual(res["mode"], "interactive")
        self.assertEqual(res["destination"]["mode"], "folder")
        self.assertTrue(res["destination"]["path"].endswith("Downloads/LinkGetTest"))
        self.assertEqual(saved["destination"], res["destination"])
        self.assertTrue(saved["setup"])

    def test_all_six_feature_wizards_non_interactive_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            for topic in og.SETUP_TOPICS:
                out = og.run_feature_wizard(
                    topic,
                    lang="en",
                    non_interactive=True,
                    as_json=True,
                    secret_store_root=Path(tmp) / "secrets",
                    pan_binary_path=Path(tmp) / "no-pan",
                    env={},
                )
                dumped = json.dumps(out, ensure_ascii=False)
                self.assertIn(topic, dumped)
                self.assertEqual(out["topic"], topic)
                self.assertEqual(out["mode"], "non_interactive")
                self.assertTrue(out["next_command"])

    def test_missing_required_tools_and_proxy_password_redaction(self):
        with tempfile.TemporaryDirectory() as tmp:
            res = og.run_first_run_setup(
                lang="zh",
                non_interactive=True,
                as_json=True,
                env_kwargs={
                    "which_fn": lambda _name: None,
                    "scutil_output": "",
                    "env": {"HTTPS_PROXY": "http://alice:TopSecretProxyPass@127.0.0.1:7890"},
                    "secret_store_root": Path(tmp) / "secrets",
                    "pan_binary_path": Path(tmp) / "no-pan",
                    "menubar_app_path": Path(tmp) / "NoMenuBar.app",
                    "preferences_fn": lambda: {},
                },
            )
            serialized = json.dumps(res, ensure_ascii=False)
            self.assertNotIn("TopSecretProxyPass", serialized)
            self.assertFalse(res["ready"])
            self.assertEqual(set(res["environment"]["missing_required_tools"]), {"ffmpeg", "yt-dlp"})
            self.assertEqual(res["environment"]["proxy"]["redacted_url"], "http://***@127.0.0.1:7890")
            required_cmds = {
                item["command"]
                for item in res["recommended_actions"]
                if item["priority"] == "required"
            }
            self.assertEqual(required_cmds, {"brew install ffmpeg", "brew install yt-dlp"})

    def test_feature_wizards_interactive_weixin_and_telegram_save_encrypted(self):
        with tempfile.TemporaryDirectory() as tmp:
            store_dir = Path(tmp) / "secrets"
            kp = secure_store.MemoryKeyProvider()

            # Weixin feature wizard with injected browser mocks
            session = _FakeBrowserSession(browser="chrome", running_ticks=0)
            account = mock.patch.object(weixin_channels, "check_yuanbao_account", return_value="valid")
            account.start()
            self.addCleanup(account.stop)
            wx_out = og.run_feature_wizard(
                "weixin",
                lang="zh",
                non_interactive=False,
                as_json=False,
                secret_store_root=store_dir,
                key_provider=kp,
                launch_fn=lambda url, **kw: session,
                read_cookies_fn=lambda domains, **kw: [
                    isolated_browser.BrowserCookie(
                        name="hy_token",
                        value="hy_wizard_tok_123",
                        domain="yuanbao.tencent.com",
                    )
                ],
                input_fn=lambda _p: "",
                output_fn=lambda _s: None,
                pan_binary_path=Path(tmp) / "no-pan",
                env={},
            )
            self.assertTrue(wx_out["ok"])
            self.assertTrue(wx_out["ready"])
            self.assertIn("saved_weixin_hy_token_encrypted", wx_out["actions_taken"])
            self.assertEqual(
                og.load_weixin_yuanbao_token(secret_store_root=store_dir, key_provider=kp),
                "hy_wizard_tok_123",
            )

            # Telegram feature wizard interactive prompt without builtin credentials
            tg_answers = iter(["987654", "0123456789abcdef0123456789abcdef"])
            tg_out = og.run_feature_wizard(
                "telegram",
                lang="en",
                non_interactive=False,
                as_json=False,
                secret_store_root=store_dir,
                key_provider=kp,
                input_fn=lambda _p: next(tg_answers),
                output_fn=lambda _s: None,
                pan_binary_path=Path(tmp) / "no-pan",
                env={},
            )
            self.assertTrue(tg_out["ok"])
            self.assertTrue(tg_out["ready"])
            self.assertFalse(tg_out["skip_api_wizard"])
            self.assertIn("saved_telegram_credentials_encrypted", tg_out["actions_taken"])
            self.assertEqual(
                og.load_telegram_credentials(secret_store_root=store_dir, key_provider=kp),
                {"api_id": 987654, "api_hash": "0123456789abcdef0123456789abcdef"},
            )


class HumanErrorDoctorTests(unittest.TestCase):
    def test_all_real_world_error_patterns_zh_and_en(self):
        cases: list[tuple[object, str | None, str]] = [
            (TimeoutError("Connection timed out"), "https://www.youtube.com/watch?v=abc", "proxy_gfw_timeout"),
            ("ProxyError: SOCKS5 connection refused", "https://t.me/somechannel/1", "proxy_gfw_timeout"),
            (weixin_channels.ChannelsAuthRequiredError("Missing hy_token"), "https://weixin.qq.com/sph/abc", "weixin_hy_token_missing"),
            ("Yuanbao API 401: hy_token expired", "https://yuanbao.tencent.com", "weixin_hy_token_expired"),
            ("Bilibili 4K HDR requires VIP login (-101)", "https://www.bilibili.com/video/BV1xx", "bilibili_vip_or_4k_login"),
            ("Douyin slider captcha verification required (429)", "https://www.douyin.com/video/123", "douyin_rate_limit_captcha"),
            ("ERROR: This video is DRM protected (Widevine)", "https://example.com/watch", "drm_encrypted_video"),
            (failures.PhotosVerificationPending("Enable Photos > Settings > General > Copy items to the Photos library"), None, "photos_copy_items_unchecked"),
            ("Could not identify a single open Photos library", None, "photos_library_unavailable"),
            ("FLOOD_WAIT_42: Too many attempts on Telegram", "https://t.me/channel/9", "telegram_flood_wait"),
            ("telegram: explicit api_id and api_hash are required", None, "telegram_api_credentials_missing"),
            ("JSON-RPC error -32005: Private 1:1 Telegram DMs are refused", "tg://user?id=42", "telegram_private_dm_refused"),
            ("JSON-RPC error -32603: baidu: your Baidu Netdisk is out of space, so the shared file cannot be copied to it", "https://pan.baidu.com/s/1abc", "baidu_drive_full"),
            ("JSON-RPC error -32603: baidu: Baidu refused to copy the shared file to your drive (code 111) operation", "https://pan.baidu.com/s/1abc", "baidu_copy_refused"),
            ("baidu: Baidu refused to copy the shared file to your drive (code 4) too many attempts, vcode", "https://pan.baidu.com/s/1abc", "baidu_copy_refused"),
            ("baidu_copy_refused", None, "baidu_copy_refused"),
            ("baidu_drive_full", None, "baidu_drive_full"),
            ("Baidu Netdisk errno -20 vcode captcha triggered", "https://pan.baidu.com/s/1abc", "baidu_captcha_or_svip_slow"),
            ("JSON-RPC error -32004: PanPasscodeRequiredError missing 提取码", "https://pan.baidu.com/s/1abc", "pan_passcode_required"),
            ("ERROR: Unable to extract uploader id; please update yt-dlp", "https://www.youtube.com/watch?v=xyz", "ytdlp_outdated_extractor"),
            ("HTTP Error 403: Forbidden", "https://www.youtube.com/watch?v=xyz", "ytdlp_outdated_extractor"),
            ("Error 403: access_denied - app has not completed the Google verification", "https://accounts.google.com/o/oauth2/v2/auth", "gdrive_test_user_blocked"),
            (gdrive_backup.GDriveAuthError("invalid_grant: token expired"), None, "gdrive_auth_missing_or_expired"),
            ("Audio downloads need ffmpeg and ffprobe (not found)", None, "missing_dependency_tool"),
            ("PanBinaryNotFoundError: linkget-pan binary not built", None, "missing_dependency_tool"),
            (OSError(errno.ENOSPC, "No space left on device"), None, "disk_space_or_permission"),
            (isolated_browser.BrowserNotFoundError("No supported browser executable found"), None, "browser_not_found_or_permission"),
            (failures.Failure("login_required", "Login required", "Please sign in", "connect"), "https://x.com/user/status/1", "generic_login_required_or_expired"),
            (RuntimeError("No downloadable media on this X post or its direct quote."), "https://x.com/user/status/1", "no_media_found"),
            (RuntimeError("No photos or videos were downloaded from this post."), None, "no_media_found"),
            ("No audio was downloaded from this post.", None, "no_media_found"),
            ("No downloadable media streams were detected on this page.", None, "no_media_found"),
            ("HTTP Error 404: Video unavailable or deleted", "https://example.com/post/1", "media_unavailable_or_deleted"),
            ("HTTP Error 429: Too Many Requests", "https://example.com/feed", "generic_rate_limit"),
            ("Connection reset by peer", "https://www.bilibili.com/video/BV1xx", "generic_network_error"),
            ("Some completely opaque internal glitch", None, "unknown_error"),
        ]

        seen_codes: set[str] = set()
        for err, url, expected_code in cases:
            for lang in ("zh", "en"):
                diag = og.explain_error_for_human(err, url=url, lang=lang)
                self.assertIsInstance(diag, og.HumanDiagnosis)
                self.assertEqual(diag.code, expected_code, f"Failed for {err!r} (lang={lang})")
                self.assertTrue(diag.title.strip())
                self.assertTrue(diag.plain_reason.strip())
                self.assertIsInstance(diag.steps, list)
                self.assertGreaterEqual(len(diag.steps), 1)
                self.assertIsInstance(diag.retryable, bool)
                # Ensure JSON-serializable
                json.dumps(diag.to_dict(), ensure_ascii=False)
            seen_codes.add(expected_code)

        # Verify >18 distinct diagnosis codes were exercised (all are listed in DIAGNOSIS_CODES)
        self.assertGreaterEqual(len(seen_codes), 22)
        self.assertEqual(seen_codes, set(og.DIAGNOSIS_CODES))

    def test_telegram_flood_wait_mentions_seconds_and_generic_login_infers_site(self):
        diag_en = og.explain_error_for_human("FLOOD_WAIT_42", lang="en")
        self.assertEqual(diag_en.code, "telegram_flood_wait")
        self.assertIn("42", diag_en.plain_reason)
        self.assertTrue(diag_en.retryable)

        diag_x = og.explain_error_for_human("login_required", url="https://x.com/foo/status/123", lang="en")
        self.assertEqual(diag_x.code, "generic_login_required_or_expired")
        self.assertEqual(diag_x.suggested_command, "linkget auth x")

        diag_pan = og.explain_error_for_human("PanBinaryNotFoundError: linkget-pan not found", lang="en")
        self.assertEqual(diag_pan.suggested_command, og.pan_client.helper_setup_command())

    def test_secret_redaction_never_leaks_credentials_or_tokens(self):
        secrets = [
            "HY_SECRET_TOKEN_XYZ987",
            "SESSDATA_SECRET_VALUE_456",
            "0123456789abcdef0123456789abcdef",
            "eyJhbGciOiJIUzI1NiJ9.supersecret.payload",
            "supersecretproxypass",
            "MegaFragmentKeySecret999",
            "GOCSPX-top-secret-client",
        ]
        dirty_error = (
            f"HTTP 401 failed at https://user:{secrets[4]}@proxy.local:8080 "
            f"and https://mega.nz/file/abc#{secrets[5]} "
            f"with hy_token={secrets[0]} SESSDATA={secrets[1]} "
            f"api_hash={secrets[2]} client_secret={secrets[6]}\n"
            f"Authorization: Bearer {secrets[3]}\n"
            f"Cookie: hy_token={secrets[0]}; other_secret=hidden123"
        )

        redacted = og.redact_sensitive_text(dirty_error)
        for secret in secrets:
            self.assertNotIn(secret, redacted)
        self.assertNotIn("hidden123", redacted)

        for lang in ("zh", "en"):
            diag = og.explain_error_for_human(
                dirty_error,
                url=f"https://yuanbao.tencent.com/api/parse?hy_token={secrets[0]}",
                lang=lang,
            )
            serialized = json.dumps(diag.to_dict(), ensure_ascii=False)
            for secret in secrets:
                self.assertNotIn(secret, serialized)
            self.assertNotIn("hidden123", serialized)

    def test_redact_handles_punctuated_and_invalid_url_ports_without_crashing(self):
        samples = [
            ("ProxyError(http://user:secret@proxy.local:8080)", "secret", "proxy_gfw_timeout"),
            ("Failed via https://user:secret@127.0.0.1:7890, retrying", "secret", "unknown_error"),
            ("Bad port https://user:secret@example.com:99999/path", "secret", "unknown_error"),
            ("IPv6 ok http://[::1]:8080) and http://[::1].", None, "unknown_error"),
        ]
        for text, secret, expected_code in samples:
            redacted = og.redact_sensitive_text(text)
            if secret:
                self.assertNotIn(secret, redacted)
            diag = og.explain_error_for_human(text, lang="en")
            self.assertEqual(diag.code, expected_code)
            if secret:
                self.assertNotIn(secret, json.dumps(diag.to_dict()))

        self.assertEqual(
            og.redact_sensitive_text("ProxyError(http://user:secret@proxy.local:8080)"),
            "ProxyError(http://***@proxy.local:8080)",
        )
        self.assertEqual(
            og.redact_sensitive_text("Failed via https://user:secret@127.0.0.1:7890, retrying"),
            "Failed via https://***@127.0.0.1:7890, retrying",
        )
        self.assertEqual(
            og.redact_sensitive_text("Bad port https://user:secret@example.com:99999/path"),
            "Bad port [REDACTED_URL]",
        )
        self.assertEqual(
            og.redact_sensitive_text("See http://[::1] and [http://[::1]:8080]"),
            "See http://[::1] and [http://[::1]:8080]",
        )

    def test_ytdlp_prefix_does_not_hijack_unrelated_error_categories(self):
        cases = [
            ("yt-dlp not found on PATH", "missing_dependency_tool", "brew install yt-dlp"),
            ("yt-dlp: No space left on device", "disk_space_or_permission", "linkget config --folder ~/Downloads"),
            ("yt-dlp: HTTP Error 429: Too Many Requests", "generic_rate_limit", None),
            ("yt-dlp: Video unavailable (404)", "media_unavailable_or_deleted", None),
            ("Please update yt-dlp to the latest release", "ytdlp_outdated_extractor", "linkget upgrade --engines"),
            ("YouTube authentication response:\nWARNING: [youtube] Other metadata may also be missing\n"
             "ERROR: [youtube] abc: Sign in to confirm you're not a bot. Use --cookies-from-browser or --cookies. "
             "See https://github.com/yt-dlp/yt-dlp/wiki/FAQ", "generic_login_required_or_expired", "linkget auth <SITE>"),
        ]
        for err, expected_code, expected_cmd in cases:
            diag = og.explain_error_for_human(err, lang="en")
            self.assertEqual(diag.code, expected_code, f"Unexpected code for {err!r}")
            self.assertEqual(diag.suggested_command, expected_cmd)


if __name__ == "__main__":
    unittest.main()
