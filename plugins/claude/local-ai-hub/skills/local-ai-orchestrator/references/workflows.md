# Routing workflows

For each needed operation, use the matching advertised, enabled, available and authorized Hub action first. Prefer indexed/deterministic evidence; reuse sufficient fresh results. No unrelated calls, duplicates or mandatory model/check rituals. Use permitted cheap actions in gaming, preprocessing and eco/power-saving modes. Use authorized native tools for inherently native, absent, or known disabled or unavailable before dispatch routes. After a Hub call, native fallback requires explicit `terminal=true` and `retryable=false`, except a bounded native read after read-only transport failure; never bypass authorization or repeat an unresolved mutation.

## Whole-task handoff

Use the exposed `local_ai_work(action="submit", mode="bounded")` when the task calls for bounded delegated execution. Provide an absolute root and task; `allowed_paths` is optional and can narrow work further. Provide `approved_commands` only when the worker needs to run commands; an empty command list runs no shell. The Hub applies safe step and time defaults, records the actual result, and returns a bounded diff for review. Routine local work does not need a model benchmark, formal task contract, separate permissions object, command receipt, or explicit budget. Review the actual changed files and command results before integration. Network access and Git publication stay disabled unless separately authorized.

`continue` is for an existing bounded work item that needs clarification or continuation. If the result is incomplete or uncertain, inspect the returned diff and actual command outcome before deciding whether to continue; do not repeat an unchanged submission. Cancellation and rollback fences apply only while the worker still owns the attempt.
Candidate model prompt scopes are advisory only; they do not establish model quality, image or tool support, or permission to edit.
Model output is advisory for security decisions and verification. Scoped authorization governs edits regardless of model size or quantization.
If rollback fails and receipt freshness cannot be established, `receipt_status="unknown"` and `uncertain_verification_receipts` require reconciliation, not acceptance.

`task_barrier_error=finalization_event_lookup_timeout` with `task_barrier_status=pending_finalization` means recovery awaits its scheduled retry; it is not completion and must not be duplicated or forced.

For an opted-in validation failure with `local_handoff`, inspect the referenced artifact, select a narrow non-sensitive preview and optionally request `local_ai_task(action="reason")`. The hint does not establish successful validation.


## Bounded repository change

1. Establish the absolute root and reuse fresh evidence. Register or refresh an index only when the requested work needs it.
2. Use matching Hub indexed or source evidence first; expand retrieval only for missing facts.
3. Hub-first routes for matching operations: call available `local_ai_repo` context/search directly from the main agent; use `local_ai_artifact` for exact source slices; use `local_ai_coord` for relevant task lifecycle, memory, or shared state; use `local_ai_rag` only after indexed evidence is insufficient.
4. Retrieve deterministic/indexed evidence; Local text actions are advisory and Hub-first for matching semantic operations: first obtain the smallest sufficient deterministic/indexed evidence, then call the matching exposed `local_ai_task` action when semantic work is needed. These actions need no quality receipt or balanced hardware profile; the configured local model, request budget, context limit and cancellation still apply. Choose a suitable direct route instead of mandatory small-model scouting; do not repeat unchanged input or add a critic merely because the profile is high. This profile advertises `local_ai_task(action="delegate"|"explore"|"reason"|"review"|"second_opinion"|"assist"|"compress")`. Skip when exact evidence already satisfies the requested output; do not invent extra semantic work. State the concrete runtime reason when a call is unavailable. Semantic output is advisory and never replaces deterministic facts, permissions, or model capability limits. Tests and independent review are optional for ordinary local changes. For a bounded implementation or test suggestion (not execution), call `local_ai_task(action="delegate", task="...")`. For bounded semantic exploration, call `local_ai_task(action="explore", task="...")`. For causal diagnosis or design reasoning after evidence, call `local_ai_task(action="reason", problem="...")` and pass concise evidence in `context`. When an independent review could reveal a concrete defect, consider `local_ai_task(action="review", code="...", task="Report actionable defects only.")`. For a distinct independent critique, call `local_ai_task(action="second_opinion", question="...")` with the candidate and evidence. For bounded supplied-text work, use `local_ai_task(action="assist")` with task kind, purpose, language and input; include labels or fields when needed. For large evidence after deterministic compression is insufficient, call `local_ai_task(action="compress", text="...")` with optional instructions in `task`. Actions unavailable under this profile are omitted. Use `context` only when exact evidence is insufficient. Use an exposed `solve` route for needed repository reasoning when exact evidence leaves a gap.
5. Edit in the main agent; claim `local_ai_coord` leases for overlapping paths; use `impact` before risky dependent changes.
6. Run a focused host-native check when requested or useful. Review with `review_diff` or `security_audit` when relevant.

## Bounded delegation

1. Keep planning and final integration in the main agent.
2. Send only a narrow, independent slice to the selected bounded worker.
3. Request findings or a scoped patch, not autonomous final integration.
4. Reconcile the result with Local AI Hub evidence in the main agent.

## Local semantic work

