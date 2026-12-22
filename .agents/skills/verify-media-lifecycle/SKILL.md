---
name: verify-media-lifecycle
description: Formally verify linkget's shared Photos original protection, redownload receipt preservation, batch coordinator shutdown liveness, and detached read-task monotonicity invariants with TLA+ and TLC. Run before major updates or changes to destinations.py, photos.py, live.py, ownership.py, recovery.py, batch.py, runtime.py, cli.py, commands_wave2.py, read_tasks.py, read_store.py, content.py, or read_formats.py.
---

# Verify Linkget Media, Batch, and Read-Task Lifecycle

Checks the TLA+ model in `formal/LinkgetMediaLifecycle.tla` against the safety and liveness invariants governing content-addressed Photos originals across tasks, `--redownload` receipt preservation, batch coordinator exception shutdown, and detached read-task monotonicity.

## Coverage and Sync Record

- `sync_commit`: `4b2b6c5ef386c98d746351449c54deb2be5338d6`
- **Covered files and symbols:**
  - `src/linkget/photos.py`: `originals_lock`, `referenced_originals`, `retain_originals`, `prune_receipt`
  - `src/linkget/jobs.py`: `Journal.update` (`pending_receipt`, `receipt`)
  - `src/linkget/live.py`: `_retention_lock`, `retain_pairs`
  - `src/linkget/destinations.py`: `_carry_created_proofs`, `_import_photos`
  - `src/linkget/recovery.py`: `remove_verified` (`on_removed`, `output_verifier`), `_classify_verify_stage`, `_protect_non_generation_stages`, `restore`
  - `src/linkget/cli.py`: `_has_retained_receipt`, `download`
  - `src/linkget/commands_wave2.py`: `capture_library_cover`
  - `src/linkget/batch.py`: `_run`
  - `src/linkget/runtime.py`: `batch_interaction`, `check_batch_cancelled`
  - `src/linkget/read_tasks.py`: `update`, `_try_claim_worker`, `_job_completed`, `_refresh_locked`, `refresh`, `cancel`, `submit`, `worker`
  - `src/linkget/read_store.py`: `save_job`, `unfinished`
  - `src/linkget/content.py`: `read_videos`, `finish`, `.toutiao-download` cleanup
  - `src/linkget/read_formats.py`: `write_text`
- **Check for code drift since last sync:**
  ```sh
  git diff 4b2b6c5ef386c98d746351449c54deb2be5338d6..HEAD -- src/linkget/photos.py src/linkget/jobs.py src/linkget/live.py src/linkget/destinations.py src/linkget/recovery.py src/linkget/cli.py src/linkget/commands_wave2.py src/linkget/batch.py src/linkget/runtime.py src/linkget/read_tasks.py src/linkget/read_store.py src/linkget/content.py src/linkget/read_formats.py
  ```

If covered files changed after `sync_commit`, update `formal/LinkgetMediaLifecycle.tla` and confirm it accurately models `HEAD` (including a mutation check) before moving `sync_commit` forward.

## Verified Properties (Invariants)

