"""Local per-site browser authorizations. No passwords or cookie values in output."""

from contextlib import contextmanager
from http.cookiejar import MozillaCookieJar
from concurrent.futures import ThreadPoolExecutor
import fcntl
import json
import os
import plistlib
from pathlib import Path
import secrets
import shutil
import sys
import tempfile

if __package__:
    from . import secure_store
    from .session import Session, check_session, prepare_session, export_browser, site_cookies, login_cookies
else:
    import secure_store
    from session import Session, check_session, prepare_session, export_browser, site_cookies, login_cookies

SITES = {"instagram": "instagram.com", "x": "x.com", "bilibili": "bilibili.com",
         "tiktok": "tiktok.com", "douyin": "douyin.com", "xiaohongshu": "xiaohongshu.com",
         "weibo": "weibo.com", "youtube": "youtube.com", "reddit": "reddit.com", "kuaishou": "kuaishou.com",
         "lofter": "lofter.com", "pixiv": "pixiv.net", "pinterest": "pinterest.com"}

_DOMAIN_TO_SITE = {domain: site for site, domain in SITES.items()}

# Public requests are supported, not every post or every quality tier.
PUBLIC_ACCESS = {
    "instagram.com", "x.com", "bilibili.com", "tiktok.com", "douyin.com",
    "xiaohongshu.com", "weibo.com", "youtube.com", "reddit.com",
    "kuaishou.com", "lofter.com", "pinterest.com", "pixiv.net",
}


def directory():
    if os.environ.get("LINKGET_HOME"):
        return Path(os.environ["LINKGET_HOME"]).expanduser() / "sessions"
    base = Path.home() / "Library/Application Support" if sys.platform == "darwin" else Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
    return base / "linkget" / "sessions"


def preferences():
    path = directory().parent / "preferences.json"
    if not path.exists():
        return {}
    data = json.loads(path.read_text())
    if not isinstance(data, dict):
        raise ValueError("Could not read linkget preferences")
    return data


def set_preferences(**changes):
    data = preferences()
    data.update(changes)
    path = directory().parent / "preferences.json"
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as output:
        temporary = Path(output.name)
        try:
            json.dump(data, output)
            output.close()
            temporary.chmod(0o600)
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)


def _session_checks():
    try:
        data = json.loads((directory().parent / "session_checks.json").read_text())
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def rejected_state(path):
    """The state a site last gave this saved session file, or None if it was not rejected.

    A new sign-in rewrites the file, which drops the old verdict.
    """
    try:
        saved, modified = _session_checks().get(path.name), path.stat().st_mtime_ns
    except OSError:
        return None
    if isinstance(saved, dict) and saved.get("modified") == modified and isinstance(saved.get("state"), str):
        return saved["state"]
    return None


def record_check(path, modified, state):
    """Remember that a site rejected the session file last written at `modified`; None clears it.

    Does nothing if the file changed since: the answer was about an earlier sign-in.
    """
    target = directory().parent / "session_checks.json"
    target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    lock = os.open(target.with_name(".session_checks.lock"), os.O_CREAT | os.O_RDWR, 0o600)
    try:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if path.stat().st_mtime_ns != modified:
            return
        checks = _session_checks()
        entry = None if state is None else {"modified": modified, "state": state}
        if checks.get(path.name) == entry:
            return
        checks.pop(path.name, None)
        if entry:
            checks[path.name] = entry
        _write_private_file(target, json.dumps(checks).encode("utf-8"))
    finally:
        os.close(lock)


def default_browser():
    if sys.platform != "darwin":
        return None
    path = Path.home() / "Library/Preferences/com.apple.LaunchServices/com.apple.launchservices.secure.plist"
    try:
        with path.open("rb") as source:
            handlers = plistlib.load(source).get("LSHandlers", [])
        names = {"com.google.chrome": "chrome", "org.mozilla.firefox": "firefox",
                 "com.microsoft.edgemac": "edge", "com.brave.browser": "brave", "com.apple.safari": "safari",
                 "com.browseros.browserclaw": "neo"}
        for scheme in ("https", "http"):
            for item in handlers:
                if item.get("LSHandlerURLScheme") == scheme:
                    return names.get(item.get("LSHandlerRoleAll", "").lower())
    except (OSError, ValueError, plistlib.InvalidFileException):
        pass
    return None


