<!-- BEGIN LOCAL AI HUB TOOL POLICY -->
> [!IMPORTANT]
> ## LOCAL AI HUB TOOL PRIORITY
> ## AUTOMATIC LOCAL AI HUB PRIORITIZATION IN ANTIGRAVITY
> ## MANDATORY LOCAL AI HUB PRIORITIZATION IN CODEX
> Agents (Gemini in Antigravity, Codex, Claude) MUST prioritize `local-ai` MCP tools when the live schema supports the requested operation; when no matching action exists, use the authorized native tool directly:
> - **Enabled Local AI Hub tools** (from current configuration and profile): `local_ai_status`, `local_ai_repo`, `local_ai_task`, `local_ai_rag`, `local_ai_coord`, `local_ai_artifact`, `local_ai_work`. Use only live MCP action enums; runtime authorization and quality gates apply.
> - **Git operations**: Use only actions advertised by the live schema. `git_status`/`git_diff` inspect changes. Follow explicit project gates for publication, including reviewed sequence, exact-tree verification receipts and matching digest. Hub prioritization adds no Git approval/receipt gate; it stops only a gated mutation that is unavailable.
> - **Unsupported Hub operations**: If the live schema has no action, use the authorized native tool directly without calling Hub. Fallback rules apply only after an advertised Hub action fails terminally and non-retryably.
> - **Plan budgets**: For a large plan, use `plan_board_view` with `plan_id` and the exact task ID in `query`; retain `plan_file_revision`. On budget rejection, narrow the query or fetch a smaller artifact slice; never replay the oversized request or raise its cap.
> - **Tests, builds, lint, execution**: Use the agent host's native command tool for bounded checks in the target repository.
> - **Retries and retrieval**: Reuse fresh evidence and stop when sufficient. For `in_progress`/`outcome_unknown`, do independent work; never poll, repeat, or duplicate retrieval. After an advertised Hub action, fallback requires `terminal=true` and `retryable=false`.
> - **Repository & Code Search**: Call an action advertised by the current local_ai_repo MCP schema with the project root. DO NOT use broad native discovery (find, dir /s, unconstrained rg, glob) or dump entire files.
> - **Agent OS Lifecycle & Project Memory**: Call `local_ai_coord(action="task_create"|"task_checkpoint"|"memory_record"|"memory_find"|"verify_completion", ...)`. Initialize task contracts, query and record task/session memory, and read repository knowledge with `local_ai_repo(action="knowledge_query", ...)`; publish durable repository knowledge through the operator-reviewed Git workflow at `/api/repo/knowledge/manage`.
> - **Session-bound task writes**: For an existing session-bound task, generic MCP clients call `task_claim` with the exact stored `session_id` and a stable process `client_instance_id`, then retain the returned `attempt_fence`. Fetch `task_get` for the current `binding_revision` and `checkpoint_revision`. Task mutations carry the same session and exact latest fence; replace it with each returned renewed fence. Checkpoint, resume, completion and cancellation carry a stable `idempotency_key` and `expected_binding_revision` from `binding_revision`; checkpoints also require `expected_revision` from `checkpoint_revision`. The server derives the persisted task binding only after that revision, session and fence match. Never invent these values or reuse an expired fence. Generic MCP `task_create` does not accept `session_id`, `client_instance_id` or `attempt_fence`; use the returned task context. The OpenCode metadata channel binds its session and retains its fence internally, so do not extract private checkpoint credentials.
> - **Antigravity lazy tools**: For the native Hub plugin route, the wrapper may use `call_mcp_tool(ServerName="local-ai-hub_local-ai", ToolName="<tool>", Arguments={<same arguments>})`. For a setup-managed standalone route, use the alias advertised by that host. Inspect the live surface before calling; never assume the plugin namespace applies to every installation.
> - **Native fallback**: Use authorized native tools when the schema has no matching Hub action; after an advertised action fails, fallback requires explicit `terminal=true` and `retryable=false`. Full routing and scope rules are in `local-ai-orchestrator`.

Load `local-ai-orchestrator` for full ownership, scope, retrieval, lifecycle, mutation, model, GPU and receipt rules.

Diagnostics require operator-enabled detailed diagnostics, not caller control, including nested, async, artifact and SSE responses. Ordinary results, failures, authorization and evidence identity remain available.

