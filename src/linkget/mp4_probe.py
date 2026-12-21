"""Clean-room pure-Python MP4 box parser, CTTS repair, domain rate pacer, and Iwara ranking (G18)."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
import math
import os
from pathlib import Path
import re
import stat
import struct
import tempfile
import threading
import time
from typing import Any, BinaryIO
from urllib.parse import urlsplit

MAX_BOX_DEPTH = 16
MAX_BOX_COUNT = 10_000
MAX_CTTS_PAYLOAD_BYTES = 16 * 1024 * 1024
DEFAULT_CTTS_MAX_OFFSET_SECONDS = 60.0
DEFAULT_CTTS_FALLBACK_TICKS = 10_000_000
_COPY_CHUNK_BYTES = 65_536

_VIDEO_CODECS: frozenset[str] = frozenset(
    {"avc1", "avc3", "hvc1", "hev1", "av01", "vp09", "vp08", "mp4v", "dvh1", "dvhe"}
)
_AUDIO_CODECS: frozenset[str] = frozenset(
    {"mp4a", "Opus", "opus", "ac-3", "ec-3", "fLaC", "alac", "mp3 ", ".mp3"}
)
_CONTAINER_BOXES: frozenset[bytes] = frozenset({b"moov", b"trak", b"mdia", b"minf", b"stbl"})
_SOURCE_LABELS: frozenset[str] = frozenset({"source", "original", "raw", "orig"})
_RESOLUTION_RE = re.compile(r"(?:^|[^0-9])([0-9]{3,4})p?(?:$|[^0-9])", re.I)

__all__ = [
    "CttsAnomalyReport",
    "CttsFixResult",
    "Mp4FormatError",
    "Mp4ProbeResult",
    "Mp4TrackInfo",
    "RatePacer",
    "detect_mp4_ctts_anomaly",
    "fix_mp4_ctts",
    "partition_iwara_sources",
    "probe_mp4_header",
    "rank_iwara_sources",
]


class Mp4FormatError(ValueError):
    """Raised when an MP4 buffer or file has invalid or truncated box framing."""


@dataclass(frozen=True)
class Mp4TrackInfo:
    codec: str | None
    handler: str | None
    width: int | None
    height: int | None
    duration_seconds: float | None
    timescale: int | None


@dataclass(frozen=True)
class Mp4ProbeResult:
    major_brand: str | None
    compatible_brands: tuple[str, ...]
    duration_seconds: float | None
    width: int | None
    height: int | None
    video_codec: str | None
    audio_codec: str | None
    codecs: tuple[str, ...]
    fast_start: bool
    tracks: tuple[Mp4TrackInfo, ...]

    @property
    def codec(self) -> str | None:
        return self.video_codec or self.audio_codec


@dataclass(frozen=True)
class CttsAnomalyReport:
    has_anomaly: bool
    ctts_count: int
    anomalous_boxes: int
    anomalous_entries: int
    reasons: tuple[str, ...]


@dataclass(frozen=True)
class CttsFixResult:
    path: Path
    modified: bool
    fixed_boxes: int
    fixed_entries: int
    reasons: tuple[str, ...]


def _decode_fourcc(raw: bytes) -> str:
    return raw.decode("latin-1")


def _iter_mem_boxes(
    buf: memoryview,
    start: int,
    end: int,
    counter: list[int],
    *,
    allow_truncated_mdat: bool = False,
) -> list[tuple[bytes, int, int]]:
    boxes: list[tuple[bytes, int, int]] = []
    pos = start
    while pos < end:
        if end - pos < 8:
            raise Mp4FormatError(f"Truncated MP4 box header at byte offset {pos}.")
        size32, box_type = struct.unpack_from(">I4s", buf, pos)
        if size32 == 1:
            if end - pos < 16:
                raise Mp4FormatError(f"Truncated 64-bit MP4 box header at byte offset {pos}.")
            (size64,) = struct.unpack_from(">Q", buf, pos + 8)
            if size64 < 16:
                raise Mp4FormatError(f"Invalid 64-bit MP4 box size {size64} at offset {pos}.")
            header_size = 16
            box_end = pos + size64
        elif size32 == 0:
            header_size = 8
            box_end = end
        elif size32 < 8:
            raise Mp4FormatError(f"Invalid MP4 box size {size32} at offset {pos}.")
        else:
            header_size = 8
            box_end = pos + size32

        counter[0] += 1
        if counter[0] > MAX_BOX_COUNT:
            raise Mp4FormatError(f"MP4 box count exceeded limit ({MAX_BOX_COUNT}).")

        if box_end > end:
            if allow_truncated_mdat and box_type == b"mdat":
                boxes.append((box_type, pos + header_size, end))
                break
            raise Mp4FormatError(
                f"Truncated MP4 box {_decode_fourcc(box_type)!r} at offset {pos}: "
                f"declared end {box_end} exceeds buffer limit {end}."
            )

        boxes.append((box_type, pos + header_size, box_end))
        if box_end <= pos:
            raise Mp4FormatError(f"Non-advancing MP4 box at offset {pos}.")
        pos = box_end
    return boxes


def _parse_ftyp(payload: memoryview) -> tuple[str | None, tuple[str, ...]]:
    if len(payload) < 8:
        raise Mp4FormatError("Truncated ftyp box.")
    major = _decode_fourcc(bytes(payload[0:4]))
    brands: list[str] = []
    for off in range(8, len(payload) - (len(payload) - 8) % 4, 4):
        brand = _decode_fourcc(bytes(payload[off : off + 4]))
        if brand not in brands:
            brands.append(brand)
    return major, tuple(brands)


def _parse_mvhd_or_mdhd(payload: memoryview, box_name: str) -> tuple[int | None, float | None]:
    if len(payload) < 4:
        raise Mp4FormatError(f"Truncated {box_name} box.")
    version = payload[0]
    if version == 0:
        if len(payload) < 20:
            raise Mp4FormatError(f"Truncated {box_name} v0 box.")
        timescale, duration = struct.unpack_from(">II", payload, 12)
    elif version == 1:
        if len(payload) < 32:
            raise Mp4FormatError(f"Truncated {box_name} v1 box.")
        timescale, duration = struct.unpack_from(">IQ", payload, 20)
    else:
        raise Mp4FormatError(f"Unsupported {box_name} version {version}.")

    if timescale == 0:
        return None, None
    return timescale, duration / timescale


def _parse_tkhd(payload: memoryview) -> tuple[int | None, int | None]:
    if len(payload) < 4:
        raise Mp4FormatError("Truncated tkhd box.")
    version = payload[0]
    if version == 0:
        if len(payload) < 84:
            raise Mp4FormatError("Truncated tkhd v0 box.")
        w_fixed, h_fixed = struct.unpack_from(">II", payload, 76)
    elif version == 1:
        if len(payload) < 96:
            raise Mp4FormatError("Truncated tkhd v1 box.")
        w_fixed, h_fixed = struct.unpack_from(">II", payload, 88)
    else:
        raise Mp4FormatError(f"Unsupported tkhd version {version}.")

    width = w_fixed >> 16 if w_fixed else None
    height = h_fixed >> 16 if h_fixed else None
    return (width if width and width > 0 else None), (height if height and height > 0 else None)


def _parse_hdlr(payload: memoryview) -> str | None:
    if len(payload) < 12:
        raise Mp4FormatError("Truncated hdlr box.")
    return _decode_fourcc(bytes(payload[8:12]))


def _parse_stsd(
    payload: memoryview, counter: list[int]
) -> tuple[str | None, int | None, int | None]:
    if len(payload) < 8:
        raise Mp4FormatError("Truncated stsd box.")
    (entry_count,) = struct.unpack_from(">I", payload, 4)
    if entry_count == 0:
        return None, None, None

    entries = _iter_mem_boxes(payload, 8, len(payload), counter)
    if not entries:
        return None, None, None

    entry_type, entry_start, entry_end = entries[0]
    codec = _decode_fourcc(entry_type)
    entry_payload = payload[entry_start:entry_end]
    width: int | None = None
    height: int | None = None
    if codec in _VIDEO_CODECS and len(entry_payload) >= 28:
        raw_w, raw_h = struct.unpack_from(">HH", entry_payload, 24)
        if raw_w > 0 and raw_h > 0:
            width, height = raw_w, raw_h
    return codec, width, height


def _parse_trak(
    buf: memoryview, start: int, end: int, counter: list[int], depth: int
) -> Mp4TrackInfo:
    if depth > MAX_BOX_DEPTH:
        raise Mp4FormatError("MP4 box nesting depth exceeded.")

    tkhd_w: int | None = None
    tkhd_h: int | None = None
    stsd_w: int | None = None
    stsd_h: int | None = None
    handler: str | None = None
    codec: str | None = None
    timescale: int | None = None
    duration: float | None = None

    for box_type, p_start, p_end in _iter_mem_boxes(buf, start, end, counter):
        if box_type == b"tkhd":
            tkhd_w, tkhd_h = _parse_tkhd(buf[p_start:p_end])
        elif box_type == b"mdia":
            if depth + 1 > MAX_BOX_DEPTH:
                raise Mp4FormatError("MP4 box nesting depth exceeded.")
            for m_type, mp_start, mp_end in _iter_mem_boxes(buf, p_start, p_end, counter):
                if m_type == b"mdhd":
                    timescale, duration = _parse_mvhd_or_mdhd(buf[mp_start:mp_end], "mdhd")
                elif m_type == b"hdlr":
                    handler = _parse_hdlr(buf[mp_start:mp_end])
                elif m_type == b"minf":
                    for i_type, ip_start, ip_end in _iter_mem_boxes(buf, mp_start, mp_end, counter):
                        if i_type == b"stbl":
                            for s_type, sp_start, sp_end in _iter_mem_boxes(buf, ip_start, ip_end, counter):
                                if s_type == b"stsd":
                                    codec, stsd_w, stsd_h = _parse_stsd(buf[sp_start:sp_end], counter)

    return Mp4TrackInfo(
        codec=codec,
        handler=handler,
        width=tkhd_w or stsd_w,
        height=tkhd_h or stsd_h,
        duration_seconds=duration,
        timescale=timescale,
    )


def probe_mp4_header(data: bytes | bytearray | memoryview) -> Mp4ProbeResult:
    """Parse MP4 ISO BMFF header boxes (``ftyp``/``moov``/``mvhd``/``trak``/``mdhd``/``tkhd``/``stsd``).

    Supports complete MP4 buffers as well as header-prefix slices of fast-start
    MP4 files where ``moov`` precedes a truncated ``mdat``. Raises
    ``Mp4FormatError`` on empty, non-MP4, malformed, or truncated ``moov`` inputs.
    """
    if not isinstance(data, (bytes, bytearray, memoryview)):
        raise Mp4FormatError("MP4 header data must be bytes-like.")
    buf = memoryview(data)
    if len(buf) < 8:
        raise Mp4FormatError("MP4 data is too short to contain a valid box header.")

    counter = [0]
    top_boxes = _iter_mem_boxes(buf, 0, len(buf), counter, allow_truncated_mdat=True)

    major_brand: str | None = None
    compatible_brands: tuple[str, ...] = ()
    mvhd_duration: float | None = None
    tracks: list[Mp4TrackInfo] = []
    seen_ftyp = False
    seen_moov = False
    seen_mdat_before_moov = False

    for box_type, p_start, p_end in top_boxes:
        if box_type == b"ftyp":
            seen_ftyp = True
            major_brand, compatible_brands = _parse_ftyp(buf[p_start:p_end])
        elif box_type == b"mdat":
            if not seen_moov:
                seen_mdat_before_moov = True
        elif box_type == b"moov":
            seen_moov = True
            for child_type, cp_start, cp_end in _iter_mem_boxes(buf, p_start, p_end, counter):
                if child_type == b"mvhd":
                    _, mvhd_duration = _parse_mvhd_or_mdhd(buf[cp_start:cp_end], "mvhd")
                elif child_type == b"trak":
                    tracks.append(_parse_trak(buf, cp_start, cp_end, counter, depth=2))

    if not seen_ftyp and not seen_moov:
        raise Mp4FormatError("Data does not contain valid MP4 ftyp or moov boxes.")
    if not seen_moov:
        raise Mp4FormatError("MP4 header data does not contain a complete moov box.")

    video_codec: str | None = None
    audio_codec: str | None = None
    width: int | None = None
    height: int | None = None
    codecs: list[str] = []
    track_durations: list[float] = []

    for track in tracks:
        if track.duration_seconds is not None:
            track_durations.append(track.duration_seconds)
        if track.codec and track.codec not in codecs:
            codecs.append(track.codec)
        is_video = track.handler == "vide" or (track.codec in _VIDEO_CODECS)
        is_audio = track.handler == "soun" or (track.codec in _AUDIO_CODECS)
        if is_video:
            if video_codec is None and track.codec:
                video_codec = track.codec
            if width is None and track.width is not None:
                width = track.width
            if height is None and track.height is not None:
                height = track.height
        elif is_audio and audio_codec is None and track.codec:
            audio_codec = track.codec

    if width is None or height is None:
        for track in tracks:
            if track.width is not None and track.height is not None:
                width = width or track.width
                height = height or track.height
                break

    duration = mvhd_duration
    if duration is None and track_durations:
        duration = max(track_durations)

    return Mp4ProbeResult(
        major_brand=major_brand,
        compatible_brands=compatible_brands,
        duration_seconds=duration,
        width=width,
        height=height,
        video_codec=video_codec,
        audio_codec=audio_codec,
        codecs=tuple(codecs),
        fast_start=not seen_mdat_before_moov,
        tracks=tuple(tracks),
    )


@dataclass(frozen=True)
class _CttsLocation:
    payload_offset: int
    payload_size: int
    timescale: int | None


def _iter_file_boxes(
    fp: BinaryIO, start: int, end: int, counter: list[int]
) -> list[tuple[bytes, int, int]]:
    boxes: list[tuple[bytes, int, int]] = []
    pos = start
    while pos < end:
        if end - pos < 8:
            raise Mp4FormatError(f"Truncated MP4 box header at file offset {pos}.")
        fp.seek(pos)
        header = fp.read(8)
        if len(header) < 8:
            raise Mp4FormatError(f"Unexpected EOF reading MP4 box header at offset {pos}.")
        size32, box_type = struct.unpack(">I4s", header)
        if size32 == 1:
            if end - pos < 16:
                raise Mp4FormatError(f"Truncated 64-bit MP4 box header at offset {pos}.")
            ext = fp.read(8)
            if len(ext) < 8:
                raise Mp4FormatError(f"Unexpected EOF reading 64-bit size at offset {pos}.")
            (size64,) = struct.unpack(">Q", ext)
            if size64 < 16:
                raise Mp4FormatError(f"Invalid 64-bit MP4 box size {size64} at offset {pos}.")
            header_size = 16
            box_end = pos + size64
        elif size32 == 0:
            header_size = 8
            box_end = end
        elif size32 < 8:
            raise Mp4FormatError(f"Invalid MP4 box size {size32} at offset {pos}.")
        else:
            header_size = 8
            box_end = pos + size32

        counter[0] += 1
        if counter[0] > MAX_BOX_COUNT:
            raise Mp4FormatError(f"MP4 box count exceeded limit ({MAX_BOX_COUNT}).")
        if box_end > end:
            raise Mp4FormatError(
                f"Truncated MP4 box {_decode_fourcc(box_type)!r} at offset {pos}."
            )
        boxes.append((box_type, pos + header_size, box_end))
        pos = box_end
    return boxes


def _collect_ctts_locations(fp: BinaryIO, file_size: int) -> list[_CttsLocation]:
    counter = [0]
    locations: list[_CttsLocation] = []
    seen_mp4 = False

    for box_type, p_start, p_end in _iter_file_boxes(fp, 0, file_size, counter):
        if box_type in {b"ftyp", b"moov"}:
            seen_mp4 = True
        if box_type != b"moov":
            continue
        for m_type, mp_start, mp_end in _iter_file_boxes(fp, p_start, p_end, counter):
            if m_type != b"trak":
                continue
            track_timescale: int | None = None
            track_ctts: list[tuple[int, int]] = []
            for t_type, tp_start, tp_end in _iter_file_boxes(fp, mp_start, mp_end, counter):
                if t_type != b"mdia":
                    continue
                for md_type, mdp_start, mdp_end in _iter_file_boxes(fp, tp_start, tp_end, counter):
                    if md_type == b"mdhd":
                        fp.seek(mdp_start)
                        mdhd_bytes = fp.read(min(32, mdp_end - mdp_start))
                        track_timescale, _ = _parse_mvhd_or_mdhd(memoryview(mdhd_bytes), "mdhd")
                    elif md_type == b"minf":
                        for i_type, ip_start, ip_end in _iter_file_boxes(fp, mdp_start, mdp_end, counter):
                            if i_type != b"stbl":
                                continue
                            for s_type, sp_start, sp_end in _iter_file_boxes(fp, ip_start, ip_end, counter):
                                if s_type == b"ctts":
                                    track_ctts.append((sp_start, sp_end - sp_start))
            for off, size in track_ctts:
                locations.append(_CttsLocation(off, size, track_timescale))

    if not seen_mp4:
        raise Mp4FormatError("File does not appear to be a valid MP4 container.")
    return locations


def _ctts_threshold(timescale: int | None, max_offset_seconds: float) -> int:
    if timescale is not None and timescale > 0:
        return max(1, int(timescale * max_offset_seconds))
    return DEFAULT_CTTS_FALLBACK_TICKS


def _analyze_ctts_payload(
    payload: bytes, timescale: int | None, max_offset_seconds: float
) -> tuple[bytes | None, int, list[str]]:
    """Inspect one ``ctts`` payload and build an in-place same-size repaired payload if anomalous."""
    if len(payload) < 8:
        return None, 1, ["truncated_ctts"]

    version = payload[0]
    (entry_count,) = struct.unpack_from(">I", payload, 4)
    if entry_count > (len(payload) - 8) // 8:
        return None, 1, ["truncated_ctts"]
    if version not in {0, 1}:
        return None, 1, ["unsupported_ctts_version"]

    threshold = _ctts_threshold(timescale, max_offset_seconds)
    reasons: list[str] = []
    has_v0_neg_wrap = False
    anomalous_entries = 0

    if version == 0:
        offsets = [
            struct.unpack_from(">I", payload, 8 + i * 8 + 4)[0]
            for i in range(entry_count)
        ]
        for off in offsets:
            if off >= 0x80000000:
                has_v0_neg_wrap = True
                anomalous_entries += 1
            elif off > threshold:
                anomalous_entries += 1

        if anomalous_entries == 0:
            return None, 0, []

        patched = bytearray(payload)
        if has_v0_neg_wrap:
            reasons.append("version0_negative_wrap")
            # Upgrade ctts version 0 -> 1 so signed negative offsets are valid ISO BMFF.
            patched[0] = 1
            for i, off in enumerate(offsets):
                signed = off - 0x100000000 if off >= 0x80000000 else off
                if abs(signed) > threshold:
                    if "excessive_offset" not in reasons:
                        reasons.append("excessive_offset")
                    struct.pack_into(">i", patched, 8 + i * 8 + 4, 0)
        else:
            reasons.append("excessive_offset")
            for i, off in enumerate(offsets):
                if off > threshold:
                    struct.pack_into(">I", patched, 8 + i * 8 + 4, 0)
        return bytes(patched), anomalous_entries, reasons

    # version == 1 (signed int32 offsets)
    patched_v1 = bytearray(payload)
    for i in range(entry_count):
        (signed_off,) = struct.unpack_from(">i", payload, 8 + i * 8 + 4)
        if abs(signed_off) > threshold:
            anomalous_entries += 1
            if "excessive_offset" not in reasons:
                reasons.append("excessive_offset")
            struct.pack_into(">i", patched_v1, 8 + i * 8 + 4, 0)

    if anomalous_entries == 0:
        return None, 0, []
    return bytes(patched_v1), anomalous_entries, reasons


def _validate_max_offset_seconds(value: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0:
        raise ValueError("max_offset_seconds must be a finite positive number.")
    return float(value)


def detect_mp4_ctts_anomaly(
    path: Path, *, max_offset_seconds: float = DEFAULT_CTTS_MAX_OFFSET_SECONDS
) -> CttsAnomalyReport:
    """Inspect an MP4 file for malformed ``ctts`` composition time offsets."""
    threshold_sec = _validate_max_offset_seconds(max_offset_seconds)
    file_path = Path(path)
    if file_path.is_dir():
        raise ValueError(f"Expected an MP4 file path, got directory: {file_path}")
    if not file_path.exists():
        raise FileNotFoundError(f"MP4 file does not exist: {file_path}")

    file_size = file_path.stat().st_size
    if file_size < 8:
        raise Mp4FormatError("MP4 file is too small to contain valid boxes.")

    anomalous_boxes = 0
    anomalous_entries = 0
    reasons: list[str] = []

    with file_path.open("rb") as fp:
        locations = _collect_ctts_locations(fp, file_size)
        for loc in locations:
            if loc.payload_size > MAX_CTTS_PAYLOAD_BYTES:
                raise Mp4FormatError(
                    f"ctts box payload ({loc.payload_size} bytes) exceeds safety limit."
                )
            fp.seek(loc.payload_offset)
            payload = fp.read(loc.payload_size)
            _, bad_count, box_reasons = _analyze_ctts_payload(
                payload, loc.timescale, threshold_sec
            )
            if bad_count > 0:
                anomalous_boxes += 1
                anomalous_entries += bad_count
                for reason in box_reasons:
                    if reason not in reasons:
                        reasons.append(reason)

    return CttsAnomalyReport(
        has_anomaly=anomalous_boxes > 0,
        ctts_count=len(locations),
        anomalous_boxes=anomalous_boxes,
        anomalous_entries=anomalous_entries,
        reasons=tuple(reasons),
    )


def _write_patched_atomic(
    src_path: Path,
    dest_path: Path,
    patches: list[tuple[int, bytes]],
    expected_size: int,
    *,
    verify_max_offset_seconds: float | None = None,
) -> None:
    sorted_patches = sorted(patches, key=lambda item: item[0])
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb",
            dir=dest_path.parent,
            prefix=f".{dest_path.stem}.",
            suffix=f"{dest_path.suffix}.tmp",
            delete=False,
        ) as tmp_file:
            tmp_path = Path(tmp_file.name)
            with src_path.open("rb") as src_file:
                cursor = 0
                for patch_offset, patch_bytes in sorted_patches:
                    remaining = patch_offset - cursor
                    while remaining > 0:
                        chunk = src_file.read(min(_COPY_CHUNK_BYTES, remaining))
                        if not chunk:
                            raise Mp4FormatError("Unexpected EOF while copying MP4 data.")
                        tmp_file.write(chunk)
                        cursor += len(chunk)
                        remaining -= len(chunk)
                    src_file.seek(patch_offset + len(patch_bytes))
                    tmp_file.write(patch_bytes)
                    cursor = patch_offset + len(patch_bytes)

                while True:
                    chunk = src_file.read(_COPY_CHUNK_BYTES)
                    if not chunk:
                        break
                    tmp_file.write(chunk)
                    cursor += len(chunk)

            tmp_file.flush()
            os.fsync(tmp_file.fileno())

        if tmp_path.stat().st_size != expected_size:
            raise Mp4FormatError("Patched MP4 output size mismatch; original kept.")
        if verify_max_offset_seconds is not None:
            post_report = detect_mp4_ctts_anomaly(
                tmp_path, max_offset_seconds=verify_max_offset_seconds
            )
            if post_report.has_anomaly:
                raise Mp4FormatError(
                    "Patched MP4 still reported CTTS anomalies after repair; original kept."
                )
        os.chmod(tmp_path, stat.S_IMODE(src_path.stat().st_mode))
        os.replace(tmp_path, dest_path)
        tmp_path = None
    finally:
        if tmp_path is not None:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass


def fix_mp4_ctts(
    path: Path,
    *,
    output_path: Path | None = None,
    max_offset_seconds: float = DEFAULT_CTTS_MAX_OFFSET_SECONDS,
) -> CttsFixResult:
    """Repair malformed ``ctts`` composition time offsets using an atomic temp-file swap.

    Preserves exact box byte sizes so ``stco``/``co64`` chunk offsets stay valid.
    Never modifies the original file in place when errors occur or when no anomaly
    is detected.
    """
    threshold_sec = _validate_max_offset_seconds(max_offset_seconds)
    src_path = Path(path)
    if src_path.is_dir():
        raise ValueError(f"Expected an MP4 file path, got directory: {src_path}")
    if not src_path.exists():
        raise FileNotFoundError(f"MP4 file does not exist: {src_path}")

    dest_path = Path(output_path) if output_path is not None else src_path
    if dest_path.is_dir():
        raise ValueError(f"Destination path must not be a directory: {dest_path}")
    if not dest_path.parent.is_dir():
        raise FileNotFoundError(f"Destination directory does not exist: {dest_path.parent}")

    file_size = src_path.stat().st_size
    if file_size < 8:
        raise Mp4FormatError("MP4 file is too small to contain valid boxes.")

    patches: list[tuple[int, bytes]] = []
    fixed_entries = 0
    reasons: list[str] = []

    with src_path.open("rb") as fp:
        locations = _collect_ctts_locations(fp, file_size)
        for loc in locations:
            if loc.payload_size > MAX_CTTS_PAYLOAD_BYTES:
                raise Mp4FormatError(
                    f"ctts box payload ({loc.payload_size} bytes) exceeds safety limit."
                )
            fp.seek(loc.payload_offset)
            payload = fp.read(loc.payload_size)
            patched, bad_count, box_reasons = _analyze_ctts_payload(
                payload, loc.timescale, threshold_sec
            )
            if bad_count > 0:
                if patched is None:
                    raise Mp4FormatError(
                        f"Malformed ctts box ({', '.join(box_reasons)}) cannot be repaired safely."
                    )
                if len(patched) != loc.payload_size:
                    raise Mp4FormatError("Repaired ctts payload changed size; aborting.")
                patches.append((loc.payload_offset, patched))
                fixed_entries += bad_count
                for reason in box_reasons:
                    if reason not in reasons:
                        reasons.append(reason)

    if not patches:
        if output_path is not None and dest_path.resolve() != src_path.resolve():
            _write_patched_atomic(src_path, dest_path, [], file_size)
        return CttsFixResult(
            path=dest_path,
            modified=False,
            fixed_boxes=0,
            fixed_entries=0,
            reasons=(),
        )

    _write_patched_atomic(
        src_path,
        dest_path,
        patches,
        file_size,
        verify_max_offset_seconds=threshold_sec,
    )
    return CttsFixResult(
        path=dest_path,
        modified=True,
        fixed_boxes=len(patches),
        fixed_entries=fixed_entries,
        reasons=tuple(reasons),
    )


class RatePacer:
    """Thread-safe per-domain request pacer using lock-free sleep reservations."""

    def __init__(
        self,
        min_interval_seconds: float = 1.0,
        *,
        clock: Callable[[], float] = time.monotonic,
        sleeper: Callable[[float], None] = time.sleep,
    ) -> None:
        if (
            isinstance(min_interval_seconds, bool)
            or not isinstance(min_interval_seconds, (int, float))
            or not math.isfinite(min_interval_seconds)
            or min_interval_seconds < 0
        ):
            raise ValueError("min_interval_seconds must be a finite non-negative number.")
        self.min_interval_seconds = float(min_interval_seconds)
        self._clock = clock
        self._sleep = sleeper
        self._lock = threading.Lock()
        self._next_allowed: dict[str, float] = {}

    @staticmethod
    def _normalize_domain(domain: str) -> str:
        if not isinstance(domain, str) or not domain.strip():
            raise ValueError("domain must be a non-empty string.")
        raw = domain.strip()
        if "://" in raw:
            host = (urlsplit(raw).hostname or "").strip().lower()
            if not host:
                raise ValueError(f"Could not extract hostname from {domain!r}.")
            return host
        return raw.lower()

    def wait(self, domain: str) -> float:
        """Wait until the next request slot for ``domain`` and return seconds waited."""
        key = self._normalize_domain(domain)
        with self._lock:
            now = self._clock()
            next_slot = self._next_allowed.get(key, now)
            scheduled = max(now, next_slot)
            self._next_allowed[key] = scheduled + self.min_interval_seconds
            delay = scheduled - now
        if delay > 0:
            self._sleep(delay)
        return delay

    def next_delay(self, domain: str) -> float:
        """Return seconds until ``domain`` is next eligible without reserving a slot."""
        key = self._normalize_domain(domain)
        with self._lock:
            now = self._clock()
            next_slot = self._next_allowed.get(key, now)
            return max(0.0, next_slot - now)

    def reset(self, domain: str | None = None) -> None:
        """Clear pacing state for one domain or all domains."""
        with self._lock:
            if domain is None:
                self._next_allowed.clear()
            else:
                key = self._normalize_domain(domain)
                self._next_allowed.pop(key, None)


def _extract_iwara_url(entry: Mapping[str, Any]) -> str:
    src = entry.get("src")
    if isinstance(src, Mapping):
        for key in ("download", "view", "url"):
            val = src.get(key)
            if isinstance(val, str) and val.strip():
                return val.strip()
    elif isinstance(src, str) and src.strip():
        return src.strip()
    for key in ("url", "download", "view"):
        val = entry.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    return ""


def _classify_iwara_entry(entry: Mapping[str, Any]) -> tuple[bool, bool, int | None]:
    """Return ``(is_preview, is_source, height)`` for one Iwara source entry."""
    label_parts: list[str] = []
    for key in ("name", "label", "quality", "id"):
        val = entry.get(key)
        if isinstance(val, str) and val.strip():
            label_parts.append(val.strip().lower())
    label = " ".join(label_parts)
    entry_type = str(entry.get("type") or "").strip().lower()
    url_lower = _extract_iwara_url(entry).lower()
    url_path = urlsplit(url_lower).path

    is_preview = (
        entry.get("is_preview") is True
        or entry.get("preview") is True
        or entry_type == "preview"
        or "preview" in label
        or "/preview" in url_path
        or "preview." in url_path
        or "_preview" in url_path
    )

    tokens = {tok for tok in re.split(r"[^a-z0-9]+", label) if tok}
    is_source = (not is_preview) and bool(tokens & _SOURCE_LABELS)

    height: int | None = None
    raw_height = entry.get("height")
    if isinstance(raw_height, int) and not isinstance(raw_height, bool) and raw_height > 0:
        height = raw_height
    elif not is_source:
        match = _RESOLUTION_RE.search(label)
        if match is not None:
            parsed_h = int(match.group(1))
            if parsed_h > 0:
                height = parsed_h

    return is_preview, is_source, height


def partition_iwara_sources(
    entries: Sequence[Mapping[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Split Iwara source entries into ``(full_sources, preview_sources)``."""
    full_sources: list[dict[str, Any]] = []
    preview_sources: list[dict[str, Any]] = []
    for entry in entries:
        if not isinstance(entry, Mapping):
            raise ValueError("Each Iwara source entry must be a mapping.")
        is_preview, _, _ = _classify_iwara_entry(entry)
        copied = dict(entry)
        if is_preview:
            preview_sources.append(copied)
        else:
            full_sources.append(copied)
    return full_sources, preview_sources


