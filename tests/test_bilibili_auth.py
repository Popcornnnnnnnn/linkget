import http.server
import json
import threading
import unittest
from urllib.parse import parse_qs

from linkget.bilibili_auth import (
    BiliAuthError,
    BiliAuthResult,
    QrSession,
    login_bilibili_qr,
    poll_bilibili_qr,
    redact_auth_secrets,
    refresh_bilibili_token,
    render_qr_ascii,
    request_bilibili_qr,
    sign_bilibili_tv_params,
)


class _LoopbackAuthServer:
    def __init__(self, responder):
        self._responder = responder
        self.calls: list[tuple[str, str, str]] = []
        outer = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def _handle(self, method: str):
                length = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(length).decode("utf-8", errors="replace") if length else ""
                outer.calls.append((method, self.path, body))
                status, payload, extra_headers = outer._responder(method, self.path, body, dict(self.headers))
                raw = payload.encode("utf-8") if isinstance(payload, str) else json.dumps(payload).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                for hkey, hval in extra_headers:
                    self.send_header(hkey, hval)
                self.end_headers()
                self.wfile.write(raw)

            def do_GET(self):
                self._handle("GET")

            def do_POST(self):
                self._handle("POST")

            def log_message(self, fmt, *args):
                pass

        self._server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.base_url = f"http://127.0.0.1:{self._server.server_port}"
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    def __enter__(self):
        self._thread.start()
        return self

    def __exit__(self, exc_type, exc, tb):
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=3)