Only on the user's explicit task instruction, `task_complete` accepts `operator_waiver={"consent":true,"reason":"..."}`. It records unverified completion, not passing receipts; ownership, repository scope, mutation fences and safety checks remain. Retain the instruction; never invent consent.

Keep Agent OS tasks/counters. Explicit approval: `task_budget_increase` uses write-authorized broker, absolute root, audit reason; canonical loopback needs no token or special owner/admin token. Failed-task increases preserve status/owner; resume separate. Never edit task storage. `curate_dataset` needs absolute root.

Explicit approval: `task_repair_session` repairs only unbound tasks via write-authorized broker; require absolute root, task/session IDs and audit reason; bind same task/session to plan.

Load the installed `local-ai-orchestrator` skill when available and follow its **Single-owner and repository scope contract**. A checked-out repository does not by itself install a skill or connect MCP tools.

Trigger map:
- local inference readiness: call `local_ai_status` once when it affects the next step
- every non-trivial repository task: start with indexed `local_ai_repo` evidence
- exact located source or stored evidence: bounded `local_ai_artifact` slice/get
- durable task state, shared findings, memory, or overlapping edits: `local_ai_coord`
- non-trivial work: initialize/checkpoint Agent OS tasks; verify before completion
- reusable project facts: find scoped memory; record only verified findings
- before repeating a failure: check scoped negative knowledge
- `local_ai_rag` only after indexed repository evidence is insufficient
- `local_ai_work`: existing work status, wait, get and cancel actions only; new work submission is unavailable at this profile
- `local_ai_repo` generation/mutation: explicit scoped requests only; preserve approval/review gates.
- `local_ai_repo` preprocessing: register unindexed roots once; maintenance actions only on request, never retries.
- `local_ai_task` specialized work (browser/desktop, benchmark/evaluation, candidate workflows, routing/batch, async jobs): matching requests and exposed actions only.
- `local_ai_task` async jobs (status/wait/result/cancel): require a known job ID; readiness uses `local_ai_status`.
- `local_ai_coord` repair/deletion/budget/GPU controls require action-specific authorization and audit fields.

Recommended Hub routes (apply the matching route by default):
- Recipe — Explore: on first work in a stable root, inspect project config and register with one idempotent preprocess call; use bounded indexed/source lookup for exact file or symbol facts and adaptive context when evidence is insufficient; never force-refresh or poll preprocessing.
- Recipe — Change: gather indexed evidence, initialize an Agent OS contract, use `local_ai_repo(action="context")` when exposed, claim `local_ai_coord` leases for overlapping paths, then run indexed impact/review before validation.
- Recipe — Validate: run bounded repeatable commands with the host-native command tool; use `security_audit` when relevant.
- Recipe — Agent OS Execution (Default for Non-Trivial Tasks): Initialize a task contract via `local_ai_coord(action="task_create")` with concrete acceptance criteria; query task/session memory via `memory_find`; read repository knowledge via `local_ai_repo(action="knowledge_query", ...)`; checkpoint milestones via `task_checkpoint`; record task/session-scoped findings via `memory_record`; publish durable repository knowledge through operator-reviewed Git workflow at `/api/repo/knowledge/manage`; prepare incident candidates with `negative_knowledge_preview` for operator-reviewed Git publication; attach explicit verification receipts; and verify completion (`verify_completion`) before closure.
- Recipe — Retrieve: use `local_ai_rag` only after deterministic/indexed paths are exhausted.
- Apply the matching Hub route by default. Skip only when irrelevant, unavailable in the active schema/config, or fresh sufficient evidence already exists; after one terminal Hub failure, use one bounded native fallback and continue without retries.

Direct ownership is the default. Do not delegate audits, inventory, status checks or routine work; see the simplified workflow spec.

- `local_ai_work` is limited to status, wait, get and cancel on this hardware profile; new submissions remain disabled by the active profile or release gate.
- Use native subagents only for independent bounded implementation or an explicit user request.
- Use the host's advertised native subagent tools and permissions; do not assume a tool name or parameter signature. Bound each task's scope, write access and isolation with controls the host exposes, preserving existing user authorization and approval boundaries.
- Keep write scopes disjoint. The primary agent reviews and integrates directly; no ZIPs, custom owner packets, or fingerprint/hash cascades.
- Do not duplicate tasks or chats. Check the existing plan first and update its existing item.

The main agent owns planning, implementation and integration.

