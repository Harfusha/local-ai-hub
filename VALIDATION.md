# Local AI Hub practical validation

**Status:** In progress  
**Scope:** `C:\Users\Adam\.local-ai-hub`, shared `master` checkout, Windows  
**Tracking task:** `local-ai-hub-feature-coverage-2026-12-18` (active; transition request `req_c1529ccf3f8f3f8f`)

This is a running evidence log, not a claim that every feature passed. Tests below were executed in this continuation. Some feature areas still lack a practical live run or remain blocked by runtime configuration.

## Current runtime observations

| Area | Result | Evidence and limits |
| --- | --- | --- |
| Hub readiness | Pass; background lease active | Latest `local_ai_status`, request `req_741ad614029e`: 8.2.1 online, Ollama online, `degraded=false`, `active_model=null`, GPU admission `background_lease`, VRAM pressure nominal. `gpu_reservation_status`, request `req_d51ae49a4ee8`, reports active reservation owned by `hub-scheduler:33404`; PID 33404 is alive. Do not release or interrupt it. Readiness does not prove model quality or each route. |
| RAG search | Pass, limited evidence | Live `local_ai_rag search`, request `req_f2292c0a1c4b`, returned three relevant paths. Minimal output did not identify embedding versus lexical retrieval. A 500-token response cap was rejected (`req_b82901dbb40f`); the same query without that cap succeeded. |
| Artifact listing | MCP failure not reproduced through local handler | Earlier live MCP call `req_1dd81d14e8e3` failed output-contract validation. Direct local API and current installed handler each returned 20 items; handler contract validation returned no error. The MCP surface has not been rechecked, so this remains open. |
| Browser automation | Blocked by active config | Isolated `about:blank` open was rejected with 403 `target_denied`, request `req_1de6fdbc1cc2`. Current `config.toml` has `enabled=true`, `allowed_targets=[]`, `sandbox_enabled=false`, and only the MetaXR simulator in `allowed_applications`. Automation status returned 403 `session_not_owned` (`req_428391ddefaa`); no session belongs to this task. No target or application was added. |
| Vision | Live route passed; quality only partly checked | GPU reservation was free (`req_289287babf1c`). `local_ai_task vision` request `req_4d4f0484da25` processed existing browser screenshot `art_400969d55ca9c96029855623` with `mimo-v2.6:9b-q4_K_M`; returned structured JSON and a raw output artifact. Input was a stored “Calculator fixture” screenshot, not the current Hub UI. The model flagged missing calculator controls; this was not independently judged against the image. No reservation was released and no model was downloaded. |
| Operational log tail | Errors remain in telemetry | Latest `/api/logs/tail?limit=100` request `2cd2d81aec0141ae81ceae495581f38f`: after server PID 33404 started at 00:23:56, tail contains 0 ERROR, 3 INFO, 11 WARNING; last log time 01:32:20. All 11 warnings are `TimeoutError` from `local_ai_hub.preprocess` code-index demand selection or batch update (00:29–01:32). Source `src/local_ai_hub/preprocess_code_index.py` catches these, splits timed-out batches, and defers single-file failures for 60 s; live progress is unproven. Three older errors predate that process: two `RepoPlanValidationError` on `/api/agent-state/tasks`, one `IndexError` on `/api/repo/find_files`. |
| One-day telemetry | High aggregate failure count; attribution limited | `/api/telemetry/report?days=1` request `cdfe97a360534daa8858c8bc488904e0`: 398 events, 271 failure events, p95 33.724 s, p99 85.719 s, 36 degraded and 36 fallback events, 25 sanitized error fingerprints. These are event counts, not unique failed requests. Largest fingerprint occurrence counts include preprocessing RAG `RuntimeError` (363), Ollama review queue-full (85), and Serena search soft timeouts (35; all marked recovered). |

## Focused test runs

| Test scope | Command / files | Result |
| --- | --- | --- |
| Artifact contracts and listing | `tests/test_artifact_projection_contract.py`, `test_artifact_json_pagination_contract.py`, `test_artifact_ttl_listing.py`, `test_artifact_review_bundle_list.py` | 22 passed |
| Startup, autostart, watchdog, shutdown | `test_client_startup_resilience.py`, `test_client_startup_transport_fallback.py`, `test_client_autostart_timeout.py`, `test_client_watchdog_idle.py`, `test_client_watchdog_race.py`, `test_service_startup.py`, `test_daemon_lifecycle_hardening.py`, `test_service_cooperative_shutdown.py`, `test_status_executor_startup_cleanup.py`, `test_wheel_module_startup.py` | 147 passed, 3 platform skips |
| Provider setup and updates | `test_provider_setup_integrity.py`, `test_provider_plugin_bundles.py`, `test_provider_generation_cache.py`, `test_provider_snapshot_ownership.py`, `test_auto_update.py`, `test_managed_updates.py`, `test_update_install.py`, `test_update_transaction_roundtrip.py`, `test_update_install_state_owner.py` | 161 passed |
| CLI, doctor, config, project config | `test_audit_cli_status_inventory.py`, `test_doctor_support.py`, `test_provider_diagnostics.py`, five `test_config_*` modules and five `test_project_config*` modules | 254 passed |
| Client APIs and transport | All `tests/test_client_*.py` modules | 227 passed, 1 Windows symlink privilege skip, 178.96 s |
| HTTP/API/SSE contracts | `test_api_registry_documentation.py`, `test_api_result_http_response.py`, `test_http_service_response_status.py`, `test_http_configured_work_capability.py`, `test_sse_stream_lifecycle.py`, plus two artifact contract modules | 41 passed; artifact tests overlap an earlier run |
| Code index and demand/reindex behavior | All 32 `tests/**/test*code_index*.py` modules | 163 passed |

Totals are test executions, not unique tests: **1,015 passed, 4 skipped, 0 failed**. The full repository suite was not run. Skips require Linux/POSIX process behavior or Windows symlink privilege unavailable in this environment.

## Remaining verification

- Finish practical evidence for every enabled feature; the matrix now records live embedding/reranking and checkout-only fixes, with runtime and external blockers explicit.
- Browser automation remains blocked: `allowed_targets=[]` and no owned session. Change allowlist only as an explicit operator configuration choice.
- Recheck browser-independent model routes after safe runtime adoption. PID 33404 remains alive; checkout/runtime sources differ, so no install/restart is safe yet.
- Independently judge live vision accuracy on a known, reviewed image; current run proves route and schema only, not perception quality. Recheck binary retrieval after runtime adopts metadata-only fix.
- Live MCP artifact list currently returns a schema-shaped success; prior contract failure is not reproduced. Recheck only after safe runtime adoption if needed.
- Verify Code-index sibling progress after runtime adopts checkout fix; sampled older timeout warnings remain, and live post-fix completion is unproven.
- Investigate one-day telemetry attribution and negative token-savings counters; current report separates window and process-session scopes, but event counts are not unique failed requests.
- Keep `bounded_local_work` unsubmitted until there is an explicit qualified closed scope/permission receipt.
- Do not claim completion until each enabled feature has practical evidence or a concrete external/configuration blocker.

## Additional checks — 2026-12-19 01:10 UTC

| Area | Result | Evidence and limits |
| --- | --- | --- |
| Current runtime and checkout | Hub ready; worktree remains heavily shared/dirty | `local_ai_status` request `req_734fe57c49f1`: 8.2.1 online, Ollama online, `degraded=false`, `active_model=null`, GPU admission `background_lease`, nominal VRAM. `git_status` request `req_a1645817489d`: master, 910 modified, 306 untracked, no staged paths. Preserved all existing work. |
| Repository `find_files` live call | Failed on intended root | `local_ai_repo` request `req_53555173b136`, exact `pattern=preprocess_code_index.py`, root `C:\Users\Adam\.local-ai-hub`: HTTP 422 `repository_inventory_incomplete`, cause `time_limit`. One bounded native fallback, `rg --files -g preprocess_code_index.py`, found `src\local_ai_hub\preprocess_code_index.py`. This establishes a live inventory timeout on current root; it does not identify whether checkout size, Git inventory, or runtime load caused it. No source fix attempted: inventory files are already dirty/shared. |
| Binary artifact retrieval | Not verified; API returned budget rejection | `local_ai_artifact get` for existing image `art_400969d55ca9c96029855623` returned HTTP 413 `Reduce max_chars or increase max_response_tokens: artifact page exceeds response budget` (`req_50d7677f875e`); a smaller `max_chars=256` and larger `max_response_tokens=2400` still returned 413. Payload was not retrieved. Existing vision run remains route/schema evidence only. |
| Indexed repository search | Partial response, not acceptance evidence | `local_ai_repo search` request `req_2038b94be40f` returned 8 generic matches, `coverage_complete=false`, `has_more=true`; I stopped rather than widening that query. |

No product code changed in this continuation. `find_files` timeout and binary-artifact 413 need diagnosis; model-backed tests remain paused while scheduler lease is active. Goal stays active.

## Enabled capability matrix — current evidence

Capability flags below came from `local_ai_status` request `req_734fe57c49f1` (available=true; operational state reported `available`). “Partial” means tool route worked but quality or end-to-end semantics remain unproven. Model-backed work is currently withheld because scheduler PID 33404 owns an active GPU reservation; no reservation was released.

| Enabled capability | Practical evidence | Status / next boundary |
| --- | --- | --- |
| `search_summaries` | Live RAG search returned three relevant paths (`req_f2292c0a1c4b`). | Partial: retrieval worked; summary quality and route choice were not established. |
| `semantic_analysis` | No current live inference. | Blocked by active GPU reservation; Ollama model inventory exists (`ollama list` succeeded), but `active_model=null`. |
| `advisory_text` | No current live inference. | Blocked by active GPU reservation. |
| `repository_review` | Focused source test groups passed; live generic repository search returned incomplete coverage (`req_2038b94be40f`). | Partial: deterministic search works inconsistently under current root inventory timeout; semantic review untested. |
| `cross_file_design` | No current live inference. | Blocked by active GPU reservation. |
| `vision` | Prior live `vision` call returned structured JSON (`req_4d4f0484da25`). | Partial: route/schema passed; image judgment not independently validated; binary input artifact retrieval now returns 413. |
| `transcription` | No live audio transcription this run. | Blocked by active GPU reservation; no test audio sent. |
| `code_generation` | No current live generation. | Blocked by active GPU reservation. |
| `automation` | `about:blank` open denied `target_denied` (`req_1de6fdbc1cc2`); status denied `session_not_owned` (`req_428391ddefaa`). | Blocked by active config (`allowed_targets=[]`) and no owned session. |
| `reranking` | No query with independently observable reranking result. | Unverified; model-backed retrieval is paused by active GPU reservation. |
| `bounded_local_work` | No work submitted. | Not executed: no qualified closed scope/permission receipt; capability flag alone does not grant authorization. |
| `embedding_retrieval` | RAG search returned paths (`req_f2292c0a1c4b`). | Unverified: response did not identify embedding versus lexical retrieval. |
| `bounded_assistance` | No current live inference. | Blocked by active GPU reservation. |

## Fresh runtime log tail

Direct local API read `http://127.0.0.1:11435/api/logs/tail?limit=10`, request `242f66f28b794567963dd6799f9413b8`, returned 10 records, all WARNING. Tail includes preprocess `TimeoutError` at 00:55:31 and 01:32:20, plus `local_ai_hub invalid request payload path=/api/agent-state/tasks error=checkpoint fields are not canonical` at 02:12:31 from my rejected malformed checkpoint attempt. Corrected checkpoint then succeeded as Agent OS request `req_9d170d071bc7`. This ten-record slice has no ERROR; it does not establish that the wider log is clean. Current logs still contain warnings.

`ollama list` succeeded, showing locally installed models including `qwen3-vl:4b-instruct-q4_K_M`, `mimo-v2.6:9b-q4_K_M`, `qwen2.5-coder:14b-instruct-q4_K_M`, and others. Inventory confirms local model assets only, not active loading, performance, or output quality.

A targeted indexed search for the exact `repository_inventory_incomplete` code (`local_ai_repo search`, request `req_77899ab78134`) returned an unrelated `generator.py` snippet with `coverage_complete=false`; no source-level cause was established. The matching inventory implementation remains dirty/shared, so this run made no production edit there.

## Live checks — continued

| Area | Result | Evidence and limits |
| --- | --- | --- |
| Repository file metadata | Pass | `local_ai_repo file_info` request `req_c463fcf0cbad` found `src/local_ai_hub/preprocess_code_index.py` (245 lines, 13,812 bytes). |
| Repository file search | Query-shape dependent | Basename pattern on full root had timed out (`req_53555173b136`, HTTP 422 `repository_inventory_incomplete/time_limit`). Retrying with a fully qualified relative pattern and `limit=1` succeeded (`req_06f7479df608`), returning exact file. This narrows the failure; it does not prove broad searches work. |
| RAG workspace inventory | Pass, truncated page | `local_ai_rag list` request `req_1d977107be5f` returned 20 of 29 workspaces. Current Hub root is registered with 3,364 files / 224,955 chunks. Inventory is read-only and does not prove fresh indexing. |
| Artifact inventory and retrieval | List passes; content retrieval fails | `local_ai_artifact list` request `req_7fb58e5fcd3c` returned three items under a 1,200-token cap and marked result truncated. Two listed artifacts failed `get` with HTTP 500 `output_contract_violation` (`req_10bbbddb81fb`, `req_b715a043751b`); one failed `slice` with same class (`req_674d78014f04`). The existing image artifact still separately returns HTTP 413. MCP retrieval is confirmed broken for these current list items. |
| RAG backend selection | Degraded under GPU reservation | Query request `req_8b183545be84` used FTS5 lexical retrieval, reported `degraded=true` and `semantic_fallback_reason=gpu_reserved`; it did not prove embedding retrieval. |
| Artifact contract regression tests | Pass under Python 3.13 | `python -m pytest -q -o addopts='' tests/test_artifact_projection_contract.py tests/test_artifact_exact_paging_budget.py tests/unit/test_artifact_multi_slice.py` passed **36 tests** in 7.08 s. The bare `pytest` launcher used Python 3.11, rejected configured `-n --dist=loadfile`; with addopts cleared, that interpreter then failed 17 tests because `mcp_types` was `None`. Python 3.13 module invocation passed the same files. |
| Dashboard usage counters | High since-reset counts | Read-only desktop overview showed Used 370, Unused 139, Slow 213, Failing 197; slow/failing overlap and counts include manual reads. It showed no current-session telemetry samples. Not unique failed requests. |
| Fresh log-tail read | Same snapshot returned | Request `4367e8f767be49248b37964427543d74` returned same range `275438–276559` as prior tail: 10 WARNING, no ERROR in this slice. Tail still includes preprocess `TimeoutError` entries and prior checkpoint-format warning. Same range means no newer log lines were returned; wider cleanliness is unproven. |
| Diagnostics toggle | Blocked by desktop input permission | Dashboard state was readable, but clicking Diagnostics failed `GetCursorPos failed: Access is denied (0x80070005)`. The UI toggle was not changed; no caller-side debug override used. |

No production edit made: `operation_contracts.py` and `mcp_server.py` already have shared uncommitted changes (Hub `git_diff` requests `req_735407a877a2`, `req_d28bdb25ec39`). Focused artifact tests pass while live retrieval still fails, so source/runtime divergence or an artifact-specific payload remains unresolved. GPU reservation remains active under `hub-scheduler:33404`.

## Follow-up — active feature goal

The full-path `find_files` query succeeded on the same repository root (`req_06f7479df608`), so the earlier timeout is query-shape dependent; broad/basename search still needs diagnosis. Live artifact list succeeds in a bounded/truncated response, while current listed artifacts fail `get` and `slice` with output-contract violations. Focused source tests pass under Python 3.13 (36/36), but do not cover the live runtime mismatch.

Dashboard usage counters: Used 370, Unused 139, Slow 213, Failing 197. These are since-reset operation counts, slow/failing overlap, and manual reads count. There were no current-session telemetry samples. Detail Diagnostics remained inaccessible: after refreshing the app window, the click again failed `GetCursorPos failed: Access is denied (0x80070005)`; no setting changed.

Current exact GPU reservation check `req_0d86daf82fa1`: `hub-scheduler:33404`, state active, unexpired. Current Hub `git_status` `req_02602709eb7a`: master, 910 modified, 307 untracked, none staged. Goal remains active.

## Live model checks — 2026-12-19

| Area | Result | Evidence and limits |
| --- | --- | --- |
| Bounded assistance classification | Incorrect answer observed | `local_ai_task assist` request `req_7af581f1cda8` classified `17 × 19 = 323` as `incorrect`; correct result is `correct`. It used `qwen2.5-coder:3b`, 316 input / 32 output tokens, one physical call. This is a real quality failure on a basic arithmetic case. |
| Explicit model override | Restricted to configured targets | `assist` with installed `qwen3.5:9b-q4_K_M` returned HTTP 503 `assist_model_unavailable` (`req_0b84549ea7b7`) without sending a model request. The model was installed and later ran through `hardware_benchmark`; installing a model does not add it to the bounded-assist allowlist. |
| Hardware benchmark | Pass, quality text not returned | `hardware_benchmark` request `req_57b54d68f37e` ran `qwen3.5:9b-q4_K_M` through Ollama on RTX 5070 Ti: 152.66 tokens/s, TTFT 3,191.87 ms, 35 prompt tokens, 2 output tokens, peak sampled VRAM 8.40 GB, nominal pressure. Response omitted generated text, so no quality claim. |
| Bounded-assist regression tests | Pass, structural only | `python -m pytest -q -o addopts='' tests/test_bounded_assist.py`: 28 passed in 0.78 s. Source validates schema and source spans; tests do not establish semantic truth. |
| RAG semantic retrieval | Degraded | RAG query `req_5f7263d2211d` reported FTS5 lexical mode and `semantic_fallback_reason=gpu_reserved`; another query `req_22df01f8be90` returned `semantic_fallback_reason=deadline_exceeded`. Results were partial, not semantic acceptance evidence. |
| Recent runtime logs | Errors are older; warnings persist | Tail request `2dba327191d748b28e678addc5f559f9` returned 100 lines: 3 ERROR, 43 WARNING, 27 stack-trace continuation lines, 27 INFO. All three ERROR entries are dated 2026-12-18 22:40–23:36, before server PID 33404 started at 00:23:56. Warnings include repeated preprocess `TimeoutError` entries through 01:32:20 and the malformed checkpoint warning at 02:12:31. Counts are lines, not unique requests. |
| Current model resources | Active embedding reservation | Status `req_bd53706dfe9e` showed `qwen2.5-coder:3b`, `gpu_admission_state=available`, VRAM telemetry sampling. Reservation `req_bcda21794449` then showed active owner `embedding:33404:25828`; no action taken against it. |

Source inspection of `service_bounded_assist.py` shows default selection order `model_policy.fast_model`, `models.fast_code`, then `models.general`. The current high-profile capability document names `mimo-v2.6:9b-q4_K_M` as general/reasoning target, while the live assist request used `qwen2.5-coder:3b`. The source file has 199 additions and 47 deletions already present in the shared diff (`git_diff` request `req_c903ec8d25f2`); I did not alter it. This routing/quality issue needs owner-safe review and a live comparison after GPU resources clear.

## Follow-up — resumed feature checks, 2026-12-19

| Area | Result | Evidence and limits |
| --- | --- | --- |
| Hub/model readiness | Hub 8.2.1 online, Ollama online; no active model reported | `local_ai_status` request `req_77e8c744b2ba`: `degraded=false`, `active_model=null`, GPU admission available, nominal VRAM. A readiness result does not prove any inference feature. |
| Configured-model bounded assist | Failed at output boundary | Repeated the arithmetic classification using configured high-profile general model `mimo-v2.6:9b-q4_K_M`; request `req_6fe43a902772` exhausted its 64-token output budget (`model_output_truncated`, 422) before returning a label. One model call, 316 input / 64 output tokens. This is separate evidence from the prior wrong-label result on `qwen2.5-coder:3b`; neither establishes general accuracy. No retry. |
| Code completion | Caller timed out; result unknown | Initial strict-argument probe was rejected (`code` is not accepted; `prompt` is). Corrected `complete_code` request `req_c10c3b2c7715` returned `scheduler_caller_timeout`, `outcome_unknown=true`, `in_progress=true`. No poll or duplicate request; completion quality remains unverified. |
| Transcription fixture discovery | Index request timed out | `local_ai_repo search` request `req_6c8b1bbbb937` for fixture paths/API contract returned `deadline_exceeded`, `coverage_complete=false`, no results. As the Hub response did not authorize fallback, no native broad search was run; transcription remains untested. |
| GPU reservation | Scheduler reservation active after completion timeout | `gpu_reservation_status` request `req_78c6bc7d4041`: owner `hub-scheduler:33404`, state active, unexpired. Left untouched; no more inference/benchmark work while active. |
| Goal tracking | Still active | Agent OS task `local-ai-hub-feature-coverage-2026-12-18`, read request `req_bc1b7ae8f2c0`; no completion claim. |

New checks add two concrete live failures (assist output truncation and completion caller timeout) and one discovery timeout. No production source changed: relevant code paths remain shared/dirty. Practical coverage is incomplete; see the matrix and remaining verification list above.


Checkpoint `req_ce2a41937267` saved; task remains active.

## Follow-up — artifact source pagination, 2026-12-19

| Area | Result | Evidence and limits |
| --- | --- | --- |
| Exact source artifact route | Pages returned and continued against stable file revision | `local_ai_artifact(action="source")` read `src/local_ai_hub/external_tools.py` lines 900–930 in four bounded pages. All returned the same `file_sha256=579683344aece52d32eedc6dd9a31da9940a511d0304b862456c94f5939aa137`; offsets advanced 0 → 400 → 800 → 1200, with final page reaching line 930 and `next_offset=null`. This practically verifies source pagination and hash pinning. |
| Source completion flags | Ambiguous | Even on the final page (`line_end=930`, `next_offset=null`), response said `complete=false`, `partial=true`. It may describe whole-file coverage rather than requested-range completion; exact contract needs confirmation. No source was edited. |
| GPU admission | Active scheduler reservation | Latest check `req_a667cf95c999`: `hub-scheduler:33404`, active and unexpired. No model or benchmark call made. |

| Area | Result | Evidence and limits |
| --- | --- | --- |
| Single-page source control | Complete | The same pinned revision, exact line 908 only (`local_ai_artifact source`, `expected_file_sha256` supplied), returned `complete=true`, `partial` absent, `truncated=false`. This confirms the false completion flags are specific to offset-paginated responses in this observation. |
| Handler localization | Inconclusive | `local_ai_repo search` request `req_bee63a654793` returned unrelated docs and `coverage.complete=false`; `code_index` request `req_6a8fdd059cff` returned unrelated symbols and `total_matches=0`. No native broad search or code change. The source-pagination completion inconsistency remains to diagnose. |

## Follow-up — transcription input contract, 2026-12-19

| Area | Result | Evidence and limits |
| --- | --- | --- |
| Transcription MCP argument | `candidate` maps to the audio path | `local_ai_task(action="transcribe")` with no candidate defaulted `audio_path` to the repository root and returned `audio_not_regular_file` (`req_fd0d424b3a4e`). Passing `source` was correctly rejected by the strict action contract. With `candidate="C:\\__local_ai_hub_missing_audio_fixture__.wav"` and `language="en"`, the server returned `audio_not_found` and echoed that exact path (`req_454547bfebb4`). This verifies routing and failure handling without sending audio to inference. |
| Automatic language detection | Public-task behavior differs from service-level support | MCP `language="auto"` was rejected as not an explicit identifier before audio validation. Existing focused tests demonstrate `LocalAIServices.transcribe` accepts `auto` internally (`tests/test_missing_and_high_value_features.py`, lines 330–370), while `tests/test_agent_ergonomics.py`, lines 955–990, deliberately maps `candidate` and rejects `audio_path`/`path`/`file` aliases. Whether public `auto` is an intentional restriction or a user-visible gap still needs product contract review. |
| Whisper model download safety | Fail-closed cache policy confirmed in source | `whisper_execution.transcribe_bounded` calls `locate_whisper_model_for_worker`; `whisper_policy.prepare_whisper_model` defaults `allow_downloads=False` and requires an official-hash cache hit. No model was pulled. |
| Practical transcription quality | Initially not run; superseded below | At time of the prior entry, no audio decode had occurred. A controlled English WAV was decoded successfully in request `req_c8089898dde3` (details below). Natural recordings and broader quality remain unverified. |

Correction to prior note: fixture search timed out, but the live task schema did expose audio input through `candidate`; this turn verified its path mapping with an intentionally missing fixture. No schema defect is claimed from the earlier no-argument request.

## Live transcription run — 2026-12-19

| Area | Result | Evidence and limits |
| --- | --- | --- |
| Live transcription decode | Pass on a controlled spoken fixture | Created a temporary 16 kHz, mono PCM WAV with Windows SAPI saying “The meeting starts at nine.” and called `local_ai_task transcribe` with `candidate`, `language="en"`, and local model `base`. Request `req_c8089898dde3` returned `success=true`, text “The meeting starts at 9.” This verifies an end-to-end decode and numeric normalization for this short English fixture; it does not establish accuracy on natural recordings, other languages, noise, or accents. Whisper policy requires a verified cache hit and defaults downloads off; no model download occurred. The temporary WAV was deleted after the call. |
| Post-decode GPU state | Scheduler reservation active | `gpu_reservation_status` request `req_913a29fbe4d2`: owner `hub-scheduler:33404`, active, unexpired. Left untouched. |

## Follow-up — live artifact list contract, 2026-12-19

| Area | Result | Evidence and limits |
| --- | --- | --- |
| MCP artifact list | Fails again at declared output variant | Fresh `local_ai_artifact(action="list")` request `req_c252c162e65d` returned HTTP 500 `output_contract_violation`, terminal and non-retryable. |
| Underlying artifact-list API | Pass | After the explicit terminal MCP failure, bounded native fallback `POST http://127.0.0.1:11435/api/artifact/list` returned `success=true` with response keys `artifacts` and `request_id`. This isolates failure to the MCP projection/schema boundary; it does not identify the mismatched field. OpenAPI fallback path `/openapi.json` returned terminal 404 and was not retried. |
| Current goal state | Active | `task_get` request `req_110972e67e6d` reports active. |


## Follow-up — artifact output cross-layer check, 2026-12-19

| Area | Result | Evidence and limits |
| --- | --- | --- |
| Live HTTP artifact payload | Matches declared list shape | Fresh bounded fallback reads returned 20 artifacts; all share the required keys and types (`artifact_id:string`, `kind:string`, `size_bytes:integer`, `created_at:number`, `mime_type:string`), with no null required fields. |
| Current-checkout projection | Passes locally | Python 3.13 replayed the exact `limit=20` request through `compact_result`, `_agent_output`, and `validate_operation_output`; validation error `null`, 20 artifacts retained. |
| Focused source tests | Pass | `py -3.13 -m pytest -q -o addopts='' tests/test_artifact_projection_contract.py tests/test_mcp_contract_dispatch.py`: 34 passed in 7.84 s. |
| MCP versus checkout | Contradiction remains | Live MCP list still fails `output_contract_violation` (`req_c252c162e65d`) while the direct API payload, current-checkout projection, validator, and focused tests pass. Root cause likely lies in the live MCP process/schema version or another host boundary; not yet isolated. Source files are shared/dirty, so no production edits made. |

Checkpoint `req_29244da9c49d` saved; goal remains active.

## Follow-up — RAG inventory and search, 2026-12-19

| Area | Result | Evidence and limits |
| --- | --- | --- |
| RAG workspace inventory | Pass, truncated page | `local_ai_rag list` request `req_cd107cb10906`: 20 of 29 workspaces returned. The current `.local-ai-hub` root is registered and available, with 3,366 files / 225,239 chunks. Counts differ from the earlier snapshot and are time-sensitive. |
| Semantic RAG search | Failed at reranker deadline | Search request `req_257cf2ac7129` returned 504 `deadline_exceeded`, `component_status.reranker=deadline_exceeded`, zero results, no fallback. At the time, reservation status was free (`req_a4d0e6ffd460`), while Hub status showed `gpu_admission_state=background_lease`; no identical search retry. |
| Request-bound log evidence | No matching entry in sampled tail | Read-only `/api/logs/tail?limit=100` returned 100 lines, range 266191–280429. Filtering serialized lines for request `req_257cf2ac7129`, `reranker`, and `deadline_exceeded` found no match. This does not prove wider logs are clean; current log tail does not correlate this failure. |


## Follow-up — RAG fallback and bounded-assist output, 2026-12-19

| Area | Result | Evidence and limits |
| --- | --- | --- |
| RAG without reranker | Retrieval returned three candidates | After MCP search timeout (`req_257cf2ac7129`, terminal), native fallback to `/api/rag/search` with `use_reranker=false`, same query, and `top_k=3` returned `success=true`, 3 results, `reranked=false`, `fallback=source_read_uncertain`, `degraded=true`, and `fully_indexed=true`. Result paths/snippets were not retained, so relevance remains unjudged. |
| RAG without reranker, distinct query | Client timeout | A separate direct query with `use_reranker=false`, `top_k=3`, and a 15 s client bound timed out (`HttpClient.Timeout`); no response or request ID returned. No retry. Subsequent reservation check `req_d238e1148f9e` was free; fresh log tail stayed at range 277586–280429 with no RAG/embedding/reranker/timeout matches. |
| Bounded assist output contract | No label returned | A 16-token limit was rejected before send (`max_tokens must be between 64 and 512`). Retrying with 64 tokens and explicit label-only instruction still truncated exactly at 64 (`req_ebd3437ada8b`). With 128 tokens, request `req_777b51878eee` returned `success=true, advisory_only=true` but no `correct`/`incorrect` label. Thus arithmetic correctness remains unverified and the MCP response is not actionable for this case. |
| Current resource state | GPU reservation free | Latest `gpu_reservation_status` request `req_a1144b3b1eca`: no reservation; no resource action taken. |

Source inspection shows the RAG MCP adapter enables reranking when `FEATURES.reranking_enabled` is true. Disabling only that optional stage allowed one query to return candidates; another still exceeded 15 s. `mcp_tools_rag.py`, `rag_search.py`, `rag_retrieval.py`, and `reranker.py` already contain shared uncommitted changes, so no overlapping edit was made.
Checkpoint `req_b4bcd230a4b0` saved; goal remains active.

## Follow-up — live MCP artifact-list mismatch and runtime, 2026-12-19

| Area | Result | Evidence and limits |
| --- | --- | --- |
| Live MCP artifact list | Still fails output validation | Fresh call `req_9cd30052c961` returned HTTP 500: `MCP output contract failed: result does not match a declared output variant for action='list'` (terminal, non-retryable). |
| API payload and current projection | Pass | After terminal MCP failure, bounded `POST /api/artifact/list` returned 20 records. Required field types/non-null checks passed. Python 3.13 replay through the current checkout's `mcp_response_compact._compact`, `_agent_output(..., retain_internal_metadata=True)`, and `validate_operation_output` retained all 20; `validation_error=null`. |
| Runtime process discovery | MCP host not located | Existing process inspection found Hub HTTP server PIDs 33404 and 30812 plus worker PID 13704; no Python MCP host command line matching `mcp|local_ai_hub|local-ai-hub`. This does not identify which process serves the live MCP tool, so no restart or production edit was justified by this evidence. |
| Fresh readiness | Hub operational; telemetry sample pending | `local_ai_status` request `req_211851ecba0a`: Hub 8.2.1, Ollama online, Mimo active, `degraded=false`, GPU admission available, VRAM nominal; telemetry was stale with `sample_pending`. |

Live MCP and current-checkout output validation still disagree. Root cause and live-host version remain unconfirmed; shared source files remain untouched.

## Follow-up — semantic diagnosis budget failure, 2026-12-19

| Area | Result | Evidence and limits |
| --- | --- | --- |
| Live semantic reasoning | Failed with a tight explicit execution budget | `local_ai_task(action="reason")`, request `req_fc9f55f31f25`, returned HTTP 500 `execution budget exhausted: model_calls`, `execution_budget_exceeded`, `terminal=true`, `retryable=false`, `outcome_unknown=true`, `job_id=34`. Execution ledger reports `model_calls=1`, `physical_calls=1`, `output_tokens=192`, `retries=0`. No identical retry or job retrieval was made. This shows the requested reason result was not delivered; whether output-length accounting or another post-call gate caused the error remains unresolved. |
| Current runtime state | Hub inference available; scheduler fence free | Fresh `local_ai_status` request `req_211851ecba0a` reported active Mimo and available admission. `gpu_reservation_status` request `req_7f48d93db3cf` reported `state=free`; no reservation changed. |
| Diagnostic source lookup | Incomplete | Indexed `test_matrix` call failed on invalid phase (terminal, no request ID returned); bounded native report lookup identified current open areas. A follow-up indexed `search` call was also rejected because `mode` is invalid for that action; one bounded native `rg` lookup found budget code in `request_budget.py` and `task_qualification.py`. No code change or root-cause claim. |

Checkpoint: live MCP artifact-list mismatch reproduced, RAG search intermittently timed out, bounded-assist output was unusable, and live semantic reasoning did not deliver under the explicit 192-token budget. Feature coverage remains incomplete; goal stays active.

## Follow-up — model output limits and retained GPU fence, 2026-12-19

| Area | Result | Evidence and limits |
| --- | --- | --- |
| Small semantic reason probe | No result delivered | `local_ai_task(action="reason")`, request `req_1a7ed62819c6`, hit `execution_budget_exceeded` for `output_tokens` at exactly 128 output tokens (`physical_calls=1`, `model_calls=1`, `retry_count=0`, `outcome_unknown=true`). This is a separate short acceptance probe; no inference result to judge. |
| Follow-on inference admission | Denied while previous outcome unresolved | A distinct `reason` probe with larger output allowance was rejected before execution: `gpu_outcome_unknown`, request `req_1d0c5f3ea31c`, `retryable=false`. Reservation status `req_98f9ab5b7e7b` shows active, unexpired owner `hub-scheduler:33404`, generation `7596dadb32c94704a5f68f9bfd744dab`. No release or restart attempted. |
| Semantic review | Truncated, no usable review | `local_ai_task(action="review")`, request `req_f681fae4ac1a`, returned `model_output_truncated` at 192 tokens with incomplete JSON. Its partial text began an unsupported-claim finding but was cut before a complete, actionable result. No same-request retry. |
| Lifecycle checkpoint | Not saved this turn | `task_checkpoint` schema rejected the attempted checkpoint object because required `affected_paths` was missing; report remains the durable evidence log. Existing goal/task remains active. |

