"""Cover saving/embedding (G06), subtitle save/embed (G07), and GIF conversion (G08)."""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
import html
import json
import math
import os
from pathlib import Path
import re
import shutil
import tempfile
from typing import Any
import xml.etree.ElementTree as ET

if __package__:
    from .read_formats import timestamp
    from .runtime import check_batch_cancelled, run_process
else:
    from read_formats import timestamp
    from runtime import check_batch_cancelled, run_process

__all__ = [
    "GIF_COLOR_LADDER",
    "GIF_FPS_LADDER",
    "GIF_SCALE_LADDER",
    "GifResult",
    "SubtitleConfig",
    "SubtitleTrack",
    "convert_to_srt",
    "convert_video_to_gif",
    "detect_image_extension",
    "embed_cover_into_video",
    "embed_subtitles_into_video",
    "save_cover_image",
    "save_subtitle_files",
    "select_subtitle_tracks",
    "to_iso639_2",
]

MAX_COVER_IMAGE_BYTES = 50 * 1024 * 1024
COVER_VIDEO_CONTAINERS = frozenset({".mp4", ".m4v", ".mkv", ".mov"})
SUBTITLE_CODEC_BY_CONTAINER = {
    ".mp4": "mov_text",
    ".m4v": "mov_text",
    ".mov": "mov_text",
    ".mkv": "srt",
}

GIF_COLOR_LADDER: tuple[int, ...] = (256, 128, 64)
GIF_FPS_LADDER: tuple[int, ...] = (15, 12, 10)
GIF_SCALE_LADDER: tuple[float, ...] = (1.0, 0.85, 0.7, 0.55, 0.4)

_REAL_WHICH = shutil.which

_ZH_VARIANT_PRIORITY = {
    "zh-hans": 0,
    "zh-cn": 1,
    "zh": 2,
    "zh-sg": 3,
    "cmn-hans": 3,
    "cmn": 3,
    "chs": 3,
    "zh-hant": 4,
    "zh-tw": 5,
    "zh-hk": 6,
    "zh-mo": 7,
    "cmn-hant": 7,
    "cht": 7,
}

_FORMAT_PRIORITY = {
    "srt": 0,
    "vtt": 1,
    "ttml": 2,
    "xml": 3,
    "srv3": 3,
    "json3": 4,
    "json": 5,
}

_ISO639_1_TO_2: dict[str, str] = {
    "ar": "ara",
    "bg": "bul",
    "bn": "ben",
    "bo": "bod",
    "ca": "cat",
    "cs": "ces",
    "cy": "cym",
    "da": "dan",
    "de": "deu",
    "el": "ell",
    "en": "eng",
    "es": "spa",
    "et": "est",
    "eu": "eus",
    "fa": "fas",
    "fi": "fin",
    "fr": "fra",
    "ga": "gle",
    "he": "heb",
    "hi": "hin",
    "hr": "hrv",
    "hu": "hun",
    "hy": "hye",
    "id": "ind",
    "is": "isl",
    "it": "ita",
    "iw": "heb",
    "ja": "jpn",
    "ka": "kat",
    "km": "khm",
    "ko": "kor",
    "lo": "lao",
    "lt": "lit",
    "lv": "lav",
    "mi": "mri",
    "mk": "mkd",
    "ms": "msa",
    "my": "mya",
    "nb": "nob",
    "nl": "nld",
    "nn": "nno",
    "no": "nor",
    "pl": "pol",
    "pt": "por",
    "ro": "ron",
    "ru": "rus",
    "sk": "slk",
    "sl": "slv",
    "sq": "sqi",
    "sr": "srp",
    "sv": "swe",
    "ta": "tam",
    "te": "tel",
    "th": "tha",
    "tl": "tgl",
    "tr": "tur",
    "uk": "ukr",
    "ur": "urd",
    "vi": "vie",
    "zh": "zho",
    "cmn": "zho",
    "chs": "zho",
    "cht": "zho",
    "yue": "yue",
}

# QuickTime (.mov) maps language codes through a legacy ISO-639-2/B table.
_MOV_ISO639_COMPAT: dict[str, str] = {
    "bod": "tib",
    "ces": "cze",
    "cym": "wel",
    "deu": "ger",
    "ell": "gre",
    "eus": "baq",
    "fas": "per",
    "hye": "arm",
    "isl": "ice",
    "kat": "geo",
    "mkd": "mac",
    "mri": "mao",
    "msa": "may",
    "mya": "bur",
    "nld": "dut",
    "ron": "rum",
    "slk": "slo",
    "sqi": "alb",
    "zho": "chi",
}

_LANGUAGE_DISPLAY_NAMES: dict[str, str] = {
    "zh-hans": "Chinese (Simplified)",
    "zh-cn": "Chinese (Simplified)",
    "zh-sg": "Chinese (Simplified)",
    "zh-hant": "Chinese (Traditional)",
    "zh-tw": "Chinese (Traditional)",
    "zh-hk": "Chinese (Traditional)",
    "zh": "Chinese",
    "en": "English",
    "ja": "Japanese",
    "ko": "Korean",
    "fr": "French",
    "de": "German",
    "es": "Spanish",
    "pt": "Portuguese",
    "ru": "Russian",
    "ar": "Arabic",
    "it": "Italian",
}


@dataclass(frozen=True)
class SubtitleConfig:
    """Configuration for download-mode subtitle selection, export, and embedding."""

    save_subs: bool = False
    langs: tuple[str, ...] = ("zh", "orig")
    embed_subs: bool = False
    auto_translate: bool = True

    def __post_init__(self) -> None:
        if isinstance(self.langs, str):
            normalized = (self.langs,)
        else:
            normalized = tuple(self.langs)
        object.__setattr__(self, "langs", normalized)


@dataclass(frozen=True)
class SubtitleTrack:
    """Normalized subtitle track descriptor."""

    lang: str
    content: str | None = None
    path: Path | None = None
    url: str | None = None
    ext: str | None = None
    is_auto: bool = False
    is_auto_translated: bool = False
    name: str | None = None


@dataclass(frozen=True)
class GifResult:
    """Result summary for video-to-GIF conversion."""

    path: Path
    size_bytes: int
    width: int
    fps: int | float
    colors: int
    under_limit: bool


# ---------------------------------------------------------------------------
# Internal tool, probe, and atomic filesystem helpers
# ---------------------------------------------------------------------------


