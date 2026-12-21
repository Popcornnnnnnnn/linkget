"""Offline unit tests for linkget.fastdl (G01)."""
from __future__ import annotations

import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import tempfile
import threading
import time
import unittest

from linkget import ownership
from linkget.fastdl import (
    DownloadCancelledError,
    FastDownloadError,
    ResumeMismatchError,
    download_file,
    redact_text,
    redact_url,
)

_RANGE_RE = re.compile(r"^bytes=(\d+)-(\d*)$")


class _MockFileState:
    def __init__(
        self,
        data: bytes,
        *,
        accept_ranges: bool = True,
        send_content_length: bool = True,
        etag: str | None = '"v1-etag"',
        last_modified: str | None = "Wed, 21 Oct 2020 07:28:00 GMT",
        reject_head: bool = False,
        slow_range_Predicate=None,
        slow_delay_per_chunk: float = 0.0,
        stall_after_bytes: int | None = None,
        stall_only_once: bool = False,
        stall_forever: bool = False,
        fail_status: int | None = None,
    ):
        self.data = data
        self.accept_ranges = accept_ranges
        self.send_content_length = send_content_length
        self.etag = etag
        self.last_modified = last_modified
        self.reject_head = reject_head
        self.slow_range_predicate = slow_range_Predicate
        self.slow_delay_per_chunk = slow_delay_per_chunk
        self.stall_after_bytes = stall_after_bytes
        self.stall_only_once = stall_only_once
        self.stall_forever = stall_forever
        self.fail_status = fail_status
        self.lock = threading.Lock()
        self.requests: list[tuple[str, str | None]] = []
        self.range_requests: list[tuple[int, int]] = []
        self.stall_count = 0
        self.shutdown_event = threading.Event()


def _start_server(state: _MockFileState) -> tuple[ThreadingHTTPServer, str]:
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format, *args):
            return

        def _common_headers(self):
            if state.etag is not None:
                self.send_header("ETag", state.etag)
            if state.last_modified is not None:
                self.send_header("Last-Modified", state.last_modified)
            if state.accept_ranges:
                self.send_header("Accept-Ranges", "bytes")
            self.send_header("Connection", "close")

        def do_HEAD(self):
            with state.lock:
                state.requests.append(("HEAD", self.headers.get("Range")))
            if state.fail_status is not None:
                self.send_response(state.fail_status)
                self.send_header("Content-Length", "0")
                self.send_header("Connection", "close")
                self.end_headers()
                return
            if state.reject_head:
                self.send_response(405)
                self.send_header("Content-Length", "0")
                self.send_header("Connection", "close")
                self.end_headers()
                return
            self.send_response(200)
            self._common_headers()
            if state.send_content_length:
                self.send_header("Content-Length", str(len(state.data)))
            self.end_headers()

        def do_GET(self):
            range_hdr = self.headers.get("Range")
            with state.lock:
                state.requests.append(("GET", range_hdr))
            if state.fail_status is not None:
                self.send_response(state.fail_status)
                self.send_header("Content-Length", "0")
                self.send_header("Connection", "close")
                self.end_headers()
                return

            total = len(state.data)
            if state.accept_ranges and range_hdr:
                match = _RANGE_RE.match(range_hdr.strip())
                if not match:
                    self.send_response(416)
                    self.send_header("Content-Length", "0")
                    self.send_header("Connection", "close")
                    self.end_headers()
                    return
                start = int(match.group(1))
                end = int(match.group(2)) if match.group(2) else total - 1
                if start >= total or end < start:
                    self.send_response(416)
                    self.send_header("Content-Length", "0")
                    self.send_header("Connection", "close")
                    self.end_headers()
                    return
                end = min(end, total - 1)
                with state.lock:
                    state.range_requests.append((start, end))
                payload = state.data[start : end + 1]
                self.send_response(206)
                self._common_headers()
                self.send_header("Content-Range", f"bytes {start}-{end}/{total}")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self._stream_payload(payload, start, end)
                return

            self.send_response(200)
            self._common_headers()
            if state.send_content_length:
                self.send_header("Content-Length", str(total))
            self.end_headers()
            self._stream_payload(state.data, 0, max(0, total - 1))

        def _stream_payload(self, payload: bytes, start: int, end: int):
            should_stall = False
            if state.stall_forever:
                should_stall = True
            elif state.stall_after_bytes is not None:
                with state.lock:
                    if not state.stall_only_once or state.stall_count == 0:
                        state.stall_count += 1
                        should_stall = True

            is_slow = bool(state.slow_range_predicate and state.slow_range_predicate(start, end))
            chunk_sz = 4096
            sent = 0
            try:
                while sent < len(payload):
                    if state.shutdown_event.is_set():
                        return
                    if should_stall and state.stall_after_bytes is not None and sent >= state.stall_after_bytes:
                        state.shutdown_event.wait(5.0)
                        return
                    if should_stall and state.stall_forever and sent == 0:
                        state.shutdown_event.wait(5.0)
                        return
                    piece = payload[sent : sent + chunk_sz]
                    self.wfile.write(piece)
                    self.wfile.flush()
                    sent += len(piece)
                    if is_slow and state.slow_delay_per_chunk > 0:
                        if state.shutdown_event.wait(state.slow_delay_per_chunk):
                            return
            except (BrokenPipeError, ConnectionResetError, OSError):
                return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    host, port = server.server_address
    return server, f"http://{host}:{port}/media.bin"


