---
name: verify-media-lifecycle
description: Formally verify linkget's shared Photos original protection, redownload receipt preservation, batch coordinator shutdown liveness, and detached read-task monotonicity invariants with TLA+ and TLC. Run before major updates or changes to destinations.py, photos.py, live.py, ownership.py, recovery.py, batch.py, runtime.py, cli.py, commands_wave2.py, read_tasks.py, read_store.py, content.py, or read_formats.py.
---

# Verify Linkget Media, Batch, and Read-Task Lifecycle

Checks the TLA+ model in `formal/LinkgetMediaLifecycle.tla` against the safety and liveness invariants governing content-addressed Photos originals across tasks, `--redownload` receipt preservation, batch coordinator exception shutdown, and detached read-task monotonicity.

## Coverage and Sync Record

- `sync_commit`: `6894b686f6596b75a0f663ef4e094f886ac510bc`
- **Covered files and symbols:**
  - `src/linkget/photos.py`: `originals_lock`, `referenced_originals`, `retain_originals`, `prune_receipt`
  - `src/linkget/jobs.py`: `Journal.update` (`pending_receipt`, `receipt`)
  - `src/linkget/live.py`: `_retention_lock`, `retain_pairs`
  - `src/linkget/destinations.py`: `_carry_created_proofs`, `_import_photos`
  - `src/linkget/recovery.py`: `remove_verified` (`on_removed`), `_protect_unverified`, `restore`
  - `src/linkget/ownership.py`: `FileProof.remove`, `FileProof._claim_and_remove`
  - `src/linkget/staging.py`: `remember`, `protect_unsaved`, `cleanup`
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
  git diff 6894b686f6596b75a0f663ef4e094f886ac510bc..HEAD -- src/linkget/photos.py src/linkget/jobs.py src/linkget/live.py src/linkget/destinations.py src/linkget/recovery.py src/linkget/ownership.py src/linkget/staging.py src/linkget/cli.py src/linkget/commands_wave2.py src/linkget/batch.py src/linkget/runtime.py src/linkget/read_tasks.py src/linkget/read_store.py src/linkget/content.py src/linkget/read_formats.py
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
8. **`NoNewerGenerationLoss`:** A newer `--redownload` (`genB`) always has a surviving copy, in its stage or intact in the folder it was saved to. `recover --verify` of the older receipt persists protection for `genB`'s stage (`TaskAProtectUnsaved`) before it removes an original or clears the receipt, so its own cleanup (`TaskACleanVerifiedStage`) and `linkget clean --apply` (`CleanApply`) keep it, including after a crash between any two steps and after the user replaces the saved copy. Until `genB` is saved, the item stays unfinished.
9. **`VerifiedDuplicateOnly`** requires complete stage eligibility and intact saved-copy evidence at unlink. Claiming a file persists protection and completion first, including when a crash leaves the claim on disk.

## Bounds, Assumptions, and Out of Scope

- **Bounds:** Four disjoint protocol branches selected from `Idle` (`photos`, `batch`, `read`, `duplicate`): 2 tasks sharing `orig1` plus unshared `orig2` with `--redownload` retry (both preserving `genA` and producing a newer `genB` stage/ready set whose folder save failed), separate protection, per-file pruning and stage cleanup steps (`TaskAProtectUnsaved`, `TaskARemoveOrig2`, `TaskARemoveOrig1`, `TaskACleanVerifiedStage`), folder recovery of `genB` (`TaskARecoverGenB`), post-save user replacement of the saved folder copy (`UserReplaceSavedB`), `CleanApply` (`linkget clean --apply`), one staged download, one cover attempt and separate stage cleanup; 1 batch coordinator with 1 worker entering `batch_interaction()` and at most 1 unhandled crash; 1 detached read task modeling separate lock acquisition (`ReadWorkerAcquireLock`), startup (`ReadWorkerBegin`), `.read-job.json` commit (`ReadCommitJob`), post-commit interrupt or hard crash, lock-held refresh (`ReadRefresh`), and lock release (`ReadWorkerReleaseLock`).
- The duplicate branch models one representative engine file. Eligibility abstracts the whole inventory, ownership and destination checks, including separate exports for requested subtitle and danmaku files. The matching saved copy can change after the atomic claim. `KeepDuplicate` covers restoration and interruption with protected leftovers. The model ends at unlink or retention, before empty directory cleanup.
- **Assumptions:** `fcntl.flock` on `.originals.lock`, `.lock`, and `.worker.lock` provides mutual exclusion on local POSIX filesystems; atomic rename/link (`os.replace` / `os.link`) is indivisible; `FileProof.verify()` detects in-place tampering; the SHA-256 comparison in `protect_unsaved()` is abstracted to `stageGen = "genA"` vs `"genB"`.
- **Out of scope (not modelled in TLA+):** More than one stage per item (`previous_stages`), cross-task folder checks in `staging.cleanup` and `retention._protected`, content rejected by the format check, `staging.discard_empty()`, receipts without `generation`, missing `ready` files, a partly finished verification followed by a changed Photos copy, files added to or edited in the imported stage, partial `media_progress`, Live Photo tool output, network/extractor retries, cookie/session recovery, Photos database locking, and subprocess internals. `tests/test_recovery_file_loss.py` covers earlier stages, cross-task folders, rejected content, `discard_empty()`, older receipts, missing `ready` files, resumed verification and changed imported stages with synthetic data. Partial `media_progress` during `--verify` has no dedicated test.

