"""Wave 3 integration tests: Go pan-engine CLI subcommands (`pan`, `tg`, `bt`) and MCP `pan_*` tools."""
import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from linkget import accounts, cli, commands_pan, mcp_server, pan_client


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


if __name__ == "__main__":
    unittest.main()
