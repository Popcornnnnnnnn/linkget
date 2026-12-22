"""Non-overwriting folder saves and verified Photos imports."""
from pathlib import Path
import re
import shutil
import subprocess
if __package__:
    from .failures import PhotosVerificationPending
    from .photos import (
        asset_uuid,
        lookup_library_filenames,
        originals_directory,
        originals_lock,
        prune_receipt,
        referenced_originals,
    )
    from .hashing import digest_session
    from .live import retain_pairs
    from . import jobs, transfers, staging, ownership
else:
    from failures import PhotosVerificationPending
    from photos import (
        asset_uuid,
        lookup_library_filenames,
        originals_directory,
        originals_lock,
        prune_receipt,
        referenced_originals,
    )
    from hashing import digest_session
    from live import retain_pairs
    import jobs, transfers, staging, ownership


def save_folder(files, folder):
    sources = transfers.proofs_for(files)
    folder.mkdir(parents=True, exist_ok=True)
    saved, outputs = [], []
    skipped = 0
    try:
        for original, source in zip(files, sources):
            target = folder / source.path.name
            suffix = 1
            while True:
                if target.is_file():
                    existing = ownership.FileProof.observe(target)
                    if existing.sha256 == source.sha256:
                        existing.verify()
                        outputs.append(existing)  # Duplicate evidence is also durable.
                        skipped += 1
                        break
                try:
                    proof = ownership.copy(source, target, copier=shutil.copyfileobj)
                    outputs.append(proof)
                    saved.append(original)
                    break
                except FileExistsError:
                    target = folder / f"{source.path.stem}-{suffix}{source.path.suffix}"
                    suffix += 1
        for source in sources:
            source.verify()
        transfers.record_outputs(outputs)
    except BaseException:
        transfers.protect([source.path.parent.parent for source in sources])
        raise
    return saved, skipped



def _same_receipt_files(previous_entries, current_entries):
    if not isinstance(previous_entries, list) or not isinstance(current_entries, list):
        return False
    if len(previous_entries) != len(current_entries):
        return False
    return [
        (ownership.canonical(entry["path"]), entry.get("sha256"))
        if isinstance(entry, dict) and isinstance(entry.get("path"), str)
        else None
        for entry in previous_entries
    ] == [
        (ownership.canonical(entry["path"]), entry.get("sha256"))
        if isinstance(entry, dict) and isinstance(entry.get("path"), str)
        else None
        for entry in current_entries
    ]


def _carry_created_proofs(proofs, existing_receipt):
    if not isinstance(existing_receipt, dict):
        return
    prior_entries = existing_receipt.get("staged", [])
    if not isinstance(prior_entries, list):
        return
    prior_by_path = {}
    for entry in prior_entries:
        if (isinstance(entry, dict) and entry.get("created") is True
                and "file_identity" in entry and isinstance(entry.get("path"), str)):
            prior_by_path[ownership.canonical(entry["path"])] = entry
    for canon_path, proof in list(proofs.items()):
        if proof.created or canon_path not in prior_by_path:
            continue
        try:
            carried = ownership.FileProof.from_record(prior_by_path[canon_path]).verify()
        except (OSError, ValueError, RuntimeError):
            continue
        if carried.path == proof.path and carried.sha256 == proof.sha256:
            proofs[canon_path] = carried


def _live_stem(name):
    if not name.startswith("linkget-live-"):
        return ""
    return name.partition(".")[0]


def _group_photos_paths(paths):
    """Group retained paths identically to import.applescript (Live Photo pairs share one name)."""
    groups = []
    by_key = {}
    for pos, path in enumerate(paths):
        name = path.name
        stem = _live_stem(name)
        key = stem or name
        group = by_key.get(key)
        if group is None:
            group = {"key": key, "name": "", "positions": []}
            by_key[key] = group
            groups.append(group)
        group["positions"].append(pos)
        if not stem or not name.lower().endswith(".mov"):
            if group["name"]:
                return None
            group["name"] = name
    for group in groups:
        if not group["name"]:
            return None
        if _live_stem(group["name"]) and len(group["positions"]) != 2:
            return None
    return groups


def _photos_import_timeout(file_count):
    return min(600, max(300, 120 + 30 * max(1, file_count)))


