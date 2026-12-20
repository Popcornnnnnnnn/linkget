"""Live stream recording with fragmented MP4 safety and graceful stop (G14)."""
from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
import hashlib
import json
import math
import os
from pathlib import Path
import shutil
import signal
import subprocess
import tempfile
import threading
import time
from urllib.parse import urlsplit

if __package__:
    from . import ownership
else:
    import ownership

__all__ = [
    "FRAGMENTED_MP4_MOVFLAGS",
    "LiveRecordError",
    "LiveRecordResult",
    "LiveRecordStats",
    "LiveRecorder",
    "build_live_record_command",
    "detect_live_site",
    "is_supported_live_site",
]

FRAGMENTED_MP4_MOVFLAGS = "+frag_keyframe+empty_moov+default_base_moof"
_ALLOWED_STREAM_SCHEMES = frozenset({"http", "https", "rtmp", "rtmps"})
_REAL_WHICH = shutil.which


class LiveRecordError(RuntimeError):
    """Raised when live stream recording fails or produces no playable media."""


@dataclass(frozen=True)
class LiveRecordStats:
    """Progress snapshot emitted while recording a live stream."""

    elapsed_seconds: float
    bytes_written: int
    speed: str | None = None
    time_str: str | None = None


@dataclass(frozen=True)
class LiveRecordResult:
    """Finalized live recording result with optional verified `ownership.FileProof`."""

    output_path: Path
    bytes_written: int
    duration_seconds: float | None
    stopped_reason: str
    proof: ownership.FileProof | None = None


def detect_live_site(url: str) -> str | None:
    """Return `'bilibili'`, `'youtube'`, or `'twitch'` for supported live URLs, else `None`."""
    if not isinstance(url, str) or not url.strip():
        return None
    try:
        parsed = urlsplit(url.strip())
    except ValueError:
        return None
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.hostname:
        return None
    host = parsed.hostname.lower()
    segments = [seg for seg in parsed.path.strip("/").split("/") if seg]

    if host == "live.bilibili.com":
        return "bilibili" if segments else None

    if host in {"twitch.tv", "www.twitch.tv", "m.twitch.tv"}:
        if not segments:
            return None
        # Exclude VOD/clip paths; channel pages represent live streams.
        if segments[0].lower() in {"videos", "directory", "settings", "downloads"}:
            return None
        if len(segments) >= 2 and segments[1].lower() in {"clip", "videos", "about", "schedule"}:
            return None
        return "twitch"

    if host in {"youtube.com", "www.youtube.com", "m.youtube.com"}:
        if not segments:
            return None
        if segments[0] == "live":
            return "youtube"
        if len(segments) >= 2 and segments[-1] == "live":
            return "youtube"
        return None

    return None


def is_supported_live_site(url: str) -> bool:
    """Return True if `url` is a supported live stream page (Bilibili, YouTube, or Twitch)."""
    return detect_live_site(url) is not None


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


def _resolve_ffprobe(ffmpeg_bin: str | os.PathLike[str] | None = None) -> str | None:
    if ffmpeg_bin is not None:
        sibling = Path(ffmpeg_bin).parent / "ffprobe"
        if sibling.is_file():
            return str(sibling)
    try:
        return _resolve_binary("ffprobe")
    except FileNotFoundError:
        return None


def _validate_stream_source(stream_url: str) -> tuple[str, bool]:
    """Validate `stream_url` and return `(normalized_input, is_http)`."""
    if not isinstance(stream_url, str) or not stream_url.strip():
        raise ValueError("stream_url cannot be empty.")
    raw = stream_url.strip()
    if raw.startswith("-"):
        raise ValueError("stream_url must not start with '-'.")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in raw):
        raise ValueError("stream_url contains invalid control characters.")

    parsed = urlsplit(raw)
    scheme = parsed.scheme.lower()
    if scheme in _ALLOWED_STREAM_SCHEMES:
        if not parsed.hostname:
            raise ValueError(f"stream_url is missing a hostname: {raw!r}")
        return raw, scheme in {"http", "https"}
    if not scheme:
        # Local file path (for offline testing / local pipes)
        local = Path(raw)
        if not local.is_file():
            raise ValueError(f"Unsupported stream_url scheme or missing local file: {raw!r}")
        return os.path.abspath(os.fspath(local)), False
    raise ValueError(f"Unsupported stream_url scheme: {scheme!r}")