def _resolve_binary(name: str, explicit: str | os.PathLike[str] | None = None) -> str:
    if explicit is not None:
        candidate = str(explicit)
        if not candidate:
            raise FileNotFoundError(f"Required binary path is empty: {name}")
        return candidate
    found = shutil.which(name)
    if found:
        return found
    if shutil.which is _REAL_WHICH:
        for fallback in (f"/opt/homebrew/bin/{name}", f"/usr/local/bin/{name}"):
            if Path(fallback).is_file():
                return fallback
    raise FileNotFoundError(f"Required binary not found on PATH: {name}")


def _resolve_ffprobe(ffmpeg_bin: str | os.PathLike[str] | None = None) -> str:
    if ffmpeg_bin is not None:
        ffmpeg_path = Path(ffmpeg_bin)
        sibling = ffmpeg_path.parent / ("ffprobe.exe" if ffmpeg_path.suffix.lower() == ".exe" else "ffprobe")
        if sibling.is_file():
            return str(sibling)
    return _resolve_binary("ffprobe")


def _ffmpeg_path(path: Path) -> str:
    """Return an absolute path string so ffmpeg never parses leading '-' or 'proto:' tokens."""
    return os.path.abspath(os.fspath(path))


def _sanitize_metadata_value(value: str) -> str:
    cleaned = "".join(" " if ord(ch) < 32 or ord(ch) == 127 else ch for ch in value)
    return re.sub(r"\s+", " ", cleaned).strip()


def _probe_media(media_path: Path, ffprobe_bin: str) -> dict[str, Any]:
    check_batch_cancelled()
    result = run_process(
        [ffprobe_bin, "-v", "error", "-show_streams", "-show_format", "-of", "json", _ffmpeg_path(media_path)],
        capture_output=True,
        text=True,
        timeout=30,
    )
    if result.returncode != 0:
        detail = _tail_stderr(result.stderr)
        raise RuntimeError(f"ffprobe failed for {media_path.name}" + (f": {detail}" if detail else ""))
    try:
        data = json.loads(result.stdout or "{}")
    except ValueError as exc:
        raise RuntimeError(f"ffprobe returned unreadable JSON for {media_path.name}") from exc
    if not isinstance(data, dict) or not isinstance(data.get("streams"), list):
        raise RuntimeError(f"ffprobe returned incomplete stream metadata for {media_path.name}")
    return data


def _tail_stderr(stderr: str | None, max_lines: int = 6) -> str:
    if not stderr:
        return ""
    lines = [line.strip() for line in stderr.splitlines() if line.strip()]
    return "\n".join(lines[-max_lines:])


def _atomic_write_bytes(
    directory: Path,
    stem: str,
    suffix: str,
    payload: bytes,
    *,
    overwrite: bool = False,
) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".linkget-extra-", suffix=suffix, dir=directory)
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        tmp_path.chmod(0o644)

        target = directory / f"{stem}{suffix}"
        if overwrite:
            if target.is_symlink():
                raise ValueError(f"Refusing to overwrite symlink target: {target}")
            if target.is_dir():
                raise ValueError(f"Refusing to overwrite directory target: {target}")
            os.replace(tmp_path, target)
            return target

        index = 0
        while True:
            candidate = target if index == 0 else directory / f"{stem}-{index}{suffix}"
            if candidate.is_symlink():
                index += 1
                continue
            try:
                os.link(tmp_path, candidate, follow_symlinks=False)
                return candidate
            except FileExistsError:
                index += 1
    finally:
        tmp_path.unlink(missing_ok=True)


def _atomic_replace_file(temp_path: Path, destination: Path) -> Path:
    if destination.is_symlink():
        raise ValueError(f"Refusing to overwrite symlink target: {destination}")
    if destination.is_dir():
        raise ValueError(f"Refusing to overwrite directory target: {destination}")
    destination.parent.mkdir(parents=True, exist_ok=True)
    # Preserve original file permissions when replacing an existing target; default to 0644 for new outputs.
    mode = destination.stat().st_mode & 0o777 if destination.exists() else 0o644
    temp_path.chmod(mode)
    with temp_path.open("rb") as handle:
        os.fsync(handle.fileno())
    os.replace(temp_path, destination)
    return destination


def _make_temp_media_path(directory: Path, prefix: str, suffix: str) -> Path:
    fd, tmp_name = tempfile.mkstemp(prefix=prefix, suffix=suffix, dir=directory)
    os.close(fd)
    return Path(tmp_name)


# ---------------------------------------------------------------------------
# G06: Cover Save & Video Embed
# ---------------------------------------------------------------------------


def detect_image_extension(data: bytes) -> str:
    """Detect real cover image extension (`.jpg`, `.png`, `.webp`) from magic bytes."""
    if not isinstance(data, (bytes, bytearray, memoryview)):
        raise TypeError("Image data must be bytes-like.")
    header = bytes(data[:16])
    if len(header) >= 3 and header[:3] == b"\xff\xd8\xff":
        return ".jpg"
    if len(header) >= 8 and header[:8] == b"\x89PNG\r\n\x1a\n":
        return ".png"
    if len(header) >= 12 and header[:4] == b"RIFF" and header[8:12] == b"WEBP":
        return ".webp"
    raise ValueError("Unsupported or unrecognized cover image format (expected JPEG, PNG, or WebP).")


def _read_cover_bytes(cover_bytes_or_path: bytes | bytearray | memoryview | str | os.PathLike[str]) -> bytes:
    if isinstance(cover_bytes_or_path, (bytes, bytearray, memoryview)):
        data = bytes(cover_bytes_or_path)
    else:
        source = Path(cover_bytes_or_path)
        if not source.is_file():
            raise FileNotFoundError(f"Cover image not found: {source}")
        size = source.stat().st_size
        if size == 0:
            raise ValueError(f"Cover image is empty: {source}")
        if size > MAX_COVER_IMAGE_BYTES:
            raise ValueError(f"Cover image exceeds size limit ({MAX_COVER_IMAGE_BYTES} bytes): {source}")
        data = source.read_bytes()
    if not data:
        raise ValueError("Cover image data is empty.")
    if len(data) > MAX_COVER_IMAGE_BYTES:
        raise ValueError(f"Cover image exceeds size limit ({MAX_COVER_IMAGE_BYTES} bytes).")
    return data


def save_cover_image(
    cover_bytes_or_path: bytes | bytearray | memoryview | str | os.PathLike[str],
    video_path: str | os.PathLike[str],
    overwrite: bool = False,
) -> Path:
    """Save a sibling cover image next to `video_path` using its real detected extension."""
    data = _read_cover_bytes(cover_bytes_or_path)
    ext = detect_image_extension(data)
    video = Path(video_path)
    return _atomic_write_bytes(video.parent, video.stem, ext, data, overwrite=overwrite)


