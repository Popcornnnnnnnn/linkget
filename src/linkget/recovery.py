"""Save complete retained downloads or verify Photos receipts without downloading."""
from collections import Counter
from pathlib import Path
from contextlib import nullcontext
import re
import subprocess
from urllib.parse import urlsplit

if __package__:
    from . import jobs, media_limits, staging, transfers, ownership
    from .failures import PhotosVerificationPending, redact
    from .photos import originals_directory, originals_lock, prune_receipt, referenced_originals, verify_library_copies, digest
    from .media import inspect_files
    from .live import prepare_pairs, save_pairs
    from .output import saving_activity, batch_media
else:
    import jobs, media_limits, staging, transfers, ownership
    from failures import PhotosVerificationPending, redact
    from photos import originals_directory, originals_lock, prune_receipt, referenced_originals, verify_library_copies, digest
    from media import inspect_files
    from live import prepare_pairs, save_pairs
    from output import saving_activity, batch_media


def listing(status, records=None):
    found = False
    for journal in jobs.all_journals():
        for index, row in enumerate(journal.data["items"], 1):
            if row["status"] == "completed" and row.get("stage") and Path(row["stage"]).is_dir():
                status("Diagnostics", f"Task {journal.identifier} · item {index}: {row['stage']}")
            for path in row.get("previous_stages", []):
                if Path(path).is_dir():
                    status("Earlier files", f"Task {journal.identifier} · item {index}: {path}")
        pending = sorted(set(journal.incomplete() + journal.needs_verification()))
        if pending:
            found = True
            ready = sum(bool(journal.data["items"][i - 1].get("ready")) for i in pending)
            if records is not None:
                records.append({
                    "task_id": journal.identifier,
                    "pending_count": len(pending),
                    "ready_count": ready,
                    "pending_items": pending,
                })
            status("Task", f"{journal.identifier} · {len(pending)} need attention · {ready} ready to save")
            for index in pending:
                row = journal.data["items"][index - 1]
                try:
                    progress = transfers.summary(row)
                    if progress:
                        status("Media", f"Item {index}: {progress}")
                except (ValueError, TypeError):
                    status("Media", f"Item {index}: retained media manifest needs repair; use retry --redownload")
                if row.get("stage"):
                    status("Files kept", f"Item {index}: {row['stage']}")
                if row.get("receipt"):
                    status("Photos", f"Item {index} · retained import receipt available")
    root = originals_directory()
    count = sum(p.is_file() and not p.is_symlink() for p in root.iterdir()) if root.is_dir() else 0
    if count:
        status("Originals", f"{count} retained files · {root}")
        status("Safety", "Untracked originals are kept. Re-download their link to verify the Photos copy.")
    if not found:
        status("Recovery", "No unfinished task receipts")
    else:
        status("Next", "linkget retry TASK · linkget recover TASK · linkget recover TASK --verify")
    return 0


def remove_verified(records, root, *, protect_shared=False, removed_paths=None, on_removed=None, output_verifier=None):
    if records == []:
        return 0
    verify_outputs = output_verifier or transfers.verify_outputs
    jobs.verified_files(records, root)
    verify_outputs()
    removed = 0
    with originals_lock() if protect_shared else nullcontext():
        referenced = set()
        if protect_shared:
            try:
                referenced = referenced_originals(exclude=jobs.current())
            except (OSError, ValueError, RuntimeError, TypeError):
                return 0
        for record in records:
            # A matching old hash is a read check, never fresh cleanup authority.
            if record.get('created') is not True or 'file_identity' not in record:
                continue
            proof = ownership.FileProof.from_record(record)
            if protect_shared and proof.path in referenced:
                continue
            if proof.path.exists():
                verify_outputs()
                proof.remove()
                removed += 1
                if removed_paths is not None:
                    removed_paths.add(proof.path)
                if on_removed is not None:
                    on_removed(proof.path)
    return removed


def _record_managed_outputs(proofs):
    """Merge freshly verified Photos managed proofs without erasing earlier destination records."""
    proofs = list(proofs)
    for proof in proofs:
        proof.verify(fresh=True)
    current = jobs.current()
    if current:
        journal, index = current
        with journal.mutex:
            old = journal.data["items"][index - 1].get("destination_files", [])
            if not isinstance(old, list):
                raise ValueError("The destination receipt is invalid; originals were kept.")
            records = {}
            for entry in old:
                if isinstance(entry, dict) and isinstance(entry.get("path"), str):
                    records[entry["path"]] = entry
            for proof in proofs:
                records[str(proof.path)] = proof.record()
            journal.update(index, destination_files=list(records.values()))


