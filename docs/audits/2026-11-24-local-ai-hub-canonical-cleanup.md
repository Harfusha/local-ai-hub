# Local AI Hub canonical cleanup audit

## Integrated scope

The candidate lives on `codex/hub-canonical-cleanup`. It consolidates the
runtime configuration, stored state, HTTP and MCP contracts, generated
provider surfaces, and desktop data contracts. The dated entries below
preserve the evidence for each change and its tested revision.

Historical status: converter statements later in this audit describe the
2026-11-24 source snapshot only. The standalone
`tools/convert_single_owner_state.py` converter and its support code were
removed on 2026-12-02; it is not a current recovery path. Current supported
state upgrades use versioned update migrations. Unknown or tenant-provenance
layouts remain unsupported and are rejected rather than reinterpreted. See
`docs/audits/2026-12-02-local-ai-hub-cleanup-residual-gaps.md` for the removal
record.

The initial inventory used `~/.local-ai-hub` on `master` at
`1b3b8819d6a36a3e938c642f8b27f4f9fe6ddf7b`. The original overlap and plan
snapshot below refer to that checkout. The authoritative plan is
`plan_e2840d6c5f47`, task `task_canonical_cleanup`.

## Existing work and overlap

At intake, the worktree already had 128 changed tracked files, with 7,502 insertions and 4,819 deletions, plus substantial untracked work. Changes touched runtime modules, tests, installers, provider bundles, documentation, and three active plans. During this audit, further untracked `state.embedding-reset-v8.0-*` directories appeared. They are preserved; ownership and purpose have not yet been established.

At the unbounded workspace-plan snapshot, 13 plans were active including a temporary scoped plan created during intake. The scoped plan was archived through `RepoPlanWorkspace` after the existing master plan was found; its detailed Superpowers implementation plan remains linked from the master task. **Twelve plans remain active.** The authoritative project plan now has `task_canonical_cleanup` in progress.

Active plan overlap:

- `plan_e2840d6c5f47` is the authoritative unified completion plan. The cleanup lives in its `task_canonical_cleanup`; do not maintain another active plan for this request.
- `plan_4fc62af31642` / `task_endpoint_routing` owns generated MCP schemas, active-profile actions, skills/instructions, and provider package integration. Coordinate changes here; do not duplicate its implementation.
- `plan_5edb272644b5` owns active Laya decision callers, runtime foundation, shadow capture, and provider integration; `plan_a169449339bc` owns diagnostic export. Both may touch diagnostics, task lifecycle, provider, and generated surfaces.
- `plan_managed_autoupdates` owns updater and migration framework work; its migration task is marked completed, while operational verification remains active. Reconcile that work before changing update ordering or migration semantics.
- `plan_3a1fdfc49ddf` / `task_endpoint_reliability_audit` owns broad runtime, endpoint, migration/recovery, and integration verification. Reconcile source overlaps before editing shared runtime or update paths.
- `plan_382d8377f040` / `task_fp4_inventory` and `plan_hf_model_provision_20261123` own model evaluation/provisioning. Preserve their artifacts, including new embedding-reset state directories, until their owners record disposition.
- Other active plans at this snapshot: `plan_8a8d211b8ccc`, `plan_951fb1e76b30`, `plan_ad8164af4995`, and `plan_eval_prompt_gaps_20261108`. Their current audit, retrieval, and evaluation evidence remains protected; reconcile any source or fixture overlap before removal.

## Confirmed source/document mismatches

| Area | Current evidence | Initial disposition |
| --- | --- | --- |
| **Snapshot note** | Rows in this initial table record evidence at intake; later dated slices below supersede their current-state descriptions where they conflict. | Retain as audit history, not as a claim about the latest worktree. |
| Update migration registry | `src/local_ai_hub/state_lifecycle.py` now sets `CURRENT_STATE_VERSION = 8`; `tools/state_migrations.py` registers 6→7 and 7→8; `tools/update_install.py` runs the ordered chain before release-gated migrations. Tags `v6.1` and `v7.0.0` both use root state version 6; v5 tags have no marker module. | 6→7 converts exact agent and preprocessing schemas. 7→8 verifies and archives exact global board data, removes the active database, and supports explicit repository/plan import. Unknown DB layouts fail closed with the verified state backup retained. Unversioned v5 remains outside the current updater’s versioned-state preflight and needs a separate supported-source decision. |
| Supported update-source boundary (v7.0.0) | `v7.0.0` declares state version 6; its updater requires an existing versioned state. The released `tools/state_migrations.py` registry was empty, so state v6 is the first directly supported updater source. Current working-tree migrations are 6→7 (Agent Memory/preprocess) and 7→8 (retired board archive). Source DDL comparison v7.0.0→working tree found board table removal only; the new chain covers it. | Treat v6 as the compatibility source contract for updates. Preserve v5 findings as unsupported historical input unless product support is explicitly expanded; do not silently label old unversioned state as v6. Verify migration fixtures and updater recovery before removing remaining runtime compatibility paths. |
| Supported-tag persisted evidence (v5.0.0 through v5.1.4) | Those tags ship `async_jobs.py` and `agent_memory.py` but no root state-version module. The async job and progress table column order in v5.0.0/v5.1.4 matches the current fail-closed column contract; no async column migration is indicated by these tagged sources. v5 Agent Memory contains retired tenant identity checks. v5.1.4 writes `agent_board.sqlite`; the exact board archive migration currently runs only at 7→8, after the unversioned-state preflight. A static DDL scan of v5.1.4→v6.1 also found added tables in agent policy, agent task search, deterministic index, evidence provenance, Laya candidates, and preprocessing; these source schemas need exact offline-upgrade disposition. | The current updater correctly refuses populated unversioned state; v6.1 also shipped an empty migration registry and the same refusal, so direct v5 upgrade was never implemented. The current cleanup scope now requires an explicit supported-source decision and, if v5 is accepted as an input, a new verified migration path. Establish exact per-store v5 signatures and a recoverable unversioned-to-versioned migration; tenant rows need a deterministic, lossless disposition or a fail-closed operator path when collisions make automatic flattening ambiguous. The standalone converter remains separate and requires explicit manifests. |
| Documented state-upgrade limits | `docs/INSTALLER_RECOVERY.md:70,74` says this release has no registered converters for older layouts, stops safely, and the tenant converter is not a general release migrator. | Direct mismatch with new user requirement. Reconcile completed `plan_managed_autoupdates/task_migrations`; map exact previously supported formats before adding any converter. |
| Runtime state-schema upgrade | Runtime `ALTER TABLE` branches were removed from `src/local_ai_hub/agent_memory.py`. `tools/state_migrations.py` now converts exact historical `agent_entity_relations` and older `agent_memory_embeddings` signatures, advances root state 6→7, and rejects unknown schemas. | Implemented and covered with real SQLite fixtures; the `agent_entity_relations` migration preserves rows and indexes and is idempotent for the already-canonical v7 layout. |
| Verified relation-schema history | `git show v6.1:src/local_ai_hub/agent_memory.py` has no `repository_id`; v7.0.0 adds it and still has runtime `ALTER TABLE`. Both releases declare root version 6. | Exact same-version source layouts are dispatched by schema signature within the offline update migration; unsupported signatures fail with the original state intact. |
| Preprocess schema history | `git show v6.1:src/local_ai_hub/preprocess.py` has `source_index` without `text_origin`, `file_card_enrichment` without `claim_id`, and legacy FTS5 `source_fts(root,path,content)`. It already has canonical `file_refs.centrality_score` and `external_index_state.retry_count`; the update migration also handles exact earlier layouts missing either field. | Implemented in staged 6→7 migration. It converts exact old columns and resumable legacy FTS before install, preserves row data, verifies canonical FTS objects and SQLite integrity, and rejects unknown table/FTS layouts. Runtime startup rejects legacy FTS before schema writes; column fallbacks and idle FTS upgrading are removed. |
| Current migration-chain coverage | `tests/test_state_migration_registry.py` covers exact old relation/embedding/preprocess schemas, row/index preservation, canonical shared FTS, and unknown-schema rejection without replacing source state. `tests/unit/test_preprocess_shared_fts.py` covers offline legacy-index conversion and startup rejection. | Fresh command `python -m pytest tests/test_state_migration_registry.py tests/test_audit_round2_graph_n02_n03_n13.py tests/unit/test_preprocess_shared_fts.py tests/unit/test_preprocess_lexical_freshness.py -q`: 23 passed. Current exact FTS tests also cover shared document identity and integrity. |
| Duplicate declaration HTTP routes | `POST /api/code/declaration` is the route used by MCP and canonical client tests. `POST /api/code/find_declaration` accepted the same operation with extra `name` input; `GET /api/code/find_declaration` exposed a second query interface. | Removed duplicate POST and legacy GET routes. Kept `POST /api/code/declaration`; regenerated `docs/API_COVERAGE.md` and `.json`, removed retired entries from `docs/agent-surface-audit.json`, and documented the single current route. Targeted route tests: 7 passed; T18 route registry: 61 passed. |
| Old tenant data (intake snapshot) | At the 2026-11-24 intake revision, `agent_memory.py` refused retired tenant provenance and the standalone converter existed. | This intake finding was superseded on 2026-12-02: the converter and its support code were removed. Unknown/tenant-provenance rows remain rejected; no current converter or tenant-store recovery flow is provided. |
| 3.0-to-4.0 guide | `docs/MIGRATION_3_TO_4.md` and its test asserted 4.0.0 guidance while `pyproject.toml` is 7.0.0. Exact repository references were limited to this audit and the cleanup plan; current install/update/recovery flow is documented in `docs/INSTALLER_RECOVERY.md`. | **Resolved:** deleted the stale runbook and its obsolete text-contract test. Release history remains in Git; current supported upgrades follow the versioned installer migration chain. |
| Release-specific update path | Dirty `tools/update_install.py` originally bypassed `run_state_migrations` for target releases `>=8.0.0`, and restored the database-only reset backup after the full state backup. | **Resolved in current worktree:** all updates run the ordered root-state migration chain first; v8 embedding reset follows; rollback restores the scoped DB snapshot before restoring the full-state snapshot. Regression coverage proves migration order, reset, and reverse-order rollback. |
| Telemetry report paging | `/api/telemetry/report` had both snapshot-safe `error_cursor` and rank-based `error_offset`. The dashboard uses cursor paging; `/api/repair-priorities` separately uses offset paging for its current `next_error_offset` contract. | Removed `error_offset` from the telemetry-report HTTP API and public `TelemetryStore.report` signature. Kept a private report offset used only by `/api/repair-priorities`. Docs now specify cursor-only report paging. Focused paging tests verify cursor stability and HTTP rejection of retired offset; repair-priority offset tests remain current. |

## Existing canonical enforcement to preserve

