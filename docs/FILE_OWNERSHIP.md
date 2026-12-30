# File evidence and cleanup (0.2.1.dev22)

This change fixes a pipeline invariant, rather than treating every successful hash
read as new permission to trust or delete its current pathname.

## The invariant

1. Native downloads and copies exclusively create an output descriptor before
   writing. `ownership.Writer` hashes the bytes written and carries that
   descriptor's device/inode, size and timestamps. Native publication does not
   overwrite an existing final filename. `TransferSet.complete` requires that
   writer evidence; it cannot establish identity from a later path.
2. Existing inputs and duplicate destinations receive a fixed, non-owning
   `FileProof`: identity is captured before the hash read and checked afterwards.
   Later stages verify that proof; they cannot silently replace its identity or
   expected hash. A duplicate is a saved-output witness, not a deletion right.
3. Folder and Live Photo saves record both created and duplicate output proofs in
   `destination_files`. Sources, outputs and receipts retain the same evidence
   across validation, saving and recovery. Derived pairs retain their `FileList`
   evidence instead of being converted to a plain tuple of paths.
4. Photos retention returns its copy writer's proof. Existing shared copies are
   observed, never newly owned. Managed-library verification returns fixed target
   proofs as well. Retained proofs are checked before import; the same retained
   proofs and verified managed-target proofs are checked before removal. A verification callback without file evidence authorizes
   no removal. Photos keeps adding extended attributes to a new original after
   import, which moves its ctime. For managed copies only, `ManagedCopyProof`
   then reads the bytes again and accepts them when the inode, size, mtime and
   SHA-256 all still match. A read that ctime interrupts is repeated a few
   times. Every other proof still requires an unchanged ctime.
   These are code boundaries; this round invokes only mock importers
   and synthetic library directories.
5. Owner cleanup requires durable creation evidence. It atomically claims the checked
   inode, retains/restores a replacement, and removes only known empty
   directories. Inventory does not turn unknown files or empty directories into owned resources. Legacy
   hash-only receipts may authorize a checked copy, but cannot acquire deletion
   authority during recovery. Explicit `--redownload` protects old stages before
   discarding their plan, including when no ordinary retry was attempted first.