class BilibiliAuthTests(unittest.TestCase):
    def test_tv_sign_determinism_and_no_appsec_leak(self):
        s1 = sign_bilibili_tv_params({"local_id": "0", "auth_code": "abc"}, appkey="key1", appsec="sec1", ts=1700000000)
        s2 = sign_bilibili_tv_params({"auth_code": "abc", "local_id": "0"}, appkey="key1", appsec="sec1", ts=1700000000)
        self.assertEqual(s1, s2)
        self.assertEqual(len(s1["sign"]), 32)
        self.assertNotIn("appsec", s1)

    def test_tv_qr_flow_waiting_scanned_confirmed_with_profile(self):
        poll_step = {"n": 0}
        seen_statuses: list[str] = []
        seen_qr: list[str] = []

        def responder(method, path, body, headers):
            if path == "/x/passport-tv-login/qrcode/auth_code":
                params = parse_qs(body)
                self.assertIn("sign", params)
                self.assertIn("appkey", params)
                return 200, {
                    "code": 0,
                    "data": {
                        "url": "https://passport.bilibili.com/h5-app/passport/login/scan?navhide=1&auth_code=auth_tv_123456",
                        "auth_code": "auth_tv_123456",
                    },
                }, []
            if path == "/x/passport-tv-login/qrcode/poll":
                poll_step["n"] += 1
                if poll_step["n"] == 1:
                    return 200, {"code": 86039, "message": "not scanned yet"}, []
                if poll_step["n"] == 2:
                    return 200, {"code": 86090, "message": "scanned"}, []
                return 200, {
                    "code": 0,
                    "data": {
                        "token_info": {
                            "mid": 987654,
                            "access_token": "tok_access_secret_999",
                            "refresh_token": "tok_refresh_secret_888",
                            "expires_in": 86400,
                        },
                        "cookie_info": {
                            "cookies": [
                                {"name": "SESSDATA", "value": "sess_secret_777"},
                                {"name": "bili_jct", "value": "csrf_secret_666"},
                                {"name": "DedeUserID", "value": "987654"},
                            ]
                        },
                    },
                }, []
            if path == "/x/web-interface/nav":
                self.assertIn("SESSDATA=sess_secret_777", headers.get("Cookie", ""))
                return 200, {
                    "code": 0,
                    "data": {
                        "mid": 987654,
                        "uname": "BiliUser",
                        "vip_label": {"text": "年度大会员"},
                    },
                }, []
            return 404, {"code": -404}, []

        with _LoopbackAuthServer(responder) as srv:
            result = login_bilibili_qr(
                mode="tv",
                poll_interval=0.0,
                on_qr=lambda sess, art: seen_qr.append(art),
                on_status=lambda st: seen_statuses.append(st.status),
                base_url=srv.base_url,
                nav_base_url=srv.base_url,
                sleep_fn=lambda _: None,
            )

        self.assertIsInstance(result, BiliAuthResult)
        self.assertEqual(seen_statuses, ["waiting", "scanned", "confirmed"])
        self.assertEqual(len(seen_qr), 1)
        self.assertTrue(any(ch in seen_qr[0] for ch in ("█", "▀", "▄")))
        self.assertEqual(result.mid, 987654)
        self.assertEqual(result.uname, "BiliUser")
        self.assertEqual(result.vip_label, "年度大会员")
        self.assertEqual(result.access_token, "tok_access_secret_999")
        self.assertEqual(result.refresh_token, "tok_refresh_secret_888")
        self.assertEqual(result.cookies["SESSDATA"], "sess_secret_777")
        self.assertIsNotNone(result.expires_at)

        # repr() must never expose secrets
        r = repr(result)
        self.assertNotIn("tok_access_secret_999", r)
        self.assertNotIn("tok_refresh_secret_888", r)
        self.assertNotIn("sess_secret_777", r)
        self.assertNotIn("csrf_secret_666", r)

    def test_web_qr_poll_confirmed_and_expired(self):
        def responder(method, path, body, headers):
            if path == "/x/passport-login/web/qrcode/generate":
                return 200, {
                    "code": 0,
                    "data": {
                        "url": "https://passport.bilibili.com/h5-app/passport/login/scan?qrcode_key=web_key_abc",
                        "qrcode_key": "web_key_abc",
                    },
                }, []
            if path.startswith("/x/passport-login/web/qrcode/poll"):
                if "expired_key" in path:
                    return 200, {"code": 0, "data": {"code": 86038, "message": "expired"}}, []
                return 200, {
                    "code": 0,
                    "data": {
                        "code": 0,
                        "refresh_token": "web_refresh_1234",
                        "url": "https://passport.biligame.com/x/passport-login/web/crossDomain?DedeUserID=42&bili_jct=web_jct_5678",
                    },
                }, [("Set-Cookie", "SESSDATA=web_sess_9012; Path=/; HttpOnly")]
            return 404, {"code": -404}, []

        with _LoopbackAuthServer(responder) as srv:
            session = request_bilibili_qr(mode="web", base_url=srv.base_url)
            self.assertEqual(session.mode, "web")
            self.assertNotIn("web_key_abc", repr(session))

            confirmed = poll_bilibili_qr(session, base_url=srv.base_url, fetch_profile=False)
            self.assertEqual(confirmed.status, "confirmed")
            assert confirmed.result is not None
            self.assertEqual(confirmed.result.mid, 42)
            self.assertEqual(confirmed.result.cookies["SESSDATA"], "web_sess_9012")
            self.assertEqual(confirmed.result.cookies["bili_jct"], "web_jct_5678")
            self.assertEqual(confirmed.result.refresh_token, "web_refresh_1234")

            expired = poll_bilibili_qr(
                QrSession(auth_code="expired_key", qr_url="https://example.com", mode="web"),
                base_url=srv.base_url,
                fetch_profile=False,
            )
            self.assertEqual(expired.status, "expired")

    def test_refresh_bilibili_token_and_secret_redaction_on_errors(self):
        def responder(method, path, body, headers):
            params = parse_qs(body)
            if params.get("access_token") == ["bad_access_tok_9999"]:
                # Deliberately echo secrets in HTTP 400 error body to test redaction!
                return 400, (
                    '{"code":-101,"message":"bad access_token=bad_access_tok_9999 '
                    'refresh_token=bad_refresh_tok_8888 SESSDATA=leaked_sess_7777"}'
                ), []
            return 200, {
                "code": 0,
                "data": {
                    "token_info": {
                        "mid": 777,
                        "access_token": "new_access_1111",
                        "refresh_token": "new_refresh_2222",
                        "expires_in": 3600,
                    },
                    "cookie_info": {
                        "cookies": [
                            {"name": "SESSDATA", "value": "new_sess_3333"},
                            {"name": "bili_jct", "value": "new_jct_4444"},
                        ]
                    },
                },
            }, []

        with _LoopbackAuthServer(responder) as srv:
            refreshed = refresh_bilibili_token(
                "old_access_1111",
                "old_refresh_2222",
                base_url=srv.base_url,
                fetch_profile=False,
            )
            self.assertEqual(refreshed.mid, 777)
            self.assertEqual(refreshed.access_token, "new_access_1111")
            self.assertEqual(refreshed.refresh_token, "new_refresh_2222")
            self.assertEqual(refreshed.cookies["SESSDATA"], "new_sess_3333")

            with self.assertRaises(BiliAuthError) as ctx:
                refresh_bilibili_token(
                    "bad_access_tok_9999",
                    "bad_refresh_tok_8888",
                    base_url=srv.base_url,
                    fetch_profile=False,
                )
            err_msg = str(ctx.exception)
            self.assertNotIn("bad_access_tok_9999", err_msg)
            self.assertNotIn("bad_refresh_tok_8888", err_msg)
            self.assertNotIn("leaked_sess_7777", err_msg)
            self.assertIn("<redacted>", err_msg)

    def test_render_qr_ascii_and_fallback(self):
        url = "https://passport.bilibili.com/h5-app/passport/login/scan?navhide=1&auth_code=abcdef0123456789"
        rendered = render_qr_ascii(url)
        lines = rendered.splitlines()
        self.assertGreater(len(lines), 10)
        self.assertEqual(len({len(line) for line in lines}), 1)
        self.assertTrue(any(ch in rendered for ch in ("█", "▀", "▄")))

        # Very long URL (> version 9 capacity) falls back cleanly to framed URL display
        long_url = "https://passport.bilibili.com/scan?" + "x" * 300
        fallback = render_qr_ascii(long_url)
        self.assertIn(long_url, fallback)

        with self.assertRaises(ValueError):
            render_qr_ascii("   ")

    def test_redact_auth_secrets_helper(self):
        raw = (
            'GET /poll?qrcode_key=qk12345&SESSDATA=sd99999 '
            'Cookie: bili_jct=bj88888 {"refresh_token": "rt77777"}'
        )
        redacted = redact_auth_secrets(raw, secrets=("custom_secret_42",))
        for secret in ("qk12345", "sd99999", "bj88888", "rt77777"):
            self.assertNotIn(secret, redacted)
        self.assertNotIn("custom_secret_42", redact_auth_secrets("err custom_secret_42", ("custom_secret_42",)))


if __name__ == "__main__":
    unittest.main()
