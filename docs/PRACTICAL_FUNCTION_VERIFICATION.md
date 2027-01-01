<!-- historical-document -->

# Practical Local AI Hub verification

## Focused verification after P1 synchronization

- At `59ee9d218`, a content recheck requested during the final diagnostics
  checkpoint survived closing and reopening the preprocessor and RAG store.
  The scheduler completed the new inventory and lexical search found only
  the new source. Reproduce both restart cases with
  `python -m pytest -n 0 tests/unit/test_preprocess_hash_repair_restart.py`.
  The tests use temporary SQLite databases, simulated CPU admission and
  disabled model synthesis. They leave the installed service untouched.

- At `ed051d095`, the file-card writer rejected results from a replaced
  project, a new inventory request or a file awaiting a new digest.
  The two SQLite suites `tests/unit/test_deterministic_card_late_store.py`
  and `tests/unit/test_enriched_card_late_store.py` passed 12 and 3 cases
  respectively. Rejected results left no card link or training capture.
  The 12 deterministic cases used committed versions of unrelated modules
  with local edits. The three claim cases ran in the shared checkout.
- On Windows, the compact prompt fixture hashed LF input but wrote CRLF.
  With exact byte writes, all five cases in
  `python -m pytest -n 0 tests/test_preprocess_compact_context_reads.py`
  passed. The mock generator checks prompt inputs and database claims.
  Installed preprocessing and model quality still require separate evidence.

- In a disposable project, two edits to one file left its inventory stale
  with a second file still pending. The scheduler modules from `389de3a7c`
  kept the project in RAG. With `ea6c1a1e5`, the CPU selector returned it
  to hashing. Closing the preprocessor and opening new preprocessor and RAG
  objects on the same state preserved the outstanding inventory request.
  The project reached completion, both current files were searchable and
  neither obsolete version appeared in lexical results. This exercises
  local SQLite persistence with simulated CPU admission and no inference.
  It does not test an installed service restart or vector retrieval.

- The preprocessing RAG contract, single-lookup and resume fixtures exercise
  registration timestamps, source SHA-256 receipts, explicit legacy search
  roots and transactional publication. All 35 tests passed against the
  pre-repair scheduler and RAG modules. The noncanonical hash case still
  rejects publication. This check uses isolated data and no model inference.

- Voice/vision contract suites: 216 passed, 1 skipped because the synthetic symlink was unavailable. Corrected managed-vision test fixture to supply its model-directory resolver. No live multimodal inference was performed.

- Seven business-logic graph language analyzer suites passed 69 tests. These are isolated fixtures, not a complete live repository index.

- Codegraph package policy, architecture graph, compaction cursor and declared knowledge graph: 16 passed. Documentation validation and Git diff whitespace checks passed. Artifact skip is consistent with a POSIX-only ctime test on Windows.

- Artifact paging, identity, retention and bounded reads: 84 passed, 1 skipped across eight isolated suites. A Hub search timed out; exact source slices remained available.

- Endpoint statistics integration: 4 passed in an isolated test run.

- Native UI inspection could not start: the Computer Use Node kernel failed to write its assets with Windows error 3, including after a kernel reset. No UI interaction occurred. Desktop process identity was verified separately; visible graph behavior remains unverified.

- Async delivery, cancellation, recovery, budgets and admission: 298 passed across 13 isolated suites. Production job recovery was not exercised.

- Automation and incident/negative-knowledge contracts: 87 passed, including isolated MCP/HTTP fixtures. Live automation was not executed.

- Security audit truthfulness and redaction suite: 19 passed. This is isolated source-level evidence.

- Agent OS explicit task fencing, state reliability and completion waiver: 59 passed using process-local Git test identity. User Git identity was not changed or verified.

- Model capability, benchmark, identity, admission, generation and native transport contracts: 541 passed in serial isolated tests. Real model inference and performance remain unverified.

- Isolated real RAG index and lexical search over two temporary roots verified UTF-16LE/UTF-32BE Unicode retrieval and cross-root isolation. Embedding was stubbed; no production index or model inference was used. Related encoding and workspace suites passed 26 tests.
- Live paginated preprocessing inventory returned 75 unique registrations over 10 pages with a consistent revision. A missing page summary now returns a structured error; 2 regression tests passed.

- HTTP route registry and preprocessing pause lifecycle: 511 passed, one unknown-marker warning. Documentation check: 144 maintained Markdown files, zero errors. Preserve-current-state install contracts: 20 passed without installing.

- Installed project inventory: 74 registrations, 6 unavailable roots at observation. Missing roots do not establish deleted worktrees. Three historical configuration errors lacked a code. Fixed safe `ProjectConfigError.code` projection; 18/18 focused tests passed.
- Integrated RAG, Nomic, resident projection and Windows watcher checks passed 17/17 and 17/17 respectively. Resident inventory was observed partial; direct Ollama and later Hub probes reported online. Historical transient cause remains unknown.

- HTTP registry 509 passed. Scheduler admission and fencing 111 passed. Browser privacy 34 passed using synthetic transport. Diagnostics 77 passed, 1 skipped. Laya provenance 6 passed.
- RAG Unicode tokenization dropped Czech words. Preserve Unicode tokens alongside identifier splits. Audit regression and HTTP lifecycle checks rerun successfully after source and fixture corrections.
- Nomic guarded transport and HTTP lifecycle fixtures corrected. Real model inference and installed deployment remain unverified.
- Windows watchdog startup race reproduced with a delayed first read. Existing IOCP arm notification works in isolation. Scheduler integration remains open.
- Mistral95 exact pack absent from the observed catalog. No GPU inference, installation or restart performed.

### Current regression and runtime evidence

- Direct installed loopback reads: `/health` HTTP 200, Hub online, version 8.2.1, installed version 8.2.1; `/ready` HTTP 200, `ready=true`, `reason=ready`, `retryable=false`. Both responses omit install identity/source hash, so source checkout parity remains unknown.

- A focused RAG/work-adapter suite passed 16/16 in 4.04 seconds serially. It verifies the adapter contract with a fake backend. Installed retrieval behavior and semantic quality remain unverified.
- A fresh hybrid repository search for RAG tests timed out after 30 seconds and returned degraded, incomplete coverage. No retry was made.
- Preprocessing status-read handling was independently checked with an injected SQLite interrupt. It retained registration and returned unknown status/counts. The focused regression suite passed 2/2; installed UI behavior remains unverified.

- Round 1 regression suite passed 8/8. Updated the worker error test to assert the sanitized error category and absence of private stderr, matching production behavior.
- Round 2 regression suite passed 21/21. Updated the async burst fixture to enable its reasoning capability explicitly. Combined Round 1 and 2 run passed 29/29 in 54.85 seconds.
- Desktop scheduler source and Rust regression assertions confirm Client status is read-only and unknown operations remain mutating. Rust execution is still unverified.
- Recovery review found the readiness gate intentionally fails closed. Historical journal unavailability does not establish corruption. Current loopback `/ready` returned HTTP 200, `ready=true`, `reason=ready`; runtime install identity and source hash were absent, so checkout parity is unknown.
- `tests/test_recovery_journal_contract.py` and `tests/test_http_readonly_recovery.py` passed 44/44 serially in 41.39 seconds. They cover fail-closed recovery journal behavior and read-only recovery HTTP paths using isolated state.
- Documentation check passed for 143 maintained Markdown files; scoped `git diff --check` passed.
- Installed desktop Models / Laya showed a response received, stale telemetry, unavailable/unloaded server metrics and verification not completed. Refresh did not establish current model placement or inference quality.
- Read-only Windows Cargo admission probe reported zero admitted jobs, foreign Cargo/rustc and Unity present, with approximately 4.7–5.2 GiB physical memory available. No Cargo launched. Rust desktop regression remains unverified until admission permits it.

**Status: partial; overall feature audit remains open.** This report records
observed behavior and limits. It does not claim release acceptance or complete
coverage.

### Additional lifecycle and desktop checks

- Isolated HTTP unregister/restart acceptance passed 1/1. Isolated RAG golden retrieval and HTTP freshness passed 4/4. Cross-surface preprocessing registration, pause, resume, refresh and cancel passed 1/1. These use fixtures and do not establish installed-service behavior.
- Preprocessing lifecycle cleanup, watchdog daemon and watchdog recovery tests passed 7/7 in 18.13 seconds with serial pytest and temporary directories. Live daemon operation remains unverified.
- Installed desktop Work / Plan board displayed 14 projects checked on the page, 74 registered projects and 32 plans on the page. No plan was modified.
- Settings / Client integrations enabled controls after selecting this repository. A Client status click yielded no observable result. No installation or configuration change was made; client status remains unverified.

### Further focused checks and corrections

- Client status was incorrectly classified as a mutation by the desktop operation scheduler. The source now classifies that named operation as a read, with a Rust regression test for mutation and unknown operations. The Rust test has not run while other Cargo work is active.
- SQLite interrupt propagation now avoids retrying the same expensive preprocessing count. The focused regression passed. Exact file counts still require scanning file references, and the installed Projects view has not been validated with this source fix.
- Scheduler fairness and shutdown fixtures passed after updating an outdated test to require explicit recovery of an uncertain GPU fence. The focused rerun passed 29 tests. GPU capacity and release fixtures passed 39 tests without touching live reservations.
- Settings persistence and operator contract tests passed 172/172. A new cross-root TOML roundtrip test passed 1/1; four invalid values were rejected in the isolated check. No live settings changed.
- GGUF distribution now rejects missing or invalid SHA-256 pins before I/O. Nine isolated download tests passed. Interrupted download resumption is not supported by this module; no actual download was started.
- NemoChonk 95B is associated with the historical Magnitude runtime in the existing inventory. It is not established as Mistral95B or compatible with managed llama.cpp b13584. The Kokoro CPU benchmark is historical evidence; listening quality and an integrated TTS implementation remain unverified.

### Follow-up acceptance

- Project bundle roundtrip, simulated interrupted-import recovery and Git ownership checks passed 9 tests. No live project was imported.
- Benchmark persistence, partial comparisons and unknown-result handling passed 51 CPU mock tests. Physical model metrics remain unverified.
- SSE replay now preserves prefixed stream cursors. The original lifecycle cohort passed 44 tests and the focused cursor regression cohort passed 5 after the fix.
- A timed-out preprocessing status read can now return authorized registration rows with explicitly unknown status and counts. Registration revision checks remain in place. Three focused tests passed. The installed Projects view still needs validation with this source.
- A combined serial rerun of preprocessing interrupt, settings roundtrip, distribution and scheduler shutdown tests passed 14/14.

- N08 resident-model priority, measured switch cost and waiting bonus passed 3/3 isolated CPU tests. Real model-switch latency was not measured.

### Current live inventory and follow-up

- Live Hub 8.2.1 status request `req_1ed88ca33799` returned online with nominal VRAM pressure and a degraded preprocessing dependency. Advertised capabilities do not prove model residency.
- Live RAG inventory returned 48 workspaces on `req_19e200ad6383`. Offset 47 returned one final workspace and no continuation on `req_f9a9abb3a6dc`. This checks inventory pagination, not semantic retrieval quality.
- A loopback HTTP/MCP and desktop projection fixture preserved unknown preprocessing status after timeout. Four focused tests passed.
- Search snapshot MCP projection now preserves the revision and continuation fields. Six focused tests passed on the then-current shared checkout. The checkout continued changing during review.
- Historical desktop failures in knowledge, projects, home, graph and global tasks have corresponding source or test changes in the current worktree. Source review alone does not establish a passing current Rust suite. Foreign Cargo tests prevented a coordinated build at the time of review.

### Expanded MCP regression

- A serial run of five MCP compaction, search provenance and pagination suites initially failed two tests. One mock did not accept the current keyword arguments. The simulated POSIX startup test attempted to import `fcntl` on Windows. The mock was corrected and the POSIX-only case is now skipped on Windows.
- The combined rerun completed with 61 passed and 1 skipped in 33.92 seconds. The native Windows autostart fixture passed. The skipped POSIX branch still needs a POSIX host.
- Desktop source review found existing changes addressing the historical knowledge, project progress, graph and home failures. A test assertion was added to detect automatic queries after opening Knowledge. Current Rust execution remains pending while another project owns the Cargo slot.
- Documentation validation checked 143 Markdown files with zero errors.

### Round 3 focused acceptance

- Installer ownership and configuration roundtrip passed 3 tests. MCP retry measurement, persistence and HTTP idempotency passed 6 tests.
- Resident priority and scheduler fairness passed 20 CPU tests. Plan atomicity, concurrent edits and migration passed 4. Inventory failure passed 4, evaluation and automation passed 5, memory endpoints and lease waits passed 11, and candidates passed 3.
- RAG and score fallback passed 26 tests on a combined serial rerun. The first run had an intermittent subprocess ResourceWarning, whose origin remains unproven. Embeddings and selectors were simulated.
- Context delivery and knowledge initially returned 19 passed and 1 failed. The reviewed-tooling authority test found project material ranked first. After the prior lease expired, the source was changed so reviewed status precedes tooling within the freshness tier, including the final sort. Eight focused knowledge and ranking tests then passed.

- The complete current `test_audit_round3_*.py` cohort passed 88/88 in a serial CPU-only run after the ranking correction and a TaskPage test-double correction. This is fixture evidence.
- The full MCP task-memory wire run initially returned 40 passed and 2 failed in 297 seconds. The test incorrectly expected delta reuse across task creation and retrieval. It now checks an identical repeated retrieval. Three focused delta tests passed, followed by a full serial rerun of 42/42 in 260.73 seconds.

- Desktop model lifecycle and client delivery passed 20 isolated tests. Release staging and platform SBOM passed 6. These exercise synthetic clients and staging fixtures without actual installation or model loading.

Reproduction commands on Windows use an empty `PYTEST_ADDOPTS` and
`PYTHONDONTWRITEBYTECODE=1`. The Round 3 run also disabled GPU visibility
and automatic pytest plugins, loading only xdist for its serial option.

```powershell
$env:PYTEST_ADDOPTS = ""
$env:PYTHONDONTWRITEBYTECODE = "1"
$env:PYTEST_DISABLE_PLUGIN_AUTOLOAD = "1"
$env:CUDA_VISIBLE_DEVICES = "-1"
$files = @(Get-ChildItem tests -File -Filter "test_audit_round3_*.py" | Select-Object -ExpandProperty FullName)
.venv\Scripts\python.exe -B -m pytest -p xdist.plugin -n 0 -p no:cacheprovider -q --tb=short @files
.venv\Scripts\python.exe -B -m pytest -p xdist.plugin -n 0 -p no:cacheprovider -q tests/test_mcp_task_memory_adoption_wire.py --tb=short
```

### Rounds 4–6 and current model inventory

- Isolated serial CPU regression runs passed Round 4 18/18, Round 5 16/16 and Round 6 20/20. Active preprocessing HTTP acceptance passed 1/1. CLI recovery and Codex Stop fixtures passed 5/5. Generation integrity and auxiliary duration passed 8/8.
- Magnitude benchmark identity, payload, scheduler, preverification and deadline fixtures passed 13/13. The follow-up runtime and ownership run passed 91/91 plus both test-owned process cases. Seven remaining candidate, policy and scheduler files passed 89/89. After the native launch and cleanup fixes, a combined serial run of all 22 `test_magnitude_*.py` files passed 199/199 in 33.24 seconds without model inference.
- Live Ollama catalog listed 14 models, no Mistral or 95B name matches, and no resident models. A bounded metadata check found the 29,718,532,096-byte NemoChonk GGUF and the Magnitude executable. The active configuration did not enable a matching route. NemoChonk identity does not establish Mistral95B identity. No weights were loaded or rehashed.
- The GPU snapshot reported 14,124 MiB free of 16,303 MiB. Available system RAM fell to approximately 295 MiB during review. Neither telemetry nor offline planning proves a safe benchmark window or actual model placement.

### Magnitude runtime follow-up

- Ten runtime, provider, ownership, transport and provenance fixture files passed 91 tests with two real-process cases deselected. Both deselected cases then passed separately using test-owned processes and a loopback listener. No existing service or model was stopped or loaded.
- The installed `magnitude-inference.exe --help`, `serve --help` and `--version` exited 0. Version reports 0.1.0. The native `doctor` command also exited 0 with `inference engine loaded successfully`, without a model argument. This does not establish model residency or GPU inference. The native CLI advertises the managed launch flags and the environment-backed auth token. This does not verify its OpenAPI responses or model inference.
- The canonical filename and GGUF architecture identify NemoChonk. A historical development note labels the pack Mistral5 Nano, so upstream identity remains unresolved without stronger provenance. Do not equate the names from the historical label alone.

### Additional isolated checks

- Timeline cursor and Linux cgroup headroom fixtures passed 14/14. Linux runtime behavior was not tested on this Windows host.
- Doctor error and success route fixtures passed 2/2. Laya candidate inventory, input immutability and split publication passed 10/10 with a mocked runtime. No live Laya calls were made.

To reproduce the combined Magnitude fixture run in PowerShell, use:

```powershell
$env:PYTEST_ADDOPTS = ""
$env:PYTHONDONTWRITEBYTECODE = "1"
$env:PYTEST_DISABLE_PLUGIN_AUTOLOAD = "1"
$env:CUDA_VISIBLE_DEVICES = "-1"
$env:HF_HUB_OFFLINE = "1"
$files = @(Get-ChildItem tests -File -Filter "test_magnitude_*.py" | Select-Object -ExpandProperty FullName)
.venv\Scripts\python.exe -B -m pytest -p xdist.plugin -n 0 -p no:cacheprovider -q --tb=short @files
```

### Isolated native startup attempt

- A temporary native `serve` instance initially exited 1 before listening. Captured stderr on the diagnostic retry showed that the native CLI reads `--local-models-config` as a file path. Passing inline JSON, as the managed launcher did, produced Windows error 123.
- Passing a temporary UTF-8 JSON file instead started the native service. Authenticated `/health`, `/openapi.json`, `/v1/models` and `/api/v1/local-models/configuration` all returned HTTP 200. The OpenAPI document included the managed paths. Closing the test-owned stdin ended the process with code 91. No model was loaded or existing service changed. The native OpenAPI also matched the managed request and response references for instance creation, load planning and properties. The empty local inventory returned `reconciliationComplete=true`. These standalone checks do not prove scheduler admission or actual inference. The managed launcher now writes the required private JSON file and retains it until its owned process tree is reaped. Cleanup regressions cover pipe-close errors and retrying failed file removal.

A reusable opt-in native acceptance test now lives in
`tests/acceptance/test_magnitude_native_metadata.py`. It passed 1/1 against
the installed executable with an empty isolated model store. It checks the
owned listener, health identity, inventory, and exact OpenAPI references.
Set `MAGNITUDE_NATIVE_METADATA_SMOKE=1`,
`MAGNITUDE_NATIVE_EXECUTABLE` and `MAGNITUDE_NATIVE_INSTALLATION` to run it.
The test does not load a model or allocate a scheduler grant.

- Additional isolated MCP project paging and RAG projection checks passed 3/3. Browser capture failure privacy passed 2/2 with mocked transport and artifact storage. No live browser or model was used.

## Snapshot

- Desktop full unit suite (2026-12-28): `cargo test --locked --manifest-path desktop/Cargo.toml --bin local-ai-hub-desktop` compiled, then reported 1,585 passed, 9 failed, 19 ignored in 117.23s. Failures: `architecture::tests::populated_graph_keyboard_filter_receives_text`; `global_tasks::tests::declaration_catalog_opens_exact_project_knowledge_without_automatic_query`; `views::business_logic_graph::tests::long_graph_node_titles_are_elided_within_the_node` (unapplied `TexturesDelta` panic); `views::home::tests::overview_live_charts_choose_readable_measured_columns_at_compact_widths`; four `views::knowledge` tests (compact browse clipping, availability reason visibility, cited draft visibility, exact declaration selection); `views::projects::project_context_tests::nonselected_project_progress_is_visible_without_opening_preprocessing_details`. These are current dirty-tree results; concurrent worktree changes mean candidate stability is unproven. Follow-up reran the architecture accessibility failure and found its test incorrectly checked `node.label()` instead of the valid `labelled_by` relation; corrected test now passes 1/1. Later focused checks: the AccessKit relation test passes 1/1 after checking `labelled_by`; `knowledge_browse_availability_reason_is_accessible_without_duplicate_noise` passed 1/1 on an intermediate layout revision. `browse_keeps_search_and_first_statement_visible_in_the_compact_window` passed 1/1 once after compact spacing changes, then a later selector refactor failed on missing rendered `Search`; the current width correction has no test result yet. Its Cargo run exited before test execution: `rustc-budget: resource hold exceeded 15 minutes (RAM, commit, or target disk below safe floor)` (exit 75). Current layout changes therefore remain unverified. Other full-suite failures remain untriaged.
- Desktop compile follow-up (2026-12-28): targeted `cargo test --locked --manifest-path desktop/Cargo.toml --bin local-ai-hub-desktop coverage_requires_valid_denominator` passed (1 passed, 1,612 filtered; 56.44s). This followed a compile failure from resident-vision completion code referencing nonexistent `RunningOperation.payload` and out-of-scope `ctx`. The code now derives the operation from its existing key and keeps inventory invalidation; direct refresh call was removed. Compilation still emits 8 warnings. This validates compilation and one denominator unit only; no installed desktop, resident-vision mutation, or live UI refresh was exercised.
- Resident-vision preparation contracts (2026-12-28): `.venv\Scripts\python.exe -B -m pytest -q tests/test_resident_vision_prepare.py` passed (10 passed; 7.66s). The fixture uses synthetic runtime and scheduler dependencies; it does not load a model, verify live backend residency, submit an actual vision request, or measure GPU/RAM behavior.
- HTTP doctor and release guard regressions (2026-12-28): `.venv\Scripts\python.exe -B -m pytest -q tests/test_doctor_route_error_response.py tests/test_doctor_route_success_dispatch.py tests/test_release_assets_root_policy.py tests/test_release_setup_copy_failure_rollback.py tests/test_retired_model_http_route.py` passed (5 passed; 14.92s). Tests use loopback HTTP, temporary directories and synthetic dependencies; no actual release installation or resident model was exercised.
- Documentation validation (2026-12-28): `.venv\Scripts\python.exe -B tools/check_docs.py` passed; 142 maintained Markdown files, 0 errors.
- Preprocessing watchdog regression contracts (2026-12-28): `.venv\Scripts\python.exe -B -m pytest -q tests/test_preprocess_watchdog_daemon.py` passed (3 passed; 5.01s). Tests inject a fake observer; actual OS filesystem notifications and long-running daemon lifecycle remain unverified.
- Candidate checker Laya coverage regression (2026-12-28): initial `.venv\Scripts\python.exe -B -m pytest -q tests/test_candidate_check.py` found 2 failures because `CHECKS['laya']` omitted three expected regression files. Added `test_laya_label_event_binding.py`, `test_laya_snapshot_all_split_integrity.py` and `test_laya_evaluation_policy.py`; combined rerun of candidate checker plus those files passed (48 passed; 6.14s). This proves selector coverage and those tests only; full candidate acceptance did not run.
- Search/config candidate check (2026-12-28): `candidate_check --check search_provenance --check project_configuration` ran 28 and 59 tests; both groups passed (0 skip/fail/error; 13.266s and 77.363s). Overall checker returned `success=false`: candidate SHA changed from `2f6aca0a1e6fcb28e647d7a5a9296ab51bdf6ff80e6d2d1e0881e293bc134958` to `89509e9f6e8eaf09e5445a65f709383dd5376a716472bc48b0badeb1a59b282f` while `tests/test_rag_atomic_rescan.py` changed under another owner's active lease. Per-group tests passed; candidate acceptance remains unverified.
- Existing Laya decision-construction selectors (2026-12-28): the two exact `tests/test_laya_decisions.py` selectors now included in `CHECKS['laya']` passed separately (2 passed; 3.75s).
- Frozen-scope Laya candidate check (2026-12-28): `.venv\Scripts\python.exe -B -m tools.candidate_check --check laya` passed (26 passed, 0 skipped/failed/errors; 6.028s), candidate SHA-256 `9a61b3ded8e3b2c047845b3fcebdf8616ba8b19588abb710af0fa77ee723f948` unchanged before/after, 0 changed paths. Evidence scope is local focused checks; no receipt or release/install acceptance was produced.
- Live Windows filesystem event mapping (2026-12-28): with `watchdog.observers.Observer` on a temporary root, one file write emitted `source.txt / modified`; rename emitted `source.txt / deleted` and `renamed.txt / created`; unlink emitted `renamed.txt / deleted`. Five separate single writes immediately after `start()` were captured 5/5. This did not exercise the Hub preprocessing callback.
- Live Windows burst debounce and start window (2026-12-28): after observer settled 0.75s, 20 writes produced 15 received events, 14 debounced, and 1 callback. Two rapid bursts that created the watched file immediately or 250ms after `start()` produced 0 received events. Startup readiness is uncertain; a race is plausible but unconfirmed. Create/delete/rename mapping and settled burst debounce passed in these smokes.
- Live Hub readiness (2026-12-28, request `local_ai_status`): version 8.2.1, Hub and Ollama online, hardware profile `high`; `active_model=null`, GPU admission `outcome_unknown`, VRAM pressure `nominal`. No inference was started because model activity and GPU admission were unconfirmed; advertised capability availability does not prove model residency or inference success.
- Local model inventory (2026-12-28): read-only `ollama list` showed no Mistral/Magnitude tag. Directory-only scan found no matching names at roots under `C:\AI\models\local-ai-hub` or `C:\AI\models\huggingface`, or through depth 4 there. This does not cover every hashed or deeper asset path or prove the configured llama.cpp runtime path; no model was pulled or loaded.
- Current checkout: `master`. Latest Hub status request `req_1ac680e9376d` reports 89 modified paths, 7 untracked, 0 staged and no conflicts. Shared worktree remains dynamic; this is not a clean release candidate.
- The behavioral gate exited 1 because candidate content changed while it ran: the candidate hash moved from `726e93dd85610847cd3fda071f99e74d4299640216bc50587bfee4500902a2ac` to `fc15a92605763644c7d1e471bf71affc219902f53a913503c50190221a38bdf2`. Reported changed paths were `.local-ai-hub/plans/plan_e2840d6c5f47.plan.json`, `src/local_ai_hub/preprocess_inventory.py` and `tests/test_preprocess_watcher_recovery.py`. Selector outcomes from that moving candidate are not stable acceptance evidence.
- Historical checks below retain their own recorded revisions and times. The
  original 2026-12-21 snapshot was HEAD `8649e5b7` with 1,058 modified and 433
  untracked paths; do not treat those results as current-HEAD acceptance unless
  a later section explicitly re-ran the check.
- Latest Hub status (`req_4782e62e9c7e`, 2026-12-28): 8.2.1 and Ollama online, `active_model=null`, GPU admission `available`, nominal fresh VRAM telemetry, queue depth 0, and 24 unconfirmed process-scoped delivery events. The cached snapshot was 1.5 seconds old. Capability availability and `active_model=null` do not prove model residency; the separate read-only `/api/ps` evidence below applies only to its reported Qwen resident. No inference was dispatched from this status snapshot.
- Live loopback `GET /api/tags` (`b37b065e869546d1a9a31de5d05eef78`) and `GET /api/ps` (`2be1629d535545398d209c29e432b3bd`) both returned HTTP 200. Tags response was complete but identity-incomplete because `magnitude:nemochonk-nano-95b-a7b-iq2-xxs` had no installed identity. Process response was complete and identity-verified; it reported resident `qwen3.5:9b-nvfp4-vision`, placement observed, 5,930,205,184 VRAM bytes, identity matching installed. These read-only routes prove current endpoint and residency-report behavior for this one model; they do not prove source revision or inference quality. Listener PID 87504 runs `local_ai_hub.http_server` from the checkout virtual environment and started after `http_api_get.py` last changed; loaded module revision is still unproven.
- Requested Mistral 95B model is absent from the current `ollama list`; no Mistral-named `.gguf` or `.basalt` file was found under `C:\AI\models`. Archived `C:\AI\benchmarks\basalt-20261224\download-mistral95-state.json` records `Mistral-5-Nano-Preview-MXFP4.basalt`, revision `3a5683425369909fd2b9cb48fb8793567c6e156b`, 59,214,119,810 bytes, SHA-256 `a4112e8130f4ac34979a4e3b41ef93327786e5cb85a8ccc64d8a25a653fcc200`, verified on 2026-12-24; that exact model path is absent now. A separate `NemoChonk-Nano-95B-A7B-Preview-IQ2_XXS.gguf` exists; it was not treated as interchangeable. No current Mistral inference or benchmark was run because GPU admission is `outcome_unknown`. Historical artifacts report one strict short Czech PJ case at 9.8 tokens/s (297 prompt, 58 output) and three strict prefix-cache cases at 7.7/10.9/12.0 tokens/s. Those summaries mark `production_context_not_qualified=true`; the prefix comparison is cold versus warm prefix, not decode acceleration. They do not prove current installation or general task quality.
- Python: 3.13.2.
- Historical model replies and status snapshots below varied by call. Actual
  device placement, output quality and source/install provenance remain
  unverified unless explicitly covered by later runtime evidence.

## Fresh Hub status check (2026-12-28)

`local_ai_status` (`req_6a49354c2cca`) returned HTTP 200 from Hub 8.2.1: Hub and Ollama online; queue depth 0; VRAM telemetry available, fresh and nominal; GPU admission `available`; `active_model=null` and explicitly not residency proof; 22 process-scoped delivery events unconfirmed. This confirms service/status availability only. It does not prove model residency, 95B capacity, inference quality or successful delivery of those events. No inference was dispatched. A later host resource read found 1.87 GiB free of 31.66 GiB with two Cargo, one rustc, one dotnet and three Unity processes active. The responsive desktop Cargo test remains deferred; none of those processes was stopped. A newer read found 6.23 GiB free, with two Cargo, one rustc and three Unity processes still active; the desktop test remains deferred to avoid resource contention. The latest read found 8.38 GiB free, but the same two Cargo, one rustc and three Unity processes were still active; no desktop build was started.

## Live Ollama model catalog read — 2026-12-28

Read-only `GET http://127.0.0.1:11434/api/tags` returned 14 model records; 0 names matched `mistral`. The catalog request did not load a model or trigger inference. Hub `GET http://127.0.0.1:11435/api/models` returned 18 records, including `magnitude:nemochonk-nano-95b-a7b-iq2-xxs`, but no Mistral. Every `loaded` field was null and every size scope was `on_disk`. Hub `GET http://127.0.0.1:11435/api/ps` independently reported one resident model: `qwen3.5:9b-nvfp4-vision`, size 7,964,442,624 bytes, 5,930,205,184 VRAM bytes, digest `11708c51bf221d834fc88dda2ff4e86332829b114e85be9dd723892bf71b67db`. A live Hub `GET /api/models/resident` returned success, complete inventory, `placement_observed=true` for the same `llama.cpp-cuda` model, 5,930,205,184 VRAM bytes and 2,034,237,440 CPU bytes. This proves current residency for that Qwen model only; it says nothing about Mistral 95B admission or quality. No model was pulled or loaded by these reads.

The resident-inventory and benchmark-summary loopback fixtures `python -B -m pytest -n 0 -q -p no:cacheprovider --tb=short tests/test_models_resident_benchmark_behavior.py` passed 2/2 in 14.17 seconds. They verify partial versus complete inventory projection and stored failed/completed benchmark summaries against a fake Hub. They do not run inference or validate a real benchmark record from the live runtime.

## Hub discovery limits (2026-12-28)

- A valid lexical `local_ai_repo/search` request for `PRACTICAL_FUNCTION_VERIFICATION.md tested unverified scenarios real limits` returned five unrelated README/defaults.toml excerpts, all with `source_verified=false`; coverage was incomplete and candidate/result limits were reported. This demonstrates that search output needs source verification and is not reliable proof of exhaustive discovery for this query.
- `local_ai_repo/knowledge_query` for `business logic` returned `declarations_only`, `partial_evidence`, `stale_or_unavailable` and `truncated=true`. Its scan reported 3,885 source files, 1,006 observation limit reached, 2,046 processed, 349 truncated files, 1,077 uncited evidence items and 5,954 rejected claims. No complete business-logic inventory was established.

## Documentation validation

- `python -B tools/check_docs.py` passed after this report update: 141 maintained Markdown files checked, 0 errors.

## Completed checks

| Check | Result | What it proves |
| --- | --- | --- |
| `python -B -m pytest -n 0 -q -m "mcp and fast"` | 2,296 passed, 3 skipped, 26,071 deselected; exit 0; 1 warning; 14:38 | Selected MCP/fast tests pass on this dirty checkout. It is not full-suite or full-feature coverage. |
| `python -B -m pytest -n 0 -q -m "http and fast"` | 4,264 passed, 6 skipped, 24,105 deselected, 6 subtests passed; exit 0; 1 warning; 34:13 | Selected HTTP/fast behavior passes. It is not full-suite or full-feature coverage. |
| `python -B -m pytest --run-all -n 0 -q` | 28,166 passed, 210 skipped, 13 failed, 67 subtests passed; exit 1; about 2:57 | Broad full-suite run on the shared dirty checkout while other test activity was concurrent. Useful inventory evidence, but failures remain unreconciled and this is not clean candidate acceptance. |
| `python -B -m pytest -n 0 -q tests/test_http_route_operation_acceptance.py::test_http_post_embed_rejects_retired_input_without_dispatch` | 1 passed in 7.97s | Fixture received HTTP 400 `retired HTTP request field` for `input` and proxy was not called. This verifies retired-field validation only; alternate accepted embedding request shape and provider execution remain unverified. |
| `python -B tools/check_docs.py` | Passed; 141 maintained Markdown files checked, 0 errors. | Found and repaired one stale handoff link in `docs/PLAN_TASK_RECONCILIATION_2026-12-16.md`; documentation validity only, not behavioral feature acceptance. |
| `python -B -m pytest -n 0 -q tests/test_preprocess_watcher_recovery.py` | 7 passed in 4.58s. | Isolated watcher race tests cover inventory redirection, check/claim timing, and parking incomplete inventory until explicit request. No installed watcher or cross-process filesystem delivery was exercised. |
| `python -B -m pytest -n 0 -q tests/test_rag_work_operation_acceptance.py` | 16 passed in 3.33s on the current dirty checkout. | Fake-backend MCP RAG/work adapter contracts pass, including root/workspace scoping, bounds and retryability mapping. No live index/search, embedding quality or inference was exercised. |
| `python -B -m tools.candidate_check --check package_native` | Passed; 1.851s; candidate SHA-256 `6a4b05025fe69b1f63498a76e5175344e4652b8478c2d147517d061730c3046c`; 0 changed paths | Focused package/native check ran against an unchanged local snapshot. It does not install or validate a packaged desktop binary. |
| `python -B -m tools.candidate_check --check recovery_journal` | Passed; 22.121s; candidate SHA-256 `310a31512fca7a994444753cfd4ea6b9a5cf656e71166604436f6efde849c791`; 0 changed paths | Focused recovery-journal check ran against an unchanged local snapshot. It does not prove service-installed recovery behavior. |
| `python -B -m tools.candidate_check --check diagnostics` | Passed; 3.93s; candidate SHA-256 `d7c682b870b91659addd4da50ce306e535c5df91c08bb9aedb078de102314ff7`; 0 changed paths | Focused diagnostics check ran against an unchanged local snapshot. It does not establish a complete diagnostics feature inventory. |
| `python -B -m tools.candidate_check --check diagnostics` (later candidate) | Passed; 4.475s; candidate SHA-256 `63e900d8eaf2711d9b4f96773b69e0e196e74ef2a3373716202e5e249c6a7a21`; 0 changed paths | Diagnostics HTTP roundtrip, desktop archive and diagnostic fixtures passed on this later unchanged snapshot; installed diagnostics remain unverified. |
| `python -B -m tools.candidate_check --check project_status` | Passed; 4.642s; candidate SHA-256 1331bd88a6f4c530cb2465b61c11e30079f828549a65cbbfd85046bf70315cb8; 0 changed paths | Focused project-status wrapper passed against an unchanged local snapshot; it does not prove all real project/worktree states. |
| `python -B -m tools.candidate_check --check project_status` (later candidate) | Passed; 3.505s; candidate SHA-256 `8c26127e167de3bd1d7d4af56d3879ec8b5b022986d39af0d98c12193f8dc07f`; 0 changed paths | Focused project-status fixture passed on a later unchanged snapshot; it does not prove all real project/worktree states. |
| `python -B -m tools.candidate_check --check qualification` | Passed; 4.781s; candidate SHA-256 253c9dba80429377b5bd28b93d6323ed0a037b260406b27d8dbc22e1ad804f3f; 0 changed paths | Local qualification fixtures passed; no physical device placement or live inference quality was measured. |
| `python -B -m tools.candidate_check --check laya` | Passed; 17.47s; candidate SHA-256 7d0a9c54c6181a75d151752afb53306f3c38e5c7e0734e073e664e73a8a68dd5; 0 changed paths | Focused local Laya wrapper passed; it does not establish live model readiness or advisory quality. |
| `python -B -m tools.candidate_check --check execution_budget` | Passed; 37.732s; candidate SHA-256 961cd904ab295a5a04e094fff24fb0ecdbe628c66a706aac0da84f773b5bb01e; 0 changed paths | Local execution-budget wrapper passed; this does not prove every live task route obeys the budget under provider failures. |
| `python -B -m tools.candidate_check --check business_links` | Passed; 10.633s; candidate SHA-256 6b1866a429772bd210e4e77bb532395812983596fb2efe3f8e701c155def9558; 0 changed paths | Local business-link fixtures passed; no independent precision/recall or arbitrary-project semantic acceptance was measured. |
| `python -B -m tools.candidate_check --check business_links` (later candidate) | Passed; 9.531s; candidate SHA-256 `81ee7c1e04c668cb043c662b6f77b4706351a07fbebdfad25d25b8fac514f990`; 0 changed paths | Source-link fixtures passed on the later unchanged snapshot; independent semantic precision/recall and arbitrary-project acceptance remain unverified. |
| `python -B -m tools.candidate_check --check knowledge` | Passed; 107.473s; candidate SHA-256 `9f63559856e7d9b5105385a99006766b7397be25d199542b929ec8abb304af3e`; 0 changed paths | Knowledge fixture suite passed on an unchanged local snapshot. It does not provide independent semantic precision/recall or arbitrary-project acceptance. |
| `python -B -m tools.candidate_check --check transport_reranker` | Passed; 28.627s; candidate SHA-256 `fa80e5864aa087a0169d3d0f062a109c3d6c06e65080f70737b0d821cd6b919d`; 0 changed paths | Focused local transport and reranker fixtures passed. Installed transport and physical model quality remain unverified. |
| `python -B -m tools.candidate_check --check agent_reads` | Passed; 5.119s; candidate SHA-256 `8d73286c9f7ebd3ddad3b7250f8d5d16c668e20437781ebe499f4f805132c1dd`; 0 changed paths | Focused local task-read and review-grounding fixtures passed; live model quality and all action routes remain unverified. |
| `python -B -m tools.candidate_check --check migration` | Passed; 41.314s; candidate SHA-256 `37b689d35fe0c2be39c85f1c284e8d5abdeea8ab35c4340f8844c6178916a868`; 0 changed paths | Local migration fixtures passed; installed cross-version update, service restart/rollback, independent principals and hosted CI remain unverified. |
| `python -B -m tools.candidate_check --check execution` | Passed; 153.385s; candidate SHA-256 `1c421b98864a9d9a9ef621b31ded5ae96a019e537095c4e41b1b7f35c473198a`; 0 changed paths | Focused VEE/GCI execution fixtures passed on an unchanged snapshot. This does not provide host receipts, installed execution proof, or full production authorization acceptance. |
| `local_ai_repo/preprocess_status` (all-project pages, offsets 0–10) | Six successful page reads on 2026-12-28, inventory revision `fcd860dea46865f77bf5a5b14eaa0519b289cab2fd3754f4c6dc2c1bd722fc58`; sampled 12 of 74 registered roots, 0 invalid | Read-only pagination exposed mixed running, queued, waiting, error and paused `checkpoint_outcome_unknown` states. Home is running project synthesis with partial business-logic coverage; Immich has `inventory_incomplete` / `oversized_file` and a scheduled retry. This sample does not establish all-root completion or RAG vector coverage; no work was resumed. Source review found `PreprocessScheduler.runnable_rows` selects `queued`, `running` and `error`; `waiting` is handled separately. Completed-project file-card promotion is blocked while any due non-card `waiting` project exists, so card enrichment cannot leapfrog it. The `test_incomplete_inventory_waits_for_explicit_request` fixture encodes an `inventory_incomplete:oversized_file` waiting row that a subsequent watcher modification moves to `queued`, preserving its error and request generation. This is explicit-event recovery evidence for that fixture; generic automatic retry for every waiting reason and all registered roots remains unverified. Request IDs: `req_e40eb165f904`, `req_e5d475cd09bb`, `req_76bf79df3dba`, `req_1f767ebc2921`, `req_cb66d023b1cc`, `req_a5ebb16fe49b`, `req_c71c768d02c1`, `req_79c8de2c1458`. |
| `python -B -m pytest -n 0 -q --tb=short tests/test_desktop_control.py tests/test_desktop_degraded_reads.py` | 459 passed; 3.25s | Offline health fallback is limited to `retryable=True`; `None` and `False` do not issue the follow-up health probe. |
| `cargo test --manifest-path desktop/Cargo.toml --locked installed_model_facts_remain_visible_with_four_or_more_results` | 1 passed; 0.19s | Four nonresident model cards retain on-disk size, context and runtime facts at 390px/1200px in English/Czech, and size is not labeled as memory. |
| `cargo test --manifest-path desktop/Cargo.toml --locked czech_model_library_text_is_translated` | 1 passed; 0.00s | Confirms the Czech translation for the on-disk model size label. |
| `cargo test --manifest-path desktop/Cargo.toml --locked views::requests` | 54 passed; exit 0 | Requests UI regression coverage includes reset to first page, one debounced dispatch, pending state, repository-scope fencing, same-scope result retention, rejection of late responses, clicking Refresh from an async-jobs error state to issue a fresh inventory request, and CZ/EN AccessKit help at 535px/1200px distinguishing history-wide main search from filters on the loaded page. Backend metadata filtering before cursor paging plus Czech casefold passed 2/2; HTTP GET/POST paging passed 1/1. This verifies the native UI test harness, not a packaged desktop build. |
| `python -B -m pytest -n 0 -q tests/unit/test_source_cucumber_links.py tests/test_business_source_claim_paging.py tests/test_business_logic_query_projection.py tests/test_preprocessing_enrichment.py::test_scenario_step_links_are_exposed_through_knowledge_query` | 69 passed; 22.76s | Synthetic and temp-project integration coverage for scenario-link pages, continuation revision binding, claims and knowledge projection. This does not execute linked steps or prove semantic accuracy. |
| `python -B -m pytest -n 0 -q tests/test_http_post_telemetry_timeline_t18.py tests/test_http_post_route_registry_t18.py::test_telemetry_timeline_handler_preserves_success_and_error_contract tests/test_telemetry_timeline_paging_t18.py` | 15 passed; 5.04s | HTTP test-server coverage for POST timeline search/event filters, cursor paging and GET/POST contract. It does not exercise an installed service. |
| `python -B -m pytest -n 0 -q tests/test_agent_state_projection_integrity.py tests/test_agent_task_scope.py tests/test_agent_tasks.py::test_task_query_bounds_rows_scanned tests/test_agent_tasks.py::test_task_query_scan_window_is_bounded_before_stale_filter tests/test_agent_tasks.py::test_task_query_skips_stale_candidate_before_page_limit` | 67 passed, 1 skipped; 79.52s | Current task projection and bounded query selection pass. The skip is `directory symlinks are unavailable` on Windows; it does not prove host symlink acceptance. |
| `python -B -m pytest -n 0 -q tests/unit/test_mcp_review_assessment_reuse.py tests/test_audit_review_delivery_quality.py tests/test_review_changed_citation.py` | 30 passed; 5.76s | Assessment reuse, review delivery quality and changed-citation checks pass in the local test harness. A before/after candidate measurement attempt failed because Git returned 128 after the tests while another CI pytest was active; therefore this is test output evidence, not candidate-bound acceptance. |
| `python -B -m pytest -n 0 -q tests/test_bounded_work_scope.py::test_task_bound_rollback_closes_barrier_on_partial_or_review_handoff tests/test_desktop_control.py::test_read_only_probes_health_when_hub_is_offline tests/test_desktop_degraded_reads.py tests/test_git_change_benchmark.py::test_context_benchmark_is_explicitly_an_estimate tests/test_preprocessing_overhaul.py::test_idle_diagnostics_launches_quoted_unicode_command_as_argv tests/unit/test_rag_direct_cpu_bypass.py tests/unit/test_source_cucumber_links.py` | Initial run: 36 passed, 4 failed; follow-up: 41 passed; 43.85s | Historical intermediate dirty-tree result: the follow-up passed after a temporary guard allowed OpenVINO GPU only for qualified routes. That guard was later removed on 2026-12-22; see “Update — 2026-12-22 OpenVINO reranker qualification gate” and the later 38/38 and 24/24 runs. These older results do not describe the current route behavior and are not physical OpenVINO hardware evidence. |
| `LOCAL_AI_TEST_LIVE_MCP_HTTP=1 python -B -m pytest -n 0 -q tests/test_mcp_http.py::test_real_hub_status_over_http` | 1 passed; 5.14s | Configured live Hub status is reachable over HTTP. Test used `auto_start=False`; it does not verify every tool call. |
| `LOCAL_AI_HUB_OPENCODE_LIVE_STATUS=1 python -B -m pytest -n 0 -q tests/test_opencode_pipe_windows_e2e.py::test_managed_appcontainer_opencode_mcp_reads_live_hub_status_without_autostart` | 1 passed; 7.93s | Managed AppContainer Node client reached live status and repo-status tools through MCP using a temporary workspace. It does not verify a user-installed OpenCode setup. |
| Focused async replay, malformed-executor, HTTP mapping, and safe-metadata tests | 24 passed; 2.22s | Current replay and terminal status contracts pass. Cancelled replay maps to HTTP 409. |
| `python -B -m pytest -n 0 -q tests/test_async_job_corrupt_result_regression.py` | 3 passed; 0.95s | Invalid JSON, JSON `null`, and JSON list in a completed job fail closed as `outcome_unknown` for both result retrieval and idempotent replay. |
| `python -B -m pytest -n 0 -q tests/test_bounded_app_integration.py::test_browser_command_preserves_signal_exit_status -rs` | 1 skipped; reason: `POSIX signal exit status` on Windows | This behavior cannot be exercised on the current Windows host. |
| `python -B -m pytest -n 0 -q tests/test_agent_state_inventory.py -rs` | 4 passed; 0.63s | Inventory missing-path and sidecar classification pass. The test named `test_inventory_rejects_missing_or_symlinked_db` does not create a symlink. |
| `python -B -m pytest -n 0 -q tests/test_http_models_get_t18.py` | 9 passed; 0.96s | Synthetic `/api/models` projection keeps unknown metadata null, reads listing metadata from one Ollama tags inventory, and does not infer loaded runtime state. No live `/api/models` request was made. |
| Temporary file-symlink probe for `inspect_agent_state_inventory` | `NOT RUN`; Windows `CreateSymbolicLink` failed with `WinError 1314` | Current host lacks privilege to create the symlink; symlinked DB behavior remains unverified. |
| `local_ai_status` | Hub online; brief status returned | Status endpoint works. Snapshot is not installation provenance or GPU-placement proof. |
| `local_ai_repo` map, file lookup, test matrix | Requests returned; test matrix reported incomplete scan of 40 files | Navigation works. Matrix explicitly warned `test_case_result_limit_reached` and `test_case_scan_incomplete`; cannot prove complete coverage. |
| `local_ai_coord` task creation and checkpoint | Both succeeded | Agent OS task/checkpoint writes work. Task remains `planned`; transition request with `in_progress` was rejected as invalid. |
| `local_ai_artifact` source paging | Source returned across continuation offsets | Bounded source retrieval works when callers follow offsets and file SHA. Responses were small pages, not one full-file response. |
| `local_ai_task` reason | One bounded request succeeded with 512 max tokens | Reasoning route can return usable advisory output. Reply named `mimo-v2.6:9b-q4_K_M`. |
| `local_ai_task` review | Minimal review and review of the new regression test succeeded with 512 max tokens; both returned `usable_advisory` | Review route works for these small inputs. It is advisory, not deterministic proof. |
| `python -B tools/check_docs.py` | 134 maintained Markdown files checked, 0 errors; exit 0 | New evidence report passes repository documentation checks. |
| `python -B -m pytest -q -p no:cacheprovider tests/test_preprocess_watcher_recovery.py` | 7 passed; 4.68s | Watcher lost/attach/directory recovery fixtures pass. They do not prove scheduled retry for projects in `waiting`. |
| `python -B -m pytest -q -p no:cacheprovider tests/test_preprocess_inventory_cache_identity.py` | 14 passed; 9.51s | Inventory cache identity fixtures pass on the current dirty checkout. |
| `python -B -m pytest -q -p no:cacheprovider tests/test_rag_index_recovery_injections.py` | 3 passed; 3.99s | Injected RAG recovery cases pass; this is not live model-backed indexing. |
| `python -B -m pytest -q -p no:cacheprovider tests/test_rag_work_operation_acceptance.py` | 16 passed; 3.47s | RAG/work adapter contract fixtures pass; installed-service behavior remains unverified. |
| `python -B tools/check_docs.py` | 141 maintained Markdown files checked, 0 errors; exit 0 | Fresh documentation validation after report updates. |
| `cargo test --manifest-path desktop/Cargo.toml --locked overview_missing_snapshot_exposes_accessible_refresh_action` | 1 passed; 0.21s; target compiled in 50.40s | First run exposed 10 shared-tree compile errors. Fixed deferred refresh dispatch to end the snapshot borrow, replaced unsupported `i64::is_multiple_of`, passed the missing progress-detail flag, and repaired test helper imports. Re-run compiled and passed with 8 warnings; this is a dirty-checkout unit test, not packaged desktop proof. |
| `cargo test --manifest-path desktop/Cargo.toml --locked oversized_inventory_error_shows_limit_guidance_in_both_languages` | 1 passed; 0.16s | Synthetic EN/CZ error rendering passes; it does not perform an actual inventory reindex. |
| `python -B -m pytest --run-all -n 0 -q` | 28,158 passed, 210 skipped, 9 failed, 67 subtests passed; exit 1; 3:04:46 | Full test collection completed on the shared dirty checkout. It is not a clean-tree baseline. |
| Focused rerun of the nine reported failures | 7 passed, 3 failed (10 collected because the timeline case is parametrized); 2.56s | Reproduced failures: projection test expects removed `_GENERATION_CACHE`; offline desktop readiness calls `/health`; enabled telemetry timeline returns HTTP 400. Six prior failures passed on rerun. |
| Desktop fallback source/test contract inspection and regression cohort | `_online()` sets thread-local `retryable`; current `_reachable()` calls `/health` only when retryability is exactly `True`; the None/False regressions pass in the 459-test desktop cohort above. | The retryability fallback defect was fixed and regression-tested. Installed Hub reachability behavior remains unverified. |
| Current `local_ai_repo` test matrix | 40 files emitted; `scan_complete=false`, `test_case_result_limit_reached`; response truncated | Matrix is not a complete feature or test inventory. |
| `local_ai_repo(action="search")` | Search with `summarize_results=true` returned 413; advisory summary also failed source/shape validation. Narrow search without summary returned one result with `coverage.complete=false` and more pages available. | Search works for bounded pages; summary and complete inventory are NOT VERIFIED. |
| `local_ai_repo(action="solve")` | Unsupported `focus` field rejected with terminal 400; valid root/task call timed out after 300s at tool layer | Solve result and any mutation state are unconfirmed. No retry; no native implementation fallback was attempted. |
| Current `local_ai_status` | Hub 8.2.1 online, Ollama online, active model `qwen2.5-coder:3b`, GPU admission available, `vram_pressure=nominal`; an earlier snapshot reported no active model and unknown VRAM pressure | Status values changed between calls. Neither snapshot proves inference placement or stable readiness. |
| `local_ai_rag(action="search")` | An invalid `limit` argument was rejected with terminal 400. A prior corrected semantic search ended `reranker_outcome_unknown`, HTTP 504, `cleanup_unconfirmed=true`, `terminal=false`, `retryable=false`. A later independent corrected lexical query succeeded with five FTS5 results, `fully_indexed=false`, `degraded=true`; embedding reported `gpu_reserved`, semantic fallback was marked used, and `fallback_used=false`. | Lexical retrieval works on this bounded query; semantic retrieval and complete-index quality remain NOT VERIFIED. No retry of the unknown reranker request. |
| `local_ai_rag(action="list")` | Pages at offsets 0, 10, 20, 30, 40, 50 and 60 with `limit=10`, `max_response_tokens=3000` each returned 10 items, `truncated=false`, and the same total 70; 70 unique IDs, 0 duplicates. A `max_response_tokens=1000` call returned 3 and was truncated. | Full workspace-list pagination is verified for this read-only request. The small-budget truncation is an expected page-size limit; it does not prove pagination for other RAG actions. |
| `local_ai_artifact(action="list")` / `get` | With a 2,400-token budget, list returned 20 artifact metadata entries without truncation. `get` on one listed review artifact returned a partial page (`offset=0`, `next_offset=450`, `total_chars=4962`); a follow-up at offset 450 correctly continued with `next_offset=900`. | Metadata listing and content pagination work for this bounded sample. Full inventory was not established. The sample artifact was a review from another project and explicitly lacked source attachments, so its review content is not product-quality evidence; paging stopped there. |
| Read-only MCP probes (UI audit thread) | `local_ai_repo(action="search", mode="fast")` returned terminal 400 because `mode` is invalid for this action; `local_ai_artifact(action="source")` returned bounded slices of `src/local_ai_hub/mcp_task_context.py`; `local_ai_coord(plan_list)` and `memory_find` succeeded; `leases` succeeded with no lease detail. | Search is NOT VERIFIED by the rejected call; source retrieval was partial; coordination and memory results prove only endpoint response, not completeness or task-bound quality. No retry was made. |
| `local_ai_coord(action="client_status")` | Success; `generic_mcp`, instructions integrated, support level advisory | Client capability metadata responds; it reports no goal system or hooks. |
| `local_ai_task(action="second_opinion")` | Runtime rejected action with terminal 400; valid-action list omitted `second_opinion` despite schema enum | Action unavailable in this runtime. |
| `local_ai_task(action="review")` | Canonical one-issue request returned `success=true`, `advisory_only=true`, with no review text in response | Request path responded, but content/quality remains unverified. Larger request was not sent after input-budget rejection. |
| Current `local_ai_task(action="reason")` | Runtime terminal 400; live allowed-action list omitted `reason` | Historical success does not prove current availability. |
| `local_ai_task(action="assist")` | Initial task-shaped input rejected; corrected required fields accepted with `success=true`, `advisory_only=true`, but no text returned | Assist admission responds; generated result is not visible, so behavior/quality NOT VERIFIED. |
| `cargo test --manifest-path desktop/Cargo.toml token_efficiency -- --nocapture` | 4 passed, 1,325 filtered out; exit 0 (before final Overview table layout) | Summary/telemetry panel recalculates strict input/output subtotal and heuristic realistic cost from the selected profile, preserves signed channels and unknown cache/accounting, and has Czech label coverage. See repo-wide audit for later Overview-specific validation and screenshot limits. |
| `cargo test --manifest-path desktop/Cargo.toml overview_prices_recorded_and_modeled_tokens_using_the_same_selected_profile -- --nocapture` | 1 passed, 1,328 filtered out; exit 0 | Home Overview Usage table shows conservative and modeled signed total/input/output/cache cells, keeps conservative cache unknown, and uses the selected profile for the cost estimate. `overview_keeps_token_scenario_when_scenario_cost_is_unavailable` passed 1/1 in English and Czech, including missing-as-unknown. Native harness passed 1/1 with synthetic Overview→Usage data; 837 px wide capture shows the complete table, assumption block and heuristic caveat at 1,200 px height. Normal-height scroll behavior remains unverified. |

## Observed limits and failures

### Current MCP action-family coverage

| Tool family | Evidence in this audit | Status |
| --- | --- | --- |
| `local_ai_status` | Live status calls returned Hub 8.2.1 online; model/VRAM fields varied between snapshots | Status only; inference/device use NOT VERIFIED |
| `local_ai_repo` | Profile, map/file lookup, Git status, incomplete test matrix | Partial; profile is descriptive and matrix explicitly incomplete |
| `local_ai_artifact` | Live list/get/slice/source; `source` returned a hash-fenced bounded file range over two offsets. | Text paging and source range work. Live list exposed `size_bytes=0` for text artifact; source fix and isolated tests pass, installed Hub remains unchanged. Two host-symlink tests skipped. |
| `local_ai_coord` | Task/checkpoint, filtered task list, plan-list, live lease/GPU status, empty-topic pubsub poll; mock lease/blackboard routes | Partial; exact read paths and local contracts work; board data, existing-message delivery, repair, deletion, budget, mutation and full lifecycle remain unverified |
| `local_ai_rag` | Earlier list snapshot: 70 items, seven complete 10-item pages. Current snapshot: 44 items; at a 768-token budget, limit 2 pages were complete while limit 10 truncated. Search ended in unconfirmed reranker timeout. | Specific list pages verified; inventory changed between snapshots; RAG search NOT VERIFIED |
| `local_ai_task` | Small reason/review and read-only 7-day `evaluation_report`; larger output truncated; task-bound context failed | Reporting route works; current gate holds for insufficient matched evidence; other specialized actions not exhaustively exercised |
| `local_ai_work` | Mocked submit/status/wait/get forwarding in isolated RAG/work contract tests | Forwarding contract verified; live bounded submit/get/status lifecycle NOT RUN and requires closed scope/job ID |
| Live MCP schema inventory | Current enum exposes artifact `get/slice/list/source`; RAG `search/index/list/docset_index/docset_search/ingest_document/ingest_diagram`; and additional task/coord actions including candidate, evaluation, browser/automation, memory, plan and lease operations. | Enum presence only. The remaining actions were not run end-to-end; do not treat them as verified. |

This table tracks only observed MCP families. It does not claim exhaustive
coverage of every action enum or user workflow.

- The MCP/fast cohort skipped two explicitly opt-in live tests and one
  symlink-dependent test. Both live status checks were then run separately and
  passed.
- The HTTP/fast cohort skipped six checks: three symlink cases, live MCP HTTP,
  an isolated CPU model test, and POSIX `TIME_WAIT` rebinding. Live MCP HTTP
  status passed separately; the other five conditions remain untested here.
  Host symlink acceptance remains untested.
- A separate targeted test confirmed `test_browser_command_preserves_signal_exit_status`
  is skipped on this Windows host because it requires POSIX signal semantics.
  A temporary file-symlink probe also could not run: Windows returned
  `WinError 1314` because the current account lacks symlink privilege. The
  passing inventory test's name overstates its body; no symlink is created.
- A larger `local_ai_task` review request returned `422 model_output_truncated`.
  A later minimal review passed at 512 output tokens. This establishes an
  output-size limit; it does not by itself establish a source defect.
- An earlier reason request returned `500 execution_budget_exhausted` with
  `outcome_unknown`. That request was not repeated. A later separate bounded
  reason request succeeded. Another request was rejected before send because
  its explicit input-token budget was too small.
- A task-bound reason request returned `task context is incomplete`. The
  current task remains `planned`; task-bound semantic execution is not yet
  verified. The focused task-context/output-budget cohort later passed 15/15
  in 4.29s on candidate SHA `1c421b98864a9d9a9ef621b31ded5ae96a019e537095c4e41b1b7f35c473198a`; scoped `git diff --check` reported only an existing LF/CRLF warning.
- Live `context_compile` did not establish task-bound context delivery. The
  broad-root request failed closed because the repository diff was incomplete
  and project knowledge changed during retrieval. A narrowed request with seven
  explicit paths also failed closed because its declared scope disagreed with
  the observed incomplete 5,446-path change set and required boundary approval;
  estimated context was 1,117 tokens and no inline artifact was available.
  These outcomes point to dirty-scope/freshness guards, not an output-token
  budget failure. No broader scope bypass or retry was attempted.
- A live RAG search did not return results. First call was rejected because
  `limit` is not valid for `search`; the corrected call timed out with an
  unconfirmed reranker completion and cleanup. It was not repeated. RAG search
  remains NOT VERIFIED.
- A later independent RAG query, using the documented `top_k` argument, did
  return five FTS5 lexical results in 3.8 seconds. The response was degraded:
  `fully_indexed=false`, embedding reported `gpu_reserved`, and semantic
  fallback was marked used while `fallback_used=false`. This proves bounded
  lexical retrieval only; it does not prove semantic ranking or complete-index
  recall. The earlier timed-out reranker request was not repeated.
- `local_ai_task` runtime rejected `second_opinion` although the exposed schema
  enum includes it. `review` rejected noncanonical `question` and `context`
  fields; a smaller canonical request was accepted but returned no review text.
  Current runtime also rejects `reason`, despite an earlier successful reason
  call. `assist` accepted a corrected request but returned no text. Review and
  assist quality remain NOT VERIFIED; live action availability differs from
  the static tool enum.
- RAG workspace listing pagination was subsequently verified for offsets
  0, 10, 20, 30, 40, 50 and 60 using `limit=10` and
  `max_response_tokens=3000`: every page returned 10 items with
  `truncated=false`, the same total of 70, 70 unique IDs and no duplicates.
  A 1,000-token response budget returned only three items and was truncated,
  demonstrating an envelope limit rather than a pagination gap. This does not
  cover other RAG list scopes, artifact payload retrieval, or search quality.
- A bounded artifact list with a 2,400-token budget returned 20 metadata
  entries without truncation. `get` on one listed artifact returned a partial
  content page at offset 0 with `next_offset=450` and `total_chars=4962`; a
  request at offset 450 continued the same artifact through `next_offset=900`.
  The artifact was a delegated review for another project and explicitly
  stated that no source attachments were supplied. This verifies the content
  paging mechanics only, not review quality or a complete artifact inventory;
  no further content pages were requested.
- No production-code defect was reproduced in async replay checks. Added
  `tests/test_async_job_corrupt_result_regression.py` to preserve direct
  coverage of invalid stored result JSON.
- The pytest cohort emitted one `StarletteDeprecationWarning` about using
  `httpx` with `starlette.testclient`.
- Four earlier `execution` candidate-wrapper attempts each had the focused suite
  exit 0 (152.937–163.896s), but the wrapper rejected candidate-bound acceptance
  every time because the shared candidate changed during execution. Changed paths
  across those attempts included `desktop/src/views/i18n/requests.rs`,
  `desktop/src/views/requests.rs`, `desktop/src/views/requests_search_tests.rs`,
  `docs/PRACTICAL_FUNCTION_VERIFICATION.md`,
  `src/local_ai_hub/deterministic_analysis.py`,
  `src/local_ai_hub/repo_tools_search_backend.py`,
  `tests/unit/test_deterministic_dead_code_references.py`, and
  `tests/unit/test_exact_search_excluded_accelerator.py`. None is a pass for one
  immutable candidate. A later run passed with candidate SHA
  `1c421b98864a9d9a9ef621b31ded5ae96a019e537095c4e41b1b7f35c473198a` unchanged
  before/after and zero changed paths (recorded above).
- The earlier full-suite nine-failure list and its focused rerun disagreed:
  only three failures reproduced. A later full run then ended with 13 failures
  while other test activity was concurrent. Its terminal summary is known,
  but the complete per-test failure output is not available here, so that
  failure set remains unreconciled. The shared dirty checkout also means the
  runs are not clean candidate evidence. Exact earlier rerun failures:
  `test_projection_generation_reprobes_when_tip_commit_object_disappears`
  accesses missing `repo_agent_state._GENERATION_CACHE`; the offline desktop
  readiness test observes a `/health` call; the enabled timeline test receives
  400 instead of 200. The timeline test double lacks the newly passed `search`
  keyword, so its failure may be stale test code rather than a live route defect.
  The projection test likewise fails before exercising generation behavior.
  The desktop behavior was confirmed as a product defect: `HubControl._reachable()`
  ignored thread-local retryability, so `None` and `False` triggered a
  follow-up request. The fix gates `/health` fallback on `retryable is True`;
  regression tests for `None` and `False` now pass in the 459-test desktop
  cohort above. The separate render test also covers the
  four-result model-card metadata layout.
- Telemetry history says search and filters apply “to this page”, matching its
  page-local behavior. Requests history searches retained records on the
  server before paging. A new Requests hint now distinguishes those scopes and
  has CZ/EN AccessKit coverage at 535px and 1200px. The Telemetry history text
  remains accurate. The async-jobs error state's global Refresh action has a
  render/action regression proving it requests a fresh inventory; packaged UI
  behavior remains unverified.
- Czech `Pending row truncation unknown` still reads “Zkrácení řádků
  čekajících úloh není známo”; the phrasing is awkward and should be revised
  and checked in the rendered Work queue view.
  The earlier projection and timeline failure cases now pass in focused
  selections (67 passed/1 Windows symlink skip and 15 passed). The original
  full-suite output lacks the complete failure list, so its later 13 failures
  cannot all be mapped to these focused results.
- Repo search and maps can truncate results. Their incomplete responses must
  not be treated as exhaustive inventories.
- Repo Search summary failed source/shape validation on a broad skipped-test
  query; the page also exceeded its response budget. A narrowed page without
  summary returned results but remained incomplete. No complete skipped-test
  inventory was established.
- `local_ai_repo.solve` rejected an unsupported field, then the corrected
  minimal request timed out at the tool layer after 300 seconds without a
  terminal response. No retry or native edit followed; implementation output
  remains unconfirmed.

## Still unverified

- Complete action-to-workflow inventory and practical coverage remain open.
  Current interactive proof covers selected status, deterministic route, and
  project-picker paths; it does not cover every RAG, preprocessing, artifact,
  coordination, orchestration, diagnostics, setup/update, or recovery flow.
- The runtime overlay names MiniCPM5 and the local Ollama catalog contains the
  tag, but the running Hub's effective config, actual selected model at
  dispatch, inference quality, and GPU/NPU placement remain unverified. Current
  VRAM pressure is unknown, so no live model request was sent.
- Source CI/release contracts bind artifacts to a candidate revision, but
  hosted CI receipts, packaged desktop provenance, installed wheel/service
  adoption, rollback, and host symlink acceptance remain unverified. Earlier
  full-suite failures are recorded in the historical entries above.
- Selected fixtures cover cancellation/corrupt-result handling, work-order
  unknown-outcome fencing, and proof-digest reuse. Worker crash recovery,
  cross-process fencing loss, external side effects, and complete durable-result
  recovery still need distinct evidence.

## Next steps

1. Reconcile available live Hub actions with the test matrix and mark every
   feature as passed, failed, blocked, or not run.
2. Diagnose task-bound semantic context and output-budget behavior with focused
   requests and tests; preserve `outcome_unknown` requests without replay.
3. Exercise remaining eligible live workflows through isolated fixtures or
   read-only live probes.
4. Fix reproducible defects, run focused regression checks, then update this
   report with exact evidence and residual limits.

## Update — 2026-12-22 OpenVINO reranker qualification gate

The earlier table entry saying the guard was narrowed to unqualified OpenVINO GPU routes describes an intermediate dirty-tree state and is superseded. The remaining `reranking_route_unqualified` check in `_rerank_owned()` has now been removed. Ordinary OpenVINO GPU candidates run without a qualification receipt; actual GPU admission and execution budgets still apply, and CPU fallback remains controlled by configuration.

Validation after the change: `python -m pytest -q -n 0 tests/test_integrated_acceleration.py` — 27 passed; `python -m pytest -q -n 0 tests/unit/test_rag_direct_cpu_bypass.py` — 11 passed; the bounded admission/qualification/capability cohort — 157 passed. Synthetic tests only; installed OpenVINO/GPU placement and package provenance remain unverified. The broader HTTP/fast suite was not rerun after this focused fix; its earlier run failed on the now-corrected reranker test.

## Update — 2026-12-22 focused retest and current runtime gaps

- Revalidation after the reranker gate removal: `python -m pytest -q -n 0 tests/test_integrated_acceleration.py tests/unit/test_rag_direct_cpu_bypass.py` — 38 passed. `python -m pytest -q -n 0 tests/unit/test_feature_status_evidence.py tests/unit/test_fast_reranker_output_integrity.py tests/unit/test_reranker_configured_route.py tests/unit/test_rag_direct_cpu_bypass.py` — 24 passed (overlapping test file; do not sum these cohorts as unique cases). Documentation checker: 134 maintained Markdown files, 0 errors.
- Desktop release candidate built with `CARGO_BUILD_JOBS=1 cargo build --manifest-path desktop/Cargo.toml --release` (success, 4m15s). It remains separate from the installed executable. Installed desktop PID 34472 and its original binary hash/autostart target remain unchanged; no install or restart was done.
- Fresh read-only preprocessing registry snapshot: 63 roots; 36 complete, 4 error, 3 queued, 6 running and 14 waiting. These are transient scheduler counts (the prior snapshot was 4 queued/5 running); preprocessing has not finished the registry. Two roots still report `code_index_budget_limited`. Three Scan2Cad worktrees are absent and Home remains paused on unknown generation outcome. Code-index DB+WAL+SHM remain near the configured 512 MiB limit; the safe compaction tool refuses to apply while Hub is online. A read-only join found only 12 unreferenced parse blobs (~30,705 bytes), too little to resolve capacity stalls; no pruning was performed.
- Current installed Hub 8.2.1 status reports 13 capabilities operationally available, including reranking, embedding retrieval and bounded assistance, with grey evaluation state; missing green qualification evidence did not disable these advertised actions. Hub and Ollama are online, no model is active, VRAM is nominal and GPU admission is `background_lease`. Installed-model inventory is known, but the current isolation boundary prohibits live inference, benchmark or preload, so installed AI-route E2E and physical device placement remain unverified. `commands.allow_mutating=false`, `prewarm.enabled=false`, and `automation.sandbox_enabled=false` remain unchanged safeguards/resource gates.
- Live desktop accessibility shows Export & restore with Restore available. A native Open dialog is present with no ZIP selected; no import began. Screenshot capture failed, so live Projects-page UI remains unverified.

## Update — 2026-12-22 isolated code-index eviction checks

- `python -m pytest -q -n 0 tests/unit/test_code_index_eviction_recovery.py tests/unit/test_code_index_deferred_coverage.py tests/unit/test_code_index_maintenance_recovery.py tests/unit/test_preprocess_deferred_code_index.py tests/unit/test_code_index_size_budget.py` — 47 passed in 29.77s. This validates the bounded LRU eviction and deferred-resume behavior in isolated SQLite fixtures only; it does not prove that the current live database can fit every registered project or that its online maintenance pass has enough time to reclaim space.

## Update — 2026-12-22 live WAL overshoot

- Latest read-only registry snapshot: 63 roots; 36 complete, 4 error, 6 queued, 3 running and 14 waiting. Three roots now report `code_index_budget_limited`: Scan2Cad `ocp-isolation`, Shpotify `goal-czech`, and Local AI Hub itself.
- Code-index SQLite file is 535,715,840 B; WAL is 539,225,632 B; SHM is 1,081,344 B. Physical total is 1,076,022,816 B against a 536,870,912 B cap. `python tools/compact_code_index.py --dry-run` succeeded; estimated compacted size is 535,715,840 B with zero reusable freelist pages, leaving only 1,155,072 B under the cap before new indexing writes. No checkpoint, eviction, VACUUM, cap change, or restart was performed.

## Update — 2026-12-23 follow-up regression checks

- Tracemalloc localized the broad-suite unclosed SQLite connection warning to
  two test fixtures: `tests/test_preprocessing_live_status.py` and
  `tests/unit/test_deterministic_dead_code_references.py`. Both now close
  connections while retaining transaction context. Their combined targeted
  reproducer with `tests/unit/test_endpoint_stats.py` passed **20/20** under
  `PYTHONTRACEMALLOC=5`, with no unraisable warning.
- The post-fix serial `python -m pytest -n 0 -m 'http and fast'` run ended
  **4,268 passed, 1 failed, 6 skipped, 24,226 deselected**, exit 1, after
  1,929.13 seconds. The SQLite warning did not recur. The one failure was the
  Core-owned telemetry timeline route test; its exact node later passed 1/1,
  and the focused timeline/paging cohort passed **15/15** in 5.35 seconds.
  This focused pass is current dirty-checkout test-server evidence, not
  installed-service evidence. The broad run remains a failure and does not
  establish full feature coverage.
- `cargo test --manifest-path desktop/Cargo.toml
  views::requests::search_tests -- --nocapture` passed **20/20** (1,306
  filtered). It covers Requests filtering/search state, debounce, late-result
  fencing and trace detail actions. It does not prove packaged desktop
  interaction or visual acceptance. A separate model-library card test also
  passed **1/1**; native file chooser launch/filter/cancel was checked live,
  while successful selection and UI import remain untested.
- Current live inference remains unverified. Earlier Hub status had no active
  model and a background GPU lease; malformed task requests were rejected
  before inference. No direct Ollama bypass or Hub restart was performed.
- `python tools/check_docs.py` passed after these updates: 134 maintained
  Markdown files checked, 0 errors.
- Live restore-picker check on the running installed Hub 8.2.1 desktop: opened
  Export & restore, invoked “Choose ZIP to import…”, and observed the native
  Windows Open dialog with filter `ZIP archive (*.zip)`. No file was selected.
  Escape closed the picker; Hub reported “Picker cancelled. Previous path
  kept; no transfer started.” The archive field stayed empty and “Import
  project” stayed disabled. No import or project mutation occurred. This
  proves chooser launch, filter and cancel behavior only; valid-archive
  review/import, malformed archive, conflict and rollback paths remain
  unverified. No service restart or install was performed.
- `python -B -m pytest -n 0 -q tests/test_desktop_archive_roundtrip.py` passed
  **1/1** in 7.63 seconds. The test uses `tmp_path` and
  `desktop_smoke.isolated_hub`, exports a synthetic project, imports its ZIP
  into a second isolated project, checks restored index/file-reference rows,
  lexical search, source-file preservation and transfer progress, then checks
  that an existing export destination is not overwritten and an interrupted
  export leaves no partial destination. A separate DRD-OS Rust compile was
  active, so runtime was under unrelated host load. This is isolated HTTP/Hub
  workflow evidence; installed desktop review/confirm/import UI and rollback
  after a completed restore remain unverified.
- `python -B -m pytest -n 0 -q tests/test_bundle_import_recovery.py` passed
  **22/22** in 114.26 seconds. Isolated cases cover bundle roundtrip and RAG
  provenance, rejection of foreign/ambiguous workspaces and malformed or
  retired data before mutation, interrupted commits and startup journal
  recovery, bounded restore writes, and fail-closed handling of invalid or
  missing recovery payloads. These fixtures use temporary project/state
  directories; they do not prove installed-service recovery or restore UI.
- During native chooser cancellation, the next accessibility snapshot also
  showed a transient “Go to a view” overlay; a second Escape closed it and
  restored Export & restore. Cause is unconfirmed. The native Cancel button
  itself was not activated because UI automation could not address its cached
  element. Treat Escape cancellation as observed, with this UI side effect
  unresolved.
- `python -B -m pytest -n 0 -q tests/test_desktop_archive_receipts.py
  tests/test_desktop_bridge_receipts.py` passed **46/46** in 0.90 seconds.
  Coverage checks preserve exact import/export receipt counts and project
  scope, distinguish verified failures from post-dispatch unknown outcomes,
  reject invalid bundles before dispatch, and remove partial downloads on
  interruption. This validates mocked transport and isolated filesystem
  behavior; it does not exercise the installed desktop bridge or real
  network/process interruption.
- `python -B -m pytest -n 0 -q tests/test_update_install.py` passed **71/71**
  in 12.26 seconds. This exercises update preflight, exact-source checks,
  state/config migration, candidate activation, rollback ordering, service
  readiness/ownership proofs, and update lock behavior in temporary or mocked
  installations. No installed Hub or service was updated or restarted. This
  is transaction-level evidence, not proof of release provenance, live
  installer orchestration, or the user's installed update path.
- `python -B -m pytest -n 0 -q tests/test_auto_update.py
  tests/test_managed_updates.py` passed **40/40** in 2.74 seconds. Mocked and
  temporary checkout cases cover exact-release evidence, stale candidate
  rejection, checkout ownership, installer completion after observation
  timeout without replay, managed-update boundary checks, and client/server
  origin confirmation. No release was downloaded or installed; actual updater
  service interaction remains unverified.
- `python -B -m pytest -n 0 -q tests/test_release_check_live_smoke.py` passed
  **24/24** in 0.56 seconds. HubClient doubles cover exact routed responses,
  async terminal/artifact proof, model inventory mismatches, timeout/resource
  classifications, and transcription failures. Despite the module name, no
  live model request or physical hardware placement occurred.
- `python -B -m pytest -n 0 -q tests/test_install_bootstrap.py
  tests/test_t19_verified_install_flow.py` completed **20 passed, 18 skipped**
  in 7.82 seconds. PowerShell bootstrap argument forwarding and exact-source
  revision preflight passed. POSIX shell bootstrap cases were skipped on
  Windows by their platform guard; Linux shell entrypoint runtime remains
  unverified. These tests use shims/temp sources and did not install or alter
  the running Hub.
- `python -B -m pytest -n 0 -q tests/test_desktop_updates.py` passed **18/18**
  in 1.15 seconds. Mocked cases cover fresh-candidate pinning, source checkout
  rejection, previous-process completion and unknown outcomes, managed launcher
  identity, and browser-origin update denial. No desktop update was applied.
- `python -B -m pytest -n 0 -q tests/test_model_release_lifecycle.py` passed
  **9/9** in 1.00 second. Synthetic lifecycle cases cover idempotent close,
  waiting for in-flight inference, cache release coordination, release timeout
  retaining model references, and a prediction/release race. No real model was
  loaded and no GPU cache or device was touched.
- `python -B -m pytest -n 0 -q tests/test_rag_work_operation_acceptance.py
  tests/test_preprocessing_mode_e2e.py` completed **17 passed, 1 skipped** in
  12.22 seconds. MCP backend doubles verified RAG index/search/list/docset and
  document/diagram ingest forwarding plus bounded work submit/status/wait/get/
  cancel/continue contracts. The isolated HTTP test exercised preprocessing
  mode and registered temporary projects; the explicit CPU-model E2E case was
  skipped by its opt-in guard. No real model or arbitrary project quality was
  exercised.
- `python -B -m pytest -n 0 -q tests/test_http_rag_workspaces_paging.py
  tests/test_artifact_json_pagination_contract.py
  tests/test_artifact_exact_paging_budget.py` passed **41/41** in 6.41 seconds.
  HTTP workspace pages retained stable IDs/totals and bounded empty/last pages;
  artifact JSON sections honored exact offsets, and oversized or unsafe wire
  projections returned bounded errors/prefixes instead of corrupted pages.
  This is handler/fixture evidence, not exhaustive artifact inventory or
  external-client runtime proof.
- `python -B -m pytest -n 0 -q tests/test_http_readonly_recovery.py` passed
  **18/18** in 45.40 seconds on `public_http_hub` isolated runtime. It covers
  status under unavailable journal, read-only context/RAG/knowledge/artifact/
  evidence/repository routes without journal claims, while mutations retain
  journal requirements. This verifies isolated HTTP behavior under injected
  journal failure, not a live installed journal outage.
- Artifact follow-up command
  `python -B -m pytest -n 0 -q tests/test_artifact_review_bundle_list.py
  tests/test_artifact_projection_contract.py tests/test_artifact_id_hint.py
  tests/test_artifact_ttl_listing.py tests/unit/test_artifact_multi_slice.py
  tests/unit/test_artifact_direct_file_slice.py` completed **41 passed, 1
  skipped** in 7.30 seconds. Listing/cursor/TTL, bounded projections, copy
  hints, multi-slice offsets and workspace path containment passed. The
  symlink-escape case skipped because Windows symlink creation lacked privilege;
  symlink-specific runtime rejection remains unverified on this host.
- One current live read-only `local_ai_artifact(action="list")` call returned
  `success=true` and 20 metadata rows. Response exposed no total or continuation
  cursor, so this call proves bounded metadata listing only, not a complete
  inventory. No unrelated review artifact payload was opened.
- Evidence command `python -B -m pytest -n 0 -q tests/test_evidence_contract.py
  tests/test_evidence_contract_root_snapshot.py tests/unit/test_evidence_merge.py
  tests/unit/test_evidence_edge_cases.py tests/unit/test_evidence_batch.py`
  completed **43 passed, 1 skipped** in 2.84 seconds. Provenance/root scope,
  atomic batch persistence, stale evidence, merge lineage, corruption
  redaction, and path containment passed. Symlink retarget test skipped because
  this Windows host could not create the required file symlink.
- `python -B -m pytest -n 0 -q tests/test_diagnostics_real_http_export.py
  tests/test_audit_output_artifact_roundtrip.py
  tests/test_release_snapshot_diagnostics.py` passed **7/7** in 2.34 seconds.
  Isolated HTTP export produced an encrypted, redacted installation archive
  without another project's private source; audit output survived compaction
  and paged reads, while incomplete capture did not publish a complete pointer.
  Release snapshot checks covered strict named status and blocking stages.
  No installed diagnostics export was performed.
- `python -B -m pytest -n 0 -q tests/test_async_coordination_reliability.py
  tests/test_async_job_corrupt_result_regression.py
  tests/unit/test_async_job_replay_policy.py` passed **20/20** in 5.09 seconds.
  Isolated cases cover unknown-outcome no-replay, stale completion cleanup,
  stuck-job reclamation, corrupt stored results, and lease ownership. This
  validates local recovery policy under injected failures, not real provider
  or network interruption.
- `python -B -m pytest -n 0 -q tests/test_preprocess_single_pass_ingest.py
  tests/test_preprocess_full_code_index.py
  tests/test_preprocess_root_content_freshness.py
  tests/test_preprocess_project_availability_projection.py` passed **25/25**
  in 9.13 seconds. Temporary projects covered one-pass reads/AST deferral,
  cache invalidation, bounded full Code Index steps, late-symbol coverage,
  per-file budget fairness, same-stat source freshness and missing checkout
  projection. No live registered-root inventory or model enrichment was run.
- `python -B -m pytest -n 0 -q tests/test_mcp_coord_operation_acceptance.py`
  passed **142/142** in 14.67 seconds. Backend-double cases cover plan/task
  retrieval and mutations, checkpoint schema/CAS, memory and negative
  knowledge, leases, blackboard, pubsub, swarms, receipts, budgets, and
  retired/schema-gap action rejection. This proves MCP forwarding and response
  contracts, not actual shared live task state or cross-process coordination.
- `python -B -m pytest -n 0 -q tests/test_work_orchestrator.py` passed
  **149/149** in 146.17 seconds. Isolated cases cover work-order inventory and
  submit, permission/validation boundaries, model-output uncertainty, edit and
  validation retries, deadline/cancellation propagation, rollback, scoped
  review receipts, worker lifecycle, HTTP dispatch and stale receipt rejection.
  Model/backend outputs are simulated; no live bounded-work submission or
  arbitrary-repository result quality was tested.
- A fresh read-only `local_ai_status(detail="brief")` call returned Hub 8.2.1
  online, Ollama online, `active_model=null`, hardware profile `high`, nominal
  VRAM pressure, and `gpu_admission_state=background_lease`. VRAM telemetry was
  stale with a sample pending. Thirteen capabilities were advertised available
  with grey qualification state. This is readiness metadata only; no inference
  or physical device placement was attempted.
- `python -B -m pytest -n 0 -q tests/test_mcp_task_memory_adoption_wire.py`
  first exposed 11 child-start failures; preserved child stderr identified an
  unclosed `try` in the dirty `mcp_accounting.py` change, not an MCP transport
  defect. After removing the redundant wrapper, the same serial module passed
  **42/42 in 145.52 seconds**. The tests use temporary repositories, local
  fake HTTP, and real stdio child processes; they do not prove installed-Hub
  behavior or shared live task state.
- `cargo test --manifest-path desktop/Cargo.toml installed_model_facts_remain_visible_with_four_or_more_results`
  passed **1/1 in 0.17 seconds**. Four synthetic installed model rows preserve
  names, 8.00 GiB on-disk size, 8192-token context and Ollama runtime/backend
  labels in English/Czech at 390px and 1200px. The test does not query Ollama;
  live inventory, packaged desktop behavior and actual model metadata remain
  unverified by this case.
- Four focused isolated task-context tests passed **4/4 in 5.74 seconds**:
  canonical Git-backed confirmed-memory publication/read without a local
  projection, task/branch filtering, root/task/session scope enforcement, and
  stale-memory exclusion after a repository revision change. No installed Hub
  `context_compile` request or model reasoning was run; live task-bound
  semantic execution remains unverified.
- Broad serial HTTP-fast evidence: **4,270 passed, 1 failed, 6 skipped,
  24,243 deselected, 6 subtests passed** in 31:46, exit 1; one
  `StarletteDeprecationWarning`. Sole failure:
  `test_telemetry_report_caps_high_cardinality_groups` (`latest-use` missing
  from `by_model`). Exact node passed once before and once after adding an
  explicit durable-flush assertion; it did not reproduce the broad-only failure.
  Cause remains unconfirmed, no telemetry source change was made, and no broad
  rerun followed. The test now exposes flush timing/status instead of silently
  querying potentially undrained telemetry.
- A later live readiness snapshot reported Hub 8.2.1 and Ollama online,
  `active_model=null`, hardware profile `high`, GPU admission available, and
  nominal VRAM pressure. Telemetry was available and fresh (`stale=false`,
  `sampling=false`); 13 capabilities were advertised available but had grey
  qualification. This does not prove inference, model quality, or physical
  device placement.
- The latest `local_ai_status(detail="brief")` response (`req_87ce3014e3e3`)
  was explicitly stale and degraded (`status_age_ms=31726`, `terminal=false`,
  `retryable=true`) despite reporting `active_model=mimo-v2.6:9b-q4_K_M`, GPU
  admission available, nominal VRAM, and fresh VRAM telemetry. Treat the
  active-model field as unconfirmed; the identical status request was not
  repeated.
- `python -B -m pytest -n 0 -q tests/unit/test_rag_embedding_outcomes.py
  tests/test_rag_search_deadlines.py` passed **61/61 in 4.52 seconds**.
  Isolated fixtures cover ambiguous embedding outcomes, refusal to publish or
  repeat unconfirmed work, FTS/semantic deadlines, cancellation, and lexical
  fallback outcome preservation. Live RAG data, model retrieval quality,
  cross-process cancellation, and device placement remain unverified.
- `python -B -m pytest -n 0 -q tests/test_rag_quality_contract.py` passed
  **32 tests, 1 skipped in 9.11 seconds**. Temporary stores cover embedding
  failure fallback, deterministic ties, bounded metadata, reranker fallback,
  and relevance fixtures. The skipped case requires `RAG_BENCHMARK=1`, so live
  retrieval latency and memory use were not measured; no live corpus was read.
- `python -B -m pytest -n 0 -q tests/test_t11_rag_ingestion_contract.py -k
  "mcp_rag_ingest or diagram_ingest or document_ingest"` passed **26 tests**;
  28 were deselected, 14.22 seconds. Temporary fixtures cover explicit MCP
  ingest inputs, document/diagram size bounds, path identity, and publish
  failures. No live RAG index or user file was read or modified.
- Live artifact pagination found a metadata mismatch: `local_ai_artifact.list`
  reported `size_bytes=0` for a non-empty text review artifact; `get` reported
  4,962 characters and returned bounded pages, and `slice` returned the
  requested offsets. Fixed `ArtifactStore.list()` to fall back to SQLite
  UTF-8 byte length when stored size is null/zero, preserving nonzero binary
  sizes. `tests/test_artifact_ttl_listing.py` passed **1/1**; the serial TTL,
  review-bundle list, and binary-artifact cohort passed **50/50 in 9.74s**.
  The live installed Hub was not restarted, so post-fix live metadata remains
  unverified.
- Read-only `local_ai_coord(action="leases")` returned two active path leases
  for `src/local_ai_hub/project_identity.py` and `tests/test_project_identity.py`
  (`req_0cf4649f05f9`). These paths remain untouched. Read-only
  `gpu_reservation_status` returned `reservation_present=false`, `state=free`,
  and no blocking capacity leases (`req_de2c3c59ad9d`). This does not prove a
  model is active or authorize inference; no reservation was changed.
- Read-only `local_ai_task(action="evaluation_report", evaluation_days=7)`
  returned a complete, non-truncated report (`req_a7880d81aab4`). Window held
  100,006 events and 408 inference events, but both evaluation cohorts had
  zero records/tests and zero quality evaluations, with `matched_tasks=0` and
  gate verdict `hold` (`insufficient_evidence`). This verifies aggregate
  reporting only; recorded inference events do not prove successful inference,
  quality, or device placement.
- Live `local_ai_coord(action="task_list", query="Local AI Hub", status="active",
  limit=1, response_profile="compact")` returned one `active` task with
  explicit paging metadata (`req_82f233f1cb1b`). Minimal profile omitted task
  rows, so compact profile was needed for evidence. A prior `status="in_progress"`
  query did not match the project's status vocabulary; that result was caller
  misuse, not an established filter defect. `python -B -m pytest -n 0 -q
  tests/test_mcp_coord_operation_acceptance.py -k task_list` passed **2/2**
  (140 deselected, 4.06s), covering status/owner/query and pagination forwarding.
- `python -B -m pytest -n 0 -q tests/test_desktop_evaluation_report.py
  tests/test_operational_mode_http.py -k "evaluation or safe_agent_api_reads"`
  passed **16/16 in 1.27 seconds** (34 deselected). Fixtures verify report
  window capping, incomplete/unavailable states, and evaluation HTTP dispatch
  through the maintenance/gaming operational-mode gate. They do not populate
  matched evaluation cohorts or prove live inference quality.
- Read-only source trace found `preprocess_status.py:899` emits `last_error`
  alongside `last_error_short`. Desktop `records.rs:936` uses raw `last_error`
  to classify error when status is absent; `records.rs:971` uses it as final
  visible detail fallback after `last_error_short` and `active_detail`. This
  is a real consumer dependency on field presence and potentially raw text;
  sanitization/removal needs a coordinated UI contract. No source was changed
  here, so path-bearing error rendering remains unverified.
- `cargo test --manifest-path desktop/Cargo.toml
  records::tests::project_state_preserves_preprocessing_status_priority -- --exact`
  passed **1/1**. Existing desktop fixture confirms a recovered project does
  not display retained historical errors. It does not test path-bearing text
  in an active error detail, so it does not close the privacy gap above.
- Live `local_ai_repo(action="profile", root="%USERPROFILE%\\.local-ai-hub")`
  returned language, manifest, available-tool, CI, and suggested-command
  inventory (`req_52f82ab2f542`). This verifies the profile route only;
  suggested pytest, Ruff, mypy, Cargo, and dotnet commands were not run and do
  not count as validation evidence.
- Live `local_ai_artifact(action="source")` returned the requested document
  range 1–6 over two pages, preserving one `file_sha256` and finishing with
  `next_offset=null`. `complete=false` reflected a
  bounded range rather than the whole 570-line file. The serial source-slice
  cohort passed **23 tests, 2 skipped in 4.58s**; both skips require host
  symlink creation, denied on Windows with `WinError 1314`. Root/path and hash
  paging are covered; symlink escape behavior remains unverified on this host.
- Current live `local_ai_rag(action="list")` reported **44 workspaces**.
  `limit=10` with a 768-token response budget returned only 2 entries and
  `truncated=true`; reducing page size to 2 returned complete pages at offsets
  0 and 2, each with two unique entries and the same total. This verifies
  small-budget pagination for these pages, not complete enumeration of all 44
  workspaces or any workspace contents.
- `python -B -m pytest -n 0 -q tests/test_t11_rag_ingestion_contract.py -k
  "docset_rejects_empty_names or mcp_rag_ingest_requires_explicit_input"`
  passed **3/3** (51 deselected, 3.48s). Fixtures verify empty docset names
  and missing explicit ingest input are rejected before indexing/search
  backend calls. They do not prove successful live docset indexing/search.
- `python -B -m pytest -n 0 -q tests/test_rag_work_operation_acceptance.py`
  passed **16/16 in 3.90 seconds**. Mock backend cases cover successful and
  rejected RAG index/search/docset/ingest routing and bounded-work
  submit/status/wait/get forwarding, including closed scope and timeout fields.
  No live work job was submitted or consumed; actual local worker output,
  repository mutation, review, rollback, and job lifecycle remain unverified.
- `python -B -m pytest -n 0 -q tests/test_work_orchestrator.py -k
  "missing_scoped_review or validation_failure_uses_bounded_repair or
  cancel_after_receipt_collection or continuation_rejects_unknown_outcome"`
  passed **4/4** (145 deselected, 15.01s). Fixtures verify patch retention when
  scoped review is absent, bounded repair after validation failure, receipt
  preservation plus rollback on cancellation, and no mutation after an
  unknown continuation outcome. These are isolated state-machine checks; no
  real bounded-work job or provider was run.
- Bounded-work schema checks passed **3/3** in
  `tests/test_operation_contracts.py` (123 deselected); `tests/test_feature_surface_parity.py`
  passed **9/9 in 6.15 seconds**. These verify canonical input names,
  action-specific required fields, response-budget bounds, and tool/action
  exposure parity across feature gates. No live submit was attempted and no
  worker lifecycle evidence was added.
- `python -B -m pytest -n 0 -q tests/test_mcp_coord_operation_acceptance.py -k
  "local_ai_coord_task_get or local_ai_coord_task_checkpoint or
  task_checkpoint_rejects or local_ai_coord_task_transition or
  local_ai_coord_task_complete or local_ai_coord_task_rollback"` passed
  **13/13** (129 deselected, 10.85s). Mock/temporary backends verify task get,
  canonical checkpoint payload, transitions, completion, rollback, and invalid
  input rejection. This proves MCP forwarding and local state contracts, not
  current shared Agent OS task state or cross-process recovery.
- `python -B -m pytest -n 0 -q tests/test_mcp_coord_operation_acceptance.py -k
  "memory_find or memory_get or negative_knowledge_find or
  negative_knowledge_preview"` passed **9/9** (133 deselected, 5.05s).
  Mocked routes verify scoped memory lookup/read and negative-knowledge query
  and preview serialization. No live durable memory or incident record was
  mutated; shared-state visibility and cross-process persistence remain open.
- A live `pubsub_poll` probe used unsupported `cursor`; the Hub returned
  terminal 400 with allowed fields `after_seq`/`after_ts`. No poll occurred and
  no message was read. Corrected read-only call on a unique empty topic with
  `after_seq=0`, `limit=1` succeeded (`req_7e07a5f396de`): `count=0`, cursor 0,
  `durable=true`, `has_gap=false`, `has_more=false`. Source and fixture
  inspection confirmed canonical forwarding;
  `python -B -m pytest -n 0 -q
  tests/test_mcp_coord_operation_acceptance.py -k pubsub_poll` passed **1/1**
  (141 deselected, 3.52s). Existing-message delivery and cross-process replay
  remain unverified.
- `python -B -m pytest -n 0 -q tests/unit/test_pubsub_bounded_lifecycle.py
  tests/unit/test_coord_board_pubsub_canonical_inputs.py` passed **49/49 in
  6.04 seconds**. In-memory/local fixtures cover canonical sequence/timestamp
  filters, bounded pages, durable replay, stale cursor gaps and falsey-message
  preservation. They do not prove cross-process live delivery or consumer
  acknowledgement behavior.
- Lease lifecycle fixtures passed **9/9** in the MCP coordinator selection
  (138 deselected, 4.55s) and **5/5 in 3.34s** in
  `tests/unit/test_lease_check_path.py` plus
  `tests/unit/test_lease_drive_relative_root.py`. They cover claim/list/renew/
  release forwarding, root filtering, TTL expiry, writer conflict projection,
  and drive-relative root rejection. These use mock/temporary stores; no live
  lease was claimed, renewed, or released.
- `python -B -m pytest -n 0 -q tests/test_mcp_coord_operation_acceptance.py -k
  "blackboard_get or retired_global_blackboard_list"` passed **2/2**
  (140 deselected, 4.29s). Fixtures verify root-bound board/section forwarding
  and rejection of the retired global list. No live board was queried because
  no current board identity was established; historical IDs were not reused.

## Update — 2026-12-22 post-window read-only probes

- After the operator released the measurement window, one live readiness call
  reported Hub 8.2.1 and Ollama online, no active model, `degraded=false`,
  `gpu_admission_state=external_reservation`, and `vram_pressure=unknown`.
  The response was truncated. This snapshot does not establish that the
  external reservation is idle or that GPU capacity is available. No inference,
  benchmark, restart, or installation was attempted.
- `local_ai_repo(action="map")` succeeded (`req_ee7ab8f823cf`) but was
  truncated: 3,773 indexed files, with 3,084 `.py`, 397 `.md`, and 119 `.rs`.
  Its symbol sample came from `.local-ai-hub-superpowers/skills/...`; this
  prevents treating the sample or map response as an exhaustive source map.
  Scoped `memory_find` succeeded (`req_b6c711fe9783`) with no records.
- `local_ai_rag(action="list", limit=3, offset=0)` first rejected `root` with
  terminal 400 because `root` is not accepted for `list`; corrected call without
  `root` succeeded (`req_cbaca214b1ac`), returning page 0 of 44 workspaces.
  This verifies one bounded metadata page, not RAG indexing, retrieval quality,
  or all workspace pages.
- `local_ai_artifact(action="list")` succeeded (`req_ade4851b1032`) and
  returned three entries with sizes 6,176, 4,962, and 5,254 bytes. The response
  was marked truncated under the 800-token cap. This demonstrates nonzero live
  sizes for three current text-review samples, but does not tie the 4,962-byte
  row to the historically affected artifact ID or establish a complete list.
- `local_ai_coord(action="leases")` succeeded (`req_f48b1bbd78b8`) without
  returning lease details. `task_list` likewise succeeded
  (`req_992b30c268eb`) without visible task rows. These prove endpoint response
  only; inventory completeness and underlying shared state remain unverified.
  `client_status` returned generic MCP client metadata, including advisory
  support level and integrated `AGENTS.md` instructions; it did not prove
  hooks, token accounting, or goal-system support (reported absent).
- Corrected read-only Repo Search used `search_mode="lexical"`. Offset 0
  succeeded (`req_8330b8b3e882`) with one result and `has_more=true`; offset 1
  succeeded (`req_071acf221b54`) with one result and `has_more=false`. Both
  responses were marked truncated under the 900-token cap. This proves a
  two-page route roundtrip, not complete result text or relevance quality.
- `local_ai_artifact(action="source")` returned lines 1–3 of this report with
  `complete=true`, `truncated=false`, and file SHA-256
  `6af375b704dcaee34f16f0f9fed41012f4c74e5dc37ebdfdf89a45de40716799` at the
  time of retrieval. The report had 652 lines; its header still explicitly
  marks the overall audit partial.
- These probes were read-only. No source or runtime code changed. User-reported
  `/live` scheduler degradation/timeout remains unresolved; its state is
  unknown, not zero. GPU/VRAM placement, inference quality, remaining action
  families, installed package parity, mutation flows, and full practical
  coverage remain open.
- `local_ai_coord(action="plan_list")` page 0 (`req_0cd755e13f04`) and page 1
  (`req_1d57adb071ea`) both succeeded. The first advertised `next_offset=1`;
  the second advertised `next_offset=2` and `has_more=true`. This verifies a
  live continuation roundtrip only; `partial=true` remained, so plan inventory
  completeness is not established.
- `local_ai_coord(action="plan_validate")` succeeded
  (`req_19c2ff2527c9`) for the plan returned by page 0: `valid=true`, with
  `file_revision=a4fb1f7e9bbb70931ae8e34110e41f4fa4b52374c29f3c074ab6df5cd0b1ceaf`.
  This proves one current plan's schema/state validation, not validity of the
  remaining plans or completion of their tasks.
- `local_ai_coord(action="plan_get")` returned terminal
  `truncated=true`/`Plan response incomplete.` at a 600-token response cap.
  The hinted bounded `local_ai_artifact(action="source")` read
  returned stable file SHA `a4fb1f7e9bbb70931ae8e34110e41f4fa4b52374c29f3c074ab6df5cd0b1ceaf`;
  slices at offsets 0, 237, and 474 retained that identity; offset 237 returned
  next offset 474. The last response covered lines 11–16 of a 54-line file and
  had no further offset. This verifies bounded hash-fenced slices only; full
  plan source retrieval remains incomplete.
- `local_ai_task(action="evaluation_report", evaluation_days=7)` succeeded
  (`req_4f0a1af6f6ef`) with a complete, non-truncated report over a 100,000-event
  window containing 386 inference events. The evaluation gate was `hold` with
  `insufficient_matched_tasks`: 0 matched tasks and 0 quality/tests evaluated
  in both cohorts. Reporting works; this supplies no measured task quality and
  no inference was run by this probe.
- `local_ai_coord(action="swarm_list")` succeeded
  (`req_512241d50a1b`) with `complete=true`, `total=0`, and no continuation.
  This verifies the empty-list path only; no swarm was created, and no active
  swarm lifecycle was exercised.
- `local_ai_coord(action="pubsub_poll")` on a unique empty topic succeeded
  (`req_861436314260`): `durable=true`, `replay_available=true`, `count=0`,
  `has_gap=false`, and cursor stayed 0. No message was published or consumed.
  Existing-message replay and consumer acknowledgement remain unverified.
- Scoped `negative_knowledge_find` for `RAG reranker deadline timeout`
  succeeded (`req_13fef4b1559b`) with empty incident and negative-knowledge
  arrays. No matching stored workaround was found for this query.
- `local_ai_repo(action="profile")` succeeded (`req_96fa71fc0979`) and
  projected Python, Rust, JavaScript, CI/manifests, and suggested validation
  commands. Its response was truncated at the 800-token cap; this is descriptive
  metadata, not proof those commands pass or the index is exhaustive.
- Focused serial regression selection passed **17/17 in 8.21s**. It covered
  artifact TTL/UTF-8 listing, empty task-list projection, truthful plan-list
  pages, complete/incomplete plan-get projection, task-list scope rejection,
  pubsub poll forwarding, swarm-list forwarding, and scoped memory-find
  forwarding. These use fixtures/mocks; they do not prove live persistence or
  cross-process delivery. Exact command:
  `python -B -m pytest -n 0 -q tests/test_artifact_ttl_listing.py tests/test_task_list_empty_projection.py tests/test_repo_plan_api_regressions.py::test_public_plan_list_returns_truthful_pages tests/test_mcp_coord_operation_acceptance.py::test_plan_get_returns_revision_bound_summary_when_projection_is_partial tests/test_mcp_coord_operation_acceptance.py::test_plan_get_wire_complete_result_preserves_plan_and_revision tests/test_mcp_coord_operation_acceptance.py::test_local_ai_coord_plan_list_rejects_host_injected_acceptance_criteria tests/test_mcp_coord_operation_acceptance.py::test_local_ai_coord_pubsub_poll_forwards_topic_and_cursor tests/test_mcp_coord_operation_acceptance.py::test_local_ai_coord_swarm_list_forwards_state_filter tests/test_mcp_coord_operation_acceptance.py::test_local_ai_coord_memory_find_forwards_query_and_scope`.
- `local_ai_rag(action="list", limit=3, offset=3)` succeeded
  (`req_5e2c459f8ff3`), returned three different entries and `total=44`. This
  verifies a second page only; the full workspace inventory remains unchecked.
- `local_ai_repo(action="code_index", query="local_ai_status", limit=1)`
  ended with terminal transport failure (`req_bf5e04cb9e32`,
  `outcome_unknown=true`, `retryable=false`). No result was received, so code
  index output/coverage is unknown; the request was not repeated and no
  fallback was used.
- After that unknown live outcome, isolated
  `python -B -m pytest -n 0 -q tests/test_code_index_empty_state.py` passed
  **1/1 in 4.82s**. A temporary store distinguishes no matches in an empty index
  from no matches with indexed files. This does not resolve the live request or
  establish current repository index coverage.
- `python -B -m pytest -n 0 -q tests/test_mcp_repo_source_range.py` passed
  **8/8 in 4.20s**. Fixtures cover line/character bounds, continuation offsets,
  literal windows, and no model dispatch for exact source reads. This proves
  local source-range contracts, not cross-process installed-service parity.
- A scoped `local_ai_repo(action="git_status", path="docs/PRACTICAL_FUNCTION_VERIFICATION.md")`
  request returned 503 `read request unavailable after bounded transport
  recovery` (`req_67035d483297`, `terminal=false`, `retryable=true`). It was not
  retried and no native fallback was used; live Git status via Hub remains
  unverified under current transport conditions.
- Fixture-only `local_ai_work` read-path checks passed **3/3 in 4.26s**:
  status identity forwarding, bounded wait timeout/transport margin, and get
  projection options. No work order was submitted; live status/get/wait remain
  unverified because no current work ID exists.
- After the live code-index transport outcome, the isolated
  `test_mcp_transport_metadata_keeps_deterministic_reads_light` check passed
  **1/1 in 4.06s**. It classifies repo `code_index` as non-heavy transport work;
  this does not establish that the current live endpoint responds or has
  indexed files.
- After these report additions, `python -B tools/check_docs.py` passed:
  134 maintained Markdown files, 0 errors. The checker includes this
  untracked audit report; it does not validate runtime behavior.

### RAG timeout and embedding outcome fixtures (2026-12-22)

- `python -B -m pytest -n 0 -q tests/test_rag_search_deadlines.py tests/unit/test_rag_embedding_outcomes.py` passed **61/61 in 4.64s**. Fixtures cover bounded FTS/semantic deadlines, lexical fallback, cancellation, uncertain outcomes that must not be repeated, embedding publication/retry rules, and chunk splitting before embedding.
- These are local deterministic fixtures. No live RAG search, embedding call, or inference ran; the Hub still reported an external GPU reservation and unknown VRAM pressure, and prior live reranker transport evidence was not safe to repeat.

### Artifact paging and diagnostics fixtures (2026-12-22)

- `python -B -m pytest -n 0 -q tests/test_artifact_exact_paging_budget.py tests/test_artifact_review_bundle_list.py tests/test_agent_diagnostic_surface.py tests/test_diagnostics_http_roundtrip.py` passed **81/81 in 8.58s**. Fixtures cover exact artifact paging and identity, bounded review-bundle listing, opt-in diagnostic projection/privacy, and diagnostics HTTP export roundtrip.
- These checks exercise local handlers and temporary stores. They do not prove installed desktop export/import, cross-process artifact persistence, or diagnostic toggle state on the running host.
- After the RAG, artifact, and diagnostic fixture additions, `python -B tools/check_docs.py` passed: 134 maintained Markdown files, 0 errors.

### Async coordination reliability fixtures (2026-12-22)

- `python -B -m pytest -n 0 -q tests/test_async_coordination_reliability.py` passed **11/11 in 4.86s**. Fixtures cover unknown execution outcomes without replay, retry cleanup, stuck-job reclamation, mutation authorization, context delta reuse, Windows root normalization, lease ownership, and blackboard busy retry behavior.
- Temporary-store and mocked-handler evidence only; live async recovery, lease contention across processes, and real job execution remain unverified.
- Final documentation check after this addition: `python -B tools/check_docs.py` passed, 134 maintained Markdown files and 0 errors.

### Bounded work recovery and current Hub inventory (2026-12-22)

- `python -B -m pytest -n 0 -q tests/test_local_work_context.py tests/test_bounded_work_recovery_phase.py tests/test_batch_recovery_artifact.py` passed **56/56 in 101.01s**. These local fixtures cover work context, bounded recovery phases, and batch recovery artifact behavior; real queued work and cross-process recovery remain unverified.
- Current `local_ai_coord(action="plan_list", root, limit=3, offset=0)` succeeded (`req_6ecc1f9d6795`) and returned the active `Pre-checked FP4 capability catalog` plan (`plan_382d8377f040`, revision `a4fb1f7e9bbb70931ae8e34110e41f4fa4b52374c29f3c074ab6df5cd0b1ceaf`), but `partial=true`, `complete=false`, `has_more=true`, and `truncated=true`. This does not establish a complete plan inventory. No plan mutation was made.
- Current `local_ai_repo(action="map", root)` ended terminally with `outcome_unknown=true`, `retryable=false` (`req_b2ffcb59e03d`). No native fallback or retry was used; current map coverage remains unknown.
- Documentation check after these additions: `python -B tools/check_docs.py` passed, 134 maintained Markdown files and 0 errors.

### Supervisor runtime health hysteresis (2026-12-22)

- The active plan `plan_3a1fdfc49ddf` (`task_endpoint_reliability_audit`, revision `b9a407411c16f689ac97d4f2489692694b2c4ef7ef0d521a41d89f972f640e37`) calls for child health hysteresis tests and states in its blocker that successful-ready recovery/grace tests are absent. Current source inspection found those exact tests already present in `tests/test_supervisor_interruptible_waits.py`.
- `python -B -m pytest -n 0 -q tests/test_supervisor_interruptible_waits.py::test_transient_runtime_health_failure_recovers_without_recycling tests/test_supervisor_interruptible_waits.py::test_persistent_runtime_health_failure_recycles_exactly_once` passed **2/2 in 2.88s**. The first proves a single transient probe failure recovers without recycling; the second proves persistent failure crosses the configured grace and causes one recycle.
- This resolves the deterministic fixture-coverage gap only. It does not establish current installed-child behavior or attribute live restart events. The plan's blocker is stale for these two tests; it still names unresolved live logs/runtime identity. No plan mutation was made.
- `local_ai_repo(action="search", query="child runtime health failure unhealthy_grace recovery hysteresis tests")` ended terminally with `outcome_unknown=true`, `retryable=false` (`req_aaaf166ef330`). One bounded native source/test inspection followed; the request was not repeated.
- Current `local_ai_coord(action="plan_list", offset=1)` and offset=2 returned plans `plan_39c6482fb93b` and `plan_3a1fdfc49ddf`; both pages still reported `partial=true`/`has_more=true`. `plan_get` for `plan_3a1fdfc49ddf` succeeded complete (`req_f737a50e53e7`) with the revision above.
- Documentation check after this addition: `python -B tools/check_docs.py` passed, 134 maintained Markdown files and 0 errors.

### Live indexing and install boundary snapshot (2026-12-22 16:57 UTC)

- Read-only `state/preprocess.sqlite3` query found **63 registered roots**: **37 complete, 8 error, 4 queued, 5 running, 9 waiting**. The Local AI Hub root advanced to generation 40, phase `diagnostics`; the earlier source scan showed 3,774/3,774 source files but incomplete code-index coverage, 3,513/3,774 RAG chunked files, 237,208 chunks, 2 read-uncertain files, 3,727 pending file-card enrichments, and 0 content-ready projects. Indexing is still incomplete.
- Five errored roots carry an explicit unknown project/module-generation outcome. Three other errored registrations point to absent historical Scan2Cad worktree roots. No unknown operation was replayed and no absent root was unregistered.
- Full suite process PID 9748 (`python -B -m pytest --run-all -n 0 -q`, started 16:07 local) was still live at this snapshot; no terminal summary is available, so it is not counted as a pass. Hub server PID 2704 and desktop PID 34472 were also live.
- Installed desktop remained at `%USERPROFILE%\.local-ai-hub\bin\desktop\8.2.1\local-ai-hub-desktop.exe`, SHA-256 `0E521A4CAD9069C5F9B7B5C06B81462BA38FA6609CF6E384544EA56F427142D9`. No installation, autostart, or restart change occurred.
- Source review confirms ordinary configured generation has a test for an empty task qualification manifest, while the separate evaluated capability matrix still reports qualified routes only from qualification and host evidence. This proves neither every model role is qualification-free nor live model inference; installed desktop E2E and real AI-route execution remain open.

### Artifact isolation and batch transaction fixtures (2026-12-22)

- `python -B -m pytest -n 0 -q tests/test_artifact_tenant_isolation.py tests/test_artifact_batch_transaction.py tests/test_artifact_json_pagination_contract.py` passed **7/7 in 0.92s**. Fixtures cover artifact tenant isolation, batch transaction rollback/commit behavior, and paged JSON projection.
- These are local temporary-store contracts; no live cross-process tenant or storage backend test was run.
- Documentation check after this addition: `python -B tools/check_docs.py` passed, 134 maintained Markdown files and 0 errors.

### Supervisor and HTTP recovery fixture cohort (2026-12-22)

- `python -B -m pytest -n 0 -q tests/test_supervisor_interruptible_waits.py tests/test_http_readonly_recovery.py tests/test_http_configured_work_capability.py` passed **29/29 in 57.79s**. Fixtures cover supervisor lifecycle/interruptible waits, startup and runtime health grace, read-only HTTP recovery behavior, and configured bounded-work capability projections.
- These tests use fake children and HTTP clients. They do not prove installed supervisor behavior or the running Hub's current endpoint status.
- Documentation check after this addition: `python -B tools/check_docs.py` passed, 134 maintained Markdown files and 0 errors.

### Live artifact source slice after report updates (2026-12-22)

- `local_ai_artifact(action="source")` read bounded report ranges and paged them using the server-provided offsets. The source SHA `12fb23c056f04fc6cab85904e2459971aca3a5c84bd91d59852a3e6b40d67ead` matched the local file at retrieval time (823 lines). The tail range continued from offset 0 to 350 and then returned no next offset. The API marked each range `partial=true`/`truncated=true`; this verifies bounded slice and continuation behavior only, not whole-report retrieval or source/report correctness beyond the requested slices.
- Documentation check after this addition: `python -B tools/check_docs.py` passed, 134 maintained Markdown files and 0 errors.

### Existing audit plan validation (2026-12-22)

- `local_ai_coord(action="plan_validate", plan_id="plan_3a1fdfc49ddf")` succeeded (`req_2a364626762e`): `valid=true`, revision `b9a407411c16f689ac97d4f2489692694b2c4ef7ef0d521a41d89f972f640e37`.
- `local_ai_coord(action="plan_board_view", plan_id="plan_3a1fdfc49ddf", query="task_endpoint_reliability_audit")` succeeded complete (`req_be93614cd82c`) and confirmed the existing task is `in_progress` in verification phase. Its stored next action and blocker still say the transient recovery/grace tests are missing, contradicting the current two passing tests above. The plan was not edited; live runtime identity/attribution is still unresolved.
- The current `plan_list` continuation reached offset 19 and every page through that offset still reported `has_more=true`/`partial=true`. A complete plan inventory has not been established.
- Documentation check after this addition: `python -B tools/check_docs.py` passed, 134 maintained Markdown files and 0 errors.

### Artifact identity, projection, and expiry fixtures (2026-12-22)

- `python -B -m pytest -n 0 -q tests/test_artifact_id_hint.py tests/test_artifact_projection_contract.py tests/test_artifact_ttl_listing.py` passed **15/15 in 4.69s**. Fixtures cover artifact ID-hint resolution, bounded projection shape, and TTL listing/expiry behavior.
- These local tests do not establish live artifact ownership across principals or installed storage retention timing.
- Documentation check after this addition: `python -B tools/check_docs.py` passed, 134 maintained Markdown files and 0 errors.

### MCP context and budget recovery fixtures (2026-12-22)

- `python -B -m pytest -n 0 -q tests/test_mcp_context_budget_recovery.py` passed **26/26 in 4.30s**. Fixtures cover context rejection recovery, preserving source failures, mutation acknowledgement-budget preflight, and endpoint-spec projection under explicit response budgets.
- These are mocked/local contracts; live task-bound semantic context remains unverified, and a prior live request was not replayed after its unknown outcome.
- Documentation check after this addition: `python -B tools/check_docs.py` passed, 134 maintained Markdown files and 0 errors.

### MCP coordination operation acceptance suite (2026-12-22)

- `python -B -m pytest -n 0 -q tests/test_mcp_coord_operation_acceptance.py` passed **142/142 in 14.33s**. This expands earlier selected cases to the whole module, covering plan/task contract validation, bounded task and plan projections, memory and pubsub forwarding, lease and operation authorization, and error/partial-result envelopes.
- The module uses local fakes and temporary stores; it does not prove connected multi-process coordination or live mutation safety.
- Documentation check after this addition: `python -B tools/check_docs.py` passed, 134 maintained Markdown files and 0 errors.

### MCP contract dispatch suite (2026-12-22)

- `python -B -m pytest -n 0 -q tests/test_mcp_contract_dispatch.py` passed **30/30 in 8.12s**. Fixtures cover deterministic read dispatch, transport metadata and bounded response handling across MCP action families.
- This confirms in-process contract dispatch only; connected adapter parity, authenticated principals, and runtime transport health remain separate unverified areas.
- Documentation check after this addition: `python -B tools/check_docs.py` passed, 134 maintained Markdown files and 0 errors.

### MCP repo, RAG ingest contract, and task-scope fixture cohort (2026-12-22)

- `python -B -m pytest -n 0 -q tests/test_mcp_repo_path_hints.py tests/test_mcp_rag_ingest_contract.py tests/test_mcp_task_mode_gate.py tests/test_mcp_task_memory_adoption_wire.py tests/test_mcp_task_batch_projection.py tests/unit/test_mcp_rag_work_action_contract.py tests/unit/test_mcp_task_context_prompt.py tests/unit/test_mcp_task_feature_scopes.py` passed **74/74 in 184.48s**.
- This cohort covers repository path-hint projection, RAG ingest request validation, task mode gates, memory adoption wire shape, batch projection, and task-context/feature scope contracts. Tests are local fixtures; no document was ingested and no model was invoked.
- Documentation check after this addition: `python -B tools/check_docs.py` passed, 134 maintained Markdown files and 0 errors.

### HTTP RAG workspace listing and paging fixtures (2026-12-22)

- `python -B -m pytest -n 0 -q tests/test_http_rag_workspaces_paging.py` passed **14/14 in 2.11s**. Fixtures cover default/explicit page parity, bounded pagination with stable totals, root registration joins, unknown registry failures, empty pages, and invalid pagination parameters.
- These are local HTTP handler fixtures and do not test live semantic search, indexing, or workspace inventory completeness.
- Documentation check after this addition: `python -B tools/check_docs.py` passed, 134 maintained Markdown files and 0 errors.

### Live RAG empty-page projection defect and fix (2026-12-22)

- Live read-only `local_ai_rag(action="list", limit=3, offset=41)` returned the final three workspaces at `total=44`. At `offset=44`, the successful response retained `total=44` but omitted `workspaces` entirely. This disagreed with the HTTP paging contract, which returns `workspaces: []` for an empty page.
- Added a regression assertion to `tests/unit/test_mcp_rag_work_action_contract.py` for preserving an empty `workspaces` array through the MCP wrapper. It failed before the fix: `list_result.get("workspaces")` was `None`.
- Fixed `src/local_ai_hub/mcp_response_compact.py` so an empty RAG workspace page retains `workspaces: []` and any returned `limit`, `offset`, and `total` after generic compaction.
- `python -B -m pytest -n 0 -q tests/unit/test_mcp_rag_work_action_contract.py tests/test_http_rag_workspaces_paging.py tests/test_mcp_response_budget.py` passed **59/59 in 12.52s**. One existing Starlette/httpx deprecation warning remains.
- This fixes and locally verifies source behavior. The connected installed Hub was not restarted or updated, so the live offset-44 response remains evidence of the pre-fix installation; installed parity is unverified.
- Documentation check after this addition: `python -B tools/check_docs.py` passed, 134 maintained Markdown files and 0 errors.

- Follow-up after setting the regression to an explicit minimum `max_response_tokens=128`: the targeted test passed **1/1 in 3.51s**. Re-running the full affected cohort passed **59/59 in 13.18s**, with the same single Starlette/httpx deprecation warning. The empty page and cursor fields therefore survive the minimum accepted MCP response budget in local source.
- Final documentation check after this follow-up: `python -B tools/check_docs.py` passed, 134 maintained Markdown files and 0 errors.

### Live artifact list argument validation (2026-12-22)

- A read-only `local_ai_artifact(action="list", offset=100000)` probe was rejected terminally with HTTP 400 and argument help (`offset` is not accepted for `list`; allowed arguments were `action`, response controls, and `extra_fields`). No retry was made. This confirms strict input validation; it does not provide artifact-list pagination, which remains unsupported by the live action schema.

- Post-fix wire-contract regression: `python -B -m pytest -n 0 -q tests/test_mcp_contract_dispatch.py tests/unit/test_mcp_rag_work_action_contract.py` passed **39/39 in 7.67s**, including the empty RAG page with `max_response_tokens=128`.
- Documentation check after this validation: `python -B tools/check_docs.py` passed, 134 maintained Markdown files and 0 errors.

### Complete live plan inventory pagination (2026-12-22)

- A follow-up `local_ai_coord(action="plan_list", limit=50, response_profile="minimal")` omitted `max_response_tokens` and followed server offsets 0, 7, 16, 25, and 36. Request IDs: `req_2c6037d19875`, `req_7e8d702cb0dc`, `req_5079c92c757e`, `req_3f54fba32d37`, `req_557c29144a95`.
- The pages returned 7, 9, 9, 11, and 9 plans respectively (**45 total**). The final page returned `complete=true`, `partial=false`, `has_more=false`, and `next_offset=null`. This establishes a complete live plan inventory for this run. Earlier small-budget pages were partial but did not indicate a persistent pagination failure.
- The active endpoint reliability plan `plan_3a1fdfc49ddf` was present on page 0. No plan was modified.
- Documentation check after this addition: `python -B tools/check_docs.py` passed, 134 maintained Markdown files and 0 errors.

### Desktop UI read-only observation (2026-12-22)

- Computer Use found one running `Local AI Hub` 8.2.1 desktop window. Its accessibility snapshot showed the Models / Routing & configuration view, `Hub online`, `Operations (3)`, and a `Check service — running` operation. The page labels itself a read-only, redacted snapshot and shows 17 configured model routes. These are visible UI values, not proof of model availability, device placement, or successful inference.
- The snapshot also contained an open “Where do you want to go?” navigation palette and the target window was partly obscured by Unity in the desktop capture. No UI control was clicked and no setting, import, service, or data was changed. Full visual/user-flow validation remains open because the target surface was obscured.
- Documentation check after this addition: `python -B tools/check_docs.py` passed, 134 maintained Markdown files and 0 errors.

### Live bounded-assistance route and model inventory (2026-12-22)

- Fresh `local_ai_status` reported Hub 8.2.1 online, Ollama online, no active model, `degraded=false`, `gpu_admission_state=background_lease`, and `vram_pressure=nominal`. Read-only `ollama list` confirmed installed `qwen2.5-coder:3b` and other local models; no model was pulled.
- The active task tool description included `reason`, but the runtime rejected `action="reason"` with terminal 400 and a live allowed-action list that omitted it. No task started. `assist` validation also confirmed its actual contract: no explicit `delivery` input (sync is the default); `purpose` is a short lowercase label of at most 64 characters; `max_tokens` is 64–512; `classify` requires 2–12 unique labels. Invalid probes were rejected before model dispatch.
- Two high-profile calls using the reasoning route at `max_tokens=64` ended `model_output_truncated` (`req_f8c69f661b2a`, classify; `req_a132681d0248`, summarize). No retry was made. A separate fast-model call (`qwen2.5-coder:3b`) at 64 tokens returned `success=true` but the minimal MCP response omitted `result` and `complete` (`req_e0792b41771f`). A follow-up with standard projection and extra result fields timed out before model dispatch after 30 seconds (`req_d49b7511f7eb`, model_calls=0); it was not repeated.
- A distinct fast-model summarize request with `max_tokens=128`, a 30-second/one-model-call/no-retry execution budget, and standard response projection succeeded (`req_1f37189f06c9`). It returned `complete=true`, summary `Hub is available online.`, source span `Hub online.`, model `qwen2.5-coder:3b`, 1 physical call, 16 output tokens, 0 retries, and `executed_tools=false`.
- Added `test_minimal_assist_projection_keeps_completed_result` to cover local projection with an explicit result. It passed. The full `python -B -m pytest -n 0 -q tests/test_mcp_response_budget.py` cohort passed **37/37 in 12.02s**, with one existing Starlette/httpx deprecation warning. This validates current source projection, not the connected MCP adapter or installed-service parity.
- Documentation check after this addition: `python -B tools/check_docs.py` passed, 134 maintained Markdown files and 0 errors.

### MCP minimal assist result projection defect and fix (2026-12-22)

- The end-to-end wire regression first failed: a successful `/api/assist` fixture with `complete=true` and a structured `result` reached the MCP response as only `{success, advisory_only}` under `response_profile="minimal"`. This reproduced the live fast-model response that omitted its result. The inner `_compact` test alone had missed the final minimal wire projection.
- Fixed `src/local_ai_hub/mcp_instrumentation.py` so the minimal projection for `local_ai_task/action=assist` retains the bounded task result contract: `complete`, `task_kind`, `purpose`, `result`, `model`, and `executed_tools` when supplied.
- `python -B -m pytest -q tests/test_mcp_wire_contract.py::test_real_feature_set_keeps_assist_schema_and_dispatch_independent_of_qualification tests/test_mcp_response_budget.py::test_minimal_assist_projection_keeps_completed_result` passed **2/2**. The wider `python -B -m pytest -q tests/test_mcp_wire_contract.py tests/test_mcp_response_budget.py tests/test_mcp_contract_dispatch.py` passed **81/81 in 14.78s**, with one existing Starlette/httpx deprecation warning.
- No inference was repeated. This verifies the source wire projection with fixtures; the running installed Hub was not restarted or updated, so installed parity and a fresh live post-fix inference remain unverified.

### RAG ingest and work-operation contract cohort (2026-12-22)

- `python -B -m pytest -n 0 -q tests/test_rag_work_operation_acceptance.py tests/test_mcp_rag_ingest_contract.py tests/unit/test_rag_diagram_safe_open.py` passed **31/31 runnable tests in 4.86s**; two platform cases skipped. Coverage includes index/search root and workspace forwarding, explicit docset names, document/diagram ingest arguments, bounded top-k, auto/queued delivery contracts, and diagram safe-open behavior.
- The diagram final-file symlink swap test was skipped because Windows returned `WinError 1314` (symlink privilege unavailable); FIFO nonblocking behavior is POSIX-only and skipped. No live document or diagram was ingested, and these mocked/local contracts do not establish end-to-end live indexing, semantic retrieval quality, or the real bounded-work lifecycle.
- Documentation check after this addition: `python -B tools/check_docs.py` passed, 134 maintained Markdown files and 0 errors.

### RAG retrieval quality, chunking, deadline and freshness cohort (2026-12-22)

- `python -B -m pytest -n 0 -q tests/test_rag_quality_contract.py tests/test_rag_semantic_chunking.py tests/test_rag_search_deadlines.py tests/test_rag_root_freshness.py` passed **71/71 runnable tests in 11.21s**; one opt-in benchmark was skipped because `RAG_BENCHMARK=1` was not enabled.
- These local fixtures cover quality-contract enforcement, semantic chunking, deadline handling and repository-root freshness decisions. They do not measure retrieval quality on an independent corpus or production latency/memory; the skipped benchmark remains unmeasured, and the previous live reranker outcome remains unknown.
- Documentation check after this addition: `python -B tools/check_docs.py` passed, 134 maintained Markdown files and 0 errors.

### Local task evaluation contract cohort (2026-12-22)

- Indexed lookup identified evaluation-route coverage. The follow-up targeted local cohort `python -B -m pytest -n 0 -q tests/unit/test_eval_drift_integrity.py tests/unit/test_service_eval_outcomes.py tests/unit/test_task_canonical_inputs.py` passed **111/111 in 7.05s**.
- These fixtures check `eval_drift` integrity/failure handling, `eval_suite` outcome normalization, and strict canonical inputs/HTTP forwarding for `eval_suite`, `prompt_eval`, and `eval_drift`. No live evaluation or model call was run: current Hub status has stale/unknown VRAM telemetry, and fixture results do not prove live evaluator quality or runtime availability.
- Documentation check after this addition: `python -B tools/check_docs.py` passed, 134 maintained Markdown files and 0 errors.

### HTTP/MCP task transport integration cohort (2026-12-22)

- `python -B -m pytest -n 0 -q tests/test_mcp_http.py tests/test_operational_mode_http.py` passed **101 tests**, skipped **1**, in **26.28s**. Fixtures exercise HTTP task dispatch, cancellation on disconnect, operation isolation, and operational-mode endpoints through the local Starlette test client.
- `tests/test_mcp_http.py:579` skipped the opt-in `LOCAL_AI_TEST_LIVE_MCP_HTTP=1` case. No configured Hub request was made by this cohort, so it does not verify installed transport parity, live transcription, browser, or model-backed task outcomes. One existing Starlette/httpx deprecation warning remains.
- Documentation check after this addition: `python -B tools/check_docs.py` passed, 134 maintained Markdown files and 0 errors.

### Vision service and CPU execution-policy cohort (2026-12-22)

- `python -B -m pytest -n 0 -q tests/test_vision_service.py tests/test_vision_cpu_execution_policy.py` passed **100/100 in 11.08s**. Fixtures exercise vision request/service normalization and execution policy, including CPU fallback controls; no image inference or installed desktop route was invoked.
- Current `local_ai_status` (request `req_29e9a71e6339`) reports Hub 8.2.1 and Ollama online, active model `qwen2.5-coder:3b`, GPU admission available, but VRAM telemetry unavailable/stale with `error=sample_pending`. This is not evidence that vision or another route ran on a GPU.
- A read-only `local_ai_coord(action="task_list", root=..., limit=50)` ended with `terminal=true`, `retryable=false`, `outcome_unknown=true` (`req_012d62d6ddf2`). It was not repeated, and no new task was created because the existing task inventory is unknown.
- Documentation check after this addition: `python -B tools/check_docs.py` passed, 134 maintained Markdown files and 0 errors.

### Auxiliary cold-load deadline test correction (2026-12-22)

- The combined HTTP route/deadline cohort took **546.80s** and reported **122 passed, 1 failed**. The failing case was `test_http_auxiliary_budget_bounds_cold_load[rerank]`: its 300 ms budget returned HTTP 504 before the patched `_ensure_model` seam signaled `started`, while the response carried `cleanup_unconfirmed=true` (the bounded worker had not reached a confirmed terminal state).
- Source inspection confirmed the reranker first waits for bounded executor admission; the worker can therefore be unresolved before cold load begins. The fixture's unconditional `started.is_set()` assertion was too strict for this valid unknown-cleanup state. Updated the assertion to accept either an observed cold-load start or `cleanup_unconfirmed=true`; the existing assertions still require an unresolved/in-progress result and `retryable=false`.
- The isolated `[rerank]` case reproduced the old assertion. After the fixture correction, both `[embed]` and `[rerank]` targeted cases passed **2/2 in 14.90s**. No production service code changed and no inference ran.
- Practical limit: a very short caller deadline can expire after bounded worker admission but before the model-load seam. The caller receives a 504 with unresolved cleanup and must not retry automatically; this does not prove that the reranker cold-loaded or completed. The full 546.80s cohort was not rerun after the focused correction.
- Documentation check after this addition: `python -B tools/check_docs.py` passed, 134 maintained Markdown files and 0 errors.

### Audio task and HTTP route coverage follow-up (2026-12-22)

- `python -B -m pytest -n 0 -q tests/test_missing_and_high_value_features.py` passed **13/13 in 7.65s**. It includes a WAV-backed transcription service fixture with a mocked transcriber and automatic language detection; this does not verify installed Whisper/model quality.
- `python -B -m pytest -n 0 -q tests/unit/test_http_route_coverage.py` passed **7/7 in 0.48s**, checking route inventory/coverage metadata rather than executing every route end-to-end.
- The earlier combined `tests/test_http_route_operation_acceptance.py tests/test_auxiliary_workflow_deadlines.py` run reported **122 passed and 1 reranker cold-load assertion failure** in 546.80s. The isolated embed/rerank pair now passes after the fixture correction documented above; the full slow cohort was not rerun.
- Documentation check after this addition: `python -B tools/check_docs.py` passed, 134 maintained Markdown files and 0 errors.

### Missing registered worktree presentation (2026-12-22 17:11 UTC)

- The three Scan2Cad worktree roots in the live preprocessing database no longer exist on disk. No files or database registrations were changed.
- Source review found `app_status.py` forwards `root_available`; desktop `records::project_state` maps `root_available=false` to `missing`; `project_row` disables Open for missing roots. But `project_priority` still ranked a missing root with backend status `running` as active, and `project_status` colored a fresh missing folder as an error.
- Updated desktop project rows so explicit `root_available=false` never counts as active and `Folder unavailable` uses warning state. Added Rust UI assertions for running-but-missing classification and prioritization. `git diff --check` passed for the two edited desktop files.
- Rust UI tests were not run: the existing full Python suite PID 9748 remained live. Installed desktop was not rebuilt or replaced, and this UI change has no installed-runtime proof yet.

### Live Hub readiness follow-up (2026-12-22 17:15 UTC)

- One `local_ai_status` read reported Hub 8.2.1 online, Ollama online, active model `qwen2.5-coder:3b`, GPU admission available, and nominal VRAM. This is readiness evidence only; no inference was started by this task.
- Read-only process and database checks still found pytest PID 9748 running and the Local AI Hub root at generation 40, phase `hot_queries`; registered-root counts remained 37 complete, 8 error, 4 queued, 5 running, 9 waiting.
- Desktop PID 34472 still used the original 8.2.1 binary and SHA-256 `0E521A4CAD9069C5F9B7B5C06B81462BA38FA6609CF6E384544EA56F427142D9`.

### Serial full-suite result on the current dirty checkout (2026-12-22)

- `python -B -m pytest --run-all -n 0 -q` completed in **11,413.97s (3:10:13)**: **28,290 passed, 210 skipped, 98 failed, 2 errors, 80 subtests passed**, with one warning. This is the first current serial full-suite result; it is not release acceptance because the checkout is heavily modified and failures remain to triage.
- Two errors were unhandled `git-grep-reader` thread exceptions in `src/local_ai_hub/repo_tools_search_backend.py:715`: fixture stdout objects `BlockingStdout` and `SlowOutput` lacked `.readline()`. The affected teardown tests were `test_git_grep_timeout_enters_cooldown` and `test_git_grep_timeout_reaps_owned_process`. This gives a concrete repo-search test-harness/reader contract to inspect.
- The full run also failed a broad set of existing context-pack, repo-tool, transport-budget, scheduler, model-lifecycle, preprocessing, desktop, setup and source-link checks. The run output lists the failures, but they are not yet grouped by root cause. No tests were rerun as a suite after this result.
- The run is terminal and its process ended. It did not intentionally start a model benchmark or install/restart a service. No process from this test run remains to stop.

### Repo-search reader fixture follow-up (2026-12-22)

- Added `readline()` to both controlled stdout fixtures used by `test_git_grep_timeout_enters_cooldown` and `test_git_grep_timeout_reaps_owned_process`. The production search reader consumes the standard subprocess stream with `.readline()`; the former stubs implemented iteration only, which caused the two full-suite thread errors.
- The focused command `python -B -m pytest -n 0 -q tests/test_reliability_runtime.py::test_git_grep_timeout_enters_cooldown tests/test_repo_tools.py::test_git_grep_timeout_reaps_owned_process` passed **2/2 in 4.25s** and then exited with code 0. No production code was changed. The 98 full-suite failures remain untriaged; the full suite was not repeated.
- A fresh direct rerun of the same two node IDs passed **2/2 in 4.81s** (exit 0) against the current checkout. This confirms the existing `readline()` fixture corrections but does not reduce or classify the other 98 full-suite failures.
- `python -B tools/check_docs.py` is being run after this report update.

### Scheduler capacity-fencing fixture correction (2026-12-22)

- The focused `tests/unit/test_scheduler_capacity_fencing.py` run initially failed **12/12** because both tests built `AffinityScheduler` with `object.__new__` and omitted `_active_model`. `_run_job` now checks whether a job matches the active route before execution; the incomplete fixture failed at that guard before reaching lease-release/fencing assertions.
- Added `_active_model = "fixture"` to both test instances. The same focused command then passed **12/12 in 0.56s**. No production scheduler code changed, no GPU lease or model was used, and no service action occurred.
- This confirms the unit scenarios can reach and exercise their mocked lease cleanup/fencing assertions. It does not prove live scheduler admission or external GPU reservation behavior. The remaining full-suite failures are still untriaged; no full suite was rerun.
- Documentation check after this addition: `python -B tools/check_docs.py` passed.

### Isolated model idle-lifecycle cohort (2026-12-22)

- The previously failing full-suite group was isolated with `python -B -m pytest -n 0 -q tests/unit/test_model_lifecycle_idle_boundary.py`; it passed **16/16 in 1.16s**.
- The five full-suite failures did not reproduce in this isolated module. Their order/configuration interaction remains unexplained; the focused green result is not proof that the full-suite path is fixed. No model was loaded or unloaded and no production code changed.
- Documentation check after this addition: `python -B tools/check_docs.py` passed.

### Isolated semantic-context and router cohorts (2026-12-22)

- `python -B -m pytest -n 0 -q tests/unit/test_mcp_canonical_semantic_context_responses.py` passed **37/37 in 3.68s**. The ten failures attributed to this file in the serial full-suite summary did not reproduce in isolation.
- `python -B -m pytest -n 0 -q tests/test_router.py` passed **35/35 in 0.84s**. The nine full-suite failures attributed to this module did not reproduce in isolation.
- These runs narrow the issue to an unverified full-suite order/configuration interaction or stale failure attribution; neither module is claimed fixed in the full suite. No live model or service was used and no source changed for these modules.
- Documentation check after this addition: `python -B tools/check_docs.py` passed.

### Project Git common-directory test seam correction (2026-12-22)

- The combined configuration/feature cohort had **8 failures and 178 passes**. All eight were in `tests/test_project_config.py`. `_git_common_dir` calls the bounded `run_hidden` wrapper; three tests patched `subprocess.run` directly, so their fake subprocess never intercepted the production seam. The ordinary valid `.git` fast path also intentionally avoids subprocess creation.
- Updated those three tests to patch `project_config.run_hidden`, preserving their assertions about forwarded Windows creation options, fallback on invalid metadata, and linked `commondir` output.
- Re-ran `python -B -m pytest -n 0 -q tests/test_project_config.py`: **97/97 passed in 9.44s**. The combined run had no failures in `tests/test_features.py`; its cases passed. No production code, Git metadata, service or model was changed.
- This confirms the local source and test seam contract. It does not validate Git subprocess behavior in an installed Hub, and the full suite was not rerun.
- Documentation check after this addition: `python -B tools/check_docs.py` passed.

### Live desktop model inventory navigation (2026-12-22)

- Computer Use observed the already-running Local AI Hub 8.2.1 window. Its accessibility tree reported `Hub online` and the selected project root `%USERPROFILE%\.local-ai-hub`.
- Models overview opened and displayed `Active: 0`, `Queued: 0`, `Running: 0`, but also `Model-use data unavailable in this snapshot` and `Loaded model inventory is not included in this overview snapshot`. Treat those counters as an incomplete UI snapshot, not authoritative scheduler state.
- The Installed models view rendered **18 model families / 18 of 18 variants**, with model names, on-disk sizes, context, and runtime `ollama`. No model was pulled or benchmarked.
- Navigating to Loaded models showed an operation `Loaded models — running` and `Loading models…`. The view did not produce an inventory during this observation. No repeated request, retry, restart, or service change was made; live loaded-model state remains unknown.
- This confirms navigation and rendering of the installed inventory against the running desktop, not the completeness of Ollama discovery or the loaded inventory. The UI was read-only; no settings changed.
- Documentation check after this addition: `python -B tools/check_docs.py` passed.

### Isolated MCP budget and bounded-work cohorts (2026-12-22)

- `python -B -m pytest -n 0 -q tests/test_mcp_execution_budget_contract.py` passed **81/81 in 4.18s**. Four failures attributed to this module by the full-suite summary did not reproduce in isolation.
- `python -B -m pytest -n 0 -q tests/test_bounded_work_scope.py` passed **129**, skipped **1**, in **210.34s**. The skip (`tests/test_bounded_work_scope.py:245`) is because this Windows environment cannot create the symlink fixture. Five full-suite failures attributed to the module did not reproduce in isolation.
- These are local contract tests, not proof of live bounded-work submission or scheduler admission. No model or service was started. The long bounded-work run was not repeated, and the full suite was not rerun.
- Documentation check after this addition: `python -B tools/check_docs.py` passed.

### Isolated surface-audit policy cohort (2026-12-22)

- `python -B -m pytest -n 0 -q tests/test_surface_audit_policy.py` passed **77/77 in 12.88s**. The seven full-suite failures attributed to this module did not reproduce in isolation.
- This exercises local surface-policy fixtures only; no live desktop audit or security state changed. The full suite was not rerun.
- Documentation check after this addition: `python -B tools/check_docs.py` passed.

### Isolated desktop smoke cohort (2026-12-22)

- `python -B -m pytest -n 0 -q tests/test_desktop_smoke.py` passed **31/31 in 45.67s**, then exited with code 0. Seventeen failures attributed to this module by the full-suite summary did not reproduce in isolation.
- The tests use a test-owned isolated Hub/storage path and mocked desktop/window input; they verify the adapter's Overview-read receipt and refresh attribution contracts. This does not constitute a real OS input/F5 end-to-end pass against the installed desktop. No installed window, config, or service was changed.
- The full suite was not rerun. Documentation check after this addition: `python -B tools/check_docs.py` passed.

### Isolated generator contract cohort (2026-12-22)

- `python -B -m pytest -n 0 -q tests/test_generator.py` passed **70/70 in 12.53s**. Four failures attributed to this module by the full-suite summary did not reproduce in isolation.
- The generator tests use their local test fixtures; this does not prove a generated skill was installed into a real host or accepted by the installed Hub. No installation was performed. The full suite was not rerun.
- Documentation check after this addition: `python -B tools/check_docs.py` passed.

### Missing-project desktop UI focused tests (2026-12-22)

- `cargo test --manifest-path desktop/Cargo.toml unavailable_project_is_not_prioritized_as_active` passed **1/1**. It verifies an explicit `root_available=false` project cannot outrank an available running project as active.
- `cargo test --manifest-path desktop/Cargo.toml global_home_` passed **12/12**. Related tests cover missing-root status rendering, warning localization, stale/unavailable states, global home project summaries and paging.
- These validate the current Rust source/test binary. The running 8.2.1 desktop was not rebuilt, replaced, or restarted; installed UI parity remains unverified. No project registration or worktree was changed.
- Documentation check after this addition: `python -B tools/check_docs.py` passed.

### Laya download-consent defect and correction (2026-12-22)

- Isolated `tests/test_laya_context_consent.py` first reproduced a real consent defect: with only `models.allow_hf_downloads=true`, the Laya checkpoint resolver passed `allow_download=True` in both the context-source and typed-decision request paths, despite no Laya-specific consent (**2 failed, 10 passed**).
- Root cause was `laya_downloads_allowed()` defaulting `allow_laya_downloads` to the general HF download flag. Changed it to require `allow_laya_downloads is True`. Updated `test_hf_model_download_opt_in.py` so its Laya-specific fixture uses the Laya-specific key instead of asserting the old cross-capability fallback.
- After the correction, `python -B -m pytest -n 0 -q tests/test_laya_context_consent.py` passed **12/12 in 0.97s**. A focused cross-check `python -B -m pytest -n 0 -q tests/test_hf_model_download_opt_in.py -k 'cache_loading_requires_explicit_network_opt_in or trained_model_uses_local_cache or laya_checkpoint_resolution'` passed **20/20 in 1.23s**.
- Download calls were stubbed in these tests. No Laya model was called, provisioned, downloaded, or loaded. The tests establish config-gate behavior, not a live Hub user-interface consent flow.
- Documentation check after this addition: `python -B tools/check_docs.py` passed.

### Isolated Laya lifecycle cohort (2026-12-22)

- `python -B -m pytest -n 0 -q tests/test_laya_lifecycle.py` passed **60/60 in 1.29s**. Fixtures exercise checkpoint pin validation, idle-unload boundaries, concurrent load/close coordination, shutdown races, and configuration without starting a model.
- The three failures attributed to this module by the full-suite summary did not reproduce in isolation. This does not establish actual Laya inference quality, GPU placement, or unload timing against a loaded checkpoint.
- No Laya model was called or provisioned. Documentation check after this addition: `python -B tools/check_docs.py` passed.

### Isolated Laya runtime and capacity cohort (2026-12-22)

- `python -B -m pytest -n 0 -q tests/test_laya_runtime.py` passed **37/37 in 0.99s**. Fixtures cover pinned checkpoint integrity, runtime adapter behavior, typed decisions, provider cleanup, concurrency, device fallback and GPU-capacity lease boundaries.
- These are local fake-agent/checkpoint tests. They do not prove real Laya model quality, device placement, throughput, or live lease timing; no real Laya weights were loaded.
- Documentation check after this addition: `python -B tools/check_docs.py` passed.

### Ollama no-implicit-provisioning guard (2026-12-22)

- `python -B -m pytest -n 0 -q tests/unit/test_ollama_no_implicit_provisioning.py` passed **2/2 in 0.54s**. Mocked runtime calls exercised the guard that preprocessing-model selection does not silently provision a model.
- No Ollama request or model pull occurred. The separate live RAG ingest/reranker scenario remains unrun; it would use model-backed work outside the current safe scope.
- Documentation check after this addition: `python -B tools/check_docs.py` passed.

### Failure-candidate and contract follow-up (2026-12-22)

- The existing `.pytest_cache/v/cache/lastfailed` held 308 entries after later focused runs; it was not treated as the full-suite failure list. A direct `python -B -m pytest -n 0 -q --lf -rA` candidate rerun completed in 75.14s: **67 failed, 18 passed, 352 deselected**. This is diagnostic only, not a full-suite result.
- `tests/test_desktop_smoke.py`: **31 passed**. All 17 desktop smoke nodes present in the stale cache passed on direct rerun.
- Confirmed and fixed a real context-pack bug: `_expand_context_directory` passed unsupported `max_output_bytes` to stdlib `subprocess.run`, raising `TypeError`. It now uses the repository's bounded `run_hidden` runner. Updated its test mock to intercept the actual runner.
- Updated two repo-search tests to mock the current `repo_tools_search_backend` process boundary. Updated the resident-inventory acceptance assertion for the canonical safe row shape; endpoint identity remains omitted.
- `python -B -m pytest -n 0 -q tests/test_context_pack_quality_e2e.py tests/test_repo_tools_path_hints.py tests/test_repo_tools.py tests/test_desktop_http_acceptance.py::test_desktop_ollama_management_through_real_http_and_ipc`: **60 passed, 1 skipped**. Skip: Windows symlink privilege unavailable.

### Browser automation and bridge cohorts (2026-12-22)

- `python -B -m pytest -n 0 -q tests/test_automation_broker.py tests/test_automation_adapters.py` passed **65/65 in 1.22s**. Fixtures exercise target policy, explicit network-egress gating, session ownership, timeout fencing, cleanup and adapter validation.
- `python -B -m pytest -n 0 -q tests/test_automation_integration.py` passed **18/18 in 11.28s**, including an actual local HTTP/MCP handler and temporary Git-root/session lifecycle.
- `python -B -m pytest -n 0 -q tests/test_browser_bridge.py tests/test_browser_bridge_privacy.py tests/unit/test_mcp_browser_bridge.py tests/unit/test_browser_failure_envelope.py` passed **55/55 in 5.01s**. Node-backed fixtures cover current-tab capture boundaries, privacy redaction, single-use capability and artifact commit behavior.
- `python -B -m pytest -n 0 -q tests/test_automation_runtime.py` skipped **5/5** because `LOCAL_AI_AUTOMATION_MCP_CLI` is not configured. Thus isolated real Chrome actions/download limits are not runtime-verified here; no personal Chrome profile was opened. Documentation check after this addition: `python -B tools/check_docs.py` passed.

### Windows desktop automation backend availability (2026-12-22)

- `python -B -m pytest -n 0 -q tests/test_automation_windows_runtime.py` skipped **2/2** because `LOCAL_AI_AUTOMATION_WINAPP` is not configured. The test gate was preserved; no disposable WinForms process or physical input was started.
- The in-process broker/adapter tests passed earlier, but the installed WinApp CLI path and real UI Automation backend remain unverified. Documentation check after this addition: `python -B tools/check_docs.py` passed.

### Live loaded-model view follow-up (2026-12-22)

- A later read-only observation of the Loaded models view showed `No models in memory`; the earlier `Loading models…` view had since resolved. The UI also showed `Check service — running` among operations.
- A fresh `local_ai_status` read reported `active_model=null`, Ollama online, `gpu_admission_state=background_lease`, and nominal VRAM. The empty loaded-model list is a point-in-time UI result; it does not prove that the background reservation is absent or that a model route is safe to start.
- No inference, model load, retry, or service action was initiated. A Check service operation was already running, so no additional UI request was launched.

### Source-to-requirement link cohort (2026-12-22)

- `python -B -m pytest -n 0 -q tests/unit/test_source_cucumber_links.py` passed **20/20 in 1.03s**. Four failures attributed to this module by the full-suite summary did not reproduce in isolation.
- The fixtures validate deterministic link generation and manifest/source references, not semantic acceptance against independent projects. No runtime or external service was used.
- Documentation check after this addition: `python -B tools/check_docs.py` passed.

### Agent-state migrations and incident-store cohorts (2026-12-22)

- `python -B -m pytest -n 0 -q tests/test_agent_state_migrations.py tests/test_agent_incidents.py` passed **27/27 in 14.48s**. Fixtures use temporary repositories and state stores; they exercise migration scope, fail-closed handling of corrupt/future schemas, incident signatures, stale shared records, retry decisions and verified-fix promotion rules.
- These results do not prove live cross-process Agent OS coordination or the contents of current Hub state. No live task/store row was mutated.
- Documentation check after this addition: `python -B tools/check_docs.py` passed.

### Complete model-download policy module after Laya fix (2026-12-22)

- `python -B -m pytest -n 0 -q tests/test_hf_model_download_opt_in.py` passed **40/40 in 1.33s**. It covers default download denial, pinned-model cache behavior, separate Laya opt-in, distribution artifact size/hash checks and deadline handling.
- Network response providers were mocked in this module; no model URL was contacted or artifact downloaded. This verifies policy and bounded fixture behavior, not an actual remote mirror.
- Documentation check after this addition: `python -B tools/check_docs.py` passed.

### Operator settings and diagnostics download/restore cohorts (2026-12-22)

- `python -B -m pytest -n 0 -q tests/test_operator_settings_contract.py tests/test_desktop_diagnostics_roundtrip.py tests/test_diagnostics_http_roundtrip.py` passed **173/173 in 3.05s**.
- The settings fixtures cover type/range validation, rejected retired fields, and no publication after failed persistence. Diagnostics fixtures exercise archive export, loopback HTTP transfer, password-protected response handling and offline restore in temporary directories.
- This does not exercise the running desktop's full settings workflows or a real external destination. No installed Hub config or service was changed. Documentation check after this addition: `python -B tools/check_docs.py` passed.

### Diagnostics HTTP export handoff (2026-12-22)

- `python -B -m pytest -n 0 -q tests/test_diagnostics_real_http_export.py` passed **1/1 in 1.68s**. It exercises the real HTTP handler/stream against its loopback fixture and verifies export contents/cleanup.
- This confirms only the local test server path; no export was sent to an external service. Documentation check after this addition: `python -B tools/check_docs.py` passed.

### Current checkout inventory snapshot (2026-12-22)

- A fresh `local_ai_repo(action="git_status")` read reported branch `master`, 0 conflicts, 0 staged paths, **1,140 modified** and **459 untracked** paths. A direct `git rev-parse --short HEAD` returned `8649e5b7`, matching the initial snapshot.
- The dirty path counts have increased since the original baseline. The status response was complete, but only its aggregate counts are retained here to avoid exposing or altering unrelated user work.
- No cleanup, staging, reset, or checkout mutation was performed.

### Cold task-read and projection cohort (2026-12-22)

- `python -B -m pytest -n 0 -q tests/test_cold_task_reads.py` passed **8/8 in 3.09s**. Fixtures exercise scoped warmup/coalescing, concurrent source snapshots, read-page projection reuse, direct-edit invalidation and generation-scan races using temporary repositories.
- No live task store was opened or mutated. `tests/test_auxiliary_execution.py` was not run because it includes embedding/reranker and Laya execution fixtures, which remain outside the permitted scope. Documentation check after this addition: `python -B tools/check_docs.py` passed.

### Unknown-outcome telemetry accounting (2026-12-22)

- `python -B -m pytest -n 0 -q tests/unit/test_telemetry_unknown_outcomes.py` passed **4/4 in 2.50s**. Fixtures verify that unknown outcomes stay distinct from failures and that legacy/retry counters retain unknown values rather than inventing zero.
- This exercises local telemetry semantics only; it does not prove live telemetry completeness or model success rates. Documentation check after this addition: `python -B tools/check_docs.py` passed.

### Private transaction snapshot failure follow-up (2026-12-22)

- The isolated `tests/test_command_transaction_snapshot.py` run reported **26 passed, 2 failed**. Both failures were test-fixture drift, not production snapshot failures: the bounded index capture legitimately uses a 4,000,000-byte cap, and the race fixture passed the `run_hidden` wrapper's `max_output_bytes` argument to raw `subprocess.run`.
- Updated the test assertions to recognize the documented 4,000,000-byte cap while retaining the 8,000/64,000-byte caps and one 1,000,000-byte clone cap. Updated race injection to wrap the original `command_transactions.run_hidden` and use `subprocess.run` only for the separate Git mutation.
- Focused verification: `python -B -m pytest -n 0 -q tests/test_command_transaction_snapshot.py::test_private_snapshot_hashes_copy_without_second_destination_tree_scan tests/test_command_transaction_snapshot.py::test_private_snapshot_rejects_source_index_change_during_copy` passed **2/2 in 6.68s**. Full module was not rerun after these two fixture corrections; no claim that broader integration or the complete suite passes.
- No production code, service, model, reranker or preprocessing runtime changed. Documentation check: `python -B tools/check_docs.py` passed (134 maintained Markdown files, 0 errors).

### Private transaction snapshot complete module follow-up (2026-12-22)

- After the two fixture corrections, `python -B -m pytest -n 0 -q tests/test_command_transaction_snapshot.py` passed **28/28 in 85.21s**. This supersedes the earlier note that the full module had not yet been rerun.
- Coverage is local snapshot creation, staged Git object validation, source-index race rejection and destination verification with temporary repositories. It does not establish safety under concurrent production load or validate the complete repository suite.
- `python -B tools/check_docs.py` passed (134 maintained Markdown files, 0 errors); `git diff --check` reported no whitespace errors for the touched test and report files.

### Live RAG workspace list paging spot check (2026-12-22)

- `local_ai_rag(action="list", limit=2, offset=0)` returned `success=true`, `total=44`, two registered workspace metadata records; request `req_407bb4f86830`.
- `local_ai_rag(action="list", limit=2, offset=2)` returned `success=true`, same `total=44`, next two records; request `req_b36de58dd0cb`.
- This confirms two consecutive small live pages and metadata projection at observation time. It does not enumerate all 44 entries, establish snapshot consistency across a mutating inventory, or test retrieval relevance. No index, search, preprocessing, or model action ran.

### Test matrix deadline and async result/read-path spot check (2026-12-22)

- Live `local_ai_repo(action="test_matrix", root="%USERPROFILE%\\.local-ai-hub")` returned `success=true` but `scan_complete=false`, `scan_complete_within_scope=false`, `inventory_omissions_unknown=true`, `test_files_count=0`, warning `test_file_enumeration_deadline_exceeded` (request `req_2898162ac831`). The zero count is not evidence that the repository has no tests. No retry was issued.
- `local_ai_coord(action="task_list")` ended with `terminal=true`, `retryable=false`, `outcome_unknown=true` after transport failure (request `req_aa0e9a3b05c0`); the request was not repeated and no task state was changed.
- A separate bounded repository search request was rejected terminally because `top_k` is not an allowed `local_ai_repo` argument. After that explicit terminal rejection, one native test-path fallback identified the async reliability contract tests; the Hub request was not retried.
- `python -B -m pytest -n 0 -q tests/test_async_job_reliability_contract.py::test_async_job_status_maps_missing_and_expired_results tests/test_async_job_reliability_contract.py::test_async_job_inventory_http_action_forwards_root_and_filters` passed **3/3 in 1.50s** (one test is parametrized). This verifies fixture behavior for missing/expired result status and HTTP inventory root/filter forwarding; it does not verify a live job result, real expiry cleanup, cross-process recovery, or the remaining async action surface.
- No task store, service, inference, model, reranker or preprocessing runtime was mutated or started. Full current action/test inventory remains unknown because the live matrix scan did not complete. Documentation check: `python -B tools/check_docs.py` passed (134 maintained Markdown files, 0 errors).

### Async outcome and cancellation state module (2026-12-22)

- `python -B -m pytest -n 0 -q tests/test_async_job_outcomes.py` passed **36/36 in 9.34s**.
- The isolated module exercises durable unknown receipts across finalization/restart/readback, unsafe retry preservation, cancellation with uncertain cleanup, and distinctions between unstarted, queued and interrupted attempts using temporary managers and controlled failures.
- This is fixture evidence for local state semantics only. It does not prove live Hub execution, cross-process scheduler recovery, or behavior under real transport/process loss. No live job was submitted or replayed.
- `python -B tools/check_docs.py` passed (134 maintained Markdown files, 0 errors).

### Async durable-job reliability contract module (2026-12-22)

- `python -B -m pytest -n 0 -q tests/test_async_job_reliability_contract.py` passed **58/58 in 46.74s**.
- The isolated cohort covers retry/restart identity, no-replay guards, retryable versus known terminal failures, persisted dispatch timing, durable queue backpressure, scheduler admission outcomes, result artifact checks, status mapping and bounded worker behavior.
- This exercises temporary databases, controlled executors and mocked/loopback HTTP paths. Cross-process production scheduler behavior, live job completion after transport loss, and runtime model admission remain unverified. No model or service action ran.
- `python -B tools/check_docs.py` passed (134 maintained Markdown files, 0 errors).

### Async task bridge and ordered batch result module (2026-12-22)

- `python -B -m pytest -n 0 -q tests/test_async_jobs_tasks.py` passed **6/6 in 4.10s**.
- The two parametrized contract tests verify committed-success receipt requirements and persistence of ordered partial outcomes in a 16-item task batch.
- This confirms local adapter/state behavior with temporary durable state. It does not prove a live Hub batch, remote delivery, or model output quality. No live job was created.
- `python -B tools/check_docs.py` passed (134 maintained Markdown files, 0 errors).

### Scoped live test-matrix behavior (2026-12-22)

- Source review of `src/local_ai_hub/mcp_tools_repo.py` confirmed `test_matrix` forwards only `root` and optional `changed_paths`; no path glob, case page, or caller timeout control is exposed. Source code paths in `changed_paths` are not accepted as test files (`explicit_path_not_supported_test_file`, request `req_8019baca5cce`).
- A bounded call with three explicit async test paths returned all three file records (request `req_6f6802fa0e0b`). `tests/test_async_jobs_tasks.py` was reported complete with two detected cases. `tests/test_async_job_outcomes.py` and `tests/test_async_job_reliability_contract.py` each reported 16 detected cases with `cases_scan_complete=false`; the response also carried `test_case_result_limit_reached` and `test_case_scan_incomplete`. The scanner uses a Python function-name heuristic, so its counts are not pytest parameterized-case counts.
- The complete source-tree scan remains incomplete from `test_file_enumeration_deadline_exceeded` (request `req_2898162ac831`). No cap was raised and no retry of the full scan occurred. The three explicitly selected async modules were run directly and passed 36/36, 58/58, and 6/6 in their separate pytest runs; these test outputs provide complete runtime evidence for those selected modules, not for the wider repository.
- Documentation check: `python -B tools/check_docs.py` passed (134 maintained Markdown files, 0 errors).

### Live semantic-task argument probes (2026-12-22)

- A single `local_ai_status` read before semantic testing reported Hub 8.2.1 online, active model `mimo-v2.6:9b-q4_K_M`, `gpu_admission_state=available`, and `vram_pressure=moderate`. This was a point-in-time readiness result; it does not prove device placement.
- `local_ai_task(action="reason", task=...)` was rejected with terminal 400 because `reason` requires canonical input `problem`. No inference ran. Source `src/local_ai_hub/mcp_tools_task.py` confirms the requirement. The rejected action was not retried.
- `local_ai_task(action="assist", task=..., delivery="sync", ...)` was rejected with terminal 400 because `delivery` is not accepted for `assist`; the response required `purpose`, `task_kind`, and `text`. Source confirms synchronous supplied-text scope and those canonical fields, with synchronous delivery as the default. No inference ran and the rejected action was not retried.
- These are validation-contract observations only. They do not verify successful live `reason` or `assist` output, model quality, or GPU placement. No model, reranker, embedding or preprocessing workload was launched.
- `python -B tools/check_docs.py` passed (134 maintained Markdown files, 0 errors).

### Live explore route output-budget limit (2026-12-22)

- Readiness immediately before the probe reported selected model `mimo-v2.6:9b-q4_K_M` and GPU admission `available`, with moderate VRAM pressure. Actual device placement was not exposed.
- First `explore` request used a 32-token output ceiling. It returned `execution_budget_exceeded` for a 64-token input budget before sending anything (`request_not_sent=true`, `operation_not_started=true`, `model_calls=0`, request `req_fea41185153e`). A new request omitted that input cap while retaining one allowed model call.
- That request reached the selected model but failed with `model_output_truncated`, `stop_reason=length`, and `success=false` at 32 output tokens (`model_calls=1`, request `req_4a85dd6d0727`). A narrower exact-answer prompt at 64 output tokens also failed identically (`model_calls=1`, request `req_0b8f5ffd1d73`). No automatic retries occurred.
- The Hub `explore` route therefore executed, but did not return usable output under either bounded allowance, even for a trivial prompt. Raising the cap again was not attempted. This demonstrates output truncation in this route/model/configuration, not an answer-quality result or proof that all prompts fail. GPU placement remains unverified.
- No embedding, reranker, preprocessing, service restart or model provisioning ran. `python -B tools/check_docs.py` passed (134 maintained Markdown files, 0 errors).

### Assist backend exception-boundary cohort (2026-12-22)

- `python -B -m pytest -n 0 -q tests/test_assist_backend_exception_boundary.py` passed **4/4 in 0.64s**.
- Fixtures verify backend exceptions are bounded, cancellation remains distinct, unknown backend outcomes are not mislabeled as terminal or retryable, and error mapping stays explicit.
- This confirms local exception semantics only; it does not resolve the live assist/explore output projection or prove successful generated results. No live call ran in this test.
- `python -B tools/check_docs.py` passed (134 maintained Markdown files, 0 errors).
### Targeted failure-candidate triage (2026-12-22)

- Rechecked candidates from pytest's existing `--lf` cache; this cache is a candidate list, not a full-suite result. The observed cohort reduced from 47 failures to 39, then 33, then 20, then 7 as selected tests were rerun and stale fixtures/contracts were repaired. Final cache run: **1 passed, 3,375 deselected**. This does not supersede the recorded full-suite baseline of 98 failures and 2 errors.
- Fixed a real model-tier selection defect: `ModelExecutionPolicy.profile()` now uses mapped model tier only when the caller provides no explicit role or task strategy. The Ollama reload regression and new precedence test pass. The release runtime pin now satisfies the declared `watchdog>=7.1.1,<8` requirement.
- Updated stale test fixtures for bounded process runner seams, current profile serialization, preprocessing SQLite columns, scheduler route state, package console-script order, proxy runtime fields, and GPU reservation's observational status semantics. Targeted cohorts passed, including 5 model/release tests, 3 process-runner tests, 4 preprocessing scheduler tests, 3 scheduler cancellation tests, 14 affected-test/receipt/GPU-signal tests, and 7 reachability/proxy/stream/wheel/status tests across reruns.
- `python -B -m pyflakes src tools` passed after source changes. The installed app was not updated: `install.ps1` refuses this checkout's existing dirty state (1,149 modified paths and 459 untracked at the latest status read). Installed UI flows remain incomplete; no claim of end-to-end or visual acceptance is made.

### Supervisor hysteresis and live process provenance (2026-12-22)

- Strengthened `test_persistent_runtime_health_failure_recycles_exactly_once` so the failure sequence crosses the configured 0.5 second grace boundary at fake times 100.0 and 100.5, then separately checks the recycled child's startup health. The transient failure recovery and persistent failure tests passed **2/2**.
- Live read-only checks: `/health` returned Hub 8.2.1; `/api/status?scope=process` reported PID 2704; TCP listener 127.0.0.1:11435 is owned by PID 2704. That process runs from the checkout's `.venv` and checkout working directory; a fresh interpreter from the same venv resolves `local_ai_hub` to `src/local_ai_hub/__init__.py` at version 8.2.1. This verifies the active service launch path and current source resolution, not the in-memory contents of its already-running process.
- The checkout's preprocessing status was `running` at `diagnostics`; scheduler had 0 inflight and 0 queued, but `background_allowed=false`. I left the process running so the active preprocessing checkpoint is not interrupted. The edited source will require a safe supervised restart before its behavior is live. Installed visual UI flows remain unverified.

### Installed desktop diagnostics and client-integration read-only pass (2026-12-22)

- Native window inventory selected one running Local AI Hub desktop window at `bin/desktop/8.2.1/local-ai-hub-desktop.exe`. No app launch, service restart, settings save, install, removal or model load occurred.
- The Loaded models view showed `No models in memory` at observation time. This UI snapshot does not establish service-wide model state or reconcile earlier live inference observations.
- Diagnostics / Observability rendered `Status not verified`; `Check Hub status` was disabled. Active requests, queued jobs and running jobs all rendered `Unavailable`. Hub capabilities returned a response but showed **0 eligible, 0 conditional, 0 unavailable, 19 unknown**, with `Current task qualification evidence is missing or insufficient`. These screens do not provide operational proof for model task types or queue health.
- Client status workflow completed with `Succeeded`. Its redacted report detected `generic_mcp` and listed 12 client adapter entries, including Codex and OpenCode, with `instructions_integrated=true`. Separate Detect clients also succeeded but detected only `generic_mcp`; the broader status registry is not proof that each client is installed or active.
- Preview instruction install succeeded with `dry_run=true`, target `AGENTS.md`, `changed=false`; preview instruction removal succeeded with `dry_run=true`, target `AGENTS.md`, `changed=true`. Neither preview changed files. Preview client config succeeded for auto-detected `generic_mcp` but returned `configs={}`.
- Selecting Codex in the client dropdown could not be completed. The click/refresh outcome was uncertain; a fresh observation still showed `Auto-detect` and the option list open. No install or configuration write followed. Client-specific Codex preview remains unverified.
- The `Configured tool switches` disclosure click also returned an uncertain UI outcome; a fresh observation stayed on the same Hub capabilities page. No retry or mutation followed.
- This verifies the desktop navigation, client status, discovery, and preview workflows only. Observability status, actual per-client integration, client-specific configuration, install/removal application, physical model placement, and task qualification remain unverified. Documentation check: `python -B tools/check_docs.py` passed (134 maintained Markdown files, 0 errors).

### Desktop operation drawer follow-up (2026-12-22)

- Opening the desktop Operations drawer reported **4** retained activities: **3 completed**, **1 failed**, **0 running**, with **1 needs attention**. The failed item was titled `Overview` in a previous workspace; its `Result details` action did not open, and I did not retry or inspect prior-workspace data further.
- The drawer's close action also returned without closing it; a refreshed view still showed the panel. This leaves an observed UI close-control limitation, not evidence that background work is running. The activity panel remained at 0 running.
- Combined with the Observability view, the desktop can report Hub Online while status verification and workload counters stay unavailable; the current UI gives no basis to claim operational health. No service state changed.
- Documentation check: `python -B tools/check_docs.py` passed (134 maintained Markdown files, 0 errors).

### Operations drawer close observation correction (2026-12-22)

- The earlier accessibility snapshot after clicking `Close window` still listed the Operations child window, so the prior note incorrectly called close a UI limitation. A later screenshot showed the drawer closed, and a fresh accessibility snapshot contained no Operations child window. The close action worked; the intermediate accessibility tree was stale.
- The failed previous-workspace `Overview` result details still did not open. No retry or dismissal of prior-workspace data was performed.

### Observability refresh and direct scheduler views follow-up (2026-12-22)

- Re-entering Diagnostics / Observability after prior operations yielded `Hub responding`, `Latest snapshot`, and `No degraded dependencies reported`; the earlier `Status not verified` plus disabled check button was transitional during initial loading, not a persistent disabled-state defect.
- The refreshed summary marked Active requests `Stale. Last reported: 1`, while direct Active requests view returned `No active requests` and `Running now: 0`. Scheduler queue returned `Pending total 0`, `No queued scheduler jobs`; Scheduler running returned `No running scheduler jobs`. This is consistent with the summary explicitly marking its request count stale; direct views supplied the current point-in-time results.
- Async jobs view returned successfully and visually rendered four retained session results plus state/action/time filters. Results included a failed `Overview` item labelled previous repository scope. The accessibility snapshot hit a child limit (513 omitted children), so the async inventory was not exhaustively read; no previous-workspace result was opened or mutated.
- These are live desktop observations for this session only. They do not prove future workload state, job recovery under failure, or complete async inventory pagination.
- `python -B tools/check_docs.py` passed (134 maintained Markdown files, 0 errors).

### Live health counters and desktop view-finder follow-up (2026-12-22)

- After leaving the initial unverified state, Diagnostics / Observability returned `Hub responding`, `Latest snapshot`, and no degraded dependencies. The previous disabled Check Hub status control was transient while the first view loaded.
- Direct Active requests view returned `No active requests`, `Running now: 0`; Scheduler queue returned total 0 and no queued jobs; Scheduler running reported no running jobs. The Observability Active requests summary showed a stale previous count of 1, which it labelled `Stale`; direct view provided the current point-in-time count.
- Async jobs view loaded and showed four retained session results and filters. Accessibility extraction omitted 513 children, so full inventory and pagination remain unverified.
- The global `Find a view` shortcut opened its modal. Typing `Plan board` did not populate the focused field after one reobserved retry; the modal closed with Escape. A direct click on the off-screen Plan board navigation item did not complete, so Plan board remains untested. No navigation shortcut altered data.
- These live reads do not verify future health or full job inventory. Documentation check: `python -B tools/check_docs.py` passed (134 maintained Markdown files, 0 errors).

### Desktop view finder keyboard regression check (2026-12-22)

- Focused desktop tests passed: `cargo test --manifest-path desktop/Cargo.toml command_search` (**3 passed**) and `cargo test --manifest-path desktop/Cargo.toml section_finder` (**3 passed**).
- The command-search UI test opens the finder, types `project settings`, presses Enter, and confirms navigation to Project config with no Hub operation dispatched. Section finder tests cover filtering, clearing, and compact/long-section destinations.
- These are egui interaction tests against source. They do not reproduce the earlier live desktop observation where typing `Plan board` did not populate the focused global finder. Installed UI keyboard input and Plan board navigation remain unverified; no app or service state changed.

### Live request-trace pagination anomaly follow-up (2026-12-22)

- Installed Request traces view initially reported offset **0 / 6,016**, **100 loaded**, with Next trace page enabled. One click started a `Request traces — running` operation. After it completed, the view still reported offset **0**, **100 loaded**, and Next trace page enabled, while total changed to **943**. No second page click or duplicate request was sent.
- Source review of `desktop/src/views/requests.rs` shows the Next handler increments `trace_offset` by 100 before refresh; `desktop/src/main.rs` sends that value as `trace_page.args.offset`. Installed behavior did not visibly match the expected offset transition.
- This is a runtime pagination anomaly, not yet a localized source defect: the displayed total changed, and the installed desktop build is separate from the dirty source checkout. No source was changed based on this observation. Focused source regression coverage for trace-page offset dispatch is absent from the inspected test module.
- Trace row contents were not opened. A full history scan, backend database mutation, or another live page request was not performed. The runtime view alone does not establish whether the next-page request carried offset 100.
- Documentation check: `python -B tools/check_docs.py` passed (134 maintained Markdown files, 0 errors).
- Added a focused UI regression test in `desktop/src/views/requests_search_tests.rs`. It clicks Next with a 250-item fixture and verifies local offset advances to 100 and submitted `trace_page` deduplication key carries `"offset":100`.
- The first test run failed because the assertion expected a bare operation key; the implementation includes serialized arguments. After correcting that test expectation, the focused test passed (**1 passed, 1,342 filtered out**, 0.04 s test time; compile 13.13 s).
- This confirms source UI click-to-dispatch behavior in this checkout. It does not settle the earlier installed-build anomaly: installed build/source parity is unknown, and the live total changed from 6,016 to 943 during that interaction. No live retry, rebuild/install, or runtime service action was made. No production code change was indicated.
- Suite coordination follow-up: the available shell session for prior command 52975 exited with code 0 and no captured output. At the subsequent process check, PID 9748 was absent; one separate `local-ai-hub-desktop` process remained. I did not stop it. The suite's final test count/result is unavailable from this session and is not claimed as passed. My own focused test/build process has exited; I launched no inference/model process.

### Live Plan board filters and all-column navigation (2026-12-22)

- Opened Plan board from the global view finder and confirmed it loaded **186/186** tasks. Status totals matched the loaded count: **46 in progress + 14 blocked + 125 completed + 1 cancelled = 186**.
- Clicked Next columns; the board moved from columns **1–3 of 4** to **4–4 of 4**, showing the single Cancelled task. Next columns was disabled on the last page.
- Tested status filters: Open showed **60** tasks (46 in progress + 14 blocked), Blocked showed **14**, Completed showed **125**; Clear filters restored **186** and the default three-column page. These were view-only actions; no task state was edited.
- The board displays **0 verified**. Completed cards are explicitly labelled **Marked complete · unverified**; the UI's completed status does not establish that the work passed its acceptance criteria. Counts and contents are live state at observation time, not a durable snapshot or correctness audit of each task.

### Live Async jobs inventory pagination follow-up (2026-12-22)

- Opened Async jobs through the global view finder. The retained-result summary showed **4** entries: Overview failed, Projects succeeded, Active requests succeeded, Projects succeeded. These are retained summaries from prior views/repository scopes; they are not a complete job inventory.
- The inventory section identifies scope as `%USERPROFILE%\.local-ai-hub`, has state/action/time filters, and showed **50** items on the current page. Next page was enabled. Clicking it enabled First page and Previous page, confirming a second inventory page. I did not traverse or enumerate every item/page.
- On page one, visible entries included a `Review changes` job with **Outcome unknown**, 0%, and an `Error recorded` attempt, plus a separate failed `Review changes` job. Page two also showed an `Outcome unknown` `Review changes` item. I did not open details, retry, resubmit, or cancel any job.
- This confirms inventory paging and visible status rendering only. Total retained inventory size, all job details, and final outcomes for `Outcome unknown` entries remain unverified. The page labels are point-in-time live state.

### Live Plan board and finder keyboard path (2026-12-22)

- In the running Local AI Hub desktop window, Ctrl+K opened `Find a view`; the focused field accepted a single `p` sent with a key press. The Computer Use `typeText("Plan board")` call did not change the field. Accessibility `setValue` populated the query, and selecting `Work / Plan board` navigated to the installed page. This separates the CUA text-entry behavior from an application keyboard defect; multi-character physical keyboard input remains unverified.
- The Plan board first showed its normal loading state, then rendered **186/186** tasks: **46 in progress, 14 blocked, 125 completed, 1 cancelled**, with **0 verified**. The page and counts were visibly present in the native window. No task, plan, or service data was edited.
- A later CUA batched-input call timed out and reset its session. Reacquisition showed the desktop on Tasks with 25 rows loaded. No conclusions were drawn from the timed-out input sequence.

### Ollama `/api/tags` metadata identity source audit (2026-12-22)

- Source confirms a snapshot-mixing risk. `tags_response` reads name/size/context from `model_listing_inventory()` and then fetches each digest separately with `model_listing_digest(name)`. The `_reported_digest(row)` helper is not used.
- `OllamaRuntime.installed_models()` derives details and digests from one `/api/tags` response but stores them in separate mutable cache keys. `model_listing_inventory()` calls `installed_models()` before `model_listing_details()` calls it again, and the digest accessor reads the current digest cache. A concurrent refresh can therefore pair detail rows and digests from different snapshots.
- `TieredOllamaRuntime.model_listing_inventory()` selects the runtime for a row and includes `tier`; `model_listing_digest()` independently selects a runtime again. The compatibility projection ignores the row tier, so a concurrent tier-selection change can pair the row with another runtime's digest.
- Current compatibility behavior leaves top-level `complete=true` when a row has `digest=null` and `identity_available=false`; the existing unit test explicitly encodes that behavior. The user-requested contract needs an atomic row carrying native digest and a completeness signal that cannot imply identity certainty when the row's identity is unknown. No source or test was changed in this read-only audit, and no broad suite or model qualification gate was run.
- The bounded semantic review returned `usable_advisory` with `admission_state=degraded` and no findings. This is advisory only; the source observations above are the evidence.
- Applied the `Failed` inventory filter on the second-page view; it returned **48** items and disabled both previous/next paging controls. The filter menu exposed Queued, Running, Completed, Failed, Cancelled, Expired, and Outcome unknown.
- Clicked Reset filters once. The UI immediately returned filter controls to All states, but the follow-up Async jobs request was still marked running in the captured state. I did not poll or repeat it; completion of the reset request and the restored inventory contents are unverified.

### Ollama model-list identity snapshot repair (2026-12-22)

- Added a focused regression fixture where the atomic inventory row reported digest `b…` while the independent digest accessor reported `a…`. Before the fix, `/api/tags` projection returned the mismatched `a…` digest; the test failed with that exact difference.
- Fixed the projection to use digest identity from the inventory row. An explicit missing/invalid row digest remains unknown; when a runtime supplies an atomic inventory but omits digest, the projection no longer makes a second runtime/cache selection. `OllamaRuntime` now carries a normalized digest (or explicit `null`) in the same `/api/tags` inventory detail row; tiered inventory preserves that row field.
- Updated focused fixtures for known, unknown, and legacy details-only inventories. `python -B -m pytest -q tests/unit/test_http_ollama_compat.py tests/test_http_models_get_t18.py` passed (**29 passed**, 2.65 s).
- This verifies the response projection and cache-to-row contract with synthetic fixtures. It does not prove a live Ollama `/api/tags` response or model placement, and no inference, embedding, reranker, preprocessing, install, or runtime configuration action was performed.

### Ollama identity contract follow-up after current working-tree update (2026-12-22)

- Current source has changed since the preceding source-only audit. `OllamaRuntime.installed_models()` now adds the normalized digest to each `model_listing_details` row from the same `/api/tags` response. `tags_response()` prefers digest from an inventory row and suppresses a separate digest read when `model_listing_inventory()` exists. The new focused tests cover row preference and keeping an explicitly missing atomic-row digest null.
- Historical finding from the earlier read-only pass: this contract had separate digest lookup and incomplete identity reporting gaps. The focused fix and validation are recorded below under `Ollama /api/tags row identity closure (2026-12-22)`; the historical finding is superseded for the current source snapshot.

### Public surface audit disposition repair (2026-12-22)

- A focused `tests/test_surface_audit_policy.py` run exposed three unclassified public operations: `GET /api/ps`, `GET /api/tags`, and `POST /api/show`. Source route contracts and `docs/HTTP_API.md` confirm these are installed/resident model status and native-detail reads, with `status.read` authorization for operator routes.
- Added retained audit dispositions that distinguish installed inventory from resident inventory, preserve unknown identity/placement, and describe native-detail errors without implying inference or qualification.
- `python -B -m pytest -n 0 -q tests/test_surface_audit_policy.py::test_current_surface_has_no_missing_or_stale_audit_disposition` passed (**1 passed**, 5.20 s). `python -B tools/audit_agent_surface.py` returned `success: true`, `errors: []`. The full surface-audit module had **76 passed, 1 failed** before the disposition update; the single failed case is the one rerun above. No service or model was used.
- Re-ran the complete `tests/test_surface_audit_policy.py` module against the current worktree after the disposition update and concurrent test-file edits: **77 passed in 13.75 s**. This supersedes the earlier 76/1 run; the audit-surface gap is closed for this source snapshot.
- `tests/test_installed_discovery_contract.py` passed **23/23 in 6.88 s**; `tests/test_mcp_execution_budget_contract.py` passed **81/81 in 5.04 s**. The first stale cache node (`test_qualified_bounded_work_is_discoverable_from_current_route`) does not exist in current source; current bounded-work discovery test passed directly.
- The current `lastfailed` cache also contains `tests/test_agent_state_migration_incidents.py`, which is absent from the checkout; similarly named current modules are `test_agent_state_migration_records.py`, `test_agent_state_migrations_root.py`, `test_agent_state_migrations.py`, and `test_t05_agent_state_migrations.py`. The cache therefore cannot stand in for the unavailable historical full-suite failure list.

### `test_matrix` source-bound limit confirmation (2026-12-22)

- Source review confirms the live complete-scan warning is an explicit 5-second inventory deadline, with a 2,000-entry cap and bounded 40-file/2 MB selection. The per-file Python case-name heuristic stops after its 16th observed function and marks `cases_scan_complete=false`; it does not count pytest parameter expansions. These limits prevent a partial scan from masquerading as complete.
- `python -B -m pytest -n 0 -q tests/unit/test_test_matrix_validation.py tests/test_deterministic_test_paths.py` passed **44/44 in 2.08 s**. Fixtures cover traversal/regular-file validation, enumeration deadlines, per-file scan incompleteness, result caps, and deterministic worker ordering.
- No live `test_matrix` retry was made. The observed root-wide timeout remains a real runtime limit; explicit-file source evidence does not establish a full repository inventory.

### Ollama `/api/tags` row identity closure (2026-12-22)

- `tags_response()` now trusts digest only when carried by the same inventory row. Separate `model_listing_digest(name)` fallback is removed, including for detail-only runtimes. Missing/invalid digest or malformed row makes top-level `complete=false`; digest remains null and `identity_available=false`.
- The tiered identity fixture now returns per-runtime inventory rows with digests and asserts the resulting row keeps digest from the runtime selected for that model. Snapshot tests assert row digest wins over a conflicting separate accessor and explicit null stays null/incomplete.
- Focused validation passed: `python -B -m pytest -n 0 -q tests/unit/test_http_ollama_compat.py tests/test_http_models_get_t18.py tests/test_tiered_model_identity.py -k "tags or model_listing_inventory or installed_model_inventory_caches_all_listing_digests or model_listing_and_digest_follow_the_selected_tier"` (**10 passed, 29 deselected**). No broad suite or model qualification ran.
- This verifies current checkout source only. The installed 8.2.1 service/desktop has not been restarted or updated; preprocessing remains active and installer still rejects the dirty checkout.
- `python -B -m pytest -n 0 -q tests/test_http_models_management.py` passed **4/4 in 1.00 s**. Mocked provider requests verified `/api/tags` + `/api/ps` endpoint selection and model-delete admission: resident models are denied, and only an exact verified nonresident model reaches the mocked delete call after the resource guard. This proves route/guard behavior under fixtures, not a live Ollama provider.

### Ollama HTTP-attempt telemetry retry fixture (2026-12-22)

- Ran only `tests/unit/test_telemetry_model_attempts.py::test_ollama_attempt_telemetry_records_failed_request_then_retry_success`: **1 passed in 0.83 s**. The fixture injects an HTTP 500 response then an in-memory successful stream; `urlopen`, transport admission and device selection are mocked, so no provider or model was contacted.
- The test confirms attempt callbacks distinguish the failed dispatch from the successful retry. Other tests in the module include auxiliary embedding/reranker fixtures and were not run under the current exclusion.

### Agent OS migration isolated state cohorts (2026-12-22)

- `python -B -m pytest -n 0 -q tests/test_agent_state_migrations.py` passed **5/5 in 1.52 s**. Its migration and fail-closed fixtures use temporary repositories/databases.
- `python -B -m pytest -n 0 -q tests/test_agent_state_migrations_root.py` passed **19/19 in 46.99 s**, including idempotence, interruption/restart, invalid ledger entries, corrupt-state preservation, and safe-history revalidation. The tests operate on `tmp_path` fixtures; no live Agent OS state or repository database was migrated.
- The absent stale cache node `tests/test_agent_state_migration_incidents.py` is not counted as current test coverage; these results cover only the two actual modules above.
- Four canonical-record migration cases passed **4/4 in 8.19 s**: task, memory, incident, and rebuild in isolated clone/worktree fixtures (`tests/test_agent_state_migration_records.py`). These verify migration publication and projection rebuild with temporary Git roots, not a cutover of live Agent OS records.
- Complete `tests/test_agent_state_migration_records.py` passed **38/38 in 64.96 s** (single process). This supersedes the earlier selected 4/4 cases and covers canonical task/memory/incident publication, clone/worktree rebuild, bootstrap identity, concurrent update serialization, interrupted-batch recovery, source-change fencing, blocked-task resume, bounded legacy inputs, and release cutover against temporary roots.

### Scheduler cancellation and dispatch cutoff fixtures (2026-12-22)

- `python -B -m pytest -n 0 -q tests/test_t12_scheduler_cancel_result.py` passed **3/3 in 0.23 s**. Local fixtures verify cancelled model switches clear stale active-model state and stopped/timed-out dispatched jobs do not invoke execution and release their exact synthetic capacity lease.
- The module constructs an `AffinityScheduler` in memory and injects its lease-release method; it does not connect to a live scheduler, reserve GPU capacity, or run inference. This verifies source behavior under controlled fixtures only.
- Four threaded scheduler lifecycle cases from `tests/test_t12_scheduler_scenarios.py` passed **4/4 in 0.66 s**: closing signals cancellation to a running fixture worker, the caller deadline bounds a blocked preemption hook, active cancellation retains worker admission until the child exits, and a cancelled dispatched job never starts its callback. These instantiate test-local schedulers and synthetic runtime data; no installed Hub service, model, or GPU reservation was exercised.
- Complete `tests/test_t12_scheduler_scenarios.py` passed **24/24 in 7.15 s**. This supersedes the earlier selected 4/4 subset. The module verifies admission estimates, post-unload checks, observed versus unobserved VRAM accounting, scenario receipt validation, cancellation, deadline and worker-capacity behavior through fixture runtimes; no live Hub scheduler or physical GPU was used.

### Async Jobs reset source and test coverage gap (2026-12-22)

- Current `desktop/src/main.rs::reset_async_job_filters` clears state/action/since filters, sets offset 0 and limit 50, and restores `created_at` descending. It does not clear the selected repository.
- The inspected `desktop/src/tests.rs` covers Async Jobs request serialization and requires a selected repository before refresh. A separate `reset_scope` test checks only state/action/offset clearing. The inspected `requests_search_tests.rs` reset-button visibility cases apply to Request history, not Async Jobs. No direct test of all Async Jobs reset defaults was found in these test files; runtime behavior remains unverified.
- Targeted Rust validation is deferred while existing Cargo work runs: Hub `route_action_sweep -- --ignored` PID 46280 remained live on a follow-up poll 10 seconds after discovery; other Cargo/rustc processes were also active. No process was stopped, and no new build was started. The previously observed live Async Jobs reset request was not polled or repeated.

### Async Jobs reset regression added; execution pending (2026-12-22)

- Added `async_job_filter_reset_restores_inventory_defaults_and_keeps_repository` in `desktop/src/tests.rs`. It exercises the real `reset_async_job_filters` method and asserts all seven defaults plus retained repository scope.
- `git diff --check -- desktop/src/tests.rs` passed. The focused Cargo test has **not run**: the separate DRD-OS Cargo build still has active `rustc`/`cargo` processes. This is source/test coverage added, not a passing receipt.
- Hub `review_diff` accepted the scoped review asynchronously as queued (`job_id=271627515a1d4c4dace386c484b15857`). No result was polled or claimed; manual source/diff review remains the only review evidence so far.

### AsyncJobManager inventory API fixtures (2026-12-22)

- `python -B -m pytest -n 0 -q tests/test_async_jobs.py::test_async_job_inventory_is_root_scoped_paginated_and_metadata_only` passed **1/1 in 0.87 s**. Temporary SQLite fixture verified root isolation, cursor pagination, state/action/period filters, progress/error metadata, and omission of payload/result bodies. It also checked disabled inventory reads existing rows without accepting new work.
- `python -B -m pytest -n 0 -q tests/test_async_jobs.py::test_async_job_inventory_rejects_unscoped_or_unbounded_filters` passed **1/1 in 0.42 s**. Temporary manager rejected relative root, unknown state/action, boolean numeric bounds, and an injected sort expression.
- Both tests use a fixture manager, fake scheduler and in-memory executor. They prove manager behavior for these cases, not cross-process persistence/recovery, a live service, or provider execution. No defect reproduced.
- `python -B -m pytest -n 0 -q tests/test_async_jobs.py::test_pending_result_directs_callers_to_wait` passed **1/1 in 0.84 s**. A delayed fixture `rag_index` job returns `in_progress=true`, `waiting=true`, `retryable=false`, `terminal=false`, and `next_action=wait`; the manager closes before the delayed worker dispatch. This validates the public result contract, not execution or completion of a RAG index job.
- `python -B -m pytest -n 0 -q tests/test_async_jobs.py::test_async_job_retry_requires_known_safe_review_failure_and_deduplicates` passed **1/1 in 1.03 s**. Temporary SQLite fixture admitted a retry only after a stored known safe scheduler-full review failure; repeated retry reused the first new job and retained the original task payload with a fresh request ID. Delayed fake dispatch; no model or external scheduler.
- `python -B -m pytest -n 0 -q tests/test_async_jobs.py::test_async_job_retry_rejects_unknown_unsafe_and_cross_root` passed **1/1 in 0.78 s**. Temporary SQLite fixture rejected retry of `outcome_unknown`, a failure marked not safe, and an otherwise safe failure from a different root; job count remained unchanged. No external scheduler or worker ran.
- At the latest process check, a separate `cargo test --manifest-path desktop/Cargo.toml` process tree (PIDs 3360/10504) was also active alongside DRD-OS compilation. Its filter and result were not visible in the command line; I did not stop it, attach to its output, or start another desktop build. The reset regression remains unexecuted.
- `python -B -m pytest -n 0 -q tests/test_async_jobs.py::test_async_submit_rejects_unavailable_or_malformed_resource_telemetry` passed **4/4 in 0.81 s**. Fake scheduler telemetry cases verified unavailable telemetry stays degraded/non-retryable and malformed or unknown resource facts reject admission without enqueueing. No GPU or provider was queried.
- `python -B -m pytest -n 0 -q tests/test_async_jobs.py::test_tick_recovers_legacy_cancelled_job_without_waiting_for_original_lease` passed **1/1 in 1.46 s**. A temporary manager starts with a persisted running job already cancelled and an unexpired lease; `tick()` retains uncertainty as `outcome_unknown` instead of starting another attempt. Fixture-only; no child worker or model ran.
- `python -B -m pytest -n 0 -q tests/test_async_jobs.py::test_recovery_requeues_persisted_job_once` passed **1/1 in 0.96 s**. A temporary SQLite manager recovered one persisted running job, completed it with an in-memory executor, preserved its supplied request ID exactly once, and did not enqueue model-scheduler work. This proves one-process fixture recovery, not crash-safe multi-process recovery or provider execution.
- `python -B -m pytest -n 0 -q tests/test_async_jobs.py::test_recovery_keeps_unkeyed_running_job_outcome_unknown` passed **1/1 in 0.38 s**. Recovery left a persisted running job without a request ID as terminal `outcome_unknown`, `retryable=false`, and made zero dispatch calls. Temporary SQLite only; no provider work executed.
- `python -B -m pytest -n 0 -q tests/test_async_jobs.py::test_mcp_retry_reaches_http_handler_and_durable_manager` passed **1/1 in 5.01 s**. The test drives the exposed MCP retry route through a monkeypatched client and real HTTP handler validation into a temporary AsyncJobManager; it verifies a retry record is created from the known safe failure. Client/server state and executor are fixture-backed; no live Hub or provider call.
- `python -B -m pytest -n 0 -q tests/test_async_jobs.py::test_review_diff_is_supported_as_async_job` passed **1/1 in 0.79 s**. The fixture manager accepts the `review_diff` action for durable async submission. It verifies admission only; no review computation or model ran.
- `python -B -m pytest -n 0 -q tests/test_async_jobs.py::test_success_finalization_uses_bounded_write_transaction` passed **1/1 in 0.80 s**. A fixture job completed with an in-memory executor; the test observed finalization use the configured 2-second bounded SQLite write transaction. No provider or live database.
- `python -B -m pytest -n 0 -q tests/test_async_jobs.py::test_failed_task_callback_runs_outside_async_job_write_lock` passed **1/1 in 1.14 s**. A fake task-store callback acquired a separate SQLite `BEGIN IMMEDIATE` while failure finalization ran, confirming the callback executes after releasing the manager write lock. Temporary database and fake executor only.
- `python -B -m pytest -n 0 -q tests/test_async_jobs.py::test_close_handles_running_pooled_dispatcher_without_losing_cleanup_state` passed **1/1 in 2.29 s**. A synthetic running `Future` caused close to report `cleanup_unconfirmed` and preserve cancelled state; after fixture completion, a second close confirmed cleanup. No real pool/provider.
- `python -B -m pytest -n 0 -q tests/test_async_jobs.py::test_concurrent_nested_async_submissions_share_execution_budget_capacity` passed **1/1 in 0.54 s**. Two concurrent child submissions shared a parent execution budget of one model call: exactly one was accepted, one returned `execution_budget_exceeded`, and parent usage was one. Threads and manager were fixture-backed; no model executed.
- `python -B -m pytest -n 0 -q tests/test_async_jobs.py::test_nested_async_handoff_persists_remaining_child_allowance` passed **1/1 in 1.72 s**. A fake parent executor handed off one child under the remaining execution allowance; persisted parent/child budget records retained the expected usage, limits and parent ID. No model execution.
- `python -B -m pytest -n 0 -q tests/test_async_jobs.py::test_nested_async_submission_insert_failure_rolls_back_parent_reservation` passed **1/1 in 0.87 s**. A temporary SQLite trigger forced child insert failure; the parent reservation rolled back, budget snapshots remained unchanged and no child row was created.
- `python -B -m pytest -n 0 -q tests/test_async_jobs.py::test_async_execution_does_not_consume_model_scheduler_slot` passed **1/1 in 0.88 s**. A fixture async job reached `done` while the synthetic model scheduler recorded zero calls, confirming job orchestration does not take a model scheduler slot. This does not measure live concurrency or GPU placement.
- `python -B -m pytest -n 0 -q tests/test_async_jobs.py::test_submit_returns_before_slow_async_execution` passed **1/1 in 0.85 s**. A fixture executor blocked on an event while submission returned under three seconds; the test released the worker before manager cleanup. This measures local async handoff only, not service latency.
- `python -B -m pytest -n 0 -q tests/test_async_jobs.py::test_success_finalization_checks_artifact_outside_async_job_write_lock` passed **1/1 in 2.99 s**. During a fixture success completion, the artifact-availability check obtained a separate SQLite `BEGIN IMMEDIATE`, confirming the external artifact read occurs outside the manager writer lock. Temporary database and fixture artifact store only.
- `cargo test --manifest-path desktop/Cargo.toml --locked --offline async_job_filter_reset_restores_inventory_defaults_and_keeps_repository` passed **1/1** (1,343 filtered out). It exercised the reset method directly: all seven filters returned to defaults and the selected repository remained unchanged. This is native source coverage; the installed desktop click-to-refresh flow remains unverified.
### Async Jobs reset button interaction regression added; execution pending (2026-12-22)

- Added `async_job_reset_button_restores_defaults_and_refreshes_first_page` to `desktop/src/views/requests.rs`. It clicks the rendered Reset filters button through egui/AccessKit, checks all reset defaults and preserved root, then checks the dispatched inventory request/key uses offset 0 and limit 50.
- `git diff --check` passed for the touched test/source and report paths. The UI interaction test has **not run** yet; it is source coverage only until the targeted Cargo test completes. Installed desktop behavior remains separate.
- `cargo test --manifest-path desktop/Cargo.toml --locked --offline async_job_reset_button_restores_defaults_and_refreshes_first_page` passed **1/1** (1,344 filtered out). Actual egui pointer input clicked Reset filters; all seven fields reset, root remained selected, and the dispatched read key matched the default inventory request at offset 0/limit 50. This validates current source UI harness, not the installed desktop binary or a live Hub refresh.
### Complete AsyncJobManager unit module (2026-12-22)

- `python -B -m pytest -n 0 -q tests/test_async_jobs.py` passed **122/122 in 20.42 s** (96 test functions including parametrized cases). This supersedes the earlier selected-case records as module-wide source evidence. Manager cases use temporary state and fixture executors/schedulers; the MCP/HTTP integration case monkeypatches the client/handler route. No external provider/model request was made.
- This cohort covers AsyncJobManager enqueue/status/result/inventory, retries, recovery, cancellation/cleanup, write transactions, nested budget propagation and admission. It does not prove live service behavior, cross-process crash recovery, or model/GPU execution.
### Complete Requests desktop view fixture cohort (2026-12-22)

- `cargo test --manifest-path desktop/Cargo.toml --locked --offline views::requests` passed **57/57** (1,288 filtered out). Current source cohort covers request history filters, trace paging, safe retained results, Async Jobs error refresh, and localized/accessibility paths; it includes the new reset-button click/refresh test.
- Egui/source harness only. Installed desktop rendering and the prior live trace offset anomaly remain unverified; the cohort proves the source UI dispatches the expected request contract, not that the installed adapter/backend applied it.

## Update — 2026-12-23 focused RAG and trace-page checks

- One live Local AI Hub 8.2.1 readiness read returned `hub_online=true`, Ollama online, `active_model=null`, `degraded=false`, and `vram_pressure=unknown`. This confirms service reachability only; it gives no inference or device-placement evidence.
- Two attempted live RAG probes were rejected at the MCP action-argument boundary with terminal, non-retryable HTTP 400 responses before invoking RAG: `search` rejected the irrelevant `limit` argument, and `list` rejected the irrelevant `root` argument. These probes did not test retrieval or workspace listing. The practical limitation observed is that the shared tool signature exposes arguments that are invalid for some actions; callers must follow each action's allowed-argument set.
- Focused local contracts: `python -m pytest -q -n 0 tests/test_mcp_rag_ingest_contract.py tests/test_debug_trace_search_paging.py` — **13 passed** in 4.69s. These use local fixtures/mocks and validate RAG MCP contracts plus trace-query scope/paging; they do not prove live RAG retrieval or installed desktop pagination.
- The trace-page offset mismatch observed earlier in the installed desktop remains unresolved. Source inspection confirms the desktop dispatch includes the offset in `/api/debug-traces` and the API applies SQLite `LIMIT/OFFSET`; the focused tests pass, so the remaining discrepancy is specific to the installed UI/service path and was not reproduced in this source-only run.

## Update — 2026-12-23 read-only coordination and artifact probes

- Live `local_ai_coord(action="client_status")` succeeded. The connected adapter reported `generic_mcp` / `Generic MCP Client`, `mcp_surface=stdio`, `instructions_integrated=true`, and `support_level=advisory`; it has no goal-system, hook, or token-tracking support. This is the adapter's self-report, not proof that its instructions were followed by every client.
- Live `local_ai_artifact(action="source")` returned the requested single source line with `complete=true`, `truncated=false`, and SHA-256 `6b0e35330134b29ef3c94b60eda9a64282c1bed9708308eefd2208cfb1f58bbd`. A longer range was returned in partial byte slices; the action supplied continuation offsets for most slices. Small exact ranges are the reliable retrieval unit under the response budget.
- Checked the previously reported full-suite PID 9748 with `Get-Process`: it is not running. No suite was started or stopped in this turn.

## Update — 2026-12-23 source paging contract and GPU status boundary

- `python -B -m pytest -q -n 0 tests/unit/test_source_slice_mcp_contract.py` passed **19**, with **1 skipped** because Windows symlink creation is not permitted. This covers source bounds, hash fencing, byte paging and response-budget trimming in fixtures.
- The live source range was assembled through successive byte offsets with the same file SHA. Its final offset returned `next_offset=null` but retained `complete=false`/`truncated=true`; the implementation marks nonzero-offset pages as truncated because they omit the earlier bytes. The continuation cursor is the usable end-of-range signal. This is ambiguous for clients reading only the last page, so no change was made without a clearer public contract; source paging itself worked.
- A live `gpu_reservation_status` probe was rejected before execution because the supplied `root` argument is not valid for that action. It provides no reservation evidence. Current live placement and reservation state therefore remain unknown; no retry or scheduler inference was made.

## Update — 2026-12-23 artifact metadata type error fix

- Live artifact metadata listing succeeded and returned five entries, but the page was truncated, so it was not treated as a complete inventory. A metadata-only binary `get` for one listed text `async-job` artifact returned terminal `artifact integrity check failed`. The listed entry had an empty MIME type; this was a type mismatch, not evidence that stored bytes were corrupt.
- Added `test_binary_metadata_reports_text_artifact_as_non_binary`; it failed before the fix because `ArtifactStore.get_binary_metadata()` classified a text artifact as an integrity failure. The implementation now returns `artifact is not binary` for records without a binary blob/MIME/encoding, matching `get_binary()`.
- `python -B -m pytest -q -n 0 tests/test_vision_artifacts.py` passed **35/35 in 13.15 s** after the fix. This exercises the source store and a temporary HTTP service, not the already-running installed Hub. No installation or service restart was performed.
- The two touched source/test files already had unrelated dirty changes before this patch; those edits remain intact. No files were staged or committed.

## Update — 2026-12-23 artifact wire and slice follow-up

- Rechecked the touched files; both source and test modules were already dirty from earlier work, and the evidence report remains untracked. No unrelated edits were overwritten or staged.
- `python -B -m pytest -q -n 0 tests/unit/test_artifact_wire_inputs.py tests/unit/test_artifact_multi_slice.py tests/test_artifact_json_pagination_contract.py` passed **38/38 in 8.11 s**. This extends the metadata-type fix's coverage with HTTP wire validation, multi-slice behavior and JSON artifact pagination fixtures; it does not exercise the installed artifact service.

## Update — 2026-12-23 live GPU reservation route discrepancy

- Read-only `python tools/hubctl.py service-status --ports --json` reported the service `running`, `hub_ready=true`, `status_stale=false`, `last_error=""`, and identified the supervisor and Hub processes under this checkout's `.venv`. No process was restarted.
- After the MCP `gpu_reservation_status` call was rejected for an invalid extra `root` argument, the single permitted native fallback POST to `http://127.0.0.1:11436/api/gpu-reservation` with `{"action":"status"}` returned HTTP 404. No repeated request was made.
- Current source registers `POST /api/gpu-reservation` and dispatches status to `scheduler.gpu_reservation_operation(action="status")`. `python -B -m pytest -q -n 0 tests/unit/test_gpu_reservation_status_snapshot.py tests/test_gpu_reservation_diagnostics.py` passed **15/15 in 1.03 s**. These are source/unit fixtures and do not resolve why the live endpoint returned 404.
- Live GPU reservation state and physical device use remain unknown. The source/runtime route discrepancy is documented and unresolved; no restart, reservation release, or GPU inference was attempted.

## Update — 2026-12-23 live readiness and route age clarification

- Fresh live status returned Hub 8.2.1 online, Ollama online, `active_model=null`, hardware profile `high`, `gpu_admission_state=background_lease`, and `vram_pressure=nominal`. Advertised capability entries remained grey while `operational_state=available`; this does not prove model quality or device placement. The status envelope was truncated, so the omitted capabilities were not inferred.
- The service supervisor's reported Hub start time was `2026-12-22T10:50:43Z`; current source files `src/local_ai_hub/http_route_registry.py` and `src/local_ai_hub/http_routes_post.py` have later modification times (`18:41Z` and `19:07Z`). This supports a stale-loaded-runtime explanation for the source/live GPU-route discrepancy but does not prove its exact cause. No restart or install was attempted.

## Correction — 2026-12-23 API port and installed trace paging

- The earlier 404 probes sent to port 11436 were aimed at the supervisor listener, not the Hub HTTP API. `Get-NetTCPConnection` showed port 11436 owned by supervisor PID 18396 and Hub API port 11435 owned by PID 2704. `GET http://127.0.0.1:11435/health` returned Hub 8.2.1 online. Therefore the earlier GPU-route 404 does **not** show that the live Hub lacks `/api/gpu-reservation`; the live GPU status remains untested. This correction supersedes the earlier route-absence interpretation.
- On the correct Hub port, direct read-only trace paging returned 100 records at offset 0 and 100 at offset 100, both successful, with zero overlapping trace IDs (total reported 6000).
- In the installed Local AI Hub desktop 8.2.1, the Requests → Request traces view initially showed `Offset 0 / 6002` and 100 loaded. After clicking `Next trace page`, it still showed `Offset 0 / 1606` and the same first trace ID. The changed total means the two desktop responses were not a stable paging snapshot; the offset nevertheless did not visibly advance.
- The installed desktop executable mtime is `2026-12-22T20:07:30Z`, while current `desktop/src/views/requests.rs` mtime is `2026-12-22T20:49:14Z`. The observed UI is older than the current source, so it does not establish a defect in the current checkout. The current targeted Rust regression was not rerun because other Cargo/rustc processes were already active. The app was returned to the original Endpoint analytics view with its `/api/ps` filter intact.

## Update — 2026-12-23 corrected-port live API and desktop interaction

- On the confirmed Hub HTTP port 11435, `GET /api/debug-traces?limit=100&offset=0` and the page at offset 100 both succeeded with 100 records; total was 6000 and trace IDs did not overlap. This is live backend paging evidence.
- A live installed-desktop click on `Next trace page` did not advance the rendered offset: after the click, accessibility reported `Offset 0 / 1606` and the same first trace ID. Its pre-click snapshot showed `Offset 0 / 6002`, so the changing totals mean this was not a stable snapshot comparison. The view was returned to the original Endpoint analytics screen and `/api/ps` filter.
- Read-only `GET /api/rag/workspaces?limit=50&offset=0` on port 11435 succeeded and returned a `workspaces` array of 43 entries with `total=43`. The earlier projection attempt looked for `items` instead of `workspaces`; it is not evidence about page length or duplicate IDs.
- Two Cargo processes (PIDs 39500 and 48220) were still running at the last process check. No further Cargo test was started, and neither process was touched.

## Correction — 2026-12-23 GPU reservation status on the Hub port

- After confirming the HTTP API is on port 11435, the native read-only `POST /api/gpu-reservation` status fallback succeeded. It reported `state=active` and included the record-specific keys `generation`, `owner`, `created_at`, and `expires_at`; the live status therefore had a reservation record. The summary intentionally omitted owner/generation values, and the expiry boolean value was not captured.
- This supersedes the earlier statement that reservation state was unknown due to the port-11436 404. Reservation presence is now observed; physical GPU/NPU execution and active inference remain unverified.

## Update — 2026-12-23 built-in doctor diagnostic

- `python tools/doctor.py --json` completed in 8.3 s as a read-only diagnostic (the Hub client is constructed with `auto_start=false`). Redacted summary: version 8.2.1, Hub online, Ollama online, no active model, seven MCP tool families found in the checkout, four of four orchestrator skill paths present, and one warning. Warning text was not retained in the bounded summary, so no interpretation is claimed.
- This exercises the built-in diagnostic against the current checkout/config and reachable Hub. It does not prove model inference, route parity, device placement, or installed binary provenance.

## Update — 2026-12-23 current-source trace paging regression

- After the previously observed Cargo processes exited, `cargo test --manifest-path desktop/Cargo.toml --locked --offline next_trace_page_advances_offset_and_dispatches_trace_page_read` passed **1/1** (1,345 filtered out). This current-source egui test verifies clicking Next increments the source state's offset to 100 and dispatches a `trace_page` request keyed with `"offset":100`.
- It does not exercise the installed 8.2.1 executable, the live adapter response-application path, or a full rendered response round trip. The installed UI still showed offset 0 after its live click; that remains an installation-level gap.

## Update — 2026-12-23 live Agent OS client capability report

- Called the live `local_ai_coord(action="client_status")` for the repository root. It succeeded and identified `generic_mcp` / “Generic MCP Client”, adapter `5.0-pragmatic`, `support_level=advisory`, `instructions_integrated=true`, instruction target `AGENTS.md`, and MCP surface `stdio`.
- The same response explicitly reports no goal system, reasoning-token reporting, shadow events, token tracking, hook support, or prompt-cache shield (`has_goal_system=false`, `has_reasoning_tokens=false`, `has_shadow_events=false`, `has_token_tracking=false`, `hook_support=none`, `prompt_cache_shield=false`). These are actual limits of this connected generic MCP client, not proof that other host adapters lack those features.
- This was a read-only live capability call; no task, lease, or client configuration was changed.

## Update — 2026-12-23 live Agent OS lookup results

- `local_ai_coord(action="memory_find")` completed successfully for the repository root and the scoped practical-verification query, returning `records=[]`. No matching project memory was available to reuse for this continuation.
- `local_ai_coord(action="plan_list")` succeeded but returned a partial page (`complete=false`, `has_more=true`, one visible record). The visible plan is “Pre-checked FP4 capability catalog” (`plan_382d8377f040`), which is unrelated to the practical function-verification goal. Because the response is partial, this does not establish that no other plan exists; no pagination request was made and no plan state was changed.

## Update — 2026-12-23 code-index probe argument rejection

- A live `local_ai_repo(action="code_index")` probe was sent with `mode="fast"`; the action rejected that unsupported argument before execution with terminal HTTP 400, `retryable=false`, and allowed arguments `action, extra_fields, include_code, limit, max_response_tokens, offset, query, response_profile, reuse_key, root`.
- Per the terminal-failure fallback rule, one bounded native fallback searched `tests/unit` for `code_index`. It found test references, but this does not verify the live repository index. The Hub action was not retried. No code change was made because the rejection was caused by the probe arguments, not a Hub defect.

## Update — 2026-12-23 live indexed repository search

- `local_ai_repo(action="search", query="client_status", limit=5)` succeeded with an empty result set. The response had `coverage_complete=false` and `truncated=true`; this does not establish that the term is absent from the repository.
- A distinct exact-symbol query, `get_binary_metadata`, succeeded and returned one source hit at `src/local_ai_hub/artifacts.py:879–889`. It also retained `coverage_complete=false` and `truncated=true`, so the hit is useful but repository-wide search completeness is not proven. Both calls were read-only; no retry was made with identical inputs.

## Update — 2026-12-23 live lease listing response

- `local_ai_coord(action="leases")` completed successfully for the repository root. The compact response contained only `success=true` and a request ID; it exposed no lease rows, total, or empty-state indicator. The call confirms action handling, but lease absence or inventory completeness cannot be inferred. No lease was claimed or released.

## Correction — 2026-12-23 evaluation report envelope

- A prior `local_ai_task(action="evaluation_report", evaluation_days=7)` call produced only the tool-layer message “Output exceeded the available model context and was truncated.” No structured result, completion status, or evaluation data was available. This call was not repeated; the evaluation report remains unverified.

## Update — 2026-12-23 artifact metadata regression recheck

- Re-inspected the current `get_binary_metadata()` implementation; the non-binary guard is still present after the surrounding worktree updates.
- Re-ran only `python -B -m pytest -q -n 0 tests/test_vision_artifacts.py -k binary_metadata_reports_text_artifact_as_non_binary`: **1 passed, 34 deselected**. This confirms the focused regression on the current checkout; it does not activate the source fix in the installed Hub.

## Update — 2026-12-23 complete artifact service unit module

- Ran `python -B -m pytest -q -n 0 tests/test_vision_artifacts.py` on the current checkout: **35 passed in 9.59 s**. This verifies the artifact module's fixture-backed binary/text metadata, storage and retrieval behavior, including the corrected text-artifact response. It does not exercise the installed Hub process or prove behavior for every artifact type in production.

## Update — 2026-12-23 canonical-plan and resident-model correction

- Read-only `local_ai_coord(plan_list)` pagination found active plan `plan_e2840d6c5f47`, “Unified Local AI Hub completion plan”, with 8 tasks: 6 in progress, 1 blocked and 1 done. Its `task_audits` acceptance requires open items to be verified or explicitly marked `NOT_VERIFIED` with an exact blocker. The plan was not edited.
- The plan record describes warm-Qwen alias-rebind E2E as unverified and says not to load/infer a model or restart Hub without explicit consent. A fresh live `local_ai_status` now reports Hub 8.2.1 online, `active_model=mimo-v2.6:9b-q4_K_M`, `gpu_admission_state=available`, and `vram_pressure=high`.
- Read-only Ollama `GET /api/ps` returned exactly one resident model, `mimo-v2.6:9b-q4_K_M`, with `size_vram=8366587902`, runner `llamacpp`, and expiry at 2026-12-22 22:50:49 +01:00 (6m42s after the 22:44:07 +01:00 status check). This is runtime API evidence that the model is allocated to VRAM; it does not identify a physical GPU by vendor/device. Qwen alias-rebind remains unverified, and no model was loaded or inference started.
- The plan tool’s `plan_get` returned the active task IDs and instructed using `plan_board_view`; a `plan_board_view` call including `plan_file_revision` was rejected with terminal 400 because that argument is not in the live action’s allowed-argument list. The plan was instead inspected through a bounded exact source read; no plan mutation was attempted.

## Update — 2026-12-23 prior full-suite failure triage boundary

- The exact `.pytest_cache/v/cache/lastfailed` file exists and was last written at 2026-12-22 22:49:25 +01:00. It contains a large set of cached test IDs (including preprocessing, embedding, Laya, setup, router and other areas), not a 13-case manifest tied to the historical full-suite invocation. The cached list cannot identify which 13 failures from that specific run remain reproducible, so no module was selected from it as a definitive reproduction target.
- No full suite was rerun. The historical 13 failures remain unreconciled until a command-scoped failure artifact or an approved targeted reproduction map is available; targeted testing can continue for independent current features.

## Update — 2026-12-23 indexed search for open audit labels

- Queried live `local_ai_repo(action="search", query="NOT_VERIFIED", limit=10)` and followed its explicit `next_offset=1` page. The two pages returned only one source snippet each (from `app_status.py` and `diagnostics_export.py`), no audit-report hit, and both marked `coverage_complete=false` / `truncated=true`. Page 2 had `has_more=false`.
- This confirms the live indexed search can paginate, but its incomplete coverage and weak match set cannot inventory all open audit items. No source or plan changes resulted from the search.

## Update — 2026-12-23 compact one-day evaluation report

- A distinct one-day `local_ai_task(action="evaluation_report", evaluation_days=1, response_profile="minimal")` request completed successfully with a complete, non-truncated result. Its window contained 81,148 events and 238 inference events, but zero matched tasks; both Hub-off and Hub-on cohorts had zero records, tests evaluated, and quality evaluations.
- The report returned `verdict=insufficient_evidence`; its gate returned `verdict=hold`, `reason=insufficient_matched_tasks`, with a minimum of 10 matched tasks. This verifies report generation, not evaluation quality or a passing gate. No inference was started by this read-only report request.

## Update — 2026-12-23 evaluation-match implementation lookup

- A live indexed search for evaluation matching returned a README fragment and a `defaults.toml` fragment, not the matching implementation; all pages observed so far retained `coverage_complete=false`. No source-level conclusion can be drawn about why the one-day report matched zero tasks. The source was not modified and no additional evaluation rows were created.

## Update — 2026-12-23 evaluation outcome fixtures

- The targeted test module was located at `tests/unit/test_service_eval_outcomes.py`; `python -B -m pytest -q -n 0 tests/unit/test_service_eval_outcomes.py` passed **11/11 in 1.07 s**.
- These fixtures verify local evaluation-outcome service contracts only. They do not explain the live one-day report's zero matched tasks. An initial source lookup guessed a nonexistent module path; a bounded filename fallback found `service_eval.py`, but the indexed search did not identify the report's matching implementation. No source was changed based on the empty live cohort result.

## Update — 2026-12-23 evaluation report dispatch contract

- Exact current source in `src/local_ai_hub/mcp_tools_task.py:369–370` maps `evaluation_report` to a compact read-only `POST /api/evaluation` request with `action="report"` and the requested `days` value.
- The one-day live response is therefore evidence for report dispatch and aggregation output, but it does not itself tell whether zero task matches came from missing request identity, absent cohort records, or a filter defect. No `evaluation_record` write was issued.

## Correction — 2026-12-23 evaluation route registry

- The complete relevant source slice in `src/local_ai_hub/http_route_registry.py:115–123` registers `/api/evaluation` as `post_evaluation_1`. The earlier tentative concern that the route was missing came from an incomplete excerpt and is withdrawn; the successful live one-day report also confirms dispatch works.
- The open issue remains the cause of zero matched evaluation tasks, not route registration.

## Update — 2026-12-23 evaluation handler binding lookup

- Exact indexed query for `post_evaluation_1 handler boundary` returned no results and `coverage_complete=false`. The route itself is registered and the live report request succeeds, but indexed evidence does not establish its handler binding. This is a retrieval limitation, not evidence of a route defect.

## Update — 2026-12-23 Client Status desktop interaction interrupted

- The running desktop was on Settings → Client integrations. Clicking the read-only `Client status` button changed the Operations indicator to `2 operations — running`; the client-status UI result was not visible yet.
- The user stopped Computer Use with the physical Escape key before the Operations drawer/result could be inspected. This UI path is **NOT_VERIFIED**; the two operations are not confirmed complete or cancelled. No further desktop action was taken.
- Separate live MCP evidence still confirms `local_ai_coord(action="client_status")` succeeds for the generic MCP client, but that does not verify the desktop UI workflow.

## Update — 2026-12-23 live model catalog latency and status transition

- A read-only `GET /api/models` on the Hub port succeeded once, but its broad JSON output was truncated by the command-output limit before the full catalog/count could be retained. The visible rows were installed Ollama models and showed `loaded=null`.
- A second narrowed `GET /api/models` projection with a 5-second timeout expired before returning a result. It was not repeated.
- A separate lightweight `local_ai_status` then succeeded: Hub 8.2.1 and Ollama online, `active_model=null`, `vram_pressure=nominal`, `gpu_admission_state=background_lease`. Earlier `/api/ps` had shown Mimo resident with expiry about seven minutes later; the later status is consistent with natural unload but does not independently confirm it. No model was loaded or inference started.
- Model-catalog functionality is only partially verified: one successful but truncated listing and one timeout; full count and consistent `loaded` semantics remain unverified.

## Update — 2026-12-23 live capabilities endpoint

- Read-only `GET /api/capabilities` succeeded on the live Hub and returned version 8.2.1, MCP surface `compact`, a capability generation ID, 13 capability keys, 14 feature keys, and one model-capability row.
- Every returned capability (`search_summaries`, `semantic_analysis`, `advisory_text`, `repository_review`, `cross_file_design`, `vision`, `transcription`, `code_generation`, `automation`, `reranking`, `bounded_local_work`, `embedding_retrieval`, `bounded_assistance`) reported `available=true`, `operational_state=available`, while `state=grey`. The only explicit model row was `vision -> mimo-v2.6:9b-q4_K_M`.
- This verifies the capability inventory endpoint and its response shape. It does not prove that the 12 other capabilities can complete live work, or establish their quality, latency, or device placement. No inference was started.

## Update — 2026-12-23 live metrics endpoint

- Read-only `GET /api/metrics` returned HTTP 200. Its response was about 19.8k characters and includes detailed session history, so a raw terminal dump was truncated; a reduced JSON projection succeeded.
- The 30-day summary reported `enabled=true`, 10 sessions, 306 aggregate events, 0 cache hits, 1,333 failures, 16,011 observed outcomes and 0 unknown outcomes. These fields have different scopes (for example, per-session counters also appear in the response), so they are retained as reported values and not treated as a single comparable event population or as a performance baseline.
- The endpoint and bounded summary projection work. Full session detail and completeness of every optional metrics section were not verified.

## Update — 2026-12-23 dedicated resident-model inventory

- Read-only `GET /api/models/resident` succeeded and returned `loaded_models_available=true`, `loaded_model_inventory_partial=false`, with one resident entry: `mimo-v2.6:9b-q4_K_M`, backend Ollama, 8,366,587,902 bytes in VRAM, context 65,536, `gpu_fraction=1.0`.
- A subsequent lightweight `local_ai_status` agreed that Mimo was active and reported `vram_pressure=moderate`, `gpu_admission_state=available`. An earlier status a short time before reported `active_model=null` and nominal pressure; the cause of the transition is unknown and no model was loaded or inference started by this audit.
- The earlier `/api/models` catalog response showed the same installed model with `loaded=null` while `/api/models/resident` reports it loaded. Therefore the catalog's nullable `loaded` field cannot be used alone as residency proof or non-residency proof; the dedicated resident inventory supplies the current detailed evidence.

## Update — 2026-12-23 doctor quarantine warning detail

- Read-only metadata inspection found exactly eight zero-byte quarantine artifacts matching the doctor warning: seven `state/cache.sqlite.corrupt-*` files and one `state/rag.sqlite3.corrupt-source-20261216.bak-wal`. Their modification times are 2026-12-16, so they are not current database files.
- Two other zero-byte WAL files (`state/rag.sqlite3-wal`, `state/recovery.sqlite3-wal`) are current database sidecars and were kept distinct from the quarantined set.
- This confirms the doctor warning is backed by stale quarantined artifacts; it is not evidence that the current cache/RAG database itself is empty or corrupt. No cleanup or deletion was performed. The warning remains until an authorized cleanup action removes those artifacts.

## Update — 2026-12-23 direct lease inventory resolution

- Read-only `GET /api/leases` completed successfully and returned `success=true`, `leases=[]`, `waits=[]` for the current observation. This resolves the earlier uninformative compact `local_ai_coord(action="leases")` response: there were no listed active leases or waits at the time of this direct endpoint check.
- No lease or wait was created, claimed, or released. The zero-count result is point-in-time evidence only.

## Update — 2026-12-23 Agent OS daemon query contract

- A first read-only `GET /api/agent-state/daemons` probe without a root returned terminal 400 `root_required`. A second probe with root but no task ID returned terminal 400 `invalid_daemon_query`; the endpoint requires canonical `task_id` and accepts optional `daemon_id`.
- The bounded valid query for the known plan task ID `task_audits` completed successfully and returned `daemons=[]`, `count=0`, `total=0`, `complete=true`, `has_more=false`. This verifies the daemon query route and its input contract for that task. It does not establish that no daemons exist for other tasks.
- No task or daemon state was changed.

## Update — 2026-12-23 live scheduler and async-job status

- Read-only `GET /api/live/status` returned HTTP 200 with `success=true`, Hub online, `degraded=false`, `snapshot_cached=false`; scheduler, async-job, and Agent OS dependencies all reported `degraded=false`. HTTP concurrency was 1 active of 64, with 0 rejected requests.
- The status snapshot also reported Agent OS `healthy`, 7 active tasks out of 465 total, 0 incidents, and 7 memory records; work orchestrator had 0 active workers. These are aggregate snapshot values and do not identify which external task owners are active.
- Aggregate async-job state counts reported 2 cancelled, 18 done, 413 expired, 151 failed, and 254 `outcome_unknown`. The endpoint did not expose per-job identities in this reduced view. No unknown job was polled, retried, retrieved, or otherwise changed; the counts are recorded as returned and not interpreted as a complete recent-window population.

## Update — 2026-12-23 async-job inventory route boundary

- A read-only `GET /api/async-jobs?limit=20&offset=0` returned terminal 404. The current POST route registry includes `/api/async-jobs`, but the live repo index did not locate its handler contract. No speculative POST/action was sent.
- `/api/live/status` provides aggregate async-job counts, but not per-job identity/age in the reduced response. Individual async-job inventory therefore remains **NOT_VERIFIED**; no job with `outcome_unknown` was polled or retried.

## Correction — 2026-12-23 async-job inventory now verified

- The POST handler source identifies `/api/async-jobs` action `inventory` as read-only and no-recovery-claim. A request without `root` returned terminal 400 `root is required`; the corrected bounded request with the repository root, `limit=1`, `offset=0` succeeded.
- The inventory returned `total=207`, `has_more=true`, `next_offset=1`, and one item: job `65f8d6b1423e485386991b06d810d491`, action `review_diff`, state `outcome_unknown`, attempt 1, progress 0.0, with error details available. Its result/error was not fetched and the job was not retried, resumed, cancelled, or otherwise mutated.
- This supersedes the earlier statement that the individual inventory route was unverified. Only the first item/page is evidenced; the complete 207-item listing and reconciliation with `/api/live/status` aggregate outcome counters remain unverified. The aggregate counters and inventory total have different apparent scopes and are not assumed to be contradictory.

## Async inventory pagination follow-up

The second read-only inventory page (`limit=1`, `offset=1`) returned one `failed` item, `has_more=true` and `next_offset=2`. Its total was 137, versus 207 in the previous first-page observation. The inventory changed or the totals have differing scopes. A stable snapshot across pages is unproven. No job was fetched or retried.

## Async inventory regression fixture

Focused inventory tests initially failed because the fixture submitted a model-dependent `reason` job without an enabled capability. The inventory test now isolates storage behavior from model capability admission by stubbing that admission check on its test manager. Both inventory tests passed with `python -B -m pytest -q -n 0 tests/test_async_jobs.py -k inventory`. The production admission gate remains unchanged. Live totals are root scoped, and pagination has no snapshot token.

## Async job fixture configuration follow-up

The complete async job module initially had 81 failures with the implicit low hardware profile. Test fixtures now explicitly select the high profile for model-dependent actions. Three tests that assume one model call now request that budget explicitly. The complete module passed with 122 tests in 20.91 seconds. These are isolated fixture tests. No production admission rules or live jobs were changed.

## Evaluation matching source and regression

The current `telemetry_events.py::_evaluation_summary` matches explicit evaluation records by identical task ID and both `hub_on` and `hub_off` cohorts. Inference event counts alone cannot satisfy that gate. The live zero count does not establish whether records were absent or unpaired. `python -B -m pytest -q -n 0 tests/test_evaluation_records.py` passed 6/6, including pairing and promotion fixtures. No production evaluation records were added.

## Desktop evaluation display

The focused desktop evaluation report tests passed 4/4. They cover preservation of the capped window and gate, and incomplete or unavailable states. Rendered desktop behavior remains unverified following the user interruption.

## Local security and tenant isolation fixtures

The focused local security, debug protection and HTTP tenant binding modules passed 47/47 tests. This covers the tested source boundaries with fixtures. Installed service security configuration and remote access behavior remain unverified by these tests.

## Recovery integrity fixtures

Recovery journal write behind, SQLite transaction recovery and update transaction recovery passed 29/29 focused tests. These fixtures do not establish recovery of the installed service or authorize a live restart.

## Work ownership and fencing fixtures

Focused work orchestration, fencing and bounded admission fixtures passed 16/16 and 12/12 in two serial runs. These cover the tested ownership and admission contracts using fixtures. Live distributed work execution and GPU admission remain unverified by these runs.

## Git Change Intelligence verification

Git billing and arbitrary revision fixtures passed 13/13. The Git Change Intelligence module passed 80 tests with 2 skips for POSIX file names and executable modes unsupported on Windows. The tests use temporary repositories. Live publication was not exercised.

## Evidence and impact analysis fixtures

Evidence integrity and source slice contracts passed 30 tests with one Windows symlink permission skip. Affected test selection, reachability and refactor impact fixtures passed 46/46. These checks cover isolated source contracts. The skipped symlink case requires a host with symlink permission.

## Live Git inspection

Hub git_status succeeded on master with 88 modified entries, 7 grouped untracked entries and no staged changes. Native git status reported the same counts. With untracked files expanded, native Git reported 3967 files. Hub git_diff on tests/test_async_jobs.py returned a truncated hunk summary. The initial git_status request rejected the unsupported limit argument with terminal 400.

## Async inventory read consistency

The inventory count and row query previously used separate SQLite read snapshots. An explicit read transaction now keeps both queries consistent within one response. A regression test deletes a job from a second connection between the queries and verifies the first response retains its snapshot and the next reflects the deletion. The three inventory tests passed. Separate page requests can still observe changes. The installed service has not been updated.

The complete async jobs test module passed 123/123 after the inventory snapshot fix. This was an isolated serial test run.

## MCP surface contract verification

RAG/work actions, lifecycle contracts, cross-project actions, Codex schema visibility and action schema parity passed 70/70 focused tests. These tests cover schema and dispatch contracts. Live model-backed execution remains dependent on the configured backend.

## Command authorization fixtures

Command receipt validation, failure diagnostics, policy extraction, synthetic receipt rejection and task scope grants passed 35/35 focused tests. These fixtures verify local contracts. Live privileged execution was not attempted.

## RAG workspace contracts

Workspace HTTP paging, routing and resolver tests passed 34/34 in a serial run. This verifies fixture-backed contracts. Live retrieval quality and model-backed indexing were not exercised. The first run's output was truncated, so the focused run was repeated with output captured outside the repository.

## Scheduler admission and evaluation recording

Scheduler fairness, definitive admission, scoped resources and execution timing passed 36/36. Async resource admission, submission contention and external reservation status passed 14/14 using isolated fixtures. No live GPU lease was changed.

Evaluation recording previously returned success even when telemetry was disabled or its queue rejected the entry. It now reports the rejection. Evaluation and desktop report tests passed 12/12, including both new regressions. Successful recording means queue acceptance, not confirmed durable storage. The installed service was not updated.

## Configuration and state migration

Configuration migration, state migration composition, registry and resilience, and repository plan storage recovery passed 198 tests with 1 skip in 65.58 seconds. Windows lacked symlink creation privilege for the skipped case. Tests used temporary fixtures. No live state was migrated.

## Code index and search contracts

Index transactions, incremental reclamation and metadata, ignored paths and empty state passed 13/13. Search ranking, coverage bounds, entrypoints and related-file demand passed 37/37. These checks use temporary repositories or fixtures. Live index completeness and retrieval quality remain unverified.

## Git commit execution and preflight

Commit execution and preflight passed 47/47 in 224.60 seconds. Temporary Git repositories exercised local commit execution, tree identity, foreign staging and publication-boundary failure handling. Some collaborators are mocked in these fixtures. No commit or publication was performed in the shared checkout.

## Git staging execution

Stage execution passed 12 tests in 147.03 seconds using temporary repositories, including interrupted staging atomicity and partial-hunk preservation. One linked-worktree test was deselected to respect the no-new-worktrees instruction. No shared index was staged.

Index-tree intent, change ledger, plan projection and dependency coverage passed 32/32 focused tests.

## Live adoption and stored benchmark summaries

Read-only GET /api/adoption returned success and available, with current collection enabled and historical coverage unknown. GET /api/benchmark/summary reported available with stored timing, model and token-count metadata fields. No benchmark or inference was started. These responses do not prove historical coverage or current model performance.

Adoption attribution, metrics and guidance passed 29/29 focused tests.

## Surface inventory and scoped live state

Source inventory check passed with 673 coverage rows and no drift. This checks registration consistency, not execution of every operation.

Live GET /api/mode reported active, not degraded. Root-scoped incidents returned an empty incidents array without pagination metadata. Root-scoped swarm listing returned zero rows with complete pagination metadata. The scoped task listing exceeded its 20-second client timeout; its outcome was not established and the request was not repeated.

Source review after the task-list timeout found that normal scoped listing may refresh the Agent OS projection when project state exists. History mode disables that refresh. The observed timeout alone does not establish whether the installed service performed a refresh or why it was slow.

## Incident HTTP limit validation

Invalid or out-of-range incident listing limits now return a terminal 400 before reading canonical records. Incident HTTP and scoped listing tests passed 32/32, including four new invalid-limit cases. The installed service was not updated.

Incident filtering also previously occurred after the limit, which could hide matching records. The canonical filter now runs before truncation and rejects invalid boolean filters. The expanded incident run passed 33/33. The earlier 32/32 result predates this fix.

## Task scope timing follow-up

One local read-only sample on this checkout took 174.5 ms for scope capture and 74.5 ms for projection generation over 124 records. These isolated timings do not explain the live task-list timeout. No live task request or projection rebuild was repeated. Added invalid resolved-filter regression; incident tests now pass 34/34.

## SSE deadline validation

Non-finite SSE timeouts could bypass deadline comparisons. Stream initialization now rejects non-finite timeouts and non-positive or non-finite configured maximum durations before subscribing. SSE lifecycle and event-stream tests passed 36/36, including seven new cases. No live stream was opened.

HTTP dispatch tests additionally verified 400 responses for NaN, infinities and nonnumeric SSE timeouts before subscription. SSE lifecycle module passed 21/21.

## Symbol callgraph follow-up

A literal test-reference scan of the existing surface audit found four HTTP operation entries without an exact route literal in tests. This heuristic does not establish coverage. The live symbol-callgraph GET exceeded 15 seconds and was not repeated. The cause remains unknown.

A temporary indexed Python fixture now verifies caller and callee edges. The engine now reports code index unavailable when no index is configured instead of returning an empty successful graph. Both new tests passed. The installed service was not updated.

GET and POST callgraph dispatch returned identical edges over a temporary real index. The test substitutes authorization and service wiring, so production authentication and cache behavior remain unverified. Expanded callgraph suite passed 3/3.

Callgraph service cache keys now include code-index generation. A real index update with a fixed repository fingerprint invalidates the previously cached empty result. The expanded suite passed 4/4 with the real in-memory single-flight cache and a controlled fingerprint.

A three-second OS sample of the live Hub process showed 3.19 CPU seconds, about 700 MiB working set and 97 threads. The last 1,000 hub.log lines contained 48 task-list route references and no callgraph route reference. These observations do not establish the timeout cause. No process was restarted.

## Query expansion HTTP scope

An HTTP dispatch fixture exercised the real query expansion service across two temporary roots and two session IDs. Focus symbols remained scoped. The HTTP fixture substitutes authorization and recovery. Together with the service-context tests, 92/92 passed. No model was invoked.

## Callgraph result bounds

Negative SQLite LIMIT values can select without a bound. Callgraph service and direct engine now enforce the shared 1–200 page-size limit. HTTP POST returns 400 for invalid values without querying the index. Callgraph, affected-test and query HTTP fixtures passed 15/15, including six invalid-limit cases. Installed Hub unchanged.

Real loopback HTTP testing exposed that query expansion skipped the standard repository-root binder. The route now binds a supplied root before dispatch. TCP tests verified allowed roots, session separation, forbidden root and cross-origin rejection with a minimal app and stub telemetry. The combined query and callgraph run passed 103/103.

Callgraph loopback TCP test additionally exercised real root authorization, cache hits, index-generation invalidation and invalid-limit rejection. It uses a minimal app with stub telemetry and a controlled repository fingerprint. Callgraph suite passed 11/11.

## CLI staging workflow

A real hubctl subprocess ran stage-preview and stage-apply against a temporary Git repository. The index stayed unchanged during preview and matched the preview tree after apply. The test passed in 29.54 seconds. An earlier changes-summary attempt used the Hub client and timed out at the caller after 30 seconds. Its server outcome is unknown and it was not repeated. No shared repository index was staged.

The same CLI fixture now also ran sequence-preview and sequence-apply with the reviewed digest. The resulting temporary commit had the exact preview tree and a clean worktree. Full local CLI fixture passed in 49.47 seconds. No shared commit was created.

CLI exact-tree verification now also passed in the temporary repository. Applying with a verification manifest before a receipt was rejected, sequence-verify executed the fixture command, and apply consumed a receipt for the resulting tree. Final run passed in 79.54 seconds. Two earlier attempts exposed incorrect test response-field assumptions. Another hit a stale staging observation; the fixture now uses different-length file contents to avoid a possible Git stat race. The original cause was not conclusively established.

The CLI fixture now also tracks a project git_commit policy. A mismatched verification manifest was rejected, publication without a receipt was rejected, and the configured command passed on the exact materialized tree before publication. Final test passed in 84.76 seconds.

## Delivery budget validation

HTTP delivery accepted non-finite and negative latency/queue budgets, which could disable admission limits. Both fields now require finite nonnegative numbers. Focused delivery/history/SLA tests passed 52/52, including 12 invalid-budget cases. This is checkout evidence; the running service was not changed.


Delivery budget validation was also exercised over loopback TCP through the HTTP handler. Invalid budgets are rejected before telemetry history is read. The expanded run passed 53/53. Recovery claiming and telemetry are stubbed in the TCP fixture; no model ran.


## Lossless file routing over TCP

A real loopback HTTP request with an actual lossless router exposed that rejected traversal was reported as an internal error. File routing now supplies 403 for traversal, 404 for missing files and 400 for invalid paths. The expanded focused run passed 15/15, including TCP cache reuse, confinement and error status checks. The short fixture did not invoke a model. Recovery claiming and telemetry were stubbed.


## Speculative cascade callback boundaries (LAH-010/011)

Focused callback tests passed 19/19. Boolean tokens are rejected, refined and accepted sequences are bounded by the requested window, and invalid or non-finite baseline latency leaves measured speedup unknown. Tests use synthetic callbacks. Actual model speedup and equivalent-workload baseline remain unmeasured.


## Speculative draft integration

Source inspection found no runtime callers of HierarchicalSpeculativeCascade. The actual speculative_draft service uses sequential text generation for opt-in draft/refinement. Its tests do not establish native token-level speculative decoding. A very large JSON review confidence could overflow finite-number conversion; range validation now rejects it safely. The focused service cohort passed 38/38 with synthetic generation responses. No model benchmark was run.


## Test selection and cache (LAH-037)

The opt-in result cache previously omitted non-Python test fixtures and packaged resources from its dependency signature. It now includes them, excluding interpreter caches. A subprocess regression changed a fixture after a cached pass and confirmed the test ran and failed. The isolation module passed 3/3. A targeted critical-marker collection selected 2 of 41 tests. External files and arbitrary environment dependencies are not fully fingerprinted; release and CI runs must remain uncached.


## Telemetry modes (LAH-035)

Focused telemetry mode, model-attempt and evaluation tests passed 38/38. Disabled recording creates no state directory or writer; minimal mode uses memory without SQLite; full mode initializes SQLite and flushes events in temporary state. No installed telemetry database was changed.


## CI selector checks (LAH-002)

The current CI workflow has 184 referenced files and 195 distinct selector tokens. File-existence validation passed. A real collection of the llama runtime selector selected 1 of 112 tests. The no-collect report now counts declared node selectors accurately. Selector and CI outcome fixtures passed 12/12, including stale-selector rejection. Full workflow execution and hosted CI remain unverified.


## CI false-green guards (LAH-003/004)

JUnit validation now rejects all-skipped suites and invalid counts. Coverage validation rejects skipped, empty and unmeasured reports. Focused CI checks passed 19/19. A real pytest-cov JSON report was accepted by the CLI with 64 covered lines of 113 statements. Hosted CI and its complete coverage export remain unverified.


## Marketplace tree hygiene (LAH-001)

The canonical .agents marketplace exception now rejects nested .git metadata as well as other extra directories. Focused release-tree tests passed 6/6 in normal and strict modes. This verifies temporary directory fixtures, not a clean release tree.


## SQLite process interruption (LAH-028)

A child process exited abruptly before or after commit against a temporary WAL database. Recovery preserved exactly committed rows, passed quick_check and accepted a subsequent write. SQLite recovery and async outcome/budget cohorts passed 45/45. This tests process termination, with physical power loss and distributed fencing still unverified.


## Client timeout preflight (LAH-029)

SDK request/get now reject invalid, negative and non-finite timeout values before transport or autostart. Stream iteration raises ValueError for the same invalid values. Focused timeout, monotonic deadline and autostart tests passed 25/25. This does not establish a single deadline across every backend.


## Live endpoint statistics

One read-only GET to /api/telemetry/endpoint-stats with the checkout root, scope=active and unused=0 returned success and 224 items. The response exposed latency-method and scope metadata. Individual statistics and historical completeness were not independently validated. No retry or model call was made.


## Live telemetry timeline paging

Read-only GET /api/telemetry/timeline returned success with has_more=true. A one-row page and its before_id continuation each returned one distinct ID in descending page order. Event contents were omitted from the evidence. Full history and concurrent-write consistency remain unverified.


## Live desktop resources

One read-only GET /api/desktop/resources succeeded. CPU was warming, memory basis was unique, and the shared backend was reported separate. GPU reservation status responded successfully. A steady CPU measurement and physical GPU attribution were not established by this sample.


## Agent OS canonical memory reads

Source review found the HTTP canonical memory reader opened a write-capable knowledge store and probed Git checkout identity. It now opens the read-only store. A real temporary canonical record was retrieved while Git probing was forbidden. Memory and HTTP identity tests passed 53/53. The live memory endpoint was not queried because the installed process may still use the earlier reader.


SDK transport follow-up: client transport, scoped identity and timeout validation passed 115 tests with 1 skip. The skipped Windows directory symlink case lacked creation privilege (WinError 1314). No Hub service was started by these fixtures.


## Agent event history live boundary

One scoped historical GET for an existing task stream exceeded the 12-second client timeout. The server outcome and cause are unknown; the request was not repeated. The task identity binder can read stored task state before event paging. Local event paging, snapshot and failure contracts passed 24/24. This does not resolve live latency.


Canonical memory follow-up: real loopback HTTP retrieved a synthetic repository record and rejected an unauthorized root. The two focused tests passed. This uses a temporary state store and stub telemetry.


Follow-up verification: canonical Agent OS memory HTTP scoping and project-memory tests passed 54/54. Release-tree hygiene tests passed 26/26, including the nested .git rejection and canonical marketplace allowance.


Dependency audit boundary: focused local static dependency audit passed 1/1 against a temporary project. The live API was not called because its default OSV integration can make external requests. Hosted advisory freshness and live HTTP behavior remain unverified.


## Live system hardware endpoint

GET /api/hardware/system succeeded twice. It returned CPU, RAM, GPU, iGPU, NPU and OpenVINO fields. One response reported 16 CPUs, 88% CPU utilization, three GPU entries, and no iGPU/NPU/OpenVINO devices. GPU entries are endpoint inventory claims and were not matched to physical devices or driver health.


## Live GPU detail endpoint

GET /api/hardware/gpu returned available=true and aggregate fields for vendor/backend, GPU name, utilization, VRAM and thermals. It returned no per-device list. The response was not reconciled against physical device APIs, so model placement and hardware identity remain unverified.


## Live one-day metrics

GET /api/metrics?days=1 returned success with a metrics object and events=223. The object exposed percentile, failure, queue, cache and accounting sections. The response is a bounded aggregate, not proof that all underlying telemetry is complete or that cost estimates equal provider billing.


## Live process health

GET /health returned success and Hub version 8.2.1. GET /api/status?scope=process returned a fresh, uncached snapshot with Hub and Ollama online, loaded model inventory available and degraded=false. This is a point-in-time status response, not inference quality or GPU placement proof.


## Update controller checks (LAH-030)

Focused desktop and managed update suites passed 34/34 using the checkout's existing `.venv` and serial pytest (`-n 0`). Coverage exercised candidate freshness and revision pinning, report reads, checkout protection, install handoff behavior, GET status dispatch and POST authorization boundaries. No update was installed and no service was restarted. The plain global Python lacked `psutil`; direct pytest also inherited configured xdist flags without an available plugin, so both attempted commands failed before collection. The repository virtual environment resolved both setup issues without installing dependencies.

The GET route calls `controller.status()` with defaults. For an eligible install, the first GET can start a background release check; later checks are cached for 30 minutes unless refreshed. Desktop GET additionally requires loopback plus the native desktop marker and absence of browser fetch/origin headers. Managed GET requires loopback and canonical local authorization. New handler fixtures verified both GET status dispatches; they do not prove a real installed desktop request. A live GET was not issued because it could start a network-backed release check; installed update availability and GUI rendering remain unverified.

## Managed updater lifecycle fixtures (LAH-031)

The complete `tests/test_update_install.py` module passed 72/72 serially in 10.57 seconds using the checkout `.venv`. It covers preflight isolation, payload revalidation, confirmed-stop ordering, migration and rollback journals, consecutive migration steps, persisted backup preference, lock exclusion, desktop handoff sequencing and recovery identity checks. Fixtures use temporary installation/state paths and controlled service runners. This verifies updater orchestration contracts in the checkout; it does not verify the installed scheduled task/systemd/launchd service, real release download, or operator-installed rollback. No update, service stop, or restart was performed.

## Release discovery and updater CLI fixtures (LAH-032)

`tests/test_auto_update.py` passed 26/26 serially in 1.62 seconds. This exercises mocked release metadata and wheel responses, local temporary Git checkout, JSON check/apply CLI paths, stale candidate rejection, retained-attempt recovery and installer handoff. No external release was fetched and no install was applied to the checkout or running Hub. These fixtures do not establish current upstream release availability or real scheduled-service execution.

## Current desktop window visibility boundary

Read-only process inspection found the existing `local-ai-hub-desktop` process (PID 32564) running from `bin/desktop/8.2.1/local-ai-hub-desktop.exe`. Computer Use `list_apps()` and `list_windows()` returned no Hub window. I did not launch a second instance or send UI input. This confirms the installed process exists, but its current rendered flows could not be inspected through the available UI surface. Installed desktop interaction remains unverified for this observation.

## PubSub cross-process replay correction (LAH-033)

The earlier note that existing-message replay was unverified is superseded. The `tests/test_agent_events.py`, `tests/unit/test_pubsub_bounded_lifecycle.py`, `tests/unit/test_pubsub_filter_presence.py`, and selected durable-contract cohort passed 73/73 (`-k "pubsub or wait_for_event_null_filter"`). A new child-process test publishes into a temporary SQLite store, exits, then a separate parent-process `SwarmPubSub` instance reads the message with its ID, payload, sender and sequence cursor intact. This proves clean process-to-process durable replay, not power-loss recovery or concurrent cross-process subscriber delivery.

Source inspection found no separate consumer acknowledgement method or endpoint. Durable polling accepts the caller's `after_seq` and returns the next cursor; consumers control progress by supplying that cursor on a later poll. Treat explicit durable consumer acknowledgements as unsupported rather than unverified.

The desktop process remains responsive, but its Windows `MainWindowHandle` is zero and `MainWindowTitle` empty; Computer Use listed eight visible windows and no Hub window. The running process therefore exposes no targetable top-level window through the current UI surfaces.

## Swarm lifecycle fixture follow-up (LAH-034)

Focused orchestration, pagination, single-owner, DAG/rollback, and supervisor edge-case tests passed 52/52 serially in 6.64 seconds. These fixtures exercise dispatch through completion/failure paths against temporary state, leases, blackboards and verification stores. This supersedes any implication that source-level active lifecycle behavior has only been tested through an empty live listing. No live swarm was dispatched; cross-process production orchestration and model-backed execution remain unverified.

## Task-list projection and scan bounds refresh (LAH-035)

Focused current-tree tests passed 13/13 in 28.12 seconds from `tests/test_cold_task_reads.py` and bounded `tests/test_agent_tasks.py` query cases. They exercise warm projection reuse, direct-edit invalidation, watcher failure/rearm, page reuse and bounded candidate scanning. These are local temporary-store fixtures. They do not explain or clear the previously observed 20-second timeout from the installed scoped task-list HTTP route; that request was not repeated, and no service was restarted.

## Current live RAG workspace inventory (LAH-036)

One read-only `local_ai_rag(action="list", limit=100, offset=0)` completed with `total=41` and returned the full page in one response (`req_4ebd4493dbcd`). This supersedes older partial-page notes for the current snapshot; counts changed across prior snapshots (70, 44, now 41), so totals are time-specific. Six rows were marked `root_available=false`; read-only `Test-Path` checks confirmed all six registered Shpotify/Harfusha worktree paths are absent. The list therefore exposes stale registered entries honestly, but inventory still includes them. No registry cleanup or external workspace access was performed. This verifies listing and availability flags, not index freshness or search quality.

## Live artifact listing (LAH-037)

Read-only `local_ai_artifact(action="list")` returned success with three artifact metadata records (`req_41d366802981`): all were `vision-output`, sizes 193, 116 and 23 bytes. No artifact content was fetched. This verifies current list response and metadata projection only; the schema has no offset pagination, and complete historical inventory cannot be established through this action.

## Historical full-suite failure reconciliation (LAH-038)

Rechecked the three failures named in the older nine-failure rerun against the current tree. The obsolete projection test `test_projection_generation_reprobes_when_tip_commit_object_disappears` is absent; current projection/watcher and bounded task-query replacements passed 13/13 in LAH-035. Current desktop readiness and telemetry timeline cohorts passed 19/19, including the `retryable=None/False` no-probe regression and timeline dispatch with the `search` argument. These explain or supersede the three earlier reproductions. They do not reconcile the separate later 13-failure full-suite run, whose per-test failure output is unavailable; that broad run remains open and was not repeated.

## PubSub timeout validation (LAH-039)

Fixed `wait_for_event` accepting NaN and infinite timeouts. NaN could prevent the deadline comparison from terminating. Invalid values now fail before subscription. Large integer timeouts are capped before conversion to float. PubSub filter and bounded lifecycle tests passed 22/22. No live subscription was opened.

## PubSub HTTP timeout forwarding (LAH-040)

The HTTP wait route now forwards the original JSON timeout to the shared validator. Previously `float()` converted booleans and numeric strings before validation. Existing wait-event loopback and timeout fixture cohorts passed 18/18. Invalid-timeout rejection is covered at the shared bus boundary; a dedicated HTTP invalid-input regression remains outstanding.

LAH-040 follow-up. The isolated loopback HTTP/MCP test now also sends boolean, string and NaN timeouts. All returned HTTP 400 before subscription. The expanded loopback test passed 1/1 in 8.94 seconds.

## PubSub poll input validation (LAH-041)

Poll now validates the cursor as a non-negative SQLite integer and handles timestamp conversion overflow. HTTP forwards original JSON values to the shared validator. The focused PubSub suite passed 29/29 and loopback HTTP verified 400 for invalid cursor, limit and timestamp values (1/1). Changes apply to the checkout; installed Hub was unchanged.

## Repeated PubSub queue overflow (LAH-042)

Added a temporary SQLite regression that publishes 25 messages into a 10-slot subscription without draining it. The remaining messages and gap ranges account for all 25 sequences, and durable polling recovers the complete payload sequence. Queue task accounting returns to zero. The bounded lifecycle module passed 17/17. This covers controlled overflow in one process.

## Current behavioral coverage inventory (LAH-043)

`tools/surface_inventory.py --check-source` passed with 673 rows and no source drift. A fresh inventory classification found 316 rows with an asserted behavior test linked and 357 without one. These counts describe static test linkage. Linked assertions still require scope review and execution, and some operations already have separate live evidence in this report. The registry does not establish full functional acceptance. Unlinked examples include desktop resources, hardware, models, Git status and agent memory. Review their existing runtime evidence before selecting additional tests.

## Git status over loopback HTTP (LAH-044)

Added real loopback requests against a temporary Git repository and a plain directory. `/api/git/status` reported one modified tracked file, one staged file and one untracked file in the correct categories. The plain directory returned `is_git=false`, `status_complete=true`, and branch `none`. The focused test passed 1/1 in 6.55 seconds. The repository and commit stayed inside pytest's temporary directory.


Git status boundary follow-up. The bounded-output tests and real temporary repository HTTP/service tests passed 5/5. Simulated truncated Git output returns an explicit incomplete error. This verifies capture behavior with controlled process results and ordinary status states over a real local repository.

## Doctor diagnostics surface and provider checks (LAH-045)

Source review confirmed both `GET /api/doctor` and `POST /api/doctor` dispatch to the diagnostic service. `HubClient.doctor()` uses the implemented GET route; no client or routing fix was warranted, and a tentative local edit was reverted. Focused transport, provider-selection, and GET/POST error-redaction tests passed 7/7. Provider fixtures cover disabled backends, mixed Ollama/llama.cpp health, CPU fallback reporting, and selected-provider behavior. Error-path tests confirm internal exception details stay out of responses and logs.

One current read-only Hub readiness call succeeded (`req_15dbbe13b35e`, version 8.2.1, online, not globally degraded); it reported `preprocessing.status` degraded. This call did not exercise `/api/doctor`. No live doctor endpoint response, real inference backend check, SQLite inventory, or GPU sampling was captured. Those remain unverified in the installed service. The test evidence is checkout-level and mocked at provider boundaries.

LAH-045 live follow-up. One `GET /api/doctor` request through `HubClient(auto_start=False)` completed in 9.9 seconds. It returned `success=true`; five checks all reported `OK`: Ollama backend, llama.cpp backend, NVIDIA GPU telemetry, SQLite database inventory, and preprocessor. Client closed after response. This confirms one current endpoint pass and avoids autostart. It is a point-in-time health snapshot, not inference quality, GPU execution placement under load, database integrity, preprocessing freshness, or sustained availability. The earlier Hub readiness probe separately marked `preprocessing.status` degraded; doctor only reports preprocessor enabled state and tracked-project count, so its `OK` must not be read as proof of preprocessing health.

## Live model catalog listing (LAH-046)

One read-only `GET /api/models/manage` through `HubClient(auto_start=False)` returned `success=true` with 14 catalog entries. Only aggregate count was retained. No model was loaded, downloaded, selected, or modified. This proves response reachability and list projection at one point in time. It does not verify each weight file's integrity or location, model readiness, inference quality, GPU placement, or consistency with fine-tuned role assignments.

## Desktop routing and hash reuse (LAH-047)

The existing live Local AI Hub window (PID 60296) exposed accessibility controls. Installed models displayed 21 variants. Routing & configuration loaded after Refresh and showed MiniCPM for background/draft/fast/context relevance, Basalt STQ3 for reasoning/general/OpenCode and Qwen NVFP4 vision. This is actual desktop readback of configured intent. It does not prove weight availability or inference. No benchmark was started. User input interrupted one click; a fresh accessibility observation confirmed the loaded view.

Three focused isolated hash-cache tests passed. The role-switch fixture performs two hashes across five alternating role requests and a fresh cache hashes again. Changed/missing files and Laya worker reload receipt reuse are covered. This does not measure hashing of production weights or establish every provider uses the same cache.

LAH-047 UI follow-up: existing desktop Projects view showed 60 loaded, 13 content ready, 2 empty, 24 metadata only, 2 indexing, 6 missing folders. Current checkout showed Waiting for preprocessing slot (max 9); other rows displayed failed card enrichment counts. Accessibility readback proves displayed labels only. No indexing controls were invoked.

LAH-047 fallback follow-up. Isolated connection-refusal and passive-monitor tests plus fallback policy checks passed 3/3. Passive monitoring did not start or repeat the failed transport. This does not yet prove the entire native-client workflow under every restricted mode. Continue with broker denial and allowed cheap operations. Native goal API exposes status updates only, so steering acceptance criteria were added to task_inventory of plan_e2840d6c5f47 (successful request req_366d73d7b681). Original goal remains active.

## Routing default correction and live path check (LAH-048)

`RoutingEngine()` previously selected `qwen2.5-coder:3b` without a configured fast role. Changed missing/empty role to a deterministic decision with empty target, zero confidence and an explicit reason. Configured routes remain unchanged. Focused routing tests passed 9/9. Broker policy tests passed 2/2 and distinguish unknown commands from denied commands. These tests do not prove execution of every native fallback path.

Current effective config selects MiniCPM for fast/draft/background, Basalt STQ3 for heavy/reasoning/general/OpenCode and Qwen NVFP4 for vision. Read-only filesystem check found the configured STQ3 pack absent and its executable present. No model was loaded or substituted. Explicit benchmark requests still accept a literal model name in `BenchmarkRunner.run`; the existing shared benchmark source has other owners' edits. Retired alias rejection and remaining hardcoded defaults require coordinated review. No benchmark was run.

## Speculative model defaults (LAH-049)

VRAM status and speculative pairing previously invented Qwen model names when fast/draft roles were absent, including on unavailable telemetry. Changed all six defaults to empty strings. Pair configuration remains false until both roles are explicitly configured. Added assertion for missing draft. VRAM telemetry validity and balancer tests passed 45/45. This is checkout evidence using controlled telemetry.

The explicit benchmark path still forwards a supplied model name to generation. Its source is concurrently modified by another owner. A safe policy for retired names must be integrated with that owner’s changes and the actual hardware/profile scope. No benchmark or model load was attempted. Existing capability metadata for historical model names is not proof of an active route.

## Restricted hardware subagent defaults (LAH-050)

CPU, integrated and low profile defaults still contained legacy Qwen subagent model names. Replaced these with disabled, empty advisory profiles. Effective hardware profile resolution can still populate explicitly supported roles and operator overrides. New static profile regression passed 3/3, and focused resolved hardware profile tests passed 19/19. No model was started. Explicit benchmark alias enforcement remains open because benchmark.py has concurrent changes.

## Retired benchmark admission (LAH-051)

Added a narrow pre-dispatch rejection for the retired Qwen 2.5 Coder 3B benchmark name and its known Q4 alias, including case and surrounding whitespace. Both hardware and T12 entry points reject explicit names and resolved role defaults before runtime/scheduler calls. This preserves existing benchmark changes. Five new cases and the timeout identity cohort passed, 24/24 total. No real inference ran. Other explicit model names remain subject to normal runtime policy. This guard applies to all installations using these entry points; it does not cover unrelated inference entry points or prove provider-level enforcement.

## Passive transport fallback fixture (LAH-052)

Added an isolated host fallback fixture with a refused passive desktop request and a separate read-only local file operation. It verifies `request_not_sent`, no unknown outcome, no autostart and one passive transport attempt. The test passed 1/1. Ordinary GET can retry a proven unsent request once, so the first fixture expectation was incorrect and was corrected to exercise the passive contract. This is a host-side example. It does not prove a specific external agent follows the generated fallback instructions or grants native permissions. Broker denial tests are recorded in LAH-048.

## Observability traceability (LAH-053)

Current source review connects `preprocess_status.py` phase counts, measured flag, ETA, progress age and waiting reason to desktop `records.rs` project columns and `tray.rs` summary. The existing `project_inventory_surfaces_progress_and_index_health_metrics` fixture asserts the desktop column projection. `test_preprocess_phase_progress.py` covers phase-local progress and unknown denominators. `test_preprocess_observability_projection.py` covers admitted steps, unknown versus zero counts and live counters. `test_preprocess_index_detail.py` covers unknown external index detail. These are source links to existing fixtures; the historical 21/21 result was not rerun. Live Projects UI readback in LAH-047 showed waiting and completed states. Actual live ETA progression and all 39 original hunks have not been independently proven by this source review.

LAH-051 follow-up. Hardware benchmark now resolves configured role names before checking the resolved model against retirement policy, matching the T12 path. Previously `fast_code` was forwarded as a model name. Added rejection and successful role-resolution fixtures. Seven focused tests passed; the broader benchmark and timeout cohort passed 64/64 before the final positive fixture was added.

LAH-051/052 follow-up. T12 contract and retired model tests passed 26/26. Added ambiguous transport regression: a command POST with unknown outcome reports `outcome_unknown=true`, `retryable=false` and is sent only once. Passive/ambiguous transport fixture passed 2/2. Host-side enforcement remains dependent on the external agent.

## Deferred hardware feature discovery (LAH-054)

A combined routing regression run found 246 passed and two failures for explicit high/HIGH profiles with deferred hardware inventory. Manual semantic actions disappeared because no resolved text role was present in the transport configuration. Updated feature discovery to retain task actions for deferred explicit text-capable profiles, while keeping `_text_route_configured` and `has_any_model()` separate. Runtime still checks actual model availability. CPU and integrated profiles do not gain this deferred route. Focused feature and regression tests passed 124/124 after the change. The full combined cohort has not been rerun since the fix.

## Routing cohort and host-specific benchmark policy (LAH-055)

The first combined rerun found 246 passed and six failures because the benchmark retirement guard was absent from the shared source. Restored the guard at both benchmark entry points, scoped to AdamPC to retain model selection on other hosts. Eight focused tests passed, including a different-host policy check. The combined routing, hardware, VRAM and benchmark cohort then passed 253/253. This is isolated source-test evidence. No model was loaded or deployed, and provider-level admission outside these entry points remains unverified.

## Explicit feature opt-outs (LAH-056)

Added deferred-inventory regressions for `features.tasks=false` and `features.local_models=false`. Both suppress semantic task discovery without claiming a configured model. Deferred capability and independent transcription tests passed 11/11. This checks local feature projection, not a running provider.

## Benchmark role identity (LAH-057)

When both primary and fast roles were configured, the T12 default selected primary but labeled the result fast. Corrected the recorded role to match the selected default. The retired-model and timeout identity cohort passed 28/28. No inference was dispatched.

## Resident model identity snapshot (LAH-058)

`/api/ps` previously looked up installed digests independently for every resident row. It now compares against one complete installed inventory snapshot when the runtime exposes it. An incomplete or failed snapshot leaves identity unknown; it does not fall back to another provider lookup. Untagged names resolve to `:latest` without confusing a registry port with a tag. Legacy runtimes without the snapshot interface retain per-row lookup. The comparison shares the caller's monotonic deadline and rejects non-finite timeouts. Some provider inventory implementations do not enforce that deadline internally, so a hard wall-clock guarantee remains unverified. Snapshot, compatibility and HTTP model tests passed 54/54 using fixtures and loopback handlers. No live model was loaded or queried.

## Inventory deadline propagation (LAH-059)

The Ollama listing now passes the shared deadline to the interruptible, single-attempt `/api/tags` transport. The llama.cpp listing receives the same deadline, and tiered listing skips subsequent tiers after expiry. A successful llama.cpp fallback no longer marks a failed configured Ollama inventory complete. A loopback server deliberately withheld its response and the `/api/ps` projection returned 503 with unknown identity within the test bound. The focused inventory, HTTP and provider-availability cohort passed 125/125. This verifies the loopback transport path. Native provider internals and OS calls still lack a universal hard wall-clock guarantee.

## Desktop residency projection (LAH-060)

The status projection could discard malformed or loading rows while retaining a complete flag, allowing desktop labels to imply no models were loaded. It now marks such results partial and retains confirmed rows. Provider exceptions and malformed envelopes return unknown inventory. The desktop `resident_inventory` and diagnostic label consume these flags in source. Focused projection and status tests passed 20/20, with 79 unrelated tests deselected. This does not verify the installed desktop binary with the new backend change.

## Native fallback evidence through MCP (LAH-061)

An actual MCP repository-search call with an injected transport failure preserves the terminal, unsent response. An ambiguous transport failure also preserves `outcome_unknown=true`. Its `terminal=true` describes the ended client attempt and does not establish a known remote outcome. Native fallback must exclude unknown and in-progress outcomes even when terminal and non-retryable. Passive GET failures remain retryable and do not authorize fallback. The focused transport, policy and command admission cohort passed 19/19. Actual behavior of an external host agent remains unverified.

Follow-up: an explicitly replay-safe search can retry internally with the same request identity before returning its final result. An experiment disabling all ambiguous transport retries broke eight established replay contracts and was reverted. The expanded client transport and policy cohort passed 79/79. The no-repeat rule applies after the client returns an unknown outcome to the host.

## Installed desktop model browsing (LAH-062)

The running Local AI Hub desktop window showed Loaded models with “No models in memory”. Navigating to Installed models displayed 16 variants, including MiniCPM5 with llama.cpp and a 131072-token context. Filtering by `minicpm5` reduced the visible list to one variant. Opening its detail view showed the model name, reported library state, source and context. This is accessibility readback from the installed UI, not proof of actual model placement. A subsequent Technical details click was interrupted by detected user input and was not completed. No benchmark or model load was started. The search/detail view was left open.

## Basalt file change identity (LAH-063)

Basalt receipt identity previously used Windows creation time, which does not detect an in-place same-size rewrite with restored mtime. It now includes the native file change time using the same reader as the managed model cache. A real temporary-file rewrite with restored mtime invalidated the prior receipt. The Basalt identity and MiniCPM fixture cohort passed 28/28. Old receipts lack the new identity field and require explicit requalification before reuse with this source. No installed receipt or model was changed. Normal receipt checks remain stat-only.

LAH-063 follow-up. The explicit provisioning helper rehashes an older receipt once without downloading an existing exact artifact, reuses the upgraded receipt across five calls, and rejects a replaced file with a digest mismatch. Provisioning and identity fixtures passed 26/26. This is a temporary-file test, not a production requalification.

## Local preprocessing pipeline (LAH-064)

Added an isolated integration test using a real temporary Python/Markdown project, repository tools, SQLite stores and code index. It drives inventory, hashing, code indexing and lexical indexing in bounded steps, retrieves the indexed Python declaration with verified body, and reads the project status projection. Both source rows are present; the status correctly remains pending at the RAG phase. The test passed 1/1. Registration was seeded and scheduler admission was stubbed to avoid background work. No embedding, LLM card generation, live scheduling or desktop deployment was exercised.

LAH-064 follow-up. The same integration now edits and then deletes the Python file. Re-indexing returns the replacement declaration, rejects the old one, updates lexical text, and removes the deleted source row and declaration. The expanded test passed 1/1 in 2.43 seconds.

LAH-064 RAG follow-up. The temporary project now also exercises real RAG SQLite indexing and lexical search with a synthetic embedding provider. Re-indexing unchanged content does not call the provider again. Edited content replaces the old search result, and removing the path removes its result. Lexical searches do not call the provider. The expanded test passed 1/1. This does not measure embedding quality or execute any real model; RAG steps are driven explicitly outside the background scheduler.

LAH-064 scheduling follow-up. The test now drives `ProjectPreprocessor._step_rag` against the real RAG store, including its synchronization audit and processed-hash publication. The project workspace uses the actual RAG workspace identity. Initial indexing, unchanged recheck, edit and deletion all passed in the same 1/1 test. The background scheduler and embedding provider remain controlled fixtures.

The same test additionally removes a published RAG path while leaving the preprocessing hash intact. The synchronization audit detects the missing index row and restores its searchable result. The test passed 1/1.

LAH-064 failure follow-up. A synthetic embedding response with `outcome_unknown=true` causes the real RAG preprocessing step to raise `rag_outcome_unknown`. The provider is called once, the new file's RAG hash is not acknowledged, and no indexed path is published. The expanded integration test passed 1/1. This covers the failure boundary without invoking or retrying a real model.

## Persisted failure identity (LAH-065)

The RAG failure is now driven through the actual project failure recorder and status projection. Previously only the exception class survived in project status. The recorder now stores a bounded identifier and the status exposes `error_code` while the error is active. The integration checks the paused database state, zero retry deadline and `rag_outcome_unknown` in the status, with no second embedding call. A stale test schema and an expectation that reported unavailable index progress as zero were corrected. The focused pipeline, failure telemetry and status scaling tests passed 29/29. This is local SQLite and source evidence, with a synthetic embedding provider, without deployed UI or live inference.

The compact live status projection now preserves `error_code` as well. Its focused projection test passed 1/1. This verifies the status payload, not the installed desktop rendering.

## Missing Basalt pack before eviction (LAH-066)

Read-only filesystem inspection confirmed the configured STQ3 pack is absent while the configured executable and Python exist. The model preparation path now checks the selected pack and executable before querying inventory or evicting another model. A temporary-file test verifies the missing-pack rejection, no eviction or admission, and the missing-executable result. The focused Basalt preparation and experimental-role tests passed 33/33. No weights were downloaded, no STQ4 substitution was made, and no inference or deployment ran. The configured STQ3 route still needs its exact qualified pack to become usable.

## Safe configured fallback after missing pack (LAH-067)

The scheduler now preserves the specific pre-dispatch Basalt file rejection. Generation may try a configured alternate for an implicit model selection only when the rejection identifies the same missing-file reason, confirms no operation started, and carries no uncertain or partial outcome. Explicit model requests retain their failure. A real scheduler fixture and generation fixtures cover rejection, fallback, explicit selection and unknown outcome. The focused fallback and execution-policy selection passed 39/39; the scheduler and Basalt unit selection also passed 18/18 before the final guard tightening. No actual model was loaded or downloaded.

## Paused indexing error detail in desktop (LAH-068)

The desktop project detail now shows a bounded error identifier for an error-paused project, using the existing indexing-error display in the overview and project view. Manual pauses and recovered projects do not display historical codes. Rust syntax parsed successfully with `rustfmt`. Regression assertions were added to the existing desktop tests. They have not been executed because a separate release build was already running; installed UI rendering remains unverified.

LAH-068 follow-up. The exact two Rust projection functions were extracted and compiled with a minimal local JSON-value stand-in. Three isolated tests passed for error pause, manual pause/recovery and invalid-code fallback. The full desktop test and rendered UI remain unverified. Separate Cargo processes were active, so no additional Cargo build was started.

A second isolated Rust run compiled those same source functions against the existing real `serde_json` dependency. All three cases passed. This still does not exercise the complete desktop binary or its rendering.

## HTTP failure projection (LAH-069)

An isolated Local AI Hub HTTP server was started on an ephemeral loopback port with a temporary state directory and an inert model endpoint. A paused project with a seeded RAG failure was retrieved through both `/api/preprocess/status` and `/api/live/status?light=1`. Both returned `rag_outcome_unknown`, and the compact response omitted project stats. The focused test passed 1/1 in 11.89 seconds. No model inference, installed-service change or desktop rendering was exercised.

## Real scheduler fallback integration (LAH-070)

An integration test connecting generation to the real `AffinityScheduler` exposed a gap in LAH-067. Preparation rejection bypassed the generation callback, so its fallback marker was never set. The shared bounded rejection check now also runs on the scheduler result. The test verifies two preparation attempts but only one generation call, on the configured fallback. The focused scheduler and fallback cases passed 5/5, including explicit selection and unknown-outcome denial. Runtime model operations were synthetic.

## Missing pack at router construction (LAH-071)

Source review found that route construction rejected a missing pack before the new preparation guard could run, disabling the entire Basalt router. Construction now accepts absolute configured paths without requiring their files to exist yet. Preparation checks the pack, executable and Python before eviction. A real router-construction fixture verifies that a missing pack does not hide a second provisioned route, and that only the present pack appears in the listing. The focused provider, preparation and experimental-role tests passed 51/51. Hardware detection and files were fixtures; no weights or installation changed.

## Actual configured Basalt route and capability metadata (LAH-072)

Read-only construction from the local `config.runtime.toml` with actual hardware detection completed in 1.16 seconds. The router exists, the STQ3 route reports `basalt_model_pack_missing`, and its provisioned listing is empty. This used the runtime overlay alone, not the complete installed service configuration. The router's capability metadata now reports incomplete capabilities and the missing-file reason for an unavailable route. Focused provider, preparation and scheduler-fallback tests passed 33/33. No process or model was started.

Follow-up used `load_config(probe_hardware=False, include_capability_evidence=False)` to merge the actual local configuration, then constructed the router with real hardware detection. Fast/draft/background/context roles resolve to MiniCPM5, heavy/general/reasoning/OpenCode to STQ3, vision to Qwen 9B NVFP4 and preprocessing to Qwen 3.5 4B Q4. The STQ3 pack is still missing. This verifies configured identities, not installed provider availability or running-service configuration.

A single read-only local Ollama `/api/tags` request returned 14 identities. MiniCPM5 was present; the configured vision and preprocessing names were absent from that catalog. Separate filesystem inspection found the configured llama.cpp vision GGUF and projector, and the MiniCPM GGUF, in the managed directory. Catalog absence therefore does not establish vision unavailability. The preprocessing route's effective backend and physical model still require separate verification. No inference or downloads occurred.

Preprocessing follow-up. The actual configured Qwen 3.5 4B Q4 model has a registered artifact specification. Read-only inspection found its expected filename in `C:/AI/models/local-ai-hub/preprocessing` and `C:/AI/models/research/small-profile-models`; both sizes match the registry. `_local_preprocessing_artifacts` selected a local artifact set. This checks presence and size only. Hash identity, selected live device, and inference quality remain unverified. No files were moved or changed.

## Managed model hash lifecycle (LAH-073)

The actual llama.cpp managed asset verification method was exercised with small temporary files and a counted SHA-256 reader. Five alternating requests for two roles performed two hashes. A fresh process-cache instance required a new hash. Replacing the same role's bytes while restoring mtime invalidated the old digest; the new digest was verified and then reused. The focused test passed 1/1. This measures the verification method and simulated process-cache lifetime, without launching llama.cpp or hashing production weights.

## Preprocessing route selection on this host (LAH-074)

Read-only hardware discovery without OpenVINO reported the high profile and one NVIDIA adapter. With the merged local configuration and actual artifact paths, the native preprocessing selector produced a CUDA lane for Qwen 3.5 4B Q4. The isolated CPU selector also produced a CPU lane for the same model. Both returned configuration only. No native process, GPU inference, CPU inference, model qualification, or live fallback was performed. Actual device placement and quality remain unverified.

## Live artifact source provenance (LAH-075)

The live `local_ai_artifact` source action returned the requested current `basalt_provider.py` lines 385–405 with `complete=true`, no continuation, and SHA-256 `f74ce1839a12186942e9522e9cce9b775a8030ffd6844f32d1b3a53cc26f0eda`. A local file hash matched. This verifies the live source-slice route against this checkout at that instant. It does not establish that the installed service runs this source. The all-project Plan/Operations proposal remains owned separately and was not integrated here.

## Git MCP transport observation (LAH-076)

A read-only `local_ai_repo` `git_status` request failed at the host transport while sending to loopback port 11436. The tool returned an error without a structured terminal/non-retryable result. No identical retry or native fallback was attempted. A separate OS observation found a Python listener on that port, which does not prove MCP request health. The requested MCP Git result and comparison remain unverified. No service was restarted.

## Contradictory fallback evidence (LAH-077)

The missing-Basalt fallback guard now rejects malformed reason values and contradictory success, partial, incomplete, sent or dispatched flags. Eight new negative cases and the existing missing-pack integration cases passed together, 12/12. This is isolated source-level evidence without model execution.

## Installed all-project endpoints (LAH-078)

The newer owner checkpoint in `DEVELOPMENT_STATUS.md` records integration of the complete Plan/Operations route, superseding the earlier proposal-only state in LAH-075. Source inspection confirms the registered plan catalog and operation inventory HTTP handlers and desktop global-scope code exist. The owner reports 29/29 Python checks, 8/8 continuation/dispatch checks, 26/26 Rust tests and one isolated HTTP/desktop-bridge roundtrip. These tests were not repeated here.

One read-only request to each installed endpoint returned HTTP 200. `/api/coord/plan-catalog` reported `scope=all_projects`, `metadata_only=true`, `available=true`, `partial=true` and 20 project rows. `/api/operations/inventory?kind=work_orders&limit=1` reported 61 registered, 55 authorized, 6 excluded and 0 unchecked roots; its scope was partial. Full pagination, installed source identity and interactive native rendering remain unverified. No mutations or deployment occurred.

LAH-078 follow-up. To collect the previously omitted continuation cursors, a bounded read-only traversal fetched 7 plan pages to the end cursor. It observed 57 project rows across 55 distinct roots, with 61 registrations; `partial=true` remains appropriate for excluded roots. Operations pagination returned 348/348 async-job summaries across four pages, and zero work-order and swarm summaries in the authorized scope. All three scopes reported partial. No private payloads or root names were retained. This proves these observed installed responses, not exhaustive access to excluded roots or native UI rendering.

## Native all-project navigation (LAH-079)

In the existing installed desktop window, Plans across projects rendered an incomplete-results notice and its Next plans control moved to the following page. The first page displayed 20 checked projects and 61 registered; the next displayed 10 checked projects and a First page control. Work orders displayed “Inventory unavailable or scope changed.” A separate read-only installed HTTP request for `work_orders`, offset 0, limit 50 returned success, zero items, no continuation and a 64-character scope revision with `partial=true`. The source validator also requires the revision to contain lowercase hexadecimal characters. The cause of the UI discrepancy and installed binary/source identity remain unverified. No restart or deployment was performed.

The observed desktop process used `bin/desktop/8.2.1/local-ai-hub-desktop.exe`. A subsequent UI observation failed because the foreground window did not report a process ID. No further interaction or process manipulation was attempted.

## Rootless operation navigation (LAH-080)

Source review found that `read_after_navigation` returned at the repository requirement before calling the global operation refresh. It now routes Async jobs, Work orders and Agent swarms through the same rootless refresh as Plans. A regression test was added to the desktop test module. An isolated Rust harness compiled the actual navigation method with stubbed dependencies and passed 1/1 across all three operations, Plans, a repository-only view and pending-read suppression. Rust parsing and scoped diff checks passed. The full desktop regression test was not run because another serial Cargo build was active. Installed UI behavior after this source fix remains unverified.

LAH-080 follow-up. The actual desktop regression test subsequently passed 1/1 in the offline, locked, serial release build. Command `cargo test --manifest-path desktop/Cargo.toml --release --offline --locked -j 1 rootless_operation_navigation_dispatches_inventory -- --nocapture` finished with exit code 0 after 10m 34s. Five warnings were reported, including existing deprecated egui IDs and an unused `mut`. This is a headless source test. Installed UI remains unverified.

## Real swarm store contract (LAH-081)

An isolated test created a swarm through the actual coordinator in a temporary SQLite database, then read the registered inventory with its real `CODING` state filter. The returned identity and state matched, and the private goal was absent. `tests/test_registered_operation_real_store.py` passed 1/1. Repository authorization was stubbed for the temporary root. No live swarm or agent execution was started.

## Real work-order schema (LAH-082)

The same isolated test module now also creates the actual work-order schema with execution disabled and inserts a synthetic row. The inventory returned its ID, state and task ID while excluding private task and result text. After explicitly closing the test SQLite connection, both real-store tests passed with exit code 0. No work was submitted or executed. Scope authorization remains stubbed.

## Real async progress schema (LAH-083)

The actual async manager created a temporary database with execution disabled. Synthetic queued and running rows verified zero for queued work, unknown progress for a previous attempt, and 37.5% for the current attempt. Private prompt text was absent. The three real-store tests passed together with exit code 0. No jobs were dispatched; repository authorization was stubbed.

## Installed telemetry report (LAH-084)

One read-only GET to `/api/telemetry/report?days=1&scope=window&error_limit=1&flush=0` returned HTTP 200 in 0.87 seconds. The report identified a one-day window and included summary, decision-grade, queue, route, privacy and runtime snapshot fields. No event contents were retained. This verifies response availability and shape only. Metric accuracy, completeness and installed source identity remain unverified. No flush or reset was requested.

## CLI generation and conflict protection (LAH-085)

The actual `python -B -m local_ai_hub --generate --output-dir <temporary-directory>` command succeeded. Seven generated JSON schemas matched the execution manifest generation ID. A separate temporary run modified the generated policy and invoked the command again. It exited 1 and preserved the edited policy. Both runs used disposable directories, with no installed client profile activation. This verifies CLI generation and conflict protection on this host, not provider reload or live MCP discovery.

LAH-085 follow-up. The CLI now reports expected generation failures on stderr with exit code 1 instead of a traceback. Three focused error-path tests passed. A real temporary CLI generation and conflict run confirmed the message, exit code and preservation of the edited file.

## Unowned generated targets (LAH-086)

The publisher previously checked newly managed paths only for certain plugin/skill assets. A pre-existing unowned `generated/` file could be replaced. Newly managed `generated/` targets now reject differing existing content. Regression cases cover both first publication and a later generation. The focused publisher and CLI tests passed 16/16, with one additional symlink test skipped because symlink creation was unavailable. No installed files were changed.

LAH-086 integration correction. The clean-profile roundtrip initially failed because packaged plugin files were treated as unowned conflicts. The added unconditional check is now restricted to `generated/`; plugin and skill checks retain their existing portable-baseline behavior. The clean-profile, publisher and CLI tests passed together, 17 passed and one symlink test skipped. The earlier statement about all newly managed targets is superseded by this narrower behavior.

## Configured MCP stdio catalog (LAH-087)

An SDK client initialized a separate source MCP process using the current host configuration and protocol `2025-06-18`. `tools/list` returned seven tools, exactly matching the enabled feature catalog. The child guarded daemon startup against unexpected calls. No MCP tools were invoked. This proves source stdio discovery for this configuration, not the installed host plugin transport or successful tool execution.

## MCP to installed HTTP inventory (LAH-088)

An SDK client called source `local_ai_coord` once with `operations_inventory`, `kind=work_orders`, `limit=1`, `offset=0`. The source MCP client had autostart disabled. The response was successful, with zero items and `partial=true`. This verifies the source stdio-to-installed-HTTP route for the observed authorized scope. It does not verify the installed host plugin connection, excluded roots or nonempty live work orders. No mutation or retry occurred.

## MCP to installed plan catalog (LAH-089)

A separate SDK call to source `local_ai_coord` used `plan_catalog`, offset 0, with daemon autostart disabled. It returned success, `scope=all_projects`, `partial=true`, and continuation offsets 19 and 25. No plan content was retained. This verifies the first MCP-to-installed-HTTP page. Full MCP continuation and excluded roots remain unverified.

## Smaller plan catalog pages (LAH-090)

An attempted installed MCP traversal stopped on the first response marked `truncated`; no incomplete cursor was followed. Source now accepts optional MCP `plan_catalog.limit` in 1..32, forwarded as HTTP `page_size`. It bounds both roots per page and plans per root, while retaining the existing default when omitted. Continue with the same limit and returned registry/directory revisions. The isolated catalog, client and HTTP/desktop/MCP suite passed 13/13. The wire test also passed with two-plan pages and a 4096-token budget. Installed HTTP does not yet have verified support for the new parameter, and full live traversal remains open.

LAH-090 follow-up. The isolated HTTP/MCP wire fixture now traverses every two-plan page to the end cursor. All 26 fixture plan IDs appeared exactly once with the same registry revision and no truncated responses. The expanded wire test passed 1/1 in 13.47 seconds. This is source integration evidence only.

## Windows model verification and routing (LAH-091)

With hardware probing and capability evidence disabled, the merged local configuration selected MiniCPM Q4 for fast, draft, background and context relevance, Basalt STQ3 for heavy, reasoning, general and OpenCode, and Qwen 9B NVFP4 for vision. Source router calls selected the corresponding configured roles. This does not prove availability of the Basalt pack or live inference.

On Windows, the actual managed-runtime verification method was exercised against two small temporary files. A–B–A returned true three times with exactly two SHA-256 computations. Replacing A rejected its old digest and accepted the new digest after rehashing. No real weights were read. With AdamPC identity and mocked dispatch, implicit, role-alias and explicit retired 3B benchmark selections all returned terminal, non-retryable, not-started results with zero scheduler or runtime calls. Installed service behavior remains unverified.

## Installed desktop observation (LAH-092)

At 01:27 UTC on 26 December, the existing Local AI Hub 8.2.1 desktop window showed Projects with a request failure and Hub offline indicator. Its accessibility tree also reported a running operation, so the two observations may reflect different moments. The screenshot showed an unrelated Windows security prompt over the window. No prompt was dismissed, no refresh or restart was triggered, and no UI mutation was made. This observation does not establish a persistent outage or the cause of the failed request.

## Model provisioning consent (LAH-093)

Non-lazy managed runtime startup previously called provisioning with runtime downloads enabled, which also permitted catalog model downloads. Provisioning now requires a separate explicit model-download flag. Setup passes it only when `features.pull_models_during_setup` is true, including mixed and lazy profiles. Runtime startup does not pass it. The focused real-provision fixture and setup routing tests passed 8/8. They used synthetic files and mocked download or startup boundaries. No weights, runtime binaries or services were downloaded or started.

## Preprocessing fixture reconciliation (LAH-094)

The enrichment and failed-card-resume tests initially returned 163 passed and 54 failed. Test fixtures were updated for source-quoted model claims, real project directories, scheduler admission, current CPU diagnostic fields and configured synthesis. The final serial run of `tests/test_preprocessing_enrichment.py` and `tests/test_preprocess_resume_failed_cards.py` passed 217/217 in 95.87 seconds. This is isolated source evidence using synthetic providers and temporary stores. It does not qualify live model quality or installed preprocessing.

The separate T08 async admission lifecycle fixture lacked an enabled text route. With an explicit synthetic primary and task capability, `tests/test_t08_async_admission_lifecycle.py` passed 3/3. No live async job was submitted.

## Compression error over MCP (LAH-095)

The stdio test initially received an unadvertised-action error because its temporary config had no usable text provider. The fixture now explicitly selects a synthetic primary and enables its provider. The previously failing argument-validation case passed 1/1 over a real source MCP stdio process. No inference was dispatched.

## Basalt file presence (LAH-096)

Read-only Windows file existence checks confirmed the configured Basalt executable exists and the exact configured STQ3 pack does not. The same directory contains an STQ4 pack. No file was hashed, loaded, moved or substituted. Presence does not establish executable or model identity. STQ3 inference remains blocked until its exact artifact is available and verified.

## HTTP lexical file routing without a model (LAH-097)

A real loopback HTTP server with a temporary project and no selector model returned the exact numbered source line and its evidence range. It reported the missing selector without invoking inference. The focused HTTP test passed 1/1. This covers source HTTP integration, not the installed service.

LAH-097 follow-up. The same test also called the source MCP repository route through an autostart-disabled Hub client to the loopback server. The MCP response contained the matching source line. The combined test passed 1/1. This uses in-process MCP dispatch and real HTTP, with no installed host plugin or model execution.

## Registered source-index retrieval (LAH-098)

The read-only `tools/audit_preprocess_retrieval.py` opens the live preprocessing database with SQLite `mode=ro` and runs the source lexical retrieval method against published index rows. The local per-root witness is in ignored `build/audits/local-hub-lexical-witness.json`. Its focused synthetic test passed 1/1.

At this snapshot 62 registrations were examined. 29 returned lexical matches, 26 were metadata-only or unknown, 6 had missing or unknown directories, and 1 had no published source. The 29 were 4 paused, 6 queued, 3 running and 16 waiting. This is a source-index witness, not proof of completed indexing, semantic RAG, live HTTP retrieval or current scheduler ownership. No work was resumed or modified.

## RAG lexical retrieval (LAH-099)

`tools/audit_rag_retrieval.py` uses the source RAG FTS search with read-only SQLite connections and an exact owned path. It does not invoke embeddings or reranking. The local witness is `build/audits/local-hub-rag-lexical-witness.json`. Its isolated test passed 1/1.

Of 62 registrations, 14 returned owned RAG chunks, 15 exceeded the bounded query budget, 1 had no suitable query term, 26 were metadata-only or unknown and 6 were missing or unknown. The successful roots were 3 paused, 2 queued, 1 running and 8 waiting. Timed-out queries remain unconfirmed. This does not prove semantic retrieval or complete indexing.

## Scoped RAG FTS query (LAH-100)

The source scoped query now uses the maintained FTS rowid map when its version is present. Older databases retain the original query. The map restricts candidates by workspace and literal path before matching. An isolated SQLite test passed 1/1 with 5,000 unrelated rows, matching legacy results and fewer SQLite VM progress steps. The test also checks a literal percent sign in a path.

The 15 previously timed-out live queries were not repeated. Installed service performance and behavior remain unverified until the source change is deployed through the coordinated workflow.

The first related regression run returned 46 passed and 5 failed. Its literal-path fixture inserted FTS rows directly without maintaining the rowid map. The fixture now uses the production insertion helper. The combined scoped, literal-path, migration, FTS status and deadline checks then passed 52/52. This remains source-level verification.

The synthetic comparison was extended to 5,000 unrelated paths in the same workspace as well. Both workspace cases passed 2/2. VM steps do not measure all FTS internal work or wall time.

## Native fallback and endpoint accounting (LAH-101)

Three focused checks passed for generated fallback policy, terminal unsupported-tool results and deduplicated MCP/HTTP accounting. This verifies source contracts and the isolated endpoint harness. A real external agent continuing with its native tools after Hub transport failure remains unverified.

## Visible installed desktop (LAH-102)

Read-only observation of the open Local AI Hub Projects window showed Hub online, Projects running and visible indexing progress for Home and MutagenApp. The screenshot showed 26% and 25% overall respectively. An unrelated Windows Security firewall prompt for Software Inc obscured the window. No permission was granted and no navigation was attempted. This proves visible status rendering at that moment, with interactive navigation still unverified.

## Generated tests and retired models (LAH-103)

Test generation now checks the configured model before calling generation. A synthetic AdamPC regression confirms no generation call occurs for the retired model. The focused regression and generated-test contracts passed 13/13. No model was loaded or downloaded.

## Context advisory retirement (LAH-104)

Adaptive relevance and semantic critic now reject a retired configured model before dispatch. The first targeted run found nine failures caused by retired model names in unrelated context fixtures. Those fixtures now use a synthetic model name. The context contract and new no-dispatch regression passed 48/48. No backend was contacted.

The local review path also rejects a retired configured reasoning model before accessing its backend. Its isolated regression passed 1/1 with a synthetic review request. No Laya service or model was invoked.

## Card failure categories (LAH-105)

The read-only card audit now classifies known stored errors without exposing free-form error text. Its isolated test passed 1/1. A live read-only run found 73 terminal and 14 failed current-pipeline rows with the combined source-or-schema error, one terminal row without a citable complete line, and three unknown outcomes. It validated 95 cached cards. The combined historical error cannot distinguish source validation from schema validation. No retries or model work were initiated.

## Installed AST outline and root boundary (LAH-106)

An autostart-disabled client sent two scoped read-only requests to the installed Hub. The outline of `src/local_ai_hub/rag_search_helpers.py` succeeded and contained `fts_query_terms`. A request for `../outside.py` returned `success=false` and `file is outside project root`. This verifies the installed outline and root-boundary behavior for these inputs only. No model was invoked.

Separate installed requests for the same file returned a successful symbol overview containing `fts_query_terms` and a successful diagnostics response. The diagnostics count was not retained, so this does not establish a clean file. No model was invoked.

## Diagnostic parser bounds (LAH-107)

Source review found that JSON diagnostics bypassed the file-size guard and unsupported languages were reported clean without a parser. JSON now uses a bounded byte read that preserves Unicode characters. Unsupported languages return skipped with unknown cleanliness. Two focused tests passed, covering oversized Python and JSON, valid and invalid JSON, Unicode and an unsupported file. The installed service was not updated.

## Scoped reference freshness (LAH-108)

Installed symbol lookup returned one `fts_query_terms` declaration. A scoped reference lookup for `_literal_scope_path_params` in `rag_search.py` returned zero. Read-only index metadata and a source hash comparison showed that the file had changed since indexing; the source contained three occurrences. Occurrences alone do not prove semantic references.

The source scoped reference path now rejects missing or stale file metadata, checks the file stat again after the query, and bypasses the response cache for scoped requests. It does not schedule indexing. Focused freshness, path filtering, compact graph and fallback tests passed 11/11 after updating a synthetic fixture to provide file metadata. The installed service still has the old behavior. Stat equality does not prove content equality if timestamps and size are preserved.

## Scoped symbol freshness (LAH-109)

Scoped symbol lookup and file overview now share the freshness check with references. Exact files are checked against the indexed SHA-256 using a bounded read, including when size and timestamp match. Scoped responses bypass the symbol and service caches. Directory searches still cover indexed entries only and do not verify every descendant. Tests including a same-size, restored-timestamp edit and archive/path contracts passed 18/18. The installed service was not updated.

## Offline client transport (LAH-110)

A real loopback connection to a reserved, non-listening port failed before dispatch with `request_not_sent=true`, `outcome_unknown=false`, `terminal=true` and `retryable=false`. The test then performed an independently authorized local file read. Autostart was disabled. The related test run initially found an obsolete expectation that an uncertain semantic POST would replay. The corrected test asserts no replay and an unknown outcome. All 20 focused checks passed. This is a client/consumer harness, with no external agent interaction.

## Code-index freshness sample (LAH-111)

`tools/audit_code_index_freshness.py` opens the project and code-index databases read-only and hashes one bounded indexed file per eligible root. Its isolated test passed 1/1. The live snapshot covered 62 registrations. Thirteen sampled hashes matched, 17 roots had no indexed file, and 32 directories were unavailable or metadata-only. The per-root witness is in ignored `build/audits/local-hub-code-index-freshness.json`. One matching file does not establish complete or fresh indexing for a project. No index jobs were started.

Joining the saved witnesses by root found that the 17 without code-index files were 11 waiting, 4 paused and 2 queued. Sixteen had source lexical matches and eight had RAG matches in the earlier snapshots. These are different observation times and different indexes. The isolated reference-freshness test also verifies explicit reindexing after a stale edit restores two current references. Both tests in that file passed. No live reindex was requested.

## HTTP freshness lifecycle (LAH-113)

An isolated real HTTP server indexed a temporary file, returned references and overview, then rejected stale reference, overview and symbol requests after an edit. Explicit reindexing restored two references. The first run exposed an HTTP 500 for stale data. The source now returns HTTP 409 for stale index data and 400 for an outside-root path. The HTTP integration test passed 1/1 after the fix. No installed service was changed.

The same integration test now checks both GET and POST reference routes before the edit, while stale, and after reindexing. Both routes returned the expected results, including HTTP 409 for stale data. The extended test passed 1/1.

## Git status and literal paths (LAH-114)

Installed Hub Git status returned 129 modified and 27 untracked entries, matching a contemporaneous native Git count. A bounded diff for one file succeeded with `truncated=true`. Source review found the line-based status parser could misreport renamed or quoted paths. It now uses NUL-delimited Git output, preserves literal paths and exposes rename source and destination. A real temporary Git repository verified a Unicode rename, modified file and untracked dotfile. Fifteen focused parser and status tests passed. The installed service was not updated.

The repository-tools status path now also includes both sides of a staged rename in changed and staged paths, while preserving the explicit rename relation. The same real Git fixture verified both status projections. Copy sources are not treated as changed.

## Retired benchmark HTTP boundary (LAH-116)

An isolated HTTP server with detailed telemetry enabled in its temporary configuration rejected the retired AdamPC model with HTTP 409 and a terminal, not-started result. The injected runtime and scheduler received no calls. The focused HTTP test passed 1/1. This does not verify installed routing or model quality.

## Registered catalog HTTP and MCP (LAH-117)

A temporary registered project, plan file and SQLite operation stores were read through the real loopback HTTP client and MCP tool dispatcher. Plan, async jobs, work orders and swarms returned the expected records. Private task and operation content and the unregistered swarm were absent. The focused integration test passed 1/1. Desktop interaction and installed deployment were not tested by this fixture.

The same fixture requested a one-root page, changed the registry epoch and verified that continuation returned `catalog_changed` through MCP. The extended test passed 1/1 using a separate source MCP process over SDK stdio and the isolated HTTP server. Hub autostart was disabled in the child. Installed host integration was not tested.

## Startup prewarm retirement (LAH-118)

The automatic startup selector now rejects the retired AdamPC model before any backend readiness check or scheduling. It leaves independent reranker prewarm available. Four focused selector checks passed, including explicit startup names, a configured role and another host. No live startup or inference was performed.

## Effective workstation configuration (LAH-119)

Read the default client configuration with hardware probing and capability evidence disabled. The effective high-profile roles select MiniCPM for fast/draft/context relevance, Basalt STQ3 for heavy/general/reasoning/OpenCode, and Qwen 9B NVFP4 for vision. Preprocessing selects Qwen 3.5 4B Q4. The three configured llama.cpp GGUF paths resolved to existing files under `C:/AI/models/`. The configured Basalt executable exists, while its per-model STQ3 pack path does not. This checks file presence only, not hashes, actual process configuration or inference readiness. No model was loaded or replaced.

## Work cancellation uncertainty (LAH-121)

An isolated HTTP test cancelled a bounded handoff with an unknown outcome and reconciliation requirements. The immediate cancellation response now includes the unknown outcome and unresolved barrier and rollback states. The persisted receipt and changed-file list remain intact. The test passed 1/1. No live work order was cancelled.

## Source surface audit (LAH-122)

The source audit reported seven changed response contracts and four unclassified Plan/Operations entries. The affected source fields were reviewed and the four new routes received scoped response policies. The audit now passes with zero errors. This is static contract evidence, not proof that every endpoint executes successfully.

## Background hold replay (LAH-123)

An isolated HTTP test initially returned an active hold receipt after the hold had been released. Replay now checks the current owner and remaining time. A stale receipt returns 409 without acquiring a new hold or affecting a newer owner. The extended HTTP test passed 1/1 and the focused hold cohort passed 2/2. No installed background hold was changed.

The extended fixture also covers expiry and simulated non-loopback listener rejection. Both cases passed 2/2. The listener rejects non-loopback connections before HTTP dispatch. No separate authorization bypass was observed.

## Desktop observation and vision preset identity (LAH-124)

The installed native desktop showed Index inventory with 43 workspaces and a Hub offline indicator. The view finder exposed Plans, Plan board, Execution routes and Observability. Navigation to Observability could not be completed because an unrelated Windows Security firewall prompt covered the window. No permission was granted. This observation does not establish current Hub connectivity or the behavior of the modified desktop source.

The managed vision preset previously reread and hashed the preset during each identity check. The source now hashes it when written and compares its native file identity on subsequent checks. Inventory attestation also reuses the process verification cache until the preset changes. Focused tests confirm reuse without hashing and rejection or renewed verification after modification. The vision token and supervisor attestation cohorts passed 65/65. No installed model or service was changed.

## Scoped RAG index access (LAH-125)

The saved RAG witness contains 14 retrieved roots, 15 timeouts, one missing query term, 26 metadata-only or unknown roots and six missing or unknown directories. Read-only inspection of the installed SQLite query plan showed the mapped search visiting the workspace index without a path range. The source now bounds that index scan while retaining the original literal path predicate and SQLite ASCII case behavior. The updated plan uses workspace and path bounds. Synthetic tests compare results against the legacy query and measure fewer SQLite steps for a same-workspace fixture. The focused RAG cohort passed 24/24. The 15 live timeouts were not replayed, and the change is not deployed. Their individual causes remain unconfirmed.

## Source search against installed RAG data (LAH-126)

The changed source was exercised read-only against the installed database for the 15 previously unconfirmed roots. The first matched in 42 ms. The initial range optimization matched 11 of the remaining 14. After splitting the range into disjoint ASCII prefix bounds, 12 of those 14 matched and two still timed out. The final query plan used workspace and path index bounds. The focused RAG cohort passed 30/30. The two remaining cases contain many mapped rows and need further investigation. This is source code reading live data, not installed service verification. Per-root results for the 14 are in ignored `build/audits/local-hub-scoped-rag-source-witness.json`. No indexing or inference ran.

## Restricted preprocessing and gaming dispatch (LAH-127)

Two stale preprocessing test fixtures were corrected for the current inventory-generation schema and CPU fallback policy. Four focused scheduler and worker checks passed. A separate MCP dispatch test passed in both gaming and preprocessing modes. Lexical search reached the mocked HTTP transport once per mode, while RAG and summarization were rejected before dispatch. The two MCP cases passed. This verifies source dispatch with a simulated transport, not installed host behavior.

## Short and Unicode RAG witness terms (LAH-128)

The read-only RAG witness previously required a long ASCII word. It now falls back to Unicode words and supports an exact registered-root filter. Three fixture cases passed, including Czech and Japanese text. A targeted source read against the previously skipped root returned one matching path. That project was paused; no work was resumed. Across the earlier witness and targeted source checks, 28 of 30 eligible roots have a matching scoped lexical RAG result. Two timed out. The 26 metadata-only or unknown roots and six missing or unknown directories remain excluded. Semantic retrieval and installed service behavior are not established by this check.

## Basalt pack inventory (LAH-129)

Read-only file metadata inspection confirmed that the STQ3 proof exists but its referenced pack does not. The referenced executable exists. A complete traversal of the canonical model store inspected 4,916 regular files in 755 directories, with no skipped entries, and found no STQ3 `.basalt` file. A separate traversal of the active Basalt benchmark directory inspected 14,935 files with no skipped entries and also found none. No weights were read or hashed. STQ4 remains unqualified as a substitute. File names and presence alone do not prove model identity.

## Scoped FTS rowid range (LAH-130)

The two remaining scoped lexical RAG witnesses timed out when FTS was probed separately for each mapped row. Source now materializes the exact authorized scope and uses its rowid range for one FTS search, then joins back to the scoped rows. The two targeted source reads against the installed database each returned three matching chunks. Combined witnesses now cover 30 of 30 eligible roots. Twenty-six metadata-only or unknown roots and six missing or unknown directories remain excluded. The focused RAG and audit cohort passed 33/33; the scoped-map tests also passed 8/8 after adding a foreign row inside the interval. This does not verify semantic retrieval or installed service adoption. No live data changed.

## Registered RAG coverage inventory (LAH-131)

The installed index inventory showed 43 workspace rows and did not report index status or verification time. Its view lists RAG workspaces, which is a different population from registered projects. The read-only audit now checks persisted chunk presence for every registered workspace without reading chunk contents. The current snapshot contained 62 registrations, 36 with chunks and 26 without. None had a complete preprocessing status at observation time. Chunk presence does not prove complete indexing or semantic retrieval. The focused fixture passed 1/1. Per-root metadata is in ignored `build/audits/local-hub-registered-rag-coverage.json`. A Windows Security dialog still blocked interactive navigation to Observability.

## Recorded preprocessing in index inventory (LAH-132)

Source HTTP inventory now attaches the registered project's recorded preprocessing status, phase and update timestamp. The desktop source displays this separately from RAG index status when that status is absent, and shows the phase in Details. Unknown registrations receive no invented status. The HTTP handler fixture passed 19/19. The desktop status formatter passed an isolated Rust compilation and check. A full desktop build and installed UI verification remain pending while other Cargo builds run. No deployment occurred.

LAH-133 additionally exercised the real loopback HTTP handler and Python desktop bridge together. The registered row retained the recorded preprocessing fields, while unregistered rows had none. The focused integration test passed 1/1. The fixture skipped the unrelated readiness probe; no installed desktop binary was exercised. Rustfmt parsed the full modified desktop source successfully without writing it.

## Ambiguous workspace registration (LAH-134)

The registry schema permits multiple roots to share a workspace ID. Source inventory now reports such a workspace as unknown and omits the root and preprocessing status rather than choosing an arbitrary project. A read-only check found zero duplicate groups in the current installed registry. The synthetic duplicate regression and HTTP inventory cohort passed 21/21. No live registry was modified.

## Recorded preprocessing blockers (LAH-135)

The registered coverage audit now also records pause, error-detail presence, pending inventory generation and scheduled retry flags without exposing error text. A new read-only snapshot had 62 registrations: five running, 43 waiting, four paused, four queued and six error. Ten had the pause flag. All six error-status rows lacked stored error detail. No pending inventory generations or future retry timestamps were observed. These persisted fields do not establish live scheduler ownership or authorize resuming work. The focused fixture passed 1/1; the ignored per-root witness was refreshed.

## Cleanup failure diagnostics (LAH-136)

Source review found that failed project purge could leave a paused error without a recorded reason. The cleanup-pending transition now stores a stable reason and reports inspect_cleanup_pending instead of suggesting a preprocessing resume. The isolated purge rollback and recovery-action checks passed 8/8. This does not establish that the six existing recorded errors came from cleanup. No live purge or deployment was performed.

LAH-136 follow-up: source status integration now verifies the cleanup code and recovery action. Desktop Projects maps the action to English and Czech guidance. Two focused integration tests passed; Rustfmt parsed both changed Rust files. Native rendering remains unverified.

## Catalog identity on managed presets (LAH-137)

Read-only inspection of the merged local configuration found two selected catalog GGUF routes without explicit digests. Preset generation now binds an exact catalog logical name and filename to the pinned SHA-256, rejects conflicting digests, and reuses the process verification cache. Custom filenames retain their explicit policy. A synthetic preset test verified one hash across repeated writes and rejection after replacement. Three focused checks passed. The local configuration resolved all three selected routes to digests without reading model contents. Actual weight verification and inference were not run.

## Native artifact change identity (LAH-138)

Native execution evidence now includes the filesystem change identity when caching hashes. A same-size rewrite with restored modification time invalidates the digest on Windows. Concurrent observations of the same artifact share the read, and final CPU identity checks recheck the model and executable change identities. The native identity cohort passed 39/39, including real temporary-file rewriting and concurrent hashing. No installed model or inference was used.

## Laya device policy versus local configuration (LAH-139)

The isolated selector and NPU fallback checks passed 4/4. The merged local configuration, read without hardware probing, explicitly sets laya.runtime.cpu_only=true and has no configured OpenVINO NPU graph. A newly constructed lifecycle reports cpu_only, no loaded device and NOT_VERIFIED. Thus the local overlay does not exercise the requested NPU/GPU/iGPU preference. This is configuration evidence, not a live installed-session observation. Enabling accelerator preference requires an operator-reviewed runtime override and, for NPU, a verified graph and shape qualification. No local override, weights or running service was changed.

## Installed desktop accessibility observation (LAH-140)

The installed Local AI Hub 8.2.1 window was open. Its accessibility tree visibly contained the Client integrations view, Hub online, a completed client-status check and Generic MCP Client / advisory / instructions integrated. This is a rendered UI observation of the existing state, without a new status request. Clicking Diagnostics was blocked because PickerHost occupied the target point. Screenshot capture failed with 0x80070057. Interactive navigation and the new source changes remain unverified in the installed binary. No OS permission prompt was accepted.

## Basalt route discovery (LAH-141)

Multi-route provider construction now shares one hardware snapshot instead of probing separately for each model. Synthetic tests passed 2/2 and preserve the missing-pack blocker without disabling other routes. A read-only check of the actual merged configuration found the STQ3 pack absent and its configured executable and Python paths present. Presence does not prove runtime compatibility or model identity. No hardware probe, load, download or substitution was performed for this observation.

## Plan catalog unknown continuation mismatch (LAH-142)

A synthetic real catalog build with an unavailable workspace returns state=unavailable, partial=true, has_more_plans=null and an empty plans list. The desktop source validator currently requires has_more_plans to be boolean for every row, so one unavailable row would reject the entire page. The new isolated wire-shape test passed 1/1 after closing its fixture database. The shared desktop catalog owner should accept null only for unavailable/unknown rows with partial=true and no plans, and test the actual wire shape before integration. Shared desktop code was left untouched while its owner builds.

LAH-142 follow-up: the clean committed desktop file now accepts null continuation only for partial unavailable/unknown rows. A Rust regression also rejects null for loaded rows and nonpartial unknown rows. Rustfmt parsed the source; native compilation and rendering of this change remain pending the coordinated build. No deployment occurred.

LAH-142 native verification: compiled the exact desktop catalog validator with rustc and cached serde_json in an isolated temporary harness. A real synthetic Python catalog response for an unavailable workspace was passed into the compiled Rust validator. It accepted the partial null continuation and rejected a nonpartial version. 1/1 passed. Full desktop build and installed UI remain unverified.

## Desktop catalog wire verification (LAH-143)

python -B -m tools.check_desktop_catalog_wire compiles the exact Rust validators with an existing cached serde_json and feeds them real synthetic Python responses. The check passed for an unavailable plan project, async jobs, swarms, and both pages of 51 work orders. Wrong offsets are rejected. The harness does not run Cargo, render the full desktop, contact the installed Hub, or prove deployment. The initial pagination fixture had a column-count error, corrected before the successful run.

LAH-143 follow-up: the reusable wire check now also builds three actual synthetic plan files, validates both pages through the Rust parser, verifies three distinct IDs, and confirms a directory change returns 409. The check passed.

## Catalog cursor recovery (LAH-144)

Desktop now resets incomplete, negative or out-of-range pagination cursors to the first page before refresh. Backend limits are 4096 for both offsets. The isolated Rust wire check passed with valid and invalid cursor cases and existing synthetic backend pages. Rustfmt parsed the source. Full desktop build and installed UI remain unverified.


## Loopback transport evidence (LAH-145)

The real HTTP client was exercised against a reserved non-listening loopback port and an isolated socket server that reads a command then closes without replying. Both tests passed. Refusal proves no dispatch; loss after receipt preserves an unknown outcome and does not replay the command. No installed Hub or native agent was contacted. This verifies transport evidence, not the host's eventual fallback decision.

## Registered index inventory refresh (LAH-146)

Read-only SQLite audit at 04:41 local time checked all 62 registered rows. 36 have persisted RAG chunks and 26 do not. This includes unavailable roots and metadata-only aliases, so chunk presence does not establish usable coverage. Stored statuses were 6 running, 43 waiting, 3 queued, 4 paused, 6 error. Ten rows have the paused flag, ten have error detail, and no inventory generation was pending. No query errors occurred. The per-root witness is in ignored build/hub-verification/rag-coverage-20261226-044107.json. No jobs were resumed or indexed. None of the stored statuses was complete, so the content-ready contract is not proven. The earlier retrieval witnesses remain separate evidence.

## Paused errors without diagnostic evidence (LAH-147)

The read-only inventory found six paused error rows without stored error detail or code. Status projection previously suggested Resume for these rows. Source now recommends inspecting the unknown outcome first when a paused error has no code. Known failures retain their existing recovery action. Twelve focused tests passed. No persisted rows were modified and no jobs were resumed. Installed UI adoption remains unverified.

## OpenCode response audit (LAH-148)

The source-bound agent-surface audit initially failed for POST /api/chat/completions. The retired-model rejection now includes operation_not_started, missing from the reviewed source contract. Updated only that field in the audit. The full source inventory audit then passed with no errors. This verifies contract inventory, not live inference or installed OpenCode behavior.

## Targeted lexical witness (LAH-149)

Added exact-root filtering to the read-only published-source audit. Its synthetic test passed, including an unregistered root. Rechecked only the one root without published source in LAH-098. It was running in the files phase and still had no published source. No indexing was resumed. The other 29 earlier retrieval witnesses were not repeated and are not current completion evidence.

## Installed desktop navigation (LAH-150)

Windows UI Automation observed the responding Local AI Hub desktop process 43928, started 04:43:31, from bin/desktop/8.2.1. Expanded Work and navigated to Plans using the controls' Toggle pattern. The page showed Plans across projects and Loading plans, then Catalog unavailable or scope not confirmed and Request failed while the desktop indicated Hub offline. Returned to Index inventory, confirmed its selected toggle. This proves installed navigation and the failure presentation only. The catalog did not load, and the executable was not matched to the current source revision. No service restart or data mutation was performed.

LAH-150 follow-up: A new listener process 4932 appeared on 127.0.0.1:11435 without action from this agent. With Hub online, the installed Plans page displayed 20 projects checked, 62 registered and 57 plans on that page, plus Next plans. Returned to Index inventory. A later navigation was still loading when returned, so pagination was not verified. No source-to-binary identity or full catalog coverage was established.

## Installed plan pagination (LAH-151)

Windows UI Automation traversed the installed Plans page to the absence of a next-page control. Five pages displayed checked-project counts 20, 14, 13, 6, 5 and plan counts 57, 18, 0, 26, 20, with 62 registered throughout. Both plan and project continuation controls were followed where offered. Returned to Index inventory. UI text exposed 77 distinct plan IDs and 56 root labels, but IDs can be shared across projects and accessibility may omit offscreen content. This does not prove complete per-root identity coverage or the current source revision. An initial automation attempt mistook a stale error label for a new failure; the corrected run waited for the new page.

## Installed operations and partial scope (LAH-152)

Installed UI navigation loaded Work orders (total 0, incomplete), Async jobs (total 334, incomplete), and Agent swarms (total 0, incomplete). Returned to Index inventory. The source now labels partial totals as known counts and displays registered, authorized, excluded and unchecked project counts when supplied. This prevents a partial zero being mistaken for a global total. Added a headless Rust rendering regression. Rustfmt parsed the change, but the full desktop build and new rendering test remain pending the coordinated build. The installed UI does not contain this source change by demonstrated identity.

## Installed async-job drill-down (LAH-153)

Opened a read-only detail from the global Async jobs view through the installed UI. The selected project scope changed, and the single identifier immediately preceding Open details was visible in the destination UI. No discard prompt appeared. Returned to All projects and Index inventory. No job control was invoked. This verifies selection and navigation, not completion of the job or the status request payload. The first restore attempt used an unsupported accessibility pattern; selecting the All projects toggle restored the scope.

## Effective local model policy (LAH-154)

Loaded the current merged configuration with hardware probing and capability evidence disabled. Profile is configured high. fast_code, background_code and context_relevance_model select MiniCPM5 Q4. general, heavy_code, reasoning and opencode select Basalt Qwen4 STQ3. Vision selects Qwen3.5 9B NVFP4 vision, preprocessing selects Qwen3.5 4B Q4. None of the foreground selections is retired on this host. ModelExecutionPolicy.profile resolved fast/background/smart/opencode/vision strategies as requested. The background profile reported context 8192 and parallelism 4; foreground profiles reported 16384 except vision 8192. These are policy outputs, not observed runtime allocations.

The configured Basalt executable, Python and identity-proof files exist. The STQ3 pack does not. Laya runtime configuration remains cpu_only=true. No hardware probe, model hashing, download or inference was performed. Actual backend availability, quality and installed-service adoption remain unverified.

## Installed model configuration views (LAH-155)

Installed UI navigation to Routing & configuration showed both MiniCPM5 and Basalt model text. Execution routes also opened without the observed unavailable/error labels, but did not expose either model name in accessible text at the observation point. Returned to Index inventory. No model load or inference was initiated. UI text presence does not establish backend placement or inference. The initial attempt used the internal view name; the installed navigation label is Routing & configuration.

## Installed desktop artifact identity (LAH-156)

One SHA-256 comparison matched desktop/target/release/local-ai-hub-desktop.exe to the installed bin/desktop/8.2.1 executable. Both were 20,307,968 bytes and SHA-256 9DC48F4DEDCA98E522A948DC96CCA6C27914A7BFBFD9045460D8F8F0F68DDD53. The running process started after the installed file's recorded modification time. This establishes equality of the two files, not a source revision attestation. The current global_operations.rs was modified after that binary, so the LAH-152 source change is not included in this artifact. No binary was replaced or restarted.

LAH-152 follow-up: tools/check_desktop_operations_render.py compiles the exact current operations renderer with cached egui and serde_json, using a minimal Desktop adapter and no Cargo. The headless check passed 1/1 for partial zero, registered/authorized/excluded counts, and incomplete status. It exposed an incorrect egui test API in the newly added source regression, which was corrected to use the project's run_ui_frame helper. Full desktop integration and installed rendering of this change remain unverified.

## Artifact MCP and missing-resource status (LAH-157)

The live MCP artifact list returned current IDs (req_af232d845f79). A text get of a listed vision-output artifact succeeded (req_153affa80b32). The older image ID returned artifact not found or expired with status_code 500, terminal=true and retryable=false (req_567c1c10fb4e). Source HTTP handling now returns 404 with terminal=true and retryable=false for missing or expired text, binary, binary metadata and multi-slice reads. Four new handler tests use a real temporary ArtifactStore. Fourteen focused tests passed. No live service was updated; the old ID's expiration time and cause were not independently established.

LAH-157 follow-up: A temporary real loopback HTTP server, the production artifact handler, HubClient and MCP tool dispatcher passed a full round trip. A stored text artifact returned its exact text; a missing ID returned status 404, terminal=true and retryable=false through MCP. The server and client were closed. Test: tests/unit/test_artifact_http_mcp_roundtrip.py, 1/1 passed. The first fixture used the wrong APP injection point and was corrected before the successful run.

## MCP source continuation (LAH-158)

Live local_ai_artifact source read two consecutive 300-character slices of desktop/src/global_operations.rs with the same file SHA-256. The continuation used offset 300 and returned next_offset 600. A deliberately incorrect expected_file_sha256 was rejected with terminal=true, retryable=false and source revision changed. The first request used max_chars=160 and was rejected by the source action's 512-character minimum; the corrected request succeeded. No file was changed for the negative test.

## MCP RAG workspace pagination (LAH-159)

Live local_ai_rag list returned three workspaces at offset 0 (req_3bf68cfe348d) and three at offset 3 (req_1fde007243b6), with no repeated workspace IDs across the two pages. Both reported total 42. The response exposes total, offset and limit rather than next_offset. This is workspace inventory, not the 62 registered-project count or proof of semantic retrieval. No indexing or inference was initiated.

## Transcription fixture and resource gate (LAH-160)

The configured CPU transcription path has Whisper and ffmpeg installed, downloads disabled, and an existing base.pt through a junction to C:/AI/models/whisper. Created a synthetic English speech WAV with Windows Speech in C:/AI/benchmarks/local-hub-verification/transcription-7b620fe865a14fc3b5806bd8424c07f3/speech.wav. Expected phrase is “The local hub test number is forty two.” CPU load was 97% with concurrent Cargo builds and 8.9 GiB free RAM, so transcription inference was deferred. Fixture creation does not prove transcription quality.

LAH-160 follow-up: CPU remained at 100% with 5.9 GiB free and four Cargo/rustc processes. A live MCP transcription request for a deliberately nonexistent WAV returned audio_not_found but status 500 (req_69ce01784fd2). Source now returns HTTP 404, terminal=true, retryable=false and operation_not_started=true for this preflight failure. The focused service regression passed 1/1. No Whisper inference ran. Installed behavior and actual transcription quality remain unverified.

LAH-160 HTTP/MCP follow-up: `test_missing_transcription_survives_http_and_mcp` passed 1/1 against an isolated loopback server and real MCP client. Both paths returned 404 for the missing WAV. This verifies source behavior only.

LAH-160 actual inference: The checkout's LocalAIServices.transcribe, AffinityScheduler and owned Whisper worker decoded the synthetic speech fixture using the existing canonical base checkpoint on CPU. The 3.045 s clip returned “The local hub test number is 42.” with success=true and complete=true in 9.19 s. The service used a server-owned request budget, max_tokens=64 and one CPU thread. Downloads were disabled. This is one isolated source/runtime sample; it does not prove installed Hub adoption, live MCP decoding or broader speech accuracy.

LAH-160 live MCP follow-up: The installed transcribe action decoded the same 3.045 s WAV as “The local hub test number is 42.” with success=true and complete=true (req_4d88b615efc0). An initial call rejected max_tokens as an invalid MCP argument before dispatch; the corrected call succeeded. This proves one live transcription, not deployment of the source HTTP 404 fix or general accuracy.

## Live vision shape fixture (LAH-161)

Created a 512 by 256 white PNG containing a red square on the left and blue circle on the right in C:/AI/benchmarks/local-hub-verification/vision-shapes-20261226.png. Live MCP vision, cloud fallback disabled, returned success and the correct description with model qwen3.5:9b-nvfp4-vision (req_8db3f1167a67). Raw output artifact art_775408137e9d24e414ea3357. It also suggested accessibility checks without DOM evidence. GPU was idle with 13556 MiB free before dispatch. One image does not establish general accuracy or prove physical placement.

Source follow-up: The default prompt always emphasized frontend review. For requests without frontend evidence or a custom schema, it now asks for visible description in the summary and avoids unsolicited checks or inferred runtime/accessibility properties. Existing review instructions remain available. Two new prompt tests and one existing custom-schema test passed. No second inference or deployment was performed to validate this prompt change.

## Cached card identity audit (LAH-162)

Ran the committed read-only audit against state/preprocess.sqlite3 with config.toml at 2026-12-26 04:14 UTC. Current pipeline 4643fec8449968996d8869eb670c57757a477bb23e43b535d6825d87aef635af validated 95 reusable cached cards, 68 attributed to Basalt and 27 to Qwen. Current claims also contained 74 terminal failures, 14 failed, 3 outcome_unknown and 1 pending. Of terminal failures, 73 were compact source/schema and one lacked a citable complete line. These are stored historical identities, not evidence that the Basalt pack is currently available. No retries, inference or database writes were requested. The next fast-code GPU test was deferred with vision resident and only 3.2 GiB physical RAM free.

## Real transport failure boundaries (LAH-163)

Two focused tests passed in tests/unit/test_native_fallback_loopback.py. A reserved non-listening loopback port produced terminal, non-retryable request_not_sent. A temporary HTTP server accepted and read a command then disconnected; the client reported outcome_unknown and did not resend it. Both fixtures used auto_start=false and closed their resources. This verifies client transport classification, not a particular external agent's native fallback.

## Registered catalog wire integration (LAH-164)

Ran tests/test_registered_catalog_wire.py against the current shared checkout, 1/1 passed in 13.58 s. The isolated server and desktop bridge returned 26 distinct plans across two fixture roots. MCP followed bounded plan pages to the end and matched the desktop result; work-order metadata matched across HTTP, desktop bridge and MCP without exposing the private fixture text. This is source integration evidence for the fixture. The shared files remain dirty, and installed adoption, all production roots and other operations kinds are not established by this test.

## Live operations inventory (LAH-165)

Live local_ai_coord operations_inventory returned work_orders total 0 (req_a047dc52d3c4), async_jobs total 332 (req_1d701e3686f4), and swarms total 0 (req_db4e92a318ad). Each reported 62 registered, 56 authorized, 6 excluded, 0 unchecked and partial=true. The async page at offset 1 returned a distinct job (req_3d597b586430) with the same scope revision. Zero applies only to authorized scope. No job control was invoked.

## Live Plan MCP pagination (LAH-166)

The first limit=32 request was truncated under the 4096-token response cap. Narrowed to limit=8 without increasing the cap. Following distinct root and plan cursors reached the end in 17 pages with 121 unique root/plan pairs and zero duplicates. Registry revision 5ccb6c84e16bfad0942f851b2755f3fe221b12e9b8a7e40c472f069ae1fed158 remained stable. Six unavailable rows were reported across pages. This verifies traversal of the returned scope, including its limitations. It does not establish access to unavailable projects.

## Live async inventory pagination (LAH-167)

Followed operations_inventory async_jobs at limit=16 through 21 pages to the end cursor. Observed 332 unique root/job pairs, zero duplicates, and total 332 on every page. The scope revision remained 7128d9e3019831766044c366614e9c1fc327a7b5dbc2179fbb266ca72a3b9d6b. Scope was partial with 56 authorized and 6 excluded of 62 registered. The scope revision does not freeze job rows, so this is a successful traversal, not proof of an atomic job snapshot. No jobs were controlled.

Live filter checks returned only expired rows for state=expired with ascending creation sort (req_a99bbab5956a), zero queued rows for state=queued (req_0627f9bcbc06), and terminal HTTP-equivalent 400 for an invalid state (req_4889391db9bd). Scope remained partial.

## Live code completion (LAH-168)

With the GPU idle and 12.1 GiB RAM available, one live complete_code request for a Python addition expression selected minicpm5:15b-a2.5b-q4-k-m but returned model_output_truncated, stop_reason=length, status 422 (req_565ef2c37dc5). An earlier call with an unsupported language argument was rejected before dispatch. Source policy now disables thinking by default for complete_code even when the fast tier enables it, preserving explicit overrides. Thirty focused policy/completion tests passed. Hidden reasoning as the cause of the installed failure is unproven; the source fix has not been deployed or verified by inference.

## Import identity correction and source rerun (LAH-169)

The earlier standalone LAH-160 run imported the installed site-packages copy. With PYTHONPATH explicitly set to the checkout's src directory, the actual source service and scheduler decoded the same fixture in 5.41 s with the expected text. The earlier live MCP result remains valid. LAH-162's audit was also repeated with source imports and returned the same counts.

With the merged configuration, a source-import policy check produced think=false for complete_code and think=true for fast_code. Read-only installed telemetry for req_565ef2c37dc5 confirms the 422 and model identity, but its zero token counters do not establish whether hidden reasoning caused truncation. No second live completion was sent.

## Completion transport contract (LAH-170)

The source service, generation owner and model policy sent the selected MiniCPM model with think=false to a controlled backend, even with fast-tier thinking enabled. The backend returned a valid insertion. tests/test_minicpm_completion_transport.py passed 1/1. This verifies the outgoing payload and response handling; the backend was simulated and actual model quality after the change remains unverified.

## Low-profile capacity boundary (LAH-171)

A source-only matrix across seven hardware profiles and four synthetic RAM/VRAM combinations found that low selected no foreground model at or above 6 GiB dedicated VRAM. The low profile now keeps its bounded Qwen 2B/4B choice when at least 4 GiB VRAM and 8 GiB RAM are present. Four new boundary cases and 14 existing preprocessing-topology cases passed. No hardware probe, model download or inference was performed.

## Short classification (LAH-172)

Live assist classify selected MiniCPM but returned model_output_truncated, status 422, stop_reason=length (req_185c0c9e4170). Source policy now disables default thinking for bounded classify output up to 256 tokens, preserving explicit overrides. A controlled backend received think=false and returned a valid label and source span. Four focused completion/classification tests passed. Hidden reasoning is a plausible contributor, not a proven cause. No deployment or second live classification was performed.

LAH-172 policy follow-up: Explicit reasoning effort remains honored for complete_code and classify. Six focused policy and controlled-transport tests passed.

## Missing Basalt pack in live routing (LAH-173)

Two distinct live reason requests, one explicitly selecting STQ3 and one using the default route, returned basalt_model_pack_missing, status 409, operation_not_started=true and retry_count=0 (req_615847cdf6a1, req_056bc5d8bf28). The configured STQ3 pack path was absent. No replacement model was selected or downloaded. This verifies rejection, not successful Basalt inference.

## Basalt switch identity (LAH-174)

Two synthetic packs were qualified once, then observed in alternating order six times. The test forbade file opens, full hash verification and pack metadata reads during observation. Replacing one pack invalidated its identity while the other remained valid. tests/unit/test_basalt_switch_identity.py passed 1/1. This covers the identity observation function, not physical GPU switching or the missing STQ3 pack.

## Native fallback execution (LAH-175)

With source imports and a temporary broker state directory, node --version was classified unknown and returned native_fallback_allowed=true, request_not_sent=true, terminal=true and retryable=false. An independently authorized native subprocess returned exit 0 with a version string. No Hub execution or policy change occurred. This verifies the source broker contract and local native command, not installed MCP routing.

## Retired model pull admission (LAH-176)

Source review found that the administrative pull route could still contact Ollama for a retired AdamPC model. The route now rejects it before opening the provider request, using the existing host-specific retirement policy. Five focused tests passed, including a provider-not-called assertion. This source fix has not been deployed; no model was downloaded or removed.

## Retired pull HTTP and effective roles (LAH-177)

The isolated HTTP server returned 409 for POST /api/models/manage with action=pull on AdamPC. The provider was not contacted. Two focused HTTP/unit tests passed after correcting the test to expect the server's 409 status. Source config loading without hardware probing selected no retired model in the models role values; preprocessing selected qwen3.5:4b-q4_K_M and context relevance selected MiniCPM. This is source configuration evidence, not proof of installed runtime routing.

## Compact card failure reporting (LAH-178)

New source records distinguish compact expansion failure from rejection of an expanded card by schema validation. Status projection and the read-only audit recognize both categories without exposing raw output. One real isolated worker regression and two category checks passed. Historical combined errors remain ambiguous and were not rewritten. No live preprocessing, model changes or queue retries occurred.

## Desktop failure labels and capture limitation (LAH-179)

The installed Local AI Hub window was enumerated. Monitor capture failed twice with 0x80070057, including after activation, and accessibility returned no text. No current visual UI claim can be made. Source desktop projection and Czech catalog now cover both LAH-178 categories. A source cross-check matched both backend categories, English labels and Czech translations. Rust regression assertions were added; cargo/rustc were already active, so no additional build was started. Installed UI and compiled Rust verification remain open.

## Retryable failure visibility (LAH-180)

Project status previously fetched failure reasons only for terminal or unknown outcomes, omitting retryable failed cards. Source projection now includes failed cards while retaining pipeline/model filters and redaction. Four focused tests passed, including a real temporary preprocessing database and project status readback. No live queue or database was changed. Desktop rendering of new categories still requires the pending native build.

## Hardware route matrix (LAH-181)

Twenty-eight source-only cases crossed all seven profile presets with CPU, Intel integrated, AMD discrete and NVIDIA discrete inventories. Tests verified role resolution, retired-model exclusion, bounded scheduler parallelism and non-cascaded preprocessing configuration. CPU/integrated-only routes do not advertise foreground text by default; discrete-capable presets resolve a single foreground identity. All 28 passed. Synthetic inventory does not establish provider installation, quality or physical placement. No model was loaded.

## Restricted HTTP lexical search (LAH-182)

A real isolated HTTP test found that preprocessing mode rejected search before reading the bounded body, unlike gaming mode. The early gate now defers body-dependent read policies to the existing post-parse gate, including scoped plan and agent reads. The test passed in both modes with a real source file and lexical result, while RAG search was blocked before dispatch. Maintenance and degraded state still fail closed. No installed service was changed.

## Restricted scoped plan HTTP (LAH-183)

A real isolated HTTP server read a temporary plan board and execution preview in both gaming and preprocessing modes. Free-text board queries were rejected with 423. One focused test passed. This covers the body-dependent gate fix in LAH-182; the installed service was not updated.

## Restricted database reads (LAH-184)

An isolated HTTP fixture verified that database diagnostics are denied by default. After enabling detailed telemetry only in that fixture, SELECT succeeded in gaming and preprocessing, DELETE and multi-statement input were rejected, and the fixture row remained unchanged. One focused test passed. No production telemetry setting or database was changed.

## Restricted Agent OS reads (LAH-185)

A real isolated HTTP fixture verified task listing, incident inventory and empty-query global memory lookup in both gaming and preprocessing modes. Task creation was rejected with 423. One focused test passed. This does not establish access to production memory or other actions.

## Context delivery modes over HTTP (LAH-186)

An isolated HTTP server indexed a real temporary Python file. Default and explicit adaptive requests returned its source excerpt and evidence path without model generation. Fast returned its deterministic-only degraded result with an adaptive continuation for this query. The retired full mode returned terminal 400. One focused test passed. RAG and optional external backends were disabled in the fixture; live semantic quality remains unverified.

## Explicit retired benchmark over HTTP (LAH-187)

The isolated HTTP regression `tests/test_http_retired_benchmark.py` passed 1/1. An explicit registry-qualified retired 3B model on simulated AdamPC returned 409 without calling the runtime or scheduler. This verifies the source route, not the installed service or a new inference run.

## Desktop preprocessing status wire (LAH-188)

An isolated real HTTP server, temporary preprocessing database and the actual HubClient/desktop bridge returned the selected project’s unknown outcome and `inspect_unknown_outcome` guidance. Raw error text was absent. `tests/test_desktop_preprocess_status_wire.py` passed 1/1. The fixture explicitly permits its temporary root; normal registration ignores ephemeral directories. This covers the Python bridge, not rendered Rust UI or installed production.

## Installed runtime identity (LAH-189)

Read-only inspection on 26 December found the service process chain started at 05:09 local and desktop PID 46452 at 05:06 from `bin/desktop/8.2.1/local-ai-hub-desktop.exe`. The service source selector resolves to `.venv/Lib/site-packages`. Comparing current checkout with that package after newline normalization found different `http_server.py`, `http_routes_post.py`, `preprocess_status.py`, `benchmark.py` and `router.py`; `model_retirement.py` matched. Source digests and installed digests respectively were 6a56c19ec787/f130fb6ccd21, 00cacdd135bb/401b2eb1cbbf, a385178c207d/e72150a3e93f, 1c12d62de0f3/93c7982ec99a, f0fd50de5939/e55b8c7b5f19 and 6b04e193fdeb/6b04e193fdeb. These are abbreviated SHA-256 values of source text with CRLF normalized to LF. Files on disk do not prove which modules the running process has loaded. No restart or installation was performed.

## Compiled desktop focused checks (LAH-190)

A single offline release-profile build with one Cargo job completed. The compiled test executable passed the card failure localization test (1/1), global Plan scope tests (6/6), Operations tests (4/4) and global task tests (7/7). These include headless rendering and exact-owner navigation checks. Seven compiler warnings remain in other modules. The checks cover the compiled shared checkout at build time; they do not prove installed desktop behavior, physical display capture or production deployment. No full suite or installation ran.

## Conditional desktop controls (LAH-191)

The compiled `conditional_controls` ignored test passed with its 67 isolated pointer/confirmation cases. A subprocess captured the complete stdout and stderr after the direct console observation ended before the summary. Exit code 0 and the test summary confirmed completion. The fixture intercepts bridge requests and checks their expected payloads. Native file chooser interaction and the installed window remain unverified.

## Desktop knowledge round trip (LAH-192)

The compiled Rust test `business_observation_review_through_python_bridge` passed 1/1 using the checkout virtual environment. It created a temporary project, read its catalog, previewed and applied a business observation through the actual Python bridge, then read the saved record back into the desktop editor. The temporary project was removed by the fixture. This is a local isolated round trip and does not establish installed UI or production behavior.

## Native section rendering (LAH-193)

The compiled `native_section_visual_review` test passed 1/1 with the native eframe renderer. It captured 14 screenshots for seven fixture sections at wide and compact sizes. PNG copies are in `C:/AI/benchmarks/local-hub-verification/native-sections-8850659389da/`. Projects compact, Work compact and Diagnostics wide were visually inspected. This was a separate fixture window with synthetic data; it does not verify the installed window or live Hub data.

## Native workflow detail views (LAH-194)

The isolated native `native_visual_review` test passed 1/1 and captured six views. Plan board and incident detail screenshots were inspected. PNG copies are under `C:/AI/benchmarks/local-hub-verification/native-workflows-7665f8eb18e7/`. The board uses a selected fixture project; this does not prove the all-project catalog or installed UI.

## Effective local routing (LAH-195)

Loaded the current checkout configuration without hardware probing or inference. Actual router classification selected MiniCPM5 Q4 for fast code and Basalt STQ3 for heavy code, heavy reasoning and general. Draft resolves to MiniCPM5, vision to Qwen 9B NVFP4 and preprocessing to Qwen 3.5 4B Q4. None of the classified routes was the retired 3B model. The configured Basalt executable and identity proof exist, while the STQ3 pack is absent. File existence does not qualify execution. No model was downloaded or switched.

## Browser and vision HTTP acceptance (LAH-196)

Focused loopback tests exposed four failing vision assertions because the test fixtures stubbed vision but omitted the provider capability declaration. The fixtures now explicitly enable the stubbed provider locally. Browser capture/origin, stage/commit/abandon, tokenless origin, PNG/WebP upload and animated WebP rejection passed (6/6). No provider was started or installed. This verifies HTTP admission and bridge behavior with a stub, not browser extension capture or real inference.

## Capability and device inventory (LAH-197)

The current checkout configuration advertised vision and speculative draft through the shared capability registry. Enabled tool action counts were status 1, repo 86, task 33, RAG 7, coordination 77, artifact 4 and work 6. These are declarations, not execution receipts. Read-only hardware detection selected high on Windows and reported an RTX 5070 Ti with 16,303 MiB, plus two virtual monitors. No physical NPU was reported by this pass; OpenVINO runtime enumeration was intentionally skipped. Actual model placement and alternate-device fallback remain unproven by inventory.

## Browser capture rollback (LAH-198)

Four focused tests passed for SQLite commit failure, cancellation during a batch, abandonment during an in-flight commit and expiry during an in-flight commit. The tests use temporary storage or a controlled capture stub and verify rollback or cancellation. Live extension behavior remains outside this check.

## Registered Plan and Operations wire recheck (LAH-199)

After the shared wire fixture changed, both current tests passed (2/2). Real loopback HTTP, desktop bridge subprocesses and MCP returned matching registered-project pages. The plan fixture covered 26 unique plans and fenced continuation; Operations covered async jobs, work orders and swarms across two registered roots, excluding the unregistered root and private payloads. This is isolated source integration. The compiled UI checks in LAH-190 and native fixture screenshots do not prove an installed all-project rollout.

## Native global views (LAH-200)

Added the opt-in `global_visual_review::native_global_views` fixture test. The compiled test passed 1/1 and rendered all-project Plans and Async jobs in a separate native window. Both screenshots were visually inspected and show two distinct project owners. PNGs are in `C:/AI/benchmarks/local-hub-verification/native-global-89c5fcd383c5/`. This fixture uses English and intercepted transport; live installed UI and Czech global rendering remain unverified. LAH-199 covers the source wire path.

## Operations partial scope and language (LAH-201)

The desktop rejected a valid partial inventory because the current API returns `total: null` and `known_total` when the registered scope is incomplete. The page validator and displayed count now accept the known count only with explicit incomplete scope and total status. Pagination remains checked against the known count. Operations state labels now use the selected English/Czech locale, preserving unknown state strings.

Two focused tests passed in an isolated offline Rust harness using the extracted source functions and real serde_json. Evidence harness: `C:/AI/benchmarks/local-hub-verification/operations-contract-3mfnlzlg/`. This does not compile the whole desktop or prove native rendering. Full desktop integration and Czech screenshot review remain pending. No installation or restart was performed.

## Operations Python-to-Rust wire check (LAH-202)

The actual checkout inventory reader generated 12 synthetic SQLite pages covering async jobs, work orders and swarms, with complete and incomplete registry snapshots and offsets 0 and 50. The extracted desktop validator accepted every page and agreed on row counts and known totals. Each kind crossed the 50-row boundary. Fixture roots were absolute Windows paths. The authorization and registry inputs were controlled; no live store or jobs were modified. Reproduction script and results are in `C:/AI/benchmarks/local-hub-verification/operations-contract-3mfnlzlg/wire-check.py` and `wire-results.json`. This is a source contract check, not a compiled desktop or installed UI test.

## Compiled Operations and native Czech views (LAH-203)

The focused release desktop test binary passed all five `global_operations` tests, including the corrected partial page and rendered known count. The locale test passed 1/1. The native global views fixture passed 1/1 and captured four English/Czech Plan and Async jobs screenshots. The Czech screenshots were visually inspected and show the translated headings, actions and Běží/Hotovo states. PNGs are in `C:/AI/benchmarks/local-hub-verification/native-global-3fb796db9a10/`. Seven existing desktop warnings were emitted. This uses synthetic project data and a separate native window; installed UI, live traffic and deployment remain unverified. No service restart or installation was performed.

## Basalt repeated metadata hashing (LAH-204)

The provider previously recomputed SHA-256 over the same execution proof on every resident identity check. It now reuses the digest for identical canonical proof content under a lock. Static renderer metadata hashes are memoized by exact canonical JSON with a bounded process-local cache. Changed content is hashed and checked against the existing binding and pins. File identity checks and full weight verification rules remain unchanged.

Two new regression tests verify six repeated resident checks and six renderer checks, then changed input rejection. The related serial suite passed 49/49 and Ruff passed. This uses synthetic proof data; no real weight was read, no model switched and no runtime was deployed. The bounded metadata cache can evict old entries after 256 distinct values.

## Model admission in retained results (LAH-205)

A real isolated scheduler and generation service returned a confirmed not-started missing-pack failure with the expected error code and admission reason, with zero inference dispatches. Retained desktop results now translate a small allowlist of confirmed model admission failures. Unknown outcomes take precedence and arbitrary backend text is never shown. The compiled desktop regression passed 1/1 in English and Czech.

The focused Python fallback and admission checks passed 14/14. Two stale fixture assumptions were corrected to declare the explicit fallback mapping and accept the current circuit-breaker epoch argument. Ruff passed. Seven existing desktop compiler warnings remain. No actual model was loaded or installed; installed UI remains unverified.

LAH-205 follow-up: the complete focused fallback and local availability files now pass 96/96 together. Retired-host candidates are explicitly expected to remain undispatched; repetition tests now provide the required model-to-model mapping. Ruff passed.

## Live general-role diagnosis (LAH-206)

At the current listener on 127.0.0.1:11435, one GET of /api/capabilities returned 200 in 0.076 s. Classify, extract and summarize were grey with zero evidence routes; embedding retrieval and reranking were grey with zero evidence routes despite operational availability. This is capability metadata, not proof of quality or execution. One GET of /api/models/resident?role=general returned 200 in 0.213 s, configured basalt:qwen4-35b-a3b-stq3, eligible false, reason identity_unverified. The configured pack is absent on disk. A sanitized snapshot is in C:/AI/benchmarks/local-hub-verification/live-capabilities-20261226.json.

Source now reports an exact allowlisted missing-file reason before attempting identity or residency checks. Three tests exercise actual filesystem blockers without loading a model. Related HTTP and resident scheduler tests passed 73/73; Ruff passed. The installed listener still returned the older reason. No model was loaded or installed.

Read-only source comparison found installed package files matching current http_server, http_routes_post, preprocess_status, router, service_generation and registered_operation_inventory. benchmark, basalt_provider and basalt_identity differed. The installed desktop file matched the current release file by SHA-256 prefix 2f78571dd77a. These on-disk comparisons do not prove the running process loaded the same code. No restart or deployment was performed.

LAH-206 live vision follow-up: one GET of /api/models/resident?role=vision returned 200 in 0.38 s. The configured Qwen 9B NVFP4 vision role had tasks and resident-only dispatch enabled, but explicit_load_policy_unavailable, eligible false and no verified resident model. This does not establish failure of ordinary non-resident vision inference. No image or model was submitted.

## Installed Home accessibility and vision policy (LAH-207)

The installed Local AI Hub window exposed a real Home accessibility tree. After activation it reported connection checked, no current work, zero active/running/queued, no loaded main model, no current-period savings and no current-session telemetry samples. It also showed 627 unknown-outcome requests. These are displayed values, not independent proof of scheduler state. The earlier capture displayed an unrelated Windows security overlay. Requests navigation was blocked twice by that non-target overlay; no security prompt was acted on. The sanitized observation is in C:/AI/benchmarks/local-hub-verification/live-home-accessibility-20261226.json. Installed Requests and Operations navigation remain unverified in this pass.

The checkout's effective configuration has explicit_model_loads false, no lazy_load_models selection, managed_with_ollama true and Ollama enabled. An in-memory attempt to enable only the strict flag failed validation because the pinned lazy managed CUDA vision route is required. No configuration was written. Source now distinguishes disabled explicit policy from missing resident dispatch in the read-only vision projection. Focused vision/general tests passed 41/41 and Ruff passed. This does not enable strict vision or verify a loaded vision model.

## Cached patterns across Home and Performance (LAH-208)

Home and Performance & health share the recent-pattern renderer. Cached status snapshots were not consistently marked as last reported in the Performance renderer. The shared renderer now warns for `snapshot_cached` as well. A compiled release desktop test rendered the actual egui accessibility tree with fresh, cached, stale, unavailable and degraded fixtures and passed 1/1. Seven existing compiler warnings remain. This is a source-built fixture, not installed UI navigation or proof of live telemetry values. Cached snapshots can still be within the backend cache TTL; the warning conservatively asks for refresh before acting. No deployment or restart.

## Benchmark input boundary (LAH-209)

Malformed `num_tokens` previously raised during HTTP conversion. The route now returns HTTP 400 with a confirmed not-started result before calling the benchmark runner. Four malformed inputs and the existing retired-model HTTP test passed through a real isolated loopback server (5/5). The runner was mocked and never dispatched inference. Ruff passed. Installed service unchanged.

## Benchmark response status (LAH-210)

The benchmark HTTP route previously returned 200 for runner failures. It now uses the shared operation-result status mapping. Invalid context and missing model return 400 before dispatch, missing runtime returns 503, and retired benchmark identity carries 409. Unknown outcomes retain their response metadata. Isolated HTTP and benchmark retirement checks passed 24/24; Ruff passed. No live inference or installation.

LAH-210 client follow-up: the real HubClient over isolated loopback received HTTP 400 for invalid context, with operation_not_started and no outcome_unknown. Focused test 1/1 and Ruff passed.

## Effective route inventory (LAH-211)

`tools/audit_model_routes.py` reads effective config without hardware probes, evaluates the real router for four foreground tasks and checks configured Basalt file presence. Current fast code selected MiniCPM, review/general/reasoning selected Basalt STQ3, OpenCode selected STQ3, and preprocessing selected Qwen 4B. The STQ3 pack is missing while its proof file exists. No hashes, provider startup, inference or quality checks occurred. JSON: `C:/AI/benchmarks/local-hub-verification/model-routes-20261226.json`. Synthetic audit regression 1/1 and Ruff passed.

## Installed Home navigation retry (LAH-212)

Installed Home accessibility reported main model `gemma4:12b-it-q4_K_M`, 0 active/running/queued, 627 unknown outcomes and unavailable recent patterns. A separate GET `/api/ps` returned 200 with an empty model list. These are different views at different times; they do not prove a dispatch or a contradiction between providers. Performance navigation failed because its accessibility click was outside the window. Scrolling did not make it clickable; the view finder was covered by PickerHost.exe. No security prompt was bypassed. Installed Performance navigation remains unverified. Sanitized observation: `C:/AI/benchmarks/local-hub-verification/live-residency-home-20261226.json`.

## Native fallback over real loopback (LAH-213)

Two integration tests used real sockets with auto-start disabled. A reserved non-listening port produced a confirmed unsent request, terminal/non-retryable evidence, followed by an independently authorized local file read. A server that received the command body and dropped the response produced unknown outcome and exactly one submission. No Hub process or command was executed. Tests 2/2 and Ruff passed. This checks transport evidence, not the behavior of every external agent host.

## Persisted project index snapshot (LAH-214)

Read-only SQLite inspection covered 62 registrations. 36 workspaces had at least one RAG chunk, 26 had none. Persisted project statuses were 4 running, 42 waiting, 5 queued, 4 paused, 7 error; 11 rows had the paused flag. Six waiting RAG rows contained GPU admission errors. These are stored states, not proof of currently running work or GPU ownership. Chunk presence does not prove complete coverage. Per-project snapshot: `C:/AI/benchmarks/local-hub-verification/index-presence-20261226.json`. No jobs resumed or reservations changed.

## Live Ollama compatibility identity (LAH-215)

One GET `/api/tags` returned 503 with 16 rows and `complete=false`; three rows lacked identity. One POST `/api/show` for a returned verified-name row returned 200, with the same digest and details present. This proves one installed metadata path at that instant. It does not prove model execution or alias rebinding. No inference was submitted. Snapshot: `C:/AI/benchmarks/local-hub-verification/live-tags-show-20261226.json`.

LAH-215 vision follow-up: live `/api/show` for `qwen3.5:9b-nvfp4-vision` returned 200 with metadata, `digest=null` and `identity_available=false` in 0.432 s. This does not verify the weight identity or inference. Snapshot: `C:/AI/benchmarks/local-hub-verification/live-vision-show-20261226.json`.

## Isolated deletion and watcher recovery (LAH-216)

Two current targeted tests passed. The real temporary preprocessing pipeline indexed a source, removed its references and retrieval results after deletion, and indexed the recreated source without retaining the old result. A controlled watcher event during admission pause requested reconciliation. Embeddings and the watcher observer were fixtures. No live project was changed and no model was loaded.

LAH-216 CPU worker follow-up: the real temporary CPU scheduler and filesystem watcher passed pause/reopen, edit, rename, delete and offline recreation in 19.85 s. The first run exposed a test race between separately committed code-index pruning and file-reference cleanup. The test now waits for both durable stores before asserting completion. No GPU or installed project was used.

LAH-216 RAG follow-up: the isolated durable-step test with RAG enabled passed 1/1 in 18.42 s. It covered pause/reopen, indexing, search, update and deletion across the temporary code, deterministic and RAG stores. Workers were disabled for this test and embeddings were synthetic. The actual CPU worker and watcher are covered separately above.

LAH-216 worker/RAG integration: the real temporary CPU scheduler and filesystem watcher passed the pause/reopen, edit, rename, delete and offline recreation scenario with RAG enabled (1/1, 26.29 s). The embedding provider was synthetic and the GPU worker disabled. Lexical retrieval and removal were checked against the temporary RAG store. The separate no-RAG durable-step variant also passed 1/1. No live models or projects were changed.

## Current hash lifetime recheck (LAH-217)

After runtime source changes, three focused tests passed. Two small GGUF fixtures were alternated without repeated hashing; a fresh cache and a same-size, restored-mtime replacement forced verification. Basalt proof metadata reuse and changed-input rejection also passed. Ruff passed. This is synthetic filesystem evidence, not a real large-weight startup measurement.

## Preprocessing status through desktop bridge (LAH-218)

The real isolated HTTP server, HubClient and desktop bridge now verify unknown outcome guidance, measured hash progress and ETA, and a waiting state with no ETA. The test seeds a temporary database and synthetic timing samples. It passed 1/1; Ruff passed. This does not prove live ETA progression or rendered desktop behavior.

## Preprocessing asset inventory (LAH-219)

Extended `tools/audit_model_routes.py` to check the registered preprocessing role graph against local roots. It reports whether all required files share a size-matching root. Size matches do not verify hashes or device qualification. Two focused tests and Ruff passed. On this checkout the configured Qwen3.5 4B Q4 file matched size in the preprocessing and research roots; the configured Basalt STQ3 pack was absent. No files were downloaded, moved or loaded. Hardware probing was disabled for the audit.
LAH-219 follow-up: Windows file IDs and `samefile` confirmed the two Qwen3.5 paths refer to one file with two hard links. The audit now groups filesystem identities; three focused tests and Ruff passed. This does not verify the weight digest.
## Benchmark default and audit source identity (LAH-220)

The audit now loads and checks the checkout source explicitly. Previously its CLI could import the older site-packages installation; earlier CLI routing evidence is superseded by this source-bound run. The effective source configuration has no primary override, so the benchmark default is MiniCPM fast_code. Explicit general and OpenCode roles resolve to Basalt STQ3, whose pack is absent. Four focused tests and Ruff passed. No benchmark was dispatched. This does not establish installed routing.
## Checkout-bound desktop subprocesses (LAH-221)

The desktop launcher normally selects the managed installation. Two all-project wire tests previously launched that selector in subprocesses, so their bridge evidence could refer to the installed package. The test-only launcher now selects checkout source and asserts the client module path. Registered catalog and operations passed 2/2 on this path. Business logic export passed 1/1 on the same path. Ruff passed. Other desktop subprocess tests retain their existing behavior; installed native UI remains unverified.
## Desktop HTTP checkout acceptance (LAH-222)

Three offline desktop HTTP/IPC scenarios now run against checkout source. Work-order scope and bridge roundtrip/reset passed. Ollama management initially failed because the expected resident projection omitted four runner-memory fields. The fixture was corrected against the source contract; the focused rerun passed. Ruff passed. The managed supervisor lifecycle test was left unchanged and not run. Ollama was a local fixture, not a live model backend.
## MCP stdio registered inventory (LAH-223)

The registered catalog test now starts an actual checkout-bound MCP stdio server with autostart disabled. A protocol session initialized and called plan_catalog and operations_inventory against the isolated HTTP fixture. Both matched the in-process projections. Focused test 1/1 and Ruff passed. This proves local protocol integration, not installed agent configuration or production UI.
## Installed desktop accessibility witness (LAH-224)

The installed 8.2.1 desktop exposed Index inventory through Windows accessibility. It displayed 1–42 of 42 workspaces, reported root availability, recorded preprocessing states and file/chunk counts. This is a visible accessibility snapshot, not proof that the stored states are current. A safe close of the project selector was rejected because the point was over PickerHost.exe. Navigation to Plan/Operations and Performance remains unverified. No system prompt was bypassed, and no service was restarted.
## Installed index inventory scope (LAH-225)

Paired read-only GETs of `/api/rag/workspaces?limit=100&offset=0` and `/api/preprocess/projects` returned 42 inventory rows and 62 registered projects. Root comparison found 36 shared, 26 registered-only, and 0 inventory-only rows with a reported root. The remaining 6 inventory rows lacked a root. The installed UI's 42 count matches the RAG endpoint, which lists indexed workspaces; it does not enumerate every registered project. The project registry is needed to inspect the other 26. The two requests were sequential, so concurrent changes can affect the comparison. No refresh, reindex or resume was requested.
## Alternative preprocessing candidate inventory (LAH-226)

`tools.audit_model_routes --preprocessing-model gemma4:e2b-it-qat-q4_0` found a size-matching E2B file under the local research small-profile root. The configured Qwen route was unchanged. This checks one candidate file only, with no cascade, hash, device qualification or inference. Five audit tests and Ruff passed. CPU/iGPU performance and quality on this machine remain unmeasured.
## Live MCP Git status (LAH-227)

The connected `local_ai_repo` returned successful `git_status`, request `req_b5852bbf0534`, on master. It reported 312 modified, 135 untracked and 0 staged, matching a native `git status --porcelain=v1 --untracked-files=all` count. The MCP response was truncated to sample paths; counts were complete. This verifies the live read action only. No Git mutation or model inference occurred.
## Live MCP scoped diff (LAH-228)

Connected `git_diff` for one test file returned request `req_34ba565fdc13`, working-tree comparison, one changed file and 2 insertions/2 deletions. Native `git diff --numstat` agreed. The `diff` field had reduced context; `raw_diff` retained the full visible hunk. The response reported `truncated=false` for the overall response. Use `raw_diff` when exact patch context matters. No Git write occurred.
## Live MCP context routing (LAH-229)

Connected `local_ai_task` action `route` accepted a short synthetic three-line input and returned success, routed=true, a source-line evidence range and local_selector_used=false. Request `req_4251aabb55c5`. This verifies the live deterministic route only; it does not establish model-selector quality or inference. No retry or model load was requested.
## Disabled auxiliary public routes (LAH-230)

After commit `3e647595`, four focused public-route cases exercised empty, null, whitespace and NUL-bearing auxiliary model settings. Embedding and reranking returned explicit unavailable results before provider loading. Temporary state only; no weights or live settings changed. Ruff passed. This does not measure embedding or reranking quality.
## Index inventory navigation (LAH-231)

The desktop Index inventory now explains its RAG-only scope and offers Open Projects for the full registered list, including projects without a RAG index. English and Czech accessibility labels and the Projects destination passed a focused compiled test (1/1). Seven existing warnings in other desktop files remain. Installed UI was not rebuilt or deployed; the live overlay still prevents navigation acceptance.
LAH-231 follow-up: a compiled egui pointer-event test clicked Open Projects and verified the Projects view and selected repository were preserved. 1/1 passed. This is source UI interaction evidence, not installed desktop acceptance.
## Remaining live acceptance after navigation fix (LAH-232)

Installed desktop activation succeeded, but closing the project selector was rejected again because PickerHost.exe covered the target. No system prompt was bypassed. A point-in-time resource check reported RTX 5070 Ti 9083 MiB free, 1% GPU utilization, and 4.4 GiB free system RAM. This did not establish sufficient capacity for the configured large or vision routes. No inference or model loading was requested. The source navigation fix and compiled interaction test in LAH-231 remain undeployed. Installed acceptance requires the operator to clear the overlay and coordinate any rollout.
## Native preprocessing context recheck (LAH-233)

On the current checkout after bcfd59b7, python -B -m pytest -n 0 -q --tb=short tests/test_native_preprocessing_context.py passed 4/4. The tests cover the context bounds and CUDA preset construction with mocked hardware and artifacts. No GPU runtime or model was started; integrated-device placement and actual memory consumption remain unverified.

LAH-233 follow-up: added two isolated iGPU preset cases for 4096 and 65536 configured tokens. The complete focused file passed 6/6. Ruff passed via the repository virtual environment; system Python has no Ruff. Hardware and model execution remain untested.

## Qualified iGPU context preservation (LAH-234)

The Meteor Lake E2B profile requests 16k for production cards, but the isolated native iGPU preset previously capped all routes at 8k. The qualified E2B branch now preserves up to 16k; other iGPU and CUDA presets retain the 8k cap. Actual allocation admission remains required. Focused preset tests passed 9/9 and Ruff passed. Device allocation, throughput and installed behavior were not measured.

LAH-234 integration follow-up: a synthetic Windows Meteor Lake inventory now passes the real hardware matcher, profile selection and native iGPU preset construction together. The focused file passed 10/10; Ruff passed. Artifact presence is mocked, so this is not device or installed-runtime proof.

LAH-234 native preset follow-up: the real preset writer generated a temporary hub.models.ini with ctx-size 16384, f16 KV and flash-attn off from the synthetic Meteor Lake profile. The 1/1 integration case passed. A tiny synthetic GGUF file was used; no runner was launched.

## Multilingual source guard and live plan (LAH-235)

Live MCP plan_board_view for task_features returned complete, request req_d50bba5c023f, revision c35a529f7b6dabb52466d0cd310c625cce0cf52294b0b1c9558268bdcc8373d4. Its done state still lists independent labels, multilingual holdouts and runtime qualification as open. Live status reported Hub 8.2.1 online, no active model and unknown VRAM pressure; capability states were grey and the response truncated. No inference was requested.

Four synthetic English, Czech and German source-guard cases passed, including Unicode identifiers, source-digest mismatch and comments. Ruff passed. These manually constructed cases test exact source evidence only; they are not independent semantic labels or multilingual quality qualification.

## Desktop archive receipt acceptance (LAH-236)

After the shared Rust build slot became available, cargo test --manifest-path desktop/Cargo.toml --locked --offline -j 1 views::archive_results::tests -- --nocapture passed 19/19 against the current source checkout. The set covers rendered receipts, incomplete imports, redacted errors, transfer progress, cancellation labeling, one-time diagnostics password display, and returning to actions without repeating a transfer. Seven existing warnings in other desktop files remain. Installed desktop behavior and live archive operations were not exercised.

## Current RAG workspace inventory read (LAH-237)

One live `local_ai_rag(action="list", limit=10, offset=0)` request returned total 42 and `truncated=true`, request `req_5b32c0e203dd`. Its visible sample showed `.local-ai-hub` (202,989 chunks, 3,628 files, preprocessing phase `rag` status `running`), plugin 8.2.1 (phase `serena_optional`, status `waiting`), and DRD-OS (135,405 chunks, 2,233 files, phase `rag` status `running`). These are point-in-time stored/UI fields; the truncated page does not establish full inventory or active worker execution. No index, search, resume or inference was requested.

## Retired benchmark and pull route regression (LAH-238)

On AdamPC, focused default and explicit evaluation selection passed 10/10 tests. Direct retired-model pull and benchmark endpoint protections plus route identity passed 5/5 additional tests. Explicit `qwen2.5-coder:3b` evaluation is rejected before dispatch, and default selection skips the retired identity. These are source-bound tests, not requests to the running installation. No model pull or inference was issued.

## RAG list pagination recheck (LAH-239)

Three live `local_ai_rag(action="list", limit=1)` pages at offsets 0, 1 and 2 returned one distinct workspace each, total 42, without truncation. Requests `req_7bd2f99acb60`, `req_90fd083010a7` and `req_ccc3f5776eef`. The first workspace reported 202,989 chunks in the preceding limit-10 sample and 200,973 in the later page-1 sample, with files changing 3,628 to 3,629. Inventory is mutable during observation; page traversal proves bounded paging only, not a consistent snapshot or active preprocessing. No index/search/resume/inference.

## Live generic MCP client capability response (LAH-240)

Connected `local_ai_coord(action="client_status")` returned success. The current client is `generic_mcp`, adapter `5.0-pragmatic`, stdio surface, AGENTS.md instruction target, integrated instructions, advisory support. It declares no goal system, reasoning-token, shadow-event or token-tracking support and no hooks. This verifies the current metadata response only, not host-side enforcement or every client integration. No mutations.

## Live cross-project plan catalog (LAH-241)

Connected `local_ai_coord(action="plan_catalog", limit=1, offset=0)` returned success, metadata-only, registry snapshot complete with 62 registered rows, 0 invalid and 0 unknown. The response was partial at the project page boundary and returned one project (DRD-OS) with one active plan. `next_root_offset=1`; request `req_34821c8bdcd7`. This verifies the live first page and registry metadata, not every project's readable plan state or full pagination. No plan changed.

## Plan catalog continuation and revision fence (LAH-242)

Continuation at offset 1 first returned terminal 400 because it omitted the required registry revision. Supplying the exact `state_revision` from LAH-241 returned the next project successfully, with the same revision, complete 62-row registration snapshot, and next offset 2. Request `req_c7f3084466aa`. This verifies the live continuation fence and one page. No plan changed; the catalog remains partial across 62 projects.

## Plan catalog nested continuation under concurrent change (LAH-243)

Offset 2 with the LAH-242 registry revision returned Immich and MutagenApp. MutagenApp exposed further plans with `next_plan_offset=3` and plan revision `b2260f881b31cd522796d89752648084202cb8b8ed88d8a4214ebadc40705497`. A continuation using both exact revision fences returned terminal 409 `catalog_changed` (`req_177567e0b749`, restart offset 0). The directory changed during paging, so the server failed closed instead of mixing snapshots. No retry or plan mutation. Full nested continuation remains unverified under stable state.

## Live asynchronous operation inventory (LAH-244)

`operations_inventory(kind="async_jobs", limit=2, offset=0)` returned success, 323 known jobs, complete total, and a partial two-item page. Registry snapshot covered 62 roots, 56 authorized and 6 excluded, with 0 invalid/unchecked. First rows were expired review_diff jobs. Continuation using returned state and registry revisions was rejected terminal 400 because the live action schema does not advertise those revision arguments, despite the checkout source contract requiring/accepting them. No second request or operation mutation. First page only; the reported historical job states are not live workload status. Request `req_cf56fbe1c1af`.

## Live work order and swarm inventories (LAH-245)

`operations_inventory` returned success for `work_orders` and `swarms`, each with complete known total 0 and no rows. Both report `complete=false` because the registered operation scope is partial: 62 roots, 56 authorized, 6 excluded. Thus zero means no known entries in the authorized checked scope, not global absence. Requests `req_c01e4ae3976b` and `req_1df0d80eb7d8`. No mutation.

## Source operations inventory continuation contract (LAH-246)

Focused checkout tests `tests/test_registered_operations_wire.py`, `tests/test_registered_catalog_wire.py`, and `tests/test_registered_operation_inventory.py` passed 25/25. The source contract validates state and registry revisions, exercises HTTP/MCP continuation and changed-scope rejection, and bounds per-page results. This does not resolve LAH-244's live schema mismatch; source tests run against checkout and the installed Hub remains unchanged.

## Live artifact metadata list (LAH-247)

Connected `local_ai_artifact(action="list")` returned four `vision-output` metadata rows, with artifact IDs, timestamps and sizes, request `req_2222a14e248a`. The route accepts no offset or `max_chars`; an initial call with `max_chars` returned terminal 400 and argument help, then a corrected call succeeded. Listing proves only the returned metadata sample; artifact contents were not fetched or exposed.

## Plan catalog root continuation recheck (LAH-248)

Using the unchanged registry revision, root offset 3 returned MutagenApp successfully (request `req_0c8638ff2991`). The project plan revision remained `b2260f...` but its `next_plan_offset` was 2 here, while it had been 3 at offset 2 in LAH-243. This is live plan-directory mutation during paging; the root page is valid but nested continuation cursor is not stable. The earlier stale nested cursor was correctly rejected with `catalog_changed`. No retry or writes.

## Live asynchronous job state filter (LAH-249)

`operations_inventory(kind="async_jobs", inventory_filters={"state":"running"}, limit=2)` returned success and known total 0 in the authorized checked scope, request `req_8fd5bad1c64a`. The scope still excludes 6 of 62 registrations and reports `complete=false`; this is not proof of no running jobs across excluded repositories or other runtime views. Filter acceptance and empty result verified, no jobs changed.

## Live exact source slice pagination (LAH-250)

Connected `local_ai_artifact(action="source")` read `src/local_ai_hub/model_retirement.py` lines 29–42 in four 200-character slices. The same SHA-256 `4a238a225bd9a362c79b771c0fa4b145b1d3b2f2b3d4a91452a9dea38c43897f` was required and returned on each continuation. The final response had `next_offset=null` but still `complete=false` and `partial=true`, although requested lines were covered. This verifies hash-fenced bounded slicing and exposes a completion-flag limitation. No source was changed by MCP.


LAH-250 interpretation correction: checkout `slice_source_document` defines `complete` as `not truncated`, and `truncated` is true for every nonzero offset. Therefore a final continuation can have `next_offset=null` and `complete=false` by design. Null `next_offset` shows the requested slice interval is exhausted. This is a conservative per-response flag, not evidence that bytes were missing; no source defect established.


LAH-250 source contract checks: `tests/unit/test_source_slice_mcp_contract.py` and `tests/test_mcp_repo_source_range.py` passed 27 tests, with one Windows symlink permission skip. They cover slice offsets, continuation digest fence, selected range exhaustion and MCP projection. The `complete=false` continuation behavior matches the source contract. Host symlink acceptance remains untested.

## Live one-day evaluation report (LAH-251)

Connected `local_ai_task(action="evaluation_report", evaluation_days=1)` returned success, request `req_0ccee380dd78`. Window contained 67,437 events and 11 inference events, but 0 matched tasks and 0 records in either cohort. Gate correctly returned hold, `insufficient_matched_tasks`. Response explicitly marked detail incomplete and truncated because decision-grade lists were omitted at the requested budget. Generated timestamp matched current UTC at observation. This verifies aggregate reporting and fail-closed gate behavior only; it provides no task-quality estimate. No inference was submitted.


LAH-251 follow-up: a second one-day report at a 2,600-token response budget remained truncated with the same omitted decision-grade lists, request `req_9728982641a2`, despite the compact aggregate being small. The endpoint exposes only `days` in this action and the server applies its own event/list cap. Aggregate gate remains `hold`, 0 matched tasks. Larger MCP envelope does not restore omitted decision rows; report is valid only as aggregate evidence.

## Current audit plan status (LAH-252)

Live `plan_board_view` for `task_audits` returned `in_progress`, request `req_afec381f31d9`, revision `608f732001ba7233cd272490f46f13617ed5d8be7f7005f65262851d7ddc84c5`. Its prior next action still says the desktop receipt test awaits a Cargo slot, but LAH-236 has since passed 19/19. Remaining blocker text still names missing STQ3 and unverified installed UI/live retrieval. This is stale task guidance; no plan edit was made because current plan ownership/revision is shared and the blocker list needs owner reconciliation.

## Audit plan stale next-action correction (LAH-253)

The revision-fenced MCP edit updated only `task_audits.next_action` and `blocker`, preserving task criteria and scope. Mutation succeeded with new file revision `6e20f19f2606a69f5926d26916d8ccfa016aa0cb4dd7561b544d90e033396fc8`. A follow-up live `plan_board_view` confirmed 19/19 desktop receipt source tests recorded as passed and retained open installed UI, STQ3, runtime, inference and excluded-scope gaps (`req_59162d31aaab`). No task completion state changed.

## Live model catalog and single-process hash verification (LAH-254)

Read-only `local_ai_status` returned Hub 8.2.1 online, Ollama online, no active model, GPU admission available, nominal VRAM pressure and fresh VRAM telemetry (request `req_c246869746be`). Local Ollama `/api/version` returned 0.40.16; `/api/tags` listed the installed catalog and did not include Basalt STQ3. Effective `config.runtime.toml` still routes `heavy_code`, `general`, `reasoning`, `opencode` and preprocessing warm-up to `basalt:qwen4-35b-a3b-stq3`, with pack path `C:\AI\models\research\basalt-20261224\Qwen4-35B-A3B-STQ-3.000bpw-16GB.basalt`; direct existence check returned `STQ3_MISSING`. No download, model load or inference was performed. Configured route is therefore unavailable in this installation; fallback and actual role behavior remain unverified here.

Focused source test `python -m pytest -q tests/unit/test_model_hash_switch_lifecycle.py` passed 1/1. It counts local model hash calls across two-model switching, verifies a fresh process cache rechecks, and replaces bytes while restoring mtime to confirm changed content cannot reuse old proof. This is checkout-level synthetic file evidence, not proof of installed runtime behavior or hashes for real model weights.

## Live artifact get and section-slice continuation (LAH-255)

Connected `local_ai_artifact(action="list")` returned four current `vision-output` metadata entries (request `req_0b2aa177709f`). Read-only `get` of `art_775408137e9d24e414ea3357` returned its 544-character JSON text with `complete=true`, request `req_4cba1989285d`. A `slice` of section `json:summary` at offset 0/max_chars 100 returned `next_offset=100`, `truncated=true`, `complete=false`; continuation at offset 100 returned the remaining 9 characters, `next_offset=null`, `truncated=false`, `complete=true` (requests `req_276122806c9f` and `req_294d4b6d4793`). This verifies live metadata, exact artifact retrieval, section selection and continuation. Artifact content was an existing vision summary; no model inference, artifact creation, image-quality validation or provenance validation was performed.

## Native fallback transport boundaries (LAH-256)

Focused source tests `python -m pytest -q tests/test_native_fallback_loopback.py tests/unit/test_native_fallback_transport.py` passed 11/11. Loopback and transport fixtures cover refused connections with proof that no request was sent, terminal unsent requests, read-only fallback authorization, and lost/ambiguous responses that must not trigger host replay. This verifies client and MCP transport policy in checkout code; it does not simulate a real Hub outage or prove installed client behavior.

## Unconfigured and retired model route guards (LAH-257)

Focused source tests `python -m pytest -q tests/test_unconfigured_model_routes.py` passed 6/6. They confirm missing role configuration stays empty instead of inventing retired weights, configured primary remains explicit, benchmark routing rejects unsupported kinds, managed llama.cpp refuses implicit aliases, and distinct role models are not substituted for unrelated roles. Synthetic configuration only: no Ollama request, model download, weight load, inference, or installed runtime route was exercised.

## Model route audit assertion correction (LAH-258)

The first run of `python -m pytest -q tests/test_audit_model_routes.py` exposed one false failure: its fixture config explicitly set `fast_code="fast"`, but the assertion required every foreground task, including `code`, to select primary `foreground`. Direct fixture output confirmed the router correctly selected `fast` for code and primary `foreground` for review/general/reasoning. Corrected the test expectation in `tests/test_audit_model_routes.py`; rerun passed 6/6. No router implementation changed. This validates only synthetic route classification/config/file-presence audit, not provider availability, model weights, inference or runtime quality.

## Synthetic hardware-profile route matrix (LAH-259)

Focused source test `python -m pytest -q tests/unit/test_profile_route_matrix.py` passed 28/28 across configured profiles and synthetic CPU, Intel iGPU, AMD dGPU and NVIDIA dGPU capacity inputs. It verifies no retired model is selected on AdamPC, no foreground model roles on CPU/integrated cases, shared foreground route on qualifying discrete-GPU cases, single-model parallelism, and configured non-cascade preprocessing. Inputs are synthetic; this does not verify actual hardware qualification, live cheap-feature availability, model files, inference or measured performance.

## Indexed reference fallback behavior (LAH-260)

Focused source integration tests `python -m pytest -q tests/test_audit_reference_fallback_contract.py` passed 7/7. A real temporary CodeIndex with three Python files found callers across two modules without returning the definition as a reference. Additional cases preserve partial coverage and backend outcome metadata, reject malformed backend shapes, and expose SQLite failures as degraded errors. This is local temporary-index behavior, not a live Serena outage or evidence that an external host follows fallback instructions.

## Live code index paging and stale-source slice reconciliation (LAH-261)

Connected `local_ai_repo(action="code_index", query="model_for_role", limit=1)` returned `ModelRouter.model_for_role` at `src/local_ai_hub/router.py:95–113`, `total_matches=6295`, `has_more=true`, and `stale=true`, with `unknown_paths=["src/local_ai_hub/router.py"]` and `coverage.complete=false` (request `req_87e3395c1c3f`). Offset 1 returned a distinct candidate in `desktop/src/views/models.rs` and advanced to offset 2 (request `req_8e3e78b2f7ec`). Direct `local_ai_artifact(action="source")` for router.py lines 95–113 succeeded and returned SHA-256 `75bddde0006811a584e060b6ea675b6105edb55e8c6cb8ced0b739f7eb14e6a1`; the indexed symbol matches current source. This validates one candidate and page continuation only. The index remains marked stale/incomplete, returned candidates include weak token matches, and no global symbol-inventory completeness is established. No repository data was changed.

A live lexical `local_ai_repo(action="search", query="model_for_role", limit=1)` returned 0 rows with `coverage_complete=false` and `truncated=true` (request `req_12cf67d42030`). This does not establish symbol absence; direct source and code_index evidence are stronger for this exact symbol.

## Restricted-mode lexical route without model invocation (LAH-262)

Focused source integration test `python -m pytest -q tests/test_restricted_lossless_route.py` passed 3/3. Temporary gaming and preprocessing mode fixtures preserved lexical evidence for `/api/route` while the model generator was set to fail if invoked; the loopback HTTP route also returned the expected context and shut down cleanly. This proves the source-level cheap lexical fallback across those fixture modes. It does not establish current installed-mode behavior, live UI interaction or preprocessing worker/model activity.

## Client startup and retry transport evidence (LAH-263)

Focused source tests `python -m pytest -q tests/test_client_startup_transport_fallback.py` passed 15/15. Mocked transport covers GET retry evidence, startup retry cancellation, warming-health responses, mutating POST retry only after proven pre-send refusal, and no replay after possible send or lost response. Startup and network behavior were isolated behind mocks; no Hub process was started and no live service was contacted.

## Client startup ownership and recovery (LAH-264)

Focused source tests `python -m pytest -q tests/test_client_startup_resilience.py` passed 6/6 using temporary lock/state paths. Cases cover stale timestamps while an owner is alive, recovery after owner exit, failed metadata writes, retry cooldown, deadline exhaustion and spawn failure cleanup. No current Hub process, startup marker or service state was modified; installed startup behavior remains unverified.

## Live Hub readiness recheck (LAH-265)

Connected `local_ai_status` returned success, Hub/Ollama online, version 8.2.1, no active model, no degraded flag, GPU admission available, nominal VRAM pressure and fresh telemetry (request `req_86ed6de46cd2`). Capability entries report `available=true` with `state=grey`; this proves the live status response only, not provider/model qualification, successful inference or quality. No model was loaded or inference submitted.

## Live llama.cpp route inventory and on-disk files (LAH-266)

Read-only GET `/health` on configured `127.0.0.1:12438` returned 200/`{"status":"ok"}`. GET `/v1/models` returned five runtime records: vision `high-qwen35-nvfp4-vision`, MiniCPM `hub-minicpm5-15b`, Qwen 27B `hub-qwen38-27b`, and two OOM-specific aliases. Every record reported `status.value="unloaded"`. Extracting each runtime's exact `--model`/`--mmproj` arguments and checking only `Test-Path` found the configured GGUF and vision projector files present under `C:/AI/models/local-ai-hub/trained/preprocessing/llama.cpp/`. This proves server liveness, declared route inventory and file presence only; no weight contents/hash, Hub role binding, model load, inference or quality was tested. The separate configured Basalt STQ3 pack remains absent (LAH-254). No runtime state was changed.

## Live repository status MCP parity (LAH-267)

Connected `local_ai_repo(action="git_status")` returned success for this root on `master`, `conflict_count=0`, `status_complete=true`, `modified_count=344`, `staged_count=0`, `untracked_count=167`, `truncated=true` (request `req_d1674f1f8dd7`). Native `git status --porcelain=v1 --untracked-files=all` independently returned matching counts: 511 total rows, 344 tracked modified, 0 staged and 167 untracked. This verifies live status counts and branch for the current snapshot; returned path detail is truncated and no Git state was changed.

## Native operator UI is the only supported UI (LAH-268)

CUA read of Local AI Hub window `34872920` again returned `window is minimized`; no accessibility tree or screenshot was available, so no UI action or visual acceptance was performed. Current README states the default HTTP endpoint is `http://127.0.0.1:11435` and the operator UI is the native desktop, not an HTTP dashboard; `docs/OPERATIONS.md` repeats that the root HTTP route is not an operator dashboard. A browser-based dashboard cannot substitute for the blocked native UI walkthrough. UI behavior remains NOT VERIFIED pending a restored window.

## Live HTTP health and readiness (LAH-269)

Direct read-only GETs to the documented Hub HTTP listener `127.0.0.1:11435` returned 200 for `/health` (`hub_online=true`, version/installed_version 8.2.1) and `/ready` (`ready=true`, reason `ready`, retryable=false). The readiness response also exposed install ID `3813bd128cc147f5ba2d295fcd4bcc44` and runtime source fingerprint `e35564908eb7f35e40f2eb70dd52aa53e95ac8ef29b77d568e4d8c3ca3729524`. This confirms the live installed HTTP service and readiness response only; it does not prove model route availability, inference, UI behavior or source-checkout parity. No state was changed.

## Live `/api/models` catalog (LAH-270)

Direct read-only GET `127.0.0.1:11435/api/models` returned an OpenAI-style `{object:"list", data:[...]}` response with 16 IDs (request `e6997092740b4249bd7819da7b1ec6d5`). The catalog included `minicpm5:15b-a2.5b-q4-k-m`, `qwen3.8:27b-iq3-s` and `qwen3.5:9b-nvfp4-vision`; it did not include `basalt:qwen4-35b-a3b-stq3`. This verifies live catalog projection and these listed IDs only. It does not expose per-role binding, qualification, loaded state or inference quality; Basalt uses a separate provider route and its configured pack is absent per LAH-254. No model was loaded or state changed.

## CLI dispatch contracts (LAH-272)

Focused source tests `python -m pytest -q tests/test_hubctl_dispatch_acceptance.py` passed 27/27. They cover command parsing/dispatch for status/start/stop/restart/watch, service-status reads, execution and plan transport errors, JSON argument errors, and rejection of retired dashboard/legacy commands. Lifecycle calls, clean and generation/install paths are mocked; this does not prove service lifecycle, file cleanup, install, or real CLI-to-Hub behavior.

## Live `hubctl status` route-vs-residency interpretation (LAH-273)

Actual read-only `python tools/hubctl.py status` returned Hub 8.2.1 online, PID 24824, mode `active`, provider `ollama + llama.cpp (managed)` online with 3 online model routes, 16 installed models and an NVIDIA RTX 5070 Ti. `status --json` returned `active_model=null`, `llama_online=true`, `online_models=["minicpm5:15b-a2.5b-q4-k-m","qwen3.8:27b-iq3-s","qwen3.5:9b-nvfp4-vision"]`, `llama_mode="CUDA0"`. Immediate read-only `GET 127.0.0.1:12438/v1/models` listed five aliases, all `status.value="unloaded"`. Therefore CLI “models online” proves managed route/server availability, not resident loaded weights or inference. No model was loaded or service state changed.

## `hubctl status` online-route wording correction (LAH-274)

LAH-273 showed actual managed routes reported online while `active_model=null` and all llama.cpp `/v1/models` records were unloaded. Source inspection confirmed `online_models` comes from `LlamaCppRouter.available_models()`, which checks hardware policy, server health and served aliases, not resident weights. Updated `tools/hubctl.py` wording from `N models online` to `N model routes online` and added a regression. The regression failed before the change, then passed 1/1; complete `tests/test_hubctl_dispatch_acceptance.py` passed 28/28. Running the modified checkout CLI against the live Hub now prints `3 model routes online` while still showing installed inventory separately. No Hub process or model state changed. The installed service/other copied CLI surfaces were not updated or restarted; this is source CLI behavior only.

## Live doctor diagnostics and CLI path (LAH-275)

At 2026-12-26 10:08 UTC, read-only `GET http://127.0.0.1:11435/api/doctor` returned `success=true` and five checks, all `OK`: Ollama (16 installed models), managed llama.cpp (server online, CUDA0), NVIDIA RTX 5070 Ti, 23 active SQLite databases, and preprocessor (62 tracked projects). Running the modified checkout's `python tools/hubctl.py doctor` against the same live service rendered all five checks as `[OK]`. GPU telemetry varied between the two adjacent reads (2,080 MiB then 1,666 MiB in use), so those values are snapshots, not a stable capacity result. This verifies the live doctor endpoint and CLI presentation only; it does not prove STQ3 availability, model-role routing, resident weights, inference quality, installed CLI parity, native UI behavior, or production workload health. No service state or model state was changed.

## Live root-scoped preprocessing status (LAH-276)

On 2026-12-26, one read-only GET to `http://127.0.0.1:11435/api/preprocess/status?root=<checkout>` returned success and request ID `58f8c402daf8445c92393e6ff2d76e82`. The selected checkout appeared as one project with `status="running"` and `phase="rag"`. The response also exposed separate `phases`, `queue_summary`, and `activity_snapshot` sections. This confirms a non-empty live preprocessing status and root-scoped API response; it does not prove scheduler-wide queue totals, current stage progress/ETA, desktop rendering, or model activity. The live scheduler `/api/live` view remains outside this check because its prior timeout/degraded state cannot establish zero work. No preprocessing action or model inference was issued.

## Preprocessing API-to-desktop source crosswalk (LAH-277)

At HEAD `bcfd59b7`, source inspection confirms the desktop Projects inventory requests `/preprocessing/projects`; `records::project_state` maps the live `running` value to running, and the project view uses reported phase, only renders a numeric progress value when `phase_progress_measured=true`, and displays missing `eta_str` as `Not reported`. Existing `tests/test_desktop_preprocess_status_wire.py` exercises a temporary live HTTP Hub and real temporary preprocessing store through the desktop bridge: measured hash counts/speed/ETA, transition to waiting with unknown ETA, and redaction of private error text. The previously recorded isolated suite result was 21/21; it was not rerun. Combined with LAH-276, this verifies the wire-to-source path and current API state, but not pixels/accessibility in the installed native window, which remains minimized and NOT VERIFIED.

## Shared plan revision moved during read (LAH-278)

The live plan board returned `task_audits=in_progress` at plan file revision `db81077b7d5e7b5d1bb7a69e69dd428859b2bfdf9b9d97539f3c81f75c8400ea` (request `req_d3d8e723da17`). A bounded source read then returned file SHA `b76dbd978cd4ee1848c6db3b03d04b9121f20049bc935e128f1101f16e94d1b8`; continuation at offset 4096 explicitly failed with `source revision changed; restart pagination`. A fresh source read returned `4955c420b76a829ca5c1f5c797607a5975b6f340b5dd4c366dec3f2106195e3d`. No plan mutation was attempted against the changing snapshot. Re-read the current board/source revision before any future task edit; this is evidence of a shared-plan update during inspection, not proof of its owner or final contents.

## Audit task update after fresh revision (LAH-279)

After LAH-278, a fresh `plan_board_view` returned stable revision `4955c420b76a829ca5c1f5c797607a5975b6f340b5dd4c366dec3f2106195e3d` (`req_14eeb0365826`) at HEAD `bcfd59b7`. `plan_task_edit` then succeeded with a revision-fenced partial `task_data.next_action` update only (`req_9960f08eddc0`). A new board read (`req_990867318232`) confirmed `task_audits` remains `in_progress` at HEAD `bcfd59b7`; paged source read at the new plan revision `9c8706da3c084edfd3bc574de20c58576fd860b8149a9c466b6253a034e3bfa9` confirmed appended LAH-275–277 evidence and retained NOT_VERIFIED UI/inference/STQ3 limits. LAH-278 remains accurate for the earlier stale snapshot; the plan was edited only after refreshing its revision.

## Basalt provisioning opt-in boundary (LAH-280)

Current config inspection found `models.allow_hf_downloads=true`, while the configured STQ3 pack path still does not exist. Source references show this flag is consumed by Hugging Face embedding/reranker paths; Laya has a separate `allow_laya_downloads` gate. `provision_basalt_reference` requires its own `requested=True`, and `rg` found no production call site (definition plus unit-test calls only). Focused test `python -B -m pytest -q tests/unit/test_basalt_provision.py::test_no_optin_or_incompatible_or_offline_missing_does_not_create_target` passed 1/1: absent explicit opt-in, incompatible candidate, or disabled downloads with missing artifacts fail before network calls or target directory creation. This is source-level opt-in proof in temporary fixtures; it does not prove all providers never download under other routes or qualify STQ3 for inference. No real model provisioning or download was attempted.

## HF download opt-in coverage (LAH-281)

Focused `python -B -m pytest -q tests/test_hf_model_download_opt_in.py` passed 40/40. This fixture suite covers boolean configuration validation, default-off policy, local-cache loading, independent Laya opt-in, pinned distribution registration, size-limited streams, and total download deadlines. Its provider/network adapters are mocked or replaced with in-memory streams; no model was downloaded. Combined with LAH-280, the current `allow_hf_downloads=true` config can authorize Hugging Face model paths but does not invoke Basalt provisioning or supply the missing STQ3 pack. This remains source/fixture evidence, not live inference or installed provider qualification.

## Current plan blocker and parallel evidence reconciliation (LAH-282)

At current plan revision `fb95ab56adadc4e0dd64d19fc169cc0b090223ba36a7838d39c7d1e350499d71`, the task board had incorporated new concurrent-owner evidence: security/inventory 58/58, role/task strategy 32/32, and MoE capability/headroom/request-boundary contracts 17/17. Its blocker still incorrectly said Unity Editor was active. A revision-fenced partial edit changed only `task_audits.blocker` (`req_e4d6b9d03664`), preserving `next_action`; the fresh board (`req_dabd0250fb1b`, new revision `28e9521700d4d636e8b06306f6065c9aa7891f8c654696b9c4dae0fd3f00d022`) confirms task remains `in_progress` and blocker now records inference as NOT_VERIFIED, UI minimized, missing STQ3, scheduler status uncertainty, and the next resource/window check. The current CUA inventory had Unity Editor not running. No concurrent-owner `next_action` text was replaced.

## OpenCode plugin inventory and MCP ambiguity (LAH-283)

OpenCode CLI `v2.2.5` is installed at the LocalAIHub distribution path. `python -B tools/verify_agent_handshake.py` classifies OpenCode as `HUB_ROUTE_CONFIGURED` (plugin in user `opencode.json`), but that is explicitly configuration evidence only; it also skips live Hub and MCP probes by default. `opencode plugin list` reports `local-ai-hub.mcp` and `local-ai-hub.goal` as local plugins, and the user config has both local Hub plugin entries and `mcp.servers.local-ai-hub`. However, both `opencode mcp list` and `opencode mcp list --standalone` returned `No MCP servers configured`. A background `opencode serve --service` process was present. This does not yet prove the native plugin route is broken, because OpenCode plugin MCP and standalone MCP listings may differ; no model request or user-visible tool invocation was made. Preserve as NOT_VERIFIED pending a bounded client-side tool call.

## OpenCode managed launcher diagnostics (LAH-284)

Read-only `python -B tools/opencode_local.py --diagnostics` returned `launcher.status="blocked_pending_runtime_acceptance"`; `configured`, `connected`, `installed`, `trusted`, and `user_visible_tools` were all `NOT_VERIFIED`. Blockers explicitly include missing AppContainer/named-pipe tool round-trip, live Hub MCP invocation, context/KV capacity, model quality, outbound denial, cleanup and task receipts. No launcher was started or configuration changed. This confirms the public diagnostics path and its fail-closed output only; it does not qualify the launcher.

## OpenCode config-to-runtime follow-up (LAH-285)

Read-only follow-up on LAH-283: the resolved user profile is `%USERPROFILE%/.config/opencode/opencode.json` (neither `XDG_CONFIG_HOME` nor `OPENCODE_HOME` is set). It contains `mcp.servers.local-ai-hub` plus `plugins` entries for the Hub MCP and goal plugins. `opencode plugin list` confirms both local plugin packages; `opencode mcp list` and `opencode mcp list --standalone` still report no MCP servers. The background `opencode serve --service` process is running. Therefore profile files and plugin inventory do not prove the plugin server connected or that tools are visible. The repo's `verify_agent_handshake.py --probe-mcp` starts a bundled MCP subprocess whose `HubClient` uses `auto_start=True`; I did not run it because that can start a Hub process, outside this read-only check. No OpenCode config or service was changed. Next live acceptance needs an already-running authorized client session and bounded tool invocation, after the measurement window/resource check; the current mismatch remains unresolved rather than labeled a product defect.

## Codex and Claude generated plugin caches (LAH-286)

The live configuration report marked Codex and Claude `STALE_PLUGIN_CACHE`. Direct read-only checks show source Hub version 8.2.1 has a valid generated capability marker and all source payload bytes verify, while the Codex and Claude cache manifests also say 8.2.1 but `verified_plugin_generation` reports `capability marker or generated payload is missing or invalid`. This is a content/cache completeness failure, not a version mismatch. Refreshing those user-profile plugin caches would write outside the checkout and affect external coding-agent configuration; no refresh or host reload was performed. Runtime connection and tool invocation remain NOT_VERIFIED until an authorized refresh/reconnect path is available.

## Current readiness recheck and plan synchronization (LAH-287)

At approximately 10:34 UTC on 26 Dec, CUA inventory still showed the Local AI Hub desktop process, but `getApp({windowId:34872920})` returned `window is minimized`; no visible UI state was available. Both listed Unity Editor installations reported `isRunning=false`. Native process/resource snapshot showed one active DRD Cargo test tree, 12.4 GiB free system RAM, and RTX 5070 Ti at 1% GPU utilization / 1,474 MiB used. No inference was started before the approved 12:48 CET window. The revision-fenced task blocker update succeeded (`req_ffce169e7623`); fresh board read (`req_ec53e6389589`, revision `09ba94b09b7f14a5ace06691e8cb2cf554dbdd165d07dee610dbe8ff7c547f7b`) confirms `task_audits` remains `in_progress` and preserves the other owner's `next_action` text.

## STQ3 and installed-provider inventory recheck (LAH-288)

At 2026-12-26 10:41 UTC, the read-only `tools/audit_model_routes.py` audit reported configured role mappings, no retired model aliases in those roles, and STQ3 file presence. A focused `Path.is_file()`/size check confirmed `config.runtime.toml` points to `C:/AI/models/research/basalt-20261224/Qwen4-35B-A3B-STQ-3.000bpw-16GB.basalt` (28,511,192,485 bytes); the configured Basalt v0.11.0 executable (265,534,976 bytes), private Python executable (254,832 bytes), and identity proof JSON (5,719 bytes) also exist. This file appeared after the 10:34 UTC readiness snapshot (mtime 10:36 UTC). The audit explicitly returns `identity_verified=false` and `runtime_verified=false`; no 28.5 GB hash, model load, inference, or GPU measurement was performed, so pack identity and functional qualification remain NOT VERIFIED.

One read-only `ollama list` showed the installed catalog includes MiniCPM5 15B Q4 and several older Qwen/Gemma models, but did not list configured `qwen3.5:9b-nvfp4-vision` or `qwen3.5:4b-q4_K_M` tags. The route audit separately found size-matching preprocessing assets under two canonical/ research roots without verifying file identity. This is an Ollama catalog observation only; it does not prove those routed models unavailable from other providers or validate their route. No provider, cache, model, service, or configuration was changed.

## Native desktop UI access attempt (LAH-289)

At 2026-12-26 10:42 UTC, one scoped `local_ai_task(action="automation", task_id="task_audits")` attempt for the existing Local AI Hub window returned terminal HTTP 503 `backend_unavailable`, `retryable=false`: `automation backend could not start (PermissionError): application is not configured` (`req_491bbd125d49`). Read-only CUA inventory confirms the existing desktop process/window ID 34872920; binding it reports `window is minimized`. The available CUA API documentation exposes no restore/activate method, and launching another process was not attempted. The native window's actual rendered UI remains NOT VERIFIED; no service, window, or configuration was changed.

## Live Hub Ollama inventory projection (LAH-290)

A single read-only `GET http://127.0.0.1:11435/api/models/manage` at 2026-12-26 10:43 UTC returned HTTP 200 and `success=true` with 14 installed Ollama model records. The list includes the MiniCPM5 15B Q4 route target, but not the configured Qwen3.5 9B NVFP4 vision alias or the configured Qwen3.5 4B preprocessing tag. This endpoint confirms the Hub can retrieve the current Ollama catalog; it is not evidence that missing aliases cannot be served by another provider, and it does not prove inference or quality. No model was loaded or changed by this request.

## STQ3 verified-file receipt cross-check (LAH-291)

At 2026-12-26 10:44 UTC, the small local identity proof `state/models/basalt/identities/qwen4-stq3-v011.json` recorded `runtime_version=0.11.0`, a pack receipt timestamped 10:44:12 UTC, and the expected pack digest equal to the registered `STQ3_REFERENCE.sha256`. Calling the existing `valid_basalt_file_receipt` on the proof's pack and engine receipts returned `True` for both, which confirms current filesystem identity still matches the previously verified receipts without rereading or hashing the large artifacts. This closes the missing-pack and current-file-identity blocker for the registered artifact. It does not establish a successful managed load, live served alias, GPU placement, or inference quality. The generic `audit_model_routes.py` still reports `identity_verified=false` by design and therefore does not surface this receipt evidence; its result must not be read as proof that the receipt failed. No model or runtime was loaded or changed.

## Codex and Claude cache refresh attempts (LAH-292)

At 2026-12-26 10:54 UTC, the project-owned scoped refresh helpers were run separately for the already enabled user-scope Codex and Claude Hub plugins, using the current checkout as the local marketplace. The Codex helper ran `codex plugin add local-ai-hub@local-ai-hub --json` and returned `ok=false`, `Codex plugin refresh failed; inspect Codex CLI output`; a subsequent read-only cache verifier still returned `STALE_PLUGIN_CACHE`. The host's read-only `codex plugin list --json` completed with exit code 0 but returned a large inventory that was truncated in this transcript, so it is not used as per-plugin proof. The Claude helper ran `claude plugin update local-ai-hub@local-ai-hub --scope user`; the CLI completed, but post-update verification returned `STALE_PLUGIN_CACHE`. `claude plugin list` still reports the user plugin enabled at 8.2.1, while its registered install path has no plugin manifest, capability marker, or generated directory. The offline handshake check after both attempts still marks Codex and Claude stale. No manual cache copy, plugin uninstall, service restart, or change to other plugins/settings was made. Cache activation remains blocked on host CLI refresh behavior; reinstalling/unregistering either enabled plugin would require a separately agreed exact action.

### LAH-292 path-shape clarification

The Claude plugin manifest is correctly nested at `<cache-root>/.claude-plugin/plugin.json`; the earlier sentence saying its registered path lacked a plugin manifest was imprecise. The post-refresh cache root does contain that manifest and a `skills` directory, but lacks the required top-level `capability-generation.json` marker and `generated` payload directory. The Codex cache has its top-level `plugin.json` and `skills` directory, but also lacks the required capability marker and generated payload directory. The stale-cache result remains valid; only the manifest-path description is corrected here.

## Current work and plugin registration snapshot (LAH-293)

At 2026-12-26 10:58 UTC, HEAD remained `bcfd59b7` on `master`; the shared worktree remains heavily modified and untouched except for this ledger. A focused read-only `codex plugin list --json` query confirms `local-ai-hub@local-ai-hub` is installed and enabled at 8.2.1 from the current local marketplace path, while the independent cache verifier still reports its generated payload incomplete. Resource snapshot: one DRD Cargo/rustc tree active, 5.8 GiB free system RAM, RTX 5070 Ti at 4% utilization / 2,091 MiB used; Ollama and llama-server remain running. This is below the available-resource bar for a new large-model inference, so no STQ3 load was started before the approved 11:48 UTC window. The newer shared-plan UI observation at 10:51 UTC supersedes the earlier minimized-window observation; it is recorded there and was not repeated here.

## Provider cache refresh regression suite (LAH-294)

After the live Codex/Claude refresh attempts, ran `python -B -m pytest -q tests/test_provider_generation_cache.py`: 14 passed in 2.71 s. This verifies the isolated source behavior for cache refresh result handling and preserving unrelated settings. It does not repair or qualify the live host caches; `verify_agent_handshake.py` still reports both as stale.

## Claude plugin component inventory (LAH-295)

At 2026-12-26 11:00 UTC, read-only `claude plugin details local-ai-hub@local-ai-hub` reported enabled plugin version 8.2.1, three skills, two hooks, and one `local-ai` MCP server. This verifies the host's plugin metadata/component inventory only; it does not prove that the copied capability payload is current or that a live MCP handshake succeeds. The separate cache verifier still reports stale, and no handshake probe was run because the bundled server may auto-start the Hub.

## Live general-role resident projection (LAH-296)

At 2026-12-26 11:03 UTC, one read-only `GET /api/models/resident?role=general` returned `success=true`: the configured model is `basalt:qwen4-35b-a3b-stq3`, text-model tasks are enabled, and resident-only dispatch is supported. The projection returned `eligible=false`, `reason=resident_unavailable`, and `model=null`. Per the projection source, this is a bounded resident observation and never load permission; `resident_unavailable` may cover unavailable inventory as well as a non-resident route, so it is not interpreted as a measured zero. No model was started.

## Live vision-role capability gate (LAH-297)

At 2026-12-26 11:05 UTC, one read-only `GET /api/models/resident?role=vision` reported configured `qwen3.5:9b-nvfp4-vision`, vision tasks enabled, resident dispatch available, but `eligible=false`, `explicit_load_generation_verified=false`, `resident_model_verified=false`, and `reason=explicit_load_policy_unavailable`. A separate read-only `GET /api/config` confirmed live `llama_cpp.explicit_model_loads=false`. The current checkout emits `explicit_load_policy_disabled` for this config and contains no literal `explicit_load_policy_unavailable`; this is evidence the installed runtime's reason label differs from current source, not a basis to claim the model itself is missing. No config change or vision load was performed. Enabling explicit loads would change the active capability/load policy and was not authorized here.

## Vision capability-gate source regression (LAH-298)

Ran `python -B -m pytest -q tests/test_resident_vision_capability.py`: 5 passed in 2.67 s. The suite verifies the checkout's exact explicit-load capability gate, including disabled policy and conservative dispatch. It does not activate the live vision route; the installed runtime still has `explicit_model_loads=false` and the live role projection is ineligible.

## Resource-aware wait before MoE window (LAH-299)

At 2026-12-26 11:08 UTC, the same observed DRD Cargo test tree (PID 30092 with child 42652) remained active. Free system RAM was 4.7 GiB and RTX 5070 Ti utilization was 5% with 6,218 MiB in use. No STQ3 load was started. The scheduled 11:48 UTC window had not yet begun; recheck resources and the process tree at that time rather than infer readiness from the earlier 12.8 GiB snapshot.

## Fresh installed desktop UI observation (LAH-300)

At 2026-12-26 11:12 UTC, CUA bound to the existing Local AI Hub desktop window and captured the actual Projects page. The accessibility tree showed Hub online, the index-inventory response received, `Workspaces 1–42 of 42`, and `42/42 matching on this page`; the page also says verification time is not reported. The selected project remained DRD-OS; `.local-ai-hub` appeared as an available workspace with recorded preprocessing queued (3,704 files / 154,984 chunks). The screenshot was overlaid by a Windows Firewall prompt for `warning36.exe`, Publisher `Unknown`, asking access on public and private networks. No button was pressed and no firewall choice was made. This confirms installed 8.2.1 UI rendering and displayed inventory values, not the dirty source build, data freshness beyond the page's displayed state, or interaction through the obscured dialog.

## Live preprocessing row and desktop label cross-check (LAH-301)

At 2026-12-26 11:16 UTC, a fresh root-scoped read-only `GET /api/preprocess/status` for this checkout returned request ID `451f97cf560a43dc85fc52f77c686648`, one project, `status=waiting`, `phase=rag`, `phase_progress_measured=true`, and `eta_str=—`. The visible installed UI row for the same root showed “Recorded preprocessing · Queued,” which is consistent with the API's waiting state; the page-level verification time remained “not reported.” This cross-check confirms the status label, not a live ETA or a displayed numeric phase-progress value.

## Resource recheck while another build runs (LAH-302)

At 2026-12-26 11:18 UTC, the DRD Cargo/rustc tree remained active, a second llama-server process was present, free system RAM was 5.3 GiB, and the GPU showed 2,111 MiB used. No STQ3 load was started. This supersedes the briefly higher free-RAM snapshot at 11:16 and reinforces that available capacity is changing under concurrent work.

## Installed-service source identity (LAH-303)

The fresh shared plan board read at 2026-12-26 11:19 UTC (`req_fdbc7bf2c334`, current plan revision `edeb606fe1971d0f8968ee628c6cf27b4ca3732a6e96cbfe4670f062a6f8a0ef`) now records the live/source mismatch as proven: loopback 11436 is owned by the service, whose Python child imports the non-editable `.venv` wheel 8.2.1 from `direct_url.json`, rather than the dirty source checkout. This explains why the live vision reason `explicit_load_policy_unavailable` does not match the current checkout's strings; no source restart or deployment was performed.

## Continued resource gate (LAH-304)

At 2026-12-26 11:27 UTC, the same DRD Cargo build (PID 10452, child 6084) remained active. GPU utilization rose to 33% with 6,198 MiB in use; free RAM was 6.8 GiB. This differs materially from the 11:26 snapshot, so the proposed STQ3 load remains deferred until the scheduled window and a fresh low-load check.

## Vision artifact identity and managed-server residency (LAH-305)

At 2026-12-26 11:31 UTC, the configured vision GGUF and mmproj were both present at their `C:/AI/models/local-ai-hub/trained/preprocessing/llama.cpp/` paths. Each also appeared under the Hub state model directory, but `Path.samefile()` returned true for each pair, confirming those state paths reference the same physical files rather than duplicate weight copies. One narrowed read-only `GET http://127.0.0.1:12438/v1/models` returned HTTP 200 with five records, all explicitly `status=unloaded`; `high-qwen35-nvfp4-vision` was among them at context 8192. This distinguishes installed/registered files from current residency. No hash, move, load, or inference was performed.

## Active build progress check (LAH-306)

At 2026-12-26 11:34 UTC, DRD Cargo PID 31228 and rustc child PID 55548 remained present. The rustc process had accumulated about 300 seconds of user CPU time since its 11:28 UTC start, so the build was actively progressing rather than idle. GPU was at 1% / 2,081 MiB used and free RAM was 6.1 GiB. No model was loaded.

## Build remains active under memory pressure (LAH-307)

At 2026-12-26 11:36 UTC, the same DRD Cargo/rustc process tree was still progressing; rustc user CPU rose from about 300 s to about 363 s. Free RAM fell from 6.1 GiB to 3.4 GiB, while GPU utilization was 9% / 2,137 MiB. This makes an STQ3 load unsafe regardless of the upcoming window until a new snapshot shows sufficient free memory and competing work has ended.

## Active GPU workload before measurement window (LAH-308)

At 2026-12-26 11:38 UTC, Cargo PID 31228 and child PID 51108 remained active. GPU memory had risen to 11,033 MiB / 16,303 MiB with 0% instantaneous utilization; free RAM was 5.1 GiB. Two additional llama-server processes were present beyond the managed baseline. No model load was attempted. This demonstrates that an instantaneous 0% utilization sample does not mean the GPU is available.

## Ollama active residency before measurement (LAH-309)

At 2026-12-26 11:43 UTC, read-only `ollama ps` showed `gemma4:12b-it-q4_K_M` actively resident on 100% GPU with an automatic unload timer about 22 seconds away. The DRD Cargo/Rust build also remained active and GPU memory was 9,295 MiB used. No attempt was made to unload, compete with, or alter that workload; STQ3 inference remains deferred until the scheduled window and a fresh availability check.

## Measurement window opened but resource gate failed (LAH-310)

At 2026-12-26 11:49 UTC, the authorized measurement window had begun, but the same DRD Cargo/rustc tree remained active and system free RAM had fallen to 2.0 GiB. GPU utilization was 0% with about 2,103 MiB used and Ollama reported no resident models. The low host memory, not GPU utilization, prevents a safe STQ3 load. The build was left untouched and no inference was sent.

## Resource gate still closed inside the window (LAH-311)

At 2026-12-26 11:51 UTC, DRD Cargo PID 64580 and child 6436 remained active with a new rustc child; free RAM had fallen from 6.4 to 5.1 GiB. GPU was 5% / 2,513 MiB and `ollama ps` was empty. No STQ3 inference was launched because the host-memory gate was below its documented floor and the build remained in progress.

## New Rust workload during the measurement window (LAH-312)

At 2026-12-26 11:53 UTC, the previous Cargo tree had exited but a new DRD Cargo/rustc tree (PIDs 36636, 55056, 26884) had started. Free RAM was 8.5 GiB, GPU 2,228 MiB used / 1% utilization, and Ollama showed no resident model. The host briefly had more headroom, but active compilation remained; no inference was started.

## Competing inference inside the measurement window (LAH-313)

At 2026-12-26 11:54 UTC, the new DRD Cargo build remained active and Ollama had again loaded `gemma4:12b-it-q4_K_M` on 100% GPU (automatic unload about 23 seconds away). Total GPU memory use was 10,490 MiB; free RAM 7.3 GiB. No STQ3 load was started or model switched while another inference was resident.

## GPU pressure with no Ollama model listed (LAH-314)

At 2026-12-26 11:58 UTC, Cargo PID 36636 and child 55056 still existed; no rustc child was visible in this sample. `ollama ps` was empty, yet GPU use rose to 5,775 MiB at 20% utilization and free RAM fell to 3.8 GiB. This confirms that an empty Ollama process list alone does not establish a safe GPU/host admission window. No inference was attempted.

## Ollama model reloaded while waiting (LAH-315)

At 2026-12-26 11:59 UTC, a fresh `ollama ps` showed `gemma4:12b-it-q4_K_M` loaded again at 100% GPU for the next 16 seconds; total GPU use was 10,446 MiB. This followed an empty `ollama ps` result roughly one minute earlier. The rapid reload confirms the quiet sample was transient. No competing model was unloaded or replaced.

## Competing inference persisted during recheck (LAH-316)

At 2026-12-26 12:00 UTC, the same Cargo process tree remained active, `ollama ps` still showed `gemma4:12b-it-q4_K_M` on 100% GPU, total GPU use was 10,518 MiB, and free RAM was 4.8 GiB. This confirms sustained competing workload beyond its short unload countdown; no STQ3 attempt was made.

## Routing regression expectations and targeted fallback verification (LAH-317)

At 2026-12-26 12:03 UTC, focused source tests initially reported 55 passed and 2 failed across `test_model_fallback_scope.py`, `test_native_fallback_loopback.py`, `test_model_routing.py`, and `test_project_model_profile_routes.py`. Inspection showed both failures were stale assertions: reasoning routes now preserve the configured `reasoning` model at both fast and heavy depth, and a code route preserves the configured `fast_code` identity while still reporting detected heavy complexity. These contracts match `router.py` and `docs/MODEL_CAPABILITIES.md`; no production routing change was warranted. Updated only the two stale assertions to check both identity and complexity.

The same focused command then passed 57/57 in 3.83 seconds. Evidence is source/unit-test only. It does not prove installed 8.2.1 runtime routing, provider availability, model quality, or hardware placement.

## Measurement gate and active shared workloads (LAH-318)

At 2026-12-26 12:03 UTC, the existing DRD Cargo/rustc work and two `llama-server.exe` processes were still present. Free system RAM was 5.4 GiB; GPU memory used was 5,735 MiB (0% instantaneous utilization). No model load or inference was attempted. The sample confirms remaining headroom is shared and does not establish a safe STQ3 load window; live scheduler `/live` remains previously observed degraded/timeout and is not interpreted as zero.

## Overlapping preprocessing move reconciliation (LAH-319)

At 2026-12-26 12:07 UTC, ran the exact currently open isolated regression tests/unit/test_preprocess_lifecycle_isolated.py::test_overlapping_directory_moves_during_inventory_reconcile_latest_tree; result: 1 passed in 4.04 seconds. Two concurrent directory-move events arrived while inventory was paused; after reconciliation the latest tree was indexed, original/intermediate paths were absent, and both inventory generations completed. This closes that source/test acceptance point for this checkout. It remains an isolated synthetic test, not a live installed-service or production filesystem-watcher run.

## Model-role, unavailable-route, and generated native-fallback policy (LAH-320)

At 2026-12-26 12:07 UTC, focused role/unavailable-route/startup-fallback tests first reported 51 passed and 1 failure. The failure expected retired native_fallback_allowed=true/false and “unknown command” wording in the generated skill, while the current documented contract says: use authorized native tools directly when no Hub action exists; after an advertised action, fallback requires terminal and non-retryable evidence; do not replay uncertain operations. Updated that stale test to assert the current contract; did not alter the concurrently dirty generator source. Rerun passed 52/52 in 2.49 seconds.

This confirms source-generated policy text and route unit behavior only. It does not repair the previously observed installed Claude/Codex cache mismatch or prove runtime plugin handshake; the installed service remains a separate 8.2.1 wheel.

## Explicit benchmark model selection and identity (LAH-321)

At 2026-12-26 12:09 UTC, ran `test_benchmark_route_identity.py`, `test_benchmark_argument_contract.py`, `test_benchmark_default_identity.py`, and `test_http_benchmark_input.py`: 26 passed in 61.93 seconds. This checks source-level explicit model/route identity and benchmark request contracts with test fixtures. It does not execute a benchmark against the installed provider or prove model availability/quality; no model was loaded by this check.

## Shared plan update conflicts (LAH-322)

At 2026-12-26 12:09 UTC, `plan_board_view` read `task_audits` at revision `e9f8e3e9119befc3ed71fedbcc9e5328e4a67970b1d9cc0c7a7c5a8b0474441a`. `plan_task_edit` was rejected with terminal 409 revision conflict; a fresh board read showed concurrent blocker changes and revision `fcf552504a020effc584c253930add37124e7052148ed9c13b67ecd227a49352`. A second edit using that fresh revision was also rejected because current revision had already advanced to `659abdf1e3e868b42a041280668bd62ad6041ecdb54ec01ad8339d0e86d5d51e`. No plan mutation was applied by these calls. Stopped to preserve concurrent owner updates; this artifact contains the added evidence until the plan owner can merge it.

## Desktop preprocessing pending-hash transitions (LAH-323)

At 2026-12-26 12:13 UTC, `tests/test_desktop_pending_hash_phase.py` passed 3/3 in 2.29 seconds. Fixtures cover returning to hash phase when unhashed references remain, avoiding rehash of empty unreadable rows, and resuming file-card work only after hashing. This is isolated source evidence; the installed desktop previously showed the project queued in RAG, without numeric progress or ETA, so the hash-phase transition was not observed live.

## Desktop benchmark source and MCP protocol check (LAH-324)

At 2026-12-26 12:18 UTC, the first targeted desktop benchmark run reported 34 passed and 6 failed. Those failures came from tests invoking actions with only a diagnostics fixture, while their dispatch cases need an explicitly enabled task route. Adding the existing configured-task fixture plus detailed diagnostics reduced the result to 39 passed and 1 failed. The remaining protocol test receives terminal 400 `invalid action 'benchmark' ... choose from 15 registered actions`; direct handler tests and hardware benchmark dispatch pass, but MCP protocol availability for the full benchmark action remains unresolved in this fixture/runtime configuration. No production code was changed. Do not infer this failure as a runtime regression or an intended feature removal until the active MCP schema is independently checked.

## One terminal installed benchmark response and post-call pressure (LAH-325)

At 2026-12-26 12:19 UTC, a manual MCP protocol smoke unintentionally reached the installed Hub because its client call was not mocked. Request `req_21ea105a20a6` was accepted (`job_id=4`) and made one `minicpm5:15b-a2.5b-q4-k-m` call. It ended terminal HTTP 422 `model_output_truncated` / `local model output reached its token limit`, elapsed 4,752.2 ms, `retryable=false`, and `retry_count=0`; no retry was sent. At 12:20 UTC, read-only host sampling showed 0.5 GiB free RAM, 15,607 MiB GPU use / 2% instantaneous utilization, active Cargo/rustc and multiple llama-server processes; `ollama ps` was empty. These measurements do not identify which runner owns the GPU allocation or prove model residency. No process, service, model, or reservation was stopped or changed. Further live inference remains unsafe.

## Benchmark token-limit cause and ownership boundary (LAH-326)

Source inspection after LAH-325 found `ServiceDelegationMixin.benchmark` calls `_generate` with `max_tokens=8` for the fixed prompt `Reply exactly: OK` (`src/local_ai_hub/service_delegation.py`, `benchmark`). The live MiniCPM call failed at that limit. This is a strong, testable cause, but not proof that 8 tokens alone caused the truncation because the runner may emit reasoning before final text. `service_delegation.py` already has unrelated dirty edits by another owner; left it untouched. Next safe fix requires coordination with that owner or a disjoint owner-approved source path, then focused mocked regression and later safe runtime verification.

## MCP benchmark action gate and desktop benchmark regressions (LAH-327)

At 2026-12-26 12:25 UTC, source inspection confirmed the module-level MCP TaskAction/registered schema is built at server import; changing FEATURES in a later test fixture does not republish that schema. Direct benchmark dispatch and hardware benchmark tests separately use an enabled task-route fixture. Updated the protocol test to assert the unregistered benchmark action is refused with terminal, non-retryable error and no HTTP dispatch. Full targeted desktop benchmark result/model-comparison/MCP-dispatch files then passed 40/40 with pytest -n 0 in 5.22 seconds. This proves current source fixture behavior; installed MCP action availability remains unverified.

## Post-benchmark read-only model-registry snapshot (LAH-328)

At 2026-12-26 12:26 UTC, one read-only GET to http://127.0.0.1:12438/v1/models returned data; the first complete row shown was high-qwen35-nvfp4-vision with status=unloaded. The tool truncated the full registry payload, so no claim is made about remaining rows. Concurrent host snapshot: 14.0 GiB free RAM, GPU 4,120 MiB used / 0% utilization, Cargo/rustc active. This snapshot follows the terminal benchmark response; it does not prove which process held the benchmark model or permit another inference while the build remains active.

## Truncation error projection and asynchronous status mapping (LAH-329)

At 2026-12-26 12:27 UTC, ran tests/test_async_job_http_status_mapping.py and tests/test_mcp_budget_wire_accounting.py with xdist disabled: 44 passed in 8.06 seconds. Fixture checks preserve model-output truncation as non-retryable HTTP 422 and keep the bounded MCP error/status fields. This confirms error transport for the observed failure, not successful generation or recovery from the model's eight-token output ceiling.

## Windows IOCP delivery and preprocessing integration (LAH-330)

At 2026-12-26 12:30 UTC, `test_iocp_watcher_live_file_events` and `test_real_watcher_queues_and_reindexes_changed_source` passed 2/2 in 6.69 seconds. Both use temporary directories; the preprocessing integration disables LLM card synthesis and verifies changed source reindexing after a real filesystem event. Four additional IOCP safety cases, including simulated lost-completion invalidation/rearm and unexpected worker exit, passed 5/5 in 0.54 seconds. This closes basic OS event delivery for isolated source tests. Actual kernel overflow remains unreproduced; installed-wheel watcher acceptance remains unverified.

## Canonical plan update conflict after watcher evidence (LAH-331)

At 2026-12-26 12:30 UTC, attempted to update only the existing `task_audits.blocker` via `plan_task_edit` using board revision `795a999713ecdbb82988bca6db499021cd820bff6a980a6aa77d786ef5820812`. The action returned terminal HTTP 409; current revision had already advanced to `e019d11deb6d81f5a5becc5417c2619e2e5691bb186b2512b4d9d8de329fa30d`. No mutation applied. Preserved the evidence here; no second edit attempted.

## Desktop window observation mismatch (LAH-332)

At 2026-12-26 12:29 UTC, CUA selected the native Local AI Hub window by its reported window ID, but accessibility state was unavailable and the screenshot showed Chrome with a Windows Security prompt for `warning36.exe` (Publisher `Unknown`). No dialog button was pressed. The selected Hub window's current rendered screen was not captured; current live UI navigation is therefore unverified.

## Host-specific model route audit fixture (LAH-333)

At 2026-12-26 12:31 UTC, tests/test_audit_model_routes.py passed 6/6 in 1.14 seconds. The isolated route audit checks exact configured Basalt asset presence, primary-to-benchmark selection, configured role projection, AdamPC retired-primary suppression, preprocessing asset identity groups, and candidate inventory without changing active config. This is source/temporary-file evidence; it does not inspect the installed provider's effective config or load any model.

## Installed Hub brief status after benchmark (LAH-334)

At 2026-12-26 12:31 UTC, one `local_ai_status(detail="brief")` read returned request `req_b42291c8c802`: Hub 8.2.1 online, Ollama online, `active_model=null`, `degraded=false`, `hardware_profile=high`, `gpu_admission_state=available`, `vram_pressure=nominal`, fresh telemetry, and MCP accounting queue depth 0. Listed capabilities were available with evaluation state `grey`; this is not model-quality or actual model-load proof. No inference was requested. This newer status differs from the earlier transient host sample; no second status call or scheduler `/live` retry was made.

## Live deterministic route action (LAH-335)

At 2026-12-26 12:32 UTC, a live MCP `local_ai_task(action="route")` call with non-empty synthetic context returned `success=true`, `routed=true`, `mode=heavy_code`, `local_selector_used=false`, and one evidence range covering lines 1–3 for query “Find the request validation step.” Request `req_7dddc191e5d3`. A preceding call with query only and empty context returned `success=true`, `routed=false`, no evidence (`req_4df42d3064ae`); route needs input text to select from. This verifies the actual installed deterministic route path without inference. It does not expose a concrete selected model ID or prove model generation/routing quality.

## Installed read-only doctor endpoint (LAH-336)

At 2026-12-26 12:36 UTC, one GET to the installed loopback service `http://127.0.0.1:11435/api/doctor` returned `success=true`: Ollama online with 17 installed models; managed llama.cpp online on `CUDA0`; NVIDIA GeForce RTX 5070 Ti at 1,478 / 16,303 MiB VRAM and 40.88°C; 23 active SQLite databases; preprocessor enabled with 62 tracked projects. Source inspection confirms this GET calls diagnostics and reads provider, GPU and database state; no inference or mutation is requested. This is live installed-service evidence for doctor/provider readiness, not proof that each listed model loads, that model quality is acceptable, or that desktop UI flows render correctly.

## Installed model-list endpoint (LAH-337)

At 2026-12-26 12:36 UTC, one GET to the installed loopback `http://127.0.0.1:11435/api/models` returned 17 entries, all marked installed: 13 Ollama entries, 3 llama.cpp entries (`minicpm5:15b-a2.5b-q4-k-m`, `qwen3.8:27b-iq3-s`, `qwen3.5:9b-nvfp4-vision`), and the Basalt alias `basalt:qwen4-35b-a3b-stq3`. The list includes older `qwen2.5-coder` tags; inventory presence alone does not prove active routing or safe removal. This is live inventory evidence, not proof of load, inference, quality, or that every configured role resolves to its preferred target.

## Native desktop inventory screen (LAH-338)

At 2026-12-26 12:36 UTC, Computer Use accessibility inspection read the existing `Local AI Hub` window from installed `bin/desktop/8.2.1/local-ai-hub-desktop.exe`. The visible page was `Projects → Index inventory`, Hub Online, with 42 workspaces and 42/42 matching; the current checkout row showed root Available, `Recorded preprocessing · Queued`, 3,763 files and 152,836 chunks. Other visible rows included Missing roots and `Needs attention`; the page stated “Verification time is not reported for this page.” The project-picker overlay stated it showed the last loaded list and required Refresh Projects for current data. This proves the installed desktop rendered an accessible inventory view and live-looking index records. It does not prove freshness, refresh interaction, navigation across other sections, or preprocessing progress; the available CUA surface exposed no click method, so no UI action was sent.

## Benchmark probe truncation fix (LAH-339)

The installed benchmark probe had failed terminally with HTTP 422 `model_output_truncated` on a MiniCPM5 call. Source used `max_tokens=8` for `Reply exactly: OK`; raised that probe limit to 32. Focused source test cohort passed 12/12: benchmark MCP dispatch/HTTP paths and pre-provider review context-budget behavior. The broad two-file run had 117 passes and one stale-fixture failure (`ModelExecutionPolicy.tier_for` no longer exists); removed that obsolete monkeypatch. The first narrow rerun exposed that the protocol refusal test treated MCP telemetry accounting POST as benchmark dispatch; narrowed its assertion to forbid only `/api/benchmark`. The final narrow rerun passed 12/12 in 24.30 seconds. No post-fix live model request was sent, so the 32-token change is source-tested but its recovery of the installed MiniCPM runtime failure remains unverified.

## Direct Hub hardware-probe contract mismatch (LAH-340)

At 2026-12-26 12:52 UTC, fresh `local_ai_status` request `req_83755d73e6ee` reported Hub/Ollama online, `active_model=null`, GPU admission available, nominal VRAM pressure and fresh telemetry. One bounded `local_ai_task(action="hardware_benchmark")` probe targeted installed MiniCPM5 with prompt `Reply exactly: OK`, 32 output tokens, 4096 context tokens, one-model-call budget, zero retries and 45-second timeout. It returned terminal HTTP 409 `execution_contract_mismatch` / “An evaluation cannot change its reserved payload or provider,” `operation_not_started=true`, `retryable=false`, request `req_dff3708c13d9`, job ID 5. The same envelope reports budget usage `model_calls=1`, `physical_calls=1`, `output_tokens=32`, creating an unresolved contradiction with `operation_not_started=true`; no generated text was returned. One result lookup for known job 5 ended terminal HTTP 500 `MCP tool invocation failed`. No inference was retried. Current `execution_admission.py` has another owner's dirty hunks around qualification transport and was left untouched. Live 32-token probe outcome, generated text, and exact reason for the transport identity mismatch remain unknown; inspect and coordinate the existing ownership before any repair or another runtime attempt.

## Hardware benchmark and native admission fixtures (LAH-341)

At 2026-12-26 12:52 UTC, `python -m pytest -q -n 0 tests/test_benchmark_suite.py -k hardware_benchmark` passed 5/5 in 0.96 seconds, and `python -m pytest -q -n 0 tests/test_native_transport_admission.py` passed 19/19 in 0.93 seconds. These are isolated source fixtures for benchmark scheduling, admission failures, exact reserved native evaluation and transport rules. They do not cover the installed MCP-to-llama.cpp provider identity mismatch from LAH-340, so no live benchmark recovery is claimed.

## Live preprocessing error contradicts stale desktop inventory (LAH-342)

At 2026-12-26 12:59:04 UTC, one read-only GET to `/api/preprocess/status?root=%USERPROFILE%\.local-ai-hub` returned request `9bb8de3738064ed6bad251be0a47cf38`. The installed service reported this project `status=error`, `phase=rag`, `paused=true`, `error_class=_NonRetryablePreprocessingError`, `error_code=embedding_backend_failed`; no active or reserved project slots. It had 2,934 of 4,071 RAG file references synced, 3,777 chunked/indexed files and `content_ready=false`. This supersedes the earlier visible inventory row saying `Recorded preprocessing · Queued`: that desktop screen explicitly showed last-loaded project data and no verification time. No `preprocess_resume` or search was sent. The underlying embedding failure and selected preprocessing provider remain unresolved; current model-list inventory does not include configured `qwen3.5:4b-q4_K_M`, but this alone does not establish which provider/path the running preprocessor uses.

## Preprocessing model route inventory mismatch (LAH-343)

Read-only inspection at 2026-12-26 13:00 UTC found the configured preprocessing model `qwen3.5:4b-q4_K_M` has a canonical weight file at `C:\AI\models\local-ai-hub\preprocessing\Qwen3.5-4B-Q4_K_M.gguf`. The installed `/api/models` inventory contains no 4B entry, and the active `state/runtime/llama.cpp-b13584-cuda/hub.models.ini` aliases only MiniCPM5 15B, Qwen3.8 27B and Qwen3.5 9B vision; installed `config.runtime.toml` also lists only those three managed logicals. The weight exists, but no currently observed served alias/provider route exposes it. The live `embedding_backend_failed` at the RAG phase may be independent of this generation-model route mismatch. No model was pulled, loaded, routed or substituted; actual preprocessing model dispatch and quality remain unverified.

## Shared provider-pinning patch still unverified (LAH-344)

At 2026-12-26 13:01 UTC, current shared source inspection found `qualification_boundary` changed its default provider from `ollama` to `None`; `admit_transport` now checks exact endpoint, payload identity and budget, then pins the first actual provider for subsequent admissions. This appears aligned with LAH-340's observed configured llama.cpp provider mismatch while preserving same-provider pinning. Files are concurrent Core WIP; this audit did not edit them. No targeted test result or installed live confirmation for this shared patch was available at inspection time, so the 409 repair remains unverified.

## Refreshed desktop inventory observation and picker input boundary (LAH-345)

At 2026-12-26 13:04 UTC, a fresh accessibility observation of the existing installed desktop showed the current checkout row as `Recorded preprocessing · Needs attention`, 3,777 files and 148,932 chunks. These counts match the prior installed preprocessing snapshot (`rag_indexed_files=3777`, `rag_chunks=148932`), replacing the earlier visible stale `Queued` row. The page still says its verification time is not reported, and the project-picker overlay says it holds the last loaded project list; this proves currently displayed data coherence, not a user-triggered refresh path. Attempting to dismiss the picker via the displayed Close window control twice hit `PickerHost.exe` instead of the Hub target, even after reselecting and activating the single returned Hub window and refreshing state. No project selection or data mutation occurred; stopped after one refreshed retry. User-driven desktop navigation remains unverified.

## Corrected STQ3 pack availability (LAH-346)

At 2026-12-26 13:10 UTC, a read-only `Test-Path`/file metadata check confirmed that the exact file configured by `config.runtime.toml` exists: `C:\AI\models\research\basalt-20261224\Qwen4-35B-A3B-STQ-3.000bpw-16GB.basalt`, 28,511,192,485 bytes (26.55 GiB). This corrects the earlier LAH-048/066 statements that the configured pack was absent; those observations are stale or were wrong. No download is needed and none was performed. File presence and size do not prove digest/identity qualification, successful Basalt load, inference quality or runtime readiness; those remain separate checks.

## Read-only effective route and model-file audit (LAH-347)

At 2026-12-26 13:10 UTC, `.venv\Scripts\python.exe tools\audit_model_routes.py --config config.toml` completed in under one second. Source/configuration evidence selects MiniCPM5 for fast code, draft, background and context relevance; Basalt STQ3 for heavy code, OpenCode, general and reasoning; Qwen3.5 9B NVFP4 for vision; and Basalt as the default evaluation model. The script reported the STQ3 pack, Basalt executable, Python and identity-proof files present, but explicitly reports `identity_verified=false` and `runtime_verified=false`; it does not hash or load model files. The configured Qwen3.5 4B preprocessing role has size-matching files under both canonical and research roots; the script groups them under the same file identity, consistent with one underlying file identity rather than two independent copies. This source/config audit does not supersede installed runtime inventory: live `/api/models` still exposed no 4B alias, and preprocessing dispatch plus embedding health remain unverified. No model was loaded, downloaded or changed.

## Preprocessing source-cluster suite completed by Core owner (LAH-348)

At 2026-12-26 13:14 UTC, the existing Core-owner process completed `python -B -m pytest -n 0 -q --tb=short tests/test_preprocessing_overhaul.py tests/test_preprocessing_enrichment.py tests/test_preprocess_deterministic_cards.py tests/test_preprocessing_activity_mode.py`: **277 passed** in 106.24 seconds, exit code 0. This is serialized source-fixture evidence for those four files. The Core owner also reported a separate MoE replan/direct-I/O cohort at 23/23, but this turn did not receive its exact command/output, so it is not counted as independently confirmed here. Neither result exercises the installed service or resolves the live `.local-ai-hub` `embedding_backend_failed` state; no preprocessing resume or model inference was performed by this audit.

## Current installed llama.cpp preset omits preprocessing 4B (LAH-349)

At 2026-12-26 13:16 UTC, a read-only process snapshot found the only running `llama-server.exe` (PID 43840) using `state/runtime/llama.cpp-b13584-cuda/hub.models.ini`. Reading every section header from that exact preset showed MiniCPM5 15B, two OOM-recovery aliases, Qwen3.8 27B and Qwen3.5 9B vision; it has no Qwen3.5 4B preprocessing entry. Combined with the earlier read-only Ollama inventory that contained no 4B tag, this confirms no currently observed served alias for the configured preprocessing 4B, despite its weight file being present. It does not prove which provider the paused preprocessor last attempted or that adding an alias alone would repair `embedding_backend_failed`. No config, service, model or inference was changed.

## Current Basalt pack and engine identity receipts (LAH-350)

At 2026-12-26 13:20 UTC, invoked the source's stat-only `valid_basalt_file_receipt` on the actual STQ3 pack and configured Basalt executable using the existing `basalt-execution-proof/1` sidecar. Both receipts matched their present file identities. The sidecar's pack and engine SHA-256 values matched the registered STQ3 and Basalt v0.11.0 pins, and the proof runtime version matched v0.11.0. Then instantiated `BasaltProvider` with the exact current route and a non-starting runtime stub: `native_admission_valid()` returned true and `model_digest()` returned a digest. This exercises the real source identity gate against current real file metadata without rehashing either large artifact. It validates cached, stat-bound identity evidence; it does not demonstrate process startup, CUDA placement, physical qualification, inference quality or the scheduler's live admission. This refines LAH-347's deliberately conservative inventory-only `identity_verified=false` result. No weight was read or hashed, no model was loaded, and no service changed.

## Native fallback transport loopback regression (LAH-351)

At 2026-12-26 13:23 UTC, ran `.venv\Scripts\python.exe -B -m pytest -q -n 0 --tb=short tests/unit/test_native_fallback_loopback.py`: **2 passed** in 2.58 seconds. A refused local connection is classified as terminal and not sent; a fake loopback server that accepts one command request and disconnects leaves its outcome unknown and non-retryable. This exercises the current source `HubClient` over real loopback sockets, not an installed agent's direct native-tool fallback or MCP plugin handshake. No real command, remote host or production request was sent.

## Project and hardware profile route matrix (LAH-352)

At 2026-12-26 13:29 UTC, ran `.venv\Scripts\python.exe -B -m pytest -q -n 0 --tb=short tests/test_project_model_profile_routes.py tests/unit/test_profile_route_matrix.py`: **33 passed** in 1.40 seconds. Synthetic cases cover project profile parsing, default shared-role remapping versus preserving a custom explicit identity, and profile route selection across observed GPU/RAM capacity fixtures. This is source-level deterministic policy evidence only; it does not measure model quality or prove the workstation's live provider route. No inference or hardware mutation occurred.

## Basalt role-switch hash reuse regression (LAH-353)

At 2026-12-26 13:30 UTC, ran `.venv\Scripts\python.exe -B -m pytest -q -n 0 --tb=short tests/unit/test_basalt_switch_identity.py`: **1 passed** in 1.35 seconds. The temporary-file test alternates two Basalt roles three times while forbidding artifact reopen, metadata parsing and rehashing; it then replaces one fixture and verifies that only that role's receipt becomes invalid. This proves the source cache contract on synthetic files, not hashing cost or exact execution behavior for production weights.

## Benchmark reservation count versus actual inference attempts (LAH-354)

At 2026-12-26 13:32 UTC, read-only source tracing explained LAH-340's apparent contradiction: `ExecutionBudget.reserve()` increments `physical_calls` durably before provider handoff, so a later predispatch provider-identity rejection can report `operation_not_started=true` and a consumed reservation count of one. However, the installed `hardware_benchmark` path calls `explicit_evaluation_request()`, which invokes `runtime.request_stream()` without the `on_request_attempt` callback used by `telemetry_attempts.inference_attempt_callback`. Thus the budget field is not evidence that inference ran, and this action currently lacks its own actual-attempt signal. I asked the Core owner to fix the telemetry contract and add rejection-versus-adapter-reached regression coverage; no overlapping source was changed here. The exact live 409 remains unreplayed, and actual benchmark attempt telemetry remains unverified.

## Resident Ollama alias execution identity (LAH-355)

At 2026-12-26 13:38 UTC, ran `.venv\Scripts\python.exe -B -m pytest -q -n 0 --tb=short tests/test_ollama_execution_identity.py`: **32 passed** in 2.44 seconds. The source fixtures cover exact resident alias digest/context matching, stale digest and rebind rejection, optional `/show` digest handling, malformed context/options and backend-placement evidence. This verifies deterministic source policy, not a live Ollama `ps`/`show` response, resident alias or inference. Subsequent comparison found `ollama.py` and this test file have exactly the SHA-256 values already recorded for candidate `bcfd59b7…`; the 32/32 run was therefore redundant confirmation, not evidence of a changed candidate. No provider request was sent; do not repeat this suite unless those exact candidate files change.

## Security audit coverage and truthful completion status (LAH-356)

During the Core owner’s 2026-12-26 recheck (exact execution time was not preserved in the handoff), the current candidate passed **25/25** across `tests/unit/test_security_audit_scoped_php.py`, `tests/unit/test_security_audit_scoped_sources.py` and `tests/unit/test_security_audit_truthfulness.py`. Synthetic fixtures cover a requested-root PHP/source inventory, bounded scanning and the resulting coverage/clean projection; unsupported, unreadable, skipped or changed inputs must keep `scan_complete` false. This is owner-reported source-test evidence, not a run performed in this turn. It does not verify a real Clinic tree, patient data, installed Hub runtime or production audit. No files or services were changed for this check.

## Installed desktop project-picker filter and freshness boundary (LAH-357)

At 2026-12-26 13:44:14 UTC, inspected the already-running executable under `%USERPROFILE%/.local-ai-hub/bin/desktop/8.2.1/local-ai-hub-desktop.exe` through its native accessibility tree. The Index inventory page showed 42/42 workspace rows and explicitly said “Verification time is not reported for this page.” The registered-project picker said it was showing the last loaded list and directed users to refresh projects for current data. Typing `.local-ai-hub` into the picker produced eight matching buttons, including the main checkout and separately named artifact/worktree roots; clearing the query restored the unfiltered 42-item list. This is a real installed UI interaction and demonstrates that picker substring filtering works, while also confirming that its displayed preprocessing/index statuses are recorded and may be stale. Counts for active preprocessing rows changed between observations while the page remained open, reinforcing that this screen is not a synchronized live-state proof. I did not select a project, invoke Refresh, start or cancel work, or change configuration. No production inference or model routing was exercised.

## Core-owner MoE and generated-instruction revalidation (LAH-358)

At 2026-12-26 13:52:59 UTC, reconciled the latest Core-owner handoff with the maintained [Core integration record](../Core00-integrace.md) (original `%USERPROFILE%/.codex/visualizations/2026/12/13/01a26f76-059c-7603-8559-5d8b2a0e439d/Core00-integrace.md`). That record now labels the current recheck 2026-12-26 and gives exact test nodes for the previously malformed placement follow-up. Core reports serial source/fixture evidence of **38/38** across `tests/test_moe_request_replan.py`, `tests/test_moe_cache_headroom_platform.py`, and `tests/test_scheduler_scoped_resources.py`; **12/12** selected config/preset/capability/cache-headroom cases in `tests/test_llama_cpp_runtime.py`; and **3/3** runner-placement/unknown-placement/refit cases. It also reports both provider/operator snapshot checks exit 0 with 67 provider files and no stale copies. The repo-wide whitespace pass reported tracked `git diff --check` success plus 170 untracked files without whitespace errors; only two trailing blank lines were removed, and the staged index was reported empty. These are owner-run candidate/source checks, not reruns by this audit. They do not prove runner startup, live placement, model load, inference, installed snapshot adoption, or production behavior. Core is continuing a separate static HTTP/MCP surface audit; no result from that active work is counted here.
## Ollama-compatible metadata-to-chat loopback result (LAH-359)

At 2026-12-26 14:08:27 UTC, incorporated the Core owner’s current serial result from `tests/unit/test_show_metadata_truth.py`, `tests/unit/test_show_deadline_no_dispatch.py`, and `tests/unit/test_http_ollama_compat.py`: **59/59 passed**. The local-loopback case exercises GET `/api/tags`, GET `/api/ps`, POST `/api/show`, and POST `/api/chat` through the registered HTTP handlers and verifies terminal assistant content, selected model and token counts. The completed chat response comes from a synthetic proxy service; this is business-level source/loopback evidence, not provider dispatch, model inference, an actual DrD client session, or installed Hub adoption. The Core owner also reports the five route/loopback authorization fixtures passed 5/5, preserving loopback-only access and rejecting retired token configuration. I did not repeat these tests or send a live request.

## Reachability analyzer dynamic-module uncertainty (LAH-360)

At 2026-12-26 14:15:05 UTC, rechecked the current `master` candidate at commit `bcfd59b78063c9cdbdf6056e6a3cb92fb2907dc4`. `src/local_ai_hub/deterministic_search.py` SHA-256 is `0D324A5FC328DD7E93B184EF5020D6CE9C2CD64EE8B44A2FDE5E455E39500F5B`; `tests/unit/test_reachability_analysis.py` is `102AE646AAC7B33E87A194FA9EF70EEED2A286E202B43918BB6DC021FAD93BF0`. Both paths remain dirty on `master`; their scoped `git diff --check` passes. The UI owner reports `python -B -m pytest -q -n 0 tests/unit/test_reachability_analysis.py`: **16 passed** in 0.79 seconds after adding a regression for reassigned top-level import names. Unique top-level string/integer constants can resolve static import arguments; reassigned or computed names remain unresolved, and module returns remain `complete=false` when later dispatch is not proven. This is targeted fixture evidence only, not complete call-graph coverage or installed runtime/UI adoption. The owner’s plan refresh remains blocked by gaming mode (`terminal=false`, `retryable=true`); no further retry or native plan edit was made. This current test hash/result is recorded here but is not yet attached to the existing plan task, which remains `in_progress`.
## Live Hub inference readiness remains capacity-unknown (LAH-361)

At 2026-12-26 14:16:51 UTC, made one read-only `local_ai_status(detail="brief")` call because live inference was the next possible end-to-end check. Request `req_770bb37d0b29` returned HTTP 200: Hub v8.2.1 online, Ollama online, no active model, hardware profile `high`, GPU admission `available`, but `vram_pressure=unknown`; VRAM telemetry is unavailable/stale with `error=sample_pending` and sampling in progress. This does not establish free GPU memory or a safe model load. I sent no inference request and changed no service state. Live model routing/inference remains NOT_VERIFIED until current resource telemetry is available and a bounded request can be safely admitted.

## Installed desktop project-picker substring check (LAH-362)

At 2026-12-26 14:21 UTC, inspected the already-open picker in the installed `8.2.1` desktop executable. Typing `hub` showed 12 matching project buttons from the 42-item loaded list; clearing the filter restored all 42. The picker continued to say it was showing the last loaded list and required Refresh Projects for current data. During the interaction the Operations badge briefly showed `Check service — running`, then returned to `Hub connection checked.` after clearing; this temporal change does not establish that typing caused the check or that index statuses were refreshed. The empty filter was restored. A close-button click could not be completed because the floating `PickerHost.exe` window intercepted the target; no project was selected and no refresh or work action was invoked. This confirms installed UI filtering only, not current project/index state or backend freshness.

## Core-owner recovery, release-binding and diagnostics gates (LAH-363)

At 2026-12-26 14:27 UTC, incorporated current Core-owner source evidence from [Core integration record](../Core00-integrace.md) (original `%USERPROFILE%/.codex/visualizations/2026/12/13/01a26f76-059c-7603-8559-5d8b2a0e439d/Core00-integrace.md`). The persisted file-card recovery path is a one-time rehabilitation for known-unstarted jobs; active leases and `outcome_unknown` remain fenced. A synthetic SQLite fixture had omitted `attempts`, causing five initial failures; the fixture was corrected and `tests/test_preprocess_legacy_qualification_retry.py` plus `tests/test_preprocess_deferral.py` passed **27/27** serially in 1.45 s. Only the test fixture changed; live preprocessing and user data were not exercised.

The release workflow now binds checkout, wheel receipt, Windows setup and disposable acceptance to the same `GITHUB_SHA`; targeted CI/release contract fixtures passed **9/9**, then strengthened `test_release_workflow_contracts` passed **1/1**. This is source/fixture evidence for revision substitution protection, not hosted CI or installed release acceptance. Separately, operator-controlled detailed diagnostics tests passed **10/10**: MCP caller fields cannot enable sensitive debug projection, while ordinary result/error fields remain. This is source projection evidence, not a real MCP client session. Exact candidate hashes and command details are in the linked Core record.

## Configured context relevance model in local Ollama catalog (LAH-364)

At 2026-12-26 14:30 UTC, read-only inspection found the repository runtime overlay `config.runtime.toml` selects `minicpm5:15b-a2.5b-q4-k-m` for context relevance. One `ollama list` call showed that exact tag present locally at 9.1 GB and did not show the retired `qwen2.5-coder:3b` tag. No model was loaded or downloaded. This proves local catalog availability and retired-tag absence only; it does not prove the running Hub loaded this overlay, selected that route, or completed inference. Basalt STQ3 is a separate provider route, so the Ollama catalog does not establish its pack availability.

## Work-order continuation fence for unknown mutation results (LAH-365)

At 2026-12-26 14:32 UTC, incorporated the Core-owner result from `tests/test_work_orchestrator.py::test_bounded_work_order_continuation_rejects_unknown_outcome_without_mutation`: **1/1 passed** serially in 1.85 s. The synthetic workspace/SQLite case proves that continuation rejects an unknown mutation outcome; normal continuation also requires a known `needs_agent` handoff, released barrier, clear rollback state and no primary-review requirement. Recovery does not replay a work step without a fresh attempt fence. No source change was needed. This is a focused fixture, not proof for every worker crash, process recovery, external side effect or live work completion.

## Basalt proof and renderer digest reuse fixtures (LAH-366)

At 2026-12-26 14:32 UTC, ran `.venv\Scripts\python.exe -B -m pytest -q -n 0 --tb=short tests/unit/test_basalt_proof_digest_cache.py`: **2 passed** in 1.00 s. One synthetic provider fixture makes six resident identity checks, expects one proof hash, then detects and rejects changed proof with one additional hash and no repeat work. The renderer fixture makes six identical digest queries with two underlying hashes, then checks changed renderer input and rejects the mismatch after rehashing. Test-file SHA-256: `2EABE1E0C96A93B711811B3A79B04DF59EFEE78AC52CE4C4E2379BF7AC248E29`. This verifies cache/rejection logic in fixtures only, not a live Basalt runner, model load or production weight swap.

## HubClient ambiguous POST retry classification (LAH-367)

At 2026-12-26 14:38 UTC, incorporated Core-owner serial evidence from `tests/test_client_transport.py`: **3/3** targeted cases passed. Unclassified mutating POST is not replayed after an ambiguous response loss; async submit replay requires stable body `request_id`; missing receipt after a possible send yields `outcome_unknown` and disables retry. Current source SHA-256: `src/local_ai_hub/client.py` `F61CC4AC426E0E50730304CE49EF2BD89CC4B97955500D67DEBD0DF2F4C9DCEE`; test SHA-256: `54FE6A815C6DB6B5B883023A5B1591ADD635A20C06416E420F91562C8488297F`. Both were already dirty; no source edit was made. Synthetic transport/manager fixtures only, not live dispatch or installed HTTP/MCP behavior. The peer-owned async status-mapping slice remains separate and unverified here.

## Canonical instruction and provider-snapshot consistency (LAH-368)

At 2026-12-26 14:40 UTC, incorporated Core-owner check-only results: `python -B tools/sync_provider_docs.py --check` checked **67 files, 0 stale**; `python -B tools/sync_prompt_policies.py --check` found canonical/generated prompt-policy blocks consistent; `python -B tools/check_docs.py` found **139 maintained Markdown files, 0 errors**. No source or snapshot changed. This proves checkout consistency, not adoption by installed external agents. Exact candidate and check-tool hashes are recorded in the linked Core integration record.

## Native fallback transport over loopback (LAH-369)

The focused serial run of `tests/unit/test_native_fallback_loopback.py` passed **2/2** in 3.69 s. A reserved non-listening loopback port proves connection refusal before dispatch. A temporary HTTP server accepts one POST and drops the response, which remains `outcome_unknown` with retry disabled. The fixture closes its server and joins its worker. This checks transport classification on loopback; actual native fallback execution and installed Hub recovery remain unverified. No production service was contacted.

## Native fallback authorization projection (LAH-370)

The serial run of `tests/unit/test_native_fallback_transport.py` passed **9/9** in 15.73 s. Fixtures cover passive monitoring, proven unsent requests, ambiguous POST and MCP projection of transport evidence. The test for a separately authorized native read reads a temporary file directly. Host workflow execution and installed fallback remain unverified. No source was changed.

## Command broker fallback classification (LAH-371)

Two targeted cases in `tests/test_command_unblocked.py` passed in 1.55 s. The command broker permits independent native consideration for a well-formed unknown command, while a blocked known mutation sets `native_fallback_allowed=false`. Both calls remain policy blocked. This checks broker classification using temporary fixtures. Actual host execution and independent permission remain outside the test.

## Current public surface inventory (LAH-372)

`python -B tools/surface_inventory.py --check-source` completed successfully with **680 coverage rows** and no source drift. The earlier LAH inventory recorded 673 rows. This count includes multiple surface types and does not establish 680 executed workflows. The source check does not evaluate assertion coverage or installed behavior. Reconcile the current rows against the evidence ledger before claiming complete functional coverage.

## Current asserted-test linkage (LAH-373)

Computed `coverage_rows(_findings(collect_inventory(Path.cwd())))` in memory. Of **680** rows, **324** link an asserted behavior test and **356** have no asserted operation test linked. Unlinked rows comprise 142 HTTP POST, 50 HTTP GET, 48 client methods, 45 client targets, 44 repository MCP actions, 8 coordination actions, 8 task actions, 8 CLI operations, 2 feature gates and 1 status action. These are static linkage counts. An unlinked row may have separate evidence in this ledger, and a linked assertion may cover only one branch. No generated report was written.

## Learning candidate lifecycle fixtures (LAH-374)

`python -B -m pytest -q -n 0 --tb=short tests/test_agent_learning.py` passed **26/26** in 3.82 s. Fixtures cover approval receipt validation, promotion stages, idempotent transitions, rollback and bounded SLO windows. This exercises the learning store using temporary data. MCP dispatch, real approval and production promotion remain unverified by this run.

## Learning transport wiring (LAH-375)

`tests/test_agent_state_transport.py::test_mcp_actions_dispatch_and_compact` and `::test_http_agent_state_routes` passed **2/2** in 11.28 s. The MCP fixture verifies candidate create, advance and promote payloads reach the learning endpoint. The HTTP fixture verifies the learning store is enabled in the temporary application. The MCP dispatch uses a mock and a synthetic approval receipt. Signature verification and actual promotion through an installed client remain outside this transport check.

## Combined historical failure cohorts (LAH-376)

Serial execution of `tests/unit/test_model_lifecycle_idle_boundary.py`, `tests/unit/test_mcp_canonical_semantic_context_responses.py` and `tests/test_router.py` together passed **89/89** in 4.39 s. This adds a combined-order check to the earlier isolated passes. It does not reproduce the preceding full-suite environment or prove the full suite passes. No models were loaded and no production code changed.

## Automation broker and adapter fixtures (LAH-377)

`python -B -m pytest -n 0 -q --tb=short tests/test_automation_broker.py tests/test_automation_adapters.py` passed **65/65** in 1.21 s. These fixtures cover request validation, session policy and adapter behavior. They provide source-level evidence for the broker and adapters. Actual browser or native application automation and network isolation require separate runtime evidence.

## RAG ingestion and retrieval cohort (LAH-378)

Serial pytest on `tests/test_mcp_rag_ingest_contract.py`, `tests/test_t11_rag_ingestion_contract.py`, `tests/test_rag_structural_retrieval.py` and `tests/test_rag_search_deadlines.py` completed with **116 passed, 2 skipped** in 43.57 s. The two skipped cases require `T11_REAL_OLLAMA=1` for isolated live Ollama verification. The run exercises fixture ingestion, retrieval and deadline contracts. Live embedding/reranking quality and installed RAG dispatch remain unverified. No model was loaded.

## Live Hub capacity check (LAH-379)

One brief status request, `req_7298aebdc358`, returned Hub 8.2.1 online, Ollama online, no active model, profile `high`, GPU admission available and process accounting queue depth zero. VRAM pressure remains `unknown` with `sample_pending`, stale telemetry and sampling in progress. Capability states are `grey`. This status does not establish available memory, model quality or successful dispatch. No inference was submitted.

## Installer preflight and recovery (LAH-380)

Serial pytest on `tests/test_installer_runtime_roundtrip.py`, `tests/test_setup_preflight.py`, `tests/test_installer_recovery.py` and `tests/test_setup_state_recovery.py` completed with **96 passed, 1 skipped** in 19.83 s. Temporary layouts exercise preflight boundaries, runtime rollback and state recovery. The symlink ancestor case was skipped because symlink creation was unavailable. No installed service was updated or restarted. Actual Windows installation and rollback remain unverified.

## Live work-order inventory scope (LAH-381)

One live `operations_inventory` request with `kind=work_orders`, `limit=1`, `offset=0` returned success, zero items, `total_complete=true` for the authorized scope, and `scope.partial=true`. Request `req_26c78cb1a7f7` reports 62 registered roots, 56 authorized and 6 excluded, none unchecked. Zero applies to authorized roots only. No work order was started or modified. An earlier request without required `kind` returned terminal 400; the corrected request supplied the required argument.

## Artifact transaction, isolation and expiry (LAH-382)

Serial pytest on `tests/test_artifact_batch_transaction.py`, `tests/test_artifact_tenant_isolation.py`, `tests/test_artifact_ttl_listing.py` and `tests/unit/test_artifact_missing_http_status.py` passed **10/10** in 4.44 s. Temporary storage fixtures cover batch transactions, tenant isolation, expiry listing and missing-artifact HTTP status. Installed storage retention over time remains unverified.

## Live bounded source retrieval (LAH-383)

The live `local_ai_artifact` source action returned the requested slice of `tests/test_artifact_ttl_listing.py` from this checkout. Its SHA-256 `0597481a75b450cc0b4b8d1a9e8c163c6c85cd982323c5367287206d53ff0cff` matched a local file hash. A continuation at offset 256 with the expected hash returned the remaining requested lines. Both responses reported partial/truncated, and the continuation had no next offset for the requested range. This verifies bounded source retrieval and identity for this file only.

Source review of `src/local_ai_hub/source_slice.py` confirms the continuation behavior is intentional. `truncated` describes an individual page with a nonzero offset or remaining content. `next_offset=null` identifies the end of the selected range. A client assembling pages should follow `next_offset` and retain the file hash. The final page alone remains incomplete.

## Primary model foreground routing regression (LAH-384)

The focused model-policy cohort initially failed **3 cases** in `tests/unit/test_primary_foreground_routing.py`. `ModelRouter.classify` chose configured role identities for code, review and reasoning even when `primary` was set. Updated `src/local_ai_hub/router.py` so implicit classification selects a valid primary identity when configured. Explicit model overrides and direct role lookup remain available. Serial pytest on the four targeted model-policy files plus `tests/test_router.py` passed **65/65** in 2.78 s. This verifies source policy and synthetic generation dispatch. The installed Hub and live inference have not adopted or verified this change.

Follow-up serial pytest on `tests/test_model_fallback_scope.py`, `tests/test_generation_execution_policy.py` and `tests/unit/test_primary_foreground_routing.py` passed **190/190** in 44.36 s with the temporary router change. This result does not apply to the final candidate.

## Correction to primary routing interpretation (LAH-385)

Review of `config.py` confirmed explicit per-role selections take precedence over `primary`. The temporary LAH-384 router change would override those selections. It was reverted. The failing test had supplied explicit role values while expecting the default. Updated `tests/unit/test_primary_foreground_routing.py` to verify explicit role precedence and added five cases for primary fallback when roles are absent. Serial router tests passed **48/48** in 2.77 s. The router has no remaining diff. The earlier 190/190 run used the temporary candidate and cannot certify the restored one.

Final-candidate serial rerun of `tests/test_model_fallback_scope.py`, `tests/test_generation_execution_policy.py` and `tests/unit/test_primary_foreground_routing.py` passed **195/195** in 54.08 s. The restored router preserves configured role selection. No installed model was invoked.

Configuration integration follow-up: the selected primary/explicit-role cases in `tests/test_config_hardware.py` and the corrected `tests/unit/test_primary_foreground_routing.py` passed **16/16** in 2.56 s. These fixtures verify role precedence through configuration loading as well as direct routing.

## CLI dispatch and offline state contracts (LAH-386)

Serial pytest on `tests/test_hubctl_dispatch_acceptance.py`, `tests/test_hubctl_operational_mode.py`, `tests/test_t13_hubctl_offline_persistence.py` and `tests/test_t19_hubctl_config_isolation.py` passed **42/42** in 10.17 s. Fixtures cover CLI dispatch, operational mode, offline persistence and configuration isolation. Installed CLI parity and service lifecycle changes remain unverified.

## Shared checkout integration boundary (LAH-387)

The checkout advanced from `bcfd59b7` to `78bb53bbac110c59455f2a3d4ad01ef5b89e9ecf`. The latter includes the foreground routing test correction. Recent commits also integrate backend, desktop, configuration, missing-project and preprocessing-pause changes. Five tracked paths remain modified, with no staged or untracked paths at inspection. Earlier results retain their original scope. Compare changed source and test identities before using them as current release acceptance. The preprocessing pause and scaling tests currently have additional working edits, so their final candidate remains unsettled.

## Source inventory after integration (LAH-388)

At HEAD `78bb53bb`, `python -B tools/surface_inventory.py --check-source` returned success with **680 rows and no source drift**. The unchanged row count does not establish that the earlier 324/356 assertion-linkage split or all behavioral results remain unchanged. No source inventory output was written.

## Reviewable surface inventory (LAH-389)

Generated the current inventory using `collect_inventory`, `render_coverage` and `render_coverage_artifact` into a new ignored directory. The locally generated, untracked `build/api-coverage/verification-78bb53bb/API_COVERAGE.md` and `build/api-coverage/verification-78bb53bb/API_COVERAGE.json` contain **680 coverage rows** and **42 contract-gap entries** in JSON. Existing `build/api-coverage/API_COVERAGE.*` files were preserved. These generated files describe source contracts and linked evidence. They do not prove execution of every operation. The working tree may change after generation.

## Repository source under minimal response profile (LAH-390)

A live `local_ai_repo` source request for `router.py` lines 95–105 with
`response_profile=minimal` and 1024 response tokens returned terminal HTTP
500 `output_contract_violation`. The current checkout reproduced the failure
through an in-memory MCP client. The generic minimal projection removed source
identity and continuation fields. Updated `src/local_ai_hub/mcp_instrumentation.py`
to preserve source slices for both repository and artifact tools. Added a
regression in `tests/test_mcp_repo_source_range.py`. Serial pytest passed
**9/9**. This verifies the source candidate through the MCP boundary. The
installed Hub has not been redeployed or verified with this fix. The checkout
was explicitly selected with `PYTHONPATH=src`; the same router request then
returned success and a continuation at offset 256. Without that setting the
virtual environment imported the installed site-packages copy. Earlier runs
without an explicit source path must be treated as installed-package checks
unless their import identity was independently verified.

The earlier live work-order inventory (LAH-381) reported zero authorized
items with six roots excluded. Its result cannot establish an all-root zero.
Desktop interaction evidence remains limited to the specific observed pages
and actions recorded above. Full native UI acceptance remains open.

## Desktop catalog and operations inventory handoff (LAH-391)

Serial pytest on `tests/test_desktop_operator_catalog.py`,
`tests/test_desktop_operational_surfaces.py`, `tests/test_registered_catalog_wire.py`,
`tests/test_registered_catalog_mcp.py` and `tests/test_registered_catalog_http_mcp.py`
passed **17/17** in 26.59 s with `PYTHONPATH=src` (an earlier run without
the source path passed 17/17 in 27.36 s). These are isolated source and bridge checks.
Earlier live work-order inventory is scoped as described in LAH-381. The
installed project-picker interaction is recorded in LAH-362. Full native
interaction and an all-root inventory remain unverified. No desktop source
was changed in this slice. No build, test or inference process from this run
remains active.

## Checkout import identity and routing recheck (LAH-392)

The virtual environment resolves `local_ai_hub` to its installed
`site-packages` copy by default. Explicit `PYTHONPATH=src` selects the checkout.
With that setting the three routing/fallback files from LAH-385 passed
**195/195** in 61.55 s. This verifies the checkout candidate without inference.
Other historical pytest runs without verified import paths cannot establish
checkout behavior. Recheck only acceptance-critical slices as needed.

## Checkout RAG and fallback verification (LAH-393)

With `PYTHONPATH=src`, the four RAG files listed in LAH-378 passed
**116**, with **2 skipped** live Ollama cases, in 42.90 s. The loopback,
native fallback transport, command broker and four CLI acceptance files
passed **66/66** in 13.80 s. These checks cover isolated contracts and local
loopback transport. They do not prove installed fallback execution or live
embedding quality. No live model was invoked.

## Checkout installer fixtures (LAH-394)

With `PYTHONPATH=src`, the four installer files listed in LAH-380 passed
**96**, with **1 skipped** symlink case, in 18.50 s. This covers isolated
preflight and recovery fixtures. Windows installation, service restart and
production rollback were not performed.

## Repository state checkout and live transport (LAH-395)

A single live `local_ai_repo` request for `repo_state` on this checkout
failed at the MCP HTTP transport to 127.0.0.1:11436. No structured result,
request ID or terminal/retryable classification was returned. No identical
request or native fallback was attempted. Live outcome remains unknown.

Independently, with `PYTHONPATH=src`, the repository-state fingerprint and
HTTP repository-analysis test files passed **88/88** in 40.37 s. These
fixtures verify the checkout implementation and HTTP route behavior only.
They do not resolve the live transport failure.

## Topology and schema evidence (LAH-396)

With `PYTHONPATH=src`, the topology, import resolution, schema error and
test-matrix validation files passed **39/39**. Added an in-memory MCP topology
regression using a temporary project and the actual deterministic engine.
It checks the HTTP dispatch target and preservation of unverified architecture
and import evidence. The topology evidence file passed **4/4** after the
addition. HTTP transport was stubbed in this regression, so live backend
behavior remains unverified.

The schema-inspection file also passed **2/2** after adding an in-memory MCP
regression against a temporary SQLite database. It verifies the dispatch path,
table/index projection and unchanged database hash. The HTTP client was
stubbed; this is not live transport evidence.

## Restricted capability gate recheck (LAH-397)

The checkout gate cohort initially failed three assertions. The fixtures
assumed hardware tier alone configures reasoning and disables bounded work.
Current policy requires a configured text route for reasoning and exposes
bounded work subject to its explicit feature flag and runtime checks.
Updated the parity fixtures to supply a text route or explicitly disable
bounded work as appropriate. Added a CPU regression for both behaviors.
The eight-file source cohort passed **110/110** before the new regression;
the updated parity file passed **43/43**. No work was submitted.
The topology and SQLite MCP fixture checks also passed **8/8** across
compact and minimal profiles.

## Model hash switching on checkout (LAH-398)

With `PYTHONPATH=src`, the model hash lifecycle, Basalt switch identity,
proof digest cache and change identity tests passed **6/6**. The managed
model fixture counts hashes across alternating roles and checks replacement
with restored mtime. The Basalt fixture forbids reopening or hashing packs
during repeated identity observation and invalidates a changed pack.
These are synthetic files and source-level checks. No real weights were
hashed, loaded, switched or downloaded. Physical startup cost remains
unmeasured. On filesystems without reliable change time, the generic cache
falls back to verification rather than reusing an unverifiable identity.

## Native service status CLI (LAH-399)

Ran `tools/hubctl.py service-status --json --no-auto-start` on this
workstation. Exit 0 reported supervisor PID 55544 owned, Hub PID 67776,
`hub_ready=true`, `running=true`, `status_stale=false` and zero restarts
since its recorded start. This is the CLI's local supervisor ownership and
status-file projection, not an independent HTTP health or inference check.
No service was started or stopped.

The distinct live `hubctl.py status --json --no-auto-start` command exited 0
with parseable JSON, `running=true` and version 8.2.1. The response included
model execution, scheduler, preprocessing, feature and hardware sections.
Only envelope fields were inspected. No inference or service lifecycle action
was requested.

## Agent State schema inventory (LAH-400)

The live local CLI `agent-state storage-inventory --json --no-auto-start`
initially exited 1 with `complete=false`. Two tables,
`retrieval_candidates` and `retrieval_candidate_exports`, lacked schema
classifications. Their definitions and consumers in `retrieval_candidates.py`
were reviewed. Added conservative local-only classifications to the inventory
catalog, including mixed JSON fields. No database rows or model weights were
changed. The source fixture passed **5/5**. Running the CLI against the
current local database then exited 0 with **39 tables**, `complete=true`,
no unclassified tables and `row_values_read=false`. This covers the offline
schema snapshot only. It grants no export authority and does not establish
migration readiness or JSON field-level portability.

## Native Git change summary (LAH-401)

Ran `tools/hubctl.py changes summary --root <checkout> --change-limit 2 --json`
against the current dirty master checkout. Exit 0 returned `success=true`
and a parseable bounded response with snapshot fingerprint, clusters,
pagination and patch-coverage fields. The command took about 18 seconds.
Only the response envelope was inspected. Full patch coverage, commit
readiness and continuation are not established by this check. No staging,
commit or publication action was requested.

The separate read-only `changes verification-policy --root <checkout> --json`
command exited 1 with `No configured git_commit project policy`. This checkout
has no policy template to project. No verification commands were requested
or executed. This is an observed configuration limit, not a passing
commit-readiness check.

## Existing-index RAG recovery regression (LAH-402)

Added a fixture with an already published file and chunks. Two further
language routes return different embedding spaces on both attempts. The
focused source test passed **1/1**, comparing complete existing file and
chunk rows before and after the rejected retry. No live embedding was invoked.
This extends the earlier empty-index recovery test; live resumed-root
completion remains a separate acceptance requirement.

The complementary settled-space regression passed **1/1**. Starting from an
existing index, the retry publishes the new space with a pending migration
target, retains the old committed space, and promotes the target only after
reindexing the unchanged old file. This is a temporary SQLite and stub
embedding test, with no live model calls.

## Scheduler preparation diagnostics (LAH-404)

The checkout at `dd6abf1e` passed **48/48** tests in
`test_scheduler_cpu_execution_policy.py` and
`test_tiered_ollama_runtime.py` with `PYTHONPATH=src`. The new diagnostic
reports only an allowlisted exception type for unclassified preparation
failures. The prior live benchmark did not record that type. Its root cause
remains unknown, and the diagnostic change has not been verified on the
installed Hub. No benchmark was repeated.

Follow-up on `req_69feae8cc7f1` used read-only SQLite queries against the
existing telemetry and debug-trace databases. Telemetry contains one failed
HTTP benchmark event and an HTTP error; no matching debug trace was found.
The safe error message contains no recognized exception type or device
diagnostic. Source signature binding for scheduler preparation arguments
succeeded for both Ollama and tiered adapters. This rules out those direct
signature mismatches only. It cannot identify the original exception.

## Benchmark preparation diagnostics propagation (LAH-405)

Found that the benchmark runner discarded the scheduler's new
`preparation_failure` object, so the diagnostic would not reach callers.
The hardware benchmark and T12 case now retain bounded stage, reason,
exception type and dispatch flag. MCP projection protects that object.
Native exception messages are excluded. The benchmark timeout and desktop
MCP dispatch files passed **30/30** with `PYTHONPATH=src`, including
synthetic scheduler and MCP regressions. The installed Hub was unchanged;
the original Qwen failure is still unexplained.

The HTTP boundary was checked separately using a temporary local HTTP Hub
and the real benchmark runner with a stub scheduler. The focused test passed
**1/1**. The preparation diagnostic survived the HTTP response. No actual
model preparation or generation was performed.

## Native operations continuation (LAH-406)

The native registered-operations view previously compared the returned scope
revision only after fetching the next page. It now sends the observed revision
with continuation requests, so the backend can reject a changed scope before
returning rows. The cursor validator now matches the backend's signed 32-bit
maximum instead of the former 100,000 limit. An orphaned continuation resets
to the first page.

`cargo test --offline --manifest-path desktop/Cargo.toml -j 1 global_operations::tests`
passed **7/7**, including request revision and high-offset regressions. Seven
compiler warnings in other desktop modules remain. This is native source and
headless rendering evidence. Installed executable and interactive navigation
were not verified for this change.

Installed desktop accessibility navigation opened Work orders via the view
finder. It displayed `Inventory unavailable or scope changed` and then
`Hub offline`. One direct read of the same installed inventory endpoint
succeeded: 0 known orders, 62 registered, 56 authorized, partial scope.
The UI failure cause remains unconfirmed. The source now displays unavailable
and invalid registration counts alongside excluded and unchecked counts, so
partial scope remains explainable. Headless native tests passed 7/7 again.
No installed executable was replaced.

## Desktop inventory bridge and rendering (LAH-407)

The checkout's actual JSON desktop bridge successfully read installed Work
orders inventory. It returned 0 known orders, 62 registered, 56 authorized,
6 unavailable and a partial scope. `/ready` returned HTTP 200 at the time
of diagnosis. These observations do not establish why the installed window
reported offline earlier.

The standalone renderer check now uses the observed partial response shape
(`total=null`, `known_total=0`) and asserts the unavailable count. It passed
1/1 with cached egui. The native cargo tests passed 7/7 separately. Existing
global failure feedback already renders sanitized request details, so no
second error banner was added. Installed UI acceptance remains open.

## Hash proof across real processes (LAH-408)

Added a subprocess lifecycle regression using two small GGUF fixtures. Each
of two fresh Python processes hashes each artifact once despite alternating
between them. `tests/unit/test_model_hash_switch_lifecycle.py` passed 2/2 with
`PYTHONPATH=src`. This exercises process-local proof lifetime and file identity;
it does not measure actual production weight hashing or model loading.

## Effective route inventory on current checkout (LAH-409)

`tools/audit_model_routes.py --config config.toml` completed against the
merged configuration. The configured STQ3 pack is currently present at its
configured path (28,511,192,485 bytes); executable, Python and proof files are
also present. This supersedes the earlier missing-file observation only.
The audit explicitly reports identity and runtime verification false. It did
not read weight contents or perform inference.

The configured benchmark default is STQ3. Fast, background, draft and context
relevance select MiniCPM5; heavy, OpenCode, general and reasoning select STQ3;
vision selects Qwen 9B NVFP4. No audited role selected a retired model.
Preprocessing remains Qwen 3.5 4B Q4. Passing the runtime overlay itself as
`--config` failed validation; it is an overlay, and the successful command
uses the base configuration with its automatically merged overlay.

## Business catalog continuation (LAH-410)

The local `hubctl knowledge query` was run with `--no-auto-start` for
`business logic records page 0`, then the returned revision-bound next query
at offset 2. The second page returned two records and a next query at offset
4 with the same revision. Both commands exited 1 because the catalog marks
coverage incomplete; the second response reported `inventory_incomplete`,
`complete=false`, and 128 candidate files. This is a working continuation,
not proof of complete business semantics or full source freshness. No records
were changed and no inference was requested.

## Exact history beyond catalog limit (LAH-411)

An exact history query could omit the current record when the bounded catalog
excluded it, even though its Git history was queried. The query now checks the
specified record directly when the catalog is incomplete. Deleted or invalid
records still permit history inspection; catalog completeness remains false.
A focused omitted-record regression and the existing Git history test passed
2/2 using temporary repositories. Installed Hub behavior was not changed.

## Exact graph root beyond catalog limit (LAH-412)

Extended exact-record recovery to graph queries. A known root is loaded directly
when the bounded catalog omitted it; the graph still reports
`catalog_complete=false`, so missing incoming edges remain possible. The
parameterized history/graph regression and existing Git history test passed
3/3 with temporary repositories. No installed service was changed.

## Live desktop plan catalog bridge (LAH-413)

The checkout JSON desktop bridge successfully read the installed plan catalog
at root offset 0, then at returned root offset 19 with its registry revision.
The second response reported a further plan offset 25 and `partial=true`.
This verifies bridge-to-installed-service access for those two pages only.
Plan board access, further continuation and interactive desktop rendering were
not established by this check. No plan was modified.

The live desktop bridge continuation was extended through root offset 19,
plan offset 25, then root offsets 27 and 36. Three bounded calls succeeded with
the same registry revision; the plan continuation used the returned plan
revision. The catalog remained partial. Full traversal and UI interaction
were not tested.

## Unknown graph targets in partial catalogs (LAH-414)

Graph edges now report `unobserved_target` when the target is absent from an
incomplete catalog. Complete catalogs retain `missing_target`. The focused
knowledge graph suite passed 5/5, including both cases. This is source-level
behavior; the installed service was not changed.

The combined history and graph regression selection passed 6/6 in 7.88 s
(`tests/test_repo_knowledge.py`, `tests/test_declared_knowledge_graph.py`,
serial pytest). This checks the exact-root and incomplete-target changes
together with existing traversal and Git history cases.

The full focused catalog and declared-graph test files completed serially:
**75/75 passed in 130.12 s**. This includes the history, exact-root,
partial-target and existing graph cases. Temporary repositories and fixtures
were used; no installed-service acceptance is implied.

## Retired benchmark admission (LAH-415)

With host identity set to AdamPC in the test process, the focused benchmark
retirement, HTTP rejection and scheduler scenario selection passed 34/34
(1 deselected). Tests cover explicit names, aliases, configured role selection
and no backend dispatch on rejection. No live retired-model request was sent.
This is source and isolated HTTP evidence.

## Deterministic test scaffolds through MCP (LAH-416)

Exposed `template_only=true` for repository test generation. CPU-only and
restricted modes can use the deterministic scaffold without a model; normal
model-backed generation remains capability-gated. HTTP and MCP operational
mode classification distinguish the two paths. The actual in-memory MCP
protocol test exercises the HTTP gate and scaffold generator, with no model
backend. Scaffold output explicitly requires review and remains incomplete.

The scaffold and HTTP feature-gate tests passed 45/45. The operation-contract
suite passed 117/117. This is checkout/protocol-fixture evidence; installed
MCP and live restricted-mode acceptance remain unverified.

## Isolated HTTP scaffold in restricted modes (LAH-417)

`tests/test_http_template_scaffold.py` runs a real loopback HTTP server with
an isolated state directory and inert provider. In gaming mode the deterministic
scaffold returns 200 with review required; model-backed generation returns 423.
Maintenance rejects the scaffold with 423. Focused pytest: 1/1 passed. This
proves isolated HTTP routing and mode enforcement, not installed desktop or
production behavior. No model was loaded or downloaded.

## Worker process crash and lease recovery (LAH-418)

`tests/test_async_job_process_crash.py` starts a separate Python process that
exits abruptly inside the executor after the running state is persisted.
A new manager preserves the unexpired lease. After the test advances the
persisted lease boundary, a caller-supplied request ID permits the existing
batch replay policy; without it the outcome becomes unknown and is not
dispatched. A third case runs a live worker in a separate process and checks
that a second manager does not steal its lease; the worker then completes.
An additional case exits the process immediately after completion and checks
that the stored result and real SQLite artifact are returned without
redispatch. Focused serial pytest
passed 4/4. Lease expiry in the crash cases is simulated
by a database update. This checks local SQLite process recovery, with a stub
executor; external side-effect idempotency and actual provider recovery remain
unverified.

## Installed desktop navigation attempt (LAH-419)

Computer Use located the running Local AI Hub 8.2.1 window and read its
accessibility tree. Overview reported Hub online and offered Work, Knowledge,
Models and Diagnostics navigation. Clicking Work failed with
`point ... is over PickerHost.exe ... not target window`. After window
reselection and activation, a fresh click failed with
`call get_window_state before using this window`. No successful navigation
was established. This tool/window interaction remains unverified; no service
was restarted or installed. The running executable is the installed 8.2.1
build, so this cannot verify uninstalled source changes.

## Repository GET scope and current surface inventory (LAH-420)

A real loopback HTTP fixture with a temporary Git repository checked
`/api/repo/state`, `/api/repo/topology` and `/api/project/config`. Each
returned 400 for missing root, 403 for an outside root or conflicting roots,
and 200 for the authorized root. `tests/test_http_repository_read_scope.py`
passed 1/1. This is isolated HTTP evidence, with no installed service changes.

The current source inventory was computed in memory: 680 rows, 355 without
an asserted test linked by the static scanner. These counts describe linkage,
not execution coverage. The new HTTP test uses a helper and a path loop, so
its evidence is recorded here independently of scanner linkage. No generated
inventory files were written.

## Operational log HTTP lifecycle (LAH-421)

`tests/test_http_operational_logs_live.py` passed 1/1 against a real loopback
HTTP server and temporary logs. Disabled diagnostics returned 409. With the
isolated trace store enabled, the catalog and tail returned 200, pagination
excluded a later append, a replaced log rejected the old cursor with 409, and
a traversal selector returned 400. This does not verify installed log UI or
production log retention.

## Read-only database URI with special characters (LAH-422)

Real loopback HTTP reproduced a failure opening a valid state directory
containing `#` and `%`. The SQLite URI was constructed without escaping the
path. `http_api_request.py` now uses `Path.as_uri()` before adding `mode=ro`.
The HTTP regression verifies SELECT, rejected writes and multi-statements,
rejected unknown database names, and unchanged stored data. Together with
`tests/test_db_query_bounds_t18.py`, serial pytest passed 4/4. The installed
service has not been changed.

## Commit journal SQLite URI and update migration (LAH-423)

Found three unescaped read-only SQLite URIs in `change_commit_journal.py`.
With `#` and `%` in the state directory, verification could inspect the wrong
file and incorrectly accept an old schema. All three connections now use
resolved file URIs. The regression creates a real journal, reopens it,
removes the attempt column to simulate the old schema, verifies rejection,
migrates it and verifies the current schema. It also checks that no stray
file was created beside the state directory. Focused commit-journal tests
passed 4/4. No installed journal was opened or migrated.

## Relative state directories in diagnostics (LAH-424)

Reopening `DebugTraceStore` with a relative state directory failed because
`Path.as_uri()` requires an absolute path. Telemetry used the same pattern.
Both stores now resolve their database path at construction. A temporary
relative directory containing `#` and `%` was opened twice for both stores.
The focused regression plus debug-trace and cache-telemetry tests passed 80/80.

A live MCP artifact source request failed at transport send to
`127.0.0.1:11436/mcp`. No response or terminal action status was returned;
the request was not repeated or treated as a successful installed-MCP check.

The relative-path regression now also starts and closes a complete isolated
`LocalAIApp` twice with a relative state directory containing `#` and `%`.
Both tests passed. The fixture disables prewarming and optional installation
and points the model backend at an inert loopback address. This is checkout
startup/restart evidence, not an installed-service restart.

## Live compression preparation and RAM diagnostics (LAH-425)

A single bounded live `compress` request (`req_da6223186640`, no cloud fallback,
one model call, no retries or model switches) returned 500
`model_preparation_failed`, `native_plan_ram_budget_exceeded`, with
`outcome_unknown=true`. It was not repeated. The preceding 64-token request
was rejected before start because compression requires at least 128.
At a later OS sample, available physical RAM was 7.3 GiB of 31.66 GiB.
The original response did not distinguish the configured RAM cap from the
system reserve; the exact cause remains unknown.

The checkout now reports separate safe reasons for cap exceeded and reserve
low without relaxing either guard. The focused Basalt suite passed 42/42.
No model was downloaded or reloaded for the regression. The installed Hub has
not been updated with these diagnostic changes.

The scheduler integration now also checks both new RAM reasons survive to the
public preparation failure. The focused run exposed two stale expectations for
the existing sanitized `exception_type` field; these were corrected. The
selection passed 7/7. `generation_dispatched=false` does not prove that model
preparation or prior eviction had no side effects. The unknown resource state
and non-retryable response remain intentional until reconciliation.

## Native read fallback boundary over loopback (LAH-426)

Extended the real socket refusal test to `HubClient.get`. A refused read
returns `request_not_sent=true`, `terminal=true`, `retryable=false` without
an unknown outcome. The existing accepted-then-disconnected POST still
returns unknown and non-retryable. Loopback suite passed 3/3. This verifies
client evidence for a separately authorized native read, not host-agent
execution of that fallback.

## Installed operational log endpoints (LAH-427)

Two bounded read-only requests to the configured loopback Hub returned 200:
`/api/logs/sources` reported 8 sources; `/api/logs/tail?source=hub&lines=1`
reported one line, `has_more=true` and a continuation cursor. Log contents and
cursor were not recorded. Installed pagination continuation and UI navigation
remain unverified. The isolated cursor lifecycle is covered in LAH-421.

Installed log continuation (LAH-428): a bounded two-line page and its
returned cursor each returned HTTP 200. Both pages contained two lines;
the continuation matched the cursor and retained the same snapshot end.
No log text or cursor was recorded. This verifies the installed HTTP
pagination path, with interactive UI still unverified.

Installed project configuration read (LAH-429): one bounded GET for the
current checkout returned 200, success, a present configuration revision and
settings object. No settings values were recorded or changed. This does not
establish installed rejection of other roots; LAH-420 covers isolated HTTP.

Installed repository state (LAH-430): one bounded GET for the checkout
returned HTTP 200, `kind=git`, `degraded=false`, `stale=false`, with nonempty
fingerprint and HEAD fields. Values and changed paths were not recorded;
exact equality with a separately observed Git snapshot was not established.

Live MCP Git status (LAH-431): `local_ai_repo/git_status` returned success,
master, 1 modified path, 0 staged, 0 untracked and 0 conflicts
(`req_0a604744db1c`). Native Git immediately afterward reported the same
branch and modified path, with no staged paths. This is a point-in-time
comparison; concurrent changes can invalidate it.

Live MCP Git diff (LAH-432): `git_diff` scoped to the verification document
returned success with `truncated=true` (`req_bdf0ae81af53`). The response
proves the route returned a bounded result, not that the full patch was read.

## Git diff identity across HTTP and MCP (LAH-433)

A temporary Git repository with a 100-line change exposed loss of the full
stream digest and completeness flags in normal response projections. The
source fixes retain these fields through HTTP and MCP compaction. The isolated
HTTP/MCP regression passed 1/1, including comparison against SHA-256 of the
actual Git stdout and matching text/structured MCP digests. The focused
repository-stream and registered-MCP delta regressions also passed 2/2.
The returned diff remains truncated; statistics are explicitly incomplete and
path inventory complete for this fixture. Installed Hub was not redeployed.

## Continuing acceptance scope and handoff (2026-12-27)

The native goal remains active. Its objective cannot be edited by the exposed
native goal API, which only changes status. Preserve the existing unified plan
`plan_e2840d6c5f47` and its open acceptance work. The plan board was previously
blocked in gaming mode; no direct plan-storage edits were made.

Prioritize real native UI interaction, model routing and unavailable-Hub fallback,
process-local model hash lifetime, and the remaining unverified operations.
Distinguish source, isolated HTTP/MCP, native renderer, installed UI and production
proof. Reuse existing evidence. Keep fine-tuned embeddings, reranker and
preprocessing unchanged. No automatic deployment, model substitution or service
restart. Serialize heavy checks and preserve other owners' work.

UI/catalog/operations_inventory handoff has terminal isolated result 17/17
(LAH-391), with installed work-order inventory scoped to 56 of 62 roots
(LAH-381), and desktop bridge/renderer evidence in LAH-407. No complete native
interaction or all-root inventory was established. No desktop source was changed
by that slice and no test process from it remains active. Later desktop edits
belong to the desktop owner. The prior source inventory is not runtime coverage.

## Basalt inventory proof invalidation (LAH-434)

The resident inventory previously trusted the worker-bound receipt digest even
when the underlying weights or encoder sources had changed. It now uses the
same stat-bound identity observation as execution identity before advertising
`identity_verified`. No model file is rehashed on this path. Two isolated
regressions replace weights and Qwen4 renderer sources independently and verify
that the inventory withdraws the digest. The focused provider, identity,
switching and MiniCPM tests passed 51/51. No live model or installation changed.
The same stat-bound proof validation now also runs before native admission.
A changed Qwen4 encoder bundle invalidates the prelaunch proof as well as the
resident inventory identity. The 51-test cohort above passed after this change.

## Basalt admission before eviction (LAH-435)

Configured Basalt receipts now invalidate admission for every pinned route
when weights, engine or renderer change. Unpinned ordinary routes retain their
existing behavior. The mixed-provider preparation path checks identity before
unloading another resident model. Regression fixtures verify changed weights and
renderer prevent dispatch, and invalid admission leaves the other resident
untouched. Focused serial tests passed 67/67. No production model was loaded or
unloaded; no service was restarted.

## Installed asset receipt inspection (LAH-436)

Added the opt-in `tools/audit_model_routes.py --verify-receipts` check. On the
current merged configuration, STQ3 pack, executable, Python and receipt were
present. The existing receipt matched current file identities, including the
Qwen4 renderer, and its stored digests and runtime version matched the pinned
reference. This is a stat-bound receipt check. It did not hash the weights,
start a runtime, establish physical placement or run inference. The report
keeps `identity_verified=false` and `runtime_verified=false` for those reasons.
The focused audit tests passed 7/7, including mismatched and oversized receipts.

## Resident role observation (LAH-437)

One installed read-only `GET /api/models/resident?role=general` returned
success with configured STQ3, `eligible=false`, `reason=resident_unavailable`
and no resident model projection. Request `5d8011bd819447d7b3b6fc043e1768e0`.
The installed response cannot distinguish an empty inventory from an incomplete
one. The checkout now reports `resident_not_loaded` for a complete empty
inventory and `resident_inventory_incomplete` for an incomplete or malformed
inventory. Focused HTTP projection and blocker tests passed 27/27. No model
was started and the installed service was not changed.
Installed vision role observation (LAH-438): one read-only
`GET /api/models/resident?role=vision` returned success, configured
`qwen3.5:9b-nvfp4-vision`, `eligible=false`, `reason=explicit_load_policy_disabled`,
and both explicit-load generation and resident-model verification false.
Request `70632959f14a4c6cb0ca104955c05a8f`. This identifies the installed policy
limit. It does not establish model absence or vision quality. No load or
configuration change was requested.

## Vision desktop and resident contract (LAH-439)

Serial checkout tests of `test_http_vision_routes.py`,
`test_resident_vision_contract.py` and `test_resident_vision_capability.py`
passed 44/44. The native bridge uploaded synthetic PNG and WebP to a temporary
HTTP service with a capture stub. Resident-only cases cover no-load/no-preemption
and rejection of unsupported scope. These checks do not prove actual model
inference, installed desktop interaction or image quality. The installed vision
role remains ineligible for resident-only dispatch under its current policy.
Ordinary vision is a separate route; no live image request was repeated.

## Native fallback receipt integrity (LAH-440)

The client previously inferred terminal/non-retryable authorization from an
HTTP status or a single flag. It now withholds `terminal=true` when a verified
error lacks the explicit pair. Unknown transport outcomes retain their prior
classification and still forbid fallback. Four real loopback POST cases cover
missing, partial and explicit receipts without replay. The full focused client
receipt, transport and fallback cohort passed 125/125. No native command or
installed Hub operation was executed.

## Installed desktop overview and Windows prompt (LAH-441)

Computer Use located the running installed 8.2.1 desktop and read its
accessibility tree. Overview displayed Hub online, no current work reported,
0 active requests, 0 running/queued jobs, no main model loaded, and no current
session telemetry samples. It also displayed 630 requests with unknown outcome.
These are displayed values, not independently verified live counts.
A Projects navigation click was intercepted by PickerHost.exe. After refreshing
and activating the Hub, the screenshot showed a Windows Security firewall
permission prompt for `auto91.exe`, publisher unknown. No security choice or
navigation retry was made. Full navigation remains unverified until the operator
handles the prompt. No firewall settings were changed.

## Installed unknown-outcome count reconciliation (LAH-442)

One read-only installed `/api/telemetry/endpoint-stats` response returned
534 of 534 rows in `stored_since_reset` scope. Summed `unknown_calls` = 630,
matching the Overview observed in LAH-441. Largest contributors were
`local_ai_repo:review_diff` 256, `local_ai_repo:search` 68 and
`local_ai_task:review` 58. These are stored traffic counts, including historical
manual reads. They do not identify individual request causes or current failures.
No reset, retry or model dispatch was performed. Current source computes unknown
calls separately from known successes and failures; the installed aggregate
cannot establish whether each historical request completed later.

## MCP deterministic diff review through HTTP (LAH-443)

A real isolated MCP request with a supplied unified diff and `task="ast"`
passed through the HTTP handler and returned the expected file and 1/1 line
counts. `tests/test_mcp_review_diff_http_real.py` passed 1/1. No model was
started. The public MCP mode enum does not expose `ast`; the task text selects
the deterministic path. This does not verify model-based review or deployment.

## Explicit AST review mode contract (LAH-444)

The MCP action rejected `mode="ast"` before dispatch although the review
service and delivery policy support it. The repository action schema now
accepts it for `review_diff` and rejects it for other actions. The real
MCP-to-isolated-HTTP test passed both `task="ast"` and `mode="ast"` (2/2);
a separate validation regression passed 1/1. No inference was dispatched.

## Untracked review source identity across projections (LAH-445)

A temporary Git repository exposed loss of `review_source_sha256` between
HTTP and MCP output for an explicitly reviewed untracked file. The diagnostic
filter classified this protocol identity as internal. The source now preserves
the digest through HTTP/MCP projections and wire budgeting. The isolated test
checks the actual file SHA-256, tracked path isolation, and raw HTTP, direct
adapter and MCP results. Diagnostic, review scope and MCP HTTP cohorts passed
69/69. No installed service or model was changed.

## Asynchronous review delivery through MCP and HTTP (LAH-446)

An isolated MCP review request submitted a durable job through real HTTP.
The client waited and fetched its result through the HTTP job API. The
controlled review stub ran once with the supplied diff and instructions.
The focused regression passed 1/1. This verifies transport and job delivery,
with synthetic output. Model quality and installed execution remain untested.

## Cancellation during review preparation (LAH-447)

Review cancellation now also checks the durable async job cancellation context.
Previously the service only checked an explicitly supplied event, which the async
review runner does not supply. An isolated HTTP job was cancelled while diff
collection was blocked. After release it reached `cancelled` without invoking
the model delegate. The review scope, output budget and MCP/HTTP cohorts passed
47/47. No installed job or inference was interrupted.

## Cancellation reaches active review delegation (LAH-448)

Review now links explicit, request and durable job cancellation before
preparation and passes the linked event into the delegate. An isolated HTTP
job cancelled an active synthetic delegate, which observed the event. The
review scope, output-budget and MCP/HTTP cohorts passed 48/48. Actual model
process termination was not tested.

## Installed native project navigation (LAH-449)

Computer Use activated installed desktop 8.2.1. Overview showed Hub online.
Clicking Projects rendered 62 loaded projects, 26 metadata-only, 9 indexing
and 6 needing attention. Project settings opened its choose-project state;
the registered-project picker opened and displayed the checkout. Selecting it
failed twice, including after re-observation, with `element ... is not available
in cached app state for local-ai-hub-desktop.exe`. No project was selected or
settings changed. Project-specific settings remain unverified. These displayed
counts are a UI snapshot, not an independent indexing-completion measurement.

## Native navigation and route inspection (LAH-450)

Correction to LAH-449: a fresh screenshot-coordinate click selected the
checkout successfully after accessibility-index clicks failed. Project
settings rendered its configuration and disabled Save with no changes.
Native Work → Endpoint analytics displayed 469 loaded rows. Models → Routing
showed Basalt STQ3 for General and MiniCPM for context relevance. Installed
models displayed the STQ3 catalog entry (26.55 GiB, basalt-cuda); Loaded models
reported no models in memory. Catalog display does not prove weight identity
or successful inference. Knowledge → Repository knowledge rendered, but text
entry did not appear after refocus and one retry. The header changed to Hub
offline during this interaction. Search execution remains unverified. No
settings were saved and no service or model was started.

## Native health and capability display (LAH-451)

The native Observability view displayed Hub unavailable and unavailable
request/job counts. Hub capabilities subsequently rendered 13 available to
attempt and 19 unknown qualification tasks. A single read-only
`/api/status?light=1` returned success and `hub_online=true`, request
`9780ea22b459481a940773fdc710ab3f`. The desktop header later returned online.
These observations occurred at different times and do not establish the
cause of the transient offline indication. No restart was performed.

Knowledge search remained disabled after native typing and paste attempts.
The accessibility value operation returned `call get_window_state before using
this window`. The later screenshot showed Projects instead of Knowledge, so
input targeting was no longer reliable. Search execution is unverified.

## Repository knowledge query through MCP and HTTP (LAH-452)

A temporary Git project with a published business rule returned the expected
record through the real MCP and HTTP query path. A second project did not
return that record. `tests/test_mcp_knowledge_http_real.py` passed 1/1.
This verifies backend query and project isolation for the fixture. Native
text entry and the installed search submission remain unverified (LAH-451).

## Knowledge scope denial through MCP and HTTP (LAH-453)

The same isolated fixture now also queries a root outside the server's allowed
scope. The real MCP-to-HTTP response reports failure and contains no records.
The focused test passed 1/1 in 16.39 s with the checkout on `PYTHONPATH`.
This verifies the fixture's scope denial, not installed desktop authorization.

## HTTP error fallback evidence (LAH-454)

The client previously derived a terminal failure from HTTP status even when the
error body was empty or claimed success. This could incorrectly authorize native
fallback. It now requires a verified failure and explicit terminal/nonretryable
fields before preserving that fallback signal. The focused transport suite
passed 66/66, including malformed and valid error envelopes. This is isolated
client evidence. No installed agent fallback was exercised.

## Unknown outcomes cannot authorize fallback (LAH-455)

Replay-safe HTTP failures with `outcome_unknown=true` now suppress the terminal
fallback signal even when the response claims terminal status. The transport
suite returned 65/66 under load: the 50 ms autostart fixture did not launch its
mock child. That fixture and the new fallback regression passed on a focused
rerun (2/2). No real service was started. The timing-sensitive suite result
remains recorded as a failure.

The mock autostart fixture now allows 500 ms for launch under load instead of
50 ms. The full transport file subsequently passed 66/66 in 4.68 s.

## Mock generation repository confinement (LAH-456)

An isolated regression reproduced mock generation reading a file through
`nested/../../outside.py`. The generator now rejects absolute paths, parent
components and resolved paths outside the repository. A loopback MCP/HTTP test
verified an allowed file and rejected traversal. The focused cohort passed
12 tests with one external-symlink test skipped because this host could not
create a symlink. Resolved-path checking is implemented, but symlink behavior
was not exercised here. No user files or installed service were accessed.

## Rename repository confinement (LAH-457)

The same path validation now protects explicit rename targets and filters
repository inventory entries resolving outside the root. Synthetic tests verify
that traversal and absolute targets leave the outside file unchanged. The
focused rename/mock cohort passed 16 tests, with one symlink case skipped on
this host. This does not establish protection against concurrent filesystem
replacement or installed-service adoption.

## Rename write failure recovery (LAH-458)

Rename now compiles proposed Python text before writing, without creating
bytecode. A write failure attempts to restore original bytes and reports any
failed restorations. Synthetic tests cover invalid syntax and a failed write
with CRLF originals. The focused cohort passed 16 tests with one symlink case
skipped. This is not a crash-safe transaction or proof of recovery after
process termination.

## Rename MCP mutation contract (LAH-459)

An isolated MCP → HTTP test applied a rename in a temporary project and
rejected an outside target without modifying it. The action had incorrectly
advertised read-only and retry-safe behavior despite its apply option. Its
contract now conservatively declares repository mutation and forbids retry.
The contract and focused scope suites passed 125 tests, with one symlink case
skipped. Installed MCP behavior remains unverified.

The real MCP/HTTP fixture also verified that a 256-token response budget
rejects the mutation before writing. The focused integration test passed 1/1
after adding this assertion.

## Source analysis scope and supplied diffs (LAH-460)

Mutation candidates and type stubs now reject paths outside the repository.
Mutation analysis also accepts a supplied unified diff without reading a file;
it reports only displayed Python additions and marks coverage incomplete.
Malformed diffs and targets absent from the diff are rejected. Comparison
inversions now use the corresponding opposite operator. MCP → HTTP fixtures
verified valid and denied paths plus diff-only input. The focused scope and
HTTP route suites passed 418 tests, with one symlink case skipped. This is
isolated evidence, with no installed-service change.

## Rename concurrent edits (LAH-461)

Rename now checks original bytes before writing and preserves line endings.
Rollback refuses to overwrite a file changed after the rename and reports an
unknown outcome requiring reconciliation. Invalid UTF-8 is rejected without
writing. Synthetic concurrent-edit and write-failure tests passed. The focused
scope suite passed 11 tests with one symlink case skipped. The comparison and
write are not atomic against another process.

## Profile digest repository scope (LAH-462)

The HTTP profile digest now confines the requested profile to the authorized
repository root. Previously the root was checked but the profile path was read
independently. A loopback MCP/HTTP fixture accepted an in-root trace and denied
an outside trace. Focused profile and integration checks passed 6/6. Internal
direct profile parsing remains separate from HTTP authorization.

## Repository-wide invariant scan confinement (LAH-463)

Repository-wide invariant scans now exclude paths resolving outside the root,
including directory junction targets, and report incomplete coverage. A test
simulated an external resolved path without requiring symlink privileges.
Focused invariant and MCP/HTTP checks passed 10/10. Real Windows junction
behavior remains unverified on this host.

## Native Knowledge search and route metrics (LAH-464)

Installed desktop Knowledge accepted `repository_file` and `HubClient` through
the native text field and completed both searches. The technical result for
the latter was `success=true`, `complete=false`, `degraded=true`,
`direct_match_count=0`, with `inventory_limit` for process and business rule
(`req_5651ac308bd0`). This proves submission and result display only. It does
not establish absence of declarations or positive retrieval. Ranked search
uses curated declarations and a 128-record catalog, not a source symbol
index. Exact record and paged business inventory have separate paths.

Native Models → Execution routes accepted Last 30 days and a text filter.
The view reported no aggregate available, with freshness unestablished.
Filtering showed no matching records and could be cleared. No inference,
settings change or installation was performed. Positive live aggregate data
remains unverified.

The earlier UI/catalog/operations_inventory slice has terminal isolated result
17/17 and no remaining test process, as recorded above (LAH-391). Its installed
inventory covered 56 of 62 registered roots. That slice changed no desktop
source. Subsequent desktop work belongs to its current owner.

## Bounded graph target resolution (LAH-465)

An incomplete catalog could contain a graph root but omit its declared outgoing
dependency. Graph queries now read those target records directly within the
requested node budget. The graph still reports incomplete catalog coverage;
incoming edges outside the catalog remain unknown. A synthetic repository test
verified the omitted target and matching revision, plus the one-node limit.
The focused graph checks passed 7/7. This is source and isolated repository
evidence. Installed graph retrieval was not retested.

The same omitted-target case now passed through the real MCP handler and
loopback HTTP server in a temporary Git repository (1/1, 22.15 s). The response
contained both nodes and the matching revision while retaining
`catalog_complete=false`. No installed service was changed.

## Unknown outcomes cannot authorize fallback (LAH-466)

Transport failures and invalid responses previously returned `terminal=true`
with `outcome_unknown=true`. A caller checking the terminal/nonretryable pair
could mistake this for permission to repeat work. Client projections now keep
unknown outcomes nonterminal and nonretryable, including interrupted async
submission and cancellation after possible dispatch. A deadline after possible
dispatch no longer advertises retry. Refused connections still expose the
separate request-not-sent evidence. The client transport and real loopback
fallback checks passed 73/73. Installed agent fallback remains unverified.

## Explicit cancellation prevents fallback (LAH-467)

Cancelled client requests now remain nonterminal for fallback authorization,
even when the request was provably never sent. This preserves the cancellation
decision instead of allowing an alternate execution. A pre-cancelled GET and
POST sent no request; possible-dispatch cancellation retained unknown outcome.
The focused transport and loopback suite passed 74/74. No installed agent was
changed or exercised.

## Current STQ3 artifact presence and receipt (LAH-468)

The earlier missing-pack observation is now outdated. The configured
`Qwen4-35B-A3B-STQ-3.000bpw-16GB.basalt` exists at the runtime overlay path,
with size 28,511,192,485 bytes. The local execution receipt exists. Using the
source `valid_basalt_artifact_proof` stat-only validator, pack, engine and
renderer identities matched the receipt. Receipt digests matched the pinned
STQ3 and Windows v0.11 engine references, and the runtime version matched.
No full weight hash, download, model load or inference was performed.
This verifies current file/receipt consistency, not live service placement,
successful inference, output quality or the running installation's revision.

A read-only request to the running Hub `/api/models` also reported the STQ3
route installed on `basalt-cuda`. Its reported size and digest matched the
local receipt. This is live catalog evidence, not proof of GPU residency or
successful generation. No model was loaded for this check.

## Explicit desktop metric aggregates (LAH-469)

The installed Execution routes screen showed no aggregate. Live light status
returned `historical_summary_not_loaded`, while the explicit telemetry report
contained route records. The desktop bridge now requests the scoped report for
Model statistics, Agent statistics, Cache layers and Execution routes, preserving
availability and stale indicators. An unavailable report raises an error rather
than presenting an empty chart. Seven focused bridge tests passed. A read-only
call through the updated source bridge to the running Hub returned
`data_available=true`, `scope=window`, one route row, `stale=false`.
The installed desktop was not rebuilt or replaced, so its rendering of this
fix remains unverified.

## Desktop metrics HTTP integration (LAH-470)

An isolated full-telemetry HTTP server now supplies a persisted synthetic HTTP
route to the updated desktop bridge. Both process and window scopes returned
the expected route and call count. Minimal telemetry explicitly remains
unavailable, even when its summary is enabled. The focused bridge and real
HTTP tests passed 9/9. A subsequent live bridge check was refused on the Hub
port; no service was started. Live checks of the other views remain open.

The isolated HTTP fixture now also verifies positive model, agent and cache
rows through their respective desktop bridge views. The combined focused run
passed 9/9. Minimal-mode unavailability retains its reason. These checks cover
the source bridge and HTTP, with no installed desktop rendering claim.

## Live desktop bridge and offline fallback (LAH-471)

The running Hub became reachable again. Read-only calls through the updated
source bridge returned window aggregates with `stale=false`: 4 model rows,
5 agent rows and 2 cache rows. The route view was previously verified in
LAH-469. No installed desktop rendering was claimed.

Compared the real Projects bridge response with its local-registry fallback,
forcing only the bridge's reachability decision to offline. Both contained the
same 62 roots and agreed on every pause flag. The fallback marked its snapshot
stale and made no live-status claims. Six roots were missing and ten paused.
The Hub was not stopped, restarted or modified for this comparison.

The same read-only comparison covered registered operation pages for async
jobs, work orders and swarms. Live and local-registry results agreed on the
first two IDs per kind and known totals (145, 0, 0). Both marked scope partial
and totals incomplete. This does not establish zero operations in excluded
roots or verify later pages. No operation was started or changed.

An async continuation at offset 2 used each response's scope revision.
Then two pages of up to 100 rows returned 145 unique IDs in identical order
from both routes, with no further offset. Both reported partial scope.
Excluded roots remain unverified.

## Live and local plan catalog comparison (LAH-472)

Read the live plan catalog and the offline registry projection through their
revision-fenced continuations. Live returned 5 pages and local 4, covering
62 project rows and 121 plan identities each. Project state and invalid/read
counts matched, as did each plan's file revision, task count and lifecycle.
Both ended with `partial=true`; this does not prove complete access to every
registered root. Page boundaries differed under the bounded read budget.
No plans or tasks were edited.

## Live execution profile projection (LAH-473)

The running Hub's desktop Execution profiles response contained six profile
rows. It reported MiniCPM5 Q4 for background, fast, draft and context relevance;
Basalt STQ3 for heavy, reasoning, general and OpenCode; and Qwen9 NVFP4 for
vision. OpenCode reported max effort and reasoning high. The source merged
configuration separately selected Qwen3.5 4B Q4 for preprocessing and STQ3
for warm preprocessing. These are route projections and configuration, not
proof of a new dispatch, device placement or quality. No inference was started.

## Native offline dispatch selection (LAH-474)

Invoked the desktop plan-catalog and registered-operations dispatchers with
only their client reachability forced false. Each selected the real read-only
local registry fallback. Plans reported 62 registrations and partial scope;
async jobs reported 144 known rows at this later snapshot, and work orders
and swarms reported zero known rows. Totals remained incomplete. This checks
native routing into the fallback without stopping the Hub. The changed async
count is a new snapshot, not evidence that a specific job was deleted.

## Scoped project settings bridge (LAH-475)

The live desktop `project_config` dispatch for the current checkout returned
success, the exact requested root, a configuration revision and the RAG
route projection. Only field presence and root equality were inspected.
No settings, model routes or project state were changed. This verifies the
source bridge to the live API, with installed settings interaction separate.

For this checkout the scoped RAG route projection was available and eligible,
with `active_profile=legacy` and `recorded_status=not_requested`. A device
list was returned. This is eligibility metadata only. No route was staged,
and embedding/reranking readiness or execution was not tested.

## Live search and Laya placement limits (LAH-476)

The live Search runtimes bridge reported the configured fine-tuned embedding
loaded on CUDA, with backend `sentence-transformers`. The reranker was enabled
but unloaded, with no active device. OpenVINO reported unavailable and no
devices. Laya reported `cpu_only`, `NOT_VERIFIED`, and no loaded device class.
The local runtime overlay explicitly sets `laya.runtime.cpu_only=true`, which
overrides the source's accelerator-first selection. Thus NPU placement and
the requested Laya priority are not demonstrated on this installation.
No model was loaded, no dependency installed and no runtime override changed.

## Laya device policy source check (LAH-477)

Two focused isolated tests passed (2/2). Qualified candidates select NPU,
discrete GPU, integrated GPU, then CPU. An unqualified NPU is excluded.
The CPU-only policy reports neither a loaded nor a verified device. The
live overlay remains CPU-only as recorded above. These tests do not establish
accelerator execution on this machine.

## Retired model setup guard (LAH-478)

The setup provisioning candidate list now excludes host-retired models,
including explicitly selected tags. Previously it could pass the retired
tag to `ollama pull` despite the HTTP and inference guards. A focused test
checks AdamPC exclusion and preserves selection on other hosts. Three
focused tests passed. No download or installer was run.

## Compression foreground fallback (LAH-479)

A retired primary previously masked a valid configured general or fast route
in default compression. The source now selects a non-retired alternative
when available. With no alternative, it retains the explicit retirement
rejection. Explicit selections remain unchanged. Seven focused isolated
checks passed, including a mocked dispatch to the general route. The setup
guard also passed a mocked command-level pull check. No inference was run.

## Native window observation and input limit (LAH-480)

Computer Use found the installed Local AI Hub window. Its accessibility tree
and screenshot showed Models overview, Hub online, and unavailable model-use
data. Navigation to Model statistics could not be verified. After refreshing
window selection and state, input failed with `call get_window_state before
using this window`; coordinate input also reported `unknown screenshotId`.
No alternate input mechanism was used. Source-bridge HTTP evidence remains
separate from installed rendering. No service or setting was changed.

## Concurrent model hash check (LAH-481)

Added an isolated four-thread check against a small temporary GGUF file.
All callers succeeded and the instrumented hash ran once (1/1 test passed).
This verifies concurrent source calls and cache reuse, not a live model load
or throughput. Existing replacement and process-boundary tests remain separate.

## Installed Hub project snapshot (LAH-482)

After the coordinated 62b0a659 installation, one read through the desktop
Projects bridge returned success and 62 rows. Reported statuses were 6 running,
21 waiting, 3 queued, 6 missing and 26 stale. The response included measured
phase, coverage and recovery fields. These counts describe the returned
snapshot only. They do not prove completed indexing or fresh GPU inference.
No projects were resumed or modified by this check.

A separate scoped bridge read for this checkout returned exactly one row:
`running`, phase `rag`, measured phase progress 62.7%, `content_ready=false`,
not paused. The percentage is phase progress at that instant, not whole-project
completion. No indexing action was submitted.

## Installed reranker residency snapshot (LAH-483)

The post-install Search runtimes bridge reported the reranker loaded on
`torch`/`cuda`, with `deferred_cleanup=idle` and a successful last load
of about 12.6 seconds. Runtime computed and cache-hit counters were zero
in that snapshot. This is stronger placement evidence than the earlier
unloaded snapshot. It does not resolve the earlier timed-out semantic
request or prove ranking quality, NPU placement, or cleanup for that request.
No duplicate search or model load was requested.

## Live project projection invariants (LAH-484)

Checked a single installed Projects response across all 62 rows. Seventeen
reported measured phase progress and 45 unmeasured. No measured percentage
was outside 0–100, no integer count pair was inverted, and no content-ready
row contradicted its content state. States were 30 pending, 6 unavailable and
26 metadata-only aliases. This is projection consistency for one snapshot;
it does not establish completion or actual indexing throughput.

## Compact project progress labels (LAH-485)

The compact native project view used the overall percentage beside the
current phase without identifying it as overall. Source now labels the
percentage as overall in the accessible text and the narrow visible row.
Updated two existing UI assertions to match. Rustfmt parsed the file and
the scoped diff check passed. A Cargo build was already running, so the
native tests and installed rendering of this change remain unverified.

## RAG phase count alignment (LAH-486)

The desktop phase tooltip used `rag_indexed_files` while the backend's
phase percentage and measured basis use `rag_files` (synchronized file
references). The source now displays the same count as the phase calculation.
Added a regression case where the two counts differ and where the synchronized
count is absent. Rustfmt parsed the file and diff checks passed. Native tests
remain pending. The observed Cargo build belonged to DRD-OS, so no additional
build was started.

A later live inventory had no RAG-phase rows with both integer counts, so it
could not demonstrate the discrepancy on the installed system.

## Background readiness versus recorded calls (LAH-487)

The live Runtime health snapshot reported the background GPU route enabled
and ready for `qwen3.5:4b-q4_K_M`. The process-scoped telemetry report returned
an empty `by_model` list. Readiness alone therefore does not establish a
completed Qwen inference. No new inference was requested.

## Isolated Rust phase helper execution (LAH-488)

Compiled the exact `phase_files` function with rustc and a minimal test value
type. Two assertions passed for differing RAG counts and a missing synced
count. The temporary executable was removed. This exercises the helper only;
the actual serde/egui native test remains pending while DRD-OS uses Cargo.

## Measured phase counts only (LAH-489)

The helper now reads `phase_progress_counts` and verifies its phase basis,
file unit, registered-file scope and count bounds. This supersedes the raw
field mapping in LAH-486. Unknown or mismatched counts no longer appear as
measured zero. Four assertions passed using the exact Rust helper and a
minimal value type. Rustfmt parsing and scoped diff checks passed. Full
serde/egui tests and installed rendering remain unverified.

## Live measured count contract (LAH-490)

A single installed Projects response contained 62 rows. The helper's
phase/basis, unit, scope and count bounds matched all 14 measured rows in
supported phases: 8 code index, 1 hash, 2 deterministic, 2 RAG and 1 lexical.
No invalid count contract was found in that snapshot. This verifies live
payload compatibility with the source helper, not installed UI rendering.

## Native helper regression with serde_json (LAH-491)

Compiled and ran the exact desktop `phase_files` function and its existing
regression test using rustc and an already compiled `serde_json` dependency.
The test passed 1/1. This supersedes the minimal-value-only check in LAH-489.
The full desktop crate, egui frame tests and installed rendering remain untested
for this source change. No second Cargo build was started.

The selected-project detail now also suppresses phase counts when the
snapshot is stale, the root was recovered, or the latest response failed.
Rustfmt parsed the updated source; this dialog path has no new frame test yet.

## Native project view regression run (LAH-493)

The desktop test crate compiled successfully with seven existing warnings.
The initial `--exact` filter selected zero tests. Running the compiled test
executable with the corrected filters passed 5/5 individually: phase counts,
compact library, and medium, wide and narrow project rows. The frame tests
exercise egui accessibility and layout. The selected-project stale dialog
still has no dedicated frame assertion. No executable was installed.

## Native catalog and operations inventory (LAH-494)

The existing desktop test executable passed six focused checks for partial
operations inventory, continuation, exact operation selection, catalog
refresh failure retention and fenced catalog navigation. Four further checks
passed for status evidence, home connection states, model residency failure
and stale overview restoration. These are isolated native tests.

The all-view offline frame check failed at Architecture connections because
its Refresh control was missing. Source now provides Refresh and uses a
service probe when the Hub is unavailable. A fresh desktop test build then
passed the all-view offline frame check 1/1, covering compact, 125%-scaled
compact and standard layouts in Czech and English with light and dark themes.
The architecture timestamp and coverage tests passed 2/2. The compile showed
seven warnings in existing code. This is native test rendering, not installed
UI verification or deployment.

At 19:24 UTC, live status request `req_d8f99fb37b4d` returned Hub 8.2.1 and
Ollama online, `active_model=null`, profile `high`, GPU admission available
and VRAM pressure nominal. The capability list was available with evaluation
state `grey`. This is a readiness snapshot, not evidence that a specific
model loaded or handled a request.

At 19:40 UTC, live status request `req_45e2d4f11295` again showed Hub and
Ollama online with no active model, nominal VRAM telemetry and GPU admission
available. It also reported `preprocessing.status` degraded. This does not
clear the runtime blocker for real preprocessing or prove the Qwen3.5 CUDA
server can accept a workload.

The installed 8.2.1 desktop rendered Architecture connections and showed 32
available root checkboxes plus an excluded-roots count of 32. Refresh was
initially disabled while the first read ran, then enabled after the Hub
connectivity check. The desktop automation bridge rejected
subsequent clicks with a stale-window-state error even after reacquiring the
window. The new offline-click regression test is present in HEAD but is absent
from the existing compiled test executable, so its request assertion remains
unverified until a fresh desktop test build completes.

### Qwen3.5 4B preprocessing must stay on CUDA — 26 December

The acceptance target is GPU inference for Qwen3.5 4B Q4 preprocessing. CPU
and iGPU are not valid fallback routes for this role. `config.runtime.toml`
selects the CUDA lane and sets `background_gpu.cpu_fallback_enabled=false`.
The generic base config has a separate default, so this runtime override is
part of the required host configuration.

A fresh installed `/api/live/status` read showed model
`qwen3.5:4b-q4_K_M`, preferred accelerator `cuda`, `fallback=none`, CPU
fallback disabled, `server_online=false`, and no qualified owned CUDA process.
The synthetic preprocessing root
`C:/AI/benchmarks/hub-master-37d8d20c/cuda-preprocessing-e2e` remained waiting
for a project slot in RAG. This is not a GPU inference pass. No model server
was started manually; actual CUDA placement and a completed preprocessing
request remain open. The scheduler reported 64 registered roots, 7 queued, 2
running, 23 waiting, 6 paused and one retry cooldown; background GPU admission
was unavailable at the final read.

The explicit qualification status here is process ownership and observed
device placement, which protects the route from borrowing another process.
Model-quality qualification is not the GPU acceptance target.

### Installed master package update — 26 December

The official `install.ps1` verification accepted source commit
`f77775e10ce1ebbce48c41316aaeb1b549e81541` as clean, then refused the payload
because 55 ignored paths exist under package payload directories. They include
the existing desktop build target, local Codex plugin configuration, generated
skill files and ignored fixture caches. These paths were left in place.

To keep those paths out of the installation payload, the exact commit was
exported with `git archive` to
`C:/AI/benchmarks/local-hub-master-f77775e10ce1ebbce48c41316aaeb1b549e81541`.
An offline wheel was built from that tracked snapshot; wheel SHA-256 is
`6707e8a9e08c61773a81aee1fd025beaeae922fe7b0fecac93ce3b617b3fd6e2`. After
stopping the owned service, the wheel was installed with no dependency or
model pulls and the service restarted successfully. A byte comparison found
all 703 wheel entries at their installed package/data-scheme paths.

Post-update `tools/service.py status` reported `hub_ready=true` and
`ollama_online=true`; `/api/live/status` still reports all 64 registered roots.
The two startup Run values `Local AI Hub` and `LocalAIHubSupervisor` remain
present. The running Python module resolves from the installed virtualenv.
The desktop executable remains the earlier 8.2.1 build from `5385a01d`; the
only later desktop source change is a test-only case, so production desktop
code is unchanged. The installed UI shows Hub online and its registered
project selector. Backend update and UI availability are verified; CUDA
preprocessing is not: background admission is false, the Qwen3.5 4B worker
server is offline, and it has zero completed sessions. No CPU fallback is
enabled.

Correction to the 19:44 UTC probe: port 11438 is the base config's background
Ollama URL, not the effective CUDA preprocessing endpoint. The 19:45 UTC
`/api/live/status?light=1` response `800599e474414c8aadf0cbf036089397`
identified the target endpoint as `http://127.0.0.1:12441`, with CUDA
preferred, device unqualified, server offline, no fallback and no lease.
Scheduler admission was available but `preprocessing.status` had
`probe_timeout`. A read-only TCP check to 12441 was actively refused.

The Qwen3.5 4B GGUF exists in canonical storage at
`C:/AI/models/local-ai-hub/preprocessing/Qwen3.5-4B-Q4_K_M.gguf` (3,032,091,584
bytes). The main Ollama catalog lists Qwen3.5 2B and 9B, but no 4B target.
No weights were downloaded and no server was started. This verifies asset
presence and the unavailable endpoint only. CUDA inference remains unverified.

## Installed project-picker paths (LAH-495)

Using the existing desktop test executable built at 20:10, six focused tests
passed. They cover opening the picker, retaining the last list after refresh
failure, adopting a completed inventory into picker cache, listing only
registered projects, returning to All projects while preserving the view and
clearing project filters, and selecting All projects while already there. The
current `shell.rs` has no edits after its source commit at 18:44, so these
checks cover the present picker implementation. This is isolated native UI
test evidence; installed clicks remain unverified.

## Model-runtime and residency views (LAH-496)

The existing desktop test executable passed 6/6 focused checks: runtime
workspace renders reported device, fallback and policy without writes; MoE
inventory shows only reported context placement and fallback; and native
residency remains independent of Ollama availability; loaded-model detail shows
identity before metrics and opens the exact benchmark; missing GPU memory stays
unknown; and model actions fit compact and wide layouts. These checks cover
display and evidence handling. They do not prove that the configured Qwen
preprocessing endpoint is online or that any model executes on the reported
device.

## Native fallback cancellation and attribution (LAH-497)

The three focused fallback and attribution modules passed 32/32 after two
targeted corrections. The configured-model override fixture now declares
Ollama available while keeping auto-start disabled, so it tests explicit
configured overrides without starting a provider. The loopback cancellation
regression found that cancelled GETs returned `terminal=true`, which could
authorize a native fallback. GET cancellation now returns the shared
non-terminal cancelled response. The isolated regression passed 1/1 and the
combined loopback, transport and attribution selection passed 32/32. This
verifies bounded tests, not fallback behavior against a live unavailable Hub.

### Resumed installed runtime and admission snapshot — 26 December 20:03 UTC

A fresh read of installed `/api/live/status?light=1` showed Hub 8.2.1 and
Ollama online. Registered-project states totaled 64: 4 running, 23 waiting,
5 queued, 6 missing and 26 stale; no project was complete. Processing was
still active in existing RAG phases. The configured Qwen3.5 4B Q4 route remains
CUDA-only with CPU fallback disabled. Its managed endpoint `127.0.0.1:12441`
actively refused both `/health` and `/v1/models`; status reported the managed
CUDA server offline and the preprocessing accelerator unqualified because the
owned process was absent. No server was started manually.

The same status reported the fine-tuned embedding route loaded on CUDA with
84,579 runtime computations. Reranking was enabled but not loaded. This is
observed CUDA embedding activity; it does not prove Qwen preprocessing or
reranking inference.

The fresh VRAM policy snapshot was more conservative than the device inventory:
4,352 MiB available headroom at moderate pressure, 1.48 GB host RAM available,
1.04 GB host commit available, and 85% CPU utilization. Scheduler background
admission was false. A single bounded installed Hub `assist` request for the
configured MiniCPM fast route returned terminal HTTP 409
`vram_budget_after_unload`, with `operation_not_started=true` and zero model
calls. The request did not reach a provider. Preserve scheduler/resource
fences; do not retry or bypass them. The 4B CUDA route has no queued enrichment
job yet, so actual GPU preprocessing remains unverified.

### Registered roots unavailable on disk — resumed audit

A later read-only installed status snapshot still reported 64 registered roots:
3 running, 23 waiting, 6 queued, 6 paused, 6 missing, and 26 stale. Three
active rows were in `serena_optional` or `rag`; no root was complete. The six
missing registered child paths were checked directly with `Test-Path` and all
returned false:

- `%USERPROFILE%/.codex/worktrees/shpotify-runtime-logs-audio/Shpotify`
- `%USERPROFILE%/.codex/worktrees/shpotify-goal-main/Shpotify`
- `%USERPROFILE%/.codex/worktrees/shpotify-goal-czech/Shpotify`
- `%USERPROFILE%/.codex/worktrees/shpotify-finish-pwa/Shpotify`
- `%USERPROFILE%/.codex/worktrees/shpotify-finish-integration/Shpotify`
- `%USERPROFILE%/.codex/worktrees/harfusha-finish/harfusha`

Their parent worktree directories exist, but the registered source roots do
not. Registrations and any available worktree data were preserved; no roots
were rebound, recreated, or removed. Full indexing cannot pass while these
source trees are unavailable.
## Profile routes and gaming-mode gates (LAH-498)

Focused source-level profile tests passed 70/70 in 1.19 seconds on the current checkout. Coverage includes observed-capacity route selection across all declared hardware profiles, low-profile bounded foreground routing, exact safe-action availability in gaming mode, rejection of malformed action/boolean inputs, and disabled implicit subagent models on CPU, integrated and low profiles. These are isolated Python tests over fixtures; they do not prove behavior on each physical host profile or live UI interaction. The installed Hub readiness call `req_9dd29d688942` returned HTTP 200 with a stale cached snapshot (22,994 ms old), `degraded=true`, and capability states `grey`; it cannot upgrade source tests into runtime evidence. GPU admission and nominal VRAM were reported, but no inference or device placement was tested.

## Managed model hash lifecycle (LAH-499)

`tests/unit/test_model_hash_switch_lifecycle.py` passed 3/3 in 0.83 seconds. Fixture checks cover one shared hash under concurrent verification, one hash per distinct model per process across role switches, fresh proof in a new process, and same-size/same-mtime replacement detection followed by verification of the new digest. Evidence is isolated with tiny fixture files and a runtime object constructed without provider startup. It does not measure hashing cost on installed multi-gigabyte weights or prove the live service uses this path during actual model switches.

## Installed architecture inventory refresh (LAH-500)

In the running Local AI Hub desktop 8.2.1 window, the Architecture connections view exposed `Refresh` with `Analyze recorded links` disabled at 0/12 selected. Clicking `Refresh` entered `Reading…`; the operation then completed, the project list was repopulated, `Refresh` returned to enabled, and selection remained 0/12. This is a real installed native UI refresh path. It does not prove that link analysis works, that project roots are fresh, or that any model route executes.

Fresh serial rerun after the non-terminal cancellation contract was finalized:
`python -m pytest -q tests/unit/test_native_fallback_loopback.py tests/test_client_startup_transport_fallback.py tests/test_adoption_endpoint_attribution.py`
passed **38/38** in 17.51 seconds. `tests/test_client_retry_cancellation.py`
separately passed **2/2**. The fixtures are loopback and temporary-service tests;
no installed provider request was made.

## STQ3 route/catalog reconciliation (LAH-501)

The running desktop's Routing & configuration view reports `basalt:qwen4-35b-a3b-stq3` for high-complexity code, reasoning, general and OpenCode. Installed models lists that variant `On disk`, 26.55 GiB, runtime `basalt-cuda`; Loaded models separately reports `No models in memory`. Read-only inspection of the current checkout's `config.runtime.toml` resolves the pack to `C:/AI/models/research/basalt-20261224/Qwen4-35B-A3B-STQ-3.000bpw-16GB.basalt`. `Resolve-Path`, `File.Exists`, and metadata inspection confirm a regular file of 28,511,192,485 bytes (26.55 GiB). This corrects the older missing-pack note for the current filesystem snapshot. Physical presence and matching catalog size do not prove pack integrity, runner readiness, successful load, inference quality or GPU placement; no weight hash, model load, download, or inference was performed.

## Retired-model dispatch gates (LAH-502)

Focused source tests passed 38/38 in 3.72 seconds across benchmark selection, provider pull, startup prewarm, model preparation and host-specific hooks. Fixtures verify that AdamPC rejects retired `qwen2.5-coder:3b` before provider dispatch or download and skips it when selecting an automatic route. No live provider or model pull was invoked; this is source-level gate evidence, not live API/runtime proof.

## Cross-surface registered-project pagination (LAH-503)

Focused tests passed 27/27 in 7.49 seconds across `test_registered_plan_catalog.py`, `test_desktop_project_pages.py` and `test_mcp_preprocess_projects.py`. Coverage includes metadata-only registry snapshots, invalid and missing roots, continuation beyond 4,096 roots, revision-fenced MCP/API pages and desktop assembly of multi-page results; changed inventory revisions reject partial output. These are isolated fixtures plus real loopback HTTP. They do not prove the installed Projects screen, actual all-root freshness, or recovery of unavailable source directories.

## Preprocessing lifecycle contract reconciliation (LAH-504)

The first combined lifecycle pass exposed five stale test expectations. Review of the current service contract and matching control code showed that `resume` reopens paused work and carries its inventory generation fence into the scheduler; it does not reindex an already completed unpaused project. Explicit per-project reindex uses `refresh`. Three older tests were corrected to call that operation for source-change/delete/recreate checks; the pause/resume test now drives `_step` so it verifies the generation fence rather than bypassing it; the desktop resume contract test now preserves complete projects and returns paused partial work to inventory. Runtime source was unchanged.

After those corrections, the nine-module lifecycle selection passed 27/27 in 48.08 seconds. The only remaining assertion in the combined run expected a paused `rag` phase to resume in place; it was corrected to expect the required inventory reconciliation. `tests/test_desktop_resume_inventory.py` then passed 1/1 in 3.95 seconds. The composed final evidence is 27/27 plus 1/1; the combined command was not rerun. These tests use isolated temporary stores and one loopback Hub fixture; installed pause/resume, reindex and unregister UI paths remain unverified.

## Current master backend installation and desktop replacement blocker — 26 December

The tracked `master` candidate is `0f2ef42b6ed8808759fe65e99be0eaf96c86188f`. An offline wheel built from its exact `git archive` is `local_ai_hub-8.2.1-py3-none-any.whl`, 3,906,628 bytes, SHA-256 `6b4e286c238faadbca1d292ed64570abd553c4064d935a1aa87f1472f237a24b`. Before installation the current package and dist-info were copied to `C:/AI/benchmarks/local-hub-master-0f2ef42b6ed8808759fe65e99be0eaf96c86188f/rollback-site-packages-before-0f2ef42` (1,386 files, 36,540,647 bytes). The service manager stopped and restarted the Hub around a `--no-deps --no-index --force-reinstall`; `pip check` passed. `tools/service.py status` reports Hub ready on PID 68948, Ollama online and no restart error. The user Run values for `Local AI Hub` and `LocalAIHubSupervisor` remain present.

One read of installed `/api/live/status` returned the newly added `registered_content_summary` field from this candidate, proving the new backend projection is live. It reports 64 registered roots, 32 checkout candidates, 26 metadata-only registrations, 6 missing roots, 0 projects with all configured phases complete, and 37,409 observed inventory files across 19 roots. A later refresh showed 6 queued, 3 running slots, 23 waiting, and 6 paused; totals can change while indexing runs. Fine-tuned embeddings remain loaded through `sentence-transformers` on CUDA, with 2,539 runtime computations. Reranker remains enabled but unloaded.

The configured Qwen3.5 4B preprocessing route still prefers CUDA at `127.0.0.1:12441`; the managed CUDA worker is offline and unqualified. CPU fallback remains disabled. No Qwen3.5 preprocessing inference was run; `cpu_index` phase activity is deterministic inventory work, not Qwen inference. GPU placement and a completed real Qwen workload remain unverified.

The native desktop candidate built offline with one Cargo job from this same `HEAD`: 20,324,864 bytes, SHA-256 `1ede993f983cf29ce6468f6da79b3eef4bb5fad0d554d4785a2795d0fcd53127`; Cargo reported three existing warnings. The installed 8.2.1 executable (20,359,168 bytes, SHA-256 `d270e0540f633aeff3147a48eccb7bbde01f89ba37bbf26734f3451d9e678b5c`) was copied to the same benchmark directory for rollback. The supported `tools/install_desktop.py` replacement failed with Windows `WinError 5` because the running executable was locked. A Windows Security dialog for unknown publisher `groups130.exe` was visible; no permission was granted. The new desktop candidate is therefore **built, not installed**. The Projects view and installed desktop acceptance remain pending a clean close of the current desktop and successful replacement.

## Restricted-mode preprocessing and watcher resynchronization (LAH-505)

The focused operational-mode, GPU-backoff and dispatch selection initially had
three failures in 24 cases. Two were fixture drift: the operational-mode SQLite
fixture lacked the now-required `stats_json` field, and watcher mocks did not
model inventory reconciliation or the missed-event map. While repairing those
fixtures, the active-after-gaming scenario also exposed a real duplicate: a
reattached watcher requested a full inventory and then immediately repeated the
same request while replaying the missed-event marker. The scheduler now counts
successful attach-time reconciliation as covering the captured missed marker,
while retaining a retry when that reconciliation fails.

After the scoped scheduler and fixture change,
`python -B -m pytest -q -n 0 --tb=short tests/test_preprocess_operational_mode.py
tests/test_preprocess_gpu_backoff.py tests/test_preprocess_dispatch_mode.py`
passed **24/24** in 20.02 seconds. The watcher transition fixture confirms one
attach-time inventory request after gaming mode, clears the missed marker, and
continues to unschedule on the next gaming transition. `git diff --check`
passed, and `local_ai_hub.__file__` resolved to this checkout's
`src/local_ai_hub/__init__.py`. This is isolated Python/SQLite and
mocked-watchdog evidence; no live
watchdog observer, installed service, GPU workload or end-user operational-mode
transition was exercised.

## Live operations inventory and test-matrix limits (LAH-506)

Live `local_ai_coord.operations_inventory` rejected `root` and required `kind`;
the corrected read-only calls used the current 64-root registration scope.
`work_orders` request `req_ddb185987f1c` and `swarms` request
`req_0797c408b270` each returned zero known items, but `complete=false`,
`total_complete=false`, and `scope.partial=true`: 6 registered roots were
unavailable. These are not complete zero-activity claims. The async-jobs page
`req_3af30459ed10` returned 5 expired jobs out of `known_total=110`; filtered
`state=running` request `req_7d63a4b9b97b` returned zero known rows under the
same partial scope. A revision-fenced continuation at offset 5,
`req_2b7f7c058474`, returned the next five jobs and `next_offset=10`. It
validated live page continuation while preserving the shared scope revision;
the remaining pages and six unavailable roots were not traversed or repaired.

Live `local_ai_repo.test_matrix` request `req_edbfb8c2c143` returned only 40
files and explicitly reported `scan_complete=false`, unknown inventory
omissions, and enumeration/result/case limits. Source inspection confirms the
action accepts at most 40 explicit `changed_paths` per request; the unfiltered
action has no offset parameter. This response is not a complete repository
test inventory. No tests were launched from its suggested run-all command.
The live status also exposed strict argument validation (`max_results` is not
accepted by repo search); no repository mutation resulted from these probes.

## Preprocessing observability through the desktop bridge (LAH-507)

The focused `tests/test_desktop_preprocess_status_wire.py` integration test
passed **1/1** in 11.35 seconds on the current checkout. It writes temporary
project and file-reference rows to the real SQLite schema, reads status through
the live loopback HTTP service, then consumes it through `HubClient` and
`HubControl`. The projected status retained a measured `hash` count of 1/2,
speed and ETA; a waiting project switched ETA to unknown. The same test kept a
private failure detail redacted and surfaced actionable recovery codes for an
unknown enrichment outcome and failed unregister cleanup.

Current-source review links `preprocess_status` calculation to the
`app_status` field projection and to desktop `phase_files`: the view accepts
counts only for a measured phase with matching basis, `files` unit and
`registered_files` scope. Unknown/unrecognized phases do not get fabricated
counts. The existing Rust frame test asserts that measured progress, status and
accessible actions share the project row, but no Rust build/test was started in
this pass. This proves an isolated service-to-desktop-data bridge, not the
installed Hub service, rendered desktop behavior, all phases, production ETA
accuracy or real-work completion. The historical 21/21 source cohort was not
repeated.

The focused `tests/unit/test_preprocess_phase_progress.py` selection passed
**3/3** in 1.37 seconds. Its cases cover current-phase-only progress with a
fresh heartbeat, phase-cycle handling without unsupported ETA, and refusal to
derive ETA when the denominator is unknown. This is current-source unit
evidence; it does not measure a real repository's ETA or replace installed
watcher/service acceptance.

## Structural RAG status without model-owner construction — 26 December

The focused route/status cohort passed **67/67** in 41.29 seconds across
`test_rag_workspace_router.py`, `test_rag_route_status_batch.py`,
`test_preprocess_structural_rag_routes.py`,
`test_managed_structural_embedding_route.py`, and
`test_preprocess_status_scaling.py`. It covers a read-only structural metadata
snapshot, exact route and publication fencing, unavailable-target reporting,
and legacy route behavior. The missing-target fixture now models both search
and passive-status paths. No production RAG query, embedding request or model
load was run by this test selection.

## Current master backend installation from 757e5748 — 26 December

The exact `757e5748efed924d9576170206f83f2a3efe84c8` Git archive produced an
offline `local_ai_hub-8.2.1-py3-none-any.whl` of 3,909,431 bytes, SHA-256
`d81c9a1d75024830358de6158701f4491bcbcb40e424b14b710e339640250de5`. Before
replacement, the installed package and dist-info were copied to
`C:/AI/benchmarks/local-hub-master-757e5748efed924d9576170206f83f2a3efe84c8/rollback-site-packages-before-757e5748`
(1,386 files, 36,553,233 bytes). `tools/service.py stop` and `start` bracketed
the no-dependency wheel install; `pip check` passed. `tools/service.py status`
reports ready Hub PID 34880. Both existing HKCU Run values remain present.

The post-install `/api/live/status` response includes the current backend's
new coverage fields and resumes preprocessing. It reports 64 registrations,
6 missing roots, 26 metadata-only roots and 0 fully completed roots. The
Qwen3.5 4B CUDA worker remains offline/unqualified at `127.0.0.1:12441`; CPU
fallback is false. No Qwen inference was run. The older desktop executable is
still installed and running; the supported replacement failed with
`WinError 5` while that binary was open. The built candidate and rollback
details are recorded in the earlier desktop replacement blocker section. No
Windows Firewall permission was granted.

## Ollama execution-identity contracts on the current checkout (LAH-512)

`python -B -m pytest -q -n 0 --tb=short
tests/test_ollama_execution_identity.py` passed **38/38** in 5.70 seconds.
Fixtures cover startup digest reuse and replacement, provider-name collision,
stable same-digest aliases, alias rebind during identity collection, context
matching, malformed resident metadata and observed versus requested placement.
The local HTTP fixture exercises identity reads (`/api/tags`, `/api/show`,
`/api/version`, `/api/ps`) but does not execute a completed `/api/chat` model
request. No installed model was loaded. The one live readiness request in this
pass failed at MCP transport to `127.0.0.1:11436` without a terminal result;
current Ollama status and inference remain unknown, and the request was not
replayed.

## Literal RAG scope and indexed FTS5 mapping (LAH-513)

`python -B -m pytest -q -n 0 --tb=short tests/test_rag_scoped_fts_map.py`
passed **8/8** in 1.25 seconds on the current checkout. The cases compare
literal SQLite scope matches for wildcard-like `%`, `_` and `!` characters,
case variants and descendant paths; compare the indexed FTS5 path-map result
with the legacy query; and demonstrate fewer SQLite progress steps when many
unrelated rows occupy the same workspace. A foreign workspace row inside the
scoped rowid interval is excluded. This is an in-memory/temp SQLite contract
test. It does not establish live RAG search quality, complete vector recall,
installed database migration state or semantic reranking.

## RAG source-read bounds and retry recovery (LAH-514)

`python -B -m pytest -q -n 0 --tb=short tests/test_rag_read_bounds.py`
passed **10/10** in 6.32 seconds on the current checkout. Temporary SQLite
fixtures cover source-file growth during indexing, configured content/file
limits, removal of an over-size stale snapshot, separation of search results
by workspace, and preservation/retry of uncertain reads during full and
incremental indexing or preemption. The test embedding service is a deterministic
fixture; this is not live RAG dispatch, a model-quality result, or a measurement
of production database storage capacity.

## Restricted plan page actionability retest — 26 December

After the shared page-scoped actionability change was committed as
`4215c889`, `tests/test_restricted_plan_board_read.py` and
`tests/unit/test_task_canonical_inputs.py` passed **98/98** in 14.29 seconds.
This verifies the current bounded preview code, including page-only
actionability for larger graphs. It does not prove the live operator plan, all
cross-plan dependency shapes or installed desktop Plans UI.

## Retry cancellation current-checkout spot check (LAH-518)

`python -B -m pytest -q -n 0 --tb=short tests/test_client_retry_cancellation.py`
passed **2/2** in 1.18 seconds. The command finished successfully; the checkout
revision observed just before the run was `37568ccf`, and the test file was
not dirty. HEAD later advanced to `4215c889`; the only committed source change
between those revisions was unrelated `plan_execution.py`. This is a focused
cancellation contract test, not a live Hub or provider request.

## Adaptive context evidence coverage and exclusion (LAH-515)

The focused
`tests/test_adaptive_retrieval.py::test_all_adaptive_backends_keep_multifile_evidence_and_report_coverage`
passed **1/1** in 0.95 seconds. It composes deterministic, code-index,
preprocessor, Serena, lexical and RAG candidates, checks three-file coverage
and cross-backend agreement, requires evidence IDs, and confirms that a
force-included path still remains excluded from the final context. All
backends are fakes in a temporary project. This tests deterministic adaptive
composition and path policy, not external-service availability or semantic
retrieval quality. The shared checkout advanced from `0f2ef42b` to
`129ebc2c` during this pass, and the final status shows uncommitted changes in
`preprocess_rag_routes.py`, `rag_index.py`, `rag_structural_store.py`,
`rag_workspace_router.py`, `rag_workspaces.py` and `services.py`. The test did
not capture an exact before/after source revision, so do not treat this pass as
candidate-bound evidence for the current RAG working tree; verify again after
that owned WIP settles.

## Restricted Plan board and execution snapshot (LAH-516)

`python -B -m pytest -q -n 0 --tb=short tests/test_restricted_plan_board_read.py`
passed **11/11** in 18.78 seconds on `HEAD 129ebc2c`; HEAD was unchanged after
the run. Temporary plan workspaces and loopback HTTP fixtures cover the scoped
read-only board in gaming/preprocessing modes, preservation of mutation denial,
alternate plan lookup without scanning unrelated plans, incomplete-budget
reporting, paged bound-task verification, and a valid small-plan execution
snapshot. The dirty shared plan file was not used by these tests. This is
loopback evidence, not acceptance of the installed desktop Plans UI or the live
operator plan contents. At the final status check, `plan_execution.py` and this
test file had become dirty in the shared checkout; their change timing relative
to the run was not pinned. Treat the result as a historical HEAD-129 pass, not
as proof for the current dirty plan-board candidate, and verify again after its
owner settles that WIP.

## Structural RAG status, routing and read-bound retest on stable HEAD (LAH-517)

After the RAG source WIP was committed as `757e5748` (`fix: read structural
RAG status without model ownership`), the focused router, structural-route and
store modules passed **30/30** in 30.74 seconds:
`tests/test_rag_workspace_router.py tests/test_preprocess_structural_rag_routes.py
tests/test_rag_structural_store.py`. A second targeted run passed **11/11** in
9.75 seconds for `tests/test_rag_read_bounds.py` and the adaptive multi-backend
coverage test. HEAD was `757e5748` before and after both runs. These results
revalidate the earlier non-candidate-bound RAG checks against the committed
source. They cover isolated/temp SQLite route status, staging and activation,
restart/rollback, fail-closed unavailable routes, workspace isolation,
bounded source reads and adaptive evidence exclusion. They do not prove live
RAG model inference, NPU/GPU placement, semantic retrieval quality, installed
desktop behavior or production database capacity.

## Native fallback and startup transport contracts (LAH-519)

`python -B -m pytest -q -n 0 --tb=short tests/test_native_fallback_loopback.py
tests/test_client_startup_transport_fallback.py
tests/test_adoption_endpoint_attribution.py` passed **32/32** in 34.53 seconds.
The checkout advanced from `37568ccf` to `4215c889` during the run, but review
of that revision range found only unrelated `src/local_ai_hub/plan_execution.py`
changed; all three test files and their imported source modules were unchanged.
The loopback/temp fixtures cover safe fallback after terminal transport failure,
startup retry/cancellation behavior, and endpoint attribution. They do not prove
installed Hub availability, real provider inference, or installed desktop UX.

## Native desktop window visibility snapshot (LAH-520)

The read-only Windows application inventory exposed no Local AI Hub desktop
application or window. No app was launched and no UI control was changed. This
means installed native UX could not be exercised in this pass; it does not
establish whether a Hub service or a non-windowed process is running.

## Preprocessing status through HTTP and desktop bridge (LAH-521)

`python -B -m pytest -q -n 0 --tb=short
tests/test_desktop_preprocess_status_wire.py
tests/unit/test_preprocess_phase_progress.py` passed **4/4** in 11.73 seconds;
HEAD remained `4215c889` before and after the run. A temporary SQLite project
and loopback HTTP Hub exercised the real `HubClient` and desktop `HubControl`
projection, including measured hash progress and ETA, waiting state with no
invented ETA, and redacted recovery evidence. Unit cases also cover phase
transitions, heartbeat staleness and unsupported denominators. This is bridge
and source evidence, not a rendered installed UI or live project observation.

## Managed model hash verification lifecycle (LAH-522)

`python -B -m pytest -q -n 0 --tb=short
tests/unit/test_model_hash_switch_lifecycle.py` passed **3/3** in 1.78 seconds
on stable `HEAD 4215c889`. Tiny fixture assets verified shared hashing across
concurrent callers, one verification per distinct model in one process across
role switches, fresh verification in separate processes, and detection of a
same-size/same-mtime replacement. No provider startup or model-weight load
occurred; this does not measure hashing cost for installed multi-gigabyte packs
or prove the live service uses this path during a real model switch.

## Ollama execution identity and placement contracts (LAH-523)

`python -B -m pytest -q -n 0 --tb=short
tests/test_ollama_execution_identity.py` passed **38/38** in 5.78 seconds on
stable `HEAD 4215c889`. Loopback HTTP fixtures cover tag/show/version/process
metadata, digest reuse and replacement, provider-name collisions, stable
same-digest aliases, alias rebinding, context matching, malformed resident
metadata and requested-versus-observed placement. No `/api/chat` inference or
installed model load ran; this does not prove a live backend can execute the
configured route or meet quality/performance targets.

## Retired model dispatch gates on stable current source (LAH-524)

`python -B -m pytest -q -n 0 --tb=short tests/unit/test_retired_benchmark_models.py
tests/unit/test_retired_model_pull.py tests/unit/test_prewarm_retired_model.py
tests/unit/test_retired_model_preparation.py tests/unit/test_retired_host_hooks.py`
passed **38/38** in 7.90 seconds on stable `HEAD 4215c889`. Fixture coverage
checks benchmark selection, provider pull, startup prewarm, model preparation
and host-specific hooks reject or skip retired `qwen2.5-coder:3b` on the
configured host before dispatch/download. No provider or pull was invoked;
this does not prove all current role routes resolve to available qualified
models on hardware.

## Registered-project pagination through MCP and desktop assembly (LAH-525)

`python -B -m pytest -q -n 0 --tb=short
tests/unit/test_registered_plan_catalog.py
tests/unit/test_desktop_project_pages.py tests/test_mcp_preprocess_projects.py`
passed **27/27** in 12.08 seconds on stable `HEAD 4215c889`. Isolated stores
and loopback HTTP cover metadata-only registry snapshots, invalid or missing
roots, continuation beyond 4,096 entries, revision-fenced project pages, and
desktop multi-page assembly rejecting mixed-revision output. This does not
prove the installed Projects screen, actual all-root freshness, or access to
unavailable project directories.

## Model capability qualification matrix (LAH-526)

`python -B -m pytest -q -n 0 --tb=short tests/test_model_capability_matrix.py`
passed **106/106** in 6.46 seconds on stable `HEAD 54195e76`. Synthetic receipts,
host measurements and execution identities exercise exact task evidence,
separate capability promotion, reranker and preprocessing requirements,
expired/missing evidence, unknown backend state and route selection. No model
or provider ran. This confirms conservative qualification logic only; it does
not establish hardware capability or measured quality/performance for installed
routes.

## Automatic route admission and lease fencing (LAH-527)

`python -B -m pytest -q -n 0 --tb=short tests/test_auxiliary_auto_route.py`
passed **9/9** in 1.86 seconds on stable `HEAD 54195e76`. Fake GPU/lease cases
cover exact CUDA admission, already-loaded CPU without GPU probing, foreign
exclusive reservations, physical-route fencing, device-specific policy,
reranker lease drift and re-admission after preflight route changes. No real
GPU lease or workload was used; physical admission and placement remain
unverified.

## Completion routing and safe model fallback scope (LAH-528)

`python -B -m pytest -q -n 0 --tb=short tests/test_completion_model_routing.py
tests/test_execution_route_preference.py tests/test_model_fallback_scope.py`
passed **84/84** in 3.42 seconds on stable `HEAD 54195e76`. Fixtures cover
completion prefix/suffix and output limits, measured-quality route preference,
missing-Basalt fallback only after confirmed non-start, contradictory-failure
rejection, task-scope preservation and no invented replacement for explicit
custom models. No inference ran; this does not prove the configured STQ3 route
loads or succeeds on the installed host.

## Installed Loaded models refresh through native desktop (LAH-529)

The running `Local AI Hub` window exposed `Hub online` and the `Loaded models`
view. Clicking its read-only `Refresh` produced `Loaded models: response
received`; the target-window accessibility tree still reported `No models in
memory`. The pending operation indicator cleared on the next observation. No
model was loaded. The following navigation attempt was stopped by the user's
physical Escape input. The screenshot channel showed another foreground browser
window while accessibility remained bound to the Hub window, so this is native
accessibility/runtime evidence, not screenshot-confirmed visual evidence. It
does not validate the Installed models view, configured-route availability or
successful inference.

## Model listing and resident projection contracts (LAH-530)

`python -B -m pytest -q -n 0 --tb=short tests/test_http_models_get_t18.py`
passed **23/23** in 2.20 seconds on stable `HEAD 0b444af5`. Read-path fixtures
cover listing-safe digests, empty versus unavailable inventory, one-snapshot
catalog projection, native Basalt identity and safe estimates, and exact
resident/warm identity checks that reject cold or unverified mismatches. No
model was loaded or deleted, and the fixtures do not establish the installed
catalog's current contents or route inference success.

## Model management deletion safety contracts (LAH-531)

`python -B -m pytest -q -n 0 --tb=short tests/test_http_models_management.py`
passed **4/4** in 1.72 seconds on stable `HEAD 0b444af5`. Mocked provider cases
verify configured-endpoint listing, refusal to delete a resident model, exact
name matching for a verified nonresident deletion, and retryable refusal while
inference admission remains active. All provider HTTP calls were intercepted;
no installed model was deleted or provider contacted.

## Managed Qwen3.5 4B artifact and worker availability (LAH-532)

Current `config.runtime.toml` selects `qwen3.5:4b-q4_K_M` for high-profile
preprocessing. Source registers `Qwen3.5-4B-Q4_K_M.gguf` as a managed GGUF
asset, separate from Ollama tags. The canonical file exists at
`C:/AI/models/local-ai-hub/preprocessing/Qwen3.5-4B-Q4_K_M.gguf`, size
3,032,091,584 bytes; its SHA-256
`217002fa8008ef4fc6d548353a3aebef055a96e6ff8e0e2c0953ef8254a89c14` matches
the source manifest. A same-name, same-size file also exists under
`C:/AI/models/research/small-profile-models`; byte identity was not checked.
Read-only Ollama inventory has no 4B tag, which is expected for this managed
llama.cpp route. No process listened on managed CUDA port 12441 or iGPU port
12439 at the check. No download, worker start or inference was performed;
artifact availability is proven, active preprocessing execution is not.

## Follow-up refresh of Loaded models

A later read-only refresh in the installed native desktop reported
`gemma4:12b-it-q4_K_M` as resident in Ollama: 1.06 GiB resident, 1.06 GiB GPU
memory, context 8192 tokens. This later observation supersedes the earlier
empty-list snapshot for current state. It proves one loaded GPU-resident model,
not Qwen3.5 4B preprocessing or its GPU route.

## Historical preprocessing-CUDA server log evidence (LAH-533)

The installed state log `llama.cpp-preprocessing-cuda.log` (17,781,865 bytes,
last modified 2026-12-26 23:12:26 local) ends with a completed llama.cpp slot:
323 prompt tokens, 291 generated tokens, 2,172.90 ms total, `truncated=0`.
This establishes that a preprocessing-CUDA log captured a completed generation
at that time. The log tail does not identify the model digest or request; it
cannot prove this was the pinned Qwen3.5 4B asset. At the separate current
socket/PID snapshot, ports 12439 and 12441 had no listener and the CUDA PID
marker was absent. Historical generation is not current worker readiness or
route acceptance.

## Managed preprocessing model and route selection contracts (LAH-534)

At `HEAD e82ae954`, 14 selected cases from
`tests/test_llama_cpp_runtime.py` passed (101 unrelated cases deselected), and
`tests/test_managed_routes.py` passed **5/5**. Coverage checks that managed
preprocessing uses its own runtime, does not claim Ollama ownership, hashes
assets once across presets and roles, requires separate model-download consent,
rejects ambiguous/retired managed defaults and keeps multiple CUDA routes
distinct. These are isolated source fixtures; no model provision, server start
or inference occurred.

## Managed low-profile Gemma E2B artifact identity (LAH-535)

The documented `gemma4:e2b-it-qat-q4_0` low/integrated preprocessing asset is
present at `C:/AI/models/research/small-profile-models/gemma-4-E2B_q4_0-it.gguf`,
size 3,349,516,256 bytes. Its SHA-256
`fa401b55b07ee70a54c6dae3903c783a6e65064312529ea57175cb5f8dec6634` matches
the pinned source manifest. Other searched managed preprocessing roots did not
contain this exact filename. This verifies asset identity only; no CPU/iGPU
worker, actual fallback, or inference was exercised.

## Native background residency test fixture reconciliation (LAH-536)

The first current run of `tests/unit/test_background_gpu_result_integrity.py`
and `tests/unit/test_background_gpu_idle_release.py` found 2 failures among 88
cases: the positive iGPU opaque-residency fixture reported only `loaded`, while
production code correctly required observed SYCL memory placement. The source
fail-closed check was preserved. The fixture now supplies measured `SYCL0`
device placement for the positive case and adds `igpu_unverified` cases that
must be rejected. Focused parameterized cases passed **20/20**; both complete
modules then passed **90/90** in 1.62 seconds on `HEAD e82ae954`. No real GPU or
worker was used.

## Model-task feature gates preserve deterministic diff review (LAH-537)

The first run of the agent-routing, default-dispatch and evaluation-route
selection cohort found one contradictory test expectation: `review_diff` was
asserted both discoverable with semantic/code-generation features disabled and
hidden when model tasks were disabled. Source explicitly treats AST diff review
as model-independent and keeps it available while model-backed actions are
hidden. The stale test was renamed and corrected; source behavior was unchanged.
The three modules then passed **13/13** in 1.48 seconds on `HEAD e82ae954`.

## Managed runtime revalidation on updated shared worktree (LAH-538)

After HEAD advanced to `1f6571e2` and shared WIP appeared in
`src/local_ai_hub/llama_cpp_runtime.py` and `tests/test_llama_cpp_runtime.py`,
the same focused runtime selection passed **14/14 selected** (108 deselected)
in 2.56 seconds, and `tests/test_managed_routes.py` passed **5/5** in 0.94
seconds. The selection includes provisioning-consent, managed preprocessing
identity, one-hash reuse and SYCL qualification cases. Results apply to that
observed dirty worktree, not a clean commit. No model was provisioned, worker
started or inference executed.

## Live operations inventory budget and partial-scope behavior (LAH-539)

Read-only `local_ai_coord(action="operations_inventory")` calls returned
`work_orders` known_total=0 (request `req_f35ef1c95910`) and `swarms`
known_total=0 (request `req_bfaec008c064`). Both reported `total_complete=false`
and `complete=false`; their scope covered 64 registered and checked roots, with
6 unavailable and `partial=true`. Treat zero as known observed items, not a
complete production-wide total. The first async-jobs page at a 700-token
response budget was rejected because one complete entry exceeded the budget.
A narrower `limit=1` request at 2400 tokens succeeded (`req_67e91a0bfc03`),
reported known_total=102 with incomplete scope, and exposed first item
`f4bfc0b69dd94a6d96ae4aba2d51c6fc` in `outcome_unknown` for `review_diff`.
That entry was not polled or retried. This verifies live read routes and the
budget response; it does not establish exact global totals or settle the job.

## Live plan catalog bounded page (LAH-540)

A read-only `local_ai_coord(action="plan_catalog", limit=1, offset=0)` request
succeeded (`req_fa1f0e984fc5`). Installed route returned metadata only, one
checked root, `next_root_offset=1`, registry revision
`4e7fd3d18e1c2b87a0b78441a72d44f71e63744b06cb25cd0acb8970968ef8bc`, and a
loaded project with no plans. A continuation using `offset=1` and
`state_revision` equal to that returned registry revision succeeded
(`req_9d2c93baacd0`), returned one loaded root with one active plan and
`next_root_offset=2`. The first continuation attempt used `root_offset` and was
rejected with terminal 400; live action arguments require `offset`. This
confirms two bounded pages and revision-fenced continuation on the live route.
The remaining 62 registered roots were not traversed; this is not full catalog
coverage or desktop-rendered UI evidence.

## Managed runtime regression slice on current source (LAH-541)

At `HEAD 1e1e568d`, focused Python checks passed: **14 passed, 104 deselected,
36 subtests passed** for managed preprocessing identity and one-hash reuse,
SYCL qualification including truncated inventory rejection, explicit download
consent, and runner-option handling. Two additional focused checks passed for
unknown Windows commit-budget direct-I/O selection and bounded provision
process output (**2/2**). The runtime and tests were clean in the worktree and
unchanged between the preceding runtime commit `6a63ed47` and this HEAD.
No model was provisioned, worker started, or inference run. This confirms
isolated source behavior only; live preprocessing execution and physical
placement remain unverified.

## Native provider catalog and fallback-policy cohort (LAH-542)

A single read-only `GET http://127.0.0.1:11434/api/tags` returned 14 Ollama
entries. It includes `minicpm5:15b-a2.5b-q4-k-m` with digest
`e39397b489201415d6161ce853674d83f30cb78fa39d3a461f387a9d3c04b026`, plus
Qwen3.5 2B and 9B tags. It has no Qwen3.5 4B Ollama tag. Workspace
`config.runtime.toml` (Hub source SHA-256
`72eeb62f881794196d832875a528e9bf7f40f5c806c8721dba2768841dcb417c`) selects
Qwen3.5 4B for high-profile preprocessing via the managed GGUF route, and
selects `basalt:qwen4-35b-a3b-stq3` for heavy/general/reasoning/OpenCode roles.
The Ollama tag list therefore does not establish
availability of either managed Qwen4B execution or the missing STQ3 pack. The
provider still lists Qwen2.5 Coder 7B and 14B tags; catalog presence alone does
not establish Hub route selection or qualification.

`tests/test_model_fallback_scope.py`,
`tests/unit/test_configured_model_fallbacks.py`, and
`tests/unit/test_native_fallback_transport.py` passed **85/85** in 4.41 seconds
on `HEAD 1d9a0405`; these source and test paths remained unchanged through
`HEAD 84953d21`. These isolate fallback scope and transport contracts; they do
not prove successful live fallback inference. No provider model was loaded,
downloaded, or removed.

## Active endpoint-audit deployment gate (LAH-543)

The live existing plan `plan_3a1fdfc49ddf`, task
`task_endpoint_reliability_audit`, remains `in_progress` on `master` at
`84953d213687ffb0e101ddbfbc5c5d1b1839a45a` (Hub request `req_f7e05d1154ee`,
plan revision `c1069b1af65bebce4effc7a5c8a5b2eea2b73fa5129ea266cb1e2d1732559149`).
Its blocker states installed Hub service is stale against source, with an
endpoint returning 404, and setup requires a clean expected-revision checkout;
the plan records 1,149 modified and 459 untracked paths. No install or restart
was attempted. Direct Ollama `/api/tags` success recorded above is provider
evidence only; it does not clear this Hub deployment gate or prove installed
Hub HTTP integration.

## Source Hub tags/placement HTTP and desktop IPC cohort (LAH-544)

On the current source candidates, the `/api/tags` and `/api/ps` handler uses
the Ollama compatibility projections and returns 503 when the tag projection
is incomplete. The isolated desktop HTTP/IPC route test
`test_desktop_ollama_management_through_real_http_and_ipc` plus execution
identity, compatibility projection and inventory completeness modules passed
**89/89** in 17.11 seconds. The candidate files were unchanged from
`HEAD c2654627` through `HEAD 1f2af01e`. This exercises source HTTP and IPC
against local protocol fixtures; it does not clear the installed-service 404,
render the UI, or prove live resident identity/inference.

## Prewarm fallback rejects malformed truthy config (LAH-545)

After commit `275d7921` changed prewarm route eligibility from Python truthiness
to strict `is True`, the malformed string `fallback_to_ollama="false"` negative
case and the explicit fallback-enabled positive case passed **2/2** in 1.51
seconds on `HEAD 0f89e726`. The malformed value now cannot silently enable
prewarm fallback. This validates the source gate with fixtures; no model was
prewarmed or loaded.

## Native desktop global catalog and operations UI tests (LAH-546)

Serial targeted Cargo cohorts passed on desktop source unchanged from
`HEAD 0f89e726` through `HEAD f82ae01d`: `global_scope::tests::` passed **7/7**
and `global_operations::tests::` passed **7/7**. They exercise catalog and
operations rendering, owner-scoped open actions, partial/incomplete scope,
and revision-fenced continuation. This is native Rust UI logic under tests,
not an installed desktop session or live Hub response. Cargo emitted seven
existing warnings in `retrieval_review.rs` and `ui_visual_review.rs`: four
deprecated `egui::Id::new` uses, one unnecessary `mut`, one unused variable,
and one overwritten assignment. No warning affected these 14 results.

## Owned agent policy refresh fixture tests (LAH-547)

New `tests/test_agent_policy_refresh.py` passed **12** with **2 skipped** in
4.67 seconds at `HEAD f82ae01d`. The skipped cases require Windows symlink
privilege (`WinError 1314`); this account lacks it. The suite's installed
fixture creates Hub and host roots under pytest `tmp_path`, so this did not
refresh the actual installed clients. The source documents that refresh does
not alter MCP, hooks, plugin caches, installed skills, service, or runtime
configuration. Live refresh across installed hosts remains unverified.

## Live `hubctl refresh-policy` all-agent dry run (LAH-548)

Ran `.venv/Scripts/python.exe -B tools/hubctl.py refresh-policy --all-agents
--dry-run --json` against the local installation. CLI returned exit 0,
`success=true`, `complete=true`, `applied=false`, and both
`runtime_changed=false` and `mcp_or_plugin_changed=false`, with five target
records. This verifies live client discovery/planning without applying policy.
It does not prove that written policy is adopted by any client or that client
reload/restart behavior works.

## Desktop MCP client adoption observability rendering (LAH-549)

`cargo test --manifest-path desktop/Cargo.toml observability_details::tests::mcp_client -- --test-threads=1`
passed **2/2** in 0.21 seconds (50.48-second incremental compile) at
`HEAD 2301bc2a`. The checks cover seven-day and 30-day counts, attribution
classes, unknown/partial values, action-detail truncation, and consent gating
in the rendered UI. Input is synthetic. No live client attribution was
verified, and the same seven unrelated Rust warnings remain.

## Exact static preprocessing model identities by profile (LAH-550)

One-off source execution showed static `profile_overrides` map `cpu`,
`integrated`, and `low` to `gemma4:e2b-it-qat-q4_0`; `balanced`, `medium`,
`high`, and `max` map to `qwen3.5:4b-q4_K_M`. Tightened
`test_hardware_profiles_use_direct_preprocessing_by_default` to assert that
exact map rather than accept either model for every profile. That regression
plus the hardware-capacity adaptive selection matrix passed **12/12** in 1.04
seconds. `hardware.py` and `test_config_hardware.py` stayed unchanged from
`HEAD ba5cdf09` through `HEAD 275fedc9`; the tightened test is a local working
tree change. No model was loaded or measured; this verifies configured routing
identity, not performance or quality.

## Managed project agent guidance idempotence (LAH-551)

`tests/unit/test_instruction_engine.py` passed **16/16** in 0.78 seconds at
`HEAD 275fedc9`. The fixture cohort checks adapter round-trip and repeated
injection/removal idempotence, preservation of user bytes, malformed-marker
fail-closed behavior, and no project-file operations for system-prompt-only
adapters. Tests use temporary paths; installed client guidance was not
modified. This verifies source contract, not adoption by installed clients.

## Codex plugin cache candidate verification (LAH-552)

`tests/test_provider_generation_cache.py` passed **23/23** in 4.95 seconds
against candidates unchanged from commit `214cefa2` through `HEAD 275fedc9`.
Fixture cases verify that newer, mismatched, or uncomparable plugin caches are
preserved and reported as unverified, including a concurrent newer candidate
appearing during refresh. Test homes and plugin caches are temporary; no real
Codex cache was refreshed. This proves safe source behavior, not which cache a
running Codex process has activated.

## Read-only installed-agent configuration check (LAH-553)

Ran `.venv/Scripts/python.exe -B tools/verify_agent_handshake.py` with no probe
flags. It reported Codex and Claude Code as `STALE_PLUGIN_CACHE`; Antigravity,
Gemini CLI, Cursor, Windsurf, Devin Local, Copilot, and OpenCode had a
configured route or present manifest. The tool explicitly labels this a
configuration check, not a live handshake; Hub readiness and MCP probes were
skipped. No client cache or policy was changed. The Codex/Claude cache findings
remain unresolved pending a safe install/update window.

## Bounded all-project metadata and operations previews (LAH-554)

At `HEAD f0c6ab6edb7dda95a13ed3ca27559c972219b1ad`, the focused Python cohort
for cached Git observations, incident metadata, physical lease previews,
project-config metadata, recorded task boards and events, registered process
metadata, and session briefing scope passed **22/22 runnable tests**; one
incident-preview case was skipped because synthetic directory symlinks are
unavailable (`WinError 1314`). Runtime was 15.00 seconds. The cases check
bounded metadata reads, exact-root/individual-task scoping, incomplete versus
empty states, and that previews do not trigger current Git probes, settings
loads, RAG, editor actions, source verification, or plan-body scans. These are
isolated `tmp_path` source tests. They do not prove live all-project data
completeness, desktop rendering, or behavior of the installed Hub. The earlier
bounded `plan_catalog` call traversed only two catalog pages; 62 registered
roots remained untraversed, so whole-install coverage is still unknown.

## Current-head desktop catalog and operations UI logic (LAH-555)

On unchanged source at `HEAD f0c6ab6edb7dda95a13ed3ca27559c972219b1ad`,
`cargo test --manifest-path desktop/Cargo.toml global_scope::tests:: --
--test-threads=1` passed **7/7**, and the matching `global_operations::tests::`
filter passed **7/7**. The first run compiled in 47.32 seconds; the second
reused that build and completed in 0.43 seconds. Cases cover page scope and
counts, owner-fenced continuation, previous-page retention on refresh failure,
project/catalog rendering and open actions, partial/incomplete inventory
labels, and operation cursor validation. Cargo emitted seven warnings in
`retrieval_review.rs` and `ui_visual_review.rs`. These are Rust UI-logic tests
with test state; they do not prove installed desktop rendering or live Hub
catalog/operations behavior.

## Completion route and fallback regression on current source (LAH-556)

After the strict provider route-switch change, the same focused routing cohort
passed **84/84** in 1.44 seconds at `HEAD f0c6ab6edb7dda95a13ed3ca27559c972219b1ad`:
`tests/test_completion_model_routing.py`,
`tests/test_execution_route_preference.py`, and
`tests/test_model_fallback_scope.py`. Fixtures cover completion limits and
validation, measured-quality route preference, confirmed non-start fallback,
contradictory failure rejection, task-scope preservation, and explicit custom
model handling. No inference ran; this still does not prove that the configured
Basalt STQ3 artifact exists, loads, or succeeds on the installed host.

## Managed model hash verification lifecycle (LAH-557)

At `HEAD f0c6ab6edb7dda95a13ed3ca27559c972219b1ad`,
`tests/unit/test_model_hash_switch_lifecycle.py` passed **3/3** in 2.19 seconds.
It checks that concurrent verification shares one hash, repeated use within
one process avoids rehashing unchanged weights but detects replacement, and a
fresh process rebuilds its own hash proof. All weights are temporary fixtures;
this does not measure large-model hashing cost or prove that the installed
Hub has verified its current model files. One compact live readiness read
returned Hub `status_code=200` and Ollama online with `active_model=null`;
VRAM telemetry was still stale/sample-pending, so no inference or device
placement is established.

## Live bounded assist admission check (LAH-558)

One schema-correct, single-call `local_ai_task(action="assist")` smoke request
reached model preparation and returned HTTP **409**: `vram_budget_after_unload`,
with `terminal=true`, `retryable=false`, and `operation_not_started=true`
(`req_bd718dd71489`). The earlier readiness response said VRAM pressure was
nominal, but its telemetry was stale/sample-pending. No model call or inference
started, and no native provider fallback was attempted because it would bypass
the Hub's rejected admission. This is a real runtime limitation, not evidence
that the requested model or route works. Three preceding request-shape checks
were rejected before dispatch (400) while resolving the action's required
`purpose`, `task_kind`, and classification labels; they caused no model work.

## Live provider model catalog and resident projection (LAH-559)

Read-only Ollama `GET /api/tags` returned **14** tags. It includes the routed
`minicpm5:15b-a2.5b-q4-k-m` (9.12 GB); no `qwen3.5:4b` tag appeared. This
catalog does not enumerate the separately managed GGUF store or Basalt packs.
`GET /api/ps` returned one resident `gemma4:12b-it-q4_K_M` runner with
`size_vram=1,140,819,228` bytes and `runner=llamacpp`, while the nearby Hub
status read returned `active_model=null`. The calls do not establish which
owner loaded that resident or whether both fields represent the same identity;
status telemetry was stale. No model was loaded, unloaded, or pulled. Runtime
correlation and truthful desktop residency display remain open.

## Shared-worktree provider catalog identity projection (LAH-560)

At `HEAD 77f8f01d`, with the current shared working-tree changes present,
`tests/unit/test_catalog_identity_projection.py` passed **2/2** in 1.72 seconds.
The source and test are uncommitted shared WIP; this run provides fixture
evidence only and does not establish live provider-to-Hub resident identity.
No source or test edits were made during this check.

## Native GPU admission cross-check (LAH-561)

After the Hub returned terminal `vram_budget_after_unload`, one read-only
`nvidia-smi` sample showed the RTX 5070 Ti at **8,893 MiB used / 7,103 MiB
free** of 16,303 MiB, with 73% utilization. The selected MiniCPM5 Ollama tag
reports 9,115,884,085 bytes on disk, larger than the sampled free VRAM before
runtime overhead. The admission refusal is consistent with current capacity
pressure; it is not proof of a routing defect. Windows WDDM process-level
memory attribution returned `[N/A]`, so the consuming workloads remain
unidentified. No process or model was stopped or unloaded.

## Shared-worktree preprocessing and inventory guards (LAH-562)

At `HEAD 77f8f01d`, `tests/test_mcp_preprocess_projects.py` passed **7/7** in
9.73 seconds after adding a single-row oversized project case. The regression
checks summary compaction, root/status/phase retention, and the 1200-token wire
limit; the existing continuation case still passes. The source change is
uncommitted shared WIP and has not been applied to the installed Hub.
`tests/unit/test_features_hardening_wave19.py -k preprocessing_feature_gate`
passed **4/4** in 1.81 seconds for malformed opt-out values. The full file run
had **1 failure, 5 passes**: its existing profile-catalog expectation includes
two arbitrary profile names and fails independently of the new boolean gate.
Neither fixture cohort proves live desktop or runtime behavior.

## Installed desktop process identity (LAH-563)

Read-only Windows process inspection found PID 69900 with window title
`Local AI Hub` and nonzero main window handle 2239044. Its executable was
`%USERPROFILE%/.local-ai-hub/bin/desktop/8.2.1/local-ai-hub-desktop.exe`,
20,329,984 bytes, SHA-256
`C7D8B979E5EB453F68B89EE096E6A72C17EBDE2DF16296B2F6B66BA4C8298B98`.
The file timestamp was 2026-12-26 23:29:31 UTC. This establishes process and
window identity only. No UI interaction or visual rendering was inspected, and
no build provenance links this installed executable to the current source.

## Feature gate regression on committed source (LAH-564)

At `HEAD 0fb9a5e6`, the entire
`tests/unit/test_features_hardening_wave19.py` passed **6/6** in 1.58 seconds.
Commit `4090c214` updated the profile-catalog expectation and explicit
preprocessing switch handling. This resolves the earlier fixture failure in
LAH-562 on the committed candidate. It does not establish live preprocessing
or installed service behavior.

## Live task routing response (LAH-565)

A bounded `local_ai_task(action="route", task="Summarize a short text")`
returned `success=true`, `routed=false` (`req_3017299877d7`). The request
completed at the routing surface. No model execution or downstream task result
was established. An earlier request with an unsupported `task_kind` returned
terminal 400 before dispatch.

With explicit two-line `context` and task `Find the port`, the live route
returned `routed=true`, `deterministic_selector_sufficient=true`,
`local_selector_used=false`, and an input line-range citation
(`req_f2b2237a4ac9`). The 22-token input was retained without reduction.
This verifies the small deterministic route, not model-based selection.

## Search path hints HTTP fixture recovery (LAH-566)

The focused path-hint cohort initially had 6 passes and 2 failures. Both HTTP
fixtures supplied relative root `repo`, which the current authorization gate
rejected with `invalid_root` before reaching `repo_search`. Updated those
fixtures to use absolute temporary roots. The same two-module cohort then
passed **8/8** in 9.26 seconds. This verifies HTTP forwarding in fixtures.
Public `path` on MCP search becomes a ranking hint, according to
`repo_tools_workspace.py`, and does not guarantee strict search scope.
The low-level search method supports a separate strict `path` parameter.

## Client search hints (LAH-567)

The focused `test_client_path_hints.py` and `test_client_sdk_routes.py` selection
with `-k 'path_hint or search'` passed **9/9** in 7.56 seconds, with 54 deselected.
This covers client request construction in fixtures. Together with LAH-566 it
covers client serialization and HTTP forwarding in isolation. It does not
establish that a running installed client receives the same search results.

## Client SDK uncertainty and evidence fixtures (LAH-568)

The remaining SDK routes initially returned **50 passes and 4 failures** in
184.16 seconds. Three assertions expected `terminal=true` after an unknown
backend outcome. The actual response retained `outcome_unknown=true` and
`retryable=false` with `terminal=false`, which prevents unsafe native fallback
while physical execution is unsettled. Updated those assertions to require
that behavior. The fourth failure was a fixture missing the HTTP handler's
`authorization_config` keyword for evidence lookup. Updated its signature.
The four affected cases then passed **4/4** in 18.72 seconds. A concurrent
commit had incorporated the temporary terminal override in
`service_code_assist.py`; the working tree now removes that override so unknown
outcomes cannot be marked terminal by this layer. The full SDK selection was
not rerun after these edits.

## Live semantic retrieval under resource pressure (LAH-569)

One bounded `local_ai_rag(action="search", top_k=2)` against the repository
returned `success=true` with two results (`req_207e39884c25`). The query asked
when a failed model request may safely fall back after dispatch. The returned
snippets did not directly answer that question. The response reported
`degraded=true`, `fully_indexed=false`, `reindex_required=true`,
`reindex_scheduled=true`, `reranked=false`, and reranker status `gpu_reserved`.
It also reported `source_read_uncertain` and `heuristic_rerank` fallbacks.
This verifies a degraded live response. Retrieval relevance and qualified
reranking remain unverified. No explicit index or model operation was issued.

## Completion fails closed on unsettled execution (LAH-570)

`tests/unit/test_code_completion_shared.py` now passes **12/12** in 0.94 seconds.
The new cases inject contradictory `terminal=true` and `retryable=true` with
unknown outcome, unconfirmed cleanup, or in-progress execution. Completion
preserves the uncertainty and sets both flags false. This prevents a caller
from treating an unsettled execution as eligible for fallback. The cancellation
fixture also needed a configured model to reach generation. These are isolated
source tests; installed completion behavior remains unverified.

The RAG heuristic test passed 1/1. Its source confirms `fallback_used` refers
to lexical fallback in this response, while reranker fallback is recorded in
`fallbacks`, `reranked` and `component_status.reranker`.

## Completion uncertainty through HTTP and SDK (LAH-571)

The three `test_client_sdk_routes.py` cases selected by
`-k 'preserves_uncertain_backend_failure or reports_repetition_with_unknown_gpu_outcome'`
passed **3/3** in 8.87 seconds with the LAH-570 source change. These use a real
local HTTP server and SDK client with a simulated backend. They verify the
uncertainty flags survive serialization. No physical model was invoked.

## Admission diagnostics and live resource change (LAH-572)

`hubctl doctor --no-auto-start --json` returned five OK checks, including
llama.cpp server online on `CUDA0` and 1,362 / 16,303 MB GPU usage
(`req_c6aecb76f011`). One new bounded assist request after this resource change
still returned `vram_budget_after_unload` with `operation_not_started=true`
(`req_a94fee7502a6`). The doctor snapshot and admission decision can use
different budgets, so free device memory alone does not explain the rejection.
The source now preserves nonnegative integer budget, available, and required
VRAM byte counts in `last_admission_vram_*` fields of generation failures.
`test_model_admission_wire_summary.py` passed **1/1** in 0.94 seconds with a
simulated rejection. The installed service has not been updated, so the actual
rejected byte counts remain unknown.

## Admission fields in compact MCP responses (LAH-573)

The assist response projector now retains the three `last_admission_vram_*`
fields and the response budget protects them. A focused test through the MCP
task handler with a mocked HTTP response and real compact projection passed
**1/1** in 3.31 seconds. The test does not exercise the installed service or
the complete transport boundary.

## HTTP admission error mapping (LAH-574)

The admission summary test also passed the generated failure through
`_api_result_http_response` and verified all three byte counts remain in the
error body. **1/1** passed in 1.16 seconds. This checks HTTP response mapping,
with a simulated admission rejection. A socket-level request was not made.

## Live deterministic assist success (LAH-575)

`local_ai_task(action="assist", task_kind="classify")` classified
`17 × 19 = 323` with labels `correct` and `incorrect`. The live response
returned `success=true`, `complete=true`, label `correct`, the original source
span, and `verification.method=integer_arithmetic` with `model_calls=0`
(`req_524cb77d4eb4`). This proves the installed deterministic classification
path. It does not prove model-backed classification or summarization.

The negative case `17 × 19 = 324` returned `incorrect` with the original
span and zero model calls (`req_8ea5e59d8560`).

## Bounded affected-tests response (LAH-576)

The live `affected_tests` call for `service_generation.py` returned only
`success=true, truncated=true` at a 1,100-token budget (`req_33824abb7162`).
The source now caps the test and incompatible-test lists at eight entries,
reports omitted counts, marks the selection incomplete, and removes the
suggested command when either list is cut. Two isolated projection tests passed
in 0.63 seconds. The installed Hub and full wire budget behavior remain
unverified for this change.

## Full affected-tests projection option (LAH-578)

The eight-path projection applies to compact responses. Explicit `standard`,
`dense`, and `debug` profiles retain the full selection before the normal
wire budget is applied. The MCP handler fixture verifies both compact and
standard responses. The focused suite passed **3/3** in 7.80 seconds.
Large full responses can still reach the configured wire budget.

## Affected-tests MCP HTTP wire (LAH-580)

A separate loopback MCP HTTP server returned the compact selection under a
1,100-token budget. Its upstream Hub response was simulated. The socket-level
check preserved eight paths, the omitted count of four, the incomplete flag,
and removal of the suggested command. `tests/test_affected_tests_mcp_wire.py`
passed 1/1 in 13.73 seconds. This does not verify the installed Hub or the real
upstream selection algorithm.

## Live inventory scope (LAH-581)

Read-only `operations_inventory` calls for async jobs, work orders and swarms
returned successfully (`req_b45d8649b110`, `req_1c023461378b`,
`req_af1dd59fb67b`). The registry contained 64 roots, with six unavailable.
All three responses had `complete=false` and `total=null`. Zero known work
orders or swarms therefore does not establish a global zero. The first
`plan_catalog` page returned 20 roots and `partial=true`; the full catalog and
native desktop interaction remain unverified.

Catalog continuation follow-up. With the same registry revision, continuation
pages reached `next_root_offset=null` (`req_a0580d4e241b`,
`req_1b790b36912c`, `req_0b07eb86fd5b`, `req_f60070e69e7f`). Six roots
were unavailable across those pages. This verifies pagination to the end of
the registered snapshot, with unavailable projects still uninspected.

## Real Hub affected-tests fallback (LAH-582)

`tests/test_affected_tests_hub_integration.py` passed 1/1 in 15.76 seconds.
A temporary Hub and MCP HTTP server processed a real request against a small
fixture. With code indexing disabled, the response included both test files,
`selection_fallback=complete_test_matrix`, `selection_complete=false` and
`selection_uncertain=true`. The first run exposed an overly strict test
expectation about excluding unrelated tests. The corrected test verifies the
conservative fallback. Indexed selection and installed deployment remain
unverified by this test.

## Indexed test candidates and freshness (LAH-583)

The affected-tests service requested an impact result without freshness
verification, although its completeness gate required verified freshness.
The index deliberately does not assert global dependency-graph completeness.
The service now verifies bounded candidate content and exposes current
`indexed_test_candidates` as advisory paths while retaining the conservative
full matrix and incomplete selection status. A real temporary Hub and MCP HTTP
integration test covers an indexed caller and a subsequently modified stale
caller. It passed 1/1 in 13.27 seconds. The focused affected-tests regression
selection passed 41/41 in 11.73 seconds. This does not establish a complete
global graph or deployed behavior.

## Effective model routing audit (LAH-584)

`python -B tools/audit_model_routes.py --verify-receipts` succeeded against
the checkout's default effective configuration. No configured role or four
foreground examples selected a host-retired model. The STQ3 pack, executable,
Python and identity receipt were present at the configured paths. The receipt's
stat and pinned digest fields matched. The audit explicitly reported
`identity_verified=false` and `runtime_verified=false`; it did not hash the
weights or run inference. The earlier missing-pack observation is therefore
no longer true for this checkout's effective paths. Preprocessing files matched
size only. The standalone runtime overlay failed config validation when passed
as a complete `--config`; the default merged configuration succeeded.

The focused model routing, retirement, pull guard and hash lifecycle tests
passed 68/68 in 3.24 seconds. These include synthetic weights and mocked provider
calls. No models were downloaded or loaded for this audit. The additional route-audit,
project-profile and empty-route regression selection passed 21/21 in 2.05 seconds.

## Running process identity boundary (LAH-585)

The live brief status returned version 8.2.1, high profile, nominal VRAM and
`active_model=null` (`req_a0504b3b2b6f`). It does not expose the effective
role mapping. The running MCP Python processes started 2026-12-25 10:01 UTC
and HTTP Python processes 2026-12-26 22:36 UTC. The working-tree repository
projection and affected-tests service files were modified on 2026-12-27.
Process start times precede those edits, so the live status cannot establish
that the new code is loaded. Lazy imports or other reload mechanisms were not
verified. No service restart or deployment was performed.

A live affected-tests request for `service_affected_tests.py` returned only
`success=true, truncated=true` at 1,100 tokens (`req_8d0c2d7207d1`). The new
isolated Hub/MCP integration fixture was expanded to 15 test files. At the same
budget it returned eight paths and an omitted count of seven, with incomplete
selection. The indexed and stale-candidate checks also passed. The focused
integration test passed 1/1 in 9.30 seconds. This does not verify the installed
service after a rollout.

## Accelerator availability in the Hub environment (LAH-586)

The checkout's `.venv` reported no NPU, no OpenVINO or ONNX Runtime, and an
RTX 5070 Ti. Effective embedding and reranker candidates were CUDA then CPU.
A separate PyTorch probe in that environment reported `2.11.0+cu128`, CUDA
available, one device, RTX 5070 Ti. This checks driver availability without
loading any model. The global Python environment differed, with OpenVINO
installed and reporting a GPU, so its result cannot establish Hub availability.
Actual placement and quality of the fine-tuned embedding/reranker remain
unverified. No packages or model weights were changed.

Historical CPU preprocessing evidence in
`C:/AI/benchmarks/preprocessing-cascade-20261224/manual-criteria-adjudication.json`
records 12/12 completed for the Gemma E2B, LFM26 and Granite Tiny variants.
Their safe-full scores were 9/12, 3/12 and 3/12, with explicit criteria
34/35, 24/35 and 26/35 respectively. The 12-fixture precise-Qwen4 row
recorded 9/12 and 31/35. These are historical adjudications; equal fixture
counts alone do not prove matched inputs or current runtime placement. No
small profile was promoted on this evidence.

## Basalt identity and native fallback regressions (LAH-587)

The focused Basalt identity, change identity, switching and native loopback
selection passed 21/21 in 5.90 seconds. The switching fixture forbids file
opens and hashing during repeated role switches, then verifies that replacement
invalidates only the changed pack. The native fallback, client startup and
policy selection also passed 27/27 in 6.59 seconds. Loopback tests distinguish
connection refusal from a response lost after dispatch. No real Basalt
inference or installed-client restart was performed.

## Batch service and MCP projection (LAH-588)

The batch service selection passed 15/15 in 3.98 seconds. A new focused
MCP projection test passed 1/1 in 6.25 seconds. It runs the real batch
service with a synthetic delegate and checks that duplicate IDs are rejected
before dispatch and that results retain input order after model grouping.
The HTTP client boundary and inference were simulated in this test.

## RAG reindex target lifecycle (LAH-589)

A focused test used real temporary SQLite storage and synthetic embeddings.
Search persisted the new space target without claiming a worker was scheduled.
`paths_needing_reindex` selected both stale files. Explicitly indexing one file
retained the target, and indexing the second promoted the new space and cleared
the target. The test passed 1/1 in 1.54 seconds. This proves consumption by
indexing, not automatic scheduling of an idle project or real model inference.

The lifecycle fixture also checks that a failed embedding leaves both stale
paths and the target intact. All five new focused test files passed together
in the Hub `.venv` with 7/7 tests in 15.22 seconds. Ruff passed for those files
and the affected-tests service. The global Python did not have Ruff installed.

## MCP search path semantics (LAH-590)

A focused projection test passed 1/1 in the Hub environment. The MCP
`search` path is forwarded as a `repository_search` hint, not a strict file
filter. A live search may therefore return other paths. The test verifies
forwarding only and does not establish ranking or strict scoping. Use an exact
source slice when a single file is required. The source MCP description builder
now explicitly states this distinction. A fresh source-process inspection
confirmed the hint appears in the registered tool description. The running
installed MCP process was not updated.

## Literal CamelCase search (LAH-591)

A live lexical request for `ProcessModelVerificationCache` returned an
unrelated README excerpt with `source_verified=false` (`req_2af54138b868`).
The source search tokenizer split CamelCase identifiers into broad terms.
It now preserves a standalone code identifier as a literal anchor. A temporary
repository fixture verifies the exact symbol is returned and unrelated prose
is excluded, while ordinary multiword search still works. The focused literal
and endpoint regression selection passed 19/19 in 2.58 seconds in `.venv`.
The installed service has not loaded this change. A second fixture exercised
MCP projection with the real lexical service and a simulated HTTP boundary.
Both new symbol-search tests passed in 4.16 seconds. A source-process search
of the actual checkout returned three snippets containing the literal symbol;
the result was truncated and included documentation mentions. This verifies
literal matching, not declaration-first ranking or complete coverage. The
isolated Hub and MCP HTTP integration fixture also passed a lexical search
with a CamelCase symbol, checking that the source file was returned and an
unrelated README was excluded. The integration test passed 1/1 in 6.84 seconds.

## Installed preprocessing queue scope (LAH-592)

The live single-project status (`req_89fcf8b8ded7`) reported this checkout
waiting in the RAG phase, with zero project-scoped running slots and a
waiting-for-slot diagnostic. A read-only SQLite snapshot of the installed
preprocessing database showed 9 `running/serena_optional`, 3
`waiting/inventory`, 43 `waiting/rag`, 8 paused `error/rag` and 1 complete
project. The nine running rows had been updated within approximately 5 seconds
of the observation. The checkout row was unpaused, with no retry delay or
last error. These are stored scheduler states, not proof of nine live worker
handles or successful completion. No rows were changed. The
broader focused search regression selection passed 77 tests with 2 skipped
because directory symlinks were unavailable, in 35.65 seconds.

## RAG reindex request observability (LAH-579)

Source inspection found that search persisted a reindex target in SQLite
metadata and reported `reindex_scheduled=true` without creating or confirming a
worker. The response now reports `reindex_requested=true` after successful
persistence and leaves `reindex_scheduled=false`. Maintenance can consume the
stored target later. MCP search explicitly retains the fields. Two focused
stale-space and partial-space tests passed in 1.24 seconds. No live reindex was
started by this change, and the installed Hub has not adopted it.

## Affected-tests MCP projection integration (LAH-577)

The focused projection suite passed **3/3** in 3.34 seconds. The added case
calls the MCP repository handler with a mocked HTTP response and checks that
eight paths, the omitted count, and the incomplete selection survive compact
projection. This does not establish behavior at the installed Hub's wire budget.

## Live operations inventory boundary (LAH-593)

The read-only `operations_inventory` calls for `async_jobs`, `work_orders`
and `swarms` succeeded. The registry scope contained 64 checked entries,
with six unavailable. All three responses marked the scope partial and
`total_complete=false`. The first five async jobs were returned out of 97
known, with further pages available. Empty work-order and swarm pages do
not prove global absence. Request IDs were `req_7cef8d4f74fb`,
`req_c0350334697f` and `req_7ec2a4bcf011`. No jobs were changed or
retried. This checks the live inventory API only. Native desktop UI and
catalog interaction remain unverified in this pass.

## Numeric extraction equivalence (LAH-594)

A focused regression reproduced rejection of a JSON number `12.0` citing
source literal `12` for a `number` field. Validation now permits equivalent
finite integer and floating representations for number fields while retaining
literal evidence and strict integer and boolean type checks. The new test
failed before the fix. The complete bounded-assist test file passed 38/38 in
0.61 seconds after the fix. Generation was mocked. Installed runtime and model
quality were not tested or changed.

## Selected preprocessing worker route (LAH-595)

The actual preprocessing dispatch was exercised with a temporary operational
state and a simulated dedicated worker for both the primary and an alternate
supported model. The selected model reached the worker in both cases.
`tests/test_preprocess_dispatch_mode.py` passed 8/8 in 1.90 seconds.
This verifies source dispatch only. No physical model, GPU or installed
preprocessing worker was exercised.

## Native fallback policy and command admission (LAH-596)

The focused selection of `test_fallback_policy_instructions.py` and
`test_command_unblocked.py` passed 14/14 in 5.49 seconds. It checks generated
fallback instructions and command admission behavior, including the distinction
between unavailable commands and denied execution. This does not prove that a
particular installed agent actually follows the instructions during Hub outage.
No services were stopped and no live outage was induced.

## Plan and Operations artifact search (LAH-597)

A read-only search examined 3,920 JSON files below `C:/AI/benchmarks/hub-*`,
limited to 2 MiB per file. No file SHA-256 began with `e7c1c5e0`, and no
Plan/Operations-named JSON list had 19 or 35 entries. The older
`hub-all-projects-scope-20261225/plan-wire-candidate.json` explicitly describes
an eight-path provisional candidate awaiting a final backend manifest.
This search does not exclude other formats, other locations or a canonical
manifest hash computed from normalized content. No candidate was applied.

## Retired benchmark identity (LAH-598)

The hardware benchmark rejected a retired model before dispatch but omitted
its machine-readable reason and resolved identity. The rejection now includes
`model_retired_on_host`, the model and `request_not_sent=true`. Two regression
cases for an explicit model and a configured alias failed before the fix.
The focused retirement suite passed 12/12 in 0.97 seconds afterwards. Host
identity was simulated as AdamPC. No inference or model pull occurred.

## Managed model hash reuse (LAH-599)

A focused test used two real temporary files and counted SHA-256 reads through
`_verify_model_asset_once`. Alternating the two identities read each file once.
Replacing the first file invalidated its prior digest and required a new hash.
The test passed 1/1 in 0.86 seconds on Windows. This checks the verification
entry point with small files, not a physical model load or static runtime binary.

## Managed preset hash reuse (LAH-600)

The native inventory proof was exercised with a temporary preset and executable
fixture. Two observations hashed the unchanged preset once. Replacing the preset
caused a second hash. The focused test passed 1/1 in 0.89 seconds. The executable
is checked by file metadata in this path, not by SHA-256. Provisioning trusts the
runtime archive marker for an existing installation. Executable integrity against
the pinned archive remains unproven by this test.

## Installed CUDA executable integrity (LAH-601)

A read-only Windows audit hashed the installed foreground and preprocessing
`llama-b13584-bin-win-cuda-13.5-x64.zip` archives against the source-pinned SHA-256.
Both matched. The `llama-server.exe` bytes in each installation matched the
executable member of its verified archive. Both executable hashes were
`1a67aa96bbe7d7bf1f3803f8bf754089b3a5bce6d4fa32f297febc4795e31eeb`.
This verifies those files on disk at observation time. CUDA runtime DLLs and
running process image identity were not verified. No process was restarted.

## Installed CUDA library integrity (LAH-602)

A read-only audit verified both pinned CUDA archive hashes in each of the
foreground and preprocessing installations. All 56 archive members in each
installation matched the corresponding extracted files byte for byte.
The audit streamed SHA-256 over archives, members and installed files. It did
not execute inference.

A subsequent read-only Windows process-module snapshot found PID 72584 using
`llama-server.exe` and CUDA/llama DLL paths in the verified foreground `bin`
directory. Its start time was later than the executable's recorded last-write
time. This establishes module paths, not a hash of mapped process memory.

## Live llama router inventory (LAH-603)

Read-only GET `/models` on the listening foreground router at `127.0.0.1:12438`
returned five entries, all `unloaded`. The named entries were MiniCPM5 15B,
Qwen3.5 9B NVFP4 vision and Qwen3.8 27B IQ3_S, plus two `lah-oom-*` entries
for MiniCPM and Qwen3.8. All advertised `CUDA0` as their configured device.
No Qwen4 Basalt entry appeared in this router inventory. This does not exclude
a separate Basalt backend. Configured device is not actual inference placement.
No load or inference was requested.

## Live plan catalog continuation (LAH-604)

The read-only catalog returned a complete registry snapshot of 64 roots and a
partial first page (`req_163f65ab8ad8`). With the registry revision retained,
root offset 5 returned the Klinika plan page. Its directory revision allowed
plan offset 5 to return the next five plans (`req_93ec7da9a61a`). An empty
plan revision was rejected before continuation. This verifies live catalog
pagination, not desktop rendering or a complete scan of all plans.

## Live catalog traversal (LAH-605)

A bounded read-only traversal followed root and plan cursors with their
revisions to the end of the registered catalog. Five pages returned 121 plan
rows and 66 project rows, including repeated projects split across pages.
Six roots were unavailable. The registry revision stayed stable throughout.
The first and last request IDs were `req_4f845b945fc7` and `req_82a31941a2c9`.
Unavailable roots prevent a claim that every registered plan was read.

## Live async inventory traversal (LAH-606)

Four read-only pages returned 95 observed async-job rows under a stable
registry scope revision. Two were `outcome_unknown`, one `failed` and 92
`expired`. Six of 64 registered roots were unavailable, so the inventory
remains partial. Request IDs ranged from `req_1ab19e3167d5` to
`req_144cc5b8a673`. Registry revision stability does not establish an atomic
snapshot of job state. No job was retried, cancelled or individually polled.

## Release check on the shared checkout (LAH-607)

`python -B tools/release_check.py --allow-installed --json` exited 1.
Eight checks passed, including version, defaults, docs and tracked-file hygiene.
Workspace hygiene reported 939 runtime/build payloads. Its Git visibility
classification reported 939 ignored and zero other paths. Examples were local
`.local-ai-hub/unused-readonly-matrix` and `artifacts/build` state databases.
These paths are ignored and untracked; the physical workspace is not a clean
release tree. No artifacts were deleted and no release was produced.

## Static self-test and compilation (LAH-608)

The self-test's `_undefined_globals()` completed with zero findings. An
in-memory compilation of 3,410 Python files under `src`, `tools` and `tests`
reported zero errors. No bytecode was written. The full self-test was not run
because it starts and terminates an isolated supervisor; the coordination
instruction prohibits stopping services. Live self-test acceptance remains open.

## Remaining Basalt configuration compatibility (LAH-609)

Source inspection found that `configured_basalt_routes` still accepts the
single-model `basalt.model` form when `basalt.models` is absent or empty.
`tests/unit/test_basalt_routes.py::test_legacy_route_is_configured_without_hardware_probe`
explicitly asserts that behavior. The active configuration contains a
`basalt.models` entry. The updater currently supports config schema version 1;
removing the legacy path requires an explicit migration for existing version-1
configurations and coordinated changes to runtime schema validation and fixtures.
No installed config was modified. This cleanup remains open.

## Installed CPU runtime integrity (LAH-610)

The preprocessing CPU archive matched the source-pinned SHA-256. All 51 archive
members matched the extracted files on disk. This does not establish CPU model
quality or that a preprocessing worker executed on that runtime.

## Basalt single-route migration (LAH-611)

Removed the runtime single-route fallback. Enabled Basalt now requires explicit
`basalt.models` entries. The updater converts the retired version-1 single-route
shape to a model entry, preserving common settings and the recovery copy.
Migration tests cover versions 0 and 1 and absent or empty mappings. The focused
Basalt and config selection passed 89/89 in 9.56 seconds. A dispatch test was
corrected to use the real router with an unloaded fake provider, verifying no
provider request is sent. No installed configuration was migrated or deployed.

## Basalt context policy alignment (LAH-612)

Removed the remaining `basalt.model` fallback from the runtime context-limit
policy. It now requires an explicit model mapping, matching the provider.
Three policy tests exposed legacy fixtures; these now use canonical mappings.
The focused policy and dispatch selection passed 69/69. Setup's Basalt selection
and route-probe tests passed 2/2. The migration's six cases also verified the
original recovery copies. No model was loaded.

The context-limit policy also rejects disabled model entries and mismatched
logical identities. The dispatch and prompt-budget regression selection passed
42/42 after this additional check.

## Current configuration migration preflight (LAH-613)

The source route audit exited 0 with the configured STQ3 benchmark default and
Qwen3.5 4B preprocessing route. No configured role was retired. A read-only
`_prepare_config_file` check of the actual base and runtime TOML files found
both at schema 1 with no pending rewrite. STQ3 receipt stat and pinned identity
matched; full weight identity and inference remain unverified. No config was written.

## Desktop bridge catalog and operations (LAH-614)

Source bridge subprocess `tools/desktop.py --bridge` returned the 48-operation
catalog. Read-only `plan_catalog` with root_offset=0 returned success, 64
registered projects, 21 checked, partial=true, next root offset 20 and plan
offset 25. `registered_operations` for async_jobs offset 0 limit 2 returned
success, 2 rows, known_total=92, total_complete=false and next_offset=2.
These are source adapter calls against the configured backend. Native window
rendering and source-to-installed-binary provenance remain unverified. No service
or plan was changed. The initial malformed requests were rejected locally.

## Current desktop process identity (LAH-615)

Read-only Windows inspection again found PID 69900, window handle 2239044,
started 2026-12-26 23:30:12 UTC. Its executable on disk is
`bin/desktop/8.2.1/local-ai-hub-desktop.exe`, 20,329,984 bytes, SHA-256
`C7D8B979E5EB453F68B89EE096E6A72C17EBDE2DF16296B2F6B66BA4C8298B98`.
It matches LAH-563. No build provenance in the installed directory establishes
that this process contains the current source changes. No window interaction
or service restart was performed.

## Basalt legacy prefill migration (LAH-616)

The updater now moves the retired global prefill chunk into the explicit
model route and removes the retired global model key. Previously the migrated
route was rejected because global prefill chunks are invalid with explicit
models. Conflicting mixed configurations fail before writing. The focused
`tests/test_config_migrations.py` run passed 39/39 after correcting the test
fixture to include the required executable and Python paths. Only temporary
config files were used; no installed configuration was changed.

The shipped defaults also contained a retired global `basalt.model`, which
would be merged into every configuration. Both default files now omit it.
Validation rejects the retired global model and global prefill setting with
an actionable migration error. The migration and Basalt provider suites
passed 61/61. Loading the current effective configuration without hardware
probing succeeded with one explicit route and no retired global settings.

## Basalt capability parity (LAH-617)

The capability surface previously accepted a legacy single model or an
incomplete route that the native router would reject. It now uses the same
explicit route resolver as dispatch, including executable, Python and alias
requirements. Vision uses the resolved per-model settings. The feature and
surface parity suites passed 149/149 after updating incomplete fixtures and
one stale generated-instruction assertion. A focused negative regression
for missing Python and legacy-only routes passed 1/1. Source tests only.

## llama.cpp route capability parity (LAH-618)

The capability surface previously accepted any model table, even when the
router rejected its URL. Both now share loopback URL validation. Malformed
IPv6, invalid ports, credentials and non-local URLs are rejected safely.
The routing and surface parity suites passed 101 tests and 37 subtests,
including nine URL admission cases. No endpoint was contacted by these
new cases. Runtime health and model placement remain separate checks.

## Desktop offline authorization boundary (LAH-619)

The catalog and operations bridge used a local registry fallback for every
failed readiness check. It now requires confirmed connection refusal. HTTP
403 and timeout do not permit local fallback. Two new regression cases failed
before the fix. The readiness and offline catalog suites then passed 21/21.
A real temporary HTTP 403 fixture also rejected the request without calling
the fallback. This host returned timeouts for unused loopback ports, so the
positive refusal path remains covered by isolated transport fixtures only.
The checkout client was explicitly imported for the HTTP fixture. The installed
package and running Hub were not changed.

## Windows offline listener confirmation (LAH-620)

Unused loopback ports timed out on this host. The catalog fallback now also
accepts a readiness timeout when the existing Windows TCP listener check
independently confirms absence. The configured Hub port was correctly reported
present and the unused port absent. A source-client subprocess against that
unused port returned the local registry projection successfully (64 registered,
0 checked in the selected page). No live service was stopped. The two desktop
readiness and offline catalog suites passed 23/23, including rejection when
listener absence cannot be confirmed. This is checkout-source evidence; the
installed client may lack the newer readiness fields.

## Offline catalog with effective authorization (LAH-621)

The first isolated config accidentally supplied an empty allowlist where the
actual config omits that setting. An empty list denies all roots, explaining
its zero checked projects. With the original absence preserved, the source
bridge returned 64 registered, 21 checked, 0 excluded and 0 unavailable on the
first partial page, next root offset 20. This used an unused port and the
existing registry in read-only mode. No service or installed config changed.

The same offline source bridge returned two async-job rows, known_total 84.
Work orders and swarms returned zero rows with total_complete=false; all three
reported complete=false. These partial results do not prove empty inventories.

## Live desktop observability bridge (LAH-622)

The source-client bridge returned success for Active requests, Scheduler queue,
Scheduler running, Runtime health and Execution routes. The shared status
snapshot reported hub_online=true, snapshot_cached=false and degraded=false.
A separate activity page returned 50 events with cursor 29900 and oldest 27401.
A one-day telemetry report returned its summary, routes, cache, errors, queue
and decision-grade fields. These calls verify bridge responses, not native
window rendering or the correctness of every displayed metric. No model was
loaded or service restarted.

The four explicit metrics views also returned data_available=true, stale=false,
with process scope. The report contained 2 model rows, 4 agent rows, 1 cache
layer and 0 execution-route rows. Empty route rows do not prove route execution.

## Unobserved execution routes (LAH-623)

The live process report contained 3,965 HTTP events and 5 inference events
but no recorded execution-route rows. The desktop bridge now marks this
projection unavailable with reason `execution_route_not_observed`, instead of
presenting an empty aggregate as observed route activity. A real HTTP fixture
with unlabelled events and the existing labelled-route fixture passed 2/2.
The source bridge against the live Hub returned the new reason and
data_available=false. Native rendering and deployed behavior remain unverified.

## Explicit Basalt routes in generation tests (LAH-624)

Focused generation and proxy tests exposed legacy test configurations after
removal of the global Basalt model. The fixtures now declare complete explicit
routes. The resident preprocessing/relevance selection passed 12/12; proxy
admission and ordinary qualified generation passed 66/66 on the final fixture
candidate. No preprocessing model or installed service was changed.

## Preprocessing test fixtures and explicit Basalt routes (LAH-625)

The warm-card test fixtures still used the retired global Basalt model key.
Only the test declarations were migrated to explicit model routes. The selected
worker, scheduling and context-rejection cases passed 19/19 after the change.
No preprocessing implementation, model weights or installed configuration
was changed.

## Basalt configuration shape validation (LAH-626)

Configuration validation now rejects a non-table Basalt section, invalid
model tables, non-boolean enable flags and mismatched model identities.
Seven malformed cases were added. Migration and Basalt provider suites passed
68/68. The current effective configuration still validates with one explicit
route. No installed configuration was written.

The affected profile-selection, auxiliary-only, native CUDA and small
hardware configuration tests passed 22/22. These use synthetic hardware
profiles and do not establish physical model placement.


The next `plan_catalog` page also succeeded using the returned registry and
plan revisions: root offset 20, 14 checked, 1 unavailable, next root 35.
The registry revision matched. This preserves the partial result explicitly.

A read-only `log_sources` bridge call returned 8 sources without truncation.
`daemon_status` rejected missing root and then missing registered task;
`supervisor_status` is not a supported bridge operation. No daemon was started.

## Installed MiniCPM admission probe

A single Hub hardware benchmark for the installed `minicpm5:15b-a2.5b-q4-k-m`
returned terminal rejection `vram_budget_after_unload` (request
`req_092c2fb76e82`, job 6). It reported zero inference attempts and
`operation_not_started=true`. The host showed 13.02 GiB free RAM and an RTX
5070 Ti with 1460 of 16303 MiB used immediately before the request. The Hub
reported one blocking embedding capacity lease of 937257296 bytes and no
reservation. These observations do not establish the scheduler's exact
post-unload budget or the cause of the mismatch. No retry or override was
issued. Actual inference and placement remain unverified.

## Benchmark admission evidence projection

The checkout benchmark now preserves bounded numeric VRAM requirements and
admission budgets from scheduler rejections, plus allowlisted phase and estimate
source. Invalid numbers and unrelated payload fields are omitted. An isolated
rejection test verifies the projection without generation. A stale test fixture
was corrected to represent disappearance after generation rather than by call
count. The focused benchmark cohort passed 52/52 with checkout source imported.
The installed Hub was not changed; the rejected live attempt cannot be used to
recover its missing numeric budget retrospectively.

The MCP compact and wire projections now protect the same VRAM admission
fields. An in-process MCP tool call with a mocked HTTP response verified their
survival. The desktop MCP benchmark dispatch cohort passed 9/9. This does
not change the running installation or recover the prior live budget.

The desktop benchmark error detail now includes the returned VRAM admission
fields when present, with Czech labels. Rust parsing and all seven label
translations were checked, and the scoped diff check passed. The full Rust
build and native rendering remain unverified. A separate Cargo build was
running, so no additional build was started.

## Physical device inventory

A checkout `detect_hardware()` probe completed on this host. It reported the
RTX 5070 Ti with 16,303 MiB total and 5,981 MiB free, no NPU or OpenVINO devices,
and two Windows virtual monitors with zero VRAM and no integrated flag.
Windows PnP separately listed the RTX and the virtual monitors. This later
sample shows materially reduced GPU headroom, but does not establish the
previous benchmark's exact admission budget. No inference was retried.
No physical iGPU or NPU route was verified. The unrelated Cargo build was
still running during this probe.

## Live Laya desktop projection

The checkout desktop bridge read the live Laya view successfully. The Hub
reported `device_policy=cpu_only`, `runtime_verification=NOT_VERIFIED`, no
loaded device class, and no configured NPU cache. These are configuration and
runtime observations, with no inference dispatched. The checkpoint path uses
an existing Hugging Face hub junction targeting `C:\AI\models\huggingface\hub`;
NTFS reported the weight under the central model directory. No files moved or
configuration changed. The separate Laya owner retains its evaluation work.

The live Hardware desktop bridge also returned successfully. Its snapshot
reported 14,872 MiB free on the RTX, no NPU or OpenVINO devices, and two virtual
monitors with zero VRAM. This verifies the bridge response, not the native
window. GPU availability changed between samples. No inference was dispatched.

The actual Rust translation modules and their unit tests were compiled in a
small standalone harness with a minimal Locale definition. All 4/4 tests
passed, including a new test for the seven VRAM labels. This does not type-check
the full desktop view or replace the Cargo build.

## Registered plan catalog pagination

The live read-only `plan_catalog` traversal reached the final root cursor
(`next_root_offset=null`) for a complete 64-registration snapshot. All
successful pages retained registry revision
`4e7fd3d18e1c2b87a0b78441a72d44f71e63744b06cb25cd0acb8970968ef8bc`.
Three page groups reported 1, 2 and 3 unavailable roots. Some roots required
multiple plan pages, so page counts are not unique root counts. The final
response remained partial. An attempted call after the null cursor was
rejected as an invalid offset; no mutation occurred.

A diagnostic continuation under the same registry revision identified five
visible rows as `root_unavailable`. The source maps this to an invalid root
whose missing registration can independently be shown under authorization.
The page starting at offset 35 returned nine loaded roots on the later sample;
page boundaries varied with the observation budget. The tail reached the null
cursor. This does not establish access to missing projects or their plans.

## Python compilation

`python -X pycache_prefix=<temporary directory> -m compileall -q -j 1 src tools tests`
completed with exit code 0 on the current checkout. Bytecode was written to a
unique OS temporary directory, not the repository. This verifies syntax and
bytecode compilation only, without executing imports or tests.

## Current release check

`tools/release_check.py --allow-installed --json` exited 1. Nine of ten check
sections passed; workspace hygiene failed with 939 `runtime/build payload`
violations. Sample paths are Git-ignored artifacts under `artifacts/build` and
`.local-ai-hub/unused-readonly-matrix`. The checker explicitly rejects runtime
payloads even in installed mode. Existing artifacts were preserved because
ownership and safe deletion were not established. The checkout is not ready for
release under this gate.

## Isolated release-source check

The existing `tools/release_source_check.py --expected-version 8.2.1` copied
4,348 Git-visible files to a temporary source snapshot. The second attempt
completed with unchanged candidate identity
`1e2d5f7fb0096573085842b6de82330a214836e7b4797de15eedd1a9bacf7dc3`.
Strict validation failed only `release-status` because RELEASE.json is
`release-candidate`, while strict release requires `production-ready`.
The first attempt stopped on a source-copy hash mismatch. No release status
was changed, and the temporary snapshot does not constitute a deployment.

## Installed model identity code comparison

The running supervisor was launched through `service_entry.py` in the local
venv. Its current source-selection function points to site-packages. On disk,
`model_file_identity.py` and `basalt_identity.py` match the checkout byte for
byte. The full llama and Basalt provider modules differ, but AST comparison of
their hash/identity methods and selected verification call sites found no
differences. This is installed-file evidence, not proof of already loaded
process code or a real model switch. The prior 3/3 synthetic hash-lifecycle
checks remain the behavioral source evidence; no weights were read or hashed.

A separate isolated run imported the installed site-packages llama runtime.
Two temporary GGUF fixtures alternated five times with exactly two hashes.
A same-size, restored-mtime replacement invalidated the old digest and was
verified once under the new digest. Four hashes total were observed. This
checks installed code on synthetic files, without starting a model or proving
that the existing supervisor has loaded those exact Python modules.

## Live operations inventory pagination

The live async-job inventory returned 41, 41 and 2 rows across three pages.
All 84 root/job pairs were distinct and the scope revision matched. States
were 81 expired, 1 failed and 2 outcome_unknown. No job was retried or polled.
Work orders and swarms returned zero rows each, with total_complete=false.
All three scopes reported 64 registrations and 6 unavailable roots, so these
results do not prove global completeness or empty work-order/swarms inventories.

The checkout desktop `registered_operations` bridge also returned live data
for all three kinds. Its async pages contained 50 and 34 rows with matching
scope revision. Work orders and swarms remained partial with six unavailable
roots. Native window rendering was not exercised.

An isolated Rust harness compiled the actual `global_operations.rs` page
validator with serde_json and checked four live checkout-bridge pages across
all three kinds. The test passed 1/1. This validates the source parser against
those live responses, with a single Cargo job and no full desktop build.

The actual Rust `global_scope.rs` catalog validator also passed an isolated
serde_json harness against four live bridge pages. Unavailable counts were
0, 1, 5 and 0. The test validates returned page shapes, including partial
results, without exercising native window rendering.

## Installed client transport receipts

The installed site-packages `HubClient` was exercised against a temporary
loopback HTTP fixture with automatic startup disabled. A valid 403 policy
receipt retained `policy_blocked=true`, `operation_not_started=true`,
`terminal=true` and `retryable=false`. A dropped response produced
`outcome_unknown=true` and `retryable=false` with exactly one request. A malformed
403 receipt without explicit failure remained unknown. No denied command was
executed or replayed. This tests the installed client, not host-agent decisions.

## Native desktop test compilation

The current desktop test binary compiled with `cargo test --offline --locked --manifest-path desktop/Cargo.toml -j 1`. The project-progress pagination test `summary::tests::project_progress_next_button_renders_later_projects` passed 1/1 using the egui test frame. The first invocation used `--exact` with an incomplete name and ran zero tests; the second invocation ran the named test. Compilation emitted eight warnings. This does not verify a native window, installation, or production rendering.

The compiled desktop tests passed 8/8 for `global_operations::tests` and
9/9 for `global_scope::tests`. A navigation fixture failed because plan IDs
and revisions no longer met the catalog identity contract. Updated the fixture
with valid IDs and 64-character revisions in `desktop/src/global_visual_review.rs`.
The subsequent `global_visual_review::` run passed 3/3, with the native-window
screenshot test ignored. This is headless egui interaction evidence. The
build still reports eight warnings.

## Full desktop test suite

The full offline locked desktop test run completed with 1,484 passed, 9 failed,
and 19 ignored. The project-progress pagination test and the global operations,
global scope, and global visual review groups passed. The rootless run-history
case had an obsolete negative assertion for `Knowledge`, which is a registered
catalog view. I corrected that assertion and its isolated rerun passed 1/1.
Eight other failures reproduce individually. They concern related-view links,
compact section finder coverage, sidebar heading controls, project-picker
empty-state accessibility, async-job refresh guidance, knowledge recovery
controls, telemetry history scope notes, and Escape handling for an open menu.
They remain unresolved. The suite's headless render test for all routes passed,
while the native screenshot window test remains ignored. Compilation emitted
eight warnings.

## Desktop regression run after UI fixes — 27 December

Checkout `master` at `b62060c5c208` was dirty during this run. Command:
`cargo test --offline --locked --manifest-path desktop/Cargo.toml -j 1 --quiet`.
Result: **1,498 passed, 0 failed, 19 ignored**, 129.92 seconds. The route-wide
headless render test passed for wide and compact sizes in English and Czech.
Compilation still emits eight warnings.

The preceding full run had 9 failures. Fixes and test corrections covered the
Architecture connections related-view destination, compact Work section finder,
task-list heading actions, registered-project no-match accessibility state,
Knowledge project recovery fixture, telemetry-history scope guidance, Escape
closing the Details menu, and a project-pagination test expectation that
incorrectly rejected recorded operations after selection. Rootless Async jobs
remains a global inventory route; its test now checks dispatch without a project
root. All affected cases passed individually before the final full run.

This verifies desktop source tests on a dirty checkout. It does not verify
native screenshot rendering, installed desktop behavior, release or deployment,
live Hub operations, model inference, model quality, or GPU placement. The live
status snapshot observed during this audit was stale and degraded, with no
active model; model readiness remains unverified.

## Mistral 95B current status — 27 December

No exact `Mistral95B` identifier appears in the current defaults, source or
tests. [Development status](DEVELOPMENT_STATUS.md) records a prior
`Mistral5 Nano preview 95B-A7B IQ2_XXS` run with a verified 29.72 GB pack and
128k context; it remains partial at 14/16 completed cases, with a recorded
memory-guard interruption. That is historical evidence, not current model
availability or a complete benchmark. The live Hub snapshot was stale and
degraded, with no active model. Read-only inventory found
`C:/AI/models/drd-os-text/NemoChonk-Nano-95B-A7B-Preview-IQ2_XXS.gguf`
(29,718,532,096 bytes). `ollama list` did not show this candidate, so its
available route is not established by Ollama inventory. A fresh Hub readiness
response reported no active model and nominal VRAM pressure. The existing
managed `llama-server` process uses `hub.models.ini`, whose bounded read has no
Mistral/95B candidate entry. No model was loaded or benchmarked. `defaults.toml` has a VRAM estimate for
`mistral-nemo:12b`, which does not configure or verify the 95B candidate. A
read-only search also found no `llama-server` executable on `PATH` or under
`C:/AI/apps`, `C:/AI/runtime`, and `C:/AI/runtimes`; the running managed
binary is under the checkout's ignored runtime state. No configured route for
the GGUF candidate is available to the current process. The existing server
was left running and unchanged.

## Managed runtime boundary checks — 27 December

Initial focused run of `python -m pytest -q tests/unit/test_llama_adaptive_io.py
tests/test_moe_request_replan.py tests/test_moe_cache_headroom_platform.py
tests/test_llama_cpp_runtime.py -k "moe or cache_plan or ram_cache"` found one
failure: an unsupported non-CUDA child inherited a positive
`LLAMA_MOE_RAM_CACHE_MIB` from the host environment. `llama_cpp_runtime.py`
now explicitly sets that child value to zero whenever the selected device or
runner capability is unsupported or unknown. Rerun result: **49 passed, 36
subtests passed** in 2.65 seconds. A separate ownership/adaptive-I/O run passed
**16/16**. The fixtures cover retaining the POSIX process-group leader until
owned-tree cleanup, observing an early child exit without reaping it first,
and preventing cache activation without runner capability. Supported runners
still receive the configured cache plan, bounded by host pressure. These are
synthetic checks; they do not prove live descendant cleanup, installed-runner
support, actual expert-cache residency, or safe 95B inference. `git diff
--check` completed without whitespace errors; Git printed existing
LF-to-CRLF working-copy warnings.

## Current master recheck — 27 December

The live plan board now reports `master` at `6522aaa686c7f084a777423b65ebff5127f44732`.
The worktree remains dirty (102 modified, 3 untracked, 0 staged paths). The
current source still forces `LLAMA_MOE_RAM_CACHE_MIB=0` for an unsupported or
unknown child capability. Focused command:
`python -m pytest -q tests/test_llama_cpp_runtime.py::LlamaCppRuntimeTests::test_explicit_moe_ram_cache_is_scoped_to_selected_capable_cuda_child tests/unit/test_llama_adaptive_io.py::test_requested_ram_cache_reports_runner_capability_boundary`.
Result: **2 passed** in 3.34 seconds on the dirty checkout. This refreshes the
synthetic environment-boundary proof against the reported current master; it
does not verify a clean checkout, deployed runtime, real runner cache
residency, or 95B inference.

## Live llama.cpp router inventory — 27 December

Read-only `GET http://127.0.0.1:12438/models` returned five preset entries,
all `unloaded`: `high-qwen35-nvfp4-vision`, `hub-minicpm5-15b`,
`hub-qwen38-27b`, and two `lah-oom-*` entries. Filtering their IDs and aliases
for Mistral, 95B, and `NemoChonk` returned zero matches. The server process
was left running. `GET /openapi.json` returned 404, so this check does not
establish whether another live dynamic-load API exists; it does establish
that the candidate is absent from the current router catalog. No load or
inference request was sent.

The live process command line also sets `--models-max 1` and
`--models-memory-margin 1`; the exact binary's help defines the latter in MiB
per device. That GPU margin is not a host-process RSS guard and does not
resolve the prior 16 GiB host-memory guard overrun. It is not safe evidence to
load this 95B model.

## Native fallback transport loopback — 27 December

Command: `python -m pytest -q tests/test_native_fallback_loopback.py`.
Result: **3 passed** in 6.21 seconds. The loopback fixtures verify that a
refused Hub connection is reported as not sent, a lost response is not
replayed, and the desktop Projects fallback reads only roots allowed by its
local registry policy while marking the snapshot stale. No live project data
or running Hub was used. This is source-level fallback evidence; installed
desktop behavior and native-client behavior on a real host outage remain
unverified.

## Ollama and HTTP route loopback — 27 December

Command: `python -m pytest -q tests/acceptance/test_ollama_business_loopback.py`.
Result: **3 passed** in 17.51 seconds. The loopback fixtures exercise Hub HTTP
to a synthetic Ollama server for tags, resident process inventory, model
metadata, digest/context-bound execution identity and a completed chat with
usage fields. They also verify cold metadata reads do not invoke generation,
chat or pull; and that reasoning fallback honors explicit-model, contradictory
dispatch and missing-pack boundaries. This proves the isolated HTTP contract
against fixtures, not a live Ollama model, actual inference quality, physical
residency, or installed-client behavior.

## Qwen preprocessing preset contract — 27 December

The current source hash for `src/local_ai_hub/background_gpu.py` is
`f43a0758eff32bf6f4ea1fddbf35c3dab7b3dd7d42b2fe197ff1207c3a4eb5f9`, matching
the audit plan's expected source identity. The exact companion test is
`tests/test_native_preprocessing_context.py`, hash
`2da4308c547ae12e5ac3c03af00a7cff2ea920f9b94d5eca16b2e4cab6707d44`. Command:
`python -m pytest -q tests/test_native_preprocessing_context.py`. Result:
**9 passed** in 1.40 seconds. These fixtures check the qualified Qwen4 CUDA
preset, GPU-only route, 65,536 context, Q4 K/V cache, generic context clamp,
and the iGPU preset boundary. This verifies source configuration only; it
does not verify a live preprocessing worker, actual GPU placement, inference
quality, latency, or residency.

## Managed GGUF identity reuse — 27 December

Cold native CPU plan verification previously hashed the entire GGUF again,
even when the managed runtime had already verified the pinned file. For large
models this can exhaust the request deadline before loading starts. The native
identity path now reads GGUF metadata and reuses the runtime's verified digest
only when the physical path, native change identity, preset and runtime proof
still match. Loaded identity additionally requires the launched-model proof.
Missing or mismatched proof retains full file hashing. Changes during the
metadata read reject the result.

`python -m pytest -n 0 -q tests/test_backend_execution_identity.py
tests/test_qualified_cpu_preparation.py tests/test_task_qualification.py` passed
**135 tests** in 11.79 seconds. New fixtures cover reuse without a full hash,
proof invalidation during reading, and full hashing when the receipt is stale.
The identity suite subsequently passed 42 tests with two additional integration
cases for the preset and launched proof paths.
Adjacent generation policy and Ollama execution identity tests passed
**185 tests** in 39.89 seconds with `-n 0`.
No 95B weights were read or loaded for these tests. The installed Hub and its
runtime were left unchanged. Actual 95B plan latency and benchmark completion
remain unverified on this source candidate.

## Projects navigation and missing folders — 27 December

The installed 8.2.1 desktop showed 64 registered projects. The missing-folder
filter showed six groups, with Open project and Project knowledge disabled and
recovery guidance visible. Switching the status filter to All states and
scrolling to the collapsed missing-folder section worked in the installed UI.
Indexing was active and coverage counts changed during observation. The
installed list used scrolling, so this observation does not establish that the
current source's second-page navigation is deployed.

`cargo test --offline --locked --manifest-path desktop/Cargo.toml -j 1
project_context_tests --quiet` passed **53 tests**. Fixtures include selecting
an exact project on page two, group pagination, restoring a previous page,
missing-folder filtering and recovery controls, and empty-library behavior.
These are source-level UI tests. No missing folders were restored or removed.

## Resource guard and benchmark contracts — 27 December

The focused serial resource-guard, failure-diagnostics, RAM-plan and queue
resource-mode suites passed **31 tests**. A separate native-candidate contract,
route identity, timeout, incomplete-output and uncertain-matrix run passed
**56 tests**. These include synthetic and temporary-directory fixtures.

One real read-only `sample_resources` call on the observing Python process
measured 24 MiB owned RSS, 11,093 MiB physical available, 19,627 MiB commit
available and 12,614 MiB GPU free. The guard accepted that baseline. This is a
single changing system snapshot, not an inference measurement or proof of
95B residency. The guard still uses conservative summed RSS and retains its
existing limits. No model was loaded or application stopped.

The Hub MCP transport failed before dispatch for the plan-board read and the
source-artifact read. Bounded local evidence reads were used for those
read-only operations. A separate indexed search reached its deadline without
results; that result was not treated as complete coverage.

## Host startup and installed Codex shadow — 27 December

The focused startup, client transport, host shadow, MCP adapter and startup
cleanup suites initially found one stale exact-response assertion. The
connection-refused result now includes the `connection_refused` evidence flag.
The assertion was updated to check it. Rerun passed **142 tests**, with one
opt-in smoke skipped. Running that smoke separately passed **1/1** using an
isolated Codex app-server and temporary `CODEX_HOME`. It created an ephemeral
thread, checked metadata-only shadow storage, and sent no `turn/start`.
Only the test-owned server was closed. This does not verify a production
Codex turn, permissions or model inference.

## OpenCode local contracts — 27 December

The serial AppContainer policy, gateway, launcher, pipe broker/dispatch,
priority and workspace snapshot suites passed **197 tests**, with two skips.
One delegates Windows-native behavior to the separate integration suite.
The other could not create a directory symlink on this host. Installed CLI
version reads returned OpenCode 2.2.5 and Codex 0.180.0-alpha.5.1. No OpenCode
model turn was sent. The skipped Windows integration and symlink behavior are
not established by this run.

## Laya promotion boundaries — 27 December

The evaluation-policy, runtime-baseline, source-provenance, advisory-gate and
context-consent suites passed **54 tests**. The policy requires declared
languages/categories, independent paired results and verified runtime before
promotion. These fixtures do not supply independent human labels or a live
qualified model. Promotion remains unverified and no rollout was performed.

## Disposable wheel with migration and diagnostics — 27 December

`python -B tools/knowledge_wheel_check.py --migration --diagnostics` initially
failed collection because the staged tree omitted `tests/source_desktop_command.py`.
The wheel harness now stages that helper and explicitly binds its desktop
subprocesses to the installed package in the disposable site directory. The
normal source test still passed **1/1**. The second offline wheel run passed
**289 tests** and checked six console scripts and 520 imported Hub modules.
The overall command returned failure because seven checkout paths changed
during the run. The tested wheel SHA-256 was
`04de47321ac87346f064f9a11be9fc44763d24b77a166468ed60d54ecce0331e`.
This establishes behavior of the staged snapshot only. A stable current
checkout and release/deployment acceptance remain unverified. No live install
was changed. Ruff was unavailable in the active Python environment.

A staging regression now checks that the desktop command helper is included.
The focused staging suite passed **4 tests**.

## SQLite maintenance retry and selector — 27 December

The size-budget and demand suites first exposed an idle-maintenance retry
failure. Partial missing-project cleanup reset the full-maintenance timestamp,
so repeated idle checks could indefinitely defer the budget retry. Partial
cleanup now has its own 300-second attempt cooldown and leaves the full
maintenance timestamp and retry interval intact. Three regression cases cover
success, incomplete cleanup and exceptions without postponing the full pass.

The final serial combined run passed **54 tests** in 32.52 seconds. An earlier
run had one intermittent eviction-requeue assertion failure. Reproduction identified a background CPU worker racing the fixture. The fixture now disables its worker loops and closes its own preprocessor.
All SQLite writes used temporary fixture databases. No live index was pruned.

## Magnitude owned-listener checks — 27 December

The Magnitude candidate, transport, provider dispatch and new owner-guard
fixtures passed **33 tests**. A separate Windows loopback check started a
test-owned Python listener with the required invocation identity. The guard
verified the actual listener PID and rejected a revoked synthetic admission.
The child exited normally when its stdin closed. No model or GPU was used.
This does not prove a native Magnitude launch, real scheduler admission,
model placement or quality. Those remain open.

## Affected-test source filtering

The live Hub previously suggested production Python helpers with test-like names as runnable tests. Source selection now checks static test cases and treats incomplete scans as uncertain. Regression coverage exercises direct, linked and indexed candidates. The combined affected-test, language-filter, SQLite budget and demand checks passed: 80 tests. Those 80 checks used the checkout. A separate live MCP test on an isolated fixture returned only `tests/test_selection.py` for both `test_matrix` (`req_8aca546c51a6`) and `affected_tests` (`req_2c51b6c345c4`). The matrix reported incomplete coverage, and the affected selection reported uncertainty. The suggested test passed 1/1. This verifies the live behavior for that fixture without establishing the installed build identity.

The existing Mistral95 IQ2 frozen benchmark was run with `--plan` only. It verified 27 case identities and pinned source dependencies at 131072 context. No inference ran. Native high/max effort behavior, GPU admission and comparative quality remain unverified.

## Physical Magnitude candidate identity

The checkout's `magnitude_candidate` CLI read and hashed the actual 29,718,532,096-byte `C:/AI/models/drd-os-text/NemoChonk-Nano-95B-A7B-Preview-IQ2_XXS.gguf`. Its SHA-256 matched `94871ab5ac1f5dee757dd244dbf304eb9788f3568918d660b581b0c8ea8a5988`. The explicitly selected runtime executable matched `e6d53d69708873ec7991a3df4ec1168dbef682db386c209b6c3394bc3c233586`; installation manifest SHA-256 was `7891a0881c92364a7193942c30ae9f4e5cde37a5ae57856b557ff44aba5a10e9`. Native build: `0.1.0+src.40d214fdc00320312e69c4de`. The upstream revision is operator-declared. The original benchmark script points to obsolete model/runtime paths; the CLI used the current canonical locations. No runtime was launched and `runtime_verified` remained false.

## Magnitude scheduler integration checks

The current checkout now includes an opt-in provider, an owned service and a scoped native capacity grant in the scheduler. The focused Magnitude selection passed 51 tests. A separate GPU-capacity, scheduler, mixed-runtime and Magnitude scheduler selection passed 147 tests. These are isolated source tests with synthetic resources and owned test processes. They do not prove native GPU inference.

A live read-only GPU sample reported RTX 5070 Ti, 12,630 MiB free and 3,366 MiB used. User applications were present. The frozen benchmark's 13 GiB GPU delta plus 2 GiB free guard cannot be satisfied by this sample. No process was stopped, no reservation was released and no inference was dispatched. The Hub reservation-status request was not sent due to transport failure (`req_3a59e69e7453`), so scheduler reservation state was not established.

The 30GB identity check took about 78 seconds. Candidate hashing now checks the job deadline and cancellation between 8 MiB reads, and the provider forwards both controls. A focused regression checks interruption during hashing and an expired deadline. The updated Magnitude selection passed 53 tests after updating the digest test double.

## Project pagination and MCP summaries

A focused run exposed stale desktop fixture page sizes and loss of project-page summaries when oversized per-project details were present. The MCP projection now tries compact rows with correctly scoped summaries before dropping aggregates. The desktop fixture now uses the configured page size. Refresh-contract tests now preserve and restore the actual tool registry and supply an explicit configured text route.

The project pagination, desktop/MCP parity, wire accounting, structural budget and wire-contract selection passed 59 tests using the repository `.venv` with MCP 1.30.0 and checkout source on `PYTHONPATH`. The global Python had MCP 1.28.1, below the declared minimum 1.29.0, and could not run the HTTP MCP test. The supported environment passed the loopback test. Native accessibility identified the installed Hub window, but the screenshot capture showed another foreground window. Native rendered page-two parity remains unverified; no app was stopped.

The adjacent stdio schema tests still expected model qualification to gate configured text routes. Their assertions now verify discoverability with current, missing and stale receipts. The stdio schema, response-budget and project-summary selection passed 69 tests with the supported environment.

## Isolated RAG lifecycle

The RAG lexical, deadline, workspace-router, structural, hybrid and MCP contract selection passed 158 tests. An additional `test_rag_lexical_lifecycle.py` passed against a real temporary SQLite store with no embedding or reranker service. It ingests two workspaces, checks cross-workspace isolation and root-binding rejection, replaces a document, and verifies old text no longer matches. This establishes local lexical behavior. Live semantic retrieval, model quality and installed-service behavior remain unverified. No production RAG database was modified.

An unconfigured embedding service previously surfaced as an `AttributeError` during hybrid search. The retrieval path now reports `embedding_backend_unavailable` without attempting dispatch. The lifecycle regression checks lexical fallback and fail-closed semantic-only search. The updated quality/deadline/lifecycle selection passed 78 tests, with one opt-in benchmark initially skipped.

The opt-in synthetic retrieval benchmark then passed separately. For 1,024 / 8,192 / 16,384 chunks of 384 float32 dimensions, median latency was 15.936 / 51.693 / 80.357 ms and p95 was 16.932 / 52.457 / 85.103 ms. Peak traced Python memory was 2.432 / 2.490 / 2.444 MiB. Each corpus used three samples and scoring batches of at most 512 rows. This is a small synthetic measurement, not production latency or process RSS. Receipt: `C:/AI/benchmarks/local-ai-hub-rag-6266e7f7591542b2b44260ecd7151f70/receipt.json`.

## Live bounded-work attempt

`local_ai_work.submit` accepted a single-file bounded order (`wo_fea38134c5fc442daf45`). Its wait and final get returned `failed` with `ValueError: work work planner returned an unsuccessful response` (requests `req_5191afdebf62` and `req_4513798391ad`). The target file was absent afterward. An unknown work ID returned the expected terminal 404 (`req_a339eba11962`). The live submit-to-successful-edit lifecycle remains unverified. The response did not establish the underlying provider cause; no retry or replacement order was submitted.

## 95B physical header and admission boundary — 27 December

Read only the bounded GGUF metadata of the existing
`NemoChonk-Nano-95B-A7B-Preview-IQ2_XXS.gguf`. It is GGUF v3, 29,718,532,096
bytes, with architecture `nemochonk`, 41 blocks, 512 experts, 10 selected
experts and a declared context of 1,048,576 tokens. The read consumed 19,182,851
metadata bytes and the file identity remained unchanged. This establishes
header identity only. No full-file digest was recomputed.

The installed `llama.dll` contains the `nemochonk` marker. A string in a binary
does not prove a successful load. The current generic CPU memory estimator
returned unknown at both 65,536 and 131,072 tokens. This file stores per-layer
KV head counts as an array and also declares SSM and indexer metadata. The
scalar-only estimator cannot safely qualify that layout. No load or benchmark
was dispatched, and no guard limit was relaxed.

The generic CPU estimate now also explicitly rejects hybrid recurrent state,
attention indexers and hyper-connections even when ordinary scalar KV fields
are present. Its bound does not account for these allocations. Four synthetic
regressions cover that fail-closed boundary. The combined identity, CPU
preparation and task qualification run passed **141 tests**.

## MCP RAG integration

The isolated lifecycle tests exercised a real FastMCP session over both
in-memory and HTTP MCP transports, loopback Hub HTTP and a temporary SQLite
store. Two workspaces were ingested, searched without cross-workspace leakage,
and one document replaced and searched again. All three lifecycle tests passed.
The project-touch service was stubbed and no embedding or reranker backend was
loaded. This proves the lexical fallback transport path; live semantic quality
and GPU execution remain unverified.

## Live configured compression attempt

A single short `compress` request through the connected Hub returned HTTP 409
with `model_preparation_failed` and `native_plan_verdict_refused`
(`req_6a1f7296be14`). The configured route was
`basalt:qwen4-35b-a3b-stq3`. Preliminary admission reported accepted with
9,744,848,060 bytes available against a 17,094,934,528-byte budget after
unload planning. Native feasibility subsequently refused the plan.
The result explicitly reported `operation_not_started=true`, no retry.
No generated text or successful inference was observed. No guard was relaxed
and the request was not repeated. The first request was rejected before
dispatch because its output limit was below the documented minimum.
The focused checkout tests for Basalt plans and refusal handling passed
19 tests with 25 deselected. These are isolated tests and do not establish
successful native model execution.

## Live short hardware benchmark

One explicit `qwen3.5:2b-q4_K_M` benchmark (4096 context, 16 output tokens)
returned `SchedulerTimeoutError`, request `req_d4c55266cdcb`. It recorded
zero observed inference attempts, `request_not_sent=true`,
`operation_not_started=true`, and `wait_reason=vram-telemetry-stale`.
No retry was issued. A separate one-shot checkout `VRAMBalancer.status` probe
returned fresh RTX 5070 Ti telemetry in 77 ms (3973 MiB free). An independent
`nvidia-smi` sample earlier reported 12660 MiB free. These observations were
taken at different times and do not establish the installed scheduler's cause.
Four isolated telemetry-recovery and dispatcher tests passed. Successful
benchmark inference and model placement remain unverified.

The checkout now marks missing, failed, unavailable and over-budget VRAM
context preflight checks as unstarted, terminal and non-retryable. Previously
the benchmark could record an unknown inference count for these pre-dispatch
returns. Four regression cases verify zero observed attempts. The full
`test_hardware_benchmark_prompt_metrics.py` selection passed 25 tests.

The current checkout's nonblocking VRAM, telemetry-validity and mixed scheduler
integration selections passed 73 tests. The sampler preserves the original
GPU sample timestamp and rejects missing or expired observations. The live
Hub process was started at 19:48 local time; the isolated checkout tests do not
prove that the running process contains subsequent source changes. The
specific cause of the live stale-telemetry timeout remains unproven.

## Laya lifecycle and provenance

The lifecycle, source-provenance integration, request-scope entrypoint and
observation-provider telemetry selections passed 110 tests in the checkout.
These tests use controlled fixtures. Independent promotion labels and a
qualified live Laya checkpoint remain unverified.

## Live desktop project inventory adapter

The connected Hub returned 67 registered projects. MCP pages at offsets 0 and
4 shared inventory revision
`50af4cb1d7d65e1c8dd94857ce108b07595afd23688aaeb63525f03fd1c3d7ea`
(requests `req_6a4a6fe6d14a`, `req_a8ad70ce1e23`).
Running the checkout's `tools.desktop_project_pages.desktop_project_pages`
with `HubClient(auto_start=False)` against live HTTP returned all 67 rows,
67 status counts and no next offset. This verifies the desktop adapter's
live pagination. The rendered native window and empty/missing views remain
unverified. No desktop process was launched or stopped.

The desktop bridge, offline HTTP transport, inventory and readiness acceptance
selection passed 28 tests after correcting an obsolete fixture that returned
100 rows for a 25-row request. The original run rejected that invalid page
before the intended listener-loss scenario. The corrected test exercised
actual listener loss and local snapshot fallback. Native rendered empty and
missing views remain unverified.

## Projects egui rendering

Five compiled Rust tests passed for empty library, missing-folder filter
clicks, second-page navigation, selected missing project recovery and reload
accessibility. The tests render egui frames and inspect accesskit controls.
They ran from the existing isolated test binary
`desktop/target/current-native-verification/debug/build/local-ai-hub-desktop/20039f2385e2025f/out/local_ai_hub_desktop-20039f2385e2025f.exe`
(SHA-256 `fa612c85a30c9684bc231be74c794a7d50a382866fb85618a90f3b246db8b3d3`).
This proves the compiled fixture rendering and interactions. The installed
desktop window, OS display scaling and live visual parity remain unverified.

## Rust suite and live egui review

The same compiled test binary passed 1,501 default tests, with 19 ignored
(298.70 seconds, one test thread). The synthetic 100-row Run history benchmark
passed with 131,878 us first frame and 5,583 us warm frame at 1200x760.
Two opt-in live tests passed against the running Hub. Tasks prepared in
2.73 s and displayed in 334 ms with 25 rows and no new navigation request.
Run history reported 953 ms to prefetch, 845 ms first display, 9 ms cached
display, one background request and zero navigation requests. These are
test-process measurements, not end-to-end OS window timings.

The Czech compact live egui route review passed across 73 routes with
66 snapshots and no read failures. Live workspace controls passed across
12 routes, and selection workflows passed across 8 routes. These tests render
frames against the live read adapter and exercise local navigation and controls.
The OS window, physical display scaling and interactive native file dialogs
remain outside this proof.

The subsequent compiled candidate (SHA-256
`e7d401c3b572a57aa13c580b0dc59cf194bd5f3862281fce6ad8817efa41b674`)
passed all 67 isolated conditional-control cases and the live quick-file
search/diff test. Its live route-click test still failed with 71 of 72 expected
technical panels and searches, and no panel-close failures. The source test
is leased by the owner investigating this assertion. The original matrix and
failure evidence were saved before Hub transport recovered in
[the standalone receipt](C:/AI/benchmarks/local-ai-hub-desktop-verification-5a8b30b23f9c4b82ad80a671e1f94cc8/receipt.json).

## Knowledge lifecycle and live diff

The isolated real MCP/HTTP knowledge query, management, sync, portability,
business generation and quality selections passed 64 tests in 589.77 seconds.
The live desktop quick-file search and diff test also passed against the
compiled candidate and running Hub. This does not resolve the separate
live route-click coverage failure.

The opt-in Rust business-observation review also passed through the real
Python desktop bridge using its temporary project and normal authorization.
The tested executable was observed after the run with SHA-256
`eb118bdc57c913be3247b2ac2566363180aaed084689324ef7436f8f5fc49dce`.

The live locale/width matrix passed for English and Czech at 860 and 1280
pixels, visiting 73 routes per combination. The separate live route-click
test failed on the compiled candidate: 73 routes, 71 details panels and
71 searches were observed against an expectation of 72 panels/searches.
This is a failed coverage assertion, not proof of a specific UI defect.

A separate owner holds the source lease for diagnosis of the same test.
The tested binary has the SHA-256 recorded above; its source predates the
latest diagnostic edit.

## Model management contracts

Seven test files covering HTTP model inventory and management, availability,
residency, capability matrices, llama inventory and download opt-in passed
261 tests in 10.39 seconds. HTTP and backend interactions use test doubles.
This does not prove a live model download, load or inference.

## Model evaluation harness verification

The tool harness fixture lacked the scheduler's task_strategy argument.
The model-free T12 harness also submitted an empty model for unconfigured
profiles. It now distinguishes configured routes from synthetic scheduler
identifiers and exposes submission failures. The seven-file selection passed
120 tests with one symlink case skipped on Windows (18.10 seconds).
No model backend or GPU inference was used by these tests.

## Live transcription verification

The Windows installed English voice generated a 3.134-second synthetic WAV.
The Hub's local Whisper `base` transcription returned the exact sentence
“The blue square is left of the orange circle.” (`req_7bd9458801f5`).
The local configuration disables model downloads. The fixture remains in
`artifacts/build/verification/speech-0e63caa5250a4148a536906d32b3fea9.wav`.
This verifies one English CPU transcription, not multilingual accuracy or GPU use.

## Live vision verification

The installed `qwen3-vl:4b-instruct-q4_K_M` processed a synthetic blue
square and orange circle. The default output contract returned an empty summary
and was correctly rejected (`req_85b5071ea538`, `req_470771c37ae3`).
An explicit bounded JSON schema and a summary-focused prompt succeeded
(`req_3d16d02f092e`) with “There is a blue square and an orange circle
visible in the image.” This matches the fixture. The test image remains in
`artifacts/build/verification/vision-149a165c80d44cc6b920bd375686a6ea.png`.
This establishes one live image request, with cloud fallback disabled.

## Bounded work live recheck

A new isolated one-file work order `wo_f9faabf294dd4eca95ca` was accepted
(`req_9229c9d74248`) and failed in wait (`req_e990ca9a5929`) with
`ValueError: work planner returned an unsuccessful response`. The fixture
still contained `before`. The current checkout raises
`bounded work planner returned an invalid or unsuccessful response` for the
corresponding branch. This mismatch suggests the running service may differ
from the checkout. Its loaded module identity was not established.
No restart or repeat submission was performed. Successful live editing
remains unverified.

## Automation contracts

The five-file automation selection passed 83 tests. Seven opt-in runtime
cases were skipped because explicit Playwright MCP and WinApp CLI paths were
not configured. Chrome is installed, but the documented Playwright MCP path
and global npm location were absent. No packages were installed and no
personal browser or interactive desktop was controlled.

## Live Qwen 9B hardware benchmark

The Hub's bounded hardware benchmark succeeded for
`qwen3.5:9b-q4_K_M` on Ollama, request `req_419d42eb1632`. It observed
one physical call at 4,096 context tokens, four generated tokens, 14,104.89 ms
TTFT, 18,030.15 ms queue wait and 90.79 tokens/s. Loaded-model VRAM was
reported as 5,545,656,318 bytes. Device-wide sampled peak was 9,591,324,672
bytes and includes other GPU users. The backend reported the installed digest
`56671c2ab9385f9cfcb404638e32cd62d88e3501d44822208363c010179a3c90`.
The response exposed output length, so answer correctness was not independently
verified. One short generation gives no quality or sustained-throughput claim.
The same prompt and limits were submitted for Gemma 12B and Qwen2.5
Coder 7B. Gemma was rejected after unload admission with
`vram_budget_after_unload` (`req_17acfc6d720a`, zero physical calls).
Qwen Coder was rejected with `vram_budget` (`req_75cb7d028805`,
zero budget-recorded physical calls; inference-attempt status unknown).
No retry was issued. A comparative throughput result is unavailable.
The separate Mistral95 capacity guard remains unsatisfied.

## Magnitude integration contracts

Nine Magnitude test files passed 72 tests in 5.96 seconds, including the new
configured-runtime test. It verifies that an unadmitted request is rejected
before HTTP dispatch and no owned service starts. These tests use
isolated fixtures and owned test subprocesses. They do not prove Mistral95B
inference, native GPU placement, or throughput.

## RAG policy and ingestion verification

The fifteen-file policy and ingestion selection passed 158 tests with three
skips after correcting a stale expectation: one removed path advances the
workspace generation once. Two skips require live Ollama and one is an opt-in
synthetic benchmark. The latter was then run successfully on 128 files.
Seed throughput was 210.93 files/s. Synthetic ingestion measured 84.89 files/s
with 128 files per step and 48.15 files/s with six per step. Peak traced
memory was 9.156 and 2.014 MiB respectively. These measurements do not
establish actual embedding model throughput.

## RAG CPU benchmark

The opt-in synthetic retrieval benchmark passed. With 384-dimensional
float32 vectors and batches of at most 512 rows, the observed median times
were 21.852, 69.134 and 110.600 ms for 1,024, 8,192 and 16,384 chunks.
Peak traced memory was 2.432, 2.490 and 2.444 MiB respectively. Three samples
per corpus are insufficient for production latency guarantees. This does
not measure model inference or GPU memory.
[Benchmark receipt](C:/AI/benchmarks/local-ai-hub-rag-f1dc6c0a07e140349e9f62c1e5e76084.json)

## RAG retrieval verification

The twenty-file selection first returned 345 passed, 3 failed and 4 skipped.
Two isolated MCP/HTTP fixtures lacked telemetry and the reranker fixture lacked
a cache identity. Those fixtures were corrected. A subsequent run encountered
concurrent retrieval-observability changes, and the deadline tests then passed
41/41 against the current source. The next complete run returned 348 passed,
one failure and four skipped. The failure was an unraisable subprocess resource
warning without an allocation traceback. The isolated hybrid file then passed
77/77. The warning's origin remains unconfirmed. Three skips require Windows
symlink privileges and one requires explicit RAG_BENCHMARK opt-in.

## Client transport verification

The sixteen-file client selection initially returned 197 passed, 31 failed
and one teardown error. Unknown mutation outcomes deliberately keep
`terminal=false` to prevent fallback; the receipt tests still expected true.
The cancellation fixture also lacked the new cancel_event parameter.
After updating these fixtures the complete selection passed 228 tests
in 224.12 seconds. No production transport behavior was changed here.

## Generated assets and host hooks

Six related hook and generated-asset test files passed 93 tests with two
symlink cases skipped because Windows could not create symlinks (6.50 seconds).

## Installer and discovery verification

The six-file Windows installer/discovery selection initially returned 88
passed, 20 failed and 18 skipped. Fixtures and assertions still assumed older
action names, profile gating and a generated Antigravity plugin even when its
source was absent. The portable-copy fixture now supplies its known source
baseline. Hook guidance now explicitly mentions indexed repository evidence,
and the model capability document lists the current baseline routes.

The final selection passed 108 tests with 18 POSIX bootstrap cases skipped on
Windows (43.99 seconds). This includes isolated runtime rollback. No actual
user installation or POSIX bootstrap was executed.

## Model routing contract verification

Eight focused test files covering model routing, role selection, identity,
admission summaries, preparation without inference, project profiles and
completion routing passed 112 tests in 17.27 seconds. These tests exercise
contracts and fixtures. They do not establish live model quality, GPU placement
or Mistral95B inference.

## Preprocessing lifecycle verification

The cross-surface lifecycle, isolated lifecycle, fair scheduler, watchdog,
dispatch mode and global status coalescing selection initially returned
88 passed and 3 failed. The failures were test fixture assumptions: cleanup
is throttled and the scheduler fixture lacked the stats_json column.
The lifecycle fixture now advances a controlled clock past the cleanup
interval and the scheduler fixture includes the column. The three formerly
failing cases passed, followed by all 73 tests in the two changed files
(26.21 seconds). The six-file selection then passed all 91 tests in 128.78
seconds after the fixture changes.

## Live RAG transport and code completion

RAG workspace listing succeeded (`req_9e8ad2eced1f`), reporting 72,702 chunks
for this root and preprocessing still running. A bounded semantic search was
not sent because transport failed before write (`req_a53cf25a0888`). No search
ranking or reranker quality was established. A distinct one-call code completion
request for Qwen 9B then encountered an HTTP transport send error at the MCP
endpoint. Its execution outcome is unknown; it was not repeated. The earlier
hardware benchmark remains separate evidence and does not establish code quality.

## Live prompt rendering and one-case evaluation

`prompt_eval` rendered both single- and double-braced variables correctly
(`req_61f1b166d695`), with a 10-token estimate. A one-case `eval_suite`
using installed Qwen 9B returned exactly `4` for 2 + 2 and passed its quality
rubric (`req_6f1a2cd26352`, 20.15 seconds). This establishes one arithmetic
case only, not coding quality or broad model qualification.

A separate one-case Python clamp evaluation on the same model was rejected
for insufficient VRAM (`req_48aa26e5ede7`). The suite marked the benchmark
invalid and returned no text. No retry was issued. Code quality remains
unverified.

## Local embedding smoke on CPU

The checkout's `EmbeddingModel` encoded two documents and one query using
configured `Harfusha/local-ai-hub-bge-small-en-v1-5-code` with offline mode,
two CPU threads, isolated state and caching disabled. The 384-dimensional
vectors ranked the relevant GPU admission document first (cosine 0.8032
versus 0.2395 for an unrelated document). Total elapsed time was 14.685 s,
including model load. Runtime reported sentence-transformers on CPU with no
fallback. No model was downloaded. This is a two-document smoke test, with
no GPU, reranker or held-out quality qualification. Isolated state is in
`C:/AI/benchmarks/local-ai-hub-embedding-smoke-91ceaf1dedd441fd8a59250d56b20da0`.

## Local reranker smoke on CPU

The checkout's `Reranker` scored two documents with the configured
`BAAI/bge-reranker-v2-m3` using torch on CPU, offline, with two threads and
isolated state. The relevant document scored 0.98919 and the unrelated one
0.0000163. The run took 18.027 s including load. No model was downloaded.
State is in `C:/AI/benchmarks/local-ai-hub-reranker-smoke-4845c767977f43ed872b143216fbc214`.
This verifies one CPU ranking example. GPU placement and held-out ranking
quality remain unverified.

A separate integrated semantic RAG smoke was skipped before model loading:
only 3.61 GiB of physical RAM was available, below the 6 GiB safety threshold
for the two-model test. The individual CPU smokes passed; the integrated
combined semantic and reranking pipeline remains unverified.

A smaller isolated semantic RAG run subsequently ingested two documents
into the real SQLite-backed `RAGStore` and retrieved the relevant document
first with the configured CPU embedding model. Both ingests and the
`semantic_only` search succeeded. An adapter forwarded embedding calls to
the real `EmbeddingModel`; reranking was disabled. Elapsed time was 14.251 s.
State: `C:/AI/benchmarks/local-ai-hub-rag-embedding-87cd5367c57d4742a90a1ecf978827fa`.
A read-only SQLite check confirmed both `chunks` rows contained embeddings.
This does not establish the running Hub's semantic search or GPU placement.

The single-owner work-order and fencing regression selections passed 8/8
in 1.43 s. They cover retired tenancy rejection, canonical paths, TTL and
safe-target validation. The live bounded-work failure remains unresolved.

A separate live Python scaffold request for Qwen 2B was rejected with
`target_vram_estimate_unavailable` (`req_1c98086e4a3d`). It reported
`operation_not_started=true`, zero model and physical calls, and no retry.
The configured budget was 17,094,934,528 bytes versus 4,145,020,928 available.
No scaffold was produced.

## Integrated semantic RAG and CPU reranking

A separate isolated `RAGStore` run ingested two documents and searched
with the configured embedding and reranking models. Both ingests and search
succeeded, `reranked=true`, `fallback_used=false`. The relevant document
ranked first with score 0.98183 versus 0.0000161. Elapsed time was 28.194 s.
Both models ran offline on CPU. A test adapter released the embedder before
loading the reranker to limit peak RAM. State is in
`C:/AI/benchmarks/local-ai-hub-rag-sequential-42dc478b65b4493bbd08ffb3a98c3f0d`.
This verifies the checkout pipeline on one synthetic query with sequential
model residency. GPU reranking remains unverified.

## Live RAG ingestion and fallback accounting

The running Hub ingested one synthetic document into isolated workspace
`verification-rag-6b3f8c22a4714d09` (`req_d453d976fa91`) with one embedded
chunk. Search found it (`req_15920ad9abd5`), but GPU reservation prevented
model reranking. It returned `reranked=false`, `fallbacks` containing
`heuristic_rerank` and `reranker`, and `fallback_used=false`. The fixture
remains in that workspace for inspection.

The checkout now reports fallback use for semantic search when heuristic
reranking or other fallback stages were used. Index completeness remains
independent of a reranker-only fallback. A regression first failed on the
incorrect flag, then passed after the change. The installed Hub was not
updated. The five-file RAG selection passed 163 tests with one opt-in
benchmark skipped in 97.96 s using the project `.venv`. The initial run
with system Python lacked the required MCP version; one stale router test
fixture was also corrected. Both cases passed in the project environment. Desktop RAG search passed
11/11 additional tests.

## Diagram ingestion boundary

The live SVG ingestion request hit an MCP transport error, leaving its
outcome unknown. It was not repeated. One subsequent distinct search
(`req_674e6233799e`) returned the earlier document only and reported
`fallback_used=true`; this does not establish whether the diagram was
persisted. The synthetic SVG remains under `artifacts/build/verification`.
Four isolated diagram provenance, safe-open, work acceptance and routing
files passed 36 tests with two skips. Windows lacked symlink privilege and
FIFO creation requires POSIX. Live diagram ingestion remains unverified.

The isolated real MCP diagram test now verifies SVG text indexing and
workspace isolation. Its in-memory variant passed. The network variant
was interrupted by an `IndentationError` importing `scheduler.py` at
line 5005 during concurrent edits. The `codex-gpu` owner holds the file
lease; no changes were made to that file. Two indentation errors are
visible in `_verify_resident_basalt_dispatch`, including the post-refresh
context check. The network test needs rechecking after the owner repairs
that source. The earlier complete five-file run predates this syntax error.

The scheduler syntax subsequently compiled successfully. The complete
lexical lifecycle file then passed 4/4 in 17.85 s, including SVG ingestion,
search and isolation through both in-memory and network MCP, HTTP and SQLite.
These tests use lexical fallback without loading embedding models. The five
changed Python files also passed Ruff, and the documentation check passed
141 files with zero errors.

## Live browser capture and binary artifact metadata

A one-request loopback HTML fixture was captured through the running Hub
(`req_db03c17cc298`). The DOM and title matched, and a 4,133-byte PNG was
reported as `art_1a02aca49162d6d316ecfc14`. The capture warned that eight
page requests were denied or unavailable. The fixture server exited normally.

Retrieving that PNG's binary metadata returned HTTP 413 twice, including
with a narrower character limit. The MCP wire layer applied text-page
validation to binary metadata. The checkout now excludes binary metadata
from text-page validation while retaining the general response budget.
A real HTTP/MCP binary roundtrip regression failed before the fix and passed
after it. Four artifact-related files passed 64 tests. The running Hub was
not updated, so its binary metadata retrieval remains unverified after fix.

The browser DOM artifact was retrieved successfully as a complete 102-character
slice (`req_3753b978ee9c`). Lease regression selections passed 23 tests with
9 skips, mostly missing Windows symlink privileges and POSIX-only cases.
One live lease claim returned `project coordination id is required`; a later
claim succeeded after the checkout's project context reported a valid ID.
The cause of the transient live rejection was not established.

## Screenshot-to-vision integration

The live browser PNG was submitted once to local Qwen vision with cloud
fallback disabled and a 90-second, one-model-call budget. The request timed
out in the scheduler queue (`req_4058a199e616`, HTTP 504). It reported
`scheduler_state=pending`, `operation_not_started=true`, `request_not_sent=true`,
`outcome_unknown=false`, and zero physical calls. No retry was issued. A GPU
capacity snapshot showed an active auxiliary reranker lease of 7,350,086,468
bytes; the timeout response did not establish the specific queue wait cause.
Screenshot interpretation through the running Hub remains unverified.

At this checkout snapshot, in-memory compilation of all 688 Python files in
`src/local_ai_hub` succeeded. This checks syntax without importing modules or
proving runtime behavior.

## Vision discovery and bounded-work feature gates

An empty default vision model hid the MCP vision action even when the caller
provided an explicit model. The checkout now permits that route when Ollama
is enabled. Malformed default values still disable discovery. The vision
scheduler timeout projection now preserves its available wait reason and
execution-state flags. The running Hub has not been redeployed.

The vision orchestration selection passed 187 tests before a final fixture
adjustment, which passed separately. The feature and MCP gate selection passed
257 tests after correcting the empty-versus-invalid distinction. Work-order
submission still requires a configured text route and operator enablement.
Two gate tests now supply a text route explicitly. Existing work remains
inspectable and cancellable when execution is disabled. Ruff passed for the
changed Python files. The Hub transport failed during a proposed edit, so the
source was checked locally and the final safe correction was made in the
checkout. Live screenshot interpretation remains unverified.
A final four-file vision regression run passed 129 tests. A later GPU
snapshot reported 13,542 MiB free of 16,303 MiB. The Mistral95 admission
requirement still exceeds available memory. No inference was started.
## Evaluation and source coverage inventory

The source inventory check passed with 683 rows and no registry drift. Its
initial classifications were 314 verified, 333 not verified and 36 conditional.
These labels describe linked assertions and static conditions, not live
acceptance of every operation.

A new isolated real MCP-to-HTTP roundtrip rendered a prompt and recorded two
synthetic evaluation cohorts in a temporary telemetry database. The report
returned one matched task and the measured fixture duration. The first run
correctly rejected recording without detailed telemetry permission. With the
explicit test-only permission, nine evaluation tests passed. The inventory then
linked behavioral assertions for all three actions and classified 317 rows as
verified, 330 as not verified and 36 as conditional, with no source drift.
No production telemetry or model was used.
The same isolated MCP/HTTP test also exercised route context selection,
missing-job result handling and the brief status response. The inventory
scanner now links detail-only selectors to their projected action rows.
A separate scanner regression passed. The refreshed inventory reports 320
verified, 327 not verified and 36 conditional rows, with no source drift.
These are assertion links, not a count of fully accepted runtime features.
## Repository analysis through isolated MCP and HTTP

A temporary Git project with a two-module import cycle was indexed in an
isolated Hub state directory. MCP source slices, circular dependencies,
complexity, repository state and patch validation returned the expected
fixture results. Patch validation left the source unchanged. The first run
correctly exposed the missing index prerequisite. After indexing, eight tests
in the focused selection passed. The expanded roundtrip also passed separately.
This covers a small Python repository and an uncommitted Git state.
The existing real MCP/HTTP knowledge query test initially failed during
fixture bootstrap when a Git metadata subprocess exceeded its five-second
limit. A subsequent bounded diagnostic read completed in 1.0 seconds using the
managed runner. The isolated test then passed in 26.31 seconds. Concurrent
build activity was present, but the timeout's cause was not established.
The repository roundtrip was extended to inspect an actual temporary SQLite
schema, obtain an indexed SELECT query plan and inspect the local import
graph. The expanded test passed. The refreshed inventory now links eight
repository actions to this test and reports 328 verified, 319 not verified,
and 36 conditional rows, with no source drift. These labels remain bounded
to the assertions in the linked tests.
## Cold dependency audit and cache invalidation

The expanded roundtrip exposed a false empty dependency audit on a cold index.
Both HTTP routes now use the service boundary to refresh manifests before
reading the audit. The manifest digest participates in the cache key, so an
edited requirements file invalidates the previous result. Failed manifest
refreshes return an explicit failure. The test verified one dependency, then
two after an edit, through MCP POST and HTTP GET. OSV was disabled in the
fixture, so no current vulnerability assessment was claimed.

The focused manifest and repository selection passed 29 tests. The HTTP GET
forwarding regression also passed. Ruff and targeted diff checks passed.
The running Hub has not been updated with these checkout changes.
## Reference freshness and test selection

Twenty HTTP reference-freshness, recovery and repository-scope tests passed.
Fifty memory, incident and daemon route tests passed. These include scoped
handler tests and do not all use a running HTTP server.

The repository MCP fixture also exercised callers, callees and AST outline.
An affected-test selection fixture initially failed because its supposed test
files contained imports only. Adding actual test functions aligned the fixture
with the current static test discovery contract. The 11-test selection then
passed, including the isolated Hub integration test. No production source
index was rebuilt.
A refreshed inventory linked 13 repository actions to the real MCP fixture,
reporting 330 verified, 317 not verified and 36 conditional rows, with no
source drift. The HTTP repository baseline and dispatch selection had 78 passes
and 16 failures caused by a POSIX-only absolute-root test fixture on Windows.
The fixture now uses the platform's absolute current directory for mocked
dispatch. All 16 contract cases passed afterward.
## Prefix coverage precision

A concrete HTTP request was incorrectly credited to an entire prefix dispatch
boundary. The inventory scanner now excludes prefix rows from such evidence.
The regression tests cover both a child URL and the bare prefix. The final
source scan reports 329 verified, 318 not verified and 36 conditional rows,
with no source drift. These counts supersede earlier scanner snapshots.
The focused scanner tests passed after updating their prefix expectations.
The repository HTTP baseline, dispatch and closed-action checks passed after
correcting the Windows absolute-root fixture. Ruff passed on changed files.
## Dataset and profile MCP roundtrip

The isolated real MCP fixture now exercises environment compatibility,
dataset generation and profile digest. It found that FastMCP decodes JSON
strings before argument validation, while the repository query accepted only
text. The public entrypoint now accepts decoded objects and arrays and restores
the internal text contract. Dataset schemas are parsed before HTTP dispatch;
invalid JSON returns a contract error. The fixture verifies three generated
rows and rejection of invalid input. Two integration tests passed. Detailed
diagnostics were enabled only in the isolated fixture. The installed Hub was
not changed.
## Repository history and analysis roundtrip

The isolated Git fixture now creates its own initial commit. MCP assertions
cover dead code, hotspots, type stubs, impact, deterministic retrieval,
diagnosis and briefing. An uninitialized knowledge project returns 404 as
expected. These checks cover fixture behavior only, including the negative
knowledge path. The repository integration selection passed 2 tests, and the
question, session repair and plan contract selection passed 73 tests.
Ruff passed on the changed MCP entrypoint and integration fixture.
The same fixture also checked package audit (offline verdict remains unknown),
missing migration schema, detection of a missing SQLite column after adding a
SQL migration, deterministic rule synthesis and a one-file change split.
The updated integration selection passed 2 tests. No online vulnerability
verdict was obtained.
The initialized knowledge-project MCP/HTTP roundtrip also passed, including
cross-project isolation and incomplete catalog handling. The migration and
knowledge selections passed 22 tests. CLI dispatch and unlinked-operation
selections passed 37 tests using mocked service operations. These results do
not establish live CLI service control or desktop launch.
The repository fixture additionally passed Git history search and cross-project
graph, symbol and impact dispatch with a single authorized root. Multi-root
behavior was not established by this check.
The isolated repository test also verified patch and revert against its own
tracked file, and current versus stale SHA-256 evidence. No workspace files
were reverted. The fixture disables commit signing and hooks for its own
temporary Git commit.
The HTTP GET variants for outline, topology, dead code and Git history passed
in the isolated fixture. Cross-repository contract analysis matched one
frontend call and flagged one missing endpoint. The latest source inventory
has 683 rows, 355 verified by linked assertions, 292 not verified and 36
conditional, with no source drift. These are inventory classifications, not
355 independently executed end-to-end acceptance tests.
## Read-only SQL and HTTP analysis

The isolated HTTP fixture verified symbol references, call graph, refactor
impact and import resolution. It also read a 101-row SQLite fixture through
the 100-row response limit. A rejected write previously returned HTTP 500.
Invalid read-only query requests now return HTTP 400 with a terminal,
non-retryable response. The database remained unchanged. Eight focused tests
passed, including the restricted-mode and POST handler contracts.
The isolated HTTP fixture also saved a project setting, read the new revision
and rejected a stale revision with 409. Registered operation inventory wire
tests, static capabilities, repository scope and project configuration checks
passed 61 tests. Some checks use handler-level fixtures.
## Desktop bridge and listener-loss regression

The desktop bridge acceptance run found a stale test response containing
25 projects despite the current eight-project page limit. The fixture now
returns a valid first page before closing its temporary listener. The test
confirms the desktop discards partial results and uses the authorized local
snapshot. Eleven desktop bridge, offline transport, metrics and surface tests
passed. This does not verify a physical native GUI session.
## Event stream HTTP roundtrip

The SSE lifecycle and MCP HTTP transport selection passed 55 tests.
A new real-socket test verified task-scoped replay, delivery of a newly
published event and reconnection with Last-Event-ID. The test accounts for
the task creation event already stored by task creation. It passed.
Three real HTTP memory tests passed for project/task isolation, expiry and
TTL, and verified-worktree deletion scope. All records were temporary fixtures.
The business-state HTTP acceptance test passed its publish, rebuild, incident
and read workflow in temporary Git projects.
## Incident projection and daemon scope over HTTP

A real HTTP incident capture followed by task lookup exposed an unmarked
projection collision. The local incident used the filesystem root as its
repository key while canonical project state used the shared project ID.
Publication now sets the canonical key. Projection comparison also treats
an absent optional verified fix and an empty canonical fix equivalently.
The roundtrip verifies project-isolated incident search, rejection of a
placeholder fix, resolved incident publication, task lookup, empty daemon
listing, foreign-task denial and the diagnostics gate. The regression and
incident/projection suite passed 75 tests. No user daemon was started or stopped.
## Blackboard conflicts and bounded work admission

The isolated HTTP coordination roundtrip passed with blackboard updates,
reads, stale-version conflict and cross-project denial. The conflict had
returned HTTP 500; the handler now returns 409 with a terminal,
non-retryable response. The roundtrip passed after the fix.

The blackboard and swarm selection passed 101 tests initially, with four
work-order test failures caused by missing configured text routes in test
fixtures. The fixtures now explicitly configure a synthetic route and
enable bounded work where needed. All seven work-order HTTP/MCP command
tests passed on rerun. These use fake model services and temporary Git
repositories, so they do not prove live model-driven work execution.

## Work orchestrator regression selection

The 152-case work-orchestrator suite was checked in segments. The first
126 passed before an HTTP fixture failed admission. The fixture now
configures its synthetic model and provider before app construction.
Subsequent checks exposed a missing configured model in a capability test
and a missing config attribute in a service constructed with __new__.
These test fixtures were corrected. The remaining cases passed in
bounded reruns. No real model was called by this suite. The initial
unbounded run was interrupted after repeated fixture failures.

## Plan and question MCP roundtrip

A real MCP-to-HTTP test created, edited, deleted a planned task, validated
and archived a plan in a temporary Git project. It also exposed a missing
session_id in the HTTP ask handler for taskless questions. The handler now
forwards the supplied session ID. The MCP ask/answer roundtrip and eight
question-channel tests passed. The separate scoped HTTP test also passed
for task questions, foreign-root denial, repeated answers and conflicting
answers. No production plan or question was modified.

## Mutation candidates and reporting endpoints

The isolated repository MCP/HTTP test also generated AST mutation candidates
for a Python fixture and confirmed the source was unchanged. This generates
candidates only; it does not execute a mutation testing suite. The same run
checked HTTP test-matrix, benchmark summary and telemetry timeline responses.
Both tests in the module passed.

## Preprocessing lifecycle recheck

The cross-surface lifecycle test passed. The first combined run then failed
the HTTP pause projection assertion. The same HTTP test passed alone and
when rerun with the cross-surface test. Nine registered/isolated lifecycle
tests also passed. The initial failure is intermittent and its cause remains
unconfirmed. No production preprocessing was changed.

Three repeated isolated HTTP pause/resume tests passed after the intermittent
failure. The cause remains unconfirmed.

## Operational log HTTP paging

A real HTTP fixture wrote a temporary supervisor log, listed sources, read
two cursor pages and rejected a path-like source ID. The default diagnostic
gate returned 409 as intended. The isolated test explicitly enabled detailed
diagnostics and passed. No user log was read.

## Current hardware limit

On 2026-12-28, nvidia-smi reported RTX 5070 Ti, 16,303 MiB total,
2,737 MiB used and 13,259 MiB free, with 18% utilization. The previously
recorded Mistral95 admission requires 13 GiB plus 2 GiB headroom. Available
memory remains below that guard. No new Mistral95 inference was started and
no application was stopped. GPU availability may change.

## MCP semantic fallback, refresh and evaluation

The isolated MCP/HTTP repository test verified semantic and intelligence
queries against an indexed Python fixture with Serena explicitly disabled.
Both returned code-index results and reported the fallback. This does not
verify an installed Serena server.

An isolated preprocessing test verified refresh and business-logic requeue
using a seeded completed project. Background execution was disabled and the
queue wakeup was suppressed. The separate business refresh test passed.

The MCP/HTTP evaluation test used synthetic evaluation and generation results.
It verified baseline, regression and stable history, plus valid and invalid
Python speculative drafts. No model quality or throughput was measured.
The same MCP/HTTP test also exercised repository delegation with a real
temporary source file and a synthetic advisory response. The delegated
context contained the source symbol. No live model was invoked.
## Git and code-index HTTP reads

The isolated Git fixture verified HTTP Git status after a source change,
worktree listing, symbol lookup, symbol overview, diagnostics and
implementation lookup. The index returned the expected calculate symbol.
Both repository-analysis tests passed. These routes used the local index;
live language-server behavior was not verified.
The repository MCP/HTTP fixture additionally verified file discovery,
file metadata, structural search, synthetic secret detection without
returning the secret, dependency slicing, invariant coverage, package audit,
API extraction and reachability analysis. Two tests passed. Package audit
used bundled offline rules and cannot establish current vulnerability status.
The MCP/HTTP test also generated a regression-test skeleton from a supplied
diff using synthetic model output. It verified that the result remains marked
unvalidated and requires review. Migration drift and read-only database
preservation passed alongside 21 focused migration tests.
## Asynchronous job lifecycle

A real isolated HTTP job routed supplied text without model inference,
completed, returned its result and cancelled a delayed job. Revoking the
repository scope denied cancellation until scope was restored. The broader
async selection passed 304 tests, including budgets, replay, cancellation,
reliability and admission. Initial failures came from test configurations
without a configured text model; the affected fixtures now declare a
synthetic model. No live model was used for this roundtrip.
The additional process-crash and SQLite writer-lock checks passed five tests.
They used owned child processes and temporary databases. Their fixtures also
needed an explicit synthetic model route. Crash recovery and lease behavior
were exercised without live inference.

## Laya advisory and evidence provenance

The focused decision, advisory reuse, runtime baseline, gate, provenance and
dataset merge selection passed 137 tests. The source provenance, service
integration, observation telemetry, optional context, consent, evaluation
policy, candidate and MCP contract selection passed 225 tests.

The source provenance integration test additionally changed a temporary
source file after fetching its evidence. The retained evidence reported stale,
preserved its original text and rejected a different root. The updated
integration file passed 23 tests.

These checks used synthetic checkpoint identities and fake runtime adapters.
They establish application contracts, including evidence freshness, and
do not establish live Laya inference quality or hardware performance.

## Live bounded summarization attempt

The connected Hub accepted the corrected `assist` request with
`task_kind=summarize`, one permitted model call and a 45-second budget.
Request `req_d91e562980fa` returned HTTP 504
`request_deadline_exceeded`, with zero reported physical and logical model
calls. No summary was produced. The first request was rejected before execution
because its purpose was not a lowercase task label.

The Hub status reported an active Qwen 2.5 7B model and nominal pressure.
A separate GPU observation showed 4,559 MiB free of 16,303 MiB. Neither
observation establishes why the request exhausted its deadline. No repeat
inference was issued. The deadline check in `service_generation.py` can
replace a late result with a deadline error, so the precise predispatch
cause remains unverified.

A separate live `assist` classification of `17 * 6 = 101` returned
`incorrect` with `deterministic_arithmetic`, complete and with zero model
calls. This verifies the arithmetic route only. The focused bounded-assist,
field binding, exception boundary and language tests passed 51 tests with
synthetic backends.

The MCP-to-HTTP bounded-assist roundtrip also passed with an isolated
server and a synthetic generation response. It accepted a source-grounded
classification and rejected an invented span. This does not resolve the live
summarization timeout.

A separate selection of generation, transport, monotonic deadline and workflow
budget tests passed 118 tests. No live inference was repeated.

## Benchmark source-checkout verification

The benchmark selection initially reported 9 failures and 192 passes.
A standalone Python import resolved `local_ai_hub` from
`.venv/Lib/site-packages`. This was initially mistaken for pytest's import
behavior. A pytest session identity probe subsequently confirmed imports from
`src/local_ai_hub`, consistent with the existing `pyproject.toml` pythonpath
setting. Explicit `PYTHONPATH=<checkout>/src` was also used for reverification.
This confirms the current pytest configuration, not every historical run.

The synthetic surface benchmark now accesses the legacy RAG store through
the workspace router for instrumentation and restores the router afterward.
Its cache verification includes the reranker execution identity. The queue
probe uses a deterministic route without requiring a configured reasoning
model. Updated mock runtimes no longer falsely advertise Magnitude support,
and the embedding metric fixture supplies a successful final sample.

With the source path set, the benchmark selection passed 201 tests in
81.78 seconds. These are synthetic and local contract checks. They do not
establish Mistral 95B inference, throughput or GPU placement. The prior
source-sensitive checks need revalidation against the checkout.

A source-pinned run of the coordination, plan, SSE, repository analysis,
evaluation, async, Laya provenance, bounded assist and one benchmark test
passed 71 tests in 118.83 seconds. The pytest import probe confirmed the
checkout's `src/local_ai_hub` path. This covers those tests only.

A GPU observation showed 13,701 MiB free of 16,303 MiB. The Mistral 95B
benchmark's 13 GiB incremental requirement plus 2 GiB reserve exceeds this
observation. No large inference was started.

## Verification gate acceptance

A source-pinned selection of verification rules, command opt-in, receipt
integrity and task completion tests produced 345 passes and three failures
in 527.84 seconds. The command fixture lacked its configuration, the mocked
completion returned a non-TaskState object, and the HTTP fixture lacked its
memory audit. These fixtures were corrected.

The HTTP completion then exceeded the fixture's five-second client timeout.
A read-only check of the temporary event store showed the transition to
completed had persisted. The isolated fixture timeout was adjusted to 30
seconds. Three focused reruns passed in 24.93 seconds and Ruff passed.
This does not establish a production latency bound.

## Magnitude provider contracts

The source-pinned candidate, ownership, provenance race, scheduler, provider
safety, qualification deadline, service and transport selection passed 84
tests in 6.68 seconds. These use controlled fixtures and do not load model
weights. No Mistral 95B inference or throughput measurement was established.

A GPU observation showed 13,286 MiB free out of 16,303 MiB. This remained below
the previously identified combined 15,360 MiB requirement (13,312 MiB
incremental admission and 2,048 MiB reserve). No user process was stopped and no benchmark was dispatched.

## Model lifecycle and catalog observation

The source-pinned release, hash-switch, idle-boundary and resident-model
selection passed 58 tests in 24.90 seconds. These include controlled backend
fixtures and do not establish live unload behavior for every provider.

`ollama list` showed no Mistral 95B entry, and `ollama ps` showed no loaded
Ollama model at observation time. A metadata-only scan of canonical GGUF files
larger than 15 GiB found one file named
`NemoChonk-Nano-95B-A7B-Preview-IQ2_XXS.gguf` (27.68 GiB). Its GGUF header
reported architecture `nemochonk`, name `nano`, 41 blocks and 512 experts
with 10 selected. This does not establish Mistral provenance or compatibility.
No weights were hashed, loaded, copied or downloaded for this observation.

## Predispatch deadline evidence

A controlled scheduler reproduced loss of a definitive no-send rejection
when the parent deadline expired. The generation path now retains that
rejection for ordinary requests and preserves `request_not_sent` only when
all recorded attempts report it. Unknown or partially dispatched outcomes
remain fenced.

The regression failed before the change and passed afterward. The focused
generation policy, deadline and transport selection passed 147 tests in
49.72 seconds. Ruff passed. This reproduces an error-reporting defect; it
does not establish the cause of the earlier live summarization timeout.

## Native desktop accessibility observation

The installed Local AI Hub desktop exposed an accessibility tree with Home,
Projects, Work, Knowledge, Models, Diagnostics and Settings navigation.
After activation, the Home tree reported Hub online and cached current-work
data. A subsequent observation showed Diagnostics / Observability and a
cached preprocessing probe timeout. The attempted navigation was rejected
because user input was detected, then the window reported minimized.
The user-visible navigation was not performed by the agent. No further input
was issued. Visual layout and complete navigation remain unverified.

### Preprocessing status wire and metadata fixtures

The focused status suite returned 55 passed and one failed. The failing SQLite
fixture lacked the `paused` column used by the status reader. Added the column to
both metadata fixtures and reran `tests/unit/test_preprocess_metadata_alias_status.py`
with 6 passed. This verifies the fixture repair. The live diagnostics probe timeout
observed in the desktop remains unexplained and unverified by these tests.

### Installed desktop verification and bridge regression

The installed 8.2.1 executable ran its documented `--verify-installed` check
without changing the interactive window. It exited 1 with `hub_online=false`
and `Hub is offline`; the Projects read was not reached. Report saved at
`%USERPROFILE%\AppData\Local\Temp\local-ai-hub-installed-check-3007a8ca2a524e2e8654cf250e89db42.json`.
This observation does not establish why readiness failed or whether cached
Home status was current. No service restart was performed.

The desktop observability, bridge and installed-Laya test selection initially
returned 295 passed and one failed. A synthetic CPU worker test depended on
real host memory admission. Mocked admission in that test only. The same
selection then passed all 296 tests; Ruff passed on the changed test. This is
source-level coverage and does not resolve the installed readiness failure.

A separate compact Hub status returned `hub_online=true`. One targeted
loopback readiness reason read returned `ready=true`, `reason=ready` on port
11435. These were later observations, so the earlier failure may have been
transient. After readiness was confirmed, one additional installed check
reached Projects and exited 0 with `hub_online=true` and `projects_read=true`.
Report saved at
`%USERPROFILE%\AppData\Local\Temp\local-ai-hub-installed-check-4383b0e851b041ca9629acc8abc37024.json`.
No service restart was performed.
The source verifier now reports `Hub readiness was not confirmed` when its
probe fails. The installed binary still contains its previous behavior. No Rust
build or deployment was performed. `rustfmt --check` passed for the source file.

### Executed synthetic surface benchmark

Ran `tools/benchmark_surfaces.py` against the checkout source with 20 files,
100 RAG chunks, 3 repetitions, 5 light repetitions and concurrency 1 and 2.
The run exited 0 in 17.88 s. It reported 16 passed stages, 4 skipped, no failed
stages, and 5 supported synthetic quality checks passing. Peak process RSS was
116,232,192 bytes. Code generation, speech and vision were skipped. No inference
was requested and GPU memory was not measured by this benchmark.

Record: `C:\AI\benchmarks\local-ai-hub\surface-smoke-04042bb2df3d41b583ef101434782dec\surface-benchmark-1798424299343189900.json`.
This is a small synthetic run. Plan-grade repetitions, concurrency, matrix and
model goldens remain incomplete. A separate GPU observation showed 4,432 MiB free
of 16,303 MiB, below the previously established Mistral95 admission floor.

### Windows benchmark timeout and queue fixture repair

A larger synthetic run with 100 files, 1,000 chunks, 30 comparison repetitions,
100 light repetitions and concurrency 1/4/16/32 exceeded its 180 s timeout.
Its worker was absent while the idle launcher remained. Only the verified
launcher for this run was stopped. No user applications were stopped.

A real subprocess regression reproduced the Windows inherited-pipe wait.
The benchmark worker now redirects output to temporary files, avoiding the
pipe EOF wait on timeout. A real CLI run with the larger workload returned
`benchmark_timeout`, exit 124, in 45.29 s for a 45 s limit. It did not produce
a completed benchmark record. The timeout tests passed.

The full surface benchmark test file initially had four failures caused by
missing synthetic model configuration and mocks still targeting `reason` after
the queue probe switched to `route`. Updated the fixtures and mocks. All 95
surface tests then passed in 145.80 s; Ruff passed. A post-fix small CLI run
completed in 11.99 s with no failed stages. Record:
`C:\AI\benchmarks\local-ai-hub\surface-postfix-680d6eda81314746a8f2b673d2354d11\surface-benchmark-1798425311338492900.json`.
A medium synthetic CLI run completed with 100 files, 1,000 chunks, 3 comparison
repetitions, 10 light repetitions and concurrency 1/4/16/32. It passed 16 stages,
skipped 4, and had no failed stages. Duration 61.61 s, peak RSS 123,916,288 bytes.
Record: `C:\AI\benchmarks\local-ai-hub\surface-concurrency-4a101787e9e84c06b7dc82993a0223f2\surface-benchmark-1798425439676277900.json`.
A 1,000-light-sample run exposed HTTP 429 after the isolated server exhausted
its default request quota. The benchmark now disables the rate limit on that
isolated server only and records the policy in metadata and workload identity.
The diagnostic now includes the HTTP status and a bounded error code.

The subsequent high-sample run reached the 600 s limit and returned exit 124.
No completed record was produced. All 95 surface tests passed afterward in
129.61 s, and Ruff passed. The full matrix benchmark remains unverified.

### Live local inference benchmark

A single Hub `hardware_benchmark` request for the installed
`qwen3.5:2b-q4_K_M` model succeeded through Ollama. The prompt requested the
integer result of 17 × 19. The backend reported one attempt, 3 output characters,
25.9 ms generation duration, and 161.49 prefill tokens/s. The reported model
digest was `1e2d21a4f03ab9e4a9c1976a4b7e88f21de61d65f2c5485d8fde8942be73f1e7`.
The requested context was 4096 tokens and qualification remained unknown.
VRAM was sampled device-wide, so per-model GPU placement was not established.
This is one short prompt, without a quality suite or repeatability measurement.

The installed Ollama catalog still contained no Mistral95. This small-model
result does not establish Mistral95 integration or performance.

### Current behavioral inventory and candidate drift

The source inventory check returned 683 rows without drift. The first
behavioral gate run retained an unchanged candidate and passed 156 operations.
It found 323 operations without reviewed bindings and 25 conditional exclusions.
The generated report is in
`build/api-coverage/behavioral-run-f071cfc7873f4eacafd3f8f407c97c49.json`.

Added ten reviewed bindings for artifact reads/listing, repository source and
fenced task lifecycle operations. The targeted MCP tests passed. A second gate
run produced 132 passing selector outcomes covering 166 operations, but its
candidate changed during execution. No candidate-bound passes were accepted.
The report is in
`build/api-coverage/behavioral-run-1f62a6de11464810be97a9b949ed42a2.json`.
It still lists 313 missing bindings and 25 conditional exclusions. Shared plan
and release-check files changed during the run. The gate's identity check was
kept intact. A stable candidate and additional behavioral coverage are needed.

The binding registry was concurrently split into product-area modules. Removed
seven duplicate entries introduced during that transition, preserving the
existing module bindings. The current registry imports successfully with
167 bindings and zero stale source markers. Six focused HTTP tests and Ruff
passed. The full gate has not yet been rerun against this latest source state.

A subsequent gate run used before/after per-file fingerprints. It found 168
bound operations and 311 without bindings, with 25 conditional exclusions.
The candidate changed in eight Git-visible files, including the shared plan,
preprocessing, RAG and release documentation. The gate accepted zero
candidate-bound passes. Of 134 distinct selectors, 133 passed and one HTTP
bundle-export selector failed. Its isolated rerun passed, followed by the
same HTTP selector group passing 17 tests. The original failure remains
unexplained. The candidate gate is still unproven.

Evidence: `build/api-coverage/gate-snapshot-5f19e46c4d194b21848276ef529d98ed`
contains the fingerprints and behavioral output. The HTTP recheck log is
`build/api-coverage/http-selector-recheck-045436148d0c4ef4ad9f39c418a4808c.log`.

An additional isolated MCP roundtrip previewed, applied and rejected a
conflicting batch replacement against a temporary file. The repository MCP
source-range test file passed 10 tests, and Ruff passed. Added the corresponding
reviewed binding. The registry now loads 168 bindings. A new full candidate
gate run remains outstanding.

The MCP replacement test now claims, lists, renews and releases a lease on an
untracked file in a temporary Git repository. It verifies an unleased write is
rejected and the leased write succeeds. The test passed.

A new isolated MCP work-order test retrieved status and detail, cancelled the
queued order and waited for its terminal state. A cancelled wait reports
`success=false` with `status=cancelled`. The work-order HTTP test file passed
8 tests, and the final MCP test passed again after adding an identity assertion.
Ruff passed. The registry currently loads 176 bindings; these new bindings have
not yet been accepted by an unchanged-candidate full gate.

The MCP work-order roundtrip also submits a bounded order through HTTP with
execution disabled in the fixture, then retrieves and cancels it. The initial
submit rejection came from the fixture's disabled capability configuration.
The corrected fixture explicitly enables the capability on both sides.
The original runtime code was retained. The complete work-order HTTP test
file passed again with that runtime (8 tests). This verifies transport and
queued-order management, without claiming a live model execution.

The submit and HTTP work-order bindings passed source validation. Six MCP
tool bindings were added with scoped behavior claims. The registry now loads
184 bindings. The targeted selector run passed 13 tests.

The subsequent behavioral gate ran 141 distinct selectors successfully.
The Git-visible candidate changed during the run, so the gate accepted zero
candidate-bound operations. It reported 184 candidate-changed operations,
295 without a reviewed binding, 25 conditional exclusions and zero source
inventory drift entries. This is diagnostic evidence only. Full acceptance
requires an unchanged candidate and the remaining bindings.

Evidence: `build/api-coverage/gate-7f48eb32b4a248f496f8a46ded990b51.json`.

Four additional HTTP bindings cover swarm listing and detail, dependency
audit forwarding and affected-test forwarding. Their four focused tests
passed. These tests use service stubs to verify HTTP argument forwarding and
response serialization. The registry now loads 188 bindings. They were added
after the full gate run and have no full candidate acceptance yet.

Further bindings cover 18 HTTP POST operations and three database/test-matrix
operations. The corresponding focused runs passed 20 tests. The database
and matrix checks used an isolated Git project and SQLite fixture. Ruff and
binding source checks passed. The registry now loads 209 bindings. These
additions still need full candidate acceptance.

Six browser/vision HTTP bindings now cover capability, capture, review,
staging, commit and abandonment. Both isolated HTTP lifecycle tests passed.
No live browser extension or vision model was exercised. The registry loads
215 bindings. Ruff and source linkage checks passed.

A current inventory check found zero invalid binding sources, zero bindings
absent from inventory and zero inventory drift entries. Three further bindings
cover chat, cold metadata and reason fallback through the HTTP adapter.
The synthetic Ollama loopback test file passed all three tests. The registry
now loads 218 bindings. These tests do not establish real model inference.

Six more bindings cover repository reads, memory, query expansion and lease
lifecycle. Source linkage and Ruff passed. The focused HTTP group initially
failed one of 18 tests intermittently with memory_lookup_deadline_exceeded.
The immutability test now uses a scoped 10-second lookup allowance to tolerate
Windows Git latency. Production retains its one-second deadline. The complete
focused group then passed all 18 tests. The test reports warning codes on
failure. The registry loads 226 bindings. Full candidate acceptance remains open.

The next full gate kept the candidate unchanged and accepted 176 operations.
It found 253 unbound operations, 25 conditional exclusions and 50 operations
whose test report was unavailable. All 37 affected selectors belonged to the
large HTTP test file. The runner now splits each file into batches of at most
six selectors while retaining the two-process concurrency limit and the
180-second per-process deadline. The runner regression tests passed (13 tests).
All 37 affected selectors passed in the bounded recheck. This recheck alone
does not establish candidate-bound acceptance.

Evidence: `build/api-coverage/gate-e098db77e0a249559a8e052254fb7c1e.json` and
`build/api-coverage/selector-batch-recheck-e098db77.json`.

A subsequent full gate ran 172 selectors successfully, but the candidate
changed and no operations were accepted for that candidate. It reported 253
unbound operations and 25 conditional exclusions. Evidence is
`build/api-coverage/gate-fe01228804a14889bd67f5f62d8e9b01.json`.

The gate now reports up to 100 changed candidate paths, including index
changes, without exposing file contents. Prefix routes can no longer be
accepted from one example. A source-inventory regression had expected a
prefix link despite the scanner deliberately rejecting prefix links. The
expectation was corrected. Sixteen focused gate and inventory tests passed
after the fix, and Ruff passed. The full inventory test run before this fix
had 775 passes and one failure.

The following full gate ran 169 selectors successfully. It accepted zero
operations because 11 Git-visible files changed during the run. The new
candidate diagnostic lists those paths, including scheduler, Ollama and
performance-probe work. The gate reports 243 unbound operations, 14 prefix
boundaries requiring concrete coverage and 25 conditional exclusions.
Evidence: `build/api-coverage/gate-4ba1edac0e844a7ab96890ee0f9895b6.json`.

Subsequent focused checks added reviewed bindings for repository analysis,
Agent OS plans, evaluation and async job control. The async test uses real
MCP and loopback HTTP with an isolated SQLite queue; dispatch is intercepted,
so it does not prove model execution. The lifecycle and gate tests passed
(18 tests). The registry contained 277 bindings with valid source markers.
These are source links and focused test results. A fresh candidate-bound gate
has not accepted these additions yet.

The next full gate ran 172 selectors successfully, but 12 files changed
during execution. It accepted zero operations for the candidate. It reported
195 operations without reviewed bindings and 14 prefix boundaries, plus 25
conditional exclusions. The changed paths and diagnostic outcomes are in
`build/api-coverage/gate-12954ebfcb5d469e8e526e0e79f0d3b0.json`.
A subsequent focused capability projection test and gate tests passed
(11 tests). The registry then contained 278 valid source links. These
additional links remain subject to a stable-candidate gate.

The source inventory previously marked every path in a mixed condition
as a prefix if one path used startswith. Classification now distinguishes
each route literal and ignores unrelated startswith calls. The log sources
and tail routes are exact; a real loopback test covers authorization,
pagination, stale cursors and path rejection. The source inventory passed
with no drift, and 771 inventory/gate tests passed before two new route
regressions were added. Both regressions and the live log test passed.
The subsequent inventory found 13 prefix routes, including browser OPTIONS,
with no source drift. Actual prefix dispatch remains separately unverified.

Four repository HTTP bindings now point to the isolated Git-project
roundtrip. Its test and the gate tests passed (12 tests); all 282 source
markers were valid at that check. The browser preflight test also passed
for a configured origin on a synthetic browser path and returned 403 for
an unlisted origin. This samples namespace behavior and does not establish
complete browser prefix coverage.

The isolated MCP/HTTP session-memory test now covers record, get, find,
delete, cross-session denial and rejection of global promotion. A separate
Git-backed task fixture covers blackboard update, read, merge and delete.
The combined Agent OS and gate checks passed 36 tests. All 290 registry
source markers were valid and Ruff passed. Successful memory promotion
and stable-candidate acceptance remain unverified.

An isolated Git-backed MCP/HTTP incident test now previews and records
a fixture incident, finds it, and obtains the verified-fix retry decision
from its fingerprint. The test passed. Gate regression tests and Ruff
passed; 293 source markers were valid at that check. The incident decision
registry entry now points to the Git-backed roundtrip.

The MCP pubsub test additionally verifies durable sequence cursors,
topic separation and sender identity. Five pubsub tests passed. Private
session and Git-backed task question/answer lifecycles also passed.
The gate regression tests and Ruff passed; 295 source markers were valid
at this check. Stable-candidate acceptance remains open.

The isolated MCP/HTTP semaphore test verified contention, owner-only
release, status and subsequent acquisition. The event wait test verified
filtering and immediate timeout, synchronizing on the actual subscription.
Both passed. Ruff and 14 gate regressions passed, with 299 valid source
markers at the time of the check.

### Live Ollama hardware benchmark

The Hub ran the same Python-function prompt with a 128-token cap and
4096-token context on the RTX 5070 Ti. Backend timestamps and request IDs
identify the observations below. These are single runs under varying load.

| Model | Result | TTFT | Generation rate | Loaded VRAM | Request |
| --- | --- | --- | --- | --- | --- |
| qwen3.5:2b-q4_K_M | 128 tokens | 2908.88 ms | 271.59 tok/s | 1,604,939,937 bytes | req_e8d6a4ec68a1 |
| qwen2.5-coder:7b-instruct-q4_K_M | 123 tokens | 2861.08 ms | 141.49 tok/s | 4,647,592,917 bytes | req_aecc6585ab6d |
| qwen2.5-coder:14b-instruct-q4_K_M | Admission rejected, target estimate unavailable | — | — | — | req_75abba1293d6 |

The successful runs report observed backend token counts and loaded-model
VRAM. Peak VRAM is device-wide and cannot be attributed solely to the model.
The benchmark does not expose generated text for correctness grading. The
14B response was nonterminal and retryable, with inference attempts unknown.
It was not repeated or bypassed. The installed Ollama catalog contained no
Mistral95 model. No weights were downloaded. Model identity and calibration
must be established before a comparable 95B run can be reported.

A live completion attempt exposed an MCP contract mismatch: the handler
forwarded `language`, but the action contract rejected it. The contract now
allows it, and a registered MCP regression verifies forwarding. The focused
completion, routing and execution-budget suites passed 136 tests; Ruff passed.
Subsequent code-completion requests for 2B and 7B were rejected before
inference by VRAM admission (unknown target estimate and insufficient budget,
respectively). These requests were not retried. Generated-code correctness
therefore remains unverified.

### Latest full behavioral gate

All 177 selected tests passed diagnostically. The candidate changed in 29
Git-visible paths during the run, including scheduler, retrieval and desktop
sources. The gate therefore accepted zero operations. Its result lists 173
operations without reviewed bindings, 12 prefix boundaries and 25 conditional
exclusions. Evidence is
`build/api-coverage/gate-5dd38f38eca14d63bcc18477321cc788.json`.
No source drift was reported by the inventory. This run does not establish
stable-candidate acceptance.

The isolated Git-project MCP test now records actual HTTP POST dispatch for
eight repository analysis routes and checks their domain results. Both tests
in that file passed. The source inventory classified all eight as exact
routes, with no drift. A second run verified 18 additional dispatch paths. The registry then
contained 325 valid source links.

The same Git fixture also verified cross-project, patch/revert, dependency
audit and outline HTTP dispatch. Two tests passed. Three additional unbound
operations were linked, bringing the registry to 328 valid links. The
inventory had no drift and 14 gate regressions passed.
Ruff passed. A new full candidate gate has not accepted these additions.

An isolated MCP/HTTP learning test created a candidate, rejected a skipped
transition, advanced through replay, shadow, canary and approval, and rejected
an unsigned promotion without changing the stored status. The fixture enables
full telemetry in its temporary operator configuration. The default telemetry
gate rejected the first attempt as designed. Successful signed promotion and
production model improvement remain unverified.

HTTP roundtrip tests also checked incident listing with resolved filters,
cross-project isolation and invalid filters. Daemon listing checked an empty
result, cross-project denial and the detailed-telemetry gate. Both tests passed.
A running daemon remains a separate acceptance case. A real task-scoped SSE
connection also delivered a newly appended event and resumed after
Last-Event-ID without replaying the earlier event. The first unscoped request
was rejected; the passing test uses an authorized task and repository.

The source-outline HTTP test exposed a missing file returning 500. The
outline result now classifies missing files as 404 and outside-root paths as
403, with terminal, non-retryable errors. The isolated Git/HTTP and source
tests passed (17 tests). Ruff passed.

Registered-operation inventory was exercised through a real HTTP listener,
the source desktop bridge and MCP. Tests compared paginated results for
jobs, work orders and swarms, checked project partitions and finalizing
state, and rejected invalid or duplicate query parameters. The three
focused test files passed 35 tests. This uses isolated fixture state.

A live repository search returned `reranker_outcome_unknown` with
`cleanup_unconfirmed=true`, `terminal=false` and request
`req_b7b2799ba128`. Search results were not verified. The operation was
not repeated because worker cleanup was unconfirmed. This does not establish
a successful live rerank or prove that its GPU lease was released.

The subsequent full behavioral gate wrote
`build/api-coverage/gate-c6ced553f6f249638c6ef320fd5b57bf.json`.
All 181 executed selectors passed. The candidate changed in 26 paths during
the run, so the gate accepted zero operations. It reported 329 candidate-bound
operations, 137 without reviewed bindings, 12 prefix boundaries and 25
conditional exclusions. Inventory drift was zero. This run cannot establish
stable-candidate acceptance. No other owners' changes were reverted.

The isolated HTTP wire test additionally checked plan-catalog pagination,
invalid page size and stale registry revision rejection. It passed with Ruff.

The Git-project MCP test also exercised map, profile, investigation, call
graph, inheritance, refactor impact, skeletonization and rename preview.
It checks that preview leaves the file unchanged. Semantic and intelligence
results used the deterministic fallback with Serena disabled. Package audit
reported unknown status and warnings. Secret scanning detected a synthetic
fixture without returning the secret. Two tests and Ruff passed.

A subsequent test exposed a stale API inventory after a new source file
appeared. API inventory now obtains a fresh repository fingerprint on initial
extraction. Continuations remain cache-only and use the last exact observation.
The live MCP fixture verified a new FastAPI route and two revision-bound pages.
Security audit and reachability analysis also ran on the fixture. The three
focused files passed 28 tests and Ruff. Continuations cannot detect changes
that have not yet been observed by the tracker.

Plan initialization, task deletion, validation and archiving passed over
MCP/HTTP. The steering test now binds an actual persisted task through MCP,
rejects a mismatched session and reconciles the plan and specification.
The plan roundtrip and steering suite passed 51 tests with one POSIX-only
skip on Windows. The changed HTTP steering test passed again separately.

The isolated MCP swarm test verified dispatch, list, status, role transitions
and cancellation. Reviewer approval rejected caller-reported test success
because no matching trusted command evidence exists. The rejected step left
the swarm in REVIEWING without a receipt. The HTTP error now reports 409
and `trusted_swarm_evidence_required` instead of 500. The focused test and
Ruff passed; 76 existing swarm/durability tests also passed. Successful
approval with trusted evidence remains unverified. The test command was
executed by the fixture separately, so the swarm did not attest its execution.

The indexed Git fixture also verified POST symbol lookup, symbol search,
file outline, callees, inheritance implementations and declaration lookup.
A missing declaration returned 404 and invalid callee pagination returned
400. Both repository-analysis tests passed.

The isolated MCP/HTTP async retry test passed. A safe queue failure created
one new linked job and executed it once. An uncertain outcome and a different
repository root were rejected without another execution. The executor was a
fixture, so this does not establish model inference or production recovery.

The isolated HTTP artifact/evidence roundtrip passed. Listing and retrieval
returned the stored artifact. Evidence verification reported current content,
then stale content after the fixture changed the source file. The stored
evidence also lost source verification. No external files were accessed.

A separate direct HTTP plan lifecycle now passed alongside the MCP
roundtrip. Initialization, creation, validation and archival persisted the
archived lifecycle in a temporary Git project. Both tests and Ruff passed.

The isolated Git repository analysis suite now also checks the HTTP paths
observed for map, profile, investigation, call graph, refactor impact,
skeletonization, reachability and API specification. Both tests passed with
Ruff. Refactor impact uses /api/refactor_impact. The fixture verifies local
analysis results and routing, with external inference disabled.

Workspace memory HTTP lifecycle passed with 16 focused tests and Ruff.
The test exposed missing entries and version conflicts incorrectly reported as
HTTP 500. The HTTP adapter now returns 404 for missing entries and 409 for
version conflicts, with stable error codes. Workspace isolation, search and
deletion were checked against temporary state.

Four HTTP acceptance selectors passed for partial batch delivery, named
source routing and plan steering reconciliation. The model-facing services
in the delegation and solve tests were stubbed. Plan reconciliation used
persisted temporary task and plan state.

Five supplied-task HTTP cases passed for assist, vision, scaffold,
speculative draft and transcription. They verify dispatch with fixture
services and rejection when a requested journal is unavailable. Actual
generation and transcription were not exercised in these cases.

The scoped mock-generation and rename MCP/HTTP test passed. It now records
the actual HTTP routes and verifies that the generated mock and applied
rename stay within the temporary project. Outside-root requests were denied.

The MCP transcription test passed with a temporary WAV and fixture
transcriber. It verifies the audio path and Czech language hint reach HTTP.
Speech recognition quality and the real transcription runtime remain untested.

The MCP candidate and session memory lifecycle tests passed. Forged candidate
promotion and unauthorized memory promotion were rejected. These checks cover
denial and state preservation; successful privileged promotion remains unverified.

The full behavioral gate completed against an unchanged candidate.
Report `build/api-coverage/gate-5ee770e10a3c4749a4e4447c8d8a19bc.json`
records 395 passed operations across 193 selectors, 71 operations without a
reviewed binding, 12 prefix boundaries requiring concrete coverage, and 25
conditional exclusions. Source inventory drift was zero. The gate exited 1
because coverage is incomplete. Candidate identity was
`e6070b4efe54b775b34d9a28f51ebebb152388b814739ed622a7f9ff4c98c98f`
at HEAD `b68dd4d4dfec12b769c54b115ab19a0daf513354`. The report is local
and ignored by Git. This documentation update occurred after the snapshot.

The HTTP batch replacement test found missing target text reported as 500.
The adapter now reports 409 for missing targets and CAS conflicts, and 422
for ambiguous targets. Preview and rejected edits left both fixture files
unchanged. Successful application updated both files. The focused suite
passed 23 tests and Ruff. These changes postdate the gate snapshot above.

An isolated HTTP coordination test passed. It checked semaphore acquisition,
contention, status and release, then delivered a filtered event to a waiting
HTTP request. The test synchronized on subscription before publishing.

The MCP fast context and bounded repository pipeline test passed with local
models disabled. It retrieved the fixture symbol and completed map and profile
steps. Adaptive model-ranked context was not exercised. The same test also
generated a deterministic test scaffold through HTTP. The scaffold explicitly
requires review and is incomplete. Model-generated tests remain unverified.

The isolated Git analysis suite also passed import resolution, test inventory,
call-graph diff, dependency slicing, security audit and symbol callgraph
checks. The test recorded the corresponding HTTP dispatches. Ruff passed.

MCP task creation and completion verification passed against persisted
temporary state. Verification correctly reported unsatisfied criteria without
receipts. The session-bound cancellation test also passed.

Read-only HTTP checks passed for desktop resource attribution, scoped
preprocessing status and security audit. Maintenance GET requests returned
405 with Allow: POST, and the favicon route returned its intended 404.
The resource check measured this process tree without a shared model backend.

Maintenance POST tests passed with isolated SQLite files. Optimization counted
one successful database, purge removed only the stale fixture entry, and
error resolution succeeded in minimal telemetry mode. The latter exposed a
missing telemetry schema: minimal mode now resolves in-memory events without
creating a database when no persistent store exists. Nine focused tests and
Ruff passed. The optimization counter was already corrected in the shared
checkout by the time its regression test ran.

HTTP mode control rejected an invalid mode and preserved the active mode.
Swarm step and cancellation routes were observed during the MCP lifecycle.
No transition to a resource-restricting mode was performed.

MCP task sync initially omitted the repository root, causing scoped export
to fail. The adapter now forwards the root. The isolated test verified
task-scoped export and HTTP 403 for global import. The security boundary
remains in place. The focused sync suite passed 27 tests and Ruff.

The learning and completion tests now also assert the observed HTTP routes.
Both passed with persisted temporary state and Ruff.

The large task context recovery test passed in both diagnostics modes through
MCP and HTTP. It checked exact artifact identities and bounded responses.
The two cases took approximately 115 seconds.

The MCP route test returned the matching source line without a configured
model. MCP preprocessing refresh and business-logic refresh passed against
isolated state. The latter verified queueing after a fixture state change,
with background execution disabled.

## Additional practical checks

On 2026-12-28, the desktop HTTP bridge exercised scoped session briefing and
plan binding, including wrong-root and stale-revision rejection. Persisted
task rollback passed with isolated database and file state. The same run found
the conversation continuation fixture enabled a retired configuration key.
The fixture now enables the current task/model keys and the production-route
transcript test passes with a deterministic fake generator.

An isolated Git repository passed HTTP worktree listing, merge simulation and
prune. The test confirmed the working tree, index and HEAD remained unchanged.
An installed Chromium browser captured a local loopback fixture through MCP
and HTTP, including a DOM and screenshot artifact. The authorized purge route
then removed one capture bundle while retaining artifacts shared by another.
The combined Agent OS behavioral binding module passed, 45 tests in 252
seconds. Ruff passed for the changed gate, test and conversation fixture files.

A real bounded compression request was rejected before inference with
`model_preparation_failed` and `native_plan_ram_reserve_low`. It recorded
zero model calls. The request allowed one call and no retry. No inference
quality or runtime model behavior is established by that attempt.

The last complete surface gate remains tied to its earlier candidate hash and
reports 395 passing operations, 71 unbound operations, 12 prefix boundaries,
25 conditional exclusions and zero drift. Since then, the registry has 451
reviewed bindings. All selectors parse and all operation markers resolve, but
21 operations from that older snapshot still lack a binding. The changed
candidate has not yet passed a new full gate, so these numbers are inventory
evidence rather than current acceptance. Model-backed generation, review,
compression, embedding and evaluation remain unverified at runtime. Dangerous
task-repair/budget/reap paths still require their explicit authorization and
were not invoked against live state.
were not invoked against live state.

After synchronization, the cooperative shutdown suite passed 7 tests. It
verified owner-exit handling, transient owner loss, shutdown
cancellation, and leaving external Ollama untouched. Resident vision preparation
also passed all 7 tests using a synthetic runtime. It covered role validation,
scheduler rejection, cancellation before native load, load-error handling and
HTTP host authorization. The route test initially had a missing fixture and a
stale response expectation while that test file was being edited. The
integrated fixture now passes in isolation and in the full module.

The full behavioral gate has not yet produced a valid current-candidate result.
Three post-sync attempts detected concurrent changes before their snapshots
could be accepted. The latest candidate changed HEAD and nine paths during the
run. The report is at build/api-coverage/gate-ba7f849a79034fe88ea9ddfd6d5fbae2.json
and is explicitly not acceptance evidence.

The llama.cpp routing module passed 46 tests and 37 subtests using synthetic
routing inputs. These checks cover route selection and request policy. They do
not prove model load, GPU placement, inference quality or throughput.

Desktop/MCP project parity and resume inventory passed 2 tests. The result is
limited to the checked resume and project-selection cases. No deployment,
external model call or physical device claim follows from these unit tests.

After the resident-vision budget fix landed, the resident-vision preparation,
execution-admission and request-budget suites passed 93 tests in 4.10 seconds.
This verifies request admission and budgets with isolated test backends. It
does not show actual model load or successful inference.

Agent State bundle and memory operations passed 25 tests in 54.39 seconds.
These use temporary repositories and state stores. They do not establish
multi-machine synchronization or deployment behavior.

The next full-gate attempt was also invalidated by a concurrent HEAD change
and four modified paths. Its non-acceptance report is
build/api-coverage/gate-db606cb346e542bf9c3609ca9b7cb520.json.

A later targeted batch for configuration numeric limits, RAG recovery,
scheduler CPU capacity and release setup passed 46 tests in 3.25 seconds.
These checks exercise isolated fixtures. The full gate then observed ten
concurrent changes, including configuration, RAG maintenance and scheduler
paths, so its result remains non-acceptance evidence in
build/api-coverage/gate-91cf0103371b4c1cacd3518885a94816.json.

MCP coordination acceptance passed 142 tests in 21.75 seconds. It covers
persisted task operations, fencing, rollback, failure signaling, merge
simulation forwarding and coordination error paths. Mock-forwarding cases do
not prove an external worker or multi-host run.

After the latest configuration and preprocessing edits, 46 config, RAG,
scheduler and release-setup tests passed in 2.59 seconds. Preprocessing cache
identity and watchdog daemon tests passed 15 cases in 8.89 seconds. These are
isolated behavioral checks. The full gate remains candidate-invalid because
other active edits continue to change HEAD and source paths during its run.

A valid unchanged-candidate surface gate completed at HEAD
38f8731fd68726d8a70c84a0f4888cdd783bac30. Snapshot SHA-256:
02fb05ba4f7ad1f246b71a0f701873b634bbbb07b8f396ee6ef5152e82e5a810.
Report: build/api-coverage/gate-da9c4c1a5d9f4272980560bbbf45bcad.json.
It recorded 337 passing operations, 108 failed selectors, 22 uncovered
operations without reviewed behavior bindings, 12 prefix-only boundaries,
25 conditional exclusions, zero drift. The 108 failures were not 108
independent API defects: 104 mapped to one repository-analysis integration
selector. It called history without root. The MCP validator now forwards the
validated root. The isolated repository-analysis test and Git history/log
tests passed after repair. Gate predates later worktree edits; not current
candidate acceptance.

Resident benchmark inventory fixture now uses raw Ollama /api/ps fields
size and size_vram; isolated HTTP inventory case passed. RAG workspace-list
fixture now matches current pagination and workspace identity contracts.
tests/test_rag_work_operation_acceptance.py passed 16/16 after fixture repair.
Invalid or incomplete workspace identities remain rejected with terminal 502;
this protects against presenting unverified workspace records as valid.

Current candidate has no valid full-gate rerun after these repairs. The 22
unbound and 12 prefix-only operations remain without full behavior coverage.
Runtime model-backed routes, live provider availability, GPU placement,
inference quality and throughput, and multi-host behavior remain unproven by
these isolated test results.these isolated test results.

Live read-only MCP smoke on the connected Hub returned version 8.2.1 and
hub_online=true. Ollama reported online and VRAM pressure nominal, but
active_model was null and model capabilities were grey; no live inference,
residency or quality claim follows. Request req_9d7e1f3af5ed.
A real RAG list page returned success with total=48, limit=1, offset=0.
The first row was the registered .local-ai-hub workspace, root_available=true,
with 4,570 files and 279,476 chunks. Its preprocessing phase was
serena_optional/status=queued; listing does not prove that work completed.
Request req_d241b017671b. Codex client_status also returned success and
reported the stdio MCP surface and integrated AGENTS.md instructions.

Live repository MCP history_search and git_log each returned success for the
explicit current root with max_commits=1. The first matched a commit in diff
content; the second returned the latest commit. Both correctly report
complete=false and commit_limit_reached at this bound, so they prove route
execution and root forwarding, not complete history. Requests
req_1dd37e9833b3 and req_a744941f542f. The same Hub status snapshot reported
five process-scoped unconfirmed MCP delivery events and queue_depth=0. It did
not identify those events, so their cause and delivery outcome remain unknown.

The current working-tree llama.cpp route-identity change was checked after it
appeared in shared status. tests/test_llama_cpp_routing.py passed 46 tests and
37 subtests; Ruff passed for the router and routing suite. These are synthetic
routing checks. They do not prove actual device placement or inference; the
live status above had no active model.

A bounded live hardware_benchmark request for qwen3.5:9b-q4_K_M then completed
through Ollama with verified context qualification, one physical call, 21
prompt tokens, 7 output tokens, 22.035 s TTFT, 5.463 s load and 51.36 output
tokens/s. Digest was backend-reported as
56671c2ab9385f9cfcb404638e32cd62d88e3501d44822208363c010179a3c90. Hub measured
5,715,808,746 bytes for the loaded model. Device-wide sampled peak was
16,142,827,520 bytes; this includes other device use and is not attributable
solely to the model. Final sample showed 740 MiB free, 95.46% pressure,
critical pressure, while the initial sample showed 7,170 MiB free and nominal
pressure. `ollama ps` confirmed the 9B model at 100% GPU, 4,096 context,
5.7 GB, retained until its idle timeout. No further inference was started.

A qwen3.5:2b-q4_K_M benchmark was rejected before dispatch with
target_vram_estimate_unavailable and operation_not_started=true; model-call
count was zero. A gemma4:12b-it-q4_K_M request was rejected by VRAM admission:
9,126,805,504 incremental bytes estimated against 8,007,974,912 admitted bytes;
budget counters showed zero model calls, while inference-attempt status was
unknown. Do not retry either unchanged request without fresh capacity evidence.
The Ollama catalog contained no Mistral95B entry, so that model was not
benchmarked or pulled.

The first Hub status snapshot after the successful inference reported
active_model=qwen3.5:9b-q4_K_M and vram_pressure=critical. It explicitly
marked active_model_is_residency_proof=false; the 100% GPU placement claim
above comes from `ollama ps`. The same status reported
dependency_status.preprocessing.status.degraded=true without exposing a
cause. The process-level unconfirmed MCP delivery counter rose from 5 to 7
across status snapshots; neither snapshot identifies those events. Current
preprocessing degradation and delivery outcomes remain unresolved.

A root-scoped read-only GET of /api/preprocess/status returned the current
project error with request_id a11b8450ece9476391414c192f336f97:
status=error, index_status=error, error_code=checkpoint_outcome_unknown,
recovery_action=inspect_unknown_outcome, paused=true. No project was queued
or running. The response showed 4,580 registered files and code-index files,
but content_ready=false and overall preprocessing progress at 20%.
error_class and checkpoint details were absent from the public response;
no automatic resume or retry was sent.

The current modified `tests/test_rag_index_recovery_injections.py` passed 3/3 in 3.43 seconds (SHA-256 `62dfc5a7ecd4fa8bd03d72dd5b11cf5c1d4ea0be636e4272e6b395aa3f8dd75e`). These tests verify source-change recovery in isolated temporary state; their rollback assertions check `indexed_paths()` and do not resolve this live `checkpoint_outcome_unknown` state.

A separate `tests/test_rag_maintenance_publish_rollback.py` regression passed 1/1 in 1.42 seconds (SHA-256 `c3c4d8ee487bce35882f835083d514201f1e8f1fb685833e6cedf6bb8790d91d`). It changes the source after staged writes and confirms `source_changed_before_publish` plus zero rows in `chunks`, `files`, and `project_file_owners`. This gives direct DB rollback evidence for the maintenance path.

The current deterministic source inventory now reports 688 rows with no
source drift. The first `--check` found stale generated coverage artifacts
with 682 prior rows; `--write-report` refreshed only ignored
build/api-coverage/API_COVERAGE.md and API_COVERAGE.json, verified ignored by
.gitignore. A subsequent `--check` passed with coverage_matches=true,
artifact_matches=true and 688 rows. This proves generated/static inventory
consistency only. The older 680-row asserted-test linkage counts above are
historical; A current in-memory `coverage_rows(_findings(collect_inventory(Path.cwd())))`
calculation found 394 rows linked to an asserted behavior test and 294
metadata-only rows. Metadata-only counts: 39 HTTP GET, 1 HTTP OPTIONS, 140
HTTP POST, 7 MCP coordination actions, 3 repository actions, 2 task actions,
45 HubClient methods, 42 HubClient targets, 8 CLI operations and 7 feature
gates. These are static linkage counts, not full runtime acceptance; linked
tests may cover only one branch. The current behavioral gate still exited 1
with uncovered rows, and its complete per-operation output was not retained.

The full `--check-behavioral` command then ran once on candidate SHA
e8179d9aeb203d59e7a9b0a8852998367181ed44ab4cc72cfb9451287fbbc3c3. It
reported candidate_unchanged=true and drift=[], but exited 1 with uncovered
operations. The serialized result exceeded the tool response envelope and the
command did not persist a gate artifact; exact pass/failure/uncovered totals
and the complete per-operation result set are unavailable. The visible tail
included concrete HTTP prefix rows and routes without reviewed behavioral
bindings. This is not a full acceptance pass, and historical counts from older
snapshots do not apply.

## HTTP route acceptance follow-up

The focused tests/test_http_route_operation_acceptance.py run completed with
110 passed and one failed in 549.40 seconds. Its only failure was the
Git-process-count assertion for the 25-task page. The endpoint returned the
expected 25 tasks and continuation offset, but the test instrumented
subprocess.run; current snapshot verification launches Git through
process_utils.popen_managed via run_hidden, so the counter observed zero.
The focused case reproduced in 13.42 seconds. The test now counts that actual
process entry point, and the same case passed in 13.89 seconds. The other 110
cases passed in the full run. I did not rerun the full file after this
test-only correction. This verifies the bounded process-count assertion and
page projection fixture, not every live HTTP route or task-store concurrency
path.

## Behavioral gate rerun with captured output

A second `tools/surface_inventory.py --check-behavioral` run exited 1. Its
captured output reported the same HEAD before and after, but candidate SHA
changed from `51f203e4ef85c50d1d1cb14e3fc4e2d78ea3e71e838d8ee0a50fba91b869ac84`
to `ab5a62f2e242daff9bf838a5eba88610a171cf2f1ffeb784a905c19f9d72f701`.
The tool identified concurrent changes in the registered plan and
tools/candidate_check.py. This gate run cannot be treated as evidence for one
stable candidate; its per-operation results are retained only as diagnostics.
The full captured record is an ignored file under
build/api-coverage/behavioral-gate-resume-20261227.log.

The `client_status` row is now linked to the default-client behavior test.
`tests/unit/test_mcp_client_status.py` passed 4/4 (default, OpenCode, Claude,
Codex), and `tests/test_behavioral_surface_gate.py` passed 10/10 after the
binding change. The live client status route had also succeeded in an earlier
Hub smoke. This closes that specific linkage gap; it does not make the drifting
full gate run acceptable.

## Task budget action follow-up

`tests/test_agent_task_budget_increase.py` initially reported 43 passed and
one failed in 61.41 seconds. The failure was a too-narrow test double for
`HubClient.post`: `HubClient.coord` passes a timeout for task actions, while
the test lambda accepted only path and payload. The mock now accepts forwarded
keyword arguments. The failed case then passed 1/1 in 1.65 seconds and the
whole file passed 44/44 in 50.30 seconds. The reviewed binding now points
`local_ai_coord::task_budget_increase` at that SDK payload test; the behavior
surface gate check passed 10/10 after both new mappings. These are isolated
fixtures and adapter payload checks. No live task budget was changed, and
operator-authorized budget increase behavior remains untested end to end on a
real task.

## MCP coordination operation follow-up

The full `tests/test_mcp_coord_operation_acceptance.py` fixture suite passed
142/142 in 28.31 seconds. Reviewed bindings now cover the task failure,
zombie-reap recovery-flag, and simulated-merge branch-pair adapters from that
suite. `tests/test_behavioral_surface_gate.py` passed 10/10 after these
bindings. These tests use isolated or mocked task/branch state; they prove
argument forwarding and validation, not live recovery of a real zombie task,
a real session repair, or a real merge.
`tests/test_task_session_repair.py` passed 8/8 in 15.79 seconds. The reviewed
binding links `local_ai_coord::task_repair_session` to its MCP forwarding
case. The same fixture file also checks repair refusal and concurrency rules.
No live task session was repaired; real operator authorization and actual
service state remain outside this proof.

A focused MCP fixture for `session_briefing` now checks that root and the
`active_tasks` selection reach the coordination service and the response is
projected. It passed 1/1 in 3.07 seconds. The reviewed binding gate passed
10/10 after this addition. This verifies adapter forwarding and output shape;
the service's real cross-project task scan is covered separately only by its
existing isolated service test.

## Doctor HTTP diagnostic gate

`POST /api/doctor` returned 409 with `error_code=detailed_diagnostics_disabled`
under the fixture's default minimal telemetry, and the mocked `run_doctor`
service was not called. This is now a reviewed route binding; the focused test
passed 1/1 in 8.74 seconds and the binding gate passed 10/10. Attempting to
switch the fixture to full mode through its runtime override did not enable the
HTTP route. Separate isolated loopback tests cover both outcomes:
- Success dispatch passed 1/1 in 1.70 seconds, checking the response payload,
  generated request ID, and exactly one call to a fake doctor service.
- Service exception handling passed 1/1 in 3.50 seconds, checking the typed
  terminal 500 response, one service call, and that private exception text is
  omitted.

These tests do not verify real doctor checks or the installed runtime. No live telemetry setting changed.

A current Hub status snapshot (`req_955cef4cad3f`) reports
vram_pressure=nominal, Ollama online, active_model=null,
gpu_admission_state=outcome_unknown, queue_depth=0, and 9 unconfirmed
process-scoped delivery events. It does not prove model residency or safe
admission. No inference was dispatched after this snapshot.

## Retired-model evaluation HTTP route

The isolated loopback test for `POST /api/task/eval_suite` passed 1/1 in
1.91 seconds, then independently in 1.84 and 1.94 seconds. The primary rerun
was bracketed by the same test-source SHA-256
`2ab1eb166601cadab8737ab0d0c01da4f759f785c9126e8a89ec066a6c25e684`. Its
fixture explicitly enables the configured task capability;
the request for retired `qwen2.5-coder:3b` returns HTTP 409 with
`model_retired_on_host`, `request_not_sent`, and `operation_not_started`. Runtime
and scheduler tripwires confirm neither is accessed. No model or installed
runtime was used.

## Desktop global overview follow-up — 2026-12-28

The focused disabled-source UI test passed 1/1 after correcting its stale
expectation: disabled scheduler metrics render as `Running jobs · Not reported`
and `Queued jobs · Not reported`. This preserves the distinction between an
unknown count and an observed zero.

The responsive Requests/Projects separation test was run and failed because
its layout assertion still searched for old request IDs although the fixture
and visible action now use validated 32-character debug trace IDs. The source
fixture was corrected to use those IDs. This correction was not rerun because
AdamPC was reserved for model benchmarks after the in-flight test completed.
Therefore the responsive layout result remains unverified. An earlier module
run on this moving dirty checkout had 99 passed and 2 failed; do not treat it
as a passing module result. Other focused UI tests passed individually: `overview_missing_snapshot_exposes_accessible_refresh_action` 1/1, `oversized_inventory_error_shows_limit_guidance_in_both_languages` 1/1, `plan_task_criteria_respects_the_dispatch_limit` 1/1, and `global_counts_require_observed_sources_and_unique_registered_roots` 1/1. All results remain candidate evidence, not clean-branch or packaged-app acceptance. The build emitted 8 existing Rust warnings. No native desktop
render, install, or runtime inference was tested in this follow-up. The
post-update documentation check passed: 141 maintained Markdown files, 0
errors (`python -B tools/check_docs.py`). Hub `git_status` (`req_a0b50c39cff4`) observed this candidate as dirty with 61 modified paths, 4 untracked, 0 staged and no conflicts. Later Hub `git_status` (`req_5c37cc592e4c`) reported branch `master`, 63 modified paths, 4 untracked, 0 staged and no conflicts; two additional desktop paths appeared in the later snapshot, so this is a moving worktree, not a clean release candidate.

The bounded installer fixture command `python -B -m pytest -n 0 -q -p no:cacheprovider --tb=short tests/test_install_bootstrap.py tests/test_release_setup_copy.py` passed 10 tests and skipped 18 in 5.04 seconds. All 18 skips are POSIX shell bootstrap cases on Windows; the run gives no POSIX bootstrap evidence. It did not install or update Local AI Hub. The isolated release checks `tests/test_release_asset_set.py`, `tests/test_release_candidate_identity.py` and `tests/test_release_assets_root_policy.py` passed 18 tests and skipped 3 in 9.56 seconds. All skips required file or directory symlink creation unavailable on this Windows host. These checks cover fixtures and policy validation, not a real packaged release, upload, hosted CI or rollback. The isolated partial-copy rollback fixture `python -B -m pytest -n 0 -q -p no:cacheprovider --tb=short tests/test_release_setup_copy_failure_rollback.py` passed 1/1 in 0.56 seconds: a simulated copy exception after partial output leaves the temporary destination empty. This does not exercise a real signed release artifact or filesystem failure on the installed host.

The resident vision preparation fixture suite `python -B -m pytest -n 0 -q -p no:cacheprovider --tb=short tests/test_resident_vision_prepare.py` was rerun on the current shared checkout. Its first rerun had 1 pass and 6 failures: five assertions expected the old scheduler-first call order, while one exposed a real cancellation bug. A request cancelled before preparation could pass the resident fast path and report success. The service now checks cancellation before the residency probe and returns an unstarted `cancelled` result without runtime or scheduler calls. The fixture now covers verified-resident fast-path behavior, cold-load preflight order, scheduler rejection for a nonresident model, HTTP authorization, and pre-cancelled requests. Final rerun passed 7/7 in 5.59 seconds. Dependencies are synthetic: no model was loaded; installed-service behavior, actual model residency, and physical GPU placement remain unverified.

The watchdog daemon fixture `python -B -m pytest -n 0 -q -p no:cacheprovider --tb=short tests/test_preprocess_watchdog_daemon.py` passed 3/3 in 0.38 seconds on the current checkout. Fake observers cover root registration and restart behavior; this does not test a real watchdog backend, OS filesystem event delivery, or long-lived installed service behavior.

The focused HTTP acceptance suite `python -B -m pytest -n 0 -q -p no:cacheprovider --tb=short tests/test_http_route_operation_acceptance.py` passed 113/113 in 603.50 seconds. This is mocked/fixture route acceptance on the dirty checkout; it does not prove live installed route behavior or external client interoperability.

The focused status snapshot suite `python -B -m pytest -n 0 -q -p no:cacheprovider --tb=short tests/test_status_snapshot_quality.py` passed 95/95 in 19.40 seconds. These fixtures verify snapshot quality rules in source; live installed telemetry and current process state remain separate runtime evidence.

The diagnostic surface fixture suite `python -B -m pytest -n 0 -q -p no:cacheprovider --tb=short tests/test_agent_diagnostic_surface.py` passed 41/41 in 2.18 seconds. It verifies source-level diagnostic projections and guards. It does not enable full diagnostics or prove live sensitive diagnostic payload delivery.

The Laya decision fixture suite `python -B -m pytest -n 0 -q -p no:cacheprovider --tb=short tests/test_laya_decisions.py` passed 110/110 in 1.33 seconds. This covers typed decision validation and deterministic baseline fixtures; it does not dispatch live Laya inference or establish model quality.

The cooperative shutdown fixture suite `python -B -m pytest -n 0 -q -p no:cacheprovider --tb=short tests/test_service_cooperative_shutdown.py` passed 7/7 in 4.90 seconds. It verifies source-level shutdown coordination; it does not stop or restart the live Hub service.

The numeric config limits fixture suite `python -B -m pytest -n 0 -q -p no:cacheprovider --tb=short tests/test_config_numeric_limits.py` passed 17/17 in 1.03 seconds. This verifies parser/validator edge cases in fixtures, not a live configuration migration or service restart.

The feature-gating fixture suite `python -B -m pytest -n 0 -q -p no:cacheprovider --tb=short tests/test_features.py` passed 104/104 in 5.87 seconds. It verifies source-level feature gating, not that every configured capability is operational in the installed Hub.

The task-budget increase fixture suite `python -B -m pytest -n 0 -q -p no:cacheprovider --tb=short tests/test_agent_task_budget_increase.py` passed 44/44 in 43.97 seconds. It verifies atomic owner-bound increases, preservation of existing usage and omitted limits, audit-event content, and increasing a watchdog-failed task's limits without resuming or resetting it. The fixture uses an isolated SQLite store and local authorization context; it does not prove a live Agent OS broker authorization, cross-process task binding, or production task completion. After this report update, `python -B tools/check_docs.py` checked 141 maintained Markdown files and reported 0 errors. A subsequent read-only host resource snapshot showed 0.63 GiB free of 31.66 GiB, with 2 Cargo, 1 rustc and 3 Unity processes active; no further test or build was started.

A separate saved candidate run at `C:\\AI\\benchmarks\\hub-codex-01a2b99c\\deadline-pytest.log` (artifact path identifies `local_ai_hub-8.2.1`) recorded 792 passed, 3 skipped and 2 failed in 207.05 seconds. Failures were `test_timeout_signals_worker_without_mutating_caller_event[True]` and `test_repository_excludes_ignored_user_config_from_index_paths` (`config_changed`). The exact current-checkout rerun of both tests, `python -B -m pytest -n 0 -q -p no:cacheprovider --tb=short tests/test_scheduler_worker_cancellation.py::test_timeout_signals_worker_without_mutating_caller_event tests/test_project_config.py::test_repository_excludes_ignored_user_config_from_index_paths`, passed 3/3 in 2.18 seconds. This does not reproduce either failure and does not establish a code defect: the saved run was against a packaged verification artifact, the current tree is shared and changes during runs, and the scheduler case uses a 0.5-second start window. The timing failure may be load-sensitive; `config_changed` is the intended fail-closed outcome if a configuration signature changes during resolution. Exact same-revision reproduction remains open.

The active unified completion plan (`plan_e2840d6c5f47`, task `task_audits`, plan revision `da6e8da6c5154c216f7b20b9ed96e26f95cc122a3c2db405029828f24ee10204`) still requires checking exact Mistral/Magnitude model identity, revision and SHA, runtime/executable/manifest paths, and its 131072-token context and 13958643712-byte VRAM cap; no load or inference proof exists. The plan's older candidate fingerprint predates watcher recovery and profile-selector changes, so its selector result is not current-candidate evidence. The latest read-only process snapshot found two `llama-server` processes using `%USERPROFILE%\\.local-ai-hub\\state\\runtime\\llama.cpp-b13584-cuda\\bin\\llama-server.exe` and one Ollama process at `C:\\Users\\Adam\\AppData\\Local\\Programs\\Ollama\\ollama.exe`. `defaults.toml` separately sets OpenCode `max_context_tokens=131072` and `max_prompt_tokens=120000`, but its configured VRAM-estimate map contains `mistral-nemo:12b` and no 95B entry. The active `high` profile can overlay defaults, so this source evidence does not establish the running per-model estimate or supplied revision/SHA. Process paths do not identify effective model configuration or prove Mistral residency.

A read-only loopback `GET http://127.0.0.1:11434/api/tags` returned an Ollama catalog containing `minicpm5:15b-a2.5b-q4-k-m` (digest `e39397b489201415d6161ce853674d83f30cb78fa39d3a461f387a9d3c04b026`, size 9,115,884,085 bytes), but no Mistral 95B, Qwen3.5 4B, Qwen4 35B Basalt STQ3, or Qwen9B NVFP4 tag. Catalog contained Qwen3.5 2B and 9B Q4 variants and Qwen3-VL 4B/8B Q4 variants; these are not identity-equivalent substitutes for the plan's roles. Hub status reported `active_model=null`. This proves only Ollama catalog presence/absence at observation time, not effective Hub routing, exact runtime identity, model residency, GPU placement, or inference quality; no inference or pull was run. The latest path-lease read (`req_10c8b86cb66f`) still showed an active lease on `desktop/src/views/home_global_tests.rs`; native desktop acceptance and candidate-wide selectors remain unverified while that work is owned.

Subsequent plan-board reads for `task_runtime` and `task_inventory` returned plan revision `2548e740ded15ad1f2489c722b0850529f077f8080084965765e175f5b449e5b`, newer than the earlier `task_audits` snapshot above. `task_runtime` remains in progress and calls for an installed desktop update only after candidate acceptance, with existing config preserved and model pulls skipped; no install or restart was done. `task_inventory` records conflicting non-atomic RAG snapshots for the same root/workspace (`req_cebc4d3eeecf` and `req_edbfa1719594`) and explicitly says not to poll, pause, resume, restart or reindex to infer resolution. Those live install/RAG states remain unverified; this audit did not mutate them.

The current-checkout real filesystem watcher test `python -B -m pytest -n 0 -q -p no:cacheprovider --tb=short tests/test_preprocess_live_watcher.py::test_real_watcher_queues_and_reindexes_changed_source` passed 1/1 in 5.79 seconds. It used a temporary project and a real watchdog observer: an edit changed the indexed content hash, rename moved the indexed lexical path, and delete removed it; the test stopped its worker and closed the preprocessor. This verifies one isolated Windows watcher lifecycle, not the installed Hub service, cross-process delivery, long-lived multi-root behavior, or production latency. The second focused real-watcher test `python -B -m pytest -n 0 -q -p no:cacheprovider --tb=short tests/test_preprocess_live_watcher.py::test_real_watcher_reconciles_overlapping_directory_moves_during_inventory` passed 1/1 in 3.37 seconds. Its test-only inventory barrier confirmed that two OS-observed directory moves during an in-flight inventory advanced the request generation twice and converged the index to only the final `latest/nested.py` path. It used the fixture root and stopped the watcher in `finally`; it does not prove service-level races or production latency. The current-checkout watcher recovery fixture suite `python -B -m pytest -n 0 -q -p no:cacheprovider --tb=short tests/test_preprocess_watcher_recovery.py` passed 8/8 in 6.37 seconds. Its mocked observer/recovery fixtures do not add installed-service or cross-process delivery proof; the two real temporary-root watcher tests above are separate evidence.

The focused RAG/work adapter contract suite `python -B -m pytest -n 0 -q -p no:cacheprovider --tb=short tests/test_rag_work_operation_acceptance.py` passed 16/16 in 2.22 seconds on the current checkout. It exercises bounded adapter and root/workspace/retryability contracts with a fake backend; it does not resolve the conflicting live RAG snapshots, test a production index, or dispatch inference.

The preprocessing inventory-cache identity and project registration/pause fixture suites `python -B -m pytest -n 0 -q -p no:cacheprovider --tb=short tests/test_preprocess_inventory_cache_identity.py tests/test_preprocess_registration_pause.py` passed 16/16 in 8.57 seconds. They cover temporary roots/databases, cache identity, and registration pause/resume behavior; they do not mutate or prove the live Hub project inventory.

The configured evaluation-route fixture suite `python -B -m pytest -n 0 -q -p no:cacheprovider --tb=short tests/test_evaluation_route_selection.py` passed 9/9 in 1.19 seconds. It verifies foreground-role precedence, invalid/ambiguous route handling, that retired `qwen2.5-coder:3b` is not selected by default on AdamPC, and that explicit `eval_suite` through the `request_budgeted` wrapper and `OllamaBenchmarkMixin.run_benchmark_scenario` requests return 409 `model_retired_on_host` with `request_not_sent=true` before touching backend or scheduler tripwires. This is direct service-function fixture evidence, not a live HTTP route or installed backend test.

The mixed scheduler integration case `python -B -m pytest -n 0 -q -p no:cacheprovider --tb=short tests/test_mixed_scheduler_integration.py::test_scheduler_prepares_fallback_before_inference_and_releases_on_unload` passed all 12 parameter combinations in 41.22 seconds. It used a local fake HTTP backend, synthetic runtime and deterministic VRAM telemetry across runtime, benchmark, and `eval_suite` callers, covering admission, fallback preparation, preload/resize, and unload release. It does not prove physical GPU placement, real model inference, or installed-service behavior.

## Resident vision cancellation follow-up — 2026-12-28

A read-only resident preflight could finish successfully after its request was cancelled. The fast path now rechecks cancellation before returning resident success; cancellation returns an unstarted `cancelled` result. A regression cancels during preflight and confirms no scheduler call. Cold-load completion now rechecks cancellation and deadline after final residency verification; failure reports preserve confirmed residency and load outcome instead of claiming the operation never started. Synthetic regressions cover cancellation and expired deadline after load. `python -m pytest -q tests/test_resident_vision_prepare.py` passed 10/10. No model was loaded; live residency and GPU placement remain unverified.

## Projects recovery and Laya selector — 2026-12-28

The isolated Projects recovery case `tests/test_desktop_mcp_projects_parity.py::test_missing_project_root_waits_and_reindexes_through_http_and_mcp` passed (1/1 in 4.35 seconds) on the current dirty checkout. It exercises a temporary project through loopback HTTP and MCP: an exact allowlisted registration remains visible as missing while its root is absent, then returns to queued inventory after restoration. Worker wakeups and background work are disabled. This proves Python service/API behavior, not native desktop rendering or installed-runtime recovery. Source SHA-256: `a3be311b60289def3c8706a77b814d294b3c4056cee5fe8f2d5173688fd5bc69`; test SHA-256: `98edf603a6c38530cb33b6947975045de2c8b8f276dd7f52aceac3fc7c78b0da`.

The focused Laya selector `python -B -m pytest -q -o addopts= tests/test_laya_evaluation_policy.py tests/test_laya_decisions.py` passed 127/127 in 2.20 seconds. This covers deterministic decision validation and evaluation-policy fixtures, including empty-cohort rejection; it does not dispatch Laya inference, establish model quality, or pass independent-label/promotion gates. Source SHA-256 values: `laya_decisions.py` `c30cd6ddba94b967dcdfdb23c82c8b8849f19674ec72b850421b5366a2394c6f`; `laya_evaluation_policy.py` `99f7e898f5b3710156370c753d2ff4223979233d231d8caa39cf1816fed2a620`. Test SHA-256 values: `test_laya_decisions.py` `9b6c7c6fda2c757302914723d6396a702dfdbc13cc66b4fd070ad12d14eef9e9`; `test_laya_evaluation_policy.py` `8f8b69b1fbdcaf00f842ea2c7aef53469c7a0eff3c93cf4d74dec17066568f27`.

## Live Hub retrieval limits — 2026-12-28

A live `local_ai_repo` hybrid search for the feature-verification matrix returned `success=true` but `degraded=true`, `coverage_complete=false`, and `truncated=true`; it produced three lexical snippets and reported `RuntimeError` degradation, `candidate_file_limit`, and `result_limit`. A narrower search around business-logic qualification likewise returned incomplete coverage and only one lexical candidate. These responses cannot establish that an implementation or test is absent.

A live `knowledge_query` for `business logic` returned `business_logic_status=available` but `answer_status=declarations_only`, `degraded=true`, `complete=false`, `runtime_verified=false`, and `response_truncated=true`. Its coverage was explicitly incomplete: document scan and parsed-guard scan truncated, six stale evidence records, 300 failed pages, and source publication unavailable. Treat the records as partial declarations only; no runtime behavior was proven. These are service/data coverage limits observed on this shared dirty checkout, not a confirmed application logic defect.

The live read-only `local_ai_coord(action="operations_inventory", kind="async_jobs", limit=5)` returned five bounded metadata rows and `has_more=true`. The registry scan was complete (74 checked, zero invalid), but six entries were unavailable and the inventory reported `complete=false`, `known_total=67`, and `total_complete=false`. Returned rows exposed job IDs and status metadata only; I did not inspect, poll, retry, or mutate those jobs. This confirms one inventory page works while the full inventory and unavailable entries remain unverified.

The focused agent and repository contract suite `python -B -m pytest -n 0 -q -p no:cacheprovider --tb=short tests/test_agent_asset_sync.py tests/test_agent_diagnostic_surface.py tests/test_agent_task_budget_increase.py tests/test_agent_task_cas.py tests/test_batch_replace_canonical_contract.py` passed 125 tests, skipped 1, in 113.73 seconds. The skip was `test_agent_asset_sync.py:105` because directory symlinks are unavailable on this Windows host. This exercises fixture-level sync, diagnostics, task budget/CAS, and exact replacement contracts on the dirty checkout; it does not prove installed integrations or full symlink behavior.

Fresh literal repository searches for `_GENERATION_CACHE` and for the desktop `/health` retryability regression returned zero candidates but also `coverage_complete=false` and `candidate_file_limit`. A telemetry timeline query degraded with `RuntimeError` and returned unrelated lexical snippets. These searches are not evidence that the regression tests or affected code are absent; targeted rerun needs an exact source/test path from a complete index or another authoritative locator.

Fresh live inference readiness returned Hub/Ollama online and profile `high`, but `active_model=null`, `gpu_admission_state=outcome_unknown`, VRAM telemetry `sample_pending` and stale. MCP accounting showed 38 unconfirmed deliveries, zero dropped, and empty queue. No model request was started because capacity was not affirmatively established. This leaves real inference, Mistral95B, and backend placement unverified; nominal VRAM alone is not admission evidence.

The focused missing-project path security suite `python -B -m pytest -n 0 -q -p no:cacheprovider --tb=short tests/test_project_missing_root_security.py` now passed 2 and skipped 1 in 5.61 seconds on the current dirty candidate (SHA-256 `83b4109a29547dbc5eb99dbe0d05f253008efd7ca928ffc6304ee291d39168f5`). It covers unallowed-root hiding and an injected existing-link signal across loopback HTTP and MCP. The real directory symlink/junction case still skipped because this host returned `OSError` while creating one; real junction enforcement remains unverified. These fixture tests do not establish native UI or installed-runtime recovery.

A newer readiness snapshot had fresh VRAM telemetry (`stale=false`, sampling stopped) but still `active_model=null` and `gpu_admission_state=outcome_unknown`. Read-only `gpu_reservation_status` reported a reservation whose state was `active` and expired, owner process alive, `reaped=false`, and `manual_intervention_required=true`; there were zero blocking capacity leases. I left reservation untouched. Model inference remains inadmissible until its owner/operator resolves the expired internal fence and Hub reports affirmative admission.

A live `local_ai_repo(action="test_matrix")` call with two source paths in `changed_paths` returned `test_files_count=0`, `scan_complete=false`, and warning `explicit_path_not_supported_test_file`. The runner accepts explicit test files, but this request did not map source modules to their tests; targeted coverage for those modules remains unresolved.

The focused hardware/config suite `python -B -m pytest -n 0 -q -p no:cacheprovider --tb=short tests/test_config_hardware.py` passed 181/181 in 7.11 seconds. It covers configuration/profile selection rules; it does not verify physical GPU capacity, an installed Mistral95B artifact, or real inference.

The isolated live-surface checkpoint flow `python -B -m pytest -n 0 -q -p no:cacheprovider --tb=short tests/test_mcp_checkpoint_http_flow.py` passed 1/1 in 33.62 seconds. This test exercises its HTTP plus MCP task checkpoint fixture; it does not establish a production installed Hub session or complete task lifecycle acceptance.

Hub `local_ai_repo(action="affected_tests")` selected an uncertain, incomplete list for five edited Python source modules: `selection_complete=false`, 8 test files returned, 14 omitted, fallback `complete_test_matrix`. It included runtime tests, but active ownership lease on `src/local_ai_hub/llama_cpp_runtime.py` kept those tests out of this run. Two read-only MCP path suites `tests/test_client_offline_native_read.py` and `tests/test_capability_projection_read.py` passed 3/3 in 5.69 seconds; artifact deadline suite `tests/test_artifact_read_deadline.py` passed 1/1 in 0.47 seconds. These verify bounded test fixtures only; incomplete Hub selection does not prove broader module coverage.

The additional client and memory read suites `python -B -m pytest -n 0 -q -p no:cacheprovider --tb=short tests/test_alpha_readonly_client.py tests/test_canonical_memory_read_identity.py` passed 21/21 in 25.84 seconds. This is fixture-level read-path evidence, not proof of every installed client or cross-session memory case.

The audit phase acceptance suite `python -B -m pytest -n 0 -q -p no:cacheprovider --tb=short tests/test_audit_close_all_phases.py` passed 21/21 in 1.37 seconds. It proves fixture-level phase closure behavior only; it does not close the live plan or validate all 140 audit items.

The host adapter suite `python -B -m pytest -n 0 -q -p no:cacheprovider --tb=short tests/test_host_shadow_adapters.py` passed 48 and skipped 1 in 1.46 seconds. The skip requires explicit `LOCAL_AI_HUB_RUN_CODEX_APP_SERVER_SMOKE=1`; no live app-server smoke was run. Live `client_status` without `root` reported `support_level=unsupported` and `instructions_integrated=false`; the same action with the authorized checkout root reported `advisory` and `instructions_integrated=true`. Codex advertises `mcp_surface=stdio`, session-start hook support, no goal system. This is root-scoped advisory support, not host-enforced workflow interception.

Combined `tests/test_host_shadow_adapters.py tests/test_mcp_http.py` run reported 78 passed, 26 failed, 2 skipped, and 1 teardown error in 8.14 seconds. The MCP HTTP failures all hit `HTTP MCP requires mcp>=1.29.0 with a bounded Streamable HTTP request body`; installed environment is `mcp==1.28.1`, while `pyproject.toml` pins `mcp>=1.29.0,<2`. This is a dependency mismatch, not evidence that the guarded endpoint should accept the older SDK. The teardown socket warning followed failed transport setup; isolated transport teardown remains unverified under the required SDK.

The existing project `.venv` has `mcp==1.30.0`. In a fresh temporary state directory, full `tests/test_mcp_http.py` passed 56 and skipped 1 in 22.42 seconds; skip requires `LOCAL_AI_TEST_LIVE_MCP_HTTP=1`, so the configured live Hub was not contacted. One previously failing half-close test fixture had no effective text route and used retired `qwen2.5-coder:3b`, so the feature gate correctly rejected `/api/delegate` before its handler. Fixture now uses high profile and non-retired `qwen3.5:9b`; focused case and full file pass. This repairs test setup, not product route logic. The dedicated synthetic-server tests also passed 4/4 under `.venv`.

## Desktop resident-vision locale completion — 2026-12-28

Source review fixed completion classification to use the stable operation key and success payload. Completed status uses the canonical localized vision-action label and participates in status relocalization. Rust unit cases cover operation-key success/failure, EN↔CZ Completed and Failed status round trips with capped/uncapped text, and rejection of unrelated cached text. Independent source review accepted the stable identity and relocalization paths. Current `desktop/src/main.rs` SHA-256: `a86cf8e7d72a9846b08acd24637ca371f12bac88cfb1c793d6e579cb4f02ea49`. `git diff --check` passed; `rustfmt --check` parsed the file but reported pre-existing formatting differences outside the edited region. Cargo tests and native UI rendering were not run because the shared slot remains reserved. This is source-level evidence only.

## llama.cpp managed-runtime test

`tests/test_llama_cpp_runtime.py` passed 118 tests and 92 subtests; 1 symlink case skipped because this Windows environment cannot create the required symlink. The catalog provisioning fixture now redirects its model directory into `TemporaryDirectory` and mocks available disk space, keeping the test away from the configured model store and avoiding machine-capacity-dependent success-path results. The test mocks `_download`; it fetched no model bytes. Before the fixture correction, the test exposed the real guard: provisioning refuses when free space is below the asset size plus 1 GiB. Host disk headroom therefore remains a real setup limit, while actual download, digest verification against a released model, and inference were not exercised here.

The offline Magnitude candidate identity suite `tests/test_magnitude_candidate.py` passed 6/6 in 0.35 seconds. It verifies cancellation/deadline handling, model SHA-256 binding, executable hashing, manifest build identity, and rejection of changed bytes or invalid revision. Its fixture uses tiny synthetic files and explicitly returns `runtime_verified=false`; installed Mistral95B/Magnitude runtime identity and execution remain unverified.

`tests/test_magnitude_provider_safety.py` passed 1/1 in 0.84 seconds. It confirms `MagnitudeProvider.prepare` refuses a service already owned by another job and preserves that service object. This is a mocked ownership guard; it does not exercise scheduler admission or a live provider.

The full `tests/test_magnitude_provider.py` fixture suite passed 19/19 in 3.05 seconds. It covers candidate-cache invalidation when model, executable or installation inputs change, model-store containment rechecks, and provider preflight behavior with synthetic files and mocked host memory. No real Magnitude process or model was started.

The synthetic end-to-end route suite `tests/test_magnitude_runtime_integration.py` passed 7/7 in 0.97 seconds. It covers route ownership, admission denial before eviction/load, CPU rejection, and preventing fallback or duplicate sidecar requests through mocked services. Despite the integration label, it starts no real process and loads no real model; live scheduler/provider integration remains unverified.

The synthetic scheduler and process-owner guard suites `tests/test_magnitude_scheduler.py tests/test_magnitude_owner_guard.py` passed 12/12 in 1.13 seconds. They cover native planning-grant routing, refusal without a capacity store, matching owned-listener identity, admission revocation, and changed process identity. Scheduler resources and process/network observations are mocked; no actual GPU capacity lease or child process was used.

The mocked benchmark preverification, scheduler guard and payload shaping tests `tests/test_magnitude_benchmark_preverification.py tests/test_magnitude_benchmark_scheduler.py tests/test_magnitude_benchmark_payload.py` passed 9/9 in 1.28 seconds. They prove invalid candidate rejection before scheduler submission, refusal to run without scheduler ownership, and request shaping under synthetic identities. They never start a model; benchmark throughput or quality remains unmeasured.

`tests/test_magnitude_benchmark_owned_identity.py` passed 1/1 in 0.75 seconds. It verifies memory sampling stays bound to the exact owned PID and creation time, does not discover/adopt a listener, and stops counting samples after identity changes. All process and memory data are synthetic; no production telemetry was captured.

The local `Magnitude` transport suite `tests/test_magnitude_transport.py` passed 25/25 in 2.33 seconds. It exercises request translation and stream parsing against fixture data and a loopback synthetic HTTP server, including options, structured formats, cancellation and response handling. It does not connect to an installed Magnitude runtime or validate model output.

The proxy pre-dispatch and mutable-proof race suites `tests/test_magnitude_proxy_predispatch.py tests/test_magnitude_mutable_proof_race.py` passed 27/27 in 4.13 seconds. Synthetic unsupported request shapes were rejected before sampling or opening transport; a changed executable proof was detected during qualification. These are fixture-backed safeguards, not proof against every real filesystem/process race.

The Magnitude qualification deadline and provenance race suites `tests/test_magnitude_qualification_deadlines.py tests/test_magnitude_provenance_race.py` passed 4/4 in 1.04 seconds. They verify exact configured logical route matching, deadline clamping/rejection, and detection of a runtime replacement after initial verification. The configured 95B path/revision/digest are test inputs only; this does not prove those bytes exist in the model store.

The Magnitude thinking policy, generation role gate and preflight eviction suites `tests/test_magnitude_thinking_policy.py tests/test_magnitude_generation_role_gate.py tests/test_magnitude_preflight_eviction.py` passed 46/46 in 5.84 seconds. They cover role/strategy-to-wire policy, unsupported request rejection before load, and grant/callback/candidate/expiry rejection before model inventory or eviction. These are configuration and fixture cases; no token generation or GPU admission occurred.

The Magnitude owner and owned-service suites `tests/test_magnitude_owner.py tests/test_magnitude_service.py` passed 12/12 in 4.01 seconds. Service launch/close assertions used mocked child handles. The owner suite also launched one short-lived local Python fixture that bound an ephemeral loopback port, verified exact process/listener ownership and admission revocation, then terminated that fixture in `finally`. This proves the guard against that controlled child only; no Magnitude binary or model ran.

The abandoned-load scheduler suite `tests/test_magnitude_abandoned_load.py` passed 15/15 in 2.91 seconds. It runs the actual scheduler and durable capacity lease logic against synthetic GPU/RAM samples and a fake owned service; it checks cancellation/abandonment cleanup without starting a process or loading weights. This remains scheduler fixture evidence, not proof of safe behavior with live GPU reservation state.

The synthetic resident-model switch suite `tests/test_magnitude_switch_existing.py` passed 11/11 in 3.18 seconds. It exercises real scheduler/store logic against synthetic resident inventory and injected capacity-drift cases; it starts no external model process. This does not resolve or validate the current live GPU reservation.

This pass now covers all 22 discovered `tests/test_magnitude_*.py` files: **195 passed**, no skips or failures across the focused runs. This closes the repository's named Magnitude fixture-suite inventory for this checkout, not the broader Local AI Hub audit.

Read-only workstation check at `2026-12-28T21:04:13.8825390Z` found the configured GGUF at `C:\AI\models\drd-os-text\NemoChonk-Nano-95B-A7B-Preview-IQ2_XXS.gguf`, size 29,718,532,096 bytes, last written `2026-12-24T11:54:16.3335979Z`. Drive C: had 62,177,280 bytes free. Presence and size are confirmed; SHA-256 of the existing GGUF was read and matched expected `94871ab5ac1f5dee757dd244dbf304eb9788f3568918d660b581b0c8ea8a5988`. This confirms file-byte identity with that expected digest, not declared publisher revision or runtime identity. Magnitude executable/manifest identity, live GPU lease admission, inference quality, and benchmark throughput remain unverified. Current free space is below the provisioning guard's 1 GiB reserve by a wide margin; no model files were changed or hashed.

## Follow-up verification — 2026-12-28 22:04 UTC

`python -B -m pytest -n 0 -q -p no:cacheprovider --tb=short tests/unit/test_preprocess_rag_pending.py` passed **22/22** in 3.20 seconds. Two cleanup fixtures now create `project_business_logic_pages` and `project_business_logic_terms`, matching the schema created by `ProjectPreprocessor._init_db`. This corrected an incomplete synthetic database fixture; it does not establish a production defect or installed-service behavior.

`tests/unit/test_preprocess_metadata_alias_status.py::test_status_projection_distinguishes_unavailable_route_from_measured_empty_and_known_workspace` passed **1/1** in 2.54 seconds after its mock accepted the `business_card_observations` keyword introduced by the status projection. This is a test-contract correction; production status behavior is unchanged.

Live loopback HTTP reads returned `/health` **200** (`version=8.2.1`) and `/ready` **503**, `reason=recovery_journal_unavailable`, `retryable=false`, runtime source SHA-256 `57c7b2319437eac1989942b5522f20e39f08423168e0a53f7b46193831cece08`. `local_ai_status` returned HTTP 200 with `success=false`, recovery degraded, `active_model=null`, and `gpu_admission_state=outcome_unknown`; VRAM telemetry was available and fresh, but that does not prove admission or placement. No model request, pull, install, or restart was made. Mistral95B runtime identity, inference, quality, and throughput remain unverified.

## Candidate-bound focused selectors — 2026-12-28 22:11 UTC

`python -B tools/candidate_check.py --check project_configuration` passed **59 passed, 0 skipped/failed/errors** in 72.402 seconds. Candidate HEAD `3b715ae288a06dee2c7f2ff6b21bb94c591ad0ba`, SHA-256 `28e9621166e57af724c9c93b0734d54799abdb13700b155a094c88c3baf1d976`, unchanged before/after; output SHA-256 `65d74c7a94d0d080f3218542bc8ce3fabd657ca9c97aaaca29b7f790c8f42cc4`.

`python -B tools/candidate_check.py --check qualification_advisory` passed **4 passed, 0 skipped/failed/errors** in 3.238 seconds on the same unchanged candidate SHA `28e9621166e57af724c9c93b0734d54799abdb13700b155a094c88c3baf1d976`; output SHA-256 `bffaae4f0b0d8448e36f803edeaa308d2ad02a16b9052c8d69e5b129e429aabe`.

`python -B tools/candidate_check.py --check release_contracts` passed **146 passed, 22 skipped, 0 failed/errors** in 20.641 seconds. Candidate HEAD remained `3b715ae288a06dee2c7f2ff6b21bb94c591ad0ba`, candidate SHA-256 `ec9c064f5b415447e2a86f15d98cc9513f350070d6c1b52e7d67f26fc92db152`, unchanged within that run; output SHA-256 `48198bd655f0147e6a725fbb2079db54ca5338c20970850bf4e1ca17b6ce35d7`. This candidate SHA differs from the preceding selectors. `git_status` then reported two additional untracked acceptance tests, so these checks do not form one candidate-wide acceptance result. The 22 skips remain part of the honest selector outcome; no hosted CI, installed upgrade/rollback, or release publication was performed.

## Resident vision contract follow-up

`python -B -m pytest -n 0 -q -p no:cacheprovider --tb=short tests/test_resident_vision_contract.py` passed **35/35** in 3.18 seconds after correcting test-only drift: the synthetic scheduler runtime now exposes managed-vision candidate/preflight hooks; cancellation asserts the API's structured unsent result; config negatives assert current validation rules (explicit boolean type, CUDA route with no fallback, and required projector filename). An intermediate rerun caught two stale fixture assumptions before this passing run. No production source changed in this follow-up. This is synthetic contract evidence only: no installed vision model, real image inference, CUDA execution, VRAM admission, or output quality was tested.

## HTTP route and current readiness follow-up

`tests/test_retired_model_http_route.py` passed **1/1** in 1.94 seconds. A synthetic loopback HTTP request for retired `qwen2.5-coder:3b` received 409 `model_retired_on_host`, `request_not_sent=true`, `operation_not_started=true`, `terminal=true`, `retryable=false`; tripwire runtime and scheduler recorded no access. This does not verify installed clients or model routing against a live provider.

`tests/test_settings_agent_sync_http_acceptance.py` passed **2/2** in 2.35 seconds for config update/reset responses that expose agent-asset synchronization separately from persisted settings. Persistence and refresh are mocked; no installed skill/policy files were synchronized by this test.

A fresh `local_ai_status` read returned Hub 8.2.1, `success=true`, no active model, preprocessing dependency degraded, GPU admission `available`, and VRAM pressure `nominal`. MCP process accounting still reports 44 delivery-unconfirmed events. These are one-time status readings, not persistence or model-placement proof. No service state mutation, inference, model pull, or restart was performed.

## Preprocessing lifecycle and cross-surface follow-up

`tests/test_preprocess_lifecycle_cleanup_acceptance.py` passed **2/2** in 10.78 seconds. Temporary projects exercised initial indexing, source edit/refresh, matching content hashes across preprocessing/deterministic/code indexes, symbol replacement, lexical RAG retrieval, and purging one root while preserving another root's rows. Embeddings use a synthetic CPU stub; watcher, production state, semantic retrieval, and live RAG were not exercised.

`tests/acceptance/test_preprocess_cross_surface_mutations.py` passed **1/1** in 13.45 seconds. One isolated temporary project was registered through MCP, then pause/resume/refresh/cancel were projected consistently through HTTP, MCP and the desktop bridge. Refresh advanced request generation; cancel mapped to pause and preserved it. The bridge subprocess and test HTTP server were local test fixtures with temporary config/state. This does not verify installed desktop rendering or mutation against a user's registered project. No live Hub project was changed.

## Missing-root security and Doctor HTTP follow-up

`tests/test_project_missing_root_security.py tests/test_doctor_route_success_dispatch.py tests/test_doctor_route_error_response.py` completed **5 passed, 1 skipped** in 5.82 seconds. Missing registered roots outside the current allowlist were hidden through HTTP and MCP; Doctor success/error loopback routes were exercised. The missing-root directory-symlink replacement case was skipped because this Windows host could not create a directory symlink/junction (`OSError`), so that exact host-level case remains unverified. These use temporary roots and fixture services, not the installed Hub.

## Task checkpoint CAS and release-root policy follow-up

`tests/test_mcp_checkpoint_http_flow.py tests/test_release_assets_root_policy.py` passed **2/2** in 33.24 seconds. The isolated HTTP/MCP task flow claimed a fenced task, compared checkpoint/binding revisions across surfaces, accepted a current checkpoint, and rejected stale revision with typed 409 `task_checkpoint_revision_mismatch`. The release asset root test rejected an inventory root reported as a link before listing it. Task state and service were temporary fixtures; the link bit was monkeypatched rather than backed by an actual Windows junction, so native link behavior remains unverified.

## Release asset containment and copy rollback follow-up

`tests/test_release_assets_ancestor_escape_acceptance.py tests/test_release_setup_copy_failure_rollback.py` passed **6/6** in 0.85 seconds. Synthetic path checks rejected linked ancestors/children before inventory use; simulated partial copy failures and receipt mismatch removed only newly created release assets. Link types and receipt artifacts were fixtures, and copy failures were injected; this does not verify a real Windows junction, signed installer, published release, or production rollback.

## Laya decision input regression

`tests/test_laya_decision_input_mutability_regression.py tests/test_mcp_task_idempotent_retry_http_acceptance.py` produced **4 failed, 1 passed** in 28.89 seconds. Four Laya cases confirm a real regression in `DecisionInput`: constructor and `from_mapping` return mutable nested dictionaries despite the frozen dataclass, so callers can replace a validated route value and inject an Authorization bearer string that reaches `model_state()` without redaction. The independent isolated task checkpoint idempotent retry test passed. No Laya model call occurred.

The affected `src/local_ai_hub/laya_decisions.py` already has an unowned dirty diff in the same class; its `__post_init__`/`from_mapping` changes overlap the failed contract. A subsequent live lease inventory identified active lease `lease_1945aa3309564f8aae42` owned by `/root/laya_learning_owner` for this path, with purpose `Fix post-validation Laya mutation and secret redaction bypass`. This session made no overlapping source edit. The failure remains open until the owner change passes both constructor and mapping mutation/redaction cases.

## Watchdog retry and Linux cgroup admission follow-up

`tests/test_preprocess_watchdog_daemon.py tests/test_hardware_linux_cgroup_headroom.py` passed **12/12** in 0.80 seconds. Fake observers covered incremental root registration and retry after schedule/start failure; monkeypatched cgroup files covered finite-ancestor minimum, invalid membership, malformed limits and related headroom cases. No OS watcher or Linux cgroup was exercised on this Windows host, so actual platform integration remains unverified.

## Installed agent asset synchronization unit follow-up

`tests/test_agent_asset_sync.py` passed **7 passed, 1 skipped** in 2.14 seconds. It exercised config-key filtering, owned generated skill refresh, preservation of modified/portable files, and related MCP projections using temporary install trees and mocks. Directory-symlink protection case skipped because this host cannot create directory symlinks. No installed agent assets were changed; actual Codex/OpenCode/other host synchronization remains unverified.

## Agent diagnostics and task budget follow-up

`tests/test_agent_diagnostic_surface.py tests/test_agent_task_budget_increase.py` passed **85/85** in 55.40 seconds. Coverage included normal versus detailed response projection, sensitive/internal metric hiding, typed diagnostics guidance, and owner-authorized atomic budget increases against isolated temporary task/SQLite state. This does not prove operator UI settings on an installed desktop or policy behavior through every production MCP caller.

## Business logic knowledge query limitation

Hub `local_ai_repo(action="knowledge_query", query="business logic")` returned `complete=false`, `degraded=true`, `status=partial_evidence`, `response_truncated=true`. Source scan covered 129 files before `writer_unavailable`; parsed/document scans were truncated, with stale evidence and validation rejections. No synthesized business-logic summary or complete flow inventory was available, so this query cannot close feature coverage or serve as authoritative behavior proof.

## RAG maintenance stale-source rollback follow-up

`tests/test_rag_maintenance_publish_rollback.py` passed **1/1** in 1.37 seconds. A temporary source mutation after row staging caused maintenance publication to return `source_changed_before_publish` and left no stale chunks in the isolated store. This verifies the synthetic SQLite rollback path only; conflicting production workspace snapshots and live model-backed indexing remain unverified.

## MCP task fencing contract follow-up

`tests/test_mcp_explicit_task_fencing.py` passed **35/35** in 177.83 seconds. It exercised explicit session/client-bound claims, fence forwarding and renewal, task creation credential rejection, idempotent and stale checkpoint behavior, and response-budget preservation across four compactness profiles. Fixtures used temporary roots and local SQLite; no live Agent OS task was mutated.

## Resident vision preparation follow-up

`tests/test_resident_vision_prepare.py` passed **10/10** in 9.84 seconds. Synthetic runtime cases covered managed candidate/preflight, already-resident handling, load and preflight errors, cancellation/deadline paths, and queue response propagation. No model process, image, GPU allocation, or output was involved; production vision execution remains unverified.

## CPU nested-cgroup admission regression

`tests/unit/test_scheduler_cpu_nested_cgroup_admission.py` passed **1/1** in 0.55 seconds on the current worktree. The fixture supplied 128 MiB nested cgroup headroom for a 1 GiB cold CPU route; scheduler rejected admission and reported that 128 MiB as available. Current `_cpu_route_memory_admission` calls `hardware.linux_cgroup_headroom_bytes()` and also clamps against cgroup v2 root limits where readable. This supersedes the earlier failing run, which reflected a stale source state. The test stubs all memory telemetry on Windows; live Linux membership, cgroup hierarchy, and workload admission remain unverified.

## Hybrid RAG algorithm suite

`tests/test_rag_hybrid.py` passed **78/78** in 38.32 seconds. Temporary SQLite stores and stub embedding/reranking services exercised the module's hybrid RAG algorithms, indexing, filtering and maintenance paths. This is broad deterministic algorithm coverage; it does not prove quality, calibration or performance of the installed embedding/reranker, current production workspace consistency, or real model-backed RAG.

## Vision service orchestration suite

`tests/test_vision_service_orchestration.py` passed **25/25** in 1.91 seconds. Mocked runtime and artifact services exercised request construction, capability checks, cancellation/deadline handling, scheduler failures, schema parsing and artifact output. No actual image transport or vision model ran.
## Laya decision input mutation regression follow-up

`tests/test_laya_decision_input_mutability_regression.py` passed **4/4** in 0.21 seconds. Both direct construction and `from_mapping` now reject writes through validated `state` and `training_content`; the original bearer value remains redacted in the model payload. This is a local unit-level contract check only: no Laya runtime/model was loaded, no live MCP request was sent, and nested values or other mutation surfaces outside these asserted cases are not proven by this test.

## Laya decision contract suite

`tests/test_laya_decisions.py` passed **111/111** in 1.52 seconds. This exercises the deterministic typed decision contract and baseline/filter helpers with unit fixtures. No Laya model or live Hub advisory request ran; runtime availability, latency, output quality, and production evidence authorization remain unverified.

## Laya MCP and HTTP contract suite

`tests/test_laya_mcp_contract.py` passed **32/32** in 2.03 seconds. This is local contract/integration coverage for Laya operation wiring and diagnostics surfaces using test fixtures. It does not prove a running installed Hub, live Agent OS authorization, model inference, or production transport behavior.

## Laya candidate lifecycle and provenance suite

`tests/test_laya_candidates.py` passed **115/115** in 17.26 seconds. Tests used temporary SQLite state and synthetic task/session fixtures to exercise candidate capture, validation, provenance, and rejection paths. No live task state, model inference, training, or production promotion was performed; those end-to-end gates remain unverified.

## Laya evaluation policy suite

`tests/test_laya_evaluation_policy.py` passed **17/17** in 0.47 seconds. Synthetic paired-result fixtures covered required language/category gates and threshold assessment. This verifies policy logic only; no real evaluation cohort, independent model outputs, or promotion decision was run.

## Laya lifecycle and idle-unload suite

`tests/test_laya_lifecycle.py` passed **61/61** in 1.52 seconds. Fake-clock and fake-session cases exercised configuration readiness, unload timing, and lifecycle guards without starting a model. This does not verify memory reclamation or in-flight inference behavior in the installed runtime.

## Laya encrypted dataset merge suite

`tests/unit/test_laya_dataset_merge.py` passed **20/20** in 0.69 seconds. Synthetic encrypted archives exercised merge, deduplication, and row/provenance validation. This does not validate production training data, operator labels, large archive performance, or a trained model's quality.

## Evaluation model selection suite

`tests/unit/test_evaluation_model_selection.py` passed **3/3** in 0.79 seconds. Synthetic runtime requests confirmed evaluation uses the configured primary/general model and rejects an explicitly retired model without dispatch. This does not establish provider availability or model quality.

## Evaluation route and retired-model rejection suite

`tests/test_evaluation_route_selection.py` passed **9/9** in 1.04 seconds. Synthetic route checks covered configured foreground identity, default retired-model exclusion, and rejection before backend or scheduler access. No real model request or Ollama benchmark ran.

## Evaluation provider binding suite

`tests/test_evaluation_provider_binding.py` passed **4/4** in 2.04 seconds. Synthetic llama.cpp adapter callbacks exercised provider admission identity, one physical call accounting, and rejection before attempt reporting. The adapter was stubbed; no llama-server or GPU inference ran.

## Evaluation MCP and HTTP round-trip suite

`tests/test_evaluation_mcp_http_roundtrip.py` passed **1/1** in 23.34 seconds. A temporary local Hub exercised MCP calls through HTTP while eval and generation services were stubbed; coverage included baseline, regressed/stable drift status, and draft wiring. No actual provider request or model output was tested.

## Paired retrieval quality delta suite

`tests/unit/test_evaluation_quality_paired_delta.py` passed **8/8** in 0.58 seconds. Synthetic baseline/candidate metrics exercised paired retrieval delta validation, including rejecting conflicting case settings. This verifies scoring logic only; no indexed project retrieval, candidate model, or live quality comparison ran.

## Evaluation provider dispatch suite

`tests/test_evaluation_provider_dispatch.py` passed **1/1** in 0.74 seconds. A synthetic llama.cpp route confirmed configured served-model identity, provider admission, and one physical-attempt callback; an attempted provider switch was rejected as `execution_contract_mismatch`. No llama-server or GPU inference ran.

## Evaluation telemetry records suite

`tests/test_evaluation_records.py` passed **8/8** in 2.59 seconds. Temporary telemetry stores covered disabled/rejected recording, unmatched insufficient-evidence results, and matched `hub_on`/`hub_off` comparisons. This verifies local persistence/report logic; no long-running telemetry deployment or production cohort was exercised.

## Business-logic evaluation scorer suite

`tests/test_business_logic_evaluation.py` passed **2/2** in 0.34 seconds. Synthetic reviewed/unreviewed multilingual cases covered partial scoring, correct no-match cases, precision/recall, and rejection of duplicate semantic mappings. No real business-logic inventory or reviewed project labels were evaluated.

## Live local-model readiness snapshot

One current Hub status call reported Hub 8.2.1 online, Ollama online, no active model, GPU admission available, nominal VRAM pressure, and explicitly no residency proof. Read-only `ollama list` confirmed installed models including `qwen3.5:2b-q4_K_M` (1.9 GB on disk). Host snapshot showed 5,171 MiB free of 32,424 MiB physical RAM; `nvidia-smi` showed RTX 5070 Ti with 16,303 MiB total, 1,946 MiB used, 2% utilization. No inference was started: on-disk weight size and nominal VRAM do not establish peak host RAM requirements, while available system RAM was limited. This point-in-time inventory does not prove model startup, quality, latency, or GPU placement.

## Laya source provenance integration suite

`tests/test_laya_source_provenance_integration.py` passed **23/23** in 2.29 seconds. Local synthetic tests exercised provenance-integrated Laya behavior and concurrent runtime-adapter caching. This does not verify a loaded model, live evidence authorization, or production source-to-decision quality.

## Laya observability suite

`tests/test_laya_observability.py` passed **3/3** in 4.18 seconds. Local fixtures verified disabled/unconfigured runtime reporting and telemetry summary forwarding. This does not prove operator-facing diagnostic settings or data visibility in an installed Hub.

## Laya context consent suite

`tests/test_laya_context_consent.py` passed **12/12** in 1.10 seconds. Temporary app/evidence fixtures exercised consent and redaction paths for context-source and typed-decision requests. Evidence retrieval and provenance were mocked; no real source payload was sent to a model.

## Laya optional context suite

`tests/test_laya_optional_context.py` passed **1/1** in 1.35 seconds. Synthetic service fixtures confirmed no repository retrieval or Laya advisory call occurs when evidence is absent. This does not verify behavior with live indexed evidence or a loaded advisory model.

## Laya unified coordinator suite

`tests/test_laya_unified_coordinator.py` passed **1/1** in 0.32 seconds. Temporary training inboxes exercised task analysis, code scoring, invariant suggestions, semantic cache hits, and receipt capture without promoting unverified output to training labels. This verifies deterministic coordinator wiring only; no live retrieval, model advice, or training occurred.

## Unified cgroup root and live retrieval

Two new regressions failed before the fix. In a temporary v2 hierarchy with no root memory files, the reader discarded the worker's 50 bytes of headroom. Background admission skipped the worker check and accepted 128 MiB against a 256 MiB minimum. The reader now recognizes the [unified root](https://docs.kernel.org/admin-guide/cgroup-v2.html) via cgroup.controllers and preserves finite child limits. Missing worker data or a finite limit without usage still fails closed. Background admission checks the controller marker too.

After the fix, **100 passed in 5.00 s** across test_hardware_linux_cgroup_headroom, unit/test_scheduler_cpu_nested_cgroup_admission, unit/test_background_commit_unknown, unit/test_background_gpu_idle_release and test_laya_cpu_cold_host_admission. Windows temporary files and injected telemetry cover the branches. Live Linux kernel behavior remains unverified.

Live MCP on %USERPROFILE%/.local-ai-hub, workspace .local-ai-hub-e498067d77ca, query `linux_cgroup_headroom_bytes`. Repo lexical search req_870e51a9a29d returned two references in background_gpu.py and hit candidate_file_limit. The declaration lookup found the function. RAG req_7d3bce87b04b returned **0 definitions in 5 results** despite source confirmation at src/local_ai_hub/hardware.py:60. Index incomplete, fallback to lexical FTS5 due to gpu_reserved. No semantic quality conclusion.

## Shadow validation, reports and navigation

- Three malformed JSON cases reproduced TypeError in shadow evaluation. After validation changes in tools/shadow_eval.py, tests/test_shadow_evaluation.py passed 15/15, including ValueError checks for proposal action, proposal status and task status at projection and scoring.
- tests/test_caller_outcome_evaluation.py passed 41/41. tests/test_desktop_evaluation_report.py passed 4/4 plus six service checks covering default, minimum, retention cap, numeric text, invalid days and unknown action. Simulated telemetry, no desktop UI proof.
- Live one-day evaluation_report req_6fc578d20d10 correctly returned hold / insufficient_evidence with 0 paired tasks of 10 required. An earlier request returned 429. No measured improvement.
- Live artifact.source on src/local_ai_hub/evidence_paging.py lines 1–120 (104 lines) returned offsets 0, 2048, 4096. Stop at next_offset=null. The final page correctly has complete=false because it omits earlier content (source_slice.py and test_source_slice_window_efficiency.py).
- MCP connection timed out before declaration/callers for paired_retrieval_delta and find_files/file_info for this document. No request IDs or accuracy verdict. The lexical candidate cap can omit hardware.py, but exact inventory order was not established.
- Whisper worker exceeded the 5 s subprocess limit twice under host load. Invalid decode options now fail before Hub imports. tests/test_whisper_bounded_execution.py passed 16/16 in 6.42 s, including cancellation and CPU release. Invalid options also passed in isolation without the Hub package in 3.72 s. No actual speech model or live audio tested.

### Live Python navigation and independent AST check on master

Direct MCP measurements under %USERPROFILE%/.local-ai-hub/docs/agent-evaluation/fixtures/alpha. These do not rerun the single-call CASE135 agent protocol.

- reachability_dead_code(limit=20), req_ddabd3e1dbaf, returned 15 symbols, 4 reachable by count, 7 unreachable and 4 ambiguous. The response was untruncated but incomplete due to duplicates. Independent Python AST enumeration initially found 16 across the whole fixture, including tests/helpers.py:1 normalize_path. Restricting to src gave 15 and matched every reported path, line and name below.
- Unreachable under src/demo_core were client.py:1 HubClient, config.py:203 parse_timeout and :216 unrelated_config_helper, consumer.py:4 load_project, export.py:1 export_task and validation.py:1 validate_mode. The seventh was src/demo_api/routes.py:4 post_task. Ambiguous were checkpoint_task at routes.py:9 and client.py:2, plus normalize_path at demo_core/paths.py:1 and demo_ui/paths.py:1. The four remaining definitions by subtraction were TaskService, create_task, TaskStore and save.
- callees(post_task) req_ba69d850290e and callers(create_task) req_553c22879ce3 independently matched service.create_task(payload) at src/demo_api/routes.py:6. Both reported truncation and incomplete PHP coverage. The reachability algorithm expands names referenced in the entrypoint file without automatically marking its definitions reachable. External invocation of post_task remains possible. Do not infer safe deletion or runtime dispatch.
- declaration(parse_timeout) req_23f0be902e3c returned 404 declaration_not_found despite artifact source and AST at src/demo_core/config.py:203. At the Hub checkout root, declaration(linux_cgroup_headroom_bytes) req_d5b44d2ddfd4 returned 500 declaration_stale despite source at src/local_ai_hub/hardware.py:60. Index freshness and underlying cause remain unresolved.
- At the same checkout root, file_info req_9c0001df9c12 and artifact source agreed on this document's final line 9071 before this addition.
- Follow-up on alpha. preprocess_status req_09495bd33ace reported zero registered projects and coverage not_measured. An isolated CodeIndex returned declaration_not_found (404) before indexing. After update_files_batch on src/demo_core/config.py alone it returned parse_timeout at lines 203–213 with a verified body. This confirms the index dependency. Live project coverage is still unknown. The initial Windows stdin probe failed during multiprocessing startup and left a locked temporary SQLite file. The successful probe used python -c.
- Corrected the missing status_code for declaration_stale to 409 in code_index_symbols.py. The HTTP handler forwards this field and otherwise defaults to 200. The earlier MCP result carried 500. tests/test_code_index_symbol_scopes.py failed with KeyError before the fix and passed 2/2 in 1.93 s afterward, covering withheld stale bodies, 404 for the removed name and success for the replacement after reindexing. No deployment. See isolated HTTP follow-up below.
- Isolated loopback HTTP follow-up using http_server.Handler, a minimal APP, ServiceCoordinationMixin, real CodeIndex and a temporary sample.py. POST /api/code/declaration initially returned 500 for a disabled index despite the route's default 200. After the fix the same condition returned 503 code_index_disabled with terminal=true and retryable=false (21751ac1fb324249a78254520ac68cc0). Empty index returned 404, indexed example returned 200, changed source returned 409 declaration_stale without a declaration, and reindexing returned 404 for example and 200 for another.
- call_graph read top-level fields while CodeIndex returned a nested declaration. Corrected found_in to expose only path, line and kind. The real index produced sample.py, 1, function in the graph with caller and callee queries stubbed. Before both fixes 2 tests failed and 4 passed. Afterward 6 passed in 7.29 s (tests/test_code_index_symbol_scopes.py and tests/test_agent_ergonomics.py filtered by call_graph or declaration or symbol_and_directory). The installed MCP client and deployed server remain unverified for these changes.
- Independent alpha reference check with temporary CodeIndex. consumer.py:5 calls normalize_path, not parse_timeout. Indexing config.py and consumer.py yielded zero parse_timeout references. With paths.py the control found one normalize_path call on line 5 and did not count the import on line 1.
- Real depth-2 graph regression on a temporary Python module (top → start → center → lower → bottom). Before the fix both first-hop edges were present but both expansion lists were empty. ServiceRepositoryMixin.call_graph now reads caller and callee from the corresponding edges. With real indexed subqueries the center declaration resolved to sample.py:3 and the second hops reached top and bottom. This does not establish freshness or completeness outside indexed edges.
- Extended tests/unit/test_declaration_index_coverage.py through the checkout MCP dispatcher, HubClient and isolated LocalAIHTTPServer. The test confirmed an unindexed miss with incomplete coverage, successful indexed lookup, 409 declaration_stale with no declaration after editing the source, then 503 code_index_disabled with terminal=true and retryable=false. Accounting was stubbed. No installed server or external MCP host was changed or tested.
- Focused verification after the graph fix passed 13 tests in 21.89 s (77 deselected). Same filter as above across tests/test_code_index_symbol_scopes.py, tests/unit/test_declaration_index_coverage.py, tests/test_http_call_graph_contract.py and tests/test_agent_ergonomics.py.
- Depth-2 limits with real temporary Python indexes. Five direct calls (a, a, b, c, d) previously expanded a, a, b and incorrectly reported complete coverage. After the fix all five sites remained, a, b, c expanded once each and hierarchy_branch_limit flagged the omitted fourth branch. A separate child calling six leaves returned leaf0 through leaf4 with truncated=true, partial=true and coverage.complete=false. Limits remain three distinct branches per direction and five sites per second-hop query.
- Service regression tests also simulated a failed parent lookup and a truncated stale child lookup. The graph now preserves the available child edges and reports the failed query in subquery_errors with success=false. Two tests failed before the fix. Afterward 8 passed in 4.03 s, 80 deselected (call_graph filter on test_code_index_symbol_scopes, test_http_call_graph_contract and test_agent_ergonomics).
- Separate isolated pagination probes found all six distinct callers across offsets 0 and 5 (limit 5), and both echo sites plus extra across offsets 0 and 2 (limit 2). Each individual page reported incomplete coverage and unchecked freshness. These measurements cover the checkout only.
- MCP call_graph depth validation previously dispatched 3 and 5 to a mocked HTTP client even though the route accepts only 1–2. The action schema and validator now cap depth at 2 before dispatch. The regression failed before the patch and passed afterward, including a control accepting dependency_slice depth 5. Nine call_graph tests passed in 5.66 s (80 deselected). Separately, a real isolated HTTP handler with a temporary Python index returned 200 for 1 and 2, including the second hop to tail, and 400 for 3 and 5. No deployment.
- Independent temporary index checks. find_implementations(Base) returned both subclasses, each exact file filter returned its own subclass and the base file and Missing queries returned none (5/5, freshness unchecked). Scoped find_declaration isolated two same.py files. Changing one body produced 409 without disclosing it while the other remained verified. Reindexing restored both. A nonexistent path also returned 409 with stale=false, so this response alone cannot establish that the source changed.
- Separate direct MCP search under docs/agent-evaluation/fixtures/alpha for "timeout must be non-negative" found src/demo_core/config.py:212 (req_4c85cfa32280, E64ad709156a7a4dfe673). Three of four snippets returned, next_offset=3, incomplete coverage and source_verified=false. No uniqueness claim or formal CASE115 rerun. git_history_search was absent from the live local_ai_repo schema.
- Reference boundary check. A temporary file with 101 calls previously returned 100 without indicating truncation. The index now reads one extra row and returns at most 100. At 100 and 101 calls, both scoped and unscoped lookups and the built-in Serena fallback correctly distinguished exact fit from overflow. The fallback also reports the actual returned count at limit 1. Three tests failed before the patch. tests/test_audit_reference_fallback_contract.py and tests/test_code_index_symbol_scopes.py passed 13/13 in 7.45 s afterward. Isolated HTTP GET /api/code/find_referencing_symbols returned 200, 100 rows and both has_more and truncated true for 101 calls (056f153ed5b748958250a764f943a260). At this stage the endpoint had no offset. See the pagination follow-up below. No external Serena process or installed Hub was tested.
- Scoped declaration control. Both nonexistent and unindexed files lack index metadata and yield indexed_source_unavailable_or_stale (409, stale=false). An indexed file without the target yields declaration_not_found (404). A changed indexed file yields 409 with stale=true. Separately, find_implementations still returned the old inheritance edge after removing the base class until update_file. All six scoped and unscoped observations reported indexed_edges coverage and freshness not_checked.
- Alpha search continuation req_0a4114c1da92 returned zero at offset 3 with rag_index_missing and incomplete coverage. The fourth snippet suggested by the earlier page remains unconfirmed.

### Caller and implementation freshness follow-up

With checkout `cb4dfdc1b`, lexical search found the definitions of
`shadow_outcome_unconfirmed`, `migrate_document_batch` and
`retained_roster_issue` first in all three queries. The connected caller
index returned zero for the first symbol (request `req_bc6341bda4d1`).
A disposable index of six current Python files found 3, 1 and 2 direct
calls respectively. All six file and line pairs matched independent Python
AST traversal of the same files. This comparison covers those files only.
The connected index was left unchanged.

Caller, callee and implementation pages now compare the size and modification
time of up to 64 distinct source paths against metadata captured with the
edges. A stale page keeps its indexed candidates and reports incomplete
coverage. Empty pages carry `freshness_status=no_candidates`. They cannot
establish that a current call site is absent. A matching stat cannot prove
identical content. File-scoped implementation queries also check the source
digest and project policy before returning a result. A missing or changed
indexed file returns `indexed_source_unavailable_or_stale` with no matches.
The service rechecks even when the index generation has not changed.

Regression checks include `tests/unit/test_graph_edge_freshness.py` and
`tests/unit/test_implementation_source_freshness.py`. The two modules cover
21 cases including same-size edits with preserved timestamps, project
exclusions, deleted files, unverified paths and reindexing. The graph,
pagination and archive suite passed 71 tests. A further 10 focused MCP and
T10 checks passed. These checks do not establish installed runtime behavior.

### Symbol freshness through MCP pagination

Two connected `code_index` lookups (`req_e7391e02d09b` and
`req_fdf56032c978`) returned a stale warning with zero checked paths.
A temporary three-file Python index reproduced the discrepancy with a
one-symbol page. Before the fix, the MCP projection replaced a known stale
path with `not_checked`. The updated projection retains that path, the
observed verification method and a checked count of one. A global stale
warning survives when the affected symbol falls outside the visible page.
Only explicit observations for visible files contribute to the page counts.

`tests/unit/test_mcp_symbol_stale_prefix.py` exercises the registered MCP
tool with a temporary index and a simulated HTTP response. The serialized
response fits the requested 1,800-token budget and keeps the continuation
offset. This verifies the checkout projection only.

### Reference pagination follow-up

GET and POST /api/code/find_referencing_symbols accept limit (default 100, range 1–200) and offset (default 0, nonnegative). Use next_offset when present and keep offset + limit at most 2048. Reduce the last page size to fit the window. If window_exhausted is true, narrow the request by reference file. Pages describe the current index and do not pin a generation across requests.

- Real isolated HTTP handler and Python index, scoped to many.py. Both methods returned 100, 100 and 5 references at offsets 0, 100 and 200. Concatenated line numbers were exactly 2–206. Both final pages reported total_matches=205 (GET 9164be14c38848328d260297fbcb2e8c, POST f34847bf640c4dd1bb0c7057fca75137). After changing the indexed file, offset 100 returned 409 and no references on both methods. A separate 2049-call index confirmed window_exhausted without a next_offset at the hard boundary.
- The unscoped service cache now distinguishes both pagination arguments. File-scoped queries still check source freshness. Removed-symbol analysis now uses the overflow signal instead of assuming 100 rows prove a cutoff. The external fallback does not advertise an offset it cannot accept.
- Isolated RAG smoke with the existing SQLite fixture store and stub embeddings. Two roots with the same relative file name returned only their own text in A/B/A queries. Reindexing changed A's revision and result while B remained unchanged. This covers lexical retrieval with stubs. Real embeddings, reranking, managed root rebinding, concurrency and cache-hit counters remain unverified.
- Preprocessing freshness follow-up. A temporary file changed without a watcher event produced a different content hash and new text; the next ingest reused the refreshed item. Added a regression to test_audit_round2_preprocess_ingest.py. The ingest and inventory error example suites passed 7/7 in 3.11 s. This does not diagnose the installed Hub's inventory error without its specific error details.
- Luna reranker checks passed 9 offline tests covering unavailable backend, timeout, backoff and invalid score cleanup. Real GPU reranking was not exercised.
- Focused N05/N06 async capability and acceptance fixtures passed 3 tests. N07 admission model forwarding passed 2 tests. N08 speculative-draft key is distinct from resident-model priority; the latter remains unverified.
- Context link invalidation now scopes absolute paths to the project root. Focused link tests passed 2/2; link/invalidation and changed-path compilation checks passed 3/3. Legacy rootless relative links retain their isolated namespace; original project provenance cannot be inferred. No production link callers were found.
- Existing colocated JS/TS test discovery now maps source paths correctly; 4 focused tests passed.
- N21: a 34-byte UTF-8 ingest with a 32-byte cache limit was returned uncached while an existing small entry remained. Seven ingest tests passed.
- N22: Luna tested actual MemoryStore.find with semantic=False against temporary SQLite; literal %, underscore, backslash and their combination each matched only intended rows (4/4).
- N23: existing colocated JS/TS test files were incorrectly remapped to tests/<name>.test.test.ts. Preserve recognized test suffixes in their original path. One regression failed before the fix; all four routing tests passed afterward. Generated paths for other source files remain suggestions without existence proof.
- N24: isolated cache test verified root-scoped invalidation preserves other roots and rejects missing root.
- A separate ContextCompiler knowledge-link invalidation issue was reproduced across roots with identical relative paths. Its schema lacks root provenance; a safe migration and scoped writes/reads are under review. Existing unscoped legacy rows cannot be assigned a root from path alone.
- N14 reproduced a false deadlock after a blocking lease expired while its owner held another path. The graph now checks overlap with each active lease. Five lease tests passed, including genuine deadlock and the new regression. The initial test clock was adjusted for the minimum lease TTL.
- N15 two storage transaction tests passed, covering concurrent readers in one process. Crash and multiprocess behavior remain unverified.
- N16 context ledger 16 tests passed. N17 direct 8192-budget regression verified text above one sixth of the budget remains inline; 13 context delivery and artifact tests passed.
- N18 four tests passed for repository revision in semantic scope. N19 isolated stub embedding switches preserved distinct SQLite scopes and hits. Real embeddings were not used.
- N20 three offline scheduler tests passed for clean application errors versus unknown backend outcomes. Physical GPU behavior remains unverified.
- N12 oversized model ranges: direct parse/normalize/render of overlapping ranges ending at 100000 returned exactly 140 evidence lines. Added a regression to test_token_router_hardening_wave19.py; 4/4 passed. No model invocation.
- N13: five existing memory graph tests passed. Luna also checked a temporary SQLite store with different roots and identical repository IDs, plus simultaneous source/target filters. Direct MemoryStore only; HTTP/MCP relation endpoints and unproven legacy provenance remain unverified.
- GPU fencing and recovery: 88 offline tests passed with simulated telemetry and temporary storage. Scheduler concurrency initially exposed three missing test prerequisites. Async admission tests now explicitly enable the tested capability, and CPU fixtures supply synthetic Windows commit capacity. With these fixtures, 19/19 scheduler and async tests passed. No physical GPU recovery or inference was performed.
- Installed Hub preprocessing status reported inventory_incomplete:inventory_error. The public response lacks the specific file and OS exception. Inventory example and completeness tests do not establish the live root cause.
- Added a partial-window regression for next_limit and verified the reference suite again, 17 passed. The test reduces the window to 203 to exercise the final three-row page.
- Hybrid search with unavailable RAG previously retained a lexical next_offset while has_more was unknown. The direct response now clears next_offset, matching MCP projection. The new assertion failed before the fix; two focused hybrid fallback tests passed afterward. Search cache tests separately passed four cases for retained result buckets and nullable continuation. No live model inference was performed.
- Follow-up: Luna review identified a shorter remaining window after next_offset=2000. Pages now include next_limit when another page exists, capped to the remaining window. The fallback honors limits above 100. A new 150-reference test failed before the fix and passed afterward. The focused reference suite passed 16/16 in 5.53 s.
- Read-only RAG list succeeded (req_aa6be1280bd1) with 280395 chunks and 4588 files reported for the registered root. Preprocessing reported an inventory error. Listing does not verify retrieval, isolation or freshness.
- Six new pagination checks and one removed-symbol check failed before the respective fixes. Afterward 26 tests passed across test_audit_reference_fallback_contract, test_removed_symbol_impact and test_python_change_declarations. A separate HTTP validation test passed with the service mocked. No installation or live external Serena test. The retired MCP find_references alias remains unavailable.

### Preprocessing status scaling — 2026-12-29

- An isolated SQLite baseline with 70 projects and 14,140 file references used 18 registry snapshots and 81 SQL queries across nine pages. The source now shares one authorized snapshot within the request and rechecks it before publication. Nine focused tests passed, including rejection when the final revision changes. The test asserted two snapshot reads; live database performance and installed UI behavior remain unverified.
- The isolated measurement left a test-owned temporary directory after Windows reported an open SQLite handle. It was left in place at `%USERPROFILE%\AppData\Local\Temp\tmpqnxoifau`.

### Additional isolated acceptance — 2026-12-29

- Checkpoint HTTP CAS, MCP flow and replay passed 3 tests in 34.47 seconds. They used test-owned fixtures.
- Client model delivery passed 7 tests. Managed GGUF routes now support an explicit per-route model directory, with filename confinement and identity checks. Global projector and draft locations and isolated preprocessing remain unchanged. Configuration loading, native identity and vision preset handling were checked in a combined 105-test synthetic cohort. No live configuration, weights or model processes were changed. Actual Mistral95B loading, resource admission and benchmarking remain unverified.

### Bounded model preflight — 2026-12-29

- The 29,718,532,096-byte NemoChonk GGUF was inspected only through its first 1 MiB. The v3 header declared architecture `nemochonk`, name `nano`, file type 19, context 1,048,576, 41 blocks, embedding size 3,072 and 512 experts with 10 selected. Parsing stopped at the tokenizer metadata bound. No tensors or full-file digest were read. The header does not establish Mistral95B identity or native compatibility.
- A physical snapshot reported RTX 5070 Ti with 16,303 MiB total and 14,289 MiB free, plus approximately 2,655 MiB available system RAM. The Hub reservation status was free at the time, which does not establish capacity or ownership of other workloads. Full GPU residency of the 27.7 GiB file was not demonstrated. No load or benchmark was started.
- A filename search under `C:/AI/models` to depth three found no Mistral95B-named GGUF. This bounded search cannot establish absence elsewhere.

### Installed desktop observation — 2026-12-29

- Windows Computer Use exposed the installed 8.2.1 window after activation. Read-only navigation verified Home, Projects, Installed models, Recent errors, Benchmark and Repository knowledge views. Source changes are not deployed to this window.
- Projects displayed `Request failed` and `inventory_unavailable` alongside retained rows marked stale. Recent errors showed preprocessing inventory errors. Existing logs reported `status_read` timeouts and `SQLITE_INTERRUPT` plus incomplete registration snapshots. These logs support a deadline-related failure, but do not prove the cause of the current UI request.
- Repository knowledge displayed `Loading declaration metadata` in the observed snapshots. Completion was not established. Benchmark displayed its prompt and confirmation controls and an existing Qwen result. No benchmark was started.
- Live Hub status `req_bf89a193ab7f` reported preprocessing degraded. Managed llama.cpp health responded and advertised three unloaded presets, none Mistral95B. Ollama listed 14 entries and no resident model. A separate 29.7 GB NemoChonk 95B GGUF exists, with only file metadata checked. Its identity and suitability were not verified. No weights were loaded or switched.
- Isolated acceptance checks passed for project lifecycle restart (1), RAG rollback and idle recovery (3), and desktop Python lifecycle and release staging (18). They used test-owned fixtures and services. No installed restart or real release was performed.

### Round three focused verification

- The combined preprocessing ingest, context link, routing, async finalization and symbol-scope regression run passed 20 tests. The status snapshot and stale preprocessing run passed 101 tests.
- Seven round-three modules covering RAG, embedding restore, evaluation, learning candidates, automation, selector fallback and plan locking passed 37 tests together. These are isolated fixtures, not installed-runtime acceptance.
- N14 lease expiry and wait cleanup passed 15 focused tests including existing controls. N15 verified the shared plan lock across two storage instances during a journaled write. Direct file reads and a crash between replacements still require separate recovery.
- N17 now returns an explicit incomplete response when metadata exceeds the inline budget. Its focused context-delivery cohort passed 24 tests. Artifact pointers and identity are retained when they fit and omissions are marked.
- N10 scanned beyond 5,000 vectors in the existing regression. An isolated two-root test also checked embedding-space isolation and tied scores. Tie order is unspecified.
- Four synthetic resident-priority tests passed. No GPU or actual model was exercised. The source scheduler was unchanged.
- Knowledge ranking demotes generated agent tooling and verifies selected dependencies within the bounded verification limit. The final ranking preserves freshness ahead of review and tooling preference. Four focused knowledge tests passed. A combined knowledge, lease-wait and resident-priority run passed 13 tests.
- Embedding restore now checks every backup before writing. I/O failure during restoration can still leave partial writes. Automation startup now respects broker closure. Prompt substitution is nonrecursive. Invalid selector envelopes fall back safely.
- A live brief status read (req_01adb7a1ba3e) reported Hub 8.2.1 and Ollama online, no active model, fresh nominal VRAM telemetry and grey capability qualification. Readiness does not prove model execution. No new inference, installation or restart was performed.
- Documentation validation passed for 142 maintained Markdown files. The shared checkout contains unrelated WIP and is not a release candidate.
- The combined context-delivery and selector suite initially reported 113 passed and 3 failed. A stale status fixture and source-string assertion were updated. A real cancellation event alias was corrected. The same suite then passed 116 tests with one unknown pytest marker warning. A separate combined run of 12 new round-three modules passed 72 tests. The inventory module and older round-three regression file were excluded. A later run included the inventory module and three existing inventory suites. It exposed an incomplete-model-list cache expiry defect. After reducing the incomplete snapshot TTL to one second, the combined run passed 79 tests with the same marker warning. No model backend was called.
- The existing knowledge answer, quality and business-generation suites passed 26 tests. Six isolated HTTP relation action tests confirmed the explicit 403 contract. A relation roundtrip through those restricted endpoints remains unavailable.
- Isolated inventory failure tests cover safe diagnostic counts without exposing paths. The live inventory error's original OS cause remains unknown until the updated code runs in the owning installation. Existing worktree scheduling remains `waiting` with no automatic retry. Source inspection shows explicit inventory requests and path-change notifications can requeue it. Live watcher behavior was not verified.
- Live `knowledge_query("business logic", limit=3)` returned `declarations_only`. The first matching-source item was a bundled brainstorming helper’s websocket URL, illustrating weak domain relevance for this broad query. Coverage reported `complete=false`, truncated document/schema scans, Python source unavailable, JavaScript parser unavailable and Rust scan limit. This is a draft, not verified business logic.
- Live `git_status` (`req_796299ad4764`) reported master, zero conflicts and staged paths, 212 modified paths; the returned path list was truncated. This is a shared dirty checkout, not a clean candidate.
