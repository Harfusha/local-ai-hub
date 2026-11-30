# Large Git Snapshot Sessions

## Approval

User approved the server-side session design on 2026-11-27. Runtime compatibility and legacy behavior are prohibited; only the one-time state update migration is allowed.

## Goal

Allow Git Change Intelligence to process dirty worktrees larger than one bounded analysis call without dropping paths or claiming an incomplete snapshot is complete. Preserve the caller's ability to resume safely and keep mutations fail-closed until every required scope has been observed and revalidated.

## Current behavior

`split_changes` inventories all Git-visible paths in one `git status` response, then `inspect_change_atoms` limits a call to 256 patch scopes and ten seconds. Remaining scopes are listed as unavailable, so `git_visible_observation_complete` stays false. Projection pagination only pages already-computed groups. It cannot continue patch analysis or build a complete cross-page dependency graph.

## Chosen architecture

Use a Hub-owned, bounded SQLite snapshot session. Begin by streaming the complete NUL-delimited Git inventory into a root- and worktree-scoped session record. Store a snapshot fingerprint over canonical repository/worktree identity, HEAD, branch, index identity, and the complete ordered status inventory. Store no source text or raw patch bytes.

Process a bounded page of patch scopes per continuation call. Store each page's content-addressed atom and hunk summaries under the session, with the page range, count, and observed snapshot fingerprint. Return an opaque random continuation token; persist only its digest and bind it to the session, canonical root, snapshot fingerprint, and expected next page. Enforce a per-call time and memory budget. Keep each unprocessed path in the session inventory.

After inventory pages finish, run bounded revalidation pages over captured patch identities. Recheck the full Git inventory identity before and after each page. If root, worktree, HEAD, branch, index, status, or any rechecked patch differs, mark the session stale and require a fresh session. Finalize only after every inventory path and required patch scope is either observed or has a typed, visible unavailable reason. Any unavailable scope keeps observation incomplete and mutation unauthorized.

Build the dependency graph across the complete stored observation set only after capture and revalidation finish. Return a compact summary plus artifact-backed group/atom pages. Keep `dependency_plan.coverage.complete` false unless every graph class required by the specification is actually verified. Continuation, artifact publication, and semantic model advice never grant staging or commit authority.

## State, limits, and cleanup

- Session identity is scoped to canonical repository and worktree identity; tokens cannot be used across roots or sessions.
- Bound page path count, output bytes, execution time, live sessions per root, session age, and total persisted bytes. Reject new work with an explicit resource-limit error when the store cannot safely admit it.
- Expire abandoned sessions and remove their page metadata through bounded cleanup. Keep finalized artifacts historical and require a fresh observation before mutation.
- Create the canonical session schema during the single update migration. Do not read old session formats or retain runtime compatibility branches.
- Keep pagination on the existing canonical `split_changes` contract and reject retired request aliases. Existing offset pagination remains for completed result projections; it does not represent analysis continuation.

## Error and concurrency behavior

Continuation token, sequence number, root, worktree identity, snapshot fingerprint, and stored cursor digest must all match. Concurrent continuation requests for one session serialize through a short database transaction; one consumes each sequence and the loser receives a stale-cursor response. Crashes leave a resumable incomplete session or an expired session, never a complete one. If the session database is unavailable or corrupt, refuse continuation and preserve the current complete/incomplete distinction.

## Acceptance criteria

1. A dirty worktree with more than 256 changed scopes can be fully captured over bounded requests; every path is observed or has an explicit unavailable reason.
2. Each call stays within configured path, output, time, and memory budgets.
3. Resume works after process restart; stale, altered, expired, cross-root, replayed, and concurrent cursors fail closed.
4. Changes to previously captured paths are detected during final revalidation; no incomplete or stale session reports complete or authorizes mutation.
5. Final graph spans all captured pages, reports incomplete dependency classes honestly, and large group/atom details remain artifact-backed and pageable.
6. One-time update migration creates the canonical storage schema; no old cursor or persistent legacy behavior remains.
7. HTTP, MCP, and CLI expose the same canonical continuation contract and machine-readable errors.

## Non-goals

- Persisting source text, raw patches, model output, or provider responses in session pages.
- Treating inventory completeness as semantic graph completeness or verification evidence.
- Making external editor authorship trustworthy without server-owned instrumentation.
