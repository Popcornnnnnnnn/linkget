"""Unified video quality, codec, HDR, and frame-accurate clip helpers."""
from __future__ import annotations

from dataclasses import dataclass
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
from typing import Any, Iterable, Sequence

if __package__:
    from .runtime import run_process
else:
    from runtime import run_process


QUALITY_HEIGHT_PRESETS: dict[str, int] = {
    "8k": 4320,
    "4320p": 4320,
    "4k": 2160,
    "2160p": 2160,
    "1440p": 1440,
    "1080p": 1080,
    "720p": 720,
    "480p": 480,
    "360p": 360,
    "240p": 240,
    "144p": 144,
}

CODEC_MODES: frozenset[str] = frozenset({"compat", "size", "quality"})
EXPLICIT_VIDEO_CODECS: frozenset[str] = frozenset({"h264", "h265", "av1", "vp9"})
VALID_CODEC_PREFERENCES: frozenset[str] = CODEC_MODES | EXPLICIT_VIDEO_CODECS

_CODEC_PREF_ALIASES: dict[str, str] = {
    "compat": "compat",
    "compatibility": "compat",
    "size": "size",
    "small": "size",
    "quality": "quality",
    "h264": "h264",
    "h.264": "h264",
    "avc": "h264",
    "avc1": "h264",
    "h265": "h265",
    "h.265": "h265",
    "hevc": "h265",
    "hvc1": "h265",
    "hev1": "h265",
    "av1": "av1",
    "av01": "av1",
    "vp9": "vp9",
    "vp09": "vp9",
}

_HEIGHT_TOKEN_RE = re.compile(r"^(\d{3,4})p$", re.IGNORECASE)
_RESOLUTION_WH_RE = re.compile(r"^\s*(\d{2,5})\s*[x×]\s*(\d{2,5})\s*$", re.IGNORECASE)
_NOTE_HEIGHT_RE = re.compile(r"\b(\d{3,4})p(?:\d{2,3})?\b", re.IGNORECASE)
_DV_DR_RE = re.compile(r"(?:\bdolby\s*vision\b|\bdovi\b|\bdv\b|\bdvh1\b|\bdvhe\b|\bdav1\b)", re.IGNORECASE)
_DV_NOTE_RE = re.compile(r"(?:\bdolby\s*vision\b|\bdovi\b)", re.IGNORECASE)
_HDR_TEXT_RE = re.compile(r"\b(?:hdr(?:10\+?|12)?|hlg|pq)\b", re.IGNORECASE)
_HDR_TRANSFERS: frozenset[str] = frozenset({"smpte2084", "arib-std-b67", "pq", "hlg", "16", "18"})
_AUDIO_CONTAINERS: frozenset[str] = frozenset({"m4a", "mp3", "opus", "ogg", "flac", "wav", "aac", "weba", "mka"})
_MP4_FAMILY_CONTAINERS: frozenset[str] = frozenset({"mp4", "mov", "m4v", "m4a"})
_NON_FASTSTART_SUFFIXES: frozenset[str] = frozenset({".webm", ".mkv", ".ogg", ".opus", ".mp3", ".wav", ".flac", ".ts"})

_CODEC_DISPLAY_NAMES: dict[str, str] = {
    "h264": "H.264",
    "h265": "H.265",
    "av1": "AV1",
    "vp9": "VP9",
    "vp8": "VP8",
    "mpeg4": "MPEG-4",
    "prores": "ProRes",
    "aac": "AAC",
    "opus": "Opus",
    "mp3": "MP3",
    "flac": "FLAC",
    "vorbis": "Vorbis",
    "eac3": "E-AC-3",
    "ac3": "AC-3",
    "alac": "ALAC",
    "pcm": "PCM",
}

_COMPAT_CODEC_RANK: dict[str, int] = {"h264": 0, "h265": 1, "vp9": 2, "av1": 3}
_SIZE_CODEC_RANK: dict[str, int] = {"av1": 0, "h265": 1, "vp9": 2, "h264": 3}
_EXPLICIT_FALLBACK_ORDER: dict[str, tuple[str, ...]] = {
    "h264": ("h264", "h265", "vp9", "av1"),
    "h265": ("h265", "h264", "av1", "vp9"),
    "av1": ("av1", "h265", "vp9", "h264"),
    "vp9": ("vp9", "av1", "h265", "h264"),
}

_YTDLP_CODEC_FILTERS: dict[str, str] = {
    "h264": "[vcodec^=avc1]",
    "h265": "[vcodec~='^(hvc1|hev1)']",
    "av1": "[vcodec^=av01]",
    "vp9": "[vcodec~='^vp0?9']",
}
_YTDLP_NO_HDR_FILTER = "[dynamic_range?=SDR][vcodec!~='^(dvh1|dvhe|dav1|vp9\\.2|vp09\\.02)']"

