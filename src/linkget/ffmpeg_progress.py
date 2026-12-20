"""Real-time FFmpeg progress parser and exponentially smoothed ETA runner."""
from __future__ import annotations

from dataclasses import dataclass
import math
import os
import re
import selectors
import signal
import subprocess
import threading
import time
from typing import Any, Callable, Sequence


_CLOCK_RE = re.compile(r"^\s*(\d+):(\d{2}):(\d{2}(?:\.\d+)?)\s*$")
_SPEED_RE = re.compile(r"^\s*(\d+(?:\.\d+)?)x\s*$", re.IGNORECASE)
_BITRATE_RE = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*([kKmMgG]?bits/s)\s*$")


class FfmpegCancelledError(RuntimeError):
    """Raised when an FFmpeg process is cancelled via cancel_event."""


@dataclass(frozen=True)
class FfmpegProgress:
    """Snapshot of real-time FFmpeg processing progress and smoothed ETA."""

    phase: str
    percent: float | None
    out_time_seconds: float
    total_duration_seconds: float | None
    speed_x: float | None
    bitrate_kbps: float | None
    eta_seconds: float | None
    done: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "phase": self.phase,
            "percent": self.percent,
            "out_time_seconds": self.out_time_seconds,
            "total_duration_seconds": self.total_duration_seconds,
            "speed_x": self.speed_x,
            "bitrate_kbps": self.bitrate_kbps,
            "eta_seconds": self.eta_seconds,
            "done": self.done,
        }


def parse_progress_line(key: str, value: str) -> tuple[str, Any] | None:
    """Parse a single key/value pair from FFmpeg `-progress pipe:1` output."""
    k = (key or "").strip()
    v = (value or "").strip()
    if not k:
        return None
    if not v or v.upper() == "N/A":
        return (k, None)

    if k in {"out_time_us", "out_time_ms"}:
        # FFmpeg emits microseconds for both out_time_us and out_time_ms.
        try:
            micros = int(v)
        except ValueError:
            return (k, None)
        return ("out_time_seconds", max(0.0, micros / 1_000_000.0))

    if k == "out_time":
        match = _CLOCK_RE.fullmatch(v)
        if not match:
            return ("out_time_seconds", None)
        hrs, mins, secs = int(match.group(1)), int(match.group(2)), float(match.group(3))
        total = hrs * 3600.0 + mins * 60.0 + secs
        return ("out_time_seconds", max(0.0, total) if math.isfinite(total) else None)

    if k == "speed":
        match = _SPEED_RE.fullmatch(v)
        if not match:
            return ("speed_x", None)
        val = float(match.group(1))
        return ("speed_x", val if math.isfinite(val) and val > 0 else None)

    if k == "bitrate":
        match = _BITRATE_RE.fullmatch(v)
        if not match:
            return ("bitrate_kbps", None)
        amount = float(match.group(1))
        unit = match.group(2).lower()
        if not math.isfinite(amount) or amount < 0:
            return ("bitrate_kbps", None)
        if unit == "kbits/s":
            return ("bitrate_kbps", round(amount, 2))
        if unit == "mbits/s":
            return ("bitrate_kbps", round(amount * 1000.0, 2))
        if unit == "gbits/s":
            return ("bitrate_kbps", round(amount * 1_000_000.0, 2))
        return ("bitrate_kbps", round(amount / 1000.0, 2))

    if k in {"frame", "total_size", "dup_frames", "drop_frames"}:
        try:
            return (k, int(v))
        except ValueError:
            return (k, None)

    if k == "fps":
        try:
            val = float(v)
            return ("fps", val if math.isfinite(val) and val >= 0 else None)
        except ValueError:
            return ("fps", None)

    if k == "progress":
        return ("progress", v.lower())

    return (k, v)


def parse_progress_raw_line(line: str) -> tuple[str, Any] | None:
    """Split a raw `key=value` line from FFmpeg progress output and parse it."""
    if not line or "=" not in line:
        return None
    key, value = line.split("=", 1)
    return parse_progress_line(key, value)


