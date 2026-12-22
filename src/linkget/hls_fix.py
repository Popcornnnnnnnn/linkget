"""Clean-room HLS/DASH fragment reliability helpers, m3u8 parser, and tail-stall watchdog."""
from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
import http.client
import os
from pathlib import Path
import re
import secrets
import shutil
import socket
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

if __package__:
    from . import ownership
    from .fastdl import (
        _abort_response,
        _build_opener,
        _merge_headers,
        _parse_content_length,
        _parse_content_range,
        _shutdown_connection_socket,
        _shutdown_response_socket,
        _validate_http_url,
        redact_text,
        redact_url,
    )
else:
    import ownership
    from fastdl import (
        _abort_response,
        _build_opener,
        _merge_headers,
        _parse_content_length,
        _parse_content_range,
        _shutdown_connection_socket,
        _shutdown_response_socket,
        _validate_http_url,
        redact_text,
        redact_url,
    )

__all__ = [
    "HlsByteRange",
    "HlsCancelledError",
    "HlsError",
    "HlsFetchResult",
    "HlsIncompleteError",
    "HlsKey",
    "HlsPlaylistError",
    "HlsSegment",
    "HlsVariant",
    "M3U8Playlist",
    "build_ytdlp_fragment_args",
    "fetch_hls_segments",
    "parse_m3u8",
    "select_best_variant",
]

_ATTR_PAIR_RE = re.compile(r'([A-Z0-9-]+)=("([^"]*)"|[^,]*)')


class HlsError(RuntimeError):
    """Base error for HLS parsing and segment retrieval."""


class HlsPlaylistError(HlsError):
    """Raised when an m3u8 playlist is malformed or empty."""


class HlsCancelledError(HlsError):
    """Raised when an HLS download is cancelled via cancel_event."""


class HlsIncompleteError(HlsError):
    """Raised when any segment fails after retries; partial merges are refused."""

    def __init__(
        self,
        message: str,
        *,
        expected_count: int,
        fetched_count: int,
        failed_indices: tuple[int, ...] = (),
        tail_stalls: int = 0,
    ):
        super().__init__(message)
        self.expected_count = expected_count
        self.fetched_count = fetched_count
        self.failed_indices = tuple(failed_indices)
        self.tail_stalls = tail_stalls


@dataclass(frozen=True)
class HlsKey:
    method: str
    uri: str | None = None
    iv: str | None = None
    keyformat: str | None = None


@dataclass(frozen=True)
class HlsByteRange:
    length: int
    offset: int | None = None

    @property
    def end(self) -> int | None:
        if self.offset is None:
            return None
        return self.offset + self.length - 1


@dataclass(frozen=True)
class HlsSegment:
    index: int
    uri: str
    duration: float
    title: str = ""
    sequence: int = 0
    byte_range: HlsByteRange | None = None
    key: HlsKey | None = None
    discontinuity: bool = False
    map_uri: str | None = None


@dataclass(frozen=True)
class HlsVariant:
    uri: str
    bandwidth: int | None = None
    average_bandwidth: int | None = None
    resolution: str | None = None
    codecs: str | None = None
    frame_rate: float | None = None
    name: str | None = None


@dataclass(frozen=True)
class M3U8Playlist:
    is_master: bool
    version: int | None = None
    target_duration: float | None = None
    media_sequence: int = 0
    playlist_type: str | None = None
    endlist: bool = False
    segments: list[HlsSegment] = field(default_factory=list)
    variants: list[HlsVariant] = field(default_factory=list)
    init_map_uri: str | None = None
    base_url: str = ""


@dataclass(frozen=True)
class HlsFetchResult:
    playlist: M3U8Playlist
    expected_segments: int
    fetched_segments: int
    segment_paths: list[Path]
    merged_path: Path | None
    proof: ownership.FileProof | None
    total_bytes: int
    retries_used: int
    tail_stall_recoveries: int
    elapsed_seconds: float


