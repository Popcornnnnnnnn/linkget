"""Wave 1 + Wave 3 integration tests: CLI flags, config defaults, inspect, sniff, engines, and MCP."""
import contextlib
import io
import json
from pathlib import Path
from subprocess import CompletedProcess
import tempfile
import types
import unittest
from unittest.mock import patch

from media_stub import uninspected

from linkget import (
    accounts,
    article_archive,
    batch,
    cli,
    engines,
    inspect_url,
    links,
    mcp_server,
    media_extras,
    naming,
    quality,
    sniffer,
)
from linkget.media import DownloadResult


class Wave1IntegrationTests(unittest.TestCase):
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

    def test_cli_validation_and_focused_help(self):
        # Focused help exits cleanly
        for argv in (["help", "sniff"], ["sniff", "--help"], ["config", "--help"]):
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                self.assertEqual(cli.main(argv), 0)
            self.assertTrue(out.getvalue().strip())

        # Invalid option combinations fail with argparse exit code 2
        invalid_cases = [
            ["https://www.youtube.com/watch?v=dQw4w9WgXcQ", "--clip-accurate"],
            ["https://www.youtube.com/watch?v=dQw4w9WgXcQ", "--gif-max-size", "2MB"],
            ["https://www.youtube.com/watch?v=dQw4w9WgXcQ", "--gif-original"],
            ["https://www.youtube.com/watch?v=dQw4w9WgXcQ", "--no-dynamic"],
            ["https://www.youtube.com/watch?v=dQw4w9WgXcQ", "--connections", "0"],
            ["https://www.youtube.com/watch?v=dQw4w9WgXcQ", "--connections", "99"],
            ["https://www.youtube.com/watch?v=dQw4w9WgXcQ", "--fragment-threads", "0"],
            ["https://www.youtube.com/watch?v=dQw4w9WgXcQ", "--codec", "mpeg2"],
            ["https://www.youtube.com/watch?v=dQw4w9WgXcQ", "--items", "5-2"],
            ["https://www.youtube.com/watch?v=dQw4w9WgXcQ", "--filename-template", "-bad"],
            ["config", "--quality", "1080p"],
            ["config", "--gif"],
            ["config", "--items", "1"],
            ["config", "--sniff"],
        ]
        for argv in invalid_cases:
            with self.subTest(argv=argv), contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as ctx:
                cli.main(argv)
            self.assertEqual(ctx.exception.code, 2)

    def test_config_persists_new_defaults_and_remains_readonly_on_query(self):
        # Read-only query writes nothing
        code, out, err = self.run_cli("config", "--json")
        self.assertEqual(code, 0, err)
        self.assertFalse((self.root / "settings" / "preferences.json").exists())
        cfg0 = json.loads(out)
        self.assertFalse(cfg0["changed"])
        self.assertEqual(cfg0["subfolder"], "none")
        self.assertIsNone(cfg0["filename_template"])
        self.assertIsNone(cfg0["codec"])
        self.assertIsNone(cfg0["connections"])
        self.assertIsNone(cfg0["fragment_threads"])
        self.assertFalse(cfg0["embed_cover"])
        self.assertFalse(cfg0["save_subs"])
        self.assertFalse(cfg0["embed_subs"])

        # Save all 8 new defaults
        code, out, err = self.run_cli(
            "config",
            "--subfolder", "site-author",
            "--filename-template", "author_title",
            "--codec", "hevc",
            "--connections", "6",
            "--fragment-threads", "12",
            "--embed-cover",
            "--save-subs",
            "--embed-subs",
            "--json",
        )
        self.assertEqual(code, 0, err)
        cfg1 = json.loads(out)
        self.assertTrue(cfg1["changed"])
        self.assertEqual(cfg1["subfolder"], "site-author")
        self.assertEqual(cfg1["filename_template"], "author_title")
        self.assertEqual(cfg1["codec"], "h265")
        self.assertEqual(cfg1["connections"], 6)
        self.assertEqual(cfg1["fragment_threads"], 12)
        self.assertTrue(cfg1["embed_cover"])
        self.assertTrue(cfg1["save_subs"])
        self.assertTrue(cfg1["embed_subs"])

        # Toggle booleans back off
        code, out, err = self.run_cli("config", "--no-embed-cover", "--no-save-subs", "--no-embed-subs", "--json")
        self.assertEqual(code, 0, err)
        cfg2 = json.loads(out)
        self.assertFalse(cfg2["embed_cover"])
        self.assertFalse(cfg2["save_subs"])
        self.assertFalse(cfg2["embed_subs"])
        # Previously saved non-boolean defaults remain intact
        self.assertEqual(cfg2["subfolder"], "site-author")
        self.assertEqual(cfg2["codec"], "h265")

    def test_weixin_channels_routing_sites_and_inspect(self):
        share_url = "https://weixin.qq.com/sph/AbCdEf12"
        feed_url = "https://channels.weixin.qq.com/web/pages/feed?oid=12345&nid=nonce99"

        self.assertEqual(links.canonical_post(share_url), share_url)
        self.assertEqual(engines.route(share_url), ("WeChat Channels", "weixin_channels", "channels.weixin.qq.com"))
        self.assertEqual(engines.route(feed_url), ("WeChat Channels", "weixin_channels", "channels.weixin.qq.com"))

        # Must NOT be misclassified as web_article, while mp.weixin.qq.com stays wechat_article
        self.assertIsNone(article_archive.classify_article_target(share_url))
        self.assertIsNone(article_archive.classify_article_target(feed_url))
        mp_target = article_archive.classify_article_target("https://mp.weixin.qq.com/s/AbCdEf123456")
        self.assertIsNotNone(mp_target)
        self.assertEqual(mp_target["kind"], "wechat_article")

        # sites --json lists WeChat Channels
        code, out, err = self.run_cli("sites", "--json")
        self.assertEqual(code, 0, err)
        sites_data = json.loads(out)
        names = {row["name"] for row in sites_data["sites"]}
        self.assertIn("WeChat Channels", names)

        # inspect --no-network --json recognizes WeChat Channels
        code, out, err = self.run_cli("inspect", share_url, "--no-network", "--json")
        self.assertEqual(code, 0, err)
        inspected = json.loads(out)
        self.assertTrue(inspected["ok"])
        self.assertEqual(inspected["site"], "WeChat Channels")
        self.assertEqual(inspected["engine"], "weixin_channels")
        self.assertEqual(inspected["domain"], "channels.weixin.qq.com")
        self.assertEqual(inspected["tools_required"], [])

    def test_inspect_json_includes_normalized_formats_table(self):
        fake_info = {
            "title": "Demo 4K HDR",
            "uploader": "Creator",
            "duration": 120,
            "width": 3840,
            "height": 2160,
            "vcodec": "av01.0.08M.08",
            "acodec": "mp4a.40.2",
            "formats": [
                {
                    "format_id": "137",
                    "ext": "mp4",
                    "width": 1920,
                    "height": 1080,
                    "fps": 30,
                    "vcodec": "avc1.640028",
                    "acodec": "none",
                    "filesize": 40_000_000,
                },
                {
                    "format_id": "313",
                    "ext": "webm",
                    "width": 3840,
                    "height": 2160,
                    "fps": 60,
                    "vcodec": "vp09.02.51.10.01.09.16.09.00",
                    "acodec": "none",
                    "dynamic_range": "HDR10",
                    "filesize": 120_000_000,
                },
                {
                    "format_id": "140",
                    "ext": "m4a",
                    "vcodec": "none",
                    "acodec": "mp4a.40.2",
                    "abr": 128,
                    "filesize": 2_000_000,
                },
            ],
        }
        with patch.object(cli, "find_tool", return_value="/usr/bin/fake"), \
                patch.object(inspect_url, "run_process", return_value=CompletedProcess([], 0, json.dumps(fake_info) + "\n", "")):
            code, out, err = self.run_cli("inspect", "https://www.youtube.com/watch?v=dQw4w9WgXcQ", "--json")
        self.assertEqual(code, 0, err)
        data = json.loads(out)
        self.assertTrue(data["ok"])
        self.assertEqual(data["probe_status"], "probed_metadata")
        self.assertIn("formats", data)
        self.assertEqual(data["formats"], data["metadata"]["formats"])
        by_id = {row["format_id"]: row for row in data["formats"]}
        self.assertEqual(set(by_id), {"137", "313", "140"})
        self.assertEqual(by_id["137"]["vcodec"], "h264")
        self.assertFalse(by_id["137"]["is_hdr"])
        self.assertEqual(by_id["313"]["vcodec"], "vp9")
        self.assertTrue(by_id["313"]["is_hdr"])
        self.assertTrue(by_id["140"]["is_audio_only"])

    def test_sniff_subcommand_json_and_no_dynamic_and_errors(self):
        fake_result = sniffer.SniffResult(
            page_url="https://example.com/watch",
            media=[
                sniffer.SniffedMedia(
                    url="https://cdn.example.com/stream/master.m3u8",
                    kind="hls",
                    ext="m3u8",
                    resolution="1920x1080",
                    codec="avc1",
                    headers={"Referer": "https://example.com/watch"},
                    source="static",
                )
            ],
            drm_detected=False,
        )
        with patch.object(sniffer, "sniff_page", return_value=fake_result) as mock_sniff:
            code, out, err = self.run_cli("sniff", "https://example.com/watch", "--no-dynamic", "--json")
        self.assertEqual(code, 0, err)
        self.assertEqual(err, "")
        mock_sniff.assert_called_once_with("https://example.com/watch", allow_dynamic=False)
        payload = json.loads(out)
        self.assertEqual(payload["schema_version"], 1)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["command"], "sniff")
        self.assertEqual(payload["page_url"], "https://example.com/watch")
        self.assertEqual(len(payload["media"]), 1)
        self.assertEqual(payload["media"][0]["kind"], "hls")

        # SSRF / private IP rejection surfaces structured error
        with patch.object(sniffer, "sniff_page", side_effect=ValueError("Blocked non-public address")):
            code, out, err = self.run_cli("sniff", "http://127.0.0.1/secret", "--json")
        self.assertEqual(code, 1)
        err_payload = json.loads(out)
        self.assertEqual(err_payload["schema_version"], 1)
        self.assertFalse(err_payload["ok"])
        self.assertEqual(err_payload["command"], "sniff")
        self.assertIn("Blocked", err_payload["error"]["message"])

    def test_engines_command_for_defaults_and_new_options(self):
        tools = {"yt-dlp": "/bin/yt-dlp", "ffmpeg": "/bin/ffmpeg", "deno": "/bin/deno"}

        # Backward compatibility: omitted flags produce exact existing argv
        default_args = types.SimpleNamespace(browser="none", profile=None)
        default_cmd = engines.command_for(
            default_args,
            "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
            "yt-dlp",
            "youtube.com",
            self.root,
            tools,
        )
        self.assertIn(engines.MP4_FORMAT, default_cmd)
        self.assertIn("-S", default_cmd)
        self.assertNotIn("--concurrent-fragments", default_cmd)
        self.assertNotIn("--write-thumbnail", default_cmd)
        self.assertNotIn("--write-subs", default_cmd)

        # Custom quality, codec, no-hdr, fragment-threads, cover, subs, accurate clip
        custom_args = types.SimpleNamespace(
            browser="none",
            profile=None,
            quality="1080p",
            codec="h264",
            no_hdr=True,
            fragment_threads=6,
            save_cover=True,
            embed_cover=False,
            save_subs=True,
            embed_subs=False,
            sub_langs="zh,en",
            clip="0:05-0:20",
            clip_accurate=True,
        )
        custom_cmd = engines.command_for(
            custom_args,
            "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
            "yt-dlp",
            "youtube.com",
            self.root,
            tools,
        )
        expected_selector = quality.build_ytdlp_format_selector(
            quality.QualityPreference(quality="1080p", codec="h264", allow_hdr=False)
        )
        self.assertEqual(custom_cmd[custom_cmd.index("-f") + 1], expected_selector)
        self.assertIn("--concurrent-fragments", custom_cmd)
        self.assertEqual(custom_cmd[custom_cmd.index("--concurrent-fragments") + 1], "6")
        self.assertIn("--write-thumbnail", custom_cmd)
        self.assertIn("--write-subs", custom_cmd)
        self.assertEqual(custom_cmd[custom_cmd.index("--sub-langs") + 1], "zh,en")
        # clip_accurate skips yt-dlp keyframe --download-sections
        self.assertNotIn("--download-sections", custom_cmd)

    def test_prepare_bilibili_no_pcdn_ranks_official_cdn_first(self):
        info = {
            "id": "BV1xx",
            "formats": [
                {
                    "format_id": "80",
                    "height": 1080,
                    "url": "https://1-2-3-4.mcdn.bilivideo.cn:4480/v1/resource/video.m4s",
                    "backup_urls": [
                        "https://upos-sz-mirrorcos.bilivideo.com/upgcxcode/video.m4s",
                    ],
                }
            ],
            "requested_formats": [
                {
                    "format_id": "80",
                    "url": "https://xy123.pcdn.bilivideo.com/video.m4s",
                    "backup_urls": [
                        "https://upos-sz-mirrorali.bilivideo.com/video.m4s",
                    ],
                }
            ],
        }
        info_path = self.root / "bili-info.json"
        log = io.StringIO()
        cmd = ["/bin/yt-dlp", "-f", engines.MP4_FORMAT, "https://www.bilibili.com/video/BV1xx"]
        with patch.object(engines, "run_process", return_value=CompletedProcess([], 0, json.dumps(info) + "\n", "")):
            prepared = engines.prepare_bilibili(cmd, info_path, log, no_pcdn=True)
        self.assertIn("--load-info-json", prepared)
        saved = json.loads(info_path.read_text())
        self.assertIn("upos-sz-mirrorcos.bilivideo.com", saved["formats"][0]["url"])
        self.assertIn("upos-sz-mirrorali.bilivideo.com", saved["requested_formats"][0]["url"])

    def test_download_items_subfolder_and_filename_template_end_to_end(self):
        out_dir = self.root / "out"

        def fake_douyin(url, media_dir, cookies, **kwargs):
            for idx in (1, 2, 3):
                (media_dir / f"img_{idx}.jpg").write_bytes(f"photo-{idx}".encode())
            return DownloadResult(
                expected_count=3,
                metadata={"title": "Spring Trip", "author": "Alice"},
            )

        with patch.object(cli, "download_douyin", side_effect=fake_douyin), \
                patch.object(cli, "inspect_files", side_effect=uninspected):
            code, out, err = self.run_cli(
                "https://www.douyin.com/note/123456",
                "--browser", "none",
                "--folder", str(out_dir),
                "--items", "1,3",
                "--subfolder", "site-author",
                "--filename-template", "author_title",
                "--json",
            )
        self.assertEqual(code, 0, out + err)
        payload = json.loads(out)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["saved_count"], 2)
        expected_dir = out_dir / "Douyin" / "Alice"
        self.assertTrue(expected_dir.is_dir())
        saved_names = sorted(p.name for p in expected_dir.iterdir() if p.is_file())
        self.assertEqual(saved_names, ["Alice_Spring Trip_01.jpg", "Alice_Spring Trip_02.jpg"])
        self.assertEqual((expected_dir / "Alice_Spring Trip_01.jpg").read_bytes(), b"photo-1")
        self.assertEqual((expected_dir / "Alice_Spring Trip_02.jpg").read_bytes(), b"photo-3")

    def test_download_clip_accurate_dispatches_quality_run_ffmpeg_clip(self):
        out_dir = self.root / "clip-out"

        def fake_douyin(url, media_dir, cookies, **kwargs):
            (media_dir / "clip.mp4").write_bytes(b"source-video-bytes")
            return DownloadResult(expected_count=1, metadata={"title": "Clip Demo"})

        def fake_clip(ffmpeg_bin, input_path, output_path, start_s, end_s, accurate=False, **kwargs):
            self.assertTrue(accurate)
            self.assertEqual(start_s, 1.0)
            self.assertEqual(end_s, 3.0)
            Path(output_path).write_bytes(b"accurate-clipped-bytes")
            return quality.ClipResult(
                output_path=Path(output_path),
                duration_seconds=2.0,
                filesize_bytes=22,
                accurate=True,
                command=("ffmpeg",),
            )

        with patch.object(cli, "download_douyin", side_effect=fake_douyin), \
                patch.object(cli, "find_tool", side_effect=lambda name: f"/bin/{name}"), \
                patch.object(cli.quality_mod, "run_ffmpeg_clip", side_effect=fake_clip) as mock_clip, \
                patch.object(cli, "inspect_files", side_effect=uninspected):
            code, out, err = self.run_cli(
                "https://www.douyin.com/video/123456",
                "--browser", "none",
                "--folder", str(out_dir),
                "--clip", "0:01-0:03",
                "--clip-accurate",
                "--json",
            )
        self.assertEqual(code, 0, out + err)
        mock_clip.assert_called_once()
        self.assertEqual((out_dir / "clip.mp4").read_bytes(), b"accurate-clipped-bytes")

    def test_download_gif_and_sniff_hooks(self):
        gif_dir = self.root / "gif-out"

        def fake_douyin(url, media_dir, cookies, **kwargs):
            (media_dir / "loop.mp4").write_bytes(b"mp4-bytes")
            return DownloadResult(expected_count=1, metadata={"title": "Loop"})

        def fake_gif(video_path, output_path, max_bytes=1000000, original_quality=False, ffmpeg_bin=None):
            self.assertEqual(max_bytes, 2 * 1024 * 1024)
            self.assertFalse(original_quality)
            Path(output_path).write_bytes(b"GIF89a-mock")
            return media_extras.GifResult(
                path=Path(output_path),
                size_bytes=11,
                width=320,
                fps=12,
                colors=128,
                under_limit=True,
            )

        with patch.object(cli, "download_douyin", side_effect=fake_douyin), \
                patch.object(cli, "find_tool", side_effect=lambda name: f"/bin/{name}"), \
                patch.object(cli.media_extras, "convert_video_to_gif", side_effect=fake_gif) as mock_gif, \
                patch.object(cli, "inspect_files", side_effect=uninspected):
            code, out, err = self.run_cli(
                "https://www.douyin.com/video/987654",
                "--browser", "none",
                "--folder", str(gif_dir),
                "--gif",
                "--gif-max-size", "2MB",
                "--json",
            )
        self.assertEqual(code, 0, out + err)
        mock_gif.assert_called_once()
        self.assertTrue((gif_dir / "loop.gif").is_file())

        # --sniff download flow
        sniff_dir = self.root / "sniff-out"
        fake_sniff = sniffer.SniffResult(
            page_url="https://example.com/player",
            media=[
                sniffer.SniffedMedia(
                    url="https://cdn.example.com/video.mp4",
                    kind="video",
                    ext="mp4",
                    headers={"Referer": "https://example.com/player"},
                )
            ],
        )

        def fake_fastdl(url, dest, **kwargs):
            Path(dest).write_bytes(b"sniffed-mp4-bytes")
            return None

        with patch.object(cli.sniffer, "sniff_page", return_value=fake_sniff), \
                patch.object(cli.fastdl, "download_file", side_effect=fake_fastdl) as mock_dl, \
                patch.object(cli, "inspect_files", side_effect=uninspected):
            code, out, err = self.run_cli(
                "https://example.com/player",
                "--sniff",
                "--no-dynamic",
                "--connections", "4",
                "--folder", str(sniff_dir),
                "--json",
            )
        self.assertEqual(code, 0, out + err)
        self.assertEqual(mock_dl.call_args.kwargs["connections"], 4)
        self.assertTrue(any(p.suffix == ".mp4" for p in sniff_dir.iterdir()))

    def test_mcp_sniff_media_and_extended_download_media_schema_and_dispatch(self):
        tools_res = mcp_server.handle_request({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
        tools_by_name = {tool["name"]: tool for tool in tools_res["result"]["tools"]}
        self.assertIn("sniff_media", tools_by_name)
        self.assertEqual(tools_by_name["sniff_media"]["inputSchema"]["required"], ["url"])
        self.assertIn("allow_dynamic", tools_by_name["sniff_media"]["inputSchema"]["properties"])

        dl_props = tools_by_name["download_media"]["inputSchema"]["properties"]
        for expected_prop in (
            "quality", "codec", "allow_hdr", "clip_accurate",
            "save_cover", "embed_cover", "save_subs", "embed_subs",
            "gif", "items", "subfolder", "filename_template",
            "connections", "fragment_threads",
        ):
            self.assertIn(expected_prop, dl_props)

        # sniff_media dispatch
        with patch.object(mcp_server, "_run_cli_json", return_value={"ok": True, "command": "sniff", "media": []}) as mock_run:
            res = mcp_server.handle_request({
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {"name": "sniff_media", "arguments": {"url": "https://example.com/watch", "allow_dynamic": False}},
            })
            self.assertFalse(res["result"]["isError"])
            self.assertEqual(
                mock_run.call_args.args[0],
                ["sniff", "https://example.com/watch", "--non-interactive", "--json", "--no-dynamic"],
            )
            self.assertEqual(mock_run.call_args.kwargs.get("command"), "sniff")

        # download_media dispatch with all new optional parameters
        with patch.object(mcp_server, "_run_cli_json", return_value={"ok": True, "command": "download"}) as mock_run:
            res = mcp_server.handle_request({
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": {
                    "name": "download_media",
                    "arguments": {
                        "url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
                        "folder": str(self.root / "dl"),
                        "quality": "1080p",
                        "codec": "h264",
                        "allow_hdr": False,
                        "clip": "0:05-0:15",
                        "clip_accurate": True,
                        "save_cover": True,
                        "embed_cover": True,
                        "save_subs": True,
                        "embed_subs": False,
                        "gif": True,
                        "items": "1,3-5",
                        "subfolder": "site-author",
                        "filename_template": "author_title",
                        "connections": 6,
                        "fragment_threads": 10,
                    },
                },
            })
            self.assertFalse(res["result"]["isError"])
            argv = mock_run.call_args.args[0]
            for expected_flag in (
                "--quality=1080p",
                "--codec=h264",
                "--no-hdr",
                "--clip=0:05-0:15",
                "--clip-accurate",
                "--save-cover",
                "--embed-cover",
                "--save-subs",
                "--no-embed-subs",
                "--gif",
                "--items=1,3-5",
                "--subfolder=site-author",
                "--filename-template=author_title",
                "--connections=6",
                "--fragment-threads=10",
            ):
                self.assertIn(expected_flag, argv)

        # Validation rejects invalid MCP arguments with -32602
        bad_calls = [
            ("sniff_media", {"url": "ftp://example.com/video"}),
            ("download_media", {"url": "https://example.com/v", "folder": str(self.root), "clip_accurate": True}),
            ("download_media", {"url": "https://example.com/v", "folder": str(self.root), "codec": "bad"}),
            ("download_media", {"url": "https://example.com/v", "folder": str(self.root), "subfolder": "invalid"}),
            ("download_media", {"url": "https://example.com/v", "folder": str(self.root), "items": "0"}),
            ("download_media", {"url": "https://example.com/v", "folder": str(self.root), "connections": 0}),
            ("download_media", {"url": "https://example.com/v", "folder": str(self.root), "fragment_threads": True}),
        ]
        for tool_name, tool_args in bad_calls:
            with self.subTest(tool=tool_name, args=tool_args), self.assertRaises(mcp_server._RPCError) as err:
                mcp_server._call_tool(tool_name, tool_args)
            self.assertEqual(err.exception.code, -32602)

    def test_embed_subs_normalizes_vtt_and_ttml_to_srt_and_accepts_avif_cover(self):
        out_dir = self.root / "yt-subs-cover-out"
        embedded_tracks_seen = []
        embedded_covers_seen = []
        saved_covers_seen = []

        def fake_prepare(command, info_path, log, domain):
            info_path.write_text(json.dumps({
                "id": "dQw4w9WgXcQ",
                "title": "Subtitled Demo",
                "language": "en",
                "duration": 10,
                "width": 1280,
                "height": 720,
                "vcodec": "avc1.640028",
                "acodec": "mp4a.40.2",
            }))
            return command

        def fake_run_process(command, **kwargs):
            out_template = Path(command[command.index("-o") + 1])
            media_dir = out_template.parent
            stem = "youtube_dQw4w9WgXcQ"
            (media_dir / f"{stem}.mp4").write_bytes(b"video-bytes")
            (media_dir / f"{stem}.avif").write_bytes(b"\x00\x00\x00\x1cftypavif")
            (media_dir / f"{stem}.en.vtt").write_text(
                "WEBVTT\n\n00:00:01.000 --> 00:00:03.000\n<b>Hello VTT</b>\n",
                encoding="utf-8",
            )
            (media_dir / f"{stem}.zh-Hans.ttml").write_text(
                '<?xml version="1.0" encoding="utf-8"?>'
                '<tt xmlns="http://www.w3.org/ns/ttml"><body><div>'
                '<p begin="00:00:01.000" end="00:00:03.500">你好字幕</p>'
                '</div></body></tt>',
                encoding="utf-8",
            )
            return CompletedProcess(command, 0, "", "")

        def fake_embed_subs(video_path, srt_tracks, ffmpeg_bin=None):
            for entry in srt_tracks:
                srt_path, lang, _ = entry
                self.assertEqual(Path(srt_path).suffix, ".srt")
                self.assertTrue(Path(srt_path).is_file())
                text = Path(srt_path).read_text(encoding="utf-8")
                self.assertNotIn("WEBVTT", text)
                self.assertNotIn("<tt", text)
                self.assertIn("-->", text)
                embedded_tracks_seen.append((lang, text))
            return Path(video_path)

        def fake_embed_cover(video_path, cover_path, ffmpeg_bin=None):
            embedded_covers_seen.append(Path(cover_path).name)
            return Path(video_path)

        def fake_save_cover(cover_path, video_path, overwrite=False):
            saved_covers_seen.append((Path(cover_path).name, Path(video_path).name))
            target = Path(video_path).with_suffix(".avif")
            target.write_bytes(Path(cover_path).read_bytes())
            return target

        with patch.object(cli, "find_tool", side_effect=lambda name: f"/bin/{name}"), \
                patch.object(cli, "prepare_video", side_effect=fake_prepare), \
                patch.object(cli, "run_process", side_effect=fake_run_process), \
                patch.object(cli.media_extras, "embed_subtitles_into_video", side_effect=fake_embed_subs), \
                patch.object(cli.media_extras, "embed_cover_into_video", side_effect=fake_embed_cover), \
                patch.object(cli.media_extras, "save_cover_image", side_effect=fake_save_cover), \
                patch.object(cli, "inspect_files", side_effect=uninspected):
            code, out, err = self.run_cli(
                "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
                "--browser", "none",
                "--folder", str(out_dir),
                "--save-cover",
                "--embed-cover",
                "--embed-subs",
                "--sub-langs", "zh,en",
                "--json",
            )
        self.assertEqual(code, 0, out + err)
        self.assertEqual({lang for lang, _ in embedded_tracks_seen}, {"zh-Hans", "en"})
        texts = dict(embedded_tracks_seen)
        self.assertIn("Hello VTT", texts["en"])
        self.assertIn("你好字幕", texts["zh-Hans"])
        self.assertEqual(embedded_covers_seen, ["youtube_dQw4w9WgXcQ.avif"])
        self.assertEqual(saved_covers_seen, [("youtube_dQw4w9WgXcQ.avif", "youtube_dQw4w9WgXcQ.mp4")])


if __name__ == "__main__":
    unittest.main()
