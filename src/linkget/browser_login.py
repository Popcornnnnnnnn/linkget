"""Use a site login from the browser the user already has, one site at a time.

Cookie names and fingerprints are read without the browser's Keychain key, so macOS asks
for access only when a profile really holds a login cookie for the requested site.
"""
from __future__ import annotations

from collections.abc import Callable
import contextlib
import hashlib
import json
from pathlib import Path
import shutil
import sqlite3
import subprocess
import tempfile
import time

if __package__:
    from . import accounts
    from .session import AUTH_COOKIE, LOGIN_URLS, Session, prepare_session
else:
    import accounts
    from session import AUTH_COOKIE, LOGIN_URLS, Session, prepare_session

SUPPORT = Path.home() / "Library/Application Support"
# Browser name -> data folder, application name.
BROWSERS = {
    "chrome": (SUPPORT / "Google/Chrome", "Google Chrome"),
    "edge": (SUPPORT / "Microsoft Edge", "Microsoft Edge"),
    "brave": (SUPPORT / "BraveSoftware/Brave-Browser", "Brave Browser"),
}
# Each read can make macOS ask for the Mac password.
MAX_READS = 3


def choose_browser(name="auto"):
    """The default browser if it is supported, otherwise the first one with a profile."""
    installed = [key for key, (root, _) in BROWSERS.items() if cookie_files(root)]
    if name != "auto":
        if name not in BROWSERS:
            raise ValueError("--use-browser works with chrome, edge or brave.")
        if name not in installed:
            raise ValueError(f"No {BROWSERS[name][1]} profile found on this Mac.")
        return name
    if not installed:
        raise ValueError("No Chrome, Edge or Brave profile found on this Mac. Use --browser-login instead.")
    default = accounts.default_browser()
    return default if default in installed else installed[0]


def cookie_files(root):
    """Profile name -> cookie file, the most recently used profile first."""
    try:
        last_used = json.loads((root / "Local State").read_text(encoding="utf-8"))["profile"]["last_used"]
    except (OSError, ValueError, KeyError, TypeError):
        last_used = "Default"
    found = {}
    try:
        folders = sorted(root.iterdir())
    except OSError:
        return {}
    for folder in folders:
        if folder.name != "Default" and not folder.name.startswith("Profile ") and not (folder / "Preferences").is_file():
            continue
        for path in (folder / "Network/Cookies", folder / "Cookies"):
            if path.is_file():
                found[folder.name] = path
                break

    def order(name):
        try:
            return name != last_used, -found[name].stat().st_mtime
        except OSError:
            return True, 0.0
    return {name: found[name] for name in sorted(found, key=order)}


def login_mark(path, domain):
    """A fingerprint of the site's login cookies in this profile, or None if there are none."""
    try:
        with contextlib.closing(sqlite3.connect(path.absolute().as_uri() + "?mode=ro&immutable=1", uri=True)) as database:
            rows = database.execute(
                "SELECT host_key, name, value, encrypted_value FROM cookies"
                " WHERE name = ? AND (host_key = ? OR host_key LIKE ?) ORDER BY host_key, path",
                (AUTH_COOKIE[domain], domain, "%." + domain)).fetchall()
    except sqlite3.Error:
        return None  # The browser is writing; the next look reads it.
    return hashlib.sha256(repr(rows).encode()).hexdigest() if rows else None


def read_login(tool, browser, path, domain):
    """Ask the site about this profile's login and save it only if the site confirms it."""
    with tempfile.TemporaryDirectory(prefix="linkget-browser-login-") as temporary:
        # gallery-dl searches the whole profile and takes the newest file called Cookies,
        # which can belong to an extension or a built-in side panel.
        profile = Path(temporary) / "profile"
        profile.mkdir(mode=0o700)
        shutil.copyfile(path, profile / "Cookies")
        (profile / "Cookies").chmod(0o600)
        target = Path(temporary) / "cookies.txt"
        state = prepare_session(tool, f"{browser}/.{domain}:{profile}", target, domain)
        if state.state == "missing":
            # The profile has a login cookie. Without the Keychain key its value comes out empty.
            return Session("unavailable", f"macOS did not allow reading the login from {BROWSERS[browser][1]}")
        if state.state != "valid":
            return state
        # Not remembered as a source: a later refresh would ask for the Mac password unprompted.
        saved = accounts.replace_session(target, domain)
        return state if saved.state == "unverified" else saved


def open_in_browser(browser, url):
    subprocess.run(["/usr/bin/open", "-a", BROWSERS[browser][1], url], check=True, capture_output=True, timeout=30)


def sign_in(tool, browser, domain, *, on_waiting: Callable[[], None] = lambda: None,
            open_page=open_in_browser, poll_interval=2.0, timeout=600.0,
            sleep=time.sleep, clock=time.monotonic) -> Session:
    """Use the login the browser has, or open the site there and wait for the user to sign in."""
    root = BROWSERS[browser][0]
    tried = {}
    reads = 0
    state = Session("missing", "Not signed in")
    deadline = None
    while True:
        for name, path in cookie_files(root).items():
            mark = login_mark(path, domain)
            if mark is None or tried.get(name) == mark:
                continue
            if reads >= MAX_READS:
                return state
            tried[name] = mark
            reads += 1
            try:
                state = read_login(tool, browser, path, domain)
            except OSError:
                state = Session("unavailable", "Could not read browser data")
            # Refused access or no answer from the site: another try would only ask again.
            if state.state in {"valid", "unavailable", "unverified"}:
                return state
        if deadline is None:
            open_page(browser, LOGIN_URLS[domain])
            on_waiting()
            deadline = clock() + timeout
        elif clock() >= deadline:
            return state
        sleep(poll_interval)
