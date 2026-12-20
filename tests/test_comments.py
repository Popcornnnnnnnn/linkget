"""Offline unit tests for clean-room Bilibili & YouTube comment fetchers and exporters (G16)."""

from __future__ import annotations

import csv
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
from pathlib import Path
import tempfile
import threading
import unittest
from urllib.parse import parse_qs, urlsplit
import xml.etree.ElementTree as ET
import zipfile

from linkget.comments import (
    CommentArchive,
    CommentItem,
    export_comments_csv,
    export_comments_html,
    export_comments_markdown,
    export_comments_xlsx,
    extract_youtube_video_id,
    fetch_bilibili_comments,
    fetch_youtube_comments,
    neutralize_csv_cell,
    sign_bilibili_wbi_params,
)


class _LoopbackGetServer:
    def __init__(self, handler_fn) -> None:
        self.handler_fn = handler_fn
        self.requests: list[dict[str, object]] = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802
                parsed = urlsplit(self.path)
                query = parse_qs(parsed.query)
                outer.requests.append(
                    {
                        "path": parsed.path,
                        "query": query,
                        "cookie": self.headers.get("Cookie"),
                    }
                )
                status, payload = outer.handler_fn(parsed.path, query, self.headers)
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                if isinstance(payload, bytes):
                    self.wfile.write(payload)
                else:
                    self.wfile.write(json.dumps(payload).encode("utf-8"))

            def log_message(self, format: str, *args: object) -> None:
                return

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.base_url = f"http://127.0.0.1:{self._server.server_port}"
        self._thread = threading.Thread(
            target=self._server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True
        )

    def __enter__(self) -> "_LoopbackGetServer":
        self._thread.start()
        return self

    def __exit__(self, *args: object) -> None:
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=2)


class BilibiliCommentsTests(unittest.TestCase):
    def test_wbi_signing_deterministic(self) -> None:
        img_key = "7cd084941338484aae1ad9425b84077c"
        sub_key = "4932caff0ff746eab6f01bf08b70ac45"
        signed1 = sign_bilibili_wbi_params({"oid": 12345, "type": 1, "note": "a!b'c"}, img_key, sub_key, wts=1700000000)
        signed2 = sign_bilibili_wbi_params({"type": 1, "oid": 12345, "note": "a!b'c"}, img_key, sub_key, wts=1700000000)
        self.assertEqual(signed1, signed2)
        self.assertEqual(signed1["note"], "abc")
        self.assertEqual(len(signed1["w_rid"]), 32)

    def test_pagination_wbi_and_http_412_partial_preservation(self) -> None:
        img_key = "7cd084941338484aae1ad9425b84077c"
        sub_key = "4932caff0ff746eab6f01bf08b70ac45"
        page_calls = [0]

        def route(path: str, query: dict[str, list[str]], headers: object) -> tuple[int, dict[str, object]]:
            if path == "/x/web-interface/nav":
                return (
                    200,
                    {
                        "code": 0,
                        "data": {
                            "wbi_img": {
                                "img_url": f"https://i0.hdslb.com/bfs/wbi/{img_key}.png",
                                "sub_url": f"https://i0.hdslb.com/bfs/wbi/{sub_key}.png",
                            }
                        },
                    },
                )
            if path == "/x/v2/reply/wbi/main":
                self.assertIn("w_rid", query)
                self.assertIn("wts", query)
                page_calls[0] += 1
                if page_calls[0] == 1:
                    return (
                        200,
                        {
                            "code": 0,
                            "data": {
                                "cursor": {
                                    "is_end": False,
                                    "next": 2,
                                    "pagination_reply": {"next_offset": "cursor_page_2"},
                                },
                                "top": {
                                    "upper": {
                                        "rpid": 100,
                                        "ctime": 1712900000,
                                        "like": 999,
                                        "member": {"uname": "UP主"},
                                        "content": {"message": "置顶公告"},
                                        "replies": [],
                                    }
                                },
                                "replies": [
                                    {
                                        "rpid": 101,
                                        "ctime": 1712900100,
                                        "like": 42,
                                        "member": {"uname": "观众A"},
                                        "content": {
                                            "message": "太棒了",
                                            "pictures": [{"img_src": "https://i0.hdslb.com/a.jpg"}],
                                        },
                                        "replies": [
                                            {
                                                "rpid": 1011,
                                                "ctime": 1712900150,
                                                "like": 5,
                                                "member": {"uname": "观众B"},
                                                "content": {"message": "同意楼上"},
                                            }
                                        ],
                                    }
                                ],
                            },
                        },
                    )
                # Simulate HTTP 412 rate limit on page 2!
                return (412, {"code": -412, "message": "rate limited"})
            return (404, {})

        sleeps: list[float] = []
        with _LoopbackGetServer(route) as server:
            archive = fetch_bilibili_comments(
                123456,
                sort="hot",
                limit=50,
                cookies={"SESSDATA": "SECRET_SESS_VAL"},
                base_url=server.base_url,
                allow_loopback=True,
                max_412_retries=2,
                backoff_seconds=0.25,
                sleeper=sleeps.append,
            )

        self.assertEqual(archive.site, "bilibili")
        self.assertTrue(archive.truncated)
        self.assertIn("412", archive.note)
        self.assertNotIn("SECRET_SESS_VAL", archive.note)
        # Bounded backoff ran 2 retries (0.25, 0.5)
        self.assertEqual(sleeps, [0.25, 0.5])
        # Page 1 comments preserved intact!
        self.assertEqual(len(archive.comments), 2)
        self.assertTrue(archive.comments[0].pinned)
        self.assertEqual(archive.comments[0].author, "UP主")
        self.assertEqual(archive.comments[1].replies[0].author, "观众B")
        self.assertEqual(archive.comments[1].images, ("https://i0.hdslb.com/a.jpg",))


