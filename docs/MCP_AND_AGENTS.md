# MCP and coding-agent integration

Use the [installation guide](INSTALLATION.md) to configure a client and the
[provider matrix](PROVIDER_INTEGRATION_MATRIX.md) to select its integration route.
This guide describes Hub contracts in the checked-out source. The connected
server's **live `tools/list` schema** determines the tools, actions and fields a
client can actually call. Generated files and a successful setup report do not
prove a live connection or a successful model request.

## Connection and repository scope

Hub setup defaults to stdio MCP manifests and provider instructions, except
setup-managed Codex, which uses the shared loopback HTTP route by default. Generated
project-local stdio manifests use `target_root` as `cwd`; global stdio manifests
use `install_dir`.
**Global MCP `cwd` is the installation directory, not the user's repository.**
Supply the explicit absolute repository `root` for repository, task, memory and
project RAG operations. Do not infer scope from the agent's current directory or
copy a path from another machine's historical log.

The intended runtime topology is one user-scoped daemon with client stdio
adapters; each client can have its own adapter process. Adapter multiplicity
does not authorize starting a private Hub application per agent. See
[operations](OPERATIONS.md) for service ownership and current runtime checks.
Hub HTTP is loopback-only and single-owner, with no Hub API token or tenant
partition. `X-LocalAI-Agent` selects attribution/formatting, not authorization.
Host permissions and operation-specific scope/consent checks remain in force.

Choose one MCP route per client: native plugin/extension or setup-managed
standalone entry. Do not enable duplicate Hub server entries. Where a host lazily
loads tools, use its advertised wrapper and server alias; do not assume another
provider's alias or API is available.

### Shared Codex HTTP transport

For setup-managed Codex, `[mcp_http].enabled = true` (the default) selects
`http://127.0.0.1:<mcp_http.port>/mcp` instead of a subprocess entry; the
port defaults to `11436`. The supervisor owns that loopback listener through
[`mcp_http.py`](../src/local_ai_hub/mcp_http.py). It serves MCP Streamable HTTP,
separately from the Hub REST API on the configured `server.port` (default `11435`).
REST `/health` or `/ready` success does not establish an MCP handshake.

Setup validates MCP initialization, server identity and a session header before
selecting HTTP. For an enabled native Codex plugin, setup generates the route in
its installation-local plugin manifest; for a profile without the plugin, it
updates the standalone Codex entry. If the probe fails, standalone configuration
stays unchanged. An enabled plugin retains its existing route: stdio remains
stdio, while a previously setup-managed HTTP route stays HTTP until the listener
is ready again or setup successfully selects another route. Direct plugin
installs retain their bundled stdio route. An HTTP entry has no subprocess `cwd`,
and repository calls still need their explicit absolute `root`. Set
`mcp_http.enabled = false` to retain stdio. If the listener cannot bind, the
supervisor keeps the Hub running but does not rewrite an already selected HTTP
manifest; that Codex route is unavailable until the listener is restored or
setup switches the manifest back. Clients still configured for stdio remain
usable. See
[`build_codex_mcp_entries`](../tools/setup.py) and
[the Codex bundle](../plugins/codex/local-ai-hub/README.md).

## The public tool families

There are seven tool families. Feature and hardware profiles can omit a tool or
individual actions; a table row is not permission to call every action.

| Family | Purpose | Important boundary |
|---|---|---|
| `local_ai_status` | Compact Hub/model readiness | Use `detail="brief"`; it has no `action`, `root` or `workspace`. |
| `local_ai_repo` | Indexed facts, search, source relationships, adaptive context and Git/change analysis | Select an exposed action and supply the actual repository root. |
| `local_ai_artifact` | Exact source and stored evidence | `source` uses `root`/`path`; `get` and `slice` require a returned `artifact_id`. |
| `local_ai_rag` | Root-scoped semantic retrieval and document ingestion | Semantic candidate counts are approximate; use lexical repository search for exact source matches. |
| `local_ai_coord` | Plans, task lifecycle, scoped memory, leases and verification | Read current revisions before mutations; never manufacture evidence or ownership. |
| `local_ai_task` | Profile-enabled model work, routing, evaluation and async controls | Check action-specific inputs, installed backend/model and quality gates. `compress` is not a substitute for review. |
| `local_ai_work` | Bounded delegated work and existing work lifecycle | `submit` requires a qualifying profile, feature gate, explicit scope/permissions and task-quality checks. |

