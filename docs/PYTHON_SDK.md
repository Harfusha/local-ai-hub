# Python SDK

The `local-ai-hub` package includes a thin Python client at `local_ai_hub.client.HubClient`. The [client source](../src/local_ai_hub/client.py) defines its methods; [HTTP API](HTTP_API.md) defines the endpoint contracts. This guide describes the committed source API, not a passing installed-runtime acceptance result.

## Install

From a Local AI Hub checkout, install the core package:

```bash
python -m pip install .
```

For optional token economy tools, install `python -m pip install ".[token-economy]"`. The SDK does not require a separate client package.

Package extras are optional and do not change the `HubClient` API:

| Extra | Adds |
| --- | --- |
| `local-nlp` | Sentence Transformers for local NLP features. |
| `intel-accelerators` | `sentence-transformers[openvino]>=5.4,<6` and `openvino>=2026.1,<2027`. |
| `token-economy` | Token counting, prompt packing, AST search, and repository-map tools. |
| `performance` | Optional `orjson`, `msgspec`, and Cython accelerators. |
| `profiling` | `py-spy` and Scalene profiling tools. |
| `dev` | Pytest, Pyflakes, and coverage tools. |
| `laya-runtime` | Optional Laya inference dependencies. |

See [pyproject.toml](../pyproject.toml) for the complete extra/dependency list. Model training uses its own isolated environment and requirements files described in [model training](MODEL_TRAINING.md); there are no `training` or `distributed` package extras.

Install multiple extras together, for example `python -m pip install ".[local-nlp,performance]"`. The base package remains sufficient for the Python client.

`HubClient` communicates with Local AI Hub only.

## In-process task store

Code using `local_ai_hub.agent_tasks.TaskStore` receives a `TaskPage` from `list_tasks()`. Read task records from its immutable `.tasks` tuple and check `.query_truncated` before treating a searched result as complete. The page is a structured result, not a list; update in-process callers to use those fields.

## Connect

```python
from local_ai_hub.client import HubClient

client = HubClient(auto_start=False)
try:
    result = client.status(detail="brief")
    if result.get("success") is False:
        raise RuntimeError(result.get("error", "Local AI Hub request failed"))
    print(result)
finally:
    client.close()
```

`HubClient()` loads the normal Hub configuration and may start the configured local service when needed. Pass `config_path="..."` to select another config file, or `auto_start=False` when the application should only connect to an already-running service. Retired tenant constructor options reject, including falsey values. `status()` returns a dictionary from the route selected by `detail`; `close()` releases the client's HTTP connection and does not stop the Hub service.

## Requests and timeouts

Use `get(path, timeout=15.0)` for GET requests and `post(path, payload=None, timeout=360.0, *, request_id=None, path_hints=None, cancel_event=None, cancel_on_disconnect=False)` for POST requests. `request(path, payload=None, *, timeout=30.0, replay_safe=False, request_id=None, operational_action=None, requires_heavy_work=True, cancel_event=None, cancel_on_disconnect=False)` exposes the lower-level request path; all options after `*` are keyword-only. Retired tenant fields reject before transport. Timeouts are capped by the configured `client.max_request_timeout_seconds` value.

`post("/api/search", payload, path_hints=...)` accepts up to 64 validated hints when payload has no explicit `path`; an explicit `path` removes hints. The generic `post()` wrapper strips `path_hints` on other paths, including calls made by `context_pack(..., **options)`. `request()` does not perform that convenience rewrite; use the exact endpoint contract when submitting adaptive-context path controls. There is no public general command-execution endpoint. Cancellation is cooperative: `cancel_on_disconnect` does not prove that a backend or mutation stopped.

