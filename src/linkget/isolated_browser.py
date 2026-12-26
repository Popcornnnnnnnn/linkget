"""Clean-room isolated browser profile launcher and stdlib CDP cookie reader (G20)."""
from __future__ import annotations

import base64
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import secrets
import shutil
import signal
import socket
import struct
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

if __package__:
    from .proxy_net import ManagedProcessGroup
else:
    from proxy_net import ManagedProcessGroup

__all__ = [
    "DEFAULT_PROFILE_BASE",
    "DEFAULT_REFRESH_INTERVAL_SECONDS",
    "SUPPORTED_BROWSERS",
    "BrowserCookie",
    "BrowserNotFoundError",
    "BrowserSession",
    "CdpError",
    "IsolatedBrowserError",
    "allocate_local_cdp_port",
    "build_browser_launch_args",
    "cookies_to_netscape_txt",
    "filter_cookies_by_domains",
    "find_browser_executable",
    "has_open_page",
    "isolated_profile_dir",
    "launch_login_window",
    "needs_refresh",
    "read_cookies_from_cdp_port",
    "read_cookies_via_cdp",
    "wait_for_account",
]

SUPPORTED_BROWSERS = ("chrome", "edge", "brave")
DEFAULT_REFRESH_INTERVAL_SECONDS = 1200.0
DEFAULT_PROFILE_BASE = Path.home() / "Library" / "Application Support" / "linkget" / "browser-profile"

_WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"

