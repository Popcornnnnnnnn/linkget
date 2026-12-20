"""Offline unit tests for clean-room gallery selection and naming (G09-G10)."""

from __future__ import annotations

import os
from pathlib import Path
import tempfile
import unicodedata
import unittest

from linkget.naming import (
    FILENAME_TEMPLATES,
    MAX_COMPONENT_BYTES,
    SUBFOLDER_MODES,
    SUPPORTED_TEMPLATE_FIELDS,
    allocate_unique_path,
    find_existing_indexed_files,
    parse_item_selection,
    render_filename,
    resolve_output_directory,
    sanitize_path_component,
    select_gallery_items,
)


class ParseItemSelectionTests(unittest.TestCase):
    def test_valid_single_list_and_ranges(self) -> None:
        self.assertEqual(parse_item_selection("1"), (1,))
        self.assertEqual(parse_item_selection("1,3-5"), (1, 3, 4, 5))
        self.assertEqual(parse_item_selection("1,3-5,8"), (1, 3, 4, 5, 8))
        self.assertEqual(parse_item_selection("5,2,3-4"), (2, 3, 4, 5))
        self.assertEqual(parse_item_selection("3-5,4-6,3"), (3, 4, 5, 6))
        self.assertEqual(parse_item_selection(" 1 , 3 - 5 , 8 "), (1, 3, 4, 5, 8))
        self.assertEqual(parse_item_selection("4-4"), (4,))
        self.assertEqual(parse_item_selection("1,3-5,8", total=8), (1, 3, 4, 5, 8))

    def test_invalid_specs_raise_value_error(self) -> None:
        invalid_specs = [
            "",
            "   ",
            "0",
            "-1",
            "5-3",
            "0-3",
            "1-0",
            "abc",
            "1,abc",
            "1,",
            ",1",
            "1,,3",
            "1-2-3",
            "1-",
            "-3",
            "1--3",
            "１",
            "١",
        ]
        for spec in invalid_specs:
            with self.subTest(spec=spec):
                with self.assertRaises(ValueError):
                    parse_item_selection(spec)

    def test_non_string_and_bounds_and_dos_guard(self) -> None:
        with self.assertRaises(ValueError):
            parse_item_selection(None)  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            parse_item_selection(1)  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            parse_item_selection("1,6", total=5)
        with self.assertRaises(ValueError):
            parse_item_selection("3-6", total=5)
        with self.assertRaises(ValueError):
            parse_item_selection("1", total=0)
        with self.assertRaises(ValueError):
            parse_item_selection("1", total=-1)
        with self.assertRaises(ValueError):
            parse_item_selection("1", total=True)  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            parse_item_selection("1-1000000000")


class SelectGalleryItemsTests(unittest.TestCase):
    def test_none_spec_selects_all_with_original_indices(self) -> None:
        items = ["a.jpg", "b.jpg", "c.jpg"]
        self.assertEqual(
            select_gallery_items(items, None),
            [(1, "a.jpg"), (2, "b.jpg"), (3, "c.jpg")],
        )
        self.assertEqual(select_gallery_items([], None), [])

    def test_partial_selection_preserves_original_indices(self) -> None:
        items = [f"img_{i}.jpg" for i in range(1, 7)]
        picked = select_gallery_items(items, "5,3")
        self.assertEqual(picked, [(3, "img_3.jpg"), (5, "img_5.jpg")])

        # Downloading remaining items later keeps non-overlapping indices.
        remaining = select_gallery_items(items, "1-2,4,6")
        self.assertEqual(
            remaining,
            [(1, "img_1.jpg"), (2, "img_2.jpg"), (4, "img_4.jpg"), (6, "img_6.jpg")],
        )
        self.assertEqual(
            sorted(idx for idx, _ in picked + remaining),
            [1, 2, 3, 4, 5, 6],
        )

    def test_invalid_or_out_of_bounds_spec(self) -> None:
        with self.assertRaises(ValueError):
            select_gallery_items(["a.jpg", "b.jpg"], "3")
        with self.assertRaises(ValueError):
            select_gallery_items([], "1")
        with self.assertRaises(ValueError):
            select_gallery_items(["a.jpg"], "")


