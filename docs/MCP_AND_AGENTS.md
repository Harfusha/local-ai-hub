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

For `local_ai_repo(action="git_status")`, use the Git working tree root
for a complete checkout view. A subdirectory root limits status to that
directory. Returned paths are relative to the supplied root. A rename across
the boundary appears as an addition or deletion on the visible side.
Both status routes list individual untracked files even when Git is configured
to hide them. Git ignore rules still apply.
If the response is truncated, inspect the target with `path` before assuming
it is clean. The filter runs before the list is shortened. It accepts paths
such as `./src/main.py`, directories, and absolute names under the supplied
root. It checks both ends of a rename even if the old file no longer exists.
Parent traversal and absolute paths outside the root return an error.

To enumerate the complete status inventory, start with `file_offset=0`.
Pass `next_offset` as `file_offset` and the first page's `inventory_revision`
as `expected_revision` until `has_more` is false. Use the same root and path
throughout. Each page contains up to 50 whole entries. A file with both
staged and unstaged changes has two entries. Renames and copies also have
a separate entry with both paths. If the inventory changes, start again
from zero. If `continuation_reason` is `page_window_limit`, narrow the path.
The revision identifies the branch, scope, paths and status categories.
It does not establish file contents or authorize a write.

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
selecting HTTP. For the setup-managed Codex plugin, it writes the Hub route to
the standalone `[mcp_servers.local-ai]` configuration and disables only the
plugin's bundled `local-ai` MCP server. The plugin stays enabled, preserving
its skills and hooks. This avoids two Hub MCP routes while leaving the plugin
active. If the listener is not ready, setup leaves configuration unchanged.
Explicit user-owned transport settings and conflicting routes are preserved for
review. Manual plugin installs retain the bundled stdio route. An HTTP entry
has no subprocess `cwd`, and repository calls still need their explicit
absolute `root`. Set `mcp_http.enabled = false` to retain stdio. REST
`/health` or `/ready` success alone does not prove the MCP handshake. See
[`build_codex_mcp_entries`](../tools/setup.py) and
[the Codex bundle](../plugins/codex/local-ai-hub/README.md).

Run `python tools/verify_agent_handshake.py --probe-mcp-http` to check the
configured shared listener independently of stdio. The probe initializes
one loopback session, compares the advertised tool names with the generic
HTTP adapter's effective catalog and closes its session. A mismatch or
unconfirmed close returns a nonzero exit code. This check calls no tools
and cannot establish IDE trust, model readiness or individual action access.
The separate `--probe-mcp` option starts a temporary stdio server.

## The public tool families

The current source defines eight tool families. Feature and hardware profiles can omit a tool or
individual actions; a table row is not permission to call every action.