_MACOS_BROWSER_CANDIDATES: dict[str, tuple[str, ...]] = {
    "chrome": (
        "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
        str(Path.home() / "Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
    ),
    "edge": (
        "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
        str(Path.home() / "Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"),
    ),
    "brave": (
        "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser",
        str(Path.home() / "Applications/Brave Browser.app/Contents/MacOS/Brave Browser"),
    ),
}

_WHICH_BROWSER_CANDIDATES: dict[str, tuple[str, ...]] = {
    "chrome": ("google-chrome", "google-chrome-stable", "chromium"),
    "edge": ("microsoft-edge", "microsoft-edge-stable"),
    "brave": ("brave-browser", "brave"),
}


class IsolatedBrowserError(RuntimeError):
    """Base error for isolated browser session management."""


class BrowserNotFoundError(IsolatedBrowserError, FileNotFoundError):
    """Raised when no supported Chromium browser executable is found."""


class CdpError(IsolatedBrowserError):
    """Raised when DevTools Protocol discovery or WebSocket messaging fails."""


@dataclass(frozen=True)
class BrowserCandidate:
    name: str
    executable: Path


@dataclass(frozen=True)
class BrowserCookie:
    name: str
    value: str
    domain: str
    path: str = "/"
    expires: float | None = None
    http_only: bool = False
    secure: bool = False
    same_site: str | None = None

    def __repr__(self) -> str:
        return (
            f"BrowserCookie(name={self.name!r}, value='***', domain={self.domain!r}, "
            f"path={self.path!r}, expires={self.expires!r}, http_only={self.http_only!r}, "
            f"secure={self.secure!r})"
        )

    def to_netscape_line(self) -> str:
        clean = lambda s: str(s).replace("\r", "").replace("\n", "").replace("\t", "")
        domain = clean(self.domain)
        include_subdomains = "TRUE" if domain.startswith(".") else "FALSE"
        path = clean(self.path or "/")
        secure = "TRUE" if self.secure else "FALSE"
        expiry = str(int(self.expires)) if self.expires and self.expires > 0 else "0"
        prefix = "#HttpOnly_" if self.http_only else ""
        return "\t".join(
            [
                f"{prefix}{domain}",
                include_subdomains,
                path,
                secure,
                expiry,
                clean(self.name),
                clean(self.value),
            ]
        )


def cookies_to_netscape_txt(cookies: Sequence[BrowserCookie]) -> str:
    """Serialize cookies into Netscape HTTP Cookie File format."""
    lines = ["# Netscape HTTP Cookie File", ""]
    lines.extend(cookie.to_netscape_line() for cookie in cookies)
    return "\n".join(lines) + "\n"


def _normalize_browser_name(browser: str) -> str:
    if not isinstance(browser, str):
        raise ValueError("browser must be a string ('auto', 'chrome', 'edge', or 'brave').")
    cleaned = browser.strip().lower()
    if cleaned not in {"auto", *SUPPORTED_BROWSERS}:
        raise ValueError(f"Unsupported browser {browser!r}; choose from auto, chrome, edge, brave.")
    return cleaned


def _validate_login_url(url: str) -> str:
    if not isinstance(url, str) or not url.strip():
        raise ValueError("Login URL must be a non-empty string.")
    cleaned = url.strip()
    if cleaned.startswith("-") or any(ch.isspace() or ord(ch) < 32 for ch in cleaned):
        raise ValueError("Login URL contains disallowed leading flag or whitespace/control characters.")
    parsed = urllib.parse.urlsplit(cleaned)
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.netloc:
        raise ValueError("Login URL must use http:// or https:// with a valid host.")
    return cleaned


def find_browser_executable(
    browser: str = "auto",
    *,
    search_paths: Mapping[str, Sequence[str | Path]] | None = None,
    which_fn: Callable[[str], str | None] | None = None,
) -> BrowserCandidate:
    """Discover an installed Chrome, Edge, or Brave executable."""
    choice = _normalize_browser_name(browser)
    order = SUPPORTED_BROWSERS if choice == "auto" else (choice,)
    lookup_paths = search_paths if search_paths is not None else _MACOS_BROWSER_CANDIDATES
    resolver = which_fn or shutil.which

    for name in order:
        for raw_path in lookup_paths.get(name, ()):
            candidate = Path(raw_path)
            if candidate.is_file() and os.access(candidate, os.X_OK):
                return BrowserCandidate(name=name, executable=candidate)
        if search_paths is None:
            for bin_name in _WHICH_BROWSER_CANDIDATES.get(name, ()):
                found = resolver(bin_name)
                if found:
                    found_path = Path(found)
                    if found_path.is_file() and os.access(found_path, os.X_OK):
                        return BrowserCandidate(name=name, executable=found_path)

    raise BrowserNotFoundError(
        f"No supported browser executable found for {choice!r} (checked Chrome, Edge, Brave)."
    )


def isolated_profile_dir(
    browser: str,
    *,
    base_dir: str | Path | None = None,
    create: bool = True,
) -> Path:
    """Return the dedicated LinkGet isolated profile directory for a browser (0o700)."""
    cleaned = _normalize_browser_name(browser)
    if cleaned == "auto":
        raise ValueError("Specify a concrete browser ('chrome', 'edge', or 'brave') for profile dir.")
    root = Path(base_dir) if base_dir is not None else DEFAULT_PROFILE_BASE
    if root.is_symlink():
        raise IsolatedBrowserError("Refusing to use symlinked browser profile root directory.")
    profile = root / cleaned
    if profile.is_symlink():
        raise IsolatedBrowserError(f"Refusing to use symlinked browser profile directory: {profile}")
    if create:
        root.mkdir(parents=True, mode=0o700, exist_ok=True)
        os.chmod(root, 0o700)
        profile.mkdir(parents=True, mode=0o700, exist_ok=True)
        os.chmod(profile, 0o700)
    return profile


def allocate_local_cdp_port() -> int:
    """Allocate an available ephemeral TCP port bound strictly to 127.0.0.1."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def build_browser_launch_args(
    executable: str | Path,
    profile_dir: str | Path,
    cdp_port: int,
    *,
    url: str | None = None,
    headless: bool = False,
) -> list[str]:
    """Construct isolated Chromium launch arguments bound strictly to 127.0.0.1."""
    if isinstance(cdp_port, bool) or not isinstance(cdp_port, int) or not (1 <= cdp_port <= 65535):
        raise ValueError("cdp_port must be an integer between 1 and 65535.")
    args = [
        str(executable),
        f"--user-data-dir={Path(profile_dir)}",
        "--remote-debugging-address=127.0.0.1",
        f"--remote-debugging-port={cdp_port}",
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-sync",
        "--disable-background-networking",
        "--disable-component-update",
        "--disable-features=Translate,OptimizationHints",
    ]
    if headless:
        args.extend(["--headless=new", "--disable-gpu", "--mute-audio"])
    if url is not None:
        args.append(_validate_login_url(url))
    elif headless:
        args.append("about:blank")
    return args


class BrowserSession:
    """Managed isolated browser session with guaranteed process-group teardown."""

    def __init__(
        self,
        *,
        browser: str,
        executable: Path,
        profile_dir: Path,
        cdp_port: int,
        launch_args: Sequence[str],
        process_group: ManagedProcessGroup | object,
    ):
        self.browser = browser
        self.executable = executable
        self.profile_dir = profile_dir
        self.cdp_port = cdp_port
        self.launch_args = tuple(launch_args)
        self._process_group = process_group
        self._closed = False

    @property
    def cdp_http_url(self) -> str:
        return f"http://127.0.0.1:{self.cdp_port}"

    @property
    def pid(self) -> int | None:
        return getattr(self._process_group, "pid", None)

    def is_running(self) -> bool:
        fn = getattr(self._process_group, "is_running", None)
        return bool(fn()) if callable(fn) else False

    def close(self, grace_seconds: float = 2.0) -> None:
        if self._closed:
            return
        self._closed = True
        terminate_fn = getattr(self._process_group, "terminate", None)
        if callable(terminate_fn):
            terminate_fn(grace_seconds=grace_seconds)

    def __enter__(self) -> BrowserSession:
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()


def _app_bundle(executable: Path) -> Path | None:
    """The .app that holds a macOS browser executable."""
    if sys.platform != "darwin":
        return None
    return next((parent for parent in executable.parents if parent.suffix == ".app"), None)


class _AppProcess:
    """A browser window opened by macOS, like one opened from the Dock.

    A browser started directly by a background process can be marked frontmost before it is
    ready to become active. Its window then stays gray and ignores clicks and typing.
    """

    def __init__(self, bundle: Path, args: Sequence[str]):
        self._arguments = list(args[1:])
        self._bundle = bundle
        # `open -W` runs until the app quits.
        self._opener = ManagedProcessGroup(
            ["/usr/bin/open", "-n", "-W", "-a", str(bundle), "--args", *self._arguments],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        self._opener.start()

    @property
    def pid(self) -> int | None:
        """The main browser process, recognized by its app, profile and debugging port."""
        given = [f" {item} " for item in self._arguments if item.startswith(("--remote-debugging-port=", "--user-data-dir="))]
        listing = subprocess.run(
            ["/bin/ps", "-axww", "-o", "pid=,command="], capture_output=True, text=True, errors="replace", timeout=10,
        ).stdout
        for line in listing.splitlines():
            number, _, command = line.strip().partition(" ")
            if (command.lstrip().startswith(f"{self._bundle}/Contents/MacOS/") and " --type=" not in command
                    and all(item in command + " " for item in given)):
                return int(number)
        return None

    def is_running(self) -> bool:
        return self._opener.is_running()

    def terminate(self, grace_seconds: float = 2.0) -> None:
        try:
            # The browser may not have started yet.
            started_by = time.monotonic() + 5.0
            while (pid := self.pid) is None and self.is_running() and time.monotonic() < started_by:
                time.sleep(0.1)
            for sig in (signal.SIGTERM, signal.SIGKILL):
                if pid is None or not self.is_running():
                    break
                os.kill(pid, sig)
                deadline = time.monotonic() + max(0.0, grace_seconds)
                while self.is_running() and time.monotonic() < deadline:
                    time.sleep(0.05)
        except (ProcessLookupError, subprocess.SubprocessError):
            pass
        finally:
            self._opener.terminate(grace_seconds=grace_seconds)


def launch_login_window(
    url: str,
    *,
    browser: str = "auto",
    profile_base_dir: str | Path | None = None,
    executable: str | Path | None = None,
    cdp_port: int | None = None,
    process_launcher: Callable[[list[str]], object] | None = None,
) -> BrowserSession:
    """Launch an interactive isolated browser window for user sign-in."""
    safe_url = _validate_login_url(url)
    if executable is not None:
        chosen_name = _normalize_browser_name(browser)
        if chosen_name == "auto":
            chosen_name = "chrome"
        candidate = BrowserCandidate(name=chosen_name, executable=Path(executable))
    else:
        candidate = find_browser_executable(browser)

    profile = isolated_profile_dir(candidate.name, base_dir=profile_base_dir, create=True)
    port = cdp_port if cdp_port is not None else allocate_local_cdp_port()
    args = build_browser_launch_args(
        candidate.executable,
        profile,
        port,
        url=safe_url,
        headless=False,
    )
    if process_launcher is not None:
        group = process_launcher(args)
    elif bundle := _app_bundle(candidate.executable):
        group = _AppProcess(bundle, args)
    else:
        group = ManagedProcessGroup(
            args,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        group.start()
    return BrowserSession(
        browser=candidate.name,
        executable=candidate.executable,
        profile_dir=profile,
        cdp_port=port,
        launch_args=args,
        process_group=group,
    )


class _MinimalCdpWebSocket:
    """Pure-stdlib RFC 6455 WebSocket client restricted to loopback CDP endpoints."""

    def __init__(self, ws_url: str, *, timeout: float = 10.0):
        parsed = urllib.parse.urlsplit(ws_url)
        if parsed.scheme.lower() != "ws":
            raise CdpError("CDP WebSocket URL must use ws:// on loopback.")
        host = (parsed.hostname or "").lower()
        if host not in {"127.0.0.1", "localhost", "::1"}:
            raise CdpError("Refusing to connect CDP WebSocket to a non-loopback host.")
        port = parsed.port or 80
        path = parsed.path or "/"
        if parsed.query:
            path = f"{path}?{parsed.query}"

        self._sock = socket.create_connection((host, port), timeout=timeout)
        self._sock.settimeout(timeout)
        self._buf = bytearray()
        self._next_id = 1
        try:
            self._handshake(host, port, path)
        except BaseException:
            self.close()
            raise

    def _recv_exact(self, count: int) -> bytes:
        while len(self._buf) < count:
            chunk = self._sock.recv(max(4096, count - len(self._buf)))
            if not chunk:
                raise CdpError("CDP WebSocket closed unexpectedly.")
            self._buf.extend(chunk)
        data = bytes(self._buf[:count])
        del self._buf[:count]
        return data

    def _handshake(self, host: str, port: int, path: str) -> None:
        ws_key = base64.b64encode(secrets.token_bytes(16)).decode("ascii")
        expected_accept = base64.b64encode(
            hashlib.sha1((ws_key + _WS_GUID).encode("ascii")).digest()
        ).decode("ascii")
        request = (
            f"GET {path} HTTP/1.1\r\n"
            f"Host: {host}:{port}\r\n"
            f"Upgrade: websocket\r\n"
            f"Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {ws_key}\r\n"
            f"Sec-WebSocket-Version: 13\r\n"
            f"\r\n"
        ).encode("ascii")
        self._sock.sendall(request)

        while b"\r\n\r\n" not in self._buf:
            chunk = self._sock.recv(4096)
            if not chunk:
                raise CdpError("CDP WebSocket handshake closed before response headers.")
            self._buf.extend(chunk)
            if len(self._buf) > 65536:
                raise CdpError("CDP WebSocket handshake headers exceeded limit.")

        sep = self._buf.index(b"\r\n\r\n")
        header_block = bytes(self._buf[:sep]).decode("iso-8859-1")
        del self._buf[: sep + 4]

        lines = header_block.split("\r\n")
        if not lines or " 101 " not in lines[0]:
            raise CdpError(f"CDP WebSocket upgrade failed: {lines[0] if lines else 'empty'}")
        headers: dict[str, str] = {}
        for line in lines[1:]:
            if ":" in line:
                k, v = line.split(":", 1)
                headers[k.strip().lower()] = v.strip()
        if headers.get("sec-websocket-accept") != expected_accept:
            raise CdpError("CDP WebSocket handshake Sec-WebSocket-Accept mismatch.")

    def _send_frame(self, opcode: int, payload: bytes) -> None:
        mask_key = secrets.token_bytes(4)
        length = len(payload)
        header = bytearray([0x80 | (opcode & 0x0F)])
        if length < 126:
            header.append(0x80 | length)
        elif length < 65536:
            header.append(0x80 | 126)
            header.extend(struct.pack("!H", length))
        else:
            header.append(0x80 | 127)
            header.extend(struct.pack("!Q", length))
        header.extend(mask_key)
        masked = bytes(b ^ mask_key[i % 4] for i, b in enumerate(payload))
        self._sock.sendall(bytes(header) + masked)

    def _recv_message(self) -> str:
        fragments: list[bytes] = []
        while True:
            b0, b1 = self._recv_exact(2)
            fin = (b0 & 0x80) != 0
            opcode = b0 & 0x0F
            masked = (b1 & 0x80) != 0
            length = b1 & 0x7F
            if length == 126:
                length = struct.unpack("!H", self._recv_exact(2))[0]
            elif length == 127:
                length = struct.unpack("!Q", self._recv_exact(8))[0]
            mask_key = self._recv_exact(4) if masked else b""
            payload = self._recv_exact(length) if length else b""
            if masked:
                payload = bytes(b ^ mask_key[i % 4] for i, b in enumerate(payload))

            if opcode == 0x9:  # Ping
                self._send_frame(0xA, payload)
                continue
            if opcode == 0xA:  # Pong
                continue
            if opcode == 0x8:  # Close
                raise CdpError("CDP WebSocket closed by peer.")
            fragments.append(payload)
            if fin:
                return b"".join(fragments).decode("utf-8", errors="replace")

    def send_command(
        self,
        method: str,
        params: Mapping[str, object] | None = None,
        *,
        timeout: float = 10.0,
    ) -> dict[str, object]:
        req_id = self._next_id
        self._next_id += 1
        message = json.dumps({"id": req_id, "method": method, "params": dict(params or {})})
        self._sock.settimeout(timeout)
        self._send_frame(0x1, message.encode("utf-8"))

        deadline = time.monotonic() + timeout
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise CdpError(f"CDP command {method!r} timed out.")
            self._sock.settimeout(remaining)
            raw = self._recv_message()
            data = json.loads(raw)
            if not isinstance(data, dict) or data.get("id") != req_id:
                continue
            if "error" in data and data["error"] is not None:
                err_obj = data["error"]
                err_msg = err_obj.get("message", "unknown CDP error") if isinstance(err_obj, dict) else str(err_obj)
                raise CdpError(f"CDP {method} failed: {err_msg}")
            result = data.get("result")
            return result if isinstance(result, dict) else {}

    def close(self) -> None:
        try:
            self._send_frame(0x8, b"")
        except Exception:
            pass
        try:
            self._sock.close()
        except OSError:
            pass

    def __enter__(self) -> _MinimalCdpWebSocket:
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()


def _discover_cdp_ws_url(cdp_port: int, *, timeout: float = 10.0) -> str:
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    deadline = time.monotonic() + timeout
    last_err: Exception | None = None
    endpoints = (
        f"http://127.0.0.1:{cdp_port}/json/version",
        f"http://127.0.0.1:{cdp_port}/json/list",
    )
    while time.monotonic() < deadline:
        for url in endpoints:
            try:
                resp = opener.open(url, timeout=min(1.0, max(0.1, deadline - time.monotonic())))
                try:
                    payload = json.loads(resp.read().decode("utf-8"))
                finally:
                    resp.close()
                if isinstance(payload, dict) and isinstance(payload.get("webSocketDebuggerUrl"), str):
                    return payload["webSocketDebuggerUrl"]
                if isinstance(payload, list):
                    for item in payload:
                        if isinstance(item, dict) and isinstance(item.get("webSocketDebuggerUrl"), str):
                            return item["webSocketDebuggerUrl"]
            except (urllib.error.URLError, OSError, ValueError) as exc:
                last_err = exc
        time.sleep(0.05)
    raise CdpError(f"Timed out waiting for local CDP endpoint on 127.0.0.1:{cdp_port}: {last_err}")


def _domain_matches(cookie_domain: str, target_domain: str) -> bool:
    raw_c = cookie_domain.strip().lower()
    is_wildcard = raw_c.startswith(".")
    c = raw_c.lstrip(".")
    t = target_domain.strip().lower().lstrip(".")
    if not c or not t:
        return False
    if c == t or c.endswith("." + t):
        return True
    if is_wildcard and "." in c and t.endswith("." + c):
        return True
    return False


def filter_cookies_by_domains(
    cookies: Iterable[BrowserCookie],
    domains: Sequence[str] = (),
    *,
    now: float | None = None,
    include_expired: bool = False,
) -> list[BrowserCookie]:
    """Filter cookies by normalized domain suffixes and drop expired cookies."""
    current = time.time() if now is None else float(now)
    normalized_targets = [d.strip().lower().lstrip(".") for d in domains if isinstance(d, str) and d.strip()]
    result: list[BrowserCookie] = []
    for cookie in cookies:
        if not include_expired and cookie.expires is not None and cookie.expires > 0 and cookie.expires < current:
            continue
        if normalized_targets and not any(_domain_matches(cookie.domain, t) for t in normalized_targets):
            continue
        result.append(cookie)
    return result


def _parse_cdp_cookies(raw_cookies: object) -> list[BrowserCookie]:
    if not isinstance(raw_cookies, list):
        return []
    parsed: list[BrowserCookie] = []
    for row in raw_cookies:
        if not isinstance(row, dict):
            continue
        name = row.get("name")
        value = row.get("value")
        domain = row.get("domain")
        if not isinstance(name, str) or not isinstance(value, str) or not isinstance(domain, str):
            continue
        expires_raw = row.get("expires")
        expires: float | None = None
        if isinstance(expires_raw, (int, float)) and not isinstance(expires_raw, bool) and expires_raw > 0:
            expires = float(expires_raw)
        parsed.append(
            BrowserCookie(
                name=name,
                value=value,
                domain=domain,
                path=str(row.get("path") or "/"),
                expires=expires,
                http_only=bool(row.get("httpOnly", False)),
                secure=bool(row.get("secure", False)),
                same_site=row.get("sameSite") if isinstance(row.get("sameSite"), str) else None,
            )
        )
    return parsed


def _fetch_cookies_from_caller(cdp_caller: Callable[[str, Mapping[str, object]], Mapping[str, object]]) -> list[BrowserCookie]:
    last_error: Exception | None = None
    for method in ("Storage.getCookies", "Network.getAllCookies"):
        try:
            response = cdp_caller(method, {})
            if isinstance(response, Mapping) and "cookies" in response:
                return _parse_cdp_cookies(response.get("cookies"))
        except Exception as exc:
            last_error = exc
    raise CdpError(f"Failed to read cookies over CDP: {last_error}")


def read_cookies_from_cdp_port(
    cdp_port: int,
    domains: Sequence[str] = (),
    *,
    timeout: float = 3.0,
    now: float | None = None,
    include_expired: bool = False,
) -> list[BrowserCookie]:
    """Read cookies from an already-running browser's local loopback CDP port."""
    if isinstance(cdp_port, bool) or not isinstance(cdp_port, int) or not (1 <= cdp_port <= 65535):
        raise ValueError("cdp_port must be an integer between 1 and 65535.")
    target_ws = _discover_cdp_ws_url(cdp_port, timeout=timeout)
    with _MinimalCdpWebSocket(target_ws, timeout=timeout) as ws:
        raw = _fetch_cookies_from_caller(lambda m, p: ws.send_command(m, p, timeout=timeout))
    return filter_cookies_by_domains(raw, domains, now=now, include_expired=include_expired)


def read_cookies_via_cdp(
    domains: Sequence[str] = (),
    *,
    browser: str = "auto",
    profile_base_dir: str | Path | None = None,
    executable: str | Path | None = None,
    cdp_port: int | None = None,
    timeout: float = 15.0,
    cdp_caller: Callable[[str, Mapping[str, object]], Mapping[str, object]] | None = None,
    ws_url: str | None = None,
    process_launcher: Callable[[list[str]], object] | None = None,
    now: float | None = None,
    include_expired: bool = False,
) -> list[BrowserCookie]:
    """Read cookies from the isolated browser profile via CDP with guaranteed process cleanup."""
    if cdp_caller is not None:
        raw = _fetch_cookies_from_caller(cdp_caller)
        return filter_cookies_by_domains(raw, domains, now=now, include_expired=include_expired)

    if ws_url is not None:
        with _MinimalCdpWebSocket(ws_url, timeout=timeout) as ws:
            raw = _fetch_cookies_from_caller(lambda m, p: ws.send_command(m, p, timeout=timeout))
        return filter_cookies_by_domains(raw, domains, now=now, include_expired=include_expired)

    if executable is not None:
        chosen_name = _normalize_browser_name(browser)
        if chosen_name == "auto":
            chosen_name = "chrome"
        candidate = BrowserCandidate(name=chosen_name, executable=Path(executable))
    else:
        candidate = find_browser_executable(browser)

    profile = isolated_profile_dir(candidate.name, base_dir=profile_base_dir, create=True)
    port = cdp_port if cdp_port is not None else allocate_local_cdp_port()
    args = build_browser_launch_args(candidate.executable, profile, port, headless=True)

    group: object
    if process_launcher is not None:
        group = process_launcher(args)
    else:
        group = ManagedProcessGroup(
            args,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        group.start()

    try:
        target_ws = _discover_cdp_ws_url(port, timeout=timeout)
        with _MinimalCdpWebSocket(target_ws, timeout=timeout) as ws:
            raw = _fetch_cookies_from_caller(lambda m, p: ws.send_command(m, p, timeout=timeout))
        return filter_cookies_by_domains(raw, domains, now=now, include_expired=include_expired)
    finally:
        terminate_fn = getattr(group, "terminate", None)
        if callable(terminate_fn):
            terminate_fn()


def has_open_page(cdp_port: int, *, timeout: float = 1.0) -> bool | None:
    """Whether the browser still shows a page, or None if it cannot tell.

    On macOS the browser keeps running after its last window is closed.
    """
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(f"http://127.0.0.1:{cdp_port}/json/list", timeout=timeout) as response:
            targets = json.loads(response.read().decode("utf-8"))
    except (urllib.error.URLError, OSError, ValueError):
        return None
    if not isinstance(targets, list):
        return None
    return any(isinstance(item, dict) and item.get("type") == "page" for item in targets)


def wait_for_account(
    session: BrowserSession,
    read_cookies: Callable[[], list[BrowserCookie]],
    login_values: Callable[[list[BrowserCookie]], object],
    check: Callable[[list[BrowserCookie]], str],
    *,
    poll_interval: float = 1.5,
    timeout: float = 600.0,
    recheck_polls: int = 5,
    page_open: Callable[[], bool | None] | None = None,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> tuple[list[BrowserCookie], str]:
    """Poll a sign-in window until the site itself confirms an account.

    Sites give visitors cookies with the same names as a login, so `check` must ask
    the site. It runs when `login_values` change, and every few polls in case the
    site upgrades the same cookie. Returns the last cookies and state, "valid" only
    if confirmed. Ends early when the window is closed.
    """
    cookies: list[BrowserCookie] = []
    state = "missing"
    checked: object = None
    polls_since_check = 0
    page_seen = False
    polls_without_page = 0
    deadline = clock() + max(0.0, float(timeout))
    while session.is_running() and clock() < deadline:
        shown = page_open() if page_open is not None else None
        if shown:
            page_seen = True
        polls_without_page = polls_without_page + 1 if shown is False else 0
        try:
            current = read_cookies()
        except (CdpError, OSError, ValueError):
            current = []
        values = login_values(current)
        polls_since_check += 1
        if values and (values != checked or polls_since_check >= recheck_polls):
            cookies, checked, polls_since_check = current, values, 0
            state = check(current)
            if state == "valid":
                break
        # Before the first page appears, allow the browser a few polls to open it.
        if polls_without_page and (page_seen or polls_without_page >= 5):
            break
        sleep(max(0.0, float(poll_interval)))
    return cookies, state


def needs_refresh(
    last_refreshed_at: float | None,
    *,
    min_interval_seconds: float = DEFAULT_REFRESH_INTERVAL_SECONDS,
    now: float | None = None,
) -> bool:
    """Return True when cached browser cookies are missing or older than min_interval_seconds."""
    if min_interval_seconds < 0:
        raise ValueError("min_interval_seconds must be >= 0.")
    if last_refreshed_at is None or last_refreshed_at <= 0:
        return True
    current = time.time() if now is None else float(now)
    return (current - float(last_refreshed_at)) >= float(min_interval_seconds)
