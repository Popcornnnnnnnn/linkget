import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from linkget import commands_wave2 as commands, inspect_url


class LibraryCovers(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        home = patch.dict(os.environ, LINKGET_HOME=directory.name)
        home.start()
        self.addCleanup(home.stop)

    def test_stage_can_disappear_before_record_and_delete(self):
        stage = self.root / "sample.jpg"
        stage.write_bytes(b"original" * 8)
        jpeg = b"\xff\xd8thumbnail\xff\xd9"
        with patch.object(subprocess, "run", return_value=subprocess.CompletedProcess([], 0, jpeg)):
            cover = commands.capture_library_cover([stage], [], lambda _: "ffmpeg")
        self.assertEqual(stage.read_bytes(), b"original" * 8)
        stage.unlink()
        commands.record_download_best_effort("https://example.org/a", cover=cover)
        with commands.open_library_db() as db:
            path = Path(db.get_item_detail(1)["cover_path"])
            self.assertEqual(path.read_bytes(), jpeg)
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            self.assertEqual(path.parent.stat().st_mode & 0o777, 0o700)
            self.assertTrue(db.delete_item(1))
            self.assertFalse(path.exists())
            self.assertIsNone(db.get_item_detail(1))

    def test_failure_and_timeout_are_nonfatal(self):
        source = self.root / "sample.mp4"
        source.write_bytes(b"sample" * 8)
        for error in (OSError(), subprocess.TimeoutExpired("ffmpeg", 1)):
            with patch.object(subprocess, "run", side_effect=error) as run:
                self.assertIsNone(commands.capture_library_cover([source], [{"duration": 10}], lambda _: "ffmpeg"))
                self.assertIn("-ss", run.call_args.args[0])
                self.assertLess(run.call_args.kwargs["timeout"], 2)
        (self.root / "covers").symlink_to(self.root)
        commands.record_download_best_effort("https://example.org/b", cover=b"jpeg")
        with commands.open_library_db() as db:
            self.assertIsNone(db.get_item_detail(1)["cover_path"])
        self.assertFalse(list(self.root.glob("*.jpg")))

    @unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg unavailable")
    def test_downscale_and_video_frame(self):
        for name in ("photo.png", "clip.mp4"):
            path = self.root / name
            subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i",
                            "color=red:size=960x540:duration=1", "-frames:v", "1" if name.endswith("png") else "25", str(path)], check=True)
            jpeg = commands.capture_library_cover([path], [{"duration": 1}], shutil.which)
            self.assertTrue(jpeg)
            offset = jpeg.index(b"\xff\xc0")
            self.assertEqual(int.from_bytes(jpeg[offset+7:offset+9], "big"), 640)

    @unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg unavailable")
    def test_black_leader_without_duration(self):
        path = self.root / "clip.mp4"
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i",
                        "color=black:s=160x90:d=1[b];color=white:s=160x90:d=1[w];[b][w]concat=n=2",
                        str(path)], check=True)
        jpeg = commands.capture_library_cover([path], [], shutil.which)
        frame = subprocess.run(["ffmpeg", "-v", "error", "-i", "pipe:0", "-pix_fmt", "gray",
                                "-f", "rawvideo", "pipe:1"], input=jpeg, capture_output=True, check=True)
        self.assertGreater(min(frame.stdout), 200)

    def test_inspect_uses_existing_thumbnail(self):
        url = "https://example.org/image.jpg"
        summary = inspect_url._summarize_ytdlp_info({"thumbnail": url})
        self.assertEqual(summary["thumbnail_url"], url)
        self.assertTrue(summary["thumbnail_available"])