def _convert_webp_to_jpeg(webp_path: Path, work_dir: Path, ffmpeg: str) -> Path:
    jpg_path = _make_temp_media_path(work_dir, ".linkget-cover-conv-", ".jpg")
    check_batch_cancelled()
    result = run_process(
        [
            ffmpeg, "-y", "-v", "error",
            "-i", _ffmpeg_path(webp_path),
            "-frames:v", "1",
            "-q:v", "2",
            _ffmpeg_path(jpg_path),
        ],
        capture_output=True,
        text=True,
        timeout=30,
    )
    if result.returncode != 0 or not jpg_path.is_file() or jpg_path.stat().st_size == 0:
        jpg_path.unlink(missing_ok=True)
        detail = _tail_stderr(result.stderr)
        raise RuntimeError("Failed to convert WebP cover to JPEG" + (f": {detail}" if detail else ""))
    if detect_image_extension(jpg_path.read_bytes()[:16]) != ".jpg":
        jpg_path.unlink(missing_ok=True)
        raise RuntimeError("WebP cover conversion did not produce a valid JPEG.")
    return jpg_path


def embed_cover_into_video(
    video_path: str | os.PathLike[str],
    cover_path: str | os.PathLike[str],
    ffmpeg_bin: str | os.PathLike[str] | None = None,
) -> Path:
    """Embed a JPEG/PNG (or WebP->JPEG) cover as `attached_pic` using atomic temp-file swap."""
    video = Path(video_path)
    cover = Path(cover_path)
    if not video.is_file():
        raise FileNotFoundError(f"Video file not found: {video}")
    if video.is_symlink():
        raise ValueError(f"Refusing to modify symlink video target: {video}")
    container = video.suffix.lower()
    if container not in COVER_VIDEO_CONTAINERS:
        raise ValueError(f"Unsupported video container for cover embedding: {container or '<none>'}")

    cover_bytes = _read_cover_bytes(cover)
    cover_ext = detect_image_extension(cover_bytes)

    ffmpeg = _resolve_binary("ffmpeg", ffmpeg_bin)
    ffprobe = _resolve_ffprobe(ffmpeg_bin)
    probe_data = _probe_media(video, ffprobe)
    streams = probe_data["streams"]
    real_video_count = sum(
        1
        for stream in streams
        if stream.get("codec_type") == "video" and (stream.get("disposition") or {}).get("attached_pic") != 1
    )
    if real_video_count == 0:
        raise ValueError(f"Video file contains no primary video stream: {video.name}")

    converted_cover: Path | None = None
    temp_output: Path | None = None
    try:
        effective_cover = cover
        effective_ext = cover_ext
        if cover_ext == ".webp":
            converted_cover = _convert_webp_to_jpeg(cover, video.parent, ffmpeg)
            effective_cover = converted_cover
            effective_ext = ".jpg"

        temp_output = _make_temp_media_path(video.parent, ".linkget-cover-", container)

        if container == ".mkv":
            existing_attachments = sum(1 for stream in streams if stream.get("codec_type") == "attachment")
            mime = "image/png" if effective_ext == ".png" else "image/jpeg"
            attach_name = f"cover{effective_ext}"
            command = [
                ffmpeg, "-y", "-v", "error",
                "-i", _ffmpeg_path(video),
                "-map", "0:V",
                "-map", "0:a?",
                "-map", "0:s?",
                "-map", "0:t?",
                "-c", "copy",
                "-attach", _ffmpeg_path(effective_cover),
                f"-metadata:s:t:{existing_attachments}", f"mimetype={mime}",
                f"-metadata:s:t:{existing_attachments}", f"filename={attach_name}",
                _ffmpeg_path(temp_output),
            ]
        else:
            command = [
                ffmpeg, "-y", "-v", "error",
                "-i", _ffmpeg_path(video),
                "-i", _ffmpeg_path(effective_cover),
                "-map", "0:V",
                "-map", "0:a?",
                "-map", "0:s?",
                "-map", "1:v:0",
                "-c", "copy",
                f"-disposition:v:{real_video_count}", "attached_pic",
                "-movflags", "+faststart",
            ]
            if container == ".mov":
                # QuickTime's raw `mov` muxer drops `attached_pic`; ISO BMFF `mp4` preserves the covr atom.
                command.extend(["-f", "mp4"])
            command.append(_ffmpeg_path(temp_output))

        check_batch_cancelled()
        result = run_process(command, capture_output=True, text=True, timeout=300)
        if result.returncode != 0 or not temp_output.is_file() or temp_output.stat().st_size == 0:
            detail = _tail_stderr(result.stderr)
            raise RuntimeError("Failed to embed cover into video" + (f": {detail}" if detail else ""))

        verified = _probe_media(temp_output, ffprobe)
        has_attached_pic = any(
            stream.get("codec_type") == "video" and (stream.get("disposition") or {}).get("attached_pic") == 1
            for stream in verified["streams"]
        )
        if not has_attached_pic:
            raise RuntimeError(f"Cover stream was not preserved as attached_pic in {container} output.")

        _atomic_replace_file(temp_output, video)
        temp_output = None
        return video
    finally:
        if temp_output is not None:
            temp_output.unlink(missing_ok=True)
        if converted_cover is not None:
            converted_cover.unlink(missing_ok=True)


# ---------------------------------------------------------------------------
# G07: Download-Mode Subtitle Selection, Conversion, Save, and Soft Embed
# ---------------------------------------------------------------------------


def _canonical_lang(lang: str) -> str:
    cleaned = (lang or "").strip().replace("_", "-").lower()
    if cleaned.startswith("ai-"):
        cleaned = cleaned[3:]
    return cleaned


def _strip_orig_suffix(lang: str) -> tuple[str, bool]:
    canonical = _canonical_lang(lang)
    if canonical.endswith("-orig"):
        return canonical[:-5], True
    return canonical, False


def _base_lang(lang: str) -> str:
    stripped, _ = _strip_orig_suffix(lang)
    base = stripped.split("-", 1)[0]
    if base in {"cmn", "chs", "cht"}:
        return "zh"
    return base


def _is_chinese_lang(lang: str) -> bool:
    return _base_lang(lang) == "zh"


