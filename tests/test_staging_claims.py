"""Offline tests for producer-boundary stage output claiming and cleanup safety."""
import contextlib
import io
import json
import os
from pathlib import Path
from subprocess import CompletedProcess
import tempfile
import unittest
from unittest.mock import patch

from media_stub import uninspected

from linkget import accounts, cli, destinations, engines, jobs, media_extras, ownership, photos, quality as quality_mod, recovery, staging


MP4_BYTES = b"\x00\x00\x00\x18ftypmp42" + b"generated-mp4-payload" * 16
JPG_BYTES = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00" + b"\x11" * 64 + b"\xff\xd9"
GIF_BYTES = b"GIF89a" + b"\x01\x00\x01\x00\x80\x00\x00\x00\x00\x00\xff\xff\xff!\xf9\x04\x01\x00\x00\x00\x00,\x00\x00\x00\x00\x01\x00\x01\x00\x00\x02\x02D\x01\x00;"
XML_DANMAKU = '<?xml version="1.0" encoding="UTF-8"?><i><d p="1.0,1,25,16777215,1700000000,0,abc,1">hello</d></i>'
SRT_BYTES = "1\n00:00:00,000 --> 00:00:02,000\nHello world\n"


class StagingClaimTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name).resolve()
        self.stage_parent = self.root / "stages"
        self.stage_parent.mkdir()
        self.linkget_home = self.root / "home"
        self.linkget_home.mkdir()

        env_patch = patch.dict(os.environ, {"LINKGET_HOME": str(self.linkget_home)})
        env_patch.start()
        self.addCleanup(env_patch.stop)

        for target, attr, value in (
            (accounts, "directory", lambda: self.linkget_home / "sessions"),
            (cli, "inspect_files", uninspected),
            (recovery, "inspect_files", uninspected),
            (cli, "first_run", lambda *a, **kw: {}),
            (cli.commands_wave2, "capture_library_cover", lambda *a, **kw: None),
            (cli.commands_wave2, "record_download_best_effort", lambda *a, **kw: None),
        ):
            patcher = patch.object(target, attr, side_effect=value)
            patcher.start()
            self.addCleanup(patcher.stop)

        tmp_patch = patch.object(tempfile, "tempdir", str(self.stage_parent))
        tmp_patch.start()
        self.addCleanup(tmp_patch.stop)

    def _run_cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main(list(argv))
        return code, out.getvalue(), err.getvalue()

    def _stages(self):
        return sorted(self.stage_parent.glob("linkget-*"))

    def _ytdlp_fake(self, *, write_sidecars=True, exit_code=0, extra_hook=None):
        def fake_run(command, **kwargs):
            if "--dump-single-json" in command:
                info = {
                    "id": "BV1xx411c7mD",
                    "title": "Sample Video",
                    "uploader": "Tester",
                    "duration": 12,
                    "ext": "mp4",
                    "vcodec": "avc1",
                    "acodec": "mp4a",
                    "width": 1280,
                    "height": 720,
                    "fps": 30,
                }
                return CompletedProcess(command, 0, json.dumps(info) + "\n", "")
            out_template = Path(command[command.index("-o") + 1])
            media_dir = out_template.parent
            stem = "bilibili_BV1xx411c7mD"
            (media_dir / f"{stem}.mp4").write_bytes(MP4_BYTES)
            if write_sidecars:
                (media_dir / f"{stem}.info.json").write_text(json.dumps({"id": "BV1xx411c7mD", "title": "Sample Video"}))
                if "--write-subs" in command:
                    if any("danmaku" in str(arg) for arg in command):
                        (media_dir / f"{stem}.danmaku.xml").write_text(XML_DANMAKU, encoding="utf-8")
                    if any("zh" in str(arg) for arg in command):
                        (media_dir / f"{stem}.zh.srt").write_text(SRT_BYTES, encoding="utf-8")
                if "--write-thumbnail" in command:
                    (media_dir / f"{stem}.jpg").write_bytes(JPG_BYTES)
            if extra_hook is not None:
                extra_hook(media_dir)
            if exit_code != 0 and kwargs.get("stdout") is not None:
                kwargs["stdout"].write("ERROR: simulated download failure\n")
            return CompletedProcess(command, exit_code)

        return fake_run

    def test_ytdlp_with_sidecars_cleans_stage_after_folder_save(self):
        folder = self.root / "saved"
        url = "https://www.bilibili.com/video/BV1xx411c7mD"
        with patch.object(cli, "find_tool", side_effect=lambda name: f"/fake/{name}"), \
                patch.object(cli, "run_process", side_effect=self._ytdlp_fake(write_sidecars=True)), \
                patch.object(engines, "run_process", side_effect=self._ytdlp_fake(write_sidecars=True)):
            code, out, err = self._run_cli(
                url, "--folder", str(folder), "--browser", "none",
                "--save-subs", "--save-cover", "--danmaku", "ass",
            )
        self.assertEqual(code, 0, out + err)
        self.assertEqual(self._stages(), [], f"Expected stage cleanup, leftover: {self._stages()}")
        self.assertNotIn("Files kept", out + err)
        self.assertTrue((folder / "bilibili_BV1xx411c7mD.mp4").is_file())
        self.assertEqual((folder / "bilibili_BV1xx411c7mD.mp4").read_bytes(), MP4_BYTES)

    def test_gallery_dl_with_duplicate_cleans_stage_after_folder_save(self):
        folder = self.root / "saved"
        folder.mkdir()
        (folder / "old.jpg").write_bytes(JPG_BYTES)

        def fake_gallery_dl(command, **kwargs):
            media_dir = Path(command[command.index("--directory") + 1])
            (media_dir / "old.jpg").write_bytes(JPG_BYTES)
            (media_dir / "old.jpg.json").write_text(json.dumps({"tweet_id": "123"}))
            (media_dir / "new.jpg").write_bytes(JPG_BYTES + b"new")
            (media_dir / "new.jpg.json").write_text(json.dumps({"tweet_id": "123"}))
            (media_dir / "info.json").write_text(json.dumps({"tweet_id": "123", "count": 2}))
            return CompletedProcess(command, 0)

        url = "https://x.com/user/status/123"
        with patch.object(cli, "find_tool", return_value="/fake/gallery-dl"), \
                patch.object(cli, "run_process", side_effect=fake_gallery_dl):
            code1, out1, err1 = self._run_cli(url, "--folder", str(folder), "--browser", "none")
            self.assertEqual(code1, 0, out1 + err1)
            self.assertEqual(self._stages(), [])
            self.assertNotIn("Files kept", out1 + err1)
            self.assertIn("1 duplicate", out1)
            self.assertTrue((folder / "new.jpg").is_file())

            code2, out2, err2 = self._run_cli(url, "--folder", str(folder), "--browser", "none")
            self.assertEqual(code2, 0, out2 + err2)
            self.assertEqual(self._stages(), [])
            self.assertNotIn("Files kept", out2 + err2)
            self.assertIn("2 duplicates", out2)

    def test_ffmpeg_derived_clip_and_gif_clean_stage_after_folder_save(self):
        def fake_gallery_dl(command, **kwargs):
            media_dir = Path(command[command.index("--directory") + 1])
            (media_dir / "clip.mp4").write_bytes(MP4_BYTES)
            (media_dir / "clip.mp4.json").write_text(json.dumps({"tweet_id": "456"}))
            return CompletedProcess(command, 0)

        clipped_bytes = b"\x00\x00\x00\x18ftypmp42" + b"clipped-output-bytes" * 8

        def fake_clip(ffmpeg_bin, input_path, output_path, start, end, **kwargs):
            dest = Path(output_path)
            dest.write_bytes(clipped_bytes)
            return quality_mod.ClipResult(
                output_path=dest,
                duration_seconds=end - start,
                filesize_bytes=len(clipped_bytes),
                accurate=True,
                command=("ffmpeg",),
            )

        folder_clip = self.root / "saved-clip"
        with patch.object(cli, "find_tool", side_effect=lambda name: f"/fake/{name}"), \
                patch.object(cli, "run_process", side_effect=fake_gallery_dl), \
                patch.object(quality_mod, "run_ffmpeg_clip", side_effect=fake_clip):
            code, out, err = self._run_cli(
                "https://x.com/user/status/456", "--folder", str(folder_clip), "--browser", "none",
                "--clip", "0:01-0:05", "--clip-accurate",
            )
        self.assertEqual(code, 0, out + err)
        self.assertEqual(self._stages(), [])
        self.assertNotIn("Files kept", out + err)
        self.assertEqual((folder_clip / "clip.mp4").read_bytes(), clipped_bytes)

        def fake_gif(video_path, output_path, **kwargs):
            dest = Path(output_path)
            dest.write_bytes(GIF_BYTES)
            return media_extras.GifResult(
                path=dest, size_bytes=len(GIF_BYTES), width=1, fps=10, colors=64, under_limit=True
            )

        folder_gif = self.root / "saved-gif"
        with patch.object(cli, "find_tool", side_effect=lambda name: f"/fake/{name}"), \
                patch.object(cli, "run_process", side_effect=fake_gallery_dl), \
                patch.object(media_extras, "convert_video_to_gif", side_effect=fake_gif):
            code, out, err = self._run_cli(
                "https://x.com/user/status/456", "--folder", str(folder_gif), "--browser", "none",
                "--gif",
            )
        self.assertEqual(code, 0, out + err)
        self.assertEqual(self._stages(), [])
        self.assertNotIn("Files kept", out + err)
        self.assertEqual((folder_gif / "clip.gif").read_bytes(), GIF_BYTES)

    def test_file_replaced_after_claim_is_kept(self):
        folder = self.root / "saved-replace"
        replacement = b"user-replaced-content"
        real_cleanup = staging.cleanup
        replaced_path = []

        def tamper_before_cleanup(status, dest_folder=None, **kwargs):
            stages = self._stages()
            self.assertEqual(len(stages), 1)
            sidecar = stages[0] / "media" / "old.jpg.json"
            tmp = sidecar.with_name("swap.tmp")
            tmp.write_bytes(replacement)
            os.replace(tmp, sidecar)
            replaced_path.append(sidecar)
            return real_cleanup(status, dest_folder, **kwargs)

        def fake_gallery_dl(command, **kwargs):
            media_dir = Path(command[command.index("--directory") + 1])
            (media_dir / "old.jpg").write_bytes(JPG_BYTES)
            (media_dir / "old.jpg.json").write_text('{"ok": true}')
            return CompletedProcess(command, 0)

        with patch.object(cli, "find_tool", return_value="/fake/gallery-dl"), \
                patch.object(cli, "run_process", side_effect=fake_gallery_dl), \
                patch.object(staging, "cleanup", side_effect=tamper_before_cleanup):
            code, out, err = self._run_cli(
                "https://x.com/user/status/789", "--folder", str(folder), "--browser", "none",
            )
        self.assertEqual(code, 0, out + err)
        self.assertIn("Files kept", out + err)
        self.assertEqual(len(self._stages()), 1)
        self.assertEqual(replaced_path[0].read_bytes(), replacement)

    def test_unknown_file_added_after_claim_is_kept(self):
        folder = self.root / "saved-added"
        real_save = cli.save_folder
        added = []

        def add_stranger(files, dest_folder):
            stranger = files[0].parent / "stranger.txt"
            stranger.write_bytes(b"do not delete me")
            added.append(stranger)
            return real_save(files, dest_folder)

        def fake_gallery_dl(command, **kwargs):
            media_dir = Path(command[command.index("--directory") + 1])
            (media_dir / "photo.jpg").write_bytes(JPG_BYTES)
            return CompletedProcess(command, 0)

        with patch.object(cli, "find_tool", return_value="/fake/gallery-dl"), \
                patch.object(cli, "run_process", side_effect=fake_gallery_dl), \
                patch.object(cli, "save_folder", side_effect=add_stranger):
            code, out, err = self._run_cli(
                "https://x.com/user/status/790", "--folder", str(folder), "--browser", "none",
            )
        self.assertEqual(code, 0, out + err)
        self.assertIn("Files kept", out + err)
        self.assertEqual(len(self._stages()), 1)
        self.assertEqual(added[0].read_bytes(), b"do not delete me")

    def test_symlink_in_media_dir_is_refused_and_kept(self):
        folder = self.root / "saved-symlink"
        outside = self.root / "outside.json"
        outside.write_text('{"secret": true}')

        def fake_gallery_dl(command, **kwargs):
            media_dir = Path(command[command.index("--directory") + 1])
            (media_dir / "photo.jpg").write_bytes(JPG_BYTES)
            (media_dir / "link.json").symlink_to(outside)
            return CompletedProcess(command, 0)

        with patch.object(cli, "find_tool", return_value="/fake/gallery-dl"), \
                patch.object(cli, "run_process", side_effect=fake_gallery_dl):
            code, out, err = self._run_cli(
                "https://x.com/user/status/791", "--folder", str(folder), "--browser", "none",
            )
        self.assertIn("Files kept", out + err)
        self.assertEqual(len(self._stages()), 1)
        self.assertTrue((self._stages()[0] / "media" / "link.json").is_symlink())
        self.assertEqual(outside.read_text(), '{"secret": true}')
        task = jobs.all_journals()[0]
        owned_paths = {row["path"] for row in task.data["items"][0].get("owned_files", [])}
        self.assertNotIn(str(ownership.canonical(self._stages()[0] / "media" / "link.json")), owned_paths)

    def test_hard_link_in_media_dir_is_refused_and_kept(self):
        folder = self.root / "saved-hardlink"
        outside = self.root / "outside.jpg"
        outside.write_bytes(JPG_BYTES)

        def fake_gallery_dl(command, **kwargs):
            media_dir = Path(command[command.index("--directory") + 1])
            os.link(outside, media_dir / "photo.jpg")
            return CompletedProcess(command, 0)

        with patch.object(cli, "find_tool", return_value="/fake/gallery-dl"), \
                patch.object(cli, "run_process", side_effect=fake_gallery_dl):
            code, out, err = self._run_cli(
                "https://x.com/user/status/792", "--folder", str(folder), "--browser", "none",
            )
        self.assertEqual(code, 0, out + err)
        self.assertIn("Files kept", out + err)
        self.assertEqual(len(self._stages()), 1)
        linked = self._stages()[0] / "media" / "photo.jpg"
        self.assertTrue(linked.is_file())
        self.assertEqual(outside.read_bytes(), JPG_BYTES)
        task = jobs.all_journals()[0]
        owned_paths = {row["path"] for row in task.data["items"][0].get("owned_files", [])}
        self.assertNotIn(str(ownership.canonical(linked)), owned_paths)

    def test_failed_download_keeps_stage_unclaimed(self):
        folder = self.root / "saved-fail"
        url = "https://www.bilibili.com/video/BV1xx411c7mD"
        with patch.object(cli, "find_tool", side_effect=lambda name: f"/fake/{name}"), \
                patch.object(cli, "run_process", side_effect=self._ytdlp_fake(write_sidecars=False, exit_code=1)), \
                patch.object(engines, "run_process", side_effect=self._ytdlp_fake(write_sidecars=False, exit_code=1)):
            code, out, err = self._run_cli(url, "--folder", str(folder), "--browser", "none")
        self.assertEqual(code, 1)
        self.assertIn("Files kept", out + err)
        stages = self._stages()
        self.assertEqual(len(stages), 1)
        media_file = stages[0] / "media" / "bilibili_BV1xx411c7mD.mp4"
        self.assertTrue(media_file.is_file())
        task = jobs.all_journals()[0]
        owned_paths = {row["path"] for row in task.data["items"][0].get("owned_files", [])}
        self.assertNotIn(str(ownership.canonical(media_file)), owned_paths)

    def test_photos_import_with_unverified_receipt_keeps_stage(self):
        identifier = "90FA4F22-C80E-43F2-A2AF-FE5BA03A989E/L0/001"
        library = self.root / "Synthetic.photoslibrary"
        (library / "originals").mkdir(parents=True)

        def fake_gallery_dl(command, **kwargs):
            media_dir = Path(command[command.index("--directory") + 1])
            (media_dir / "photo.jpg").write_bytes(JPG_BYTES)
            (media_dir / "photo.jpg.json").write_text(json.dumps({"tweet_id": "793"}))
            return CompletedProcess(command, 0)

        with patch.object(cli.sys, "platform", "darwin"), \
                patch.object(cli, "find_tool", return_value="/fake/gallery-dl"), \
                patch.object(cli, "run_process", side_effect=fake_gallery_dl), \
                patch.object(photos, "library_directory", return_value=library), \
                patch.object(destinations, "lookup_library_filenames", return_value=None), \
                patch.object(destinations.subprocess, "run",
                             return_value=CompletedProcess([], 0, "1:0:1\n" + identifier, "")):
            code, out, err = self._run_cli("https://x.com/user/status/793", "--photos", "--browser", "none")
        self.assertEqual(code, 1)
        stages = self._stages()
        self.assertEqual(len(stages), 1)
        self.assertTrue((stages[0] / "media" / "photo.jpg").is_file())
        task = jobs.all_journals()[0]
        receipt = task.data["items"][0]["receipt"]
        self.assertEqual(receipt["identifiers"], [identifier])
        self.assertTrue(Path(receipt["staged"][0]["path"]).is_file())

        # Folder recovery while the Photos receipt is still unverified must also keep the stage.
        code_rec, out_rec, err_rec = self._run_cli(
            "recover", task.identifier, "--folder", str(self.root / "fallback-folder"),
        )
        self.assertEqual(code_rec, 0, out_rec + err_rec)
        self.assertIn("Photos originals still need verification", out_rec + err_rec)
        self.assertEqual(len(self._stages()), 1)

    def test_claim_outputs_rejects_replaced_directory_and_preexisting_entries(self):
        stage = self.stage_parent / "linkget-unit"
        stage.mkdir(mode=0o700)
        stage_id = staging.identity(stage)
        media_dir = stage / "media"
        media_dir.mkdir()
        preexisting = media_dir / "preexisting.txt"
        preexisting.write_bytes(b"preexisting")

        baseline = ownership.snapshot_outputs(media_dir, stage=stage, stage_identity=stage_id)
        created = media_dir / "created.txt"
        created.write_bytes(b"created")
        proofs = ownership.claim_outputs(media_dir, baseline, register=False)
        self.assertEqual([p.path for p in proofs], [ownership.canonical(created)])
        self.assertTrue(proofs[0].created)

        # Replacing media_dir with a fresh directory changes its inode and must be refused.
        other = stage / "media-other"
        other.mkdir()
        (other / "created.txt").write_bytes(b"created")
        media_dir.rename(stage / "media-old")
        other.rename(media_dir)
        with self.assertRaises(RuntimeError):
            ownership.claim_outputs(media_dir, baseline, register=False)

    def test_inplace_cover_embed_and_filename_template_clean_stage(self):
        folder = self.root / "saved-embed"
        embedded_bytes = b"\x00\x00\x00\x18ftypmp42" + b"embedded-cover-mp4" * 16

        def fake_embed_cover(video_path, cover_path, ffmpeg_bin=None):
            video = Path(video_path)
            tmp = video.with_name(".embed.tmp.mp4")
            tmp.write_bytes(embedded_bytes)
            os.replace(tmp, video)
            return video

        url = "https://www.bilibili.com/video/BV1xx411c7mD"
        with patch.object(cli, "find_tool", side_effect=lambda name: f"/fake/{name}"), \
                patch.object(cli, "run_process", side_effect=self._ytdlp_fake(write_sidecars=True)), \
                patch.object(engines, "run_process", side_effect=self._ytdlp_fake(write_sidecars=True)), \
                patch.object(media_extras, "embed_cover_into_video", side_effect=fake_embed_cover):
            code, out, err = self._run_cli(
                url, "--folder", str(folder), "--browser", "none",
                "--embed-cover", "--filename-template", "{title}",
            )
        self.assertEqual(code, 0, out + err)
        self.assertEqual(self._stages(), [])
        self.assertNotIn("Files kept", out + err)
        self.assertEqual((folder / "Sample Video.mp4").read_bytes(), embedded_bytes)

    def test_quoted_x_post_retry_cleans_both_media_dirs(self):
        folder = self.root / "saved-quote"
        calls = []

        def fake_gallery_dl(command, **kwargs):
            media_dir = Path(command[command.index("--directory") + 1])
            calls.append(media_dir)
            if len(calls) == 1:
                (media_dir / "info.json").write_text(json.dumps({"tweet_id": "100", "count": 0}))
            else:
                (media_dir / "quoted.jpg").write_bytes(JPG_BYTES)
                (media_dir / "quoted.jpg.json").write_text(json.dumps({"tweet_id": "200", "quote_id": "100"}))
            return CompletedProcess(command, 0)

        with patch.object(cli, "find_tool", return_value="/fake/gallery-dl"), \
                patch.object(cli, "run_process", side_effect=fake_gallery_dl):
            code, out, err = self._run_cli(
                "https://x.com/user/status/100", "--folder", str(folder), "--browser", "none",
            )
        self.assertEqual(code, 0, out + err)
        self.assertEqual(len(calls), 2)
        self.assertEqual(self._stages(), [])
        self.assertNotIn("Files kept", out + err)
        self.assertEqual((folder / "quoted.jpg").read_bytes(), JPG_BYTES)


if __name__ == "__main__":
    unittest.main()
