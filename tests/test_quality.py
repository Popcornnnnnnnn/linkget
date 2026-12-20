import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from linkget import quality
from linkget.quality import (
    ClipResult,
    FormatOption,
    QualityPreference,
    build_ffmpeg_clip_command,
    build_ytdlp_format_selector,
    format_options_json,
    normalize_formats,
    probe_media_duration,
    run_ffmpeg_clip,
    select_format,
)


def _sample_raw_formats():
    """Realistic multi-codec, multi-resolution yt-dlp format fixture."""
    return [
        # Storyboard / non-media entries that must be filtered out
        {
            "format_id": "sb0",
            "ext": "mhtml",
            "vcodec": "none",
            "acodec": "none",
            "format_note": "storyboard",
        },
        {
            "format_id": "empty",
            "ext": "mp4",
            "vcodec": "none",
            "acodec": "none",
        },
        # 4K / 2160p streams (HDR10, HLG, Dolby Vision, and SDR)
        {
            "format_id": "401_dv",
            "height": 2160,
            "width": 3840,
            "fps": 60,
            "vcodec": "dvh1.05.06",
            "acodec": "none",
            "ext": "mp4",
            "tbr": 22000.0,
            "dynamic_range": "DV",
            "url": "https://cdn.example/401_dv.mp4",
        },
        {
            "format_id": "337_hdr",
            "height": 2160,
            "width": 3840,
            "fps": 60,
            "vcodec": "vp09.02.51.10.01.09.16.09.00",
            "acodec": "none",
            "ext": "webm",
            "tbr": 18000.0,
            "dynamic_range": "HDR10",
            "url": "https://cdn.example/337_hdr.webm",
        },
        {
            "format_id": "401_hlg",
            "height": 2160,
            "width": 3840,
            "fps": 30,
            "vcodec": "hev1.2.4.L150.B0",
            "acodec": "none",
            "ext": "mp4",
            "tbr": 16000.0,
            "color_transfer": "arib-std-b67",
            "url": "https://cdn.example/401_hlg.mp4",
        },
        {
            "format_id": "401_sdr",
            "height": 2160,
            "width": 3840,
            "fps": 30,
            "vcodec": "av01.0.12M.08",
            "acodec": "none",
            "ext": "mp4",
            "tbr": 10000.0,
            "dynamic_range": "SDR",
            "url": "https://cdn.example/401_sdr.mp4",
        },
        {
            "format_id": "313_sdr",
            "height": 2160,
            "width": 3840,
            "fps": 30,
            "vcodec": "vp09.00.51.08",
            "acodec": "none",
            "ext": "webm",
            "tbr": 14000.0,
            "dynamic_range": "SDR",
            "url": "https://cdn.example/313_sdr.webm",
        },
        # 1080p streams across all 4 major codecs
        {
            "format_id": "137",
            "height": 1080,
            "width": 1920,
            "fps": 30,
            "vcodec": "avc1.640028",
            "acodec": "none",
            "ext": "mp4",
            "tbr": 4500.0,
            "filesize": 56_250_000,
            "url": "https://cdn.example/137.mp4",
        },
        {
            "format_id": "30080",
            "height": 1080,
            "width": 1920,
            "fps": 30,
            "vcodec": "hvc1.1.6.L120.90",
            "acodec": "none",
            "ext": "mp4",
            "tbr": 2800.0,
            "filesize_approx": 35_000_000,
            "url": "https://cdn.example/30080.mp4",
        },
        {
            "format_id": "248",
            "height": 1080,
            "width": 1920,
            "fps": 30,
            "vcodec": "vp09.00.40.08",
            "acodec": "none",
            "ext": "webm",
            "tbr": 3200.0,
            "url": "https://cdn.example/248.webm",
        },
        {
            "format_id": "399",
            "height": 1080,
            "width": 1920,
            "fps": 30,
            "vcodec": "av01.0.08M.08",
            "acodec": "none",
            "ext": "mp4",
            "tbr": 1900.0,
            "url": "https://cdn.example/399.mp4",
        },
        # 720p & 480p streams
        {
            "format_id": "22",
            "height": 720,
            "width": 1280,
            "fps": 30,
            "vcodec": "avc1.64001F",
            "acodec": "mp4a.40.2",
            "ext": "mp4",
            "tbr": 2200.0,
            "url": "https://cdn.example/22.mp4",
        },
        {
            "format_id": "398",
            "height": 720,
            "width": 1280,
            "fps": 30,
            "vcodec": "av01.0.05M.08",
            "acodec": "none",
            "ext": "mp4",
            "tbr": 950.0,
            "url": "https://cdn.example/398.mp4",
        },
        {
            "format_id": "135",
            "height": 480,
            "width": 854,
            "fps": 30,
            "vcodec": "avc1.4d401f",
            "acodec": "none",
            "ext": "mp4",
            "tbr": 900.0,
            "url": "https://cdn.example/135.mp4",
        },
        # Audio-only streams
        {
            "format_id": "140",
            "vcodec": "none",
            "acodec": "mp4a.40.2",
            "ext": "m4a",
            "abr": 128.0,
            "url": "https://cdn.example/140.m4a",
        },
        {
            "format_id": "251",
            "vcodec": "none",
            "acodec": "opus",
            "ext": "webm",
            "abr": 160.0,
            "url": "https://cdn.example/251.webm",
        },
        {
            "format_id": "flac1",
            "vcodec": "none",
            "acodec": "flac",
            "ext": "flac",
            "abr": 920.0,
            "url": "https://cdn.example/flac1.flac",
        },
    ]