class YouTubeCommentsTests(unittest.TestCase):
    def test_video_id_extraction(self) -> None:
        self.assertEqual(extract_youtube_video_id("https://www.youtube.com/watch?v=dQw4w9WgXcQ"), "dQw4w9WgXcQ")
        self.assertEqual(extract_youtube_video_id("https://youtu.be/dQw4w9WgXcQ"), "dQw4w9WgXcQ")
        self.assertEqual(extract_youtube_video_id("https://www.youtube.com/shorts/dQw4w9WgXcQ"), "dQw4w9WgXcQ")
        self.assertEqual(extract_youtube_video_id("dQw4w9WgXcQ"), "dQw4w9WgXcQ")
        with self.assertRaises(ValueError):
            extract_youtube_video_id("https://evil.example/watch?v=dQw4w9WgXcQ")

    def test_youtube_api_v3_and_quota_403_fallback_to_ytdlp(self) -> None:
        def ok_route(path: str, query: dict[str, list[str]], headers: object) -> tuple[int, dict[str, object]]:
            if path == "/youtube/v3/commentThreads":
                return (
                    200,
                    {
                        "items": [
                            {
                                "id": "c1",
                                "snippet": {
                                    "topLevelComment": {
                                        "id": "c1",
                                        "snippet": {
                                            "authorDisplayName": "Alice",
                                            "textOriginal": "Great explanation!",
                                            "likeCount": 120,
                                            "publishedAt": "2026-04-12T10:00:00Z",
                                        },
                                    }
                                },
                                "replies": {
                                    "comments": [
                                        {
                                            "id": "c1.r1",
                                            "snippet": {
                                                "authorDisplayName": "Bob",
                                                "textOriginal": "Agreed!",
                                                "likeCount": 3,
                                                "publishedAt": "2026-04-12T10:05:00Z",
                                            },
                                        }
                                    ]
                                },
                            }
                        ]
                    },
                )
            return (404, {})

        with _LoopbackGetServer(ok_route) as server:
            archive = fetch_youtube_comments(
                "https://youtu.be/dQw4w9WgXcQ",
                api_key="API_KEY_SECRET_123",
                api_base_url=server.base_url,
                allow_loopback=True,
            )
        self.assertEqual(len(archive.comments), 1)
        self.assertEqual(archive.comments[0].author, "Alice")
        self.assertEqual(archive.comments[0].replies[0].author, "Bob")

        # Quota 403 -> automatic fallback to ytdlp_runner without leaking api_key.
        def quota_route(path: str, query: dict[str, list[str]], headers: object) -> tuple[int, dict[str, object]]:
            return (403, {"error": {"message": "quotaExceeded"}})

        def fake_ytdlp(url: str, limit: int, include_replies: bool) -> dict[str, object]:
            return {
                "title": "Demo Video",
                "comments": [
                    {"id": "yt1", "parent": "root", "author": "Creator", "text": "Pinned note", "like_count": 50, "is_pinned": True, "timestamp": 1712900000},
                    {"id": "yt1_r1", "parent": "yt1", "author": "Viewer", "text": "Thanks!", "like_count": 4, "timestamp": 1712900200},
                ],
            }

        with _LoopbackGetServer(quota_route) as server:
            fb_archive = fetch_youtube_comments(
                "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
                api_key="API_KEY_SECRET_999",
                ytdlp_runner=fake_ytdlp,
                api_base_url=server.base_url,
                allow_loopback=True,
            )
        self.assertEqual(fb_archive.title, "Demo Video")
        self.assertIn("yt-dlp", fb_archive.note)
        self.assertNotIn("API_KEY_SECRET_999", fb_archive.note)
        self.assertTrue(fb_archive.comments[0].pinned)
        self.assertEqual(fb_archive.comments[0].replies[0].text, "Thanks!")


