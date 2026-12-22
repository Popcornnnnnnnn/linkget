\* TLA+ specification of linkget's critical media, batch, and detached read-task lifecycles.
\*
\* Code mapping (verified at sync_commit 4245cac21020e9ad43e1141470713e033abc6fd9):
\*   - Photos shared original staging, receipt recording, redownload preservation, and cleanup:
\*       src/linkget/ownership.py    (copy, FileProof.remove)
\*       src/linkget/photos.py       (originals_lock, referenced_originals, retain_originals, prune_receipt)
\*       src/linkget/live.py         (_retention_lock, retain_pairs)
\*       src/linkget/destinations.py (_carry_created_proofs, _import_photos)
\*       src/linkget/recovery.py     (remove_verified, _ready_matches_receipt, restore)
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
\* Download generation (readyGen) tracks whether Task A's ready set matches the
\* receipt (genA) or came from a newer --redownload (genB); recover --verify cleans
\* only receipt originals and leaves genB intact and recoverable until saved.
---- MODULE LinkgetMediaLifecycle ----
EXTENDS Naturals

VARIABLES
    mode,            \* "idle", "photos", "batch", "read"
    \* Photos shared-original and cross-task receipt state (orig1 shared, orig2 Task A only)
    stagePhase,      \* "none", "import", "recovery", "captured", "cleaned"
    stagePresent,    \* The download stage is separate from both retained Photos originals.
    readyGen,        \* "none", "genA", "genB": generation of Task A's current ready set
    genBCreated,     \* BOOLEAN: newer generation B was ever created on disk
    readyBAlive,     \* BOOLEAN: newer generation B's staged file bytes exist on disk
    genBSaved,       \* BOOLEAN: newer generation B has been saved to a destination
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
    mode, stagePhase, stagePresent, readyGen, genBCreated, readyBAlive, genBSaved, itemCompleted,
    orig1, orig2, ownerA, ownerB, recA, recAOrig2, recAId, recB, redownloadTried,
    batchCoord, workerWait, batchCancelled,
    readStatus, readTerminal, workerLock, cancelReq, jobStatus, jobEverDone, postCommitHit
>>

TerminalRead == {"completed", "cancelled", "failed", "interrupted"}

Init ==
    /\ mode = "idle"
    /\ stagePhase = "none"
    /\ stagePresent = FALSE
    /\ readyGen = "none"
    /\ genBCreated = FALSE
    /\ readyBAlive = FALSE
    /\ genBSaved = FALSE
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
    /\ readyGen' = "genA"
    /\ genBCreated' = FALSE
    /\ readyBAlive' = FALSE
    /\ genBSaved' = FALSE
    /\ itemCompleted' = FALSE
    \* Task A stages orig1 (later shared) and orig2 (unique) with a recoverable receipt.
    /\ orig1' = "present"
    /\ orig2' = "present"
    /\ ownerA' = TRUE
    /\ recA' = "unverified"
    /\ recAOrig2' = TRUE
    /\ recAId' = TRUE
    /\ UNCHANGED <<ownerB, recB, redownloadTried, batchCoord, workerWait, batchCancelled,
                   readStatus, readTerminal, workerLock, cancelReq, jobStatus, jobEverDone, postCommitHit>>

StartBatch ==
    /\ mode = "idle"
    /\ mode' = "batch"
    /\ UNCHANGED <<stagePhase, stagePresent, readyGen, genBCreated, readyBAlive, genBSaved, itemCompleted,
                   orig1, orig2, ownerA, ownerB, recA, recAOrig2, recAId, recB, redownloadTried,
                   batchCoord, workerWait, batchCancelled,
                   readStatus, readTerminal, workerLock, cancelReq, jobStatus, jobEverDone, postCommitHit>>

