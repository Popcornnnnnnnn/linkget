"""Clean-room generic web media sniffer (static HTML/manifest + dynamic CDP)."""
from __future__ import annotations

import base64
from dataclasses import dataclass, field
import hashlib
import html as html_lib
from html.parser import HTMLParser
import ipaddress
import json
import math
import os
from pathlib import Path
import re
import shutil
import signal
import socket
import struct
import subprocess
import tempfile
import time
from typing import Any, Callable, Iterable
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit, urlunsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener
import xml.etree.ElementTree as ET


DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
MAX_URL_LENGTH = 4096
MAX_FETCH_BYTES = 5_000_000
MAX_REDIRECTS = 5

_CGNAT_NET = ipaddress.ip_network("100.64.0.0/10")

_SAFE_HEADER_ALLOWLIST: dict[str, str] = {
    "referer": "Referer",
    "origin": "Origin",
    "user-agent": "User-Agent",
}

_SENSITIVE_QUERY_KEYS: frozenset[str] = frozenset(
    {
        "token",
        "access_token",
        "refresh_token",
        "id_token",
        "auth",
        "auth_token",
        "authorization",
        "key",
        "apikey",
        "api_key",
        "sig",
        "signature",
        "cookie",
        "secret",
        "password",
        "passwd",
        "session",
        "session_id",
        "sid",
        "jwt",
        "hdnea",
        "hdnts",
        "x-amz-signature",
        "x-amz-security-token",
        "x-amz-credential",
    }
)

_VIDEO_EXTENSIONS: frozenset[str] = frozenset({"mp4", "webm", "mov", "m4v", "mkv", "flv", "ogv", "3gp"})
_AUDIO_EXTENSIONS: frozenset[str] = frozenset({"m4a", "mp3", "aac", "ogg", "opus", "flac", "wav", "weba"})
_MANIFEST_EXTENSIONS: dict[str, str] = {"m3u8": "hls", "m3u": "hls", "mpd": "dash"}
_SEGMENT_EXTENSIONS: frozenset[str] = frozenset({"ts", "m4s", "m4i", "cmfv", "cmfa", "fmp4", "vtt", "srt"})
_ALL_MEDIA_EXTENSIONS: frozenset[str] = _VIDEO_EXTENSIONS | _AUDIO_EXTENSIONS | frozenset(_MANIFEST_EXTENSIONS)

_HLS_MIMES: frozenset[str] = frozenset(
    {
        "application/vnd.apple.mpegurl",
        "application/x-mpegurl",
        "audio/mpegurl",
        "audio/x-mpegurl",
    }
)
_DASH_MIMES: frozenset[str] = frozenset({"application/dash+xml"})

_MEDIA_URL_IN_TEXT_RE = re.compile(
    r"""(?P<q>["'])(?P<url>(?:https?:\\?/\\?/|\\?/)[^"'<>\s\\]*(?:\\\/[^"'<>\s\\]*)*\.(?:m3u8|mpd|mp4|webm|mov|m4v|m4a|mp3|aac|ogg|opus|flac|wav)(?:\?[^"'<>\s]*)?)(?P=q)""",
    re.IGNORECASE,
)
_JSON_MEDIA_KEY_RE = re.compile(
    r"""["'](?:videoUrl|video_url|playUrl|play_url|streamUrl|stream_url|hlsUrl|hls_url|dashUrl|dash_url|mp4Url|mp4_url|m3u8Url|m3u8_url|mediaUrl|media_url|m3u8|mpd)["']\s*:\s*["'](?P<url>[^"'<>\s]+)["']""",
    re.IGNORECASE,
)
_HLS_ATTR_RE = re.compile(r"""([A-Z0-9-]+)=("([^"]*)"|[^,\r\n]*)""")
_ISO_DURATION_RE = re.compile(
    r"^P(?:(?P<days>\d+(?:\.\d+)?)D)?(?:T(?:(?P<hours>\d+(?:\.\d+)?)H)?(?:(?P<minutes>\d+(?:\.\d+)?)M)?(?:(?P<seconds>\d+(?:\.\d+)?)S)?)?$",
    re.IGNORECASE,
)

_AD_PATH_RE = re.compile(
    r"(?:^|[/_.-])(?:ads?|preroll|midroll|postroll|advert(?:ising)?|doubleclick|googlesyndication|"
    r"adservice|adsystem|vast|vpaid|preview|teaser|bumper|commercial|sponsor(?:ed)?)(?:$|[/_.-])",
    re.IGNORECASE,
)

_DRM_HLS_KEYFORMATS = (
    ("com.widevine", "Widevine DRM detected in HLS manifest"),
    ("edef8ba9-79d6-4ace-a3c8-27dcd51d21ed", "Widevine DRM detected in HLS manifest"),
    ("com.apple.fps", "FairPlay DRM detected in HLS manifest"),
    ("com.microsoft.playready", "PlayReady DRM detected in HLS manifest"),
    ("9a04f079-9840-4286-ab92-e65be0885f95", "PlayReady DRM detected in HLS manifest"),
)
_DRM_DASH_SCHEMES = (
    ("edef8ba9-79d6-4ace-a3c8-27dcd51d21ed", "Widevine DRM detected in DASH manifest"),
    ("9a04f079-9840-4286-ab92-e65be0885f95", "PlayReady DRM detected in DASH manifest"),
    ("com.apple.fps", "FairPlay DRM detected in DASH manifest"),
    ("urn:mpeg:dash:mp4protection:2011", "CENC ContentProtection DRM detected in DASH manifest"),
    ("e2719d58-a985-b3c9-781a-b030af78d30e", "ClearKey DRM detected in DASH manifest"),
)
_DRM_CDP_URL_RE = re.compile(
    r"(?:widevine|playready|fairplay|wvproxy|acquirelicense|getlicense|fps/ckc|/drm(?:/|$|\?)|/license(?:/|$|\?)|license[-_]?server|(?:^|\.)drm\.)",
    re.IGNORECASE,
)
_DRM_CDP_MIME_RE = re.compile(
    r"(?:widevine|playready|fairplay|clearkey)",
    re.IGNORECASE,
)
_XXE_RE = re.compile(r"<!(?:DOCTYPE|ENTITY)\b", re.IGNORECASE)

_CHROMIUM_MACOS_PATHS = (
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser",
    "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
    "/Applications/Chromium.app/Contents/MacOS/Chromium",
)
_CHROMIUM_PATH_NAMES = ("google-chrome", "chromium", "chromium-browser", "brave-browser", "microsoft-edge")


@dataclass
class SniffedMedia:
    """Single discovered media stream or manifest."""

    url: str
    kind: str = "video"
    content_type: str | None = None
    ext: str | None = None
    resolution: str | None = None
    codec: str | None = None
    duration_seconds: float | None = None
    filesize_bytes: int | None = None
    headers: dict[str, str] = field(default_factory=dict)
    is_ad_or_preview: bool = False
    is_drm: bool = False
    source: str = "static"

    def __post_init__(self) -> None:
        if self.kind not in {"video", "audio", "hls", "dash"}:
            raise ValueError(f"Unsupported media kind: {self.kind!r}")
        if self.source not in {"static", "dynamic"}:
            raise ValueError(f"Unsupported media source: {self.source!r}")
        self.headers = sanitize_headers(self.headers)

    def to_dict(self) -> dict[str, Any]:
        return {
            "url": self.url,
            "kind": self.kind,
            "content_type": self.content_type,
            "ext": self.ext,
            "resolution": self.resolution,
            "codec": self.codec,
            "duration_seconds": self.duration_seconds,
            "filesize_bytes": self.filesize_bytes,
            "headers": sanitize_headers(self.headers),
            "is_ad_or_preview": self.is_ad_or_preview,
            "is_drm": self.is_drm,
            "source": self.source,
        }


