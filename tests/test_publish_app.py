"""The release script against a simulated GitHub draft: no network, signing or builds."""
import contextlib
import hashlib
import importlib.util
import io
from pathlib import Path
import plistlib
import sys
import tempfile
import types
import unittest
from unittest.mock import patch

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "publish_app.py"
spec = importlib.util.spec_from_file_location("publish_app", SCRIPT)
publish_app = importlib.util.module_from_spec(spec)
with patch.object(sys, "path", list(sys.path)):
    spec.loader.exec_module(publish_app)


class PublishTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.remote_commit = "c1"
        self.builds = 0
        self.fail_upload = None
        self.files = {name: name.encode() for name in publish_app.CI_FILES}
        self.files["SHA256SUMS.txt"] = "".join(
            f"{hashlib.sha256(data).hexdigest()}  {name}\n" for name, data in self.files.items()).encode()
        self.releases = [self.draft(7)]
        self.during_build = lambda: None
        self.commands = []
        for name, value in (("ROOT", self.root), ("api", self.api), ("run", self.run_tool), ("output", self.output)):
            patcher = patch.object(publish_app, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def draft(self, number, **changes):
        return {"id": number, "tag_name": publish_app.TAG, "draft": True, "prerelease": False, "body": "Built from c1.", **changes}

    def output(self, *command):
        if command[0] == "gh":
            return self.files[command[2]].decode()
        if command[0] == "security":
            return (f'1) {"A" * 40} "Developer ID Application: Someone (OTHERTEAM1)"\n'
                    f'2) {"B" * 40} "Developer ID Application: Someone ({publish_app.RELEASE_TEAM_ID})"')
        return "" if command[1] == "status" else "c1"

    def run_tool(self, *command, **kwargs):
        self.commands.append(command)
        if "macos/MenuBar/build.py" in command:
            self.builds += 1
            for name in publish_app.APP_FILES[:2]:
                (command[2] / name).write_bytes(f"signed {name} {self.builds}".encode())
            self.during_build()
        elif "macos/MenuBar/appcast.py" in command:
            self.assertEqual(command[-3].name, "LinkGet-macOS-arm64.dmg")
            command[-1].write_bytes(b"signed feed")
        elif command[0].endswith("ditto"):
            contents = Path(command[-1]) / "LinkGet.app" / "Contents"
            contents.mkdir(parents=True)
            (contents / "Info.plist").write_bytes(plistlib.dumps({"CFBundleShortVersionString": publish_app.VERSION}))
        return types.SimpleNamespace(stdout="")

    def api(self, path, *options):
        if path.startswith("commits/"):
            return {"sha": self.remote_commit}
        if path.startswith("releases?"):
            return [self.releases]
        if path.startswith("releases/assets/"):
            del self.files[path.rsplit("/", 1)[1]]
        elif path.startswith("https://uploads"):
            name = path.rsplit("=", 1)[1]
            if name == self.fail_upload:
                raise OSError("connection lost")
            self.files[name] = options[-1].read_bytes()
        elif "PATCH" in options:
            self.releases[0]["draft"] = False
        else:
            return {**self.releases[0], "assets": [
                {"id": name, "name": name, "url": name, "digest": "sha256:" + hashlib.sha256(data).hexdigest()}
                for name, data in self.files.items()]}

    def publish(self):
        with contextlib.redirect_stdout(io.StringIO()):
            publish_app.main("notes")

    def assert_refused(self):
        with self.assertRaises(SystemExit):
            self.publish()
        self.assertTrue(self.releases[0]["draft"])

    def test_publishes_every_file_and_resumes_after_a_failed_upload(self):
        for name in (publish_app.APP_FILES[1], "appcast.xml", "SHA256SUMS.txt"):
            self.fail_upload = name
            with self.assertRaises(OSError):
                self.publish()
            self.assertTrue(self.releases[0]["draft"])
        self.fail_upload = None
        self.publish()
        self.assertFalse(self.releases[0]["draft"])
        self.assertEqual(self.builds, 1)
        build = next(command for command in self.commands if "macos/MenuBar/build.py" in command)
        self.assertEqual(build[build.index("--identity") + 1], "B" * 40)
        self.assertTrue(any(publish_app.RELEASE_APP_SIGNER in command for command in self.commands))
        sums = dict(reversed(line.split()) for line in self.files["SHA256SUMS.txt"].decode().splitlines())
        self.assertEqual(sums, {name: hashlib.sha256(data).hexdigest() for name, data in self.files.items() if name != "SHA256SUMS.txt"})
        self.assertEqual(set(sums), {*publish_app.CI_FILES, *publish_app.APP_FILES})

    def test_refuses_missing_unexpected_or_changed_files(self):
        original = dict(self.files)
        for change in ({"linkget-0.0.1.tar.gz": b"old"}, {publish_app.CI_FILES[0]: b"changed"}, {publish_app.CI_FILES[0]: None}):
            with self.subTest(change=change):
                self.files = {name: data for name, data in {**original, **change}.items() if data is not None}
                self.assert_refused()

    def test_refuses_a_moved_tag_a_second_draft_and_a_published_release(self):
        self.remote_commit = "c2"
        self.assert_refused()
        self.remote_commit = "c1"
        for changes in ({"body": "Built from c0."}, {"prerelease": True}):
            self.releases = [self.draft(7, **changes)]
            self.assert_refused()
        self.releases = [self.draft(7), self.draft(8)]
        self.assert_refused()
        self.releases = [self.draft(7, draft=False)]
        with self.assertRaises(SystemExit):
            self.publish()
        self.assertNotIn(publish_app.APP_FILES[0], self.files)

    def test_refuses_a_tag_or_draft_that_changes_during_the_build(self):
        def second_draft():
            self.releases.append(self.draft(8))

        def moved_tag():
            self.remote_commit = "c2"

        for change in (second_draft, moved_tag):
            with self.subTest(change=change.__name__):
                self.during_build = change
                self.assert_refused()
                self.releases, self.remote_commit = [self.draft(9)], "c1"

    def test_builds_again_when_a_local_file_changed(self):
        self.fail_upload = publish_app.APP_FILES[0]
        with self.assertRaises(OSError):
            self.publish()
        next(self.root.glob("dist/*/" + publish_app.APP_FILES[1])).write_bytes(b"another build")
        self.fail_upload = None
        self.publish()
        self.assertEqual(self.builds, 2)
        self.assertEqual(self.files[publish_app.APP_FILES[1]], f"signed {publish_app.APP_FILES[1]} 2".encode())


if __name__ == "__main__":
    unittest.main()