class QualityPreferenceTests(unittest.TestCase):
    def test_presets_and_aliases_normalize_cleanly(self):
        self.assertEqual(QualityPreference().quality, "best")
        self.assertEqual(QualityPreference().codec, "compat")
        self.assertTrue(QualityPreference().allow_hdr)

        p4k = QualityPreference(quality="4K", codec="HEVC", allow_hdr=False)
        self.assertEqual(p4k.quality, "4k")
        self.assertEqual(p4k.target_height, 2160)
        self.assertEqual(p4k.codec, "h265")
        self.assertFalse(p4k.allow_hdr)
        self.assertFalse(p4k.is_exact_format_id)

        p2160 = QualityPreference(quality="2160P", codec="avc1")
        self.assertEqual(p2160.target_height, 2160)
        self.assertEqual(p2160.codec, "h264")

        exact = QualityPreference(quality="CustomFormat_137", codec="vp09")
        self.assertTrue(exact.is_exact_format_id)
        self.assertEqual(exact.quality, "CustomFormat_137")
        self.assertEqual(exact.codec, "vp9")

        audio = QualityPreference(quality="AUDIO", codec="av01")
        self.assertTrue(audio.is_audio)
        self.assertEqual(audio.codec, "av1")

    def test_invalid_preference_values_raise(self):
        with self.assertRaises(ValueError):
            QualityPreference(quality="   ")
        with self.assertRaises(ValueError):
            QualityPreference(codec="mpeg2")
        with self.assertRaises(ValueError):
            QualityPreference(codec="")
        # Flag injection, whitespace, and control-char guards on exact format_id / quality
        for bad_quality in ("-f", "--exec", "137 --exec", "137\t140", "137\n140", "1080p\x00"):
            with self.subTest(bad_quality=bad_quality):
                with self.assertRaises(ValueError):
                    QualityPreference(quality=bad_quality)


