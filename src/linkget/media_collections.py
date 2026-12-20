"""Collections, playlists, channels, favorites, and mixes (G13)."""
from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import time
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, quote, urlencode, urlsplit
from urllib.request import Request, urlopen

if __package__:
    from .runtime import check_batch_cancelled, run_process
else:
    from runtime import check_batch_cancelled, run_process

__all__ = [
    "BILIBILI_API_BASE",
    "DOUYIN_API_BASE",
    "DOUYIN_MAX_ITEMS",
    "ClassifiedCollection",
    "CollectionAuthError",
    "CollectionEntry",
    "CollectionError",
    "CollectionListing",
    "CollectionRateLimitError",
    "CollectionSource",
    "classify_collection_url",
    "extract_bilibili_video_id",
    "extract_wbi_keys",
    "fetch_bilibili_favlist",
    "fetch_bilibili_multi_p",
    "fetch_bilibili_pagelist",
    "fetch_bilibili_season_series",
    "fetch_bilibili_space_uploads",
    "fetch_bilibili_watchlater",
    "fetch_douyin_collection",
    "fetch_ytdlp_flat_playlist",
    "filter_collection_entries",
    "sign_wbi_params",
]

BILIBILI_API_BASE = "https://api.bilibili.com"
DOUYIN_API_BASE = "https://www.douyin.com"
DOUYIN_MAX_ITEMS = 1000
DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/132.0.0.0 Safari/537.36"
)

_ALLOWED_API_HOSTS = frozenset({
    "api.bilibili.com",
    "space.bilibili.com",
    "www.bilibili.com",
    "www.douyin.com",
    "m.douyin.com",
})

# Public WBI mixin permutation table (64 indices; first 32 characters form the mixin key).
_WBI_MIXIN_KEY_ENC_TAB: tuple[int, ...] = (
    46, 47, 18, 2, 53, 8, 23, 32, 15, 50, 10, 31, 58, 3, 45, 35,
    27, 43, 5, 49, 33, 9, 42, 19, 29, 28, 14, 39, 12, 38, 41, 13,
    37, 48, 7, 16, 24, 55, 40, 61, 26, 17, 0, 1, 60, 51, 30, 4,
    22, 25, 54, 21, 56, 59, 6, 63, 57, 62, 11, 36, 20, 34, 44, 52,
)

_WBI_FILTER_CHARS = str.maketrans("", "", "!'()*")
_BILIBILI_RATE_LIMIT_CODES = frozenset({-412, -509, -799})
_BILIBILI_AUTH_CODES = frozenset({-101, 11009, 11010})
_REDACT_PATTERNS = (
    re.compile(r"([?&](?:SESSDATA|bili_jct|access_token|refresh_token|w_rid|cookie|token)=)[^&#\s]+", re.IGNORECASE),
    re.compile(r"((?:SESSDATA|bili_jct|DedeUserID__ckMd5|sessionid|passport_csrf_token)=)[^;\s\"']+", re.IGNORECASE),
)
_REAL_WHICH = shutil.which


class CollectionError(RuntimeError):
    """Base error for collection listing and pagination."""


class CollectionAuthError(CollectionError):
    """Raised when a collection requires valid cookies or authentication."""


class CollectionRateLimitError(CollectionError):
    """Raised when an upstream API rate limit persists after bounded retries."""


@dataclass(frozen=True)
class CollectionEntry:
    """Single item within a collection, playlist, channel, or mix."""

    index: int
    entry_id: str
    title: str
    url: str
    duration_seconds: float | None = None
    uploader: str | None = None
    available: bool = True
    extra: dict[str, Any] | None = None


@dataclass(frozen=True)
class CollectionSource:
    """Available collection tab/source descriptor (e.g. uploads, seasons, favlists)."""

    key: str
    kind: str
    label: str
    title: str
    count: int | None = None


@dataclass(frozen=True)
class CollectionListing:
    """Normalized listing of a collection, playlist, channel, or mix."""

    site: str
    kind: str
    title: str
    url: str
    entries: list[CollectionEntry] = field(default_factory=list)
    sources: tuple[CollectionSource, ...] = ()
    current_index: int | None = None
    truncated: bool = False


@dataclass(frozen=True)
class ClassifiedCollection:
    """Parsed metadata from a collection/playlist/channel URL."""

    site: str
    kind: str
    url: str
    identifier: str | None = None
    secondary_id: str | None = None
    item_id: str | None = None
    page_num: int | None = None


def _redact_text(text: str, secrets: Sequence[str] = ()) -> str:
    redacted = text
    for pattern in _REDACT_PATTERNS:
        redacted = pattern.sub(r"\1<redacted>", redacted)
    for secret in secrets:
        if secret and len(secret) >= 4:
            redacted = redacted.replace(secret, "<redacted>")
    return redacted


# ---------------------------------------------------------------------------
# URL Classification
# ---------------------------------------------------------------------------


def _first_qs(query: dict[str, list[str]], key: str) -> str | None:
    vals = query.get(key)
    if vals and vals[0].strip():
        return vals[0].strip()
    return None


def _parse_positive_int(raw: str | None) -> int | None:
    if not raw or not raw.isdigit():
        return None
    val = int(raw)
    return val if val >= 1 else None


