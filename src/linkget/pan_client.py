"""Clean-Room MIT Python JSON-RPC 2.0 stdio client for the LinkGet Go pan-engine.

Provides:
- Subprocess lifecycle management & POSIX process-group cleanup for `linkget-pan`
- Line-delimited JSON-RPC 2.0 request/response dispatch with background event streaming
- Typed error hierarchy & dataclasses
- Pure-Python fallback link detector (Baidu, Quark, 123Pan, Mega, PikPak,
  Magnet btih/btmh, .torrent, bare 40-hex infohash, Thunder AA..ZZ, Telegram)
"""

from __future__ import annotations

import base64
from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import platform
import queue
import re
import shutil
import signal
import subprocess
import sys
import threading
from typing import Any, Callable
from urllib.parse import parse_qs, urlencode, urlsplit, urlunsplit


# The engine gives up a little earlier and says why.
TRANSFER_TIMEOUT = 24 * 3600 + 60.0


class PanEngineError(Exception):
    """Base error for LinkGet Go transfer engine operations."""


class PanBinaryNotFoundError(PanEngineError):
    """Raised when the `linkget-pan` binary cannot be located or built."""


class PanProcessError(PanEngineError):
    """Raised when the `linkget-pan` subprocess exits unexpectedly or I/O fails."""


class PanTimeoutError(PanEngineError):
    """Raised when a JSON-RPC call exceeds its timeout."""


class PanRPCError(PanEngineError):
    """Structured JSON-RPC 2.0 error returned by `linkget-pan`."""

    def __init__(self, code: int, message: str, data: Any = None) -> None:
        super().__init__(f"JSON-RPC error {code}: {message}")
        self.code = code
        self.rpc_message = message
        self.data = data


class PanTaskNotFoundError(PanRPCError):
    """Raised when a requested task ID does not exist in the queue."""


class PanUnsupportedLinkError(PanRPCError):
    """Raised when an input string cannot be recognized as a supported link."""


class PanAuthRequiredError(PanRPCError):
    """Raised when a provider requires authentication/API credentials."""


class PanPasscodeRequiredError(PanRPCError):
    """Raised when a share requires a valid extraction passcode."""


class PanPolicyRefusedError(PanRPCError):
    """Raised when a request is refused by safety/privacy policy (e.g., Telegram private DM)."""


@dataclass(frozen=True)
class ProviderCapability:
    """Offline capability and auth requirement summary for a pan-engine provider."""

    name: str
    display_name: str
    kind: str
    auth_mode: str
    auth_required: bool
    anonymous_supported: bool
    supports_passcode: bool
    supports_selective_files: bool
    supports_staging_proof: bool
    checksum_algorithms: tuple[str, ...] = ()
    notes: str = ""

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "ProviderCapability":
        return cls(
            name=str(payload.get("name", "")),
            display_name=str(payload.get("display_name", "")),
            kind=str(payload.get("kind", "")),
            auth_mode=str(payload.get("auth_mode", "")),
            auth_required=bool(payload.get("auth_required", False)),
            anonymous_supported=bool(payload.get("anonymous_supported", False)),
            supports_passcode=bool(payload.get("supports_passcode", False)),
            supports_selective_files=bool(payload.get("supports_selective_files", False)),
            supports_staging_proof=bool(payload.get("supports_staging_proof", False)),
            checksum_algorithms=tuple(payload.get("checksum_algorithms") or ()),
            notes=str(payload.get("notes", "")),
        )


@dataclass(frozen=True)
class DetectedLink:
    """Normalized representation of a detected cloud/torrent/telegram/HTTP link."""

    provider: str
    kind: str
    raw_input: str
    url: str
    original_url: str = ""
    decoded_from: str = ""
    share_id: str = ""
    passcode: str = ""
    infohash: str = ""
    infohash_v2: str = ""
    display_name: str = ""
    trackers: tuple[str, ...] = ()
    web_seeds: tuple[str, ...] = ()
    message_id: int = 0
    is_private_channel: bool = False
    extra: dict[str, str] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "DetectedLink":
        return cls(
            provider=str(payload.get("provider", "unknown")),
            kind=str(payload.get("kind", "unknown")),
            raw_input=str(payload.get("raw_input", "")),
            url=str(payload.get("url", "")),
            original_url=str(payload.get("original_url", "")),
            decoded_from=str(payload.get("decoded_from", "")),
            share_id=str(payload.get("share_id", "")),
            passcode=str(payload.get("passcode", "")),
            infohash=str(payload.get("infohash", "")),
            infohash_v2=str(payload.get("infohash_v2", "")),
            display_name=str(payload.get("display_name", "")),
            trackers=tuple(payload.get("trackers") or ()),
            web_seeds=tuple(payload.get("web_seeds") or ()),
            message_id=int(payload.get("message_id") or 0),
            is_private_channel=bool(payload.get("is_private_channel", False)),
            extra=dict(payload.get("extra") or {}),
        )


@dataclass(frozen=True)
class PanConfig:
    """Queue and transfer configuration for `linkget-pan`."""

    max_concurrent: int = 3
    global_speed_limit: int = 0
    default_connections: int = 8

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "PanConfig":
        return cls(
            max_concurrent=int(payload.get("max_concurrent", 3)),
            global_speed_limit=int(payload.get("global_speed_limit", 0)),
            default_connections=int(payload.get("default_connections", 8)),
        )


@dataclass(frozen=True)
class PanTask:
    """Snapshot of one persisted transfer task."""

    id: str
    url: str
    provider: str
    dest_path: str
    state: str
    filename: str = ""
    downloaded: int = 0
    total: int = 0
    speed: int = 0
    percent: float = 0.0
    error: str = ""
    selected_files: tuple[int, ...] = ()
    metadata: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "PanTask":
        return cls(
            id=str(payload.get("id", "")),
            url=str(payload.get("url", "")),
            provider=str(payload.get("provider", "")),
            dest_path=str(payload.get("dest_path", "")),
            state=str(payload.get("state", "")),
            filename=str(payload.get("filename", "")),
            downloaded=int(payload.get("downloaded") or 0),
            total=int(payload.get("total") or 0),
            speed=int(payload.get("speed") or 0),
            percent=float(payload.get("percent") or 0.0),
            error=str(payload.get("error", "")),
            selected_files=tuple(payload.get("selected_files") or ()),
            metadata=dict(payload.get("metadata") or {}),
        )


