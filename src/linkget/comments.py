"""Clean-room Bilibili & YouTube comment fetchers and stdlib HTML/XLSX/CSV/Markdown exporters (G16)."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
import csv
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import html
from http.client import HTTPException
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import time
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlencode, urlsplit, urlunsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from xml.sax.saxutils import escape as xml_escape
import zipfile

if __package__:
    from . import proxy_net
else:
    import proxy_net  # type: ignore[no-redef]

DEFAULT_BILIBILI_API_BASE = "https://api.bilibili.com"
DEFAULT_YOUTUBE_API_BASE = "https://www.googleapis.com"
LOOPBACK_HOSTS: frozenset[str] = frozenset({"127.0.0.1", "localhost", "::1"})
MAX_API_RESPONSE_BYTES = 8 * 1024 * 1024

DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)

# Public Bilibili WBI mixin permutation table (64 indices -> 32-char mixin key).
_WBI_MIXIN_INDEX_TABLE: tuple[int, ...] = (
    46, 47, 18, 2, 53, 8, 23, 32, 15, 50, 10, 31, 58, 3, 45, 35,
    27, 43, 5, 49, 33, 9, 42, 19, 29, 28, 14, 39, 12, 38, 41, 13,
    37, 48, 7, 16, 24, 55, 40, 61, 26, 17, 0, 1, 60, 51, 30, 4,
    22, 25, 54, 21, 56, 59, 6, 63, 57, 62, 11, 36, 20, 34, 44, 52,
)
_WBI_FILTER_RE = re.compile(r"[!'()*]")
_YOUTUBE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")
_YOUTUBE_PATH_RE = re.compile(r"^/(?:shorts/|live/|embed/)?([A-Za-z0-9_-]{11})/?$")
_ILLEGAL_XML_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_CSV_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")
_URL_QUERY_RE = re.compile(r"(https?://[^\s<>'\"?#]+)(\?[^\s<>'\"#]*)?(#[^\s<>'\"]*)?", re.I)

__all__ = [
    "CommentArchive",
    "CommentError",
    "CommentItem",
    "DEFAULT_BILIBILI_API_BASE",
    "DEFAULT_YOUTUBE_API_BASE",
    "export_comments_csv",
    "export_comments_html",
    "export_comments_markdown",
    "export_comments_xlsx",
    "extract_youtube_video_id",
    "fetch_bilibili_comments",
    "fetch_youtube_comments",
    "neutralize_csv_cell",
    "sign_bilibili_wbi_params",
]


class CommentError(RuntimeError):
    """Base error for comment fetching or exporting."""


@dataclass(frozen=True)
class CommentItem:
    comment_id: str
    parent_id: str | None
    author: str
    text: str
    timestamp: int | None = None
    likes: int = 0
    pinned: bool = False
    images: tuple[str, ...] = ()
    replies: tuple[CommentItem, ...] = ()


@dataclass(frozen=True)
class CommentArchive:
    site: str
    source_url: str
    title: str
    comments: tuple[CommentItem, ...]
    truncated: bool = False
    note: str = ""


class _NoRedirectHandler(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _has_control_chars(value: str) -> bool:
    return any(ord(ch) < 32 or ord(ch) == 127 for ch in value)


def _redact_error_text(text: str, *, secrets: Iterable[str] = ()) -> str:
    result = str(text)
    for secret in secrets:
        if isinstance(secret, str) and len(secret) >= 3:
            result = result.replace(secret, "[REDACTED]")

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


def _validate_api_base(
    base_url: str, *, allowed_hosts: frozenset[str], allow_loopback: bool
) -> str:
    if not isinstance(base_url, str) or not base_url.strip() or _has_control_chars(base_url):
        raise ValueError("API base URL must be a valid non-empty string.")
    raw = base_url.strip().rstrip("/")
    parsed = urlsplit(raw)
    if parsed.username is not None or parsed.password is not None or parsed.query or parsed.fragment:
        raise ValueError("API base URL must not contain credentials, query strings, or fragments.")
    host = (parsed.hostname or "").lower()
    if host in allowed_hosts:
        if parsed.scheme != "https" or parsed.port not in {None, 443}:
            raise ValueError("Production API base URL must use https on the default port.")
        return raw
    if allow_loopback and host in LOOPBACK_HOSTS:
        if parsed.scheme not in {"http", "https"}:
            raise ValueError("Loopback API base URL must use http or https.")
        return raw
    raise ValueError(f"Disallowed API host: {host!r}.")


def _http_get_json(
    url: str,
    *,
    headers: Mapping[str, str],
    opener: Any | None,
    timeout: float,
    secrets: Iterable[str] = (),
) -> tuple[int, dict[str, Any]]:
    req = Request(
        url,
        headers={"Accept": "application/json", "User-Agent": DEFAULT_USER_AGENT, **headers},
        method="GET",
    )
    http_opener = opener if opener is not None else build_opener(_NoRedirectHandler())
    safe_url = _redact_error_text(url, secrets=secrets)
    try:
        with http_opener.open(req, timeout=timeout) as response:
            status = getattr(response, "status", None) or getattr(response, "code", 200)
            if 300 <= status < 400:
                raise CommentError(f"Unexpected HTTP redirect ({status}) from {safe_url}.")
            raw = response.read(MAX_API_RESPONSE_BYTES + 1)
    except HTTPError as error:
        status = getattr(error, "code", 0)
        try:
            body_bytes = error.read(65_536)
        except Exception:
            body_bytes = b""
        try:
            error.close()
        except Exception:
            pass
        parsed_err: dict[str, Any] = {}
        try:
            decoded = json.loads(body_bytes.decode("utf-8", errors="ignore"))
            if isinstance(decoded, dict):
                parsed_err = decoded
        except ValueError:
            pass
        return status, parsed_err
    except (URLError, HTTPException, TimeoutError, OSError) as error:
        reason = _redact_error_text(str(error), secrets=secrets)
        raise CommentError(f"HTTP request failed for {safe_url}: {reason}") from None

    if len(raw) > MAX_API_RESPONSE_BYTES:
        raise CommentError(f"API response from {safe_url} exceeded size limit.")
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise CommentError(f"API response from {safe_url} was not valid JSON.") from None
    if not isinstance(data, dict):
        raise CommentError(f"API response from {safe_url} had unexpected root type.")
    return status, data


def _format_cookie_header(cookies: str | Mapping[str, str] | None) -> tuple[str | None, tuple[str, ...]]:
    if cookies is None:
        return None, ()
    if isinstance(cookies, str):
        stripped = cookies.strip()
        if not stripped:
            return None, ()
        if _has_control_chars(stripped):
            raise ValueError("Cookie header must not contain control characters.")
        secrets = tuple(
            part.split("=", 1)[1].strip()
            for part in stripped.split(";")
            if "=" in part and part.split("=", 1)[1].strip()
        )
        return stripped, secrets
    if isinstance(cookies, Mapping):
        pairs: list[str] = []
        secrets_list: list[str] = []
        for key, value in cookies.items():
            k = str(key).strip()
            v = str(value).strip()
            if not k or _has_control_chars(k) or _has_control_chars(v) or ";" in k or ";" in v:
                raise ValueError("Invalid cookie key or value.")
            pairs.append(f"{k}={v}")
            if v:
                secrets_list.append(v)
        return ("; ".join(pairs) if pairs else None), tuple(secrets_list)
    raise ValueError("cookies must be a string, mapping, or None.")


def _extract_wbi_key(url: Any) -> str:
    if not isinstance(url, str) or not url.strip():
        return ""
    path = urlsplit(url.strip()).path
    name = path.rsplit("/", 1)[-1]
    return name.rsplit(".", 1)[0] if "." in name else name


def sign_bilibili_wbi_params(
    params: Mapping[str, Any],
    img_key: str,
    sub_key: str,
    *,
    wts: int | None = None,
) -> dict[str, str]:
    """Sign Bilibili API query parameters with ``wts`` and ``w_rid`` using WBI keys."""
    raw_key = f"{img_key}{sub_key}"
    if len(raw_key) < 64:
        raise ValueError("WBI img_key + sub_key must be at least 64 characters combined.")
    mixin_key = "".join(raw_key[idx] for idx in _WBI_MIXIN_INDEX_TABLE)[:32]
    ts = int(time.time()) if wts is None else int(wts)

    filtered: dict[str, str] = {}
    for key, value in params.items():
        if value is None:
            continue
        cleaned = _WBI_FILTER_RE.sub("", str(value))
        filtered[str(key)] = cleaned
    filtered["wts"] = str(ts)

    sorted_items = sorted(filtered.items())
    query = urlencode(sorted_items)
    w_rid = hashlib.md5(f"{query}{mixin_key}".encode("utf-8")).hexdigest()
    return {**dict(sorted_items), "w_rid": w_rid}


def _safe_int(value: Any, default: int = 0) -> int:
    if isinstance(value, bool) or value is None:
        return default
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.strip().lstrip("-").isdigit():
        return int(value.strip())
    return default


def _parse_bilibili_reply(
    raw: Mapping[str, Any],
    *,
    parent_id: str | None = None,
    pinned: bool = False,
    include_replies: bool = True,
) -> CommentItem | None:
    rpid = raw.get("rpid_str") or raw.get("rpid")
    if rpid is None:
        return None
    comment_id = str(rpid).strip()
    if not comment_id:
        return None
    member = raw.get("member") if isinstance(raw.get("member"), Mapping) else {}
    content = raw.get("content") if isinstance(raw.get("content"), Mapping) else {}
    author = str(member.get("uname") or "Unknown").strip() or "Unknown"
    text = str(content.get("message") or "").strip()
    ctime = _safe_int(raw.get("ctime"), 0)
    timestamp = ctime if ctime > 0 else None
    likes = max(0, _safe_int(raw.get("like"), 0))

    images: list[str] = []
    pictures = content.get("pictures")
    if isinstance(pictures, list):
        for pic in pictures:
            if isinstance(pic, Mapping):
                src = pic.get("img_src")
                if isinstance(src, str) and src.startswith(("https://", "http://")):
                    images.append(src)

    nested_replies: list[CommentItem] = []
    if include_replies and parent_id is None:
        raw_sub = raw.get("replies")
        if isinstance(raw_sub, list):
            for sub in raw_sub:
                if isinstance(sub, Mapping):
                    parsed_sub = _parse_bilibili_reply(
                        sub, parent_id=comment_id, pinned=False, include_replies=False
                    )
                    if parsed_sub is not None:
                        nested_replies.append(parsed_sub)

    return CommentItem(
        comment_id=comment_id,
        parent_id=parent_id,
        author=author,
        text=text,
        timestamp=timestamp,
        likes=likes,
        pinned=pinned,
        images=tuple(images),
        replies=tuple(nested_replies),
    )


def fetch_bilibili_comments(
    oid: int | str,
    *,
    sort: str = "hot",
    limit: int = 100,
    include_replies: bool = True,
    cookies: str | Mapping[str, str] | None = None,
    opener: Any | None = None,
    base_url: str = DEFAULT_BILIBILI_API_BASE,
    allow_loopback: bool = False,
    max_412_retries: int = 2,
    backoff_seconds: float = 0.5,
    sleeper: Callable[[float], None] = time.sleep,
    timeout: float = 15.0,
    title: str = "",
    source_url: str | None = None,
) -> CommentArchive:
    """Fetch Bilibili comments with WBI signing, cursor pagination, and HTTP 412 preservation."""
    if isinstance(oid, bool):
        raise ValueError("oid must be a positive integer or numeric string.")
    oid_str = str(oid).strip()
    if not oid_str.isdigit() or int(oid_str) <= 0:
        raise ValueError(f"Invalid Bilibili oid: {oid!r}.")
    if sort not in {"hot", "time"}:
        raise ValueError(f"sort must be 'hot' or 'time', got {sort!r}.")
    if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
        raise ValueError("limit must be an integer >= 1.")
    if isinstance(max_412_retries, bool) or not isinstance(max_412_retries, int) or max_412_retries < 0:
        raise ValueError("max_412_retries must be a non-negative integer.")

    validated_base = _validate_api_base(
        base_url,
        allowed_hosts=frozenset({"api.bilibili.com"}),
        allow_loopback=allow_loopback,
    )
    cookie_header, secrets = _format_cookie_header(cookies)
    headers: dict[str, str] = {"Referer": "https://www.bilibili.com/"}
    if cookie_header:
        headers["Cookie"] = cookie_header

    # Fetch WBI keys (optional graceful fallback if /nav omits wbi_img).
    img_key = ""
    sub_key = ""
    nav_status, nav_data = _http_get_json(
        f"{validated_base}/x/web-interface/nav",
        headers=headers,
        opener=opener,
        timeout=timeout,
        secrets=secrets,
    )
    if nav_status == 200 and isinstance(nav_data.get("data"), Mapping):
        wbi_img = nav_data["data"].get("wbi_img")
        if isinstance(wbi_img, Mapping):
            img_key = _extract_wbi_key(wbi_img.get("img_url"))
            sub_key = _extract_wbi_key(wbi_img.get("sub_url"))
    use_wbi = len(img_key) + len(sub_key) >= 64

    mode = 3 if sort == "hot" else 2
    comments: list[CommentItem] = []
    seen_ids: set[str] = set()
    next_cursor: str | int = 0
    truncated = False
    note = ""
    max_pages = max(1, (limit // 15) + 5)

    for _ in range(max_pages):
        if len(comments) >= limit:
            break

        params: dict[str, Any] = {
            "oid": oid_str,
            "type": 1,
            "mode": mode,
            "plat": 1,
            "seek_rpid": "",
            "web_location": "1315875",
        }
        if next_cursor:
            params["pagination_str"] = json.dumps(
                {"offset": str(next_cursor)}, separators=(",", ":")
            )
        else:
            params["pagination_str"] = '{"offset":""}'

        if use_wbi:
            query = urlencode(sign_bilibili_wbi_params(params, img_key, sub_key))
            endpoint = f"{validated_base}/x/v2/reply/wbi/main?{query}"
        else:
            params["next"] = str(next_cursor)
            query = urlencode(params)
            endpoint = f"{validated_base}/x/v2/reply/main?{query}"

        status = 0
        payload: dict[str, Any] = {}
        for attempt in range(max_412_retries + 1):
            status, payload = _http_get_json(
                endpoint,
                headers=headers,
                opener=opener,
                timeout=timeout,
                secrets=secrets,
            )
            if status != 412:
                break
            if attempt < max_412_retries:
                sleeper(backoff_seconds * (2**attempt))

        if status == 412:
            truncated = True
            note = (
                "Stopped early after HTTP 412 rate limit; preserved "
                f"{len(comments)} fetched comments."
            )
            break

        if status != 200:
            raise CommentError(f"Bilibili comment API returned HTTP {status}.")

        api_code = _safe_int(payload.get("code"), -1)
        if api_code != 0:
            if comments:
                truncated = True
                note = f"Stopped early on Bilibili API code {api_code}; partial comments preserved."
                break
            msg = _redact_error_text(str(payload.get("message") or ""), secrets=secrets)
            raise CommentError(f"Bilibili comment API error (code {api_code}): {msg}")

        data = payload.get("data")
        if not isinstance(data, Mapping):
            break

        # Extract pinned upper comment on first page.
        if not comments:
            top = data.get("top") if isinstance(data.get("top"), Mapping) else {}
            upper = top.get("upper")
            if isinstance(upper, Mapping):
                parsed_top = _parse_bilibili_reply(
                    upper, pinned=True, include_replies=include_replies
                )
                if parsed_top is not None and parsed_top.comment_id not in seen_ids:
                    seen_ids.add(parsed_top.comment_id)
                    comments.append(parsed_top)
            top_replies = data.get("top_replies")
            if isinstance(top_replies, list):
                for item in top_replies:
                    if len(comments) >= limit:
                        break
                    if isinstance(item, Mapping):
                        parsed_top = _parse_bilibili_reply(
                            item, pinned=True, include_replies=include_replies
                        )
                        if parsed_top is not None and parsed_top.comment_id not in seen_ids:
                            seen_ids.add(parsed_top.comment_id)
                            comments.append(parsed_top)

        raw_replies = data.get("replies")
        if not isinstance(raw_replies, list) or not raw_replies:
            break

        added_this_page = 0
        for raw_reply in raw_replies:
            if len(comments) >= limit:
                break
            if not isinstance(raw_reply, Mapping):
                continue
            parsed = _parse_bilibili_reply(
                raw_reply, pinned=False, include_replies=include_replies
            )
            if parsed is not None and parsed.comment_id not in seen_ids:
                seen_ids.add(parsed.comment_id)
                comments.append(parsed)
                added_this_page += 1

        cursor = data.get("cursor") if isinstance(data.get("cursor"), Mapping) else {}
        if cursor.get("is_end") is True:
            break
        pag_reply = cursor.get("pagination_reply")
        next_offset = (
            pag_reply.get("next_offset")
            if isinstance(pag_reply, Mapping)
            else None
        )
        new_cursor = next_offset if next_offset else cursor.get("next")
        if not new_cursor or new_cursor == next_cursor or added_this_page == 0:
            break
        next_cursor = new_cursor

    return CommentArchive(
        site="bilibili",
        source_url=source_url or f"https://www.bilibili.com/video/av{oid_str}",
        title=title or f"av{oid_str}",
        comments=tuple(comments[:limit]),
        truncated=truncated,
        note=note,
    )


def extract_youtube_video_id(video_url: str) -> str:
    """Extract an 11-character YouTube video ID from a URL or bare ID."""
    if not isinstance(video_url, str) or not video_url.strip():
        raise ValueError("video_url must be a non-empty string.")
    raw = video_url.strip()
    if _YOUTUBE_ID_RE.fullmatch(raw):
        return raw
    parsed = urlsplit(raw)
    host = (parsed.hostname or "").lower()
    if host not in {"youtube.com", "www.youtube.com", "m.youtube.com", "youtu.be", "music.youtube.com"}:
        raise ValueError("Unsupported YouTube URL host.")
    if parsed.path == "/watch":
        ids = parse_qs(parsed.query).get("v", [])
        if len(ids) == 1 and _YOUTUBE_ID_RE.fullmatch(ids[0]):
            return ids[0]
    match = _YOUTUBE_PATH_RE.fullmatch(parsed.path)
    if match is not None and (host == "youtu.be" or parsed.path.startswith(("/shorts/", "/live/", "/embed/"))):
        return match.group(1)
    raise ValueError("Could not extract a YouTube video ID from the URL.")


def _parse_iso_timestamp(raw: Any) -> int | None:
    if not isinstance(raw, str) or not raw.strip():
        return None
    text = raw.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        return int(datetime.fromisoformat(text).timestamp())
    except ValueError:
        return None


def _parse_ytdlp_comments_payload(
    payload: Mapping[str, Any], *, limit: int, include_replies: bool, canonical_url: str
) -> CommentArchive:
    title = str(payload.get("title") or "").strip()
    raw_comments = payload.get("comments")
    if not isinstance(raw_comments, list):
        return CommentArchive(
            site="youtube",
            source_url=canonical_url,
            title=title,
            comments=(),
        )

    roots_order: list[str] = []
    roots_data: dict[str, dict[str, Any]] = {}
    replies_by_parent: dict[str, list[CommentItem]] = {}

    for entry in raw_comments:
        if not isinstance(entry, Mapping):
            continue
        cid = str(entry.get("id") or "").strip()
        if not cid:
            continue
        parent = str(entry.get("parent") or "root").strip()
        author = str(entry.get("author") or "Unknown").strip() or "Unknown"
        text = str(entry.get("text") or "").strip()
        ts_val = _safe_int(entry.get("timestamp"), 0)
        ts = ts_val if ts_val > 0 else None
        likes = max(0, _safe_int(entry.get("like_count"), 0))
        pinned = bool(entry.get("is_pinned"))

        if parent in {"", "root"}:
            if cid not in roots_data and len(roots_order) < limit:
                roots_order.append(cid)
                roots_data[cid] = {
                    "comment_id": cid,
                    "author": author,
                    "text": text,
                    "timestamp": ts,
                    "likes": likes,
                    "pinned": pinned,
                }
        elif include_replies:
            reply_item = CommentItem(
                comment_id=cid,
                parent_id=parent,
                author=author,
                text=text,
                timestamp=ts,
                likes=likes,
                pinned=False,
            )
            replies_by_parent.setdefault(parent, []).append(reply_item)

    items: list[CommentItem] = []
    for cid in roots_order:
        meta = roots_data[cid]
        items.append(
            CommentItem(
                comment_id=cid,
                parent_id=None,
                author=meta["author"],
                text=meta["text"],
                timestamp=meta["timestamp"],
                likes=meta["likes"],
                pinned=meta["pinned"],
                replies=tuple(replies_by_parent.get(cid, ())),
            )
        )

    return CommentArchive(
        site="youtube",
        source_url=canonical_url,
        title=title,
        comments=tuple(items),
    )


def _default_ytdlp_comments_runner(
    canonical_url: str, limit: int, include_replies: bool
) -> dict[str, Any]:
    ytdlp = shutil.which("yt-dlp")
    if not ytdlp:
        raise CommentError("yt-dlp is required to fetch YouTube comments without an API key.")
    reply_cap = "all" if include_replies else "0"
    cmd = [
        ytdlp,
        "--dump-single-json",
        "--skip-download",
        "--write-comments",
        "--no-warnings",
        "--extractor-args",
        f"youtube:max_comments=all,{limit},{reply_cap},100",
    ]
    deno = shutil.which("deno")
    if deno:
        cmd.extend(["--js-runtimes", f"deno:{deno}"])
    try:
        resolved_proxy = proxy_net.resolve_proxy()
        if resolved_proxy.url and resolved_proxy.source not in {"direct", "none"}:
            cmd.extend(["--proxy", resolved_proxy.url])
    except Exception:
        pass
    cmd.extend(["--", canonical_url])
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=90)
    if proc.returncode != 0:
        raise CommentError(f"yt-dlp comment fetch failed: {proc.stderr.strip()}")
    try:
        data = json.loads(proc.stdout)
    except json.JSONDecodeError:
        raise CommentError("yt-dlp returned invalid JSON for YouTube comments.") from None
    if not isinstance(data, dict):
        raise CommentError("yt-dlp returned unexpected JSON root for YouTube comments.")
    return data


def fetch_youtube_comments(
    video_url: str,
    *,
    limit: int = 100,
    include_replies: bool = True,
    api_key: str | None = None,
    ytdlp_runner: Callable[[str, int, bool], Mapping[str, Any]] | None = None,
    opener: Any | None = None,
    api_base_url: str = DEFAULT_YOUTUBE_API_BASE,
    allow_loopback: bool = False,
    timeout: float = 20.0,
) -> CommentArchive:
    """Fetch YouTube comments via Data API v3 with automatic fallback to ``yt-dlp`` on quota/403."""
    if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
        raise ValueError("limit must be an integer >= 1.")

    video_id = extract_youtube_video_id(video_url)
    canonical_url = f"https://www.youtube.com/watch?v={video_id}"
    fallback_note = ""

    if api_key is not None and isinstance(api_key, str) and api_key.strip():
        clean_key = api_key.strip()
        if _has_control_chars(clean_key):
            raise ValueError("YouTube api_key contains control characters.")
        validated_base = _validate_api_base(
            api_base_url,
            allowed_hosts=frozenset({"www.googleapis.com"}),
            allow_loopback=allow_loopback,
        )

        comments: list[CommentItem] = []
        page_token: str | None = None
        fallback_triggered = False

        while len(comments) < limit:
            page_size = min(100, limit - len(comments))
            params = {
                "part": "snippet,replies" if include_replies else "snippet",
                "videoId": video_id,
                "maxResults": str(page_size),
                "order": "relevance",
                "textFormat": "plainText",
                "key": clean_key,
            }
            if page_token:
                params["pageToken"] = page_token
            endpoint = f"{validated_base}/youtube/v3/commentThreads?{urlencode(params)}"
            status, data = _http_get_json(
                endpoint,
                headers={},
                opener=opener,
                timeout=timeout,
                secrets=(clean_key,),
            )
            if status in {403, 429}:
                fallback_triggered = True
                fallback_note = f"YouTube Data API returned HTTP {status}; fell back to yt-dlp."
                break
            if status != 200:
                raise CommentError(f"YouTube Data API returned HTTP {status}.")

            items = data.get("items")
            if not isinstance(items, list) or not items:
                break

            for thread in items:
                if len(comments) >= limit:
                    break
                if not isinstance(thread, Mapping):
                    continue
                snippet = thread.get("snippet") if isinstance(thread.get("snippet"), Mapping) else {}
                tlc = snippet.get("topLevelComment") if isinstance(snippet.get("topLevelComment"), Mapping) else {}
                tlc_snippet = tlc.get("snippet") if isinstance(tlc.get("snippet"), Mapping) else {}
                cid = str(tlc.get("id") or thread.get("id") or "").strip()
                if not cid:
                    continue
                replies_list: list[CommentItem] = []
                if include_replies and isinstance(thread.get("replies"), Mapping):
                    raw_rep = thread["replies"].get("comments")
                    if isinstance(raw_rep, list):
                        for rep in raw_rep:
                            if not isinstance(rep, Mapping):
                                continue
                            r_snip = rep.get("snippet") if isinstance(rep.get("snippet"), Mapping) else {}
                            r_id = str(rep.get("id") or "").strip()
                            if not r_id:
                                continue
                            replies_list.append(
                                CommentItem(
                                    comment_id=r_id,
                                    parent_id=cid,
                                    author=str(r_snip.get("authorDisplayName") or "Unknown").strip() or "Unknown",
                                    text=str(r_snip.get("textOriginal") or r_snip.get("textDisplay") or "").strip(),
                                    timestamp=_parse_iso_timestamp(r_snip.get("publishedAt")),
                                    likes=max(0, _safe_int(r_snip.get("likeCount"), 0)),
                                    pinned=False,
                                )
                            )

                comments.append(
                    CommentItem(
                        comment_id=cid,
                        parent_id=None,
                        author=str(tlc_snippet.get("authorDisplayName") or "Unknown").strip() or "Unknown",
                        text=str(tlc_snippet.get("textOriginal") or tlc_snippet.get("textDisplay") or "").strip(),
                        timestamp=_parse_iso_timestamp(tlc_snippet.get("publishedAt")),
                        likes=max(0, _safe_int(tlc_snippet.get("likeCount"), 0)),
                        pinned=False,
                        replies=tuple(replies_list),
                    )
                )

            page_token = data.get("nextPageToken") if isinstance(data.get("nextPageToken"), str) else None
            if not page_token:
                break

        if not fallback_triggered:
            return CommentArchive(
                site="youtube",
                source_url=canonical_url,
                title=video_id,
                comments=tuple(comments),
            )

    runner = ytdlp_runner if ytdlp_runner is not None else _default_ytdlp_comments_runner
    ytdlp_payload = runner(canonical_url, limit, include_replies)
    archive = _parse_ytdlp_comments_payload(
        ytdlp_payload, limit=limit, include_replies=include_replies, canonical_url=canonical_url
    )
    if fallback_note:
        return CommentArchive(
            site=archive.site,
            source_url=archive.source_url,
            title=archive.title,
            comments=archive.comments,
            truncated=archive.truncated,
            note=fallback_note,
        )
    return archive


def _format_utc_timestamp(ts: int | None) -> str:
    if ts is None or ts <= 0:
        return ""
    try:
        return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    except (OverflowError, OSError, ValueError):
        return ""


def _safe_http_url(url: str) -> str | None:
    raw = str(url or "").strip()
    parsed = urlsplit(raw)
    if parsed.scheme in {"http", "https"} and parsed.hostname and not _has_control_chars(raw):
        return raw
    return None


def _atomic_write_bytes(output_path: Path, data: bytes) -> Path:
    dest = Path(output_path)
    if dest.is_dir():
        raise ValueError(f"Output path must not be a directory: {dest}")
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb",
            dir=dest.parent,
            prefix=f".{dest.stem}.",
            suffix=f"{dest.suffix}.tmp",
            delete=False,
        ) as handle:
            tmp_path = Path(handle.name)
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, dest)
        tmp_path = None
    finally:
        if tmp_path is not None:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass
    return dest


def export_comments_html(archive: CommentArchive, output_path: Path) -> Path:
    """Export comments as a standalone light/dark responsive HTML page with strict XSS escaping."""
    escaped_title = html.escape(archive.title or "Comments", quote=True)
    escaped_site = html.escape(archive.site or "", quote=True)
    safe_source = _safe_http_url(archive.source_url)
    source_html = (
        f'<a href="{html.escape(safe_source, quote=True)}" rel="noopener noreferrer">{html.escape(safe_source, quote=True)}</a>'
        if safe_source
        else html.escape(archive.source_url or "", quote=True)
    )
    note_html = (
        f'<p class="note">{html.escape(archive.note, quote=True)}</p>'
        if archive.note
        else ""
    )

    def _render_card(item: CommentItem, *, is_reply: bool) -> str:
        badge = '<span class="badge">Pinned</span>' if item.pinned else ""
        ts_str = _format_utc_timestamp(item.timestamp)
        meta_parts = [
            f'<strong class="author">{html.escape(item.author, quote=True)}</strong>',
            badge,
            f'<span class="meta">Likes: {int(item.likes)}</span>',
        ]
        if ts_str:
            meta_parts.append(f'<span class="meta">{html.escape(ts_str, quote=True)}</span>')
        body = html.escape(item.text, quote=True).replace("\n", "<br>")

        imgs = []
        for img_url in item.images:
            safe_img = _safe_http_url(img_url)
            if safe_img:
                escaped_img = html.escape(safe_img, quote=True)
                imgs.append(f'<a href="{escaped_img}" rel="noopener noreferrer">[image]</a>')
        img_block = f'<div class="images">{" ".join(imgs)}</div>' if imgs else ""

        replies_block = ""
        if not is_reply and item.replies:
            inner = "\n".join(_render_card(r, is_reply=True) for r in item.replies)
            replies_block = f'<div class="replies">{inner}</div>'

        cls = "card reply" if is_reply else "card"
        return (
            f'<article class="{cls}">'
            f'<header>{" ".join(p for p in meta_parts if p)}</header>'
            f'<p class="body">{body}</p>'
            f"{img_block}{replies_block}"
            f"</article>"
        )

    cards = "\n".join(_render_card(c, is_reply=False) for c in archive.comments)
    if not cards:
        cards = '<p class="empty">No comments archived.</p>'

    doc = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{escaped_title}</title>
<style>
:root {{ color-scheme: light dark; --bg: #fafafa; --fg: #18181b; --card: #ffffff; --border: #e4e4e7; --muted: #52525b; --accent: #2563eb; }}
@media (prefers-color-scheme: dark) {{ :root {{ --bg: #0f1115; --fg: #f4f4f5; --card: #181b22; --border: #272b36; --muted: #a1a1aa; --accent: #60a5fa; }} }}
body {{ margin: 0; font-family: -apple-system, BlinkMacSystemFont, "PingFang SC", "Segoe UI", sans-serif; background: var(--bg); color: var(--fg); line-height: 1.55; }}
main {{ max-width: 860px; margin: 0 auto; padding: 24px 16px 48px; }}
h1 {{ font-size: 1.4rem; margin: 0 0 8px; }}
.sub {{ color: var(--muted); font-size: 0.9rem; margin: 0 0 16px; word-break: break-all; }}
.note {{ padding: 10px 12px; border-left: 3px solid var(--accent); background: var(--card); margin: 0 0 16px; }}
.card {{ background: var(--card); border: 1px solid var(--border); border-radius: 10px; padding: 12px 14px; margin-bottom: 12px; }}
.card header {{ display: flex; flex-wrap: wrap; gap: 8px; align-items: center; margin-bottom: 6px; }}
.meta {{ color: var(--muted); font-size: 0.85rem; }}
.badge {{ background: var(--accent); color: #fff; font-size: 0.72rem; padding: 1px 6px; border-radius: 4px; }}
.body {{ margin: 0; white-space: pre-wrap; word-break: break-word; }}
.replies {{ margin-top: 10px; padding-left: 14px; border-left: 2px solid var(--border); }}
.reply {{ margin-bottom: 8px; }}
.images {{ margin-top: 6px; font-size: 0.85rem; }}
a {{ color: var(--accent); }}
</style>
</head>
<body>
<main>
<h1>{escaped_title}</h1>
<p class="sub">{escaped_site} &middot; {len(archive.comments)} top-level comments &middot; {source_html}</p>
{note_html}
{cards}
</main>
</body>
</html>
"""
    return _atomic_write_bytes(output_path, doc.encode("utf-8"))


