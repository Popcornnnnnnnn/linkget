"""Offline unit tests for linkget.bili_cdn (G02)."""
from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import threading
import time
import unittest

from linkget.bili_cdn import (
    TIER_OFFICIAL,
    TIER_PCDN,
    TIER_SLOW_MIRROR,
    classify_bilibili_cdn,
    is_official_bilibili_cdn,
    is_pcdn_url,
    probe_bilibili_candidate,
    rank_bilibili_candidates,
)


def _start_probe_server(routes: dict[str, dict[str, object]]) -> tuple[ThreadingHTTPServer, str, list[tuple[str, str | None]]]:
    recorded: list[tuple[str, str | None]] = []
    lock = threading.Lock()
    shutdown_event = threading.Event()

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format, *args):
            return

        def do_GET(self):
            path = self.path.split("?", 1)[0]
            range_hdr = self.headers.get("Range")
            with lock:
                recorded.append((self.path, range_hdr))
            cfg = routes.get(path)
            if cfg is None:
                self.send_response(404)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            if cfg.get("hang"):
                shutdown_event.wait(5.0)
                return
            status = int(cfg.get("status", 206))
            delay = float(cfg.get("delay", 0.0))
            body = bytes(cfg.get("body", b"x" * (64 * 1024)))
            if delay > 0:
                if shutdown_event.wait(delay):
                    return
            self.send_response(status)
            if status == 206:
                self.send_header("Content-Range", f"bytes 0-{len(body) - 1}/{len(body) * 4}")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Connection", "close")
            self.end_headers()
            try:
                self.wfile.write(body)
                self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError, OSError):
                return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    server._shutdown_event = shutdown_event  # type: ignore[attr-defined]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    host, port = server.server_address
    return server, f"http://{host}:{port}", recorded


def _stop_probe_server(server: ThreadingHTTPServer) -> None:
    server._shutdown_event.set()  # type: ignore[attr-defined]
    server.shutdown()
    server.server_close()