@dataclass(frozen=True)
class PanEvent:
    """Streaming progress/lifecycle notification emitted by `linkget-pan`."""

    event_type: str
    task_id: str
    state: str
    task: PanTask | None = None
    error: str = ""
    timestamp: str = ""

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "PanEvent":
        raw_task = payload.get("task")
        return cls(
            event_type=str(payload.get("type", "")),
            task_id=str(payload.get("task_id", "")),
            state=str(payload.get("state", "")),
            task=PanTask.from_dict(raw_task) if isinstance(raw_task, dict) else None,
            error=str(payload.get("error", "")),
            timestamp=str(payload.get("timestamp", "")),
        )


# ---------------------------------------------------------------------------
# Pure-Python fallback link detector (zero external dependencies, 100% offline)
# ---------------------------------------------------------------------------

_URL_TOKEN_RE = re.compile(r"(?i)(?:https?://|magnet:\?|thunder://|file://)[^\s\"'<>]+")
_PASSCODE_TEXT_RE = re.compile(
    r"(?i)(?:提取码|提取密码|访问码|密码|口令|passcode|pwd|code)\s*[:：=是为]?\s*([A-Za-z0-9]{4,8})\b"
)
_HEX40_RE = re.compile(r"(?i)^[0-9a-f]{40}$")
_HEX64_RE = re.compile(r"(?i)^[0-9a-f]{64}$")
_BASE32_32_RE = re.compile(r"(?i)^[A-Z2-7]{32}$")
_EMBEDDED_HEX40_RE = re.compile(r"(?i)(?:^|[^0-9a-f])([0-9a-f]{40})(?:$|[^0-9a-f])")
_LOCAL_TORRENT_RE = re.compile(r"(?i)^(?:/|\.{1,2}/|[A-Za-z]:\\).+\.torrent$")
_123PAN_HOSTS = frozenset({
    "123pan.com", "www.123pan.com",
    "123pan.cn", "www.123pan.cn",
    "123684.com", "www.123684.com",
    "123865.com", "www.123865.com",
    "123912.com", "www.123912.com",
    "123pan.net", "www.123pan.net",
})


def decode_thunder_uri(uri: str) -> str:
    """Decode a thunder://<base64> URI by stripping the AA...ZZ wrapper."""
    trimmed = uri.strip()
    if not trimmed.lower().startswith("thunder://"):
        raise PanUnsupportedLinkError(-32002, "missing thunder:// scheme")
    payload = trimmed[len("thunder://"):].strip().rstrip("/")
    payload = re.sub(r"\s+", "", payload)
    if not payload:
        raise PanUnsupportedLinkError(-32002, "empty thunder payload")
    padded = payload + "=" * (-len(payload) % 4)
    raw: bytes | None = None
    for decoder in (base64.b64decode, base64.urlsafe_b64decode):
        try:
            raw = decoder(padded.encode("ascii"))
            break
        except Exception:
            continue
    if raw is None:
        raise PanUnsupportedLinkError(-32002, "invalid base64 in thunder URI")
    try:
        decoded = raw.decode("utf-8")
    except UnicodeDecodeError:
        decoded = raw.decode("latin-1")
    if len(decoded) < 5 or not decoded.startswith("AA") or not decoded.endswith("ZZ"):
        raise PanUnsupportedLinkError(-32002, "thunder payload missing AA...ZZ envelope")
    inner = decoded[2:-2].strip()
    if not inner:
        raise PanUnsupportedLinkError(-32002, "empty decoded thunder URL")
    return inner


def extract_passcode(text: str, raw_url: str = "") -> str:
    """Extract a cloud share passcode from URL query parameters or surrounding text."""
    if raw_url:
        parsed = urlsplit(raw_url)
        qs = parse_qs(parsed.query, keep_blank_values=False)
        for key in ("pwd", "passcode", "code", "password", "extraction_code"):
            vals = qs.get(key)
            if vals and vals[0].strip():
                return vals[0].strip()
    if text:
        match = _PASSCODE_TEXT_RE.search(text)
        if match:
            return match.group(1).strip()
    return ""


def _strip_query_key(raw_url: str, key: str) -> str:
    parsed = urlsplit(raw_url)
    qs = parse_qs(parsed.query, keep_blank_values=True)
    qs.pop(key, None)
    new_query = urlencode(qs, doseq=True)
    return urlunsplit((parsed.scheme, parsed.netloc, parsed.path, new_query, parsed.fragment))


def _base32_infohash_to_hex(b32: str) -> str:
    raw = base64.b32decode(b32.strip().upper(), casefold=True)
    if len(raw) != 20:
        raise ValueError(f"expected 20 bytes from base32 infohash, got {len(raw)}")
    return raw.hex()