def build_ytdlp_fragment_args(
    fragment_threads: int = 8,
    retries: int = 10,
    socket_timeout: int | float = 20,
    *,
    retry_sleep_fragment: str = "exp=1:20",
    abort_on_unavailable_fragments: bool = True,
) -> list[str]:
    """Build hardened yt-dlp CLI arguments for concurrent HLS/DASH fragment reliability."""
    if isinstance(fragment_threads, bool) or not isinstance(fragment_threads, int) or not (1 <= fragment_threads <= 32):
        raise ValueError("fragment_threads must be an integer between 1 and 32.")
    if isinstance(retries, bool) or not isinstance(retries, int) or retries < 0:
        raise ValueError("retries must be an integer >= 0.")
    if isinstance(socket_timeout, bool) or not isinstance(socket_timeout, (int, float)) or socket_timeout <= 0:
        raise ValueError("socket_timeout must be a positive number.")

    timeout_str = (
        str(int(socket_timeout))
        if isinstance(socket_timeout, int) or float(socket_timeout).is_integer()
        else f"{float(socket_timeout):g}"
    )
    args = [
        "--concurrent-fragments",
        str(fragment_threads),
        "--fragment-retries",
        str(retries),
        "--retries",
        str(retries),
        "--socket-timeout",
        timeout_str,
    ]
    if retry_sleep_fragment:
        if (
            not isinstance(retry_sleep_fragment, str)
            or retry_sleep_fragment.startswith("-")
            or any(ch.isspace() or ord(ch) < 32 for ch in retry_sleep_fragment)
        ):
            raise ValueError("retry_sleep_fragment must be a safe non-flag specification without whitespace.")
        args.extend(["--retry-sleep", f"fragment:{retry_sleep_fragment}"])
    if abort_on_unavailable_fragments:
        args.append("--abort-on-unavailable-fragments")
    return args


def _parse_attr_list(raw: str) -> dict[str, str]:
    attrs: dict[str, str] = {}
    for match in _ATTR_PAIR_RE.finditer(raw):
        key = match.group(1).strip().upper()
        quoted = match.group(3)
        value = quoted if quoted is not None else match.group(2).strip()
        attrs[key] = value
    return attrs


def _resolve_uri(uri: str, base_url: str) -> str:
    cleaned = uri.strip()
    if not base_url:
        return cleaned
    return urllib.parse.urljoin(base_url, cleaned)


def _parse_byterange(value: str, previous_end_by_uri: dict[str, int], resolved_uri: str) -> HlsByteRange:
    parts = value.strip().split("@", 1)
    try:
        length = int(parts[0])
        offset = int(parts[1]) if len(parts) == 2 else previous_end_by_uri.get(resolved_uri, 0)
    except ValueError as exc:
        raise HlsPlaylistError(f"Invalid #EXT-X-BYTERANGE value: {value!r}") from exc
    if length <= 0 or offset < 0:
        raise HlsPlaylistError(f"Invalid #EXT-X-BYTERANGE bounds: {value!r}")
    previous_end_by_uri[resolved_uri] = offset + length
    return HlsByteRange(length=length, offset=offset)


