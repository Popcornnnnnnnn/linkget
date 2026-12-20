"""Clean-room Bilibili XML danmaku parser, ASS renderer, HDR-safe VideoToolbox burn, and read digest (G15)."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
from typing import Any
import unicodedata
import xml.etree.ElementTree as ET

_DOCTYPE_OR_ENTITY_RE = re.compile(r"<!\s*(?:DOCTYPE|ENTITY)\b", re.IGNORECASE)
_HDR_TRANSFERS: frozenset[str] = frozenset({"smpte2084", "arib-std-b67"})
_ASS_FILTER_LINE_RE = re.compile(r"^\s*[A-Z.]{2,}\s+(ass|subtitles)\s+", re.MULTILINE)
_FILTER_ESCAPE_CHARS = ("\\", ":", "'", "[", "]", ",", ";", " ")

__all__ = [
    "DanmakuBurnResult",
    "DanmakuError",
    "DanmakuFilterUnavailableError",
    "DanmakuHdrUnsupportedError",
    "DanmakuItem",
    "DanmakuOptions",
    "burn_danmaku_video",
    "escape_ass_text",
    "escape_ffmpeg_filter_path",
    "format_ass_time",
    "format_danmaku_for_read",
    "parse_bilibili_xml_danmaku",
    "probe_video_stream",
    "render_danmaku_ass",
    "rgb_to_ass_bgr",
    "save_danmaku_ass",
]


class DanmakuError(RuntimeError):
    """Base error for danmaku parsing, rendering, or video burning."""


class DanmakuHdrUnsupportedError(DanmakuError):
    """Raised when an HDR video (PQ/HLG) is passed to SDR danmaku burning."""


class DanmakuFilterUnavailableError(DanmakuError):
    """Raised when ffmpeg is built without libass ('ass'/'subtitles') filters."""


@dataclass(frozen=True)
class DanmakuItem:
    time_sec: float
    mode: int
    font_size: int
    color_rgb: int
    timestamp: int
    text: str
    dmid: str = ""


@dataclass(frozen=True)
class DanmakuOptions:
    area_percent: int = 75
    font_name: str = "PingFang SC"
    opacity: float = 0.82
    width: int = 1920
    height: int = 1080
    scroll_seconds: float = 8.0
    fixed_seconds: float = 4.0

    def __post_init__(self) -> None:
        if isinstance(self.area_percent, bool) or not isinstance(self.area_percent, int):
            raise ValueError("area_percent must be an integer between 10 and 100.")
        if not (10 <= self.area_percent <= 100):
            raise ValueError(f"area_percent must be between 10 and 100, got {self.area_percent}.")
        if not isinstance(self.font_name, str) or not self.font_name.strip():
            raise ValueError("font_name must be a non-empty string.")
        if any(ch in self.font_name for ch in ("\r", "\n", "\x00", ",")):
            raise ValueError("font_name contains unsafe control or delimiter characters.")
        if (
            isinstance(self.opacity, bool)
            or not isinstance(self.opacity, (int, float))
            or not math.isfinite(self.opacity)
            or not (0.0 <= float(self.opacity) <= 1.0)
        ):
            raise ValueError(f"opacity must be between 0.0 and 1.0, got {self.opacity}.")
        for dim_name, dim_val in (("width", self.width), ("height", self.height)):
            if isinstance(dim_val, bool) or not isinstance(dim_val, int) or dim_val < 64:
                raise ValueError(f"{dim_name} must be an integer >= 64, got {dim_val}.")
        for dur_name, dur_val in (
            ("scroll_seconds", self.scroll_seconds),
            ("fixed_seconds", self.fixed_seconds),
        ):
            if (
                isinstance(dur_val, bool)
                or not isinstance(dur_val, (int, float))
                or not math.isfinite(dur_val)
                or dur_val <= 0
            ):
                raise ValueError(f"{dur_name} must be a positive finite number.")


@dataclass(frozen=True)
class DanmakuBurnResult:
    output_path: Path
    encoder: str
    used_videotoolbox: bool
    duration_seconds: float | None
    filesize_bytes: int


def _clean_text(text: str) -> str:
    return "".join(
        ch for ch in text if ch in ("\n", "\t") or (ord(ch) >= 32 and ord(ch) != 127)
    ).strip()


def parse_bilibili_xml_danmaku(xml_text: str) -> list[DanmakuItem]:
    """Parse Bilibili XML danmaku (``<i ><d p="...">text</d></i>``) safely without XXE."""
    if not isinstance(xml_text, str):
        raise ValueError("xml_text must be a string.")
    if _DOCTYPE_OR_ENTITY_RE.search(xml_text):
        raise ValueError("XML DOCTYPE/ENTITY declarations are forbidden for XXE safety.")
    if not xml_text.strip():
        return []

    try:
        root = ET.fromstring(xml_text.lstrip("\ufeff"))
    except ET.ParseError as error:
        raise ValueError(f"Invalid Bilibili danmaku XML: {error}") from None

    items: list[DanmakuItem] = []
    for elem in root.iter("d"):
        raw_p = elem.attrib.get("p")
        if not raw_p:
            continue
        text = _clean_text(elem.text or "")
        if not text:
            continue
        parts = raw_p.split(",")
        if len(parts) < 4:
            continue
        try:
            time_sec = float(parts[0])
            mode = int(parts[1])
            font_size = int(parts[2])
            color_rgb = int(parts[3])
            timestamp = int(parts[4]) if len(parts) > 4 and parts[4].strip() else 0
        except ValueError:
            continue
        if not math.isfinite(time_sec) or time_sec < 0:
            continue
        if font_size <= 0:
            font_size = 25
        color_rgb &= 0xFFFFFF
        dmid = parts[7].strip() if len(parts) > 7 else ""
        items.append(
            DanmakuItem(
                time_sec=time_sec,
                mode=mode,
                font_size=font_size,
                color_rgb=color_rgb,
                timestamp=timestamp,
                text=text,
                dmid=dmid,
            )
        )

    items.sort(key=lambda item: (item.time_sec, item.timestamp, item.dmid, item.text))
    return items


def escape_ass_text(text: str) -> str:
    """Escape ASS override braces, backslashes, and line breaks safely."""
    escaped = text.replace("\\", "\\\\")
    escaped = escaped.replace("{", "\\{").replace("}", "\\}")
    escaped = escaped.replace("\r\n", "\\N").replace("\r", "\\N").replace("\n", "\\N")
    return escaped


def rgb_to_ass_bgr(color_rgb: int) -> str:
    """Convert 24-bit ``0xRRGGBB`` integer to ASS ``&HBBGGRR&`` tag string."""
    val = int(color_rgb) & 0xFFFFFF
    red = (val >> 16) & 0xFF
    green = (val >> 8) & 0xFF
    blue = val & 0xFF
    return f"&H{blue:02X}{green:02X}{red:02X}&"


def format_ass_time(seconds: float) -> str:
    """Format non-negative seconds as ASS ``H:MM:SS.cc`` timestamp."""
    clamped = max(0.0, float(seconds))
    total_cs = int(round(clamped * 100))
    cs = total_cs % 100
    total_sec = total_cs // 100
    sec = total_sec % 60
    total_min = total_sec // 60
    minute = total_min % 60
    hour = total_min // 60
    return f"{hour}:{minute:02d}:{sec:02d}.{cs:02d}"


def _estimate_text_width(text: str, font_px: int) -> float:
    units = 0.0
    for ch in text:
        if ch in ("\r", "\n"):
            continue
        eaw = unicodedata.east_asian_width(ch)
        units += 1.0 if eaw in ("W", "F") else 0.56
    return max(float(font_px), units * font_px)


def render_danmaku_ass(
    items: Sequence[DanmakuItem], options: DanmakuOptions | None = None
) -> str:
    """Render Bilibili danmaku items into an ASS subtitle script with lane anti-overlap."""
    opts = options if options is not None else DanmakuOptions()
    scale = opts.height / 720.0
    base_font_px = max(16, int(round(25 * scale)))
    lane_height = max(20, int(round(base_font_px * 1.25)))
    max_y = max(lane_height, int(opts.height * (opts.area_percent / 100.0)))
    num_lanes = max(1, max_y // lane_height)

    alpha = int(round((1.0 - float(opts.opacity)) * 255))
    primary_colour = f"&H{alpha:02X}FFFFFF"
    outline_colour = f"&H{alpha:02X}000000"
    back_colour = f"&H{min(255, alpha + 40):02X}000000"

    lines = [
        "[Script Info]",
        "ScriptType: v4.00+",
        f"PlayResX: {opts.width}",
        f"PlayResY: {opts.height}",
        "WrapStyle: 2",
        "ScaledBorderAndShadow: yes",
        "",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
        f"Style: Danmaku,{opts.font_name},{base_font_px},{primary_colour},{primary_colour},{outline_colour},{back_colour},0,0,0,0,100,100,0,0,1,1.6,0.5,7,0,0,0,1",
        "",
        "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]

    # Per-lane state:
    # scroll_lanes[i] = (prev_start, prev_end, prev_width, prev_speed) or None
    scroll_lanes: list[tuple[float, float, float, float] | None] = [None] * num_lanes
    top_free_at: list[float] = [0.0] * num_lanes
    bottom_free_at: list[float] = [0.0] * num_lanes

    sorted_items = sorted(
        items, key=lambda item: (item.time_sec, item.timestamp, item.dmid, item.text)
    )

    for item in sorted_items:
        clean = _clean_text(item.text)
        if not clean:
            continue
        item_font_px = max(14, int(round(max(12, min(64, item.font_size)) * scale)))
        escaped_text = escape_ass_text(clean)
        color_tag = (
            f"\\c{rgb_to_ass_bgr(item.color_rgb)}"
            if (item.color_rgb & 0xFFFFFF) != 0xFFFFFF
            else ""
        )
        size_tag = f"\\fs{item_font_px}" if item_font_px != base_font_px else ""

        start = max(0.0, float(item.time_sec))
        if item.mode == 5:
            # Top-fixed danmaku (\an8 top-center).
            end = start + opts.fixed_seconds
            lane = min(
                range(num_lanes),
                key=lambda idx: (0 if start >= top_free_at[idx] else 1, top_free_at[idx], idx),
            )
            top_free_at[lane] = end
            x = opts.width // 2
            y = min(max_y - lane_height, lane * lane_height)
            override = f"{{\\an8\\pos({x},{max(0, y)}){color_tag}{size_tag}}}"
            layer = 1
        elif item.mode == 4:
            # Bottom-fixed danmaku (\an2 bottom-center), bounded strictly within [0, max_y].
            end = start + opts.fixed_seconds
            lane = min(
                range(num_lanes),
                key=lambda idx: (0 if start >= bottom_free_at[idx] else 1, bottom_free_at[idx], idx),
            )
            bottom_free_at[lane] = end
            x = opts.width // 2
            y = max(lane_height, max_y - lane * lane_height)
            override = f"{{\\an2\\pos({x},{y}){color_tag}{size_tag}}}"
            layer = 1
        else:
            # Scrolling danmaku (modes 1, 2, 3 and fallback) using \an7 top-left.
            end = start + opts.scroll_seconds
            text_w = _estimate_text_width(clean, item_font_px)
            distance = opts.width + text_w
            speed = distance / opts.scroll_seconds

            chosen_lane: int | None = None
            best_fallback = (float("inf"), 0)
            for idx in range(num_lanes):
                prev = scroll_lanes[idx]
                if prev is None:
                    chosen_lane = idx
                    break
                p_start, p_end, p_width, p_speed = prev
                entry_clear_time = p_start + (p_width / p_speed)
                catchup_clear_time = p_end - (opts.width / speed)
                required_start = max(entry_clear_time, catchup_clear_time)
                if start >= required_start - 1e-6:
                    chosen_lane = idx
                    break
                if (required_start, idx) < best_fallback:
                    best_fallback = (required_start, idx)

            lane = chosen_lane if chosen_lane is not None else best_fallback[1]
            scroll_lanes[lane] = (start, end, text_w, speed)
            y = min(max_y - lane_height, lane * lane_height)
            x_start = int(opts.width)
            x_end = -int(math.ceil(text_w))
            override = f"{{\\an7\\move({x_start},{max(0, y)},{x_end},{max(0, y)}){color_tag}{size_tag}}}"
            layer = 0

        lines.append(
            f"Dialogue: {layer},{format_ass_time(start)},{format_ass_time(end)},"
            f"Danmaku,,0,0,0,,{override}{escaped_text}"
        )

    return "\n".join(lines) + "\n"


def save_danmaku_ass(
    items: Sequence[DanmakuItem],
    video_path: Path,
    *,
    options: DanmakuOptions | None = None,
    output_path: Path | None = None,
    overwrite: bool = False,
) -> Path:
    """Render danmaku to ASS and write atomically alongside ``video_path``."""
    dest = Path(output_path) if output_path is not None else Path(video_path).with_suffix(".ass")
    if dest.is_dir():
        raise ValueError(f"Output ASS path must not be a directory: {dest}")
    if not overwrite and os.path.lexists(dest):
        raise FileExistsError(f"ASS file already exists: {dest}")
    dest.parent.mkdir(parents=True, exist_ok=True)

    content = render_danmaku_ass(items, options=options).encode("utf-8")
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb",
            dir=dest.parent,
            prefix=f".{dest.stem}.",
            suffix=".ass.tmp",
            delete=False,
        ) as tmp_file:
            tmp_path = Path(tmp_file.name)
            tmp_file.write(content)
            tmp_file.flush()
            os.fsync(tmp_file.fileno())
        os.replace(tmp_path, dest)
        tmp_path = None
    finally:
        if tmp_path is not None:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass
    return dest


def escape_ffmpeg_filter_path(path: Path) -> str:
    """Escape a filesystem path safely for FFmpeg's unquoted ``ass=filename=...`` filter."""
    raw = str(Path(path).resolve())
    if any(ch in raw for ch in ("\x00", "\r", "\n")):
        raise ValueError("ASS filter path must not contain NUL or newline characters.")
    escaped = raw
    for ch in _FILTER_ESCAPE_CHARS:
        escaped = escaped.replace(ch, f"\\{ch}")
    return escaped


