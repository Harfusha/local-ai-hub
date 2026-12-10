# HTTP API

The source server is a single-owner loopback service, normally at
`http://127.0.0.1:11435`. `GET /health` is its lightweight liveness endpoint.
`GET /ready` is the readiness probe used by `HubClient` before sending work; a
listening service can remain unready while application initialization runs.
It requires no API token; it is not a remote or multi-tenant authorization
service. Repository operations additionally validate their root, task scope,
revision and operation-specific fences. See [the security model](SECURITY_MODEL.md)
for the trust boundary and `security.allowed_roots` behavior.

This guide describes important request contracts. The complete route inventory
is [API coverage](API_COVERAGE.md); the canonical implementation is the
[route registry](../src/local_ai_hub/http_route_registry.py), its linked handlers,
and [operation contracts](../src/local_ai_hub/operation_contracts.py).
Use [the Python SDK](PYTHON_SDK.md) for client helpers or
[the MCP guide](MCP_AND_AGENTS.md) for the compact agent interface. Presence of a
route does not establish a usable model backend or release acceptance.

These are the REST service's routes. Streamable HTTP MCP has a separate
loopback listener, normally `http://127.0.0.1:11436/mcp`, enabled by default through `[mcp_http]`. Set `mcp_http.enabled = false` to disable it. Its MCP
initialization handshake and session protocol are distinct from REST health
checks. See [transport configuration](CONFIGURATION.md#shared-codex-http-mcp-transport).

```sh
curl --fail http://127.0.0.1:11435/health
```

## Git change snapshot delta

`POST /api/repo/split_changes` with `mode="summary"` returns an observed snapshot revision, paging large worktrees through `continuation_token`; consume all pages before treating the summary as complete. To compare a prior summary with a current worktree, send `mode="delta"`, the prior `expected_revision`, and the completed current summary's `current_observed_change_set_id`; both revisions are required. The first delta page verifies current Git content from the server session. If no session exists, the server permits a bounded recomputation only for worktrees with at most 8 changed paths; larger snapshots fail closed and require a new summary. Later pages resume the immutable observed revision without reanalyzing the worktree. Send each returned `continuation_revision` with the next `offset`; stale or missing cursors require restarting at offset zero. `current_observed_change_set_id` is valid only for delta mode.

## Structural search pagination

`POST /api/repo/structural_search` accepts `{root, pattern, path?, max_results?, offset?, match_offset?}`, with `offset` meaning file index (0–100000), `match_offset` meaning the number of matches to skip in the starting file (0–100000), and `max_results` a strict integer from 1 to 1000 (default 30). The pattern must contain at most 512 characters; invalid root, path, or pattern inputs return HTTP 400 rather than triggering unhandled parsing exceptions. On `has_more=true`, resume using the returned `next_offset` as `offset` and `next_match_offset` as `match_offset`. For an exact `path`, `next_offset` is null and only `match_offset` changes. The response includes `complete`, `truncated`, and `truncation_reasons`; errors use the correct HTTP status. These numerical cursors are **not snapshot-safe** across source tree changes, so do not interpret them as a verified repository revision. The MCP `local_ai_repo(action="structural_search")` variant additionally exposes dedicated `file_offset` for scans beyond the shared MCP `offset` window.

`POST /api/repo/api_spec` returns the full OpenAPI paths map and endpoint inventory. The MCP `api_spec` projection preserves a small paths map; when the response is large relative to the budget, it omits the map and reports `paths_omitted=true`, retaining bounded endpoint evidence and the total count. Explicit MCP budgets below 512 tokens reject.

`POST /api/agent-state/context` performs ordinary context retrieval and does not trigger Laya inference or background capture. It accepts no Laya decision settings or consent/receipt fields. Repository `solve` requests can run typed Laya model-route, context-budget, retrieval-strategy, next-step, and bounded-delegation advisories when verified evidence and at least two meaningful options exist; each result remains within deterministic risk and backend gates.

Typed Laya request advice uses root-authorized `POST /api/laya/decision` or MCP `local_ai_coord(action="laya_decision")`, independent of Agent OS. It validates repository identity, current evidence, registered options and a server-derived deterministic baseline. `task_id` is optional and accepted only when it resolves to a real Agent OS task; lifecycle, completion, and watchdog categories remain task-bound. Subagent-budget advice is request-scoped metadata; it never starts agents. Laya cannot grant permissions or execute tools.

The Laya service stays available for the Hub process lifetime without loading its checkpoint at startup. The first eligible inference request loads the configured, hash-pinned local checkpoint lazily; read-only `runtime_status` does not load it. The session stays open through active work and for 600 seconds after the latest completed Laya request. Another loaded model or GPU reservation alone does not block Laya, and Laya never evicts or preempts another model. Missing provider/checkpoint or unknown/insufficient device capacity returns an isolated unavailable result; it does not change deterministic Hub behavior. Configuration alone does not prove that the installed checkpoint/provider is usable.

`POST /api/laya/decision` accepts exactly `{action:"laya_decision",root,laya_operation}`; `laya_operation.action` is `evaluate_decision`, `evaluate_context_source`, or `runtime_status`. The server forces advisory mode, derives canonical repository identity and optional task/session identity, validates evidence provenance and server baselines, and emits operational telemetry. Request-scoped outcomes do not create task-linked training candidates. Ordinary context retrieval does not trigger background Laya inference. Candidate capture, review, labels, splits and export remain under task-gated `curate_dataset` operations.

When no current qualification covers the requested advisory purpose, the Hub
returns HTTP 409 with `error_code="model_task_not_qualified"` before loading Laya.

Use `local_ai_coord(action="laya_decision", root=ABSOLUTE_REPOSITORY_ROOT, laya_operation={"action":"runtime_status"})` or `POST /api/laya/decision` with the same required root to inspect status without Agent OS. MCP returns `service_available` and `model_resident`; the HTTP response also includes lifecycle metadata. `runtime_verification` remains `NOT_VERIFIED` until device placement and release are independently confirmed.

For human labeling, submit `laya_operation={"action":"label","candidate_id":"...","target":"..."}`; the Hub binds it to the authorized repository/task/session and candidate. No SSH reviewer keys, per-example consent receipt, or separate approval record is required. A local-model review submits only `candidate_id`; the installed local reasoning route must pass its availability and provenance checks, and the Hub binds the typed result plus actual model/runtime provenance. Model review remains separate from human labels and human-confirmed training export. There is no remote reviewer or cloud fallback. Candidate get stays blind to Laya output and labels; use the bounded `runtime_output_history` operation to inspect runtime outcomes separately. Ordinary diagnostics and ZIP exports remain metadata-only.

`POST /api/diagnostics/export` requires `[telemetry].mode = "full"`; enable detailed diagnostics through the native desktop Settings view, CLI, or active configuration. With telemetry off or minimal, it returns HTTP 409 with `error_code=detailed_diagnostics_disabled` before collecting or exporting data.

`POST /api/search` skips exact total counting by default to keep repository
search responsive. Its response reports `count_exact`; callers that need a
precise lexical `total_matches` send `search_mode: "lexical"` and
`exact_count: true`. `exact_count` is an HTTP-only JSON boolean; the public MCP
search action does not accept it. When omitted or false, clients must treat
`total_matches` as non-exact and use `count_exact` as the authority.

Code declaration lookup (`POST /api/code/declaration`) returns HTTP 404 with
`error_code=declaration_not_found`, `terminal=true` and `retryable=false` when
the requested symbol is absent. An empty symbol returns HTTP 400 with
`error_code=invalid_symbol`; successful lookups return HTTP 200.

`POST /api/patch/validate` returns HTTP 200 when validation completes, including
when `valid=false`; `success` reports that the validation ran, while `valid` and
`syntax_valid` report its result. Missing, empty or non-string patch input
returns a terminal HTTP 400 response.

Patch and repair operations forward verification receipts produced by the command
broker. A successful command without a receipt reports
`verification_receipt_warning`; it does not mint fallback evidence or establish
task completion. Completion still requires the persisted command, artifact,
actual task owner, repository revision and receipt checks.

Project RAG operations (`/api/rag/index`, `/api/rag/search`,
`/api/rag/ingest_document`, `/api/rag/ingest_diagram`) require an explicit
absolute authorized `root`. Each workspace is bound to that real repository
root; supplying another project's workspace rejects before reading or writing
its contents. Diagram files must remain inside that root without symlink or
junction traversal. Owner-global docsets retain their separate namespace.

RAG indexing accepts an optional `document_languages` map from repository paths
to explicit language identifiers or `null` for unknown. Scheduled indexing
preserves the map in its durable job. RAG search accepts optional `language` for
the query. Semantic retrieval requires current qualification for the query and
the recorded document route. Searches can still return lexical matches when
that evidence is unavailable. Background reconciliation reindexes documents
with a recorded language when a matching document route becomes qualified.
During a partial update, files with stored vectors and an unavailable document
route retain their last indexed contents. The response lists deferred updates
in `remaining_changed_paths`.

`POST /api/artifact/list` accepts `kind="frontend-review-bundle"` for the Vision
Review capture chooser. Pass `limit` from 1 to 100 and return the entire
`next_cursor` as `cursor` to continue. The catalog exposes bounded metadata
including title, capture time, privacy mode and reported readiness. Actual
review uses the selected bundle with `POST /api/task/vision`.

`GET /api/rag/workspaces` returns the first 20 workspaces ordered by ID.
Pass both `limit` (1–100) and `offset` (0–2147483647) to select a page.
The response includes `workspaces`, `total`, `limit`, and `offset`.
Each row carries `workspace_id`, counts, registration status and the
registered root when available.

`POST /api/route` uses the canonical string fields `query` and `text`; `task` and `context` are rejected rather than treated as aliases. The MCP `local_ai_task(action="route")` adapter translates its canonical `task` and `context` fields to `query` and `text` at the HTTP boundary. `POST /api/reason` uses `problem` and optional `context`; `task` is rejected as an alias. `POST /api/review` uses `code` and optional `instructions`; `context` is rejected as an alias. The corresponding `local_ai_task` adapters translate `task` and `context` at the HTTP boundary.

## Debugging and operational status

Local debug endpoints expose bounded execution history to trusted loopback HTTP clients and the native desktop:

* `GET /api/debug-traces?kind=&state=&agent=&model=&limit=&offset=` lists trace summaries. `limit` is capped by `[telemetry].max_list_limit`.
* `GET /api/debug-traces/{trace_id}?since_seq=0&limit=100&max_bytes=8388608` returns session detail and one ordered event page. `since_seq` is exclusive; `next_seq` is the continuation cursor; `has_more` reports remaining events. `limit` is clamped to 1–1000. HTTP `max_bytes` is clamped to 1 KiB–8 MiB; the default and hard ceiling are 8 MiB. Each JSON response stays within the reported `max_bytes`. A page that cannot fit returns HTTP 413 with `error_code=trace_detail_oversize`, unchanged `next_seq`, `oversize_seq` and `required_bytes`. Forward cursors clamp to SQLite's signed integer range; past-end pages remain empty rather than resetting to retained history. Pruned prefixes appear in `gap_ranges`. The desktop retrieves trace detail through this bounded endpoint; clients can fetch large trace fields through bounded content pages and older/newer event history with `before_seq` and `since_seq`. Current-candidate tests and installed-runtime acceptance remain separate requirements; see [Testing](TESTING.md).
* `GET /api/debug-traces/{trace_id}/export?since_seq=0&limit=100&max_bytes=8388608` returns one bounded JSON event page with common credential values and local paths redacted. Local trace content remains subject to configured capture limits and retention; export redaction does not rewrite the stored trace. Use `next_seq` for later pages; each response is capped at 8 MiB.
* `POST /api/debug-traces/purge` requires `{"confirm":true}` over the trusted loopback service. It atomically removes all detailed trace sessions and events, including active records. This does not purge logs, telemetry or support archives.
* `GET /api/agent-state/events/stream?stream_id=&after_seq=` streams Agent OS events. The integrated ordered-state implementation uses numeric SSE sequence IDs with an explicit stream filter, a fixed replay high-water mark, bounded replay pages, and explicit queue-gap metadata. T18 composite/global reconnect cursors remain preserved in the checkpoint but are not integrated; use `stream_id` and `after_seq` for replay.

Trace detail may include the original API request, effective model prompt/payload, streamed model output, tool calls/results and final response. Page-by-page retrieval preserves full event payloads; events that do not fit the requested page budget are never silently dropped. It is stored separately from metadata-only telemetry in `server.state_dir/debug_traces.sqlite3`; retention is bounded by `[telemetry]` TTL, byte, session, event and text limits. Cleanup deletes only terminal traces in small batches and never deletes queued/running sessions.

Session output and thinking are live previews of the latest 8,192 Unicode characters, read from retained content chunks. `session.content_previews.output` and `.thinking` report `offset`, `shown_chars`, `total_chars`, `has_earlier` and `storage_truncated`. Offsets count characters. With `full=1`, a long output uses a preview wrapper with `preview_position: "tail"` and its `offset`; it does not inline unlimited output. Session metadata, previews and event cursors describe one read snapshot even while generation continues. Fetch complete retained output with `full=1&content_field=output&content_offset=0` and follow `content_page.next_offset`; fetch a complete thinking event with `content_field=event:N`. These content pages keep their existing bounds and retention disclosures. An incomplete chunk store reports `trace_content_incomplete` instead of substituting empty text.

The service defaults to `127.0.0.1:11435`. `/health` is a lightweight liveness endpoint. Runtime/status endpoints include `/api/status`, `/api/capabilities`, `/api/live/status`, metrics/telemetry, hardware status, models, leases and preprocessing.

`GET /api/models/resident` reports models confirmed in memory. A complete
observation sets `loaded_models_available` to true. A partial observation
sets `loaded_model_inventory_partial` to true and returns confirmed rows
from the runtimes that responded. An empty partial list means the responding
runtimes confirmed no loaded models. Rows can include the runtime type,
memory and context size. Runtime addresses and connection diagnostics stay
out of this response.

`GET /api/repair-priorities` returns a scored repair queue from current component health and rolling seven-day telemetry. Endpoint failure rates use at least 3–5 samples for P1 and at least 5 for P2; small samples remain low-confidence P3. Latency flags require at least ten observations (P3 at p95 ≥2.5 s, P2 ≥10 s, P1 ≥30 s); queue wait is scored separately. Recovered error groups are omitted; unresolved recurrence raises priority. `priority_score` orders items within a tier and `confidence` exposes sample strength. Quality checks use cohort evaluations only, require ten samples, and are not attributed to individual endpoints. Endpoint inventory is lifetime catalog data only; it never drives priority. `coverage.unobserved_routes` shows routes without telemetry in the seven-day window. Error groups are paged at 100; pass `coverage.next_error_offset` as `error_offset` to continue. `complete=false` means a source is missing, diagnostics are disabled, or error groups need another page. Detailed error groups/messages require `[telemetry].mode = "full"`; this endpoint cannot enable it. An empty queue means no issue was detected in available evidence, not proof that every component works. The route is classified `telemetry.read` in the registry; this is not a token or role authorization mechanism.

`POST /api/leases/claim_batch` returns HTTP 200 only when the full requested scope is leased. Active-scope conflicts and lease deadlocks return HTTP 409 with `success: false`, `status_code: 409`, and the conflicting scope details. Invalid claim requests return HTTP 400.

`GET /api/telemetry/report?error_limit=25&error_cursor=` starts a stable error-group snapshot; continue with returned `report.error_fingerprints_page.next_cursor`. Cursor pages order by fingerprint, type, component and operation; cursor carries an event-ID watermark and fixed cutoff, so later writes or rolling-window expiry do not move groups mid-walk. Normal telemetry retention cleanup can still remove expired rows. Offset paging is retired for this endpoint. Malformed cursors return HTTP 400.
Status cache responses report `snapshot_cached` and `status_age_ms`. A concurrent request during a cold snapshot build returns `success:false`, `degraded:true`, and `snapshot_warming:true`; retry after `retry_after_ms`. A request during refresh can receive a cached snapshot marked `snapshot_stale:true`. Loopback checks and action-specific result/audit paths still apply. Successful async-job submissions, idempotent replays, and coalesced submissions report `durability: "sqlite_committed"` only after the SQLite transaction commits. For a lost response, retry with the same caller-supplied `request_id` to recover the persisted job instead of creating a duplicate.

Operational mode is persisted in the configured state directory as `active`, `gaming`, `maintenance`, or `preprocessing`. `GET /api/mode` reports the current mode; loopback `POST /api/admin/mode` coordinates admission and transition work. `hubctl mode <mode>`, `hubctl pause`, and `hubctl resume` use the live API when healthy, without starting it; offline mode changes update shared state except that entering `preprocessing` requires a running Hub. The desktop and CLI show mode and transition status. Gaming permits classified cheap reads and async-job controls; maintenance and preprocessing reject ordinary agent work, while operator status and mode controls remain available. Preprocessing cancels queued jobs, requires tracked inference to drain before entry, rechecks completed registered projects incrementally, and exposes `preprocessing_ready` for the exact mode revision. If readiness is false after an interrupted transition, reselect the mode after resolving the failure. `[preprocessing.exclusive]` configures project, CPU and model concurrency; profile defaults are targets, not measured performance guarantees. Gaming unload requests are best-effort and do not prove physical VRAM release.

File-card synthesis defaults to a two-phase path: deterministic or stub cards are stored provisionally, then eligible cards are enriched from source with the configured preprocessing model. In preprocessing mode, `[preprocessing.exclusive].enrich_stub_cards = false` disables enrichment for that mode. The provisional card remains usable until a schema-valid replacement is stored; failures retain a bounded retry/error state. Exclusions, size limits, scheduler admission, idle grace and preemption still apply. A model label does not guarantee factual quality.

Existing registered projects reach enrichment through ordinary incremental inventory or auto-recheck. Pending provisional cards re-enter the normal `files` phase; no database refresh or bulk regeneration is required.

When inference or preprocessing is active, a gaming transition persists the mode and reports unload as deferred; running work is not force-terminated. The service does not queue an automatic unload retry after that work finishes, so an operator must repeat the mode change through `POST /api/admin/mode` once the Hub is quiescent. A timed-out in-process release returns at its deadline, but its daemon worker may continue holding model locks until reference destruction completes. These results do not prove physical GPU memory release.

## Repository retrieval and context

Repository endpoints cover profile/map/code-index/deterministic/search/context, code symbols/diagnostics/AST, import resolution, dependency/security/test/refactor/dead-code/callgraph analysis and git status. Code-intelligence queries use `/api/code-intelligence/query`; session management uses `/api/code-intelligence/control`.

Repository search accepts `lexical`, `rag`, and `hybrid` modes. An omitted mode
selects lexical search for explicit code symbols or API paths such as
`/api/embed`; a single such anchor is extracted from surrounding prose.
Lexical mode otherwise keeps the query text and offset pagination; exact counts require `exact_count: true` as described above. RAG returns
bounded semantic candidates and never claims an exact corpus count; its current
implementation combines embedding similarity with full-text candidates.
Hybrid fuses those RAG candidates with a separate bounded lexical candidate
set, deduplicates paths, and reports lexical counting metadata in
`lexical_total_matches`. Inspect `count_exact` before treating a total as exact. Natural-language semantic queries may receive bounded
query expansion (including Czech-to-English terms, installation/setup
synonyms, and code-index storage/eviction terms); exact lexical queries are never rewritten. Responses report source,
index coverage/freshness, degradation, and reranker state.
For compact symbol-like queries, RAG candidates are retained only when the
literal appears in the current source excerpt or path; hybrid keeps its
lexical candidates ahead of semantic neighbors.

`local_ai_repo(action="context")` and `POST /api/context/pack` accept `adaptive` and `fast` context modes. For non-trivial work, pass the actual `task_id` or a canonical `phase` to select guarded context. Explicit `guarded: true` additionally requires a nonempty `task_id` at the MCP boundary; HTTP can request a taskless guard directly. Task/phase fields select the guarded handler even with `mode="fast"`; use a plain fast request when the intended operation is bounded deterministic retrieval without task context. Omitted mode selects `adaptive`; unknown modes reject before retrieval. The HTTP handler also accepts `path_hints`, `directory_hints`, `exclude_paths` and `force_include_paths` lists in adaptive mode only. It resolves `project_config_digest` itself and rejects a caller-supplied digest. See [project configuration](PROJECT_CONFIGURATION.md) for the separate search-hint and context-path-control contracts.

Guarded request fields are `guarded`, `task_id`, `phase`, `focus`, `preload_profile`, `changed_paths`, `base`, `staged`, `since_hash`, `approval`, `override_reason`, and `token_budget`. Supported phases are `start`, `plan`, `discover`, `scope`, `edit`, `implementation`, `review`, `test`, `checkpoint`, `handoff`, `resume`, `acceptance`, `commit`, and `complete`; retired aliases reject. The same canonical phase contract drives MCP schema validation and GCI context injection. The response includes a bounded `adaptive_context_pack`/`context_pack`, `context_id`, `repo_revision`, `stale`, `evidence_ids`, `warnings`, `model_warnings`, and (when supplied) `delta_from`/`since_hash` metadata. A matching revision/hash may be reused as an unchanged delta pack; callers should keep the prior useful pack and avoid duplicate discovery.

Every guarded warning is a concise JSON object: `severity`, `code`, `message`, `evidence_ids`, `affected_paths`, `recommended_action`, and `requires_approval`. Context-compiler fallback warnings may be smaller and contain `code`, `message`, plus relevant path/error details. Use `info`, `warning`, `boundary`, and `high-risk` as severity levels. `boundary` and `high-risk` warnings are recoverable soft-stops: the task may enter `waiting` until approval. Ordinary warnings require an `override_reason`; decisions are persisted only when Agent OS is enabled.

Fallback behavior remains useful and explicit:

* Missing preload file: omit that input and emit `code: "preload_missing_file"` with deterministic context intact.
* Deterministic fallback within adaptive retrieval: set `degraded: true`, `context_source: "deterministic-fast"`, and `continuation.available: true` with `continuation.mode: "adaptive"`.
* Unavailable optional semantic/code-intelligence backend: keep deterministic/lexical evidence and report `semantic_used: false` when no semantic results are used; no synthetic warning code is added.
* Guarded local-model relevance failure: keep deterministic/indexed evidence and set `model_degraded: true` plus `model_degraded_reason` (`no_authoritative_evidence`, `model_error`, `model_unavailable`, `invalid_model_output`, or `relevance_error`); model text cannot override evidence.
* Guarded response degradation fields are `degraded`, `context_source`, `continuation`, `model_degraded`, `model_degraded_reason`, `warnings`, and `model_warnings`.
* Disabled Agent OS: return a stateless repository pack and emit `code: "agent_state_disabled"`; no memory, decision, task, or receipt is persisted.
* Unchanged delta: return `unchanged: true` or equivalent `delta_from` metadata and retain the previous useful pack.
* Context packs accept `adaptive` and `fast`; path controls require adaptive mode. Unknown and retired modes return a terminal validation error.

Repository memory is Git-owned and is published through `/api/repo/knowledge/manage`; the SQLite memory endpoint cannot promote or mutate that scope. Eligible non-repository promotion requires explicit approval. Relevant repository revision changes mark affected memory `stale`; stale/conflicting records remain available as diagnostics, not authoritative context, until revalidated. Evidence IDs and repository revision must be preserved through local-model composition and post-processing.

## Diagnostics, transport and delivery

Operational endpoints cover doctor, DB optimization, cache purge, log tail and service control. Bundles export as ZIP and import only as raw `application/zip` or `application/octet-stream`. `POST /api/diagnostics/export` streams one installation-wide ZIP64 archive encrypted with AES-256 and compressed with BZIP2 level 9. It includes Hub source, redacted effective configuration, Hub-owned state databases and operational logs across all registered projects. Model weights and unrelated project source are excluded. The response includes the fresh archive password in `X-Local-AI-Export-Password` and uses `Cache-Control: no-store`; the password is not persisted. Detailed request/response content remains subject to the existing opt-in capture setting. State databases, logs and captured traces may still contain private content. Archive and source limits are configurable under `[diagnostics_export]` (defaults: 8 GiB ZIP, 64 GiB input). Validation commands use the agent host's bounded native command tool and its authorization controls; no public command execution endpoint is exposed.

Laya candidate text is excluded by default. To opt in one root-scoped, verified train snapshot, send JSON `{"root":"<absolute repository root>","laya_candidate_export":{"snapshot_id":"<snapshot id>"}}` to `/api/diagnostics/export`. The Hub rechecks the snapshot and includes train rows only as `laya/candidates.train.jsonl`; `laya/report.json` records whether text was included. Use a separate archive and its password for each PC. To pool at least two archives, run `python -m local_ai_hub.laya_dataset_merge <pc1.zip> <pc2.zip> --output-dir <new-directory>` from an installed Hub environment; the command prompts for each archive password. It writes `laya.train.jsonl` and `manifest.json`, collapses exact duplicate rows, and rejects conflicting labels for identical inputs. The result is train-only and explicitly not eligible as held-out evaluation data. This prepares data only; it does not start training.

Candidates enter scoped snapshots only through callbacks attached to actual typed Laya runtime outcomes. Direct `capture` and batch capture operations remain rejected. Active Laya calls store actual outcomes; ordinary context requests no longer trigger background inference. Candidate listing is metadata-only; scoped `get` provides a bounded blind-review payload. Labels and export remain repository-scoped and evidence-verified.

`runtime_output_history` is a separate root-authorized read through `POST /api/agent-state/tasks` with `action="curate_dataset"`, the authorized `root`, and a `laya_operation` containing `action="runtime_output_history"` plus `candidate_id`. Optional `after_event_id` and `limit` (1–10) page persisted Laya outputs and completion outcomes with their deterministic baselines. The Hub rechecks repository scope, task/session identity, candidate hash, and cursor scope. The response returns `events`, `has_more`, and `next_event_id`. Candidate `get` stays blind; training export remains a separate, verified train-snapshot operation.

Every diagnostics archive also includes `laya/report.json`: schema and time window, metadata-only Laya decision aggregates, runtime status, candidate-text export status, and explicit missing-data counts. `manifest.json` lists the report. Missing evaluation or runtime provenance remains marked unavailable; it is not inferred.

JSON requests require a JSON content type and bounded `Content-Length`; malformed JSON returns 400 and oversized bodies 413. The Hub binds to loopback and requires no API credential; non-loopback bind settings reject at startup. Errors are JSON objects with `success:false` where applicable.

`POST /api/memory/put` accepts optional non-negative integer `expected_version`. Version `0` denotes a key with no prior writes; each write advances that key's generation, and deleting a stored memo advances its retained generation so delete-and-recreate cannot reset the version. Expiration hides a memo but does not advance its generation; a writer holding the last generation may recreate the key unless a later write or deletion has advanced it. A stale version returns `success:false`, `version_conflict:true`, and `current_version` without changing the memo. Omitting the field preserves last-writer-wins behavior. Memory `get` and `search` responses include the current version; a missing `get` also returns the retained generation.

The configured aggregate MCP response budget defaults to 8192 tokens, with per-tool overrides in [defaults.toml](../src/local_ai_hub/defaults.toml), including 2000 for status and 6000 for RAG. HTTP bodies do not inherit that MCP response budget. Explicit `max_response_tokens` values below 128 are rejected with a bounded terminal error; they are never silently increased.

Model-backed endpoints `/api/delegate`, `/api/reason`, `/api/review`, `/api/second-opinion`, `/api/compress`, `/api/route`, and `/api/delegate/batch` accept optional `delivery` (`sync`, `async`, `auto`) and `latency_budget_ms`. `sync` remains the default. `async` immediately returns the existing durable async-job response. `auto` defers only when fresh endpoint p95 history has at least ten observations and exceeds a positive budget; otherwise it remains synchronous and reports the decision in `delivery`. Generation responses may include rounded `latency.queue_wait_ms` and `latency.service_ms` metadata for tail-latency diagnosis. A body `request_id` is the job idempotency key; `X-LocalAI-Request-ID` is separate journal correlation. Retryable async queue rejection returns HTTP 429 and echoes `status_code` in the JSON body.

Each accepted async job persists a server-owned deadline and token/call reservations
through queue wait, task-context compilation, nested provider calls and safe
retries. Client-supplied budget state is not trusted. Token usage is reserved
from input estimates and requested output caps. Adaptive context retrieval cannot
be interrupted mid-call, so the worker enforces its completion-safe deadline
before and after retrieval; this boundary does not claim hard cancellation of an
active retrieval operation.

`POST /api/rag/index` defaults to `delivery=auto` with a 30-second latency budget. It returns a durable async-job response when fresh history is sparse or p95 exceeds that budget; set `delivery=sync` to request inline indexing. Poll or wait on the returned `job_id`.

`POST /api/review/diff` defaults to `delivery=auto` with a 20-second latency budget; explicit `delivery=sync` remains synchronous. Auto delivery submits a durable async job when telemetry history is sparse or p95 exceeds the budget. A positive `review.max_queue_age_ms` exceeded by the request's queue age takes precedence and returns a terminal 503 bypass. Fewer than five telemetry samples select async with reason `cold_start_review_diff`. Conversations reject `async` and `auto` and require `delivery="sync"`.

`POST /api/delegate` and `POST /api/reason` accept `conversation:true` only with `delivery:"sync"`; initial and continued task text must be nonblank. A successful first turn returns an opaque `conversation_id`. Send the next message to `POST /api/conversations/continue` with `conversation_id`, `task`, and optional `context`. Conversation IDs are opaque handles, not authorization credentials; access is within the same trusted local-owner boundary as other loopback routes. The initial model, route, system prompt, output limit, and temperature stay pinned. Only one turn can be active; a concurrent continuation returns retryable in-progress status.

Conversations allow 12 user turns by default and a prompt limit from `model_conversations.max_prompt_tokens`, falling back to `token_saving.max_local_input_tokens` or 56,000 tokens. Defaults are 900 seconds idle TTL, 1,800 seconds active TTL, and capacity 1,000. State and transcripts stay in process memory, are not recovered after restart, and are lost when the process exits. Profiles and durable async jobs are not supported for conversations.

## Task, memory and verification state

Agent Operating System endpoints project durable task, memory, incident, verification and context state. Repository-owned records live under `.local-ai-hub/agent-os/` and `.local-ai-hub/knowledge/`; local SQLite projections and operational state do not replace those files. See [architecture](ARCHITECTURE.md) and [verified execution](VERIFIED_EXECUTION.md).

* `GET /api/agent-state/events?stream_id=&after_seq=0&through_seq=&limit=100` returns ordered event pages. HTTP `limit` is clamped to 1–100 and each UTF-8 JSON response is capped at 1 MiB. Pass first page `last_seq` unchanged as inclusive `through_seq` on subsequent pages. `next_seq` is the last returned event; use it as exclusive `after_seq`. Oversize first events return HTTP 413 without cursor advancement.
* `GET /api/agent-state/tasks?task_id=&status=&limit=&offset=&include_stale=&query=&root=&include_counts=` lists or inspects tasks. Task listing requires an authorized `root`; SQL applies recorded project/worktree scope before paging, then the handler rechecks each row's canonical repository root. `next_offset` advances by candidate rows scanned before that final check, so reuse the returned cursor even when fewer tasks than `limit` are visible. Counts are returned by default; `include_counts=false` omits count fields and skips count queries. `query` case-insensitively matches task ID, owner, goal, acceptance criteria, and checkpoint phase/action/paths/blockers. Query scans inspect at most 10,000 candidates; responses may set `query_truncated: true` when more candidate tasks remain beyond that window.
* `POST /api/agent-state/tasks` creates and manages scoped tasks. `create` requires an authorized root and a `contract` with a non-empty `goal`, non-empty resulting acceptance criteria (explicit or inventory-compiled) and `slo_profile.verified_execution` version 1 mapping every criterion to an explicit evidence type. See [the complete typed example](VERIFIED_EXECUTION.md#create-a-task-with-typed-obligations) before creating a task. Lifecycle, checkpoint, resume, budget, execution and dataset actions have their own allowed fields; inspect [the task handler](../src/local_ai_hub/http_post_tasks.py). Initialized project storage, session ownership and current claim/revision fences apply to mutations where required. A transition to completed does not bypass the verification gate.
* Laya stays available for the Hub process lifetime. Request-scoped typed decisions use `POST /api/laya/decision` or `local_ai_coord(action="laya_decision")`; they lazily load a pinned checkpoint, derive repository identity and optional real task/session identity, validate evidence and record runtime outcomes. They do not require Agent OS. Ordinary context retrieval does not schedule Laya in the background. Missing checkpoint/provider or capacity failure leaves deterministic behavior unchanged. Candidate capture and `list`, `get`, label, review, split, export and delete operations remain under task-gated `curate_dataset`.
* Laya `laya_operation={"action":"model_review","candidate_id":"..."}` invokes the server-configured local reviewer and records its typed decision, confidence/abstention, category rubric, and server-bound model/runtime provenance. Caller-supplied decisions, confidence, and model identity are rejected. The reviewer supports each registered typed decision category using its server-generated option set and category rubric; `context_source` uses its relevance/freshness/coverage rubric. It fails closed when the configured local reasoning model or runtime identity is unavailable. `model_review_history` reads recorded reviews under the same repository scope; ordinary candidate `get` hides them. Model reviews never satisfy the verified operator label required for human-confirmed training export.
* `GET /api/agent-state/memory?record_id=&scope=&key=&query=&status=&limit=` searches or fetches memory records.
* `GET /api/agent-state/blackboard` and `POST /api/agent-state/blackboard` require an authorized `root`, `task_id`, and `board_id` equal to `task_id`. Board reads and writes are scoped to that checkout. POST supports `get`, `update`, `merge`, and `delete`.
* `POST /api/agent-state/memory` handles scoped records through `record`, `get`, `find`, `delete`, `promote` and `quarantine`. Repository memory mutations use `/api/repo/knowledge/manage`. GET and POST share the same scope and storage rules. Supply the project root for repository-bound reads and the named selector for the scope, such as `task_id`, `session_id`, or `branch`. A read searches one scope. A root by itself selects repository memory. A read without a root or a named selector defaults to global memory. The [handler](../src/local_ai_hub/http_post_memory.py) resolves the storage identity.
* `POST /api/agent-state/incidents` supports `record`, `find`, `inventory` and `decision`. Recording requires an authorized root with shared project storage and accepts bounded operation/message, evidence, affected-path and verified-fix fields; it does not accept an arbitrary incident object. Lookup is root-scoped; `decision` takes a typed fingerprint and state revision. See [the incident handler](../src/local_ai_hub/http_post_agent_state.py).
* `POST /api/agent-state/verification` supports actions: `receipt` (validates criterion proof with explicit `evidence_type`, actual evidence/command identifiers and the required task/root/revision binding), `completion` (evaluates all task acceptance criteria; optional `obligation_offset` and `obligation_limit` page the canonical obligation hierarchy, with a snapshot identity for safe continuation), `critic_review` (runs the scoped independent critic, verifies unchanged repository revision, records server-bound identity and criterion-mapped findings, and returns explicit unavailable/degraded status; on critic-required tasks a grounded finding mapped to a current criterion becomes a blocking problem until a fresh canonical receipt resolves it), and `history` (requires a task-scoped non-negative `offset` and `limit` from 1–12; returns newest-first receipt history, total count, and snapshot identity).
* `POST /api/agent-state/context` supports action `compile` (assembles bounded context window with active task, checkpoint, relevant memories, negative knowledge, and leases).
* `POST /api/agent-state/learning` supports actions: `create_candidate`, `advance`, `promote`, `observe` (SLO feedback), and `list`. Promotion requires an independently signed approval of the current approved candidate; see the workflow below.
* `POST /api/agent-state/cleanup` runs bounded retention cleanup of stale events and snapshots.
* Agent OS tasks and memory use `/api/agent-state/tasks` and `/api/agent-state/memory` with an explicit authorized repository root. Compact MCP readiness uses `local_ai_status(detail="brief")`.

Retry only an explicitly retryable response, honor `retry_after_seconds`, keep the same request ID for the logical replay, and do not run client-side polling loops. The hub itself coalesces active async jobs and uses per-backend cooldowns for optional code-intelligence runtimes.

Consult the [route registry](../src/local_ai_hub/http_route_registry.py), [server dispatch](../src/local_ai_hub/http_server.py), linked handler modules and [operation contracts](../src/local_ai_hub/operation_contracts.py) together. The compact MCP interface is the preferred agent integration; HTTP and MCP fields are not interchangeable aliases.


## Governed learning promotion

Learning administration remains an operator diagnostic surface, subject to the
existing `debug_traces.enabled` gate and ordinary write authorization. Agent
state must also be enabled. It is not required for normal repository work.

Create a candidate with `action="create_candidate"` and its `candidate` object.
New candidates must start with `status="candidate"` and an empty approver. Use
`action="advance"`, `candidate_id` and `status` to record each allowed stage:
`candidate` → `replay_passed` → `shadow_passed` → `canary_passed` → `approved`.
The MCP equivalents are `local_ai_task(action="candidate_create",
candidate_data={...})` and `local_ai_task(action="candidate_advance",
candidate="...", candidate_status="...")`. Recording a stage does not execute
an evaluation or certify its result. The operator must review the underlying
evidence. Stage skipping and advancing directly to `promoted` are rejected.

Configure the independent reviewer in `[agent_state.learning_reviewers]` using
a reviewer ID and a base64-encoded raw Ed25519 public key. An empty mapping
disables promotion. `[agent_state.problem_reviewers]` is a separate authority.
The private key remains outside Hub configuration and is never sent to the API.

Read the current approved snapshot from the `advance` response's `candidate`
field or the `list` result. MCP preserves the complete snapshot without dropping
empty fields or changing metrics. If it exceeds the response budget, MCP returns
`mutation_applied=true` and `result_omitted=true` instead of a partial candidate;
read the current snapshot with HTTP `action="list"` and do not repeat the
completed mutation. The
[`learning_promotion_signing_payload`](../src/local_ai_hub/learning_approval.py)
helper returns the exact UTF-8 bytes for the reviewer to sign. It binds the
domain `local-ai-hub.learning-promotion.v1`, promotion action, candidate ID,
baseline and candidate versions, hash of the complete approved snapshot,
reviewer ID, validity window in Unix seconds, and a hash of the canonical
absolute local database path. The path is `agent_state.sqlite` under the
installation's `server.state_dir`; learning candidates are installation state
and do not acquire a repository scope from this approval.

For example, after loading the reviewer's Ed25519 private key through the
operator's own key-management process:

```python
import base64
import json
import time

from local_ai_hub.agent_learning import ImprovementCandidate
from local_ai_hub.learning_approval import learning_promotion_signing_payload

now = int(time.time())
payload = learning_promotion_signing_payload(
    ImprovementCandidate.from_dict(approved_snapshot),
    store_path="/absolute/state/agent_state.sqlite",
    reviewer_id="operator",
    issued_at=now,
    expires_at=now + 300,
)
receipt = json.loads(payload)
receipt["signature"] = base64.b64encode(private_key.sign(payload)).decode("ascii")
```

Submit the receipt unchanged as `approval_receipt`. HTTP uses
`{"action":"promote","candidate_id":"...","approval_receipt":{...}}`;
MCP uses `local_ai_task(action="candidate_promote", candidate="...",
approval_receipt={...})`. The optional `approver` must match the authenticated
reviewer; an approver string alone cannot authorize promotion. The server
rechecks the current candidate, signature and expiry inside the same transaction
that writes the promotion event and projection. It retains the receipt in that
event. A stale concurrent update returns HTTP 409, an invalid approval returns
403, and an invalid lifecycle transition returns 400, without partially applying
the change.

After promotion, `observe` accepts typed finite nonnegative SLO measurements and
a Boolean success outcome. A threshold violation records a rollback atomically.
Concurrent observations and lifecycle updates must use the current candidate
snapshot; stale writes cannot replace a newer state.

## Existing task budget increases

`POST /api/agent-state/tasks` with `action="budget_increase"` uses ordinary
write authorization, including canonical loopback access without an API token.
No special owner/admin credential is required. Supply the existing `task_id`,
an authorized absolute `root`, a nonempty `reason`, and nested `budget` limits.
Every supplied maximum must strictly increase; omitted maxima and all consumed
counters remain unchanged. The broker verifies persisted task scope and records
the actual transport actor plus before/after values atomically with the update.
Caller-supplied owner or authorization overrides reject. Increasing a failed
task's limits preserves its status and owner; resume is a separate action.