def _detect_token_fallback(token: str, full_context: str) -> DetectedLink:
    lower = token.lower()

    if lower.startswith("thunder://"):
        inner = decode_thunder_uri(token)
        try:
            det = _detect_token_fallback(inner, full_context)
            return DetectedLink(
                provider=det.provider,
                kind=det.kind,
                raw_input=full_context,
                url=det.url,
                original_url=token,
                decoded_from="thunder",
                share_id=det.share_id,
                passcode=det.passcode,
                infohash=det.infohash,
                infohash_v2=det.infohash_v2,
                display_name=det.display_name,
                trackers=det.trackers,
                web_seeds=det.web_seeds,
                message_id=det.message_id,
                is_private_channel=det.is_private_channel,
                extra=det.extra,
            )
        except PanUnsupportedLinkError:
            return DetectedLink(
                provider="thunder",
                kind="thunder",
                raw_input=full_context,
                url=inner,
                original_url=token,
                decoded_from="thunder",
            )

    if lower.startswith("magnet:?"):
        parsed = urlsplit(token)
        qs = parse_qs(parsed.query, keep_blank_values=False)
        v1 = ""
        v2 = ""
        for xt in qs.get("xt", []):
            low_xt = xt.strip().lower()
            if low_xt.startswith("urn:btih:"):
                h = xt.strip()[len("urn:btih:"):]
                if _HEX40_RE.fullmatch(h):
                    v1 = h.lower()
                elif _BASE32_32_RE.fullmatch(h):
                    v1 = _base32_infohash_to_hex(h)
            elif low_xt.startswith("urn:btmh:"):
                mh = xt.strip()[len("urn:btmh:"):].lower()
                if mh.startswith("1220") and _HEX64_RE.fullmatch(mh[4:]):
                    v2 = mh[4:]
                elif _HEX64_RE.fullmatch(mh):
                    v2 = mh
        if not v1 and not v2:
            raise PanUnsupportedLinkError(-32002, "magnet URI missing valid btih/btmh infohash")
        trackers = tuple(dict.fromkeys(t.strip() for t in qs.get("tr", []) if t.strip()))
        web_seeds = tuple(dict.fromkeys(w.strip() for w in qs.get("ws", []) if w.strip()))
        dn = (qs.get("dn") or [""])[0].strip()
        return DetectedLink(
            provider="magnet",
            kind="magnet",
            raw_input=full_context,
            url=token,
            infohash=v1,
            infohash_v2=v2,
            display_name=dn,
            trackers=trackers,
            web_seeds=web_seeds,
        )

    if lower.startswith("file://"):
        parsed = urlsplit(token)
        if parsed.path.lower().endswith(".torrent"):
            return DetectedLink(
                provider="torrent",
                kind="torrent",
                raw_input=full_context,
                url=parsed.path,
                original_url=token,
                display_name=Path(parsed.path).name,
                extra={"local_file": "true"},
            )

    parsed = urlsplit(token)
    host = (parsed.hostname or "").lower()
    path = parsed.path or ""
    if not host:
        raise PanUnsupportedLinkError(-32002, f"unsupported link: {token}")
    passcode = extract_passcode(full_context, token)

    if host in {"pan.baidu.com", "yun.baidu.com"}:
        share_id = ""
        if path.startswith("/s/"):
            share_id = path[len("/s/"):].strip("/")
        elif path.startswith("/share/init"):
            share_id = (parse_qs(parsed.query).get("surl") or [""])[0].strip()
        if share_id:
            return DetectedLink(
                provider="baidu",
                kind="cloud_share",
                raw_input=full_context,
                url=_strip_query_key(token, "pwd"),
                share_id=share_id,
                passcode=passcode,
            )

    if host in {"pan.quark.cn", "drive.quark.cn"} and path.startswith("/s/"):
        share_id = path[len("/s/"):].strip("/").split("/", 1)[0]
        if share_id:
            return DetectedLink(
                provider="quark",
                kind="cloud_share",
                raw_input=full_context,
                url=_strip_query_key(token, "pwd"),
                share_id=share_id,
                passcode=passcode,
            )

    if host in _123PAN_HOSTS and path.startswith("/s/"):
        share_id = path[len("/s/"):].strip("/").removesuffix(".html")
        if share_id:
            return DetectedLink(
                provider="123pan",
                kind="cloud_share",
                raw_input=full_context,
                url=_strip_query_key(token, "pwd"),
                share_id=share_id,
                passcode=passcode,
            )

    if host in {"mega.nz", "www.mega.nz", "mega.co.nz", "www.mega.co.nz"}:
        clean_path = path.strip("/")
        frag = parsed.fragment or ""
        if clean_path.startswith(("file/", "folder/")):
            parts = clean_path.split("/")
            if len(parts) >= 2 and parts[1]:
                key = frag.split("/", 1)[0]
                return DetectedLink(
                    provider="mega",
                    kind="cloud_share",
                    raw_input=full_context,
                    url=token,
                    share_id=parts[1],
                    passcode=key,
                    extra={"mega_type": parts[0]},
                )
        if frag.startswith(("!", "F!")):
            kind = "folder" if frag.startswith("F!") else "file"
            rest = frag[2:] if kind == "folder" else frag[1:]
            parts = rest.split("!", 1)
            if parts[0]:
                return DetectedLink(
                    provider="mega",
                    kind="cloud_share",
                    raw_input=full_context,
                    url=token,
                    share_id=parts[0],
                    passcode=parts[1] if len(parts) == 2 else "",
                    extra={"mega_type": kind},
                )

    if host in {"mypikpak.com", "www.mypikpak.com", "pikpak.me", "www.pikpak.me"} and path.startswith("/s/"):
        share_id = path[len("/s/"):].strip("/").split("/", 1)[0]
        if share_id:
            return DetectedLink(
                provider="pikpak",
                kind="cloud_share",
                raw_input=full_context,
                url=_strip_query_key(token, "pwd"),
                share_id=share_id,
                passcode=passcode,
            )

    if host in {"t.me", "www.t.me", "telegram.me", "telegram.dog"}:
        parts = [p for p in path.split("/") if p]
        if parts:
            is_priv = False
            msg_id = 0
            share_id = ""
            if parts[0] == "c" and len(parts) >= 3:
                is_priv = True
                share_id = parts[1]
                if parts[-1].isdigit():
                    msg_id = int(parts[-1])
            elif parts[0] == "s" and len(parts) >= 2:
                share_id = parts[1]
                if len(parts) >= 3 and parts[2].isdigit():
                    msg_id = int(parts[2])
            else:
                share_id = parts[0]
                if len(parts) >= 2 and parts[-1].isdigit():
                    msg_id = int(parts[-1])
            return DetectedLink(
                provider="telegram",
                kind="telegram",
                raw_input=full_context,
                url=token,
                share_id=share_id,
                message_id=msg_id,
                is_private_channel=is_priv,
            )

    if path.lower().endswith(".torrent"):
        return DetectedLink(
            provider="torrent",
            kind="torrent",
            raw_input=full_context,
            url=token,
            display_name=Path(path).name,
            extra={"local_file": "false"},
        )

    if parsed.scheme in {"http", "https"}:
        return DetectedLink(
            provider="http",
            kind="http",
            raw_input=full_context,
            url=token,
        )

    raise PanUnsupportedLinkError(-32002, f"unsupported link: {token}")