_VIDEOTOOLBOX_CODECS: frozenset[str] = frozenset({"h264_videotoolbox", "hevc_videotoolbox"})
_SAFE_CODEC_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")


def _has_control_or_whitespace(text: str) -> bool:
    return any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in text)


def _validate_safe_token(raw: Any, field_name: str, *, strict_codec: bool = False) -> str:
    if not isinstance(raw, str):
        raise ValueError(f"{field_name} must be a string.")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in raw):
        raise ValueError(f"{field_name} must not contain control characters.")
    cleaned = raw.strip()
    if not cleaned:
        raise ValueError(f"{field_name} must be a non-empty string.")
    if cleaned.startswith("-"):
        raise ValueError(f"{field_name} must not start with '-': {cleaned!r}.")
    if _has_control_or_whitespace(cleaned):
        raise ValueError(f"{field_name} must not contain whitespace or control characters: {cleaned!r}.")
    if strict_codec and not _SAFE_CODEC_NAME_RE.fullmatch(cleaned):
        raise ValueError(f"Invalid {field_name}: {cleaned!r}.")
    return cleaned


def _positive_int(value: Any) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        if math.isfinite(value) and value > 0:
            return int(round(value))
        return None
    try:
        parsed = float(str(value).strip())
    except (TypeError, ValueError):
        return None
    if math.isfinite(parsed) and parsed > 0:
        return int(round(parsed))
    return None