class EtaSmoother:
    """Exponential moving average speed/ETA estimator for streaming progress."""

    def __init__(self, *, alpha: float = 0.3) -> None:
        if not (0.0 < alpha <= 1.0):
            raise ValueError("EMA smoothing alpha must be in (0, 1].")
        self._alpha = float(alpha)
        self._ema_speed: float | None = None
        self._last_wall: float | None = None
        self._last_out: float | None = None

    def update(
        self,
        *,
        out_time_seconds: float,
        total_duration_seconds: float | None,
        reported_speed_x: float | None = None,
        now: float | None = None,
        done: bool = False,
    ) -> tuple[float | None, float | None, float | None]:
        """Return (percent, smoothed_speed_x, eta_seconds)."""
        wall = time.monotonic() if now is None else float(now)
        instant_speed: float | None = None
        if reported_speed_x is not None and math.isfinite(reported_speed_x) and reported_speed_x > 0:
            instant_speed = float(reported_speed_x)
        elif self._last_wall is not None and self._last_out is not None:
            dt = wall - self._last_wall
            dout = out_time_seconds - self._last_out
            if dt > 0.05 and dout > 0:
                instant_speed = dout / dt

        self._last_wall = wall
        self._last_out = out_time_seconds

        if instant_speed is not None and math.isfinite(instant_speed) and instant_speed > 0:
            if self._ema_speed is None:
                self._ema_speed = instant_speed
            else:
                self._ema_speed = self._alpha * instant_speed + (1.0 - self._alpha) * self._ema_speed

        if done:
            return 100.0, (round(self._ema_speed, 3) if self._ema_speed else None), 0.0

        if total_duration_seconds is None or not math.isfinite(total_duration_seconds) or total_duration_seconds <= 0:
            return None, (round(self._ema_speed, 3) if self._ema_speed else None), None

        raw_pct = (max(0.0, out_time_seconds) / total_duration_seconds) * 100.0
        percent = round(min(99.9, max(0.0, raw_pct)), 1)
        remaining = max(0.0, total_duration_seconds - max(0.0, out_time_seconds))
        eta: float | None = None
        if self._ema_speed is not None and self._ema_speed > 0:
            eta = round(remaining / self._ema_speed, 2)
        return percent, (round(self._ema_speed, 3) if self._ema_speed else None), eta


def inject_progress_flags(cmd: Sequence[str]) -> list[str]:
    """Return a copy of an ffmpeg command with `-nostdin -nostats -progress pipe:1`."""
    if not cmd:
        raise ValueError("FFmpeg command must be non-empty.")
    args = [str(part) for part in cmd]
    injected: list[str] = [args[0]]
    rest = args[1:]
    if "-nostdin" not in rest:
        injected.append("-nostdin")
    if "-nostats" not in rest:
        injected.append("-nostats")
    if "-progress" not in rest:
        injected.extend(["-progress", "pipe:1"])
    injected.extend(rest)
    return injected


def _apply_low_priority(pid: int) -> None:
    if not hasattr(os, "setpriority"):
        return
    try:
        os.setpriority(os.PRIO_PGRP, pid, 10)
    except OSError:
        try:
            os.setpriority(os.PRIO_PROCESS, pid, 10)
        except OSError:
            pass


def _terminate_process_group(proc: subprocess.Popen[Any]) -> None:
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
        proc.wait(timeout=2.5)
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