The client returns response dictionaries. Transport failures can include `success: false`, `outcome_unknown: true`, and a generated `request_id`: the server may have applied a mutating request before the connection failed. `request()` and `post()` also accept an optional caller-supplied request ID, validated as 1–128 visible ASCII characters without whitespace and sent in `X-LocalAI-Request-ID`. Automatic retries after transport loss are limited to read-only operations the client classifies as replay-safe. Replaying a mutation with the same ID is safe only where server journal coverage is verified. For an uncertain mutation, inspect resulting state before retry unless its coverage row confirms that contract.

`post()` classifies replay safety through a small, fail-closed allowlist of read-only POST paths/actions. Unknown or mutating POSTs are not resent automatically after transport loss. `request()` defaults to `replay_safe=False`; set it to `True` only when that exact operation is verified safe to repeat. For mutations, require verified server journal coverage before enabling replay. A caller-supplied `request_id` does not make an operation replay-safe. The client may retry a server-declared `in_progress` duplicate within the request deadline using the same ID; this is separate from replay after transport loss.

Use existing Hub API paths and payload schemas. The client is a transport wrapper, not a replacement for endpoint-specific validation or task/evidence verification.

`request()` performs a small local preflight before opening a socket. `POST /api/code/symbol` returns a terminal, non-retryable `symbol is required` result when `symbol` is blank (or `query` is blank when `symbol` is absent). `POST /api/review/diff` and `POST /api/repo/impact` return a terminal, non-retryable result when `root` resolves to an existing directory without a `.git` entry. These results include `preflight: true`; transport is not attempted.

## Convenience methods

`HubClient` exposes these public methods, grouped by role. Generic request methods are repeated above for orientation:

| Area | Methods |
| --- | --- |
| Connection and diagnostics | `close`, `ensure_server`, `status`, `doctor`, `logs`, `events`, `stream_events` |
| HTTP transport | `request`, `get`, `post` |
| Agent state, tasks, evidence, and memory | `coord`, `context_compile`, `verify_receipt`, `verify_completion`, `create_task`, `get_task`, `list_tasks`, `complete_task`, `fail_task`, `checkpoint_task`, `record_memory`, `find_memory` |
| Asynchronous jobs | `submit_async_job`, `async_job_status`, `wait_async_job`, `async_job_result`, `cancel_async_job` |
| Conversation | `continue_conversation` |
| Repository analysis | `circular_dependencies`, `generate_types`, `complexity`, `api_spec`, `dependency_slice`, `migration_drift`, `package_audit`, `git_diff`, `git_history_search`, `hotspots`, `generate_tests_for_diff`, `cross_repo_contract` |
| Other workflows | `eval_drift`, `ingest_diagram`, `curate_training_dataset` |

Coordination methods use `POST /api/coord/wait_for_event`, `POST /api/coord/semaphore_acquire`, `POST /api/coord/semaphore_release`, and `POST /api/coord/semaphore_status` for bounded event waits and resource semaphores. Repository boards use `POST /api/coord/plan_board_view` over canonical file-backed plans. Session briefings use `POST /api/coord/session_briefing` with an explicit absolute repository `root`; they read repository plans and scoped active tasks.

The generated [API coverage inventory](API_COVERAGE.md) has a `HubClient method` row for each method and a `HubClient target` row for each HTTP target. Those rows record the payload, status, timeout, side-effect, and backend-availability evidence. A value marked `unverified` means the inventory lacks evidence; treat it as unknown.

### Method-to-request mapping

Always supply an authorized absolute `root` to root-scoped operations, even when a convenience method has a historical default of `None` or `"."`. `create_task` requires a canonical typed verified-execution contract; see [Verified execution](VERIFIED_EXECUTION.md). The existing `context_compile(...)` convenience method has no root parameter: use `client.coord("context_compile", root=root, task_id=task_id, max_tokens=4000)` or an explicit canonical POST instead. For session-bound mutations, use the advertised coordination/action payload with the latest server-issued session, attempt fence and revision; simple completion/checkpoint convenience signatures do not add those fields automatically.

Convenience methods below call these Hub routes. `body` lists the wrapper's JSON keys; values come from the method arguments unless shown as a fixed action. For `coord()`, the selected route and body depend on `action`.

