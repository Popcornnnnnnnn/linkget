"""Remove only unchanged, item-owned temporary trees after a verified save."""
from pathlib import Path
import os
import tempfile
import unicodedata

if __package__:
    from . import jobs, ownership
else:
    import jobs, ownership


def identity(path):
    info = Path(path).lstat()
    return [info.st_dev, info.st_ino]


def contains(root, path):
    return path is not None and Path(path).resolve().is_relative_to(Path(root).resolve())


# Engine text tracks additionally require proof of export or successful embedding.
SUBTITLE_EXTS = {".srt", ".vtt", ".ttml", ".srv3", ".ass", ".lrc"}
SIDECARS = {".log", ".json", ".xml", ".ass", ".srt", ".vtt", ".part"}


# Written by Finder and by Live Photo pairing.
TOOL_FILES = {".DS_Store", ".livephoto-helper", ".metadata.jpg"}


def _is_content(name):
    path = Path(name)
    return path.name not in TOOL_FILES and path.suffix.lower() not in SIDECARS


def comparable(path):
    """A resolved path for overlap checks. macOS volumes usually ignore case, but resolve() keeps it."""
    return Path(unicodedata.normalize("NFD", str(Path(path).resolve())).casefold())


def _root(path):
    root = Path(path)
    if (not root.is_absolute() or not root.name.startswith("linkget-")
            or root.is_symlink() or root.parent.resolve() != Path(tempfile.gettempdir()).resolve()
            or not root.is_dir()):
        raise ValueError("The recorded temporary folder is unavailable or unsafe")
    return root.resolve()


def _entries(root):
    def unreadable(error):
        raise error
    # Path.rglob silently skips folders it cannot read.
    return [Path(parent) / name for parent, folders, names in os.walk(root, onerror=unreadable)
            for name in folders + names]


def other_files(stage, sources):
    """Identities of the stage's files that are not being saved, such as a clip's full video."""
    if __package__:
        from .transfers import file_identity
    else:
        from transfers import file_identity
    root, sources = Path(stage).resolve(), set(sources)
    try:
        return {str(path.relative_to(root)): list(file_identity(path)) for path in _entries(root)
                if path.is_file() and not path.is_symlink() and ownership.canonical(path) not in sources}
    except (OSError, ValueError, RuntimeError):
        return {}  # Without this record, verification keeps the stage.


def _inventory(root):
    if __package__:
        from .transfers import file_identity
    else:
        from transfers import file_identity
    files, directories, identities = {}, [], {}
    for path in _entries(root):
        name = str(path.relative_to(root))
        if path.is_symlink():
            raise ValueError("The temporary folder contains a symbolic link")
        if path.is_dir():
            directories.append(name)
        elif path.is_file():
            before = file_identity(path)
            files[name] = jobs.digest(path, fresh=True)
            if file_identity(path) != before:
                raise ValueError('The temporary file changed during its content check')
            identities[name] = before
        else:
            raise ValueError("The temporary folder contains an unrecognized file")
    return files, sorted(directories), identities


