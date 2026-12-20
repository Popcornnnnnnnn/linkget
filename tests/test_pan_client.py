"""Offline unit tests + real compiled Go binary integration tests for pan_client."""

from __future__ import annotations

import base64
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import threading
import time
import unittest

from linkget.pan_client import (
    DetectedLink,
    PanBinaryNotFoundError,
    PanClient,
    PanEvent,
    PanTaskNotFoundError,
    PanUnsupportedLinkError,
    build_pan_engine,
    decode_thunder_uri,
    detect_all_links_fallback,
    detect_link_fallback,
    detect_link_smart,
    locate_pan_binary,
)


def _bencode(val) -> bytes:
    if isinstance(val, int):
        return f"i{val}e".encode("ascii")
    if isinstance(val, bytes):
        return f"{len(val)}:".encode("ascii") + val
    if isinstance(val, str):
        raw = val.encode("utf-8")
        return f"{len(raw)}:".encode("ascii") + raw
    if isinstance(val, list):
        return b"l" + b"".join(_bencode(v) for v in val) + b"e"
    if isinstance(val, dict):
        items = sorted(val.items(), key=lambda kv: kv[0].encode("utf-8"))
        return b"d" + b"".join(_bencode(k) + _bencode(v) for k, v in items) + b"e"
    raise TypeError(type(val))


class TestPurePythonFallbackDetector(unittest.TestCase):
    def test_cloud_providers_and_passcodes(self) -> None:
        cases = [
            ("链接: https://pan.baidu.com/s/1abcXYZ 提取码: 9k8m", "baidu", "1abcXYZ", "9k8m"),
            ("https://pan.quark.cn/s/feedbeef1234?pwd=QWER", "quark", "feedbeef1234", "QWER"),
            ("https://www.123pan.com/s/ABCD-9999.html 提取码：5566", "123pan", "ABCD-9999", "5566"),
            ("https://mega.nz/file/NodeId12#DecryptionKeyXYZ", "mega", "NodeId12", "DecryptionKeyXYZ"),
            ("https://mypikpak.com/s/VN998877?pwd=abcd", "pikpak", "VN998877", "abcd"),
        ]
        for raw, provider, share_id, passcode in cases:
            det = detect_link_fallback(raw)
            self.assertEqual(det.provider, provider)
            self.assertEqual(det.share_id, share_id)
            self.assertEqual(det.passcode, passcode)

    def test_thunder_magnet_bare_hash_telegram_torrent(self) -> None:
        infohash = "0123456789abcdef0123456789abcdef01234567"
        inner_magnet = f"magnet:?xt=urn:btih:{infohash}&dn=SamplePack"
        thunder = "thunder://" + base64.b64encode(f"AA{inner_magnet}ZZ".encode()).decode()

        self.assertEqual(decode_thunder_uri(thunder), inner_magnet)
        det = detect_link_fallback(thunder)
        self.assertEqual(det.provider, "magnet")
        self.assertEqual(det.decoded_from, "thunder")
        self.assertEqual(det.infohash, infohash)
        self.assertEqual(det.display_name, "SamplePack")

        bare = detect_link_fallback(infohash.upper())
        self.assertEqual(bare.provider, "magnet")
        self.assertEqual(bare.decoded_from, "bare_infohash")
        self.assertEqual(bare.url, f"magnet:?xt=urn:btih:{infohash}")

        tg_priv = detect_link_fallback("https://t.me/c/123456789/42")
        self.assertEqual(tg_priv.provider, "telegram")
        self.assertTrue(tg_priv.is_private_channel)
        self.assertEqual(tg_priv.share_id, "123456789")
        self.assertEqual(tg_priv.message_id, 42)

        tor = detect_link_fallback("/tmp/demo/archive.torrent")
        self.assertEqual(tor.provider, "torrent")
        self.assertEqual(tor.extra.get("local_file"), "true")

        multi = detect_all_links_fallback(
            "1: https://pan.quark.cn/s/aaaa1111 提取码: 1234\n"
            "2: https://t.me/mychan/9\n"
            "dup: https://t.me/mychan/9\n"
        )
        self.assertEqual(len(multi), 2)
        self.assertEqual(multi[0].provider, "quark")
        self.assertEqual(multi[1].provider, "telegram")

    def test_invalid_inputs_raise_typed_error(self) -> None:
        with self.assertRaises(PanUnsupportedLinkError):
            detect_link_fallback("   ")
        with self.assertRaises(PanUnsupportedLinkError):
            decode_thunder_uri("thunder://" + base64.b64encode(b"missing-envelope").decode())
        with self.assertRaises(PanBinaryNotFoundError):
            locate_pan_binary("/nonexistent/path/to/linkget-pan")


