# Routing workflows

For each needed operation, use the matching advertised, enabled, available and authorized Hub action first. Prefer indexed/deterministic evidence; reuse sufficient fresh results. No unrelated calls, duplicates or mandatory model/check rituals. Use permitted cheap actions in gaming, preprocessing and eco/power-saving modes. Use authorized native tools for inherently native, absent, or known disabled or unavailable before dispatch routes. After a Hub call, native fallback requires explicit `terminal=true` and `retryable=false`, except a bounded native read after read-only transport failure or an explicit mode rejection with `operation_not_started=true` and `outcome_unknown=false`; never bypass authorization or repeat an unresolved mutation. Treat the Hub as a shared service. Do not stop or restart it to recover from a single inference timeout or transport error. Use start only when confirmed stopped, and coordinate necessary restarts with the owner of any active installation or maintenance work.

## Bounded repository change

1. Establish the absolute root and reuse fresh evidence. Register or refresh an index only when the requested work needs it.
2. Use matching Hub indexed or source evidence first; expand retrieval only for missing facts.
3. Hub-first routes for matching operations: call available `local_ai_repo` context/search directly from the main agent; use `local_ai_artifact` for exact source slices; use `local_ai_coord` for relevant task lifecycle, memory, or shared state; use `local_ai_rag` only after indexed evidence is insufficient.
4. Use matching Hub indexed/source evidence for exact facts, symbols, and diffs. Use `context` only when exact evidence is insufficient.
5. Edit in the main agent; claim `local_ai_coord` leases for overlapping paths; use `impact` before risky dependent changes.
6. Run a focused host-native check when requested or useful. Review with `review_diff` or `security_audit` when relevant.

## Bounded delegation

1. Keep planning and final integration in the main agent.
2. Send only a narrow, independent slice to the selected bounded worker.
3. Request findings or a scoped patch, not autonomous final integration.
4. Reconcile the result with Local AI Hub evidence in the main agent.
## Independent local task operations

`local_ai_task` exposes `compress`|`route`|`evaluation_record`|`evaluation_report`|`submit`|`status`|`wait`|`result`|`cancel`|`retry`|`candidate_create`|`candidate_advance`|`candidate_promote`|`transcribe`|`browser`|`prompt_eval`. Transcription uses the Whisper runtime; job lifecycle actions use an existing job ID.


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