@dataclass
class SniffResult:
    """Aggregated result of static and/or dynamic media sniffing."""

    page_url: str
    media: list[SniffedMedia] = field(default_factory=list)
    drm_detected: bool = False
    drm_reason: str | None = None
    errors: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "page_url": self.page_url,
            "media": [item.to_dict() for item in self.media],
            "drm_detected": self.drm_detected,
            "drm_reason": self.drm_reason,
            "errors": list(self.errors),
        }


def sanitize_headers(headers: dict[str, str] | None) -> dict[str, str]:
    """Keep only non-sensitive playback headers (Referer, Origin, User-Agent)."""
    if not headers:
        return {}
    clean: dict[str, str] = {}
    for key, value in headers.items():
        if not isinstance(key, str) or value is None:
            continue
        canonical = _SAFE_HEADER_ALLOWLIST.get(key.strip().lower())
        if not canonical:
            continue
        text = str(value).strip()
        if not text or any(ord(ch) < 32 or ord(ch) == 127 for ch in text):
            continue
        clean[canonical] = text
    return clean


def redact_url(url: str) -> str:
    """Redact credentials and sensitive query parameters for safe logs and error strings."""
    try:
        parsed = urlsplit(url)
    except ValueError:
        return "<invalid-url>"
    netloc = parsed.hostname or ""
    if parsed.port:
        netloc = f"{netloc}:{parsed.port}"
    if ":" in (parsed.hostname or "") and not netloc.startswith("["):
        netloc = f"[{parsed.hostname}]" + (f":{parsed.port}" if parsed.port else "")
    query = ""
    if parsed.query:
        pairs = []
        for k, v in parse_qsl(parsed.query, keep_blank_values=True):
            if k.lower() in _SENSITIVE_QUERY_KEYS:
                pairs.append((k, "REDACTED"))
            else:
                pairs.append((k, v))
        query = urlencode(pairs)
    return urlunsplit((parsed.scheme, netloc, parsed.path, query, ""))


def _classify_ip(addr_text: str) -> tuple[bool, bool]:
    """Return (is_public, is_loopback) for an IP address string."""
    try:
        ip = ipaddress.ip_address(addr_text.split("%", 1)[0])
    except ValueError:
        return False, False
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    if ip.is_loopback:
        return False, True
    if isinstance(ip, ipaddress.IPv4Address) and ip in _CGNAT_NET:
        return False, False
    is_pub = (
        ip.is_global
        and not ip.is_private
        and not ip.is_loopback
        and not ip.is_link_local
        and not ip.is_multicast
        and not ip.is_reserved
        and not ip.is_unspecified
    )
    return is_pub, False


def _ip_allowed(addr_text: str, *, allow_loopback: bool) -> bool:
    is_pub, is_loop = _classify_ip(addr_text)
    if is_pub:
        return True
    return allow_loopback and is_loop


def validate_sniff_url(
    url: str,
    *,
    allow_loopback: bool = False,
    resolve_dns: bool = True,
) -> str:
    """Validate an HTTP(S) URL against SSRF (blocking private/local/non-http targets)."""
    if not isinstance(url, str):
        raise ValueError("URL must be a string.")
    if any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in url):
        raise ValueError("URL must not contain whitespace or control characters.")
    if not url or len(url) > MAX_URL_LENGTH:
        raise ValueError("A bounded http/https URL is required.")
    try:
        parsed = urlsplit(url)
        port = parsed.port
    except ValueError as error:
        raise ValueError("Invalid URL.") from error
    if parsed.scheme.lower() not in {"http", "https"}:
        raise ValueError(f"Unsupported URL scheme {parsed.scheme!r}; only http and https are allowed.")
    if not parsed.hostname or parsed.username or parsed.password:
        raise ValueError("URL must include a hostname and must not embed credentials.")
    if port is not None and not (1 <= port <= 65535):
        raise ValueError("Invalid URL port.")

    host = parsed.hostname.lower().rstrip(".")
    if not host:
        raise ValueError("URL hostname is empty.")

    loopback_names = {"localhost", "localhost.localdomain", "ip6-localhost", "ip6-loopback"}
    if host in loopback_names:
        if not allow_loopback:
            raise ValueError("Refusing loopback or localhost URL.")
        return url

    if host.endswith((".local", ".internal", ".localhost", ".arpa", ".home.arpa")):
        raise ValueError("Refusing non-public or internal hostname.")

    # Check literal IPv4/IPv6 addresses.
    is_literal_ip = False
    try:
        ipaddress.ip_address(host)
        is_literal_ip = True
    except ValueError:
        pass
    if is_literal_ip:
        if not _ip_allowed(host, allow_loopback=allow_loopback):
            raise ValueError("Refusing private, loopback, or link-local IP address.")
        return url

    # Catch alternative IPv4 encodings (e.g. integer 2130706433, hex 0x7f000001).
    try:
        canonical_ip = socket.inet_ntoa(socket.inet_aton(host))
    except OSError:
        canonical_ip = None
    if canonical_ip is not None:
        if not _ip_allowed(canonical_ip, allow_loopback=allow_loopback):
            raise ValueError("Refusing private, loopback, or link-local IP address.")
        return url

    if "." not in host:
        raise ValueError("Refusing unqualified or internal hostname.")

    if resolve_dns:
        target_port = port or (443 if parsed.scheme.lower() == "https" else 80)
        try:
            infos = socket.getaddrinfo(host, target_port, type=socket.SOCK_STREAM)
        except OSError as error:
            raise ValueError(f"Could not resolve host {host}: {error}") from error
        if not infos:
            raise ValueError(f"Host {host} resolved to no network addresses.")
        for info in infos:
            resolved_ip = info[4][0]
            if not _ip_allowed(resolved_ip, allow_loopback=allow_loopback):
                if __package__:
                    from . import web_article
                else:
                    import web_article  # type: ignore[no-redef]
                if web_article._is_fake_ip_dns_address(resolved_ip) and web_article._fake_ip_proxy_active():
                    continue
                raise ValueError(f"Host {host} resolved to disallowed address.")
    return url


def _origin_of(url: str) -> tuple[str, str, int]:
    parsed = urlsplit(url)
    scheme = parsed.scheme.lower()
    host = (parsed.hostname or "").lower().rstrip(".")
    port = parsed.port or (443 if scheme == "https" else 80)
    return (scheme, host, port)


def _canonical_dedup_key(url: str) -> str:
    parsed = urlsplit(url)
    return urlunsplit((parsed.scheme.lower(), parsed.netloc, parsed.path, parsed.query, ""))


def _extension_of_url(url: str) -> str | None:
    path = urlsplit(url).path
    name = path.rsplit("/", 1)[-1]
    if "." not in name:
        return None
    ext = name.rsplit(".", 1)[-1].lower()
    if re.fullmatch(r"[a-z0-9]{2,6}", ext):
        return ext
    return None


def _is_raw_segment_url(url: str, content_type: str | None = None) -> bool:
    ext = _extension_of_url(url)
    if ext in _SEGMENT_EXTENSIONS:
        return True
    mime = (content_type or "").split(";", 1)[0].strip().lower()
    if mime == "video/mp2t" and ext in {None, "ts"}:
        return True
    return False


