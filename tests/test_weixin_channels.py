"""Offline loopback unit tests for clean-room WeChat Channels extractor (G11)."""

from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import threading
import unittest
from urllib.error import URLError

from linkget.weixin_channels import (
    CHANNELS_FEED_INFO_PATH,
    YUANBAO_PARSE_PATH,
    ChannelsApiError,
    ChannelsAuthRequiredError,
    ChannelsNotFoundError,
    compute_stable_dedup_id,
    extract_channels_feed,
    is_weixin_channels_url,
    parse_channels_url,
    parse_feed_payload,
    redact_channels_text,
    validate_api_url,
)


class _LoopbackApiServer:
    """Offline loopback HTTP server simulating Yuanbao + WeChat Channels endpoints."""

    def __init__(self, routes: dict[str, object]) -> None:
        self.routes = routes
        self.requests: list[dict[str, object]] = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:  # noqa: N802
                length = int(self.headers.get("Content-Length", "0"))
                raw_body = self.rfile.read(length)
                try:
                    parsed_body = json.loads(raw_body.decode("utf-8"))
                except Exception:
                    parsed_body = None
                outer.requests.append(
                    {
                        "path": self.path,
                        "cookie": self.headers.get("Cookie"),
                        "body": parsed_body,
                    }
                )
                responder = outer.routes.get(self.path)
                if responder is None:
                    self.send_response(404)
                    self.end_headers()
                    return
                if callable(responder):
                    status, headers, payload = responder(self.headers, parsed_body)
                else:
                    status, headers, payload = responder
                self.send_response(status)
                for key, value in headers.items():
                    self.send_header(key, value)
                self.end_headers()
                if isinstance(payload, bytes):
                    self.wfile.write(payload)
                elif isinstance(payload, str):
                    self.wfile.write(payload.encode("utf-8"))
                else:
                    self.wfile.write(json.dumps(payload).encode("utf-8"))

            def log_message(self, format: str, *args: object) -> None:
                return

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.base_url = f"http://127.0.0.1:{self._server.server_port}"
        self._thread = threading.Thread(
            target=self._server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True
        )

    def __enter__(self) -> "_LoopbackApiServer":
        self._thread.start()
        return self

    def __exit__(self, *args: object) -> None:
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=2)