def neutralize_csv_cell(value: Any) -> str:
    """Neutralize spreadsheet formula injection in CSV string cells."""
    text = "" if value is None else str(value)
    if not text:
        return ""
    stripped = text.lstrip(" \t\r\n")
    if text[0] in _CSV_FORMULA_PREFIXES or (stripped and stripped[0] in ("=", "+", "-", "@")):
        return "'" + text
    return text


def export_comments_csv(archive: CommentArchive, output_path: Path) -> Path:
    """Export comments as UTF-8 BOM CSV with spreadsheet formula-injection neutralization."""
    buf = io.StringIO(newline="")
    writer = csv.writer(buf)
    writer.writerow(
        ["type", "comment_id", "parent_id", "author", "timestamp", "likes", "pinned", "text"]
    )

    for comment in archive.comments:
        writer.writerow(
            [
                "comment",
                neutralize_csv_cell(comment.comment_id),
                "",
                neutralize_csv_cell(comment.author),
                _format_utc_timestamp(comment.timestamp),
                int(comment.likes),
                "yes" if comment.pinned else "no",
                neutralize_csv_cell(comment.text),
            ]
        )
        for reply in comment.replies:
            writer.writerow(
                [
                    "reply",
                    neutralize_csv_cell(reply.comment_id),
                    neutralize_csv_cell(reply.parent_id or comment.comment_id),
                    neutralize_csv_cell(reply.author),
                    _format_utc_timestamp(reply.timestamp),
                    int(reply.likes),
                    "no",
                    neutralize_csv_cell(reply.text),
                ]
            )

    return _atomic_write_bytes(output_path, buf.getvalue().encode("utf-8-sig"))