def _classify_media_type(url: str, content_type: str | None = None) -> tuple[str | None, str | None]:
    """Return (kind, ext) or (None, None) if URL/MIME does not represent supported media."""
    if _is_raw_segment_url(url, content_type):
        return None, None
    ext = _extension_of_url(url)
    mime = (content_type or "").split(";", 1)[0].strip().lower()

    if mime in _HLS_MIMES or ext in {"m3u8", "m3u"}:
        return "hls", ext or "m3u8"
    if mime in _DASH_MIMES or ext == "mpd":
        return "dash", ext or "mpd"
    if mime.startswith("audio/"):
        inferred = ext if ext in _AUDIO_EXTENSIONS else {
            "audio/mpeg": "mp3",
            "audio/mp4": "m4a",
            "audio/aac": "aac",
            "audio/ogg": "ogg",
            "audio/opus": "opus",
            "audio/webm": "weba",
            "audio/flac": "flac",
            "audio/wav": "wav",
            "audio/x-wav": "wav",
        }.get(mime)
        return "audio", inferred
    if mime.startswith("video/"):
        inferred = ext if ext in _VIDEO_EXTENSIONS else {
            "video/mp4": "mp4",
            "video/webm": "webm",
            "video/quicktime": "mov",
            "video/x-matroska": "mkv",
            "video/x-flv": "flv",
            "video/ogg": "ogv",
        }.get(mime)
        return "video", inferred

    if ext in _VIDEO_EXTENSIONS:
        return "video", ext
    if ext in _AUDIO_EXTENSIONS:
        return "audio", ext
    return None, None


def is_ad_or_preview_url(
    url: str,
    *,
    duration_seconds: float | None = None,
    filesize_bytes: int | None = None,
    kind: str = "video",
) -> bool:
    """Heuristically classify short previews, tiny stubs, and ad media URLs."""
    if duration_seconds is not None and math.isfinite(duration_seconds) and 0 < duration_seconds < 10.0:
        return True
    if kind == "video" and filesize_bytes is not None and 0 < filesize_bytes < 50_000:
        return True
    parsed = urlsplit(url)
    host_and_path = f"{parsed.hostname or ''}{parsed.path}"
    return bool(_AD_PATH_RE.search(host_and_path))


def _parse_iso_duration(text: str | None) -> float | None:
    if not text:
        return None
    match = _ISO_DURATION_RE.fullmatch(text.strip())
    if not match:
        return None
    days = float(match.group("days") or 0.0)
    hours = float(match.group("hours") or 0.0)
    minutes = float(match.group("minutes") or 0.0)
    seconds = float(match.group("seconds") or 0.0)
    total = days * 86400.0 + hours * 3600.0 + minutes * 60.0 + seconds
    return round(total, 3) if total > 0 and math.isfinite(total) else None


def _parse_hls_attributes(attr_text: str) -> dict[str, str]:
    attrs: dict[str, str] = {}
    for match in _HLS_ATTR_RE.finditer(attr_text):
        key = match.group(1).upper()
        val = match.group(3) if match.group(3) is not None else match.group(2)
        attrs[key] = val.strip()
    return attrs


def parse_hls_manifest(
    manifest_url: str,
    text: str,
    *,
    headers: dict[str, str] | None = None,
    source: str = "static",
) -> tuple[list[SniffedMedia], bool, str | None]:
    """Parse an HLS master or media playlist into SniffedMedia entries + DRM status."""
    safe_headers = sanitize_headers(headers)
    drm_detected = False
    drm_reason: str | None = None

    variants: list[SniffedMedia] = []
    audio_tracks: list[SniffedMedia] = []
    total_duration = 0.0
    has_segments = False
    pending_stream_inf: dict[str, str] | None = None

    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue

        upper = line.upper()
        if upper.startswith(("#EXT-X-KEY:", "#EXT-X-SESSION-KEY:")):
            attrs = _parse_hls_attributes(line.split(":", 1)[1])
            method = attrs.get("METHOD", "").upper()
            keyformat = attrs.get("KEYFORMAT", "").lower()
            line_lower = line.lower()
            if method.startswith("SAMPLE-AES"):
                drm_detected = True
                drm_reason = drm_reason or f"HLS {method} DRM detected"
            for marker, reason in _DRM_HLS_KEYFORMATS:
                if marker in keyformat or marker in line_lower:
                    drm_detected = True
                    drm_reason = reason
                    break
            continue

        if upper.startswith("#EXT-X-STREAM-INF:"):
            pending_stream_inf = _parse_hls_attributes(line.split(":", 1)[1])
            continue

        if upper.startswith("#EXT-X-MEDIA:"):
            attrs = _parse_hls_attributes(line.split(":", 1)[1])
            media_type = attrs.get("TYPE", "").upper()
            uri = attrs.get("URI", "").strip()
            if media_type == "AUDIO" and uri:
                resolved = urljoin(manifest_url, uri)
                if not _is_raw_segment_url(resolved):
                    audio_tracks.append(
                        SniffedMedia(
                            url=resolved,
                            kind="audio",
                            content_type="application/vnd.apple.mpegurl",
                            ext=_extension_of_url(resolved) or "m3u8",
                            headers=safe_headers,
                            is_ad_or_preview=is_ad_or_preview_url(resolved, kind="audio"),
                            is_drm=drm_detected,
                            source=source,
                        )
                    )
            continue

        if upper.startswith("#EXTINF:"):
            has_segments = True
            dur_part = line.split(":", 1)[1].split(",", 1)[0].strip()
            try:
                val = float(dur_part)
                if math.isfinite(val) and val > 0:
                    total_duration += val
            except ValueError:
                pass
            continue

        if line.startswith("#"):
            continue

        if pending_stream_inf is not None:
            resolved = urljoin(manifest_url, line)
            resolution = pending_stream_inf.get("RESOLUTION") or None
            codecs = pending_stream_inf.get("CODECS") or None
            if not _is_raw_segment_url(resolved):
                variants.append(
                    SniffedMedia(
                        url=resolved,
                        kind="hls",
                        content_type="application/vnd.apple.mpegurl",
                        ext=_extension_of_url(resolved) or "m3u8",
                        resolution=resolution,
                        codec=codecs,
                        headers=safe_headers,
                        is_ad_or_preview=is_ad_or_preview_url(resolved, kind="hls"),
                        is_drm=drm_detected,
                        source=source,
                    )
                )
            pending_stream_inf = None
        else:
            # Segment line in a media playlist — intentionally ignored (never emit .ts/.m4s chunks).
            has_segments = True

    if variants:
        if drm_detected:
            for item in variants:
                item.is_drm = True
        for track in audio_tracks:
            if drm_detected:
                track.is_drm = True
        return variants + audio_tracks, drm_detected, drm_reason

    duration = round(total_duration, 3) if has_segments and total_duration > 0 else None
    entry = SniffedMedia(
        url=manifest_url,
        kind="hls",
        content_type="application/vnd.apple.mpegurl",
        ext=_extension_of_url(manifest_url) or "m3u8",
        duration_seconds=duration,
        headers=safe_headers,
        is_ad_or_preview=is_ad_or_preview_url(manifest_url, duration_seconds=duration, kind="hls"),
        is_drm=drm_detected,
        source=source,
    )
    return [entry] + audio_tracks, drm_detected, drm_reason


def _xml_local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag


