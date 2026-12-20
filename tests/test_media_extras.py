import base64
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from linkget.media_extras import (
    GifResult,
    SubtitleConfig,
    SubtitleTrack,
    convert_to_srt,
    convert_video_to_gif,
    detect_image_extension,
    embed_cover_into_video,
    embed_subtitles_into_video,
    save_cover_image,
    save_subtitle_files,
    select_subtitle_tracks,
    to_iso639_2,
)

# Minimal valid 1x1 lossless WebP (VP8L) for offline magic-byte + ffmpeg decode tests.
VALID_WEBP_BYTES = base64.b64decode("UklGRh4AAABXRUJQVlA4TBEAAAAvAAAAAAfQ//73v/+BiOh/AAA=")


def _find_tool(name: str) -> str | None:
    found = shutil.which(name)
    if found:
        return found
    for candidate in (f"/opt/homebrew/bin/{name}", f"/usr/local/bin/{name}"):
        if Path(candidate).is_file():
            return candidate
    return None


FFMPEG = _find_tool("ffmpeg")
FFPROBE = _find_tool("ffprobe")


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _ffprobe_streams(path: Path) -> list[dict]:
    assert FFPROBE is not None
    result = subprocess.run(
        [FFPROBE, "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)],
        capture_output=True,
        text=True,
        check=True,
    )
    return json.loads(result.stdout)["streams"]


def _make_synthetic_video(
    output: Path,
    *,
    duration: float = 1.0,
    size: str = "320x240",
    rate: int = 10,
    source: str = "testsrc",
    with_audio: bool = True,
) -> Path:
    assert FFMPEG is not None
    cmd = [
        FFMPEG, "-y", "-v", "error",
        "-f", "lavfi", "-i", f"{source}=duration={duration}:size={size}:rate={rate}",
    ]
    if with_audio:
        cmd.extend(["-f", "lavfi", "-i", f"sine=frequency=440:duration={duration}"])
    cmd.extend(["-c:v", "libx264", "-pix_fmt", "yuv420p"])
    if with_audio:
        cmd.extend(["-c:a", "aac"])
    cmd.append(str(output))
    subprocess.run(cmd, check=True, capture_output=True, text=True)
    return output


def _make_synthetic_image(output: Path, color: str = "red", size: str = "160x90") -> Path:
    assert FFMPEG is not None
    subprocess.run(
        [
            FFMPEG, "-y", "-v", "error",
            "-f", "lavfi", "-i", f"color=c={color}:s={size}:d=1",
            "-frames:v", "1",
            str(output),
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    return output


class CoverSaveTests(unittest.TestCase):
    def test_detect_image_extension(self):
        self.assertEqual(detect_image_extension(b"\xff\xd8\xff\xe0" + b"\x00" * 16), ".jpg")
        self.assertEqual(detect_image_extension(b"\x89PNG\r\n\x1a\n" + b"\x00" * 16), ".png")
        self.assertEqual(detect_image_extension(VALID_WEBP_BYTES), ".webp")
        for bad in (b"", b"not-an-image", b"RIFF\x00\x00\x00\x00WAVE"):
            with self.assertRaises(ValueError):
                detect_image_extension(bad)

    def test_save_cover_image_detects_real_extension_and_avoids_overwrite(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            video = root / "sample.clip.mp4"
            video.write_bytes(b"placeholder")

            png_bytes = b"\x89PNG\r\n\x1a\n" + b"png-payload-1"
            # Source file intentionally has wrong .jpg extension
            mismatched_src = root / "thumb.jpg"
            mismatched_src.write_bytes(png_bytes)

            first = save_cover_image(mismatched_src, video, overwrite=False)
            self.assertEqual(first, root / "sample.clip.png")
            self.assertEqual(first.read_bytes(), png_bytes)

            # Second save with overwrite=False preserves existing file and allocates sibling
            png_bytes_2 = b"\x89PNG\r\n\x1a\n" + b"png-payload-2"
            second = save_cover_image(png_bytes_2, video, overwrite=False)
            self.assertEqual(second, root / "sample.clip-1.png")
            self.assertEqual(first.read_bytes(), png_bytes)
            self.assertEqual(second.read_bytes(), png_bytes_2)

            # Explicit overwrite=True replaces primary sibling atomically
            overwritten = save_cover_image(png_bytes_2, video, overwrite=True)
            self.assertEqual(overwritten, first)
            self.assertEqual(first.read_bytes(), png_bytes_2)

            # Raw WebP bytes get .webp extension
            webp_saved = save_cover_image(VALID_WEBP_BYTES, video, overwrite=False)
            self.assertEqual(webp_saved, root / "sample.clip.webp")
            self.assertEqual(webp_saved.read_bytes(), VALID_WEBP_BYTES)

    def test_save_cover_image_refuses_symlink_overwrite(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            video = root / "video.mp4"
            video.write_bytes(b"placeholder")
            victim = root / "victim.dat"
            victim.write_bytes(b"keep-me")
            (root / "video.jpg").symlink_to(victim)

            with self.assertRaises(ValueError):
                save_cover_image(b"\xff\xd8\xff\xe0test", video, overwrite=True)
            self.assertEqual(victim.read_bytes(), b"keep-me")


@unittest.skipUnless(FFMPEG and FFPROBE, "ffmpeg/ffprobe required for real media tests")
class CoverEmbedTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.fixture_dir = Path(cls._tmp.name)
        cls.base_mp4 = _make_synthetic_video(cls.fixture_dir / "base.mp4")
        cls.cover_jpg = _make_synthetic_image(cls.fixture_dir / "cover.jpg", color="red")
        cls.cover_png = _make_synthetic_image(cls.fixture_dir / "cover.png", color="blue")
        cls.cover_webp = cls.fixture_dir / "cover.webp"
        cls.cover_webp.write_bytes(VALID_WEBP_BYTES)

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def test_embed_cover_into_mp4_m4v_mov_mkv(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            for ext in (".mp4", ".m4v", ".mov", ".mkv"):
                vid = root / f"clip{ext}"
                subprocess.run(
                    [FFMPEG, "-y", "-v", "error", "-i", str(self.base_mp4), "-c", "copy", str(vid)],
                    check=True,
                )
                returned = embed_cover_into_video(vid, self.cover_jpg, ffmpeg_bin=FFMPEG)
                self.assertEqual(returned, vid)

                streams = _ffprobe_streams(vid)
                attached = [
                    s for s in streams
                    if s.get("codec_type") == "video" and (s.get("disposition") or {}).get("attached_pic") == 1
                ]
                main_video = [
                    s for s in streams
                    if s.get("codec_type") == "video" and (s.get("disposition") or {}).get("attached_pic") != 1
                ]
                audio = [s for s in streams if s.get("codec_type") == "audio"]
                self.assertEqual(len(attached), 1, f"Expected 1 attached_pic in {ext}, got {streams}")
                self.assertEqual(attached[0].get("codec_name"), "mjpeg")
                self.assertEqual(len(main_video), 1)
                self.assertEqual(len(audio), 1)

            # Re-embedding PNG cover into MP4 replaces prior attached_pic cleanly
            mp4 = root / "clip.mp4"
            embed_cover_into_video(mp4, self.cover_png, ffmpeg_bin=FFMPEG)
            streams = _ffprobe_streams(mp4)
            attached = [
                s for s in streams
                if s.get("codec_type") == "video" and (s.get("disposition") or {}).get("attached_pic") == 1
            ]
            self.assertEqual(len(attached), 1)
            self.assertEqual(attached[0].get("codec_name"), "png")

    def test_embed_webp_cover_converts_to_jpeg(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            mp4 = root / "clip.mp4"
            shutil.copyfile(self.base_mp4, mp4)

            embed_cover_into_video(mp4, self.cover_webp, ffmpeg_bin=FFMPEG)
            streams = _ffprobe_streams(mp4)
            attached = [
                s for s in streams
                if s.get("codec_type") == "video" and (s.get("disposition") or {}).get("attached_pic") == 1
            ]
            self.assertEqual(len(attached), 1)
            self.assertEqual(attached[0].get("codec_name"), "mjpeg")
            # No leftover temporary files
            self.assertEqual(sorted(p.name for p in root.iterdir()), ["clip.mp4"])

    def test_embed_cover_handles_leading_dash_filename(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            mp4 = root / "-tricky.mp4"
            shutil.copyfile(self.base_mp4, mp4)
            embed_cover_into_video(mp4, self.cover_jpg, ffmpeg_bin=FFMPEG)
            streams = _ffprobe_streams(mp4)
            attached = [
                s for s in streams
                if s.get("codec_type") == "video" and (s.get("disposition") or {}).get("attached_pic") == 1
            ]
            self.assertEqual(len(attached), 1)

    def test_embed_cover_leaves_original_intact_on_failure(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            mp4 = root / "clip.mp4"
            shutil.copyfile(self.base_mp4, mp4)
            orig_hash = _sha256(mp4)

            # Bad cover bytes
            bad_cover = root / "bad.jpg"
            bad_cover.write_bytes(b"definitely not an image")
            with self.assertRaises(ValueError):
                embed_cover_into_video(mp4, bad_cover, ffmpeg_bin=FFMPEG)
            self.assertEqual(_sha256(mp4), orig_hash)

            # Corrupted video file
            corrupt_mp4 = root / "corrupt.mp4"
            corrupt_mp4.write_bytes(b"not a real mp4 file")
            corrupt_hash = _sha256(corrupt_mp4)
            with self.assertRaises(RuntimeError):
                embed_cover_into_video(corrupt_mp4, self.cover_jpg, ffmpeg_bin=FFMPEG)
            self.assertEqual(_sha256(corrupt_mp4), corrupt_hash)

            # Unsupported container
            avi = root / "clip.avi"
            avi.write_bytes(b"dummy")
            with self.assertRaises(ValueError):
                embed_cover_into_video(avi, self.cover_jpg, ffmpeg_bin=FFMPEG)
            self.assertEqual(avi.read_bytes(), b"dummy")

            # Failing ffmpeg binary leaves original untouched
            fake_ffmpeg = root / "fail_ffmpeg.sh"
            fake_ffmpeg.write_text("#!/bin/sh\necho 'simulated failure' >&2\nexit 1\n", encoding="utf-8")
            fake_ffmpeg.chmod(0o755)
            with self.assertRaises(RuntimeError):
                embed_cover_into_video(mp4, self.cover_jpg, ffmpeg_bin=fake_ffmpeg)
            self.assertEqual(_sha256(mp4), orig_hash)
            leftovers = [p.name for p in root.iterdir() if p.name.startswith(".linkget-")]
            self.assertEqual(leftovers, [])


class SubtitleSelectionAndConversionTests(unittest.TestCase):
    def test_select_subtitle_tracks_zh_plus_orig_deterministic(self):
        tracks = [
            SubtitleTrack(lang="ja", ext="vtt", content="ja"),
            SubtitleTrack(lang="zh-CN", ext="vtt", content="cn"),
            SubtitleTrack(lang="en", ext="srt", content="en"),
            SubtitleTrack(lang="zh-Hans", ext="vtt", content="hans"),
            SubtitleTrack(lang="zh", ext="srt", content="zh"),
        ]
        cfg = SubtitleConfig(save_subs=True, langs=("zh", "orig"), embed_subs=True, auto_translate=True)
        selected = select_subtitle_tracks(tracks, cfg, original_lang="en")
        self.assertEqual([t.lang for t in selected], ["zh-Hans", "en"])

        # Order-independence check
        selected_rev = select_subtitle_tracks(list(reversed(tracks)), cfg, original_lang="en")
        self.assertEqual([t.lang for t in selected_rev], ["zh-Hans", "en"])

    def test_select_subtitle_tracks_prefers_human_over_auto_translate(self):
        tracks = [
            SubtitleTrack(lang="zh-Hans", ext="vtt", is_auto=True, is_auto_translated=True, content="auto-hans"),
            SubtitleTrack(lang="zh-CN", ext="vtt", is_auto=False, content="human-cn"),
            SubtitleTrack(lang="en", ext="vtt", is_auto=False, content="human-en"),
        ]
        cfg = SubtitleConfig(langs=("zh", "orig"), auto_translate=True)
        selected = select_subtitle_tracks(tracks, cfg, original_lang="en")
        self.assertEqual([t.lang for t in selected], ["zh-CN", "en"])
        self.assertFalse(selected[0].is_auto)

    def test_select_subtitle_tracks_auto_translate_fallback_and_disable(self):
        yt_meta = {
            "subtitles": {
                "en": [{"ext": "vtt", "content": "WEBVTT\n\n00:00:00.000 --> 00:00:01.000\nHello\n"}],
            },
            "automatic_captions": {
                "en-orig": [{"ext": "vtt", "content": "WEBVTT\n\n00:00:00.000 --> 00:00:01.000\nHello auto\n"}],
                "zh-Hans": [{"ext": "vtt", "content": "WEBVTT\n\n00:00:00.000 --> 00:00:01.000\n你好\n"}],
            },
        }
        # auto_translate=True falls back to auto-translated zh-Hans + human en (orig inferred from en-orig!)
        with_auto = select_subtitle_tracks(yt_meta, SubtitleConfig(langs=("zh", "orig"), auto_translate=True))
        self.assertEqual([t.lang for t in with_auto], ["zh-Hans", "en"])
        self.assertTrue(with_auto[0].is_auto)
        self.assertFalse(with_auto[1].is_auto)

        # auto_translate=False omits auto-translated zh-Hans
        without_auto = select_subtitle_tracks(yt_meta, SubtitleConfig(langs=("zh", "orig"), auto_translate=False))
        self.assertEqual([t.lang for t in without_auto], ["en"])

    def test_select_subtitle_tracks_deduplicates_when_orig_is_zh(self):
        tracks = [
            SubtitleTrack(lang="zh-CN", ext="vtt", content="cn"),
            SubtitleTrack(lang="en", ext="vtt", content="en"),
        ]
        selected = select_subtitle_tracks(tracks, SubtitleConfig(langs=("zh", "orig")), original_lang="zh-CN")
        self.assertEqual([t.lang for t in selected], ["zh-CN"])

    def test_convert_to_srt_from_vtt_ttml_json3_and_bilibili(self):
        vtt = (
            "\ufeffWEBVTT\n"
            "Kind: captions\n"
            "Language: zh-Hans\n\n"
            "NOTE skip this comment\n\n"
            "STYLE\n::cue { color: white; }\n\n"
            "cue-1\n"
            "00:00.500 --> 00:02.250 align:start position:0%\n"
            "<v Host>Hello &amp; <00:00:01.000><c>welcome</c></v>\n"
            "Line <i>two</i>\n\n"
            "00:00.500 --> 00:02.250\n"
            "Hello &amp; welcome\nLine two\n\n"
            "00:01:02.100 --> 00:01:04.000\n"
            "你好，世界\n"
        )
        srt_from_vtt = convert_to_srt(vtt, fmt="vtt")
        self.assertEqual(
            srt_from_vtt,
            "1\n00:00:00,500 --> 00:00:02,250\nHello & welcome\nLine two\n\n"
            "2\n00:01:02,100 --> 00:01:04,000\n你好，世界\n",
        )

        ttml = (
            '<?xml version="1.0" encoding="utf-8"?>'
            '<tt xmlns="http://www.w3.org/ns/ttml">'
            "<body><div>"
            '<p begin="00:00:01.200" end="00:00:03.000">First<br/>Second</p>'
            '<p begin="4.5s" dur="1500ms"><span>Offset cue</span></p>'
            "</div></body></tt>"
        )
        srt_from_ttml = convert_to_srt(ttml)
        self.assertEqual(
            srt_from_ttml,
            "1\n00:00:01,200 --> 00:00:03,000\nFirst\nSecond\n\n"
            "2\n00:00:04,500 --> 00:00:06,000\nOffset cue\n",
        )

        json3 = json.dumps({
            "events": [
                {"tStartMs": 0, "dDurationMs": 1250, "segs": [{"utf8": "Part "}, {"utf8": "one"}]},
                {"tStartMs": 1500, "segs": [{"utf8": "\n"}]},
                {"tStartMs": 2000, "segs": [{"utf8": "Tail cue"}]},
            ]
        })
        srt_from_json3 = convert_to_srt(json3, fmt="json3")
        self.assertEqual(
            srt_from_json3,
            "1\n00:00:00,000 --> 00:00:01,250\nPart one\n\n"
            "2\n00:00:02,000 --> 00:00:04,000\nTail cue\n",
        )

        bili = json.dumps({"body": [{"from": 0.25, "to": 1.75, "content": "弹幕字幕"}]})
        self.assertEqual(
            convert_to_srt(bili),
            "1\n00:00:00,250 --> 00:00:01,750\n弹幕字幕\n",
        )

        with self.assertRaises(ValueError):
            convert_to_srt("   ")

        xxe_ttml = '<!DOCTYPE tt [<!ENTITY x "boom">]><tt><body><p begin="0s" end="1s">&x;</p></body></tt>'
        with self.assertRaises(ValueError):
            convert_to_srt(xxe_ttml, fmt="ttml")

    def test_to_iso639_2_and_mov_compat(self):
        self.assertEqual(to_iso639_2("zh-Hans"), "zho")
        self.assertEqual(to_iso639_2("zh-Hans", container=".mov"), "chi")
        self.assertEqual(to_iso639_2("en-orig"), "eng")
        self.assertEqual(to_iso639_2("ai-ja"), "jpn")
        self.assertEqual(to_iso639_2("de-DE", container=".mov"), "ger")
        self.assertEqual(to_iso639_2("unknown-xx-zz"), "und")

    def test_save_subtitle_files_non_overwriting_and_sanitizes_lang(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            video = root / "talk.mp4"
            video.write_bytes(b"placeholder")
            vtt_zh = "WEBVTT\n\n00:00:00.000 --> 00:00:01.000\n第一句\n"
            vtt_en = "WEBVTT\n\n00:00:00.000 --> 00:00:01.000\nFirst line\n"
            tracks = [
                SubtitleTrack(lang="zh-Hans", ext="vtt", content=vtt_zh),
                SubtitleTrack(lang="../en", ext="vtt", content=vtt_en),
            ]
            saved = save_subtitle_files(video, tracks, overwrite=False)
            self.assertEqual(saved, [root / "talk.zh-Hans.srt", root / "talk.en.srt"])
            self.assertIn("00:00:00,000 --> 00:00:01,000\n第一句", saved[0].read_text(encoding="utf-8"))

            # Non-overwriting second save keeps first intact and creates -1 sibling
            updated_track = [SubtitleTrack(lang="zh-Hans", ext="vtt", content="WEBVTT\n\n00:00:00.000 --> 00:00:01.000\n新内容\n")]
            saved_2 = save_subtitle_files(video, updated_track, overwrite=False)
            self.assertEqual(saved_2, [root / "talk.zh-Hans-1.srt"])
            self.assertIn("第一句", saved[0].read_text(encoding="utf-8"))
            self.assertIn("新内容", saved_2[0].read_text(encoding="utf-8"))


@unittest.skipUnless(FFMPEG and FFPROBE, "ffmpeg/ffprobe required for real media tests")
class SubtitleEmbedTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.fixture_dir = Path(cls._tmp.name)
        cls.base_mp4 = _make_synthetic_video(cls.fixture_dir / "base.mp4", duration=2.0)
        cls.cover_jpg = _make_synthetic_image(cls.fixture_dir / "cover.jpg", color="green")

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def test_embed_subtitles_into_mp4_mov_mkv_with_language_metadata(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            vtt_tracks = [
                SubtitleTrack(lang="zh-Hans", ext="vtt", content="WEBVTT\n\n00:00:00.000 --> 00:00:01.500\n你好世界\n"),
                SubtitleTrack(lang="en", ext="vtt", content="WEBVTT\n\n00:00:00.000 --> 00:00:01.500\nHello world\n"),
            ]
            cases = [
                (".mp4", "mov_text", ["zho", "eng"]),
                (".mov", "mov_text", ["chi", "eng"]),
                (".mkv", "subrip", ["zho", "eng"]),
            ]
            for ext, expected_codec, expected_langs in cases:
                vid = root / f"movie{ext}"
                subprocess.run(
                    [FFMPEG, "-y", "-v", "error", "-i", str(self.base_mp4), "-c", "copy", str(vid)],
                    check=True,
                )
                srt_paths = save_subtitle_files(vid, vtt_tracks, overwrite=True)
                returned = embed_subtitles_into_video(vid, srt_paths, ffmpeg_bin=FFMPEG)
                self.assertEqual(returned, vid)

                streams = _ffprobe_streams(vid)
                sub_streams = [s for s in streams if s.get("codec_type") == "subtitle"]
                self.assertEqual(len(sub_streams), 2, f"Expected 2 subtitles in {ext}, got {streams}")
                self.assertEqual([s.get("codec_name") for s in sub_streams], [expected_codec, expected_codec])
                self.assertEqual([(s.get("tags") or {}).get("language") for s in sub_streams], expected_langs)

    def test_cover_and_subtitle_embedding_compose_cleanly(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            mp4 = root / "composed.mp4"
            shutil.copyfile(self.base_mp4, mp4)
            embed_cover_into_video(mp4, self.cover_jpg, ffmpeg_bin=FFMPEG)
            srt = root / "composed.zh-Hans.srt"
            srt.write_text("1\n00:00:00,000 --> 00:00:01,500\n双轨测试\n", encoding="utf-8")
            embed_subtitles_into_video(mp4, [(srt, "zh-Hans", "Chinese")], ffmpeg_bin=FFMPEG)

            streams = _ffprobe_streams(mp4)
            attached = [s for s in streams if s.get("codec_type") == "video" and (s.get("disposition") or {}).get("attached_pic") == 1]
            subs = [s for s in streams if s.get("codec_type") == "subtitle"]
            self.assertEqual(len(attached), 1)
            self.assertEqual(len(subs), 1)
            self.assertEqual((subs[0].get("tags") or {}).get("language"), "zho")

    def test_embed_subtitles_preserves_original_on_error(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            mp4 = root / "safe.mp4"
            shutil.copyfile(self.base_mp4, mp4)
            orig_hash = _sha256(mp4)

            with self.assertRaises(FileNotFoundError):
                embed_subtitles_into_video(mp4, [root / "missing.en.srt"], ffmpeg_bin=FFMPEG)
            self.assertEqual(_sha256(mp4), orig_hash)

            bad_srt = root / "bad.en.srt"
            bad_srt.write_text("not a valid srt file at all\n", encoding="utf-8")
            with self.assertRaises(RuntimeError):
                embed_subtitles_into_video(mp4, [bad_srt], ffmpeg_bin=FFMPEG)
            self.assertEqual(_sha256(mp4), orig_hash)


@unittest.skipUnless(FFMPEG and FFPROBE, "ffmpeg/ffprobe required for real media tests")
class GifConversionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.fixture_dir = Path(cls._tmp.name)
        # Moving 480x270 15fps testsrc2 clip (~440KB at full 256-color GIF) so tight budget exercises full ladder.
        cls.moving_mp4 = _make_synthetic_video(
            cls.fixture_dir / "moving.mp4",
            duration=2.0,
            size="480x270",
            rate=15,
            source="testsrc2",
            with_audio=False,
        )

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def test_convert_video_to_gif_enforces_tight_budget_ladder(self):
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "tight.gif"
            result = convert_video_to_gif(
                self.moving_mp4,
                out,
                max_bytes=120_000,
                original_quality=False,
                ffmpeg_bin=FFMPEG,
            )
            self.assertIsInstance(result, GifResult)
            self.assertEqual(result.path, out)
            self.assertTrue(out.is_file())
            self.assertTrue(out.read_bytes().startswith(b"GIF89a"))
            self.assertEqual(result.size_bytes, out.stat().st_size)
            self.assertTrue(result.under_limit)
            self.assertLessEqual(result.size_bytes, 120_000)
            # Ladder stepping must have stepped down colors, fps, and width scale to fit 120KB
            self.assertEqual(result.colors, 64)
            self.assertEqual(result.fps, 10)
            self.assertLess(result.width, 480)

            # Confirm probed GIF stream matches reported width
            streams = _ffprobe_streams(out)
            gif_stream = next(s for s in streams if s.get("codec_type") == "video")
            self.assertEqual(gif_stream.get("codec_name"), "gif")
            self.assertEqual(int(gif_stream["width"]), result.width)

    def test_convert_video_to_gif_generous_budget_keeps_top_quality(self):
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "generous.gif"
            result = convert_video_to_gif(
                self.moving_mp4,
                out,
                max_bytes=1_000_000,
                original_quality=False,
                ffmpeg_bin=FFMPEG,
            )
            self.assertTrue(result.under_limit)
            self.assertEqual(result.colors, 256)
            self.assertEqual(result.fps, 15)
            self.assertEqual(result.width, 480)
            self.assertTrue(out.read_bytes().startswith(b"GIF89a"))

    def test_convert_video_to_gif_original_quality_skips_compression_ladder(self):
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "orig.gif"
            result = convert_video_to_gif(
                self.moving_mp4,
                out,
                max_bytes=120_000,
                original_quality=True,
                ffmpeg_bin=FFMPEG,
            )
            self.assertFalse(result.under_limit)
            self.assertGreater(result.size_bytes, 120_000)
            self.assertEqual(result.colors, 256)
            self.assertEqual(result.width, 480)
            self.assertTrue(out.read_bytes().startswith(b"GIF89a"))

    def test_convert_video_to_gif_unreachable_budget_returns_under_limit_false(self):
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "tiny.gif"
            result = convert_video_to_gif(
                self.moving_mp4,
                out,
                max_bytes=1_000,
                original_quality=False,
                ffmpeg_bin=FFMPEG,
            )
            self.assertFalse(result.under_limit)
            self.assertGreater(result.size_bytes, 1_000)
            self.assertEqual(result.colors, 64)
            self.assertEqual(result.fps, 10)
            self.assertEqual(result.width, 192)
            self.assertTrue(out.read_bytes().startswith(b"GIF89a"))

    def test_convert_video_to_gif_validates_inputs(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            with self.assertRaises(FileNotFoundError):
                convert_video_to_gif(root / "missing.mp4", root / "out.gif", ffmpeg_bin=FFMPEG)
            with self.assertRaises(ValueError):
                convert_video_to_gif(self.moving_mp4, root / "out.gif", max_bytes=0, ffmpeg_bin=FFMPEG)
            with self.assertRaises(ValueError):
                convert_video_to_gif(self.moving_mp4, root, ffmpeg_bin=FFMPEG)


if __name__ == "__main__":
    unittest.main()
