from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import threading
import unittest
from unittest.mock import MagicMock, patch

from linkget import sniffer
from linkget.sniffer import (
    CdpNetworkFilter,
    SniffedMedia,
    SniffResult,
    is_ad_or_preview_url,
    parse_dash_manifest,
    parse_hls_manifest,
    redact_url,
    sanitize_headers,
    sniff_dynamic_cdp,
    sniff_page,
    sniff_static,
    validate_sniff_url,
)


class _LoopbackMediaServer:
    """Offline local HTTP server serving HTML, iframes, HLS, DASH, and redirects."""

    def __init__(self, routes: dict[str, tuple[int, str, str, dict[str, str] | None]]):
        self.routes = routes
        self.requested_paths: list[str] = []
        parent = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                parent.requested_paths.append(self.path)
                entry = parent.routes.get(self.path)
                if entry is None:
                    self.send_response(404)
                    self.end_headers()
                    return
                status, content_type, body, extra_headers = entry
                self.send_response(status)
                self.send_header("Content-Type", content_type)
                for k, v in (extra_headers or {}).items():
                    self.send_header(k, v)
                raw = body.encode("utf-8")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def log_message(self, format, *args):
                return

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self._server.server_address[1]
        self.base_url = f"http://127.0.0.1:{self.port}"
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    def __enter__(self):
        self._thread.start()
        return self

    def __exit__(self, exc_type, exc, tb):
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=3.0)


class SsrfAndHygieneTests(unittest.TestCase):
    def test_validate_sniff_url_blocks_ssrf_and_non_http_schemes(self):
        blocked = [
            "file:///etc/passwd",
            "javascript:alert(1)",
            "data:text/html,<h1>hi</h1>",
            "ftp://example.com/video.mp4",
            "https://user:pass@example.com/watch",
            "http://127.0.0.1/admin",
            "http://[::1]/admin",
            "http://localhost/admin",
            "http://10.0.0.1/video.mp4",
            "http://172.16.0.5/video.mp4",
            "http://192.168.1.10/video.mp4",
            "http://169.254.169.254/latest/meta-data/",
            "http://100.64.0.1/internal",
            "http://[::ffff:127.0.0.1]/secret",
            "http://[::ffff:169.254.169.254]/meta",
            "http://2130706433/loopback",
            "http://0x7f000001/loopback",
            "http://printer.local/stream",
            "http://metadata.google.internal/computeMetadata/v1/",
            "http://intranet/video.mp4",
            "https://example.com/video\n.mp4",
            "https://example.com/video .mp4",
        ]
        for url in blocked:
            with self.subTest(url=url):
                with self.assertRaises(ValueError):
                    validate_sniff_url(url, allow_loopback=False, resolve_dns=False)

    def test_allow_loopback_permits_only_loopback_not_private_metadata(self):
        self.assertEqual(
            validate_sniff_url("http://127.0.0.1:8080/watch", allow_loopback=True, resolve_dns=False),
            "http://127.0.0.1:8080/watch",
        )
        self.assertEqual(
            validate_sniff_url("http://localhost:8080/watch", allow_loopback=True, resolve_dns=False),
            "http://localhost:8080/watch",
        )
        for still_blocked in (
            "http://169.254.169.254/latest/meta-data/",
            "http://10.0.0.5/video.mp4",
            "http://192.168.1.1/video.mp4",
            "file:///etc/passwd",
        ):
            with self.subTest(url=still_blocked):
                with self.assertRaises(ValueError):
                    validate_sniff_url(still_blocked, allow_loopback=True, resolve_dns=False)

    def test_redirect_to_metadata_ip_is_blocked(self):
        routes = {
            "/redir": (302, "text/plain", "", {"Location": "http://169.254.169.254/latest/meta-data/"}),
        }
        with _LoopbackMediaServer(routes) as srv:
            res = sniff_static(f"{srv.base_url}/redir", allow_loopback=True, resolve_dns=False)
            self.assertEqual(res.media, [])
            self.assertTrue(res.errors)
            self.assertIn("Refusing", res.errors[0])

    def test_sanitize_headers_and_redact_url_strip_secrets(self):
        cleaned = sanitize_headers(
            {
                "Referer": "https://site.example/watch",
                "Origin": "https://site.example",
                "User-Agent": "CustomUA/1.0",
                "Cookie": "session=supersecret",
                "Authorization": "Bearer topsecret",
                "X-Api-Key": "secretkey",
                "X-Bad-Header": "foo\r\nbar",
            }
        )
        self.assertEqual(
            cleaned,
            {
                "Referer": "https://site.example/watch",
                "Origin": "https://site.example",
                "User-Agent": "CustomUA/1.0",
            },
        )
        redacted = redact_url("https://user:pw@cdn.example/license?token=abc123&sig=xyz&v=1")
        self.assertNotIn("user", redacted)
        self.assertNotIn("pw", redacted)
        self.assertNotIn("abc123", redacted)
        self.assertNotIn("xyz", redacted)
        self.assertIn("token=REDACTED", redacted)
        self.assertIn("v=1", redacted)


