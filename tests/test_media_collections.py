import http.server
import json
import subprocess
import threading
import unittest
from urllib.parse import parse_qs, urlsplit

from linkget.media_collections import (
    DOUYIN_MAX_ITEMS,
    CollectionAuthError,
    CollectionEntry,
    CollectionError,
    CollectionRateLimitError,
    classify_collection_url,
    extract_wbi_keys,
    fetch_bilibili_favlist,
    fetch_bilibili_multi_p,
    fetch_bilibili_season_series,
    fetch_bilibili_space_uploads,
    fetch_bilibili_watchlater,
    fetch_douyin_collection,
    fetch_ytdlp_flat_playlist,
    filter_collection_entries,
    sign_wbi_params,
)


class _LoopbackJsonServer:
    def __init__(self, responder):
        self._responder = responder
        self.requests: list[tuple[str, dict[str, str]]] = []
        outer = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                outer.requests.append((self.path, dict(self.headers)))
                status, payload = outer._responder(self.path, dict(self.headers))
                body = json.dumps(payload).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, fmt, *args):
                pass

        self._server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.base_url = f"http://127.0.0.1:{self._server.server_port}"
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    def __enter__(self):
        self._thread.start()
        return self

    def __exit__(self, exc_type, exc, tb):
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=3)


class CollectionUrlAndFilterTests(unittest.TestCase):
    def test_classify_collection_urls(self):
        cases = [
            ("https://space.bilibili.com/123456", ("bilibili", "up_space", "123456")),
            ("https://space.bilibili.com/123456/video", ("bilibili", "up_space", "123456")),
            ("https://space.bilibili.com/123456/favlist?fid=987654", ("bilibili", "favlist", "987654")),
            ("https://www.bilibili.com/medialist/detail/ml555666", ("bilibili", "favlist", "555666")),
            ("https://space.bilibili.com/123456/channel/collectiondetail?sid=777", ("bilibili", "season", "777")),
            ("https://space.bilibili.com/123456/channel/seriesdetail?sid=888", ("bilibili", "series", "888")),
            ("https://space.bilibili.com/123456/lists/999?type=series", ("bilibili", "series", "999")),
            ("https://www.bilibili.com/list/watchlater", ("bilibili", "watchlater", None)),
            ("https://www.bilibili.com/video/BV1xx411c7mD?p=3", ("bilibili", "multi_p", "BV1xx411c7mD")),
            ("https://www.douyin.com/collection/71234567890", ("douyin", "collection", "71234567890")),
            ("https://www.douyin.com/mix/71234567890", ("douyin", "mix", "71234567890")),
            ("https://www.youtube.com/watch?v=abc123&list=PLxyz999", ("youtube", "playlist", "PLxyz999")),
            ("https://www.youtube.com/@mkbhd/videos", ("youtube", "channel", "@mkbhd")),
            ("https://www.youtube.com/channel/UC12345", ("youtube", "channel", "UC12345")),
            ("https://www.tiktok.com/@creator_name", ("tiktok", "profile", "@creator_name")),
            ("https://www.tiktok.com/@creator_name/playlist/Best-123", ("tiktok", "playlist", "Best-123")),
        ]
        for url, expected in cases:
            classified = classify_collection_url(url)
            self.assertIsNotNone(classified, f"Failed to classify {url}")
            assert classified is not None
            self.assertEqual((classified.site, classified.kind, classified.identifier), expected)

        # Single video without collection/playlist markers or non-http schemes -> None
        self.assertIsNone(classify_collection_url("https://www.bilibili.com/video/BV1xx411c7mD"))
        self.assertIsNone(classify_collection_url("https://www.tiktok.com/@creator/video/123456"))
        self.assertIsNone(classify_collection_url("file:///etc/passwd"))
        self.assertIsNone(classify_collection_url("not a url"))

    def test_filter_collection_entries_ranges_after_current_keyword_and_availability(self):
        entries = [
            CollectionEntry(1, "id1", "Intro Python", "https://example.com/1", available=True),
            CollectionEntry(2, "id2", "Deep Dive", "https://example.com/2", available=False),
            CollectionEntry(3, "id3", "Python Async", "https://example.com/3", available=True),
            CollectionEntry(4, "id4", "Rust Basics", "https://example.com/4", available=True),
            CollectionEntry(5, "id5", "PYTHON Packaging", "https://example.com/5", available=True),
        ]

        # Default skips unavailable entry 2
        self.assertEqual([e.index for e in filter_collection_entries(entries)], [1, 3, 4, 5])
        self.assertEqual(
            [e.index for e in filter_collection_entries(entries, include_unavailable=True)],
            [1, 2, 3, 4, 5],
        )

        # 1-based ranges
        self.assertEqual(
            [e.index for e in filter_collection_entries(entries, select="1-3,5")],
            [1, 3, 5],
        )

        # --after-current strictly after current_index
        self.assertEqual(
            [e.index for e in filter_collection_entries(entries, after_current=True, current_index=3)],
            [4, 5],
        )

        # Case-insensitive keyword filter composed with after_current
        self.assertEqual(
            [e.index for e in filter_collection_entries(entries, after_current=True, current_index=1, keyword="python")],
            [3, 5],
        )

        # Invalid specs & missing current_index
        for bad in ("", "0", "-1", "4-2", "abc", "1,,2"):
            with self.assertRaises(ValueError):
                filter_collection_entries(entries, select=bad)
        with self.assertRaises(ValueError):
            filter_collection_entries(entries, after_current=True, current_index=None)

    def test_wbi_signing_determinism_and_key_extraction(self):
        img_key = "7cd084941338484aae1ad9425b84077c"
        sub_key = "4932caff0ff746eab6f01bf08b70ac45"
        nav = {
            "code": 0,
            "data": {
                "wbi_img": {
                    "img_url": f"https://i0.hdslb.com/bfs/wbi/{img_key}.png",
                    "sub_url": f"https://i0.hdslb.com/bfs/wbi/{sub_key}.png",
                }
            },
        }
        self.assertEqual(extract_wbi_keys(nav), (img_key, sub_key))

        s1 = sign_wbi_params({"mid": 123, "foo": "bar!'()*", "pn": 1}, img_key, sub_key, wts=1700000000)
        s2 = sign_wbi_params({"pn": 1, "foo": "bar", "mid": 123}, img_key, sub_key, wts=1700000000)
        self.assertEqual(s1, s2)
        self.assertEqual(s1["foo"], "bar")
        self.assertEqual(s1["wts"], "1700000000")
        self.assertEqual(len(s1["w_rid"]), 32)


