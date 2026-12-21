"""Offline unit tests for clean-room Bilibili danmaku XML->ASS, burn, and read digest (G15)."""

from __future__ import annotations

from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest

from linkget.danmaku import (
    DanmakuError,
    DanmakuFilterUnavailableError,
    DanmakuHdrUnsupportedError,
    DanmakuItem,
    DanmakuOptions,
    burn_danmaku_video,
    escape_ass_text,
    escape_ffmpeg_filter_path,
    format_ass_time,
    format_danmaku_for_read,
    parse_bilibili_xml_danmaku,
    probe_video_stream,
    render_danmaku_ass,
    rgb_to_ass_bgr,
    save_danmaku_ass,
)

HAS_FFMPEG = bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))


def _make_synthetic_video(path: Path, *, hdr: bool = False) -> None:
    cmd = [
        "ffmpeg",
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-f",
        "lavfi",
        "-i",
        "color=c=navy:s=320x180:r=24:d=2",
        "-c:v",
        "libx264",
    ]
    if hdr:
        cmd.extend(
            [
                "-pix_fmt",
                "yuv420p10le",
                "-color_trc",
                "smpte2084",
                "-color_primaries",
                "bt2020",
                "-colorspace",
                "bt2020nc",
                "-x264-params",
                "colorprim=bt2020:transfer=smpte2084:colormatrix=bt2020nc",
            ]
        )
    else:
        cmd.extend(["-pix_fmt", "yuv420p"])
    cmd.append(str(path))
    subprocess.run(cmd, check=True, capture_output=True, text=True)