- `src/local_ai_hub/operation_contracts.py` is already consumed by `src/local_ai_hub/generator.py`; dynamic MCP schemas use the active operation actions and profile gates. Do not replace this source model without evidence that it is incomplete.
- `tests/test_operation_contracts.py:666`, `tests/unit/test_canonical_http_routes.py:101`, and `tests/test_mcp_coord_operation_acceptance.py:1604` already cover retired alias rejection at repository, HTTP, and coordination boundaries. Extend coverage only for confirmed gaps.
- The current cleanup is not a blanket “remove every legacy/alias/fallback symbol” pass. The user-approved target is removal of backward compatibility; current product fallbacks, import aliases, security checks, and migration code need separate classification.

## Runtime compatibility candidates requiring caller analysis

- **Resolved:** Global `agent_board.sqlite` runtime reads and inert board/milestone APIs were removed. State migration 7→8 validates the exact old SQLite schema, exports rows and milestones to a versioned archive, verifies the archive, then removes the active database and sidecars. At that earlier revision, `plan_adopt_legacy_board` imported from the archive into an explicitly selected repository plan; the GCI completion change later removed this post-update importer. Focused board/MCP/HTTP, migration, and provider-bundle checks passed (see evidence below).
- **Resolved:** `ConsistencyRequest.phase` accepted retired phase synonyms and `record_metric` accepted retired category aliases. No persisted producer was found; they were caller-input conveniences. Removed phase/category aliases, retained the canonical documented `high-risk` warning severity mapping to its internal metric bucket, and documented the exact phase enum in `docs/HTTP_API.md`. Focused consistency tests: 73 passed; the combined MCP budget group exposed two unrelated missing-`state_data_omitted` failures.
- **Resolved:** retired `[debug_traces]` and `[observability.debug_traces]` TOML tables now migrate to `[telemetry]` before setup/update loads runtime config. Version-0 configs receive `local_ai_hub.config_schema_version = 1`; each changed file gets a verified adjacent backup and atomic replacement. Runtime, dashboard, hardware profiles, and setup/update instructions use `telemetry` only. Focused config migration, state registry, and updater tests: 25 passed.
- Duplicate declaration API paths were removed: current route is `POST /api/code/declaration`; legacy `POST` and `GET /api/code/find_declaration` are rejected. Retired T18 fixture entries remain as historical test-oracle data only.
- **Resolved:** removed private `TaskLifecycleMixin._rebind_verification_receipts_owner`; exact search found no caller in `src`, `tools`, or `tests`, and the wrapper delegated only to `_record_task_adoption`, which is currently a no-op. Historical audit documents that mention the former destructive implementation remain as audit evidence and are not runtime callers.
- `src/local_ai_hub/agent_incidents.py:1003-1012` special-cases the old placeholder value `"resolved"` to avoid treating it as a verified fix. This is a safety behavior; migrate stored values or retain an explicit rejection rather than removing protection blindly.
- `src/local_ai_hub/async_jobs.py:144` contains a fail-closed compatibility check. Inspect the full serialized-job schema and retention path before changing it.
- **Classified, retained pending persisted-format inventory:** `AsyncJobManager._init_db` checks exact async-job and progress column order before WAL/schema changes and refuses unknown layouts while preserving the database. This is fail-closed protection, not a runtime compatibility reader. Determine whether supported older async-job layouts exist and need an ordered state migration; do not weaken the check.
- Historical status at the 2026-11-24 revision: exact supported state layouts used versioned offline migrations; retired tenant identity was rejected by the runtime. The dedicated converter described in this snapshot was removed on 2026-12-02, with its support code and operator path.
- **Current boundary verified from source:** retired `tenant`/`tenant_key` provenance is rejected by Agent Memory and by the unversioned-v5 classifier. The exact supported v5 signature enters the registered update migration; arbitrary schemas and tenant-provenance layouts are rejected. No converter is available, and no user state was inspected.
- **Resolved:** `plan_task_edit` no longer rewrites `task_data.status` to `work_status`, converts `verification` into `results`, or prefixes abbreviated task IDs. The canonical boundary already documents exact task IDs and the accepted task-data fields. Regression tests now require these retired spellings to fail before mutation.
- **Resolved:** Removed the explicitly backward-compatible `Scheduler` class and its `max_concurrent` constructor. Internal/runtime construction uses `AffinityScheduler(runtime, config)` with canonical `scheduler.max_parallel` and `scheduler.max_queue`; affected tests now use that API.
- **Resolved:** Removed `process_utils`' Git-worktree backward-compatibility reexports. Production merge simulation now imports from `git_worktrees`; test callers and monkeypatches use the owning module. The exact worktree-focused selection completed with 295 passed and 4 failures in unrelated MCP task projection (`blockers`/`context_id` omitted); no worktree-related failure remained. `compileall` passed. `command_jobs.py` and `command_broker.py` underscored exports remain open for a separately bounded call-site migration.
- **Resolved:** Removed `patch_dry_run` wrappers/reexports in favor of `simulate_patch`, and removed `LinkedCancelEvent` alias in favor of the private implementation plus `create_linked_cancel_event`. Patch/rollback tests: 72 passed, 7 platform skips. Cancellation/model + MCP selection: 95 passed, 1 skip, 1 unrelated HTTP `review` internal-server-error failure at request start; isolated rerun reproduced it. `compileall` passed.
- **Resolved:** Removed the old underscored helper aliases from `command_jobs.py` and `command_broker.py`. Tests now patch the owning `command_daemon_*`, `command_execute`, and `command_jobs` modules directly. Fresh `tests/test_daemon_lifecycle_hardening.py tests/test_command_concurrency_contract.py`: 149 passed, 15 platform skips.
- **Resolved:** Removed `command_broker._CommandsModuleProxy`, its `ModuleType` reassignment, and its export. Replaced test monkeypatch dependencies across command concurrency, rollback, run fingerprints, daemon lifecycle, and POSIX cleanup with a test-only owner-module patch helper or direct owner-module patches. Fresh focused command group: 226 passed, 22 platform skips. `compileall` and `python tools/release_check.py --allow-installed` passed for this slice; `git diff --check` passed with line-ending normalization warnings on other dirty paths.

These are search-led candidates, not a complete list. Remaining package, API, config, provider, dependency, and storage surfaces still need an indexed/source-linked pass.

## Generation and documentation map

- `src/local_ai_hub/operation_contracts.py` owns action inventories, argument validation, capability gates, and profile-aware action selection.
- `src/local_ai_hub/generator.py` owns dynamic skill Markdown, skill references, MCP configs, tool schemas, and Antigravity instructions.
- **Resolved in this slice:** `generator.py` now owns the autosetup instruction block and its markers as well as the global and token-economy policies. `tools/setup.py` only merges the generated block into host files, preserving per-host paths and ownership records. Generator/prioritization tests: 68 passed; release check passed. Provider-specific packaging, MCP/skill parity, and remaining docs still need audit.
- `plugins/*/local-ai-hub/**` contains tracked provider-specific manifests, hooks, skills, and setup scripts. The initial file inventory found 30 matching `SKILL.md`, `plugin.json`, MCP JSON, and hook JSON files.
- Shared provider skills are byte-identical copies of `skills/{local-ai-orchestrator,plan-led-work,token-economizer}`. `python -m pytest tests/test_provider_plugin_bundles.py -q`: 11 passed, including provider bundle skill parity and launcher identity. MCP manifests, hooks, and host-specific instructions remain provider adapters owned by active `plan_4fc62af31642`.
- `docs/API_COVERAGE.md`, `docs/HTTP_API.md`, `docs/PYTHON_SDK.md`, `docs/UPDATE_PROMPT.md`, and `docs/INSTALL_PROMPT.md` are additional public contract surfaces. Some state already says old aliases are rejected; others still name compatibility routes.

Dynamic MCP action/schema generation already uses the canonical operation model. The autosetup instruction source is now centralized in `generator.py`; `tools/setup.py` retains only the host-specific merge and ownership behavior. Remaining relationships between the operation model, generated skill text, static provider bundles, and human-authored docs must be mapped. The active provider-integration plan already covers most provider/package surfaces, so its implementation must be reconciled rather than replayed.

## Implemented and verified slice

- **Verified migration source:** The direct updater compatibility baseline is tagged v7.0.0 state v6. Its changed durable contract is covered by the working-tree 6→7 Agent Memory/preprocess conversion and 7→8 retired-board archive. Fresh `python -m pytest tests/test_state_migration_registry.py tests/test_update_install.py tests/unit/test_update_transaction.py -q`: 26 passed, 1 platform skip. This proves focused fixture/updater transaction behavior; live upgrade on an installed Hub remains unverified.