class StaticSnifferTests(unittest.TestCase):
    def test_static_video_audio_dplayer_and_embedded_script_urls(self):
        dplayer_cfg = json.dumps(
            {
                "video": {
                    "url": "https://cdn.example/dp/main.mp4",
                    "quality": [
                        {"name": "1080P", "url": "https://cdn.example/dp/1080p.m3u8", "type": "hls"},
                        {"name": "720P", "url": "https://cdn.example/dp/720p.mp4"},
                    ],
                }
            }
        ).replace('"', "&quot;")
        html = f"""
        <html><body>
          <picture><source src="https://cdn.example/banner.webp" type="image/webp"></picture>
          <video poster="https://cdn.example/poster.jpg" src="/media/direct.mp4">
            <source src="https://cdn.example/alt.webm" type="video/webm">
          </video>
          <audio src="/media/podcast.m4a" type="audio/mp4"></audio>
          <div id="dplayer" data-config="{dplayer_cfg}"></div>
          <script>
            window.__PLAYER__ = {{
              "playUrl": "https:\\/\\/cdn.example\\/live\\/stream.m3u8",
              "chunk": "https:\\/\\/cdn.example\\/live\\/seg_001.ts",
              "ad": "https:\\/\\/ads.example\\/preroll\\/promo.mp4"
            }};
          </script>
        </body></html>
        """
        res = sniff_static(
            "https://site.example/watch/42",
            html_text=html,
            resolve_dns=False,
        )
        urls = [m.url for m in res.media]
        self.assertIn("https://site.example/media/direct.mp4", urls)
        self.assertIn("https://cdn.example/alt.webm", urls)
        self.assertIn("https://site.example/media/podcast.m4a", urls)
        self.assertIn("https://cdn.example/dp/1080p.m3u8", urls)
        self.assertIn("https://cdn.example/dp/720p.mp4", urls)
        self.assertIn("https://cdn.example/live/stream.m3u8", urls)

        # Raw .ts segment and <picture>/<poster> images must NOT appear
        self.assertFalse(any(u.endswith((".ts", ".webp", ".jpg")) for u in urls))

        # Ad URL classified as is_ad_or_preview and ranked after primary media
        by_url = {m.url: m for m in res.media}
        self.assertTrue(by_url["https://ads.example/preroll/promo.mp4"].is_ad_or_preview)
        self.assertFalse(by_url["https://site.example/media/direct.mp4"].is_ad_or_preview)
        self.assertEqual(by_url["https://site.example/media/podcast.m4a"].kind, "audio")
        self.assertEqual(
            by_url["https://site.example/media/direct.mp4"].headers.get("Referer"),
            "https://site.example/watch/42",
        )

    def test_loopback_same_origin_iframe_depth_1_and_cross_origin_cap(self):
        routes = {
            "/watch": (
                200,
                "text/html",
                """
                <html><body>
                  <iframe src="/embed/player"></iframe>
                  <iframe src="https://evil-cross-origin.example/embed"></iframe>
                </body></html>
                """,
                None,
            ),
            "/embed/player": (
                200,
                "text/html",
                """
                <html><body>
                  <video src="/cdn/episode1.mp4"></video>
                  <iframe src="/embed/deep-level-2"></iframe>
                </body></html>
                """,
                None,
            ),
            "/embed/deep-level-2": (
                200,
                "text/html",
                '<html><body><video src="/cdn/should-not-follow.mp4"></video></body></html>',
                None,
            ),
        }
        with _LoopbackMediaServer(routes) as srv:
            res = sniff_static(f"{srv.base_url}/watch", allow_loopback=True, resolve_dns=False)
            urls = [m.url for m in res.media]
            self.assertIn(f"{srv.base_url}/cdn/episode1.mp4", urls)
            self.assertNotIn(f"{srv.base_url}/cdn/should-not-follow.mp4", urls)
            # Confirm depth-2 iframe was never even requested
            self.assertIn("/embed/player", srv.requested_paths)
            self.assertNotIn("/embed/deep-level-2", srv.requested_paths)

    def test_loopback_hls_master_expansion_segment_suppression_and_short_preview(self):
        master_m3u8 = "\n".join(
            [
                "#EXTM3U",
                '#EXT-X-STREAM-INF:BANDWIDTH=5000000,RESOLUTION=1920x1080,CODECS="avc1.640028,mp4a.40.2"',
                "variants/1080p.m3u8",
                '#EXT-X-STREAM-INF:BANDWIDTH=2500000,RESOLUTION=1280x720,CODECS="avc1.4d401f,mp4a.40.2"',
                "variants/720p.m3u8",
            ]
        )
        short_media_m3u8 = "\n".join(
            [
                "#EXTM3U",
                "#EXT-X-TARGETDURATION:4",
                "#EXTINF:3.0,",
                "seg001.ts",
                "#EXTINF:3.5,",
                "seg002.ts",
                "#EXT-X-ENDLIST",
            ]
        )
        routes = {
            "/page": (
                200,
                "text/html",
                """
                <html><body>
                  <script>
                    var main = "/hls/master.m3u8";
                    var bumper = "/hls/bumper.m3u8";
                  </script>
                </body></html>
                """,
                None,
            ),
            "/hls/master.m3u8": (200, "application/vnd.apple.mpegurl", master_m3u8, None),
            "/hls/bumper.m3u8": (200, "application/vnd.apple.mpegurl", short_media_m3u8, None),
        }
        with _LoopbackMediaServer(routes) as srv:
            res = sniff_static(f"{srv.base_url}/page", allow_loopback=True, resolve_dns=False)
            urls = [m.url for m in res.media]
            self.assertIn(f"{srv.base_url}/hls/variants/1080p.m3u8", urls)
            self.assertIn(f"{srv.base_url}/hls/variants/720p.m3u8", urls)
            self.assertIn(f"{srv.base_url}/hls/bumper.m3u8", urls)
            # Segments never emitted
            self.assertFalse(any(u.endswith(".ts") for u in urls))

            by_url = {m.url: m for m in res.media}
            self.assertEqual(by_url[f"{srv.base_url}/hls/variants/1080p.m3u8"].resolution, "1920x1080")
            self.assertEqual(by_url[f"{srv.base_url}/hls/bumper.m3u8"].duration_seconds, 6.5)
            self.assertTrue(by_url[f"{srv.base_url}/hls/bumper.m3u8"].is_ad_or_preview)
            # 1080p primary variant ranked first ahead of 720p and short preview
            self.assertEqual(res.media[0].url, f"{srv.base_url}/hls/variants/1080p.m3u8")


