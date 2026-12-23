\* TLA+ specification of linkget's critical media, batch, and detached read-task lifecycles.
\*
\* Code mapping (verified at sync_commit f4baf9fb75e98787083f117ea0ddc690a9e8853f):
\*   - Photos shared original staging, receipt recording, redownload preservation, and cleanup:
\*       src/linkget/ownership.py    (copy, FileProof.remove, FileProof._claim_and_remove)
\*       src/linkget/photos.py       (originals_lock, referenced_originals, retain_originals, prune_receipt)
\*       src/linkget/live.py         (_retention_lock, retain_pairs)
\*       src/linkget/destinations.py (_carry_created_proofs, _import_photos)
\*       src/linkget/recovery.py     (remove_verified, _protect_unverified, restore)
\*       src/linkget/staging.py      (remember, protect_unsaved, cleanup)
\*       src/linkget/cli.py          (_has_retained_receipt, download)
\*       src/linkget/commands_wave2.py (capture_library_cover)
\*   - Batch coordinator exception handling and worker interaction wake-up:
\*       src/linkget/batch.py        (_run)
\*       src/linkget/runtime.py      (batch_interaction, check_batch_cancelled)
\*   - Detached read-task monotonicity, worker lock check, and post-commit job durability:
\*       src/linkget/read_tasks.py   (_try_claim_worker, _job_completed, _refresh_locked, refresh, cancel, submit, worker)
\*       src/linkget/read_store.py   (save_job, unfinished)
\*       src/linkget/content.py      (read_videos, finish, .toutiao-download cleanup)
\*       src/linkget/read_formats.py (write_text)

\* Source selection (including direct quotes) and progress samples precede or
\* observe these transitions. Neither writes a receipt nor grants file ownership.
\* Retrying a changing Photos copy with the same identifiers leaves the receipt
\* unchanged. TaskAVerificationPending represents the exhausted verification check.
\* Download generation (stageGen/readyGen) links Task A's receipt to genA. If a
\* newer --redownload creates genB (even if genB is later recovered to a folder,
\* clearing readyGen, and the user replaces that saved copy), recover --verify on
\* genA's receipt protects genB's stage before it removes any original or clears
\* the receipt, so neither its own cleanup nor CleanApply (linkget clean --apply)
\* can delete the last remaining copy of genB, even after an interruption.
---- MODULE LinkgetMediaLifecycle ----
EXTENDS Naturals

VARIABLES
    duplicate,       \* Engine stage eligibility and current saved-copy evidence
    mode,            \* "idle", "photos", "batch", "read", "duplicate"
    \* Photos shared-original and cross-task receipt state (orig1 shared, orig2 Task A only)
    stagePhase,      \* "none", "import", "recovery", "captured", "cleaned"
    stagePresent,    \* The download stage is separate from both retained Photos originals.
    stageGen,        \* "none", "genA", "genB": generation held by the current stage on disk
    stageProtected,  \* BOOLEAN: current stage is persistently recorded in protected_stages
    contentChecked,  \* BOOLEAN: --verify compared stage content with the receipt (protect_unsaved)
    readyGen,        \* "none", "genA", "genB": generation of Task A's current ready set
    genBCreated,     \* BOOLEAN: newer generation B was ever created on disk
    readyBAlive,     \* BOOLEAN: newer generation B's staged file bytes exist on disk
    genBSaved,       \* BOOLEAN: newer generation B was ever saved to a destination folder
    savedBIntact,    \* BOOLEAN: the saved destination copy of genB is still intact
    itemCompleted,   \* BOOLEAN: Task A item marked completed (clearing ready in jobs.py)
    orig1,           \* "absent", "present", "deleted"
    orig2,           \* "absent", "present", "deleted"
    ownerA,          \* BOOLEAN: Task A holds creation-time FileProof (created=True)
    ownerB,          \* BOOLEAN: Task B holds creation-time FileProof (created=True)
    recA,            \* "none", "unverified", "verification_pending", "verified_kept", "cleared"
    recAOrig2,       \* BOOLEAN: Task A receipt still lists orig2
    recAId,          \* BOOLEAN: Task A recoverable receipt retains its Photos import identifier
    recB,            \* "none", "unverified", "cleared"
    redownloadTried, \* BOOLEAN: Task A attempted retry --redownload
    \* Batch coordinator and worker interaction state
    batchCoord,      \* "running", "failed", "stopped"
    workerWait,      \* "idle", "waiting_interaction", "exited"
    batchCancelled,  \* BOOLEAN: state["cancelled"] event
    \* Detached read-task and read-job monotonicity state
    readStatus,      \* "queued", "running", "completed", "cancelled", "failed", "interrupted"
    readTerminal,    \* "none", "completed", "cancelled", "failed", "interrupted"
    workerLock,      \* BOOLEAN: .worker.lock held by live detached worker
    cancelReq,       \* BOOLEAN: cancel_requested persisted under .lock
    jobStatus,       \* "running", "completed", "failed", "cancelled"
    jobEverDone,     \* BOOLEAN: .read-job.json ever committed status="completed"
    postCommitHit    \* BOOLEAN: post-commit interrupt observed after completion

