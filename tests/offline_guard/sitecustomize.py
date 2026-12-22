"""Prevent offline tests and their Python subprocesses from opening the real Keychain,
and isolate test temporary files inside one short-path private directory removed at exit."""
import atexit
import os
import shutil
import stat
import sys
import tempfile


def block_security(event, args):
    if event == "subprocess.Popen" and os.path.basename(os.fsdecode(args[0])) == "security":
        raise AssertionError("Real Keychain access in offline test. Inject MemoryKeyProvider or a fake runner.")


def _make_writable(root):
    for current, dirs, files in os.walk(root, topdown=True, followlinks=False):
        try:
            info = os.lstat(current)
            if stat.S_ISDIR(info.st_mode):
                os.chmod(current, info.st_mode | 0o700)
        except OSError:
            pass
        for name in files:
            path = os.path.join(current, name)
            try:
                info = os.lstat(path)
                if not stat.S_ISLNK(info.st_mode):
                    os.chmod(path, info.st_mode | 0o600)
            except OSError:
                pass


def _cleanup_test_tmpdir(path, owner_pid):
    if os.getpid() != owner_pid:
        return
    try:
        shutil.rmtree(path)
        return
    except FileNotFoundError:
        return
    except OSError:
        pass
    _make_writable(path)
    shutil.rmtree(path, ignore_errors=True)


def _install_test_tmpdir():
    if os.environ.get("LINKGET_TEST_TMPDIR"):
        return
    # Prefer /tmp when writable so Unix domain socket paths stay short on macOS/Linux.
    base = "/tmp" if os.path.isdir("/tmp") and os.access("/tmp", os.W_OK | os.X_OK) else None
    try:
        raw = tempfile.mkdtemp(prefix="lg-t-", dir=base)
    except OSError:
        raw = tempfile.mkdtemp(prefix="lg-t-")
    root = os.path.realpath(raw)
    os.environ["LINKGET_TEST_TMPDIR"] = root
    for var in ("TMPDIR", "TEMP", "TMP"):
        os.environ[var] = root
    tempfile.tempdir = None
    atexit.register(_cleanup_test_tmpdir, root, os.getpid())


if not getattr(sys, "_linkget_offline_guard_installed", False):
    sys._linkget_offline_guard_installed = True
    sys.addaudithook(block_security)
    _install_test_tmpdir()
