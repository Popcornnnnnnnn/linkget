"""Offline unit tests for linkget.isolated_browser (G20)."""
from __future__ import annotations

import base64
import hashlib
import io
import json
import os
from pathlib import Path
import signal
import socket
import stat
import struct
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch
import urllib.request

from linkget import isolated_browser
from linkget.isolated_browser import (
    BrowserCookie,
    BrowserNotFoundError,
    CdpError,
    allocate_local_cdp_port,
    build_browser_launch_args,
    cookies_to_netscape_txt,
    filter_cookies_by_domains,
    find_browser_executable,
    has_open_page,
    isolated_profile_dir,
    launch_login_window,
    needs_refresh,
    read_cookies_via_cdp,
    wait_for_account,
)
from linkget.proxy_net import ManagedProcessGroup

_WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


def _ws_read_exact(conn: socket.socket, n: int) -> bytes:
    buf = bytearray()
    while len(buf) < n:
        chunk = conn.recv(n - len(buf))
        if not chunk:
            raise EOFError("socket closed")
        buf.extend(chunk)
    return bytes(buf)


def _ws_send_server_frame(conn: socket.socket, opcode: int, payload: bytes) -> None:
    header = bytearray([0x80 | opcode])
    length = len(payload)
    if length < 126:
        header.append(length)
    elif length < 65536:
        header.append(126)
        header.extend(struct.pack("!H", length))
    else:
        header.append(127)
        header.extend(struct.pack("!Q", length))
    conn.sendall(bytes(header) + payload)


def _start_mock_cdp_ws_server(cookies_payload: list[dict[str, object]], *, fail_storage: bool = False):
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    listener.bind(("127.0.0.1", 0))
    listener.listen(2)
    port = listener.getsockname()[1]
    seen_methods: list[str] = []

    def serve():
        try:
            conn, _ = listener.accept()
            with conn:
                conn.settimeout(3.0)
                raw = bytearray()
                while b"\r\n\r\n" not in raw:
                    chunk = conn.recv(4096)
                    if not chunk:
                        return
                    raw.extend(chunk)
                hdr_text = raw.decode("iso-8859-1")
                ws_key = ""
                for line in hdr_text.split("\r\n"):
                    if line.lower().startswith("sec-websocket-key:"):
                        ws_key = line.split(":", 1)[1].strip()
                accept = base64.b64encode(hashlib.sha1((ws_key + _WS_GUID).encode("ascii")).digest()).decode("ascii")
                conn.sendall(
                    (
                        "HTTP/1.1 101 Switching Protocols\r\n"
                        "Upgrade: websocket\r\n"
                        "Connection: Upgrade\r\n"
                        f"Sec-WebSocket-Accept: {accept}\r\n\r\n"
                    ).encode("ascii")
                )
                # Send a ping frame first to verify client handles Ping->Pong cleanly.
                _ws_send_server_frame(conn, 0x9, b"hb")

                while True:
                    b0, b1 = _ws_read_exact(conn, 2)
                    opcode = b0 & 0x0F
                    masked = (b1 & 0x80) != 0
                    length = b1 & 0x7F
                    if length == 126:
                        length = struct.unpack("!H", _ws_read_exact(conn, 2))[0]
                    elif length == 127:
                        length = struct.unpack("!Q", _ws_read_exact(conn, 8))[0]
                    mask = _ws_read_exact(conn, 4) if masked else b""
                    payload = _ws_read_exact(conn, length) if length else b""
                    if masked:
                        payload = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
                    if opcode == 0xA:  # Pong
                        continue
                    if opcode == 0x8:  # Close
                        break
                    msg = json.loads(payload.decode("utf-8"))
                    method = msg["method"]
                    seen_methods.append(method)
                    if fail_storage and method == "Storage.getCookies":
                        reply = {"id": msg["id"], "error": {"code": -32601, "message": "not supported"}}
                    else:
                        reply = {"id": msg["id"], "result": {"cookies": cookies_payload}}
                    _ws_send_server_frame(conn, 0x1, json.dumps(reply).encode("utf-8"))
        except Exception:
            return
        finally:
            listener.close()

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    return f"ws://127.0.0.1:{port}/devtools/browser/test", seen_methods, thread