**Done:** recorded fresh artifact, RAG, assist, semantic-call, and GPU-fence evidence. **Next:** continue non-inference feature probes; diagnose live MCP host/schema boundary; fix only after identifying active owner and runtime. **Blocked:** model-backed probes until scheduler clears its retained reservation; do not release it manually.

## Follow-up — repository profile and code-index route, 2026-12-19

| Area | Result | Evidence and limits |
| --- | --- | --- |
| Repository profile | Pass | `local_ai_repo(action="profile")`, request `req_6c80863b3f64`, returned the registered root, language counts, manifests, available tools, and validation command inventory. This verifies profile projection only; it does not execute the listed commands. |
| Focused code-index action | Request rejected before execution | `local_ai_repo(action="code_index")` with `path` returned terminal HTTP 400 because `path` is invalid for this action; no request ID was returned. One bounded native fallback enumerated top-level declarations in `src/local_ai_hub/mcp_tools_artifact.py`; no code-index result is claimed. |
| Goal tracking | Still active; checkpoint not accepted this turn | Goal remains active. Two checkpoint requests were rejected by action validation (first missing object form, then missing `blockers` field); neither is a saved checkpoint. `VALIDATION.md` remains the current append-only evidence record. |

No product source changes in this continuation. Further model-backed tests stay paused while reservation generation `7596dadb32c94704a5f68f9bfd744dab` remains active under scheduler PID 33404. No restart target for the live MCP host has been identified.

## Follow-up — current status, feature matrix, and task binding, 2026-12-19

| Area | Result | Evidence and limits |
| --- | --- | --- |
| Current runtime | Inference unavailable; scheduler lease still active | `local_ai_status` request `req_4d54df33b83a`: Hub 8.2.1 online, `active_model=null`, `degraded=false`, `gpu_admission_state=background_lease`; VRAM telemetry is fresh/nominal. `gpu_reservation_status` request `req_648e50c657a9`: active, unexpired lease owner `hub-scheduler:33404`, generation `09304e06816243f796d05eb449fd6bb3`. No release attempted. |
| Repository profile | Pass | `local_ai_repo(action="profile")`, request `req_6c80863b3f64`, returned languages, manifests, tools, and validation command inventory. This is inventory output, not proof those commands pass. |
| Repository test matrix | Incomplete inventory only | `local_ai_repo(action="test_matrix")`, request `req_3c43c3773c17`, returned 40 test-file entries and `run_all_command=python -m pytest`, but `scan_complete=false`, truncated, and warnings `test_case_result_limit_reached`, `test_case_scan_incomplete`, `test_file_enumeration_limit_reached`. No tests were executed by this action. |
| Repository code-index action | Not verified | `code_index` request was rejected because `path` is not accepted. The one bounded native fallback found the artifact module declaration; no code-index result is claimed. |
| Repository schema-inspection action | Not verified | `schema_inspect` request was rejected because `query` is not accepted. One bounded native fallback read the exact MCP artifact entry point; no schema-inspection result is claimed. |
| Scoped project memory | No matching record | `memory_find` request `req_69e2610a7027` returned an empty record list. |
| Agent OS task | Active but stale; checkpoint not updated | `task_get` request `req_9422b1e7f969` reports active task with `stale=true`, heartbeat expired, checkpoint revision `861e616e…`, binding revision `b44faf2f…`. Correctly shaped checkpoint attempt was rejected: `expected_root and expected_criteria require expected_binding` (`req_4f1ec2b0dd72`). No checkpoint mutation occurred. |

No product source changes. The tool status capability flags still report operational state `available` while runtime has no active model and inference admission is fenced; treat status flags as configuration/readiness evidence, not proof of working inference. Goal remains active.

## Follow-up — task heartbeat and strict action arguments, 2026-12-19

| Area | Result | Evidence and limits |
| --- | --- | --- |
| Active task heartbeat | Accepted | `task_heartbeat` request `req_8c9fc91ccd8b` succeeded for the existing feature-coverage task; subsequent minimal `task_get` request `req_1b0d95f9d49d` confirms status remains active. The minimal projection omits stale/heartbeat fields, so expiry clearance is not claimed. |
| Repository search action | Rejected before search | `local_ai_repo(action="search")` rejected `search_mode="fast"` with terminal HTTP 400; valid values are `lexical`, `rag`, `hybrid`. One bounded native fallback located checkpoint schema fields. No indexed search result is claimed. |

Checkpoint content remains unchanged; the task is active and heartbeated. Goal remains active.

## Follow-up — bounded artifact source pagination, 2026-12-19

`local_ai_artifact(action="source")` on the exact current-checkout file `src/local_ai_hub/mcp_tools_coord.py`, lines 232–275, returned a SHA-256-bound partial slice with `next_offset=600`; the continuation accepted the same root/path/range/hash and advanced to `next_offset=1200`. A narrower call over lines 240–270 likewise returned a bounded partial slice. This practically verifies source-slice paging and file identity continuity, but not a full-file read. No file was edited. Task heartbeat `req_8c9fc91ccd8b` succeeded; checkpoint remains unchanged.

## Follow-up — live repository search, code index, and dashboard access, 2026-12-19

| Area | Result | Evidence and limits |
| --- | --- | --- |
| Live `find_files` | Timed out on the registered root | Fresh MCP request `req_8e02102e62c6`, exact pattern `mcp_tools_artifact.py`: terminal 422 `repository_inventory_incomplete`, reason `time_limit`. No retry. |
| Current-checkout `find_files` | Passes for the same exact root and pattern | Bounded Python 3.13 smoke invocation of `RepositoryTools.find_files` returned `src/local_ai_hub/mcp_tools_artifact.py` in 0.428 s with a 3 s timeout. Direct `git ls-files -co --exclude-standard` enumerated 7,696 paths in 95.8 ms. The failure appears specific to the live service's inventory execution/state, not the file pattern alone. |
| Runtime inventory settings | Match current default limits | Redacted `/api/config` reads returned `git_files_timeout_seconds=3.0`, cache TTL 3.0 s, `prefer_git_files=true`, `max_files=8000`, and Python fallback max 8000. No secrets printed. |
| Focused `find_files` tests | Pass | `py -3.13 -m pytest -q -o addopts='' tests/test_repo_tools.py::test_find_files_git_inventory_prefilters_pattern tests/test_repo_tools.py::test_find_files_fails_closed_when_inventory_is_incomplete tests/unit/test_find_files_freshness.py`: 11 passed in 6.71 s. These validate current-checkout behavior, not the live server process. |
| Code-index/declaration coverage | Production declaration missing from indexed symbols | `code_index` queries for `mcp_tools_artifact.py` and `local_ai_artifact` returned results but omitted `src/local_ai_hub/mcp_tools_artifact.py`. Exact `declaration` query for `RepoToolsFilesMixin.find_files` returned 404 `declaration_not_found`, `coverage.complete=false`; generic `find_files` declaration resolved to a test function instead. Bounded source access confirms the production function exists. Index completeness is therefore unproven for this path. |
| Diagnostics dashboard | Toggle unchanged; UI input blocked | Native Local AI Hub window showed the Diagnostics navigation control. UI click and keyboard input both failed before action with `GetCursorPos failed: Access is denied`; fresh AX state remained on Overview. A focused Chrome open of `http://127.0.0.1:11435/` returned `Route not found` 404 and was closed. No dashboard setting changed. |
| Current runtime | Inference remains fenced | Fresh status `req_491767f22f1a`: Hub online, `active_model=null`, `background_lease`, nominal fresh VRAM telemetry. Reservation `req_23839a79e9b3` remains active under scheduler PID 33404; untouched. |

The repository file tools pass focused local tests, while live inventory and code-index coverage remain incomplete. Their implementations are already dirty/shared; no overlapping source edit made. Goal remains active.

## Follow-up — exact-config local versus live repository route, 2026-12-19

| Area | Result | Evidence and limits |
| --- | --- | --- |
| Local module versus installed package | Same implementation for the failing route | Hub process tree uses `.venv` Python (`PID 30812`, child `33404`). `.venv` imports from `.venv/Lib/site-packages/local_ai_hub`; source and installed SHA-256 values match for `repo_tools_files.py` and `repo_tools_inventory.py`. This rules out stale copies of these two files, not process-local cache or adapter behavior. |
| Exact-config direct helper replay | Pass | A fresh `.venv` process read only `/api/config`'s `search` section and ran the installed `RepositoryTools.find_files` with the exact current root/pattern/config. Result: `success=true`, one expected path, 0.555 s; effective `git_files_timeout_seconds=3.0`, `prefer_git_files=true`, `max_files=8000`. |
| Live-versus-local discrepancy | Still unexplained | Live MCP call `req_8e02102e62c6` returned `repository_inventory_incomplete/time_limit` for the same query. Local package/config reproduce successfully. The process-local inventory cache/cooldown and the HTTP adapter remain candidate causes; no cause proven. |
| Code-index completeness | Gap confirmed | Current source contains `RepoToolsFilesMixin.find_files` in `repo_tools_files.py`, but exact indexed declaration lookup returned `declaration_not_found` with `coverage.complete=false`; generic lookup selected a test function. |
| Dashboard diagnostics | Still cannot toggle through UI | CUA observed Diagnostics in the native app, but input failed with Windows `GetCursorPos` access denied. No config/API toggle was used. |

No product source edit. Focused local tests pass, but the live route still fails and exact root cause is open. The active scheduler reservation remains untouched.

## Follow-up — exact-config replay, schema-inspection failure, and checkpoint, 2026-12-19

| Area | Result | Evidence and limits |
| --- | --- | --- |
| Exact-config repo helper | Pass again | Fresh `.venv` replay used live `/api/config` search settings and returned the expected `mcp_tools_artifact.py` path in 0.555 s. Installed and checkout files match by SHA-256 for `repo_tools_files.py` and `repo_tools_inventory.py`. This narrows the live `find_files` failure to process-local state, HTTP path, or concurrency; exact cause remains unproven. |
| Schema inspection | Runtime failure; no retry | Corrected `local_ai_repo(action="schema_inspect", path="src/local_ai_hub/mcp_tools_artifact.py")` returned HTTP 500 `database inspection failed: file is not a database`, `retryable=true`, `terminal=false` (`req_bebc60a29e05`). No identical retry or native fallback. |
| Agent OS checkpoint | Saved and verified | `task_checkpoint` request `req_e58be73c64fe` succeeded. Follow-up `task_get` request `req_419245000764` confirmed active task, fresh heartbeat (`stale=false`), new checkpoint revision `14b830efc7dfbf1fff7f5a7fb80c0a2f4502073acf21138052529facda480180`, and current findings/next action. |

No product source changes. The live repo endpoint and schema-inspection route now have concrete failures; exact-config helper and focused local tests pass. Scheduler-owned GPU reservation remains active and untouched; goal remains active.

## Follow-up — schema inspection error fix and inference probe, 2026-12-19

| Area | Result | Evidence and limits |
| --- | --- | --- |
| Valid SQLite schema inspection | Pass | A generated SQLite probe with one table and index, stored under ignored `.pytest_cache`, was read through live `local_ai_repo schema_inspect` (`req_25cce94dd17f`): one table, expected columns and index. Probe was removed. |
| Invalid SQLite input classification | Fixed in checkout; regression verified | Passing a Python source path as `schema_inspect.path` produced HTTP 500 `file is not a database` (`req_bebc60a29e05`). Added terminal 400 `invalid_sqlite_database` handling for SQLite `NOTADB`/`CORRUPT` codes and a focused regression test. `py -3.13 -m pytest -q -o addopts='' tests/test_schema_inspect_error_classification.py tests/test_http_service_response_status.py::test_schema_inspect_reports_not_found_status_for_missing_database tests/test_new_capabilities_and_hardening.py::test_10_sqlite_schema_inspect_and_explain`: 3 passed in 2.29 s. This fix is source-only; installed `.venv` copy still has the old file hash, so live activation remains pending. |
| Semantic reasoning | Pass on a short known-answer probe | With active `qwen2.5-coder:3b`, `local_ai_task reason` answered `NO` correctly for whether synthetic cases validate real-world quality (`req_cca2c7988549`). This does not establish broad semantic quality. |
| Bounded assist source tests | Pass | `py -3.13 -m pytest -q -o addopts='' tests/test_bounded_assist.py`: 28 passed in 0.51 s against current checkout. |
| Bounded assist live classification | Output abstained; runtime source differs | Live classify returned `success=true`, `result.abstained=true`, `reason=insufficient_evidence` for clear 95%-full disk/no-space text (`req_d5a010f2f7c1`). Checkout and installed `service_bounded_assist.py` hashes differ; therefore this live response tested the installed runtime, not the current modified source. No package install/restart performed. |
| Current runtime fence | Active; preserved | Fresh status `req_a236ac0284d8`: Hub online, `active_model=null`, `background_lease`; reservation `req_1898009020c6` active under scheduler PID 33404. No restart or reservation release. |

The schema inspection fix and focused tests are recorded in the existing dirty worktree. Live rollout and the modified assist source still need safe runtime activation/verification. Goal remains active.

Agent OS checkpoint `req_34206810dbc4` was saved and verified by `task_get` request `req_5ce1e0ee1f68`; task remains active and fresh, checkpoint revision `8de85a67a9d259bc43356d1541c6dd4b981469852a6a88caa96fbd597839e561`.

## Correction — code-index coverage, 2026-12-19

Fresh `local_ai_repo(action="preprocess_status")` request `req_9ccf57400e39` shows `.local-ai-hub` project has full FTS coverage (3,627/3,627) but only 313/3,627 demand-indexed code files; `code_index_coverage.complete=false`, status `queued`, `waiting_reason="Queued for worker execution"`. Therefore the earlier code-index `declaration_not_found` is an honest incomplete-coverage result, not proof that the index implementation is defective. Production source existence is confirmed; declaration retrieval remains unverified until background indexing progresses. Did not poll, force-refresh, or duplicate preprocessing.

## Follow-up — unverified direct health-route probe, 2026-12-19

A read-only GET to the guessed `http://127.0.0.1:11435/api/health` returned terminal HTTP 404 `not found` (`c98d0c7d4c5141f8a59cb65c533258cd`). This path was not discovered from the API contract, so it is not counted as a Hub health defect. The same script's log-tail and telemetry projections assumed the wrong response fields and produced null summaries; those two reads are not counted as verified. `local_ai_status` remains the confirmed readiness check.

## Follow-up — CLI entry point smoke, 2026-12-19

`py -3.13 -m local_ai_hub --help` exited 0 and displayed the command parser, service/generation modes, config/output options, and Caveman staging options. This verifies CLI entry-point startup and help rendering only; it does not exercise service startup or artifact generation.

## Follow-up — artifact MCP and plan-list pagination, 2026-12-19

| Area | Result | Evidence and limits |
| --- | --- | --- |
| Artifact MCP list | Pass; bounded page | `local_ai_artifact list` request `req_28ab32994398` returned five recent artifacts and `truncated=true`. This verifies list response shape, not complete inventory. |
| Artifact MCP get | Pass; partial page with continuation | New `delegate:review` artifact `art_f53e6b5cc35638975aadf856` returned text and `next_offset=225` (`req_da7d74f321d4`); continuation at offset 225 returned `next_offset=450` (`req_51271d011895`). |
| Artifact MCP slice | Pass; partial page | Same artifact slice at offset 450 returned content and `next_offset=600` (`req_5eeef8fe08ec`). These current calls pass; earlier failures on different artifacts remain unresolved and may be artifact-specific. |
| Agent OS plan listing | First page passes; page continuation budget-rejected | `plan_list` scoped to this root returned one active plan in a partial page (`req_39682518e766`). Continuation request at offset 1/limit 1 with a 400-token cap returned terminal `A complete plan entry exceeds the response budget` (request ID omitted from returned error projection); no retry and no plan mutation. The active plan is unrelated to this feature-coverage goal. |
| Feature-task checkpoint | Update not saved | `task_checkpoint` was rejected before mutation because required `root` was omitted. The previous checkpoint remains authoritative; no task storage was edited natively. |

## Follow-up — live log and two-day telemetry API, 2026-12-19

| Area | Result | Evidence and limits |
| --- | --- | --- |
| Operational log-tail endpoint | Pass; returns bounded log lines | `GET /api/logs/tail?limit=8` returned HTTP 200, source `hub`, range 279303–280429 (`197cb6a822364bd099940a32dbac7c01`). A wider 20-line read returned HTTP 200, range 277586–280429 (`cf011b80c80b49128637baf6987c3e4e`). The tail includes an ERROR for `POST /api/agent-state/tasks`, request `req_762f1cdf6c8d`, `error_type=RepoPlanValidationError`, with frames ending at `repo_project_tasks.py:validate_project_task_payload`. It coincides with malformed checkpoint input in this session; it is not evidence of an unrelated production request failure. |
| Telemetry report endpoint | Pass; response is large and multi-scope | `GET /api/telemetry/report?days=2` returned HTTP 200, report request `fb93003ceee74dc5b61dc70409b61668`, generated 2026-12-19 04:06:20 +01:00. Window summary: 728 events. Active process session PID 33404: 9,309 events, 208 failures, `tokens_saved=-646290`. A separate `decision_grade` section reports 100,033 events, 2,992 failures, 0 receipts, 97,168 terminal and 73 retryable outcomes. These counters have different scopes and are not combined. Full payload was too large for the command output; this entry preserves only visible fields. |
| Checkpoint validation contract | No checkpoint mutation | First attempt omitted required top-level `root`; corrected attempt was rejected because nested checkpoint lacked `evidence_ids`. Both returned terminal 400; no checkpoint update confirmed. The generic MCP schema does not expose this nested requirement. No further retry or native task-store write. |

The runtime log contains an ERROR tied to invalid checkpoint input from this session. Telemetry also reports negative token savings and substantial failure counts; attribution and measurement scope need further verification before claiming an operational defect or savings total.

`task_get` request `req_28b3482dba05` after the rejected checkpoint inputs still reports this feature-coverage task as `active`. The minimal projection omits checkpoint revision, so revision-level no-change is not independently asserted.

## Follow-up — plan retrieval and import-resolution validation, 2026-12-19

| Area | Result | Evidence and limits |
| --- | --- | --- |
| Plan detail | Pass; bounded summary | `plan_get` for the one root-scoped plan returned an active plan summary and reported its only task as blocked. This is an unrelated plan and was not changed. |
| Plan board view | Response-budget failure | Exact-task query returned a terminal `max_response_tokens too small` response at a 900-token cap (`req_aeaf24f330eb`), with truncated identifiers. Per budget policy, did not repeat with a larger cap. Exact source was fetched through the bounded artifact source route; no edit. |
| `resolve_imports` MCP route | Call rejected before action | `local_ai_repo action=resolve_imports` was incorrectly supplied `path`; Hub returned terminal 400 and declared `query` required. No same-action retry. |
| Import-resolution source fallback | Focused tests pass | `py -3.13 -m pytest -q -o addopts='' tests/unit/test_resolve_imports_export_validation.py`: 12 passed in 0.55 s. `py -3.13 -m pytest -q -o addopts='' tests/test_php_js_ts_support.py::test_php_and_ts_import_resolution`: 1 passed in 5.41 s. These validate checkout behavior, not the live MCP route. |


## Correction — generated configuration and Agent OS checkpoint, 2026-12-19

| Area | Result | Evidence and limits |
| --- | --- | --- |
| CLI configuration generation | Pass | `py -3.13 -m local_ai_hub --generate --output-dir <temp>` exited 0 and generated 21 files (6 skill, 3 instruction, 2 MCP, 8 schema, 1 generation, 1 activation) under `C:\Users\Adam\AppData\Local\Temp\local-ai-hub-generate-smoke-bad4fa9317ed49e1aa1d410b90b343c2`. All 11 generated JSON files parsed successfully. Output remains outside the repository. |
| Checkpoint schema | Confirmed from generated `local_ai_coord.json` | `task_checkpoint` requires nested `phase`, `next_action`, `affected_paths`, `evidence_ids`, `blockers`, and `state_data`. Previous rejected calls omitted required fields; they did not reveal a product defect. |
| Agent OS checkpoint | Saved and verified | Correctly shaped minimal `task_checkpoint` request `req_1e76a331e7dc` succeeded. Follow-up `task_get` request `req_057c7913c368` confirms active task and new checkpoint revision `17ec989d4e7c0ea66f5dcfc1eef0c28cfe04fbcb6c03a3b3b317c174ff64ec62`. The minimal checkpoint records no formal evidence IDs; detailed run evidence remains in this file. |


## Defect fix — Python `src` package imports, 2026-12-19

| Check | Result | Evidence and limits |
| --- | --- | --- |
| Live defect reproduction | Confirmed | `resolve_imports` request `req_7c10a79275e4` suggested `from src.local_ai_hub.repo_knowledge import RepoKnowledgeStore` for a project whose `pyproject.toml` maps setuptools package root to `src`. Importing both that path and `local_ai_hub.repo_knowledge` loaded the same physical file but produced distinct class objects (`is False`). |
| Regression test before fix | Failed as expected | New test required `from demo_pkg.module import Existing`; pre-fix resolver returned `from src.demo_pkg.module import Existing`. |
| Fix | Applied in checkout | Resolver now reads only a root-contained, non-reparse-point `pyproject.toml` within a 256 KiB cap, honors `[tool.setuptools].package-dir[""]`, and strips that configured module root when formatting Python imports. Other language formatting and repositories without that declaration retain prior behavior. |
| Focused verification | Pass | `py -3.13 -m pytest -q -o addopts='' tests/unit/test_resolve_imports_export_validation.py tests/test_php_js_ts_support.py::test_php_and_ts_import_resolution`: 14 passed in 5.93 s. The regression alone passed after fix; it failed before fix. |
| Indexed invariants | Pass | `local_ai_repo code_invariants` reported zero violations for `import_statements.py` (`req_cf2c5e9f0682`) and `deterministic_security.py` (`req_1a7e3f9f68cc`). `review_diff` accepted a focused request (`req_ce0ce33bfa7f`), but minimal output omitted findings; no semantic-review pass is claimed. |
| Runtime activation | Pending | Current runtime still reports `active_model=null`, `gpu_admission_state=preparing_model` (`req_07b52a9d1bb3`). The live MCP route has not been re-run against this source change. |


Agent OS checkpoint update request `req_daf9fd91bcee` succeeded. Follow-up `task_get` request `req_cdc8d9c8c7f0` confirms task remains active at checkpoint revision `3756cc0cea20d8c26b7b275676461cd4b0295df36db2cc21c6704f6a52bdd238`.

## Follow-up — live API-spec route, 2026-12-19

`local_ai_repo(action="api_spec")` returned `success=true`, `total_endpoints=193`, and a bounded five-endpoint page with `paths_omitted=true` and `truncated=true`. The supplied query `/api/resolve_imports` is mapped by `mcp_tools_repo.py` to `framework`, not to a path filter; this call therefore verifies the route's bounded inventory response, not endpoint filtering. Source inspection found `framework` only in the `extract_api_spec` signature, so framework-specific selection remains an unverified contract gap; no behavior change made without a defined selection contract.

## Correction — `api_spec.framework` is ignored, 2026-12-19

The API-spec `framework` argument is accepted and forwarded by the MCP adapter but unused by `extract_api_spec` beyond its function signature. Practical fixture calls with `framework=None`, `fastapi`, and `express` all returned the same Python and JavaScript endpoints. The live `api_spec` call likewise returned 193 endpoints for both `query="/api/resolve_imports"` and `query="fastapi"`; the query is a framework value, not an endpoint path filter. This confirms a no-op parameter. No code change yet: the public contract does not define supported framework names or selection behavior, so silently adding a filter could hide endpoints. The feature remains an open gap pending a concrete selection contract.

After adding an assertion that root-layout projects still return `from module import exists`, the focused resolver suite passed again: 14 passed in 5.97 s.

Agent OS checkpoint update request `req_fdfb5f5c3de1` succeeded. Follow-up `task_get` request `req_3a4372c885f9` confirms active status and checkpoint revision `0b96cc66ed9f65ef455d566b2b5170e1652e509f6feda3adcbcb24fd2babdc40`.

## Follow-up — repository complexity route, 2026-12-19

`local_ai_repo(action="complexity", path="src/local_ai_hub/import_statements.py")` returned complete explicit-file coverage (`files_analyzed=1`, no errors; request `req_e50b16d0dd91`). It reports `import_for` as high risk (cognitive complexity 25, cyclomatic 18) and `language_for_path` as medium (5/6). This measures existing helper complexity, not a failing behavior; no broad refactor was included in the targeted import-path fix.

Agent OS checkpoint update request `req_bd8a44cc1778` succeeded. Follow-up `task_get` request `req_3732e97fa867` confirms task remains active at checkpoint revision `d002b538016447bc306bb5c15fa83d708fc6a2222ea0561c148e6834c9179134`.

## Follow-up — bounded-assist arithmetic regression and runtime boundary, 2026-12-19

| Area | Result | Evidence and limits |
| --- | --- | --- |
| Live bounded-assist arithmetic classification | Defect reproduced | `local_ai_task(action="assist")` classified `17 × 19 = 323` as `incorrect` with `success=true`, using `qwen2.5-coder:3b` (`req_4d761b84c7ce`). The response was schema-valid and source-grounded, but semantically wrong; it was marked `advisory_only=true`. |
| Stronger-model comparison | Incomplete, no retry | Explicit Mimo 9B assist request hit its 128-token output limit (`req_6d74bf3eedef`), so it produced no accepted classification. A separate reason request was rejected before dispatch for an input-token budget of 600 (`req_456a317fe397`, zero model calls). No operation was repeated or budget-raised. |
| Checkout fix | Added bounded deterministic verification | Standalone integer equations with exactly `correct` and `incorrect` labels now use safe integer arithmetic for `+`, `-`, `*`, and exact integer division. Other text, operators, and label sets continue through the configured model. No expression evaluation or model call is used for this narrow case. |
| Focused regression tests | Pass | `py -3.13 -m pytest -q -o addopts='' tests/test_bounded_assist.py tests/unit/test_import_statements.py tests/unit/test_resolve_imports_export_validation.py`: 62 passed in 1.63 s. `git diff --check` exited 0; Git printed only existing LF-to-CRLF working-copy warnings. |
| Live activation | Not done | Checkout and installed venv sources differ. `local_ai_status` (`req_a78b5a80a4ea`) reports `gpu_admission_state=background_lease`, nominal VRAM, and no active model. The prior reservation evidence names live scheduler owner PID 33404; do not install/restart until that owner and reservation are safely absent. The live route still needs a post-activation regression. |

The deterministic fix covers the reproduced arithmetic case only. Other natural-language classifications remain model-generated advisory results and can be semantically wrong even when their JSON and citations validate.

| Semantic review route | Not executed | `local_ai_task(action="review")` returned terminal HTTP 400 because its required `code` field was omitted (request ID not returned); operation did not start. No retry. I manually inspected the bounded parser and its regression tests; this is not an independent model review. |

## Follow-up — live code generation, syntax validation, artifacts, and logs, 2026-12-19

| Area | Result | Evidence and limits |
| --- | --- | --- |
| Live code scaffold | Defect reproduced | `local_ai_task(action="scaffold")`, request `req_3e1b6b265468`, used `qwen2.5-coder:3b` on a one-function Python prompt. It returned malformed parameter syntax with `success=true` and `validated=false`. |
| Scaffold source behavior | Root cause confirmed | `ServiceDelegationMixin.task_scaffold` stripped fences and rejected empty output, then returned every other nonempty result as `success=true`, `validated=false`; it did not parse Python syntax. |
| Checkout safeguard | Added | Python (`py`/`python`) scaffold output now passes `ast.parse` before success. Invalid syntax returns `success=false`, `code=""`, and `error_code="generated_code_invalid"`. Other languages are labeled unvalidated because this change adds no non-Python parser. Syntax validity does not prove behavior or quality. |
| Scaffold verification | Pass | `tests/test_scaffold_completion_contract.py`: 19 passed. Combined with `tests/test_generation_execution_policy.py` and `tests/test_generation_backend_cancel.py`: 117 passed in 22.73 s. Focused `git diff --check` exited 0. The installed runtime has not been restarted, so only checkout behavior is verified. |
| Live binary artifact retrieval | Still fails | Known image artifact `art_400969d55ca9c96029855623` returned HTTP 413 with `binary=true`, including reduced `max_chars` values 256 and 32. `binary=false` returned HTTP 500 `binary artifact requires binary retrieval` (`req_942a69081e8a`). No image bytes were fetched. Artifact contract tests pass in checkout: 36 passed in 6.52 s. Relevant artifact source files already contain shared dirty changes; no overlapping edit made. |
| Artifact-list probes | Caller/query limits | `local_ai_artifact list` rejected an extraneous `max_chars` argument before dispatch; no product result. Direct `POST /api/artifact/list` with `limit=20` succeeded and returned 20 records, but the known image was not in that page. A guessed `offset=20` argument returned HTTP 400; pagination behavior remains unverified. |
| Repository lookup for scaffold source | Mixed | Bounded `code_index` found no candidates; two `search` requests timed out (`req_29c3b85168d0`, `req_cd8b68c50114`). Exact file lookup and source slices later located the implementation and test. No repeated search. |
| Fresh operational log tail | Errors remain historical; tail not clean | `GET /api/logs/tail?limit=10` returned source `hub`, snapshot range 279451–280849: 0 ERROR and 3 WARNING. All three warnings are rejected non-canonical Agent OS checkpoints from earlier calls (04:22, 04:40, 04:50); this tail does not prove the full log is clean. |
| Runtime boundary | Still active | Fresh `local_ai_status` request `req_f3313de29751`: Hub 8.2.1 online, Ollama online, `active_model=null`, GPU admission `background_lease`, nominal VRAM. PID 33404 is still alive. Checkout-only changes remain unactivated; no restart or reservation release. |
| Code-completion probe | Not executed | `local_ai_task(action="complete_code")` rejected the supplied `code` field before dispatch; the action contract permits `prompt`/`candidate`. No inference ran and no retry was made. |

The scaffold fix only prevents syntactically invalid Python from being reported as successful. Live model output can still be semantically wrong, and the post-fix Hub response remains unverified until safe runtime activation.

## Follow-up — Code-index timeout progress and live-source fence, 2026-12-19

| Area | Result | Evidence and limits |
| --- | --- | --- |
| Live Code-index warnings | Recurrent historical timeouts remain in logs | Fresh `GET /api/logs/tail?limit=50` snapshot returned range 273519–280849: 2 ERROR, 16 WARNING, 11 lines containing `TimeoutError`. All 11 Code-index warnings occurred from 00:29 through 01:32; last was `Code-index demand selection unavailable (TimeoutError)` at 01:32:20. The two ERROR entries are `RepoPlanValidationError` on rejected `/api/agent-state/tasks` requests (02:48 and 02:58), not preprocessing failures. No newer log lines were present in this snapshot. |
| Timeout root cause | Confirmed in checkout flow | `_step_code_index` split timed-out batches until a one-file batch, then re-raised; its outer handler returned before processing remaining queued siblings. The log recorded only `Code-index batch update failed (TimeoutError)`, with no path. Existing test only covered a timeout on the last singleton, so it missed lost sibling progress. |
| Red regression | Failed before source fix | Changed the test fixture to timeout the first singleton. The test failed with only two calls (`[2, 1]`) instead of processing the sibling (`[2, 1, 1]`); 5 timeout parameter cases failed, 5 non-timeout cases passed. |
| Checkout fix | Applied | A timeout on one file now logs its relative path, records it for retry, continues the remaining batch items, records successful progress, and schedules the timed-out file for the existing 60-second retry. Other exceptions keep their prior handling. |
| Focused verification | Pass | Proactive seeding, batch limits, demand/2-hop, selection I/O, status scaling, path snapshots, transaction boundaries, cleanup and related-path tests: **74 passed in 6.73 s**. Focused `git diff --check` exited 0. |
| Live activation | Not safe yet | PID 33404 remains alive. Fresh `local_ai_status` request `req_1f076867e94d` reports `active_model=qwen2.5-coder:3b` and `gpu_admission_state=outcome_unknown`. Checkout and installed `.venv` hashes differ for `preprocess_code_index.py`, `service_delegation.py`, and `service_bounded_assist.py`. No installation, restart, or reservation release performed. |
| Indexed source lookup | Incomplete | Code-index query had no candidates (`req_fb2f2f09caf3`). Exact file metadata and bounded source reads succeeded; the index still lacks enough coverage to locate these symbols. |

The timeout fix is checkout-only. The old timeout warnings remain in the sampled log history, and post-fix live progress cannot be confirmed until the runtime safely loads the checkout revision.

## Follow-up — binary artifact MCP transport, 2026-12-19

| Area | Result | Evidence and limits |
| --- | --- | --- |
| Live binary artifact retrieval | Failure previously observed; causal path confirmed in checkout | MCP requested `/api/artifact/get` with `binary=true`; the HTTP handler serialized full base64 payload before `mcp_tools_artifact` removed `data_base64`. That can exceed the internal response limit for larger images and explains the prior 413. The live runtime still needs a post-activation retry. |
| Checkout fix | Added metadata-only HTTP mode | `ArtifactStore.get_binary_metadata` reads bounded identity fields and SQLite blob length without loading or returning the payload. `/api/artifact/get` accepts `metadata_only=true` only alongside `binary=true`. MCP now selects this mode and still strips any unexpected payload defensively. Direct binary API retrieval remains complete-payload behavior. |
| Regression checks | Pass | `py -3.13 -m pytest -q -o addopts='' tests/test_vision_artifacts.py tests/test_artifact_projection_contract.py`: **37 passed in 8.06 s**. Covers metadata integrity, HTTP metadata response, unchanged direct binary round trip, MCP request shape, and output contract. |
| Indexed review | Queued, not verified | `local_ai_repo(action="review_diff")` returned queued job `8501bac91468490182cce6ac7e4b3072` (`req_fb60c294b411`). No review result is claimed. Affected-test queries returned truncated summaries. |
| Live activation | Blocked by active runtime owner | PID 33404 remained alive. Checkout/runtime source mismatch remains. No install or restart performed; no live artifact re-test claimed. |

Metadata-only retrieval trusts size, checksum, and identity stored at artifact creation; it does not reread binary bytes to recompute the checksum. The direct full-payload path retains its existing checksum verification.

## Follow-up — current RAG quality, runtime logs, and usage, 2026-12-19