def classify_collection_url(url: str) -> ClassifiedCollection | None:
    """Classify a Bilibili, Douyin, YouTube, or TikTok collection/playlist/channel URL."""
    if not isinstance(url, str) or not url.strip():
        return None
    try:
        parsed = urlsplit(url.strip())
    except ValueError:
        return None
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.hostname:
        return None

    host = parsed.hostname.lower()
    path = parsed.path.rstrip("/")
    segments = [seg for seg in path.split("/") if seg]
    query = parse_qs(parsed.query, keep_blank_values=False)

    # --- Bilibili ---
    if host == "space.bilibili.com":
        if not segments or not segments[0].isdigit():
            return None
        mid = segments[0]
        rest = segments[1:]
        if rest and rest[0] == "favlist":
            fid = _first_qs(query, "fid")
            return ClassifiedCollection("bilibili", "favlist", url, identifier=fid, secondary_id=mid)
        if len(rest) >= 2 and rest[0] == "channel":
            sid = _first_qs(query, "sid")
            if rest[1] == "collectiondetail":
                return ClassifiedCollection("bilibili", "season", url, identifier=sid, secondary_id=mid)
            if rest[1] == "seriesdetail":
                return ClassifiedCollection("bilibili", "series", url, identifier=sid, secondary_id=mid)
        if len(rest) >= 2 and rest[0] == "lists" and rest[1].isdigit():
            list_type = (_first_qs(query, "type") or "season").lower()
            kind = "series" if list_type == "series" else "season"
            return ClassifiedCollection("bilibili", kind, url, identifier=rest[1], secondary_id=mid)
        if not rest or rest[0] in {"video", "upload", "dynamic"}:
            return ClassifiedCollection("bilibili", "up_space", url, identifier=mid)
        return ClassifiedCollection("bilibili", "up_space", url, identifier=mid)

    if host in {"bilibili.com", "www.bilibili.com", "m.bilibili.com"}:
        if segments and segments[0] == "watchlater":
            return ClassifiedCollection("bilibili", "watchlater", url)
        if len(segments) >= 2 and segments[0] == "list":
            target = segments[1]
            if target == "watchlater":
                return ClassifiedCollection("bilibili", "watchlater", url)
            if target.startswith("ml") and target[2:].isdigit():
                return ClassifiedCollection("bilibili", "favlist", url, identifier=target[2:])
            if target.isdigit():
                sid = _first_qs(query, "sid")
                if sid and sid.isdigit():
                    return ClassifiedCollection("bilibili", "season", url, identifier=sid, secondary_id=target)
                return ClassifiedCollection("bilibili", "medialist", url, identifier=target)
        if len(segments) >= 3 and segments[0] == "medialist" and segments[1] == "detail":
            detail_id = segments[2]
            if detail_id.startswith("ml") and detail_id[2:].isdigit():
                return ClassifiedCollection("bilibili", "favlist", url, identifier=detail_id[2:])
            return ClassifiedCollection("bilibili", "medialist", url, identifier=detail_id)
        if len(segments) >= 2 and segments[0] == "video":
            vid = segments[1]
            page_num = _parse_positive_int(_first_qs(query, "p"))
            if page_num is not None:
                return ClassifiedCollection("bilibili", "multi_p", url, identifier=vid, page_num=page_num)
            return None

    # --- Douyin ---
    if host in {"douyin.com", "www.douyin.com", "m.douyin.com"}:
        if len(segments) >= 2 and segments[0] in {"collection", "mix", "series", "short_drama"}:
            kind = "collection" if segments[0] == "collection" else "mix"
            return ClassifiedCollection("douyin", kind, url, identifier=segments[1])
        mix_id = _first_qs(query, "mix_id") or _first_qs(query, "collection_id")
        if mix_id:
            return ClassifiedCollection("douyin", "mix", url, identifier=mix_id)
        return None

    # --- YouTube ---
    if host in {"youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com", "youtu.be"}:
        playlist_id = _first_qs(query, "list")
        if playlist_id:
            video_id = _first_qs(query, "v") or (segments[0] if host == "youtu.be" and segments else None)
            return ClassifiedCollection("youtube", "playlist", url, identifier=playlist_id, item_id=video_id)
        if host != "youtu.be" and segments:
            if segments[0].startswith("@"):
                return ClassifiedCollection("youtube", "channel", url, identifier=segments[0])
            if len(segments) >= 2 and segments[0] in {"channel", "c", "user"}:
                return ClassifiedCollection("youtube", "channel", url, identifier=segments[1])
        return None

    # --- TikTok ---
    if host in {"tiktok.com", "www.tiktok.com", "m.tiktok.com"}:
        if segments and segments[0].startswith("@"):
            user = segments[0]
            if len(segments) >= 3 and segments[1] in {"playlist", "collection"}:
                return ClassifiedCollection("tiktok", "playlist", url, identifier=segments[2], secondary_id=user)
            if len(segments) == 1:
                return ClassifiedCollection("tiktok", "profile", url, identifier=user)
        return None

    return None


# ---------------------------------------------------------------------------
# Selection & Filtering Engine
# ---------------------------------------------------------------------------


def _parse_selection_indices(spec: str) -> set[int]:
    if not isinstance(spec, str) or not spec.strip():
        raise ValueError("Selection spec cannot be empty.")
    selected: set[int] = set()
    for raw_part in spec.split(","):
        part = raw_part.strip()
        if not part:
            raise ValueError(f"Invalid empty token in selection spec: {spec!r}")
        if "-" in part:
            bounds = part.split("-")
            if len(bounds) != 2 or not bounds[0].strip().isdigit() or not bounds[1].strip().isdigit():
                raise ValueError(f"Invalid range token in selection spec: {part!r}")
            start = int(bounds[0].strip())
            end = int(bounds[1].strip())
            if start < 1 or end < 1 or start > end:
                raise ValueError(f"Selection range must be 1-based and ascending: {part!r}")
            if end - start > 100_000:
                raise ValueError(f"Selection range is too large: {part!r}")
            selected.update(range(start, end + 1))
        else:
            if not part.isdigit():
                raise ValueError(f"Invalid index token in selection spec: {part!r}")
            idx = int(part)
            if idx < 1:
                raise ValueError(f"Selection indices must be >= 1: {part!r}")
            selected.add(idx)
    return selected


