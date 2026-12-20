"""Clean-room multi-connection HTTP Range segmented downloader with work-stealing,
slow-connection watchdog, durable resume metadata, and FileProof finalization.
"""
from __future__ import annotations

from collections import deque
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import secrets
import socket
import stat
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

if __package__:
    from . import ownership
else:
    import ownership

__all__ = [
    "DEFAULT_CHUNK_SIZE",
    "DEFAULT_CONNECTIONS",
    "MAX_CONNECTIONS",
    "MIN_CONNECTIONS",
    "DownloadCancelledError",
    "DownloadOptions",
    "DownloadResult",
    "FastDownloadError",
    "FastDownloader",
    "ResumeMismatchError",
    "download_file",
    "redact_text",
    "redact_url",
]

MIN_CONNECTIONS = 1
MAX_CONNECTIONS = 32
DEFAULT_CONNECTIONS = 8
DEFAULT_CHUNK_SIZE = 64 * 1024
_SIDECAR_SCHEMA = 1
_FULL_DIGEST_LIMIT = 16 * 1024 * 1024
_SAMPLE_WINDOW = 64 * 1024
_DEFAULT_USER_AGENT = "linkget-fastdl/1.0"

_SENSITIVE_EXACT_KEYS = frozenset({
    "e",
    "h",
    "k",
    "t",
    "st",
    "sk",
    "sig",
    "sign",
    "signature",
    "key",
    "auth",
    "token",
    "secret",
    "pass",
    "passwd",
    "password",
    "pwd",
    "cookie",
    "sid",
    "mid",
    "uid",
    "oi",
    "trid",
    "upsig",
    "uipk",
    "mkey",
    "deadline",
    "expires",
    "exp",
    "policy",
    "ticket",
    "nonce",
    "hash",
    "hmac",
    "mac",
    "apikey",
    "api_key",
    "access_token",
    "refresh_token",
    "bvc",
})

_SENSITIVE_SUBSTRINGS = (
    "token",
    "auth",
    "sig",
    "secret",
    "pass",
    "key",
    "cookie",
    "sess",
    "cred",
    "policy",
    "expires",
    "ticket",
    "bearer",
    "jwt",
    "hmac",
    "x-amz-",
    "x-goog-",
    "x-oss-",
    "x-cos-",
)

_URL_IN_TEXT_RE = re.compile(r"https?://[^\s'\"<>]+", re.IGNORECASE)
_CONTENT_RANGE_RE = re.compile(r"^bytes\s+(\d+)-(\d+)/(\d+|\*)$", re.IGNORECASE)


class FastDownloadError(RuntimeError):
    """Base error raised by the multi-connection downloader."""


class ResumeMismatchError(FastDownloadError):
    """Raised when existing .part/.part.json cannot be resumed safely."""


class DownloadCancelledError(FastDownloadError):
    """Raised when a download is stopped via cancel_event."""


def _is_sensitive_param(name: str) -> bool:
    lowered = name.strip().lower()
    if lowered in _SENSITIVE_EXACT_KEYS:
        return True
    return any(part in lowered for part in _SENSITIVE_SUBSTRINGS)


def redact_url(url: str) -> str:
    """Return URL with credentials and sensitive query parameter values redacted."""
    if not isinstance(url, str) or not url:
        return ""
    try:
        parts = urllib.parse.urlsplit(url)
    except ValueError:
        return "<invalid-url>"
    netloc = parts.netloc
    if "@" in netloc:
        _, host_part = netloc.rsplit("@", 1)
        netloc = f"***@{host_part}"
    if parts.query:
        pairs = urllib.parse.parse_qsl(parts.query, keep_blank_values=True)
        redacted_pairs = [
            (k, "REDACTED" if _is_sensitive_param(k) else v)
            for k, v in pairs
        ]
        query = urllib.parse.urlencode(redacted_pairs, doseq=True)
    else:
        query = ""
    return urllib.parse.urlunsplit((parts.scheme, netloc, parts.path, query, ""))


def redact_text(text: str) -> str:
    """Redact any HTTP(S) URLs embedded in an error string."""
    return _URL_IN_TEXT_RE.sub(lambda m: redact_url(m.group(0)), str(text))


def _validate_http_url(url: str) -> str:
    if not isinstance(url, str) or not url.strip():
        raise ValueError("Download URL must be a non-empty string.")
    cleaned = url.strip()
    parsed = urllib.parse.urlsplit(cleaned)
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.netloc:
        raise ValueError(f"Unsupported download URL: {redact_url(cleaned)}")
    return cleaned


def _is_loopback_host(url: str) -> bool:
    host = (urllib.parse.urlsplit(url).hostname or "").lower()
    return host in {"127.0.0.1", "localhost", "::1"}


class _TrackingHTTPHandler(urllib.request.HTTPHandler):
    def __init__(self, on_connection: Callable[[http.client.HTTPConnection], None]):
        super().__init__()
        self._on_connection = on_connection

    def http_open(self, req):
        def _factory(*args, **kwargs):
            conn = http.client.HTTPConnection(*args, **kwargs)
            self._on_connection(conn)
            return conn

        return self.do_open(_factory, req)


class _TrackingHTTPSHandler(urllib.request.HTTPSHandler):
    def __init__(self, on_connection: Callable[[http.client.HTTPConnection], None]):
        super().__init__()
        self._on_connection = on_connection

    def https_open(self, req):
        def _factory(*args, **kwargs):
            conn = http.client.HTTPSConnection(*args, **kwargs)
            self._on_connection(conn)
            return conn

        return self.do_open(_factory, req)


def _build_opener(
    url: str,
    proxy: str | Mapping[str, str] | None,
    *,
    on_connection: Callable[[http.client.HTTPConnection], None] | None = None,
) -> urllib.request.OpenerDirector:
    handlers: list[urllib.request.BaseHandler] = []
    if on_connection is not None:
        handlers.append(_TrackingHTTPHandler(on_connection))
        handlers.append(_TrackingHTTPSHandler(on_connection))
    if isinstance(proxy, Mapping):
        handlers.append(urllib.request.ProxyHandler(dict(proxy)))
    elif isinstance(proxy, str):
        if not proxy.strip():
            handlers.append(urllib.request.ProxyHandler({}))
        else:
            handlers.append(urllib.request.ProxyHandler({"http": proxy, "https": proxy}))
    elif _is_loopback_host(url):
        handlers.append(urllib.request.ProxyHandler({}))
    return urllib.request.build_opener(*handlers)


def _merge_headers(headers: Mapping[str, str] | None, extra: Mapping[str, str] | None = None) -> dict[str, str]:
    merged: dict[str, str] = {"User-Agent": _DEFAULT_USER_AGENT}
    if headers:
        for k, v in headers.items():
            merged[str(k)] = str(v)
    if extra:
        for k, v in extra.items():
            merged[str(k)] = str(v)
    return merged


def _shutdown_connection_socket(conn: object) -> None:
    """Thread-safe socket shutdown to wake a blocked open()/getresponse() without mutating Python state."""
    if conn is None:
        return
    try:
        sock = getattr(conn, "sock", None)
        if sock is not None:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
    except Exception:
        pass


