import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import unittest

from linkget.live_record import (
    FRAGMENTED_MP4_MOVFLAGS,
    LiveRecordError,
    LiveRecordResult,
    LiveRecordStats,
    LiveRecorder,
    build_live_record_command,
    detect_live_site,
    is_supported_live_site,
)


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


def _ffprobe_info(path: Path) -> dict:
    assert FFPROBE is not None
    res = subprocess.run(
        [FFPROBE, "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)],
        capture_output=True,
        text=True,
        check=True,
    )
    return json.loads(res.stdout)


class LiveSiteAndCommandTests(unittest.TestCase):
    def test_live_site_detection(self):
        self.assertEqual(detect_live_site("https://live.bilibili.com/21452505"), "bilibili")
        self.assertEqual(detect_live_site("https://www.youtube.com/live/jfKfPfyJRdk"), "youtube")
        self.assertEqual(detect_live_site("https://www.youtube.com/@LofiGirl/live"), "youtube")
        self.assertEqual(detect_live_site("https://www.twitch.tv/shroud"), "twitch")

        self.assertTrue(is_supported_live_site("https://live.bilibili.com/123"))
        self.assertTrue(is_supported_live_site("https://twitch.tv/some_streamer"))
        self.assertFalse(is_supported_live_site("https://www.twitch.tv/videos/123456"))
        self.assertFalse(is_supported_live_site("https://www.youtube.com/watch?v=abc"))
        self.assertFalse(is_supported_live_site("https://example.com/live"))
        self.assertFalse(is_supported_live_site("file:///etc/passwd"))

    def test_build_live_record_command_flags_and_validation(self):
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "recording.mp4"
            cmd = build_live_record_command(
                "/opt/homebrew/bin/ffmpeg",
                "https://live.example.com/stream.m3u8",
                out,
                headers={"Referer": "https://live.bilibili.com/", "User-Agent": "LinkGet/1.0"},
                max_duration_seconds=30,
            )
            self.assertIn("-movflags", cmd)
            self.assertEqual(cmd[cmd.index("-movflags") + 1], FRAGMENTED_MP4_MOVFLAGS)
            self.assertIn("-t", cmd)
            self.assertEqual(cmd[cmd.index("-t") + 1], "30")
            self.assertIn("-headers", cmd)
            self.assertIn("Referer: https://live.bilibili.com/\r\n", cmd[cmd.index("-headers") + 1])

            # Reject CRLF header injection, leading-dash stream URLs, bad schemes, bad max_duration
            with self.assertRaises(ValueError):
                build_live_record_command("ffmpeg", "https://live.example.com/a.m3u8", out, headers={"X-Bad": "a\r\nEvil: 1"})
            with self.assertRaises(ValueError):
                build_live_record_command("ffmpeg", "-evil-flag", out)
            with self.assertRaises(ValueError):
                build_live_record_command("ffmpeg", "file:///etc/passwd", out)
            with self.assertRaises(ValueError):
                build_live_record_command("ffmpeg", "https://live.example.com/a.m3u8", out, max_duration_seconds=0)


@unittest.skipUnless(FFMPEG and FFPROBE, "ffmpeg/ffprobe required for real live recording tests")
class LiveRecorderProcessTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.fixture_dir = Path(cls._tmp.name)
        cls.loop_src = cls.fixture_dir / "source_loop.mp4"
        subprocess.run(
            [
                FFMPEG, "-y", "-v", "error",
                "-f", "lavfi", "-i", "testsrc=duration=2:size=320x240:rate=15",
                "-f", "lavfi", "-i", "sine=frequency=440:duration=2",
                "-c:v", "libx264", "-pix_fmt", "yuv420p", "-g", "15",
                "-c:a", "aac",
                str(cls.loop_src),
            ],
            check=True,
            capture_output=True,
            text=True,
        )

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def test_graceful_mid_stream_stop_produces_playable_mp4_and_file_proof(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            output = root / "live_capture.mp4"
            progress_events: list[LiveRecordStats] = []

            recorder = LiveRecorder(
                str(self.loop_src),
                output,
                ffmpeg_bin=FFMPEG,
                on_progress=progress_events.append,
                input_args=("-re", "-stream_loop", "-1"),
            )
            recorder.start()
            self.assertTrue(recorder.is_running)
            time.sleep(1.4)
            result = recorder.stop(timeout=5.0)

            self.assertFalse(recorder.is_running)
            self.assertIsInstance(result, LiveRecordResult)
            self.assertEqual(result.output_path, output)
            self.assertEqual(result.stopped_reason, "user_stop")
            self.assertGreater(result.bytes_written, 0)
            self.assertTrue(output.is_file())
            self.assertIsNotNone(result.proof)
            assert result.proof is not None
            result.proof.verify(fresh=True)
            self.assertTrue(result.proof.created)

            # Confirm playable MP4 via ffprobe
            info = _ffprobe_info(output)
            codec_types = {s.get("codec_type") for s in info["streams"]}
            self.assertIn("video", codec_types)
            self.assertIn("audio", codec_types)
            self.assertGreater(float(info["format"]["duration"]), 0.5)
            self.assertGreaterEqual(len(progress_events), 1)
            # Zero leftover sibling temp files
            self.assertEqual([p.name for p in root.iterdir()], ["live_capture.mp4"])

    def test_max_duration_stops_recording_cleanly(self):
        with tempfile.TemporaryDirectory() as td:
            output = Path(td) / "timed_capture.mp4"
            recorder = LiveRecorder(
                str(self.loop_src),
                output,
                max_duration_seconds=1.5,
                ffmpeg_bin=FFMPEG,
                input_args=("-re", "-stream_loop", "-1"),
            )
            recorder.start()
            result = recorder.wait(timeout=10.0)

            self.assertEqual(result.stopped_reason, "max_duration")
            self.assertTrue(output.is_file())
            self.assertIsNotNone(result.duration_seconds)
            assert result.duration_seconds is not None
            self.assertGreater(result.duration_seconds, 0.8)
            self.assertLess(result.duration_seconds, 3.5)
            assert result.proof is not None
            result.proof.verify(fresh=True)

    def test_output_safety_guards_and_error_cleanup(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            existing = root / "already.mp4"
            existing.write_bytes(b"keep-existing")
            with self.assertRaises(FileExistsError):
                LiveRecorder(str(self.loop_src), existing, ffmpeg_bin=FFMPEG, overwrite=False)
            self.assertEqual(existing.read_bytes(), b"keep-existing")

            with self.assertRaises(ValueError):
                LiveRecorder(str(self.loop_src), root, ffmpeg_bin=FFMPEG)

            # Failing ffmpeg leaves no temp files and raises LiveRecordError
            bad_ffmpeg = root / "fail_ffmpeg.sh"
            bad_ffmpeg.write_text("#!/bin/sh\necho 'stream failed' >&2\nexit 1\n", encoding="utf-8")
            bad_ffmpeg.chmod(0o755)
            out = root / "failed.mp4"
            rec = LiveRecorder(str(self.loop_src), out, ffmpeg_bin=bad_ffmpeg)
            rec.start()
            with self.assertRaises(LiveRecordError):
                rec.wait(timeout=5.0)
            self.assertFalse(out.exists())
            leftovers = [p.name for p in root.iterdir() if p.name.startswith(".linkget-")]
            self.assertEqual(leftovers, [])


if __name__ == "__main__":
    unittest.main()
