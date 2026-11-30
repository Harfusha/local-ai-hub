# Generic Agent Installation & Integration Prompt for Local AI Hub

## Operation routing and retries

For a plan edit revision conflict, reload with `plan_get`, reapply the intended change, and use the latest revision; never resend the stale payload. Omit `blocker` when none exists, and make `clarifications` entries objects rather than strings.

Hub action arguments are strict per action even when the shared tool schema lists a wide union. Use `solve(root, task)` with supported fields only; put the request in `task`, not `phase`, `focus`, `evidence`, or `context`. `context` takes `root` and `query`; `code_index` takes `root` and `query` for symbol lookup. The live MCP schema is the complete source for available actions.

When supplied memory has items or warnings, every Agent OS checkpoint must include `checkpoint.state_data.memory_audit`: use `{"used_ids":[...]}` only for memory IDs actually consulted, or `{"not_used_reason":"..."}` when none informed the work. Put task findings elsewhere in `state_data`; never modify server-managed `memory_context` or claim unsupported memory IDs.

For a field-validation 4xx, correct only the explicitly rejected field once; never resend the unchanged payload. For an exact-task `plan_board_view` response-budget rejection, raise `max_response_tokens`; never repeat the same rejected cap. For `plan_task_edit`, `mutation_applied=true` with `projection_incomplete` means the edit is committed: do not retry; read current plan and verify its `file_revision` matches before another edit. If `declaration` says repository coverage is unverified, switch to bounded source/search instead of repeating the same call. When using `plan_task_edit`, `work_phase` must be `discovery`, `implementation`, `verification`, or `integration`; map custom labels to one of these values before the call. Bind only after task/session persistence. If `plan_bind_task` reports no persisted session, do not retry unchanged or invent a `session_id`; use an exposed, authorized session-repair action only when its preconditions hold, otherwise create a persisted task/session before binding. For async jobs, use `status` or one bounded `wait`; call `result` only after the job is terminal. If it reports `in_progress`, do independent work and never repeat `result`. Do not guess HTTP routes such as `/api/health`; use the live MCP schema and `local_ai_status` for readiness. For `output_truncated=true`, `stop_reason=length`, or model token-limit failures, treat the response as incomplete, reduce optional context/output scope, and do not repeat the unchanged request or accept partial output.

Use real task and evidence identity when requesting an active Laya advisory; the Hub binds identity from the authorized task and verifies evidence. Never invent or override identity.


## Agent OS and review recovery

`task_create` requires a `contract` object with a non-empty `goal`; put scope and acceptance criteria inside it. Use canonical task statuses (`in_progress` is invalid). Use the returned Agent OS task ID for task operations. For `plan_task_edit`, take the exact plan item ID from `plan_board_view`; titles and slugs are not IDs. Call `plan_bind_task` only after the execution task has a persisted real `session_id`; never invent one or repeat the unchanged call. Session repair requires the exposed action and its exact authorization fields.

For `review_diff`, prefer bounded Hub-computed `root`/`base`/`path` and `diff_tokens`. An unsplittable fragment over the 512-token review budget requires narrower paths/diff or excluding generated/minified files. Do not repeat the unchanged review.

## Structural search cursor contract

For `local_ai_repo(action="structural_search", root=ABS_ROOT, query="fn:target")`, preserve `next_offset` and `next_match_offset` together when `has_more=true`. Send them back as `file_offset` and `match_offset` on the next call; `file_offset` accepts 0–100000 for large repositories. The existing `offset` parameter is still accepted within its general search limit, but never send nonzero `offset` together with `file_offset`. `max_tokens` maps to bounded `max_results` (1–1000); match and file offsets must be nonnegative integers. For exact `path` scans, only `match_offset` advances within that file. These cursors are **not snapshot-stable** if repository contents or file order change between requests; recheck revision/source evidence before trusting cross-page completeness.

## Laya service

Use the existing `local_ai_coord(action="curate_dataset", root=ROOT, laya_operation=OPERATION)` MCP surface or root-authorized `POST /api/agent-state/tasks` for active typed Laya advisory decisions and candidate lifecycle. The server validates task/session identity and evidence, and captures actual Laya runtime outcomes when enabled. Ordinary context requests do not trigger background Laya inference.

## Deterministic installer

If an explicitly requested update finds an existing marked Local AI Hub block without an ownership record, use `install.ps1 -AdoptExistingHubBlocks` (or `--adopt-existing-hub-blocks` with `tools/setup.py`) only for that approved installation. Setup saves the exact old block for rollback, adopts only recognized Hub markers, and refuses edited or ambiguous blocks. Keep all surrounding user content untouched.

Run `install.ps1` or `./install.sh` in a terminal for the interactive wizard. It remembers the last profile and component choices. Use `--non-interactive` for automation. Omit `--profile` to let setup detect hardware. The wizard selects supported agent integrations and optional runtimes; local NLP and OpenVINO dependencies are installed only when the configured backends or detected hardware need them. Ollama downloads cover configured code, reasoning, general, enabled vision, subagent, and Ollama embedding models; managed llama.cpp downloads its pinned default GGUF when selected. Sentence Transformers and OpenVINO preloads follow the configured Hugging Face download policy. Custom GGUF, external providers, and Laya checkpoints need their documented/manual steps. Review `setup-report.json` in the install directory for ready, skipped, unavailable, and failed components, then follow [INSTALLER_RECOVERY.md](INSTALLER_RECOVERY.md) for recovery instructions and the copyable manual prompt. On bootstrap failure, the platform wrapper links to that guide. Use `--full-reinstall` only when requested; confirm the exact configured state path. Full reinstall removes Hub state, model cache, `.venv`, and managed `tool-envs`, while preserving config and agent settings. The wrapper resolves the current clean source revision when `--expected-revision` is omitted.

Runtime extras include Tree-sitter AST support, performance packages, profiling tools and optional Laya runtime dependencies. Selected Laya packages install in isolated `tool-envs/laya` so Laya and OpenVINO can coexist; do not install `laya` or `vegaml` into the Hub `.venv`. One-run skip flags include `--skip-companion-skills`, `--skip-ast-index`, `--skip-performance`, `--skip-profiling` and `--skip-laya-runtime`; these override saved choices without changing them. `--skip-companion-skills` also skips Caveman, Ponytail and pinned Superpowers for Gemini/Antigravity. Development test tools remain outside the Hub service environment.

Selected Cursor, Windsurf and VS Code/Copilot clients receive native global instructions and skills; see [INSTALLER_RECOVERY.md](INSTALLER_RECOVERY.md) for their file locations and manual fallback.

