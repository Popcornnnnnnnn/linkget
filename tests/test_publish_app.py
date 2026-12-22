"""The release script against a simulated GitHub draft: no network, signing or builds."""
import contextlib
import hashlib
import importlib.util
import io
from pathlib import Path
import tempfile
import types
import unittest
from unittest.mock import patch

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "publish_app.py"
spec = importlib.util.spec_from_file_location("publish_app", SCRIPT)
publish_app = importlib.util.module_from_spec(spec)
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
        self.releases = [{"id": 7, "tag_name": publish_app.TAG, "draft": True}]
        for name, value in (("ROOT", self.root), ("api", self.api), ("run", self.run_tool), ("output", self.output),
                            ("build", self.build)):
            patcher = patch.object(publish_app, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def output(self, *command):
        return "" if command[1] == "status" else "c1"

    def run_tool(self, *command, **kwargs):
        return types.SimpleNamespace(stdout=self.files[command[2]])

    def build(self, out, head):
        if not (out / "built-commit").is_file():
            self.builds += 1
            for name in publish_app.APP_FILES:
                (out / name).write_bytes(b"signed " + name.encode())
            (out / "built-commit").write_text(head)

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
        for name in (publish_app.APP_FILES[1], "SHA256SUMS.txt"):
            self.fail_upload = name
            with self.assertRaises(OSError):
                self.publish()
            self.assertTrue(self.releases[0]["draft"])
        self.fail_upload = None
        self.publish()
        self.assertFalse(self.releases[0]["draft"])
        self.assertEqual(self.builds, 1)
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
        self.releases.append({"id": 8, "tag_name": publish_app.TAG, "draft": True})
        self.assert_refused()
        self.releases = [{"id": 7, "tag_name": publish_app.TAG, "draft": False}]
        with self.assertRaises(SystemExit):
            self.publish()
        self.assertNotIn(publish_app.APP_FILES[0], self.files)


if __name__ == "__main__":
    unittest.main()