class NormalizeFormatsTests(unittest.TestCase):
    def test_mixed_codecs_hdr_dv_and_size_estimation(self):
        options = normalize_formats(_sample_raw_formats(), duration=100.0)
        by_id = {opt.format_id: opt for opt in options}

        # Storyboard and empty entries filtered out
        self.assertNotIn("sb0", by_id)
        self.assertNotIn("empty", by_id)

        # Codec normalization
        self.assertEqual(by_id["137"].vcodec, "h264")
        self.assertEqual(by_id["30080"].vcodec, "h265")
        self.assertEqual(by_id["401_hlg"].vcodec, "h265")
        self.assertEqual(by_id["401_dv"].vcodec, "h265")
        self.assertEqual(by_id["399"].vcodec, "av1")
        self.assertEqual(by_id["248"].vcodec, "vp9")
        self.assertEqual(by_id["337_hdr"].vcodec, "vp9")
        self.assertEqual(by_id["140"].acodec, "aac")
        self.assertEqual(by_id["251"].acodec, "opus")
        self.assertEqual(by_id["flac1"].acodec, "flac")

        # HDR10, HLG, Dolby Vision vs SDR detection
        self.assertTrue(by_id["401_dv"].is_hdr)
        self.assertTrue(by_id["401_dv"].is_dolby_vision)
        self.assertTrue(by_id["337_hdr"].is_hdr)
        self.assertFalse(by_id["337_hdr"].is_dolby_vision)
        self.assertTrue(by_id["401_hlg"].is_hdr)
        self.assertFalse(by_id["401_hlg"].is_dolby_vision)
        self.assertFalse(by_id["401_sdr"].is_hdr)
        self.assertFalse(by_id["313_sdr"].is_hdr)
        self.assertFalse(by_id["137"].is_hdr)

        # Audio-only detection
        self.assertTrue(by_id["140"].is_audio_only)
        self.assertTrue(by_id["251"].is_audio_only)
        self.assertFalse(by_id["22"].is_audio_only)
        self.assertEqual(by_id["22"].acodec, "aac")

        # Exact filesize, filesize_approx, and bitrate * duration estimation
        self.assertEqual(by_id["137"].filesize_bytes, 56_250_000)
        self.assertEqual(by_id["137"].estimated_bytes, 56_250_000)

        self.assertIsNone(by_id["30080"].filesize_bytes)
        self.assertEqual(by_id["30080"].estimated_bytes, 35_000_000)

        # 399 has tbr=1900 kbps, duration=100s => 1900 * 1000 / 8 * 100 = 23_750_000 bytes
        self.assertIsNone(by_id["399"].filesize_bytes)
        self.assertEqual(by_id["399"].estimated_bytes, 23_750_000)

        # Labels and source URLs populated
        self.assertIn("2160p60 DV", by_id["401_dv"].label)
        self.assertIn("2160p60 HDR", by_id["337_hdr"].label)
        self.assertIn("1080p", by_id["137"].label)
        self.assertIn("Audio", by_id["251"].label)
        self.assertEqual(by_id["137"].source_url, "https://cdn.example/137.mp4")

    def test_accepts_full_info_dict_and_cicp_hdr_detection(self):
        info = {
            "duration": 60,
            "formats": [
                {
                    "format_id": "av1_pq",
                    "resolution": "3840x2160",
                    "vcodec": "av01.0.12M.10.0.110.09.16.09.0",
                    "acodec": "none",
                    "ext": "mp4",
                    "vbr": 8000,
                },
                {
                    "format_id": "vp9_10bit_sdr",
                    "resolution": "1920x1080",
                    "vcodec": "vp09.02.41.10.01.01.01.01.00",
                    "acodec": "none",
                    "ext": "webm",
                    "vbr": 2000,
                },
                {
                    "format_id": "dav1_dv",
                    "format_note": "2160p Dolby Vision",
                    "vcodec": "dav1.10.08",
                    "acodec": "none",
                    "ext": "mp4",
                    "vbr": 9000,
                },
                {
                    "format_id": "hlg_note",
                    "format_note": "1080p HLG",
                    "vcodec": "hvc1.2.4.L120.90",
                    "acodec": "none",
                    "ext": "mp4",
                    "tbr": float("nan"),
                    "height": True,
                },
            ],
        }
        options = normalize_formats(info)
        by_id = {opt.format_id: opt for opt in options}

        self.assertEqual(by_id["av1_pq"].width, 3840)
        self.assertEqual(by_id["av1_pq"].height, 2160)
        self.assertTrue(by_id["av1_pq"].is_hdr)
        self.assertFalse(by_id["av1_pq"].is_dolby_vision)
        # 8000 kbps * 60s / 8 * 1000 = 60_000_000
        self.assertEqual(by_id["av1_pq"].estimated_bytes, 60_000_000)

        # Explicit BT.709 transfer (01) in vp09.02 should remain SDR
        self.assertFalse(by_id["vp9_10bit_sdr"].is_hdr)

        self.assertEqual(by_id["dav1_dv"].vcodec, "av1")
        self.assertTrue(by_id["dav1_dv"].is_dolby_vision)
        self.assertTrue(by_id["dav1_dv"].is_hdr)
        self.assertEqual(by_id["dav1_dv"].height, 2160)

        # NaN bitrate and bool height safely ignored; height parsed from format_note
        self.assertTrue(by_id["hlg_note"].is_hdr)
        self.assertIsNone(by_id["hlg_note"].bitrate_kbps)
        self.assertEqual(by_id["hlg_note"].height, 1080)

    def test_format_options_json_is_serializable(self):
        options = normalize_formats(_sample_raw_formats(), duration=60.0)
        payload = format_options_json(options)
        encoded = json.dumps(payload)
        decoded = json.loads(encoded)

        self.assertEqual(len(decoded), len(options))
        required_keys = {
            "format_id",
            "label",
            "height",
            "width",
            "resolution",
            "fps",
            "vcodec",
            "acodec",
            "container",
            "bitrate_kbps",
            "filesize_bytes",
            "estimated_bytes",
            "is_hdr",
            "is_dolby_vision",
            "is_audio_only",
            "source_url",
        }
        self.assertTrue(required_keys.issubset(decoded[0].keys()))
        audio_rows = [row for row in decoded if row["is_audio_only"]]
        self.assertTrue(all(row["resolution"] == "audio" for row in audio_rows))