def _parse_iwara_preference(preference: str) -> tuple[str, int | None]:
    if not isinstance(preference, str) or not preference.strip():
        raise ValueError("preference must be 'best', 'source', or a positive resolution like '540p'.")
    norm = preference.strip().lower()
    if norm in {"best", "source", "original"}:
        return "best", None
    match = re.fullmatch(r"([0-9]{3,4})p?", norm)
    if match is not None:
        return "numeric", int(match.group(1))
    raise ValueError(f"Unsupported Iwara quality preference: {preference!r}.")


def rank_iwara_sources(
    entries: Sequence[Mapping[str, Any]],
    *,
    preference: str = "best",
    include_previews: bool = False,
) -> list[dict[str, Any]]:
    """Rank Iwara video sources, separating original/full streams from preview clips.

    - ``preference="best"`` (or ``"source"``): prefers original/source quality first,
      then full numeric resolutions in descending height order.
    - Numeric preferences (e.g. ``"540"``, ``"540p"``, ``"720p"``): prefer full
      numeric resolutions at or below the requested height (highest first), then
      smallest higher full resolution, then original/source — always skipping
      preview clips when any full video exists.
    - When only preview clips exist, returns ranked previews as a fallback.
    """
    mode, target_height = _parse_iwara_preference(preference)
    full_sources, preview_sources = partition_iwara_sources(entries)

    def _sort_best(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        indexed = list(enumerate(items))

        def key_fn(pair: tuple[int, dict[str, Any]]) -> tuple[int, int, int]:
            idx, item = pair
            _, is_source, height = _classify_iwara_entry(item)
            return (0 if is_source else 1, -(height or 0), idx)

        return [item for _, item in sorted(indexed, key=key_fn)]

    def _sort_numeric(items: list[dict[str, Any]], cap: int) -> list[dict[str, Any]]:
        indexed = list(enumerate(items))

        def key_fn(pair: tuple[int, dict[str, Any]]) -> tuple[int, int, int]:
            idx, item = pair
            _, is_source, height = _classify_iwara_entry(item)
            if not is_source and height is not None:
                if height <= cap:
                    # Tier 0: full numeric <= cap, highest first (exact match wins).
                    return (0, -height, idx)
                # Tier 1: full numeric > cap, closest above cap first.
                return (1, height, idx)
            if is_source:
                # Tier 2: original/source fallback when numeric preference was requested.
                return (2, 0, idx)
            return (3, 0, idx)

        return [item for _, item in sorted(indexed, key=key_fn)]

    if full_sources:
        ranked_full = (
            _sort_best(full_sources)
            if mode == "best"
            else _sort_numeric(full_sources, target_height or 0)
        )
        if include_previews and preview_sources:
            return ranked_full + _sort_best(preview_sources)
        return ranked_full

    # Fallback: only previews exist.
    return _sort_best(preview_sources)
