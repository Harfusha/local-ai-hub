# MCP routing card

- `local_ai_repo`: deterministic, code index/search, semantic, context/solve, preprocess, impact, review_diff, security_audit, patch validation and repository checks.
- `local_ai_work`: bounded task execution when enabled; the repository root is the default scope, paths may narrow it, commands are optional and broker-controlled, and the primary agent reviews the result.
- `local_ai_task`: exposed local actions (delegate|explore|reason|continue|review|second_opinion|assist|compress|route|batch|benchmark|hardware_benchmark|evaluation_record|evaluation_report|submit|status|wait|result|cancel|retry|candidate_create|candidate_advance|candidate_promote|speculative_draft|transcribe|browser|eval_suite|prompt_eval|eval_drift|complete_code|scaffold), including semantic generation, review, independent second opinions, semantic compression; follow the active profile and verify model availability. Use deterministic/indexed tools for exact facts, symbols, diff and tests.
- `local_ai_repo(action="solve")` preserves one bounded local pass for explicit semantic requests even when exact evidence is strong.
- `local_ai_rag`: semantic fallback only after deterministic/indexed retrieval.
- `local_ai_artifact`: exact `E...` evidence or artifact slices.
- `local_ai_coord`: edit leases, Agent OS task lifecycle, scoped memory/relations, context, verification, negative knowledge, and coordination primitives.
- `local_ai_status`: compact Hub/model readiness with `detail="brief"`; use the operator desktop/API for detailed telemetry and traces. No polling loops.
- Local text actions are advisory and Hub-first for matching semantic operations: first obtain the smallest sufficient deterministic/indexed evidence, then call the matching exposed `local_ai_task` action when semantic work is needed. These actions need no quality receipt or balanced hardware profile; the configured local model, request budget, context limit and cancellation still apply. Choose a suitable direct route instead of mandatory small-model scouting; do not repeat unchanged input or add a critic merely because the profile is high. This profile advertises `local_ai_task(action="delegate"|"explore"|"reason"|"review"|"second_opinion"|"assist"|"compress")`. Skip when exact evidence already satisfies the requested output; do not invent extra semantic work. State the concrete runtime reason when a call is unavailable. Semantic output is advisory and never replaces deterministic facts, permissions, or model capability limits. Tests and independent review are optional for ordinary local changes. For a bounded implementation or test suggestion (not execution), call `local_ai_task(action="delegate", task="...")`. For bounded semantic exploration, call `local_ai_task(action="explore", task="...")`. For causal diagnosis or design reasoning after evidence, call `local_ai_task(action="reason", problem="...")` and pass concise evidence in `context`. When an independent review could reveal a concrete defect, consider `local_ai_task(action="review", code="...", task="Report actionable defects only.")`. For a distinct independent critique, call `local_ai_task(action="second_opinion", question="...")` with the candidate and evidence. For bounded supplied-text work, use `local_ai_task(action="assist")` with task kind, purpose, language and input; include labels or fields when needed. For large evidence after deterministic compression is insufficient, call `local_ai_task(action="compress", text="...")` with optional instructions in `task`. Actions unavailable under this profile are omitted.

## Categorized Operational Triggers (Prioritize over shell / raw reads)

### 1. Code Navigation & AST Discovery (`local_ai_repo`)
- **Callers & Inbound References**: Trace callers across codebase -> `local_ai_repo(action="callers", query="<name>", root=ABS_ROOT)`
- **Callees & Outbound Calls**: Trace function dependencies -> `local_ai_repo(action="callees", query="<name>", root=ABS_ROOT)`
- **AST Outline**: Class/function signature summary without dumping source -> `local_ai_repo(action="ast_outline", path="<relpath>", root=ABS_ROOT)`
- **Declarations & Implementations**: Find declarations/subclasses -> `local_ai_repo(action="declaration"|"implementations", query="<name>", root=ABS_ROOT)`
- **Structural AST Search**: Query code patterns by syntax -> `local_ai_repo(action="structural_search", query="<pattern>", root=ABS_ROOT)`
- **Fast Symbols & Text**: Bounded symbols/lexical search -> `local_ai_repo(action="code_index"|"search", query="<term>", root=ABS_ROOT)`

### 2. Impact Analysis & Test Scaffolding (`local_ai_repo`)
- **Affected Tests**: Pinpoint tests impacted by a changed file -> `local_ai_repo(action="affected_tests", path="path/to/file.py", root=ABS_ROOT)`
- **Refactoring impact**: Check symbol usage before edits with `local_ai_repo(action="refactor_impact", query="<name>", path="<relpath>", root=ABS_ROOT)`
- **Test Generation**: Scaffold test cases for diff or file -> `local_ai_repo(action="generate_tests_for_diff", root=ABS_ROOT)`