class SelectFormatTests(unittest.TestCase):
    def setUp(self):
        self.options = normalize_formats(_sample_raw_formats(), duration=100.0)

    def test_codec_preference_modes_at_1080p(self):
        compat = select_format(self.options, QualityPreference(quality="1080p", codec="compat"))
        self.assertEqual(compat.format_id, "137")  # H.264

        size = select_format(self.options, QualityPreference(quality="1080p", codec="size"))
        self.assertEqual(size.format_id, "399")  # AV1 smallest

        best_q = select_format(self.options, QualityPreference(quality="1080p", codec="quality"))
        self.assertEqual(best_q.format_id, "137")  # Highest bitrate at 1080p (4500 kbps)

    def test_explicit_codec_selection(self):
        self.assertEqual(select_format(self.options, QualityPreference(quality="1080p", codec="h264")).format_id, "137")
        self.assertEqual(select_format(self.options, QualityPreference(quality="1080p", codec="h265")).format_id, "30080")
        self.assertEqual(select_format(self.options, QualityPreference(quality="1080p", codec="vp9")).format_id, "248")
        self.assertEqual(select_format(self.options, QualityPreference(quality="1080p", codec="av1")).format_id, "399")

    def test_height_caps_4k_1080p_720p_and_below_min_fallback(self):
        best_4k = select_format(self.options, QualityPreference(quality="4k", codec="quality"))
        self.assertEqual(best_4k.format_id, "401_dv")

        cap_720_compat = select_format(self.options, QualityPreference(quality="720p", codec="compat"))
        self.assertEqual(cap_720_compat.format_id, "22")

        cap_720_size = select_format(self.options, QualityPreference(quality="720p", codec="size"))
        self.assertEqual(cap_720_size.format_id, "398")

        # 360p cap when lowest available is 480p falls back to lowest available (480p)
        cap_360 = select_format(self.options, QualityPreference(quality="360p", codec="quality"))
        self.assertEqual(cap_360.format_id, "135")

    def test_no_hdr_filtering_excludes_hdr10_hlg_and_dolby_vision(self):
        sdr_4k = select_format(self.options, QualityPreference(quality="4k", codec="quality", allow_hdr=False))
        self.assertEqual(sdr_4k.format_id, "313_sdr")
        self.assertFalse(sdr_4k.is_hdr)
        self.assertFalse(sdr_4k.is_dolby_vision)

        sdr_size = select_format(self.options, QualityPreference(quality="4k", codec="size", allow_hdr=False))
        self.assertEqual(sdr_size.format_id, "401_sdr")
        self.assertFalse(sdr_size.is_hdr)

        # When only HDR formats exist, allow_hdr=False returns None
        hdr_only = [opt for opt in self.options if opt.is_hdr]
        self.assertIsNone(select_format(hdr_only, QualityPreference(quality="best", codec="quality", allow_hdr=False)))

    def test_audio_only_selection_and_muxed_fallback(self):
        audio_compat = select_format(self.options, QualityPreference(quality="audio", codec="compat"))
        self.assertEqual(audio_compat.format_id, "140")

        audio_size = select_format(self.options, QualityPreference(quality="audio", codec="size"))
        self.assertEqual(audio_size.format_id, "251")

        audio_quality = select_format(self.options, QualityPreference(quality="audio", codec="quality"))
        self.assertEqual(audio_quality.format_id, "flac1")

        # Fallback to muxed audio stream when no audio-only stream is present
        muxed_only = [opt for opt in self.options if opt.format_id in {"137", "22"}]
        self.assertEqual(select_format(muxed_only, QualityPreference(quality="audio")).format_id, "22")

    def test_exact_format_id_selection(self):
        exact = select_format(self.options, QualityPreference(quality="401_dv", allow_hdr=False))
        self.assertEqual(exact.format_id, "401_dv")

        exact_audio = select_format(self.options, QualityPreference(quality="251"))
        self.assertEqual(exact_audio.format_id, "251")

        self.assertIsNone(select_format(self.options, QualityPreference(quality="does-not-exist")))

    def test_size_mode_preserves_highest_resolution_over_lower_res_av1(self):
        # Real YouTube case: 1080p only has VP9/H.264 while 360p has AV1.
        # Size mode must pick the most efficient 1080p stream (VP9), not drop to 360p AV1.
        mixed = normalize_formats(
            [
                {"format_id": "137", "height": 1080, "width": 1920, "vcodec": "avc1.640028", "ext": "mp4", "tbr": 4500.0},
                {"format_id": "248", "height": 1080, "width": 1920, "vcodec": "vp09.00.40.08", "ext": "webm", "tbr": 2800.0},
                {"format_id": "396", "height": 360, "width": 640, "vcodec": "av01.0.01M.08", "ext": "mp4", "tbr": 450.0},
            ]
        )
        chosen = select_format(mixed, QualityPreference(quality="1080p", codec="size"))
        self.assertEqual(chosen.format_id, "248")

    def test_fallback_when_preferred_codec_absent(self):
        # Only H.264 and VP9 at 1080p — request AV1 -> falls back to VP9; request H.265 -> falls back to H.264
        subset = [opt for opt in self.options if opt.format_id in {"137", "248"}]
        av1_fallback = select_format(subset, QualityPreference(quality="1080p", codec="av1"))
        self.assertEqual(av1_fallback.format_id, "248")

        h265_fallback = select_format(subset, QualityPreference(quality="1080p", codec="h265"))
        self.assertEqual(h265_fallback.format_id, "137")

    def test_empty_and_missing_inputs(self):
        self.assertEqual(normalize_formats(None), [])
        self.assertEqual(normalize_formats([]), [])
        self.assertEqual(normalize_formats({"formats": []}), [])
        self.assertIsNone(select_format([]))
        self.assertIsNone(select_format([], QualityPreference(quality="1080p", codec="compat")))
        self.assertIsNone(select_format([FormatOption(format_id="140", acodec="aac", is_audio_only=True)], QualityPreference(quality="1080p")))

    def test_selection_is_deterministic_regardless_of_input_order(self):
        reversed_options = list(reversed(self.options))
        for pref in (
            QualityPreference(quality="best", codec="compat"),
            QualityPreference(quality="best", codec="size"),
            QualityPreference(quality="best", codec="quality"),
            QualityPreference(quality="1080p", codec="compat"),
            QualityPreference(quality="4k", codec="quality", allow_hdr=False),
            QualityPreference(quality="audio", codec="compat"),
        ):
            self.assertEqual(
                select_format(self.options, pref).format_id,
                select_format(reversed_options, pref).format_id,
            )