1. **`NoCrossTaskOriginalLoss`:** Neither a shared content-addressed file in `originals/` (`orig1`) nor an unremoved receipt entry (`recAOrig2 => orig2 = "present"`) is deleted while still referenced by an active Photos receipt; per-file pruning immediately updates the persisted receipt after each unlinked file (`TaskARemoveOrig2`).
2. **`NoUnverifiedReceiptLoss`:** A failed managed-copy check preserves the Photos import identifiers for verification-only recovery. Retrying a task with `--redownload` never drops an existing recoverable Photos receipt or overwrites its verified import identifiers on a duplicate skip (`saved_positions` check + `pending_receipt`) while staged originals remain on disk.
3. **`SingleOriginalOwner`:** Concurrent staging of the same original grants creation-time cleanup ownership (`created=True`) to at most one task.
4. **`NoCoordShutdownDeadlock` (and `NoDeadlock`):** An unhandled exception in the batch coordinator always sets `state["cancelled"]` before `executor.shutdown(wait=True)`, waking any worker blocked in `batch_interaction()`; per-file Photos cleanup pruning ensures follow-up verification reaches completion cleanly after partial failures or shared-original holds.
5. **`MonotonicReadTerminal`:** Once a detached read task reaches a terminal status (`completed`, `cancelled`, `failed`, `interrupted`) or a read job commits `completed` in `.read-job.json`, neither concurrent cancellation, refresh, post-commit interrupts (`worker` `finally`), nor hard-crash `refresh()` reconciliation regress the status away from `completed`.
6. **`NoStaleInterruptWhileLocked`:** `read_tasks.refresh()` acquires `.worker.lock` across its terminal status write (`_try_claim_worker`), never marking a task `interrupted` while a live detached worker holds `.worker.lock`.
7. **`StageSurvivesCover`:** Requires the download stage to remain intact until explicit cleanup. A failed managed-copy check keeps the stage for recovery. The cover attempt cannot remove the stage even while another receipt holds a shared original.
8. **`NoNewerGenerationLoss`:** Once a `--redownload` creates a newer `ready` generation (`genB`) whose folder save failed while an older Photos receipt (`genA`) remains pending, verifying that old receipt cleans only `genA`'s retained originals and persistently protects `genB`'s stage (`stageProtected = TRUE`). Even if `genB` was recovered to a folder first (clearing `readyGen`) and the user later replaces that saved folder copy (`UserReplaceSavedB`), neither `recover --verify` (`TaskARemoveOrig1`) nor `linkget clean --apply` (`CleanApply`) may delete the last surviving copy of `genB` (`savedBIntact \/ readyBAlive`), and before `genB` is saved it remains `ready` and unfinished.

## Bounds, Assumptions, and Out of Scope

- **Bounds:** Three disjoint protocol branches selected from `Idle` (`photos`, `batch`, `read`): 2 tasks sharing `orig1` plus unshared `orig2` with `--redownload` retry (both preserving `genA` and producing a newer `genB` stage/ready set whose folder save failed), per-file cleanup/pruning (`TaskARemoveOrig2`, `TaskARemoveOrig1`), folder recovery of `genB` (`TaskARecoverGenB`), post-save user replacement of the saved folder copy (`UserReplaceSavedB`), `CleanApply` (`linkget clean --apply`), one staged download, one cover attempt and separate stage cleanup; 1 batch coordinator with 1 worker entering `batch_interaction()` and at most 1 unhandled crash; 1 detached read task modeling separate lock acquisition (`ReadWorkerAcquireLock`), startup (`ReadWorkerBegin`), `.read-job.json` commit (`ReadCommitJob`), post-commit interrupt or hard crash, lock-held refresh (`ReadRefresh`), and lock release (`ReadWorkerReleaseLock`).
- **Assumptions:** `fcntl.flock` on `.originals.lock`, `.lock`, and `.worker.lock` provides mutual exclusion on local POSIX filesystems; atomic rename/link (`os.replace` / `os.link`) is indivisible; `FileProof.verify()` detects in-place tampering; `_classify_verify_stage()` generation-link matching (`stage` path + `stage_identity` + `source_hashes`) is abstracted to `stageGen = "genA"` vs `"genB"`.
- **Out of scope (not modelled in TLA+):** Cross-task folder/duplicate overlap checks in `staging.cleanup` and `retention._protected`, `transfers.invalidate()` and legacy `FormatValidationError` stage protection, `staging.discard_empty()` on X Article promotion, legacy receipts without `generation` metadata, missing/corrupt `ready` evidence during `--verify`, partial non-ready `media_progress` retention, Live Photo transformed-output retention, network/extractor retries, cookie/session recovery flows, AppleScript/Photos internal database locking, and ffmpeg/whisper/Swift/ExifTool subprocess internals. Narrow offline unit tests in `tests/test_recovery_file_loss.py` and `tests/test_file_ownership.py` exercise specific synthetic regressions for the stage/recovery/cleanup paths above, while real external tools, Photos database locking, and live network/cookie flows remain unmodelled and untested offline.

## Verified Status at `4b2b6c5ef386c98d746351449c54deb2be5338d6`