6. Automatic stage cleanup requires a task-created stage, unchanged directory
   and file identities, and a fresh SHA-256 match for **every media file**
   against this item's current `destination_files`. A folder duplicate counts.
   For Photos, only a verified managed copy counts. A ready file, retained
   original or import identifier alone cannot justify removal. The saved file
   must be outside the stage and on a separate inode. Protected stages, other
   tasks' sources, nested destinations, links and unknown entries block cleanup.

   Before saving, LinkGet records the engine's files separately from writer
   proofs. This narrow permission covers only unchanged yt-dlp and gallery-dl
   outputs and their ready files in that stage. Associated gallery metadata
   (`filename.ext.json` and X's `info.json`) and writer-owned logs and metadata
   need no saved copy. Unknown sidecars and new files still block cleanup.
   Thumbnails and covers are content, even when embedded. Saving the cover
   separately can supply the matching copy. An unsaved original left by
   clipping, pairing or audio conversion keeps the stage.

   `--save-subs` and `--danmaku ass` require separate, verified exports.
   A folder save binds each selected track to its new output in this run.
   Other languages that yt-dlp fetched need no copy once every selected track is saved.
   Subtitle conversion and XML-to-ASS rendering can change the bytes, so
   cleanup verifies the recorded export against its own SHA-256. Photos
   does not save separate text tracks. When an export is missing, LinkGet
   protects the stage and reports the source paths. Tracks requested only
   for embedding or burning can be removed with the verified processed video.

   Photos receipts distinguish unchanged intermediates from work still to
   recover. That distinction can complete verification of a clip without
   authorizing automatic deletion of its full video. `protect_unsaved`
   preserves uncovered downloads across recovery and explicit cleanup.
   Before claiming engine files, LinkGet persists stage protection and commits
   the current verified save so retry cannot mistake leftovers for a ready set.
   Each file moves atomically into a private quarantine. LinkGet hashes the
   claimed file and rechecks its matching saved copy before unlinking. Logs
   and metadata need only an identity check of the saved outputs, plus a
   content check when Photos has moved a managed copy's ctime. LinkGet
   restores or keeps uncertain claims and removes only empty directories.
   An interruption can leave protected extra files. There is no monitoring
   after cleanup.
7. Recovery never deletes stage files directly; `staging.cleanup` does, after
   checking other tasks' folders and every recorded saved file. A Photos receipt
   names the stage it came from. If some of the item's download is not
   saved, verification leaves the item unfinished and prints the next command. An X Article link removes its temporary stage only if that holds
   nothing but LinkGet's log and empty folders.

`FileProof` is immutable. `created=False` remains false when serialized or passed
through `FileList`; reading a file successfully cannot promote it to true. The
private journal remains an internal receipt, not an access-control boundary
against another program running as the same user.

## Producer boundaries and deliberate retention

| Producer | Evidence | Automatic source cleanup |
| --- | --- | --- |
| Native Xiaohongshu/Douyin transfer | Exclusive writer descriptor and written-byte hash | Only its unchanged, recorded files |
| Folder/Photos retention/Live Photo copy | Pinned source proof and exclusive output writer | Only created, unchanged outputs |
| Existing duplicate or shared retained file | Fixed identity and expected content | No new deletion right |
| CLI log and generated video-info JSON | Exclusive writer; process log descriptor stays pinned | Only the recorded output |
| gallery-dl/yt-dlp media and ready outputs | Fixed pre-save observation in a task-created stage | Only verified duplicates when all content is saved |
| Recognized engine metadata | Pre-save observation with unchanged identity and bytes | Only with the verified stage |
| Subtitle and danmaku sources | Unchanged source and a verified export from this run | Keep without the requested export, including in Photos |
| Embed-only tracks | Successful embedding or burning and verified processed video | Only with the verified stage |
| Other uninstrumented adapter output | Fixed observation at the consumer boundary | Kept |
| Swift/ExifTool transformed Live Photo output | Source evidence checked throughout; fixed transformed-output observation | Kept; tool transformation does not grant creation evidence |
| Unknown sidecar, helper, user-added file or old receipt | No writer evidence | Kept |

Content-reading stages and older receipts without engine evidence remain
outside this automatic cleanup path. `linkget clean` remains a separate,
explicit operation on eligible completed stages.

Digest caching remains per item, keyed consistently across macOS `/var` and
`/private/var` aliases. Reuse requires the entire identity signature to match;
final output, managed-copy and removal checks still request fresh reads where
needed. There is no global content cache or background watch of saved files.

## Offline verification

```sh
PYTHONPATH=src python3 -m unittest discover -s tests -p test_file_ownership.py -v
PYTHONPATH=src python3 -m unittest discover -s tests -p test_live_ownership.py -v
PYTHONPATH=src python3 -m unittest discover -s tests -p test_failures.py -v
```

Generated PNGs cover different-byte and same-byte inode replacements, fresh
native completion, partial publication, final-name collision, duplicate targets,
retention return boundaries, managed-copy verification, prepared-pair recovery,
legacy/shared receipts and files inserted before the first inventory. Reading
retry tests use fake adapters and session callbacks; they read no browser store.
The tests do not establish website availability, actual Photos import/playback,
or safety against arbitrary code that can tamper with the process or its journal.

Escaped diagnostic handling uses one bounded interpretation boundary for display,
keys and classification. Up to four complete JSON encoding layers are decoded;
ambiguous, malformed or over-bound diagnostics become opaque. Sensitive values
remain unavailable to classification even when their text says "login required"
or contains another error signal. This can reduce displayed detail or yield
Unknown, which is preferable to inferring a cause from credential contents.