def remember(path, expected_identity=None, *, engine_outputs=(), media_dir=None):
    current = jobs.current()
    if current is None:
        return
    journal, index = current
    row = journal.data["items"][index - 1]
    key = str(Path(path).resolve())
    if not isinstance(row.get("stage_snapshots", {}), dict):
        raise ValueError("The temporary cleanup record is invalid")
    snapshots = dict(row.get("stage_snapshots", {}))
    if key in snapshots:
        return
    if expected_identity is None:
        raise ValueError("The older temporary folder has no creation-time ownership record")
    root = _root(path)
    before = identity(root)
    if expected_identity is not None and before != expected_identity:
        raise ValueError("The temporary folder was replaced")
    # A complete set must still match the media hashes recorded before saving.
    if row.get("ready") and row.get("stage") == key:
        jobs.verified_files(row["ready"]["files"], root)
    if __package__:
        from . import transfers
    else:
        import transfers
    transfers.verify([Path(item['path']) for item in (row.get('media_progress') or {}).get('items', [])
                      if item.get('path') and contains(root, item['path'])])
    if not engine_outputs:
        _inventory(root)
    if identity(root) != before:
        raise ValueError("The temporary folder changed during its content check")
    # Inventory is an observation, never proof that this task created a file.
    records = row.get('owned_files', [])
    if not isinstance(records, list):
        raise ValueError('The created-file receipt is invalid; files were kept')
    known = {}
    for record in records:
        if record.get('created') is True and contains(root, record.get('path')):
            proof = ownership.FileProof.from_record(record)
            if not proof.path.exists() and not proof.path.is_symlink():
                continue
            proof.verify()
            known[str(proof.path.relative_to(root))] = proof
    # Keep observations separate from the creation snapshot used by retention.
    # Only the engine handoff and ready set can name candidates, never a scan.
    observed = {}
    if (engine_outputs and row.get("stage") == key and row.get("stage_identity") == before
            and identity(media_dir[0]) == media_dir[1]):
        for entry in row["ready"]["files"]:
            proof = ownership.FileProof.from_record(entry)
            observed[str(proof.path.relative_to(root))] = proof.record()
        for proof in engine_outputs:
            if proof.path.parent in (media_dir[0], root / "subs", root / "danmaku"):
                # A successful in-place embed replaces the input before ready.
                observed.setdefault(str(proof.path.relative_to(root)), proof.record())
    known_directories = {str(parent) for name in known.keys() | observed.keys()
                         for parent in Path(name).parents if str(parent) != '.'}
    directory_ids = {name: identity(root/name) for name in known_directories}
    if observed:
        directory_ids[str(media_dir[0].relative_to(root))] = media_dir[1]
    snapshots[key] = {"identity": before,
                      "engine_outputs": observed,
                      "files": {name: proof.sha256 for name, proof in known.items()},
                      "directories": sorted(known_directories),
                      "directory_identities": directory_ids,
                      "file_identities": {name: list(proof.identity) for name, proof in known.items()},
                      "created": True}
    jobs.record(stage_snapshots=snapshots)


def paths(row):
    previous, current = row.get('previous_stages', []), row.get('stage')
    if (not isinstance(previous, list) or any(not isinstance(path, str) for path in previous)
            or current is not None and not isinstance(current, str)):
        raise ValueError('The temporary stage list is invalid; retained files have been kept.')
    return list(dict.fromkeys(previous + ([current] if current else [])))


def remember_earlier(status):
    journal, index = jobs.current()
    row = journal.data["items"][index - 1]
    for path in paths(row):
        if not Path(path).exists():
            continue
        try:
            remember(path, row.get("stage_identity") if path == row.get("stage") else None)
        except (OSError, ValueError, RuntimeError) as error:
            status("Files kept", f"Earlier temporary files: {error}", "33")


def saved_paths(item):
    """Every file this item has recorded as saved, including earlier saves."""
    records = []
    for name in ("earlier_destination_files", "destination_files"):
        value = item.get(name)
        if value is not None and (not isinstance(value, list) or any(
                not isinstance(entry, dict) or not isinstance(entry.get("path"), str) for entry in value)):
            raise ValueError("The saved-file record is invalid; files were kept.")
        records += value or []
    return [Path(entry["path"]) for entry in records]


def earlier_photos_copies(row):
    """Proofs of Photos copies verified by an earlier, unfinished run, as they are now."""
    found = []
    for path in saved_paths(row):
        if any(part.lower().endswith(".photoslibrary") for part in path.parts):
            try:
                found.append(ownership.FileProof.observe(path))
            except (OSError, ValueError, RuntimeError):
                continue
    return found


