"""Clean-room WeChat Channels (Video Account) URL parser and public web API extractor."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
import hashlib
from http.client import HTTPException
import ipaddress
import json
import re
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlsplit, urlunsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

DEFAULT_YUANBAO_BASE = "https://yuanbao.tencent.com"
DEFAULT_CHANNELS_BASE = "https://channels.weixin.qq.com"
YUANBAO_PARSE_PATH = "/api/weixin/get_parse_result"
YUANBAO_ACCOUNT_PATH = "/api/getuserinfo"
CHANNELS_FEED_INFO_PATH = "/finder-preview/api/feed/get_feed_info"
CHANNELS_FEED_REFERER_PATH = "/finder-preview/pages/feed"

ALLOWED_API_HOSTS: frozenset[str] = frozenset(
    {"yuanbao.tencent.com", "channels.weixin.qq.com"}
)
LOOPBACK_HOSTS: frozenset[str] = frozenset({"127.0.0.1", "localhost", "::1"})
SHARE_HOSTS: frozenset[str] = frozenset({"weixin.qq.com", "www.weixin.qq.com"})
CHANNELS_HOSTS: frozenset[str] = frozenset({"channels.weixin.qq.com"})

MAX_API_RESPONSE_BYTES = 4 * 1024 * 1024
DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)

_SHARE_PATH_RE = re.compile(r"^/sph/([A-Za-z0-9_-]{4,64})/?$")
_FEED_PATH_RE = re.compile(
    r"^/(?:web/pages/feed|pages/feed|finder-preview(?:/.*)?)(?:/([A-Za-z0-9_-]{4,128}))?/?$"
)
_URL_WITH_QUERY_RE = re.compile(r"(https?://[^\s<>'\"?#]+)(\?[^\s<>'\"#]*)?(#[^\s<>'\"]*)?", re.I)
_COOKIE_HEADER_RE = re.compile(
    r"(?i)\b(authorization|proxy-authorization|set-cookie|cookie)\s*[:=]\s*[^\r\n]+"
)
_SECRET_KV_RE = re.compile(
    r"(?i)\b(hy_token|hy_user|hy_source|generalToken|general_token|access_token|refresh_token|auth_token|token|objectNonceId|object_nonce_id|nonce_id|nid|decodeKey|decode_key|sign|signature|key)\s*[:=]\s*[^\s&;,\"'}\]]+"
)
_AUTH_ERROR_CODES = frozenset({401, 403, -401, -403, 10001, 20001, 40001})
_NOT_FOUND_ERROR_CODES = frozenset({404, -404, -4000, -4001, 40004, 100001})
_AUTH_KEYWORDS = (
    "unauthorized",
    "unauthenticated",
    "login",
    "token expired",
    "invalid token",
    "hy_token",
    "expired",
    "未登录",
    "登录失效",
    "登录已过期",
)
_NOT_FOUND_KEYWORDS = (
    "not found",
    "deleted",
    "does not exist",
    "unavailable",
    "已删除",
    "不存在",
    "不可见",
)

__all__ = [
    "ALLOWED_API_HOSTS",
    "CHANNELS_FEED_INFO_PATH",
    "CHANNELS_FEED_REFERER_PATH",
    "ChannelsApiError",
    "ChannelsAuthRequiredError",
    "ChannelsError",
    "ChannelsFeed",
    "ChannelsNotFoundError",
    "ChannelsPhotoItem",
    "ChannelsUrlInfo",
    "ChannelsVideoFormat",
    "DEFAULT_CHANNELS_BASE",
    "DEFAULT_YUANBAO_BASE",
    "YUANBAO_PARSE_PATH",
    "check_yuanbao_account",
    "compute_stable_dedup_id",
    "exchange_share_code",
    "extract_channels_feed",
    "fetch_feed_info",
    "is_weixin_channels_url",
    "parse_channels_url",
    "parse_feed_payload",
    "redact_channels_text",
    "validate_api_url",
]


class ChannelsError(RuntimeError):
    """Base error for WeChat Channels extraction."""


class ChannelsAuthRequiredError(ChannelsError):
    """Raised when a valid caller-supplied Yuanbao hy_token cookie is required."""


class ChannelsNotFoundError(ChannelsError):
    """Raised when the requested WeChat Channels feed is missing or unavailable."""


class ChannelsApiError(ChannelsError):
    """Raised on network, HTTP, or malformed API payload errors."""


@dataclass(frozen=True)
class ChannelsUrlInfo:
    kind: str  # "share" or "feed"
    canonical_url: str
    share_code: str | None = None
    object_id: str | None = None
    object_nonce_id: str | None = None
    export_id: str | None = None
    general_token: str | None = None


@dataclass(frozen=True)
class ChannelsVideoFormat:
    url: str
    format_id: str
    codec: str  # "h264", "h265", "av1", or "unknown"
    width: int | None = None
    height: int | None = None
    bitrate_kbps: int | None = None
    filesize_bytes: int | None = None
    file_format: str | None = None
    decode_key: str | None = None


@dataclass(frozen=True)
class ChannelsPhotoItem:
    index: int
    url: str
    width: int | None = None
    height: int | None = None


@dataclass(frozen=True)
class ChannelsFeed:
    feed_id: str
    dedup_id: str
    title: str
    description: str
    author: str
    author_id: str | None
    created_at: int | None
    media_type: str  # "video" or "gallery"
    cover_url: str | None
    photos: tuple[ChannelsPhotoItem, ...]
    video_formats: tuple[ChannelsVideoFormat, ...]
    canonical_url: str
    share_code: str | None = None
    like_count_fmt: str | None = None
    fav_count_fmt: str | None = None
    comment_count_fmt: str | None = None
    forward_count_fmt: str | None = None


class _NoRedirectHandler(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def redact_channels_text(text: str, *, secrets: Iterable[str] = ()) -> str:
    """Redact tokens, cookies, auth headers, URL credentials, and query strings."""
    result = str(text)
    for secret in secrets:
        if isinstance(secret, str) and len(secret) >= 3:
            result = result.replace(secret, "[REDACTED]")
    result = _COOKIE_HEADER_RE.sub(r"\1: [REDACTED]", result)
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

    result = _URL_WITH_QUERY_RE.sub(_strip_query, result)
    return result


def _has_control_chars(value: str) -> bool:
    return any(ord(ch) < 32 or ord(ch) == 127 for ch in value)


def _first_query(query_map: Mapping[str, list[str]], *names: str) -> str | None:
    for name in names:
        values = query_map.get(name)
        if values:
            candidate = values[0].strip()
            if candidate and not _has_control_chars(candidate):
                return candidate
    return None


def parse_channels_url(url: str) -> ChannelsUrlInfo:
    """Validate and normalize a WeChat Channels share or web feed URL."""
    if not isinstance(url, str):
        raise ValueError("URL must be a string.")
    raw = url.strip()
    if not raw or _has_control_chars(raw):
        raise ValueError("Enter a valid WeChat Channels URL.")

    parsed = urlsplit(raw)
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.port not in {None, 80, 443}
    ):
        raise ValueError("Enter a valid http/https WeChat Channels URL without credentials or custom ports.")

    host = parsed.hostname.lower()
    if host in SHARE_HOSTS:
        match = _SHARE_PATH_RE.fullmatch(parsed.path)
        if match is None:
            raise ValueError("Unsupported WeChat URL path; expected weixin.qq.com/sph/<id>.")
        share_code = match.group(1)
        return ChannelsUrlInfo(
            kind="share",
            canonical_url=f"https://weixin.qq.com/sph/{share_code}",
            share_code=share_code,
        )

    if host in CHANNELS_HOSTS:
        match = _FEED_PATH_RE.fullmatch(parsed.path)
        if match is None:
            raise ValueError("Unsupported channels.weixin.qq.com URL path.")
        query_map = parse_qs(parsed.query, keep_blank_values=False)
        share_code = _first_query(query_map, "sph", "share_code", "shareCode")
        object_id = _first_query(query_map, "oid", "objectId", "object_id")
        object_nonce_id = _first_query(query_map, "nid", "objectNonceId", "object_nonce_id", "nonce_id")
        export_id = _first_query(query_map, "eid", "exportId", "export_id") or match.group(1)
        general_token = _first_query(query_map, "token", "generalToken", "general_token")
        if not share_code and not (object_id and object_nonce_id) and not export_id:
            raise ValueError("WeChat Channels URL does not identify a feed.")
        canonical = urlunsplit(("https", "channels.weixin.qq.com", parsed.path.rstrip("/") or "/", "", ""))
        return ChannelsUrlInfo(
            kind="feed",
            canonical_url=canonical,
            share_code=share_code,
            object_id=object_id,
            object_nonce_id=object_nonce_id,
            export_id=export_id,
            general_token=general_token,
        )

    raise ValueError("URL host is not a supported WeChat Channels domain.")


def is_weixin_channels_url(url: str) -> bool:
    """Return True if ``url`` is a supported WeChat Channels share or feed link."""
    try:
        parse_channels_url(url)
    except ValueError:
        return False
    return True


def validate_api_url(
    url: str,
    *,
    allow_loopback: bool = False,
    expected_hosts: frozenset[str] = ALLOWED_API_HOSTS,
) -> str:
    """Enforce strict SSRF allowlist on WeChat Channels / Yuanbao API URLs."""
    if not isinstance(url, str):
        raise ValueError("API URL must be a string.")
    raw = url.strip()
    if not raw or _has_control_chars(raw):
        raise ValueError("API URL is empty or contains control characters.")

    parsed = urlsplit(raw)
    if parsed.username is not None or parsed.password is not None:
        raise ValueError("API URL must not contain embedded credentials.")
    if parsed.query:
        raise ValueError("API URL must not contain a query string.")
    if parsed.fragment:
        raise ValueError("API URL must not contain a fragment.")
    host = (parsed.hostname or "").lower()
    if not host:
        raise ValueError("API URL is missing a hostname.")

    allowed = expected_hosts & ALLOWED_API_HOSTS
    if host in allowed:
        if parsed.scheme != "https" or parsed.port not in {None, 443}:
            raise ValueError("Production API endpoints must use https on the default port.")
        return raw

    if allow_loopback and host in LOOPBACK_HOSTS:
        if parsed.scheme not in {"http", "https"}:
            raise ValueError("Loopback API URL must use http or https.")
        return raw

    raise ValueError(f"Disallowed API host: {host!r}.")


def _validate_media_url(url: Any, *, allow_loopback: bool = False) -> str | None:
    if not isinstance(url, str):
        return None
    raw = url.strip()
    if not raw or _has_control_chars(raw):
        return None
    parsed = urlsplit(raw)
    if parsed.username is not None or parsed.password is not None:
        return None
    host = (parsed.hostname or "").lower()
    if not host:
        return None

    if allow_loopback and host in LOOPBACK_HOSTS:
        return raw if parsed.scheme in {"http", "https"} else None

    if parsed.scheme != "https":
        return None
    try:
        addr = ipaddress.ip_address(host)
    except ValueError:
        if host == "localhost" or host.endswith(".local") or host.endswith(".internal"):
            return None
        return raw

    mapped = getattr(addr, "ipv4_mapped", None)
    if mapped is not None:
        addr = mapped

    if __package__:
        from . import web_article
    else:
        import web_article  # type: ignore[no-redef]
    if web_article._is_fake_ip_dns_address(str(addr)) and web_article._fake_ip_proxy_active():
        return raw

    if (
        addr.is_private
        or addr.is_loopback
        or addr.is_link_local
        or addr.is_multicast
        or addr.is_reserved
        or addr.is_unspecified
    ):
        return None
    return raw


def _validate_cookie_value(name: str, value: str) -> str:
    cleaned = value.strip()
    if not cleaned or _has_control_chars(cleaned) or ";" in cleaned or any(ch.isspace() for ch in cleaned):
        raise ChannelsAuthRequiredError(
            f"Provided Yuanbao {name} cookie contains invalid characters."
        )
    return cleaned


def _validate_hy_token(hy_token: str | None) -> str:
    if hy_token is None or not isinstance(hy_token, str) or not hy_token.strip():
        raise ChannelsAuthRequiredError(
            "WeChat Channels share-code resolution requires a caller-supplied Yuanbao hy_token cookie."
        )
    return _validate_cookie_value("hy_token", hy_token)


def _build_yuanbao_cookie_header(
    hy_token: str | Mapping[str, Any] | None,
    *,
    hy_user: str | None = None,
    hy_source: str | None = None,
    cookies: Mapping[str, Any] | None = None,
) -> tuple[str, tuple[str, ...]]:
    """Build Yuanbao Cookie header containing hy_token plus hy_user/hy_source when supplied."""
    merged: dict[str, str] = {}
    if isinstance(cookies, Mapping):
        for k, v in cookies.items():
            if isinstance(k, str) and isinstance(v, str) and v.strip():
                merged[k.strip()] = v.strip()
    if isinstance(hy_token, Mapping):
        for k, v in hy_token.items():
            if isinstance(k, str) and isinstance(v, str) and v.strip():
                merged[k.strip()] = v.strip()
        raw_token: str | None = merged.get("hy_token")
    else:
        raw_token = hy_token if hy_token is not None else merged.get("hy_token")

    token = _validate_hy_token(raw_token)
    parts = [f"hy_token={token}"]
    secrets_list = [token]

    raw_user = hy_user if hy_user is not None else merged.get("hy_user")
    if isinstance(raw_user, str) and raw_user.strip():
        user_val = _validate_cookie_value("hy_user", raw_user)
        parts.append(f"hy_user={user_val}")
        secrets_list.append(user_val)

    raw_source = hy_source if hy_source is not None else merged.get("hy_source")
    if isinstance(raw_source, str) and raw_source.strip():
        source_val = _validate_cookie_value("hy_source", raw_source)
        parts.append(f"hy_source={source_val}")
        secrets_list.append(source_val)

    return "; ".join(parts), tuple(secrets_list)


def _build_default_opener() -> Any:
    return build_opener(_NoRedirectHandler())


def check_yuanbao_account(
    cookies: Mapping[str, Any],
    *,
    base_url: str = DEFAULT_YUANBAO_BASE,
    opener: Any | None = None,
    allow_loopback: bool = False,
    timeout: float = 8.0,
) -> str:
    """Ask Yuanbao who these cookies belong to: ``valid``, ``guest``, ``invalid`` or ``unverified``.

    Yuanbao gives visitors a guest identity with the same three cookies as a real
    sign-in, so having the cookies does not mean anyone scanned the QR code.
    """
    try:
        cookie_header, _ = _build_yuanbao_cookie_header(None, cookies=cookies)
    except ChannelsAuthRequiredError:
        return "invalid"
    url = validate_api_url(base_url.rstrip("/") + YUANBAO_ACCOUNT_PATH, allow_loopback=allow_loopback)
    request = Request(url, headers={
        "Accept": "application/json",
        "Cookie": cookie_header,
        "Referer": DEFAULT_YUANBAO_BASE + "/",
        "User-Agent": DEFAULT_USER_AGENT,
    })
    http_opener = opener if opener is not None else _build_default_opener()
    try:
        with http_opener.open(request, timeout=timeout) as response:
            data = json.loads(response.read(MAX_API_RESPONSE_BYTES).decode("utf-8"))
    except HTTPError as error:
        status = error.code
        error.close()
        return "invalid" if status == 401 else "unverified"
    except (URLError, HTTPException, OSError, ValueError):
        return "unverified"
    if not isinstance(data, dict):
        return "unverified"
    anonymous = data.get("AnonUser")
    if data.get("userType") == "anonUser" or (isinstance(anonymous, dict) and anonymous.get("isAnon") is True):
        return "guest"
    return "valid" if data.get("userId") and data.get("userType") else "unverified"


def _post_json(
    url: str,
    payload: Mapping[str, Any],
    *,
    headers: Mapping[str, str],
    opener: Any | None,
    allow_loopback: bool,
    timeout: float,
    expected_hosts: frozenset[str] = ALLOWED_API_HOSTS,
    secrets: Iterable[str] = (),
) -> dict[str, Any]:
    validated_url = validate_api_url(
        url, allow_loopback=allow_loopback, expected_hosts=expected_hosts
    )
    body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    req_headers = {
        "Content-Type": "application/json",
        "Accept": "application/json",
        "User-Agent": DEFAULT_USER_AGENT,
        **headers,
    }
    request = Request(validated_url, data=body, headers=req_headers, method="POST")
    http_opener = opener if opener is not None else _build_default_opener()
    redacted_endpoint = redact_channels_text(validated_url, secrets=secrets)

    try:
        with http_opener.open(request, timeout=timeout) as response:
            status = getattr(response, "status", None) or getattr(response, "code", 200)
            if 300 <= status < 400:
                raise ChannelsApiError(
                    f"Unexpected HTTP redirect ({status}) from {redacted_endpoint}."
                )
            raw_bytes = response.read(MAX_API_RESPONSE_BYTES + 1)
    except HTTPError as error:
        status = getattr(error, "code", 0)
        try:
            error.close()
        except Exception:
            pass
        if status in {401, 403}:
            raise ChannelsAuthRequiredError(
                f"Authentication failed (HTTP {status}) at {redacted_endpoint}; refresh hy_token."
            ) from None
        if status == 404:
            raise ChannelsNotFoundError(
                f"WeChat Channels feed was not found (HTTP 404) at {redacted_endpoint}."
            ) from None
        raise ChannelsApiError(
            f"WeChat Channels API returned HTTP {status} from {redacted_endpoint}."
        ) from None
    except (URLError, HTTPException, TimeoutError, OSError) as error:
        reason = redact_channels_text(str(error), secrets=secrets)
        raise ChannelsApiError(
            f"Request to {redacted_endpoint} failed: {reason}"
        ) from None

    if len(raw_bytes) > MAX_API_RESPONSE_BYTES:
        raise ChannelsApiError(
            f"Response from {redacted_endpoint} exceeded {MAX_API_RESPONSE_BYTES} bytes."
        )

    try:
        data = json.loads(raw_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise ChannelsApiError(
            f"API at {redacted_endpoint} returned non-JSON or invalid UTF-8 content."
        ) from None

    if not isinstance(data, dict):
        raise ChannelsApiError(
            f"API at {redacted_endpoint} returned unexpected JSON root type {type(data).__name__}."
        )
    return data


def _check_api_error(
    data: Mapping[str, Any], *, source: str, secrets: Iterable[str] = ()
) -> None:
    code = None
    for key in ("errCode", "errcode", "code", "ret"):
        val = data.get(key)
        if isinstance(val, int) and not isinstance(val, bool):
            code = val
            break

    msg = ""
    for key in ("errMsg", "errmsg", "message", "msg"):
        val = data.get(key)
        if isinstance(val, str) and val.strip():
            msg = val.strip()
            break

    if code is None or code == 0:
        return

    lower_msg = msg.lower()
    if code in _AUTH_ERROR_CODES or any(kw in lower_msg for kw in _AUTH_KEYWORDS):
        raise ChannelsAuthRequiredError(
            f"{source} rejected credentials (code {code}); supply a fresh hy_token cookie."
        )
    if code in _NOT_FOUND_ERROR_CODES or any(kw in lower_msg for kw in _NOT_FOUND_KEYWORDS):
        raise ChannelsNotFoundError(
            f"WeChat Channels feed is unavailable or deleted ({source} code {code})."
        )
    safe_msg = redact_channels_text(msg, secrets=secrets)
    detail = f": {safe_msg}" if safe_msg else ""
    raise ChannelsApiError(f"{source} API error (code {code}){detail}")


def _extract_nonempty_str(mapping: Mapping[str, Any], *keys: str) -> str | None:
    for key in keys:
        value = mapping.get(key)
        if isinstance(value, str):
            stripped = value.strip()
            if stripped:
                return stripped
    return None


def _extract_positive_int(mapping: Mapping[str, Any], *keys: str) -> int | None:
    for key in keys:
        value = mapping.get(key)
        if isinstance(value, bool) or value is None:
            continue
        if isinstance(value, int):
            if value > 0:
                return value
        elif isinstance(value, float):
            if value > 0:
                return int(value)
        elif isinstance(value, str) and value.strip().isdigit():
            parsed = int(value.strip())
            if parsed > 0:
                return parsed
    return None


def compute_stable_dedup_id(
    author: str, created_at: int | None, *, fallback_id: str = ""
) -> str:
    """Compute a stable deduplication ID across varying WeChat Channels short codes."""
    author_norm = " ".join(author.strip().lower().split()) if isinstance(author, str) else ""
    if author_norm and isinstance(created_at, int) and not isinstance(created_at, bool) and created_at > 0:
        seed = f"weixin_channels:{author_norm}:{created_at}"
    elif fallback_id.strip():
        seed = f"weixin_channels:id:{fallback_id.strip()}"
    else:
        seed = f"weixin_channels:author:{author_norm or 'unknown'}"
    digest = hashlib.sha256(seed.encode("utf-8")).hexdigest()[:20]
    return f"wxch_{digest}"


def exchange_share_code(
    share_code: str,
    *,
    hy_token: str | Mapping[str, Any] | None = None,
    hy_user: str | None = None,
    hy_source: str | None = None,
    cookies: Mapping[str, Any] | None = None,
    opener: Any | None = None,
    yuanbao_base_url: str = DEFAULT_YUANBAO_BASE,
    allow_loopback: bool = False,
    timeout: float = 20.0,
) -> tuple[str, str]:
    """Exchange a ``/sph/<share_code>`` ID for ``(export_id, general_token)`` via Yuanbao."""
    if not isinstance(share_code, str) or not re.fullmatch(r"[A-Za-z0-9_-]{4,64}", share_code.strip()):
        raise ValueError("Invalid WeChat Channels share code.")
    code = share_code.strip()
    cookie_header, secrets_tuple = _build_yuanbao_cookie_header(
        hy_token,
        hy_user=hy_user,
        hy_source=hy_source,
        cookies=cookies,
    )

    endpoint = f"{yuanbao_base_url.rstrip('/')}{YUANBAO_PARSE_PATH}"
    data = _post_json(
        endpoint,
        {
            "type": "video_channel_url",
            "url": f"https://weixin.qq.com/sph/{code}",
            "scene": 1,
        },
        headers={
            "Cookie": cookie_header,
            "Origin": yuanbao_base_url.rstrip("/"),
            "Referer": f"{yuanbao_base_url.rstrip('/')}/",
        },
        opener=opener,
        allow_loopback=allow_loopback,
        timeout=timeout,
        expected_hosts=frozenset({"yuanbao.tencent.com"}),
        secrets=secrets_tuple,
    )
    _check_api_error(data, source="Yuanbao", secrets=secrets_tuple)

    inner = data.get("data") if isinstance(data.get("data"), Mapping) else data

    # Primary live Yuanbao response: data.playable_url?token=...&eid=...
    playable_url = _extract_nonempty_str(inner, "playable_url", "playableUrl")
    export_id: str | None = None
    general_token: str | None = None
    if playable_url:
        parsed_playable = urlsplit(playable_url)
        query_map = parse_qs(parsed_playable.query, keep_blank_values=False)
        general_token = _first_query(query_map, "token", "generalToken", "general_token")
        export_id = _first_query(query_map, "eid", "exportId", "export_id")

    if not export_id:
        export_id = _extract_nonempty_str(
            inner, "wx_export_id", "exportId", "export_id", "objectId", "object_id", "oid"
        )
    if not general_token:
        general_token = _extract_nonempty_str(
            inner, "generalToken", "general_token", "token", "objectNonceId", "object_nonce_id", "nonce_id", "nid"
        )

    if not export_id or not general_token:
        raise ChannelsApiError(
            "Yuanbao parse response did not include playable_url (eid and token)."
        )
    return export_id, general_token


def fetch_feed_info(
    export_id: str,
    general_token: str,
    *,
    opener: Any | None = None,
    channels_base_url: str = DEFAULT_CHANNELS_BASE,
    allow_loopback: bool = False,
    timeout: float = 20.0,
) -> dict[str, Any]:
    """Query ``channels.weixin.qq.com/finder-preview/api/feed/get_feed_info``."""
    if not isinstance(export_id, str) or not export_id.strip():
        raise ValueError("export_id must be a non-empty string.")
    if not isinstance(general_token, str) or not general_token.strip():
        raise ValueError("general_token must be a non-empty string.")

    eid = export_id.strip()
    token = general_token.strip()
    base = channels_base_url.rstrip("/")
    endpoint = f"{base}{CHANNELS_FEED_INFO_PATH}"
    data = _post_json(
        endpoint,
        {"baseReq": {"generalToken": token}, "exportId": eid},
        headers={
            "Origin": base,
            "Referer": f"{base}{CHANNELS_FEED_REFERER_PATH}",
        },
        opener=opener,
        allow_loopback=allow_loopback,
        timeout=timeout,
        expected_hosts=frozenset({"channels.weixin.qq.com"}),
        secrets=(token,),
    )
    _check_api_error(data, source="WeChat Channels", secrets=(token,))
    return data


def _normalize_video_codec(*hints: Any) -> str:
    combined = " ".join(str(h).lower() for h in hints if h is not None)
    if any(tok in combined for tok in ("h265", "hevc", "hvc1", "hev1", "x265")):
        return "h265"
    if any(tok in combined for tok in ("h264", "avc", "x264")):
        return "h264"
    if any(tok in combined for tok in ("av01", "av1")):
        return "av1"
    return "unknown"


def _parse_video_candidates(
    media_items: list[Mapping[str, Any]], *, allow_loopback: bool
) -> list[ChannelsVideoFormat]:
    candidates: list[ChannelsVideoFormat] = []
    seen_urls: set[str] = set()

    def _add(
        raw_url: Any,
        *,
        format_id: str,
        codec: str,
        width: int | None,
        height: int | None,
        bitrate_kbps: int | None,
        filesize_bytes: int | None,
        file_format: str | None,
        decode_key: str | None,
    ) -> None:
        safe_url = _validate_media_url(raw_url, allow_loopback=allow_loopback)
        if not safe_url or safe_url in seen_urls:
            return
        seen_urls.add(safe_url)
        candidates.append(
            ChannelsVideoFormat(
                url=safe_url,
                format_id=format_id,
                codec=codec,
                width=width,
                height=height,
                bitrate_kbps=bitrate_kbps,
                filesize_bytes=filesize_bytes,
                file_format=file_format,
                decode_key=decode_key,
            )
        )

    for idx, item in enumerate(media_items):
        base_url = _extract_nonempty_str(item, "url", "videoUrl", "video_url")
        url_token = _extract_nonempty_str(item, "urlToken", "url_token")
        base_decode_key = _extract_nonempty_str(item, "decodeKey", "decode_key")
        base_width = _extract_positive_int(item, "width")
        base_height = _extract_positive_int(item, "height")
        base_size = _extract_positive_int(item, "fileSize", "file_size", "size")
        base_bitrate = _extract_positive_int(item, "videoBitrate", "bitrate")

        specs = item.get("spec")
        if isinstance(specs, list):
            for s_idx, spec in enumerate(specs):
                if not isinstance(spec, Mapping):
                    continue
                file_format = _extract_nonempty_str(spec, "fileFormat", "file_format", "format")
                spec_url = _extract_nonempty_str(spec, "url", "videoUrl", "video_url")
                if not spec_url and base_url and file_format:
                    sep = "&" if "?" in base_url else "?"
                    spec_url = f"{base_url}{url_token or ''}{sep}X-snsvideoflag={file_format}"
                codec = _normalize_video_codec(
                    spec.get("codingFormat"),
                    spec.get("codec"),
                    file_format,
                    spec.get("vcodec"),
                )
                width = _extract_positive_int(spec, "width") or base_width
                height = _extract_positive_int(spec, "height") or base_height
                bitrate_raw = _extract_positive_int(spec, "videoBitrate", "bitrate", "bitRate")
                bitrate_kbps = (
                    bitrate_raw // 1000
                    if bitrate_raw is not None and bitrate_raw >= 10_000
                    else bitrate_raw
                )
                size_bytes = _extract_positive_int(spec, "fileSize", "file_size", "size")
                fmt_id = file_format or f"spec_{idx}_{s_idx}"
                _add(
                    spec_url,
                    format_id=fmt_id,
                    codec=codec,
                    width=width,
                    height=height,
                    bitrate_kbps=bitrate_kbps,
                    filesize_bytes=size_bytes,
                    file_format=file_format,
                    decode_key=_extract_nonempty_str(spec, "decodeKey", "decode_key") or base_decode_key,
                )

        if base_url:
            full_base_url = f"{base_url}{url_token}" if url_token else base_url
            bitrate_kbps = (
                base_bitrate // 1000
                if base_bitrate is not None and base_bitrate >= 10_000
                else base_bitrate
            )
            _add(
                full_base_url,
                format_id=f"primary_{idx}",
                codec=_normalize_video_codec(item.get("codingFormat"), item.get("codec"), "h264"),
                width=base_width,
                height=base_height,
                bitrate_kbps=bitrate_kbps,
                filesize_bytes=base_size,
                file_format=_extract_nonempty_str(item, "fileFormat", "file_format"),
                decode_key=base_decode_key,
            )

    codec_rank = {"h265": 2, "h264": 2, "av1": 1, "unknown": 0}
    candidates.sort(
        key=lambda f: (
            f.height or 0,
            f.width or 0,
            f.bitrate_kbps or 0,
            f.filesize_bytes or 0,
            codec_rank.get(f.codec, 0),
        ),
        reverse=True,
    )
    return candidates


def _parse_photo_items(
    media_items: list[Mapping[str, Any]], *, allow_loopback: bool
) -> list[ChannelsPhotoItem]:
    photos: list[ChannelsPhotoItem] = []
    seen_urls: set[str] = set()
    for item in media_items:
        raw_url = _extract_nonempty_str(item, "url", "imageUrl", "image_url", "fullThumbUrl", "thumbUrl")
        url_token = _extract_nonempty_str(item, "urlToken", "url_token")
        if raw_url and url_token:
            raw_url = f"{raw_url}{url_token}"
        safe_url = _validate_media_url(raw_url, allow_loopback=allow_loopback)
        if not safe_url or safe_url in seen_urls:
            continue
        seen_urls.add(safe_url)
        photos.append(
            ChannelsPhotoItem(
                index=len(photos) + 1,
                url=safe_url,
                width=_extract_positive_int(item, "width"),
                height=_extract_positive_int(item, "height"),
            )
        )
    return photos


def _parse_feed_info_videos(
    feed_info: Mapping[str, Any], *, allow_loopback: bool
) -> list[ChannelsVideoFormat]:
    """Extract h264VideoInfo, h265VideoInfo, and videoUrl fallback from live feedInfo."""
    candidates: list[ChannelsVideoFormat] = []
    seen_urls: set[str] = set()

    def _add_candidate(
        raw_url: Any,
        *,
        format_id: str,
        codec: str,
        width: int | None = None,
        height: int | None = None,
        bitrate_kbps: int | None = None,
        filesize_bytes: int | None = None,
        file_format: str | None = None,
        decode_key: str | None = None,
    ) -> None:
        safe_url = _validate_media_url(raw_url, allow_loopback=allow_loopback)
        if not safe_url or safe_url in seen_urls:
            return
        seen_urls.add(safe_url)
        candidates.append(
            ChannelsVideoFormat(
                url=safe_url,
                format_id=format_id,
                codec=codec,
                width=width,
                height=height,
                bitrate_kbps=bitrate_kbps,
                filesize_bytes=filesize_bytes,
                file_format=file_format,
                decode_key=decode_key,
            )
        )

    def _parse_video_info_block(block: Any, *, default_codec: str, default_id: str) -> None:
        if isinstance(block, str):
            _add_candidate(block, format_id=default_id, codec=default_codec)
            return
        if not isinstance(block, Mapping):
            return
        raw_url = _extract_nonempty_str(block, "videoUrl", "video_url", "url")
        url_token = _extract_nonempty_str(block, "urlToken", "url_token")
        if raw_url and url_token:
            raw_url = f"{raw_url}{url_token}"
        bitrate_raw = _extract_positive_int(block, "videoBitrate", "bitrate", "bitRate")
        bitrate_kbps = (
            bitrate_raw // 1000
            if bitrate_raw is not None and bitrate_raw >= 10_000
            else bitrate_raw
        )
        file_format = _extract_nonempty_str(block, "fileFormat", "file_format", "format")
        codec = _normalize_video_codec(
            block.get("codingFormat"),
            block.get("codec"),
            file_format,
            default_codec,
        )
        _add_candidate(
            raw_url,
            format_id=file_format or default_id,
            codec=codec,
            width=_extract_positive_int(block, "width"),
            height=_extract_positive_int(block, "height"),
            bitrate_kbps=bitrate_kbps,
            filesize_bytes=_extract_positive_int(block, "fileSize", "file_size", "size"),
            file_format=file_format,
            decode_key=_extract_nonempty_str(block, "decodeKey", "decode_key"),
        )

    _parse_video_info_block(feed_info.get("h264VideoInfo"), default_codec="h264", default_id="h264")
    _parse_video_info_block(feed_info.get("h265VideoInfo"), default_codec="h265", default_id="h265")

    fallback_url = _extract_nonempty_str(feed_info, "videoUrl", "video_url")
    if fallback_url:
        bitrate_raw = _extract_positive_int(feed_info, "videoBitrate", "bitrate", "bitRate")
        bitrate_kbps = (
            bitrate_raw // 1000
            if bitrate_raw is not None and bitrate_raw >= 10_000
            else bitrate_raw
        )
        _add_candidate(
            fallback_url,
            format_id="video_default",
            codec=_normalize_video_codec(feed_info.get("codingFormat"), feed_info.get("codec"), "h264"),
            width=_extract_positive_int(feed_info, "width"),
            height=_extract_positive_int(feed_info, "height"),
            bitrate_kbps=bitrate_kbps,
            filesize_bytes=_extract_positive_int(feed_info, "fileSize", "file_size", "size"),
            file_format=_extract_nonempty_str(feed_info, "fileFormat", "file_format"),
            decode_key=_extract_nonempty_str(feed_info, "decodeKey", "decode_key"),
        )

    codec_rank = {"h265": 2, "h264": 2, "av1": 1, "unknown": 0}
    candidates.sort(
        key=lambda f: (
            f.height or 0,
            f.width or 0,
            f.bitrate_kbps or 0,
            f.filesize_bytes or 0,
            codec_rank.get(f.codec, 0),
        ),
        reverse=True,
    )
    return candidates


def _parse_pic_info_items(
    pic_info: Any, *, allow_loopback: bool
) -> list[ChannelsPhotoItem]:
    """Extract gallery photos from live feedInfo.picInfo (list of dicts/URLs or mapping)."""
    if pic_info is None:
        return []
    entries: list[Any]
    if isinstance(pic_info, list):
        entries = pic_info
    elif isinstance(pic_info, Mapping):
        nested = pic_info.get("list") or pic_info.get("pics") or pic_info.get("images")
        entries = nested if isinstance(nested, list) else [pic_info]
    else:
        return []

    photos: list[ChannelsPhotoItem] = []
    seen_urls: set[str] = set()
    for entry in entries:
        width: int | None = None
        height: int | None = None
        if isinstance(entry, str):
            raw_url: str | None = entry
        elif isinstance(entry, Mapping):
            raw_url = _extract_nonempty_str(
                entry, "url", "picUrl", "pic_url", "imgUrl", "img_url", "imageUrl", "image_url", "fullThumbUrl", "thumbUrl"
            )
            url_token = _extract_nonempty_str(entry, "urlToken", "url_token")
            if raw_url and url_token:
                raw_url = f"{raw_url}{url_token}"
            width = _extract_positive_int(entry, "width")
            height = _extract_positive_int(entry, "height")
        else:
            continue
        safe_url = _validate_media_url(raw_url, allow_loopback=allow_loopback)
        if not safe_url or safe_url in seen_urls:
            continue
        seen_urls.add(safe_url)
        photos.append(
            ChannelsPhotoItem(
                index=len(photos) + 1,
                url=safe_url,
                width=width,
                height=height,
            )
        )
    return photos


def parse_feed_payload(
    payload: Mapping[str, Any],
    *,
    canonical_url: str,
    share_code: str | None = None,
    allow_loopback: bool = False,
) -> ChannelsFeed:
    """Parse a ``get_feed_info`` response payload into a normalized ``ChannelsFeed``."""
    if not isinstance(payload, Mapping):
        raise ChannelsApiError("Feed payload must be a JSON object.")

    root: Mapping[str, Any] = payload
    data_node = root.get("data")
    if isinstance(data_node, Mapping):
        root = data_node

    # Live finder-preview response: data.feedInfo + data.authorInfo (+ optional data.sceneInfo)
    feed_info_node = root.get("feedInfo")
    if isinstance(feed_info_node, Mapping):
        author_node = root.get("authorInfo")
        author_map: Mapping[str, Any] = author_node if isinstance(author_node, Mapping) else {}
        scene_node = root.get("sceneInfo")
        scene_map: Mapping[str, Any] = scene_node if isinstance(scene_node, Mapping) else {}

        author = (
            _extract_nonempty_str(author_map, "nickname", "name")
            or _extract_nonempty_str(feed_info_node, "nickname", "author", "authorName")
            or ""
        )
        author_id = (
            _extract_nonempty_str(author_map, "username", "finderUsername", "id")
            or _extract_nonempty_str(feed_info_node, "username", "authorId")
        )
        description = _extract_nonempty_str(feed_info_node, "description", "desc") or ""
        explicit_title = _extract_nonempty_str(feed_info_node, "title")
        title = explicit_title or (description.splitlines()[0].strip() if description else "")
        created_at = _extract_positive_int(
            feed_info_node, "createtime", "createTime", "created_at", "timestamp"
        )
        feed_id = (
            _extract_nonempty_str(feed_info_node, "id", "objectId", "object_id", "exportId")
            or share_code
            or _extract_nonempty_str(scene_map, "dynamicExportId", "exportId")
            or ""
        )
        dedup_id = compute_stable_dedup_id(
            author_id or author,
            created_at,
            fallback_id=feed_id or canonical_url,
        )
        cover_url = _validate_media_url(
            _extract_nonempty_str(feed_info_node, "coverUrl", "cover_url", "thumbUrl"),
            allow_loopback=allow_loopback,
        )
        like_count_fmt = _extract_nonempty_str(feed_info_node, "likeCountFmt")
        fav_count_fmt = _extract_nonempty_str(feed_info_node, "favCountFmt")
        comment_count_fmt = _extract_nonempty_str(feed_info_node, "commentCountFmt")
        forward_count_fmt = _extract_nonempty_str(feed_info_node, "forwardCountFmt")

        media_type_int = _extract_positive_int(feed_info_node, "mediaType", "media_type")
        photos = tuple(_parse_pic_info_items(feed_info_node.get("picInfo"), allow_loopback=allow_loopback))
        video_formats = tuple(_parse_feed_info_videos(feed_info_node, allow_loopback=allow_loopback))

        is_gallery = (media_type_int == 2 and bool(photos)) or (bool(photos) and not video_formats)
        if is_gallery:
            return ChannelsFeed(
                feed_id=feed_id or dedup_id,
                dedup_id=dedup_id,
                title=title,
                description=description,
                author=author,
                author_id=author_id,
                created_at=created_at,
                media_type="gallery",
                cover_url=cover_url or photos[0].url,
                photos=photos,
                video_formats=(),
                canonical_url=canonical_url,
                share_code=share_code,
                like_count_fmt=like_count_fmt,
                fav_count_fmt=fav_count_fmt,
                comment_count_fmt=comment_count_fmt,
                forward_count_fmt=forward_count_fmt,
            )
        if not video_formats:
            raise ChannelsApiError("WeChat Channels feedInfo contained no valid video or photo URLs.")
        return ChannelsFeed(
            feed_id=feed_id or dedup_id,
            dedup_id=dedup_id,
            title=title,
            description=description,
            author=author,
            author_id=author_id,
            created_at=created_at,
            media_type="video",
            cover_url=cover_url,
            photos=(),
            video_formats=video_formats,
            canonical_url=canonical_url,
            share_code=share_code,
            like_count_fmt=like_count_fmt,
            fav_count_fmt=fav_count_fmt,
            comment_count_fmt=comment_count_fmt,
            forward_count_fmt=forward_count_fmt,
        )

    # Legacy object/objectDesc/media fallback schema
    obj = root.get("object") or root.get("feed") or root
    if not isinstance(obj, Mapping):
        raise ChannelsApiError("WeChat Channels feed payload is missing the feed object.")

    desc_node = obj.get("objectDesc")
    desc_map: Mapping[str, Any] = desc_node if isinstance(desc_node, Mapping) else {}
    contact_node = obj.get("contact")
    contact_map: Mapping[str, Any] = contact_node if isinstance(contact_node, Mapping) else {}

    author = (
        _extract_nonempty_str(contact_map, "nickname", "name")
        or _extract_nonempty_str(obj, "nickname", "author", "authorName")
        or ""
    )
    author_id = (
        _extract_nonempty_str(contact_map, "username", "finderUsername", "id")
        or _extract_nonempty_str(obj, "username", "authorId")
    )
    description = (
        _extract_nonempty_str(desc_map, "description", "desc")
        or _extract_nonempty_str(obj, "description", "desc")
        or ""
    )
    explicit_title = (
        _extract_nonempty_str(desc_map, "title")
        or _extract_nonempty_str(obj, "title")
    )
    title = explicit_title or (description.splitlines()[0].strip() if description else "")
    created_at = _extract_positive_int(obj, "createtime", "createTime", "created_at", "timestamp")
    feed_id = (
        _extract_nonempty_str(obj, "id", "objectId", "object_id", "exportId")
        or share_code
        or ""
    )
    dedup_id = compute_stable_dedup_id(
        author_id or author,
        created_at,
        fallback_id=feed_id or canonical_url,
    )

    raw_media = desc_map.get("media") if "media" in desc_map else obj.get("media")
    if raw_media is not None and not isinstance(raw_media, list):
        raise ChannelsApiError("WeChat Channels feed 'media' field must be a list.")
    media_items = [item for item in (raw_media or []) if isinstance(item, Mapping)]
    if not media_items:
        raise ChannelsApiError("WeChat Channels feed contained no media entries.")

    cover_url: str | None = _validate_media_url(
        _extract_nonempty_str(obj, "coverUrl", "cover_url")
        or _extract_nonempty_str(desc_map, "coverUrl", "cover_url"),
        allow_loopback=allow_loopback,
    )
    if cover_url is None:
        for item in media_items:
            raw_cover = _extract_nonempty_str(
                item, "coverUrl", "cover_url", "fullThumbUrl", "thumbUrl"
            )
            cover_token = _extract_nonempty_str(item, "coverUrlToken", "thumbUrlToken")
            if raw_cover and cover_token:
                raw_cover = f"{raw_cover}{cover_token}"
            cover_url = _validate_media_url(raw_cover, allow_loopback=allow_loopback)
            if cover_url:
                break

    desc_media_type = _extract_positive_int(desc_map, "mediaType", "media_type")
    first_media_type = _extract_positive_int(media_items[0], "mediaType", "media_type")
    effective_media_type = first_media_type or desc_media_type

    is_gallery = effective_media_type == 2 or (
        effective_media_type != 4
        and all(
            not item.get("spec")
            and not _extract_nonempty_str(item, "videoUrl", "video_url")
            and _extract_nonempty_str(item, "imageUrl", "image_url")
            for item in media_items
        )
    )

    if is_gallery:
        photos = tuple(_parse_photo_items(media_items, allow_loopback=allow_loopback))
        if not photos:
            raise ChannelsApiError("WeChat Channels gallery feed contained no valid photo URLs.")
        return ChannelsFeed(
            feed_id=feed_id or dedup_id,
            dedup_id=dedup_id,
            title=title,
            description=description,
            author=author,
            author_id=author_id,
            created_at=created_at,
            media_type="gallery",
            cover_url=cover_url or photos[0].url,
            photos=photos,
            video_formats=(),
            canonical_url=canonical_url,
            share_code=share_code,
        )

    video_formats = tuple(_parse_video_candidates(media_items, allow_loopback=allow_loopback))
    if not video_formats:
        raise ChannelsApiError("WeChat Channels video feed contained no valid video format URLs.")

    return ChannelsFeed(
        feed_id=feed_id or dedup_id,
        dedup_id=dedup_id,
        title=title,
        description=description,
        author=author,
        author_id=author_id,
        created_at=created_at,
        media_type="video",
        cover_url=cover_url,
        photos=(),
        video_formats=video_formats,
        canonical_url=canonical_url,
        share_code=share_code,
    )


def extract_channels_feed(
    url: str,
    *,
    hy_token: str | Mapping[str, Any] | None = None,
    hy_user: str | None = None,
    hy_source: str | None = None,
    cookies: Mapping[str, Any] | None = None,
    opener: Any | None = None,
    yuanbao_base_url: str = DEFAULT_YUANBAO_BASE,
    channels_base_url: str = DEFAULT_CHANNELS_BASE,
    allow_loopback: bool = False,
    timeout: float = 20.0,
) -> ChannelsFeed:
    """Resolve a WeChat Channels URL via the two-step public web API flow."""
    info = parse_channels_url(url)

    export_id = info.export_id
    general_token = info.general_token
    if not (export_id and general_token):
        if info.object_id and info.object_nonce_id:
            export_id = info.object_id
            general_token = info.object_nonce_id
        elif info.share_code:
            export_id, general_token = exchange_share_code(
                info.share_code,
                hy_token=hy_token,
                hy_user=hy_user,
                hy_source=hy_source,
                cookies=cookies,
                opener=opener,
                yuanbao_base_url=yuanbao_base_url,
                allow_loopback=allow_loopback,
                timeout=timeout,
            )
        else:
            raise ChannelsApiError(
                "Feed URL is missing generalToken/exportId and has no share code to exchange."
            )

    payload = fetch_feed_info(
        export_id,
        general_token,
        opener=opener,
        channels_base_url=channels_base_url,
        allow_loopback=allow_loopback,
        timeout=timeout,
    )
    return parse_feed_payload(
        payload,
        canonical_url=info.canonical_url,
        share_code=info.share_code,
        allow_loopback=allow_loopback,
    )