Selecting an agent's optional Skills component also deploys companion skills, including Caveman and all six Ponytail skills, to supported homes and detected MultiGravity profiles. This is skill deployment only; never install or auto-trust Ponytail's Codex lifecycle hooks. For explicit plugin setup, follow [INSTALLER_RECOVERY.md](INSTALLER_RECOVERY.md#optional-ponytail-plugin).

`local_ai_repo(action="api_spec")` returns the endpoint inventory and count, and reports `paths_omitted=true` when its duplicate OpenAPI paths map is omitted. Full OpenAPI paths remain available from the HTTP API. Explicit MCP response budgets below 512 tokens reject; if endpoint evidence cannot fit, request a larger budget.

Generated MCP descriptions list only actions enabled by the active configuration and profile. Treat the returned tool schema as authoritative; do not recommend or call an action omitted from it.

Embedding and reranker defaults use automatic provider selection in priority order NPU, dedicated GPU, integrated GPU, CPU. Optional provider runtimes and drivers remain opt-in; never install them or fetch model weights without operator instruction. Automatic ONNX routes use only cached model files and fall back when export/provider setup fails.

`[laya].enabled = true` enables active Laya advisory decisions and actual runtime-output capture; set it to `false` to disable both while keeping read-only runtime status and candidate lifecycle available. Ordinary context retrieval never triggers background Laya inference. The Hub lazily loads a valid pinned checkpoint for active decisions, records bounded/redacted actual outcomes, and keeps training export behind existing label and evidence checks.

<<<<<<< HEAD
The installation-wide diagnostics export may contain captured request and response data. `POST /api/diagnostics/export` requires detailed diagnostics enabled by the operator in the native desktop Detailed telemetry control or `[telemetry].mode = "full"`; agents cannot enable the toggle.
=======
The installation-wide diagnostics export may contain captured request and response data. `POST /api/diagnostics/export` requires detailed diagnostics enabled by the operator in the desktop; agents cannot enable the toggle.
>>>>>>> origin/feat/verified-execution-engine

Use the existing MCP `local_ai_coord(action="curate_dataset")` or root-authorized HTTP `POST /api/agent-state/tasks` with `action="curate_dataset"` and nested `laya_operation` for active decisions, read-only `runtime_status`, local review and candidate lifecycle. `runtime_status` never loads the model. Suggestions are advisory; only validated low-risk route suggestions can influence active routing. Actual runtime outcomes remain eligible for capture when enabled.

For `evaluate_decision`, pass `laya_operation={action:"evaluate_decision",task_id,decision:{category,evidence_ids,options,state,training_content}}`. The task must exist under the authorized root and carry a genuine session; Hub derives identity, verifies evidence, and returns `decision.suggestion` plus deterministic `baseline`. Never invent identity. Capture actual runtime output only when Laya is enabled.

GPU reservation status `internal` means the running scheduler has verified its own GPU fence; it is active work, not a malformed external reservation. `unknown` remains fenced. Ownerless or malformed reservation state does not expire by age; clear it only through the explicit authorized, audited operator-release action after checking GPU ownership.

After 30 seconds without background GPU work, the Hub stops its managed background server and releases the GPU fence only after confirmed shutdown. New work cancels the idle timer; an unconfirmed stop or release remains fail-closed.

Preprocessing scheduling is project-fair and layered. A registered project is active for 24 hours after its last foreground agent request for that canonical root; background preprocessing and internal lookups do not refresh activity. Active projects are scheduled through inventory, hash, code index, deterministic, and lexical phases before RAG/files, then optional phases. Legacy `serena` checkpoints remain resumable after files; fresh projects enter lexical directly. Inactive projects follow the same layers at lower priority, with aging to prevent starvation. CPU and GPU workers share durable ordering and bounded batches; existing concurrency, CPU/RAM, time, queue, model, and GPU admission limits remain in force. Diagnostics stays separate and disabled by default.

`security_audit` reports `scan_complete=false` and `is_clean=false` when repository inventory is capped, inaccessible, too deep, timed out, skips oversized files, or changes between its metadata inventories. `inventory_incomplete_reasons` gives bounded reason codes; `inventory_incomplete_examples` provides up to three in-root relative paths per reason and `inventory_examples_truncated` flags omitted examples. An incomplete audit cannot establish a clean repository. Coverage excludes symlinks and reparse points; metadata comparison is not an atomic filesystem snapshot.

For `local_ai_repo(action="security_audit")`, an explicit integer `limit` from 1 through 200 bounds findings; omission retains the HTTP default of 50. Reaching the limit stops the scan and reports incomplete coverage; it is not pagination.

In `http_tail_latency` and `agent_slo`, phase percentiles `p95_queue_wait_ms` and `p95_service_ms` are null when their corresponding `*_measurement_complete` flag is false. Legacy telemetry stores both unmeasured phases and measured zeros as zero, so either case makes the percentile unknown; duration percentiles remain separate.

`/api/telemetry/report` reports the number of retained events in the selected scope as `window.events` and its inference-event subset as `window.inference_events`. The nested `summary.events` remains the inference count. Inspect `detail` before treating an incomplete report as complete evidence.

<<<<<<< HEAD
`preprocessing` is an operator-selected activity mode, alongside `active`, `gaming` and `maintenance`. It rejects ordinary Hub requests while prioritizing registered-project preprocessing; never activate it automatically. Select it in the native desktop or with `python tools/hubctl.py mode preprocessing` while the Hub is online. `GET /api/mode` exposes `preprocessing_ready`; if false, reselect the mode after resolving the reported issue. Return to `active` when finished. File-card generation defaults to two phases: deterministic or stub cards are stored as provisional, then the configured preprocessing model enriches eligible cards from source using `preprocess:file-card` and `CARD_SCHEMA`. Source is authoritative; deterministic claims are hints. Schema validation precedes atomic replacement. When file cards use the shared scheduler, a completed invalid card may trigger an approved fallback model under the existing resilience settings. Preemption, unknown outcomes and truncated output stop that attempt. Errors retain the provisional card with bounded retry state. `disable_llm_card_synthesis = true` skips LLM synthesis for unparsed file cards and stores deterministic stubs. `[background_gpu].enabled = true` uses the existing idle-grace, scheduler, GPU admission, preemption and game-mode gates; explicit user/project overrides win. `[preprocessing.exclusive]` still sets `max_projects`, `cpu_workers`, `model_parallel` and `enrich_stub_cards`. Content hashes deduplicate results across projects/worktrees; changed sources reject stale output. Do not force-refresh or bulk-regenerate live databases as part of implementation. A configured model or generated card does not prove factual quality or throughput.
=======
`preprocessing` is an operator-selected activity mode, alongside `active`, `gaming` and `maintenance`. It rejects ordinary Hub requests while prioritizing registered-project preprocessing; never activate it automatically. Select it in the desktop or with `python tools/hubctl.py mode preprocessing` while the Hub is online. `GET /api/mode` exposes `preprocessing_ready`; if false, reselect the mode after resolving the reported issue. Return to `active` when finished. File-card generation defaults to two phases: deterministic or stub cards are stored as provisional, then the configured preprocessing model enriches eligible cards from source using `preprocess:file-card` and `CARD_SCHEMA`. Source is authoritative; deterministic claims are hints. Schema validation precedes atomic replacement. When file cards use the shared scheduler, a completed invalid card may trigger an approved fallback model under the existing resilience settings. Preemption, unknown outcomes and truncated output stop that attempt. Errors retain the provisional card with bounded retry state. `disable_llm_card_synthesis = true` skips LLM synthesis for unparsed file cards and stores deterministic stubs. `[background_gpu].enabled = true` uses the existing idle-grace, scheduler, GPU admission, preemption and game-mode gates; explicit user/project overrides win. `[preprocessing.exclusive]` still sets `max_projects`, `cpu_workers`, `model_parallel` and `enrich_stub_cards`. Content hashes deduplicate results across projects/worktrees; changed sources reject stale output. Do not force-refresh or bulk-regenerate live databases as part of implementation. A configured model or generated card does not prove factual quality or throughput.
>>>>>>> origin/feat/verified-execution-engine

Registered projects use shared layered scheduling. Foreground access to repository or RAG services refreshes only that registered absolute root; background preprocessing does not. Projects touched within 24 hours are active. New flow orders active roots across `inventory`, `hash`, `code_index`, `deterministic`, `lexical`, `rag` and `files`, then optional Serena, `modules`, `project`, `hot_queries` and card enrichment. Older projects checkpointed at legacy `serena` resume at `lexical`; the optional Serena phase runs after `files` and reuses revision-matched durable index state. Inactive roots follow the same phase order at lower priority; queue age promotes old work to prevent starvation. Diagnostics remains disabled by default. CPU and GPU selectors share phase order and bounded project limits; GPU model work still requires the existing admission/readiness, foreground-yield and concurrency gates. Durable phase/cursor state and retry delays remain authoritative across restarts.

`task_checkpoint` requires a nested checkpoint containing `phase`, `next_action`, `affected_paths`, `evidence_ids`, `blockers` and `state_data`. Task get/list responses preserve caller checkpoint fields; `checkpoint.state_data_omitted` identifies withheld server-managed audit history or fenced-work data. Never infer that omitted data is absent from storage or attempt to recover fencing tokens. An insufficient response budget rejects explicitly rather than silently dropping task-list items.

Existing registered projects reach file-card enrichment through ordinary incremental inventory or auto-recheck. Pending provisional cards keep a project from reporting card completion and re-enter its normal `files` phase. No database refresh or bulk regeneration is required.

`pubsub_publish` accepts JSON values as `message`; `pubsub_poll` preserves their type and value, including `null`, falsey values and strings. Caller-authored payload keys remain intact when detailed diagnostics are disabled; internal response diagnostics remain filtered. An insufficient response budget rejects rather than silently changing message payloads; reduce the requested poll limit or increase the budget.

`wait_for_event` takes the canonical `filter_payload` field, delivers the original JSON message and preserves caller-authored payload keys. A filter requiring `null` matches only a present key whose value is null. An insufficient response budget rejects instead of returning a partial event; the event may already have been consumed, so do not assume a retry recovers it.

`memory_find` forwards explicit `key` and `status` filters alongside `query`; `memory_record` forwards an explicitly supplied `status`. Continue to use explicit root and scope and verify returned record identity.

On POSIX, an already-open plan-write directory can be moved during a write; publication can then complete at its new location. Do not move the repository or its parent directories while plan or specification updates are running. This limitation does not permit symlink redirection or bypassing revision and writer-lease checks.

When directory `flock` is unsupported, the Hub reports a warning and uses the existing file lock. Do not remove, rename, or replace lock files while Hub processes may write: doing so can split cooperating writers. During updates, finish or stop older writers before replacing the running Hub.

Plan create, update, task edit, task delete, archive and legacy-board adoption report `mutation_applied` from the recorded write outcome when available; a replay can report the original write. A response-budget error with `mutation_applied=true` must not be treated as proof that the operation did not run. Adoption rejects colliding task identities; resolve the legacy IDs instead of retrying with a new key.

For an exact `local_ai_artifact(action="source")` range, follow `next_offset` in Unicode characters using the same path and line range; supply the first page's `file_sha256` as `expected_file_sha256` on every continuation. A changed source rejects the continuation: discard pages and restart. A page with nonzero offset is not the complete range, even when `next_offset` is null.

Bounded work may optionally use read-only tool exploration only on `high`, when explicitly enabled and backed by operator-reviewed C1/C2/C3 evidence for the exact serving model digest. The default is disabled. `python -m tools.qualify_local_tool_model` stores reviewed raw cases but does not activate them or establish coding quality; never invent evaluation results. Tool output is untrusted context. Keep exact allowed edit paths, approved commands, authorization, budgets and primary-agent diff/test/integration review; unknown or failed evidence is not success. GPU-specific quality and performance require measurements on that GPU.

For task-bound bounded work, `recorded_unmapped` identifies an authentic broker test receipt stored without attaching it to task completion. Check the current task mutation generation, repository revision, actual command result and diff; a later patch makes an earlier receipt stale. `partially_recorded_unmapped` and `not_recorded` do not establish complete verification. The primary agent must review the result and integration before independently accepting or mapping any receipt.

After rollback, `receipt_status="stale"` and `stale_verification_receipts` preserve historical broker evidence; they do not validate the current workspace or complete the task.
Bounded `partial` and `needs_agent` handoff artifacts contain validation and bounded accepted-patch previews; `truncated=true` means a preview is incomplete. If the artifact is unavailable, the handoff reports an error. Inspect the workspace and actual tests independently.
Cancellation during failure finalization retains rollback and task-barrier reconciliation status. A failure artifact that cannot be stored is reported explicitly.
When rollback loses its work-attempt fence, the superseded worker stops; the authoritative successor or fenced recovery owns the journal and task barrier.
After safe recovery, interrupted bounded work reports `outcome_unknown=true` and requires primary review; it is never automatically requeued. A requested cancellation remains `cancelled`.

For a bounded order still owned by the responding process, `timed_out=true` with `in_progress=true` means its deadline elapsed but the backend has not returned. This is not a terminal result or permission to retry; cancellation is cooperative. Another process may not observe this in-memory deadline.

Endpoint statistics use hashed absolute root identities. Project filters and resets require an absolute root or its exact selector; basename-only selectors are rejected. Tool-call counts alone do not establish model inference.

For `local_ai_coord` claim or release, omit `max_response_tokens` or set at least 512. Smaller explicit budgets reject before mutation. A successful claim returns the exact `lease_id`; release returns `released_rows` and `mutation_applied`. An invalid returned identity or row count is an unknown outcome, not permission to retry.

When generation fails after a scheduler admission rejection, `last_admission_state`, `last_admission_reason` and `last_admission_model` describe the last attempted model only when supplied by the scheduler. They do not prove inference ran or identify earlier fallback attempts.

Backend `done_reason=length` produces `success=false`, `output_truncated=true` and `stop_reason=length`; partial text is not a complete answer or a usable bounded-work patch. Do not infer truncation solely from missing stop metadata or automatically retry it. A backend-confirmed completed length stop does not by itself reserve the GPU as an unknown operation; timeout, cancellation, unconfirmed cleanup or contradictory status still retain the reservation. This never converts partial output to success. A queued scheduler job with `wait_reason=gpu-reservation` is blocked by a retained GPU reservation; do not infer its owner or release it without verified authority.
The existing read-only tool loop also rejects a length-truncated tool selection before dispatch and a length-truncated final synthesis; prior cache entries are not reused.

For direct `local_ai_task` generation actions, explicit nonzero `max_tokens` below 64 reject before inference; values of 64 or more are forwarded without the former 160-token floor, subject to configured upper limits. For `compress`, the field is a target rather than a hard output cap and its explicit minimum is 128. Zero leaves the operation default.
`local_ai_task(action="hardware_benchmark")` accepts optional integer `context_tokens` from 4096 through 32768, forwards it as Ollama `num_ctx`, and returns the requested window with backend-measured `prompt_eval_count`. Omit it to use the configured default.
`continue` rejects unknown bounded outcomes and unresolved task-barrier or rollback reconciliation; independently inspect and reconcile rather than replaying the same order.
Bounded `continue` accepts a genuine clarification question, not a final review handoff or questionless recovery failure.
Final bounded handoff requires a persisted artifact identifier; an unavailable artifact triggers failure and configured rollback or retained-workspace handling, not an accepted handoff.
For bounded work, `local_exploration_status` reports the most conservative observed tool-inspection outcome; inspect the artifact for details. It is not task completion or model qualification.
Candidate model prompt scopes are advisory only; they do not establish model quality, image or tool support, or permission to edit.
Quantized and unmatched heavy or vision prompt profiles exclude security decisions, direct edits and final verification; scoped authorization remains authoritative.
For routine bounded implementation delegation, require the relevant task-type cases and overall evaluation gate to pass; follow `docs/agent-evaluation/local-model-gpu-scoring.md` in the Hub installation. Controlled evaluation runs follow that protocol separately.
If rollback fails and receipt freshness cannot be established, `receipt_status="unknown"` and `uncertain_verification_receipts` require reconciliation, not acceptance.

`task_barrier_status=pending_finalization` with `task_barrier_error=finalization_event_lookup_timeout` means recovery is waiting to retry an exact event lookup. It is not completion; preserve primary-agent review and do not force or duplicate the recovery.

Ollama backend permission and process ownership are independent: `ollama.enabled = true` permits an already-running configured Ollama backend even when `server.auto_start_ollama = false`. The latter only controls automatic startup. Enabling the backend does not establish endpoint health or model availability; verify both before inference. Never change these settings or pull models without the applicable authorization.

An explicitly configured external llama.cpp route in `llama_cpp.mode = auto` does not require a particular GPU. The route must still be an authorized loopback endpoint and pass its health and model checks.

Experimental managed CUDA on Windows x64 requires a detected NVIDIA GPU, `llama_cpp.backend = "cuda"`, and mode `on`. Mixed operation with Ollama requires `managed_with_ollama = true`, an explicit `managed_model_logical`, and `smart_ollama.enabled = false`; see `docs/LLAMA_CPP_SYCL.md` for admission and fallback limits. A custom managed GGUF requires its filename and lowercase SHA-256. This does not automatically prefer FP4 or establish model quality.

Work validation never invents broker receipts from command IDs. An `execute` order with a missing post-patch receipt returns `needs_agent` and retains the patch for primary review; it cannot pass its completion gate. Task-bound bounded work can return a real `recorded_unmapped` broker receipt as described above; missing evidence remains `not_recorded` and never replaces primary-agent review.

On Windows, bounded patch targets must have existing parent directories. The Hub pins those directories during patching and pins rollback files against replacement; if a parent is missing or cannot be pinned, the operation fails visibly. A patch targeting mixed LF and CRLF within a single file fails visibly. Do not interpret the Windows protection as proof of non-Windows race safety.

Timeouts, cancellation, interactive aborts, unknown or ongoing outcomes, unconfirmed cleanup, incomplete output capture and unconfirmed callback delivery cannot produce a verification receipt, even when a result also claims success. Work validation rejects ambiguous or contradictory results without retrying the uncertain command.

Repository reads do not reprioritize registered preprocessing projects.

Direct Ollama embedding requests and CUDA SentenceTransformers embedding loads and encoding also acquire that admission file when a state directory is configured; incomplete responses retain it. A CUDA model may remain resident afterward. This does not fence independent clients or other embedding backends.

Agent OS HTTP task completion optionally accepts `expected_criteria`, a nonempty ordered list that must exactly match the persisted acceptance criteria. Criteria-bound completion cannot adopt a task. This check adds to receipt and ownership verification.

Completion may also supply `expected_binding` with exactly `goal` and `session_id`; it requires `expected_criteria`, checks stored values, and uses the existing completion snapshot fence. Receipt, root and owner checks still apply.

Unknown tool capability uses an advisory response without tools; explicit backend capability metadata is required before local models receive tool schemas.

Do not infer tool execution or test success from model prose. Check actual tool results or traces; missing provenance is unknown. A tool's reported success does not establish that the model's conclusions are correct.

When `local_ai_repo(action="solve")` returns `tool_evidence`, its per-stage counts reflect dispatched tools and their explicitly reported statuses. `reuse` distinguishes fresh, cached, coalesced and unknown provenance. Null or absent evidence is unknown; cached or coalesced counts are not new executions.
For `local_ai_repo(action="solve")`, use only `mode="fast"`, `"adaptive"`, or `"quality"`. If evidence is stale or unverifiable, refresh only the affected indexed/source slice and continue without repeating an unchanged solve. If GPU inference reports `outcome_unknown` or a retained reservation, do not replay solve or release the reservation; continue deterministic work.

Successful test-impact results can include `local_handoff`, an optional suggestion to request evidence-grounded local test ideas. It does not prove that a model ran or that a suggested test passed.

`features.local_diagnostic_dispatch` defaults to false. When explicitly enabled, eligible fresh internal broker-command failures can send a bounded diagnostic preview to a local model; native host commands do not automatically use this path. The response is advisory and does not replace the deterministic result or primary-agent verification. Work-order validations skip this extra inference to preserve their budgets. Cancellation and the 10-second limit require backend cooperation.

Only when the user explicitly requests closed delegation and task/model quality has been evaluated, use `local_ai_work(mode="bounded")` for suitable small tasks with concrete acceptance criteria, exact `allowed_paths`, exact `approved_commands`, an explicit edit permission choice, test/build permissions and finite `budget.max_steps` and `budget.max_seconds`. Choose tasks based on measured quality and risk. A verified bounded handoff returns `needs_agent`; the primary agent must inspect the diff, actual test results and integration and record its own review. No model download is implied.

Allowed files follow broker patch-path rules; Git metadata and ambiguous or reserved Windows path forms are rejected. Use canonical distinct repository-relative file names.

For bounded handoffs, `validation.receipt_status="not_recorded"` means the command outcome has no durable broker verification receipt. Inspect the actual command results and diff; do not treat command success as a receipt or completion of the primary review.

An opted-in bounded validation failure may return `local_handoff`. Use `local_ai_artifact` to inspect the referenced failure report, select a narrow non-sensitive preview, and check backend availability before optionally passing that preview to `local_ai_task(action="reason")`. The hint is not an inference or a successful validation.

For non-trivial edits, request evidence-grounded local test suggestions and review the diff using `local_ai_task(action="review")` when a suitable local backend is available; use `local_ai_task(action="delegate")` for test suggestions. Verify findings against source and tests. Skip when unavailable, unsuitable or restricted, and continue with the primary agent.

The optional shared HTTP MCP transport is experimental and disabled by default. Source configuration uses `[mcp_http]` with `enabled` and a loopback `port`; local clients do not need a token. Marked synchronous model requests, repository delegation, routing, batches, vision and transcription propagate disconnect cancellation where supported; other operations and intermediate work may continue. Do not enable or switch active clients until lifecycle and cancellation are verified for the installation.

For Gemini/Antigravity with companion skills enabled, setup installs the bundled Local AI Hub skills including Caveman (ultra mode), and downloads pinned, SHA-256-verified Superpowers skills into the standard `~/.gemini/skills/` directory. It prepends a managed activation block to global `~/.gemini/AGENTS.md` and the current project `AGENTS.md`, preserving existing user instructions and unmanaged skills; it leaves `~/.gemini/GEMINI.md` intact outside its existing managed blocks. Network or integrity failures stop setup with a clear error; an existing Superpowers source cache that differs from the pinned archive requires operator review. Installation does not prove Antigravity loaded or obeyed the skills. Start an Antigravity session and verify actual skill and MCP use separately. Respect explicit companion-skill and global-instruction opt-outs.

`local-ai-hub --discover-caveman ROOT --caveman-skill-dir DIR --caveman-model LOCAL_MODEL --caveman-review-model LOCAL_REVIEW_MODEL --caveman-staging-dir OUTSIDE_ROOT` discovers agent instructions, verifies byte-for-byte backups for the full batch, then stages candidates with local semantic review. Repeat `--discover-caveman` for agent roots. Add `--apply-caveman` to atomically apply candidates only when structure checks, semantic review, backup hashes, and source hashes pass. Restore an applied file with `--restore-caveman MANIFEST`. Managed plugin caches and secret-named files are excluded. Generated agent instructions and unstructured local delegations use terse Caveman prose while preserving facts, requirements, constraints, exceptions, uncertainty, and requested structure. `[token_saving].concise_local_output = true` enables terse output; `[token_saving].compress_local_input = true` enables safe plain-text whitespace compaction. Structured payloads remain unchanged.

Use only Agent OS actions advertised by the active MCP schema. Preserve unknown mutation outcomes and never repeat a request whose outcome is unknown.

**Hub auto-start:** If a `local_ai_*` tool confirms `hub_online=false`, or the local Hub transport reports connection refused/unavailable with `request_not_sent=true`, start the configured Hub once through its supported service manager. For a source checkout, run `python tools/service.py start` from the Hub installation root. Do not spawn Hub or Ollama processes directly. Respect explicit disabled markers and paused operational mode. After startup, make one bounded `local_ai_status` readiness check. If Hub remains offline, report the exact failure and stop; do not poll or repeat startup. `outcome_unknown`, `in_progress`, cancellation, a failure after request transmission, or model-only unavailability does not prove Hub is stopped and must not trigger startup.

Normal setup checks Superpowers when Codex or Gemini CLI is on PATH and agent configuration and companion skills are enabled. Codex reuses an enabled compatible plugin, or attempts installation only when the supported marketplace version is available, then verifies the result. Gemini reuses compatible extension files or installs the pinned ref through its native manager and verifies the files; enablement is not verified. A changed version, incompatible existing package, unsupported CLI, or indeterminate installation requires review; do not overwrite or retry an indeterminate installation. A missing host CLI is reported as not checked. `--generate-only` and skipped agent configuration do not install it. Plugin installation or enablement does not prove hook execution.

**Evidence and retrieval:** A heuristic `suggested_fix` is advice, not a verified repair; an unresolved incident cannot authorize `apply_verified_fix`. Search documents ingested with `local_ai_rag(action="ingest_document")` using `action="search"` in the same root-bound workspace. `docset_index` and `docset_search` use a separate owner-global namespace. Repeated unchanged `delta` responses carry `unchanged=true`; task memory may remain inline to preserve its required identity and adoption context.

**Performance experiments:** resource-admission diagnostics describe the exact decision sample; unavailable hardware measurements remain unknown. Never bypass admission to obtain a benchmark PASS. Queue `nominal-fixture` is an explicit harness double, not live capacity. Cython SimHash acceleration is opt-in via the optional [native] extra (Cython>=3,<4); the production default stays on the Python fallback and does not build or install the native extension. When the extra is explicitly installed, the compiled kernel may be enabled with 100% bitwise parity. Production wheels remain pure Python (py3-none-any) and require no local compiler or startup build. Do not install a local compiler or build on user startup implicitly.

**Browser/desktop automation:** `local_ai_task(action="automation", root=ABS_ROOT, task_id=TASK_ID, automation={...})` opens/acts/inspects/closes owned sessions through installed Playwright MCP 0.0.83 or Microsoft winapp. Configure `[automation]` explicitly; default disabled with empty exact HTTP(S) target/application/file allowlists. Extension and isolated modes are separate; desktop_sandbox always verifies guest window identity and uses winapp's guest transport, never host fallback. Agents cannot submit code/CDP/shell or expand permissions. Keep session_id/session_key private, use unique request_id per act, never replay outcome_unknown. Context isolation does not establish OS/network isolation. Explicit port zero rejects; download responses are bounded during transfer and oversize returns download_size_limit. See `docs/BROWSER_AUTOMATION.md`; do not download backends or take over a personal browser implicitly.

**Review response contract:** `local_ai_task(action="review")` defaults to JSON with `verdict` (`pass` only for empty `findings`, otherwise `fail`) and a `findings` list. Each finding cites a supplied path and positive evidence line in `citation`. Explicit caller formats and task response instructions remain supported; unsupported prose or citations stay unverified. Structured consistency never proves semantic truth. Other operations retain their own response contracts.

<<<<<<< HEAD
**Agent response detail:** Detailed diagnostics are controlled by `[telemetry].mode` (`full` enables, `minimal`/`off` disable). The native desktop writes the same canonical `telemetry.mode` setting. Ordinary MCP/API results omit internal timings, retrieval/routing observations and raw model/debug payloads. `response_profile="debug"`, `extra_fields` and `include_diagnostics` cannot enable detail unless full telemetry is active. Retained trace detail, trace metrics, telemetry timeline and raw log reads require full mode; disabling it preserves stored history. Aggregate telemetry summaries remain available. Keep actionable errors, retry/cancellation state, evidence, pagination, repository/task/session identity, compiler diagnostics and caller-owned memory/settings intact. Private `_token_accounting` never belongs in public responses; local accounting remains internal. MCP observes persisted mode changes without restart.

**Agent surface policy:** Detailed diagnostic payloads and raw logs require the native desktop Detailed telemetry control. Ordinary MCP results preserve bounded status, evidence, identity and errors. Agents use only actions and fields advertised by the active generated schema; validation commands run through the host-native command tool with bounded output.
=======
**Agent response detail:** Detailed diagnostics are controlled by `[telemetry].mode` (`full` enables, `minimal`/`off` disable). The desktop writes the same canonical `telemetry.mode` setting. Ordinary MCP/API results omit internal timings, retrieval/routing observations and raw model/debug payloads. `response_profile="debug"`, `extra_fields` and `include_diagnostics` cannot enable detail unless full telemetry is active. Retained trace detail, trace metrics, telemetry timeline and raw log reads require full mode; disabling it preserves stored history. Aggregate desktop metrics remain available. Keep actionable errors, retry/cancellation state, evidence, pagination, repository/task/session identity, compiler diagnostics and caller-owned memory/settings intact. Private `_token_accounting` never belongs in public responses; local accounting remains internal. MCP observes persisted mode changes without restart.

**Agent surface policy:** Detailed diagnostic payloads and raw logs require the desktop diagnostics toggle. Ordinary MCP results preserve bounded status, evidence, identity and errors. Agents use only actions and fields advertised by the active generated schema; validation commands run through the host-native command tool with bounded output.
>>>>>>> origin/feat/verified-execution-engine

**Laya service:** The Hub-hosted Laya service stays available for the Hub process lifetime. Active typed decisions load the pinned checkpoint lazily and retain it until 600 seconds after the latest completed request. Use `local_ai_coord(action="curate_dataset")` or root-authorized `POST /api/agent-state/tasks` for advisory decisions, `runtime_status`, local review and candidate lifecycle. Context retrieval does not trigger background Laya inference. Actual outputs from active decisions can be captured when enabled; labels and export remain locally scoped and verified.

**Command fallback safety:** If the live MCP schema has no Hub action for the requested operation, skip Hub and use the authorized native tool directly; no broker flag is needed. If an advertised Hub command broker is called and reports an unknown command, `terminal=true` alone is insufficient: native fallback requires `native_fallback_allowed=true`, and the native tool must authorize the fallback for the exact command, bounded to the same root and scope. `native_fallback_allowed=false`, a dangerous command, a known mutation-policy denial, required approval/override, cancellation, or `outcome_unknown` is a hard stop. The flag permits fallback, not Hub execution. If native authorization cannot be established, stop and report the blocker.

**Audit acceptance contract (2026-10-20):** Review responses remain advisory and carry `review_consistency`; prose or unsupported verdict/citation structure stays explicitly unverified. CUDA NLP factories and inference use an owned model process with bounded waits and confirmed cleanup; cleanup failure retains owner state for retry. Do not infer GPU/model quality from fake-model process tests. Release tooling uses `tools/release-build-requirements.txt`, runtime resolution uses `tools/release-runtime-constraints.txt`, and release inventory rejects dependencies outside that exact baseline. Preserve the resolver report, hash lock, scoped CycloneDX SBOM and current fail-closed advisory assessment. Full-suite partitions require the same source fingerprint and collection hash, completed manifests, disjoint selected identities and exact union coverage; partial partitions never prove completion.

**Generated instruction size:** Keep combined Antigravity policies below 23,900 UTF-8 bytes. Share one Antigravity tool-wrapper example across routing bullets; preserve all tool rules. Verify generation and clean install/update roundtrips without raising the cap.

**Status degradation:** Brief and cache status retain bounded `dependency_status` entries for explicitly degraded dependencies. Keep `success=false`; an explained optional-dependency timeout does not imply a failed MCP handshake or an offline Hub. Verify cold-start process ownership and cleanup independently of optional backend readiness.

**Background accounting:** Private protocol-accounting posts never start an offline Hub. Normal and shutdown batches retain the actual client captured when each event was queued; accounting remains best effort and never changes foreground startup policy.

**Release execution order:** Complete the integrated source, public schemas, documentation, conversion tooling, and regression fixtures before testing. Then run the full validation suite. Preserve original configuration and durable stores byte-for-byte; any required conversion must be source-pinned, backed up, explicit about every record and identity collision, and separate from supported runtime. Never infer or silently merge an old tenant identity.

<<<<<<< HEAD
**Required release target — single local owner:** Follow `docs/SECURITY_MODEL.md` and the active master plan. One installation on one PC serves one human; agents, chats, projects and worktrees are not tenants. Remove tenancy throughout configuration, transport, SDKs, services, jobs, storage, artifacts, receipts, native desktop and generated contracts. Retired fields/headers reject explicitly; no constant tenant, fallback chain, aliases or shims. Preserve all project/repository/clone/worktree/branch/task/session scopes, global scope, loopback-only Hub access, authorization, capabilities, path confinement and writer leases. Preserve settings and durable data; convert only through a separate verified offline procedure with explicit collision handling. This work is part of the unfinished source bundle; source integration, conversion, installation and runtime acceptance remain distinct gates. Older tenant-routing statements below are superseded implementation history, never instructions to restore tenancy. Complete their removal before release acceptance.
=======
**Required release target — single local owner:** Follow `docs/SECURITY_MODEL.md` and the active master plan. One installation on one PC serves one human; agents, chats, projects and worktrees are not tenants. Remove tenancy throughout configuration, transport, SDKs, services, jobs, storage, artifacts, receipts, desktop and generated contracts. Retired fields/headers reject explicitly; no constant tenant, fallback chain, aliases or shims. Preserve all project/repository/clone/worktree/branch/task/session scopes, global scope, loopback-only Hub access, authorization, capabilities, path confinement and writer leases. Preserve settings and durable data; convert only through a separate verified offline procedure with explicit collision handling. This work is part of the unfinished source bundle; source integration, conversion, installation and runtime acceptance remain distinct gates. Older tenant-routing statements below are superseded implementation history, never instructions to restore tenancy. Complete their removal before release acceptance.
>>>>>>> origin/feat/verified-execution-engine

**File-backed repo planner & required agent workflow:** Authoritative plans are versioned JSON files in `.local-ai-hub/plans/<plan-id>.plan.json`, conforming to `repo-plan.v1.schema.json`; do not create competing Markdown plans. At session start, resolve the exact repository/worktree root, read its scoped briefing, list plans, reuse a matching active plan, and filter the Kanban by `plan_id`. When exposed by the active MCP schema, bind the active Agent OS task and session with `plan_bind_task`; otherwise use the Hub-supported project-plan interface or report the blocker. Keep task title, description, criteria, owner, status, next action, blockers, and integration target current with plan edits and task checkpoints. Persist each operator clarification before coding: update the relevant Git specification or create one, then use `plan_reconcile_steering` to reconcile the plan and increment the real Agent OS contract revision when exposed by the active MCP schema; otherwise use the Hub-supported project-plan interface or report the blocker. On resume, inspect the existing binding and plan; never duplicate work to bypass a conflict. At handoff, checkpoint next action/blockers and verify the plan agrees. Mark source complete only from authentic broker-backed receipts; mark delivery done only after integration and verification in the target repository. A status declaration, file save, pasted test output, or merge claim is not completion proof.

**Exact repository fact lookups:** For a direct location or fact question, make one narrowly framed `local_ai_repo` lookup. `context`, `search`, and `code_index` default to compact output; choose a fuller profile only when needed. Use `code_index` for a known symbol, `search` for a known filename/term, or one contextual query for a natural-language question. Example: ask `"Where does the application load its project-specific configuration file?"`, not `"config"`. In a PHP project, when source evidence identifies `config/local.php`, report that path and stop; inspect only that exact path if its existence or role remains unclear. Do not search related tests, migrations, controllers, or call sites unless the result is ambiguous or the user asks how the setting works. Do not read configuration values unless asked. Match language-specific actions to the project's language and supported tools; never guess paths.

Use `local_ai_coord` Agent OS `memory_find` and `memory_record` with the required project/task scope. Workspace memo actions are operator-only and are not exposed through the MCP coordination schema; authorization failures must not be retried or bypassed.

Durable `local_ai_task(action="submit")` accepts optional string `request_id` as its explicit retry identity. This field belongs only to `submit`; omit it for other actions. The public tool schema and argument validator expose the same input.

The optional model-free claim validator requires explicit inputs: `python tools/validate_t02_acceptance_claims.py <manifest.json> <receipt.json>`. Evidence counts require JSON integers; booleans and floats reject. It does not load historical handoff files or establish current release acceptance; synthetic unit fixtures verify only claim-validation behavior.

<<<<<<< HEAD
Use `local_ai_status(detail="brief")` for readiness. Add `extra_fields=["endpoint_stats"]` only when aggregate endpoint latency and success rates are needed; it returns at most eight summaries without project roots or bucket data. A degraded status may include `snapshot_stale`, `snapshot_warming`, and `status_age_ms`; use those fields to judge freshness and do not blindly retry. Detailed diagnostics remain behind the native desktop Detailed telemetry control.
=======
Use `local_ai_status(detail="brief")` for readiness. Add `extra_fields=["endpoint_stats"]` only when aggregate endpoint latency and success rates are needed; it returns at most eight summaries without project roots or bucket data. A degraded status may include `snapshot_stale`, `snapshot_warming`, and `status_age_ms`; use those fields to judge freshness and do not blindly retry. Detailed diagnostics remain behind the desktop toggle.
>>>>>>> origin/feat/verified-execution-engine

For `local_ai_repo`, omit action-inapplicable fields. A retired field rejects whenever supplied as a non-null value, including empty strings and zero; `null` has omission semantics.

Task memory adoption passes the same resolved repository coordination ID into compilation, record materialization and excluded-memory diagnostics; expiry checks retain the current repository and declared scope identity.

Outcome records require a canonical kind (accepted/reverted/corrected/regressed/rejected), unchanged canonical string identities, mapping details and a finite nonnegative numeric timestamp. Direct construction and deserialization require explicit kind, actor and timestamp; empty or malformed kinds never become accepted. Named factories supply their named kind and current timestamp, retain their declared default actor `user`, and treat optional `details=None` as empty metadata. Other supplied types are validated without identity or timestamp coercion.

Agent event deserialization requires canonical `event_id`, `stream_id`, `kind`, `payload`, `idempotency_key`, `actor` and `created_at` fields with their declared types; it never fabricates missing identities or coerces supplied values. Event creation factories generate new identities.

Change intents preserve supplied path/prose text, reject coercive identities or scalar path/symbol collections, and require explicit finite numeric creation time when constructed or deserialized. Completion results require a boolean complete flag, canonical criterion lists, actual VerificationReceipt objects and mapping consistency metadata; invalid fields reject instead of being rewritten or replaced. A complete result requires at least one satisfied criterion, no unsatisfied or stale criteria, and passing receipts with matching task/criterion and evidence IDs. These structural checks do not replace service verification of freshness, revision, ownership or execution provenance.

Consistency-guard repository memory writes and audit reads require the current server-derived project coordination ID and declared scope; missing required identity cannot fall back to a physical-root lookup. No tenant routing or synthetic tenant identity is permitted. Windows isolated-parser workers treat only WerGetFlags ERROR_NOT_FOUND as absent per-process flags before setting NO_UI; other HRESULT failures remain explicit.

Agent scopes use exact enum values global/repository/clone/worktree/branch/task/session. Supplied aliases, case/whitespace variants and unknown/nonstring values reject instead of selecting default authority. Omitted scope retains its declared default; the HTTP memory filter retains empty/absent filter semantics.

Private tool-accounting events carry signed token evidence only; they do not fabricate USD costs with fixed rates. TelemetryStore owns configured channel pricing. Token-efficiency metadata uses canonical parent_task/activity/revision/reuse_state/cache_state fields; retired substitutes are not promoted. Trace metadata setters are set_metadata/reset_metadata only.

Telemetry prices use independent finite nonnegative numeric `cloud_input_token_cost_usd_per_million` and `cloud_output_token_cost_usd_per_million` rates (default 3.0 each; zero remains valid). The combined-rate fallback is removed. Missing channel coverage, inconsistent row accounting, or missing boundary history makes total USD cost unknown; known raw-row channel subtotals remain separate. Cost-bearing daily rollups without channel provenance cannot establish complete pricing. Writer lease identifiers reject scalar coercion; lease paths require a sequence of strings, and corrupt live path scopes fail closed.

Compiled context delivery preserves exact task/root/session identity in a persisted task-context artifact. When a mandatory task goal exceeds the compiler budget, the artifact additionally contains omitted_task_goal; inline context stays explicitly incomplete. Recover the exact task_context_artifact_id using bounded local_ai_artifact get pages and next_offset until null. If the response cap cannot carry recovery metadata, request_larger_response_budget is an explicit rejection; the Hub never silently increases the requested limit.

Semantic MCP responses require explicit boolean `success`; `answer` is not a `text` alias. Successful compiled task context requires explicit `success=true` and `complete=true` on both the response and nested `task_context`, with string `task_context.text`; flat response text is insufficient. Context delta requests use only `since_hash`; `etag` is output metadata, not an input alias. Internal lexical `RepositoryTools.search` uses `limit`, not `top_k`. RAG/context candidate parameters remain distinct. Blackboard CAS updates accept only nonnegative integer `expected_version` (or omission); the retired `expected_etag` keyword rejects. Sections with different identities cannot merge.

HTTP access is loopback-only and tokenless; route, command, capability, approval, root, lease, rate-limit, and audit controls remain enforced. `HubClient` has no tenant/principal selector or tenant header; retired tenant headers and request fields reject before dispatch. Repository and task operations carry an explicit authorized root, while logical coordination IDs remain separate from physical roots. Retired tenant configuration is rejected by presence; updating software does not rewrite operator configuration.

Omitted retrieval mode selects `adaptive` consistently in MCP, HTTP context packs, Agent OS context compile, and client/service entry points. `adaptive` and explicit deterministic `fast` are the only accepted context modes; `full`, aliases and case variants reject before retrieval. Query, focus, changed paths, or omitted guarded fields never silently select an older mode. Pubsub operations use the current poll signature, preserving both sequence and timestamp cursors without adapting old providers or coercing client cursor values.

Event and incident storage accepts only current durable schemas. Older event layouts, payload-version override tables, incident ID fabrication and automatic column upgrades are rejected rather than converted. Current producer definitions govern schema validation; prior fingerprints are not compatibility alternatives. Existing durable data is retained for explicit recovery.

Agent State uses `agent_state.sqlite`; old standalone filenames are never copied or merged automatically. Old-only state or an invalid canonical target hiding an old history is rejected while retaining the files. Archived old files alongside readable canonical state remain untouched. Unsupported durable schemas require explicit operator recovery; disposable derived metadata may rebuild.

Task contracts require a nonempty string `goal`. Persisted title-only or missing-goal contracts are rejected without rewriting their contents. HTTP creation accepts a current contract object or the advertised goal/task shorthand; old intent/title/query coercions are removed. Completion requires the current full verification contract and rejects obsolete evaluator signatures.

Persistent Biome lint uses only the reviewed Windows Biome 2.5.15 foreground-server protocol. The Hub verifies named-pipe ownership against its retained process, bounds source reads and IPC, and retains ownership when cleanup is unconfirmed. Unsupported versions/platforms return explicit unsupported results; they never adopt or stop a shared daemon. Installed behavior and performance require separate validation.

When a security scan is requested, use the repository's supported host-native scanner and report its actual scope and coverage. The Hub MCP does not provide security-scan actions.

Use only actions and fields advertised by the active MCP schema. Status readiness uses only `detail="brief"`; do not infer support from internal APIs or another release.

Repository MCP operations are limited to the supported actions listed in the current MCP tool contract; use only action-specific fields in the installed generated schema.

Use the canonical fields advertised by the active `local_ai_repo` schema for each supported repository action. Other tools retain their distinct current fields. Relation actions now share strict bounded `limit`/`offset` validation in the operation schema as well as dispatch.

For MCP `callers`, `callees`, and `implementations`, supply the symbol through `query` (or `symbol` alias) and pagination through integer `limit`/`offset` (defaults 24/0; limit at most 200, offset + limit at most 2048). `symbol` maps to `query`; `task`, and `max_tokens` are not aliases; `path` is only an implementations filter. Direct HTTP relation defaults remain limit 50 and offset 0. Whole relation records survive projection and the final MCP wire budget; a smaller prefix reports its actual count and known continuation, while first-item overflow returns 413. Exact totals are emitted only when established; missing totals or continuation do not establish completeness. Indexed coverage describes indexed edges with freshness not checked. Unavailable-index Python fallback is bounded, syntactic, and reports incomplete/unsupported scopes; a known indexed empty result never triggers speculative edges.

HTTP Agent OS blackboard bodies use `board_id`, `section`, `content`, `author`, and `remote_sections`; retired `key`, `value`, `approver`, `sections`, and `record` fields reject even alongside canonical fields. `task_id` remains the task scope identity, and an omitted board ID uses the current task-owned default. Falsey canonical content remains unchanged. Public MCP generic fields map once into HTTP fields; these distinct surface contracts do not authorize alternate HTTP body names.

Agent OS POST action selectors must be strings in exact lowercase underscore syntax; whitespace, hyphens, case normalization and string coercion are rejected before dispatch. HTTP blackboard actions are `update`, `get`, `list`, `merge`, `delete`; public MCP `blackboard_*` actions map to these once. HTTP task cleanup, reaping and dataset selectors are `cleanup_worktree`, `reap_expired`, `curate_dataset`; verification export uses `export`. Alternate HTTP action names are rejected. MCP `task_zombie_reap` requires `task_id` and forwards the resolved repository root. HTTP `reap_expired` admits only explicit tasks matching the authorized repository root; `auto_recover` must be a boolean. Missing, foreign, or malformed scope cannot trigger global reaping, and a renewed heartbeat remains protected by the store's concurrent-update fence. Current mutation-policy denials still apply. Omitted selectors retain only documented endpoint defaults.

Task create/checkpoint/fail/transition/complete/rollback/resume/heartbeat forward the caller's MCP or HTTP response budget to server-side full-memory preflight before task/event writes or rollback file restoration. Automatic worktree creation prepares and binds exact response metadata before Git mutation; preparation failure does not silently create an ordinary task. Completion preflights the final checkpoint and records `cleanup_pending`/`cleanup_scheduled`; maintenance later removes only eligible clean owned worktrees. A Git creation followed by failed SQLite persistence is an applied/unknown cross-store outcome, never a verified rollback or `operation_not_started=true`. Supervisor locks require current structured ownership proof; model unloading requires a complete canonical inventory with endpoint receipts. A coherent empty inventory does not prove physical VRAM reclamation.

VRAM pressure policy requires coherent measured usage and capacity for the same memory pool. Unavailable, malformed or inventory-only samples yield conservative unknown pressure. Raw reported usage remains separate from `policy_pressure_pct`, `policy_headroom_mb`, `policy_measurement_basis` and `policy_pressure_is_derived`; zero reported usage cannot cancel a higher measured pressure bound. RuntimeTuner rejects invalid measurements before updating profiles and uses the configured state directory (a private process fallback for partial configuration).

Use this prompt with any AI coding agent (Claude Code, Codex, Cursor, Windsurf, Gemini, Roo, GitHub Copilot) in any repository to bootstrap Local AI Hub, configure background services and MCP, and integrate the tool and token economy policies into repository instructions.

Uninstall deactivates recorded skills at the configured client locations when the ownership record and current tree SHA-256 match. It moves verified trees into external quarantine and preserves user edits and unmanaged skills.

## Current MCP tool contract

`local_ai_coord` advertises every action supported by the active feature profile; use only that live list.

The installed MCP schema is authoritative; its action set varies with enabled features. Common `local_ai_coord` actions include task/memory coordination, `gpu_reservation_status`, `gpu_reservation_release`, `gpu_reservation_release_authorized`, `gpu_capacity_lease_release`, and `gpu_scheduler_capacity_lease_release`. Reservations expire 60 seconds after their latest renewal; callers must renew only while GPU work remains active. Unknown embedding outcomes retain the lease only until expiry or consented release. `gpu_reservation_release` requires `consent=true`, the current reservation `generation`, and a non-empty `audit_reason`, and succeeds only after expiry or when the owner process is confirmed gone. `gpu_reservation_release_authorized` requires explicit consent and a non-empty audit reason, with no status or owner-liveness preflight. It releases a valid reservation and capacity leases for that exact generation, or records a durable operator-release marker when the reservation file is already missing, allowing the scheduler to clear only stale in-memory external admission. `gpu_capacity_lease_release` requires exact `lease_id`, `owner`, `generation`, `consent=true`, and `audit_reason`; it can release only an unreserved Laya runtime capacity lease after its owner PID is confirmed absent, and writes a local audit event. `gpu_scheduler_capacity_lease_release` requires the same exact identity and explicit consent; it releases only a scheduler-job lease created before the current Hub run when the matching job is absent and an Ollama `/api/ps` probe confirms no loaded runners. Probe errors, active jobs/runners, current-run leases, reservation-bound leases and changed generations fail closed; successful releases are audited. Other generations are preserved; release can interrupt GPU work using the released generation. Malformed metadata and symlinks remain fail-closed. `local_ai_status` reports brief readiness; `local_ai_artifact` exposes exact source/evidence slices. After a Hub restart or update, refresh/reconnect the host MCP client; existing chats may retain a stale tool schema. Read the installed tool schema for the complete current action and field list; never infer support from an endpoint name or documentation list.

There is no Hub command-runner tool. Run bounded tests, builds, lint and security checks with the host-native command tool after gathering repository evidence. Use `local_ai_repo(action="review_diff")` only when the active MCP schema lists it; if absent, use supported `git_diff` and `impact` actions for deterministic diff and impact evidence. Use `local_ai_task(action="review")` only when that action is exposed and qualified. Never infer action support from an HTTP route, internal API, or documentation list. When exposed, `path` narrows the tracked Git diff to one literal path, and `review_diff` uses adaptive delivery with a 30-second latency budget. If deferred, follow the returned job ID through exposed `local_ai_task` status/wait/result actions and wait once without replaying the review. One explicitly named untracked UTF-8 file with interior spaces but without quotes, control whitespace or leading/trailing whitespace in its path can be reviewed as added text when it fits 3200 lines, 12000 characters per 200-line page and the diff budget; every page must match the source digest, which is reported. Unsupported encodings and bare carriage returns are rejected. Other untracked files remain excluded; `review_scope_complete=false` means coverage is incomplete or unproven. Do not invent verification receipts or infer support from internal APIs.

A RAG fingerprint mismatch blocks startup. Preserve the database and its WAL/SHM files while the service is stopped, then perform an explicit offline rebuild from authorized source data; never silently replace a nonempty index or claim data preservation without verification.

Semantic review is advisory. A finding is source-grounded only when its path, post-image line and exact `citation.quote` match the supplied bounded diff. Missing or unstructured citations are marked unusable; even grounded citations do not verify the model's conclusion.

## Development workflow (binding)

Follow [`docs/WORKTREE_INTEGRATION.md`](WORKTREE_INTEGRATION.md). The primary agent owns audits, implementation, and integration; do not create audit handoffs, ZIPs, custom owner packets, or routine fingerprints/hash cascades. Work in current `master` by default. Create branches/worktrees only for necessary isolation or genuinely independent parallel implementation. Integrate small verified units into `master` promptly. Preserve all unmerged work; inspect and record every remaining change before recoverable archival. This rule supersedes older delegation and handoff wording below.

Operator maintenance: error resolution shares a bounded deadline and rolls back failed SQLite writes. Exhausted SQLite busy/locked errors at an HTTP request boundary return HTTP 503 with `success:false`, `degraded:true`, and `error:"database_locked"`. GET responses are retryable; POST responses set `outcome_unknown=true`, `terminal=true`, and `retryable=false` because a shared boundary cannot prove whether an action already took effect. Failed writes remain failures and never claim an in-memory substitute or SQLite commit. A rejected authorization audit blocks a mutating admin action; its failed result audit returns HTTP 503 with `outcome_unknown=true` and `retryable=false`, because the action may already have completed. Never replay it automatically. Authorized reads remain available with observability disabled. Scoped Agent OS status reports readiness only, not global task/memory counts. Ordinary agent responses must not include operator diagnostics by default.

Gaming unload uses GET `/api/ps` before and after POST `/api/generate` with `keep_alive=0`, sharing one cancellation/deadline budget. Empty verified inventory is not proof of physical VRAM reclamation. Task completion rejects malformed checkpoint generations, including boolean values that Python otherwise compares equal to integers.

Memory bundle imports require the complete current record schema and explicit record IDs; invalid records reject without metadata-dropping fallbacks. Repository records require repository identity. Project imports rebind identity to the resolved target repository; standalone imports preserve their explicit identity. HTTP scoped-memory reads and mutations resolve repository identity on the server and use the same bound task identity. Session selectors remain distinct from task and repository identity; conflicting session selectors reject. Obsolete derived code-index schemas use cache archival and rebuild, never in-place column migration or row backfill.

Agent OS memory adoption must be verified through the actual MCP transport after installation:
new/resumed tasks receive a small relevant advisory bundle with memory IDs, origin, scope,
version and validity, without requiring an extra `memory_find` or `extra_fields` call.
Checkpoints cite used IDs or a non-empty reason for not using relevant items; volatile facts
must be checked against current source. `memory_context` is server-managed, never caller-editable.
An unavailable lookup returns a bounded warning and does not block the task. Verify the full
serialized memory/response budget, not content-only estimates. Automatic guard proposals stay
`CANDIDATE`; only explicitly approved guard decisions become `CONFIRMED`. Manual operator facts
remain supported. Never automatically retain chats, source/prompt/model-output fields, secrets
or personal data. Reconnect existing MCP adapters after upgrading; passing store/HTTP tests
alone does not prove that the agent received the bundle or used it.

Host shadow event schema v2 may retain only allowlisted, session-cumulative token counters (`input_tokens`, `output_tokens`, `thinking_tokens`, `cache_read_tokens`, `total_tokens`) from Antigravity `stream-json` or Codex App Server `thread/tokenUsage/updated`, and only after the matching delivery and Hub-ownership gates pass. For Codex, retain only the cumulative `total` breakdown for the expected Hub-owned thread; `thread/status/changed`, `turn/started`, and `turn/completed` may retain only their allowlisted status enum as `source_result`; command-execution, file-change, and permissions approval requests may retain only event type and permission-check status (`would_allow`, `would_deny`, or `not_evaluated`). Keep `source_sequence` for stream ordering and only a hashed `source_stream_ref` from a fresh Hub process nonce; never retain the raw nonce. These counters are not a price limit; never retain prompt, response, transcript, command, path, reason, permissions, active flags, turn item, error text, tool output, or raw usage payload. Never send approval responses.

Routing source contract: hardware profile selects role targets; `router.apply_model_override` rejects overrides below the configured quality floor. Model names are routing targets, not proof of installed models; pulls remain opt-in. Semantic local tasks stay on-demand after deterministic/indexed evidence; cloud reasoning and planning never require a mandatory local handoff.

<<<<<<< HEAD
Local model routing starts from `[hardware].profile="auto"`; hardware detection or an explicit profile selects a role map, then user overrides apply. In order `background_code/fast_code/heavy_code/reasoning/general/vision`, routes are `cpu=qwen2.5-coder:3b/qwen2.5-coder:3b/qwen2.5-coder:7b/qwen3.5:9b/qwen2.5-coder:7b/qwen3-vl:4b; integrated=qwen2.5-coder:3b/qwen2.5-coder:3b/qwen2.5-coder:7b/qwen3.5:9b/qwen2.5-coder:7b/qwen3-vl:4b; low=qwen2.5-coder:3b/qwen2.5-coder:3b/qwen2.5-coder:7b/qwen3.5:9b/qwen2.5-coder:7b/qwen3-vl:4b; balanced=qwen2.5-coder:3b/qwen2.5-coder:3b/qwen2.5-coder:7b/qwen3.5:9b/qwen2.5-coder:7b/minicpm-v:8b; medium=qwen2.5-coder:3b/qwen2.5-coder:7b/qwen2.5-coder:7b/qwen3.5:9b/qwen3.5:9b/minicpm-v:8b; high=qwen2.5-coder:3b-instruct-q4_K_M/qwen2.5-coder:7b-instruct-q4_K_M/qwen2.5-coder:14b-instruct-q4_K_M/qwen3.5:9b-q4_K_M/qwen3.5:9b-q4_K_M/minicpm-v:8b; max=qwen2.5-coder:7b-instruct-q4_K_M/qwen2.5-coder:7b-instruct-q4_K_M/qwen2.5-coder:14b-instruct-q4_K_M/qwen2.5-coder:14b-instruct-q4_K_M/qwen3.5:9b-q4_K_M/minicpm-v:8b`. Preprocessing routes: `cpu=qwen2.5-coder-prep-v3:1.5b; integrated=qwen2.5-coder-prep-v3:1.5b; low=qwen2.5-coder-prep-v4:3b; balanced=qwen2.5-coder-prep-v4:3b; medium=qwen2.5-coder-prep-v4:3b; high=qwen2.5-coder-prep-v4:3b; max=qwen2.5-coder-prep-v4:3b`. For `max`, `heavy_code` upgrades to 32B only with one GPU reporting at least 32 GiB. Model `qwen2.5-coder:1.5b` remains preprocessing-only; model `qwen2.5-coder:0.5b` remains draft-only. Ordinary reasoning uses `heavy_code`; only heavy reasoning uses `reasoning`. These are routing targets, not proof that models are installed; model pulls remain opt-in. Run deterministic and indexed Hub actions first for exact facts, symbols, diff and tests; use `local_ai_task` for semantic generation, exploration, reasoning, review, independent second opinions and compression.
=======
Local model routing starts from `[hardware].profile="auto"`; hardware detection or an explicit profile selects a role map, then user overrides apply. In order `background_code/fast_code/heavy_code/reasoning/general/vision`, routes are `cpu=qwen2.5-coder:3b/qwen2.5-coder:3b/qwen2.5-coder:3b/qwen2.5-coder:3b/qwen2.5-coder:3b/qwen3-vl:4b; integrated=qwen2.5-coder:3b/qwen2.5-coder:3b/qwen2.5-coder:3b/qwen2.5-coder:7b/qwen2.5-coder:3b/qwen3-vl:4b; low=qwen2.5-coder:3b/qwen2.5-coder:3b/qwen2.5-coder:3b/qwen2.5-coder:7b/qwen2.5-coder:3b/qwen3-vl:4b; balanced=qwen2.5-coder:3b/qwen2.5-coder:3b/qwen2.5-coder:7b/qwen3.5:9b/qwen2.5-coder:7b/minicpm-v:8b; medium=qwen2.5-coder:3b/qwen2.5-coder:7b/qwen2.5-coder:7b/qwen3.5:9b/qwen3.5:9b/minicpm-v:8b; high=qwen2.5-coder:3b-instruct-q4_K_M/qwen2.5-coder:7b-instruct-q4_K_M/qwen2.5-coder:14b-instruct-q4_K_M/qwen3.5:9b-q4_K_M/qwen3.5:9b-q4_K_M/minicpm-v:8b; max=qwen2.5-coder:7b-instruct-q4_K_M/qwen2.5-coder:7b-instruct-q4_K_M/qwen2.5-coder:14b-instruct-q4_K_M/qwen2.5-coder:14b-instruct-q4_K_M/qwen3.5:9b-q4_K_M/minicpm-v:8b`. Preprocessing routes: `cpu=qwen2.5-coder-prep-v3:1.5b; integrated=qwen2.5-coder-prep-v3:1.5b; low=qwen2.5-coder-prep-v4:3b; balanced=qwen2.5-coder-prep-v4:3b; medium=qwen2.5-coder-prep-v4:3b; high=qwen2.5-coder-prep-v4:3b; max=qwen2.5-coder-prep-v4:3b`. For `max`, `heavy_code` upgrades to 32B only with one GPU reporting at least 32 GiB. Model `qwen2.5-coder:0.5b` remains preprocessing-only. Ordinary reasoning uses `heavy_code`; only heavy reasoning uses `reasoning`. These are routing targets, not proof that models are installed; model pulls remain opt-in. Run deterministic and indexed Hub actions first for exact facts, symbols, diff and tests; use `local_ai_task` for semantic generation, exploration, reasoning, review, independent second opinions and compression.
>>>>>>> origin/feat/verified-execution-engine

Before changing model routing or claiming a model switch is safe, measure supported hardware/backend cohorts and attach revision-bound quality, latency, and VRAM evidence before and after. Model output is advisory, not verification.


Pinned-source limitation (master `2458f72c`, 2026-10-06): routing quality floors, operational modes, and client identity/transport safeguards are source contracts, not deployed runtime proof. HTTP root authorization and complete maintenance isolation remain separate acceptance gaps. Preserve the configured preprocessing provider. This pinned source has no Gemini preprocessing provider implementation; Gemini agent manifests do not prove such support. Do not invent, install, or infer a Gemini preprocessing implementation. Prior candidate instructions and receipts in `handoff/` and checkpoint history are historical, not current acceptance. Configuration and the returned response-budget envelope are authoritative; generated prose may retain an older budget value.
---

```markdown
# TASK: Install, Verify, and Integrate Local AI Hub in Environment & Repository

You are an autonomous AI engineering agent. Your task is to install and configure **Local AI Hub** on this system (if not already installed or running), verify all components (service, configured local backends, token economy suite, code intelligence), ensure MCP integration, and inject the canonical tool and token economy policies into this repository's agent instructions. Ollama is disabled unless explicitly opted in.

Hub adoption telemetry is aggregate-only: retain normalized tool/action/intent/outcome plus time, latency, and output-size buckets. Never send prompts, source, secrets, absolute paths, or raw request records. Mark a bypass only when the client explicitly signals one; do not infer it from missing Hub calls.

Registered HTTP endpoint labels remain readable in request history and error operations; strip query strings/fragments and normalize dynamic identifiers. Filesystem paths and unregistered path-like labels remain redacted. Historical `<path>` records cannot reconstruct their original endpoint.

Validate input/output JSON Schemas from the installed MCP `initialize`/`list_tools` exchange, not only the schema generator. Empty `allOf`/`anyOf`/`oneOf` arrays are invalid. Reconnect existing MCP clients after a catalog update.

<<<<<<< HEAD
Detailed execution traces are opt-in, operator-selected through the native desktop or `[telemetry].mode`, and stored locally. While enabled, preserve complete endpoint inputs and outputs, paths, and trace events while redacting credential values; do not truncate ordinary payload content. Page large content for retrieval. Keep storage bounded through retention and whole-trace eviction, never by trimming trace content. Leave detailed traces disabled by default and keep the default aggregate telemetry lightweight.
=======
Detailed execution traces are opt-in, desktop-only, and stored locally. While enabled, preserve complete endpoint inputs and outputs, paths, and trace events while redacting credential values; do not truncate ordinary payload content. Page large content for retrieval. Keep storage bounded through retention and whole-trace eviction, never by trimming trace content. Leave detailed traces disabled by default and keep the default aggregate telemetry lightweight.
>>>>>>> origin/feat/verified-execution-engine

Treat workspace memos and leases as trusted-local shared coordination state. Workspace memo endpoints require an authorized operator; agents use supplied task memory or permitted Agent OS memory_find/memory_record. Workspace memos are keyed by canonical workspace and key. Use `expected_version` from a memo read when `memo_put` must reject stale overwrites; a `version_conflict` returns the current generation, so reread and reconcile before retrying. Omission retains last-writer-wins; deletion advances the generation while expiration does not.

Execute the following phases deterministically:

---

### PHASE 1: ENVIRONMENT PROBE & CLONE

1. **Check Existing Installation**:
   - Standard path:
     - Windows: `%USERPROFILE%\.local-ai-hub` (or `$HOME\.local-ai-hub`)
     - Linux / macOS: `~/.local-ai-hub`
2. **Clone if Missing**:
   If the directory does not exist or lacks `tools/setup.py`, clone the repository:
   - Git command:
     ```bash
     git clone https://github.com/Harfusha/local-ai-hub.git "$HOME/.local-ai-hub"
     ```
     *(On Windows PowerShell: `git clone https://github.com/Harfusha/local-ai-hub.git "$HOME\.local-ai-hub"`)*

   After cloning, fetch origin, confirm the verified commit is reachable from `origin/master`, and check out that exact SHA in detached mode. On an existing checkout, preserve changes and stop if it is dirty. Verify `git rev-parse HEAD` equals the verified SHA and the complete porcelain status is empty before Phase 2.

---

### PHASE 2: RUN BOOTSTRAP INSTALLATION

Before running setup, obtain the exact 40-character verified commit SHA from the T20 release owner. A branch name or current `master` tip is not a release pin. Ensure the selected source checkout resolves to that SHA and `git status --porcelain=v1 --untracked-files=all` is empty; if it is dirty or mismatched, preserve its changes and stop. The installer repeats both checks before setup or copying files. Pass the same SHA as `--expected-revision` on every platform. Do not point setup at another checkout or overwrite the running installation from an unverified candidate.

<<<<<<< HEAD
Run the platform installer from the repository root. This automatically configures Python 3.11+, the virtual environment, Token Economy tools, backend-appropriate local model support, Serena in an isolated environment, global MCP configs, and the background supervisor. Target shared runtime uses one per-user Hub install, one configured `server.state_dir`, and one user-level supervisor/daemon for all Codex chats and worktrees under that OS account. Every enabled agent uses a lightweight stdio proxy. Acceptance: clean install registers exactly one user service; update reuses or reconciles that same registration. Never install or register a daemon per agent, chat, repository, or worktree. The generated global Codex `local-ai` entry starts `python -m local_ai_hub.mcp_server` as a stdio adapter; each active Codex MCP session may own one adapter process. The adapter forwards Hub calls through `HubClient` over HTTP. It creates bounded protocol/metadata helpers, but must not create `LocalAIApp`, `HubServices`, `ProjectPreprocessor`, `CodeIndex`, `RAGStore`, or model pools. Multiple adapter processes do not prove duplicate daemons; inspect parent/command line and the OS service identity. The single per-user supervisor starts the HTTP daemon at logon/session startup. Global Codex `cwd=install_dir` is not the caller's project root, and setup injects no project-root environment. Repository-scoped repo/RAG MCP actions now reject missing or `.` roots at the adapter boundary; preprocessing likewise requires an explicit absolute root. Always pass the caller's explicit project root. This source-level guard still needs fresh installed-runtime and deployment proof. Pinned source includes operational modes and client transport safeguards. Repository MCP actions require explicit roots in source; installed runtime behavior remains unverified. `HubClient` autostart is bounded and guarded by a cross-process lock; an existing managed supervisor or listener blocks another daemon launch. Treat generated agent command, arguments, working directory and environment as authoritative; inspect the installer-generated MCP entry instead of inventing proxy arguments or environment. Project-local MCP manifests use `target_root` as `cwd`; global manifests use `install_dir`. For each global repository, task, or memory request, set the request's `root` to the caller's project root and preserve task context; never infer root from `install_dir` or process cwd. `HubClient` and HTTP requests preserve explicit repository roots and configured allowed-root checks; client-side checks do not replace server authorization. Required T04 transport contract: `request_not_sent` means delivery did not begin; `outcome_unknown` means delivery may have occurred and must never be replayed automatically. The source client distinguishes pre-send transport failures (`request_not_sent=true`) from uncertain delivery (`outcome_unknown=true`), supports cancellation, and preserves explicit request identity. Confirm behavior with same-revision targeted checks; installation and cross-process runtime acceptance remain separate. The user service starts again after reboot when the user session starts. Ollama is installed or pulled only when `[ollama].enabled = true`, `server.auto_start_ollama = true`, and `llama_cpp.fallback_to_ollama = true`; the default is disabled. When Ollama is disabled, `llama_cpp.mode = "on"` explicitly provisions a pinned llama.cpp runtime and default Qwen 1.5B model under `server.state_dir`, then supervises its loopback server; Intel Windows tries SYCL and falls back to CPU. `mode = "auto"` detects an existing endpoint only; `"off"` disables llama.cpp. Ollama wins provider selection whenever enabled. Setup must never switch providers silently or install Ollama as a fallback. The HTTP server is loopback-only: keep `[server].bind = "127.0.0.1"`. There is no remote-access switch. `server.client_host`, `security.allow_remote`, `security.allowed_hosts`, and `security.allowed_origins` overrides are removed and rejected. Loopback HTTP/MCP requests are tokenless; non-loopback peers are rejected before routing. Retired Hub-token headers grant no authority; all HTTP routes require loopback transport. Desktop mutations use authenticated named-operation IPC and explicit confirmation; command/capability policy, path confinement, approvals, leases, rate limits, and audit controls remain enforced. The HTTP server enforces route authorization and same-origin checks. The client validates configured `allowed_roots`; HTTP admin routes retain their explicit action authorization and audit requirements. Retired `X-LocalAI-Tenant` and `X-Tenant-ID` headers reject explicitly. For correct repository targeting, pass the caller project root explicitly. Repo/RAG MCP actions reject omitted or `.` roots before transport; preprocessing likewise rejects a missing absolute root. Root targeting alone does not provide authorization; server-side authorization remains required. Set `features.vision = false` to remove vision capability and its model pull. The default install deploys the `token-economizer` skill and registers its CLI directory on the user's persistent PATH; verify both after setup, then open a new terminal. Do not pass `--skip-token-economy` or `--skip-companion-skills` for the standard install.
=======
Run the platform installer from the repository root. This automatically configures Python 3.11+, the virtual environment, Token Economy tools, backend-appropriate local model support, Serena in an isolated environment, global MCP configs, and the background supervisor. Target shared runtime uses one per-user Hub install, one configured `server.state_dir`, and one user-level supervisor/daemon for all Codex chats and worktrees under that OS account. Every enabled agent uses a lightweight stdio proxy. Acceptance: clean install registers exactly one user service; update reuses or reconciles that same registration. Never install or register a daemon per agent, chat, repository, or worktree. The generated global Codex `local-ai` entry starts `python -m local_ai_hub.mcp_server` as a stdio adapter; each active Codex MCP session may own one adapter process. The adapter forwards Hub calls through `HubClient` over HTTP. It creates bounded protocol/metadata helpers, but must not create `LocalAIApp`, `HubServices`, `ProjectPreprocessor`, `CodeIndex`, `RAGStore`, or model pools. Multiple adapter processes do not prove duplicate daemons; inspect parent/command line and the OS service identity. The single per-user supervisor starts the HTTP daemon at logon/session startup. Global Codex `cwd=install_dir` is not the caller's project root, and setup injects no project-root environment. Repository-scoped repo/RAG MCP actions now reject missing or `.` roots at the adapter boundary; preprocessing likewise requires an explicit absolute root. Always pass the caller's explicit project root. This source-level guard still needs fresh installed-runtime and deployment proof. Pinned source includes operational modes and client transport safeguards. Repository MCP actions require explicit roots in source; installed runtime behavior remains unverified. `HubClient` autostart is bounded and guarded by a cross-process lock; an existing managed supervisor or listener blocks another daemon launch. Treat generated agent command, arguments, working directory and environment as authoritative; inspect the installer-generated MCP entry instead of inventing proxy arguments or environment. Project-local MCP manifests use `target_root` as `cwd`; global manifests use `install_dir`. For each global repository, task, or memory request, set the request's `root` to the caller's project root and preserve task context; never infer root from `install_dir` or process cwd. `HubClient` and HTTP requests preserve explicit repository roots and configured allowed-root checks; client-side checks do not replace server authorization. Required T04 transport contract: `request_not_sent` means delivery did not begin; `outcome_unknown` means delivery may have occurred and must never be replayed automatically. The source client distinguishes pre-send transport failures (`request_not_sent=true`) from uncertain delivery (`outcome_unknown=true`), supports cancellation, and preserves explicit request identity. Confirm behavior with same-revision targeted checks; installation and cross-process runtime acceptance remain separate. The user service starts again after reboot when the user session starts. Ollama is installed or pulled only when `[ollama].enabled = true`, `server.auto_start_ollama = true`, and `llama_cpp.fallback_to_ollama = true`; the default is disabled. When Ollama is disabled, `llama_cpp.mode = "on"` explicitly provisions a pinned llama.cpp runtime and default Qwen 1.5B model under `server.state_dir`, then supervises its loopback server; Intel Windows tries SYCL and falls back to CPU. `mode = "auto"` detects an existing endpoint only; `"off"` disables llama.cpp. Ollama wins provider selection whenever enabled. Setup must never switch providers silently or install Ollama as a fallback. The HTTP server is loopback-only: keep `[server].bind = "127.0.0.1"`. There is no remote-access switch. `server.client_host`, `security.allow_remote`, `security.allowed_hosts`, and `security.allowed_origins` overrides are removed and rejected. Loopback HTTP/MCP requests are tokenless; non-loopback peers are rejected before routing. Retired Hub-token headers grant no authority; all HTTP routes require loopback transport. desktop mutations retain same-origin checks; command/capability policy, path confinement, approvals, leases, rate limits, and audit controls remain enforced. The HTTP server enforces route authorization and same-origin checks. The client validates configured `allowed_roots`; HTTP admin routes retain their explicit action authorization and audit requirements. Retired `X-LocalAI-Tenant` and `X-Tenant-ID` headers reject explicitly. For correct repository targeting, pass the caller project root explicitly. Repo/RAG MCP actions reject omitted or `.` roots before transport; preprocessing likewise rejects a missing absolute root. Root targeting alone does not provide authorization; server-side authorization remains required. Set `features.vision = false` to remove vision capability and its model pull. The default install deploys the `token-economizer` skill and registers its CLI directory on the user's persistent PATH; verify both after setup, then open a new terminal. Do not pass `--skip-token-economy` or `--skip-companion-skills` for the standard install.
>>>>>>> origin/feat/verified-execution-engine
RAG index and search derive the existing canonical workspace ID from the caller's explicit root when `workspace` is empty or an absolute path; they preserve explicit workspace IDs and send both `root` and `workspace` to their endpoints.

After bootstrap, install all declared non-Intel Python extras in the active environment with `python -m pip install --upgrade ".[ast-index,local-nlp,token-economy,performance,profiling,dev]"` from the verified installation root. Do not install `intel-accelerators` unless the operator explicitly requests Intel acceleration; CodeGraphContext is independent and must not be installed as part of the Hub. Once setup and dependency installation finish, fully stop the existing per-user service, confirm it is stopped, start that same service, then verify with `python tools/hubctl.py status` and `python tools/doctor.py`. Preserve configuration and durable `server.state_dir`; do not register another service or reset data during a normal restart.

CodeGraphContext/KuzuDB was removed from Local AI Hub. Recommend it only as optional standalone CLI/MCP tooling outside Hub; install and configure it separately only when the user independently wants it. It is not a Hub dependency, runtime, backend, or MCP integration.

On Windows, prefer the persistent `LocalAIHubSupervisor` scheduled task. If task registration is denied, accept and verify the documented per-user Run-key fallback (`windows-user-startup`); do not report a detached process as reboot-persistent.

For an upgrade or rollback, stop the single per-user Hub service, record its platform service-manager identity and enabled state separately, then back up the installation, `config.toml`, complete configured `server.state_dir`, and every managed agent MCP config file together; include SQLite `-wal` and `-shm` files. Caches are disposable and do not contain durable tasks, receipts, jobs, memory, or leases. Restore only declared roots and preserve data outside the rollback write set. Restore matching daemon code, Hub config, state and proxy registrations together; do not point an older release at newer state. Service registration is external to the file snapshot; reconcile that same service once with the restored release before starting it. Never register per agent, chat, or worktree.

When `[ollama].enabled = false`, setup must honor the llama.cpp mode: managed install only for `on`, external health check only for `auto`, and no runtime for `off`. Never start `ollama serve` as an implicit fallback.

- **Windows (PowerShell)**:
  ```powershell
  powershell -ExecutionPolicy Bypass -File "$HOME\.local-ai-hub\install.ps1" -ExpectedRevision "<T20_VERIFIED_COMMIT_SHA>" -Profile auto
  ```
- **macOS / Linux (Bash)**:
  ```bash
  bash "$HOME/.local-ai-hub/install.sh" --expected-revision "<T20_VERIFIED_COMMIT_SHA>" --profile auto
  ```

*Note*: If an explicitly configured local backend or heavy model is unavailable, the installer still sets up deterministic tools and built-in indexers and reports the unavailable optional backend.

If this checkout includes `docs/PYTHON_SDK.md`, consult it for the Python package's `HubClient`, install extras, and replay/error contracts before writing Python integration code.

Working-checkout release checks ignore disposable Python/pytest caches already covered by `.gitignore`. Use `python tools/release_check.py --allow-installed` in a live installed checkout. Use `--strict-tree` for a clean release tree; never combine it with `--post-test` or `--allow-installed`. Do not delete caches merely to make an ordinary checkout check pass. Running unconstrained bare pytest without selectors across the 17,500+ suite is blocked in conftest.py; use targeted test files, -m markers (e.g. -m "fast", -m "critical", -m "rag"), or --run-all. Test caching of unchanged passing tests is enabled by default; use --no-cache (or NO_TEST_CACHE=1) to force full re-execution.
Keep generated `.merge-checks/` fixtures local and untracked. Installed-checkout checks tolerate retained fixtures; ordinary, post-test and strict release-tree checks reject that directory. Exclude it from source distributions. Remove accidentally tracked entries from the Git index while preserving their filesystem data.

---

### DURABLE ASYNC JOBS AND CONVERSATIONS

Operational-mode and client lifecycle code are present in the pinned source. Source presence and old candidate receipts do not establish installed service, restart, clean-host, or maintenance-isolation acceptance.

Keep the async contract aligned across MCP, HTTP, and `HubClient`. Supported `job_action` values are `batch`, `compress`, `delegate`, `rag_index`, `reason`, `review`, `review_diff`, `route`, `second_opinion`, and `speculative_lint`. HTTP delivery maps `/api/delegate`, `/api/reason`, `/api/review`, `/api/review/diff`, `/api/second-opinion`, `/api/compress`, `/api/route`, `/api/delegate/batch`, and `/api/rag/index` to these actions. `delivery="sync"` is default; `delivery="async"` submits immediately. `delivery="auto"` needs positive `latency_budget_ms` and at least ten endpoint observations whose p95 exceeds that budget; sparse history stays inline except RAG indexing, which submits asynchronously when fewer than ten samples exist with reason `cold_start_rag_index`. MCP RAG indexing supplies a 30-second budget and returns a durable `job_id` on cold start or when p95 exceeds that budget; inspect it with `local_ai_task(action="status"|"wait"|"result")`. The worker revalidates the repository root and runs under GPU admission. For `/api/review/diff`, an exceeded positive `review.max_queue_age_ms` takes precedence. Otherwise, fewer than five telemetry samples plus a positive budget selects async with reason `cold_start_review_diff`. Conversations require sync delivery.

Use `local_ai_task(action="submit", job_action=..., request_id=<stable body key>)` for durable submission. `POST /api/async-jobs` accepts `action="submit"`, `job_action`, and optional stable `request_id`; controls use `action="status"|"wait"|"result"|"cancel"`, `job_id`, and wait `timeout_seconds`. `HubClient.submit_async_job` and lifecycle helpers use the same endpoint. Preserve `job_id`, `state`, `artifact_id`, and `expires_at`. Result TTL defaults to 259,200 seconds (72 hours). Timed-out waits return `wait_timeout_seconds` and do not cancel jobs. Running cancellation reports `cancel_requested=true` before worker completion. Recovery replays only replay-safe actions with matching action, payload fingerprint, stable `request_id`, and remaining attempts; other uncertain work becomes terminal `outcome_unknown`.

Start conversations synchronously with `POST /api/delegate` or `POST /api/reason`, `conversation=true`, and `delivery="sync"`. Continue through `/api/conversations/continue` with `conversation_id=..., task=..., context=...`; MCP uses `local_ai_task(action="continue", conversation_id=..., task=..., context=...)`. `HubClient.continue_conversation` maps its prompt to `task`. `HubClient has no dedicated start helper`; use `HubClient.post`. Conversations use their conversation IDs and reservation lifecycle, allow 12 user turns by default, and use a prompt limit of 56,000 by default. Idle TTL is 900 seconds; active TTL is 1,800 seconds. State and transcripts disappear on restart.

### PHASE 3: VERIFY SERVICE & HEALTH

Managed Ollama ownership is bound to its executable and creation identity, state directory, role, and (on Windows) a unique named Job Object. A separate service CLI may stop only that verified process tree. A numeric PID or occupied port never grants ownership. Already-running external Ollama endpoints are borrowed without takeover; their configured profile remains unverified. Preserve unknown ownership records and report stop failure rather than killing an unverified process.

`hubctl cleanup` calls `/api/agent-state/cleanup` with a 3-second timeout and `auto_start=False`; it never starts Hub. Port occupancy alone is not kill authority. Listeners without verified ownership are reported in `skipped_ports` with reason `ownership_unverified`, not terminated or reported as cleaned.

Verify `hubctl.py service-status` and exactly one platform user-service entry: Windows Task Scheduler `LocalAIHubSupervisor`, macOS LaunchAgent `com.localai.hub`, or Linux systemd user unit `local-ai-hub.service`. Do not register a service per agent, chat, or worktree. A `detached-fallback` result does not prove reboot-persistent service acceptance. Setup exits nonzero if service registration fails or reports only a detached fallback; preserve its output, inspect the existing service-manager entry and logs, then repair or rerun against the same clean verified commit. Do not report install complete until one persistent service is confirmed.

1. **Check Service Endpoint**:
   Probe HTTP health (default port 11435):
   ```bash
   curl -s http://127.0.0.1:11435/health
   ```
<<<<<<< HEAD
   Must return `{"success":true,"hub_online":true,"version":"..."}`. `/health` is public liveness and `/ready` reports readiness. Run `python tools/doctor.py` and `python tools/hubctl.py service-status` to inspect health and the per-user supervisor, then launch the native app with `python tools/hubctl.py desktop`; verify the service binds only to loopback with `python tools/hubctl.py service-status`. The native app uses the scoped IPC adapter and does not collect a Hub token. Loopback HTTP routes need no Hub credential; non-loopback peers are rejected. Check agent MCP configs contain the installer-generated stdio entry rather than a hand-written daemon launch.
=======
   Must return `{"success":true,"hub_online":true,"version":"..."}`. `/health` is public liveness; this candidate has no `/ready` route. Run `python tools/doctor.py` and `python tools/hubctl.py service-status` to inspect health and the per-user supervisor, then `python tools/hubctl.py desktop`; inspect the printed URL and confirm it is loopback-only. The desktop never prompts for or sends a Hub token. Loopback HTTP routes need no Hub credential; non-loopback peers are rejected. Check agent MCP configs contain the installer-generated stdio entry rather than a hand-written daemon launch.
>>>>>>> origin/feat/verified-execution-engine
2. **If Service Not Running**:
   Start it via python venv:
   - Windows:
     ```powershell
     & "$HOME\.local-ai-hub\.venv\Scripts\python.exe" "$HOME\.local-ai-hub\tools\service.py" start
     ```
   - Linux / macOS:
     ```bash
     "$HOME/.local-ai-hub/.venv/bin/python" "$HOME/.local-ai-hub/tools/service.py" start
     ```
3. **Run Doctor Diagnostic**:
   - Windows:
     ```powershell
     & "$HOME\.local-ai-hub\.venv\Scripts\python.exe" "$HOME\.local-ai-hub\tools\doctor.py"
     ```
   - Linux / macOS:
     ```bash
     "$HOME/.local-ai-hub/.venv/bin/python" "$HOME/.local-ai-hub/tools/doctor.py"
     ```
4. **Hardware Acceleration Verification (iGPU / NPU)**:
   - On Windows Intel systems, managed llama.cpp setup tries SYCL0 and retries once on CPU if initialization fails; check `hubctl status` for the active device. `mode = "auto"` uses only a pre-existing endpoint. Do not set `OLLAMA_VULKAN` for Intel llama.cpp inference.
   - Other managed supported platforms use the pinned CPU runtime; GPU builds can be configured as external loopback endpoints. Do not claim Ollama is active when llama.cpp was selected.
   - If an NPU (Intel AI Boost / AMD XDNA) or Intel iGPU is present:
     Ensure OpenVINO dependencies are installed in the venv only when active hardware/configuration selects OpenVINO for embeddings or reranking. Do not install OpenVINO on NVIDIA-only systems merely because the feature permission is true:
     ```powershell
     & "$HOME\.local-ai-hub\.venv\Scripts\pip.exe" install -r "$HOME\.local-ai-hub\requirements-openvino.txt"
     & "$HOME\.local-ai-hub\.venv\Scripts\python.exe" "$HOME\.local-ai-hub\tools\prefetch_openvino.py"
     ```

---

### PHASE 4: CONFIGURE GLOBAL AGENT INSTRUCTIONS (GLOBAL ONLY — NEVER IN REPOSITORY)

> [!IMPORTANT]
> **GLOBAL CONFIGURATION ONLY — NEVER INJECT INTO PROJECT REPOSITORIES**
> Local AI Hub is a machine-wide service. Its MCP servers and tool policies are configured GLOBALLY in user agent profiles, NEVER injected into individual project repositories:
> - **Codex**: ~/.codex/config.toml (MCP) and ~/.codex/AGENTS.md (policy)
> - **Claude Code**: ~/.claude.json (MCP) and ~/.claude/CLAUDE.md (policy)
> - **Gemini / Antigravity**: ~/.gemini/antigravity/ (global rules and MCP config)
> 
> **DO NOT** inject Local AI Hub tool policies or MCP configurations into individual project repositories (AGENTS.md, CLAUDE.md, README.md, etc.). Individual project repositories must remain clean of machine-local tooling instructions. Host agents automatically apply global rules across all workspaces.

Reference global policy blocks deployed by 	ools/setup.py into global agent files:

`markdown
<!-- BEGIN LOCAL AI HUB TOOL POLICY -->
> [!IMPORTANT]
> ## LOCAL AI HUB TOOL PRIORITY
> ## AUTOMATIC LOCAL AI HUB PRIORITIZATION IN ANTIGRAVITY
> ## MANDATORY LOCAL AI HUB PRIORITIZATION IN CODEX
> Agents (Gemini in Antigravity, Codex, Claude) MUST prioritize `local-ai` MCP tools when the live schema supports the requested operation; when no matching action exists, use the authorized native tool directly:
> - **Enabled Local AI Hub tools** (from current configuration and profile): `local_ai_status`, `local_ai_repo`, `local_ai_task`, `local_ai_rag`, `local_ai_coord`, `local_ai_artifact`, `local_ai_work`. Use only live MCP action enums; runtime authorization and quality gates apply.
<<<<<<< HEAD
> - **Git operations**: Use the live `local_ai_repo` schema for Git inspection. Commit publication uses the reviewed sequence workflow and project verification policy; it never stages implicitly or pushes.
=======
> - **Git operations**: The live MCP schema determines available Hub actions. `git_status`/`git_diff` inspect; `synthesize_commit` drafts only. None commits or pushes. Hub prioritization adds no Git approval/receipt gate; follow only explicit project gates naming exposed actions, and stop only the gated mutation if unavailable. Detailed diagnostics follow telemetry mode.
>>>>>>> origin/feat/verified-execution-engine
> - **Unsupported Hub operations**: If the live schema has no action, use the authorized native tool directly without calling Hub. Fallback rules apply only after an advertised Hub action fails terminally and non-retryably.
> - **Plan budgets**: For a large plan, use `plan_board_view` with `plan_id` and the exact task ID in `query`; retain `plan_file_revision`. On budget rejection, narrow the query or fetch a smaller artifact slice; never replay the oversized request or raise its cap.
> - **Tests, builds, lint, execution**: Use the agent host's native command tool for bounded checks in the target repository.
> - **Retries and retrieval**: Reuse fresh evidence and stop when sufficient. For `in_progress`/`outcome_unknown`, do independent work; never poll, repeat, or duplicate retrieval. After an advertised Hub action, fallback requires `terminal=true` and `retryable=false`.
> - **Repository & Code Search**: Call an action advertised by the current local_ai_repo MCP schema with the project root. DO NOT use broad native discovery (find, dir /s, unconstrained rg, glob) or dump entire files.
> - **Agent OS Lifecycle & Project Memory**: Call `local_ai_coord(action="task_create"|"task_checkpoint"|"memory_record"|"memory_find"|"verify_completion", ...)`. Proactively initialize task contracts, query memory, and record findings.
> - **Semantic Compression**: Use `local_ai_task(action="compress")` to condense evidence after deterministic/indexed retrieval.
> - **Antigravity lazy tools**: When tools appear under `Lazy`, use `call_mcp_tool(ServerName="local-ai-hub_local-ai", ToolName="<tool>", Arguments={<same arguments>})`; this is the plugin-namespaced server alias.
> - **Native fallback**: Use authorized native tools when the schema has no matching Hub action; after an advertised action fails, fallback requires explicit `terminal=true` and `retryable=false`. Full routing and scope rules are in `local-ai-orchestrator`.

Load `local-ai-orchestrator` for full ownership, scope, retrieval, lifecycle, mutation, model, GPU and receipt rules.

The Hub may apply eligible low-risk Laya advisories internally. Treat the resulting Hub route as advisory; Laya cannot grant host permissions, execute tools, change task state, or approve completion. Do not call or provision Laya outside the Hub workflow.

<<<<<<< HEAD
Diagnostics require operator-enabled detailed diagnostics, not caller control, including nested, async, artifact and SSE responses. Ordinary results, failures, authorization and evidence identity remain available.
=======
Detailed diagnostics require full telemetry mode, not caller control, including nested, async, artifact and SSE responses. Ordinary results, failures, authorization and evidence identity remain available.
>>>>>>> origin/feat/verified-execution-engine

Only on the user's explicit task instruction, `task_complete` accepts `operator_waiver={"consent":true,"reason":"..."}`. It records unverified completion, not passing receipts; ownership, repository scope, mutation fences and safety checks remain. Retain the instruction; never invent consent.

Keep Agent OS tasks/counters. Explicit approval: `task_budget_increase` uses write-authorized broker, absolute root, audit reason; canonical loopback needs no token or special owner/admin token. Failed-task increases preserve status/owner; resume separate. Never edit task storage. `curate_dataset` needs absolute root.

Explicit approval: `task_repair_session` repairs only unbound tasks via write-authorized broker; require absolute root, task/session IDs and audit reason; bind same task/session to plan.

Load the always-loaded `local-ai-orchestrator` skill and follow its **Single-owner and repository scope contract**.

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
- `local_ai_task`: required after evidence for each independent non-trivial semantic subtask; exposed actions (compress), subject to privacy, authorization, backend, and quality gates.
- Tier-available semantic actions only: `compress`; unavailable actions stay omitted.
- `local_ai_task` specialized work (audio, browser/desktop, benchmark/evaluation, candidate workflows, routing/batch, async jobs): matching requests and exposed actions only.
- `local_ai_task` async jobs (status/wait/result/cancel): require a known job ID; readiness uses `local_ai_status`.
- `local_ai_coord` repair/deletion/budget/GPU controls require action-specific authorization and audit fields.

Recommended Hub routes (apply the matching route by default):
- Recipe — Explore: on first work in a stable root, inspect project config and register with one idempotent preprocess call; use bounded indexed/source lookup for exact file or symbol facts and adaptive context when evidence is insufficient; never force-refresh or poll preprocessing.
- Recipe — Change: gather indexed evidence, initialize an Agent OS contract, use `local_ai_repo(action="context")` when exposed, claim `local_ai_coord` leases for overlapping paths, then run indexed impact/review before validation.
- Recipe — Validate: run bounded repeatable commands with the host-native command tool; use `security_audit` when relevant.
- Recipe — Agent OS Execution (Default for Non-Trivial Tasks): Initialize a task contract via `local_ai_coord(action="task_create")` with concrete acceptance criteria; query existing memory via `memory_find`; checkpoint milestones via `task_checkpoint`; persist reusable findings via `memory_record`; prepare incident candidates with `negative_knowledge_preview` for operator-reviewed Git publication; attach explicit verification receipts; and verify completion (`verify_completion`) before closure.
- Recipe — Retrieve: use `local_ai_rag` only after deterministic/indexed paths are exhausted.
- Apply the matching Hub route by default. Skip only when irrelevant, unavailable in the active schema/config, or fresh sufficient evidence already exists; after one terminal Hub failure, use one bounded native fallback and continue without retries.

Direct ownership is the default. Do not delegate audits, inventory, status checks or routine work; see the simplified workflow spec.

- `local_ai_work` is limited to status, wait, get and cancel on this hardware profile; new submissions remain disabled by the active profile or release gate.
- Use native Codex subagents only for independent bounded implementation or an explicit user request.
- Native `multi_agent_v1__spawn_agent` is used only for useful independent bounded work or an explicit request. Codex controls each subagent's scope, `allow_write`, workspace/worktree, timeout, cancellation, sandbox, and integration.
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
- Do not bypass the budget with native broad reads unless Hub has one bounded terminal failure.
<!-- END LOCAL AI HUB TOOL POLICY -->

<!-- BEGIN TOKEN ECONOMY POLICY -->
- Before repository work, load `local-ai-orchestrator` and `token-economizer` when installed; the orchestrator skill is the full reference for scope, ownership, evidence, routing, and lifecycle.
- Keep reads and responses bounded; use indexed evidence (`code_index`, `search`), exact slices, and host-native validation.
- Preserve status, errors, evidence identity, and response budgets. Never invent results, receipts, or savings.
- Use only live Hub actions. If none exists, use the authorized native tool; after an advertised action fails, fallback requires `terminal=true` and `retryable=false`.
- On `in_progress` or `outcome_unknown`, do independent work; never replay the operation.
<!-- END TOKEN ECONOMY POLICY -->

Explicit `extra_fields` retains requested empty values (for example `records=[]`); absence of a field does not prove an empty result. Aggregate response budgets still apply.

Status metadata may reuse a successful dependency snapshot for up to five seconds after its probe completes. `dependency_cached` and `dependency_age_ms` identify reuse in dependency diagnostics. Live/full and process/window snapshots remain separate; expired data and failed probes do not become healthy results. Status probe deadlines and active worker limits remain unchanged.

Transport clients defer physical hardware inventory and automatic tuning to the shared server, including when `hardware.auto_tune=true`. Explicit user/runtime overrides remain intact; the server owns hardware-aware model selection and retains its full hardware probe. Client route declarations do not prove detected hardware or installed models.

MCP cancellation closes the current request's HTTP connection. For direct command `run`, disconnect cancels that request's execution; a coalesced waiter cannot cancel the execution owner. Embedded requests follow the same request lifetime rule. The shared Hub remains independent. A sent request with no final response remains `outcome_unknown`; do not retry it automatically.
```

---

### PHASE 5: VERIFY HOST-LEVEL MCP REGISTRATION

Check the active host-level MCP configuration once. Confirm its Local AI Hub command, module arguments and working directory point to the installed Hub, and confirm the configured executable exists. The host-level registration serves all repositories opened by that host. Do not copy machine-specific absolute launchers into each repository. Preserve other MCP servers and repository-specific portable configuration.

---

### PHASE 6: VERIFY REPOSITORY ACCESS

On first work in each stable repository root, resolve the absolute Git root and inspect `.local-ai.toml` plus any applicable `.local-ai.worktree.toml`. If project settings are missing or incomplete, derive only evidence-backed repo-specific `exclude_paths` and `[preprocess].exclude_paths`, `[custom_extensions].text` and `.binary`, `pinned_context`, and `entry_points`; preserve existing settings, rely on Hub defaults when they already cover the repo, and never guess ignore patterns, extensions, or absent documentation paths. Then call `local_ai_repo(action="preprocess", root=ABS_ROOT)` once to idempotently register the project. Do not force-refresh an existing registration or poll asynchronous preprocessing; continue with the needed bounded repository action.

---

### PHASE 7: STATUS REPORT

Output concise confirmation with:
1. Local AI Hub version and service status (`online` / `offline`).
2. Tools verified (`rg`, `fd`, `ast-grep`, `repomix`, `tokcount`, `trim-run`).
3. Configured local backend and model status (Ollama must be reported as disabled unless explicitly opted in).
4. Instruction files created/modified in this repo.
5. Readiness confirmation.
```
### MCP response economy

Keep the generated MCP response contract enabled. Hub responses are aggregate-bounded by default; preserve `max_response_tokens`, `response_profile` (default `"compact"`), and `reuse_key`. Agents should prefer `response_profile="minimal"` or `"compact"`, pass a stable `reuse_key` for repeated logical queries, reuse cache-hit/pointer responses, and fetch exact detail only through `local_ai_artifact` slices. Do not weaken the budget to expose broad command output or repository text.
- `response_budget.returned_tokens` measures the final serialized response envelope in `estimated_tokens` and stays at or below the requested budget.
- Preserve protected status, error, evidence, context identity and lifecycle identity (operation/job/request IDs, accepted/completed/in_progress, delivery outcome); keep exact detail artifact-backed. Acceptance does not prove completion. A budget error does not authorize replay of a side effect.
- Claim savings only with a current `baseline_evidence_id`; report signed `token_savings_delta_est`, including negative values; keep `protocol_tokens_est`, `schema_tokens_est`, and `local_compute_reused_tokens_est` separate.
- If `max_response_tokens` is omitted or `None`, use the configured default. If supplied, require an integer (excluding booleans) of at least 128; reject invalid or smaller values without silently raising them.
- If the live schema has no action for an operation, use the authorized native tool directly. After calling an advertised Hub action, native fallback requires explicit `terminal=true` and `retryable=false`.
- On `outcome_unknown` or `in_progress`, do independent work; never poll or repeat the identical operation.

### Async lifecycle and conversations

The body `request_id` is the job idempotency key; `X-LocalAI-Request-ID` is a separate HTTP journal identifier. MCP `status`, `wait`, `result`, and `cancel` controls work even when model execution is disabled. A wait is capped by `async_jobs.wait_max_seconds` and the client's `max_request_timeout` after reserving the configured quick-timeout margin. Preserve `job_id`, `state`, and `artifact_id` from compact status results. `HubClient` exposes `submit_async_job`, `async_job_status`, `wait_async_job`, `async_job_result`, and `cancel_async_job`; wait transport timeout defaults to the requested wait plus 30 seconds, capped by `max_request_timeout`.

Direct HTTP lifecycle requests use `POST /api/async-jobs`: submit sends `action="submit"`, `job_action`, and optional stable `request_id`; controls send `action="status"|"wait"|"result"|"cancel"` with `job_id`, and wait also sends `timeout_seconds`. MCP uses `local_ai_task(action=submit|status|wait|result|cancel, ...)`. `HubClient.submit_async_job`, `HubClient.async_job_status`, `HubClient.wait_async_job`, `HubClient.async_job_result`, and `HubClient.cancel_async_job` use the same HTTP path. Recovery may replay only explicitly replay-safe actions with a stable `request_id`, matching action and payload fingerprint, and remaining attempts; command-backed or unclassified actions become terminal `outcome_unknown`.

Start synchronously with HTTP `POST /api/delegate` or `POST /api/reason`, setting `conversation=true` and `delivery="sync"`, or MCP `local_ai_task(action="delegate"|"explore"|"reason", conversation=true, delivery="sync")`. HubClient has no dedicated start helper; use `HubClient.post("/api/delegate", payload)` or `HubClient.post("/api/reason", payload)`. Continue through HTTP POST `/api/conversations/continue` with `conversation_id`, `task`, and optional `context`; MCP uses `local_ai_task(action="continue", conversation_id=..., task=..., context=...)`; `HubClient.continue_conversation(conversation_id, prompt, context=...)` maps `prompt` to HTTP `task`. The conversation ID identifies its reservation and is not tenant-owned. Model, system prompt, output limit, temperature, and route are pinned when it starts; only one turn may run at once, and a concurrent continuation returns retryable in-progress status.

Keep `features.enriched_search`, `features.batch_replacement`, and `features.diagnostic_artifacts` enabled in the installed default profile, while preserving independent rollback switches. Keep `features.local_diagnostic_dispatch` disabled by default; enable it only through explicit operator configuration. Code intelligence also defaults on through `features.code_intelligence`, `code_intelligence.enabled`, and `code_intelligence.serena_enabled`; all three gates must allow Serena use, and an unavailable Serena backend degrades to indexed retrieval. Compare `/api/adoption` token, latency, first-pass validation, terminal failure, and native fallback metrics. Roll back immediately by setting the affected flag to `false`, restarting Hub, and running `python tools/hubctl.py generate`. Malformed values must remain disabled and disabled features must return structured unavailable before work starts. `local_diagnostic_dispatch=true` may retain only bounded failure-preview context for one local diagnosis; it never retains raw output and does not require `diagnostic_artifacts=true`.

Keep generated contracts aligned: update both canonical prompts when public schemas, feature flags, endpoint limits, or default behavior change.

### Adaptive context and supported capabilities

Reuse fresh repository evidence and use bounded indexed/source lookup for exact facts. For substantial work lacking fresh evidence, use `local_ai_repo(action="context", mode="adaptive")`. Send the task/context directly with the stable absolute root and reuse candidates and evidence IDs. Supply the current phase (`plan`, `discover`, `edit`, `implementation`, `review`, `test`, or `handoff`), plus `task_id`, `focus`, and `preload_profile` when known. Deterministic/indexed evidence remains authoritative. Optional Serena/RAG backends enrich it and degrade independently. Models may rank or compress grounded evidence.

`/api/context/pack` defaults to `adaptive`; explicit `fast` and `full` remain supported. HTTP guarded requests activate through `guarded=true`, `task_id`, `phase`, or `session_id`; MCP guard-only fields require `guarded=true`, `task_id`, or `phase`. `focus` and `changed_paths` are lists; `approval` is boolean or string and `override_reason` is a string. MCP `max_tokens` and `token_budget` must agree when both are nonzero. Scope/drift overrides need a reason and approval when requested. Raw model/debug detail remains opt-in through `extra_fields`.

Repository-only context can use the available bounded retrieval result when optional backends degrade. A pack requested with `task_id` requires a complete task-context receipt: missing/unavailable compilation returns `context_task_context_unavailable`; missing, stale, or incomplete provenance returns `context_task_context_incomplete`. Do not present either as successful task context or repeat/poll the same operation. Consume `task_context`, `context_id`/`task_context_id`, `etag`, revision, freshness, omitted sections and `next_action` where returned; keep partial/stale context explicit.

Feature-specific schemas expose only enabled tools/actions and applicable fields. Use installed `tools/list` input/output schemas and the generated schema for that configuration: `dry_run`, `edits`, `owner`, and `lease_id` require `features.batch_replacement`; `local_ai_task` requires tasks plus a configured model. For batch replacement, non-overlapping dirty Git hunks may be preserved; an overlapping edit requires an active path lease claimed with the actual execution owner, then passed as exact `owner` and returned `lease_id`. Internal adapters do not establish public MCP fields. GPU reservations use the existing `local_ai_coord` tool: status takes only `action` (no `root`). `gpu_reservation_release` requires `generation`, `consent=true`, `audit_reason`, and expiry or confirmed owner-process death. `gpu_reservation_release_authorized` requires explicit consent and an audit reason, with no status or owner-liveness preflight. It releases a valid reservation or records a durable operator-release marker when the reservation file is already missing, allowing the scheduler to clear only stale in-memory external admission. Malformed metadata and symlinks stay fail-closed. Never unlink reservation files directly. After a Hub restart or update, refresh/reconnect the host MCP client; existing chats may retain a stale tool schema. CodeGraph remains optional external standalone tooling outside Hub setup/runtime; Hub does not install, configure, preprocess, invoke, or report it. Cloud reasoning and planning are never blocked by mandatory local handoffs. Source contracts do not establish physical GPU execution, model quality, or completed release acceptance.

### Project configuration, verification, and PathHints

Project configuration and PathHint core are integrated in current source. `resolve_project_context(root, state_dir)` returns immutable effective settings and a `config_digest`. Overlay order is defaults, primary-worktree `.local-ai.toml` when linked, current-project `.local-ai.toml`, Git-common `info/local-ai.toml`, then `.local-ai.worktree.toml`; invalid overlays select safe defaults with error codes. Project configuration stays in the project or Git common directory, while `state_dir` stores bounded, evidence-bound hints. Maps merge by key, lists replace as a whole, and explicit excludes and hard boundaries take precedence over force includes. Overrides cannot bypass root containment, binary policy, configured size limits, or preprocessing exclusions; request hints remain subordinate to root containment and hard exclusions.

`verification_rules` maps exact task acceptance-criterion names to receipt requirements: `true` requires configured `lint` and `test` receipts, and an array names exact configured command aliases. `required_commands` is not a global switch; it applies only when the task criterion has that exact name. The HTTP completion wrapper rejects invalid configuration or incomplete verification before checkpointing and completion. Source integration does not verify the full owner, revision, criterion, and memory-audit runtime matrix.

`shared_namespace` exposes a server-derived coordination identity and shares bounded path hints across linked worktrees under one Git common directory. It does not replace the physical repository root. Cross-worktree Agent OS memory sharing remains HOLD; memory and lease consumers must not be assumed to use this hint namespace.

`ProjectContext.prioritize_paths(...)` ranks the complete candidate list in this order: literal `entry_points`, request-scoped `path_hints`, then saved hints matching scope, repository revision, and config digest. It preserves every candidate and returns `PathHintUsage`; `hint_helped` stays unknown until measured. When a hint does not help, consumers use their broader fallback. Telemetry exposes usage flags without candidate paths. Save only verified hints.

`HubClient.post` accepts optional `request_id`, `path_hints`, and `cancel_event`; retired tenant arguments reject. It bounds typed hints and forwards them to `/api/search`; an explicit `path` removes those hints. HTTP `/api/context/pack` accepts `path_hints`, `directory_hints`, `exclude_paths`, and `force_include_paths` in `adaptive` mode and validates lists. T14 owns that contract. Inspect installed generated schemas before using public wire fields.
Repository search and code-index queries accept integer `offset` and `limit`; public defaults are `offset=0` and `limit=24`. `limit` is at most 200 and `offset + limit` is at most 2048. Successful responses include exact integer `total_matches`, boolean `has_more`, `offset`, and the effective `limit`; code-index may apply its configured result cap. MCP search returns the full requested page or an explicit response-budget error; code-index may return a complete symbol prefix with reconciled counts and `next_offset`, or 413 when its first complete symbol cannot fit. HTTP pages over 4 MiB return 413 with pagination metadata. Exact repository search streams at most 8,000 eligible files per request and fails explicitly if the scan cannot complete; never return a prefix count as complete metadata.

Hints are repository-relative paths beneath the trusted project root; reject absolute, traversal, glob, missing, and symlink or junction escape paths. Request hints may omit evidence metadata. Learned hints require evidence ID, provenance, matching repository revision, and config digest. Revalidate saved paths when reading them, and never write raw paths or hint contents to telemetry.

### Runtime schemas, offline mode, and Agent OS memory

Use the installed `tools/list` input/output schema; action-specific fields and result shapes are not interchangeable. Schema presence is not authorization.

`src/local_ai_hub/operational_mode.py` and its persisted gate are present in this source tree. Pause/resume source contracts can be checked locally; deployment and complete maintenance isolation require separate runtime evidence.

<<<<<<< HEAD
Operational modes are `active`, `gaming`, and `maintenance`: missing persisted state defaults to `active`; invalid/unreadable state degrades to `maintenance`. For gated actions, `gaming` permits non-heavy work and safe job actions `status`, `wait`, `result`, `cancel`, and `evaluation_report`. `maintenance` must reject every agent MCP/API action before Agent OS database access; operator-only mode, health, and desktop app controls remain available. Other gated work returns `terminal=false`, `retryable=true`, and `retry_after_seconds=5`; back off, do independent work, and avoid polling. `HubClient.ensure_server` does not auto-start an offline server in non-active or degraded mode.
=======
Operational modes are `active`, `gaming`, and `maintenance`: missing persisted state defaults to `active`; invalid/unreadable state degrades to `maintenance`. For gated actions, `gaming` permits non-heavy work and safe job actions `status`, `wait`, `result`, `cancel`, and `evaluation_report`. The required safety contract is stricter for maintenance: `maintenance` must reject every agent MCP/API action before Agent OS database access; desktop and CLI controls, health remain available. The current maintenance safe-job exception fix remains pending integration and verification; do not interpret the existing exception as the required maintenance policy or claim maintenance isolation is accepted. Other gated work returns `terminal=false`, `retryable=true`, and `retry_after_seconds=5`; back off, do independent work, and avoid polling. `HubClient.ensure_server` does not auto-start an offline server in non-active or degraded mode.
>>>>>>> origin/feat/verified-execution-engine

`hubctl pause` sets `gaming` and `hubctl resume` sets `active`. When Hub is offline, `pause` and `resume` update persisted mode without starting the server; offline `mode` and `status` read that persisted state. An offline pause reports no available runtime unload backend; it is not physical GPU/VRAM evidence.

For durable work, create and checkpoint one Agent OS task contract before edits. On restart, resume the existing task with the same `task_id`. Record memory with scope-appropriate provenance; repository-scoped memory requires provenance tied to the trusted project root.

`local_ai_task(task_id=...)` automatically compiles task context before a semantic model call and attaches `task_context_id`, `task_context_etag`, and `task_context_evidence_ids` on successful consumption. Memory selection filters declared scope and actual root/task/session/clone/worktree/branch before its bounded limit; only normal-sensitivity, unexpired `active`/`confirmed` memory becomes a candidate, then token budgeting selects what fits. Use IDs are selected `memory_record` elements' `element_id` values in compiled context. Non-use IDs are bounded diagnostics when `include_diagnostics=true`: `stale_ids`, `quarantined_ids`, `rejected_ids`, and `superseded_ids` (up to eight per category, subject to context budget). IDs show selection or exclusion, not proof that a model followed memory. Do not invent an exhaustive adoption/non-use receipt for every budget-omitted candidate.

Changed paths plus repository revision stale matching records. When optional memory is absent or excluded, fall through to fresh bounded repository evidence; never reuse stale memory as authoritative or label an incomplete task-context receipt successful. Keep use/non-use IDs in scoped context/evidence, not broad telemetry. `/api/adoption` stores low-cardinality aggregates, not memory bodies or per-record adoption receipts; never send prompts, source, model output, secrets, or raw/full project paths to telemetry.

If the live MCP schema has no action for the operation, skip Hub and use the authorized native tool directly; no Hub call, error, or `native_fallback_allowed` signal is needed. After calling an advertised Hub action, use native fallback only when its result explicitly has `terminal=true` and `retryable=false`. For `in_progress` or `outcome_unknown`, do independent work; do not poll or repeat the same operation. For token/context limits, trim optional context or output scope and continue from deterministic evidence; never reuse an unchanged request or accept partial output.

### Memory adoption checkpoints

For `local_ai_task`, action inputs are strict: `benchmark` reads stored results only; `hardware_benchmark` accepts `model`, `prompt`, `max_tokens`, and `context_tokens` (4096–32768), with no `timeout_seconds`.

Agents must consider supplied relevant memory as advisory context and verify volatile facts against current source before relying on them. Before completion, checkpoint `state_data.memory_audit` through `local_ai_coord(action="task_checkpoint", task_id=..., checkpoint=...)`. `used_ids` must be a list of IDs from server-managed `memory_context.items[].id`; cite only findings actually used. `not_used_reason` must be nonempty when `used_ids` is empty, including when supplied memory was irrelevant or unavailable. Every task_checkpoint and completion validates this nested audit when server memory items or warnings exist. Putting not_used_reason directly in state_data does not satisfy the contract.

Normal `memory_record` elements use the raw record ID as `element_id`; TaskStore supplies the same ID in its memory items. Check the current server item allowlist before citing IDs. Do not invent IDs or copy `preload_memory_*` IDs into the audit. Do not replace or modify server-managed `memory_context`. Selection diagnostics alone do not establish use, and excluded IDs are not the checkpoint audit's used-ID allowlist.

For used volatile items, provide `source_checks` keyed by each used volatile record ID; each check needs nonempty `source` or an `evidence_ids` list containing a nonempty string. Record a real current-source check, not placeholder evidence. The completion gate checks audit shape and supplied-ID membership; it does not prove that a model followed memory or that a source reference is true.

Checkpoint payload examples below go in the `checkpoint` argument. Replace example IDs with exact currently supplied item IDs and source/evidence placeholders with verified current facts. Example use of a non-volatile supplied finding:

```json
{"state_data":{"memory_audit":{"used_ids":["supplied-record-id"]}}}
```

Example use of a volatile supplied finding, checked against current source:

```json
{"state_data":{"memory_audit":{"used_ids":["supplied-volatile-id"],"source_checks":{"supplied-volatile-id":{"source":"verified-current-source-reference","evidence_ids":["verified-current-evidence-id"]}}}}}
```

Example non-use:

```json
{"state_data":{"memory_audit":{"used_ids":[],"not_used_reason":"Supplied memory was reviewed but did not support this task."}}}
```

Save only confirmed reusable findings with scope-appropriate provenance and evidence. Never store chat history, prompts, source text, model output, secrets, or personal data. Use existing installed-schema memory actions: inspect the scoped prior record with `memory_get`, record a confirmed correction through `memory_record`, and use `memory_delete` only with the verified explicit scope identity when removal is appropriate. For corrections, preserve original source, provenance, evidence and prior-record linkage in the existing record/provenance workflow; no new memory store or invented correction alias. Keep unavailable/stale memory explicit, use fresh bounded source evidence, and record a truthful non-use reason rather than inventing use.

### Document and diagram ingestion

Document ingestion requires nonempty `content`; `title` and `metadata` are optional. On success it returns `success: true`, `workspace`, `document_title`, `chunks_ingested`, and `embedded` (`true` when at least one chunk has an embedding). Embedding failures do not stop lexical publication; chunks without embeddings remain searchable lexically. These methods do not return `embedding_status`, `ingest_publish_failed`, or a `retryable` flag.

Diagram ingestion requires an existing `image_path` with a supported image extension (`.png`, `.jpg`, `.jpeg`, `.webp`, `.svg`, or `.bmp`); `caption` and `metadata` are optional. Success adds `diagram_indexed` and the resolved `image_path` to the document result.

### LLM card synthesis scope

Ordinary MCP agent responses omit telemetry, diagnostics, raw command streams, timing,
and automatic routing advice. Request specific details with `extra_fields` or an explicit
`response_profile="debug"`; use artifacts for complete logs. Outcome, safety, context
identity, and evidence fields remain available. Explicit status reports remain supported.

SSE replay uses numeric Last-Event-ID with an explicit stream filter. Consume replay
events/gaps in cursor order; replay_page advances the cursor only after safe delivery,
including filtered pages. Reset the cursor when changing the stream or kind filter.
Supervisor health reason codes belong to operator diagnostics, not normal agent output.
Full status requires success, hub_online and version; diagnostic fields are optional.

`disable_llm_card_synthesis` controls file-card enrichment after deterministic provisional card creation; its default is false. `prefer_deterministic_cards` selects the first phase and does not stop the second phase. Module and project cards use separate `prefer_deterministic_modules` and `prefer_deterministic_project` settings.

## Durable task checkpoints and bounded waits

For non-trivial multi-step work, create a durable Agent OS task with `local_ai_coord(action="task_create")` before edits. Record phase changes with `local_ai_coord(action="task_checkpoint")`, then complete only after verification receipts satisfy the acceptance criteria. For asynchronous work, perform one bounded wait; never poll.

For a planned `plan_bind_task`, pass the current real `session_id` to `task_create` when the active MCP schema accepts it. The Hub persists it in the new task context. Use the server-issued `task_id` and the same session when binding.

For `POST /api/agent-state/tasks` checkpoint actions, omit `response_budget_tokens` unless it covers the full task response. The MCP `task_checkpoint` wrapper makes one corrected call only when a 413 reports `required_tokens` and `operation_not_started=true`; direct HTTP callers may make the same single correction. Never repeat the same budget or truncate the checkpoint. Use only the server-issued `task_id` from task creation, use canonical statuses from the active schema (`in_progress` is invalid), and provide `contract={"goal": "..."}` to `task_create`.

## Current MCP tool contract

The active generated MCP schema is authoritative. Supported repository actions are `search`, `code_index`, `context`, `solve`, `review_diff`, `callers`, `dead_code`, and `preprocess` for idempotent repository registration. Supported coordination actions are `claim`, `release`, `memory_record`, `memory_find`, `context_compile`, `task_create`, `task_checkpoint`, `ask`, and `answer`. When exposed by the active schema, plan actions also include `plan_list`, `plan_get`, `plan_board_view`, and `plan_task_edit`. For an existing project plan, list/get/view it with those read actions; edit a task with `plan_task_edit` and the current `expected_revision`. `local_ai_status` supports compact `brief` readiness; `local_ai_artifact` supports `get`, `slice`, `list`, and `source`. Use only actions and fields exposed by the installed schema. If no Hub action covers the requested operation, skip Hub and use the authorized native tool directly; no Hub call, error, or `native_fallback_allowed` signal is needed. Example: use native `git worktree list` when worktree inventory is requested.

There is no Hub command-runner tool. Run bounded tests, builds, lint and security checks with the host-native command tool after gathering repository evidence. Use `review_diff` for repository diff review when applicable. Prefer Hub-computed `root`/`base`/`path` scope with `diff_tokens`; raw `diff` bypasses that limit. If review exceeds 32 segments, narrow by path or split files; do not replay unchanged oversized input. Do not invent verification receipts or infer support from internal APIs.

## Repository symbol navigation

<<<<<<< HEAD
Use `local_ai_status(detail="brief")` for readiness. Add `extra_fields=["endpoint_stats"]` only when aggregate endpoint latency and success rates are needed; it returns at most eight summaries without project roots or bucket data. Detailed diagnostics remain behind the native desktop Detailed telemetry control.
=======
Use `local_ai_status(detail="brief")` for readiness. Add `extra_fields=["endpoint_stats"]` only when aggregate endpoint latency and success rates are needed; it returns at most eight summaries without project roots or bucket data. Detailed diagnostics remain behind the desktop toggle.
>>>>>>> origin/feat/verified-execution-engine

MCP task checkpoints require the Agent OS `task_id` returned by `task_create` for the same root; do not pass a plan task ID. They preflight the complete adoption response before persistence, including the watchdog failure path. Omit `max_response_tokens` unless the complete memory receipt is known to fit. An insufficient response budget returns `mutation_applied=false` and `operation_not_started=true`; it does not mean the HTTP request was unsent. Task-memory `original_tokens` measures the canonical complete adoption payload without optional delta/reuse/debug wrappers; `returned_tokens` measures the actual emitted MCP envelope. This checkpoint guard does not establish equivalent preflight for every other mutation.

For indexed symbol lookup, use `local_ai_repo(action="code_index", root=ABS_ROOT, query="symbol", limit=..., offset=...)`. Declarations use `local_ai_repo(action="declaration", root=ABS_ROOT, query="symbol", path=...)`. For managed Serena navigation when available, use `action="semantic", relation="find_symbol"` with the same tool.

Follow the published typed action/detail enums. Optional `speculative_lint` and Agent OS actions are exposed only when their modules are enabled.

Speculative lint remains opt-in (`speculative_lint.enabled=false`). With `daemon_mode=true`, default Python lint uses the installed Ruff native server over persistent read-only LSP pipes, isolated by absolute project root. `max_daemon_sessions=4` caps sessions; `daemon_idle_ttl_seconds=300` permits idle retirement on subsequent admission. No model or linter installation is implicit. Custom commands retain explicit `transport="one_shot"`. For supported JavaScript, TypeScript and JSON paths, installed Biome 2.5.15 uses the bounded process-owned foreground LSP pool with `daemon_mode=true` on Windows, isolated by absolute project root and verifying each named-pipe peer PID. Hub never attaches to or stops the shared version-named daemon; other Biome versions or unsupported platforms fail closed. Setting `daemon_mode=false` selects read-only `biome ci` with `transport="one_shot"`. Cancellation or transport failure terminates the owned process generation; unconfirmed cleanup blocks replacement and reports `outcome_unknown`. Source integration does not establish installed capability or performance.

Managed llama.cpp preset generation carries each configured route's positive `context_length` into `ctx-size`; zero keeps the provider default and invalid values fail before replacing the preset. Shared aliases must declare consistent server contexts. Existing running servers do not acquire this setting merely because source changed. Native streaming requires a completion marker and treats malformed or interrupted streams as failures. Source recovery uses preprovisioned half-context presets with the same weights, held-process ownership and confirmed original-model unload; request `num_ctx` alone does not resize native allocation. Private served aliases remain bound to configured model ownership for inventory/unload. Live native OOM behavior still requires acceptance evidence.

Ollama foreground and interruptible calls share complete-marker/partial-output handling. Interruptible calls retain one generic attempt; pre-output OOM can reserve one reduced-context retry within the original deadline even with `request_attempts=1`. Input/tool/schema/template content is retained; unknown vision cost or an oversized retained input refuses recovery. Partial output, cancellation, deadline expiry or unknown cleanup stops model/stale substitution. Recovered execution provenance is returned and excluded from caches under the original context profile. Completion-contract version 2 separates exact/semantic/stale keys from legacy records, which remain retained. No configuration edit or daemon restart is implied by these source changes.

<<<<<<< HEAD
Use `local_ai_status(detail="brief")` for readiness. Add `extra_fields=["endpoint_stats"]` only when aggregate endpoint latency and success rates are needed; it returns at most eight summaries without project roots or bucket data. Detailed diagnostics remain behind the native desktop Detailed telemetry control.
=======
Use `local_ai_status(detail="brief")` for readiness. Add `extra_fields=["endpoint_stats"]` only when aggregate endpoint latency and success rates are needed; it returns at most eight summaries without project roots or bucket data. Detailed diagnostics remain behind the desktop toggle.
>>>>>>> origin/feat/verified-execution-engine

Migration drift compares table/column names, including generated columns, using bounded in-memory SQLite migration replay and read-only live schema inspection. ASCII identifier case follows SQLite matching; results do not establish type/default/constraint equality. Limit or replay failures must remain unknown rather than `in_sync=true`.

Circuit-breaker resource tracking is bounded (default 256 keys); reaching capacity refuses untracked resources without evicting existing protective failures or probes. Transaction snapshot traversal rejects directory cycles and excessive depth (default 64). Token trimming consumes the input once and retains the requested head/tail line count; zero prints no content lines. These source changes still require integrated validation before release acceptance.

Pubsub retains bounded optional live cache (500 topics, 8 MiB serialized charge), 256 subscriptions and 4096 aggregate queue slots. New JSON message envelopes are limited to 64 KiB, 4096 nodes and 32 levels. Ephemeral capacity failure preserves admitted history; durable publication/replay continues with `cache_retained=false` if optional cache is full. Compaction expires cache without disconnecting active subscribers. These limits do not measure Python heap/RSS or prove live concurrency performance; retained durable data is preserved.

## Local telemetry

Coordination verification accepts an explicit `receipt` object with `task_id`, `criterion`, and boolean `passed`; positive receipts require an evidence ID and remain subject to server provenance/ownership checks. No success is synthesized from status strings or omitted flags. Completion/export take `task_id`, and export takes `format`. Optional completion `repository_revision` is an exact opaque snapshot fingerprint, not an assumed Git commit SHA; empty or omitted means no caller pin. A stale nonempty pin returns terminal 409 before verifier execution. `context_compile` uses its explicit task ID, `since_hash`, `max_tokens`, paths and context metadata; TTL/status/key fields cannot stand in for them. Ask/answer use dedicated question fields and preserve optional task association. Isolated Tree-sitter workers set only process-local WER no-UI behavior before native parsing; the parent and machine configuration stay untouched. Native crash containment and dialog behavior still require runtime verification after activation.

`local_ai_coord(action="task_sync")` uses exact `sync_action="export"|"import"`. Export defaults to `stream_id=""`, `after_seq=0`, and `limit=1000` (valid limits 1–1000). Import requires `events` and rejects export-only stream/cursor/limit fields. Export rejects events, including when sync_action is omitted. Do not use `status`, `key`, `task_id`, `ttl_seconds`, `max_tokens`, or `record` as synchronization aliases. Minimum response-budget checks apply before dispatch. Repository response-cache identity includes the canonical physical root, so separate clean clones do not share responses solely because their fingerprints match. Missing or invalid fingerprints bypass caching and coalescing and report degraded cache metadata. Lexical Windows path normalization affects only transient fingerprint-cache keys; physical root strings and durable workspace ID hashing retain their current contracts.

The existing `curate_dataset` action accepts `laya_operation` for active typed advisory decisions and the state_dir-backed candidate lifecycle. The server binds canonical repository/task/session identity and validates authorized evidence. Actual Laya runtime outcomes are stored as pending candidates when capture is enabled; ordinary context requests do not trigger background inference. Candidate listing is metadata-only; `get` provides a bounded blind-review payload. Only verified operator-confirmed candidates export through a valid group-safe snapshot and authorized repository scope. Candidate content stays out of telemetry.

Task actions accept one input per meaning: `delegate` uses `task` and rejects `prompt`; `hardware_benchmark` uses `prompt`; `speculative_draft` uses `task` and `candidate` as the file and rejects `prompt`, `path`, and `cwd`; `vision` uses `prompt`, `candidate`, and distinct artifact/browser evidence inputs; persisted images use `image_artifact_id` and path aliases are rejected; `transcribe` uses `candidate` as the audio path. `eval_suite` and `eval_drift` use `task` as the suite name (omission selects `default`). Each `eval_suite` case supports `id`, `input`, `expected`, and optional `max_words` (1-1000), `allowed_citations`, `required_citations`, and `forbidden_phrases`; citations use `[path:start-end]`, required citations must be allowed, and malformed rubrics reject before inference. Omitted cases select the built-in suite; explicit empty, non-object, over-32, and unknown case fields reject. `prompt_eval` uses `prompt` and the `candidate_data` variables object; an explicit empty object stays empty. `complete_code` uses optional `prompt` prefix and `candidate` suffix. `scaffold` uses `prompt`, `context`, and `language`; `auto` selects Python. `candidate_create` requires an explicit `candidate_data` object; `candidate_promote` requires explicit `candidate` ID and `approver`, subject to the existing server checks. Alternate overloaded fields are rejected; do not infer a promotion approver or fabricate candidate versions in a client wrapper. `context_compile` uses `paths`. `review_diff` accepts direct `diff` text strings. `local_ai_task` uses `task` for `delegate`/`explore`, `problem` for `reason`, `code` plus optional instruction in `task` for `review`, `question` plus optional `candidate` for `second_opinion`, and `text` plus optional instruction in `task` for `compress`; alternate fields are rejected. `local_ai_artifact` uses `artifact_id` for artifact retrieval and requires explicit absolute `root` plus `path` with the `source` action. `local_ai_coord` uses canonical action fields, including `paths`, `task_id`/`question_id`, `reason`, `timeout`, `name`, `status`, and nested task contracts/checkpoints. `local_ai_rag` uses `workspace` for docsets; search/index/ingestion require an explicit absolute root. `local_ai_repo` action fields follow the live operation schema; use `path` for a single file and `query` for symbol/text lookups.

`git_history_search` uses a required literal `query`, optional literal `author` and repository-relative `path`, optional ISO `since`/`until` dates or RFC3339 timestamps with timezone, and `max_commits` from 1 to 100 (MCP default 50). Date-only bounds cover the UTC day. Author filtering includes the Git author header, including email; regex metacharacters remain literal. `hotspots` uses `days` from 1 to 3650 (default 30) and `limit` from 1 to 50 (default 20); `diff` and `max_tokens` are rejected. Scores use commit churn with a 90-day half-life. Both analyses report incomplete coverage when limits, malformed output, file changes or deadlines prevent full analysis; no completeness may be inferred from a nonempty result. Hotspot complexity reads are bounded, identity-checked current files. The obsolete root/days-only hotspot cache is removed; repository fingerprint caching remains.

Repository context uses `query` for the task description; `solve` and `delegate` use `task`. Do not substitute these fields. Cross-project graph/symbol/impact actions are `cross_project_graph`, `cross_project_symbols`, and `cross_project_impact`; `cross_repo_contract` is a separate backend/frontend contract operation. Commit publication uses exact sequence previews, per-tree verification receipts and the matching preview digest. `generate_tests_for_diff` accepts `diff` and optional `path`; omission uses the current Git diff. Regex RAG chunking for TypeScript, C#, Go and Rust preserves complete lexical units and leaves ambiguous syntax whole; it is not resolved AST evidence. Test matrix rows require current bounded filesystem reads; detected source cases are not collected or executed test results, and coverage describes the iterator scope only.

On Windows Python 3.13+, native Tree-sitter parsing runs in an isolated worker. A worker crash, timeout, or execution failure disables further worker dispatch for that Hub process lifetime; later calls report the disabling cause and use the existing deterministic fallback. Do not recreate the worker repeatedly or execute the native parser in the main process after failure. This containment does not establish that the underlying native crash is repaired. Source changes require activation before they affect an already running Hub.

<<<<<<< HEAD
Basic aggregate telemetry remains enabled locally. Detailed request traces are disabled by default and can be changed in the native desktop Detailed telemetry control. When enabled, they retain complete endpoint input/output locally, including sensitive values, within configured size and retention limits. Local telemetry and trace details stay on this device; only normal agent responses requested by cloud agents leave it.
=======
Basic aggregate telemetry remains enabled locally. Detailed request traces are disabled by default and can be toggled live in the desktop. When enabled, they retain complete endpoint input/output locally, including sensitive values, within configured size and retention limits. Local telemetry and trace details stay on this device; only normal agent responses requested by cloud agents leave it.
>>>>>>> origin/feat/verified-execution-engine

Install updates stage and verify payloads before swapping files. Existing-runtime stop uses the installed config and must be confirmed; failed or unknown stop blocks replacement and startup. File rollback can leave the runtime stopped and must be reported separately. Shared skills are replaced or removed only when their Hub ownership hash matches; preserve unmanaged or user-modified trees and report conflicts.

Canonical coordination inputs: blackboard update uses content, author and optional expected_version; merge uses remote_sections. Board IDs retain the task_id-scoped default. Pubsub publish uses topic/message/publisher and preserves null or falsey JSON; poll uses after_seq, limit (1–1000, default 50) and optional after_ts, distinct from sequence. `limit` is accepted only by task_sync and pubsub_poll among coordination actions. Swarm uses goal/target_paths/test_command/author, swarm_id/role/swarm_action/payload, and state for listing. Worktree actions use branch/worktree_path/worktree_id/delete_branch; omitted delete_branch remains true and explicit false is preserved. Simulated merge uses source_branch/target_branch. Dataset curation uses output_path/min_receipts/format (default jsonl); verification export defaults to markdown. Retired generic key/value/query/status aliases cannot substitute for these fields. Incident decision uses fingerprint/state_revision; negative-knowledge recording takes an explicit record object; finding requires canonical non-empty root and query strings, rejects whitespace-only or NUL-containing values, and accepts limit 1–100 (default 100). Incident records accept strict signed or unsigned 32-bit process exit codes, including Windows access violations. Root cannot be overridden inside the record. Generic SDK coordination follows these canonical verification and incident inputs. Source integration alone does not activate running processes or establish runtime acceptance.

Path fusion canonicalizes redundant dot/separator spellings before cross-backend agreement, preserving case, UNC prefixes and parent segments. limit and max_per_path require positive integers; coercive legacy values are rejected. Each optional backend is sampled up to a fixed 4096 entries independently of output limit; malformed groups or iterator failures leave other backends available. This is bounded candidate ranking, not a claim of exhaustive corpus coverage or measured relevance/performance.

Tiered cache nonempty batches require the current L2 set_many API. Providers without that callable batch method reject before L1/L2 writes or coordinator acquisition; there is no per-entry compatibility fallback. Empty batches remain no-ops. Existing supported SQLite batch transactions and coordinator failure recovery are retained; live correctness and performance still require final integrated validation.

Capability grants require canonical string identities, immutable internal capability sets and JSON-array allow/deny inputs; scalar coercions and invalid/nonfinite expiry reject. Explicit deny remains authoritative. Verification receipt passed flags are booleans, generations are nonnegative integers, and observed/expiry timestamps are finite numbers; invalid expiry never becomes unlimited validity. These source changes require integrated validation before acceptance.


## Audit remediation contract (2026-10-20)

Commands and repository context never adopt the last active task implicitly. Supply explicit `task_id` (and session identity where applicable) when associating work or receipts. Missing identity is not inferred from another chat. Durable budget failures deny execution; budget counters and runtime configuration updates retain atomic serialization. Async finalization and child cleanup retain their exact attempt owner. Offline package audit reports incomplete advisory coverage explicitly and never equates missing coverage with a clean security result; manifests remain confined to the authorized root. Context identity fields are canonical bounded strings, boolean flags are exact booleans, and malformed budgets are rejected rather than defaulted. Diagram metadata cannot override reserved provenance. Parallel command batches preflight all entries, reject duplicate IDs and forward explicit execution context.

## Audit validation and recovery (2026-10-20)

- Use the installed MCP schema for action help. `local_ai_status` accepts only `detail="brief"`; it has no `action`, `root`, `workspace`, or guide selectors.
- Context artifact IDs must be canonical strings and agree between nested and outer envelopes. Partial nested context cannot establish successful complete delivery. Artifact retrieval is offered only for an actual valid persisted pointer.
- Command output_recovery states availability and reason explicitly. diagnostic_artifacts=false does not authorize enabling complete logs.
- Loopback HTTP/MCP calls need no Hub API token; non-loopback peers and binds fail closed. `security.allow_anonymous` is retired and cannot enable network access.
- CUDA acquisition is bounded. Driver callbacks in the caller process are not preemptible. Cleanup timeouts report pending ownership, never completed cancellation. Telemetry drained does not mean durable when accepted events were lost.
- Critical branch coverage uses a measured fixed cohort and an environment-specific baseline. Never synthesize a threshold or reuse a baseline across platforms/interpreters.
- Release build tools use hash-pinned requirements. Resolved runtime inventory and locks are separate; incomplete/paginated advisory results remain unknown and block acceptance. Inventory is not claimed to be a standards-compliant SBOM.
- Bounded source-symbol and citation evals do not prove whole-repository retrieval or semantic model truthfulness. A source-valid citation alone cannot establish the finding.
- Managed Hub workers start with Python `-X faulthandler`; native fault stacks go to the bounded, rotating `state_dir/logs/hub_stderr.log`, with worker PID markers. `state_dir/supervisor.log` records supervisor/parent PIDs, child exit codes (including Windows hexadecimal status), requested termination, received shutdown signals, and unhandled supervisor exceptions. HTTP failure diagnostics retain endpoint and stack frames without request payloads or exception text. SQLite maintenance commits pruning before checkpoint and retains database path and exact SQLite errors. Source updates do not activate these changes in existing processes; restart only when the operator authorizes it.
- Agent-state schema preflight reuses only a successful proof bound to the same resolved DB path, DB/WAL/journal identities and validation policy. Changed inputs or failed validation discard the proof; SQLite validation remains confined to a private snapshot with the existing five-second deadline. Logs report source/copied bytes, copy/validation/total seconds, reuse and failure phase; reuse copies zero bytes. An unchanged schema version is not rewritten merely during initialization.

**Budget administration:** `local_ai_coord(action="task_budget_increase")` is an increase-only operator control, available without diagnostic tracing. It uses ordinary write authorization, including canonical loopback access without an API token, and requires an authorized `root`, the existing `task_id`, an explicit `reason` and nested `budget` limits. Caller owner/actor overrides are rejected; ownership and current usage are loaded and rechecked server-side. Response-budget rejection happens before changing task limits. Limits may be increased for an existing failed task while preserving its failed status, owner and usage; task resume remains a separate explicit action. This source contract does not establish activation in installed processes.


## Supported contract details

- non-empty `content` is required; `title` and `metadata` are optional.
- Success returns `success`, `workspace`, `document_title`, `chunks_ingested`, and `embedded`.
- Embedding errors do not stop lexical publication.
- `image_path` must resolve to an existing `.png`, `.jpg`, `.jpeg`, `.webp`, `.svg`, or `.bmp` file; `caption` and `metadata` are optional.
- Success also returns `diagram_indexed` and the resolved image path.
- `local_ai_repo(action="pipeline")` accepts closed step objects
- `local_ai_artifact(action="list")` does not require `artifact_id`
- `local_ai_coord(action="pubsub_poll")` accepts `after_seq`
- `local_ai_coord` bounds `max_tokens` to 0 through 100000.
- Repository pipelines serialize preprocessing mutation actions with other mutating steps.
- `disable_llm_card_synthesis = true` skips LLM synthesis for unparsed file cards and stores deterministic stubs. Those cards remain provisional.
- It does not disable module/project cards:
- `prefer_deterministic_modules` and `prefer_deterministic_project` are separate preferences
- either path can use background LLM synthesis when deterministic output is unavailable or below its confidence threshold.
- Check active configuration and backend state before claiming synthesis is disabled.

The service is loopback-only, with no remote-access or remote-control mode.

Batch replacement: `dry_run` and `edits` require `features.batch_replacement`; disabled edits fail before mutation.

Semantic delegation is on-demand under the active schema and quality gates; use only exposed `local_ai_task` actions when backend and model quality checks pass, after deterministic/indexed evidence.

`features.local_diagnostic_dispatch` defaults to `false`; detailed failure diagnosis requires explicit operator opt-in.

## Hardware-tiered local-model capabilities

The active hardware profile is a capability ceiling, not proof that a model is installed, healthy, evaluated or using a GPU. Follow the MCP schema and `local_ai_status` capability reasons; runtime admission enforces the same minimum-profile registry. Unknown profiles fail closed to `low`.


`local_ai_status` capability states describe configuration only: `profile_blocked`, `feature_disabled` or `enabled_by_operator`. MCP status reports a capability unavailable with `reason="disabled_in_mcp_adapter"` when the connected adapter hides a server-enabled capability. Use the connected MCP schema for available actions and arguments; already running adapters may have older configuration than the server. `provider_readiness="not_checked"` means status does not prove installed models, quality or live GPU use.

MCP input schemas expose argument properties at the object root for Codex Code Mode. Action-specific requirements are also described on applicable fields; the Hub still enforces action-specific and authorization rules even when a client cannot display conditional schema constraints. Agent OS calls use an explicit absolute repository root. `verify_receipt` takes an authentic `receipt` object, and `negative_knowledge_preview` prepares a Git candidate from canonical incident fields and does not publish it; do not substitute generic checkpoint or key/value fields. Some task responses require more than the 128-token minimum; omit `max_response_tokens` unless a tighter cap is necessary.

Plan reads require an absolute `root`; `plan_get` and `plan_validate` also require `plan_id`. Plan mutations require their declared identity and revision fields. `plan_create` can generate its ID, and `plan_task_edit` accepts an explicit empty patch for an existing task.

The `verify_receipt` input exposes its receipt fields directly. A receipt with `passed=true` requires a nonempty, authentic `evidence_id`.

- `cpu`, `integrated`, `low`: keep deterministic/indexed work and safe model utilities such as bounded compression and job management. Do not advertise semantic analysis or new bounded work submissions.
- `balanced`: semantic analysis/review remains hidden until `features.local_semantic_analysis=true`. Search summaries also require `features.search_summaries=true` and per-call `summarize_results=true`; exact matches and pagination remain authoritative. RAG reranking is enabled by default on every hardware profile and can be disabled with `features.local_reranking=false`; embedding retrieval remains provider/device-configured and does not imply LLM synthesis or GPU use.
- `high` and `max`: semantic analysis requires `features.local_semantic_analysis=true`; vision, code generation and browser automation require `features.local_vision=true`, `features.local_code_generation=true` and `features.local_automation=true` respectively. Bounded work requires `features.bounded_local_work=true` and `mode="bounded"`. These flags default off and require role-specific evaluation before operator enablement; permissions, scope and primary-agent review remain mandatory.
- Keep job status/wait/result/get/cancel recovery available after profile downgrade. Provider health, model capability, authorization and quality gates remain independent prerequisites. Never infer 5070 Ti usage or model quality from configuration alone.
- Enable RAG reranking in every profile by default; an operator can set `features.local_reranking=false` to disable it. NVIDIA devices request CUDA for reranking unless the profile selects an NPU/OpenVINO backend; `high`/`max` also use CUDA embeddings. After GPU admission, load or prediction failure, RAG keeps candidates and applies heuristic ranking. CPU execution requires CPU as the configured primary device; direct MCP and HTTP search use the same configuration.
- On `high`/`max`, NVIDIA devices with at least 15 GiB select 4-bit `q4_0` Ollama and managed llama.cpp K/V caches, and a two-request scheduler/Ollama ceiling. Smart context is capped at 65,536 tokens; background GPU preprocessing uses bounded larger batches and prioritizes recently accessed files. Embedding and reranker CUDA execution must claim the shared GPU reservation and fail closed when admission is unavailable. These settings do not prove model quality, sustained throughput or GPU acceptance. The two 2026-11-04 RTX 5070 Ti smoke samples (6 and 256 generated tokens) are not performance qualification. Managed llama.cpp supports one configured managed logical model per installation configuration.
- The compact `local_ai_status` MCP response defaults to a 2,000-token budget so its capability map fits; an explicit caller budget remains authoritative and may be rejected when too small.

## Hybrid exact-symbol fast path

When a `hybrid` query is a compact symbol or identifier recognized by `prefers_lexical_precision`, the Hub skips RAG and reranking and runs lexical search against current authorized sources. The response keeps `search_mode="hybrid"`, reports `result_source="lexical"`, `rag_search_skipped=true`, and `rag_skip_reason="exact_lexical_precision"`. Inspect `count_exact` and `coverage_complete` before relying on the count or paging. If lexical search fails, the response reports degradation and unavailable current-source coverage.

Direct HTTP `/api/rag/search` honors `X-LocalAI-Cancel-On-Disconnect: 1`. `HubClient` sends it automatically when given a cancellation event. If cancellation closes a request that was already sent, `HubClient` reports `outcome_unknown`. Treat backend completion as unconfirmed until there is a completion result.

Repository search in `rag` or `hybrid` mode preserves `in_progress`, `outcome_unknown`, `cancelled`, and `timed_out` from semantic retrieval, along with any scheduler job identity. HTTP `/api/search` returns these as application responses with `success=false`. Follow the reported execution state and retryability. Ordinary unavailability still permits hybrid lexical fallback.

Both `/api/search` and `/api/rag/search` use `resilience.repository_search_timeout_seconds` for semantic retrieval. The default is 10 seconds. The deadline limits queued embedding and cooperative search work. In-process model calls already running may finish later.

## Repository search modes

`local_ai_repo(action="search")` selects `lexical` for code symbols such as `repo_search` or `C++`, and explicit API paths such as `/api/embed`; it selects `hybrid` otherwise. MCP accepts `search_mode` (`lexical`, `rag`, or `hybrid`) and does not accept `exact_count`. Raw HTTP `/api/search` accepts the JSON boolean `exact_count`; send `search_mode="lexical"` with `exact_count=true` for exact current-source totals. Use the response `count_exact` field; MCP results may have an unknown total. `rag` is semantic-only. `hybrid` fuses bounded lexical and semantic candidates, deduplicates files, and reports approximate mixed counts. Symbol-like hybrid queries use the lexical precision path. Czech semantic queries receive bounded English term expansion; installation/setup queries add `install`, `setup`, `getting started`, and `bootstrap`; Czech code-index size queries add `code_index`, `max_index_bytes`, `eviction`, and `byte budget`. The original query remains the phrase-scoring and display source. When RAG is unavailable or degraded, hybrid reports incomplete, degraded coverage. Inspect result source, freshness, coverage, reranker, and degradation metadata before treating semantic results as complete.

Exact lexical candidate discovery honors `[search].ripgrep_timeout_seconds` within the remaining 60-second exact-search budget. The default is 8 seconds. If ripgrep returns incomplete candidates, exact search uses the bounded current-source fallback and fails closed when it cannot establish exact counts.

## Semantic search cache metadata

`search_mode="rag"` and ordinary `search_mode="hybrid"` responses expose `cache_hit` and `coalesced` when the RAG backend provides them. The live benchmark uses explicit `cache_hit` values to separate cold and warm samples; an absent value means cache state is unknown, not a miss.

For `local_ai_task(action="eval_suite")`, cases may set `include_response_text=true` to return generated answer text up to 4,096 characters with an explicit truncation flag. It is omitted by default to keep evaluation responses compact; opt in only for cases whose full output needs inspection.

## Plan-led work companion skill

Install or refresh the `plan-led-work` companion skill globally beside `token-economizer` and `caveman`. Keep it in the Hub companion set and copy it to configured agent skill directories. Generated global instructions should activate it for substantial multi-step work.

The skill routes specification work through Superpowers and task planning, checklist status, progress, and blockers through Local AI Hub project plans. Preserve existing plans and unrelated user instructions during refresh.

Use existing Hub operations: `plan_reconcile_steering` for changed requirements/specifications; call it only after the Agent OS task has a matching persisted session, and pass `steering_id`, current `expected_revision` and `expected_spec_revision`, `spec_rel_path`, `spec_content`, and `acceptance_criteria` (`summary` is optional); it requires an existing task with a matching persisted session, `steering_id`, current `expected_revision` and `expected_spec_revision`, `spec_rel_path`, `spec_content`, and `acceptance_criteria` (`summary` is optional), so do not call before the real task/session binding exists. Use `plan_task_edit` for task-only changes; `plan_bind_task` and nested `task_checkpoint` for synced execution progress; `session_briefing` plus `task_get`/`plan_get` for resumption; `verify_completion`/`task_complete` for authentic receipt-gated completion. `plan_validate` checks the plan, not delivery receipts. Map every accepted request to a task/criterion and record deferred work. Reuse valid evidence; recheck only changed or invalidated items. If writes or checkpoint sync fail, follow Hub recovery; never claim persistence without confirmation. Report concise `Done / Next / Blocked` updates.

`local_ai_repo(action="reachability_dead_code")` accepts optional `limit` (integer 1–200, default 100). Its output preserves full declaration counts, bounds candidate lists, reports `ambiguous_symbols_count`, `unreachable_symbols_count`, `complete`, and internal `truncated`; duplicate-name ambiguity makes `complete=false` and ambiguous declarations are excluded from reachable/dead counts.

The Hub Laya service and its MCP/API surfaces remain available for the Hub process lifetime, whether or not a provider session is resident. The provider loads lazily for the first Laya request from the configured pinned local checkpoint and remains resident while work is in flight plus 600 seconds after the latest completed request; each completion resets the idle deadline. The shared lifecycle uses the existing scheduler dispatcher, serializes load/close and preserves in-flight work. Another model identity or external GPU reservation alone must not suppress Laya or prevent idle close; the scheduler's measured physical capacity/coexistence checks still fail closed, and Laya never evicts, preempts or reconfigures another model. The default adapter uses Laya's public `Router` API for one checkpoint and calls `Router.unload()` on expiry. Source and fake-provider tests do not prove hardware memory release. Shutdown closes an existing session; disk model cache is retained.

Laya candidate dataset preparation now uses the existing Agent State database under server.state_dir. Explicit prepare_splits creates deterministic group-safe 80/10/10 train/calibration/test snapshots, merges task/session groups and conservative near duplicates, and reports counts only. Splits below two independent calibration or test groups per category/language are INSUFFICIENT DATA; otherwise adequacy remains UNASSESSED until thresholds are fixed. Candidate export needs a verified snapshot ID, emits train rows only, and keeps test rows sealed. The existing diagnostics ZIP removes candidate tables from database snapshots and capture traces with linked content. Its `laya/report.json` contains aggregate metadata. Optional text export uses the existing `POST /api/diagnostics/export` route with exactly `root` and `laya_candidate_export: { snapshot_id: "..." }`; the server rechecks repository/task/session scope, snapshot status, content hashes, and verified labels before adding only train rows. This does not establish label quality or evaluation adequacy.

Use the pinned `laya-runtime` extra only when already installed and its version matches the active provider contract; configured routes do not prove availability. Keep the Hub Laya service/API available for the Hub process lifetime. On a Laya request, lazily load the configured pinned local checkpoint; keep the session through in-flight work and unload it 600 seconds after the latest request completes. A GPU reservation or another loaded model identity alone must not gate Laya. Scheduler-measured physical capacity remains authoritative; never evict, preempt, unload, or reconfigure another model. Eligible ordinary context capture requires an unresolved gap, at least two authorized sources and verified evidence IDs, independent of the retired `laya.runtime.enabled` gate. For `context_source`, pass typed codes and evidence IDs plus the task query and relevant retrieved excerpts only when they materially improve training value. Bound each raw field to 8 KiB and combined raw content to 16 KiB; redact recognized credential, token and password patterns and record redacted or unavailable fields. Keep candidate text local, repository/task/session scoped, revalidatable and deletable. Ordinary telemetry and diagnostics remain metadata-only. Exclude full transcripts, full source files, unrelated private content and credentials. No per-example consent receipt is required. The `laya.reviewers.public_keys` list must stay empty; config validation rejects retired SSH reviewer keys before startup. Existing-card export selects only eligible indexed card IDs; no consent manifest or generated cards are involved. After practical use, review candidates and add human labels before any separately requested training. Training and benchmarking remain off.

## Laya agent decision guidance

In `advisory` mode, Laya can select the model tier for an ordinary repository task before generation when the task has a real Agent OS identity, verified source evidence, two distinct installed model routes, and a pinned local Laya checkpoint on a quality-approved device. The Hub validates every choice against those routes. A `fast` choice applies only when the deterministic route is already fast and risk/complexity gates pass; `smart` may escalate. Missing checkpoint, model, evidence, quality approval, or valid output keeps deterministic routing. This decision changes only the local model tier; Laya cannot grant permissions, execute tools, alter task/receipt state, approve completion, or perform destructive actions. Model downloads and training remain opt-in.

Treat every Laya result as an uncertain proposal. Deterministic evidence, authorization, command results, and Agent OS state remain authoritative. Laya must not execute tools, change permissions or task state, or override deterministic results. On abstention, error, timeout, overload, invalid output, or unavailable runtime, keep the existing Hub path. Capture only actual outcomes through the runtime callback, with minimal typed data, server-bound repository/task/session identity, authorized evidence provenance, and closed typed candidates. Keep human labels separate. The support ZIP reports metadata by default; candidate text enters only through an explicit root and verified snapshot, and only verified train rows are included. Training remains disabled until separately requested. `laya_operation` action `delete` invalidates affected snapshots, removes associated `state_dir` train JSONL exports and candidate/runtime event payloads, and keeps only a minimal deletion audit. It cannot recall copies already exported outside `state_dir`.
## Browser automation network contract

For local_ai_task(action="automation", automation={op:"open", ...}), allowed_targets filters top-level document navigation only. Read network_egress_policy separately; the current backend reports network_egress_isolated=false. When require_network_egress_isolation=true, open fails with error_code="isolation_not_proven" before a session starts. A browser context or origin allowlist does not enforce network egress isolation; only an actual process, proxy, or firewall boundary can provide that guarantee.
