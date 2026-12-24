"""Links outside the dedicated sites: yt-dlp decides what it knows, and nothing is mislabeled."""
import contextlib
import io
import json
from pathlib import Path
from subprocess import CompletedProcess
import socket
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from media_stub import uninspected
from urllib.error import HTTPError

from linkget import accounts, article_archive, cli, engines, inspect_url, jobs, links, mcp_server, recovery, video_sites, web_article
from linkget.failures import classify
from linkget.media import reference

PAGE = "https://tube.example/watch/42"


class RecognitionTests(unittest.TestCase):
    def setUp(self):
        video_sites.extractor.cache_clear()
        self.addCleanup(video_sites.extractor.cache_clear)

    def ask(self, listing):
        with patch.object(video_sites, "_ytdlp", return_value="yt-dlp"), \
             patch.object(video_sites, "run_process", return_value=CompletedProcess([], 0, listing, "")) as run:
            return video_sites.extractor(PAGE), run

    def test_the_extractor_that_lists_the_address_answers(self):
        name, run = self.ask(f"9gag\ngeneric\n  {PAGE}\ntube:video\n  {PAGE}\nvimeo\n")
        self.assertEqual(name, "tube:video")
        command = run.call_args.args[0]
        self.assertIn("--list-extractors", command)
        self.assertEqual(command[-2:], ["--", PAGE])

    def test_generic_short_link_and_broken_extractors_do_not_count(self):
        self.assertIsNone(self.ask(f"generic\n  {PAGE}\ntube:shortener\n  {PAGE}\nold (CURRENTLY BROKEN)\n  {PAGE}\n")[0])

    def test_unknown_page_missing_tool_and_failed_run_mean_not_known(self):
        self.assertIsNone(self.ask("9gag\ngeneric\nvimeo\n")[0])
        video_sites.extractor.cache_clear()
        with patch.object(video_sites, "_ytdlp", return_value=None):
            self.assertIsNone(video_sites.extractor(PAGE))
        video_sites.extractor.cache_clear()
        with patch.object(video_sites, "_ytdlp", return_value="yt-dlp"), \
             patch.object(video_sites, "run_process", side_effect=OSError):
            self.assertIsNone(video_sites.extractor(PAGE))

    def test_stories_keep_their_text_and_video_pages_do_not(self):
        for url in ("https://www.bbc.com/news/world-europe-32668511", "https://someone.substack.com/p/a-vlog",
                    "https://www.nytimes.com/2023/09/29/health/mosquitoes.html", "https://a.example/2016/11/17/a-story",
                    "https://www.nytimes.com/2023/09/29/what-to-watch-on-tv.html", "https://a.example/news/live-video-clip-ban"):
            self.assertTrue(video_sites.reads_as_story(url), url)
        for url in ("https://www.nytimes.com/video/world/100.html", "https://www.bbc.com/news/videos/c1",
                    "https://www.ted.com/talks/a_talk", "https://www.facebook.com/reel/1"):
            self.assertFalse(video_sites.reads_as_story(url), url)

    def test_only_evidence_of_no_video_turns_a_page_into_an_article(self):
        self.assertTrue(video_sites.page_without_video("ERROR: [Tube] 42: There is no video in this article"))
        self.assertFalse(video_sites.page_without_video(
            "ERROR: [Tube] 42: No video formats found!; please report this issue on  https://github.com/yt-dlp/yt-dlp/issues"))
        self.assertFalse(video_sites.page_without_video("WARNING: HTTP Error 403: Forbidden\nERROR: No video formats found!"))
        self.assertFalse(video_sites.page_without_video("ERROR: Unable to extract iframe url"))
        self.assertFalse(video_sites.page_without_video("ERROR: HTTP Error 403: Forbidden"))
        self.assertFalse(video_sites.page_without_video(
            "No video found. Check if this post is accessible in your browser without being logged-in."))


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
            self.assertEqual(mcp_server._save_type_args({"save_as": "video"}, "https://fb.watch/wx6IVNMKpy/"), ["--as", "video"])
            with self.assertRaises(mcp_server._RPCError):
                mcp_server._save_type_args({"save_as": "video"}, PAGE)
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


    def test_facebook_watch_links_stay_apart_in_the_history(self):
        self.assertEqual(reference("https://www.facebook.com/watch/?v=97&ref=x"), "www.facebook.com/watch/?v=97")

    def test_a_site_without_sign_in_is_not_offered_one(self):
        found = classify(engines.LoginRequired(
            "Login required: tube.example shows this only to its own members. LinkGet cannot sign in to tube.example."))
        self.assertEqual(found.category, "login_required")
        self.assertNotIn("linkget auth", found.next_step)


