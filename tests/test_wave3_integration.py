"""Wave 3 integration tests: Go pan-engine CLI subcommands (`pan`, `tg`, `bt`) and MCP `pan_*` tools."""
import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from linkget import accounts, cli, commands_pan, mcp_server, pan_client, secure_store


class Wave3PanIntegrationTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        patcher = patch.object(accounts, "directory", return_value=self.root / "settings" / "sessions")
        patcher.start()
        self.addCleanup(patcher.stop)

    def run_cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main(list(args))
        return code, out.getvalue(), err.getvalue()

    def test_pan_providers_and_detect_offline_fallback_json(self):
        with patch.object(commands_pan, "_find_ready_binary", return_value=None):
            code, out, err = self.run_cli("pan", "providers", "--json")
            self.assertEqual(code, 0, out + err)
            data = json.loads(out)
            self.assertEqual(data["schema_version"], 1)
            self.assertTrue(data["ok"])
            self.assertEqual(data["command"], "pan providers")
            self.assertEqual(data["count"], 8)
            names = {row["name"] for row in data["providers"]}
            self.assertEqual(names, {"baidu", "quark", "pan123", "mega", "pikpak", "telegram", "torrent", "direct"})

            code, out, err = self.run_cli(
                "pan", "detect", "https://pan.baidu.com/s/1AbCdEfGhIjK 提取码: 9x2z", "--json"
            )
            self.assertEqual(code, 0, out + err)
            det = json.loads(out)
            self.assertEqual(det["schema_version"], 1)
            self.assertTrue(det["ok"])
            self.assertEqual(det["detected"]["provider"], "baidu")
            self.assertEqual(det["detected"]["passcode"], "9x2z")

    def test_pan_parse_tg_parse_and_bt_inspect_with_fallback_and_privacy_guard(self):
        with patch.object(commands_pan, "_find_ready_binary", return_value=None):
            # pan parse Mega URL never leaks raw decryption key in passcode field
            code, out, err = self.run_cli(
                "pan", "parse", "https://mega.nz/file/AbCdEfGh#0123456789abcdef0123456789abcdef", "--json"
            )
            self.assertEqual(code, 0, out + err)
            parsed = json.loads(out)
            self.assertTrue(parsed["ok"])
            self.assertEqual(parsed["share"]["provider"], "mega")
            self.assertEqual(parsed["share"]["detected"]["passcode"], "")

            # tg parse channel URL succeeds
            code, out, err = self.run_cli("tg", "parse", "https://t.me/linkget_demo/42", "--json")
            self.assertEqual(code, 0, out + err)
            tg_data = json.loads(out)
            self.assertTrue(tg_data["ok"])
            self.assertEqual(tg_data["command"], "tg parse")
            self.assertEqual(tg_data["telegram"]["provider"], "telegram")

            # tg parse refuses private 1:1 DM
            code, out, err = self.run_cli("tg", "parse", "tg://user?id=12345", "--json")
            self.assertEqual(code, 1)
            refused = json.loads(out)
            self.assertFalse(refused["ok"])
            self.assertIn("Private", refused["error"]["message"])

            # bt inspect magnet URI enforces no-upload policy
            magnet = "magnet:?xt=urn:btih:0123456789abcdef0123456789abcdef01234567&dn=Sample"
            code, out, err = self.run_cli("bt", "inspect", magnet, "--json")
            self.assertEqual(code, 0, out + err)
            bt_data = json.loads(out)
            self.assertTrue(bt_data["ok"])
            self.assertEqual(bt_data["command"], "bt inspect")
            self.assertIn(bt_data["torrent"]["provider"], {"torrent", "magnet"})
            self.assertTrue(bt_data["torrent"]["policy"]["no_upload"])

            # pan build invokes pan_client.build_pan_engine
            fake_bin = self.root / "settings" / "bin" / "linkget-pan"
            with patch.object(pan_client, "build_pan_engine", return_value=fake_bin) as mock_build:
                code, out, err = self.run_cli("pan", "build", "--json")
            self.assertEqual(code, 0, out + err)
            mock_build.assert_called_once()
            self.assertEqual(json.loads(out)["binary_path"], str(fake_bin))

    def test_mcp_pan_tools_schema_and_dispatch(self):
        tools_res = mcp_server.handle_request({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
        tools_by_name = {t["name"]: t for t in tools_res["result"]["tools"]}
        for name in ("pan_providers", "pan_detect", "pan_parse_share"):
            self.assertIn(name, tools_by_name)

        with patch.object(mcp_server, "_run_cli_json", return_value={"ok": True}) as mock_run:
            mcp_server._call_tool("pan_providers", {})
            self.assertEqual(mock_run.call_args.args[0], ["pan", "providers", "--non-interactive", "--json"])

            mcp_server._call_tool("pan_detect", {"text": "magnet:?xt=urn:btih:abc", "all_links": True})
            self.assertEqual(
                mock_run.call_args.args[0],
                ["pan", "detect", "--non-interactive", "--json", "--all", "--", "magnet:?xt=urn:btih:abc"],
            )

            mcp_server._call_tool("pan_parse_share", {"target": "https://pan.quark.cn/s/abc123", "passcode": "1234", "fetch_remote": True})
            self.assertEqual(
                mock_run.call_args.args[0],
                ["pan", "parse", "--non-interactive", "--json", "--passcode=1234", "--fetch-remote", "--", "https://pan.quark.cn/s/abc123"],
            )

        # Invalid MCP calls raise -32602
        for tool_name, tool_args in (
            ("pan_detect", {"text": ""}),
            ("pan_parse_share", {"target": "-flag"}),
            ("pan_parse_share", {"target": "https://pan.quark.cn/s/abc", "passcode": "-bad"}),
        ):
            with self.subTest(tool=tool_name, args=tool_args), self.assertRaises(mcp_server._RPCError) as err:
                mcp_server._call_tool(tool_name, tool_args)
            self.assertEqual(err.exception.code, -32602)

    def test_select_range_parser_and_new_pan_bt_tg_cli_commands(self):
        self.assertEqual(commands_pan.parse_select_range("1,3-5,8"), [0, 2, 3, 4, 7])
        self.assertIsNone(commands_pan.parse_select_range(""))
        with self.assertRaises(ValueError):
            commands_pan.parse_select_range("0")
        with self.assertRaises(ValueError):
            commands_pan.parse_select_range("5-2")

        mem_store = secure_store.SecretStore(
            self.root / "settings" / "secrets",
            key_provider=secure_store.MemoryKeyProvider(),
            force_stdlib_crypto=True,
        )

        class FakePanClient:
            def __init__(self):
                self.polls = 0
                self.calls = []

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return None

            def pan_login_qr(self, provider, **kw):
                self.calls.append(("pan_login_qr", provider))
                return {"provider": provider, "session_id": "qr_s1", "qr_url": "https://pan.example/qr/1", "expires_in": 60}

            def pan_login_poll(self, provider, session_id, **kw):
                self.polls += 1
                self.calls.append(("pan_login_poll", provider, session_id))
                if self.polls == 1:
                    return {"provider": provider, "status": "waiting"}
                return {
                    "provider": provider,
                    "status": "confirmed",
                    "credentials": {"bduss": "TOPSECRET_BDUSS", "cookie": "BDUSS=TOPSECRET_BDUSS"},
                }

            def pan_account_check(self, provider, **kw):
                return {"provider": provider, "authenticated": True, "account": {"account_id": "42", "username": "alice", "is_svip": True}}

            def pan_list_files(self, url, **kw):
                self.calls.append(("pan_list_files", url, kw))
                return {"provider": "baidu", "share_id": "1abc", "items": [{"index": 0, "name": "clip.mp4", "size": 1024, "is_dir": False}]}

            def pan_search_files(self, url, keyword, **kw):
                self.calls.append(("pan_search_files", url, keyword, kw))
                return {"provider": "baidu", "share_id": "1abc", "keyword": keyword, "items": [{"index": 0, "name": "clip.mp4", "size": 1024, "is_dir": False}]}

            def pan_download(self, url, dest_dir, **kw):
                self.calls.append(("pan_download", url, str(dest_dir), kw))
                return {"provider": "baidu", "share_id": "1abc", "downloaded": [{"index": 0, "name": "clip.mp4", "dest_path": str(Path(dest_dir) / "clip.mp4"), "size": 1024}]}

            def bt_download(self, target, dest_dir="", **kw):
                self.calls.append(("bt_download", target, str(dest_dir), kw))
                return {"provider": "torrent", "task_id": "bt_1", "report": {"written_files": [str(Path(dest_dir) / "a.bin")], "uploaded": 0, "dropped_peers": True}}

            def tg_login_qr(self, action="start", **kw):
                self.calls.append(("tg_login_qr", action, kw))
                if action == "start":
                    return {"session_id": "tgqr_1", "status": "waiting", "login_url": "tg://login?token=abc", "expires_in": 30}
                return {"session_id": "tgqr_1", "status": "authorized", "session_b64": "U0VDUkVUX1NFU1NJT04="}

            def tg_login_phone(self, step="send_code", **kw):
                self.calls.append(("tg_login_phone", step, kw))
                if step == "send_code":
                    return {"session_id": "tgph_1", "status": "needs_code", "phone_code_hash": "pch"}
                if step == "verify_code":
                    return {"session_id": "tgph_1", "status": "needs_2fa"}
                return {"session_id": "tgph_1", "status": "authorized", "session_b64": "UEhPTkVfU0VTU0lPTg=="}

            def tg_dialogs(self, **kw):
                self.calls.append(("tg_dialogs", kw))
                return {"dialogs": [{"id": 100, "title": "Tech Channel", "kind": "channel"}]}

            def tg_scan(self, target, **kw):
                self.calls.append(("tg_scan", target, kw))
                return {"dialog": {"id": 100, "title": "Tech Channel", "kind": "channel"}, "items": [{"message_id": 10, "kind": "video", "file_name": "v.mp4", "size": 2048}]}

            def tg_download(self, target, dest_dir, **kw):
                self.calls.append(("tg_download", target, str(dest_dir), kw))
                return {"dialog": {"id": 100, "title": "Tech Channel"}, "downloaded": [{"message_id": 10, "file_name": "v.mp4", "output_path": str(Path(dest_dir) / "v.mp4"), "bytes_written": 2048}]}

        fake = FakePanClient()
        out_dir = self.root / "downloads"

        with patch.object(commands_pan, "_open_pan_client", return_value=fake), patch.object(
            commands_pan, "_secret_store", return_value=mem_store
        ):
            # 1. pan login baidu (polls -> stores encrypted credentials -> never echoes secret!)
            code, out, err = self.run_cli("pan", "login", "baidu", "--poll-interval", "0.01", "--non-interactive", "--json")
            self.assertEqual(code, 0, out + err)
            res = json.loads(out)
            self.assertEqual(res["schema_version"], 1)
            self.assertTrue(res["ok"])
            self.assertEqual(res["status"], "confirmed")
            self.assertNotIn("TOPSECRET_BDUSS", out)
            saved_bd = json.loads(mem_store.load_secret("pan_baidu").decode("utf-8"))
            self.assertEqual(saved_bd["bduss"], "TOPSECRET_BDUSS")

            # 2. pan ls / pan search / pan get
            code, out, err = self.run_cli("pan", "ls", "https://pan.baidu.com/s/1abc", "--passcode", "1234", "--non-interactive", "--json")
            self.assertEqual(code, 0, out + err)
            ls_payload = json.loads(out)
            self.assertEqual(ls_payload["count"], 1)
            self.assertEqual(ls_payload["url"], "https://pan.baidu.com/s/1abc")

            code, out, err = self.run_cli("pan", "search", "https://pan.baidu.com/s/1abc", "clip", "--non-interactive", "--json")
            self.assertEqual(code, 0, out + err)
            search_payload = json.loads(out)
            self.assertEqual(search_payload["keyword"], "clip")
            self.assertEqual(search_payload["url"], "https://pan.baidu.com/s/1abc")

            code, out, err = self.run_cli("pan", "get", "https://pan.baidu.com/s/1abc", "--passcode", "1234", "--select", "1,3-4", "--folder", str(out_dir), "--non-interactive", "--json")
            self.assertEqual(code, 0, out + err)
            self.assertEqual(json.loads(out)["count"], 1)
            dl_call = [c for c in fake.calls if c[0] == "pan_download"][-1]
            self.assertEqual(dl_call[3]["selected_files"], [0, 2, 3])
            self.assertEqual(dl_call[3]["bduss"], "TOPSECRET_BDUSS")

            # 3. bt get
            magnet = "magnet:?xt=urn:btih:0123456789abcdef0123456789abcdef01234567&dn=Demo"
            code, out, err = self.run_cli("bt", "get", magnet, "--select", "2", "--folder", str(out_dir), "--non-interactive", "--json")
            self.assertEqual(code, 0, out + err)
            bt_res = json.loads(out)
            self.assertEqual(bt_res["schema_version"], 1)
            self.assertEqual(bt_res["report"]["uploaded"], 0)
            bt_call = [c for c in fake.calls if c[0] == "bt_download"][-1]
            self.assertEqual(bt_call[3]["selected_files"], [1])

            # 4. tg login (--qr & --phone + 2FA) -> stored encrypted, never echoed!
            code, out, err = self.run_cli("tg", "login", "--qr", "--api-id", "12345", "--api-hash", "SECRET_TG_HASH", "--poll-interval", "0.01", "--non-interactive", "--json")
            self.assertEqual(code, 0, out + err)
            self.assertTrue(json.loads(out)["authenticated"])
            self.assertNotIn("SECRET_TG_HASH", out)
            self.assertNotIn("U0VDUkVUX1NFU1NJT04=", out)

            code, out, err = self.run_cli("tg", "login", "--phone", "+15550001111", "--code", "12345", "--password", "srp", "--non-interactive", "--json")
            self.assertEqual(code, 0, out + err)
            self.assertEqual(json.loads(out)["mode"], "phone")
            self.assertTrue(json.loads(out)["authenticated"])

            # 5. tg dialogs / tg scan / tg get
            code, out, err = self.run_cli("tg", "dialogs", "--non-interactive", "--json")
            self.assertEqual(code, 0, out + err)
            self.assertTrue(json.loads(out)["private_dm_refused"])
            self.assertEqual(json.loads(out)["count"], 1)

            code, out, err = self.run_cli("tg", "scan", "https://t.me/tech_chan", "--type", "video", "--limit", "25", "--non-interactive", "--json")
            self.assertEqual(code, 0, out + err)
            self.assertEqual(json.loads(out)["count"], 1)

            code, out, err = self.run_cli("tg", "get", "https://t.me/tech_chan", "--select", "1", "--folder", str(out_dir), "--non-interactive", "--json")
            self.assertEqual(code, 0, out + err)
            self.assertEqual(json.loads(out)["count"], 1)

            # 6. Human-mode stderr error output redacts embedded credentials/proxy secrets
            with patch.object(
                fake,
                "pan_list_files",
                side_effect=RuntimeError("proxy http://alice:SUPERSECRET_PASS@127.0.0.1:7890 failed with token=SECRET_TOK_99"),
            ):
                code, out, err = self.run_cli("pan", "ls", "https://pan.baidu.com/s/1abc", "--non-interactive")
            self.assertEqual(code, 1)
            self.assertNotIn("SUPERSECRET_PASS", err)
            self.assertNotIn("SECRET_TOK_99", err)

    def test_pan_and_tg_qr_stream_ndjson_single_process(self):
        mem_store = secure_store.SecretStore(
            self.root / "settings" / "secrets",
            key_provider=secure_store.MemoryKeyProvider(),
            force_stdlib_crypto=True,
        )

        class StreamPanClient:
            def __init__(self, *, mode="confirmed"):
                self.mode = mode
                self.entered = 0
                self.exited = 0
                self.polls = 0

            def __enter__(self):
                self.entered += 1
                return self

            def __exit__(self, *exc):
                self.exited += 1
                return None

            def pan_login_qr(self, provider, **kw):
                if self.mode == "start_error":
                    raise pan_client.PanEngineError(-32001, "network error token=SECRET_CRASH")
                url = (
                    "https://passport.baidu.com/v2/api/qrcode?sign=bd_sign_1"
                    if provider == "baidu"
                    else f"https://{provider}.example/qr/s1"
                )
                return {"provider": provider, "session_id": f"{provider}_sid_1", "qr_url": url, "expires_in": 120}

            def pan_login_poll(self, provider, session_id, **kw):
                self.polls += 1
                if self.mode == "expired":
                    return {"provider": provider, "status": "expired"}
                if self.mode == "failed":
                    return {"provider": provider, "status": "failed", "message": "denied"}
                if self.polls == 1:
                    return {"provider": provider, "status": "waiting"}
                if self.polls == 2:
                    return {"provider": provider, "status": "scanned"}
                return {
                    "provider": provider,
                    "status": "confirmed",
                    "credentials": {"bduss": "TOPSECRET_STREAM_BDUSS", "cookie": "BDUSS=TOPSECRET_STREAM_BDUSS"},
                }

            def pan_account_check(self, provider, **kw):
                return {"provider": provider, "authenticated": True, "account": {"account_id": "77", "username": "alice_pan"}}

            def tg_login_qr(self, action="start", **kw):
                if action == "start":
                    return {"session_id": "tgqr_live_1", "status": "waiting", "login_url": "tg://login?token=live123", "expires_in": 60}
                self.polls += 1
                if self.mode == "expired":
                    return {"session_id": "tgqr_live_1", "status": "expired"}
                if self.polls == 1:
                    return {"session_id": "tgqr_live_1", "status": "waiting"}
                if self.polls == 2:
                    return {"session_id": "tgqr_live_1", "status": "scanned"}
                return {"session_id": "tgqr_live_1", "status": "authorized", "session_b64": "U0VDUkVUX1RHX1NUUkVBTQ=="}

        # 1. Baidu: qr_is_image == True, options before `-- baidu`
        baidu_client = StreamPanClient(mode="confirmed")
        with patch.object(commands_pan, "_open_pan_client", return_value=baidu_client), \
                patch.object(commands_pan, "_secret_store", return_value=mem_store):
            code, out, err = self.run_cli("pan", "login", "--qr-stream", "--json", "--poll-interval", "0.01", "--", "baidu")
        self.assertEqual(code, 0, out + err)
        self.assertEqual((baidu_client.entered, baidu_client.exited), (1, 1))
        events = [json.loads(line) for line in out.strip().splitlines() if line.strip()]
        self.assertEqual(len(events), 3)
        self.assertEqual(events[0]["event"], "qr")
        self.assertEqual(events[0]["provider"], "baidu")
        self.assertEqual(events[0]["status"], "waiting")
        self.assertIs(events[0]["qr_is_image"], True)
        self.assertEqual(events[0]["session_id"], "baidu_sid_1")
        self.assertEqual(events[0]["expires_in"], 120)
        self.assertEqual(events[1], {"event": "status", "provider": "baidu", "status": "scanned"})
        self.assertEqual(events[2]["event"], "status")
        self.assertEqual(events[2]["provider"], "baidu")
        self.assertEqual(events[2]["status"], "confirmed")
        self.assertIs(events[2]["ok"], True)
        self.assertEqual(events[2]["account_label"], "alice_pan")
        self.assertNotIn("TOPSECRET_STREAM_BDUSS", out + err)
        saved_bd = json.loads(mem_store.load_secret("pan_baidu").decode("utf-8"))
        self.assertEqual(saved_bd["bduss"], "TOPSECRET_STREAM_BDUSS")

        # 2. Quark (qr_is_image == False) + expired + error
        quark_client = StreamPanClient(mode="expired")
        with patch.object(commands_pan, "_open_pan_client", return_value=quark_client), \
                patch.object(commands_pan, "_secret_store", return_value=mem_store):
            code, out, err = self.run_cli("pan", "login", "--qr-stream", "--json", "--poll-interval", "0.01", "--", "quark")
        self.assertEqual(code, 1)
        q_events = [json.loads(line) for line in out.strip().splitlines() if line.strip()]
        self.assertIs(q_events[0]["qr_is_image"], False)
        self.assertEqual(q_events[-1], {"event": "status", "provider": "quark", "status": "expired", "ok": False})

        err_client = StreamPanClient(mode="start_error")
        with patch.object(commands_pan, "_open_pan_client", return_value=err_client), \
                patch.object(commands_pan, "_secret_store", return_value=mem_store):
            code, out, err = self.run_cli("pan", "login", "--qr-stream", "--json", "--", "123pan")
        self.assertEqual(code, 1)
        e_events = [json.loads(line) for line in out.strip().splitlines() if line.strip()]
        self.assertEqual(e_events[-1]["event"], "error")
        self.assertEqual(e_events[-1]["provider"], "pan123")
        self.assertEqual(e_events[-1]["status"], "failed")
        self.assertIs(e_events[-1]["ok"], False)
        self.assertNotIn("SECRET_CRASH", out + err)

        # 3. Telegram: single live PanClient session, qr_is_image == False, saves SecretStore
        tg_client = StreamPanClient(mode="confirmed")
        with patch.object(commands_pan, "_open_pan_client", return_value=tg_client), \
                patch.object(commands_pan, "_secret_store", return_value=mem_store):
            code, out, err = self.run_cli("tg", "login", "--qr", "--qr-stream", "--json", "--poll-interval", "0.01")
        self.assertEqual(code, 0, out + err)
        self.assertEqual((tg_client.entered, tg_client.exited), (1, 1))
        tg_events = [json.loads(line) for line in out.strip().splitlines() if line.strip()]
        self.assertEqual(len(tg_events), 3)
        self.assertEqual(tg_events[0]["event"], "qr")
        self.assertEqual(tg_events[0]["provider"], "telegram")
        self.assertEqual(tg_events[0]["status"], "waiting")
        self.assertEqual(tg_events[0]["qr_url"], "tg://login?token=live123")
        self.assertIs(tg_events[0]["qr_is_image"], False)
        self.assertEqual(tg_events[0]["session_id"], "tgqr_live_1")
        self.assertEqual(tg_events[1], {"event": "status", "provider": "telegram", "status": "scanned"})
        self.assertEqual(tg_events[2]["event"], "status")
        self.assertEqual(tg_events[2]["provider"], "telegram")
        self.assertEqual(tg_events[2]["status"], "confirmed")
        self.assertIs(tg_events[2]["ok"], True)
        self.assertNotIn("U0VDUkVUX1RHX1NUUkVBTQ==", out + err)
        saved_tg = json.loads(mem_store.load_secret("pan_telegram").decode("utf-8"))
        self.assertEqual(saved_tg["session_b64"], "U0VDUkVUX1RHX1NUUkVBTQ==")

        # Telegram expired
        tg_exp = StreamPanClient(mode="expired")
        with patch.object(commands_pan, "_open_pan_client", return_value=tg_exp), \
                patch.object(commands_pan, "_secret_store", return_value=mem_store):
            code, out, err = self.run_cli("tg", "login", "--qr", "--qr-stream", "--json", "--poll-interval", "0.01")
        self.assertEqual(code, 1)
        tg_exp_events = [json.loads(line) for line in out.strip().splitlines() if line.strip()]
        self.assertEqual(tg_exp_events[-1], {"event": "status", "provider": "telegram", "status": "expired", "ok": False})

    def test_pan_ls_search_bt_inspect_select_index_and_strict_select(self):
        mem_store = secure_store.SecretStore(
            self.root / "settings" / "secrets",
            key_provider=secure_store.MemoryKeyProvider(),
            force_stdlib_crypto=True,
        )

        class FakeBrowseClient:
            def __init__(self):
                self.downloads = []

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return None

            def pan_list_files(self, url, **kw):
                return {
                    "provider": "baidu",
                    "share_id": "1mix",
                    "items": [
                        {"index": 0, "name": "folderA", "size": 0, "is_dir": True},
                        {"index": 1, "name": "first.mp4", "size": 100, "is_dir": False},
                        {"index": 2, "name": "folderB", "size": 0, "is_dir": True},
                        {"index": 3, "name": "second.mp4", "size": 200, "is_dir": False},
                    ],
                }

            def pan_search_files(self, url, keyword, **kw):
                return {
                    "provider": "baidu",
                    "share_id": "1mix",
                    "keyword": keyword,
                    "items": [
                        {"index": 0, "name": "first.mp4", "size": 100, "is_dir": False},
                        {"index": 1, "name": "subdir", "size": 0, "is_dir": True},
                        {"index": 2, "name": "second.mp4", "size": 200, "is_dir": False},
                    ],
                }

            def pan_download(self, url, dest_dir, **kw):
                self.downloads.append(("pan", kw["selected_files"]))
                return {"provider": "baidu", "share_id": "1mix", "downloaded": []}

            def bt_download(self, target, dest_dir, **kw):
                self.downloads.append(("bt", kw["selected_files"]))
                return {"provider": "torrent", "task_id": "bt_2", "report": {"written_files": [], "uploaded": 0}}

        fake = FakeBrowseClient()
        out_dir = self.root / "out_sel"

        with patch.object(commands_pan, "_open_pan_client", return_value=fake), \
                patch.object(commands_pan, "_secret_store", return_value=mem_store):
            # 1. pan ls annotates 1-based select_index skipping directories
            code, out, err = self.run_cli("pan", "ls", "https://pan.baidu.com/s/1mix", "--json")
            self.assertEqual(code, 0, out + err)
            ls_items = json.loads(out)["items"]
            self.assertEqual([it["select_index"] for it in ls_items], [None, 1, None, 2])

            # 2. pan search annotates 1-based select_index (Go index 0 -> select_index 1)
            code, out, err = self.run_cli("pan", "search", "https://pan.baidu.com/s/1mix", "mp4", "--json")
            self.assertEqual(code, 0, out + err)
            search_items = json.loads(out)["items"]
            self.assertEqual([it["select_index"] for it in search_items], [1, None, 2])

            # 3. pan get rejects invalid/empty explicit --select instead of downloading all files
            for bad_spec in ("0", "", "   ", ",,,"):
                code, out, err = self.run_cli(
                    "pan", "get", "https://pan.baidu.com/s/1mix", "--select", bad_spec, "--folder", str(out_dir), "--json"
                )
                self.assertEqual(code, 1, f"expected failure for --select {bad_spec!r}")
                self.assertFalse(json.loads(out)["ok"])
            self.assertEqual(fake.downloads, [])

            # Valid --select 1 maps to 0-based [0] (first non-dir file)
            code, out, err = self.run_cli(
                "pan", "get", "https://pan.baidu.com/s/1mix", "--select", "1", "--folder", str(out_dir), "--json"
            )
            self.assertEqual(code, 0, out + err)
            self.assertEqual(fake.downloads[-1], ("pan", [0]))

            # 4. bt inspect annotates 1-based select_index on torrent.files and torrent.tree
            fake_bt_parsed = {
                "provider": "torrent",
                "torrent": {
                    "name": "Pack",
                    "files": [
                        {"index": 0, "path": "Pack/ep01.mkv", "length": 1000},
                        {"index": 1, "path": "Pack/ep02.mkv", "length": 2000},
                    ],
                    "tree": {
                        "name": "Pack",
                        "path": "Pack",
                        "is_dir": True,
                        "children": [
                            {"name": "ep01.mkv", "path": "Pack/ep01.mkv", "is_dir": False, "length": 1000},
                            {"name": "ep02.mkv", "path": "Pack/ep02.mkv", "is_dir": False, "index": 1, "length": 2000},
                        ],
                    },
                },
                "policy": {"no_upload": True, "drop_on_completion": True},
            }
            magnet = "magnet:?xt=urn:btih:0123456789abcdef0123456789abcdef01234567&dn=Pack"
            with patch.object(commands_pan, "_run_parse_share", return_value=("go", fake_bt_parsed)):
                code, out, err = self.run_cli("bt", "inspect", magnet, "--json")
            self.assertEqual(code, 0, out + err)
            bt_meta = json.loads(out)["torrent"]["torrent"]
            self.assertEqual([f["select_index"] for f in bt_meta["files"]], [1, 2])
            self.assertIsNone(bt_meta["tree"]["select_index"])
            self.assertEqual([c["select_index"] for c in bt_meta["tree"]["children"]], [1, 2])

            # 5. bt get rejects invalid/empty explicit --select
            for bad_spec in ("0", "", ",,,"):
                code, out, err = self.run_cli(
                    "bt", "get", magnet, "--select", bad_spec, "--folder", str(out_dir), "--json"
                )
                self.assertEqual(code, 1, f"expected bt get failure for --select {bad_spec!r}")
                self.assertFalse(json.loads(out)["ok"])

    def test_pan_search_preserves_original_share_select_index(self):
        mem_store = secure_store.SecretStore(
            self.root / "settings" / "secrets",
            key_provider=secure_store.MemoryKeyProvider(),
            force_stdlib_crypto=True,
        )

        class FakeSearchClient:
            def __init__(self):
                self.list_dir_paths: list[str] = []
                self.search_dir_paths: list[str] = []

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return None

            def pan_list_files(self, url, **kw):
                self.list_dir_paths.append(kw.get("dir_path", ""))
                return {
                    "provider": "baidu",
                    "share_id": "1ab",
                    "items": [
                        {"index": 0, "id": "101", "name": "A.mp4", "path": "/A.mp4", "size": 100, "is_dir": False},
                        {"index": 1, "id": "102", "name": "B.mp4", "path": "/B.mp4", "size": 200, "is_dir": False},
                    ],
                }

            def pan_search_files(self, url, keyword, **kw):
                self.search_dir_paths.append(kw.get("dir_path", ""))
                # Go handlePanSearchFiles renumbers matched subset starting from index=0.
                return {
                    "provider": "baidu",
                    "share_id": "1ab",
                    "keyword": keyword,
                    "items": [
                        {"index": 0, "id": "102", "name": "B.mp4", "path": "/B.mp4", "size": 200, "is_dir": False},
                        {"index": 1, "id": "999", "name": "B.mp4", "path": "/sub/B.mp4", "size": 200, "is_dir": False},
                    ],
                }

        fake_client = FakeSearchClient()
        with patch.object(commands_pan, "_open_pan_client", return_value=fake_client), \
                patch.object(commands_pan, "_secret_store", return_value=mem_store):
            code, out, err = self.run_cli("pan", "search", "https://pan.baidu.com/s/1ab", "B", "--dir", "/sub", "--json")
            self.assertEqual(code, 0, out + err)
            self.assertEqual(fake_client.search_dir_paths, ["/sub"])
            # `pan get --select` indexes against root share scope (`dir_path=""`), never `args.dir_path`.
            self.assertEqual(fake_client.list_dir_paths, [""])
            items = json.loads(out)["items"]
            self.assertEqual(len(items), 2)
            self.assertEqual(items[0]["name"], "B.mp4")
            self.assertEqual(items[0]["select_index"], 2)
            self.assertIsNone(items[1]["select_index"])


if __name__ == "__main__":
    unittest.main()