The [API registry](API_REGISTRY.md), [HTTP guide](HTTP_API.md) and
[Python SDK](PYTHON_SDK.md) describe the other interfaces. The source registry is
[`operation_contracts.py`](../src/local_ai_hub/operation_contracts.py), with
profile selection in [`features.py`](../src/local_ai_hub/features.py).

## Retrieve only the evidence the task needs

Reuse fresh sufficient evidence. For a known filename, term or symbol, use one
bounded `search` or `code_index` call, then inspect the relevant source slice:

```text
local_ai_repo(action="search", root=ABS_ROOT, query="exact symbol or filename")
local_ai_artifact(action="source", root=ABS_ROOT, path="src/example.py", line_start=20, line_end=60)
local_ai_artifact(action="slice", artifact_id=RETURNED_ARTIFACT_ID, offset=0, max_chars=2000)
```

These are call-shape examples with placeholders. Use `source` for repository
files; the stored-artifact `slice` action does not accept `path` or line numbers.

When a substantial planning/edit/review task lacks sufficient evidence, request
`local_ai_repo(action="context", mode="adaptive", ...)`. Context may combine
indexed, structural, lexical, Serena and RAG evidence. Deterministic evidence
remains authoritative; model ranking/compression cannot invent facts. Reuse
evidence IDs and context revisions. Respect returned scope, stale/incomplete
coverage and guarded override requirements. Configure project hints and
exclusions through [project configuration](PROJECT_CONFIGURATION.md).

`local_ai_rag(action="list")` returns a page of workspace IDs, counts, and
registered roots when available. Specify `limit` and `offset` to navigate
pages. The first page defaults to 20 workspaces.

RAG `index` and `docset_index` can receive `document_languages` as a map from
repository paths to explicit language identifiers or `null` for unknown. Pass
`language` on `search` and `docset_search` when the query language is known.
Semantic matches require current qualification for both the query route and
the document's recorded route. Use lexical results when semantic retrieval is
unavailable.

Register an unindexed stable root with one exposed `preprocess` call and continue
independent work; do not poll, force-refresh or restart preprocessing as a retry.
Local reasoning/review actions are used only when their actual action is exposed
and the task, input privacy, backend and quality gates permit it. Model roles and
profile-dependent defaults are documented in [model capabilities](MODEL_CAPABILITIES.md).

For structural-search paging, retain both `next_offset` and `next_match_offset`
and return them as `file_offset` and `match_offset`; an exact-path search advances
only the match cursor. Preserve any returned revision and use `expected_revision`
when the active schema supports it. Do not assume a cursor is valid after source
or file-order changes. Never combine a nonzero general `offset` with `file_offset`.

## Plans, tasks and verification

Read an existing plan with `plan_list`, `plan_get` or `plan_board_view` before
adding work. Durable plan state lives in `.local-ai-hub/plans/`; specifications
can link requirements but are not a second task board. Use supported plan actions
with the current `expected_revision`, and bind Agent OS work using `plan_bind_task`.
Do not edit plan storage by hand.

`plan_get` returns the complete available plan in both the structured result and
the JSON text content; budget-limited results keep their partial status explicit.

To retrieve every card with `plan_board_view`, request pages with the same
`plan_id` and `query`, advancing `offset` with each response's `next_offset`.
`limit` defaults to 50 and is capped at 100. Use `total_items` and per-column
counts to track the board totals; `returned_count` is only the current page.
Continue while `has_more=true`, and do not treat `partial=true` or
`complete=false` as a complete board. An exact task ID in `query` remains the
narrow lookup for one card. Each card includes `plan_id`, `task_id`, and
`plan_file_revision`; pass them to `plan_task_edit` as `expected_revision`.

New Agent OS tasks require concrete acceptance criteria and a typed verified
execution graph. The following is the `contract` object for `task_create`:

