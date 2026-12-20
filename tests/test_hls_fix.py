"""Offline unit tests for linkget.hls_fix (G03)."""
from __future__ import annotations

import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import tempfile
import threading
import unittest

from linkget import ownership
from linkget.hls_fix import (
    HlsCancelledError,
    HlsIncompleteError,
    HlsPlaylistError,
    build_ytdlp_fragment_args,
    fetch_hls_segments,
    parse_m3u8,
    select_best_variant,
)


class _HlsMockServer:
    def __init__(self, payloads: dict[str, bytes], behaviors: dict[str, list[str]] | None = None):
        self.payloads = dict(payloads)
        # behaviors[path] is a queue of actions per request: "ok", "hang", "partial_hang", "truncate", "503", "404"
        self.behaviors = {k: list(v) for k, v in (behaviors or {}).items()}
        self.lock = threading.Lock()
        self.hits: dict[str, int] = {}
        self.shutdown_event = threading.Event()
        self.server: ThreadingHTTPServer | None = None
        self.base_url = ""

    def start(self) -> str:
        mock = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, format, *args):
                return

            def do_GET(self):
                path = self.path.split("?", 1)[0]
                with mock.lock:
                    mock.hits[path] = mock.hits.get(path, 0) + 1
                    queue = mock.behaviors.get(path)
                    action = queue.pop(0) if queue else "ok"

                if action == "hang":
                    mock.shutdown_event.wait(5.0)
                    return
                if action in {"503", "404"}:
                    self.send_response(int(action))
                    self.send_header("Content-Length", "0")
                    self.send_header("Connection", "close")
                    self.end_headers()
                    return

                data = mock.payloads.get(path)
                if data is None:
                    self.send_response(404)
                    self.send_header("Content-Length", "0")
                    self.send_header("Connection", "close")
                    self.end_headers()
                    return

                range_hdr = self.headers.get("Range")
                if range_hdr and range_hdr.startswith("bytes=") and action != "ignore_range":
                    start_s, end_s = range_hdr[6:].split("-", 1)
                    start = int(start_s)
                    end = int(end_s) if end_s else len(data) - 1
                    body = data[start : end + 1]
                    self.send_response(206)
                    self.send_header("Content-Range", f"bytes {start}-{end}/{len(data)}")
                    self.send_header("Content-Length", str(len(body)))
                    self.send_header("Connection", "close")
                    self.end_headers()
                    try:
                        self.wfile.write(body)
                        self.wfile.flush()
                    except (BrokenPipeError, ConnectionResetError, OSError):
                        return
                    return

                self.send_response(200)
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Connection", "close")
                self.end_headers()
                try:
                    if action == "partial_hang":
                        half = max(1, len(data) // 2)
                        self.wfile.write(data[:half])
                        self.wfile.flush()
                        mock.shutdown_event.wait(5.0)
                        return
                    if action == "truncate":
                        half = max(1, len(data) // 2)
                        self.wfile.write(data[:half])
                        self.wfile.flush()
                        return
                    self.wfile.write(data)
                    self.wfile.flush()
                except (BrokenPipeError, ConnectionResetError, OSError):
                    return

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        thread.start()
        host, port = self.server.server_address
        self.base_url = f"http://{host}:{port}"
        return self.base_url

    def stop(self) -> None:
        self.shutdown_event.set()
        if self.server is not None:
            self.server.shutdown()
            self.server.server_close()


class HlsFixTests(unittest.TestCase):
    def test_build_ytdlp_fragment_args_defaults_and_validation(self):
        defaults = build_ytdlp_fragment_args()
        self.assertEqual(
            defaults,
            [
                "--concurrent-fragments",
                "8",
                "--fragment-retries",
                "10",
                "--retries",
                "10",
                "--socket-timeout",
                "20",
                "--retry-sleep",
                "fragment:exp=1:20",
                "--abort-on-unavailable-fragments",
            ],
        )

        custom = build_ytdlp_fragment_args(
            fragment_threads=4,
            retries=6,
            socket_timeout=12.5,
            retry_sleep_fragment="exp=2:16",
            abort_on_unavailable_fragments=False,
        )
        self.assertIn("4", custom)
        self.assertIn("6", custom)
        self.assertIn("12.5", custom)
        self.assertNotIn("--abort-on-unavailable-fragments", custom)

        with self.assertRaises(ValueError):
            build_ytdlp_fragment_args(fragment_threads=0)
        with self.assertRaises(ValueError):
            build_ytdlp_fragment_args(fragment_threads=33)
        with self.assertRaises(ValueError):
            build_ytdlp_fragment_args(retries=-1)
        with self.assertRaises(ValueError):
            build_ytdlp_fragment_args(socket_timeout=0)
        with self.assertRaises(ValueError):
            build_ytdlp_fragment_args(retry_sleep_fragment="--exec evil")

    def test_parse_m3u8_media_and_master_playlists(self):
        media_text = "\ufeff#EXTM3U\n" \
            "#EXT-X-VERSION:7\n" \
            "#EXT-X-TARGETDURATION:6\n" \
            "#EXT-X-MEDIA-SEQUENCE:10\n" \
            "#EXT-X-PLAYLIST-TYPE:VOD\n" \
            '#EXT-X-MAP:URI="init/segment.mp4"\n' \
            '#EXT-X-KEY:METHOD=AES-128,URI="keys/k.key?a=1,b=2",IV=0x0001\n' \
            "#EXTINF:5.5,seg zero\n" \
            "#EXT-X-BYTERANGE:100@0\n" \
            "media.m4s\n" \
            "#EXT-X-DISCONTINUITY\n" \
            "#EXTINF:6.0,\n" \
            "#EXT-X-BYTERANGE:150\n" \
            "media.m4s\n" \
            "#EXT-X-ENDLIST\n"

        playlist = parse_m3u8(media_text, base_url="https://cdn.example.com/hls/index.m3u8")
        self.assertFalse(playlist.is_master)
        self.assertEqual(playlist.version, 7)
        self.assertEqual(playlist.target_duration, 6.0)
        self.assertEqual(playlist.media_sequence, 10)
        self.assertEqual(playlist.playlist_type, "VOD")
        self.assertTrue(playlist.endlist)
        self.assertEqual(playlist.init_map_uri, "https://cdn.example.com/hls/init/segment.mp4")
        self.assertEqual(len(playlist.segments), 2)

        s0, s1 = playlist.segments
        self.assertEqual(s0.sequence, 10)
        self.assertEqual(s0.duration, 5.5)
        self.assertEqual(s0.title, "seg zero")
        self.assertEqual(s0.uri, "https://cdn.example.com/hls/media.m4s")
        self.assertIsNotNone(s0.byte_range)
        self.assertEqual((s0.byte_range.offset, s0.byte_range.length), (0, 100))
        self.assertIsNotNone(s0.key)
        self.assertEqual(s0.key.uri, "https://cdn.example.com/hls/keys/k.key?a=1,b=2")

        self.assertEqual(s1.sequence, 11)
        self.assertTrue(s1.discontinuity)
        self.assertEqual((s1.byte_range.offset, s1.byte_range.length), (100, 150))

        master_text = (
            "#EXTM3U\n"
            '#EXT-X-STREAM-INF:BANDWIDTH=800000,RESOLUTION=640x360,CODECS="avc1.4d401f"\n'
            "low/index.m3u8\n"
            '#EXT-X-STREAM-INF:BANDWIDTH=3500000,RESOLUTION=1920x1080,FRAME-RATE=60.0\n'
            "high/index.m3u8\n"
        )
        master = parse_m3u8(master_text, base_url="https://cdn.example.com/root/master.m3u8")
        self.assertTrue(master.is_master)
        self.assertEqual(len(master.variants), 2)
        best = select_best_variant(master)
        self.assertEqual(best.bandwidth, 3500000)
        self.assertEqual(best.uri, "https://cdn.example.com/root/high/index.m3u8")

        with self.assertRaises(HlsPlaylistError):
            parse_m3u8("not a playlist")
        with self.assertRaises(HlsPlaylistError):
            parse_m3u8("")

    def test_tail_segment_stall_recovery_and_master_merge_with_fileproof(self):
        # 20 segments: 0..18 succeed immediately; segment 19 (95%+ tail) hangs mid-body on attempt 1,
        # gets truncated on attempt 2, and succeeds on attempt 3.
        num_segments = 20
        init_bytes = b"INIT-MP4-HEADER-"
        seg_chunks = [f"SEG-{i:02d}-".encode() + bytes([(i * 19 + j) % 256 for j in range(1024)]) for i in range(num_segments)]
        expected_merged = init_bytes + b"".join(seg_chunks)
        expected_sha = hashlib.sha256(expected_merged).hexdigest()

        media_lines = [
            "#EXTM3U",
            "#EXT-X-VERSION:7",
            "#EXT-X-TARGETDURATION:4",
            '#EXT-X-MAP:URI="init.mp4"',
        ]
        payloads: dict[str, bytes] = {"/hls/init.mp4": init_bytes}
        for i in range(num_segments):
            media_lines.append("#EXTINF:4.0,")
            media_lines.append(f"seg_{i:02d}.ts")
            payloads[f"/hls/seg_{i:02d}.ts"] = seg_chunks[i]
        media_lines.append("#EXT-X-ENDLIST")

        payloads["/hls/media.m3u8"] = ("\n".join(media_lines) + "\n").encode("utf-8")
        payloads["/master.m3u8"] = (
            "#EXTM3U\n"
            "#EXT-X-STREAM-INF:BANDWIDTH=2500000\n"
            "/hls/media.m3u8\n"
        ).encode("utf-8")

        behaviors = {
            "/hls/seg_19.ts": ["partial_hang", "truncate", "ok"],
        }
        mock = _HlsMockServer(payloads, behaviors)
        base = mock.start()
        try:
            with tempfile.TemporaryDirectory() as tmp:
                out_file = Path(tmp) / "complete.ts"
                progress: list[tuple[int, int, int]] = []
                result = fetch_hls_segments(
                    f"{base}/master.m3u8",
                    output_path=out_file,
                    threads=6,
                    max_retries=4,
                    segment_timeout=2.0,
                    tail_timeout=0.25,
                    tail_threshold=0.95,
                    backoff_base=0.02,
                    backoff_max=0.1,
                    progress_callback=lambda done, total, nbytes: progress.append((done, total, nbytes)),
                )
                self.assertEqual(result.expected_segments, num_segments)
                self.assertEqual(result.fetched_segments, num_segments)
                self.assertGreaterEqual(result.tail_stall_recoveries, 1)
                self.assertGreaterEqual(result.retries_used, 2)
                self.assertEqual(mock.hits["/hls/seg_19.ts"], 3)

                self.assertTrue(out_file.is_file())
                self.assertEqual(out_file.read_bytes(), expected_merged)
                self.assertIsInstance(result.proof, ownership.FileProof)
                self.assertTrue(result.proof.created)
                self.assertEqual(result.proof.sha256, expected_sha)
                result.proof.verify(fresh=True)
                self.assertEqual(progress[-1][0], num_segments)
                self.assertEqual(progress[-1][1], num_segments)
        finally:
            mock.stop()

    def test_refuses_partial_merge_when_tail_segment_permanently_fails(self):
        num_segments = 6
        media_lines = ["#EXTM3U", "#EXT-X-TARGETDURATION:4"]
        payloads: dict[str, bytes] = {}
        for i in range(num_segments):
            media_lines.append("#EXTINF:4.0,")
            media_lines.append(f"seg_{i}.ts")
            payloads[f"/seg_{i}.ts"] = f"payload-{i}".encode() * 128
        media_lines.append("#EXT-X-ENDLIST")
        payloads["/index.m3u8"] = ("\n".join(media_lines) + "\n").encode("utf-8")

        # Segment 5 hangs on every attempt past max_retries -> must refuse partial merge.
        behaviors = {
            "/seg_5.ts": ["hang", "hang", "hang"],
        }
        mock = _HlsMockServer(payloads, behaviors)
        base = mock.start()
        try:
            with tempfile.TemporaryDirectory() as tmp:
                out_file = Path(tmp) / "must_not_exist.ts"
                with self.assertRaises(HlsIncompleteError) as ctx:
                    fetch_hls_segments(
                        f"{base}/index.m3u8",
                        output_path=out_file,
                        threads=4,
                        max_retries=1,
                        segment_timeout=0.5,
                        tail_timeout=0.15,
                        backoff_base=0.01,
                    )
                self.assertEqual(ctx.exception.expected_count, num_segments)
                self.assertEqual(ctx.exception.fetched_count, num_segments - 1)
                self.assertEqual(ctx.exception.failed_indices, (5,))
                self.assertGreaterEqual(ctx.exception.tail_stalls, 1)
                # Strict partial merge refusal: output file was NEVER created!
                self.assertFalse(out_file.exists())
        finally:
            mock.stop()

    def test_cancellation_aborts_cleanly_without_partial_output(self):
        payloads = {
            "/index.m3u8": b"#EXTM3U\n#EXTINF:4.0,\nseg_0.ts\n#EXTINF:4.0,\nseg_1.ts\n#EXT-X-ENDLIST\n",
            "/seg_0.ts": b"chunk-0" * 100,
            "/seg_1.ts": b"chunk-1" * 100,
        }
        behaviors = {"/seg_1.ts": ["hang"]}
        mock = _HlsMockServer(payloads, behaviors)
        base = mock.start()
        try:
            with tempfile.TemporaryDirectory() as tmp:
                out_file = Path(tmp) / "cancelled.ts"
                cancel = threading.Event()
                timer = threading.Timer(0.12, cancel.set)
                timer.start()
                try:
                    with self.assertRaises(HlsCancelledError):
                        fetch_hls_segments(
                            f"{base}/index.m3u8",
                            output_path=out_file,
                            threads=2,
                            segment_timeout=2.0,
                            tail_timeout=2.0,
                            cancel_event=cancel,
                        )
                finally:
                    timer.cancel()
                self.assertFalse(out_file.exists())
        finally:
            mock.stop()

    def test_byterange_hls_playlist_fetch_and_merge(self):
        blob = b"AAAA1111" + b"BBBB22223333" + b"CCCC4444"
        playlist_text = (
            "#EXTM3U\n"
            "#EXT-X-VERSION:4\n"
            "#EXT-X-TARGETDURATION:4\n"
            "#EXTINF:4.0,\n"
            "#EXT-X-BYTERANGE:8@0\n"
            "combined.m4s\n"
            "#EXTINF:4.0,\n"
            "#EXT-X-BYTERANGE:12\n"
            "combined.m4s\n"
            "#EXTINF:4.0,\n"
            "#EXT-X-BYTERANGE:8\n"
            "combined.m4s\n"
            "#EXT-X-ENDLIST\n"
        )
        mock = _HlsMockServer({"/index.m3u8": playlist_text.encode("utf-8"), "/combined.m4s": blob})
        base = mock.start()
        try:
            with tempfile.TemporaryDirectory() as tmp:
                out_file = Path(tmp) / "byterange.m4s"
                result = fetch_hls_segments(
                    f"{base}/index.m3u8",
                    output_path=out_file,
                    threads=3,
                    segment_timeout=2.0,
                )
                self.assertEqual(result.expected_segments, 3)
                self.assertEqual(result.fetched_segments, 3)
                self.assertEqual(out_file.read_bytes(), blob)
                self.assertIsNotNone(result.proof)
                result.proof.verify(fresh=True)
        finally:
            mock.stop()

    def test_rejects_non_http_segment_uri_and_directory_output(self):
        evil_playlist = parse_m3u8(
            "#EXTM3U\n#EXTINF:4.0,\nfile:///etc/hosts\n#EXT-X-ENDLIST\n"
        )
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(HlsPlaylistError):
                fetch_hls_segments(evil_playlist, output_path=Path(tmp) / "out.ts")
            valid_playlist = parse_m3u8(
                "#EXTM3U\n#EXTINF:4.0,\nhttp://127.0.0.1:1/a.ts\n#EXT-X-ENDLIST\n"
            )
            with self.assertRaises(ValueError):
                fetch_hls_segments(valid_playlist, output_path=Path(tmp), overwrite=True)

    def test_byterange_segment_rejects_http_200_from_range_ignoring_server(self):
        blob = b"AAAA1111" + b"BBBB2222"
        playlist_text = (
            "#EXTM3U\n"
            "#EXT-X-VERSION:4\n"
            "#EXT-X-TARGETDURATION:4\n"
            "#EXTINF:4.0,\n"
            "#EXT-X-BYTERANGE:8@0\n"
            "combined.m4s\n"
            "#EXTINF:4.0,\n"
            "#EXT-X-BYTERANGE:8@8\n"
            "combined.m4s\n"
            "#EXT-X-ENDLIST\n"
        )
        mock = _HlsMockServer(
            {"/index.m3u8": playlist_text.encode("utf-8"), "/combined.m4s": blob},
            behaviors={"/combined.m4s": ["ignore_range", "ignore_range", "ignore_range", "ignore_range"]},
        )
        base = mock.start()
        try:
            with tempfile.TemporaryDirectory() as tmp:
                out_file = Path(tmp) / "must_refuse.m4s"
                with self.assertRaises(HlsIncompleteError) as ctx:
                    fetch_hls_segments(
                        f"{base}/index.m3u8",
                        output_path=out_file,
                        threads=2,
                        max_retries=1,
                        segment_timeout=1.0,
                        backoff_base=0.01,
                    )
                self.assertEqual(ctx.exception.expected_count, 2)
                self.assertFalse(out_file.exists())
        finally:
            mock.stop()


if __name__ == "__main__":
    unittest.main()
