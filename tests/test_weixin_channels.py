"""Offline loopback unit tests for clean-room WeChat Channels extractor (G11)."""

from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
import threading
import unittest
from urllib.error import HTTPError, URLError

from linkget import accounts, failures, inspect_url, secure_store
from linkget.weixin_channels import (
    CHANNELS_FEED_INFO_PATH,
    CHANNELS_FEED_REFERER_PATH,
    YUANBAO_PARSE_PATH,
    ChannelsApiError,
    ChannelsAuthRequiredError,
    ChannelsNotFoundError,
    check_yuanbao_account,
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
                        "referer": self.headers.get("Referer"),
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

        preview_info = parse_channels_url(
            "https://channels.weixin.qq.com/finder-preview/pages/feed?eid=export_abc&token=secret_gen_tok"
        )
        self.assertEqual(preview_info.kind, "feed")
        self.assertEqual(preview_info.export_id, "export_abc")
        self.assertEqual(preview_info.general_token, "secret_gen_tok")
        self.assertNotIn("secret_gen_tok", preview_info.canonical_url)
        self.assertEqual(
            preview_info.canonical_url,
            "https://channels.weixin.qq.com/finder-preview/pages/feed",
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


class YuanbaoAccountTests(unittest.TestCase):
    COOKIES = {"hy_token": "t1", "hy_user": "u1", "hy_source": "web"}

    def _check(self, body, status=200):
        class Opener:
            def open(self, request, timeout):
                self.request = request
                if status != 200:
                    raise HTTPError(request.full_url, status, "rejected", {}, io.BytesIO(b"{}"))
                if isinstance(body, Exception):
                    raise body
                return io.BytesIO(body if isinstance(body, bytes) else json.dumps(body).encode())

        opener = Opener()
        state = check_yuanbao_account(self.COOKIES, opener=opener)
        self.assertEqual(opener.request.full_url, "https://yuanbao.tencent.com/api/getuserinfo")
        self.assertEqual(opener.request.get_header("Cookie"), "hy_token=t1; hy_user=u1; hy_source=web")
        return state

    def test_only_a_named_member_counts_as_signed_in(self):
        self.assertEqual(self._check({"userId": "9", "userType": "external", "weixinName": "Reader"}), "valid")
        self.assertEqual(self._check({"userId": "9", "userType": "anonUser"}), "guest")
        self.assertEqual(self._check({"userId": "9", "userType": "x", "AnonUser": {"isAnon": True}}), "guest")
        self.assertEqual(self._check({}, status=401), "invalid")
        self.assertEqual(check_yuanbao_account({}), "invalid")

    def test_an_unclear_answer_is_neither_signed_in_nor_rejected(self):
        for body, status in (({}, 200), ([], 200), (b"<html>", 200), ({}, 403), ({}, 503), (URLError("offline"), 200)):
            with self.subTest(body=body, status=status):
                self.assertEqual(self._check(body, status), "unverified")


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
            if body.get("type") == "video_channel_url" and body.get("scene") == 1 and body.get("url") in {
                "https://weixin.qq.com/sph/ShareCodeAAA",
                "https://weixin.qq.com/sph/ShareCodeBBB",
            }:
                return (
                    200,
                    {"Content-Type": "application/json"},
                    {
                        "code": 0,
                        "data": {
                            "playable_url": "https://channels.weixin.qq.com/finder-preview/pages/feed?token=gen_tok_xyz&eid=eid_998877",
                            "wx_export_id": "eid_998877",
                        },
                    },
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
            self.assertEqual(
                feed_reqs[0]["body"],
                {"baseReq": {"generalToken": "gen_tok_xyz"}, "exportId": "eid_998877"},
            )
            self.assertEqual(
                feed_reqs[0]["referer"],
                f"{server.base_url}{CHANNELS_FEED_REFERER_PATH}",
            )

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


class LiveProtocolAndClassificationTests(unittest.TestCase):
    def test_yuanbao_three_cookie_bundle_and_live_feed_info_schema(self) -> None:
        self.assertEqual(YUANBAO_PARSE_PATH, "/api/weixin/get_parse_result")

        def handle_yuanbao(headers: object, body: dict[str, object]) -> tuple[int, dict[str, str], dict[str, object]]:
            cookie_hdr = str(headers.get("Cookie") or "")
            # Live Yuanbao requires all 3 cookies together; hy_token alone returns HTTP 401.
            if not ("hy_token=TOK_1" in cookie_hdr and "hy_user=USER_2" in cookie_hdr and "hy_source=web" in cookie_hdr):
                return (401, {"Content-Type": "application/json"}, {"code": 401, "msg": "missing cookies"})
            if body != {
                "type": "video_channel_url",
                "url": "https://weixin.qq.com/sph/AALlDB2hSS",
                "scene": 1,
            }:
                return (400, {"Content-Type": "application/json"}, {"code": 400, "msg": "bad payload"})
            return (
                200,
                {"Content-Type": "application/json"},
                {
                    "code": 0,
                    "msg": "",
                    "data": {
                        "wx_export_id": "export/live_eid_1",
                        "playable_url": "https://channels.weixin.qq.com/finder-preview/pages/feed?appid=1&eid=export%2Flive_eid_1&token=live_gen_tok_99",
                    },
                },
            )

        live_feed_response = {
            "errCode": 0,
            "errMsg": "",
            "data": {
                "authorInfo": {
                    "nickname": "网易音乐频道",
                    "headImgUrl": "https://wx.qlogo.cn/finderhead/ver_1/avatar",
                },
                "feedInfo": {
                    "picInfo": [],
                    "videoUrl": "https://finder.video.qq.com/251/20302/stodownload?k=h264",
                    "description": "深夜民谣现场\n第二行简介",
                    "mediaType": 4,
                    "favCountFmt": "1.2万",
                    "likeCountFmt": "7379",
                    "forwardCountFmt": "2560",
                    "commentCountFmt": "182",
                    "h264VideoInfo": {
                        "videoUrl": "https://finder.video.qq.com/251/20302/stodownload?k=h264",
                        "width": 720,
                        "height": 1280,
                        "bitrate": 533000,
                        "fileSize": 2817624,
                    },
                    "h265VideoInfo": {
                        "videoUrl": "https://finder.video.qq.com/251/20302/stodownload?k=h265",
                        "width": 1080,
                        "height": 1920,
                        "bitrate": 1200000,
                        "fileSize": 4100000,
                    },
                    "createtime": 1784102554,
                    "coverUrl": "https://finder.video.qq.com/251/20304/stodownload?k=cover",
                },
                "sceneInfo": {"dynamicExportId": "export/dyn_1"},
            },
        }

        routes = {
            YUANBAO_PARSE_PATH: handle_yuanbao,
            CHANNELS_FEED_INFO_PATH: (200, {"Content-Type": "application/json"}, live_feed_response),
        }
        with _LoopbackApiServer(routes) as server:
            # Sending hy_token alone fails with 401 -> ChannelsAuthRequiredError
            with self.assertRaises(ChannelsAuthRequiredError) as ctx:
                extract_channels_feed(
                    "https://weixin.qq.com/sph/AALlDB2hSS",
                    hy_token="TOK_1",
                    yuanbao_base_url=server.base_url,
                    channels_base_url=server.base_url,
                    allow_loopback=True,
                )
            self.assertNotIn("TOK_1", str(ctx.exception))

            # Sending all 3 cookies succeeds end-to-end!
            feed = extract_channels_feed(
                "https://weixin.qq.com/sph/AALlDB2hSS",
                cookies={"hy_token": "TOK_1", "hy_user": "USER_2", "hy_source": "web"},
                yuanbao_base_url=server.base_url,
                channels_base_url=server.base_url,
                allow_loopback=True,
            )

            feed_req = [r for r in server.requests if r["path"] == CHANNELS_FEED_INFO_PATH][0]
            self.assertEqual(
                feed_req["body"],
                {"baseReq": {"generalToken": "live_gen_tok_99"}, "exportId": "export/live_eid_1"},
            )
            self.assertEqual(feed_req["referer"], f"{server.base_url}{CHANNELS_FEED_REFERER_PATH}")
            self.assertIsNone(feed_req["cookie"])

        self.assertEqual(feed.media_type, "video")
        self.assertEqual(feed.author, "网易音乐频道")
        self.assertEqual(feed.title, "深夜民谣现场")
        self.assertEqual(feed.created_at, 1784102554)
        self.assertEqual(feed.like_count_fmt, "7379")
        self.assertEqual(feed.fav_count_fmt, "1.2万")
        self.assertEqual(feed.comment_count_fmt, "182")
        self.assertEqual(feed.forward_count_fmt, "2560")
        self.assertEqual(len(feed.video_formats), 2)  # videoUrl deduplicated with h264VideoInfo!
        self.assertEqual({f.codec for f in feed.video_formats}, {"h264", "h265"})
        self.assertEqual(feed.video_formats[0].codec, "h265")  # 1080x1920 ranks above 720x1280
        self.assertEqual(feed.video_formats[0].height, 1920)
        self.assertEqual(feed.video_formats[1].codec, "h264")
        self.assertEqual(feed.video_formats[1].filesize_bytes, 2817624)

    def test_live_feed_info_video_url_fallback_and_pic_info_gallery(self) -> None:
        fallback_only = parse_feed_payload(
            {
                "errCode": 0,
                "data": {
                    "authorInfo": {"nickname": "创作者A"},
                    "feedInfo": {
                        "description": "纯 videoUrl 回退测试",
                        "createtime": 1784102500,
                        "videoUrl": "https://finder.video.qq.com/fallback.mp4",
                        "h264VideoInfo": {},
                        "h265VideoInfo": {},
                        "picInfo": [],
                    },
                },
            },
            canonical_url="https://weixin.qq.com/sph/Fallback1",
            share_code="Fallback1",
        )
        self.assertEqual(fallback_only.media_type, "video")
        self.assertEqual(len(fallback_only.video_formats), 1)
        self.assertEqual(fallback_only.video_formats[0].url, "https://finder.video.qq.com/fallback.mp4")

        gallery = parse_feed_payload(
            {
                "errCode": 0,
                "data": {
                    "authorInfo": {"nickname": "图文博主"},
                    "feedInfo": {
                        "description": "春日图文分享",
                        "createtime": 1784102600,
                        "mediaType": 2,
                        "videoUrl": "",
                        "picInfo": [
                            {"url": "https://mmbiz.qpic.cn/pic1.jpg", "width": 1080, "height": 1440},
                            "https://mmbiz.qpic.cn/pic2.jpg",
                            {"url": "http://169.254.169.254/ssrf.jpg"},
                        ],
                    },
                },
            },
            canonical_url="https://weixin.qq.com/sph/Gallery1",
            share_code="Gallery1",
        )
        self.assertEqual(gallery.media_type, "gallery")
        self.assertEqual(gallery.author, "图文博主")
        self.assertEqual(len(gallery.photos), 2)
        self.assertEqual([p.url for p in gallery.photos], ["https://mmbiz.qpic.cn/pic1.jpg", "https://mmbiz.qpic.cn/pic2.jpg"])
        self.assertEqual(gallery.cover_url, "https://mmbiz.qpic.cn/pic1.jpg")

    def test_channels_auth_error_classified_as_login_required_and_inspect_session_state(self) -> None:
        failure = failures.classify(
            ChannelsAuthRequiredError(
                "WeChat Channels share-code resolution requires a caller-supplied Yuanbao hy_token cookie."
            )
        )
        self.assertEqual(failure.category, "login_required")
        self.assertNotEqual(failure.category, "unknown")

        import os
        import tempfile
        from pathlib import Path
        from unittest import mock

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with mock.patch.object(accounts, "directory", return_value=root / "sessions"), \
                    mock.patch.dict(os.environ, {}, clear=False):
                os.environ.pop("LINKGET_YUANBAO_HY_TOKEN", None)
                missing_res = inspect_url.inspect_target(
                    "https://weixin.qq.com/sph/AALlDB2hSS",
                    no_network=True,
                )
                self.assertTrue(missing_res["ok"])
                self.assertTrue(missing_res["supports_auth"])
                self.assertEqual(missing_res["session_state"], "missing")

                # Saving encrypted secret flips session_state to "saved" without touching Keychain.
                kp = secure_store.MemoryKeyProvider()
                store = secure_store.SecretStore(root / "secure_sessions", key_provider=kp)
                store.save_secret("weixin_yuanbao_hy_token", b'{"hy_token":"tok"}')
                saved_res = inspect_url.inspect_target(
                    "https://weixin.qq.com/sph/AALlDB2hSS",
                    no_network=True,
                )
                self.assertTrue(saved_res["ok"])
                self.assertTrue(saved_res["supports_auth"])
                self.assertEqual(saved_res["session_state"], "saved")


if __name__ == "__main__":
    unittest.main()