```json
{
  "goal": "Verify the corrected documentation examples",
  "acceptance_criteria": ["documented command examples pass validation"],
  "slo_profile": {
    "verified_execution": {
      "version": 1,
      "units": {
        "documented command examples pass validation": {"evidence_type": "test"}
      }
    }
  }
}
```

Use the supported workspace bootstrap for a new project, and retain the returned
task ID. A task contract is a requirement, not proof that its criterion passed.
Use `task_checkpoint` with explicit `root`, `task_id` and a `checkpoint` object
containing `phase`, `next_action`, `affected_paths`, `evidence_ids`, `blockers`
and `state_data`; these are nested checkpoint fields, not top-level MCP
arguments. Read `task_get` for the current checkpoint revision. Preserve
session/attempt binding through the installed host's supported protocol; do not
invent fence fields that its MCP schema does not expose.

Run actual bounded tests/lint/builds with the host-native command tool, record
authentic receipts, then use `verify_completion` before `task_complete`.
`plan_validate` checks plan validity only. A model handoff, source review,
checkpoint or cache hit is not a verification receipt. See
[verified execution](VERIFIED_EXECUTION.md) for supported evidence types and
completion requirements. An explicit operator waiver records unverified
completion; it does not create passing receipts or bypass ownership checks.

If checkpoint storage succeeded but plan synchronization failed, reread the
plan and reconcile the existing binding. Only `checkpoint_sync="reconciled"`
confirms pending progress was applied; do not repeat the stored task mutation or
overwrite conflicting plan changes.

### Session-bound task ownership

For an existing task with a persisted `context.session_id`, a generic MCP client must claim the task using that exact session and a stable `client_instance_id` matching `[A-Za-z0-9_.-]{1,128}`. The successful claim returns a public `attempt_fence`; keep the whole object unchanged. After claiming, read `task_get` to obtain the current task, including `binding_revision` and `checkpoint_revision`.

```python
claim = local_ai_coord(
    action="task_claim", root=ROOT, task_id=TASK_ID,
    session_id=STORED_SESSION_ID, client_instance_id=CLIENT_INSTANCE_ID,
)
assert claim["success"] is True
current = local_ai_coord(action="task_get", root=ROOT, task_id=TASK_ID)
assert current["success"] is True
task = current["task"]
result = local_ai_coord(
    action="task_checkpoint", root=ROOT, task_id=TASK_ID,
    session_id=STORED_SESSION_ID, attempt_fence=claim["attempt_fence"],
    expected_binding_revision=task["binding_revision"],
    expected_revision=task["checkpoint_revision"],
    checkpoint=CANONICAL_CHECKPOINT, idempotency_key=UNIQUE_OPERATION_ID,
)
```

These are MCP call examples: substitute the authorized absolute root, returned task identity, stored session and actual checkpoint. The checkpoint contains `phase`, `next_action`, `affected_paths`, `evidence_ids`, `blockers` and `state_data`, including the required memory audit when supplied memory informed the work. After each successful mutation, retain its renewed `attempt_fence` for the next operation. An expired fence cannot authorize another write.

Checkpoint, fail, transition, complete, rollback, resume, heartbeat, zombie reap and worktree cleanup accept the session and attempt fence. Session-bound checkpoint, resume, completion and cancellation also require a stable `idempotency_key` and `expected_binding_revision` from the current `task_get` response. That opaque digest binds the full stored contract, owner, repository scope and session. The server validates the digest again at persistence before deriving the stored binding; clients do not need private contract fields to construct the request. Checkpoints additionally require `expected_revision` from `checkpoint_revision`. Advanced clients may instead supply the exact explicit `expected_binding`, `expected_root` and `expected_criteria` fields. Read actions do not accept `attempt_fence`. Omit the response budget or use at least 512 tokens for mutations; if the complete claim cannot fit, rejection reports `operation_not_started=true` before allocating an attempt. Resolve binding and ownership conflicts from current task state before another mutation.

Generic MCP `task_create` accepts no `session_id`, `client_instance_id` or `attempt_fence` aliases. A sessionless task does not gain a session by passing one to `task_claim`. Use an already persisted session binding or the exposed, authorized session-repair workflow when its preconditions hold. The OpenCode metadata channel binds its session and retains its attempt fence internally; it rejects conflicting explicit values. Do not extract private fenced-work state from checkpoints or treat withheld fields as missing storage.