class UrlAndSsrfTests(unittest.TestCase):
    def test_url_matching_and_normalization(self) -> None:
        info = parse_channels_url("http://www.weixin.qq.com/sph/AbC123_xy/?from=singlemessage")
        self.assertEqual(info.kind, "share")
        self.assertEqual(info.share_code, "AbC123_xy")
        self.assertEqual(info.canonical_url, "https://weixin.qq.com/sph/AbC123_xy")
        self.assertTrue(is_weixin_channels_url("https://weixin.qq.com/sph/AbC123_xy"))

        feed_info = parse_channels_url(
            "https://channels.weixin.qq.com/web/pages/feed?oid=123456&nid=secret_nonce_9"
        )
        self.assertEqual(feed_info.kind, "feed")
        self.assertEqual(feed_info.object_id, "123456")
        self.assertEqual(feed_info.object_nonce_id, "secret_nonce_9")
        self.assertNotIn("secret_nonce_9", feed_info.canonical_url)
        self.assertTrue(
            is_weixin_channels_url("https://channels.weixin.qq.com/web/pages/feed?oid=1&nid=2")
        )

    def test_rejects_invalid_or_unsafe_urls(self) -> None:
        invalid_urls = [
            "",
            "https://evil-weixin.qq.com/sph/AbC12345",
            "https://weixin.qq.com.evil.com/sph/AbC12345",
            "https://weixin.qq.com/other/AbC12345",
            "https://user:pass@weixin.qq.com/sph/AbC12345",
            "https://weixin.qq.com:8443/sph/AbC12345",
            "https://channels.weixin.qq.com/web/pages/feed",
            "https://channels.weixin.qq.com/unknown",
            "javascript:alert(1)",
            "https://weixin.qq.com/sph/AbC12345\r\nX-Test: 1",
        ]
        for url in invalid_urls:
            with self.subTest(url=url):
                self.assertFalse(is_weixin_channels_url(url))
                with self.assertRaises(ValueError):
                    parse_channels_url(url)

    def test_ssrf_api_url_validation(self) -> None:
        self.assertEqual(
            validate_api_url("https://yuanbao.tencent.com/api/parse"),
            "https://yuanbao.tencent.com/api/parse",
        )
        self.assertEqual(
            validate_api_url("https://channels.weixin.qq.com/finder-preview/api/feed/get_feed_info"),
            "https://channels.weixin.qq.com/finder-preview/api/feed/get_feed_info",
        )

        disallowed = [
            "http://yuanbao.tencent.com/api/parse",
            "https://yuanbao.tencent.com:8443/api/parse",
            "http://127.0.0.1:8080/api/parse",
            "http://169.254.169.254/latest/meta-data/",
            "http://10.0.0.1/api/parse",
            "https://yuanbao.tencent.com.attacker.example/api/parse",
            "https://user:pass@yuanbao.tencent.com/api/parse",
            "https://yuanbao.tencent.com/api/parse#frag",
            "file:///etc/passwd",
        ]
        for url in disallowed:
            with self.subTest(url=url):
                with self.assertRaises(ValueError):
                    validate_api_url(url)

        # Loopback opt-in allows localhost/127.0.0.1 but still blocks metadata/private IPs.
        self.assertEqual(
            validate_api_url("http://127.0.0.1:12345/api/parse", allow_loopback=True),
            "http://127.0.0.1:12345/api/parse",
        )
        for still_blocked in (
            "http://169.254.169.254/latest/meta-data/",
            "http://10.0.0.5/api/parse",
            "https://evil.example/api/parse",
        ):
            with self.subTest(url=still_blocked):
                with self.assertRaises(ValueError):
                    validate_api_url(still_blocked, allow_loopback=True)