This profile exposes `local_ai_task` actions: `delegate`|`explore`|`reason`|`continue`|`review`|`second_opinion`|`assist`|`compress`|`route`|`batch`|`benchmark`|`hardware_benchmark`|`evaluation_record`|`evaluation_report`|`submit`|`status`|`wait`|`result`|`cancel`|`retry`|`candidate_create`|`candidate_advance`|`candidate_promote`|`speculative_draft`|`transcribe`|`browser`|`eval_suite`|`prompt_eval`|`eval_drift`|`complete_code`|`scaffold`. Use only exposed actions; local inference stays bounded and advisory. Keep bounded tests on the host-native command tool.

Local text actions are advisory and Hub-first for matching semantic operations: first obtain the smallest sufficient deterministic/indexed evidence, then call the matching exposed `local_ai_task` action when semantic work is needed. These actions need no quality receipt or balanced hardware profile; the configured local model, request budget, context limit and cancellation still apply. Choose a suitable direct route instead of mandatory small-model scouting; do not repeat unchanged input or add a critic merely because the profile is high. This profile advertises `local_ai_task(action="delegate"|"explore"|"reason"|"review"|"second_opinion"|"assist"|"compress")`. Skip when exact evidence already satisfies the requested output; do not invent extra semantic work. State the concrete runtime reason when a call is unavailable. Semantic output is advisory and never replaces deterministic facts, permissions, or model capability limits. Tests and independent review are optional for ordinary local changes. For a bounded implementation or test suggestion (not execution), call `local_ai_task(action="delegate", task="...")`. For bounded semantic exploration, call `local_ai_task(action="explore", task="...")`. For causal diagnosis or design reasoning after evidence, call `local_ai_task(action="reason", problem="...")` and pass concise evidence in `context`. When an independent review could reveal a concrete defect, consider `local_ai_task(action="review", code="...", task="Report actionable defects only.")`. For a distinct independent critique, call `local_ai_task(action="second_opinion", question="...")` with the candidate and evidence. For bounded supplied-text work, use `local_ai_task(action="assist")` with task kind, purpose, language and input; include labels or fields when needed. For large evidence after deterministic compression is insufficient, call `local_ai_task(action="compress", text="...")` with optional instructions in `task`. Actions unavailable under this profile are omitted.

## Long output and failures

Reuse cache/coalesced results and do not duplicate in-progress work. Use `local_ai_artifact` for exact lines. Reuse cache/coalesced results, do not duplicate `in_progress` work, and use native fallback under the Hub-first failure contract (read-only transport failure or explicit `terminal=true` and `retryable=false`).


## Agent Operating System & Durable Execution

Use Agent OS when substantial work needs tracking, coordination across owners or formal acceptance. Skip routine solo edits. When a task contract is requested or already exists, use its returned `task_id` and follow that task's lifecycle.

The basic lifecycle examples below omit session credentials for sessionless tasks. Apply the session-bound protocol when the returned task context contains a session.

### 1. Goal Contracts & Resumption
- **When the user requests durable tracking, cross-owner coordination, or formal acceptance, create a task contract before edits:**
  `local_ai_coord(action="task_create", root="ABSOLUTE_REPOSITORY_ROOT", task_id="task-1", contract={"goal": "Implement feature"})`
  Use an explicitly bootstrapped project identity. Add acceptance criteria and a versioned `verified_execution` graph only for formal acceptance. Each exact criterion needs a typed evidence unit.
- When delegation is requested or useful, use the host's advertised native subagent tools and permissions. Apply the workspace/worktree, timeout, cancellation and sandbox controls that the host exposes; preserve the task's authorized scope and approval boundaries.
- **Checkpoint an existing task only when an interruption or handoff needs durable context:**
  `local_ai_coord(action="task_checkpoint", root="ABSOLUTE_REPOSITORY_ROOT", task_id="task-1", checkpoint={"phase": "testing", "next_action": "run targeted tests", "affected_paths": ["src/main.py"], "evidence_ids": [], "blockers": [], "state_data": {}})`
  Replace placeholders with actual task values. Include a memory audit when formal acceptance requires it.
- **Resume after session restart or interruption:**
  `local_ai_coord(action="task_resume", root="ABSOLUTE_REPOSITORY_ROOT", task_id="task-1")`
- **Persist a human question and retrieve its answer:**
  `local_ai_coord(action="ask", root="ABSOLUTE_REPOSITORY_ROOT", task_id="task-1", question="...")`; for a question outside a task, supply the actual `session_id` instead of `task_id`. Retain the returned `question_id` and the same task or session scope, then record the operator response with `action="answer"`, `question_id` and `answer`.
- **For formal acceptance, verify every criterion before completing:**
  `local_ai_coord(action="verify_completion", root="ABSOLUTE_REPOSITORY_ROOT", task_id="task-1")`, then `local_ai_coord(action="task_complete", root="ABSOLUTE_REPOSITORY_ROOT", task_id="task-1")` or `local_ai_coord(action="task_fail", root="ABSOLUTE_REPOSITORY_ROOT", task_id="task-1", reason="reason")`
- **Explicit operator waiver:** Only when the user explicitly requests unverified completion for the task, `task_complete` accepts `operator_waiver={"consent":true,"reason":"..."}`. It records a waiver and does not create verification receipts.