def _run_photos_importer(importer, date_now, paths, *, skip_lookup=False):
    timeout = _photos_import_timeout(len(paths))
    command = ["/usr/bin/osascript", str(importer), "--date-now" if date_now else "--keep-date"]
    if skip_lookup:
        command.append("--skip-lookup")
    command.extend(map(str, paths))
    try:
        result = subprocess.run(command, text=True, capture_output=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"Photos import did not finish within {timeout} seconds. Original files have been kept.\n"
                           + "Originals are safe in: " + str(originals_directory())) from None
    if result.returncode:
        raise RuntimeError("Photos could not import the media. Allow terminal access in System Settings > Privacy & Security > Automation, or use --folder for unsupported formats.\n"
                           + "Originals are safe in: " + str(originals_directory()) + "\n" + result.stderr.strip())
    response, _, identifier_text = result.stdout.strip().partition("\n")
    if not re.fullmatch(r"\d+:\d+(?::\d+)*", response):
        raise RuntimeError("Photos returned an invalid import result. Original files have been kept.")
    saved, skipped, *indexes = map(int, response.split(":"))
    if (saved + skipped != len(paths) or saved != len(indexes)
            or len(set(indexes)) != len(indexes)
            or any(index < 1 or index > len(paths) for index in indexes)):
        raise RuntimeError("Photos returned an unexpected item count. Original files have been kept.")
    returned_ids = identifier_text.split("\t") if identifier_text else []
    return saved, skipped, indexes, returned_ids


def import_photos(files, date_now, live_pairs, retain_originals, verify_library_copies):
    with digest_session():
        return _import_photos(files, date_now, live_pairs, retain_originals, verify_library_copies)