class AuthAndRedactionTests(unittest.TestCase):
    def test_missing_or_malformed_hy_token_fails_before_network(self) -> None:
        class FailOpener:
            def open(self, *args: object, **kwargs: object) -> object:
                raise AssertionError("Network must not be called without a valid hy_token")

        for bad_token in (None, "", "   ", "abc;evil=1", "abc\r\nX-Injected: 1"):
            with self.subTest(token=bad_token):
                with self.assertRaises(ChannelsAuthRequiredError):
                    extract_channels_feed(
                        "https://weixin.qq.com/sph/AbCdEf12",
                        hy_token=bad_token,
                        opener=FailOpener(),
                    )

    def test_expired_token_401_and_api_auth_error_redacted(self) -> None:
        secret = "SUPER_SECRET_HY_TOKEN_98765"
        routes = {
            YUANBAO_PARSE_PATH: (
                401,
                {"Content-Type": "application/json"},
                {"code": 401, "msg": f"hy_token={secret} expired"},
            )
        }
        with _LoopbackApiServer(routes) as server:
            with self.assertRaises(ChannelsAuthRequiredError) as ctx:
                extract_channels_feed(
                    "https://weixin.qq.com/sph/AbCdEf12",
                    hy_token=secret,
                    yuanbao_base_url=server.base_url,
                    channels_base_url=server.base_url,
                    allow_loopback=True,
                )
            self.assertNotIn(secret, str(ctx.exception))

        routes_json_auth = {
            YUANBAO_PARSE_PATH: (
                200,
                {"Content-Type": "application/json"},
                {"code": 10001, "msg": f"登录已过期 hy_token={secret}"},
            )
        }
        with _LoopbackApiServer(routes_json_auth) as server:
            with self.assertRaises(ChannelsAuthRequiredError) as ctx:
                extract_channels_feed(
                    "https://weixin.qq.com/sph/AbCdEf12",
                    hy_token=secret,
                    yuanbao_base_url=server.base_url,
                    channels_base_url=server.base_url,
                    allow_loopback=True,
                )
            self.assertNotIn(secret, str(ctx.exception))

    def test_redirect_and_network_error_redaction(self) -> None:
        secret = "TOKEN_NEVER_LEAK_42"
        routes = {
            YUANBAO_PARSE_PATH: (
                302,
                {"Location": "http://169.254.169.254/latest/meta-data/"},
                b"",
            )
        }
        with _LoopbackApiServer(routes) as server:
            with self.assertRaises(ChannelsApiError) as ctx:
                extract_channels_feed(
                    "https://weixin.qq.com/sph/AbCdEf12",
                    hy_token=secret,
                    yuanbao_base_url=server.base_url,
                    channels_base_url=server.base_url,
                    allow_loopback=True,
                )
            self.assertNotIn(secret, str(ctx.exception))

        class FailingOpener:
            def open(self, req: object, timeout: float = 10.0) -> object:
                raise URLError(
                    f"failed https://yuanbao.tencent.com/api/parse?hy_token={secret}&sign=xyz Cookie: hy_token={secret}"
                )

        with self.assertRaises(ChannelsApiError) as ctx:
            extract_channels_feed(
                "https://weixin.qq.com/sph/AbCdEf12",
                hy_token=secret,
                opener=FailingOpener(),
            )
        err_msg = str(ctx.exception)
        self.assertNotIn(secret, err_msg)
        self.assertNotIn("sign=xyz", err_msg)

        redacted = redact_channels_text(
            "Cookie: hy_token=abc123\nhttps://user:topsecret@channels.weixin.qq.com/p?nid=secret99&k=1",
            secrets=("abc123",),
        )
        self.assertNotIn("abc123", redacted)
        self.assertNotIn("topsecret", redacted)
        self.assertNotIn("secret99", redacted)
        self.assertIn("[REDACTED]", redacted)

        # Cross-host credential confusion must be rejected (never send hy_token to channels.weixin.qq.com).
        with self.assertRaises(ValueError):
            extract_channels_feed(
                "https://weixin.qq.com/sph/AbCdEf12",
                hy_token="tok_secret",
                yuanbao_base_url="https://channels.weixin.qq.com",
            )


