"""Stage Photos imports and verify managed copies before removing source files."""

from contextlib import contextmanager
import fcntl
import os
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import sys
import threading
import time

if __package__:
    from .hashing import digest
    from . import accounts, ownership
else:
    from hashing import digest
    import accounts, ownership

_originals_lock_state = threading.local()


def originals_directory():
    return accounts.directory().parent / "originals"


@contextmanager
def originals_lock():
    """Serialize shared originals staging, receipt recording, and cleanup across tasks."""
    lock_path = originals_directory().parent / ".originals.lock"
    key = str(lock_path)
    depths = getattr(_originals_lock_state, "depths", None)
    if depths is None:
        depths = {}
        _originals_lock_state.depths = depths
    if depths.get(key, 0) > 0:
        depths[key] += 1
        try:
            yield
        finally:
            depths[key] -= 1
            if depths[key] == 0:
                depths.pop(key, None)
        return
    lock_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd = os.open(lock_path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        depths[key] = 1
        try:
            yield
        finally:
            depths.pop(key, None)
    finally:
        os.close(fd)


def referenced_originals(exclude=None):
    """Return canonical original paths referenced by any other task item's Photos receipt."""
    if __package__:
        from . import jobs
    else:
        import jobs
    excluded_id, excluded_index = (exclude[0].identifier, exclude[1]) if exclude else (None, None)
    referenced = set()
    for journal in jobs.all_journals():
        for number, row in enumerate(journal.data.get("items", []), 1):
            if journal.identifier == excluded_id and number == excluded_index:
                continue
            for receipt_key in ("receipt", "pending_receipt"):
                receipt = row.get(receipt_key)
                if not receipt:
                    continue
                if not isinstance(receipt, dict):
                    raise ValueError("Another task has an invalid Photos receipt; originals were kept.")
                for field in ("files", "staged"):
                    entries = receipt.get(field, [])
                    if not isinstance(entries, list):
                        raise ValueError("Another task has an invalid Photos receipt; originals were kept.")
                    for entry in entries:
                        if not isinstance(entry, dict) or not isinstance(entry.get("path"), str):
                            raise ValueError("Another task has an invalid Photos receipt; originals were kept.")
                        referenced.add(ownership.canonical(entry["path"]))
    return referenced


def prune_receipt(receipt, removed_paths):
    """Drop unlinked originals from a Photos receipt while keeping remaining entries consistent."""
    if not isinstance(receipt, dict):
        return receipt
    removed = {ownership.canonical(path) for path in removed_paths}
    staged = [
        entry for entry in receipt.get("staged", [])
        if not (isinstance(entry, dict) and isinstance(entry.get("path"), str)
                and ownership.canonical(entry["path"]) in removed)
    ]
    files = receipt.get("files", [])
    identifiers = receipt.get("identifiers", [])
    kept_files = []
    kept_identifiers = []
    pair_identifiers = isinstance(files, list) and isinstance(identifiers, list) and len(files) == len(identifiers)
    for index, entry in enumerate(files if isinstance(files, list) else []):
        if (isinstance(entry, dict) and isinstance(entry.get("path"), str)
                and ownership.canonical(entry["path"]) in removed):
            continue
        kept_files.append(entry)
        if pair_identifiers:
            kept_identifiers.append(identifiers[index])
    if not staged and not kept_files:
        return None
    updated = dict(receipt)
    updated["files"] = kept_files
    updated["staged"] = staged
    updated["identifiers"] = kept_identifiers if pair_identifiers else list(identifiers)
    return updated


def retain_originals(files):
    """Keep source-bound writer evidence until managed copies are verified."""
    if __package__:
        from . import transfers
    else:
        import transfers
    root = originals_directory()
    with originals_lock():
        root.mkdir(parents=True, exist_ok=True, mode=0o700)
        retained, proofs = [], {}
        for path, source in zip(files, transfers.proofs_for(files)):
            target = root / ("linkget-" + source.sha256 + path.suffix.lower())
            key = ownership.canonical(target)
            if key in proofs:
                proof = proofs[key].verify()
            elif target.exists() or target.is_symlink():
                # Existing shared sources are validated, never newly owned.
                proof = ownership.FileProof.observe(target, source.sha256)
            else:
                proof = ownership.copy(source, target, copier=shutil.copyfileobj)
            source.verify()
            proofs[key] = proof
            retained.append(target)
        for proof in proofs.values():
            proof.verify()
        return ownership.FileList(retained, proofs.values())



class _PhotosNotRunning(RuntimeError):
    pass


def _photos_pids():
    processes = subprocess.run(["/usr/bin/pgrep", "-u", str(os.getuid()), "-x", "Photos"],
                               text=True, capture_output=True, timeout=10)
    pids = processes.stdout.split()
    if processes.returncode == 1 and not pids and not processes.stderr.strip():
        raise _PhotosNotRunning("Could not identify the running Photos app to verify its library.")
    if processes.returncode or not pids or any(not pid.isdecimal() for pid in pids):
        raise RuntimeError("Could not identify the running Photos app to verify its library.")
    return pids


def _launch_photos_background():
    if sys.platform != "darwin":
        return False
    try:
        result = subprocess.run(
            ["/usr/bin/osascript", "-e", 'tell application "Photos" to launch'],
            text=True, capture_output=True, timeout=15,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return result.returncode == 0


def library_directory():
    # Inspect the running Photos process, rather than preferences that can
    # differ between Terminal and other callers. Read only open-file paths:
    # never open the library database or launch/activate Photos here.
    pids = _photos_pids()
    result = subprocess.run(["/usr/sbin/lsof", "-a", "-p", ",".join(pids), "-Fn"],
                            text=True, capture_output=True, timeout=10)
    if result.returncode:
        raise RuntimeError("Could not locate Photos' open library: " + result.stderr.strip())
    internal = Path.home() / "Library/Photos/Libraries/Syndication.photoslibrary"
    libraries = set()
    for line in result.stdout.splitlines():
        if not line.startswith("n"):
            continue
        path = Path(line[1:])
        if path.name == "Photos.sqlite" and path.parent.name == "database":
            library = path.parent.parent
            if library.suffix == ".photoslibrary" and library != internal:
                libraries.add(library)
    if len(libraries) != 1:
        raise RuntimeError("Could not identify a single open Photos library; original files have been kept.")
    library = libraries.pop()
    if not library.is_dir():
        raise RuntimeError("The open Photos library is unavailable or cannot be accessed: " + str(library))
    return library


def _pick_existing_uuid(uuids, originals_root):
    if len(uuids) == 1:
        return uuids[0]
    for uuid in uuids:
        bucket = originals_root / uuid[0]
        try:
            for entry in bucket.iterdir():
                if entry.name[:36].upper() == uuid and not entry.is_symlink() and entry.is_file():
                    return uuid
        except OSError:
            continue
    return uuids[0]


def lookup_library_filenames(names, *, launch_if_stopped=False):
    """Read-only lookup of non-trashed Photos assets by original filename.

    Avoids Photos AppleScript's ``media items whose filename is ...``, which
    triggers per-asset CoreData queries on Photos' main thread and can exceed
    120 seconds on large libraries. Returns ``{filename: "<UUID>/L0/001"}``
    when the active library database can be queried, or ``None`` if unavailable
    so callers can fall back to AppleScript lookup. Never grants deletion
    authority on its own: callers still run ``verify_library_copies``.
    """
    unique_names = list(dict.fromkeys(name for name in names if isinstance(name, str) and name))
    if not unique_names:
        return {}
    library = None
    try:
        library = library_directory()
    except _PhotosNotRunning:
        if launch_if_stopped and _launch_photos_background():
            for delay in (0.2, 0.4, 0.8, 1.5, 2.0):
                time.sleep(delay)
                try:
                    library = library_directory()
                    break
                except (OSError, RuntimeError, subprocess.TimeoutExpired):
                    continue
        if library is None:
            return None
    except (OSError, RuntimeError, subprocess.TimeoutExpired):
        return None
    resolved_library = library.resolve()
    database = resolved_library / "database" / "Photos.sqlite"
    if database.is_symlink() or not database.is_file():
        return None
    connection = None
    try:
        connection = sqlite3.connect(database.as_uri() + "?mode=ro", uri=True, timeout=2.0)
        connection.execute("PRAGMA query_only = ON")
        candidates = {}
        for start in range(0, len(unique_names), 500):
            chunk = unique_names[start:start + 500]
            placeholders = ",".join("?" for _ in chunk)
            rows = connection.execute(
                "SELECT aa.ZORIGINALFILENAME, a.ZUUID "
                "FROM ZASSET a "
                "JOIN ZADDITIONALASSETATTRIBUTES aa ON aa.ZASSET = a.Z_PK "
                f"WHERE aa.ZORIGINALFILENAME IN ({placeholders}) "
                "AND COALESCE(a.ZTRASHEDSTATE, 0) = 0 "
                "ORDER BY COALESCE(a.ZADDEDDATE, 0) DESC, a.Z_PK DESC",
                chunk,
            ).fetchall()
            for filename, uuid in rows:
                if not isinstance(filename, str) or not isinstance(uuid, str):
                    continue
                normalized = asset_uuid(uuid)
                if normalized is not None:
                    bucket = candidates.setdefault(filename, [])
                    if normalized not in bucket:
                        bucket.append(normalized)
        originals_root = resolved_library / "originals"
        return {
            filename: f"{_pick_existing_uuid(uuids, originals_root)}/L0/001"
            for filename, uuids in candidates.items()
        }
    except (sqlite3.Error, OSError):
        return None
    finally:
        if connection is not None:
            connection.close()


def asset_uuid(identifier):
    asset = identifier.partition("/")[0]
    if re.fullmatch(r"[0-9A-Fa-f]{8}(?:-[0-9A-Fa-f]{4}){3}-[0-9A-Fa-f]{12}", asset):
        return asset.upper()
    return None


class _ManagedCopyChanging(RuntimeError):
    pass


@contextmanager
def _checking_managed_copy():
    try:
        yield
    except (FileNotFoundError, RuntimeError) as error:
        raise _ManagedCopyChanging(str(error)) from error


def verify_library_copies(files, identifiers):
    """Require identical local originals belonging to the returned Photos items.

    An import result or an export alone can also come from a referenced file.
    Check the managed originals themselves; never remove files on uncertainty.
    """
    if len(files) != len(identifiers):
        raise RuntimeError("Photos did not identify every saved item.")
    root = library_directory().resolve() / "originals"
    assets = []
    for identifier in identifiers:
        asset = asset_uuid(identifier)
        if asset is None:
            raise RuntimeError("Photos returned an invalid saved item identifier.")
        assets.append(asset)

    # Photos can still be updating a managed file when the import returns.
    # Retry the read-only check against the same library and asset identifiers.
    for delay in (0.15, 0.35, 0.75, None):
        try:
            return _verify_managed_copies(files, assets, root)
        except _ManagedCopyChanging:
            if delay is None:
                raise
            time.sleep(delay)


def _verify_managed_copies(files, assets, root):
    # A Photos bucket can contain thousands of files. Enumerate each needed
    # bucket once, indexing only the requested assets (including Live pairs).
    candidates = {asset: [] for asset in assets}
    for bucket in {asset[0] for asset in assets}:
        try:
            for target in (root / bucket).iterdir():
                asset = target.name[:36]
                if asset in candidates:
                    candidates[asset].append(target)
        except FileNotFoundError:
            pass
    checked = []
    for source, asset in zip(files, assets):
        source_proof = (files.proof(source) if isinstance(files, ownership.FileList)
                        else ownership.FileProof.observe(source))
        matched = None
        for target in candidates[asset]:
            with _checking_managed_copy():
                if target.is_symlink() or not target.is_file() or target.stat().st_size != source_proof.identity[2]:
                    continue
                candidate = ownership.ManagedCopyProof.observe(target)
                if candidate.sha256 == source_proof.sha256:
                    candidate.verify(fresh=True)
                    matched = candidate
                    break
        source_proof.verify(fresh=True)
        if matched is None:
            raise RuntimeError("Photos has not saved a verified copy of " + source.name
                               + ". Enable Photos > Settings > General > Copy items to the Photos library;"
                               + " use File > Consolidate for referenced items, then verify again.")
        checked.append(matched)
    with _checking_managed_copy():
        for proof in checked:
            proof.verify()
    return ownership.FileList([proof.path for proof in checked], checked)