vars == <<
    mode, stagePhase, stagePresent, stageGen, stageProtected, contentChecked,
    readyGen, genBCreated, readyBAlive, genBSaved, savedBIntact, itemCompleted,
    orig1, orig2, ownerA, ownerB, recA, recAOrig2, recAId, recB, redownloadTried,
    batchCoord, workerWait, batchCancelled,
    readStatus, readTerminal, workerLock, cancelReq, jobStatus, jobEverDone, postCommitHit
>>

TerminalRead == {"completed", "cancelled", "failed", "interrupted"}

Init ==
    /\ duplicate = [phase |-> "none", eligible |-> FALSE, intact |-> FALSE]
    /\ mode = "idle"
    /\ stagePhase = "none"
    /\ stagePresent = FALSE
    /\ stageGen = "none"
    /\ stageProtected = FALSE
    /\ contentChecked = FALSE
    /\ readyGen = "none"
    /\ genBCreated = FALSE
    /\ readyBAlive = FALSE
    /\ genBSaved = FALSE
    /\ savedBIntact = FALSE
    /\ itemCompleted = FALSE
    /\ orig1 = "absent"
    /\ orig2 = "absent"
    /\ ownerA = FALSE
    /\ ownerB = FALSE
    /\ recA = "none"
    /\ recAOrig2 = FALSE
    /\ recAId = FALSE
    /\ recB = "none"
    /\ redownloadTried = FALSE
    /\ batchCoord = "running"
    /\ workerWait = "idle"
    /\ batchCancelled = FALSE
    /\ readStatus = "queued"
    /\ readTerminal = "none"
    /\ workerLock = FALSE
    /\ cancelReq = FALSE
    /\ jobStatus = "running"
    /\ jobEverDone = FALSE
    /\ postCommitHit = FALSE

\* ---- Mode selection ----

StartPhotos ==
    /\ mode = "idle"
    /\ mode' = "photos"
    /\ stagePhase' = "import"
    /\ stagePresent' = TRUE
    /\ stageGen' = "genA"
    /\ stageProtected' = FALSE
    /\ contentChecked' = FALSE
    /\ readyGen' = "genA"
    /\ genBCreated' = FALSE
    /\ readyBAlive' = FALSE
    /\ genBSaved' = FALSE
    /\ savedBIntact' = FALSE
    /\ itemCompleted' = FALSE
    \* Task A stages orig1 (later shared) and orig2 (unique) with a recoverable receipt.
    /\ orig1' = "present"
    /\ orig2' = "present"
    /\ ownerA' = TRUE
    /\ recA' = "unverified"
    /\ recAOrig2' = TRUE
    /\ recAId' = TRUE
    /\ UNCHANGED <<duplicate, ownerB, recB, redownloadTried, batchCoord, workerWait, batchCancelled,
                   readStatus, readTerminal, workerLock, cancelReq, jobStatus, jobEverDone, postCommitHit>>

StartBatch ==
    /\ mode = "idle"
    /\ mode' = "batch"
    /\ UNCHANGED <<duplicate, stagePhase, stagePresent, stageGen, stageProtected, contentChecked,
                   readyGen, genBCreated, readyBAlive, genBSaved, savedBIntact, itemCompleted,
                   orig1, orig2, ownerA, ownerB, recA, recAOrig2, recAId, recB, redownloadTried,
                   batchCoord, workerWait, batchCancelled,
                   readStatus, readTerminal, workerLock, cancelReq, jobStatus, jobEverDone, postCommitHit>>

StartRead ==
    /\ mode = "idle"
    /\ mode' = "read"
    /\ UNCHANGED <<duplicate, stagePhase, stagePresent, stageGen, stageProtected, contentChecked,
                   readyGen, genBCreated, readyBAlive, genBSaved, savedBIntact, itemCompleted,
                   orig1, orig2, ownerA, ownerB, recA, recAOrig2, recAId, recB, redownloadTried,
                   batchCoord, workerWait, batchCancelled,
                   readStatus, readTerminal, workerLock, cancelReq, jobStatus, jobEverDone, postCommitHit>>

\* ---- Photos shared-original, --redownload receipt preservation, and partial cleanup transitions ----

TaskBStage ==
    /\ mode = "photos"
    /\ orig1 = "present"
    /\ recB = "none"
    \* Both pruning steps hold originals_lock. B cannot join between them.
    /\ recAOrig2
    \* Task B observes existing shared orig1 (created=False) and persists its receipt under originals_lock().
    /\ ownerB' = FALSE
    /\ recB' = "unverified"
    /\ UNCHANGED <<duplicate, stagePhase, stagePresent, stageGen, stageProtected, contentChecked,
                   readyGen, genBCreated, readyBAlive, genBSaved, savedBIntact, itemCompleted,
                   mode, orig1, orig2, ownerA, recA, recAOrig2, recAId, redownloadTried,
                   batchCoord, workerWait, batchCancelled,
                   readStatus, readTerminal, workerLock, cancelReq, jobStatus, jobEverDone, postCommitHit>>