| Area | Result | Evidence and limits |
| --- | --- | --- |
| Embedding retrieval | Practically verified | Live `local_ai_rag(action="search")` request `req_e174dbe6da36` returned numeric `embedding_score` values; `lexical_fallback=not_used`, `reranker=OK`, `reranked=true`. Route was degraded by `source_read_uncertain`; first query ranking was noisy. A second source-slice query `req_abe6367c0942` returned relevant source-action audit/test chunks at ranks 1–3, with numeric embedding and rerank scores. `hybrid=false`; no lexical hybrid claim. |
| Reranking | Executed, quality partial | Both live searches expose distinct embedding and rerank scores; second query ranked the source-action audit first (`rerank_score=0.9626`). This verifies execution and one relevant result, not broad relevance quality. Both responses retain `degraded=true`, `fallback=source_read_uncertain`. |
| Live MCP artifact list | Current call passes | `local_ai_artifact(action="list")` request `req_aedde118a9da` returned `success=true` and five canonical artifact records. Response says `truncated=true`, so it does not prove complete listing/pagination. Earlier MCP contract failure is not reproduced on this live call. |
| Current runtime and admission | Online; live GPU reservation remains active | `local_ai_status` request `req_69d623061627`: Hub 8.2.1, Ollama online, Qwen 2.5 Coder 3B active, admission flag available, nominal but stale/sample-pending VRAM telemetry. `gpu_reservation_status` request `req_6ea6abb09876` reports active generation `db46d555a32046449ab82f73aa87e6e3`, owner `hub-scheduler:33404`, not expired. PID 33404 remains alive; no release, install, or restart. |
| Fresh log tail | Errors/warnings remain | `GET /api/logs/tail?limit=30` returned 30 lines through 05:35:14. Two ERROR entries are earlier rejected `RepoPlanValidationError` requests (`req_634c59f8c0e0`, `req_762f1cdf6c8d`); four WARNING entries are rejected noncanonical checkpoint payloads at 04:22–05:35. No timeout text in this 30-line sample. Logs are not clean; these entries are validation failures, not evidence that inference/code-index failed in this sample. |
| One-day telemetry | High failures and negative savings remain | `GET /api/telemetry/report?days=1`, request `627881c30f97430184809fcc396ce06f`, generated 05:41:52 +01:00: 450 window events. Current process session PID 33404 reports 13,396 events, 352 failures, 0 cache hits, and `tokens_saved=-1,002,464`. These window/session counters have different scopes and are not unique failed requests or an independently validated savings baseline. Investigate before claiming healthy usage. |

## Follow-up — reservation-aware RAG fallback and signed telemetry, 2026-12-19

| Area | Result | Evidence and limits |
| --- | --- | --- |
| Current model readiness | No active model; reservation persists | `local_ai_status` request `req_8179802f551f`: Ollama online, `active_model=null`, GPU state `background_lease`, nominal fresh VRAM telemetry. `gpu_reservation_status` request `req_90d0e07ec529`: generation `db46d555a32046449ab82f73aa87e6e3`, active owner `hub-scheduler:33404`; PID remains live. No model request, install, restart, or reservation mutation. |
| RAG fallback under reservation | FTS5 fallback ran; semantic backend unavailable | Live search `req_12acf49f77f5` returned `retrieval_mode=lexical`, `lexical_backend=fts5`, `semantic_fallback_reason=gpu_reserved`, and `degraded=true`. This verifies lexical fallback behavior during the active reservation; it does not verify semantic retrieval quality in this state. |
| Negative savings interpretation | Signed estimate accepted by recorder | `agent_telemetry.py` converts caller-provided `tokens_saved_est` to `int` and sums it without clamping. Negative estimates are therefore representable and should remain signed. This source does not establish that the session report's exact `tokens_saved` came from that recorder or prove actual token overuse; task-matched baseline and event attribution remain missing. |

## Follow-up — telemetry accounting and historical RAG errors, 2026-12-19

| Area | Result | Evidence and limits |
| --- | --- | --- |
| Token accounting formula | Confirmed; negative default net is real under its metric | `token_accounting.py` computes `net_delta = gross - protocol`; schema exposure is reported separately. Fresh one-day report request `e6016b40dee3449586abb389b9ee7907`: 446 window events, 305 failure events (68.39%), gross avoided 13,577,690 tokens, protocol 30,930,874, default net −17,353,184, realistic net +1,764,166. The positive realistic estimate depends on assumed avoided turns; no task-matched baseline proves actual net savings. Schema exposure was 276,377,424 and is not included in default net. |
| Token-accounting tests | Pass | `py -3.13 -m pytest -q -o addopts='' tests/test_token_accounting.py`: **28 passed in 1.74 s**. The formula is intentional; clamping negative deltas would hide overhead. |
| High-volume tool telemetry | Requires attribution | Same report's `tool_accounting` shows 17,117 artifact calls (8,088 `outcome_unknown`, 561 failed), 5,225 repository calls (1,673 unknown, 675 failed), and 2,943 coordination calls (194 unknown, 616 failed). These are telemetry events, not verified unique user requests. |
| Preprocess RAG RuntimeError fingerprint | Historical, unattributed; no current recurrence found in sampled tail | Fingerprint `0381457ba63c221f`: 363 retryable `RuntimeError: operation failed` events for `preprocess/rag`, all 363 unattributed and zero recovered; last seen 2026-12-18 12:06:28 UTC, before current PID 33404 session began 2026-12-18 23:24:02 UTC. Latest 100-line log tail range 266931–281129 contains no RAG/embedding line. A request-bound cause is unavailable. Current dirty `preprocess_rag.py` validates provider results and already has 108 additions/28 deletions; I left that concurrent work untouched. |
| RAG preprocessing tests | Pass | `py -3.13 -m pytest -q -o addopts='' tests/unit/test_preprocess_rag_adaptive_batch.py tests/unit/test_preprocess_rag_current_contract.py tests/unit/test_preprocess_rag_pending.py tests/unit/test_preprocess_rag_resume.py tests/test_rag_sync_audit_on_idle.py`: **59 passed in 11.50 s**. |
| Preprocess status detail | Incomplete | `local_ai_repo(action="preprocess_status")` returned truncated success without status fields. Adding unsupported `limit` produced terminal 400; reduced `response_profile=minimal` remained truncated. No native fallback used because the Hub action did not return terminal failure. |
| Diff review | Failed before review | Queued review job `8501bac91468490182cce6ac7e4b3072` terminated with `context_budget_exceeded`, operation not started (`req_7a26440b401a`). No review result claimed or retry made. |

## Correction — conditional binary metadata flag, 2026-12-19

The MCP adapter now adds `metadata_only=true` only when `binary=true`; ordinary text requests omit the new field. A new regression test uses the real `ArtifactStore.get` output shape and asserts text retrieval stays canonical. `py -3.13 -m pytest -q -o addopts='' tests/test_vision_artifacts.py tests/test_artifact_projection_contract.py`: **38 passed in 9.91 s**. `git diff --check` exited 0. Earlier fixture-only failure was due to a noncanonical mocked text response; fixed fixture now uses `ArtifactStore.get`.

## Follow-up — tool outcome telemetry classification, 2026-12-19

| Area | Result | Evidence and limits |
| --- | --- | --- |
| Telemetry regression checks | Pass | `py -3.13 -m pytest -q -o addopts='' tests/unit/test_telemetry_unknown_outcomes.py tests/test_http_telemetry_outcomes.py tests/test_telemetry_contract.py tests/test_telemetry_self_accounting.py`: **31 passed in 14.46 s**. |
| `outcome_unknown` interpretation | Aggregate is broader than an explicit unknown result | In `telemetry_aggregates.py`, the reported `outcome_unknown` is computed as all tool-accounting calls minus `used`, `fallback_used`, `failed`, `blocked`, and `in_progress`. The self-accounting regression deliberately records one explicit `outcome_unknown` plus one call with no outcome and expects a count of 2. Thus the one-day values recorded above are unclassified-or-unknown events; they cannot be interpreted as only calls whose response was lost, nor as unique requests. Separating explicit `outcome_unknown` from missing/unrecognized outcomes would make the operational signal more diagnostic; no source change was made because the checked-in shared test currently defines the broader bucket. |
| Runtime state | No live mutation | Reservation status request `req_60340ec05c07` reports active generation `fc87211c58594586b79552e83cf41284`, owner `hub-scheduler:33404`, not expired. No restart, install, or lease release was attempted. |

## Follow-up — fresh runtime errors and log-tail classification, 2026-12-19

| Area | Result | Evidence and limits |
| --- | --- | --- |
| Live one-day error fingerprints | Current failures remain; several lack attribution | `GET /api/telemetry/report?days=1`, request `bd1e75f851174e2a9d8e6c5c6347710c`, generated 06:13:01 +01:00: `/api/delegate` has 6 request-bound `outcome_unknown` events; `/api/solve/repo` has 10; `ollama/preprocess:file-card` has 19 `Error: unexpected failure` events with 0 request IDs; `preprocess/project` has 2 nonretryable unattributed failures; `ollama/assist:summarize` has one request-bound generic error. The 363 RAG `RuntimeError` events remain historical (last seen 2026-12-18 12:06:28 UTC). Fingerprint counts are events, not unique user requests. |
| Safe error summaries | No cause exposed for generic errors | A bounded follow-up report (`req_bd95a35592bd43d6af6bc93d194dc584`) returned only generic safe messages for file-card and assist errors; no traceback or request identity was available. |
| Operational log tail | Not clean; five lines remain unclassified | `GET /api/logs/tail?limit=20` succeeded, source `hub`, range 278270–281129. Six lines contained `ERROR`; one is the known rejected Agent OS checkpoint (`RepoPlanValidationError`, `req_762f1cdf6c8d`). The other five could not be tied to a component or request ID from the bounded projection. A 100-line query (`req_1cb3c5afbc2b428983aba658a7b494b2`) returned range 266931–281129 with no RAG or file-card text. These are line counts, not six distinct failures; the tail does not prove a clean log. |
| Scheduler ownership | Live and responsive; no restart | `gpu_reservation_status` request `req_0e784848cfab` reports active generation `fc87211c58594586b79552e83cf41284`, owner PID 33404. Native process check: Python started 00:23:56 +01:00, responding, ~20,062 CPU seconds and 1,797.6 MiB working set. No restart or reservation release attempted. |

## Follow-up — file-card failure and recovery coverage, 2026-12-19

| Area | Result | Evidence and limits |
| --- | --- | --- |
| File-card checkout behavior | Pass | `py -3.13 -m pytest -q -o addopts='' tests/test_file_card_summary.py tests/test_preprocess_pending_card_backoff.py tests/test_preprocess_deterministic_cards.py tests/test_preprocessing_lookup_invalid_cards.py tests/test_preprocess_resume_failed_cards.py tests/unit/test_preprocess_card_normalization.py`: **11 passed in 2.50 s**. |
| File-card scheduling and failure telemetry | Pass | `py -3.13 -m pytest -q -o addopts='' tests/test_preprocess_legacy_qualification_retry.py tests/test_preprocess_fair_scheduler.py tests/unit/test_preprocess_failure_telemetry.py`: **67 passed in 7.32 s**. |
| Live defect status | Unresolved | The 19 `ollama/preprocess:file-card` telemetry errors remain unattributed and generic; the bounded 100-line log tail has no matching entries. These checkout tests do not prove that the live errors stopped. `preprocess_cards.py` has extensive shared dirty work, so no overlapping source edit or runtime activation was made. |

## Follow-up — API spec framework selection, 2026-12-19

| Area | Result | Evidence and limits |
| --- | --- | --- |
| Live framework-filter probe | Defect reproduced | `local_ai_repo(action="api_spec", query="FastAPI")` returned all **193** endpoints with `truncated=true`, consistent with the checkout extractor accepting but ignoring its `framework` argument. No request ID was returned in the bounded envelope. |
| Checkout correction | Implemented | `extract_api_spec` now normalizes supported framework names, filters endpoints to source files detected as FastAPI, Flask, Express, Next.js App Router, Laravel, CakePHP, or static OpenAPI JSON, and rejects unsupported filters with `error_code="unsupported_framework"`. Next.js `app/api/items/route.js` now yields `/api/items`, preserving the route prefix. Python SDK documentation lists the filter contract. |
| Regression and integration tests | Pass | Test-first run reproduced both defects (ignored framework filter and Next.js path missing `/api`). After the fix, `py -3.13 -m pytest -q -o addopts='' tests/test_api_spec_framework_filter.py tests/test_architectural_extensions.py tests/test_api_spec_document_builder.py tests/unit/test_api_spec_projection.py tests/test_t19_sdk_wrapper_payloads.py`: **46 passed in 5.96 s**. Actual checkout extraction returned 193 unfiltered routes and 0 FastAPI routes (`success=true`), matching this repository's authoritative route registry. |
| Live activation | Not verified | The live Hub process still runs the installed package, not this checkout. The live API remains on the pre-fix behavior until a safe runtime activation; scheduler PID 33404 still owns an active reservation. |

## Correction — API spec framework filter validation, 2026-12-19

The filter now rejects non-string framework inputs with the same explicit `unsupported_framework` contract. The expanded focused run, including framework extraction, API document construction, MCP projection, and SDK payload coverage, finished **47 passed in 8.47 s**. `git diff --check` passed for the tracked implementation, SDK documentation, and validation log.

## Follow-up — HTTP api_spec route coverage, 2026-12-19

The HTTP POST route registry suite also passed: `py -3.13 -m pytest -q -o addopts='' tests/test_http_post_route_registry_t18.py`: **90 passed in 1.15 s**. Source inspection confirms `/api/repo/api_spec` dispatches directly to `APP.services.extract_api_spec`, so the corrected framework filter is on the HTTP route's service path. This checkout verification does not replace a live post-activation check.

## Follow-up — live bounded assist extraction and classification, 2026-12-19

| Area | Result | Evidence and limits |
| --- | --- | --- |
| Bounded extraction | Pass on one live case | `local_ai_task(action="assist", task_kind="extract")`, request `req_dd5ff604019b`, used `mimo-v2.6:9b-q4_K_M`; extracted integer `12` from `The event begins in 12 minutes.` with span `12`. One physical model call, 154 input / 19 output tokens, no retries or auxiliary calls. Response remains `advisory_only=true`; one case does not establish general extraction quality. |
| Bounded classification | Pass on one live case | Request `req_23ddd45d77f2`, same model, classified `Disk usage is 95% full. Writes may fail when storage is exhausted.` as `urgent` and cited `Disk usage is 95% full.` One physical call, 316 input / 107 output tokens, no retries or auxiliary calls. This is advisory and does not erase the earlier reproduced arithmetic misclassification. |
| Caller contract | Corrected before inference | An initial request included unsupported `cloud_fallback` and was rejected before dispatch (HTTP 400, operation did not start). The two measured calls used only the advertised assist arguments and explicit one-call execution budgets. |
| Resource state after probes | Reservation free | `gpu_reservation_status` request `req_6fb36b467fc4` reports no reservation, state `free`, and no blocking capacity leases. No restart, install, or lease mutation was performed. |

## Correction — bounded assist live follow-up

The live model checks were run after a fresh readiness response reported `mimo-v2.6:9b-q4_K_M` active with `gpu_admission_state=available`, and reservation checks before and after the probes reported no reservation. The extraction and classification results above are fresh runtime evidence; they do not prove the older arithmetic classification defect is fixed, because its checkout-only deterministic correction is not activated in the installed service.

## Follow-up — RAG embedding admission deadline, 2026-12-19

| Area | Result | Evidence and limits |
| --- | --- | --- |
| Deadline defect | Reproduced and fixed in checkout | `_search_uncached` passes remaining RAG time to embedding, but `_encode_gpu_admitted` waited up to 120 seconds at the GPU gate. A bounded fixture passed a 0.05-second caller budget and observed a 120.0-second gate timeout. The gate now caps its wait to the caller budget. This is checkout evidence; the installed runtime was not restarted or updated. |
| Regression and related coverage | Pass | The new regression test failed before the fix (`120.0` versus `0.05`). `py -3.13 -m pytest -q -o addopts='' tests/test_embedding_gpu_gate.py tests/test_embedding_reservation_race.py tests/test_embedding_load_cancellation.py tests/test_rag_search_deadlines.py tests/test_rag_quality_contract.py tests/test_rag_hybrid.py`: **107 passed, 1 skipped in 21.46 s**. `git diff --check -- src/local_ai_hub/embeddings.py` passed. |
| Independent semantic review | Unverified | `local_ai_task(action="review")`, request `req_6740f1196102`, returned terminal HTTP 500 `semantic_output_unverified` / `structured_review_unavailable`. It supplied no trusted review result. |
| Live repository artifact | Bounded read works | `local_ai_artifact(action="source")` returned the requested checkout source with file SHA-256 provenance and continuation offsets. This confirms bounded source retrieval, not artifact mutation or runtime deployment. |
| Live Code-index | Inconclusive, no candidates | `local_ai_repo(action="code_index", query="extract_api_spec")`, request `req_01185efe0ae0`, returned `success=true`, zero symbols, `freshness.complete=false`, and `files_examined=0`. This does not establish that the symbol is absent. Do not treat the index route as verified for this symbol. |
| Runtime and resources | No activation; reservation free | Readiness request `req_91f2f21f0725` reported Hub online, Ollama online, `degraded=false`, and GPU admission available. Reservation request `req_d6e161d1822c` reported `state=free`. The checkout fix is not proven in the installed runtime; earlier live RAG searches still timed out semantically and fell back to FTS5. |

## Follow-up — live telemetry, RAG listing, and route probe, 2026-12-19

| Area | Result | Evidence and limits |
| --- | --- | --- |
| Current dashboard usage | High unused/slow/failing counts remain | Local AI Hub overview showed **371 used, 139 unused, 215 slow, 197 failing** since telemetry reset. Slow and failing overlap; counts include manual reads. This dashboard view is not a request-level failure rate. |
| Live daily error fingerprints | File-card failures persist and remain unattributed | `GET /api/telemetry/report?days=1`, request `023ffa1e85f947dd8e2111c56bac69c6`, generated 2026-12-19 06:56:34 +01:00: 56,196 events and 25 fingerprints. `ollama/preprocess:file-card` still has 19 `Error: unexpected failure` events, zero attributed requests, zero retryable, and zero recovered. |
| Live operational log tail | Errors remain; file-card cause absent from sampled tail | `GET /api/logs/tail?limit=1000` succeeded from source `hub`: 84 `ERROR` lines among 1,000, no `file-card`, `preprocess:file-card`, `unexpected failure`, RAG, embedding, or deadline markers. This tail cannot explain the telemetry fingerprint. |
| Diagnostics UI | Could not verify or change toggle | The Local AI Hub window was visible. UI automation failed while navigating/refreshing; a later focus attempt returned `GetCursorPos failed: Access is denied. (0x80070005)`. The UI remained on Overview. No caller-side diagnostics override was used. |
| RAG workspace listing | Route works, response truncated | `local_ai_rag(action="list")`, request `req_2a5473ba12e6`, returned 29 registered workspaces, first 20 only. Current checkout workspace is available and reports 3,368 files / 225,770 chunks. This verifies listing, not semantic search quality or index freshness. |
| Task route action | No route selected for a valid text request | `local_ai_task(action="route")`, request `req_833ce672a6c3`, returned `success=true`, `routed=false`, zero model/physical calls. Two input variants produced the same result. This does not verify usable routing. Invalid test profile/root attempts were rejected before inference. |

## Follow-up — semantic output and code completion, 2026-12-19

| Area | Result | Evidence and limits |
| --- | --- | --- |
| Semantic exploration | Weak advisory output | `local_ai_task(action="explore")`, request `req_0576ea590395`, used `qwen2.5-coder:3b`, one physical call, 639 input / 10 output tokens, and returned `admission_state=degraded` plus “No further checks required. No defects identified.” This conflicts with the unresolved `routed=false` response and is not accepted as evidence. |
| Code completion | Invalid unvalidated output | `local_ai_task(action="complete_code")`, request `req_253115f2ef32`, used `qwen2.5-coder:3b`, one physical call, 35 input / 10 output tokens. Completion contained `left + right` followed by Markdown fence text; `validated=false`. An AST parse of the returned text failed with `SyntaxError: invalid syntax` on line 3. The invalid `code` argument used in the initial probe was rejected before dispatch; the valid `prompt` request performed the one measured model call. |
| Code-completion implementation lookup | Inconclusive | `local_ai_repo(action="code_index", query="complete_code")` returned no symbol candidates with `freshness.complete=false`; bounded search results were incomplete/degraded and did not locate output normalization. No implementation change is claimed. |
| Task route | Still unverified | Valid request `req_833ce672a6c3` returned `success=true`, `routed=false`, and zero model or physical calls. This result is not proof that routing works. |

## Follow-up — code completion source gate, 2026-12-19

The bounded adaptive repository context request for the `complete_code` output contract was rejected with terminal HTTP 422 `diff_analysis_incomplete` and `requires_approval=true`: the repository diff could not be verified as complete. Indexed search and code-index results also remained incomplete. No native broad search or code change was made; the completion-format defect remains open pending an authorized, trustworthy source slice.

## Follow-up — installed code model admission, 2026-12-19

| Area | Result | Evidence and limits |
| --- | --- | --- |
| Installed model inventory | Pass, read-only | Ollama `GET /api/tags` returned installed `qwen2.5-coder:14b-instruct-q4_K_M`, `qwen2.5-coder:7b-instruct-q4_K_M`, `qwen2.5-coder:3b`, and `mimo-v2.6:9b-q4_K_M`. No model was pulled. |
| Higher-capacity code completion | Blocked before inference | One bounded `complete_code` request targeting installed `qwen2.5-coder:14b-instruct-q4_K_M` returned HTTP 503 `target_vram_estimate_unavailable`, `operation_not_started=true`, `retryable=true`, and zero model or physical calls (request `req_86134b435e2f`). No direct Ollama bypass or retry was used. |
| Admission source lookup | Inconclusive | Hub found `src/local_ai_hub/execution_admission.py`, but exact `target_vram` search returned no candidates and incomplete coverage. No source fix is claimed. |
| Readiness context | Available but not sufficient | Readiness request `req_8e8f8e1d44d7` reported Ollama online, GPU admission available, nominal VRAM, and `active_model=null`. These aggregate fields do not override the per-request scheduler rejection. |

## Follow-up — completion contract and profile selection, 2026-12-19

| Area | Result | Evidence and limits |
| --- | --- | --- |
| Current readiness | Pass; differs from prior snapshot | Fresh `local_ai_status` call: Hub 8.2.1 and Ollama online, `qwen2.5-coder:3b` active, profile `high`, GPU admission available, nominal VRAM. This supersedes the older `active_model=null` observation. |
| Completion implementation | Located; no source edit | `src/local_ai_hub/http_routes_post.py` dispatches `/api/complete` to `APP.services.complete_code`. `service_code_assist.complete_code` creates Qwen FIM input or a language-agnostic insertion prompt, validates request and failure/truncation states, then returns each non-empty completion with `validated=false`. API has no language argument to validate the completed syntax. |
| Same-prompt model comparison | 3B failed; 7B passed one syntax fixture | Request `req_6f6505d25c49` used installed 7B and returned `left + right`; Python AST parsed it. Earlier 3B request `req_253115f2ef32` appended Markdown fence text and failed AST. One simple expression is not broad model-quality evidence. |
| High-profile model mapping | Discrepancy observed; cause unresolved | Shipped `hardware.py` high profile selects `fast_code=qwen2.5-coder:7b-instruct-q4_K_M`; live config reports profile `high` and effective `fast_code=qwen2.5-coder:3b`. Configuration permits user/runtime overlays; current provenance does not distinguish an intentional override from a profile-resolution defect. Do not change routing without that distinction. |
| 14B completion admission | Blocked before inference | Request `req_86134b435e2f` returned `target_vram_estimate_unavailable`, `retryable=true`, `operation_not_started=true`, zero model calls. No retry or direct Ollama bypass. |
| Tool argument validation | Three malformed calls rejected before task work | Repo `search` rejected unsupported `paths`; task `review` required `code`; RAG `search` rejected unsupported `limit`. These were caller/schema mistakes. A checkpoint update also rejected a top-level `affected_paths` field; corrected narrow checkpoint later succeeded. |
| Feature coverage | Still incomplete | `local_ai_repo(action="test_matrix")` listed 40 files but reported incomplete scan, file enumeration limit, case result limit, and oversized inventory. Its output cannot establish exhaustive test coverage. Diagnostics access, route selection (`routed=false`), unattributed file-card failures, and safe runtime adoption remain open. |

## Follow-up — focused FIM contract tests, 2026-12-19

| Area | Result | Evidence and limits |
| --- | --- | --- |
| Code-completion result and model-routing tests | Pass | `py -3.13 -m pytest -q -o addopts='' tests/test_code_completion_result_format.py tests/test_completion_model_routing.py tests/unit/test_code_completion_shared.py`: **24 passed in 1.15 s**. These checkout tests do not establish that the live 3B model returns syntax-valid output or that the runtime selects the shipped high-profile 7B default. |
| Semantic `reason` task action | First request malformed; corrected request outcome unknown | `reason` is present in the tool enum. Its dispatcher retires `task` and `prompt` fields, so the first call using `task` was rejected before inference; this was not a disabled action. Corrected call with `problem` returned `execution_budget_exceeded`, `outcome_unknown=true` (request `req_4d015c4f7469`); no retry or result poll was made. |

## Follow-up — live semantic retrieval and reranking, 2026-12-19

| Area | Result | Evidence and limits |
| --- | --- | --- |
| Live RAG semantic retrieval | Relevant results returned, degraded | Because the MCP `search` call rejected an unsupported `limit`, one direct read-only POST to `/api/rag/search` used the registered current-checkout workspace. Request `0c9814cf539a4b79973cec097e9dfca0` returned completion handler and related test files with embedding scores; `degraded=true`, fallback `source_read_uncertain`, `fully_indexed=true`. This verifies a useful retrieval result but does not prove a clean semantic path. |
| Live RAG reranking request | Fell back to lexical; reranker unverified | Same query with `use_reranker=true` returned request `f25de6cafe06414da35d926ceff1b3d9`, `retrieval_mode=lexical`, FTS5, `degraded=true`, `semantic_fallback_reason="search deadline was exceeded"`. No successful reranking result was observed. |

## Follow-up — current capability matrix and logs, 2026-12-19

Fresh `local_ai_status` request `req_66cbd8ab928e`: Hub 8.2.1 and Ollama online, `mimo-v2.6:9b-q4_K_M` active, high profile, GPU admission `inference_active`, nominal VRAM, telemetry sampling not stale. All 13 listed capabilities report `available=true` and `operational_state=available`; this is an enablement signal, not proof of working behavior.

| Enabled capability | Latest practical evidence | Current verdict |
| --- | --- | --- |
| `search_summaries` | RAG returned relevant completion files; degraded by `source_read_uncertain` (request `0c9814cf539a4b79973cec097e9dfca0`). | Partial; quality useful once, clean route unproven. |
| `semantic_analysis` | `explore` previously returned weak “no defects” advisory; corrected `reason` request ended `outcome_unknown` (request `req_4d015c4f7469`). | Unverified; no retry. |
| `advisory_text` | No isolated current live probe. | Unverified. |
| `repository_review` | Focused source tests passed; prior live repository search had incomplete coverage. | Partial; current live semantic review unproven. |
| `cross_file_design` | No isolated live probe. | Unverified. |
| `vision` | Earlier route returned structured output on stored calculator screenshot. | Route/schema pass; perception accuracy unjudged. |
| `transcription` | Controlled English WAV transcribed “The meeting starts at 9.” | Pass for one short clean fixture only. |
| `code_generation` | Same FIM task: 3B output failed Python AST; 7B parsed; both output contracts remain unvalidated. | Partial; 3B quality defect reproduced. |
| `automation` | `about:blank` denied `target_denied`; status denied `session_not_owned`; allowlist empty. | Blocked by active configuration and no owned session. |
| `reranking` | `use_reranker=true` query fell back to FTS5 after semantic deadline (request `f25de6cafe06414da35d926ceff1b3d9`). | Not verified; fallback observed. |
| `bounded_local_work` | No submission. | Not executed; no explicit qualified closed scope/permission. |
| `embedding_retrieval` | RAG returned embedding scores and relevant paths, but `degraded=true`. | Partial; clean semantic path not proven. |
| `bounded_assistance` | Earlier arithmetic classification mislabeled 17 × 19 = 323. | Defect observed; broad accuracy unverified. |
| Artifact list/get/slice/binary | Earlier MCP list succeeded; listed `get`/`slice` had output-contract violations; image returned 413. | Partial/broken; checkout tests passing does not prove runtime fixed. |
| Task routing | Valid task request returned `routed=false`, zero physical calls. | Failed practical route. |
| Diagnostics, telemetry, logs | Dashboard toggle remains inaccessible. Fresh log tail below contains warnings and an error. | Not clean. |

Fresh `/api/logs/tail?limit=20`, request `0304d8c689f449f89bb1836e8922f072`, snapshot end 283246: seven warning entries (six non-canonical Agent OS checkpoint payloads and one code-index `TimeoutError`) plus one `RepoPlanValidationError` on `/api/agent-state/tasks`, request `req_b6ac3707494a`. Trace paths point to runtime checkout `C:\Users\Adam\.codex\staging\hub-goal-candidate`, not the current workspace. Some checkpoint warnings may be from this audit's malformed attempts. This tail is not clean and does not establish full-log cleanliness.

Fresh telemetry report request `f363495db26e4352a28eceece457f2cf`, generated 07:44:32 +01:00, reports 436 window events. The tool display truncated the large JSON, so the complete fingerprint and attribution inventory was not reviewed. Events and session failure counters are not unique failed requests.

Coverage remains incomplete: repo test-matrix inventory itself reports incomplete file and case scans. Keep goal active; do not treat capability availability or the earlier 24 focused tests as exhaustive acceptance.
## Correction — current code-model configuration provenance, 2026-12-19

Read-only `GET /api/config` returned `config_path=config.toml`, `runtime_override_path=config.runtime.toml`, `hardware.profile=high`, `hardware.auto_tune=true`, `models.fast_code=qwen2.5-coder:3b`, and `models.heavy_code=mimo-v2.6:9b-q4_K_M`. `settings_provenance.entries` contained no entries for these model fields. The effective 3B selection is confirmed; its source/intent is not. Keep routing unchanged until operator configuration ownership is established.
## Follow-up — bounded assistance live contract, 2026-12-19

One correctly shaped `local_ai_task(action="assist")` classification request used `purpose="classify"`, `task_kind="classify"`, labels `correct`/`incorrect`, and `max_tokens=64`. Request `req_aff40e74c8e4` returned `success=true`, `complete=true`, `advisory_only=true`, `truncated=true`; no answer text or usage count was exposed. Route acceptance passed; classification quality and output completeness remain unverified. No retry was made. Earlier rejected attempts used retired/invalid fields and did not reach inference.
## Follow-up — repeated live log-tail snapshot, 2026-12-19

A fresh `GET /api/logs/tail?limit=20` returned the same snapshot end `283246` and range `280429–283246` as the preceding read, `truncated=false`. It still contains seven warnings and one `RepoPlanValidationError`; no newer log lines appeared in this tail. This does not prove that the Hub stopped, since status remains online, and it does not prove that logs outside this bounded slice are clean.
## Follow-up — current scaffold and assistance checks, 2026-12-19

| Area | Result | Evidence and limits |
| --- | --- | --- |
| Scaffold checkout regression | Pass | Current `py -3.13 -m pytest -q -o addopts='' tests/test_scaffold_completion_contract.py`: **19 passed in 3.51 s**. Existing dirty checkout includes Python AST rejection and incomplete-generation rejection in `ServiceDelegationMixin.task_scaffold`; no source edit made in this turn. |
| Live assistant summarization | Quality failure | Request `req_f5c9c687aba0`, `action=assist`, `purpose=summarize`, `task_kind=summarize`, model `qwen2.5-coder:3b`: `success=true`, `complete=true`, one physical model call, 319 input / 51 output tokens, no retries. Output: `A worker drafts a document and checks it before purpose has.` It omits the required report of whether the check passed and adds a nonsensical phrase. Successful transport/completion does not mean correct content. |
| Assistant probe input limits | Caller errors corrected before inference | An initial request was rejected because `delivery` is unsupported for `assist`; a 256-token input budget was too small (`request_not_sent=true`, zero model calls); `max_tokens=32` was below the action minimum of 64. Corrected request above executed once. These rejected calls did not reach inference. |
| Scaffold missing-model behavior | Still open | Prior live scaffold with model omitted failed pre-inference as `invalid_model`, zero physical calls. MCP wrapper passes an empty string by default; owning file `mcp_tools_task.py` is shared and dirty. No edit or runtime restart in this turn. |
| Runtime boundary | Not activated | Latest pre-probe Hub status had `active_model=null`, GPU admission `background_lease`, VRAM telemetry stale/sample_pending. The assistant request then completed on 3B; no restart or configuration change performed. |

| Live second opinion | Unverified; output contract failed | Request `req_477b1da7a8fd` used Mimo 9B, one physical call, output hit the 64-token cap (`model_output_truncated`, `stop_reason=length`). Shortened prompt still truncated at 64 (`req_8dc49eca6631`); one intervening stricter input cap was rejected before sending (`req_45bc6a876eac`, zero model calls). Explicit 128-token output request also hit its full cap (`req_00b2d509152b`). No retries or result polls. This route did not return a usable opinion. |

| Live cross-file design (`explore`) | Functional with a response hygiene defect | Request `req_3f609346207d`, one Mimo 9B physical call, 511 input / 188 output tokens, no retries. Returned a relevant two-module design, invariant, and test with `success=true`; `admission_state=degraded`, `fallback_used=false`. The response also exposed a nonempty `thinking` field alongside `text`; unexpected internal reasoning field needs source-level review. No caller data or repository files supplied. |

## Follow-up — targeted output hygiene and scaffold default fixes, 2026-12-19

| Area | Result | Evidence and limits |
| --- | --- | --- |
| Scaffold MCP default model | Checkout fix + regression pass | `mcp_tools_task.py` now omits empty `model` so the service selects configured `fast_code`; explicit model overrides still pass through. New `tests/test_task_scaffold_model_default.py` asserts exact HTTP payload. |
| Delegate reasoning output | Checkout fix + regression pass | `service_delegation.py` now removes `thinking` from the public `delegate`/`explore` result while preserving final `text`. New `tests/test_delegate_result_hygiene.py` covers the service boundary. |
| Focused regressions | Pass | `py -3.13 -m pytest -q -o addopts='' tests/test_task_scaffold_model_default.py tests/test_delegate_result_hygiene.py tests/test_scaffold_completion_contract.py`: **21 passed in 3.20 s**. `git diff --check` on the two source files exited 0. |
| Runtime activation | Unverified | Live Hub is online on a different staging checkout; no restart or deployment performed. Fixes are checkout-only until the runtime owner adopts the candidate. |