### 3. Code Health, Auditing & Security (`local_ai_repo`)
- **Security & Secret Scan**: Audit code for CVEs, credentials, and risks -> `local_ai_repo(action="security_audit", root=ABS_ROOT)`
- **Dead Code Detection**: Find unused functions and unreachable code -> `local_ai_repo(action="dead_code", root=ABS_ROOT)`
- **Circular Dependencies**: Detect module import loops -> `local_ai_repo(action="circular_dependencies", root=ABS_ROOT)`
- **Complexity & Churn Hotspots**: Rank high-complexity and hotspot files -> `local_ai_repo(action="complexity", root=ABS_ROOT)`

### 4. Git Inspection & Commits (`local_ai_repo`)
- **Git Status & Diffs**: Inspect working tree state without shell git -> `local_ai_repo(action="git_status"|"git_diff", root=ABS_ROOT)`

### 5. Planning & Agent OS Coordination (`local_ai_coord`)
- **Optional Planning**: Use an existing plan when tracking helps -> `local_ai_coord(action="plan_board_view"|"plan_list", root=ABS_ROOT)`
- **Optional Progress Records**: Checkpoint only tracked work or handoffs -> `local_ai_coord(action="task_checkpoint", root=ABS_ROOT, task_id="...", checkpoint={...})`; for a session-bound task, include the current claim fence, exact session binding and checkpoint revision from `task_get`.
- **Scoped Memory & Git Knowledge**: Query task/session memory with `memory_find`; record task/session-scoped findings with `memory_record`. Read durable repository knowledge with `local_ai_repo(action="knowledge_query", root=ABS_ROOT, query=...)`. Publish durable knowledge through the operator-reviewed Git workflow at `/api/repo/knowledge/manage`.
- **Negative Knowledge**: Check known failure modes before repeating mistakes -> `local_ai_coord(action="negative_knowledge_find", root=ABS_ROOT, query=...)`

### 6. Semantic Tasks & Review (`local_ai_task`)
- **Optional Code Review**: Review only when requested or useful -> `local_ai_task(action="review", ...)`
- **Local Reasoning / 2nd Opinion**: Bounded local reasoning or alternative perspective -> `local_ai_task(action="reason"|"second_opinion", ...)`
- **Evidence Compression**: Compress voluminous logs/evidence -> `local_ai_task(action="compress", ...)`
- **Transcription**: Supply the authorized audio path as `candidate` to `local_ai_task(action="transcribe", ...)`.

### 7. Exact Slices & Artifacts (`local_ai_artifact`)
- **Bounded File Slice**: Read source line ranges -> `local_ai_artifact(action="source", path="<relpath>", line_start=N, line_end=M, root=ABS_ROOT)`; source roots are never inferred.
- **Artifact Slices**: Use `action="slice"` with the returned `artifact_id`, `offset` and `max_chars`; repository paths are read through `action="source"`.


