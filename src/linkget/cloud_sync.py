"""iCloud Drive / folder-backed multi-Mac cloud sync for LinkGet (library, preferences, E2E-encrypted accounts).

Design principles:
- Never sync live SQLite files directly: each Mac writes only to its own device folder under
  ``<sync_root>/devices/<device_id>/`` using atomic temp-file replacement, and deterministically
  merges all peers' snapshots into its local state.
- Machine-specific absolute paths (local_paths, cliPathOverride, defaultFolderPath,
  gdrive_client_secret, launchAtLogin, proxyOverride) are strictly excluded from sync.
- Account credentials (sessions/*.txt, secure_sessions/*.lgk, pan-state/*) are NEVER written in
  plaintext to the sync directory. They are encrypted with AES-256-GCM (or stdlib AEAD fallback)
  using a 32-byte key derived via PBKDF2-HMAC-SHA256 from the user's sync passphrase, stored in
  each Mac's local Keychain-backed SecretStore under ``cloud_sync_key``.
"""
from __future__ import annotations

import base64
from contextlib import contextmanager
from datetime import datetime, timezone
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import socket
import sys
import tempfile
from typing import Any

if __package__:
    from . import accounts, library_db, secure_store
    from .version import VERSION
else:
    import accounts, library_db, secure_store  # type: ignore[no-redef]
    from version import VERSION  # type: ignore[no-redef]

SYNC_SCHEMA_VERSION = 1
SYNC_KEY_SECRET_NAME = "cloud_sync_key"
SYNC_VAULT_MAGIC = b"LGV1"
SYNC_KEYCHECK_PLAINTEXT = b"linkget-cloud-sync-v1-ok"
SYNC_KEYCHECK_AAD = b"linkget-cloud-sync:keycheck:v1"
PBKDF2_ITERATIONS = 600_000
MAX_JSON_BYTES = 16 * 1024 * 1024
MAX_COVER_BYTES = 512 * 1024
MAX_CREDENTIAL_BYTES = 2 * 1024 * 1024
MAX_PAN_STATE_FILES = 64

_DEVICE_ID_RE = re.compile(r"^[a-f0-9]{16,64}$")
_SAFE_FILENAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_COVER_KEY_RE = re.compile(r"^[a-f0-9]{64}$")

PORTABLE_MENUBAR_KEYS: frozenset[str] = frozenset({
    "clipboardWatchEnabled",
    "hotkeyEnabled",
    "hotkey",
    "notificationsEnabled",
    "completionSoundEnabled",
    "soundName",
    "defaultDestination",
    "defaultSubfolder",
    "defaultQuality",
    "language",
    "theme",
    "hasCompletedOnboarding",
})

_ALLOWED_MENUBAR_ENUMS: dict[str, frozenset[str]] = {
    "defaultDestination": frozenset({"photos"}),  # Never sync "folder" without machine-local defaultFolderPath
    "defaultSubfolder": frozenset({"none", "site", "date", "author"}),
    "defaultQuality": frozenset({"best", "1080p", "720p", "480p", "audio"}),
    "language": frozenset({"system", "zh", "en"}),
    "theme": frozenset({"system", "light", "dark"}),
}

PORTABLE_CLI_PREF_KEYS: frozenset[str] = frozenset({
    "browser",
    "reader_browser",
    "x_article_photos",
    "article_photos",
    "blocked",
})


class CloudSyncError(RuntimeError):
    """Base error for LinkGet cloud sync."""


class SyncPassphraseError(CloudSyncError):
    """Raised when the sync passphrase is missing or does not match the cloud vault."""


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def data_root() -> Path:
    return accounts.directory().parent


def default_icloud_drive_root(home: Path | None = None) -> Path:
    base = home if home is not None else Path.home()
    return base / "Library" / "Mobile Documents" / "com~apple~CloudDocs"


def default_sync_dir(home: Path | None = None, env: dict[str, str] | None = None) -> Path:
    env_map = os.environ if env is None else env
    override = (env_map.get("LINKGET_SYNC_DIR") or "").strip()
    if override:
        return Path(override).expanduser()
    return default_icloud_drive_root(home) / "LinkGet"


def icloud_drive_available(home: Path | None = None) -> bool:
    if sys.platform != "darwin":
        return False
    root = default_icloud_drive_root(home)
    try:
        return root.is_dir() and not root.is_symlink()
    except OSError:
        return False


def _state_path(root: Path | None = None) -> Path:
    return (root or data_root()) / "sync-state.json"


def _lock_path(root: Path | None = None) -> Path:
    return (root or data_root()) / ".sync.lock"


@contextmanager
def _sync_lock(root: Path | None = None):
    target = _lock_path(root)
    target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd = os.open(target, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)


def _ensure_private_dir(path: Path, *, mode: int = 0o700) -> Path:
    if path.is_symlink():
        raise CloudSyncError(f"Refusing symlink directory: {path}")
    if path.exists() and not path.is_dir():
        raise CloudSyncError(f"Expected directory, found file: {path}")
    path.mkdir(parents=True, exist_ok=True, mode=mode)
    if path.is_symlink():
        raise CloudSyncError(f"Refusing symlink directory: {path}")
    return path


def _atomic_write_bytes(path: Path, payload: bytes, *, mode: int = 0o600) -> None:
    if path.is_symlink():
        raise CloudSyncError(f"Refusing to write through symlink: {path}")
    _ensure_private_dir(path.parent, mode=0o700)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    tmp = Path(tmp_name)
    try:
        os.fchmod(fd, mode)
        with os.fdopen(fd, "wb") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)
    except Exception:
        tmp.unlink(missing_ok=True)
        raise


def _exclusive_create_bytes(path: Path, payload: bytes, *, mode: int = 0o600) -> bool:
    """Create a new file exclusively via O_EXCL; returns False if the file already exists."""
    if path.is_symlink():
        raise CloudSyncError(f"Refusing to write through symlink: {path}")
    _ensure_private_dir(path.parent, mode=0o700)
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, mode)
    except FileExistsError:
        return False
    try:
        os.fchmod(fd, mode)
        with os.fdopen(fd, "wb") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        return True
    except Exception:
        path.unlink(missing_ok=True)
        raise