- Download generation and persistent stage protection (`stageGen`, `stageProtected`, `readyGen`, `genBCreated`, `readyBAlive`, `genBSaved`, `savedBIntact`, `itemCompleted`, `UserReplaceSavedB`, `CleanApply`) model `retry --redownload --folder` producing a newer `genB` stage while an older Photos receipt (`genA`) is pending, including folder recovery of `genB` followed by user replacement of the saved copy before `recover --verify` and `linkget clean --apply`.
- TLC generated 189 states, 103 distinct, depth 10, with 0 states left on the queue. All eight invariants (`StageSurvivesCover`, `NoNewerGenerationLoss`, `NoCrossTaskOriginalLoss`, `NoUnverifiedReceiptLoss`, `SingleOriginalOwner`, `NoCoordShutdownDeadlock`, `MonotonicReadTerminal`, `NoStaleInterruptWhileLocked`) and `NoDeadlock` hold.
- **Scratch mutation proofs (both rejected with `NoNewerGenerationLoss`, `exit 12`):**
  1. Checking `readyGen /= "genB"` instead of `stageGen = "genA"` in `TaskARemoveOrig1` (unfixed P0 when `ready` was cleared by folder recovery of `genB` and the user replaced the saved copy) fails in 10 states (`StartPhotos -> ... -> TaskARedownloadNewReady -> TaskARecoverGenB -> UserReplaceSavedB -> ... -> TaskARemoveOrig1`).
  2. Omitting `stageProtected' = TRUE` in `TaskARemoveOrig1` fails in 11 states when `CleanApply` subsequently deletes the unprotected `genB` stage after `UserReplaceSavedB`.
- **Prior verified status at `97a8387af667691982d7091b880717f186b657dd`:**
  - Scratch mutation changing `stagePresent' = stagePresent` in `CaptureCover` to `stagePresent' = IF recB = "unverified" THEN FALSE ELSE stagePresent` failed in 4 steps with `StageSurvivesCover`.
- **Prior mutation proofs at `9f871e49f1a5e8f5c126163696e2d2472e00e2a9` (all exited non-zero):**
  1. Clearing `recAId` on `TaskARedownload` breaks `NoUnverifiedReceiptLoss` in 2 steps.
  2. Deleting `orig2` in `TaskARemoveOrig2` without immediately clearing `recAOrig2` breaks `NoCrossTaskOriginalLoss` in 2 steps and `NoDeadlock` in 5 steps.
  3. Removing `recB /= "unverified"` in `TaskARemoveOrig1` breaks `NoCrossTaskOriginalLoss` and `NoDeadlock` in 4 steps.
  4. Dropping `~workerLock` in `ReadRefresh` breaks `NoStaleInterruptWhileLocked` in 3 steps.
  5. Regressing `readStatus` to `"cancelled"` in `ReadPostCommitInterrupt` breaks `MonotonicReadTerminal` in 5 steps.
- **Regression tests:** Replayed offline in `tests/test_recovery_file_loss.py`, `tests/test_lifecycle_invariants.py`, `tests/test_photos.py`, and `tests/test_lookup_speed.py` alongside the full offline suite (0 failures).

Treat any violation of these invariants or `NoDeadlock` as a release blocker.

## How to Run

Run `formal/LinkgetMediaLifecycle.tla` with the `/statechart` skill (writing output to a fresh folder under `/tmp`, never inside the repository):

- Model: `formal/LinkgetMediaLifecycle.tla`
- Config: `formal/LinkgetMediaLifecycle.cfg`
- View: `formal/linkget-view.mjs`
- Output: a new or empty folder under `/tmp` (for example `/tmp/linkget-statechart-run`)

*Contributor fallback (without `/statechart`):* run standard TLC with `formal/LinkgetMediaLifecycle.cfg` and `formal/LinkgetMediaLifecycle.tla`.

## Interpreting Results and Upkeep Rules

- **Never weaken an invariant** or shrink bounds solely to make TLC pass.
- **Replay every violation:** Before changing product code, replay the shortest counterexample path against the real Python modules in `tests/test_lifecycle_invariants.py` using isolated temporary directories. If the sequence is impossible in real code, fix the model drift instead.
- **Separate commits:** Keep formal spec and skill updates (`formal/`, `.agents/skills/`, `AGENTS.md`) separate from product bug fixes.