def parse_dash_manifest(
    manifest_url: str,
    text: str,
    *,
    headers: dict[str, str] | None = None,
    source: str = "static",
) -> tuple[list[SniffedMedia], bool, str | None]:
    """Parse a DASH MPD manifest into SniffedMedia entries + DRM status (XXE-safe)."""
    if _XXE_RE.search(text):
        raise ValueError("Refusing XML manifest containing DOCTYPE or ENTITY declarations.")
    safe_headers = sanitize_headers(headers)
    try:
        root = ET.fromstring(text)
    except ET.ParseError as error:
        raise ValueError(f"Invalid DASH MPD XML: {error}") from error

    duration = _parse_iso_duration(root.attrib.get("mediaPresentationDuration"))
    drm_detected = False
    drm_reason: str | None = None

    for elem in root.iter():
        if _xml_local_name(elem.tag) == "ContentProtection":
            scheme = (elem.attrib.get("schemeIdUri") or "").lower()
            value = (elem.attrib.get("value") or "").lower()
            matched_reason = None
            for marker, reason in _DRM_DASH_SCHEMES:
                if marker in scheme:
                    matched_reason = reason
                    break
            if matched_reason is None:
                matched_reason = f"DASH ContentProtection DRM detected ({value or scheme or 'unknown'})"
            drm_detected = True
            if drm_reason is None or "Widevine" in matched_reason or "PlayReady" in matched_reason or "FairPlay" in matched_reason:
                drm_reason = matched_reason

    results: list[SniffedMedia] = []
    best_video_res: str | None = None
    best_video_height = -1
    best_video_codec: str | None = None

    for elem in root.iter():
        if _xml_local_name(elem.tag) != "AdaptationSet":
            continue
        set_mime = (elem.attrib.get("mimeType") or "").lower()
        set_content_type = (elem.attrib.get("contentType") or "").lower()
        for child in elem:
            if _xml_local_name(child.tag) != "Representation":
                continue
            rep_mime = (child.attrib.get("mimeType") or set_mime).lower()
            is_audio = rep_mime.startswith("audio/") or set_content_type == "audio"
            width = child.attrib.get("width")
            height = child.attrib.get("height")
            codec = child.attrib.get("codecs") or elem.attrib.get("codecs") or None
            resolution = f"{width}x{height}" if width and height else None
            if not is_audio and height:
                try:
                    h_val = int(height)
                except ValueError:
                    h_val = -1
                if h_val > best_video_height:
                    best_video_height = h_val
                    best_video_res = resolution
                    best_video_codec = codec

            # Capture standalone direct BaseURL media files (ignoring .m4s segments).
            for sub in child:
                if _xml_local_name(sub.tag) == "BaseURL" and sub.text and sub.text.strip():
                    candidate_url = urljoin(manifest_url, sub.text.strip())
                    if _is_raw_segment_url(candidate_url, rep_mime):
                        continue
                    ext = _extension_of_url(candidate_url)
                    if ext in _VIDEO_EXTENSIONS or ext in _AUDIO_EXTENSIONS:
                        kind = "audio" if (is_audio or ext in _AUDIO_EXTENSIONS) else "video"
                        results.append(
                            SniffedMedia(
                                url=candidate_url,
                                kind=kind,
                                content_type=rep_mime or None,
                                ext=ext,
                                resolution=None if kind == "audio" else resolution,
                                codec=codec,
                                duration_seconds=duration,
                                headers=safe_headers,
                                is_ad_or_preview=is_ad_or_preview_url(
                                    candidate_url, duration_seconds=duration, kind=kind
                                ),
                                is_drm=drm_detected,
                                source=source,
                            )
                        )

    mpd_entry = SniffedMedia(
        url=manifest_url,
        kind="dash",
        content_type="application/dash+xml",
        ext=_extension_of_url(manifest_url) or "mpd",
        resolution=best_video_res,
        codec=best_video_codec,
        duration_seconds=duration,
        headers=safe_headers,
        is_ad_or_preview=is_ad_or_preview_url(manifest_url, duration_seconds=duration, kind="dash"),
        is_drm=drm_detected,
        source=source,
    )
    return [mpd_entry] + results, drm_detected, drm_reason


class _SafeRedirectHandler(HTTPRedirectHandler):
    def __init__(self, *, allow_loopback: bool, resolve_dns: bool) -> None:
        super().__init__()
        self._allow_loopback = allow_loopback
        self._resolve_dns = resolve_dns
        self._hops = 0

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        self._hops += 1
        if self._hops > MAX_REDIRECTS:
            raise ValueError(f"Exceeded maximum redirects ({MAX_REDIRECTS}).")
        resolved = urljoin(req.full_url, newurl)
        validate_sniff_url(resolved, allow_loopback=self._allow_loopback, resolve_dns=self._resolve_dns)
        return super().redirect_request(req, fp, code, msg, headers, resolved)


def _default_fetch(
    url: str,
    headers: dict[str, str],
    *,
    timeout: float = 15.0,
    allow_loopback: bool = False,
    resolve_dns: bool = True,
    max_bytes: int = MAX_FETCH_BYTES,
) -> tuple[str, str | None]:
    validate_sniff_url(url, allow_loopback=allow_loopback, resolve_dns=resolve_dns)
    handlers: list[Any] = [_SafeRedirectHandler(allow_loopback=allow_loopback, resolve_dns=resolve_dns)]
    host = (urlsplit(url).hostname or "").lower().rstrip(".")
    if allow_loopback and (host in {"localhost", "localhost.localdomain", "ip6-localhost", "ip6-loopback"} or _classify_ip(host)[1]):
        handlers.append(ProxyHandler({}))
    opener = build_opener(*handlers)
    req = Request(url, headers=sanitize_headers(headers))
    with opener.open(req, timeout=timeout) as resp:
        final_url = resp.geturl()
        if final_url:
            validate_sniff_url(final_url, allow_loopback=allow_loopback, resolve_dns=resolve_dns)
        raw = resp.read(max_bytes + 1)
        if len(raw) > max_bytes:
            raise ValueError(f"Response exceeded maximum size ({max_bytes} bytes).")
        content_type = resp.headers.get("Content-Type")
        charset = resp.headers.get_content_charset() or "utf-8"
        try:
            text = raw.decode(charset, errors="replace")
        except LookupError:
            text = raw.decode("utf-8", errors="replace")
        return text, content_type


def _invoke_fetcher(
    fetcher: Callable[..., Any] | None,
    url: str,
    headers: dict[str, str],
    *,
    timeout: float,
    allow_loopback: bool,
    resolve_dns: bool,
) -> tuple[str, str | None]:
    validate_sniff_url(url, allow_loopback=allow_loopback, resolve_dns=resolve_dns)
    if fetcher is None:
        return _default_fetch(
            url,
            headers,
            timeout=timeout,
            allow_loopback=allow_loopback,
            resolve_dns=resolve_dns,
        )
    result = fetcher(url, sanitize_headers(headers))
    if isinstance(result, tuple) and len(result) == 2:
        body, ctype = result
        if isinstance(body, bytes):
            body = body.decode("utf-8", errors="replace")
        return str(body), str(ctype) if ctype is not None else None
    if isinstance(result, bytes):
        return result.decode("utf-8", errors="replace"), None
    return str(result), None