| Method(s) | Request target and body/query |
| --- | --- |
| `request`, `get`, `post` | Caller-supplied path; `request()` sends POST JSON, `get()` sends GET query parameters, and `post()` sends POST JSON. |
| `ensure_server` | Probes `GET /ready`; liveness at `/health` alone is insufficient. It may start the configured service when operational mode, disabled-service markers and supervisor ownership permit it, then waits within the startup deadline. |
| `status` | When `detail="agent_state"`, uses `GET /api/status?detail=agent_state`; with `detail="traces"`, uses `GET /api/debug-traces` and validated duration/action filters; otherwise uses `GET /api/live/status?light=1&scope=…&detail=…`. |
| `doctor` | `GET /api/doctor`. |
| `logs` | `GET /api/logs/tail?lines=…` (clamped to 1–1000). |
| `events` | `GET /api/agent-state/events` with the supplied stream filters as query parameters. |
| `stream_events` | `GET /api/agent-state/events/stream`; SSE wait timeout defaults to 30 seconds and accepts cancellation. |
| `context_compile` | `POST /api/agent-state/context`; body contains action, task ID, token budget, changed paths, and `compact`; optional `since_hash` is sent when non-empty. |
| `verify_receipt`, `verify_completion` | `POST /api/agent-state/verification`; bodies contain respectively action + receipt, or action + task ID. |
| `create_task`, `get_task`, `list_tasks`, `complete_task`, `fail_task`, `checkpoint_task` | `POST /api/agent-state/tasks`; bodies select the action and carry task ID, contract, filters, checkpoint, or reason as applicable. `create_task(contract, task_id="", root=None)` sends only the canonical contract object with the task ID and optional root. |
| `checkpoint_task` | Sends a nested `checkpoint` object containing `phase`, `next_action`, `affected_paths`, `evidence_ids`, `blockers` and `state_data`. `root`, `response_budget_tokens` and `idempotency_key` are top-level request controls. Unknown keyword arguments reject; malformed falsey values do not become empty defaults. |
| `record_memory`, `find_memory` | `POST /api/agent-state/memory`; action and memory fields come from the method arguments. Publish Git-owned repository memory through `/api/repo/knowledge/manage`. |
| `plan_init`, `list_plans`, `get_plan`, `create_plan`, `update_plan` | The corresponding `POST /api/coord/plan_init`, `/api/coord/plan_list`, `/api/coord/plan_get`, `/api/coord/plan_create` or `/api/coord/plan_update`; initialize and manage repository plans stored in `.local-ai-hub/plans/`. Mutations use `expected_revision` and support idempotency keys. |
| `edit_plan_task`, `delete_plan_task`, `validate_plan`, `archive_plan` | The corresponding `POST /api/coord/plan_task_edit`, `/api/coord/plan_task_delete`, `/api/coord/plan_validate` or `/api/coord/plan_archive`; edit, validate, or archive a plan and its tasks. |
| `get_plan_board_view`, `bind_plan_task`, `reconcile_plan_steering` | The corresponding `POST /api/coord/plan_board_view`, `/api/coord/plan_bind_task` or `/api/coord/plan_reconcile_steering`; view a plan-filtered board, bind an Agent OS task to a plan task, or reconcile persisted steering into the plan and specification. |
| `submit_async_job` | `POST /api/async-jobs`; body merges the supplied payload with `action=submit` and `job_action`; optional `request_id` is included when supplied. |
| `async_job_status`, `async_job_result`, `cancel_async_job` | `POST /api/async-jobs`; body contains the corresponding action (`status`, `result`, or `cancel`) and `job_id`. |
| `wait_async_job` | `POST /api/async-jobs`; body contains `action=wait`, `job_id`, and a bounded `timeout_seconds`. Defaults to a 90-second wait and derives a transport timeout with a 30-second margin, capped by the client's maximum request timeout. |
| `continue_conversation` | `POST /api/conversations/continue`; body carries `conversation_id` and `task` (the `prompt` argument), plus optional `context` and `model`. Its keyword-only `timeout` defaults to 360 seconds. An optional model must match the pinned conversation model; system and generation settings remain pinned. |
| `circular_dependencies` | `POST /api/repo/circular_dependencies`; body: `root`, `language`. |
| `generate_types` | `POST /api/repo/generate_types`; body: `root`, `path`. Returns stub text and never writes files. |
| `complexity`, `hotspots` | `POST /api/repo/complexity` (`root`, `path`, `max_results`) and `POST /api/repo/hotspots` (`root`, `days`, `limit`). |
| `api_spec` | `POST /api/repo/api_spec`; body: `root`, optional `framework`. Omit it to scan all routes; filters accept `fastapi`, `flask`, `express`, `nextjs` (or `next.js`), `laravel`, `cakephp`, and JSON OpenAPI documents via `openapi`. Unsupported values return `unsupported_framework` instead of silently returning every route. |
| `dependency_slice` | `POST /api/repo/dependency_slice`; body: `root`, `symbol`, `path`, `depth`. |
| `migration_drift`, `package_audit` | `POST /api/repo/migration_drift` (`root`, `db_path`) and `POST /api/repo/package_audit` (`root`, `lockfile_path`). |
| `git_diff`, `git_history_search` | `POST /api/git/diff` (`root`, `path`, `staged`, `max_lines`) and `POST /api/git/history_search` (`root`, `query`, `max_commits`). |
| `generate_tests_for_diff`, `cross_repo_contract` | `POST /api/repo/generate_tests_for_diff` (`root`, `diff`, `path`) and `POST /api/repo/cross_repo_contract` (`backend_root`, `frontend_root`). Mixed-language results use test_code_format=fenced_multiple_languages and contain separate fenced blocks |
| `eval_drift` | `POST /api/task/eval_drift`; body: `suite_name`, optional `model`. |
| `ingest_diagram` | `POST /api/rag/ingest_diagram`; body: absolute authorized `root`, root-bound `workspace`, confined `image_path`, optional `caption` and `metadata`. |
| `curate_training_dataset` | `POST /api/agent-state/tasks`; body: `action=curate_dataset`, required absolute `root`, `output_path`, `min_receipts`, `format`, and optional `laya_operation`. |
| `coord` | Dispatches by registered action to the routes below; `laya_decision` uses `/api/laya/decision`, and negative-knowledge preview uses `/api/repo/knowledge/manage`. Retired `memo_*` actions reject before transport. |

