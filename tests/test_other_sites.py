"""Links outside the dedicated sites: yt-dlp decides what it knows, and nothing is mislabeled."""
import contextlib
import io
import json
from pathlib import Path
from subprocess import CompletedProcess
import tempfile
import unittest
from unittest.mock import patch
from media_stub import uninspected
from urllib.error import HTTPError

from linkget import accounts, article_archive, cli, engines, inspect_url, links, mcp_server, video_sites

PAGE = "https://tube.example/watch/42"


class RecognitionTests(unittest.TestCase):
    def setUp(self):
        video_sites.extractor.cache_clear()
        self.addCleanup(video_sites.extractor.cache_clear)

    def ask(self, stdout="", stderr="", **kwargs):
        with patch.object(video_sites, "_ytdlp", return_value="yt-dlp"), \
             patch.object(video_sites, "run_process", return_value=CompletedProcess([], 1, stdout, stderr), **kwargs) as run:
            return video_sites.extractor(PAGE), run

    def test_the_first_named_extractor_answers_without_network(self):
        name, run = self.ask(f"[facebook:reel] Extracting URL: {PAGE}\n[facebook] Extracting URL: x\n")
        self.assertEqual(name, "facebook:reel")
        command = run.call_args.args[0]
        self.assertEqual(command[command.index("--proxy") + 1], "http://127.0.0.1:9")
        self.assertEqual(command[-2:], ["--", PAGE])

    def test_a_site_that_checks_for_an_account_first_is_still_known(self):
        self.assertEqual(self.ask(stderr="ERROR: [Nebula] This video is only available for registered users")[0], "Nebula")

    def test_unknown_page_missing_tool_and_failed_run_mean_not_known(self):
        self.assertIsNone(self.ask(f"[UnsupportedURL] Extracting URL: {PAGE}\n", f"ERROR: Unsupported URL: {PAGE}")[0])
        video_sites.extractor.cache_clear()
        with patch.object(video_sites, "_ytdlp", return_value=None):
            self.assertIsNone(video_sites.extractor(PAGE))
        video_sites.extractor.cache_clear()
        with patch.object(video_sites, "_ytdlp", return_value="yt-dlp"), \
             patch.object(video_sites, "run_process", side_effect=OSError):
            self.assertIsNone(video_sites.extractor(PAGE))

    def test_stories_keep_their_text_and_video_pages_do_not(self):
        for url in ("https://www.bbc.com/news/world-europe-32668511", "https://someone.substack.com/p/a-vlog",
                    "https://www.nytimes.com/2023/09/29/health/mosquitoes.html", "https://a.example/2016/11/17/a-story"):
            self.assertTrue(video_sites.reads_as_story(url), url)
        for url in ("https://www.nytimes.com/video/world/100.html", "https://www.bbc.com/news/videos/c1",
                    "https://www.ted.com/talks/a_talk", "https://www.facebook.com/reel/1"):
            self.assertFalse(video_sites.reads_as_story(url), url)

    def test_only_evidence_of_no_video_turns_a_page_into_an_article(self):
        bench = "https://house.example/furniture/a-bench"
        self.assertTrue(video_sites.page_without_video(bench, "ERROR: No video formats found!"))
        self.assertTrue(video_sites.page_without_video(bench, "ERROR: Unable to extract iframe url"))
        self.assertFalse(video_sites.page_without_video(PAGE, "ERROR: Unable to extract iframe url"))
        self.assertFalse(video_sites.page_without_video(bench, "ERROR: HTTP Error 403: Forbidden"))
        self.assertFalse(video_sites.page_without_video(
            "https://www.facebook.com/watch/?v=1", "No video found. Check if this post is accessible in your browser without being logged-in."))


class RoutingTests(unittest.TestCase):
    def test_known_pages_go_to_ytdlp_and_the_rest_stay_articles(self):
        with patch.object(video_sites, "extractor", return_value="Tube"):
            self.assertEqual(engines.route(PAGE), ("tube.example", "yt-dlp", None))
            self.assertIsNone(article_archive.classify_article_target(PAGE))
            self.assertEqual(article_archive.classify_article_target(PAGE, force_article=True)["kind"], "web_article")
            self.assertEqual(article_archive.classify_article_target("https://tube.example/news/a")["kind"], "web_article")
            found = inspect_url.inspect_target(PAGE, no_network=True)
            self.assertEqual((found["engine"], found["site"]), ("yt-dlp", "tube.example"))
            self.assertEqual(mcp_server._save_type_args({"save_as": "video"}, PAGE), ["--as", "video"])
        with patch.object(video_sites, "extractor", return_value=None):
            self.assertEqual(article_archive.classify_article_target(PAGE)["kind"], "web_article")
            self.assertEqual(inspect_url.inspect_target(PAGE, no_network=True)["engine"], "web_article")
            with self.assertRaises(ValueError):
                engines.route(PAGE)

    def test_dedicated_sites_never_ask_ytdlp(self):
        with patch.object(video_sites, "extractor", side_effect=AssertionError("asked")):
            engines.route("https://www.youtube.com/watch?v=BaW_jenozKc")
            with self.assertRaises(ValueError):
                engines.route("https://www.instagram.com/someone/")

    def test_facebook_share_links_open_to_the_post_without_tracking(self):
        target = "https://www.facebook.com/watch/?v=974159357849080&ref=sharing&share_url=x"

        class Opener:
            def open(self, request, timeout):
                raise HTTPError(request.full_url, 302, "Found", {"Location": target}, io.BytesIO())
        with patch.object(links, "build_opener", return_value=Opener()):
            for url in ("https://fb.watch/wx6IVNMKpy/", "https://www.facebook.com/share/r/19Lh/"):
                self.assertTrue(links.is_short_link(url))
                self.assertIsNone(article_archive.classify_article_target(url))
                self.assertEqual(links.normalize_link(url), "https://www.facebook.com/watch/?v=974159357849080")

    def test_a_closed_share_link_says_so(self):
        class Opener:
            def open(self, request, timeout):
                raise HTTPError(request.full_url, 200, "OK", {}, io.BytesIO())
        with patch.object(links, "build_opener", return_value=Opener()), self.assertRaisesRegex(ValueError, "did not resolve"):
            links.normalize_link("https://www.facebook.com/share/r/19Lh/")


class DownloadTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.out = self.root / "out"
        for obj, name, options in ((accounts, "directory", {"return_value": self.root / "sessions"}),
                                   (cli.sys.stdin, "isatty", {"return_value": False}),
                                   (cli, "find_tool", {"return_value": "tool"}),
                                   (cli, "inspect_files", {"side_effect": uninspected}),
                                   (video_sites, "extractor", {"return_value": "Tube"})):
            mocked = patch.object(obj, name, **options)
            mocked.start()
            self.addCleanup(mocked.stop)

    def save(self, answers, *flags, suffix=".mp4"):
        """Run one download. Each probe takes the next answer; the download writes one file."""
        self.probes, answers = [], list(answers)

        def run(command, **kwargs):
            if "--dump-single-json" in command:
                self.probes.append(command)
                answer = answers.pop(0)
                if isinstance(answer, str):
                    return CompletedProcess(command, 1, "", answer)
                return CompletedProcess(command, 0, json.dumps(answer) + "\n", "")
            media = Path(command[command.index("-o") + 1]).parent
            (media / ("Tube_42" + suffix)).write_bytes(b"media")
            return CompletedProcess(command, 0)
        out, err = io.StringIO(), io.StringIO()
        with patch.object(cli.subprocess, "run", side_effect=run), \
             contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main([PAGE, "--folder", str(self.out), *flags])
        return code, out.getvalue() + err.getvalue()

    def test_video_is_saved_and_prefers_a_codec_apple_apps_open(self):
        code, text = self.save([{"id": "42", "vcodec": "avc1", "ext": "mp4"}])
        self.assertEqual(code, 0, text)
        self.assertEqual([p.name for p in self.out.iterdir()], ["Tube_42.mp4"])
        command = self.probes[0]
        self.assertTrue(command[command.index("-f") + 1].startswith("bv*[ext=mp4][vcodec!^=?vp]"))
        self.assertIn("--no-plugin-dirs", command)
        self.assertNotIn("--cookies", command)

    def test_a_sound_only_page_becomes_audio(self):
        seen = {}

        def prepare(files, *args, **kwargs):
            seen["files"] = [p.name for p in files]
            return files, []
        with patch.object(cli, "prepare_audio", side_effect=prepare):
            code, text = self.save([{"id": "42", "ext": "mp3"}, {"id": "42", "ext": "mp3", "vcodec": "none"}], suffix=".mp3")
        self.assertEqual(code, 0, text)
        self.assertEqual(seen["files"], ["Tube_42.mp3"])
        self.assertEqual(len(self.probes), 2)
        self.assertEqual(self.probes[1][self.probes[1].index("-f") + 1], "ba[ext=m4a]/ba/b")

    def test_a_requested_video_never_turns_into_audio_or_an_article(self):
        code, text = self.save([{"id": "42", "ext": "mp3"}], "--video")
        self.assertEqual(code, 1)
        self.assertIn("sound only", text)
        with patch.object(cli, "download_article_target") as article:
            self.assertEqual(self.save(["ERROR: No video formats found!"], "--video")[0], 1)
        article.assert_not_called()

    def test_a_page_without_video_is_saved_as_an_article(self):
        with patch.object(cli, "download_article_target", return_value=0) as article:
            self.assertEqual(self.save(["ERROR: No video formats found!"])[0], 0)
        self.assertEqual(article.call_args.args[1]["url"], PAGE)

    def test_a_broken_or_closed_video_is_a_failure_not_an_article(self):
        with patch.object(cli, "download_article_target") as article:
            for message, expected in (("ERROR: [Tube] 42: Unable to extract player", "Unable to extract"),
                                      ("ERROR: Use --cookies to provide account credentials.", "LinkGet cannot sign in"),
                                      ("No video found. Check if this post is accessible in your browser without being logged-in.", "private or removed")):
                code, text = self.save([message])
                self.assertEqual(code, 1)
                self.assertIn(expected, text)
        article.assert_not_called()

    def test_one_video_in_a_list_is_opened_and_a_real_list_is_not(self):
        wrapped = {"_type": "playlist", "playlist_count": 1,
                   "entries": [{"_type": "url", "url": "https://93.184.216.34/v/7"}]}
        code, text = self.save([wrapped, {"id": "7", "vcodec": "avc1", "ext": "mp4"}])
        self.assertEqual(code, 0, text)
        self.assertEqual(self.probes[1][-1], "https://93.184.216.34/v/7")
        code, text = self.save([{**wrapped, "playlist_count": 9}])
        self.assertEqual(code, 1)
        self.assertIn("not a playlist", text)


if __name__ == "__main__":
    unittest.main()