class IsolatedBrowserTests(unittest.TestCase):
    def test_browser_discovery_and_isolated_profile_args(self):
        with tempfile.TemporaryDirectory() as tmp:
            fake_edge = Path(tmp) / "Microsoft Edge"
            fake_edge.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            fake_edge.chmod(0o755)

            found = find_browser_executable(
                "auto",
                search_paths={
                    "chrome": [Path(tmp) / "missing-chrome"],
                    "edge": [fake_edge],
                    "brave": [Path(tmp) / "missing-brave"],
                },
            )
            self.assertEqual(found.name, "edge")
            self.assertEqual(found.executable, fake_edge)

            with self.assertRaises(BrowserNotFoundError):
                find_browser_executable("chrome", search_paths={"chrome": [Path(tmp) / "nope"]})

            profile = isolated_profile_dir("edge", base_dir=Path(tmp) / "profiles")
            self.assertEqual(profile, Path(tmp) / "profiles" / "edge")
            self.assertEqual(stat.S_IMODE(profile.stat().st_mode), 0o700)

            port = allocate_local_cdp_port()
            self.assertGreater(port, 0)
            self.assertLessEqual(port, 65535)

            args = build_browser_launch_args(
                fake_edge,
                profile,
                port,
                url="https://passport.bilibili.com/login",
                headless=False,
            )
            self.assertIn(f"--user-data-dir={profile}", args)
            self.assertIn("--remote-debugging-address=127.0.0.1", args)
            self.assertIn(f"--remote-debugging-port={port}", args)
            self.assertNotIn("--headless=new", args)
            self.assertEqual(args[-1], "https://passport.bilibili.com/login")

            headless_args = build_browser_launch_args(fake_edge, profile, port, headless=True)
            self.assertIn("--headless=new", headless_args)

            # Reject unsafe URLs / flag injection
            with self.assertRaises(ValueError):
                build_browser_launch_args(fake_edge, profile, port, url="file:///etc/passwd")
            with self.assertRaises(ValueError):
                build_browser_launch_args(fake_edge, profile, port, url="--disable-web-security")

    def test_cookie_filtering_domain_boundaries_and_netscape_export(self):
        now = 2_000_000_000.0
        cookies = [
            BrowserCookie("SESSDATA", "secret_val", ".bilibili.com", "/", now + 3600, http_only=True, secure=True),
            BrowserCookie("api_tok", "api_val", "api.bilibili.com", "/", now + 3600, secure=True),
            BrowserCookie("expired", "old", ".bilibili.com", "/", now - 10),
            BrowserCookie("evil", "spoof", "notbilibili.com", "/", now + 3600),
            BrowserCookie("tld_spoof", "bad", ".com", "/", now + 3600),
            BrowserCookie("other", "yt", ".youtube.com", "/", now + 3600),
        ]
        # Cookie repr never exposes value
        self.assertNotIn("secret_val", repr(cookies[0]))

        filtered = filter_cookies_by_domains(cookies, ["bilibili.com"], now=now)
        self.assertEqual([c.name for c in filtered], ["SESSDATA", "api_tok"])

        # Subdomain target matches wildcard parent cookie (.bilibili.com)
        sub_filtered = filter_cookies_by_domains(cookies, ["api.bilibili.com"], now=now)
        self.assertEqual([c.name for c in sub_filtered], ["SESSDATA", "api_tok"])

        txt = cookies_to_netscape_txt(filtered)
        self.assertIn("#HttpOnly_.bilibili.com\tTRUE\t/\tTRUE\t", txt)
        self.assertIn("\tSESSDATA\tsecret_val", txt)

    def test_read_cookies_via_cdp_mock_caller_and_real_loopback_websocket(self):
        future = time.time() + 7200
        raw_payload = [
            {"name": "SESSDATA", "value": "val123", "domain": ".bilibili.com", "path": "/", "expires": future, "httpOnly": True, "secure": True},
            {"name": "unrelated", "value": "x", "domain": ".example.org", "path": "/", "expires": future},
        ]

        # 1. Injectable cdp_caller mock
        seen: list[str] = []

        def fake_caller(method, params):
            seen.append(method)
            return {"cookies": raw_payload}

        result = read_cookies_via_cdp(["bilibili.com"], cdp_caller=fake_caller)
        self.assertEqual(seen, ["Storage.getCookies"])
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0].name, "SESSDATA")
        self.assertEqual(result[0].value, "val123")

        # 2. Real stdlib RFC 6455 WebSocket handshake + fallback Storage -> Network.getAllCookies
        ws_url, ws_methods, thread = _start_mock_cdp_ws_server(raw_payload, fail_storage=True)
        try:
            ws_cookies = read_cookies_via_cdp(["bilibili.com"], ws_url=ws_url, timeout=3.0)
            self.assertEqual(ws_methods, ["Storage.getCookies", "Network.getAllCookies"])
            self.assertEqual([c.name for c in ws_cookies], ["SESSDATA"])
        finally:
            thread.join(timeout=2.0)

        # 3. Non-loopback WebSocket URL is rejected
        with self.assertRaises(CdpError):
            read_cookies_via_cdp(["bilibili.com"], ws_url="ws://192.0.2.10:9222/devtools/browser/x")

    def test_launch_login_window_cleanup_and_refresh_cadence(self):
        with tempfile.TemporaryDirectory() as tmp:
            launched_args: list[list[str]] = []

            def spawn_real_dummy(args: list[str]) -> ManagedProcessGroup:
                launched_args.append(list(args))
                group = ManagedProcessGroup([sys.executable, "-c", "import time; time.sleep(30)"])
                group.start()
                return group

            with launch_login_window(
                "https://www.bilibili.com/",
                browser="chrome",
                profile_base_dir=Path(tmp) / "profiles",
                executable=sys.executable,
                process_launcher=spawn_real_dummy,
            ) as session:
                self.assertEqual(session.browser, "chrome")
                self.assertTrue(session.is_running())
                pid = session.pid
                assert pid is not None
                self.assertIn("--remote-debugging-address=127.0.0.1", session.launch_args)

            # Process group terminated cleanly on context exit
            self.assertFalse(session.is_running())
            with self.assertRaises(ProcessLookupError):
                os.kill(pid, 0)

        # Refresh cadence checks
        now = 10_000.0
        self.assertTrue(needs_refresh(None, now=now))
        self.assertTrue(needs_refresh(0, now=now))
        self.assertFalse(needs_refresh(now - 1199.0, min_interval_seconds=1200.0, now=now))
        self.assertTrue(needs_refresh(now - 1200.0, min_interval_seconds=1200.0, now=now))

    @unittest.skipUnless(sys.platform == "darwin", "macOS opens the window")
    def test_macos_opens_the_window_like_the_dock_and_quits_only_that_browser(self):
        class Opener:
            running = True

            def __init__(self, args, **_):
                self.args = args

            def start(self):
                pass

            def is_running(self):
                return self.running

            def terminate(self, grace_seconds=2.0):
                self.running = False

        app = "/Applications/Google Chrome.app"
        listing = "\n".join((
            f"  10 {app}/Contents/MacOS/Google Chrome",
            f"  11 /usr/bin/open -n -W -a {app} --args --remote-debugging-port=9333",
            f"   9 {app}/Contents/MacOS/Google Chrome --user-data-dir=/other --remote-debugging-port=9333 https://x.com/",
            f"  12 {app}/Contents/MacOS/Google Chrome --user-data-dir=PROFILE --remote-debugging-port=9333 https://x.com/",
            f"  13 {app}/Contents/Helper --type=renderer --remote-debugging-port=9333",
            f"  14 {app}/Contents/MacOS/Google Chrome --remote-debugging-port=93331",
        ))
        killed = []
        with tempfile.TemporaryDirectory() as tmp, \
                patch.object(isolated_browser, "ManagedProcessGroup", Opener), \
                patch.object(isolated_browser.subprocess, "run") as listed, \
                patch.object(isolated_browser.os, "kill", side_effect=lambda pid, sig: killed.append((pid, sig))):
            session = launch_login_window(
                "https://x.com/", browser="chrome", profile_base_dir=Path(tmp) / "profiles",
                executable=f"{app}/Contents/MacOS/Google Chrome", cdp_port=9333,
            )
            listed.return_value = Mock(stdout=listing.replace("PROFILE", str(session.profile_dir)))
            opener = session._process_group._opener
            self.assertEqual(opener.args[:6], ["/usr/bin/open", "-n", "-W", "-a", app, "--args"])
            self.assertEqual(opener.args[6:], list(session.launch_args[1:]))
            self.assertEqual(session.pid, 12)
            session.close(grace_seconds=0)
        self.assertEqual(killed, [(12, signal.SIGTERM), (12, signal.SIGKILL)])
        self.assertFalse(session.is_running())

    def test_wait_for_account_rechecks_and_stops_when_the_window_is_closed(self):
        class Session:
            def is_running(self):
                return True

        ticks = [0.0]
        def sleep(seconds):
            ticks[0] += seconds

        def wait(answers, pages=None, cookies=("guest",)):
            checks = []
            def check(found):
                checks.append(ticks[0])
                return answers[min(len(checks), len(answers)) - 1]
            ticks[0] = 0.0
            pages = iter(pages) if pages else None
            _, state = wait_for_account(
                Session(), lambda: list(cookies), lambda found: found, check,
                poll_interval=1.0, timeout=30.0, recheck_polls=5, sleep=sleep, clock=lambda: ticks[0],
                page_open=(lambda: next(pages)) if pages else None,
            )
            return state, checks, ticks[0]

        # The same cookie can become a member's cookie, so it is asked again, but not on every poll.
        self.assertEqual(wait(["guest", "guest", "valid"]), ("valid", [0.0, 5.0, 10.0], 10.0))
        self.assertEqual(wait(["guest"])[2], 30.0)
        self.assertEqual(wait(["guest"], cookies=()), ("missing", [], 30.0))
        # macOS browsers keep running without a window. A page that has not opened yet is not a closed one.
        self.assertEqual(wait(["guest"], pages=[None, False, True, None, False]), ("guest", [0.0], 4.0))
        # Closed before any page was seen: a few polls, not the whole timeout.
        self.assertEqual(wait(["guest"], pages=[None] + [False] * 9)[2], 5.0)

    def test_has_open_page(self):
        targets = [b'[{"type": "page"}, {"type": "worker"}]', b'[{"type": "worker"}]', b"{}", b"oops"]
        for body, expected in zip(targets, (True, False, None, None)):
            with self.subTest(body=body), patch.object(
                    urllib.request.OpenerDirector, "open", return_value=io.BytesIO(body)):
                self.assertIs(has_open_page(9222), expected)


if __name__ == "__main__":
    unittest.main()
