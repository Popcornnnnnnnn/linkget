"""Clean-room Google Drive OAuth2 PKCE and resumable backup uploader (G23)."""

from __future__ import annotations

import base64
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import hmac
from http.client import HTTPException
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import mimetypes
import os
from pathlib import Path
import re
import secrets
import shutil
import tempfile
import threading
import time
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, quote, urlencode, urlsplit, urlunsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

GDRIVE_SCOPE = "https://www.googleapis.com/auth/drive.file"
DEFAULT_AUTH_URI = "https://accounts.google.com/o/oauth2/v2/auth"
DEFAULT_TOKEN_URI = "https://oauth2.googleapis.com/token"
DEFAULT_API_BASE = "https://www.googleapis.com"
DEFAULT_UPLOAD_BASE = "https://www.googleapis.com"
DEFAULT_CHUNK_SIZE = 4 * 1024 * 1024  # 4 MiB (multiple of 256 KiB)
RESUME_STATE_FILENAME = ".gdrive-upload-state.json"
MAX_JSON_RESPONSE_BYTES = 4 * 1024 * 1024

ALLOWED_GOOGLE_HOSTS: frozenset[str] = frozenset(
    {"accounts.google.com", "oauth2.googleapis.com", "www.googleapis.com"}
)
LOOPBACK_HOSTS: frozenset[str] = frozenset({"127.0.0.1", "localhost", "::1"})

_URL_QUERY_RE = re.compile(r"(https?://[^\s<>'\"?#]+)(\?[^\s<>'\"#]*)?(#[^\s<>'\"]*)?", re.I)
_SECRET_HEADER_RE = re.compile(r"(?i)\b(authorization|cookie|set-cookie)\s*[:=]\s*[^\r\n]+")
_SECRET_KV_RE = re.compile(
    r"(?i)\b(access_token|refresh_token|client_secret|code_verifier|code|id_token)\s*[:=]\s*[^\s&;,\"'}\]]+"
)
_RANGE_END_RE = re.compile(r"bytes=0-(\d+)")

__all__ = [
    "DEFAULT_API_BASE",
    "DEFAULT_AUTH_URI",
    "DEFAULT_CHUNK_SIZE",
    "DEFAULT_TOKEN_URI",
    "DEFAULT_UPLOAD_BASE",
    "DriveUploadResult",
    "GDRIVE_SCOPE",
    "GDriveAuthError",
    "GDriveSignInRequired",
    "GDriveError",
    "GDriveUploadError",
    "GoogleDriveUploader",
    "LoopbackOAuthCallbackServer",
    "OAuthClientConfig",
    "OAuthToken",
    "PkceAuthRequest",
    "RESUME_STATE_FILENAME",
    "build_pkce_auth_request",
    "exchange_auth_code",
    "load_oauth_client_config",
    "move_to_trash",
    "redact_gdrive_secrets",
    "refresh_access_token",
    "validate_google_url",
]


class GDriveError(RuntimeError):
    """Base error for Google Drive OAuth2 and backup operations."""


class GDriveAuthError(GDriveError):
    """Raised on OAuth2 PKCE, token exchange, refresh, or 401/403 auth errors."""


class GDriveSignInRequired(GDriveAuthError):
    """The saved Google sign-in no longer works; only a new sign-in helps."""


class GDriveUploadError(GDriveError):
    """Raised on Drive API or resumable upload transfer failures."""


@dataclass(frozen=True)
class OAuthClientConfig:
    client_id: str
    client_secret: str | None
    auth_uri: str = DEFAULT_AUTH_URI
    token_uri: str = DEFAULT_TOKEN_URI
    redirect_uris: tuple[str, ...] = ("http://127.0.0.1",)

    def __repr__(self) -> str:
        secret_mask = "[REDACTED]" if self.client_secret else None
        return (
            f"OAuthClientConfig(client_id={self.client_id!r}, client_secret={secret_mask!r}, "
            f"auth_uri={self.auth_uri!r}, token_uri={self.token_uri!r})"
        )


@dataclass(frozen=True)
class PkceAuthRequest:
    auth_url: str
    state: str
    code_verifier: str
    code_challenge: str
    redirect_uri: str

    def __repr__(self) -> str:
        return (
            f"PkceAuthRequest(redirect_uri={self.redirect_uri!r}, "
            f"code_challenge={self.code_challenge!r}, state='[REDACTED]', code_verifier='[REDACTED]')"
        )


@dataclass(frozen=True)
class OAuthToken:
    access_token: str
    refresh_token: str | None
    token_type: str = "Bearer"
    expires_at: float | None = None
    scope: str = GDRIVE_SCOPE

    def is_expired(self, *, now: float | None = None, skew_seconds: float = 60.0) -> bool:
        if self.expires_at is None:
            return False
        current = time.time() if now is None else now
        return current >= (self.expires_at - skew_seconds)

    def __repr__(self) -> str:
        return (
            f"OAuthToken(token_type={self.token_type!r}, scope={self.scope!r}, "
            f"expires_at={self.expires_at!r}, has_refresh={bool(self.refresh_token)})"
        )


