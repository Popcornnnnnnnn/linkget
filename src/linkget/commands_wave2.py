"""Wave 2 CLI subcommands and cross-module glue (G13-G17, G19-G26, G31a)."""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import contextlib
from dataclasses import asdict
import io
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.parse
import urllib.request
import webbrowser

if __package__:
    from . import (
        accounts,
        agent_output,
        bilibili_auth,
        comments,
        danmaku,
        engine_update,
        gdrive_backup,
        isolated_browser,
        library_db,
        live_record,
        media_collections,
        media_limits,
        naming,
        onboarding_guide,
        proxy_net,
        qr_vision,
        runtime,
        secure_store,
        tui,
    )
    from .output import status
    from .session import LOGIN_URLS
else:
    import accounts, agent_output, bilibili_auth, comments, danmaku, engine_update, gdrive_backup, isolated_browser, library_db, live_record, media_collections, media_limits, naming, onboarding_guide, proxy_net, qr_vision, runtime, secure_store, tui
    from output import status
    from session import LOGIN_URLS

WAVE2_COMMANDS = frozenset({
    "list",
    "record",
    "comments",
    "qr",
    "history",
    "search",
    "folders",
    "info",
    "cloud",
    "tui",
    "mcp-config",
})


def data_root() -> Path:
    return accounts.directory().parent


def library_db_path() -> Path:
    return data_root() / "library.db"


def engine_overrides_root() -> Path:
    return data_root() / "engine_overrides"


def secure_store_root() -> Path:
    return data_root() / "secure_sessions"


def gdrive_state_dir() -> Path:
    return data_root() / "gdrive"


def open_library_db() -> library_db.LibraryDB:
    return library_db.LibraryDB(library_db_path())


def capture_library_cover(files, records, find_tool) -> bytes | None:
    """Read one verified staged asset. Never seek into Photos or follow playlists."""
    try:
        source = next(iter(files))
        if source.is_symlink() or not source.is_file() or source.stat().st_size < 32:
            return None
        suffix = source.suffix.lower()
        video = suffix in {".mp4", ".mov", ".m4v"}
        # Pin single-image demuxers. image2 interprets filenames as sequences,
        # and a relative filename containing ':' could look like a protocol.
        image_format = {".jpg": "jpeg_pipe", ".jpeg": "jpeg_pipe", ".png": "png_pipe",
                        ".webp": "webp_pipe", ".tif": "tiff_pipe", ".tiff": "tiff_pipe",
                        ".gif": "gif"}.get(suffix)
        demuxer = ["-f", image_format] if image_format else []
        try:
            duration = float(records[0].get("duration") or 0) if video and records else 0
        except (TypeError, ValueError):
            duration = 0
        seek = ["-ss", str(min(30, duration * 0.25))] if duration > 0 else []
        filters = "scale='min(640,iw)':'min(640,ih)':force_original_aspect_ratio=decrease"
        if video:
            # Skip black leaders even if the extractor provided no duration.
            filters += ",blackframe=amount=0,metadata=mode=select:key=lavfi.blackframe.pblack:value=95:function=less,thumbnail=8"
        result = subprocess.run(
            [find_tool("ffmpeg"), "-nostdin", "-v", "error", "-threads", "2",
             "-protocol_whitelist", "file", "-format_whitelist",
             "mov,mp4,m4a,3gp,3g2,mj2,jpeg_pipe,png_pipe,webp_pipe,tiff_pipe,gif",
             *seek, *demuxer, "-i", str(source.absolute()), "-map", "0:v:0", "-frames:v", "1",
             "-vf", filters, "-map_metadata", "-1", "-c:v", "mjpeg", "-q:v", "4",
             "-f", "image2pipe", "pipe:1"],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=1.2, check=True,
        )
        if result.stdout.startswith(b"\xff\xd8") and result.stdout.endswith(b"\xff\xd9"):
            return result.stdout
    except Exception:
        pass
    return None


def record_download_best_effort(
    canonical_url: str,
    *,
    local_paths=(),
    cover: bytes | None = None,
    media_id: str | None = None,
    site: str = "",
    media_type: str = "video",
    title: str = "",
    author: str = "",
    duration_seconds: float | None = None,
    filesize_bytes: int | None = None,
    quality_summary: str = "",
    status_value: str = "completed",
) -> None:
    """Best-effort, non-fatal recording of completed downloads in LibraryDB."""
    if not canonical_url:
        return
    try:
        db = open_library_db()
        try:
            item = db.record_download(
                canonical_url,
                local_paths=list(local_paths),
                media_id=media_id,
                site=site,
                media_type=media_type,
                title=title,
                author=author,
                duration_seconds=duration_seconds,
                filesize_bytes=filesize_bytes,
                quality_summary=quality_summary,
                status=status_value,
            )
            if cover:
                db.store_cover(item, cover)
        finally:
            db.close()
    except Exception:
        pass


def parse_danmaku_area(raw) -> int:
    if isinstance(raw, bool):
        raise ValueError("--danmaku-area must be between 10 and 100 (or 0.1 to 1.0).")
    try:
        val = float(raw)
    except (TypeError, ValueError) as exc:
        raise ValueError("--danmaku-area must be a number between 10 and 100 (or 0.1 to 1.0).") from exc
    if 0.1 <= val <= 1.0:
        area = int(round(val * 100))
    else:
        area = int(round(val))
    if not (10 <= area <= 100):
        raise ValueError("--danmaku-area must be between 10 and 100 (or 0.1 to 1.0).")
    return area


def _emit_or_error(cmd_name: str, args, error: BaseException, *, exit_code: int = 1) -> int:
    if getattr(args, "json", False) or runtime.json_mode():
        agent_output.emit(agent_output.error_payload(cmd_name, error, exit_code=exit_code))
    else:
        status("Error", str(error), "31", stream=sys.stderr)
    return exit_code


def _setup_modes(args) -> None:
    if getattr(args, "non_interactive", False) or getattr(args, "json", False):
        runtime.set_non_interactive(True)
    if getattr(args, "json", False):
        runtime.set_json_mode(True)


def _run_nested_cli(cli_mod, argv: list[str], *, capture_json: bool) -> tuple[int, dict | None]:
    if not capture_json:
        return cli_mod.main(argv), None
    nested_argv = list(argv)
    if "--json" not in nested_argv:
        nested_argv.append("--json")
    if "--non-interactive" not in nested_argv:
        nested_argv.append("--non-interactive")
    saved_modes = runtime.snapshot_modes()
    out_buf, err_buf = io.StringIO(), io.StringIO()
    try:
        with contextlib.redirect_stdout(out_buf), contextlib.redirect_stderr(err_buf):
            code = cli_mod.main(nested_argv)
    finally:
        runtime.restore_modes(saved_modes)
    parsed = None
    for line in reversed(out_buf.getvalue().splitlines()):
        stripped = line.strip()
        if not stripped:
            continue
        try:
            candidate = json.loads(stripped)
            if isinstance(candidate, dict):
                parsed = candidate
                break
        except ValueError:
            continue
    return code, parsed


def _entry_to_dict(entry: media_collections.CollectionEntry) -> dict:
    return {
        "index": entry.index,
        "id": entry.entry_id,
        "title": entry.title,
        "url": entry.url,
        "duration_seconds": entry.duration_seconds,
        "author": entry.uploader,
        "available": entry.available,
        "extra": dict(entry.extra or {}),
    }


def _comment_to_dict(item: comments.CommentItem) -> dict:
    return {
        "comment_id": item.comment_id,
        "parent_id": item.parent_id,
        "author": item.author,
        "text": item.text,
        "timestamp": item.timestamp,
        "likes": item.likes,
        "pinned": item.pinned,
        "images": list(item.images),
        "replies": [_comment_to_dict(rep) for rep in item.replies],
    }


def _fetch_collection(url: str, cli_mod) -> media_collections.CollectionListing:
    classified = media_collections.classify_collection_url(url)
    if classified is not None:
        site = classified.site
        kind = classified.kind
        if site == "bilibili" and kind in {"up_space", "bilibili_space"}:
            return media_collections.fetch_bilibili_space_uploads(classified.identifier)
        if site == "bilibili" and kind in {"favlist", "bilibili_favlist"}:
            return media_collections.fetch_bilibili_favlist(classified.identifier)
        if site == "bilibili" and kind in {"season", "series", "bilibili_season", "bilibili_series"}:
            season_kind = "season" if "season" in kind else "series"
            return media_collections.fetch_bilibili_season_series(
                classified.secondary_id or "",
                classified.identifier or "",
                kind=season_kind,
            )
        if site == "bilibili" and kind in {"multi_p", "bilibili_multi_p"}:
            try:
                return media_collections.fetch_bilibili_pagelist(
                    classified.identifier,
                    current_page=classified.page_num,
                )
            except media_collections.CollectionError:
                return media_collections.fetch_bilibili_multi_p(
                    classified.identifier,
                    current_page=classified.page_num,
                )
        if site == "bilibili" and kind in {"watchlater", "bilibili_watchlater"}:
            return media_collections.fetch_bilibili_watchlater(cookies=None)
        if site == "douyin" and kind in {"collection", "mix", "douyin_collection"}:
            return media_collections.fetch_douyin_collection(classified.identifier)
    bili_vid = media_collections.extract_bilibili_video_id(url)
    if bili_vid is not None:
        vid, page_num = bili_vid
        try:
            return media_collections.fetch_bilibili_pagelist(vid, current_page=page_num)
        except media_collections.CollectionError:
            pass
    ytdlp_bin = cli_mod.find_tool("yt-dlp") if cli_mod is not None else None
    return media_collections.fetch_ytdlp_flat_playlist(url, ytdlp_bin=ytdlp_bin)


def cmd_list(argv: list[str], cli_mod) -> int:
    parser = argparse.ArgumentParser(
        prog="linkget list",
        description="List, filter, and optionally download playlists, channels, and collections.",
    )
    parser.add_argument("url", help="Collection, playlist, space, or multi-part URL")
    parser.add_argument("--select", metavar="RANGE", help="1-based selection range (e.g. 1,3-5)")
    parser.add_argument("--after-current", action="store_true", help="Select entries from current episode onward")
    parser.add_argument("--filter", dest="keyword", metavar="KEYWORD", help="Filter entries by title keyword")
    parser.add_argument("--download", action="store_true", help="Download the filtered entries via batch")
    parser.add_argument("--folder", type=Path, help="Destination folder when --download is set")
    parser.add_argument("--json", action="store_true", help="Print structured JSON output on stdout")
    parser.add_argument("--non-interactive", action="store_true", help="Never prompt or animate spinners")
    args = parser.parse_args(argv)
    _setup_modes(args)
    try:
        listing = _fetch_collection(args.url, cli_mod)
        filtered = media_collections.filter_collection_entries(
            listing.entries,
            select=args.select,
            after_current=args.after_current,
            current_index=listing.current_index,
            keyword=args.keyword,
        )
        download_exit = None
        download_result = None
        if args.download and filtered:
            batch_argv = ["batch", *[entry.url for entry in filtered]]
            if args.folder is not None:
                batch_argv.extend(["--folder", str(args.folder)])
            if args.non_interactive or args.json:
                batch_argv.append("--non-interactive")
            download_exit, download_result = _run_nested_cli(cli_mod, batch_argv, capture_json=bool(args.json))
        payload = {
            "schema_version": agent_output.SCHEMA_VERSION,
            "ok": download_exit in (None, 0),
            "command": "list",
            "site": listing.site,
            "kind": listing.kind,
            "title": listing.title,
            "url": listing.url,
            "current_index": listing.current_index,
            "total_count": len(listing.entries),
            "filtered_count": len(filtered),
            "truncated": listing.truncated,
            "items": [_entry_to_dict(entry) for entry in filtered],
        }
        if download_exit is not None:
            payload["download_exit_code"] = download_exit
        if download_result is not None:
            payload["download_result"] = download_result
        if args.json:
            agent_output.emit(payload)
        else:
            status("Collection", f"{listing.title or listing.site} ({len(filtered)}/{len(listing.entries)} items)")
            for entry in filtered:
                status(f"#{entry.index}", f"{entry.title} · {entry.url}")
        return 0 if payload["ok"] else 1
    except (OSError, ValueError, RuntimeError, media_collections.CollectionError) as error:
        return _emit_or_error("list", args, error)