- **Resolved in this slice:** `session_briefing` requires an explicit absolute repository root and reads repository plan state only. Global board runtime, database reads, inert mutation actions, and old MCP/HTTP/SDK routes were removed. State migration 7→8 creates a verified recoverable archive and explicit repository-plan import path. Focused migration, plan, MCP, client, HTTP, SDK, provider-bundle checks passed. A broader `tests/unit/test_semaphore_and_board.py` run had one failure in `test_semaphore_acquire_and_release_without_owner` (`released=False`); changed dispatch tests passed independently.
- **Resolved in this slice:** Removed inert `board_item_create`, `board_item_update`, `board_item_delete`, and `milestone_create` actions from MCP, HubClient, HTTP route registry/handlers, services, and `BoardStore`. These writes already returned read-only errors and never changed persisted board state, so no data migration is required for their removal. MCP rejects each action before dispatch; HTTP returns `404`. Refreshed API coverage and provider surface audit. `surface_inventory.py --check` and `audit_agent_surface.py` pass. Focused MCP/routing/HTTP-registry/ergonomics tests: 392 passed; HTTP coordination acceptance passed. Running the route-registry test after live HTTP tests can surface a closed-socket `ResourceWarning`; isolated route-registry test passes. The semaphore release failure remains outside this change.
- Removed the unreferenced private verification-receipt owner alias from `src/local_ai_hub/agent_task_lifecycle.py`; no public or persisted contract changed.
- Post-change verification: `python -m pytest tests/test_agent_task_memory_adoption.py -q` passed 17 tests; the task lifecycle suite passed 63 tests with two known-failing Laya observer cases deselected. A pre-change run of both files had 78 passes and the same two failures (`TaskStore.set_laya_completion_observer` is missing in the pre-existing dirty runtime diff), so those failures predate this removal.
- Post-change exact search over `src tools tests` found no remaining references to `_rebind_verification_receipts_owner`.
- Added verified state migration 6→7 for the exact `agent_state.sqlite` relation and embedding layouts; removed both startup `ALTER TABLE` branches from `agent_memory.py`. `tests/test_state_migration_registry.py` and the updated N13 migration test pass as part of a 37-test migration group.
- Updated `tools/update_install.py` so v8 release-specific embedding cleanup composes after the registered state migration chain; rollback unwinds its database-only backup before the full-state migration backup.
- Regression test first failed because the v8 branch skipped the state migration. Post-fix: `python -m pytest tests/test_update_install.py -q` passed 9 tests; `python -m pytest tests/test_embedding_reset_v8.py -q` passed 5; `python -m pytest tests/unit/test_update_transaction.py -q` passed 8 with one Windows symlink privilege skip.
- Added versioned TOML migration before setup/update config loading; version-0 files are stamped v1 and retired trace settings migrate to canonical telemetry with verified backups. `tests/test_config_migrations.py tests/test_state_migration_registry.py tests/test_update_install.py`: 25 passed.
- Removed caller-input phase and metric category aliases from consistency context; documented the exact canonical phase set. `tests/test_agent_consistency.py tests/unit/test_agent_consistency_edge_cases.py`: 73 passed before the additional high-risk metric assertion; the updated edge-case file passes 9 tests. A broader batch found two separate task-memory wire failures (`state_data_omitted` missing), outside this slice.
- Moved autosetup instruction text and ownership markers to `generator.py`; setup retains only host-file merge behavior. Pre-change focused baseline: 1 passed. Post-change generator/prioritization set: 68 passed; targeted compile/diff checks and `python tools/release_check.py --allow-installed` passed.
- Migration dispatch, shared generator ownership, provider parity, documentation, and ballast audits remain open.
- Removed the final board/milestone instructions from canonical and packaged orchestrator references; all provider copies now describe repository plans and rooted session briefing. `tests/test_provider_plugin_bundles.py`: 11 passed.
- Updated evaluation prompt 124 to use canonical plan actions and treat retired board/milestone names only as negative-schema probes. Marked the action coverage map as a historical prompt snapshot, not the current product surface.
- Removed three undocumented plan input aliases (`status`, `verification`, abbreviated task ID). Fresh `python -m pytest tests/unit/test_round3_optimizations.py tests/test_repo_plan_api_regressions.py -q`: 33 passed.
- Removed MCP artifact aliases (`id`, `file`, `workspace`, `start_line`, `end_line`), implicit `get`/`slice`→`source` dispatch, and the undocumented source-batch form. `source` now requires its explicit action; source-only fields sent to `get` fail validation. Updated `docs/MCP_AND_AGENTS.md` and regenerated API coverage from the AST source. Artifact focused selection: 57 passed, 2 Windows symlink skips; MCP parameter/dispatch/operation contract selection: 126 passed, 1 unrelated stale `exact_count` test failure. The stdio catalog test also remains blocked by the installed state directory's unversioned populated state; no state was changed.
- Removed the explicit `Scheduler` backward-compatibility class; `tests/test_audit_round2_regressions.py`: 21 passed on `AffinityScheduler` with canonical config.
- Current `python tools/surface_inventory.py --check`: success, 683 API coverage rows, no drift. `python tools/audit_agent_surface.py`: success, no errors.
- Artifact slice checks: `python tools/surface_inventory.py --check`, `python -m compileall -q src tools tests`, and `python tools/release_check.py --allow-installed` pass. The artifact-focused pytest selection passes 57 tests with 2 symlink skips.
- Integrated local checks: `python tools/release_check.py --allow-installed` passed; `python -m compileall -q src tools tests` passed; `git diff --check` passes (Git emits only line-ending normalization warnings on other dirty files).

## Open at initial inventory

- Complete persisted-store inventory and update-migration chain, including configuration, Agent OS state, telemetry, RAG/index caches, and user-managed provider files.
- Every HTTP/MCP/SDK action and every source alias across current runtime.
- Provider/profile generated outputs, source-to-package drift, and external host capabilities.
- Python import/package reachability, declared dependencies, scripts, stale schemas, and genuinely unreferenced files.
- Full documentation and historical fixture/evidence retention policy.
- The action list in `docs/agent-evaluation/mcp-action-coverage.md` and the paired prompt scenario is a captured pre-retirement scope, not a current installed action surface; confirm and label archival fixture boundaries during the docs/evaluation audit.
- Focused migration and generator acceptance on the integrated revision.

## Next action at initial inventory

Next inventory persisted layouts and runtime parsing aliases/fallbacks across the remaining stores, config, HTTP/MCP/SDK, and provider routes. Reconcile canonical generator output against provider bundles and profile/action parity in `plan_4fc62af31642`; then audit package reachability, dependencies, docs, and historical fixture retention. Preserve other active plans and dirty paths.

## 2026-11-24 additional slice: canonical task creation

- Python SDK `HubClient.create_task`, HTTP `create`, and MCP `task_create` now accept only a non-empty `contract` object; MCP task-create fields and validation reject flat goal/task/title/description/criteria/scope/path forms before dispatch. Task creation no longer injects a default scope or translates path lists.
- Removed the task-create `session_id` input path. Existing contradictory MCP tests that expected this unsupported alias or flat goal were rewritten to assert rejection before backend dispatch.
- Updated public API/SDK/install/update documentation and regenerated API coverage from the source contract.
- Verification: focused canonical task-create selection passed (20 passed, 226 deselected); `surface_inventory.py --check` passed with 683 rows and no drift; `sync_prompt_policies.py --check`, `compileall`, `release_check.py --allow-installed`, and `git diff --check` passed. A preceding broad selection exposed four stale tests that required the removed session alias; they were updated and the focused rerun passed.
- Current worktree contains extensive pre-existing dirty tracked and untracked work. This slice preserved it. Full repository cleanup remains in progress.

## 2026-11-24 additional slice: generator and provider skill parity

- Removed a duplicate single-owner contract section from `generator.py` output and the shared orchestrator skill; kept the profile-gated batch replacement contract in the canonical section. Updated the assertion to require exactly one generated heading and synchronized the seven provider bundle copies to the shared source.
- Regenerated `docs/API_COVERAGE.md` and `.json` from the current AST contract after check found stale artifacts; output now matches current source (683 rows, no drift).
- Verification: `tests/test_generator.py tests/test_provider_plugin_bundles.py tests/test_generated_bounded_guidance.py` passed (69); `surface_inventory.py --check`, `audit_agent_surface.py`, `sync_prompt_policies.py --check`, `compileall`, `release_check.py --allow-installed`, and `git diff --check` passed.

## 2026-11-24 additional slice: strict config schema and profile docs

- Runtime now requires explicit `local_ai_hub.config_schema_version = 1` on every existing base and runtime override file; merging canonical defaults no longer masks missing markers. Dashboard-created runtime overrides carry v1; attempting to rewrite an existing unversioned override fails and sends the operator through update migration. Update migration still stamps version-0 base/runtime TOML with verified adjacent backups.
- Documented runtime/update boundary in `docs/CONFIGURATION.md` and `docs/INSTALLER_RECOVERY.md`. Synchronized profile route documentation to `PROFILE_OVERRIDES`, removed duplicate preprocessing mapping, collapsed conditional max VRAM rows to the source baseline plus explicit 32 GiB condition, and changed FP4 assertions to the platform/provider/hardware-gated catalog route.
- TDD evidence: the new base/runtime unversioned-source test failed before the load guard. Focused config/hardware/migration set passed: 123 passed. `surface_inventory.py --check` (683 rows, no drift), `audit_agent_surface.py`, `sync_prompt_policies.py --check`, compileall, `release_check.py --allow-installed`, and `git diff --check` passed.

## 2026-11-24 additional slice: exact unversioned v5 state migration

- Historical tag inspection established that v5.1.4 has no root state marker but writes Agent State with internal schema version 1, the exact recorded relation/embedding layouts, and `agent_board.sqlite`. v5 Agent Memory rejects retired tenant identity; valid source rows therefore have no tenant key to flatten.
- Added a fail-closed classifier for that exact unversioned Agent State signature. It enters the registered 6→7→8 offline chain; the chain validates and archives the board database. Tenant provenance, unknown core schemas, and unknown board layouts stop without guessing. The migration runner retains its verified backup and leaves live files unchanged on failure.
- Updated `docs/INSTALLER_RECOVERY.md` with the supported signature boundary and failure behavior. Earlier audit rows describing v5 as categorically unsupported are historical findings superseded by this exact signature-specific path; arbitrary v5/unversioned layouts remain unsupported.
- Verification: `python -m pytest tests/test_state_migration_registry.py tests/test_update_install.py tests/test_config_migrations.py tests/test_config_runtime_override_toml.py -q` passed (38). Integrated surface/generator/release checks remain to rerun after this slice.

## 2026-11-24 additional slice: endpoint statistics scope contract

- Source inspection found current endpoint statistics accept only absolute-root hashes or exact selectors. The `legacy:` basename behavior described in install/update prompt docs and two unit tests was already absent; those tests failed against current code. Removed the stale docs and expectations, retaining tests for explicit rejection.
- **Resolved in the next slice:** v8→9 archives the exact basename table into `endpoint_stats_basename_archive`, verifies row digests/counts, removes its obsolete indexes and runtime creation path, and deletes dead dashboard labels. Exact-root stats remain live; unknown table signatures fail with the original state retained.
- Verification at this slice: `python -m pytest tests/unit/test_endpoint_stats.py -q` passed (11); `surface_inventory.py --check` passed with 683 rows and no drift; `release_check.py --allow-installed` passed; `git diff --check` passed with existing LF/CRLF warnings. The following slice closes the stated dashboard/migration items.

## 2026-11-24 additional slice: endpoint statistics migration and runtime contraction

- Historical v5.1.4, v6.1 and v7.0.0 sources all use the same exact `endpoint_stats` basename-table schema alongside the separate exact-root table. Added state 8→9 to archive the old table in-place, verify its full row digest and count, drop its dead indexes, and validate the exact-root/call-id table signatures. The migration runner operates on a staged state copy; unknown or colliding schemas retain the original state and verified backup.
- Current runtime now creates/uses only `endpoint_stats_exact` and `endpoint_call_ids`. It rejects a legacy basename table before WAL/schema changes. Removed dead `legacy:` dashboard options and reset labels in the served HTML and modular TypeScript source. Updated the UI integration fixture to canonical v1 config.
- Updated `docs/INSTALLER_RECOVERY.md` for 8→9 and the full unversioned-v5 route (6→7→8→9). Initial table entries above are historical intake evidence; this slice supersedes their earlier state-version-8 descriptions.
- RED evidence: new valid-archive test first returned `status=current`; unknown-schema test did not fail. After migration implementation, both passed. A further regression exposed the SQLite factory enabling WAL before rejecting an unknown exact schema; the runtime preflight now opens without WAL, validates existing tables, and only then writes. The expanded migration/update/rollback/config/endpoint-stat/browser-integration selection passed (68), with one Windows symlink-privilege skip. `npm run build`, dashboard validator, compileall, surface inventory (683 rows, no drift), agent-surface audit, prompt-policy sync, `release_check.py --allow-installed`, and `git diff --check` passed. Git reports existing LF/CRLF normalization warnings only.

## 2026-11-24 additional slice: HTTP dispatch convergence inventory