def filter_collection_entries(
    entries: Sequence[CollectionEntry],
    *,
    select: str | None = None,
    after_current: bool = False,
    current_index: int | None = None,
    keyword: str | None = None,
    include_unavailable: bool = False,
) -> list[CollectionEntry]:
    """Filter collection entries by availability, `--after-current`, 1-based range spec, and keyword.

    `after_current=True` keeps entries strictly after `current_index` (`entry.index > current_index`).
    """
    if after_current:
        if current_index is None or not isinstance(current_index, int) or isinstance(current_index, bool) or current_index < 1:
            raise ValueError("after_current requires a positive integer current_index.")

    allowed_indices: set[int] | None = None
    if select is not None:
        allowed_indices = _parse_selection_indices(select)

    needle = keyword.casefold().strip() if isinstance(keyword, str) and keyword.strip() else None

    result: list[CollectionEntry] = []
    for entry in entries:
        if not include_unavailable and not entry.available:
            continue
        if after_current and current_index is not None and entry.index <= current_index:
            continue
        if allowed_indices is not None and entry.index not in allowed_indices:
            continue
        if needle is not None and needle not in (entry.title or "").casefold():
            continue
        result.append(entry)
    return result


# ---------------------------------------------------------------------------
# WBI Signing & HTTP JSON Transport with Bounded Backoff
# ---------------------------------------------------------------------------


def extract_wbi_keys(nav_payload: Mapping[str, Any]) -> tuple[str, str]:
    """Extract `(img_key, sub_key)` from a Bilibili `/x/web-interface/nav` JSON response."""
    data = nav_payload.get("data") if isinstance(nav_payload, Mapping) else None
    wbi_img = data.get("wbi_img") if isinstance(data, Mapping) else None
    if not isinstance(wbi_img, Mapping):
        raise CollectionError("Bilibili nav response is missing wbi_img keys.")
    img_url = str(wbi_img.get("img_url") or "")
    sub_url = str(wbi_img.get("sub_url") or "")
    img_key = Path(urlsplit(img_url).path).stem
    sub_key = Path(urlsplit(sub_url).path).stem
    if not img_key or not sub_key or len(img_key) + len(sub_key) < 64:
        raise CollectionError("Bilibili wbi_img keys are incomplete.")
    return img_key, sub_key


def _wbi_mixin_key(img_key: str, sub_key: str) -> str:
    combined = img_key + sub_key
    if len(combined) < 64:
        raise ValueError("WBI img_key + sub_key must be at least 64 characters.")
    return "".join(combined[index] for index in _WBI_MIXIN_KEY_ENC_TAB)[:32]


def sign_wbi_params(
    params: Mapping[str, Any],
    img_key: str,
    sub_key: str,
    *,
    wts: int | None = None,
) -> dict[str, str]:
    """Sign Bilibili WBI query parameters deterministically with `wts` and `w_rid`."""
    mixin_key = _wbi_mixin_key(img_key, sub_key)
    timestamp_sec = int(time.time()) if wts is None else int(wts)
    cleaned: dict[str, str] = {}
    for key, value in params.items():
        if value is None or key == "w_rid":
            continue
        cleaned[str(key)] = str(value).translate(_WBI_FILTER_CHARS)
    cleaned["wts"] = str(timestamp_sec)
    sorted_items = sorted(cleaned.items(), key=lambda pair: pair[0])
    query = urlencode(sorted_items, quote_via=quote)
    w_rid = hashlib.md5((query + mixin_key).encode("utf-8")).hexdigest()
    result = dict(sorted_items)
    result["w_rid"] = w_rid
    return result


def _format_cookie_header(cookies: str | Mapping[str, str] | None) -> tuple[str | None, list[str]]:
    if not cookies:
        return None, []
    if isinstance(cookies, str):
        header = cookies.strip()
        if "\r" in header or "\n" in header:
            raise ValueError("Cookie header must not contain newline characters.")
        return (header or None), ([header] if header else [])
    parts: list[str] = []
    secrets: list[str] = []
    for k, v in cookies.items():
        ks, vs = str(k).strip(), str(v).strip()
        if any(c in ks + vs for c in ("\r", "\n")):
            raise ValueError("Cookie keys and values must not contain newline characters.")
        if ks and vs:
            parts.append(f"{ks}={vs}")
            secrets.append(vs)
    return ("; ".join(parts) if parts else None), secrets


def _validate_api_url(url: str, *, allow_custom_base: bool) -> None:
    parsed = urlsplit(url)
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.hostname:
        raise CollectionError(f"Unsupported API URL scheme: {parsed.scheme!r}")
    if parsed.username or parsed.password:
        raise CollectionError("API URL must not embed credentials.")
    if not allow_custom_base:
        if parsed.scheme.lower() != "https" or parsed.hostname.lower() not in _ALLOWED_API_HOSTS:
            raise CollectionError(f"Disallowed API host: {parsed.hostname}")


