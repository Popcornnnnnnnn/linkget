"""Regression tests for Live-QA #98 fixes, UX polish, and onboarding CLI/MCP integration."""
from __future__ import annotations

import argparse
import contextlib
from http.server import BaseHTTPRequestHandler, HTTPServer
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

from linkget import (
    accounts,
    agent_output,
    cli,
    commands_onboarding,
    commands_pan,
    commands_wave2,
    comments,
    engines,
    inspect_url,
    library_db,
    mcp_server,
    media_collections,
    onboarding_guide,
    proxy_net,
    runtime,
    secure_store,
    sniffer,
    web_article,
    weixin_channels,
)


def _run_cli(*argv: str) -> tuple[int, str, str]:
    saved = runtime.snapshot_modes()
    out, err = io.StringIO(), io.StringIO()
    try:
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = cli.main(list(argv))
            except SystemExit as exc:
                code = exc.code if isinstance(exc.code, int) else 2
        return code, out.getvalue(), err.getvalue()
    finally:
        runtime.restore_modes(saved)


class LiveQaFixesTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="linkget-liveqa-fixes-")
        self.root = Path(self._tmp.name)
        self._env_patch = patch.dict(os.environ, {"LINKGET_HOME": str(self.root / "home")})
        self._env_patch.start()
        self._acct_patch = patch.object(accounts, "directory", return_value=self.root / "home" / "sessions")
        self._acct_patch.start()

    def tearDown(self) -> None:
        self._acct_patch.stop()
        self._env_patch.stop()
        self._tmp.cleanup()

    # ------------------------------------------------------------------
    # Bug #1 [P0]: human-mode `linkget history` & `linkget search`
    # ------------------------------------------------------------------
    def test_bug1_history_and_search_human_mode_do_not_crash(self) -> None:
        commands_wave2.record_download_best_effort(
            "https://www.youtube.com/watch?v=jNQXAC9IVRw",
            local_paths=[self.root / "me_at_the_zoo.mp4"],
            media_id="jNQXAC9IVRw",
            site="YouTube",
            media_type="video",
            title="Me at the zoo",
            author="jawed",
            duration_seconds=19.0,
        )

        code_h, out_h, err_h = _run_cli("history", "--non-interactive")
        self.assertEqual(code_h, 0, out_h + err_h)
        self.assertIn("Me at the zoo", out_h)

        code_s, out_s, err_s = _run_cli("search", "zoo", "--non-interactive")
        self.assertEqual(code_s, 0, out_s + err_s)
        self.assertIn("Me at the zoo", out_s)

    # ------------------------------------------------------------------
    # Bug #2 [P0]: bounded default --sub-langs + subtitle-429 resilience
    # ------------------------------------------------------------------
    def test_bug2_default_sub_langs_bounded_and_ignore_errors(self) -> None:
        tools = {"yt-dlp": "/opt/bin/yt-dlp", "ffmpeg": "/opt/bin/ffmpeg", "deno": "/opt/bin/deno"}
        args = argparse.Namespace(
            save_subs=True,
            embed_subs=False,
            sub_langs=None,
            save_cover=False,
            embed_cover=False,
            danmaku=None,
            clip=None,
            clip_accurate=False,
            quality=None,
            codec=None,
            no_hdr=False,
            fragment_threads=None,
            proxy=None,
            audio=False,
            audio_format=None,
            read_audio=False,
        )
        cmd = engines.command_for(
            args,
            "https://www.youtube.com/watch?v=jNQXAC9IVRw",
            "yt-dlp",
            "youtube.com",
            self.root,
            tools,
        )
        self.assertIn("--ignore-errors", cmd)
        self.assertIn("--sub-langs", cmd)
        sub_val = cmd[cmd.index("--sub-langs") + 1]
        self.assertEqual(sub_val, "zh.*,en.*")
        self.assertNotEqual(sub_val, "all")

        # Bilibili danmaku still appends danmaku cleanly to bounded default.
        args_bili = argparse.Namespace(**{**vars(args), "danmaku": "ass"})
        cmd_bili = engines.command_for(
            args_bili,
            "https://www.bilibili.com/video/BV1bK411W797/",
            "yt-dlp",
            "bilibili.com",
            self.root,
            tools,
        )
        self.assertEqual(cmd_bili[cmd_bili.index("--sub-langs") + 1], "zh.*,en.*,danmaku")

    def test_bug2_subtitle_429_does_not_abort_completed_video(self) -> None:
        out_dir = self.root / "yt-out"
        out_dir.mkdir()

        def fake_run_process(command, **kwargs):
            # Simulate yt-dlp downloading the main MP4 then failing on a 429 subtitle track.
            if "-o" in command:
                tmpl = command[command.index("-o") + 1]
                media_dir = Path(tmpl).parent
                (media_dir / "youtube_jNQXAC9IVRw.mp4").write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 64)
            stdout_stream = kwargs.get("stdout")
            if stdout_stream is not None and hasattr(stdout_stream, "write"):
                stdout_stream.write("ERROR: Unable to download video subtitles for 'en': HTTP Error 429: Too Many Requests\n")
            return subprocess.CompletedProcess(command, 1)

        def fake_prepare_video(command, info_path, log, domain):
            Path(info_path).write_text(json.dumps({"id": "jNQXAC9IVRw", "title": "Me at the zoo", "uploader": "jawed", "duration": 19}), encoding="utf-8")
            return command

        with patch.object(cli.tempfile, "tempdir", str(self.root)), \
                patch.object(cli, "first_run", return_value={}), \
                patch.object(cli, "find_tool", side_effect=lambda name: f"/fake/{name}"), \
                patch.object(cli, "prepare_video", side_effect=fake_prepare_video), \
                patch.object(cli, "run_process", side_effect=fake_run_process), \
                patch.object(cli, "inspect_files", return_value=[{"file": "youtube_jNQXAC9IVRw.mp4", "kind": "video", "source": "primary", "bytes": 80, "duration": "18.947483", "width": 320, "height": 240, "vcodec": "h264", "acodec": "aac"}]):
            code, out, err = _run_cli(
                "https://www.youtube.com/watch?v=jNQXAC9IVRw",
                "--folder", str(out_dir),
                "--save-subs",
                "--browser", "none",
                "--non-interactive",
                "--json",
            )
        self.assertEqual(code, 0, out + err)
        payload = json.loads(out)
        self.assertTrue(payload["ok"])
        self.assertEqual(len(payload["saved_files"]), 1)
        # Bug #5 check too: numeric string duration from live ffprobe was parsed into LibraryDB!
        db = commands_wave2.open_library_db()
        try:
            items = db.search("", limit=10)
            self.assertEqual(len(items), 1)
            self.assertAlmostEqual(items[0].duration_seconds, 18.947483, places=5)
        finally:
            db.close()

    # ------------------------------------------------------------------
    # Bug #3 [P0]: Fake-IP (198.18.0.0/15) in sniffer.py & weixin_channels.py
    # ------------------------------------------------------------------
    def test_bug3_sniffer_and_weixin_fake_ip_guard(self) -> None:
        fake_addrinfo = [(2, 1, 6, "", ("198.18.0.42", 443))]
        with patch.object(sniffer.socket, "getaddrinfo", return_value=fake_addrinfo):
            with patch.object(web_article, "_fake_ip_proxy_active", return_value=True):
                self.assertEqual(
                    sniffer.validate_sniff_url("https://example.com/watch", resolve_dns=True),
                    "https://example.com/watch",
                )
            with patch.object(web_article, "_fake_ip_proxy_active", return_value=False):
                with self.assertRaises(ValueError):
                    sniffer.validate_sniff_url("https://example.com/watch", resolve_dns=True)

        # Literal 198.18.0.42 and real private/loopback/metadata IPs MUST remain blocked!
        with patch.object(web_article, "_fake_ip_proxy_active", return_value=True):
            for bad_url in (
                "https://198.18.0.42/watch",
                "https://127.0.0.1/watch",
                "https://10.0.0.1/watch",
                "https://169.254.169.254/latest/meta-data/",
            ):
                with self.assertRaises(ValueError, msg=f"Should block {bad_url}"):
                    sniffer.validate_sniff_url(bad_url, resolve_dns=False)
            for private_ip in ("127.0.0.1", "10.0.0.5", "169.254.169.254"):
                with patch.object(sniffer.socket, "getaddrinfo", return_value=[(2, 1, 6, "", (private_ip, 443))]):
                    with self.assertRaises(ValueError, msg=f"Should block resolved {private_ip}"):
                        sniffer.validate_sniff_url("https://evil.example/watch", resolve_dns=True)

        # weixin_channels._validate_media_url honors Fake-IP guard while blocking private/loopback/metadata.
        with patch.object(web_article, "_fake_ip_proxy_active", return_value=True):
            self.assertEqual(
                weixin_channels._validate_media_url("https://198.18.0.42/video.mp4"),
                "https://198.18.0.42/video.mp4",
            )
            self.assertIsNone(weixin_channels._validate_media_url("https://127.0.0.1/video.mp4"))
            self.assertIsNone(weixin_channels._validate_media_url("https://10.0.0.1/video.mp4"))
            self.assertIsNone(weixin_channels._validate_media_url("https://169.254.169.254/video.mp4"))
        with patch.object(web_article, "_fake_ip_proxy_active", return_value=False):
            self.assertIsNone(weixin_channels._validate_media_url("https://198.18.0.42/video.mp4"))

    # ------------------------------------------------------------------
    # Bug #4 [P1]: YouTube comments max_comments=all,{limit} + proxy + deno
    # ------------------------------------------------------------------
    def test_bug4_youtube_comments_runner_uses_all_total_cap_and_forwards_proxy_deno(self) -> None:
        captured: list[list[str]] = []

        def fake_run(cmd, **kwargs):
            captured.append(list(cmd))
            return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps({"title": "Demo", "comments": []}), stderr="")

        fake_proxy = proxy_net.ResolvedProxy(
            url="http://127.0.0.1:7897",
            source="system_proxy",
            redacted_url="http://127.0.0.1:7897",
        )
        with patch.object(comments.shutil, "which", side_effect=lambda name: f"/opt/bin/{name}" if name in {"yt-dlp", "deno"} else None), \
                patch.object(proxy_net, "resolve_proxy", return_value=fake_proxy), \
                patch.object(comments.subprocess, "run", side_effect=fake_run):
            comments._default_ytdlp_comments_runner("https://www.youtube.com/watch?v=jNQXAC9IVRw", 5, True)
            comments._default_ytdlp_comments_runner("https://www.youtube.com/watch?v=jNQXAC9IVRw", 5, False)

        self.assertEqual(len(captured), 2)
        cmd_with_replies, cmd_no_replies = captured
        self.assertEqual(cmd_with_replies[cmd_with_replies.index("--extractor-args") + 1], "youtube:max_comments=all,5,all,100")
        self.assertEqual(cmd_no_replies[cmd_no_replies.index("--extractor-args") + 1], "youtube:max_comments=all,5,0,100")
        self.assertEqual(cmd_with_replies[cmd_with_replies.index("--js-runtimes") + 1], "deno:/opt/bin/deno")
        self.assertEqual(cmd_with_replies[cmd_with_replies.index("--proxy") + 1], "http://127.0.0.1:7897")

    # ------------------------------------------------------------------
    # Bug #5 [P2]: Bilibili pagelist real titles/durations + article LibraryDB
    # ------------------------------------------------------------------
    def test_bug5_bilibili_pagelist_and_article_library_record(self) -> None:
        class PagelistHandler(BaseHTTPRequestHandler):
            def do_GET(self):
                if self.path.startswith("/x/player/pagelist"):
                    body = json.dumps({
                        "code": 0,
                        "data": [
                            {"page": 1, "part": "Staple Stable", "duration": 90},
                            {"page": 2, "part": "Kaerimichi", "duration": 95},
                        ],
                    }).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                else:
                    self.send_response(404)
                    self.end_headers()

            def log_message(self, format, *args):
                return

        srv = HTTPServer(("127.0.0.1", 0), PagelistHandler)
        thread = threading.Thread(target=srv.serve_forever, daemon=True)
        thread.start()
        try:
            base = f"http://127.0.0.1:{srv.server_port}"
            listing = media_collections.fetch_bilibili_pagelist("BV1bK411W797", base_url=base)
            self.assertEqual(len(listing.entries), 2)
            self.assertEqual(listing.entries[0].title, "Staple Stable")
            self.assertEqual(listing.entries[0].duration_seconds, 90.0)
            self.assertEqual(listing.entries[1].title, "Kaerimichi")
            self.assertEqual(listing.entries[1].duration_seconds, 95.0)

            orig_fetch = media_collections.fetch_bilibili_pagelist
            with patch.object(
                media_collections,
                "fetch_bilibili_pagelist",
                side_effect=lambda vid, **kw: orig_fetch(vid, base_url=base, **kw),
            ) as mock_pl, patch.object(
                media_collections,
                "fetch_ytdlp_flat_playlist",
                side_effect=AssertionError("Should not fall back to yt-dlp when pagelist succeeds"),
            ):
                dispatched = commands_wave2._fetch_collection("https://www.bilibili.com/video/BV1bK411W797/", None)
            mock_pl.assert_called_once()
            self.assertEqual(dispatched.entries[0].title, "Staple Stable")
            self.assertEqual(dispatched.entries[1].duration_seconds, 95.0)
        finally:
            srv.shutdown()
            srv.server_close()

        # Article download records into LibraryDB best-effort.
        art_out = self.root / "articles"
        art_out.mkdir()
        fake_article = {
            "url": "https://example.com/post",
            "canonical_url": "https://example.com/post",
            "site": "example.com",
            "title": "Sample Saved Article",
            "author": "Alice",
            "markdown": "# Sample Saved Article\n\nHello world.",
            "html": "<h1>Sample Saved Article</h1><p>Hello world.</p>",
            "text": "Sample Saved Article\nHello world.",
            "media": [],
            "links": [],
        }
        with patch.object(cli, "_acquire_article_for_download", return_value=fake_article), \
                patch.object(cli, "first_run", return_value={}):
            code, out, err = _run_cli(
                "https://example.com/post",
                "--as", "article",
                "--folder", str(art_out),
                "--non-interactive",
                "--json",
            )
        self.assertEqual(code, 0, out + err)
        db = commands_wave2.open_library_db()
        try:
            rows = db.search("Sample Saved Article", limit=10)
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0].media_type, "article")
        finally:
            db.close()

    # ------------------------------------------------------------------
    # UX Rough Edges: TUI TTY message, inspect formats/null-strip, python -m linkget
    # ------------------------------------------------------------------
    def test_ux_tui_tty_message_inspect_formats_and_module_entrypoint(self) -> None:
        # Non-TTY stdin WITHOUT --non-interactive should report TTY requirement, not --non-interactive.
        fake_stdin = io.StringIO("")
        with patch.dict(os.environ, {"TERM": "xterm-256color"}), \
                patch.object(sys, "stdin", fake_stdin), patch.object(sys, "stdout", io.StringIO()):
            code, out, err = _run_cli("tui")
        self.assertEqual(code, 2)
        self.assertIn("TTY", err)
        self.assertNotIn("--non-interactive is set", err)

        # inspect_url omits huge raw signed source_url from formats JSON and strips leading `null\n`.
        info = {
            "title": "Demo Video",
            "duration": 42,
            "formats": [
                {
                    "format_id": "137",
                    "ext": "mp4",
                    "width": 1920,
                    "height": 1080,
                    "vcodec": "avc1.640028",
                    "acodec": "none",
                    "filesize": 12_000_000,
                    "url": "https://rr1---sn.googlevideo.com/videoplayback?sig=HUGE_SIGNED_BLOB",
                }
            ],
        }
        summarized = inspect_url._summarize_ytdlp_info(info)
        self.assertEqual(len(summarized["formats"]), 1)
        row = summarized["formats"][0]
        self.assertNotIn("source_url", row)
        for key in ("format_id", "label", "height", "vcodec", "acodec", "container", "filesize_bytes", "estimated_bytes", "is_hdr", "is_audio_only"):
            self.assertIn(key, row)

        # Failed yt-dlp -J with stdout "null\n" strips stray "null\n" prefix.
        fake_proc = subprocess.CompletedProcess(["yt-dlp"], 1, stdout="null\n", stderr="ERROR: [vimeo] 1084537: HTTP Error 403\n")
        with patch.object(inspect_url, "run_process", return_value=fake_proc):
            res = inspect_url.inspect_target(
                "https://www.youtube.com/watch?v=jNQXAC9IVRw",
                find_tool=lambda n: f"/fake/{n}",
            )
        self.assertFalse(res["ok"])
        self.assertFalse(res["error"]["message"].startswith("null"))

        # Human-readable `linkget inspect` prints Formats summary line.
        fake_ok_inspect = {
            "ok": True,
            "supported": True,
            "kind": "url",
            "site": "YouTube",
            "engine": "yt-dlp",
            "domain": "youtube.com",
            "canonical_url": "https://www.youtube.com/watch?v=jNQXAC9IVRw",
            "effective_audio_mode": False,
            "supports_read": True,
            "supports_article_download": False,
            "session_state": "not_saved",
            "tools_required": ["yt-dlp"],
            "tools_missing": [],
            "probe_status": "probed_metadata",
            "metadata": summarized,
            "formats": summarized["formats"],
        }
        with patch.object(inspect_url, "inspect_target", return_value=fake_ok_inspect):
            code_i, out_i, err_i = _run_cli("inspect", "https://www.youtube.com/watch?v=jNQXAC9IVRw", "--non-interactive")
        self.assertEqual(code_i, 0, out_i + err_i)
        self.assertIn("Formats", out_i)
        self.assertIn("1080p", out_i)

        # `python3 -m linkget --version` works cleanly.
        env = dict(os.environ)
        env["PYTHONPATH"] = os.pathsep.join(filter(None, (str(Path(__file__).resolve().parents[1] / "src"), env.get("PYTHONPATH"))))
        proc = subprocess.run(
            [sys.executable, "-m", "linkget", "--version"],
            capture_output=True,
            text=True,
            env=env,
            stdin=subprocess.DEVNULL,
            timeout=15,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("linkget", proc.stdout.lower())

    # ------------------------------------------------------------------
    # Onboarding CLI + SecretStore Alignment + Diagnosis + MCP Tools
    # ------------------------------------------------------------------
    def test_onboarding_cli_secret_alignment_and_mcp_tools(self) -> None:
        mem_store = secure_store.SecretStore(
            self.root / "home" / "secure_sessions",
            key_provider=secure_store.MemoryKeyProvider(),
            force_stdlib_crypto=True,
        )

        with patch.object(commands_pan, "_secret_store", return_value=mem_store):
            # 1. linkget setup --non-interactive --json
            code, out, err = _run_cli("setup", "--lang", "en", "--non-interactive", "--json")
            self.assertEqual(code, 0, out + err)
            setup_data = json.loads(out)
            self.assertEqual(setup_data["schema_version"], 1)
            self.assertTrue(setup_data["ok"])
            self.assertEqual(setup_data["mode"], "non_interactive")
            self.assertEqual(len(setup_data["guides"]), 6)

            # 2. linkget guide & linkget guide weixin
            code, out, err = _run_cli("guide", "--lang", "zh", "--json")
            self.assertEqual(code, 0, out + err)
            self.assertEqual(json.loads(out)["count"], 6)

            code, out, err = _run_cli("guide", "weixin", "--lang", "en", "--json")
            self.assertEqual(code, 0, out + err)
            self.assertEqual(json.loads(out)["topic"], "weixin")

            # 3. linkget tg setup saves encrypted & commands_pan shares the exact credentials!
            raw_hash = "0123456789abcdef0123456789abcdef"
            with patch.object(onboarding_guide, "detect_pan_engine_telegram_builtin", return_value={"available": False, "binary_found": False, "binary_path": None, "skip_api_wizard": False, "source": "none"}):
                code, out, err = _run_cli(
                    "tg", "setup",
                    "--api-id", "654321",
                    "--api-hash", raw_hash,
                    "--non-interactive",
                    "--json",
                )
            self.assertEqual(code, 0, out + err)
            tg_payload = json.loads(out)
            self.assertTrue(tg_payload["ok"])
            self.assertTrue(tg_payload["configured"])
            self.assertNotIn(raw_hash, out)
            resolved = commands_pan._resolve_tg_params(argparse.Namespace(api_id=0, api_hash="", proxy=""))
            self.assertEqual(resolved["api_id"], 654321)
            self.assertEqual(resolved["api_hash"], raw_hash)

            # 4. linkget tg setup auto-skips when telegram_builtin=true
            with patch.object(onboarding_guide, "detect_pan_engine_telegram_builtin", return_value={"available": True, "binary_found": True, "binary_path": "/bin/linkget-pan", "skip_api_wizard": True, "source": "pan_engine_builtin"}):
                code, out, err = _run_cli("tg", "setup", "--non-interactive", "--json")
            self.assertEqual(code, 0, out + err)
            skip_payload = json.loads(out)
            self.assertTrue(skip_payload["telegram_builtin"])
            self.assertTrue(skip_payload["skip_api_wizard"])
            self.assertEqual(skip_payload["next_command"], "linkget tg login --qr")

        # 5. linkget auth weixin --browser-login invokes onboarding_guide.login_weixin_yuanbao_browser
        fake_wx = onboarding_guide.WeixinYuanbaoLoginResult(
            ok=True,
            browser="chrome",
            secret_name=onboarding_guide.WEIXIN_YUANBAO_SECRET_NAME,
            stored_path=str(self.root / "home" / "secure_sessions" / "weixin_yuanbao_hy_token.enc"),
            cookie_count=3,
            has_hy_token=True,
            message="Captured hy_token",
            diagnosis=None,
        )
        with patch.object(onboarding_guide, "login_weixin_yuanbao_browser", return_value=fake_wx) as mock_wx:
            code, out, err = _run_cli("auth", "weixin", "--browser-login", "--json")
        self.assertEqual(code, 0, out + err)
        mock_wx.assert_called_once()
        wx_payload = json.loads(out)
        self.assertTrue(wx_payload["ok"])
        self.assertTrue(wx_payload["has_hy_token"])

        # 6. linkget install-menubar --dry-run & overwrite protection
        dest_dir = self.root / "my-apps"
        code, out, err = _run_cli("install-menubar", "--dest", str(dest_dir), "--dry-run", "--json")
        self.assertEqual(code, 0, out + err)
        mb_dry = json.loads(out)
        self.assertTrue(mb_dry["dry_run"])
        self.assertFalse(mb_dry["would_overwrite"])
        self.assertFalse((dest_dir / "LinkGetMenuBar.app").exists())

        existing_app = dest_dir / "LinkGetMenuBar.app"
        existing_app.mkdir(parents=True)
        with patch.object(commands_onboarding.sys, "platform", "darwin"), \
                patch.object(commands_onboarding.shutil, "which", return_value="/usr/bin/swift"):
            code, out, err = _run_cli("install-menubar", "--dest", str(dest_dir), "--non-interactive", "--json")
        self.assertEqual(code, 1)
        self.assertIn("Existing bundle preserved", out)

        # 7. agent_output.error_payload preserves error fields AND attaches redacted diagnosis
        ep = agent_output.error_payload(
            "download",
            RuntimeError("HTTP 401 hy_token=SUPERSECRET_TOKEN_XYZ expired"),
        )
        self.assertIn("error", ep)
        for field in ("category", "label", "message", "next_step", "retryable"):
            self.assertIn(field, ep["error"])
        self.assertIn("diagnosis", ep)
        self.assertEqual(ep["diagnosis"]["code"], "weixin_hy_token_expired")
        self.assertNotIn("SUPERSECRET_TOKEN_XYZ", json.dumps(ep))

        # 8. MCP get_setup_guide and diagnose_error tools
        list_resp = mcp_server.handle_request({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
        tool_names = {t["name"] for t in list_resp["result"]["tools"]}
        self.assertIn("get_setup_guide", tool_names)
        self.assertIn("diagnose_error", tool_names)

        guide_resp = mcp_server.handle_request({
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {"name": "get_setup_guide", "arguments": {"topic": "telegram", "lang": "en"}},
        })
        self.assertFalse(guide_resp["result"]["isError"])
        self.assertEqual(guide_resp["result"]["structuredContent"]["topic"], "telegram")

        diag_resp = mcp_server.handle_request({
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {
                "name": "diagnose_error",
                "arguments": {
                    "error": "telegram: FLOOD_WAIT_42 with api_hash=deadbeefdeadbeefdeadbeefdeadbeef",
                    "lang": "en",
                },
            },
        })
        self.assertFalse(diag_resp["result"]["isError"])
        sc = diag_resp["result"]["structuredContent"]
        self.assertEqual(sc["diagnosis"]["code"], "telegram_flood_wait")
        self.assertNotIn("deadbeefdeadbeefdeadbeefdeadbeef", json.dumps(sc))


if __name__ == "__main__":
    unittest.main()