class TwoStepExtractionTests(unittest.TestCase):
    def test_video_extraction_dedup_and_cookie_scoping(self) -> None:
        secret_token = "VALID_HY_TOKEN_001"
        feed_payload = {
            "errCode": 0,
            "data": {
                "object": {
                    "id": "obj_998877",
                    "createtime": 1712908800,
                    "contact": {"nickname": "旅行摄影师", "username": "v2_finder_author_1"},
                    "objectDesc": {
                        "mediaType": 4,
                        "description": "京都雨夜街拍\n第二行补充说明",
                        "media": [
                            {
                                "mediaType": 4,
                                "url": "https://finder.video.qq.com/251/20302/stodownload?encfilekey=abc",
                                "urlToken": "&token=tok1",
                                "coverUrl": "https://findermp.video.qq.com/cover.jpg",
                                "width": 1080,
                                "height": 1920,
                                "videoBitrate": 2500000,
                                "fileSize": 8000000,
                                "spec": [
                                    {
                                        "fileFormat": "xWT158",
                                        "codingFormat": "h265",
                                        "width": 1080,
                                        "height": 1920,
                                        "videoBitrate": 4200000,
                                        "fileSize": 12500000,
                                        "decodeKey": "123456789",
                                    },
                                    {
                                        "fileFormat": "xWT111",
                                        "codingFormat": "h264",
                                        "width": 720,
                                        "height": 1280,
                                        "videoBitrate": 1800000,
                                        "fileSize": 5200000,
                                    },
                                ],
                            }
                        ],
                    },
                }
            },
        }

        def handle_yuanbao(headers: object, body: dict[str, object]) -> tuple[int, dict[str, str], dict[str, object]]:
            if body.get("shareCode") in {"ShareCodeAAA", "ShareCodeBBB"}:
                return (
                    200,
                    {"Content-Type": "application/json"},
                    {"code": 0, "data": {"objectId": "obj_998877", "objectNonceId": "nonce_xyz"}},
                )
            return (404, {"Content-Type": "application/json"}, {"code": 404})

        routes = {
            YUANBAO_PARSE_PATH: handle_yuanbao,
            CHANNELS_FEED_INFO_PATH: (200, {"Content-Type": "application/json"}, feed_payload),
        }
        with _LoopbackApiServer(routes) as server:
            feed_a = extract_channels_feed(
                "https://weixin.qq.com/sph/ShareCodeAAA",
                hy_token=secret_token,
                yuanbao_base_url=server.base_url,
                channels_base_url=server.base_url,
                allow_loopback=True,
            )
            feed_b = extract_channels_feed(
                "https://weixin.qq.com/sph/ShareCodeBBB",
                hy_token=secret_token,
                yuanbao_base_url=server.base_url,
                channels_base_url=server.base_url,
                allow_loopback=True,
            )

            # Verify hy_token cookie is sent ONLY to Yuanbao, never to get_feed_info.
            yuanbao_reqs = [r for r in server.requests if r["path"] == YUANBAO_PARSE_PATH]
            feed_reqs = [r for r in server.requests if r["path"] == CHANNELS_FEED_INFO_PATH]
            self.assertEqual(len(yuanbao_reqs), 2)
            self.assertEqual(len(feed_reqs), 2)
            self.assertEqual(yuanbao_reqs[0]["cookie"], f"hy_token={secret_token}")
            self.assertIsNone(feed_reqs[0]["cookie"])

        self.assertEqual(feed_a.media_type, "video")
        self.assertEqual(feed_a.title, "京都雨夜街拍")
        self.assertEqual(feed_a.author, "旅行摄影师")
        self.assertEqual(feed_a.author_id, "v2_finder_author_1")
        self.assertEqual(feed_a.created_at, 1712908800)
        self.assertEqual(feed_a.cover_url, "https://findermp.video.qq.com/cover.jpg")
        self.assertEqual(feed_a.photos, ())
        self.assertGreaterEqual(len(feed_a.video_formats), 2)
        self.assertEqual(feed_a.video_formats[0].codec, "h265")
        self.assertEqual(feed_a.video_formats[0].height, 1920)
        self.assertEqual(feed_a.video_formats[0].decode_key, "123456789")
        self.assertTrue(any(f.codec == "h264" for f in feed_a.video_formats))

        # Varying share codes for the same post produce identical stable dedup_id.
        self.assertEqual(feed_a.dedup_id, feed_b.dedup_id)
        self.assertEqual(
            feed_a.dedup_id,
            compute_stable_dedup_id("v2_finder_author_1", 1712908800),
        )

    def test_gallery_extraction_and_direct_feed_url_skips_yuanbao(self) -> None:
        gallery_payload = {
            "errCode": 0,
            "data": {
                "object": {
                    "id": "obj_gallery_1",
                    "createtime": 1713000000,
                    "contact": {"nickname": "插画集"},
                    "objectDesc": {
                        "mediaType": 2,
                        "title": "春日手账九宫格",
                        "media": [
                            {"mediaType": 2, "url": "https://mmbiz.qpic.cn/p1.jpg", "width": 1080, "height": 1440},
                            {"mediaType": 2, "url": "https://mmbiz.qpic.cn/p2.jpg", "width": 1080, "height": 1440},
                            # Unsafe URL should be filtered out silently.
                            {"mediaType": 2, "url": "file:///etc/passwd"},
                            {"mediaType": 2, "url": "http://169.254.169.254/ssrf.jpg"},
                            {"mediaType": 2, "url": "https://[::ffff:169.254.169.254]/ssrf.jpg"},
                        ],
                    },
                }
            },
        }
        routes = {
            CHANNELS_FEED_INFO_PATH: (200, {"Content-Type": "application/json"}, gallery_payload),
        }
        with _LoopbackApiServer(routes) as server:
            feed = extract_channels_feed(
                "https://channels.weixin.qq.com/web/pages/feed?oid=obj_gallery_1&nid=nonce_direct",
                hy_token=None,
                yuanbao_base_url=server.base_url,
                channels_base_url=server.base_url,
                allow_loopback=True,
            )
            self.assertEqual(len(server.requests), 1)
            self.assertEqual(server.requests[0]["path"], CHANNELS_FEED_INFO_PATH)

        self.assertEqual(feed.media_type, "gallery")
        self.assertEqual(feed.title, "春日手账九宫格")
        self.assertEqual(feed.video_formats, ())
        self.assertEqual(len(feed.photos), 2)
        self.assertEqual([p.index for p in feed.photos], [1, 2])
        self.assertEqual(feed.photos[0].url, "https://mmbiz.qpic.cn/p1.jpg")
        self.assertEqual(feed.cover_url, "https://mmbiz.qpic.cn/p1.jpg")

    def test_unexpected_payloads_and_not_found_errors(self) -> None:
        # Non-JSON response
        with _LoopbackApiServer(
            {YUANBAO_PARSE_PATH: (200, {"Content-Type": "text/html"}, "<html>broken</html>")}
        ) as server:
            with self.assertRaises(ChannelsApiError):
                extract_channels_feed(
                    "https://weixin.qq.com/sph/AbCdEf12",
                    hy_token="tok_valid",
                    yuanbao_base_url=server.base_url,
                    channels_base_url=server.base_url,
                    allow_loopback=True,
                )

        # JSON array root
        with _LoopbackApiServer(
            {YUANBAO_PARSE_PATH: (200, {"Content-Type": "application/json"}, [1, 2, 3])}
        ) as server:
            with self.assertRaises(ChannelsApiError):
                extract_channels_feed(
                    "https://weixin.qq.com/sph/AbCdEf12",
                    hy_token="tok_valid",
                    yuanbao_base_url=server.base_url,
                    channels_base_url=server.base_url,
                    allow_loopback=True,
                )

        # Missing objectNonceId
        with _LoopbackApiServer(
            {YUANBAO_PARSE_PATH: (200, {"Content-Type": "application/json"}, {"code": 0, "data": {"objectId": "only"}})}
        ) as server:
            with self.assertRaises(ChannelsApiError):
                extract_channels_feed(
                    "https://weixin.qq.com/sph/AbCdEf12",
                    hy_token="tok_valid",
                    yuanbao_base_url=server.base_url,
                    channels_base_url=server.base_url,
                    allow_loopback=True,
                )

        # Deleted / not-found feed
        with _LoopbackApiServer(
            {
                CHANNELS_FEED_INFO_PATH: (
                    200,
                    {"Content-Type": "application/json"},
                    {"errCode": -4001, "errMsg": "feed deleted"},
                )
            }
        ) as server:
            with self.assertRaises(ChannelsNotFoundError):
                extract_channels_feed(
                    "https://channels.weixin.qq.com/web/pages/feed?oid=obj1&nid=nonce1",
                    yuanbao_base_url=server.base_url,
                    channels_base_url=server.base_url,
                    allow_loopback=True,
                )

        # Malformed media field / empty media
        with self.assertRaises(ChannelsApiError):
            parse_feed_payload({"object": {"objectDesc": {"media": "not-a-list"}}}, canonical_url="https://weixin.qq.com/sph/abc1")
        with self.assertRaises(ChannelsApiError):
            parse_feed_payload({"object": {"objectDesc": {"media": []}}}, canonical_url="https://weixin.qq.com/sph/abc1")


if __name__ == "__main__":
    unittest.main()