def _http_get_json(
    url: str,
    *,
    headers: Mapping[str, str] | None = None,
    cookies: str | Mapping[str, str] | None = None,
    opener: Callable[..., Any] | None = None,
    timeout: float = 15.0,
    max_retries: int = 3,
    backoff_base: float = 0.5,
    sleep_fn: Callable[[float], None] = time.sleep,
    allow_custom_base: bool = False,
) -> dict[str, Any]:
    _validate_api_url(url, allow_custom_base=allow_custom_base)
    cookie_header, secret_values = _format_cookie_header(cookies)
    req_headers = {"User-Agent": DEFAULT_USER_AGENT, "Accept": "application/json"}
    if headers:
        req_headers.update(headers)
    if cookie_header:
        req_headers["Cookie"] = cookie_header

    fetch = opener or urlopen
    last_error: Exception | None = None

    for attempt in range(max_retries + 1):
        check_batch_cancelled()
        request = Request(url, headers=req_headers, method="GET")
        try:
            with fetch(request, timeout=timeout) as response:
                final_url = getattr(response, "geturl", lambda: url)()
                if final_url:
                    _validate_api_url(final_url, allow_custom_base=allow_custom_base)
                raw = response.read(16 * 1024 * 1024)
            payload = json.loads(raw.decode("utf-8-sig"))
            if not isinstance(payload, dict):
                raise CollectionError("Upstream API returned a non-object JSON payload.")
        except HTTPError as exc:
            last_error = exc
            status_code = exc.code
            exc.close()
            if status_code == 429 and attempt < max_retries:
                sleep_fn(backoff_base * (2 ** attempt))
                continue
            if status_code in {401, 403}:
                raise CollectionAuthError(f"Authentication required or forbidden (HTTP {status_code}).") from None
            if status_code == 429:
                raise CollectionRateLimitError("Rate limited by upstream API (HTTP 429).") from None
            raise CollectionError(_redact_text(f"HTTP error {status_code} from upstream API.", secret_values)) from None
        except (URLError, TimeoutError, OSError) as exc:
            last_error = exc
            if attempt < max_retries:
                sleep_fn(backoff_base * (2 ** attempt))
                continue
            raise CollectionError(_redact_text(f"Network error contacting upstream API: {exc}", secret_values)) from None
        except ValueError as exc:
            raise CollectionError(f"Upstream API returned invalid JSON: {exc}") from None

        code = payload.get("code")
        if isinstance(code, int) and code in _BILIBILI_RATE_LIMIT_CODES:
            if attempt < max_retries:
                sleep_fn(backoff_base * (2 ** attempt))
                continue
            raise CollectionRateLimitError(f"Bilibili rate limit exceeded (code {code}).")
        if isinstance(code, int) and code in _BILIBILI_AUTH_CODES:
            raise CollectionAuthError(f"Bilibili authentication required (code {code}).")
        return payload

    raise CollectionError(_redact_text(f"Request failed after retries: {last_error}", secret_values))


def _parse_bilibili_duration(value: Any) -> float | None:
    if isinstance(value, (int, float)) and math.isfinite(value) and value >= 0:
        return float(value)
    if isinstance(value, str) and value.strip():
        parts = value.strip().split(":")
        try:
            if len(parts) == 2:
                return float(int(parts[0]) * 60 + int(parts[1]))
            if len(parts) == 3:
                return float(int(parts[0]) * 3600 + int(parts[1]) * 60 + int(parts[2]))
            return float(value.strip())
        except ValueError:
            return None
    return None


# ---------------------------------------------------------------------------
# Bilibili Public API Fetchers
# ---------------------------------------------------------------------------


def _ensure_wbi_keys(
    wbi_keys: tuple[str, str] | None,
    *,
    api_base: str,
    cookies: str | Mapping[str, str] | None,
    opener: Callable[..., Any] | None,
    timeout: float,
    max_retries: int,
    sleep_fn: Callable[[float], None],
    allow_custom_base: bool,
) -> tuple[str, str]:
    if wbi_keys is not None:
        return wbi_keys
    nav = _http_get_json(
        f"{api_base.rstrip('/')}/x/web-interface/nav",
        headers={"Referer": "https://www.bilibili.com/"},
        cookies=cookies,
        opener=opener,
        timeout=timeout,
        max_retries=max_retries,
        sleep_fn=sleep_fn,
        allow_custom_base=allow_custom_base,
    )
    return extract_wbi_keys(nav)


