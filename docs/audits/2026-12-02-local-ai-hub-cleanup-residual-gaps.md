# Canonical cleanup: remaining gaps

**Snapshot date:** 2026-12-02

**Repository:** `C:\Users\Adam\.local-ai-hub`

**Branch and source revision reviewed:** `master`, `0c4b6fc5f0c4ea93b62e1bdbdb2907912aad1795` (`chore: commit pending workspace changes on master`)

**Purpose:** Record what the preceding canonical-only cleanup removed, what remains intentionally supported, and what still needs source or runtime evidence before claiming that the repository contains no legacy behavior or unnecessary code.

This is a residual-gap ledger, not a declaration that the entire repository has been exhaustively proven clean. The source revision above is the baseline for the reported implementation and focused test results. Its commit includes both cleanup and unrelated desktop work; aggregate commit/file statistics must not be presented as cleanup-only measurements. The documentation commit that adds this report is separate.

## Canonical behavior contract

Current runtime, APIs, configuration, and persisted formats should have one canonical form. Backward compatibility, fallback aliases, retired runtime paths, unused wrappers, and duplicate implementations should be removed when evidence confirms they have no required current caller. The exception is a deliberate, bounded, one-time migration executed as part of an update. That exception does not authorize an old format to remain a normal runtime input indefinitely.

Removal must preserve data and trust boundaries. Unknown or retired persisted schemas should fail closed with actionable diagnostics; they should not be silently reinterpreted, discarded, or converted by an unrelated runtime code path. Historical documentation and fixtures may remain when explicitly marked as historical evidence and are not presented as supported current behavior.

## Work already evidenced on the baseline

The immediately preceding cleanup pass recorded these changes and checks:

1. Removed the standalone historical tenant-store conversion CLI, `tools/convert_single_owner_state.py` (reported as 2,115 lines), along with converter-only support/disposition modules, registries, and tests. The converter was not part of setup or the update chain. Its operational instructions were removed from `docs/OPERATIONS.md` and `docs/INSTALLER_RECOVERY.md`.
2. Kept update migration entry points in `tools/config_migrations.py`, `tools/state_migrations.py`, and `tools/agent_state_migration.py`. The historical board archive remains only where called by the update chain.
3. Removed private helpers, re-exports, and wrappers that had no direct caller after checking the repository references: memory scope/save helpers, task projection save helper, Antigravity startup/PID helpers, code-index owner/blob helpers, command diagnostics helper, preprocessing file search helper, project path override helper, tool argument helper, host adapter matcher, HTTP authorization aliases, git numstat parser, Windows atime restore helper, in-process CUDA/token helpers, and the response-budget reuse-only wrapper. Tests that only exercised removed private helpers or removed converter/registries were removed or redirected to live behavior.
4. Parsed 2,379 Python files under `src/local_ai_hub`, `tools`, and `tests` for the direct-reference candidate review; there were zero parse errors and 19 zero-direct-reference candidates. Thirteen were retained because the HTTP dispatcher invokes them dynamically (configuration update, task daemons, agent memory, incidents, verification, context, learning, blackboard, cleanup, swarm dispatch/step/cancel, and repository analysis). The remaining six candidates were removed as listed above. This result is limited to that scan and its stated scope; it is not proof of whole-program reachability for every language or generated artifact.
5. Kept fail-closed checks for retired tenant/scope/receipt fields and unknown persisted schemas. These guards reject unsupported inputs; they do not implement legacy reads or migration.
6. Kept telemetry accounting for historical rows that lack input/output channel provenance. Their usage remains accounted for, while USD pricing is marked `incomplete`; the implementation does not invent channel splits or apply a blended rate.
7. Kept the gated OpenCode implementation at `tools/opencode_local.py::_run_managed_after_acceptance`. The recorded production `main` route uses `_run_managed(args)` and refuses launch until acceptance. Test callers exist, so the code was not treated as dead solely from its name.

The preceding targeted validation reported `676 passed, 8 skipped` in 280.22 seconds. The command covered HTTP ACL/authorization, task daemons, memory, host adapters, retrieval/index edges, configuration, rollback, and response-budget tests. The eight skips were platform/environment-specific (live Codex App Server, POSIX-only atomic/race cases, Windows symlink privilege, and a separate Windows Job Object cleanup test). `py_compile` passed for the modified Python modules and `git diff --check` passed at that point. These are candidate-level results from the preceding source work, not a test run of this documentation-only commit or unrelated desktop changes in the baseline commit.

