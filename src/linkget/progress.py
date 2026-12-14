"""Read-only download measurements, separate from durable transfer receipts."""
from collections import deque
from contextvars import ContextVar
import json
import os
import re
import sys
import time

_current = ContextVar("download_meter", default=None)


def plan(count):
    """Capture this activity before adapters hand transfers to worker threads."""
    meter = _current.get()
    if meter:
        meter.files = count

    def expect(response):
        if meter and count == 1:
            length = str(response.headers.get("Content-Length", ""))
            if re.fullmatch(r"[1-9][0-9]{0,17}", length):
                meter.total = int(length)
    return expect


class Meter:
    def __init__(self, log=None, source=None):
        self.source = source
        self.samples = deque(maxlen=6)
        self.speed = 0
        self.log = log
        self.total = None
        self.files = None

    def __enter__(self):
        self.token = _current.set(self)
        return self

    def __exit__(self, *exc):
        _current.reset(self.token)

    def configure(self, engine, command):
        # Sample only numeric markers in the already-open, pinned log. Keep
        # engine URLs, filenames and diagnostics out of the progress channel.
        if engine == "yt-dlp" and "--no-progress" in command:
            command[1:1] = ["--newline", "--progress-delta", "0.3", "--progress-template",
                            "download:LG-P %(progress.downloaded_bytes)s %(progress.total_bytes)s"]
            command.remove("--no-progress")
        elif engine == "gallery-dl":
            mode = {"start": "\nLG-P 0 0\n", "success": "{}\n", "skip": "# {}\n",
                    "progress": "\nLG-P 0 0\n", "progress-total": "\nLG-P {3} 100\n"}
            command[1:1] = ["-o", "output.mode=" + json.dumps(mode), "-o", "downloader.http.progress=0.25"]

    def observe(self, size):
        now = time.monotonic()
        if self.samples and size < self.samples[-1][1]:
            self.samples.clear()
        self.samples.append((now, size))
        start, baseline = self.samples[0]
        self.speed = int((size - baseline) / (now - start)) if now - start >= 0.5 else 0

    def percent(self, size, complete):
        if self.total:
            return min(99, size * 100 // self.total)
        if self.files and self.files > 1:
            return min(99, complete * 100 // self.files)
        if self.log is not None:
            try:
                fd = self.log.fileno()
                tail = os.pread(fd, 4096, max(0, os.fstat(fd).st_size - 4096))
            except (OSError, ValueError):
                return None
            matches = re.findall(rb"^LG-P (\d{1,18}) (\d{1,18}|NA)\r?\n", tail, re.M)
            if matches:
                current, total = matches[-1]
                if total.isdigit() and int(total):
                    return min(99, int(current) * 100 // int(total))
        return None


def bar(percent, width=12):
    if percent is None:
        offset = int(time.monotonic() * 5) % (2 * (width - 2))
        offset = min(offset, 2 * (width - 2) - offset)
        return "░" * offset + "██" + "░" * (width - 2 - offset)
    filled = percent * width // 100
    return "█" * filled + "░" * (width - filled) + f" {percent}%"


def enabled():
    return os.environ.get("LINKGET_PROGRESS") == "1"


def emit(journal, phase, size=0, percent=None, meter=None):
    rows = journal.data["items"]
    done = sum(row["status"] == "completed" for row in rows)
    if len(rows) > 1:
        percent = done * 100 // len(rows)
    event = dict(id=journal.identifier, phase=phase, bytes=size, percent=percent, done=done, total=len(rows))
    if meter:
        event.update(source=meter.source, speed=meter.speed)
    try:
        print("linkget-progress " + json.dumps(event), file=sys.stderr, flush=True)
    except OSError:
        pass
