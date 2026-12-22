"""Offline regression tests for recovery, probe invalidation, and stage deletion file-loss bugs."""
import contextlib
import errno
import hashlib
import io
import json
import os
from pathlib import Path
from subprocess import CompletedProcess
import tempfile
import unittest
from unittest.mock import patch

from linkget import (
    article_archive,
    batch,
    cli,
    cleanup,
    destinations,
    douyin,
    jobs,
    media,
    ownership,
    photos,
    preflight,
    recovery,
    web_article,
    x_article,
    xiaohongshu,
)
from test_transfer_recovery import NOTE, Response, URL, png

CONTENT_A = png((255, 0, 0))
CONTENT_B = png((0, 0, 255))
ASSET_ID = "90FA4F22-C80E-43F2-A2AF-FE5BA03A989E"
PHOTOS_ID = ASSET_ID + "/L0/001"


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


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

    def test_probe_failure_invalidate_protects_stage_across_ordinary_retry_and_clean(self):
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
                    self.assertIn(str(stage_a), row_a.get("protected_stages", []))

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


if __name__ == "__main__":
    unittest.main()