## Verified Status at `6894b686f6596b75a0f663ef4e094f886ac510bc`

- Since `be433f6`, `cli.py` adds dispatch, help and a failure hint for `linkget issue`. The issue command reads a receipt or JSON without writing task state. No lifecycle transitions changed. TLC generated 264 states, 143 distinct, depth 11. All nine invariants and `NoDeadlock` hold. Removing the `duplicate.intact` guard in a scratch copy violated `VerifiedDuplicateOnly` (exit 12). The destination replacement replay passed in `tests/test_lifecycle_invariants.py`.

### Prior verified status at `be433f6b3cdd7264251109fe758bbf00aab4a9ab`

- Since `2c84f34`, `ManagedCopyProof` in `ownership.py` re-reads a copy inside the Photos library when only its ctime moved, and `photos.py` and `staging.py` use it for those copies. It still rejects in-place tampering, and the model abstracts that check to `duplicate.intact`, so the model stays as it was. `tests/test_recovery_file_loss.py` covers both moved metadata and edits hidden behind an unchanged mtime. TLC generated 264 states, 143 distinct, depth 11, with no errors, and removing `/\ duplicate.intact` in `RemoveDuplicate` still fails with `VerifiedDuplicateOnly` (exit 12).

### Prior verified status at `2c84f34c4b30fccb6a3ad1412af06f60b3f20dcc`

- Since `858a76e`, `cli.py` only added `auth --use-browser` and asks again which browser to use for a site signed in that way. No modelled step changed, so the model stays as it was. TLC generated 264 states, 143 distinct, depth 11, with no errors, and replacing `/\ duplicate.intact` in `RemoveDuplicate` still fails with `VerifiedDuplicateOnly` (exit 12).

### Prior verified status at `858a76eceb3735c3d04369106e3aeeec7bd5e03f`

- Since `b38145b`, `cli.py` only added top-level dispatch and help text for `linkget sync`. No modelled media/Photos/batch/read step changed, so the model stays as it was. TLC generated 264 states, 143 distinct, depth 11, with 0 errors across all nine invariants and `NoDeadlock`, and removing `/\ duplicate.intact` in `RemoveDuplicate` still fails with `VerifiedDuplicateOnly` (exit 12).

### Prior verified status at `b38145b843c0db0d095cda964a1dcc97e594d7fd`

- Since `f92047b`, `cli.py` routes more links to yt-dlp and can turn a link into audio or an article before anything is downloaded, `recovery.py` prefers the recorded folder for audio, and `commands_wave2.py` lists one more account. No modelled step changed, so the model stays as it was. TLC gave the same result, and the `duplicate.intact` mutation still fails.
- Since `f3d97fa`, `cli.py` and `commands_wave2.py` only changed how account sign-ins are checked. No modelled step changed, so the model stays as it was. TLC gave the same result, and the `duplicate.intact` mutation still fails.
- Since `99f9e8a`, `cli.py` only sends direct video file links to the `--video` route and passes the requested quality on. Neither changes a modelled step, so the model stays as it was.
- Since `f4baf9f`, unselected subtitle languages need no export of their own, and the read worker always handles SIGINT. The model abstracts both: eligibility already covers the whole inventory, and cancellation is an interrupt whatever its delivery.
- The duplicate branch still models one file and its matching output. The source-to-export mapping, failed writes and linear hash budget are checked in `tests/test_recovery_file_loss.py`.
- TLC generated 264 states, 143 distinct, depth 11, with none left on the queue. All nine invariants and `NoDeadlock` hold.
- In a scratch copy, removing the `duplicate.intact` guard in `RemoveDuplicate` violated `VerifiedDuplicateOnly` in four transitions (exit 12). The replay in `tests/test_lifecycle_invariants.py` replaces or removes evidence during the atomic claim and checks protected leftovers on interruption.

### Prior verified status at `d8c3722312fc273456dc7bb3d7cf47b75ca6b99f`

- TLC generated 252 states, 135 distinct, depth 11, with none left on the queue. All eight invariants and `NoDeadlock` hold.
- **Scratch mutations (each rejected with `NoNewerGenerationLoss`, `exit 12`):**
  1. `TaskAProtectUnsaved` leaves `stageProtected` unchanged.
  2. `TaskARemoveOrig2` and `TaskARemoveOrig1` no longer wait for `contentChecked`, so an interruption can follow the cleared receipt before protection is persisted.
  3. `TaskACleanVerifiedStage` ignores `stageProtected`.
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