TaskARedownload ==
    /\ mode = "photos"
    /\ recA \in {"unverified", "verification_pending", "verified_kept"}
    /\ ~redownloadTried
    \* _import_photos keeps existing recoverable receipt when identifiers exist until retry succeeds.
    /\ redownloadTried' = TRUE
    /\ UNCHANGED <<duplicate, stagePhase, stagePresent, stageGen, stageProtected, contentChecked,
                   readyGen, genBCreated, readyBAlive, genBSaved, savedBIntact, itemCompleted,
                   mode, orig1, orig2, ownerA, ownerB, recA, recAOrig2, recAId, recB,
                   batchCoord, workerWait, batchCancelled,
                   readStatus, readTerminal, workerLock, cancelReq, jobStatus, jobEverDone, postCommitHit>>

TaskARedownloadNewReady ==
    /\ mode = "photos"
    /\ stagePhase = "recovery"
    /\ recA \in {"verification_pending", "verified_kept"}
    /\ readyGen = "genA"
    /\ ~redownloadTried
    \* retry --redownload --folder downloads newer content genB into a new stage whose save fails:
    \* A's recoverable receipt stays intact while ready and current stage now hold genB on disk.
    /\ redownloadTried' = TRUE
    /\ stageGen' = "genB"
    /\ stageProtected' = FALSE
    /\ contentChecked' = FALSE
    /\ readyGen' = "genB"
    /\ genBCreated' = TRUE
    /\ readyBAlive' = TRUE
    /\ genBSaved' = FALSE
    /\ savedBIntact' = FALSE
    /\ itemCompleted' = FALSE
    /\ UNCHANGED <<duplicate, stagePhase, stagePresent, mode, orig1, orig2, ownerA, ownerB, recA, recAOrig2, recAId, recB,
                   batchCoord, workerWait, batchCancelled,
                   readStatus, readTerminal, workerLock, cancelReq, jobStatus, jobEverDone, postCommitHit>>

TaskAVerificationPending ==
    /\ mode = "photos"
    /\ recA = "unverified"
    \* The import returned identifiers. A managed-copy verification error leaves the receipt and originals available.
    /\ recA' = "verification_pending"
    \* Failed imports retain staging for recovery; recover --verify does not run the download tail.
    /\ stagePhase' = "recovery"
    /\ UNCHANGED <<duplicate, stagePresent, stageGen, stageProtected, contentChecked,
                   readyGen, genBCreated, readyBAlive, genBSaved, savedBIntact, itemCompleted,
                   mode, orig1, orig2, ownerA, ownerB, recAOrig2, recAId, recB, redownloadTried,
                   batchCoord, workerWait, batchCancelled,
                   readStatus, readTerminal, workerLock, cancelReq, jobStatus, jobEverDone, postCommitHit>>

\* A successful import either removed both retained originals, or pruned
\* only the unique one while B still needs the shared one. The download
\* tail reads its own stage in either case. A failed or skipped attempt
\* grants no cleanup authority and has the same effect as success here.
CaptureCover ==
    /\ mode = "photos" /\ stagePhase = "import" /\ stagePresent
    /\ ~recAOrig2
    /\ (recA = "cleared" \/ (recA = "verified_kept" /\ recB = "unverified"))
    /\ stagePhase' = "captured"
    /\ stagePresent' = stagePresent
    /\ UNCHANGED <<duplicate, mode, stageGen, stageProtected, contentChecked,
                   readyGen, genBCreated, readyBAlive, genBSaved, savedBIntact, itemCompleted,
                   orig1, orig2, ownerA, ownerB, recA, recAOrig2, recAId, recB, redownloadTried,
                   batchCoord, workerWait, batchCancelled,
                   readStatus, readTerminal, workerLock, cancelReq, jobStatus, jobEverDone, postCommitHit>>

CleanupStage ==
    /\ mode = "photos" /\ stagePhase = "captured"
    /\ stagePhase' = "cleaned"
    /\ stagePresent' = FALSE
    /\ readyGen' = "none"
    /\ itemCompleted' = TRUE
    /\ UNCHANGED <<duplicate, mode, stageGen, stageProtected, contentChecked, genBCreated, readyBAlive, genBSaved, savedBIntact,
                   orig1, orig2, ownerA, ownerB, recA, recAOrig2, recAId, recB, redownloadTried,
                   batchCoord, workerWait, batchCancelled,
                   readStatus, readTerminal, workerLock, cancelReq, jobStatus, jobEverDone, postCommitHit>>

\* recover --verify first persists protection for a stage whose content the receipt
\* does not cover. It is a separate step: a crash may follow this or any later step.
TaskAProtectUnsaved ==
    /\ mode = "photos"
    /\ stagePhase = "recovery"
    /\ recA \in {"verification_pending", "verified_kept"}
    /\ ~contentChecked
    /\ contentChecked' = TRUE
    /\ stageProtected' = (stageProtected \/ stageGen = "genB")
    /\ UNCHANGED <<duplicate, stagePhase, stagePresent, stageGen,
                   readyGen, genBCreated, readyBAlive, genBSaved, savedBIntact, itemCompleted,
                   mode, orig1, orig2, ownerA, ownerB, recA, recAOrig2, recAId, recB, redownloadTried,
                   batchCoord, workerWait, batchCancelled,
                   readStatus, readTerminal, workerLock, cancelReq, jobStatus, jobEverDone, postCommitHit>>