Exact focused command recorded for that result:

```powershell
python -m pytest tests/test_http_user_acl.py tests/test_http_task_daemons.py tests/unit/test_http_principal_selection.py tests/test_http_admin_action_auth_t18.py tests/test_agent_memory.py tests/test_t05_memory_task_scope_guard.py tests/unit/test_agent_task_receipt_transaction.py tests/test_antigravity_setup.py tests/test_host_shadow_adapters.py tests/test_t10_fallback_callgraph_parity.py tests/test_t10_preprocessor_index_version.py tests/test_t10_retrieval_edges.py tests/test_t10_retrieval_index_gaps.py tests/test_command_run_project_fingerprints.py tests/unit/test_search_no_match_incidents.py tests/test_preprocessing_enrichment.py tests/test_project_config.py tests/unit/test_tool_agent_and_trace_context_edge_cases.py tests/test_command_rollback.py tests/test_mcp_response_budget.py tests/test_mcp_budget_wire_accounting.py tests/test_mcp_context_budget_recovery.py tests/test_response_budget.py -q
```

## Remaining candidates and required disposition

### 1. Retired-format / “offline conversion” diagnostics

A source search recorded 45 `offline conversion` text matches in 17 Python files. The references were in `tools/agent_state_migration.py`, `tools/state_migrations.py`, and runtime modules covering task models/questions/memory, async jobs, app bundles, verification, debug traces, memory, RAG storage, resilience, lifecycle, task-memory wire data, telemetry, work fencing, and work orchestration.

The recorded review classified most as fail-closed diagnostics for retired persisted data or unsupported layouts, rather than a live converter. The separate converter has since been removed. This wording and each call path still need a bounded recheck against the current tree. For every match, establish whether it means (a) an update migration that still exists and is actually reachable from the supported update chain, or (b) a rejected format for which no migration is supported. Clarify diagnostics in case (b), remove any stale promise that conversion can be run, and retain the data-preserving rejection. Do not remove guards or add a runtime conversion fallback merely to make the search empty.

### 2. Migration coverage and entry points

The exception for one-time update migrations is intentional, but the complete inventory has not been freshly proven here. Trace every migration entry point from supported installer/update commands to its implementation; confirm ordering, idempotency, version gating, backup/rollback behavior, and whether each old format has a finite source version and canonical destination. Confirm there is no user-facing standalone or runtime entry point left that performs the same conversion. Add or retain focused tests for the actual update route and rejection of unsupported versions. Any migration with no reachable update caller or no supported source format is a candidate for deletion.

### 3. Telemetry channel-provenance policy

Rows without channel counters currently contribute to usage totals but make pricing incomplete. Decide and document the canonical policy for historical rows: whether a one-time update migration can mark provenance unavailable, whether they remain permanently unpriced, and how the UI/API communicates that state. Inspect ingestion, aggregation, export, and pricing callers together. Preserve truthful totals and never synthesize per-channel usage or USD. This report does not determine that the current behavior is a bug; it records an unresolved compatibility boundary requiring product/data-policy disposition.

### 4. Dormant OpenCode acceptance path

`_run_managed_after_acceptance` is gated and has tests but is not the recorded production launch route. Determine whether it is an intentionally staged feature with a concrete acceptance caller, or obsolete implementation retained by tests. If the feature is not supported, remove its implementation and tests. If it is supported, connect it to the real acceptance route and verify the refusal path, identity/scope checks, and user-visible behavior. Do not call it dead code until dynamic/feature-gate callers are checked.

#### Static disposition (2026-12-07, master `cd1c7991`)

Source review found that `tools/opencode_local.py::main` reports
`blocked_pending_runtime_acceptance`; `--acceptance-smoke` validates its fixed
arguments and then always exits with the explicit disabled message. Normal
launch is routed to `_run_managed`, which also fails closed. The private
`_run_managed_after_acceptance` implementation has no production caller; only
tests call it. This is an intentionally staged feature, not evidence that
runtime acceptance occurred. Keep the implementation and current refusal gate;
do not connect the runner until real AppContainer, live Hub MCP, process
cleanup, model-capacity, outbound-denial and user-visible acceptance evidence
is authorized and recorded. These runtime conditions remain **NOT VERIFIED**.
No launcher or test was run for this review.