- Current-source inventory: `POST_ROUTE_REGISTRY` has 182 registered route rules, while `POST_ROUTE_HANDLER_BOUNDARIES` names handlers for 11 IDs. `HTTPPostRoutesMixin.do_POST` dispatches those 11 through named handlers and handles the other registered routes through the remaining conditional chain. This is an internal routing transition, not evidence that those 171 routes are compatibility aliases; they are active operations and cannot be dropped as ballast.
- Treat full route convergence as a separate bounded implementation: move each still-active branch to an explicit handler/contract, prove route and authorization parity, then remove the remaining conditional dispatcher. Do not label the current HTTP surface unified while the fallback chain remains.
- Hub MCP tools are absent from the current tool schema. `hubctl plans` also failed before transport because the dirty checkout's `config.toml` is unversioned; the supported in-process project-plan interface remains available and was used. Source discovery used host-native bounded `rg` and Python inspection; indexed Hub retrieval remains unavailable in this session.

## 2026-11-24 additional slice: ownerless GPU fence behavior

- Current source inspection found an automatic TTL reaper for valid digest-only GPU fences whose owner was unknown. It could delete such a fence by file age from status, claim, or reservation paths. The live state directory was inspected read-only: no reservation fence, lease metadata, or capacity lease was present; only a durable operator-release marker remained. No GPU state was changed.
- Removed automatic expiry/reap of ownerless digest-only fences. They now stay fail-closed and cannot be replaced by a new internal or external claim. Existing explicitly owned reservation leases still expire by their recorded generation and TTL; the scheduler can still release its own verified internal fence. Explicit consented operator release remains audited. Renamed the reason code to `reservation_fence_without_owner_metadata` and documented the operator action.
- Removed two duplicate tests that asserted age-based clearing; one focused lifecycle regression now proves aged ownerless state remains byte-identical, blocks both claim types, and produces no implicit audit/release event.
- Verification: lifecycle, GPU status snapshot, and capacity lease selection passed (73). This change does not migrate an ownerless transient fence because its owner cannot be inferred safely; the explicit operator release path remains the recovery mechanism. Broader cleanup and acceptance remain open.

## 2026-11-24 additional slice: pagination alias inventory

- Crosswalk confirmed returned-count aliases throughout current repository search and code-index producers. Replaced them with `returned_count` and `total_matches`; response-budget search no longer reads `matches_count` as fallback. Removed duplicate `observed_match_count`, count fields nested in coverage/truncation, and the `matches` alias from Serena's code-index fallback.
- Removed generic diagnostic projection that stripped equal count fields from arbitrary caller payloads. Those fields remain opaque user data; current Hub producers no longer emit them.
- Added returned-count fields where a source only reported `matches_count`; exact-total and inexact-total semantics remain distinct (`total_matches` can be `None`). Response compaction retains result-prefix identity while dropping optional score detail as needed. Minimum-limit budget errors now give a usable recovery path.
- RED: revised contract regressions failed on the old aliases and source shape. A stale MCP assertion also expected hidden `exact_count` pass-through although it is absent from the public search schema; the SDK test now verifies rejection. Test isolation and repo-tools configs now carry required schema version 1.
- Verification: search, pagination, code-index, fallback, project-config, diagnostics, and test isolation → 245 passed, 1 codegraph skip. Repo tools, HTTP search quality, MCP operation contract, and pagination schema → 88 passed, 1 Windows symlink-privilege skip. `compileall`, `surface_inventory.py --check` (683 rows/no drift), `audit_agent_surface.py`, `sync_prompt_policies.py --check`, `release_check.py --allow-installed`, and `git diff --check` passed.
- Source scan confirms no retired pagination count aliases remain in Hub Python runtime. Historical evaluation fixtures remain as caller-payload test oracles, not active Hub output contracts.
- Cross-surface docs reconciled: `docs/HTTP_API.md` declares `exact_count` HTTP-only; the canonical MCP schema rejects it. Removed duplicate repository-search sections from install/update prompts and corrected them to distinguish MCP `search_mode` from the HTTP-only exact-count switch. The flag remains an active HTTP capability, not a compatibility alias; no runtime field change.
- Generator/provider regression set passed after aligning two CLI test configs to schema v1: 75 passed. `INSTALL_PROMPT.md` and `UPDATE_PROMPT.md` each now contain one repository-search section.

## 2026-11-24 additional slice: telemetry configuration documentation

- Runtime inspection of `DebugTraceStore` confirms its only configuration source is `[telemetry]`, including `max_list_limit`; both `defaults.toml` copies define that key under `[telemetry]`. `config.py` rejects the retired `[debug_traces]` and `[observability.debug_traces]` tables, while setup/update migration is the sole conversion path.
- Found stale active guidance in `docs/HTTP_API.md` and `docs/DASHBOARD.md` naming `debug_traces.max_list_limit`; corrected both to `[telemetry].max_list_limit`. `docs/CONFIGURATION.md` now names the option within the canonical section.
- Historical incident records in `docs/FINAL_COMPLETION_PLAN.md` and prior audit/evaluation materials still mention old `debug_traces` names as recorded observations. They remain historical evidence and were not rewritten as current instructions.
- `hubctl plans` could not initialize against the current checkout because the installed `config.toml` is unversioned. The read/edit path through `RepoPlanWorkspace` remains available; no installed state was changed.

## 2026-11-24 additional slice: embedding schema migration ownership

- Historical status at the 2026-11-24 revision: `MemoryStore._init_table` altered an exact three-column `agent_memory_embeddings` table during startup, while migration 6→7 also handled that signature.
- Removed the runtime ALTER path and legacy definition hashes. Runtime now accepts only the canonical table definition; `validate_durable_schema` checks its columns. Old three-column embeddings were readable by the explicit offline 6→7 migration, which added blank identity metadata rather than guessing a model or embedding space. The source-pinned converter DDL mentioned in this dated entry was removed with the converter-only support code on 2026-12-02.
- RED: the new runtime-rejection regression failed because startup did not raise. After the change, runtime fails closed on the old definition and the test confirms its original columns and row remain unchanged.
- Verification: `python -m pytest tests/test_audit_round2_embedding_versioning.py tests/test_state_migration_registry.py tests/test_agent_memory_candidate_scope_recall.py -q` passed (28); `python -m compileall -q src tools tests` passed; `git diff --check` passed with existing LF/CRLF warnings. Exact-source scan finds `ALTER TABLE agent_memory_embeddings` only under `tools/state_migrations.py`.
- Historical verification at that revision: Agent State root, T05 migration,
  and source-pinned converter contract tests passed (31). The converter tests
  and standalone converter were later removed on 2026-12-02; this result is not
  evidence of a current converter or current tenant-store recovery path.

## 2026-11-24 additional slice: profile aliases and remaining SQLite DDL

- Current runtime scan found short aliases `explorer`, `drafter`, and `critic` mapped to canonical `qwen-*` subagent profiles. These names were neither migration-bound persisted values nor documented profile IDs; generator fallback guidance even emitted `explorer` while defaults and provider docs use `qwen-explorer`.
- Removed the alias map and changed the generator fallback example to `qwen-explorer`. `OllamaSubagentCatalog.resolve` and the public `ToolAwareLocalAgent.run_profile` now reject short names; tests cover both rejection and canonical use. No persisted value requires conversion.
- SQLite audit: runtime no longer performs `ALTER TABLE` for Agent Memory. `preprocess_storage._init_db` rejects a noncanonical lexical index before WAL/schema initialization. The only FTS table rename/copy helper is `advance_fts_migration`; current runtime startup does not call it. The updater invokes it only on the staged state copy in state 6→7. Ordinary current-schema creation in runtime remains separate from conversion.
- Verification: profile/generator selection passed (77). `git diff --check` passed with existing LF/CRLF warnings. Source call scan showed `advance_fts_migration` used by the update migration and direct migration tests only.

## 2026-11-24 additional slice: provider skill package reproducibility

- Audited all eight provider directories. The seven native bundles checked by `_assert_shared_skills` byte-match the ignored, generated repository-local skill output; OpenCode intentionally has no bundled skills because setup installs them under OpenCode's discovered skill roots and its native plugin adds only host context/hooks.
- `tools/sync_prompt_policies.py --check` passes; provider bundle, feature-surface, bounded-guidance, and action-description tests pass (28).
- Reproduced a source-to-package discrepancy: running `write_all_generated` from tracked `src/local_ai_hub/defaults.toml` in a clean temporary directory changes `SKILL.md` plus `references/multi-agent.md`, `tools.md`, and `workflows.md` relative to every one of the seven static provider bundles. The current bundle test instead reads ignored `skills/local-ai-orchestrator` generated output and does not record the config/profile that produced it. Thus existing tests prove local mirror equality, not deterministic generation from tracked source.
- Open design choice before regeneration: pin static packages to one profile, make them profile-neutral and defer to live MCP schema/config-installed skills, or package per-profile variants. The approved cleanup design requires active-profile parity but does not select this packaging policy. No bundle content changed pending that decision.

## 2026-11-24 additional slice: dependency ownership

- `packaging` was listed as a runtime dependency but Hub runtime/source and tools do not import it. Direct imports occur only in release/test tooling; `huggingface-hub` still provides its own runtime transitive requirement. Moved the direct pin into the `dev` extra while preserving `packaging>=24,<27` for the development checks.
- Kept `PyJWT[crypto]` as a direct runtime pin: the MCP dependency also needs JWT transitively, but Hub release security checks rely on the patched minimum and the runtime crypto extra. External CLI and optional provider packages remain until their CLI/setup/extra ownership is proven redundant.
- Verification: `python -m pytest tests/test_audit_release_inventory.py tests/test_t19_packaged_sdk_smoke.py tests/test_release_runtime.py -q` passed (21), with one SDK smoke test skipped because isolated local setuptools is unavailable and network/global install is disallowed. `git diff --check` passed with existing line-ending warnings.

## 2026-11-24 additional slice: Antigravity instruction generation

- Installer duplicated the complete managed Antigravity activation policy as an inline template while MCP/skill/global-policy output already used `local_ai_hub.generator`. Moved this template into `generate_antigravity_skill_policy()` and made setup consume the canonical generator; installer retains only owned-block merge/backup behavior.
- Output text and ownership markers are unchanged. `python -m pytest tests/test_antigravity_setup.py tests/test_generator.py -q` passed (80); `python -m compileall -q src/local_ai_hub/generator.py tools/setup.py` and `git diff --check` passed (line-ending warnings only).
- Follow-up: moved the managed policy marker constants for global, token-economy, and Antigravity instructions into `generator.py`; `tools/setup.py` now imports those values for owned-block detection. Output bytes remain covered by setup/generator tests. Expanded generator/provider selection passed (97); compileall and diff check passed.

## 2026-11-24 additional slice: policy wrapper and default-profile config

- Removed the setup-only `build_global_policy` pass-through and `_DEFAULT_POLICY_CFG`; setup now calls the canonical generator directly, and `sync_prompt_policies.py` uses an explicit empty config. Updated tests to import the canonical function rather than treating setup internals as a second generator API.
- Updated a focused test config with required `local_ai_hub.config_schema_version = 1`, matching the current update-migrated config contract.
- Verification: targeted feature, Antigravity setup, generator, provider bundle, and prompt-sync tests passed (165); `tools/sync_prompt_policies.py --check` passed; compileall passed; `git diff --check` passed with existing line-ending warnings.

