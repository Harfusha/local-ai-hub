# Changelog

## Unreleased

- Terminate Windows plugin MCP children when their launcher exits.
- Configure the pinned CUDA Torch wheel for eligible Windows Blackwell Laya setups and report GPU device verification separately from CPU readiness.
- Keep ambiguous HTTP mutation errors non-retryable, and isolate coalesced client responses before callers can modify their nested data.
- Discard malformed timestamp records individually from persistent caches; identify unavailable or stale statistics and report current contention counters.
- Retain asynchronous cancellation and uncertain-outcome receipts, including bounded recovery identifiers, without repeating large result serialization on successful completion.
- Release event-stream subscriptions when header delivery fails, and preserve the actual HTTP status and trace-storage failure evidence in request diagnostics.
- Verify successful Projects inventory responses during native F5 acceptance, matching the desktop's current landing view and excluding initial loading or rejected requests.
- Verify all owned service processes have stopped before uninstalling their registration; report cleanup or registration failures instead of leaving running processes behind.
- Coalesce concurrent cache requests without duplicate computation or lost cancellation/error outcomes, and evict only the excess rows from small persistent caches.
- Report cache hits only for observed cache reads while retaining compute savings from shared work.
- Close asynchronous jobs safely for both thread and future dispatchers while retaining unfinished-cleanup status.
- Keep Requests and Telemetry pagination independent, avoid copying large desktop responses, and align desktop operation deadlines with their backend work.
- Preserve an unknown operation outcome when a desktop bridge response is lost, malformed, oversized or explicitly incomplete, including archive imports.
- Initialize clean installations before optional schema dependencies are installed; preserve browser bridge assets during transactional updates and allow the configured cold-start readiness window.
- Quote Windows service launcher paths correctly and recognize an already-stopped detached service without hiding a registered service-manager failure.
- Require a confirmed successful workspace-owner exit before exporting OpenCode changes; retain recovery data after cancellation or timeout.
- Preserve exact Git checkout identity across ambiguous tags, unborn branches, detached HEAD and linked worktrees.
- Return the intended MCP and task-contract validation errors without secondary exceptions, isolate feature-catalog tests, and preserve benchmark fixture bytes on Windows checkouts.
- Refresh the API coverage artifact and reviewed preprocessing inventory disposition to match the current interfaces.
- Complete learning candidate progression through HTTP and MCP with separately configured Ed25519 reviewers and approvals bound to the current candidate, installation and validity window.
- Reject candidates created in a promoted state and prevent stale learning transitions or SLO updates from overwriting concurrent changes.
- Use exact declared model capabilities for automatic resident and fallback substitutions, preserve explicit model/heavy choices, and invalidate cached results from the previous substitution contract.
- Share one request deadline across repository solving, model queues, cache waits and fallback attempts; preserve collected evidence and unresolved execution state in incomplete responses.
- Keep installed MCP action metadata and Laya guidance aligned with effective features, and identify unknown model capabilities explicitly in generated instructions.
- Make source installation and repair restore the previous code, configuration and Python environment when core dependency or migration activation fails. Preserve incomplete transactions and block overlapping retries until recovery is resolved. Allow repair without a registered system service when all managed processes are confirmed stopped.
- Rebuild the managed Python environment when its Python major/minor changes or its metadata/interpreter is incomplete, retaining the old environment for rollback and preserving Hub state and models.
- Run state migrations with the newly installed managed dependencies so clean external Python installations do not require Hub packages such as `jsonschema` globally.
- Migrate project-projection ownership during automatic updates as well as source setup, restoring its verified backup on failure even when the numbered state schema is already current.
- Include shipped browser capture assets and local recovery guides in the managed install/update transaction.
- Preview configuration migrations without rewriting the running installation, publish base and runtime settings together, validate installation/data paths before changes, and retain Automatic hardware selection and configured download permissions during repair.
- Expose configuration, component choices, headless/desktop and selected-model options consistently in both bootstrap scripts, preserve quoted paths, and find a Python interpreter with working environment/bootstrap modules.
- Give the Windows setup wizard durable full logs with export during setup, clear repair results, version-aware service readiness, an independent Laya choice, and a fresh review before retrying. Distinguish failed selected components from ordinary client activation steps.
- Allow update activation and recovery enough time for the configured service startup grace.
- Preserve same-size OpenCode workspace edits when exporting a patch, and verify Git checkout identity without confusing an unborn branch with a tag named `HEAD`.
- Keep every view in the current desktop section discoverable in a searchable sidebar, and add direct monitoring shortcuts and reported health warnings to Home.
- Browse registered projects directly from all-project Home without extra reads, with exact project and trace links, observed workload, missing-folder indicators, and explicit disabled or stale states.
- Read running-job counts from the scheduler's actual total across Home, observability, model overview and workload summaries; bounded result lists remain separate from totals.
- Restore native embedding/reranker and adaptive optimization dashboards, with explicit loading, degraded-source and measurement states.
- Add searchable installed/loaded model cards with actual residency metrics, direct benchmarks and contextual Ollama management.
- Preserve both model-route comparison results when one request fails or has an unknown outcome, and display their outputs, timing and cache state together.
- Keep full active-request identifiers for exact trace navigation, and make live output following work with long captured responses.
- Display matched Hub on/off evaluation evidence and Laya collection counters, and show observed project indexing state before export.
- Read retained trace output, thinking, input and event payloads directly in the trace workspace, with bounded earlier/newer pages and an explicit return to the latest output.
- Present hardware measurements, evaluation cases, prompt expansion and drift evidence as dedicated results, preserving partial failures and unknown outcomes.
- Keep archive actions visible above indexing details and show exact transfer receipts, including incomplete imports, recovery state and protected diagnostic passwords.
- Group diagnostic failures, warnings, disabled components and unreported checks into readable cards with direct inspection links.
- Make desktop views searchable by name and purpose, clarify the project picker and indexing status, and simplify the Home and workspace controls.
- Show one update workflow with the current release and restart details. Keep archive actions disabled until their required inputs are selected.
- Preserve project identity during Git lookup failures.
- Reuse a single source snapshot when rebuilding the task list.
- Keep plan review visible while scrolling and preserve task context when verification is loading or fails.