def _format_ffmpeg_headers(headers: Mapping[str, str] | None) -> str | None:
    if not headers:
        return None
    lines: list[str] = []
    for key, value in headers.items():
        k, v = str(key).strip(), str(value).strip()
        if not k:
            continue
        if any(ord(ch) < 32 or ord(ch) == 127 for ch in k + v):
            raise ValueError("HTTP headers must not contain CR/LF or control characters.")
        lines.append(f"{k}: {v}")
    if not lines:
        return None
    return "\r\n".join(lines) + "\r\n"


def build_live_record_command(
    ffmpeg_bin: str | os.PathLike[str],
    stream_url: str,
    output_path: str | os.PathLike[str],
    *,
    headers: Mapping[str, str] | None = None,
    max_duration_seconds: float | None = None,
    input_args: Sequence[str] = (),
) -> list[str]:
    """Build an ffmpeg live-recording command targeting fragmented MP4 output."""
    ffmpeg = str(ffmpeg_bin)
    if not ffmpeg:
        raise ValueError("ffmpeg_bin cannot be empty.")
    normalized_input, is_http = _validate_stream_source(stream_url)

    if max_duration_seconds is not None:
        dur = float(max_duration_seconds)
        if not math.isfinite(dur) or dur <= 0:
            raise ValueError("max_duration_seconds must be a positive finite number.")

    command: list[str] = [
        ffmpeg,
        "-y",
        "-v", "error",
        "-nostats",
        "-progress", "pipe:1",
    ]
    formatted_headers = _format_ffmpeg_headers(headers)
    if formatted_headers and is_http:
        command.extend(["-headers", formatted_headers])
    if input_args:
        command.extend(str(arg) for arg in input_args)
    command.extend(["-i", normalized_input])
    if max_duration_seconds is not None:
        command.extend(["-t", f"{float(max_duration_seconds):g}"])
    command.extend([
        "-c", "copy",
        "-movflags", FRAGMENTED_MP4_MOVFLAGS,
        "-f", "mp4",
        os.path.abspath(os.fspath(output_path)),
    ])
    return command


def _probe_duration(path: Path, ffprobe_bin: str | None) -> float | None:
    if not ffprobe_bin:
        return None
    try:
        proc = subprocess.run(
            [ffprobe_bin, "-v", "error", "-show_format", "-of", "json", os.path.abspath(os.fspath(path))],
            capture_output=True,
            text=True,
            timeout=20,
        )
        if proc.returncode != 0:
            return None
        data = json.loads(proc.stdout or "{}")
        raw_dur = (data.get("format") or {}).get("duration")
        if raw_dur is not None:
            val = float(raw_dur)
            if math.isfinite(val) and val >= 0:
                return val
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return None
    return None


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