def protect_unsaved(saved, *, observed=False, intermediate=None):
    """Protect every stage holding content that is not in `saved` (SHA-256 values).

    Call this before deleting anything: an interruption can then only leave
    extra files behind. The default checks earlier stages against their creation
    records. `observed` also checks the current stage and reads what is on disk.
    `intermediate` maps a stage to its files that were never meant to be saved,
    as {name: identity}; they count only while unchanged. Returns the stages that
    hold unsaved content.
    """
    journal, index = jobs.current()
    row = journal.data["items"][index - 1]
    unsaved = []
    for path in paths(row):
        root = Path(path)
        if root.is_symlink() or not root.is_dir():
            continue
        if observed:
            try:
                files, _, identities = _inventory(root)
            except (OSError, ValueError, RuntimeError):
                unsaved.append(root)
                continue
            others = (intermediate or {}).get(str(root.resolve()), {})
            files = {name: checksum for name, checksum in files.items()
                     if name not in others or list(identities[name]) != list(others[name])}
        else:
            if path == row.get("stage"):
                continue
            # Without a creation record, cleanup keeps the stage anyway.
            snapshot = row.get("stage_snapshots", {}).get(str(root.resolve())) or {}
            files = dict(snapshot.get("files", {}))
            files.update({name: entry.get("sha256") for name, entry in snapshot.get("engine_outputs", {}).items()})
        if any(checksum not in saved and _is_content(name) for name, checksum in files.items()):
            unsaved.append(root)
    if unsaved:
        if __package__:
            from .transfers import protect
        else:
            from transfers import protect
        protect(unsaved)
    return unsaved


def _current_content(row):
    """Hashes of the content this item has just saved, or derived its saved files from."""
    progress = (row.get("media_progress") or {}).get("items", [])
    records = (row.get("destination_files") or []) + ((row.get("ready") or {}).get("files") or []) + [
        entry for entry in progress if entry.get("state") == "complete" and entry.get("stage") == row.get("stage")]
    return {entry.get("sha256") for entry in records}


def _protected_targets(journal, index, folder=None):
    protected = [comparable(jobs.directory().parent)]
    if folder is not None:
        protected.append(comparable(folder))
    for other in jobs.all_journals():
        if other.data.get("options", {}).get("folder"):
            protected.append(comparable(other.data["options"]["folder"]))
        for number, item in enumerate(other.data["items"], 1):
            if item.get("destination_folder"):
                protected.append(comparable(item["destination_folder"]))
            protected.extend(comparable(path) for path in saved_paths(item))
            if other.identifier == journal.identifier and number == index:
                continue
            protected.extend(comparable(path) for path in paths(item))
    return protected


def discard_empty(path, expected_identity, log_proof=None, created_dirs=()):
    """Remove a stage only if it still holds solely our log and pinned empty media dirs."""
    try:
        root = _root(path)
        if expected_identity is None or identity(root) != expected_identity:
            return False
        current = jobs.current()
        if current is not None:
            journal, index = current
            row = journal.data["items"][index - 1]
            protected_stages = row.get("protected_stages", [])
            if (not isinstance(protected_stages, list)
                    or any(not isinstance(value, str) for value in protected_stages)
                    or str(root) in protected_stages):
                return False
            protected = _protected_targets(journal, index)
            key = comparable(root)
            if any(target == key or key in target.parents for target in protected):
                return False
        allowed_dirs = {}
        for item in created_dirs:
            if not isinstance(item, (tuple, list)) or len(item) != 2:
                return False
            raw_dir, dir_id = item
            if not isinstance(dir_id, list) or len(dir_id) != 2 or any(type(v) is not int for v in dir_id):
                return False
            directory = Path(raw_dir)
            if directory.exists() or directory.is_symlink():
                if directory.is_symlink() or not directory.is_dir():
                    return False
                allowed_dirs[ownership.canonical(directory)] = dir_id
        log_path = log_proof.path if (isinstance(log_proof, ownership.FileProof) and log_proof.created) else None
        for entry in root.iterdir():
            if entry.is_symlink():
                return False
            canon = ownership.canonical(entry)
            if log_path is not None and canon == log_path:
                log_proof.verify(fresh=True)
            elif entry.is_dir() and canon in allowed_dirs and identity(entry) == allowed_dirs[canon]:
                if any(entry.iterdir()):
                    return False
            else:
                return False
        if identity(root) != expected_identity:
            return False
        # Remove pinned empty media dirs first so a late file or swap aborts
        # before download.log is ever touched.
        for directory, dir_id in allowed_dirs.items():
            if directory.is_symlink() or identity(directory) != dir_id:
                return False
            directory.rmdir()
        for entry in root.iterdir():
            if entry.is_symlink():
                return False
            if log_path is None or ownership.canonical(entry) != log_path:
                return False
        if identity(root) != expected_identity:
            return False
        if log_path is not None and log_proof.path.exists():
            log_proof.remove()
        if identity(root) != expected_identity:
            return False
        root.rmdir()
        return True
    except (OSError, ValueError, RuntimeError, TypeError):
        return False