def _shutdown_response_socket(response: object) -> None:
    """Thread-safe socket shutdown to wake a blocked read() without racing HTTPResponse.close()."""
    if response is None:
        return
    try:
        fp = getattr(response, "fp", None)
        raw = getattr(fp, "raw", None)
        sock = getattr(raw, "_sock", None)
        if sock is not None:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
    except Exception:
        pass


def _abort_connection(conn: object) -> None:
    """Wake an in-flight HTTPConnection safely from another thread."""
    _shutdown_connection_socket(conn)


def _abort_response(response: object) -> None:
    """Best-effort close of a response from its owning thread."""
    if response is None:
        return
    _shutdown_response_socket(response)
    try:
        close_fn = getattr(response, "close", None)
        if callable(close_fn):
            close_fn()
    except Exception:
        pass


def _parse_content_range(header_value: str | None) -> tuple[int, int, int | None] | None:
    if not header_value:
        return None
    match = _CONTENT_RANGE_RE.match(header_value.strip())
    if not match:
        return None
    start = int(match.group(1))
    end = int(match.group(2))
    total = None if match.group(3) == "*" else int(match.group(3))
    if end < start:
        return None
    return start, end, total


def _parse_content_length(header_value: str | None) -> int | None:
    if not header_value:
        return None
    try:
        value = int(header_value.strip())
    except ValueError:
        return None
    return value if value >= 0 else None


def _supports_byte_ranges(header_value: str | None) -> bool:
    if not header_value:
        return False
    tokens = [part.strip().lower() for part in header_value.split(",")]
    return "bytes" in tokens


def _pwrite_all(fd: int, data: bytes | memoryview, offset: int) -> None:
    view = memoryview(data)
    written = 0
    total = len(view)
    while written < total:
        count = os.pwrite(fd, view[written:], offset + written)
        if count <= 0:
            raise OSError("Short pwrite made no progress")
        written += count


def _pread_exact(fd: int, length: int, offset: int) -> bytes:
    chunks: list[bytes] = []
    remaining = length
    pos = offset
    while remaining > 0:
        chunk = os.pread(fd, min(remaining, 1024 * 1024), pos)
        if not chunk:
            raise OSError("Unexpected EOF while reading .part file")
        chunks.append(chunk)
        pos += len(chunk)
        remaining -= len(chunk)
    return b"".join(chunks)


def _add_interval(intervals: list[list[int]], start: int, end: int) -> list[list[int]]:
    if end < start:
        return intervals
    merged: list[list[int]] = []
    inserted = False
    for cur_s, cur_e in intervals:
        if cur_e + 1 < start:
            merged.append([cur_s, cur_e])
        elif end + 1 < cur_s:
            if not inserted:
                merged.append([start, end])
                inserted = True
            merged.append([cur_s, cur_e])
        else:
            start = min(start, cur_s)
            end = max(end, cur_e)
    if not inserted:
        merged.append([start, end])
    return merged


def _completed_byte_count(intervals: Sequence[Sequence[int]]) -> int:
    return sum(int(e) - int(s) + 1 for s, e in intervals)


def _missing_intervals(total_size: int, completed: Sequence[Sequence[int]]) -> list[tuple[int, int]]:
    if total_size <= 0:
        return []
    missing: list[tuple[int, int]] = []
    cursor = 0
    for s, e in completed:
        if s > cursor:
            missing.append((cursor, s - 1))
        cursor = max(cursor, e + 1)
    if cursor < total_size:
        missing.append((cursor, total_size - 1))
    return missing