class BiliCdnTests(unittest.TestCase):
    def test_pcdn_vs_official_classification(self):
        pcdn_urls = [
            "https://xy114x22x33x44xy.mcdn.bilivideo.cn:4483/v1/resource/demo.m4s",
            "https://mcdn.bilivideo.cn/upgcxcode/12/34/demo.m4s",
            "https://v1d.szbdyd.com/upgcxcode/demo.m4s",
            "https://node1.pcdn.bilivideo.com/upgcxcode/demo.m4s",
            "https://upos-sz-bcache.bilivideo.com/upgcxcode/demo.m4s",
            "https://upos-sz-mirrorcos.bilivideo.com/upgcxcode/demo.m4s?os=mcdn",
            "https://183.240.12.34:4480/upgcxcode/demo.m4s",
        ]
        for url in pcdn_urls:
            cls = classify_bilibili_cdn(url)
            self.assertTrue(cls.is_pcdn, msg=f"Expected PCDN for {url}, got {cls}")
            self.assertEqual(cls.tier, TIER_PCDN)
            self.assertTrue(is_pcdn_url(url))

        official_urls = [
            "https://upos-sz-mirrorcos.bilivideo.com/upgcxcode/demo.m4s?os=upos",
            "https://upos-sz-mirrorali.bilivideo.com/upgcxcode/demo.m4s",
            "https://upos-sz-mirrorhw.bilivideo.com/upgcxcode/demo.m4s",
            "https://cn-gdgz-cm-01-01.bilivideo.com/upgcxcode/demo.m4s",
            "https://cn-sh-fx-01-02.bilivideo.cn/upgcxcode/demo.m4s",
        ]
        for url in official_urls:
            cls = classify_bilibili_cdn(url)
            self.assertEqual(cls.tier, TIER_OFFICIAL, msg=f"Expected official for {url}, got {cls}")
            self.assertTrue(cls.is_official)
            self.assertFalse(cls.is_pcdn)
            self.assertTrue(is_official_bilibili_cdn(url))

        slow_mirrors = [
            "https://upos-hz-mirrorakam.akamaized.net/upgcxcode/demo.m4s",
            "https://upos-sz-mirroraliov.bilivideo.com/upgcxcode/demo.m4s",
            "https://upos-sz-mirror08c.bilivideo.com/upgcxcode/demo.m4s",
        ]
        for url in slow_mirrors:
            cls = classify_bilibili_cdn(url)
            self.assertEqual(cls.tier, TIER_SLOW_MIRROR, msg=f"Expected slow mirror for {url}, got {cls}")
            self.assertFalse(cls.is_pcdn)

    def test_static_ranking_prioritizes_official_over_mirror_and_pcdn(self):
        pcdn = "https://xy1x2x3x4xy.mcdn.bilivideo.cn:4483/stream.m4s"
        szbdyd = "https://edge.szbdyd.com/stream.m4s"
        slow = "https://upos-hz-mirrorakam.akamaized.net/stream.m4s"
        official_a = "https://upos-sz-mirrorcos.bilivideo.com/stream.m4s"
        official_b = "https://cn-gdgz-cm-01-01.bilivideo.com/stream.m4s"

        ranked = rank_bilibili_candidates(
            pcdn,
            backup_urls=[szbdyd, slow, official_a, official_b, official_a],
            probe=False,
        )
        self.assertEqual(ranked, [official_a, official_b, slow, pcdn, szbdyd])

    def test_concurrent_64kb_probe_ranks_fastest_healthy_official_first(self):
        routes = {
            "/official-slow": {"status": 206, "delay": 0.18, "body": b"A" * (64 * 1024)},
            "/official-fast": {"status": 206, "delay": 0.01, "body": b"B" * (64 * 1024)},
            "/official-dead": {"status": 503, "delay": 0.0, "body": b""},
            "/official-hang": {"hang": True},
            "/pcdn-fast": {"status": 206, "delay": 0.005, "body": b"C" * (64 * 1024)},
        }
        server, base, recorded = _start_probe_server(routes)
        try:
            u_pcdn = f"{base}/pcdn-fast?os=mcdn"
            u_slow = f"{base}/official-slow?os=upos"
            u_fast = f"{base}/official-fast?os=upos"
            u_dead = f"{base}/official-dead?os=upos"
            u_hang = f"{base}/official-hang?os=upos"

            started = time.monotonic()
            details = rank_bilibili_candidates(
                u_pcdn,
                backup_urls=[u_slow, u_dead, u_hang, u_fast],
                probe=True,
                timeout=0.35,
                return_details=True,
            )
            elapsed = time.monotonic() - started
            urls = [item.url for item in details]

            # Healthy official nodes come before healthy PCDN, fastest healthy official first,
            # and unhealthy nodes stay at the end as preserved fallback.
            self.assertEqual(urls[:3], [u_fast, u_slow, u_pcdn])
            self.assertEqual(set(urls[3:]), {u_dead, u_hang})
            self.assertTrue(details[0].healthy)
            self.assertEqual(details[0].bytes_read, 64 * 1024)
            self.assertGreater(details[0].throughput_bps, details[1].throughput_bps)
            self.assertFalse(details[3].healthy)
            self.assertFalse(details[4].healthy)

            # Probes ran concurrently and requested bytes=0-65535.
            self.assertLess(elapsed, 0.85)
            self.assertTrue(all(rng == "bytes=0-65535" for _, rng in recorded))
        finally:
            _stop_probe_server(server)

    def test_probe_caps_read_when_server_returns_200_oversized_body(self):
        routes = {
            "/big": {"status": 200, "delay": 0.0, "body": b"Z" * (256 * 1024)},
        }
        server, base, _ = _start_probe_server(routes)
        try:
            result = probe_bilibili_candidate(f"{base}/big?os=upos", probe_bytes=64 * 1024, timeout=2.0)
            self.assertTrue(result.healthy)
            self.assertEqual(result.status_code, 200)
            self.assertEqual(result.bytes_read, 64 * 1024)
        finally:
            _stop_probe_server(server)

    def test_pcdn_only_candidates_never_dropped(self):
        routes = {
            "/p1": {"status": 206, "delay": 0.14, "body": b"1" * (64 * 1024)},
            "/p2": {"status": 206, "delay": 0.01, "body": b"2" * (64 * 1024)},
            "/p3": {"status": 502, "delay": 0.0, "body": b""},
        }
        server, base, _ = _start_probe_server(routes)
        try:
            p1 = f"{base}/p1?os=mcdn"
            p2 = f"{base}/p2?os=pcdn"
            p3 = f"{base}/p3?os=bcache"

            static_ranked = rank_bilibili_candidates(p1, backup_urls=[p2, p3], probe=False)
            self.assertEqual(static_ranked, [p1, p2, p3])

            probed_ranked = rank_bilibili_candidates(p1, backup_urls=[p2, p3], probe=True, timeout=1.5)
            self.assertEqual(probed_ranked, [p2, p1, p3])

            # Even when ALL PCDN candidates fail probe, list is never empty.
            all_bad = rank_bilibili_candidates(p3, backup_urls=[], probe=True, timeout=1.0)
            self.assertEqual(all_bad, [p3])
            with self.assertRaises(ValueError):
                probe_bilibili_candidate("file:///etc/passwd")
        finally:
            _stop_probe_server(server)


if __name__ == "__main__":
    unittest.main()