def cmd_record(argv: list[str], cli_mod) -> int:
    parser = argparse.ArgumentParser(
        prog="linkget record",
        description="Record a live stream to a fragmented crash-safe MP4 file.",
    )
    parser.add_argument("url", help="Live stream page or direct stream URL")
    parser.add_argument("--folder", type=Path, help="Output folder (default: current folder)")
    parser.add_argument("--max-duration", metavar="DURATION", help="Maximum recording duration (e.g. 30m, 1h)")
    parser.add_argument("--json", action="store_true", help="Print structured JSON output on stdout")
    parser.add_argument("--non-interactive", action="store_true", help="Never prompt or animate spinners")
    args = parser.parse_args(argv)
    _setup_modes(args)
    try:
        max_dur_s = media_limits.parse_duration(args.max_duration) if args.max_duration else None
        site = live_record.detect_live_site(args.url)
        parsed = urllib.parse.urlsplit(args.url)
        if parsed.scheme not in {"http", "https"}:
            raise ValueError("Live recording requires an HTTP or HTTPS URL.")
        out_dir = args.folder.expanduser().resolve() if args.folder else Path.cwd().resolve()
        out_dir.mkdir(parents=True, exist_ok=True)
        stem = naming.sanitize_path_component(site or parsed.hostname or "live")
        out_path = naming.allocate_unique_path(out_dir, f"{stem}_live.mp4")
        ffmpeg_bin = cli_mod.find_tool("ffmpeg") if cli_mod is not None else None
        recorder = live_record.LiveRecorder(
            args.url,
            out_path,
            max_duration_seconds=max_dur_s,
            ffmpeg_bin=ffmpeg_bin,
        )
        recorder.start()
        result = recorder.wait()
        record_download_best_effort(
            args.url,
            local_paths=[result.output_path],
            cover=capture_library_cover([result.output_path], [{"duration": result.duration_seconds}], lambda _: ffmpeg_bin),
            site=site or (parsed.hostname or "live"),
            media_type="video",
            title=result.output_path.stem,
            duration_seconds=result.duration_seconds,
            filesize_bytes=result.bytes_written,
        )
        payload = {
            "schema_version": agent_output.SCHEMA_VERSION,
            "ok": True,
            "command": "record",
            "site": site or parsed.hostname,
            "url": args.url,
            "output_path": str(result.output_path),
            "duration_seconds": result.duration_seconds,
            "bytes_written": result.bytes_written,
            "stopped_reason": result.stopped_reason,
        }
        if args.json:
            agent_output.emit(payload)
        else:
            status("Recorded", f"{result.output_path} ({result.bytes_written} bytes)")
        return 0
    except (OSError, ValueError, RuntimeError, live_record.LiveRecordError) as error:
        return _emit_or_error("record", args, error)


def _extract_bilibili_oid(url: str) -> str | None:
    parsed = urllib.parse.urlsplit(url)
    host = (parsed.hostname or "").lower()
    if host not in {"bilibili.com", "www.bilibili.com", "m.bilibili.com"}:
        return None
    av_match = re.search(r"/video/av(\d+)", parsed.path, re.I)
    if av_match:
        return av_match.group(1)
    bv_match = re.search(r"/video/(BV[A-Za-z0-9]+)", parsed.path)
    if bv_match:
        bvid = bv_match.group(1)
        req = urllib.request.Request(
            f"https://api.bilibili.com/x/web-interface/view?bvid={urllib.parse.quote(bvid)}",
            headers={"User-Agent": "Mozilla/5.0"},
        )
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        aid = (data.get("data") or {}).get("aid")
        if aid is not None:
            return str(aid)
    return None


def _fetch_comments_for_url(
    url: str,
    *,
    sort: str = "hot",
    limit: int = 100,
    include_replies: bool = True,
) -> comments.CommentArchive:
    parsed = urllib.parse.urlsplit(url)
    host = (parsed.hostname or "").lower()
    if host in {"youtube.com", "www.youtube.com", "m.youtube.com", "youtu.be"}:
        api_key = os.environ.get("YOUTUBE_API_KEY") or os.environ.get("LINKGET_YOUTUBE_API_KEY")
        return comments.fetch_youtube_comments(
            url,
            limit=limit,
            include_replies=include_replies,
            api_key=api_key,
        )
    if host in {"bilibili.com", "www.bilibili.com", "m.bilibili.com"}:
        oid = _extract_bilibili_oid(url)
        if not oid:
            raise ValueError("Could not determine Bilibili video OID from URL.")
        return comments.fetch_bilibili_comments(
            oid,
            sort=sort,
            limit=limit,
            include_replies=include_replies,
            source_url=url,
        )
    raise ValueError("Comments fetching supports Bilibili and YouTube video URLs.")


def cmd_comments(argv: list[str], cli_mod) -> int:
    parser = argparse.ArgumentParser(
        prog="linkget comments",
        description="Fetch and export Bilibili or YouTube video comments (HTML, XLSX, CSV, Markdown).",
    )
    parser.add_argument("url", help="Bilibili or YouTube video URL")
    parser.add_argument("--sort", choices=["hot", "time"], default="hot", help="Sort order (default: hot)")
    parser.add_argument("--limit", type=int, default=100, help="Maximum top-level comments to fetch (1-1000)")
    parser.add_argument("--replies", action=argparse.BooleanOptionalAction, default=True, help="Include comment replies")
    parser.add_argument("--format", dest="formats", metavar="FORMATS", help="Comma-separated export formats: html,xlsx,csv,md")
    parser.add_argument("--folder", type=Path, help="Output folder for exported files")
    parser.add_argument("--json", action="store_true", help="Print structured JSON output on stdout")
    parser.add_argument("--non-interactive", action="store_true", help="Never prompt or animate spinners")
    args = parser.parse_args(argv)
    _setup_modes(args)
    try:
        if args.limit < 1 or args.limit > 1000:
            raise ValueError("--limit must be between 1 and 1000.")
        fmt_list: list[str] = []
        if args.formats:
            for token in args.formats.split(","):
                cleaned = token.strip().lower()
                if not cleaned:
                    continue
                if cleaned not in {"html", "xlsx", "csv", "md"}:
                    raise ValueError(f"Unsupported comment export format: {cleaned!r} (expected html, xlsx, csv, md).")
                if cleaned not in fmt_list:
                    fmt_list.append(cleaned)
        archive = _fetch_comments_for_url(
            args.url,
            sort=args.sort,
            limit=args.limit,
            include_replies=bool(args.replies),
        )
        exported_files: list[str] = []
        if fmt_list:
            out_dir = args.folder.expanduser().resolve() if args.folder else Path.cwd().resolve()
            out_dir.mkdir(parents=True, exist_ok=True)
            stem = naming.sanitize_path_component(archive.title or f"{archive.site}_comments")
            exporters = {
                "html": (".html", comments.export_comments_html),
                "xlsx": (".xlsx", comments.export_comments_xlsx),
                "csv": (".csv", comments.export_comments_csv),
                "md": (".md", comments.export_comments_markdown),
            }
            for fmt in fmt_list:
                ext, fn = exporters[fmt]
                target = naming.allocate_unique_path(out_dir, f"{stem}{ext}")
                written = fn(archive, target)
                exported_files.append(str(written))
        payload = {
            "schema_version": agent_output.SCHEMA_VERSION,
            "ok": True,
            "command": "comments",
            "site": archive.site,
            "source_url": archive.source_url,
            "title": archive.title,
            "fetched_count": len(archive.comments),
            "truncated": archive.truncated,
            "note": archive.note,
            "exported_files": exported_files,
            "comments": [_comment_to_dict(item) for item in archive.comments],
        }
        if args.json:
            agent_output.emit(payload)
        else:
            status("Comments", f"{len(archive.comments)} fetched ({archive.site})")
            for path_str in exported_files:
                status("Exported", path_str)
        return 0
    except (OSError, ValueError, RuntimeError, comments.CommentError) as error:
        return _emit_or_error("comments", args, error)


def cmd_qr(argv: list[str], cli_mod) -> int:
    parser = argparse.ArgumentParser(
        prog="linkget qr",
        description="Decode QR codes from an image file or the macOS clipboard using Apple Vision.",
    )
    parser.add_argument("image", nargs="?", type=Path, help="Local image file path containing a QR code")
    parser.add_argument("--clipboard", action="store_true", help="Scan QR code from the macOS clipboard")
    parser.add_argument("--download", action="store_true", help="Download detected supported links immediately")
    parser.add_argument("--folder", type=Path, help="Destination folder when --download is set")
    parser.add_argument("--json", action="store_true", help="Print structured JSON output on stdout")
    parser.add_argument("--non-interactive", action="store_true", help="Never prompt or animate spinners")
    args = parser.parse_args(argv)
    _setup_modes(args)
    if bool(args.image) == bool(args.clipboard):
        parser.error("Provide either an IMAGE path or --clipboard (not both).")
    try:
        if args.clipboard:
            payloads = qr_vision.scan_qr_clipboard()
            source = "clipboard"
        else:
            img_path = args.image.expanduser()
            if img_path.is_symlink():
                raise ValueError("Symbolic links are not permitted for QR image paths.")
            payloads = qr_vision.scan_qr_image(img_path.resolve())
            source = "image"
        summary = qr_vision.summarize_qr_scan(payloads)
        supported = qr_vision.extract_supported_links(payloads)
        download_exit = None
        download_result = None
        if args.download and supported:
            urls = [item.url for item in supported if item.url]
            if urls:
                dl_argv = (["batch", *urls] if len(urls) > 1 else [urls[0]])
                if args.folder is not None:
                    dl_argv.extend(["--folder", str(args.folder)])
                if args.non_interactive or args.json:
                    dl_argv.append("--non-interactive")
                download_exit, download_result = _run_nested_cli(cli_mod, dl_argv, capture_json=bool(args.json))
        payload = {
            "schema_version": agent_output.SCHEMA_VERSION,
            "ok": download_exit in (None, 0),
            "command": "qr",
            "source": source,
            **summary,
        }
        if download_exit is not None:
            payload["download_exit_code"] = download_exit
        if download_result is not None:
            payload["download_result"] = download_result
        if args.json:
            agent_output.emit(payload)
        else:
            status("QR codes", f"{summary['total']} decoded · {len(supported)} supported links")
            for item in payloads:
                detail = item.url or item.raw
                if not item.supported:
                    status("Skipped", f"{item.kind} · {item.message or 'unsupported'}", "33")
                else:
                    status(item.kind, detail)
        return 0 if payload["ok"] else 1
    except (OSError, ValueError, RuntimeError) as error:
        return _emit_or_error("qr", args, error)


