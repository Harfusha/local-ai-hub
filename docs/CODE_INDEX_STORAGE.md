# Code-index storage cleanup

Cleanup removes eligible derived rows from the shared code-index database.
It does not delete source files, projects or worktrees. For admission and the
512 MiB default budget, see [code-index coverage](CODE_INDEX.md); for physical
page reclamation, see [compaction](CODE_INDEX_MAINTENANCE.md).

New parse payloads are compressed. Symbol substring search uses SQLite FTS5
with the trigram tokenizer and Unicode-lowercased fields. The canonical symbol
rows and tool registration evidence remain separate. Under storage pressure,
bounded migrations convert old posting rows to FTS before removing them.
Partially migrated roots use the complete symbol scan until conversion finishes.
Search retains the original symbol metadata and scoring.
Migration may leave fragmented pages. Bounded compaction checks available disk
space before reclaiming them. Oversized path batches retain their original
representation. The configured index budget remains in force.

## Inspect before applying

The [cleanup command](../tools/cleanup_code_index.py) defaults to a read-only dry
run. It opens the existing database without initializing a new schema and can
inspect it while the Hub is online:

```bash
python tools/cleanup_code_index.py --dry-run --max-roots 16 --max-paths-per-root 20000
```

Inspect `success`, `hub_online`, orphan-trigram candidates, protected roots,
stale-file candidates, physical size and reusable pages. Active preprocessing
roots and roots protected by a Git marker remain excluded from destructive
cleanup. A readable active-root snapshot is required for safe candidate selection;
unknown state is not an instruction to remove protection.

The stale-file scan is bounded per root. Oversized roots are reported and skipped.
`next_stale_root` is a keyset cursor: pass it as `--after-root` to continue a
subsequent bounded scan. The displayed stale paths are examples, not a complete
inventory of all candidates.

## Apply bounded cleanup offline

Apply requires the Hub to be confirmed offline. An online or ambiguous probe
rejects the mutation. Stop the configured service, inspect the dry-run result,
then apply only the maintenance you intended:

```bash
python tools/hubctl.py stop
python tools/cleanup_code_index.py --dry-run
python tools/cleanup_code_index.py --apply --batches 1 --max-rows 100000
python tools/hubctl.py start
python tools/hubctl.py status
```

Each orphan-row batch is bounded by `--max-rows` (maximum 100,000); `--batches`
is limited to 32. The command also performs its bounded stale-file cleanup.
`has_more=true` means another pass or root page remains; inspect the returned
cursor and protected/skipped roots rather than looping blindly.

The implementation removes orphan trigrams and file-derived rows for eligible
missing source paths while preserving shared parse blobs. `rows_pruned`,
`files_pruned` and `logical_source_bytes` describe logical cleanup. Physical
bytes may stay allocated for SQLite reuse. `--compact` is accepted only with
`--apply` and runs offline compaction after successful cleanup; it is a separate,
potentially longer operation with its own result.

Do not remove the SQLite database or its WAL by hand to force a smaller number.
Use the supported command and retain its actual success/failure report. These
maintenance paths do not establish that the whole installation or every state
store is disposable.

## Search storage and deferred graph indexing

Symbol text uses SQLite FTS5 trigram search when available. Older posting
lists migrate in bounded batches. Mixed indexes use the complete fallback
search until migration finishes. Call-graph point lookups retain their
dedicated indexes.

When graph storage is full, preprocessing continues independent deterministic,
text and retrieval stages. The project remains incomplete and retries the
graph after the saved delay. A successful retry marks it complete. The storage
limit and protected-root rules still apply.

## Earlier evidence

The [historical storage snapshot](history/2026-12-01-code-index-storage.md)
preserves the 2026-11-05 cleanup and 2026-11-06 synthetic eviction measurements.
Those results are tied to their original databases and fixtures. They do not
measure the current installation or validate this revision.