## Active MCP tools and profile-enabled actions
- `local_ai_status`: `brief`
- `local_ai_repo`: `profile`, `search`, `map`, `code_index`, `deterministic`, `context`, `route`, `delegate`, `solve`, `review_diff`, `impact`, `refactor_impact`, `resolve_imports`, `generate_tests`, `validate_patch`, `audit_dependencies`, `ast_outline`, `test_matrix`, `security_audit`, `git_status`, `repo_state`, `verify`, `affected_tests`, `topology`, `ast_refactor`, `generate_mocks`, `split_changes`, `synthesize_rules`, `code_invariants`, `generate_dataset`, `profile_digest`, `callers`, `callees`, `implementations`, `declaration`, `dead_code`, `secret_scan`, `schema_inspect`, `explain_query`, `env_compat`, `circular_dependencies`, `generate_types`, `complexity`, `api_spec`, `dependency_slice`, `migration_drift`, `package_audit`, `structural_search`, `context_budget`, `git_diff`, `git_history_search`, `hotspots`, `generate_tests_for_diff`, `cross_repo_contract`, `reachability_dead_code`, `mutation_test`, `type_stubs`, `skeletonize`, `investigate`, `diagnose`, `briefing`, `knowledge_query`, `batch_replace`, `semantic`, `intelligence`, `pipeline`, `preprocess`, `preprocess_status`, `preprocess_refresh`, `preprocess_business_logic_refresh`, `preprocess_pause`, `preprocess_resume`, `preprocess_cancel`, `preprocess_unregister`, `call_graph_diff`, `semantic_diff`, `cross_project_graph`, `cross_project_symbols`, `cross_project_impact`, `patch`, `call_graph`, `revert`, `find_files`, `git_log`, `file_info`, `source`
- `local_ai_task`: `delegate`, `explore`, `reason`, `continue`, `review`, `second_opinion`, `assist`, `compress`, `route`, `batch`, `benchmark`, `hardware_benchmark`, `evaluation_record`, `evaluation_report`, `submit`, `status`, `wait`, `result`, `cancel`, `retry`, `candidate_create`, `candidate_advance`, `candidate_promote`, `speculative_draft`, `transcribe`, `browser`, `eval_suite`, `prompt_eval`, `eval_drift`, `complete_code`, `scaffold`
- `local_ai_rag`: `index`, `search`, `list`, `docset_index`, `docset_search`, `ingest_document`, `ingest_diagram`
- `local_ai_coord`: `claim`, `renew`, `release`, `leases`, `client_status`, `gpu_reservation_status`, `gpu_reservation_release`, `gpu_reservation_release_authorized`, `gpu_capacity_lease_release`, `gpu_scheduler_capacity_lease_release`, `laya_decision`, `task_create`, `task_get`, `task_checkpoint`, `task_rollback`, `task_transition`, `task_resume`, `task_list`, `task_budget_increase`, `task_repair_session`, `task_complete`, `task_fail`, `task_heartbeat`, `ask`, `answer`, `memory_record`, `memory_get`, `memory_find`, `memory_promote`, `memory_delete`, `context_compile`, `verify_receipt`, `verify_completion`, `verify_export`, `negative_knowledge_preview`, `negative_knowledge_record`, `negative_knowledge_find`, `incident_decision`, `blackboard_update`, `blackboard_get`, `blackboard_merge`, `blackboard_delete`, `swarm_dispatch`, `swarm_step`, `swarm_status`, `swarm_list`, `swarm_cancel`, `worktree_lease`, `worktree_release`, `pubsub_publish`, `pubsub_poll`, `simulate_merge`, `curate_dataset`, `task_sync`, `task_zombie_reap`, `task_cleanup_worktree`, `wait_for_event`, `semaphore_acquire`, `semaphore_release`, `semaphore_status`, `session_briefing`, `task_claim`, `record_native_receipt`, `plan_init`, `plan_list`, `plan_get`, `plan_create`, `plan_update`, `plan_task_edit`, `plan_task_delete`, `plan_validate`, `plan_archive`, `plan_board_view`, `plan_bind_task`, `plan_reconcile_steering`, `plan_catalog`, `operations_inventory`
- `local_ai_artifact`: `get`, `slice`, `list`, `source`
- `local_ai_work`: `submit`, `status`, `wait`, `get`, `cancel`, `continue`

## Agent OS trigger and lifecycle

Use when substantial work needs tracking, cross-owner coordination or formal acceptance. See workflows.md for procedures.

## Evidence and tool results

For each needed operation, use the matching advertised, enabled, available and authorized Hub action first. Prefer indexed/deterministic evidence; reuse sufficient fresh results. No unrelated calls, duplicates or mandatory model/check rituals. Use permitted cheap actions in gaming, preprocessing and eco/power-saving modes. Use authorized native tools for inherently native, absent, or known disabled or unavailable before dispatch routes. After a Hub call, native fallback requires explicit `terminal=true` and `retryable=false`, except a bounded native read after read-only transport failure; never bypass authorization or repeat an unresolved mutation.

- `response_budget.returned_tokens` measures the serialized response envelope; obey active and explicit limits independently of the context-content budget.
- Preserve status, errors, evidence identity, and uncertainty; keep exact detail artifact-backed.
- Reject `max_response_tokens` below 128; never raise the request silently.
- For large task responses, omit `max_response_tokens` unless an explicit cap is needed.
- If a result is truncated or too large, request the missing page or a narrower source slice; do not replay an unchanged request.
- For a response-budget rejection, reduce the requested envelope or fetch a smaller artifact page/slice; do not repeat the same oversized request.
- If the live MCP schema has no action for an operation, skip Hub and use the authorized native tool directly; no Hub failure or `native_fallback_allowed` signal is needed.
- After calling an advertised Hub action, native fallback requires explicit `terminal=true` and `retryable=false`, except a bounded native read after read-only transport failure.
- On `outcome_unknown` or `in_progress`, do independent work; never poll or repeat the identical operation.
- Prefer `response_profile="minimal"`/`"compact"`; request only decision-grade fields.
- Pass a stable `reuse_key` for repeated logical queries. Use `response_profile="delta"` when only changes are needed; unchanged calls report `unchanged=true`. Required task memory may remain inline.
- Use `local_ai_task(action="batch")` for bounded independent tasks.
- Use bounded indexed/source lookup for exact facts; do not preprocess or compile adaptive context first.
- Keep discovery focused; use broader native reads only when required to answer the task. Do not bypass response budgets with broad native reads.

    Keep assignments bounded. The main agent retains final acceptance; The main agent owns planning, edits, review, validation and final integration.