`coord()` action routes and body keys:

Project task creation requires a bootstrapped stable project identity and an explicit absolute `root`. The canonical contract includes concrete `acceptance_criteria` and `slo_profile.verified_execution` with `version=1` and a `units` entry declaring `evidence_type` for each criterion. Creation does not infer missing obligations or create verification evidence. Read the live schema before constructing a contract and use only returned task/evidence IDs.

| Action | Request target and body |
| --- | --- |
| `task_*` | `POST /api/agent-state/tasks`; body: `action` plus action arguments. |
| `memory_*` | `POST /api/agent-state/memory`; body: `action` plus action arguments. |
| `incident_decision`, `negative_knowledge_find` | `POST /api/agent-state/incidents`; body: action and action fields. |
| `negative_knowledge_preview` | `POST /api/repo/knowledge/manage`; prepares a reviewed Git knowledge candidate. |
| `laya_decision` | `POST /api/laya/decision`; typed root-scoped advice inputs. |
| `context_compile` | `POST /api/agent-state/context`; body: action, task ID, token budget, changed paths, root, and optional context fields. |
| `verify_receipt`, `verify_completion` | `POST /api/agent-state/verification`; body: action, receipt or task ID, and optional root. |
| `claim` | `POST /api/leases/claim_batch`; body: `owner`, `root`, `paths`, optional `ttl_seconds`, `purpose`. Owner identifies the actual task or execution. |
| `blackboard_*` | `POST /api/agent-state/blackboard`. Supply `root`, `task_id`, and `board_id` equal to `task_id`. Merge takes an object keyed by section name. |
| `release`, `renew`, `leases` | `POST /api/leases/release` with `owner` and `lease_id`; `/api/leases/renew` also accepts optional `ttl_seconds`; `GET /api/leases?root=…` for `leases`. |
| `worktree_lease`, `worktree_release` | `POST /api/coord/worktree_lease` or `/api/coord/worktree_release`; body uses root, branch, and worktree fields as applicable. |
| `pubsub_publish`, `pubsub_poll` | `POST /api/coord/pubsub_publish` or `/api/coord/pubsub_poll`; body uses root, topic, message/sender or cursor/limit fields. |
| `simulate_merge` | `POST /api/coord/simulate_merge`; body: `root`, `source_branch`, `target_branch`. |