class YtdlpFormatSelectorTests(unittest.TestCase):
    def test_compat_selector_prioritizes_h264_then_h265_with_height_and_no_hdr(self):
        expr = build_ytdlp_format_selector(QualityPreference(quality="1080p", codec="compat", allow_hdr=False))
        branches = expr.split("/")
        self.assertTrue(branches[0].startswith("bv*[vcodec^=avc1][height<=1080][dynamic_range?=SDR]"))
        self.assertIn("ba[ext=m4a]", branches[0])
        self.assertIn("vcodec!~='^(dvh1|dvhe|dav1", branches[0])
        # H.265 appears after H.264
        h264_idx = next(i for i, b in enumerate(branches) if "vcodec^=avc1" in b)
        h265_idx = next(i for i, b in enumerate(branches) if "hvc1|hev1" in b)
        self.assertLess(h264_idx, h265_idx)
        # Generic fallback exists at the end
        self.assertTrue(branches[-1].startswith("b[height<=1080]"))

    def test_size_selector_prioritizes_av1_h265_vp9(self):
        expr = build_ytdlp_format_selector(QualityPreference(quality="720p", codec="size"))
        branches = expr.split("/")
        av1_idx = next(i for i, b in enumerate(branches) if "vcodec^=av01" in b)
        h265_idx = next(i for i, b in enumerate(branches) if "hvc1|hev1" in b)
        vp9_idx = next(i for i, b in enumerate(branches) if "vp0?9" in b)
        self.assertLess(av1_idx, h265_idx)
        self.assertLess(h265_idx, vp9_idx)
        self.assertTrue(all("[height<=720]" in b for b in branches))

    def test_quality_explicit_audio_and_exact_selectors(self):
        q_expr = build_ytdlp_format_selector(QualityPreference(quality="4k", codec="quality"))
        self.assertEqual(q_expr, "bv*[height<=2160]+ba/b[height<=2160]")

        q_no_hdr = build_ytdlp_format_selector(QualityPreference(quality="best", codec="quality", allow_hdr=False))
        self.assertIn("[dynamic_range?=SDR]", q_no_hdr)
        self.assertNotIn("height<=", q_no_hdr)

        av1_expr = build_ytdlp_format_selector(QualityPreference(quality="1080p", codec="av1"))
        self.assertTrue(av1_expr.startswith("bv*[vcodec^=av01][height<=1080]+ba/"))
        self.assertTrue(av1_expr.endswith("/bv*[height<=1080]+ba/b[height<=1080]"))

        h264_expr = build_ytdlp_format_selector(QualityPreference(quality="1080p", codec="h264"))
        self.assertTrue(h264_expr.startswith("bv*[vcodec^=avc1][height<=1080]+ba[ext=m4a]/"))

        h265_expr = build_ytdlp_format_selector(QualityPreference(quality="4k", codec="h265"))
        self.assertTrue(h265_expr.startswith("bv*[vcodec~='^(hvc1|hev1)'][height<=2160]+ba[ext=m4a]/"))

        vp9_expr = build_ytdlp_format_selector(QualityPreference(quality="1440p", codec="vp9"))
        self.assertTrue(vp9_expr.startswith("bv*[vcodec~='^vp0?9'][height<=1440]+ba/"))

        self.assertEqual(build_ytdlp_format_selector(QualityPreference(quality="audio", codec="compat")), "ba[ext=m4a]/ba[acodec^=mp4a]/ba/b")
        self.assertEqual(build_ytdlp_format_selector(QualityPreference(quality="audio", codec="size")), "ba[acodec^=opus]/ba[ext=m4a]/ba/b")
        self.assertEqual(build_ytdlp_format_selector(QualityPreference(quality="audio", codec="quality")), "ba[acodec=flac]/ba/b")
        self.assertEqual(build_ytdlp_format_selector(QualityPreference(quality="137+140")), "137+140")