def _valid_generation(receipt):
    gen = receipt.get("generation") if isinstance(receipt, dict) else None
    if not isinstance(gen, dict):
        return None
    stage = gen.get("stage")
    stage_id = gen.get("stage_identity")
    source_hashes = gen.get("source_hashes")
    if (not isinstance(stage, str) or not stage
            or not isinstance(stage_id, list) or len(stage_id) != 2 or any(type(v) is not int for v in stage_id)
            or not isinstance(source_hashes, list) or not source_hashes
            or any(not isinstance(h, str) or not re.fullmatch(r"[a-f0-9]{64}", h) for h in source_hashes)):
        return None
    return gen


def _stage_matches_generation(stage, gen):
    if gen is None:
        return False
    try:
        resolved = stage.resolve()
        return Path(gen["stage"]).resolve() == resolved and staging.identity(resolved) == gen["stage_identity"]
    except (OSError, ValueError, RuntimeError):
        return False


def _protect_non_generation_stages(row, gen):
    to_protect = []
    try:
        stage_paths = staging.paths(row)
    except (ValueError, TypeError):
        stage_paths = [row["stage"]] if isinstance(row.get("stage"), str) and row["stage"] else []
    for raw in stage_paths:
        path = Path(raw)
        if not path.is_symlink() and path.is_dir():
            if not _stage_matches_generation(path, gen):
                to_protect.append(path)
    if to_protect:
        transfers.protect(to_protect)


def _classify_verify_stage(row, receipt, receipt_files):
    """Classify the item's stage/ready state relative to the receipt being verified.

    Returns one of:
      ("same", None)               - stage (if any) is proven to be this receipt's generation.
      ("different", detail)        - valid newer/different download or unproven stage; keep & protect.
      ("invalid", error_message)   - missing/corrupted/invalid ready or stage evidence; keep receipt & fail.
    """
    ready = row.get("ready")
    gen = _valid_generation(receipt)
    protected_stages = row.get("protected_stages", [])
    if not isinstance(protected_stages, list) or any(not isinstance(value, str) for value in protected_stages):
        return "invalid", "The protected stage record is invalid; originals were kept."

    def is_protected(stage_raw, resolved_stage):
        return any(value == stage_raw or Path(value).resolve() == resolved_stage for value in protected_stages)

    if ready:
        if not isinstance(ready, dict):
            return "invalid", "The retained download receipt is invalid; originals were kept."
        stage_raw = row.get("stage")
        if not isinstance(stage_raw, str) or not stage_raw:
            return "invalid", "The staging folder is missing; originals were kept."
        stage = Path(stage_raw)
        if not stage.name.startswith("linkget-") or stage.is_symlink() or not stage.is_dir():
            return "invalid", "The staging folder changed; originals were kept."
        try:
            ready_files = jobs.verified_files(ready.get("files"), stage)
            prepared_records = ready.get("prepared", [])
            if not isinstance(prepared_records, list):
                return "invalid", "The retained Live Photo receipt is invalid; originals were kept."
            prepared_lists = [jobs.verified_files(pair, stage) for pair in prepared_records]
        except (OSError, ValueError, RuntimeError, TypeError) as error:
            return "invalid", str(error)
        resolved_stage = stage.resolve()
        if is_protected(stage_raw, resolved_stage):
            return "different", "ready"
        if "generation" in receipt:
            if gen is None or not _stage_matches_generation(stage, gen):
                return "different", "ready"
            ready_hashes = Counter(ready_files.proof(path).sha256 for path in ready_files)
            if ready_hashes == Counter(gen["source_hashes"]):
                return "same", None
            return "different", "ready"
        # Legacy receipt without generation metadata: require strict count-aware match
        # without collapsing repeated content in ready (if unsure, keep).
        receipt_sig = Counter((receipt_files.proof(path).sha256, path.suffix.lower()) for path in receipt_files)
        if not prepared_lists:
            ready_sig = Counter((ready_files.proof(path).sha256, path.suffix.lower()) for path in ready_files)
            return ("same", None) if (bool(ready_sig) and ready_sig == receipt_sig) else ("different", "ready")
        live_pairs = ready.get("live_pairs")
        if not isinstance(live_pairs, list) or len(live_pairs) != len(prepared_lists):
            return "different", "ready"
        ready_names = {path.name for path in ready_files}
        replacements = {}
        for names, pair_files in zip(live_pairs, prepared_lists):
            if (not isinstance(names, (list, tuple)) or len(names) != 2 or len(pair_files) != 2
                    or any(not isinstance(name, str) or name not in ready_names for name in names)):
                return "different", "ready"
            for name, pair_path in zip(names, pair_files):
                replacements[name] = (pair_files.proof(pair_path).sha256, pair_path.suffix.lower())
        expected_sig = Counter(
            replacements.get(path.name, (ready_files.proof(path).sha256, path.suffix.lower()))
            for path in ready_files
        )
        return ("same", None) if (bool(expected_sig) and expected_sig == receipt_sig) else ("different", "ready")

    # No ready set: check for an incomplete partial download first.
    if row.get("status") != "completed" and row.get("media_progress") is not None:
        return "different", "partial"

    # Without ready, a stage on disk may only be cleaned if the generation link proves it.
    stage_raw = row.get("stage")
    if isinstance(stage_raw, str) and stage_raw:
        stage = Path(stage_raw)
        if stage.is_symlink():
            return "different", "stage"
        if stage.is_dir():
            if not stage.name.startswith("linkget-"):
                return "different", "stage"
            resolved_stage = stage.resolve()
            if is_protected(stage_raw, resolved_stage):
                return "different", "stage"
            if _stage_matches_generation(stage, gen):
                return "same", None
            return "different", "stage"

    # Check if any existing previous_stages remain without a matching generation.
    try:
        existing_prev = [p for p in row.get("previous_stages", []) if Path(p).exists() or Path(p).is_symlink()]
    except (OSError, TypeError):
        return "different", "stage"
    if existing_prev and gen is None:
        return "different", "stage"
    return "same", None