TaskARemoveOrig2 ==
    /\ mode = "photos"
    /\ (stagePhase = "recovery" => contentChecked)
    /\ recA \in {"unverified", "verification_pending", "verified_kept"}
    /\ orig1 = "present"
    /\ orig2 = "present"
    /\ recAOrig2 = TRUE
    /\ ownerA = TRUE
    \* Normal verification or recover --verify succeeds, then cleanup removes orig2 and immediately prunes recAOrig2.
    /\ orig2' = "deleted"
    /\ recAOrig2' = FALSE
    /\ recA' = "verified_kept"
    /\ UNCHANGED <<duplicate, stagePhase, stagePresent, stageGen, stageProtected, contentChecked,
                   readyGen, genBCreated, readyBAlive, genBSaved, savedBIntact, itemCompleted,
                   mode, orig1, ownerA, ownerB, recAId, recB, redownloadTried,
                   batchCoord, workerWait, batchCancelled,
                   readStatus, readTerminal, workerLock, cancelReq, jobStatus, jobEverDone, postCommitHit>>

TaskARemoveOrig1 ==
    /\ mode = "photos"
    /\ recA \in {"unverified", "verified_kept"}
    /\ (stagePhase = "recovery" => contentChecked)
    /\ ~recAOrig2
    /\ recB /= "unverified"
    /\ orig1 = "present"
    \* Only remove shared orig1 once orig2 is pruned and no other task references orig1.
    /\ orig1' = IF ownerA THEN "deleted" ELSE orig1
    /\ recA' = "cleared"
    /\ UNCHANGED <<duplicate, stagePhase, stagePresent, stageGen, stageProtected, contentChecked,
                   readyGen, genBCreated, readyBAlive, genBSaved, savedBIntact, itemCompleted,
                   mode, orig2, ownerA, ownerB, recAOrig2, recAId, recB, redownloadTried,
                   batchCoord, workerWait, batchCancelled,
                   readStatus, readTerminal, workerLock, cancelReq, jobStatus, jobEverDone, postCommitHit>>

\* After the receipt is cleared, staging.cleanup removes only an unprotected stage.
TaskACleanVerifiedStage ==
    /\ mode = "photos"
    /\ stagePhase = "recovery"
    /\ stagePresent
    /\ recA = "cleared"
    /\ readyGen \in {"genA", "none"}
    /\ ~stageProtected
    /\ stagePhase' = "cleaned"
    /\ stagePresent' = FALSE
    /\ readyGen' = "none"
    /\ readyBAlive' = (readyBAlive /\ stageGen /= "genB")
    /\ itemCompleted' = TRUE
    /\ UNCHANGED <<duplicate, mode, stageGen, stageProtected, contentChecked, genBCreated, genBSaved, savedBIntact,
                   orig1, orig2, ownerA, ownerB, recA, recAOrig2, recAId, recB, redownloadTried,
                   batchCoord, workerWait, batchCancelled,
                   readStatus, readTerminal, workerLock, cancelReq, jobStatus, jobEverDone, postCommitHit>>

TaskARecoverGenB ==
    /\ mode = "photos"
    /\ stagePhase = "recovery"
    /\ readyGen = "genB"
    /\ readyBAlive
    /\ ~itemCompleted
    \* Folder recovery saves genB. Stage cleanup only removes the stage once A's receipt is cleared
    \* and the stage is not protected.
    /\ genBSaved' = TRUE
    /\ savedBIntact' = TRUE
    /\ readyGen' = "none"
    /\ itemCompleted' = TRUE
    /\ IF recA = "cleared" /\ ~stageProtected
       THEN /\ stagePhase' = "cleaned"
            /\ stagePresent' = FALSE
            /\ readyBAlive' = FALSE
       ELSE /\ UNCHANGED <<stagePhase, stagePresent, readyBAlive>>
    /\ UNCHANGED <<duplicate, mode, stageGen, stageProtected, contentChecked, genBCreated, orig1, orig2, ownerA, ownerB, recA, recAOrig2, recAId, recB, redownloadTried,
                   batchCoord, workerWait, batchCancelled,
                   readStatus, readTerminal, workerLock, cancelReq, jobStatus, jobEverDone, postCommitHit>>

UserReplaceSavedB ==
    /\ mode = "photos"
    /\ savedBIntact
    /\ readyBAlive
    \* After folder recovery of genB while its stage still survives, the user replaces/edits
    \* the saved folder copy; the stage now holds the only remaining copy of genB.
    /\ savedBIntact' = FALSE
    /\ UNCHANGED <<duplicate, mode, stagePhase, stagePresent, stageGen, stageProtected, contentChecked,
                   readyGen, genBCreated, readyBAlive, genBSaved, itemCompleted,
                   orig1, orig2, ownerA, ownerB, recA, recAOrig2, recAId, recB, redownloadTried,
                   batchCoord, workerWait, batchCancelled,
                   readStatus, readTerminal, workerLock, cancelReq, jobStatus, jobEverDone, postCommitHit>>