class ClipCommandAndExecutionTests(unittest.TestCase):
    def test_fast_copy_command_construction(self):
        cmd = build_ffmpeg_clip_command(
            "/opt/homebrew/bin/ffmpeg",
            "in.mp4",
            "out.mp4",
            1.2,
            2.7,
            accurate=False,
        )
        self.assertEqual(cmd[0], "/opt/homebrew/bin/ffmpeg")
        ss_idx = cmd.index("-ss")
        i_idx = cmd.index("-i")
        self.assertLess(ss_idx, i_idx)  # Input seeking for fast stream-copy
        self.assertEqual(cmd[ss_idx + 1], "1.200")
        t_idx = cmd.index("-t")
        self.assertEqual(cmd[t_idx + 1], "1.500")
        c_idx = cmd.index("-c")
        self.assertEqual(cmd[c_idx + 1], "copy")
        self.assertNotIn("-c:v", cmd)
        self.assertEqual(cmd[-1], "out.mp4")

    def test_accurate_libx264_and_videotoolbox_command_construction(self):
        cmd = build_ffmpeg_clip_command(
            "ffmpeg",
            "in.mp4",
            "out.mp4",
            1.2,
            2.7,
            accurate=True,
        )
        i_idx = cmd.index("-i")
        ss_idx = cmd.index("-ss")
        self.assertGreater(ss_idx, i_idx)  # Frame-accurate post-decode seek
        self.assertEqual(cmd[ss_idx + 1], "1.200")
        self.assertEqual(cmd[cmd.index("-t") + 1], "1.500")
        self.assertEqual(cmd[cmd.index("-c:v") + 1], "libx264")
        self.assertIn("-crf", cmd)
        self.assertEqual(cmd[cmd.index("-c:a") + 1], "aac")
        self.assertEqual(cmd[cmd.index("-movflags") + 1], "+faststart")

        # Large offset uses hybrid pre-seek + fine post-decode seek
        cmd_long = build_ffmpeg_clip_command("ffmpeg", "in.mp4", "out.mp4", 65.5, 70.0, accurate=True)
        ss_positions = [idx for idx, tok in enumerate(cmd_long) if tok == "-ss"]
        self.assertEqual(len(ss_positions), 2)
        self.assertLess(ss_positions[0], cmd_long.index("-i"))
        self.assertGreater(ss_positions[1], cmd_long.index("-i"))
        self.assertEqual(cmd_long[ss_positions[0] + 1], "60.500")
        self.assertEqual(cmd_long[ss_positions[1] + 1], "5.000")
        self.assertEqual(cmd_long[cmd_long.index("-t") + 1], "4.500")

        # macOS hardware VideoToolbox encoder omits libx264-only flags
        vt_cmd = build_ffmpeg_clip_command(
            "ffmpeg",
            "in.mp4",
            "out.mp4",
            1.0,
            2.5,
            accurate=True,
            video_codec="h264_videotoolbox",
            audio_codec="aac",
        )
        self.assertEqual(vt_cmd[vt_cmd.index("-c:v") + 1], "h264_videotoolbox")
        self.assertIn("-q:v", vt_cmd)
        self.assertNotIn("-crf", vt_cmd)
        self.assertNotIn("-preset", vt_cmd)
        self.assertEqual(vt_cmd[vt_cmd.index("-movflags") + 1], "+faststart")

        # Non-MP4 container skips -movflags +faststart
        webm_cmd = build_ffmpeg_clip_command(
            "ffmpeg", "in.webm", "out.webm", 0.5, 2.0, accurate=True, video_codec="libvpx-vp9", audio_codec="libopus"
        )
        self.assertNotIn("-movflags", webm_cmd)

    def test_clip_command_validation_errors(self):
        with self.assertRaises(ValueError):
            build_ffmpeg_clip_command("ffmpeg", "in.mp4", "out.mp4", -0.5, 2.0)
        with self.assertRaises(ValueError):
            build_ffmpeg_clip_command("ffmpeg", "in.mp4", "out.mp4", 3.0, 3.0)
        with self.assertRaises(ValueError):
            build_ffmpeg_clip_command("ffmpeg", "in.mp4", "out.mp4", 3.0, 2.0)
        with self.assertRaises(ValueError):
            build_ffmpeg_clip_command("ffmpeg", "in.mp4", "out.mp4", float("nan"), 2.0)
        with self.assertRaises(ValueError):
            build_ffmpeg_clip_command("ffmpeg", "in.mp4", "out.mp4", True, 2.0)
        with self.assertRaises(ValueError):
            build_ffmpeg_clip_command("", "in.mp4", "out.mp4", 0.0, 1.0)
        # Reject flag injection, whitespace, or control chars in video_codec / audio_codec
        for bad_codec in ("-filter_complex", "--help", "libx264 -y", "aac\n", "libx264\x00", ""):
            with self.subTest(bad_codec=bad_codec):
                with self.assertRaises(ValueError):
                    build_ffmpeg_clip_command("ffmpeg", "in.mp4", "out.mp4", 0.0, 1.0, accurate=True, video_codec=bad_codec)
                with self.assertRaises(ValueError):
                    build_ffmpeg_clip_command("ffmpeg", "in.mp4", "out.mp4", 0.0, 1.0, accurate=True, audio_codec=bad_codec)
                with self.assertRaises(ValueError):
                    build_ffmpeg_clip_command("ffmpeg", "in.mp4", "out.mp4", 0.0, 1.0, accurate=False, video_codec=bad_codec)

    def test_run_ffmpeg_clip_real_offline_accurate_and_fast(self):
        ffmpeg = shutil.which("ffmpeg")
        ffprobe = shutil.which("ffprobe")
        if not ffmpeg or not ffprobe:
            self.skipTest("ffmpeg/ffprobe not available in PATH")

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            src = root / "synthetic_4s.mp4"
            # Generate a 4-second synthetic testsrc + sine MP4 with sparse 2s keyframes (-g 60 at 30fps)
            gen = subprocess.run(
                [
                    ffmpeg,
                    "-nostdin",
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    "-y",
                    "-f",
                    "lavfi",
                    "-i",
                    "testsrc=duration=4:size=320x240:rate=30",
                    "-f",
                    "lavfi",
                    "-i",
                    "sine=frequency=440:duration=4:sample_rate=44100",
                    "-c:v",
                    "libx264",
                    "-preset",
                    "ultrafast",
                    "-pix_fmt",
                    "yuv420p",
                    "-g",
                    "60",
                    "-keyint_min",
                    "60",
                    "-sc_threshold",
                    "0",
                    "-c:a",
                    "aac",
                    "-b:a",
                    "128k",
                    str(src),
                ],
                capture_output=True,
                text=True,
                timeout=60,
                stdin=subprocess.DEVNULL,
            )
            self.assertEqual(gen.returncode, 0, msg=gen.stderr)
            src_dur = probe_media_duration(ffprobe, src)
            self.assertIsNotNone(src_dur)
            self.assertAlmostEqual(src_dur, 4.0, delta=0.15)

            # Accurate clip [1.2, 2.7] -> expected 1.50s within tight tolerance
            accurate_out = root / "clip_accurate.mp4"
            res = run_ffmpeg_clip(
                ffmpeg,
                src,
                accurate_out,
                1.2,
                2.7,
                accurate=True,
                ffprobe_bin=ffprobe,
            )
            self.assertIsInstance(res, ClipResult)
            self.assertTrue(res.accurate)
            self.assertTrue(accurate_out.is_file())
            self.assertGreater(res.filesize_bytes, 0)
            self.assertAlmostEqual(res.duration_seconds, 1.5, delta=0.05)

            # Fast stream-copy clip also succeeds and passes ffprobe verification
            fast_out = root / "clip_fast.mp4"
            fast_res = run_ffmpeg_clip(
                ffmpeg,
                src,
                fast_out,
                1.2,
                2.7,
                accurate=False,
                ffprobe_bin=ffprobe,
            )
            self.assertFalse(fast_res.accurate)
            self.assertTrue(fast_out.is_file())
            self.assertGreater(fast_res.duration_seconds, 0.0)
            # Sparse 2s keyframes cause stream-copy to overshoot while accurate hits 1.5s tightly
            self.assertLess(abs(res.duration_seconds - 1.5), abs(fast_res.duration_seconds - 1.5))

    def test_run_ffmpeg_clip_error_guards(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            missing = root / "missing.mp4"
            out = root / "out.mp4"
            with self.assertRaises(FileNotFoundError):
                run_ffmpeg_clip("ffmpeg", missing, out, 0.0, 1.0)

            src = root / "src.mp4"
            src.write_bytes(b"placeholder")
            with self.assertRaises(ValueError):
                run_ffmpeg_clip("ffmpeg", src, src, 0.0, 1.0)

            link = root / "link.mp4"
            link.symlink_to(out)
            with self.assertRaises(ValueError):
                run_ffmpeg_clip("ffmpeg", src, link, 0.0, 1.0)

            out_dir = root / "existing_dir"
            out_dir.mkdir()
            with self.assertRaisesRegex(ValueError, "directory"):
                run_ffmpeg_clip("ffmpeg", src, out_dir, 0.0, 1.0)

            with patch.object(quality, "_resolve_ffprobe", return_value=None):
                with self.assertRaisesRegex(RuntimeError, "ffprobe"):
                    run_ffmpeg_clip("ffmpeg", src, out, 0.0, 1.0)

            # Pre-existing dest file must remain untouched when ffmpeg fails, with temp file cleaned up
            sentinel = b"existing-precious-data"
            out.write_bytes(sentinel)
            fake_fail = subprocess.CompletedProcess(["ffmpeg"], 1, "", "mock failure detail\n")
            with patch.object(quality, "_resolve_ffprobe", return_value="/usr/bin/ffprobe"), patch.object(
                quality, "run_process", return_value=fake_fail
            ):
                with self.assertRaisesRegex(RuntimeError, "mock failure detail"):
                    run_ffmpeg_clip("ffmpeg", src, out, 0.0, 1.0)
                self.assertEqual(out.read_bytes(), sentinel)
                self.assertEqual(list(root.glob(".*.tmp*")), [])

            # Pre-existing dest file must also remain untouched when ffprobe rejects zero/unreadable duration
            def fake_write_corrupt(cmd, **kwargs):
                Path(cmd[-1]).write_bytes(b"corrupt-partial")
                return subprocess.CompletedProcess(cmd, 0, "", "")

            with patch.object(quality, "_resolve_ffprobe", return_value="/usr/bin/ffprobe"), patch.object(
                quality, "run_process", side_effect=fake_write_corrupt
            ), patch.object(quality, "probe_media_duration", return_value=None):
                with self.assertRaisesRegex(RuntimeError, "zero or unreadable duration"):
                    run_ffmpeg_clip("ffmpeg", src, out, 0.0, 1.0)
                self.assertEqual(out.read_bytes(), sentinel)
                self.assertEqual(list(root.glob(".*.tmp*")), [])


if __name__ == "__main__":
    unittest.main()