### Memory and repository knowledge

Use `memory_find` for relevant task/session memory. Check volatile claims against
current source; use real supplied record IDs in `state_data.memory_audit` and
record a reason when no supplied memory was used. Do not replace server-managed
`memory_context` or invent adoption evidence. Record verified reusable findings
only in the scope accepted by the active schema.

Read durable repository knowledge using `local_ai_repo(action="knowledge_query")`.
Publish repository knowledge through the reviewed Git workflow at
`/api/repo/knowledge/manage`; task/session `memory_record` is not a repository
knowledge publishing shortcut. Use `negative_knowledge_preview` for a reviewed
incident candidate. Preserve provenance and unresolved blockers.

Dependency links retain their pinned revision when a Git checkout converts a
knowledge record between consistent LF and CRLF line endings. Publishing an
edit still requires the exact revision read from the current checkout.

## Responses, asynchronous work and recovery

The output envelope and context-content budgets are separate. The active
`[mcp.response_budget]` configuration and explicit `max_response_tokens` govern
the final response. Use bounded artifact slices for details; a smaller requested
budget must not silently grow.

Ordinary MCP and HTTP responses omit the `response_budget` accounting object,
including when a request sets `max_response_tokens` or lists that name in
`extra_fields`. With detailed diagnostics enabled, task actions and `plan_list`
include it; context responses include it when `extra_fields` explicitly requests
`response_budget`. Other actions require the explicit `debug` response profile.
Hard-quota and retry state remain in top-level error fields; same-named data
nested in user documents is preserved.

- Reuse `cache_hit` and `coalesced` results; do not submit duplicate work.
- `in_progress`, a timed-out wait or acknowledged cancellation is not a terminal
  result. Retain job/work IDs and use only their supported lifecycle controls.
- Honor retry hints for replay-safe requests. `outcome_unknown` does not grant
  permission to repeat a mutation; inspect the durable outcome first.
- If the live schema has no action for an operation, use the authorized native
  tool directly. After calling an advertised Hub action, native fallback requires
  explicit `terminal=true` and `retryable=false`; a transport error alone is
  insufficient. A denial cannot authorize a bypass.
- Hub-classified unknown commands additionally require
  `native_fallback_allowed=true` and native-tool authorization. A dangerous
  command, a denial or `native_fallback_allowed=false` blocks that fallback.

Model delivery can be synchronous or asynchronous only on supported operations.
Check the live schema and [HTTP API](HTTP_API.md) for `delivery`, `job_action`
and job lifecycle inputs instead of assuming `submit` exists on every profile.
Use a known job ID for `status`, bounded `wait`, `result` or `cancel`; readiness
comes from `local_ai_status`. Do not poll in loops.

Accepted async jobs retain one server-owned execution budget across queue wait,
task-context compilation, provider calls and safe retries. Nested model calls
reserve against that same ledger; client-supplied budget snapshots are ignored.
Provider usage is bounded from token estimates and configured output caps, not
post-hoc billing. A cancelled waiter does not refund work already reserved.
Adaptive context retrieval has no mid-call cancellation API, so the worker
checks the completion-safe deadline around it; retrieval already in progress
may finish after that deadline.

## Keep instructions synchronized

The canonical sources are `generator.py` for model/tool instructions and
`repo_plan/host_adapters.py` for the managed planner block. Setup generates
installed instructions from effective configuration. The seven checked-in
provider bundles are portable defaults snapshots, not a capture of one
developer's hardware or installed state.

Installed action selectors and `x-operation-contract` metadata, including nested
action input schemas, use the same effective feature snapshot. The portable
operation catalog still describes all registered actions. Disabling Laya removes
`laya_decision` from the installed coordination contract and omits its instructions
from generated policies and host context hooks. Enabling it advertises an
advisory operation; callers must still check provider readiness and the live
schema before using it.

Run `python tools/sync_provider_docs.py --check` to detect bundle drift and
`--write` after intentional source changes. Follow
[documentation maintenance](DOCUMENTATION.md) and the
[contributor guide](../AGENTS.md). Do not paste whole generated policies into
installation prompts or hand-edit each provider copy.