def _extract_urls_from_dplayer_config(raw_json: str) -> list[tuple[str, str | None, str | None]]:
    """Extract (url, content_type_hint, resolution_hint) from DPlayer/player JSON configs."""
    found: list[tuple[str, str | None, str | None]] = []
    try:
        data = json.loads(html_lib.unescape(raw_json))
    except (ValueError, TypeError):
        return found

    def walk(obj: Any, res_hint: str | None = None) -> None:
        if isinstance(obj, dict):
            local_res = res_hint
            for key in ("name", "label", "quality", "resolution"):
                val = obj.get(key)
                if isinstance(val, str) and re.search(r"\d{3,4}[pP]|\d{3,4}x\d{3,4}", val):
                    local_res = val.strip()
                    break
            type_hint = obj.get("type") if isinstance(obj.get("type"), str) else None
            mime_hint: str | None = None
            if type_hint:
                t_low = type_hint.lower()
                if "hls" in t_low or "m3u8" in t_low:
                    mime_hint = "application/vnd.apple.mpegurl"
                elif "dash" in t_low or "mpd" in t_low:
                    mime_hint = "application/dash+xml"
                elif "/" in t_low:
                    mime_hint = t_low
            for key in ("url", "src", "file", "videoUrl", "video_url", "playUrl", "play_url", "hls", "mpd"):
                val = obj.get(key)
                if isinstance(val, str) and val.strip():
                    found.append((val.strip(), mime_hint, local_res))
            for child in obj.values():
                if isinstance(child, (dict, list)):
                    walk(child, local_res)
        elif isinstance(obj, list):
            for item in obj:
                walk(item, res_hint)

    walk(data)
    return found


class _StaticMediaHTMLParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._stack: list[str] = []
        self._in_script = False
        self._script_chunks: list[str] = []
        self.media_candidates: list[tuple[str, str | None, str | None, str | None]] = []
        # (raw_url, mime_hint, kind_hint, resolution_hint)
        self.iframes: list[str] = []
        self.scripts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag_l = tag.lower()
        attr_map = {k.lower(): (v or "").strip() for k, v in attrs if k}
        parent = self._stack[-1] if self._stack else ""

        if tag_l == "video":
            for key in ("src", "data-src", "data-video-url", "data-play-url"):
                if attr_map.get(key):
                    self.media_candidates.append((attr_map[key], attr_map.get("type") or None, "video", None))
        elif tag_l == "audio":
            for key in ("src", "data-src", "data-audio-url"):
                if attr_map.get(key):
                    self.media_candidates.append((attr_map[key], attr_map.get("type") or None, "audio", None))
        elif tag_l == "source":
            if parent in {"video", "audio"}:
                src = attr_map.get("src") or attr_map.get("data-src")
                if src:
                    kind_hint = "audio" if parent == "audio" else None
                    self.media_candidates.append((src, attr_map.get("type") or None, kind_hint, attr_map.get("label") or None))
        elif tag_l == "iframe":
            iframe_src = attr_map.get("src") or attr_map.get("data-src")
            if iframe_src:
                self.iframes.append(iframe_src)

        # DPlayer and custom player container attributes
        if attr_map.get("data-config"):
            for url, mime_hint, res_hint in _extract_urls_from_dplayer_config(attr_map["data-config"]):
                self.media_candidates.append((url, mime_hint, None, res_hint))
        for key, mime_hint in (
            ("data-video-url", None),
            ("data-play-url", None),
            ("data-hls", "application/vnd.apple.mpegurl"),
            ("data-mpd", "application/dash+xml"),
        ):
            if tag_l != "video" and attr_map.get(key):
                self.media_candidates.append((attr_map[key], mime_hint, None, None))

        if tag_l == "script":
            self._in_script = True
            self._script_chunks = []

        if tag_l not in {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}:
            self._stack.append(tag_l)

    def handle_endtag(self, tag: str) -> None:
        tag_l = tag.lower()
        if tag_l == "script" and self._in_script:
            self._in_script = False
            if self._script_chunks:
                self.scripts.append("".join(self._script_chunks))
            self._script_chunks = []
        if tag_l in self._stack:
            idx = len(self._stack) - 1 - self._stack[::-1].index(tag_l)
            del self._stack[idx:]

    def handle_data(self, data: str) -> None:
        if self._in_script:
            self._script_chunks.append(data)


def _extract_script_media_urls(script_text: str) -> list[str]:
    urls: list[str] = []
    seen: set[str] = set()
    for pattern in (_JSON_MEDIA_KEY_RE, _MEDIA_URL_IN_TEXT_RE):
        for match in pattern.finditer(script_text):
            raw = match.group("url").replace("\\/", "/").strip()
            if not raw or raw in seen:
                continue
            seen.add(raw)
            urls.append(raw)
    return urls


def _resolution_rank(resolution: str | None) -> int:
    if not resolution:
        return 0
    wh = re.search(r"(\d{3,5})\s*[x×]\s*(\d{3,5})", resolution)
    if wh:
        return int(wh.group(2))
    p_match = re.search(r"(\d{3,4})\s*[pP]", resolution)
    if p_match:
        return int(p_match.group(1))
    return 0


def _merge_and_dedup_media(items: Iterable[SniffedMedia]) -> list[SniffedMedia]:
    merged: dict[str, SniffedMedia] = {}
    for item in items:
        key = _canonical_dedup_key(item.url)
        existing = merged.get(key)
        if existing is None:
            merged[key] = item
            continue
        merged[key] = SniffedMedia(
            url=existing.url,
            kind=existing.kind if existing.kind in {"hls", "dash"} else item.kind,
            content_type=existing.content_type or item.content_type,
            ext=existing.ext or item.ext,
            resolution=existing.resolution or item.resolution,
            codec=existing.codec or item.codec,
            duration_seconds=existing.duration_seconds if existing.duration_seconds is not None else item.duration_seconds,
            filesize_bytes=existing.filesize_bytes if existing.filesize_bytes is not None else item.filesize_bytes,
            headers={**existing.headers, **item.headers},
            is_ad_or_preview=existing.is_ad_or_preview or item.is_ad_or_preview,
            is_drm=existing.is_drm or item.is_drm,
            source=existing.source if existing.source == "static" else item.source,
        )

    kind_order = {"hls": 0, "dash": 1, "video": 2, "audio": 3}
    ordered = list(merged.values())
    ordered.sort(
        key=lambda m: (
            1 if m.is_ad_or_preview else 0,
            1 if m.is_drm else 0,
            kind_order.get(m.kind, 4),
            -_resolution_rank(m.resolution),
            -(m.filesize_bytes or 0),
            m.url,
        )
    )
    return ordered