def parse_m3u8(content: str, base_url: str = "") -> M3U8Playlist:
    """Parse an HLS master or media m3u8 playlist into structured dataclasses."""
    if not isinstance(content, str) or not content.strip():
        raise HlsPlaylistError("HLS playlist content is empty.")

    text = content.lstrip("\ufeff")
    raw_lines = [line.strip() for line in text.splitlines() if line.strip()]
    if not raw_lines or not raw_lines[0].startswith("#EXTM3U"):
        raise HlsPlaylistError("Invalid m3u8 playlist: missing #EXTM3U header.")

    version: int | None = None
    target_duration: float | None = None
    media_sequence = 0
    playlist_type: str | None = None
    endlist = False
    init_map_uri: str | None = None
    current_map_uri: str | None = None
    current_key: HlsKey | None = None
    pending_inf: tuple[float, str] | None = None
    pending_byterange_raw: str | None = None
    pending_discontinuity = False
    pending_stream_inf: dict[str, str] | None = None

    segments: list[HlsSegment] = []
    variants: list[HlsVariant] = []
    byterange_offsets: dict[str, int] = {}

    for line in raw_lines[1:]:
        if line.startswith("#EXT-X-VERSION:"):
            try:
                version = int(line.split(":", 1)[1].strip())
            except ValueError as exc:
                raise HlsPlaylistError(f"Invalid #EXT-X-VERSION tag: {line!r}") from exc
        elif line.startswith("#EXT-X-TARGETDURATION:"):
            try:
                target_duration = float(line.split(":", 1)[1].strip())
            except ValueError as exc:
                raise HlsPlaylistError(f"Invalid #EXT-X-TARGETDURATION tag: {line!r}") from exc
        elif line.startswith("#EXT-X-MEDIA-SEQUENCE:"):
            try:
                media_sequence = int(line.split(":", 1)[1].strip())
            except ValueError as exc:
                raise HlsPlaylistError(f"Invalid #EXT-X-MEDIA-SEQUENCE tag: {line!r}") from exc
        elif line.startswith("#EXT-X-PLAYLIST-TYPE:"):
            playlist_type = line.split(":", 1)[1].strip().upper()
        elif line == "#EXT-X-ENDLIST":
            endlist = True
        elif line == "#EXT-X-DISCONTINUITY":
            pending_discontinuity = True
        elif line.startswith("#EXT-X-KEY:"):
            attrs = _parse_attr_list(line.split(":", 1)[1])
            method = attrs.get("METHOD", "NONE").upper()
            if method == "NONE":
                current_key = None
            else:
                key_uri = _resolve_uri(attrs["URI"], base_url) if "URI" in attrs else None
                current_key = HlsKey(
                    method=method,
                    uri=key_uri,
                    iv=attrs.get("IV"),
                    keyformat=attrs.get("KEYFORMAT"),
                )
        elif line.startswith("#EXT-X-MAP:"):
            attrs = _parse_attr_list(line.split(":", 1)[1])
            if "URI" in attrs:
                current_map_uri = _resolve_uri(attrs["URI"], base_url)
                if init_map_uri is None:
                    init_map_uri = current_map_uri
        elif line.startswith("#EXT-X-BYTERANGE:"):
            pending_byterange_raw = line.split(":", 1)[1].strip()
        elif line.startswith("#EXTINF:"):
            body = line.split(":", 1)[1]
            dur_str, _, title = body.partition(",")
            try:
                duration = float(dur_str.strip())
            except ValueError as exc:
                raise HlsPlaylistError(f"Invalid #EXTINF duration: {line!r}") from exc
            pending_inf = (duration, title.strip())
        elif line.startswith("#EXT-X-STREAM-INF:"):
            pending_stream_inf = _parse_attr_list(line.split(":", 1)[1])
        elif line.startswith("#"):
            # Ignore other valid comment or optional metadata tags.
            continue
        else:
            resolved = _resolve_uri(line, base_url)
            if pending_stream_inf is not None:
                bw = int(pending_stream_inf["BANDWIDTH"]) if pending_stream_inf.get("BANDWIDTH", "").isdigit() else None
                avg_bw = (
                    int(pending_stream_inf["AVERAGE-BANDWIDTH"])
                    if pending_stream_inf.get("AVERAGE-BANDWIDTH", "").isdigit()
                    else None
                )
                fps: float | None = None
                if "FRAME-RATE" in pending_stream_inf:
                    try:
                        fps = float(pending_stream_inf["FRAME-RATE"])
                    except ValueError:
                        fps = None
                variants.append(
                    HlsVariant(
                        uri=resolved,
                        bandwidth=bw,
                        average_bandwidth=avg_bw,
                        resolution=pending_stream_inf.get("RESOLUTION"),
                        codecs=pending_stream_inf.get("CODECS"),
                        frame_rate=fps,
                        name=pending_stream_inf.get("NAME"),
                    )
                )
                pending_stream_inf = None
            elif pending_inf is not None:
                duration, title = pending_inf
                byte_range = (
                    _parse_byterange(pending_byterange_raw, byterange_offsets, resolved)
                    if pending_byterange_raw is not None
                    else None
                )
                seg_idx = len(segments)
                segments.append(
                    HlsSegment(
                        index=seg_idx,
                        uri=resolved,
                        duration=duration,
                        title=title,
                        sequence=media_sequence + seg_idx,
                        byte_range=byte_range,
                        key=current_key,
                        discontinuity=pending_discontinuity,
                        map_uri=current_map_uri,
                    )
                )
                pending_inf = None
                pending_byterange_raw = None
                pending_discontinuity = False

    is_master = bool(variants) and not segments
    return M3U8Playlist(
        is_master=is_master,
        version=version,
        target_duration=target_duration,
        media_sequence=media_sequence,
        playlist_type=playlist_type,
        endlist=endlist,
        segments=segments,
        variants=variants,
        init_map_uri=init_map_uri,
        base_url=base_url,
    )