class DrmAndManifestTests(unittest.TestCase):
    def test_hls_drm_sample_aes_and_widevine_detection(self):
        hls_sample_aes = "\n".join(
            [
                "#EXTM3U",
                '#EXT-X-KEY:METHOD=SAMPLE-AES,URI="skd://key",KEYFORMAT="com.apple.fps"',
                "#EXTINF:10.0,",
                "seg0.ts",
            ]
        )
        items, drm, reason = parse_hls_manifest("https://cdn.example/drm.m3u8", hls_sample_aes)
        self.assertTrue(drm)
        self.assertIn("FairPlay", reason)
        self.assertTrue(all(i.is_drm for i in items))

        hls_widevine = "\n".join(
            [
                "#EXTM3U",
                '#EXT-X-SESSION-KEY:METHOD=SAMPLE-AES-CTR,URI="data:text/plain;base64,AAA",KEYFORMAT="urn:uuid:edef8ba9-79d6-4ace-a3c8-27dcd51d21ed"',
                "#EXT-X-STREAM-INF:BANDWIDTH=3000000,RESOLUTION=1280x720",
                "720p.m3u8",
            ]
        )
        items_wv, drm_wv, reason_wv = parse_hls_manifest("https://cdn.example/wv.m3u8", hls_widevine)
        self.assertTrue(drm_wv)
        self.assertIn("Widevine", reason_wv)
        self.assertTrue(all(i.is_drm for i in items_wv))

        hls_clear = "#EXTM3U\n#EXT-X-KEY:METHOD=NONE\n#EXTINF:15.0,\nseg0.ts\n"
        _, drm_clear, _ = parse_hls_manifest("https://cdn.example/clear.m3u8", hls_clear)
        self.assertFalse(drm_clear)

    def test_dash_mpd_parsing_drm_detection_and_xxe_rejection(self):
        mpd_drm = """<?xml version="1.0" encoding="UTF-8"?>
        <MPD xmlns="urn:mpeg:dash:schema:mpd:2011" mediaPresentationDuration="PT1M30.5S">
          <Period>
            <AdaptationSet mimeType="video/mp4">
              <ContentProtection schemeIdUri="urn:uuid:edef8ba9-79d6-4ace-a3c8-27dcd51d21ed"/>
              <Representation id="1" width="1920" height="1080" codecs="avc1.640028">
                <BaseURL>chunk_init.m4s</BaseURL>
              </Representation>
            </AdaptationSet>
          </Period>
        </MPD>
        """
        items, drm, reason = parse_dash_manifest("https://cdn.example/manifest.mpd", mpd_drm)
        self.assertTrue(drm)
        self.assertIn("Widevine", reason)
        self.assertEqual(len(items), 1)  # .m4s chunk suppressed
        self.assertEqual(items[0].kind, "dash")
        self.assertEqual(items[0].resolution, "1920x1080")
        self.assertEqual(items[0].duration_seconds, 90.5)
        self.assertTrue(items[0].is_drm)

        # XXE DOCTYPE must be rejected
        xxe_mpd = '<?xml version="1.0"?><!DOCTYPE foo [<!ENTITY xxe SYSTEM "file:///etc/passwd">]><MPD/>'
        with self.assertRaisesRegex(ValueError, "DOCTYPE"):
            parse_dash_manifest("https://cdn.example/evil.mpd", xxe_mpd)