def restore(journal, args, status, save_folder, import_photos, claimed=False, indices=None,
            audio_folder_resolver=None, records=None, on_failure=None):
    failures = 0
    with nullcontext() if claimed else journal.claim():
        indices = (sorted(set(journal.incomplete() + (journal.needs_verification() if args.verify else [])))
                   if indices is None else indices)
        if args.item is not None:
            if args.item not in indices:
                raise ValueError("That item is not unfinished in this task.")
            indices = [args.item]
        if not indices:
            status("Recovery", "No unfinished items")
            return 0
        for index in indices:
            row = journal.data["items"][index - 1]
            entry = {"item": index, "status": "failed"}
            try:
                with jobs.item(journal, index):
                    staging.remember_earlier(status)
                    if args.verify:
                        ready_ev = (row.get("ready") or {}).get("evidence", {})
                        media = ready_ev.get("files", [])
                        receipt = row.get("receipt")
                        if (getattr(args, "audio", False)
                                or (not receipt and (ready_ev.get("audio_mode") is True
                                                     or (bool(media) and all(record.get("kind") == "audio" for record in media))))):
                            raise ValueError("--verify applies to Photos imports only, not audio files.")
                        if not receipt or not receipt.get("identifiers"):
                            raise ValueError("No Photos import identifiers; use recover without --verify to save again.")
                        files = jobs.verified_files(receipt["files"], originals_directory())
                        staged = (ownership.FileList() if receipt.get('staged') == [] else
                                  jobs.verified_files(receipt["staged"], originals_directory()))
                        managed = verify_library_copies(files, receipt["identifiers"])
                        if not isinstance(managed, ownership.FileList):
                            raise RuntimeError('Managed copy verification supplied no file evidence; originals were kept.')
                        outcome, detail = _classify_verify_stage(row, receipt, files)
                        if outcome == "invalid":
                            stage_raw = row.get("stage")
                            if isinstance(stage_raw, str) and stage_raw:
                                stage_path = Path(stage_raw)
                                if stage_path.name.startswith("linkget-") and not stage_path.is_symlink() and stage_path.is_dir():
                                    transfers.protect([stage_path])
                            redownload_cmd = f"linkget retry {journal.identifier} --redownload"
                            raise ValueError(f"{detail} Use {redownload_cmd}.")
                        _record_managed_outputs(managed.proofs.values())
                        def verify_managed():
                            for target in managed.proofs.values():
                                target.verify(fresh=True)
                        with originals_lock():
                            current_receipt = receipt
                            def prune_removed_original(path):
                                nonlocal current_receipt
                                current_receipt = prune_receipt(current_receipt, {path})
                                jobs.record(receipt=current_receipt)
                            removed = remove_verified(
                                receipt["staged"],
                                originals_directory(),
                                protect_shared=True,
                                on_removed=prune_removed_original,
                                output_verifier=verify_managed,
                            )
                        kept = sum(path.exists() for path in set(staged))
                        retention = f" · {kept} kept" if kept else ""
                        status("Verified", f"Item {index} · Photos originals match · {removed} staged copies removed{retention}")
                        cleanup_folder = args.folder
                        if outcome == "different":
                            _protect_non_generation_stages(row, _valid_generation(receipt))
                            has_existing_staged = bool(current_receipt) and any(
                                Path(resource["path"]).exists() for resource in current_receipt.get("staged", [])
                            )
                            if current_receipt and not has_existing_staged:
                                jobs.record(receipt=None)
                            if has_existing_staged:
                                status("Files kept", "Verified Photos originals retained without cleanup ownership evidence", "33")
                            item_option = f" --item {index}" if len(journal.data["items"]) > 1 else ""
                            if detail == "ready":
                                recover_cmd = f"linkget recover {journal.identifier}{item_option}"
                                next_step = f"{recover_cmd} (or {recover_cmd} --folder PATH)"
                                status("Kept", f"Item {index} · newer download kept; item not completed", "33")
                                if row.get("stage"):
                                    status("Files kept", row["stage"])
                                status("Next", next_step)
                                entry.update(
                                    verified=True,
                                    removed_staged=removed,
                                    destination=str(cleanup_folder) if cleanup_folder else "Photos",
                                    status=row["status"],
                                    retained_ready=True,
                                    next_step=next_step,
                                )
                            elif detail == "partial":
                                next_step = f"linkget retry {journal.identifier}"
                                status("Kept", f"Item {index} · newer partial download kept; item not completed", "33")
                                if row.get("stage"):
                                    status("Files kept", row["stage"])
                                status("Next", next_step)
                                entry.update(
                                    verified=True,
                                    removed_staged=removed,
                                    destination=str(cleanup_folder) if cleanup_folder else "Photos",
                                    status=row["status"],
                                    retained_ready=False,
                                    next_step=next_step,
                                )
                            else:
                                if row.get("stage"):
                                    status("Files kept", row["stage"])
                                if row["status"] != "completed":
                                    jobs.record(status="completed")
                                entry.update(
                                    verified=True,
                                    removed_staged=removed,
                                    destination=str(cleanup_folder) if cleanup_folder else "Photos",
                                    status=row["status"],
                                )
                            continue
                        if row.get("stage"):
                            status("Files kept", row["stage"])
                        entry.update(verified=True, removed_staged=removed,
                                     destination=str(cleanup_folder) if cleanup_folder else "Photos")
                    else:
                        ready = row.get("ready")
                        if not ready:
                            raise ValueError("The download was incomplete; use linkget retry " + journal.identifier)
                        evidence = ready.get('evidence', {})
                        reference = evidence.get('reference', row.get('input', ''))
                        source = urlsplit(reference if '://' in reference else 'https://' + reference)
                        douyin = (evidence.get('site') == 'Douyin'
                                  or source.hostname in {'douyin.com', 'www.douyin.com', 'v.douyin.com'})
                        media = evidence.get('files', [])
                        saved_audio = (evidence.get("audio_mode") is True
                                       or (bool(media) and all(record.get("kind") == "audio" for record in media)))
                        if getattr(args, "audio", False) and not saved_audio:
                            raise ValueError("The retained download is not audio; use linkget retry TASK --redownload --audio.")
                        is_audio_item = saved_audio
                        if is_audio_item:
                            if getattr(args, "_explicit_photos", False) or getattr(args, "photos", False):
                                raise ValueError("Audio files cannot be imported into Photos. Use --folder.")
                            if getattr(args, "live_photos", False):
                                raise ValueError("--live-photos cannot be used with audio downloads.")
                            target_folder = args.folder
                            if target_folder is None and row.get("destination_folder"):
                                target_folder = Path(row["destination_folder"])
                            if target_folder is None and audio_folder_resolver is not None:
                                target_folder = audio_folder_resolver()
                            if target_folder is None:
                                raise ValueError("Audio recovery requires a folder. Pass --folder PATH or set linkget config --audio-folder PATH.")
                            if __package__:
                                from . import preflight
                            else:
                                import preflight
                            target_folder = preflight.writable_directory(target_folder)
                        else:
                            target_folder = args.folder
                            ordinary_video = bool(media) and all(record.get('kind') == 'video' for record in media)
                            if (douyin and not ordinary_video and (target_folder is None or args.live_photos)
                                    and evidence.get('motion_metadata_complete') is not True):
                                raise ValueError("Retained Douyin motion completeness is unknown. Refresh connector page data "
                                                 "and retry --redownload before Photos import or Live Photo packaging; "
                                                 "separate files can still be recovered with --folder.")
                        stage = Path(row.get("stage") or "")
                        if not stage.name.startswith("linkget-") or stage.is_symlink() or not stage.is_dir():
                            raise ValueError("The recorded staging folder is unavailable; use retry --redownload.")
                        files = jobs.verified_files(ready["files"], stage)
                        transfers.verify(files)
                        inspected = inspect_files(files)
                        batch_media(files)
                        if any(record.get("probe_ok") is False for record in inspected):
                            raise RuntimeError("Retained media failed format validation; files have been kept.")
                        max_dur = media_limits.parse_duration(args.max_duration) if getattr(args, "max_duration", None) else None
                        max_size = media_limits.parse_size(args.max_size) if getattr(args, "max_size", None) else None
                        if max_dur is not None or max_size is not None:
                            media_limits.check_file_limits(files, inspected, max_duration=max_dur, max_size=max_size)
                        pairs = []
                        if not is_audio_item and args.live_photos and ready.get("live_pairs"):
                            prepared = ready.get("prepared", [])
                            if prepared:
                                pairs = [jobs.verified_files(pair, stage) for pair in prepared]
                            else:
                                folder = Path(ready["files"][0]["path"]).parent.parent
                                # A previous failed packaging attempt may occupy the original directory.
                                import tempfile
                                directory = Path(tempfile.mkdtemp(prefix="live-recovery-", dir=folder))
                                directory.rmdir()
                                pairs = prepare_pairs(files, ready["live_pairs"], directory)
                                ready["prepared"] = [jobs.snapshot(pair) for pair in pairs]
                                jobs.record(ready=ready)
                        jobs.record(destination_files=[])
                        with saving_activity("Saving" if target_folder is not None else "Importing"):
                            if target_folder is not None:
                                saved, skipped = save_folder(files, target_folder)
                                if pairs:
                                    save_pairs(pairs, target_folder / "Live Photos")
                            elif pairs:
                                saved, skipped = import_photos(files, args.date_now, dict(zip(map(tuple, ready["live_pairs"]), pairs)))
                            else:
                                saved, skipped = import_photos(files, args.date_now)
                        transfers.verify(files)
                        transfers.verify_outputs()
                        if target_folder is not None:
                            jobs.record(destination_folder=str(target_folder.resolve()))
                        cleanup_folder = target_folder
                        dest_files = [item.get("path") for item in journal.data["items"][index - 1].get("destination_files", []) if item.get("path")]
                        entry.update(verified=False, destination=str(target_folder) if target_folder is not None else "Photos",
                                     saved_count=len(saved), skipped_count=skipped, saved_files=dest_files, audio_mode=is_audio_item)
                        status("Recovered", f"Item {index} · {len(saved)} saved · {skipped} duplicates")
                    staging.cleanup(status, cleanup_folder, photos_verified=args.verify)
                    jobs.record(status="completed")
                    entry["status"] = "completed"
            except (OSError, ValueError, RuntimeError, KeyError, TypeError, subprocess.TimeoutExpired) as error:
                failures += 1
                if on_failure is not None:
                    on_failure(error)
                entry["error"] = redact(error)
                status("Kept", f"Item {index}: {redact(error)}", "33")
                if isinstance(error, PhotosVerificationPending):
                    entry["next_step"] = error.next_step
                    status("Next", error.next_step)
            finally:
                if records is not None:
                    records.append(entry)
    return 1 if failures else 0
