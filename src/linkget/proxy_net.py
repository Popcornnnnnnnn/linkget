"""Clean-room proxy resolution, macOS system proxy discovery, and POSIX process-group isolation."""
from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
import ipaddress
import os
import re
import signal
import subprocess
import sys
import time
import urllib.parse

__all__ = [
    "DEFAULT_NICE_DELTA",
    "ManagedProcessGroup",
    "ResolvedProxy",
    "SystemProxyConfig",
    "apply_low_priority_preexec",
    "normalize_proxy_url",
    "parse_scutil_proxy",
    "read_macos_system_proxy",
    "redact_proxy_url",
    "resolve_proxy",
]

DEFAULT_NICE_DELTA = 10
_ALLOWED_PROXY_SCHEMES = frozenset({"http", "https", "socks4", "socks4a", "socks5", "socks5h"})
_DIRECT_TOKENS = frozenset({"none", "direct", "off", "false"})
_ENV_PROXY_KEYS = (
    "HTTPS_PROXY",
    "https_proxy",
    "ALL_PROXY",
    "all_proxy",
    "HTTP_PROXY",
    "http_proxy",
)
_ENV_NO_PROXY_KEYS = ("NO_PROXY", "no_proxy")
_SCUTIL_KV_RE = re.compile(r"^\s*([A-Za-z0-9_]+)\s*:\s*(.*?)\s*$")
_SCUTIL_ARR_ITEM_RE = re.compile(r"^\s*\d+\s*:\s*(.*?)\s*$")


@dataclass(frozen=True)
class SystemProxyConfig:
    """Normalized representation of macOS `scutil --proxy` settings."""

    http: str | None = None
    https: str | None = None
    socks: str | None = None
    exceptions: tuple[str, ...] = ()
    pac_url: str | None = None

    @property
    def preferred_url(self) -> str | None:
        return self.https or self.http or self.socks

    def as_urllib_proxies(self) -> dict[str, str]:
        mapping: dict[str, str] = {}
        if self.http:
            mapping["http"] = self.http
        elif self.socks:
            mapping["http"] = self.socks
        if self.https:
            mapping["https"] = self.https
        elif self.http:
            mapping["https"] = self.http
        elif self.socks:
            mapping["https"] = self.socks
        return mapping


@dataclass(frozen=True)
class ResolvedProxy:
    """Effective proxy decision with provenance and redacted display form."""

    url: str | None
    source: str  # "explicit" | "config" | "env" | "macos" | "none"
    redacted_url: str
    no_proxy: tuple[str, ...] = ()
    proxies: dict[str, str] = field(default_factory=dict)


def _format_host_port(scheme: str, host: str, port_raw: str | None) -> str | None:
    cleaned_host = host.strip()
    if not cleaned_host or any(ch.isspace() or ord(ch) < 32 for ch in cleaned_host):
        return None
    if "://" in cleaned_host:
        return normalize_proxy_url(cleaned_host)

    # Wrap raw IPv6 addresses in brackets.
    host_display = cleaned_host
    if ":" in cleaned_host and not (cleaned_host.startswith("[") and cleaned_host.endswith("]")):
        try:
            ipaddress.ip_address(cleaned_host)
            host_display = f"[{cleaned_host}]"
        except ValueError:
            pass

    port_suffix = ""
    if port_raw is not None and str(port_raw).strip():
        try:
            port_num = int(str(port_raw).strip())
        except ValueError:
            return None
        if not (1 <= port_num <= 65535):
            return None
        port_suffix = f":{port_num}"
    return f"{scheme}://{host_display}{port_suffix}"


def normalize_proxy_url(raw: str | None) -> str | None:
    """Validate and normalize a proxy URL, returning None for empty values."""
    if raw is None:
        return None
    if not isinstance(raw, str):
        raise ValueError("Proxy URL must be a string.")
    cleaned = raw.strip()
    if not cleaned:
        return None
    if any(ch.isspace() or ord(ch) < 32 for ch in cleaned):
        raise ValueError("Proxy URL must not contain whitespace or control characters.")
    if "://" not in cleaned:
        cleaned = f"http://{cleaned}"
    parsed = urllib.parse.urlsplit(cleaned)
    scheme = parsed.scheme.lower()
    if scheme not in _ALLOWED_PROXY_SCHEMES:
        raise ValueError(f"Unsupported proxy scheme: {scheme!r}")
    if not parsed.hostname:
        raise ValueError("Proxy URL must specify a host.")
    # Validate port if provided.
    try:
        _ = parsed.port
    except ValueError as exc:
        raise ValueError("Proxy URL has an invalid port.") from exc
    return urllib.parse.urlunsplit((scheme, parsed.netloc, parsed.path, parsed.query, ""))