def _xml_safe_text(value: Any) -> str:
    raw = "" if value is None else str(value)
    return xml_escape(_ILLEGAL_XML_RE.sub("", raw))


def _xlsx_inline_str_cell(ref: str, value: Any, *, style: int | None = None) -> str:
    style_attr = f' s="{style}"' if style is not None else ""
    return f'<c r="{ref}" t="inlineStr"{style_attr}><is><t xml:space="preserve">{_xml_safe_text(value)}</t></is></c>'


def _xlsx_num_cell(ref: str, value: int) -> str:
    return f'<c r="{ref}" t="n"><v>{int(value)}</v></c>'


def export_comments_xlsx(archive: CommentArchive, output_path: Path) -> Path:
    """Export comments as a pure-stdlib OOXML ``.xlsx`` with ``outlineLevel="1"`` collapsible replies."""
    headers = ("Type", "Comment ID", "Parent ID", "Author", "Timestamp", "Likes", "Pinned", "Text")
    cols = ("A", "B", "C", "D", "E", "F", "G", "H")

    row_xml: list[str] = []
    header_cells = "".join(
        _xlsx_inline_str_cell(f"{col}1", title, style=1) for col, title in zip(cols, headers)
    )
    row_xml.append(f'<row r="1">{header_cells}</row>')

    row_idx = 2
    has_replies = False
    for comment in archive.comments:
        cells = "".join(
            (
                _xlsx_inline_str_cell(f"A{row_idx}", "comment"),
                _xlsx_inline_str_cell(f"B{row_idx}", comment.comment_id),
                _xlsx_inline_str_cell(f"C{row_idx}", ""),
                _xlsx_inline_str_cell(f"D{row_idx}", comment.author),
                _xlsx_inline_str_cell(f"E{row_idx}", _format_utc_timestamp(comment.timestamp)),
                _xlsx_num_cell(f"F{row_idx}", comment.likes),
                _xlsx_inline_str_cell(f"G{row_idx}", "yes" if comment.pinned else "no"),
                _xlsx_inline_str_cell(f"H{row_idx}", comment.text),
            )
        )
        row_xml.append(f'<row r="{row_idx}">{cells}</row>')
        row_idx += 1

        for reply in comment.replies:
            has_replies = True
            r_cells = "".join(
                (
                    _xlsx_inline_str_cell(f"A{row_idx}", "reply"),
                    _xlsx_inline_str_cell(f"B{row_idx}", reply.comment_id),
                    _xlsx_inline_str_cell(f"C{row_idx}", reply.parent_id or comment.comment_id),
                    _xlsx_inline_str_cell(f"D{row_idx}", reply.author),
                    _xlsx_inline_str_cell(f"E{row_idx}", _format_utc_timestamp(reply.timestamp)),
                    _xlsx_num_cell(f"F{row_idx}", reply.likes),
                    _xlsx_inline_str_cell(f"G{row_idx}", "no"),
                    _xlsx_inline_str_cell(f"H{row_idx}", reply.text),
                )
            )
            row_xml.append(f'<row r="{row_idx}" outlineLevel="1">{r_cells}</row>')
            row_idx += 1

    outline_attr = ' outlineLevelRow="1"' if has_replies else ""
    sheet_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        '<sheetPr><outlinePr summaryBelow="0"/></sheetPr>'
        '<sheetViews><sheetView tabSelected="1" workbookViewId="0"/></sheetViews>'
        f'<sheetFormatPr defaultRowHeight="15"{outline_attr}/>'
        f'<sheetData>{"".join(row_xml)}</sheetData>'
        "</worksheet>"
    )

    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
        '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
        '<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>'
        "</Types>"
    )
    root_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
        "</Relationships>"
    )
    workbook_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        '<sheets><sheet name="Comments" sheetId="1" r:id="rId1"/></sheets>'
        "</workbook>"
    )
    workbook_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>'
        '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>'
        "</Relationships>"
    )
    styles_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        '<fonts count="2">'
        '<font><sz val="11"/><name val="Calibri"/></font>'
        '<font><b/><sz val="11"/><name val="Calibri"/></font>'
        "</fonts>"
        '<fills count="1"><fill><patternFill patternType="none"/></fill></fills>'
        '<borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders>'
        '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
        '<cellXfs count="2">'
        '<xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>'
        '<xf numFmtId="0" fontId="1" fillId="0" borderId="0" xfId="0" applyFont="1"/>'
        "</cellXfs>"
        "</styleSheet>"
    )

    zip_buf = io.BytesIO()
    with zipfile.ZipFile(zip_buf, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", content_types.encode("utf-8"))
        zf.writestr("_rels/.rels", root_rels.encode("utf-8"))
        zf.writestr("xl/workbook.xml", workbook_xml.encode("utf-8"))
        zf.writestr("xl/_rels/workbook.xml.rels", workbook_rels.encode("utf-8"))
        zf.writestr("xl/styles.xml", styles_xml.encode("utf-8"))
        zf.writestr("xl/worksheets/sheet1.xml", sheet_xml.encode("utf-8"))

    return _atomic_write_bytes(output_path, zip_buf.getvalue())


def _clean_md_line(text: str) -> str:
    return " ".join(_ILLEGAL_XML_RE.sub("", str(text or "")).splitlines()).strip()


def export_comments_markdown(archive: CommentArchive, output_path: Path) -> Path:
    """Export comments as clean Markdown with pinned badges, likes, and indented replies."""
    lines = [
        f"# {_clean_md_line(archive.title or 'Comments')}",
        "",
        f"- Site: `{_clean_md_line(archive.site)}`",
        f"- Source: {_clean_md_line(archive.source_url)}",
        f"- Top-level comments: {len(archive.comments)}",
    ]
    if archive.truncated:
        lines.append(f"- Note: {_clean_md_line(archive.note or 'Partial archive (truncated).')}")
    elif archive.note:
        lines.append(f"- Note: {_clean_md_line(archive.note)}")
    lines.append("")

    if not archive.comments:
        lines.append("_No comments found._")
    else:
        for item in archive.comments:
            badge = "**[Pinned]** " if item.pinned else ""
            ts = _format_utc_timestamp(item.timestamp)
            ts_part = f" · {ts}" if ts else ""
            author = _clean_md_line(item.author)
            body = _clean_md_line(item.text)
            lines.append(f"- {badge}**{author}** (likes: {int(item.likes)}{ts_part}): {body}")
            for reply in item.replies:
                r_ts = _format_utc_timestamp(reply.timestamp)
                r_ts_part = f" · {r_ts}" if r_ts else ""
                r_author = _clean_md_line(reply.author)
                r_body = _clean_md_line(reply.text)
                lines.append(
                    f"  - **{r_author}** (likes: {int(reply.likes)}{r_ts_part}): {r_body}"
                )

    return _atomic_write_bytes(output_path, ("\n".join(lines) + "\n").encode("utf-8"))