def run_ffmpeg_with_progress(
    cmd: Sequence[str],
    *,
    total_duration_seconds: float | None = None,
    phase: str = "processing",
    on_progress: Callable[[FfmpegProgress], None] | None = None,
    cancel_event: threading.Event | None = None,
    low_priority: bool = True,
    timeout: float | None = None,
) -> FfmpegProgress:
    """Run FFmpeg with `-progress pipe:1 -nostats`, smoothed ETA callbacks, and cancellation."""
    full_cmd = inject_progress_flags(cmd)
    if cancel_event is not None and cancel_event.is_set():
        raise FfmpegCancelledError("FFmpeg task cancelled before start.")

    valid_total: float | None = None
    if total_duration_seconds is not None and not isinstance(total_duration_seconds, bool):
        val = float(total_duration_seconds)
        if math.isfinite(val) and val > 0:
            valid_total = val

    proc = subprocess.Popen(
        full_cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        stdin=subprocess.DEVNULL,
        start_new_session=True,
    )
    if low_priority:
        _apply_low_priority(proc.pid)

    stderr_chunks: list[bytes] = []
    stderr_limit = 65_536

    def _drain_stderr() -> None:
        assert proc.stderr is not None
        collected = 0
        try:
            while True:
                chunk = proc.stderr.read(4096)
                if not chunk:
                    break
                if collected < stderr_limit:
                    stderr_chunks.append(chunk[: stderr_limit - collected])
                    collected += len(chunk)
        finally:
            try:
                proc.stderr.close()
            except OSError:
                pass

    stderr_thread = threading.Thread(target=_drain_stderr, daemon=True)
    stderr_thread.start()

    smoother = EtaSmoother()
    started = time.monotonic()
    state: dict[str, Any] = {
        "out_time_seconds": 0.0,
        "speed_x": None,
        "bitrate_kbps": None,
    }
    last_emitted: FfmpegProgress | None = None
    buf = b""

    def emit(done: bool) -> FfmpegProgress:
        nonlocal last_emitted
        out_sec = float(state.get("out_time_seconds") or 0.0)
        pct, speed, eta = smoother.update(
            out_time_seconds=out_sec,
            total_duration_seconds=valid_total,
            reported_speed_x=state.get("speed_x"),
            done=done,
        )
        snap = FfmpegProgress(
            phase=phase,
            percent=pct,
            out_time_seconds=round(out_sec, 3),
            total_duration_seconds=valid_total,
            speed_x=speed,
            bitrate_kbps=state.get("bitrate_kbps"),
            eta_seconds=eta,
            done=done,
        )
        last_emitted = snap
        if on_progress is not None:
            on_progress(snap)
        return snap

    assert proc.stdout is not None
    sel = selectors.DefaultSelector()
    sel.register(proc.stdout, selectors.EVENT_READ)
    try:
        while True:
            if cancel_event is not None and cancel_event.is_set():
                _terminate_process_group(proc)
                raise FfmpegCancelledError("FFmpeg task cancelled.")
            if timeout is not None and (time.monotonic() - started) >= timeout:
                _terminate_process_group(proc)
                raise subprocess.TimeoutExpired(full_cmd, timeout)

            ready = sel.select(timeout=0.1)
            if not ready:
                if proc.poll() is not None:
                    break
                continue

            chunk = os.read(proc.stdout.fileno(), 4096)
            if not chunk:
                break
            buf += chunk
            while b"\n" in buf:
                raw_line, buf = buf.split(b"\n", 1)
                parsed = parse_progress_raw_line(raw_line.decode("utf-8", errors="replace").strip())
                if parsed is None:
                    continue
                key, value = parsed
                if key == "out_time_seconds" and value is not None:
                    state["out_time_seconds"] = value
                elif key == "speed_x":
                    state["speed_x"] = value
                elif key == "bitrate_kbps":
                    state["bitrate_kbps"] = value
                elif key == "progress":
                    if value == "continue":
                        emit(done=False)
                    elif value == "end":
                        emit(done=True)

        # Drain any trailing unterminated line.
        if buf.strip():
            parsed = parse_progress_raw_line(buf.decode("utf-8", errors="replace").strip())
            if parsed and parsed[0] == "progress" and parsed[1] == "end":
                emit(done=True)

        returncode = proc.wait()
        stderr_thread.join(timeout=2.0)
        if returncode != 0:
            err_text = b"".join(stderr_chunks).decode("utf-8", errors="replace").strip()
            lines = err_text.splitlines()
            detail = lines[-1] if lines else f"ffmpeg exited with code {returncode}."
            raise RuntimeError(detail)

        if last_emitted is None or not last_emitted.done:
            return emit(done=True)
        return last_emitted
    finally:
        sel.close()
        try:
            proc.stdout.close()
        except OSError:
            pass
        if proc.poll() is None:
            _terminate_process_group(proc)
        stderr_thread.join(timeout=1.0)