def detect_link_fallback(text: str) -> DetectedLink:
    """Pure-Python offline link detector mirroring Go `internal/share.Detect`."""
    trimmed = text.strip()
    if not trimmed:
        raise PanUnsupportedLinkError(-32002, "empty input")

    match = _URL_TOKEN_RE.search(trimmed)
    if match:
        tok = match.group(0).rstrip(".,;!?)]}。，；！？】）》\"'")
        if tok:
            return _detect_token_fallback(tok, trimmed)

    if _LOCAL_TORRENT_RE.match(trimmed) or trimmed.lower().endswith(".torrent"):
        clean = os.path.normpath(trimmed)
        return DetectedLink(
            provider="torrent",
            kind="torrent",
            raw_input=text,
            url=clean,
            display_name=Path(clean).name,
            extra={"local_file": "true"},
        )

    if _HEX40_RE.fullmatch(trimmed):
        h = trimmed.lower()
        return DetectedLink(
            provider="magnet",
            kind="magnet",
            raw_input=text,
            url=f"magnet:?xt=urn:btih:{h}",
            original_url=trimmed,
            decoded_from="bare_infohash",
            infohash=h,
        )

    if _BASE32_32_RE.fullmatch(trimmed):
        h = _base32_infohash_to_hex(trimmed)
        return DetectedLink(
            provider="magnet",
            kind="magnet",
            raw_input=text,
            url=f"magnet:?xt=urn:btih:{h}",
            original_url=trimmed,
            decoded_from="bare_infohash_base32",
            infohash=h,
        )

    emb = _EMBEDDED_HEX40_RE.search(trimmed)
    if emb:
        h = emb.group(1).lower()
        return DetectedLink(
            provider="magnet",
            kind="magnet",
            raw_input=text,
            url=f"magnet:?xt=urn:btih:{h}",
            original_url=emb.group(1),
            decoded_from="bare_infohash",
            infohash=h,
        )

    raise PanUnsupportedLinkError(-32002, f"unsupported input: {trimmed}")


def detect_all_links_fallback(text: str) -> list[DetectedLink]:
    """Extract and deduplicate all recognized links from multi-line text."""
    trimmed = text.strip()
    if not trimmed:
        return []
    seen: set[str] = set()
    results: list[DetectedLink] = []
    for m in _URL_TOKEN_RE.finditer(trimmed):
        tok = m.group(0).rstrip(".,;!?)]}。，；！？】）》\"'")
        if not tok:
            continue
        try:
            det = _detect_token_fallback(tok, trimmed)
        except PanUnsupportedLinkError:
            continue
        if det.url in seen:
            continue
        seen.add(det.url)
        results.append(det)
    if not results:
        try:
            results.append(detect_link_fallback(trimmed))
        except PanUnsupportedLinkError:
            pass
    return results


# ---------------------------------------------------------------------------
# Binary discovery & on-demand build helpers
# ---------------------------------------------------------------------------

def default_pan_engine_source_dir() -> Path:
    """Return the expected `pan-engine/` Go module directory in this repository."""
    return Path(__file__).resolve().parents[2] / "pan-engine"


def default_pan_binary_cache_path() -> Path:
    """Return the user-local cached binary path for `linkget-pan`."""
    base = Path.home() / ".local" / "share" / "linkget" / "bin"
    return base / "linkget-pan"


def helper_setup_command() -> str:
    """The command that adds linkget-pan to this install. The release app includes it but needs Apple Silicon."""
    if (default_pan_engine_source_dir() / "go.mod").is_file():
        return "linkget pan build"
    return "linkget install-menubar" if platform.machine() == "arm64" else "brew install Popcornnnnnnnn/tap/linkget"


PAN_ENGINE_BUILD_TAGS = "nowebtorrent,purego_utp,nosqlite"


