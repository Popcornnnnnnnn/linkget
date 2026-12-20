from pathlib import Path
import shutil
import tempfile
import threading
import unittest

from linkget.ffmpeg_progress import (
    EtaSmoother,
    FfmpegCancelledError,
    FfmpegProgress,
    inject_progress_flags,
    parse_progress_line,
    parse_progress_raw_line,
    run_ffmpeg_with_progress,
)


class FfmpegProgressParserTests(unittest.TestCase):
    def test_parse_progress_line_units_and_na(self):
        self.assertEqual(parse_progress_line("out_time_us", "2500000"), ("out_time_seconds", 2.5))
        # FFmpeg emits microseconds for out_time_ms as well
        self.assertEqual(parse_progress_line("out_time_ms", "1500000"), ("out_time_seconds", 1.5))
        self.assertEqual(parse_progress_line("out_time", "00:01:02.500000"), ("out_time_seconds", 62.5))
        self.assertEqual(parse_progress_line("speed", "2.5x"), ("speed_x", 2.5))
        self.assertEqual(parse_progress_line("speed", "N/A"), ("speed", None))
        self.assertEqual(parse_progress_line("bitrate", "1280.5kbits/s"), ("bitrate_kbps", 1280.5))
        self.assertEqual(parse_progress_line("bitrate", "2.5Mbits/s"), ("bitrate_kbps", 2500.0))
        self.assertEqual(parse_progress_line("bitrate", "500000bits/s"), ("bitrate_kbps", 500.0))
        self.assertEqual(parse_progress_line("progress", "continue"), ("progress", "continue"))
        self.assertEqual(parse_progress_raw_line("progress=end"), ("progress", "end"))
        self.assertIsNone(parse_progress_raw_line("not-a-kv-line"))

    def test_eta_smoother_ema_and_unknown_duration(self):
        smoother = EtaSmoother(alpha=0.5)
        pct1, spd1, eta1 = smoother.update(out_time_seconds=20.0, total_duration_seconds=100.0, reported_speed_x=2.0, now=10.0)
        self.assertEqual(pct1, 20.0)
        self.assertEqual(spd1, 2.0)
        self.assertEqual(eta1, 40.0)  # remaining 80s / 2.0x = 40s

        # EMA speed = 0.5 * 4.0 + 0.5 * 2.0 = 3.0; remaining 40s / 3.0 = 13.33s
        pct2, spd2, eta2 = smoother.update(out_time_seconds=60.0, total_duration_seconds=100.0, reported_speed_x=4.0, now=20.0)
        self.assertEqual(pct2, 60.0)
        self.assertEqual(spd2, 3.0)
        self.assertAlmostEqual(eta2, 13.33, places=2)

        # Done always reports 100.0% and 0.0 ETA
        pct_done, _, eta_done = smoother.update(out_time_seconds=100.0, total_duration_seconds=100.0, reported_speed_x=3.0, now=30.0, done=True)
        self.assertEqual(pct_done, 100.0)
        self.assertEqual(eta_done, 0.0)

        # Unknown total duration returns percent=None and eta=None cleanly
        unknown = EtaSmoother()
        pct_u, spd_u, eta_u = unknown.update(out_time_seconds=5.0, total_duration_seconds=None, reported_speed_x=1.5, now=1.0)
        self.assertIsNone(pct_u)
        self.assertEqual(spd_u, 1.5)
        self.assertIsNone(eta_u)

    def test_inject_progress_flags_is_idempotent(self):
        cmd = inject_progress_flags(["ffmpeg", "-i", "in.mp4", "out.mp4"])
        self.assertIn("-nostdin", cmd)
        self.assertIn("-nostats", cmd)
        self.assertIn("-progress", cmd)
        self.assertEqual(cmd[cmd.index("-progress") + 1], "pipe:1")

        cmd2 = inject_progress_flags(cmd)
        self.assertEqual(cmd2.count("-progress"), 1)
        self.assertEqual(cmd2.count("-nostats"), 1)


class FfmpegProgressExecutionTests(unittest.TestCase):
    def test_real_offline_ffmpeg_transcode_emits_progress_and_completes(self):
        ffmpeg = shutil.which("ffmpeg")
        if not ffmpeg:
            self.skipTest("ffmpeg not available in PATH")

        events: list[FfmpegProgress] = []
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "transcoded.mp4"
            cmd = [
                ffmpeg,
                "-hide_banner",
                "-loglevel",
                "error",
                "-y",
                "-f",
                "lavfi",
                "-i",
                "testsrc=duration=3:size=320x240:rate=30",
                "-f",
                "lavfi",
                "-i",
                "sine=frequency=440:duration=3:sample_rate=44100",
                "-c:v",
                "libx264",
                "-preset",
                "ultrafast",
                "-pix_fmt",
                "yuv420p",
                "-c:a",
                "aac",
                str(out),
            ]
            final = run_ffmpeg_with_progress(
                cmd,
                total_duration_seconds=3.0,
                phase="transcode",
                on_progress=events.append,
                low_priority=True,
            )
            self.assertTrue(out.is_file())
            self.assertGreater(out.stat().st_size, 0)
            self.assertTrue(events)
            self.assertEqual(final.phase, "transcode")
            self.assertTrue(final.done)
            self.assertEqual(final.percent, 100.0)
            self.assertEqual(final.eta_seconds, 0.0)
            self.assertGreater(final.out_time_seconds, 2.0)

    def test_real_offline_ffmpeg_cancellation_stops_promptly(self):
        ffmpeg = shutil.which("ffmpeg")
        if not ffmpeg:
            self.skipTest("ffmpeg not available in PATH")

        cancel = threading.Event()

        def stop_on_first_progress(_prog: FfmpegProgress) -> None:
            cancel.set()

        # Fallback timer in case first progress takes >0.3s
        timer = threading.Timer(0.3, cancel.set)
        timer.start()
        try:
            with tempfile.TemporaryDirectory() as td:
                out = Path(td) / "cancelled.mp4"
                cmd = [
                    ffmpeg,
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    "-y",
                    "-f",
                    "lavfi",
                    "-i",
                    "testsrc=duration=120:size=640x480:rate=30",
                    "-c:v",
                    "libx264",
                    "-preset",
                    "slow",
                    str(out),
                ]
                with self.assertRaises(FfmpegCancelledError):
                    run_ffmpeg_with_progress(
                        cmd,
                        total_duration_seconds=120.0,
                        phase="encode",
                        on_progress=stop_on_first_progress,
                        cancel_event=cancel,
                    )
        finally:
            timer.cancel()

    def test_ffmpeg_failure_raises_runtime_error_and_precancel_raises(self):
        cancel = threading.Event()
        cancel.set()
        with self.assertRaises(FfmpegCancelledError):
            run_ffmpeg_with_progress(["ffmpeg", "-version"], cancel_event=cancel)

        ffmpeg = shutil.which("ffmpeg")
        if not ffmpeg:
            self.skipTest("ffmpeg not available in PATH")
        with self.assertRaises(RuntimeError):
            run_ffmpeg_with_progress([ffmpeg, "-i", "/nonexistent_linkget_input_12345.mp4", "-f", "null", "-"])


if __name__ == "__main__":
    unittest.main()