def _compute_range_digests(fd: int, intervals: Sequence[Sequence[int]]) -> list[dict[str, object]]:
    """Hash completed ranges (full for <=16 MiB total, head/mid/tail samples above)."""
    total_completed = _completed_byte_count(intervals)
    full_mode = total_completed <= _FULL_DIGEST_LIMIT
    digests: list[dict[str, object]] = []
    for s, e in intervals:
        length = e - s + 1
        hasher = hashlib.sha256()
        if full_mode or length <= _SAMPLE_WINDOW * 3:
            pos = s
            rem = length
            while rem > 0:
                buf = os.pread(fd, min(rem, 1024 * 1024), pos)
                if not buf:
                    raise OSError("Unexpected EOF while hashing .part range")
                hasher.update(buf)
                pos += len(buf)
                rem -= len(buf)
            mode = "full"
        else:
            mid = s + (length // 2) - (_SAMPLE_WINDOW // 2)
            tail = e - _SAMPLE_WINDOW + 1
            for offset in (s, mid, tail):
                hasher.update(_pread_exact(fd, _SAMPLE_WINDOW, offset))
            mode = "sampled"
        digests.append({
            "start": int(s),
            "end": int(e),
            "mode": mode,
            "sha256": hasher.hexdigest(),
        })
    return digests


def _verify_range_digests(fd: int, digests: Sequence[Mapping[str, object]]) -> bool:
    for item in digests:
        try:
            start = int(item["start"])
            end = int(item["end"])
            mode = str(item["mode"])
            expected = str(item["sha256"])
        except (KeyError, TypeError, ValueError):
            return False
        if start < 0 or end < start:
            return False
        length = end - start + 1
        hasher = hashlib.sha256()
        try:
            if mode == "full":
                pos = start
                rem = length
                while rem > 0:
                    buf = os.pread(fd, min(rem, 1024 * 1024), pos)
                    if not buf:
                        return False
                    hasher.update(buf)
                    pos += len(buf)
                    rem -= len(buf)
            elif mode == "sampled":
                if length <= _SAMPLE_WINDOW * 3:
                    return False
                mid = start + (length // 2) - (_SAMPLE_WINDOW // 2)
                tail = end - _SAMPLE_WINDOW + 1
                for offset in (start, mid, tail):
                    hasher.update(_pread_exact(fd, _SAMPLE_WINDOW, offset))
            else:
                return False
        except OSError:
            return False
        if hasher.hexdigest() != expected:
            return False
    return True


def _write_json_atomic(path: Path, payload: Mapping[str, object]) -> None:
    tmp = path.parent / f".{path.name}.{secrets.token_hex(8)}.tmp"
    encoded = json.dumps(payload, sort_keys=True).encode("utf-8")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        pos = 0
        while pos < len(encoded):
            n = os.write(fd, encoded[pos:])
            if n <= 0:
                raise OSError("Failed to write resume metadata")
            pos += n
        os.fsync(fd)
    except BaseException:
        os.close(fd)
        try:
            tmp.unlink()
        except OSError:
            pass
        raise
    os.close(fd)
    os.replace(tmp, path)


@dataclass(frozen=True)
class RemoteMetadata:
    url: str
    url_index: int
    total_size: int | None
    accept_ranges: bool
    etag: str | None
    last_modified: str | None


@dataclass(frozen=True)
class DownloadOptions:
    connections: int = DEFAULT_CONNECTIONS
    chunk_size: int = DEFAULT_CHUNK_SIZE
    min_split_size: int | None = None
    headers: Mapping[str, str] | None = None
    proxy: str | Mapping[str, str] | None = None
    timeout: float = 30.0
    stall_timeout: float = 15.0
    min_speed_bps: float = 16 * 1024
    slow_grace_seconds: float = 5.0
    watchdog_interval: float = 0.25
    max_retries: int = 8
    resume: bool = True
    overwrite: bool = False
    register_ownership: bool = False
    progress_interval: float = 0.1


@dataclass(frozen=True)
class DownloadResult:
    path: Path
    proof: ownership.FileProof
    total_bytes: int
    sha256: str
    url: str
    connections_used: int
    resumed_bytes: int
    work_steals: int
    failovers: int
    fallback_single_stream: bool
    elapsed_seconds: float
    etag: str | None
    last_modified: str | None


@dataclass
class _Segment:
    seg_id: int
    start: int
    cursor: int
    inflight_end: int
    end: int
    state: str = "pending"  # pending | active | done
    owner: int | None = None
    generation: int = 0
    retries: int = 0

    @property
    def remaining(self) -> int:
        return max(0, self.end - self.cursor + 1)

    @property
    def stealable_remaining(self) -> int:
        return max(0, self.end - self.inflight_end + 1)


class _CandidateRotator:
    """Thread-safe candidate URL rotator that demotes failed/stalled mirrors."""

    def __init__(self, urls: Sequence[str], *, start_index: int = 0, initial_failovers: int = 0):
        self._urls = list(urls)
        self._lock = threading.Lock()
        self._current = start_index % len(self._urls)
        self._failovers = max(0, int(initial_failovers))

    @property
    def count(self) -> int:
        return len(self._urls)

    @property
    def failovers(self) -> int:
        with self._lock:
            return self._failovers

    def url_at(self, index: int) -> str:
        return self._urls[index % len(self._urls)]

    def pick(self, exclude_index: int | None = None) -> tuple[int, str]:
        with self._lock:
            idx = self._current
            if exclude_index is not None and len(self._urls) > 1 and idx == exclude_index:
                idx = (idx + 1) % len(self._urls)
            return idx, self._urls[idx]

    def report_failure(self, failed_index: int) -> bool:
        """Rotate away from failed_index when alternative candidates exist."""
        with self._lock:
            if len(self._urls) <= 1:
                return False
            if self._current == failed_index:
                self._current = (self._current + 1) % len(self._urls)
                self._failovers += 1
                return True
            return False


class _WorkerHandle:
    """Live telemetry and abort hook for one active HTTP worker."""

    def __init__(self, worker_id: int, url_index: int):
        now = time.monotonic()
        self.worker_id = worker_id
        self.url_index = url_index
        self.started_at = now
        self.last_progress_at = now
        self.samples: deque[tuple[float, int]] = deque()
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

    def attach_response(self, response: object) -> None:
        with self.lock:
            self.response = response
            if self.aborted.is_set():
                _shutdown_response_socket(response)

    def record_bytes(self, count: int, window_seconds: float) -> None:
        now = time.monotonic()
        with self.lock:
            self.last_progress_at = now
            self.samples.append((now, count))
            cutoff = now - window_seconds
            while self.samples and self.samples[0][0] < cutoff:
                self.samples.popleft()

    def window_speed(self, now: float, window_seconds: float) -> float:
        with self.lock:
            cutoff = now - window_seconds
            while self.samples and self.samples[0][0] < cutoff:
                self.samples.popleft()
            total = sum(n for _, n in self.samples)
            elapsed = max(min(now - self.started_at, window_seconds), 1e-6)
            return total / elapsed

    def abort(self, reason: str) -> None:
        with self.lock:
            if not self.aborted.is_set():
                self.abort_reason = reason
                self.aborted.set()
            conn = self.connection
            resp = self.response
        _shutdown_connection_socket(conn)
        _shutdown_response_socket(resp)


class _SegmentScheduler:
    """Coordinates byte ranges, dynamic tail work-stealing, and completed intervals."""

    def __init__(
        self,
        total_size: int,
        completed_ranges: Sequence[Sequence[int]],
        connections: int,
        min_split_size: int,
    ):
        self.total_size = total_size
        self.min_split_size = max(1, min_split_size)
        self.lock = threading.Lock()
        self.completed_ranges: list[list[int]] = [[int(s), int(e)] for s, e in completed_ranges]
        self.downloaded_bytes = _completed_byte_count(self.completed_ranges)
        self.work_steals = 0
        self.peak_active = 0
        self._next_seg_id = 1
        self._segments: dict[int, _Segment] = {}
        self._active_workers: set[int] = set()

        missing = _missing_intervals(total_size, self.completed_ranges)
        self._seed_initial_segments(missing, connections)

    def _seed_initial_segments(self, missing: Sequence[tuple[int, int]], connections: int) -> None:
        if not missing:
            return
        total_missing = sum(e - s + 1 for s, e in missing)
        max_parts = max(1, min(connections, max(1, total_missing // self.min_split_size)))
        if len(missing) >= max_parts:
            for start, end in missing:
                self._create_pending(start, end)
            return

        # Distribute initial segments proportionally across missing intervals.
        remaining_slots = max_parts
        for idx, (start, end) in enumerate(missing):
            length = end - start + 1
            if idx == len(missing) - 1:
                parts = remaining_slots
            else:
                share = max(1, round(max_parts * (length / total_missing)))
                parts = min(share, remaining_slots - (len(missing) - idx - 1))
            parts = max(1, min(parts, max(1, length // self.min_split_size)))
            remaining_slots = max(1, remaining_slots - parts)
            step = length // parts
            pos = start
            for part_idx in range(parts):
                seg_end = end if part_idx == parts - 1 else (pos + step - 1)
                self._create_pending(pos, seg_end)
                pos = seg_end + 1

    def _create_pending(self, start: int, end: int, retries: int = 0) -> _Segment:
        seg = _Segment(
            seg_id=self._next_seg_id,
            start=start,
            cursor=start,
            inflight_end=start,
            end=end,
            state="pending",
            owner=None,
            generation=0,
            retries=retries,
        )
        self._next_seg_id += 1
        self._segments[seg.seg_id] = seg
        return seg

    def acquire(self, worker_id: int) -> tuple[int, int, int, int, int] | None:
        """Return (seg_id, generation, cursor, end, retries) or None if no work remains."""
        with self.lock:
            pending = [
                seg for seg in self._segments.values()
                if seg.state == "pending" and seg.cursor <= seg.end
            ]
            if pending:
                seg = max(pending, key=lambda s: s.remaining)
                seg.state = "active"
                seg.owner = worker_id
                seg.generation += 1
                seg.inflight_end = seg.cursor
                self._active_workers.add(worker_id)
                self.peak_active = max(self.peak_active, len(self._active_workers))
                return seg.seg_id, seg.generation, seg.cursor, seg.end, seg.retries

            # Dynamic work-stealing: split largest remaining active range in half.
            active = [
                seg for seg in self._segments.values()
                if seg.state == "active" and seg.stealable_remaining >= 2 * self.min_split_size
            ]
            if active:
                victim = max(active, key=lambda s: s.stealable_remaining)
                rem = victim.stealable_remaining
                mid = victim.inflight_end + (rem // 2)
                if mid <= victim.end and mid >= victim.inflight_end + self.min_split_size:
                    old_end = victim.end
                    victim.end = mid - 1
                    stolen = _Segment(
                        seg_id=self._next_seg_id,
                        start=mid,
                        cursor=mid,
                        inflight_end=mid,
                        end=old_end,
                        state="active",
                        owner=worker_id,
                        generation=1,
                        retries=0,
                    )
                    self._next_seg_id += 1
                    self._segments[stolen.seg_id] = stolen
                    self.work_steals += 1
                    self._active_workers.add(worker_id)
                    self.peak_active = max(self.peak_active, len(self._active_workers))
                    return stolen.seg_id, stolen.generation, stolen.cursor, stolen.end, stolen.retries

            self._active_workers.discard(worker_id)
            return None

    def reserve_write(self, seg_id: int, generation: int, data_len: int) -> tuple[int, int] | None:
        """Reserve up to data_len bytes at current cursor without overlapping a thief."""
        with self.lock:
            seg = self._segments.get(seg_id)
            if seg is None or seg.state != "active" or seg.generation != generation:
                return None
            allowed = seg.end - seg.cursor + 1
            if allowed <= 0:
                return None
            take = min(data_len, allowed)
            offset = seg.cursor
            seg.inflight_end = offset + take
            return offset, take

    def commit_write(self, seg_id: int, generation: int, offset: int, written: int) -> tuple[bool, int]:
        """Commit durable pwrite bytes; returns (segment_complete, total_downloaded_bytes)."""
        with self.lock:
            seg = self._segments.get(seg_id)
            if seg is None or seg.generation != generation:
                return True, self.downloaded_bytes
            seg.cursor = offset + written
            seg.inflight_end = seg.cursor
            self.completed_ranges = _add_interval(self.completed_ranges, offset, offset + written - 1)
            self.downloaded_bytes = _completed_byte_count(self.completed_ranges)
            done = seg.cursor > seg.end
            if done:
                seg.state = "done"
                if seg.owner is not None:
                    self._active_workers.discard(seg.owner)
                seg.owner = None
            return done, self.downloaded_bytes

    def rollback_reserve(self, seg_id: int, generation: int) -> None:
        with self.lock:
            seg = self._segments.get(seg_id)
            if seg is not None and seg.generation == generation:
                seg.inflight_end = seg.cursor

    def release_unfinished(self, seg_id: int, generation: int, *, increment_retry: bool) -> int:
        """Return unfinished tail to pending queue; returns updated retry count."""
        with self.lock:
            seg = self._segments.get(seg_id)
            if seg is None or seg.generation != generation:
                return 0
            if seg.owner is not None:
                self._active_workers.discard(seg.owner)
            seg.owner = None
            seg.inflight_end = seg.cursor
            if seg.cursor > seg.end:
                seg.state = "done"
                return seg.retries
            seg.state = "pending"
            if increment_retry:
                seg.retries += 1
            return seg.retries

    def active_count(self) -> int:
        with self.lock:
            return len(self._active_workers)

    def snapshot_ranges(self) -> tuple[list[list[int]], int]:
        with self.lock:
            return [list(pair) for pair in self.completed_ranges], self.downloaded_bytes

    def is_complete(self) -> bool:
        with self.lock:
            return self.downloaded_bytes >= self.total_size


class FastDownloader:
    """Multi-connection HTTP Range downloader with work-stealing and durable resume."""

    def __init__(self, options: DownloadOptions | None = None):
        opts = options or DownloadOptions()
        if isinstance(opts.connections, bool) or not isinstance(opts.connections, int):
            raise ValueError("connections must be an integer between 1 and 32.")
        if not (MIN_CONNECTIONS <= opts.connections <= MAX_CONNECTIONS):
            raise ValueError(f"connections must be between {MIN_CONNECTIONS} and {MAX_CONNECTIONS}.")
        if isinstance(opts.chunk_size, bool) or not isinstance(opts.chunk_size, int) or opts.chunk_size <= 0:
            raise ValueError("chunk_size must be a positive integer.")
        if opts.timeout <= 0 or opts.stall_timeout <= 0:
            raise ValueError("timeout and stall_timeout must be positive numbers.")
        if opts.max_retries < 0:
            raise ValueError("max_retries must be >= 0.")
        self.options = opts

    def download(
        self,
        url: str,
        destination: str | Path,
        *,
        candidate_urls: Sequence[str] = (),
        cancel_event: threading.Event | None = None,
        progress_callback: Callable[[int, int | None, float, int], None] | None = None,
    ) -> DownloadResult:
        started_at = time.monotonic()
        cancel = cancel_event or threading.Event()
        if cancel.is_set():
            raise DownloadCancelledError("Download cancelled before starting.")

        urls = self._normalize_urls(url, candidate_urls)
        dest = Path(destination)
        if dest.is_dir():
            raise ValueError(f"Destination path is a directory: {dest}")
        if dest.is_symlink():
            raise ValueError(f"Refusing to write to symlink destination: {dest}")
        dest.parent.mkdir(parents=True, exist_ok=True)
        if os.path.lexists(dest) and not self.options.overwrite:
            raise FileExistsError(f"Destination already exists: {dest}")

        part_path = dest.with_name(dest.name + ".part")
        meta_path = dest.with_name(dest.name + ".part.json")

        remote = self._probe_remote(urls, cancel)
        if cancel.is_set():
            raise DownloadCancelledError("Download cancelled during remote probe.")

        use_range = (
            remote.accept_ranges
            and remote.total_size is not None
            and remote.total_size > 0
            and self.options.connections >= 1
        )

        # If resume artifacts already exist, validate even before falling back.
        existing_meta: dict[str, object] | None = None
        if self.options.resume and (part_path.exists() or part_path.is_symlink() or meta_path.exists() or meta_path.is_symlink()):
            existing_meta = self._validate_existing_resume(part_path, meta_path, remote)
            use_range = True

        if not use_range:
            return self._download_single_stream(
                urls=urls,
                remote=remote,
                dest=dest,
                cancel=cancel,
                progress_callback=progress_callback,
                started_at=started_at,
            )

        return self._download_segmented(
            urls=urls,
            remote=remote,
            dest=dest,
            part_path=part_path,
            meta_path=meta_path,
            existing_meta=existing_meta,
            cancel=cancel,
            progress_callback=progress_callback,
            started_at=started_at,
        )

    def _normalize_urls(self, primary: str, candidates: Sequence[str]) -> list[str]:
        seen: set[str] = set()
        ordered: list[str] = []
        for raw in (primary, *candidates):
            validated = _validate_http_url(raw)
            if validated not in seen:
                seen.add(validated)
                ordered.append(validated)
        return ordered

    def _probe_remote(self, urls: Sequence[str], cancel: threading.Event) -> RemoteMetadata:
        last_error: Exception | None = None
        for idx, target in enumerate(urls):
            if cancel.is_set():
                raise DownloadCancelledError("Download cancelled during probe.")
            try:
                return self._probe_single_url(target, idx)
            except (FastDownloadError, urllib.error.URLError, http.client.HTTPException, OSError, TimeoutError) as exc:
                last_error = exc
        detail = redact_text(str(last_error)) if last_error else "unknown error"
        raise FastDownloadError(
            f"Failed to probe remote resource ({redact_url(urls[0])}): {detail}"
        ) from last_error

    def _probe_single_url(self, url: str, url_index: int) -> RemoteMetadata:
        opener = _build_opener(url, self.options.proxy)
        headers = _merge_headers(self.options.headers)
        head_req = urllib.request.Request(url, headers=headers, method="HEAD")
        try:
            resp = opener.open(head_req, timeout=self.options.timeout)
            try:
                resp_headers = resp.headers
                total = _parse_content_length(resp_headers.get("Content-Length"))
                accept_ranges = _supports_byte_ranges(resp_headers.get("Accept-Ranges"))
                etag = resp_headers.get("ETag")
                last_modified = resp_headers.get("Last-Modified")
                return RemoteMetadata(
                    url=url,
                    url_index=url_index,
                    total_size=total,
                    accept_ranges=accept_ranges and total is not None,
                    etag=etag,
                    last_modified=last_modified,
                )
            finally:
                resp.close()
        except urllib.error.HTTPError as exc:
            status = exc.code
            exc.close()
            if status not in {400, 403, 405, 501}:
                raise FastDownloadError(
                    f"Remote server returned HTTP {status} for {redact_url(url)}"
                ) from exc

        # Fallback probe when HEAD is disallowed: request a 1-byte Range.
        range_headers = _merge_headers(self.options.headers, {"Range": "bytes=0-0"})
        get_req = urllib.request.Request(url, headers=range_headers, method="GET")
        try:
            resp = opener.open(get_req, timeout=self.options.timeout)
            try:
                status = getattr(resp, "status", resp.getcode())
                resp_headers = resp.headers
                etag = resp_headers.get("ETag")
                last_modified = resp_headers.get("Last-Modified")
                if status == 206:
                    parsed = _parse_content_range(resp_headers.get("Content-Range"))
                    total = parsed[2] if parsed else None
                    return RemoteMetadata(
                        url=url,
                        url_index=url_index,
                        total_size=total,
                        accept_ranges=total is not None,
                        etag=etag,
                        last_modified=last_modified,
                    )
                total = _parse_content_length(resp_headers.get("Content-Length"))
                return RemoteMetadata(
                    url=url,
                    url_index=url_index,
                    total_size=total,
                    accept_ranges=False,
                    etag=etag,
                    last_modified=last_modified,
                )
            finally:
                resp.close()
        except urllib.error.HTTPError as exc:
            status = exc.code
            exc.close()
            if status == 416:
                # 0-byte resource responds 416 to bytes=0-0.
                return RemoteMetadata(
                    url=url,
                    url_index=url_index,
                    total_size=0,
                    accept_ranges=False,
                    etag=None,
                    last_modified=None,
                )
            raise FastDownloadError(
                f"Remote server returned HTTP {status} for {redact_url(url)}"
            ) from exc

    def _validate_existing_resume(
        self,
        part_path: Path,
        meta_path: Path,
        remote: RemoteMetadata,
    ) -> dict[str, object]:
        """Validate .part and .part.json; preserve both and raise ResumeMismatchError on drift."""
        if part_path.is_symlink() or meta_path.is_symlink():
            raise ResumeMismatchError("Refusing to resume symlinked partial download artifacts; files were kept.")
        if not part_path.exists() or not meta_path.exists():
            raise ResumeMismatchError(
                "Incomplete resume state (.part or .part.json missing); existing partial file was kept."
            )
        try:
            part_stat = part_path.lstat()
        except OSError as exc:
            raise ResumeMismatchError("Could not inspect existing .part file; files were kept.") from exc
        if not stat.S_ISREG(part_stat.st_mode):
            raise ResumeMismatchError("Existing .part path is not a regular file; files were kept.")

        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise ResumeMismatchError("Existing .part.json metadata is unreadable; files were kept.") from exc

        if not isinstance(meta, dict) or meta.get("schema") != _SIDECAR_SCHEMA:
            raise ResumeMismatchError("Unsupported or invalid .part.json schema; files were kept.")

        total_size = meta.get("total_size")
        part_size = meta.get("part_size")
        part_inode = meta.get("part_inode")
        completed_ranges = meta.get("completed_ranges")
        range_digests = meta.get("range_digests")

        if (
            type(total_size) is not int
            or total_size <= 0
            or type(part_size) is not int
            or part_size != total_size
            or not isinstance(part_inode, list)
            or len(part_inode) != 2
            or any(type(v) is not int for v in part_inode)
            or not isinstance(completed_ranges, list)
        ):
            raise ResumeMismatchError("Corrupted fields in .part.json; files were kept.")

        # Validate completed_ranges ordering and bounds.
        prev_end = -1
        for pair in completed_ranges:
            if (
                not isinstance(pair, list)
                or len(pair) != 2
                or type(pair[0]) is not int
                or type(pair[1]) is not int
                or pair[0] < 0
                or pair[1] < pair[0]
                or pair[1] >= total_size
                or pair[0] <= prev_end
            ):
                raise ResumeMismatchError("Invalid completed_ranges in .part.json; files were kept.")
            prev_end = pair[1]

        # Validate remote resource identity.
        if remote.total_size is None or remote.total_size != total_size:
            raise ResumeMismatchError(
                f"Remote file size changed (expected {total_size}, got {remote.total_size}); old .part was kept."
            )
        if meta.get("etag") != remote.etag:
            raise ResumeMismatchError(
                "Remote ETag changed since partial download started; old .part was kept."
            )
        if meta.get("last_modified") != remote.last_modified:
            raise ResumeMismatchError(
                "Remote Last-Modified changed since partial download started; old .part was kept."
            )

        completed_bytes = _completed_byte_count(completed_ranges)
        if completed_bytes < total_size and not remote.accept_ranges:
            raise ResumeMismatchError(
                "Remote server no longer advertises byte-range support; old .part was kept."
            )

        # Validate local .part file size, inode, and range digests.
        if part_stat.st_size != part_size:
            raise ResumeMismatchError(
                f"Local .part file size changed unexpectedly (expected {part_size}, got {part_stat.st_size}); old .part was kept."
            )
        if [part_stat.st_dev, part_stat.st_ino] != part_inode:
            raise ResumeMismatchError(
                "Local .part file was replaced (inode mismatch); old .part was kept."
            )

        if range_digests is not None:
            if not isinstance(range_digests, list):
                raise ResumeMismatchError("Invalid range_digests in .part.json; old .part was kept.")
            fd = os.open(part_path, os.O_RDONLY)
            try:
                if not _verify_range_digests(fd, range_digests):
                    raise ResumeMismatchError(
                        "Local .part bytes changed unexpectedly (digest mismatch); old .part was kept."
                    )
            finally:
                os.close(fd)

        return meta

    def _build_sidecar_payload(
        self,
        *,
        primary_url: str,
        remote: RemoteMetadata,
        fd: int,
        completed_ranges: list[list[int]],
        include_digests: bool,
    ) -> dict[str, object]:
        st = os.fstat(fd)
        payload: dict[str, object] = {
            "schema": _SIDECAR_SCHEMA,
            "url_sha256": hashlib.sha256(redact_url(primary_url).encode("utf-8")).hexdigest(),
            "total_size": remote.total_size,
            "etag": remote.etag,
            "last_modified": remote.last_modified,
            "accept_ranges": True,
            "part_size": st.st_size,
            "part_inode": [st.st_dev, st.st_ino],
            "completed_ranges": completed_ranges,
            "completed_bytes": _completed_byte_count(completed_ranges),
            "updated_at": time.time(),
        }
        if include_digests:
            payload["range_digests"] = _compute_range_digests(fd, completed_ranges)
        return payload

    def _download_single_stream(
        self,
        *,
        urls: Sequence[str],
        remote: RemoteMetadata,
        dest: Path,
        cancel: threading.Event,
        progress_callback: Callable[[int, int | None, float, int], None] | None,
        started_at: float,
    ) -> DownloadResult:
        rotator = _CandidateRotator(
            urls,
            start_index=remote.url_index,
            initial_failovers=remote.url_index,
        )
        max_attempts = max(1, self.options.max_retries + 1)
        last_error: Exception | None = None
        last_url_index: int | None = None
        final_url = remote.url

        for attempt in range(max_attempts):
            if cancel.is_set():
                raise DownloadCancelledError("Download cancelled.")
            url_index, target_url = rotator.pick(exclude_index=last_url_index if attempt > 0 else None)
            final_url = target_url
            staging_path = dest.parent / f".{dest.name}.{secrets.token_hex(8)}.linkget-stream"
            handle = _WorkerHandle(worker_id=0, url_index=url_index)
            stop_watch = threading.Event()

            def _watch_single() -> None:
                interval = min(self.options.watchdog_interval, max(0.02, self.options.stall_timeout / 4))
                while not stop_watch.wait(interval):
                    if cancel.is_set():
                        handle.abort("cancelled")
                        return
                    now = time.monotonic()
                    if now - handle.last_progress_at >= self.options.stall_timeout:
                        handle.abort("stalled")
                        return
                    if (
                        self.options.min_speed_bps > 0
                        and (now - handle.started_at) >= self.options.slow_grace_seconds
                        and handle.window_speed(now, max(0.2, self.options.slow_grace_seconds)) < self.options.min_speed_bps
                    ):
                        handle.abort("slow")
                        return

            watcher = threading.Thread(target=_watch_single, name="fastdl-single-watchdog", daemon=True)
            watcher.start()
            writer: ownership.Writer | None = None
            downloaded = 0
            stream_total = remote.total_size
            try:
                opener = _build_opener(target_url, self.options.proxy, on_connection=handle.attach_connection)
                req = urllib.request.Request(
                    target_url,
                    headers=_merge_headers(self.options.headers),
                    method="GET",
                )
                resp = opener.open(req, timeout=min(self.options.timeout, self.options.stall_timeout))
                handle.attach_response(resp)
                try:
                    header_len = _parse_content_length(resp.headers.get("Content-Length"))
                    if stream_total is None:
                        stream_total = header_len
                    writer = ownership.Writer(staging_path, register=False)
                    last_cb = 0.0
                    speed_samples: deque[tuple[float, int]] = deque()
                    while True:
                        if cancel.is_set():
                            raise DownloadCancelledError("Download cancelled.")
                        if handle.aborted.is_set():
                            raise FastDownloadError(
                                f"Single-stream connection {handle.abort_reason} for {redact_url(target_url)}"
                            )
                        chunk = resp.read(self.options.chunk_size)
                        if not chunk:
                            break
                        writer.write(chunk)
                        n = len(chunk)
                        downloaded += n
                        handle.record_bytes(n, max(0.2, self.options.slow_grace_seconds))
                        now = time.monotonic()
                        speed_samples.append((now, n))
                        while speed_samples and speed_samples[0][0] < now - 2.0:
                            speed_samples.popleft()
                        if progress_callback and (now - last_cb >= self.options.progress_interval):
                            span = max(now - speed_samples[0][0], 1e-3) if len(speed_samples) > 1 else max(now - started_at, 1e-3)
                            speed = sum(x for _, x in speed_samples) / span
                            progress_callback(downloaded, stream_total, speed, 1)
                            last_cb = now
                    if handle.aborted.is_set():
                        if cancel.is_set():
                            raise DownloadCancelledError("Download cancelled.")
                        raise FastDownloadError(
                            f"Single-stream connection {handle.abort_reason} for {redact_url(target_url)}"
                        )
                    if stream_total is not None and downloaded != stream_total:
                        raise FastDownloadError(
                            f"Truncated response from {redact_url(target_url)}: received {downloaded}/{stream_total} bytes"
                        )
                    proof = self._publish_writer(writer, dest)
                    writer = None
                    elapsed = max(time.monotonic() - started_at, 1e-6)
                    if progress_callback:
                        progress_callback(downloaded, downloaded, downloaded / elapsed, 0)
                    return DownloadResult(
                        path=proof.path,
                        proof=proof,
                        total_bytes=downloaded,
                        sha256=proof.sha256,
                        url=redact_url(final_url),
                        connections_used=1,
                        resumed_bytes=0,
                        work_steals=0,
                        failovers=rotator.failovers,
                        fallback_single_stream=True,
                        elapsed_seconds=elapsed,
                        etag=remote.etag,
                        last_modified=remote.last_modified,
                    )
                finally:
                    resp.close()
            except DownloadCancelledError:
                if writer is not None:
                    self._discard_writer(writer)
                raise
            except (urllib.error.URLError, http.client.HTTPException, OSError, TimeoutError, FastDownloadError) as exc:
                if isinstance(exc, urllib.error.HTTPError):
                    exc.close()
                if writer is not None:
                    self._discard_writer(writer)
                if cancel.is_set():
                    raise DownloadCancelledError("Download cancelled.") from exc
                last_error = exc
                last_url_index = url_index
                rotator.report_failure(url_index)
            finally:
                stop_watch.set()
                watcher.join(timeout=1.0)

        detail = redact_text(str(last_error)) if last_error else "unknown error"
        raise FastDownloadError(
            f"Single-stream download failed after {max_attempts} attempt(s) for {redact_url(urls[0])}: {detail}"
        ) from last_error

    def _download_segmented(
        self,
        *,
        urls: Sequence[str],
        remote: RemoteMetadata,
        dest: Path,
        part_path: Path,
        meta_path: Path,
        existing_meta: dict[str, object] | None,
        cancel: threading.Event,
        progress_callback: Callable[[int, int | None, float, int], None] | None,
        started_at: float,
    ) -> DownloadResult:
        assert remote.total_size is not None
        total_size = remote.total_size
        use_ephemeral_part = not self.options.resume
        if use_ephemeral_part:
            part_path = dest.parent / f".{dest.name}.{secrets.token_hex(8)}.part"
            meta_path = dest.parent / f".{dest.name}.{secrets.token_hex(8)}.part.json"

        completed_ranges: list[list[int]] = []
        if existing_meta is not None:
            completed_ranges = [[int(s), int(e)] for s, e in existing_meta["completed_ranges"]]  # type: ignore[index]
            part_fd = os.open(part_path, os.O_RDWR)
            resumed_bytes = _completed_byte_count(completed_ranges)
        else:
            part_fd = os.open(part_path, os.O_RDWR | os.O_CREAT | os.O_EXCL, 0o600)
            os.ftruncate(part_fd, total_size)
            resumed_bytes = 0
            if not use_ephemeral_part:
                payload = self._build_sidecar_payload(
                    primary_url=urls[0],
                    remote=remote,
                    fd=part_fd,
                    completed_ranges=[],
                    include_digests=True,
                )
                _write_json_atomic(meta_path, payload)

        min_split = (
            self.options.min_split_size
            if self.options.min_split_size is not None
            else min(self.options.chunk_size, 64 * 1024)
        )
        scheduler = _SegmentScheduler(
            total_size=total_size,
            completed_ranges=completed_ranges,
            connections=self.options.connections,
            min_split_size=min_split,
        )
        rotator = _CandidateRotator(
            urls,
            start_index=remote.url_index,
            initial_failovers=remote.url_index,
        )

        fatal_lock = threading.Lock()
        fatal_error: list[BaseException] = []
        abort_all = threading.Event()
        handles_lock = threading.Lock()
        active_handles: dict[int, _WorkerHandle] = {}

        speed_lock = threading.Lock()
        speed_samples: deque[tuple[float, int]] = deque()
        last_progress_emit = [0.0]
        last_sidecar_flush = [time.monotonic()]
        sidecar_lock = threading.Lock()

        def flush_sidecar(*, include_digests: bool) -> None:
            if use_ephemeral_part:
                return
            with sidecar_lock:
                ranges, _ = scheduler.snapshot_ranges()
                payload = self._build_sidecar_payload(
                    primary_url=urls[0],
                    remote=remote,
                    fd=part_fd,
                    completed_ranges=ranges,
                    include_digests=include_digests,
                )
                _write_json_atomic(meta_path, payload)
                last_sidecar_flush[0] = time.monotonic()

        def emit_progress(force: bool = False) -> None:
            if not progress_callback:
                return
            now = time.monotonic()
            with speed_lock:
                if not force and (now - last_progress_emit[0] < self.options.progress_interval):
                    return
                cutoff = now - 2.0
                while speed_samples and speed_samples[0][0] < cutoff:
                    speed_samples.popleft()
                if speed_samples:
                    span = max(now - speed_samples[0][0], 1e-3) if len(speed_samples) > 1 else max(now - started_at, 1e-3)
                    speed = sum(n for _, n in speed_samples) / span
                else:
                    speed = 0.0
                last_progress_emit[0] = now
            _, downloaded = scheduler.snapshot_ranges()
            progress_callback(downloaded, total_size, speed, scheduler.active_count())

        def record_fatal(exc: BaseException) -> None:
            with fatal_lock:
                if not fatal_error:
                    fatal_error.append(exc)
            abort_all.set()
            with handles_lock:
                for h in active_handles.values():
                    h.abort("fatal")

        def watchdog_loop() -> None:
            interval = min(self.options.watchdog_interval, max(0.02, self.options.stall_timeout / 4))
            speed_window = max(0.2, self.options.slow_grace_seconds)
            while not stop_watchdog.wait(interval):
                if cancel.is_set() or abort_all.is_set():
                    with handles_lock:
                        for h in active_handles.values():
                            h.abort("cancelled" if cancel.is_set() else "fatal")
                    return
                now = time.monotonic()
                with handles_lock:
                    snapshot = list(active_handles.values())
                for h in snapshot:
                    if h.aborted.is_set():
                        continue
                    if now - h.last_progress_at >= self.options.stall_timeout:
                        h.abort("stalled")
                    elif (
                        self.options.min_speed_bps > 0
                        and (now - h.started_at) >= self.options.slow_grace_seconds
                        and h.window_speed(now, speed_window) < self.options.min_speed_bps
                    ):
                        h.abort("slow")

        def worker_loop(worker_id: int) -> None:
            exclude_idx: int | None = None
            speed_window = max(0.2, self.options.slow_grace_seconds)
            while not cancel.is_set() and not abort_all.is_set():
                assignment = scheduler.acquire(worker_id)
                if assignment is None:
                    return
                seg_id, generation, cursor, end, seg_retries = assignment
                url_index, target_url = rotator.pick(exclude_index=exclude_idx)
                exclude_idx = None
                handle = _WorkerHandle(worker_id=worker_id, url_index=url_index)
                with handles_lock:
                    active_handles[worker_id] = handle

                resp = None
                try:
                    req_headers = _merge_headers(
                        self.options.headers,
                        {"Range": f"bytes={cursor}-{end}"},
                    )
                    opener = _build_opener(target_url, self.options.proxy, on_connection=handle.attach_connection)
                    req = urllib.request.Request(target_url, headers=req_headers, method="GET")
                    resp = opener.open(req, timeout=min(self.options.timeout, self.options.stall_timeout))
                    handle.attach_response(resp)

                    status = getattr(resp, "status", resp.getcode())
                    if status != 206:
                        raise FastDownloadError(
                            f"Expected HTTP 206 Partial Content for range {cursor}-{end}, got HTTP {status} from {redact_url(target_url)}"
                        )
                    parsed_range = _parse_content_range(resp.headers.get("Content-Range"))
                    if parsed_range is None or parsed_range[0] != cursor or (
                        parsed_range[2] is not None and parsed_range[2] != total_size
                    ):
                        raise ResumeMismatchError(
                            f"Remote Content-Range mismatch from {redact_url(target_url)}; old .part was kept."
                        )
                    resp_etag = resp.headers.get("ETag")
                    if remote.etag is not None and resp_etag is not None and resp_etag != remote.etag:
                        raise ResumeMismatchError(
                            f"Remote ETag changed mid-download for {redact_url(target_url)}; old .part was kept."
                        )
                    resp_lm = resp.headers.get("Last-Modified")
                    if remote.last_modified is not None and resp_lm is not None and resp_lm != remote.last_modified:
                        raise ResumeMismatchError(
                            f"Remote Last-Modified changed mid-download for {redact_url(target_url)}; old .part was kept."
                        )

                    while not cancel.is_set() and not abort_all.is_set():
                        if handle.aborted.is_set():
                            raise FastDownloadError(
                                f"Worker {worker_id} {handle.abort_reason} on {redact_url(target_url)}"
                            )
                        chunk = resp.read(self.options.chunk_size)
                        if not chunk:
                            break
                        reserved = scheduler.reserve_write(seg_id, generation, len(chunk))
                        if reserved is None:
                            # Segment completed after work-steal shrank our end bound.
                            break
                        offset, take = reserved
                        try:
                            _pwrite_all(part_fd, memoryview(chunk)[:take], offset)
                        except BaseException:
                            scheduler.rollback_reserve(seg_id, generation)
                            raise
                        done, _ = scheduler.commit_write(seg_id, generation, offset, take)
                        handle.record_bytes(take, speed_window)
                        with speed_lock:
                            speed_samples.append((time.monotonic(), take))
                        emit_progress(force=False)
                        if not use_ephemeral_part and (time.monotonic() - last_sidecar_flush[0] >= 0.5):
                            flush_sidecar(include_digests=False)
                        if done:
                            break

                    if cancel.is_set():
                        scheduler.release_unfinished(seg_id, generation, increment_retry=False)
                        return
                    if abort_all.is_set():
                        scheduler.release_unfinished(seg_id, generation, increment_retry=False)
                        return

                    # Check whether segment finished or ended prematurely (EOF before end).
                    updated_retries = scheduler.release_unfinished(seg_id, generation, increment_retry=True)
                    if updated_retries > seg_retries:
                        # Segment was NOT finished before EOF.
                        rotator.report_failure(url_index)
                        exclude_idx = url_index
                        if updated_retries > self.options.max_retries:
                            record_fatal(
                                FastDownloadError(
                                    f"Segment {cursor}-{end} incomplete after {self.options.max_retries} retries on {redact_url(target_url)}"
                                )
                            )
                            return
                except ResumeMismatchError as exc:
                    scheduler.release_unfinished(seg_id, generation, increment_retry=False)
                    record_fatal(exc)
                    return
                except (urllib.error.URLError, http.client.HTTPException, OSError, TimeoutError, FastDownloadError) as exc:
                    if isinstance(exc, urllib.error.HTTPError):
                        exc.close()
                    if cancel.is_set() or abort_all.is_set():
                        scheduler.release_unfinished(seg_id, generation, increment_retry=False)
                        return
                    retries_now = scheduler.release_unfinished(seg_id, generation, increment_retry=True)
                    rotator.report_failure(url_index)
                    exclude_idx = url_index
                    if retries_now > self.options.max_retries:
                        record_fatal(
                            FastDownloadError(
                                f"Segment download failed after {self.options.max_retries} retries ({redact_url(target_url)}): {redact_text(str(exc))}"
                            )
                        )
                        return
                finally:
                    with handles_lock:
                        active_handles.pop(worker_id, None)
                    _abort_response(resp)

        stop_watchdog = threading.Event()
        watchdog = threading.Thread(target=watchdog_loop, name="fastdl-watchdog", daemon=True)
        try:
            emit_progress(force=True)
            if not scheduler.is_complete():
                watchdog.start()
                worker_count = max(1, min(self.options.connections, total_size))
                threads = [
                    threading.Thread(target=worker_loop, args=(i,), name=f"fastdl-w{i}")
                    for i in range(worker_count)
                ]
                for t in threads:
                    t.start()
                for t in threads:
                    t.join()
                stop_watchdog.set()
                watchdog.join(timeout=2.0)

            os.fsync(part_fd)

            if cancel.is_set():
                flush_sidecar(include_digests=True)
                raise DownloadCancelledError("Download cancelled; partial progress saved.")

            if fatal_error:
                flush_sidecar(include_digests=True)
                raise fatal_error[0]

            if not scheduler.is_complete():
                flush_sidecar(include_digests=True)
                _, done_bytes = scheduler.snapshot_ranges()
                raise FastDownloadError(
                    f"Download ended incomplete ({done_bytes}/{total_size} bytes) for {redact_url(urls[0])}"
                )

            proof = self._finalize_from_part(part_fd, part_path, dest, total_size)
        except BaseException:
            stop_watchdog.set()
            if watchdog.is_alive():
                watchdog.join(timeout=2.0)
            try:
                os.close(part_fd)
            except OSError:
                pass
            if use_ephemeral_part:
                for artifact in (part_path, meta_path):
                    try:
                        artifact.unlink()
                    except OSError:
                        pass
            raise

        os.close(part_fd)
        for artifact in (part_path, meta_path):
            try:
                artifact.unlink()
            except OSError:
                pass

        elapsed = max(time.monotonic() - started_at, 1e-6)
        if progress_callback:
            progress_callback(total_size, total_size, (total_size - resumed_bytes) / elapsed, 0)

        return DownloadResult(
            path=proof.path,
            proof=proof,
            total_bytes=total_size,
            sha256=proof.sha256,
            url=redact_url(remote.url),
            connections_used=max(1, scheduler.peak_active),
            resumed_bytes=resumed_bytes,
            work_steals=scheduler.work_steals,
            failovers=rotator.failovers,
            fallback_single_stream=False,
            elapsed_seconds=elapsed,
            etag=remote.etag,
            last_modified=remote.last_modified,
        )

    def _finalize_from_part(
        self,
        part_fd: int,
        part_path: Path,
        dest: Path,
        total_size: int,
    ) -> ownership.FileProof:
        before = ownership.identity(os.fstat(part_fd))
        if before[2] != total_size:
            raise ResumeMismatchError(
                f"Local .part size changed before finalization (expected {total_size}, got {before[2]}); files were kept."
            )
        if ownership.file_identity(part_path) != before:
            raise ResumeMismatchError("Local .part path changed before finalization; files were kept.")

        staging_path = dest.parent / f".{dest.name}.{secrets.token_hex(8)}.linkget-final"
        writer = ownership.Writer(staging_path, register=False)
        try:
            pos = 0
            while pos < total_size:
                buf = os.pread(part_fd, min(1024 * 1024, total_size - pos), pos)
                if not buf:
                    raise FastDownloadError("Unexpected EOF while finalizing .part file.")
                writer.write(buf)
                pos += len(buf)
            if ownership.identity(os.fstat(part_fd)) != before:
                raise ResumeMismatchError("Local .part file changed during finalization; files were kept.")
            return self._publish_writer(writer, dest)
        except BaseException:
            self._discard_writer(writer)
            raise

    def _publish_writer(self, writer: ownership.Writer, dest: Path) -> ownership.FileProof:
        try:
            if self.options.overwrite and dest.exists():
                sealed = writer.seal()
                os.replace(writer.path, dest)
                final_id = ownership.identity(os.fstat(writer.fileno()))
                writer.stream.close()
                proof = ownership.FileProof(
                    ownership.canonical(dest),
                    final_id,
                    sealed.sha256,
                    True,
                ).verify()
            else:
                proof = writer.publish(dest)
                writer.stream.close()
                proof.verify()
            if self.options.register_ownership:
                ownership.register_created([proof])
            return proof
        except BaseException:
            try:
                writer.stream.close()
            except OSError:
                pass
            raise

    @staticmethod
    def _discard_writer(writer: ownership.Writer) -> None:
        try:
            writer.discard()
        finally:
            try:
                writer.stream.close()
            except OSError:
                pass


def download_file(
    url: str,
    destination: str | Path,
    *,
    candidate_urls: Sequence[str] = (),
    connections: int = DEFAULT_CONNECTIONS,
    chunk_size: int = DEFAULT_CHUNK_SIZE,
    min_split_size: int | None = None,
    headers: Mapping[str, str] | None = None,
    proxy: str | Mapping[str, str] | None = None,
    timeout: float = 30.0,
    stall_timeout: float = 15.0,
    min_speed_bps: float = 16 * 1024,
    slow_grace_seconds: float = 5.0,
    watchdog_interval: float = 0.25,
    max_retries: int = 8,
    resume: bool = True,
    overwrite: bool = False,
    cancel_event: threading.Event | None = None,
    progress_callback: Callable[[int, int | None, float, int], None] | None = None,
    register_ownership: bool = False,
    progress_interval: float = 0.1,
) -> DownloadResult:
    """Download a remote file using multi-connection Range requests with automatic fallback."""
    options = DownloadOptions(
        connections=connections,
        chunk_size=chunk_size,
        min_split_size=min_split_size,
        headers=headers,
        proxy=proxy,
        timeout=timeout,
        stall_timeout=stall_timeout,
        min_speed_bps=min_speed_bps,
        slow_grace_seconds=slow_grace_seconds,
        watchdog_interval=watchdog_interval,
        max_retries=max_retries,
        resume=resume,
        overwrite=overwrite,
        register_ownership=register_ownership,
        progress_interval=progress_interval,
    )
    return FastDownloader(options).download(
        url,
        destination,
        candidate_urls=candidate_urls,
        cancel_event=cancel_event,
        progress_callback=progress_callback,
    )