| Family | Purpose | Important boundary |
|---|---|---|
| `local_ai_status` | Compact Hub/model readiness | Only `detail="brief"` is supported. It has no `action`, `root`, `workspace`, `min_duration_ms` or `trace_action` parameters. Use the [HTTP trace endpoints](HTTP_API.md#http-api) for trace inspection. |
| `local_ai_repo` | Indexed facts, search, source relationships, adaptive context and Git/change analysis | Select an exposed action and supply the actual repository root. |
| `local_ai_artifact` | Exact source and stored evidence | `source` uses `root`/`path`; `get` and `slice` require a returned `artifact_id`. |
| `local_ai_rag` | Root-scoped semantic retrieval and document ingestion | Semantic candidate counts are approximate; use lexical repository search for exact source matches. |
| `local_ai_coord` | Plans, task lifecycle, scoped memory, leases and verification | Read current revisions before mutations; never manufacture evidence or ownership. |
| `local_ai_task` | Configured model work, routing, evaluation and async controls | Check action-specific inputs, configured backend/model availability, request limits and runtime resources. Quality evaluations do not gate ordinary dispatch. `compress` is not a substitute for review. |
| `local_ai_recipe_candidates` | Recipe discovery, candidate versions and qualification evidence | Planning requires authorization. These actions cannot execute experiments or activate a recipe. |
| `local_ai_work` | Bounded delegated work and existing work lifecycle | `submit` requires the bounded-work feature, explicit task/path scope, applicable authorization and request limits. Evaluation evidence is informational. |

The [API registry](API_REGISTRY.md), [HTTP guide](HTTP_API.md) and
[Python SDK](PYTHON_SDK.md) describe the other interfaces. The source registry is
[`operation_contracts.py`](../src/local_ai_hub/operation_contracts.py), with
profile selection in [`features.py`](../src/local_ai_hub/features.py).

## Explicit cross-agent CLI dispatch

The optional `local_ai_hub.agent_dispatcher` module is a CLI helper, not an
automatic server or MCP lifecycle. Polling active tasks and launching an
assigned agent requires an explicit one-shot command:

```powershell
python -m local_ai_hub.agent_dispatcher --once --root "C:\Projects\Example"
```

Direct dispatch requires both `--agent` and `--prompt`. Missing or mixed modes
fail before polling or spawning a process. Automatic task-assignment dispatch
accepts only the supported agent names (`codex`, `claude`, `opencode`, `gemini`,
`antigravity`); unsupported task data is recorded as a failed dispatch and is
not executed. A failed attempt is not retried automatically. The CLI uses an
argument vector, a bounded process timeout and no shell.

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
Semantic matches use the currently configured embedding route and the
document's recorded embedding identity. The runtime checks the actual loaded
provider/model identity and vector dimension; lexical results remain available
when semantic routing or runtime availability is absent. A model qualification
receipt is not required for ordinary retrieval.

Register an unindexed stable root with one exposed `preprocess` call and continue
independent work; do not poll, force-refresh or restart preprocessing as a retry.
Local reasoning/review actions are available when their actual action is exposed;
the request still follows input privacy, provider availability, context and
resource limits, and its action-specific output contract. Model roles and
profile-dependent defaults are documented in [model capabilities](MODEL_CAPABILITIES.md).

For structural-search paging, retain both `next_offset` and `next_match_offset`
and return them as `file_offset` and `match_offset`; an exact-path search advances
only the match cursor. Preserve any returned revision and use `expected_revision`
when the active schema supports it. Do not assume a cursor is valid after source
or file-order changes. Never combine a nonzero general `offset` with `file_offset`.

## Optional plans, tasks and verification

Routine solo repository work does not require a plan, task, checkpoint, receipt
or completion ceremony. Use this lifecycle only when the user requests durable
tracking or verification, or when work crosses owners/sessions and needs shared
coordination. For formal acceptance, use the requested acceptance contract.

When using a plan, read an existing one with `plan_list`, `plan_get` or
`plan_board_view` before adding work. Durable plan state lives in
`.local-ai-hub/plans/`; specifications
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

When a task contract is warranted, define its acceptance criteria and typed
verification graph. The following is the `contract` object for `task_create`:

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

For a task you chose or were asked to track, create it through the supported
task API and retain its returned task ID. The first explicit task create
initializes the standard shared project workspace and stable identity when they
are missing; no separate bootstrap step is needed. A read-only project or a
conflicting identity is still rejected. A task contract is not proof that its
criterion passed.
Use `task_checkpoint` with explicit `root`, `task_id` and a `checkpoint` object
containing `phase`, `next_action`, `affected_paths`, `evidence_ids`, `blockers`
and `state_data`; these are nested checkpoint fields, not top-level MCP
arguments. Read `task_get` for the current checkpoint revision. Preserve
session/attempt binding through the installed host's supported protocol; do not
invent fence fields that its MCP schema does not expose.

When explicit acceptance requires receipts, run the requested bounded
tests/lint/builds with the host-native command tool, record their authentic
receipts, then use `verify_completion` before `task_complete`. Otherwise, a
routine local change can be reviewed and reported directly without creating a
task or receipt. `plan_validate` checks plan validity only. A model handoff,
source review, checkpoint or cache hit is not a verification receipt. See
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
For a specific record, use `history: business_rule/RECORD_ID` as the query.
The response includes up to 20 local Git commit IDs and commit times for that
record path, the observed HEAD, and whether the working record differs. History
follows Git renames in local ancestry and omits commit messages. Append `@BRANCH`
to query a local branch. An unavailable Git checkout is reported explicitly.
Use `graph-history: business_rule/RECORD_ID` to inspect up to four historical
declared graphs, with up to eight nodes per graph. The optional `@BRANCH`
selects a local branch. Pages follow first-parent history. Append
`~NEXT_CURSOR` to the query using the returned `next_cursor` to continue.
Check the returned `head` across pages to detect branch movement. Graphs come
from validated Git records, include removed
relations in earlier snapshots, and report truncation or unavailable history.
They describe declarations at those commits, without verifying historical source behavior.
For business-logic quality evaluation, pipe a JSON case list into
`python -m local_ai_hub.business_logic_evaluation`. Each case supplies `case_id`,
`language`, `gold_ids`, `prediction_ids`, `matches` containing `gold_id` and
`prediction_id`, and explicit `label_reviewed` and `mapping_reviewed` flags.
Mappings must be independently reviewed and one-to-one. The report separates
languages and no-match cases. Missing reviews remain unscored. This descriptive
scorer does not establish reviewer identity, dataset provenance or model qualification.
An explicit business-logic overview query (for example `business logic`,
`business process`, `business rules`, `workflow`, `obchodní logika`,
`obchodní procesy`, `procesní pravidla`, or `doménová logika`) returns up to eight loaded
process, rule, entity, feature, and integration declarations in stable groups
when no `limit` is supplied. The response sets `query_mode` to
`business_logic_overview`; `answer_status` remains `declarations_only`, and
catalog completeness and result truncation remain explicit. When current
preprocessing has a project business-logic draft, the response may also include
`business_logic_draft`: source-cited `llm_draft` claims with per-file coverage.
The draft can include `entities` and `relationships` alongside `rules` and
`processes`. Each entity has a title, a description of its role, and source
evidence IDs. A relationship names two listed entities and cites its supporting
evidence. These interpretations are subject to the same citation freshness
checks. Relationships are generated within the supplied evidence batch and
remain unverified draft claims.
The Hub rechecks cited quotes against current source before returning them;
stale or unavailable citations hide generated claims. This optional draft is
incomplete model output, not a verified or complete business model.
Source observations may include `sql_table` for table declarations,
`sql_constraint` for supported CREATE and ALTER constraints, `sql_foreign_key`
for explicit table or inline column references, and
`test_observation` for test-only evidence. These labels
identify the source of the observation and do not establish domain behavior.

### Business-logic acceptance

The offline `python -m local_ai_hub.business_logic_acceptance` commands read JSON
from stdin and write JSON to stdout. Keep source excerpts and review files local
when they contain private project data.

- `extract` accepts a bundle with `revision` and `drafts`. Each draft has
  `case_id`, `language`, the source-refreshed `business_logic` object, and
  `source_files` mapping independently scoped repository-relative paths to
  complete UTF-8 file contents. Include uncited files in the review scope so
  missing claims remain visible to the label reviewer. Preserve original line
  endings when decoding bytes. Extraction checks citation digests and lines
  against these files.
- Alternatively, use `extract --source-root <absolute-project-root>` with
  `source_paths` in each draft instead of `source_files`. Only explicitly
  selected UTF-8 files are read. The collector rejects paths outside the root,
  duplicates and oversized bundles. It preserves original line endings.
  The revision is a 40-character Git HEAD or 64-character scoped source
  manifest digest. For the latter, use `digest` on
  `{"cases": {case_id: {relative_path: sha256}}}`. Extraction rejects stale
  evidence and missing claim citations and records the source hashes.
- `prepare` accepts the extracted candidate and emits a source-only packet.
  Give this packet to the label reviewer without the candidate predictions.
- `preflight-pair` is an explicit read-only check for a matched business page
  synthesis comparison, not model qualification. Run
  `python -m local_ai_hub.business_logic_acceptance preflight-pair < pair.json`.
  The stdin envelope contains a source-only `manifest` (schema
  `hub.business_synthesis.paired_qualification_source_manifest.v1`, exact
  `source_manifest_revision`, `source_packet_sha256`, `blind_packet`,
  and cases with `case_id`, `group`, `language`, `source_files`,
  `source_sha256`), `inventories` keyed by case ID (actual canonical evidence
  batches, not labels), explicit `config_snapshot`, `mode_snapshot` with
  `mode`, `revision`, `degraded`, and `budget` with `max_calls`,
  `max_input_tokens`, `max_output_tokens`, `timeout_seconds`. Optional
  `citation_retry_round: 2` checks the existing minimum-size retry recipe
  instead of the default initial batch. The JSON input is bounded to 32 MiB.
  Exit 3 means unverified, including `input_ready: true` with
  `business_synthesis_live_adapter_unsupported`; exit 2 means invalid input.
  Missing inventory IDs, stale evidence, or a batch that does not fit both
  configured routes are reported without model calls, raw prompt/source
  output, hardware or config auto-discovery, artifact storage or activation.
  A declared mode and static fit do not establish live admission or quality.
- `digest` computes the canonical JSON SHA-256 of any input document.
  The reviewed gold envelope contains `reviewed`, `reviewer_id`,
  `packet_sha256`, and cases with `case_id` and `claims` containing `id`
  and `statement`.
- A separate reviewer supplies the mapping envelope with `reviewed`,
  `reviewer_id`, `candidate_sha256`, `gold_sha256`, and cases containing
  `case_id` and `matches` with `gold_id` and `prediction_id`.
- Freeze the policy independently before assessment. It contains `languages`,
  `min_cases_per_language`, `min_no_match_cases_per_language`,
  `min_precision`, `min_recall`, and `min_no_match_accuracy`.
  Run `assess --policy-sha256 HASH --source-root <absolute-project-root>` with
  a bundle containing `candidate`, `gold`, `mapping`, and `policy`. Supply
  `review_signatures` and `--config` with the configured reviewer public keys
  for authenticated acceptance. The policy hash uses the `digest` command.
  Exit codes are 0 for pass, 1 for failed thresholds, 2 for invalid input, and
  3 for unverified acceptance.

Assessment checks current scoped source bytes and the Git HEAD or scoped
manifest revision. Without a source root or authenticated reviews, acceptance
remains unverified. A Git HEAD alone does not establish a clean worktree.

The tool checks content identities and distinct declared reviewer IDs.
An operator must verify actual reviewer identity, independent labeling,
policy freeze time, candidate provenance, and source freshness. A passing
score does not authorize promotion or establish whole-project coverage.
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
- Use the matching advertised, enabled, available and authorized Hub action first;
  reuse sufficient fresh evidence and skip unrelated calls. Use permitted cheap
  actions in gaming, preprocessing and eco/power-saving modes. Use authorized
  native tools for inherently native or known unavailable routes before dispatch.
  After an advertised Hub action, native fallback requires explicit `terminal=true`
  and `retryable=false`, except a bounded authorized native read after a positively
  read-only transport failure. A denial or unresolved mutation cannot authorize bypass.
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

For a terminal job explicitly marked `safe_to_retry`, MCP supports
`local_ai_task(action="retry", job_id="...", root="ABSOLUTE_REPOSITORY_ROOT")`.
The server checks the repository and eligibility again and retains the original
budget. Unknown outcomes require reconciliation. A retry creates a new job;
inspect its returned ID before requesting further work.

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

## Portable project knowledge

New Git project bootstrap creates `.local-ai-hub/.gitattributes` with LF
checkout rules for the project manifest, knowledge, agent records and plans.
Commit this file alongside the project metadata. Existing attribute files
are preserved and must already provide equivalent rules before bootstrap.
For existing projects, preview the migration with the local operator CLI.
Review the appended rules and revisions before applying.

```powershell
$root = "C:\path\to\project"
$preview = python tools/hubctl.py knowledge portability-preview --root $root | ConvertFrom-Json
$preview | ConvertTo-Json
python tools/hubctl.py knowledge portability-apply --root $root --apply `
  --expected-revision=$($preview.attribute_revision) `
  --preview-digest=$($preview.preview_digest) --operation-id portable-attributes
```

Apply only when the preview reports `review_required`. The operation preserves
existing rules and refuses changed revisions. Commit the resulting attributes
with the project metadata. The management API also exposes `preview_portability`
and explicitly authorized `save_portability`.

Source evidence retains its byte digest. Git-backed LF/CRLF checkout variants
are accepted only when verified against the Git blob. Other changes remain
stale and require source review. Local journals must remain ignored and
untracked.

## Vision coordinates

Image-only review findings include `bbox_source: "model_estimate"` when a
bounding box is supplied. Coordinate bounds are validated against the image
dimensions. The model's localization still requires visual confirmation.
DOM-grounded findings without a box have `bbox_source: null`.

For an explicit, potentially expensive stored-vector count for the workspace of one registered project, call local_ai_repo with action=preprocess_status, mode=vector_coverage and the absolute root. Ordinary status leaves vector coverage unmeasured. These counts do not verify live retrieval.