| Current candidate review and audit | Incomplete, no approval evidence | `local_ai_repo(review_diff)` accepted async review job `13806a4fbcc54fd0bf6bd589e197fc72` as queued; no polling/replay. Impact scan `req_6e5c8cb5ec95` used whole-worktree heuristic fallback and reported unrelated changed paths, so it is not candidate-specific evidence. Security audit `req_765aad8ca15d` scanned 1306 files, skipped 447, stopped at 5 findings (`limit_reached=true`), and was not clean; listed examples were untriaged medium findings in `tests/test_antigravity_setup.py`, outside this patch. |
| Final focused candidate checks | Pass | After defensive copy was added before removing `thinking`, `py -3.13 -m pytest -q -o addopts='' tests/test_task_scaffold_model_default.py tests/test_delegate_result_hygiene.py tests/test_scaffold_completion_contract.py`: **21 passed in 4.00 s**. `git diff --check` on the two edited source files exited 0. No staged files. |

| Live repository review | Functional; response sizing inefficient | Standard-default request `req_0559fbc5e0dd` used one Mimo 9B physical call, 796 input / 1353 output tokens, and returned `success=true`, `review_status=usable_advisory`, with a valid line-1 citation and correct ZeroDivisionError finding. It ignored the request for `YES/NO` and returned a long JSON review. Earlier explicit caps at 256 and 512 tokens truncated the model output (`req_7cfa77bb8c26`, `req_0766f644ccf4`); those were caller-selected caps, not proof of default-route failure. |

## Follow-up — fresh retrieval probe, 2026-12-19

| Area | Result | Evidence and limits |
| --- | --- | --- |
| RAG semantic retrieval | Degraded; irrelevant lexical fallback | Fresh `local_ai_rag search` request `req_3f3e68824881` on the registered workspace returned `success=true`, but `degraded=true`, `fully_indexed=false`, `retrieval_mode=lexical`, `semantic_fallback_reason=search deadline was exceeded`, with three weak/irrelevant snippets. No rerun or index refresh. This is additional practical evidence of retrieval timeout and poor fallback relevance. |

## Follow-up — RAG reranking and deadline regression, 2026-12-19

| Area | Result | Evidence and limits |
| --- | --- | --- |
| Live RAG embedding + reranking | Functional; degraded warning remains | Request `req_0b51d31908d3`, exact-symbol query `task_scaffold`, `top_k=1`: `fully_indexed=true`, embedding score 0.8282, `reranked=true`, reranker `OK`, returned relevant `tests/test_cloud_model_accelerators.py` chunk. Search took about 20.1 s and still reported `degraded=true`, `fallback=source_read_uncertain` despite `fallback_used=false`. Workspace listing `req_8b2300985b56` reports 3368 files / 225770 chunks; query completeness and source-read warning cause remain open. No reindex or retry. |
| RAG deadline and fusion tests | Pass after test-harness correction | First combined run exposed `test_hybrid_candidate_budget_scales_with_requested_page` mock rejecting the new `whole_word` kwarg from `repo_tools_workspace.py`. That test file was clean before the change; mock now accepts the optional kwarg. `tests/unit/test_search_mode_fusion.py tests/test_rag_search_deadlines.py`: **77 passed in 1.66 s**. |
| RAG retrieval hybrid tests | Pass | `py -3.13 -m pytest -q -o addopts='' tests/test_rag_hybrid.py`: **63 passed in 13.77 s**. |

## Follow-up — RAG source uncertainty status correction, 2026-12-19

| Area | Result | Evidence and limits |
| --- | --- | --- |
| RAG completeness reporting defect | Reproduced and fixed in checkout | A semantic search with a stored uncertain path returned `fallback=source_read_uncertain` and `degraded=true`, but `fully_indexed=true`. Root cause: `RAGSearchMixin.search` defaulted `fully_indexed` to true when this fallback label was absent from its degraded-status allowlist. It now recognizes the primary fallback and fallback list. Live request `req_0b51d31908d3` exposed the same contradiction. |
| Regression verification | Pass | Added `test_semantic_search_does_not_claim_complete_index_with_uncertain_path`; confirmed it failed before the fix, then `py -3.13 -m pytest -q -o addopts='' tests/test_rag_hybrid.py tests/test_rag_search_deadlines.py`: **76 passed in 12.84 s**. Checkout only; live Hub uses a separate staging checkout, so no runtime adoption claimed. |

## Follow-up — live artifact MCP contract, 2026-12-19

| Area | Result | Evidence and limits |
| --- | --- | --- |
| Artifact listing | Pass with truncation | `local_ai_artifact(action=list)` request `req_e19f34fd120c` returned three artifact metadata records and `truncated=true`; no continuation cursor exposed. An invalid `max_chars` argument was rejected before execution and corrected once. |
| Artifact get/slice | Contract failure reproduced | `get` of listed zero-byte `delegate:review` artifact `art_e6924b4b3e7b42652bbde763` returned terminal `output_contract_violation` (`req_0646cc4dc7b5`). `slice` of listed zero-byte async artifact `art_87fe25d690afdca023ec1c71` failed identically (`req_a8565f7544db`). Both calls are terminal; no retry. Exact MCP schema-to-handler mismatch unresolved. |
| Semantic review of RAG fix | Unusable advisory | `local_ai_task(action=review)` request `req_44b6f808f02e` returned `semantic_output_unverified`, `invalid_citation`; no model review accepted. Source-level predicate and failing-then-passing regression are the current evidence. |

## Follow-up — artifact backend versus MCP wrapper

Native fallback was used only after terminal, non-retryable MCP `get`/`slice` failures. Direct read of `art_e6924b4b3e7b42652bbde763` returned `success=true`, 512 requested text characters, `total_chars=5928`, `next_offset=512`, and the required text response fields. Thus API storage/read works for this artifact; MCP wrapper still rejects the output variant. Artifact list claimed `size_bytes=0` for this same non-empty artifact, a separate metadata inconsistency. Current-checkout `tests/test_artifact_projection_contract.py` now exercises successful `get` and `slice` projections with `error=null`: **6 passed in 2.90 s**. Current checkout strips null errors before validation, suggesting runtime/source drift, but exact live mismatch remains unproven. No runtime fix activated; live process uses a separate staging checkout.

Latest `local_ai_status`: Hub/Ollama online, `active_model=null`, GPU admission `background_lease`, VRAM nominal. Model-backed capability probes remain paused to preserve the active lease.

## Follow-up — bounded operational log tail

Direct read-only `/api/logs/tail?limit=20` request `7a5b7c643aaa41dabc0fe0b9e9a0a247` returned range `280709–283526`, `truncated=false`, snapshot end `283526`. Of 20 returned text lines, parser found at least 1 `ERROR` and 7 `WARNING` markers; 12 were continuation/unparsed lines, so these are marker counts, not exact event counts. Logs are not clean. An attempted cursor using `before=283526` was rejected as `invalid_log_cursor` (`2c35a157ed144da6964d8aa107bde811`); no further pagination attempt made.

RAG workspace listing request `req_9d6247880c83` returned three workspace rows from `total=29`, with `truncated=true` under the requested 1000-token response cap. This proves listing works, not complete inventory; no larger response was requested.

## Follow-up — live task actions and configuration, 2026-12-19

| Area | Result | Evidence and limits |
| --- | --- | --- |
| Effective code model configuration | Confirmed high-profile mismatch; ownership unknown | Bounded live `GET /api/config` shows `hardware.profile=high`, `fast_code=qwen2.5-coder:3b`, `heavy_code=mimo-v2.6:9b-q4_K_M`; provenance has no matching `fast_code` or `heavy_code` entry. Do not silently rewrite operator configuration or route. |
| Task route | Selection action works for one request | `local_ai_task(action=route)` request `req_1a076f742ed3` returned `success=true`, `routed=true`, mode `heavy_code`, input estimate 57 tokens, `local_selector_used=false`. Proves deterministic routing response only; no subsequent model task was run. |
| Task assistance classification | One simple case passed | `local_ai_task(action=assist)` request `req_a9d610f893f6` returned label `pass` and the matching evidence span for an alarm/technician fixture using `qwen2.5-coder:3b`. Single synthetic case; no broad accuracy claim. |
| Task assistance summary | Output omitted | Request `req_3f9e97935f32` returned success/advisory but `response_profile=minimal` omitted generated text. No quality conclusion. |
| Transcription | One clean synthetic fixture passed | Request `req_627d23bf7d2d` transcribed generated English TTS WAV to `The meeting starts at 9.`. One clean synthetic file only; does not test noisy speech, language coverage or real microphone capture. Temporary WAV cleanup was rejected by command safety policy, so cleanup is unconfirmed. |
| Code completion on active 3B | Invalid completion returned as successful inference | Request `req_19fc4060a8dd` returned `return return left + right` followed by an incomplete `if`; result had `validated=false`. This confirms output-quality defect remains. The API accepts no language/parser contract, so no syntax validity fix is claimed. |
| Code completion on installed 7B instruct | Empty completion failure | Request `req_e53130af8bf3` performed one measured inference then returned `Model returned an empty completion.`. No retry. |
| Code completion on installed base 7B | Blocked before inference | Request `req_25f2dcaad9a9` returned `target_vram_estimate_unavailable`, `operation_not_started=true`, `retryable=true`, `QueueFullError`. No retry or direct Ollama bypass. |
| Runtime endpoint smoke | Status works; guessed root routes absent | `GET /api/status` returned `success=true` and Hub/Ollama/model status fields. `GET /openapi.json` and `/api/health` returned 404; these guessed paths are not registered routes, not evidence that advertised health/status is broken. |
| Diagnostics and log cleanliness | Still blocked/unclean | Dashboard input access remains blocked by `GetCursorPos failed: Access is denied. (0x80070005)`. The bounded log tail has ERROR/WARNING markers; no clean-log claim. No API override used to expose gated diagnostic details. |
| GPU reservation | Active; preserved | `local_ai_coord(action=gpu_reservation_status)` request `req_876deaa513b8` reports generation `3bba7beb806f4338a87ab42918d9159a`, owner `hub-scheduler:33404`, state `active`, not expired/reaped. No release attempted while owner is active. |
| Activation boundary | Checkout only | The live Hub uses a separate staging checkout. No restart, runtime deployment, config mutation or model pull occurred; source fixes and tests in this checkout are not live fixes. |

## Follow-up — Python completion validation and current feature gates, 2026-12-19

| Area | Result | Evidence and limits |
| --- | --- | --- |
| Code completion root cause | Fixed in checkout | `local_ai_task` accepted a `language` argument but dropped it from the `/api/complete` payload; `complete_code` consequently returned every non-empty output as `success=true, validated=false`. MCP now forwards explicit language. For `language="python"`, the service parses assembled `prefix + completion + suffix`; invalid syntax returns `success=false`, `error_code=invalid_python_completion`, and withholds generated text/completion. `language="auto"` remains unvalidated. Syntax validation does not establish semantic correctness. |
| Completion regressions | Pass after red reproduction | New invalid-Python test failed before the source fix (`success` was true); explicit Python syntax validation, MCP language forwarding, and auto-mode disclosure now pass. `py -3.13 -m pytest -q -o addopts='' tests/test_code_completion_result_format.py tests/test_completion_model_routing.py tests/unit/test_code_completion_shared.py`: **27 passed in 3.33 s**. `git diff --check` passed on the completion source, wrapper, tests and this report. |
| Live automation action | Rejected before opening session | `local_ai_task(action=automation, op=open, mode=isolated)` request `req_ed4bb85ad231` returned terminal HTTP 409 `task is not active`. `local_ai_coord(task_list)` request `req_47a61d3d0671` independently lists `local-ai-hub-feature-coverage-2026-12-18` as active. No automation session opened; task-state mismatch remains unresolved. |
| Current capability readiness | Enabled, but not proof of operation | `local_ai_status` request `req_dbfb3bd1d809` reports Hub 8.2.1 / Ollama online, Qwen 2.5 Coder 3B active, high profile, all 13 listed capabilities available, nominal fresh VRAM telemetry, and `gpu_admission_state=outcome_unknown`. No model feature call was made from this state. |
| Current GPU fence | Active; preserved | `gpu_reservation_status` request `req_a5539102399e` reports generation `5886a808d5fe40a6852b703cafa7d9ad`, owner `hub-scheduler:33404`, active and unexpired. No release attempted. |
| Current telemetry and logs | Telemetry fresh; sampled logs still not clean | One-day telemetry request `791cdd84ea4843bbad6f74511564aa3a` reports `generated_at=2026-12-19T09:40:47.824483+01:00` (08:40:47 UTC); clock check at 08:41:09 UTC was 22 seconds later. It includes 25 error fingerprints and 409 events; `ollama/benchmark` has one error and `/api/task/scaffold` one `http_error`. Fresh bounded log request `105adde6fb4c47ada181ea4d14384f64` still reports snapshot/range `280709–283526`, `truncated=false`, `has_more=true`. Text keyword matching found 7 ERROR and 7 WARNING matches, but these are not canonical event counts. The log page has not advanced with telemetry; logs are not clean. |
| Runtime adoption | Not done | Code changes and tests apply to the shared checkout only. Runtime source is separate staging; no restart, deployment, or config change. |

## Correction — live completion language contract remains blocked, 2026-12-19

| Area | Result | Evidence and limits |
| --- | --- | --- |
| Live Python completion contract | Rejected before inference | One `local_ai_task(action=complete_code, language="python")` request was rejected with terminal HTTP 400 `language is not valid for action='complete_code'`; the live allowed-argument list omits `language`. No model call or usage occurred. The current checkout wrapper now forwards the field, but the live staging contract cannot reach that fix. |
| `operation_contracts.py` source identity | Diagnosis blocked | Hub source slice hash `9d63c82b089c2810ef169b9762fb87b229f8a63b93c935324251411980b6e173` did not match SHA-256 `6f6b884ca02bc6aaa0751b736286c39fc4c28ecc0cf745303ec1d0b89a4f848c` of `HEAD:src/local_ai_hub/operation_contracts.py` (Git blob `4b11acc72dcc00e2725eb02cc5a11316d82ea731`). No slice continuation or further source search was made. Root cause for live argument rejection remains unverified. |
| Candidate verification boundary | Focused code/test snapshot bound; whole checkout unverified | Repeated targeted run: **27 passed in 3.18 s**. SHA-256 before/after remained identical for `service_code_assist.py` `b1b89c16c6ac34c6c27be0d04b19dbbe705137f3e522031f496db9283c83db05`, `mcp_tools_task.py` `45ce58ce8cb86ca53282db42108c20945a5f8ac97d63739a0a4520b933e0bc3c`, and `test_code_completion_result_format.py` `e9e50d170b6a63a2b1a8e8569aad752b6b88490d6c4d9e12a8b86e72b492786d`. `git diff --check` passed for these files and this report. Shared checkout remains heavily dirty; no candidate-bound `review_diff` receipt is available, none was requested. This proves only the focused code/test snapshot, not whole-checkout acceptance. |

## Follow-up — compression and benchmark actions, 2026-12-19

| Area | Result | Evidence and limits |
| --- | --- | --- |
| Local compression | One factual summary passed | `local_ai_task(action=compress)` request `req_b65393958a9c` used Mimo 9B, one chunk, estimated 70 input / 58 output tokens. Output preserved build failure, single successful rerun, time, next action, and unknown-outcome warning. One synthetic fixture only; not broad summarization quality. |
| Configured model benchmark | Partial failure | `local_ai_task(action=benchmark)` request `req_efe5781c00bf` returned Qwen 3B result `success=true` in 4,338 ms; Mimo 9B reached its output limit in 2,852 ms, so the overall benchmark returned terminal `model_output_truncated`, `retry_count=0`. No retry or poll. |
| Hardware benchmark | Measurement envelope failed after generation | Request `req_c8543a7b3971` used Qwen 3B and generated 2 tokens; response returned `success=false`, `budget_too_small`, `truncated=true`, with `next_action=request_larger_response_budget`. It exposed telemetry (TTFT 2,364 ms, 187.13 tokens/s, peak device VRAM 1,123,024,896 bytes), but this failed/truncated result is not accepted as a completed benchmark. No replay with a larger response budget. |
| Evaluation report | Route works; quality gate correctly holds | `local_ai_task(action=evaluation_report)` request `req_36549e83f381`, seven-day window: 100,057 events / 774 inference events, 0 matched tasks, 0 quality-evaluated records. `summary_cache_stale=false`, report complete; verdict `insufficient_evidence`, gate `hold` (`minimum_matched_tasks=10`). This verifies reporting and the hold decision, not model quality. |
| Python scaffold | Empty-result failure | Explicit 3B `local_ai_task(action=scaffold)` request `req_e3d9cb8e5c15` returned terminal HTTP 500 `Model returned an empty scaffold.`, `validated=false`. No retry. |
| Browser task | Partial capture, no answer | `local_ai_task(action=browser)` request `req_08f472b075d9` opened the local status URL and returned `success=true`, `truncated=true`, with warning that some page requests were blocked or unavailable. No version/online answer was returned. No retry. An initial shape error using `question` was rejected before browser work. |
| Task routing | Context-based route passed; mode may be overqualified | `local_ai_task(action=route)` with `context` routed both a 31-token summary case (`req_8ce906ccb662`) and a 20-token classification case (`req_40ae0477ec04`) to `heavy_code`; `local_selector_used=false`, no inference. `prompt`-only request `req_ac82140a1d64` returned `routed=false`, `estimated_tokens=0`; `text` is invalid for this action. The heavy route for simple summary/classification seems overqualified, but route-only evidence cannot prove actual model cost or expected policy. |
| Current readiness snapshot | Transiently stale | `local_ai_status` request `req_7317b74618d1` returned cached snapshot age 30,732 ms with `snapshot_stale=true`, `retryable=true`, and `gpu_admission_state=outcome_unknown`. The independent reservation status `req_874a248d09a3` was free. No status retry or model call followed. |

## Follow-up — reasoning budget and log lag, 2026-12-19

| Area | Result | Evidence and limits |
| --- | --- | --- |
| Reasoning action | Incomplete, terminal budget exhaustion | New bounded `local_ai_task(action=reason)` request `req_c8e8a047eb06` used Mimo 9B, one physical call, 524 input / 64 output tokens, zero retries. It exhausted `output_tokens`, returned `execution_budget_exceeded`, `incomplete=true`, `outcome_unknown=true`, `retryable=false`. No status/result poll or replay. |
| Fresh error telemetry | Reasoning errors remain | One-day report request `1c83595469704cb2a1f8ee27ce9d0d57`, generated `2026-12-19T09:46:27.578579+01:00`, shows 411 events and 25 fingerprints. `delegate:reasoning` generic `Error` fingerprint count is 28; `last_seen=1797669962.4088206` aligns with the request time, but the fingerprint has no request ID. |
| Bounded log tail after reasoning failure | Still does not reach telemetry events | `GET /api/logs/tail?limit=20`, request `e9e5b4d13db548c3b45c95d4db137c99`, still returns snapshot/range `280709–283526`, `truncated=false`, `has_more=true`. Text search sees 7 ERROR and 7 WARNING matches, not canonical event counts. The new reasoning error is not evidenced in this tail; logs are not clean. |
| GPU fence after incomplete reasoning | Active; preserved | `gpu_reservation_status` request `req_a772e322b5df` reports generation `7ad51af8ca944a8c9c64325b5e57b6c4`, owner `hub-scheduler:33404`, active and unexpired. `local_ai_status` request `req_dc09f72ccc72` reports `gpu_admission_state=outcome_unknown`. No release or further inference. |

## Follow-up — review and second-opinion action contracts, 2026-12-19

| Area | Result | Evidence and limits |
| --- | --- | --- |
| `second_opinion` live action | Runtime schema rejects advertised action | `local_ai_task(action=second_opinion)` request was rejected before inference: `task is only valid for actions [...]`, and the runtime allowed-action list omitted `second_opinion` despite the tool enum exposing it. No model call. No source investigation due the prior HEAD/source hash mismatch instruction. |
| `review` live action | Usable advisory; citation quality weak | Request `req_5c3584a9a419` used Qwen 3B, `success=true`, `review_status=usable_advisory`, `admission_state=degraded`, no retries. It correctly identified `return a - b` as violating sum requirement, but cited only line 1 (`def add(a, b):`), not faulty line 2. One synthetic case; no broad review quality claim. |
| Readiness after review | Admission returned available | `local_ai_status` request `req_dc481b0494d8` reports admission available and nominal VRAM; `gpu_reservation_status` request `req_927ffe739ed8` reports free. No further inference in this probe. |

## Follow-up — exploration output and model unload, 2026-12-19

| Area | Result | Evidence and limits |
| --- | --- | --- |
| `explore` preflight budget | Rejected before model call | Request `req_6f3f0b2a5834` used my test harness limit of 256 input tokens; Hub returned `execution_budget_exceeded`, `operation_not_started=true`, `request_not_sent=true`, zero model calls. This is a harness misconfiguration, not a feature failure. |
| `explore` practical inference | Failed twice; stopped | Corrected request `req_e95efef58d60` used Mimo 9B, 501 input / 64 output tokens, and ended `model_output_truncated` (`stop_reason=length`). Narrowed to an eight-word answer in `req_e7317bbbbcb3`: 488 input / 48 output tokens, same terminal truncation. No retries within either request; no third attempt. |
| Post-inference unload snapshot | Ollama reports no loaded models | Bounded local `/api/ps` read returned an empty model list. `nvidia-smi` listed desktop processes but reported GPU memory as `[N/A]`, so this snapshot cannot establish placement or VRAM use. |

`explore` is exposed/enabled but returned no usable answer on either bounded practical prompt. It routed to `mimo-v2.6:9b-q4_K_M`, despite readiness previously naming Qwen 2.5 Coder 3B as active. No live runtime restart or deployment change was made.

## Follow-up — speech transcription fixture, 2026-12-19

| Area | Result | Evidence and limits |
| --- | --- | --- |
| `transcribe` argument contract | Corrected preflight rejection | Request without an execution budget was initially sent with unsupported top-level `timeout_seconds`; Hub rejected before inference and returned the allowed arguments. The corrected request used `execution_budget.timeout_seconds`. |
| `transcribe` practical run | Completed; one word mistranscribed | Generated a 3.51-second Windows SAPI fixture: “The service starts after the durable write succeeds.” Request `req_e7957c24522f` used `whisper:base`, made one physical call, and returned complete English segments. It heard “write” as “right” (1 substitution in 8 words), changing meaning. One synthetic clip only; broad accuracy remains unverified. Temporary WAV was removed after the run. |


## Follow-up — vision fixture and bounded JSON, 2026-12-19

| Area | Result | Evidence and limits |
| --- | --- | --- |
| `vision` argument contract | Corrected preflight rejection | Initial request included unsupported `max_tokens`; Hub rejected before inference. Action schema permits `execution_budget.max_output_tokens`. |
| `vision` default output | Failed at a deliberately small output cap | Request `req_b25fab2d1d96` recognized the image content in its raw artifact but hit all 64 output tokens and returned `vision_output_invalid` with an unterminated JSON string. Artifact slice `req_8a61048f557a` shows accurate shape/color/position summary prefix, cut before JSON closure. |
| `vision` constrained output | Pass | Request `req_e63fa8d2756c` used the same PNG and a one-field JSON schema; Mimo 9B returned valid structured output `A red square and a blue circle.` Usage: 114 input / 13 output tokens, one physical call, no retry. One synthetic image only. Temporary PNG removed after the run. |


## Follow-up — bounded assistance classification, 2026-12-19

| Area | Result | Evidence and limits |
| --- | --- | --- |
| `assist` input contract | Strict action-specific validation | Preflight rejected missing `purpose`/`task_kind`/`text`, long or sentence-like `purpose`, `max_tokens < 64`, missing 2–12 classification labels, and `fields` on `classify`. No model call occurred until corrected. The generic tool enum did not communicate these action-specific constraints; validation errors did. |
| `assist` live classification | Mixed; sensitive to label/prompt wording | Qwen 3B request `req_7d16fc582cf1` classified a compliant durable-write statement as `noncompliant` (313 input / 35 output tokens). A clearer requirement-and-case prompt with `meets_requirement`/`violates_requirement` labels returned `meets_requirement` in `req_616f6245d8da` (335 / 38 tokens). One contrasting synthetic pair; both responses advisory-only and no tools executed. |

## Follow-up — assisted extraction and summary, 2026-12-19

| Area | Result | Evidence and limits |
| --- | --- | --- |
| `assist` extraction | Failed closed on one simple fixture | Request `req_52976748c03a` for `city="Prague"` returned `assist_unverified_output` / “Model output failed source and shape validation.” No unverified extraction was returned; one sample, no retry. |
| `assist` summarization | Pass | Request `req_cb28034a480c` summarized “Three users tested. Two passed. One failed.” as “Two users passed and one user failed.” It preserved the counts; one short sample, advisory-only (310 input / 31 output tokens). |


## Follow-up — prompt evaluation, drift, and log visibility, 2026-12-19

| Area | Result | Evidence and limits |
| --- | --- | --- |
| `prompt_eval` | Pass; template only | Request `req_2544f0260ae2` substituted `{text}` correctly, listed `text` as applied, estimated 26 tokens. This action rendered a prompt; it did not run inference or score answer quality. Initial request was rejected because `execution_budget` is not accepted for this action. |
| `eval_drift` | Baseline only | Request `req_7959e8fce185` reported default suite 2/2 passed and quality-passed, but `comparison_reason=model_identity_changed`; no drift comparison was established. |
| Current one-day evaluation telemetry | Fresh snapshot; insufficient evidence | `req_a383bddfe52d`, generated 2026-12-19 09:08:54 UTC: 58,866 events, 419 inference events, 0 matched tasks, 0 quality-evaluated records; verdict `insufficient_evidence`, gate `hold`. This is not a log-tail query and does not prove logs are clean. |
| Detailed diagnostics toggle | Still unavailable | Local AI Hub window was enumerated, but Windows automation failed at `GetCursorPos failed: Access is denied. (0x80070005)` before an interaction. No caller-side diagnostics override used. Current raw log cleanliness remains unverified. |


## Follow-up — extraction grounding after larger output budget, 2026-12-19

| Area | Result | Evidence and limits |
| --- | --- | --- |
| `assist` extraction, 128-token cap | Still failed closed; not an output truncation | Request `req_a3790d37bee6` used Qwen 3B, 156 input / 54 output tokens. Explicit city extraction returned `assist_unverified_output`, `validation_reason=invalid_source_span`, `coverage.complete=false`, and unresolved `city`; no value escaped validation. No retry. This suggests source-span grounding is the limiting contract on this fixture, not the earlier 64-token cap. |


## Follow-up — evaluation suite and record contract, 2026-12-19

| Area | Result | Evidence and limits |
| --- | --- | --- |
| `eval_suite` | Pass | Request `req_cb56d1a9a067` ran one isolated case on Qwen 2.5 Coder 3B. Expected `Prague`; actual `Prague`; 1/1 quality pass, 216 ms, 2 output tokens. One case only; digest is backend-reported installed, not independently verified. |
| `evaluation_record` | Rejected for test cohort | Request `req_c287b7b927c0` returned `cohort must be hub_on or hub_off` for `feature-audit-synthetic`, terminal and non-retryable. Response did not report `mutation_applied`; effect is unconfirmed, so no retry or second write. Safe practical recording blocked because no isolated test cohort is accepted. |


## Follow-up — one-day telemetry delta, 2026-12-19

The refreshed one-day report (`result_id=4ae478d71f6ec1ad`) was generated at 09:22:31 UTC. Window changed to 58,927 events and 416 inference events. Evaluation result did not change from `insufficient_evidence` / `hold`; this is aggregate telemetry, not a raw log tail or proof of clean logs.

## Follow-up — live batch, GPU reservation recovery, and response projection, 2026-12-19

| Area | Result | Evidence and limits |
| --- | --- | --- |
| `batch` live inference | Pass after budget correction | `req_9a1ba8897630` ran two independent tasks in order: `17 + 25` -> `42`, France capital -> `Paris`. Two model calls on `mimo-v2.6:9b-q4_K_M`; 913 input / 106 output tokens; no retries or fallback. A preceding request with 200 input tokens per call was rejected before inference (`req_d0ace7efa6fa`), so the per-call limit must include Hub prompt overhead. |
| `transcribe` | Pass on a short synthetic fixture | Windows SAPI generated a 3.084-second English WAV outside the repository. `req_882a85f2a7ac` used model `base` and returned the exact sentence “The lighthouse stands near the northern coast.” A first call with unsupported `timeout_seconds` was rejected at schema validation before inference; the corrected call omitted that argument. |
| Stale GPU reservation | Recovered | After restarting the HTTP service, `req_569635af57ee` failed before inference with `gpu_capacity_unknown`. Status `req_28667b7a31a6` showed expired generation `ec740aa4a4ef445988fe2e48b4bb3a95`, owner `hub-scheduler:33404`, no blocking leases; PID 33404 was absent. User had authorized removal. `req_a3afad5a056c` released it; `req_7c8600a9f0` confirmed state `free`. A new one-item batch then passed (`req_fa6e92697aca`, answer `42`, one model call). |
| Batch response `thinking` field | Confirmed output defect; live fix unverified | Live result `req_fa6e92697aca` included a `thinking` field containing model reasoning. Added a narrow batch projection filter in `src/local_ai_hub/mcp_tools_task.py` and regression test `tests/test_mcp_task_batch_projection.py`; focused test passed (`1 passed`). The live MCP response still included `thinking` after the HTTP service restart, so this source change has not been proven active on the connected MCP path. |
| Synthetic audio cleanup | Incomplete | The attempted deletion of the exact temporary WAV path was rejected by the host command policy; the small fixture remains in the Windows Temp directory, outside the repository. |
| Post-restart readiness | Hub online; accelerator status degraded | `req_bb31b1f4963e` reported Hub 8.2.1 online, Ollama online, `active_model=null`, accelerator dependency degraded, and external reservation before authorized cleanup. No broad runtime or full feature acceptance follows from this status. |


## Follow-up — draft contracts, task actions, and live diagnostics, 2026-12-19

| Area | Result | Evidence and limits |
| --- | --- | --- |
| `speculative_draft` invalid Python | Fixed in workspace source; focused regression passes | Live calls `req_24b5a1ff6fe8` and `req_e2b28ea33322` returned malformed Python with `success=true`, `syntax_valid=false`. Source now returns `success=false`, `error_code=invalid_draft_syntax`, keeps draft and syntax error, and skips test work. `python -m pytest -q tests/test_speculative_draft_and_split.py::test_speculative_draft_failures_never_run_or_claim_validation` passed (1 test). Live MCP still needs to load this source change before runtime fix is verified. |
| `complete_code` | Pass with prefix contract | A natural-language prompt was first sent as a code prefix and produced unusable completion (`req_dbba80fba784`); this was invalid test input. With actual Python prefix `def add(a: int, b: int) -> int:\n    `, Hub returned `return a + b` (`req_b32180b35a1f`). The live action rejected `language` although workspace handler has a language field; runtime/schema parity remains uncertain. |
| `scaffold` | Blocked before inference | `req_cac02f5cc987` rejected configured model with `invalid_model`, `operation_not_started=true`, `terminal=true`, `retryable=false`. No same-operation retry. |
| `automation` | Blocked by task gate | `req_a419edaec42b` rejected the active feature-coverage task as `task is not active`; heartbeat then confirmed task status active (`req_be3159f5695a`). No window was opened. |
| Detailed telemetry and logs | Enabled via dashboard; logs are not clean | Dashboard warned detailed telemetry may retain sensitive request content; user had explicitly authorized enabling it. Service Logs snapshot showed 164 entries / 250 lines: 8 errors, 121 warnings, 34 info, 1 unclassified. Errors include task checkpoint / project-task validation (`RuntimeError`, `RepoPlanValidationError`) and `repo/find_files` `IndexError` from the `hub-goal-candidate` staging checkout. Warnings include repeated code-index `TimeoutError`, one `MemoryError`, and noncanonical checkpoint payloads. Snapshot's last visible entry was 10:37; timestamps omit dates, so exact recency and current-only cleanliness remain unverified. |
| `scaffold` with explicit active model | Pass | After the default route failed before inference with `invalid_model` (`req_cac02f5cc987`), a new request pinned to currently active `mimo-v2.6:9b-q4_K_M` returned the requested minimal `add` module (`req_db9c1c7a5618`). `success=true`, `validated=false`; syntax is visibly valid, but no test suite ran. |
| `explore` | Failed closed on output limit | Two short requests (`req_cdf2a01a0cf9`, `req_bba22ffe4ff1`) were marked `model_output_truncated` / `success=false` at output caps 96 and 192. First response contained two plausible edge cases despite error status; action reliability remains poor and no further retries were made. |
| `reason` action availability | Live schema mismatch | The advertised tool enum includes `reason`, but the live handler rejected it as invalid and listed allowed actions without `reason`; no inference started. |
| `route` action | No route selected | Request `req_4bb1586efc5e` returned `success=true`, `routed=false`, `estimated_tokens=0`, and empty evidence. This verifies handler response only; it did not demonstrate configured routing. |
| Logs after current live checks | Snapshot unchanged | Dashboard refresh still showed 164 entries, 8 errors, 121 warnings, 34 info, 1 unclassified; latest visible log remained 10:37. It does not show whether events after that time were ingested. |

## Follow-up — explicit model routes, exploration, and retrieval timeout, 2026-12-19

| Area | Result | Evidence and limits |
| --- | --- | --- |
| `scaffold` | Pass with explicit active model | `req_db9c1c7a5618` returned valid minimal `add` code with model `mimo-v2.6:9b-q4_K_M`; `validated=false` and no tests ran. Implicit model routing still fails `invalid_model` (`req_cac02f5cc987`). |
| `explore` | Pass at sufficient output budget; low budgets fail | `req_0c4e74e2837d` returned two specified edge cases at 512 tokens; two earlier short explorations at 96/192 tokens failed `model_output_truncated` (`req_cdf2a01a0cf9`, `req_bba22ffe4ff1`). `req_85d96ed432fe` returned a useful two-file interface and test suggestion. Advisory only; no code was created or tested. |
| `reason` | Unavailable in live handler | Typed tool enum advertises `reason`, but runtime rejected it and listed allowed actions without it; no model call started. |
| `route` | Handler pass, routing unverified | `req_4bb1586efc5e` returned `routed=false`, no evidence, zero estimated tokens. |
| RAG search / reranking | Live timeout | Initial `limit` argument was rejected by schema; corrected to `top_k=3`. Request `req_67c9e936ad12` then returned 504 `deadline_exceeded`, `reranker=DEADLINE_EXCEEDED`, `lexical_fallback=not_used`, `results=[]`, `retryable=false`. Same request was not repeated. |
| Log freshness | Still stale after refresh | At local time 11:09 +01:00, dashboard's latest snapshot remained at 10:37 and counts stayed 164 entries / 8 errors / 121 warnings. Follow mode is enabled, but new log ingestion has not yet been confirmed. |
| Focused `speculative_draft` regression module | Pass | `python -m pytest -q tests/test_speculative_draft_and_split.py` passed all 11 tests in 11.16 s. This is a focused module run, not full repository suite. |