### 5. Whole-repository reachability and duplication

The prior AST/reference scan was limited to Python files in three directories and direct references. It does not settle dynamic registration, entry-point metadata, imports by string, plugin discovery, generated files, templates, scripts, frontend sources, schemas, fixtures, packaging manifests, or external host contracts. Continue from the existing inventory rather than repeating an unconstrained scan: inspect each remaining candidate with its dynamic callers, exports, tests, generated counterparts, and package inclusion. Separate truly supported current contracts from archived evidence. Remove a candidate only after its full call surface is resolved; record retained dynamic entries with their registration mechanism.

The broader original audit inventory also left these areas without fresh proof in this focused pass:

- persisted-store origins and complete migration coverage;
- every HTTP, MCP, SDK, and source-level alias or fallback;
- generated provider/profile outputs and external host capability contracts;
- import/package reachability, declared dependencies, scripts, schemas, and unused files;
- documentation references, historical fixtures, and the policy for old evaluation cases;
- generator/migration acceptance and parity across generated artifacts.

These are verification gaps, not findings that each listed surface definitely contains legacy behavior. Recheck them against the exact tree before asserting either presence or absence.

### Bounded migration-entrypoint follow-up (2026-12-06)

Source review at `86eeb627` found no `__main__`, `argparse`, or `main()` entry point in `tools/agent_state_migration.py` or `tools/state_migrations.py`. The production project-state migration callers found were the update paths in `tools/setup.py` and `tools/update_install.py`; `tools/state_migrations.py` also invokes the runtime task-scope migration from its schema migration chain. This supports retaining these as update-only paths, not a standalone offline converter. It does not prove full migration ordering, source-version coverage, backup/rollback behavior, or resolve the other retired-format diagnostics. No migration or test was run.

At source baseline `3362bce8`, `rag_storage.py::_validate_existing_database` still told users that two unsupported RAG table shapes required an explicit offline conversion, although it opened the database read-only and no converter entry point was found. The messages now identify the incompatible table and state that the original database and sidecars were preserved; rejection behavior is unchanged. No database or test was run.

Populated RAG workspaces with no repository binding also previously required an offline rebuild, even though `local_ai_rag(action="index")` accepts a caller-selected workspace. The error now preserves the fail-closed root-binding rule and tells the caller to index the repository under a new workspace; the regression assertion was updated without running it.

### 6. Historical references

`docs/audits/2026-11-24-local-ai-hub-canonical-cleanup.md` and `docs/superpowers/specs/2026-11-21-complete-modular-decomposition-design.md` include references that may describe removed code or old proposals. They are archival evidence, not current operational instructions. Keep them clearly dated and linked as history; do not rewrite their recorded findings to look current. Search maintained guides and generated templates for operational references separately, and remove stale instructions there. This report should be updated with a new dated snapshot if later evidence changes the disposition.

## Validation still outstanding

The following checks were not established by the focused cleanup results above:

- full repository test suite;
- Ruff/lint validation (`python -m ruff` was unavailable: `No module named ruff`; no dependency was installed);
- release/package build and installed-update migration exercise;
- current generated-provider/profile parity and external host runtime acceptance;
- live Codex/OpenCode end-to-end acceptance for the current baseline;
- the platform-specific skipped cases listed above.

Do not treat the focused test result as a full acceptance receipt. Use the bounded commands in `docs/TESTING.md`; run broader suites only under the repository's stated opt-in rules. Record the exact revision and commands/results when those gaps are closed.

## Completion bar for the remaining audit

The cleanup can be called complete only after the remaining candidates above are either removed with their callers/tests/docs/generated outputs updated, or explicitly retained with a current runtime caller and reason. Verify that only supported update flows perform one-time format migration; runtime paths reject unsupported retired formats safely; generated and packaged surfaces match canonical sources; and targeted plus required repository validation passes on the resulting revision. A zero-result text search alone is not sufficient evidence.