Calls through `get()` default to 15 seconds and calls through `post()` default to 360 seconds; both are capped by `client.max_request_timeout_seconds`. Most convenience wrappers use those defaults. The asynchronous-job wrappers expose timeout overrides, and `wait_async_job()` separately bounds its server wait and transport timeout. `stream_events()` uses its own 30-second wait default. `ensure_server()` can start the configured local service; `close()` closes the client connection only. Other server-side effects and per-operation replay status are established only where the matching inventory row has evidence; `unverified` remains unknown.

## Common one-call workflows

Each convenience method maps one client call to one endpoint. Calls through `post()` use its 360-second default, capped by `client.max_request_timeout_seconds`.

| Goal | Python call | Endpoint |
| --- | --- | --- |
| Callers | `client.callers(root, symbol, limit=50)` | `POST /api/repo/callers` |
| Context | `client.context_pack(root, query, max_tokens=4200, mode="adaptive")` | `POST /api/context/pack` |
| Receipt | `client.verify_receipt(task_id, criterion, root=root, evidence_type=..., command_id=..., evidence_id=...)` | `POST /api/agent-state/verification` |
| Conversation | `client.continue_conversation(conversation_id, prompt)` | `POST /api/conversations/continue` |
| Cancel job | `client.cancel_job(job_id)` | `POST /api/async-jobs` |
| Poll messages | `client.coord("pubsub_poll", root=root, topic=..., after_seq=0, limit=50)` | `POST /api/coord/pubsub_poll` |
| Resume task | `client.coord("task_resume", root=root, task_id=task_id, **task_binding)` | `POST /api/agent-state/tasks` |
| Evidence | `client.get_evidence(evidence_id, verify=True)` | `POST /api/evidence/get` |

Task resume: Sets task status to `ACTIVE` and preserves checkpoint metadata; does not restore workspace files. A session-bound task also requires its current ownership/fence context; add those fields through `coord()` as required by the active action contract.