READ-ONLY AUDIT CONTRACT:
- Read-only excludes Git writes, `git worktree add` or removal, dependency installation, builds/imports, generated artifacts and other workspace side effects. Never label side-effecting work read-only; assign validation separately.
- Before native discovery or validation retain Hub action, absolute root, status, cache/in_progress state and evidence IDs when a Hub action was called. Fallback after an advertised action requires an explicit result with `terminal=true` and `retryable=false`.
- Authorized independent subagents remain permission- and scope-controlled; main agent integrates. Never delegate audit-only work.
- Avoid parallel duplicate commands/scopes. Tool labels are not evidence; retain exact action, arguments, result and ownership in the audit record.

Background preprocessing may inspect and index project files, but project-derived `validation_commands` execute repository code. Keep `preprocessing.idle_diagnostics_enabled=false` by default; set it to `true` only with explicit operator approval for those commands. On Windows, `.cmd` and `.bat` validation executables are rejected; do not route them through a shell or interpreter.

Reuse fresh sufficient repository evidence. For exact file or symbol lookups, use bounded indexed/source lookup directly; do not preprocess or compile adaptive context first. For substantial work without fresh evidence, use adaptive `context` once with a stable root. On first stable-root work, inspect `.local-ai.toml` and `.local-ai.worktree.toml`; derive only evidence-backed exclusions, uncommon extensions, pinned documentation, and entry points; preserve defaults, then call `preprocess` once to register. Never force-refresh or poll.

Adoption gate: Validate with bounded host-native commands. For code changes, create an Agent OS task and query project memory. Keep analysis within exposed deterministic/indexed actions. After edits, run indexed impact/review/security/evidence before targeted validation.

Adaptive retrieval: when evidence is insufficient for non-trivial repository work, call `local_ai_repo(action="context", mode="adaptive")`. It fuses bounded indexed, structural, lexical and RAG evidence; optional backends fail independently. Reuse evidence IDs, artifact slices and memos; stop when sufficient and avoid duplicate retrieval or unchanged root/query repeats.

Result protocol: reuse `cache_hit`/`coalesced`; never duplicate `in_progress=true`; back off on `retryable`/429/503; verify only the affected slice for `degraded`/`stale`. Stop escalating when evidence is sufficient. Do not fan out overlapping retrieval. Never enlarge timeouts, force-refresh, or poll transient results.

Run bounded validation commands with the agent host native command tool.
 Reuse supplied memory before `solve`/model calls; use scoped `local_ai_coord(action="memory_find")` when needed. Workspace `memo_*` is unavailable through restricted endpoints; never bypass a terminal 403. Lease overlapping edits; record findings in permitted scoped Agent OS memory or the existing operator-approved coordination file.
 After edits, run indexed impact/review/security/evidence, then targeted validation. `force`/`preprocess_refresh` are recovery controls, never retries; accept deterministic/index fallback if an optional backend degrades. A health check cannot authorize fallback after an advertised action; fallback requires explicit `terminal=true` and `retryable=false`. Never loop on health, status, preprocessing, model startup, backends, or commands.

Batch repository replacement: use `local_ai_repo(action="batch_replace", edits=[...], dry_run=true)` for preview. `staged` is not batch dry-run and is never forwarded. Each edit must exact-match once. Non-overlapping dirty Git hunks may be preserved; overlapping edits require an active path lease claimed with the actual execution owner, then pass its exact `owner` and returned `lease_id`. The engine preflights all edits, rolls back write failures, and performs no auto-commit. Set `dry_run=false` only after review.

Selection guide: `local_ai_repo` for bounded repository facts and checks (including `security_audit`), `local_ai_task` for exposed bounded local actions (see tier-available actions above), `local_ai_work` for existing work status and recovery only, `local_ai_rag` only after cheaper indexed evidence, `local_ai_artifact` for exact slices, `local_ai_coord` for leases/memos and Agent OS task, memory, context, and verification workflows.

Local model policy: Follow the active hardware profile and user overrides; see `docs/MODEL_CAPABILITIES.md` for foreground targets. Do not silently change the preprocessing provider. Pinned master has no Gemini preprocessing provider; agent manifests do not prove runtime support. Model pulls are opt-in; check installed models before inference. Configured routes do not prove availability, quality or performance.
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
<!-- END LOCAL AI HUB TOOL POLICY -->