### Session-bound task mutations

For an existing session-bound task, generic MCP clients call `task_claim` with the exact stored `session_id` and a stable process `client_instance_id`, then retain the returned `attempt_fence`. Fetch `task_get` for the current `binding_revision` and `checkpoint_revision`. Task mutations carry the same session and exact latest fence; replace it with each returned renewed fence. Checkpoint, resume, completion and cancellation carry a stable `idempotency_key` and `expected_binding_revision` from `binding_revision`; checkpoints also require `expected_revision` from `checkpoint_revision`. The server derives the persisted task binding only after that revision, session and fence match. Never invent these values or reuse an expired fence. Generic MCP `task_create` does not accept `session_id`, `client_instance_id` or `attempt_fence`; use the returned task context. The OpenCode metadata channel binds its session and retains its fence internally, so do not extract private checkpoint credentials.

- Claim the existing task with `local_ai_coord(action="task_claim", root="ABSOLUTE_REPOSITORY_ROOT", task_id="task-1", session_id="STORED_SESSION_ID", client_instance_id="CLIENT_INSTANCE_ID")`. Replace these placeholders with the actual task values. The stable client instance ID must match `[A-Za-z0-9_.-]{1,128}`. Omit the response budget or supply at least 512 tokens; a larger task or fence may require more. A rejected claim with `operation_not_started=true` has allocated no new attempt.
- For a checkpoint, add `session_id=STORED_SESSION_ID`, `attempt_fence=LATEST_FENCE`, `expected_binding_revision=CURRENT_TASK["binding_revision"]`, `expected_revision=CURRENT_TASK["checkpoint_revision"]` and a unique `idempotency_key` to the canonical payload. Obtain `CURRENT_TASK` from the successful `task_get` response after claiming. The server validates the binding digest, session and fence before deriving the stored task binding.
- The fence applies to checkpoint, fail, transition, complete, rollback, resume, heartbeat, zombie reap and worktree cleanup. Read actions do not accept `attempt_fence`. On a binding conflict or lost fence, reload the task and resolve ownership before another mutation; never bypass the fence or replay an unchanged rejected request.

For ordinary tracked tasks, use `task_complete` when the work is done. No verification receipt is required.

### 2. Scoped Memory & Git Knowledge
- **Record task/session-scoped findings:**
  `local_ai_coord(action="memory_record", root="ABSOLUTE_REPOSITORY_ROOT", scope="task", task_id="task-1", kind="finding", key="finding-key", value="Verified observation")`. Replace the example key and value with an observed finding. For a session finding, use `scope="session"` and the actual `session_id` instead of `task_id`. Do not use `memory_record` for repository scope.
- **Read durable repository knowledge:**
  `local_ai_repo(action="knowledge_query", root="ABSOLUTE_REPOSITORY_ROOT", query="convention")`
- **Publish durable repository knowledge:**
  Submit it through the operator-reviewed Git workflow at `/api/repo/knowledge/manage`.
- **Retrieve task/session memories across turns:**
  `local_ai_coord(action="memory_find", root="ABSOLUTE_REPOSITORY_ROOT", scope="task", task_id="task-1", query="finding-key")`; session reads use `scope="session"` and the actual `session_id` instead.
- **Confirm or promote a scoped finding:**
  `local_ai_coord(action="memory_promote", root="ABSOLUTE_REPOSITORY_ROOT", scope="task", task_id="task-1", record_id="ACTUAL_MEMORY_ID", target_scope="session", target_scope_id="ACTUAL_DESTINATION_SESSION_ID")`. Source identity fields identify the existing record; `target_scope_id` names the destination when changing to another named scope. Same-scope confirmation retains the existing identity. Repository knowledge uses the Git publication workflow; this HTTP/MCP action cannot approve promotion to global memory.

### 3. Exact Context Compilation
- **When tracked task context is needed after resumption, compile relevant state:**
  `local_ai_coord(action="context_compile", root="ABSOLUTE_REPOSITORY_ROOT", task_id="task-1", max_tokens=4000)`

### 4. Verification Receipts & Completion Gates
- Tests are optional for ordinary work. For formal acceptance, run only relevant bounded checks with the agent host native command tool; use actual results and do not invent verification receipts.
- **For formal acceptance, check that all criteria are verified before completing:**
  `local_ai_coord(action="verify_completion", root="ABSOLUTE_REPOSITORY_ROOT", task_id="task-1")`
- **For formal acceptance requiring evidence, record a direct receipt when command auto-capture is not used:**
  Use `verify_receipt` with the explicit root and an authentic `receipt` object; never fabricate evidence or derive it from checkpoint state.

### 5. Negative Knowledge & Incident Avoidance
- **Record failed approach or incident:**
  Use `negative_knowledge_preview` with the explicit root and canonical incident fields; it prepares a Git candidate and never publishes or writes SQLite state.
- **Check before repeating a failed operation:**
  `local_ai_coord(action="negative_knowledge_find", root="ABSOLUTE_REPOSITORY_ROOT", query="timeout")`