CleanApply ==
    /\ mode = "photos"
    /\ stagePhase = "recovery"
    /\ stagePresent
    /\ itemCompleted
    /\ recA = "cleared"
    /\ ~stageProtected
    \* linkget clean --apply --older-than 0s removes any completed, unreceipted, unprotected stage.
    /\ stagePhase' = "cleaned"
    /\ stagePresent' = FALSE
    /\ readyBAlive' = FALSE
    /\ UNCHANGED <<duplicate, mode, stageGen, stageProtected, contentChecked, readyGen, genBCreated, genBSaved, savedBIntact, itemCompleted,
                   orig1, orig2, ownerA, ownerB, recA, recAOrig2, recAId, recB, redownloadTried,
                   batchCoord, workerWait, batchCancelled,
                   readStatus, readTerminal, workerLock, cancelReq, jobStatus, jobEverDone, postCommitHit>>

TaskBVerify ==
    /\ mode = "photos"
    /\ recB = "unverified"
    /\ orig1 = "present"
    \* Task B verifies Photos copy; ownerB=FALSE never deletes orig1 and clears its own receipt.
    /\ recB' = "cleared"
    /\ UNCHANGED <<duplicate, stagePhase, stagePresent, stageGen, stageProtected, contentChecked,
                   readyGen, genBCreated, readyBAlive, genBSaved, savedBIntact, itemCompleted,
                   mode, orig1, orig2, ownerA, ownerB, recA, recAOrig2, recAId, redownloadTried,
                   batchCoord, workerWait, batchCancelled,
                   readStatus, readTerminal, workerLock, cancelReq, jobStatus, jobEverDone, postCommitHit>>

\* ---- Batch coordinator and worker interaction transitions ----

WorkerBlockInteraction ==
    /\ mode = "batch"
    /\ batchCoord = "running"
    /\ workerWait = "idle"
    /\ workerWait' = "waiting_interaction"
    /\ UNCHANGED <<duplicate, stagePhase, stagePresent, stageGen, stageProtected, contentChecked,
                   readyGen, genBCreated, readyBAlive, genBSaved, savedBIntact, itemCompleted,
                   mode, orig1, orig2, ownerA, ownerB, recA, recAOrig2, recAId, recB, redownloadTried,
                   batchCoord, batchCancelled,
                   readStatus, readTerminal, workerLock, cancelReq, jobStatus, jobEverDone, postCommitHit>>

CoordServeInteraction ==
    /\ mode = "batch"
    /\ batchCoord = "running"
    /\ workerWait = "waiting_interaction"
    /\ workerWait' = "exited"
    /\ UNCHANGED <<duplicate, stagePhase, stagePresent, stageGen, stageProtected, contentChecked,
                   readyGen, genBCreated, readyBAlive, genBSaved, savedBIntact, itemCompleted,
                   mode, orig1, orig2, ownerA, ownerB, recA, recAOrig2, recAId, recB, redownloadTried,
                   batchCoord, batchCancelled,
                   readStatus, readTerminal, workerLock, cancelReq, jobStatus, jobEverDone, postCommitHit>>

CoordUnhandledCrash ==
    /\ mode = "batch"
    /\ batchCoord = "running"
    \* batch.py except BaseException sets state["cancelled"] before executor.shutdown(wait=True).
    /\ batchCoord' = "failed"
    /\ batchCancelled' = TRUE
    /\ UNCHANGED <<duplicate, stagePhase, stagePresent, stageGen, stageProtected, contentChecked,
                   readyGen, genBCreated, readyBAlive, genBSaved, savedBIntact, itemCompleted,
                   mode, orig1, orig2, ownerA, ownerB, recA, recAOrig2, recAId, recB, redownloadTried,
                   workerWait,
                   readStatus, readTerminal, workerLock, cancelReq, jobStatus, jobEverDone, postCommitHit>>

WorkerWakeOnCancel ==
    /\ mode = "batch"
    /\ workerWait = "waiting_interaction"
    /\ batchCancelled = TRUE
    /\ workerWait' = "exited"
    /\ UNCHANGED <<duplicate, stagePhase, stagePresent, stageGen, stageProtected, contentChecked,
                   readyGen, genBCreated, readyBAlive, genBSaved, savedBIntact, itemCompleted,
                   mode, orig1, orig2, ownerA, ownerB, recA, recAOrig2, recAId, recB, redownloadTried,
                   batchCoord, batchCancelled,
                   readStatus, readTerminal, workerLock, cancelReq, jobStatus, jobEverDone, postCommitHit>>

CoordFinishShutdown ==
    /\ mode = "batch"
    /\ batchCoord \in {"running", "failed"}
    /\ (workerWait = "exited" \/ (batchCoord = "failed" /\ workerWait = "idle"))
    /\ batchCoord' = "stopped"
    /\ workerWait' = "exited"
    /\ UNCHANGED <<duplicate, stagePhase, stagePresent, stageGen, stageProtected, contentChecked,
                   readyGen, genBCreated, readyBAlive, genBSaved, savedBIntact, itemCompleted,
                   mode, orig1, orig2, ownerA, ownerB, recA, recAOrig2, recAId, recB, redownloadTried,
                   batchCancelled,
                   readStatus, readTerminal, workerLock, cancelReq, jobStatus, jobEverDone, postCommitHit>>

