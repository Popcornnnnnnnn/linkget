"""Preserve original bytes without invoking Photos or touching the user's library."""
from pathlib import Path
import sqlite3
from subprocess import CompletedProcess
import tempfile
import unittest
from unittest.mock import patch

from linkget import accounts, cli, photos


class PhotosSafetyTests(unittest.TestCase):
    identifier = "90FA4F22-C80E-43F2-A2AF-FE5BA03A989E/L0/001"

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        mocked = patch.object(accounts, "directory", return_value=self.root / "linkget/sessions")
        mocked.start()
        self.addCleanup(mocked.stop)

    def file(self, folder, data):
        path = self.root / folder / "same.jpg"
        path.parent.mkdir()
        path.write_bytes(data)
        return path

    def test_verified_import_removes_staging_copy_but_keeps_library_copy(self):
        source = self.file("download", b"first image")
        library = self.root / "Photos.photoslibrary"
        library_file = library / "originals/9/90FA4F22-C80E-43F2-A2AF-FE5BA03A989E.jpeg"
        library_file.parent.mkdir(parents=True)
        def importer(command, **kwargs):
            retained = Path(command[-1])
            self.assertEqual(retained.parent, photos.originals_directory())
            self.assertEqual(retained.read_bytes(), source.read_bytes())
            self.assertEqual(retained.stat().st_mode & 0o777, 0o600)
            library_file.write_bytes(retained.read_bytes())
            return CompletedProcess(command, 0, "1:0:1\n" + self.identifier, "")
        with patch.object(cli.subprocess, "run", side_effect=importer), patch.object(photos, "library_directory", return_value=library):
            self.assertEqual(cli.import_photos([source], False), ([source], 0))
        source.unlink()
        self.assertEqual(list(photos.originals_directory().iterdir()), [])
        self.assertEqual(library_file.read_bytes(), b"first image")

    def test_same_name_different_content_is_distinct_and_same_content_is_reused(self):
        a = self.file("a", b"first")
        b = self.file("b", b"second")
        c = self.file("c", b"first")
        first, second, same = photos.retain_originals([a, b, c])
        self.assertNotEqual(first, second)
        self.assertEqual(first, same)
        self.assertEqual(len(list(photos.originals_directory().iterdir())), 2)
        with patch.object(cli.subprocess, "run", return_value=CompletedProcess([], 0, "2:0:1:2", "")) as run, patch.object(cli, "verify_library_copies"):
            self.assertEqual(cli.import_photos([a, b, c], False), ([a, b], 1))
            self.assertEqual(len(run.call_args.args[0]), 5)  # osascript, script, date option, two originals

    def test_referenced_or_changed_copy_is_not_deleted_after_successful_import(self):
        source = self.file("download", b"original bytes")
        library = self.root / "Photos.photoslibrary"
        library_file = library / "originals/9/90FA4F22-C80E-43F2-A2AF-FE5BA03A989E.jpeg"
        library_file.parent.mkdir(parents=True)
        library_file.write_bytes(b"different data")
        response = CompletedProcess([], 0, "1:0:1\n" + self.identifier, "")
        for kind in ("missing", "different", "symlink"):
            with self.subTest(kind=kind):
                library_file.unlink(missing_ok=True)
                if kind == "different":
                    library_file.write_bytes(b"different data")
                elif kind == "symlink":
                    library_file.symlink_to(source)
                with patch.object(cli.subprocess, "run", return_value=response), patch.object(photos, "library_directory", return_value=library):
                    with self.assertRaisesRegex(RuntimeError, "Originals are safe"):
                        cli.import_photos([source], False)
                self.assertEqual(next(photos.originals_directory().iterdir()).read_bytes(), source.read_bytes())

    def test_duplicate_is_verified_and_staging_copy_is_removed(self):
        source = self.file("download", b"original bytes")
        library = self.root / "Photos.photoslibrary"
        library_file = library / "originals/9/90FA4F22-C80E-43F2-A2AF-FE5BA03A989E.jpeg"
        library_file.parent.mkdir(parents=True)
        library_file.write_bytes(source.read_bytes())
        with patch.object(cli.subprocess, "run", return_value=CompletedProcess([], 0, "0:1\n" + self.identifier, "")), patch.object(photos, "library_directory", return_value=library):
            self.assertEqual(cli.import_photos([source], False), ([], 1))
        self.assertEqual(list(photos.originals_directory().iterdir()), [])

    def test_identical_copy_belonging_to_another_asset_does_not_pass(self):
        source = self.file("download", b"original bytes")
        library = self.root / "Photos.photoslibrary"
        unrelated = library / "originals/9/99999999-C80E-43F2-A2AF-FE5BA03A989E.jpeg"
        unrelated.parent.mkdir(parents=True)
        unrelated.write_bytes(source.read_bytes())
        with patch.object(photos, "library_directory", return_value=library):
            with self.assertRaisesRegex(RuntimeError, "verified copy"):
                photos.verify_library_copies([source], [self.identifier])

    def test_changing_managed_copy_is_checked_again_without_importing_twice(self):
        source = self.file("download", b"original bytes")
        library = self.root / "Photos.photoslibrary"
        managed = library / "originals/9/90FA4F22-C80E-43F2-A2AF-FE5BA03A989E.jpeg"
        managed.parent.mkdir(parents=True)
        managed.write_bytes(source.read_bytes())
        response = CompletedProcess([], 0, "1:0:1\n" + self.identifier, "")
        observe = photos.ownership.ManagedCopyProof.observe
        managed_checks = 0

        def observe_after_import(path, *args, **kwargs):
            nonlocal managed_checks
            if path == managed.resolve():
                managed_checks += 1
                if managed_checks == 1:
                    raise RuntimeError("A verified file was replaced or changed; originals were kept.")
            return observe(path, *args, **kwargs)

        with patch.object(cli.subprocess, "run", return_value=response) as importer, \
             patch.object(photos, "library_directory", return_value=library), \
             patch.object(photos.ownership.ManagedCopyProof, "observe", side_effect=observe_after_import), \
             patch.object(photos.time, "sleep") as pause:
            self.assertEqual(cli.import_photos([source], False), ([source], 0))
        importer.assert_called_once()
        pause.assert_called_once()
        self.assertEqual(managed_checks, 2)

    def test_missing_identifiers_keep_staging_files(self):
        source = self.file("download", b"original bytes")
        with patch.object(cli.subprocess, "run", return_value=CompletedProcess([], 0, "1:0:1", "")):
            with self.assertRaisesRegex(RuntimeError, "Originals are safe"):
                cli.import_photos([source], False)
        self.assertEqual(next(photos.originals_directory().iterdir()).read_bytes(), source.read_bytes())

    def test_library_discovery_uses_running_app_and_ignores_internal_library(self):
        library = self.root / "Photos.photoslibrary"
        library.mkdir()
        internal = Path.home() / "Library/Photos/Libraries/Syndication.photoslibrary"
        paths = ("p42\nn" + str(internal / "database/Photos.sqlite")
                 + "\nn" + str(library / "database/Photos.sqlite")
                 + "\nn" + str(library / "database/Photos.sqlite") + "\n")
        responses = [CompletedProcess([], 0, "42\n", ""), CompletedProcess([], 0, paths, "")]
        with patch.object(photos.subprocess, "run", side_effect=responses):
            self.assertEqual(photos.library_directory(), library)

    def test_ambiguous_or_missing_open_library_is_not_guessed(self):
        first = self.root / "First.photoslibrary"
        second = self.root / "Second.photoslibrary"
        for paths in ("", "n" + str(first / "database/Photos.sqlite") + "\nn" + str(second / "database/Photos.sqlite")):
            with self.subTest(paths=paths):
                responses = [CompletedProcess([], 0, "42\n", ""), CompletedProcess([], 0, paths, "")]
                with patch.object(photos.subprocess, "run", side_effect=responses):
                    with self.assertRaisesRegex(RuntimeError, "single open Photos library"):
                        photos.library_directory()

    def test_open_library_query_failure_reports_actual_reason(self):
        responses = [CompletedProcess([], 0, "42\n", ""), CompletedProcess([], 1, "", "permission denied")]
        with patch.object(photos.subprocess, "run", side_effect=responses):
            with self.assertRaisesRegex(RuntimeError, "permission denied"):
                photos.library_directory()

    def test_failed_import_keeps_original_and_never_claims_success(self):
        source = self.file("a", b"video-or-image")
        with patch.object(cli.subprocess, "run", return_value=CompletedProcess([], 1, "", "Not authorized")):
            with self.assertRaisesRegex(RuntimeError, "Originals are safe"):
                cli.import_photos([source], False)
        self.assertEqual(next(photos.originals_directory().iterdir()).read_bytes(), source.read_bytes())

    def test_partial_original_copy_is_removed_and_download_retained(self):
        source = self.file("a", b"original")
        def fail(source, target):
            target.write(b"partial")
            raise OSError("disk full")
        with patch.object(photos.shutil, "copyfileobj", side_effect=fail):
            with self.assertRaises(OSError):
                photos.retain_originals([source])
        self.assertTrue(source.is_file())
        self.assertEqual(list(photos.originals_directory().iterdir()), [])

    def test_folder_failure_removes_partial_destination_and_retains_source(self):
        source = self.file("a", b"original")
        destination = self.root / "out"
        with patch.object(cli.shutil, "copyfileobj", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                cli.save_folder([source], destination)
        self.assertFalse((destination / source.name).exists())
        self.assertTrue(source.is_file())

    def test_numbered_collision_is_also_deduplicated(self):
        source = self.file("a", b"original")
        destination = self.root / "out"
        destination.mkdir()
        (destination / source.name).write_bytes(b"different content")
        cli.save_folder([source], destination)
        self.assertEqual(cli.save_folder([source], destination), ([], 1))
        self.assertEqual(len(list(destination.iterdir())), 2)


class PhotosDatabaseLookupTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        mocked = patch.object(accounts, "directory", return_value=self.root / "linkget/sessions")
        mocked.start()
        self.addCleanup(mocked.stop)

    def _create_library_db(self, library, rows):
        db = library / "database" / "Photos.sqlite"
        db.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(db)
        conn.execute(
            "CREATE TABLE ZASSET (Z_PK INTEGER PRIMARY KEY, ZUUID TEXT, ZTRASHEDSTATE INTEGER, ZADDEDDATE REAL)"
        )
        conn.execute(
            "CREATE TABLE ZADDITIONALASSETATTRIBUTES (Z_PK INTEGER PRIMARY KEY, ZASSET INTEGER, ZORIGINALFILENAME TEXT)"
        )
        for pk, (uuid, filename, trashed, added) in enumerate(rows, 1):
            conn.execute("INSERT INTO ZASSET VALUES (?, ?, ?, ?)", (pk, uuid, trashed, added))
            conn.execute("INSERT INTO ZADDITIONALASSETATTRIBUTES VALUES (?, ?, ?)", (pk, pk, filename))
        conn.commit()
        conn.close()
        return db

    def test_lookup_filters_trashed_handles_spaces_and_prefers_existing_original(self):
        library = self.root / "My Photos Library.photoslibrary"
        active_uuid = "90FA4F22-C80E-43F2-A2AF-FE5BA03A989E"
        missing_newer_uuid = "AAAAAAAA-C80E-43F2-A2AF-FE5BA03A989E"
        trashed_uuid = "BBBBBBBB-C80E-43F2-A2AF-FE5BA03A989E"
        self._create_library_db(library, [
            (active_uuid, "linkget-dup.mp4", 0, 100.0),
            (missing_newer_uuid, "linkget-dup.mp4", 0, 200.0),
            (trashed_uuid, "linkget-trashed.mp4", 1, 300.0),
        ])
        managed = library / "originals/9" / f"{active_uuid}.mp4"
        managed.parent.mkdir(parents=True)
        managed.write_bytes(b"video")
        with patch.object(photos, "library_directory", return_value=library):
            found = photos.lookup_library_filenames(["linkget-dup.mp4", "linkget-trashed.mp4", "linkget-absent.mp4"])
        self.assertEqual(found, {"linkget-dup.mp4": f"{active_uuid}/L0/001"})

    def test_lookup_returns_none_for_unknown_schema_or_symlink_db(self):
        library = self.root / "Broken.photoslibrary"
        db = library / "database" / "Photos.sqlite"
        db.parent.mkdir(parents=True)
        conn = sqlite3.connect(db)
        conn.execute("CREATE TABLE OTHER (id INTEGER)")
        conn.commit()
        conn.close()
        with patch.object(photos, "library_directory", return_value=library):
            self.assertIsNone(photos.lookup_library_filenames(["linkget-any.mp4"]))

        real_db = self.root / "outside.sqlite"
        real_db.write_bytes(b"")
        symlink_lib = self.root / "Symlink.photoslibrary"
        (symlink_lib / "database").mkdir(parents=True)
        (symlink_lib / "database" / "Photos.sqlite").symlink_to(real_db)
        with patch.object(photos, "library_directory", return_value=symlink_lib):
            self.assertIsNone(photos.lookup_library_filenames(["linkget-any.mp4"]))

    def test_existing_asset_skips_osascript_and_still_verifies_managed_copy(self):
        source = self.root / "download" / "clip.mp4"
        source.parent.mkdir()
        source.write_bytes(b"video-bytes")
        digest = photos.digest(source)
        retained_name = f"linkget-{digest}.mp4"
        uuid = "0DB23D0E-D4B3-4A14-83A2-AA9036073CE5"
        library = self.root / "Photos Library.photoslibrary"
        self._create_library_db(library, [(uuid, retained_name, 0, 100.0)])
        managed = library / "originals/0" / f"{uuid}.mp4"
        managed.parent.mkdir(parents=True)
        managed.write_bytes(source.read_bytes())

        with patch.object(cli.subprocess, "run") as run, \
             patch.object(photos, "library_directory", return_value=library):
            self.assertEqual(cli.import_photos([source], False), ([], 1))
        run.assert_not_called()
        self.assertEqual(list(photos.originals_directory().iterdir()), [])

    def test_existing_asset_with_missing_managed_copy_keeps_staged_original(self):
        source = self.root / "download" / "clip.mp4"
        source.parent.mkdir()
        source.write_bytes(b"video-bytes")
        retained_name = f"linkget-{photos.digest(source)}.mp4"
        uuid = "0DB23D0E-D4B3-4A14-83A2-AA9036073CE5"
        library = self.root / "Photos Library.photoslibrary"
        self._create_library_db(library, [(uuid, retained_name, 0, 100.0)])

        with patch.object(cli.subprocess, "run") as run, \
             patch.object(photos, "library_directory", return_value=library):
            with self.assertRaisesRegex(RuntimeError, "Originals are safe"):
                cli.import_photos([source], False)
        run.assert_not_called()
        self.assertEqual(next(photos.originals_directory().iterdir()).read_bytes(), source.read_bytes())

    def test_mixed_existing_and_new_imports_only_new_with_skip_lookup(self):
        existing_src = self.root / "a" / "old.jpg"
        new_src = self.root / "b" / "new.jpg"
        existing_src.parent.mkdir()
        new_src.parent.mkdir()
        existing_src.write_bytes(b"already-in-photos")
        new_src.write_bytes(b"brand-new-photo")

        existing_uuid = "11111111-1111-1111-1111-111111111111"
        new_uuid = "22222222-2222-2222-2222-222222222222"
        library = self.root / "Photos Library.photoslibrary"
        self._create_library_db(library, [(existing_uuid, f"linkget-{photos.digest(existing_src)}.jpg", 0, 100.0)])
        existing_managed = library / "originals/1" / f"{existing_uuid}.jpg"
        existing_managed.parent.mkdir(parents=True)
        existing_managed.write_bytes(existing_src.read_bytes())

        seen_commands = []
        def importer(command, **kwargs):
            seen_commands.append((command, kwargs.get("timeout")))
            new_managed = library / "originals/2" / f"{new_uuid}.jpg"
            new_managed.parent.mkdir(parents=True, exist_ok=True)
            new_managed.write_bytes(Path(command[-1]).read_bytes())
            return CompletedProcess(command, 0, f"1:0:1\n{new_uuid}/L0/001", "")

        with patch.object(cli.subprocess, "run", side_effect=importer), \
             patch.object(photos, "library_directory", return_value=library):
            saved, skipped = cli.import_photos([existing_src, new_src], True)
        self.assertEqual((saved, skipped), ([new_src], 1))
        self.assertEqual(len(seen_commands), 1)
        cmd, timeout = seen_commands[0]
        self.assertEqual(cmd[2:4], ["--date-now", "--skip-lookup"])
        self.assertEqual(len(cmd), 5)
        self.assertTrue(cmd[4].endswith(f"linkget-{photos.digest(new_src)}.jpg"))
        self.assertGreaterEqual(timeout, 300)
        self.assertEqual(list(photos.originals_directory().iterdir()), [])

    def test_lookup_launches_photos_only_when_stopped(self):
        library = self.root / "Photos Library.photoslibrary"
        self._create_library_db(library, [("11111111-1111-1111-1111-111111111111", "linkget-a.jpg", 0, 1.0)])
        calls = []
        def fake_run(cmd, **kwargs):
            calls.append(cmd)
            if cmd[0] == "/usr/bin/pgrep":
                if len([c for c in calls if c[0] == "/usr/bin/pgrep"]) == 1:
                    return CompletedProcess(cmd, 1, "", "")
                return CompletedProcess(cmd, 0, "42\n", "")
            if cmd[0] == "/usr/bin/osascript":
                return CompletedProcess(cmd, 0, "", "")
            if cmd[0] == "/usr/sbin/lsof":
                return CompletedProcess(cmd, 0, f"n{library}/database/Photos.sqlite\n", "")
            raise AssertionError(cmd)

        with patch.object(photos.sys, "platform", "darwin"), \
             patch.object(photos.subprocess, "run", side_effect=fake_run), \
             patch.object(photos.time, "sleep"):
            found = photos.lookup_library_filenames(["linkget-a.jpg"], launch_if_stopped=True)
        self.assertEqual(found, {"linkget-a.jpg": "11111111-1111-1111-1111-111111111111/L0/001"})
        self.assertTrue(any(c[0] == "/usr/bin/osascript" and "launch" in c[-1] for c in calls))

    def test_existing_live_photo_pair_skips_osascript_and_verifies_both_resources(self):
        img = self.root / "dl" / "photo.jpg"
        mov = self.root / "dl" / "photo.mov"
        img.parent.mkdir()
        img.write_bytes(b"live-image-bytes")
        mov.write_bytes(b"live-motion-bytes")

        uuid = "9DA6C2DE-66AB-4069-B6D9-3AC828B59D36"
        library = self.root / "Photos Library.photoslibrary"
        retained_img = photos.originals_directory() / "linkget-live-pair123.jpg"
        retained_mov = photos.originals_directory() / "linkget-live-pair123.mov"
        self._create_library_db(library, [(uuid, retained_img.name, 0, 100.0)])
        (library / "originals/9").mkdir(parents=True)
        (library / "originals/9" / f"{uuid}.jpeg").write_bytes(img.read_bytes())
        (library / "originals/9" / f"{uuid}.mov").write_bytes(mov.read_bytes())

        def fake_retain_pairs(pairs, directory):
            directory.mkdir(parents=True, exist_ok=True, mode=0o700)
            p_img = photos.ownership.copy(photos.ownership.FileProof.observe(img), retained_img)
            p_mov = photos.ownership.copy(photos.ownership.FileProof.observe(mov), retained_mov)
            return photos.ownership.FileList([retained_img, retained_mov], [p_img, p_mov])

        with patch.object(cli.subprocess, "run") as run, \
             patch.object(photos, "library_directory", return_value=library), \
             patch.object(cli.destinations, "retain_pairs", side_effect=fake_retain_pairs):
            saved, skipped = cli.import_photos([img, mov], False, {("photo.jpg", "photo.mov"): [img, mov]})
        self.assertEqual((saved, skipped), ([], 2))
        run.assert_not_called()
        self.assertEqual(list(photos.originals_directory().iterdir()), [])


if __name__ == "__main__":
    unittest.main()
