"""Offline unit tests for linkget.tui (G31a)."""
from __future__ import annotations

import io
import json
import unittest

from linkget.tui import (
    BUILTIN_HELP_TOPICS,
    LibraryRecord,
    PickerItem,
    QueueItem,
    TuiController,
    TuiNonInteractiveError,
    TuiState,
    build_cli_args_from_state,
    compress_index_selection,
    ensure_interactive_tty,
    extract_input_targets,
    format_help_results,
    redact_display_url,
    render_ansi_screen,
    run_tui,
    search_help_topics,
)


class _FakeTty(io.StringIO):
    def __init__(self, initial: str = "", *, tty: bool = True):
        super().__init__(initial)
        self._tty = tty

    def isatty(self) -> bool:
        return self._tty


class TuiTests(unittest.TestCase):
    def test_input_target_extraction_and_redaction(self):
        share_text = (
            "分享一个视频 https://www.bilibili.com/video/BV1xx411c7mD?token=supersecret123&p=1。\n"
            "备用磁力 magnet:?xt=urn:btih:0123456789abcdef0123456789abcdef01234567\n"
            "迅雷 thunder://QUFodHRwOi8vZXhhbXBsZS5jb20vYS5tcDRaWg==\n"
            "重复 https://www.bilibili.com/video/BV1xx411c7mD?token=supersecret123&p=1"
        )
        targets = extract_input_targets(share_text)
        self.assertEqual(
            targets,
            [
                "https://www.bilibili.com/video/BV1xx411c7mD?token=supersecret123&p=1",
                "magnet:?xt=urn:btih:0123456789abcdef0123456789abcdef01234567",
                "thunder://QUFodHRwOi8vZXhhbXBsZS5jb20vYS5tcDRaWg==",
            ],
        )

        redacted = redact_display_url("https://alice:pw123@example.com/v?token=abc999&p=2")
        self.assertNotIn("pw123", redacted)
        self.assertNotIn("abc999", redacted)
        self.assertIn("token=REDACTED", redacted)
        self.assertIn("p=2", redacted)

    def test_quick_save_controller_qr_scan_and_cli_arg_builder(self):
        submitted: list[list[str]] = []
        ctrl = TuiController(
            on_submit=lambda argv: (submitted.append(argv) or "job-42"),
            on_qr_scan=lambda: ["https://weixin.qq.com/sph/DemoShare123"],
        )

        # Trigger clipboard QR scan populates Quick Save input
        links = ctrl.trigger_clipboard_qr()
        self.assertEqual(links, ["https://weixin.qq.com/sph/DemoShare123"])
        self.assertIn("weixin.qq.com/sph/DemoShare123", ctrl.state.save_form.raw_input)

        # Configure options via controller methods and keys
        ctrl.state.save_form.mode = "video"
        ctrl.state.save_form.destination = "folder"
        ctrl.state.save_form.folder_path = "/tmp/My Videos"
        ctrl.state.save_form.quality = "1080p"
        ctrl.state.save_form.codec = "h264"
        ctrl.toggle_option("allow_hdr")  # False -> --no-hdr
        ctrl.toggle_option("save_cover")
        ctrl.toggle_option("embed_cover")
        ctrl.toggle_option("save_subs")
        ctrl.toggle_option("danmaku")
        ctrl.toggle_option("no_pcdn")
        ctrl.toggle_option("clip_accurate")
        ctrl.toggle_option("upload_gdrive")
        ctrl.state.save_form.items = "1-3,5"
        ctrl.state.save_form.subfolder = "site-author"
        ctrl.state.save_form.filename_template = "author_title"
        ctrl.state.save_form.proxy = "socks5h://127.0.0.1:7897"

        action = ctrl.submit_quick_save()
        self.assertEqual(action.kind, "submit")
        self.assertEqual(action.payload["task_id"], "job-42")
        self.assertEqual(len(submitted), 1)
        argv = submitted[0]
        self.assertIn("--as", argv)
        self.assertIn("video", argv)
        self.assertIn("--to", argv)
        self.assertIn("/tmp/My Videos", argv)
        self.assertIn("--quality", argv)
        self.assertIn("1080p", argv)
        self.assertIn("--codec", argv)
        self.assertIn("h264", argv)
        self.assertIn("--no-hdr", argv)
        self.assertIn("--no-pcdn", argv)
        self.assertIn("--clip-accurate", argv)
        self.assertIn("--save-cover", argv)
        self.assertIn("--embed-cover", argv)
        self.assertIn("--save-subs", argv)
        self.assertIn("--sub-langs", argv)
        self.assertIn("--danmaku", argv)
        self.assertIn("--items", argv)
        self.assertIn("1-3,5", argv)
        self.assertIn("--subfolder", argv)
        self.assertIn("site-author", argv)
        self.assertIn("--filename-template", argv)
        self.assertIn("author_title", argv)
        self.assertIn("--proxy", argv)
        self.assertIn("--upload-gdrive", argv)
        # Positional URL comes strictly after '--'
        sep_idx = argv.index("--")
        self.assertEqual(argv[sep_idx + 1 :], ["https://weixin.qq.com/sph/DemoShare123"])
        self.assertEqual(len(ctrl.state.queue), 1)
        self.assertEqual(ctrl.state.queue[0].task_id, "job-42")

        # Subcommand modes: read / sniff / record
        for sub_mode, expected_head in (("read", "read"), ("sniff", "sniff"), ("record", "record")):
            st = TuiState()
            st.save_form.mode = sub_mode
            st.save_form.raw_input = "https://example.com/item/1"
            built = build_cli_args_from_state(st)
            self.assertEqual(built[0], expected_head)
            self.assertEqual(built[-2:], ["--", "https://example.com/item/1"])

        # Flag injection in option values is rejected
        bad = TuiState()
        bad.save_form.raw_input = "https://example.com/v"
        bad.save_form.proxy = "--exec evil"
        with self.assertRaises(ValueError):
            build_cli_args_from_state(bad)

        bad_dir = TuiState()
        bad_dir.save_form.raw_input = "https://example.com/v"
        bad_dir.save_form.destination = "folder"
        bad_dir.save_form.folder_path = "--evil-dir"
        with self.assertRaises(ValueError):
            build_cli_args_from_state(bad_dir)

    def test_picker_multi_select_invert_after_current_filter_and_apply(self):
        ctrl = TuiController()
        ctrl.select_tab("picker")
        ctrl.load_picker_items(
            [
                PickerItem(1, "Intro Episode", "https://example.com/1"),
                PickerItem(2, "Deep Dive Python", "https://example.com/2"),
                PickerItem(3, "Unavailable Clip", "https://example.com/3", available=False),
                PickerItem(4, "Deep Dive Rust", "https://example.com/4"),
                PickerItem(5, "Final Wrapup", "https://example.com/5"),
            ],
            title="Demo Playlist",
            source_url="https://example.com/playlist",
            current_index=2,
        )

        # Toggle #1 via Space
        ctrl.handle_key(" ")
        self.assertEqual(ctrl.picker_selection_spec(), "1")

        # Unavailable #3 cannot be toggled on
        ctrl.picker_move(2)
        self.assertFalse(ctrl.picker_toggle())
        self.assertEqual(ctrl.picker_selection_spec(), "1")

        # Invert via 'i' selects #2, #4, #5 (skipping unavailable #3)
        ctrl.handle_key("i")
        self.assertEqual(ctrl.picker_selection_spec(), "2,4-5")

        # Select all via 'a' selects 1,2,4,5
        ctrl.handle_key("a")
        self.assertEqual(ctrl.picker_selection_spec(), "1-2,4-5")

        # After-current via 'c' selects from current_index=2 onward -> 2,4-5
        ctrl.handle_key("c")
        self.assertEqual(ctrl.picker_selection_spec(), "2,4-5")

        # Filter '/' narrows visible list to "Deep Dive" (#2 and #4)
        visible = ctrl.picker_set_filter("deep dive")
        self.assertEqual([item.index for item in visible], [2, 4])
        ctrl.picker_select_none()
        ctrl.picker_toggle()  # toggles #2 on
        self.assertEqual(ctrl.picker_selection_spec(), "2,5")

        # Apply via Enter populates Quick Save --items and switches to save tab
        action = ctrl.handle_key("\n")
        assert action is not None
        self.assertEqual(action.kind, "picker_apply")
        self.assertEqual(ctrl.state.save_form.items, "2,5")
        self.assertEqual(ctrl.state.active_tab, "save")
        self.assertEqual(ctrl.state.save_form.raw_input, "https://example.com/playlist")
        self.assertEqual(compress_index_selection([1, 2, 3, 5, 7, 8, 9]), "1-3,5,7-9")

    def test_queue_and_library_controller_actions(self):
        cancelled: list[str] = []
        retried: list[str] = []
        state = TuiState(
            queue=[
                QueueItem("t1", "video1.mp4", "https://example.com/1", status="active", progress_percent=45.0, speed_bps=2_097_152, eta_seconds=12),
                QueueItem("t2", "video2.mp4", "https://example.com/2", status="failed", progress_percent=10.0, error="timeout"),
            ],
            library_records=[
                LibraryRecord("l1", "Bilibili 4K Demo", "bilibili", "https://www.bilibili.com/video/BV1?token=secret", "completed", "Tech", "UP1", "/tmp/a.mp4"),
                LibraryRecord("l2", "YouTube Jazz Live", "youtube", "https://youtu.be/xyz", "completed", "Music", "Band", "/tmp/b.mp4"),
            ],
        )
        ctrl = TuiController(
            state,
            on_queue_cancel=lambda item: cancelled.append(item.task_id),
            on_queue_retry=lambda item: retried.append(item.task_id),
        )

        # Queue pause -> resume -> cancel -> retry
        ctrl.select_tab("queue")
        ctrl.handle_key("p")
        self.assertEqual(ctrl.state.queue[0].status, "paused")
        ctrl.handle_key("p")
        self.assertEqual(ctrl.state.queue[0].status, "active")
        ctrl.handle_key("x")
        self.assertEqual(ctrl.state.queue[0].status, "cancelled")
        self.assertEqual(cancelled, ["t1"])

        ctrl.handle_key("j")
        ctrl.handle_key("r")
        self.assertEqual(ctrl.state.queue[1].status, "active")
        self.assertIsNone(ctrl.state.queue[1].error)
        self.assertEqual(retried, ["t2"])

        # Library search + site/folder filtering + detail toggle
        ctrl.select_tab("library")
        hits = ctrl.library_search("4k", site="bilibili", folder="Tech")
        self.assertEqual([r.item_id for r in hits], ["l1"])
        ctrl.handle_key("\n")
        self.assertTrue(ctrl.state.library_show_detail)

        # Rendered library detail redacts sensitive query params
        frame = render_ansi_screen(ctrl.state, color=True)
        self.assertIn("\x1b[", frame)
        self.assertIn("Bilibili 4K Demo", frame)
        self.assertNotIn("token=secret", frame)
        self.assertIn("token=REDACTED", frame)

    def test_searchable_help_topics_and_formatting(self):
        all_topics = search_help_topics("")
        self.assertEqual(len(all_topics), len(BUILTIN_HELP_TOPICS))

        # English & Chinese search coverage across all key domains
        for query, expected_id in (
            ("proxy", "proxy"),
            ("代理", "proxy"),
            ("keychain", "login"),
            ("视频号", "weixin-channels"),
            ("danmaku", "bilibili"),
            ("magnet", "pan-bt-tg"),
            ("livephoto", "photos"),
            ("mcp", "mcp-agent"),
            ("shortcuts", "tui-shortcuts"),
        ):
            results = search_help_topics(query)
            self.assertTrue(results, msg=f"No help hits for {query!r}")
            self.assertEqual(results[0].topic_id, expected_id, msg=f"Unexpected top hit for {query!r}")

        json_out = format_help_results(search_help_topics("proxy"), as_json=True)
        parsed = json.loads(json_out)
        self.assertEqual(parsed["schema_version"], 1)
        self.assertGreaterEqual(parsed["count"], 1)
        self.assertEqual(parsed["topics"][0]["topic_id"], "proxy")

        text_out = format_help_results(search_help_topics("nonexistent-xyz-topic"), as_json=False)
        self.assertIn("No matching help topics", text_out)

    def test_render_ansi_screen_all_tabs_dark_theme_and_plain(self):
        ctrl = TuiController()
        ctrl.load_picker_items([PickerItem(1, "Ep 1", "https://example.com/1")])
        ctrl.state.queue.append(QueueItem("q1", "demo.mp4", "https://example.com/1", "active", 50.0, 512_000, 15))
        ctrl.state.library_records.append(LibraryRecord("i1", "Saved Clip", "youtube", "https://youtu.be/1"))

        for tab in ("save", "picker", "queue", "library", "help"):
            ctrl.select_tab(tab)
            ansi = render_ansi_screen(ctrl.state, color=True)
            plain = render_ansi_screen(ctrl.state, color=False)
            self.assertIn("\x1b[48;5;234m", ansi)  # dark background escape code
            self.assertNotIn("\x1b[", plain)
            self.assertIn("LinkGet", plain)

    def test_non_interactive_guardrails_and_scripted_tty_run(self):
        tty_in = _FakeTty(tty=True)
        tty_out = _FakeTty(tty=True)
        pipe_in = _FakeTty(tty=False)
        pipe_out = _FakeTty(tty=False)

        with self.assertRaises(TuiNonInteractiveError):
            ensure_interactive_tty(non_interactive=True, env={}, stdin=tty_in, stdout=tty_out)
        with self.assertRaises(TuiNonInteractiveError):
            ensure_interactive_tty(env={"LINKGET_NON_INTERACTIVE": "1"}, stdin=tty_in, stdout=tty_out)
        with self.assertRaises(TuiNonInteractiveError):
            ensure_interactive_tty(env={"TERM": "dumb"}, stdin=tty_in, stdout=tty_out)
        with self.assertRaises(TuiNonInteractiveError):
            ensure_interactive_tty(env={}, stdin=pipe_in, stdout=tty_out)
        with self.assertRaises(TuiNonInteractiveError):
            ensure_interactive_tty(env={}, stdin=tty_in, stdout=pipe_out)

        # Scripted interactive run on fake TTY switches tabs and exits cleanly on 'q'
        keys = iter(["2", "5", "q"])
        out_buf = _FakeTty(tty=True)
        final_state = run_tui(
            prefer_textual=False,
            env={"TERM": "xterm-256color"},
            stdin=tty_in,
            stdout=out_buf,
            key_reader=lambda: next(keys),
        )
        self.assertEqual(final_state.active_tab, "help")
        self.assertTrue(final_state.should_quit)
        self.assertIn("Searchable Built-in Help", out_buf.getvalue())


if __name__ == "__main__":
    unittest.main()
