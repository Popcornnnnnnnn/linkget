"""Installing the app and the Homebrew formula from release files, without network access."""
import contextlib
import hashlib
import io
import json
import os
from pathlib import Path
import plistlib
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch

from linkget import cli, commands_onboarding, engine_update, onboarding_guide, pan_client
from linkget.version import VERSION

ROOT = Path(__file__).resolve().parents[1]


class ReleaseAppTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.dest = self.root / "Applications"
        self.archive = b"zipped app"
        self.app_version = VERSION
        self.bad_signature = False
        self.fetched = []
        for target, name, value in (
                (commands_onboarding, "_default_menubar_build_script", lambda: self.root / "missing" / "build.py"),
                (commands_onboarding.platform, "machine", lambda: "arm64"),
                (commands_onboarding.sys, "platform", "darwin"),
                (commands_onboarding.subprocess, "run", self.run_tool),
                (engine_update, "_fetch_bytes", self.fetch)):
            patcher = patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def fetch(self, url, **kwargs):
        self.fetched.append(url)
        if url.endswith("SHA256SUMS.txt"):
            digest = hashlib.sha256(b"zipped app").hexdigest()
            return f"{'0' * 64}  linkget.tar.gz\n{digest}  LinkGet-macOS-arm64.app.zip\n".encode()
        return self.archive

    def run_tool(self, command, **kwargs):
        if command[0].endswith("ditto"):
            contents = Path(command[-1]) / "LinkGet.app" / "Contents"
            contents.mkdir(parents=True)
            (contents / "Info.plist").write_bytes(plistlib.dumps({"CFBundleShortVersionString": self.app_version}))
        if command[0].endswith("codesign") and (self.bad_signature or commands_onboarding.RELEASE_APP_SIGNER not in command):
            raise subprocess.CalledProcessError(1, command)
        return subprocess.CompletedProcess(command, 0, "", "")

    def install(self, *options):
        with contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(io.StringIO()):
            code = cli.main(["install-menubar", "--dest", str(self.dest), "--json", *options])
        return code, json.loads(out.getvalue())

    def test_installs_the_app_of_the_same_version_from_the_release(self):
        code, report = self.install()
        self.assertEqual(code, 0, report)
        self.assertEqual(report["app_path"], str(self.dest / "LinkGet.app"))
        self.assertTrue((self.dest / "LinkGet.app" / "Contents" / "Info.plist").is_file())
        self.assertEqual([path.name for path in self.dest.iterdir()], ["LinkGet.app"])
        base = f"https://github.com/Popcornnnnnnnn/linkget/releases/download/v{VERSION}/"
        self.assertEqual(self.fetched, [base + "SHA256SUMS.txt", base + "LinkGet-macOS-arm64.app.zip"])

    def test_rejects_a_changed_archive_bad_signature_other_version_and_intel(self):
        for change in ({"archive": b"changed"}, {"app_version": "0.0.1"}, {"bad_signature": True}):
            with self.subTest(change=change), patch.multiple(self, **change):
                code, report = self.install()
                self.assertEqual(code, 1, report)
                self.assertEqual(list(self.dest.glob("*")) + list(self.dest.glob(".*")), [])
        with patch.object(commands_onboarding.platform, "machine", lambda: "x86_64"):
            code, report = self.install()
        self.assertEqual(code, 1, report)
        self.assertIn("Apple Silicon", report["error"]["message"])

    def test_keeps_an_existing_app_and_dry_run_downloads_nothing(self):
        code, report = self.install("--dry-run")
        self.assertEqual((code, report["source"], self.fetched), (0, "release", []))
        existing = self.dest / "LinkGet.app"
        existing.mkdir(parents=True)
        (existing / "mine").write_text("keep")
        code, report = self.install()
        self.assertEqual((code, self.fetched), (1, []))
        self.assertEqual((existing / "mine").read_text(), "keep")


class HelperTests(unittest.TestCase):
    def test_scripts_run_as_homebrew_runs_them_find_the_helper_on_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            helper = Path(tmp).resolve() / "linkget-pan"
            helper.write_text("#!/bin/sh\n")
            helper.chmod(0o755)
            code = "import sys; sys.path.insert(0, sys.argv[1]); import pan_client; print(pan_client.locate_pan_binary())"
            env = {**os.environ, "PATH": str(helper.parent)}
            env.pop("LINKGET_PAN_BIN", None)
            found = subprocess.run([sys.executable, "-c", code, str(ROOT / "src" / "linkget")], env=env, capture_output=True, text=True)
            self.assertEqual(found.stdout.strip(), str(helper), found.stderr)

    def test_setup_points_to_what_this_install_can_do(self):
        with tempfile.TemporaryDirectory() as tmp:
            app = Path(tmp) / "LinkGet.app"
            app.mkdir()
            ready = onboarding_guide.detect_environment(menubar_app_path=app, pan_binary_path=Path(tmp) / "none")["accounts"]
            self.assertEqual(ready["menubar"]["quick_command"], f"open {app}")
            nothing = {"menubar_app_path": Path(tmp) / "none.app", "pan_binary_path": Path(tmp) / "none"}
            with patch.object(pan_client, "default_pan_engine_source_dir", lambda: Path(tmp)):
                for machine, command, topics in (("arm64", "linkget install-menubar", ["setup_menubar"]),
                                                 ("x86_64", "brew install Popcornnnnnnnn/tap/linkget", ["setup_pan", "setup_menubar"])):
                    with patch.object(pan_client.platform, "machine", lambda: machine):
                        report = onboarding_guide.run_first_run_setup(
                            non_interactive=True, apply_preferences=False, env_kwargs=nothing)
                    self.assertEqual(report["environment"]["accounts"]["pan"]["quick_command"], command)
                    codes = [item["code"] for item in report["recommended_actions"]]
                    self.assertEqual([code for code in codes if code in ("setup_pan", "setup_menubar")], topics)


class FormulaTests(unittest.TestCase):
    def test_formula_pins_every_release_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            info = b"Metadata-Version: 2.1\nName: linkget\nVersion: 9.8.7\n"
            with tarfile.open(folder / "linkget-9.8.7.tar.gz", "w:gz") as archive:
                member = tarfile.TarInfo("linkget-9.8.7/PKG-INFO")
                member.size = len(info)
                archive.addfile(member, io.BytesIO(info))
            for arch in ("arm64", "amd64"):
                (folder / f"linkget-pan-darwin-{arch}.tar.gz").write_bytes(arch.encode())
            base = "https://github.com/Popcornnnnnnnn/linkget/releases/download/v9.8.7/"
            subprocess.run([sys.executable, str(ROOT / "scripts" / "make_formula.py"), str(folder / "linkget-9.8.7.tar.gz"),
                            "--url", base + "linkget-9.8.7.tar.gz",
                            "--pan-arm64", str(folder / "linkget-pan-darwin-arm64.tar.gz"),
                            "--pan-amd64", str(folder / "linkget-pan-darwin-amd64.tar.gz"),
                            "--output", str(folder / "linkget.rb")], check=True, capture_output=True)
            formula = (folder / "linkget.rb").read_text()
            for path in folder.glob("*.tar.gz"):
                self.assertIn(f'url "{base}{path.name}"', formula)
                self.assertIn(hashlib.sha256(path.read_bytes()).hexdigest(), formula)
            self.assertNotIn("%s", formula)


if __name__ == "__main__":
    unittest.main()
