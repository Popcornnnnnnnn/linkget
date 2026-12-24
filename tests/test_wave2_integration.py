"""Wave 2 integration tests: G13-G17, G19-G26, G31a CLI subcommands, flags, library hook, and MCP tools."""
import contextlib
import io
import json
import os
from pathlib import Path
from subprocess import CompletedProcess
import tempfile
import unittest
from unittest.mock import patch

from media_stub import uninspected

from linkget import (
    accounts,
    batch,
    bilibili_auth,
    cli,
    commands_pan,
    commands_wave2,
    comments,
    content,
    danmaku,
    engine_update,
    engines,
    gdrive_backup,
    isolated_browser,
    library_db,
    live_record,
    mcp_server,
    media_collections,
    qr_vision,
    secure_store,
)
from linkget.media import DownloadResult


class Wave2IntegrationTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        for obj, attr, val in (
            (accounts, "directory", self.root / "settings" / "sessions"),
            (tempfile, "tempdir", str(self.root)),
            (cli.sys.stdin, "isatty", False),
            (batch, "SITE_INTERVAL", 0),
        ):
            patcher = (
                patch.object(obj, attr, val)
                if attr in {"tempdir", "SITE_INTERVAL"}
                else patch.object(obj, attr, return_value=val)
            )
            patcher.start()
            self.addCleanup(patcher.stop)

    def run_cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main(list(args))
        return code, out.getvalue(), err.getvalue()

    def test_list_subcommand_json_filtering(self):
        listing = media_collections.CollectionListing(
            site="bilibili",
            kind="bilibili_multi_p",
            title="Python Course",
            url="https://www.bilibili.com/video/BV1xx411c7mD?p=1",
            current_index=1,
            entries=[
                media_collections.CollectionEntry(1, "p1", "Intro Setup", "https://www.bilibili.com/video/BV1xx411c7mD?p=1", 60, "Alice"),
                media_collections.CollectionEntry(2, "p2", "Async Deep Dive", "https://www.bilibili.com/video/BV1xx411c7mD?p=2", 120, "Alice"),
                media_collections.CollectionEntry(3, "p3", "Async Testing", "https://www.bilibili.com/video/BV1xx411c7mD?p=3", 90, "Alice"),
            ],
        )
        with patch.object(commands_wave2, "_fetch_collection", return_value=listing):
            code, out, err = self.run_cli(
                "list",
                "https://www.bilibili.com/video/BV1xx411c7mD?p=2",
                "--after-current",
                "--filter", "async",
                "--json",
            )
        self.assertEqual(code, 0, out + err)
        data = json.loads(out)
        self.assertEqual(data["schema_version"], 1)
        self.assertTrue(data["ok"])
        self.assertEqual(data["command"], "list")
        self.assertEqual(data["total_count"], 3)
        self.assertEqual(data["filtered_count"], 2)
        self.assertEqual([item["index"] for item in data["items"]], [2, 3])

    def test_record_subcommand_json(self):
        rec_dir = self.root / "recordings"
        expected_out = rec_dir / "bilibili_live.mp4"

        class FakeRecorder:
            def __init__(self, stream_url, output_path, **kwargs):
                self.stream_url = stream_url
                self.output_path = Path(output_path)
                self.kwargs = kwargs

            def start(self):
                self.output_path.parent.mkdir(parents=True, exist_ok=True)
                self.output_path.write_bytes(b"ftypmp4-live-bytes")
                return self

            def wait(self):
                return live_record.LiveRecordResult(
                    output_path=self.output_path,
                    bytes_written=18,
                    duration_seconds=5.0,
                    stopped_reason="max_duration",
                )

        with patch.object(live_record, "LiveRecorder", FakeRecorder), \
                patch.object(cli, "find_tool", return_value="/bin/ffmpeg"):
            code, out, err = self.run_cli(
                "record",
                "https://live.bilibili.com/12345",
                "--folder", str(rec_dir),
                "--max-duration", "5s",
                "--json",
            )
        self.assertEqual(code, 0, out + err)
        data = json.loads(out)
        self.assertEqual(data["schema_version"], 1)
        self.assertTrue(data["ok"])
        self.assertEqual(data["command"], "record")
        self.assertEqual(data["site"], "bilibili")
        self.assertEqual(Path(data["output_path"]), expected_out)
        self.assertEqual(data["bytes_written"], 18)

    def test_comments_subcommand_exports_all_formats_and_json(self):
        archive = comments.CommentArchive(
            site="youtube",
            source_url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
            title="Demo Comments",
            comments=[
                comments.CommentItem(
                    comment_id="c1",
                    parent_id=None,
                    author="Bob",
                    text="Great tutorial!",
                    timestamp=1700000000,
                    likes=42,
                    pinned=True,
                    replies=[
                        comments.CommentItem("r1", "c1", "Alice", "Thanks!", 1700000100, 5),
                    ],
                )
            ],
        )
        export_dir = self.root / "comments-out"
        with patch.object(commands_wave2, "_fetch_comments_for_url", return_value=archive):
            code, out, err = self.run_cli(
                "comments",
                "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
                "--sort", "hot",
                "--limit", "50",
                "--format", "html,xlsx,csv,md",
                "--folder", str(export_dir),
                "--json",
            )
        self.assertEqual(code, 0, out + err)
        data = json.loads(out)
        self.assertEqual(data["schema_version"], 1)
        self.assertTrue(data["ok"])
        self.assertEqual(data["command"], "comments")
        self.assertEqual(data["fetched_count"], 1)
        self.assertEqual(len(data["exported_files"]), 4)
        suffixes = {Path(p).suffix for p in data["exported_files"]}
        self.assertEqual(suffixes, {".html", ".xlsx", ".csv", ".md"})
        for p in data["exported_files"]:
            self.assertTrue(Path(p).is_file())

    def test_qr_subcommand_image_and_clipboard_json(self):
        img = self.root / "qr.png"
        img.write_bytes(b"\x89PNG\r\n\x1a\nfake")
        payloads = [
            qr_vision.classify_qr_payload("https://weixin.qq.com/sph/AbCdEf12"),
            qr_vision.classify_qr_payload("wxp://f2f0skipme"),
        ]
        with patch.object(qr_vision, "scan_qr_image", return_value=payloads):
            code, out, err = self.run_cli("qr", str(img), "--json")
        self.assertEqual(code, 0, out + err)
        data = json.loads(out)
        self.assertEqual(data["schema_version"], 1)
        self.assertTrue(data["ok"])
        self.assertEqual(data["command"], "qr")
        self.assertEqual(data["source"], "image")
        self.assertEqual(data["total"], 2)
        self.assertEqual(data["supported_count"], 1)

        with patch.object(qr_vision, "scan_qr_clipboard", return_value=payloads[:1]):
            code, out, err = self.run_cli("qr", "--clipboard", "--json")
        self.assertEqual(code, 0, out + err)
        self.assertEqual(json.loads(out)["source"], "clipboard")

    def test_save_prints_title_on_one_line_for_the_mac_app(self):
        def fake_douyin(url, media_dir, cookies, **kwargs):
            (media_dir / "clip.mp4").write_bytes(b"video-data")
            return DownloadResult(expected_count=1, metadata={"title": "Tokyo\n\x1b[2JRamen"})

        with patch.object(cli, "download_douyin", side_effect=fake_douyin), \
                patch.object(cli, "inspect_files", side_effect=uninspected):
            code, out, err = self.run_cli(
                "https://www.douyin.com/video/123456", "--browser", "none", "--folder", str(self.root / "dl"))
        self.assertEqual(code, 0, out + err)
        # JSONParsers.completedTitle reads this exact prefix.
        self.assertRegex(out, r"(?m)^  Title   +Tokyo Ramen$")

    def test_library_history_search_folders_info_and_download_hook(self):
        out_dir = self.root / "dl"

        def fake_douyin(url, media_dir, cookies, **kwargs):
            (media_dir / "clip.mp4").write_bytes(b"video-data")
            return DownloadResult(expected_count=1, metadata={"title": "Tokyo Ramen Guide", "author": "Ken"})

        with patch.object(cli, "download_douyin", side_effect=fake_douyin), \
                patch.object(cli, "inspect_files", side_effect=uninspected):
            code, out, err = self.run_cli(
                "https://www.douyin.com/video/123456",
                "--browser", "none",
                "--folder", str(out_dir),
                "--json",
            )
        self.assertEqual(code, 0, out + err)

        # history --json sees the recorded download
        code, out, err = self.run_cli("history", "--site", "Douyin", "--json")
        self.assertEqual(code, 0, out + err)
        hist = json.loads(out)
        self.assertEqual(hist["schema_version"], 1)
        self.assertEqual(hist["count"], 1)
        item_id = hist["items"][0]["id"]

        # search --json finds it via FTS5
        code, out, err = self.run_cli("search", "Ramen", "--json")
        self.assertEqual(code, 0, out + err)
        found = json.loads(out)
        self.assertEqual(found["count"], 1)
        self.assertEqual(found["items"][0]["id"], item_id)

        # folders create / move / rename / list / delete
        code, out, err = self.run_cli("folders", "create", "Favorites", "--json")
        self.assertEqual(code, 0, out + err)
        code, out, err = self.run_cli("folders", "move", str(item_id), "Favorites", "--json")
        self.assertEqual(code, 0, out + err)
        self.assertEqual(json.loads(out)["item"]["folder_name"], "Favorites")
        code, out, err = self.run_cli("folders", "rename", "Favorites", "Food", "--json")
        self.assertEqual(code, 0, out + err)
        code, out, err = self.run_cli("folders", "list", "--json")
        self.assertEqual(code, 0, out + err)
        folder_names = {f["name"] for f in json.loads(out)["folders"]}
        self.assertIn("Food", folder_names)

        # info ID + display rename
        code, out, err = self.run_cli("info", str(item_id), "--rename", "Best Ramen", "--json")
        self.assertEqual(code, 0, out + err)
        info_data = json.loads(out)
        self.assertEqual(info_data["item"]["effective_title"], "Best Ramen")

        code, out, err = self.run_cli("folders", "delete", "Food", "--json")
        self.assertEqual(code, 0, out + err)
        self.assertTrue(json.loads(out)["deleted"])

    def test_cloud_setup_status_upload_and_download_flag(self):
        client_json = self.root / "client_secret.json"
        client_json.write_text(json.dumps({
            "installed": {
                "client_id": "test-client-id.apps.googleusercontent.com",
                "client_secret": "test-secret",
                "auth_uri": "https://accounts.google.com/o/oauth2/auth",
                "token_uri": "https://oauth2.googleapis.com/token",
                "redirect_uris": ["http://127.0.0.1"],
            }
        }))
        code, out, err = self.run_cli("cloud", "setup", "--client-secret", str(client_json), "--json")
        self.assertEqual(code, 0, out + err)
        setup_data = json.loads(out)
        self.assertTrue(setup_data["configured"])
        self.assertEqual(setup_data["scope"], gdrive_backup.GDRIVE_SCOPE)

        code, out, err = self.run_cli("cloud", "status", "--json")
        self.assertEqual(code, 0, out + err)
        self.assertTrue(json.loads(out)["configured"])

        sample = self.root / "video.mp4"
        sample.write_bytes(b"mp4-content")
        fake_res = [{"file_id": "gd1", "remote_path": "LinkGet/Media/other/2026-12/video.mp4", "status": "uploaded"}]
        with patch.object(commands_wave2, "upload_files_to_gdrive", return_value=fake_res) as mock_up:
            code, out, err = self.run_cli("cloud", "upload", str(sample), "--json")
        self.assertEqual(code, 0, out + err)
        mock_up.assert_called_once()
        self.assertEqual(json.loads(out)["uploads"][0]["file_id"], "gd1")

    def test_tui_non_interactive_guard_and_help_search(self):
        code, out, err = self.run_cli("tui", "--non-interactive", "--json")
        self.assertEqual(code, 2)
        payload = json.loads(out)
        self.assertEqual(payload["schema_version"], 1)
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["command"], "tui")

        code, out, err = self.run_cli("help", "--search", "proxy", "--json")
        self.assertEqual(code, 0, out + err)
        help_data = json.loads(out)
        self.assertEqual(help_data["schema_version"], 1)
        self.assertTrue(help_data["ok"])
        self.assertEqual(help_data["command"], "help")
        self.assertGreaterEqual(help_data["count"], 1)
        self.assertIn("proxy", help_data["topics"][0]["topic_id"])

    def test_config_proxy_auth_extras_upgrade_engines_and_doctor_verify_integrity(self):
        # config --proxy / --clear-proxy (redacts credentials)
        code, out, err = self.run_cli("config", "--proxy", "http://alice:supersecret@127.0.0.1:7890", "--json")
        self.assertEqual(code, 0, out + err)
        self.assertNotIn("supersecret", out)
        self.assertIn("127.0.0.1:7890", json.loads(out)["proxy"])

        code, out, err = self.run_cli("config", "--clear-proxy", "--json")
        self.assertEqual(code, 0, out + err)
        self.assertIsNone(json.loads(out)["proxy"])

        # auth --encrypt-sessions
        sessions_dir = accounts.directory()
        sessions_dir.mkdir(parents=True, exist_ok=True)
        cookie_txt = sessions_dir / "bilibili.com.txt"
        cookie_txt.write_text("# Netscape HTTP Cookie File\n.bilibili.com\tTRUE\t/\tTRUE\t0\tSESSDATA\tabc\n")
        mem_key = secure_store.MemoryKeyProvider()
        real_store = secure_store.SecretStore(commands_wave2.secure_store_root(), key_provider=mem_key)
        with patch.object(secure_store, "SecretStore", return_value=real_store):
            code, out, err = self.run_cli("auth", "--encrypt-sessions", "--json")
        self.assertEqual(code, 0, out + err)
        enc_data = json.loads(out)
        self.assertEqual(enc_data["migrated"], ["bilibili.com"])
        self.assertFalse(cookie_txt.exists())

        # auth bilibili --qr
        fake_bili = bilibili_auth.BiliAuthResult(
            cookies={"SESSDATA": "secret"},
            access_token="tok",
            refresh_token="ref",
            mid="123",
            uname="Tester",
            vip_label="VIP",
        )
        mem_bili_store = secure_store.SecretStore(
            commands_wave2.secure_store_root(),
            key_provider=secure_store.MemoryKeyProvider(),
            force_stdlib_crypto=True,
        )
        with patch.object(bilibili_auth, "login_bilibili_qr", return_value=fake_bili), \
                patch.object(commands_wave2, "_auth_secret_store", return_value=mem_bili_store):
            code, out, err = self.run_cli("auth", "bilibili", "--qr", "--json")
        self.assertEqual(code, 0, out + err)
        qr_auth = json.loads(out)
        self.assertEqual(qr_auth["action"], "qr")
        self.assertEqual(qr_auth["uname"], "Tester")
        self.assertTrue(qr_auth["authenticated"])
        self.assertNotIn("secret", out)

        # upgrade --engines --check --json
        fake_rel = engine_update.PackageReleaseInfo(
            package="yt-dlp",
            version="2026.12.20",
            wheel_filename="yt_dlp-2026.12.20-py3-none-any.whl",
            wheel_url="https://files.pythonhosted.org/yt_dlp.whl",
            sha256="a" * 64,
            channel="stable",
            update_available=True,
        )
        with patch.object(engine_update, "check_ytdlp_bundle_updates", return_value={"yt-dlp": fake_rel}), \
                patch.object(engine_update, "check_package_update", return_value=fake_rel):
            code, out, err = self.run_cli("upgrade", "--engines", "--channel", "stable", "--check", "--json")
        self.assertEqual(code, 0, out + err)
        up_data = json.loads(out)
        self.assertTrue(up_data["ok"])
        self.assertTrue(up_data["engines"])
        self.assertIn("yt-dlp", up_data["releases"])

        # doctor --verify-integrity --json
        with patch.object(cli, "find_tool", return_value="/bin/fake"), \
                patch.object(cli.subprocess, "run", return_value=CompletedProcess([], 0, "tool 1.0\n", "")):
            code, out, err = self.run_cli("doctor", "--verify-integrity", "--json")
        self.assertEqual(code, 0, out + err)
        doc_data = json.loads(out)
        self.assertTrue(doc_data["engine_integrity"]["ok"])

    def test_read_parser_accepts_comments_and_danmaku_and_enriches(self):
        parser = content.read_parser()
        parsed = parser.parse_args(["https://www.bilibili.com/video/BV1xx", "--comments", "--danmaku"])
        self.assertTrue(parsed.comments)
        self.assertTrue(parsed.danmaku)

        archive = comments.CommentArchive(
            site="youtube",
            source_url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
            title="Test",
            comments=[comments.CommentItem("c1", None, "Eve", "Nice video", 1700000000, 10)],
        )
        res = {"text": "Transcript body."}
        with patch.object(commands_wave2, "_fetch_comments_for_url", return_value=archive):
            enriched = commands_wave2.enrich_read_result(
                res,
                url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
                include_comments=True,
                include_danmaku=False,
            )
        self.assertIn("comments", enriched)
        self.assertIn("Nice video", enriched["text"])

    def test_danmaku_ass_and_burn_download_hooks_and_proxy_arg(self):
        # Verify engines.command_for appends --proxy when set and keeps default unchanged when unset
        tools = {"yt-dlp": "/bin/yt-dlp", "ffmpeg": "/bin/ffmpeg", "deno": "/bin/deno"}
        cmd_with_proxy = engines.command_for(
            type("A", (), {"proxy": "http://127.0.0.1:7890", "danmaku": "ass"})(),
            "https://www.bilibili.com/video/BV1xx",
            "yt-dlp",
            "bilibili.com",
            self.root,
            tools,
        )
        self.assertIn("--proxy", cmd_with_proxy)
        self.assertIn("--write-subs", cmd_with_proxy)
        self.assertIn("danmaku", cmd_with_proxy)

        # Verify --danmaku burn + --keep-original invokes danmaku.burn_danmaku_video
        out_dir = self.root / "dm-out"

        def fake_prepare(command, info_path, log, domain):
            info_path.write_text(json.dumps({"id": "BV1xx", "title": "DM Demo", "duration": 5}))
            return command

        def fake_run(command, **kwargs):
            media_dir = Path(command[command.index("-o") + 1]).parent
            (media_dir / "bilibili_BV1xx.mp4").write_bytes(b"orig-mp4")
            (media_dir / "bilibili_BV1xx.danmaku.xml").write_text(
                '<i><d p="1.5,1,25,16777215,1700000000,0,abc,1">Hello DM</d></i>',
                encoding="utf-8",
            )
            return CompletedProcess(command, 0, "", "")

        def fake_burn(video_path, ass_path, output_path, **kwargs):
            self.assertTrue(Path(ass_path).is_file())
            self.assertEqual(kwargs.get("fps"), 30)
            Path(output_path).write_bytes(b"burned-mp4")
            return danmaku.DanmakuBurnResult(Path(output_path), "libx264", False, 5.0, 10)

        with patch.object(cli, "find_tool", side_effect=lambda name: f"/bin/{name}"), \
                patch.object(cli, "prepare_video", side_effect=fake_prepare), \
                patch.object(cli, "run_process", side_effect=fake_run), \
                patch.object(cli.danmaku_mod, "burn_danmaku_video", side_effect=fake_burn) as mock_burn, \
                patch.object(cli, "inspect_files", side_effect=uninspected):
            code, out, err = self.run_cli(
                "https://www.bilibili.com/video/BV1xx",
                "--browser", "none",
                "--folder", str(out_dir),
                "--danmaku", "burn",
                "--danmaku-area", "50",
                "--danmaku-fps", "30",
                "--keep-original",
                "--json",
            )
        self.assertEqual(code, 0, out + err)
        mock_burn.assert_called_once()
        saved_names = sorted(p.name for p in out_dir.iterdir() if p.is_file())
        self.assertEqual(saved_names, ["bilibili_BV1xx.mp4", "bilibili_BV1xx_danmaku.mp4"])

    def test_mcp_wave2_tools_schema_and_dispatch(self):
        tools_res = mcp_server.handle_request({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
        tools_by_name = {t["name"]: t for t in tools_res["result"]["tools"]}
        for name in ("list_collection", "fetch_comments", "scan_qr", "search_library", "get_history", "record_live"):
            self.assertIn(name, tools_by_name)

        # Verify docs/AGENT_SKILL.md documents every tool in mcp_server.TOOLS
        skill_doc = (Path(__file__).resolve().parent.parent / "docs" / "AGENT_SKILL.md").read_text(encoding="utf-8")
        for tool in mcp_server.TOOLS:
            self.assertIn(tool["name"], skill_doc, f"MCP tool {tool['name']} missing from docs/AGENT_SKILL.md")

        with patch.object(mcp_server, "_run_cli_json", return_value={"ok": True}) as mock_run:
            mcp_server._call_tool("list_collection", {"url": "https://www.youtube.com/playlist?list=PL1", "select": "1-3", "after_current": True, "filter": "demo"})
            self.assertEqual(
                mock_run.call_args.args[0],
                ["list", "https://www.youtube.com/playlist?list=PL1", "--non-interactive", "--json", "--select=1-3", "--after-current", "--filter=demo"],
            )

            mcp_server._call_tool("fetch_comments", {"url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ", "sort": "time", "limit": 20, "replies": False, "format": "md,csv"})
            self.assertIn("--sort=time", mock_run.call_args.args[0])
            self.assertIn("--limit=20", mock_run.call_args.args[0])
            self.assertIn("--no-replies", mock_run.call_args.args[0])
            self.assertIn("--format=md,csv", mock_run.call_args.args[0])

            mcp_server._call_tool("scan_qr", {"clipboard": True})
            self.assertEqual(mock_run.call_args.args[0], ["qr", "--non-interactive", "--json", "--clipboard"])

            mcp_server._call_tool("search_library", {"query": "-weird query", "site": "Douyin", "limit": 10})
            self.assertEqual(
                mock_run.call_args.args[0],
                ["search", "--non-interactive", "--json", "--site=Douyin", "--limit=10", "--", "-weird query"],
            )

            mcp_server._call_tool("get_history", {"site": "Bilibili", "folder_name": "Favs", "limit": 25})
            self.assertEqual(
                mock_run.call_args.args[0],
                ["history", "--non-interactive", "--json", "--site=Bilibili", "--folder-name=Favs", "--limit=25"],
            )

            mcp_server._call_tool("record_live", {"url": "https://live.bilibili.com/123", "folder": str(self.root / "rec"), "max_duration": "10m"})
            self.assertEqual(
                mock_run.call_args.args[0],
                ["record", "https://live.bilibili.com/123", f"--folder={self.root / 'rec'}", "--non-interactive", "--json", "--max-duration=10m"],
            )

        # Invalid MCP calls raise -32602
        bad_calls = [
            ("list_collection", {"url": "ftp://bad", "select": "1"}),
            ("list_collection", {"url": "https://example.com/p", "select": "bad"}),
            ("fetch_comments", {"url": "https://example.com/v", "format": "exe"}),
            ("fetch_comments", {"url": "https://example.com/v", "limit": 0}),
            ("scan_qr", {}),
            ("scan_qr", {"clipboard": True, "image_path": "/tmp/a.png"}),
            ("search_library", {"query": "hi", "limit": 9999}),
            ("get_history", {"site": "-bad"}),
            ("record_live", {"url": "https://live.bilibili.com/1", "folder": str(self.root), "max_duration": "bad"}),
        ]
        for tool_name, tool_args in bad_calls:
            with self.subTest(tool=tool_name, args=tool_args), self.assertRaises(mcp_server._RPCError) as err:
                mcp_server._call_tool(tool_name, tool_args)
            self.assertEqual(err.exception.code, -32602)

    def test_review_fixes_bili_subs_danmaku_photos_gdrive_folder_alias_and_single_json(self):
        # 1) Bilibili --save-subs --sub-langs zh + --danmaku ass appends danmaku without duplicating
        tools = {"yt-dlp": "/bin/yt-dlp", "ffmpeg": "/bin/ffmpeg", "deno": "/bin/deno"}
        cmd = engines.command_for(
            type("A", (), {"save_subs": True, "sub_langs": "zh", "danmaku": "ass"})(),
            "https://www.bilibili.com/video/BV1xx",
            "yt-dlp",
            "bilibili.com",
            self.root,
            tools,
        )
        self.assertEqual(cmd[cmd.index("--sub-langs") + 1], "zh,danmaku")
        cmd_dedup = engines.command_for(
            type("A", (), {"save_subs": True, "sub_langs": "zh,danmaku", "danmaku": "ass"})(),
            "https://www.bilibili.com/video/BV1xx",
            "yt-dlp",
            "bilibili.com",
            self.root,
            tools,
        )
        self.assertEqual(cmd_dedup[cmd_dedup.index("--sub-langs") + 1], "zh,danmaku")

        # 2) --photos --upload-gdrive uploads staged files after Photos import; --trash-after-upload with --photos rejected
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as ctx:
            cli.main(["https://www.douyin.com/video/123456", "--photos", "--upload-gdrive", "--trash-after-upload"])
        self.assertEqual(ctx.exception.code, 2)

        def fake_douyin(url, media_dir, cookies, **kwargs):
            (media_dir / "photo_vid.mp4").write_bytes(b"video-bytes")
            return DownloadResult(expected_count=1, metadata={"title": "Photos GDrive"})

        uploaded_calls = []

        def fake_upload(paths, *, site="other", category="Media", trash_after_upload=False):
            uploaded_calls.append(([Path(p).name for p in paths], site, trash_after_upload))
            return [{"file_id": "gd-photo-1", "status": "uploaded"}]

        with patch.object(cli.sys, "platform", "darwin"), \
                patch.object(cli, "download_douyin", side_effect=fake_douyin), \
                patch.object(cli, "import_photos", side_effect=lambda files, date: (list(files), 0)), \
                patch.object(cli, "inspect_files", side_effect=uninspected), \
                patch.object(commands_wave2, "upload_files_to_gdrive", side_effect=fake_upload):
            code, out, err = self.run_cli(
                "https://www.douyin.com/video/123456",
                "--browser", "none",
                "--photos",
                "--upload-gdrive",
                "--json",
            )
        self.assertEqual(code, 0, out + err)
        self.assertEqual(uploaded_calls, [(["photo_vid.mp4"], "Douyin", False)])

        # 3) history --folder and search --folder alias
        code, out, err = self.run_cli("folders", "create", "MyTrips", "--json")
        self.assertEqual(code, 0, out + err)
        db = commands_wave2.open_library_db()
        try:
            item = db.record_download("https://example.com/trip", site="Douyin", title="Kyoto Autumn", folder="MyTrips")
        finally:
            db.close()
        code, out, err = self.run_cli("history", "--folder", "MyTrips", "--json")
        self.assertEqual(code, 0, out + err)
        self.assertEqual(json.loads(out)["items"][0]["id"], item.id)
        code, out, err = self.run_cli("search", "Kyoto", "--folder", "MyTrips", "--json")
        self.assertEqual(code, 0, out + err)
        self.assertEqual(json.loads(out)["items"][0]["id"], item.id)

        # 4) list --download --json and qr --download --json emit strictly ONE valid JSON object on stdout
        dl_dir = self.root / "nested-dl"
        listing = media_collections.CollectionListing(
            site="douyin",
            kind="douyin_collection",
            title="Nested List",
            url="https://www.douyin.com/collection/1",
            entries=[
                media_collections.CollectionEntry(1, "v1", "Clip 1", "https://www.douyin.com/video/111", 10, "A"),
            ],
        )
        with patch.object(commands_wave2, "_fetch_collection", return_value=listing), \
                patch.object(cli, "download_douyin", side_effect=fake_douyin), \
                patch.object(cli, "inspect_files", side_effect=uninspected):
            code, out, err = self.run_cli(
                "list", "https://www.douyin.com/collection/1",
                "--download", "--folder", str(dl_dir), "--json",
            )
        self.assertEqual(code, 0, out + err)
        list_payload = json.loads(out)  # Must parse as a single JSON document (no trailing second JSON!)
        self.assertEqual(list_payload["command"], "list")
        self.assertEqual(list_payload["download_exit_code"], 0)
        self.assertEqual(list_payload["download_result"]["command"], "batch")

        qr_img = self.root / "dl-qr.png"
        qr_img.write_bytes(b"\x89PNG\r\n\x1a\nfake")
        qr_payloads = [qr_vision.classify_qr_payload("https://www.douyin.com/video/222")]
        with patch.object(qr_vision, "scan_qr_image", return_value=qr_payloads), \
                patch.object(cli, "download_douyin", side_effect=fake_douyin), \
                patch.object(cli, "inspect_files", side_effect=uninspected):
            code, out, err = self.run_cli(
                "qr", str(qr_img), "--download", "--folder", str(dl_dir), "--json",
            )
        self.assertEqual(code, 0, out + err)
        qr_json = json.loads(out)  # Strictly ONE JSON document!
        self.assertEqual(qr_json["command"], "qr")
        self.assertEqual(qr_json["download_exit_code"], 0)
        self.assertEqual(qr_json["download_result"]["command"], "download")

    def test_gdrive_oauth_positional_setup_login_and_auto_refresh(self):
        import threading
        import time
        import urllib.parse
        import urllib.request

        client_json = self.root / "desktop_client.json"
        client_json.write_text(
            json.dumps(
                {
                    "installed": {
                        "client_id": "12345.apps.googleusercontent.com",
                        "client_secret": "GOCSPX-mock-secret",
                        "auth_uri": "https://accounts.google.com/o/oauth2/auth",
                        "token_uri": "https://oauth2.googleapis.com/token",
                        "redirect_uris": ["http://127.0.0.1"],
                    }
                }
            ),
            encoding="utf-8",
        )

        # 1. Positional `linkget cloud setup /path/to/client.json --no-browser --json`
        code, out, err = self.run_cli("cloud", "setup", str(client_json), "--no-browser", "--json")
        self.assertEqual(code, 0, out + err)
        setup_pos = json.loads(out)
        self.assertTrue(setup_pos["ok"])
        self.assertTrue(setup_pos["configured"])
        self.assertFalse(setup_pos["authenticated"])
        self.assertIn("https://accounts.google.com/o/oauth2/auth", setup_pos["authorization_url"])

        # 2. `linkget cloud login --no-browser --json` returns auth URL without opening browser
        with patch.object(commands_wave2, "_open_oauth_browser", side_effect=AssertionError("must not open browser")):
            code, out, err = self.run_cli("cloud", "login", "--no-browser", "--json")
        self.assertEqual(code, 0, out + err)
        login_nobrowser = json.loads(out)
        self.assertTrue(login_nobrowser["ok"])
        self.assertEqual(login_nobrowser["action"], "login")
        self.assertIn("authorization_url", login_nobrowser)

        # 3. Interactive `linkget cloud login --json` runs real LoopbackOAuthCallbackServer + exchange_auth_code + SecretStore
        mem_key = secure_store.MemoryKeyProvider()
        real_store = secure_store.SecretStore(commands_wave2.secure_store_root(), key_provider=mem_key)
        opened_urls: list[str] = []

        def fake_open_browser(auth_url: str) -> bool:
            opened_urls.append(auth_url)
            parsed = urllib.parse.urlsplit(auth_url)
            qs = urllib.parse.parse_qs(parsed.query)
            redirect_uri = qs["redirect_uri"][0]
            state = qs["state"][0]

            def _hit_callback() -> None:
                cb_url = f"{redirect_uri}?code=FAKE_AUTH_CODE_42&state={urllib.parse.quote(state)}"
                with urllib.request.urlopen(cb_url, timeout=5) as resp:
                    resp.read()

            threading.Thread(target=_hit_callback, daemon=True).start()
            return True

        initial_token = gdrive_backup.OAuthToken(
            access_token="ya29.INITIAL_EXPIRED_TOKEN",
            refresh_token="1//REFRESH_TOKEN_ABC",
            token_type="Bearer",
            expires_at=time.time() - 120.0,  # Already expired to verify auto-refresh next!
            scope=gdrive_backup.GDRIVE_SCOPE,
        )

        with patch.object(commands_wave2, "_gdrive_secret_store", return_value=real_store), \
                patch.object(commands_wave2, "_open_oauth_browser", side_effect=fake_open_browser), \
                patch.object(gdrive_backup, "exchange_auth_code", return_value=initial_token) as mock_exchange:
            code, out, err = self.run_cli("cloud", "login", "--json")

        self.assertEqual(code, 0, out + err)
        self.assertEqual(len(opened_urls), 1)
        mock_exchange.assert_called_once()
        self.assertEqual(mock_exchange.call_args.kwargs["code"], "FAKE_AUTH_CODE_42")
        login_res = json.loads(out)
        self.assertTrue(login_res["ok"])
        self.assertTrue(login_res["authenticated"])
        self.assertTrue(login_res["has_refresh_token"])
        self.assertEqual(login_res["secret_name"], "gdrive_oauth_token")
        self.assertNotIn("ya29.INITIAL_EXPIRED_TOKEN", out)
        self.assertNotIn("1//REFRESH_TOKEN_ABC", out)

        # 3b. Interactive positional `linkget cloud setup /path/to/client.json` also runs browser OAuth + SecretStore
        with patch.object(commands_wave2, "_gdrive_secret_store", return_value=real_store), \
                patch.object(commands_wave2, "_open_oauth_browser", side_effect=fake_open_browser), \
                patch.object(gdrive_backup, "exchange_auth_code", return_value=initial_token) as mock_setup_exchange:
            code, out, err = self.run_cli("cloud", "setup", str(client_json))
        self.assertEqual(code, 0, out + err)
        mock_setup_exchange.assert_called_once()
        self.assertEqual(len(opened_urls), 2)

        # `cloud status --json` sees encrypted SecretStore token without Keychain decryption
        code, out, err = self.run_cli("cloud", "status", "--json")
        self.assertEqual(code, 0, out + err)
        self.assertTrue(json.loads(out)["authenticated"])

        # 4. `_resolve_gdrive_access_token()` detects expired SecretStore token, auto-refreshes, and persists!
        refreshed_token = gdrive_backup.OAuthToken(
            access_token="ya29.FRESH_REFRESHED_TOKEN_99",
            refresh_token="1//REFRESH_TOKEN_ABC",
            token_type="Bearer",
            expires_at=time.time() + 3600.0,
            scope=gdrive_backup.GDRIVE_SCOPE,
        )
        with patch.object(commands_wave2, "_gdrive_secret_store", return_value=real_store), \
                patch.object(gdrive_backup, "refresh_access_token", return_value=refreshed_token) as mock_refresh:
            resolved = commands_wave2._resolve_gdrive_access_token()
            self.assertEqual(resolved, "ya29.FRESH_REFRESHED_TOKEN_99")
            mock_refresh.assert_called_once()

            # Second call uses the newly persisted unexpired token without refreshing again!
            resolved_again = commands_wave2._resolve_gdrive_access_token()
            self.assertEqual(resolved_again, "ya29.FRESH_REFRESHED_TOKEN_99")
            self.assertEqual(mock_refresh.call_count, 1)

    def test_auth_status_json_all_sixteen_platforms_offline(self):
        # Populate a few representative sessions/secrets offline
        mem_key = secure_store.MemoryKeyProvider()
        store = secure_store.SecretStore(commands_wave2.secure_store_root(), key_provider=mem_key)
        store.save_secret("weixin_yuanbao_hy_token", b'{"hy_token":"tok"}')
        store.save_secret("pan_baidu", b'{"bduss":"b"}')
        store.save_secret("gdrive_oauth_token", b'{"access_token":"a"}')

        sessions_dir = accounts.directory()
        sessions_dir.mkdir(parents=True, exist_ok=True)
        (sessions_dir / "bilibili.com.txt").write_text(
            "# Netscape HTTP Cookie File\n.bilibili.com\tTRUE\t/\tTRUE\t4102444800\tSESSDATA\tvalid_val\n",
            encoding="utf-8",
        )
        accounts.set_preferences(blocked=["weibo.com"])

        # Status decrypts the synthetic pan session, using the same in-memory key.
        with patch.object(secure_store, "MacOSKeychainProvider", return_value=mem_key), \
                patch.object(commands_wave2.urllib.request, "urlopen", side_effect=AssertionError("no network allowed")), \
                patch.object(isolated_browser, "launch_login_window", side_effect=AssertionError("no browser allowed")):
            code, out, err = self.run_cli("auth", "status", "--json")

        self.assertEqual(code, 0, out + err)
        data = json.loads(out)
        self.assertEqual(data["schema_version"], 1)
        self.assertTrue(data["ok"])
        self.assertEqual(data["command"], "auth status")

        expected_platforms = [
            "weixin", "bilibili", "douyin", "xiaohongshu", "x", "youtube",
            "weibo", "instagram", "tiktok", "pixiv", "baidu", "quark", "pan123",
            "pikpak", "mega", "telegram", "gdrive",
        ]
        self.assertEqual(data["platform_count"], 17)
        self.assertEqual([item["id"] for item in data["items"]], expected_platforms)
        self.assertEqual(set(data["platforms"].keys()), set(expected_platforms))

        self.assertTrue(data["platforms"]["weixin"]["ready"])
        self.assertEqual(data["platforms"]["weixin"]["state"], "saved")
        self.assertTrue(data["platforms"]["bilibili"]["ready"])
        self.assertEqual(data["platforms"]["bilibili"]["state"], "saved")
        self.assertFalse(data["platforms"]["weibo"]["ready"])
        self.assertEqual(data["platforms"]["weibo"]["state"], "blocked")
        self.assertTrue(data["platforms"]["baidu"]["ready"])
        self.assertFalse(data["platforms"]["quark"]["ready"])
        self.assertTrue(data["platforms"]["mega"]["ready"])
        self.assertEqual(data["platforms"]["mega"]["state"], "no_login_required")
        self.assertTrue(data["platforms"]["gdrive"]["ready"])

    def test_mcp_config_command_all_and_per_client(self):
        with patch.object(commands_wave2.shutil, "which", return_value="/opt/homebrew/bin/linkget"):
            code, out, err = self.run_cli("mcp-config", "--json")
            self.assertEqual(code, 0, out + err)
            all_data = json.loads(out)
            self.assertEqual(all_data["schema_version"], 1)
            self.assertTrue(all_data["ok"])
            self.assertEqual(all_data["command"], "mcp-config")
            self.assertEqual(all_data["client"], "all")
            self.assertEqual(all_data["binary_path"], "/opt/homebrew/bin/linkget")
            self.assertEqual(all_data["server"]["command"], "/opt/homebrew/bin/linkget")
            self.assertEqual(all_data["server"]["args"], ["mcp"])
            self.assertEqual(set(all_data["clients"].keys()), {"claude", "cursor", "codex", "t3"})
            for name in ("claude", "cursor", "codex", "t3"):
                entry = all_data["clients"][name]
                parsed_snippet = json.loads(entry["snippet"])
                self.assertEqual(
                    parsed_snippet["mcpServers"]["linkget"],
                    {"command": "/opt/homebrew/bin/linkget", "args": ["mcp"]},
                )
            self.assertIn("[mcp_servers.linkget]", all_data["clients"]["codex"]["toml_snippet"])

            # Per-client JSON and plain ready-to-paste output
            for client_name in ("claude", "cursor", "codex", "t3"):
                code, out, err = self.run_cli("mcp-config", "--client", client_name, "--json")
                self.assertEqual(code, 0, out + err)
                one = json.loads(out)
                self.assertEqual(one["client"], client_name)
                self.assertEqual(list(one["clients"].keys()), [client_name])
                self.assertEqual(json.loads(one["snippet"])["mcpServers"]["linkget"]["command"], "/opt/homebrew/bin/linkget")

                code, plain_out, err = self.run_cli("mcp-config", "--client", client_name)
                self.assertEqual(code, 0, plain_out + err)
                self.assertEqual(json.loads(plain_out)["mcpServers"]["linkget"]["command"], "/opt/homebrew/bin/linkget")

    def test_auth_logout_removes_encrypted_secrets_and_flips_status_to_missing(self):
        mem_key = secure_store.MemoryKeyProvider()
        store = secure_store.SecretStore(commands_wave2.secure_store_root(), key_provider=mem_key)

        # Populate encrypted secrets across all 9 supported logout platforms + local files
        store.save_secret("weixin_yuanbao_hy_token", b'{"hy_token":"SECRET_WX_TOK"}')
        store.save_secret("bilibili.com", b"# Netscape HTTP Cookie File\n.bilibili.com\tTRUE\t/\tTRUE\t4102444800\tSESSDATA\tSECRET_BILI\n")
        store.save_secret("pan_baidu", b'{"bduss":"SECRET_BD"}')
        store.save_secret("pan_quark", b'{"cookie":"SECRET_QK"}')
        store.save_secret("pan_pan123", b'{"access_token":"SECRET_123"}')
        store.save_secret("pan_pikpak", b'{"access_token":"SECRET_PP"}')
        store.save_secret("pan_mega", b'{"session":"SECRET_MEGA"}')
        store.save_secret("pan_telegram", b'{"session_b64":"SECRET_TG"}')
        store.save_secret("gdrive_oauth_token", b'{"access_token":"SECRET_GD"}')

        sessions_dir = accounts.directory()
        sessions_dir.mkdir(parents=True, exist_ok=True)
        bili_txt = sessions_dir / "bilibili.com.txt"
        bili_txt.write_text(
            "# Netscape HTTP Cookie File\n.bilibili.com\tTRUE\t/\tTRUE\t4102444800\tSESSDATA\tSECRET_BILI_TXT\n",
            encoding="utf-8",
        )
        legacy_gd = commands_wave2._gdrive_token_path()
        legacy_gd.parent.mkdir(parents=True, exist_ok=True)
        legacy_gd.write_text('{"access_token":"SECRET_GD_LEGACY"}', encoding="utf-8")

        clean_env = {
            k: v for k, v in commands_wave2.os.environ.items()
            if k not in {"LINKGET_YUANBAO_HY_TOKEN", "LINKGET_GDRIVE_ACCESS_TOKEN", "LINKGET_TG_API_ID", "LINKGET_TG_BUILTIN_CREDENTIALS"}
        }
        # Every store opened by auth status/logout must use the fixture key.
        with patch.object(secure_store, "MacOSKeychainProvider", return_value=mem_key), \
                patch.dict(commands_wave2.os.environ, clean_env, clear=True):
            # Confirm initial ready state
            code, out, err = self.run_cli("auth", "status", "--json")
            self.assertEqual(code, 0, out + err)
            before = json.loads(out)["platforms"]
            for pid in ("weixin", "bilibili", "baidu", "quark", "pan123", "pikpak", "telegram", "gdrive"):
                self.assertTrue(before[pid]["ready"], f"expected {pid} ready before logout")
                self.assertEqual(before[pid]["state"], "saved")

            # Logout bilibili (removes both encrypted secret and plaintext cookie file)
            code, out, err = self.run_cli("auth", "logout", "bilibili", "--json")
            self.assertEqual(code, 0, out + err)
            bili_res = json.loads(out)
            self.assertEqual(bili_res["ok"], True)
            self.assertEqual(bili_res["platform"], "bilibili")
            self.assertEqual(bili_res["removed"], True)
            self.assertEqual(bili_res["session_state"], "missing")
            self.assertFalse(bili_txt.exists())
            self.assertNotIn("SECRET_BILI", out + err)

            # Second logout is idempotent with removed=False
            code, out, err = self.run_cli("auth", "logout", "bilibili", "--json")
            self.assertEqual(code, 0, out + err)
            self.assertEqual(json.loads(out)["removed"], False)

            # Logout weixin
            code, out, err = self.run_cli("auth", "logout", "weixin", "--json")
            self.assertEqual(code, 0, out + err)
            wx_res = json.loads(out)
            self.assertEqual(wx_res["ok"], True)
            self.assertEqual(wx_res["platform"], "weixin")
            self.assertEqual(wx_res["removed"], True)
            self.assertEqual(wx_res["session_state"], "missing")
            self.assertNotIn("SECRET_WX", out + err)

            # Logout remaining cloud/messenger platforms
            for plat in ("baidu", "quark", "123pan", "pikpak", "mega", "telegram", "gdrive"):
                code, out, err = self.run_cli("auth", "logout", plat, "--json")
                self.assertEqual(code, 0, f"{plat}: {out}{err}")
                res = json.loads(out)
                self.assertTrue(res["ok"])
                self.assertEqual(res["platform"], plat)
                self.assertTrue(res["removed"])
                self.assertEqual(res["session_state"], "missing")
            self.assertFalse(legacy_gd.exists())

            # Verify auth status --json flipped all of them to missing
            code, out, err = self.run_cli("auth", "status", "--json")
            self.assertEqual(code, 0, out + err)
            after = json.loads(out)["platforms"]
            for pid in ("weixin", "bilibili", "baidu", "quark", "pan123", "pikpak", "telegram", "gdrive"):
                self.assertFalse(after[pid]["ready"], f"expected {pid} not ready after logout")
                self.assertEqual(after[pid]["state"], "missing")
            self.assertEqual(after["mega"]["state"], "no_login_required")

            # Human output works cleanly
            code, out, err = self.run_cli("auth", "logout", "weixin")
            self.assertEqual(code, 0, out + err)
            self.assertIn("weixin", out)

            # Unsupported platform returns structured JSON error
            code, out, err = self.run_cli("auth", "logout", "unknown_platform", "--json")
            self.assertEqual(code, 1)
            self.assertFalse(json.loads(out)["ok"])

    def test_bilibili_qr_two_step_no_poll_and_poll_lifecycle(self):
        import time as _time

        mem_key = secure_store.MemoryKeyProvider()
        store = secure_store.SecretStore(commands_wave2.secure_store_root(), key_provider=mem_key)

        fake_session = bilibili_auth.QrSession(
            auth_code="qr_session_key_123",
            qr_url="https://passport.bilibili.com/h5-app/passport/login/scan?navhide=1&qrcode_key=qr_session_key_123",
            mode="tv",
            expires_at=_time.time() + 180.0,
        )

        # Step 1: --qr --no-poll --json returns qr_url + session_id immediately without polling
        with patch.object(bilibili_auth, "request_bilibili_qr", return_value=fake_session) as mock_req, \
                patch.object(bilibili_auth, "poll_bilibili_qr", side_effect=AssertionError("must not poll")), \
                patch.object(bilibili_auth, "login_bilibili_qr", side_effect=AssertionError("must not block")):
            code, out, err = self.run_cli("auth", "bilibili", "--qr", "--no-poll", "--json")
        self.assertEqual(code, 0, out + err)
        mock_req.assert_called_once()
        step1 = json.loads(out)
        self.assertTrue(step1["ok"])
        self.assertEqual(step1["provider"], "bilibili")
        self.assertEqual(step1["status"], "waiting")
        self.assertEqual(step1["qr_url"], fake_session.qr_url)
        self.assertEqual(step1["session_id"], "qr_session_key_123")
        self.assertGreaterEqual(step1["expires_in"], 175)
        self.assertLessEqual(step1["expires_in"], 181)

        # Step 2: --qr --poll <key> --json across waiting / scanned / expired / confirmed
        with patch.object(commands_wave2, "_auth_secret_store", return_value=store):
            for status_name in ("waiting", "scanned", "expired"):
                with patch.object(
                    bilibili_auth,
                    "poll_bilibili_qr",
                    return_value=bilibili_auth.QrPollState(status=status_name, message=f"state {status_name}"),
                ) as mock_poll:
                    code, out, err = self.run_cli("auth", "bilibili", "--qr", "--poll", "qr_session_key_123", "--json")
                self.assertEqual(code, 0, out + err)
                mock_poll.assert_called_once()
                self.assertEqual(mock_poll.call_args.args[0].auth_code, "qr_session_key_123")
                polled = json.loads(out)
                self.assertTrue(polled["ok"])
                self.assertEqual(polled["provider"], "bilibili")
                self.assertEqual(polled["status"], status_name)
                self.assertEqual(polled["session_id"], "qr_session_key_123")
                self.assertEqual(store.list_secrets(), [])

            # Confirmed persists encrypted cookies to SecretStore and never echoes secrets
            confirmed_result = bilibili_auth.BiliAuthResult(
                cookies={
                    "SESSDATA": "TOP_SECRET_BILI_SESSDATA",
                    "bili_jct": "TOP_SECRET_BILI_JCT",
                    "DedeUserID": "98765",
                },
                access_token="TOP_SECRET_ACCESS",
                refresh_token="TOP_SECRET_REFRESH",
                mid=98765,
                uname="BiliUser",
                vip_label="大会员",
                expires_at=4102444800.0,
            )
            with patch.object(
                bilibili_auth,
                "poll_bilibili_qr",
                return_value=bilibili_auth.QrPollState(status="confirmed", result=confirmed_result, message="Login confirmed"),
            ):
                code, out, err = self.run_cli("auth", "bilibili", "--qr", "--poll", "qr_session_key_123", "--json")
            self.assertEqual(code, 0, out + err)
            confirmed = json.loads(out)
            self.assertTrue(confirmed["ok"])
            self.assertEqual(confirmed["provider"], "bilibili")
            self.assertEqual(confirmed["status"], "confirmed")
            self.assertEqual(confirmed["session_id"], "qr_session_key_123")
            self.assertTrue(confirmed["authenticated"])
            self.assertEqual(confirmed["uname"], "BiliUser")
            self.assertEqual(confirmed["mid"], 98765)
            self.assertEqual(confirmed["cookie_count"], 3)
            for secret_val in ("TOP_SECRET_BILI_SESSDATA", "TOP_SECRET_BILI_JCT", "TOP_SECRET_ACCESS", "TOP_SECRET_REFRESH"):
                self.assertNotIn(secret_val, out + err)

            saved_raw = store.load_secret("bilibili.com")
            self.assertIsNotNone(saved_raw)
            saved_text = saved_raw.decode("utf-8")
            self.assertIn("SESSDATA\tTOP_SECRET_BILI_SESSDATA", saved_text)
            self.assertIn("bili_jct\tTOP_SECRET_BILI_JCT", saved_text)

            # auth status --json sees bilibili as saved, then auth logout bilibili flips it back to missing
            code, out, err = self.run_cli("auth", "status", "--json")
            self.assertEqual(code, 0, out + err)
            self.assertTrue(json.loads(out)["platforms"]["bilibili"]["ready"])
            self.assertEqual(json.loads(out)["platforms"]["bilibili"]["state"], "saved")

            code, out, err = self.run_cli("auth", "logout", "bilibili", "--json")
            self.assertEqual(code, 0, out + err)
            self.assertTrue(json.loads(out)["removed"])

            code, out, err = self.run_cli("auth", "status", "--json")
            self.assertEqual(code, 0, out + err)
            self.assertFalse(json.loads(out)["platforms"]["bilibili"]["ready"])
            self.assertEqual(json.loads(out)["platforms"]["bilibili"]["state"], "missing")

        # Invalid flag combinations fail cleanly
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as ctx:
            cli.main(["auth", "bilibili", "--no-poll"])
        self.assertEqual(ctx.exception.code, 2)
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as ctx:
            cli.main(["auth", "bilibili", "--qr", "--no-poll", "--poll", "abc"])
        self.assertEqual(ctx.exception.code, 2)

    def test_pan_ls_and_search_json_include_share_url(self):
        class FakePanClient:
            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def pan_list_files(self, url, **kw):
                return {
                    "provider": "baidu",
                    "share_id": "1abc",
                    "items": [{"index": 0, "name": "demo.mp4", "size": 512, "is_dir": False}],
                }

            def pan_search_files(self, url, keyword, **kw):
                return {
                    "provider": "baidu",
                    "share_id": "1abc",
                    "keyword": keyword,
                    "items": [{"index": 0, "name": "demo.mp4", "size": 512, "is_dir": False}],
                }

        share_url = "https://pan.baidu.com/s/1abc"
        mem_store = secure_store.SecretStore(
            commands_wave2.secure_store_root(),
            key_provider=secure_store.MemoryKeyProvider(),
        )
        with patch.object(commands_pan, "_open_pan_client", return_value=FakePanClient()), \
                patch.object(commands_pan, "_secret_store", return_value=mem_store):
            code, out, err = self.run_cli("pan", "ls", share_url, "--non-interactive", "--json")
            self.assertEqual(code, 0, out + err)
            ls_data = json.loads(out)
            self.assertTrue(ls_data["ok"])
            self.assertEqual(ls_data["url"], share_url)
            self.assertEqual(ls_data["provider"], "baidu")
            self.assertEqual(ls_data["share_id"], "1abc")
            self.assertEqual(ls_data["count"], 1)

            code, out, err = self.run_cli("pan", "search", share_url, "demo", "--non-interactive", "--json")
            self.assertEqual(code, 0, out + err)
            search_data = json.loads(out)
            self.assertTrue(search_data["ok"])
            self.assertEqual(search_data["url"], share_url)
            self.assertEqual(search_data["keyword"], "demo")
            self.assertEqual(search_data["count"], 1)

    def test_accounts_secret_store_bilibili_bridge_and_0600_netscape(self):
        mem_store = secure_store.SecretStore(
            accounts.secure_store_root(),
            key_provider=secure_store.MemoryKeyProvider(),
            force_stdlib_crypto=True,
        )
        secret_val = "TOP_SECRET_SESSDATA_BRIDGE_999"
        netscape_payload = (
            "# Netscape HTTP Cookie File\n"
            f".bilibili.com\tTRUE\t/\tTRUE\t0\tSESSDATA\t{secret_val}\n"
            ".bilibili.com\tTRUE\t/\tTRUE\t0\tbili_jct\tCSRF_TOKEN_ABC\n"
        ).encode("utf-8")

        with patch.object(accounts, "_secret_store", return_value=mem_store):
            self.assertFalse(accounts.has_saved("bilibili"))
            self.assertFalse(accounts.copy_saved("bilibili", self.root / "missing.txt"))

            mem_store.save_secret("bilibili.com", netscape_payload)

            self.assertTrue(accounts.has_saved("bilibili"))
            self.assertTrue(accounts.has_saved("bilibili.com"))

            dest = self.root / "materialized_cookies.txt"
            out_buf, err_buf = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out_buf), contextlib.redirect_stderr(err_buf):
                copied = accounts.copy_saved("bilibili", dest)
            self.assertTrue(copied)
            self.assertTrue(dest.is_file())
            self.assertEqual(dest.stat().st_mode & 0o777, 0o600)
            self.assertEqual(out_buf.getvalue(), "")
            self.assertEqual(err_buf.getvalue(), "")
            self.assertNotIn(secret_val, out_buf.getvalue() + err_buf.getvalue())

            written = dest.read_text(encoding="utf-8")
            self.assertTrue(written.startswith("# Netscape HTTP Cookie File"))
            self.assertIn(f"SESSDATA\t{secret_val}", written)
            _, sess_state = accounts.read_session(dest, "bilibili.com")
            self.assertEqual(sess_state.state, "unverified")

            # Ephemeral context manager materializes 0600 file and cleans it on exit
            with accounts.ephemeral_cookie_file("bilibili") as ephem_path:
                self.assertTrue(ephem_path.is_file())
                self.assertEqual(ephem_path.stat().st_mode & 0o777, 0o600)
                self.assertIn(f"SESSDATA\t{secret_val}", ephem_path.read_text(encoding="utf-8"))
            self.assertFalse(ephem_path.exists())

            # Alternate key name (bilibili_cookies) & JSON cookie map format also work
            mem_store.delete_secret("bilibili.com")
            mem_store.save_secret(
                "bilibili_cookies",
                json.dumps({"cookies": {"SESSDATA": secret_val}, "expires_at": 0}).encode("utf-8"),
            )
            self.assertTrue(accounts.has_saved("bilibili"))
            dest2 = self.root / "materialized_json_cookies.txt"
            self.assertTrue(accounts.copy_saved("bilibili.com", dest2))
            self.assertEqual(dest2.stat().st_mode & 0o777, 0o600)
            self.assertIn(f"SESSDATA\t{secret_val}", dest2.read_text(encoding="utf-8"))

            # Expired SecretStore cookie is rejected cleanly
            mem_store.delete_secret("bilibili_cookies")
            expired_payload = (
                "# Netscape HTTP Cookie File\n"
                f".bilibili.com\tTRUE\t/\tTRUE\t1000000000\tSESSDATA\t{secret_val}\n"
            ).encode("utf-8")
            mem_store.save_secret("bilibili.com", expired_payload)
            self.assertFalse(accounts.has_saved("bilibili"))
            self.assertFalse(accounts.copy_saved("bilibili", self.root / "expired_out.txt"))

            # Legacy plaintext fallback still works when SecretStore has no valid entry
            legacy_src = self.root / "legacy_bili.txt"
            legacy_src.write_bytes(netscape_payload)
            accounts.save(legacy_src, "bilibili.com")
            self.assertTrue(accounts.has_saved("bilibili"))
            dest_legacy = self.root / "legacy_copied.txt"
            self.assertTrue(accounts.copy_saved("bilibili", dest_legacy))
            self.assertEqual(dest_legacy.stat().st_mode & 0o777, 0o600)

    def test_auth_bilibili_qr_stream_ndjson_lifecycle(self):
        import time as _time

        mem_store = secure_store.SecretStore(
            commands_wave2.secure_store_root(),
            key_provider=secure_store.MemoryKeyProvider(),
            force_stdlib_crypto=True,
        )
        fake_session = bilibili_auth.QrSession(
            auth_code="bili_stream_key_42",
            qr_url="https://passport.bilibili.com/h5-app/passport/login/scan?qrcode_key=bili_stream_key_42",
            mode="tv",
            expires_at=_time.time() + 180.0,
        )
        confirmed_result = bilibili_auth.BiliAuthResult(
            cookies={
                "SESSDATA": "TOP_SECRET_STREAM_SESSDATA",
                "bili_jct": "TOP_SECRET_STREAM_JCT",
            },
            access_token="TOP_SECRET_STREAM_ACCESS",
            refresh_token="TOP_SECRET_STREAM_REFRESH",
            mid=777,
            uname="StreamBiliUser",
            vip_label="大会员",
            expires_at=4102444800.0,
        )
        poll_sequence = [
            bilibili_auth.QrPollState(status="waiting", message="Waiting"),
            bilibili_auth.QrPollState(status="scanned", message="Scanned"),
            bilibili_auth.QrPollState(status="scanned", message="Scanned again"),
            bilibili_auth.QrPollState(status="confirmed", result=confirmed_result, message="Confirmed"),
        ]

        with patch.object(commands_wave2, "_auth_secret_store", return_value=mem_store), \
                patch.object(accounts, "_secret_store", return_value=mem_store), \
                patch.object(bilibili_auth, "request_bilibili_qr", return_value=fake_session), \
                patch.object(bilibili_auth, "poll_bilibili_qr", side_effect=poll_sequence), \
                patch.object(commands_wave2.time, "sleep", return_value=None):
            code, out, err = self.run_cli("auth", "bilibili", "--qr", "--qr-stream", "--json")

        self.assertEqual(code, 0, out + err)
        events = [json.loads(line) for line in out.strip().splitlines() if line.strip()]
        self.assertEqual(len(events), 3)
        self.assertEqual(events[0]["event"], "qr")
        self.assertEqual(events[0]["provider"], "bilibili")
        self.assertEqual(events[0]["status"], "waiting")
        self.assertEqual(events[0]["qr_url"], fake_session.qr_url)
        self.assertIs(events[0]["qr_is_image"], False)
        self.assertEqual(events[0]["session_id"], "bili_stream_key_42")
        self.assertGreaterEqual(events[0]["expires_in"], 175)

        self.assertEqual(events[1], {"event": "status", "provider": "bilibili", "status": "scanned"})

        self.assertEqual(events[2]["event"], "status")
        self.assertEqual(events[2]["provider"], "bilibili")
        self.assertEqual(events[2]["status"], "confirmed")
        self.assertIs(events[2]["ok"], True)
        self.assertEqual(events[2]["account_label"], "StreamBiliUser")

        for secret_val in ("TOP_SECRET_STREAM_SESSDATA", "TOP_SECRET_STREAM_JCT", "TOP_SECRET_STREAM_ACCESS", "TOP_SECRET_STREAM_REFRESH"):
            self.assertNotIn(secret_val, out + err)

        # Saved SecretStore cookies are immediately consumable by accounts.has_saved / copy_saved
        # and clear any prior logout block on bilibili.com
        accounts.set_preferences(blocked=["bilibili.com"])
        with patch.object(commands_wave2, "_auth_secret_store", return_value=mem_store):
            commands_wave2._save_bilibili_qr_result(confirmed_result)
        self.assertNotIn("bilibili.com", accounts.preferences().get("blocked", []))
        with patch.object(accounts, "_secret_store", return_value=mem_store):
            self.assertTrue(accounts.has_saved("bilibili"))
            dest = self.root / "bili_after_stream.txt"
            self.assertTrue(accounts.copy_saved("bilibili", dest))
            self.assertEqual(dest.stat().st_mode & 0o777, 0o600)
            self.assertIn("TOP_SECRET_STREAM_SESSDATA", dest.read_text(encoding="utf-8"))

        # Expired stream emits expired event and exits non-zero
        with patch.object(commands_wave2, "_auth_secret_store", return_value=mem_store), \
                patch.object(bilibili_auth, "request_bilibili_qr", return_value=fake_session), \
                patch.object(bilibili_auth, "poll_bilibili_qr", return_value=bilibili_auth.QrPollState(status="expired", message="Expired")), \
                patch.object(commands_wave2.time, "sleep", return_value=None):
            code, out, err = self.run_cli("auth", "bilibili", "--qr", "--qr-stream", "--json")
        self.assertEqual(code, 1)
        exp_events = [json.loads(line) for line in out.strip().splitlines() if line.strip()]
        self.assertEqual(exp_events[-1], {"event": "status", "provider": "bilibili", "status": "expired", "ok": False})

        # Error during start emits redacted error event and exits non-zero
        with patch.object(commands_wave2, "_auth_secret_store", return_value=mem_store), \
                patch.object(bilibili_auth, "request_bilibili_qr", side_effect=bilibili_auth.BiliAuthError("boom SESSDATA=LEAK_ME")):
            code, out, err = self.run_cli("auth", "bilibili", "--qr", "--qr-stream", "--json")
        self.assertEqual(code, 1)
        err_events = [json.loads(line) for line in out.strip().splitlines() if line.strip()]
        self.assertEqual(err_events[-1]["event"], "error")
        self.assertEqual(err_events[-1]["status"], "failed")
        self.assertIs(err_events[-1]["ok"], False)
        self.assertNotIn("LEAK_ME", out + err)

        # Invalid flag combinations rejected by argparse
        for bad_argv in (
            ["auth", "bilibili", "--qr-stream"],
            ["auth", "bilibili", "--qr", "--qr-stream", "--no-poll"],
            ["auth", "bilibili", "--qr", "--qr-stream", "--poll", "abc"],
        ):
            with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as ctx:
                cli.main(bad_argv)
            self.assertEqual(ctx.exception.code, 2)

    def test_pan_expired_session_surfaced_and_cleared_on_relogin(self):
        import linkget.commands_pan as commands_pan
        mem_key = secure_store.MemoryKeyProvider()
        mem_store = secure_store.SecretStore(commands_wave2.secure_store_root(), key_provider=mem_key)

        with patch.object(commands_pan, "_secret_store", return_value=mem_store), \
                patch.object(secure_store, "SecretStore", return_value=mem_store):
            commands_pan._save_provider_creds("baidu", {"bduss": "OLD_EXPIRED_BDUSS"})
            status_before = commands_wave2.collect_auth_status()
            self.assertTrue(status_before["platforms"]["baidu"]["ready"])
            self.assertEqual(status_before["platforms"]["baidu"]["state"], "saved")

            # Marking expired surfaces state="expired" and ready=False offline
            self.assertTrue(commands_pan._mark_provider_session_expired("baidu", "session expired or invalid"))
            status_expired = commands_wave2.collect_auth_status()
            self.assertFalse(status_expired["platforms"]["baidu"]["ready"])
            self.assertEqual(status_expired["platforms"]["baidu"]["state"], "expired")

            # Re-saving fresh credentials automatically clears expired marker
            commands_pan._save_provider_creds("baidu", {"bduss": "FRESH_BDUSS_VALUE"})
            status_fresh = commands_wave2.collect_auth_status()
            self.assertTrue(status_fresh["platforms"]["baidu"]["ready"])
            self.assertEqual(status_fresh["platforms"]["baidu"]["state"], "saved")

            # `--verify` marks expired when live check reports expired
            with patch.object(commands_wave2, "_verify_pan_provider_live", return_value=(True, "", False)):
                code, out, err = self.run_cli("auth", "status", "--verify", "--json")
            self.assertEqual(code, 0, out + err)
            verified = json.loads(out)
            self.assertFalse(verified["platforms"]["baidu"]["ready"])
            self.assertEqual(verified["platforms"]["baidu"]["state"], "expired")

    def _state(self, platform, **kwargs):
        item = commands_wave2.collect_auth_status(**kwargs)["platforms"][platform]
        return item["ready"], item["state"]

    def test_verify_downgrades_a_saved_guest_session_until_the_next_sign_in(self):
        name = commands_wave2.onboarding_guide.WEIXIN_YUANBAO_SECRET_NAME
        channels = commands_wave2.onboarding_guide.weixin_channels
        store = secure_store.SecretStore(commands_wave2.secure_store_root(), key_provider=secure_store.MemoryKeyProvider())
        with patch.object(secure_store, "SecretStore", return_value=store), \
                patch.object(channels, "check_yuanbao_account") as check:
            store.save_secret(name, b'{"hy_token": "guest"}')
            self.assertEqual(self._state("weixin"), (True, "saved"))
            check.assert_not_called()

            for answer, expected in (("unverified", (True, "saved")), ("guest", (False, "missing")),
                                     ("unverified", (False, "missing")), ("invalid", (False, "expired")),
                                     ("valid", (True, "saved")), ("guest", (False, "missing"))):
                with self.subTest(answer=answer):
                    check.return_value = answer
                    self.assertEqual(self._state("weixin", verify=True), expected)
                    self.assertEqual(self._state("weixin"), expected)
            self.assertFalse(commands_wave2.onboarding_guide.detect_environment(
                secret_store=store, env={}, pan_binary_path=self.root / "none")["accounts"]["weixin"]["ready"])

            store.save_secret(name, b'{"hy_token": "member"}')
            self.assertEqual(self._state("weixin"), (True, "saved"))

    def test_a_rejected_channels_download_marks_the_saved_session(self):
        name = commands_wave2.onboarding_guide.WEIXIN_YUANBAO_SECRET_NAME
        channels = commands_wave2.onboarding_guide.weixin_channels
        store = secure_store.SecretStore(commands_wave2.secure_store_root(), key_provider=secure_store.MemoryKeyProvider())
        store.save_secret(name, b'{"hy_token": "old"}')
        with patch.object(secure_store, "SecretStore", return_value=store), \
                patch.object(channels, "extract_channels_feed", side_effect=channels.ChannelsAuthRequiredError("no")), \
                patch.object(channels, "check_yuanbao_account", return_value="invalid"):
            with self.assertRaises(channels.ChannelsAuthRequiredError):
                cli._download_weixin_channels("https://weixin.qq.com/sph/abcd", self.root, None)
            self.assertEqual(self._state("weixin"), (False, "expired"))

    def test_verify_checks_cookie_sites_and_google_drive(self):
        cookies = accounts.path_for("bilibili.com")
        cookies.parent.mkdir(parents=True)
        cookies.write_text("# Netscape HTTP Cookie File\n.bilibili.com\tTRUE\t/\tTRUE\t4102444800\tSESSDATA\tx\n")
        store = secure_store.SecretStore(commands_wave2.secure_store_root(), key_provider=secure_store.MemoryKeyProvider())
        with patch.object(secure_store, "SecretStore", return_value=store), \
                patch.object(accounts, "check_session", return_value=accounts.Session("invalid", "Session rejected")):
            self.assertEqual(self._state("bilibili"), (True, "saved"))
            self._state("bilibili", verify=True)
            self.assertEqual(self._state("bilibili"), (False, "expired"))

    def test_verify_says_which_accounts_the_site_confirmed(self):
        cookies = accounts.path_for("bilibili.com")
        cookies.parent.mkdir(parents=True)
        cookies.write_text("# Netscape HTTP Cookie File\n.bilibili.com\tTRUE\t/\tTRUE\t4102444800\tSESSDATA\tx\n")
        with patch.object(accounts, "check_session") as check:
            item = commands_wave2.collect_auth_status()["platforms"]["bilibili"]
            self.assertNotIn("verified", item)
            for answer, verified, label in ((accounts.Session("valid", "Valid", "Reader"), True, "Reader"),
                                            (accounts.Session("unverified", "Network check failed"), False, None)):
                check.return_value = answer
                item = commands_wave2.collect_auth_status(verify=True)["platforms"]["bilibili"]
                self.assertEqual((item["ready"], item["verified"], item.get("account_label")), (True, verified, label))
            check.return_value = accounts.Session("invalid", "Session rejected")
            self.assertNotIn("verified", commands_wave2.collect_auth_status(verify=True)["platforms"]["bilibili"])

    def test_verify_asks_google_even_for_an_unexpired_token_and_saves_nothing(self):
        token = commands_wave2._gdrive_token_path()
        token.parent.mkdir(parents=True)
        token.write_text('{"access_token": "a", "refresh_token": "r", "expires_at": 4102444800}')
        client = self.root / "client.json"
        client.write_text(json.dumps({"installed": {
            "client_id": "cid", "client_secret": "cs", "token_uri": "https://oauth2.googleapis.com/token",
            "auth_uri": "https://accounts.google.com/o/oauth2/v2/auth", "redirect_uris": ["http://127.0.0.1"]}}))
        store = secure_store.SecretStore(commands_wave2.secure_store_root(), key_provider=secure_store.MemoryKeyProvider())
        saved = token.read_bytes()
        with patch.object(secure_store, "SecretStore", return_value=store), \
                patch.object(gdrive_backup, "refresh_access_token") as google:
            # A missing client file is a local problem, not a rejected sign-in.
            self.assertEqual(self._state("gdrive", verify=True), (True, "saved"))
            google.assert_not_called()
            accounts.set_preferences(gdrive_client_secret=str(client))
            for answer, expected in ((gdrive_backup.GDriveAuthError("offline"), (True, "saved")),
                                     (gdrive_backup.GDriveSignInRequired("revoked"), (False, "expired")),
                                     (None, (True, "saved"))):
                google.side_effect = answer
                self.assertEqual(self._state("gdrive", verify=True), expected)
                self.assertEqual(self._state("gdrive"), expected)
            self.assertEqual(google.call_count, 3)
        self.assertEqual(token.read_bytes(), saved)
        self.assertEqual(store.list_secrets(), [])

    def test_verify_checks_the_environment_session_a_download_would_use(self):
        channels = commands_wave2.onboarding_guide.weixin_channels
        with patch.dict("os.environ", {"LINKGET_YUANBAO_HY_TOKEN": "env-token"}), \
                patch.object(channels, "check_yuanbao_account", return_value="guest") as check:
            self.assertEqual(self._state("weixin"), (True, "saved"))
            self.assertEqual(self._state("weixin", verify=True), (False, "missing"))
            check.assert_called_once_with({"hy_token": "env-token"})

    def test_a_late_answer_about_an_earlier_session_is_ignored(self):
        path = self.root / "x.com.txt"
        path.write_text("old")
        earlier = path.stat().st_mtime_ns
        path.write_text("new")
        os.utime(path, ns=(earlier + 10, earlier + 10))
        accounts.record_check(path, earlier, "expired")
        self.assertIsNone(accounts.rejected_state(path))
        accounts.record_check(path, earlier + 10, "expired")
        accounts.record_check(path, earlier, None)
        self.assertEqual(accounts.rejected_state(path), "expired")

    def test_signing_in_or_out_during_a_check_wins(self):
        store = secure_store.SecretStore(commands_wave2.secure_store_root(), key_provider=secure_store.MemoryKeyProvider())
        name = commands_wave2.onboarding_guide.WEIXIN_YUANBAO_SECRET_NAME
        channels = commands_wave2.onboarding_guide.weixin_channels
        with patch.object(secure_store, "SecretStore", return_value=store):
            commands_pan._save_provider_creds("pan123", {"access_token": "new"})
            self.assertFalse(commands_pan._mark_provider_session_expired("pan123", "late", checked={"access_token": "old"}))
            self.assertEqual(self._state("pan123"), (True, "saved"))
            self.assertTrue(commands_pan._mark_provider_session_expired("pan123", "now", checked={"access_token": "new"}))
            self.assertEqual(self._state("pan123"), (False, "expired"))

            store.save_secret(name, b'{"hy_token": "member"}')
            def sign_out(_cookies):
                store.delete_secret(name)
                return "valid"
            with patch.object(channels, "check_yuanbao_account", side_effect=sign_out):
                self.assertEqual(self._state("weixin", verify=True), (False, "missing"))

            store.save_secret("weibo_cookies", b"x")
            commands_wave2.logout_auth_platform("weibo")
            self.assertEqual(self._state("weibo"), (False, "missing"))

    def test_setup_reports_the_copy_that_downloads_use(self):
        store = secure_store.SecretStore(commands_wave2.secure_store_root(), key_provider=secure_store.MemoryKeyProvider())
        plain = accounts.path_for("bilibili.com")
        plain.parent.mkdir(parents=True)
        plain.write_text("x")
        def ready():
            return commands_wave2.onboarding_guide.detect_environment(
                secret_store=store, env={}, pan_binary_path=self.root / "none")["accounts"]["bilibili"]["ready"]
        self.assertTrue(ready())
        secret = store.save_secret("bilibili.com", b"x")
        self.assertTrue(ready())
        accounts.record_check(secret, secret.stat().st_mtime_ns, "expired")
        self.assertFalse(ready())

    def test_a_denied_keychain_is_asked_once(self):
        store = secure_store.SecretStore(commands_wave2.secure_store_root(), key_provider=secure_store.MemoryKeyProvider())
        for name in ("pan_baidu", "pan_quark", "weixin_yuanbao_hy_token", "bilibili.com"):
            store.save_secret(name, b"{}")

        class Denied:
            calls = 0

            def get_or_create_key(self):
                self.calls += 1
                raise secure_store.KeychainError("denied")

        denied = Denied()
        locked = secure_store.SecretStore(commands_wave2.secure_store_root(), key_provider=denied)
        with patch.object(secure_store, "SecretStore", return_value=locked):
            commands_wave2.collect_auth_status(verify=True)
        self.assertEqual(denied.calls, 1)

    def _site_login(self, answers, ticks=20):
        class Session:
            browser, cdp_port, closed = "chrome", 9222, False

            def is_running(self):
                nonlocal ticks
                ticks -= 1
                return ticks > 0

            def close(self):
                self.closed = True

        visits = iter(range(100))
        def read(port, domains, timeout):
            return [isolated_browser.BrowserCookie("SUB", f"v{next(visits)}", ".weibo.com")]

        session = Session()
        with patch.object(isolated_browser, "launch_login_window", return_value=session) as launch, \
                patch.object(isolated_browser, "read_cookies_from_cdp_port", side_effect=read), \
                patch.object(isolated_browser, "has_open_page", return_value=None), \
                patch.object(isolated_browser.wait_for_account, "__kwdefaults__",
                             {**isolated_browser.wait_for_account.__kwdefaults__, "sleep": lambda _s: None}), \
                patch.object(accounts, "check_session", side_effect=[accounts.Session(a, "") for a in answers]):
            code, out, err = self.run_cli("auth", "weibo", "--browser-login", "--json")
        launch.assert_called_once_with(commands_wave2.LOGIN_URLS["weibo.com"], browser="auto")
        self.assertTrue(session.closed, err)
        return code, json.loads(out)

    def test_browser_login_reports_a_visitor_cookie_as_not_signed_in(self):
        code, payload = self._site_login(["invalid", "invalid", "unverified"], ticks=4)
        self.assertEqual((code, payload["ok"], payload["saved"]), (1, False, False))
        self.assertEqual(payload["account_state"], "unverified")
        self.assertFalse(accounts.path_for("weibo.com").exists())

    def test_browser_login_replaces_an_encrypted_session_and_unblocks_the_site(self):
        store = secure_store.SecretStore(commands_wave2.secure_store_root(), key_provider=secure_store.MemoryKeyProvider())
        for name in ("weibo.com", "weibo"):
            store.save_secret(name, b"old")
        accounts.set_preferences(blocked=["weibo.com", "x.com"])
        with patch.object(secure_store, "SecretStore", return_value=store):
            code, _ = self._site_login(["valid"])
            self.assertEqual(self._state("weibo"), (True, "saved"))
        self.assertEqual(code, 0)
        self.assertEqual(store.list_secrets(), ["weibo.com"])
        self.assertIn(b"v0", store.load_secret("weibo.com"))
        self.assertEqual(accounts.preferences()["blocked"], ["x.com"])

    def test_browser_login_saves_once_the_site_confirms_the_account(self):
        code, payload = self._site_login(["invalid", "valid"])
        self.assertEqual((code, payload["ok"], payload["saved"]), (0, True, True))
        self.assertIn("v1", accounts.path_for("weibo.com").read_text())


if __name__ == "__main__":
    unittest.main()