def to_iso639_2(lang: str, *, container: str | None = None) -> str:
    """Convert a BCP-47 / ISO-639-1 / ISO-639-2 language tag to a 3-letter ISO-639-2 code."""
    stripped, _ = _strip_orig_suffix(lang)
    if not stripped:
        return "und"
    primary = stripped.split("-", 1)[0]
    code = _ISO639_1_TO_2.get(primary)
    if code is None:
        if len(primary) == 3 and primary.isascii() and primary.isalpha():
            code = primary
        else:
            code = "und"
    if container and container.lower() == ".mov":
        code = _MOV_ISO639_COMPAT.get(code, code)
    return code


def _language_title(lang: str, explicit_name: str | None = None) -> str:
    if explicit_name and explicit_name.strip():
        return explicit_name.strip()
    stripped, _ = _strip_orig_suffix(lang)
    if stripped in _LANGUAGE_DISPLAY_NAMES:
        return _LANGUAGE_DISPLAY_NAMES[stripped]
    base = _base_lang(lang)
    if base in _LANGUAGE_DISPLAY_NAMES:
        return _LANGUAGE_DISPLAY_NAMES[base]
    return stripped or "Unknown"


def _coerce_track(item: SubtitleTrack | Mapping[str, Any], *, default_lang: str | None = None, default_auto: bool = False) -> SubtitleTrack:
    if isinstance(item, SubtitleTrack):
        return item
    if not isinstance(item, Mapping):
        raise TypeError(f"Unsupported subtitle track entry: {type(item).__name__}")
    lang = str(item.get("lang") or item.get("language") or item.get("code") or default_lang or "").strip()
    if not lang:
        raise ValueError("Subtitle track is missing a language code.")
    raw_path = item.get("path") or item.get("file")
    path = Path(raw_path) if raw_path is not None else None
    raw_content = item.get("content")
    if raw_content is None:
        raw_content = item.get("data") if "data" in item else item.get("text")
    content = str(raw_content) if raw_content is not None else None
    url = str(item["url"]) if item.get("url") else None
    ext_val = item.get("ext") or item.get("format")
    ext = str(ext_val).lstrip(".").lower() if ext_val else None
    is_auto = bool(item.get("is_auto", item.get("auto", item.get("automatic", default_auto))))
    is_auto_translated = bool(
        item.get("is_auto_translated", item.get("auto_translated", item.get("auto_translate", item.get("translated", False))))
    )
    if url and "tlang=" in url.lower():
        is_auto_translated = True
    name_val = item.get("name") or item.get("title") or item.get("label")
    name = str(name_val) if name_val else None
    return SubtitleTrack(
        lang=lang,
        content=content,
        path=path,
        url=url,
        ext=ext,
        is_auto=is_auto,
        is_auto_translated=is_auto_translated,
        name=name,
    )


def _normalize_available_tracks(available_tracks: Any) -> list[SubtitleTrack]:
    if not available_tracks:
        return []
    tracks: list[SubtitleTrack] = []
    if isinstance(available_tracks, Mapping):
        if "subtitles" in available_tracks or "automatic_captions" in available_tracks:
            for field, auto_flag in (("subtitles", False), ("automatic_captions", True)):
                bucket = available_tracks.get(field) or {}
                if not isinstance(bucket, Mapping):
                    continue
                for lang, variants in bucket.items():
                    if isinstance(variants, (str, SubtitleTrack, Mapping)):
                        variants = [variants]
                    for variant in variants or ():
                        if isinstance(variant, str):
                            tracks.append(SubtitleTrack(lang=str(lang), content=variant, is_auto=auto_flag))
                        else:
                            tracks.append(_coerce_track(variant, default_lang=str(lang), default_auto=auto_flag))
            return tracks
        for lang, variants in available_tracks.items():
            if isinstance(variants, (str, SubtitleTrack, Mapping)):
                variants = [variants]
            for variant in variants or ():
                if isinstance(variant, str):
                    tracks.append(SubtitleTrack(lang=str(lang), content=variant))
                else:
                    tracks.append(_coerce_track(variant, default_lang=str(lang)))
        return tracks

    for item in available_tracks:
        tracks.append(_coerce_track(item))
    return tracks


def _track_is_auto_translated(track: SubtitleTrack, inferred_orig: str | None) -> bool:
    if track.is_auto_translated:
        return True
    if not track.is_auto:
        return False
    _, has_orig_marker = _strip_orig_suffix(track.lang)
    if has_orig_marker:
        return False
    if inferred_orig is not None and _base_lang(track.lang) != _base_lang(inferred_orig):
        return True
    return False


def _format_rank(track: SubtitleTrack) -> int:
    ext = (track.ext or (track.path.suffix.lstrip(".") if track.path else "")).lower()
    return _FORMAT_PRIORITY.get(ext, 9)


def _pick_best_track_for_slot(
    tracks: list[SubtitleTrack],
    requested: str,
    *,
    auto_translate: bool,
    inferred_orig: str | None,
) -> SubtitleTrack | None:
    req_canonical, _ = _strip_orig_suffix(requested)
    if not req_canonical:
        return None

    candidates: list[tuple[tuple[Any, ...], SubtitleTrack]] = []

    if req_canonical == "zh":
        for track in tracks:
            if not _is_chinese_lang(track.lang):
                continue
            translated = _track_is_auto_translated(track, inferred_orig)
            if translated and not auto_translate:
                continue
            # Also exclude generic auto-caption zh when auto_translate=False and original language is unknown/non-zh
            if not auto_translate and track.is_auto and (inferred_orig is None or not _is_chinese_lang(inferred_orig)):
                continue
            stripped, _ = _strip_orig_suffix(track.lang)
            # Rank: human (0) < same-lang auto (1) < auto-translated (2)
            source_tier = 2 if translated else (1 if track.is_auto else 0)
            variant_rank = _ZH_VARIANT_PRIORITY.get(stripped, 8)
            key = (source_tier, variant_rank, _format_rank(track), stripped, track.lang)
            candidates.append((key, track))
    else:
        req_base = _base_lang(req_canonical)
        req_has_region = "-" in req_canonical
        for track in tracks:
            stripped, has_orig_marker = _strip_orig_suffix(track.lang)
            track_base = _base_lang(track.lang)
            if req_has_region:
                if stripped == req_canonical:
                    match_rank = 0
                elif track_base == req_base:
                    match_rank = 1
                else:
                    continue
            else:
                if stripped == req_canonical:
                    match_rank = 0
                elif track_base == req_base:
                    match_rank = 1
                else:
                    continue
            translated = _track_is_auto_translated(track, inferred_orig)
            if translated and not auto_translate:
                continue
            source_tier = 2 if translated else (1 if track.is_auto else 0)
            # Prefer -orig marker slightly when matching original language
            orig_bonus = 0 if (has_orig_marker and inferred_orig and track_base == _base_lang(inferred_orig)) else 1
            key = (source_tier, match_rank, orig_bonus, _format_rank(track), stripped, track.lang)
            candidates.append((key, track))

    if not candidates:
        return None
    candidates.sort(key=lambda item: item[0])
    return candidates[0][1]


