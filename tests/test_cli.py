"""Behavior checks run only against temporary files; Photos is never invoked."""
import contextlib
import io
import json
import os
import sys
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch
from media_stub import uninspected

from linkget import accounts, cli, output, progress


class CommandTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        directory = patch.object(accounts, "directory", return_value=Path(temporary.name) / "sessions")
        directory.start()
        self.addCleanup(directory.stop)
        probe = patch.object(cli, "inspect_files", side_effect=uninspected)
        probe.start()
        self.addCleanup(probe.stop)

    def test_sites_aligns_mixed_width_labels_and_stacks_on_narrow_terminals(self):
        entries = (("哔哩哔哩", "Site description"), ("Bilibili", "Site description"))
        with patch.object(cli, "SUPPORTED_SITES", entries):
            wide = io.StringIO()
            with patch.dict(os.environ, {"COLUMNS": "100"}), contextlib.redirect_stdout(wide):
                self.assertEqual(cli.main(["sites"]), 0)
            first, second = wide.getvalue().splitlines()[:2]
            self.assertEqual(first, second.replace("Bilibili", "哔哩哔哩"))

            narrow = io.StringIO()
            with patch.dict(os.environ, {"COLUMNS": "40"}), contextlib.redirect_stdout(narrow):
                self.assertEqual(cli.main(["sites"]), 0)
            self.assertIn("  哔哩哔哩\n    Site description", narrow.getvalue())
            self.assertTrue(all(output.cell_width(line) <= 40 for line in narrow.getvalue().splitlines()))

    def test_douyin_connector_data_reaches_downloader_without_browser_access(self):
        from linkget.media import DownloadResult
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            page = root / 'page.json'
            item = {'aweme_id': '123', 'images': [{'url_list': ['https://cdn.example/still.jpg'],
                                                 'live_photo_type': 0}]}
            page.write_text(json.dumps(item))
            def download(url, output, *, browser_item):
                self.assertEqual(browser_item, item)
                (output / 'still.jpg').write_bytes(b'image')
                return DownloadResult(expected_count=1, metadata={'motion_metadata_complete': True})
            with patch.object(cli, 'download_douyin', side_effect=download) as downloader, \
                    patch.object(cli, 'read_douyin_browser') as browser, \
                    patch.object(cli, 'prepare_session') as session, \
                    contextlib.redirect_stdout(io.StringIO()):
                code = cli.main(['https://www.douyin.com/note/123', '--folder', str(root/'output'),
                                 '--browser', 'none', '--page-data', str(page)])
            self.assertEqual(code, 0)
            self.assertTrue((root/'output/still.jpg').exists())
            downloader.assert_called_once()
            browser.assert_not_called()
            session.assert_not_called()

    def test_douyin_photos_requires_complete_motion_even_without_pairing_flag(self):
        with patch.object(cli.sys, 'platform', 'darwin'), \
                patch.object(cli, 'download_douyin', side_effect=cli.DouyinMediaUnavailable('motion unknown')) as download, \
                patch.object(cli, 'import_photos') as importer, \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            code = cli.main(['https://www.douyin.com/note/123', '--photos', '--browser', 'none'])
        self.assertEqual(code, 1)
        self.assertIs(download.call_args.kwargs['require_motion'], True)
        importer.assert_not_called()

    def test_douyin_page_data_wrong_post_stops_before_transfer(self):
        with tempfile.TemporaryDirectory() as directory:
            page = Path(directory)/'page.json'
            page.write_text(json.dumps({'aweme_id': '456', 'video': {'play_addr': {'url_list': ['https://cdn.example/video.mp4']}}}))
            with patch.object(cli, 'download_douyin') as download, \
                    patch.object(cli, 'import_photos') as importer, \
                    contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                code = cli.main(['https://www.douyin.com/note/123', '--folder', str(Path(directory)/'out'),
                                 '--browser', 'none', '--page-data', str(page)])
            self.assertEqual(code, 1)
            download.assert_not_called()
            importer.assert_not_called()

    def test_photo_mode_saves_stills_from_a_mixed_post_and_keeps_auto_mixed(self):
        from linkget.media import DownloadResult

        def download(url, folder, cookies):
            (folder / "still.jpg").write_bytes(b"still")
            (folder / "motion.mp4").write_bytes(b"motion")
            return DownloadResult(expected_count=2, live_pairs=[("still.jpg", "motion.mp4")])

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            url = "https://www.douyin.com/note/123"
            with (
                patch.object(cli, "download_douyin", side_effect=download),
                patch.object(tempfile, "tempdir", str(root)),
                contextlib.redirect_stdout(io.StringIO()),
            ):
                for mode, expected in (("photo", ["still.jpg"]), ("auto", ["motion.mp4", "still.jpg"])):
                    destination = root / mode
                    self.assertEqual(cli.main([url, "--as", mode, "--folder", str(destination), "--browser", "none"]), 0)
                    self.assertEqual(sorted(item.name for item in destination.iterdir()), expected)

    def test_public_save_type_inspection_selects_the_requested_route(self):
        cases = (
            ("https://vimeo.com/1084537", "photo", False, None),
            ("https://example.com/clip", "video", True, "yt-dlp"),
            ("https://example.com/article", "article", True, "web_article"),
        )
        for url, mode, ok, engine in cases:
            with self.subTest(mode=mode), contextlib.redirect_stdout(io.StringIO()) as out:
                self.assertEqual(cli.main(["inspect", url, "--as", mode, "--no-network", "--json"]), 0 if ok else 1)
                result = json.loads(out.getvalue())
                self.assertEqual(result["ok"], ok)
                self.assertEqual(result.get("engine"), engine)

    def test_page_data_rejects_batch_and_implicit_browser(self):
        for args in (['https://www.douyin.com/note/123'],
                     ['batch', 'https://www.douyin.com/note/123', '--browser', 'none']):
            with patch.object(cli, 'first_run') as setup, contextlib.redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit):
                    cli.main([*args, '--page-data', 'page.json'])
                setup.assert_not_called()

    def test_bare_folder_before_url_uses_current_directory(self):
        from subprocess import CompletedProcess
        def download(command, **kwargs):
            (Path(command[command.index("--directory") + 1]) / "sample.jpg").write_bytes(b"image")
            return CompletedProcess(command, 0)
        with tempfile.TemporaryDirectory() as temp:
            previous = Path.cwd()
            try:
                os.chdir(temp)
                with patch.object(cli, "find_tool", return_value="gallery-dl"), patch.object(cli.subprocess, "run", side_effect=download), contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(cli.main(["--folder", "https://x.com/user/status/123", "--browser", "none"]), 0)
            finally:
                os.chdir(previous)
            self.assertTrue((Path(temp) / "sample.jpg").exists())

    def test_mistyped_command_shows_help_without_starting_browser_setup(self):
        with patch.object(cli, "first_run") as setup, contextlib.redirect_stderr(io.StringIO()) as err:
            with self.assertRaises(SystemExit):
                cli.main(["site", "bilibili"])
            self.assertIn("linkget sites", err.getvalue())
            setup.assert_not_called()

    def test_download_size_does_not_double_count_parts_or_merges(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            contents = {"clip.f1.mp4.part": 400, "clip.f1.mp4": 400,
                        "clip.f2.m4a.part": 100, "clip.temp.mp4": 250,
                        "clip.mp4": 520, "clip.ytdl": 200,
                        "clip.f1.mp4.part-Frag1": 100}
            for name, size in contents.items():
                (root / name).write_bytes(b"x" * size)
            self.assertEqual(cli.downloaded_bytes(root), 500)
            for name in ("clip.f1.mp4.part", "clip.f1.mp4", "clip.f2.m4a.part"):
                (root / name).unlink()
            self.assertEqual(cli.downloaded_bytes(root), 520)

    def test_progress_uses_only_complete_numeric_samples_and_preserves_the_log_offset(self):
        with tempfile.TemporaryFile() as log:
            meter = progress.Meter(log)
            log.write(b"diagnostic 75%\nLG-P 10 NA\n")
            log.flush()
            self.assertIsNone(meter.percent(10, 0))
            log.write(b"LG-P 30 120\nLG-P 60 120")
            log.flush()
            end = log.tell()
            self.assertEqual(meter.percent(30, 0), 25)
            self.assertEqual(log.tell(), end)
            log.write(b"\n")
            log.flush()
            self.assertEqual(meter.percent(60, 0), 50)
            self.assertEqual(meter.remaining, 60)
            log.write(b"LG-P 40 100\n")  # gallery-dl: a percentage
            log.flush()
            self.assertEqual((meter.percent(60, 0), meter.remaining), (40, None))
        with progress.Meter() as meter:
            progress.plan(3)
            self.assertEqual(meter.percent(120, 1), 33)
        with progress.Meter() as meter:
            expect = progress.plan(1)
            expect(type("Response", (), {"headers": {"Content-Length": "120"}})())
            self.assertEqual(meter.percent(60, 0), 50)
            self.assertLess(meter.percent(120, 1), 100)

    def test_summary_counts_only_newly_saved_media(self):
        from subprocess import CompletedProcess
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory) / "output"
            folder.mkdir()
            (folder / "old.jpg").write_bytes(b"o" * 2_000_000)

            def download(command, **kwargs):
                output = Path(command[command.index("--directory") + 1])
                (output / "old.jpg").write_bytes(b"o" * 2_000_000)
                (output / "new.jpg").write_bytes(b"p" * 3_000_000)
                (output / "new.mp4").write_bytes(b"v" * 5_000_000)
                return CompletedProcess(command, 0)

            args = ["https://x.com/user/status/123", "--folder", str(folder), "--browser", "none"]
            output = io.StringIO()
            with patch.object(cli, "find_tool", return_value="gallery-dl"), patch.object(cli.subprocess, "run", side_effect=download), contextlib.redirect_stdout(output):
                self.assertEqual(cli.main(args), 0)
                self.assertIn("1 photo, 1 video saved · 8.0 MB", output.getvalue())
                self.assertIn("1 duplicate", output.getvalue())
                output.seek(0)
                output.truncate()
                self.assertEqual(cli.main(args), 0)
                self.assertIn("No new files", output.getvalue())
                self.assertIn("3 duplicates", output.getvalue())
                self.assertNotIn("MB", output.getvalue())

    def test_photos_reports_which_files_were_added(self):
        from subprocess import CompletedProcess
        with tempfile.TemporaryDirectory() as temporary:
            files = [Path(temporary)/'existing.jpg', Path(temporary)/'new.mp4']
            for path in files:
                path.write_bytes(b'generated count-contract fixture')
            with patch.object(cli, "retain_originals", side_effect=lambda files: files), patch.object(cli, "verify_library_copies"), patch.object(cli.subprocess, "run", return_value=CompletedProcess([], 0, "1:1:2\n", "")):
                self.assertEqual(cli.import_photos(files, False), ([files[1]], 1))
            for response in ("1:1:3", "2:0:1:1", "1:1", "invalid"):
                for path in files:
                    path.write_bytes(b'generated count-contract fixture')
                with patch.object(cli, "retain_originals", side_effect=lambda files: files), patch.object(cli.subprocess, "run", return_value=CompletedProcess([], 0, response, "")):
                    with self.assertRaises(RuntimeError):
                        cli.import_photos(files, False)

    def test_animation_stops_and_clears_on_failure_and_cancel(self):
        class Terminal(io.StringIO):
            def __init__(self):
                super().__init__()
                self.frames = 0
                self.animated = threading.Event()

            def isatty(self):
                return True

            def write(self, text):
                result = super().write(text)
                if "Downloading" in text:
                    self.frames += 1
                    if self.frames >= 2:
                        self.animated.set()
                return result

        for error in (RuntimeError, KeyboardInterrupt):
            output = Terminal()
            with patch.dict(os.environ, {"TERM": "xterm-256color"}), contextlib.redirect_stdout(output):
                with self.assertRaises(error):
                    with cli.activity("Downloading"):
                        self.assertTrue(output.animated.wait(1))
                        raise error()
            self.assertTrue(output.getvalue().endswith("\r\033[2K"))
            self.assertFalse(any(t.name == "linkget-progress" for t in threading.enumerate()))

    def test_redirected_activity_has_no_terminal_controls(self):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            with cli.activity("Downloading"):
                pass
        self.assertIn("Downloading", output.getvalue())
        self.assertNotIn("\033", output.getvalue())
        self.assertNotIn("\r", output.getvalue())

    def test_supported_content_and_rejected_hosts(self):
        for url, expected in [
            ("https://www.instagram.com/reel/abc/?igsh=x", "gallery-dl"),
            ("https://twitter.com/user/status/123/video/1", "gallery-dl"),
            ("https://www.bilibili.com/video/BV123?p=2", "yt-dlp"),
            ("https://t.bilibili.com/123", "gallery-dl"),
        ]:
            self.assertEqual(cli.route(url)[1], expected)
        for url in ("https://x.com.evil.test/user/status/1", "https://x.com/user", "https://name:pass@x.com/u/status/1"):
            with self.assertRaises(ValueError):
                cli.route(url)

    def test_folder_skips_identical_preserves_collision(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "clip.mp4"
            source.write_bytes(b"new video")
            output = root / "output"
            output.mkdir()
            existing = output / source.name
            existing.write_bytes(b"existing video")
            self.assertEqual(cli.save_folder([source], output), ([source], 0))
            self.assertEqual(existing.read_bytes(), b"existing video")
            self.assertEqual((output / "clip-1.mp4").read_bytes(), b"new video")
            existing.write_bytes(b"new video")
            self.assertEqual(cli.save_folder([source], output), ([], 1))

    def test_missing_tools_explained_before_download(self):
        stderr = io.StringIO()
        with patch.object(cli, "find_tool", return_value=None), patch.object(cli.subprocess, "run") as run, contextlib.redirect_stderr(stderr):
            result = cli.main(["https://x.com/user/status/123", "--folder", "/tmp/not-created-linkget", "--browser", "none"])
        self.assertEqual(result, 1)
        self.assertIn("brew install gallery-dl", stderr.getvalue())
        run.assert_not_called()

    def test_reddit_missing_video_engine_is_reported_before_download(self):
        stderr = io.StringIO()
        with patch.object(cli, "find_tool", side_effect=lambda name: None if name == "yt-dlp" else "tool"), patch.object(cli.subprocess, "run") as run, contextlib.redirect_stderr(stderr):
            result = cli.main(["https://www.reddit.com/r/test/comments/abc123/post/", "--folder", "/tmp/not-created-linkget", "--browser", "none"])
        self.assertEqual(result, 1)
        self.assertIn("brew install yt-dlp", stderr.getvalue())
        run.assert_not_called()

    def test_folder_download_and_failure_preservation(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            downloader = root / "gallery-dl"
            downloader.write_text("#!/bin/sh\nwhile [ \"$1\" != \"--directory\" ]; do shift; done\nshift\nprintf sample > \"$1/sample.jpg\"\nexit \"${LINKGET_TEST_EXIT:-0}\"\n")
            downloader.chmod(0o755)
            stage = root / "linkget-test"

            created = []
            def make_stage(**kwargs):
                path = root / ('linkget-test' if not created else 'linkget-test-next')
                path.mkdir()
                created.append(path)
                return str(path)

            with patch.object(cli, "find_tool", return_value=str(downloader)), patch.object(cli.tempfile, "tempdir", str(root)), patch.object(cli.tempfile, "mkdtemp", side_effect=make_stage), patch.object(cli, "import_photos") as photos, contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                args = ["https://x.com/user/status/123", "--folder", str(root / "output"), "--browser", "none"]
                self.assertEqual(cli.main(args), 0)
                self.assertFalse(stage.exists())
                self.assertEqual((root / "output/sample.jpg").read_bytes(), b"sample")
                photos.assert_not_called()
                with patch.dict(os.environ, {"LINKGET_TEST_EXIT": "1"}):
                    self.assertEqual(cli.main(args), 1)
                self.assertTrue((created[-1] / "media/sample.jpg").exists())
                self.assertTrue((created[-1] / "download.log").exists())

    def test_photos_bad_count_prevents_success(self):
        from subprocess import CompletedProcess
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary)/'fake.jpg'
            path.write_bytes(b'generated count-contract fixture')
            with patch.object(cli, "retain_originals", side_effect=lambda files: files), patch.object(cli.subprocess, "run", return_value=CompletedProcess([], 0, "0:0\n", "")):
                with self.assertRaises(RuntimeError):
                    cli.import_photos([path], False)

    def test_prompt_preserves_full_unquoted_share_link(self):
        from subprocess import CompletedProcess
        url = "https://x.com/user/status/123?s=20&t=test[]*"

        def download(command, **kwargs):
            self.assertEqual(command[-1], url)
            output = Path(command[command.index("--directory") + 1])
            (output / "sample.jpg").write_bytes(b"sample")
            return CompletedProcess(command, 0)

        with tempfile.TemporaryDirectory() as folder:
            with patch.object(sys.stdin, "isatty", return_value=True), patch("builtins.input", return_value=url), patch.object(cli, "find_tool", return_value="gallery-dl"), patch.object(cli.subprocess, "run", side_effect=download), contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(cli.main(["--folder", folder, "--browser", "none"]), 0)
            self.assertEqual((Path(folder) / "sample.jpg").read_bytes(), b"sample")


if __name__ == "__main__":
    unittest.main()