def remember_source(domain, specification):
    settings = preferences()
    sources = settings.get("sources", {})
    sources[domain] = specification
    blocked = [item for item in settings.get("blocked", []) if item != domain]
    set_preferences(sources=sources, blocked=blocked)


def forget_source(domain):
    """Never refresh this site from a browser on its own; that could bring back another account."""
    set_preferences(sources={**preferences().get("sources", {}), domain: "none"})


def connect_browser(tool, browser, profile=None, domains=None):
    """One browser export, only verified supported-site sessions are retained."""
    specification = browser + (":" + str(Path(profile).expanduser()) if profile else "")
    domains = tuple(SITES.values() if domains is None else domains)
    results = {}
    with tempfile.TemporaryDirectory(prefix="linkget-connect-") as temp:
        root = Path(temp)
        jar, error = export_browser(tool, specification, root / "browser.txt")
        if jar is None:
            return {domain: error for domain in domains}
        for cookie in list(jar):
            host = cookie.domain.lstrip(".")
            if not any(host == domain or host.endswith("." + domain) for domain in domains):
                jar.clear(cookie.domain, cookie.path, cookie.name)
        jar.save(ignore_discard=True, ignore_expires=True)
        snapshots = {domain: site_cookies(jar, domain, root / (domain + ".txt")) for domain in domains}
        with ThreadPoolExecutor(max_workers=len(snapshots)) as executor:
            checks = {domain: executor.submit(check_session, filtered, domain) for domain, filtered in snapshots.items()}
            states = {domain: check.result() for domain, check in checks.items()}
        for domain, filtered in snapshots.items():
            path = root / (domain + ".txt")
            state = states[domain]
            if state.state == "missing" and error:
                state = error
            if state.state == "valid":
                filtered.save(ignore_discard=True, ignore_expires=True)
                saved = save(path, domain)
                if saved.state == "unverified":
                    remember_source(domain, browser + "/" + domain +
                                    (":" + str(Path(profile).expanduser()) if profile else ""))
                else:
                    state = saved
            results[domain] = state
    return results


def refresh_saved(tool, domains, browser="auto", profile=None):
    """Refresh rejected snapshots once per authorized browser/profile group."""
    settings = preferences()
    groups = {}
    for domain in domains:
        if domain in settings.get("blocked", []):
            continue
        selected, selected_profile = browser, profile
        if browser == "auto":
            source = settings.get("sources", {}).get(domain)
            if source:
                head, _, selected_profile = source.partition(":")
                selected = head.split("/", 1)[0]
                selected_profile = selected_profile or None
            else:
                selected, selected_profile = settings.get("browser"), settings.get("profile")
        if not selected or selected == "none":
            continue
        groups.setdefault((selected, selected_profile), []).append(domain)
    results = {}
    for (selected, selected_profile), selected_domains in groups.items():
        results.update(connect_browser(tool, selected, selected_profile, domains=selected_domains))
    return results


def _normalize_domain(domain):
    key = str(domain or "").strip().lower()
    if key in SITES:
        return SITES[key]
    if key in _DOMAIN_TO_SITE:
        return key
    raise ValueError("Unsupported login site")


def secure_store_root():
    return directory().parent / "secure_sessions"


def _secret_store():
    return secure_store.SecretStore(secure_store_root())


def _secret_candidates(domain):
    canonical = _normalize_domain(domain)
    site = _DOMAIN_TO_SITE[canonical]
    candidates = []
    for key in (canonical, site, f"{site}_cookies"):
        if key not in candidates:
            candidates.append(key)
    return tuple(candidates)