def select_subtitle_tracks(
    available_tracks: Sequence[SubtitleTrack | Mapping[str, Any]] | Mapping[str, Any],
    config: SubtitleConfig,
    original_lang: str | None = None,
) -> list[SubtitleTrack]:
    """Deterministically select subtitle tracks according to `config` and `original_lang`."""
    tracks = _normalize_available_tracks(available_tracks)
    if not tracks or not config.langs:
        return []

    inferred_orig = _strip_orig_suffix(original_lang)[0] if original_lang else None
    if inferred_orig is None:
        orig_markers = sorted(
            _strip_orig_suffix(t.lang)[0]
            for t in tracks
            if _strip_orig_suffix(t.lang)[1]
        )
        if orig_markers:
            inferred_orig = orig_markers[0]

    selected: list[SubtitleTrack] = []
    seen_keys: set[tuple[str, bool, bool]] = set()
    seen_bases: set[str] = set()

    for slot in config.langs:
        slot_norm = _canonical_lang(slot)
        if not slot_norm:
            continue
        target_lang = inferred_orig if slot_norm == "orig" else slot_norm
        if not target_lang:
            continue
        chosen = _pick_best_track_for_slot(
            tracks,
            target_lang,
            auto_translate=config.auto_translate,
            inferred_orig=inferred_orig,
        )
        if chosen is None:
            continue
        stripped, _ = _strip_orig_suffix(chosen.lang)
        dedup_key = (stripped, chosen.is_auto, chosen.is_auto_translated)
        if dedup_key in seen_keys:
            continue
        # Avoid selecting duplicate same-language track when "orig" resolves to an already-chosen language
        if slot_norm == "orig" and _base_lang(chosen.lang) in seen_bases:
            continue
        seen_keys.add(dedup_key)
        seen_bases.add(_base_lang(chosen.lang))
        selected.append(chosen)

    return selected


# ---------------------------------------------------------------------------
# Clean Subtitle -> SRT Converter (SRT / VTT / TTML / JSON3 / Bilibili JSON)
# ---------------------------------------------------------------------------

_CUE_TIME_RE = re.compile(
    r"(?P<start>(?:\d{1,2}:)?\d{2}:\d{2}[.,]\d{3})\s*-->\s*(?P<end>(?:\d{1,2}:)?\d{2}:\d{2}[.,]\d{3})"
)
_INLINE_TAG_RE = re.compile(r"</?[^>]+>")


def _parse_clock_seconds(value: str, *, frame_rate: float = 30.0, tick_rate: float = 10_000_000.0) -> float:
    text = value.strip().replace(",", ".")
    if not text:
        raise ValueError("Empty subtitle timestamp.")
    offset_match = re.fullmatch(r"(\d+(?:\.\d+)?)(h|m|s|ms|f|t)", text)
    if offset_match:
        amount = float(offset_match.group(1))
        unit = offset_match.group(2)
        if unit == "h":
            return amount * 3600.0
        if unit == "m":
            return amount * 60.0
        if unit == "s":
            return amount
        if unit == "ms":
            return amount / 1000.0
        if unit == "f":
            return amount / max(frame_rate, 1.0)
        if unit == "t":
            return amount / max(tick_rate, 1.0)
    parts = text.split(":")
    if len(parts) == 1 and re.fullmatch(r"\d+(?:\.\d+)?", text):
        return float(text)
    if len(parts) == 2:
        return int(parts[0]) * 60.0 + float(parts[1])
    if len(parts) == 3:
        return int(parts[0]) * 3600.0 + int(parts[1]) * 60.0 + float(parts[2])
    if len(parts) == 4:
        # HH:MM:SS:FF (TTML frames)
        return int(parts[0]) * 3600.0 + int(parts[1]) * 60.0 + int(parts[2]) + float(parts[3]) / max(frame_rate, 1.0)
    raise ValueError(f"Unrecognized subtitle timestamp: {value!r}")


def _clean_cue_text(raw: str) -> str:
    text = raw.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"<br\s*/?>", "\n", text, flags=re.IGNORECASE)
    text = _INLINE_TAG_RE.sub("", text)
    text = html.unescape(text).replace("\u00a0", " ")
    lines = [re.sub(r"[ \t]+", " ", line).strip() for line in text.split("\n")]
    lines = [line for line in lines if line]
    return "\n".join(lines)


def _parse_json_cues(raw: str) -> list[tuple[float, float, str]]:
    data = json.loads(raw)
    cues: list[tuple[float, float, str]] = []
    if isinstance(data, dict) and isinstance(data.get("events"), list):
        events = data["events"]
        for idx, event in enumerate(events):
            if not isinstance(event, dict) or "tStartMs" not in event:
                continue
            segs = event.get("segs")
            if not isinstance(segs, list):
                continue
            text = _clean_cue_text("".join(str(seg.get("utf8", "")) for seg in segs if isinstance(seg, dict)))
            if not text:
                continue
            start = float(event["tStartMs"]) / 1000.0
            dur_ms = event.get("dDurationMs")
            if dur_ms is not None and float(dur_ms) > 0:
                end = start + float(dur_ms) / 1000.0
            else:
                next_start = None
                for nxt in events[idx + 1 :]:
                    if isinstance(nxt, dict) and "tStartMs" in nxt:
                        candidate = float(nxt["tStartMs"]) / 1000.0
                        if candidate > start:
                            next_start = candidate
                            break
                end = min(next_start, start + 5.0) if next_start is not None else start + 2.0
            cues.append((start, end, text))
    elif isinstance(data, dict) and isinstance(data.get("body"), list):
        for item in data["body"]:
            if not isinstance(item, dict):
                continue
            text = _clean_cue_text(str(item.get("content", "")))
            if not text:
                continue
            cues.append((float(item["from"]), float(item["to"]), text))
    elif isinstance(data, list):
        for item in data:
            if not isinstance(item, dict):
                continue
            text = _clean_cue_text(str(item.get("text") or item.get("content") or ""))
            if not text:
                continue
            cues.append((float(item["start"]), float(item["end"]), text))
    else:
        raise ValueError("Unsupported JSON subtitle structure.")
    return cues