def fetch_bilibili_space_uploads(
    mid: str | int,
    *,
    cookies: str | Mapping[str, str] | None = None,
    max_items: int = 1000,
    page_size: int = 30,
    wbi_keys: tuple[str, str] | None = None,
    base_url: str | None = None,
    opener: Callable[..., Any] | None = None,
    timeout: float = 15.0,
    max_retries: int = 3,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> CollectionListing:
    """Fetch a Bilibili UP's uploaded videos via WBI-signed `/x/space/wbi/arc/search`."""
    mid_str = str(mid).strip()
    if not mid_str.isdigit():
        raise ValueError(f"Invalid Bilibili UP mid: {mid!r}")
    api_base = (base_url or BILIBILI_API_BASE).rstrip("/")
    allow_custom = base_url is not None
    img_key, sub_key = _ensure_wbi_keys(
        wbi_keys,
        api_base=api_base,
        cookies=cookies,
        opener=opener,
        timeout=timeout,
        max_retries=max_retries,
        sleep_fn=sleep_fn,
        allow_custom_base=allow_custom,
    )

    entries: list[CollectionEntry] = []
    truncated = False
    uploader_name: str | None = None
    page_size = max(1, min(50, int(page_size)))
    page = 1
    total_count: int | None = None

    while len(entries) < max_items:
        signed = sign_wbi_params(
            {"mid": mid_str, "ps": page_size, "pn": page, "order": "pubdate"},
            img_key,
            sub_key,
        )
        url = f"{api_base}/x/space/wbi/arc/search?{urlencode(signed)}"
        payload = _http_get_json(
            url,
            headers={"Referer": f"https://space.bilibili.com/{mid_str}/video"},
            cookies=cookies,
            opener=opener,
            timeout=timeout,
            max_retries=max_retries,
            sleep_fn=sleep_fn,
            allow_custom_base=allow_custom,
        )
        if payload.get("code") != 0:
            raise CollectionError(f"Bilibili space search failed (code {payload.get('code')}): {payload.get('message', '')}")
        data = payload.get("data") or {}
        vlist = ((data.get("list") or {}).get("vlist")) or []
        page_info = data.get("page") or {}
        if isinstance(page_info.get("count"), int):
            total_count = page_info["count"]
        if not vlist:
            break
        for item in vlist:
            if len(entries) >= max_items:
                truncated = True
                break
            bvid = str(item.get("bvid") or f"av{item.get('aid', '')}")
            author = str(item.get("author") or "") or None
            if author and uploader_name is None:
                uploader_name = author
            entries.append(
                CollectionEntry(
                    index=len(entries) + 1,
                    entry_id=bvid,
                    title=str(item.get("title") or bvid),
                    url=f"https://www.bilibili.com/video/{bvid}",
                    duration_seconds=_parse_bilibili_duration(item.get("length")),
                    uploader=author,
                    available=True,
                )
            )
        if total_count is not None and len(entries) >= total_count:
            break
        if len(vlist) < page_size:
            break
        if len(entries) >= max_items:
            truncated = total_count is None or total_count > max_items
            break
        page += 1

    title = f"{uploader_name} - Uploads" if uploader_name else f"Bilibili Space {mid_str}"
    sources = (CollectionSource(key="uploads", kind="up_space", label="Uploads", title=title, count=total_count),)
    return CollectionListing(
        site="bilibili",
        kind="up_space",
        title=title,
        url=f"https://space.bilibili.com/{mid_str}/video",
        entries=entries,
        sources=sources,
        truncated=truncated,
    )


def fetch_bilibili_favlist(
    media_id: str | int,
    *,
    cookies: str | Mapping[str, str] | None = None,
    max_items: int = 1000,
    page_size: int = 20,
    base_url: str | None = None,
    opener: Callable[..., Any] | None = None,
    timeout: float = 15.0,
    max_retries: int = 3,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> CollectionListing:
    """Fetch a Bilibili public or private favorite list via `/x/v3/fav/resource/list`."""
    fid = str(media_id).strip().removeprefix("ml")
    if not fid.isdigit():
        raise ValueError(f"Invalid Bilibili favlist media_id: {media_id!r}")
    api_base = (base_url or BILIBILI_API_BASE).rstrip("/")
    allow_custom = base_url is not None
    page_size = max(1, min(20, int(page_size)))

    entries: list[CollectionEntry] = []
    truncated = False
    fav_title = f"Bilibili Favlist {fid}"
    page = 1

    while len(entries) < max_items:
        params = urlencode({"media_id": fid, "pn": page, "ps": page_size, "platform": "web"})
        url = f"{api_base}/x/v3/fav/resource/list?{params}"
        payload = _http_get_json(
            url,
            headers={"Referer": f"https://www.bilibili.com/medialist/detail/ml{fid}"},
            cookies=cookies,
            opener=opener,
            timeout=timeout,
            max_retries=max_retries,
            sleep_fn=sleep_fn,
            allow_custom_base=allow_custom,
        )
        if payload.get("code") != 0:
            raise CollectionError(f"Bilibili favlist request failed (code {payload.get('code')}): {payload.get('message', '')}")
        data = payload.get("data") or {}
        info = data.get("info") or {}
        if isinstance(info.get("title"), str) and info["title"].strip():
            fav_title = info["title"].strip()
        medias = data.get("medias") or []
        if not medias:
            break
        for item in medias:
            if len(entries) >= max_items:
                truncated = True
                break
            bvid = str(item.get("bvid") or f"av{item.get('id', '')}")
            item_title = str(item.get("title") or bvid)
            attr = item.get("attr", 0)
            available = (attr == 0) and (item_title != "已失效视频")
            upper = item.get("upper") or {}
            entries.append(
                CollectionEntry(
                    index=len(entries) + 1,
                    entry_id=bvid,
                    title=item_title,
                    url=f"https://www.bilibili.com/video/{bvid}",
                    duration_seconds=_parse_bilibili_duration(item.get("duration")),
                    uploader=str(upper.get("name") or "") or None,
                    available=available,
                )
            )
        has_more = bool(data.get("has_more"))
        if not has_more:
            break
        if len(entries) >= max_items:
            truncated = True
            break
        page += 1

    return CollectionListing(
        site="bilibili",
        kind="favlist",
        title=fav_title,
        url=f"https://www.bilibili.com/medialist/detail/ml{fid}",
        entries=entries,
        truncated=truncated,
    )


def fetch_bilibili_season_series(
    mid: str | int,
    list_id: str | int,
    *,
    kind: str = "season",
    cookies: str | Mapping[str, str] | None = None,
    max_items: int = 1000,
    page_size: int = 30,
    base_url: str | None = None,
    opener: Callable[..., Any] | None = None,
    timeout: float = 15.0,
    max_retries: int = 3,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> CollectionListing:
    """Fetch a Bilibili UP season (合集) or series (系列) archive list."""
    mid_str, sid_str = str(mid).strip(), str(list_id).strip()
    if not mid_str.isdigit() or not sid_str.isdigit():
        raise ValueError(f"Invalid Bilibili mid/list_id: {mid!r}, {list_id!r}")
    if kind not in {"season", "series"}:
        raise ValueError(f"kind must be 'season' or 'series', got {kind!r}")

    api_base = (base_url or BILIBILI_API_BASE).rstrip("/")
    allow_custom = base_url is not None
    page_size = max(1, min(100, int(page_size)))

    entries: list[CollectionEntry] = []
    truncated = False
    list_title = f"Bilibili {kind.title()} {sid_str}"
    page = 1

    while len(entries) < max_items:
        if kind == "season":
            query = urlencode({
                "mid": mid_str,
                "season_id": sid_str,
                "page_num": page,
                "page_size": page_size,
                "sort_reverse": "false",
            })
            endpoint = f"{api_base}/x/polymer/web-space/seasons_archives_list?{query}"
        else:
            query = urlencode({
                "mid": mid_str,
                "series_id": sid_str,
                "pn": page,
                "ps": page_size,
                "only_normal": "true",
            })
            endpoint = f"{api_base}/x/series/archives?{query}"

        payload = _http_get_json(
            endpoint,
            headers={"Referer": f"https://space.bilibili.com/{mid_str}/"},
            cookies=cookies,
            opener=opener,
            timeout=timeout,
            max_retries=max_retries,
            sleep_fn=sleep_fn,
            allow_custom_base=allow_custom,
        )
        if payload.get("code") != 0:
            raise CollectionError(f"Bilibili {kind} request failed (code {payload.get('code')}): {payload.get('message', '')}")
        data = payload.get("data") or {}
        meta = data.get("meta") or {}
        if isinstance(meta.get("name"), str) and meta["name"].strip():
            list_title = meta["name"].strip()
        archives = data.get("archives") or []
        if not archives:
            break
        for item in archives:
            if len(entries) >= max_items:
                truncated = True
                break
            bvid = str(item.get("bvid") or f"av{item.get('aid', '')}")
            entries.append(
                CollectionEntry(
                    index=len(entries) + 1,
                    entry_id=bvid,
                    title=str(item.get("title") or bvid),
                    url=f"https://www.bilibili.com/video/{bvid}",
                    duration_seconds=_parse_bilibili_duration(item.get("duration")),
                    available=True,
                )
            )
        total = (data.get("page") or {}).get("total")
        if isinstance(total, int) and len(entries) >= total:
            break
        if len(archives) < page_size:
            break
        if len(entries) >= max_items:
            truncated = not isinstance(total, int) or total > max_items
            break
        page += 1

    return CollectionListing(
        site="bilibili",
        kind=kind,
        title=list_title,
        url=f"https://space.bilibili.com/{mid_str}/lists/{sid_str}?type={kind}",
        entries=entries,
        truncated=truncated,
    )


_BILIBILI_VIDEO_ID_RE = re.compile(r"^(?:BV[A-Za-z0-9]{10}|av\d+)$", re.I)


def extract_bilibili_video_id(url: str) -> tuple[str, int | None] | None:
    """Return ``(bvid_or_avid, page_num)`` for a Bilibili video URL, or ``None``."""
    if not isinstance(url, str) or not url.strip():
        return None
    try:
        parsed = urlsplit(url.strip())
    except ValueError:
        return None
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.hostname:
        return None
    host = parsed.hostname.lower()
    if host not in {"bilibili.com", "www.bilibili.com", "m.bilibili.com"}:
        return None
    segments = [seg for seg in parsed.path.rstrip("/").split("/") if seg]
    if len(segments) >= 2 and segments[0] == "video":
        vid = segments[1]
        if _BILIBILI_VIDEO_ID_RE.fullmatch(vid):
            query = parse_qs(parsed.query, keep_blank_values=False)
            return vid, _parse_positive_int(_first_qs(query, "p"))
    return None


def fetch_bilibili_pagelist(
    video_id: str,
    *,
    current_page: int | None = None,
    cookies: str | Mapping[str, str] | None = None,
    base_url: str | None = None,
    opener: Callable[..., Any] | None = None,
    timeout: float = 15.0,
    max_retries: int = 3,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> CollectionListing:
    """Fetch all parts of a Bilibili video via `/x/player/pagelist` (real titles & durations)."""
    cleaned = video_id.strip()
    if not cleaned:
        raise ValueError("video_id cannot be empty.")
    api_base = (base_url or BILIBILI_API_BASE).rstrip("/")
    allow_custom = base_url is not None
    is_bv = cleaned.upper().startswith("BV")
    query = urlencode({"bvid": cleaned}) if is_bv else urlencode({"aid": cleaned[2:] if cleaned.lower().startswith("av") else cleaned})
    payload = _http_get_json(
        f"{api_base}/x/player/pagelist?{query}",
        headers={"Referer": f"https://www.bilibili.com/video/{cleaned}"},
        cookies=cookies,
        opener=opener,
        timeout=timeout,
        max_retries=max_retries,
        sleep_fn=sleep_fn,
        allow_custom_base=allow_custom,
    )
    if payload.get("code") != 0:
        raise CollectionError(f"Bilibili pagelist request failed (code {payload.get('code')}): {payload.get('message', '')}")
    pages = payload.get("data")
    if not isinstance(pages, list) or not pages:
        raise CollectionError("Bilibili pagelist returned no episodes.")
    entries = [
        CollectionEntry(
            index=int(part.get("page") or idx),
            entry_id=f"{cleaned}_p{int(part.get('page') or idx)}",
            title=str(part.get("part") or f"P{idx}"),
            url=f"https://www.bilibili.com/video/{cleaned}?p={int(part.get('page') or idx)}",
            duration_seconds=_parse_bilibili_duration(part.get("duration")),
            uploader=None,
            available=True,
        )
        for idx, part in enumerate(pages, 1)
        if isinstance(part, dict)
    ]
    return CollectionListing(
        site="bilibili",
        kind="multi_p",
        title=cleaned,
        url=f"https://www.bilibili.com/video/{cleaned}",
        entries=entries,
        current_index=current_page,
    )


def fetch_bilibili_multi_p(
    bvid: str,
    *,
    current_page: int | None = None,
    cookies: str | Mapping[str, str] | None = None,
    base_url: str | None = None,
    opener: Callable[..., Any] | None = None,
    timeout: float = 15.0,
    max_retries: int = 3,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> CollectionListing:
    """Fetch all parts of a multi-P Bilibili video via `/x/web-interface/view`."""
    cleaned = bvid.strip()
    if not cleaned:
        raise ValueError("bvid cannot be empty.")
    api_base = (base_url or BILIBILI_API_BASE).rstrip("/")
    allow_custom = base_url is not None
    query = urlencode({"bvid": cleaned}) if cleaned.upper().startswith("BV") else urlencode({"aid": cleaned.removeprefix("av")})
    payload = _http_get_json(
        f"{api_base}/x/web-interface/view?{query}",
        headers={"Referer": f"https://www.bilibili.com/video/{cleaned}"},
        cookies=cookies,
        opener=opener,
        timeout=timeout,
        max_retries=max_retries,
        sleep_fn=sleep_fn,
        allow_custom_base=allow_custom,
    )
    if payload.get("code") != 0:
        raise CollectionError(f"Bilibili view request failed (code {payload.get('code')}): {payload.get('message', '')}")
    data = payload.get("data") or {}
    real_bvid = str(data.get("bvid") or cleaned)
    owner = (data.get("owner") or {}).get("name")
    pages = data.get("pages") or []
    entries = [
        CollectionEntry(
            index=int(part.get("page") or idx),
            entry_id=f"{real_bvid}_p{int(part.get('page') or idx)}",
            title=str(part.get("part") or f"P{idx}"),
            url=f"https://www.bilibili.com/video/{real_bvid}?p={int(part.get('page') or idx)}",
            duration_seconds=_parse_bilibili_duration(part.get("duration")),
            uploader=str(owner) if owner else None,
            available=True,
        )
        for idx, part in enumerate(pages, 1)
    ]
    return CollectionListing(
        site="bilibili",
        kind="multi_p",
        title=str(data.get("title") or real_bvid),
        url=f"https://www.bilibili.com/video/{real_bvid}",
        entries=entries,
        current_index=current_page,
    )


def fetch_bilibili_watchlater(
    *,
    cookies: str | Mapping[str, str] | None,
    max_items: int = 1000,
    base_url: str | None = None,
    opener: Callable[..., Any] | None = None,
    timeout: float = 15.0,
    max_retries: int = 3,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> CollectionListing:
    """Fetch the authenticated user's Bilibili Watch Later list."""
    if not cookies:
        raise CollectionAuthError("Bilibili Watch Later requires valid login cookies.")
    api_base = (base_url or BILIBILI_API_BASE).rstrip("/")
    allow_custom = base_url is not None
    payload = _http_get_json(
        f"{api_base}/x/v2/history/toview/web",
        headers={"Referer": "https://www.bilibili.com/watchlater/"},
        cookies=cookies,
        opener=opener,
        timeout=timeout,
        max_retries=max_retries,
        sleep_fn=sleep_fn,
        allow_custom_base=allow_custom,
    )
    if payload.get("code") != 0:
        raise CollectionError(f"Bilibili Watch Later failed (code {payload.get('code')}): {payload.get('message', '')}")
    items = (payload.get("data") or {}).get("list") or []
    entries: list[CollectionEntry] = []
    for item in items[:max_items]:
        bvid = str(item.get("bvid") or f"av{item.get('aid', '')}")
        owner = (item.get("owner") or {}).get("name")
        entries.append(
            CollectionEntry(
                index=len(entries) + 1,
                entry_id=bvid,
                title=str(item.get("title") or bvid),
                url=f"https://www.bilibili.com/video/{bvid}",
                duration_seconds=_parse_bilibili_duration(item.get("duration")),
                uploader=str(owner) if owner else None,
                available=True,
            )
        )
    return CollectionListing(
        site="bilibili",
        kind="watchlater",
        title="Bilibili Watch Later",
        url="https://www.bilibili.com/list/watchlater",
        entries=entries,
        truncated=len(items) > max_items,
    )


# ---------------------------------------------------------------------------
# Douyin Mix / Collection Pagination Helper (capped at 1000)
# ---------------------------------------------------------------------------


def fetch_douyin_collection(
    mix_id: str,
    *,
    cookies: str | Mapping[str, str] | None = None,
    max_items: int = DOUYIN_MAX_ITEMS,
    page_size: int = 20,
    base_url: str | None = None,
    opener: Callable[..., Any] | None = None,
    timeout: float = 15.0,
    max_retries: int = 3,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> CollectionListing:
    """Paginate a Douyin collection/mix/short-drama up to the hard cap of 1000 entries."""
    cleaned_id = str(mix_id).strip()
    if not cleaned_id or not re.fullmatch(r"[A-Za-z0-9_-]+", cleaned_id):
        raise ValueError(f"Invalid Douyin mix_id: {mix_id!r}")
    cap = max(1, min(int(max_items), DOUYIN_MAX_ITEMS))
    page_size = max(1, min(50, int(page_size)))
    api_base = (base_url or DOUYIN_API_BASE).rstrip("/")
    allow_custom = base_url is not None

    entries: list[CollectionEntry] = []
    seen_ids: set[str] = set()
    truncated = False
    cursor: int | str = 0
    mix_title = f"Douyin Collection {cleaned_id}"

    while len(entries) < cap:
        query = urlencode({"mix_id": cleaned_id, "cursor": cursor, "count": page_size})
        url = f"{api_base}/aweme/v1/web/mix/aweme/?{query}"
        payload = _http_get_json(
            url,
            headers={"Referer": f"https://www.douyin.com/collection/{cleaned_id}"},
            cookies=cookies,
            opener=opener,
            timeout=timeout,
            max_retries=max_retries,
            sleep_fn=sleep_fn,
            allow_custom_base=allow_custom,
        )
        aweme_list = payload.get("aweme_list") or []
        if not aweme_list:
            break
        for item in aweme_list:
            aweme_id = str(item.get("aweme_id") or "").strip()
            if not aweme_id or aweme_id in seen_ids:
                continue
            if len(entries) >= cap:
                truncated = True
                break
            seen_ids.add(aweme_id)
            mix_info = item.get("mix_info") or {}
            if isinstance(mix_info.get("mix_name"), str) and mix_info["mix_name"].strip():
                mix_title = mix_info["mix_name"].strip()
            author = (item.get("author") or {}).get("nickname")
            dur_ms = item.get("duration") or (item.get("video") or {}).get("duration")
            duration_s = float(dur_ms) / 1000.0 if isinstance(dur_ms, (int, float)) and dur_ms > 0 else None
            entries.append(
                CollectionEntry(
                    index=len(entries) + 1,
                    entry_id=aweme_id,
                    title=str(item.get("desc") or aweme_id).strip(),
                    url=f"https://www.douyin.com/video/{aweme_id}",
                    duration_seconds=duration_s,
                    uploader=str(author) if author else None,
                    available=True,
                )
            )
        has_more = bool(payload.get("has_more"))
        next_cursor = payload.get("cursor")
        if not has_more:
            break
        if len(entries) >= cap:
            truncated = True
            break
        if next_cursor is None or str(next_cursor) == str(cursor):
            break
        cursor = next_cursor

    return CollectionListing(
        site="douyin",
        kind="collection",
        title=mix_title,
        url=f"https://www.douyin.com/collection/{cleaned_id}",
        entries=entries,
        truncated=truncated,
    )


# ---------------------------------------------------------------------------
# YouTube / TikTok yt-dlp `--flat-playlist` JSON Wrapper
# ---------------------------------------------------------------------------


def _resolve_ytdlp(explicit: str | os.PathLike[str] | None = None) -> str:
    if explicit is not None:
        return str(explicit)
    found = shutil.which("yt-dlp")
    if found:
        return found
    if shutil.which is _REAL_WHICH:
        for candidate in ("/opt/homebrew/bin/yt-dlp", "/usr/local/bin/yt-dlp"):
            if Path(candidate).is_file():
                return candidate
    raise FileNotFoundError("yt-dlp binary not found on PATH.")


def fetch_ytdlp_flat_playlist(
    url: str,
    *,
    ytdlp_bin: str | os.PathLike[str] | None = None,
    cookies_from_browser: str | None = None,
    max_items: int | None = None,
    runner: Callable[..., Any] | None = None,
    timeout: float = 60.0,
) -> CollectionListing:
    """Fetch a YouTube/TikTok playlist or channel listing via `yt-dlp --flat-playlist --dump-single-json`."""
    if not isinstance(url, str) or not url.strip():
        raise ValueError("Playlist URL cannot be empty.")
    cleaned_url = url.strip()
    if cleaned_url.startswith("-"):
        raise ValueError("Playlist URL must not start with '-'.")
    parsed = urlsplit(cleaned_url)
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.hostname:
        raise ValueError(f"Playlist URL must use http(s): {cleaned_url!r}")

    if runner is None:
        bili_vid = extract_bilibili_video_id(cleaned_url)
        if bili_vid is not None:
            vid, page_num = bili_vid
            try:
                return fetch_bilibili_pagelist(vid, current_page=page_num, timeout=min(timeout, 20.0))
            except CollectionError:
                pass

    ytdlp = _resolve_ytdlp(ytdlp_bin)
    command = [
        ytdlp,
        "--flat-playlist",
        "--dump-single-json",
        "--no-warnings",
        "--ignore-errors",
    ]
    if max_items is not None:
        if int(max_items) < 1:
            raise ValueError("max_items must be >= 1.")
        command.extend(["--playlist-end", str(int(max_items))])
    if cookies_from_browser:
        browser = str(cookies_from_browser).strip()
        if not browser or browser.startswith("-") or any(c in browser for c in ("\r", "\n")):
            raise ValueError(f"Invalid cookies_from_browser value: {cookies_from_browser!r}")
        command.extend(["--cookies-from-browser", browser])
    command.extend(["--", cleaned_url])

    check_batch_cancelled()
    exec_fn = runner or run_process
    result = exec_fn(command, capture_output=True, text=True, timeout=timeout)
    if result.returncode != 0 or not (result.stdout or "").strip():
        stderr = (result.stderr or "").strip()
        raise CollectionError("yt-dlp flat-playlist failed" + (f": {stderr.splitlines()[-1]}" if stderr else ""))

    try:
        data = json.loads(result.stdout)
    except ValueError as exc:
        raise CollectionError(f"yt-dlp returned invalid JSON: {exc}") from None
    if not isinstance(data, dict):
        raise CollectionError("yt-dlp returned unexpected playlist payload.")

    classified = classify_collection_url(cleaned_url)
    site = classified.site if classified else str(data.get("extractor_key") or "generic").lower()
    kind = classified.kind if classified else "playlist"
    playlist_title = str(data.get("title") or data.get("channel") or cleaned_url)
    raw_entries = data.get("entries") or []

    entries: list[CollectionEntry] = []
    current_index: int | None = None
    target_item_id = classified.item_id if classified else None

    for idx, item in enumerate(raw_entries, 1):
        if not isinstance(item, dict):
            continue
        entry_id = str(item.get("id") or idx)
        title = str(item.get("title") or entry_id)
        item_url = str(item.get("url") or item.get("webpage_url") or "")
        if item_url and not item_url.startswith(("http://", "https://")) and site == "youtube":
            item_url = f"https://www.youtube.com/watch?v={item_url}"
        availability = str(item.get("availability") or "").lower()
        unavailable = (
            title in {"[Private video]", "[Deleted video]", "[Unavailable video]"}
            or availability in {"private", "unavailable", "needs_auth"}
            or not item_url
        )
        duration = item.get("duration")
        duration_s = float(duration) if isinstance(duration, (int, float)) and math.isfinite(duration) and duration >= 0 else None
        uploader = item.get("uploader") or item.get("channel") or data.get("uploader") or data.get("channel")
        if target_item_id and entry_id == target_item_id:
            current_index = idx
        entries.append(
            CollectionEntry(
                index=idx,
                entry_id=entry_id,
                title=title,
                url=item_url,
                duration_seconds=duration_s,
                uploader=str(uploader) if uploader else None,
                available=not unavailable,
            )
        )

    return CollectionListing(
        site=site,
        kind=kind,
        title=playlist_title,
        url=cleaned_url,
        entries=entries,
        current_index=current_index,
        truncated=bool(max_items is not None and len(entries) >= int(max_items)),
    )