StartRead ==
    /\ mode = "idle"
    /\ mode' = "read"
    /\ UNCHANGED <<stagePhase, stagePresent, readyGen, genBCreated, readyBAlive, genBSaved, itemCompleted,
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
    /\ UNCHANGED <<stagePhase, stagePresent, readyGen, genBCreated, readyBAlive, genBSaved, itemCompleted,
                   mode, orig1, orig2, ownerA, recA, recAOrig2, recAId, redownloadTried,
                   batchCoord, workerWait, batchCancelled,
                   readStatus, readTerminal, workerLock, cancelReq, jobStatus, jobEverDone, postCommitHit>>

TaskARedownload ==
    /\ mode = "photos"
    /\ recA \in {"unverified", "verification_pending", "verified_kept"}
    /\ ~redownloadTried
    \* _import_photos keeps existing recoverable receipt when identifiers exist until retry succeeds.
    /\ redownloadTried' = TRUE
    /\ UNCHANGED <<stagePhase, stagePresent, readyGen, genBCreated, readyBAlive, genBSaved, itemCompleted,
                   mode, orig1, orig2, ownerA, ownerB, recA, recAOrig2, recAId, recB,
                   batchCoord, workerWait, batchCancelled,
                   readStatus, readTerminal, workerLock, cancelReq, jobStatus, jobEverDone, postCommitHit>>

TaskARedownloadNewReady ==
    /\ mode = "photos"
    /\ stagePhase = "recovery"
    /\ recA \in {"verification_pending", "verified_kept"}
    /\ readyGen = "genA"
    /\ ~redownloadTried
    \* retry --redownload --folder downloads newer content genB whose save fails:
    \* A's recoverable receipt stays intact while ready now points to genB on disk.
    /\ redownloadTried' = TRUE
    /\ readyGen' = "genB"
    /\ genBCreated' = TRUE
    /\ readyBAlive' = TRUE
    /\ genBSaved' = FALSE
    /\ itemCompleted' = FALSE
    /\ UNCHANGED <<stagePhase, stagePresent, mode, orig1, orig2, ownerA, ownerB, recA, recAOrig2, recAId, recB,
                   batchCoord, workerWait, batchCancelled,
                   readStatus, readTerminal, workerLock, cancelReq, jobStatus, jobEverDone, postCommitHit>>

TaskAVerificationPending ==
    /\ mode = "photos"
    /\ recA = "unverified"
    \* The import returned identifiers. A managed-copy verification error leaves the receipt and originals available.
    /\ recA' = "verification_pending"
    \* Failed imports retain staging for recovery; recover --verify does not run the download tail.
    /\ stagePhase' = "recovery"
    /\ UNCHANGED <<stagePresent, readyGen, genBCreated, readyBAlive, genBSaved, itemCompleted,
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
    /\ UNCHANGED <<mode, readyGen, genBCreated, readyBAlive, genBSaved, itemCompleted,
                   orig1, orig2, ownerA, ownerB, recA, recAOrig2, recAId, recB, redownloadTried,
                   batchCoord, workerWait, batchCancelled,
                   readStatus, readTerminal, workerLock, cancelReq, jobStatus, jobEverDone, postCommitHit>>

CleanupStage ==
    /\ mode = "photos" /\ stagePhase = "captured"
    /\ stagePhase' = "cleaned"
    /\ stagePresent' = FALSE
    /\ readyGen' = "none"
    /\ itemCompleted' = TRUE
    /\ UNCHANGED <<mode, genBCreated, readyBAlive, genBSaved, orig1, orig2, ownerA, ownerB, recA, recAOrig2, recAId, recB, redownloadTried,
                   batchCoord, workerWait, batchCancelled,
                   readStatus, readTerminal, workerLock, cancelReq, jobStatus, jobEverDone, postCommitHit>>