def cmd_history(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="linkget history",
        description="List parsed and downloaded media items recorded in the local SQLite library.",
    )
    parser.add_argument("--site", help="Filter by site name")
    parser.add_argument("--folder-name", "--folder", dest="folder_name", help="Filter by custom folder name")
    parser.add_argument("--status", help="Filter by status (e.g. completed, parsed)")
    parser.add_argument("--limit", type=int, default=50, help="Maximum items to return (1-500)")
    parser.add_argument("--json", action="store_true", help="Print structured JSON output on stdout")
    parser.add_argument("--non-interactive", action="store_true", help="Never prompt or animate spinners")
    args = parser.parse_args(argv)
    _setup_modes(args)
    try:
        if args.limit < 1 or args.limit > 500:
            raise ValueError("--limit must be between 1 and 500.")
        db = open_library_db()
        try:
            items = db.search("", folder=args.folder_name, site=args.site, status=args.status, limit=args.limit)
        finally:
            db.close()
        payload = {
            "schema_version": agent_output.SCHEMA_VERSION,
            "ok": True,
            "command": "history",
            "count": len(items),
            "items": [item.to_dict() for item in items],
        }
        if args.json:
            agent_output.emit(payload)
        else:
            status("History", f"{len(items)} items")
            for item in items:
                status(f"#{item.id}", f"[{item.site or 'web'}] {item.effective_title} ({item.status})")
        return 0
    except (OSError, ValueError, RuntimeError) as error:
        return _emit_or_error("history", args, error)


def cmd_search(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="linkget search",
        description="Full-text FTS5 search across the local media library.",
    )
    parser.add_argument("query", help="Search query text")
    parser.add_argument("--site", help="Filter by site name")
    parser.add_argument("--folder-name", "--folder", dest="folder_name", help="Filter by custom folder name")
    parser.add_argument("--status", help="Filter by status")
    parser.add_argument("--limit", type=int, default=50, help="Maximum items to return (1-500)")
    parser.add_argument("--json", action="store_true", help="Print structured JSON output on stdout")
    parser.add_argument("--non-interactive", action="store_true", help="Never prompt or animate spinners")
    args = parser.parse_args(argv)
    _setup_modes(args)
    try:
        if args.limit < 1 or args.limit > 500:
            raise ValueError("--limit must be between 1 and 500.")
        db = open_library_db()
        try:
            items = db.search(args.query, folder=args.folder_name, site=args.site, status=args.status, limit=args.limit)
        finally:
            db.close()
        payload = {
            "schema_version": agent_output.SCHEMA_VERSION,
            "ok": True,
            "command": "search",
            "query": args.query,
            "count": len(items),
            "items": [item.to_dict() for item in items],
        }
        if args.json:
            agent_output.emit(payload)
        else:
            status("Search", f"{len(items)} matches for {args.query!r}")
            for item in items:
                status(f"#{item.id}", f"[{item.site or 'web'}] {item.effective_title}")
        return 0
    except (OSError, ValueError, RuntimeError) as error:
        return _emit_or_error("search", args, error)


def cmd_folders(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="linkget folders",
        description="Manage custom library folders (list, create, rename, delete, move).",
    )
    parser.add_argument("action", nargs="?", default="list", choices=["list", "create", "rename", "delete", "move"])
    parser.add_argument("args", nargs="*", help="Action arguments")
    parser.add_argument("--json", action="store_true", help="Print structured JSON output on stdout")
    parser.add_argument("--non-interactive", action="store_true", help="Never prompt or animate spinners")
    parsed = parser.parse_args(argv)
    _setup_modes(parsed)
    try:
        db = open_library_db()
        try:
            payload: dict = {
                "schema_version": agent_output.SCHEMA_VERSION,
                "ok": True,
                "command": "folders",
                "action": parsed.action,
            }
            if parsed.action == "list":
                if parsed.args:
                    raise ValueError("linkget folders list takes no extra arguments.")
                folders = db.list_folders()
                payload["folders"] = [f.to_dict() for f in folders]
            elif parsed.action == "create":
                if len(parsed.args) != 1:
                    raise ValueError("Use linkget folders create NAME.")
                rec = db.create_folder(parsed.args[0])
                payload["folder"] = rec.to_dict()
            elif parsed.action == "rename":
                if len(parsed.args) != 2:
                    raise ValueError("Use linkget folders rename OLD_NAME NEW_NAME.")
                rec = db.rename_folder(parsed.args[0], parsed.args[1])
                payload["folder"] = rec.to_dict()
            elif parsed.action == "delete":
                if len(parsed.args) != 1:
                    raise ValueError("Use linkget folders delete NAME.")
                payload["deleted"] = db.delete_folder(parsed.args[0])
                payload["name"] = parsed.args[0]
            elif parsed.action == "move":
                if len(parsed.args) not in {1, 2}:
                    raise ValueError("Use linkget folders move ITEM_ID [FOLDER_NAME].")
                item_id = int(parsed.args[0])
                target_folder = parsed.args[1] if len(parsed.args) == 2 else None
                item = db.move_item_to_folder(item_id, target_folder)
                payload["item"] = item.to_dict()
        finally:
            db.close()
        if parsed.json:
            agent_output.emit(payload)
        else:
            if parsed.action == "list":
                for row in payload["folders"]:
                    status("Folder", f"{row['name']} ({row['item_count']} items)")
            else:
                status("Folders", f"{parsed.action} complete")
        return 0
    except (OSError, ValueError, RuntimeError, KeyError) as error:
        return _emit_or_error("folders", parsed, error)


def cmd_info(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="linkget info",
        description="Show detailed metadata for one recorded library item (optionally rename display title).",
    )
    parser.add_argument("item_id", type=int, help="Numeric library item ID")
    parser.add_argument("--rename", metavar="TITLE", help="Set display title (empty string restores original title)")
    parser.add_argument("--json", action="store_true", help="Print structured JSON output on stdout")
    parser.add_argument("--non-interactive", action="store_true", help="Never prompt or animate spinners")
    args = parser.parse_args(argv)
    _setup_modes(args)
    try:
        db = open_library_db()
        try:
            if args.rename is not None:
                db.rename_item(args.item_id, args.rename)
            detail = db.get_item_detail(args.item_id)
        finally:
            db.close()
        if detail is None:
            raise ValueError(f"Library item #{args.item_id} was not found.")
        payload = {
            "schema_version": agent_output.SCHEMA_VERSION,
            "ok": True,
            "command": "info",
            "item": detail,
        }
        if args.json:
            agent_output.emit(payload)
        else:
            status("Item", f"#{detail['id']} · {detail.get('effective_title') or detail.get('title')}")
            status("Site", str(detail.get("site") or "unknown"))
            status("Status", str(detail.get("status") or "unknown"))
        return 0
    except (OSError, ValueError, RuntimeError, KeyError) as error:
        return _emit_or_error("info", args, error)


def _gdrive_token_path() -> Path:
    return gdrive_state_dir() / "token.json"


def _gdrive_secret_store() -> secure_store.SecretStore:
    return secure_store.SecretStore(secure_store_root())


def _load_stored_gdrive_token(
    *,
    secret_store: secure_store.SecretStore | None = None,
) -> tuple[dict | None, str]:
    """Load Google Drive OAuth token dict from SecretStore first, then legacy token.json."""
    store = secret_store or _gdrive_secret_store()
    try:
        stored = onboarding_guide.load_gdrive_token(secret_store=store)
        if isinstance(stored, dict) and (stored.get("access_token") or stored.get("refresh_token")):
            return stored, "secret_store"
    except (secure_store.SecretStoreError, OSError):
        pass
    token_file = _gdrive_token_path()
    if token_file.is_file() and not token_file.is_symlink():
        try:
            data = json.loads(token_file.read_text(encoding="utf-8"))
            if isinstance(data, dict) and (data.get("access_token") or data.get("refresh_token")):
                return data, "legacy_file"
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            pass
    return None, "none"


def _persist_gdrive_oauth_token(
    token: gdrive_backup.OAuthToken,
    *,
    secret_store: secure_store.SecretStore | None = None,
) -> dict:
    store = secret_store or _gdrive_secret_store()
    return onboarding_guide.save_gdrive_token(
        {
            "access_token": token.access_token,
            "refresh_token": token.refresh_token,
            "token_type": token.token_type,
            "expires_at": token.expires_at,
            "scope": token.scope,
        },
        secret_store=store,
    )


def _open_oauth_browser(url: str) -> bool:
    if sys.platform == "darwin" and not os.environ.get("BROWSER"):
        try:
            proc = subprocess.run(
                ["/usr/bin/open", url],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
                timeout=10,
            )
            if proc.returncode == 0:
                return True
        except (OSError, subprocess.SubprocessError):
            pass
    return bool(webbrowser.open(url))


def _run_gdrive_pkce_oauth(
    cfg: gdrive_backup.OAuthClientConfig,
    *,
    timeout: float = 180.0,
    allow_loopback: bool = False,
    open_browser_fn=None,
    secret_store: secure_store.SecretStore | None = None,
) -> tuple[gdrive_backup.OAuthToken, dict]:
    """Run loopback PKCE OAuth2 flow, exchange code, and save encrypted token in SecretStore."""
    state = secrets.token_urlsafe(24)
    browser_opener = open_browser_fn or _open_oauth_browser
    with gdrive_backup.LoopbackOAuthCallbackServer(state) as callback_server:
        pkce = gdrive_backup.build_pkce_auth_request(
            cfg,
            redirect_uri=callback_server.redirect_uri,
            state=state,
        )
        if not runtime.json_mode():
            status("Google Drive", "Opening browser for Google Drive authorization (drive.file scope)...")
            status("Auth URL", pkce.auth_url)
        browser_opener(pkce.auth_url)
        auth_code = callback_server.wait_for_code(timeout=timeout)
    token = gdrive_backup.exchange_auth_code(
        cfg,
        code=auth_code,
        code_verifier=pkce.code_verifier,
        redirect_uri=pkce.redirect_uri,
        allow_loopback=allow_loopback,
    )
    saved = _persist_gdrive_oauth_token(token, secret_store=secret_store)
    return token, saved