## Follow-up — review output validation, 2026-12-19

| Area | Result | Evidence and limits |
| --- | --- | --- |
| Live `review`, default text path | Confirmed false positives | Two models marked a valid `add(a, b) -> a + b` function as a defect while returning `success=true`: Mimo `req_bead875fc71c`, Qwen 3B `req_275680fc922e`. These were advisory model outputs, but the default text path did not reliably fail closed. |
| Live structured `review` | Rejected unusable reports | Qwen requests `req_f6405152913d` and `req_f37e2b75bf42` returned `success=false`, `semantic_output_unverified`, `review_status=requires_verification`; citation checks rejected both. They did not return an actionable review. |
| Default review contract fix | Implemented in workspace source | `mcp_tools_task.py` now permits free-text reviews only when caller explicitly sets `format="text"`; default review requires structured validation. Regression test changed to require default rejection. `python -m pytest -q tests/test_audit_review_delivery_quality.py tests/unit/test_mcp_canonical_semantic_context_responses.py` passed (55 tests). Live MCP still needs safe runtime adoption before this source change is verified there. |

## Follow-up — current live retrieval and review, 2026-12-19

| Area | Result | Evidence and limits |
| --- | --- | --- |
| Runtime readiness | Pass | `local_ai_status` request `req_4f401f9b2323`: Hub 8.2.1 online, Ollama online, active model `mimo-v2.6:9b-q4_K_M`, `degraded=false`, GPU admission available, VRAM nominal. This supersedes older `active_model=null` snapshots for the time of this check. |
| Semantic RAG retrieval, durable-write query | Failed over to degraded lexical retrieval | Request `req_dc3a3b64eed5` returned `semantic_fallback=deadline_exceeded`, `retrieval_mode=lexical`, `degraded=true`, `fully_indexed=false`, `fallback=source_read_uncertain`; three FTS excerpts did not answer the semantic question. |
| Semantic RAG retrieval, reranker-deadline query | Same failure on distinct query | Request `req_2f3a2bcfc019` again returned `semantic_fallback=deadline_exceeded`, `retrieval_mode=lexical`, `degraded=true`, `fully_indexed=false`, `fallback=source_read_uncertain`; two FTS fragments did not explain reranker deadline handling. These are separate prompts, not a replay of either query. |
| RAG deadline and quality contracts | Focused tests pass | `python -m pytest -q tests/test_rag_search_deadlines.py tests/test_rag_quality_contract.py tests/unit/test_rag_semantic_only.py`: 49 passed, 1 skipped. Skip is the opt-in latency/memory benchmark (`RAG_BENCHMARK=1`); unit coverage does not explain the live semantic timeout. |
| Default live `review` output validation | Fails closed; quality still insufficient | Request `req_c5b1f488e830` reviewed valid `is_even` code, routed to `qwen2.5-coder:3b` despite readiness naming Mimo as active. A malformed finding was rejected as `semantic_output_unverified`, `success=false`, `review_status=requires_verification`, `retryable=false`. No false positive escaped validation; no usable review was returned. |

## Follow-up — current operational log tail, 2026-12-19

Read-only local `/api/logs/tail?limit=250` snapshot: 250 lines, `snapshot_end=286268`, 8 ERROR, 121 WARNING, 34 INFO, 0 DEBUG. Last error: 09:48 UTC, `RepoPlanValidationError` on `/api/agent-state/tasks`. Error rows: six Agent OS task/plan validation failures, one `RuntimeError` on `/api/agent-state/tasks`, one `IndexError` on `/api/repo/find_files`. Latest visible entries are around 10:37 UTC; snapshot includes repeated noncanonical checkpoint warnings. No claim that logs are clean. Current tail contained no RAG error line, despite two live RAG deadline fallbacks; that fallback is not evidenced in this log slice.

## Follow-up — repository file inventory endpoint, 2026-12-19

| Area | Result | Evidence and limits |
| --- | --- | --- |
| `repo/find_files` live route | Pass on current root | Read-only POST to `/api/repo/find_files` for the exact existing `tests/test_automation_integration.py` path returned `success=true` and one match. This does not reproduce the historical staging-checkout `IndexError`. |
| `find_files` focused tests | Pass | `python -m pytest -q tests/test_repo_tools.py -k find_files tests/unit/test_find_files_freshness.py`: 12 passed. Covers inventory filtering, incomplete inventory fail-closed behavior, and cache freshness. |

## Follow-up — automation task-state gate fix, 2026-12-19

| Area | Result | Evidence and limits |
| --- | --- | --- |
| Automation task-state guard | Fixed in workspace source | `_handle_task_automation` compared canonical Agent OS task states against `{"planned", "running"}`. `TaskStatus` defines `PLANNED="planned"` and `ACTIVE="active"`; `running` is not a state. Regression test failed before fix for both `active` rejection and `running` acceptance. Guard now uses `TaskStatus.PLANNED` / `TaskStatus.ACTIVE`. |
| Automation integration tests | Pass | `python -m pytest -q tests/test_automation_integration.py`: 18 passed. Covers write authorization, canonical planned/active states, rejection of completed/legacy running states, and existing broker/session integration fixtures. |
| Live automation | Still blocked/unverified | Workspace fix has not been adopted by connected MCP runtime. Prior live request rejected active task; dashboard config still has `allowed_targets=[]` and no task-owned session. No target added and no window opened. |

## RAG vector pagination, 2026-12-19

SQLite used only the workspace and embedding space prefix for the expanded OR. Row comparison lets it seek on path and chunk number as well. A read-only scan of the same snapshot with 512-row pages returned identical ordered digests of all 225,770 keys, vectors and content hashes. One baseline run took 21.38 s and one subsequent run took 1.47 s. These SQL timings include hashing and may reflect warm caches.

The new instruction-count regression failed with the old predicate restored in memory. With the fix, 115 tests passed across test_rag_quality_contract, test_rag_search_deadlines, test_rag_hybrid and unit/test_rag_semantic_only with RAG_BENCHMARK=1 and -n0. The synthetic 16,384-row median changed from 114.017 to 59.802 ms across three samples each. Smaller sets showed no speedup.

The checkout's uncached vector search returned src/local_ai_hub/rag_retrieval.py chunk 4 first in 2.15 s using that stored vector as input and fixture route identity against read-only local data. The first reporting script requested a missing score field, so the ranking assertion was repeated under profiling. Source uncertainty remains. Embedding generation, reranking and live adoption are unverified. Model requests req_1510ae7bc23f and req_e59e7d90ac7b reported gpu_outcome_unknown. Reservation req_74b2f286dacd had a live scheduler owner, PID 34856.

## CPU embedding and reranker recovery, 2026-12-19

Used checkout RAGStore, installed venv, local pinned Harfusha BGE small and BGE reranker v2 M3 code models, offline CPU overrides in process, temporary index and three Python fixtures. A small adapter called EmbeddingModel.encode directly. No production config changes. The first run found mathops.py but used heuristic ranking when Windows refused the reranker load (1455, commit limit). Available commit headroom was about 2.8 GB shortly afterwards.

After headroom increased to 9.9 GB, a fresh isolated run indexed three chunks in 12.709 s. A transaction question ranked db.py first (15.192 s), then a square question ranked mathops.py first (1.283 s). Both used SentenceTransformers and Torch CPU with reranked=true, no fallback. This excludes live scheduler, CUDA and MCP.

A separate deterministic regression demonstrated cached failed ranking despite backend recovery. The checkout now excludes failed reranker results from search cache. Regression failed before and passed after, including a third request hitting recovered cache. 34 focused rerank/cache/fallback/deadline tests passed. Installed service still had old pagination and automation code at inspection. No runtime replacement or restart during the queued foreground request.

## Installed runtime update and live probes, 2026-12-19

At zero queued and zero inflight jobs with available GPU admission, backed up the three installed modules to C:/Users/Adam/AppData/Local/Temp/hub-rag-rollback-97e2jsfn. Replaced only rag_search.py, rag_retrieval.py and http_api_identity.py under .venv/Lib/site-packages/local_ai_hub and ran tools/service.py restart. Installed Git blob IDs matched checkout (27db8b62, 440a9450, 749e6b61). This direct local update can be superseded by package installation. PID 34856 stopped and PID 29816 started on port 11435. Despite clean process exit, hub.log reported async_jobs shutdown RuntimeError at 23:39:30. No confirmed cause yet.

Active task automation reached target_denied on about:blank (req_45e786762a37), confirming the state check no longer rejects the task. Live RAG searches req_40097c93dcf7, req_44eaae04d3ea and req_04f6fb0ecbee all fell back to lexical retrieval due to gpu_reserved. A separate reservation snapshot req_0aa4ffa3aa0b showed free, which cannot establish admission during inference. CUDA embedder loaded, reranker unloaded at status check. Agent OS task_get req_90f894d3e949 transport outcome unknown before restart.

Checkout-only follow-up in search_modes.py preserves embedding error code, retryability and failure kind on lexical success. 27 targeted deadline, embedding failure, shutdown and close tests passed, 130 deselected. No second restart.

## Pinned embedding model admission, 2026-12-19

With OpenCode priority active, cached_snapshot returned no weights because the installed revision lacked refs/main. The trained embedding now uses the loader's offline revision and manifest verification for its admission estimate. Real local weights 133462128 bytes, estimate 937257296 bytes. Two red regressions now pass, covering the selected snapshot and failed verification. One scheduler dispatch test initially timed out at three seconds, passed in isolation and again in a 43-test run covering OpenCode priority, auto embedding, scheduler timing and RAG deadlines. The intermittent delay is unresolved.

Backed up installed embeddings.py and search_modes.py in Windows Temp hub-embedding-rollback-uukhp8qh. Deployed only the pinned snapshot hunk into the installed encoder and the tested search_modes.py. Supervisor restarted with zero queued/inflight. PID 16688 started at 23:46:19. Previous async_jobs shutdown error did not recur in this log slice. req_1c8adbdc6f25 confirmed embedding_error_code and embedding_retryable on lexical fallback. Former PID 29816 was absent, its reservation expired with no blocking leases (req_6f36fcf056b3), and release succeeded (req_bbd270da5187).

Live query req_ef6aeff123bb returned 504 after 31.49 s with reranker_deadline_skipped. Status confirmed sentence-transformers on CUDA and unloaded reranker. req_2b84ac8a987d returned lexical fallback with gpu_reserved. req_faeb057f359e showed a different active reservation owned by the new scheduler. Subsequent scheduler status reported outcome_unknown. No live CUDA reranking pass claimed.

With free reservation at preflight, req_7831bf0ace09 still returned 504 in 35.32 s before reranking. Profiling installed .venv RAGStore with a stored vector and fixture route in read-only mode measured 6.03 s inside _search_uncached, including 5.11 s in SQLite fetchmany. This excludes fixture setup, live encoder and reranker. The expected rag_retrieval.py chunk 4 ranked first. Separate live chunking query req_53f0c180decb used lexical fallback (gpu_reserved). End-to-end timeout attribution is incomplete.

## Interrupted vector scans

Two red tests exposed metadata queries after scan timeout and cancellation. The checkout now stops before ranking partial pages, reports cancellation separately, and does not present an expired empty search as success. Updated two previous expectations for those outcomes. On the local read-only index with known vector and fixture route, the installed baseline returned three partial rows as success at 1.342 s / 0.639 s for 0.25 s / 0.5 s budgets. Checkout returned zero results and deadline_exceeded at 0.251 s / 0.527 s. The separate search wrapper used remaining time for lexical results in 0.334 s total. Single observations with different cache warmth, excluding model load.

Seven modules with RAG_BENCHMARK=1 initially reported 198 passed, one failed language enrichment check and one skip. Enrichment passed 12 standalone runs. With a unique pytest base directory, 199 passed and only the Windows symlink privilege check skipped. Cause of transient failure unconfirmed. git diff --check passed on the three affected files. Deployment preflight deferred during active inference.

## 2026-12-20 local runtime follow-up

With scheduler idle, deployed the tested rag_retrieval.py into the installed environment. Read-only replay using the known vector and fixture route returned deadline_exceeded and zero results at 0.276 and 0.508 seconds for 0.25 and 0.5 second budgets. No real encoder or reranker in this measurement.

PID 27228 still logged a code-index batch timeout and four demand-selection timeouts. Isolated three existing source changes in the installed preprocess_code_index.py (optional recent-path evidence, optional usage write, continue other files after a singleton timeout). Ten seeding tests passed on source and ten with the isolated candidate in the installed package. The main log for PID 42244 from 00:00:43 to 00:03:48 showed no warnings. No evidence that all affected projects finished indexing. Rollback copies under Windows Temp in hub-deadline-rollback-3x8ym1h_ and hub-index-rollback-5asxdnsb.

Live review req_03d73a53111d passed correct integer parity, req_c34a1c6d0f61 identified division by zero but repeated the issue (MiMo). Qwen 3B admission rejected twice with vram_budget_after_unload (req_f896b3581091, req_1dc0de185675). req_52d59f4342bc ran and returned an incorrect empty-list explanation with a decoded form feed marked usable. Added decoded control-character validation for title and body. Three red cases before fix, 52 passed across consistency and delivery after fix. Replayed that original result against source and installed package, both returned unusable malformed_finding index 1. Deployed only the guard line with idle scheduler, backup hub-review-rollback-ru5zd4ez. PID 48088 started, HTTP status available. This does not detect arbitrary factual errors or prove adoption by pre-existing MCP processes. Agent OS checkpoint req_2d1825c5c6a4 covered the first two changes.

## 2026-12-20 CUDA workers, RAG deadlines and desktop resource collection

The local BGE loader now checks complete, verified cached snapshots before network-enabled resolution. Both configured hashes passed offline. Owned worker tests demonstrated a second model choice masking a local load failure. The installed worker fixture preserved the first error for both embedding and reranking after the change. 67 tests passed. Temp rollback directories hub-owned-model-rollback-v1n4p36e and hub-trained-models-rollback-lexpox0f. PID 48816 started with those changes. req_db27e666bc7a reached CUDA embedding but the cold reranker timed out (504, 31.586 s). req_ec67ba168667 used heuristic ranking, req_795bb503f042 used lexical fallback due to GPU reservation. No live CUDA reranking pass.

Further changes are source-only for coordinated deployment. Two failing deadline cases and one running-worker case reproduced: a finished vector search now reserves up to one second (10 percent of remaining time) for delivery, a parent timeout returns no partial rows, and a still-running reranker preserves unknown outcome and unconfirmed cleanup. The lease tests were sensitive to OpenCode running on the host. Made exclusive reservation tests deterministic and added a separate capacity test for one byte below the requirement and two successive admissions at the exact limit. 73 passed with RAG_BENCHMARK=1 across test_rag_quality_contract, test_context_backend_deadline_work, test_reranker_request_deadline and test_reranker_gpu_reservation.

At 00:19 PID 48816 logged req_c700073596a1 OSError during psutil child enumeration, code-index MemoryErrors and SQLite commit failures (database or disk is full). Free C space measured afterwards was 10.2 GB. Root cause of resource pressure remains open. Four desktop sampler regressions failed before the fix. 16 selected resource tests passed after. Isolated HTTP GET handler returned 200 available=false for injected OSError and MemoryError and 200 available=true with real process collection restored. No live deployment of these last changes by this thread.

## 2026-12-20 preprocessing storage failure

The 00:11:49 log traces show SQLITE_FULL during COMMIT by the preprocessing writer and again when recording the failure. An isolated real SQLite max_page_count limit caused SQLITE_FULL during INSERT. A prior UPDATE rolled back, the callback ran once, and after relaxing the test limit the same actor accepted a new large write. Reopened data and integrity_check passed. A separate injected COMMIT failure on real temporary DBs tested both an already rolled-back transaction and one requiring explicit rollback. Both reopened with original and subsequent rows only.

Before the fix, failed status persistence waited 0.2 s in both simulated scheduler paths. Batch rollback also lost the SQLite error code. Source now retains that code separately and uses an interruptible wait up to 30 seconds for SQLITE_FULL while SQLITE_BUSY keeps its original delay. 85 passed across test_preprocess_write_actor, test_preprocess_fair_scheduler and test_preprocess_selection_io. Diff whitespace check passed. Changes sent to deployment coordinator. No live database, storage limit or runtime changes in this check. Actual free space at the time of the failure and the cause of the pressure remain unknown.

## 2026-12-20 isolated desktop server cleanup and supervision

Two isolated validation HTTP processes (34160/50523 and 21284/65021) outlived their supervisors. Both were rooted in D:/local-ai-hub-validation-20261217/resume-current/temp/full-desktop-isolated-* with separate state, no parent, no established connections and zero inflight and queued requests. The validation script terminated only the supervisor. Each process had about 1476 MiB private bytes, not resident RAM. Created service.disabled exclusively in the two verified temporary states. Both logged shutdown, both exited, only the production 11435 listener remained among these three. No production service change. Windows automatic pagefile was enabled, but no system event established pagefile growth as the cause of the earlier SQLite error.

Source now retains the original verified supervisor identity, checks for confirmed exit twice and does not rely on a replacement owner file. 23 selected lifecycle tests passed. A separate disposable parent launched a real LocalAIHTTPServer with a fixture handler and marker handling disabled. GET returned 204. After parent exit, child 39396 shut down and port 50738 was rebound in 1.07 seconds. Sent to coordinator for deployment.

## 2026-12-20 Windows commit pressure and actual browser automation

Automatic Windows paging file allocation grew from 32940 to 36563 MiB between samples. Free C space dropped from 9501011968 to 5511221248 bytes. This observation does not establish the earlier cause of SQLITE_FULL. Background GPU/CPU inference now also checks the Windows process commit headroom before starting work using the existing physical-memory threshold. Real local sample was 3781 MiB available physical and 3298 MiB remaining commit. Before the fix a 128 MiB simulated commit margin with 8 GiB available RAM reached sidecar setup. 41 checks passed after the fix, including exact threshold and recovery.

Installed @playwright/mcp 0.0.88 only in the temporary validation tree on D. No changes to the running Hub allowlist or user Chrome profile. The actual isolated Chrome broker returned the new tab ID with the prior URL for both new_tab and switch_tab. Confirmed red with test_actual_isolated_chrome_actions_and_policy. After the JS fix 77 automation checks passed, including three opt-in Chrome tests. Expanded the runtime test and ran those three again, all passed in 44.87 seconds. The command set assertion covers all 18 BrowserMCPAdapter commands. Verified drag and drop effect, uploaded filename, screenshot PNG header, exact download bytes, tab URL and ID agreement, cancellation and profile cleanup. This covers isolated browser mode. It does not establish extension or native Windows automation availability. JS change sent to deployment coordinator.

## 2026-12-20 Windows application automation

Compiled an isolated Windows Forms fixture and verified ownership by HWND and PID. Real WinApp 0.8.0 inspection, get/set with Czech characters, invoke and independent confirmation of the saved text passed. Screenshot originally failed with TypeInitializationException at WinApp.Cli.Helpers.PngImage.Encode. The source now handles that specific error only for host windows without an element selector. The Pillow worker uses the same deadline and HWND, with identity checked before and after capture. Verified a nonuniform 324 x 126 PNG from ArtifactStore and that closing the session kept the fixture alive until its own stop signal. Physical input stayed disabled. No sandbox or personal windows used.

78 combined checks before adding two more identity-change cases. Final adapter file 15 passed. New opt-in Windows runtime test passed with LOCAL_AI_AUTOMATION_WINAPP pointing to the existing tools/winappcli-package/winapp.exe. Source change reported to coordinator. The CLI failure for a selected element remains visible and does not trigger a wider capture.

## 2026-12-20 checkpoint input consistency

Two warnings at 00:40:15 and 00:40:25 reported noncanonical checkpoint fields. The log does not identify which fields the callers sent. Reproduced a mismatch independently: both published schemas permitted additional keys and the MCP adapter forwarded unexpected and response-only fields that TaskCheckpoint.from_dict rejects. Restricted the checkpoint object to its six declared fields before transport. Arbitrary task data remains inside state_data. The previous mock-only positive case placed revision directly on checkpoint. Moved its custom revision into state_data and added a negative case for the old location. 164 passed across coordination operation acceptance, checkpoint diagnostics, SDK payload and task memory checkpoint audit. No live task with invalid data was submitted.

## 2026-12-20 Windows input and browser selection

Real Playwright MCP 0.0.88 in disposable Chrome passed both selected-page URL checks. The mismatch returned no page contents. The personal extension handshake remains untested. WinApp focus, Right key, hover and click passed on a disposable owned form, including event and saved Unicode checks. Together with the five earlier commands this covers all nine Windows commands on the host. A rejected End key had incorrectly fenced the session. Dedicated pre-dispatch validation exceptions now report invalid input or disabled physical input with operation_not_started. Ambiguous failures after dispatch still fence the session.

89 passed, one opt-in physical test skipped in the combined run. The separate physical run on final source passed in 8.28s. No sandbox, personal profile, installation or service changes.

## 2026-12-20 Route contract and installed knowledge workflow

The task route silently ignored prompt. The schema regression failed before the change. Route now advertises task, context and its actual delivery and budget controls. Direct calls reject unsupported prompt, model, text and candidate. 121 passed across operation contracts, task mode gate and task feature scopes. Indexed impact req_8ed9339aa4dd was truncated. This is a source change.

Two offline knowledge_wheel_check runs each passed 36 HTTP, MCP and bridge tests against 442 installed modules. Both overall checks failed due to concurrent changes. The first changed window.rs, the repository audit and test_semantic_cache_blob.py. The second changed knowledge.rs, semantic_cache.py and service_generation.py. Neither qualifies a stable checkout.

## 2026-12-20 RAG phase visibility

At 00:57 CUDA embeddings were loaded and the unloaded reranker reported a prior model operation timeout. Live search req_8fa0ee800ea8 returned 504 after 30.34 s on the server. An auxiliary embedding attempt was recorded with zero duration. This does not isolate a phase. The three installed modules rag_search.py, rag_retrieval.py and reranker.py matched source before this follow-up. Source now reports component_status.stopped_at at retrieval deadline and cancellation exits. Added regression checks for interrupted vector scanning and reranker overrun. 156 passed with RAG_BENCHMARK=1 across quality, search deadline, hybrid, semantic-only and reranker request deadline tests. Indexed impact req_2b98adcfd169 was truncated. A MiMo second opinion using 256 output tokens ended with model_output_truncated (422, job 22), excluded from evidence. No live deployment by this thread.

## 2026-12-20 Interrupted review probe

The interrupted live review req_00ea8a5f407f ended with outcome_unknown after 78.71 s. No replay was attempted. The telemetry does not establish a correct review result. 51 focused tests passed across review advisory, quality fallback, diff output budget, MCP review budget and assessment reuse. No live installation changes were made.

## 2026-12-20 Package smoke during shared edits

Four package modules ran for 116.50s. 19 passed, 3 subtests passed. The T19 wheel-from-sdist smoke failed its selected-source identity check because source changed during execution. This run cannot certify a stable package. Its retained temporary receipt and logs belong to the smoke test. No production installation was changed.

## 2026-12-20 Assist and usage regression

39 tests passed across bounded assist and MCP assist language. Eight delivery history usage tests passed. These checks cover source validation, literal restoration and usage projections with controlled fixtures. The installed files for bounded assist, MCP task and RAG retrieval matched the checkout at the time of inspection. This does not confirm the running process loaded the matching bytes or establish live model quality.

## 2026-12-20 additional isolated validation

- Desktop `cargo test --manifest-path desktop/Cargo.toml --locked --offline -j 1`: 1,292 passed, 11 ignored. Desktop cutover guard passed. `cargo fmt --check` failed with existing widespread formatting differences.
- API catalog tests now render the source inventory in memory. All 7 passed with `docs/API_COVERAGE.json` still deleted.
- Focused pipeline, cache, index and cancellation regression run: 151 passed. Surface, recovery and TypeScript checks: 103 passed. Agent state and policy checks: 68 passed. SQL source publication: 14 passed. Review and vision policy checks: 80 passed.
- Wheel checks with desktop, migration and diagnostics each passed 68 Python tests and one desktop roundtrip. Both overall checks failed because the shared checkout changed during validation. No stable wheel acceptance is established.
- The first full Python run finished with 27,680 passed, 21 failed and 178 skipped. The checkout changed during execution. Subsequent focused checks and fixes covered the failures.
- No live installation, database or service restart was performed in this continuation.

## 2026-12-20 final isolated checks

- The second full Python run finished with 27,721 passed, 7 failed, 175 skipped and 67 subtests passed. The log and JUnit report are in `%TEMP%\lah-full-feature-final.log` and `%TEMP%\lah-full-feature-final.xml`. Source changed during the run.
- All seven failed cases passed in a focused recheck. A broader related run passed 62 tests. The index suite passed 153 tests. Cache refresh now selects the generation after refreshing, and the index maintenance JSON uses compact serialization.
- Real isolated Chrome capture passed with 12 tests. The current-root overlays passed 2 tests. The opt-in T11 synthetic ingestion benchmark passed. Its deterministic embedder does not measure model throughput.
- The latest wheel check passed 97 Python tests and one desktop bridge test. Overall acceptance remained false because the shared checkout changed in two Laya policy files during the run. The projection test fixture was corrected and its 24 tests passed.
- Windows permissions, POSIX-only behavior, unavailable optional tools and isolated live CPU inference account for remaining skipped coverage. Rust formatting still needs attention. No live AI jobs, installation changes or service restarts were performed.

## 2026-12-20 follow-up validation

- The latest full Python run recorded 27,888 passed, 22 failed and 192 skipped in 3,834.90 seconds. See `%TEMP%\lah-full-final.log` and `%TEMP%\lah-full-final.xml`. Candidate identity changed across 42 paths during the run, so this is not a stable-candidate acceptance result.
- All 22 failed cases passed in a subsequent focused run. A separate related run passed 585 tests. Four source-based dependency fixtures now use the current AST contract. Compact graph fixtures write through the compact graph writer. A SQLite concurrency test now waits for the actual finalization transaction.
- An isolated CPU Qwen run passed all 7 tests in `test_preprocessing_live_cpu.py`. The file-card prompt was tightened after observing a real repeated-word generation failure. The test samples actual CPU load over a longer interval during a burst. The isolated HTTP preprocessing-mode suite passed 2 tests.
- A further 170 tests passed across source scenario links, instruction compression, MCP handshake and HTTP route acceptance. Missing catalog revisions now fail closed. The MCP handshake test explicitly uses a temporary configuration and state directory. Earlier runs could have used the repository's configured state path; their effect on that state was not verified.
- The wheel check passed 213 Python tests and one desktop bridge test. Overall wheel acceptance failed because seven paths changed during validation. No stable wheel receipt is established.
- Real T11 embedding validation remains unverified because the required `qwen3-embedding:0.6b` manifest was not found in the default local model inventory. No model was downloaded. POSIX-only, privileged symlink and optional-tool checks remain conditional. The separate large Git scenario was stopped during a redundant recheck after it had passed in the full run.
- No installation deployment or service restart was performed by this continuation. No live database was intentionally modified. The shared checkout remains under concurrent edits.
- The isolated Codex app-server metadata smoke passed without a model turn. The isolated desktop confirmed-change round trip passed. The desktop business-logic refresh smoke failed during RAG initialization because the configured sentence-transformers snapshot was absent from the offline cache. No download was attempted.
- A separate desktop business-logic refresh case with the supported RAG phase disabled passed. The original with-RAG case remains available for a host with the cached model.

## 2026-12-20 latest isolated checks

- A focused run across business logic, retrieval, budgets, GPU scheduling and Laya passed 615 tests. The selected modules reflect the checkout at selection time.
- The wheel check passed 214 Python tests and one desktop bridge test. Overall acceptance failed because five paths changed during validation, including business logic source and tests. The wheel is not certified against a stable checkout.
- An isolated embedding probe with an already installed alternate Qwen model and explicit CPU configuration was rejected by the scheduler with `ollama_cpu_offload_forbidden`. No vectors were produced. This does not establish default embedding behavior. The configured embedding model remains unavailable locally.
- No live installation or database changes, model downloads, or service restarts were performed.

## 2026-12-20 stable wheel check

- The standard `knowledge_wheel_check.py --desktop --migration --diagnostics` passed with 214 Python tests, one desktop bridge test and no candidate changes during the run. Candidate identity was `d6d59800aaca2952654d2051955bd82ca15a0b3b0f27496fafc9d8f9a8673ee1`. Wheel SHA-256 was `b11673358c018c9c54849f1f7e20c17128dfef2e652d1097a45e160e7948291a`.
- The auxiliary execution, Ollama transport and embedding routing checks passed 74 tests. The source documents CPU-only Ollama preparation as restricted to the verified background worker. The isolated foreground CPU probe remains unverified for successful embedding.
- This check used the existing dependency environment. Dependency wheel installation was not tested.

## 2026-12-20 full rerun and corrections

- The full Python rerun recorded 27,998 passed, 9 failed and 190 skipped in 3,685.95 seconds. See `%TEMP%\lah-full-stable.log` and `%TEMP%\lah-full-stable.xml`.
- All nine failed cases passed in a focused rerun after corrections. The corrections cover argparse error wording, the paged business publication hook, tracked release source enumeration and bounded reading, the V4-E12 evidence anchor, and timing margins in the asynchronous test. Some isolated failures did not reproduce.
- The authorized isolated Qwen embedding download succeeded. The first app test used an incorrect backend setting and left an expired reservation in its isolated state. A subsequent attempt was rejected by the reservation guard. Recovery requires separate consent and owner verification. No vectors or RAG results have yet been established.
- A subsequent four-worker rerun stopped after 9,660 passes when pytest-xdist lost a worker and raised a scheduler `KeyError`. A Windows temporary SQLite cleanup also reported a sharing violation. This run is incomplete.

## 2026-12-21 isolated embedding and RAG

- The operator approved downloading `qwen3-embedding:0.6b` into an isolated temporary Ollama store. An expired test-only reservation was released with separate operator consent after checking that its owner process had exited. The live installation was untouched.
- Real inference returned two 1,024-dimensional vectors. The first RAG index failed with `target_vram_estimate_unavailable`. Ollama reported 1,365,371,780 resident bytes at 16,384 context tokens after explicitly passing the scheduler context. The default configuration now includes a conservative 2 GiB estimate for that context.
- Embedding requests now preserve the scheduler context. Automatic routing of tagged Ollama models uses the scheduler admission path. The default automatic route and explicit Ollama route both passed the real T11 ingestion and search test. The requested reranker was disabled in that test, so the recorded reranking fallback was heuristic.
- A separate real semantic search indexed two files and ranked the relevant forest document first. Logs are in `%TEMP%\lah-embedding-auto-final.log` and `%TEMP%\lah-t11-real-both.log`.
- The embedding and model-policy regression run passed 336 tests. The related parser, review, telemetry and preprocessing run passed 225 tests.
- The two-worker full run recorded 28,015 passed, 10 failed and 205 skipped. It ran across source changes. The ten failures were rechecked, and the outdated review prompt assertion was corrected. The related 225-test run passed afterward. This is not a clean full-suite acceptance.
- The latest wheel check passed 223 Python tests and one desktop bridge test. Overall acceptance failed because ten paths changed during validation.

## 2026-12-21 isolated reranker and native checks

- The real cached BGE reranker passed the T11 CPU test without heuristic fallback. Twenty warm samples with 16 candidates measured about 8.26 s p50 and 8.76 s p95. No reranker was downloaded.
- After the admission changes, two real CPU predictions also passed inside an execution-budget scope. The log is `%TEMP%\lah-rerank-cpu-budget-proof.log`.
- CUDA completed two standalone predictions on `cuda:0` before the final admission changes. The integrated CUDA test could not complete its benchmark under the shared VRAM budget. One measured admission had 6.86 GB available after headroom against a 7.35 GB request.
- Budgeted reranking now acquires admission before loading. GPU prewarm also requires admission. The owned worker reports measured CUDA tensor storage, credited only against a fresh post-load telemetry sample and capped at the weight estimate. Workspace headroom remains reserved. The final CUDA proof was denied by admission, so the new resident-credit path remains unverified on hardware.
- The final reranker admission regression passed 68 tests. The related owned-model and RAG contract run passed 154 tests with two opt-in live tests skipped. Logs are `%TEMP%\lah-rerank-admission-final2.log` and `%TEMP%\lah-rerank-related-final.log`.
- Offline Rust tests passed 1,298 with 16 ignored. The explicitly selected synthetic ignored test passed. Both optional native Python parser tests passed with the dependency installed only in the isolated temporary directory.
- No live installation was changed or restarted. Full-suite and wheel acceptance remain unproven on a stable checkout because concurrent edits occurred during validation.

## Search response evidence and pagination

- A live Hub search at a 768-token cap returned HTTP-style 413 even with one result requested. Its error wording differs from this checkout, so the precise live cause remains unverified.
- An isolated wire-level regression exposed loss of result evidence IDs and pagination metadata during minimal projection. The source now restores those fields before page fitting. Tests cover offsets 0 and 5 and the serialized response cap.
- The search and response-budget regression run passed 152 tests with one Starlette deprecation warning. Log `%TEMP%\lah-search-wire-final.log`. No live deployment was made.
- Real MCP stdio tests passed with both a controlled response and the actual lexical search service on a temporary repository. The test exposed another projection layer dropping evidence and pagination. Instrumentation now preserves those fields across layers. Both pages fit the 768-token wire budget.
- The related stdio and projection suite passed 104 tests with one Starlette deprecation warning. Log `%TEMP%\lah-search-stdio-regression.log`.
- The complete default MCP test selection passed 841 tests, with one opt-in installed-Hub test skipped and two deprecation warnings. A separate real HTTP MCP status test passed against a temporary isolated Hub with Ollama disabled. Logs `%TEMP%\lah-mcp-suite-current.log` and `%TEMP%\lah-mcp-http-isolated.log`.
- During coordination, the live Hub returned `request_journal_unavailable` before dispatch for a lease claim and release. A subsequent read confirmed the test-file lease remained present with expiry `2026-12-21T00:55:59Z`. No journal files were edited. The isolated recovery-journal regression passed 66 tests, as logged in `%TEMP%\lah-recovery-journal-regression.log`.

## Optional parser and desktop RAG checks

