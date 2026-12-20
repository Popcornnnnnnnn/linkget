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


if __name__ == "__main__":
    unittest.main()