TaskARemoveOrig2 ==
    /\ mode = "photos"
    /\ recA \in {"unverified", "verification_pending", "verified_kept"}
    /\ orig1 = "present"
    /\ orig2 = "present"
    /\ recAOrig2 = TRUE
    /\ ownerA = TRUE
    \* Normal verification or recover --verify succeeds, then cleanup removes orig2 and immediately prunes recAOrig2.
    /\ orig2' = "deleted"
    /\ recAOrig2' = FALSE
    /\ recA' = "verified_kept"
    /\ UNCHANGED <<stagePhase, stagePresent, readyGen, genBCreated, readyBAlive, genBSaved, itemCompleted,
                   mode, orig1, ownerA, ownerB, recAId, recB, redownloadTried,
                   batchCoord, workerWait, batchCancelled,
                   readStatus, readTerminal, workerLock, cancelReq, jobStatus, jobEverDone, postCommitHit>>

TaskARemoveOrig1 ==
    /\ mode = "photos"
    /\ recA \in {"unverified", "verified_kept"}
    /\ ~recAOrig2
    /\ recB /= "unverified"
    /\ orig1 = "present"
    \* Only remove shared orig1 once orig2 is pruned and no other task references orig1.
    \* During recover --verify, clean the stage and mark completed only if ready matches
    \* this receipt's generation (genA) or was already cleared (none); never touch genB.
    /\ orig1' = IF ownerA THEN "deleted" ELSE orig1
    /\ recA' = "cleared"
    /\ IF stagePhase = "recovery" /\ readyGen /= "genB"
       THEN /\ stagePhase' = "cleaned"
            /\ stagePresent' = FALSE
            /\ readyGen' = "none"
            /\ itemCompleted' = TRUE
       ELSE /\ UNCHANGED <<stagePhase, stagePresent, readyGen, itemCompleted>>
    /\ UNCHANGED <<mode, genBCreated, readyBAlive, genBSaved, orig2, ownerA, ownerB, recAOrig2, recAId, recB, redownloadTried,
                   batchCoord, workerWait, batchCancelled,
                   readStatus, readTerminal, workerLock, cancelReq, jobStatus, jobEverDone, postCommitHit>>

TaskARecoverGenB ==
    /\ mode = "photos"
    /\ stagePhase = "recovery"
    /\ readyGen = "genB"
    /\ readyBAlive
    /\ ~itemCompleted
    \* Folder recovery saves genB. Stage cleanup only removes the stage once A's receipt is cleared.
    /\ genBSaved' = TRUE
    /\ readyGen' = "none"
    /\ itemCompleted' = TRUE
    /\ IF recA = "cleared"
       THEN /\ stagePhase' = "cleaned"
            /\ stagePresent' = FALSE
            /\ readyBAlive' = FALSE
       ELSE /\ UNCHANGED <<stagePhase, stagePresent, readyBAlive>>
    /\ UNCHANGED <<mode, genBCreated, orig1, orig2, ownerA, ownerB, recA, recAOrig2, recAId, recB, redownloadTried,
                   batchCoord, workerWait, batchCancelled,
                   readStatus, readTerminal, workerLock, cancelReq, jobStatus, jobEverDone, postCommitHit>>

TaskBVerify ==
    /\ mode = "photos"
    /\ recB = "unverified"
    /\ orig1 = "present"
    \* Task B verifies Photos copy; ownerB=FALSE never deletes orig1 and clears its own receipt.
    /\ recB' = "cleared"
    /\ UNCHANGED <<stagePhase, stagePresent, readyGen, genBCreated, readyBAlive, genBSaved, itemCompleted,
                   mode, orig1, orig2, ownerA, ownerB, recA, recAOrig2, recAId, redownloadTried,
                   batchCoord, workerWait, batchCancelled,
                   readStatus, readTerminal, workerLock, cancelReq, jobStatus, jobEverDone, postCommitHit>>

\* ---- Batch coordinator and worker interaction transitions ----

WorkerBlockInteraction ==
    /\ mode = "batch"
    /\ batchCoord = "running"
    /\ workerWait = "idle"
    /\ workerWait' = "waiting_interaction"
    /\ UNCHANGED <<stagePhase, stagePresent, readyGen, genBCreated, readyBAlive, genBSaved, itemCompleted,
                   mode, orig1, orig2, ownerA, ownerB, recA, recAOrig2, recAId, recB, redownloadTried,
                   batchCoord, batchCancelled,
                   readStatus, readTerminal, workerLock, cancelReq, jobStatus, jobEverDone, postCommitHit>>