## 2026-11-24 additional slice: stale generator contract expectations

- Removed obsolete setup-generator wrapper/default-config references from tests and prompt-policy sync. Updated the stale `TestBuildGlobalPolicy` setup importer to call `generate_global_policy` directly.
- Reconciled integration assertions with the current generated policy wording and removed a source-text test that assumed all seven MCP tools are defined in `mcp_server.py` (the server is split across imported modules). Existing registered-tool/schema tests exercise the live surface.
- Updated one legacy config fixture to include schema version 1. Focused generator, feature, provider, prompt-sync and Antigravity tests passed (165); follow-up focused policy/registration/prompt-sync selection passed (6). `tools/sync_prompt_policies.py --check` and `git diff --check` passed; current provider reproducibility choice remains pending.
- Final stage validation: `python tools/release_check.py --allow-installed` passed on the working checkout.
- Documentation verification: repository Markdown scan found 0 broken relative links. `python tools/surface_inventory.py --check` passed (683 rows, no drift); `python tools/audit_agent_surface.py --check` passed with no errors.
- Initial targeted run exposed 37 synthetic-repository fixture failures because `make_repo()` omitted newly declared source files; it now creates every module in `SOURCE_FILES`. The complete `tests/test_surface_inventory.py tests/test_api_registry_documentation.py` selection passed (750).

## 2026-11-24 additional slice: remove unused legacy model loader

- `OllamaModelManager.load_model()` was explicitly marked legacy, had no production or test callers, and bypassed the scheduler's `prepare_model`/post-unload admission path for ordinary models. Removed the dead loader; scheduler admission callback remains because scheduler uses it directly. `OllamaModelManager.unload_model()` and mixed-backend unload routing remain active.
- Verification: `python -m pytest tests/test_ollama_transport.py tests/test_local_model_availability.py tests/test_scheduler_post_unload_telemetry.py -q` passed (90); source call scan found no residual `load_model(self, model, ...)` API; `git diff --check` passed with existing line-ending warnings.
- Follow-up in `ollama_models.py`: removed the unused `unload()` alias as well; scheduler and all internal callers use `unload_model()` directly. Same focused suite passed again (90); source scan found no legacy loader or alias definition/call.
- Re-audit of current `legacy` mentions distinguished real adapters from comments/guardrails: old Agent Memory tenant rows and legacy model APIs are rejected/removed; telemetry zeros keep percentiles unknown rather than guessing; completed deterministic cards are current enrichment candidates, not old schema support; old board import reads only a verified update archive after explicit repo/plan selection. No runtime schema conversion path was found in this scan. Remaining persistence-reader cases need a deeper migration mapping review.
- Removed both unused `OllamaModelManager.load_model()` and `unload()` runtime aliases; active scheduler uses `prepare_model`, `requires_post_unload_admission`, and `unload_model` directly. Related tests passed (90).
- Superseded by the GCI completion change: `plan_adopt_legacy_board` and its client, MCP, HTTP, and plan-workspace entrypoints were removed. The updater still performs the one-time verified SQLite-to-JSON migration; ambiguous global rows remain in the recovery archive because they have no repository identity.

## 2026-11-24 additional slice: canonical config test fixtures

- The reliability integration test helper generated user configs without `local_ai_hub.config_schema_version = 1`, asserting the retired runtime behavior that silently accepted unmigrated config. Added the canonical marker to the shared helper; earlier one-off fixture now follows the same contract.
- Verification: `python -m pytest tests/test_reliability_integration.py -q` passed (31), with one POSIX permission test skipped on Windows. This closed four previously failing timeout/error/index tests; `git diff --check` remains clean apart from line-ending warnings.

## 2026-11-24 provider profile steering recheck

- A current untracked workspace test, `test_provider_skill_snapshots_keep_active_laya_and_runtime_capability_gates`, explicitly requires provider bundles to retain active Laya guidance, live-schema authority, and high/max-gated `local_ai_work` guidance. The full provider bundle file passed (20).
- A proposed neutral static bundle prototype was not retained; it conflicted with that current acceptance evidence. Provider copies still match the ignored generated skill output, but the source profile is not tracked, so reproducibility remains open. Next: define and test a sanitized, version-controlled provider snapshot profile that preserves the required Laya/capability guidance; do not generate packages from user `config.toml`.

## 2026-11-24 current HTTP dispatch inventory

- `POST_ROUTE_REGISTRY` currently contains 182 unique active route IDs. `POST_ROUTE_HANDLER_BOUNDARIES` maps 11 IDs to named handlers; the other 171 are dispatched by the registered-route conditional chain in `HTTPPostRoutesMixin.do_POST`.
- These 171 entries are current HTTP operations selected by the active registry. Their presence in the old conditional chain is an extraction/consolidation state, not an old-client compatibility contract. Do not delete or alias them during cleanup; converge dispatch while preserving auth, mode, recovery, trace, error, and operation gates.
- Evidence: read-only import of `POST_ROUTE_REGISTRY` and `POST_ROUTE_HANDLER_BOUNDARIES` from `src/local_ai_hub/http_route_registry.py` returned 182/182 unique IDs, 11 named boundaries, and 171 remaining IDs. The named boundary dispatch remains inside `do_POST`'s established error boundary. No behavioral change or test run in this inventory slice.
- Plan interface status: active cleanup remains `task_canonical_cleanup` / `in_progress` in `plan_e2840d6c5f47`. MCP coordination tools are absent from the current tool schema. `tools/hubctl.py plans` could not initialize because the installed local `config.toml` lacks `config_schema_version = 1`; read-only `RepoPlanWorkspace.list_plans/get_plan` succeeded and confirmed the authoritative task. Do not edit the user's local config as part of this cleanup.

## 2026-11-24 persisted telemetry compatibility finding

- `_laya_decision_report` in `src/local_ai_hub/telemetry.py` accepts both `_LAYA_DECISION_FIELDS` and `_LAYA_DECISION_BASE_FIELDS`; for the base shape it injects six missing runtime/fallback fields as `None`. This is a live persisted-state dual-read, unlike malformed-record accounting, which remains current observability behavior.
- State migration currently ends at `CURRENT_STATE_VERSION = 9` (`src/local_ai_hub/state_lifecycle.py`) with the 8→9 endpoint-statistics migration. No telemetry/Laya record conversion was found in `tools/state_migrations.py`. The old shape contains 15 canonical fields; current records add `backend`, `fallback_reason`, `fallback_used`, `inference_latency_ms`, `queue_wait_ms`, and `runtime_latency_ms`.
- Required next step before changing the reader: define a recoverable next state migration for `telemetry.sqlite3.snapshots` that converts only the exact known base shape, validates affected rows and preserves invalid/unknown rows or fails closed according to the migration contract; then make report-time parsing current-shape-only and cover both migrated and rejected shapes.
- Nearby `config.validate_config` uses a missing-version default of 1, but `load_config` rejects missing `config_schema_version` before calling it. This helper default is not evidence that runtime startup accepts unversioned user config; classify it separately before changing a public fragment validator.

## 2026-11-24 migration-only Laya snapshot conversion

- Added canonical field sets in `src/local_ai_hub/telemetry_contracts.py`, shared by the report writer/reader and the updater migration.
- Bumped state schema 9→10. Update now converts only an exact recognized 15-field Laya decision row in `telemetry.sqlite3.snapshots` by adding six unavailable runtime/fallback values as JSON `null`. Current records are untouched; malformed or unknown rows remain byte-for-byte preserved and continue to count as invalid telemetry. Missing DB/table is a no-op; a telemetry symlink, orphan sidecar, bad DB integrity, or unsupported `snapshots` schema stops the update with the verified backup retained.
- Removed report-time old-shape normalization. Runtime accepts only the canonical current field set. Added migration coverage for conversion/value preservation, rejection and backup preservation on an unsupported table, and report rejection of the old shape.
- Verification: `python -m pytest tests/test_state_migration_registry.py tests/test_laya_telemetry.py -q` passed (36); migration/updater selection passed (46, 1 Windows symlink test skipped because the host lacks symlink privilege); `python tools/release_check.py --allow-installed` passed. These are static/isolated host checks; no installed runtime restart or live telemetry database migration was performed.

- Follow-up after the added duplicate-key guard: migration/updater/Laya selection passed (67 passed, 1 Windows symlink privilege skip); `python tools/release_check.py --allow-installed` passes after synchronizing the packaged preprocessing model default to the current root default (`qwen2.5-coder-prep-v4:3b`). The mismatch was confirmed as the only defaults drift; release check had reported it explicitly.

## 2026-11-24 POST dispatch extraction: agent state

- Added explicit registry-owned named handler boundaries for agent-state tasks, memory, incidents, verification, context, learning, and blackboard. Thin wrappers invoke the existing validated operations; the prior route-ID conditionals were removed. Authorization, mode, recovery, trace, payload, and common error gates remain before dispatch in `do_POST`.
- Registry now has 182 unique POST IDs, 18 named boundaries, and 164 remaining IDs in the conditional chain. No endpoint was removed or aliased.
- Updated direct HTTP test configs to declare canonical `config_schema_version = 1`; the tests had depended on runtime accepting unversioned configs.
- Verification: `python -m pytest tests/test_http_post_route_registry_t18.py -q` passed (61); selected direct HTTP agent-state transport cases passed (8); `tests/test_agent_state_operations.py` passed (24). An initial combined broad run had unrelated/stale unversioned config fixtures and ResourceWarning-as-error failures; the agent-state fixture files in this slice are now canonical, and the isolated route/operation selections pass.

- Follow-up extraction moved agent-state cleanup plus swarm dispatch/step/cancel from the route conditional chain into named registry handler boundaries. Counts: 182 active IDs; 22 named boundaries; 160 remain conditional. Route registry plus unscoped agent-state denial tests passed (91).

- Unified ten cancellable model/task service routes (`delegate_repo`, `solve_repo`, `route_context`, batch delegate, review/review_diff, reason, second opinion, compress, generate_tests) behind one named dispatcher. `POST_ROUTE_SERVICE_METHODS` is the explicit route-ID→service-method contract; handler preserves `X-LocalAI-Cancel-On-Disconnect` behavior and uses the existing active-delegate registry.
- Current dispatch count: 182 registered routes, 32 named handler boundaries, 150 IDs remain in conditional branches. Verification: route registry/cancellation unit suite passed (71); cleanup and swarm-dispatch HTTP acceptance tests passed (2). No endpoints or permissions changed.

- Extended the existing repository-analysis handler to eight repository POST routes: profile, map, code index, investigate, diagnose, briefing, deterministic query, and impact. Exact prior service method arguments, payload coercions, status handling, and route priority were preserved. Registry now maps all eight to the same named handler; their `do_POST` conditionals are removed.
- Current POST dispatch: 182 route IDs, 40 named boundaries, 142 conditional IDs. `python -m pytest tests/test_http_post_route_registry_t18.py tests/test_http_find_symbol_boolean.py -q` passed (82), including per-route service-argument assertions for all eight moved operations.