def _format_secret_as_netscape(raw, domain):
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        return None
    stripped = text.strip()
    if not stripped:
        return None
    if stripped.startswith("{"):
        try:
            data = json.loads(stripped)
        except ValueError:
            return None
        if not isinstance(data, dict):
            return None
        meta_keys = {"access_token", "refresh_token", "mid", "uname", "vip_label", "expires_at"}
        raw_cookies = data.get("cookies") if isinstance(data.get("cookies"), dict) else {
            k: v for k, v in data.items() if k not in meta_keys and isinstance(v, (str, int)) and not isinstance(v, bool)
        }
        if not raw_cookies:
            return None
        expires_raw = data.get("expires_at")
        expiry = (
            int(expires_raw)
            if isinstance(expires_raw, (int, float)) and not isinstance(expires_raw, bool) and expires_raw > 0
            else 0
        )
        lines = ["# Netscape HTTP Cookie File"]
        for name, value in sorted(raw_cookies.items()):
            clean_name = str(name).replace("\t", "").replace("\r", "").replace("\n", "").strip()
            clean_val = str(value).replace("\t", "").replace("\r", "").replace("\n", "").strip()
            if clean_name and clean_val:
                lines.append(f".{domain}\tTRUE\t/\tTRUE\t{expiry}\t{clean_name}\t{clean_val}")
        if len(lines) == 1:
            return None
        return ("\n".join(lines) + "\n").encode("utf-8")

    first_line = stripped.splitlines()[0].strip()
    if not first_line.startswith(("# Netscape HTTP Cookie File", "# HTTP Cookie File")):
        if "\t" not in stripped:
            return None
        text = "# Netscape HTTP Cookie File\n" + text
    if not text.endswith("\n"):
        text += "\n"
    return text.encode("utf-8")


def _write_private_file(target, data):
    target_path = Path(target)
    if target_path.is_symlink():
        raise ValueError("Refusing to write cookies to a symbolic link")
    target_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = target_path.parent / f".cookies-{secrets.token_hex(8)}.tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        os.fchmod(fd, 0o600)
        pos = 0
        while pos < len(data):
            written = os.write(fd, data[pos:])
            if written <= 0:
                raise OSError("Failed to write cookie file")
            pos += written
    except BaseException:
        os.close(fd)
        secure_store._secure_wipe_and_unlink(tmp)
        raise
    os.close(fd)
    try:
        os.replace(tmp, target_path)
        os.chmod(target_path, 0o600)
    except BaseException:
        secure_store._secure_wipe_and_unlink(tmp)
        raise


def _load_valid_secret_cookies(domain, *, secret_store=None):
    canonical = _normalize_domain(domain)
    store = secret_store if secret_store is not None else _secret_store()
    try:
        available = set(store.list_secrets())
    except (secure_store.SecretStoreError, OSError):
        return None
    if not available:
        return None
    for name in _secret_candidates(canonical):
        if name not in available:
            continue
        try:
            raw = store.load_secret(name)
        except (secure_store.SecretStoreError, OSError, ValueError):
            continue
        if not raw:
            continue
        netscape_bytes = _format_secret_as_netscape(raw, canonical)
        if not netscape_bytes:
            continue
        temp_dir = Path(tempfile.mkdtemp(prefix="linkget-sec-check-"))
        os.chmod(temp_dir, 0o700)
        temp_file = temp_dir / "cookies.txt"
        try:
            _write_private_file(temp_file, netscape_bytes)
            _, state = read_session(temp_file, canonical)
            if state.state == "unverified":
                return netscape_bytes
        except (OSError, ValueError):
            continue
        finally:
            secure_store._secure_wipe_and_unlink(temp_file)
            shutil.rmtree(temp_dir, ignore_errors=True)
    return None


def saved_session_file(domain, stored_secrets):
    """The file `status` and downloads read this site's session from, or None."""
    for name in _secret_candidates(domain):
        if name in stored_secrets:
            return secure_store_root() / f"{name}.lgk"
    path = path_for(domain)
    return path if path.is_file() and not path.is_symlink() else None