def sniff_static(
    page_url: str,
    html_text: str | None = None,
    fetcher: Callable[..., Any] | None = None,
    *,
    allow_loopback: bool = False,
    resolve_dns: bool = True,
    timeout: float = 15.0,
    max_iframe_depth: int = 1,
    fetch_manifests: bool | None = None,
    user_agent: str = DEFAULT_USER_AGENT,
) -> SniffResult:
    """Stage 1 static HTML + same-origin iframe (depth<=1) + HLS/DASH manifest sniffer."""
    validate_sniff_url(page_url, allow_loopback=allow_loopback, resolve_dns=resolve_dns)
    max_depth = max(0, min(int(max_iframe_depth), 1))
    should_fetch_manifests = (fetcher is not None or html_text is None) if fetch_manifests is None else bool(fetch_manifests)

    root_origin = _origin_of(page_url)
    base_headers = sanitize_headers({"Referer": page_url, "User-Agent": user_agent})

    collected: list[SniffedMedia] = []
    errors: list[str] = []
    drm_detected = False
    drm_reason: str | None = None
    visited_pages: set[str] = set()
    fetched_manifests: set[str] = set()

    def scan_document(doc_url: str, doc_html: str, depth: int) -> None:
        nonlocal drm_detected, drm_reason
        key = _canonical_dedup_key(doc_url)
        if key in visited_pages:
            return
        visited_pages.add(key)

        parser = _StaticMediaHTMLParser()
        parser.feed(doc_html)
        parser.close()

        raw_candidates: list[tuple[str, str | None, str | None, str | None]] = list(parser.media_candidates)
        for script_text in parser.scripts:
            for script_url in _extract_script_media_urls(script_text):
                raw_candidates.append((script_url, None, None, None))

        doc_headers = sanitize_headers({"Referer": page_url, "User-Agent": user_agent})
        for raw_url, mime_hint, kind_hint, res_hint in raw_candidates:
            if raw_url.lower().startswith(("blob:", "data:", "javascript:", "about:")):
                continue
            resolved = urljoin(doc_url, raw_url)
            try:
                validate_sniff_url(resolved, allow_loopback=allow_loopback, resolve_dns=resolve_dns)
            except ValueError:
                continue

            kind, ext = _classify_media_type(resolved, mime_hint)
            if kind is None:
                if kind_hint in {"video", "audio"} and not _is_raw_segment_url(resolved, mime_hint):
                    kind = kind_hint
                    ext = _extension_of_url(resolved)
                else:
                    continue

            if kind in {"hls", "dash"} and should_fetch_manifests:
                m_key = _canonical_dedup_key(resolved)
                if m_key not in fetched_manifests:
                    fetched_manifests.add(m_key)
                    try:
                        manifest_text, _ctype = _invoke_fetcher(
                            fetcher,
                            resolved,
                            doc_headers,
                            timeout=timeout,
                            allow_loopback=allow_loopback,
                            resolve_dns=resolve_dns,
                        )
                        if kind == "hls":
                            parsed_items, m_drm, m_reason = parse_hls_manifest(
                                resolved, manifest_text, headers=doc_headers, source="static"
                            )
                        else:
                            parsed_items, m_drm, m_reason = parse_dash_manifest(
                                resolved, manifest_text, headers=doc_headers, source="static"
                            )
                        if m_drm:
                            drm_detected = True
                            drm_reason = drm_reason or m_reason
                        collected.extend(parsed_items)
                        continue
                    except Exception as error:
                        errors.append(f"Manifest parse/fetch failed for {redact_url(resolved)}: {error}")

            collected.append(
                SniffedMedia(
                    url=resolved,
                    kind=kind,
                    content_type=mime_hint,
                    ext=ext,
                    resolution=res_hint,
                    headers=doc_headers,
                    is_ad_or_preview=is_ad_or_preview_url(resolved, kind=kind),
                    is_drm=False,
                    source="static",
                )
            )

        if depth < max_depth:
            for iframe_src in parser.iframes:
                if iframe_src.lower().startswith(("about:", "javascript:", "data:", "blob:")):
                    continue
                iframe_url = urljoin(doc_url, iframe_src)
                if _origin_of(iframe_url) != root_origin:
                    continue
                if _canonical_dedup_key(iframe_url) in visited_pages:
                    continue
                try:
                    iframe_html, _ctype = _invoke_fetcher(
                        fetcher,
                        iframe_url,
                        doc_headers,
                        timeout=timeout,
                        allow_loopback=allow_loopback,
                        resolve_dns=resolve_dns,
                    )
                except Exception as error:
                    errors.append(f"Iframe fetch failed for {redact_url(iframe_url)}: {error}")
                    continue
                scan_document(iframe_url, iframe_html, depth + 1)

    if html_text is None:
        try:
            html_text, _ctype = _invoke_fetcher(
                fetcher,
                page_url,
                base_headers,
                timeout=timeout,
                allow_loopback=allow_loopback,
                resolve_dns=resolve_dns,
            )
        except Exception as error:
            return SniffResult(
                page_url=page_url,
                media=[],
                drm_detected=False,
                drm_reason=None,
                errors=[f"Failed to fetch page {redact_url(page_url)}: {error}"],
            )

    scan_document(page_url, html_text, depth=0)
    return SniffResult(
        page_url=page_url,
        media=_merge_and_dedup_media(collected),
        drm_detected=drm_detected,
        drm_reason=drm_reason,
        errors=errors,
    )


def _header_lookup_ci(headers: dict[str, Any] | None, target: str) -> str | None:
    if not isinstance(headers, dict):
        return None
    target_l = target.lower()
    for k, v in headers.items():
        if isinstance(k, str) and k.lower() == target_l and v is not None:
            return str(v).strip()
    return None


class CdpNetworkFilter:
    """Clean-room filter for CDP Network.requestWillBeSent and Network.responseReceived events."""

    def __init__(
        self,
        page_url: str,
        *,
        user_agent: str = DEFAULT_USER_AGENT,
        allow_loopback: bool = False,
        resolve_dns: bool = False,
    ) -> None:
        self.page_url = page_url
        self._user_agent = user_agent
        self._allow_loopback = allow_loopback
        self._resolve_dns = resolve_dns
        self._requests: dict[str, tuple[str, dict[str, str]]] = {}
        self._media: list[SniffedMedia] = []
        self.drm_detected: bool = False
        self.drm_reason: str | None = None
        self.errors: list[str] = []

    def _default_headers(self) -> dict[str, str]:
        return sanitize_headers({"Referer": self.page_url, "User-Agent": self._user_agent})

    def _record_drm(self, reason: str) -> None:
        self.drm_detected = True
        if self.drm_reason is None:
            self.drm_reason = reason

    def process_event(self, event: dict[str, Any]) -> None:
        if not isinstance(event, dict):
            return
        method = event.get("method")
        params = event.get("params")
        if not isinstance(params, dict):
            return

        if method == "Network.requestWillBeSent":
            req_id = str(params.get("requestId") or "")
            req = params.get("request")
            if not isinstance(req, dict):
                return
            url = str(req.get("url") or "").strip()
            if not url or url.lower().startswith(("blob:", "data:", "javascript:", "about:", "chrome:")):
                return
            req_headers = sanitize_headers(req.get("headers") if isinstance(req.get("headers"), dict) else None)
            if "Referer" not in req_headers:
                req_headers["Referer"] = self.page_url
            if "User-Agent" not in req_headers and self._user_agent:
                req_headers["User-Agent"] = self._user_agent
            if req_id:
                self._requests[req_id] = (url, req_headers)

            if _DRM_CDP_URL_RE.search(urlsplit(url).path + "?" + urlsplit(url).query) or _DRM_CDP_URL_RE.search(urlsplit(url).hostname or ""):
                self._record_drm(f"DRM license request detected ({redact_url(url)})")
            return

        if method == "Network.responseReceived":
            req_id = str(params.get("requestId") or "")
            resp = params.get("response")
            if not isinstance(resp, dict):
                return
            url = str(resp.get("url") or "").strip()
            if not url or url.lower().startswith(("blob:", "data:", "javascript:", "about:", "chrome:")):
                return

            resp_headers = resp.get("headers") if isinstance(resp.get("headers"), dict) else {}
            mime_type = str(resp.get("mimeType") or _header_lookup_ci(resp_headers, "content-type") or "").strip()
            status = resp.get("status")

            if _DRM_CDP_URL_RE.search(urlsplit(url).path + "?" + urlsplit(url).query) or _DRM_CDP_URL_RE.search(urlsplit(url).hostname or ""):
                self._record_drm(f"DRM license endpoint detected ({redact_url(url)})")
                return
            if mime_type and _DRM_CDP_MIME_RE.search(mime_type):
                self._record_drm(f"DRM response MIME detected ({mime_type})")
                return

            if isinstance(status, int) and status >= 400:
                return

            try:
                validate_sniff_url(url, allow_loopback=self._allow_loopback, resolve_dns=self._resolve_dns)
            except ValueError:
                return

            kind, ext = _classify_media_type(url, mime_type)
            if kind is None:
                return

            filesize: int | None = None
            raw_len = _header_lookup_ci(resp_headers, "content-length")
            if raw_len:
                try:
                    parsed_len = int(raw_len)
                    if parsed_len > 0:
                        filesize = parsed_len
                except ValueError:
                    pass

            _orig_url, captured_headers = self._requests.get(req_id, (url, self._default_headers()))
            self._media.append(
                SniffedMedia(
                    url=url,
                    kind=kind,
                    content_type=mime_type.split(";", 1)[0].strip() or None,
                    ext=ext,
                    filesize_bytes=filesize,
                    headers=captured_headers,
                    is_ad_or_preview=is_ad_or_preview_url(url, filesize_bytes=filesize, kind=kind),
                    is_drm=False,
                    source="dynamic",
                )
            )

    def process_events(self, events: Iterable[dict[str, Any]]) -> SniffResult:
        for event in events:
            self.process_event(event)
        return self.build_result()

    def build_result(self) -> SniffResult:
        media = _merge_and_dedup_media(self._media)
        if self.drm_detected:
            for item in media:
                item.is_drm = True
        return SniffResult(
            page_url=self.page_url,
            media=media,
            drm_detected=self.drm_detected,
            drm_reason=self.drm_reason,
            errors=list(self.errors),
        )