def select_best_variant(playlist: M3U8Playlist) -> HlsVariant:
    """Return the highest-bandwidth variant from a master m3u8 playlist."""
    if not playlist.variants:
        raise HlsPlaylistError("Playlist contains no variant streams.")
    return max(
        playlist.variants,
        key=lambda v: (v.bandwidth or 0, v.average_bandwidth or 0),
    )


class _SegmentHandle:
    def __init__(self, index: int, is_tail: bool):
        now = time.monotonic()
        self.index = index
        self.is_tail = is_tail
        self.started_at = now
        self.last_progress_at = now
        self.connection: object | None = None
        self.response: object | None = None
        self.aborted = threading.Event()
        self.abort_reason: str | None = None
        self.lock = threading.Lock()

    def attach_connection(self, conn: object) -> None:
        with self.lock:
            self.connection = conn
            if self.aborted.is_set():
                _shutdown_connection_socket(conn)

    def attach(self, response: object) -> None:
        with self.lock:
            self.response = response
            if self.aborted.is_set():
                _shutdown_response_socket(response)

    def touch(self) -> None:
        with self.lock:
            self.last_progress_at = time.monotonic()

    def abort(self, reason: str) -> None:
        with self.lock:
            if not self.aborted.is_set():
                self.abort_reason = reason
                self.aborted.set()
            conn = self.connection
            resp = self.response
        _shutdown_connection_socket(conn)
        _shutdown_response_socket(resp)


def _fetch_text_with_retries(
    url: str,
    *,
    timeout: float,
    max_retries: int,
    backoff_base: float,
    backoff_max: float,
    headers: Mapping[str, str] | None,
    proxy: str | Mapping[str, str] | None,
    cancel: threading.Event,
) -> str:
    last_error: Exception | None = None
    for attempt in range(max_retries + 1):
        if cancel.is_set():
            raise HlsCancelledError("HLS playlist fetch cancelled.")
        try:
            opener = _build_opener(url, proxy)
            req = urllib.request.Request(
                url,
                headers=_merge_headers(headers, {"Connection": "close"} if attempt > 0 else None),
                method="GET",
            )
            resp = opener.open(req, timeout=timeout)
            try:
                data = resp.read()
                return data.decode("utf-8", errors="replace")
            finally:
                resp.close()
        except urllib.error.HTTPError as exc:
            code = exc.code
            exc.close()
            last_error = exc
            if code in {400, 401, 403, 404, 410}:
                break
        except (urllib.error.URLError, http.client.HTTPException, OSError, TimeoutError) as exc:
            last_error = exc
        if attempt < max_retries and backoff_base > 0:
            delay = min(backoff_max, backoff_base * (2 ** attempt))
            if cancel.wait(delay):
                raise HlsCancelledError("HLS playlist fetch cancelled.")
    detail = redact_text(str(last_error)) if last_error else "unknown error"
    raise HlsPlaylistError(f"Failed to fetch HLS playlist {redact_url(url)}: {detail}") from last_error