def replace_session(source, domain):
    """Store a confirmed new sign-in where an earlier one would otherwise take precedence."""
    canonical = _normalize_domain(domain)
    _, state = read_session(source, canonical)
    if state.state != "unverified":
        return state
    store = _secret_store()
    stored = set(store.list_secrets())
    encrypted = [name for name in _secret_candidates(canonical) if name in stored]
    if encrypted:
        store.save_secret(encrypted[0], source.read_bytes())
        for name in encrypted[1:]:
            store.delete_secret(name)
    else:
        save(source, canonical)
    blocked = preferences().get("blocked", [])
    if canonical in blocked:
        set_preferences(blocked=[item for item in blocked if item != canonical])
    return state


def path_for(domain):
    return directory() / (_normalize_domain(domain) + ".txt")


def read_session(path, domain):
    jar = MozillaCookieJar(str(path))
    jar.load(ignore_discard=True, ignore_expires=True)
    for cookie in list(jar):
        if cookie.expires == 0:
            cookie.expires = None
    candidates = login_cookies(jar, domain)
    if not candidates:
        return jar, Session("missing", "No saved login")
    if all(c.is_expired() for c in candidates):
        return jar, Session("invalid", "Expired")
    return jar, Session("unverified", "Saved; validity not confirmed")


def save(source, domain):
    """Only store an actual login cookie, not an anonymous visitor cookie."""
    _, state = read_session(source, domain)
    if state.state != "unverified":
        return state
    target = path_for(domain)
    target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    target.parent.chmod(0o700)
    with tempfile.NamedTemporaryFile(dir=target.parent, prefix=".login-", delete=False) as output:
        temporary = Path(output.name)
        try:
            output.write(source.read_bytes())
            output.close()
            temporary.chmod(0o600)
            os.replace(temporary, target)
        finally:
            temporary.unlink(missing_ok=True)
    return state


def import_browser(tool, specification, domain):
    with tempfile.TemporaryDirectory(prefix="linkget-login-") as temp:
        source = Path(temp) / "cookies.txt"
        state = prepare_session(tool, specification, source, domain)
        if state.state != "valid":
            return state
        saved = save(source, domain)
        if saved.state == "unverified":
            remember_source(domain, specification)
            return state
        return saved


def available_browsers():
    """Discover local browser data directories without opening cookie stores."""
    home = Path.home()
    if sys.platform == "darwin":
        base = home / "Library/Application Support"
        roots = {"chrome": base / "Google/Chrome", "firefox": base / "Firefox",
                 "edge": base / "Microsoft Edge", "safari": home / "Library/Safari"}
    elif sys.platform == "win32":
        local = Path(os.environ.get("LOCALAPPDATA", home))
        roaming = Path(os.environ.get("APPDATA", home))
        roots = {"chrome": local / "Google/Chrome/User Data", "firefox": roaming / "Mozilla/Firefox",
                 "edge": local / "Microsoft/Edge/User Data"}
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME", home / ".config"))
        roots = {"chrome": base / "google-chrome", "firefox": home / ".mozilla/firefox",
                 "edge": base / "microsoft-edge"}
    browsers = []
    for name, root in roots.items():
        try:
            if root.is_dir() or (name == "safari" and ((home / "Library/Containers/com.apple.Safari").is_dir()
                                                      or Path("/Applications/Safari.app").is_dir())):
                browsers.append(name)
        except OSError:
            # Existing but protected browser data still deserves a permissions diagnosis.
            browsers.append(name)
    return browsers