def _resolve_gdrive_access_token(
    *,
    secret_store: secure_store.SecretStore | None = None,
    allow_loopback: bool = False,
) -> str:
    env_token = os.environ.get("LINKGET_GDRIVE_ACCESS_TOKEN")
    if env_token and env_token.strip():
        return env_token.strip()

    store = secret_store or _gdrive_secret_store()
    data, source = _load_stored_gdrive_token(secret_store=store)
    if data is None:
        raise ValueError(
            "Google Drive is not authenticated. Run `linkget cloud setup /path/to/client_secret.json` "
            "or `linkget cloud login`, or supply LINKGET_GDRIVE_ACCESS_TOKEN."
        )

    access_token = str(data.get("access_token") or "").strip()
    refresh_token = str(data.get("refresh_token") or "").strip() or None
    expires_raw = data.get("expires_at")
    expires_at = (
        float(expires_raw)
        if isinstance(expires_raw, (int, float)) and not isinstance(expires_raw, bool)
        else None
    )
    token_obj = gdrive_backup.OAuthToken(
        access_token=access_token,
        refresh_token=refresh_token,
        token_type=str(data.get("token_type") or "Bearer"),
        expires_at=expires_at,
        scope=str(data.get("scope") or gdrive_backup.GDRIVE_SCOPE),
    )

    if access_token and not token_obj.is_expired():
        return access_token

    if not refresh_token:
        raise gdrive_backup.GDriveAuthError(
            "Google Drive access token has expired and no refresh_token is stored. "
            "Run `linkget cloud login` to re-authorize."
        )

    client_path_raw = accounts.preferences().get("gdrive_client_secret")
    if not client_path_raw or not Path(str(client_path_raw)).is_file():
        raise gdrive_backup.GDriveAuthError(
            "Google Drive access token expired and client_secret.json is not configured. "
            "Run `linkget cloud setup /path/to/client_secret.json`."
        )
    cfg = gdrive_backup.load_oauth_client_config(
        Path(str(client_path_raw)),
        allow_loopback=allow_loopback,
    )
    refreshed = gdrive_backup.refresh_access_token(
        cfg,
        refresh_token,
        allow_loopback=allow_loopback,
    )
    _persist_gdrive_oauth_token(refreshed, secret_store=store)
    if source == "legacy_file":
        try:
            gdrive_backup._atomic_write_json(
                _gdrive_token_path(),
                {
                    "access_token": refreshed.access_token,
                    "refresh_token": refreshed.refresh_token,
                    "token_type": refreshed.token_type,
                    "expires_at": refreshed.expires_at,
                    "scope": refreshed.scope,
                },
            )
        except OSError:
            pass
    return refreshed.access_token


def upload_files_to_gdrive(
    local_paths: list[Path],
    *,
    site: str = "other",
    category: str = "Media",
    trash_after_upload: bool = False,
) -> list[dict]:
    token = _resolve_gdrive_access_token()
    uploader = gdrive_backup.GoogleDriveUploader(
        access_token=token,
        state_dir=gdrive_state_dir(),
    )
    results = []
    for path in local_paths:
        res = uploader.upload_file(
            Path(path),
            category=category,
            site_or_provider=site or "other",
            trash_local_after_upload=trash_after_upload,
        )
        results.append({
            "file_id": res.file_id,
            "folder_id": res.folder_id,
            "remote_path": res.remote_path,
            "status": res.status,
            "bytes_uploaded": res.bytes_uploaded,
            "total_bytes": res.total_bytes,
            "trashed_local_path": str(res.trashed_local_path) if res.trashed_local_path else None,
        })
    return results


def _has_gdrive_token_fast() -> bool:
    if (os.environ.get("LINKGET_GDRIVE_ACCESS_TOKEN") or "").strip():
        return True
    try:
        store = _gdrive_secret_store()
        if onboarding_guide.GDRIVE_TOKEN_SECRET_NAME in set(store.list_secrets()):
            return accounts.rejected_state(store.root_dir / f"{onboarding_guide.GDRIVE_TOKEN_SECRET_NAME}.lgk") is None
    except Exception:
        pass
    path = _gdrive_token_path()
    return path.is_file() and accounts.rejected_state(path) is None


def cmd_cloud(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="linkget cloud",
        description="Configure, sign in, or upload backups to Google Drive using minimal drive.file OAuth2 PKCE scope.",
    )
    parser.add_argument("action", nargs="?", default="status", choices=["setup", "login", "status", "upload"])
    parser.add_argument("target", nargs="?", type=Path, help="Local file path (upload) or client_secret.json path (setup/login)")
    parser.add_argument("--client-secret", type=Path, help="Path to Google Desktop OAuth client_secret.json (setup/login)")
    parser.add_argument("--no-browser", action="store_true", help="Return authorization URL without launching browser or waiting for loopback callback")
    parser.add_argument("--timeout", type=float, default=180.0, help="Seconds to wait for OAuth browser callback (default: 180)")
    parser.add_argument("--category", default="Media", help="Remote folder category under LinkGet/ (upload)")
    parser.add_argument("--site", default="other", help="Remote site/provider subfolder name (upload)")
    parser.add_argument("--trash-after-upload", action="store_true", help="Move local file to Trash after confirmed upload")
    parser.add_argument("--json", action="store_true", help="Print structured JSON output on stdout")
    parser.add_argument("--non-interactive", action="store_true", help="Never prompt or launch browser")
    args = parser.parse_args(argv)
    _setup_modes(args)
    try:
        prefs = accounts.preferences()
        if args.action in {"setup", "login"}:
            if args.client_secret is not None and args.target is not None:
                if args.client_secret.expanduser().resolve() != args.target.expanduser().resolve():
                    raise ValueError("Provide client_secret.json either positionally or via --client-secret, not both.")
            chosen_client = args.client_secret or args.target
            if chosen_client is None and args.action == "login":
                saved_path = prefs.get("gdrive_client_secret")
                if saved_path:
                    chosen_client = Path(str(saved_path))
            if chosen_client is None:
                if args.action == "login":
                    raise ValueError(
                        "Google Drive is not configured yet. Run `linkget cloud setup /path/to/client_secret.json` first."
                    )
                raise ValueError("Use linkget cloud setup /path/to/client_secret.json (or --client-secret PATH).")

            client_path = chosen_client.expanduser().resolve()
            cfg = gdrive_backup.load_oauth_client_config(client_path)
            accounts.set_preferences(gdrive_client_secret=str(client_path))

            run_oauth = (
                not bool(args.non_interactive)
                and not bool(args.no_browser)
                and (args.action == "login" or not bool(args.json))
            )
            if run_oauth:
                token, saved = _run_gdrive_pkce_oauth(cfg, timeout=max(1.0, float(args.timeout)))
                payload = {
                    "schema_version": agent_output.SCHEMA_VERSION,
                    "ok": True,
                    "command": "cloud",
                    "action": args.action,
                    "configured": True,
                    "authenticated": True,
                    "scope": token.scope,
                    "client_secret_path": str(client_path),
                    "secret_name": saved["secret_name"],
                    "has_refresh_token": bool(token.refresh_token),
                    "expires_at": token.expires_at,
                }
            else:
                pkce = gdrive_backup.build_pkce_auth_request(cfg)
                payload = {
                    "schema_version": agent_output.SCHEMA_VERSION,
                    "ok": True,
                    "command": "cloud",
                    "action": args.action,
                    "configured": True,
                    "authenticated": _has_gdrive_token_fast(),
                    "scope": gdrive_backup.GDRIVE_SCOPE,
                    "client_secret_path": str(client_path),
                    "authorization_url": pkce.auth_url,
                }
        elif args.action == "status":
            client_path = prefs.get("gdrive_client_secret")
            token_present = _has_gdrive_token_fast()
            payload = {
                "schema_version": agent_output.SCHEMA_VERSION,
                "ok": True,
                "command": "cloud",
                "action": "status",
                "configured": bool(client_path),
                "authenticated": token_present,
                "scope": gdrive_backup.GDRIVE_SCOPE,
                "client_secret_path": client_path,
            }
        else:
            if args.target is None:
                raise ValueError("Use linkget cloud upload FILE [--category Media] [--site other].")
            target_path = args.target.expanduser().resolve()
            uploaded = upload_files_to_gdrive(
                [target_path],
                site=args.site,
                category=args.category,
                trash_after_upload=bool(args.trash_after_upload),
            )
            payload = {
                "schema_version": agent_output.SCHEMA_VERSION,
                "ok": True,
                "command": "cloud",
                "action": "upload",
                "uploads": uploaded,
            }
        if args.json:
            agent_output.emit(payload)
        else:
            if args.action in {"setup", "login"} and payload.get("authenticated"):
                status("Connected", f"Google Drive authorized & encrypted ({onboarding_guide.GDRIVE_TOKEN_SECRET_NAME})", "32")
            else:
                status("Cloud", f"Google Drive ({args.action}) · scope={gdrive_backup.GDRIVE_SCOPE}")
        return 0
    except (OSError, ValueError, RuntimeError, gdrive_backup.GDriveError, secure_store.SecretStoreError) as error:
        return _emit_or_error("cloud", args, error)


def cmd_tui(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="linkget tui",
        description="Launch the interactive dark terminal UI (refuses non-interactive/non-TTY environments).",
    )
    parser.add_argument("--non-interactive", action="store_true", help="Refuse interactive launch")
    parser.add_argument("--json", action="store_true", help="Emit JSON error when non-interactive")
    args = parser.parse_args(argv)
    _setup_modes(args)
    non_interactive = bool(args.non_interactive or args.json)
    try:
        tui.run_tui(non_interactive=non_interactive)
        return 0
    except tui.TuiNonInteractiveError as error:
        return _emit_or_error("tui", args, error, exit_code=2)
    except (OSError, ValueError, RuntimeError) as error:
        return _emit_or_error("tui", args, error, exit_code=1)


def cmd_help_search(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="linkget help",
        description="Search built-in LinkGet commands and troubleshooting topics.",
    )
    parser.add_argument("--search", required=True, metavar="QUERY", help="Search query string")
    parser.add_argument("--json", action="store_true", help="Print structured JSON output on stdout")
    parser.add_argument("--non-interactive", action="store_true", help="Never prompt or animate spinners")
    args = parser.parse_args(argv)
    _setup_modes(args)
    topics = tui.search_help_topics(args.search)
    if args.json:
        agent_output.emit({
            "schema_version": agent_output.SCHEMA_VERSION,
            "ok": True,
            "command": "help",
            "query": args.search,
            "count": len(topics),
            "topics": [topic.to_dict() for topic in topics],
        })
    else:
        print(tui.format_help_results(topics, as_json=False))
    return 0


def _emit_ndjson(payload: dict) -> None:
    print(json.dumps(payload, ensure_ascii=False, separators=(",", ":")))
    sys.stdout.flush()


def _auth_secret_store() -> secure_store.SecretStore:
    return secure_store.SecretStore(secure_store_root())