class FindExistingIndexedFilesTests(unittest.TestCase):
    def test_finds_padded_and_unpadded_and_skips_noise(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            f1 = root / "trip_1.webp"
            f3 = root / "trip_03.jpg"
            f5 = root / "trip_005.png"
            for path in (
                f1,
                f3,
                f5,
                root / "trip_02.jpg.part",
                root / "trip_04.tmp",
                root / "trip_03_extra.jpg",
                root / "trip_030.jpg",
                root / "trip_00.jpg",
                root / "other_03.jpg",
            ):
                path.write_bytes(b"data")
            (root / "trip_06").mkdir()
            symlink_path = root / "trip_07.jpg"
            os.symlink(f3, symlink_path)

            found = find_existing_indexed_files(root, "trip", range(1, 8))
            self.assertEqual(found, {1: f1, 3: f3, 5: f5})

    def test_unicode_nfd_nfc_matching_and_empty_or_missing_dir(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # Simulate macOS NFD filename on disk matched with NFC stem.
            nfc_stem = unicodedata.normalize("NFC", "café_京都")
            nfd_name = unicodedata.normalize("NFD", "café_京都_03.jpg")
            target = root / nfd_name
            target.write_bytes(b"img")

            found = find_existing_indexed_files(root, nfc_stem, (i for i in [1, 3, 5]))
            self.assertIn(3, found)
            self.assertEqual(found[3].resolve(), target.resolve())

            self.assertEqual(find_existing_indexed_files(root / "missing", "trip", [1, 2]), {})
            self.assertEqual(find_existing_indexed_files(root, "trip", []), {})

    def test_rejects_invalid_stem_or_indices(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for bad_stem in ("", "   ", "../trip", "a/b", "a\\b", "a\x00b"):
                with self.subTest(stem=bad_stem):
                    with self.assertRaises(ValueError):
                        find_existing_indexed_files(root, bad_stem, [1])
            for bad_indices in ([0], [-1], [True]):
                with self.subTest(indices=bad_indices):
                    with self.assertRaises(ValueError):
                        find_existing_indexed_files(root, "trip", bad_indices)  # type: ignore[arg-type]

    def test_gallery_resume_workflow_with_render_filename(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            metadata = {"title": "京都秋日"}
            items = [f"url_{i}" for i in range(1, 7)]

            # First wave downloads only items 3 and 5.
            for idx, _ in select_gallery_items(items, "3,5"):
                name = render_filename("default", metadata, ".jpg", index=idx, total=len(items))
                (root / name).write_bytes(b"jpg")

            base_stem = Path(render_filename("default", metadata, ".jpg")).stem
            existing = find_existing_indexed_files(root, base_stem, range(1, len(items) + 1))
            self.assertEqual(sorted(existing.keys()), [3, 5])
            self.assertEqual(existing[3].name, "京都秋日_03.jpg")
            self.assertEqual(existing[5].name, "京都秋日_05.jpg")


class SanitizePathComponentTests(unittest.TestCase):
    def test_strips_unsafe_separators_controls_and_dots(self) -> None:
        cleaned = sanitize_path_component('  ..Hello: "World" <foo/bar\\baz>*?| \x00\x07\u202e..  ')
        for forbidden in ("/", "\\", "\x00", ":", "*", "?", '"', "<", ">", "|", "\x07", "\u202e"):
            self.assertNotIn(forbidden, cleaned)
        self.assertFalse(cleaned.startswith("."))
        self.assertFalse(cleaned.endswith("."))
        self.assertEqual(cleaned, "Hello World foo bar baz")

    def test_rejects_traversal_and_empty_to_fallback(self) -> None:
        for raw in ("", "   ", ".", "..", "...", "../..", "..\\..", "/\\:*?"):
            with self.subTest(raw=raw):
                self.assertEqual(sanitize_path_component(raw), "untitled")
        self.assertEqual(sanitize_path_component("..", fallback="unknown"), "unknown")
        self.assertEqual(sanitize_path_component("..", fallback="../.."), "untitled")

        neutralized = sanitize_path_component("../../etc/passwd")
        self.assertNotIn("/", neutralized)
        self.assertNotIn("\\", neutralized)
        self.assertNotIn("..", neutralized)
        self.assertTrue(neutralized)

    def test_unicode_cjk_and_utf8_byte_truncation(self) -> None:
        cjk_title = "京都旅行・秋の紅葉"
        self.assertEqual(sanitize_path_component(cjk_title), cjk_title)

        long_cjk = "你" * 100  # 100 chars, 300 UTF-8 bytes
        truncated = sanitize_path_component(long_cjk, max_length=120)
        self.assertLessEqual(len(truncated.encode("utf-8")), MAX_COMPONENT_BYTES)
        self.assertEqual(len(truncated.encode("utf-8")), 198)  # 66 * 3 bytes
        self.assertEqual(truncated, "你" * 66)

        long_emoji = "🎉" * 60  # 240 UTF-8 bytes
        truncated_emoji = sanitize_path_component(long_emoji, max_length=120)
        self.assertLessEqual(len(truncated_emoji.encode("utf-8")), MAX_COMPONENT_BYTES)
        self.assertEqual(truncated_emoji, "🎉" * 50)

        # Even if max_length > 200, byte limit remains <= 200.
        long_ascii = "a" * 300
        self.assertEqual(len(sanitize_path_component(long_ascii, max_length=250).encode("utf-8")), 200)

        # Respects smaller max_length and strips trailing space/dot left after cut.
        self.assertEqual(sanitize_path_component("hello world", max_length=6), "hello")
        self.assertEqual(sanitize_path_component("hello.world", max_length=6), "hello")

    def test_invalid_max_length(self) -> None:
        for bad in (0, -1, True):
            with self.assertRaises(ValueError):
                sanitize_path_component("abc", max_length=bad)  # type: ignore[arg-type]


class ResolveOutputDirectoryTests(unittest.TestCase):
    def test_subfolder_modes_and_missing_fallbacks(self) -> None:
        self.assertEqual(SUBFOLDER_MODES, ("none", "site", "site-author"))
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            base_resolved = base.resolve()

            self.assertEqual(
                resolve_output_directory(base, "none", site="youtube", author="alice"),
                base_resolved,
            )
            self.assertEqual(
                resolve_output_directory(base, "site", site="YouTube"),
                base_resolved / "YouTube",
            )
            self.assertEqual(
                resolve_output_directory(base, "site", site=None),
                base_resolved / "unknown",
            )
            self.assertEqual(
                resolve_output_directory(base, "site-author", site="YouTube", author="Alice"),
                base_resolved / "YouTube" / "Alice",
            )
            self.assertEqual(
                resolve_output_directory(base, "site-author", site="YouTube", author=None),
                base_resolved / "YouTube" / "unknown",
            )
            self.assertEqual(
                resolve_output_directory(base, "site-author", site="", author=""),
                base_resolved / "unknown" / "unknown",
            )

    def test_traversal_attempts_neutralized_and_symlink_escape_blocked(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as outside:
            base = Path(tmp)
            base_resolved = base.resolve()

            for site, author in (
                ("../../etc/passwd", "../root"),
                ("..\\..\\Windows\\System32", ".."),
                ("..", "..."),
                ("site\x00evil", "author/../../escape"),
            ):
                with self.subTest(site=site, author=author):
                    resolved = resolve_output_directory(
                        base, "site-author", site=site, author=author
                    )
                    self.assertTrue(resolved.is_relative_to(base_resolved))
                    self.assertNotEqual(resolved, base_resolved)
                    self.assertNotIn("..", resolved.relative_to(base_resolved).parts)

            # Symlink pointing outside base_dir must be rejected.
            os.symlink(outside, base / "youtube")
            with self.assertRaises(ValueError):
                resolve_output_directory(base, "site", site="youtube")
            with self.assertRaises(ValueError):
                resolve_output_directory(base, "site-author", site="youtube", author="alice")

            # Symlink looping back to base_dir itself must also be rejected.
            (base / "vimeo").mkdir()
            os.symlink(base, base / "vimeo" / "loop")
            with self.assertRaises(ValueError):
                resolve_output_directory(base, "site-author", site="vimeo", author="loop")

    def test_invalid_mode_raises(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ValueError):
                resolve_output_directory(Path(tmp), "author-only")


class RenderFilenameTests(unittest.TestCase):
    def test_presets_and_custom_templates(self) -> None:
        self.assertEqual(
            set(FILENAME_TEMPLATES.keys()),
            {"default", "title_quality", "author_title", "date_title"},
        )
        self.assertEqual(
            SUPPORTED_TEMPLATE_FIELDS,
            {"title", "author", "site", "quality", "date", "id", "index"},
        )

        meta = {
            "title": "京都の秋",
            "author": "田中",
            "site": "bilibili",
            "quality": "1080p",
            "date": "2026-04-12",
            "id": "BV1xx411c7mD",
        }
        self.assertEqual(render_filename("default", meta, ".mp4"), "京都の秋.mp4")
        self.assertEqual(render_filename("title_quality", meta, "mp4"), "京都の秋_1080p.mp4")
        self.assertEqual(render_filename("author_title", meta, ".mp4"), "田中_京都の秋.mp4")
        self.assertEqual(render_filename("date_title", meta, ".mp4"), "2026-04-12_京都の秋.mp4")
        self.assertEqual(
            render_filename("{site}_{id}_{index}_{title}", meta, ".jpg", index=3, total=100),
            "bilibili_BV1xx411c7mD_003_京都の秋.jpg",
        )
        # Index appended automatically when {index} is absent from template.
        self.assertEqual(
            render_filename("default", meta, ".jpg", index=3, total=10),
            "京都の秋_03.jpg",
        )

    def test_empty_metadata_fallbacks_and_optional_field_cleanup(self) -> None:
        self.assertEqual(render_filename("default", {}, ".mp4"), "untitled.mp4")
        self.assertEqual(render_filename("author_title", {}, ".mp4"), "untitled.mp4")
        self.assertEqual(
            render_filename("title_quality", {"title": "Sunset"}, ".mp4"),
            "Sunset.mp4",
        )
        self.assertEqual(
            render_filename("author_title", {"title": "Sunset"}, ".mp4"),
            "Sunset.mp4",
        )
        self.assertEqual(
            render_filename("{author}_{date}_{title}", {"author": "Alice", "title": "Clip"}, ".mp4"),
            "Alice_Clip.mp4",
        )
        self.assertEqual(
            render_filename("default", {}, ".jpg", index=5, total=12),
            "untitled_05.jpg",
        )
        self.assertEqual(render_filename("default", {"title": "Note"}, ""), "Note")
        self.assertEqual(render_filename("{title}_{index}", {"title": "Hi"}, ".jpg"), "Hi.jpg")
        self.assertEqual(render_filename("default", {"title": 12345}, ".mp4"), "12345.mp4")

    def test_long_utf8_truncation_preserves_index_and_extension(self) -> None:
        long_meta = {"title": "桜" * 120}  # 360 UTF-8 bytes
        rendered_auto = render_filename("default", long_meta, ".jpg", index=7, total=120)
        self.assertTrue(rendered_auto.endswith("_007.jpg"))
        self.assertLessEqual(len(rendered_auto.encode("utf-8")), 255)
        self.assertLessEqual(len(Path(rendered_auto).stem.encode("utf-8")), MAX_COMPONENT_BYTES)

        rendered_explicit = render_filename(
            "{title}_{index}", long_meta, ".jpg", index=7, total=120
        )
        self.assertTrue(rendered_explicit.endswith("_007.jpg"))
        self.assertLessEqual(len(rendered_explicit.encode("utf-8")), 255)
        self.assertLessEqual(len(Path(rendered_explicit).stem.encode("utf-8")), MAX_COMPONENT_BYTES)

    def test_format_string_injection_and_second_order_resistance(self) -> None:
        meta = {"title": "Safe Title", "author": "Alice"}
        malicious_templates = [
            "{title.__class__}",
            "{title.__class__.__mro__}",
            "{0}",
            "{0.__class__}",
            "{title[0]}",
            "{title!r}",
            "{title:9999999}",
            "{unknown}",
            "{}",
            "{title",
            "title}",
            "{{title}}",
        ]
        for bad in malicious_templates:
            with self.subTest(template=bad):
                with self.assertRaises(ValueError):
                    render_filename(bad, meta, ".mp4")

        # Second-order injection: placeholder syntax inside metadata must never expand.
        second_order = render_filename(
            "default",
            {"title": "{author.__class__} {author}", "author": "TOP_SECRET"},
            ".mp4",
        )
        self.assertNotIn("TOP_SECRET", second_order)
        self.assertNotIn("str", second_order)
        self.assertTrue(second_order.endswith(".mp4"))

        # Path traversal in template or metadata is neutralized.
        traversal = render_filename(
            "../../{title}", {"title": "../../etc/passwd"}, ".jpg"
        )
        self.assertNotIn("/", traversal)
        self.assertNotIn("\\", traversal)
        self.assertNotIn("..", traversal)

    def test_invalid_inputs_raise_value_error(self) -> None:
        with self.assertRaises(ValueError):
            render_filename("", {"title": "x"}, ".mp4")
        with self.assertRaises(ValueError):
            render_filename("default", {"title": "x"}, "../exe")
        with self.assertRaises(ValueError):
            render_filename("default", {"title": "x"}, "mp4/evil")
        with self.assertRaises(ValueError):
            render_filename("default", {"title": "x"}, ".mp4", index=0)
        with self.assertRaises(ValueError):
            render_filename("default", {"title": "x"}, ".mp4", index=5, total=3)
        with self.assertRaises(ValueError):
            render_filename("default", None, ".mp4")  # type: ignore[arg-type]


class AllocateUniquePathTests(unittest.TestCase):
    def test_non_overwriting_sequence(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            p1 = allocate_unique_path(root, "photo.jpg")
            self.assertEqual(p1, root / "photo.jpg")
            p1.write_bytes(b"1")

            p2 = allocate_unique_path(root, "photo.jpg")
            self.assertEqual(p2, root / "photo (2).jpg")
            p2.write_bytes(b"2")

            p3 = allocate_unique_path(root, "photo.jpg")
            self.assertEqual(p3, root / "photo (3).jpg")

            # Extensionless file also increments cleanly.
            n1 = allocate_unique_path(root, "README")
            self.assertEqual(n1, root / "README")
            n1.write_bytes(b"1")
            n2 = allocate_unique_path(root, "README")
            self.assertEqual(n2, root / "README (2)")

    def test_skips_directories_and_dangling_symlinks(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "clip.mp4").mkdir()
            os.symlink(root / "nonexistent_target", root / "clip (2).mp4")

            chosen = allocate_unique_path(root, "clip.mp4")
            self.assertEqual(chosen, root / "clip (3).mp4")

    def test_long_filename_collision_respects_255_byte_limit(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # 83 * 3 = 249 bytes + 4 bytes (".jpg") = 253 bytes.
            long_name = ("あ" * 83) + ".jpg"
            (root / long_name).write_bytes(b"1")

            chosen = allocate_unique_path(root, long_name)
            self.assertLessEqual(len(chosen.name.encode("utf-8")), 255)
            self.assertTrue(chosen.name.endswith(" (2).jpg"))

    def test_rejects_unsafe_filenames(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for bad in (
                "",
                "   ",
                ".",
                "..",
                "../evil.jpg",
                "sub/a.jpg",
                "a\\b.jpg",
                "a\x00b.jpg",
                "a\nb.jpg",
                ("a" * 256) + ".jpg",
            ):
                with self.subTest(filename=bad):
                    with self.assertRaises(ValueError):
                        allocate_unique_path(root, bad)


if __name__ == "__main__":
    unittest.main()