class LiveRecorder:
    """Manage a live ffmpeg recording subprocess with fragmented MP4 and atomic finalization."""

    def __init__(
        self,
        stream_url: str,
        output_path: str | os.PathLike[str],
        *,
        headers: Mapping[str, str] | None = None,
        max_duration_seconds: float | None = None,
        ffmpeg_bin: str | os.PathLike[str] | None = None,
        on_progress: Callable[[LiveRecordStats], None] | None = None,
        overwrite: bool = False,
        input_args: Sequence[str] = (),
    ) -> None:
        self.stream_url = stream_url
        self.output_path = Path(output_path)
        self.headers = dict(headers) if headers else None
        self.max_duration_seconds = max_duration_seconds
        self.ffmpeg_bin = _resolve_binary("ffmpeg", ffmpeg_bin)
        self.ffprobe_bin = _resolve_ffprobe(ffmpeg_bin)
        self.on_progress = on_progress
        self.overwrite = bool(overwrite)
        self.input_args = tuple(input_args)

        if self.output_path.is_symlink():
            raise ValueError(f"Refusing to write to symlink output: {self.output_path}")
        if self.output_path.is_dir():
            raise ValueError(f"Output path is a directory: {self.output_path}")
        if not self.overwrite and self.output_path.exists():
            raise FileExistsError(f"Output file already exists: {self.output_path}")

        self._lock = threading.Lock()
        self._process: subprocess.Popen[bytes] | None = None
        self._temp_path: Path | None = None
        self._progress_thread: threading.Thread | None = None
        self._watchdog_timer: threading.Timer | None = None
        self._started_at: float = 0.0
        self._stopped_reason: str | None = None
        self._result: LiveRecordResult | None = None
        self._latest_stats = LiveRecordStats(elapsed_seconds=0.0, bytes_written=0)
        self._stderr_chunks: list[bytes] = []
        self._stderr_thread: threading.Thread | None = None

    @property
    def is_running(self) -> bool:
        proc = self._process
        return proc is not None and proc.poll() is None

    @property
    def stats(self) -> LiveRecordStats:
        return self._latest_stats

    def start(self) -> LiveRecorder:
        """Start recording into a sibling temporary fragmented `.mp4` file."""
        with self._lock:
            if self._process is not None:
                raise RuntimeError("LiveRecorder has already been started.")
            self.output_path.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp_name = tempfile.mkstemp(
                prefix=".linkget-live-",
                suffix=".mp4",
                dir=self.output_path.parent,
            )
            os.close(fd)
            self._temp_path = Path(tmp_name)

            try:
                command = build_live_record_command(
                    self.ffmpeg_bin,
                    self.stream_url,
                    self._temp_path,
                    headers=self.headers,
                    max_duration_seconds=self.max_duration_seconds,
                    input_args=self.input_args,
                )
                self._started_at = time.monotonic()
                self._process = subprocess.Popen(
                    command,
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    start_new_session=True,
                )
            except BaseException:
                self._temp_path.unlink(missing_ok=True)
                self._temp_path = None
                raise

            self._progress_thread = threading.Thread(
                target=self._read_progress_loop,
                name="linkget-live-progress",
                daemon=True,
            )
            self._progress_thread.start()

            self._stderr_thread = threading.Thread(
                target=self._read_stderr_loop,
                name="linkget-live-stderr",
                daemon=True,
            )
            self._stderr_thread.start()

            if self.max_duration_seconds is not None:
                # Grace margin beyond ffmpeg's -t so natural -t exit wins while stalled streams still terminate.
                grace = max(2.0, min(10.0, float(self.max_duration_seconds) * 0.5))
                self._watchdog_timer = threading.Timer(
                    float(self.max_duration_seconds) + grace,
                    self._trigger_max_duration_stop,
                )
                self._watchdog_timer.daemon = True
                self._watchdog_timer.start()

        return self

    def _trigger_max_duration_stop(self) -> None:
        if self.is_running:
            self._send_graceful_stop(reason="max_duration")

    def _read_stderr_loop(self) -> None:
        proc = self._process
        if proc is None or proc.stderr is None:
            return
        try:
            while True:
                chunk = proc.stderr.read(4096)
                if not chunk:
                    break
                if sum(len(c) for c in self._stderr_chunks) < 65536:
                    self._stderr_chunks.append(chunk)
        except OSError:
            pass

    def _read_progress_loop(self) -> None:
        proc = self._process
        if proc is None or proc.stdout is None:
            return
        current: dict[str, str] = {}
        try:
            for raw_line in proc.stdout:
                line = raw_line.decode("utf-8", errors="replace").strip()
                if "=" not in line:
                    continue
                key, value = line.split("=", 1)
                current[key.strip()] = value.strip()
                if key.strip() == "progress":
                    bytes_written = 0
                    raw_size = current.get("total_size")
                    if raw_size and raw_size.isdigit():
                        bytes_written = int(raw_size)
                    elif self._temp_path and self._temp_path.is_file():
                        try:
                            bytes_written = self._temp_path.stat().st_size
                        except OSError:
                            bytes_written = 0
                    elapsed = max(0.0, time.monotonic() - self._started_at)
                    stats = LiveRecordStats(
                        elapsed_seconds=elapsed,
                        bytes_written=bytes_written,
                        speed=current.get("speed") or None,
                        time_str=current.get("out_time") or None,
                    )
                    self._latest_stats = stats
                    if self.on_progress is not None:
                        try:
                            self.on_progress(stats)
                        except Exception:
                            pass
                    current.clear()
        except OSError:
            pass

    def _send_graceful_stop(self, *, reason: str, timeout: float = 5.0) -> None:
        proc = self._process
        if proc is None:
            return
        with self._lock:
            if self._stopped_reason is None:
                self._stopped_reason = reason
        if proc.poll() is not None:
            return

        # Step 1: Send 'q' to ffmpeg stdin so MP4 moov/moof flushes cleanly.
        if proc.stdin is not None:
            try:
                proc.stdin.write(b"q\n")
                proc.stdin.flush()
            except (BrokenPipeError, OSError, ValueError):
                pass
            try:
                proc.stdin.close()
            except OSError:
                pass

        half = max(0.5, timeout / 2.0)
        try:
            proc.wait(timeout=half)
            return
        except subprocess.TimeoutExpired:
            pass

        # Step 2: Escalate to SIGINT on ffmpeg process group.
        try:
            os.killpg(proc.pid, signal.SIGINT)
        except ProcessLookupError:
            return
        try:
            proc.wait(timeout=half)
            return
        except subprocess.TimeoutExpired:
            pass

        # Step 3: SIGTERM -> SIGKILL fallback.
        for sig in (signal.SIGTERM, signal.SIGKILL):
            try:
                os.killpg(proc.pid, sig)
            except ProcessLookupError:
                return
            try:
                proc.wait(timeout=2.0)
                return
            except subprocess.TimeoutExpired:
                continue

    def stop(self, timeout: float = 5.0) -> LiveRecordResult:
        """Gracefully stop ffmpeg and atomically finalize the recorded MP4."""
        if self._result is not None:
            return self._result
        if self._process is None:
            raise RuntimeError("LiveRecorder has not been started.")
        self._send_graceful_stop(reason="user_stop", timeout=timeout)
        return self._finalize()

    def wait(self, timeout: float | None = None) -> LiveRecordResult:
        """Wait for ffmpeg to finish naturally (e.g. max_duration or EOF) and finalize."""
        if self._result is not None:
            return self._result
        if self._process is None:
            raise RuntimeError("LiveRecorder has not been started.")
        try:
            self._process.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            self._send_graceful_stop(reason="timeout", timeout=5.0)
        with self._lock:
            if self._stopped_reason is None:
                self._stopped_reason = "max_duration" if self.max_duration_seconds is not None else "eof"
        return self._finalize()

    def _close_pipes(self) -> None:
        proc = self._process
        if proc is None:
            return
        for pipe in (proc.stdin, proc.stdout, proc.stderr):
            if pipe is not None:
                try:
                    pipe.close()
                except OSError:
                    pass

    def _finalize(self) -> LiveRecordResult:
        if self._result is not None:
            return self._result
        if self._watchdog_timer is not None:
            self._watchdog_timer.cancel()
        if self._progress_thread is not None:
            self._progress_thread.join(timeout=3.0)
        if self._stderr_thread is not None:
            self._stderr_thread.join(timeout=2.0)
        self._close_pipes()

        proc = self._process
        temp_path = self._temp_path
        try:
            if temp_path is None or not temp_path.is_file() or temp_path.stat().st_size == 0:
                stderr_text = b"".join(self._stderr_chunks).decode("utf-8", errors="replace").strip()
                detail = "\n".join(stderr_text.splitlines()[-4:]) if stderr_text else ""
                code = proc.returncode if proc is not None else None
                raise LiveRecordError(
                    f"Live recording produced no media (exit={code})" + (f": {detail}" if detail else "")
                )

            if self.output_path.is_symlink():
                raise ValueError(f"Refusing to write to symlink output: {self.output_path}")
            if self.output_path.is_dir():
                raise ValueError(f"Output path is a directory: {self.output_path}")

            with temp_path.open("rb") as handle:
                os.fsync(handle.fileno())
            temp_path.chmod(0o644)

            if self.overwrite:
                os.replace(temp_path, self.output_path)
            else:
                os.link(temp_path, self.output_path, follow_symlinks=False)
                temp_path.unlink(missing_ok=True)
            self._temp_path = None

            final_path = self.output_path
            size_bytes = final_path.stat().st_size
            duration = _probe_duration(final_path, self.ffprobe_bin)
            canonical_path = ownership.canonical(final_path)
            file_ident = ownership.file_identity(canonical_path)
            checksum = _sha256_file(canonical_path)
            proof = ownership.FileProof(canonical_path, file_ident, checksum, created=True).verify()

            self._result = LiveRecordResult(
                output_path=final_path,
                bytes_written=size_bytes,
                duration_seconds=duration,
                stopped_reason=self._stopped_reason or "eof",
                proof=proof,
            )
            return self._result
        finally:
            if self._temp_path is not None:
                self._temp_path.unlink(missing_ok=True)
                self._temp_path = None

    def __enter__(self) -> LiveRecorder:
        return self.start()

    def __exit__(self, exc_type, exc, tb) -> None:
        if self._process is not None and self._result is None:
            if exc_type is not None:
                self._send_graceful_stop(reason="error", timeout=3.0)
                if self._watchdog_timer is not None:
                    self._watchdog_timer.cancel()
                if self._progress_thread is not None:
                    self._progress_thread.join(timeout=2.0)
                if self._stderr_thread is not None:
                    self._stderr_thread.join(timeout=2.0)
                self._close_pipes()
                if self._temp_path is not None:
                    self._temp_path.unlink(missing_ok=True)
                    self._temp_path = None
            else:
                self.stop()