class TestMockJSONRPCSubprocessClient(unittest.TestCase):
    def test_mock_stdio_daemon_rpc_events_and_error_mapping(self) -> None:
        mock_script = """
import json, sys
for line in sys.stdin:
    req = json.loads(line)
    rid = req.get("id")
    m = req.get("method")
    p = req.get("params") or {}
    if m == "health":
        res = {"status": "ok", "engine": "mock-pan"}
        print(json.dumps({"jsonrpc": "2.0", "id": rid, "result": res}), flush=True)
    elif m == "start_download":
        print(json.dumps({
            "jsonrpc": "2.0",
            "method": "event",
            "params": {"type": "task_progress", "task_id": "t1", "state": "running"}
        }), flush=True)
        print(json.dumps({
            "jsonrpc": "2.0",
            "id": rid,
            "result": {"id": "t1", "url": p["url"], "provider": "http", "dest_path": p["dest_path"], "state": "queued"}
        }), flush=True)
    elif m == "pause_task":
        print(json.dumps({
            "jsonrpc": "2.0",
            "id": rid,
            "error": {"code": -32001, "message": "queue: task not found"}
        }), flush=True)
    elif m == "shutdown":
        print(json.dumps({"jsonrpc": "2.0", "id": rid, "result": {"status": "shutting_down"}}), flush=True)
        break
"""
        events: list[PanEvent] = []
        with PanClient(
            command=[sys.executable, "-u", "-c", mock_script],
            on_event=events.append,
        ) as client:
            self.assertEqual(client.health()["engine"], "mock-pan")
            task = client.start_download("https://example.com/a.bin", "/tmp/a.bin")
            self.assertEqual(task.id, "t1")
            self.assertEqual(len(events), 1)
            self.assertEqual(events[0].event_type, "task_progress")
            self.assertEqual(events[0].task_id, "t1")

            with self.assertRaises(PanTaskNotFoundError):
                client.pause_task("does-not-exist")

            # Fallback smart helper delegates to running client? Wait: test fallback when stopped!
        self.assertFalse(client.is_running)
        fallback_det = detect_link_smart("https://pan.baidu.com/s/1testXYZ 提取码: abcd", client=client)
        self.assertEqual(fallback_det.provider, "baidu")
        self.assertEqual(fallback_det.passcode, "abcd")

    def test_close_terminates_unresponsive_process_group(self) -> None:
        hung_script = "import time\nwhile True:\n    time.sleep(10)\n"
        client = PanClient(command=[sys.executable, "-u", "-c", hung_script], default_timeout=0.3)
        client.start()
        self.assertTrue(client.is_running)
        pid = client._proc.pid  # type: ignore[union-attr]
        client.close(grace_seconds=0.2)
        self.assertFalse(client.is_running)
        # Process must be completely gone (no lingering child).
        with self.assertRaises(ProcessLookupError):
            os.kill(pid, 0)


