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

    # A yt-dlp on this machine must not decide how test links are routed.
    if event == "subprocess.Popen" and "--list-extractors" in map(os.fsdecode, args[1]):
        raise FileNotFoundError("yt-dlp is not consulted in offline tests. Patch video_sites.extractor.")


def _cleanup_test_tmpdir(path, identity, owner_pid):
    if os.getpid() != owner_pid:
        return
    try:
        info = os.lstat(path)
    except OSError:
        return
    # Remove only the directory created below, never a symlink or a replacement.
    if stat.S_ISDIR(info.st_mode) and (info.st_dev, info.st_ino) == identity:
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
    info = os.lstat(root)
    atexit.register(_cleanup_test_tmpdir, root, (info.st_dev, info.st_ino), os.getpid())


if not getattr(sys, "_linkget_offline_guard_installed", False):
    sys._linkget_offline_guard_installed = True
    sys.addaudithook(block_security)
    _install_test_tmpdir()