def cleanup(status, folder=None, *, photos_verified=False, sidecar_outputs=None):
    """Called only after complete media have passed destination verification."""
    current = jobs.current()
    if current is None:
        return
    if __package__:
        from .transfers import protect, verify_outputs
    else:
        from transfers import protect, verify_outputs
    verify_outputs()
    journal, index = current
    row = journal.data["items"][index - 1]
    try:
        saved = _current_content(row)
        protect_unsaved(saved)
    except (ValueError, TypeError, AttributeError):
        status("Files kept", "The temporary cleanup record is invalid", "33")
        return
    receipt = row.get("receipt")
    # Folder recovery must not discard evidence for an unverified Photos import.
    if row.get("pending_receipt") or (receipt and (
            (folder is not None and not photos_verified)
            or any(Path(item["path"]).exists() for item in receipt.get("staged", [])))):
        detail = ("Verified Photos originals retained without cleanup ownership evidence" if photos_verified
                  else "Photos originals still need verification")
        status("Files kept", detail, "33")
        return
    stage_paths = paths(row)
    # Keep any other task's sources and any destination nested inside a stage.
    try:
        protected = _protected_targets(journal, index, folder)
    except (OSError, ValueError, RuntimeError, TypeError):
        status("Files kept", "Could not check other task receipts before cleanup", "33")
        return
    removed = 0
    if not isinstance(row.get("stage_snapshots", {}), dict):
        status("Files kept", "The temporary cleanup record is invalid", "33")
        return
    snapshots = dict(row.get("stage_snapshots", {}))
    had_ready = bool(row.get("ready"))
    outputs = [ownership.FileProof.from_record(entry) for entry in row.get("destination_files", [])]
    if any(str(proof.path) != entry["path"] for proof, entry in zip(outputs, row.get("destination_files", []))):
        status("Files kept", "A saved folder was redirected", "33")
        return
    copies = {}
    for proof in outputs:
        copies.setdefault(proof.sha256, []).append(proof)
    for path in stage_paths:
        if not Path(path).exists() and not Path(path).is_symlink():
            snapshots.pop(str(Path(path).resolve()), None)
            continue
        try:
            root = _root(path)
            protected_stages = row.get('protected_stages', [])
            if not isinstance(protected_stages, list) or any(not isinstance(value, str) for value in protected_stages):
                raise ValueError('The protected stage list is invalid; files are kept')
            if str(root) in protected_stages:
                raise ValueError('It holds content that was changed or is not saved elsewhere, so it is kept for review')
            key = comparable(root)
            if any(target == key or key in target.parents for target in protected):
                raise ValueError("The temporary folder contains a save destination or another task's files")
            record = snapshots.get(str(root))
            if (not isinstance(record, dict) or record.get('created') is not True or identity(root) != record.get("identity")
                    or not isinstance(record.get("files"), dict) or not isinstance(record.get("directories"), list)):
                raise ValueError("The temporary folder has no matching ownership record")
            files, directories, identities = _inventory(root)
            allowed_directories = set(record["directories"])
            recorded_ids = record.get('file_identities')
            if not isinstance(recorded_ids, dict):
                raise ValueError('The temporary folder has no file identity record; files are kept')
            directory_ids = record.get('directory_identities')
            if not isinstance(directory_ids, dict):
                raise ValueError('The temporary folder has no directory identity evidence; files are kept')
            expected = dict(record["files"])
            recorded_ids = dict(recorded_ids)
            observed = record.get("engine_outputs", {})
            if not isinstance(observed, dict) or any(not isinstance(entry, dict) for entry in observed.values()):
                raise ValueError("Invalid temporary engine file record")
            observed = {name: ownership.FileProof.from_record(entry) for name, entry in observed.items()}
            for name, proof in observed.items():
                if proof.path != root / name:
                    raise ValueError("The temporary file path changed")
                expected[name] = proof.sha256
                recorded_ids[name] = list(proof.identity)
            if (any(recorded_ids.get(name) != value for name, value in identities.items())
                    or any(expected.get(name) != checksum for name, checksum in files.items())
                    or any(name not in allowed_directories or directory_ids.get(name) != identity(root/name)
                           for name in directories)):
                if observed or any(name in expected and expected[name] != checksum and checksum not in saved
                                   and _is_content(name) for name, checksum in files.items()):
                    protect([root])
                raise ValueError("The temporary folder contains changed or newly added files")
            # Ready inputs, paired sources and Photos intermediates are not
            # saved-copy evidence. Only actual, independent destinations count.
            required = {name: checksum for name, checksum in files.items() if _is_content(name)}
            missing = []
            for name, proof in observed.items():
                if proof.path.suffix.lower() in SUBTITLE_EXTS | {".xml"}:
                    # Normalized SRT and rendered ASS differ from their sources.
                    # Only this run can bind a source to its actual saved output.
                    required[name] = (sidecar_outputs or {}).get(proof.path)
                    if required[name] not in copies:
                        missing.append(str(proof.path))
            if missing:
                protect([root])
                raise ValueError("Subtitle or danmaku not saved separately. Source kept at " + ", ".join(missing))
            inodes = {tuple(value[:2]) for value in identities.values()}
            if (any(checksum not in copies for checksum in required.values())
                    or any(proof.identity[:2] in inodes for proof in outputs)
                    or (observed and (not copies or not observed.keys() <= files.keys()))):
                raise ValueError("Some temporary files have no verified saved copy")

            def check_tree():
                if (identity(root) != record["identity"]
                        or any(identity(root / name) != directory_ids[name] for name in directories)):
                    raise ValueError("A temporary folder was replaced")

            def recheck():
                # The claimed file was just hashed. Re-read only its saved
                # counterpart. Per-image metadata needs only a cheap stat.
                checksum = required.get(name)
                if checksum is not None:
                    for target in copies[checksum]:
                        try:
                            if ownership.canonical(target.path) == target.path:
                                target.verify(fresh=True)
                                break
                        except (OSError, ValueError, RuntimeError):
                            continue
                    else:
                        protect(stage_paths)
                        raise ValueError(f"The saved copy changed. Source kept at {root / name}")
                else:
                    sibling = files.get(name[:-5]) if name.endswith(".json") else None
                    targets = copies[sibling][:1] if sibling in copies else outputs
                    for target in targets:
                        if (ownership.canonical(target.path) != target.path
                                or ownership.file_identity(target.path) != target.identity):
                            raise ValueError("A saved file was replaced or changed")
                check_tree()

            check_tree()
            if observed:
                # A killed process must not leave retry pointing to a subset
                # of ready files, or let clean purge a stranded quarantine.
                changes = {"status": "completed"} if path == row.get("stage") else {}
                jobs.record(protected_stages=[*protected_stages, str(root)], **changes)
            for name, checksum in files.items():
                check_tree()
                proof = observed.get(name) or ownership.FileProof(
                    root / name, tuple(recorded_ids[name]), checksum, True)
                proof._claim_and_remove(recheck)
            for name in sorted(directories, key=lambda value: len(Path(value).parts), reverse=True):
                if identity(root) != record["identity"] or directory_ids.get(name) != identity(root/name):
                    raise ValueError('A temporary directory was replaced; it is kept')
                (root / name).rmdir()
            if identity(root) != record["identity"]:
                raise ValueError("The temporary folder was replaced")
            root.rmdir()
            if observed:
                jobs.record(protected_stages=protected_stages)
            snapshots.pop(str(root), None)
            removed += 1
        except (OSError, ValueError, RuntimeError, KeyError, TypeError) as error:
            status("Files kept", f"{Path(path).name}: {error}", "33")
    remaining = [path for path in row.get("previous_stages", []) if Path(path).exists() or Path(path).is_symlink()]
    jobs.record(previous_stages=remaining, stage_snapshots=snapshots)
    if removed and (len(stage_paths) > 1 or had_ready):
        status("Cleanup", f"{removed} temporary folder{'s' if removed != 1 else ''} removed")


def remove_owned(path, checksum, expected):
    """Compatibility wrapper: caller must supply pre-existing creation evidence."""
    ownership.FileProof(ownership.canonical(path), tuple(expected), checksum, True).remove()