CoordServeInteraction ==
    /\ mode = "batch"
    /\ batchCoord = "running"
    /\ workerWait = "waiting_interaction"
    /\ workerWait' = "exited"
    /\ UNCHANGED <<stagePhase, stagePresent, readyGen, genBCreated, readyBAlive, genBSaved, itemCompleted,
                   mode, orig1, orig2, ownerA, ownerB, recA, recAOrig2, recAId, recB, redownloadTried,
                   batchCoord, batchCancelled,
                   readStatus, readTerminal, workerLock, cancelReq, jobStatus, jobEverDone, postCommitHit>>

CoordUnhandledCrash ==
    /\ mode = "batch"
    /\ batchCoord = "running"
    \* batch.py except BaseException sets state["cancelled"] before executor.shutdown(wait=True).
    /\ batchCoord' = "failed"
    /\ batchCancelled' = TRUE
    /\ UNCHANGED <<stagePhase, stagePresent, readyGen, genBCreated, readyBAlive, genBSaved, itemCompleted,
                   mode, orig1, orig2, ownerA, ownerB, recA, recAOrig2, recAId, recB, redownloadTried,
                   workerWait,
                   readStatus, readTerminal, workerLock, cancelReq, jobStatus, jobEverDone, postCommitHit>>

WorkerWakeOnCancel ==
    /\ mode = "batch"
    /\ workerWait = "waiting_interaction"
    /\ batchCancelled = TRUE
    /\ workerWait' = "exited"
    /\ UNCHANGED <<stagePhase, stagePresent, readyGen, genBCreated, readyBAlive, genBSaved, itemCompleted,
                   mode, orig1, orig2, ownerA, ownerB, recA, recAOrig2, recAId, recB, redownloadTried,
                   batchCoord, batchCancelled,
                   readStatus, readTerminal, workerLock, cancelReq, jobStatus, jobEverDone, postCommitHit>>

CoordFinishShutdown ==
    /\ mode = "batch"
    /\ batchCoord \in {"running", "failed"}
    /\ (workerWait = "exited" \/ (batchCoord = "failed" /\ workerWait = "idle"))
    /\ batchCoord' = "stopped"
    /\ workerWait' = "exited"
    /\ UNCHANGED <<stagePhase, stagePresent, readyGen, genBCreated, readyBAlive, genBSaved, itemCompleted,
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
    /\ UNCHANGED <<stagePhase, stagePresent, readyGen, genBCreated, readyBAlive, genBSaved, itemCompleted,
                   mode, orig1, orig2, ownerA, ownerB, recA, recAOrig2, recAId, recB, redownloadTried,
                   batchCoord, workerWait, batchCancelled,
                   workerLock, cancelReq, jobStatus, jobEverDone, postCommitHit>>

ReadCancelRequest ==
    /\ mode = "read"
    /\ readStatus \in {"queued", "running"}
    /\ ~cancelReq
    \* cancel() re-checks terminal status under .lock; never mutates terminal receipts.
    /\ cancelReq' = TRUE
    /\ UNCHANGED <<stagePhase, stagePresent, readyGen, genBCreated, readyBAlive, genBSaved, itemCompleted,
                   mode, orig1, orig2, ownerA, ownerB, recA, recAOrig2, recAId, recB, redownloadTried,
                   batchCoord, workerWait, batchCancelled,
                   readStatus, readTerminal, workerLock, jobStatus, jobEverDone, postCommitHit>>