def build_pan_engine(
    output_path: str | Path | None = None,
    source_dir: str | Path | None = None,
    timeout: float = 180.0,
) -> Path:
    """Compile the `linkget-pan` Go binary into output_path atomically (zero CGO)."""
    src = Path(source_dir) if source_dir is not None else default_pan_engine_source_dir()
    if not (src / "go.mod").is_file():
        raise PanBinaryNotFoundError(
            f"No pan-engine source to build in {src}. Run `{helper_setup_command()}` instead.")
    go_bin = shutil.which("go")
    if not go_bin:
        raise PanBinaryNotFoundError("go toolchain not found in PATH")

    target = Path(output_path) if output_path is not None else default_pan_binary_cache_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp_out = target.parent / f".{target.name}.tmp.{os.getpid()}"
    try:
        proc = subprocess.run(
            [go_bin, "build", "-tags", PAN_ENGINE_BUILD_TAGS, "-o", str(tmp_out), "./cmd/linkget-pan"],
            cwd=str(src),
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
        if proc.returncode != 0:
            raise PanBinaryNotFoundError(
                f"go build linkget-pan failed (rc={proc.returncode}): {proc.stderr.strip()}"
            )
        os.chmod(tmp_out, 0o755)
        os.replace(tmp_out, target)
        return target
    finally:
        if tmp_out.exists():
            try:
                tmp_out.unlink()
            except OSError:
                pass


def locate_pan_binary(
    binary_path: str | Path | None = None,
    *,
    auto_build: bool = False,
    source_dir: str | Path | None = None,
) -> Path:
    """Locate an existing `linkget-pan` binary or optionally build it from source."""
    candidates: list[Path] = []
    if binary_path is not None:
        p = Path(binary_path)
        if p.is_file() and os.access(p, os.X_OK):
            return p
        raise PanBinaryNotFoundError(f"configured linkget-pan binary not executable: {p}")

    env_bin = os.environ.get("LINKGET_PAN_BIN")
    if env_bin:
        candidates.append(Path(env_bin))
    which_bin = shutil.which("linkget-pan")
    if which_bin:
        candidates.append(Path(which_bin))
    candidates.append(default_pan_binary_cache_path())
    if sys.platform == "darwin":
        candidates.extend([
            Path.home() / "Library" / "Application Support" / "linkget" / "bin" / "linkget-pan",
            Path("/Applications/LinkGet.app/Contents/Resources/bin/linkget-pan"),
            Path.home() / "Applications" / "LinkGet.app" / "Contents" / "Resources" / "bin" / "linkget-pan",
        ])

    for cand in candidates:
        if cand.is_file() and os.access(cand, os.X_OK):
            return cand

    if auto_build:
        return build_pan_engine(source_dir=source_dir)

    raise PanBinaryNotFoundError(
        f"linkget-pan binary not found; run `{helper_setup_command()}` or set LINKGET_PAN_BIN"
    )


# ---------------------------------------------------------------------------
# JSON-RPC 2.0 Stdio Client
# ---------------------------------------------------------------------------

class PanClient:
    """Managed JSON-RPC 2.0 stdio client for the `linkget-pan` Go daemon."""

    def __init__(
        self,
        *,
        binary_path: str | Path | None = None,
        state_dir: str | Path | None = None,
        auto_build: bool = False,
        source_dir: str | Path | None = None,
        max_concurrent: int | None = None,
        global_speed_limit: int | None = None,
        default_timeout: float = 30.0,
        on_event: Callable[[PanEvent], None] | None = None,
        command: list[str] | None = None,
    ) -> None:
        self._binary_path = binary_path
        self._state_dir = Path(state_dir) if state_dir is not None else None
        self._auto_build = auto_build
        self._source_dir = source_dir
        self._max_concurrent = max_concurrent
        self._global_speed_limit = global_speed_limit
        self._default_timeout = default_timeout
        self._command_override = list(command) if command is not None else None

        self._proc: subprocess.Popen[str] | None = None
        self._lock = threading.Lock()
        self._write_lock = threading.Lock()
        self._next_id = 1
        self._pending: dict[int, tuple[threading.Event, dict[str, Any]]] = {}
        self._event_callbacks: list[Callable[[PanEvent], None]] = []
        if on_event is not None:
            self._event_callbacks.append(on_event)
        self._events: queue.Queue[PanEvent] = queue.Queue()
        self._reader_thread: threading.Thread | None = None
        self._closed = False
        self._stderr_tail: list[str] = []
        self._stderr_thread: threading.Thread | None = None

    @property
    def is_running(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def add_event_listener(self, callback: Callable[[PanEvent], None]) -> None:
        with self._lock:
            self._event_callbacks.append(callback)

    def poll_events(self) -> list[PanEvent]:
        """Drain all queued streaming events without blocking."""
        out: list[PanEvent] = []
        while True:
            try:
                out.append(self._events.get_nowait())
            except queue.Empty:
                return out

    def start(self) -> "PanClient":
        """Spawn the `linkget-pan` subprocess in its own POSIX process group."""
        with self._lock:
            if self.is_running:
                return self
            self._closed = False

            if self._command_override is not None:
                cmd = list(self._command_override)
            else:
                bin_path = locate_pan_binary(
                    self._binary_path,
                    auto_build=self._auto_build,
                    source_dir=self._source_dir,
                )
                cmd = [str(bin_path)]
                if self._state_dir is not None:
                    cmd.extend(["--state-dir", str(self._state_dir)])
                if self._max_concurrent is not None:
                    cmd.extend(["--max-concurrent", str(self._max_concurrent)])
                if self._global_speed_limit is not None:
                    cmd.extend(["--global-speed-limit", str(self._global_speed_limit)])

            self._proc = subprocess.Popen(
                cmd,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                bufsize=1,
                start_new_session=True,
            )
            self._reader_thread = threading.Thread(
                target=self._stdout_loop,
                name="linkget-pan-stdout",
                daemon=True,
            )
            self._reader_thread.start()
            self._stderr_thread = threading.Thread(
                target=self._stderr_loop,
                name="linkget-pan-stderr",
                daemon=True,
            )
            self._stderr_thread.start()
            return self

    def __enter__(self) -> "PanClient":
        return self.start()

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()

    def _stderr_loop(self) -> None:
        proc = self._proc
        if proc is None or proc.stderr is None:
            return
        try:
            for line in proc.stderr:
                line = line.rstrip()
                if line:
                    with self._lock:
                        self._stderr_tail.append(line)
                        if len(self._stderr_tail) > 50:
                            self._stderr_tail = self._stderr_tail[-50:]
        except OSError:
            pass

    def _stdout_loop(self) -> None:
        proc = self._proc
        if proc is None or proc.stdout is None:
            return
        try:
            for raw_line in proc.stdout:
                line = raw_line.strip()
                if not line:
                    continue
                try:
                    msg = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if not isinstance(msg, dict):
                    continue

                if "id" in msg and msg["id"] is not None:
                    req_id = msg["id"]
                    with self._lock:
                        entry = self._pending.pop(req_id, None)
                    if entry is not None:
                        ev, box = entry
                        box["response"] = msg
                        ev.set()
                elif msg.get("method") == "event" and isinstance(msg.get("params"), dict):
                    event = PanEvent.from_dict(msg["params"])
                    self._events.put(event)
                    with self._lock:
                        callbacks = list(self._event_callbacks)
                    for cb in callbacks:
                        try:
                            cb(event)
                        except Exception:
                            pass
        finally:
            # Wake any pending requests if stdout closes unexpectedly.
            with self._lock:
                pending_items = list(self._pending.values())
                self._pending.clear()
                tail = "\n".join(self._stderr_tail[-5:])
            for ev, box in pending_items:
                box["closed"] = tail or "pan-engine stdout closed"
                ev.set()

    def call(self, method: str, params: dict[str, Any] | None = None, *, timeout: float | None = None) -> Any:
        """Invoke a JSON-RPC 2.0 method and return the decoded `result` payload."""
        if not self.is_running:
            self.start()
        proc = self._proc
        if proc is None or proc.stdin is None:
            raise PanProcessError("linkget-pan process is not running")

        wait_timeout = self._default_timeout if timeout is None else timeout
        ev = threading.Event()
        box: dict[str, Any] = {}
        with self._lock:
            req_id = self._next_id
            self._next_id += 1
            self._pending[req_id] = (ev, box)

        payload: dict[str, Any] = {
            "jsonrpc": "2.0",
            "id": req_id,
            "method": method,
        }
        if params is not None:
            payload["params"] = params

        try:
            encoded = json.dumps(payload, separators=(",", ":")) + "\n"
            with self._write_lock:
                proc.stdin.write(encoded)
                proc.stdin.flush()
        except OSError as exc:
            with self._lock:
                self._pending.pop(req_id, None)
            raise PanProcessError(f"failed writing JSON-RPC request {method}: {exc}") from exc

        if not ev.wait(wait_timeout):
            with self._lock:
                self._pending.pop(req_id, None)
            raise PanTimeoutError(f"JSON-RPC call {method!r} timed out after {wait_timeout:.1f}s")

        if "closed" in box:
            raise PanProcessError(f"linkget-pan exited during {method!r}: {box['closed']}")

        resp = box.get("response", {})
        if "error" in resp and resp["error"] is not None:
            err = resp["error"]
            code = int(err.get("code", -32603))
            message = str(err.get("message", "unknown RPC error"))
            data = err.get("data")
            if code == -32001:
                raise PanTaskNotFoundError(code, message, data)
            if code == -32002:
                raise PanUnsupportedLinkError(code, message, data)
            if code == -32003:
                raise PanAuthRequiredError(code, message, data)
            if code == -32004:
                raise PanPasscodeRequiredError(code, message, data)
            if code == -32005:
                raise PanPolicyRefusedError(code, message, data)
            raise PanRPCError(code, message, data)

        return resp.get("result")

    # -- High-level typed RPC methods ---------------------------------------

    def health(self, *, timeout: float | None = None) -> dict[str, Any]:
        return dict(self.call("health", timeout=timeout) or {})

    def list_providers(self, *, timeout: float | None = None) -> list[ProviderCapability]:
        res = self.call("list_providers", timeout=timeout) or {}
        return [ProviderCapability.from_dict(item) for item in res.get("providers") or []]

    def detect_link(self, input_text: str, *, all_links: bool = False) -> DetectedLink | list[DetectedLink]:
        res = self.call("detect_link", {"input": input_text, "all": all_links})
        if all_links:
            return [DetectedLink.from_dict(item) for item in (res or {}).get("links") or []]
        return DetectedLink.from_dict(res or {})

    def parse_share(
        self,
        input_text: str,
        *,
        passcode: str = "",
        fetch_remote: bool = False,
        require_passcode: bool = False,
        enable_http_tracker_supplement: bool = False,
        udp_blocked: bool = False,
        supplement_trackers: list[str] | None = None,
        dialog_kind: str = "",
        sample_item: dict[str, Any] | None = None,
        extra_params: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {
            "input": input_text,
            "fetch_remote": fetch_remote,
            "require_passcode": require_passcode,
            "enable_http_tracker_supplement": enable_http_tracker_supplement,
            "udp_blocked": udp_blocked,
        }
        if passcode:
            params["passcode"] = passcode
        if supplement_trackers:
            params["supplement_trackers"] = list(supplement_trackers)
        if dialog_kind:
            params["dialog_kind"] = dialog_kind
        if sample_item:
            params["sample_item"] = dict(sample_item)
        if extra_params:
            params.update(extra_params)
        return dict(self.call("parse_share", params) or {})

    def start_download(
        self,
        url: str,
        dest_path: str | Path,
        *,
        task_id: str | None = None,
        filename: str | None = None,
        passcode: str | None = None,
        headers: dict[str, str] | None = None,
        checksum: dict[str, Any] | None = None,
        connections: int | None = None,
        speed_limit: int | None = None,
        selected_files: list[int] | None = None,
        start_paused: bool = False,
        enable_http_tracker_supplement: bool = False,
        udp_blocked: bool = False,
        peers: list[dict[str, Any]] | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> PanTask:
        params: dict[str, Any] = {
            "url": url,
            "dest_path": str(dest_path),
            "start_paused": start_paused,
            "enable_http_tracker_supplement": enable_http_tracker_supplement,
            "udp_blocked": udp_blocked,
        }
        if task_id:
            params["id"] = task_id
        if filename:
            params["filename"] = filename
        if passcode:
            params["passcode"] = passcode
        if headers:
            params["headers"] = dict(headers)
        if checksum:
            params["checksum"] = dict(checksum)
        if connections is not None:
            params["connections"] = int(connections)
        if speed_limit is not None:
            params["speed_limit"] = int(speed_limit)
        if selected_files is not None:
            params["selected_files"] = [int(i) for i in selected_files]
        if peers:
            params["peers"] = list(peers)
        if metadata:
            params["metadata"] = dict(metadata)
        return PanTask.from_dict(self.call("start_download", params) or {})

    def pause_task(self, task_id: str) -> PanTask:
        return PanTask.from_dict(self.call("pause_task", {"task_id": task_id}) or {})

    def resume_task(self, task_id: str) -> PanTask:
        return PanTask.from_dict(self.call("resume_task", {"task_id": task_id}) or {})

    def cancel_task(self, task_id: str) -> PanTask:
        return PanTask.from_dict(self.call("cancel_task", {"task_id": task_id}) or {})

    def remove_task(self, task_id: str, *, delete_files: bool = False) -> bool:
        res = self.call("remove_task", {"task_id": task_id, "delete_files": delete_files}) or {}
        return bool(res.get("removed", False))

    def list_tasks(self) -> list[PanTask]:
        res = self.call("list_tasks") or {}
        return [PanTask.from_dict(item) for item in res.get("tasks") or []]

    def set_config(
        self,
        *,
        max_concurrent: int | None = None,
        global_speed_limit: int | None = None,
        default_connections: int | None = None,
    ) -> PanConfig:
        params: dict[str, Any] = {}
        if max_concurrent is not None:
            params["max_concurrent"] = int(max_concurrent)
        if global_speed_limit is not None:
            params["global_speed_limit"] = int(global_speed_limit)
        if default_connections is not None:
            params["default_connections"] = int(default_connections)
        return PanConfig.from_dict(self.call("set_config", params) or {})

    # -- Cloud Drive Auth, Browse & Download RPCs ---------------------------

    def pan_login_qr(
        self,
        provider: str,
        *,
        base_url: str = "",
        passport_url: str = "",
        auth_base_url: str = "",
        client_id: str = "",
        timeout: float | None = 70.0,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {"provider": provider}
        if base_url:
            params["base_url"] = base_url
        if passport_url:
            params["passport_url"] = passport_url
        if auth_base_url:
            params["auth_base_url"] = auth_base_url
        if client_id:
            params["client_id"] = client_id
        return dict(self.call("pan_login_qr", params, timeout=timeout) or {})

    def pan_login_poll(
        self,
        provider: str,
        session_id: str,
        *,
        base_url: str = "",
        passport_url: str = "",
        auth_base_url: str = "",
        client_id: str = "",
        timeout: float | None = 70.0,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {"provider": provider, "session_id": session_id}
        if base_url:
            params["base_url"] = base_url
        if passport_url:
            params["passport_url"] = passport_url
        if auth_base_url:
            params["auth_base_url"] = auth_base_url
        if client_id:
            params["client_id"] = client_id
        return dict(self.call("pan_login_poll", params, timeout=timeout) or {})

    def pan_account_check(
        self,
        provider: str,
        *,
        cookie: str = "",
        bduss: str = "",
        stoken: str = "",
        access_token: str = "",
        account_id: str = "",
        base_url: str = "",
        timeout: float | None = None,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {"provider": provider}
        for k, v in (
            ("cookie", cookie),
            ("bduss", bduss),
            ("stoken", stoken),
            ("access_token", access_token),
            ("account_id", account_id),
            ("base_url", base_url),
        ):
            if v:
                params[k] = v
        return dict(self.call("pan_account_check", params, timeout=timeout) or {})

    def pan_list_files(
        self,
        url: str,
        *,
        passcode: str = "",
        dir_path: str = "",
        parent_id: str = "",
        cookie: str = "",
        bduss: str = "",
        stoken: str = "",
        access_token: str = "",
        account_id: str = "",
        base_url: str = "",
        timeout: float | None = None,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {"url": url}
        for k, v in (
            ("passcode", passcode),
            ("dir_path", dir_path),
            ("parent_id", parent_id),
            ("cookie", cookie),
            ("bduss", bduss),
            ("stoken", stoken),
            ("access_token", access_token),
            ("account_id", account_id),
            ("base_url", base_url),
        ):
            if v:
                params[k] = v
        return dict(self.call("pan_list_files", params, timeout=timeout) or {})

    def pan_search_files(
        self,
        url: str,
        keyword: str,
        *,
        passcode: str = "",
        dir_path: str = "",
        parent_id: str = "",
        cookie: str = "",
        bduss: str = "",
        stoken: str = "",
        access_token: str = "",
        account_id: str = "",
        base_url: str = "",
        timeout: float | None = None,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {"url": url, "keyword": keyword}
        for k, v in (
            ("passcode", passcode),
            ("dir_path", dir_path),
            ("parent_id", parent_id),
            ("cookie", cookie),
            ("bduss", bduss),
            ("stoken", stoken),
            ("access_token", access_token),
            ("account_id", account_id),
            ("base_url", base_url),
        ):
            if v:
                params[k] = v
        return dict(self.call("pan_search_files", params, timeout=timeout) or {})

    def pan_download(
        self,
        url: str,
        dest_dir: str | Path,
        *,
        passcode: str = "",
        selected_files: list[int] | None = None,
        connections: int | None = None,
        speed_limit: int | None = None,
        cookie: str = "",
        bduss: str = "",
        stoken: str = "",
        access_token: str = "",
        account_id: str = "",
        is_svip: bool = False,
        base_url: str = "",
        dir_path: str = "",
        parent_id: str = "",
        timeout: float | None = TRANSFER_TIMEOUT,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {
            "url": url,
            "dest_dir": str(dest_dir),
            "is_svip": bool(is_svip),
        }
        if selected_files is not None:
            params["selected_files"] = [int(i) for i in selected_files]
        if connections is not None:
            params["connections"] = int(connections)
        if speed_limit is not None:
            params["speed_limit"] = int(speed_limit)
        for k, v in (
            ("passcode", passcode),
            ("cookie", cookie),
            ("bduss", bduss),
            ("stoken", stoken),
            ("access_token", access_token),
            ("account_id", account_id),
            ("base_url", base_url),
            ("dir_path", dir_path),
            ("parent_id", parent_id),
        ):
            if v:
                params[k] = v
        return dict(self.call("pan_download", params, timeout=timeout) or {})

    # -- Real BitTorrent / Magnet RPC ---------------------------------------

    def bt_download(
        self,
        target: str,
        dest_dir: str | Path = "",
        *,
        selected_files: list[int] | None = None,
        enable_http_tracker_supplement: bool = False,
        udp_blocked: bool = False,
        supplement_trackers: list[str] | None = None,
        peers: list[dict[str, Any]] | None = None,
        speed_limit: int | None = None,
        disable_trackers: bool = False,
        disable_dht: bool = False,
        metadata_timeout_seconds: int | None = None,
        fetch_metadata_only: bool = False,
        timeout: float | None = TRANSFER_TIMEOUT,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {
            "target": target,
            "enable_http_tracker_supplement": bool(enable_http_tracker_supplement),
            "udp_blocked": bool(udp_blocked),
            "disable_trackers": bool(disable_trackers),
            "disable_dht": bool(disable_dht),
            "fetch_metadata_only": bool(fetch_metadata_only),
        }
        if dest_dir:
            params["dest_dir"] = str(dest_dir)
        if selected_files is not None:
            params["selected_files"] = [int(i) for i in selected_files]
        if supplement_trackers:
            params["supplement_trackers"] = list(supplement_trackers)
        if peers:
            params["peers"] = list(peers)
        if speed_limit is not None:
            params["speed_limit"] = int(speed_limit)
        if metadata_timeout_seconds is not None:
            params["metadata_timeout_seconds"] = int(metadata_timeout_seconds)
        return dict(self.call("bt_download", params, timeout=timeout) or {})

    # -- Real Telegram MTProto RPCs -----------------------------------------

    def tg_login_qr(
        self,
        action: str = "start",
        *,
        session_id: str = "",
        api_id: int = 0,
        api_hash: str = "",
        proxy_url: str = "",
        session_b64: str = "",
        timeout: float | None = None,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {"action": action}
        if session_id:
            params["session_id"] = session_id
        if api_id:
            params["api_id"] = int(api_id)
        if api_hash:
            params["api_hash"] = api_hash
        if proxy_url:
            params["proxy_url"] = proxy_url
        if session_b64:
            params["session_b64"] = session_b64
        return dict(self.call("tg_login_qr", params, timeout=timeout) or {})

    def tg_login_phone(
        self,
        step: str = "send_code",
        *,
        session_id: str = "",
        phone: str = "",
        code: str = "",
        password: str = "",
        phone_code_hash: str = "",
        api_id: int = 0,
        api_hash: str = "",
        proxy_url: str = "",
        timeout: float | None = None,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {"step": step}
        if api_id:
            params["api_id"] = int(api_id)
        for k, v in (
            ("session_id", session_id),
            ("phone", phone),
            ("code", code),
            ("password", password),
            ("phone_code_hash", phone_code_hash),
            ("api_hash", api_hash),
            ("proxy_url", proxy_url),
        ):
            if v:
                params[k] = v
        return dict(self.call("tg_login_phone", params, timeout=timeout) or {})

    def tg_dialogs(
        self,
        *,
        limit: int = 100,
        api_id: int = 0,
        api_hash: str = "",
        proxy_url: str = "",
        session_b64: str = "",
        timeout: float | None = None,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {"limit": int(limit)}
        if api_id:
            params["api_id"] = int(api_id)
        for k, v in (
            ("api_hash", api_hash),
            ("proxy_url", proxy_url),
            ("session_b64", session_b64),
        ):
            if v:
                params[k] = v
        return dict(self.call("tg_dialogs", params, timeout=timeout) or {})

    def tg_scan(
        self,
        target: str,
        *,
        media_type: str = "all",
        keyword: str = "",
        limit: int = 0,
        max_pages: int = 0,
        dialog_kind: str = "",
        api_id: int = 0,
        api_hash: str = "",
        proxy_url: str = "",
        session_b64: str = "",
        timeout: float | None = 120.0,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {
            "target": target,
            "media_type": media_type,
        }
        if limit > 0:
            params["limit"] = int(limit)
        if max_pages > 0:
            params["max_pages"] = int(max_pages)
        if api_id:
            params["api_id"] = int(api_id)
        for k, v in (
            ("keyword", keyword),
            ("dialog_kind", dialog_kind),
            ("api_hash", api_hash),
            ("proxy_url", proxy_url),
            ("session_b64", session_b64),
        ):
            if v:
                params[k] = v
        return dict(self.call("tg_scan", params, timeout=timeout) or {})

    def tg_download(
        self,
        target: str,
        dest_dir: str | Path,
        *,
        selected_files: list[int] | None = None,
        message_ids: list[int] | None = None,
        media_type: str = "all",
        keyword: str = "",
        limit: int = 0,
        lanes: int = 4,
        dialog_kind: str = "",
        api_id: int = 0,
        api_hash: str = "",
        proxy_url: str = "",
        session_b64: str = "",
        timeout: float | None = TRANSFER_TIMEOUT,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {
            "target": target,
            "dest_dir": str(dest_dir),
            "media_type": media_type,
            "lanes": int(lanes),
        }
        if selected_files is not None:
            params["selected_files"] = [int(i) for i in selected_files]
        if message_ids is not None:
            params["message_ids"] = [int(i) for i in message_ids]
        if limit > 0:
            params["limit"] = int(limit)
        if api_id:
            params["api_id"] = int(api_id)
        for k, v in (
            ("keyword", keyword),
            ("dialog_kind", dialog_kind),
            ("api_hash", api_hash),
            ("proxy_url", proxy_url),
            ("session_b64", session_b64),
        ):
            if v:
                params[k] = v
        return dict(self.call("tg_download", params, timeout=timeout) or {})

    def shutdown(self, *, timeout: float = 5.0) -> dict[str, Any]:
        if not self.is_running:
            return {"status": "already_stopped"}
        return dict(self.call("shutdown", timeout=timeout) or {})

    def close(self, *, grace_seconds: float = 3.0) -> None:
        """Gracefully shut down the daemon and guarantee POSIX process-group cleanup."""
        with self._lock:
            if self._closed and self._proc is None:
                return
            self._closed = True
            proc = self._proc

        if proc is None:
            return

        try:
            if proc.poll() is None:
                try:
                    self.shutdown(timeout=min(grace_seconds, 2.0))
                except PanEngineError:
                    pass
                try:
                    proc.wait(timeout=grace_seconds)
                except subprocess.TimeoutExpired:
                    self._terminate_process_group(proc)
        finally:
            for stream in (proc.stdin, proc.stdout, proc.stderr):
                if stream is not None:
                    try:
                        stream.close()
                    except OSError:
                        pass
            if self._reader_thread is not None and self._reader_thread.is_alive():
                self._reader_thread.join(timeout=1.0)
            if self._stderr_thread is not None and self._stderr_thread.is_alive():
                self._stderr_thread.join(timeout=1.0)
            with self._lock:
                self._proc = None

    @staticmethod
    def _terminate_process_group(proc: subprocess.Popen[str]) -> None:
        try:
            pgid = os.getpgid(proc.pid)
        except OSError:
            pgid = None
        if pgid is not None:
            try:
                os.killpg(pgid, signal.SIGTERM)
            except OSError:
                pass
        else:
            try:
                proc.terminate()
            except OSError:
                pass
        try:
            proc.wait(timeout=2.0)
            return
        except subprocess.TimeoutExpired:
            pass
        if pgid is not None:
            try:
                os.killpg(pgid, signal.SIGKILL)
            except OSError:
                pass
        else:
            try:
                proc.kill()
            except OSError:
                pass
        try:
            proc.wait(timeout=1.0)
        except subprocess.TimeoutExpired:
            pass


def detect_link_smart(text: str, *, client: PanClient | None = None) -> DetectedLink:
    """Use an active PanClient if available, otherwise fall back to pure-Python detection."""
    if client is not None and client.is_running:
        result = client.detect_link(text, all_links=False)
        assert isinstance(result, DetectedLink)
        return result
    return detect_link_fallback(text)


__all__ = [
    "DetectedLink",
    "PAN_ENGINE_BUILD_TAGS",
    "PanAuthRequiredError",
    "PanBinaryNotFoundError",
    "PanClient",
    "PanConfig",
    "PanEngineError",
    "PanEvent",
    "PanPasscodeRequiredError",
    "PanPolicyRefusedError",
    "PanProcessError",
    "PanRPCError",
    "PanTask",
    "PanTaskNotFoundError",
    "PanTimeoutError",
    "PanUnsupportedLinkError",
    "ProviderCapability",
    "build_pan_engine",
    "decode_thunder_uri",
    "default_pan_binary_cache_path",
    "default_pan_engine_source_dir",
    "detect_all_links_fallback",
    "detect_link_fallback",
    "detect_link_smart",
    "extract_passcode",
    "locate_pan_binary",
]
