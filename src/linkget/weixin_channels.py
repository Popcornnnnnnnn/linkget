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
YUANBAO_PARSE_PATH = "/api/parse"
CHANNELS_FEED_INFO_PATH = "/finder-preview/api/feed/get_feed_info"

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
    r"(?i)\b(hy_token|access_token|refresh_token|auth_token|token|objectNonceId|object_nonce_id|nonce_id|nid|decodeKey|decode_key|sign|signature|key)\s*[:=]\s*[^\s&;,\"'}\]]+"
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
        export_id = _first_query(query_map, "exportId", "export_id") or match.group(1)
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


def _validate_hy_token(hy_token: str | None) -> str:
    if hy_token is None or not isinstance(hy_token, str) or not hy_token.strip():
        raise ChannelsAuthRequiredError(
            "WeChat Channels share-code resolution requires a caller-supplied Yuanbao hy_token cookie."
        )
    token = hy_token.strip()
    if _has_control_chars(token) or ";" in token or " " in token:
        raise ChannelsAuthRequiredError(
            "Provided Yuanbao hy_token cookie contains invalid characters."
        )
    return token


def _build_default_opener() -> Any:
    return build_opener(_NoRedirectHandler())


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
    hy_token: str | None,
    opener: Any | None = None,
    yuanbao_base_url: str = DEFAULT_YUANBAO_BASE,
    allow_loopback: bool = False,
    timeout: float = 20.0,
) -> tuple[str, str]:
    """Exchange a ``/sph/<share_code>`` ID for ``(object_id, object_nonce_id)`` via Yuanbao."""
    if not isinstance(share_code, str) or not re.fullmatch(r"[A-Za-z0-9_-]{4,64}", share_code.strip()):
        raise ValueError("Invalid WeChat Channels share code.")
    code = share_code.strip()
    token = _validate_hy_token(hy_token)

    endpoint = f"{yuanbao_base_url.rstrip('/')}{YUANBAO_PARSE_PATH}"
    data = _post_json(
        endpoint,
        {"url": f"https://weixin.qq.com/sph/{code}", "shareCode": code},
        headers={
            "Cookie": f"hy_token={token}",
            "Origin": yuanbao_base_url.rstrip("/"),
            "Referer": f"{yuanbao_base_url.rstrip('/')}/",
        },
        opener=opener,
        allow_loopback=allow_loopback,
        timeout=timeout,
        expected_hosts=frozenset({"yuanbao.tencent.com"}),
        secrets=(token,),
    )
    _check_api_error(data, source="Yuanbao", secrets=(token,))

    inner = data.get("data") if isinstance(data.get("data"), Mapping) else data
    object_id = _extract_nonempty_str(inner, "objectId", "object_id", "oid", "exportId", "export_id")
    nonce_id = _extract_nonempty_str(inner, "objectNonceId", "object_nonce_id", "nonce_id", "nid")
    if not object_id or not nonce_id:
        raise ChannelsApiError(
            "Yuanbao parse response did not include objectId and objectNonceId."
        )
    return object_id, nonce_id


def fetch_feed_info(
    object_id: str,
    object_nonce_id: str,
    *,
    opener: Any | None = None,
    channels_base_url: str = DEFAULT_CHANNELS_BASE,
    allow_loopback: bool = False,
    timeout: float = 20.0,
) -> dict[str, Any]:
    """Query ``channels.weixin.qq.com/finder-preview/api/feed/get_feed_info``."""
    if not isinstance(object_id, str) or not object_id.strip():
        raise ValueError("object_id must be a non-empty string.")
    if not isinstance(object_nonce_id, str) or not object_nonce_id.strip():
        raise ValueError("object_nonce_id must be a non-empty string.")

    oid = object_id.strip()
    nid = object_nonce_id.strip()
    endpoint = f"{channels_base_url.rstrip('/')}{CHANNELS_FEED_INFO_PATH}"
    data = _post_json(
        endpoint,
        {"objectId": oid, "objectNonceId": nid},
        headers={
            "Origin": channels_base_url.rstrip("/"),
            "Referer": f"{channels_base_url.rstrip('/')}/",
        },
        opener=opener,
        allow_loopback=allow_loopback,
        timeout=timeout,
        expected_hosts=frozenset({"channels.weixin.qq.com"}),
        secrets=(nid,),
    )
    _check_api_error(data, source="WeChat Channels", secrets=(nid,))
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
    hy_token: str | None = None,
    opener: Any | None = None,
    yuanbao_base_url: str = DEFAULT_YUANBAO_BASE,
    channels_base_url: str = DEFAULT_CHANNELS_BASE,
    allow_loopback: bool = False,
    timeout: float = 20.0,
) -> ChannelsFeed:
    """Resolve a WeChat Channels URL via the two-step public web API flow."""
    info = parse_channels_url(url)

    object_id = info.object_id
    object_nonce_id = info.object_nonce_id
    if not (object_id and object_nonce_id):
        if info.share_code:
            object_id, object_nonce_id = exchange_share_code(
                info.share_code,
                hy_token=hy_token,
                opener=opener,
                yuanbao_base_url=yuanbao_base_url,
                allow_loopback=allow_loopback,
                timeout=timeout,
            )
        else:
            raise ChannelsApiError(
                "Feed URL is missing objectNonceId and has no share code to exchange."
            )

    payload = fetch_feed_info(
        object_id,
        object_nonce_id,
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
