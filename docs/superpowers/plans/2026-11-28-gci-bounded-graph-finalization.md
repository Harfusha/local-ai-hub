# Bounded Git Snapshot Graph Finalization Plan

> **For agentic workers:** Use `superpowers:executing-plans` to implement this bounded work unit. Track authoritative status in Hub plan `plan_git_change_intelligence_completion`, task `task_gci_completion`.

**Goal:** Make import-bearing graph finalization resumable across server-side snapshot continuation requests, with bounded per-request work and no false completion.

**Architecture:** Keep graph work in the existing Hub-owned SQLite snapshot session. Persist phase, cursor, counters, graph intermediates, and output records transactionally with continuation advancement. Each request processes one bounded batch, survives restart, and leaves observation incomplete and mutation unauthorized until graph finalization and post-graph revalidation finish.

**Tech Stack:** Python 3.11+, SQLite, existing opaque snapshot cursors, pytest.

**Spec:** `docs/superpowers/specs/2026-11-27-gci-large-snapshot-sessions-design.md`; overarching requirements: `docs/GIT_CHANGE_INTELLIGENCE.md` §6 and user specification §§6, 9, 21, 23, 25.

## Global Constraints

- No runtime compatibility or legacy behavior; one-time update migration only.
- Never store source text or raw patch bytes in session graph state.
- Keep incomplete, stale, expired, or resource-exhausted observations non-authoritative and `commit_ready: false`.
- Bind progress and cursors to canonical root, worktree, snapshot fingerprint, and single-use sequence.
- Keep output and evidence caps explicit; report omissions and incomplete dependency classes.

## Review Focus

- Restart between graph batches: persisted cursor and graph work resume without duplicate edges.
- Concurrent cursor replay: only one continuation consumes a sequence.
- Repository/index/patch mutation during graph work: session becomes stale before completion.
- Graph storage exhaustion: return a visible terminal error without claiming completion or dropping inventory paths.
- Cycles and hard import-removal ordering across batches: preserve existing SCC and sequence semantics.

---

### Task 1: Validate and extend persistent graph work state

**Files:**
- Modify: `src/local_ai_hub/change_snapshot_sessions.py`
- Modify: the existing one-time session schema update path and clean-install provisioning caller
- Test: `tests/test_change_snapshot_sessions.py` and existing session schema migration tests

**Interfaces:**
- Keep `change_snapshot_finalization` as authoritative phase/cursor state and reuse `change_snapshot_graph_records` where its key/query model suffices.
- Add persistent schema only if bounded indexed phase queries cannot use existing tables; any schema change must use the one-time update migration and direct clean-install provisioning.

- [x] Add failing tests for restartable graph progress, per-session isolation, atomic cursor/state/work-record update, and cleanup on finalized/stale/expired sessions.
- [x] Run focused tests, observe the missing API failure, then pass the new persistence test and all snapshot-session tests.
- [x] Reuse existing v3 finalization and graph-record storage; no schema change is needed for this step.
- [x] Clean installs provision the current session schema directly; one-time updates migrate schema 13→14→15 and expire obsolete cursors. Focused migration coverage is recorded in `docs/GIT_CHANGE_INTELLIGENCE.md`.
- [ ] Add indexed persistence only if later bounded graph queries require it.

### Task 2: Make dependency graph phases resumable

**Files:**
- Modify: `src/local_ai_hub/change_dependencies.py`
- Modify: `src/local_ai_hub/change_snapshot_sessions.py`
- Test: `tests/test_change_snapshot_sessions.py`, `tests/test_git_change_intelligence.py`

**Interfaces:**
- Add `advance_snapshot_dependency_graph(database, session_id, *, input_scope, max_records) -> dict`, which commits one bounded graph step and returns persisted phase progress; produce the existing dependency-plan shape only when complete.
- Persist counters, uncertainty summaries, traversal stacks, SCC membership, ready/topological state, and output-page cursor in session-scoped SQLite tables.

- [x] Add failing test proving a one-record graph-index step persists its cursor and work record through the existing session transaction; observe missing-API failure first.
- [x] Persist path facts plus hashed declaration/group indexes and add exact/count queries for session graph records.
- [x] Add cross-batch edge, ambiguous import, SCC, hard Python import-removal ordering, storage-cap, and duplicate/replayed-step tests (`tests/test_change_snapshot_sessions.py`, `tests/test_git_change_intelligence.py`).
- [x] Split graph work into indexed-path/declaration, edge-resolution, SCC, topological-order, and annotation/result phases; each step handles a bounded batch and commits cursor with data atomically.
- [x] Keep hard/soft/uncertain semantics, omission counts, risk annotations, and `coverage.complete: false` for unmodeled classes.
- [x] Run focused GCI and session tests; compare finalized result shape and ordering to existing fixtures. Latest GCI/session evidence is recorded in `docs/GIT_CHANGE_INTELLIGENCE.md`.

### Task 3: Integrate graph progress into the snapshot continuation

**Files:**
- Modify: `src/local_ai_hub/service_repository.py`
- Test: `tests/test_change_snapshot_sessions.py`, HTTP/MCP/CLI continuation contract tests

**Interfaces:**
- `_continue_change_snapshot` advances one graph batch per consumed server-side continuation token.
- Responses during graph work include a continuation token/state, remain incomplete, and always set `commit_ready: false`.
- Run post-graph patch revalidation only after graph output is complete; publish finalized observation only after all revalidation pages pass.

- [x] Add end-to-end tests for restart between graph phases, one-page progress, stale mutation, expiry, replay, and no premature completion (`tests/test_change_snapshot_sessions.py`).
- [x] Integrate persisted graph phase state into `advance_session` transaction and existing response projection.
- [x] Run HTTP, MCP, CLI, and direct-service continuation contract tests; confirm canonical `continuation_token` behavior and structured errors. Six focused API modules passed 458 tests; broader client recovery parity remains an explicit acceptance limitation.

### Task 4: Record evidence and close this work unit

**Files:**
- Modify: `docs/GIT_CHANGE_INTELLIGENCE.md`
- Update: Hub plan task `task_gci_completion`

- [x] Add stress checks for a large import-bearing worktree, maximum path/page/byte/time budget, and storage exhaustion; large fixtures and explicit graph storage-budget failure are covered in the GCI/session tests and benchmark.
- [ ] Run focused GCI/session suites, full `critical` suite, static checks, and relevant release checks. Focused GCI/session/knowledge/commit suite passed 255 tests with 2 Windows skips; three targeted Rust desktop tests passed. The canonical-fixture selection's nine remaining context/diagnostic/API nodes now pass after correcting stale action/context contracts, opt-in diagnostics, response-budget projection and desktop authorization. Full tests remain deferred until implementation work is complete.
- [ ] Run indexed impact/review/security checks; record any unavailable semantic/platform checks as blockers.
- [x] Update §6 and §21 with exact evidence, skips, and remaining cross-platform/CI gates in `docs/GIT_CHANGE_INTELLIGENCE.md`.
- [ ] Advance Hub task state only after authentic verification receipts; keep overarching goal active until §§7–28 and PR gates are complete.