def _merge_segments_atomic(
    ordered_paths: Sequence[Path],
    output_path: Path,
    *,
    overwrite: bool,
    register_ownership: bool,
) -> tuple[ownership.FileProof, int]:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    if output_path.exists() and not overwrite:
        raise FileExistsError(f"Output path already exists: {output_path}")

    staging_path = output_path.parent / f".{output_path.name}.{secrets.token_hex(8)}.linkget-hls"
    writer = ownership.Writer(staging_path, register=False)
    total_bytes = 0
    try:
        for seg_path in ordered_paths:
            with seg_path.open("rb") as src:
                while True:
                    buf = src.read(1024 * 1024)
                    if not buf:
                        break
                    writer.write(buf)
                    total_bytes += len(buf)
        if overwrite and output_path.exists():
            sealed = writer.seal()
            os.replace(writer.path, output_path)
            final_id = ownership.identity(os.fstat(writer.fileno()))
            writer.stream.close()
            proof = ownership.FileProof(
                ownership.canonical(output_path),
                final_id,
                sealed.sha256,
                True,
            ).verify()
        else:
            proof = writer.publish(output_path)
            writer.stream.close()
            proof.verify()
        if register_ownership:
            ownership.register_created([proof])
        return proof, total_bytes
    except BaseException:
        try:
            writer.discard()
        finally:
            try:
                writer.stream.close()
            except OSError:
                pass
        raise