- Installed Tree-sitter language pack 1.18.0 into the isolated D: test directory and tested real grammars. Corrected the C# grammar name to `csharp` and added regression coverage. The isolated grammar run passed 86 tests without skips (`%TEMP%\lah-polyglot-final.log`).
- The isolated desktop test with real Qwen embedding did not complete. A separate admission probe returned `vram_telemetry_unavailable` before inference. The scheduler correctly refused admission without usable VRAM telemetry. No live installation or model store was changed.
- The related preprocessing and parser contract check passed 84 tests with one optional parser dependency skipped in the normal environment. The isolated grammar run above covers that dependency.
- Further observation found alternating `vram_telemetry_unavailable` and `vram_telemetry_stale` during background admission. The nonblocking status reports pending samples as stale, and background submission did not join the bounded sample outside the scheduler lock.
- A candidate in `D:/lah-embedding-proof-3jlkx44_/pending-sample-candidate` joins pending samples before queue locking while retaining freshness checks. Its patch is `pending-sample.patch`. The candidate passed 52 VRAM tests and a real isolated desktop Qwen RAG refresh with one configured hot query. A separate run with hot queries disabled also passed. Logs `%TEMP%/lah-desktop-candidate-no-hot.log` and `%TEMP%/lah-desktop-candidate-one-hot.log`.
- The candidate is not applied to the shared source. The Hub rejected the scoped lease before dispatch with `request_journal_unavailable`. Default hot-query throughput and full desktop completion under default configuration remain unverified.
- The candidate additionally passed 77 scheduler tests and five sample-lock tests, including background submission without holding the queue lock. The patch passes `git apply --check`.
- Rebuilt the candidate against the current shared source at `D:/lah-embedding-proof-3jlkx44_/pending-sample-current`. Its `pending-sample.patch` passed `git apply --check` and 130 VRAM, scheduler and sample-lock tests. The real desktop Qwen test passed with one hot query (`%TEMP%/lah-desktop-current.log`).
- A separate isolated benchmark completed all eight default hot queries and preprocessing in 190.3 seconds (`%TEMP%/lah-hot-benchmark-current.log`). The initial benchmark harness accidentally seeded extra projects and lacked a multiprocessing main guard. The corrected run used one project and a main guard. The shared source still lacks the candidate patch.

## Real browser, tokenizer and CPU checks

- Installed Playwright MCP 0.0.88 only in the isolated D: directory, with npm lifecycle scripts disabled and its registry integrity verified. Five real Chrome tests passed with disposable profiles (`%TEMP%/lah-playwright-real.log`).
- Downloaded the two public tokenizer vocabularies into an isolated cache and checked their source-pinned SHA-256 hashes. Seven tokenizer tests passed (`%TEMP%/lah-tokenizer-real.log`).
- Copied the existing `qwen2.5-coder:3b` manifest and layers read-only from the operator's store into a separate D: store, verifying every layer hash and size. Eight preprocessing tests passed against isolated CPU Ollama, including the opt-in HTTP mode test (`%TEMP%/lah-preprocessing-cpu-real.log`, 395 seconds). The live model store was unchanged.
- Ubuntu WSL passed 69 previously POSIX-skipped cases and 64 symlink cases. One symlink case is Windows-specific and remained skipped on Linux. A further five Linux-only cases, including detached desktop supervisor lifecycle, passed. Installing ripgrep in the isolated WSL environment enabled the remaining case-sensitive search test, which passed. Logs `%TEMP%/lah-posix-real.log`, `%TEMP%/lah-posix-symlink-reason.log`, `%TEMP%/lah-linux-extra.log` and `%TEMP%/lah-posix-rg-real.log`.
- Real Tree-sitter switch and thread-safety checks passed 26 tests with the isolated parser dependencies (`%TEMP%/lah-polyglot-switch.log`).
- The opt-in Chrome capture test and both synthetic RAG benchmarks passed (`%TEMP%/lah-rag-browser-bench.log`). Retrieval p95 was 11.7, 40.6 and 53.4 ms for 1,024, 8,192 and 16,384 chunks. The ingestion benchmark used a synthetic embedder, so it does not measure model throughput.
- The installed Codex app-server metadata-only smoke passed without a model turn (`%TEMP%/lah-codex-shadow-real.log`). The real sdist/wheel manifest exclusion test passed in a separate build venv (`%TEMP%/lah-manifest-isolated.log`).
- The real MCP HTTP status check and the root project-configuration consumer check passed (`%TEMP%/lah-root-live-status.log`). The OpenCode AppContainer live status check passed without starting a model (`%TEMP%/lah-opencode-live-status.log`).
- Official WinApp CLI 0.8.0 was extracted only in D: after verifying the release SHA-256. The owned-form UI Automation test passed. The physical-input test first failed at focus confirmation and then passed on a new disposable form with diagnostic instrumentation (`%TEMP%/lah-winapp-real.log`, `%TEMP%/lah-winapp-physical.log`, `%TEMP%/lah-winapp-physical-diagnostic.log`). The first failure's underlying WinApp error was not captured, so its cause remains unconfirmed.

## Pending VRAM sample fix integrated

- The coordination journal recovered. The scoped lease was acquired, the validated patch was applied to the master source, and the lease was released successfully. No live installation was changed.
- The master passed 130 VRAM and scheduler tests (`%TEMP%/lah-vram-master.log`). The real desktop Qwen test passed on the master (`%TEMP%/lah-desktop-master-observed.log`). During that run, two admissions were correctly deferred for high or critical resource pressure.
- An earlier master desktop run timed out during resource pressure (`%TEMP%/lah-desktop-master.log`). The successful run does not establish a guaranteed completion time under sustained pressure. Indexed `review_diff` was rejected with HTTP 429 before review, so indexed review remains outstanding.
- After the coordinated pause, the full `--run-all -n 2` regression lost an xdist worker and stopped at 8% (`%TEMP%/lah-stable-suite.log`). The source changed during that run, so it produced no acceptance result. A current targeted rerun of 33 scheduler and VRAM test modules passed 541 tests (`%TEMP%/lah-scheduler-current-recheck.log`). The real isolated desktop Qwen test passed again on current master (`%TEMP%/lah-desktop-latest.log`).

## 2026-12-22 continuation: desktop routes and installer

- `cargo test --manifest-path desktop/Cargo.toml --bin local-ai-hub-desktop conditional_controls -- --ignored --nocapture`: 1 passed. Exact bridge dispatch and confirmation payloads were captured for the 68 conditional controls.
- `route_action_sweep` first failed on two Overview controls below the 1,000 px viewport. The fixture scrolled nested content only five times. The test harness now re-finds the same AccessKit node after up to 24 bounded scroll steps; the full 72-route pointer sweep then passed (1 passed, 200.77 s). No product operation was dispatched by the fixture.
- `live_route_clicks` used the real adapter and read-only route navigation. It failed after 251.72 s at Plans. Routes 3–6, 12–15, and 18 reported unavailable reads or “Local AI Hub isn't responding”; other visited routes returned snapshots. No operation buttons were clicked.
- A fresh status call after the live run returned a cached stale snapshot (`req_bb8eb7833532`): `hub_online=true`, `degraded=true`, `active_model=null`, `status_age_ms=18061`, and 11 listed dependencies marked degraded. A direct process check found previous service PID 33404 absent. This does not identify a current service owner or prove the specific endpoint cause; no service restart was attempted.
- `tests/test_installer_runtime_roundtrip.py` plus `tests/test_update_install.py::test_update_main_installs_desktop_only_after_service_success`: 9 passed. These are isolated installer tests, not a live installation update.
- Live installation remains unupdated. The Windows bootstrap rejects any dirty source checkout; current `master` has 1,133 modified and 457 untracked paths. The installed desktop observed earlier is 8.2.1. Do not claim source-to-install parity until a verified clean source candidate is available and its installed runtime is checked.
- Targeted `rustfmt --check` reports formatting differences throughout the existing untracked review file; the new conditional was formatted, but the rest was left intact.
- Hub semantic review did not start: `local_ai_task review` returned 503 `gpu_capacity_unknown` (`expired_internal_reservation`, request `req_66f64a03abb8`). No GPU reservation was released.

## 2026-12-22 endpoint contract follow-up

- The indexed source points to `src/local_ai_hub/mcp_tools_artifact.py`, `src/local_ai_hub/operation_contracts.py` (`_artifact_output_variants`), and `tests/test_artifact_projection_contract.py` for the artifact MCP output path.
- `& .\.venv\Scripts\python.exe -m pytest tests/test_artifact_projection_contract.py -q`: 9 passed in 5.68 s. This verifies the isolated local projection tests; it does not reproduce the connected MCP `output_contract_violation`.
- Repository retrieval was incomplete/degraded; RAG reported the embedding backend blocked by `gpu_reserved` and used lexical retrieval. No source fix is justified by that evidence.
- The previously observed live route failures and stale Hub status remain unresolved. No service restart or live installation update was performed.
- Fresh Hub `git_status` (`req_6d54b09f0a0f`) later reported 1,134 modified paths, 457 untracked, and 0 staged; the earlier 1,133 modified count above is an older snapshot.

## 2026-12-22 live Hub recheck

- Fresh `local_ai_status`: Hub 8.2.1 online, `degraded=false`, Ollama online, active model `mimo-v2.6:9b-q4_K_M`, GPU admission available, VRAM nominal.
- `LOCAL_AI_HUB_ROOT=(Get-Location).Path; cargo test --manifest-path desktop/Cargo.toml --bin local-ai-hub-desktop live_route_clicks -- --ignored --nocapture`: passed. Visited 72 routes, 72 panels, 66 snapshots, 72 searches; no route reported `error=true`.
- `... live_workspace_controls ...`: passed on 12 routes, 12 panels and 12 snapshots. Exercised tabs/history/local filters across Vision review, Commands, Knowledge, Memory, model configuration, Search runtimes, Optimization, archives and Settings.
- `... live_selection_workflows ...`: passed on 8 routes, including Projects, Tasks, Plans and related pickers; no searches or operation submissions.
- Current artifact path recheck: `local_ai_artifact list` (`req_6be763bc6491`) succeeded; current listed review and async-job artifacts succeeded with `get` (`req_187c6265e465`, `req_8859a4a3b5dd`, `req_bdb96e0fbec3`) and a review artifact succeeded with `slice` (`req_0769394ce682`). Responses were intentionally partial pages. These are current listed IDs, not the historical failing IDs from `req_10bbbddb81fb`, `req_b715a043751b`, and `req_674d78014f04`; the old failure is not proven fixed for those exact artifacts.
- These runs cover live navigation and safe read/filter/selection flows. They do not prove operation submission, English locale, compact-width layout or installation parity.

## 2026-12-22 locale-width and route-action follow-up

- The test harness now separates page navigation (`LiveReview::Routes`) from standard-width detail/filter actions (`LiveReview::RouteActions`). Details and technical-data labels follow English or Czech locale; compact route checks do not require the standard-only details control.
- `live_route_locale_width_matrix` is still incomplete. In its latest run, English 1280 px and 860 px each visited 72 routes with 66 data snapshots and no route errors. Czech 1280 px reached Telemetry report and returned `Token usage: read request unavailable after bounded transport recovery`; the test ended after 65 snapshots. Czech 860 px did not run.
- The client maps exhausted bounded GET recovery to HTTP 503 with `retryable=true`, `terminal=false`; this is transient runtime evidence, not proof of a deterministic source defect.
- The separate Czech standard route-action test passed after the harness change: `live_route_clicks` visited 72 routes, 72 panels, 66 snapshots and 72 searches in 91.33 s; Telemetry report loaded 4,282 rows in this run.
- Post-refactor live checks also passed: `live_workspace_controls` covered 12 routes and 12 snapshots with tabs/history controls; `live_selection_workflows` covered 8 routes and 2 snapshots with project/task/plan selection.
- A fresh status afterward reported Hub 8.2.1 online and `degraded=false`, but `active_model=null` and `gpu_admission_state=background_lease`. The update/install and physical UI checks remain unverified.
- Follow-up separate run completed the missing Czech compact navigation case: `live_route_czech_compact` passed, visiting 72 routes and loading 66 snapshots with no route errors in 80.43 s. Together with the completed English standard/compact matrix cases and the Czech standard `live_route_clicks` pass, all four locale/width navigation combinations have passing evidence across separate runs; the aggregate matrix remains sensitive to transient 503s.

## 2026-12-22 compact UX regression follow-up

- Reproduced a compact Projects toolbar test failure: the test expected the obsolete accessibility label `2 projects loaded · 1 indexing`, while the existing full-width toolbar test already expected `2 projects loaded · Projects indexing in progress: 1`. Updated only the compact test expectation to the current explicit accessible state; no product behavior changed.
- `cargo test --manifest-path desktop/Cargo.toml --bin local-ai-hub-desktop project_toolbar_separates_actions_status_and_search_at_compact_width -- --nocapture`: 1 passed.
- `cargo test --manifest-path desktop/Cargo.toml --bin local-ai-hub-desktop compact -- --nocapture --skip ui_layout_audit::every_route_renders_at_wide_and_compact_sizes_in_both_languages`: 50 passed, 1 ignored, 0 failed. The ignored case needs a live Hub.
- `cargo test --manifest-path desktop/Cargo.toml --bin local-ai-hub-desktop every_route_renders_at_wide_and_compact_sizes_in_both_languages -- --nocapture`: 1 passed, 114.94 s.
- The compact cohort excluding the exhaustive route audit and the standalone route audit both pass. This does not satisfy native installed UI, accessibility-technology, performance, model-catalog multi-model, or update/install acceptance; the current dirty checkout is not installable by the guarded installer.
- `cargo test --manifest-path desktop/Cargo.toml --bin local-ai-hub-desktop model_library -- --nocapture`: 26 passed, 0 failed. Coverage includes installed versus resident model identity, unknown memory values, multi-result model facts, localized labels, compact reflow and keyboard actions.
- Local Hub semantic review of the test-only string correction returned pass with no findings (`req_159a8d62934a`). A separate queued `review_diff` status retrieval failed terminally with HTTP 500 (`req_03731188cb48` request); it is not treated as a second review result.
- `cargo test --manifest-path desktop/Cargo.toml --bin local-ai-hub-desktop tray -- --nocapture`: 45 passed, 0 failed. This checks tray status localization, startup/restore command mapping, draft-preserving close behavior, stale/offline states, and explicit exit warnings at the unit level. It does not prove a real tray icon click or restore from minimized in the installed app.
- Native app inventory confirms the installed executable is `C:\Users\Adam\.local-ai-hub\bin\desktop\8.2.1\local-ai-hub-desktop.exe` and is running. Accessibility tree inspection showed the Models routing view and global view finder. The captured screenshot surface mapped to Chrome, so no visual screenshot evidence of the Hub was retained.
- Existing inventory task had reported browser E2E PID 46896 active. A fresh exact process check (`Get-Process -Id 46896`) returned no process, so that hold has cleared. Installer source inspection confirms the guard requires a clean checkout and throws `Source checkout is dirty. Preserve changes, use the verified clean commit, then rerun install/update.` No restart or install was attempted from this dirty root.
- Update channel check: connected GitHub reports latest published release `v5.1.4` (2026-11-07) with no release assets; public `master` is `f6b4216139bc665523595fa8597ad48c3bf36e64` (2026-12-13). Local checkout HEAD `8649e5b73ab141836330957a65d64410159c2baa` is not present on GitHub (compare returned 404), while live Hub reports installed version 8.2.1. No public release package can be installed as a source-matched update; using it would replace the current channel with an older-tag source. Keep installation unchanged pending a clean verified candidate.

## 2026-12-22 release candidate build

- `cargo build --manifest-path desktop/Cargo.toml --release --locked`: finished successfully in 3m20s; emitted two dead-code warnings for `savings_cost_interval` and `reprice_savings` in `desktop/src/views/home_global.rs`.
- Ignored candidate: `desktop/target/release/local-ai-hub-desktop.exe`, 19,571,200 bytes, SHA-256 `0702B9D74242B044F5CAFF83ADD229B0C92EB6E10D3C5974CCA6AE9C6078217D`. `.gitignore:131` excludes `desktop/target/`.
- Candidate was built from dirty local HEAD `8649e5b73ab141836330957a65d64410159c2baa`; it is not an installable verified commit. Build proves release compilation only, not process startup, installed UI behavior, or upgrade acceptance.

## 2026-12-22 end-to-end UI contract cohorts

- `cargo test --manifest-path desktop/Cargo.toml --bin local-ai-hub-desktop project_context_tests -- --nocapture`: 37 passed, 0 failed.
- `cargo test --manifest-path desktop/Cargo.toml --bin local-ai-hub-desktop views::knowledge -- --nocapture`: 81 passed, 1 ignored, 0 failed. Ignored bridge test requires Python Hub dependencies and repository desktop bridge.
- `cargo test --manifest-path desktop/Cargo.toml --bin local-ai-hub-desktop views::settings -- --nocapture`: 18 passed, 0 failed.
- `cargo test --manifest-path desktop/Cargo.toml --bin local-ai-hub-desktop views::tasks -- --nocapture`: 65 passed, 0 failed.
- `cargo test --manifest-path desktop/Cargo.toml --bin local-ai-hub-desktop drafts::tests -- --nocapture`: 28 passed, 0 failed. Includes project switching, cancel/escape draft retention, exact-scope writes, tray close, and installation-change draft guards.
- These are in-process UI/state contract tests. They do not prove actual Windows input, native screen-reader output, operation submission against the installed app, or install/update acceptance.

## 2026-12-22 verified-source update guard

- `python -m pytest tests/test_t19_verified_install_flow.py -q`: 12 passed in 2.92 s. Includes exact clean revision acceptance, dirty checkout rejection, source mutation rejection, hidden changes, ignored payload checks, and install/update prompt requirements.
- This confirms the installer guard works in its unit/integration fixture. The installed Hub was not updated: current checkout remains dirty and this test does not provide a clean source-matched release candidate.

## 2026-12-22 live Hub refresh

- Fresh `local_ai_status` reports version 8.2.1 online, `degraded=false`, Ollama online, active model `qwen2.5-coder:3b`, GPU admission available, nominal VRAM. This supersedes the earlier snapshot where `active_model=null` and admission was `background_lease`.
- Native app inventory confirms the installed 8.2.1 desktop process is running. Its accessibility tree exposed the Models routing view and global view finder. The screenshot capture returned Chrome content instead of the Hub, and native interactions were rejected after the tool detected user input; no installed-app navigation or screenshot acceptance is claimed from this attempt.

## 2026-12-22 direct local inference probe

- A bounded `local_ai_task` hardware benchmark targeted the live active model `qwen2.5-coder:3b` with a 4,096-token context and an exact short prompt. The benchmark executed on the local backend and generated 4 tokens; Hub telemetry reported a loaded model and available NVIDIA GPU sampling, TTFT 2,754 ms, 155.05 tokens/s, and hardware score 76.
- The tool envelope returned `success=false` with `error=budget_too_small` / `max_response_tokens too small` after the inference, and marked the result truncated. This proves model execution and sampled device activity, but not a fully returned or judged answer. No replay was made.
- A separate `reason` probe returned an incomplete `outcome_unknown=true` after reaching its explicit one-model-call execution budget. Its job was not polled or repeated. Earlier malformed-parameter probes were terminal input validation errors and are not runtime evidence.

## 2026-12-22 native model-library flow

- Opened `Installed models` from the live native Models navigation. The actual Hub screenshot was captured in the Computer Use output for this session; it was not saved as a separate file.
- The installed-model view reported 18 model families and 18/18 variants. `qwen2.5-coder:3b` showed 1.80 GiB on disk, 32,768-token context, and Ollama runtime.
- Entering `qwen2.5-coder:3b` in Find model filtered the list to 2 matching variants. Clicking Clear search restored all 18/18. This verified the live search/reset flow.
- Navigating to `Loaded models` succeeded and showed `No models in memory` at capture time, with the note that installed models remain available in the library. No install, download, delete, or model-load action was taken.
- These observations verify native navigation, model inventory display and search. Operator writes, model-load behavior, tray restore, keyboard scope/draft recovery and installation/update remain open.

## 2026-12-22 native diagnostics and queue handling

- The live Diagnostics overview reported `Hub responding`, `No degraded dependencies reported`, queued jobs 0 and running jobs 0. Active requests showed `Stale` with reported total 0.
- `Recent errors` loaded 12 records. The first record was a `QueueFullError` in `ollama`, operation `delegate:review:model_attempt`: 16 occurrences, 16 retryable, 0 recovered, 5 requests and 6 unattributed events; the UI showed its last update as about one hour ago and `Status unavailable`.
- At the same observation, `local_ai_status` reported Hub online and not degraded, with `active_model=null` and `gpu_admission_state=background_lease`. The read-only GPU reservation status showed an active `embedding` owner on PID 2704, no blocking capacity leases; `Get-Process` confirmed PID 2704 was still running. No reservation was released.
- Current scheduler source marks queue-limit rejection retryable. Focused tests passed: `test_async_scheduler_queue_rejection_is_deferred_and_retried_without_request_id`, `test_async_scheduler_queue_rejection_exhaustion_is_known_failure`, and `test_rag_embedder_queue_exception_handling` (3 passed in 8.24 s). They prove retry and lexical-only fallback behavior in fixtures; they do not explain the live 16-occurrence record with 0 recoveries.
- The current live QueueFullError cause remains unresolved. Do not equate this historical error group with a current failed request or release an active embedding reservation from the evidence above.
- Exact source slice `src/local_ai_hub/scheduler.py:1435-1488` (SHA-256 `571158a5c0a85c5cb0dffe09ecded7e23a26583f6a5ac731041416fa2bc3a7b3`) confirms that at queue capacity a foreground submission can evict an eligible unstarted background job; if none can be displaced, the scheduler increments `queue_rejections` and raises `QueueFullError` with admission reason `queue_limit` and `retryable=true`. This explains scheduler-level behavior only; no source-linked request evidence connects it to the historical `delegate:review:model_attempt` group.
- Followed the error detail's related view into native Request traces and applied the exact Action filter `delegate:review:model_attempt` (Search was cleared first). The Hub returned `No trace records returned` / `No trace records are available in this response`; the matching operation therefore has no retained trace in this view. This is direct evidence of a traceability gap, not evidence of why queue admission was rejected.

## 2026-12-22 tray and draft source contract (runtime still unverified)

- The current `desktop/src/tray.rs` source slice (SHA-256 `782d3e259f55251bce2093b16bb5af6f7c195406ffdf27b3b0488b519f8eb2bc`) defines close behavior as: `allow_close` exits, otherwise an available tray hides the window, and an unavailable tray keeps the window open. The draft-presence parameter is intentionally not used at this decision point.
- The tray command handler calls `restore_main_window(ctx)` before handling each command. `ExitDesktop` then requests the `Transition::Close` workspace transition; mode and preprocessing commands go through explicit confirmation. This is source evidence only, not a live tray restore or draft-preservation proof.
- The current native UI automation read selected the Local AI Hub window id, but its screenshot showed Bambu Studio. No more UI actions were sent. Tray restore and keyboard scope/draft runtime flows remain unverified until the window binding is reliable.
- `local_ai_repo(find_files, pattern="*tray*")` ended with `repository_inventory_incomplete/time_limit`; a bounded native file-list fallback located `desktop/src/tray.rs`, `desktop/src/tray_tests.rs`, `desktop/src/shell_shortcut_tests.rs`, and `desktop/src/drafts.rs`. No tests were run in this step.
- Targeted native desktop tests ran against the current worktree with `cargo test --manifest-path desktop/Cargo.toml --bin local-ai-hub-desktop tray -- --nocapture`: **45 passed, 0 failed**, including `tray_command_window_activation_requests_visibility_restore_and_focus`, `closing_to_available_tray_preserves_even_unsaved_drafts`, tray-unavailable warning/explicit-exit cases, and draft-guard tests. This verifies modeled command and close behavior, not an actual Windows system-tray round trip.

## 2026-12-22 QueueFull telemetry trace follow-up

- The live error group is labeled `delegate:review:model_attempt`. `service_delegation.py` sets `source = f"delegate:{task_type}"` and passes `source` to `_generate` (`src/local_ai_hub/service_delegation.py:304-340`, SHA-256 `ab11948830182502817f6de83be13decd4d94c92cc588f56d7781f9b40fec5e3`). For `task_type=review`, that reaches the current generation producer, which writes `f"{source}:model_attempt"` (`src/local_ai_hub/service_generation.py:103,512-515`, SHA-256 `a2cb2a3cf9043c97a4c50090858f1cfc5dbf213700a9ec73384d4dd9235aa807`). The observed Action filter was correct for this error group.
- The trace-list implementation filters action with SQL equality (`src/local_ai_hub/debug_traces.py:1215-1234`, SHA-256 `10fefd01c868f3996411dd894e9a5e8c66c4d5d19595ef21d2e6a8f59619363f`). The HTTP request wrapper starts an `api_request` trace with `action=path` and a request-ID-linked observer (`src/local_ai_hub/http_api_request.py:210-235`, SHA-256 `163ceaadf2c284f3fdb2490fe506faf2bc73a68b1becf2a5d8dca2a8eb4ba32e`). Therefore filtering Request traces by the telemetry sub-operation label `delegate:review:model_attempt` is expected to return no root API trace; it is not evidence that the error telemetry request lost its trace. The historical group's route-level traces remain unverified because its member request IDs are not exposed by the aggregate.
- `telemetry_events.py` stores a sanitized request ID and a `request_id_exact` marker. For error events with colon-delimited actions it deliberately disables route-preservation sanitization; this alone does not indicate the request ID was dropped (`src/local_ai_hub/telemetry_events.py:46-76`, SHA-256 `62a900af2f26dc3e29dab4bc5a144b75bd22f5500b17bbe6fc5915a7081d36bd`).
- The documented error-group response exposes counts such as `request_count`, `unattributed_events` and `unverified_request_id_events`, not member request IDs. Live aggregate linkage counts remain unverified.
- Added localized Request traces help under Action: `Action matches exactly; HTTP traces use the request path.` Czech: `Akce se porovnává přesně; HTTP stopy používají cestu požadavku.` This explains the filter contract without exposing request IDs or weakening trace matching.
- `cargo test --manifest-path desktop/Cargo.toml --bin local-ai-hub-desktop trace_filter_scope_notice_is_compact_and_precedes_paging -- --nocapture`: 1 passed. `cargo test --manifest-path desktop/Cargo.toml --bin local-ai-hub-desktop every_route_renders_at_wide_and_compact_sizes_in_both_languages -- --nocapture`: 1 passed in 129.47 s. `python -m pytest -q tests/test_debug_trace_search_paging.py tests/unit/test_debug_traces_search.py`: 12 passed.
- Next evidence needed: inspect the group's aggregate identity counts and a matching route-level trace by known request ID if available. Keep these historical error-group counts separate from current scheduler state.

## 2026-12-22 Desktop journey and install gate follow-up

- `cargo test --manifest-path desktop/Cargo.toml --bin local-ai-hub-desktop tray_ -- --nocapture`: **44 passed, 0 failed**. Includes tray startup/restore, offline fallback, localization, command IDs, close behavior and unsaved draft guards. This verifies modeled native behavior, not an actual Windows tray round trip.
- `cargo test --manifest-path desktop/Cargo.toml --bin local-ai-hub-desktop shortcut -- --nocapture`: **13 passed, 0 failed**. Includes text-input focus yielding, dialog scope, registered project picker, native destinations and draft-safe task search. These are native tests, not live keyboard interaction.
- `install.ps1:45-62` checks the expected HEAD and rejects any modified or untracked file before installing. The current master checkout has 1,138 modified and 457 untracked paths, so updating the installed app from this root is blocked by the installer guard. No install or runtime replacement was attempted.
- Current installed desktop metadata observed earlier reports version 8.2.1; the binary has blank file/product version metadata. The installed runtime is not proven to contain the current source edits.
- Runtime tray, draft and keyboard interaction remains unverified because native window binding was unreliable in prior Computer Use attempts. No claim of live UI acceptance is made.
- Indexed `security_audit` inspected 3,326 files and skipped 449; it stopped with `workspace_changed`. It returned 26 medium findings, all marked test code, and 0 high findings. This is an incomplete workspace scan, not a clean security result.
- Indexed `review_diff` was accepted asynchronously as job `978b1648bef7400586b84d45467658ed`; its review result is pending and is not included in the acceptance evidence.

## 2026-12-22 Knowledge journey follow-up