class CollectionFetcherTests(unittest.TestCase):
    def test_bilibili_space_pagination_and_rate_limit_backoff(self):
        calls = {"search": 0}
        sleeps: list[float] = []
        img_key = "a" * 32
        sub_key = "b" * 32

        def responder(path, headers):
            parsed = urlsplit(path)
            qs = parse_qs(parsed.query)
            if parsed.path == "/x/web-interface/nav":
                return 200, {
                    "code": 0,
                    "data": {
                        "wbi_img": {
                            "img_url": f"https://i0.hdslb.com/bfs/wbi/{img_key}.png",
                            "sub_url": f"https://i0.hdslb.com/bfs/wbi/{sub_key}.png",
                        }
                    },
                }
            if parsed.path == "/x/space/wbi/arc/search":
                self.assertIn("w_rid", qs)
                self.assertIn("wts", qs)
                calls["search"] += 1
                if calls["search"] == 1:
                    # Simulate transient Bilibili -412 rate limit on first call
                    return 200, {"code": -412, "message": "request was banned"}
                pn = int(qs["pn"][0])
                if pn == 1:
                    return 200, {
                        "code": 0,
                        "data": {
                            "page": {"count": 3},
                            "list": {
                                "vlist": [
                                    {"bvid": "BV101", "title": "Video 1", "length": "02:30", "author": "Alice"},
                                    {"bvid": "BV102", "title": "Video 2", "length": "01:00:05", "author": "Alice"},
                                ]
                            },
                        },
                    }
                return 200, {
                    "code": 0,
                    "data": {
                        "page": {"count": 3},
                        "list": {
                            "vlist": [
                                {"bvid": "BV103", "title": "Video 3", "length": "00:45", "author": "Alice"},
                            ]
                        },
                    },
                }
            return 404, {"code": -404}

        with _LoopbackJsonServer(responder) as srv:
            listing = fetch_bilibili_space_uploads(
                12345,
                page_size=2,
                base_url=srv.base_url,
                sleep_fn=sleeps.append,
            )
            self.assertEqual(listing.site, "bilibili")
            self.assertEqual(listing.kind, "up_space")
            self.assertEqual(len(listing.entries), 3)
            self.assertEqual([e.entry_id for e in listing.entries], ["BV101", "BV102", "BV103"])
            self.assertEqual(listing.entries[0].duration_seconds, 150.0)
            self.assertEqual(listing.entries[1].duration_seconds, 3605.0)
            self.assertEqual(len(sleeps), 1)

    def test_bilibili_rate_limit_exhausted_raises(self):
        def responder(path, headers):
            return 429, {"code": -412, "message": "too many requests"}

        sleeps: list[float] = []
        with _LoopbackJsonServer(responder) as srv:
            with self.assertRaises(CollectionRateLimitError):
                fetch_bilibili_favlist(
                    999,
                    base_url=srv.base_url,
                    max_retries=2,
                    sleep_fn=sleeps.append,
                )
            self.assertEqual(len(sleeps), 2)

    def test_bilibili_favlist_private_auth_and_invalid_entries(self):
        def responder(path, headers):
            if "SESSDATA=secret_cookie" not in headers.get("Cookie", ""):
                return 200, {"code": 11009, "message": "private favlist"}
            return 200, {
                "code": 0,
                "data": {
                    "info": {"title": "My Private Favs"},
                    "has_more": False,
                    "medias": [
                        {"bvid": "BV201", "title": "Good Video", "attr": 0, "duration": 90, "upper": {"name": "Bob"}},
                        {"bvid": "BV202", "title": "已失效视频", "attr": 9, "duration": 0, "upper": {"name": "Bob"}},
                    ],
                },
            }

        with _LoopbackJsonServer(responder) as srv:
            with self.assertRaises(CollectionAuthError):
                fetch_bilibili_favlist(8888, base_url=srv.base_url)

            listing = fetch_bilibili_favlist(
                8888,
                cookies={"SESSDATA": "secret_cookie"},
                base_url=srv.base_url,
            )
            self.assertEqual(listing.title, "My Private Favs")
            self.assertEqual(len(listing.entries), 2)
            self.assertTrue(listing.entries[0].available)
            self.assertFalse(listing.entries[1].available)

    def test_bilibili_season_multi_p_and_watchlater(self):
        def responder(path, headers):
            parsed = urlsplit(path)
            if parsed.path == "/x/polymer/web-space/seasons_archives_list":
                return 200, {
                    "code": 0,
                    "data": {
                        "meta": {"name": "Course Season"},
                        "page": {"total": 2},
                        "archives": [
                            {"bvid": "BV301", "title": "Ep 1", "duration": 120},
                            {"bvid": "BV302", "title": "Ep 2", "duration": 240},
                        ],
                    },
                }
            if parsed.path == "/x/web-interface/view":
                return 200, {
                    "code": 0,
                    "data": {
                        "bvid": "BV400",
                        "title": "Multi-P Tutorial",
                        "owner": {"name": "Prof"},
                        "pages": [
                            {"page": 1, "part": "Setup", "duration": 60},
                            {"page": 2, "part": "Build", "duration": 180},
                        ],
                    },
                }
            if parsed.path == "/x/v2/history/toview/web":
                return 200, {
                    "code": 0,
                    "data": {
                        "list": [{"bvid": "BV500", "title": "Watch Me", "duration": 300, "owner": {"name": "Carol"}}]
                    },
                }
            return 404, {"code": -404}

        with _LoopbackJsonServer(responder) as srv:
            season = fetch_bilibili_season_series(10, 20, kind="season", base_url=srv.base_url)
            self.assertEqual(season.title, "Course Season")
            self.assertEqual([e.entry_id for e in season.entries], ["BV301", "BV302"])

            multip = fetch_bilibili_multi_p("BV400", current_page=1, base_url=srv.base_url)
            self.assertEqual(multip.current_index, 1)
            self.assertEqual([e.url for e in multip.entries], [
                "https://www.bilibili.com/video/BV400?p=1",
                "https://www.bilibili.com/video/BV400?p=2",
            ])

            with self.assertRaises(CollectionAuthError):
                fetch_bilibili_watchlater(cookies=None, base_url=srv.base_url)
            wl = fetch_bilibili_watchlater(cookies={"SESSDATA": "ok"}, base_url=srv.base_url)
            self.assertEqual([e.entry_id for e in wl.entries], ["BV500"])

    def test_douyin_collection_pagination_and_1000_cap(self):
        def responder(path, headers):
            qs = parse_qs(urlsplit(path).query)
            cursor = int(qs["cursor"][0])
            count = int(qs["count"][0])
            items = [
                {
                    "aweme_id": f"aweme_{cursor + i}",
                    "desc": f"Episode {cursor + i + 1}",
                    "duration": 15000,
                    "author": {"nickname": "DramaCreator"},
                    "mix_info": {"mix_name": "Short Drama"},
                }
                for i in range(count)
            ]
            return 200, {
                "aweme_list": items,
                "cursor": cursor + count,
                "has_more": True,
            }

        with _LoopbackJsonServer(responder) as srv:
            # Requesting more than 1000 still enforces hard cap DOUYIN_MAX_ITEMS = 1000
            listing = fetch_douyin_collection(
                "7123456",
                max_items=2500,
                page_size=50,
                base_url=srv.base_url,
            )
            self.assertEqual(listing.site, "douyin")
            self.assertEqual(listing.title, "Short Drama")
            self.assertEqual(len(listing.entries), DOUYIN_MAX_ITEMS)
            self.assertTrue(listing.truncated)
            self.assertEqual(listing.entries[0].duration_seconds, 15.0)

    def test_ytdlp_flat_playlist_parsing_and_unavailable_handling(self):
        fake_json = json.dumps({
            "title": "Coding Playlist",
            "channel": "DevChannel",
            "entries": [
                {"id": "vidA", "title": "Lesson 1", "url": "vidA", "duration": 120},
                {"id": "vidB", "title": "[Private video]", "url": "vidB", "availability": "private"},
                {"id": "vidC", "title": "Lesson 3", "url": "https://www.youtube.com/watch?v=vidC", "duration": 240},
            ],
        })
        captured_cmd: list[str] = []

        def fake_runner(cmd, **kwargs):
            captured_cmd.extend(cmd)
            return subprocess.CompletedProcess(cmd, 0, stdout=fake_json, stderr="")

        listing = fetch_ytdlp_flat_playlist(
            "https://www.youtube.com/watch?v=vidA&list=PL123",
            ytdlp_bin="/usr/bin/yt-dlp",
            max_items=10,
            runner=fake_runner,
        )
        self.assertIn("--flat-playlist", captured_cmd)
        self.assertIn("--dump-single-json", captured_cmd)
        self.assertEqual(listing.site, "youtube")
        self.assertEqual(listing.kind, "playlist")
        self.assertEqual(listing.current_index, 1)
        self.assertEqual(len(listing.entries), 3)
        self.assertTrue(listing.entries[0].available)
        self.assertFalse(listing.entries[1].available)
        self.assertEqual(listing.entries[0].url, "https://www.youtube.com/watch?v=vidA")

        # Reject flag injection or non-http URLs
        with self.assertRaises(ValueError):
            fetch_ytdlp_flat_playlist("--exec=id", ytdlp_bin="/usr/bin/yt-dlp", runner=fake_runner)
        with self.assertRaises(ValueError):
            fetch_ytdlp_flat_playlist("file:///etc/passwd", ytdlp_bin="/usr/bin/yt-dlp", runner=fake_runner)

        def fail_runner(cmd, **kwargs):
            return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="ERROR: boom")

        with self.assertRaises(CollectionError):
            fetch_ytdlp_flat_playlist("https://www.youtube.com/@demo", ytdlp_bin="/usr/bin/yt-dlp", runner=fail_runner)


if __name__ == "__main__":
    unittest.main()