def _atomic_write_json(path: Path, payload: dict[str, Any], *, mode: int = 0o600) -> None:
    raw = (json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")
    _atomic_write_bytes(path, raw, mode=mode)


def _read_json_safe(path: Path, *, max_bytes: int = MAX_JSON_BYTES) -> dict[str, Any] | None:
    try:
        if path.is_symlink() or not path.is_file():
            return None
        if path.stat().st_size > max_bytes:
            return None
        parsed = json.loads(path.read_text(encoding="utf-8"))
        return parsed if isinstance(parsed, dict) else None
    except (OSError, ValueError):
        return None


def _read_bytes_strict(path: Path, *, max_bytes: int = MAX_CREDENTIAL_BYTES) -> tuple[str, bytes | None]:
    """Distinguish ('missing', None) from ('error', None) and ('ok', bytes)."""
    try:
        if path.is_symlink():
            return "error", None
        if not path.exists():
            return "missing", None
        if not path.is_file():
            return "error", None
        if path.stat().st_size > max_bytes:
            return "error", None
        return "ok", path.read_bytes()
    except OSError:
        return "error", None


def _read_bytes_safe(path: Path, *, max_bytes: int = MAX_CREDENTIAL_BYTES) -> bytes | None:
    status, data = _read_bytes_strict(path, max_bytes=max_bytes)
    return data if status == "ok" else None


def _default_state(home: Path | None = None) -> dict[str, Any]:
    return {
        "schema_version": SYNC_SCHEMA_VERSION,
        "enabled": False,
        "sync_dir": str(default_sync_dir(home)),
        "device_id": secrets.token_hex(16),
        "device_name": socket.gethostname() or "Mac",
        "sync_library": True,
        "sync_preferences": True,
        "sync_accounts": True,
        "last_sync_at": None,
        "last_error": None,
        "library_db_identity": None,
        "pref_timestamps": {},
        "last_prefs": {},
        "known_items": [],
        "known_folders": [],
        "known_accounts": [],
        "deleted_items": {},
        "deleted_folders": {},
        "deleted_accounts": {},
    }


def load_state(root: Path | None = None) -> dict[str, Any]:
    app_root = root or data_root()
    path = _state_path(app_root)
    existing = _read_json_safe(path)
    state = _default_state()
    if existing:
        state.update(existing)
    if not isinstance(state.get("device_id"), str) or not _DEVICE_ID_RE.fullmatch(state["device_id"]):
        state["device_id"] = secrets.token_hex(16)
    if not state.get("sync_dir"):
        state["sync_dir"] = str(default_sync_dir())
    for dict_key in ("pref_timestamps", "last_prefs", "deleted_items", "deleted_folders", "deleted_accounts"):
        if not isinstance(state.get(dict_key), dict):
            state[dict_key] = {}
    for list_key in ("known_items", "known_folders", "known_accounts"):
        if not isinstance(state.get(list_key), list):
            state[list_key] = []
    return state


def save_state(state: dict[str, Any], root: Path | None = None) -> None:
    app_root = root or data_root()
    _atomic_write_json(_state_path(app_root), state, mode=0o600)


def _secret_store(root: Path | None = None, *, key_provider=None) -> secure_store.SecretStore:
    app_root = root or data_root()
    return secure_store.SecretStore(app_root / "secure_sessions", key_provider=key_provider)


def _derive_sync_key(passphrase: str, salt: bytes) -> bytes:
    cleaned = passphrase.encode("utf-8")
    if not cleaned:
        raise SyncPassphraseError("Sync passphrase cannot be empty.")
    return hashlib.pbkdf2_hmac("sha256", cleaned, salt, PBKDF2_ITERATIONS, dklen=secure_store.KEY_BYTES)


def _validate_sync_dir(sync_dir: Path, *, create: bool = False) -> Path:
    expanded = sync_dir.expanduser()
    if expanded.is_symlink():
        raise CloudSyncError(f"Refusing symlink sync directory: {expanded}")
    if expanded.exists() and not expanded.is_dir():
        raise CloudSyncError(f"Sync path is not a directory: {expanded}")
    # Never fabricate ~/Library/Mobile Documents/com~apple~CloudDocs when iCloud Drive is unavailable.
    icloud_root = default_icloud_drive_root()
    try:
        is_under_icloud = expanded == icloud_root or icloud_root in expanded.parents
    except OSError:
        is_under_icloud = False
    if create and is_under_icloud and (not icloud_root.is_dir() or icloud_root.is_symlink()):
        raise CloudSyncError(
            "iCloud Drive is not available on this Mac. Enable iCloud Drive in System Settings or pass --dir PATH."
        )
    if create:
        _ensure_private_dir(expanded, mode=0o700)
        _ensure_private_dir(expanded / "devices", mode=0o700)
        _ensure_private_dir(expanded / "covers", mode=0o700)
        fmt_path = expanded / "format.json"
        if not fmt_path.exists():
            _atomic_write_json(fmt_path, {"schema_version": SYNC_SCHEMA_VERSION, "app": "linkget"}, mode=0o644)
    return expanded.resolve() if expanded.exists() else expanded.absolute()


def _vault_has_peer_accounts(sync_dir: Path) -> bool:
    devices_dir = sync_dir / "devices"
    if not devices_dir.is_dir() or devices_dir.is_symlink():
        return False
    for child in devices_dir.iterdir():
        if child.is_dir() and not child.is_symlink() and _DEVICE_ID_RE.fullmatch(child.name):
            if (child / "accounts.enc").exists():
                return True
    return False


def _read_single_file_vault(sync_dir: Path) -> tuple[str, bytes | None, bytes | None]:
    """Read atomic single-file vault (vault.bin = b'LGV1' + 32B salt + AEAD blob).

    Returns ('ok', salt, keycheck_blob), ('missing', None, None), or ('error', None, None).
    """
    vault_path = sync_dir / "vault.bin"
    status, data = _read_bytes_strict(vault_path, max_bytes=4096)
    if status != "ok" or data is None:
        return status, None, None
    if len(data) <= len(SYNC_VAULT_MAGIC) + 32 or not data.startswith(SYNC_VAULT_MAGIC):
        return "error", None, None
    salt = data[len(SYNC_VAULT_MAGIC):len(SYNC_VAULT_MAGIC) + 32]
    kc_blob = data[len(SYNC_VAULT_MAGIC) + 32:]
    return "ok", salt, kc_blob


def _read_legacy_vault(sync_dir: Path) -> tuple[str, bytes | None, bytes | None]:
    """Backward-compatible reader for split salt.bin + keycheck.enc vaults."""
    salt_status, salt = _read_bytes_strict(sync_dir / "salt.bin", max_bytes=128)
    kc_status, kc = _read_bytes_strict(sync_dir / "keycheck.enc", max_bytes=4096)
    if salt_status == "missing" and kc_status == "missing":
        return "missing", None, None
    if salt_status == "ok" and kc_status == "ok" and salt is not None and kc is not None and len(salt) == 32:
        return "ok", salt, kc
    return "error", None, None


def set_passphrase(
    passphrase: str,
    *,
    sync_dir: Path | str | None = None,
    root: Path | None = None,
    key_provider=None,
) -> dict[str, Any]:
    """Configure or verify the E2E account-sync passphrase using a single atomic vault.bin file."""
    if not isinstance(passphrase, str) or len(passphrase.strip()) < 6:
        raise SyncPassphraseError("Sync passphrase must be at least 6 characters long.")
    app_root = root or data_root()
    with _sync_lock(app_root):
        state = load_state(app_root)
        target_dir = _validate_sync_dir(
            Path(sync_dir) if sync_dir is not None else Path(state["sync_dir"]),
            create=True,
        )
        v_status, v_salt, v_kc = _read_single_file_vault(target_dir)
        if v_status == "error":
            raise CloudSyncError("Cloud sync vault.bin is unreadable or corrupted; refusing to overwrite.")

        if v_status == "ok" and v_salt is not None and v_kc is not None:
            derived = _derive_sync_key(passphrase, v_salt)
            try:
                plain = secure_store.decrypt_bytes(derived, v_kc, aad=SYNC_KEYCHECK_AAD + v_salt)
            except secure_store.SecretIntegrityError as exc:
                raise SyncPassphraseError(
                    "Sync passphrase does not match the existing cloud sync vault."
                ) from exc
            if plain != SYNC_KEYCHECK_PLAINTEXT:
                raise SyncPassphraseError("Sync passphrase verification failed.")
            vault_mode = "verified_existing"
        else:
            leg_status, leg_salt, leg_kc = _read_legacy_vault(target_dir)
            if leg_status == "error":
                raise CloudSyncError(
                    "Existing cloud sync vault is incomplete or unreadable (wait for iCloud Drive to finish syncing)."
                )
            if leg_status == "ok" and leg_salt is not None and leg_kc is not None:
                derived = _derive_sync_key(passphrase, leg_salt)
                try:
                    plain = secure_store.decrypt_bytes(derived, leg_kc, aad=SYNC_KEYCHECK_AAD)
                except secure_store.SecretIntegrityError as exc:
                    raise SyncPassphraseError(
                        "Sync passphrase does not match the existing cloud sync vault."
                    ) from exc
                if plain != SYNC_KEYCHECK_PLAINTEXT:
                    raise SyncPassphraseError("Sync passphrase verification failed.")
                vault_mode = "verified_existing"
            else:
                if _vault_has_peer_accounts(target_dir):
                    raise CloudSyncError(
                        "Encrypted peer account data already exists, but vault.bin is not downloaded yet. "
                        "Wait for iCloud Drive to finish syncing and retry."
                    )
                salt = secrets.token_bytes(32)
                derived = _derive_sync_key(passphrase, salt)
                kc_blob = secure_store.encrypt_bytes(derived, SYNC_KEYCHECK_PLAINTEXT, aad=SYNC_KEYCHECK_AAD + salt)
                vault_bytes = SYNC_VAULT_MAGIC + salt + kc_blob
                created = _exclusive_create_bytes(target_dir / "vault.bin", vault_bytes, mode=0o600)
                # Re-read vault.bin to confirm identity (handles concurrent initialization cleanly).
                v2_status, v2_salt, v2_kc = _read_single_file_vault(target_dir)
                if v2_status != "ok" or v2_salt is None or v2_kc is None:
                    raise CloudSyncError("Failed to verify newly created vault.bin.")
                verify_key = _derive_sync_key(passphrase, v2_salt)
                try:
                    plain = secure_store.decrypt_bytes(verify_key, v2_kc, aad=SYNC_KEYCHECK_AAD + v2_salt)
                except secure_store.SecretIntegrityError as exc:
                    raise SyncPassphraseError(
                        "Another Mac initialized the cloud vault concurrently with a different passphrase."
                    ) from exc
                if plain != SYNC_KEYCHECK_PLAINTEXT:
                    raise SyncPassphraseError("Sync passphrase verification failed.")
                derived = verify_key
                vault_mode = "initialized_new" if created else "verified_existing"

        store = _secret_store(app_root, key_provider=key_provider)
        store.save_secret(SYNC_KEY_SECRET_NAME, derived)
        state["sync_dir"] = str(target_dir)
        save_state(state, app_root)
        return {
            "ok": True,
            "vault_mode": vault_mode,
            "sync_dir": str(target_dir),
            "key_configured": True,
        }


def has_sync_key(root: Path | None = None, *, key_provider=None) -> bool:
    app_root = root or data_root()
    if key_provider is not None:
        store = _secret_store(app_root, key_provider=key_provider)
        try:
            return SYNC_KEY_SECRET_NAME in store.list_secrets()
        except Exception:
            return False
    # Fast file-existence check avoids touching macOS Keychain during read-only status/doctor calls.
    sec_file = app_root / "secure_sessions" / f"{SYNC_KEY_SECRET_NAME}.lgk"
    try:
        return sec_file.is_file() and not sec_file.is_symlink()
    except OSError:
        return False


def _load_sync_key(root: Path | None = None, *, key_provider=None) -> bytes | None:
    store = _secret_store(root, key_provider=key_provider)
    try:
        key = store.load_secret(SYNC_KEY_SECRET_NAME)
        return key if (key is not None and len(key) == secure_store.KEY_BYTES) else None
    except Exception:
        return None


def clear_passphrase(*, root: Path | None = None, key_provider=None) -> dict[str, Any]:
    app_root = root or data_root()
    store = _secret_store(app_root, key_provider=key_provider)
    removed = store.delete_secret(SYNC_KEY_SECRET_NAME)
    return {"ok": True, "removed": bool(removed)}


def _is_valid_portable_menubar_value(key: str, value: Any) -> bool:
    if key in _ALLOWED_MENUBAR_ENUMS:
        return isinstance(value, str) and value in _ALLOWED_MENUBAR_ENUMS[key]
    if key in {"clipboardWatchEnabled", "hotkeyEnabled", "notificationsEnabled", "completionSoundEnabled", "hasCompletedOnboarding"}:
        return isinstance(value, bool)
    if key == "soundName":
        return isinstance(value, str) and len(value) <= 64
    if key == "hotkey":
        return isinstance(value, dict) and isinstance(value.get("keyCode"), int) and isinstance(value.get("modifiers"), int)
    return False


def _extract_portable_prefs(app_root: Path) -> dict[str, Any]:
    portable: dict[str, Any] = {}
    menubar_data = _read_json_safe(app_root / "menubar-settings.json")
    if menubar_data:
        for key in PORTABLE_MENUBAR_KEYS:
            if key in menubar_data and _is_valid_portable_menubar_value(key, menubar_data[key]):
                portable[f"menubar.{key}"] = menubar_data[key]
    cli_data = _read_json_safe(app_root / "preferences.json")
    if cli_data:
        for key in PORTABLE_CLI_PREF_KEYS:
            if key in cli_data:
                portable[f"cli.{key}"] = cli_data[key]
        dest = cli_data.get("destination")
        if isinstance(dest, dict) and dest.get("mode") in {"photos", "cwd"}:
            portable["cli.destination_mode"] = dest["mode"]
    return portable


def _apply_portable_prefs(app_root: Path, merged_values: dict[str, Any]) -> int:
    menubar_updates: dict[str, Any] = {}
    cli_updates: dict[str, Any] = {}
    dest_mode: str | None = None
    for full_key, val in merged_values.items():
        if full_key.startswith("menubar."):
            key = full_key[len("menubar."):]
            if key in PORTABLE_MENUBAR_KEYS and _is_valid_portable_menubar_value(key, val):
                menubar_updates[key] = val
        elif full_key == "cli.destination_mode":
            if val in {"photos", "cwd"}:
                dest_mode = str(val)
        elif full_key.startswith("cli."):
            key = full_key[len("cli."):]
            if key in PORTABLE_CLI_PREF_KEYS:
                cli_updates[key] = val

    changed = 0
    if menubar_updates:
        mb_path = app_root / "menubar-settings.json"
        current_mb = _read_json_safe(mb_path) or {}
        mb_dirty = False
        for k, v in menubar_updates.items():
            # Keep machine-local folder destination intact if this Mac explicitly configured a folder path.
            if k == "defaultDestination" and current_mb.get("defaultDestination") == "folder" and current_mb.get("defaultFolderPath"):
                continue
            if current_mb.get(k) != v:
                current_mb[k] = v
                mb_dirty = True
                changed += 1
        if mb_dirty:
            _atomic_write_json(mb_path, current_mb, mode=0o600)

    if cli_updates or dest_mode is not None:
        cli_path = app_root / "preferences.json"
        current_cli = _read_json_safe(cli_path) or {}
        cli_dirty = False
        for k, v in cli_updates.items():
            if current_cli.get(k) != v:
                current_cli[k] = v
                cli_dirty = True
                changed += 1
        if dest_mode is not None:
            current_dest = current_cli.get("destination")
            if not isinstance(current_dest, dict) or current_dest.get("mode") in {None, "photos", "cwd"}:
                if current_dest != {"mode": dest_mode}:
                    current_cli["destination"] = {"mode": dest_mode}
                    cli_dirty = True
                    changed += 1
        if cli_dirty:
            _atomic_write_json(cli_path, current_cli, mode=0o600)

    return changed


def _collect_local_accounts(
    app_root: Path,
    *,
    key_provider=None,
) -> tuple[dict[str, dict[str, Any]], set[str], bool]:
    """Collect local sessions/*.txt, secure_sessions/*.lgk, and pan-state/* files.

    Returns (entries, skipped_keys, incomplete_collection). Any skipped key or incomplete
    collection MUST NOT produce deletion tombstones so transient read/Keychain errors never
    wipe valid credentials on peer Macs.
    """
    entries: dict[str, dict[str, Any]] = {}
    skipped: set[str] = set()
    incomplete = False

    sessions_dir = app_root / "sessions"
    if sessions_dir.is_symlink():
        incomplete = True
    elif sessions_dir.is_dir():
        try:
            session_children = sorted(sessions_dir.iterdir())
        except OSError:
            incomplete = True
            session_children = []
        for entry in session_children:
            if not _SAFE_FILENAME_RE.fullmatch(entry.name) or not entry.name.endswith(".txt"):
                continue
            key = f"session:{entry.name}"
            status, raw = _read_bytes_strict(entry, max_bytes=MAX_CREDENTIAL_BYTES)
            if status != "ok" or raw is None:
                skipped.add(key)
                continue
            try:
                mtime_ns = int(entry.stat().st_mtime_ns)
            except OSError:
                skipped.add(key)
                continue
            entries[key] = {
                "kind": "session",
                "name": entry.name,
                "mtime_ns": mtime_ns,
                "content_b64": base64.b64encode(raw).decode("ascii"),
            }

    store = _secret_store(app_root, key_provider=key_provider)
    sec_dir = app_root / "secure_sessions"
    if sec_dir.is_symlink():
        incomplete = True
    elif sec_dir.is_dir():
        try:
            secret_names = store.list_secrets()
        except Exception:
            incomplete = True
            secret_names = []
        for secret_name in secret_names:
            if secret_name == SYNC_KEY_SECRET_NAME:
                continue
            key = f"secret:{secret_name}"
            sec_file = sec_dir / f"{secret_name}.lgk"
            try:
                if sec_file.is_symlink() or not sec_file.is_file():
                    skipped.add(key)
                    continue
                mtime_ns = int(sec_file.stat().st_mtime_ns)
                plaintext = store.load_secret(secret_name)
                if plaintext is None or len(plaintext) > MAX_CREDENTIAL_BYTES:
                    skipped.add(key)
                    continue
            except Exception:
                skipped.add(key)
                continue
            entries[key] = {
                "kind": "secret",
                "name": secret_name,
                "mtime_ns": mtime_ns,
                "content_b64": base64.b64encode(plaintext).decode("ascii"),
            }

    pan_dir = app_root / "pan-state"
    if pan_dir.is_symlink():
        incomplete = True
    elif pan_dir.is_dir():
        count = 0
        for root_dir, dirnames, filenames in os.walk(pan_dir):
            clean_dirs = []
            for d in sorted(dirnames):
                if (Path(root_dir) / d).is_symlink():
                    incomplete = True
                else:
                    clean_dirs.append(d)
            dirnames[:] = clean_dirs
            for fname in sorted(filenames):
                if fname.startswith(".") or fname.endswith(".lock") or fname.endswith(".tmp"):
                    continue
                if count >= MAX_PAN_STATE_FILES:
                    incomplete = True
                    break
                fpath = Path(root_dir) / fname
                rel = fpath.relative_to(pan_dir).as_posix()
                if ".." in rel.split("/"):
                    continue
                key = f"pan:{rel}"
                status, raw = _read_bytes_strict(fpath, max_bytes=MAX_CREDENTIAL_BYTES)
                if status != "ok" or raw is None:
                    skipped.add(key)
                    continue
                try:
                    mtime_ns = int(fpath.stat().st_mtime_ns)
                except OSError:
                    skipped.add(key)
                    continue
                entries[key] = {
                    "kind": "pan",
                    "name": rel,
                    "mtime_ns": mtime_ns,
                    "content_b64": base64.b64encode(raw).decode("ascii"),
                }
                count += 1
    return entries, skipped, incomplete


def _parse_mtime_ns(raw: Any) -> int | None:
    try:
        val = int(raw)
    except (TypeError, ValueError):
        return None
    if val <= 0 or val > 4_102_444_800_000_000_000:  # Year 2100 upper bound
        return None
    return val


def _apply_merged_accounts(
    app_root: Path,
    local_entries: dict[str, dict[str, Any]],
    remote_entries: dict[str, dict[str, Any]],
    deleted_accounts: dict[str, str],
    *,
    key_provider=None,
) -> dict[str, int]:
    stats = {"accounts_updated": 0, "accounts_deleted": 0}
    store = _secret_store(app_root, key_provider=key_provider)

    def _iso_to_ns(iso_ts: str) -> int:
        try:
            dt = datetime.fromisoformat(iso_ts.replace("Z", "+00:00"))
            return int(dt.timestamp() * 1_000_000_000)
        except ValueError:
            return 0

    def _safe_utime(path: Path, ns: int) -> None:
        try:
            os.utime(path, ns=(ns, ns))
        except OSError:
            pass

    # Apply deletions that are newer than local credential mtime.
    for key, deleted_at in deleted_accounts.items():
        del_ns = _iso_to_ns(deleted_at)
        local = local_entries.get(key)
        if local is None or del_ns <= int(local.get("mtime_ns") or 0):
            continue
        kind = local["kind"]
        name = local["name"]
        if kind == "session":
            sessions_root = app_root / "sessions"
            if sessions_root.is_symlink():
                continue
            target = sessions_root / name
            if target.is_file() and not target.is_symlink():
                target.unlink(missing_ok=True)
                stats["accounts_deleted"] += 1
        elif kind == "secret" and name != SYNC_KEY_SECRET_NAME:
            if store.delete_secret(name):
                stats["accounts_deleted"] += 1
        elif kind == "pan":
            pan_dir = app_root / "pan-state"
            if pan_dir.is_symlink() or not pan_dir.is_dir():
                continue
            pan_root = pan_dir.resolve()
            target = (pan_root / name).resolve()
            if pan_root in target.parents and target.is_file() and not target.is_symlink():
                target.unlink(missing_ok=True)
                stats["accounts_deleted"] += 1

    # Merge newer remote entries.
    for key, remote in remote_entries.items():
        remote_ns = _parse_mtime_ns(remote.get("mtime_ns"))
        if remote_ns is None:
            continue
        del_ns = _iso_to_ns(deleted_accounts.get(key, ""))
        if del_ns > remote_ns:
            continue
        local = local_entries.get(key)
        local_ns = int(local.get("mtime_ns") or 0) if local else 0
        if local is not None and local_ns >= remote_ns:
            continue
        try:
            raw = base64.b64decode(str(remote["content_b64"]).encode("ascii"), validate=True)
        except Exception:
            continue
        if len(raw) > MAX_CREDENTIAL_BYTES:
            continue
        kind = remote.get("kind")
        name = str(remote.get("name") or "")
        if kind == "session":
            if not _SAFE_FILENAME_RE.fullmatch(name) or not name.endswith(".txt"):
                continue
            sessions_dir = app_root / "sessions"
            if sessions_dir.is_symlink():
                continue
            target = sessions_dir / name
            _atomic_write_bytes(target, raw, mode=0o600)
            _safe_utime(target, remote_ns)
            stats["accounts_updated"] += 1
        elif kind == "secret":
            if name == SYNC_KEY_SECRET_NAME:
                continue
            try:
                store.save_secret(name, raw)
                sec_file = app_root / "secure_sessions" / f"{name}.lgk"
                if sec_file.is_file() and not sec_file.is_symlink():
                    _safe_utime(sec_file, remote_ns)
                stats["accounts_updated"] += 1
            except Exception:
                continue
        elif kind == "pan":
            parts = Path(name).parts
            if not parts or any(p in {"", ".", ".."} for p in parts):
                continue
            pan_dir = app_root / "pan-state"
            if pan_dir.is_symlink():
                continue
            _ensure_private_dir(pan_dir, mode=0o700)
            pan_root = pan_dir.resolve()
            target = (pan_root / name).resolve()
            if pan_root not in target.parents:
                continue
            # Reject any intermediate symlink between pan_dir and target.
            cursor = pan_dir
            symlink_found = False
            for part in parts[:-1]:
                cursor = cursor / part
                if cursor.is_symlink():
                    symlink_found = True
                    break
            if symlink_found:
                continue
            _atomic_write_bytes(target, raw, mode=0o600)
            _safe_utime(target, remote_ns)
            stats["accounts_updated"] += 1

    return stats


def _sync_covers(app_root: Path, sync_dir: Path, cover_keys: set[str]) -> dict[str, int]:
    local_covers = app_root / "covers"
    cloud_covers = sync_dir / "covers"
    if local_covers.is_symlink() or cloud_covers.is_symlink():
        return {"covers_pushed": 0, "covers_pulled": 0}
    pushed = 0
    pulled = 0

    for key in cover_keys:
        if not _COVER_KEY_RE.fullmatch(key):
            continue
        fname = f"{key}.jpg"
        local_file = local_covers / fname
        cloud_file = cloud_covers / fname
        local_exists = local_file.is_file() and not local_file.is_symlink()
        cloud_exists = cloud_file.is_file() and not cloud_file.is_symlink()
        if local_exists and not cloud_exists:
            data = _read_bytes_safe(local_file, max_bytes=MAX_COVER_BYTES)
            if data and data.startswith(b"\xff\xd8") and data.endswith(b"\xff\xd9"):
                _atomic_write_bytes(cloud_file, data, mode=0o644)
                pushed += 1
        elif cloud_exists and not local_exists:
            data = _read_bytes_safe(cloud_file, max_bytes=MAX_COVER_BYTES)
            if data and data.startswith(b"\xff\xd8") and data.endswith(b"\xff\xd9"):
                _atomic_write_bytes(local_file, data, mode=0o600)
                pulled += 1
    return {"covers_pushed": pushed, "covers_pulled": pulled}


def _list_peer_devices(sync_dir: Path) -> list[dict[str, Any]]:
    devices_dir = sync_dir / "devices"
    if not devices_dir.is_dir() or devices_dir.is_symlink():
        return []
    peers: list[dict[str, Any]] = []
    for child in sorted(devices_dir.iterdir()):
        if not child.is_dir() or child.is_symlink() or not _DEVICE_ID_RE.fullmatch(child.name):
            continue
        meta = _read_json_safe(child / "meta.json") or {}
        peers.append(
            {
                "device_id": child.name,
                "device_name": str(meta.get("device_name") or child.name[:8]),
                "updated_at": meta.get("updated_at"),
                "cli_version": meta.get("cli_version"),
                "has_library": (child / "library.json").is_file(),
                "has_preferences": (child / "preferences.json").is_file(),
                "has_accounts": (child / "accounts.enc").is_file(),
            }
        )
    return peers


def _merge_tombstones(base: dict[str, str], incoming: dict[str, Any]) -> dict[str, str]:
    merged = dict(base)
    if not isinstance(incoming, dict):
        return merged
    for key, ts in incoming.items():
        if not isinstance(key, str) or not isinstance(ts, str) or not ts:
            continue
        if ts > merged.get(key, ""):
            merged[key] = ts
    return merged


def sync_now(
    *,
    root: Path | None = None,
    sync_dir: Path | str | None = None,
    key_provider=None,
    force: bool = False,
) -> dict[str, Any]:
    """Perform one atomic bidirectional cloud sync cycle (pull/merge all peers, then push own snapshot)."""
    app_root = root or data_root()
    with _sync_lock(app_root):
        state = load_state(app_root)
        if not state.get("enabled") and not force:
            raise CloudSyncError("Cloud sync is not enabled. Run `linkget sync enable` first.")
        try:
            return _sync_now_locked(app_root, state, sync_dir=sync_dir, key_provider=key_provider)
        except Exception as exc:
            state["last_error"] = str(exc)
            try:
                save_state(state, app_root)
            except Exception:
                pass
            raise


def _sync_now_locked(
    app_root: Path,
    state: dict[str, Any],
    *,
    sync_dir: Path | str | None = None,
    key_provider=None,
) -> dict[str, Any]:
        target_dir = _validate_sync_dir(
            Path(sync_dir) if sync_dir is not None else Path(state["sync_dir"]),
            create=True,
        )
        now = _utc_now()
        device_id = str(state["device_id"])
        own_dir = _ensure_private_dir(target_dir / "devices" / device_id, mode=0o700)

        warnings: list[str] = []
        library_stats = {
            "folders_added": 0,
            "folders_deleted": 0,
            "items_added": 0,
            "items_updated": 0,
            "items_deleted": 0,
            "covers_pushed": 0,
            "covers_pulled": 0,
        }
        prefs_updated = 0
        account_stats = {
            "accounts_synced": False,
            "accounts_updated": 0,
            "accounts_deleted": 0,
            "accounts_pushed": 0,
        }

        devices_dir = target_dir / "devices"
        peer_dirs = [
            child
            for child in sorted(devices_dir.iterdir())
            if child.is_dir() and not child.is_symlink() and _DEVICE_ID_RE.fullmatch(child.name) and child.name != device_id
        ]

        # --- 1. Library sync ---
        if state.get("sync_library", True):
            db_path = app_root / "library.db"
            db = library_db.LibraryDB(db_path)
            try:
                current_db_id = db.db_identity()
                same_db_instance = bool(current_db_id and state.get("library_db_identity") == current_db_id)
                local_snap = db.export_sync_snapshot()
                current_item_urls = {it["canonical_url"] for it in local_snap["items"]}
                current_folder_names = {fl["name"] for fl in local_snap["folders"]}

                deleted_items = dict(state.get("deleted_items") or {})
                deleted_folders = dict(state.get("deleted_folders") or {})

                # Only infer deletions when library.db is the same database instance seen at last sync.
                # If library.db was deleted and recreated (even if `linkget history` opened it first),
                # skip deletion inference and restore from peers instead of wiping them.
                if same_db_instance:
                    for prev_url in state.get("known_items") or []:
                        if prev_url not in current_item_urls:
                            deleted_items[prev_url] = max(deleted_items.get(prev_url, ""), now)
                    for prev_folder in state.get("known_folders") or []:
                        if prev_folder not in current_folder_names:
                            deleted_folders[prev_folder] = max(deleted_folders.get(prev_folder, ""), now)

                remote_folders: list[dict[str, Any]] = []
                remote_items: list[dict[str, Any]] = []
                for pdir in peer_dirs:
                    psnap = _read_json_safe(pdir / "library.json")
                    if not psnap:
                        continue
                    deleted_items = _merge_tombstones(deleted_items, psnap.get("deleted_items") or {})
                    deleted_folders = _merge_tombstones(deleted_folders, psnap.get("deleted_folders") or {})
                    if isinstance(psnap.get("folders"), list):
                        remote_folders.extend(f for f in psnap["folders"] if isinstance(f, dict))
                    if isinstance(psnap.get("items"), list):
                        remote_items.extend(i for i in psnap["items"] if isinstance(i, dict))

                merge_res = db.merge_sync_snapshot(
                    folders=remote_folders,
                    items=remote_items,
                    deleted_folders=deleted_folders,
                    deleted_items=deleted_items,
                )
                library_stats.update(merge_res)

                final_snap = db.export_sync_snapshot()
                cover_keys = {
                    str(it["cover_key"])
                    for it in [*final_snap["items"], *remote_items]
                    if it.get("cover_key")
                }
                cover_res = _sync_covers(app_root, target_dir, cover_keys)
                library_stats.update(cover_res)

                state["library_db_identity"] = current_db_id
                state["deleted_items"] = deleted_items
                state["deleted_folders"] = deleted_folders
                state["known_items"] = sorted(it["canonical_url"] for it in final_snap["items"])
                state["known_folders"] = sorted(fl["name"] for fl in final_snap["folders"])

                _atomic_write_json(
                    own_dir / "library.json",
                    {
                        "schema_version": SYNC_SCHEMA_VERSION,
                        "device_id": device_id,
                        "updated_at": now,
                        "folders": final_snap["folders"],
                        "items": final_snap["items"],
                        "deleted_folders": deleted_folders,
                        "deleted_items": deleted_items,
                    },
                    mode=0o600,
                )
            finally:
                db.close()

        # --- 2. Portable preferences sync ---
        if state.get("sync_preferences", True):
            local_prefs = _extract_portable_prefs(app_root)
            last_prefs = dict(state.get("last_prefs") or {})
            pref_ts: dict[str, str] = dict(state.get("pref_timestamps") or {})

            # Any key that changed locally since last sync gets timestamp `now`.
            for k, v in local_prefs.items():
                if k not in pref_ts or last_prefs.get(k) != v:
                    pref_ts[k] = now

            merged_vals = dict(local_prefs)
            merged_ts = dict(pref_ts)

            for pdir in peer_dirs:
                ppref = _read_json_safe(pdir / "preferences.json")
                if not ppref:
                    continue
                p_values = ppref.get("values")
                p_timestamps = ppref.get("timestamps")
                if not isinstance(p_values, dict) or not isinstance(p_timestamps, dict):
                    continue
                for k, v in p_values.items():
                    remote_t = str(p_timestamps.get(k) or "")
                    if not remote_t:
                        continue
                    local_t = str(merged_ts.get(k) or "")
                    if k not in merged_vals or remote_t > local_t:
                        merged_vals[k] = v
                        merged_ts[k] = remote_t

            prefs_updated = _apply_portable_prefs(app_root, merged_vals)
            final_prefs = _extract_portable_prefs(app_root)
            state["last_prefs"] = final_prefs
            state["pref_timestamps"] = {k: merged_ts.get(k, now) for k in final_prefs}

            _atomic_write_json(
                own_dir / "preferences.json",
                {
                    "schema_version": SYNC_SCHEMA_VERSION,
                    "device_id": device_id,
                    "updated_at": now,
                    "values": final_prefs,
                    "timestamps": state["pref_timestamps"],
                },
                mode=0o600,
            )

        # --- 3. E2E-encrypted account sessions sync ---
        if state.get("sync_accounts", True):
            sync_key = _load_sync_key(app_root, key_provider=key_provider)
            if sync_key is None:
                warnings.append(
                    "Account sync key is not set on this Mac; library and preferences synced. "
                    "Set a sync passphrase with `linkget sync set-passphrase` to sync encrypted logins."
                )
            else:
                local_accounts, skipped_accounts, incomplete_collection = _collect_local_accounts(
                    app_root, key_provider=key_provider
                )
                deleted_accounts = dict(state.get("deleted_accounts") or {})
                if incomplete_collection or skipped_accounts:
                    warnings.append(
                        "Some local account credentials could not be read; skipped deletion propagation for safety."
                    )
                if not incomplete_collection:
                    for prev_key in state.get("known_accounts") or []:
                        if prev_key not in local_accounts and prev_key not in skipped_accounts:
                            deleted_accounts[prev_key] = max(deleted_accounts.get(prev_key, ""), now)

                merged_remote_accounts: dict[str, dict[str, Any]] = {}
                for pdir in peer_dirs:
                    enc_blob = _read_bytes_safe(pdir / "accounts.enc", max_bytes=MAX_JSON_BYTES)
                    if not enc_blob:
                        continue
                    peer_aad = f"linkget-cloud-sync:accounts:v1:{pdir.name}".encode("ascii")
                    try:
                        plain_bytes = secure_store.decrypt_bytes(sync_key, enc_blob, aad=peer_aad)
                        peer_payload = json.loads(plain_bytes.decode("utf-8"))
                    except (secure_store.SecretIntegrityError, ValueError, UnicodeDecodeError):
                        warnings.append(f"Could not decrypt accounts from peer device {pdir.name[:8]} (check sync passphrase).")
                        continue
                    if not isinstance(peer_payload, dict):
                        continue
                    deleted_accounts = _merge_tombstones(deleted_accounts, peer_payload.get("deleted_accounts") or {})
                    p_entries = peer_payload.get("entries")
                    if isinstance(p_entries, dict):
                        for k, entry in p_entries.items():
                            if not isinstance(entry, dict):
                                continue
                            entry_ns = _parse_mtime_ns(entry.get("mtime_ns"))
                            if entry_ns is None:
                                continue
                            prev = merged_remote_accounts.get(k)
                            prev_ns = _parse_mtime_ns(prev.get("mtime_ns")) if prev else None
                            if prev is None or (prev_ns is not None and entry_ns > prev_ns):
                                merged_remote_accounts[k] = entry

                acc_res = _apply_merged_accounts(
                    app_root,
                    local_accounts,
                    merged_remote_accounts,
                    deleted_accounts,
                    key_provider=key_provider,
                )
                final_accounts, final_skipped, _ = _collect_local_accounts(app_root, key_provider=key_provider)
                own_payload = json.dumps(
                    {
                        "schema_version": SYNC_SCHEMA_VERSION,
                        "device_id": device_id,
                        "updated_at": now,
                        "entries": final_accounts,
                        "deleted_accounts": deleted_accounts,
                    },
                    ensure_ascii=False,
                    sort_keys=True,
                ).encode("utf-8")
                own_aad = f"linkget-cloud-sync:accounts:v1:{device_id}".encode("ascii")
                encrypted_own = secure_store.encrypt_bytes(sync_key, own_payload, aad=own_aad)
                _atomic_write_bytes(own_dir / "accounts.enc", encrypted_own, mode=0o600)

                state["deleted_accounts"] = deleted_accounts
                state["known_accounts"] = sorted(set(final_accounts.keys()) | skipped_accounts | final_skipped)
                account_stats = {
                    "accounts_synced": True,
                    "accounts_updated": acc_res["accounts_updated"],
                    "accounts_deleted": acc_res["accounts_deleted"],
                    "accounts_pushed": len(final_accounts),
                }

        _atomic_write_json(
            own_dir / "meta.json",
            {
                "schema_version": SYNC_SCHEMA_VERSION,
                "device_id": device_id,
                "device_name": state.get("device_name") or socket.gethostname() or "Mac",
                "updated_at": now,
                "cli_version": VERSION,
            },
            mode=0o600,
        )

        state["sync_dir"] = str(target_dir)
        state["last_sync_at"] = now
        state["last_error"] = None
        save_state(state, app_root)

        peers = _list_peer_devices(target_dir)
        return {
            "ok": True,
            "enabled": bool(state["enabled"]),
            "sync_dir": str(target_dir),
            "device_id": device_id,
            "device_name": state["device_name"],
            "synced_at": now,
            "devices_count": len(peers),
            "devices": peers,
            "library": library_stats,
            "preferences_updated": prefs_updated,
            "accounts": account_stats,
            "warnings": warnings,
        }


def enable(
    *,
    sync_dir: Path | str | None = None,
    sync_library: bool = True,
    sync_preferences: bool = True,
    sync_accounts: bool = True,
    passphrase: str | None = None,
    root: Path | None = None,
    key_provider=None,
    run_initial_sync: bool = True,
) -> dict[str, Any]:
    app_root = root or data_root()
    state_preview = load_state(app_root)
    chosen_dir = _validate_sync_dir(
        Path(sync_dir) if sync_dir is not None else Path(state_preview["sync_dir"]),
        create=True,
    )
    # Validate and store the passphrase BEFORE persisting enabled=True so bad passphrases leave no half-enabled state.
    if passphrase is not None:
        set_passphrase(passphrase, sync_dir=chosen_dir, root=app_root, key_provider=key_provider)

    with _sync_lock(app_root):
        state = load_state(app_root)
        state["enabled"] = True
        state["sync_dir"] = str(chosen_dir)
        state["sync_library"] = bool(sync_library)
        state["sync_preferences"] = bool(sync_preferences)
        state["sync_accounts"] = bool(sync_accounts)
        state["last_error"] = None
        save_state(state, app_root)

    if run_initial_sync:
        try:
            result = sync_now(root=app_root, sync_dir=chosen_dir, key_provider=key_provider)
        except Exception as exc:
            with _sync_lock(app_root):
                st = load_state(app_root)
                st["last_error"] = str(exc)
                save_state(st, app_root)
            raise
        result["status"] = get_status(root=app_root, key_provider=key_provider)
        return result
    return get_status(root=app_root, key_provider=key_provider)


def disable(*, root: Path | None = None, key_provider=None) -> dict[str, Any]:
    app_root = root or data_root()
    with _sync_lock(app_root):
        state = load_state(app_root)
        state["enabled"] = False
        save_state(state, app_root)
    return get_status(root=app_root, key_provider=key_provider)


def get_status(*, root: Path | None = None, key_provider=None) -> dict[str, Any]:
    """Read-only snapshot of cloud sync configuration, iCloud availability, and discovered peers."""
    app_root = root or data_root()
    state = load_state(app_root)
    sync_dir = Path(state["sync_dir"]).expanduser()
    dir_exists = sync_dir.is_dir() and not sync_dir.is_symlink()
    peers = _list_peer_devices(sync_dir) if dir_exists else []
    vault_initialized = (
        ((sync_dir / "vault.bin").is_file() or (sync_dir / "keycheck.enc").is_file())
        if dir_exists
        else False
    )
    key_ready = has_sync_key(app_root, key_provider=key_provider)
    return {
        "schema_version": SYNC_SCHEMA_VERSION,
        "enabled": bool(state.get("enabled")),
        "sync_dir": str(sync_dir),
        "sync_dir_exists": dir_exists,
        "icloud_drive_available": icloud_drive_available(),
        "device_id": str(state["device_id"]),
        "device_name": str(state.get("device_name") or ""),
        "sync_library": bool(state.get("sync_library", True)),
        "sync_preferences": bool(state.get("sync_preferences", True)),
        "sync_accounts": bool(state.get("sync_accounts", True)),
        "account_key_configured": key_ready,
        "vault_initialized": vault_initialized,
        "last_sync_at": state.get("last_sync_at"),
        "last_error": state.get("last_error"),
        "devices_count": len(peers),
        "devices": peers,
    }