class ExportersTests(unittest.TestCase):
    def _sample_archive(self) -> CommentArchive:
        return CommentArchive(
            site="bilibili",
            source_url="https://www.bilibili.com/video/BV1xx411c7mD",
            title='Video <script>alert("xss")</script> & 弹幕',
            comments=(
                CommentItem(
                    comment_id="c1",
                    parent_id=None,
                    author='<b>Evil</b> =CMD()',
                    text='Hello <img src=x onerror=alert(1)>\n=SUM(A1:A2)',
                    timestamp=1712908800,
                    likes=88,
                    pinned=True,
                    images=("https://i0.hdslb.com/ok.jpg", "javascript:alert(1)"),
                    replies=(
                        CommentItem(
                            comment_id="r1",
                            parent_id="c1",
                            author="+ReplyUser",
                            text="@HYPERLINK(\"http://evil\") & \x07ctrl",
                            timestamp=1712909000,
                            likes=7,
                        ),
                    ),
                ),
            ),
            truncated=True,
            note="Partial export due to 412",
        )

    def test_html_xss_escaping_and_dark_mode(self) -> None:
        archive = self._sample_archive()
        with tempfile.TemporaryDirectory() as tmp:
            out = export_comments_html(archive, Path(tmp) / "comments.html")
            text = out.read_text(encoding="utf-8")
            self.assertIn("prefers-color-scheme: dark", text)
            self.assertNotIn("<script>alert", text)
            self.assertNotIn("<img src=x onerror=", text)
            self.assertNotIn("javascript:alert", text)
            self.assertIn("&lt;script&gt;alert(&quot;xss&quot;)&lt;/script&gt;", text)
            self.assertIn("https://i0.hdslb.com/ok.jpg", text)
            self.assertIn("Pinned", text)

    def test_xlsx_valid_ooxml_zip_outline_level_and_escaping(self) -> None:
        archive = self._sample_archive()
        with tempfile.TemporaryDirectory() as tmp:
            out = export_comments_xlsx(archive, Path(tmp) / "comments.xlsx")
            with zipfile.ZipFile(out, "r") as zf:
                names = set(zf.namelist())
                self.assertTrue(
                    {
                        "[Content_Types].xml",
                        "_rels/.rels",
                        "xl/workbook.xml",
                        "xl/_rels/workbook.xml.rels",
                        "xl/styles.xml",
                        "xl/worksheets/sheet1.xml",
                    }.issubset(names)
                )
                # Every XML file in the archive must parse cleanly.
                for name in names:
                    ET.fromstring(zf.read(name))

                sheet_root = ET.fromstring(zf.read("xl/worksheets/sheet1.xml"))
                ns = {"s": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
                sheet_fmt = sheet_root.find("s:sheetFormatPr", ns)
                self.assertIsNotNone(sheet_fmt)
                self.assertEqual(sheet_fmt.attrib.get("outlineLevelRow"), "1")

                rows = sheet_root.findall("s:sheetData/s:row", ns)
                self.assertEqual(len(rows), 3)  # header + 1 comment + 1 reply
                self.assertIsNone(rows[1].attrib.get("outlineLevel"))
                self.assertEqual(rows[2].attrib.get("outlineLevel"), "1")

                sheet_text = zf.read("xl/worksheets/sheet1.xml").decode("utf-8")
                self.assertNotIn("\x07", sheet_text)
                self.assertIn("&lt;b&gt;Evil&lt;/b&gt;", sheet_text)

    def test_csv_bom_and_formula_injection_neutralization(self) -> None:
        for payload in ("=1+1", "+1+1", "-2+3", "@SUM(A1)", "\t=1+1", "\r=1+1", "  =CMD()"):
            with self.subTest(payload=payload):
                self.assertTrue(neutralize_csv_cell(payload).startswith("'"))
        self.assertEqual(neutralize_csv_cell("normal text"), "normal text")

        archive = self._sample_archive()
        with tempfile.TemporaryDirectory() as tmp:
            out = export_comments_csv(archive, Path(tmp) / "comments.csv")
            raw = out.read_bytes()
            self.assertTrue(raw.startswith(b"\xef\xbb\xbf"))  # UTF-8 BOM
            rows = list(csv.reader(io.StringIO(raw.decode("utf-8-sig"))))
            self.assertEqual(len(rows), 3)
            # Reply author "+ReplyUser" and reply text "@HYPERLINK..." must be prefixed with '
            self.assertTrue(rows[2][3].startswith("'+ReplyUser"))
            self.assertTrue(rows[2][7].startswith("'@HYPERLINK"))

    def test_markdown_export_and_directory_guards(self) -> None:
        archive = self._sample_archive()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            out = export_comments_markdown(archive, root / "comments.md")
            md = out.read_text(encoding="utf-8")
            self.assertIn("**[Pinned]**", md)
            self.assertIn("likes: 88", md)
            self.assertIn("  - **+ReplyUser**", md)
            self.assertIn("Partial export due to 412", md)

            for exporter in (
                export_comments_html,
                export_comments_xlsx,
                export_comments_csv,
                export_comments_markdown,
            ):
                with self.assertRaises(ValueError):
                    exporter(archive, root)


if __name__ == "__main__":
    unittest.main()