class DanmakuXmlAndAssTests(unittest.TestCase):
    def test_xml_parsing_sorting_and_malformed_skip(self) -> None:
        xml = """<?xml version="1.0" encoding="UTF-8"?>
        <i>
          <d p="12.5,5,25,16711680,1700000002,0,abc,dm2">顶部弹幕</d>
          <d p="bad,1,25,16777215">ignored</d>
          <d p="3.25,1,25,255,1700000001,0,def,dm1">前方高能</d>
          <d p="5.0,4,25,65280,1700000003,0,ghi,dm3">底部吐槽</d>
          <d p="-1.0,1,25,16777215">negative time ignored</d>
          <d p="2.0,1,25,16777215">   </d>
        </i>"""
        items = parse_bilibili_xml_danmaku(xml)
        self.assertEqual([i.dmid for i in items], ["dm1", "dm3", "dm2"])
        self.assertEqual(items[0].time_sec, 3.25)
        self.assertEqual(items[0].color_rgb, 0x0000FF)
        self.assertEqual(items[1].mode, 4)
        self.assertEqual(items[2].mode, 5)
        self.assertEqual(items[2].color_rgb, 0xFF0000)

    def test_xxe_doctype_and_entity_rejected(self) -> None:
        xxe_payloads = [
            '<!DOCTYPE foo [<!ENTITY xxe SYSTEM "file:///etc/passwd">]><i><d p="1,1,25,0">&xxe;</d></i>',
            '<?xml version="1.0"?><!ENTITY test "boom"><i></i>',
        ]
        for xml in xxe_payloads:
            with self.subTest(xml=xml[:30]):
                with self.assertRaises(ValueError):
                    parse_bilibili_xml_danmaku(xml)

        with self.assertRaises(ValueError):
            parse_bilibili_xml_danmaku("<i><unclosed>")

    def test_ass_escaping_bgr_color_and_timestamps(self) -> None:
        self.assertEqual(rgb_to_ass_bgr(0xFF0000), "&H0000FF&")
        self.assertEqual(rgb_to_ass_bgr(0x00FF00), "&H00FF00&")
        self.assertEqual(rgb_to_ass_bgr(0x0000FF), "&HFF0000&")
        self.assertEqual(format_ass_time(0.0), "0:00:00.00")
        self.assertEqual(format_ass_time(59.999), "0:01:00.00")
        self.assertEqual(format_ass_time(3661.25), "1:01:01.25")

        escaped = escape_ass_text("{\\pos(0,0)}hello\\world\nline2")
        self.assertNotIn("{\\pos", escaped)
        self.assertIn("\\{", escaped)
        self.assertIn("\\}", escaped)
        self.assertIn("\\N", escaped)

    def test_lane_anti_overlap_and_area_percent_bounds(self) -> None:
        opts = DanmakuOptions(area_percent=30, width=1920, height=1080)
        max_y = int(1080 * 0.30)  # 324

        items = [
            DanmakuItem(1.0, 1, 25, 0xFFFFFF, 1, "第一条滚动弹幕", "1"),
            DanmakuItem(1.2, 1, 25, 0xFF0000, 2, "第二条滚动弹幕", "2"),
            DanmakuItem(1.4, 1, 25, 0x00FF00, 3, "第三条滚动弹幕", "3"),
            DanmakuItem(1.0, 5, 25, 0x0000FF, 4, "顶部1", "4"),
            DanmakuItem(1.5, 5, 25, 0xFFFFFF, 5, "顶部2", "5"),
            DanmakuItem(1.0, 4, 25, 0xFFFFFF, 6, "底部1", "6"),
            DanmakuItem(1.5, 4, 25, 0xFFFFFF, 7, "底部2", "7"),
        ]
        ass_text = render_danmaku_ass(items, opts)

        scroll_ys = [int(m.group(1)) for m in re.finditer(r"\\move\(-?\d+,(\d+),-?\d+,(\d+)\)", ass_text)]
        self.assertEqual(len(scroll_ys), 3)
        # Simultaneous scrolling items placed on distinct non-overlapping lanes.
        self.assertEqual(len(set(scroll_ys)), 3)
        self.assertTrue(all(0 <= y <= max_y for y in scroll_ys))

        top_ys = [int(m.group(1)) for m in re.finditer(r"\\an8\\pos\(\d+,(\d+)\)", ass_text)]
        self.assertEqual(len(top_ys), 2)
        self.assertEqual(len(set(top_ys)), 2)
        self.assertTrue(all(0 <= y <= max_y for y in top_ys))

        bottom_ys = [int(m.group(1)) for m in re.finditer(r"\\an2\\pos\(\d+,(\d+)\)", ass_text)]
        self.assertEqual(len(bottom_ys), 2)
        self.assertEqual(len(set(bottom_ys)), 2)
        self.assertTrue(all(0 <= y <= max_y for y in bottom_ys))

        # Verify red & blue BGR tags emitted.
        self.assertIn("\\c&H0000FF&", ass_text)
        self.assertIn("\\c&HFF0000&", ass_text)

    def test_options_validation_and_save_ass_atomic(self) -> None:
        with self.assertRaises(ValueError):
            DanmakuOptions(area_percent=5)
        with self.assertRaises(ValueError):
            DanmakuOptions(area_percent=101)
        with self.assertRaises(ValueError):
            DanmakuOptions(opacity=1.5)
        with self.assertRaises(ValueError):
            DanmakuOptions(font_name="Bad,Font")

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            video = root / "clip.mp4"
            video.write_bytes(b"fake")
            items = [DanmakuItem(1.0, 1, 25, 0xFFFFFF, 1, "hi", "1")]
            saved = save_danmaku_ass(items, video)
            self.assertEqual(saved, root / "clip.ass")
            self.assertIn("[Events]", saved.read_text(encoding="utf-8"))

            with self.assertRaises(FileExistsError):
                save_danmaku_ass(items, video, overwrite=False)
            save_danmaku_ass(items, video, overwrite=True)