@dataclass(frozen=True)
class DriveUploadResult:
    status: str  # "uploaded" or "skipped_existing"
    file_id: str
    folder_id: str
    remote_path: str
    bytes_uploaded: int
    total_bytes: int
    trashed_local_path: Path | None = None


class _NoRedirectHandler(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _has_control_chars(value: str) -> bool:
    return any(ord(ch) < 32 or ord(ch) == 127 for ch in value)


def redact_gdrive_secrets(text: str, *, secrets_to_hide: Iterable[str] = ()) -> str:
    """Redact OAuth tokens, secrets, verifiers, auth headers, and query parameters."""
    result = str(text)
    for secret in secrets_to_hide:
        if isinstance(secret, str) and len(secret) >= 3:
            result = result.replace(secret, "[REDACTED]")
    result = _SECRET_HEADER_RE.sub(r"\1: [REDACTED]", result)
    result = _SECRET_KV_RE.sub(r"\1=[REDACTED]", result)

    def _strip_query(match: re.Match[str]) -> str:
        base = match.group(1)
        has_query = bool(match.group(2))
        parsed = urlsplit(base)
        if parsed.username is not None or parsed.password is not None:
            host = parsed.hostname or ""
            netloc = f"{host}:{parsed.port}" if parsed.port else host
            base = urlunsplit((parsed.scheme, netloc, parsed.path, "", ""))
        return f"{base}?[REDACTED]" if has_query else base

    return _URL_QUERY_RE.sub(_strip_query, result)


def validate_google_url(
    url: str,
    *,
    allowed_hosts: frozenset[str] = ALLOWED_GOOGLE_HOSTS,
    allow_loopback: bool = False,
) -> str:
    """Validate that a Google OAuth/Drive endpoint stays on allowed HTTPS hosts."""
    if not isinstance(url, str) or not url.strip() or _has_control_chars(url):
        raise ValueError("Endpoint URL must be a valid non-empty string.")
    raw = url.strip()
    parsed = urlsplit(raw)
    if parsed.username is not None or parsed.password is not None or parsed.fragment:
        raise ValueError("Endpoint URL must not contain credentials or fragments.")
    host = (parsed.hostname or "").lower()
    if not host:
        raise ValueError("Endpoint URL is missing a hostname.")
    if host in (allowed_hosts & ALLOWED_GOOGLE_HOSTS):
        if parsed.scheme != "https" or parsed.port not in {None, 443}:
            raise ValueError("Google API endpoints must use https on the default port.")
        return raw
    if allow_loopback and host in LOOPBACK_HOSTS:
        if parsed.scheme not in {"http", "https"}:
            raise ValueError("Loopback URL must use http or https.")
        return raw
    raise ValueError(f"Disallowed Google Drive endpoint host: {host!r}.")


def load_oauth_client_config(
    client_json_path: Path, *, allow_loopback: bool = False
) -> OAuthClientConfig:
    """Load and validate a user-supplied Desktop OAuth2 client JSON file."""
    path = Path(client_json_path)
    if path.is_dir() or not path.is_file():
        raise FileNotFoundError(f"OAuth client JSON file not found: {path}")
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ValueError(f"Invalid OAuth client JSON: {error}") from None
    if not isinstance(raw, Mapping):
        raise ValueError("OAuth client JSON root must be an object.")

    node = raw.get("installed") if isinstance(raw.get("installed"), Mapping) else raw
    client_id = str(node.get("client_id") or "").strip()
    if not client_id or _has_control_chars(client_id):
        raise ValueError("OAuth client JSON is missing a valid 'client_id'.")

    raw_secret = node.get("client_secret")
    client_secret = str(raw_secret).strip() if isinstance(raw_secret, str) and raw_secret.strip() else None
    if client_secret and _has_control_chars(client_secret):
        raise ValueError("OAuth client_secret contains control characters.")

    auth_uri = validate_google_url(
        str(node.get("auth_uri") or DEFAULT_AUTH_URI),
        allowed_hosts=frozenset({"accounts.google.com"}),
        allow_loopback=allow_loopback,
    )
    token_uri = validate_google_url(
        str(node.get("token_uri") or DEFAULT_TOKEN_URI),
        allowed_hosts=frozenset({"oauth2.googleapis.com"}),
        allow_loopback=allow_loopback,
    )

    raw_redirects = node.get("redirect_uris")
    redirects: list[str] = []
    if isinstance(raw_redirects, list):
        for uri in raw_redirects:
            if isinstance(uri, str) and uri.strip():
                parsed = urlsplit(uri.strip())
                if parsed.scheme == "http" and (parsed.hostname or "").lower() in LOOPBACK_HOSTS:
                    redirects.append(uri.strip())
    if not redirects:
        redirects = ["http://127.0.0.1"]

    return OAuthClientConfig(
        client_id=client_id,
        client_secret=client_secret,
        auth_uri=auth_uri,
        token_uri=token_uri,
        redirect_uris=tuple(redirects),
    )


def _pkce_challenge(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def build_pkce_auth_request(
    config: OAuthClientConfig,
    *,
    redirect_uri: str | None = None,
    port: int | None = None,
    state: str | None = None,
) -> PkceAuthRequest:
    """Build an OAuth2 PKCE (S256) authorization request restricted to ``drive.file`` scope."""
    if redirect_uri is not None:
        parsed = urlsplit(redirect_uri)
        if parsed.scheme != "http" or (parsed.hostname or "").lower() not in LOOPBACK_HOSTS:
            raise ValueError("OAuth desktop redirect_uri must use loopback http://127.0.0.1 or localhost.")
        chosen_redirect = redirect_uri
    elif port is not None:
        if isinstance(port, bool) or not isinstance(port, int) or not (1 <= port <= 65535):
            raise ValueError("port must be an integer between 1 and 65535.")
        chosen_redirect = f"http://127.0.0.1:{port}/callback"
    else:
        chosen_redirect = config.redirect_uris[0] if config.redirect_uris else "http://127.0.0.1"

    verifier = secrets.token_urlsafe(64)
    challenge = _pkce_challenge(verifier)
    if state is not None:
        if not isinstance(state, str) or not state.strip() or _has_control_chars(state):
            raise ValueError("state must be a valid non-empty string.")
        chosen_state = state.strip()
    else:
        chosen_state = secrets.token_urlsafe(24)

    params = {
        "client_id": config.client_id,
        "redirect_uri": chosen_redirect,
        "response_type": "code",
        "scope": GDRIVE_SCOPE,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "access_type": "offline",
        "prompt": "consent",
        "state": chosen_state,
    }
    sep = "&" if "?" in config.auth_uri else "?"
    auth_url = f"{config.auth_uri}{sep}{urlencode(params)}"
    return PkceAuthRequest(
        auth_url=auth_url,
        state=chosen_state,
        code_verifier=verifier,
        code_challenge=challenge,
        redirect_uri=chosen_redirect,
    )


class LoopbackOAuthCallbackServer:
    """Ephemeral ``127.0.0.1`` loopback HTTP server capturing OAuth2 authorization callbacks."""

    def __init__(self, expected_state: str) -> None:
        if not expected_state:
            raise ValueError("expected_state must be non-empty.")
        self._expected_state = expected_state
        self._event = threading.Event()
        self.code: str | None = None
        self.error: str | None = None
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802
                parsed = urlsplit(self.path)
                if parsed.path != "/callback":
                    self.send_response(404)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                params = parse_qs(parsed.query)
                recv_state = (params.get("state") or [""])[0]
                recv_error = (params.get("error") or [""])[0]
                recv_code = (params.get("code") or [""])[0]

                if recv_error:
                    outer.error = recv_error
                    status = 400
                    body = b"<html><body>Authorization failed. You may close this tab.</body></html>"
                elif not hmac.compare_digest(recv_state, outer._expected_state):
                    outer.error = "state_mismatch"
                    status = 400
                    body = b"<html><body>Invalid OAuth state. You may close this tab.</body></html>"
                elif not recv_code:
                    outer.error = "missing_code"
                    status = 400
                    body = b"<html><body>Missing authorization code.</body></html>"
                else:
                    outer.code = recv_code
                    status = 200
                    body = b"<html><body>LinkGet Google Drive authorization complete. You may close this tab.</body></html>"

                self.send_response(status)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                outer._event.set()

            def log_message(self, format: str, *args: object) -> None:
                return

        self._server = HTTPServer(("127.0.0.1", 0), Handler)
        self.port = self._server.server_port
        self.redirect_uri = f"http://127.0.0.1:{self.port}/callback"
        self._thread = threading.Thread(
            target=self._server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True
        )

    def __enter__(self) -> "LoopbackOAuthCallbackServer":
        self._thread.start()
        return self

    def wait_for_code(self, timeout: float = 120.0) -> str:
        if not self._event.wait(timeout=timeout):
            raise GDriveAuthError("Timed out waiting for Google Drive OAuth2 loopback callback.")
        if self.error:
            raise GDriveAuthError(f"Google Drive OAuth2 callback failed: {self.error}")
        if not self.code:
            raise GDriveAuthError("Google Drive OAuth2 callback did not include an authorization code.")
        return self.code

    def __exit__(self, *args: object) -> None:
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=2)


def _token_request(
    token_uri: str,
    form: Mapping[str, str],
    *,
    opener: Any | None,
    allow_loopback: bool,
    timeout: float,
    secrets_to_hide: Iterable[str],
) -> dict[str, Any]:
    validated = validate_google_url(
        token_uri,
        allowed_hosts=frozenset({"oauth2.googleapis.com"}),
        allow_loopback=allow_loopback,
    )
    body = urlencode(form).encode("utf-8")
    req = Request(
        validated,
        data=body,
        headers={"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"},
        method="POST",
    )
    http_opener = opener if opener is not None else build_opener(_NoRedirectHandler())
    safe_url = redact_gdrive_secrets(validated, secrets_to_hide=secrets_to_hide)
    try:
        with http_opener.open(req, timeout=timeout) as resp:
            status = getattr(resp, "status", None) or getattr(resp, "code", 200)
            if 300 <= status < 400:
                raise GDriveAuthError(f"Unexpected redirect ({status}) from OAuth token endpoint.")
            raw = resp.read(MAX_JSON_RESPONSE_BYTES + 1)
    except HTTPError as error:
        code = getattr(error, "code", 0)
        try:
            reason = json.loads(error.read(MAX_JSON_RESPONSE_BYTES)).get("error")
        except Exception:
            reason = None
        try:
            error.close()
        except Exception:
            pass
        rejected = isinstance(reason, str) and reason in {"invalid_grant", "invalid_client", "unauthorized_client", "deleted_client"}
        raise (GDriveSignInRequired if rejected else GDriveAuthError)(
            f"Google OAuth token request failed with HTTP {code} at {safe_url}."
        ) from None
    except (URLError, HTTPException, TimeoutError, OSError) as error:
        reason = redact_gdrive_secrets(str(error), secrets_to_hide=secrets_to_hide)
        raise GDriveAuthError(f"Google OAuth token request failed: {reason}") from None

    if len(raw) > MAX_JSON_RESPONSE_BYTES:
        raise GDriveAuthError("Google OAuth token response exceeded size limit.")
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise GDriveAuthError("Google OAuth token endpoint returned unreadable JSON.") from None
    if not isinstance(data, dict):
        raise GDriveAuthError("Google OAuth token endpoint returned unexpected payload.")
    return data


def exchange_auth_code(
    config: OAuthClientConfig,
    *,
    code: str,
    code_verifier: str,
    redirect_uri: str,
    opener: Any | None = None,
    allow_loopback: bool = False,
    timeout: float = 20.0,
) -> OAuthToken:
    """Exchange a PKCE authorization code for Google Drive OAuth2 tokens."""
    if not code or not code_verifier:
        raise ValueError("code and code_verifier must be non-empty.")
    form: dict[str, str] = {
        "grant_type": "authorization_code",
        "code": code,
        "code_verifier": code_verifier,
        "redirect_uri": redirect_uri,
        "client_id": config.client_id,
    }
    secrets_list = [code, code_verifier]
    if config.client_secret:
        form["client_secret"] = config.client_secret
        secrets_list.append(config.client_secret)

    data = _token_request(
        config.token_uri,
        form,
        opener=opener,
        allow_loopback=allow_loopback,
        timeout=timeout,
        secrets_to_hide=secrets_list,
    )
    access_token = str(data.get("access_token") or "").strip()
    if not access_token:
        raise GDriveAuthError("Google OAuth token response was missing access_token.")
    refresh_token = str(data.get("refresh_token") or "").strip() or None
    expires_in = data.get("expires_in")
    expires_at = (
        time.time() + float(expires_in)
        if isinstance(expires_in, (int, float)) and not isinstance(expires_in, bool) and expires_in > 0
        else None
    )
    return OAuthToken(
        access_token=access_token,
        refresh_token=refresh_token,
        token_type=str(data.get("token_type") or "Bearer"),
        expires_at=expires_at,
        scope=str(data.get("scope") or GDRIVE_SCOPE),
    )


def refresh_access_token(
    config: OAuthClientConfig,
    refresh_token: str,
    *,
    opener: Any | None = None,
    allow_loopback: bool = False,
    timeout: float = 20.0,
) -> OAuthToken:
    """Refresh an expired Google Drive access token using a stored refresh_token."""
    if not isinstance(refresh_token, str) or not refresh_token.strip():
        raise GDriveAuthError("A valid refresh_token is required to refresh Google Drive credentials.")
    clean_refresh = refresh_token.strip()
    form: dict[str, str] = {
        "grant_type": "refresh_token",
        "refresh_token": clean_refresh,
        "client_id": config.client_id,
    }
    secrets_list = [clean_refresh]
    if config.client_secret:
        form["client_secret"] = config.client_secret
        secrets_list.append(config.client_secret)

    data = _token_request(
        config.token_uri,
        form,
        opener=opener,
        allow_loopback=allow_loopback,
        timeout=timeout,
        secrets_to_hide=secrets_list,
    )
    access_token = str(data.get("access_token") or "").strip()
    if not access_token:
        raise GDriveAuthError("Google OAuth refresh response was missing access_token.")
    new_refresh = str(data.get("refresh_token") or "").strip() or clean_refresh
    expires_in = data.get("expires_in")
    expires_at = (
        time.time() + float(expires_in)
        if isinstance(expires_in, (int, float)) and not isinstance(expires_in, bool) and expires_in > 0
        else None
    )
    return OAuthToken(
        access_token=access_token,
        refresh_token=new_refresh,
        token_type=str(data.get("token_type") or "Bearer"),
        expires_at=expires_at,
        scope=str(data.get("scope") or GDRIVE_SCOPE),
    )


def move_to_trash(path: Path, *, trash_dir: Path | None = None) -> Path:
    """Safely move a local file into macOS Trash (non-overwriting; never ``rm -rf``)."""
    src = Path(path)
    if src.is_dir():
        raise ValueError(f"move_to_trash only moves regular files, not directories: {src}")
    if not src.is_file() and not src.is_symlink():
        raise FileNotFoundError(f"File to trash does not exist: {src}")

    dest_dir = Path(trash_dir) if trash_dir is not None else (Path.home() / ".Trash")
    dest_dir.mkdir(parents=True, exist_ok=True)

    candidate = dest_dir / src.name
    if os.path.lexists(candidate):
        stem = src.stem
        suffix = src.suffix
        for counter in range(2, 100_000):
            candidate = dest_dir / f"{stem} ({counter}){suffix}"
            if not os.path.lexists(candidate):
                break
        else:
            raise GDriveError(f"Could not allocate unique Trash path for {src.name!r}.")

    shutil.move(str(src), str(candidate))
    return candidate


def _atomic_write_json(path: Path, payload: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    encoded = json.dumps(payload, indent=2, sort_keys=True).encode("utf-8")
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb",
            dir=path.parent,
            prefix=f".{path.stem}.",
            suffix=".tmp",
            delete=False,
        ) as handle:
            tmp_path = Path(handle.name)
            handle.write(encoded)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(tmp_path, 0o600)
        os.replace(tmp_path, path)
        tmp_path = None
    finally:
        if tmp_path is not None:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass


def _escape_drive_query_literal(value: str) -> str:
    return value.replace("\\", "\\\\").replace("'", "\\'")


def _clean_folder_segment(value: str, fallback: str) -> str:
    cleaned = re.sub(r"[/\\\x00-\x1f\x7f]+", " ", str(value or "")).strip(" .")
    return cleaned or fallback


class GoogleDriveUploader:
    """Resumable, deduplicating Google Drive uploader scoped to ``LinkGet/<cat>/<site>/<YYYY-MM>``."""

    def __init__(
        self,
        access_token: str | None = None,
        *,
        token_provider: Callable[[], str] | None = None,
        state_dir: Path | None = None,
        api_base_url: str = DEFAULT_API_BASE,
        upload_base_url: str = DEFAULT_UPLOAD_BASE,
        chunk_size: int = DEFAULT_CHUNK_SIZE,
        opener: Any | None = None,
        allow_loopback: bool = False,
        trash_dir: Path | None = None,
        timeout: float = 30.0,
    ) -> None:
        if access_token is None and token_provider is None:
            raise ValueError("Provide either access_token or token_provider.")
        if isinstance(chunk_size, bool) or not isinstance(chunk_size, int) or chunk_size < 1024:
            raise ValueError("chunk_size must be an integer >= 1024 bytes.")

        self._static_token = access_token.strip() if isinstance(access_token, str) else None
        self._token_provider = token_provider
        self._api_base = validate_google_url(
            api_base_url.rstrip("/"),
            allowed_hosts=frozenset({"www.googleapis.com"}),
            allow_loopback=allow_loopback,
        ).rstrip("/")
        self._upload_base = validate_google_url(
            upload_base_url.rstrip("/"),
            allowed_hosts=frozenset({"www.googleapis.com"}),
            allow_loopback=allow_loopback,
        ).rstrip("/")
        self._chunk_size = chunk_size
        self._opener = opener if opener is not None else build_opener(_NoRedirectHandler())
        self._allow_loopback = allow_loopback
        self._state_dir = Path(state_dir) if state_dir is not None else None
        self._trash_dir = Path(trash_dir) if trash_dir is not None else None
        self._timeout = timeout
        self._folder_cache: dict[tuple[str, str], str] = {}

    def _get_token(self) -> str:
        token = self._token_provider() if self._token_provider is not None else self._static_token
        if not isinstance(token, str) or not token.strip() or _has_control_chars(token):
            raise GDriveAuthError("Google Drive access token is missing or invalid.")
        return token.strip()

    def _request_raw(
        self,
        method: str,
        url: str,
        *,
        headers: Mapping[str, str] = (),
        data: bytes | None = None,
    ) -> tuple[int, dict[str, str], bytes]:
        token = self._get_token()
        validated_url = validate_google_url(
            url,
            allowed_hosts=frozenset({"www.googleapis.com"}),
            allow_loopback=self._allow_loopback,
        )
        req_headers = {"Authorization": f"Bearer {token}", **dict(headers)}
        req = Request(validated_url, data=data, headers=req_headers, method=method)
        safe_url = redact_gdrive_secrets(validated_url, secrets_to_hide=(token,))
        try:
            with self._opener.open(req, timeout=self._timeout) as resp:
                status = getattr(resp, "status", None) or getattr(resp, "code", 200)
                resp_headers = {k.lower(): v for k, v in resp.headers.items()}
                body = resp.read(MAX_JSON_RESPONSE_BYTES + 1)
                return status, resp_headers, body
        except HTTPError as error:
            status = getattr(error, "code", 0)
            resp_headers = {k.lower(): v for k, v in error.headers.items()} if error.headers else {}
            try:
                body = error.read(65_536)
            except Exception:
                body = b""
            try:
                error.close()
            except Exception:
                pass
            if status in {401, 403}:
                raise GDriveAuthError(
                    f"Google Drive rejected credentials (HTTP {status}) at {safe_url}."
                ) from None
            return status, resp_headers, body
        except (URLError, HTTPException, TimeoutError, OSError) as error:
            reason = redact_gdrive_secrets(str(error), secrets_to_hide=(token,))
            raise GDriveUploadError(f"Google Drive request failed at {safe_url}: {reason}") from None

    def _find_or_create_folder(self, name: str, parent_id: str | None) -> str:
        cache_key = (parent_id or "root", name)
        cached = self._folder_cache.get(cache_key)
        if cached:
            return cached

        escaped_name = _escape_drive_query_literal(name)
        clauses = [
            f"name = '{escaped_name}'",
            "mimeType = 'application/vnd.google-apps.folder'",
            "trashed = false",
        ]
        if parent_id:
            clauses.append(f"'{_escape_drive_query_literal(parent_id)}' in parents")
        else:
            clauses.append("'root' in parents")

        query = " and ".join(clauses)
        list_url = (
            f"{self._api_base}/drive/v3/files?"
            f"{urlencode({'q': query, 'fields': 'files(id,name)', 'pageSize': '10'})}"
        )
        status, _, body = self._request_raw("GET", list_url, headers={"Accept": "application/json"})
        if status != 200:
            raise GDriveUploadError(f"Failed to query Google Drive folder {name!r} (HTTP {status}).")
        try:
            payload = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise GDriveUploadError("Google Drive folder listing returned invalid JSON.") from None

        files = payload.get("files") if isinstance(payload, Mapping) else None
        if isinstance(files, list):
            for entry in files:
                if isinstance(entry, Mapping) and entry.get("name") == name and entry.get("id"):
                    folder_id = str(entry["id"])
                    self._folder_cache[cache_key] = folder_id
                    return folder_id

        meta: dict[str, Any] = {
            "name": name,
            "mimeType": "application/vnd.google-apps.folder",
        }
        if parent_id:
            meta["parents"] = [parent_id]
        create_url = f"{self._api_base}/drive/v3/files?fields=id,name"
        status, _, body = self._request_raw(
            "POST",
            create_url,
            headers={"Content-Type": "application/json", "Accept": "application/json"},
            data=json.dumps(meta).encode("utf-8"),
        )
        if status not in {200, 201}:
            raise GDriveUploadError(f"Failed to create Google Drive folder {name!r} (HTTP {status}).")
        try:
            created = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise GDriveUploadError("Google Drive folder creation returned invalid JSON.") from None
        folder_id = str(created.get("id") or "").strip() if isinstance(created, Mapping) else ""
        if not folder_id:
            raise GDriveUploadError(f"Google Drive folder creation for {name!r} returned no id.")
        self._folder_cache[cache_key] = folder_id
        return folder_id

    def ensure_folder_path(
        self,
        *,
        category: str = "Media",
        site_or_provider: str = "other",
        year_month: str | None = None,
    ) -> tuple[str, str]:
        """Ensure deterministic ``LinkGet/<category>/<site-or-provider>/<YYYY-MM>`` hierarchy."""
        ym = year_month or datetime.now(tz=timezone.utc).strftime("%Y-%m")
        if not re.fullmatch(r"\d{4}-\d{2}", ym):
            raise ValueError(f"year_month must match YYYY-MM, got {ym!r}.")
        segments = (
            "LinkGet",
            _clean_folder_segment(category, "Media"),
            _clean_folder_segment(site_or_provider, "other"),
            ym,
        )
        parent_id: str | None = None
        for seg in segments:
            parent_id = self._find_or_create_folder(seg, parent_id)
        assert parent_id is not None
        return parent_id, "/".join(segments)

    def find_existing_file(
        self, folder_id: str, filename: str, size_bytes: int
    ) -> dict[str, Any] | None:
        """Check for an existing remote file in ``folder_id`` matching name and exact byte size."""
        query = (
            f"name = '{_escape_drive_query_literal(filename)}' "
            f"and '{_escape_drive_query_literal(folder_id)}' in parents "
            "and trashed = false"
        )
        url = (
            f"{self._api_base}/drive/v3/files?"
            f"{urlencode({'q': query, 'fields': 'files(id,name,size)', 'pageSize': '10'})}"
        )
        status, _, body = self._request_raw("GET", url, headers={"Accept": "application/json"})
        if status != 200:
            raise GDriveUploadError(f"Failed to check existing remote file (HTTP {status}).")
        try:
            payload = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise GDriveUploadError("Google Drive dedup query returned invalid JSON.") from None

        files = payload.get("files") if isinstance(payload, Mapping) else None
        if isinstance(files, list):
            for entry in files:
                if not isinstance(entry, Mapping):
                    continue
                if entry.get("name") != filename or not entry.get("id"):
                    continue
                raw_size = entry.get("size")
                try:
                    remote_size = int(raw_size) if raw_size is not None else -1
                except (TypeError, ValueError):
                    continue
                if remote_size == size_bytes:
                    return dict(entry)
        return None

    def _state_file(self, local_path: Path) -> Path:
        base = self._state_dir if self._state_dir is not None else local_path.parent
        return base / RESUME_STATE_FILENAME

    def _load_resume_state(self, state_path: Path) -> dict[str, Any]:
        if not state_path.is_file():
            return {}
        try:
            data = json.loads(state_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            return {}
        return dict(data) if isinstance(data, dict) else {}

    @staticmethod
    def _file_fingerprint(local_path: Path, folder_id: str, remote_name: str, info: os.stat_result) -> str:
        raw = f"{local_path.resolve()}|{info.st_size}|{info.st_mtime_ns}|{folder_id}|{remote_name}"
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]

    def _probe_resumable_session(
        self, session_uri: str, total_size: int
    ) -> tuple[str, int, dict[str, Any] | None]:
        """Probe server for current uploaded byte offset on an existing resumable session."""
        status, headers, body = self._request_raw(
            "PUT",
            session_uri,
            headers={
                "Content-Length": "0",
                "Content-Range": f"bytes */{total_size}",
            },
            data=b"",
        )
        if status == 308:
            range_hdr = headers.get("range", "")
            match = _RANGE_END_RE.search(range_hdr)
            offset = int(match.group(1)) + 1 if match else 0
            return "resume", offset, None
        if status in {200, 201}:
            try:
                parsed = json.loads(body.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                parsed = {}
            return "done", total_size, parsed if isinstance(parsed, dict) else {}
        if status in {404, 410}:
            return "expired", 0, None
        raise GDriveUploadError(f"Resumable session probe failed with HTTP {status}.")

    def _start_resumable_session(
        self, folder_id: str, remote_name: str, total_size: int, mime_type: str
    ) -> str:
        init_url = (
            f"{self._upload_base}/upload/drive/v3/files?"
            f"{urlencode({'uploadType': 'resumable', 'fields': 'id,name,size'})}"
        )
        meta = {"name": remote_name, "parents": [folder_id]}
        status, headers, _ = self._request_raw(
            "POST",
            init_url,
            headers={
                "Content-Type": "application/json; charset=UTF-8",
                "X-Upload-Content-Type": mime_type,
                "X-Upload-Content-Length": str(total_size),
            },
            data=json.dumps(meta).encode("utf-8"),
        )
        if status not in {200, 201}:
            raise GDriveUploadError(f"Failed to initiate Google Drive resumable upload (HTTP {status}).")
        location = headers.get("location", "").strip()
        if not location:
            raise GDriveUploadError("Google Drive resumable upload init response was missing Location header.")
        return validate_google_url(
            location,
            allowed_hosts=frozenset({"www.googleapis.com"}),
            allow_loopback=self._allow_loopback,
        )

    def upload_file(
        self,
        local_path: Path,
        *,
        category: str = "Media",
        site_or_provider: str = "other",
        year_month: str | None = None,
        remote_name: str | None = None,
        trash_local_after_upload: bool = False,
        on_progress: Callable[[int, int], None] | None = None,
    ) -> DriveUploadResult:
        """Upload one local file using Google Drive resumable protocol with dedup & crash-resume."""
        src = Path(local_path)
        if src.is_dir() or not src.is_file():
            raise FileNotFoundError(f"Local file to upload does not exist: {src}")

        file_stat = src.stat()
        total_size = file_stat.st_size
        target_name = remote_name.strip() if isinstance(remote_name, str) and remote_name.strip() else src.name
        mime_type = mimetypes.guess_type(target_name)[0] or "application/octet-stream"

        folder_id, remote_folder_path = self.ensure_folder_path(
            category=category,
            site_or_provider=site_or_provider,
            year_month=year_month,
        )
        remote_full_path = f"{remote_folder_path}/{target_name}"

        existing = self.find_existing_file(folder_id, target_name, total_size)
        if existing is not None:
            trashed = (
                move_to_trash(src, trash_dir=self._trash_dir)
                if trash_local_after_upload
                else None
            )
            return DriveUploadResult(
                status="skipped_existing",
                file_id=str(existing["id"]),
                folder_id=folder_id,
                remote_path=remote_full_path,
                bytes_uploaded=0,
                total_bytes=total_size,
                trashed_local_path=trashed,
            )

        state_path = self._state_file(src)
        state = self._load_resume_state(state_path)
        fp_key = self._file_fingerprint(src, folder_id, target_name, file_stat)

        session_uri: str | None = None
        offset = 0
        completed_payload: dict[str, Any] | None = None

        saved_entry = state.get(fp_key)
        if isinstance(saved_entry, Mapping) and isinstance(saved_entry.get("session_uri"), str):
            try:
                saved_uri = validate_google_url(
                    saved_entry["session_uri"],
                    allowed_hosts=frozenset({"www.googleapis.com"}),
                    allow_loopback=self._allow_loopback,
                )
                probe_state, probed_offset, done_data = self._probe_resumable_session(
                    saved_uri, total_size
                )
                if probe_state == "resume":
                    session_uri = saved_uri
                    offset = probed_offset
                elif probe_state == "done":
                    session_uri = saved_uri
                    offset = total_size
                    completed_payload = done_data
                else:
                    state.pop(fp_key, None)
                    _atomic_write_json(state_path, state)
            except ValueError:
                state.pop(fp_key, None)
                _atomic_write_json(state_path, state)

        if session_uri is None:
            session_uri = self._start_resumable_session(
                folder_id, target_name, total_size, mime_type
            )
            state[fp_key] = {
                "session_uri": session_uri,
                "offset": 0,
                "total_bytes": total_size,
                "remote_path": remote_full_path,
            }
            _atomic_write_json(state_path, state)

        bytes_sent_now = 0
        if completed_payload is None:
            with src.open("rb") as handle:
                if total_size == 0:
                    status, _, body = self._request_raw(
                        "PUT",
                        session_uri,
                        headers={"Content-Length": "0", "Content-Type": mime_type},
                        data=b"",
                    )
                    if status not in {200, 201}:
                        raise GDriveUploadError(f"Empty file upload failed with HTTP {status}.")
                    completed_payload = json.loads(body.decode("utf-8"))
                else:
                    handle.seek(offset)
                    while offset < total_size:
                        chunk = handle.read(min(self._chunk_size, total_size - offset))
                        if not chunk:
                            raise GDriveUploadError("Unexpected EOF reading local file during upload.")
                        end_byte = offset + len(chunk) - 1
                        status, headers, body = self._request_raw(
                            "PUT",
                            session_uri,
                            headers={
                                "Content-Type": mime_type,
                                "Content-Length": str(len(chunk)),
                                "Content-Range": f"bytes {offset}-{end_byte}/{total_size}",
                            },
                            data=chunk,
                        )
                        if status == 308:
                            range_hdr = headers.get("range", "")
                            match = _RANGE_END_RE.search(range_hdr)
                            next_offset = int(match.group(1)) + 1 if match else (end_byte + 1)
                            if next_offset <= offset:
                                raise GDriveUploadError("Server Range offset did not advance.")
                            bytes_sent_now += next_offset - offset
                            offset = next_offset
                            handle.seek(offset)
                            state[fp_key] = {
                                "session_uri": session_uri,
                                "offset": offset,
                                "total_bytes": total_size,
                                "remote_path": remote_full_path,
                            }
                            _atomic_write_json(state_path, state)
                            if on_progress is not None:
                                on_progress(offset, total_size)
                            continue
                        if status in {200, 201}:
                            bytes_sent_now += len(chunk)
                            offset = total_size
                            try:
                                completed_payload = json.loads(body.decode("utf-8"))
                            except (UnicodeDecodeError, json.JSONDecodeError):
                                raise GDriveUploadError(
                                    "Google Drive upload completion returned invalid JSON."
                                ) from None
                            if on_progress is not None:
                                on_progress(total_size, total_size)
                            break
                        raise GDriveUploadError(
                            f"Google Drive chunk upload failed at byte {offset} (HTTP {status})."
                        )

        if not isinstance(completed_payload, Mapping):
            raise GDriveUploadError("Google Drive upload did not return file confirmation metadata.")
        file_id = str(completed_payload.get("id") or "").strip()
        if not file_id:
            raise GDriveUploadError("Google Drive upload completion metadata missing file id.")
        if completed_payload.get("size") is not None:
            try:
                confirmed_size = int(completed_payload["size"])
            except (TypeError, ValueError):
                raise GDriveUploadError("Google Drive returned invalid remote file size.") from None
            if confirmed_size != total_size:
                raise GDriveUploadError(
                    f"Remote file size mismatch ({confirmed_size} != {total_size}); local file kept."
                )

        # Clear durable resume entry only after remote upload is fully confirmed.
        if fp_key in state:
            state.pop(fp_key, None)
            _atomic_write_json(state_path, state)

        trashed = (
            move_to_trash(src, trash_dir=self._trash_dir)
            if trash_local_after_upload
            else None
        )
        return DriveUploadResult(
            status="uploaded",
            file_id=file_id,
            folder_id=folder_id,
            remote_path=remote_full_path,
            bytes_uploaded=bytes_sent_now,
            total_bytes=total_size,
            trashed_local_path=trashed,
        )