def _local_tag(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].lower() if "}" in tag else tag.lower()


def _extract_xml_text(element: ET.Element) -> str:
    parts: list[str] = []
    if element.text:
        parts.append(element.text)
    for child in element:
        if _local_tag(child.tag) == "br":
            parts.append("\n")
        else:
            parts.append(_extract_xml_text(child))
        if child.tail:
            parts.append(child.tail)
    return "".join(parts)


def _parse_ttml_cues(raw: str) -> list[tuple[float, float, str]]:
    cleaned = raw.lstrip("\ufeff").strip()
    if re.search(r"<!(?:DOCTYPE|ENTITY)\b", cleaned, flags=re.IGNORECASE):
        raise ValueError("Refusing XML subtitle containing DOCTYPE or ENTITY declarations.")
    root = ET.fromstring(cleaned)
    tick_rate = 10_000_000.0
    frame_rate = 30.0
    for attr_key, attr_val in root.attrib.items():
        local = _local_tag(attr_key)
        if local == "tickrate":
            try:
                tick_rate = float(attr_val)
            except ValueError:
                pass
        elif local == "framerate":
            try:
                frame_rate = float(attr_val)
            except ValueError:
                pass

    cues: list[tuple[float, float, str]] = []
    for elem in root.iter():
        tag = _local_tag(elem.tag)
        if tag not in {"p", "text"}:
            continue
        begin_attr = elem.attrib.get("begin") or elem.attrib.get("t") or elem.attrib.get("start")
        end_attr = elem.attrib.get("end")
        dur_attr = elem.attrib.get("dur") or elem.attrib.get("d")
        if begin_attr is None:
            continue
        if "t" in elem.attrib and begin_attr.isdigit():
            start = float(begin_attr) / 1000.0
        else:
            start = _parse_clock_seconds(begin_attr, frame_rate=frame_rate, tick_rate=tick_rate)

        if end_attr is not None:
            end = _parse_clock_seconds(end_attr, frame_rate=frame_rate, tick_rate=tick_rate)
        elif dur_attr is not None:
            if "d" in elem.attrib and dur_attr.isdigit():
                end = start + float(dur_attr) / 1000.0
            else:
                end = start + _parse_clock_seconds(dur_attr, frame_rate=frame_rate, tick_rate=tick_rate)
        else:
            end = start + 2.0

        text = _clean_cue_text(_extract_xml_text(elem))
        if text:
            cues.append((start, end, text))
    return cues


def _parse_vtt_or_srt_cues(raw: str) -> list[tuple[float, float, str]]:
    text = raw.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    blocks = re.split(r"\n[ \t]*\n+", text)
    cues: list[tuple[float, float, str]] = []
    for block in blocks:
        lines = [line.rstrip() for line in block.split("\n") if line.strip() != ""]
        if not lines:
            continue
        first = lines[0].strip()
        if first.startswith(("WEBVTT", "NOTE", "STYLE", "REGION")):
            continue
        timing_idx = None
        match = None
        for idx, line in enumerate(lines[:2]):
            found = _CUE_TIME_RE.match(line.strip())
            if found:
                timing_idx = idx
                match = found
                break
        if timing_idx is None or match is None:
            continue
        start = _parse_clock_seconds(match.group("start"))
        end = _parse_clock_seconds(match.group("end"))
        body = _clean_cue_text("\n".join(lines[timing_idx + 1 :]))
        if body:
            cues.append((start, end, body))
    return cues


def _detect_subtitle_format(raw: str, fmt: str | None = None) -> str:
    if fmt:
        cleaned = fmt.lstrip(".").lower()
        if cleaned in {"srt", "vtt", "ttml", "xml", "dfxp", "srv3", "json3", "json"}:
            return cleaned
    stripped = raw.lstrip("\ufeff").lstrip()
    if stripped.startswith(("{", "[")):
        return "json3"
    if stripped.startswith("WEBVTT"):
        return "vtt"
    if stripped.startswith("<"):
        return "ttml"
    if "-->" in stripped:
        return "srt"
    raise ValueError("Unable to detect subtitle format.")


def convert_to_srt(content: str, fmt: str | None = None) -> str:
    """Convert SRT, WebVTT, TTML/XML, or JSON3/JSON subtitle content to normalized SRT."""
    if not isinstance(content, str) or not content.strip():
        raise ValueError("Subtitle content is empty.")
    detected = _detect_subtitle_format(content, fmt)
    if detected in {"json3", "json"}:
        cues = _parse_json_cues(content)
    elif detected in {"ttml", "xml", "dfxp", "srv3"}:
        cues = _parse_ttml_cues(content)
    else:
        cues = _parse_vtt_or_srt_cues(content)

    normalized: list[tuple[float, float, str]] = []
    for start, end, text in cues:
        if not math.isfinite(start) or not math.isfinite(end):
            continue
        start = max(0.0, start)
        end = max(start + 0.001, end)
        if normalized and normalized[-1] == (start, end, text):
            continue
        normalized.append((start, end, text))

    if not normalized:
        raise ValueError("No valid subtitle cues found in input.")

    out_blocks = [
        f"{index}\n{timestamp(start, srt=True)} --> {timestamp(end, srt=True)}\n{text}"
        for index, (start, end, text) in enumerate(normalized, 1)
    ]
    return "\n\n".join(out_blocks) + "\n"


def _sanitize_lang_tag(lang: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9-]+", "-", (lang or "").strip().replace("_", "-")).strip("-")
    return cleaned or "und"


def save_subtitle_files(
    video_path: str | os.PathLike[str],
    tracks: Sequence[SubtitleTrack | Mapping[str, Any]],
    overwrite: bool = False,
) -> list[Path]:
    """Write normalized sibling `.srt` subtitle files next to `video_path` without overwriting."""
    video = Path(video_path)
    saved_paths: list[Path] = []
    for item in tracks:
        track = _coerce_track(item)
        if track.content is not None:
            raw_text = track.content
        elif track.path is not None:
            source_path = Path(track.path)
            if not source_path.is_file():
                raise FileNotFoundError(f"Subtitle source file not found: {source_path}")
            raw_text = source_path.read_text(encoding="utf-8-sig")
        else:
            raise ValueError(f"Subtitle track {track.lang!r} has neither inline content nor a local file path.")

        source_fmt = track.ext or (track.path.suffix.lstrip(".") if track.path is not None else None)
        srt_text = convert_to_srt(raw_text, fmt=source_fmt)
        safe_lang = _sanitize_lang_tag(track.lang)
        written = _atomic_write_bytes(
            video.parent,
            f"{video.stem}.{safe_lang}",
            ".srt",
            srt_text.encode("utf-8"),
            overwrite=overwrite,
        )
        saved_paths.append(written)
    return saved_paths