def _save_bilibili_qr_result(result: bilibili_auth.BiliAuthResult) -> str:
    """Persist confirmed Bilibili QR cookies/tokens encrypted at rest in SecretStore."""
    store = _auth_secret_store()
    secret_name = "bilibili.com"
    if result.cookies:
        expiry = int(result.expires_at) if result.expires_at else 0
        lines = ["# Netscape HTTP Cookie File"]
        for name, value in sorted(result.cookies.items()):
            clean_name = str(name).replace("\t", "").replace("\r", "").replace("\n", "").strip()
            clean_val = str(value).replace("\t", "").replace("\r", "").replace("\n", "").strip()
            if clean_name and clean_val:
                lines.append(f".bilibili.com\tTRUE\t/\tTRUE\t{expiry}\t{clean_name}\t{clean_val}")
        payload_bytes = ("\n".join(lines) + "\n").encode("utf-8")
    else:
        payload_bytes = json.dumps(
            {
                "access_token": result.access_token,
                "refresh_token": result.refresh_token,
                "mid": result.mid,
                "uname": result.uname,
                "vip_label": result.vip_label,
                "expires_at": result.expires_at,
            },
            separators=(",", ":"),
        ).encode("utf-8")
    store.save_secret(secret_name, payload_bytes)
    try:
        prefs = accounts.preferences()
        blocked = prefs.get("blocked", [])
        if isinstance(blocked, list) and secret_name in blocked:
            accounts.set_preferences(blocked=[item for item in blocked if item != secret_name])
    except (OSError, ValueError):
        pass
    return secret_name


def run_auth_extras(args, sites: list[str]) -> int:
    """Handle `linkget auth --qr`, `--browser-login`, and `--encrypt-sessions`."""
    if getattr(args, "encrypt_sessions", False):
        store = _auth_secret_store()
        migrated = []
        sessions_dir = accounts.directory()
        if sessions_dir.is_dir():
            for txt in sorted(sessions_dir.glob("*.txt")):
                if txt.is_symlink() or not txt.is_file():
                    continue
                store.migrate_plaintext_cookie_file(txt, txt.stem)
                migrated.append(txt.stem)
        payload = {
            "schema_version": agent_output.SCHEMA_VERSION,
            "ok": True,
            "command": "auth",
            "action": "encrypt_sessions",
            "migrated": migrated,
            "count": len(migrated),
        }
        if getattr(args, "json", False):
            agent_output.emit(payload)
        else:
            status("Encrypted", f"{len(migrated)} session file(s) migrated to encrypted store")
        return 0

    if getattr(args, "qr", False):
        if sites and sites != ["bilibili"]:
            raise ValueError("--qr currently supports Bilibili only (`linkget auth bilibili --qr`).")
        mode = getattr(args, "qr_mode", None) or "tv"
        no_poll = bool(getattr(args, "no_poll", False))
        poll_id = getattr(args, "poll", None)
        qr_stream = bool(getattr(args, "qr_stream", False))
        if no_poll and poll_id is not None:
            raise ValueError("Do not combine --no-poll with --poll.")
        if qr_stream and (no_poll or poll_id is not None):
            raise ValueError("Do not combine --qr-stream with --no-poll or --poll.")

        if qr_stream:
            try:
                session = bilibili_auth.request_bilibili_qr(mode=mode)
                expires_in = (
                    max(1, int(round(session.expires_at - time.time())))
                    if session.expires_at is not None
                    else 180
                )
                _emit_ndjson({
                    "event": "qr",
                    "provider": "bilibili",
                    "status": "waiting",
                    "qr_url": session.qr_url,
                    "qr_is_image": False,
                    "session_id": session.auth_code,
                    "expires_in": expires_in,
                })
                deadline = time.monotonic() + max(1.0, float(expires_in))
                poll_interval = 2.0
                last_emitted = "waiting"

                while time.monotonic() < deadline:
                    runtime.check_batch_cancelled()
                    state = bilibili_auth.poll_bilibili_qr(session)
                    if state.status == "scanned":
                        if last_emitted != "scanned":
                            _emit_ndjson({
                                "event": "status",
                                "provider": "bilibili",
                                "status": "scanned",
                            })
                            last_emitted = "scanned"
                    elif state.status == "confirmed" and state.result is not None:
                        secret_name = _save_bilibili_qr_result(state.result)
                        account_label = state.result.uname or (
                            f"UID {state.result.mid}" if state.result.mid else ""
                        )
                        _emit_ndjson({
                            "event": "status",
                            "provider": "bilibili",
                            "status": "confirmed",
                            "ok": True,
                            "account_label": account_label,
                            "authenticated": True,
                            "stored_secret": secret_name,
                            "mid": state.result.mid,
                            "uname": state.result.uname,
                            "vip_label": state.result.vip_label,
                            "cookie_count": len(state.result.cookies),
                        })
                        return 0
                    elif state.status == "expired":
                        _emit_ndjson({
                            "event": "status",
                            "provider": "bilibili",
                            "status": "expired",
                            "ok": False,
                        })
                        return 1
                    sleep_for = min(poll_interval, max(0.0, deadline - time.monotonic()))
                    if sleep_for > 0:
                        time.sleep(sleep_for)

                _emit_ndjson({
                    "event": "status",
                    "provider": "bilibili",
                    "status": "expired",
                    "ok": False,
                })
                return 1
            except (
                OSError,
                ValueError,
                RuntimeError,
                bilibili_auth.BiliAuthError,
                secure_store.SecretStoreError,
            ) as error:
                _emit_ndjson({
                    "event": "error",
                    "provider": "bilibili",
                    "status": "failed",
                    "ok": False,
                    "error": bilibili_auth.redact_auth_secrets(str(error)),
                })
                return 1

        if no_poll:
            session = bilibili_auth.request_bilibili_qr(mode=mode)
            expires_in = (
                max(1, int(round(session.expires_at - time.time())))
                if session.expires_at is not None
                else 180
            )
            qr_ascii = bilibili_auth.render_qr_ascii(session.qr_url)
            payload = {
                "schema_version": agent_output.SCHEMA_VERSION,
                "ok": True,
                "command": "auth",
                "action": "qr",
                "site": "bilibili",
                "provider": "bilibili",
                "mode": mode,
                "status": "waiting",
                "qr_url": session.qr_url,
                "session_id": session.auth_code,
                "expires_in": expires_in,
                "qr_ascii": qr_ascii,
            }
            if getattr(args, "json", False):
                agent_output.emit(payload)
            else:
                print(qr_ascii)
                status("QR Login", "Scan with the Bilibili app to sign in")
            return 0

        if poll_id is not None:
            session_id = str(poll_id).strip()
            if not session_id:
                raise ValueError("--poll requires a non-empty Bilibili QR session ID.")
            session = bilibili_auth.QrSession(auth_code=session_id, qr_url="", mode=mode)
            state = bilibili_auth.poll_bilibili_qr(session)
            payload = {
                "schema_version": agent_output.SCHEMA_VERSION,
                "ok": True,
                "command": "auth",
                "action": "qr",
                "site": "bilibili",
                "provider": "bilibili",
                "mode": mode,
                "status": state.status,
                "session_id": session_id,
                "message": state.message,
            }
            if state.status == "confirmed" and state.result is not None:
                secret_name = _save_bilibili_qr_result(state.result)
                payload.update({
                    "authenticated": True,
                    "stored_secret": secret_name,
                    "mid": state.result.mid,
                    "uname": state.result.uname,
                    "vip_label": state.result.vip_label,
                    "cookie_count": len(state.result.cookies),
                })
            if getattr(args, "json", False):
                agent_output.emit(payload)
            else:
                if state.status == "confirmed" and state.result is not None:
                    status("Connected", f"Bilibili QR login succeeded ({state.result.uname or state.result.mid})", "32")
                elif state.status == "expired":
                    status("QR Login", f"Bilibili QR expired ({state.message or 'expired'})", "33")
                else:
                    status("QR Login", f"Bilibili ({state.status}) · {state.message or 'pending'}", "36")
            return 0

        def _show_qr(session, ascii_art):
            if not getattr(args, "json", False):
                print(ascii_art)
                status("QR Login", "Scan with the Bilibili app to sign in")
        result = bilibili_auth.login_bilibili_qr(mode=mode, on_qr=_show_qr)
        _save_bilibili_qr_result(result)
        payload = {
            "schema_version": agent_output.SCHEMA_VERSION,
            "ok": True,
            "command": "auth",
            "action": "qr",
            "site": "bilibili",
            "mode": mode,
            "authenticated": True,
            "mid": result.mid,
            "uname": result.uname,
            "vip_label": result.vip_label,
            "cookie_count": len(result.cookies),
        }
        if getattr(args, "json", False):
            agent_output.emit(payload)
        else:
            status("Connected", f"Bilibili QR login succeeded ({result.uname or result.mid})")
        return 0

    if getattr(args, "browser_login", False):
        site_key = sites[0] if sites else "bilibili"
        if site_key in {"weixin", "wechat"}:
            browser_name = args.browser if args.browser not in {"auto", "none"} else "auto"
            login_res = onboarding_guide.login_weixin_yuanbao_browser(
                browser=browser_name,
                on_status=(None if getattr(args, "json", False) else (lambda msg: status("Weixin", msg))),
            )
            payload = {
                "schema_version": agent_output.SCHEMA_VERSION,
                "ok": login_res.ok,
                "command": "auth",
                "action": "browser_login",
                "site": "weixin",
                "domain": "yuanbao.tencent.com",
                **login_res.to_dict(),
            }
            if getattr(args, "json", False):
                agent_output.emit(payload)
            else:
                status(
                    "Connected" if login_res.ok else "Weixin",
                    login_res.message,
                    "32" if login_res.ok else "33",
                )
            return 0 if login_res.ok else 1
        if site_key not in accounts.SITES:
            raise ValueError(f"Unsupported site for --browser-login: {site_key}")
        domain = accounts.SITES[site_key]
        browser_name = args.browser if args.browser not in {"auto", "none"} else "auto"
        if not getattr(args, "json", False):
            status("Browser login", f"Sign in to {site_key}. The window closes on its own once {site_key} confirms the account.")
        browser_used, cookies_found, account_state = _browser_site_login(domain, browser_name)
        saved_ok = account_state == "valid"
        payload = {
            "schema_version": agent_output.SCHEMA_VERSION,
            "ok": saved_ok,
            "command": "auth",
            "action": "browser_login",
            "site": site_key,
            "domain": domain,
            "browser": browser_used,
            "cookies_captured": len(cookies_found),
            "saved": saved_ok,
            "account_state": account_state,
        }
        if getattr(args, "json", False):
            agent_output.emit(payload)
        elif saved_ok:
            status("Connected", f"{site_key} ({browser_used})", "32")
        else:
            reason = "could not confirm the sign-in" if account_state == "unverified" else "sign-in not completed"
            status("Browser login", f"{site_key} · {reason}, nothing was saved", "33")
        return 0 if saved_ok else 1

    return 0


