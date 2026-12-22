"""Install the process guard at discovery, before any test case runs."""
import os
from pathlib import Path
import subprocess
import sys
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