`verify_receipt` submits evidence for validation; it does not run a command or make `passed=True` authoritative. Use actual command/evidence identifiers, the required evidence type and current repository scope, and inspect whether the server accepted the receipt. `verify_completion` evaluates the task gate; it does not manufacture missing evidence.
For a sessionless task, `task_binding` is empty. For a session-bound task, claim it with the stored `session_id` and a stable `client_instance_id`. Use the returned `attempt_fence` and read `task_get` for `binding_revision` and `checkpoint_revision`. Supply the stored session, latest fence, `expected_binding_revision` and a stable `idempotency_key` for a mutation that needs them. For checkpoints, pass `checkpoint_revision` as `expected_revision`. See the [ownership protocol](MCP_AND_AGENTS.md#session-bound-task-ownership) for action-specific requirements.

The older T19 receipt stated **8/8 successful workflows on first direct call; 8 HTTP requests total**. That is historical evidence, not acceptance for this merged revision. Polling now uses the integer `after_seq` cursor; the former `since_timestamp` example and assertions require updating. Do not infer that a count of returned messages proves cursor semantics or current runtime behavior.

Polling uses the integer `after_seq` cursor. Retain the returned cursor for the same topic and repository rather than deriving it from a timestamp or message count. A successful call does not establish full replay coverage or current release acceptance.

Recovery: `context mode must be adaptive or fast` requires one of those supported modes; adaptive is the default, and context path controls require adaptive mode. `conversation not found` requires an existing conversation. If a continuation is already running (`in_progress=true`, `retryable=true`), wait for it to finish; do not send a duplicate request. Inspect current task or job state before retrying.

## Effects and retries

Convenience methods delegate to Hub endpoints. The method name or HTTP verb alone does not establish all server-side effects. `ensure_server()` may start the configured service; `close()` releases the client connection and does not stop that service. Check the matching coverage row before relying on an operation's side effects or replay safety. Methods using `get()` inherit its 15-second default; methods using `post()` inherit its 360-second default; both remain capped by configuration. `stream_events()` has its own wait behavior.

`post()` applies the client's replay-safety policy for known endpoint and payload combinations. `request(..., replay_safe=True)` is a caller assertion that the operation can be safely replayed. If a mutating call returns `outcome_unknown`, inspect its state first. When an operation has verified same-ID journal support, retry only with unchanged method, path, payload, and `request_id`.

## Common workflows

Each row shows the SDK call for the first operation; follow-up calls appear where needed. Use valid task, conversation, job, and evidence IDs from earlier successful responses.

| Scenario | SDK call |
| --- | --- |
| Find callers | `client.post("/api/repo/callers", {"root": root, "symbol": symbol, "limit": 50})` |
| Build repository context | `client.post("/api/context/pack", {"root": root, "query": task, "task_id": task_id, "phase": "edit"})` |
| Retry a known unstarted review job | `client.post("/api/async-jobs", {"action": "retry", "job_id": job_id, "root": root})`; only stored `review`/`review_diff` jobs failed as safely retryable queue-full are accepted. |
| Verify a change | `client.verify_receipt(task_id, criterion, root=root, evidence_type=evidence_type, passed=passed, command_id=command_id, evidence_id=evidence_id, details=details)`; then `client.verify_completion(task_id, root=root)` only when checking task-level completion |
| Continue a conversation | `client.continue_conversation(conversation_id, prompt)` |
| Cancel an asynchronous job | `client.post("/api/async-jobs", {"action": "cancel", "job_id": job_id})` |
| Resume a task | `client.coord("task_resume", root=root, task_id=task_id, **task_binding)` |
| Retrieve evidence | `client.post("/api/evidence/get", {"evidence_id": evidence_id, "verify": True})` |
| Retrieve a bounded evidence page | `client.post("/api/evidence/get", {"evidence_id": evidence_id, "verify": True, "offset": 0, "max_chars": 1000})` |

For bounded retrieval, send both `offset` and `max_chars`, or a `slices` array of 1–16 objects containing only those two fields. Offsets and limits count Unicode characters; at most 50,000 characters may be requested in total. The Hub verifies the original evidence before slicing and returns its unchanged source identity and verification status. Single pages include `next_offset` (null at the end); multi-slice pages return every requested range. Omitting all range fields deliberately retrieves the entire evidence item.

These calls return the Hub response dictionary directly. Check `success` before using a result; on failure, retain its `error`, `terminal`, `retryable`, and `retry_after_seconds` fields. A transport error may include `outcome_unknown` and `request_id`, so inspect operation state before replaying a mutation.

## Release evidence

This guide describes the Python source API. It does not prove package installation, clean-host update, MCP adapter/daemon revision identity, live model availability, or runtime quality. Check [current release status](../README.md) and [testing guidance](TESTING.md). Historical plans and earlier workflow pass counts do not validate a new branch or installation.