- `cargo test --manifest-path desktop/Cargo.toml --bin local-ai-hub-desktop knowledge -- --nocapture`: **131 passed, 0 failed, 1 ignored**. Covered draft selection/recovery, project and revision fencing, stale or unknown save handling, cited sources, search, localization, compact rendering and navigation scope. These are unit/UI tests; no live Knowledge write or installed-app journey was performed.
- The active Hub is online at 8.2.1, but `local_ai_status` reports `active_model=null`. No inference or model-backed workflow was started.
- This checkpoint remains partial. The broader product audit still needs real backend journeys, current-revision security/review evidence, visual/runtime acceptance, and installation from an authorized clean candidate.
- Additional focused native cohorts passed: `cargo test --manifest-path desktop/Cargo.toml --bin local-ai-hub-desktop project -- --nocapture` (**165 passed**); `... models -- --nocapture` (**62 passed**); `... settings -- --nocapture` (**37 passed**); and `... task -- --nocapture` (**134 passed, 1 ignored**). The runs overlap by keyword and must not be added as unique coverage. They verify current-source presentation, scope and draft guards, not live service writes or installed-app parity.
- `cargo test --manifest-path desktop/Cargo.toml --bin local-ai-hub-desktop trace_ -- --nocapture`: **81 passed, 0 failed**. This verifies current-source trace navigation, exact identity/scope fencing, policy disclosure, paging and retained content behavior; it does not prove a live historical request trace.
- The official [Harfusha/local-ai-hub release page](https://github.com/Harfusha/local-ai-hub/releases) currently labels `v5.1.4` (2026-11-07) as latest, while reporting 2,536 commits to master since that release. This is not a source-matched candidate for the local 8.2.1 checkout. GitHub's release page failed to load the asset list, so no asset was treated as a verified installer or downloaded.
- A fresh Computer Use read bound window id `37688518` to the Local AI Hub executable and read its accessibility tree. It showed Request traces with Action `delegate:review:model_attempt` and no returned records. The screenshot regions displayed Bambu Studio instead of the selected Hub window, and accessibility clicks on Models and All traces left the tree unchanged. No setting or data was changed; live navigation and visual acceptance remain unverified due to the window/screenshot/input binding mismatch.
- Follow-up live project-picker check resolved the screenshot mapping after raising the Hub window. Filtering for `C:\Users\Adam\.local-ai-hub` showed the exact registered root and a separate child fixture; selecting the root updated the toolbar to `.local-ai-hub · C:\Users\Adam\.local-ai-hub`. The Projects response returned and its content showed `Current: .local-ai-hub` plus the same project root. This verifies project selection and project-list response in the installed 8.2.1 UI. The Projects view reported 63 registered roots, 13 content ready, 2 empty, 22 metadata only, 7 indexing, and 3 needing attention; no indexing control or write action was used. This confirms read-only project navigation only, not project knowledge search/index completion or live write journeys.

## 2026-12-22 Model overview state distinction

- A live `local_ai_status` read reported `active_model=qwen2.5-coder:3b`; the installed Models overview showed `Active: 0`. Source confirms these values describe different dimensions: `mcp_tools_status.py:79` forwards `scheduler.status().active_model` (the scheduler's resident route), while `desktop/src/views/models.rs:997-1011` renders `Active` from `/observability/active_request_count` and explains it counts active requests in the current Hub process. No display defect is demonstrated by the different values.
- The same overview explicitly labels missing telemetry and loaded-model detail as unavailable/not included in that overview snapshot. The dedicated Installed models and Loaded models views are present in navigation, but the live inventory screens and backing `/api/models` response were not verified in this follow-up. Keep installed-versus-loaded model catalogue acceptance open until those views are compared against the runtime APIs.
- Clarified the overview metric label to `Active requests` / `Aktivní požadavky` in `desktop/src/views/models.rs` and `desktop/src/views/i18n/models.rs`; this makes the request-count meaning explicit beside the resident-model route. Extended the existing UI test with an active request count of 2 and a Czech-label assertion. `cargo test --manifest-path desktop/Cargo.toml --bin local-ai-hub-desktop model_overview_uses_scheduler_producer_totals_instead_of_job_row_counts -- --nocapture`: **1 passed**. `git diff --check` passed for the two edited files. `python -B tools/check_docs.py`: 134 maintained Markdown files, 0 errors. `cargo fmt --manifest-path desktop/Cargo.toml --check` remains unsuccessful because it reports formatting differences across the already-dirty crate; no whole-tree formatting was applied.
- Read-only runtime checks against local Hub `127.0.0.1:11435` returned 18 rows from `GET /api/models`. The `qwen2.5-coder:3b` row is installed, with `size_bytes=1929912626`, `size_bytes_scope=on_disk`, `context_length=32768`, `backend=ollama`, and `loaded=null` (not reported by this installed-model response). `GET /api/models/resident` returned `loaded_models_available=true` and 0 resident detail rows. A fresh `GET /api/live/status?light=1&scope=process` reported `scheduler.active_model=null`, `inflight=0`, and `pending_jobs_total=0`; a subsequent `local_ai_status` also reported `active_model=null`. An earlier status sample reported `qwen2.5-coder:3b`, so model residency changed between observations; no inference was started. Runtime APIs agree on the current empty resident inventory. The live installed/loaded screens remain unverified because native UI automation was repeatedly stopped with Escape.
- `python -B -m pytest -q tests/test_desktop_smoke_inventory.py`: **6 passed**. This verifies bridge route mapping for the two model inventory views; combined with the live read-only GETs, the data contract is verified at the API boundary. It does not replace visual acceptance of the installed UI screens.
- A fresh indexed `security_audit`, request `req_77ae8eb2ac94`, returned no findings among 728 scanned files (0 high, 0 medium, 0 release-blocking). The scan is incomplete: it skipped 28 files and stopped on `time_budget`; inventory also identified an oversized `state/experiments/embedding-retrieval/e5-small-614241f-hub-prompt-candidate/tokenizer.json`. This is not a clean security result.
- `local_ai_repo` diff inspection confirms `desktop/src/views/models.rs` has a broader existing working-tree diff (289 additions, 54 deletions), so the small “Active requests” wording change remains part of that dirty file and no unrelated hunks were rewritten. The inventory bridge smoke cohort passed; visual acceptance of the installed model screens remains open.
- One direct read of `/api/live/status?light=1&scope=process` reported `dependency_status["preprocessing.status"]={degraded:true, deadline_ms:2000, reason:"probe_timeout"}` while the aggregate remained `success=true`, `degraded=false`. Source confirms only required availability probes determine aggregate Hub health. A direct read of `/api/preprocess/projects` succeeded and returned 63 project rows, including running and waiting code-index jobs; no preprocessing or indexing action was triggered. This establishes a bounded status-probe timeout, not a failed project-list route.
- A separate scoped read, `GET /api/preprocess/status?root=C%3A%5CUsers%5CAdam%5C.local-ai-hub`, returned `success=true` with exactly one row for the selected checkout: `running`, phase `hot_queries`, progress `98.5`, `paused=false`, `waiting=false`, and no error. No indexing action was triggered. The installed service therefore serves scoped preprocessing status even though its all-project live status probe timed out once.
- An unscoped `GET /api/preprocess/status` was rejected with HTTP 400 `root_required`; the endpoint contract requires an explicit repository root. No project data was returned or changed. This matches the scoped desktop read contract and prevents an implicit cross-repository status query.
- A read-only live `GET /api/models/manage` returned `success=true`, 18 model rows, and `running_status_available=true`. The first four returned models reported `running=false`. This confirms the installed model-management inventory route responds; the desktop route mapping is separately covered by the 6 passing `tests/test_desktop_smoke_inventory.py` checks. It does not prove a rendered model-management UI or pull/delete action.
- The desktop trace-index mapping `GET /api/debug-traces?limit=100` returned `success=true`, 100 items from a reported total of 6,000. Only response keys/counts were inspected; trace contents were not read. This verifies the first-page backend route, not later-page navigation or the rendered native trace UI.
- A read-only live `GET /api/rag/workspaces?limit=5&offset=0` returned `success=true`, 5 of 44 workspace rows, including the exact `.local-ai-hub` root. These rows did not report `root_available`; desktop source maps a rooted row without that evidence to `unverified`, not `missing`, and the focused unit test explicitly guards that distinction. This verifies list navigation and cautious availability labeling at the API/source boundary, not a live rendered view or search request.
- Current `install.ps1` source confirms the install/update gate: it resolves HEAD, optionally compares `-ExpectedRevision`, then runs `git status --porcelain=v1 --untracked-files=all` and throws on any output before prerequisite detection. Its declared parameter list has no dirty-tree bypass. The current 1,138 modified and 457 untracked paths therefore prevent a supported source install/update; the installed 8.2.1 runtime was left untouched.
- Fresh install-state check: desktop PID 34472 is still running `C:\Users\Adam\.local-ai-hub\bin\desktop\8.2.1\local-ai-hub-desktop.exe` (19,521,536 bytes, file/product version metadata absent, SHA-256 `0E521A4CAD9069C5F9B7B5C06B81462BA38FA6609CF6E384544EA56F427142D9`). The live Hub reports 8.2.1 online, Ollama online, `active_model=null`, and nominal VRAM pressure; its latest VRAM telemetry sample was pending/stale. No model inference was started. This confirms the current install identity, not acceptance of current source changes.
- `python -B -m pytest -q tests/test_status_snapshot_quality.py -k "preprocessing_status_has_bounded_budget_for_large_registered_projects or slow_status_dependency_degrades_within_deadline_and_keeps_shape"`: **2 passed**. The first asserts the 2s preprocessing budget; the second asserts timeout diagnostics preserve the status response shape. No runtime timeout change was justified by this evidence.
- The recorded projection-watcher recovery gap is still present in the current source: `repo_agent_state.py` SHA-256 matches `51646bc46b3fbf754ce7f8f378c621dca0961be39edb3d08e8285a6cfb2dbf4d`; after `watcher_error`, `_ProjectionGenerationWatch.failed` remains true and `get_generation` scans on every read. `iocp_file_watcher.py` retries failed arms but emits no successful-rearm event, and `tests/test_cold_task_reads.py` currently asserts continued scans after watcher failure. This is safe for correctness but loses warm-read performance after a recoverable Windows watcher error.
- At the time of this check, a separate `python -B -m pytest --run-all -n 0 -q` process (Python PID 9748, started 2026-12-22 16:07 +01:00) was still live in this shared checkout. No source edits or additional pytest runs should be made until it exits. A recovery change should only clear watcher failure after a confirmed successful re-arm, invalidate the cached generation, then prove one full validation followed by warm reuse.

## 2026-12-22 Watcher recovery follow-up

- Updated the projection watcher contract so `watcher_error` forces full scans until IOCP successfully rearms; `watcher_rearmed` invalidates once and restores warm generation reuse. Fatal worker exit stays fail-closed.
- `python -B -m pytest -n 0 -q tests/test_cold_task_reads.py tests/test_iocp_file_watcher.py`: **13 passed, 0 failed**.
- `git diff --check` for the four touched watcher/test files: **passed**.
- `python -B tools/check_docs.py`: **134 maintained Markdown files checked, 0 errors**.
- Readiness check reports Hub 8.2.1 online, Ollama online, `active_model=null`; no inference or model-backed review was started.

## 2026-12-22 Failure-candidate follow-up

- Re-ran cache candidates directly: **67 failed, 18 passed, 352 deselected** in 75.14s. The cache mixed stale history; it is diagnostic, not the current full-suite count.
- Desktop smoke: **31/31 passed**, including all 17 stale cached nodes.
- Fixed context-pack bounded Git listing to use `run_hidden` instead of passing unsupported `max_output_bytes` into stdlib `subprocess.run`.
- Context-pack, repo-tool, and resident-inventory acceptance cohort: **60 passed, 1 skipped** (Windows symlink privilege unavailable).
## 2026-12-22 Focused defect triage continuation

- Focused fixes and current test evidence are recorded in [Practical Function Verification](docs/PRACTICAL_FUNCTION_VERIFICATION.md#targeted-failure-candidate-triage-2026-12-22). This was selective `--lf` triage only; the full-suite baseline remains 98 failures and 2 errors. Installation and live installed UI acceptance remain blocked by the dirty checkout.
- The follow-up also strengthened and passed the supervisor transient/persistent health hysteresis tests. Read-only runtime checks identified the active 8.2.1 service and source checkout path; restart activation is deferred while preprocessing is running its diagnostics phase. Details: [Supervisor hysteresis and live process provenance](docs/PRACTICAL_FUNCTION_VERIFICATION.md#supervisor-hysteresis-and-live-process-provenance-2026-12-22).

## 2026-12-22 Desktop finder check

- Fresh rerun: `cargo test --manifest-path desktop/Cargo.toml command_search` **3 passed** and `cargo test --manifest-path desktop/Cargo.toml section_finder` **3 passed**. Source egui tests verify project-view filtering and Enter navigation, plus section-finder filtering and destination listing.
- The prior installed desktop keyboard-input anomaly was not reproduced in these tests and remains open for live UI verification.
- This check does not update the installed desktop or activate the dirty checkout.

## 2026-12-22 Live desktop and Ollama metadata findings

- Installed native Plan board rendered all **186/186** task rows after its loading state (**46 in progress, 14 blocked, 125 completed, 1 cancelled, 0 verified**). Finder navigation via Ctrl+K and selecting `Work / Plan board` completed. CUA multi-character typing was inconclusive; do not treat it as an app defect. No service data was changed.
- Source-only Ollama tags audit found that `tags_response` joins inventory details to a separately read digest; the base runtime holds those values in separate mutable cache keys, while the tiered runtime independently reselects a tier for the digest. Missing digest currently leaves top-level `complete=true`. Details and limits are in [Practical Function Verification](docs/PRACTICAL_FUNCTION_VERIFICATION.md). No source edits or broad tests were performed for this audit slice.

### 2026-12-22 Ollama contract current-state correction

- Historical correction superseded by the focused fix below: `/api/tags` no longer reads digest separately, and unknown/malformed identity lowers top-level `complete`.

### 2026-12-22 `/api/tags` identity fix

- `/api/tags` projection now uses only row-carried digest and reports `complete=false` when identity is missing, malformed, or row inventory is invalid. Tiered fixture verifies digest stays with selected tier.
- Focused metadata/tier validation: **10 passed, 29 deselected**. Exact command and evidence: [Practical Function Verification](docs/PRACTICAL_FUNCTION_VERIFICATION.md).
- Current checkout only; installed service/desktop remain on 8.2.1 pending safe activation and install gate resolution.
- Desktop connector recheck found the running 8.2.1 window but returned `Accessibility state unavailable`; no new live click-flow was completed. Earlier Plan board navigation evidence above remains the latest successful live flow.
- `local_ai_status` currently reports 8.2.1 online, Ollama online, `active_model=null`, `degraded=false`, GPU admission `background_lease`, and nominal VRAM pressure.
- `tools/setup.py::verify_source_revision` requires the requested SHA to match `HEAD` and an empty `git status --porcelain=v1 --untracked-files=all`; otherwise it raises `source checkout is dirty; refusing install from ...`. Fresh indexed status: **1,149 modified + 459 untracked paths**. No install or restart attempted; all paths preserved.
- The last preprocessing status observation reported active diagnostics. Status was not polled again; dirty-checkout rejection independently blocks install.

## 2026-12-22 Agent-facing surface recheck

- `python -B -m pytest -n 0 -q tests/test_surface_audit_policy.py`: **77 passed in 15.38 s**.
- `python -B tools/audit_agent_surface.py`: **success=true, errors=[]**.
- This verifies source-level surface dispositions and declarations. It does not verify installed runtime behavior or resolve the dirty-checkout install gate.
- Desktop layout matrix: `cargo test --manifest-path desktop/Cargo.toml ui_layout_audit::` **2 passed in 110.91 s**. It renders all registered views in English and Czech at four sizes, with empty and populated fixtures, and checks clipping. This is source-level layout evidence, not installed screenshots.
- Desktop conditional-control fixture: `cargo test --manifest-path desktop/Cargo.toml conditional_controls -- --ignored` **1 passed in 13.20 s**; its internal assertion covered 67 isolated controls. Native file chooser case was excluded.
- Desktop route pointer fixture: `cargo test --manifest-path desktop/Cargo.toml route_action_sweep -- --ignored` **1 passed in 230.04 s**. It hit-tests all route controls through isolated fixture transports; no workstation adapter used.
- Native renderer screenshot fixture: `cargo test --manifest-path desktop/Cargo.toml native_all_routes_visual_review -- --ignored` **1 passed in 11.40 s**, captured all 72 registered views using synthetic fixtures. Reviewed Overview, Plan board, Ollama management, Hub capabilities, and Client integrations. Contact sheet and five full-size samples are retained under ignored `desktop/target/ui-review-goal-2026-12-22/`; no live service data appears in these captures.

## 2026-12-22 Full desktop test follow-up

- First full desktop run: **1,325 passed, 1 failed, 18 ignored**. The failing `inspect_git_operation_with_valid_id` guard lacked an independent expected payload for the existing `commit-inspect` UI action. Source handler dispatches the exact operation ID and project root with no retry or confirmation.
- Added the precise `change_transaction` / `commit-inspect` expectation to `desktop/src/ui_conditional_review.rs`; focused test passed **1/1**. No production UI behavior changed.
- Full rerun: `cargo test --manifest-path desktop/Cargo.toml` **1,326 passed, 0 failed, 18 ignored** in **114.13 s**. Ignored native/manual tests remain outside this result.

## 2026-12-22 Ollama compatibility runtime/source divergence

- Direct loopback reads: `/health`, `/api/status`, and `/api/models` returned **200** (`/api/models` reported 18 entries); `/api/tags` and `/api/ps` returned **404**. The HTTP guide says the local loopback service requires no API token. Current source implements both GET handlers in `http_api_get.py`; the live route therefore does not match this checkout's source.
- Listener PID **2704** started at **2026-12-22 10:50:50Z**. `src/local_ai_hub/http_api_get.py` was last written at **18:37:11Z**, after process start. This is consistent with the live process retaining older route code; no restart was attempted because the source checkout fails the install guard and the last preprocessing observation was active diagnostics.
- Full compatibility unit module first exposed a stale alias fixture (**17 passed, 1 failed**): it inherited `model_listing_inventory()` but supplied only a details reader. The fixture now provides one complete inventory snapshot carrying both alias digests; `python -B -m pytest -n 0 -q tests/unit/test_http_ollama_compat.py` passes **18/18**. No compatibility fallback to a separately read digest was restored.

## 2026-12-22 Atomic Ollama installed inventory

- `OllamaRuntime` now publishes one `model_listing_snapshot` after each provider inventory read. Each row keeps name, on-disk size, context length, and normalized native digest from that same `/api/tags` response; inventory, details, and digest reads use that snapshot. Provider failure marks the retained snapshot `complete=false`.
- `TieredOllamaRuntime` continues to read one inventory per tier and retain only rows owned by the runtime selected for that model identity. No cross-tier digest lookup added.
- Regression check mutates the former split cache fields after a fetch; subsequent inventory and digest reads stay on original snapshot row.
- `python -B -m pytest -q tests/test_http_models_get_t18.py tests/test_tiered_model_identity.py tests/unit/test_http_ollama_compat.py`: **46 passed in 2.95 s**.
- `local_ai_task(action="review")`: **pass, findings=[]**, advisory review; backend reported degraded admission. No installed service refresh performed.
- Follow-up race audit: removed the split digest/details/completeness cache writes. llama.cpp fallback now builds rows from a local details dictionary; both provider paths publish snapshot before updating the installed-cache timestamp. Focused rerun after this refinement: **47 passed in 3.15 s**; `pyflakes` and targeted `git diff --check` passed.

## 2026-12-22 Live model inventory UI follow-up

- Read the installed desktop UI: Installed models showed 18 entries; searching `qwen3.5` returned two matches; Loaded models showed one active model. The same loaded card displayed `On disk 3.43 GiB` and `GPU memory 3.43 GiB`, while the installed inventory showed `On disk 1.80 GiB` for `qwen2.5-coder:3b`.
- Source trace: loaded inventory rows come from Ollama `/api/ps` `size` and `size_vram`; `model_residency_summary` mislabeled `size_bytes` as `On disk`. Changed this loaded-only label to `Resident size` / `Velikost v paměti`; installed inventory keeps `On disk` / `Na disku`.
- Added bilingual render regression and updated the loaded-card compact-layout expectation. `cargo test --manifest-path desktop/Cargo.toml model_library::tests::`: **24 passed, 0 failed**.
- Installed desktop still runs its existing binary; this source correction has not been installed because the shared source checkout fails the clean-install guard documented above.

## 2026-12-22 Endpoint analytics live verification

- Native Endpoint analytics loaded **526/526** historical route records. Filter `/api/ps` showed **6 calls, 100.0% success** since reset. The page labels these totals historical and warns they do not prove current availability.
- Direct current loopback recheck against `127.0.0.1:11435`: `/api/tags` **404**, `/api/ps` **404**. Current source routes exist; installed service still differs. Historical analytics are not treated as current endpoint evidence.

## 2026-12-22 Ollama inventory identity follow-up

- Source review confirms the llama.cpp fallback builds its listing rows from a local dictionary, publishes the complete snapshot pointer, then updates the installed-cache timestamp. No mutable `model_listing_details` cache read remains inside fallback publication.
- `/api/tags` projects digest and size from each row returned by one `model_listing_inventory()` call; it does not make a per-row digest-cache read. Missing digest keeps row identity unknown and makes the response incomplete.
- `TieredOllamaRuntime.model_listing_inventory()` retains a row only when that model resolves to the same runtime that supplied the row, preserving tier identity.
- Regression coverage already recorded above: 47 focused Python tests passed after the snapshot refinement; no additional test run was needed for this read-only follow-up.
- Installed Ollama view reports 18 models. Installed Loaded models view still shows `On disk 3.43 GiB` for the loaded qwen2.5-coder:3b card, confirming the source UI label correction is not present in the installed desktop yet. Installation remains blocked by the exact clean-source guard; no bypass attempted.

## 2026-12-22 Client integration flow follow-up

- Live desktop navigation reached Settings / Client integrations. The screen showed Auto-detect, Client status, Detect clients, instruction preview/install/remove, and client configuration preview actions. The initial click attempt produced no visible result; a later UI rebind failed because the window accessibility tree became unavailable. The click outcome is therefore not confirmed from live UI.
- Source route in `desktop/src/views/settings.rs`: client actions are enabled only with a selected repository root and a matching loaded operator-catalog entry. Clicks call `run_operator_operation`; `desktop/src/contracts.rs` packages them as `operator_run` with operation name, root, fields, and confirmation flag.
- Generic response handling stores rows and sets the result view. `desktop/src/shell.rs` exposes a `View result` action when a completed operation result is ready. This proves source wiring, not a successful live Client status response.
- `cargo test --manifest-path desktop/Cargo.toml client_`: **6 passed, 0 failed** (client operation naming/localization, confirmation scope, and configuration visibility checks).
- Current repository status from Hub: master, 1,150 modified, 459 untracked, 0 staged. `VALIDATION.md` is untracked; no files were staged.
- Direct Local AI Hub `client_status` returned a `generic_mcp` advisory profile with `instructions_integrated=true`. This verifies the status service response only; it does not prove that the desktop `operator_run` click completed or that its result panel rendered.

## 2026-12-22 Client status same-page result

- Added an inline Client status card on Settings / Client integrations. It identifies an in-flight action by request view and scope, and only displays completed data from the `Client status` result snapshot or an error with the matching operation label.
- Successful response summary uses returned `display_name`/`client_id`, `support_level`, and `instructions_integrated` values. It remains visible on the action page; the generic result view can still exist for details.
- Added Czech status strings and an accessibility-tree regression that renders a successful status snapshot on Client integrations and confirms the real response values are present without `View result`.
- `cargo test --manifest-path desktop/Cargo.toml client_status_result_is_rendered_on_integrations_page`: **1 passed, 0 failed**. First run exposed test-only locale setup mismatch; corrected fixture locale and reran successfully.
- `git diff --check` on the touched source paths passed. Runtime click remains unverified because desktop accessibility binding failed in the earlier attempt. No installation performed; the existing shared dirty-source install guard remains in effect.

## 2026-12-22 Installation source and version check

- Live Local AI Hub process inventory identifies the running desktop as `C:\Users\Adam\.local-ai-hub\bin\desktop\8.2.1\local-ai-hub-desktop.exe`. File metadata reports a 19,583,488-byte executable but no embedded FileVersion or ProductVersion.
- Repository installation docs identify `Harfusha/local-ai-hub` stable `v5.1.4` (2026-11-07), describe `master` as a release candidate, and say no signed Windows setup executable is published. Official GitHub release page currently shows v5.1.4 as Latest. This does not establish a safe update path from the installed 8.2.1 directory.
- Fresh Hub `repo_state` reports branch `master`, head `8649e5b73ab141836330957a65d64410159c2baa`, dirty tree, 5,535 changed files. Source bootstrap requires a clean, verified checkout. No cleanup, checkout, downgrade, or installer run performed.
- Install/update remains unverified and intentionally not attempted until installed version lineage and a matching verified release artifact are established.

## 2026-12-22 Install lineage correction

- Verified repository origin is `https://github.com/Harfusha/local-ai-hub.git`. Local tag `v8.2.1` resolves to `584d1ff0b02faaeda70983f546717c0a791a8fcf` (2026-11-26), and that tag is an ancestor of current master `8649e5b73ab141836330957a65d64410159c2baa` (2026-12-17). The running binary is stored under the matching `bin/desktop/8.2.1` directory and was last written 2026-12-22.
- GitHub has a v8.2.1 release page, but its expanded assets are only Source code (zip) and Source code (tar.gz); no Windows setup or desktop executable. The page labels v5.1.4 as Latest. Therefore matching release lineage is plausible, but exact installed binary commit remains unverified because its embedded version metadata is blank.
- Corrected prior installation conclusion: v8.2.1 is a real repo tag and the local master descends from it; this is not a different-repository mismatch. Still no safe source update from current checkout: 5,535 changed files violate the documented clean-checkout bootstrap contract. No installer run or worktree cleanup performed.

## 2026-12-22 Client status state isolation regression

- Added accessibility render coverage for the in-flight Client status state and matching failure state. The failure test also seeds a successful but unrelated Projects snapshot and confirms it does not appear as a completed Client status result.
- `cargo test --manifest-path desktop/Cargo.toml client_status_`: **2 passed, 0 failed**. Existing `client_` flow coverage remains **7 passed, 0 failed** before these two state-specific tests were added.
- This is UI state/render coverage, not live proof of a physical click reaching the installed Hub. The desktop window remains minimized and current CUA surface cannot restore it.

## 2026-12-22 Desktop Rust suite follow-up: empty index inventory

- Full `cargo test --manifest-path desktop/Cargo.toml` completed with **1,331 passed, 1 failed, 18 ignored** in 122.11 s. The failure was `views::models::paging_tests::index_inventory_has_one_empty_state_and_readable_page_ranges`: stale page offset 100 against `total=0` still showed `Previous`; after resetting the cursor, `Review this page` also remained on an empty page.
- Fixed empty authoritative inventory to reset `workspace_page_offset` to 0; gated page review behind at least one returned workspace.
- Re-ran the former failure: **1 passed, 0 failed**. Re-ran `cargo test --manifest-path desktop/Cargo.toml views::models::paging_tests`: **6 passed, 0 failed**.
- Full suite has not been rerun after the fix; prior 1,331 passes remain evidence for unchanged tests, not a post-fix full-suite pass.

## 2026-12-22 Desktop Rust suite after empty-inventory pager fix

- Re-ran full `cargo test --manifest-path desktop/Cargo.toml` after the two model pager fixes: **1,332 passed, 0 failed, 18 ignored, 0 measured**, finished in 116.21 s.
- The previously failing empty-inventory case now passes; route-wide wide/compact bilingual layout audit also passed.
- `git diff --check` remains the final whitespace check for source/documentation changes.

## 2026-12-22 Live Client status service check

- `local_ai_status` reports Hub online, version `8.2.1`, Ollama online, active model `mimo-v2.6:9b-q4_K_M`, `degraded=false`, and GPU admission available.
- `local_ai_coord(action="client_status")` returned `success=true`, client `generic_mcp` / “Generic MCP Client”, `support_level=advisory`, `instructions_integrated=true`, target `AGENTS.md`, MCP surface `stdio`, hook support `none`.
- This confirms a real backend status result. It does not exercise the desktop subprocess `operator_run` adapter or same-page render; UI window is still minimized.

## 2026-12-22 Client status Czech result copy

- Localized the `instructions_integrated` result in the Client status summary for both true and false values; prior Czech UI leaked English capability copy.
- `cargo test --manifest-path desktop/Cargo.toml client_status_`: **2 passed, 0 failed**.
- `cargo test --manifest-path desktop/Cargo.toml every_route_renders_at_wide_and_compact_sizes_in_both_languages`: **1 passed, 0 failed** in 108.75 s.
- `git diff --check` passed for touched UI, translation, and validation paths.

## 2026-12-22 Installed Client status journey

- In the running installed desktop, opened Settings / Client integrations and activated Client status. The operations area reported `Client status: response received`; the app stayed on the integrations page.
- The completed result still appeared only behind `View result`; no inline success summary or returned client fields appeared on the same page. This is a concrete installed-runtime UX gap, even though source now contains the inline result card.
- The live service result is separately evidenced above by `local_ai_coord(action="client_status")`. The desktop click proves request completion only; it does not prove which backend adapter supplied the result.
- No installation or restart performed. The source change is not yet present in the running installed binary; integrated update remains with the assigned coordinator after active tasks finish.
- Coordination handoff is blocked: four `send_message_to_thread` attempts to the assigned coordinator failed before producing an assistant response because dispatch used unsupported `reasoning.effort=minimal` (including when supported effort/model values were supplied). No readiness reply or install handle was received.
- Subsequent coordinator metadata reports `systemError` with the same unsupported effort error. A fresh process inventory showed the installed desktop still running from `bin/desktop/8.2.1`; it did not establish deployment readiness.
- A separate indexed search returned `outcome_unknown=true` after transport failure (`req_fc77c1979183`). It was not repeated. The existing source and runtime observations remain the available evidence.

## Client status unknown outcome

- The inline status card now distinguishes an unknown outcome from a confirmed failure and asks the operator to check the result. Added Czech copy and render coverage.
- `cargo test --manifest-path desktop/Cargo.toml client_status_` passed 2 tests. Other shared source changes were present during compilation. The previous full suite predates this edit.
- Client selection is disabled while its status request runs. Changing the selection clears the previous status snapshot and matching error. The same two focused tests passed after this change; interactive selection remains unverified.
- Added a direct regression for clearing only the matching result and error. The final focused run passed 3 tests with 0 failures.

## Live tags availability follow-up

- The running `127.0.0.1:11435/api/tags` now responds with HTTP 503 and a JSON inventory of 22 rows, `complete=false`. Three rows lack native identity: `minicpm5:15b-a2.5b-q4-k-m`, `qwen3.8:27b-iq3-s`, `qwen3.5:9b-nvfp4-vision`.
- Current source intentionally returns 503 for an incomplete inventory. Other rows contain real digests. Missing identities remain unknown; no synthetic digests were supplied. This response does not establish that the full desktop update occurred.
- Desktop process still runs from `bin/desktop/8.2.1` (PID 40224). Coordinator thread metadata still reports `systemError`.
- A separate live `/api/ps` request returned HTTP 200, `complete=true`, and an empty loaded-model inventory. This is a point-in-time observation of residency.

## Live AI route acceptance

- `local_ai_task(reason)` was admitted but failed preparing `basalt:qwen4-35b-a3b-stq3` with `native_readiness: system_commit_reserve_low` (`req_d54d4cbd261a`, job 1). The response explicitly reported `generation_dispatched=false`; no generated answer was verified.
- An explicit smaller installed model override was rejected with `model_override_not_configured` (`req_6a20bb03bf18`). No generation occurred on that route. No model was downloaded and no resource limit was changed.
- Windows reported approximately 13.4 million KiB free virtual memory during follow-up. This observation alone does not establish the guard's precise inputs.
- Added localized desktop guidance for `system_commit_reserve_low`. Unknown outcomes retain their warning. The focused `commit_reserve_failure_explains_memory` test passed.

## Live preprocessing status

- Scoped `preprocess_status` for the Hub checkout returned `waiting`, with diagnostic `Waiting for preprocessing slot (max 9)` (`req_da09567ee60a`). It reported 3,880 indexed files, 3,830 pending stub cards, and `content_ready=false`.
- The status response was scoped to this checkout and does not establish the number of registered projects or global slot occupancy. The source derives the slot message from the persisted waiting state. Actual worker ownership and progress remain unverified. No refresh or duplicate preprocessing was started.

## Reasoning route diagnosis

- The source router selects `heavy_code` for a nonheavy reasoning request, and the `reasoning` role for a heavy request when configured. `tests/test_model_routing.py` explicitly specifies this behavior. A small prompt can therefore select a large model when the configured `heavy_code` tier is large.
- The live failure names a 35B model, but the effective role mapping was not independently established. Changing the operator's model configuration or lowering memory reserves was not performed. The configured-tier override rejection prevents selecting an arbitrary installed model through this action.

## Direct desktop update

- `cargo build --release --manifest-path desktop/Cargo.toml` succeeded in 3m 42s. The running desktop was exited through its Preferences / Exit desktop action. Windows initially rejected replacement while it was running.
- The local release was installed with `tools/install_desktop.py --consume-built-binary`. Installed SHA-256 matched `f3b8fdc3b5d42f0c9bc7a38a4ecb1b8274a93c2d63b355bbc238fd5d666d96fb`. The previous executable was retained beside it as `local-ai-hub-desktop.previous-20261225211822.exe`.
- `hubctl.py desktop` launched the installed path. The new window was listed, but accessibility retrieval failed, so the new interactive flow is still unverified.
- The backend is an editable install of this checkout. No backend restart was performed while preprocessing reported active projects. Global project status reported 2 running, 7 queued, 5 waiting, 1 error, 15 complete, 24 stale and 6 missing. The Hub checkout reported `RuntimeError` in `hot_queries`. The service log also contained Windows access violations in isolated Rust parser workers. These observations do not prove the same cause.

## Direct backend restart and resumed indexing

- With the user's explicit approval, `tools/hubctl.py restart` returned `restarted` once. `/ready` returned `ready=true`, version `8.2.1`, and startup source fingerprint `b6beadd51bb238a99b81564fe94a6ff4b2ec30fc6991d66d9d115ebf0c91948b`.
- The live scheduler reported zero inflight and queued requests and GPU admission available. Project status showed indexing resumed, with two projects running after restart.
- The current source fingerprint was `a37955307642035c482793a8b6756c9a5d975e1ba52004de8cc7ef5e9a0dbd95`. `client.py`, `mcp_tools_task.py` and `service_generation.py` were modified after the backend process started. The running backend therefore does not match the latest shared source snapshot. No second restart was performed.
- Installed desktop SHA-256 remained `f3b8fdc3b5d42f0c9bc7a38a4ecb1b8274a93c2d63b355bbc238fd5d666d96fb`. The user stopped Computer Use during the live integration check; interactive acceptance remains unverified.
- After restart, focused checks for the subsequently modified client timeout, requested output schema and MCP semantic context files passed: 52 tests. These checks cover source only. No additional restart was performed.

## Client status bridge response correction

- The real desktop bridge `operator_run` for Client status returned `result.report.clients` and `detected_client`. The inline card previously expected a flat client object and therefore omitted the summary for automatic detection.
- Updated the card to read the detected client from the report. The render regression now uses the actual bridge envelope. `cargo test --manifest-path desktop/Cargo.toml client_status_` passed 3 tests, and the release build succeeded.
- This correction was made after the installed desktop build. The new release binary is in `desktop/target/release`; the running desktop must exit before its executable can be replaced. Computer Use was stopped by the user, so no UI action was attempted.

## Follow-up verification

- `python -B -m pytest -q tests/unit/test_http_ollama_compat.py tests/test_ollama_execution_identity.py` passed: 45 tests. The review confirmed that `/api/tags` projects digest and metadata from the same inventory snapshot, including local llama.cpp fallback details.
- Rechecked the installed desktop process after the graceful Windows close request. PID 32564 remained alive and responsive, so the rebuilt executable was not installed over the open file.
- `hubctl.py status` and `hubctl.py service-status` reported the backend online, ready, and with three models online. A read of `/api/preprocess/projects` on configured port 11435 exceeded the existing five-second client timeout. Current indexing completion is unverified.
- UI correction is in `desktop/src/views/settings.rs`; its focused Rust tests passed 3 cases and the release build succeeded. Runtime UI acceptance and installed binary verification remain pending.

## Installed desktop and live acceptance

- Installed the rebuilt desktop after the user authorized process termination. The old executable was saved as `bin/desktop/8.2.1/local-ai-hub-desktop.exe.previous-20261226005153.exe`.
- Installed SHA-256 `91d65807c3d902a6e2dc8174f0760678962725a5289f85cc8711d6969c22ef80` matched the release build. The new desktop process was PID 35356.
- In the live desktop, selected the Hub repository under Client integrations and clicked Client status. The page displayed `Client status check completed` and `Generic MCP Client · advisory · Client instructions are integrated.` The inline result was visible without opening View result.

## Backend after final restart

- `hubctl.py restart` returned `restarted`. Service status reported owned running supervisor 5712 and Hub 56624, `hub_ready=true`, `ollama_online=true`. `/ready` returned `ready=true`, version 8.2.1, runtime source SHA-256 `eb5f8bb442ec47a9a38982ff3f8ee6b623ed9af7713dc4281ee3b75bde2db8bd`.
- Scoped preprocessing status for this checkout returned `queued`, phase `project`, `content_ready=false`, waiting for worker execution. Index completion remains pending.

## Final runtime alignment

- After concurrent source edits, restarted the backend again. `/ready` returned `ready=true` and source SHA-256 `23d9eafee0988f44f7a8c471b7a21b0fb1e83396cb840a3e6c69b9ae84466cad`, matching the current package fingerprint.
- Scoped preprocessing now reports `running`, phase `project`, `content_ready=false`.
- Scaffold and cloud accelerator checks passed 46/46 in a serial run. The earlier parallel run failed two MCP response tests, which passed when rerun separately and serially. The cause of the parallel-only failure was not established.

## Live checks after deployment

- MCP artifact listing succeeded, request `req_4d4fdf6d4fb0`.
- Installed model inventory rendered in the desktop with runtime, context and disk size where known. Projects navigation initially reported a failed previous view. A separate desktop bridge read returned 60 projects successfully. The cause of the earlier failure is unconfirmed.
- UI automation stopped when user input was detected in the window. Further interactive verification remains open.

## Latest deployment and coverage

- Desktop release built successfully in 3m 40s. Installed SHA-256 `0e7672a8cfb3ef8fe554d2fbbc36d00aacb83442e22dea16003a478517c0735c` matched the build. Previous executable retained as `bin/desktop/8.2.1/local-ai-hub-desktop.exe.previous-20261226010839.exe`. Desktop PID 4128 responded.
- Desktop source includes the global inventory fix for more than 64 projects and the Recheck all inventories action. The focused global inventory Rust test passed.
- All read-only desktop bridge views exercised in the latest pass returned successfully. Model inventory rendered as an OpenAI-style list. Earlier Projects failure did not recur; its cause remains unconfirmed.
- Fixed missing background GPU config handling in `_igpu_task_fits`; focused background GPU tests passed 88/88. Updated the obsolete CPU/low router test to match documented auxiliary-only defaults and verify an explicit model override. Router and benchmark tests passed 53/53. Subagent tests passed 46/46. Ollama identity and generation tests passed 198/198.
- Backend restart returned `restarted`. `/ready` returned true and source SHA-256 `b1e6b8d2b355782b349bf865f7ebb3c6b4def03b3ab66a404140648fbe5d51be` matched the package fingerprint at verification. Scoped indexing reported queued in project architecture synthesis, with content not ready. Completion remains unverified.

## Subsequent verification

- Four language graph tests and the Tree-sitter thread safety test passed (26 cases). Global recheck bridge and exclusive resume checks passed (9 cases).
- Further source edits occurred after the latest backend startup, including `business_logic_export.py` and `treesitter_parser.py`. The running service remains ready, but its source fingerprint no longer matches the working tree. Repeated restarts interrupted indexing; defer further restart until the shared source stops changing. The installed desktop remains the verified `0e7672a8…` build.

## Search and runtime follow-up

- Targeted Ollama identity and Tree-sitter checks passed 69 cases. Business logic export checks passed 13 cases.
- Backend restart returned `restarted`; `/ready` and package fingerprint matched `74f6a35b76db0fe54afe21a581b130b4a6d5add59879c79e72354dddd464e962` at verification.
- The desktop bridge RAG search for `tags_response Ollama model inventory digest` returned relevant documentation and test paths. The response was successful; this check did not establish which retrieval component supplied each result.
- Scoped preprocessing returned queued, with 3,835 pending file-card enrichments and content not ready. Index completion is still pending.

## Installed Projects view acceptance

- The installed desktop rendered Projects successfully with 61 registered projects, 13 content ready, 2 empty, 24 metadata only, 8 indexing and 6 missing folders. It explicitly reported model-backed indexing waiting for capacity while CPU indexing could continue.
- The Hub checkout was shown as Indexing with project architecture synthesis. The view exposed Indexing controls and missing-folder navigation. No global recheck was dispatched during active indexing.
- Registered plan catalog and client timeout checks passed 19 cases. Three selected HTTP acceptance cases passed. A larger HTTP acceptance run was interrupted before completion. Basalt identity and scheduler admission checks passed 73 cases.

## Desktop update after global views

- `cargo test --manifest-path desktop/Cargo.toml global_` passed 25 tests after updating an obsolete overview label assertion. Release build completed and installed SHA-256 `2d05b049a98cde0ad9366cdd634f0351fd7915ceb2765aab3b6045a2e4a55a68` matched the build. Previous executable retained as `bin/desktop/8.2.1/local-ai-hub-desktop.exe.previous-20261226012815.exe`. Installed process 47040 responded.
- Rust files changed during the release build, so Cargo rebuilt once. Additional edits occurred during the second build; the installed executable is a successful candidate, and exact parity with the newest working tree is unverified.
- Installed Projects and repository search were exercised. Search displayed four source-backed results and an incomplete selection warning. This is a partial index result.
- Backend remains ready but its startup fingerprint differs from the current source, which continues to change. Restarting repeatedly interrupts index work. Further restart was deferred to allow the active indexing worker to progress.
- Live desktop search on the Hub repository returned four source-backed records and showed an incomplete-selection warning. Two process candidates were marked stale. Scoped index status later reported 97% estimated overall progress with an executing project phase, while 3,835 file-card enrichments remained pending. The percentage is not measured completion.
- HTTP server lifecycle and rate-limit checks passed 3 cases.

## Installed desktop and backend verification

- Release build completed successfully. Installed desktop SHA-256 `d1d908d2b673e3a08d3c52e9360960916a107e834ecc65240d25e10e640e09d8` matched the build. Previous executable retained as `bin/desktop/8.2.1/local-ai-hub-desktop.exe.previous-20261226013657.exe`. Desktop PID 63416 started and reported Hub online in accessibility state.
- Operation contracts, generator descriptions and requested output schema checks passed 133 cases. The assist schema fixture now supplies a configured text model.
- Backend restart returned `restarted`. `/ready` returned true and startup fingerprint `e67dc981b65f61783e637a1aea6be6f5a75486758f5c15edf0d39672b759b390` matched the source fingerprint at verification.
- Scoped preprocessing resumed unpaused with no reported errors. It was queued in the RAG phase at the last observation, with 3,623 of 3,885 files indexed and 3,835 pending file-card enrichments. Background scheduler admission was false, CPU background permission true. Content readiness remains false. Full indexing completion and exact desktop parity with subsequent shared-source edits remain unverified.

- Scheduler snapshot after restart showed zero foreground/inflight jobs, `capacity_sharing_active=true` and `background_allowed=false`. The scheduler source treats unavailable capacity snapshots conservatively as active sharing. The exact reservation owner or snapshot failure was not established. No GPU reservation was released.

## Windows native parser repair

- Reproduced a Windows access violation with installed `tree-sitter` 0.26.0 while extracting JavaScript module links from `tools/opencode_goal/*.js`. Disabling cyclic GC did not prevent the crash.
- An isolated probe with 0.25.2 completed 50 parses with explicit garbage collection. Pinned 0.25.2 in `requirements-ast-index.txt` and the `ast-index` extra in `pyproject.toml`.
- Installed the pinned version in the Hub environment. `pip check` passed. Native parser contract checks passed 39 cases and the crash-guard test passed 3 cases, including a new isolated repeated-traversal regression test.
- Restart succeeded and `/ready` returned true. The source fingerprint changed during startup, so the running fingerprint differs from the later shared working tree. Indexing was queued in RAG, with 3,623/3,885 files indexed and 3,835 pending card enrichments.
- Read-only GPU reservation status `req_71679121a54d` identified an active embedding reservation owned by the live Hub process. No reservation was released.

- A second restart after the parser installation returned `restarted`, and `/ready` was true. Startup fingerprint `cf5e9dbb6d655f7dc944b73b21882280ba8762ac0c2d8090d59104633a140c7f` differed from the later worktree `f088a4648badc8f90a103e650a453faf287a62bed4fcef2ad0ee80a5f8389e68` as shared source continued changing. Indexing was queued and content readiness remained false. Further restarts would interrupt indexing.

## Global operation navigation and desktop deployment

- Live desktop exposed an initial-load defect for global operations with no project selected. Manual Refresh returned 346 actual async jobs, with the partial-scope warning and Open project controls visible.
- The navigation guard now starts global operation, plan and task inventories without a selected repository. Focused rootless navigation tests passed (2). The global desktop tests passed 28 and registered operation/plan catalog tests passed 26.
- Live `/api/operations/inventory` returned 50 of 347 async-job rows, with 61 registered roots and partial scope. Counts changed during live use.
- Release build completed and installed SHA-256 `fe5993e192086f453033f8bc6957de940e0263ec19621741f92255d7a918a41b` matched the build. Previous executable retained as `bin/desktop/8.2.1/local-ai-hub-desktop.exe.previous-20261226015945.exe`.
- The new desktop started and displayed Hub online. Automatic navigation was verified by focused tests; the computer-use helper reported an active request during the final live click, so automatic loading in the installed UI remains unconfirmed.

## Installed navigation acceptance

- On the installed `fe5993e1…` desktop, searched for Async jobs and opened it without a selected project. The list loaded automatically with 343 jobs and an explicit incomplete-scope notice. Open project selected the owning Hub checkout.
- Returned to All projects, opened Plans and observed 57 plans across the first 20 of 61 registered projects. Open plan execution selected the owning DRD-OS project and displayed an execution snapshot. Restored All projects afterward.
- These live checks establish the tested navigation paths. They do not establish completeness of the partial inventories or acceptance of every desktop view.

## Index error guidance and resume

- Global inventory reported two projects with `rag_outcome_unknown` (filamentApp and jellyfin-web-subtitle-build). The stored message requires inspection before resuming. No uncertain embedding work was retried.
- Added localized project-row guidance for unconfirmed and incomplete embedding results. The focused Rust test passed. A release build installed with SHA-256 `74160160c6be95e36000356d33b4105e2d405afbf613a7f97e750cb33c8bf954`, matching the build. Previous executable retained as `bin/desktop/8.2.1/local-ai-hub-desktop.exe.previous-20261226021526.exe`.
- Explicitly resumed the Hub checkout without force refresh. The API accepted the request. Later status showed waiting for a preprocessing slot in the RAG phase, 3,623/3,885 files indexed and 3,835 pending card enrichments. No completion claim.
- Current registered plan/operation and native parser tests passed 30 cases. Backend readiness was true. The installed backend fingerprint remains different from the changing source tree.

## Installed runtime verification

- The installed desktop process ran from the expected versioned path. The Hub status command reported online, with managed Ollama and llama.cpp and three online models.
- The backend restart returned ready. The source fingerprint subsequently changed in the shared checkout, so exact source-to-running parity remains unverified.
- Targeted generated-assets, prompt-contract, HTTP lifecycle/rate-limit and benchmark search-mode checks passed 62 cases, with one symlink case skipped. The new index guidance passed its focused Rust test. Interactive inspection of the guidance was obstructed by a Windows picker overlay.
- The resumed index remains incomplete. Projects with an unconfirmed embedding outcome were left untouched pending inspection.

## Keyboard navigation to index inventory

- Activated the installed desktop and used Ctrl+K, entered Index inventory and pressed Enter. The loading state changed to Inventory loaded, and rows for filamentApp and jellyfin-web-subtitle-build were present.
- The accessibility tree exposed only a truncated portion of the inventory. This verifies keyboard navigation and loading, not the new per-row error explanation. Pointer clicks remained intercepted by PickerHost.

## Backend deployment parity and index recovery

- A controlled restart completed successfully. The running /ready endpoint reported ready=true and runtime source SHA-256 24e4afed5a1487da658d6585954425799e10a3eb99449cab91b4eeeb69259503, equal to the independently computed package fingerprint immediately afterward.
- The Hub checkout resume request returned success. The subsequent project response reported running in the RAG phase, 7/3,885 synchronized file references, content_ready=false and no error code. This is a new post-restart observation, not proof of completion. Earlier counts described a different observed state.
- Keyboard navigation to Index inventory succeeded in the installed desktop. Pointer clicks remained intercepted by PickerHost.

## Repeated RAG invalidation risk

- Read-only inspection of the live legacy RAG database found an existing index fingerprint that differs from the effective configuration fingerprint.
- In source, rag_storage sets index_reset on mismatch, while initialization preserves the old fingerprint with INSERT OR IGNORE. The preprocessing startup path consumes index_reset and invalidates legacy synchronization markers. A persistent mismatch can therefore trigger the same invalidation on later starts.
- The post-restart Hub project reported 7 synchronized references out of 3,885. This is consistent with the risk, but does not establish that every previous reference was invalidated or that the active project uses the legacy route.
- No further restart or metadata mutation was performed. A durable, crash-safe acknowledgement of the invalidation generation needs verification against the selected workspace route before changing startup behavior.

- Follow-up read-only registry inspection confirmed the Hub root is registered and the structural_rag_routes table is absent. The router's documented source fallback for an absent table is the legacy route. The startup invalidation path therefore applies to this registry when index_reset is set. No database rows were changed during inspection.

## RAG synchronization generation repair

- The preprocessing registry now records the effective legacy synchronization generation in the same SQLite transaction as invalidation. Repeated starts with the same target preserve rebuilt markers. A changed target invalidates again, including a return to the original configuration.
- Managed structural routes are excluded from legacy invalidation. Failed transactions do not acknowledge the generation and startup fails closed.
- The focused generation and embedding reset tests passed 13/13. Adjacent lifecycle and resume inventory tests passed 3/3.
- The controlled backend restart succeeded. /ready was true and the runtime source fingerprint matched the checkout. The live registry contained the 64-character legacy generation marker. The Hub resume request succeeded. Full indexing completion remains unverified.

## Live generation persistence after a later restart

- Supervisor log recorded a subsequent external stop/start at 02:27. Read-only inspection afterward found the legacy generation marker and 7 synchronized Hub references, the same count measured before that restart. This supports preservation across that restart.
- /ready returned true. The running source fingerprint differed from the current changing checkout at this later observation. No additional restart was issued.
- Focused dispatch and operational-mode HTTP tests passed 21/21. RAG incremental I/O tests passed 4/4.

## Global index inventory latency repair

- The live global inventory exceeded a 10-second request timeout. The RAG database was approximately 21.8 GB. Exact chunk counts were being computed across all workspaces for the global view.
- Global status now defers exact RAG coverage to the selected-project view and explicitly reports `rag_coverage_deferred`. Registry-based file synchronization progress remains available. Route identities are read in two batched snapshots around statistics collection, preserving the change fence.
- Focused status and route batch tests passed 33/33. Existing router and structural-route tests passed 16/16. A separate test checks two registry connections for 500 workspace identities and rejects changed routes.
- The virtual environment lost its Python launchers and had missing dependencies. Restored Python 3.13 launchers and reinstalled the editable project with dev and AST-index extras. No model weights were downloaded by this operation. `uv pip check` then passed for 163 packages.
- After the controlled restart, /ready was true and the source fingerprint matched. The actual global inventory returned 61 projects in 1.71 seconds, with coverage deferred and Hub synchronization at 127/3,885 files. The index was queued at the observation. Completion remains unverified.

## Desktop reconnect and installed navigation

- After a backend restart the installed desktop showed Hub online alongside a stale Request failed panel. The desktop now invalidates cached inventory reads on an offline-to-online probe and refreshes the eligible current inventory once.
- The focused release Rust test passed 1/1. The first release link failed with LNK1104 on an existing build output. Preserved that output under a previous filename and the subsequent release build succeeded with three warnings.
- Installed SHA-256 b3ae3b9f5245ba3c1b00a6f6fc96a835b6b7f4ebacc2a5742b110fa95f0ef1a0. Previous executable retained as bin/desktop/8.2.1/local-ai-hub-desktop.exe.previous-20261226030750.exe.
- The new desktop started and displayed Hub online. Ctrl+K → Index inventory moved from Loading to a populated list containing the Hub project. Automatic reconnect after a real outage was verified by the focused unit test only. No additional outage was induced for interactive acceptance.

## Generated output registration guard

- The project selector exposed registered test output under the Hub's artifacts/build tree. Automatic tool-agent registration now ignores generated installation subdirectories, including artifacts/build, desktop/target, bin/desktop, .venv and state. Explicit registrations and unrelated repositories are unchanged.
- The focused guard and synchronization-generation tests passed 4/4. The backend restarted successfully, /ready was true, the source fingerprint matched, and the Hub resume request succeeded.
- Existing registrations were not deleted or paused. Their cleanup remains a separate decision.

## Workspace index navigation

- The workspace inventory previously displayed Unknown when the API did not report an index status. It now displays Not reported. Registered, available roots offer Open project index in Details, using the existing project transition and draft protection.
- The focused release test passed. The release build succeeded with three warnings. Installed SHA-256 06f30e51fd566db853466a5e8b0ee216916126cd0fc0d167bbb1bfef0b40b973. Previous executable retained as bin/desktop/8.2.1/local-ai-hub-desktop.exe.previous-20261226032831.exe.
- The installed desktop opened Index inventory and exposed the new Not reported labels. Windows Security for an unrelated application intercepted the Details click. The interactive Open project index transition remains unverified.


### Inventory recovery from a GPU-bound phase

- A pending inventory request can now enter the CPU index lane from a non-CPU phase. The existing per-project lock and CPU admission remain in force. The inventory completion generation is still advanced only by the inventory scan.
- Focused validation: `pytest tests/test_preprocessing_enrichment.py::test_pending_inventory_redirects_under_cpu_admission tests/test_preprocess_active_priority.py -q -n 0` — 17 passed.
- After controlled Hub restart, `/ready` returned ready and resume succeeded. The workspace inventory request and completion generations both reached 1. RAG synchronization may still wait for GPU admission; full index completion was not established.

Final live check found 3,965 file references, zero pending hashes and 2 synchronized RAG references. The project was waiting on `gpu_gate_busy`; the desktop process was responding.


### RAG identity retry recursion

A live Python stack capture showed repeated `index_paths_step` frames at the identity retry. The retry now honors the observed space override even when a reindex target exists, and stops if identity changes again. The publication path retains its existing target update and mixed-space checks. Two focused tests passed, including a persisted old target and re-embedding of reused chunks into the new space. The Hub was restarted and `/ready` returned true. A subsequent stack capture showed a bounded model request instead of the repeated retry frames. Full RAG synchronization remains unverified.


### Backend package installation correction

A second live stack still showed the old retry. Python imported the installed wheel from `.venv/Lib/site-packages`, whose source differed from the checkout. Earlier restarts had therefore not deployed the checkout changes. Built `build/hub-recovery-20261226034630/local_ai_hub-8.2.1-py3-none-any.whl`, compared all packaged Python sources to the checkout with zero mismatches, stopped the Hub, installed the wheel without changing dependencies, and started it. The prior wheel remains in its original build directory for rollback. Installed `rag_maintenance.py` matched the source, `/ready` returned true and resume succeeded. Full RAG synchronization is still pending.

After the wheel installation, the live MCP `local_ai_status` returned success, Hub online, Ollama online and nominal GPU pressure. Capability availability is configuration/readiness evidence, not inference proof. The project moved from inventory into hashing with request/completion generation 2/2. The native window remains covered by an unrelated Windows Firewall prompt, so the interactive project navigation is still unverified.


### Clean backend startup and schema compatibility

The first clean wheel exposed a startup rejection of the two swarm inventory indexes. Added their exact existing definitions to the schema classifier. Two isolated schema tests passed and the stopped database schema classified successfully without modification. A new clean wheel from `build/hub-clean-20261226035559179839/wheel/` was installed and the Hub started. `/ready` returned true and its fingerprint matched the installed package. The project advanced to `code_index`, with zero pending hashes and inventory generation 3/3. The installed snapshot matched the checkout at installation time. Subsequent concurrent edits to `rag_search_helpers.py` changed the checkout, so the running snapshot is now behind that file. Full RAG completion is still unverified.

### Installed desktop, backend and live index verification

- Installed backend wheel: `build/hub-update-20261226041901/local_ai_hub-8.2.1-py3-none-any.whl`. The service restarted and `/ready` returned true. This is a clean snapshot. Concurrent checkout edits after packaging are not included.
- Focused backend checks passed 45 Ollama/preprocessing/RAG tests, 7 restricted plan-board tests, 1 registered-catalog wire test and 8 scoped FTS tests.
- Desktop release built successfully with three warnings. The installed executable SHA-256 is `3bf7932b6a75924fddc33e8e7cf2c3900c925c24a1b6b47ceed6912babcea152`. Previous executable retained as `bin/desktop/8.2.1/local-ai-hub-desktop.exe.previous-20261226041552.exe`. The focused project-card test passed 1/1.
- Live native UI: Ctrl+L, type the exact Hub path, Tab, Enter selected the Hub. Ctrl+K opened Client integrations. Keyboard focus on Client status and Enter showed running, then completed with `Generic MCP Client · advisory · Client instructions are integrated.` The result appeared on the same page. This was keyboard verification. A pointer click was intercepted by a Windows Security overlay, so pointer interaction remains unverified.
- Live project status after restart reported 3,989 files, 3,989 hashed, 3,989 deterministic, 3,987 code-indexed and 3,623 RAG-indexed. The subsequent observation showed lexical indexing at 3,584/3,989, queued for worker execution. `content_ready=false`. Full indexing completion remains unverified. These are point-in-time counters.

### Final backend refresh and project resume

- A later source comparison found nine changed backend modules. The focused Ollama identity, listing-deadline, resident-inventory and compatibility checks initially failed one outdated mock. Updated the mock to provide the native backend and digest identity. All 75 checks then passed.
- Built a clean wheel at `C:/Users/Adam/AppData/Local/Temp/local-ai-hub-release-aph1i5s8/wheel-final/local_ai_hub-8.2.1-py3-none-any.whl`. Its 678 packaged Python files matched the checkout at verification. Stopped the Hub, installed without dependency changes, then started it. `/ready` returned true.
- Explicitly resumed the Hub project through `preprocess_resume`, request `req_4801a991aabe`. The action returned success and queued the project. Its last observed phase was lexical, 3,584/3,989 files. Background scheduling was enabled and not paused. Full completion remains unverified.
- Checkout files differing from the installed package at the subsequent check: 0 (). The running installation is a point-in-time snapshot.

### Final desktop refresh

- Rebuilt the release desktop offline. Build succeeded with three warnings in 5m 34s. Installed executable SHA-256 `fc27b32731497c4eaf05865e94becf674331a6cdae97a64b7f7d05c922a41f38`. Previous executable retained as `bin/desktop/8.2.1/local-ai-hub-desktop.exe.previous-20261226043514.exe`. The new process responded and displayed Hub online.
- The new desktop opened Index inventory via the command palette. Keyboard activation opened a workspace detail showing its path, phase and Open project index control. Pointer interaction remains blocked by the unrelated Windows Security overlay.
- After the restart and build, the Hub project advanced to code indexing. The latest observation was 3,997/3,997 hashed and 3,987/3,997 code-indexed, with `content_ready=false`. The service still returned `/ready=true`. Complete indexing remains unverified.

### Workspace path search repair

- Index inventory search now submits on Enter. A full registered project path previously returned no matches because RAG searches workspace IDs. The HTTP handler now resolves an exact registered path when the workspace-name search has no matches.
- The focused HTTP paging and path-search tests passed 22/22. Installed a clean wheel from `C:/Users/Adam/AppData/Local/Temp/local-ai-hub-release-4va8q3l0/wheel/` after checking 678 Python files against the checkout. The previous wheel remains available.
- Installed the rebuilt desktop, SHA-256 `9dc48f4dedca98e522a948dc96cca6c27914a7bfbfd9045460d8f8f0f68ddd53`. Previous executable retained as `bin/desktop/8.2.1/local-ai-hub-desktop.exe.previous-20261226044329.exe`. Release build succeeded with three warnings.
- The live HTTP query for the full Hub path returned one correct workspace. The installed UI showed the same path and one result. Keyboard Enter was exercised. Pointer interaction remains unverified due to the Windows Security overlay.
- After the last restart, `/ready` was true. The latest index snapshot showed lexical 3,701/3,999, queued, `content_ready=false`. Full indexing completion remains unverified.

### Latest backend snapshot

- A subsequent source change tightened foreground index freshness checks. Six focused tests passed. Installed a clean wheel from `C:/Users/Adam/AppData/Local/Temp/local-ai-hub-release-aizethfz/wheel/` after comparing all 678 packaged Python files to the checkout.
- The service started and `/ready` returned true. The Hub index was queued in the lexical phase at 3,701/3,999 files. Full completion remains unverified. The desktop was responding at the last process check.

### Work orders and latest installed snapshot

- Live Work orders returned zero rows. The installed SQLite work-order store contained zero rows. The new desktop showed Known total 0, 62 registered, 56 authorized, 6 excluded and 0 unchecked. Scope remains partial.
- The real-store inventory, work-order execution/handoff, rollback and HTTP command tests passed 16/16 in isolated fixtures. Model responses were simulated in the work-order execution tests.
- A focused backend cohort initially passed 140 and failed 2 outdated expectations. Updated the Laya status fields and unknown-outcome recovery expectation. Both failed cases then passed. Nine foreground index freshness checks also passed.
- Installed backend wheel from `C:/Users/Adam/AppData/Local/Temp/local-ai-hub-release-vkbzh3u9/wheel/` after verifying 678 packaged Python files against the checkout. The service started and `/ready` returned true.
- Desktop release built successfully with three warnings. Installed SHA-256 `aefa5ea68256707b177ebe040ffce58592303798655d76d1619437d59b3dc501`. Previous executable retained as `bin/desktop/8.2.1/local-ai-hub-desktop.exe.previous-20261226050637.exe`. The updated Work orders page displayed the scope counts in the native accessibility tree.
- The Hub project was resumed with request `req_122b735d6dc9`. Before the latest restart it reached 3,937/4,002 lexical files. Full content readiness was not established.

### Native interface route verification

- The native fixture action sweep passed across 73 routes, with 1,260 button, event and request responses and zero unconfirmed actions. The sweep harness now accounts for scrolling and replayed parent controls.
- Live read-only checks covered 73 routes, 72 technical panels, 72 searches and 66 snapshots. Instruction compression has a dedicated panel. Workspace controls passed on 12 routes and selection workflows on 8 routes.
- Native fixture visual review passed with 14 screenshots covering seven sections in wide and compact layouts. Contact sheet and selected screenshots are in the ignored desktop/target/ui-review/20261226 directory. The live Windows pointer remained obstructed by a separate security dialog. Keyboard and accessibility checks remain the interactive evidence.

### Final local installation and index recovery

- Focused backend selection: 399 passed. Additional business-record, proxy, route and MoE replan checks: 73 passed. The native incomplete-inventory warning test passed.
- Installed the clean backend wheel from C:/Users/Adam/AppData/Local/Temp/local-ai-hub-release-8dt8pxp6/wheel/ after comparing 678 packaged Python files with the checkout. The previous wheel remains in its temporary release directory.
- Backend restart succeeded and /ready returned true, version 8.2.1, runtime source SHA-256 9b4f5d583a68c75e3d94ec9e7b1aab3a57a9a477ec0849a268c3f348ea365f7f.
- Desktop release built successfully with three warnings and was installed. SHA-256 9a9b82717acfe03a86da12ab98084c92294147856d5a7688341b1006ab52b55f. Previous executable retained as bin/desktop/8.2.1/local-ai-hub-desktop.exe.previous-20261226061035.exe. The installed process responded.
- Resume succeeded, request 9c210ba44e14469897605a89166ac757. At submission the Hub had 4,033 files and 4,033 hashes, 4,033 code-index entries, 4,025 deterministic entries and 3,997 lexical entries. Content readiness was false and 3,506 file cards awaited enrichment. These counts are a snapshot. Full index completion is unverified.

### Index inventory latency repair and final verification

- The live route sweep found Index inventory timing out. The underlying RAG database was approximately 22 GB. Workspace listing now uses committed per-file chunk counts and falls back to exact chunk queries for unknown counts. Structural and legacy listings are paged before expensive statistics are collected.
- The focused RAG paging/router tests passed 28/28, including known, zero and unknown counts. A read-only query on the actual database returned 42 workspaces in 6.19 seconds. The installed HTTP endpoint returned 42/42 in 4.31 seconds.
- The subsequent live native route sweep passed all 73 routes, 72 technical panels, 72 searches and 66 snapshots. Instruction compression uses its dedicated editor. The latest focused backend contract selection passed 152/152.
- The final wheel is C:/Users/Adam/AppData/Local/Temp/local-ai-hub-release-0xuo58ds/wheel/local_ai_hub-8.2.1-py3-none-any.whl. All 679 Python files matched at packaging, with no missing source files. /ready returned true with runtime source SHA-256 490577d87666481e9f5acf9f018fb1f2c438f98da7305f53444aafdcbee6f4c7.
- Index resume succeeded, request 3a4e63a6a43f4f7ab4b5e7497c2fc1e2. At submission 4,036 files were hashed, 4,035 code-indexed, 4,025 deterministic and 3,964 lexical. Content readiness was false. Full completion remains unverified.
- Three backend files changed in the shared checkout after packaging: registered_project_snapshot.py, registered_plan_catalog.py and operation_contracts.py. These later edits are outside the installed snapshot.

### Registry continuation and ongoing indexing

- The installed backend now uses the wheel at C:/Users/Adam/AppData/Local/Temp/local-ai-hub-release-wf1oe160/wheel/. All 679 Python sources matched at packaging. Runtime source SHA-256 b8009ac2a4e9e1d82b0104a90ca7c0c1dc738527b4214e889aa7bcdab9e3ef58. Readiness returned true.
- Registry and plan catalog tests passed 35/35, followed by 66/66 focused catalog and prompt checks. Live plan catalog returned a complete registry snapshot of 62 registrations and a successful continuation. Operation inventory returned HTTP 200.
- Index resume succeeded, request faf29468481d493792c34165fe9eae21. A later observation showed 4,039 hashes, 4,037 code-indexed files and 3,499 pending file-card enrichments. The project was running in code_index. Content readiness remains false.
- The compact preprocessing cohort passed 257 checks and had one spare-slot selection failure. All 11 cases of the selection test passed on immediate isolated rerun. No claim of a fully green cohort is made.
- The read-only card audit found 95 validated cached cards and historical current-pipeline failures including 73 compact source/schema failures and 3 unknown outcomes. No unknown outcome was replayed. The GPU preprocessing service had zero new batches since restart at the observation.
- The checkout continues to change during verification. The installed snapshot predates later edits to repo_plan/storage.py, operation_contracts.py, registered_plan_catalog.py and prompt_contracts.py. Further restarts would interrupt the active index job.

### Workspace watcher repair

- Fixed watcher exclusions to evaluate paths relative to the registered workspace. The Hub root named .local-ai-hub previously matched its own ignored directory name, suppressing source changes.
- Three watcher tests passed. An installed-module callback test dispatched a source modification under a .local-ai-hub root and retained exclusions for its internal metadata.
- Installed C:/Users/Adam/AppData/Local/Temp/local-ai-hub-release-3yaeu2gu/wheel/local_ai_hub-8.2.1-py3-none-any.whl after verifying all 679 Python sources. Runtime source SHA-256 511bd451a05bac487bca72a2e00fe21dbe4ac6842a82e89fb6075980f83d4d3f. /ready returned true.
- Resume succeeded, request e6bff75aeb2343bbbf6c38a1c33674a9. Content readiness remained false. The callback test did not verify native filesystem event delivery.

### Native watcher verification and fallback

- Installed watcher delivered a real Windows filesystem change in a temporary .local-ai-hub workspace. Internal metadata was ignored. This extends the earlier callback-only check.
- Aligned the Windows IOCP fallback with the same relative exclusions. Five watcher tests passed, including native delivery and fallback filtering.
- Installed wheel C:/Users/Adam/AppData/Local/Temp/local-ai-hub-release-_sc6iwcx/wheel/ after checking 679 Python sources. Runtime source SHA-256 647a1f508ae14e70d72b5096a869bc858de0bcdbc91094e9ae7e617a01a742e2. /ready returned true.
- Resume succeeded, request 408be50c1f594af3a8178235308cc79c. At submission 4,040 files had hashes. Content readiness was false.

### Rename handling

- Watchdog now reconciles both old and new paths on file moves, applying exclusions independently. Six watcher tests passed.
- A real rename under the installed watcher delivered created and deleted events in a temporary Hub-named workspace.
- Installed C:/Users/Adam/AppData/Local/Temp/local-ai-hub-release-aymrpcx6/wheel/ after checking 679 Python sources. Runtime source SHA-256 901a244881dc2f438f818a7a6198ec48467a7ab79bfe516e67090f7a1dcd6291. /ready returned true.
- Resume succeeded, request 69c8bae68cc344b78966995730770757. At submission 4,040 files had hashes. Content readiness was false.
- A read-only process stack sample showed the CPU preprocessing worker hashing a file and the GPU worker waiting. It does not establish completion or the identity of the worker's current project.

### Production watcher integration check

- The running preprocessor uses the handler in preprocess_scheduler.py, separate from the standalone preprocess_watchdog.py helper. The helper repairs alone do not prove production event delivery.
- A new isolated integration test registered a project with the real ProjectPreprocessor, renamed its source directory and confirmed that file_refs contained the new path and removed the old path. The test passed in 3.43 seconds.
- A process stack sample showed a CPU worker actively hashing and the GPU worker waiting. The Hub content-ready contract is still unproven.

### Desktop release and live status

- Eight native selection workflows passed against the running backend. The Czech and English operation-state label test passed.
- Native fixture review passed for four global views and locales. Screenshots are in `desktop/target/ui-review/20261226-global/` (ignored build output). The Czech operations screenshot was visually inspected.
- Built and installed desktop 8.2.1, SHA-256 `2f78571dd77a1db2e915b5d540450523f1316665112cd522ab6c2fa62785ea6b`. Installed process responded. Previous executable retained as `local-ai-hub-desktop.exe.previous-20261226065510.exe`.
- Backend remained running. `/ready` returned true with runtime source SHA-256 `901a244881dc2f438f818a7a6198ec48467a7ab79bfe516e67090f7a1dcd6291`. Root indexing reported 4,041 hashed files, 3,944 lexical files and `content_ready=false`. Full indexing completion remains unverified.

### Updated backend and resumed index

- Rebuilt wheel from checkout and compared packaged Python files with source. No mismatches at build verification. Installed with no dependency changes after confirmed Hub shutdown.
- `/ready` returned true for 8.2.1, runtime source SHA-256 `e35564908eb7f35e40f2eb70dd52aa53e95ac8ef29b77d568e4d8c3ca3729524`. Resume returned success.
- Subsequent status reported running, hash phase, 2,816/4,044 files hashed, no error code, `content_ready=false`. Indexing is still in progress.
- Nine focused preprocessing and production watcher tests passed. Eight native selection workflows passed against the updated backend. Desktop release and native fixture checks are recorded above.
- Five minutes after resume, all 4,045 files had hashes. Lexical indexing was queued at 3,997/4,045 with no error code. `content_ready=false` remained. No further restart was performed.

### Follow-up on indexing admission

- Root reached RAG after hashing: 4,066/4,067 hashes, 3,626 RAG-indexed files. At observation the root waited for a preprocessing slot, with no error code.
- Read-only database inspection showed 6 queued, 3 running and 36 waiting unpaused projects. Six waiting rows reported embedding GPU admission timeouts. Paused rows with unconfirmed outcomes were left untouched.
- A live process stack showed a sentence-transformer embedding call executing and the RAG worker waiting on shared computation. The GPU lease belonged to that live Hub process. No lease was released and no service was restarted. Full root content readiness remains unverified.
### RAG progress follow-up

- Root remained running in RAG with no error. Synced references advanced from 564/4,071 to 779/4,071 in this observation window. The intermediate plateau was an active sentence-transformer batch. Process memory rose above 10 GiB of GPU use during inference, then fell after the batch completed. The next RAG step had started.
- Full completion remains pending. Observed counts may grow as file inventory changes.
- The root resumed RAG after `source_changed_before_publish`; the recorded changed files were outside this validation edit. A targeted resume returned success and elevated the root's scheduling priority. At follow-up it was running at 841/4,071 RAG-synced files, with no error code. Hashes were 4,045/4,071. Full content readiness is pending.
- Continued sampling the active RAG phase. The root advanced 841 to 904 synchronized files in about two minutes, with no error code. It remains at `content_ready=false`; 4,044 of 4,071 files were hashed at the latest observation.
- Root reached 966/4,071 RAG-synced files, up from 904 after the next batch; no error. Installed Hub reports embedding active_device=cpu, torch CUDA available, and scheduler background_allowed=false in `active` operating mode. CPU fallback is currently handling background embeddings. Exclusive preprocessing mode was not enabled because it resumes every registered project, including paused roots. Index remains incomplete.
### Resume after embedding failure

- Switched Hub to active and resumed the Hub root. The previous failure was a tensor creation error from the embedding backend. A local CPU model check succeeded on mixed and long inputs and tokenized 2,607 chunks from 64 candidate files without reproducing the error.
- The root returned to inventory and then code indexing. Latest observation reported 2,888/4,107 RAG-synced files and no current error. Counts changed during inventory reconciliation. The original failing batch was not identified. Full readiness remains pending.
### Code index recovery

- The code-index database approached the default 512 MiB cap. The local `config.toml` override now allows 1 GiB. Free space was about 55 GB. The database and sidecars subsequently reached about 544 MiB.
- Increased the code-index allowlist cache from 4 to 16 roots to reduce repeated path resolution across scheduled projects. The 14 focused demand tests passed. Installed the updated wheel and restarted the Hub.
- Restart marked an unacknowledged code-index checkpoint as unknown. Read-only inspection found 2,859 committed rows, 2,779 matching inventory hashes and 80 stale rows. The supported root resume rechecked inventory. Latest status was running in hash with no error. Full readiness and the performance improvement remain unverified.
### Continued live indexing

- Root inventory/hash reached 4,147 files and the code index database contained 4,147 root rows. The Hub advanced from code index into RAG.
- Embedding runtime is now CUDA. RAG synced count restarted at a lower value while the runtime route changed, and the Hub recorded one retryable `gpu_gate_busy` timeout. The root resumed and advanced to 1,318/4,147 synced files with no current error. Full content readiness is still false.
- Continued sampling the active root after the CUDA/CPU route changed. RAG rose from 1,191 to 1,243/4,147 over the next minute. No error. The runtime currently reports CPU as active and background GPU admission is unavailable in active mode.