def _browser_site_login(domain: str, browser_name: str) -> tuple[str, list, str]:
    """Open a sign-in window and save its cookies only after the site confirms the account."""
    with tempfile.TemporaryDirectory(prefix="linkget-iso-login-") as tmp:
        cookie_file = Path(tmp) / f"{domain}.txt"

        def write(found) -> None:
            cookie_file.write_text(isolated_browser.cookies_to_netscape_txt(found), encoding="utf-8")
            cookie_file.chmod(0o600)

        def login_values(found):
            if not found:
                return []
            write(found)
            jar, _ = accounts.read_session(cookie_file, domain)
            return sorted((cookie.domain, cookie.name, cookie.value) for cookie in accounts.login_cookies(jar, domain))

        def check(found) -> str:
            jar, _ = accounts.read_session(cookie_file, domain)
            return accounts.check_session(jar, domain).state

        session = isolated_browser.launch_login_window(LOGIN_URLS[domain], browser=browser_name)
        try:
            found, state = isolated_browser.wait_for_account(
                session,
                lambda: isolated_browser.read_cookies_from_cdp_port(session.cdp_port, [domain], timeout=2.0),
                login_values,
                check,
                recheck_polls=10,
                page_open=lambda: isolated_browser.has_open_page(session.cdp_port),
            )
        finally:
            session.close()
        if state == "valid":
            write(found)
            if accounts.replace_session(cookie_file, domain).state != "unverified":
                state = "unavailable"
        return session.browser, found, state


def verify_engine_integrity() -> dict:
    root = engine_overrides_root()
    if not root.exists():
        return {
            "ok": True,
            "status": "system_default",
            "overrides_root": str(root),
            "active_packages": {},
            "errors": [],
            "fallback_to_system": False,
        }
    report = engine_update.verify_override_integrity(root)
    return {
        "ok": report.valid,
        "status": "verified" if report.valid else "integrity_failed",
        "overrides_root": str(root),
        "active_packages": dict(report.active_packages),
        "errors": list(report.errors),
        "fallback_to_system": not report.valid,
    }


def enrich_read_result(
    result: dict,
    *,
    url: str | None,
    include_comments: bool = False,
    include_danmaku: bool = False,
) -> dict:
    """Optionally enrich a `linkget read` result with comments and/or danmaku context."""
    if not url or not (include_comments or include_danmaku):
        return result
    extra_sections: list[str] = []
    if include_comments:
        archive = _fetch_comments_for_url(url, sort="hot", limit=50, include_replies=True)
        result["comments"] = {
            "site": archive.site,
            "fetched_count": len(archive.comments),
            "truncated": archive.truncated,
            "items": [_comment_to_dict(c) for c in archive.comments],
        }
        lines = ["## Comments"]
        for item in archive.comments[:30]:
            lines.append(f"- **{item.author}** ({item.likes} likes): {item.text}")
        if len(lines) > 1:
            extra_sections.append("\n".join(lines))
    if include_danmaku:
        parsed_url = urllib.parse.urlsplit(url)
        cid = None
        bv_match = re.search(r"/video/(BV[A-Za-z0-9]+)", parsed_url.path)
        if bv_match and (parsed_url.hostname or "").lower() in {"bilibili.com", "www.bilibili.com", "m.bilibili.com"}:
            req = urllib.request.Request(
                f"https://api.bilibili.com/x/web-interface/view?bvid={urllib.parse.quote(bv_match.group(1))}",
                headers={"User-Agent": "Mozilla/5.0"},
            )
            with urllib.request.urlopen(req, timeout=15) as resp:
                view_data = json.loads(resp.read().decode("utf-8"))
            cid = (view_data.get("data") or {}).get("cid")
        if cid is not None:
            dm_req = urllib.request.Request(
                f"https://comment.bilibili.com/{cid}.xml",
                headers={"User-Agent": "Mozilla/5.0"},
            )
            with urllib.request.urlopen(dm_req, timeout=15) as dm_resp:
                xml_text = dm_resp.read().decode("utf-8", errors="replace")
            items = danmaku.parse_bilibili_xml_danmaku(xml_text)
            formatted = danmaku.format_danmaku_for_read(items)
            result["danmaku"] = formatted
            if formatted.get("markdown"):
                extra_sections.append(formatted["markdown"].strip())
    if extra_sections:
        existing_text = result.get("text") or ""
        result["text"] = "\n\n".join(part for part in (existing_text, *extra_sections) if part)
    return result


AUTH_STATUS_PLATFORMS: tuple[str, ...] = (
    "weixin",
    "bilibili",
    "douyin",
    "xiaohongshu",
    "x",
    "youtube",
    "weibo",
    "instagram",
    "tiktok",
    "pixiv",
    "baidu",
    "quark",
    "pan123",
    "pikpak",
    "mega",
    "telegram",
    "gdrive",
)

_SOCIAL_PLATFORM_META: tuple[tuple[str, str, str, str, str], ...] = (
    ("bilibili", "Bilibili", "bilibili.com", "qr", "linkget auth bilibili --qr"),
    ("douyin", "Douyin", "douyin.com", "browser", "linkget auth douyin"),
    ("xiaohongshu", "Xiaohongshu", "xiaohongshu.com", "browser", "linkget auth xiaohongshu"),
    ("x", "X (Twitter)", "x.com", "browser", "linkget auth x"),
    ("youtube", "YouTube", "youtube.com", "browser", "linkget auth youtube"),
    ("weibo", "Weibo", "weibo.com", "browser", "linkget auth weibo"),
    ("instagram", "Instagram", "instagram.com", "browser", "linkget auth instagram"),
    ("tiktok", "TikTok", "tiktok.com", "browser", "linkget auth tiktok"),
    ("pixiv", "Pixiv", "pixiv.net", "browser", "linkget auth pixiv"),
)

_PAN_PLATFORM_META: tuple[tuple[str, str, str, bool, bool, str], ...] = (
    ("baidu", "Baidu Netdisk", "qr", True, False, "linkget pan login baidu"),
    ("quark", "Quark Drive", "qr", True, False, "linkget pan login quark"),
    ("pan123", "123Pan", "qr", False, True, "linkget pan login pan123"),
    ("pikpak", "PikPak", "oauth", False, True, "linkget pan login pikpak"),
)


def _inspect_pan_secret(store: secure_store.SecretStore, secret_key: str) -> tuple[bool, dict | None]:
    """Read a stored pan_<provider> secret if decryptable by the active key.

    Returns (marked_expired, creds_dict_or_none). Never fails on foreign test keys.
    """
    try:
        raw = store.load_secret(secret_key)
    except (secure_store.SecretStoreError, OSError):
        return False, None
    if not raw:
        return True, {}
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return True, {}
    if not isinstance(data, dict):
        return True, {}
    if data.get("session_expired") is True:
        return True, data
    has_cred = any(
        bool(str(data.get(field) or "").strip())
        for field in ("bduss", "cookie", "access_token", "refresh_token", "session_b64")
    )
    return (not has_cred), data


def _verify_pan_provider_live(prov_id: str, creds: dict) -> tuple[bool, str, bool]:
    """Verify a saved cloud drive session via linkget-pan `pan_account_check`.

    Returns (is_expired, account_label, confirmed). Pure network timeouts return (False, "", False)
    so transient offline states never falsely mark a healthy session expired.
    """
    try:
        if __package__:
            from . import commands_pan, pan_client
        else:
            import commands_pan, pan_client
    except Exception:
        return False, "", False

    binary = commands_pan._find_ready_binary()
    if binary is None:
        return False, "", False
    try:
        with pan_client.PanClient(binary_path=binary, state_dir=commands_pan._pan_state_dir()) as client:
            res = client.pan_account_check(
                prov_id,
                cookie=str(creds.get("cookie") or ""),
                bduss=str(creds.get("bduss") or ""),
                stoken=str(creds.get("stoken") or ""),
                access_token=str(creds.get("access_token") or ""),
                account_id=str(creds.get("account_id") or ""),
                timeout=10.0,
            )
        acct = dict(res.get("account") or {})
        label = str(acct.get("username") or acct.get("nickname") or acct.get("account_id") or "").strip()
        if res.get("authenticated") is False:
            commands_pan._mark_provider_session_expired(prov_id, "session rejected by provider", checked=creds)
            return True, "", False
        return False, label, True
    except pan_client.PanEngineError as exc:
        if commands_pan._is_auth_expired_error(exc):
            commands_pan._mark_provider_session_expired(prov_id, str(exc), checked=creds)
            return True, "", False
        return False, "", False
    except (OSError, RuntimeError, ValueError):
        return False, "", False


def _verify_weixin_live(store: secure_store.SecretStore) -> str:
    """Ask Yuanbao about the cookies a WeChat Channels download would use."""
    cookies = onboarding_guide.weixin_env_cookies()
    try:
        cookies = {**(onboarding_guide.load_weixin_yuanbao_cookies(secret_store=store) or {}), **cookies}
    except (secure_store.SecretStoreError, OSError):
        if "hy_token" not in cookies:
            return "unavailable"
    return onboarding_guide.weixin_channels.check_yuanbao_account(cookies) if cookies else "invalid"


def recheck_weixin_session() -> None:
    """After a rejected download, find out whether the saved session is to blame."""
    store = secure_store.SecretStore(secure_store_root())
    path = store.root_dir / f"{onboarding_guide.WEIXIN_YUANBAO_SECRET_NAME}.lgk"
    if path.is_file():
        _verify_sessions(store, {path: lambda: accounts.Session(_verify_weixin_live(store), "")})


def _verify_gdrive_live(store: secure_store.SecretStore) -> str:
    """Ask Google whether the saved sign-in still renews. Saves nothing, so it cannot undo a new one."""
    try:
        data, _ = _load_stored_gdrive_token(secret_store=store)
        refresh_token = str((data or {}).get("refresh_token") or "").strip()
        client_path = Path(str(accounts.preferences().get("gdrive_client_secret") or ""))
        if not refresh_token:
            expires_at = (data or {}).get("expires_at")
            return "invalid" if isinstance(expires_at, (int, float)) and expires_at < time.time() else "unverified"
        if not client_path.is_file():
            return "unverified"
        gdrive_backup.refresh_access_token(gdrive_backup.load_oauth_client_config(client_path), refresh_token, timeout=8.0)
        return "valid"
    except gdrive_backup.GDriveSignInRequired:
        return "invalid"
    except (gdrive_backup.GDriveError, secure_store.SecretStoreError, OSError, ValueError):
        return "unverified"


def _verify_sessions(store: secure_store.SecretStore, checks: dict) -> dict:
    """Ask each site about its saved session and remember only decisive answers.

    Returns the answers by session file. A site that could not be asked is "unverified".
    """
    answers = {path: accounts.Session("unverified", "") for path in checks}
    encrypted = [path for path in checks if path.suffix == ".lgk"]
    if encrypted:
        # Read the Keychain once here, not from every worker.
        try:
            store.load_secret(encrypted[0].stem)
        except secure_store.KeychainError:
            checks = {path: check for path, check in checks.items() if path not in encrypted}
        except (secure_store.SecretStoreError, OSError):
            pass
    if not checks:
        return answers

    def ask(path: Path, check) -> tuple[Path, int, accounts.Session]:
        modified = path.stat().st_mtime_ns
        return path, modified, check()

    with ThreadPoolExecutor(max_workers=len(checks)) as executor:
        futures = [executor.submit(ask, path, check) for path, check in checks.items()]
    for future in futures:
        try:
            path, modified, answer = future.result()
            answers[path], state = answer, answer.state
            if state == "valid":
                accounts.record_check(path, modified, None)
            elif state in {"guest", "missing"}:
                accounts.record_check(path, modified, "missing")
            elif state == "invalid":
                accounts.record_check(path, modified, "expired")
        except (OSError, ValueError):
            continue
    return answers