def find_chromium_binary(preferred: str | Path | None = None) -> str | None:
    """Locate a local Chromium/Chrome/Brave/Edge binary for headless CDP sniffing."""
    if preferred:
        path = Path(preferred)
        if path.is_file():
            return str(path)
        found = shutil.which(str(preferred))
        if found:
            return found
    for mac_path in _CHROMIUM_MACOS_PATHS:
        if Path(mac_path).is_file():
            return mac_path
    for name in _CHROMIUM_PATH_NAMES:
        found = shutil.which(name)
        if found:
            return found
    return None


def _pick_ephemeral_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


class _MinimalLocalWebSocket:
    """Minimal stdlib RFC 6455 client for local 127.0.0.1 CDP endpoints."""

    def __init__(self, ws_url: str, *, timeout: float = 10.0) -> None:
        parsed = urlsplit(ws_url)
        if parsed.scheme != "ws" or parsed.hostname not in {"127.0.0.1", "localhost"} or not parsed.port:
            raise ValueError("CDP WebSocket must target local 127.0.0.1 endpoint.")
        self._sock = socket.create_connection((parsed.hostname, parsed.port), timeout=timeout)
        self._sock.settimeout(timeout)
        key = base64.b64encode(os.urandom(16)).decode("ascii")
        path = parsed.path or "/"
        if parsed.query:
            path = f"{path}?{parsed.query}"
        handshake = (
            f"GET {path} HTTP/1.1\r\n"
            f"Host: {parsed.hostname}:{parsed.port}\r\n"
            f"Upgrade: websocket\r\n"
            f"Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            f"Sec-WebSocket-Version: 13\r\n\r\n"
        )
        self._sock.sendall(handshake.encode("ascii"))
        self._buf = bytearray()
        while b"\r\n\r\n" not in self._buf:
            chunk = self._sock.recv(4096)
            if not chunk:
                raise RuntimeError("CDP WebSocket closed during handshake.")
            self._buf.extend(chunk)
        header_end = self._buf.index(b"\r\n\r\n") + 4
        header_text = bytes(self._buf[:header_end]).decode("latin-1")
        del self._buf[:header_end]
        if " 101 " not in header_text.splitlines()[0]:
            raise RuntimeError("CDP WebSocket handshake rejected.")
        expected = base64.b64encode(
            hashlib.sha1((key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode("ascii")).digest()
        ).decode("ascii")
        if expected not in header_text:
            raise RuntimeError("CDP WebSocket Sec-WebSocket-Accept mismatch.")

    def _read_exact(self, n: int) -> bytes:
        while len(self._buf) < n:
            chunk = self._sock.recv(max(4096, n - len(self._buf)))
            if not chunk:
                raise EOFError("CDP WebSocket closed.")
            self._buf.extend(chunk)
        data = bytes(self._buf[:n])
        del self._buf[:n]
        return data

    def send_json(self, payload: dict[str, Any]) -> None:
        raw = json.dumps(payload).encode("utf-8")
        mask = os.urandom(4)
        header = bytearray([0x81])
        length = len(raw)
        if length < 126:
            header.append(0x80 | length)
        elif length < 65536:
            header.append(0x80 | 126)
            header.extend(struct.pack("!H", length))
        else:
            header.append(0x80 | 127)
            header.extend(struct.pack("!Q", length))
        header.extend(mask)
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(raw))
        self._sock.sendall(bytes(header) + masked)

    def recv_json(self, timeout: float = 1.0) -> dict[str, Any] | None:
        self._sock.settimeout(timeout)
        max_frame_bytes = 16 * 1024 * 1024
        fragments: list[bytes] = []
        total_bytes = 0
        while True:
            try:
                first_two = self._read_exact(2)
            except (socket.timeout, TimeoutError):
                return None
            fin = bool(first_two[0] & 0x80)
            opcode = first_two[0] & 0x0F
            masked = bool(first_two[1] & 0x80)
            length = first_two[1] & 0x7F
            if length == 126:
                length = struct.unpack("!H", self._read_exact(2))[0]
            elif length == 127:
                length = struct.unpack("!Q", self._read_exact(8))[0]
            if length > max_frame_bytes or total_bytes + length > max_frame_bytes:
                raise RuntimeError("CDP WebSocket message exceeded size limit.")
            mask_key = self._read_exact(4) if masked else b""
            payload = self._read_exact(length)
            if masked:
                payload = bytes(b ^ mask_key[i % 4] for i, b in enumerate(payload))
            if opcode == 0x8:
                raise EOFError("CDP WebSocket closed by server.")
            if opcode == 0x9:
                self._sock.sendall(bytes([0x8A, 0x80]) + b"\x00\x00\x00\x00")
                continue
            if opcode in {0x1, 0x0}:
                fragments.append(payload)
                total_bytes += len(payload)
                if fin:
                    break
                continue
            return None
        try:
            data = json.loads(b"".join(fragments).decode("utf-8", errors="replace"))
        except ValueError:
            return None
        return data if isinstance(data, dict) else None

    def close(self) -> None:
        try:
            self._sock.close()
        except OSError:
            pass


def _kill_process_group(proc: subprocess.Popen[Any]) -> None:
    if proc.poll() is not None:
        return
    try:
        os.killpg(proc.pid, signal.SIGTERM)
    except ProcessLookupError:
        return
    except OSError:
        try:
            proc.terminate()
        except OSError:
            pass
    try:
        proc.wait(timeout=3.0)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        except OSError:
            try:
                proc.kill()
            except OSError:
                pass
        try:
            proc.wait(timeout=2.0)
        except subprocess.TimeoutExpired:
            pass


