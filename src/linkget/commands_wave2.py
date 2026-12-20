"""Wave 2 CLI subcommands and cross-module glue (G13-G17, G19-G26, G31a)."""
from __future__ import annotations

import argparse
import contextlib
from dataclasses import asdict
import io
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import urllib.parse
import urllib.request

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
else:
    import accounts, agent_output, bilibili_auth, comments, danmaku, engine_update, gdrive_backup, isolated_browser, library_db, live_record, media_collections, media_limits, naming, onboarding_guide, proxy_net, qr_vision, runtime, secure_store, tui
    from output import status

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


def record_download_best_effort(
    canonical_url: str,
    *,
    local_paths=(),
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
            db.record_download(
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


def _resolve_gdrive_access_token() -> str:
    env_token = os.environ.get("LINKGET_GDRIVE_ACCESS_TOKEN")
    if env_token:
        return env_token.strip()
    token_file = _gdrive_token_path()
    if token_file.is_file():
        data = json.loads(token_file.read_text(encoding="utf-8"))
        token = str(data.get("access_token") or "").strip()
        if token:
            return token
    raise ValueError(
        "Google Drive is not authenticated. Run `linkget cloud setup --client-secret PATH` "
        "or supply LINKGET_GDRIVE_ACCESS_TOKEN."
    )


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


def cmd_cloud(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="linkget cloud",
        description="Configure or upload backups to Google Drive using minimal drive.file OAuth2 PKCE scope.",
    )
    parser.add_argument("action", nargs="?", default="status", choices=["setup", "status", "upload"])
    parser.add_argument("target", nargs="?", type=Path, help="Local file path for upload")
    parser.add_argument("--client-secret", type=Path, help="Path to Google Desktop OAuth client_secret.json (setup)")
    parser.add_argument("--category", default="Media", help="Remote folder category under LinkGet/ (upload)")
    parser.add_argument("--site", default="other", help="Remote site/provider subfolder name (upload)")
    parser.add_argument("--trash-after-upload", action="store_true", help="Move local file to Trash after confirmed upload")
    parser.add_argument("--json", action="store_true", help="Print structured JSON output on stdout")
    parser.add_argument("--non-interactive", action="store_true", help="Never prompt or animate spinners")
    args = parser.parse_args(argv)
    _setup_modes(args)
    try:
        prefs = accounts.preferences()
        if args.action == "setup":
            if args.client_secret is None:
                raise ValueError("Use linkget cloud setup --client-secret /path/to/client_secret.json.")
            client_path = args.client_secret.expanduser().resolve()
            cfg = gdrive_backup.load_oauth_client_config(client_path)
            accounts.set_preferences(gdrive_client_secret=str(client_path))
            pkce = gdrive_backup.build_pkce_auth_request(cfg)
            payload = {
                "schema_version": agent_output.SCHEMA_VERSION,
                "ok": True,
                "command": "cloud",
                "action": "setup",
                "configured": True,
                "scope": gdrive_backup.GDRIVE_SCOPE,
                "client_secret_path": str(client_path),
                "authorization_url": pkce.auth_url,
            }
        elif args.action == "status":
            client_path = prefs.get("gdrive_client_secret")
            token_present = bool(os.environ.get("LINKGET_GDRIVE_ACCESS_TOKEN")) or _gdrive_token_path().is_file()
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
            status("Cloud", f"Google Drive ({args.action}) · scope={gdrive_backup.GDRIVE_SCOPE}")
        return 0
    except (OSError, ValueError, RuntimeError, gdrive_backup.GDriveError) as error:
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


def run_auth_extras(args, sites: list[str]) -> int:
    """Handle `linkget auth --qr`, `--browser-login`, and `--encrypt-sessions`."""
    if getattr(args, "encrypt_sessions", False):
        store = secure_store.SecretStore(secure_store_root())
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
        def _show_qr(session, ascii_art):
            if not getattr(args, "json", False):
                print(ascii_art)
                status("QR Login", "Scan with the Bilibili app to sign in")
        result = bilibili_auth.login_bilibili_qr(mode=mode, on_qr=_show_qr)
        payload = {
            "schema_version": agent_output.SCHEMA_VERSION,
            "ok": True,
            "command": "auth",
            "action": "qr",
            "site": "bilibili",
            "mode": mode,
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
        login_url = f"https://{domain}/"
        session = isolated_browser.launch_login_window(login_url, browser=browser_name)
        try:
            cookies_found = isolated_browser.read_cookies_via_cdp(
                [domain],
                browser=session.browser,
                cdp_port=session.cdp_port,
            )
            saved_ok = False
            if cookies_found:
                netscape_txt = isolated_browser.cookies_to_netscape_txt(cookies_found)
                with tempfile.TemporaryDirectory(prefix="linkget-iso-login-") as tmp:
                    cookie_file = Path(tmp) / f"{domain}.txt"
                    cookie_file.write_text(netscape_txt, encoding="utf-8")
                    cookie_file.chmod(0o600)
                    accounts.save(cookie_file, domain)
                    saved_ok = True
        finally:
            session.close()
        payload = {
            "schema_version": agent_output.SCHEMA_VERSION,
            "ok": True,
            "command": "auth",
            "action": "browser_login",
            "site": site_key,
            "domain": domain,
            "browser": session.browser,
            "cookies_captured": len(cookies_found),
            "saved": saved_ok,
        }
        if getattr(args, "json", False):
            agent_output.emit(payload)
        else:
            status("Browser login", f"{site_key} ({session.browser}) · {len(cookies_found)} cookies captured")
        return 0

    return 0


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


def dispatch_subcommand(tokens: list[str], cli_mod) -> int | None:
    """Dispatch Wave 2 standalone subcommands before top-level download parsing."""
    if not tokens:
        return None
    head = tokens[0]
    if head == "help" and any(tok == "--search" or tok.startswith("--search=") for tok in tokens[1:]):
        return cmd_help_search(tokens[1:])
    if head == "help" and len(tokens) == 2 and tokens[1] in WAVE2_COMMANDS:
        return dispatch_subcommand([tokens[1], "--help"], cli_mod)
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