def collect_auth_status(*, verify: bool = False) -> dict:
    """Inspect local auth/session readiness across all platforms.

    Default (`verify=False`) performs zero network or browser prompts.
    When `verify=True`, every saved session except Telegram and PikPak is checked with its
    site. A rejected one stays marked until the next sign-in, a failed check changes nothing.
    """
    try:
        prefs = accounts.preferences()
    except Exception:
        prefs = {}
    blocked = set(prefs.get("blocked", []) or [])

    store = secure_store.SecretStore(secure_store_root())
    try:
        stored_secrets = set(store.list_secrets())
    except Exception:
        stored_secrets = set()

    platforms: dict[str, dict] = {}
    weixin_file = store.root_dir / f"{onboarding_guide.WEIXIN_YUANBAO_SECRET_NAME}.lgk"
    gdrive_file = store.root_dir / f"{onboarding_guide.GDRIVE_TOKEN_SECRET_NAME}.lgk"
    if not gdrive_file.is_file():
        gdrive_file = _gdrive_token_path()
    weixin_env = onboarding_guide.weixin_env_cookies()
    weixin_env_state = "unverified"
    answers: dict[Path, accounts.Session] = {}
    if verify:
        checks: dict[Path, object] = {}
        if weixin_env:
            weixin_env_state = _verify_weixin_live(store)
        if weixin_file.is_file() and not weixin_env:
            checks[weixin_file] = lambda: accounts.Session(_verify_weixin_live(store), "")
        if gdrive_file.is_file() and not os.environ.get("LINKGET_GDRIVE_ACCESS_TOKEN"):
            checks[gdrive_file] = lambda: accounts.Session(_verify_gdrive_live(store), "")
        for _, _, domain, _, _ in _SOCIAL_PLATFORM_META:
            path = accounts.saved_session_file(domain, stored_secrets)
            if path is not None and domain not in blocked:
                checks[path] = lambda domain=domain: accounts.status(domain, secret_store=store)
        answers = _verify_sessions(store, checks)
        try:
            # Someone may have signed out while the sites were asked.
            stored_secrets = set(store.list_secrets())
        except Exception:
            pass

    # WeChat Channels (Yuanbao)
    wx_secret = onboarding_guide.WEIXIN_YUANBAO_SECRET_NAME in stored_secrets
    wx_env = "hy_token" in weixin_env
    if weixin_env:
        wx_rejected = {"guest": "missing", "invalid": "expired"}.get(weixin_env_state)
    else:
        wx_rejected = accounts.rejected_state(weixin_file) if wx_secret else None
    wx_ready = (wx_secret or wx_env) and wx_rejected is None
    platforms["weixin"] = {
        "id": "weixin",
        "display_name": "WeChat Channels",
        "category": "social",
        "ready": wx_ready,
        "state": "saved" if wx_ready else (wx_rejected or "missing"),
        "auth_required": True,
        "anonymous_supported": False,
        "auth_method": "browser_login",
        "source": "env" if wx_env else ("secret_store" if wx_secret else "none"),
        "setup_command": "linkget setup weixin",
    }

    # Social platforms backed by accounts / encrypted sessions (zero network!)
    for site_id, display_name, domain, auth_method, setup_cmd in _SOCIAL_PLATFORM_META:
        saved_file = accounts.saved_session_file(domain, stored_secrets)
        has_secret = saved_file is not None and saved_file.suffix == ".lgk"
        if has_secret:
            state_str, ready, source = "saved", True, "secret_store"
        elif domain in blocked:
            state_str, ready, source = "blocked", False, "none"
        else:
            cookie_path = accounts.path_for(domain)
            if cookie_path.is_symlink():
                state_str, ready, source = "unknown", False, "none"
            elif cookie_path.is_file():
                try:
                    _, sess = accounts.read_session(cookie_path, domain)
                    if sess.state == "unverified":
                        state_str, ready, source = "saved", True, "session_file"
                    elif sess.state == "invalid":
                        state_str, ready, source = "expired", False, "session_file"
                    else:
                        state_str, ready, source = "missing", False, "none"
                except (OSError, ValueError):
                    state_str, ready, source = "invalid", False, "session_file"
            else:
                state_str, ready, source = "missing", False, "none"

        rejected = accounts.rejected_state(saved_file) if ready and saved_file is not None else None
        if rejected:
            state_str, ready = rejected, False

        platforms[site_id] = {
            "id": site_id,
            "display_name": display_name,
            "category": "social",
            "domain": domain,
            "ready": ready,
            "state": state_str,
            "auth_required": False,
            "anonymous_supported": True,
            "auth_method": auth_method,
            "source": source,
            "setup_command": setup_cmd,
        }

    # Cloud drives backed by pan-engine SecretStore entries
    for prov_id, display_name, auth_method, auth_req, anon_ok, setup_cmd in _PAN_PLATFORM_META:
        secret_key = f"pan_{prov_id}"
        has_secret = secret_key in stored_secrets
        prov_ready = False
        prov_state = "missing"
        prov_source = "none"
        prov_label = ""
        prov_verified = None
        if has_secret:
            prov_source = "secret_store"
            marked_expired, creds_dict = _inspect_pan_secret(store, secret_key)
            if marked_expired:
                prov_ready = False
                prov_state = "expired"
            elif verify and creds_dict:
                is_expired, live_label, prov_verified = _verify_pan_provider_live(prov_id, creds_dict)
                if is_expired:
                    prov_ready = False
                    prov_state = "expired"
                else:
                    prov_ready = True
                    prov_state = "saved"
                    prov_label = live_label
            else:
                prov_ready = True
                prov_state = "saved"
        entry: dict = {
            "id": prov_id,
            "display_name": display_name,
            "category": "cloud_drive",
            "ready": prov_ready,
            "state": prov_state,
            "auth_required": auth_req,
            "anonymous_supported": anon_ok,
            "auth_method": auth_method,
            "source": prov_source,
            "setup_command": setup_cmd,
        }
        if prov_label:
            entry["account_label"] = prov_label
        # The engine cannot ask PikPak yet.
        if prov_verified is not None and prov_ready and prov_id != "pikpak":
            entry["verified"] = prov_verified
        platforms[prov_id] = entry

    # Mega.nz (zero login required)
    platforms["mega"] = {
        "id": "mega",
        "display_name": "Mega.nz",
        "category": "cloud_drive",
        "ready": True,
        "state": "no_login_required",
        "auth_required": False,
        "anonymous_supported": True,
        "auth_method": "none",
        "source": "anonymous",
        "setup_command": None,
    }

    # Telegram (read-only channels/groups/Saved Messages)
    tg_session_secret = "pan_telegram" in stored_secrets
    tg_api_secret = onboarding_guide.TELEGRAM_CREDS_SECRET_NAME in stored_secrets
    tg_env_api = bool((os.environ.get("LINKGET_TG_API_ID") or "").strip())
    tg_builtin_env = str(os.environ.get("LINKGET_TG_BUILTIN_CREDENTIALS") or "").strip().lower() in {"1", "true", "yes"}
    if tg_session_secret:
        tg_ready, tg_state, tg_source = True, "saved", "secret_store"
    elif tg_api_secret:
        tg_ready, tg_state, tg_source = False, "configured", "secret_store"
    elif tg_builtin_env:
        tg_ready, tg_state, tg_source = False, "configured", "env"
    elif tg_env_api:
        tg_ready, tg_state, tg_source = False, "configured", "env"
    else:
        tg_ready, tg_state, tg_source = False, "missing", "none"
    platforms["telegram"] = {
        "id": "telegram",
        "display_name": "Telegram",
        "category": "messenger",
        "ready": tg_ready,
        "state": tg_state,
        "api_configured": bool(tg_session_secret or tg_api_secret or tg_env_api or tg_builtin_env),
        "auth_required": True,
        "anonymous_supported": False,
        "auth_method": "qr",
        "source": tg_source,
        "setup_command": "linkget tg login --qr" if (tg_api_secret or tg_builtin_env or tg_env_api) else "linkget setup telegram",
    }

    # Google Drive backup (minimal drive.file OAuth2 PKCE)
    gd_client_configured = bool(prefs.get("gdrive_client_secret"))
    gd_env = bool((os.environ.get("LINKGET_GDRIVE_ACCESS_TOKEN") or "").strip())
    gd_secret = onboarding_guide.GDRIVE_TOKEN_SECRET_NAME in stored_secrets
    gd_legacy = _gdrive_token_path().is_file()
    gd_rejected = accounts.rejected_state(gdrive_file) if not gd_env else None
    gd_ready = (gd_secret or gd_legacy or gd_env) and gd_rejected is None
    if gd_rejected:
        gd_state = gd_rejected
        gd_source = "secret_store" if gd_secret else "legacy_file"
    elif gd_ready:
        gd_state = "saved"
        gd_source = "secret_store" if gd_secret else ("legacy_file" if gd_legacy else "env")
    elif gd_client_configured:
        gd_state = "configured"
        gd_source = "client_secret"
    else:
        gd_state = "missing"
        gd_source = "none"
    platforms["gdrive"] = {
        "id": "gdrive",
        "display_name": "Google Drive",
        "category": "cloud_backup",
        "ready": gd_ready,
        "state": gd_state,
        "client_configured": gd_client_configured,
        "auth_required": True,
        "anonymous_supported": False,
        "auth_method": "oauth_pkce",
        "source": gd_source,
        "setup_command": "linkget cloud login" if gd_client_configured else "linkget setup gdrive",
    }

    asked = {"weixin": weixin_file, "gdrive": gdrive_file}
    asked.update((site_id, accounts.saved_session_file(domain, stored_secrets)) for site_id, _, domain, _, _ in _SOCIAL_PLATFORM_META)
    for platform_id, path in asked.items():
        if path in answers and platforms[platform_id]["ready"]:
            platforms[platform_id]["verified"] = answers[path].state == "valid"
            if answers[path].account:
                platforms[platform_id]["account_label"] = answers[path].account

    ordered_items = [platforms[pid] for pid in AUTH_STATUS_PLATFORMS]
    return {
        "schema_version": agent_output.SCHEMA_VERSION,
        "ok": True,
        "command": "auth status",
        "platform_count": len(ordered_items),
        "ready_count": sum(1 for item in ordered_items if item["ready"]),
        "platforms": platforms,
        "items": ordered_items,
    }


def _remove_local_session_file(path: Path) -> bool:
    """Safely remove a regular local session/token file without following symlinks."""
    if path.is_symlink():
        raise ValueError(f"Refusing to remove symlinked session file: {path.name}")
    if not path.is_file():
        return False
    path.unlink()
    return True


AUTH_LOGOUT_PLATFORMS: tuple[str, ...] = (
    "weixin",
    "wechat",
    "bilibili",
    "baidu",
    "quark",
    "123pan",
    "pan123",
    "pikpak",
    "mega",
    "telegram",
    "gdrive",
    "douyin",
    "xiaohongshu",
    "x",
    "youtube",
    "weibo",
    "instagram",
    "tiktok",
    "reddit",
    "kuaishou",
    "lofter",
    "pixiv",
    "pinterest",
)