## 2026-11-24 canonical RAG MCP inputs

- The active RAG MCP handler accepted legacy aliases for workspace (`name`), result count (`limit`), search text (`task`, `text`, or `content`), document content (`text` or a file read through `path`/`file`), and diagram path (`path`/`file`). Its canonical names are `workspace`, `top_k`, `query`, `content`, and `image_path`.
- Removed those adapter fallbacks and removed `limit`, `task`, `path`, and `file` from the advertised operation contract. The canonical `workspace` field still maps to the docset HTTP API's internal `name` payload; that is transport translation, not an alternate MCP input.
- Updated ergonomic coverage to use canonical names and added schema assertions that retired fields are absent. Verification: `python -m pytest tests/test_agent_ergonomics.py tests/test_operation_contracts.py -q` passed (159).
- The `local_ai_work` Python handler also accepted hidden `id`, `goal`, `prompt`, and `workspace` aliases although its advertised MCP contract requires `work_id`, `task`, and `root`; repository callers use the canonical names. Removed the hidden parameters/fallbacks and updated behavioral/schema coverage. Verification rerun: `python -m pytest tests/test_agent_ergonomics.py tests/test_operation_contracts.py -q` passed (160); `py_compile` and targeted `git diff --check` passed.
- MCP stdio schema coverage initially failed because its TOML fixtures omitted the now-required config version, and one fixture reused the host's global state directory. Added `config_schema_version = 1` and a temporary isolated `state_dir`. Generator + stdio schema coverage now passes: `python -m pytest tests/test_mcp_stdio_contract.py tests/test_generator.py -q` (84).

## 2026-11-24 canonical coordination inputs

- Audited `local_ai_coord`'s live tool contract and adapter. Removed runtime input rewrites for `id`, `summary`/`result`, `timeout_seconds`, `resource`, task-list `state`, `notes`, `changed_paths`, and `path`/`file`; canonical inputs are task/question IDs, `reason`, `timeout`, semaphore `name`, task-list `status`, `next_action`, and `paths`. Removed retired alias fields from the operation schema and stopped silently stripping host-injected `changed_paths` before validation.
- `task_fail` now accepts `reason` only; task completion/failure no longer map summary/result into reason. `task_checkpoint` uses its nested checkpoint object; top-level `state_data` was removed. The update prompt now describes canonical RAG and coord fields.
- Replaced ergonomics cases that asserted alias acceptance with canonical-input cases and added operation-schema rejection coverage. Verification: `python -m pytest tests/test_agent_ergonomics.py tests/test_operation_contracts.py tests/test_mcp_coord_operation_acceptance.py tests/unit/test_mcp_parameter_normalization.py -q` passed (307).
- Revalidated generated MCP publication after the coord schema change: `python -m pytest tests/test_mcp_stdio_contract.py tests/test_generator.py -q` passed (84); targeted `py_compile` and `git diff --check` passed.

## 2026-11-24 canonical task media and batch inputs

- AST/schema comparison found direct Python-only `local_ai_task` parameters `image_path`, `path`, `audio_path`, and `file`; runtime selected them as aliases for vision's `image_artifact_id` and transcription's `candidate`. Removed those signature and runtime fallbacks. Removed the advertised `items` batch alias; `tasks` remains canonical.
- Updated task ergonomics and contract checks to cover canonical `image_artifact_id`, transcription `candidate`, batch `tasks`, and retired-field rejection. Updated current update-prompt text for these actions.
- Verification: `python -m pytest tests/test_agent_ergonomics.py tests/test_operation_contracts.py tests/test_mcp_coord_operation_acceptance.py tests/unit/test_mcp_parameter_normalization.py tests/test_mcp_stdio_contract.py tests/test_generator.py -q` passed (394); targeted `py_compile` and `git diff --check` passed.

## 2026-11-24 canonical semantic task inputs

- Removed query and diff from the public local_ai_task schema/signature. Canonical inputs are 	ask for delegate/xplore, problem for eason, code with optional 	ask instruction for eview, question with optional candidate for second_opinion, and 	ext with optional 	ask instruction for compress. Retired overloads reject; reason and second-opinion validation no longer accepts 	ask.
- Updated current install/update prompts and replaced tests that asserted query/diff/context/prompt/candidate alias behavior with canonical cases/schema checks.
- Verification: 10 focused canonical-input tests passed; py_compile and git diff --check passed. The larger selection ran 287 passed and 6 failed: 3 independent checkout/config issues (unversioned temp config, missing negative-knowledge root, diagnostics configuration), plus stale alias tests that were updated in this slice. The val_suite test remains blocked by detailed_diagnostics_disabled; it does not exercise the changed semantic inputs.

## 2026-11-24 generated repository guidance alignment

- Audited generated action examples against the live repo contract. Fixed callers/callees and refactor-impact to use query, declarations to use declaration plus query, and affected-test lookup to use the singular path field. Removed stale definition/symbol examples from generated trigger guidance.
- Added a generator regression test asserting the emitted action/field examples are canonical.
- Verification: python -m pytest tests/test_generator.py -q passed (57); MCP generator/schema/operation-contract selection passed (176); targeted py_compile and git diff --check passed.

## 2026-11-24 live prompt contract reconciliation

- Reconciled install/update prompt statements for task, artifact, coord, RAG, and repo fields with current canonical contracts; removed stale task alias examples and updated repo lookup examples from symbol/definition to query/declaration.
- Generator guidance regression selection passed (57). Prior MCP generator/schema selection passed (176). Text search still finds historical evaluation and audit records; those are evidence, not current usage guidance, and remain untouched pending a wider documentation classification pass.

## 2026-11-24 repo field aliases and generated guidance

- Removed Python-only symbol and ile inputs from local_ai_repo; removed ile from the shared schema and retired the symbol action-scoping rule. callers, callees, and implementations use query. generate_tests_for_diff uses path; its changed_paths fallback and schema permission are removed.
- Updated old ergonomics cases to assert canonical query behavior and alias rejection; added shared-schema assertions. Generated trigger examples now use canonical query, declaration, and path fields.
- Verification: focused repo alias/schema tests passed (6); generator suite passed (57); py_compile and diff check passed. Broader MCP schema selection passed before this latest repo schema slice and will be rerun after the next bounded edits.

## 2026-11-24 repo canonical action surface

- Removed the live repo action aliases diff, stat, ead_file, definition, eferences, ind_references, and ind_symbol from the action enum and runtime normalization. Canonical replacements are git_diff, ile_info, source, declaration, callers, code_index, and query fields.
- Removed symbol/ile parameters, schema field ile, and generate_tests_for_diff.changed_paths fallback. generate_tests_for_diff requires canonical path. Updated live prompt examples and action-guide tests.
- Verification: combined canonical repo/schema/generator/MCP stdio selection passed (89); earlier generator-only and focused repo field selections passed; py_compile/diff check passed before the action enum change, rerun in next verification slice. Historical evaluation fixtures still cite old names and are retained as evidence until doc classification.


## 2026-11-24 remaining repo overloads and schema ballast

- Removed glob and the action synonyms from repo enum/normalization; current actions include git_diff, git_status, ile_info, source, declaration, callers, code_index, and ind_files. Removed patch aliases 	arget/eplacement; patch uses old_code/
ew_code, while atch_replace uses dits. ind_files uses pattern, structural search uses query; context rejects 	ask, and pipeline accepts steps only. Dropped unused repo schema fields id, goal, prompt.
- Corrected old alias tests and one test that had inspected the last generic telemetry POST instead of the incident endpoint.
- Verification: python -m pytest tests/test_agent_ergonomics.py tests/test_operation_contracts.py tests/test_audit_action_guide_remediation.py tests/test_generator.py tests/test_mcp_stdio_contract.py -q passed (259); py_compile and diff check passed.

## 2026-11-24 generated bundle synchronization

- Rebuilt checked-out skill, reference, instruction, MCP manifest, and tool-schema outputs with write_all_generated using the current installed configuration plus its updater-owned schema-version marker. No repository config/state was changed by that marker; it was applied to a temporary config copy for generation.
- Synchronized the generated orchestrator skill/reference tree to all seven provider plugin bundles. Verified all copies are byte-identical and stale repo aliases are absent from skill, tool reference, generated instruction, policy, and MCP schema outputs.
- Verification: generator/MCP stdio tests passed (85); full canonical repo/contract/generator selection passed (259); generated-copy consistency check reported no mismatches. Goal remains in progress; artifact/RAG/coord and whole-repository dead-code/migration audit remain.

## 2026-11-24 explicit RAG docset identity

- Source and contract audit found `docset_index` using `query` as the docset name and `docset_search` silently selecting `default`. These are hidden overload/default behaviors, not persisted-format migrations.
- Both actions now require an explicit non-empty canonical `workspace` (docset name); search also requires `query`. `docset_index` rejects query-only naming. Updated MCP descriptions and the generated orchestrator guidance. No data migration is needed because stored docset records and IDs are unchanged.
- `python tools/surface_inventory.py --write-doc` refreshed API coverage (674 rows, no drift). Focused contract/generator/MCP stdio verification passed (89 tests). A broader acceptance selection had 107 passes and two unrelated stale projection assertions (`search` score and `local_ai_work.get` response fields); those findings remain outside this bounded change.
- Regenerated the canonical skill, policy, MCP schemas and instructions from `defaults.toml`; propagated the orchestrator skill/reference outputs to all seven plugin bundles and verified byte identity. The MCP generator description now states the same required docset identity. `write_all_generated` was scoped to the repository; no configured install directory was written.
- Reviewed the update migration entry points: config schema v0→v1 and ordered state migrations already run in setup/update before runtime activation. This RAG change alters only request validation and leaves persisted docset state unchanged, so it requires no migration step.

## 2026-11-24 explicit artifact source scope

- `local_ai_artifact(action="source")` previously resolved an omitted root to the Hub process workspace. That made source access depend on implicit process-global scope instead of the caller's repository. Source now requires an absolute `root` and `path`; the runtime rejects missing/non-rooted scope, and the action schema marks both fields required.
- Updated the tool description, generated orchestrator guidance, install/update prompts, API coverage, and tests. Artifact retrieval/list actions remain unchanged. No persisted format changed; no state/config migration is needed.
- Verification: focused source/artifact/coord/ergonomics/contract selection passed (219; 2 symlink cases skipped because this Windows host disallows symlink creation). Generator/MCP stdio/artifact schema selection passed (86). API coverage was regenerated; final `surface_inventory.py --check` and plugin-copy identity check follow.
- Coordination review has not found an input alias in the memory guard: `query`, `name`, and `content` are canonical for other coordination actions and are passed to strict per-action validation, which rejects fields outside the selected action. Rootless `memory_find` intentionally searches the owner-global memory scope; it is a scope behavior, not proven legacy compatibility. The explicit runtime importer was removed by the GCI completion change; the verified archive writer and reader remain confined to the updater migration path.
- After the final generator refresh and plugin sync, `python -m pytest tests/test_provider_plugin_bundles.py -q` passed (20). A broader provider-surface run during an incomplete copy pass had 9 failures; the copy pass was corrected, then this bundle suite passed. Do not treat the intermediate failures as current provider state.

