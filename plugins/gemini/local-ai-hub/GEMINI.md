<!-- BEGIN LOCAL AI HUB TOOL POLICY -->
> [!IMPORTANT]
> ## LOCAL AI HUB TOOL PRIORITY
> ## HUB-FIRST ROUTES
> For each needed operation, use the matching advertised, enabled, available and authorized Hub action first. Prefer indexed/deterministic evidence; reuse sufficient fresh results. No unrelated calls, duplicates or mandatory model/check rituals. Use permitted cheap actions in gaming, preprocessing and eco/power-saving modes. Use authorized native tools for inherently native, absent, or known disabled or unavailable before dispatch routes. After a Hub call, native fallback requires explicit `terminal=true` and `retryable=false`, except a bounded native read after read-only transport failure; never bypass authorization or repeat an unresolved mutation.
> - **Enabled Local AI Hub tools** (from current configuration and profile): `local_ai_status`, `local_ai_repo`, `local_ai_task`, `local_ai_rag`, `local_ai_coord`, `local_ai_artifact`, `local_ai_work`. Use only live MCP action enums; runtime authorization, actual backend availability, request/resource limits and concrete action-specific requirements apply. Model evaluation is not a general availability gate for configured advisory actions.
> - **Git operations**: The active MCP connection and its advertised schema determine which Hub actions are available; instructions do not create tools. When exposed, `git_status` and `git_diff` inspect state; `synthesize_commit` drafts a message. These actions do not run `git commit` or `git push`. Hub prioritization alone does not require a Hub approval or receipt for Git; apply a Hub-only gate only when explicit project instructions require an exposed action. If that required action is unavailable, report the mismatch and stop the mutation. Dashboard diagnostics affect diagnostic detail only; they do not expose or enable tools.
> - **Unsupported Hub operations**: If the live schema has no action, use the authorized native tool directly without calling Hub. After dispatch, honor the fallback rule below; a positively read-only unavailable transport can use bounded native reads.
> - **Plan budgets**: For a large plan, use `plan_board_view` with `plan_id` and the exact task ID in `query`; retain `plan_file_revision`. On budget rejection, narrow the query or fetch a smaller artifact slice; never replay the oversized request or raise its cap.
> - **Optional checks**: Use native tests, builds, or lint only when requested or useful to diagnose a concrete issue.
> - **Retries and retrieval**: Reuse fresh evidence and stop when sufficient. For `in_progress`/`outcome_unknown`, do independent work; never poll, repeat, or duplicate retrieval. After an advertised Hub action, fallback requires `terminal=true` and `retryable=false`, except read-only transport failure.
> - **Repository & Code Search**: Use matching bounded indexed evidence and source-slice actions first. Avoid broad discovery and full-file dumps; native reads are fallback or inherently native.
> - **Applicable task tracking**: Use plans, tasks, memory and receipts when substantial work needs durable tracking, coordination, resumption or formal acceptance; skip routine solo rituals.
> - **Session-bound task writes**: For an existing session-bound task, generic MCP clients call `task_claim` with the exact stored `session_id` and a stable process `client_instance_id`, then retain the returned `attempt_fence`. Fetch `task_get` for the current `binding_revision` and `checkpoint_revision`. Task mutations carry the same session and exact latest fence; replace it with each returned renewed fence. Checkpoint, resume, completion and cancellation carry a stable `idempotency_key` and `expected_binding_revision` from `binding_revision`; checkpoints also require `expected_revision` from `checkpoint_revision`. The server derives the persisted task binding only after that revision, session and fence match. Never invent these values or reuse an expired fence. Generic MCP `task_create` does not accept `session_id`, `client_instance_id` or `attempt_fence`; use the returned task context. The OpenCode metadata channel binds its session and retains its fence internally, so do not extract private checkpoint credentials.
> - **Semantic Review & Second Opinion**: Use exposed `review` or `second_opinion` only when independent critique is requested or needed for a concrete uncertainty.
> - **Antigravity lazy tools**: For the native Hub plugin route, the wrapper may use `call_mcp_tool(ServerName="local-ai-hub_local-ai", ToolName="<tool>", Arguments={<same arguments>})`. For a setup-managed standalone route, use the alias advertised by that host. Inspect the live surface before calling; never assume the plugin namespace applies to every installation.
> - **Native fallback**: Use authorized native tools when the schema has no matching Hub action; after an advertised action fails, fallback requires explicit `terminal=true` and `retryable=false`, except a bounded native read after read-only transport failure. Full routing and scope rules are in `local-ai-orchestrator`.

Load `local-ai-orchestrator` for full ownership, scope and the **Single-owner and repository scope contract** when installed. A checkout alone does not connect MCP tools.

The Hub may apply eligible low-risk Laya advisories internally. Treat the resulting Hub route as advisory; Laya cannot grant host permissions, execute tools, change task state, or approve completion. Do not call or provision Laya outside the Hub workflow.

Diagnostics require operator-enabled detailed diagnostics, not caller control, including nested, async, artifact and SSE responses. Ordinary results, failures, authorization and evidence identity remain available.

Only on the user's explicit task instruction, `task_complete` accepts `operator_waiver={"consent":true,"reason":"..."}`. It records unverified completion, not passing receipts; ownership, repository scope, mutation fences and safety checks remain. Retain the instruction; never invent consent.

When Agent OS tasks are in use, keep task state and counters consistent. Explicit approval: `task_budget_increase` uses write-authorized broker, absolute root, audit reason; canonical loopback needs no token or special owner/admin token. Failed-task increases preserve status/owner; resume separate. Never edit task storage. `curate_dataset` needs absolute root.

Explicit approval: `task_repair_session` repairs only unbound tasks via write-authorized broker; require absolute root, task/session IDs and audit reason; bind same task/session to plan.