## 8.2.1 — 2026-11-26

- [Changes in v8.2.1](https://github.com/Harfusha/local-ai-hub/releases/tag/v8.2.1)
- Complete stabilization, verification, and end-to-end audit remediation (LAH-001–LAH-048, A01–A21, NEW-001–NEW-003).
- Unified resource arbiter for VRAM, scheduler, background GPU, and prompt cache with a 12 GB VRAM cap.
- Intelligent context planner and token economy with deterministic tool-first symbol routing.
- Incremental AST dependency preprocessing with PHP/CakePHP, Python, TypeScript, and JavaScript support.
- Fully offline-first Model Registry and calibrated Laya decision cycle (7 decision actions).
- Expanded strict typing to 24 core modules and pinned TypeScript 5.7.2 dashboard.
- Zero-drift API surface with 677 operations and proactive host lifecycle hooks.
- Regenerate shared repository skill deterministically and reconcile provider bundles during installation.
- Fix circuit breaker fallback in background preprocessing cards.

## 8.1.0 — 2026-11-24

- [Changes in v8.1.0](https://github.com/Harfusha/local-ai-hub/releases/tag/v8.1.0)
- Multi-tier fine-tuned preprocessing and speculative draft cascade (`qwen2.5-coder-prep-v3:0.5b`, `qwen2.5-coder-prep-v3:1.5b`, `qwen2.5-coder-prep-v4:3b`).
- Clean separation of fine-tuned preprocessing models and general coding models.
- Profile-specific cascades: 2-tier (0.5B draft -> 1.5B main) on CPU/integrated profiles, 3-tier on dedicated GPU profiles.
- Optimized reasoning defaults for constrained hardware profiles.

## 8.0.0 — 2026-11-24

- [Changes in v8.0.0](https://github.com/Harfusha/local-ai-hub/releases/tag/v8.0.0)

## 7.0.0 — 2026-11-23

- [Changes in v7.0.0](https://github.com/Harfusha/local-ai-hub/releases/tag/v7.0.0)

## 6.1.0 — 2026-11-15

- Restore canonical content for the pinned Superpowers archive and align release metadata with the v6.1 source tag.

## 6.0.0 — 2026-11-07

- Major version bump to 6.0.0: Versioned runtime state checks; persistent state is preserved.
- State version mismatch now fails closed without deleting or migrating files. Complete the separate backed-up offline conversion before startup.
- Removal of deprecated backwards-compatibility shims and legacy tenant conversion handlers.
- `state_lifecycle.py` initializes the version marker only for empty state and rejects incompatible existing state.

## 5.1.4 — 2026-11-07

- Preserve plan identity fields (plan_id, file_revision, rel_path, plan_task_id) during tight budget compaction.
- Ensure mcp wire error responses retain plan identity attributes on budget rejection.
- Resolve undefined global route in services.py and propagate resident execution roles.
- Enforce task create idempotency conflict handling with TaskIdempotencyConflictError and HTTP 409.
- Prefilter complete Git path inventory before globbing in repo_tools find_files.
- Reconcile operation contracts for work order actions (wait, continue).
- Synchronize default configuration and prompt policies across agent environments.

## 5.1.3 — 2026-10-30

- Align local_ai_coord task checkpoint test fixtures with canonical contract and reject legacy flat arguments.
- Harden probe health checks and avoid status degradation on non-core diagnostic probe timeouts.
- Improve Windows listener PID detection and service restart sequencing during installation.
- Sanitize evaluation fixtures and reconcile release validation constraints.

## 5.1.2 — 2026-10-30

- Fix Windows read-only SQLite URI handling for drive-letter paths.
- Prevent concurrent Windows initialization of empty cache and code-index lock files from racing before the first lock.
- Resolve Windows SQLite EXPLAIN URIs safely within the repository root and stabilize Windows CI path and Python 3.11 test behavior.
- Decode dashboard Node harness output as UTF-8 on Windows and keep cross-volume tests portable.
- Clamp autostart process timeout to the caller's exact startup budget.
- Keep GitHub failure annotations printable on legacy Windows console encodings.

## 5.1.1 — 2026-10-30

- Discard vision backend output when cancellation arrives after a non-interruptible inference call.
- Serialize MCP HTTP cancellation notifications with compact JSON separators for strict clients.

## 5.1.0 — 2026-10-26

- Follow-up candidate fix: treat upstream Caveman compression output that is not smaller than the input as no useful reduction, and cover that response with a regression test.

- Delivered comprehensive performance optimizations across the entire runtime pipeline (T0–T12).
- Added opt-in native Cython SimHash acceleration through the `[native]` extra with 100% bitwise parity; the default and production wheel remain pure Python.
- Resolved cross-platform command process tree cleanup on POSIX/Linux systems by verifying process group vacancy before confirming termination.
- Added a native benchmark runner emitting perf_candidate.v1 records. The historical JSON-budget tail result used a synthetic baseline and is not acceptance evidence.
- Added authentic 117-query bilingual relevance quality evaluation corpus across all 8 required categories.
- Added bounded thread-safe path resolution cache, cutting Windows realpath syscalls by 94.6%.
- Integrated SQLite embedding cache batching with get_many/set_many across L1 RAM and persistent L2 disk cache.
- Replaced unconstrained lexical fallback with streaming cursor into bounded top-k heap.
- Propagated deadlines and cancellation events into RAG chunk batch scanning and model rerankers.
- Added explicitly configured, task-owned browser and desktop automation behind the MCP surface.
- Fixed dashboard plan creation to emit IDs accepted by the repository plan schema; plan calls now ignore the MCP host's injected active-task acceptance metadata.
- Packaged the repository plan schema with the application and added installed-wheel validation of planner support.
- Fixed dashboard task edits to send canonical coordination fields and select a newly created plan on its board.
- Repaired clean development installs and Python 3.11/3.12/3.13/3.14 compatibility while retaining Windows junction/process identity checks.
- Aligned advisory review generation with JSON consistency contracts and reported deterministic diff counts.
- Redacted credentials idempotently in decision memory and hardened telemetry and SQLite accounting boundaries.
- Hardened FastMCP schema generation and aligned ergonomics parameter contracts across all 7 canonical MCP tools.
- Confined configurable project workspace and plan-intent paths to their repository roots, rejecting traversal and external targets.
- Rejected symlinks and Windows reparse points during repository inventory before scanning or collecting files.

## 5.0.0 — 2026-10-19

- Aligned HTTP, MCP, telemetry, derived state, caches and dashboard rendering on the single-owner runtime contract.
- Added bounded agent event waiting, generic semaphores and project board coordination.
- Updated the managed runtime and generated agent policies for the 5.0.0 release.

## 4.0.0 — 2026-09-21

- Unified task context joins Agent OS state, repository evidence, revisions, freshness and bounded deltas.
- Deterministic quality gates keep local-model output advisory and reject irrelevant, queued, malformed or unverified claims.
- Added shell-safe command transport, review queue SLA, root-family budgets, context reuse and receipt-gated completion.
- Added the 3.0 → 4.0 migration contract and rollback checklist.

## 3.0.0 — 2026-09-08

- One application release contract: Local AI Hub 3.0.0.
- One unversioned internal HTTP namespace under `/api/`; no parallel endpoint aliases.
- Package-native seven-tool MCP server is the only MCP entrypoint.
- Derived Agent OS and telemetry databases use one current schema; non-matching derived state is rebuilt rather than transformed.
- Embedding and reranker caches use one device-qualified key identity and one namespace each.
- End-to-end token accounting uses signed `net_cloud_token_delta_est` as the canonical cloud-efficiency metric, with protocol cost, schema exposure and local-compute reuse reported separately.
- Dashboard HTML owns static labels and layout; JavaScript populates runtime values and state only.
- Historical planning/specification artifacts are not part of the release tree.
