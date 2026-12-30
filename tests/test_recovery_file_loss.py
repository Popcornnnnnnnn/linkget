"""Offline regression tests for recovery, probe invalidation, and stage deletion file-loss bugs."""
import contextlib
import errno
import hashlib
import io
import itertools
import json
import os
from pathlib import Path
from subprocess import CompletedProcess
import tempfile
import time
import unittest
from unittest.mock import patch

from linkget import (
    article_archive,
    batch,
    cli,
    cleanup,
    destinations,
    douyin,
    engines,
    jobs,
    media,
    ownership,
    photos,
    preflight,
    recovery,
    staging,
    transfers,
    web_article,
    x_article,
    xiaohongshu,
)
from media_stub import uninspected
from test_transfer_recovery import NOTE, Response, URL, png

CONTENT_A = png((255, 0, 0))
CONTENT_B = png((0, 0, 255))
ASSET_ID = "90FA4F22-C80E-43F2-A2AF-FE5BA03A989E"
PHOTOS_ID = ASSET_ID + "/L0/001"


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def touch_metadata(path):
    """Move only ctime, as Photos does when it adds extended attributes."""
    before = os.stat(path).st_ctime_ns
    while os.stat(path).st_ctime_ns == before:
        os.chmod(path, 0o640 if os.stat(path).st_mode & 0o777 == 0o600 else 0o600)
        time.sleep(0.001)


@contextlib.contextmanager
def during_hash(path, action, times=1):
    """Run `action` inside the next `times` reads of `path`."""
    digest, factory, left = jobs.digest, hashlib.sha256, [times]

    class Interrupted:
        def __init__(self):
            self.value = factory()

        def update(self, data):
            self.value.update(data)
            if left[0]:
                left[0] -= 1
                action()

        def hexdigest(self):
            return self.value.hexdigest()

    def read(target, **kwargs):
        if Path(target).resolve() != path.resolve():
            return digest(target, **kwargs)
        with patch.object(hashlib, "sha256", Interrupted):
            return digest(target, **kwargs)

    with patch.object(jobs, "digest", side_effect=read):
        yield left


class RecoveryFileLossTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.app = self.root / "app"
        self.app.mkdir()
        self.library = self.root / "Synthetic.photoslibrary"
        self.managed = self.library / "originals" / "9" / (ASSET_ID + ".png")
        self.managed.parent.mkdir(parents=True)

        env_patch = patch.dict(os.environ, {"LINKGET_HOME": str(self.app)})
        env_patch.start()
        self.addCleanup(env_patch.stop)
        tmp_patch = patch.object(tempfile, "tempdir", str(self.root))
        tmp_patch.start()
        self.addCleanup(tmp_patch.stop)

        for obj, attr, val in (
            (photos, "library_directory", self.library),
            (destinations, "lookup_library_filenames", None),
            (destinations, "_run_photos_importer", (1, 0, [1], [PHOTOS_ID])),
            (cli, "first_run", {}),
            (cli.commands_wave2, "capture_library_cover", None),
            (cli.commands_wave2, "record_download_best_effort", None),
            (media, "_ffprobe_binary", None),
            (batch, "retry_wait", None),
            (cli.sys, "platform", "darwin"),
        ):
            patcher = patch.object(obj, attr, return_value=val) if attr != "platform" else patch.object(obj, attr, val)
            patcher.start()
            self.addCleanup(patcher.stop)

    def _run_cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main(list(argv))
        return code, out.getvalue(), err.getvalue()

    def _patch_native(self, engine, state):
        def serve(req, **kwargs):
            url = req.full_url
            key = state["key"]
            if url == URL:
                note = {"noteId": NOTE, "type": "normal", "imageList": [{"fileId": "notes/" + key}]}
                body = ("window.__INITIAL_STATE__=" + json.dumps({"note": {"noteDetailMap": {NOTE: {"note": note}}}})).encode()
                return Response(body)
            if "iesdouyin.com/share/video/" in url:
                item = {
                    "aweme_id": "123",
                    "images": [{"url_list": ["https://cdn.example/" + key], "live_photo_type": 0}],
                }
                body = (
                    "window._ROUTER_DATA="
                    + json.dumps({"loaderData": {"page": {"videoInfoRes": {"item_list": [item]}}}})
                ).encode()
                return Response(body)
            self.assertTrue(url.endswith("/" + key), url)
            return Response(state["payload"])

        patcher = patch.object(engine, "build_opener")
        mock_opener = patcher.start()
        mock_opener.return_value.open.side_effect = serve
        return patcher

    def _link_for(self, engine):
        return URL if engine is xiaohongshu else "https://www.douyin.com/note/123"

    def _read_item(self, task_id):
        return jobs.Journal.load(task_id).data["items"][0]

    def _reset_app(self):
        for child in list(self.app.iterdir()):
            if child.is_dir():
                for p in sorted(child.rglob("*"), reverse=True):
                    p.unlink() if p.is_file() or p.is_symlink() else p.rmdir()
                child.rmdir()
            else:
                child.unlink()
        if self.managed.exists():
            self.managed.unlink()

    def _clean_refuses_stage(self, stage_path, expected_reason=None):
        code, out, err = self._run_cli("clean", "--apply", "--older-than", "0s", "--json")
        self.assertEqual(code, 0, out + err)
        report = json.loads(out)
        self.assertEqual(report["deleted_count"], 0, report)
        resolved = str(Path(stage_path).resolve())
        self.assertNotIn(resolved, [item["path"] for item in report["deleted"]])
        kept_match = [item for item in report["kept"] if item.get("path") and str(Path(item["path"]).resolve()) == resolved]
        self.assertTrue(kept_match, report)
        if expected_reason is not None:
            self.assertEqual(kept_match[0]["reason"], expected_reason, kept_match)

    def _engine_save(self, files, *options, gallery=False):
        stages = []

        def download(command, **kwargs):
            if "--dump-single-json" in command:
                return CompletedProcess(command, 0, '{"id":"fixture"}', "")
            media_dir = (Path(command[command.index("--directory") + 1]) if gallery else
                         Path(command[command.index("-o") + 1]).parent)
            stages.append(media_dir.parent)
            for name, data in files.items():
                (media_dir / name).write_bytes(data)
            return CompletedProcess(command, 0)

        url = "https://x.com/test/status/123" if gallery else "https://vimeo.com/123"
        if "--danmaku" in options:
            url = "https://www.bilibili.com/video/BV1xx"
        with patch.object(cli, "find_tool", side_effect=lambda name: name), \
                patch.object(engines, "run_process", side_effect=download), \
                patch.object(cli, "run_process", side_effect=download), \
                patch.object(cli, "inspect_files", side_effect=uninspected):
            result, out, err = self._run_cli(url, "--browser", "none", "--non-interactive", *options)
        self.assertEqual(len(stages), 1, out + err)
        return stages[0], result, out + err

    def test_ytdlp_folder_save_and_duplicate_remove_stage(self):
        folder = self.root / "saved"
        for created in (True, False):
            stage, code, output = self._engine_save({"video.mp4": b"movie"}, "--folder", str(folder))
            self.assertEqual(code, 0, output)
            self.assertNotIn("Files kept", output)
            self.assertFalse(stage.exists())
            self.assertEqual((folder / "video.mp4").read_bytes(), b"movie")
            row = jobs.all_journals()[0].data["items"][0]
            self.assertEqual(row["destination_files"][0]["created"], created)
            self.assertFalse(row["stage_snapshots"])

    def test_requested_text_tracks_require_saved_outputs(self):
        files = {"video.mp4": b"movie", "video.en.vtt": b"WEBVTT\n\n00:00:00.000 --> 00:00:01.000\nHello\n",
                 "video.danmaku.xml": b'<i><d p="1,1,25,16777215,1700000000,0,abc,1">Hi</d></i>'}
        options = ("--save-subs", "--danmaku", "ass")
        self.managed.with_suffix(".mp4").write_bytes(b"movie")
        stage, code, output = self._engine_save(files, "--photos", *options)
        self.assertEqual(code, 0, output)
        for name, data in files.items():
            path = stage / "media" / name
            self.assertEqual(path.read_bytes(), data)
            if name != "video.mp4":
                self.assertIn(str(path), output)
        self._clean_refuses_stage(stage, expected_reason="protected_stage")

        folder = self.root / "text"
        stage, code, output = self._engine_save(files, "--folder", str(folder), *options)
        self.assertEqual(code, 0, output)
        self.assertFalse(stage.exists(), output)
        row = jobs.all_journals()[0].data["items"][0]
        receipts = {Path(entry["path"]): entry["sha256"] for entry in row["destination_files"]}
        for name, text in (("video.ass", "Hi"), ("video.en.srt", "Hello")):
            target = folder / name
            self.assertIn(text, target.read_text())
            self.assertEqual(receipts[target], sha256(target.read_bytes()))

    def test_unselected_subtitle_languages_do_not_keep_the_stage(self):
        text = b"1\n00:00:00,000 --> 00:00:01,000\nHi\n"
        files = {"video.mp4": b"movie", "video.zh.srt": text, "video.en.srt": text + b"\n", "video.en-GB.srt": text}
        folder = self.root / "languages"
        stage, code, output = self._engine_save(files, "--folder", str(folder), "--save-subs")
        self.assertEqual(code, 0, output)
        self.assertFalse(stage.exists(), output)
        self.assertEqual({path.name for path in folder.iterdir()}, {"video.mp4", "video.zh.srt"})

        # The selected language itself was not written: every track stays.
        with patch.object(cli.media_extras, "save_subtitle_files", return_value=[]):
            stage, code, output = self._engine_save(files, "--folder", str(self.root / "missing"), "--save-subs")
        for name, data in files.items():
            self.assertEqual((stage / "media" / name).read_bytes(), data)

    def test_missing_sidecar_writer_output_keeps_source(self):
        for name, data, module, helper, options in (
                ("video.en.srt", b"1\n00:00:00,000 --> 00:00:01,000\nHi\n",
                 cli.media_extras, "save_subtitle_files", ["--save-subs"]),
                ("video.danmaku.xml", b'<i><d p="1,1,25,16777215,1700000000,0,abc,1">Hi</d></i>',
                 cli.danmaku_mod, "save_danmaku_ass", ["--danmaku", "ass"])):
            folder = self.root / helper
            missing = [folder / "video.en.srt"] if name.endswith(".srt") else folder / "video.ass"
            for stale in (False, True):
                if stale:
                    (missing[0] if isinstance(missing, list) else missing).write_bytes(b"existing file")
                with self.subTest(helper=helper, stale=stale), patch.object(module, helper, return_value=missing) as writer:
                    stage, _, output = self._engine_save({"video.mp4": b"movie", name: data},
                                                         "--folder", str(folder), *options)
                    writer.assert_called_once()
                    source = stage / "media" / name
                    self.assertEqual(source.read_bytes(), data)
                    self.assertIn(str(source), output)

    def test_sidecar_export_removed_during_claim_preserves_source(self):
        folder = self.root / "subs"
        files = {"video.mp4": b"movie", "video.en.srt": b"1\n00:00:00,000 --> 00:00:01,000\nHi\n"}
        rename = os.rename

        def race(source, claimed):
            rename(source, claimed)
            if Path(source).suffix == ".srt":
                (folder / "video.en.srt").unlink()

        with patch.object(os, "rename", side_effect=race):
            stage, code, output = self._engine_save(files, "--folder", str(folder), "--save-subs")
        self.assertEqual(code, 0, output)
        self.assertFalse((folder / "video.en.srt").exists())
        self.assertEqual((stage / "media/video.en.srt").read_bytes(), files["video.en.srt"])

    def test_burned_danmaku_only_cleans_when_original_was_saved(self):
        files = {"video.mp4": b"movie",
                 "video.danmaku.xml": b'<i><d p="1,1,25,16777215,1700000000,0,abc,1">Hi</d></i>'}

        def burn(source, ass, output, **kwargs):
            output.write_bytes(b"burned")

        for extra in ([], ["--keep-original"]):
            with self.subTest(extra=extra), patch.object(cli.danmaku_mod, "burn_danmaku_video", burn):
                stage, code, output = self._engine_save(files, "--folder", str(self.root / "burn"),
                                                        "--danmaku", "burn", *extra)
                self.assertEqual(code, 0, output)
                self.assertEqual(stage.exists(), not extra, output)

    def test_embed_only_requires_successful_embedding(self):
        files = {"video.mp4": b"movie", "video.en.srt": b"1\n00:00:00,000 --> 00:00:01,000\nHi\n"}
        for success in (True, False):
            def embed(path, *args, **kwargs):
                if success:
                    path.write_bytes(b"movie with subtitle")
                return path

            with self.subTest(success=success), patch.object(cli.media_extras, "embed_subtitles_into_video", embed):
                stage, code, output = self._engine_save(files, "--folder", str(self.root / "embed"), "--embed-subs")
                self.assertEqual(code, 0, output)
                self.assertEqual(stage.exists(), not success, output)

    def test_engine_cleanup_requires_created_stage(self):
        save = cli.save_folder

        def revoke(files, folder):
            task, index = jobs.current()
            row = task.data["items"][index - 1]
            row["stage_snapshots"][row["stage"]]["created"] = False
            return save(files, folder)

        with patch.object(cli, "save_folder", side_effect=revoke):
            stage, code, output = self._engine_save({"video.mp4": b"movie"}, "--folder", str(self.root / "out"))
        self.assertEqual(code, 0, output)
        self.assertEqual((stage / "media/video.mp4").read_bytes(), b"movie")

    def test_gallery_fresh_hash_bytes_are_linear(self):
        digest = jobs.digest
        totals = []

        def count(path, *, fresh=False):
            if fresh:
                sizes.append(Path(path).stat().st_size)
            return digest(path, fresh=fresh)

        for n in (3, 12):
            sizes = []
            files = {f"{i}.jpg": bytes([i]) * 65536 for i in range(n)}
            files.update({f"{i}.jpg.json": b"{}" for i in range(n)})
            with patch.object(jobs, "digest", side_effect=count):
                stage, code, output = self._engine_save(files, "--folder", str(self.root / str(n)), gallery=True)
            self.assertEqual(code, 0, output)
            self.assertFalse(stage.exists(), output)
            totals.append(sum(sizes))
        self.assertLessEqual(totals[1], 4 * totals[0] + 4096)
        self.assertLessEqual(totals[1], 5 * 12 * 65536 + 4096)

    def test_thumbnail_needs_its_own_saved_copy(self):
        folder = self.root / "covers"
        files = {"video.mp4": b"movie", "video.png": CONTENT_A}
        with patch.object(cli.media_extras, "embed_cover_into_video"):
            stage, code, output = self._engine_save(files, "--folder", str(folder), "--embed-cover")
        self.assertEqual(code, 0, output)
        self.assertEqual((stage / "media/video.png").read_bytes(), CONTENT_A)
        self.assertTrue((stage / "media/video.mp4").exists())
        stage, code, output = self._engine_save(files, "--folder", str(folder), "--save-cover")
        self.assertEqual(code, 0, output)
        self.assertEqual((folder / "video.png").read_bytes(), CONTENT_A)
        self.assertFalse(stage.exists(), output)

    def test_gallery_cleanup_requires_the_whole_post(self):
        files = {"a.png": CONTENT_A, "b.png": CONTENT_B, "a.png.json": b"{}",
                 "b.png.json": b"{}", "info.json": b"{}"}
        folder = self.root / "saved"
        stage, code, output = self._engine_save(files, "--folder", str(folder), gallery=True)
        self.assertEqual(code, 0, output)
        self.assertFalse(stage.exists(), output)
        self.assertEqual({p.name: p.read_bytes() for p in folder.iterdir()},
                         {"a.png": CONTENT_A, "b.png": CONTENT_B})
        stage, code, output = self._engine_save(files, "--folder", str(folder), "--items", "1", gallery=True)
        self.assertEqual(code, 0, output)
        for name, data in files.items():
            self.assertEqual((stage / "media" / name).read_bytes(), data)

    def test_engine_photos_cleanup_waits_for_managed_bytes(self):
        stage, code, output = self._engine_save({"a.png": CONTENT_A, "a.png.json": b"{}"},
                                               "--photos", gallery=True)
        self.assertEqual(code, 1, output)
        self.assertEqual((stage / "media/a.png").read_bytes(), CONTENT_A)
        task = jobs.all_journals()[0]
        self.managed.write_bytes(CONTENT_A)
        code, out, err = self._run_cli("recover", task.identifier, "--verify")
        self.assertEqual(code, 0, out + err)
        self.assertNotIn("Files kept", out + err)
        self.assertFalse(stage.exists())
        self.assertEqual(self.managed.read_bytes(), CONTENT_A)

    def test_photos_metadata_updates_do_not_fail_a_verified_save(self):
        files = {"a.png": CONTENT_A, "a.png.json": b"{}", "info.json": b"{}"}
        record, claim = transfers.record_outputs, ownership.FileProof._claim_and_remove

        def touch():
            touch_metadata(self.managed)

        def record_late(proofs):
            touch()
            left[0] = 1
            record(proofs)
            self.assertEqual(left, [0])

        def claim_late(proof, recheck):
            touch()
            return claim(proof, recheck)

        for recover in (False, True):
            with self.subTest(recover=recover):
                self._reset_app()
                if recover:
                    stage, code, output = self._engine_save(files, "--photos", gallery=True)
                    self.assertEqual(code, 1, output)
                self.managed.write_bytes(CONTENT_A)
                with patch.object(transfers, "record_outputs", record_late), \
                        patch.object(ownership.FileProof, "_claim_and_remove", claim_late), \
                        during_hash(self.managed, touch) as left:
                    if recover:
                        code, out, err = self._run_cli("recover", jobs.all_journals()[0].identifier, "--verify")
                        output = out + err
                    else:
                        stage, code, output = self._engine_save(files, "--photos", gallery=True)
                self.assertEqual(code, 0, output)
                self.assertNotIn("Files kept", output)
                self.assertFalse(stage.exists())
                self.assertEqual(list(photos.originals_directory().iterdir()), [])
                self.assertEqual(self.managed.read_bytes(), CONTENT_A)

    def test_photos_copy_changed_behind_its_timestamps_keeps_originals(self):
        edited = CONTENT_A[:-1] + bytes([CONTENT_A[-1] ^ 1])
        record = transfers.record_outputs

        def edit():
            info = self.managed.stat()
            self.managed.write_bytes(edited)
            os.utime(self.managed, ns=(info.st_atime_ns, info.st_mtime_ns))
            touch_metadata(self.managed)

        def swap():
            info = self.managed.stat()
            other = self.root / "other.png"
            other.write_bytes(CONTENT_A)
            os.utime(other, ns=(info.st_atime_ns, info.st_mtime_ns))
            other.replace(self.managed)

        for moment in ("before", "during", "swap"):
            def record_late(proofs):
                if moment != "during":
                    (edit if moment == "before" else swap)()
                    return record(proofs)
                with during_hash(self.managed, edit):
                    return record(proofs)

            with self.subTest(moment=moment):
                self._reset_app()
                self.managed.write_bytes(CONTENT_A)
                with patch.object(transfers, "record_outputs", record_late):
                    stage, code, output = self._engine_save({"a.png": CONTENT_A}, "--photos", gallery=True)
                self.assertEqual(code, 1, output)
                self.assertEqual(self.managed.read_bytes(), CONTENT_A if moment == "swap" else edited)
                self.assertEqual((stage / "media/a.png").read_bytes(), CONTENT_A)
                self.assertEqual(next(photos.originals_directory().iterdir()).read_bytes(), CONTENT_A)

    def test_only_photos_copies_accept_moved_metadata(self):
        self.managed.write_bytes(CONTENT_A)
        strict = ownership.FileProof.observe(self.managed)
        managed = ownership.FileProof.from_record(ownership.ManagedCopyProof.observe(self.managed).record())
        touch_metadata(self.managed)
        self.assertFalse(strict.unchanged())
        with self.assertRaises(RuntimeError):
            strict.verify()
        self.assertTrue(managed.unchanged())
        with self.assertRaises(ValueError):
            managed.remove()
        with during_hash(self.managed, lambda: touch_metadata(self.managed), times=100), \
                patch.object(ownership.time, "sleep"), self.assertRaisesRegex(RuntimeError, "changed during"):
            managed.verify(fresh=True)

    def test_engine_audio_requires_an_identical_source(self):
        for payload in (b"source", b"transcoded"):
            def prepare(files, pairs, metadata, default, url, site, directory, tools, target_format=None):
                directory.mkdir()
                target = directory / "prepared.mp3"
                target.write_bytes(payload)
                return ownership.FileList([target], [ownership.FileProof.observe(target)]), []

            with self.subTest(payload=payload), patch.object(cli, "prepare_audio", side_effect=prepare):
                stage, code, output = self._engine_save({"source.mp3": b"source"}, "--audio",
                                                       "--folder", str(self.root / "music"))
                self.assertEqual(code, 0, output)
                self.assertEqual(stage.exists(), payload != b"source", output)
                if stage.exists():
                    self.assertEqual((stage / "media/source.mp3").read_bytes(), b"source")

    def test_late_changes_cannot_be_adopted_even_when_bytes_match(self):
        save = cli.save_folder
        for kind in ("sidecar", "same bytes", "directory", "changed", "symlink", "protected"):
            def change(files, folder):
                result = save(files, folder)
                source = files[0]
                if kind == "sidecar":
                    (source.parent / "late.json").write_bytes(b"{}")
                elif kind == "same bytes":
                    temp = source.with_suffix(".new")
                    temp.write_bytes(CONTENT_A)
                    temp.replace(source)
                elif kind == "directory":
                    moved = source.parent.rename(source.parent.with_name("moved"))
                    source.parent.mkdir()
                    (moved / source.name).rename(source)
                    moved.rmdir()
                elif kind == "changed":
                    source.write_bytes(CONTENT_B)
                elif kind == "symlink":
                    (source.parent / "link").symlink_to(source)
                else:
                    transfers.protect([source.parent.parent])
                return result

            with self.subTest(kind=kind), patch.object(cli, "save_folder", side_effect=change):
                stage, _, output = self._engine_save({"a.png": CONTENT_A}, "--folder", str(self.root / "saved"))
                self.assertEqual((stage / "media/a.png").read_bytes(),
                                 CONTENT_B if kind == "changed" else CONTENT_A, output)

    # --- Bug 1 (P0): recover --verify with newer redownloaded ready set B ---

    def test_verify_old_receipt_keeps_newer_redownloaded_content_and_stays_recoverable(self):
        for engine in (xiaohongshu, douyin):
            for protect_stage in (True, False):
                with self.subTest(engine=engine.__name__, protect_stage=protect_stage):
                    self._reset_app()
                    state = {"payload": CONTENT_A, "key": "one"}
                    patcher = self._patch_native(engine, state)
                    try:
                        link = self._link_for(engine)
                        code, out, err = self._run_cli(link, "--photos", "--browser", "none")
                        self.assertEqual(code, 1, out + err)
                        task_id = jobs.all_journals()[0].identifier
                        row_a = self._read_item(task_id)
                        self.assertEqual(row_a["receipt"]["identifiers"], [PHOTOS_ID])
                        orig_a = Path(row_a["receipt"]["staged"][0]["path"])
                        self.assertEqual(orig_a.read_bytes(), CONTENT_A)

                        # Redownload different content B to a folder and simulate save failure.
                        state["payload"] = CONTENT_B
                        failed_dir = self.root / f"failed-{engine.__name__}-{protect_stage}"
                        if protect_stage:
                            def fail_copy(source, target, **kwargs):
                                raise OSError(errno.ENOSPC, "simulated disk full")
                            save_patch = patch.object(ownership, "copy", side_effect=fail_copy)
                        else:
                            save_patch = patch.object(cli, "save_folder", side_effect=OSError(errno.ENOSPC, "simulated disk full"))
                        with save_patch:
                            code, out, err = self._run_cli(
                                "retry", task_id, "--redownload", "--folder", str(failed_dir), "--browser", "none"
                            )
                        self.assertEqual(code, 1, out + err)
                        row_b = self._read_item(task_id)
                        self.assertEqual(row_b["receipt"], row_a["receipt"])
                        file_b = Path(row_b["ready"]["files"][0]["path"])
                        stage_b = Path(row_b["stage"])
                        self.assertEqual(file_b.read_bytes(), CONTENT_B)
                        self.assertEqual(row_b["ready"]["files"][0]["sha256"], sha256(CONTENT_B))
                        if protect_stage:
                            self.assertIn(str(stage_b), row_b.get("protected_stages", []))
                        else:
                            self.assertNotIn(str(stage_b), row_b.get("protected_stages", []))

                        # Verify A's old Photos receipt: must clean A's original, NEVER delete B,
                        # NEVER clear ready, and NEVER mark item completed.
                        self.managed.write_bytes(CONTENT_A)
                        code, out, err = self._run_cli("recover", task_id, "--verify")
                        self.assertEqual(code, 0, out + err)
                        self.assertFalse(orig_a.exists())
                        self.assertEqual(self.managed.read_bytes(), CONTENT_A)
                        self.assertTrue(file_b.is_file(), "Newer download B was deleted by recover --verify")
                        self.assertEqual(file_b.read_bytes(), CONTENT_B)

                        row_after = self._read_item(task_id)
                        self.assertNotEqual(row_after["status"], "completed")
                        self.assertIsNotNone(row_after["ready"])
                        self.assertEqual(row_after["ready"]["files"][0]["sha256"], sha256(CONTENT_B))
                        self.assertIsNone(row_after.get("receipt"))
                        self.assertIn(f"linkget recover {task_id}", out)

                        # linkget clean must refuse B's stage while unrecovered.
                        self._clean_refuses_stage(stage_b, expected_reason="incomplete_task")
                        self.assertEqual(file_b.read_bytes(), CONTENT_B)

                        # Retained B can afterwards be recovered to a folder.
                        recovered_dir = self.root / f"recovered-{engine.__name__}-{protect_stage}"
                        code, out, err = self._run_cli("recover", task_id, "--folder", str(recovered_dir))
                        self.assertEqual(code, 0, out + err)
                        recovered_file = recovered_dir / file_b.name
                        self.assertTrue(recovered_file.is_file())
                        self.assertEqual(recovered_file.read_bytes(), CONTENT_B)
                    finally:
                        patcher.stop()

    def test_verify_old_receipt_keeps_same_bytes_if_stage_is_protected(self):
        self._reset_app()
        state = {"payload": CONTENT_A, "key": "one"}
        patcher = self._patch_native(xiaohongshu, state)
        try:
            code, out, err = self._run_cli(URL, "--photos", "--browser", "none")
            self.assertEqual(code, 1, out + err)
            task_id = jobs.all_journals()[0].identifier
            orig_a = Path(self._read_item(task_id)["receipt"]["staged"][0]["path"])

            # Redownload identical bytes A to a folder whose copy fails -> stage is protected.
            def fail_copy(source, target, **kwargs):
                raise OSError(errno.ENOSPC, "simulated disk full")
            with patch.object(ownership, "copy", side_effect=fail_copy):
                code, out, err = self._run_cli(
                    "retry", task_id, "--redownload", "--folder", str(self.root / "fail-same"), "--browser", "none"
                )
            self.assertEqual(code, 1, out + err)
            row = self._read_item(task_id)
            stage2 = Path(row["stage"])
            file2 = Path(row["ready"]["files"][0]["path"])
            self.assertIn(str(stage2), row.get("protected_stages", []))
            self.assertEqual(file2.read_bytes(), CONTENT_A)

            self.managed.write_bytes(CONTENT_A)
            code, out, err = self._run_cli("recover", task_id, "--verify")
            self.assertEqual(code, 0, out + err)
            self.assertFalse(orig_a.exists())
            self.assertTrue(file2.is_file(), "Protected stage file was deleted by recover --verify")
            self.assertEqual(file2.read_bytes(), CONTENT_A)
            after = self._read_item(task_id)
            self.assertNotEqual(after["status"], "completed")
            self.assertIsNotNone(after["ready"])
            self._clean_refuses_stage(stage2, expected_reason="incomplete_task")
        finally:
            patcher.stop()

    def test_verify_same_generation_receipt_cleans_stage_and_completes(self):
        for engine in (xiaohongshu, douyin):
            with self.subTest(engine=engine.__name__):
                self._reset_app()
                state = {"payload": CONTENT_A, "key": "one"}
                patcher = self._patch_native(engine, state)
                try:
                    link = self._link_for(engine)
                    code, out, err = self._run_cli(link, "--photos", "--browser", "none")
                    self.assertEqual(code, 1, out + err)
                    task_id = jobs.all_journals()[0].identifier
                    row = self._read_item(task_id)
                    stage = Path(row["stage"])
                    orig = Path(row["receipt"]["staged"][0]["path"])
                    self.assertTrue(stage.is_dir())
                    self.assertEqual(orig.read_bytes(), CONTENT_A)

                    self.managed.write_bytes(CONTENT_A)
                    code, out, err = self._run_cli("recover", task_id, "--verify")
                    self.assertEqual(code, 0, out + err)
                    self.assertFalse(orig.exists())
                    self.assertFalse(stage.exists())
                    self.assertEqual(self.managed.read_bytes(), CONTENT_A)
                    done = self._read_item(task_id)
                    self.assertEqual(done["status"], "completed")
                    self.assertIsNone(done.get("ready"))
                    self.assertIsNone(done.get("receipt"))
                finally:
                    patcher.stop()

    # --- Bug 2 (P1): folder recovery must route deletion through staging.cleanup ---

    def test_folder_recovery_preserves_other_task_duplicate_and_clean_refuses_stage(self):
        for engine in (xiaohongshu, douyin):
            for mode in ("download-into-stage", "recover-into-stage", "protected-stage", "pending-receipt"):
                with self.subTest(engine=engine.__name__, mode=mode):
                    self._reset_app()
                    state = {"payload": CONTENT_A, "key": "one"}
                    patcher = self._patch_native(engine, state)
                    try:
                        link = self._link_for(engine)
                        if mode == "protected-stage":
                            def fail_copy(source, target, **kwargs):
                                raise OSError(errno.ENOSPC, "simulated disk full")
                            with patch.object(ownership, "copy", side_effect=fail_copy):
                                code, out, err = self._run_cli(link, "--folder", str(self.root / "fail-dest"), "--browser", "none")
                        elif mode == "pending-receipt":
                            code, out, err = self._run_cli(link, "--photos", "--browser", "none")
                        else:
                            with patch.object(cli, "save_folder", side_effect=OSError(errno.ENOSPC, "simulated disk full")):
                                code, out, err = self._run_cli(link, "--folder", str(self.root / "fail-dest"), "--browser", "none")
                        self.assertEqual(code, 1, out + err)
                        task1_id = jobs.all_journals()[0].identifier
                        row1 = self._read_item(task1_id)
                        stage1 = Path(row1["stage"])
                        file1 = Path(row1["ready"]["files"][0]["path"])
                        self.assertEqual(file1.read_bytes(), CONTENT_A)

                        if mode == "download-into-stage":
                            # Another task saves into stage1/media and records file1 as a verified duplicate.
                            code, out, err = self._run_cli(link, "--folder", str(file1.parent), "--browser", "none")
                            self.assertEqual(code, 0, out + err)
                            task2_id = next(j.identifier for j in jobs.all_journals() if j.identifier != task1_id)
                            dest2 = self._read_item(task2_id)["destination_files"][0]
                            self.assertEqual(dest2["path"], str(file1))
                            self.assertFalse(dest2["created"])
                        elif mode == "recover-into-stage":
                            # Another task originally targeted another folder, failed, then recovered into stage1/media.
                            with patch.object(cli, "save_folder", side_effect=OSError(errno.ENOSPC, "simulated disk full")):
                                code, out, err = self._run_cli(link, "--folder", str(self.root / "other-dest"), "--browser", "none")
                            self.assertEqual(code, 1, out + err)
                            task2_id = next(j.identifier for j in jobs.all_journals() if j.identifier != task1_id)
                            code, out, err = self._run_cli("recover", task2_id, "--folder", str(file1.parent))
                            self.assertEqual(code, 0, out + err)
                            dest2 = self._read_item(task2_id)["destination_files"][0]
                            self.assertEqual(dest2["path"], str(file1))

                        recovered = self.root / f"rec2-{engine.__name__}-{mode}"
                        code, out, err = self._run_cli("recover", task1_id, "--folder", str(recovered))
                        self.assertEqual(code, 0, out + err)
                        self.assertEqual((recovered / file1.name).read_bytes(), CONTENT_A)

                        # The stage file CONTENT must survive in all four protected cases!
                        self.assertTrue(file1.is_file(), f"Stage file deleted in mode={mode}")
                        self.assertEqual(file1.read_bytes(), CONTENT_A)

                        expected_reason = {
                            "download-into-stage": "overlaps_protected_path",
                            "recover-into-stage": "overlaps_protected_path",
                            "protected-stage": "protected_stage",
                            "pending-receipt": "unverified_photos_receipt",
                        }[mode]
                        self._clean_refuses_stage(stage1, expected_reason=expected_reason)
                        self.assertEqual(file1.read_bytes(), CONTENT_A)
                    finally:
                        patcher.stop()

    def test_normal_native_folder_recovery_removes_stage(self):
        for engine in (xiaohongshu, douyin):
            with self.subTest(engine=engine.__name__):
                self._reset_app()
                state = {"payload": CONTENT_A, "key": "one"}
                patcher = self._patch_native(engine, state)
                try:
                    link = self._link_for(engine)
                    with patch.object(cli, "save_folder", side_effect=OSError(errno.ENOSPC, "simulated disk full")):
                        code, out, err = self._run_cli(link, "--folder", str(self.root / "fail-normal"), "--browser", "none")
                    self.assertEqual(code, 1, out + err)
                    task_id = jobs.all_journals()[0].identifier
                    row = self._read_item(task_id)
                    stage = Path(row["stage"])
                    file_a = Path(row["ready"]["files"][0]["path"])
                    self.assertEqual(file_a.read_bytes(), CONTENT_A)

                    recovered = self.root / f"rec-normal-{engine.__name__}"
                    code, out, err = self._run_cli("recover", task_id, "--folder", str(recovered))
                    self.assertEqual(code, 0, out + err)
                    self.assertEqual((recovered / file_a.name).read_bytes(), CONTENT_A)
                    self.assertFalse(stage.exists())
                    self.assertEqual(self._read_item(task_id)["status"], "completed")
                finally:
                    patcher.stop()

    # --- Bug 3 (P1): transfers.invalidate() must protect the stage holding rejected bytes ---

    def test_content_rejected_by_the_format_check_survives_a_later_retry(self):
        for engine in (xiaohongshu, douyin):
            with self.subTest(engine=engine.__name__):
                self._reset_app()
                state = {"payload": CONTENT_A, "key": "one"}
                patcher = self._patch_native(engine, state)
                try:
                    link = self._link_for(engine)
                    saved_dir = self.root / f"saved-probe-{engine.__name__}"

                    def fail_probe(files, variants=None):
                        rows = media.inspect_files(files, variants)
                        rows[0]["probe_ok"] = False
                        return rows

                    with patch.object(cli, "inspect_files", side_effect=fail_probe):
                        code, out, err = self._run_cli(link, "--folder", str(saved_dir), "--browser", "none")
                    self.assertEqual(code, 1, out + err)
                    task_id = jobs.all_journals()[0].identifier
                    row_a = self._read_item(task_id)
                    stage_a = Path(row_a["stage"])
                    file_a = Path(row_a["media_progress"]["items"][0]["path"])
                    self.assertEqual(file_a.read_bytes(), CONTENT_A)

                    # Ordinary retry gets different bytes B from the same URL and saves B.
                    state["payload"] = CONTENT_B
                    code, out, err = self._run_cli("retry", task_id, "--browser", "none")
                    self.assertEqual(code, 0, out + err)

                    # B is saved to destination, AND A's exact bytes survive in stage_a.
                    saved_files = list(saved_dir.iterdir())
                    self.assertEqual(len(saved_files), 1)
                    self.assertEqual(saved_files[0].read_bytes(), CONTENT_B)
                    self.assertTrue(file_a.is_file(), "Probe-rejected content A was deleted during ordinary retry")
                    self.assertEqual(file_a.read_bytes(), CONTENT_A)

                    # linkget clean must refuse stage_a because it is protected.
                    self._clean_refuses_stage(stage_a, expected_reason="protected_stage")
                    self.assertEqual(file_a.read_bytes(), CONTENT_A)
                finally:
                    patcher.stop()

    def test_ordinary_gap_filling_retry_does_not_widen_retention(self):
        from urllib.error import URLError

        self._reset_app()
        failed_keys = {"two"}

        def serve(req, **kwargs):
            url = req.full_url
            if url == URL:
                note = {
                    "noteId": NOTE,
                    "type": "normal",
                    "imageList": [{"fileId": "notes/one"}, {"fileId": "notes/two"}],
                }
                body = ("window.__INITIAL_STATE__=" + json.dumps({"note": {"noteDetailMap": {NOTE: {"note": note}}}})).encode()
                return Response(body)
            if url.endswith("/two") and "two" in failed_keys:
                raise URLError("transient reset")
            return Response(CONTENT_A if url.endswith("/one") else CONTENT_B)

        saved_dir = self.root / "saved-gap"
        with patch.object(xiaohongshu, "build_opener") as opener:
            opener.return_value.open.side_effect = serve
            code, out, err = self._run_cli(URL, "--folder", str(saved_dir), "--browser", "none")
            self.assertEqual(code, 1, out + err)
            task_id = jobs.all_journals()[0].identifier
            row1 = self._read_item(task_id)
            stage1 = Path(row1["stage"])
            self.assertEqual(row1.get("protected_stages", []), [])

            failed_keys.clear()
            code, out, err = self._run_cli("retry", task_id, "--browser", "none")
            self.assertEqual(code, 0, out + err)
            self.assertFalse(stage1.exists())
            self.assertEqual(len(list(saved_dir.iterdir())), 2)

    def test_folder_recovery_with_prepared_live_pair_keeps_unowned_tool_output_stage(self):
        self._reset_app()
        motion = b"\x00\x00\x00\x18ftypmp42" + b"generated motion fixture" * 8
        page = self.root / "douyin-live-page.json"
        item = {
            "aweme_id": "123",
            "images": [
                {
                    "url_list": ["https://cdn.example/still"],
                    "video": {"width": 16, "height": 16, "play_addr": {"url_list": ["https://cdn.example/motion"]}},
                }
            ],
        }
        page.write_text(json.dumps(item))

        def serve(req, **kwargs):
            return Response(motion if req.full_url.endswith("/motion") else CONTENT_A)

        def fake_prepare_pairs(files, live_pairs, directory):
            directory.mkdir()
            still = directory / "linkget-live-test.png"
            mov = directory / "linkget-live-test.mov"
            still.write_bytes(CONTENT_A + b"exif")
            mov.write_bytes(motion + b"exif")
            return [ownership.FileList([still, mov], [ownership.FileProof.observe(still), ownership.FileProof.observe(mov)])]

        with patch.object(douyin, "build_opener") as opener, \
                patch.object(cli, "save_folder", side_effect=OSError(errno.ENOSPC, "simulated disk full")), \
                patch.object(cli, "inspect_files", side_effect=lambda files, variants=None: [{"file": p.name, "kind": "video" if p.suffix == ".mp4" else "image", "probe_ok": True, "source": "original"} for p in files]):
            opener.return_value.open.side_effect = serve
            code, out, err = self._run_cli(
                "https://www.douyin.com/note/123",
                "--page-data", str(page),
                "--browser", "none",
                "--folder", str(self.root / "live-fail"),
            )
        self.assertEqual(code, 1, out + err)
        task_id = jobs.all_journals()[0].identifier
        row = self._read_item(task_id)
        stage = Path(row["stage"])
        row["ready"]["evidence"]["motion_metadata_complete"] = True
        task = jobs.Journal.load(task_id)
        task.data["items"][0] = row
        task.write()

        recovered = self.root / "live-recovered"
        with patch.object(preflight, "destination"), \
                patch.object(recovery, "prepare_pairs", side_effect=fake_prepare_pairs), \
                patch.object(recovery, "inspect_files", side_effect=lambda files, variants=None: [{"file": p.name, "kind": "video" if p.suffix == ".mp4" else "image", "probe_ok": True, "source": "original"} for p in files]):
            code, out, err = self._run_cli("recover", task_id, "--folder", str(recovered), "--live-photos")
        self.assertEqual(code, 0, out + err)
        self.assertTrue((recovered / "Live Photos" / "linkget-live-test.png").is_file())
        self.assertTrue((recovered / "Live Photos" / "linkget-live-test.mov").is_file())
        # External Swift/ExifTool transformed pair outputs have created=False, so stage is retained safely.
        self.assertTrue(stage.is_dir())
        self.assertEqual(self._read_item(task_id)["status"], "completed")

    # --- Sibling path: X Article promotion must not rmtree a stage containing files ---

    def test_x_article_promotion_preserves_downloaded_files_in_stage(self):
        self._reset_app()
        out_root = self.root / "x-article-out"
        sample_article = {
            "title": "Sample Article",
            "author": "author",
            "url": "https://x.com/author/status/2124506790020948428",
            "blocks": [{"type": "paragraph", "text": "hello"}],
            "assets": [],
        }
        kept_media = []

        def fake_dl_run(command, stdout=None, stderr=None, stdin=None, **kwargs):
            idx = command.index("--directory") + 1
            media_dir = Path(command[idx])
            photo = media_dir / "tweet_photo.png"
            photo.write_bytes(CONTENT_A)
            kept_media.append(photo)
            stdout.write("[twitter][warning] 2124506790020948428: Error while processing article data (KeyError: 'legacy')\n")
            return CompletedProcess(command, 0)

        with patch.object(cli, "find_tool", side_effect=lambda n: n if n == "gallery-dl" else None), \
                patch.object(cli, "run_process", side_effect=fake_dl_run), \
                patch.object(x_article, "fetch_via_gallery_dl", return_value=sample_article), \
                patch.object(cli, "_acquire_x_article", return_value=sample_article), \
                patch.object(article_archive, "write_article_bundle", return_value=({"title": "Sample Article", "assets_downloaded": 0, "assets_failed": 0}, [])), \
                patch.object(web_article.socket, "getaddrinfo", return_value=[(2, 1, 6, "", ("93.184.216.34", 0))]):
            code, out, err = self._run_cli(
                "https://x.com/author/status/2124506790020948428",
                "--folder", str(out_root),
                "--browser", "none",
            )
        self.assertEqual(code, 0, out + err)
        self.assertEqual(len(kept_media), 1)
        self.assertTrue(kept_media[0].is_file(), "X Article promotion rmtree deleted downloaded tweet media")
        self.assertEqual(kept_media[0].read_bytes(), CONTENT_A)
        task_id = jobs.all_journals()[0].identifier
        row = self._read_item(task_id)
        stage = Path(row["stage"])
        self.assertIn(str(stage.resolve()), row.get("protected_stages", []))
        self._clean_refuses_stage(stage, expected_reason="protected_stage")
        self.assertEqual(kept_media[0].read_bytes(), CONTENT_A)

    def test_discard_empty_pins_media_dir_identity_and_checks_before_removing_log(self):
        import argparse

        for mode in ("clean", "swapped", "late"):
            with self.subTest(mode=mode):
                self._reset_app()
                stage = Path(tempfile.mkdtemp(prefix="linkget-"))
                media_dir = stage / "media"
                media_dir.mkdir()
                pinned_dirs = [(ownership.canonical(media_dir), staging.identity(media_dir))]
                stage_id = staging.identity(stage)
                journal = jobs.Journal.create(["https://x.com/author/status/123"], argparse.Namespace())
                with jobs.item(journal, 1):
                    jobs.record(stage=str(stage.resolve()), stage_identity=stage_id, status="running")
                    log_path = stage / "download.log"
                    with ownership.Writer(log_path, register=True) as writer:
                        writer.write(b"log")
                        proof = writer.seal()
                    if mode == "swapped":
                        media_dir.rename(self.root / f"prior-{mode}")
                        media_dir.mkdir()
                    elif mode == "late":
                        (media_dir / "late.png").write_bytes(CONTENT_A)
                    removed = staging.discard_empty(stage, stage_id, proof, pinned_dirs)
                if mode == "clean":
                    self.assertTrue(removed)
                    self.assertFalse(stage.exists())
                else:
                    self.assertFalse(removed)
                    self.assertTrue(log_path.is_file(), f"download.log removed prematurely in mode={mode}")
                    self.assertTrue(media_dir.is_dir())
                    if mode == "late":
                        self.assertEqual((media_dir / "late.png").read_bytes(), CONTENT_A)

    def test_verify_after_folder_recovery_of_newer_gen_preserves_stage_and_dest_files(self):
        for engine in (xiaohongshu, douyin):
            with self.subTest(engine=engine.__name__):
                self._reset_app()
                state = {"payload": CONTENT_A, "key": "one"}
                patcher = self._patch_native(engine, state)
                try:
                    link = self._link_for(engine)
                    code, out, err = self._run_cli(link, "--photos", "--browser", "none")
                    self.assertEqual(code, 1, out + err)
                    task_id = jobs.all_journals()[0].identifier
                    orig_a = Path(self._read_item(task_id)["receipt"]["staged"][0]["path"])

                    # Redownload newer content B whose save fails without protecting stage2.
                    state["payload"] = CONTENT_B
                    with patch.object(cli, "save_folder", side_effect=OSError(errno.ENOSPC, "simulated disk full")):
                        code, out, err = self._run_cli(
                            "retry", task_id, "--redownload", "--folder", str(self.root / f"fail-p0-{engine.__name__}"), "--browser", "none"
                        )
                    self.assertEqual(code, 1, out + err)
                    row_b = self._read_item(task_id)
                    stage_b = Path(row_b["stage"])
                    file_b = Path(row_b["ready"]["files"][0]["path"])
                    self.assertNotIn(str(stage_b), row_b.get("protected_stages", []))
                    self.assertEqual(file_b.read_bytes(), CONTENT_B)

                    # Recover B to a folder: clears ready, marks completed, keeps stage_b due to pending receipt A.
                    out_dir = self.root / f"saved-p0-{engine.__name__}"
                    code, out, err = self._run_cli("recover", task_id, "--folder", str(out_dir))
                    self.assertEqual(code, 0, out + err)
                    saved_b = out_dir / file_b.name
                    self.assertEqual(saved_b.read_bytes(), CONTENT_B)
                    self.assertIsNone(self._read_item(task_id).get("ready"))

                    # User replaces the saved folder copy; stage_b/media/file_b is now the ONLY copy of B.
                    saved_b.write_bytes(b"replaced by user")
                    self.managed.write_bytes(CONTENT_A)

                    code, out, err = self._run_cli("recover", task_id, "--verify")
                    self.assertEqual(code, 0, out + err)
                    self.assertFalse(orig_a.exists())
                    self.assertTrue(file_b.is_file(), "Last remaining copy of B was deleted by recover --verify")
                    self.assertEqual(file_b.read_bytes(), CONTENT_B)

                    after = self._read_item(task_id)
                    self.assertIn(str(stage_b.resolve()), after.get("protected_stages", []))
                    dest_paths = {str(path) for path in staging.saved_paths(after)}
                    self.assertIn(str(saved_b.resolve()), dest_paths)

                    # clean --apply --older-than 0s must refuse stage_b so the last copy of B survives.
                    self._clean_refuses_stage(stage_b, expected_reason="protected_stage")
                    self.assertEqual(file_b.read_bytes(), CONTENT_B)
                finally:
                    patcher.stop()

    def test_verify_completes_after_mid_loop_permission_error_via_generation_link(self):
        self._reset_app()
        photos_id2 = "A1FB5033-D91F-4403-B3B0-0F6CB14B09AF/L0/001"
        managed2 = self.library / "originals" / "A" / (photos_id2[:36] + ".png")
        managed2.parent.mkdir(parents=True, exist_ok=True)

        def serve(req, **kwargs):
            url = req.full_url
            if url == URL:
                note = {
                    "noteId": NOTE,
                    "type": "normal",
                    "imageList": [{"fileId": "notes/one"}, {"fileId": "notes/two"}],
                }
                body = ("window.__INITIAL_STATE__=" + json.dumps({"note": {"noteDetailMap": {NOTE: {"note": note}}}})).encode()
                return Response(body)
            return Response(CONTENT_A if url.endswith("/one") else CONTENT_B)

        with patch.object(xiaohongshu, "build_opener") as opener, \
                patch.object(destinations, "_run_photos_importer", return_value=(2, 0, [1, 2], [PHOTOS_ID, photos_id2])):
            opener.return_value.open.side_effect = serve
            code, out, err = self._run_cli(URL, "--photos", "--browser", "none")
        self.assertEqual(code, 1, out + err)
        task_id = jobs.all_journals()[0].identifier
        row = self._read_item(task_id)
        stage = Path(row["stage"])
        self.assertIn("generation", row["receipt"])

        self.managed.write_bytes(CONTENT_A)
        managed2.write_bytes(CONTENT_B)
        real_remove = ownership.FileProof.remove

        def fail_second(proof_self):
            if proof_self.sha256 == sha256(CONTENT_B):
                raise PermissionError("transient EACCES on second original")
            return real_remove(proof_self)

        with patch.object(ownership.FileProof, "remove", fail_second):
            code1, out1, err1 = self._run_cli("recover", task_id, "--verify")
        self.assertEqual(code1, 1, out1 + err1)
        pruned = self._read_item(task_id)
        self.assertEqual(len(pruned["receipt"]["staged"]), 1)
        self.assertIn("generation", pruned["receipt"])

        # Second --verify succeeds and completes the same generation instead of reporting a newer download.
        code2, out2, err2 = self._run_cli("recover", task_id, "--verify")
        self.assertEqual(code2, 0, out2 + err2)
        done = self._read_item(task_id)
        self.assertEqual(done["status"], "completed")
        self.assertIsNone(done.get("ready"))
        self.assertIsNone(done.get("receipt"))
        self.assertFalse(stage.exists())

    def test_verify_of_an_older_receipt_keeps_an_unsaved_redownload_of_the_same_bytes(self):
        for legacy in (False, True):
            with self.subTest(legacy=legacy):
                self._reset_app()
                two_files = False

                def serve(req, **kwargs):
                    url = req.full_url
                    if url == URL:
                        items = [{"fileId": "notes/one"}] + ([{"fileId": "notes/two"}] if two_files else [])
                        note = {"noteId": NOTE, "type": "normal", "imageList": items}
                        body = ("window.__INITIAL_STATE__=" + json.dumps({"note": {"noteDetailMap": {NOTE: {"note": note}}}})).encode()
                        return Response(body)
                    return Response(CONTENT_A)

                with patch.object(xiaohongshu, "build_opener") as opener:
                    opener.return_value.open.side_effect = serve
                    code, out, err = self._run_cli(URL, "--photos", "--browser", "none")
                    self.assertEqual(code, 1, out + err)
                    task_id = jobs.all_journals()[0].identifier
                    if legacy:
                        j = jobs.Journal.load(task_id)
                        j.data["items"][0]["receipt"].pop("generation", None)
                        j.write()

                    two_files = True
                    with patch.object(cli, "save_folder", side_effect=OSError(errno.ENOSPC, "simulated disk full")):
                        code, out, err = self._run_cli(
                            "retry", task_id, "--redownload", "--folder", str(self.root / f"dup-fail-{legacy}"), "--browser", "none"
                        )
                    self.assertEqual(code, 1, out + err)
                    row = self._read_item(task_id)
                    stage2 = Path(row["stage"])
                    ready_paths = [Path(item["path"]) for item in row["ready"]["files"]]
                    self.assertEqual(len(ready_paths), 2)

                    self.managed.write_bytes(CONTENT_A)
                    code, out, err = self._run_cli("recover", task_id, "--verify")
                    self.assertEqual(code, 0, out + err)
                    after = self._read_item(task_id)
                    self.assertEqual(self.managed.read_bytes(), CONTENT_A)
                    if legacy:
                        # Old receipts do not name their stage. Photos holds these exact bytes.
                        self.assertEqual(after["status"], "completed")
                        continue
                    for path in ready_paths:
                        self.assertEqual(path.read_bytes(), CONTENT_A)
                    self.assertNotEqual(after["status"], "completed")
                    self.assertIsNotNone(after.get("ready"))
                    self._clean_refuses_stage(stage2, expected_reason="incomplete_task")

    def test_verify_missing_ready_file_keeps_receipt_fails_and_suggests_redownload(self):
        self._reset_app()
        state = {"payload": CONTENT_A, "key": "one"}
        patcher = self._patch_native(xiaohongshu, state)
        try:
            code, out, err = self._run_cli(URL, "--photos", "--browser", "none")
            self.assertEqual(code, 1, out + err)
            task_id = jobs.all_journals()[0].identifier
            row = self._read_item(task_id)
            orig_a = Path(row["receipt"]["staged"][0]["path"])
            ready_file = Path(row["ready"]["files"][0]["path"])
            ready_file.unlink()
            self.managed.write_bytes(CONTENT_A)

            code, out, err = self._run_cli("recover", task_id, "--verify")
            self.assertEqual(code, 1, out + err)
            after = self._read_item(task_id)
            self.assertIsNotNone(after.get("receipt"))
            self.assertTrue(orig_a.is_file(), "Retained original removed despite invalid/missing ready evidence")
            self.assertEqual(orig_a.read_bytes(), CONTENT_A)
            combined = out + err
            self.assertIn(f"linkget retry {task_id} --redownload", combined)
            self.assertNotIn(f"linkget recover {task_id}", combined)
        finally:
            patcher.stop()

    def test_legacy_format_validation_error_journal_protects_stage_on_ordinary_retry(self):
        self._reset_app()
        state = {"payload": CONTENT_A, "key": "one"}
        patcher = self._patch_native(xiaohongshu, state)
        try:
            saved_dir = self.root / "saved-legacy-probe"

            def fail_probe(files, variants=None):
                rows = media.inspect_files(files, variants)
                rows[0]["probe_ok"] = False
                return rows

            with patch.object(cli, "inspect_files", side_effect=fail_probe):
                code, out, err = self._run_cli(URL, "--folder", str(saved_dir), "--browser", "none")
            self.assertEqual(code, 1, out + err)
            task_id = jobs.all_journals()[0].identifier
            # Simulate a journal written by an older version before invalidate() protected stages.
            j = jobs.Journal.load(task_id)
            j.data["items"][0]["protected_stages"] = []
            j.write()
            row_a = self._read_item(task_id)
            stage_a = Path(row_a["stage"])
            file_a = Path(row_a["media_progress"]["items"][0]["path"])
            self.assertEqual(row_a["media_progress"]["items"][0]["error_type"], "FormatValidationError")
            self.assertEqual(file_a.read_bytes(), CONTENT_A)

            # Ordinary retry gets different bytes B and saves B.
            state["payload"] = CONTENT_B
            code, out, err = self._run_cli("retry", task_id, "--browser", "none")
            self.assertEqual(code, 0, out + err)
            saved_files = list(saved_dir.iterdir())
            self.assertEqual(len(saved_files), 1)
            self.assertEqual(saved_files[0].read_bytes(), CONTENT_B)
            self.assertTrue(file_a.is_file(), "Legacy FormatValidationError stage file A was deleted on retry")
            self.assertEqual(file_a.read_bytes(), CONTENT_A)
            self.assertIn(str(stage_a.resolve()), self._read_item(task_id).get("protected_stages", []))

            # clean --apply --older-than 0s must refuse stage_a so A's only copy survives.
            self._clean_refuses_stage(stage_a, expected_reason="protected_stage")
            self.assertEqual(file_a.read_bytes(), CONTENT_A)
        finally:
            patcher.stop()

    # --- Content rule: a stage is removable only if all of its content is saved ---

    def _unsaved_earlier_stage(self, engine, state):
        """A fails its format check, then an ordinary retry gets B and cannot save it."""
        def fail_probe(files, variants=None):
            rows = media.inspect_files(files, variants)
            rows[0]["probe_ok"] = False
            return rows

        folder = str(self.root / f"never-{engine.__name__}")
        with patch.object(cli, "inspect_files", side_effect=fail_probe):
            code, out, err = self._run_cli(self._link_for(engine), "--folder", folder, "--browser", "none")
        self.assertEqual(code, 1, out + err)
        task_id = jobs.all_journals()[0].identifier
        file_a = Path(self._read_item(task_id)["media_progress"]["items"][0]["path"])
        state["payload"] = CONTENT_B
        with patch.object(cli, "save_folder", side_effect=OSError(errno.ENOSPC, "simulated disk full")):
            code, out, err = self._run_cli("retry", task_id, "--browser", "none")
        self.assertEqual(code, 1, out + err)
        self.assertEqual(file_a.read_bytes(), CONTENT_A)
        return task_id, file_a

    def test_saving_a_later_download_keeps_unsaved_content_of_an_earlier_stage(self):
        for engine in (xiaohongshu, douyin):
            for route in ("folder", "photos", "photos-then-folder"):
                with self.subTest(engine=engine.__name__, route=route):
                    self._reset_app()
                    state = {"payload": CONTENT_A, "key": "one"}
                    patcher = self._patch_native(engine, state)
                    try:
                        task_id, file_a = self._unsaved_earlier_stage(engine, state)
                        stage_b = Path(self._read_item(task_id)["stage"])
                        if route != "folder":
                            code, out, err = self._run_cli("recover", task_id, "--photos")
                            self.assertEqual(code, 1, out + err)
                        if route != "photos":
                            code, out, err = self._run_cli(
                                "recover", task_id, "--folder", str(self.root / f"{engine.__name__}-{route}"))
                            self.assertEqual(code, 0, out + err)
                        if route != "folder":
                            self.managed.write_bytes(CONTENT_B)
                            code, out, err = self._run_cli("recover", task_id, "--verify")
                            self.assertEqual(code, 0, out + err)
                        self.assertEqual(self._read_item(task_id)["status"], "completed")
                        self.assertFalse(stage_b.exists(), "The saved download should still be cleaned up")
                        self.assertEqual(file_a.read_bytes(), CONTENT_A)
                        self._clean_refuses_stage(file_a.parent.parent, expected_reason="protected_stage")
                        self.assertEqual(file_a.read_bytes(), CONTENT_A)
                    finally:
                        patcher.stop()

    def test_interrupted_verify_never_leaves_newer_content_unprotected(self):
        for engine, replaced_first, legacy in itertools.product((xiaohongshu, douyin), (True, False), (True, False)):
            with self.subTest(engine=engine.__name__, replaced_first=replaced_first, legacy=legacy):
                self._reset_app()
                state = {"payload": CONTENT_A, "key": "one"}
                patcher = self._patch_native(engine, state)
                try:
                    self._run_cli(self._link_for(engine), "--photos", "--browser", "none")
                    task_id = jobs.all_journals()[0].identifier
                    if legacy:
                        journal = jobs.Journal.load(task_id)
                        journal.data["items"][0]["receipt"].pop("generation")
                        journal.write()
                    state["payload"] = CONTENT_B
                    folder = self.root / f"interrupted-{engine.__name__}-{replaced_first}-{legacy}"
                    with patch.object(cli, "save_folder", side_effect=OSError(errno.ENOSPC, "simulated disk full")):
                        self._run_cli("retry", task_id, "--redownload", "--folder", str(folder), "--browser", "none")
                    file_b = Path(self._read_item(task_id)["ready"]["files"][0]["path"])
                    code, out, err = self._run_cli("recover", task_id, "--folder", str(folder))
                    self.assertEqual(code, 0, out + err)
                    if replaced_first:
                        (folder / file_b.name).write_bytes(b"replaced by user")
                    self.managed.write_bytes(CONTENT_A)
                    update = jobs.Journal.update

                    def stop_after_receipt(journal, index, **changes):
                        update(journal, index, **changes)
                        if "receipt" in changes and journal.data["items"][index - 1]["receipt"] is None:
                            raise KeyboardInterrupt

                    with patch.object(jobs.Journal, "update", stop_after_receipt):
                        try:
                            self._run_cli("recover", task_id, "--verify")
                        except KeyboardInterrupt:
                            pass
                    self.assertIsNone(self._read_item(task_id)["receipt"])
                    (folder / file_b.name).write_bytes(b"replaced by user")
                    self._run_cli("recover", task_id, "--verify")
                    self._clean_refuses_stage(file_b.parent.parent, expected_reason="protected_stage")
                    self.assertEqual(file_b.read_bytes(), CONTENT_B)
                finally:
                    patcher.stop()

    def test_verify_completes_a_post_with_repeated_images(self):
        def serve(req, **kwargs):
            if req.full_url != URL:
                return Response(CONTENT_A)
            note = {"noteId": NOTE, "type": "normal", "imageList": [{"fileId": "notes/one"}, {"fileId": "notes/two"}]}
            return Response(("window.__INITIAL_STATE__=" + json.dumps(
                {"note": {"noteDetailMap": {NOTE: {"note": note}}}})).encode())

        for legacy in (False, True):
            with self.subTest(legacy=legacy), patch.object(xiaohongshu, "build_opener") as opener:
                self._reset_app()
                opener.return_value.open.side_effect = serve
                self._run_cli(URL, "--photos", "--browser", "none")
                journal = jobs.all_journals()[0]
                row = journal.data["items"][0]
                self.assertEqual((len(row["ready"]["files"]), len(row["receipt"]["files"])), (2, 1))
                if legacy:
                    row["receipt"].pop("generation")
                    journal.write()
                self.managed.write_bytes(CONTENT_A)
                code, out, err = self._run_cli("recover", journal.identifier, "--verify")
                self.assertEqual(code, 0, out + err)
                self.assertEqual(self._read_item(journal.identifier)["status"], "completed")
                self.assertFalse(Path(row["stage"]).exists())

    def test_verify_completes_after_a_failed_folder_copy_of_the_same_download(self):
        for engine in (xiaohongshu, douyin):
            with self.subTest(engine=engine.__name__):
                self._reset_app()
                patcher = self._patch_native(engine, {"payload": CONTENT_A, "key": "one"})
                try:
                    self._run_cli(self._link_for(engine), "--photos", "--browser", "none")
                    task_id = jobs.all_journals()[0].identifier
                    with patch.object(ownership, "copy", side_effect=OSError(errno.ENOSPC, "simulated disk full")):
                        code, out, err = self._run_cli("recover", task_id, "--folder", str(self.root / "full"))
                    self.assertEqual(code, 1, out + err)
                    self.managed.write_bytes(CONTENT_A)
                    code, out, err = self._run_cli("recover", task_id, "--verify")
                    self.assertEqual(code, 0, out + err)
                    self.assertNotIn("not saved yet", out + err)
                    self.assertEqual(self._read_item(task_id)["status"], "completed")
                finally:
                    patcher.stop()


    def _photos_task(self, payloads, *, legacy=False, before_import=None):
        """Import images whose managed copies appear only after the import."""
        def retain(files):
            if before_import is not None:
                before_import(files[0].parent)
            return photos.retain_originals(files)

        def serve(req, **kwargs):
            if req.full_url != URL:
                return Response(payloads[int(req.full_url[-1])])
            images = [{"fileId": f"notes/{number}"} for number in range(len(payloads))]
            note = {"noteId": NOTE, "type": "normal", "imageList": images}
            return Response(("window.__INITIAL_STATE__=" + json.dumps(
                {"note": {"noteDetailMap": {NOTE: {"note": note}}}})).encode())

        self._reset_app()
        assets = [ASSET_ID[:-1] + str(number) for number in range(len(payloads))]
        managed = [self.managed.with_name(asset + ".png") for asset in assets]
        for path in managed:
            path.unlink(missing_ok=True)
        imported = (len(payloads), 0, list(range(1, len(payloads) + 1)), [asset + "/L0/001" for asset in assets])
        with patch.object(xiaohongshu, "build_opener") as opener, patch.object(cli, "retain_originals", retain), \
                patch.object(destinations, "_run_photos_importer", return_value=imported):
            opener.return_value.open.side_effect = serve
            self._run_cli(URL, "--photos", "--browser", "none")
        journal = jobs.all_journals()[0]
        if legacy:
            journal.data["items"][0]["receipt"].pop("generation")
            journal.write()
        for path, payload in zip(managed, payloads):
            path.write_bytes(payload)
        return journal.identifier, managed

    def _verify_until_second_original_fails(self, task_id):
        remove, calls = ownership.FileProof.remove, []

        def fail_second(proof):
            calls.append(proof)
            if len(calls) == 2:
                raise PermissionError("simulated")
            return remove(proof)

        with patch.object(ownership.FileProof, "remove", fail_second):
            code, out, err = self._run_cli("recover", task_id, "--verify")
        self.assertEqual(code, 1, out + err)
        self.assertEqual(len(self._read_item(task_id)["receipt"]["files"]), 1)

    def test_resumed_verify_checks_photos_copies_verified_earlier(self):
        for legacy in (False, True):
            with self.subTest(legacy=legacy):
                task_id, managed = self._photos_task([CONTENT_A, CONTENT_B], legacy=legacy)
                row = self._read_item(task_id)
                stage = Path(row["stage"])
                self._verify_until_second_original_fails(task_id)
                managed[0].write_bytes(b"replaced")
                code, out, err = self._run_cli("recover", task_id, "--verify")
                self.assertEqual(code, 0, out + err)
                self.assertIn(f"linkget recover {task_id}", out + err)
                self.assertNotEqual(self._read_item(task_id)["status"], "completed")
                self._run_cli("clean", "--apply", "--older-than", "0s", "--json")
                self.assertEqual({path.read_bytes() for path in (stage / "media").iterdir()}, {CONTENT_A, CONTENT_B})
                folder = self.root / f"again-{legacy}"
                code, out, err = self._run_cli("recover", task_id, "--folder", str(folder))
                self.assertEqual(code, 0, out + err)
                self.assertEqual({path.read_bytes() for path in folder.iterdir()}, {CONTENT_A, CONTENT_B})

    def test_resumed_verify_completes_when_every_photos_copy_is_intact(self):
        for legacy in (False, True):
            with self.subTest(legacy=legacy):
                task_id, managed = self._photos_task([CONTENT_A, CONTENT_B], legacy=legacy)
                stage = Path(self._read_item(task_id)["stage"])
                self._verify_until_second_original_fails(task_id)
                code, out, err = self._run_cli("recover", task_id, "--verify")
                self.assertEqual(code, 0, out + err)
                row = self._read_item(task_id)
                self.assertEqual((row["status"], row["receipt"]), ("completed", None))
                self.assertFalse(stage.exists())
                self.assertEqual([path.read_bytes() for path in managed], [CONTENT_A, CONTENT_B])

    def test_verify_protects_files_added_to_the_imported_stage(self):
        task_id, _ = self._photos_task([CONTENT_A])
        added = Path(self._read_item(task_id)["stage"]) / "media" / "extra.png"
        added.write_bytes(CONTENT_B)
        code, out, err = self._run_cli("recover", task_id, "--verify")
        self.assertEqual(code, 0, out + err)
        self.assertEqual(self._read_item(task_id)["status"], "completed")
        self._clean_refuses_stage(added.parent.parent, expected_reason="protected_stage")
        self.assertEqual(added.read_bytes(), CONTENT_B)

    def test_verify_after_folder_recovery_protects_an_edited_stage_file(self):
        task_id, _ = self._photos_task([CONTENT_A])
        code, out, err = self._run_cli("recover", task_id, "--folder", str(self.root / "saved"))
        self.assertEqual(code, 0, out + err)
        edited = next((Path(self._read_item(task_id)["stage"]) / "media").iterdir())
        edited.write_bytes(CONTENT_B)
        code, out, err = self._run_cli("recover", task_id, "--verify")
        self.assertEqual(code, 0, out + err)
        self._clean_refuses_stage(edited.parent.parent, expected_reason="protected_stage")
        self.assertEqual(edited.read_bytes(), CONTENT_B)

    def test_verify_keeps_an_item_open_when_its_later_download_was_rejected(self):
        for audio in (False, True):
            with self.subTest(audio=audio):
                task_id, _ = self._photos_task([CONTENT_A])
                later = Path(tempfile.mkdtemp(prefix="linkget-"))
                (later / "media").mkdir()
                content = later / "media" / ("later.m4a" if audio else "later.png")
                content.write_bytes(CONTENT_B)
                journal = jobs.Journal.load(task_id)
                row = journal.data["items"][0]
                ready = {"files": jobs.snapshot([content]), "live_pairs": [], "prepared": [],
                         "evidence": {"audio_mode": True}} if audio else None
                row.update(previous_stages=[row["stage"]], stage=str(later),
                           stage_identity=staging.identity(later), ready=ready, media_progress=None)
                journal.write()
                code, out, err = self._run_cli("recover", task_id, "--verify")
                self.assertEqual(code, 0, out + err)
                expected = f"linkget recover {task_id} --folder PATH" if audio else f"linkget retry {task_id}"
                self.assertIn(expected, " ".join((out + err).split()))
                self.assertNotEqual(self._read_item(task_id)["status"], "completed")
                self.assertEqual(content.read_bytes(), CONTENT_B)

    def test_resumed_verify_notices_a_photos_copy_changed_while_it_runs(self):
        task_id, managed = self._photos_task([CONTENT_A, CONTENT_B])
        stage = Path(self._read_item(task_id)["stage"])
        self._verify_until_second_original_fails(task_id)
        update = jobs.Journal.update

        def replace_after_receipt(journal, index, **changes):
            update(journal, index, **changes)
            if "receipt" in changes and journal.data["items"][index - 1]["receipt"] is None:
                managed[0].write_bytes(b"replaced")

        with patch.object(jobs.Journal, "update", replace_after_receipt):
            code, out, err = self._run_cli("recover", task_id, "--verify")
        self.assertEqual(code, 1, out + err)
        self._clean_refuses_stage(stage)
        self.assertEqual({path.read_bytes() for path in (stage / "media").iterdir()}, {CONTENT_A, CONTENT_B})

    @unittest.skipIf(os.geteuid() == 0, "root can read every folder")
    def test_verify_protects_a_stage_it_cannot_read_completely(self):
        task_id, _ = self._photos_task([CONTENT_A])
        stage = Path(self._read_item(task_id)["stage"])
        hidden = stage / "hidden"
        hidden.mkdir()
        (hidden / "extra.png").write_bytes(CONTENT_B)
        hidden.chmod(0)
        try:
            code, out, err = self._run_cli("recover", task_id, "--verify")
        finally:
            hidden.chmod(0o700)
        self.assertEqual(code, 0, out + err)
        self._clean_refuses_stage(stage, expected_reason="protected_stage")
        self.assertEqual((hidden / "extra.png").read_bytes(), CONTENT_B)

    def test_verify_completes_when_only_extra_media_is_left_in_the_imported_stage(self):
        # An X Article saves its page to Photos and keeps the post's own media.
        task_id, _ = self._photos_task([CONTENT_A])
        journal = jobs.Journal.load(task_id)
        row = journal.data["items"][0]
        extra = Path(row["stage"]) / "media" / "post.png"
        extra.write_bytes(CONTENT_B)
        row.update(ready=None, media_progress=None)
        journal.write()
        code, out, err = self._run_cli("recover", task_id, "--verify")
        self.assertEqual(code, 0, out + err)
        self.assertEqual(self._read_item(task_id)["status"], "completed")
        self._clean_refuses_stage(extra.parent.parent, expected_reason="protected_stage")
        self.assertEqual(extra.read_bytes(), CONTENT_B)

    def _finished_stage(self):
        """A finished task whose temporary folder was kept."""
        owner = jobs.Journal.create([URL], None)
        stage = Path(tempfile.mkdtemp(prefix="linkget-")).resolve()
        owner.update(1, status="completed", stage=str(stage), stage_identity=staging.identity(stage))
        return stage

    def test_clean_recognizes_a_save_folder_written_in_another_case(self):
        stage = self._finished_stage()
        alias = stage.with_name(stage.name.replace("linkget-", "LinkGet-"))
        if not alias.exists():
            self.skipTest("The file system is case-sensitive.")
        saved = alias / "only.png"
        saved.write_bytes(CONTENT_B)
        other = jobs.Journal.create([URL], None)
        with jobs.item(other, 1):
            transfers.record_outputs([ownership.FileProof.observe(saved)])
        self._clean_refuses_stage(stage, expected_reason="overlaps_protected_path")
        self.assertEqual(saved.read_bytes(), CONTENT_B)

    def test_archiving_an_article_keeps_the_record_of_its_earlier_png(self):
        stage = self._finished_stage()
        url = "https://x.com/author/status/2124506790020948428"
        article = {"url": url, "author": "author", "title": "test", "assets": [],
                   "blocks": [{"type": "paragraph", "text": "hello"}]}

        def fetch(command, stdout=None, **kwargs):
            stdout.write("[twitter][warning] 2124506790020948428: Error while processing article data (KeyError: 'legacy')\n")
            return CompletedProcess(command, 0)

        def render(bundle, *args, **kwargs):
            path = bundle / kwargs["filename"]
            path.write_bytes(CONTENT_B)
            return ownership.FileProof.observe(path)

        self._run_cli("config", "--article-folder", str(stage))
        with patch.object(cli, "find_tool", side_effect=lambda name: name if name == "gallery-dl" else None), \
                patch.object(cli, "run_process", side_effect=fetch), \
                patch.object(cli, "_acquire_x_article", return_value=article), \
                patch.object(cli, "_acquire_article_for_download", return_value=article), \
                patch.object(cli.article_image, "render", side_effect=render):
            with patch.object(cli, "import_photos", side_effect=RuntimeError("simulated")):
                code, out, err = self._run_cli(url, "--photos", "--browser", "none", "--json")
            self.assertEqual(code, 1, out + err)
            report = json.loads(out)
            saved = Path(report["saved_files"][0])
            self.assertEqual(saved.parent, stage)
            code, out, err = self._run_cli(
                "retry", report["task_id"], "--folder", str(self.root / "articles"), "--browser", "none")
            self.assertEqual(code, 0, out + err)
        self._clean_refuses_stage(stage, expected_reason="overlaps_protected_path")
        self.assertEqual(saved.read_bytes(), CONTENT_B)

    def test_verify_does_not_protect_the_unclipped_download(self):
        for owned, legacy, folder_first in ((True, False, False), (True, False, True), (True, True, False),
                                            (True, True, True), (False, False, False), (False, False, True)):
            with self.subTest(owned=owned, legacy=legacy, folder_first=folder_first):
                def add_full_video(media_dir):
                    source = self.root / "full.mp4"
                    source.write_bytes(b"full length")
                    proof = ownership.copy(ownership.FileProof.observe(source), media_dir / "full.mp4")
                    if owned:  # Otherwise an external tool downloaded it.
                        ownership.register_created([proof])

                task_id, _ = self._photos_task([CONTENT_A], legacy=legacy, before_import=add_full_video)
                stage = Path(self._read_item(task_id)["stage"])
                if folder_first:
                    code, out, err = self._run_cli(
                        "recover", task_id, "--folder", str(self.root / f"clip-{owned}-{legacy}"))
                    self.assertEqual(code, 0, out + err)
                code, out, err = self._run_cli("recover", task_id, "--verify")
                self.assertEqual(code, 0, out + err)
                self.assertEqual(self._read_item(task_id)["status"], "completed")
                self.assertEqual((stage / "media/full.mp4").read_bytes(), b"full length")
                self._run_cli("clean", "--apply", "--older-than", "0s", "--json")
                self.assertFalse(stage.exists())

    def test_verified_live_photo_stage_can_be_cleaned(self):
        for legacy, folder_first in ((False, False), (False, True), (True, False)):
            with self.subTest(legacy=legacy, folder_first=folder_first):
                self._reset_app()
                self._check_live_photo(legacy, folder_first)

    def _check_live_photo(self, legacy, folder_first):
        motion = b"\x00\x00\x00\x18ftypmp42" + b"generated motion fixture" * 8
        page = self.root / "live-page.json"
        page.write_text(json.dumps({"aweme_id": "123", "images": [{
            "url_list": ["https://cdn.example/still"],
            "video": {"width": 16, "height": 16, "play_addr": {"url_list": ["https://cdn.example/motion"]}}}]}))

        def pair(files, live_pairs, directory):
            directory.mkdir()
            (directory / ".livephoto-helper").write_bytes(b"compiled helper")
            (directory / ".metadata.jpg").write_bytes(b"metadata template")
            paths = [directory / "linkget-live-test.png", directory / "linkget-live-test.mov"]
            for path, payload in zip(paths, (CONTENT_A, motion)):
                path.write_bytes(payload + b"paired")
            return [ownership.FileList(paths, [ownership.FileProof.observe(path) for path in paths])]

        def inspect(files, variants=None):
            return [{"file": path.name, "kind": "video" if path.suffix == ".mp4" else "image",
                     "probe_ok": True, "source": "original"} for path in files]

        def serve(req, **kwargs):
            if req.full_url.endswith("/motion"):
                return Response(motion)
            return Response(CONTENT_A)

        copies = [self.managed, self.managed.with_suffix(".mov")]
        copies[1].unlink(missing_ok=True)
        arguments = ("--page-data", str(page), "--browser", "none")
        with patch.object(douyin, "build_opener") as opener, patch.object(preflight, "destination"), \
                patch.object(cli, "prepare_pairs", side_effect=pair), \
                patch.object(cli, "inspect_files", side_effect=inspect), \
                patch.object(destinations, "_run_photos_importer",
                             return_value=(2, 0, [1, 2], [PHOTOS_ID, PHOTOS_ID])):
            opener.return_value.open.side_effect = serve
            code, out, err = self._run_cli(
                "https://www.douyin.com/note/123", *arguments, "--photos", "--live-photos")
            task_id = jobs.all_journals()[0].identifier
            imported = self._read_item(task_id)
            self.assertEqual(len(imported["receipt"]["files"]), 2, out + err)
        if legacy:
            journal = jobs.Journal.load(task_id)
            journal.data["items"][0]["receipt"].pop("generation")
            journal.write()
        for path, payload in zip(copies, (CONTENT_A, motion)):
            path.write_bytes(payload + b"paired")
        if folder_first:
            with patch.object(recovery, "inspect_files", side_effect=inspect), patch.object(preflight, "destination"):
                code, out, err = self._run_cli("recover", task_id, "--folder", str(self.root / "live"))
            self.assertEqual(code, 0, out + err)
        code, out, err = self._run_cli("recover", task_id, "--verify")
        self.assertEqual(code, 0, out + err)
        self.assertEqual(self._read_item(task_id)["status"], "completed")
        self._run_cli("clean", "--apply", "--older-than", "0s", "--json")
        self.assertFalse(Path(imported["stage"]).exists())


if __name__ == "__main__":
    unittest.main()
