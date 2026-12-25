"""SQLite + FTS5 local media library, history, custom folders, and instant search."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import tempfile
from typing import Any, Iterable, Sequence


SCHEMA_VERSION = 1
VALID_STATUSES: frozenset[str] = frozenset({"parsed", "downloading", "completed", "failed"})

_FTS_TOKEN_RE = re.compile(r"[\w\u3400-\u9fff\u3040-\u30ff\uac00-\ud7af]+", re.UNICODE)
_CJK_CHAR_RE = re.compile(r"[\u3400-\u9fff\u3040-\u30ff\uac00-\ud7af]")


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _clean_text(value: Any) -> str:
    if value is None:
        return ""
    return str(value).strip()


def _escape_like(term: str) -> str:
    return term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _build_safe_fts_query(query: str) -> str | None:
    """Convert arbitrary user text into a syntax-safe FTS5 prefix MATCH expression."""
    tokens = _FTS_TOKEN_RE.findall(query or "")
    if not tokens:
        return None
    escaped = ['"' + tok.replace('"', '""') + '"*' for tok in tokens]
    return " AND ".join(escaped)


def _default_folder_name(site: str, media_type: str) -> str:
    site_clean = _clean_text(site)
    if site_clean:
        return site_clean
    kind = _clean_text(media_type).lower()
    if kind == "audio":
        return "Audio"
    if kind == "photo":
        return "Photos"
    if kind == "article":
        return "Articles"
    return "General"


@dataclass(frozen=True)
class FolderRecord:
    """Custom or auto-partitioned library folder."""

    id: int
    name: str
    is_default: bool
    item_count: int = 0
    created_at: str = ""
    updated_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "is_default": self.is_default,
            "item_count": self.item_count,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }


@dataclass(frozen=True)
class LibraryItem:
    """Single parsed or downloaded media item tracked in LibraryDB."""

    id: int
    canonical_url: str
    media_id: str | None
    site: str
    media_type: str
    original_title: str
    display_title: str | None
    author: str
    status: str
    folder_id: int | None
    folder_name: str | None
    local_paths: tuple[str, ...]
    duration_seconds: float | None
    filesize_bytes: int | None
    quality_summary: str
    notes: str
    tags: tuple[str, ...]
    metadata: dict[str, Any]
    created_at: str
    updated_at: str
    downloaded_at: str | None
    cover_path: str | None = None

    @property
    def effective_title(self) -> str:
        return self.display_title if self.display_title else self.original_title

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "canonical_url": self.canonical_url,
            "media_id": self.media_id,
            "site": self.site,
            "media_type": self.media_type,
            "original_title": self.original_title,
            "display_title": self.display_title,
            "effective_title": self.effective_title,
            "author": self.author,
            "status": self.status,
            "folder_id": self.folder_id,
            "folder_name": self.folder_name,
            "cover_path": self.cover_path,
            "local_paths": list(self.local_paths),
            "duration_seconds": self.duration_seconds,
            "filesize_bytes": self.filesize_bytes,
            "quality_summary": self.quality_summary,
            "notes": self.notes,
            "tags": list(self.tags),
            "metadata": dict(self.metadata),
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "downloaded_at": self.downloaded_at,
        }


class LibraryDB:
    """SQLite + FTS5 persistent media library with WAL mode and 0o600 permissions."""

    def __init__(self, db_path: str | Path) -> None:
        path = Path(db_path)
        if path.is_symlink():
            raise ValueError(f"Library database path must not be a symbolic link: {path}")
        if path.is_dir():
            raise ValueError(f"Library database path must be a file, not a directory: {path}")
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.db_path = path

        # Pre-create with strict 0o600 permissions if absent.
        if not path.exists():
            fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
            os.close(fd)
        else:
            os.chmod(path, 0o600)

        self._conn = sqlite3.connect(str(path), timeout=10.0)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA foreign_keys=ON")
        self._conn.execute("PRAGMA synchronous=NORMAL")
        self._conn.execute("PRAGMA busy_timeout=5000")
        self._apply_migrations()
        self._tighten_permissions()

    def __enter__(self) -> "LibraryDB":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    def close(self) -> None:
        if getattr(self, "_conn", None) is not None:
            self._conn.close()
            self._conn = None
            self._tighten_permissions()

    def _tighten_permissions(self) -> None:
        for suffix in ("", "-wal", "-shm"):
            target = Path(str(self.db_path) + suffix)
            if target.is_file() and not target.is_symlink():
                try:
                    os.chmod(target, 0o600)
                except OSError:
                    pass

    def _apply_migrations(self) -> None:
        with self._conn:
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS schema_migrations (
                    version INTEGER PRIMARY KEY,
                    applied_at TEXT NOT NULL
                )
                """
            )
            row = self._conn.execute("SELECT MAX(version) AS v FROM schema_migrations").fetchone()
            current = int(row["v"]) if row and row["v"] is not None else 0
            if current < 1:
                self._migrate_v1()
                self._conn.execute(
                    "INSERT INTO schema_migrations (version, applied_at) VALUES (?, ?)",
                    (1, _utc_now()),
                )

    def _migrate_v1(self) -> None:
        self._conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS folders (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL UNIQUE,
                is_default INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS items (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                canonical_url TEXT NOT NULL UNIQUE,
                media_id TEXT,
                site TEXT NOT NULL DEFAULT '',
                media_type TEXT NOT NULL DEFAULT 'video',
                original_title TEXT NOT NULL DEFAULT '',
                display_title TEXT,
                author TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT 'parsed',
                folder_id INTEGER REFERENCES folders(id) ON DELETE SET NULL,
                local_paths_json TEXT NOT NULL DEFAULT '[]',
                duration_seconds REAL,
                filesize_bytes INTEGER,
                quality_summary TEXT NOT NULL DEFAULT '',
                notes TEXT NOT NULL DEFAULT '',
                tags_json TEXT NOT NULL DEFAULT '[]',
                metadata_json TEXT NOT NULL DEFAULT '{}',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                downloaded_at TEXT
            );

            CREATE INDEX IF NOT EXISTS idx_items_media_id ON items(site, media_id);
            CREATE INDEX IF NOT EXISTS idx_items_status ON items(status);
            CREATE INDEX IF NOT EXISTS idx_items_folder ON items(folder_id);
            CREATE INDEX IF NOT EXISTS idx_items_updated ON items(updated_at DESC);

            CREATE VIRTUAL TABLE IF NOT EXISTS items_fts USING fts5(
                title,
                author,
                site,
                url,
                notes,
                tags,
                folder_name,
                tokenize='unicode61'
            );
            """
        )

    def schema_version(self) -> int:
        row = self._conn.execute("SELECT MAX(version) AS v FROM schema_migrations").fetchone()
        return int(row["v"]) if row and row["v"] is not None else 0

    def db_identity(self) -> str:
        """Stable creation fingerprint for this database file (changes if library.db is deleted and recreated)."""
        row = self._conn.execute("SELECT applied_at FROM schema_migrations WHERE version = 1").fetchone()
        return str(row["applied_at"]) if row and row["applied_at"] else ""

    def _row_to_item(self, row: sqlite3.Row) -> LibraryItem:
        try:
            paths = tuple(str(p) for p in json.loads(row["local_paths_json"] or "[]"))
        except ValueError:
            paths = ()
        try:
            tags = tuple(str(t) for t in json.loads(row["tags_json"] or "[]"))
        except ValueError:
            tags = ()
        try:
            meta = json.loads(row["metadata_json"] or "{}")
            if not isinstance(meta, dict):
                meta = {}
        except ValueError:
            meta = {}
        return LibraryItem(
            id=int(row["id"]),
            canonical_url=str(row["canonical_url"]),
            media_id=row["media_id"],
            site=str(row["site"] or ""),
            media_type=str(row["media_type"] or "video"),
            original_title=str(row["original_title"] or ""),
            display_title=row["display_title"],
            author=str(row["author"] or ""),
            status=str(row["status"]),
            folder_id=int(row["folder_id"]) if row["folder_id"] is not None else None,
            folder_name=row["folder_name"],
            cover_path=self._existing_cover(row["canonical_url"]),
            local_paths=paths,
            duration_seconds=float(row["duration_seconds"]) if row["duration_seconds"] is not None else None,
            filesize_bytes=int(row["filesize_bytes"]) if row["filesize_bytes"] is not None else None,
            quality_summary=str(row["quality_summary"] or ""),
            notes=str(row["notes"] or ""),
            tags=tags,
            metadata=meta,
            created_at=str(row["created_at"]),
            updated_at=str(row["updated_at"]),
            downloaded_at=row["downloaded_at"],
        )

    def _cover_path(self, url: str) -> Path:
        key = hashlib.sha256(url.encode()).hexdigest()
        return self.db_path.parent / "covers" / f"{key}.jpg"

    def _existing_cover(self, url: str) -> str | None:
        path = self._cover_path(url)
        try:
            if not path.parent.is_symlink() and not path.is_symlink() and path.is_file():
                return str(path)
        except OSError:
            pass
        return None

    def store_cover(self, item: LibraryItem, jpeg: bytes) -> None:
        path = self._cover_path(item.canonical_url)
        path.parent.mkdir(mode=0o700, exist_ok=True)
        if path.parent.is_symlink():
            return
        path.parent.chmod(0o700)
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
            try:
                tmp.write(jpeg)
                tmp.close()
                os.replace(tmp.name, path)
            finally:
                Path(tmp.name).unlink(missing_ok=True)

    def delete_item(self, item_id: int) -> bool:
        """Delete only the library entry and its derived cache, never user files."""
        with self._conn:
            row = self._fetch_item_row(item_id)
            if row is None:
                return False
            self._conn.execute("DELETE FROM items WHERE id = ?", (item_id,))
            self._sync_fts_row(item_id)
        cover = self._existing_cover(row["canonical_url"])
        if cover:
            try:
                Path(cover).unlink(missing_ok=True)
            except OSError:
                pass
        return True

    def _fetch_item_row(self, item_id: int) -> sqlite3.Row | None:
        return self._conn.execute(
            """
            SELECT items.*, folders.name AS folder_name
            FROM items
            LEFT JOIN folders ON folders.id = items.folder_id
            WHERE items.id = ?
            """,
            (int(item_id),),
        ).fetchone()

    def _sync_fts_row(self, item_id: int) -> None:
        row = self._fetch_item_row(item_id)
        self._conn.execute("DELETE FROM items_fts WHERE rowid = ?", (int(item_id),))
        if row is None:
            return
        effective_title = row["display_title"] or row["original_title"] or ""
        try:
            tags_list = json.loads(row["tags_json"] or "[]")
            tags_text = " ".join(str(t) for t in tags_list)
        except ValueError:
            tags_text = ""
        self._conn.execute(
            """
            INSERT INTO items_fts (rowid, title, author, site, url, notes, tags, folder_name)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                int(item_id),
                str(effective_title),
                str(row["author"] or ""),
                str(row["site"] or ""),
                str(row["canonical_url"] or ""),
                str(row["notes"] or ""),
                tags_text,
                str(row["folder_name"] or ""),
            ),
        )

    def _get_or_create_folder_id(self, name: str, *, is_default: bool = False) -> int:
        clean = _clean_text(name)
        if not clean:
            raise ValueError("Folder name must be non-empty.")
        row = self._conn.execute("SELECT id FROM folders WHERE name = ?", (clean,)).fetchone()
        if row is not None:
            return int(row["id"])
        now = _utc_now()
        cur = self._conn.execute(
            "INSERT INTO folders (name, is_default, created_at, updated_at) VALUES (?, ?, ?, ?)",
            (clean, 1 if is_default else 0, now, now),
        )
        return int(cur.lastrowid)

    def create_folder(self, name: str, *, is_default: bool = False) -> FolderRecord:
        clean = _clean_text(name)
        if not clean:
            raise ValueError("Folder name must be non-empty.")
        now = _utc_now()
        try:
            with self._conn:
                cur = self._conn.execute(
                    "INSERT INTO folders (name, is_default, created_at, updated_at) VALUES (?, ?, ?, ?)",
                    (clean, 1 if is_default else 0, now, now),
                )
                folder_id = int(cur.lastrowid)
        except sqlite3.IntegrityError as error:
            raise ValueError(f"Folder already exists: {clean!r}") from error
        return FolderRecord(id=folder_id, name=clean, is_default=bool(is_default), item_count=0, created_at=now, updated_at=now)

    def list_folders(self) -> list[FolderRecord]:
        rows = self._conn.execute(
            """
            SELECT f.id, f.name, f.is_default, f.created_at, f.updated_at,
                   COUNT(i.id) AS item_count
            FROM folders f
            LEFT JOIN items i ON i.folder_id = f.id
            GROUP BY f.id
            ORDER BY f.is_default ASC, f.name COLLATE NOCASE ASC
            """
        ).fetchall()
        return [
            FolderRecord(
                id=int(r["id"]),
                name=str(r["name"]),
                is_default=bool(r["is_default"]),
                item_count=int(r["item_count"]),
                created_at=str(r["created_at"]),
                updated_at=str(r["updated_at"]),
            )
            for r in rows
        ]

    def rename_folder(self, old_name: str, new_name: str) -> FolderRecord:
        old_clean = _clean_text(old_name)
        new_clean = _clean_text(new_name)
        if not old_clean or not new_clean:
            raise ValueError("Both old and new folder names must be non-empty.")
        with self._conn:
            row = self._conn.execute("SELECT * FROM folders WHERE name = ?", (old_clean,)).fetchone()
            if row is None:
                raise KeyError(f"Folder not found: {old_clean!r}")
            folder_id = int(row["id"])
            now = _utc_now()
            try:
                self._conn.execute(
                    "UPDATE folders SET name = ?, is_default = 0, updated_at = ? WHERE id = ?",
                    (new_clean, now, folder_id),
                )
            except sqlite3.IntegrityError as error:
                raise ValueError(f"Target folder name already exists: {new_clean!r}") from error
            affected = self._conn.execute("SELECT id FROM items WHERE folder_id = ?", (folder_id,)).fetchall()
            if affected:
                self._conn.execute(
                    "UPDATE items SET updated_at = ? WHERE folder_id = ?",
                    (now, folder_id),
                )
            for item_row in affected:
                self._sync_fts_row(int(item_row["id"]))
        return FolderRecord(
            id=folder_id,
            name=new_clean,
            is_default=False,
            item_count=len(affected),
            created_at=str(row["created_at"]),
            updated_at=now,
        )

    def delete_folder(self, name: str) -> bool:
        clean = _clean_text(name)
        if not clean:
            return False
        with self._conn:
            row = self._conn.execute("SELECT id FROM folders WHERE name = ?", (clean,)).fetchone()
            if row is None:
                return False
            folder_id = int(row["id"])
            affected = [int(r["id"]) for r in self._conn.execute("SELECT id FROM items WHERE folder_id = ?", (folder_id,)).fetchall()]
            self._conn.execute("DELETE FROM folders WHERE id = ?", (folder_id,))
            for item_id in affected:
                self._sync_fts_row(item_id)
        return True

    def move_item_to_folder(self, item_id: int, folder_name: str | None) -> LibraryItem:
        with self._conn:
            existing = self._fetch_item_row(item_id)
            if existing is None:
                raise KeyError(f"Library item not found: {item_id}")
            folder_id: int | None
            if folder_name is None or not _clean_text(folder_name):
                folder_id = None
            else:
                folder_id = self._get_or_create_folder_id(folder_name, is_default=False)
            self._conn.execute(
                "UPDATE items SET folder_id = ?, updated_at = ? WHERE id = ?",
                (folder_id, _utc_now(), int(item_id)),
            )
            self._sync_fts_row(int(item_id))
            updated = self._fetch_item_row(item_id)
        return self._row_to_item(updated)

    def rename_item(self, item_id: int, display_title: str | None) -> LibraryItem:
        """Update display_title in the database only (empty/None restores original_title)."""
        cleaned = _clean_text(display_title) if display_title is not None else ""
        new_display: str | None = cleaned if cleaned else None
        with self._conn:
            existing = self._fetch_item_row(item_id)
            if existing is None:
                raise KeyError(f"Library item not found: {item_id}")
            self._conn.execute(
                "UPDATE items SET display_title = ?, updated_at = ? WHERE id = ?",
                (new_display, _utc_now(), int(item_id)),
            )
            self._sync_fts_row(int(item_id))
            updated = self._fetch_item_row(item_id)
        return self._row_to_item(updated)

    def _find_existing_row(self, canonical_url: str, media_id: str | None, site: str) -> sqlite3.Row | None:
        row = self._conn.execute("SELECT * FROM items WHERE canonical_url = ?", (canonical_url,)).fetchone()
        if row is not None:
            return row
        if media_id:
            if site:
                return self._conn.execute(
                    "SELECT * FROM items WHERE site = ? AND media_id = ? LIMIT 1",
                    (site, media_id),
                ).fetchone()
            return self._conn.execute(
                "SELECT * FROM items WHERE media_id = ? LIMIT 1",
                (media_id,),
            ).fetchone()
        return None

    def _upsert_item(
        self,
        canonical_url: str,
        *,
        status: str,
        media_id: str | None = None,
        site: str = "",
        media_type: str = "video",
        title: str = "",
        author: str = "",
        local_paths: Sequence[str | Path] | None = None,
        duration_seconds: float | None = None,
        filesize_bytes: int | None = None,
        quality_summary: str = "",
        notes: str | None = None,
        tags: Iterable[str] | None = None,
        metadata: dict[str, Any] | None = None,
        folder: str | None = None,
    ) -> LibraryItem:
        url_clean = _clean_text(canonical_url)
        if not url_clean:
            raise ValueError("canonical_url must be a non-empty string.")
        if status not in VALID_STATUSES:
            raise ValueError(f"Unsupported item status {status!r}; expected one of {sorted(VALID_STATUSES)}.")

        site_clean = _clean_text(site)
        media_id_clean = _clean_text(media_id) or None
        media_type_clean = _clean_text(media_type) or "video"
        title_clean = _clean_text(title)
        author_clean = _clean_text(author)
        quality_clean = _clean_text(quality_summary)
        now = _utc_now()

        with self._conn:
            existing = self._find_existing_row(url_clean, media_id_clean, site_clean)
            if existing is None:
                folder_name = _clean_text(folder) if folder else _default_folder_name(site_clean, media_type_clean)
                folder_id = self._get_or_create_folder_id(folder_name, is_default=not bool(folder))
                paths_json = json.dumps([str(p) for p in (local_paths or ())], ensure_ascii=False)
                tags_json = json.dumps([_clean_text(t) for t in (tags or ()) if _clean_text(t)], ensure_ascii=False)
                meta_json = json.dumps(metadata if isinstance(metadata, dict) else {}, ensure_ascii=False)
                downloaded_at = now if status == "completed" else None
                cur = self._conn.execute(
                    """
                    INSERT INTO items (
                        canonical_url, media_id, site, media_type, original_title, display_title,
                        author, status, folder_id, local_paths_json, duration_seconds, filesize_bytes,
                        quality_summary, notes, tags_json, metadata_json, created_at, updated_at, downloaded_at
                    ) VALUES (?, ?, ?, ?, ?, NULL, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        url_clean,
                        media_id_clean,
                        site_clean,
                        media_type_clean,
                        title_clean,
                        author_clean,
                        status,
                        folder_id,
                        paths_json,
                        duration_seconds,
                        filesize_bytes,
                        quality_clean,
                        _clean_text(notes),
                        tags_json,
                        meta_json,
                        now,
                        now,
                        downloaded_at,
                    ),
                )
                item_id = int(cur.lastrowid)
            else:
                item_id = int(existing["id"])
                # Never downgrade a completed download back to 'parsed'.
                effective_status = "completed" if (existing["status"] == "completed" and status == "parsed") else status
                effective_downloaded_at = now if status == "completed" else existing["downloaded_at"]

                if folder:
                    folder_id = self._get_or_create_folder_id(folder, is_default=False)
                elif existing["folder_id"] is not None:
                    folder_id = int(existing["folder_id"])
                else:
                    folder_id = self._get_or_create_folder_id(
                        _default_folder_name(site_clean or existing["site"], media_type_clean or existing["media_type"]),
                        is_default=True,
                    )

                paths_json = (
                    json.dumps([str(p) for p in local_paths], ensure_ascii=False)
                    if local_paths is not None
                    else existing["local_paths_json"]
                )
                tags_json = (
                    json.dumps([_clean_text(t) for t in tags if _clean_text(t)], ensure_ascii=False)
                    if tags is not None
                    else existing["tags_json"]
                )
                if metadata is not None:
                    try:
                        prev_meta = json.loads(existing["metadata_json"] or "{}")
                        if not isinstance(prev_meta, dict):
                            prev_meta = {}
                    except ValueError:
                        prev_meta = {}
                    merged_meta = {**prev_meta, **metadata}
                    meta_json = json.dumps(merged_meta, ensure_ascii=False)
                else:
                    meta_json = existing["metadata_json"]

                self._conn.execute(
                    """
                    UPDATE items
                    SET media_id = ?,
                        site = ?,
                        media_type = ?,
                        original_title = ?,
                        author = ?,
                        status = ?,
                        folder_id = ?,
                        local_paths_json = ?,
                        duration_seconds = ?,
                        filesize_bytes = ?,
                        quality_summary = ?,
                        notes = ?,
                        tags_json = ?,
                        metadata_json = ?,
                        updated_at = ?,
                        downloaded_at = ?
                    WHERE id = ?
                    """,
                    (
                        media_id_clean or existing["media_id"],
                        site_clean or existing["site"],
                        media_type_clean or existing["media_type"],
                        title_clean or existing["original_title"],
                        author_clean or existing["author"],
                        effective_status,
                        folder_id,
                        paths_json,
                        duration_seconds if duration_seconds is not None else existing["duration_seconds"],
                        filesize_bytes if filesize_bytes is not None else existing["filesize_bytes"],
                        quality_clean or existing["quality_summary"],
                        _clean_text(notes) if notes is not None else existing["notes"],
                        tags_json,
                        meta_json,
                        now,
                        effective_downloaded_at,
                        item_id,
                    ),
                )
            self._sync_fts_row(item_id)
            row = self._fetch_item_row(item_id)
        return self._row_to_item(row)

    def record_parsed(
        self,
        canonical_url: str,
        *,
        media_id: str | None = None,
        site: str = "",
        media_type: str = "video",
        title: str = "",
        author: str = "",
        duration_seconds: float | None = None,
        filesize_bytes: int | None = None,
        quality_summary: str = "",
        notes: str | None = None,
        tags: Iterable[str] | None = None,
        metadata: dict[str, Any] | None = None,
        folder: str | None = None,
    ) -> LibraryItem:
        """Record or update a parsed media link without overwriting completed download state."""
        return self._upsert_item(
            canonical_url,
            status="parsed",
            media_id=media_id,
            site=site,
            media_type=media_type,
            title=title,
            author=author,
            duration_seconds=duration_seconds,
            filesize_bytes=filesize_bytes,
            quality_summary=quality_summary,
            notes=notes,
            tags=tags,
            metadata=metadata,
            folder=folder,
        )

    def record_download(
        self,
        canonical_url: str,
        *,
        local_paths: Sequence[str | Path] = (),
        media_id: str | None = None,
        site: str = "",
        media_type: str = "video",
        title: str = "",
        author: str = "",
        duration_seconds: float | None = None,
        filesize_bytes: int | None = None,
        quality_summary: str = "",
        notes: str | None = None,
        tags: Iterable[str] | None = None,
        metadata: dict[str, Any] | None = None,
        folder: str | None = None,
        status: str = "completed",
    ) -> LibraryItem:
        """Record a completed (or failed/active) download in the library."""
        return self._upsert_item(
            canonical_url,
            status=status,
            local_paths=local_paths,
            media_id=media_id,
            site=site,
            media_type=media_type,
            title=title,
            author=author,
            duration_seconds=duration_seconds,
            filesize_bytes=filesize_bytes,
            quality_summary=quality_summary,
            notes=notes,
            tags=tags,
            metadata=metadata,
            folder=folder,
        )

    def is_already_downloaded(
        self,
        canonical_url: str,
        media_id: str | None = None,
        *,
        site: str | None = None,
    ) -> LibraryItem | None:
        """Return the existing completed LibraryItem if already downloaded, else None."""
        url_clean = _clean_text(canonical_url)
        if url_clean:
            row = self._conn.execute(
                """
                SELECT items.*, folders.name AS folder_name
                FROM items
                LEFT JOIN folders ON folders.id = items.folder_id
                WHERE items.canonical_url = ? AND items.status = 'completed'
                LIMIT 1
                """,
                (url_clean,),
            ).fetchone()
            if row is not None:
                return self._row_to_item(row)

        mid_clean = _clean_text(media_id)
        if mid_clean:
            site_clean = _clean_text(site)
            if site_clean:
                row = self._conn.execute(
                    """
                    SELECT items.*, folders.name AS folder_name
                    FROM items
                    LEFT JOIN folders ON folders.id = items.folder_id
                    WHERE items.site = ? AND items.media_id = ? AND items.status = 'completed'
                    LIMIT 1
                    """,
                    (site_clean, mid_clean),
                ).fetchone()
            else:
                row = self._conn.execute(
                    """
                    SELECT items.*, folders.name AS folder_name
                    FROM items
                    LEFT JOIN folders ON folders.id = items.folder_id
                    WHERE items.media_id = ? AND items.status = 'completed'
                    LIMIT 1
                    """,
                    (mid_clean,),
                ).fetchone()
            if row is not None:
                return self._row_to_item(row)
        return None

    def get_item_detail(self, item_id: int) -> dict[str, Any] | None:
        """Return rich metadata detail dict for a single item, or None if not found."""
        row = self._fetch_item_row(item_id)
        if row is None:
            return None
        return self._row_to_item(row).to_dict()

    def search(
        self,
        query: str = "",
        *,
        folder: str | None = None,
        site: str | None = None,
        status: str | None = None,
        limit: int = 50,
    ) -> list[LibraryItem]:
        """Instant FTS5 full-text search with safe escaping, CJK substring support, and filters."""
        capped_limit = max(1, min(int(limit), 500))
        q_clean = _clean_text(query)

        where_clauses: list[str] = []
        params: list[Any] = []

        if folder is not None and _clean_text(folder):
            where_clauses.append("folders.name = ?")
            params.append(_clean_text(folder))
        if site is not None and _clean_text(site):
            where_clauses.append("LOWER(items.site) = LOWER(?)")
            params.append(_clean_text(site))
        if status is not None and _clean_text(status):
            where_clauses.append("items.status = ?")
            params.append(_clean_text(status))

        if q_clean:
            fts_expr = _build_safe_fts_query(q_clean)
            has_cjk = bool(_CJK_CHAR_RE.search(q_clean))
            terms = [t for t in q_clean.split() if t]
            term_like_clauses: list[str] = []
            term_like_params: list[str] = []
            for term in terms:
                pat = f"%{_escape_like(term)}%"
                term_like_clauses.append(
                    "(COALESCE(items.display_title, items.original_title) LIKE ? ESCAPE '\\' "
                    "OR items.author LIKE ? ESCAPE '\\' "
                    "OR items.site LIKE ? ESCAPE '\\' "
                    "OR items.canonical_url LIKE ? ESCAPE '\\' "
                    "OR items.notes LIKE ? ESCAPE '\\' "
                    "OR items.tags_json LIKE ? ESCAPE '\\' "
                    "OR COALESCE(folders.name, '') LIKE ? ESCAPE '\\')"
                )
                term_like_params.extend([pat] * 7)
            combined_like = "(" + " AND ".join(term_like_clauses) + ")"

            if fts_expr is not None and not has_cjk:
                where_clauses.append("items.id IN (SELECT rowid FROM items_fts WHERE items_fts MATCH ?)")
                params.append(fts_expr)
            elif fts_expr is not None and has_cjk:
                where_clauses.append(
                    f"(items.id IN (SELECT rowid FROM items_fts WHERE items_fts MATCH ?) OR {combined_like})"
                )
                params.append(fts_expr)
                params.extend(term_like_params)
            else:
                where_clauses.append(combined_like)
                params.extend(term_like_params)

        where_sql = ("WHERE " + " AND ".join(where_clauses)) if where_clauses else ""
        sql = f"""
            SELECT items.*, folders.name AS folder_name
            FROM items
            LEFT JOIN folders ON folders.id = items.folder_id
            {where_sql}
            ORDER BY items.updated_at DESC, items.id DESC
            LIMIT ?
        """
        params.append(capped_limit)
        rows = self._conn.execute(sql, params).fetchall()
        return [self._row_to_item(r) for r in rows]

    def export_sync_snapshot(self) -> dict[str, Any]:
        """Export portable folders and library items without machine-specific local paths."""
        folders = [
            {
                "name": folder.name,
                "is_default": bool(folder.is_default),
                "created_at": folder.created_at,
                "updated_at": folder.updated_at,
            }
            for folder in self.list_folders()
        ]
        rows = self._conn.execute(
            """
            SELECT items.*, folders.name AS folder_name
            FROM items
            LEFT JOIN folders ON folders.id = items.folder_id
            ORDER BY items.updated_at ASC, items.id ASC
            """
        ).fetchall()
        items: list[dict[str, Any]] = []
        for row in rows:
            item = self._row_to_item(row)
            cover_key = hashlib.sha256(item.canonical_url.encode()).hexdigest() if item.cover_path else None
            items.append(
                {
                    "canonical_url": item.canonical_url,
                    "media_id": item.media_id,
                    "site": item.site,
                    "media_type": item.media_type,
                    "original_title": item.original_title,
                    "display_title": item.display_title,
                    "author": item.author,
                    "status": item.status,
                    "folder_name": item.folder_name,
                    "duration_seconds": item.duration_seconds,
                    "filesize_bytes": item.filesize_bytes,
                    "quality_summary": item.quality_summary,
                    "notes": item.notes,
                    "tags": list(item.tags),
                    "metadata": dict(item.metadata),
                    "created_at": item.created_at,
                    "updated_at": item.updated_at,
                    "downloaded_at": item.downloaded_at,
                    "cover_key": cover_key,
                }
            )
        return {"folders": folders, "items": items}

    def merge_sync_snapshot(
        self,
        *,
        folders: Sequence[dict[str, Any]] = (),
        items: Sequence[dict[str, Any]] = (),
        deleted_folders: dict[str, str] | None = None,
        deleted_items: dict[str, str] | None = None,
    ) -> dict[str, int]:
        """Idempotently merge portable remote folders/items into this local SQLite DB.

        Preserves local_paths_json on existing items so machine-local download paths are never overwritten.
        """
        del_folders = deleted_folders or {}
        del_items = deleted_items or {}
        stats = {
            "folders_added": 0,
            "folders_deleted": 0,
            "items_added": 0,
            "items_updated": 0,
            "items_deleted": 0,
        }
        removed_cover_urls: list[str] = []

        with self._conn:
            # 1. Apply folder tombstones where deletion is newer than the local folder timestamp.
            for folder_name, deleted_at in del_folders.items():
                clean = _clean_text(folder_name)
                if not clean or not deleted_at:
                    continue
                row = self._conn.execute("SELECT id, updated_at FROM folders WHERE name = ?", (clean,)).fetchone()
                if row is not None and str(deleted_at) > str(row["updated_at"] or ""):
                    folder_id = int(row["id"])
                    affected = [
                        int(r["id"])
                        for r in self._conn.execute("SELECT id FROM items WHERE folder_id = ?", (folder_id,)).fetchall()
                    ]
                    self._conn.execute("DELETE FROM folders WHERE id = ?", (folder_id,))
                    for item_id in affected:
                        self._sync_fts_row(item_id)
                    stats["folders_deleted"] += 1

            # 2. Upsert remote folders unless superseded by a newer tombstone.
            for raw_folder in folders:
                if not isinstance(raw_folder, dict):
                    continue
                name = _clean_text(raw_folder.get("name"))
                if not name:
                    continue
                updated_at = _clean_text(raw_folder.get("updated_at")) or _utc_now()
                created_at = _clean_text(raw_folder.get("created_at")) or updated_at
                tombstone = del_folders.get(name, "")
                if tombstone and tombstone > updated_at:
                    continue
                existing = self._conn.execute("SELECT id, updated_at, is_default FROM folders WHERE name = ?", (name,)).fetchone()
                if existing is None:
                    self._conn.execute(
                        "INSERT INTO folders (name, is_default, created_at, updated_at) VALUES (?, ?, ?, ?)",
                        (name, 1 if raw_folder.get("is_default") else 0, created_at, updated_at),
                    )
                    stats["folders_added"] += 1
                elif updated_at > str(existing["updated_at"] or ""):
                    self._conn.execute(
                        "UPDATE folders SET is_default = ?, updated_at = ? WHERE id = ?",
                        (1 if raw_folder.get("is_default") else 0, updated_at, int(existing["id"])),
                    )

            # 3. Apply item tombstones where deletion is newer than the local item timestamp.
            for url, deleted_at in del_items.items():
                clean_url = _clean_text(url)
                if not clean_url or not deleted_at:
                    continue
                row = self._conn.execute(
                    "SELECT id, updated_at, canonical_url FROM items WHERE canonical_url = ?",
                    (clean_url,),
                ).fetchone()
                if row is not None and str(deleted_at) > str(row["updated_at"] or ""):
                    item_id = int(row["id"])
                    self._conn.execute("DELETE FROM items WHERE id = ?", (item_id,))
                    self._sync_fts_row(item_id)
                    removed_cover_urls.append(str(row["canonical_url"]))
                    stats["items_deleted"] += 1

            # 4. Merge remote items (insert missing or LWW update while preserving local_paths_json).
            for raw_item in items:
                if not isinstance(raw_item, dict):
                    continue
                canonical_url = _clean_text(raw_item.get("canonical_url"))
                if not canonical_url:
                    continue
                updated_at = _clean_text(raw_item.get("updated_at")) or _utc_now()
                created_at = _clean_text(raw_item.get("created_at")) or updated_at
                tombstone = del_items.get(canonical_url, "")
                if tombstone and tombstone > updated_at:
                    continue

                status = _clean_text(raw_item.get("status")) or "parsed"
                if status not in VALID_STATUSES:
                    status = "parsed"
                site = _clean_text(raw_item.get("site"))
                media_type = _clean_text(raw_item.get("media_type")) or "video"
                original_title = _clean_text(raw_item.get("original_title"))
                display_title_raw = raw_item.get("display_title")
                display_title = _clean_text(display_title_raw) if display_title_raw is not None else None
                if display_title == "":
                    display_title = None
                author = _clean_text(raw_item.get("author"))
                media_id_raw = raw_item.get("media_id")
                media_id = _clean_text(media_id_raw) if media_id_raw is not None else None
                if media_id == "":
                    media_id = None
                duration_raw = raw_item.get("duration_seconds")
                duration_seconds = float(duration_raw) if isinstance(duration_raw, (int, float)) else None
                filesize_raw = raw_item.get("filesize_bytes")
                filesize_bytes = int(filesize_raw) if isinstance(filesize_raw, int) else None
                quality_summary = _clean_text(raw_item.get("quality_summary"))
                notes = _clean_text(raw_item.get("notes"))
                raw_tags = raw_item.get("tags")
                tags_list = [str(t).strip() for t in raw_tags if str(t).strip()] if isinstance(raw_tags, list) else []
                raw_meta = raw_item.get("metadata")
                meta_dict = dict(raw_meta) if isinstance(raw_meta, dict) else {}
                downloaded_at_raw = raw_item.get("downloaded_at")
                downloaded_at = _clean_text(downloaded_at_raw) if downloaded_at_raw else None

                folder_name = _clean_text(raw_item.get("folder_name"))
                folder_id: int | None = None
                if folder_name:
                    folder_tombstone = del_folders.get(folder_name, "")
                    if not (folder_tombstone and folder_tombstone > updated_at):
                        folder_id = self._get_or_create_folder_id(folder_name, is_default=False)

                existing = self._conn.execute(
                    "SELECT * FROM items WHERE canonical_url = ?",
                    (canonical_url,),
                ).fetchone()
                if existing is None:
                    cur = self._conn.execute(
                        """
                        INSERT INTO items (
                            canonical_url, media_id, site, media_type, original_title,
                            display_title, author, status, folder_id, local_paths_json,
                            duration_seconds, filesize_bytes, quality_summary, notes,
                            tags_json, metadata_json, created_at, updated_at, downloaded_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            canonical_url,
                            media_id,
                            site,
                            media_type,
                            original_title,
                            display_title,
                            author,
                            status,
                            folder_id,
                            "[]",
                            duration_seconds,
                            filesize_bytes,
                            quality_summary,
                            notes,
                            json.dumps(tags_list, ensure_ascii=False),
                            json.dumps(meta_dict, ensure_ascii=False, sort_keys=True),
                            created_at,
                            updated_at,
                            downloaded_at,
                        ),
                    )
                    self._sync_fts_row(int(cur.lastrowid))
                    stats["items_added"] += 1
                elif updated_at > str(existing["updated_at"] or ""):
                    merged_status = "completed" if existing["status"] == "completed" and status == "parsed" else status
                    merged_downloaded_at = downloaded_at or existing["downloaded_at"]
                    merged_original = original_title or str(existing["original_title"] or "")
                    merged_author = author or str(existing["author"] or "")
                    merged_site = site or str(existing["site"] or "")
                    merged_media_id = media_id or existing["media_id"]
                    merged_duration = duration_seconds if duration_seconds is not None else existing["duration_seconds"]
                    merged_filesize = filesize_bytes if filesize_bytes is not None else existing["filesize_bytes"]
                    merged_quality = quality_summary or str(existing["quality_summary"] or "")
                    existing_meta: dict[str, Any] = {}
                    try:
                        parsed_meta = json.loads(existing["metadata_json"] or "{}")
                        if isinstance(parsed_meta, dict):
                            existing_meta = parsed_meta
                    except ValueError:
                        pass
                    existing_meta.update(meta_dict)
                    item_id = int(existing["id"])
                    self._conn.execute(
                        """
                        UPDATE items SET
                            media_id = ?,
                            site = ?,
                            media_type = ?,
                            original_title = ?,
                            display_title = ?,
                            author = ?,
                            status = ?,
                            folder_id = ?,
                            duration_seconds = ?,
                            filesize_bytes = ?,
                            quality_summary = ?,
                            notes = ?,
                            tags_json = ?,
                            metadata_json = ?,
                            updated_at = ?,
                            downloaded_at = ?
                        WHERE id = ?
                        """,
                        (
                            merged_media_id,
                            merged_site,
                            media_type or str(existing["media_type"] or "video"),
                            merged_original,
                            display_title,
                            merged_author,
                            merged_status,
                            folder_id,
                            merged_duration,
                            merged_filesize,
                            merged_quality,
                            notes,
                            json.dumps(tags_list, ensure_ascii=False),
                            json.dumps(existing_meta, ensure_ascii=False, sort_keys=True),
                            updated_at,
                            merged_downloaded_at,
                            item_id,
                        ),
                    )
                    self._sync_fts_row(item_id)
                    stats["items_updated"] += 1

        for url in removed_cover_urls:
            still_present = self._conn.execute(
                "SELECT 1 FROM items WHERE canonical_url = ? LIMIT 1", (url,)
            ).fetchone()
            if still_present is not None:
                continue
            cover = self._existing_cover(url)
            if cover:
                try:
                    Path(cover).unlink(missing_ok=True)
                except OSError:
                    pass
        return stats