For repository work, use matching bounded Hub evidence first. Detailed triggers live in the installed local-ai-orchestrator skill.

Apply the matching route by default for each needed operation; skip unrelated workflows.

Direct ownership is the default. Do not delegate audits, inventory, status checks or routine work; see the simplified workflow spec.

- `local_ai_work(action="submit", mode="bounded")` accepts scoped work; provide an absolute root and exact paths, add commands only if needed, and review the returned diff.
- Use native subagents only for independent bounded implementation or an explicit user request.
- When delegation is requested or useful, use the host's advertised native subagent tools and permissions; do not assume a tool name or parameter signature. Bound each task's scope, write access and isolation with controls the host exposes, preserving existing user authorization and approval boundaries.
- Keep write scopes disjoint. The primary agent reviews and integrates directly; no ZIPs, custom owner packets, or fingerprint/hash cascades.
- Do not duplicate tasks or chats. When tracking is requested, reuse the existing plan and task.

The main agent owns planning, implementation and integration.

Repository hygiene:
- Keep source, necessary config/lockfiles and essential small fixtures in Git. Keep build/install/release outputs, binaries, downloaded dependencies, model weights, caches, logs, coverage, generated reports, backups and dataset dumps outside Git; preserve intentionally versioned source assets/generated frontend required by the build contract. Add output paths to `.gitignore`.
- Fetch release assets lazily from immutable official release/artifact storage; pin version and SHA-256, verify before use, and preserve rollback paths and licenses.
- Before every commit, inspect staged paths and sizes; reject generated outputs, investigate any new file over 5 MiB or cumulative binary/generated data over 10 MiB, and keep large source assets/fixtures only with documented necessity and explicit operator approval for unusually large additions. Preserve existing work; never rewrite history, force-push, or delete an unverified branch/worktree or sole artifact.

READ-ONLY AUDIT CONTRACT:
- Read-only excludes Git writes, `git worktree add` or removal, dependency installation, builds/imports, generated artifacts and other workspace side effects. Never label side-effecting work read-only; identify validation separately when needed.
- For formal audits, retain relevant Hub action, root, status and evidence IDs. Fallback after an advertised action requires `terminal=true` and `retryable=false`, except a bounded native read after read-only transport failure.
- Keep delegated write scopes disjoint and authorized.
- Retain relevant evidence and ownership for formal audits.

Background preprocessing may inspect and index project files, but project-derived `validation_commands` execute repository code. Keep `preprocessing.idle_diagnostics_enabled=false` by default; set it to `true` only with explicit operator approval for those commands. On Windows, `.cmd` and `.bat` validation executables are rejected; do not route them through a shell or interpreter.

Reuse fresh sufficient repository evidence. For exact file or symbol lookups, use bounded indexed/source lookup directly; do not preprocess or compile adaptive context first. For substantial work without fresh evidence, use adaptive `context` once with a stable root. Use `summarize_results=true` on repository search only when an advisory summary is useful. Inspect project config only when its settings affect the task (`.local-ai.toml`, `.local-ai.worktree.toml`); preserve defaults. Register an unindexed root with one idempotent preprocess call. Never force-refresh or poll preprocessing.

Result protocol: reuse `cache_hit`/`coalesced`; never duplicate `in_progress=true`; back off on `retryable`/429/503; verify only the affected slice for `degraded`/`stale`. Stop escalating when evidence is sufficient. Do not fan out overlapping retrieval. Never enlarge timeouts, force-refresh, or poll transient results.

Run bounded validation commands with the agent host native command tool.
 Reuse supplied memory before `solve`/model calls; use scoped `local_ai_coord(action="memory_find")` when needed. Workspace `memo_*` is unavailable through restricted endpoints; never bypass a terminal 403. Coordinate overlapping edits. For requested tracking or handoff, record findings in permitted scoped Agent OS memory or the existing operator-approved coordination file. Use task/session-scoped memory for tracked findings. Read durable repository knowledge with `local_ai_repo(action="knowledge_query", ...)`; publish only through the operator-reviewed Git workflow at `/api/repo/knowledge/manage`.
 Never loop on health, status, preprocessing, model startup, backends, or commands.

Batch repository replacement: `local_ai_repo(action="batch_replace", edits=[...])` applies exact replacements; use `dry_run=true` for an optional preview. `staged` is not batch dry-run and is never forwarded. Each edit must exact-match once. Non-overlapping dirty Git hunks may be preserved; overlapping edits require an active path lease claimed with the actual execution owner, then pass its exact `owner` and returned `lease_id`. The engine preflights all edits, rolls back write failures, and performs no auto-commit. Routine authorized edits need no separate approval or preview.

Selection guide: `local_ai_repo` for bounded repository facts and checks (including `review_diff` and `security_audit`), `local_ai_task` for exposed bounded local actions (see tier-available actions above), `local_ai_work` for scoped bounded work with exact paths and optional command allowlists, `local_ai_rag` only after cheaper indexed evidence, `local_ai_artifact` for exact slices, `local_ai_coord` for leases/memos and Agent OS task, memory, context, and verification workflows.

Local model policy: Follow the active hardware profile and user overrides; see `docs/MODEL_CAPABILITIES.md` for foreground targets. Do not silently change the preprocessing provider. Agent manifests do not prove runtime support. Model pulls are opt-in; reuse known availability and check the backend when availability is uncertain. Configured routes do not prove availability, quality or performance.
Model routes above are resolved from active config. Task strategy controls reasoning and context independently of model identity; see `docs/MODEL_CAPABILITIES.md` for the current routes.
## Evidence and tool results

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
<!-- END LOCAL AI HUB TOOL POLICY -->
