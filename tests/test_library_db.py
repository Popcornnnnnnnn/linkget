from pathlib import Path
import stat
import tempfile
import unittest

from linkget.library_db import LibraryDB, SCHEMA_VERSION


class LibraryDbTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.db_path = self.root / "library.db"
        self.db = LibraryDB(self.db_path)
        self.addCleanup(lambda: self.db.close())

    def test_schema_migration_wal_mode_permissions_and_path_guards(self):
        self.assertEqual(self.db.schema_version(), SCHEMA_VERSION)
        mode = self.db._conn.execute("PRAGMA journal_mode").fetchone()[0]
        self.assertEqual(str(mode).lower(), "wal")
        file_mode = stat.S_IMODE(self.db_path.stat().st_mode)
        self.assertEqual(file_mode, 0o600)

        # Reopening is idempotent
        self.db.close()
        with LibraryDB(self.db_path) as reopened:
            self.assertEqual(reopened.schema_version(), SCHEMA_VERSION)

        # Symlink and directory paths rejected
        link = self.root / "link.db"
        link.symlink_to(self.db_path)
        with self.assertRaises(ValueError):
            LibraryDB(link)
        with self.assertRaises(ValueError):
            LibraryDB(self.root)

    def test_parse_download_upsert_and_duplicate_detection(self):
        parsed = self.db.record_parsed(
            "https://www.bilibili.com/video/BV1abc123",
            media_id="BV1abc123",
            site="Bilibili",
            title="Python 并发编程实战",
            author="CodeMaster",
            duration_seconds=612.5,
        )
        self.assertEqual(parsed.status, "parsed")
        self.assertEqual(parsed.folder_name, "Bilibili")
        self.assertIsNone(self.db.is_already_downloaded("https://www.bilibili.com/video/BV1abc123"))

        downloaded = self.db.record_download(
            "https://www.bilibili.com/video/BV1abc123",
            media_id="BV1abc123",
            site="Bilibili",
            local_paths=[self.root / "bv1abc123.mp4"],
            filesize_bytes=42_000_000,
            quality_summary="1080p · H.264",
            tags=("python", "tutorial"),
            notes="Great walkthrough",
            metadata={"codec": "h264"},
        )
        self.assertEqual(downloaded.id, parsed.id)
        self.assertEqual(downloaded.status, "completed")
        self.assertIsNotNone(downloaded.downloaded_at)

        # Duplicate check matches by canonical_url OR (site, media_id)
        dup_by_url = self.db.is_already_downloaded("https://www.bilibili.com/video/BV1abc123")
        self.assertIsNotNone(dup_by_url)
        self.assertEqual(dup_by_url.id, downloaded.id)

        dup_by_id = self.db.is_already_downloaded("https://b23.tv/short", media_id="BV1abc123", site="Bilibili")
        self.assertIsNotNone(dup_by_id)
        self.assertEqual(dup_by_id.id, downloaded.id)

        # Re-parsing an already-downloaded item must NOT downgrade status back to 'parsed'
        reparsed = self.db.record_parsed(
            "https://www.bilibili.com/video/BV1abc123",
            media_id="BV1abc123",
            site="Bilibili",
        )
        self.assertEqual(reparsed.status, "completed")

    def test_custom_folders_rename_delete_and_item_move(self):
        item = self.db.record_download(
            "https://www.youtube.com/watch?v=abc12345678",
            site="YouTube",
            title="Intro to Rust",
            author="Alice",
        )
        self.assertEqual(item.folder_name, "YouTube")

        fav = self.db.create_folder("Study List")
        self.assertEqual(fav.name, "Study List")
        with self.assertRaises(ValueError):
            self.db.create_folder("Study List")

        moved = self.db.move_item_to_folder(item.id, "Study List")
        self.assertEqual(moved.folder_name, "Study List")
        self.assertEqual(len(self.db.search("Study List")), 1)

        renamed = self.db.rename_folder("Study List", "Systems Programming")
        self.assertEqual(renamed.name, "Systems Programming")
        self.assertEqual(renamed.item_count, 1)
        # FTS5 index reflects renamed folder
        self.assertEqual(len(self.db.search("Systems Programming")), 1)
        self.assertEqual(len(self.db.search("Study List")), 0)

        folders = {f.name: f.item_count for f in self.db.list_folders()}
        self.assertEqual(folders["Systems Programming"], 1)

        # Deleting folder preserves item with folder_name=None
        self.assertTrue(self.db.delete_folder("Systems Programming"))
        self.assertFalse(self.db.delete_folder("Nonexistent"))
        detail = self.db.get_item_detail(item.id)
        self.assertIsNotNone(detail)
        self.assertIsNone(detail["folder_name"])

    def test_display_rename_restore_and_detail_view_without_touching_disk(self):
        disk_file = self.root / "original_on_disk.mp4"
        disk_file.write_bytes(b"video-bytes")

        item = self.db.record_download(
            "https://vimeo.com/123456",
            site="Vimeo",
            title="Original Film Title",
            author="Director",
            local_paths=[disk_file],
        )
        renamed = self.db.rename_item(item.id, "My Custom Display Title")
        self.assertEqual(renamed.display_title, "My Custom Display Title")
        self.assertEqual(renamed.effective_title, "My Custom Display Title")
        self.assertEqual(renamed.original_title, "Original Film Title")
        # Disk file untouched
        self.assertTrue(disk_file.is_file())
        self.assertEqual(disk_file.read_bytes(), b"video-bytes")
        # Search finds new display title
        self.assertEqual([r.id for r in self.db.search("Custom Display")], [item.id])

        # Empty string restores original title
        restored = self.db.rename_item(item.id, "   ")
        self.assertIsNone(restored.display_title)
        self.assertEqual(restored.effective_title, "Original Film Title")
        self.assertEqual([r.id for r in self.db.search("Original Film")], [item.id])
        self.assertEqual(self.db.search("Custom Display"), [])

        detail = self.db.get_item_detail(item.id)
        self.assertEqual(detail["effective_title"], "Original Film Title")
        self.assertEqual(detail["local_paths"], [str(disk_file)])
        self.assertIsNone(self.db.get_item_detail(999999))

    def test_fts5_search_cjk_filters_and_special_chars_safe_escaping(self):
        a = self.db.record_download(
            "https://www.bilibili.com/video/BV1ml",
            site="Bilibili",
            title="深入浅出机器学习实战教程",
            author="李老师",
            tags=("AI", "ML"),
            notes="包含 PyTorch 演示",
            folder="AI 学习",
        )
        b = self.db.record_parsed(
            "https://www.youtube.com/watch?v=cpp12345678",
            site="YouTube",
            title='Modern C++ "Smart Pointers": Deep Dive',
            author="Bob",
            tags=("cpp",),
        )

        # CJK prefix & mid-string & multi-term search
        self.assertEqual([r.id for r in self.db.search("深入浅出")], [a.id])
        self.assertEqual([r.id for r in self.db.search("机器学习")], [a.id])
        self.assertEqual([r.id for r in self.db.search("机器 教程")], [a.id])
        self.assertEqual([r.id for r in self.db.search("李老师")], [a.id])

        # Filters (folder, site, status)
        self.assertEqual([r.id for r in self.db.search("", folder="AI 学习")], [a.id])
        self.assertEqual([r.id for r in self.db.search("", site="youtube")], [b.id])
        self.assertEqual([r.id for r in self.db.search("", status="completed")], [a.id])
        self.assertEqual([r.id for r in self.db.search("", status="parsed")], [b.id])

        # Special characters, quotes, colons, parentheses, and FTS operators never crash
        for tricky in (
            '"unclosed quote',
            "title:injection OR 1=1",
            "C++ (Smart) -Pointers*",
            "NOT NEAR/3 ^start",
            'Smart "Pointers":',
            "!!! ??? --- :::",
        ):
            with self.subTest(query=tricky):
                results = self.db.search(tricky)
                self.assertIsInstance(results, list)

        self.assertEqual([r.id for r in self.db.search('Smart "Pointers"')], [b.id])


if __name__ == "__main__":
    unittest.main()
