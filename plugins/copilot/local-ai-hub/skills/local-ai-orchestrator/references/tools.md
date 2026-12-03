# MCP routing card

The active tool surface reflects your configuration:

- `local_ai_repo`: deterministic, code index/search, semantic, context, preprocess, impact, security_audit, patch validation and repository checks.
- `local_ai_work`: inspect, wait for or cancel existing work. New submissions require a current qualified bounded-work route.
- `local_ai_task`: exposed local actions (compress|route|benchmark|hardware_benchmark|evaluation_record|evaluation_report|status|wait|result|cancel|candidate_create|candidate_advance|candidate_promote|transcribe|browser|eval_suite|prompt_eval|eval_drift), including semantic compression; follow the active profile and verify model availability. Use deterministic/indexed tools for exact facts, symbols, diff and tests.
- `local_ai_rag`: semantic fallback only after deterministic/indexed retrieval.
- `local_ai_artifact`: exact `E...` evidence or artifact slices.
- `local_ai_coord`: edit leases, Agent OS task lifecycle, scoped memory/relations, context, verification, negative knowledge, and coordination primitives.
- `local_ai_status`: compact Hub/model readiness with `detail="brief"`; use the operator desktop/API for detailed telemetry and traces. No polling loops.
- Qualified semantic assistance is optional: first obtain the smallest sufficient deterministic/indexed evidence. Call an exposed `local_ai_task` action only when its specific output is needed, qualified for the task and worth the measured cost. Choose a suitable direct strong route for connected reasoning instead of mandatory small-model scouting; do not repeat unchanged input or add a critic merely because the profile is high. This profile advertises `local_ai_task(action="compress")`. Skip when exact evidence already satisfies the requested output, when model qualification or capacity is unknown, or when the cost outweighs expected benefit. State the concrete gate when an otherwise suitable call is unavailable. Semantic output is advisory and never replaces deterministic facts, tests, permissions, user approval, or model capability limits. For large evidence after deterministic compression is insufficient, call `local_ai_task(action="compress", text="...")` with optional instructions in `task`. Actions unavailable under this profile are omitted.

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
- **Refactoring Blast Radius**: Evaluate symbol usage before edits -> `local_ai_repo(action="refactor_impact", query="<name>", root=ABS_ROOT)`
- **Test Generation**: Scaffold test cases for diff or file -> `local_ai_repo(action="generate_tests_for_diff", root=ABS_ROOT)`

### 3. Code Health, Auditing & Security (`local_ai_repo`)
- **Security & Secret Scan**: Audit code for CVEs, credentials, and risks -> `local_ai_repo(action="security_audit", root=ABS_ROOT)`
- **Dead Code Detection**: Find unused functions and unreachable code -> `local_ai_repo(action="dead_code", root=ABS_ROOT)`
- **Circular Dependencies**: Detect module import loops -> `local_ai_repo(action="circular_dependencies", root=ABS_ROOT)`
- **Complexity & Churn Hotspots**: Rank high-complexity and hotspot files -> `local_ai_repo(action="complexity", root=ABS_ROOT)`

### 4. Git Inspection & Commits (`local_ai_repo`)
- **Git Status & Diffs**: Inspect working tree state without shell git -> `local_ai_repo(action="git_status"|"git_diff", root=ABS_ROOT)`

### 5. Planning & Agent OS Coordination (`local_ai_coord`)
- **Mandatory First Entrypoint**: Inspect active plan, status and `spec_refs` -> `local_ai_coord(action="plan_board_view"|"plan_list", root=ABS_ROOT)`
- **Milestone Progress**: Record checkpoint with affected paths -> `local_ai_coord(action="task_checkpoint", root=ABS_ROOT, task_id="...", checkpoint={...})`; for a session-bound task, include the current claim fence, exact session binding and checkpoint revision from `task_get`.
- **Scoped Memory & Git Knowledge**: Query task/session memory with `memory_find`; record task/session-scoped findings with `memory_record`. Read durable repository knowledge with `local_ai_repo(action="knowledge_query", root=ABS_ROOT, query=...)`; publish it through the operator-reviewed Git workflow at `/api/repo/knowledge/manage`.
- **Negative Knowledge**: Check known failure modes before repeating mistakes -> `local_ai_coord(action="negative_knowledge_find", root=ABS_ROOT, query=...)`

### 6. Semantic Tasks & Review (`local_ai_task`)
- **Evidence Compression**: Compress voluminous logs/evidence -> `local_ai_task(action="compress", ...)`

### 7. Exact Slices & Artifacts (`local_ai_artifact`)
- **Bounded File Slice**: Read source line ranges -> `local_ai_artifact(action="source", path="<relpath>", line_start=N, line_end=M, root=ABS_ROOT)`; source roots are never inferred.
- **Artifact Slices**: Use `action="slice"` with the returned `artifact_id`, `offset` and `max_chars`; repository paths are read through `action="source"`.



## Agent OS trigger and lifecycle

Use this for non-trivial multi-step, long-running, delegated, or acceptance-criteria work, even when the main agent retains ownership. Create a task contract before edits, keep the returned task ID, checkpoint phase changes, compile context when resuming or when state is scattered, and attach validation receipts. Run `verify_completion` before `task_complete`. Trivial one-step lookups can skip this workflow.


## Context economy contract

- `response_budget.returned_tokens` measures the final serialized response envelope in `estimated_tokens` and stays at or below the requested budget.
- Preserve protected status, error, evidence, and context-identity fields; keep exact detail artifact-backed.
- Claim savings only with a current `baseline_evidence_id`; report signed `token_savings_delta_est`, including negative values; keep `protocol_tokens_est`, `schema_tokens_est`, and `local_compute_reused_tokens_est` separate.
- Reject `max_response_tokens` below 128; never raise the request silently.
- Large task responses: omit `max_response_tokens` unless a cap is needed.
- If a requested response is too large, fetch a smaller artifact page/slice; do not repeat the same oversized request.
- For Hub outages, native fallback requires explicit `terminal=true` and `retryable=false`.
- If the live MCP schema has no action for an operation, skip Hub and use the authorized native tool directly; no Hub failure or `native_fallback_allowed` signal is needed.
- After calling an advertised Hub action, native fallback requires explicit `terminal=true` and `retryable=false`.
- On `outcome_unknown` or `in_progress`, do independent work; never poll or repeat the identical operation.
- Prefer `response_profile="minimal"`/`"compact"`; request only decision-grade fields.
- Pass a stable `reuse_key` for repeated logical queries. Use `response_profile="delta"` when only changes are needed; unchanged calls report `unchanged=true`. Required task memory may remain inline.

- The Hub keeps a bounded metadata-only context ledger; inspect it only with an explicit cache/status request, never by replaying the whole session.
- Broad native shell reads are guarded by the optional host hook; use bounded limits or Hub repository tools for discovery.
- Commands return status, summary, changed paths, and failures; full stdout/stderr is retrievable only when `output_artifact_id` is returned.
- Reuse fresh sufficient repository evidence; use bounded indexed/source lookup for exact facts. Do not preprocess or compile adaptive context first.
- Do not bypass the budget with native broad reads; apply the same schema-availability and explicit terminal/non-retryable fallback rules.

    Keep assignments bounded. The main agent retains final acceptance; The main agent owns planning, edits, review, validation and final integration.