class DynamicCdpSnifferTests(unittest.TestCase):
    def test_cdp_network_filter_captures_media_ignores_blob_segments_and_redacts_secrets(self):
        events = [
            # Blob URL should be ignored
            {
                "method": "Network.requestWillBeSent",
                "params": {
                    "requestId": "r0",
                    "request": {"url": "blob:https://site.example/1234-5678", "headers": {}},
                },
            },
            # Backing HLS manifest with sensitive Cookie/Authorization headers that must be stripped
            {
                "method": "Network.requestWillBeSent",
                "params": {
                    "requestId": "r1",
                    "request": {
                        "url": "https://cdn.example/video/master.m3u8",
                        "headers": {
                            "Referer": "https://site.example/watch/1",
                            "Origin": "https://site.example",
                            "User-Agent": "TestBrowser/1.0",
                            "Cookie": "sid=SECRET_COOKIE_VALUE",
                            "Authorization": "Bearer SECRET_BEARER_TOKEN",
                        },
                    },
                },
            },
            {
                "method": "Network.responseReceived",
                "params": {
                    "requestId": "r1",
                    "response": {
                        "url": "https://cdn.example/video/master.m3u8",
                        "status": 200,
                        "mimeType": "application/vnd.apple.mpegurl",
                        "headers": {"Content-Length": "1024"},
                    },
                },
            },
            # Raw .ts segment must be suppressed
            {
                "method": "Network.responseReceived",
                "params": {
                    "requestId": "r2",
                    "response": {
                        "url": "https://cdn.example/video/seg_001.ts",
                        "status": 200,
                        "mimeType": "video/mp2t",
                        "headers": {"Content-Length": "400000"},
                    },
                },
            },
            # 404 video response must be ignored
            {
                "method": "Network.responseReceived",
                "params": {
                    "requestId": "r3",
                    "response": {
                        "url": "https://cdn.example/video/missing.mp4",
                        "status": 404,
                        "mimeType": "video/mp4",
                        "headers": {},
                    },
                },
            },
            # Direct MP4 video
            {
                "method": "Network.responseReceived",
                "params": {
                    "requestId": "r4",
                    "response": {
                        "url": "https://cdn.example/video/full.mp4",
                        "status": 200,
                        "mimeType": "video/mp4",
                        "headers": {"Content-Length": "15000000"},
                    },
                },
            },
        ]
        res = sniff_dynamic_cdp(
            "https://site.example/watch/1",
            cdp_events=events,
            resolve_dns=False,
        )
        self.assertFalse(res.drm_detected)
        urls = [m.url for m in res.media]
        self.assertEqual(urls, ["https://cdn.example/video/master.m3u8", "https://cdn.example/video/full.mp4"])

        hls_item = res.media[0]
        self.assertEqual(hls_item.source, "dynamic")
        self.assertEqual(hls_item.headers["Referer"], "https://site.example/watch/1")
        self.assertEqual(hls_item.headers["Origin"], "https://site.example")
        self.assertEqual(hls_item.headers["User-Agent"], "TestBrowser/1.0")
        self.assertNotIn("Cookie", hls_item.headers)
        self.assertNotIn("Authorization", hls_item.headers)

        # Ensure JSON serialization contains zero leaked secrets
        serialized = json.dumps(res.to_dict())
        self.assertNotIn("SECRET_COOKIE_VALUE", serialized)
        self.assertNotIn("SECRET_BEARER_TOKEN", serialized)

    def test_cdp_drm_license_detection_redacts_token_and_marks_drm(self):
        events = [
            {
                "method": "Network.requestWillBeSent",
                "params": {
                    "requestId": "r-drm",
                    "request": {
                        "url": "https://drm.example.com/widevine/license?token=SUPER_SECRET_TOKEN",
                        "headers": {"Authorization": "Bearer HIDDEN"},
                    },
                },
            },
            {
                "method": "Network.responseReceived",
                "params": {
                    "requestId": "r-mpd",
                    "response": {
                        "url": "https://cdn.example/stream.mpd",
                        "status": 200,
                        "mimeType": "application/dash+xml",
                        "headers": {},
                    },
                },
            },
        ]
        res = sniff_dynamic_cdp("https://site.example/watch", cdp_events=events, resolve_dns=False)
        self.assertTrue(res.drm_detected)
        self.assertIsNotNone(res.drm_reason)
        self.assertNotIn("SUPER_SECRET_TOKEN", res.drm_reason)
        self.assertIn("token=REDACTED", res.drm_reason)
        self.assertTrue(all(m.is_drm for m in res.media))

    def test_sniff_page_falls_back_from_empty_static_spa_to_dynamic_cdp(self):
        spa_html = '<html><body><div id="app">Loading player...</div></body></html>'
        cdp_events = [
            {
                "method": "Network.responseReceived",
                "params": {
                    "requestId": "r1",
                    "response": {
                        "url": "https://cdn.example/spa/video.m3u8",
                        "status": 200,
                        "mimeType": "application/vnd.apple.mpegurl",
                        "headers": {},
                    },
                },
            }
        ]
        res = sniff_page(
            "https://spa.example/watch/9",
            html_text=spa_html,
            event_provider=lambda _url: cdp_events,
            resolve_dns=False,
        )
        self.assertEqual(len(res.media), 1)
        self.assertEqual(res.media[0].url, "https://cdn.example/spa/video.m3u8")
        self.assertEqual(res.media[0].source, "dynamic")

    def test_sniff_page_skips_dynamic_when_static_found_primary_media(self):
        html = '<html><body><video src="https://cdn.example/movie.mp4"></video></body></html>'
        with patch.object(sniffer, "sniff_dynamic_cdp") as mock_dyn:
            res = sniff_page("https://site.example/watch", html_text=html, allow_dynamic=True, resolve_dns=False)
            mock_dyn.assert_not_called()
            self.assertEqual(len(res.media), 1)
            self.assertEqual(res.media[0].url, "https://cdn.example/movie.mp4")

    def test_missing_browser_binary_returns_clean_error(self):
        with patch.object(sniffer, "find_chromium_binary", return_value=None):
            res = sniff_dynamic_cdp("https://site.example/watch", resolve_dns=False)
            self.assertEqual(res.media, [])
            self.assertTrue(res.errors)
            self.assertIn("Chromium", res.errors[0])

    def test_ad_and_preview_heuristics_avoid_false_positives(self):
        self.assertTrue(is_ad_or_preview_url("https://cdn.example/ads/spot.mp4"))
        self.assertTrue(is_ad_or_preview_url("https://cdn.example/video/teaser.mp4"))
        self.assertTrue(is_ad_or_preview_url("https://cdn.example/clip.mp4", duration_seconds=5.0))
        self.assertTrue(is_ad_or_preview_url("https://cdn.example/stub.mp4", filesize_bytes=12000, kind="video"))
        self.assertFalse(is_ad_or_preview_url("https://cdn.example/download/lecture.mp4", duration_seconds=120.0))
        self.assertFalse(is_ad_or_preview_url("https://cdn.example/uploads/header_video.mp4", duration_seconds=45.0))


if __name__ == "__main__":
    unittest.main()