def _collect_live_cdp_events(
    page_url: str,
    *,
    browser_bin: str,
    timeout: float = 15.0,
    wait_seconds: float = 4.0,
    user_agent: str = DEFAULT_USER_AGENT,
) -> list[dict[str, Any]]:
    port = _pick_ephemeral_port()
    events: list[dict[str, Any]] = []
    proc: subprocess.Popen[Any] | None = None
    ws: _MinimalLocalWebSocket | None = None
    safe_ua = sanitize_headers({"User-Agent": user_agent}).get("User-Agent", DEFAULT_USER_AGENT)
    with tempfile.TemporaryDirectory(prefix="linkget-cdp-") as profile_dir:
        cmd = [
            browser_bin,
            "--headless=new",
            "--disable-gpu",
            "--no-first-run",
            "--no-default-browser-check",
            "--mute-audio",
            "--disable-background-networking",
            f"--remote-debugging-port={port}",
            "--remote-debugging-address=127.0.0.1",
            f"--user-data-dir={profile_dir}",
            f"--user-agent={safe_ua}",
            "about:blank",
        ]
        try:
            proc = subprocess.Popen(
                cmd,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                stdin=subprocess.DEVNULL,
                start_new_session=True,
            )
            deadline = time.monotonic() + min(timeout, 10.0)
            ws_url: str | None = None
            opener = build_opener(ProxyHandler({}))
            while time.monotonic() < deadline:
                if proc.poll() is not None:
                    raise RuntimeError("Headless browser exited before CDP endpoint became ready.")
                try:
                    with opener.open(f"http://127.0.0.1:{port}/json/list", timeout=1.0) as resp:
                        targets = json.loads(resp.read().decode("utf-8", errors="replace"))
                    if isinstance(targets, list):
                        for target in targets:
                            if isinstance(target, dict) and target.get("type") == "page" and target.get("webSocketDebuggerUrl"):
                                ws_url = str(target["webSocketDebuggerUrl"])
                                break
                except Exception:
                    pass
                if ws_url:
                    break
                time.sleep(0.15)
            if not ws_url:
                raise RuntimeError("Timed out waiting for headless browser CDP target.")

            ws = _MinimalLocalWebSocket(ws_url, timeout=timeout)
            ws.send_json({"id": 1, "method": "Network.enable", "params": {}})
            ws.send_json({"id": 2, "method": "Page.enable", "params": {}})
            ws.send_json({"id": 3, "method": "Page.navigate", "params": {"url": page_url}})

            collect_until = time.monotonic() + max(0.5, min(wait_seconds, timeout))
            while time.monotonic() < collect_until:
                remaining = max(0.05, min(0.5, collect_until - time.monotonic()))
                try:
                    msg = ws.recv_json(timeout=remaining)
                except EOFError:
                    break
                if msg and "method" in msg:
                    events.append(msg)
        finally:
            if ws is not None:
                ws.close()
            if proc is not None:
                _kill_process_group(proc)
    return events


def sniff_dynamic_cdp(
    page_url: str,
    *,
    cdp_events: Iterable[dict[str, Any]] | None = None,
    event_provider: Callable[[str], Iterable[dict[str, Any]]] | None = None,
    allow_loopback: bool = False,
    resolve_dns: bool = True,
    timeout: float = 15.0,
    wait_seconds: float = 4.0,
    browser_bin: str | Path | None = None,
    user_agent: str = DEFAULT_USER_AGENT,
) -> SniffResult:
    """Stage 2 dynamic CDP network sniffer (supports injectable event stream for offline tests)."""
    validate_sniff_url(page_url, allow_loopback=allow_loopback, resolve_dns=resolve_dns)
    net_filter = CdpNetworkFilter(
        page_url,
        user_agent=user_agent,
        allow_loopback=allow_loopback,
        resolve_dns=False,
    )

    if cdp_events is not None:
        return net_filter.process_events(cdp_events)

    if event_provider is not None:
        try:
            events = event_provider(page_url)
            return net_filter.process_events(events)
        except Exception as error:
            return SniffResult(
                page_url=page_url,
                media=[],
                drm_detected=False,
                drm_reason=None,
                errors=[f"Dynamic CDP provider failed for {redact_url(page_url)}: {error}"],
            )

    binary = find_chromium_binary(browser_bin)
    if not binary:
        return SniffResult(
            page_url=page_url,
            media=[],
            drm_detected=False,
            drm_reason=None,
            errors=["No headless Chromium/Chrome/Brave/Edge binary found for dynamic CDP sniffing."],
        )

    try:
        events = _collect_live_cdp_events(
            page_url,
            browser_bin=binary,
            timeout=timeout,
            wait_seconds=wait_seconds,
            user_agent=user_agent,
        )
    except Exception as error:
        return SniffResult(
            page_url=page_url,
            media=[],
            drm_detected=False,
            drm_reason=None,
            errors=[f"Dynamic CDP sniff failed for {redact_url(page_url)}: {error}"],
        )
    return net_filter.process_events(events)


def sniff_page(
    url: str,
    *,
    allow_dynamic: bool = True,
    html_text: str | None = None,
    fetcher: Callable[..., Any] | None = None,
    cdp_events: Iterable[dict[str, Any]] | None = None,
    event_provider: Callable[[str], Iterable[dict[str, Any]]] | None = None,
    allow_loopback: bool = False,
    resolve_dns: bool = True,
    timeout: float = 15.0,
    wait_seconds: float = 4.0,
    max_iframe_depth: int = 1,
    fetch_manifests: bool | None = None,
    browser_bin: str | Path | None = None,
    user_agent: str = DEFAULT_USER_AGENT,
) -> SniffResult:
    """Sniff playable media from a web page: Stage 1 static -> Stage 2 dynamic CDP fallback."""
    validate_sniff_url(url, allow_loopback=allow_loopback, resolve_dns=resolve_dns)

    static_res = sniff_static(
        url,
        html_text=html_text,
        fetcher=fetcher,
        allow_loopback=allow_loopback,
        resolve_dns=resolve_dns,
        timeout=timeout,
        max_iframe_depth=max_iframe_depth,
        fetch_manifests=fetch_manifests,
        user_agent=user_agent,
    )

    has_primary_media = any(not m.is_ad_or_preview for m in static_res.media)
    explicit_dynamic = cdp_events is not None or event_provider is not None
    should_run_dynamic = allow_dynamic and (explicit_dynamic or (not has_primary_media and not static_res.drm_detected))

    if not should_run_dynamic:
        return static_res

    dynamic_res = sniff_dynamic_cdp(
        url,
        cdp_events=cdp_events,
        event_provider=event_provider,
        allow_loopback=allow_loopback,
        resolve_dns=resolve_dns,
        timeout=timeout,
        wait_seconds=wait_seconds,
        browser_bin=browser_bin,
        user_agent=user_agent,
    )

    combined_media = _merge_and_dedup_media(static_res.media + dynamic_res.media)
    drm_detected = static_res.drm_detected or dynamic_res.drm_detected
    drm_reason = static_res.drm_reason or dynamic_res.drm_reason
    if drm_detected:
        for item in combined_media:
            item.is_drm = True

    return SniffResult(
        page_url=url,
        media=combined_media,
        drm_detected=drm_detected,
        drm_reason=drm_reason,
        errors=static_res.errors + dynamic_res.errors,
    )