class DanmakuBurnAndReadTests(unittest.TestCase):
    def test_format_danmaku_for_read_digest(self) -> None:
        items = [
            DanmakuItem(65.2, 5, 25, 0xFFFFFF, 2, "一分钟啦", "2"),
            DanmakuItem(3.0, 1, 25, 0xFFFFFF, 1, "开场打卡", "1"),
            DanmakuItem(120.0, 4, 25, 0xFFFFFF, 3, "结尾撒花", "3"),
        ]
        digest = format_danmaku_for_read(items, max_items=2)
        self.assertEqual(digest["total_count"], 3)
        self.assertEqual(digest["included_count"], 2)
        self.assertTrue(digest["truncated"])
        self.assertEqual(digest["timeline"][0]["timestamp_label"], "00:03")
        self.assertEqual(digest["timeline"][1]["timestamp_label"], "01:05")
        self.assertIn("[00:03]", digest["markdown"])
        self.assertIn("开场打卡", digest["markdown"])

    def test_filter_path_escaping(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tricky = Path(tmp) / "a'b:c[1],d;e.ass"
            tricky.write_text("", encoding="utf-8")
            escaped = escape_ffmpeg_filter_path(tricky)
            self.assertIn("\\'", escaped)
            self.assertIn("\\:", escaped)
            self.assertIn("\\[1\\]", escaped)
            self.assertIn("\\,", escaped)
            self.assertIn("\\;", escaped)

    @unittest.skipUnless(HAS_FFMPEG, "ffmpeg/ffprobe not installed")
    def test_hdr_rejected_and_videotoolbox_fallback_with_real_ffprobe(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            hdr_video = root / "hdr.mp4"
            sdr_video = root / "sdr.mp4"
            ass_file = root / "test.ass"
            _make_synthetic_video(hdr_video, hdr=True)
            _make_synthetic_video(sdr_video, hdr=False)
            ass_file.write_text(
                render_danmaku_ass([DanmakuItem(0.5, 1, 25, 0xFFFFFF, 1, "hello", "1")]),
                encoding="utf-8",
            )

            # Confirm real ffprobe sees HDR transfer on synthetic HDR video.
            self.assertEqual(probe_video_stream(hdr_video)["color_transfer"], "smpte2084")

            # HDR must raise DanmakuHdrUnsupportedError and leave existing output untouched.
            out_hdr = root / "hdr_out.mp4"
            out_hdr.write_bytes(b"KEEP_EXISTING")
            with self.assertRaises(DanmakuHdrUnsupportedError):
                burn_danmaku_video(hdr_video, ass_file, out_hdr)
            self.assertEqual(out_hdr.read_bytes(), b"KEEP_EXISTING")

            # Test VideoToolbox failure -> automatic libx264 fallback + atomic swap + real ffprobe verification.
            seen_encoders: list[str] = []
            seen_vf: list[str] = []

            def fallback_runner(cmd: list[str]) -> subprocess.CompletedProcess[str]:
                enc_idx = cmd.index("-c:v") + 1
                encoder = cmd[enc_idx]
                seen_encoders.append(encoder)
                vf_idx = cmd.index("-vf") + 1
                seen_vf.append(cmd[vf_idx])
                if encoder == "h264_videotoolbox":
                    return subprocess.CompletedProcess(cmd, 1, "", "VideoToolbox unavailable")
                # Produce a real valid 2s MP4 at the temp path via real ffmpeg (libx264)
                # stripping only the -vf ass filter so test works regardless of libass build.
                tmp_out = cmd[-1]
                real_cmd = [
                    "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
                    "-i", str(sdr_video), "-c:v", "libx264", "-pix_fmt", "yuv420p",
                    "-c:a", "copy", "--", tmp_out,
                ]
                return subprocess.run(real_cmd, capture_output=True, text=True)

            out_sdr = root / "sdr_burned.mp4"
            result = burn_danmaku_video(
                sdr_video, ass_file, out_sdr, fps=30, use_videotoolbox=True, runner=fallback_runner
            )
            self.assertEqual(seen_encoders, ["h264_videotoolbox", "libx264"])
            self.assertTrue(seen_vf[0].startswith("ass=filename="))
            self.assertEqual(result.encoder, "libx264")
            self.assertFalse(result.used_videotoolbox)
            self.assertGreater(result.filesize_bytes, 0)
            self.assertAlmostEqual(result.duration_seconds or 0.0, 2.0, delta=0.3)
            # Zero leftover temp files.
            self.assertFalse(any(p.name.endswith(".tmp.mp4") for p in root.iterdir()))

            # Failure across all encoders preserves existing output_path cleanly.
            existing_out = root / "existing.mp4"
            existing_out.write_bytes(b"SAFE_ORIGINAL")
            with self.assertRaises(DanmakuError):
                burn_danmaku_video(
                    sdr_video,
                    ass_file,
                    existing_out,
                    runner=lambda cmd: subprocess.CompletedProcess(cmd, 1, "", "boom"),
                )
            self.assertEqual(existing_out.read_bytes(), b"SAFE_ORIGINAL")

            # Real ffmpeg call without custom runner: succeeds if libass present, else DanmakuFilterUnavailableError.
            real_out = root / "real_burn.mp4"
            try:
                real_res = burn_danmaku_video(sdr_video, ass_file, real_out, use_videotoolbox=False)
                self.assertTrue(real_res.output_path.is_file())
            except DanmakuFilterUnavailableError:
                self.assertFalse(real_out.exists())


if __name__ == "__main__":
    unittest.main()