def import_auto(tool, domain):
    """Refresh only the browser the user previously connected; never cascade prompts."""
    settings = preferences()
    if domain in settings.get("blocked", []):
        return Session("missing", "Browser access disabled for this site"), None
    specification = settings.get("sources", {}).get(domain)
    browser = settings.get("browser")
    if not specification and browser:
        specification = browser + "/" + domain
        if settings.get("profile"):
            specification += ":" + settings["profile"]
    if not specification:
        return Session("missing", "No browser connected"), None
    browser = specification.split("/", 1)[0]
    if browser == "none":
        return Session("missing", "No browser connected"), None
    return import_browser(tool, specification, domain), browser


def has_saved(domain, *, secret_store=None):
    try:
        canonical = _normalize_domain(domain)
    except ValueError:
        return False
    if _load_valid_secret_cookies(canonical, secret_store=secret_store) is not None:
        return True
    source = path_for(canonical)
    if source.is_symlink() or not source.is_file():
        return False
    try:
        _, state = read_session(source, canonical)
        return state.state == "unverified"
    except (OSError, ValueError):
        return False


def copy_saved(domain, target, *, secret_store=None):
    canonical = _normalize_domain(domain)
    target_path = Path(target)
    if target_path.is_symlink():
        return False
    secret_bytes = _load_valid_secret_cookies(canonical, secret_store=secret_store)
    if secret_bytes is not None:
        try:
            _write_private_file(target_path, secret_bytes)
            return True
        except (OSError, ValueError):
            return False
    source = path_for(canonical)
    if source.is_symlink() or not source.is_file():
        return False
    try:
        _, state = read_session(source, canonical)
        if state.state != "unverified":
            return False
        _write_private_file(target_path, source.read_bytes())
        return True
    except (OSError, ValueError):
        return False


@contextmanager
def ephemeral_cookie_file(domain, *, secret_store=None):
    temp_dir = Path(tempfile.mkdtemp(prefix="linkget-cookie-"))
    os.chmod(temp_dir, 0o700)
    cookie_path = temp_dir / "cookies.txt"
    try:
        if not copy_saved(domain, cookie_path, secret_store=secret_store):
            raise FileNotFoundError(f"No saved login cookies for {domain}")
        yield cookie_path
    finally:
        secure_store._secure_wipe_and_unlink(cookie_path)
        shutil.rmtree(temp_dir, ignore_errors=True)


def status(domain, *, secret_store=None):
    canonical = _normalize_domain(domain)
    secret_bytes = _load_valid_secret_cookies(canonical, secret_store=secret_store)
    if secret_bytes is not None:
        temp_dir = Path(tempfile.mkdtemp(prefix="linkget-status-"))
        os.chmod(temp_dir, 0o700)
        temp_file = temp_dir / "cookies.txt"
        try:
            _write_private_file(temp_file, secret_bytes)
            jar, state = read_session(temp_file, canonical)
            return check_session(jar, canonical) if state.state == "unverified" else state
        except (OSError, ValueError):
            return Session("unavailable", "Saved authorization could not be read")
        finally:
            secure_store._secure_wipe_and_unlink(temp_file)
            shutil.rmtree(temp_dir, ignore_errors=True)
    path = path_for(canonical)
    if not path.is_file():
        return Session("missing", "Not saved")
    try:
        jar, state = read_session(path, canonical)
        return check_session(jar, canonical) if state.state == "unverified" else state
    except (OSError, ValueError):
        return Session("unavailable", "Saved authorization could not be read")


def logout(site, *, secret_store=None):
    domains = list(SITES.values()) if site == "all" else [_normalize_domain(site)]
    settings = preferences()
    blocked = set(settings.get("blocked", []))
    store = secret_store if secret_store is not None else _secret_store()
    try:
        available = set(store.list_secrets())
    except (secure_store.SecretStoreError, OSError):
        available = set()
    for domain in domains:
        for secret_name in _secret_candidates(domain):
            if secret_name in available:
                try:
                    store.delete_secret(secret_name)
                except (secure_store.SecretStoreError, OSError):
                    pass
        path_for(domain).unlink(missing_ok=True)
        blocked.add(domain)
    set_preferences(blocked=sorted(blocked))