def _resolve_binary(name: str, explicit: str | None) -> str:
    if explicit:
        return explicit
    found = shutil.which(name)
    if not found:
        raise DanmakuError(f"Required binary {name!r} was not found in PATH.")
    return found


def probe_video_stream(
    video_path: Path, *, ffprobe_bin: str | None = None, timeout: float = 30.0
) -> dict[str, Any]:
    """Probe primary video stream metadata (color_transfer, dimensions, duration) via ``ffprobe``."""
    ffprobe = _resolve_binary("ffprobe", ffprobe_bin)
    cmd = [
        ffprobe,
        "-v",
        "error",
        "-show_entries",
        "stream=codec_type,color_transfer,color_primaries,color_space,pix_fmt,width,height,duration:format=duration",
        "-of",
        "json",
        "--",
        str(video_path),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    if proc.returncode != 0:
        raise DanmakuError(f"ffprobe failed for {video_path.name}: {proc.stderr.strip()}")
    try:
        data = json.loads(proc.stdout)
    except json.JSONDecodeError as error:
        raise DanmakuError(f"ffprobe returned unreadable JSON: {error}") from None

    video_stream: dict[str, Any] = {}
    for stream in data.get("streams", []):
        if isinstance(stream, dict) and stream.get("codec_type") == "video":
            video_stream = stream
            break

    duration: float | None = None
    for raw_dur in (
        (data.get("format") or {}).get("duration"),
        video_stream.get("duration"),
    ):
        if raw_dur is not None:
            try:
                parsed = float(raw_dur)
                if math.isfinite(parsed) and parsed > 0:
                    duration = parsed
                    break
            except (TypeError, ValueError):
                continue

    return {
        "color_transfer": str(video_stream.get("color_transfer") or "").strip().lower(),
        "color_primaries": str(video_stream.get("color_primaries") or "").strip().lower(),
        "color_space": str(video_stream.get("color_space") or "").strip().lower(),
        "pix_fmt": str(video_stream.get("pix_fmt") or "").strip().lower(),
        "width": video_stream.get("width"),
        "height": video_stream.get("height"),
        "duration": duration,
    }


def _detect_subtitle_filter(ffmpeg_bin: str, *, timeout: float = 15.0) -> str | None:
    proc = subprocess.run(
        [ffmpeg_bin, "-hide_banner", "-filters"],
        capture_output=True,
        text=True,
        timeout=timeout,
    )
    if proc.returncode != 0:
        return None
    matches = _ASS_FILTER_LINE_RE.findall(proc.stdout)
    if "ass" in matches:
        return "ass"
    if "subtitles" in matches:
        return "subtitles"
    return None


def _build_burn_command(
    ffmpeg_bin: str,
    video_path: Path,
    ass_path: Path,
    temp_output: Path,
    *,
    filter_name: str,
    encoder: str,
    fps: int,
) -> list[str]:
    escaped_ass = escape_ffmpeg_filter_path(ass_path)
    filter_expr = f"{filter_name}=filename={escaped_ass}"
    cmd = [
        ffmpeg_bin,
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-i",
        str(Path(video_path).resolve()),
        "-vf",
        filter_expr,
        "-r",
        str(fps),
        "-c:v",
        encoder,
    ]
    if encoder == "h264_videotoolbox":
        cmd.extend(["-q:v", "65"])
    else:
        cmd.extend(["-preset", "medium", "-crf", "20"])
    cmd.extend(
        [
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "copy",
            "-movflags",
            "+faststart",
            "--",
            str(Path(temp_output).resolve()),
        ]
    )
    return cmd


def burn_danmaku_video(
    video_path: Path,
    ass_path: Path,
    output_path: Path,
    *,
    fps: int = 60,
    use_videotoolbox: bool = True,
    ffmpeg_bin: str | None = None,
    ffprobe_bin: str | None = None,
    runner: Callable[[list[str]], subprocess.CompletedProcess[str]] | None = None,
) -> DanmakuBurnResult:
    """Burn ASS danmaku into an SDR video with VideoToolbox->libx264 fallback and atomic swap.

    Detects HDR (``smpte2084`` / ``arib-std-b67``) via ``ffprobe`` first and raises
    ``DanmakuHdrUnsupportedError`` without altering the original or output file.
    """
    if isinstance(fps, bool) or not isinstance(fps, int) or not (1 <= fps <= 240):
        raise ValueError(f"fps must be an integer between 1 and 240, got {fps}.")

    src_video = Path(video_path)
    src_ass = Path(ass_path)
    dest_video = Path(output_path)

    if src_video.is_dir() or not src_video.is_file():
        raise FileNotFoundError(f"Input video file not found: {src_video}")
    if src_ass.is_dir() or not src_ass.is_file():
        raise FileNotFoundError(f"Input ASS file not found: {src_ass}")
    if dest_video.is_dir():
        raise ValueError(f"Output path must not be a directory: {dest_video}")
    if not dest_video.parent.is_dir():
        raise FileNotFoundError(f"Output directory does not exist: {dest_video.parent}")

    probe_info = probe_video_stream(src_video, ffprobe_bin=ffprobe_bin)
    transfer = probe_info.get("color_transfer", "")
    if transfer in _HDR_TRANSFERS:
        raise DanmakuHdrUnsupportedError(
            f"HDR transfer {transfer!r} is not supported for SDR danmaku burn; "
            "original video was kept untouched."
        )
    input_duration = probe_info.get("duration")

    ffmpeg = _resolve_binary("ffmpeg", ffmpeg_bin)
    if runner is None:
        filter_name = _detect_subtitle_filter(ffmpeg)
        if filter_name is None:
            raise DanmakuFilterUnavailableError(
                "Installed ffmpeg does not include libass ('ass'/'subtitles' filter); "
                "install ffmpeg with libass or keep the sidecar .ass file."
            )
    else:
        filter_name = "ass"

    encoders = ["h264_videotoolbox", "libx264"] if use_videotoolbox else ["libx264"]
    suffix = dest_video.suffix or ".mp4"
    tmp_path: Path | None = None

    try:
        with tempfile.NamedTemporaryFile(
            dir=dest_video.parent,
            prefix=f".{dest_video.stem}.",
            suffix=f".tmp{suffix}",
            delete=False,
        ) as handle:
            tmp_path = Path(handle.name)

        last_stderr = ""
        used_encoder: str | None = None
        for encoder in encoders:
            cmd = _build_burn_command(
                ffmpeg,
                src_video,
                src_ass,
                tmp_path,
                filter_name=filter_name,
                encoder=encoder,
                fps=fps,
            )
            if runner is not None:
                proc = runner(cmd)
            else:
                proc = subprocess.run(cmd, capture_output=True, text=True)
            if proc.returncode == 0 and tmp_path.is_file() and tmp_path.stat().st_size > 0:
                used_encoder = encoder
                break
            last_stderr = (proc.stderr or "").strip()

        if used_encoder is None:
            raise DanmakuError(
                f"ffmpeg danmaku burn failed across encoders {encoders}: {last_stderr}"
            )

        out_probe = probe_video_stream(tmp_path, ffprobe_bin=ffprobe_bin)
        out_duration = out_probe.get("duration")
        if out_duration is None or out_duration <= 0:
            raise DanmakuError("Burned video output has no readable duration; original kept.")
        if input_duration is not None and input_duration >= 0.5:
            tolerance = max(1.0, input_duration * 0.2)
            if abs(out_duration - input_duration) > tolerance:
                raise DanmakuError(
                    f"Burned video duration ({out_duration:.2f}s) diverged from input "
                    f"({input_duration:.2f}s); original kept."
                )

        size_bytes = tmp_path.stat().st_size
        os.replace(tmp_path, dest_video)
        tmp_path = None
        return DanmakuBurnResult(
            output_path=dest_video,
            encoder=used_encoder,
            used_videotoolbox=(used_encoder == "h264_videotoolbox"),
            duration_seconds=out_duration,
            filesize_bytes=size_bytes,
        )
    finally:
        if tmp_path is not None:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass


def _mode_label(mode: int) -> str:
    if mode == 5:
        return "top"
    if mode == 4:
        return "bottom"
    return "scroll"


def _format_mmss(seconds: float) -> str:
    total = max(0, int(seconds))
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    if hours:
        return f"{hours:d}:{minutes:02d}:{secs:02d}"
    return f"{minutes:02d}:{secs:02d}"


def format_danmaku_for_read(
    items: Sequence[DanmakuItem], *, max_items: int = 500
) -> dict[str, Any]:
    """Build a structured chronological timeline and Markdown digest for ``linkget read --danmaku``."""
    if isinstance(max_items, bool) or not isinstance(max_items, int) or max_items < 1:
        raise ValueError("max_items must be an integer >= 1.")

    ordered = sorted(
        items, key=lambda item: (item.time_sec, item.timestamp, item.dmid, item.text)
    )
    total_count = len(ordered)
    sliced = ordered[:max_items]
    truncated = total_count > len(sliced)

    timeline: list[dict[str, Any]] = []
    md_lines = [
        f"## Danmaku Timeline ({len(sliced)}/{total_count})",
        "",
    ]
    if truncated:
        md_lines.append(
            f"> Showing first {len(sliced)} of {total_count} danmaku comments in chronological order."
        )
        md_lines.append("")

    for item in sliced:
        label = _format_mmss(item.time_sec)
        clean = " ".join(_clean_text(item.text).split())
        timeline.append(
            {
                "time_sec": round(item.time_sec, 2),
                "timestamp_label": label,
                "mode": _mode_label(item.mode),
                "text": clean,
            }
        )
        md_lines.append(f"- `[{label}]` {clean}")

    if not timeline:
        md_lines.append("_No danmaku comments found._")

    return {
        "total_count": total_count,
        "included_count": len(timeline),
        "truncated": truncated,
        "timeline": timeline,
        "markdown": "\n".join(md_lines) + "\n",
    }