def fetch_hls_segments(
    source: str | M3U8Playlist,
    *,
    output_path: str | Path | None = None,
    segments_dir: str | Path | None = None,
    threads: int = 8,
    max_retries: int = 5,
    segment_timeout: float = 15.0,
    tail_timeout: float | None = None,
    tail_threshold: float = 0.95,
    backoff_base: float = 0.25,
    backoff_max: float = 8.0,
    headers: Mapping[str, str] | None = None,
    proxy: str | Mapping[str, str] | None = None,
    cancel_event: threading.Event | None = None,
    progress_callback: Callable[[int, int, int], None] | None = None,
    overwrite: bool = False,
    register_ownership: bool = False,
) -> HlsFetchResult:
    """Download all HLS segments with tail-stall detection, bounded exponential retries,
    and strict completeness verification (refusing partial merges).
    """
    if isinstance(threads, bool) or not isinstance(threads, int) or not (1 <= threads <= 32):
        raise ValueError("threads must be an integer between 1 and 32.")
    if isinstance(max_retries, bool) or not isinstance(max_retries, int) or max_retries < 0:
        raise ValueError("max_retries must be an integer >= 0.")
    if segment_timeout <= 0:
        raise ValueError("segment_timeout must be > 0.")
    if tail_timeout is not None and tail_timeout <= 0:
        raise ValueError("tail_timeout must be > 0.")
    if not (0.0 < tail_threshold <= 1.0):
        raise ValueError("tail_threshold must be in (0.0, 1.0].")

    started_at = time.monotonic()
    cancel = cancel_event or threading.Event()
    if cancel.is_set():
        raise HlsCancelledError("HLS download cancelled before starting.")

    out_path = Path(output_path) if output_path is not None else None
    if out_path is not None:
        if out_path.is_dir():
            raise ValueError(f"Output path is a directory: {out_path}")
        if out_path.is_symlink():
            raise ValueError(f"Refusing to write to symlink output path: {out_path}")
        if os.path.lexists(out_path) and not overwrite:
            raise FileExistsError(f"Output path already exists: {out_path}")

    if isinstance(source, M3U8Playlist):
        playlist = source
    elif isinstance(source, str):
        try:
            source_url = _validate_http_url(source)
        except ValueError as exc:
            raise HlsPlaylistError(str(exc)) from exc
        text = _fetch_text_with_retries(
            source_url,
            timeout=segment_timeout,
            max_retries=max_retries,
            backoff_base=backoff_base,
            backoff_max=backoff_max,
            headers=headers,
            proxy=proxy,
            cancel=cancel,
        )
        playlist = parse_m3u8(text, base_url=source_url)
    else:
        raise TypeError("source must be a playlist URL string or M3U8Playlist.")

    if playlist.is_master:
        best = select_best_variant(playlist)
        try:
            variant_url = _validate_http_url(best.uri)
        except ValueError as exc:
            raise HlsPlaylistError(f"Unsupported HLS variant URI: {redact_url(best.uri)}") from exc
        media_text = _fetch_text_with_retries(
            variant_url,
            timeout=segment_timeout,
            max_retries=max_retries,
            backoff_base=backoff_base,
            backoff_max=backoff_max,
            headers=headers,
            proxy=proxy,
            cancel=cancel,
        )
        playlist = parse_m3u8(media_text, base_url=variant_url)

    expected_count = len(playlist.segments)
    if expected_count == 0:
        raise HlsPlaylistError("HLS playlist contains no media segments.")

    # Reject non-HTTP(S) URIs (e.g. file://) before issuing any network request.
    if playlist.init_map_uri is not None:
        try:
            _validate_http_url(playlist.init_map_uri)
        except ValueError as exc:
            raise HlsPlaylistError(f"Unsupported HLS init map URI: {redact_url(playlist.init_map_uri)}") from exc
    for seg in playlist.segments:
        try:
            _validate_http_url(seg.uri)
        except ValueError as exc:
            raise HlsPlaylistError(f"Unsupported HLS segment URI: {redact_url(seg.uri)}") from exc

    effective_tail_timeout = (
        float(tail_timeout)
        if tail_timeout is not None
        else min(float(segment_timeout), max(3.0, float(segment_timeout) * 0.5))
    )
    tail_start_index = min(expected_count - 1, int(expected_count * tail_threshold))

    owned_temp_dir: Path | None = None
    if segments_dir is not None:
        work_dir = Path(segments_dir)
        work_dir.mkdir(parents=True, exist_ok=True)
    else:
        parent = out_path.parent if out_path is not None else None
        if parent is not None:
            parent.mkdir(parents=True, exist_ok=True)
        owned_temp_dir = Path(tempfile.mkdtemp(prefix=".linkget-hls-segs-", dir=parent))
        work_dir = owned_temp_dir

    state_lock = threading.Lock()
    active_handles: dict[int, _SegmentHandle] = {}
    completed_count = 0
    total_bytes_fetched = 0
    retries_used = 0
    tail_stall_recoveries = 0

    stop_watchdog = threading.Event()

    def is_in_tail_zone(seg_index: int) -> bool:
        if seg_index >= tail_start_index:
            return True
        with state_lock:
            ratio = completed_count / expected_count
        return ratio >= tail_threshold

    def watchdog_loop() -> None:
        interval = min(0.1, max(0.015, min(segment_timeout, effective_tail_timeout) / 4))
        while not stop_watchdog.wait(interval):
            if cancel.is_set():
                with state_lock:
                    handles = list(active_handles.values())
                for h in handles:
                    h.abort("cancelled")
                return
            now = time.monotonic()
            with state_lock:
                ratio = completed_count / expected_count
                handles = list(active_handles.values())
            for h in handles:
                if h.aborted.is_set():
                    continue
                in_tail = h.is_tail or ratio >= tail_threshold
                limit = effective_tail_timeout if in_tail else float(segment_timeout)
                if now - h.last_progress_at >= limit:
                    h.abort("tail_stall" if in_tail else "segment_timeout")

    def download_one(
        seg_index: int,
        uri: str,
        target_path: Path,
        byte_range: HlsByteRange | None,
        *,
        track_progress: bool,
    ) -> tuple[bool, int, str | None]:
        nonlocal completed_count, total_bytes_fetched, retries_used, tail_stall_recoveries
        last_err = "unknown error"
        for attempt in range(max_retries + 1):
            if cancel.is_set():
                return False, 0, "cancelled"
            in_tail = is_in_tail_zone(seg_index) if track_progress else False
            handle = _SegmentHandle(index=seg_index, is_tail=in_tail)
            handle_key = seg_index if track_progress else -1
            with state_lock:
                active_handles[handle_key] = handle

            extra_headers: dict[str, str] = {}
            if attempt > 0 or in_tail:
                extra_headers["Connection"] = "close"
            if byte_range is not None and byte_range.offset is not None and byte_range.end is not None:
                extra_headers["Range"] = f"bytes={byte_range.offset}-{byte_range.end}"

            tmp_part = target_path.with_name(f".{target_path.name}.{secrets.token_hex(4)}.tmp")
            resp = None
            try:
                opener = _build_opener(uri, proxy, on_connection=handle.attach_connection)
                req = urllib.request.Request(uri, headers=_merge_headers(headers, extra_headers), method="GET")
                req_timeout = effective_tail_timeout if in_tail else float(segment_timeout)
                resp = opener.open(req, timeout=req_timeout)
                handle.attach(resp)

                status = getattr(resp, "status", resp.getcode())
                if byte_range is not None:
                    if status != 206:
                        raise HlsError(
                            f"Expected HTTP 206 Partial Content for byte-range segment {seg_index}, got HTTP {status}"
                        )
                    cr_header = resp.headers.get("Content-Range")
                    if cr_header is not None:
                        parsed_cr = _parse_content_range(cr_header)
                        if parsed_cr is None or parsed_cr[0] != byte_range.offset:
                            raise HlsError(
                                f"Content-Range mismatch for byte-range segment {seg_index}: {cr_header!r}"
                            )
                elif status not in (200, 206):
                    raise HlsError(f"Unexpected HTTP {status} for segment {seg_index}")

                expected_len = (
                    byte_range.length
                    if byte_range is not None
                    else _parse_content_length(resp.headers.get("Content-Length"))
                )

                written = 0
                with tmp_part.open("wb") as out:
                    while True:
                        if cancel.is_set():
                            raise HlsCancelledError("HLS segment download cancelled.")
                        if handle.aborted.is_set():
                            raise TimeoutError(
                                f"Segment {seg_index} aborted ({handle.abort_reason}) for {redact_url(uri)}"
                            )
                        chunk = resp.read(64 * 1024)
                        if not chunk:
                            break
                        out.write(chunk)
                        written += len(chunk)
                        handle.touch()

                if handle.aborted.is_set():
                    if cancel.is_set():
                        raise HlsCancelledError("HLS segment download cancelled.")
                    raise TimeoutError(
                        f"Segment {seg_index} aborted ({handle.abort_reason}) for {redact_url(uri)}"
                    )
                if written == 0:
                    raise HlsError(f"Empty segment {seg_index} from {redact_url(uri)}")
                if expected_len is not None and written != expected_len:
                    raise HlsError(
                        f"Truncated segment {seg_index} ({written}/{expected_len} bytes) from {redact_url(uri)}"
                    )

                os.replace(tmp_part, target_path)
                if track_progress:
                    with state_lock:
                        completed_count += 1
                        total_bytes_fetched += written
                        done_now = completed_count
                        bytes_now = total_bytes_fetched
                    if progress_callback:
                        progress_callback(done_now, expected_count, bytes_now)
                return True, written, None
            except HlsCancelledError:
                try:
                    tmp_part.unlink()
                except OSError:
                    pass
                return False, 0, "cancelled"
            except urllib.error.HTTPError as exc:
                code = exc.code
                exc.close()
                last_err = f"HTTP {code} for {redact_url(uri)}"
                try:
                    tmp_part.unlink()
                except OSError:
                    pass
                if code in {400, 401, 403, 404, 410}:
                    return False, 0, last_err
            except (urllib.error.URLError, http.client.HTTPException, OSError, TimeoutError, HlsError) as exc:
                last_err = redact_text(str(exc))
                try:
                    tmp_part.unlink()
                except OSError:
                    pass
                is_timeout = isinstance(exc, (TimeoutError, socket.timeout)) or (
                    isinstance(exc, urllib.error.URLError)
                    and isinstance(exc.reason, (TimeoutError, socket.timeout))
                )
                if handle.abort_reason == "tail_stall" or (in_tail and is_timeout):
                    with state_lock:
                        tail_stall_recoveries += 1
            finally:
                with state_lock:
                    active_handles.pop(handle_key, None)
                _abort_response(resp)

            if attempt < max_retries:
                with state_lock:
                    retries_used += 1
                if backoff_base > 0:
                    delay = min(backoff_max, backoff_base * (2 ** attempt))
                    if cancel.wait(delay):
                        return False, 0, "cancelled"

        return False, 0, last_err

    watchdog = threading.Thread(target=watchdog_loop, name="hls-watchdog", daemon=True)
    watchdog.start()
    succeeded: dict[int, Path] = {}
    failed: dict[int, str] = {}
    init_map_path: Path | None = None

    try:
        if playlist.init_map_uri:
            map_target = work_dir / "init_map.mp4"
            ok, _, err = download_one(-1, playlist.init_map_uri, map_target, None, track_progress=False)
            if not ok:
                if cancel.is_set():
                    raise HlsCancelledError("HLS download cancelled.")
                raise HlsIncompleteError(
                    f"Refusing partial HLS merge: failed to fetch init map ({err})",
                    expected_count=expected_count,
                    fetched_count=0,
                    failed_indices=(),
                    tail_stalls=tail_stall_recoveries,
                )
            init_map_path = map_target

        worker_count = max(1, min(threads, expected_count))
        with ThreadPoolExecutor(max_workers=worker_count, thread_name_prefix="hls-seg") as pool:
            future_map = {}
            for seg in playlist.segments:
                seg_path = work_dir / f"seg_{seg.index:06d}.ts"
                fut = pool.submit(download_one, seg.index, seg.uri, seg_path, seg.byte_range, track_progress=True)
                future_map[fut] = (seg.index, seg_path)
            for fut in as_completed(future_map):
                idx, seg_path = future_map[fut]
                ok, _, err = fut.result()
                if ok:
                    succeeded[idx] = seg_path
                else:
                    failed[idx] = err or "failed"
    finally:
        stop_watchdog.set()
        watchdog.join(timeout=2.0)

    if cancel.is_set():
        if owned_temp_dir is not None:
            shutil.rmtree(owned_temp_dir, ignore_errors=True)
        raise HlsCancelledError("HLS segment download cancelled.")

    # Strict completeness gate: refuse partial merges if ANY segment is missing.
    missing_indices = tuple(
        seg.index
        for seg in playlist.segments
        if seg.index not in succeeded or not succeeded[seg.index].is_file()
    )
    if failed or missing_indices or len(succeeded) != expected_count:
        all_failed = tuple(sorted(set(failed.keys()) | set(missing_indices)))
        if owned_temp_dir is not None:
            shutil.rmtree(owned_temp_dir, ignore_errors=True)
        sample_errors = "; ".join(f"#{i}: {failed.get(i, 'missing')}" for i in all_failed[:5])
        raise HlsIncompleteError(
            f"Refusing partial HLS merge: fetched {len(succeeded)}/{expected_count} segments "
            f"(failed: {list(all_failed)}; {sample_errors})",
            expected_count=expected_count,
            fetched_count=len(succeeded),
            failed_indices=all_failed,
            tail_stalls=tail_stall_recoveries,
        )

    ordered_segment_paths = [succeeded[i] for i in range(expected_count)]
    merged_path: Path | None = None
    proof: ownership.FileProof | None = None
    final_total_bytes = total_bytes_fetched

    if out_path is not None:
        merge_inputs = ([init_map_path] if init_map_path is not None else []) + ordered_segment_paths
        try:
            proof, final_total_bytes = _merge_segments_atomic(
                merge_inputs,
                out_path,
                overwrite=overwrite,
                register_ownership=register_ownership,
            )
            merged_path = proof.path
        finally:
            if owned_temp_dir is not None:
                shutil.rmtree(owned_temp_dir, ignore_errors=True)
        if owned_temp_dir is not None:
            ordered_segment_paths = []
    elif owned_temp_dir is not None:
        # Caller requested segment files without output_path or segments_dir; keep them at owned_temp_dir.
        pass

    elapsed = max(time.monotonic() - started_at, 1e-6)
    return HlsFetchResult(
        playlist=playlist,
        expected_segments=expected_count,
        fetched_segments=expected_count,
        segment_paths=ordered_segment_paths,
        merged_path=merged_path,
        proof=proof,
        total_bytes=final_total_bytes,
        retries_used=retries_used,
        tail_stall_recoveries=tail_stall_recoveries,
        elapsed_seconds=elapsed,
    )