## 2026-11-24 explicit migrated-board archive boundary

- Resolution: the former `plan_adopt_legacy_board` migration-completion action was removed from runtime APIs. State update 7→8 still validates and archives the retired board database, then removes it; archive rows remain preserved because global records have no safe repository assignment.
- Removed the hidden `legacy_items` argument and replay-hash fallback from the file-backed importer. `board_items` is now the single accepted item field and must be a list. Runtime cannot silently substitute an empty collection or old alias.
- Verification: `python -m pytest tests/test_repo_plan_workspace.py tests/test_repo_plan_workspace_replay.py tests/test_repo_plan_api_regressions.py tests/test_consolidation_single_planner.py -q` passed (79; one symlink test skipped due to Windows privilege). Updated installer recovery documentation to distinguish the versioned archive import from SQLite runtime support.
- Final cross-surface rerun after generated-copy alignment: `python -m pytest tests/test_feature_surface_parity.py tests/test_provider_plugin_bundles.py tests/test_generator_action_descriptions.py tests/test_fallback_policy_instructions.py -q` passed (36). `python tools/surface_inventory.py --check` passed with 674 rows and no drift.

## 2026-11-24 incident placeholder migration

- Audit found persisted incident rows treating `verified_fix="resolved"` as a legacy sentinel across record decoding, retry selection, list/count SQL, and regression suggestions. These branches kept a fabricated status alive in current runtime.
- Added ordered state migration 10→11. On the update's staged state, it validates the exact incident table shape and database integrity, atomically changes sentinel rows to unresolved with no verified fix, verifies row counts and integrity, and relies on the updater's retained backup for recovery. Version 11 validation rejects the sentinel. Unknown schema and sidecar-only state fail closed.
- Current writes through capture, resolve, and resolve_all reject the reserved placeholder before persistence. Removed sentinel-based read/query compatibility branches; incident initialization fails closed if a noncanonical row is present. Event log entries remain unchanged as historical audit evidence; incident events are not replayed into the projection during startup.
- Verification: `python -m pytest tests/test_agent_incidents_http.py tests/test_agent_incidents.py tests/test_agent_incident_scope.py tests/test_auto_negative_knowledge.py tests/test_incident_regression_watchdog.py tests/test_state_migration_registry.py -q` passed (61). This includes exact-shape migration, unknown-schema backup preservation, HTTP/write rejection, and rejection of a noncanonical persisted row. Targeted `compileall`, `python tools/surface_inventory.py --check` (674 rows, no drift), and `git diff --check` passed. The earlier initial run exposed stale current-version expectations; all were corrected, while intentional version-10 boundary assertions remain at 10.

## 2026-11-24 task-page contract and root pagination

- Removed exported `TaskList(list)` and its `has_tasks`/`is_truncated` helpers. `TaskStore.list_tasks()` now returns immutable `TaskPage(tasks, query_truncated)`; internal callers use the explicit fields, and query truncation is no longer read through `getattr` fallback. Updated Python SDK documentation and tests for the public in-process API change.
- Removed the `scoped_page=true` GET opt-in. Any authorized `root` now uses the same bounded repository-filter-before-pagination path; no root keeps the global page. Dashboard no longer sends the flag. Historical completion-plan text labels the old switch and points to the superseding contract.
- Removed eight stale `local_ai_repo` dispositions from the surface audit, then `python tools/audit_agent_surface.py` passed with zero errors.
- Verification: core task and pagination/query selection passed (138); root-scoped/dashboard focused checks passed (6); broader related selection passed 300 with one skip and seven failures, of which five were stale TaskPage/root-pagination fixtures fixed in the follow-up focused run. Two remaining failures were unrelated (semantic-diff client route expectation and an HTTP RAG deadline assertion). API inventory check reports 674 rows and no drift; targeted `compileall` and `git diff --check` pass.

## 2026-11-24 generated dashboard HTML alignment

- The runtime serves `ui_static/dashboard.html`; `dashboard_agent_os.ts` is the editable dashboard source, but its current build emits a JS bundle and does not regenerate the served HTML. Removed the stale `scoped_page=true` request from the shipped HTML copy to match the canonical root-scoped pagination contract.
- Verification: `python tools/check_dashboard.py` passed (358 unique IDs; Node syntax check available). The dashboard/task selection passed 8 tests; one unrelated existing Laya telemetry fixture failed because its metadata fields no longer match the strict runtime contract. Do not count this selection as green. `tests/test_laya_candidates.py` passed (102). `git diff --check` returned 0; Git reported an existing extra blank line at EOF in `docs/audits/2026-11-24-project-wide-audit.md`.
- **Resolved after the initial inventory:** the native desktop cutover removed the dashboard, editable browser sources, TypeScript build files, and their runtime routes. `tools/check_desktop_cutover.py` rejects a reintroduced dashboard, retired imports, or browser build steps in CI. The earlier bundled-HTML duplication is no longer a current source-generation candidate. Provider/skill output reproducibility remains open.

## 2026-11-24 config validator fragment contract

- Rechecked the apparent `validate_config` default `config_schema_version = 1`. It does not let runtime startup accept an unversioned file: `load_config` explicitly checks every existing base/runtime TOML before merging defaults and before calling `validate_config`. The updater migrates v0 configs through `tools/config_migrations.py` and installs the current marker.
- `validate_config` is also used by the dashboard for prospective settings and by focused callers/tests that intentionally pass partial config fragments (for example `[server]`, `[security]`, `[laya]`, or `[code_index]` only). Requiring the marker in this fragment validator would change that deliberate interface; the only accepted disk-config path already has the strict version gate. Classify this default as partial-config validation behavior, not proven runtime backward compatibility. No source change warranted by this finding.
- Evidence: `src/local_ai_hub/config.py` call sites and load ordering; `tools/config_migrations.py` v0→v1 migration; direct fragment callers in `http_admin.py` and the focused tests listed above. No tests run for this read-only classification.

## 2026-12-01 isolated cleanup candidate

The candidate was built in the `codex/hub-canonical-cleanup` worktree. The
dirty primary checkout contains separately owned edits. The unified plan still
tracks `plan_e2840d6c5f47/task_canonical_cleanup`.

| Area | Classification and evidence |
|---|---|
| Recovery journal and OpenCode authorization | Removed terminal-state inference from raw historical response bytes and the retired OpenCode HTTP token. Journal/replay, bridge tests, and an AppContainer named-pipe status read passed. An inconsistent request remains explicitly unknown. |
| Boards and memory | Retired implicit board IDs, the global list action, and public memory identity aliases. HTTP GET and POST now share Git-authoritative, single-scope memory reads. The focused memory suite passed 96 tests, including transport over loopback. |
| Previously persisted state | Archived board and historical Agent OS readers live in update tooling. Migration 20→21 converts retired external-index status `skipped` to `unavailable`. It retains backup, validates the result and leaves `ready` intact. The preprocessing/migration suite passed 106 tests. |
| RAG | Search probes the selected workspace directly. HTTP and MCP expose one bounded inventory shape. API clients keep workspace IDs and desktop rows present registered roots. Search/retrieval passed 118 tests and inventory/bridge passed 48 tests. |
| OpenCode workspace | Removed the private launcher's automatic copyback and its Windows replacement machinery. Patch export uses a host-owned Git baseline and waits for an empty Job. Windows tests cover export, preservation when the source changes, and checkout isolation. OpenCode 2.2.5 exercised a real MCP tool call through the managed relay against a fixture backend after the broker's metadata contract was aligned. The public launcher remains gated. |
| Generated artifacts | Provider docs check passed for 59 files. The API inventory check matched 677 rows and the surface audit passed. |

Integrated revision `9f6096cb` includes the then-current master
`3c7958b8`. A focused integration run passed 259 tests with one Windows
directory-symlink skip. It covered migrations, provider surfaces, RAG, memory
binding and the real OpenCode fixture. Sdist and wheel contents were checked.
The sdist carries the offline migration tools and the wheel carries the
canonical runtime. Full release and live provider acceptance remain open.

The HTTP latency path previously stored both a missing phase and a measured
zero as zero. The update migration 21→22 preserves the raw durations, marks
positive historical samples as measured and keeps ambiguous historical zeros
unknown. Current HTTP events record phase measurement coverage explicitly,
including measured zero.

The state 22→23 update replaces the two task-board spellings with storage keys
bound to the authorized checkout. It restores swarm sections backed by the
matching durable step snapshot. Sections without that provenance are preserved
in the offline archive. Context compilation now reads scoped boards only.
The focused migration, task-board, swarm and context checks passed 152 tests.

The asynchronous job schema check and RAG workspace root check reject
unrecognized state before changing it. The file-lock implementation still
coordinates current ordinary path writers with current directory-descriptor
writers. These are storage guards that remain in use.

Derived index initialization used to run a full SQLite vacuum when opening an
existing database in a different storage mode. Startup and deleted-project
cleanup now preserve existing modes. New code, RAG, deterministic and
preprocessing indexes enable incremental vacuum before opening WAL. Offline
compaction can convert an existing code index. The incremental vacuum call now
consumes its full bounded batch instead of stopping after the first page.
Storage and cleanup checks passed 114 tests. Write-actor and wheel startup
checks passed another 43.

The updater moves the retired embedding provenance keys in both TOML files
and keeps verified adjacent backups. Conflicting pins in one file require
operator resolution. Embedding initialization and RAG fingerprinting now read
the explicit embedding keys. Configuration migration passed 22 tests.

## 2026-12-01 generated MCP catalog and handshake

OpenCode's compact projection had made `local_ai_status.detail` and
`local_ai_artifact.action` mandatory despite their registered defaults. The
shared MCP schema builder now owns both projections. The compact catalog
still omits the large action-conditional union, and dispatch still enforces
action-specific arguments. The regression reproduced on real MCP `tools/list`.

The handshake verifier now checks the tool set selected by the effective
configuration and client adapter. When a clean source checkout has no config,
it uses defaults with an isolated state directory. Missing and unexpectedly
advertised tools both fail the probe. The previous probe falsely rejected
intentional CPU configurations with local model and RAG tools disabled.

Provider and generator baseline checks passed 869 tests. After the changes,
137 focused tests passed, including real stdio exchanges for Codex and OpenCode
across all seven hardware profiles, generated versus observed action enums,
and the isolated loopback Hub cold start. A previous cold-start run failed
before the isolated rerun and final focused run passed. Provider snapshots
matched all 59 checked files. The stdio matrix exercises server adapters. Real
provider applications and model-backed calls are separate acceptance checks.

## 2026-12-01 coordination configuration and update recovery