\* ---- Detached read-task and read-job monotonicity transitions ----

ReadPreSpawnFail ==
    /\ mode = "read"
    /\ readStatus = "queued"
    /\ ~workerLock
    /\ ~cancelReq
    \* Pre-spawn Popen error marks receipt failed before any worker exists.
    /\ readStatus' = "failed"
    /\ readTerminal' = "failed"
    /\ UNCHANGED <<duplicate, stagePhase, stagePresent, stageGen, stageProtected, contentChecked,
                   readyGen, genBCreated, readyBAlive, genBSaved, savedBIntact, itemCompleted,
                   mode, orig1, orig2, ownerA, ownerB, recA, recAOrig2, recAId, recB, redownloadTried,
                   batchCoord, workerWait, batchCancelled,
                   workerLock, cancelReq, jobStatus, jobEverDone, postCommitHit>>

ReadCancelRequest ==
    /\ mode = "read"
    /\ readStatus \in {"queued", "running"}
    /\ ~cancelReq
    \* cancel() re-checks terminal status under .lock; never mutates terminal receipts.
    /\ cancelReq' = TRUE
    /\ UNCHANGED <<duplicate, stagePhase, stagePresent, stageGen, stageProtected, contentChecked,
                   readyGen, genBCreated, readyBAlive, genBSaved, savedBIntact, itemCompleted,
                   mode, orig1, orig2, ownerA, ownerB, recA, recAOrig2, recAId, recB, redownloadTried,
                   batchCoord, workerWait, batchCancelled,
                   readStatus, readTerminal, workerLock, jobStatus, jobEverDone, postCommitHit>>

ReadWorkerAcquireLock ==
    /\ mode = "read"
    /\ readStatus = "queued"
    /\ ~workerLock
    \* Worker opens and flocks .worker.lock before updating queued -> running.
    /\ workerLock' = TRUE
    /\ UNCHANGED <<duplicate, stagePhase, stagePresent, stageGen, stageProtected, contentChecked,
                   readyGen, genBCreated, readyBAlive, genBSaved, savedBIntact, itemCompleted,
                   mode, orig1, orig2, ownerA, ownerB, recA, recAOrig2, recAId, recB, redownloadTried,
                   batchCoord, workerWait, batchCancelled,
                   readStatus, readTerminal, cancelReq, jobStatus, jobEverDone, postCommitHit>>

ReadWorkerBegin ==
    /\ mode = "read"
    /\ readStatus = "queued"
    /\ workerLock = TRUE
    /\ IF cancelReq
       THEN /\ readStatus' = "cancelled"
            /\ readTerminal' = "cancelled"
       ELSE /\ readStatus' = "running"
            /\ readTerminal' = readTerminal
    /\ UNCHANGED <<duplicate, stagePhase, stagePresent, stageGen, stageProtected, contentChecked,
                   readyGen, genBCreated, readyBAlive, genBSaved, savedBIntact, itemCompleted,
                   mode, orig1, orig2, ownerA, ownerB, recA, recAOrig2, recAId, recB, redownloadTried,
                   batchCoord, workerWait, batchCancelled,
                   workerLock, cancelReq, jobStatus, jobEverDone, postCommitHit>>

ReadCommitJob ==
    /\ mode = "read"
    /\ readStatus = "running"
    /\ workerLock = TRUE
    /\ jobStatus = "running"
    \* content.finish writes export, content.json, and .read-job.json (status="completed").
    /\ jobStatus' = "completed"
    /\ jobEverDone' = TRUE
    /\ UNCHANGED <<duplicate, stagePhase, stagePresent, stageGen, stageProtected, contentChecked,
                   readyGen, genBCreated, readyBAlive, genBSaved, savedBIntact, itemCompleted,
                   mode, orig1, orig2, ownerA, ownerB, recA, recAOrig2, recAId, recB, redownloadTried,
                   batchCoord, workerWait, batchCancelled,
                   readStatus, readTerminal, workerLock, cancelReq, postCommitHit>>

ReadWorkerFinalizeSuccess ==
    /\ mode = "read"
    /\ readStatus = "running"
    /\ workerLock = TRUE
    /\ jobEverDone = TRUE
    \* Normal worker exit persists terminal completed on task receipt under .lock.
    /\ readStatus' = "completed"
    /\ readTerminal' = "completed"
    /\ UNCHANGED <<duplicate, stagePhase, stagePresent, stageGen, stageProtected, contentChecked,
                   readyGen, genBCreated, readyBAlive, genBSaved, savedBIntact, itemCompleted,
                   mode, orig1, orig2, ownerA, ownerB, recA, recAOrig2, recAId, recB, redownloadTried,
                   batchCoord, workerWait, batchCancelled,
                   workerLock, cancelReq, jobStatus, jobEverDone, postCommitHit>>