_AUTH_LOGOUT_SECRET_KEYS: dict[str, tuple[str, ...]] = {
    "weixin": (onboarding_guide.WEIXIN_YUANBAO_SECRET_NAME,),
    "wechat": (onboarding_guide.WEIXIN_YUANBAO_SECRET_NAME,),
    "bilibili": ("bilibili", "bilibili.com", "bilibili_cookies", "bilibili_sessdata"),
    "baidu": ("pan_baidu",),
    "quark": ("pan_quark",),
    "123pan": ("pan_pan123", "pan_123pan"),
    "pan123": ("pan_pan123", "pan_123pan"),
    "pikpak": ("pan_pikpak",),
    "mega": ("pan_mega",),
    "telegram": ("pan_telegram", "telegram_session"),
    "gdrive": (onboarding_guide.GDRIVE_TOKEN_SECRET_NAME,),
}


def logout_auth_platform(platform: str) -> dict:
    """Remove encrypted session keys (and any local session files) for a platform."""
    norm = (platform or "").strip().lower()
    if norm not in AUTH_LOGOUT_PLATFORMS:
        supported = ", ".join(
            ("weixin", "bilibili", "baidu", "quark", "123pan", "pikpak", "mega", "telegram", "gdrive")
        )
        raise ValueError(f"Unsupported auth logout platform {platform!r}; expected one of: {supported}.")

    secret_keys: list[str] = list(_AUTH_LOGOUT_SECRET_KEYS.get(norm, ()))
    if norm in accounts.SITES:
        domain = accounts.SITES[norm]
        for candidate in accounts._secret_candidates(domain):
            if candidate not in secret_keys:
                secret_keys.append(candidate)

    store = _auth_secret_store()
    removed = False
    for key in secret_keys:
        if store.delete_secret(key):
            removed = True

    if norm in accounts.SITES:
        if _remove_local_session_file(accounts.path_for(accounts.SITES[norm])):
            removed = True
    elif norm == "gdrive":
        if _remove_local_session_file(_gdrive_token_path()):
            removed = True

    return {
        "schema_version": agent_output.SCHEMA_VERSION,
        "ok": True,
        "command": "auth logout",
        "platform": norm,
        "removed": removed,
        "session_state": "missing",
    }


def cmd_auth_logout(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="linkget auth logout",
        description="Remove saved encrypted session keys for a platform (weixin, bilibili, baidu, quark, 123pan, pikpak, mega, telegram, gdrive).",
    )
    parser.add_argument("platform", help="Platform identifier (e.g. weixin, bilibili, baidu, quark, 123pan, pikpak, mega, telegram, gdrive)")
    parser.add_argument("--json", action="store_true", help="Print structured JSON output on stdout")
    parser.add_argument("--non-interactive", action="store_true", help="Never prompt or animate spinners")
    args = parser.parse_args(argv)
    _setup_modes(args)
    try:
        payload = logout_auth_platform(args.platform)
        if args.json:
            agent_output.emit(payload)
        else:
            if payload["removed"]:
                status("Disconnected", f"{payload['platform']} · saved session removed", "32")
            else:
                status("Auth logout", f"{payload['platform']} · no saved session found", "33")
        return 0
    except (OSError, ValueError, RuntimeError, secure_store.SecretStoreError) as error:
        return _emit_or_error("auth logout", args, error)


def cmd_auth_status(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="linkget auth status",
        description="Inspect offline login/readiness status across all supported LinkGet platforms. Makes no network calls without --verify.",
    )
    parser.add_argument("--verify", action="store_true", help="Ask each site whether its saved session still works, and mark the ones it rejects")
    parser.add_argument("--json", action="store_true", help="Print structured JSON output on stdout")
    parser.add_argument("--non-interactive", action="store_true", help="Never prompt or animate spinners")
    args = parser.parse_args(argv)
    _setup_modes(args)
    try:
        payload = collect_auth_status(verify=bool(args.verify))
        if args.json:
            agent_output.emit(payload)
        else:
            status("Auth status", f"{payload['ready_count']}/{payload['platform_count']} platforms ready")
            for item in payload["items"]:
                color = "32" if item["ready"] else "33"
                detail = item["state"]
                if not item["ready"] and item.get("setup_command"):
                    detail = f"{detail} · {item['setup_command']}"
                status(item["display_name"], detail, color)
        return 0
    except (OSError, ValueError, RuntimeError) as error:
        return _emit_or_error("auth status", args, error)


def detect_linkget_mcp_command() -> tuple[str, list[str], str]:
    """Detect the real executable path for invoking `linkget mcp` across CLI and GUI environments."""
    on_path = shutil.which("linkget")
    if on_path:
        return on_path, ["mcp"], on_path

    candidates = [
        Path("/opt/homebrew/bin/linkget"),
        Path("/usr/local/bin/linkget"),
        Path.home() / ".local" / "bin" / "linkget",
        Path(sys.executable).resolve().parent / "linkget",
    ]
    if sys.argv and sys.argv[0]:
        argv0 = Path(sys.argv[0]).expanduser()
        if argv0.name == "linkget":
            candidates.insert(0, argv0)

    for candidate in candidates:
        try:
            if candidate.is_file() and os.access(candidate, os.X_OK):
                resolved = str(candidate)
                return resolved, ["mcp"], resolved
        except OSError:
            continue

    py_bin = sys.executable or "python3"
    return py_bin, ["-m", "linkget", "mcp"], py_bin


def build_mcp_config_payload(client: str = "all") -> dict:
    """Generate exact ready-to-paste MCP client configuration snippets with the detected binary path."""
    chosen = (client or "all").strip().lower()
    valid_clients = ("claude", "cursor", "codex", "t3")
    if chosen != "all" and chosen not in valid_clients:
        raise ValueError(f"Unsupported MCP client {client!r}; expected one of: claude, cursor, codex, t3, all.")

    cmd, cmd_args, binary_path = detect_linkget_mcp_command()
    server_spec = {"command": cmd, "args": list(cmd_args)}
    mcp_servers_doc = {"mcpServers": {"linkget": server_spec}}
    json_snippet = json.dumps(mcp_servers_doc, indent=2, ensure_ascii=False)
    cli_suffix = " ".join([cmd, *cmd_args])
    toml_args = ", ".join(json.dumps(arg) for arg in cmd_args)
    codex_toml = (
        "[mcp_servers.linkget]\n"
        f"command = {json.dumps(cmd)}\n"
        f"args = [{toml_args}]\n"
    )

    all_clients: dict[str, dict] = {
        "claude": {
            "client": "claude",
            "display_name": "Claude Desktop / Claude Code",
            "config_path": "~/Library/Application Support/Claude/claude_desktop_config.json",
            "cli_command": f"claude mcp add linkget -- {cli_suffix}",
            "config": mcp_servers_doc,
            "snippet": json_snippet,
        },
        "cursor": {
            "client": "cursor",
            "display_name": "Cursor",
            "config_path": "~/.cursor/mcp.json",
            "cli_command": None,
            "config": mcp_servers_doc,
            "snippet": json_snippet,
        },
        "codex": {
            "client": "codex",
            "display_name": "OpenAI Codex CLI",
            "config_path": "~/.codex/config.toml",
            "cli_command": f"codex mcp add linkget -- {cli_suffix}",
            "config": mcp_servers_doc,
            "snippet": json_snippet,
            "toml_snippet": codex_toml,
        },
        "t3": {
            "client": "t3",
            "display_name": "T3 / Antigravity",
            "config_path": "~/.t3/mcp.json",
            "cli_command": None,
            "config": mcp_servers_doc,
            "snippet": json_snippet,
        },
    }

    selected = all_clients if chosen == "all" else {chosen: all_clients[chosen]}
    payload: dict = {
        "schema_version": agent_output.SCHEMA_VERSION,
        "ok": True,
        "command": "mcp-config",
        "client": chosen,
        "binary_path": binary_path,
        "server": {
            "name": "linkget",
            "transport": "stdio",
            "command": cmd,
            "args": list(cmd_args),
        },
        "clients": selected,
    }
    if chosen != "all":
        entry = all_clients[chosen]
        payload["config_path"] = entry["config_path"]
        payload["config"] = entry["config"]
        payload["snippet"] = entry["snippet"]
        if entry.get("toml_snippet"):
            payload["toml_snippet"] = entry["toml_snippet"]
        if entry.get("cli_command"):
            payload["cli_command"] = entry["cli_command"]
    return payload


def cmd_mcp_config(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="linkget mcp-config",
        description="Output ready-to-paste MCP configuration snippets with the detected linkget binary path.",
    )
    parser.add_argument(
        "--client",
        choices=("claude", "cursor", "codex", "t3", "all"),
        default="all",
        help="Target AI client (default: all)",
    )
    parser.add_argument("--json", action="store_true", help="Print structured JSON output on stdout")
    parser.add_argument("--non-interactive", action="store_true", help="Never prompt or animate spinners")
    args = parser.parse_args(argv)
    _setup_modes(args)
    try:
        payload = build_mcp_config_payload(client=args.client)
        if args.json:
            agent_output.emit(payload)
        else:
            if args.client != "all":
                print(payload["snippet"])
            else:
                for key in ("claude", "cursor", "codex", "t3"):
                    entry = payload["clients"][key]
                    print(f"# {entry['display_name']} ({entry['config_path']})")
                    print(entry["snippet"])
                    if entry.get("cli_command"):
                        print(f"# CLI: {entry['cli_command']}")
                    print()
        return 0
    except (OSError, ValueError, RuntimeError) as error:
        return _emit_or_error("mcp-config", args, error)


def dispatch_subcommand(tokens: list[str], cli_mod) -> int | None:
    """Dispatch Wave 2 standalone subcommands before top-level download parsing."""
    if not tokens:
        return None
    head = tokens[0]
    if head == "help" and any(tok == "--search" or tok.startswith("--search=") for tok in tokens[1:]):
        return cmd_help_search(tokens[1:])
    if head == "help" and len(tokens) == 2 and tokens[1] in WAVE2_COMMANDS:
        return dispatch_subcommand([tokens[1], "--help"], cli_mod)
    if head == "auth" and len(tokens) >= 2 and tokens[1] == "status":
        return cmd_auth_status(tokens[2:])
    if head == "auth" and len(tokens) >= 2 and tokens[1] == "logout":
        return cmd_auth_logout(tokens[2:])
    if head == "mcp-config":
        return cmd_mcp_config(tokens[1:])
    if head == "list":
        return cmd_list(tokens[1:], cli_mod)
    if head == "record":
        return cmd_record(tokens[1:], cli_mod)
    if head == "comments":
        return cmd_comments(tokens[1:], cli_mod)
    if head == "qr":
        return cmd_qr(tokens[1:], cli_mod)
    if head == "history":
        return cmd_history(tokens[1:])
    if head == "search":
        return cmd_search(tokens[1:])
    if head == "folders":
        return cmd_folders(tokens[1:])
    if head == "info":
        return cmd_info(tokens[1:])
    if head == "cloud":
        return cmd_cloud(tokens[1:])
    if head == "tui":
        return cmd_tui(tokens[1:])
    return None