Historical `[coord]` and `[coordination]` tables provided a second switch beside
the documented `features.coord`. Config loading now requires the single
boolean switch. The updater preserves the effective base and override values,
the priority of the old tables, and verified originals of changed documents.
An override that enables coordination despite a base veto is anchored in the
canonical switch before either legacy gate is removed. Each replacement keeps
the effective setting stable, and the next update can finish interrupted work.

Migration now prepares and validates both config files before replacing either.
A conflicting embedding setting in the override previously left the base
partially migrated. A denied replacement keeps the verified original backup
and removes the unused temporary file. The coordination transition was checked
against 2,304 setting pairs and 2,354 interruption boundaries. The selected
configuration, migration, generator and documentation checks passed 55 tests.

## 2026-12-01 release candidate defaults

The first clean-checkout gate found a source default of 2.5 seconds and a
packaged default of 5 seconds for foreground Git status. The earlier timeout
change had updated only the packaged file. Both now use the reviewed
5-second budget. The focused parity suite now compares the actual checked-in
TOML files as well as controlled fixtures. The version remains marked
`release-candidate`, which the production-only gate rejects.

## 2026-12-01 integrated candidate and stdio process ownership

Candidate `312b7db900182d15639230fefd8179f6595ef3b1` passed the clean checkout
candidate gate, 59 provider snapshots, 677 API coverage rows and wheel/sdist
content checks. The wheel SHA-256 was
`c49bd26bea7eec329382a1b11aa08d31ff106fbe94a2facd09e59710614630cc`.
It passed dependency checking and the installed-wheel health, MCP status and
planner smoke tests in a fresh virtual environment. Real Codex app-server
listed seven tools from the wheel and preserved the two selector defaults.
Real OpenCode 2.2.5 connected to the wheel through independently scoped stdio.
These checks use isolated state and exercise transport without model inference.
Native Windows desktop tests passed 438 cases. The provider manifest and
desktop bridge selection passed 53 Python cases.

The candidate's larger Python selection returned 316 passes and a cold-start
failure. The cold-start test passed on its own. An independent regression
proved that `python -m local_ai_hub.mcp_server` initialized two server objects.
The client adapter requested the canonical module while the script instance
was still initializing, before the tools handshake.
The CLI now enters the canonical module before constructing any runtime
services. Status uses the same canonical import as other tools. The cold
wire test now finishes initialization before sending calls and keeps stdin
open until both outstanding responses arrive. The 104-test focused MCP replay
passed, including the concurrent first tool requests.

The follow-up automatic hardware profile regression reproduced with one `auto`
configuration and a high inventory. The daemon exposed review while stdio
used the low profile and omitted it. The MCP catalog and its verifier now
use the canonical hardware detection for `auto`. Explicit profiles keep
their fast path. On Windows, the measured cold handshake and tool list took
2.47 seconds with explicit high and 7.11 seconds with automatic high. Both
published review without starting a daemon. The selected hardware, MCP,
manifest and handshake checks passed 125 cases.

## 2026-12-01 OpenCode integration

Merged the upstream verified binding and attempt-fence fixes. The local pipe
continues to require canonical session IDs. Read-only calls can use session
metadata without a client instance ID. Task mutation requires both IDs.
Updated the Windows bridge fixtures to use the bridge's real MCP request
function. The fixture observes that the workspace owner and bridge share the
managed session and that both exit when the workspace owner finishes.
The focused suite passed 200 Python cases and skipped one Windows symlink
case. The OpenCode JavaScript suite passed 41 cases. Two Windows AppContainer
checks passed, including a real OpenCode launcher test with a fixture backend.

The named-pipe broker still has two MCP dispatch routes. The main OpenCode
plugin uses `/mcp` for catalog status, repository status and its typed task
tool. The bridge and goal plugin use `/api/opencode/mcp` for bounded search
and verified task actions. The launcher starts the bridge and configures the
main plugin. References alone do not justify deleting either route. A future
consolidation has to preserve the transports' fixed repository, caller
identity, operation allowlist and attempt-fence checks.

## 2026-12-01 direct OpenCode task mutation and package acceptance

Candidate `0e8e5e33726fa022494b562ba265ae6ef4cde68b` passed the candidate
release gate, all 59 provider snapshots, 677 API rows, package contents and
the installed-wheel smoke. Wheel SHA-256 was
`c79b47d7b5e4389ff16251211197f2e57df23bb42b5bd327e2281dfe31ea1bac`.
Codex and OpenCode 2.2.5 established real automatic-profile handshakes from
that wheel. Codex exposed review and both existing selector defaults.

The model-facing `local_ai_goal_task` tool remains used by the managed
OpenCode plugin. Its direct checkpoint had forwarded the old binding fields
without the revision required by the current HTTP handler. Mutations now pass
the exact session and immutable binding revision, claim the active attempt
using the host client identifier, and forward the returned fence. Checkpoint
also sends the current checkpoint revision. The fence is stripped from the
model-facing reply. A loopback test with a real bootstrapped project and local
Agent OS store accepted and persisted the direct checkpoint. The Git identity
write uses the shared metadata deadline, matching identity reads. Another
139 focused broker, project identity and HTTP authorization tests passed.

The older full AppContainer profile-boundary fixture stopped during setup
before it exercised this action. Its task fixture predates the required
typed execution contract and bootstrapped Git project identity. The dedicated
HTTP check and the two earlier managed AppContainer checks have independent
evidence.

## 2026-12-01 authenticated managed OpenCode integration

Integrated the upstream authenticated managed goal route over `/mcp`. The
controller reads the canonical 64-character checkpoint revision and rejects
the retired timestamp precondition. The fixed repository and the host-only
Hub token stay with the broker. The launcher continues to grant OpenCode an
isolated Git workspace and requires an explicit patch export to transfer edits.

The focused broker, dispatcher, AppContainer and launcher suites passed 142
Python tests with one platform-specific skip. All 66 JavaScript tests passed.
The real loopback task request persisted a checkpoint. Windows tests passed
the profile boundary, receipt and cancellation scenarios, patch export, and
the real OpenCode launcher round trip against a fixture backend.

## 2026-12-01 one managed MCP dispatcher

The private `/api/opencode/mcp` adapter had no production caller after the
goal controller switched to the authenticated `/mcp` route. Removed the old
dispatcher, the unused callback wiring, and the standalone stdio bridge that
targeted it. The launcher smoke capture now wraps the handler that serves
the actual managed status request. A Hub response that confirms persistence
before failed reconciliation retains that evidence through the active route.

The focused broker and launcher suite passed 112 tests with one platform
skip. JavaScript passed 68 tests. Windows and loopback checks passed eight
scenarios including the actual OpenCode launcher with one observed status
call in acceptance-smoke mode against a fixture backend. The migration,
canonical HTTP and generated contract selection passed 636 tests with two
Windows symlink privilege skips.

## 2026-12-01 reachability candidates

The static reachability report is incomplete: duplicate names make 2,204
symbols ambiguous. Its 1,298 unreachable candidates therefore need caller
checks before removal. Two candidates had no production or test callers and
only forwarded arguments to another function: the SQLite degraded-fallback
wrapper and the OpenVINO probe-cache wrapper. Both were removed. The SQLite
HTTP fallback behavior remains available through its actual `retry_busy`
callers.

Other inspected results remain supported. The Codex hook resolver has a live
hook caller. The benchmark's old ETag implementation is a parity oracle used
by identity tests. SQLite canonical-state rejection protects against opening
unmigrated filenames and remains in application and lease startup. At this
audit's original revision, the single-owner converter was described as an
offline tool separate from startup. That disposition was superseded on
2026-12-02 when the standalone converter and its support code were removed;
this historical statement does not describe current behavior. Historical
board archive code is still called by the update migration.

After the removals, the targeted SQLite fallback, durable state, Codex hook,
and context identity tests passed. Ruff passed. The release checker reached
the source tree and failed on existing ignored `.serena/`, `build/`, and
`src/local_ai_hub.egg-info/` directories. They were left intact. The global
reachability report remains incomplete and is not sufficient evidence to
declare every candidate examined.

## 2026-12-01 continued source review

Reviewed remaining source hits for `legacy`, `fallback`, and compatibility.
`agent_memory.py`, async job startup and incident startup reject retired stored
fields before normal operation. Their matching conversion and state migration
logic is under `tools/`; these are fail-closed boundaries around one-time
conversion, not dual-read behavior. The benchmark's old ETag implementation
is retained as a parity oracle. The benchmark-only legacy scan simulates a
removed query and does not participate in runtime retrieval. The project
command compatibility check and the desktop `fallback_to_ollama` setting
have production or generated-contract callers, so they were not classified as
dead code from their names alone.

This source review did not prove the status of every static dead-code
candidate. Reachability analysis is still incomplete, and generated provider
bundles, full persisted-store origins, and
provider/profile parity remain open in the original inventory. No broad
cleanup claim follows from the targeted removals.

Current-source confirmation: `python -B tools/check_desktop_cutover.py`
passes on this candidate. `git show v5.1.4:src/local_ai_hub/async_jobs.py`
has the same `async_jobs` and progress columns as current startup checks; the
column-order guard is for unknown layouts and does not provide a legacy read.

## 2026-12-01 orphaned utility removal

Repository-wide exact-reference search found `dead_code_pruner.py` referenced
only by its own implementation and two isolated tests. It was not exported,
registered as a command, or called by runtime/tool code. Removed the unused
AST rewriting utility and its tests; the live read-only reachability report is
separate and remains available. No persisted data or current API is affected.

The NVIDIA probe also had a third `nvidia-smi` query that omitted
`compute_cap` specifically for legacy drivers. Removed that compatibility
query; discovery now stops when both canonical queries fail. A focused test
asserts that no third query runs.

## 2026-12-26 provider snapshot reproducibility refresh

The earlier open finding that provider snapshots lacked a tracked source
profile is superseded on the current dirty `master` candidate. The snapshot
sync derives provider content from tracked `defaults.toml` and generator/skill
sources; it does not read user `config.toml`. Current read-only
`python -B tools/sync_provider_docs.py --check` reports 67 files checked and
0 stale. Current focused
`python -B -m pytest -q tests/test_provider_plugin_bundles.py::test_provider_skill_snapshots_keep_active_laya_and_live_schema_authority`
passes 1 test in 2.02 seconds.

Candidate inputs at verification:

- `defaults.toml`: `DCF531E7527DA592A94027433CACF88C6B9B99B7A634E1FD975C417590663C87`
- `src/local_ai_hub/generator.py`: `2CE37EDA72F0DF7E598BF4F3CE5FCE439435C3668426EDBFD7EEB29FF6ADB881`
- `tools/sync_provider_docs.py`: `C437454A1222195C0AF8B4663C3C29645B5026CCBFCB11AFF2AF2AF4EF368B26`
- `tests/test_provider_plugin_bundles.py`: `DD053742A993DA1C0691C0C5FFE8B259EB8D88BBBAA9730C43B77823CFA1D0D6`

This closes source snapshot reproducibility and active Laya/live-schema
content coverage only. It does not establish real provider application
acceptance, installed-wheel identity, model availability, or inference.