def _stop_server(server: ThreadingHTTPServer, state: _MockFileState) -> None:
    state.shutdown_event.set()
    server.shutdown()
    server.server_close()


class FastDlTests(unittest.TestCase):
    def test_multi_connection_range_and_fileproof(self):
        payload = os.urandom(512 * 1024 + 137)
        expected_sha = hashlib.sha256(payload).hexdigest()
        state = _MockFileState(payload)
        server, url = _start_server(state)
        try:
            with tempfile.TemporaryDirectory() as tmp:
                dest = Path(tmp) / "video.mp4"
                progress_events: list[tuple[int, int | None, float, int]] = []
                result = download_file(
                    url,
                    dest,
                    connections=4,
                    chunk_size=32 * 1024,
                    progress_callback=lambda d, t, s, a: progress_events.append((d, t, s, a)),
                    progress_interval=0.0,
                )
                self.assertEqual(result.total_bytes, len(payload))
                self.assertEqual(result.sha256, expected_sha)
                self.assertFalse(result.fallback_single_stream)
                self.assertGreaterEqual(len(state.range_requests), 4)
                self.assertEqual(dest.read_bytes(), payload)

                # Ownership proof contract verification
                self.assertIsInstance(result.proof, ownership.FileProof)
                self.assertTrue(result.proof.created)
                self.assertEqual(result.proof.sha256, expected_sha)
                self.assertEqual(result.proof.path, ownership.canonical(dest))
                result.proof.verify(fresh=True)

                # Sidecar artifacts cleaned up on success
                self.assertFalse(dest.with_name(dest.name + ".part").exists())
                self.assertFalse(dest.with_name(dest.name + ".part.json").exists())

                # Progress callback reported completion with 0 active workers
                self.assertTrue(progress_events)
                self.assertEqual(progress_events[-1][0], len(payload))
                self.assertEqual(progress_events[-1][1], len(payload))
                self.assertEqual(progress_events[-1][3], 0)
        finally:
            _stop_server(server, state)

    def test_dynamic_work_stealing_splits_slow_active_range(self):
        payload = bytes((i * 31) % 256 for i in range(384 * 1024))
        expected_sha = hashlib.sha256(payload).hexdigest()
        # Make only ranges starting at offset 0 slow so fast workers steal its tail.
        state = _MockFileState(
            payload,
            slow_range_Predicate=lambda s, _e: s == 0,
            slow_delay_per_chunk=0.03,
        )
        server, url = _start_server(state)
        try:
            with tempfile.TemporaryDirectory() as tmp:
                dest = Path(tmp) / "stolen.bin"
                result = download_file(
                    url,
                    dest,
                    connections=4,
                    chunk_size=16 * 1024,
                    min_split_size=8 * 1024,
                    min_speed_bps=0,
                    stall_timeout=5.0,
                )
                self.assertEqual(result.sha256, expected_sha)
                self.assertEqual(dest.read_bytes(), payload)
                self.assertGreaterEqual(result.work_steals, 1)
                result.proof.verify()
        finally:
            _stop_server(server, state)

    def test_fallback_single_stream_when_range_or_length_missing(self):
        payload = b"stream-fallback-data-" * 8000
        expected_sha = hashlib.sha256(payload).hexdigest()

        for accept_ranges, send_length in ((False, True), (True, False), (False, False)):
            state = _MockFileState(
                payload,
                accept_ranges=accept_ranges,
                send_content_length=send_length,
            )
            server, url = _start_server(state)
            try:
                with tempfile.TemporaryDirectory() as tmp:
                    dest = Path(tmp) / "fallback.bin"
                    result = download_file(url, dest, connections=6, chunk_size=16 * 1024)
                    self.assertTrue(result.fallback_single_stream)
                    self.assertEqual(result.connections_used, 1)
                    self.assertEqual(result.sha256, expected_sha)
                    self.assertEqual(dest.read_bytes(), payload)
                    result.proof.verify()
            finally:
                _stop_server(server, state)

    def test_head_405_falls_back_to_range_zero_probe(self):
        payload = os.urandom(128 * 1024)
        state = _MockFileState(payload, reject_head=True)
        server, url = _start_server(state)
        try:
            with tempfile.TemporaryDirectory() as tmp:
                dest = Path(tmp) / "nohead.bin"
                result = download_file(url, dest, connections=4, chunk_size=16 * 1024)
                self.assertFalse(result.fallback_single_stream)
                self.assertEqual(dest.read_bytes(), payload)
                result.proof.verify()
        finally:
            _stop_server(server, state)

    def test_stall_watchdog_rotates_to_candidate_url_and_resumes_offset(self):
        payload = bytes((i * 17 + 3) % 256 for i in range(192 * 1024))
        expected_sha = hashlib.sha256(payload).hexdigest()

        # Primary server sends 8KB and stalls; backup server serves full range cleanly.
        primary_state = _MockFileState(payload, stall_after_bytes=8192)
        backup_state = _MockFileState(payload)
        primary_srv, primary_url = _start_server(primary_state)
        backup_srv, backup_url = _start_server(backup_state)
        try:
            with tempfile.TemporaryDirectory() as tmp:
                dest = Path(tmp) / "failover.bin"
                result = download_file(
                    primary_url,
                    dest,
                    candidate_urls=[backup_url],
                    connections=2,
                    chunk_size=8 * 1024,
                    stall_timeout=0.35,
                    min_speed_bps=0,
                    watchdog_interval=0.05,
                    max_retries=6,
                )
                self.assertEqual(result.sha256, expected_sha)
                self.assertEqual(dest.read_bytes(), payload)
                self.assertGreaterEqual(result.failovers, 1)
                # Backup server must have served resumed non-zero offset ranges.
                self.assertTrue(backup_state.range_requests)
                self.assertTrue(any(start > 0 for start, _ in backup_state.range_requests))
                result.proof.verify()
        finally:
            _stop_server(primary_srv, primary_state)
            _stop_server(backup_srv, backup_state)

    def test_pause_cancel_and_durable_resume_across_restarts(self):
        payload = bytes((i * 13) % 256 for i in range(256 * 1024))
        expected_sha = hashlib.sha256(payload).hexdigest()
        # Slow down slightly so cancellation happens mid-download with partial bytes saved.
        state = _MockFileState(
            payload,
            slow_range_Predicate=lambda _s, _e: True,
            slow_delay_per_chunk=0.015,
        )
        server, url = _start_server(state)
        try:
            with tempfile.TemporaryDirectory() as tmp:
                dest = Path(tmp) / "resumable.bin"
                part_path = dest.with_name(dest.name + ".part")
                meta_path = dest.with_name(dest.name + ".part.json")

                cancel = threading.Event()

                def on_progress(downloaded, total, _speed, _active):
                    if downloaded >= 24 * 1024:
                        cancel.set()

                with self.assertRaises(DownloadCancelledError):
                    download_file(
                        url,
                        dest,
                        connections=2,
                        chunk_size=8 * 1024,
                        cancel_event=cancel,
                        progress_callback=on_progress,
                        progress_interval=0.0,
                        min_speed_bps=0,
                    )

                self.assertFalse(dest.exists())
                self.assertTrue(part_path.exists())
                self.assertTrue(meta_path.exists())
                meta = json.loads(meta_path.read_text(encoding="utf-8"))
                self.assertGreater(meta["completed_bytes"], 0)
                self.assertLess(meta["completed_bytes"], len(payload))

                # Speed up server for resume run and clear recorded ranges.
                state.slow_delay_per_chunk = 0.0
                with state.lock:
                    state.range_requests.clear()

                resumed = download_file(
                    url,
                    dest,
                    connections=2,
                    chunk_size=8 * 1024,
                    resume=True,
                )
                self.assertEqual(resumed.sha256, expected_sha)
                self.assertEqual(dest.read_bytes(), payload)
                self.assertEqual(resumed.resumed_bytes, meta["completed_bytes"])
                self.assertFalse(part_path.exists())
                self.assertFalse(meta_path.exists())
                resumed.proof.verify()
        finally:
            _stop_server(server, state)

    def test_resume_mismatch_preserves_old_part_on_etag_size_or_local_change(self):
        payload = bytes((i * 29) % 256 for i in range(128 * 1024))
        state = _MockFileState(
            payload,
            etag='"etag-v1"',
            last_modified="Wed, 21 Oct 2020 07:28:00 GMT",
            slow_range_Predicate=lambda _s, _e: True,
            slow_delay_per_chunk=0.015,
        )
        server, url = _start_server(state)
        try:
            with tempfile.TemporaryDirectory() as tmp:
                dest = Path(tmp) / "protected.bin"
                part_path = dest.with_name(dest.name + ".part")
                meta_path = dest.with_name(dest.name + ".part.json")
                cancel = threading.Event()

                def stop_early(downloaded, _total, _speed, _active):
                    if downloaded >= 16 * 1024:
                        cancel.set()

                with self.assertRaises(DownloadCancelledError):
                    download_file(
                        url,
                        dest,
                        connections=2,
                        chunk_size=8 * 1024,
                        cancel_event=cancel,
                        progress_callback=stop_early,
                        progress_interval=0.0,
                        min_speed_bps=0,
                    )

                original_part_bytes = part_path.read_bytes()
                original_meta_text = meta_path.read_text(encoding="utf-8")

                # 1. Remote ETag changed -> refuse resume and keep old .part + .part.json
                state.etag = '"etag-v2"'
                with self.assertRaises(ResumeMismatchError):
                    download_file(url, dest, connections=2, resume=True)
                self.assertEqual(part_path.read_bytes(), original_part_bytes)
                self.assertEqual(meta_path.read_text(encoding="utf-8"), original_meta_text)
                state.etag = '"etag-v1"'

                # 2. Remote Last-Modified changed -> refuse resume
                state.last_modified = "Thu, 22 Oct 2020 07:28:00 GMT"
                with self.assertRaises(ResumeMismatchError):
                    download_file(url, dest, connections=2, resume=True)
                self.assertTrue(part_path.exists() and meta_path.exists())
                state.last_modified = "Wed, 21 Oct 2020 07:28:00 GMT"

                # 3. Remote Content-Length changed -> refuse resume
                state.data = payload + b"extra"
                with self.assertRaises(ResumeMismatchError):
                    download_file(url, dest, connections=2, resume=True)
                self.assertTrue(part_path.exists() and meta_path.exists())
                state.data = payload

                # 4. Local .part mutated in-place -> digest check refuses resume and preserves file
                meta = json.loads(original_meta_text)
                first_offset = meta["completed_ranges"][0][0]
                with part_path.open("r+b") as handle:
                    handle.seek(first_offset)
                    orig_byte = handle.read(1)
                    handle.seek(first_offset)
                    handle.write(bytes([orig_byte[0] ^ 0xFF]))
                with self.assertRaises(ResumeMismatchError):
                    download_file(url, dest, connections=2, resume=True)
                self.assertTrue(part_path.exists() and meta_path.exists())

                # 5. Orphaned .part without .part.json -> refuse resume and preserve .part
                orphan_dest = Path(tmp) / "orphan.bin"
                orphan_part = orphan_dest.with_name(orphan_dest.name + ".part")
                orphan_part.write_bytes(b"keep-me")
                with self.assertRaises(ResumeMismatchError):
                    download_file(url, orphan_dest, connections=2, resume=True)
                self.assertEqual(orphan_part.read_bytes(), b"keep-me")
        finally:
            _stop_server(server, state)

    def test_redaction_and_validation_and_overwrite_guard(self):
        raw = "https://alice:s3cr3t@cdn.example.com/v.mp4?id=42&token=abc123&upsig=deadbeef&format=mp4"
        redacted = redact_url(raw)
        self.assertNotIn("s3cr3t", redacted)
        self.assertNotIn("abc123", redacted)
        self.assertNotIn("deadbeef", redacted)
        self.assertIn("id=42", redacted)
        self.assertIn("format=mp4", redacted)
        self.assertIn("token=REDACTED", redacted)
        self.assertNotIn("abc123", redact_text(f"failed fetching {raw}"))

        with self.assertRaises(ValueError):
            download_file("http://127.0.0.1:9/x", Path("/tmp/unused"), connections=0)
        with self.assertRaises(ValueError):
            download_file("http://127.0.0.1:9/x", Path("/tmp/unused"), connections=33)

        # Pre-cancelled event raises immediately without network calls
        cancel = threading.Event()
        cancel.set()
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(DownloadCancelledError):
                download_file("http://127.0.0.1:1/never", Path(tmp) / "x.bin", cancel_event=cancel)
            with self.assertRaises(ValueError):
                download_file("http://127.0.0.1:1/never", Path(tmp), overwrite=True)
            link_dest = Path(tmp) / "link.bin"
            link_dest.symlink_to(Path(tmp) / "target.bin")
            with self.assertRaises(ValueError):
                download_file("http://127.0.0.1:1/never", link_dest, overwrite=True)

        # Existing destination refused unless overwrite=True
        payload = b"new-content-payload" * 64
        state = _MockFileState(payload)
        server, url = _start_server(state)
        try:
            with tempfile.TemporaryDirectory() as tmp:
                dest = Path(tmp) / "existing.bin"
                dest.write_bytes(b"original")
                with self.assertRaises(FileExistsError):
                    download_file(url, dest, connections=2, overwrite=False)
                self.assertEqual(dest.read_bytes(), b"original")

                res = download_file(url, dest, connections=2, overwrite=True)
                self.assertEqual(dest.read_bytes(), payload)
                res.proof.verify(fresh=True)

                # Error messages redact sensitive query parameters
                bad_url = url.replace("/media.bin", "/missing?token=topsecret999&upsig=zzz888")
                with self.assertRaises(FastDownloadError) as ctx:
                    download_file("http://127.0.0.1:1/fail?token=topsecret999&upsig=zzz888", Path(tmp) / "err.bin", timeout=0.5)
                self.assertNotIn("topsecret999", str(ctx.exception))
                self.assertNotIn("zzz888", str(ctx.exception))
                self.assertIn("REDACTED", redact_url(bad_url))
        finally:
            _stop_server(server, state)

    def test_slow_speed_watchdog_drops_slow_worker_and_fails_over(self):
        payload = bytes((i * 7 + 5) % 256 for i in range(128 * 1024))
        expected_sha = hashlib.sha256(payload).hexdigest()
        # Primary drips 4KB every 0.12s (~33 KB/s), below min_speed_bps=256 KB/s.
        slow_primary = _MockFileState(
            payload,
            slow_range_Predicate=lambda _s, _e: True,
            slow_delay_per_chunk=0.12,
        )
        fast_backup = _MockFileState(payload)
        p_srv, p_url = _start_server(slow_primary)
        b_srv, b_url = _start_server(fast_backup)
        try:
            with tempfile.TemporaryDirectory() as tmp:
                dest = Path(tmp) / "slow_failover.bin"
                result = download_file(
                    p_url,
                    dest,
                    candidate_urls=[b_url],
                    connections=2,
                    chunk_size=8 * 1024,
                    stall_timeout=5.0,
                    min_speed_bps=256 * 1024,
                    slow_grace_seconds=0.2,
                    watchdog_interval=0.05,
                    max_retries=6,
                )
                self.assertEqual(result.sha256, expected_sha)
                self.assertEqual(dest.read_bytes(), payload)
                self.assertGreaterEqual(result.failovers, 1)
                self.assertTrue(fast_backup.range_requests)
                result.proof.verify()
        finally:
            _stop_server(p_srv, slow_primary)
            _stop_server(b_srv, fast_backup)

    def test_zero_byte_file_finalizes_with_valid_fileproof(self):
        state = _MockFileState(b"")
        server, url = _start_server(state)
        try:
            with tempfile.TemporaryDirectory() as tmp:
                dest = Path(tmp) / "empty.bin"
                result = download_file(url, dest, connections=4)
                self.assertEqual(result.total_bytes, 0)
                self.assertEqual(dest.read_bytes(), b"")
                self.assertEqual(result.sha256, hashlib.sha256(b"").hexdigest())
                result.proof.verify(fresh=True)
        finally:
            _stop_server(server, state)

    def test_probe_503_fails_over_to_healthy_backup_and_starts_workers_there(self):
        payload = bytes((i * 23 + 11) % 256 for i in range(128 * 1024))
        expected_sha = hashlib.sha256(payload).hexdigest()

        dead_primary = _MockFileState(b"", fail_status=503)
        healthy_backup = _MockFileState(payload)
        p_srv, p_url = _start_server(dead_primary)
        b_srv, b_url = _start_server(healthy_backup)
        try:
            with tempfile.TemporaryDirectory() as tmp:
                dest = Path(tmp) / "probe_failover.bin"
                result = download_file(
                    p_url,
                    dest,
                    candidate_urls=[b_url],
                    connections=4,
                    chunk_size=16 * 1024,
                )
                self.assertEqual(result.sha256, expected_sha)
                self.assertEqual(dest.read_bytes(), payload)
                self.assertEqual(result.failovers, 1)
                self.assertEqual(result.url, b_url)
                # Dead primary should only have seen the initial HEAD probe, never worker GETs.
                self.assertEqual([method for method, _ in dead_primary.requests], ["HEAD"])
                self.assertGreaterEqual(len(healthy_backup.range_requests), 4)
                result.proof.verify(fresh=True)
        finally:
            _stop_server(p_srv, dead_primary)
            _stop_server(b_srv, healthy_backup)


if __name__ == "__main__":
    unittest.main()