def _import_photos(files, date_now, live_pairs, retain_originals, verify_library_copies):
    sources = transfers.proofs_for(files)
    proofs = {}
    pair_inputs = []
    def produced(container, path, expected):
        # New producers carry their writer proof. Legacy/injected callbacks may
        # only establish a read proof once, BEFORE reading their returned path.
        proof = (container.proof(path, expected) if isinstance(container, ownership.FileList)
                 else ownership.FileProof.observe(path, expected))
        previous = proofs.get(proof.path)
        if previous is not None and previous != proof:
            raise RuntimeError('The original producer changed its evidence; import was not started.')
        proofs[proof.path] = proof
        return proof
    existing_receipt = None
    recoverable_existing = False
    with originals_lock():
        retained = retain_originals(files)
        if len(retained) != len(sources):
            raise RuntimeError('The original producer returned an incomplete set; import was not started.')
        for source, path in zip(sources, retained):
            source.verify()
            produced(retained, path, source.sha256)
        if live_pairs:
            for pair in live_pairs.values():
                pair_inputs.extend(transfers.proofs_for(pair))
            paired = retain_pairs(list(live_pairs.values()), originals_directory())
            source_pairs = [path for pair in live_pairs.values() for path in pair]
            if len(paired) != len(source_pairs):
                raise RuntimeError('The pair producer returned an incomplete set; import was not started.')
            for source, path in zip(pair_inputs, paired):
                source.verify()
                produced(paired, path, source.sha256)
            replacements = dict(zip((name for pair in live_pairs for name in pair), paired))
            retained = [replacements.get(source.name, path) for source, path in zip(files, retained)]
        current_item = jobs.current()
        generation = None
        if current_item is not None:
            current_row = current_item[0].data["items"][current_item[1] - 1]
            existing_receipt = current_row.get("receipt")
            recoverable_existing = isinstance(existing_receipt, dict) and bool(existing_receipt.get("identifiers"))
            _carry_created_proofs(proofs, existing_receipt)
            stage_raw = current_row.get("stage")
            stage_id = current_row.get("stage_identity")
            generation = {
                "stage": str(Path(stage_raw).resolve()) if isinstance(stage_raw, str) and stage_raw else None,
                "stage_identity": (
                    list(stage_id)
                    if isinstance(stage_id, list) and len(stage_id) == 2 and all(type(v) is int for v in stage_id)
                    else None
                ),
                "live_pairs": [],
                "other_files": staging.other_files(stage_raw, [
                    proof.path for proof in (*sources, *pair_inputs)]) if stage_raw else {},
            }
            by_name = {source.path.name: source.sha256 for source in sources}
            paired_inputs = iter(pair_inputs)
            for names, pair in (live_pairs or {}).items():
                generation["live_pairs"].append([
                    [by_name[name] for name in names if name in by_name], [next(paired_inputs).sha256 for _ in pair]])
        unique = list(dict.fromkeys(retained))
        first_indexes = {}
        for index, path in enumerate(retained):
            first_indexes.setdefault(path, index)
        source_indexes = [first_indexes[path] for path in unique]
        unique_proofs = [proofs[ownership.canonical(path)] for path in unique]
        staged_proofs = [proof for proof in proofs.values() if proof.created]
        receipt = ({"files": [proof.record() for proof in unique_proofs],
                    "staged": [proof.record() for proof in staged_proofs],
                    "identifiers": [],
                    "generation": generation}
                   if jobs.active() else {"identifiers": []})
        if jobs.active():
            if recoverable_existing:
                # Preserve the prior recoverable Photos receipt until this retry completes Photos import.
                jobs.record(pending_receipt=receipt)
            else:
                jobs.record(receipt=receipt, pending_receipt=None)
    importer = Path(__file__).with_name("import.applescript")
    for proof in (*sources, *pair_inputs, *proofs.values()):
        proof.verify(fresh=True)
    groups = _group_photos_paths(unique)
    existing_map = (
        lookup_library_filenames([group["name"] for group in groups], launch_if_stopped=True)
        if groups is not None else None
    )
    if existing_map is not None:
        resolved_ids = [None] * len(unique)
        import_positions = []
        for group in groups:
            existing_id = existing_map.get(group["name"])
            if existing_id:
                for pos in group["positions"]:
                    resolved_ids[pos] = existing_id
            else:
                import_positions.extend(group["positions"])
        paths_to_import = [unique[pos] for pos in import_positions]
        if paths_to_import:
            _, _, new_indexes, new_returned_ids = _run_photos_importer(
                importer, date_now, paths_to_import, skip_lookup=True,
            )
            indexes = [import_positions[index - 1] + 1 for index in new_indexes]
            if len(new_returned_ids) == len(paths_to_import):
                for pos, identifier in zip(import_positions, new_returned_ids):
                    resolved_ids[pos] = identifier
                returned_ids = resolved_ids
            else:
                returned_ids = []
        else:
            indexes = []
            returned_ids = resolved_ids
        saved = len(indexes)
        skipped = len(unique) - saved
    else:
        saved, skipped, indexes, returned_ids = _run_photos_importer(importer, date_now, unique)
    same_receipt_files = recoverable_existing and _same_receipt_files(
        existing_receipt.get("files", []), receipt.get("files", []))
    if same_receipt_files:
        existing_ids = list(existing_receipt.get("identifiers", []))
        saved_positions = set(indexes)
        if len(existing_ids) == len(unique):
            receipt["identifiers"] = [
                existing_ids[pos]
                if ((pos + 1) not in saved_positions and existing_ids[pos])
                else (returned_ids[pos] if pos < len(returned_ids) and returned_ids[pos] else existing_ids[pos])
                for pos in range(len(unique))
            ]
        elif not returned_ids:
            receipt["identifiers"] = existing_ids
        else:
            receipt["identifiers"] = returned_ids
    else:
        receipt["identifiers"] = returned_ids
    if jobs.active():
        if recoverable_existing:
            jobs.record(pending_receipt=receipt)
        else:
            jobs.record(receipt=receipt, pending_receipt=None)
    try:
        managed = verify_library_copies(ownership.FileList(unique, unique_proofs), receipt["identifiers"])
    except (OSError, RuntimeError, subprocess.TimeoutExpired) as error:
        detail = f"{error}\nOriginals are safe in: {originals_directory()}"
        if len(returned_ids) == len(unique) and all(asset_uuid(identifier) for identifier in receipt["identifiers"]):
            command = None
            # Verification-only recovery reads the saved receipt, even when a retry has a pending receipt.
            if current_item is not None and (
                not recoverable_existing
                or (same_receipt_files and existing_receipt["identifiers"] == receipt["identifiers"])
            ):
                journal, index = current_item
                item_option = f" --item {index}" if len(journal.data["items"]) > 1 else ""
                command = f"linkget recover {journal.identifier}{item_option} --verify"
            raise PhotosVerificationPending(detail, command) from error
        raise RuntimeError(detail) from error
    if jobs.active() and recoverable_existing:
        jobs.record(receipt=receipt, pending_receipt=None)
    # Verification consumes the same evidence; it never creates new authority.
    for proof in (*sources, *pair_inputs, *proofs.values()):
        proof.verify(fresh=True)
    if isinstance(managed, ownership.FileList):
        transfers.record_outputs(managed.proofs.values())
        if staged_proofs:
            with originals_lock():
                try:
                    referenced = referenced_originals(exclude=jobs.current())
                except (OSError, ValueError, RuntimeError, TypeError):
                    referenced = None
                current_receipt = receipt
                if referenced is not None:
                    for proof in staged_proofs:
                        if proof.path in referenced:
                            continue
                        transfers.verify_outputs()
                        for target in managed.proofs.values():
                            target.verify(fresh=True)
                        proof.remove()
                        if jobs.active() and current_receipt is not None:
                            current_receipt = prune_receipt(current_receipt, {proof.path})
                            jobs.record(receipt=current_receipt)
    # Legacy verification callbacks returning no evidence authorize no deletion.
    return [files[source_indexes[index - 1]] for index in indexes], skipped + len(files) - len(unique)
