"""Install the process guard at discovery, before any test case runs."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from offline_guard import sitecustomize


# Keep the same guard for real CLI children, including detached workers.
guard_dir = str(Path(sitecustomize.__file__).resolve().parent)
os.environ["PYTHONPATH"] = os.pathsep.join(filter(None, (guard_dir, os.environ.get("PYTHONPATH"))))


class OfflineGuardTests(unittest.TestCase):
    def test_security_is_blocked_before_launch(self):
        # Emit only an audit event, never a command, even if the guard regresses.
        with self.assertRaisesRegex(AssertionError, "Real Keychain"):
            sys.audit("subprocess.Popen", "/usr/bin/security", [], None, None)
        result = subprocess.run(
            [sys.executable, "-c", 'import sys; sys.audit("subprocess.Popen", "security", [], None, None)'],
            capture_output=True, text=True,
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Real Keychain", result.stderr)

    def test_private_test_tmpdir_is_short_inherited_and_removed_on_exit(self):
        test_tmp = os.environ.get("LINKGET_TEST_TMPDIR")
        self.assertTrue(test_tmp)
        self.assertEqual(os.path.realpath(tempfile.gettempdir()), os.path.realpath(test_tmp))
        self.assertLess(len(test_tmp), 48)

        # A child inheriting LINKGET_TEST_TMPDIR reuses it without deleting it on exit.
        child = subprocess.run(
            [sys.executable, "-c", "import os, tempfile; print(os.environ['LINKGET_TEST_TMPDIR']); print(tempfile.gettempdir())"],
            capture_output=True, text=True, check=True,
        )
        lines = child.stdout.strip().splitlines()
        self.assertEqual(os.path.realpath(lines[0]), os.path.realpath(test_tmp))
        self.assertEqual(os.path.realpath(lines[1]), os.path.realpath(test_tmp))
        self.assertTrue(Path(test_tmp).is_dir())

        # A fresh top-level test process creates its own private temp dir and removes it on exit.
        fresh_env = dict(os.environ)
        fresh_env.pop("LINKGET_TEST_TMPDIR", None)
        fresh_env["PYTHONPATH"] = guard_dir
        fresh = subprocess.run(
            [
                sys.executable,
                "-c",
                "import os, pathlib, tempfile; root = tempfile.gettempdir(); "
                "(pathlib.Path(root) / 'linkget-leftover').mkdir(); print(root)",
            ],
            env=fresh_env, capture_output=True, text=True, check=True,
        )
        fresh_root = Path(fresh.stdout.strip())
        self.assertNotEqual(fresh_root.resolve(), Path(test_tmp).resolve())
        self.assertFalse(fresh_root.exists())

    def test_tmpdir_cleanup_refuses_a_replacement_or_symlink(self):
        with tempfile.TemporaryDirectory() as directory:
            original, other, link = (Path(directory) / name for name in ("original", "other", "link"))
            for path in (original, other):
                path.mkdir()
                (path / "keep.txt").write_text("keep")
            info = original.lstat()
            identity = (info.st_dev, info.st_ino)
            link.symlink_to(original)
            for path in (other, link):
                sitecustomize._cleanup_test_tmpdir(str(path), identity, os.getpid())
                self.assertTrue((path / "keep.txt").exists())
            sitecustomize._cleanup_test_tmpdir(str(original), identity, os.getpid())
            self.assertFalse(original.exists())