ReadWorkerAcquireLock ==
    /\ mode = "read"
    /\ readStatus = "queued"
    /\ ~workerLock
    \* Worker opens and flocks .worker.lock before updating queued -> running.
    /\ workerLock' = TRUE
    /\ UNCHANGED <<stagePhase, stagePresent, readyGen, genBCreated, readyBAlive, genBSaved, itemCompleted,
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
    /\ UNCHANGED <<stagePhase, stagePresent, readyGen, genBCreated, readyBAlive, genBSaved, itemCompleted,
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
    /\ UNCHANGED <<stagePhase, stagePresent, readyGen, genBCreated, readyBAlive, genBSaved, itemCompleted,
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
    /\ UNCHANGED <<stagePhase, stagePresent, readyGen, genBCreated, readyBAlive, genBSaved, itemCompleted,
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
    /\ UNCHANGED <<stagePhase, stagePresent, readyGen, genBCreated, readyBAlive, genBSaved, itemCompleted,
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
    /\ UNCHANGED <<stagePhase, stagePresent, readyGen, genBCreated, readyBAlive, genBSaved, itemCompleted,
                   mode, orig1, orig2, ownerA, ownerB, recA, recAOrig2, recAId, recB, redownloadTried,
                   batchCoord, workerWait, batchCancelled,
                   workerLock, cancelReq, jobEverDone, postCommitHit>>

ReadWorkerCrash ==
    /\ mode = "read"
    /\ readStatus \in {"queued", "running"}
    /\ workerLock = TRUE
    \* Hard worker crash releases OS .worker.lock before finalizing task receipt.
    /\ workerLock' = FALSE
    /\ UNCHANGED <<stagePhase, stagePresent, readyGen, genBCreated, readyBAlive, genBSaved, itemCompleted,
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
    /\ UNCHANGED <<stagePhase, stagePresent, readyGen, genBCreated, readyBAlive, genBSaved, itemCompleted,
                   mode, orig1, orig2, ownerA, ownerB, recA, recAOrig2, recAId, recB, redownloadTried,
                   batchCoord, workerWait, batchCancelled,
                   workerLock, cancelReq, jobStatus, jobEverDone, postCommitHit>>

ReadWorkerReleaseLock ==
    /\ mode = "read"
    /\ readStatus \in TerminalRead
    /\ workerLock = TRUE
    /\ workerLock' = FALSE
    /\ UNCHANGED <<stagePhase, stagePresent, readyGen, genBCreated, readyBAlive, genBSaved, itemCompleted,
                   mode, orig1, orig2, ownerA, ownerB, recA, recAOrig2, recAId, recB, redownloadTried,
                   batchCoord, workerWait, batchCancelled,
                   readStatus, readTerminal, cancelReq, jobStatus, jobEverDone, postCommitHit>>

\* ---- Terminal stuttering so TLC NoDeadlock holds in legitimate end states ----

Done ==
    /\ ( \/ (mode = "photos" /\ stagePhase = "cleaned" /\ ~stagePresent
              /\ recA = "cleared" /\ ~recAOrig2 /\ recB \in {"none", "cleared"}
              /\ readyGen = "none")
         \/ (mode = "batch" /\ batchCoord = "stopped" /\ workerWait = "exited")
         \/ (mode = "read" /\ readStatus \in TerminalRead /\ ~workerLock) )
    /\ UNCHANGED vars

Next ==
    \/ StartPhotos
    \/ StartBatch
    \/ StartRead
    \/ TaskBStage
    \/ TaskARedownload
    \/ TaskARedownloadNewReady
    \/ TaskAVerificationPending
    \/ CaptureCover
    \/ CleanupStage
    \/ TaskARemoveOrig2
    \/ TaskARemoveOrig1
    \/ TaskARecoverGenB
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

\* ---- Safety Invariants ----

StageSurvivesCover ==
    stagePresent = (stagePhase \in {"import", "recovery", "captured"})

NoNewerGenerationLoss ==
    (mode = "photos" /\ genBCreated) =>
        (genBSaved \/ (readyBAlive /\ readyGen = "genB" /\ ~itemCompleted /\ stagePresent))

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