def _infer_lang_from_srt_path(srt_path: Path) -> str:
    stem = srt_path.stem
    if "." in stem:
        candidate = stem.rsplit(".", 1)[-1]
        # Strip non-overwriting numeric suffix like `zh-Hans-1` -> `zh-Hans`
        candidate = re.sub(r"-\d+$", "", candidate)
        if candidate and re.fullmatch(r"[A-Za-z]{2,3}(?:-[A-Za-z0-9]{2,8})*", candidate):
            return candidate
    return "und"


def _normalize_embed_track(entry: Any) -> tuple[Path, str, str | None]:
    if isinstance(entry, (str, os.PathLike)):
        srt_path = Path(entry)
        return srt_path, _infer_lang_from_srt_path(srt_path), None
    if isinstance(entry, SubtitleTrack):
        if entry.path is None:
            raise ValueError(f"SubtitleTrack {entry.lang!r} must have a local .srt path to embed.")
        return Path(entry.path), entry.lang, entry.name
    if isinstance(entry, Mapping):
        raw_path = entry.get("path") or entry.get("file")
        if not raw_path:
            raise ValueError("Subtitle embed entry is missing 'path'.")
        srt_path = Path(raw_path)
        lang = str(entry.get("lang") or entry.get("language") or _infer_lang_from_srt_path(srt_path))
        title = entry.get("title") or entry.get("name")
        return srt_path, lang, (str(title) if title else None)
    if isinstance(entry, tuple) and 2 <= len(entry) <= 3:
        srt_path = Path(entry[0])
        lang = str(entry[1])
        title = str(entry[2]) if len(entry) == 3 and entry[2] is not None else None
        return srt_path, lang, title
    raise TypeError(f"Unsupported subtitle track descriptor for embedding: {type(entry).__name__}")


def embed_subtitles_into_video(
    video_path: str | os.PathLike[str],
    srt_tracks: Sequence[Any],
    ffmpeg_bin: str | os.PathLike[str] | None = None,
) -> Path:
    """Soft-embed `.srt` tracks (`mov_text` for MP4/M4V/MOV, `srt` for MKV) with ISO-639-2 tags."""
    video = Path(video_path)
    if not video.is_file():
        raise FileNotFoundError(f"Video file not found: {video}")
    if video.is_symlink():
        raise ValueError(f"Refusing to modify symlink video target: {video}")
    container = video.suffix.lower()
    sub_codec = SUBTITLE_CODEC_BY_CONTAINER.get(container)
    if sub_codec is None:
        raise ValueError(f"Unsupported video container for subtitle embedding: {container or '<none>'}")

    normalized_tracks = [_normalize_embed_track(entry) for entry in srt_tracks]
    if not normalized_tracks:
        return video

    for srt_path, _, _ in normalized_tracks:
        if not srt_path.is_file() or srt_path.stat().st_size == 0:
            raise FileNotFoundError(f"Subtitle .srt file not found or empty: {srt_path}")

    ffmpeg = _resolve_binary("ffmpeg", ffmpeg_bin)
    ffprobe = _resolve_ffprobe(ffmpeg_bin)
    probe_data = _probe_media(video, ffprobe)
    existing_subs = sum(1 for stream in probe_data["streams"] if stream.get("codec_type") == "subtitle")

    temp_output: Path | None = None
    try:
        temp_output = _make_temp_media_path(video.parent, ".linkget-subs-", container)
        command = [ffmpeg, "-y", "-v", "error", "-i", _ffmpeg_path(video)]
        for srt_path, _, _ in normalized_tracks:
            command.extend(["-i", _ffmpeg_path(srt_path)])

        command.extend(["-map", "0"])
        for input_index in range(1, len(normalized_tracks) + 1):
            command.extend(["-map", f"{input_index}:0"])

        command.extend(["-c", "copy"])
        for offset, (_, lang, explicit_title) in enumerate(normalized_tracks):
            out_sub_idx = existing_subs + offset
            iso_code = to_iso639_2(lang, container=container)
            title = _sanitize_metadata_value(_language_title(lang, explicit_title)) or "Unknown"
            command.extend([
                f"-c:s:{out_sub_idx}", sub_codec,
                f"-metadata:s:s:{out_sub_idx}", f"language={iso_code}",
                f"-metadata:s:s:{out_sub_idx}", f"title={title}",
            ])
            if container in {".mp4", ".m4v", ".mov"}:
                command.extend([f"-metadata:s:s:{out_sub_idx}", f"handler_name={title}"])

        if container in {".mp4", ".m4v", ".mov"}:
            command.extend(["-movflags", "+faststart"])
        command.append(_ffmpeg_path(temp_output))

        check_batch_cancelled()
        result = run_process(command, capture_output=True, text=True, timeout=300)
        if result.returncode != 0 or not temp_output.is_file() or temp_output.stat().st_size == 0:
            detail = _tail_stderr(result.stderr)
            raise RuntimeError("Failed to embed subtitles into video" + (f": {detail}" if detail else ""))

        verified = _probe_media(temp_output, ffprobe)
        new_subs = sum(1 for stream in verified["streams"] if stream.get("codec_type") == "subtitle")
        if new_subs < existing_subs + len(normalized_tracks):
            raise RuntimeError("Embedded subtitle streams were not preserved in output container.")

        _atomic_replace_file(temp_output, video)
        temp_output = None
        return video
    finally:
        if temp_output is not None:
            temp_output.unlink(missing_ok=True)


# ---------------------------------------------------------------------------
# G08: Animated MP4 -> WeChat/QQ-Friendly GIF (<= 1MB)
# ---------------------------------------------------------------------------


def _parse_frame_rate(raw: Any) -> float | None:
    if not isinstance(raw, str) or "/" not in raw:
        return None
    try:
        num_s, den_s = raw.split("/", 1)
        num, den = float(num_s), float(den_s)
        if den > 0 and num > 0:
            fps = num / den
            if math.isfinite(fps) and fps > 0:
                return fps
    except ValueError:
        return None
    return None