def _positive_float(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        val = float(value)
        return val if math.isfinite(val) and val > 0 else None
    try:
        val = float(str(value).strip())
    except (TypeError, ValueError):
        return None
    return val if math.isfinite(val) and val > 0 else None


def _clean_str(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def normalize_vcodec(raw: Any) -> str | None:
    """Normalize a raw video codec tag (e.g. avc1.640028, hvc1, av01, vp09) to a canonical name."""
    text = _clean_str(raw)
    if not text:
        return None
    lower = text.lower()
    if lower in {"none", "unknown", "null"}:
        return None
    base = lower.split(".", 1)[0]
    if base in {"avc1", "avc2", "avc3", "avc4", "h264", "h.264", "x264", "libx264", "h264_videotoolbox"} or lower.startswith("avc"):
        return "h264"
    if base in {"hev1", "hvc1", "hevc", "h265", "h.265", "x265", "libx265", "hevc_videotoolbox", "dvh1", "dvhe"} or lower.startswith(("hev", "hvc", "dvh")):
        return "h265"
    if base in {"av01", "av1", "dav1", "libaom-av1", "svt-av1", "libsvtav1"} or lower.startswith(("av01", "dav1")):
        return "av1"
    if base in {"vp09", "vp9", "libvpx-vp9"} or lower.startswith(("vp09", "vp9")):
        return "vp9"
    if base in {"vp08", "vp8", "libvpx"} or lower.startswith(("vp08", "vp8")):
        return "vp8"
    if base in {"mp4v", "mpeg4"}:
        return "mpeg4"
    if base.startswith("prores") or base in {"apch", "apcn", "apcs", "apco", "ap4h", "ap4x"}:
        return "prores"
    if base == "theora":
        return "theora"
    return base


def normalize_acodec(raw: Any) -> str | None:
    """Normalize a raw audio codec tag (e.g. mp4a.40.2, opus) to a canonical name."""
    text = _clean_str(raw)
    if not text:
        return None
    lower = text.lower()
    if lower in {"none", "unknown", "null"}:
        return None
    if lower in {"mp4a.69", "mp4a.6b"} or lower.startswith(("mp3", "libmp3lame")):
        return "mp3"
    base = lower.split(".", 1)[0]
    if base in {"mp4a", "aac", "aac_at"} or lower.startswith("mp4a"):
        return "aac"
    if base in {"opus", "libopus"}:
        return "opus"
    if base == "flac":
        return "flac"
    if base in {"vorbis", "libvorbis"}:
        return "vorbis"
    if base in {"ec-3", "eac3", "ec3"}:
        return "eac3"
    if base in {"ac-3", "ac3"}:
        return "ac3"
    if base == "alac":
        return "alac"
    if base.startswith("pcm"):
        return "pcm"
    return base


def _detect_hdr_and_dv(raw: dict[str, Any]) -> tuple[bool, bool]:
    """Detect (is_hdr, is_dolby_vision) from codec tags, dynamic_range, transfer, and notes."""
    raw_vcodec = (_clean_str(raw.get("vcodec")) or "").lower()
    dynamic_range = (_clean_str(raw.get("dynamic_range")) or "")
    dynamic_range_lower = dynamic_range.lower()
    color_transfer = (_clean_str(raw.get("color_transfer") or raw.get("transfer_characteristics")) or "").lower()
    format_note = _clean_str(raw.get("format_note")) or ""
    format_desc = _clean_str(raw.get("format")) or ""
    combined_notes = f"{format_note} {format_desc}"

    is_dv = False
    if raw_vcodec.startswith(("dvh1", "dvhe", "dav1", "dva1", "dvav")):
        is_dv = True
    elif dynamic_range and _DV_DR_RE.search(dynamic_range):
        is_dv = True
    elif _DV_NOTE_RE.search(combined_notes):
        is_dv = True

    if is_dv:
        return True, True

    if color_transfer in _HDR_TRANSFERS:
        return True, False

    if dynamic_range_lower and dynamic_range_lower not in {"sdr", "none", "unknown"}:
        if _HDR_TEXT_RE.search(dynamic_range_lower) or dynamic_range_lower.startswith("hdr"):
            return True, False

    # Inspect CICP transfer code embedded in VP9 / AV1 codec parameter strings.
    codec_parts = raw_vcodec.split(".")
    if codec_parts[0] == "vp09" and len(codec_parts) >= 7:
        if codec_parts[6] in {"16", "18"}:
            return True, False
    elif raw_vcodec.startswith(("vp9.2", "vp09.02")) and dynamic_range_lower != "sdr":
        return True, False
    if codec_parts[0] == "av01" and len(codec_parts) >= 8 and codec_parts[7] in {"16", "18"}:
        return True, False

    if dynamic_range_lower != "sdr" and _HDR_TEXT_RE.search(combined_notes):
        return True, False

    return False, False


def _format_human_bytes(num_bytes: int | None) -> str | None:
    if num_bytes is None or num_bytes <= 0:
        return None
    units = ("B", "KB", "MB", "GB", "TB")
    size = float(num_bytes)
    idx = 0
    while size >= 1024.0 and idx < len(units) - 1:
        size /= 1024.0
        idx += 1
    if idx == 0:
        return f"{int(size)} B"
    return f"{size:.1f} {units[idx]}"


def _build_option_label(
    *,
    height: int | None,
    fps: float | None,
    vcodec: str | None,
    acodec: str | None,
    container: str | None,
    bitrate_kbps: float | None,
    effective_bytes: int | None,
    is_hdr: bool,
    is_dolby_vision: bool,
    is_audio_only: bool,
) -> str:
    parts: list[str] = []
    if is_audio_only:
        parts.append("Audio")
        if acodec:
            parts.append(_CODEC_DISPLAY_NAMES.get(acodec, acodec.upper()))
        if bitrate_kbps is not None:
            parts.append(f"{bitrate_kbps:.0f} kbps")
    else:
        if height is not None:
            res_token = f"{height}p"
            if fps is not None and fps > 30.5:
                res_token += f"{int(round(fps))}"
            if is_dolby_vision:
                res_token += " DV"
            elif is_hdr:
                res_token += " HDR"
            parts.append(res_token)
        elif is_dolby_vision:
            parts.append("DV")
        elif is_hdr:
            parts.append("HDR")
        if vcodec:
            parts.append(_CODEC_DISPLAY_NAMES.get(vcodec, vcodec.upper()))
    if container:
        parts.append(container.upper())
    human_size = _format_human_bytes(effective_bytes)
    if human_size:
        parts.append(human_size)
    elif not is_audio_only and bitrate_kbps is not None:
        parts.append(f"{bitrate_kbps:.0f} kbps")
    return " · ".join(parts) if parts else "Unknown"


@dataclass(frozen=True)
class QualityPreference:
    """User or caller preference for quality, codec strategy, and HDR handling."""

    quality: str = "best"
    codec: str = "compat"
    allow_hdr: bool = True

    def __post_init__(self) -> None:
        raw_quality = _validate_safe_token(self.quality, "Quality preference")
        q_lower = raw_quality.lower()
        if q_lower in {"best", "audio"} or q_lower in QUALITY_HEIGHT_PRESETS or _HEIGHT_TOKEN_RE.fullmatch(q_lower):
            object.__setattr__(self, "quality", q_lower)
        else:
            object.__setattr__(self, "quality", raw_quality)

        raw_codec = _clean_str(self.codec)
        if not raw_codec:
            raise ValueError("Codec preference must be a non-empty string.")
        normalized_codec = _CODEC_PREF_ALIASES.get(raw_codec.lower())
        if normalized_codec not in VALID_CODEC_PREFERENCES:
            allowed = ", ".join(sorted(VALID_CODEC_PREFERENCES))
            raise ValueError(f"Unsupported codec preference {self.codec!r}; expected one of: {allowed}.")
        object.__setattr__(self, "codec", normalized_codec)
        object.__setattr__(self, "allow_hdr", bool(self.allow_hdr))

    @property
    def is_audio(self) -> bool:
        return self.quality == "audio"

    @property
    def target_height(self) -> int | None:
        if self.quality in QUALITY_HEIGHT_PRESETS:
            return QUALITY_HEIGHT_PRESETS[self.quality]
        match = _HEIGHT_TOKEN_RE.fullmatch(self.quality)
        if match:
            height = int(match.group(1))
            if height > 0:
                return height
        return None

    @property
    def is_exact_format_id(self) -> bool:
        return self.quality not in {"best", "audio"} and self.target_height is None


@dataclass(frozen=True)
class FormatOption:
    """Normalized media stream representation for selection and inspection."""

    format_id: str
    height: int | None = None
    width: int | None = None
    fps: float | None = None
    vcodec: str | None = None
    acodec: str | None = None
    container: str | None = None
    bitrate_kbps: float | None = None
    filesize_bytes: int | None = None
    estimated_bytes: int | None = None
    is_hdr: bool = False
    is_dolby_vision: bool = False
    is_audio_only: bool = False
    label: str = ""
    source_url: str | None = None

    @property
    def effective_bytes(self) -> int | None:
        return self.filesize_bytes if self.filesize_bytes is not None else self.estimated_bytes

    @property
    def has_audio(self) -> bool:
        return self.acodec is not None

    @property
    def resolution_text(self) -> str | None:
        if self.is_audio_only:
            return "audio"
        if self.width is not None and self.height is not None:
            return f"{self.width}x{self.height}"
        if self.height is not None:
            return f"{self.height}p"
        return None


def normalize_formats(
    raw_formats: Iterable[dict[str, Any]] | dict[str, Any] | None,
    *,
    duration: float | None = None,
) -> list[FormatOption]:
    """Normalize raw yt-dlp (or extractor) format entries into FormatOption objects.

    Accepts either an iterable of format dicts or a full yt-dlp info dict containing
    ``formats`` (and optional ``duration``). Storyboard and non-media entries are skipped.
    """
    if raw_formats is None:
        return []
    top_duration = _positive_float(duration)
    items: Iterable[Any]
    if isinstance(raw_formats, dict):
        if top_duration is None:
            top_duration = _positive_float(raw_formats.get("duration"))
        items = raw_formats.get("formats") or []
    else:
        items = raw_formats

    options: list[FormatOption] = []
    for raw in items:
        if not isinstance(raw, dict):
            continue
        format_id = _clean_str(raw.get("format_id"))
        if not format_id:
            continue

        container = _clean_str(raw.get("ext") or raw.get("container"))
        if container:
            container = container.lower().split("_", 1)[0]
        if container == "mhtml":
            continue

        format_note = (_clean_str(raw.get("format_note")) or "").lower()
        format_desc = (_clean_str(raw.get("format")) or "").lower()
        if "storyboard" in format_note or "storyboard" in format_desc:
            continue

        vcodec = normalize_vcodec(raw.get("vcodec"))
        acodec = normalize_acodec(raw.get("acodec"))

        width = _positive_int(raw.get("width"))
        height = _positive_int(raw.get("height"))
        resolution_str = _clean_str(raw.get("resolution")) or ""
        if (width is None or height is None) and resolution_str:
            wh_match = _RESOLUTION_WH_RE.fullmatch(resolution_str)
            if wh_match:
                if width is None:
                    width = int(wh_match.group(1))
                if height is None:
                    height = int(wh_match.group(2))

        is_audio_only = (
            vcodec is None
            and (
                acodec is not None
                or resolution_str.lower() == "audio only"
                or (container in _AUDIO_CONTAINERS and width is None and height is None)
            )
        )
        if not is_audio_only and height is None:
            note_match = _NOTE_HEIGHT_RE.search(format_note or format_desc)
            if note_match:
                height = int(note_match.group(1))

        if not is_audio_only and vcodec is None and acodec is None and height is None and width is None:
            continue

        if is_audio_only:
            width = None
            height = None

        fps = None if is_audio_only else _positive_float(raw.get("fps"))

        tbr = _positive_float(raw.get("tbr"))
        vbr = _positive_float(raw.get("vbr"))
        abr = _positive_float(raw.get("abr"))
        if tbr is not None:
            bitrate_kbps = round(tbr, 2)
        elif vbr is not None and abr is not None:
            bitrate_kbps = round(vbr + abr, 2)
        elif vbr is not None:
            bitrate_kbps = round(vbr, 2)
        elif abr is not None:
            bitrate_kbps = round(abr, 2)
        else:
            bitrate_kbps = None

        item_duration = _positive_float(raw.get("duration")) or top_duration
        filesize_bytes = _positive_int(raw.get("filesize"))
        approx_bytes = _positive_int(raw.get("filesize_approx"))
        if filesize_bytes is not None:
            estimated_bytes: int | None = filesize_bytes
        elif approx_bytes is not None:
            estimated_bytes = approx_bytes
        elif bitrate_kbps is not None and item_duration is not None:
            computed = int(round((bitrate_kbps * 1000.0 / 8.0) * item_duration))
            estimated_bytes = max(1, computed)
        else:
            estimated_bytes = None

        if is_audio_only:
            is_hdr, is_dolby_vision = False, False
        else:
            is_hdr, is_dolby_vision = _detect_hdr_and_dv(raw)

        source_url = _clean_str(raw.get("url") or raw.get("manifest_url") or raw.get("fragment_base_url"))
        label = _build_option_label(
            height=height,
            fps=fps,
            vcodec=vcodec,
            acodec=acodec,
            container=container,
            bitrate_kbps=bitrate_kbps,
            effective_bytes=filesize_bytes if filesize_bytes is not None else estimated_bytes,
            is_hdr=is_hdr,
            is_dolby_vision=is_dolby_vision,
            is_audio_only=is_audio_only,
        )

        options.append(
            FormatOption(
                format_id=format_id,
                height=height,
                width=width,
                fps=fps,
                vcodec=vcodec,
                acodec=acodec,
                container=container,
                bitrate_kbps=bitrate_kbps,
                filesize_bytes=filesize_bytes,
                estimated_bytes=estimated_bytes,
                is_hdr=is_hdr,
                is_dolby_vision=is_dolby_vision,
                is_audio_only=is_audio_only,
                label=label,
                source_url=source_url,
            )
        )

    options.sort(
        key=lambda opt: (
            1 if opt.is_audio_only else 0,
            -(opt.height or 0),
            -(opt.fps or 0.0),
            -(opt.bitrate_kbps or 0.0),
            opt.format_id,
        )
    )
    return options


def _audio_codec_rank(acodec: str | None, mode: str) -> int:
    if mode == "size":
        ranks = {"opus": 0, "aac": 1, "vorbis": 2, "mp3": 3, "eac3": 4, "ac3": 5, "flac": 6, "alac": 7, "pcm": 8}
    elif mode == "quality":
        ranks = {"flac": 0, "alac": 1, "pcm": 2, "opus": 3, "eac3": 4, "aac": 5, "ac3": 6, "vorbis": 7, "mp3": 8}
    else:
        ranks = {"aac": 0, "mp3": 1, "opus": 2, "flac": 3, "alac": 4, "vorbis": 5, "eac3": 6, "ac3": 7}
    return ranks.get(acodec or "", len(ranks))


def _select_audio_format(options: Sequence[FormatOption], pref: QualityPreference) -> FormatOption | None:
    audio_only = [opt for opt in options if opt.is_audio_only]
    pool = audio_only if audio_only else [opt for opt in options if opt.acodec is not None]
    if not pool:
        return None

    def sort_key(opt: FormatOption) -> tuple[Any, ...]:
        rank = _audio_codec_rank(opt.acodec, pref.codec)
        m4a_pref = 0 if (pref.codec == "compat" and opt.container in {"m4a", "mp4"}) else 1
        bitrate = opt.bitrate_kbps or 0.0
        size = opt.effective_bytes or 0
        if pref.codec == "quality":
            return (-bitrate, rank, -size, opt.format_id)
        if pref.codec == "size":
            return (rank, bitrate if bitrate > 0 else float("inf"), size if size > 0 else float("inf"), opt.format_id)
        return (rank, m4a_pref, -bitrate, -size, opt.format_id)

    return min(pool, key=sort_key)


def select_format(
    options: Sequence[FormatOption],
    pref: QualityPreference | None = None,
) -> FormatOption | None:
    """Deterministically select the best matching FormatOption for a QualityPreference."""
    if not options:
        return None
    active_pref = pref if pref is not None else QualityPreference()

    if active_pref.is_exact_format_id:
        for opt in options:
            if opt.format_id == active_pref.quality:
                return opt
        return None

    if active_pref.is_audio:
        return _select_audio_format(options, active_pref)

    candidates = [opt for opt in options if not opt.is_audio_only]
    if not candidates:
        return None

    if not active_pref.allow_hdr:
        candidates = [opt for opt in candidates if not opt.is_hdr and not opt.is_dolby_vision]
        if not candidates:
            return None

    target_height = active_pref.target_height
    if target_height is not None:
        capped = [opt for opt in candidates if opt.height is not None and opt.height <= target_height]
        if capped:
            candidates = capped
        else:
            known_heights = [opt.height for opt in candidates if opt.height is not None]
            if known_heights:
                min_height = min(known_heights)
                candidates = [opt for opt in candidates if opt.height == min_height]

    codec = active_pref.codec
    if codec in EXPLICIT_VIDEO_CODECS:
        fallback_order = _EXPLICIT_FALLBACK_ORDER[codec]
        rank_map = {name: idx for idx, name in enumerate(fallback_order)}

        def explicit_key(opt: FormatOption) -> tuple[Any, ...]:
            c_rank = rank_map.get(opt.vcodec or "", len(fallback_order))
            mp4_rank = 0 if (codec in {"h264", "h265"} and opt.container in _MP4_FAMILY_CONTAINERS) else 1
            return (
                c_rank,
                -(opt.height or 0),
                -(opt.fps or 0.0),
                mp4_rank,
                -(opt.bitrate_kbps or 0.0),
                -(opt.effective_bytes or 0),
                opt.format_id,
            )

        return min(candidates, key=explicit_key)

    if codec == "compat":
        def compat_key(opt: FormatOption) -> tuple[Any, ...]:
            c_rank = _COMPAT_CODEC_RANK.get(opt.vcodec or "", len(_COMPAT_CODEC_RANK))
            mp4_rank = 0 if opt.container in _MP4_FAMILY_CONTAINERS else 1
            return (
                c_rank,
                -(opt.height or 0),
                mp4_rank,
                -(opt.fps or 0.0),
                -(opt.bitrate_kbps or 0.0),
                opt.format_id,
            )

        return min(candidates, key=compat_key)

    if codec == "size":
        def size_key(opt: FormatOption) -> tuple[Any, ...]:
            c_rank = _SIZE_CODEC_RANK.get(opt.vcodec or "", len(_SIZE_CODEC_RANK))
            size_val = opt.effective_bytes if opt.effective_bytes is not None else float("inf")
            bitrate_val = opt.bitrate_kbps if opt.bitrate_kbps is not None else float("inf")
            return (
                -(opt.height or 0),
                c_rank,
                size_val,
                bitrate_val,
                opt.format_id,
            )

        return min(candidates, key=size_key)

    # codec == "quality": highest resolution, highest bitrate, highest fps, HDR bonus if allowed.
    def quality_key(opt: FormatOption) -> tuple[Any, ...]:
        hdr_rank = 0 if (active_pref.allow_hdr and (opt.is_hdr or opt.is_dolby_vision)) else 1
        return (
            -(opt.height or 0),
            -(opt.bitrate_kbps or 0.0),
            -(opt.fps or 0.0),
            hdr_rank,
            -(opt.effective_bytes or 0),
            opt.format_id,
        )

    return min(candidates, key=quality_key)


def build_ytdlp_format_selector(pref: QualityPreference | None = None) -> str:
    """Build a yt-dlp `-f` format selector matching QualityPreference."""
    active_pref = pref if pref is not None else QualityPreference()

    if active_pref.is_exact_format_id:
        return active_pref.quality

    if active_pref.is_audio:
        if active_pref.codec == "size":
            return "ba[acodec^=opus]/ba[ext=m4a]/ba/b"
        if active_pref.codec == "quality":
            return "ba[acodec=flac]/ba/b"
        return "ba[ext=m4a]/ba[acodec^=mp4a]/ba/b"

    height_filter = f"[height<={active_pref.target_height}]" if active_pref.target_height is not None else ""
    hdr_filter = "" if active_pref.allow_hdr else _YTDLP_NO_HDR_FILTER
    vf = f"{height_filter}{hdr_filter}"

    codec = active_pref.codec
    if codec == "compat":
        h264 = _YTDLP_CODEC_FILTERS["h264"]
        h265 = _YTDLP_CODEC_FILTERS["h265"]
        branches = [
            f"bv*{h264}{vf}+ba[ext=m4a]",
            f"bv*{h264}{vf}+ba",
            f"bv*{h265}{vf}+ba[ext=m4a]",
            f"bv*{h265}{vf}+ba",
            f"bv*{vf}+ba[ext=m4a]",
            f"bv*{vf}+ba",
            f"b{h264}{vf}",
            f"b{vf}",
        ]
        return "/".join(branches)

    if codec == "size":
        av1 = _YTDLP_CODEC_FILTERS["av1"]
        h265 = _YTDLP_CODEC_FILTERS["h265"]
        vp9 = _YTDLP_CODEC_FILTERS["vp9"]
        branches = [
            f"bv*{av1}{vf}+ba",
            f"bv*{h265}{vf}+ba",
            f"bv*{vp9}{vf}+ba",
            f"bv*{vf}+ba",
            f"b{vf}",
        ]
        return "/".join(branches)

    if codec == "quality":
        return f"bv*{vf}+ba/b{vf}"

    # Explicit codec: h264, h265, av1, vp9
    cf = _YTDLP_CODEC_FILTERS[codec]
    if codec in {"h264", "h265"}:
        branches = [
            f"bv*{cf}{vf}+ba[ext=m4a]",
            f"bv*{cf}{vf}+ba",
            f"b{cf}{vf}",
            f"bv*{vf}+ba[ext=m4a]",
            f"bv*{vf}+ba",
            f"b{vf}",
        ]
    else:
        branches = [
            f"bv*{cf}{vf}+ba",
            f"b{cf}{vf}",
            f"bv*{vf}+ba",
            f"b{vf}",
        ]
    return "/".join(branches)


def format_options_json(options: Sequence[FormatOption]) -> list[dict[str, Any]]:
    """Serialize FormatOption items into a JSON-safe table for inspect --json and Raycast."""
    rows: list[dict[str, Any]] = []
    for opt in options:
        rows.append(
            {
                "format_id": opt.format_id,
                "label": opt.label,
                "height": opt.height,
                "width": opt.width,
                "resolution": opt.resolution_text,
                "fps": opt.fps,
                "vcodec": opt.vcodec,
                "acodec": opt.acodec,
                "container": opt.container,
                "bitrate_kbps": opt.bitrate_kbps,
                "filesize_bytes": opt.filesize_bytes,
                "estimated_bytes": opt.estimated_bytes,
                "is_hdr": opt.is_hdr,
                "is_dolby_vision": opt.is_dolby_vision,
                "is_audio_only": opt.is_audio_only,
                "source_url": opt.source_url,
            }
        )
    return rows


def _validate_clip_window(start_seconds: float, end_seconds: float) -> tuple[float, float, float]:
    if isinstance(start_seconds, bool) or isinstance(end_seconds, bool):
        raise ValueError("Clip timestamps must be numeric seconds.")
    start = float(start_seconds)
    end = float(end_seconds)
    if not math.isfinite(start) or not math.isfinite(end):
        raise ValueError("Clip timestamps must be finite numbers.")
    if start < 0:
        raise ValueError("Clip start time must be non-negative.")
    if end <= start:
        raise ValueError("Clip end time must be greater than start time.")
    return start, end, end - start


def build_ffmpeg_clip_command(
    ffmpeg_bin: str | Path,
    input_path: str | Path,
    output_path: str | Path,
    start_seconds: float,
    end_seconds: float,
    accurate: bool = False,
    video_codec: str | None = None,
    audio_codec: str | None = None,
) -> list[str]:
    """Construct an ffmpeg clip command for fast keyframe copy or frame-accurate re-encode."""
    ffmpeg = _clean_str(ffmpeg_bin)
    if not ffmpeg:
        raise ValueError("ffmpeg_bin is required.")
    src = _clean_str(input_path)
    dest = _clean_str(output_path)
    if not src or not dest:
        raise ValueError("Both input_path and output_path are required.")

    start, _end, duration = _validate_clip_window(start_seconds, end_seconds)
    vcodec = _validate_safe_token(video_codec, "video_codec", strict_codec=True) if video_codec is not None else "libx264"
    acodec = _validate_safe_token(audio_codec, "audio_codec", strict_codec=True) if audio_codec is not None else "aac"

    cmd: list[str] = [
        ffmpeg,
        "-nostdin",
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
    ]

    if not accurate:
        cmd.extend(
            [
                "-ss",
                f"{start:.3f}",
                "-i",
                src,
                "-t",
                f"{duration:.3f}",
                "-c",
                "copy",
                "-avoid_negative_ts",
                "make_zero",
                dest,
            ]
        )
        return cmd

    # Frame-accurate seeking: hybrid fast pre-seek for large offsets + exact post-decode seek.
    preseek_margin = 5.0
    if start > preseek_margin:
        coarse = start - preseek_margin
        fine = preseek_margin
        cmd.extend(["-ss", f"{coarse:.3f}", "-i", src, "-ss", f"{fine:.3f}"])
    else:
        cmd.extend(["-i", src, "-ss", f"{start:.3f}"])

    cmd.extend(["-t", f"{duration:.3f}"])

    cmd.extend(["-c:v", vcodec])
    if vcodec == "libx264":
        cmd.extend(["-preset", "fast", "-crf", "18", "-pix_fmt", "yuv420p"])
    elif vcodec in _VIDEOTOOLBOX_CODECS:
        cmd.extend(["-q:v", "65", "-pix_fmt", "yuv420p"])
    else:
        cmd.extend(["-pix_fmt", "yuv420p"])

    cmd.extend(["-c:a", acodec])
    if acodec == "aac":
        cmd.extend(["-b:a", "192k"])

    dest_suffix = Path(dest).suffix.lower()
    if dest_suffix not in _NON_FASTSTART_SUFFIXES:
        cmd.extend(["-movflags", "+faststart"])

    cmd.append(dest)
    return cmd


def _resolve_ffprobe(ffmpeg_bin: str | Path, ffprobe_bin: str | Path | None) -> str | None:
    if ffprobe_bin is not None:
        resolved = _clean_str(ffprobe_bin)
        if resolved:
            return resolved
    sibling = Path(ffmpeg_bin).with_name("ffprobe")
    if sibling.is_file():
        return str(sibling)
    return shutil.which("ffprobe")


def probe_media_duration(ffprobe_bin: str | Path, media_path: str | Path, *, timeout: float = 30.0) -> float | None:
    """Return the container duration in seconds via ffprobe, or None if unavailable."""
    ffprobe = _clean_str(ffprobe_bin)
    if not ffprobe:
        return None
    result = run_process(
        [
            ffprobe,
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "default=noprint_wrappers=1:nokey=1",
            str(media_path),
        ],
        capture_output=True,
        text=True,
        timeout=timeout,
        stdin=subprocess.DEVNULL,
    )
    if result.returncode != 0:
        return None
    lines = (result.stdout or "").strip().splitlines()
    if not lines:
        return None
    return _positive_float(lines[0])


@dataclass(frozen=True)
class ClipResult:
    """Verified result of an ffmpeg clip operation."""

    output_path: Path
    duration_seconds: float
    filesize_bytes: int
    accurate: bool
    command: tuple[str, ...]


def run_ffmpeg_clip(
    ffmpeg_bin: str | Path,
    input_path: str | Path,
    output_path: str | Path,
    start_seconds: float,
    end_seconds: float,
    accurate: bool = False,
    video_codec: str | None = None,
    audio_codec: str | None = None,
    *,
    ffprobe_bin: str | Path | None = None,
    timeout: float = 300.0,
) -> ClipResult:
    """Run an ffmpeg clip command and verify output existence and non-zero duration via ffprobe."""
    src = Path(input_path)
    if not src.is_file():
        raise FileNotFoundError(f"Clip source file not found: {src}")

    dest = Path(output_path)
    if dest.is_symlink():
        raise ValueError("Clip output path must not be a symbolic link.")
    if dest.is_dir():
        raise ValueError("Clip output path must not be a directory.")
    if src.resolve() == dest.resolve():
        raise ValueError("Clip output path must be different from input path.")
    dest.parent.mkdir(parents=True, exist_ok=True)

    ffprobe = _resolve_ffprobe(ffmpeg_bin, ffprobe_bin)
    if not ffprobe:
        raise RuntimeError("Verifying clipped media requires ffprobe.")

    # Validate arguments before creating any temporary file on disk.
    build_ffmpeg_clip_command(
        ffmpeg_bin,
        src,
        dest,
        start_seconds,
        end_seconds,
        accurate=accurate,
        video_codec=video_codec,
        audio_codec=audio_codec,
    )

    tmp_fd, tmp_name = tempfile.mkstemp(
        prefix=f".{dest.stem}.",
        suffix=f".tmp{dest.suffix}",
        dir=str(dest.parent),
    )
    os.close(tmp_fd)
    tmp_path = Path(tmp_name)

    try:
        cmd = build_ffmpeg_clip_command(
            ffmpeg_bin,
            src,
            tmp_path,
            start_seconds,
            end_seconds,
            accurate=accurate,
            video_codec=video_codec,
            audio_codec=audio_codec,
        )
        result = run_process(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout,
            stdin=subprocess.DEVNULL,
        )
        if result.returncode != 0 or not tmp_path.is_file() or tmp_path.stat().st_size <= 0:
            stderr_lines = (result.stderr or "").strip().splitlines()
            detail = stderr_lines[-1] if stderr_lines else f"ffmpeg clip failed with exit code {result.returncode}."
            raise RuntimeError(detail)

        duration = probe_media_duration(ffprobe, tmp_path)
        if duration is None or duration <= 0:
            raise RuntimeError(f"Clipped output {dest.name} has zero or unreadable duration.")

        size_bytes = tmp_path.stat().st_size
        os.replace(tmp_path, dest)
    finally:
        tmp_path.unlink(missing_ok=True)

    return ClipResult(
        output_path=dest,
        duration_seconds=duration,
        filesize_bytes=size_bytes,
        accurate=bool(accurate),
        command=tuple(cmd),
    )