ReadPostCommitInterrupt ==
    /\ mode = "read"
    /\ readStatus = "running"
    /\ workerLock = TRUE
    /\ jobEverDone = TRUE
    /\ ~postCommitHit
    \* Interrupt after .read-job.json commit: worker.finally checks _job_completed and reconciles to completed.
    /\ postCommitHit' = TRUE
    /\ readStatus' = "completed"
    /\ readTerminal' = "completed"
    /\ UNCHANGED <<duplicate, stagePhase, stagePresent, stageGen, stageProtected, contentChecked,
                   readyGen, genBCreated, readyBAlive, genBSaved, savedBIntact, itemCompleted,
                   mode, orig1, orig2, ownerA, ownerB, recA, recAOrig2, recAId, recB, redownloadTried,
                   batchCoord, workerWait, batchCancelled,
                   workerLock, cancelReq, jobStatus, jobEverDone>>

ReadWorkerCancelFinish ==
    /\ mode = "read"
    /\ readStatus = "running"
    /\ workerLock = TRUE
    /\ cancelReq = TRUE
    /\ jobStatus = "running"
    /\ jobStatus' = "cancelled"
    /\ readStatus' = "cancelled"
    /\ readTerminal' = "cancelled"
    /\ UNCHANGED <<duplicate, stagePhase, stagePresent, stageGen, stageProtected, contentChecked,
                   readyGen, genBCreated, readyBAlive, genBSaved, savedBIntact, itemCompleted,
                   mode, orig1, orig2, ownerA, ownerB, recA, recAOrig2, recAId, recB, redownloadTried,
                   batchCoord, workerWait, batchCancelled,
                   workerLock, cancelReq, jobEverDone, postCommitHit>>

ReadWorkerCrash ==
    /\ mode = "read"
    /\ readStatus \in {"queued", "running"}
    /\ workerLock = TRUE
    \* Hard worker crash releases OS .worker.lock before finalizing task receipt.
    /\ workerLock' = FALSE
    /\ UNCHANGED <<duplicate, stagePhase, stagePresent, stageGen, stageProtected, contentChecked,
                   readyGen, genBCreated, readyBAlive, genBSaved, savedBIntact, itemCompleted,
                   mode, orig1, orig2, ownerA, ownerB, recA, recAOrig2, recAId, recB, redownloadTried,
                   batchCoord, workerWait, batchCancelled,
                   readStatus, readTerminal, cancelReq, jobStatus, jobEverDone, postCommitHit>>

ReadRefresh ==
    /\ mode = "read"
    /\ readStatus \in {"queued", "running"}
    /\ ~workerLock
    \* _refresh_locked holds _try_claim_worker across read-task status write and reconciles _job_completed.
    /\ LET next == IF jobEverDone THEN "completed" ELSE IF cancelReq THEN "cancelled" ELSE "interrupted"
       IN /\ readStatus' = next
          /\ readTerminal' = next
    /\ UNCHANGED <<duplicate, stagePhase, stagePresent, stageGen, stageProtected, contentChecked,
                   readyGen, genBCreated, readyBAlive, genBSaved, savedBIntact, itemCompleted,
                   mode, orig1, orig2, ownerA, ownerB, recA, recAOrig2, recAId, recB, redownloadTried,
                   batchCoord, workerWait, batchCancelled,
                   workerLock, cancelReq, jobStatus, jobEverDone, postCommitHit>>

ReadWorkerReleaseLock ==
    /\ mode = "read"
    /\ readStatus \in TerminalRead
    /\ workerLock = TRUE
    /\ workerLock' = FALSE
    /\ UNCHANGED <<duplicate, stagePhase, stagePresent, stageGen, stageProtected, contentChecked,
                   readyGen, genBCreated, readyBAlive, genBSaved, savedBIntact, itemCompleted,
                   mode, orig1, orig2, ownerA, ownerB, recA, recAOrig2, recAId, recB, redownloadTried,
                   batchCoord, workerWait, batchCancelled,
                   readStatus, readTerminal, cancelReq, jobStatus, jobEverDone, postCommitHit>>

\* ---- Terminal stuttering so TLC NoDeadlock holds in legitimate end states ----

Done ==
    /\ ( \/ (mode = "photos"
              /\ recA = "cleared" /\ ~recAOrig2 /\ recB \in {"none", "cleared"}
              /\ readyGen = "none"
              /\ (stagePhase = "cleaned" \/ (stagePhase = "recovery" /\ stageProtected /\ itemCompleted)))
         \/ (mode = "batch" /\ batchCoord = "stopped" /\ workerWait = "exited")
         \/ (mode = "read" /\ readStatus \in TerminalRead /\ ~workerLock) )
    /\ UNCHANGED <<vars, duplicate>>

\* One engine file, with eligibility summarising the whole stage, including
\* requested text exports. Intact refers to this file's matching output. A claim
\* moves bytes to quarantine. A crash there leaves a completed, protected item.
StartDuplicate ==
    /\ mode = "idle"
    /\ mode' = "duplicate"
    /\ duplicate' \in [phase : {"checked"}, eligible : BOOLEAN, intact : {TRUE}]
    /\ UNCHANGED <<stagePhase, stagePresent, stageGen, stageProtected, contentChecked,
                   readyGen, genBCreated, readyBAlive, genBSaved, savedBIntact, itemCompleted,
                   orig1, orig2, ownerA, ownerB, recA, recAOrig2, recAId, recB, redownloadTried,
                   batchCoord, workerWait, batchCancelled,
                   readStatus, readTerminal, workerLock, cancelReq, jobStatus, jobEverDone, postCommitHit>>