def _build_gif_ladder() -> list[tuple[int, int, float]]:
    """Progressive compression ladder: colors -> fps -> width scale."""
    steps: list[tuple[int, int, float]] = []
    # Phase 1: step down colors at initial fps and full scale
    for colors in GIF_COLOR_LADDER:
        steps.append((colors, GIF_FPS_LADDER[0], GIF_SCALE_LADDER[0]))
    # Phase 2: step down fps at lowest color count and full scale
    for fps in GIF_FPS_LADDER[1:]:
        steps.append((GIF_COLOR_LADDER[-1], fps, GIF_SCALE_LADDER[0]))
    # Phase 3: step down width scale at lowest colors and lowest fps
    for scale in GIF_SCALE_LADDER[1:]:
        steps.append((GIF_COLOR_LADDER[-1], GIF_FPS_LADDER[-1], scale))
    return steps


def _scaled_width(source_width: int, scale: float) -> int:
    if scale >= 1.0:
        return source_width
    raw = max(16, int(round(source_width * scale)))
    even = (raw // 2) * 2
    return max(16, min(source_width, even))


def _encode_gif_two_pass(
    ffmpeg: str,
    video: Path,
    work_dir: Path,
    *,
    width: int,
    fps: float,
    colors: int,
    attempt_index: int,
) -> Path:
    palette_path = work_dir / f"palette_{attempt_index}.png"
    gif_path = work_dir / f"candidate_{attempt_index}.gif"
    fps_expr = f"{fps:g}"
    scale_filter = f"fps={fps_expr},scale={width}:-1:flags=lanczos"

    check_batch_cancelled()
    pass1 = run_process(
        [
            ffmpeg, "-y", "-v", "error",
            "-i", _ffmpeg_path(video),
            "-vf", f"{scale_filter},palettegen=max_colors={colors}:stats_mode=diff",
            "-frames:v", "1",
            "-update", "1",
            _ffmpeg_path(palette_path),
        ],
        capture_output=True,
        text=True,
        timeout=180,
    )
    if pass1.returncode != 0 or not palette_path.is_file() or palette_path.stat().st_size == 0:
        detail = _tail_stderr(pass1.stderr)
        raise RuntimeError("GIF palette generation failed" + (f": {detail}" if detail else ""))

    check_batch_cancelled()
    pass2 = run_process(
        [
            ffmpeg, "-y", "-v", "error",
            "-i", _ffmpeg_path(video),
            "-i", _ffmpeg_path(palette_path),
            "-lavfi", f"{scale_filter}[x];[x][1:v]paletteuse=dither=bayer:bayer_scale=5:diff_mode=rectangle",
            "-loop", "0",
            _ffmpeg_path(gif_path),
        ],
        capture_output=True,
        text=True,
        timeout=180,
    )
    if pass2.returncode != 0 or not gif_path.is_file() or gif_path.stat().st_size == 0:
        detail = _tail_stderr(pass2.stderr)
        raise RuntimeError("GIF encoding failed" + (f": {detail}" if detail else ""))

    with gif_path.open("rb") as handle:
        magic = handle.read(6)
    if magic not in {b"GIF89a", b"GIF87a"}:
        raise RuntimeError("GIF encoder output is missing a valid GIF header.")
    return gif_path


def convert_video_to_gif(
    video_path: str | os.PathLike[str],
    output_path: str | os.PathLike[str],
    max_bytes: int = 1_000_000,
    original_quality: bool = False,
    ffmpeg_bin: str | os.PathLike[str] | None = None,
) -> GifResult:
    """Convert a video to a two-pass palette GIF, progressively stepping down to fit `max_bytes`."""
    video = Path(video_path)
    output = Path(output_path)
    if not video.is_file():
        raise FileNotFoundError(f"Video file not found: {video}")
    if output.is_symlink():
        raise ValueError(f"Refusing to overwrite symlink target: {output}")
    if output.is_dir():
        raise ValueError(f"Output path is a directory: {output}")
    if max_bytes <= 0:
        raise ValueError("max_bytes must be a positive integer.")

    ffmpeg = _resolve_binary("ffmpeg", ffmpeg_bin)
    ffprobe = _resolve_ffprobe(ffmpeg_bin)
    probe_data = _probe_media(video, ffprobe)
    video_stream = next(
        (
            stream
            for stream in probe_data["streams"]
            if stream.get("codec_type") == "video" and (stream.get("disposition") or {}).get("attached_pic") != 1
        ),
        None,
    )
    if not video_stream or not video_stream.get("width") or not video_stream.get("height"):
        raise ValueError(f"Video file has no decodable video stream: {video.name}")

    source_width = int(video_stream["width"])
    source_fps = (
        _parse_frame_rate(video_stream.get("avg_frame_rate"))
        or _parse_frame_rate(video_stream.get("r_frame_rate"))
        or float(GIF_FPS_LADDER[0])
    )

    if original_quality:
        orig_fps = max(1, min(30, round(source_fps)))
        ladder: list[tuple[int, int | float, float]] = [(GIF_COLOR_LADDER[0], orig_fps, 1.0)]
    else:
        ladder = [(colors, fps, scale) for colors, fps, scale in _build_gif_ladder()]

    output.parent.mkdir(parents=True, exist_ok=True)
    best: tuple[int, Path, int, float, int] | None = None
    chosen: tuple[int, Path, int, float, int] | None = None

    with tempfile.TemporaryDirectory(prefix=".linkget-gif-", dir=output.parent) as work_name:
        work_dir = Path(work_name)
        for attempt_idx, (colors, fps, scale) in enumerate(ladder):
            width = _scaled_width(source_width, scale)
            candidate_path = _encode_gif_two_pass(
                ffmpeg,
                video,
                work_dir,
                width=width,
                fps=fps,
                colors=colors,
                attempt_index=attempt_idx,
            )
            size_bytes = candidate_path.stat().st_size
            entry = (size_bytes, candidate_path, width, fps, colors)
            if best is None or size_bytes < best[0]:
                best = entry
            if original_quality or size_bytes <= max_bytes:
                chosen = entry
                break

        assert best is not None
        final_size, final_tmp, final_width, final_fps, final_colors = chosen or best
        staged = _make_temp_media_path(output.parent, ".linkget-gif-final-", output.suffix or ".gif")
        try:
            shutil.copyfile(final_tmp, staged)
            _atomic_replace_file(staged, output)
            staged = None
        finally:
            if staged is not None:
                staged.unlink(missing_ok=True)

    return GifResult(
        path=output,
        size_bytes=final_size,
        width=final_width,
        fps=final_fps,
        colors=final_colors,
        under_limit=final_size <= max_bytes,
    )
