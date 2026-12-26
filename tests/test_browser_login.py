import contextlib
import io
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from linkget import accounts, browser_login, cli
from linkget.session import LOGIN_URLS, Session

SITE = "instagram.com"


class BrowserLoginTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name) / "Chrome #1"
        self.root.mkdir()
        home = patch.dict(os.environ, {"LINKGET_HOME": temporary.name + "/linkget"})
        browsers = patch.dict(browser_login.BROWSERS, {"chrome": (self.root, "Google Chrome")}, clear=True)
        for item in (home, browsers):
            item.start()
            self.addCleanup(item.stop)
        (self.root / "Local State").write_text('{"profile": {"last_used": "Profile 2"}}')
        self.opened = []

    def profile(self, name, value=None, *, host="." + SITE, cookie="sessionid", folder="."):
        path = self.root / name / folder / "Cookies"
        path.parent.mkdir(parents=True, exist_ok=True)
        with contextlib.closing(sqlite3.connect(path)) as database, database:
            database.execute("CREATE TABLE IF NOT EXISTS cookies (host_key, name, value, encrypted_value, path)")
            database.execute("CREATE TABLE IF NOT EXISTS meta (key, value)")
            database.execute("DELETE FROM cookies")
            database.execute("INSERT INTO cookies VALUES ('.bank.example', 'secret', '', 'other site', '/')")
            if value:
                database.execute("INSERT INTO cookies VALUES (?, ?, '', ?, '/')", (host, cookie, value))
        return path

    def sign_in(self, answers, on_sleep=lambda count: None):
        """Run a sign-in where each read of a profile gets the next answer from the site."""
        self.reads = []
        now = [0.0]

        def prepare(_tool, specification, target, domain):
            browser, _, profile = specification.partition(":")
            files = [item.relative_to(profile).as_posix() for item in Path(profile).rglob("*") if item.is_file()]
            with contextlib.closing(sqlite3.connect(Path(profile) / "Cookies")) as database:
                (value,), = database.execute("SELECT encrypted_value FROM cookies").fetchall()
            self.assertNotIn(b"other site", (Path(profile) / "Cookies").read_bytes())
            self.reads.append((browser, files, value))
            target.write_text(f"# Netscape HTTP Cookie File\n.{domain}\tTRUE\t/\tTRUE\t0\tsessionid\tplain-{value}\n")
            return Session(answers[len(self.reads) - 1], "")

        def sleep(seconds):
            now[0] += seconds
            on_sleep(now[0] / seconds)

        with patch.object(browser_login, "prepare_session", side_effect=prepare):
            return browser_login.sign_in("gallery-dl", "chrome", SITE, open_page=lambda *page: self.opened.append(page),
                                         sleep=sleep, clock=lambda: now[0], timeout=20.0).state

    def test_an_existing_login_is_saved_without_opening_the_browser(self):
        accounts.set_preferences(browser="edge", sources={SITE: "edge/" + SITE, "x.com": "edge/x.com"}, blocked=[SITE])
        self.profile("Default", "a", host=".notinstagram.com")
        self.profile("Profile 1", "b", cookie="csrftoken")
        self.profile("Profile 2", "c", folder="Network")
        # Side panels and extensions keep their own cookie files inside a profile.
        self.profile("Profile 2/Storage/ext/panel", "d")
        self.assertEqual(self.sign_in(["valid"]), "valid")
        self.assertEqual(self.reads, [("chrome/.instagram.com", ["Cookies"], "c")])
        self.assertEqual(self.opened, [])
        self.assertIn("plain-c", accounts.path_for(SITE).read_text())
        # Another browser could hold a different account, and reading it asks for the password.
        with patch.object(accounts, "export_browser", side_effect=AssertionError), \
                patch.object(accounts, "import_browser", side_effect=AssertionError):
            self.assertEqual(accounts.import_auto("gallery-dl", SITE)[0].state, "missing")
            self.assertEqual(accounts.refresh_saved("gallery-dl", [SITE]), {})
        self.assertEqual(accounts.preferences()["sources"]["x.com"], "edge/x.com")
        self.assertEqual(accounts.preferences()["blocked"], [])

    def test_the_last_used_profile_is_asked_first(self):
        for name in ("Default", "Profile 1", "Profile 2"):
            self.profile(name, name)
        self.sign_in(["invalid", "valid"])
        self.assertEqual(self.reads[0][2], "Profile 2")
        self.assertEqual(len(self.reads), 2)

    def test_waits_for_a_sign_in_in_the_browser(self):
        self.profile("Default")
        self.assertEqual(self.sign_in(["valid"], lambda count: count == 3 and self.profile("Default", "new")), "valid")
        self.assertEqual(self.opened, [("chrome", LOGIN_URLS[SITE])])
        self.assertEqual(len(self.reads), 1)

    def test_an_unchanged_rejected_login_is_read_once(self):
        self.profile("Default", "old")
        self.assertEqual(self.sign_in(["invalid"]), "invalid")
        self.assertEqual((len(self.reads), len(self.opened)), (1, 1))
        self.assertFalse(accounts.path_for(SITE).exists())

    def test_refused_access_or_an_unclear_answer_never_asks_again(self):
        for name in ("Default", "Profile 1"):
            self.profile(name, name)
        # Without the Keychain key the cookie value comes out empty, which looks like no login.
        for answer, result in (("missing", "unavailable"), ("unavailable", "unavailable"),
                               ("unverified", "unverified"), ("attention", "attention")):
            with self.subTest(answer=answer):
                self.assertEqual(self.sign_in([answer]), result)
                self.assertEqual((len(self.reads), self.opened), (1, []))

    def test_a_new_sign_in_is_read_after_several_old_ones_failed(self):
        for name in ("Default", "Profile 1", "Profile 2"):
            self.profile(name, name)
        self.assertEqual(self.sign_in(["invalid", "invalid", "valid"], lambda count: count == 3 and self.profile("Profile 2", "new")), "valid")
        self.assertEqual((self.reads[2][2], len(self.opened)), ("new", 1))

    def test_nothing_is_saved_if_the_old_browser_cannot_be_forgotten(self):
        self.profile("Default", "a")
        with patch.object(accounts, "set_preferences", side_effect=OSError):
            self.assertEqual(self.sign_in(["valid"]), "unavailable")
        self.assertFalse(accounts.path_for(SITE).exists())

    def test_youtube_is_found_by_any_of_its_login_cookies(self):
        path = self.profile("Default", "a", host=".youtube.com", cookie="__Secure-3PAPISID")
        self.assertIsNotNone(browser_login.login_mark(path, "youtube.com"))

    def test_password_prompts_are_limited(self):
        self.profile("Default", "0")
        self.assertEqual(self.sign_in(["invalid"] * 9, lambda count: self.profile("Default", str(count))), "invalid")
        self.assertEqual(len(self.reads), browser_login.MAX_READS)

    def test_a_half_written_cookie_file_is_skipped(self):
        path = self.profile("Default", "a")
        path.write_bytes(path.read_bytes()[:700])
        self.assertIsNone(browser_login.login_mark(path, SITE))

    def test_browser_choice(self):
        with self.assertRaisesRegex(ValueError, "No Chrome"):
            browser_login.choose_browser()
        self.profile("Default")
        with patch.object(accounts, "default_browser", return_value="safari"):
            self.assertEqual(browser_login.choose_browser(), "chrome")
        with self.assertRaisesRegex(ValueError, "works with"):
            browser_login.choose_browser("safari")

    def test_command_reports_the_result(self):
        self.profile("Default")

        def run(*arguments, state="valid"):
            def sign_in(*_args, on_waiting):
                on_waiting()
                return Session(state, "Detail")
            out, err = io.StringIO(), io.StringIO()
            with patch.object(cli, "find_tool", return_value="gallery-dl"), \
                    patch.object(browser_login, "sign_in", side_effect=sign_in), \
                    contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = cli.main(["auth", *arguments, "--use-browser", "--json"])
            return code, json.loads(out.getvalue()), json.loads(err.getvalue())

        code, payload, event = run("instagram")
        self.assertEqual((code, payload["ok"], payload["account_state"], payload["browser"]), (0, True, "valid", "chrome"))
        self.assertEqual(event["event"], "sign_in_page_opened")
        code, payload, _ = run("instagram", state="unavailable")
        self.assertEqual((code, payload["ok"], payload["saved"]), (1, False, False))
        for arguments in (["auth", "--use-browser"], ["auth", "x", "--use-browser", "--browser", "none"]):
            with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
                cli.main(arguments)


if __name__ == "__main__":
    unittest.main()