def redact_proxy_url(url: str | None) -> str:
    """Mask proxy credentials and query parameter values for safe logs and errors."""
    if not url:
        return ""
    try:
        parsed = urllib.parse.urlsplit(url)
    except ValueError:
        return "<invalid-proxy-url>"
    netloc = parsed.netloc
    if "@" in netloc:
        _, host_part = netloc.rsplit("@", 1)
        netloc = f"***@{host_part}"
    query = ""
    if parsed.query:
        pairs = urllib.parse.parse_qsl(parsed.query, keep_blank_values=True)
        query = urllib.parse.urlencode([(k, "REDACTED") for k, _ in pairs], doseq=True)
    return urllib.parse.urlunsplit((parsed.scheme, netloc, parsed.path, query, ""))


def parse_scutil_proxy(output: str) -> SystemProxyConfig:
    """Parse macOS `scutil --proxy` output into a normalized SystemProxyConfig."""
    if not isinstance(output, str) or not output.strip():
        return SystemProxyConfig()

    scalars: dict[str, str] = {}
    exceptions: list[str] = []
    in_exceptions = False

    for raw_line in output.splitlines():
        stripped = raw_line.strip()
        if not stripped:
            continue
        if in_exceptions:
            if stripped == "}":
                in_exceptions = False
                continue
            item_match = _SCUTIL_ARR_ITEM_RE.match(raw_line)
            if item_match:
                val = item_match.group(1).strip()
                if val:
                    exceptions.append(val)
            continue

        if stripped.startswith("ExceptionsList") and "<array>" in stripped:
            in_exceptions = True
            continue

        kv_match = _SCUTIL_KV_RE.match(raw_line)
        if kv_match:
            key, value = kv_match.group(1), kv_match.group(2).strip()
            if not value.startswith("<"):
                scalars[key] = value

    http_url: str | None = None
    if scalars.get("HTTPEnable") == "1" and scalars.get("HTTPProxy"):
        http_url = _format_host_port("http", scalars["HTTPProxy"], scalars.get("HTTPPort"))

    https_url: str | None = None
    if scalars.get("HTTPSEnable") == "1" and scalars.get("HTTPSProxy"):
        https_url = _format_host_port("http", scalars["HTTPSProxy"], scalars.get("HTTPSPort"))

    socks_url: str | None = None
    if scalars.get("SOCKSEnable") == "1" and scalars.get("SOCKSProxy"):
        socks_url = _format_host_port("socks5h", scalars["SOCKSProxy"], scalars.get("SOCKSPort"))

    pac_url: str | None = None
    if scalars.get("ProxyAutoConfigEnable") == "1" and scalars.get("ProxyAutoConfigURLString"):
        candidate = scalars["ProxyAutoConfigURLString"].strip()
        if candidate.lower().startswith(("http://", "https://")):
            pac_url = candidate

    return SystemProxyConfig(
        http=http_url,
        https=https_url,
        socks=socks_url,
        exceptions=tuple(exceptions),
        pac_url=pac_url,
    )