def public_dns(host, port, **kwargs):
    return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port))]


class InspectTests(unittest.TestCase):
    def inspect(self, *answers, url=PAGE, **options):
        self.commands, answers = [], list(answers)

        def run(command, **kwargs):
            self.commands.append(command)
            answer = answers.pop(0)
            return CompletedProcess(command, 1, "", answer) if isinstance(answer, str) else CompletedProcess(
                command, 0, json.dumps(answer) + "\n", "")
        with patch.object(video_sites, "extractor", return_value="Tube"), \
             patch.object(inspect_url, "run_process", side_effect=run), \
             patch.object(inspect_url.web_article.socket, "getaddrinfo", side_effect=public_dns):
            return inspect_url.inspect_target(
                url, find_tool=lambda name: name, resolve_audio_folder=lambda _: "/audio",
                resolve_article_folder=lambda _: "/articles",
                configured_destination=lambda: {"mode": "folder", "path": "/videos"}, **options)

    def test_the_destination_follows_what_the_page_holds(self):
        self.assertEqual(self.inspect({"id": "4", "vcodec": "avc1", "ext": "mp4"})["destination_preview"], "/videos")
        sound = self.inspect({"id": "4", "ext": "mp3"})
        self.assertEqual((sound["ok"], sound["effective_audio_mode"], sound["destination_preview"]), (True, True, "/audio"))
        story = self.inspect("ERROR: There is no video on this page")
        self.assertEqual((story["engine"], story["destination_preview"]), ("web_article", "/articles"))

    def test_a_requested_video_is_not_reported_as_sound_or_article(self):
        found = self.inspect({"id": "4", "ext": "mp3"}, video=True)
        self.assertFalse(found["ok"])
        self.assertIn("sound only", found["error"]["message"])
        found = self.inspect("ERROR: There is no video on this page", url="https://tube.example/a.mp4")
        self.assertEqual((found["ok"], found["engine"]), (False, "yt-dlp"))

    def test_a_site_without_sign_in_says_so(self):
        for message in ("ERROR: Use --cookies to provide account credentials.", "ERROR: Login required. Use --cookies-from-browser"):
            found = self.inspect(message)
            self.assertTrue(found["login_required"])
            self.assertIn("cannot sign in to tube.example", found["error"]["message"])
            self.assertNotIn("linkget auth", found["error"]["next_step"])

    def test_a_wrapped_video_is_opened_once(self):
        wrapped = {"_type": "playlist", "entries": [{"_type": "url", "url": "https://93.184.216.34/v/7"}]}
        found = self.inspect(wrapped, {"id": "7", "title": "Seven", "vcodec": "avc1", "ext": "mp4"})
        self.assertEqual((found["ok"], found["metadata"]["title"]), (True, "Seven"))
        self.assertEqual(self.commands[1][-1], "https://93.184.216.34/v/7")
        other = {"_type": "playlist", "entries": [{"_type": "url", "url": "https://93.184.216.34/v/8"}]}
        self.assertEqual(self.inspect(wrapped, other)["probe_status"], "rejected_collection")

    def test_an_address_inside_the_home_network_is_refused(self):
        with patch.object(video_sites, "extractor", return_value="Tube"), \
             patch.object(inspect_url, "run_process", side_effect=AssertionError("fetched")), \
             patch.object(inspect_url.web_article, "_fake_ip_proxy_active", return_value=False), \
             patch.object(inspect_url.web_article.socket, "getaddrinfo", return_value=[(2, 1, 6, "", ("192.168.1.1", 443))]):
            found = inspect_url.inspect_target(PAGE, find_tool=lambda name: name)
        self.assertFalse(found["ok"])
        self.assertIn("Refusing", found["error"]["message"])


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
                                   (web_article.socket, "getaddrinfo", {"side_effect": public_dns}),
                                   (video_sites, "extractor", {"return_value": "Tube"})):
            mocked = patch.object(obj, name, **options)
            mocked.start()
            self.addCleanup(mocked.stop)

    def save(self, answers, *flags, suffix=".mp4", folder=True):
        """Run one download. Each probe takes the next answer; the download writes one file."""
        self.probes, answers = [], list(answers)

        def run(command, **kwargs):
            if "--dump-single-json" in command:
                self.probes.append(command)
                answer = answers.pop(0)
                if isinstance(answer, str):
                    return CompletedProcess(command, 1, "", answer)
                return CompletedProcess(command, 0, json.dumps(answer) + "\n", "")
            self.download = command
            media = Path(command[command.index("-o") + 1]).parent
            (media / ("Tube_42" + suffix)).write_bytes(b"media")
            return CompletedProcess(command, 0)
        out, err = io.StringIO(), io.StringIO()
        with patch.object(cli.subprocess, "run", side_effect=run), \
             contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main([PAGE, *(["--folder", str(self.out)] if folder else []), *flags])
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
        # The abandoned video attempt leaves nothing behind, so the stage is cleaned as usual.
        self.assertEqual(Path(self.download[self.download.index("-o") + 1]).parent.name, "media")
        self.assertFalse(Path(self.download[self.download.index("-o") + 1]).parent.parent.exists())

    def test_every_generic_command_ignores_plugins_and_long_lists(self):
        for audio, options, converts in ((False, {}, True), (True, {}, False), (True, {"codec": "compat"}, False),
                                         (False, {"quality": "720p"}, True), (False, {"codec": "vp9"}, False)):
            command = engines.command_for(SimpleNamespace(**options), PAGE, "yt-dlp", None, self.root,
                                          {"yt-dlp": "yt-dlp", "ffmpeg": "ffmpeg"}, audio_only=audio)
            self.assertEqual([flag for flag in engines.GENERIC_PAGE_OPTIONS if flag not in command], [], options)
            self.assertEqual("--recode-video" in command, converts, options)

    def test_a_codec_apple_apps_cannot_open_is_converted(self):
        for codec, container in (("vp09.00.41.08", "mkv"), ("avc1.64", "mp4")):
            self.assertEqual(self.save([{"id": "42", "requested_formats": [{"vcodec": codec}, {"vcodec": "none"}]}])[0], 0)
            self.assertEqual(self.download[self.download.index("--merge-output-format") + 1], container)

    def test_sound_only_is_not_guessed_when_a_video_exists(self):
        for video in ({"vcodec": "avc1"}, {"width": 1920, "height": 1080, "ext": "mp4"}):
            code, text = self.save([{"id": "42", "vcodec": "none", "ext": "m4a", "formats": [{"vcodec": "none"}, video]}],
                                   "--quality", "480p")
            self.assertEqual(code, 1)
            self.assertIn("another quality", text)
        self.assertTrue(self.probes[0][self.probes[0].index("-f") + 1].endswith("/b[height<=?480]/ba"))

    def test_a_private_address_is_refused_before_ytdlp_runs(self):
        with patch.object(web_article, "_fake_ip_proxy_active", return_value=False), \
             patch.object(web_article.socket, "getaddrinfo", return_value=[(2, 1, 6, "", ("10.0.0.8", 443))]):
            code, text = self.save([])
        self.assertEqual((code, self.probes), (1, []))
        self.assertIn("Refusing", text)

    def test_a_failed_audio_save_recovers_into_the_audio_folder(self):
        audio, sound = self.root / "audio", {"id": "42", "ext": "mp3"}
        records = lambda files, variants=None: [{**record, "kind": "audio", "probe_ok": True}
                                                for record in uninspected(files, variants)]
        with patch.object(cli, "configured_destination", return_value={"mode": "folder", "path": str(self.out)}), \
             patch.object(cli, "resolve_audio_folder", return_value=audio), \
             patch.object(cli, "prepare_audio", side_effect=lambda files, *a, **k: (files, [])), \
             patch.object(cli, "inspect_files", side_effect=records), \
             patch.object(recovery, "inspect_files", side_effect=records):
            with patch.object(cli, "save_folder", side_effect=OSError("disk full")):
                self.assertEqual(self.save([sound, sound], suffix=".mp3", folder=None)[0], 1)
            task = jobs.all_journals()[0].identifier
            with contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(out):
                self.assertEqual(cli.main(["recover", task]), 0, out.getvalue())
        self.assertEqual([p.name for p in audio.iterdir()], ["Tube_42.mp3"])
        self.assertEqual(list(self.out.iterdir()) if self.out.exists() else [], [])

    def test_a_requested_video_never_turns_into_audio_or_an_article(self):
        code, text = self.save([{"id": "42", "ext": "mp3"}], "--video")
        self.assertEqual(code, 1)
        self.assertIn("sound only", text)
        with patch.object(cli, "download_article_target") as article:
            self.assertEqual(self.save(["ERROR: There is no video on this page"], "--video")[0], 1)
        article.assert_not_called()

    def test_a_page_without_video_is_saved_as_an_article(self):
        with patch.object(cli, "download_article_target", return_value=0) as article:
            self.assertEqual(self.save(["ERROR: There is no video on this page"])[0], 0)
        self.assertEqual(article.call_args.args[1]["url"], PAGE)

    def test_a_broken_or_closed_video_is_a_failure_not_an_article(self):
        with patch.object(cli, "download_article_target") as article:
            for message, expected in (("ERROR: [Tube] 42: Unable to extract player", "Unable to extract"),
                                      ("ERROR: [Tube] Login required. Use --cookies-from-browser", "LinkGet cannot sign in"),
                                      ("ERROR: Use --cookies to provide account credentials.", "LinkGet cannot sign in"),
                                      ("No video found. Check if this post is accessible in your browser without being logged-in.", "private or removed")):
                code, text = self.save([message])
                self.assertEqual(code, 1)
                self.assertIn(expected, text)
        article.assert_not_called()

    def test_the_app_folder_takes_what_photos_cannot_hold(self):
        def save(answer, folder):
            def run(command, **kwargs):
                if "--dump-single-json" in command:
                    return CompletedProcess(command, *answer)
                (Path(command[command.index("-o") + 1]).parent / "Tube_42.mp3").write_bytes(b"media")
                return CompletedProcess(command, 0)
            with patch.dict(cli.os.environ, {"LINKGET_OTHER_FOLDER": folder}), \
                 patch.object(cli.sys, "platform", "darwin"), patch.object(cli.preflight, "destination"), \
                 patch.object(cli, "import_photos") as photos, patch.object(cli.subprocess, "run", side_effect=run), \
                 patch.object(cli, "prepare_audio", side_effect=lambda files, *a, **k: (files, [])), \
                 contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()) as err:
                code = cli.main([PAGE, "--photos"])
            photos.assert_not_called()
            return code, err.getvalue()
        sound = (0, json.dumps({"id": "42", "ext": "mp3"}) + "\n", "")
        self.assertEqual(save(sound, str(self.out))[0], 0)
        self.assertEqual([p.name for p in self.out.iterdir()], ["Tube_42.mp3"])
        code, text = save(sound, "")
        self.assertEqual(code, 1)
        self.assertIn("Photos cannot hold", text)
        with patch.object(cli, "download_article_target", return_value=0) as article:
            self.assertEqual(save((1, "", "ERROR: There is no video on this page"), str(self.out))[0], 0)
        self.assertEqual((article.call_args.args[0].photos, article.call_args.args[0].folder), (False, self.out.resolve()))

    def test_one_video_in_a_list_is_opened_and_a_real_list_is_not(self):
        wrapped = {"_type": "playlist", "playlist_count": 1,
                   "entries": [{"_type": "url", "url": "https://93.184.216.34/v/7"}]}
        code, text = self.save([wrapped, {"id": "7", "vcodec": "avc1", "ext": "mp4"}])
        self.assertEqual(code, 0, text)
        self.assertEqual(self.probes[1][-1], "https://93.184.216.34/v/7")
        del wrapped["playlist_count"]
        second = {**wrapped, "entries": [{"_type": "url", "url": "https://93.184.216.34/v/8"}]}
        code, text = self.save([wrapped, second])
        self.assertEqual((code, len(self.probes)), (1, 2))
        self.assertIn("not a playlist", text)
        code, text = self.save([{**wrapped, "playlist_count": 9}])
        self.assertEqual(code, 1)
        self.assertIn("not a playlist", text)


if __name__ == "__main__":
    unittest.main()