ClaimDuplicate ==
    /\ mode = "duplicate" /\ duplicate.phase = "checked" /\ duplicate.eligible
    /\ duplicate' = [duplicate EXCEPT !.phase = "claimed"]
    /\ stageProtected' = TRUE /\ itemCompleted' = TRUE
    /\ UNCHANGED <<mode, stagePhase, stagePresent, stageGen, contentChecked,
                   readyGen, genBCreated, readyBAlive, genBSaved, savedBIntact,
                   orig1, orig2, ownerA, ownerB, recA, recAOrig2, recAId, recB, redownloadTried,
                   batchCoord, workerWait, batchCancelled,
                   readStatus, readTerminal, workerLock, cancelReq, jobStatus, jobEverDone, postCommitHit>>

ReplaceDuplicateCopy ==
    /\ mode = "duplicate" /\ duplicate.phase = "claimed" /\ duplicate.intact
    /\ duplicate' = [duplicate EXCEPT !.intact = FALSE]
    /\ UNCHANGED vars

RemoveDuplicate ==
    /\ mode = "duplicate" /\ duplicate.phase = "claimed"
    /\ duplicate.intact
    /\ duplicate' = [duplicate EXCEPT !.phase = "removed"]
    /\ UNCHANGED vars

KeepDuplicate ==
    /\ mode = "duplicate"
    /\ (duplicate.phase = "claimed" \/ (duplicate.phase = "checked" /\ ~duplicate.eligible))
    /\ duplicate' = [duplicate EXCEPT !.phase = "kept"]
    /\ UNCHANGED vars

DuplicateDone ==
    /\ mode = "duplicate" /\ duplicate.phase \in {"removed", "kept"}
    /\ UNCHANGED <<vars, duplicate>>

Next ==
    \/ StartDuplicate
    \/ ClaimDuplicate
    \/ ReplaceDuplicateCopy
    \/ RemoveDuplicate
    \/ KeepDuplicate
    \/ DuplicateDone
    \/ StartPhotos
    \/ StartBatch
    \/ StartRead
    \/ TaskBStage
    \/ TaskARedownload
    \/ TaskARedownloadNewReady
    \/ TaskAVerificationPending
    \/ CaptureCover
    \/ CleanupStage
    \/ TaskAProtectUnsaved
    \/ TaskARemoveOrig2
    \/ TaskARemoveOrig1
    \/ TaskACleanVerifiedStage
    \/ TaskARecoverGenB
    \/ UserReplaceSavedB
    \/ CleanApply
    \/ TaskBVerify
    \/ WorkerBlockInteraction
    \/ CoordServeInteraction
    \/ CoordUnhandledCrash
    \/ WorkerWakeOnCancel
    \/ CoordFinishShutdown
    \/ ReadPreSpawnFail
    \/ ReadCancelRequest
    \/ ReadWorkerAcquireLock
    \/ ReadWorkerBegin
    \/ ReadCommitJob
    \/ ReadWorkerFinalizeSuccess
    \/ ReadPostCommitInterrupt
    \/ ReadWorkerCancelFinish
    \/ ReadWorkerCrash
    \/ ReadRefresh
    \/ ReadWorkerReleaseLock
    \/ Done

VerifiedDuplicateOnly ==
    (mode = "duplicate") =>
        /\ (duplicate.phase = "removed" => (duplicate.eligible /\ duplicate.intact))
        /\ (duplicate.phase \in {"claimed", "removed"} => duplicate.eligible)
        /\ ((duplicate.phase /= "checked" /\ duplicate.eligible) => (itemCompleted /\ stageProtected))

\* ---- Safety Invariants ----

StageSurvivesCover ==
    stagePresent = (stagePhase \in {"import", "recovery", "captured"})

NoNewerGenerationLoss ==
    (mode = "photos" /\ genBCreated) =>
        /\ (savedBIntact \/ readyBAlive)
        /\ (~genBSaved => (readyGen = "genB" /\ ~itemCompleted /\ stagePresent))

NoCrossTaskOriginalLoss ==
    /\ ((recA \in {"unverified", "verification_pending"} \/ recB = "unverified") => orig1 = "present")
    /\ (recAOrig2 => orig2 = "present")

NoUnverifiedReceiptLoss ==
    (mode = "photos" /\ orig1 = "present" /\ ownerA) =>
        (recA \in {"unverified", "verification_pending", "verified_kept"} /\ recAId)

SingleOriginalOwner ==
    ~(ownerA /\ ownerB)

NoCoordShutdownDeadlock ==
    batchCoord = "failed" => batchCancelled = TRUE

MonotonicReadTerminal ==
    /\ (readTerminal /= "none" => readStatus = readTerminal)
    /\ (jobEverDone => jobStatus = "completed")
    /\ ((jobEverDone /\ readStatus \in TerminalRead) => readStatus = "completed")

NoStaleInterruptWhileLocked ==
    workerLock => readStatus /= "interrupted"

====