def read_macos_system_proxy(
    scutil_output: str | None = None,
    *,
    runner: Callable[..., subprocess.CompletedProcess[str]] | None = None,
    timeout: float = 5.0,
) -> SystemProxyConfig:
    """Read and parse macOS system proxy settings (offline when scutil_output is provided)."""
    if scutil_output is not None:
        return parse_scutil_proxy(scutil_output)
    if sys.platform != "darwin" and runner is None:
        return SystemProxyConfig()
    exec_fn = runner or subprocess.run
    try:
        completed = exec_fn(
            ["/usr/sbin/scutil", "--proxy"],
            capture_output=True,
            text=True,
            timeout=timeout,
            stdin=subprocess.DEVNULL,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return SystemProxyConfig()
    if completed.returncode != 0:
        return SystemProxyConfig()
    return parse_scutil_proxy(completed.stdout or "")


def _parse_no_proxy_env(env: Mapping[str, str]) -> tuple[str, ...]:
    for key in _ENV_NO_PROXY_KEYS:
        raw = env.get(key)
        if raw and raw.strip():
            return tuple(part.strip() for part in raw.split(",") if part.strip())
    return ()


def _is_direct_opt_out(raw: str | None) -> bool:
    return isinstance(raw, str) and raw.strip().lower() in _DIRECT_TOKENS


def resolve_proxy(
    explicit_proxy: str | None = None,
    config_proxy: str | None = None,
    env: Mapping[str, str] | None = None,
    macos_proxy_reader: Callable[[], SystemProxyConfig] | None = None,
) -> ResolvedProxy:
    """Resolve effective proxy following precedence: explicit > config > env > macOS system proxy."""
    env_map = os.environ if env is None else env
    env_no_proxy = _parse_no_proxy_env(env_map)

    # 1. Explicit CLI flag (--proxy)
    if explicit_proxy is not None and explicit_proxy.strip():
        if _is_direct_opt_out(explicit_proxy):
            return ResolvedProxy(url=None, source="explicit", redacted_url="", no_proxy=env_no_proxy, proxies={})
        normalized = normalize_proxy_url(explicit_proxy)
        assert normalized is not None
        return ResolvedProxy(
            url=normalized,
            source="explicit",
            redacted_url=redact_proxy_url(normalized),
            no_proxy=env_no_proxy,
            proxies={"http": normalized, "https": normalized},
        )

    # 2. Saved config default
    if config_proxy is not None and config_proxy.strip():
        if _is_direct_opt_out(config_proxy):
            return ResolvedProxy(url=None, source="config", redacted_url="", no_proxy=env_no_proxy, proxies={})
        normalized = normalize_proxy_url(config_proxy)
        assert normalized is not None
        return ResolvedProxy(
            url=normalized,
            source="config",
            redacted_url=redact_proxy_url(normalized),
            no_proxy=env_no_proxy,
            proxies={"http": normalized, "https": normalized},
        )

    # 3. Environment variables (HTTPS_PROXY > ALL_PROXY > HTTP_PROXY)
    env_http = normalize_proxy_url(env_map.get("HTTP_PROXY") or env_map.get("http_proxy"))
    env_https = normalize_proxy_url(env_map.get("HTTPS_PROXY") or env_map.get("https_proxy"))
    env_all = normalize_proxy_url(env_map.get("ALL_PROXY") or env_map.get("all_proxy"))
    chosen_env: str | None = None
    for key in _ENV_PROXY_KEYS:
        val = env_map.get(key)
        if val and val.strip():
            chosen_env = normalize_proxy_url(val)
            if chosen_env:
                break
    if chosen_env:
        proxies: dict[str, str] = {}
        if env_http or env_all:
            proxies["http"] = env_http or env_all or chosen_env
        else:
            proxies["http"] = chosen_env
        if env_https or env_all:
            proxies["https"] = env_https or env_all or chosen_env
        else:
            proxies["https"] = chosen_env
        return ResolvedProxy(
            url=chosen_env,
            source="env",
            redacted_url=redact_proxy_url(chosen_env),
            no_proxy=env_no_proxy,
            proxies=proxies,
        )

    # 4. macOS system proxy fallback
    reader = macos_proxy_reader or read_macos_system_proxy
    sys_cfg = reader()
    if sys_cfg and sys_cfg.preferred_url:
        preferred = sys_cfg.preferred_url
        merged_no_proxy = tuple(dict.fromkeys((*env_no_proxy, *sys_cfg.exceptions)))
        return ResolvedProxy(
            url=preferred,
            source="macos",
            redacted_url=redact_proxy_url(preferred),
            no_proxy=merged_no_proxy,
            proxies=sys_cfg.as_urllib_proxies(),
        )

    return ResolvedProxy(url=None, source="none", redacted_url="", no_proxy=env_no_proxy, proxies={})


def apply_low_priority_preexec(
    nice_delta: int = DEFAULT_NICE_DELTA,
    *,
    new_session: bool = True,
) -> Callable[[], None]:
    """Return a POSIX child preexec hook establishing process-group isolation and polite CPU nice."""
    if isinstance(nice_delta, bool) or not isinstance(nice_delta, int) or not (0 <= nice_delta <= 19):
        raise ValueError("nice_delta must be an integer between 0 and 19.")

    def _preexec() -> None:
        if new_session and hasattr(os, "setsid"):
            os.setsid()
        if nice_delta > 0 and hasattr(os, "nice"):
            try:
                os.nice(nice_delta)
            except OSError:
                pass

    return _preexec


class ManagedProcessGroup:
    """Context-managed POSIX process group ensuring child trees terminate cleanly on exit/cancel."""

    def __init__(
        self,
        args: Sequence[str],
        *,
        low_priority: bool = False,
        nice_delta: int = DEFAULT_NICE_DELTA,
        cwd: str | os.PathLike[str] | None = None,
        env: Mapping[str, str] | None = None,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text: bool = False,
    ):
        self.args = list(args)
        if not self.args:
            raise ValueError("ManagedProcessGroup requires a non-empty command.")
        self.low_priority = low_priority
        self.nice_delta = nice_delta
        self._cwd = cwd
        self._env = dict(env) if env is not None else None
        self._stdin = stdin
        self._stdout = stdout
        self._stderr = stderr
        self._text = text
        self.proc: subprocess.Popen | None = None
        self.pgid: int | None = None
        self._terminated = False

    @property
    def pid(self) -> int | None:
        return self.proc.pid if self.proc is not None else None

    def start(self) -> subprocess.Popen:
        if self.proc is not None:
            return self.proc
        popen_kwargs: dict[str, object] = {
            "cwd": self._cwd,
            "env": self._env,
            "stdin": self._stdin,
            "stdout": self._stdout,
            "stderr": self._stderr,
            "text": self._text,
        }
        if self.low_priority:
            popen_kwargs["preexec_fn"] = apply_low_priority_preexec(
                self.nice_delta,
                new_session=True,
            )
        else:
            popen_kwargs["start_new_session"] = True
        self.proc = subprocess.Popen(self.args, **popen_kwargs)  # type: ignore[arg-type]
        if hasattr(os, "getpgid"):
            try:
                self.pgid = os.getpgid(self.proc.pid)
            except OSError:
                self.pgid = self.proc.pid
        return self.proc

    def is_running(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def wait(self, timeout: float | None = None) -> int:
        if self.proc is None:
            raise RuntimeError("Process group has not been started.")
        return self.proc.wait(timeout=timeout)

    def _signal_group(self, sig: int) -> None:
        if self.pgid is not None and hasattr(os, "killpg"):
            try:
                os.killpg(self.pgid, sig)
                return
            except ProcessLookupError:
                return
            except PermissionError:
                pass
        if self.proc is not None and self.proc.poll() is None:
            try:
                self.proc.send_signal(sig)
            except ProcessLookupError:
                pass

    def terminate(self, grace_seconds: float = 2.0) -> int | None:
        """Terminate the entire process group (SIGTERM -> grace -> SIGKILL) and close pipes."""
        if self.proc is None:
            return None
        if self._terminated:
            return self.proc.poll()
        self._terminated = True
        try:
            self._signal_group(signal.SIGTERM)
            deadline = time.monotonic() + max(0.0, grace_seconds)
            while self.proc.poll() is None and time.monotonic() < deadline:
                remaining = max(0.01, min(0.05, deadline - time.monotonic()))
                try:
                    self.proc.wait(timeout=remaining)
                    break
                except subprocess.TimeoutExpired:
                    continue
            # Always send SIGKILL to the process group if leader is still alive OR grandchildren might linger.
            if self.proc.poll() is None:
                self._signal_group(signal.SIGKILL)
                try:
                    self.proc.wait(timeout=2.0)
                except subprocess.TimeoutExpired:
                    pass
            elif self.pgid is not None and hasattr(os, "killpg"):
                # Reap any remaining children/grandchildren in the process group after leader exited.
                try:
                    os.killpg(self.pgid, signal.SIGKILL)
                except (ProcessLookupError, PermissionError):
                    pass
            return self.proc.poll()
        finally:
            for stream in (self.proc.stdin, self.proc.stdout, self.proc.stderr):
                if stream is not None:
                    try:
                        stream.close()
                    except OSError:
                        pass

    def __enter__(self) -> ManagedProcessGroup:
        self.start()
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.terminate()