@unittest.skipUnless(shutil.which("go") is not None, "Go toolchain required for real binary integration test")
class TestRealCompiledGoBinaryIntegration(unittest.TestCase):
    _build_dir: tempfile.TemporaryDirectory[str]
    _binary_path: Path

    @classmethod
    def setUpClass(cls) -> None:
        cls._build_dir = tempfile.TemporaryDirectory(prefix="linkget-pan-bin-")
        cls._binary_path = build_pan_engine(Path(cls._build_dir.name) / "linkget-pan")

    @classmethod
    def tearDownClass(cls) -> None:
        cls._build_dir.cleanup()

    def test_real_go_binary_rpc_range_download_and_private_torrent_parse(self) -> None:
        payload = (b"LinkGet-Go-Engine-Integration-Payload-" * 2048)
        want_sha = hashlib.sha256(payload).hexdigest()

        class RangeHandler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: object) -> None:
                return

            def do_HEAD(self) -> None:
                self.send_response(200)
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()

            def do_GET(self) -> None:
                rng = self.headers.get("Range")
                if rng and rng.startswith("bytes="):
                    s_str, e_str = rng[6:].split("-", 1)
                    start = int(s_str)
                    end = int(e_str) if e_str else len(payload) - 1
                    chunk = payload[start : end + 1]
                    self.send_response(206)
                    self.send_header("Accept-Ranges", "bytes")
                    self.send_header("Content-Range", f"bytes {start}-{end}/{len(payload)}")
                    self.send_header("Content-Length", str(len(chunk)))
                    self.end_headers()
                    self.wfile.write(chunk)
                else:
                    self.send_response(200)
                    self.send_header("Accept-Ranges", "bytes")
                    self.send_header("Content-Length", str(len(payload)))
                    self.end_headers()
                    self.wfile.write(payload)

        httpd = ThreadingHTTPServer(("127.0.0.1", 0), RangeHandler)
        port = httpd.server_address[1]
        srv_thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        srv_thread.start()

        try:
            with tempfile.TemporaryDirectory(prefix="linkget-pan-test-") as tmp:
                tmp_path = Path(tmp)
                state_dir = tmp_path / "state"
                dest_file = tmp_path / "downloaded.bin"

                # Build a private multi-file .torrent fixture to verify parse_share & private isolation!
                f1 = b"A" * 10000
                f2 = b"B" * 12000
                piece_len = 16384
                combined = f1 + f2
                pieces = b"".join(
                    hashlib.sha1(combined[i : i + piece_len]).digest()
                    for i in range(0, len(combined), piece_len)
                )
                torrent_raw = _bencode({
                    "announce": "https://pt.private.example/announce?passkey=secret",
                    "info": {
                        "name": "PrivatePack",
                        "piece length": piece_len,
                        "pieces": pieces,
                        "private": 1,
                        "files": [
                            {"length": len(f1), "path": ["dir", "a.bin"]},
                            {"length": len(f2), "path": ["dir", "b.bin"]},
                        ],
                    },
                })
                torrent_path = tmp_path / "private.torrent"
                torrent_path.write_bytes(torrent_raw)

                events: list[PanEvent] = []
                with PanClient(
                    binary_path=self._binary_path,
                    state_dir=state_dir,
                    max_concurrent=2,
                    on_event=events.append,
                ) as client:
                    health = client.health()
                    self.assertEqual(health["status"], "ok")
                    self.assertEqual(health["engine"], "linkget-pan")

                    # detect_link via Go binary
                    det = client.detect_link("https://pan.quark.cn/s/9876543210ab 提取码: z9y8")
                    self.assertIsInstance(det, DetectedLink)
                    assert isinstance(det, DetectedLink)
                    self.assertEqual(det.provider, "quark")
                    self.assertEqual(det.passcode, "z9y8")

                    # parse_share on private .torrent: verify strict tracker isolation even when supplement requested!
                    parsed = client.parse_share(
                        str(torrent_path),
                        enable_http_tracker_supplement=True,
                        udp_blocked=True,
                    )
                    self.assertTrue(parsed["torrent"]["private"])
                    self.assertEqual(len(parsed["torrent"]["files"]), 2)
                    policy = parsed["policy"]
                    self.assertTrue(policy["no_upload"])
                    self.assertTrue(policy["drop_on_completion"])
                    self.assertFalse(policy["allow_dht"])
                    self.assertFalse(policy["allow_pex"])
                    self.assertFalse(policy["allow_public_tracker_supplement"])
                    self.assertEqual(policy["trackers"], ["https://pt.private.example/announce?passkey=secret"])

                    # set_config
                    cfg = client.set_config(max_concurrent=2, global_speed_limit=0, default_connections=4)
                    self.assertEqual(cfg.max_concurrent, 2)
                    self.assertEqual(cfg.default_connections, 4)

                    # start_download via Thunder-wrapped HTTP URL with SHA-256 verification!
                    raw_url = f"http://127.0.0.1:{port}/downloaded.bin"
                    thunder_url = "thunder://" + base64.b64encode(f"AA{raw_url}ZZ".encode()).decode()
                    task = client.start_download(
                        thunder_url,
                        dest_file,
                        checksum={"algorithm": "sha256", "expected": want_sha},
                        connections=4,
                    )
                    self.assertTrue(task.id.startswith("task_"))

                    # Poll until completed.
                    deadline = time.monotonic() + 10.0
                    final_state = ""
                    while time.monotonic() < deadline:
                        tasks = client.list_tasks()
                        match = next((t for t in tasks if t.id == task.id), None)
                        if match is not None and match.state in {"completed", "failed"}:
                            final_state = match.state
                            break
                        time.sleep(0.05)

                    self.assertEqual(final_state, "completed")
                    self.assertEqual(dest_file.read_bytes(), payload)

                    # Verify streaming lifecycle events arrived.
                    ev_types = {e.event_type for e in events if e.task_id == task.id}
                    self.assertIn("task_completed", ev_types)

                    # remove_task
                    self.assertTrue(client.remove_task(task.id))
                    self.assertEqual(client.list_tasks(), [])

                self.assertFalse(client.is_running)
        finally:
            httpd.shutdown()
            httpd.server_close()


if __name__ == "__main__":
    unittest.main()
