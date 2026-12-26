# Practical Local AI Hub verification

**Status: partial; overall feature audit remains open.** This report records
observed behavior and limits. It does not claim release acceptance or complete
coverage.

## Snapshot

- Checkout: `master`, HEAD `8649e5b7`, observed 2026-12-21 14:03 +01:00.
- The worktree was already heavily modified: 1,058 modified paths and 433
  untracked paths. All checks ran against that live worktree, not a clean
  release candidate. Follow-up desktop source and regression-test changes are
  recorded below; no installation or service restart was performed.
- Python: 3.13.2.
- One Hub status snapshot reported Hub 8.2.1, active model
  `qwen2.5-coder:3b`, GPU admission available, and nominal VRAM pressure.
  Successful `local_ai_task` replies named both `mimo-v2.6:9b-q4_K_M` and
  `qwen2.5-coder:3b` on separate calls. Model routing varies by call; actual
  device placement and source/install provenance remain unverified.

## Completed checks

| Check | Result | What it proves |
| --- | --- | --- |
| `python -B -m pytest -n 0 -q -m "mcp and fast"` | 2,296 passed, 3 skipped, 26,071 deselected; exit 0; 1 warning; 14:38 | Selected MCP/fast tests pass on this dirty checkout. It is not full-suite or full-feature coverage. |
| `python -B -m pytest -n 0 -q -m "http and fast"` | 4,264 passed, 6 skipped, 24,105 deselected, 6 subtests passed; exit 0; 1 warning; 34:13 | Selected HTTP/fast behavior passes. It is not full-suite or full-feature coverage. |
| `python -B -m pytest --run-all -n 0 -q` | 28,166 passed, 210 skipped, 13 failed, 67 subtests passed; exit 1; about 2:57 | Broad full-suite run on the shared dirty checkout while other test activity was concurrent. Useful inventory evidence, but failures remain unreconciled and this is not clean candidate acceptance. |
| `python -B -m tools.candidate_check --check package_native` | Passed; 1.851s; candidate SHA-256 `6a4b05025fe69b1f63498a76e5175344e4652b8478c2d147517d061730c3046c`; 0 changed paths | Focused package/native check ran against an unchanged local snapshot. It does not install or validate a packaged desktop binary. |
| `python -B -m tools.candidate_check --check recovery_journal` | Passed; 22.121s; candidate SHA-256 `310a31512fca7a994444753cfd4ea6b9a5cf656e71166604436f6efde849c791`; 0 changed paths | Focused recovery-journal check ran against an unchanged local snapshot. It does not prove service-installed recovery behavior. |
| `python -B -m tools.candidate_check --check diagnostics` | Passed; 3.93s; candidate SHA-256 `d7c682b870b91659addd4da50ce306e535c5df91c08bb9aedb078de102314ff7`; 0 changed paths | Focused diagnostics check ran against an unchanged local snapshot. It does not establish a complete diagnostics feature inventory. |
| `python -B -m tools.candidate_check --check diagnostics` (later candidate) | Passed; 4.475s; candidate SHA-256 `63e900d8eaf2711d9b4f96773b69e0e196e74ef2a3373716202e5e249c6a7a21`; 0 changed paths | Diagnostics HTTP roundtrip, desktop archive and diagnostic fixtures passed on this later unchanged snapshot; installed diagnostics remain unverified. |
| `python -B -m tools.candidate_check --check project_status` | Passed; 4.642s; candidate SHA-256 1331bd88a6f4c530cb2465b61c11e30079f828549a65cbbfd85046bf70315cb8; 0 changed paths | Focused project-status wrapper passed against an unchanged local snapshot; it does not prove all real project/worktree states. |
| `python -B -m tools.candidate_check --check project_status` (later candidate) | Passed; 3.505s; candidate SHA-256 `8c26127e167de3bd1d7d4af56d3879ec8b5b022986d39af0d98c12193f8dc07f`; 0 changed paths | Focused project-status fixture passed on a later unchanged snapshot; it does not prove all real project/worktree states. |
| `python -B -m tools.candidate_check --check qualification` | Passed; 4.781s; candidate SHA-256 253c9dba80429377b5bd28b93d6323ed0a037b260406b27d8dbc22e1ad804f3f; 0 changed paths | Local qualification fixtures passed; no physical device placement or live inference quality was measured. |
| `python -B -m tools.candidate_check --check laya` | Passed; 17.47s; candidate SHA-256 7d0a9c54c6181a75d151752afb53306f3c38e5c7e0734e073e664e73a8a68dd5; 0 changed paths | Focused local Laya wrapper passed; it does not establish live model readiness or advisory quality. |
| `python -B -m tools.candidate_check --check execution_budget` | Passed; 37.732s; candidate SHA-256 961cd904ab295a5a04e094fff24fb0ecdbe628c66a706aac0da84f773b5bb01e; 0 changed paths | Local execution-budget wrapper passed; this does not prove every live task route obeys the budget under provider failures. |
| `python -B -m tools.candidate_check --check business_links` | Passed; 10.633s; candidate SHA-256 6b1866a429772bd210e4e77bb532395812983596fb2efe3f8e701c155def9558; 0 changed paths | Local business-link fixtures passed; no independent precision/recall or arbitrary-project semantic acceptance was measured. |
| `python -B -m tools.candidate_check --check business_links` (later candidate) | Passed; 9.531s; candidate SHA-256 `81ee7c1e04c668cb043c662b6f77b4706351a07fbebdfad25d25b8fac514f990`; 0 changed paths | Source-link fixtures passed on the later unchanged snapshot; independent semantic precision/recall and arbitrary-project acceptance remain unverified. |
| `python -B -m tools.candidate_check --check knowledge` | Passed; 107.473s; candidate SHA-256 `9f63559856e7d9b5105385a99006766b7397be25d199542b929ec8abb304af3e`; 0 changed paths | Knowledge fixture suite passed on an unchanged local snapshot. It does not provide independent semantic precision/recall or arbitrary-project acceptance. |
| `python -B -m tools.candidate_check --check transport_reranker` | Passed; 28.627s; candidate SHA-256 `fa80e5864aa087a0169d3d0f062a109c3d6c06e65080f70737b0d821cd6b919d`; 0 changed paths | Focused local transport and reranker fixtures passed. Installed transport and physical model quality remain unverified. |
| `python -B -m tools.candidate_check --check agent_reads` | Passed; 5.119s; candidate SHA-256 `8d73286c9f7ebd3ddad3b7250f8d5d16c668e20437781ebe499f4f805132c1dd`; 0 changed paths | Focused local task-read and review-grounding fixtures passed; live model quality and all action routes remain unverified. |
| `python -B -m tools.candidate_check --check migration` | Passed; 41.314s; candidate SHA-256 `37b689d35fe0c2be39c85f1c284e8d5abdeea8ab35c4340f8844c6178916a868`; 0 changed paths | Local migration fixtures passed; installed cross-version update, service restart/rollback, independent principals and hosted CI remain unverified. |
| `python -B -m tools.candidate_check --check execution` | Passed; 153.385s; candidate SHA-256 `1c421b98864a9d9a9ef621b31ded5ae96a019e537095c4e41b1b7f35c473198a`; 0 changed paths | Focused VEE/GCI execution fixtures passed on an unchanged snapshot. This does not provide host receipts, installed execution proof, or full production authorization acceptance. |
| `python -B -m pytest -n 0 -q --tb=short tests/test_desktop_control.py tests/test_desktop_degraded_reads.py` | 459 passed; 3.25s | Offline health fallback is limited to `retryable=True`; `None` and `False` do not issue the follow-up health probe. |
| `cargo test --manifest-path desktop/Cargo.toml --locked installed_model_facts_remain_visible_with_four_or_more_results` | 1 passed; 0.19s | Four nonresident model cards retain on-disk size, context and runtime facts at 390px/1200px in English/Czech, and size is not labeled as memory. |
| `cargo test --manifest-path desktop/Cargo.toml --locked czech_model_library_text_is_translated` | 1 passed; 0.00s | Confirms the Czech translation for the on-disk model size label. |
| `cargo test --manifest-path desktop/Cargo.toml --locked views::requests` | 54 passed; exit 0 | Requests UI regression coverage includes reset to first page, one debounced dispatch, pending state, repository-scope fencing, same-scope result retention, rejection of late responses, clicking Refresh from an async-jobs error state to issue a fresh inventory request, and CZ/EN AccessKit help at 535px/1200px distinguishing history-wide main search from filters on the loaded page. Backend metadata filtering before cursor paging plus Czech casefold passed 2/2; HTTP GET/POST paging passed 1/1. This verifies the native UI test harness, not a packaged desktop build. |
| `python -B -m pytest -n 0 -q tests/unit/test_source_cucumber_links.py tests/test_business_source_claim_paging.py tests/test_business_logic_query_projection.py tests/test_preprocessing_enrichment.py::test_scenario_step_links_are_exposed_through_knowledge_query` | 69 passed; 22.76s | Synthetic and temp-project integration coverage for scenario-link pages, continuation revision binding, claims and knowledge projection. This does not execute linked steps or prove semantic accuracy. |
| `python -B -m pytest -n 0 -q tests/test_http_post_telemetry_timeline_t18.py tests/test_http_post_route_registry_t18.py::test_telemetry_timeline_handler_preserves_success_and_error_contract tests/test_telemetry_timeline_paging_t18.py` | 15 passed; 5.04s | HTTP test-server coverage for POST timeline search/event filters, cursor paging and GET/POST contract. It does not exercise an installed service. |
| `python -B -m pytest -n 0 -q tests/test_agent_state_projection_integrity.py tests/test_agent_task_scope.py tests/test_agent_tasks.py::test_task_query_bounds_rows_scanned tests/test_agent_tasks.py::test_task_query_scan_window_is_bounded_before_stale_filter tests/test_agent_tasks.py::test_task_query_skips_stale_candidate_before_page_limit` | 67 passed, 1 skipped; 79.52s | Current task projection and bounded query selection pass. The skip is `directory symlinks are unavailable` on Windows; it does not prove host symlink acceptance. |
| `python -B -m pytest -n 0 -q tests/unit/test_mcp_review_assessment_reuse.py tests/test_audit_review_delivery_quality.py tests/test_review_changed_citation.py` | 30 passed; 5.76s | Assessment reuse, review delivery quality and changed-citation checks pass in the local test harness. A before/after candidate measurement attempt failed because Git returned 128 after the tests while another CI pytest was active; therefore this is test output evidence, not candidate-bound acceptance. |
| `python -B -m pytest -n 0 -q tests/test_bounded_work_scope.py::test_task_bound_rollback_closes_barrier_on_partial_or_review_handoff tests/test_desktop_control.py::test_read_only_probes_health_when_hub_is_offline tests/test_desktop_degraded_reads.py tests/test_git_change_benchmark.py::test_context_benchmark_is_explicitly_an_estimate tests/test_preprocessing_overhaul.py::test_idle_diagnostics_launches_quoted_unicode_command_as_argv tests/unit/test_rag_direct_cpu_bypass.py tests/unit/test_source_cucumber_links.py` | Initial run: 36 passed, 4 failed; follow-up: 41 passed; 43.85s | Historical intermediate dirty-tree result: the follow-up passed after a temporary guard allowed OpenVINO GPU only for qualified routes. That guard was later removed on 2026-12-22; see “Update — 2026-12-22 OpenVINO reranker qualification gate” and the later 38/38 and 24/24 runs. These older results do not describe the current route behavior and are not physical OpenVINO hardware evidence. |
| `LOCAL_AI_TEST_LIVE_MCP_HTTP=1 python -B -m pytest -n 0 -q tests/test_mcp_http.py::test_real_hub_status_over_http` | 1 passed; 5.14s | Configured live Hub status is reachable over HTTP. Test used `auto_start=False`; it does not verify every tool call. |
| `LOCAL_AI_HUB_OPENCODE_LIVE_STATUS=1 python -B -m pytest -n 0 -q tests/test_opencode_pipe_windows_e2e.py::test_managed_appcontainer_opencode_mcp_reads_live_hub_status_without_autostart` | 1 passed; 7.93s | Managed AppContainer Node client reached live status and repo-status tools through MCP using a temporary workspace. It does not verify a user-installed OpenCode setup. |
| Focused async replay, malformed-executor, HTTP mapping, and safe-metadata tests | 24 passed; 2.22s | Current replay and terminal status contracts pass. Cancelled replay maps to HTTP 409. |
| `python -B -m pytest -n 0 -q tests/test_async_job_corrupt_result_regression.py` | 3 passed; 0.95s | Invalid JSON, JSON `null`, and JSON list in a completed job fail closed as `outcome_unknown` for both result retrieval and idempotent replay. |
| `python -B -m pytest -n 0 -q tests/test_bounded_app_integration.py::test_browser_command_preserves_signal_exit_status -rs` | 1 skipped; reason: `POSIX signal exit status` on Windows | This behavior cannot be exercised on the current Windows host. |
| `python -B -m pytest -n 0 -q tests/test_agent_state_inventory.py -rs` | 4 passed; 0.63s | Inventory missing-path and sidecar classification pass. The test named `test_inventory_rejects_missing_or_symlinked_db` does not create a symlink. |
| `python -B -m pytest -n 0 -q tests/test_http_models_get_t18.py` | 9 passed; 0.96s | Synthetic `/api/models` projection keeps unknown metadata null, reads listing metadata from one Ollama tags inventory, and does not infer loaded runtime state. No live `/api/models` request was made. |
| Temporary file-symlink probe for `inspect_agent_state_inventory` | `NOT RUN`; Windows `CreateSymbolicLink` failed with `WinError 1314` | Current host lacks privilege to create the symlink; symlinked DB behavior remains unverified. |
| `local_ai_status` | Hub online; brief status returned | Status endpoint works. Snapshot is not installation provenance or GPU-placement proof. |
| `local_ai_repo` map, file lookup, test matrix | Requests returned; test matrix reported incomplete scan of 40 files | Navigation works. Matrix explicitly warned `test_case_result_limit_reached` and `test_case_scan_incomplete`; cannot prove complete coverage. |
| `local_ai_coord` task creation and checkpoint | Both succeeded | Agent OS task/checkpoint writes work. Task remains `planned`; transition request with `in_progress` was rejected as invalid. |
| `local_ai_artifact` source paging | Source returned across continuation offsets | Bounded source retrieval works when callers follow offsets and file SHA. Responses were small pages, not one full-file response. |
| `local_ai_task` reason | One bounded request succeeded with 512 max tokens | Reasoning route can return usable advisory output. Reply named `mimo-v2.6:9b-q4_K_M`. |
| `local_ai_task` review | Minimal review and review of the new regression test succeeded with 512 max tokens; both returned `usable_advisory` | Review route works for these small inputs. It is advisory, not deterministic proof. |
| `python -B tools/check_docs.py` | 134 maintained Markdown files checked, 0 errors; exit 0 | New evidence report passes repository documentation checks. |
| `python -B -m pytest --run-all -n 0 -q` | 28,158 passed, 210 skipped, 9 failed, 67 subtests passed; exit 1; 3:04:46 | Full test collection completed on the shared dirty checkout. It is not a clean-tree baseline. |
| Focused rerun of the nine reported failures | 7 passed, 3 failed (10 collected because the timeline case is parametrized); 2.56s | Reproduced failures: projection test expects removed `_GENERATION_CACHE`; offline desktop readiness calls `/health`; enabled telemetry timeline returns HTTP 400. Six prior failures passed on rerun. |
| Desktop fallback source/test contract inspection and regression cohort | `_online()` sets thread-local `retryable`; current `_reachable()` calls `/health` only when retryability is exactly `True`; the None/False regressions pass in the 459-test desktop cohort above. | The retryability fallback defect was fixed and regression-tested. Installed Hub reachability behavior remains unverified. |
| Current `local_ai_repo` test matrix | 40 files emitted; `scan_complete=false`, `test_case_result_limit_reached`; response truncated | Matrix is not a complete feature or test inventory. |
| `local_ai_repo(action="search")` | Search with `summarize_results=true` returned 413; advisory summary also failed source/shape validation. Narrow search without summary returned one result with `coverage.complete=false` and more pages available. | Search works for bounded pages; summary and complete inventory are NOT VERIFIED. |
| `local_ai_repo(action="solve")` | Unsupported `focus` field rejected with terminal 400; valid root/task call timed out after 300s at tool layer | Solve result and any mutation state are unconfirmed. No retry; no native implementation fallback was attempted. |
| Current `local_ai_status` | Hub 8.2.1 online, Ollama online, active model `qwen2.5-coder:3b`, GPU admission available, `vram_pressure=nominal`; an earlier snapshot reported no active model and unknown VRAM pressure | Status values changed between calls. Neither snapshot proves inference placement or stable readiness. |
| `local_ai_rag(action="search")` | An invalid `limit` argument was rejected with terminal 400. A prior corrected semantic search ended `reranker_outcome_unknown`, HTTP 504, `cleanup_unconfirmed=true`, `terminal=false`, `retryable=false`. A later independent corrected lexical query succeeded with five FTS5 results, `fully_indexed=false`, `degraded=true`; embedding reported `gpu_reserved`, semantic fallback was marked used, and `fallback_used=false`. | Lexical retrieval works on this bounded query; semantic retrieval and complete-index quality remain NOT VERIFIED. No retry of the unknown reranker request. |
| `local_ai_rag(action="list")` | Pages at offsets 0, 10, 20, 30, 40, 50 and 60 with `limit=10`, `max_response_tokens=3000` each returned 10 items, `truncated=false`, and the same total 70; 70 unique IDs, 0 duplicates. A `max_response_tokens=1000` call returned 3 and was truncated. | Full workspace-list pagination is verified for this read-only request. The small-budget truncation is an expected page-size limit; it does not prove pagination for other RAG actions. |
| `local_ai_artifact(action="list")` / `get` | With a 2,400-token budget, list returned 20 artifact metadata entries without truncation. `get` on one listed review artifact returned a partial page (`offset=0`, `next_offset=450`, `total_chars=4962`); a follow-up at offset 450 correctly continued with `next_offset=900`. | Metadata listing and content pagination work for this bounded sample. Full inventory was not established. The sample artifact was a review from another project and explicitly lacked source attachments, so its review content is not product-quality evidence; paging stopped there. |
| Read-only MCP probes (UI audit thread) | `local_ai_repo(action="search", mode="fast")` returned terminal 400 because `mode` is invalid for this action; `local_ai_artifact(action="source")` returned bounded slices of `src/local_ai_hub/mcp_task_context.py`; `local_ai_coord(plan_list)` and `memory_find` succeeded; `leases` succeeded with no lease detail. | Search is NOT VERIFIED by the rejected call; source retrieval was partial; coordination and memory results prove only endpoint response, not completeness or task-bound quality. No retry was made. |
| `local_ai_coord(action="client_status")` | Success; `generic_mcp`, instructions integrated, support level advisory | Client capability metadata responds; it reports no goal system or hooks. |
| `local_ai_task(action="second_opinion")` | Runtime rejected action with terminal 400; valid-action list omitted `second_opinion` despite schema enum | Action unavailable in this runtime. |
| `local_ai_task(action="review")` | Canonical one-issue request returned `success=true`, `advisory_only=true`, with no review text in response | Request path responded, but content/quality remains unverified. Larger request was not sent after input-budget rejection. |
| Current `local_ai_task(action="reason")` | Runtime terminal 400; live allowed-action list omitted `reason` | Historical success does not prove current availability. |
| `local_ai_task(action="assist")` | Initial task-shaped input rejected; corrected required fields accepted with `success=true`, `advisory_only=true`, but no text returned | Assist admission responds; generated result is not visible, so behavior/quality NOT VERIFIED. |
| `cargo test --manifest-path desktop/Cargo.toml token_efficiency -- --nocapture` | 4 passed, 1,325 filtered out; exit 0 (before final Overview table layout) | Summary/telemetry panel recalculates strict input/output subtotal and heuristic realistic cost from the selected profile, preserves signed channels and unknown cache/accounting, and has Czech label coverage. See repo-wide audit for later Overview-specific validation and screenshot limits. |
| `cargo test --manifest-path desktop/Cargo.toml overview_prices_recorded_and_modeled_tokens_using_the_same_selected_profile -- --nocapture` | 1 passed, 1,328 filtered out; exit 0 | Home Overview Usage table shows conservative and modeled signed total/input/output/cache cells, keeps conservative cache unknown, and uses the selected profile for the cost estimate. `overview_keeps_token_scenario_when_scenario_cost_is_unavailable` passed 1/1 in English and Czech, including missing-as-unknown. Native harness passed 1/1 with synthetic Overview→Usage data; 837 px wide capture shows the complete table, assumption block and heuristic caveat at 1,200 px height. Normal-height scroll behavior remains unverified. |

## Observed limits and failures

### Current MCP action-family coverage

| Tool family | Evidence in this audit | Status |
| --- | --- | --- |
| `local_ai_status` | Live status calls returned Hub 8.2.1 online; model/VRAM fields varied between snapshots | Status only; inference/device use NOT VERIFIED |
| `local_ai_repo` | Profile, map/file lookup, Git status, incomplete test matrix | Partial; profile is descriptive and matrix explicitly incomplete |
| `local_ai_artifact` | Live list/get/slice/source; `source` returned a hash-fenced bounded file range over two offsets. | Text paging and source range work. Live list exposed `size_bytes=0` for text artifact; source fix and isolated tests pass, installed Hub remains unchanged. Two host-symlink tests skipped. |
| `local_ai_coord` | Task/checkpoint, filtered task list, plan-list, live lease/GPU status, empty-topic pubsub poll; mock lease/blackboard routes | Partial; exact read paths and local contracts work; board data, existing-message delivery, repair, deletion, budget, mutation and full lifecycle remain unverified |
| `local_ai_rag` | Earlier list snapshot: 70 items, seven complete 10-item pages. Current snapshot: 44 items; at a 768-token budget, limit 2 pages were complete while limit 10 truncated. Search ended in unconfirmed reranker timeout. | Specific list pages verified; inventory changed between snapshots; RAG search NOT VERIFIED |
| `local_ai_task` | Small reason/review and read-only 7-day `evaluation_report`; larger output truncated; task-bound context failed | Reporting route works; current gate holds for insufficient matched evidence; other specialized actions not exhaustively exercised |
| `local_ai_work` | Mocked submit/status/wait/get forwarding in isolated RAG/work contract tests | Forwarding contract verified; live bounded submit/get/status lifecycle NOT RUN and requires closed scope/job ID |
| Live MCP schema inventory | Current enum exposes artifact `get/slice/list/source`; RAG `search/index/list/docset_index/docset_search/ingest_document/ingest_diagram`; and additional task/coord actions including candidate, evaluation, browser/automation, memory, plan and lease operations. | Enum presence only. The remaining actions were not run end-to-end; do not treat them as verified. |

This table tracks only observed MCP families. It does not claim exhaustive
coverage of every action enum or user workflow.

- The MCP/fast cohort skipped two explicitly opt-in live tests and one
  symlink-dependent test. Both live status checks were then run separately and
  passed.
- The HTTP/fast cohort skipped six checks: three symlink cases, live MCP HTTP,
  an isolated CPU model test, and POSIX `TIME_WAIT` rebinding. Live MCP HTTP
  status passed separately; the other five conditions remain untested here.
  Host symlink acceptance remains untested.
- A separate targeted test confirmed `test_browser_command_preserves_signal_exit_status`
  is skipped on this Windows host because it requires POSIX signal semantics.
  A temporary file-symlink probe also could not run: Windows returned
  `WinError 1314` because the current account lacks symlink privilege. The
  passing inventory test's name overstates its body; no symlink is created.
- A larger `local_ai_task` review request returned `422 model_output_truncated`.
  A later minimal review passed at 512 output tokens. This establishes an
  output-size limit; it does not by itself establish a source defect.
- An earlier reason request returned `500 execution_budget_exhausted` with
  `outcome_unknown`. That request was not repeated. A later separate bounded
  reason request succeeded. Another request was rejected before send because
  its explicit input-token budget was too small.
- A task-bound reason request returned `task context is incomplete`. The
  current task remains `planned`; task-bound semantic execution is not yet
  verified. The focused task-context/output-budget cohort later passed 15/15
  in 4.29s on candidate SHA `1c421b98864a9d9a9ef621b31ded5ae96a019e537095c4e41b1b7f35c473198a`; scoped `git diff --check` reported only an existing LF/CRLF warning.
- Live `context_compile` did not establish task-bound context delivery. The
  broad-root request failed closed because the repository diff was incomplete
  and project knowledge changed during retrieval. A narrowed request with seven
  explicit paths also failed closed because its declared scope disagreed with
  the observed incomplete 5,446-path change set and required boundary approval;
  estimated context was 1,117 tokens and no inline artifact was available.
  These outcomes point to dirty-scope/freshness guards, not an output-token
  budget failure. No broader scope bypass or retry was attempted.
- A live RAG search did not return results. First call was rejected because
  `limit` is not valid for `search`; the corrected call timed out with an
  unconfirmed reranker completion and cleanup. It was not repeated. RAG search
  remains NOT VERIFIED.
- A later independent RAG query, using the documented `top_k` argument, did
  return five FTS5 lexical results in 3.8 seconds. The response was degraded:
  `fully_indexed=false`, embedding reported `gpu_reserved`, and semantic
  fallback was marked used while `fallback_used=false`. This proves bounded
  lexical retrieval only; it does not prove semantic ranking or complete-index
  recall. The earlier timed-out reranker request was not repeated.
- `local_ai_task` runtime rejected `second_opinion` although the exposed schema
  enum includes it. `review` rejected noncanonical `question` and `context`
  fields; a smaller canonical request was accepted but returned no review text.
  Current runtime also rejects `reason`, despite an earlier successful reason
  call. `assist` accepted a corrected request but returned no text. Review and
  assist quality remain NOT VERIFIED; live action availability differs from
  the static tool enum.
- RAG workspace listing pagination was subsequently verified for offsets
  0, 10, 20, 30, 40, 50 and 60 using `limit=10` and
  `max_response_tokens=3000`: every page returned 10 items with
  `truncated=false`, the same total of 70, 70 unique IDs and no duplicates.
  A 1,000-token response budget returned only three items and was truncated,
  demonstrating an envelope limit rather than a pagination gap. This does not
  cover other RAG list scopes, artifact payload retrieval, or search quality.
- A bounded artifact list with a 2,400-token budget returned 20 metadata
  entries without truncation. `get` on one listed artifact returned a partial
  content page at offset 0 with `next_offset=450` and `total_chars=4962`; a
  request at offset 450 continued the same artifact through `next_offset=900`.
  The artifact was a delegated review for another project and explicitly
  stated that no source attachments were supplied. This verifies the content
  paging mechanics only, not review quality or a complete artifact inventory;
  no further content pages were requested.
- No production-code defect was reproduced in async replay checks. Added
  `tests/test_async_job_corrupt_result_regression.py` to preserve direct
  coverage of invalid stored result JSON.
- The pytest cohort emitted one `StarletteDeprecationWarning` about using
  `httpx` with `starlette.testclient`.
- Four earlier `execution` candidate-wrapper attempts each had the focused suite
  exit 0 (152.937–163.896s), but the wrapper rejected candidate-bound acceptance
  every time because the shared candidate changed during execution. Changed paths
  across those attempts included `desktop/src/views/i18n/requests.rs`,
  `desktop/src/views/requests.rs`, `desktop/src/views/requests_search_tests.rs`,
  `docs/PRACTICAL_FUNCTION_VERIFICATION.md`,
  `src/local_ai_hub/deterministic_analysis.py`,
  `src/local_ai_hub/repo_tools_search_backend.py`,
  `tests/unit/test_deterministic_dead_code_references.py`, and
  `tests/unit/test_exact_search_excluded_accelerator.py`. None is a pass for one
  immutable candidate. A later run passed with candidate SHA
  `1c421b98864a9d9a9ef621b31ded5ae96a019e537095c4e41b1b7f35c473198a` unchanged
  before/after and zero changed paths (recorded above).
- The earlier full-suite nine-failure list and its focused rerun disagreed:
  only three failures reproduced. A later full run then ended with 13 failures
  while other test activity was concurrent. Its terminal summary is known,
  but the complete per-test failure output is not available here, so that
  failure set remains unreconciled. The shared dirty checkout also means the
  runs are not clean candidate evidence. Exact earlier rerun failures:
  `test_projection_generation_reprobes_when_tip_commit_object_disappears`
  accesses missing `repo_agent_state._GENERATION_CACHE`; the offline desktop
  readiness test observes a `/health` call; the enabled timeline test receives
  400 instead of 200. The timeline test double lacks the newly passed `search`
  keyword, so its failure may be stale test code rather than a live route defect.
  The projection test likewise fails before exercising generation behavior.
  The desktop behavior was confirmed as a product defect: `HubControl._reachable()`
  ignored thread-local retryability, so `None` and `False` triggered a
  follow-up request. The fix gates `/health` fallback on `retryable is True`;
  regression tests for `None` and `False` now pass in the 459-test desktop
  cohort above. The separate render test also covers the
  four-result model-card metadata layout.
- Telemetry history says search and filters apply “to this page”, matching its
  page-local behavior. Requests history searches retained records on the
  server before paging. A new Requests hint now distinguishes those scopes and
  has CZ/EN AccessKit coverage at 535px and 1200px. The Telemetry history text
  remains accurate. The async-jobs error state's global Refresh action has a
  render/action regression proving it requests a fresh inventory; packaged UI
  behavior remains unverified.
- Czech `Pending row truncation unknown` still reads “Zkrácení řádků
  čekajících úloh není známo”; the phrasing is awkward and should be revised
  and checked in the rendered Work queue view.
  The earlier projection and timeline failure cases now pass in focused
  selections (67 passed/1 Windows symlink skip and 15 passed). The original
  full-suite output lacks the complete failure list, so its later 13 failures
  cannot all be mapped to these focused results.
- Repo search and maps can truncate results. Their incomplete responses must
  not be treated as exhaustive inventories.
- Repo Search summary failed source/shape validation on a broad skipped-test
  query; the page also exceeded its response budget. A narrowed page without
  summary returned results but remained incomplete. No complete skipped-test
  inventory was established.
- `local_ai_repo.solve` rejected an unsupported field, then the corrected
  minimal request timed out at the tool layer after 300 seconds without a
  terminal response. No retry or native edit followed; implementation output
  remains unconfirmed.

## Still unverified

- Complete inventory and practical coverage for every Hub action and user
  workflow, including RAG, preprocess, artifacts, coordination, work
  orchestration, diagnostics, provider installation/update, and recovery paths.
- Model routing consistency, actual GPU/NPU placement, quality across semantic
  task types, and async outcome recovery under real failure conditions.
- Release candidate, installed wheel/service provenance, desktop packaged
  binary, and host symlink acceptance. The full suite ran but failed as
  described above.
- Historical cancelled replay and corrupt stored-result leads now have current
  focused evidence. Other async recovery states and the remaining Hub feature
  inventory are still open.

## Next steps

1. Reconcile available live Hub actions with the test matrix and mark every
   feature as passed, failed, blocked, or not run.
2. Diagnose task-bound semantic context and output-budget behavior with focused
   requests and tests; preserve `outcome_unknown` requests without replay.
3. Exercise remaining eligible live workflows through isolated fixtures or
   read-only live probes.
4. Fix reproducible defects, run focused regression checks, then update this
   report with exact evidence and residual limits.

## Update — 2026-12-22 OpenVINO reranker qualification gate

The earlier table entry saying the guard was narrowed to unqualified OpenVINO GPU routes describes an intermediate dirty-tree state and is superseded. The remaining `reranking_route_unqualified` check in `_rerank_owned()` has now been removed. Ordinary OpenVINO GPU candidates run without a qualification receipt; actual GPU admission and execution budgets still apply, and CPU fallback remains controlled by configuration.

Validation after the change: `python -m pytest -q -n 0 tests/test_integrated_acceleration.py` — 27 passed; `python -m pytest -q -n 0 tests/unit/test_rag_direct_cpu_bypass.py` — 11 passed; the bounded admission/qualification/capability cohort — 157 passed. Synthetic tests only; installed OpenVINO/GPU placement and package provenance remain unverified. The broader HTTP/fast suite was not rerun after this focused fix; its earlier run failed on the now-corrected reranker test.

## Update — 2026-12-22 focused retest and current runtime gaps

- Revalidation after the reranker gate removal: `python -m pytest -q -n 0 tests/test_integrated_acceleration.py tests/unit/test_rag_direct_cpu_bypass.py` — 38 passed. `python -m pytest -q -n 0 tests/unit/test_feature_status_evidence.py tests/unit/test_fast_reranker_output_integrity.py tests/unit/test_reranker_configured_route.py tests/unit/test_rag_direct_cpu_bypass.py` — 24 passed (overlapping test file; do not sum these cohorts as unique cases). Documentation checker: 134 maintained Markdown files, 0 errors.
- Desktop release candidate built with `CARGO_BUILD_JOBS=1 cargo build --manifest-path desktop/Cargo.toml --release` (success, 4m15s). It remains separate from the installed executable. Installed desktop PID 34472 and its original binary hash/autostart target remain unchanged; no install or restart was done.
- Fresh read-only preprocessing registry snapshot: 63 roots; 36 complete, 4 error, 3 queued, 6 running and 14 waiting. These are transient scheduler counts (the prior snapshot was 4 queued/5 running); preprocessing has not finished the registry. Two roots still report `code_index_budget_limited`. Three Scan2Cad worktrees are absent and Home remains paused on unknown generation outcome. Code-index DB+WAL+SHM remain near the configured 512 MiB limit; the safe compaction tool refuses to apply while Hub is online. A read-only join found only 12 unreferenced parse blobs (~30,705 bytes), too little to resolve capacity stalls; no pruning was performed.
- Current installed Hub 8.2.1 status reports 13 capabilities operationally available, including reranking, embedding retrieval and bounded assistance, with grey evaluation state; missing green qualification evidence did not disable these advertised actions. Hub and Ollama are online, no model is active, VRAM is nominal and GPU admission is `background_lease`. Installed-model inventory is known, but the current isolation boundary prohibits live inference, benchmark or preload, so installed AI-route E2E and physical device placement remain unverified. `commands.allow_mutating=false`, `prewarm.enabled=false`, and `automation.sandbox_enabled=false` remain unchanged safeguards/resource gates.
- Live desktop accessibility shows Export & restore with Restore available. A native Open dialog is present with no ZIP selected; no import began. Screenshot capture failed, so live Projects-page UI remains unverified.

## Update — 2026-12-22 isolated code-index eviction checks

- `python -m pytest -q -n 0 tests/unit/test_code_index_eviction_recovery.py tests/unit/test_code_index_deferred_coverage.py tests/unit/test_code_index_maintenance_recovery.py tests/unit/test_preprocess_deferred_code_index.py tests/unit/test_code_index_size_budget.py` — 47 passed in 29.77s. This validates the bounded LRU eviction and deferred-resume behavior in isolated SQLite fixtures only; it does not prove that the current live database can fit every registered project or that its online maintenance pass has enough time to reclaim space.

## Update — 2026-12-22 live WAL overshoot

- Latest read-only registry snapshot: 63 roots; 36 complete, 4 error, 6 queued, 3 running and 14 waiting. Three roots now report `code_index_budget_limited`: Scan2Cad `ocp-isolation`, Shpotify `goal-czech`, and Local AI Hub itself.
- Code-index SQLite file is 535,715,840 B; WAL is 539,225,632 B; SHM is 1,081,344 B. Physical total is 1,076,022,816 B against a 536,870,912 B cap. `python tools/compact_code_index.py --dry-run` succeeded; estimated compacted size is 535,715,840 B with zero reusable freelist pages, leaving only 1,155,072 B under the cap before new indexing writes. No checkpoint, eviction, VACUUM, cap change, or restart was performed.

## Update — 2026-12-23 follow-up regression checks

- Tracemalloc localized the broad-suite unclosed SQLite connection warning to
  two test fixtures: `tests/test_preprocessing_live_status.py` and
  `tests/unit/test_deterministic_dead_code_references.py`. Both now close
  connections while retaining transaction context. Their combined targeted
  reproducer with `tests/unit/test_endpoint_stats.py` passed **20/20** under
  `PYTHONTRACEMALLOC=5`, with no unraisable warning.
- The post-fix serial `python -m pytest -n 0 -m 'http and fast'` run ended
  **4,268 passed, 1 failed, 6 skipped, 24,226 deselected**, exit 1, after
  1,929.13 seconds. The SQLite warning did not recur. The one failure was the
  Core-owned telemetry timeline route test; its exact node later passed 1/1,
  and the focused timeline/paging cohort passed **15/15** in 5.35 seconds.
  This focused pass is current dirty-checkout test-server evidence, not
  installed-service evidence. The broad run remains a failure and does not
  establish full feature coverage.
- `cargo test --manifest-path desktop/Cargo.toml
  views::requests::search_tests -- --nocapture` passed **20/20** (1,306
  filtered). It covers Requests filtering/search state, debounce, late-result
  fencing and trace detail actions. It does not prove packaged desktop
  interaction or visual acceptance. A separate model-library card test also
  passed **1/1**; native file chooser launch/filter/cancel was checked live,
  while successful selection and UI import remain untested.
- Current live inference remains unverified. Earlier Hub status had no active
  model and a background GPU lease; malformed task requests were rejected
  before inference. No direct Ollama bypass or Hub restart was performed.
- `python tools/check_docs.py` passed after these updates: 134 maintained
  Markdown files checked, 0 errors.
- Live restore-picker check on the running installed Hub 8.2.1 desktop: opened
  Export & restore, invoked “Choose ZIP to import…”, and observed the native
  Windows Open dialog with filter `ZIP archive (*.zip)`. No file was selected.
  Escape closed the picker; Hub reported “Picker cancelled. Previous path
  kept; no transfer started.” The archive field stayed empty and “Import
  project” stayed disabled. No import or project mutation occurred. This
  proves chooser launch, filter and cancel behavior only; valid-archive
  review/import, malformed archive, conflict and rollback paths remain
  unverified. No service restart or install was performed.
- `python -B -m pytest -n 0 -q tests/test_desktop_archive_roundtrip.py` passed
  **1/1** in 7.63 seconds. The test uses `tmp_path` and
  `desktop_smoke.isolated_hub`, exports a synthetic project, imports its ZIP
  into a second isolated project, checks restored index/file-reference rows,
  lexical search, source-file preservation and transfer progress, then checks
  that an existing export destination is not overwritten and an interrupted
  export leaves no partial destination. A separate DRD-OS Rust compile was
  active, so runtime was under unrelated host load. This is isolated HTTP/Hub
  workflow evidence; installed desktop review/confirm/import UI and rollback
  after a completed restore remain unverified.
- `python -B -m pytest -n 0 -q tests/test_bundle_import_recovery.py` passed
  **22/22** in 114.26 seconds. Isolated cases cover bundle roundtrip and RAG
  provenance, rejection of foreign/ambiguous workspaces and malformed or
  retired data before mutation, interrupted commits and startup journal
  recovery, bounded restore writes, and fail-closed handling of invalid or
  missing recovery payloads. These fixtures use temporary project/state
  directories; they do not prove installed-service recovery or restore UI.
- During native chooser cancellation, the next accessibility snapshot also
  showed a transient “Go to a view” overlay; a second Escape closed it and
  restored Export & restore. Cause is unconfirmed. The native Cancel button
  itself was not activated because UI automation could not address its cached
  element. Treat Escape cancellation as observed, with this UI side effect
  unresolved.
- `python -B -m pytest -n 0 -q tests/test_desktop_archive_receipts.py
  tests/test_desktop_bridge_receipts.py` passed **46/46** in 0.90 seconds.
  Coverage checks preserve exact import/export receipt counts and project
  scope, distinguish verified failures from post-dispatch unknown outcomes,
  reject invalid bundles before dispatch, and remove partial downloads on
  interruption. This validates mocked transport and isolated filesystem
  behavior; it does not exercise the installed desktop bridge or real
  network/process interruption.
- `python -B -m pytest -n 0 -q tests/test_update_install.py` passed **71/71**
  in 12.26 seconds. This exercises update preflight, exact-source checks,
  state/config migration, candidate activation, rollback ordering, service
  readiness/ownership proofs, and update lock behavior in temporary or mocked
  installations. No installed Hub or service was updated or restarted. This
  is transaction-level evidence, not proof of release provenance, live
  installer orchestration, or the user's installed update path.
- `python -B -m pytest -n 0 -q tests/test_auto_update.py
  tests/test_managed_updates.py` passed **40/40** in 2.74 seconds. Mocked and
  temporary checkout cases cover exact-release evidence, stale candidate
  rejection, checkout ownership, installer completion after observation
  timeout without replay, managed-update boundary checks, and client/server
  origin confirmation. No release was downloaded or installed; actual updater
  service interaction remains unverified.
- `python -B -m pytest -n 0 -q tests/test_release_check_live_smoke.py` passed
  **24/24** in 0.56 seconds. HubClient doubles cover exact routed responses,
  async terminal/artifact proof, model inventory mismatches, timeout/resource
  classifications, and transcription failures. Despite the module name, no
  live model request or physical hardware placement occurred.
- `python -B -m pytest -n 0 -q tests/test_install_bootstrap.py
  tests/test_t19_verified_install_flow.py` completed **20 passed, 18 skipped**
  in 7.82 seconds. PowerShell bootstrap argument forwarding and exact-source
  revision preflight passed. POSIX shell bootstrap cases were skipped on
  Windows by their platform guard; Linux shell entrypoint runtime remains
  unverified. These tests use shims/temp sources and did not install or alter
  the running Hub.
- `python -B -m pytest -n 0 -q tests/test_desktop_updates.py` passed **18/18**
  in 1.15 seconds. Mocked cases cover fresh-candidate pinning, source checkout
  rejection, previous-process completion and unknown outcomes, managed launcher
  identity, and browser-origin update denial. No desktop update was applied.
- `python -B -m pytest -n 0 -q tests/test_model_release_lifecycle.py` passed
  **9/9** in 1.00 second. Synthetic lifecycle cases cover idempotent close,
  waiting for in-flight inference, cache release coordination, release timeout
  retaining model references, and a prediction/release race. No real model was
  loaded and no GPU cache or device was touched.
- `python -B -m pytest -n 0 -q tests/test_rag_work_operation_acceptance.py
  tests/test_preprocessing_mode_e2e.py` completed **17 passed, 1 skipped** in
  12.22 seconds. MCP backend doubles verified RAG index/search/list/docset and
  document/diagram ingest forwarding plus bounded work submit/status/wait/get/
  cancel/continue contracts. The isolated HTTP test exercised preprocessing
  mode and registered temporary projects; the explicit CPU-model E2E case was
  skipped by its opt-in guard. No real model or arbitrary project quality was
  exercised.
- `python -B -m pytest -n 0 -q tests/test_http_rag_workspaces_paging.py
  tests/test_artifact_json_pagination_contract.py
  tests/test_artifact_exact_paging_budget.py` passed **41/41** in 6.41 seconds.
  HTTP workspace pages retained stable IDs/totals and bounded empty/last pages;
  artifact JSON sections honored exact offsets, and oversized or unsafe wire
  projections returned bounded errors/prefixes instead of corrupted pages.
  This is handler/fixture evidence, not exhaustive artifact inventory or
  external-client runtime proof.
- `python -B -m pytest -n 0 -q tests/test_http_readonly_recovery.py` passed
  **18/18** in 45.40 seconds on `public_http_hub` isolated runtime. It covers
  status under unavailable journal, read-only context/RAG/knowledge/artifact/
  evidence/repository routes without journal claims, while mutations retain
  journal requirements. This verifies isolated HTTP behavior under injected
  journal failure, not a live installed journal outage.
- Artifact follow-up command
  `python -B -m pytest -n 0 -q tests/test_artifact_review_bundle_list.py
  tests/test_artifact_projection_contract.py tests/test_artifact_id_hint.py
  tests/test_artifact_ttl_listing.py tests/unit/test_artifact_multi_slice.py
  tests/unit/test_artifact_direct_file_slice.py` completed **41 passed, 1
  skipped** in 7.30 seconds. Listing/cursor/TTL, bounded projections, copy
  hints, multi-slice offsets and workspace path containment passed. The
  symlink-escape case skipped because Windows symlink creation lacked privilege;
  symlink-specific runtime rejection remains unverified on this host.
- One current live read-only `local_ai_artifact(action="list")` call returned
  `success=true` and 20 metadata rows. Response exposed no total or continuation
  cursor, so this call proves bounded metadata listing only, not a complete
  inventory. No unrelated review artifact payload was opened.
- Evidence command `python -B -m pytest -n 0 -q tests/test_evidence_contract.py
  tests/test_evidence_contract_root_snapshot.py tests/unit/test_evidence_merge.py
  tests/unit/test_evidence_edge_cases.py tests/unit/test_evidence_batch.py`
  completed **43 passed, 1 skipped** in 2.84 seconds. Provenance/root scope,
  atomic batch persistence, stale evidence, merge lineage, corruption
  redaction, and path containment passed. Symlink retarget test skipped because
  this Windows host could not create the required file symlink.
- `python -B -m pytest -n 0 -q tests/test_diagnostics_real_http_export.py
  tests/test_audit_output_artifact_roundtrip.py
  tests/test_release_snapshot_diagnostics.py` passed **7/7** in 2.34 seconds.
  Isolated HTTP export produced an encrypted, redacted installation archive
  without another project's private source; audit output survived compaction
  and paged reads, while incomplete capture did not publish a complete pointer.
  Release snapshot checks covered strict named status and blocking stages.
  No installed diagnostics export was performed.
- `python -B -m pytest -n 0 -q tests/test_async_coordination_reliability.py
  tests/test_async_job_corrupt_result_regression.py
  tests/unit/test_async_job_replay_policy.py` passed **20/20** in 5.09 seconds.
  Isolated cases cover unknown-outcome no-replay, stale completion cleanup,
  stuck-job reclamation, corrupt stored results, and lease ownership. This
  validates local recovery policy under injected failures, not real provider
  or network interruption.
- `python -B -m pytest -n 0 -q tests/test_preprocess_single_pass_ingest.py
  tests/test_preprocess_full_code_index.py
  tests/test_preprocess_root_content_freshness.py
  tests/test_preprocess_project_availability_projection.py` passed **25/25**
  in 9.13 seconds. Temporary projects covered one-pass reads/AST deferral,
  cache invalidation, bounded full Code Index steps, late-symbol coverage,
  per-file budget fairness, same-stat source freshness and missing checkout
  projection. No live registered-root inventory or model enrichment was run.
- `python -B -m pytest -n 0 -q tests/test_mcp_coord_operation_acceptance.py`
  passed **142/142** in 14.67 seconds. Backend-double cases cover plan/task
  retrieval and mutations, checkpoint schema/CAS, memory and negative
  knowledge, leases, blackboard, pubsub, swarms, receipts, budgets, and
  retired/schema-gap action rejection. This proves MCP forwarding and response
  contracts, not actual shared live task state or cross-process coordination.
- `python -B -m pytest -n 0 -q tests/test_work_orchestrator.py` passed
  **149/149** in 146.17 seconds. Isolated cases cover work-order inventory and
  submit, permission/validation boundaries, model-output uncertainty, edit and
  validation retries, deadline/cancellation propagation, rollback, scoped
  review receipts, worker lifecycle, HTTP dispatch and stale receipt rejection.
  Model/backend outputs are simulated; no live bounded-work submission or
  arbitrary-repository result quality was tested.
- A fresh read-only `local_ai_status(detail="brief")` call returned Hub 8.2.1
  online, Ollama online, `active_model=null`, hardware profile `high`, nominal
  VRAM pressure, and `gpu_admission_state=background_lease`. VRAM telemetry was
  stale with a sample pending. Thirteen capabilities were advertised available
  with grey qualification state. This is readiness metadata only; no inference
  or physical device placement was attempted.
- `python -B -m pytest -n 0 -q tests/test_mcp_task_memory_adoption_wire.py`
  first exposed 11 child-start failures; preserved child stderr identified an
  unclosed `try` in the dirty `mcp_accounting.py` change, not an MCP transport
  defect. After removing the redundant wrapper, the same serial module passed
  **42/42 in 145.52 seconds**. The tests use temporary repositories, local
  fake HTTP, and real stdio child processes; they do not prove installed-Hub
  behavior or shared live task state.
- `cargo test --manifest-path desktop/Cargo.toml installed_model_facts_remain_visible_with_four_or_more_results`
  passed **1/1 in 0.17 seconds**. Four synthetic installed model rows preserve
  names, 8.00 GiB on-disk size, 8192-token context and Ollama runtime/backend
  labels in English/Czech at 390px and 1200px. The test does not query Ollama;
  live inventory, packaged desktop behavior and actual model metadata remain
  unverified by this case.
- Four focused isolated task-context tests passed **4/4 in 5.74 seconds**:
  canonical Git-backed confirmed-memory publication/read without a local
  projection, task/branch filtering, root/task/session scope enforcement, and
  stale-memory exclusion after a repository revision change. No installed Hub
  `context_compile` request or model reasoning was run; live task-bound
  semantic execution remains unverified.
- Broad serial HTTP-fast evidence: **4,270 passed, 1 failed, 6 skipped,
  24,243 deselected, 6 subtests passed** in 31:46, exit 1; one
  `StarletteDeprecationWarning`. Sole failure:
  `test_telemetry_report_caps_high_cardinality_groups` (`latest-use` missing
  from `by_model`). Exact node passed once before and once after adding an
  explicit durable-flush assertion; it did not reproduce the broad-only failure.
  Cause remains unconfirmed, no telemetry source change was made, and no broad
  rerun followed. The test now exposes flush timing/status instead of silently
  querying potentially undrained telemetry.
- A later live readiness snapshot reported Hub 8.2.1 and Ollama online,
  `active_model=null`, hardware profile `high`, GPU admission available, and
  nominal VRAM pressure. Telemetry was available and fresh (`stale=false`,
  `sampling=false`); 13 capabilities were advertised available but had grey
  qualification. This does not prove inference, model quality, or physical
  device placement.
- The latest `local_ai_status(detail="brief")` response (`req_87ce3014e3e3`)
  was explicitly stale and degraded (`status_age_ms=31726`, `terminal=false`,
  `retryable=true`) despite reporting `active_model=mimo-v2.6:9b-q4_K_M`, GPU
  admission available, nominal VRAM, and fresh VRAM telemetry. Treat the
  active-model field as unconfirmed; the identical status request was not
  repeated.
- `python -B -m pytest -n 0 -q tests/unit/test_rag_embedding_outcomes.py
  tests/test_rag_search_deadlines.py` passed **61/61 in 4.52 seconds**.
  Isolated fixtures cover ambiguous embedding outcomes, refusal to publish or
  repeat unconfirmed work, FTS/semantic deadlines, cancellation, and lexical
  fallback outcome preservation. Live RAG data, model retrieval quality,
  cross-process cancellation, and device placement remain unverified.
- `python -B -m pytest -n 0 -q tests/test_rag_quality_contract.py` passed
  **32 tests, 1 skipped in 9.11 seconds**. Temporary stores cover embedding
  failure fallback, deterministic ties, bounded metadata, reranker fallback,
  and relevance fixtures. The skipped case requires `RAG_BENCHMARK=1`, so live
  retrieval latency and memory use were not measured; no live corpus was read.
- `python -B -m pytest -n 0 -q tests/test_t11_rag_ingestion_contract.py -k
  "mcp_rag_ingest or diagram_ingest or document_ingest"` passed **26 tests**;
  28 were deselected, 14.22 seconds. Temporary fixtures cover explicit MCP
  ingest inputs, document/diagram size bounds, path identity, and publish
  failures. No live RAG index or user file was read or modified.
- Live artifact pagination found a metadata mismatch: `local_ai_artifact.list`
  reported `size_bytes=0` for a non-empty text review artifact; `get` reported
  4,962 characters and returned bounded pages, and `slice` returned the
  requested offsets. Fixed `ArtifactStore.list()` to fall back to SQLite
  UTF-8 byte length when stored size is null/zero, preserving nonzero binary
  sizes. `tests/test_artifact_ttl_listing.py` passed **1/1**; the serial TTL,
  review-bundle list, and binary-artifact cohort passed **50/50 in 9.74s**.
  The live installed Hub was not restarted, so post-fix live metadata remains
  unverified.
- Read-only `local_ai_coord(action="leases")` returned two active path leases
  for `src/local_ai_hub/project_identity.py` and `tests/test_project_identity.py`
  (`req_0cf4649f05f9`). These paths remain untouched. Read-only
  `gpu_reservation_status` returned `reservation_present=false`, `state=free`,
  and no blocking capacity leases (`req_de2c3c59ad9d`). This does not prove a
  model is active or authorize inference; no reservation was changed.
- Read-only `local_ai_task(action="evaluation_report", evaluation_days=7)`
  returned a complete, non-truncated report (`req_a7880d81aab4`). Window held
  100,006 events and 408 inference events, but both evaluation cohorts had
  zero records/tests and zero quality evaluations, with `matched_tasks=0` and
  gate verdict `hold` (`insufficient_evidence`). This verifies aggregate
  reporting only; recorded inference events do not prove successful inference,
  quality, or device placement.
- Live `local_ai_coord(action="task_list", query="Local AI Hub", status="active",
  limit=1, response_profile="compact")` returned one `active` task with
  explicit paging metadata (`req_82f233f1cb1b`). Minimal profile omitted task
  rows, so compact profile was needed for evidence. A prior `status="in_progress"`
  query did not match the project's status vocabulary; that result was caller
  misuse, not an established filter defect. `python -B -m pytest -n 0 -q
  tests/test_mcp_coord_operation_acceptance.py -k task_list` passed **2/2**
  (140 deselected, 4.06s), covering status/owner/query and pagination forwarding.
- `python -B -m pytest -n 0 -q tests/test_desktop_evaluation_report.py
  tests/test_operational_mode_http.py -k "evaluation or safe_agent_api_reads"`
  passed **16/16 in 1.27 seconds** (34 deselected). Fixtures verify report
  window capping, incomplete/unavailable states, and evaluation HTTP dispatch
  through the maintenance/gaming operational-mode gate. They do not populate
  matched evaluation cohorts or prove live inference quality.
- Read-only source trace found `preprocess_status.py:899` emits `last_error`
  alongside `last_error_short`. Desktop `records.rs:936` uses raw `last_error`
  to classify error when status is absent; `records.rs:971` uses it as final
  visible detail fallback after `last_error_short` and `active_detail`. This
  is a real consumer dependency on field presence and potentially raw text;
  sanitization/removal needs a coordinated UI contract. No source was changed
  here, so path-bearing error rendering remains unverified.
- `cargo test --manifest-path desktop/Cargo.toml
  records::tests::project_state_preserves_preprocessing_status_priority -- --exact`
  passed **1/1**. Existing desktop fixture confirms a recovered project does
  not display retained historical errors. It does not test path-bearing text
  in an active error detail, so it does not close the privacy gap above.
- Live `local_ai_repo(action="profile", root="C:\\Users\\Adam\\.local-ai-hub")`
  returned language, manifest, available-tool, CI, and suggested-command
  inventory (`req_52f82ab2f542`). This verifies the profile route only;
  suggested pytest, Ruff, mypy, Cargo, and dotnet commands were not run and do
  not count as validation evidence.
- Live `local_ai_artifact(action="source")` returned the requested document
  range 1–6 over two pages, preserving one `file_sha256` and finishing with
  `next_offset=null`. `complete=false` reflected a
  bounded range rather than the whole 570-line file. The serial source-slice
  cohort passed **23 tests, 2 skipped in 4.58s**; both skips require host
  symlink creation, denied on Windows with `WinError 1314`. Root/path and hash
  paging are covered; symlink escape behavior remains unverified on this host.
- Current live `local_ai_rag(action="list")` reported **44 workspaces**.
  `limit=10` with a 768-token response budget returned only 2 entries and
  `truncated=true`; reducing page size to 2 returned complete pages at offsets
  0 and 2, each with two unique entries and the same total. This verifies
  small-budget pagination for these pages, not complete enumeration of all 44
  workspaces or any workspace contents.
- `python -B -m pytest -n 0 -q tests/test_t11_rag_ingestion_contract.py -k
  "docset_rejects_empty_names or mcp_rag_ingest_requires_explicit_input"`
  passed **3/3** (51 deselected, 3.48s). Fixtures verify empty docset names
  and missing explicit ingest input are rejected before indexing/search
  backend calls. They do not prove successful live docset indexing/search.
- `python -B -m pytest -n 0 -q tests/test_rag_work_operation_acceptance.py`
  passed **16/16 in 3.90 seconds**. Mock backend cases cover successful and
  rejected RAG index/search/docset/ingest routing and bounded-work
  submit/status/wait/get forwarding, including closed scope and timeout fields.
  No live work job was submitted or consumed; actual local worker output,
  repository mutation, review, rollback, and job lifecycle remain unverified.
- `python -B -m pytest -n 0 -q tests/test_work_orchestrator.py -k
  "missing_scoped_review or validation_failure_uses_bounded_repair or
  cancel_after_receipt_collection or continuation_rejects_unknown_outcome"`
  passed **4/4** (145 deselected, 15.01s). Fixtures verify patch retention when
  scoped review is absent, bounded repair after validation failure, receipt
  preservation plus rollback on cancellation, and no mutation after an
  unknown continuation outcome. These are isolated state-machine checks; no
  real bounded-work job or provider was run.
- Bounded-work schema checks passed **3/3** in
  `tests/test_operation_contracts.py` (123 deselected); `tests/test_feature_surface_parity.py`
  passed **9/9 in 6.15 seconds**. These verify canonical input names,
  action-specific required fields, response-budget bounds, and tool/action
  exposure parity across feature gates. No live submit was attempted and no
  worker lifecycle evidence was added.
- `python -B -m pytest -n 0 -q tests/test_mcp_coord_operation_acceptance.py -k
  "local_ai_coord_task_get or local_ai_coord_task_checkpoint or
  task_checkpoint_rejects or local_ai_coord_task_transition or
  local_ai_coord_task_complete or local_ai_coord_task_rollback"` passed
  **13/13** (129 deselected, 10.85s). Mock/temporary backends verify task get,
  canonical checkpoint payload, transitions, completion, rollback, and invalid
  input rejection. This proves MCP forwarding and local state contracts, not
  current shared Agent OS task state or cross-process recovery.
- `python -B -m pytest -n 0 -q tests/test_mcp_coord_operation_acceptance.py -k
  "memory_find or memory_get or negative_knowledge_find or
  negative_knowledge_preview"` passed **9/9** (133 deselected, 5.05s).
  Mocked routes verify scoped memory lookup/read and negative-knowledge query
  and preview serialization. No live durable memory or incident record was
  mutated; shared-state visibility and cross-process persistence remain open.
- A live `pubsub_poll` probe used unsupported `cursor`; the Hub returned
  terminal 400 with allowed fields `after_seq`/`after_ts`. No poll occurred and
  no message was read. Corrected read-only call on a unique empty topic with
  `after_seq=0`, `limit=1` succeeded (`req_7e07a5f396de`): `count=0`, cursor 0,
  `durable=true`, `has_gap=false`, `has_more=false`. Source and fixture
  inspection confirmed canonical forwarding;
  `python -B -m pytest -n 0 -q
  tests/test_mcp_coord_operation_acceptance.py -k pubsub_poll` passed **1/1**
  (141 deselected, 3.52s). Existing-message delivery and cross-process replay
  remain unverified.
- `python -B -m pytest -n 0 -q tests/unit/test_pubsub_bounded_lifecycle.py
  tests/unit/test_coord_board_pubsub_canonical_inputs.py` passed **49/49 in
  6.04 seconds**. In-memory/local fixtures cover canonical sequence/timestamp
  filters, bounded pages, durable replay, stale cursor gaps and falsey-message
  preservation. They do not prove cross-process live delivery or consumer
  acknowledgement behavior.
- Lease lifecycle fixtures passed **9/9** in the MCP coordinator selection
  (138 deselected, 4.55s) and **5/5 in 3.34s** in
  `tests/unit/test_lease_check_path.py` plus
  `tests/unit/test_lease_drive_relative_root.py`. They cover claim/list/renew/
  release forwarding, root filtering, TTL expiry, writer conflict projection,
  and drive-relative root rejection. These use mock/temporary stores; no live
  lease was claimed, renewed, or released.
- `python -B -m pytest -n 0 -q tests/test_mcp_coord_operation_acceptance.py -k
  "blackboard_get or retired_global_blackboard_list"` passed **2/2**
  (140 deselected, 4.29s). Fixtures verify root-bound board/section forwarding
  and rejection of the retired global list. No live board was queried because
  no current board identity was established; historical IDs were not reused.

## Update — 2026-12-22 post-window read-only probes

- After the operator released the measurement window, one live readiness call
  reported Hub 8.2.1 and Ollama online, no active model, `degraded=false`,
  `gpu_admission_state=external_reservation`, and `vram_pressure=unknown`.
  The response was truncated. This snapshot does not establish that the
  external reservation is idle or that GPU capacity is available. No inference,
  benchmark, restart, or installation was attempted.
- `local_ai_repo(action="map")` succeeded (`req_ee7ab8f823cf`) but was
  truncated: 3,773 indexed files, with 3,084 `.py`, 397 `.md`, and 119 `.rs`.
  Its symbol sample came from `.local-ai-hub-superpowers/skills/...`; this
  prevents treating the sample or map response as an exhaustive source map.
  Scoped `memory_find` succeeded (`req_b6c711fe9783`) with no records.
- `local_ai_rag(action="list", limit=3, offset=0)` first rejected `root` with
  terminal 400 because `root` is not accepted for `list`; corrected call without
  `root` succeeded (`req_cbaca214b1ac`), returning page 0 of 44 workspaces.
  This verifies one bounded metadata page, not RAG indexing, retrieval quality,
  or all workspace pages.
- `local_ai_artifact(action="list")` succeeded (`req_ade4851b1032`) and
  returned three entries with sizes 6,176, 4,962, and 5,254 bytes. The response
  was marked truncated under the 800-token cap. This demonstrates nonzero live
  sizes for three current text-review samples, but does not tie the 4,962-byte
  row to the historically affected artifact ID or establish a complete list.
- `local_ai_coord(action="leases")` succeeded (`req_f48b1bbd78b8`) without
  returning lease details. `task_list` likewise succeeded
  (`req_992b30c268eb`) without visible task rows. These prove endpoint response
  only; inventory completeness and underlying shared state remain unverified.
  `client_status` returned generic MCP client metadata, including advisory
  support level and integrated `AGENTS.md` instructions; it did not prove
  hooks, token accounting, or goal-system support (reported absent).
- Corrected read-only Repo Search used `search_mode="lexical"`. Offset 0
  succeeded (`req_8330b8b3e882`) with one result and `has_more=true`; offset 1
  succeeded (`req_071acf221b54`) with one result and `has_more=false`. Both
  responses were marked truncated under the 900-token cap. This proves a
  two-page route roundtrip, not complete result text or relevance quality.
- `local_ai_artifact(action="source")` returned lines 1–3 of this report with
  `complete=true`, `truncated=false`, and file SHA-256
  `6af375b704dcaee34f16f0f9fed41012f4c74e5dc37ebdfdf89a45de40716799` at the
  time of retrieval. The report had 652 lines; its header still explicitly
  marks the overall audit partial.
- These probes were read-only. No source or runtime code changed. User-reported
  `/live` scheduler degradation/timeout remains unresolved; its state is
  unknown, not zero. GPU/VRAM placement, inference quality, remaining action
  families, installed package parity, mutation flows, and full practical
  coverage remain open.
- `local_ai_coord(action="plan_list")` page 0 (`req_0cd755e13f04`) and page 1
  (`req_1d57adb071ea`) both succeeded. The first advertised `next_offset=1`;
  the second advertised `next_offset=2` and `has_more=true`. This verifies a
  live continuation roundtrip only; `partial=true` remained, so plan inventory
  completeness is not established.
- `local_ai_coord(action="plan_validate")` succeeded
  (`req_19c2ff2527c9`) for the plan returned by page 0: `valid=true`, with
  `file_revision=a4fb1f7e9bbb70931ae8e34110e41f4fa4b52374c29f3c074ab6df5cd0b1ceaf`.
  This proves one current plan's schema/state validation, not validity of the
  remaining plans or completion of their tasks.
- `local_ai_coord(action="plan_get")` returned terminal
  `truncated=true`/`Plan response incomplete.` at a 600-token response cap.
  The hinted bounded `local_ai_artifact(action="source")` read
  returned stable file SHA `a4fb1f7e9bbb70931ae8e34110e41f4fa4b52374c29f3c074ab6df5cd0b1ceaf`;
  slices at offsets 0, 237, and 474 retained that identity; offset 237 returned
  next offset 474. The last response covered lines 11–16 of a 54-line file and
  had no further offset. This verifies bounded hash-fenced slices only; full
  plan source retrieval remains incomplete.
- `local_ai_task(action="evaluation_report", evaluation_days=7)` succeeded
  (`req_4f0a1af6f6ef`) with a complete, non-truncated report over a 100,000-event
  window containing 386 inference events. The evaluation gate was `hold` with
  `insufficient_matched_tasks`: 0 matched tasks and 0 quality/tests evaluated
  in both cohorts. Reporting works; this supplies no measured task quality and
  no inference was run by this probe.
- `local_ai_coord(action="swarm_list")` succeeded
  (`req_512241d50a1b`) with `complete=true`, `total=0`, and no continuation.
  This verifies the empty-list path only; no swarm was created, and no active
  swarm lifecycle was exercised.
- `local_ai_coord(action="pubsub_poll")` on a unique empty topic succeeded
  (`req_861436314260`): `durable=true`, `replay_available=true`, `count=0`,
  `has_gap=false`, and cursor stayed 0. No message was published or consumed.
  Existing-message replay and consumer acknowledgement remain unverified.
- Scoped `negative_knowledge_find` for `RAG reranker deadline timeout`
  succeeded (`req_13fef4b1559b`) with empty incident and negative-knowledge
  arrays. No matching stored workaround was found for this query.
- `local_ai_repo(action="profile")` succeeded (`req_96fa71fc0979`) and
  projected Python, Rust, JavaScript, CI/manifests, and suggested validation
  commands. Its response was truncated at the 800-token cap; this is descriptive
  metadata, not proof those commands pass or the index is exhaustive.
- Focused serial regression selection passed **17/17 in 8.21s**. It covered
  artifact TTL/UTF-8 listing, empty task-list projection, truthful plan-list
  pages, complete/incomplete plan-get projection, task-list scope rejection,
  pubsub poll forwarding, swarm-list forwarding, and scoped memory-find
  forwarding. These use fixtures/mocks; they do not prove live persistence or
  cross-process delivery. Exact command:
  `python -B -m pytest -n 0 -q tests/test_artifact_ttl_listing.py tests/test_task_list_empty_projection.py tests/test_repo_plan_api_regressions.py::test_public_plan_list_returns_truthful_pages tests/test_mcp_coord_operation_acceptance.py::test_plan_get_returns_revision_bound_summary_when_projection_is_partial tests/test_mcp_coord_operation_acceptance.py::test_plan_get_wire_complete_result_preserves_plan_and_revision tests/test_mcp_coord_operation_acceptance.py::test_local_ai_coord_plan_list_rejects_host_injected_acceptance_criteria tests/test_mcp_coord_operation_acceptance.py::test_local_ai_coord_pubsub_poll_forwards_topic_and_cursor tests/test_mcp_coord_operation_acceptance.py::test_local_ai_coord_swarm_list_forwards_state_filter tests/test_mcp_coord_operation_acceptance.py::test_local_ai_coord_memory_find_forwards_query_and_scope`.
- `local_ai_rag(action="list", limit=3, offset=3)` succeeded
  (`req_5e2c459f8ff3`), returned three different entries and `total=44`. This
  verifies a second page only; the full workspace inventory remains unchecked.
- `local_ai_repo(action="code_index", query="local_ai_status", limit=1)`
  ended with terminal transport failure (`req_bf5e04cb9e32`,
  `outcome_unknown=true`, `retryable=false`). No result was received, so code
  index output/coverage is unknown; the request was not repeated and no
  fallback was used.
- After that unknown live outcome, isolated
  `python -B -m pytest -n 0 -q tests/test_code_index_empty_state.py` passed
  **1/1 in 4.82s**. A temporary store distinguishes no matches in an empty index
  from no matches with indexed files. This does not resolve the live request or
  establish current repository index coverage.
- `python -B -m pytest -n 0 -q tests/test_mcp_repo_source_range.py` passed
  **8/8 in 4.20s**. Fixtures cover line/character bounds, continuation offsets,
  literal windows, and no model dispatch for exact source reads. This proves
  local source-range contracts, not cross-process installed-service parity.
- A scoped `local_ai_repo(action="git_status", path="docs/PRACTICAL_FUNCTION_VERIFICATION.md")`
  request returned 503 `read request unavailable after bounded transport
  recovery` (`req_67035d483297`, `terminal=false`, `retryable=true`). It was not
  retried and no native fallback was used; live Git status via Hub remains
  unverified under current transport conditions.
- Fixture-only `local_ai_work` read-path checks passed **3/3 in 4.26s**:
  status identity forwarding, bounded wait timeout/transport margin, and get
  projection options. No work order was submitted; live status/get/wait remain
  unverified because no current work ID exists.
- After the live code-index transport outcome, the isolated
  `test_mcp_transport_metadata_keeps_deterministic_reads_light` check passed
  **1/1 in 4.06s**. It classifies repo `code_index` as non-heavy transport work;
  this does not establish that the current live endpoint responds or has
  indexed files.
- After these report additions, `python -B tools/check_docs.py` passed:
  134 maintained Markdown files, 0 errors. The checker includes this
  untracked audit report; it does not validate runtime behavior.

### RAG timeout and embedding outcome fixtures (2026-12-22)

- `python -B -m pytest -n 0 -q tests/test_rag_search_deadlines.py tests/unit/test_rag_embedding_outcomes.py` passed **61/61 in 4.64s**. Fixtures cover bounded FTS/semantic deadlines, lexical fallback, cancellation, uncertain outcomes that must not be repeated, embedding publication/retry rules, and chunk splitting before embedding.
- These are local deterministic fixtures. No live RAG search, embedding call, or inference ran; the Hub still reported an external GPU reservation and unknown VRAM pressure, and prior live reranker transport evidence was not safe to repeat.

### Artifact paging and diagnostics fixtures (2026-12-22)

- `python -B -m pytest -n 0 -q tests/test_artifact_exact_paging_budget.py tests/test_artifact_review_bundle_list.py tests/test_agent_diagnostic_surface.py tests/test_diagnostics_http_roundtrip.py` passed **81/81 in 8.58s**. Fixtures cover exact artifact paging and identity, bounded review-bundle listing, opt-in diagnostic projection/privacy, and diagnostics HTTP export roundtrip.
- These checks exercise local handlers and temporary stores. They do not prove installed desktop export/import, cross-process artifact persistence, or diagnostic toggle state on the running host.
- After the RAG, artifact, and diagnostic fixture additions, `python -B tools/check_docs.py` passed: 134 maintained Markdown files, 0 errors.

### Async coordination reliability fixtures (2026-12-22)

- `python -B -m pytest -n 0 -q tests/test_async_coordination_reliability.py` passed **11/11 in 4.86s**. Fixtures cover unknown execution outcomes without replay, retry cleanup, stuck-job reclamation, mutation authorization, context delta reuse, Windows root normalization, lease ownership, and blackboard busy retry behavior.
- Temporary-store and mocked-handler evidence only; live async recovery, lease contention across processes, and real job execution remain unverified.
- Final documentation check after this addition: `python -B tools/check_docs.py` passed, 134 maintained Markdown files and 0 errors.

### Bounded work recovery and current Hub inventory (2026-12-22)

- `python -B -m pytest -n 0 -q tests/test_local_work_context.py tests/test_bounded_work_recovery_phase.py tests/test_batch_recovery_artifact.py` passed **56/56 in 101.01s**. These local fixtures cover work context, bounded recovery phases, and batch recovery artifact behavior; real queued work and cross-process recovery remain unverified.
- Current `local_ai_coord(action="plan_list", root, limit=3, offset=0)` succeeded (`req_6ecc1f9d6795`) and returned the active `Pre-checked FP4 capability catalog` plan (`plan_382d8377f040`, revision `a4fb1f7e9bbb70931ae8e34110e41f4fa4b52374c29f3c074ab6df5cd0b1ceaf`), but `partial=true`, `complete=false`, `has_more=true`, and `truncated=true`. This does not establish a complete plan inventory. No plan mutation was made.
- Current `local_ai_repo(action="map", root)` ended terminally with `outcome_unknown=true`, `retryable=false` (`req_b2ffcb59e03d`). No native fallback or retry was used; current map coverage remains unknown.
- Documentation check after these additions: `python -B tools/check_docs.py` passed, 134 maintained Markdown files and 0 errors.

### Supervisor runtime health hysteresis (2026-12-22)

- The active plan `plan_3a1fdfc49ddf` (`task_endpoint_reliability_audit`, revision `b9a407411c16f689ac97d4f2489692694b2c4ef7ef0d521a41d89f972f640e37`) calls for child health hysteresis tests and states in its blocker that successful-ready recovery/grace tests are absent. Current source inspection found those exact tests already present in `tests/test_supervisor_interruptible_waits.py`.
- `python -B -m pytest -n 0 -q tests/test_supervisor_interruptible_waits.py::test_transient_runtime_health_failure_recovers_without_recycling tests/test_supervisor_interruptible_waits.py::test_persistent_runtime_health_failure_recycles_exactly_once` passed **2/2 in 2.88s**. The first proves a single transient probe failure recovers without recycling; the second proves persistent failure crosses the configured grace and causes one recycle.
- This resolves the deterministic fixture-coverage gap only. It does not establish current installed-child behavior or attribute live restart events. The plan's blocker is stale for these two tests; it still names unresolved live logs/runtime identity. No plan mutation was made.
- `local_ai_repo(action="search", query="child runtime health failure unhealthy_grace recovery hysteresis tests")` ended terminally with `outcome_unknown=true`, `retryable=false` (`req_aaaf166ef330`). One bounded native source/test inspection followed; the request was not repeated.
- Current `local_ai_coord(action="plan_list", offset=1)` and offset=2 returned plans `plan_39c6482fb93b` and `plan_3a1fdfc49ddf`; both pages still reported `partial=true`/`has_more=true`. `plan_get` for `plan_3a1fdfc49ddf` succeeded complete (`req_f737a50e53e7`) with the revision above.
- Documentation check after this addition: `python -B tools/check_docs.py` passed, 134 maintained Markdown files and 0 errors.

### Live indexing and install boundary snapshot (2026-12-22 16:57 UTC)

- Read-only `state/preprocess.sqlite3` query found **63 registered roots**: **37 complete, 8 error, 4 queued, 5 running, 9 waiting**. The Local AI Hub root advanced to generation 40, phase `diagnostics`; the earlier source scan showed 3,774/3,774 source files but incomplete code-index coverage, 3,513/3,774 RAG chunked files, 237,208 chunks, 2 read-uncertain files, 3,727 pending file-card enrichments, and 0 content-ready projects. Indexing is still incomplete.
- Five errored roots carry an explicit unknown project/module-generation outcome. Three other errored registrations point to absent historical Scan2Cad worktree roots. No unknown operation was replayed and no absent root was unregistered.
- Full suite process PID 9748 (`python -B -m pytest --run-all -n 0 -q`, started 16:07 local) was still live at this snapshot; no terminal summary is available, so it is not counted as a pass. Hub server PID 2704 and desktop PID 34472 were also live.
- Installed desktop remained at `C:\Users\Adam\.local-ai-hub\bin\desktop\8.2.1\local-ai-hub-desktop.exe`, SHA-256 `0E521A4CAD9069C5F9B7B5C06B81462BA38FA6609CF6E384544EA56F427142D9`. No installation, autostart, or restart change occurred.
- Source review confirms ordinary configured generation has a test for an empty task qualification manifest, while the separate evaluated capability matrix still reports qualified routes only from qualification and host evidence. This proves neither every model role is qualification-free nor live model inference; installed desktop E2E and real AI-route execution remain open.

### Artifact isolation and batch transaction fixtures (2026-12-22)

- `python -B -m pytest -n 0 -q tests/test_artifact_tenant_isolation.py tests/test_artifact_batch_transaction.py tests/test_artifact_json_pagination_contract.py` passed **7/7 in 0.92s**. Fixtures cover artifact tenant isolation, batch transaction rollback/commit behavior, and paged JSON projection.
- These are local temporary-store contracts; no live cross-process tenant or storage backend test was run.
- Documentation check after this addition: `python -B tools/check_docs.py` passed, 134 maintained Markdown files and 0 errors.

### Supervisor and HTTP recovery fixture cohort (2026-12-22)

- `python -B -m pytest -n 0 -q tests/test_supervisor_interruptible_waits.py tests/test_http_readonly_recovery.py tests/test_http_configured_work_capability.py` passed **29/29 in 57.79s**. Fixtures cover supervisor lifecycle/interruptible waits, startup and runtime health grace, read-only HTTP recovery behavior, and configured bounded-work capability projections.
- These tests use fake children and HTTP clients. They do not prove installed supervisor behavior or the running Hub's current endpoint status.
- Documentation check after this addition: `python -B tools/check_docs.py` passed, 134 maintained Markdown files and 0 errors.

### Live artifact source slice after report updates (2026-12-22)

- `local_ai_artifact(action="source")` read bounded report ranges and paged them using the server-provided offsets. The source SHA `12fb23c056f04fc6cab85904e2459971aca3a5c84bd91d59852a3e6b40d67ead` matched the local file at retrieval time (823 lines). The tail range continued from offset 0 to 350 and then returned no next offset. The API marked each range `partial=true`/`truncated=true`; this verifies bounded slice and continuation behavior only, not whole-report retrieval or source/report correctness beyond the requested slices.
- Documentation check after this addition: `python -B tools/check_docs.py` passed, 134 maintained Markdown files and 0 errors.

### Existing audit plan validation (2026-12-22)

- `local_ai_coord(action="plan_validate", plan_id="plan_3a1fdfc49ddf")` succeeded (`req_2a364626762e`): `valid=true`, revision `b9a407411c16f689ac97d4f2489692694b2c4ef7ef0d521a41d89f972f640e37`.
- `local_ai_coord(action="plan_board_view", plan_id="plan_3a1fdfc49ddf", query="task_endpoint_reliability_audit")` succeeded complete (`req_be93614cd82c`) and confirmed the existing task is `in_progress` in verification phase. Its stored next action and blocker still say the transient recovery/grace tests are missing, contradicting the current two passing tests above. The plan was not edited; live runtime identity/attribution is still unresolved.
- The current `plan_list` continuation reached offset 19 and every page through that offset still reported `has_more=true`/`partial=true`. A complete plan inventory has not been established.
- Documentation check after this addition: `python -B tools/check_docs.py` passed, 134 maintained Markdown files and 0 errors.

### Artifact identity, projection, and expiry fixtures (2026-12-22)

- `python -B -m pytest -n 0 -q tests/test_artifact_id_hint.py tests/test_artifact_projection_contract.py tests/test_artifact_ttl_listing.py` passed **15/15 in 4.69s**. Fixtures cover artifact ID-hint resolution, bounded projection shape, and TTL listing/expiry behavior.
- These local tests do not establish live artifact ownership across principals or installed storage retention timing.
- Documentation check after this addition: `python -B tools/check_docs.py` passed, 134 maintained Markdown files and 0 errors.

### MCP context and budget recovery fixtures (2026-12-22)

- `python -B -m pytest -n 0 -q tests/test_mcp_context_budget_recovery.py` passed **26/26 in 4.30s**. Fixtures cover context rejection recovery, preserving source failures, mutation acknowledgement-budget preflight, and endpoint-spec projection under explicit response budgets.
- These are mocked/local contracts; live task-bound semantic context remains unverified, and a prior live request was not replayed after its unknown outcome.
- Documentation check after this addition: `python -B tools/check_docs.py` passed, 134 maintained Markdown files and 0 errors.

### MCP coordination operation acceptance suite (2026-12-22)

- `python -B -m pytest -n 0 -q tests/test_mcp_coord_operation_acceptance.py` passed **142/142 in 14.33s**. This expands earlier selected cases to the whole module, covering plan/task contract validation, bounded task and plan projections, memory and pubsub forwarding, lease and operation authorization, and error/partial-result envelopes.
- The module uses local fakes and temporary stores; it does not prove connected multi-process coordination or live mutation safety.
- Documentation check after this addition: `python -B tools/check_docs.py` passed, 134 maintained Markdown files and 0 errors.

### MCP contract dispatch suite (2026-12-22)

- `python -B -m pytest -n 0 -q tests/test_mcp_contract_dispatch.py` passed **30/30 in 8.12s**. Fixtures cover deterministic read dispatch, transport metadata and bounded response handling across MCP action families.
- This confirms in-process contract dispatch only; connected adapter parity, authenticated principals, and runtime transport health remain separate unverified areas.
- Documentation check after this addition: `python -B tools/check_docs.py` passed, 134 maintained Markdown files and 0 errors.

### MCP repo, RAG ingest contract, and task-scope fixture cohort (2026-12-22)

- `python -B -m pytest -n 0 -q tests/test_mcp_repo_path_hints.py tests/test_mcp_rag_ingest_contract.py tests/test_mcp_task_mode_gate.py tests/test_mcp_task_memory_adoption_wire.py tests/test_mcp_task_batch_projection.py tests/unit/test_mcp_rag_work_action_contract.py tests/unit/test_mcp_task_context_prompt.py tests/unit/test_mcp_task_feature_scopes.py` passed **74/74 in 184.48s**.
- This cohort covers repository path-hint projection, RAG ingest request validation, task mode gates, memory adoption wire shape, batch projection, and task-context/feature scope contracts. Tests are local fixtures; no document was ingested and no model was invoked.
- Documentation check after this addition: `python -B tools/check_docs.py` passed, 134 maintained Markdown files and 0 errors.

### HTTP RAG workspace listing and paging fixtures (2026-12-22)

- `python -B -m pytest -n 0 -q tests/test_http_rag_workspaces_paging.py` passed **14/14 in 2.11s**. Fixtures cover default/explicit page parity, bounded pagination with stable totals, root registration joins, unknown registry failures, empty pages, and invalid pagination parameters.
- These are local HTTP handler fixtures and do not test live semantic search, indexing, or workspace inventory completeness.
- Documentation check after this addition: `python -B tools/check_docs.py` passed, 134 maintained Markdown files and 0 errors.

### Live RAG empty-page projection defect and fix (2026-12-22)

- Live read-only `local_ai_rag(action="list", limit=3, offset=41)` returned the final three workspaces at `total=44`. At `offset=44`, the successful response retained `total=44` but omitted `workspaces` entirely. This disagreed with the HTTP paging contract, which returns `workspaces: []` for an empty page.
- Added a regression assertion to `tests/unit/test_mcp_rag_work_action_contract.py` for preserving an empty `workspaces` array through the MCP wrapper. It failed before the fix: `list_result.get("workspaces")` was `None`.
- Fixed `src/local_ai_hub/mcp_response_compact.py` so an empty RAG workspace page retains `workspaces: []` and any returned `limit`, `offset`, and `total` after generic compaction.
- `python -B -m pytest -n 0 -q tests/unit/test_mcp_rag_work_action_contract.py tests/test_http_rag_workspaces_paging.py tests/test_mcp_response_budget.py` passed **59/59 in 12.52s**. One existing Starlette/httpx deprecation warning remains.
- This fixes and locally verifies source behavior. The connected installed Hub was not restarted or updated, so the live offset-44 response remains evidence of the pre-fix installation; installed parity is unverified.
- Documentation check after this addition: `python -B tools/check_docs.py` passed, 134 maintained Markdown files and 0 errors.

- Follow-up after setting the regression to an explicit minimum `max_response_tokens=128`: the targeted test passed **1/1 in 3.51s**. Re-running the full affected cohort passed **59/59 in 13.18s**, with the same single Starlette/httpx deprecation warning. The empty page and cursor fields therefore survive the minimum accepted MCP response budget in local source.
- Final documentation check after this follow-up: `python -B tools/check_docs.py` passed, 134 maintained Markdown files and 0 errors.

### Live artifact list argument validation (2026-12-22)

- A read-only `local_ai_artifact(action="list", offset=100000)` probe was rejected terminally with HTTP 400 and argument help (`offset` is not accepted for `list`; allowed arguments were `action`, response controls, and `extra_fields`). No retry was made. This confirms strict input validation; it does not provide artifact-list pagination, which remains unsupported by the live action schema.

- Post-fix wire-contract regression: `python -B -m pytest -n 0 -q tests/test_mcp_contract_dispatch.py tests/unit/test_mcp_rag_work_action_contract.py` passed **39/39 in 7.67s**, including the empty RAG page with `max_response_tokens=128`.
- Documentation check after this validation: `python -B tools/check_docs.py` passed, 134 maintained Markdown files and 0 errors.

### Complete live plan inventory pagination (2026-12-22)

- A follow-up `local_ai_coord(action="plan_list", limit=50, response_profile="minimal")` omitted `max_response_tokens` and followed server offsets 0, 7, 16, 25, and 36. Request IDs: `req_2c6037d19875`, `req_7e8d702cb0dc`, `req_5079c92c757e`, `req_3f54fba32d37`, `req_557c29144a95`.
- The pages returned 7, 9, 9, 11, and 9 plans respectively (**45 total**). The final page returned `complete=true`, `partial=false`, `has_more=false`, and `next_offset=null`. This establishes a complete live plan inventory for this run. Earlier small-budget pages were partial but did not indicate a persistent pagination failure.
- The active endpoint reliability plan `plan_3a1fdfc49ddf` was present on page 0. No plan was modified.
- Documentation check after this addition: `python -B tools/check_docs.py` passed, 134 maintained Markdown files and 0 errors.

### Desktop UI read-only observation (2026-12-22)

- Computer Use found one running `Local AI Hub` 8.2.1 desktop window. Its accessibility snapshot showed the Models / Routing & configuration view, `Hub online`, `Operations (3)`, and a `Check service — running` operation. The page labels itself a read-only, redacted snapshot and shows 17 configured model routes. These are visible UI values, not proof of model availability, device placement, or successful inference.
- The snapshot also contained an open “Where do you want to go?” navigation palette and the target window was partly obscured by Unity in the desktop capture. No UI control was clicked and no setting, import, service, or data was changed. Full visual/user-flow validation remains open because the target surface was obscured.
- Documentation check after this addition: `python -B tools/check_docs.py` passed, 134 maintained Markdown files and 0 errors.

### Live bounded-assistance route and model inventory (2026-12-22)

- Fresh `local_ai_status` reported Hub 8.2.1 online, Ollama online, no active model, `degraded=false`, `gpu_admission_state=background_lease`, and `vram_pressure=nominal`. Read-only `ollama list` confirmed installed `qwen2.5-coder:3b` and other local models; no model was pulled.
- The active task tool description included `reason`, but the runtime rejected `action="reason"` with terminal 400 and a live allowed-action list that omitted it. No task started. `assist` validation also confirmed its actual contract: no explicit `delivery` input (sync is the default); `purpose` is a short lowercase label of at most 64 characters; `max_tokens` is 64–512; `classify` requires 2–12 unique labels. Invalid probes were rejected before model dispatch.
- Two high-profile calls using the reasoning route at `max_tokens=64` ended `model_output_truncated` (`req_f8c69f661b2a`, classify; `req_a132681d0248`, summarize). No retry was made. A separate fast-model call (`qwen2.5-coder:3b`) at 64 tokens returned `success=true` but the minimal MCP response omitted `result` and `complete` (`req_e0792b41771f`). A follow-up with standard projection and extra result fields timed out before model dispatch after 30 seconds (`req_d49b7511f7eb`, model_calls=0); it was not repeated.
- A distinct fast-model summarize request with `max_tokens=128`, a 30-second/one-model-call/no-retry execution budget, and standard response projection succeeded (`req_1f37189f06c9`). It returned `complete=true`, summary `Hub is available online.`, source span `Hub online.`, model `qwen2.5-coder:3b`, 1 physical call, 16 output tokens, 0 retries, and `executed_tools=false`.
- Added `test_minimal_assist_projection_keeps_completed_result` to cover local projection with an explicit result. It passed. The full `python -B -m pytest -n 0 -q tests/test_mcp_response_budget.py` cohort passed **37/37 in 12.02s**, with one existing Starlette/httpx deprecation warning. This validates current source projection, not the connected MCP adapter or installed-service parity.
- Documentation check after this addition: `python -B tools/check_docs.py` passed, 134 maintained Markdown files and 0 errors.

### MCP minimal assist result projection defect and fix (2026-12-22)

- The end-to-end wire regression first failed: a successful `/api/assist` fixture with `complete=true` and a structured `result` reached the MCP response as only `{success, advisory_only}` under `response_profile="minimal"`. This reproduced the live fast-model response that omitted its result. The inner `_compact` test alone had missed the final minimal wire projection.
- Fixed `src/local_ai_hub/mcp_instrumentation.py` so the minimal projection for `local_ai_task/action=assist` retains the bounded task result contract: `complete`, `task_kind`, `purpose`, `result`, `model`, and `executed_tools` when supplied.
- `python -B -m pytest -q tests/test_mcp_wire_contract.py::test_real_feature_set_keeps_assist_schema_and_dispatch_independent_of_qualification tests/test_mcp_response_budget.py::test_minimal_assist_projection_keeps_completed_result` passed **2/2**. The wider `python -B -m pytest -q tests/test_mcp_wire_contract.py tests/test_mcp_response_budget.py tests/test_mcp_contract_dispatch.py` passed **81/81 in 14.78s**, with one existing Starlette/httpx deprecation warning.
- No inference was repeated. This verifies the source wire projection with fixtures; the running installed Hub was not restarted or updated, so installed parity and a fresh live post-fix inference remain unverified.

### RAG ingest and work-operation contract cohort (2026-12-22)

- `python -B -m pytest -n 0 -q tests/test_rag_work_operation_acceptance.py tests/test_mcp_rag_ingest_contract.py tests/unit/test_rag_diagram_safe_open.py` passed **31/31 runnable tests in 4.86s**; two platform cases skipped. Coverage includes index/search root and workspace forwarding, explicit docset names, document/diagram ingest arguments, bounded top-k, auto/queued delivery contracts, and diagram safe-open behavior.
- The diagram final-file symlink swap test was skipped because Windows returned `WinError 1314` (symlink privilege unavailable); FIFO nonblocking behavior is POSIX-only and skipped. No live document or diagram was ingested, and these mocked/local contracts do not establish end-to-end live indexing, semantic retrieval quality, or the real bounded-work lifecycle.
- Documentation check after this addition: `python -B tools/check_docs.py` passed, 134 maintained Markdown files and 0 errors.

### RAG retrieval quality, chunking, deadline and freshness cohort (2026-12-22)

- `python -B -m pytest -n 0 -q tests/test_rag_quality_contract.py tests/test_rag_semantic_chunking.py tests/test_rag_search_deadlines.py tests/test_rag_root_freshness.py` passed **71/71 runnable tests in 11.21s**; one opt-in benchmark was skipped because `RAG_BENCHMARK=1` was not enabled.
- These local fixtures cover quality-contract enforcement, semantic chunking, deadline handling and repository-root freshness decisions. They do not measure retrieval quality on an independent corpus or production latency/memory; the skipped benchmark remains unmeasured, and the previous live reranker outcome remains unknown.
- Documentation check after this addition: `python -B tools/check_docs.py` passed, 134 maintained Markdown files and 0 errors.

### Local task evaluation contract cohort (2026-12-22)

- Indexed lookup identified evaluation-route coverage. The follow-up targeted local cohort `python -B -m pytest -n 0 -q tests/unit/test_eval_drift_integrity.py tests/unit/test_service_eval_outcomes.py tests/unit/test_task_canonical_inputs.py` passed **111/111 in 7.05s**.
- These fixtures check `eval_drift` integrity/failure handling, `eval_suite` outcome normalization, and strict canonical inputs/HTTP forwarding for `eval_suite`, `prompt_eval`, and `eval_drift`. No live evaluation or model call was run: current Hub status has stale/unknown VRAM telemetry, and fixture results do not prove live evaluator quality or runtime availability.
- Documentation check after this addition: `python -B tools/check_docs.py` passed, 134 maintained Markdown files and 0 errors.

### HTTP/MCP task transport integration cohort (2026-12-22)

- `python -B -m pytest -n 0 -q tests/test_mcp_http.py tests/test_operational_mode_http.py` passed **101 tests**, skipped **1**, in **26.28s**. Fixtures exercise HTTP task dispatch, cancellation on disconnect, operation isolation, and operational-mode endpoints through the local Starlette test client.
- `tests/test_mcp_http.py:579` skipped the opt-in `LOCAL_AI_TEST_LIVE_MCP_HTTP=1` case. No configured Hub request was made by this cohort, so it does not verify installed transport parity, live transcription, browser, or model-backed task outcomes. One existing Starlette/httpx deprecation warning remains.
- Documentation check after this addition: `python -B tools/check_docs.py` passed, 134 maintained Markdown files and 0 errors.

### Vision service and CPU execution-policy cohort (2026-12-22)

- `python -B -m pytest -n 0 -q tests/test_vision_service.py tests/test_vision_cpu_execution_policy.py` passed **100/100 in 11.08s**. Fixtures exercise vision request/service normalization and execution policy, including CPU fallback controls; no image inference or installed desktop route was invoked.
- Current `local_ai_status` (request `req_29e9a71e6339`) reports Hub 8.2.1 and Ollama online, active model `qwen2.5-coder:3b`, GPU admission available, but VRAM telemetry unavailable/stale with `error=sample_pending`. This is not evidence that vision or another route ran on a GPU.
- A read-only `local_ai_coord(action="task_list", root=..., limit=50)` ended with `terminal=true`, `retryable=false`, `outcome_unknown=true` (`req_012d62d6ddf2`). It was not repeated, and no new task was created because the existing task inventory is unknown.
- Documentation check after this addition: `python -B tools/check_docs.py` passed, 134 maintained Markdown files and 0 errors.

### Auxiliary cold-load deadline test correction (2026-12-22)

- The combined HTTP route/deadline cohort took **546.80s** and reported **122 passed, 1 failed**. The failing case was `test_http_auxiliary_budget_bounds_cold_load[rerank]`: its 300 ms budget returned HTTP 504 before the patched `_ensure_model` seam signaled `started`, while the response carried `cleanup_unconfirmed=true` (the bounded worker had not reached a confirmed terminal state).
- Source inspection confirmed the reranker first waits for bounded executor admission; the worker can therefore be unresolved before cold load begins. The fixture's unconditional `started.is_set()` assertion was too strict for this valid unknown-cleanup state. Updated the assertion to accept either an observed cold-load start or `cleanup_unconfirmed=true`; the existing assertions still require an unresolved/in-progress result and `retryable=false`.
- The isolated `[rerank]` case reproduced the old assertion. After the fixture correction, both `[embed]` and `[rerank]` targeted cases passed **2/2 in 14.90s**. No production service code changed and no inference ran.
- Practical limit: a very short caller deadline can expire after bounded worker admission but before the model-load seam. The caller receives a 504 with unresolved cleanup and must not retry automatically; this does not prove that the reranker cold-loaded or completed. The full 546.80s cohort was not rerun after the focused correction.
- Documentation check after this addition: `python -B tools/check_docs.py` passed, 134 maintained Markdown files and 0 errors.

### Audio task and HTTP route coverage follow-up (2026-12-22)

- `python -B -m pytest -n 0 -q tests/test_missing_and_high_value_features.py` passed **13/13 in 7.65s**. It includes a WAV-backed transcription service fixture with a mocked transcriber and automatic language detection; this does not verify installed Whisper/model quality.
- `python -B -m pytest -n 0 -q tests/unit/test_http_route_coverage.py` passed **7/7 in 0.48s**, checking route inventory/coverage metadata rather than executing every route end-to-end.
- The earlier combined `tests/test_http_route_operation_acceptance.py tests/test_auxiliary_workflow_deadlines.py` run reported **122 passed and 1 reranker cold-load assertion failure** in 546.80s. The isolated embed/rerank pair now passes after the fixture correction documented above; the full slow cohort was not rerun.
- Documentation check after this addition: `python -B tools/check_docs.py` passed, 134 maintained Markdown files and 0 errors.

### Missing registered worktree presentation (2026-12-22 17:11 UTC)

- The three Scan2Cad worktree roots in the live preprocessing database no longer exist on disk. No files or database registrations were changed.
- Source review found `app_status.py` forwards `root_available`; desktop `records::project_state` maps `root_available=false` to `missing`; `project_row` disables Open for missing roots. But `project_priority` still ranked a missing root with backend status `running` as active, and `project_status` colored a fresh missing folder as an error.
- Updated desktop project rows so explicit `root_available=false` never counts as active and `Folder unavailable` uses warning state. Added Rust UI assertions for running-but-missing classification and prioritization. `git diff --check` passed for the two edited desktop files.
- Rust UI tests were not run: the existing full Python suite PID 9748 remained live. Installed desktop was not rebuilt or replaced, and this UI change has no installed-runtime proof yet.

### Live Hub readiness follow-up (2026-12-22 17:15 UTC)

- One `local_ai_status` read reported Hub 8.2.1 online, Ollama online, active model `qwen2.5-coder:3b`, GPU admission available, and nominal VRAM. This is readiness evidence only; no inference was started by this task.
- Read-only process and database checks still found pytest PID 9748 running and the Local AI Hub root at generation 40, phase `hot_queries`; registered-root counts remained 37 complete, 8 error, 4 queued, 5 running, 9 waiting.
- Desktop PID 34472 still used the original 8.2.1 binary and SHA-256 `0E521A4CAD9069C5F9B7B5C06B81462BA38FA6609CF6E384544EA56F427142D9`.

### Serial full-suite result on the current dirty checkout (2026-12-22)

- `python -B -m pytest --run-all -n 0 -q` completed in **11,413.97s (3:10:13)**: **28,290 passed, 210 skipped, 98 failed, 2 errors, 80 subtests passed**, with one warning. This is the first current serial full-suite result; it is not release acceptance because the checkout is heavily modified and failures remain to triage.
- Two errors were unhandled `git-grep-reader` thread exceptions in `src/local_ai_hub/repo_tools_search_backend.py:715`: fixture stdout objects `BlockingStdout` and `SlowOutput` lacked `.readline()`. The affected teardown tests were `test_git_grep_timeout_enters_cooldown` and `test_git_grep_timeout_reaps_owned_process`. This gives a concrete repo-search test-harness/reader contract to inspect.
- The full run also failed a broad set of existing context-pack, repo-tool, transport-budget, scheduler, model-lifecycle, preprocessing, desktop, setup and source-link checks. The run output lists the failures, but they are not yet grouped by root cause. No tests were rerun as a suite after this result.
- The run is terminal and its process ended. It did not intentionally start a model benchmark or install/restart a service. No process from this test run remains to stop.

### Repo-search reader fixture follow-up (2026-12-22)

- Added `readline()` to both controlled stdout fixtures used by `test_git_grep_timeout_enters_cooldown` and `test_git_grep_timeout_reaps_owned_process`. The production search reader consumes the standard subprocess stream with `.readline()`; the former stubs implemented iteration only, which caused the two full-suite thread errors.
- The focused command `python -B -m pytest -n 0 -q tests/test_reliability_runtime.py::test_git_grep_timeout_enters_cooldown tests/test_repo_tools.py::test_git_grep_timeout_reaps_owned_process` passed **2/2 in 4.25s** and then exited with code 0. No production code was changed. The 98 full-suite failures remain untriaged; the full suite was not repeated.
- A fresh direct rerun of the same two node IDs passed **2/2 in 4.81s** (exit 0) against the current checkout. This confirms the existing `readline()` fixture corrections but does not reduce or classify the other 98 full-suite failures.
- `python -B tools/check_docs.py` is being run after this report update.

### Scheduler capacity-fencing fixture correction (2026-12-22)

- The focused `tests/unit/test_scheduler_capacity_fencing.py` run initially failed **12/12** because both tests built `AffinityScheduler` with `object.__new__` and omitted `_active_model`. `_run_job` now checks whether a job matches the active route before execution; the incomplete fixture failed at that guard before reaching lease-release/fencing assertions.
- Added `_active_model = "fixture"` to both test instances. The same focused command then passed **12/12 in 0.56s**. No production scheduler code changed, no GPU lease or model was used, and no service action occurred.
- This confirms the unit scenarios can reach and exercise their mocked lease cleanup/fencing assertions. It does not prove live scheduler admission or external GPU reservation behavior. The remaining full-suite failures are still untriaged; no full suite was rerun.
- Documentation check after this addition: `python -B tools/check_docs.py` passed.

### Isolated model idle-lifecycle cohort (2026-12-22)

- The previously failing full-suite group was isolated with `python -B -m pytest -n 0 -q tests/unit/test_model_lifecycle_idle_boundary.py`; it passed **16/16 in 1.16s**.
- The five full-suite failures did not reproduce in this isolated module. Their order/configuration interaction remains unexplained; the focused green result is not proof that the full-suite path is fixed. No model was loaded or unloaded and no production code changed.
- Documentation check after this addition: `python -B tools/check_docs.py` passed.

### Isolated semantic-context and router cohorts (2026-12-22)

- `python -B -m pytest -n 0 -q tests/unit/test_mcp_canonical_semantic_context_responses.py` passed **37/37 in 3.68s**. The ten failures attributed to this file in the serial full-suite summary did not reproduce in isolation.
- `python -B -m pytest -n 0 -q tests/test_router.py` passed **35/35 in 0.84s**. The nine full-suite failures attributed to this module did not reproduce in isolation.
- These runs narrow the issue to an unverified full-suite order/configuration interaction or stale failure attribution; neither module is claimed fixed in the full suite. No live model or service was used and no source changed for these modules.
- Documentation check after this addition: `python -B tools/check_docs.py` passed.

### Project Git common-directory test seam correction (2026-12-22)

- The combined configuration/feature cohort had **8 failures and 178 passes**. All eight were in `tests/test_project_config.py`. `_git_common_dir` calls the bounded `run_hidden` wrapper; three tests patched `subprocess.run` directly, so their fake subprocess never intercepted the production seam. The ordinary valid `.git` fast path also intentionally avoids subprocess creation.
- Updated those three tests to patch `project_config.run_hidden`, preserving their assertions about forwarded Windows creation options, fallback on invalid metadata, and linked `commondir` output.
- Re-ran `python -B -m pytest -n 0 -q tests/test_project_config.py`: **97/97 passed in 9.44s**. The combined run had no failures in `tests/test_features.py`; its cases passed. No production code, Git metadata, service or model was changed.
- This confirms the local source and test seam contract. It does not validate Git subprocess behavior in an installed Hub, and the full suite was not rerun.
- Documentation check after this addition: `python -B tools/check_docs.py` passed.

### Live desktop model inventory navigation (2026-12-22)

- Computer Use observed the already-running Local AI Hub 8.2.1 window. Its accessibility tree reported `Hub online` and the selected project root `C:\Users\Adam\.local-ai-hub`.
- Models overview opened and displayed `Active: 0`, `Queued: 0`, `Running: 0`, but also `Model-use data unavailable in this snapshot` and `Loaded model inventory is not included in this overview snapshot`. Treat those counters as an incomplete UI snapshot, not authoritative scheduler state.
- The Installed models view rendered **18 model families / 18 of 18 variants**, with model names, on-disk sizes, context, and runtime `ollama`. No model was pulled or benchmarked.
- Navigating to Loaded models showed an operation `Loaded models — running` and `Loading models…`. The view did not produce an inventory during this observation. No repeated request, retry, restart, or service change was made; live loaded-model state remains unknown.
- This confirms navigation and rendering of the installed inventory against the running desktop, not the completeness of Ollama discovery or the loaded inventory. The UI was read-only; no settings changed.
- Documentation check after this addition: `python -B tools/check_docs.py` passed.

### Isolated MCP budget and bounded-work cohorts (2026-12-22)

- `python -B -m pytest -n 0 -q tests/test_mcp_execution_budget_contract.py` passed **81/81 in 4.18s**. Four failures attributed to this module by the full-suite summary did not reproduce in isolation.
- `python -B -m pytest -n 0 -q tests/test_bounded_work_scope.py` passed **129**, skipped **1**, in **210.34s**. The skip (`tests/test_bounded_work_scope.py:245`) is because this Windows environment cannot create the symlink fixture. Five full-suite failures attributed to the module did not reproduce in isolation.
- These are local contract tests, not proof of live bounded-work submission or scheduler admission. No model or service was started. The long bounded-work run was not repeated, and the full suite was not rerun.
- Documentation check after this addition: `python -B tools/check_docs.py` passed.

### Isolated surface-audit policy cohort (2026-12-22)

- `python -B -m pytest -n 0 -q tests/test_surface_audit_policy.py` passed **77/77 in 12.88s**. The seven full-suite failures attributed to this module did not reproduce in isolation.
- This exercises local surface-policy fixtures only; no live desktop audit or security state changed. The full suite was not rerun.
- Documentation check after this addition: `python -B tools/check_docs.py` passed.

### Isolated desktop smoke cohort (2026-12-22)

- `python -B -m pytest -n 0 -q tests/test_desktop_smoke.py` passed **31/31 in 45.67s**, then exited with code 0. Seventeen failures attributed to this module by the full-suite summary did not reproduce in isolation.
- The tests use a test-owned isolated Hub/storage path and mocked desktop/window input; they verify the adapter's Overview-read receipt and refresh attribution contracts. This does not constitute a real OS input/F5 end-to-end pass against the installed desktop. No installed window, config, or service was changed.
- The full suite was not rerun. Documentation check after this addition: `python -B tools/check_docs.py` passed.

### Isolated generator contract cohort (2026-12-22)

- `python -B -m pytest -n 0 -q tests/test_generator.py` passed **70/70 in 12.53s**. Four failures attributed to this module by the full-suite summary did not reproduce in isolation.
- The generator tests use their local test fixtures; this does not prove a generated skill was installed into a real host or accepted by the installed Hub. No installation was performed. The full suite was not rerun.
- Documentation check after this addition: `python -B tools/check_docs.py` passed.

### Missing-project desktop UI focused tests (2026-12-22)

- `cargo test --manifest-path desktop/Cargo.toml unavailable_project_is_not_prioritized_as_active` passed **1/1**. It verifies an explicit `root_available=false` project cannot outrank an available running project as active.
- `cargo test --manifest-path desktop/Cargo.toml global_home_` passed **12/12**. Related tests cover missing-root status rendering, warning localization, stale/unavailable states, global home project summaries and paging.
- These validate the current Rust source/test binary. The running 8.2.1 desktop was not rebuilt, replaced, or restarted; installed UI parity remains unverified. No project registration or worktree was changed.
- Documentation check after this addition: `python -B tools/check_docs.py` passed.

### Laya download-consent defect and correction (2026-12-22)

- Isolated `tests/test_laya_context_consent.py` first reproduced a real consent defect: with only `models.allow_hf_downloads=true`, the Laya checkpoint resolver passed `allow_download=True` in both the context-source and typed-decision request paths, despite no Laya-specific consent (**2 failed, 10 passed**).
- Root cause was `laya_downloads_allowed()` defaulting `allow_laya_downloads` to the general HF download flag. Changed it to require `allow_laya_downloads is True`. Updated `test_hf_model_download_opt_in.py` so its Laya-specific fixture uses the Laya-specific key instead of asserting the old cross-capability fallback.
- After the correction, `python -B -m pytest -n 0 -q tests/test_laya_context_consent.py` passed **12/12 in 0.97s**. A focused cross-check `python -B -m pytest -n 0 -q tests/test_hf_model_download_opt_in.py -k 'cache_loading_requires_explicit_network_opt_in or trained_model_uses_local_cache or laya_checkpoint_resolution'` passed **20/20 in 1.23s**.
- Download calls were stubbed in these tests. No Laya model was called, provisioned, downloaded, or loaded. The tests establish config-gate behavior, not a live Hub user-interface consent flow.
- Documentation check after this addition: `python -B tools/check_docs.py` passed.

### Isolated Laya lifecycle cohort (2026-12-22)

- `python -B -m pytest -n 0 -q tests/test_laya_lifecycle.py` passed **60/60 in 1.29s**. Fixtures exercise checkpoint pin validation, idle-unload boundaries, concurrent load/close coordination, shutdown races, and configuration without starting a model.
- The three failures attributed to this module by the full-suite summary did not reproduce in isolation. This does not establish actual Laya inference quality, GPU placement, or unload timing against a loaded checkpoint.
- No Laya model was called or provisioned. Documentation check after this addition: `python -B tools/check_docs.py` passed.

### Isolated Laya runtime and capacity cohort (2026-12-22)

- `python -B -m pytest -n 0 -q tests/test_laya_runtime.py` passed **37/37 in 0.99s**. Fixtures cover pinned checkpoint integrity, runtime adapter behavior, typed decisions, provider cleanup, concurrency, device fallback and GPU-capacity lease boundaries.
- These are local fake-agent/checkpoint tests. They do not prove real Laya model quality, device placement, throughput, or live lease timing; no real Laya weights were loaded.
- Documentation check after this addition: `python -B tools/check_docs.py` passed.

### Ollama no-implicit-provisioning guard (2026-12-22)

- `python -B -m pytest -n 0 -q tests/unit/test_ollama_no_implicit_provisioning.py` passed **2/2 in 0.54s**. Mocked runtime calls exercised the guard that preprocessing-model selection does not silently provision a model.
- No Ollama request or model pull occurred. The separate live RAG ingest/reranker scenario remains unrun; it would use model-backed work outside the current safe scope.
- Documentation check after this addition: `python -B tools/check_docs.py` passed.

### Failure-candidate and contract follow-up (2026-12-22)

- The existing `.pytest_cache/v/cache/lastfailed` held 308 entries after later focused runs; it was not treated as the full-suite failure list. A direct `python -B -m pytest -n 0 -q --lf -rA` candidate rerun completed in 75.14s: **67 failed, 18 passed, 352 deselected**. This is diagnostic only, not a full-suite result.
- `tests/test_desktop_smoke.py`: **31 passed**. All 17 desktop smoke nodes present in the stale cache passed on direct rerun.
- Confirmed and fixed a real context-pack bug: `_expand_context_directory` passed unsupported `max_output_bytes` to stdlib `subprocess.run`, raising `TypeError`. It now uses the repository's bounded `run_hidden` runner. Updated its test mock to intercept the actual runner.
- Updated two repo-search tests to mock the current `repo_tools_search_backend` process boundary. Updated the resident-inventory acceptance assertion for the canonical safe row shape; endpoint identity remains omitted.
- `python -B -m pytest -n 0 -q tests/test_context_pack_quality_e2e.py tests/test_repo_tools_path_hints.py tests/test_repo_tools.py tests/test_desktop_http_acceptance.py::test_desktop_ollama_management_through_real_http_and_ipc`: **60 passed, 1 skipped**. Skip: Windows symlink privilege unavailable.

### Browser automation and bridge cohorts (2026-12-22)

- `python -B -m pytest -n 0 -q tests/test_automation_broker.py tests/test_automation_adapters.py` passed **65/65 in 1.22s**. Fixtures exercise target policy, explicit network-egress gating, session ownership, timeout fencing, cleanup and adapter validation.
- `python -B -m pytest -n 0 -q tests/test_automation_integration.py` passed **18/18 in 11.28s**, including an actual local HTTP/MCP handler and temporary Git-root/session lifecycle.
- `python -B -m pytest -n 0 -q tests/test_browser_bridge.py tests/test_browser_bridge_privacy.py tests/unit/test_mcp_browser_bridge.py tests/unit/test_browser_failure_envelope.py` passed **55/55 in 5.01s**. Node-backed fixtures cover current-tab capture boundaries, privacy redaction, single-use capability and artifact commit behavior.
- `python -B -m pytest -n 0 -q tests/test_automation_runtime.py` skipped **5/5** because `LOCAL_AI_AUTOMATION_MCP_CLI` is not configured. Thus isolated real Chrome actions/download limits are not runtime-verified here; no personal Chrome profile was opened. Documentation check after this addition: `python -B tools/check_docs.py` passed.

### Windows desktop automation backend availability (2026-12-22)

- `python -B -m pytest -n 0 -q tests/test_automation_windows_runtime.py` skipped **2/2** because `LOCAL_AI_AUTOMATION_WINAPP` is not configured. The test gate was preserved; no disposable WinForms process or physical input was started.
- The in-process broker/adapter tests passed earlier, but the installed WinApp CLI path and real UI Automation backend remain unverified. Documentation check after this addition: `python -B tools/check_docs.py` passed.

### Live loaded-model view follow-up (2026-12-22)

- A later read-only observation of the Loaded models view showed `No models in memory`; the earlier `Loading models…` view had since resolved. The UI also showed `Check service — running` among operations.
- A fresh `local_ai_status` read reported `active_model=null`, Ollama online, `gpu_admission_state=background_lease`, and nominal VRAM. The empty loaded-model list is a point-in-time UI result; it does not prove that the background reservation is absent or that a model route is safe to start.
- No inference, model load, retry, or service action was initiated. A Check service operation was already running, so no additional UI request was launched.

### Source-to-requirement link cohort (2026-12-22)

- `python -B -m pytest -n 0 -q tests/unit/test_source_cucumber_links.py` passed **20/20 in 1.03s**. Four failures attributed to this module by the full-suite summary did not reproduce in isolation.
- The fixtures validate deterministic link generation and manifest/source references, not semantic acceptance against independent projects. No runtime or external service was used.
- Documentation check after this addition: `python -B tools/check_docs.py` passed.

### Agent-state migrations and incident-store cohorts (2026-12-22)

- `python -B -m pytest -n 0 -q tests/test_agent_state_migrations.py tests/test_agent_incidents.py` passed **27/27 in 14.48s**. Fixtures use temporary repositories and state stores; they exercise migration scope, fail-closed handling of corrupt/future schemas, incident signatures, stale shared records, retry decisions and verified-fix promotion rules.
- These results do not prove live cross-process Agent OS coordination or the contents of current Hub state. No live task/store row was mutated.
- Documentation check after this addition: `python -B tools/check_docs.py` passed.

### Complete model-download policy module after Laya fix (2026-12-22)

- `python -B -m pytest -n 0 -q tests/test_hf_model_download_opt_in.py` passed **40/40 in 1.33s**. It covers default download denial, pinned-model cache behavior, separate Laya opt-in, distribution artifact size/hash checks and deadline handling.
- Network response providers were mocked in this module; no model URL was contacted or artifact downloaded. This verifies policy and bounded fixture behavior, not an actual remote mirror.
- Documentation check after this addition: `python -B tools/check_docs.py` passed.

### Operator settings and diagnostics download/restore cohorts (2026-12-22)

- `python -B -m pytest -n 0 -q tests/test_operator_settings_contract.py tests/test_desktop_diagnostics_roundtrip.py tests/test_diagnostics_http_roundtrip.py` passed **173/173 in 3.05s**.
- The settings fixtures cover type/range validation, rejected retired fields, and no publication after failed persistence. Diagnostics fixtures exercise archive export, loopback HTTP transfer, password-protected response handling and offline restore in temporary directories.
- This does not exercise the running desktop's full settings workflows or a real external destination. No installed Hub config or service was changed. Documentation check after this addition: `python -B tools/check_docs.py` passed.

### Diagnostics HTTP export handoff (2026-12-22)

- `python -B -m pytest -n 0 -q tests/test_diagnostics_real_http_export.py` passed **1/1 in 1.68s**. It exercises the real HTTP handler/stream against its loopback fixture and verifies export contents/cleanup.
- This confirms only the local test server path; no export was sent to an external service. Documentation check after this addition: `python -B tools/check_docs.py` passed.

### Current checkout inventory snapshot (2026-12-22)

- A fresh `local_ai_repo(action="git_status")` read reported branch `master`, 0 conflicts, 0 staged paths, **1,140 modified** and **459 untracked** paths. A direct `git rev-parse --short HEAD` returned `8649e5b7`, matching the initial snapshot.
- The dirty path counts have increased since the original baseline. The status response was complete, but only its aggregate counts are retained here to avoid exposing or altering unrelated user work.
- No cleanup, staging, reset, or checkout mutation was performed.

### Cold task-read and projection cohort (2026-12-22)

- `python -B -m pytest -n 0 -q tests/test_cold_task_reads.py` passed **8/8 in 3.09s**. Fixtures exercise scoped warmup/coalescing, concurrent source snapshots, read-page projection reuse, direct-edit invalidation and generation-scan races using temporary repositories.
- No live task store was opened or mutated. `tests/test_auxiliary_execution.py` was not run because it includes embedding/reranker and Laya execution fixtures, which remain outside the permitted scope. Documentation check after this addition: `python -B tools/check_docs.py` passed.

### Unknown-outcome telemetry accounting (2026-12-22)

- `python -B -m pytest -n 0 -q tests/unit/test_telemetry_unknown_outcomes.py` passed **4/4 in 2.50s**. Fixtures verify that unknown outcomes stay distinct from failures and that legacy/retry counters retain unknown values rather than inventing zero.
- This exercises local telemetry semantics only; it does not prove live telemetry completeness or model success rates. Documentation check after this addition: `python -B tools/check_docs.py` passed.

### Private transaction snapshot failure follow-up (2026-12-22)

- The isolated `tests/test_command_transaction_snapshot.py` run reported **26 passed, 2 failed**. Both failures were test-fixture drift, not production snapshot failures: the bounded index capture legitimately uses a 4,000,000-byte cap, and the race fixture passed the `run_hidden` wrapper's `max_output_bytes` argument to raw `subprocess.run`.
- Updated the test assertions to recognize the documented 4,000,000-byte cap while retaining the 8,000/64,000-byte caps and one 1,000,000-byte clone cap. Updated race injection to wrap the original `command_transactions.run_hidden` and use `subprocess.run` only for the separate Git mutation.
- Focused verification: `python -B -m pytest -n 0 -q tests/test_command_transaction_snapshot.py::test_private_snapshot_hashes_copy_without_second_destination_tree_scan tests/test_command_transaction_snapshot.py::test_private_snapshot_rejects_source_index_change_during_copy` passed **2/2 in 6.68s**. Full module was not rerun after these two fixture corrections; no claim that broader integration or the complete suite passes.
- No production code, service, model, reranker or preprocessing runtime changed. Documentation check: `python -B tools/check_docs.py` passed (134 maintained Markdown files, 0 errors).

### Private transaction snapshot complete module follow-up (2026-12-22)

- After the two fixture corrections, `python -B -m pytest -n 0 -q tests/test_command_transaction_snapshot.py` passed **28/28 in 85.21s**. This supersedes the earlier note that the full module had not yet been rerun.
- Coverage is local snapshot creation, staged Git object validation, source-index race rejection and destination verification with temporary repositories. It does not establish safety under concurrent production load or validate the complete repository suite.
- `python -B tools/check_docs.py` passed (134 maintained Markdown files, 0 errors); `git diff --check` reported no whitespace errors for the touched test and report files.

### Live RAG workspace list paging spot check (2026-12-22)

- `local_ai_rag(action="list", limit=2, offset=0)` returned `success=true`, `total=44`, two registered workspace metadata records; request `req_407bb4f86830`.
- `local_ai_rag(action="list", limit=2, offset=2)` returned `success=true`, same `total=44`, next two records; request `req_b36de58dd0cb`.
- This confirms two consecutive small live pages and metadata projection at observation time. It does not enumerate all 44 entries, establish snapshot consistency across a mutating inventory, or test retrieval relevance. No index, search, preprocessing, or model action ran.

### Test matrix deadline and async result/read-path spot check (2026-12-22)

- Live `local_ai_repo(action="test_matrix", root="C:\\Users\\Adam\\.local-ai-hub")` returned `success=true` but `scan_complete=false`, `scan_complete_within_scope=false`, `inventory_omissions_unknown=true`, `test_files_count=0`, warning `test_file_enumeration_deadline_exceeded` (request `req_2898162ac831`). The zero count is not evidence that the repository has no tests. No retry was issued.
- `local_ai_coord(action="task_list")` ended with `terminal=true`, `retryable=false`, `outcome_unknown=true` after transport failure (request `req_aa0e9a3b05c0`); the request was not repeated and no task state was changed.
- A separate bounded repository search request was rejected terminally because `top_k` is not an allowed `local_ai_repo` argument. After that explicit terminal rejection, one native test-path fallback identified the async reliability contract tests; the Hub request was not retried.
- `python -B -m pytest -n 0 -q tests/test_async_job_reliability_contract.py::test_async_job_status_maps_missing_and_expired_results tests/test_async_job_reliability_contract.py::test_async_job_inventory_http_action_forwards_root_and_filters` passed **3/3 in 1.50s** (one test is parametrized). This verifies fixture behavior for missing/expired result status and HTTP inventory root/filter forwarding; it does not verify a live job result, real expiry cleanup, cross-process recovery, or the remaining async action surface.
- No task store, service, inference, model, reranker or preprocessing runtime was mutated or started. Full current action/test inventory remains unknown because the live matrix scan did not complete. Documentation check: `python -B tools/check_docs.py` passed (134 maintained Markdown files, 0 errors).

### Async outcome and cancellation state module (2026-12-22)

- `python -B -m pytest -n 0 -q tests/test_async_job_outcomes.py` passed **36/36 in 9.34s**.
- The isolated module exercises durable unknown receipts across finalization/restart/readback, unsafe retry preservation, cancellation with uncertain cleanup, and distinctions between unstarted, queued and interrupted attempts using temporary managers and controlled failures.
- This is fixture evidence for local state semantics only. It does not prove live Hub execution, cross-process scheduler recovery, or behavior under real transport/process loss. No live job was submitted or replayed.
- `python -B tools/check_docs.py` passed (134 maintained Markdown files, 0 errors).

### Async durable-job reliability contract module (2026-12-22)

- `python -B -m pytest -n 0 -q tests/test_async_job_reliability_contract.py` passed **58/58 in 46.74s**.
- The isolated cohort covers retry/restart identity, no-replay guards, retryable versus known terminal failures, persisted dispatch timing, durable queue backpressure, scheduler admission outcomes, result artifact checks, status mapping and bounded worker behavior.
- This exercises temporary databases, controlled executors and mocked/loopback HTTP paths. Cross-process production scheduler behavior, live job completion after transport loss, and runtime model admission remain unverified. No model or service action ran.
- `python -B tools/check_docs.py` passed (134 maintained Markdown files, 0 errors).

### Async task bridge and ordered batch result module (2026-12-22)

- `python -B -m pytest -n 0 -q tests/test_async_jobs_tasks.py` passed **6/6 in 4.10s**.
- The two parametrized contract tests verify committed-success receipt requirements and persistence of ordered partial outcomes in a 16-item task batch.
- This confirms local adapter/state behavior with temporary durable state. It does not prove a live Hub batch, remote delivery, or model output quality. No live job was created.
- `python -B tools/check_docs.py` passed (134 maintained Markdown files, 0 errors).

### Scoped live test-matrix behavior (2026-12-22)

- Source review of `src/local_ai_hub/mcp_tools_repo.py` confirmed `test_matrix` forwards only `root` and optional `changed_paths`; no path glob, case page, or caller timeout control is exposed. Source code paths in `changed_paths` are not accepted as test files (`explicit_path_not_supported_test_file`, request `req_8019baca5cce`).
- A bounded call with three explicit async test paths returned all three file records (request `req_6f6802fa0e0b`). `tests/test_async_jobs_tasks.py` was reported complete with two detected cases. `tests/test_async_job_outcomes.py` and `tests/test_async_job_reliability_contract.py` each reported 16 detected cases with `cases_scan_complete=false`; the response also carried `test_case_result_limit_reached` and `test_case_scan_incomplete`. The scanner uses a Python function-name heuristic, so its counts are not pytest parameterized-case counts.
- The complete source-tree scan remains incomplete from `test_file_enumeration_deadline_exceeded` (request `req_2898162ac831`). No cap was raised and no retry of the full scan occurred. The three explicitly selected async modules were run directly and passed 36/36, 58/58, and 6/6 in their separate pytest runs; these test outputs provide complete runtime evidence for those selected modules, not for the wider repository.
- Documentation check: `python -B tools/check_docs.py` passed (134 maintained Markdown files, 0 errors).

### Live semantic-task argument probes (2026-12-22)

- A single `local_ai_status` read before semantic testing reported Hub 8.2.1 online, active model `mimo-v2.6:9b-q4_K_M`, `gpu_admission_state=available`, and `vram_pressure=moderate`. This was a point-in-time readiness result; it does not prove device placement.
- `local_ai_task(action="reason", task=...)` was rejected with terminal 400 because `reason` requires canonical input `problem`. No inference ran. Source `src/local_ai_hub/mcp_tools_task.py` confirms the requirement. The rejected action was not retried.
- `local_ai_task(action="assist", task=..., delivery="sync", ...)` was rejected with terminal 400 because `delivery` is not accepted for `assist`; the response required `purpose`, `task_kind`, and `text`. Source confirms synchronous supplied-text scope and those canonical fields, with synchronous delivery as the default. No inference ran and the rejected action was not retried.
- These are validation-contract observations only. They do not verify successful live `reason` or `assist` output, model quality, or GPU placement. No model, reranker, embedding or preprocessing workload was launched.
- `python -B tools/check_docs.py` passed (134 maintained Markdown files, 0 errors).

### Live explore route output-budget limit (2026-12-22)

- Readiness immediately before the probe reported selected model `mimo-v2.6:9b-q4_K_M` and GPU admission `available`, with moderate VRAM pressure. Actual device placement was not exposed.
- First `explore` request used a 32-token output ceiling. It returned `execution_budget_exceeded` for a 64-token input budget before sending anything (`request_not_sent=true`, `operation_not_started=true`, `model_calls=0`, request `req_fea41185153e`). A new request omitted that input cap while retaining one allowed model call.
- That request reached the selected model but failed with `model_output_truncated`, `stop_reason=length`, and `success=false` at 32 output tokens (`model_calls=1`, request `req_4a85dd6d0727`). A narrower exact-answer prompt at 64 output tokens also failed identically (`model_calls=1`, request `req_0b8f5ffd1d73`). No automatic retries occurred.
- The Hub `explore` route therefore executed, but did not return usable output under either bounded allowance, even for a trivial prompt. Raising the cap again was not attempted. This demonstrates output truncation in this route/model/configuration, not an answer-quality result or proof that all prompts fail. GPU placement remains unverified.
- No embedding, reranker, preprocessing, service restart or model provisioning ran. `python -B tools/check_docs.py` passed (134 maintained Markdown files, 0 errors).

### Assist backend exception-boundary cohort (2026-12-22)

- `python -B -m pytest -n 0 -q tests/test_assist_backend_exception_boundary.py` passed **4/4 in 0.64s**.
- Fixtures verify backend exceptions are bounded, cancellation remains distinct, unknown backend outcomes are not mislabeled as terminal or retryable, and error mapping stays explicit.
- This confirms local exception semantics only; it does not resolve the live assist/explore output projection or prove successful generated results. No live call ran in this test.
- `python -B tools/check_docs.py` passed (134 maintained Markdown files, 0 errors).
### Targeted failure-candidate triage (2026-12-22)

- Rechecked candidates from pytest's existing `--lf` cache; this cache is a candidate list, not a full-suite result. The observed cohort reduced from 47 failures to 39, then 33, then 20, then 7 as selected tests were rerun and stale fixtures/contracts were repaired. Final cache run: **1 passed, 3,375 deselected**. This does not supersede the recorded full-suite baseline of 98 failures and 2 errors.
- Fixed a real model-tier selection defect: `ModelExecutionPolicy.profile()` now uses mapped model tier only when the caller provides no explicit role or task strategy. The Ollama reload regression and new precedence test pass. The release runtime pin now satisfies the declared `watchdog>=7.1.1,<8` requirement.
- Updated stale test fixtures for bounded process runner seams, current profile serialization, preprocessing SQLite columns, scheduler route state, package console-script order, proxy runtime fields, and GPU reservation's observational status semantics. Targeted cohorts passed, including 5 model/release tests, 3 process-runner tests, 4 preprocessing scheduler tests, 3 scheduler cancellation tests, 14 affected-test/receipt/GPU-signal tests, and 7 reachability/proxy/stream/wheel/status tests across reruns.
- `python -B -m pyflakes src tools` passed after source changes. The installed app was not updated: `install.ps1` refuses this checkout's existing dirty state (1,149 modified paths and 459 untracked at the latest status read). Installed UI flows remain incomplete; no claim of end-to-end or visual acceptance is made.

### Supervisor hysteresis and live process provenance (2026-12-22)

- Strengthened `test_persistent_runtime_health_failure_recycles_exactly_once` so the failure sequence crosses the configured 0.5 second grace boundary at fake times 100.0 and 100.5, then separately checks the recycled child's startup health. The transient failure recovery and persistent failure tests passed **2/2**.
- Live read-only checks: `/health` returned Hub 8.2.1; `/api/status?scope=process` reported PID 2704; TCP listener 127.0.0.1:11435 is owned by PID 2704. That process runs from the checkout's `.venv` and checkout working directory; a fresh interpreter from the same venv resolves `local_ai_hub` to `src/local_ai_hub/__init__.py` at version 8.2.1. This verifies the active service launch path and current source resolution, not the in-memory contents of its already-running process.
- The checkout's preprocessing status was `running` at `diagnostics`; scheduler had 0 inflight and 0 queued, but `background_allowed=false`. I left the process running so the active preprocessing checkpoint is not interrupted. The edited source will require a safe supervised restart before its behavior is live. Installed visual UI flows remain unverified.

### Installed desktop diagnostics and client-integration read-only pass (2026-12-22)

- Native window inventory selected one running Local AI Hub desktop window at `bin/desktop/8.2.1/local-ai-hub-desktop.exe`. No app launch, service restart, settings save, install, removal or model load occurred.
- The Loaded models view showed `No models in memory` at observation time. This UI snapshot does not establish service-wide model state or reconcile earlier live inference observations.
- Diagnostics / Observability rendered `Status not verified`; `Check Hub status` was disabled. Active requests, queued jobs and running jobs all rendered `Unavailable`. Hub capabilities returned a response but showed **0 eligible, 0 conditional, 0 unavailable, 19 unknown**, with `Current task qualification evidence is missing or insufficient`. These screens do not provide operational proof for model task types or queue health.
- Client status workflow completed with `Succeeded`. Its redacted report detected `generic_mcp` and listed 12 client adapter entries, including Codex and OpenCode, with `instructions_integrated=true`. Separate Detect clients also succeeded but detected only `generic_mcp`; the broader status registry is not proof that each client is installed or active.
- Preview instruction install succeeded with `dry_run=true`, target `AGENTS.md`, `changed=false`; preview instruction removal succeeded with `dry_run=true`, target `AGENTS.md`, `changed=true`. Neither preview changed files. Preview client config succeeded for auto-detected `generic_mcp` but returned `configs={}`.
- Selecting Codex in the client dropdown could not be completed. The click/refresh outcome was uncertain; a fresh observation still showed `Auto-detect` and the option list open. No install or configuration write followed. Client-specific Codex preview remains unverified.
- The `Configured tool switches` disclosure click also returned an uncertain UI outcome; a fresh observation stayed on the same Hub capabilities page. No retry or mutation followed.
- This verifies the desktop navigation, client status, discovery, and preview workflows only. Observability status, actual per-client integration, client-specific configuration, install/removal application, physical model placement, and task qualification remain unverified. Documentation check: `python -B tools/check_docs.py` passed (134 maintained Markdown files, 0 errors).

### Desktop operation drawer follow-up (2026-12-22)

- Opening the desktop Operations drawer reported **4** retained activities: **3 completed**, **1 failed**, **0 running**, with **1 needs attention**. The failed item was titled `Overview` in a previous workspace; its `Result details` action did not open, and I did not retry or inspect prior-workspace data further.
- The drawer's close action also returned without closing it; a refreshed view still showed the panel. This leaves an observed UI close-control limitation, not evidence that background work is running. The activity panel remained at 0 running.
- Combined with the Observability view, the desktop can report Hub Online while status verification and workload counters stay unavailable; the current UI gives no basis to claim operational health. No service state changed.
- Documentation check: `python -B tools/check_docs.py` passed (134 maintained Markdown files, 0 errors).

### Operations drawer close observation correction (2026-12-22)

- The earlier accessibility snapshot after clicking `Close window` still listed the Operations child window, so the prior note incorrectly called close a UI limitation. A later screenshot showed the drawer closed, and a fresh accessibility snapshot contained no Operations child window. The close action worked; the intermediate accessibility tree was stale.
- The failed previous-workspace `Overview` result details still did not open. No retry or dismissal of prior-workspace data was performed.

### Observability refresh and direct scheduler views follow-up (2026-12-22)

- Re-entering Diagnostics / Observability after prior operations yielded `Hub responding`, `Latest snapshot`, and `No degraded dependencies reported`; the earlier `Status not verified` plus disabled check button was transitional during initial loading, not a persistent disabled-state defect.
- The refreshed summary marked Active requests `Stale. Last reported: 1`, while direct Active requests view returned `No active requests` and `Running now: 0`. Scheduler queue returned `Pending total 0`, `No queued scheduler jobs`; Scheduler running returned `No running scheduler jobs`. This is consistent with the summary explicitly marking its request count stale; direct views supplied the current point-in-time results.
- Async jobs view returned successfully and visually rendered four retained session results plus state/action/time filters. Results included a failed `Overview` item labelled previous repository scope. The accessibility snapshot hit a child limit (513 omitted children), so the async inventory was not exhaustively read; no previous-workspace result was opened or mutated.
- These are live desktop observations for this session only. They do not prove future workload state, job recovery under failure, or complete async inventory pagination.
- `python -B tools/check_docs.py` passed (134 maintained Markdown files, 0 errors).

### Live health counters and desktop view-finder follow-up (2026-12-22)

- After leaving the initial unverified state, Diagnostics / Observability returned `Hub responding`, `Latest snapshot`, and no degraded dependencies. The previous disabled Check Hub status control was transient while the first view loaded.
- Direct Active requests view returned `No active requests`, `Running now: 0`; Scheduler queue returned total 0 and no queued jobs; Scheduler running reported no running jobs. The Observability Active requests summary showed a stale previous count of 1, which it labelled `Stale`; direct view provided the current point-in-time count.
- Async jobs view loaded and showed four retained session results and filters. Accessibility extraction omitted 513 children, so full inventory and pagination remain unverified.
- The global `Find a view` shortcut opened its modal. Typing `Plan board` did not populate the focused field after one reobserved retry; the modal closed with Escape. A direct click on the off-screen Plan board navigation item did not complete, so Plan board remains untested. No navigation shortcut altered data.
- These live reads do not verify future health or full job inventory. Documentation check: `python -B tools/check_docs.py` passed (134 maintained Markdown files, 0 errors).

### Desktop view finder keyboard regression check (2026-12-22)

- Focused desktop tests passed: `cargo test --manifest-path desktop/Cargo.toml command_search` (**3 passed**) and `cargo test --manifest-path desktop/Cargo.toml section_finder` (**3 passed**).
- The command-search UI test opens the finder, types `project settings`, presses Enter, and confirms navigation to Project config with no Hub operation dispatched. Section finder tests cover filtering, clearing, and compact/long-section destinations.
- These are egui interaction tests against source. They do not reproduce the earlier live desktop observation where typing `Plan board` did not populate the focused global finder. Installed UI keyboard input and Plan board navigation remain unverified; no app or service state changed.

### Live request-trace pagination anomaly follow-up (2026-12-22)

- Installed Request traces view initially reported offset **0 / 6,016**, **100 loaded**, with Next trace page enabled. One click started a `Request traces — running` operation. After it completed, the view still reported offset **0**, **100 loaded**, and Next trace page enabled, while total changed to **943**. No second page click or duplicate request was sent.
- Source review of `desktop/src/views/requests.rs` shows the Next handler increments `trace_offset` by 100 before refresh; `desktop/src/main.rs` sends that value as `trace_page.args.offset`. Installed behavior did not visibly match the expected offset transition.
- This is a runtime pagination anomaly, not yet a localized source defect: the displayed total changed, and the installed desktop build is separate from the dirty source checkout. No source was changed based on this observation. Focused source regression coverage for trace-page offset dispatch is absent from the inspected test module.
- Trace row contents were not opened. A full history scan, backend database mutation, or another live page request was not performed. The runtime view alone does not establish whether the next-page request carried offset 100.
- Documentation check: `python -B tools/check_docs.py` passed (134 maintained Markdown files, 0 errors).
- Added a focused UI regression test in `desktop/src/views/requests_search_tests.rs`. It clicks Next with a 250-item fixture and verifies local offset advances to 100 and submitted `trace_page` deduplication key carries `"offset":100`.
- The first test run failed because the assertion expected a bare operation key; the implementation includes serialized arguments. After correcting that test expectation, the focused test passed (**1 passed, 1,342 filtered out**, 0.04 s test time; compile 13.13 s).
- This confirms source UI click-to-dispatch behavior in this checkout. It does not settle the earlier installed-build anomaly: installed build/source parity is unknown, and the live total changed from 6,016 to 943 during that interaction. No live retry, rebuild/install, or runtime service action was made. No production code change was indicated.
- Suite coordination follow-up: the available shell session for prior command 52975 exited with code 0 and no captured output. At the subsequent process check, PID 9748 was absent; one separate `local-ai-hub-desktop` process remained. I did not stop it. The suite's final test count/result is unavailable from this session and is not claimed as passed. My own focused test/build process has exited; I launched no inference/model process.

### Live Plan board filters and all-column navigation (2026-12-22)

- Opened Plan board from the global view finder and confirmed it loaded **186/186** tasks. Status totals matched the loaded count: **46 in progress + 14 blocked + 125 completed + 1 cancelled = 186**.
- Clicked Next columns; the board moved from columns **1–3 of 4** to **4–4 of 4**, showing the single Cancelled task. Next columns was disabled on the last page.
- Tested status filters: Open showed **60** tasks (46 in progress + 14 blocked), Blocked showed **14**, Completed showed **125**; Clear filters restored **186** and the default three-column page. These were view-only actions; no task state was edited.
- The board displays **0 verified**. Completed cards are explicitly labelled **Marked complete · unverified**; the UI's completed status does not establish that the work passed its acceptance criteria. Counts and contents are live state at observation time, not a durable snapshot or correctness audit of each task.

### Live Async jobs inventory pagination follow-up (2026-12-22)

- Opened Async jobs through the global view finder. The retained-result summary showed **4** entries: Overview failed, Projects succeeded, Active requests succeeded, Projects succeeded. These are retained summaries from prior views/repository scopes; they are not a complete job inventory.
- The inventory section identifies scope as `C:\Users\Adam\.local-ai-hub`, has state/action/time filters, and showed **50** items on the current page. Next page was enabled. Clicking it enabled First page and Previous page, confirming a second inventory page. I did not traverse or enumerate every item/page.
- On page one, visible entries included a `Review changes` job with **Outcome unknown**, 0%, and an `Error recorded` attempt, plus a separate failed `Review changes` job. Page two also showed an `Outcome unknown` `Review changes` item. I did not open details, retry, resubmit, or cancel any job.
- This confirms inventory paging and visible status rendering only. Total retained inventory size, all job details, and final outcomes for `Outcome unknown` entries remain unverified. The page labels are point-in-time live state.

### Live Plan board and finder keyboard path (2026-12-22)

- In the running Local AI Hub desktop window, Ctrl+K opened `Find a view`; the focused field accepted a single `p` sent with a key press. The Computer Use `typeText("Plan board")` call did not change the field. Accessibility `setValue` populated the query, and selecting `Work / Plan board` navigated to the installed page. This separates the CUA text-entry behavior from an application keyboard defect; multi-character physical keyboard input remains unverified.
- The Plan board first showed its normal loading state, then rendered **186/186** tasks: **46 in progress, 14 blocked, 125 completed, 1 cancelled**, with **0 verified**. The page and counts were visibly present in the native window. No task, plan, or service data was edited.
- A later CUA batched-input call timed out and reset its session. Reacquisition showed the desktop on Tasks with 25 rows loaded. No conclusions were drawn from the timed-out input sequence.

### Ollama `/api/tags` metadata identity source audit (2026-12-22)

- Source confirms a snapshot-mixing risk. `tags_response` reads name/size/context from `model_listing_inventory()` and then fetches each digest separately with `model_listing_digest(name)`. The `_reported_digest(row)` helper is not used.
- `OllamaRuntime.installed_models()` derives details and digests from one `/api/tags` response but stores them in separate mutable cache keys. `model_listing_inventory()` calls `installed_models()` before `model_listing_details()` calls it again, and the digest accessor reads the current digest cache. A concurrent refresh can therefore pair detail rows and digests from different snapshots.
- `TieredOllamaRuntime.model_listing_inventory()` selects the runtime for a row and includes `tier`; `model_listing_digest()` independently selects a runtime again. The compatibility projection ignores the row tier, so a concurrent tier-selection change can pair the row with another runtime's digest.
- Current compatibility behavior leaves top-level `complete=true` when a row has `digest=null` and `identity_available=false`; the existing unit test explicitly encodes that behavior. The user-requested contract needs an atomic row carrying native digest and a completeness signal that cannot imply identity certainty when the row's identity is unknown. No source or test was changed in this read-only audit, and no broad suite or model qualification gate was run.
- The bounded semantic review returned `usable_advisory` with `admission_state=degraded` and no findings. This is advisory only; the source observations above are the evidence.
- Applied the `Failed` inventory filter on the second-page view; it returned **48** items and disabled both previous/next paging controls. The filter menu exposed Queued, Running, Completed, Failed, Cancelled, Expired, and Outcome unknown.
- Clicked Reset filters once. The UI immediately returned filter controls to All states, but the follow-up Async jobs request was still marked running in the captured state. I did not poll or repeat it; completion of the reset request and the restored inventory contents are unverified.

### Ollama model-list identity snapshot repair (2026-12-22)

- Added a focused regression fixture where the atomic inventory row reported digest `b…` while the independent digest accessor reported `a…`. Before the fix, `/api/tags` projection returned the mismatched `a…` digest; the test failed with that exact difference.
- Fixed the projection to use digest identity from the inventory row. An explicit missing/invalid row digest remains unknown; when a runtime supplies an atomic inventory but omits digest, the projection no longer makes a second runtime/cache selection. `OllamaRuntime` now carries a normalized digest (or explicit `null`) in the same `/api/tags` inventory detail row; tiered inventory preserves that row field.
- Updated focused fixtures for known, unknown, and legacy details-only inventories. `python -B -m pytest -q tests/unit/test_http_ollama_compat.py tests/test_http_models_get_t18.py` passed (**29 passed**, 2.65 s).
- This verifies the response projection and cache-to-row contract with synthetic fixtures. It does not prove a live Ollama `/api/tags` response or model placement, and no inference, embedding, reranker, preprocessing, install, or runtime configuration action was performed.

### Ollama identity contract follow-up after current working-tree update (2026-12-22)

- Current source has changed since the preceding source-only audit. `OllamaRuntime.installed_models()` now adds the normalized digest to each `model_listing_details` row from the same `/api/tags` response. `tags_response()` prefers digest from an inventory row and suppresses a separate digest read when `model_listing_inventory()` exists. The new focused tests cover row preference and keeping an explicitly missing atomic-row digest null.
- Historical finding from the earlier read-only pass: this contract had separate digest lookup and incomplete identity reporting gaps. The focused fix and validation are recorded below under `Ollama /api/tags row identity closure (2026-12-22)`; the historical finding is superseded for the current source snapshot.

### Public surface audit disposition repair (2026-12-22)

- A focused `tests/test_surface_audit_policy.py` run exposed three unclassified public operations: `GET /api/ps`, `GET /api/tags`, and `POST /api/show`. Source route contracts and `docs/HTTP_API.md` confirm these are installed/resident model status and native-detail reads, with `status.read` authorization for operator routes.
- Added retained audit dispositions that distinguish installed inventory from resident inventory, preserve unknown identity/placement, and describe native-detail errors without implying inference or qualification.
- `python -B -m pytest -n 0 -q tests/test_surface_audit_policy.py::test_current_surface_has_no_missing_or_stale_audit_disposition` passed (**1 passed**, 5.20 s). `python -B tools/audit_agent_surface.py` returned `success: true`, `errors: []`. The full surface-audit module had **76 passed, 1 failed** before the disposition update; the single failed case is the one rerun above. No service or model was used.
- Re-ran the complete `tests/test_surface_audit_policy.py` module against the current worktree after the disposition update and concurrent test-file edits: **77 passed in 13.75 s**. This supersedes the earlier 76/1 run; the audit-surface gap is closed for this source snapshot.
- `tests/test_installed_discovery_contract.py` passed **23/23 in 6.88 s**; `tests/test_mcp_execution_budget_contract.py` passed **81/81 in 5.04 s**. The first stale cache node (`test_qualified_bounded_work_is_discoverable_from_current_route`) does not exist in current source; current bounded-work discovery test passed directly.
- The current `lastfailed` cache also contains `tests/test_agent_state_migration_incidents.py`, which is absent from the checkout; similarly named current modules are `test_agent_state_migration_records.py`, `test_agent_state_migrations_root.py`, `test_agent_state_migrations.py`, and `test_t05_agent_state_migrations.py`. The cache therefore cannot stand in for the unavailable historical full-suite failure list.

### `test_matrix` source-bound limit confirmation (2026-12-22)

- Source review confirms the live complete-scan warning is an explicit 5-second inventory deadline, with a 2,000-entry cap and bounded 40-file/2 MB selection. The per-file Python case-name heuristic stops after its 16th observed function and marks `cases_scan_complete=false`; it does not count pytest parameter expansions. These limits prevent a partial scan from masquerading as complete.
- `python -B -m pytest -n 0 -q tests/unit/test_test_matrix_validation.py tests/test_deterministic_test_paths.py` passed **44/44 in 2.08 s**. Fixtures cover traversal/regular-file validation, enumeration deadlines, per-file scan incompleteness, result caps, and deterministic worker ordering.
- No live `test_matrix` retry was made. The observed root-wide timeout remains a real runtime limit; explicit-file source evidence does not establish a full repository inventory.

### Ollama `/api/tags` row identity closure (2026-12-22)

- `tags_response()` now trusts digest only when carried by the same inventory row. Separate `model_listing_digest(name)` fallback is removed, including for detail-only runtimes. Missing/invalid digest or malformed row makes top-level `complete=false`; digest remains null and `identity_available=false`.
- The tiered identity fixture now returns per-runtime inventory rows with digests and asserts the resulting row keeps digest from the runtime selected for that model. Snapshot tests assert row digest wins over a conflicting separate accessor and explicit null stays null/incomplete.
- Focused validation passed: `python -B -m pytest -n 0 -q tests/unit/test_http_ollama_compat.py tests/test_http_models_get_t18.py tests/test_tiered_model_identity.py -k "tags or model_listing_inventory or installed_model_inventory_caches_all_listing_digests or model_listing_and_digest_follow_the_selected_tier"` (**10 passed, 29 deselected**). No broad suite or model qualification ran.
- This verifies current checkout source only. The installed 8.2.1 service/desktop has not been restarted or updated; preprocessing remains active and installer still rejects the dirty checkout.
- `python -B -m pytest -n 0 -q tests/test_http_models_management.py` passed **4/4 in 1.00 s**. Mocked provider requests verified `/api/tags` + `/api/ps` endpoint selection and model-delete admission: resident models are denied, and only an exact verified nonresident model reaches the mocked delete call after the resource guard. This proves route/guard behavior under fixtures, not a live Ollama provider.

### Ollama HTTP-attempt telemetry retry fixture (2026-12-22)

- Ran only `tests/unit/test_telemetry_model_attempts.py::test_ollama_attempt_telemetry_records_failed_request_then_retry_success`: **1 passed in 0.83 s**. The fixture injects an HTTP 500 response then an in-memory successful stream; `urlopen`, transport admission and device selection are mocked, so no provider or model was contacted.
- The test confirms attempt callbacks distinguish the failed dispatch from the successful retry. Other tests in the module include auxiliary embedding/reranker fixtures and were not run under the current exclusion.

### Agent OS migration isolated state cohorts (2026-12-22)

- `python -B -m pytest -n 0 -q tests/test_agent_state_migrations.py` passed **5/5 in 1.52 s**. Its migration and fail-closed fixtures use temporary repositories/databases.
- `python -B -m pytest -n 0 -q tests/test_agent_state_migrations_root.py` passed **19/19 in 46.99 s**, including idempotence, interruption/restart, invalid ledger entries, corrupt-state preservation, and safe-history revalidation. The tests operate on `tmp_path` fixtures; no live Agent OS state or repository database was migrated.
- The absent stale cache node `tests/test_agent_state_migration_incidents.py` is not counted as current test coverage; these results cover only the two actual modules above.
- Four canonical-record migration cases passed **4/4 in 8.19 s**: task, memory, incident, and rebuild in isolated clone/worktree fixtures (`tests/test_agent_state_migration_records.py`). These verify migration publication and projection rebuild with temporary Git roots, not a cutover of live Agent OS records.
- Complete `tests/test_agent_state_migration_records.py` passed **38/38 in 64.96 s** (single process). This supersedes the earlier selected 4/4 cases and covers canonical task/memory/incident publication, clone/worktree rebuild, bootstrap identity, concurrent update serialization, interrupted-batch recovery, source-change fencing, blocked-task resume, bounded legacy inputs, and release cutover against temporary roots.

### Scheduler cancellation and dispatch cutoff fixtures (2026-12-22)

- `python -B -m pytest -n 0 -q tests/test_t12_scheduler_cancel_result.py` passed **3/3 in 0.23 s**. Local fixtures verify cancelled model switches clear stale active-model state and stopped/timed-out dispatched jobs do not invoke execution and release their exact synthetic capacity lease.
- The module constructs an `AffinityScheduler` in memory and injects its lease-release method; it does not connect to a live scheduler, reserve GPU capacity, or run inference. This verifies source behavior under controlled fixtures only.
- Four threaded scheduler lifecycle cases from `tests/test_t12_scheduler_scenarios.py` passed **4/4 in 0.66 s**: closing signals cancellation to a running fixture worker, the caller deadline bounds a blocked preemption hook, active cancellation retains worker admission until the child exits, and a cancelled dispatched job never starts its callback. These instantiate test-local schedulers and synthetic runtime data; no installed Hub service, model, or GPU reservation was exercised.
- Complete `tests/test_t12_scheduler_scenarios.py` passed **24/24 in 7.15 s**. This supersedes the earlier selected 4/4 subset. The module verifies admission estimates, post-unload checks, observed versus unobserved VRAM accounting, scenario receipt validation, cancellation, deadline and worker-capacity behavior through fixture runtimes; no live Hub scheduler or physical GPU was used.

### Async Jobs reset source and test coverage gap (2026-12-22)

- Current `desktop/src/main.rs::reset_async_job_filters` clears state/action/since filters, sets offset 0 and limit 50, and restores `created_at` descending. It does not clear the selected repository.
- The inspected `desktop/src/tests.rs` covers Async Jobs request serialization and requires a selected repository before refresh. A separate `reset_scope` test checks only state/action/offset clearing. The inspected `requests_search_tests.rs` reset-button visibility cases apply to Request history, not Async Jobs. No direct test of all Async Jobs reset defaults was found in these test files; runtime behavior remains unverified.
- Targeted Rust validation is deferred while existing Cargo work runs: Hub `route_action_sweep -- --ignored` PID 46280 remained live on a follow-up poll 10 seconds after discovery; other Cargo/rustc processes were also active. No process was stopped, and no new build was started. The previously observed live Async Jobs reset request was not polled or repeated.

### Async Jobs reset regression added; execution pending (2026-12-22)

- Added `async_job_filter_reset_restores_inventory_defaults_and_keeps_repository` in `desktop/src/tests.rs`. It exercises the real `reset_async_job_filters` method and asserts all seven defaults plus retained repository scope.
- `git diff --check -- desktop/src/tests.rs` passed. The focused Cargo test has **not run**: the separate DRD-OS Cargo build still has active `rustc`/`cargo` processes. This is source/test coverage added, not a passing receipt.
- Hub `review_diff` accepted the scoped review asynchronously as queued (`job_id=271627515a1d4c4dace386c484b15857`). No result was polled or claimed; manual source/diff review remains the only review evidence so far.

### AsyncJobManager inventory API fixtures (2026-12-22)

- `python -B -m pytest -n 0 -q tests/test_async_jobs.py::test_async_job_inventory_is_root_scoped_paginated_and_metadata_only` passed **1/1 in 0.87 s**. Temporary SQLite fixture verified root isolation, cursor pagination, state/action/period filters, progress/error metadata, and omission of payload/result bodies. It also checked disabled inventory reads existing rows without accepting new work.
- `python -B -m pytest -n 0 -q tests/test_async_jobs.py::test_async_job_inventory_rejects_unscoped_or_unbounded_filters` passed **1/1 in 0.42 s**. Temporary manager rejected relative root, unknown state/action, boolean numeric bounds, and an injected sort expression.
- Both tests use a fixture manager, fake scheduler and in-memory executor. They prove manager behavior for these cases, not cross-process persistence/recovery, a live service, or provider execution. No defect reproduced.
- `python -B -m pytest -n 0 -q tests/test_async_jobs.py::test_pending_result_directs_callers_to_wait` passed **1/1 in 0.84 s**. A delayed fixture `rag_index` job returns `in_progress=true`, `waiting=true`, `retryable=false`, `terminal=false`, and `next_action=wait`; the manager closes before the delayed worker dispatch. This validates the public result contract, not execution or completion of a RAG index job.
- `python -B -m pytest -n 0 -q tests/test_async_jobs.py::test_async_job_retry_requires_known_safe_review_failure_and_deduplicates` passed **1/1 in 1.03 s**. Temporary SQLite fixture admitted a retry only after a stored known safe scheduler-full review failure; repeated retry reused the first new job and retained the original task payload with a fresh request ID. Delayed fake dispatch; no model or external scheduler.
- `python -B -m pytest -n 0 -q tests/test_async_jobs.py::test_async_job_retry_rejects_unknown_unsafe_and_cross_root` passed **1/1 in 0.78 s**. Temporary SQLite fixture rejected retry of `outcome_unknown`, a failure marked not safe, and an otherwise safe failure from a different root; job count remained unchanged. No external scheduler or worker ran.
- At the latest process check, a separate `cargo test --manifest-path desktop/Cargo.toml` process tree (PIDs 3360/10504) was also active alongside DRD-OS compilation. Its filter and result were not visible in the command line; I did not stop it, attach to its output, or start another desktop build. The reset regression remains unexecuted.
- `python -B -m pytest -n 0 -q tests/test_async_jobs.py::test_async_submit_rejects_unavailable_or_malformed_resource_telemetry` passed **4/4 in 0.81 s**. Fake scheduler telemetry cases verified unavailable telemetry stays degraded/non-retryable and malformed or unknown resource facts reject admission without enqueueing. No GPU or provider was queried.
- `python -B -m pytest -n 0 -q tests/test_async_jobs.py::test_tick_recovers_legacy_cancelled_job_without_waiting_for_original_lease` passed **1/1 in 1.46 s**. A temporary manager starts with a persisted running job already cancelled and an unexpired lease; `tick()` retains uncertainty as `outcome_unknown` instead of starting another attempt. Fixture-only; no child worker or model ran.
- `python -B -m pytest -n 0 -q tests/test_async_jobs.py::test_recovery_requeues_persisted_job_once` passed **1/1 in 0.96 s**. A temporary SQLite manager recovered one persisted running job, completed it with an in-memory executor, preserved its supplied request ID exactly once, and did not enqueue model-scheduler work. This proves one-process fixture recovery, not crash-safe multi-process recovery or provider execution.
- `python -B -m pytest -n 0 -q tests/test_async_jobs.py::test_recovery_keeps_unkeyed_running_job_outcome_unknown` passed **1/1 in 0.38 s**. Recovery left a persisted running job without a request ID as terminal `outcome_unknown`, `retryable=false`, and made zero dispatch calls. Temporary SQLite only; no provider work executed.
- `python -B -m pytest -n 0 -q tests/test_async_jobs.py::test_mcp_retry_reaches_http_handler_and_durable_manager` passed **1/1 in 5.01 s**. The test drives the exposed MCP retry route through a monkeypatched client and real HTTP handler validation into a temporary AsyncJobManager; it verifies a retry record is created from the known safe failure. Client/server state and executor are fixture-backed; no live Hub or provider call.
- `python -B -m pytest -n 0 -q tests/test_async_jobs.py::test_review_diff_is_supported_as_async_job` passed **1/1 in 0.79 s**. The fixture manager accepts the `review_diff` action for durable async submission. It verifies admission only; no review computation or model ran.
- `python -B -m pytest -n 0 -q tests/test_async_jobs.py::test_success_finalization_uses_bounded_write_transaction` passed **1/1 in 0.80 s**. A fixture job completed with an in-memory executor; the test observed finalization use the configured 2-second bounded SQLite write transaction. No provider or live database.
- `python -B -m pytest -n 0 -q tests/test_async_jobs.py::test_failed_task_callback_runs_outside_async_job_write_lock` passed **1/1 in 1.14 s**. A fake task-store callback acquired a separate SQLite `BEGIN IMMEDIATE` while failure finalization ran, confirming the callback executes after releasing the manager write lock. Temporary database and fake executor only.
- `python -B -m pytest -n 0 -q tests/test_async_jobs.py::test_close_handles_running_pooled_dispatcher_without_losing_cleanup_state` passed **1/1 in 2.29 s**. A synthetic running `Future` caused close to report `cleanup_unconfirmed` and preserve cancelled state; after fixture completion, a second close confirmed cleanup. No real pool/provider.
- `python -B -m pytest -n 0 -q tests/test_async_jobs.py::test_concurrent_nested_async_submissions_share_execution_budget_capacity` passed **1/1 in 0.54 s**. Two concurrent child submissions shared a parent execution budget of one model call: exactly one was accepted, one returned `execution_budget_exceeded`, and parent usage was one. Threads and manager were fixture-backed; no model executed.
- `python -B -m pytest -n 0 -q tests/test_async_jobs.py::test_nested_async_handoff_persists_remaining_child_allowance` passed **1/1 in 1.72 s**. A fake parent executor handed off one child under the remaining execution allowance; persisted parent/child budget records retained the expected usage, limits and parent ID. No model execution.
- `python -B -m pytest -n 0 -q tests/test_async_jobs.py::test_nested_async_submission_insert_failure_rolls_back_parent_reservation` passed **1/1 in 0.87 s**. A temporary SQLite trigger forced child insert failure; the parent reservation rolled back, budget snapshots remained unchanged and no child row was created.
- `python -B -m pytest -n 0 -q tests/test_async_jobs.py::test_async_execution_does_not_consume_model_scheduler_slot` passed **1/1 in 0.88 s**. A fixture async job reached `done` while the synthetic model scheduler recorded zero calls, confirming job orchestration does not take a model scheduler slot. This does not measure live concurrency or GPU placement.
- `python -B -m pytest -n 0 -q tests/test_async_jobs.py::test_submit_returns_before_slow_async_execution` passed **1/1 in 0.85 s**. A fixture executor blocked on an event while submission returned under three seconds; the test released the worker before manager cleanup. This measures local async handoff only, not service latency.
- `python -B -m pytest -n 0 -q tests/test_async_jobs.py::test_success_finalization_checks_artifact_outside_async_job_write_lock` passed **1/1 in 2.99 s**. During a fixture success completion, the artifact-availability check obtained a separate SQLite `BEGIN IMMEDIATE`, confirming the external artifact read occurs outside the manager writer lock. Temporary database and fixture artifact store only.
- `cargo test --manifest-path desktop/Cargo.toml --locked --offline async_job_filter_reset_restores_inventory_defaults_and_keeps_repository` passed **1/1** (1,343 filtered out). It exercised the reset method directly: all seven filters returned to defaults and the selected repository remained unchanged. This is native source coverage; the installed desktop click-to-refresh flow remains unverified.
### Async Jobs reset button interaction regression added; execution pending (2026-12-22)

- Added `async_job_reset_button_restores_defaults_and_refreshes_first_page` to `desktop/src/views/requests.rs`. It clicks the rendered Reset filters button through egui/AccessKit, checks all reset defaults and preserved root, then checks the dispatched inventory request/key uses offset 0 and limit 50.
- `git diff --check` passed for the touched test/source and report paths. The UI interaction test has **not run** yet; it is source coverage only until the targeted Cargo test completes. Installed desktop behavior remains separate.
- `cargo test --manifest-path desktop/Cargo.toml --locked --offline async_job_reset_button_restores_defaults_and_refreshes_first_page` passed **1/1** (1,344 filtered out). Actual egui pointer input clicked Reset filters; all seven fields reset, root remained selected, and the dispatched read key matched the default inventory request at offset 0/limit 50. This validates current source UI harness, not the installed desktop binary or a live Hub refresh.
### Complete AsyncJobManager unit module (2026-12-22)

- `python -B -m pytest -n 0 -q tests/test_async_jobs.py` passed **122/122 in 20.42 s** (96 test functions including parametrized cases). This supersedes the earlier selected-case records as module-wide source evidence. Manager cases use temporary state and fixture executors/schedulers; the MCP/HTTP integration case monkeypatches the client/handler route. No external provider/model request was made.
- This cohort covers AsyncJobManager enqueue/status/result/inventory, retries, recovery, cancellation/cleanup, write transactions, nested budget propagation and admission. It does not prove live service behavior, cross-process crash recovery, or model/GPU execution.
### Complete Requests desktop view fixture cohort (2026-12-22)

- `cargo test --manifest-path desktop/Cargo.toml --locked --offline views::requests` passed **57/57** (1,288 filtered out). Current source cohort covers request history filters, trace paging, safe retained results, Async Jobs error refresh, and localized/accessibility paths; it includes the new reset-button click/refresh test.
- Egui/source harness only. Installed desktop rendering and the prior live trace offset anomaly remain unverified; the cohort proves the source UI dispatches the expected request contract, not that the installed adapter/backend applied it.

## Update — 2026-12-23 focused RAG and trace-page checks

- One live Local AI Hub 8.2.1 readiness read returned `hub_online=true`, Ollama online, `active_model=null`, `degraded=false`, and `vram_pressure=unknown`. This confirms service reachability only; it gives no inference or device-placement evidence.
- Two attempted live RAG probes were rejected at the MCP action-argument boundary with terminal, non-retryable HTTP 400 responses before invoking RAG: `search` rejected the irrelevant `limit` argument, and `list` rejected the irrelevant `root` argument. These probes did not test retrieval or workspace listing. The practical limitation observed is that the shared tool signature exposes arguments that are invalid for some actions; callers must follow each action's allowed-argument set.
- Focused local contracts: `python -m pytest -q -n 0 tests/test_mcp_rag_ingest_contract.py tests/test_debug_trace_search_paging.py` — **13 passed** in 4.69s. These use local fixtures/mocks and validate RAG MCP contracts plus trace-query scope/paging; they do not prove live RAG retrieval or installed desktop pagination.
- The trace-page offset mismatch observed earlier in the installed desktop remains unresolved. Source inspection confirms the desktop dispatch includes the offset in `/api/debug-traces` and the API applies SQLite `LIMIT/OFFSET`; the focused tests pass, so the remaining discrepancy is specific to the installed UI/service path and was not reproduced in this source-only run.

## Update — 2026-12-23 read-only coordination and artifact probes

- Live `local_ai_coord(action="client_status")` succeeded. The connected adapter reported `generic_mcp` / `Generic MCP Client`, `mcp_surface=stdio`, `instructions_integrated=true`, and `support_level=advisory`; it has no goal-system, hook, or token-tracking support. This is the adapter's self-report, not proof that its instructions were followed by every client.
- Live `local_ai_artifact(action="source")` returned the requested single source line with `complete=true`, `truncated=false`, and SHA-256 `6b0e35330134b29ef3c94b60eda9a64282c1bed9708308eefd2208cfb1f58bbd`. A longer range was returned in partial byte slices; the action supplied continuation offsets for most slices. Small exact ranges are the reliable retrieval unit under the response budget.
- Checked the previously reported full-suite PID 9748 with `Get-Process`: it is not running. No suite was started or stopped in this turn.

## Update — 2026-12-23 source paging contract and GPU status boundary

- `python -B -m pytest -q -n 0 tests/unit/test_source_slice_mcp_contract.py` passed **19**, with **1 skipped** because Windows symlink creation is not permitted. This covers source bounds, hash fencing, byte paging and response-budget trimming in fixtures.
- The live source range was assembled through successive byte offsets with the same file SHA. Its final offset returned `next_offset=null` but retained `complete=false`/`truncated=true`; the implementation marks nonzero-offset pages as truncated because they omit the earlier bytes. The continuation cursor is the usable end-of-range signal. This is ambiguous for clients reading only the last page, so no change was made without a clearer public contract; source paging itself worked.
- A live `gpu_reservation_status` probe was rejected before execution because the supplied `root` argument is not valid for that action. It provides no reservation evidence. Current live placement and reservation state therefore remain unknown; no retry or scheduler inference was made.

## Update — 2026-12-23 artifact metadata type error fix

- Live artifact metadata listing succeeded and returned five entries, but the page was truncated, so it was not treated as a complete inventory. A metadata-only binary `get` for one listed text `async-job` artifact returned terminal `artifact integrity check failed`. The listed entry had an empty MIME type; this was a type mismatch, not evidence that stored bytes were corrupt.
- Added `test_binary_metadata_reports_text_artifact_as_non_binary`; it failed before the fix because `ArtifactStore.get_binary_metadata()` classified a text artifact as an integrity failure. The implementation now returns `artifact is not binary` for records without a binary blob/MIME/encoding, matching `get_binary()`.
- `python -B -m pytest -q -n 0 tests/test_vision_artifacts.py` passed **35/35 in 13.15 s** after the fix. This exercises the source store and a temporary HTTP service, not the already-running installed Hub. No installation or service restart was performed.
- The two touched source/test files already had unrelated dirty changes before this patch; those edits remain intact. No files were staged or committed.

## Update — 2026-12-23 artifact wire and slice follow-up

- Rechecked the touched files; both source and test modules were already dirty from earlier work, and the evidence report remains untracked. No unrelated edits were overwritten or staged.
- `python -B -m pytest -q -n 0 tests/unit/test_artifact_wire_inputs.py tests/unit/test_artifact_multi_slice.py tests/test_artifact_json_pagination_contract.py` passed **38/38 in 8.11 s**. This extends the metadata-type fix's coverage with HTTP wire validation, multi-slice behavior and JSON artifact pagination fixtures; it does not exercise the installed artifact service.

## Update — 2026-12-23 live GPU reservation route discrepancy

- Read-only `python tools/hubctl.py service-status --ports --json` reported the service `running`, `hub_ready=true`, `status_stale=false`, `last_error=""`, and identified the supervisor and Hub processes under this checkout's `.venv`. No process was restarted.
- After the MCP `gpu_reservation_status` call was rejected for an invalid extra `root` argument, the single permitted native fallback POST to `http://127.0.0.1:11436/api/gpu-reservation` with `{"action":"status"}` returned HTTP 404. No repeated request was made.
- Current source registers `POST /api/gpu-reservation` and dispatches status to `scheduler.gpu_reservation_operation(action="status")`. `python -B -m pytest -q -n 0 tests/unit/test_gpu_reservation_status_snapshot.py tests/test_gpu_reservation_diagnostics.py` passed **15/15 in 1.03 s**. These are source/unit fixtures and do not resolve why the live endpoint returned 404.
- Live GPU reservation state and physical device use remain unknown. The source/runtime route discrepancy is documented and unresolved; no restart, reservation release, or GPU inference was attempted.

## Update — 2026-12-23 live readiness and route age clarification

- Fresh live status returned Hub 8.2.1 online, Ollama online, `active_model=null`, hardware profile `high`, `gpu_admission_state=background_lease`, and `vram_pressure=nominal`. Advertised capability entries remained grey while `operational_state=available`; this does not prove model quality or device placement. The status envelope was truncated, so the omitted capabilities were not inferred.
- The service supervisor's reported Hub start time was `2026-12-22T10:50:43Z`; current source files `src/local_ai_hub/http_route_registry.py` and `src/local_ai_hub/http_routes_post.py` have later modification times (`18:41Z` and `19:07Z`). This supports a stale-loaded-runtime explanation for the source/live GPU-route discrepancy but does not prove its exact cause. No restart or install was attempted.

## Correction — 2026-12-23 API port and installed trace paging

- The earlier 404 probes sent to port 11436 were aimed at the supervisor listener, not the Hub HTTP API. `Get-NetTCPConnection` showed port 11436 owned by supervisor PID 18396 and Hub API port 11435 owned by PID 2704. `GET http://127.0.0.1:11435/health` returned Hub 8.2.1 online. Therefore the earlier GPU-route 404 does **not** show that the live Hub lacks `/api/gpu-reservation`; the live GPU status remains untested. This correction supersedes the earlier route-absence interpretation.
- On the correct Hub port, direct read-only trace paging returned 100 records at offset 0 and 100 at offset 100, both successful, with zero overlapping trace IDs (total reported 6000).
- In the installed Local AI Hub desktop 8.2.1, the Requests → Request traces view initially showed `Offset 0 / 6002` and 100 loaded. After clicking `Next trace page`, it still showed `Offset 0 / 1606` and the same first trace ID. The changed total means the two desktop responses were not a stable paging snapshot; the offset nevertheless did not visibly advance.
- The installed desktop executable mtime is `2026-12-22T20:07:30Z`, while current `desktop/src/views/requests.rs` mtime is `2026-12-22T20:49:14Z`. The observed UI is older than the current source, so it does not establish a defect in the current checkout. The current targeted Rust regression was not rerun because other Cargo/rustc processes were already active. The app was returned to the original Endpoint analytics view with its `/api/ps` filter intact.

## Update — 2026-12-23 corrected-port live API and desktop interaction

- On the confirmed Hub HTTP port 11435, `GET /api/debug-traces?limit=100&offset=0` and the page at offset 100 both succeeded with 100 records; total was 6000 and trace IDs did not overlap. This is live backend paging evidence.
- A live installed-desktop click on `Next trace page` did not advance the rendered offset: after the click, accessibility reported `Offset 0 / 1606` and the same first trace ID. Its pre-click snapshot showed `Offset 0 / 6002`, so the changing totals mean this was not a stable snapshot comparison. The view was returned to the original Endpoint analytics screen and `/api/ps` filter.
- Read-only `GET /api/rag/workspaces?limit=50&offset=0` on port 11435 succeeded and returned a `workspaces` array of 43 entries with `total=43`. The earlier projection attempt looked for `items` instead of `workspaces`; it is not evidence about page length or duplicate IDs.
- Two Cargo processes (PIDs 39500 and 48220) were still running at the last process check. No further Cargo test was started, and neither process was touched.

## Correction — 2026-12-23 GPU reservation status on the Hub port

- After confirming the HTTP API is on port 11435, the native read-only `POST /api/gpu-reservation` status fallback succeeded. It reported `state=active` and included the record-specific keys `generation`, `owner`, `created_at`, and `expires_at`; the live status therefore had a reservation record. The summary intentionally omitted owner/generation values, and the expiry boolean value was not captured.
- This supersedes the earlier statement that reservation state was unknown due to the port-11436 404. Reservation presence is now observed; physical GPU/NPU execution and active inference remain unverified.

## Update — 2026-12-23 built-in doctor diagnostic

- `python tools/doctor.py --json` completed in 8.3 s as a read-only diagnostic (the Hub client is constructed with `auto_start=false`). Redacted summary: version 8.2.1, Hub online, Ollama online, no active model, seven MCP tool families found in the checkout, four of four orchestrator skill paths present, and one warning. Warning text was not retained in the bounded summary, so no interpretation is claimed.
- This exercises the built-in diagnostic against the current checkout/config and reachable Hub. It does not prove model inference, route parity, device placement, or installed binary provenance.

## Update — 2026-12-23 current-source trace paging regression

- After the previously observed Cargo processes exited, `cargo test --manifest-path desktop/Cargo.toml --locked --offline next_trace_page_advances_offset_and_dispatches_trace_page_read` passed **1/1** (1,345 filtered out). This current-source egui test verifies clicking Next increments the source state's offset to 100 and dispatches a `trace_page` request keyed with `"offset":100`.
- It does not exercise the installed 8.2.1 executable, the live adapter response-application path, or a full rendered response round trip. The installed UI still showed offset 0 after its live click; that remains an installation-level gap.

## Update — 2026-12-23 live Agent OS client capability report

- Called the live `local_ai_coord(action="client_status")` for the repository root. It succeeded and identified `generic_mcp` / “Generic MCP Client”, adapter `5.0-pragmatic`, `support_level=advisory`, `instructions_integrated=true`, instruction target `AGENTS.md`, and MCP surface `stdio`.
- The same response explicitly reports no goal system, reasoning-token reporting, shadow events, token tracking, hook support, or prompt-cache shield (`has_goal_system=false`, `has_reasoning_tokens=false`, `has_shadow_events=false`, `has_token_tracking=false`, `hook_support=none`, `prompt_cache_shield=false`). These are actual limits of this connected generic MCP client, not proof that other host adapters lack those features.
- This was a read-only live capability call; no task, lease, or client configuration was changed.

## Update — 2026-12-23 live Agent OS lookup results

- `local_ai_coord(action="memory_find")` completed successfully for the repository root and the scoped practical-verification query, returning `records=[]`. No matching project memory was available to reuse for this continuation.
- `local_ai_coord(action="plan_list")` succeeded but returned a partial page (`complete=false`, `has_more=true`, one visible record). The visible plan is “Pre-checked FP4 capability catalog” (`plan_382d8377f040`), which is unrelated to the practical function-verification goal. Because the response is partial, this does not establish that no other plan exists; no pagination request was made and no plan state was changed.

## Update — 2026-12-23 code-index probe argument rejection

- A live `local_ai_repo(action="code_index")` probe was sent with `mode="fast"`; the action rejected that unsupported argument before execution with terminal HTTP 400, `retryable=false`, and allowed arguments `action, extra_fields, include_code, limit, max_response_tokens, offset, query, response_profile, reuse_key, root`.
- Per the terminal-failure fallback rule, one bounded native fallback searched `tests/unit` for `code_index`. It found test references, but this does not verify the live repository index. The Hub action was not retried. No code change was made because the rejection was caused by the probe arguments, not a Hub defect.

## Update — 2026-12-23 live indexed repository search

- `local_ai_repo(action="search", query="client_status", limit=5)` succeeded with an empty result set. The response had `coverage_complete=false` and `truncated=true`; this does not establish that the term is absent from the repository.
- A distinct exact-symbol query, `get_binary_metadata`, succeeded and returned one source hit at `src/local_ai_hub/artifacts.py:879–889`. It also retained `coverage_complete=false` and `truncated=true`, so the hit is useful but repository-wide search completeness is not proven. Both calls were read-only; no retry was made with identical inputs.

## Update — 2026-12-23 live lease listing response

- `local_ai_coord(action="leases")` completed successfully for the repository root. The compact response contained only `success=true` and a request ID; it exposed no lease rows, total, or empty-state indicator. The call confirms action handling, but lease absence or inventory completeness cannot be inferred. No lease was claimed or released.

## Correction — 2026-12-23 evaluation report envelope

- A prior `local_ai_task(action="evaluation_report", evaluation_days=7)` call produced only the tool-layer message “Output exceeded the available model context and was truncated.” No structured result, completion status, or evaluation data was available. This call was not repeated; the evaluation report remains unverified.

## Update — 2026-12-23 artifact metadata regression recheck

- Re-inspected the current `get_binary_metadata()` implementation; the non-binary guard is still present after the surrounding worktree updates.
- Re-ran only `python -B -m pytest -q -n 0 tests/test_vision_artifacts.py -k binary_metadata_reports_text_artifact_as_non_binary`: **1 passed, 34 deselected**. This confirms the focused regression on the current checkout; it does not activate the source fix in the installed Hub.

## Update — 2026-12-23 complete artifact service unit module

- Ran `python -B -m pytest -q -n 0 tests/test_vision_artifacts.py` on the current checkout: **35 passed in 9.59 s**. This verifies the artifact module's fixture-backed binary/text metadata, storage and retrieval behavior, including the corrected text-artifact response. It does not exercise the installed Hub process or prove behavior for every artifact type in production.

## Update — 2026-12-23 canonical-plan and resident-model correction

- Read-only `local_ai_coord(plan_list)` pagination found active plan `plan_e2840d6c5f47`, “Unified Local AI Hub completion plan”, with 8 tasks: 6 in progress, 1 blocked and 1 done. Its `task_audits` acceptance requires open items to be verified or explicitly marked `NOT_VERIFIED` with an exact blocker. The plan was not edited.
- The plan record describes warm-Qwen alias-rebind E2E as unverified and says not to load/infer a model or restart Hub without explicit consent. A fresh live `local_ai_status` now reports Hub 8.2.1 online, `active_model=mimo-v2.6:9b-q4_K_M`, `gpu_admission_state=available`, and `vram_pressure=high`.
- Read-only Ollama `GET /api/ps` returned exactly one resident model, `mimo-v2.6:9b-q4_K_M`, with `size_vram=8366587902`, runner `llamacpp`, and expiry at 2026-12-22 22:50:49 +01:00 (6m42s after the 22:44:07 +01:00 status check). This is runtime API evidence that the model is allocated to VRAM; it does not identify a physical GPU by vendor/device. Qwen alias-rebind remains unverified, and no model was loaded or inference started.
- The plan tool’s `plan_get` returned the active task IDs and instructed using `plan_board_view`; a `plan_board_view` call including `plan_file_revision` was rejected with terminal 400 because that argument is not in the live action’s allowed-argument list. The plan was instead inspected through a bounded exact source read; no plan mutation was attempted.

## Update — 2026-12-23 prior full-suite failure triage boundary

- The exact `.pytest_cache/v/cache/lastfailed` file exists and was last written at 2026-12-22 22:49:25 +01:00. It contains a large set of cached test IDs (including preprocessing, embedding, Laya, setup, router and other areas), not a 13-case manifest tied to the historical full-suite invocation. The cached list cannot identify which 13 failures from that specific run remain reproducible, so no module was selected from it as a definitive reproduction target.
- No full suite was rerun. The historical 13 failures remain unreconciled until a command-scoped failure artifact or an approved targeted reproduction map is available; targeted testing can continue for independent current features.

## Update — 2026-12-23 indexed search for open audit labels

- Queried live `local_ai_repo(action="search", query="NOT_VERIFIED", limit=10)` and followed its explicit `next_offset=1` page. The two pages returned only one source snippet each (from `app_status.py` and `diagnostics_export.py`), no audit-report hit, and both marked `coverage_complete=false` / `truncated=true`. Page 2 had `has_more=false`.
- This confirms the live indexed search can paginate, but its incomplete coverage and weak match set cannot inventory all open audit items. No source or plan changes resulted from the search.

## Update — 2026-12-23 compact one-day evaluation report

- A distinct one-day `local_ai_task(action="evaluation_report", evaluation_days=1, response_profile="minimal")` request completed successfully with a complete, non-truncated result. Its window contained 81,148 events and 238 inference events, but zero matched tasks; both Hub-off and Hub-on cohorts had zero records, tests evaluated, and quality evaluations.
- The report returned `verdict=insufficient_evidence`; its gate returned `verdict=hold`, `reason=insufficient_matched_tasks`, with a minimum of 10 matched tasks. This verifies report generation, not evaluation quality or a passing gate. No inference was started by this read-only report request.

## Update — 2026-12-23 evaluation-match implementation lookup

- A live indexed search for evaluation matching returned a README fragment and a `defaults.toml` fragment, not the matching implementation; all pages observed so far retained `coverage_complete=false`. No source-level conclusion can be drawn about why the one-day report matched zero tasks. The source was not modified and no additional evaluation rows were created.

## Update — 2026-12-23 evaluation outcome fixtures

- The targeted test module was located at `tests/unit/test_service_eval_outcomes.py`; `python -B -m pytest -q -n 0 tests/unit/test_service_eval_outcomes.py` passed **11/11 in 1.07 s**.
- These fixtures verify local evaluation-outcome service contracts only. They do not explain the live one-day report's zero matched tasks. An initial source lookup guessed a nonexistent module path; a bounded filename fallback found `service_eval.py`, but the indexed search did not identify the report's matching implementation. No source was changed based on the empty live cohort result.

## Update — 2026-12-23 evaluation report dispatch contract

- Exact current source in `src/local_ai_hub/mcp_tools_task.py:369–370` maps `evaluation_report` to a compact read-only `POST /api/evaluation` request with `action="report"` and the requested `days` value.
- The one-day live response is therefore evidence for report dispatch and aggregation output, but it does not itself tell whether zero task matches came from missing request identity, absent cohort records, or a filter defect. No `evaluation_record` write was issued.

## Correction — 2026-12-23 evaluation route registry

- The complete relevant source slice in `src/local_ai_hub/http_route_registry.py:115–123` registers `/api/evaluation` as `post_evaluation_1`. The earlier tentative concern that the route was missing came from an incomplete excerpt and is withdrawn; the successful live one-day report also confirms dispatch works.
- The open issue remains the cause of zero matched evaluation tasks, not route registration.

## Update — 2026-12-23 evaluation handler binding lookup

- Exact indexed query for `post_evaluation_1 handler boundary` returned no results and `coverage_complete=false`. The route itself is registered and the live report request succeeds, but indexed evidence does not establish its handler binding. This is a retrieval limitation, not evidence of a route defect.

## Update — 2026-12-23 Client Status desktop interaction interrupted

- The running desktop was on Settings → Client integrations. Clicking the read-only `Client status` button changed the Operations indicator to `2 operations — running`; the client-status UI result was not visible yet.
- The user stopped Computer Use with the physical Escape key before the Operations drawer/result could be inspected. This UI path is **NOT_VERIFIED**; the two operations are not confirmed complete or cancelled. No further desktop action was taken.
- Separate live MCP evidence still confirms `local_ai_coord(action="client_status")` succeeds for the generic MCP client, but that does not verify the desktop UI workflow.

## Update — 2026-12-23 live model catalog latency and status transition

- A read-only `GET /api/models` on the Hub port succeeded once, but its broad JSON output was truncated by the command-output limit before the full catalog/count could be retained. The visible rows were installed Ollama models and showed `loaded=null`.
- A second narrowed `GET /api/models` projection with a 5-second timeout expired before returning a result. It was not repeated.
- A separate lightweight `local_ai_status` then succeeded: Hub 8.2.1 and Ollama online, `active_model=null`, `vram_pressure=nominal`, `gpu_admission_state=background_lease`. Earlier `/api/ps` had shown Mimo resident with expiry about seven minutes later; the later status is consistent with natural unload but does not independently confirm it. No model was loaded or inference started.
- Model-catalog functionality is only partially verified: one successful but truncated listing and one timeout; full count and consistent `loaded` semantics remain unverified.

## Update — 2026-12-23 live capabilities endpoint

- Read-only `GET /api/capabilities` succeeded on the live Hub and returned version 8.2.1, MCP surface `compact`, a capability generation ID, 13 capability keys, 14 feature keys, and one model-capability row.
- Every returned capability (`search_summaries`, `semantic_analysis`, `advisory_text`, `repository_review`, `cross_file_design`, `vision`, `transcription`, `code_generation`, `automation`, `reranking`, `bounded_local_work`, `embedding_retrieval`, `bounded_assistance`) reported `available=true`, `operational_state=available`, while `state=grey`. The only explicit model row was `vision -> mimo-v2.6:9b-q4_K_M`.
- This verifies the capability inventory endpoint and its response shape. It does not prove that the 12 other capabilities can complete live work, or establish their quality, latency, or device placement. No inference was started.

## Update — 2026-12-23 live metrics endpoint

- Read-only `GET /api/metrics` returned HTTP 200. Its response was about 19.8k characters and includes detailed session history, so a raw terminal dump was truncated; a reduced JSON projection succeeded.
- The 30-day summary reported `enabled=true`, 10 sessions, 306 aggregate events, 0 cache hits, 1,333 failures, 16,011 observed outcomes and 0 unknown outcomes. These fields have different scopes (for example, per-session counters also appear in the response), so they are retained as reported values and not treated as a single comparable event population or as a performance baseline.
- The endpoint and bounded summary projection work. Full session detail and completeness of every optional metrics section were not verified.

## Update — 2026-12-23 dedicated resident-model inventory

- Read-only `GET /api/models/resident` succeeded and returned `loaded_models_available=true`, `loaded_model_inventory_partial=false`, with one resident entry: `mimo-v2.6:9b-q4_K_M`, backend Ollama, 8,366,587,902 bytes in VRAM, context 65,536, `gpu_fraction=1.0`.
- A subsequent lightweight `local_ai_status` agreed that Mimo was active and reported `vram_pressure=moderate`, `gpu_admission_state=available`. An earlier status a short time before reported `active_model=null` and nominal pressure; the cause of the transition is unknown and no model was loaded or inference started by this audit.
- The earlier `/api/models` catalog response showed the same installed model with `loaded=null` while `/api/models/resident` reports it loaded. Therefore the catalog's nullable `loaded` field cannot be used alone as residency proof or non-residency proof; the dedicated resident inventory supplies the current detailed evidence.

## Update — 2026-12-23 doctor quarantine warning detail

- Read-only metadata inspection found exactly eight zero-byte quarantine artifacts matching the doctor warning: seven `state/cache.sqlite.corrupt-*` files and one `state/rag.sqlite3.corrupt-source-20261216.bak-wal`. Their modification times are 2026-12-16, so they are not current database files.
- Two other zero-byte WAL files (`state/rag.sqlite3-wal`, `state/recovery.sqlite3-wal`) are current database sidecars and were kept distinct from the quarantined set.
- This confirms the doctor warning is backed by stale quarantined artifacts; it is not evidence that the current cache/RAG database itself is empty or corrupt. No cleanup or deletion was performed. The warning remains until an authorized cleanup action removes those artifacts.

## Update — 2026-12-23 direct lease inventory resolution

- Read-only `GET /api/leases` completed successfully and returned `success=true`, `leases=[]`, `waits=[]` for the current observation. This resolves the earlier uninformative compact `local_ai_coord(action="leases")` response: there were no listed active leases or waits at the time of this direct endpoint check.
- No lease or wait was created, claimed, or released. The zero-count result is point-in-time evidence only.

## Update — 2026-12-23 Agent OS daemon query contract

- A first read-only `GET /api/agent-state/daemons` probe without a root returned terminal 400 `root_required`. A second probe with root but no task ID returned terminal 400 `invalid_daemon_query`; the endpoint requires canonical `task_id` and accepts optional `daemon_id`.
- The bounded valid query for the known plan task ID `task_audits` completed successfully and returned `daemons=[]`, `count=0`, `total=0`, `complete=true`, `has_more=false`. This verifies the daemon query route and its input contract for that task. It does not establish that no daemons exist for other tasks.
- No task or daemon state was changed.

## Update — 2026-12-23 live scheduler and async-job status

- Read-only `GET /api/live/status` returned HTTP 200 with `success=true`, Hub online, `degraded=false`, `snapshot_cached=false`; scheduler, async-job, and Agent OS dependencies all reported `degraded=false`. HTTP concurrency was 1 active of 64, with 0 rejected requests.
- The status snapshot also reported Agent OS `healthy`, 7 active tasks out of 465 total, 0 incidents, and 7 memory records; work orchestrator had 0 active workers. These are aggregate snapshot values and do not identify which external task owners are active.
- Aggregate async-job state counts reported 2 cancelled, 18 done, 413 expired, 151 failed, and 254 `outcome_unknown`. The endpoint did not expose per-job identities in this reduced view. No unknown job was polled, retried, retrieved, or otherwise changed; the counts are recorded as returned and not interpreted as a complete recent-window population.

## Update — 2026-12-23 async-job inventory route boundary

- A read-only `GET /api/async-jobs?limit=20&offset=0` returned terminal 404. The current POST route registry includes `/api/async-jobs`, but the live repo index did not locate its handler contract. No speculative POST/action was sent.
- `/api/live/status` provides aggregate async-job counts, but not per-job identity/age in the reduced response. Individual async-job inventory therefore remains **NOT_VERIFIED**; no job with `outcome_unknown` was polled or retried.

## Correction — 2026-12-23 async-job inventory now verified

- The POST handler source identifies `/api/async-jobs` action `inventory` as read-only and no-recovery-claim. A request without `root` returned terminal 400 `root is required`; the corrected bounded request with the repository root, `limit=1`, `offset=0` succeeded.
- The inventory returned `total=207`, `has_more=true`, `next_offset=1`, and one item: job `65f8d6b1423e485386991b06d810d491`, action `review_diff`, state `outcome_unknown`, attempt 1, progress 0.0, with error details available. Its result/error was not fetched and the job was not retried, resumed, cancelled, or otherwise mutated.
- This supersedes the earlier statement that the individual inventory route was unverified. Only the first item/page is evidenced; the complete 207-item listing and reconciliation with `/api/live/status` aggregate outcome counters remain unverified. The aggregate counters and inventory total have different apparent scopes and are not assumed to be contradictory.

## Async inventory pagination follow-up

The second read-only inventory page (`limit=1`, `offset=1`) returned one `failed` item, `has_more=true` and `next_offset=2`. Its total was 137, versus 207 in the previous first-page observation. The inventory changed or the totals have differing scopes. A stable snapshot across pages is unproven. No job was fetched or retried.

## Async inventory regression fixture

Focused inventory tests initially failed because the fixture submitted a model-dependent `reason` job without an enabled capability. The inventory test now isolates storage behavior from model capability admission by stubbing that admission check on its test manager. Both inventory tests passed with `python -B -m pytest -q -n 0 tests/test_async_jobs.py -k inventory`. The production admission gate remains unchanged. Live totals are root scoped, and pagination has no snapshot token.

## Async job fixture configuration follow-up

The complete async job module initially had 81 failures with the implicit low hardware profile. Test fixtures now explicitly select the high profile for model-dependent actions. Three tests that assume one model call now request that budget explicitly. The complete module passed with 122 tests in 20.91 seconds. These are isolated fixture tests. No production admission rules or live jobs were changed.

## Evaluation matching source and regression

The current `telemetry_events.py::_evaluation_summary` matches explicit evaluation records by identical task ID and both `hub_on` and `hub_off` cohorts. Inference event counts alone cannot satisfy that gate. The live zero count does not establish whether records were absent or unpaired. `python -B -m pytest -q -n 0 tests/test_evaluation_records.py` passed 6/6, including pairing and promotion fixtures. No production evaluation records were added.

## Desktop evaluation display

The focused desktop evaluation report tests passed 4/4. They cover preservation of the capped window and gate, and incomplete or unavailable states. Rendered desktop behavior remains unverified following the user interruption.

## Local security and tenant isolation fixtures

The focused local security, debug protection and HTTP tenant binding modules passed 47/47 tests. This covers the tested source boundaries with fixtures. Installed service security configuration and remote access behavior remain unverified by these tests.

## Recovery integrity fixtures

Recovery journal write behind, SQLite transaction recovery and update transaction recovery passed 29/29 focused tests. These fixtures do not establish recovery of the installed service or authorize a live restart.

## Work ownership and fencing fixtures

Focused work orchestration, fencing and bounded admission fixtures passed 16/16 and 12/12 in two serial runs. These cover the tested ownership and admission contracts using fixtures. Live distributed work execution and GPU admission remain unverified by these runs.

## Git Change Intelligence verification

Git billing and arbitrary revision fixtures passed 13/13. The Git Change Intelligence module passed 80 tests with 2 skips for POSIX file names and executable modes unsupported on Windows. The tests use temporary repositories. Live publication was not exercised.

## Evidence and impact analysis fixtures

Evidence integrity and source slice contracts passed 30 tests with one Windows symlink permission skip. Affected test selection, reachability and refactor impact fixtures passed 46/46. These checks cover isolated source contracts. The skipped symlink case requires a host with symlink permission.

## Live Git inspection

Hub git_status succeeded on master with 88 modified entries, 7 grouped untracked entries and no staged changes. Native git status reported the same counts. With untracked files expanded, native Git reported 3967 files. Hub git_diff on tests/test_async_jobs.py returned a truncated hunk summary. The initial git_status request rejected the unsupported limit argument with terminal 400.

## Async inventory read consistency

The inventory count and row query previously used separate SQLite read snapshots. An explicit read transaction now keeps both queries consistent within one response. A regression test deletes a job from a second connection between the queries and verifies the first response retains its snapshot and the next reflects the deletion. The three inventory tests passed. Separate page requests can still observe changes. The installed service has not been updated.

The complete async jobs test module passed 123/123 after the inventory snapshot fix. This was an isolated serial test run.

## MCP surface contract verification

RAG/work actions, lifecycle contracts, cross-project actions, Codex schema visibility and action schema parity passed 70/70 focused tests. These tests cover schema and dispatch contracts. Live model-backed execution remains dependent on the configured backend.

## Command authorization fixtures

Command receipt validation, failure diagnostics, policy extraction, synthetic receipt rejection and task scope grants passed 35/35 focused tests. These fixtures verify local contracts. Live privileged execution was not attempted.

## RAG workspace contracts

Workspace HTTP paging, routing and resolver tests passed 34/34 in a serial run. This verifies fixture-backed contracts. Live retrieval quality and model-backed indexing were not exercised. The first run's output was truncated, so the focused run was repeated with output captured outside the repository.

## Scheduler admission and evaluation recording

Scheduler fairness, definitive admission, scoped resources and execution timing passed 36/36. Async resource admission, submission contention and external reservation status passed 14/14 using isolated fixtures. No live GPU lease was changed.

Evaluation recording previously returned success even when telemetry was disabled or its queue rejected the entry. It now reports the rejection. Evaluation and desktop report tests passed 12/12, including both new regressions. Successful recording means queue acceptance, not confirmed durable storage. The installed service was not updated.

## Configuration and state migration

Configuration migration, state migration composition, registry and resilience, and repository plan storage recovery passed 198 tests with 1 skip in 65.58 seconds. Windows lacked symlink creation privilege for the skipped case. Tests used temporary fixtures. No live state was migrated.

## Code index and search contracts

Index transactions, incremental reclamation and metadata, ignored paths and empty state passed 13/13. Search ranking, coverage bounds, entrypoints and related-file demand passed 37/37. These checks use temporary repositories or fixtures. Live index completeness and retrieval quality remain unverified.

## Git commit execution and preflight

Commit execution and preflight passed 47/47 in 224.60 seconds. Temporary Git repositories exercised local commit execution, tree identity, foreign staging and publication-boundary failure handling. Some collaborators are mocked in these fixtures. No commit or publication was performed in the shared checkout.

## Git staging execution

Stage execution passed 12 tests in 147.03 seconds using temporary repositories, including interrupted staging atomicity and partial-hunk preservation. One linked-worktree test was deselected to respect the no-new-worktrees instruction. No shared index was staged.

Index-tree intent, change ledger, plan projection and dependency coverage passed 32/32 focused tests.

## Live adoption and stored benchmark summaries

Read-only GET /api/adoption returned success and available, with current collection enabled and historical coverage unknown. GET /api/benchmark/summary reported available with stored timing, model and token-count metadata fields. No benchmark or inference was started. These responses do not prove historical coverage or current model performance.

Adoption attribution, metrics and guidance passed 29/29 focused tests.

## Surface inventory and scoped live state

Source inventory check passed with 673 coverage rows and no drift. This checks registration consistency, not execution of every operation.

Live GET /api/mode reported active, not degraded. Root-scoped incidents returned an empty incidents array without pagination metadata. Root-scoped swarm listing returned zero rows with complete pagination metadata. The scoped task listing exceeded its 20-second client timeout; its outcome was not established and the request was not repeated.

Source review after the task-list timeout found that normal scoped listing may refresh the Agent OS projection when project state exists. History mode disables that refresh. The observed timeout alone does not establish whether the installed service performed a refresh or why it was slow.

## Incident HTTP limit validation

Invalid or out-of-range incident listing limits now return a terminal 400 before reading canonical records. Incident HTTP and scoped listing tests passed 32/32, including four new invalid-limit cases. The installed service was not updated.

Incident filtering also previously occurred after the limit, which could hide matching records. The canonical filter now runs before truncation and rejects invalid boolean filters. The expanded incident run passed 33/33. The earlier 32/32 result predates this fix.

## Task scope timing follow-up

One local read-only sample on this checkout took 174.5 ms for scope capture and 74.5 ms for projection generation over 124 records. These isolated timings do not explain the live task-list timeout. No live task request or projection rebuild was repeated. Added invalid resolved-filter regression; incident tests now pass 34/34.

## SSE deadline validation

Non-finite SSE timeouts could bypass deadline comparisons. Stream initialization now rejects non-finite timeouts and non-positive or non-finite configured maximum durations before subscribing. SSE lifecycle and event-stream tests passed 36/36, including seven new cases. No live stream was opened.

HTTP dispatch tests additionally verified 400 responses for NaN, infinities and nonnumeric SSE timeouts before subscription. SSE lifecycle module passed 21/21.

## Symbol callgraph follow-up

A literal test-reference scan of the existing surface audit found four HTTP operation entries without an exact route literal in tests. This heuristic does not establish coverage. The live symbol-callgraph GET exceeded 15 seconds and was not repeated. The cause remains unknown.

A temporary indexed Python fixture now verifies caller and callee edges. The engine now reports code index unavailable when no index is configured instead of returning an empty successful graph. Both new tests passed. The installed service was not updated.

GET and POST callgraph dispatch returned identical edges over a temporary real index. The test substitutes authorization and service wiring, so production authentication and cache behavior remain unverified. Expanded callgraph suite passed 3/3.

Callgraph service cache keys now include code-index generation. A real index update with a fixed repository fingerprint invalidates the previously cached empty result. The expanded suite passed 4/4 with the real in-memory single-flight cache and a controlled fingerprint.

A three-second OS sample of the live Hub process showed 3.19 CPU seconds, about 700 MiB working set and 97 threads. The last 1,000 hub.log lines contained 48 task-list route references and no callgraph route reference. These observations do not establish the timeout cause. No process was restarted.

## Query expansion HTTP scope

An HTTP dispatch fixture exercised the real query expansion service across two temporary roots and two session IDs. Focus symbols remained scoped. The HTTP fixture substitutes authorization and recovery. Together with the service-context tests, 92/92 passed. No model was invoked.

## Callgraph result bounds

Negative SQLite LIMIT values can select without a bound. Callgraph service and direct engine now enforce the shared 1–200 page-size limit. HTTP POST returns 400 for invalid values without querying the index. Callgraph, affected-test and query HTTP fixtures passed 15/15, including six invalid-limit cases. Installed Hub unchanged.

Real loopback HTTP testing exposed that query expansion skipped the standard repository-root binder. The route now binds a supplied root before dispatch. TCP tests verified allowed roots, session separation, forbidden root and cross-origin rejection with a minimal app and stub telemetry. The combined query and callgraph run passed 103/103.

Callgraph loopback TCP test additionally exercised real root authorization, cache hits, index-generation invalidation and invalid-limit rejection. It uses a minimal app with stub telemetry and a controlled repository fingerprint. Callgraph suite passed 11/11.

## CLI staging workflow

A real hubctl subprocess ran stage-preview and stage-apply against a temporary Git repository. The index stayed unchanged during preview and matched the preview tree after apply. The test passed in 29.54 seconds. An earlier changes-summary attempt used the Hub client and timed out at the caller after 30 seconds. Its server outcome is unknown and it was not repeated. No shared repository index was staged.

The same CLI fixture now also ran sequence-preview and sequence-apply with the reviewed digest. The resulting temporary commit had the exact preview tree and a clean worktree. Full local CLI fixture passed in 49.47 seconds. No shared commit was created.

CLI exact-tree verification now also passed in the temporary repository. Applying with a verification manifest before a receipt was rejected, sequence-verify executed the fixture command, and apply consumed a receipt for the resulting tree. Final run passed in 79.54 seconds. Two earlier attempts exposed incorrect test response-field assumptions. Another hit a stale staging observation; the fixture now uses different-length file contents to avoid a possible Git stat race. The original cause was not conclusively established.

The CLI fixture now also tracks a project git_commit policy. A mismatched verification manifest was rejected, publication without a receipt was rejected, and the configured command passed on the exact materialized tree before publication. Final test passed in 84.76 seconds.

## Delivery budget validation

HTTP delivery accepted non-finite and negative latency/queue budgets, which could disable admission limits. Both fields now require finite nonnegative numbers. Focused delivery/history/SLA tests passed 52/52, including 12 invalid-budget cases. This is checkout evidence; the running service was not changed.


Delivery budget validation was also exercised over loopback TCP through the HTTP handler. Invalid budgets are rejected before telemetry history is read. The expanded run passed 53/53. Recovery claiming and telemetry are stubbed in the TCP fixture; no model ran.


## Lossless file routing over TCP

A real loopback HTTP request with an actual lossless router exposed that rejected traversal was reported as an internal error. File routing now supplies 403 for traversal, 404 for missing files and 400 for invalid paths. The expanded focused run passed 15/15, including TCP cache reuse, confinement and error status checks. The short fixture did not invoke a model. Recovery claiming and telemetry were stubbed.


## Speculative cascade callback boundaries (LAH-010/011)

Focused callback tests passed 19/19. Boolean tokens are rejected, refined and accepted sequences are bounded by the requested window, and invalid or non-finite baseline latency leaves measured speedup unknown. Tests use synthetic callbacks. Actual model speedup and equivalent-workload baseline remain unmeasured.


## Speculative draft integration

Source inspection found no runtime callers of HierarchicalSpeculativeCascade. The actual speculative_draft service uses sequential text generation for opt-in draft/refinement. Its tests do not establish native token-level speculative decoding. A very large JSON review confidence could overflow finite-number conversion; range validation now rejects it safely. The focused service cohort passed 38/38 with synthetic generation responses. No model benchmark was run.


## Test selection and cache (LAH-037)

The opt-in result cache previously omitted non-Python test fixtures and packaged resources from its dependency signature. It now includes them, excluding interpreter caches. A subprocess regression changed a fixture after a cached pass and confirmed the test ran and failed. The isolation module passed 3/3. A targeted critical-marker collection selected 2 of 41 tests. External files and arbitrary environment dependencies are not fully fingerprinted; release and CI runs must remain uncached.


## Telemetry modes (LAH-035)

Focused telemetry mode, model-attempt and evaluation tests passed 38/38. Disabled recording creates no state directory or writer; minimal mode uses memory without SQLite; full mode initializes SQLite and flushes events in temporary state. No installed telemetry database was changed.


## CI selector checks (LAH-002)

The current CI workflow has 184 referenced files and 195 distinct selector tokens. File-existence validation passed. A real collection of the llama runtime selector selected 1 of 112 tests. The no-collect report now counts declared node selectors accurately. Selector and CI outcome fixtures passed 12/12, including stale-selector rejection. Full workflow execution and hosted CI remain unverified.


## CI false-green guards (LAH-003/004)

JUnit validation now rejects all-skipped suites and invalid counts. Coverage validation rejects skipped, empty and unmeasured reports. Focused CI checks passed 19/19. A real pytest-cov JSON report was accepted by the CLI with 64 covered lines of 113 statements. Hosted CI and its complete coverage export remain unverified.


## Marketplace tree hygiene (LAH-001)

The canonical .agents marketplace exception now rejects nested .git metadata as well as other extra directories. Focused release-tree tests passed 6/6 in normal and strict modes. This verifies temporary directory fixtures, not a clean release tree.


## SQLite process interruption (LAH-028)

A child process exited abruptly before or after commit against a temporary WAL database. Recovery preserved exactly committed rows, passed quick_check and accepted a subsequent write. SQLite recovery and async outcome/budget cohorts passed 45/45. This tests process termination, with physical power loss and distributed fencing still unverified.


## Client timeout preflight (LAH-029)

SDK request/get now reject invalid, negative and non-finite timeout values before transport or autostart. Stream iteration raises ValueError for the same invalid values. Focused timeout, monotonic deadline and autostart tests passed 25/25. This does not establish a single deadline across every backend.


## Live endpoint statistics

One read-only GET to /api/telemetry/endpoint-stats with the checkout root, scope=active and unused=0 returned success and 224 items. The response exposed latency-method and scope metadata. Individual statistics and historical completeness were not independently validated. No retry or model call was made.


## Live telemetry timeline paging

Read-only GET /api/telemetry/timeline returned success with has_more=true. A one-row page and its before_id continuation each returned one distinct ID in descending page order. Event contents were omitted from the evidence. Full history and concurrent-write consistency remain unverified.


## Live desktop resources

One read-only GET /api/desktop/resources succeeded. CPU was warming, memory basis was unique, and the shared backend was reported separate. GPU reservation status responded successfully. A steady CPU measurement and physical GPU attribution were not established by this sample.


## Agent OS canonical memory reads

Source review found the HTTP canonical memory reader opened a write-capable knowledge store and probed Git checkout identity. It now opens the read-only store. A real temporary canonical record was retrieved while Git probing was forbidden. Memory and HTTP identity tests passed 53/53. The live memory endpoint was not queried because the installed process may still use the earlier reader.


SDK transport follow-up: client transport, scoped identity and timeout validation passed 115 tests with 1 skip. The skipped Windows directory symlink case lacked creation privilege (WinError 1314). No Hub service was started by these fixtures.


## Agent event history live boundary

One scoped historical GET for an existing task stream exceeded the 12-second client timeout. The server outcome and cause are unknown; the request was not repeated. The task identity binder can read stored task state before event paging. Local event paging, snapshot and failure contracts passed 24/24. This does not resolve live latency.


Canonical memory follow-up: real loopback HTTP retrieved a synthetic repository record and rejected an unauthorized root. The two focused tests passed. This uses a temporary state store and stub telemetry.


Follow-up verification: canonical Agent OS memory HTTP scoping and project-memory tests passed 54/54. Release-tree hygiene tests passed 26/26, including the nested .git rejection and canonical marketplace allowance.


Dependency audit boundary: focused local static dependency audit passed 1/1 against a temporary project. The live API was not called because its default OSV integration can make external requests. Hosted advisory freshness and live HTTP behavior remain unverified.


## Live system hardware endpoint

GET /api/hardware/system succeeded twice. It returned CPU, RAM, GPU, iGPU, NPU and OpenVINO fields. One response reported 16 CPUs, 88% CPU utilization, three GPU entries, and no iGPU/NPU/OpenVINO devices. GPU entries are endpoint inventory claims and were not matched to physical devices or driver health.


## Live GPU detail endpoint

GET /api/hardware/gpu returned available=true and aggregate fields for vendor/backend, GPU name, utilization, VRAM and thermals. It returned no per-device list. The response was not reconciled against physical device APIs, so model placement and hardware identity remain unverified.


## Live one-day metrics

GET /api/metrics?days=1 returned success with a metrics object and events=223. The object exposed percentile, failure, queue, cache and accounting sections. The response is a bounded aggregate, not proof that all underlying telemetry is complete or that cost estimates equal provider billing.


## Live process health

GET /health returned success and Hub version 8.2.1. GET /api/status?scope=process returned a fresh, uncached snapshot with Hub and Ollama online, loaded model inventory available and degraded=false. This is a point-in-time status response, not inference quality or GPU placement proof.


## Update controller checks (LAH-030)

Focused desktop and managed update suites passed 34/34 using the checkout's existing `.venv` and serial pytest (`-n 0`). Coverage exercised candidate freshness and revision pinning, report reads, checkout protection, install handoff behavior, GET status dispatch and POST authorization boundaries. No update was installed and no service was restarted. The plain global Python lacked `psutil`; direct pytest also inherited configured xdist flags without an available plugin, so both attempted commands failed before collection. The repository virtual environment resolved both setup issues without installing dependencies.

The GET route calls `controller.status()` with defaults. For an eligible install, the first GET can start a background release check; later checks are cached for 30 minutes unless refreshed. Desktop GET additionally requires loopback plus the native desktop marker and absence of browser fetch/origin headers. Managed GET requires loopback and canonical local authorization. New handler fixtures verified both GET status dispatches; they do not prove a real installed desktop request. A live GET was not issued because it could start a network-backed release check; installed update availability and GUI rendering remain unverified.

## Managed updater lifecycle fixtures (LAH-031)

The complete `tests/test_update_install.py` module passed 72/72 serially in 10.57 seconds using the checkout `.venv`. It covers preflight isolation, payload revalidation, confirmed-stop ordering, migration and rollback journals, consecutive migration steps, persisted backup preference, lock exclusion, desktop handoff sequencing and recovery identity checks. Fixtures use temporary installation/state paths and controlled service runners. This verifies updater orchestration contracts in the checkout; it does not verify the installed scheduled task/systemd/launchd service, real release download, or operator-installed rollback. No update, service stop, or restart was performed.

## Release discovery and updater CLI fixtures (LAH-032)

`tests/test_auto_update.py` passed 26/26 serially in 1.62 seconds. This exercises mocked release metadata and wheel responses, local temporary Git checkout, JSON check/apply CLI paths, stale candidate rejection, retained-attempt recovery and installer handoff. No external release was fetched and no install was applied to the checkout or running Hub. These fixtures do not establish current upstream release availability or real scheduled-service execution.

## Current desktop window visibility boundary

Read-only process inspection found the existing `local-ai-hub-desktop` process (PID 32564) running from `bin/desktop/8.2.1/local-ai-hub-desktop.exe`. Computer Use `list_apps()` and `list_windows()` returned no Hub window. I did not launch a second instance or send UI input. This confirms the installed process exists, but its current rendered flows could not be inspected through the available UI surface. Installed desktop interaction remains unverified for this observation.

## PubSub cross-process replay correction (LAH-033)

The earlier note that existing-message replay was unverified is superseded. The `tests/test_agent_events.py`, `tests/unit/test_pubsub_bounded_lifecycle.py`, `tests/unit/test_pubsub_filter_presence.py`, and selected durable-contract cohort passed 73/73 (`-k "pubsub or wait_for_event_null_filter"`). A new child-process test publishes into a temporary SQLite store, exits, then a separate parent-process `SwarmPubSub` instance reads the message with its ID, payload, sender and sequence cursor intact. This proves clean process-to-process durable replay, not power-loss recovery or concurrent cross-process subscriber delivery.

Source inspection found no separate consumer acknowledgement method or endpoint. Durable polling accepts the caller's `after_seq` and returns the next cursor; consumers control progress by supplying that cursor on a later poll. Treat explicit durable consumer acknowledgements as unsupported rather than unverified.

The desktop process remains responsive, but its Windows `MainWindowHandle` is zero and `MainWindowTitle` empty; Computer Use listed eight visible windows and no Hub window. The running process therefore exposes no targetable top-level window through the current UI surfaces.

## Swarm lifecycle fixture follow-up (LAH-034)

Focused orchestration, pagination, single-owner, DAG/rollback, and supervisor edge-case tests passed 52/52 serially in 6.64 seconds. These fixtures exercise dispatch through completion/failure paths against temporary state, leases, blackboards and verification stores. This supersedes any implication that source-level active lifecycle behavior has only been tested through an empty live listing. No live swarm was dispatched; cross-process production orchestration and model-backed execution remain unverified.

## Task-list projection and scan bounds refresh (LAH-035)

Focused current-tree tests passed 13/13 in 28.12 seconds from `tests/test_cold_task_reads.py` and bounded `tests/test_agent_tasks.py` query cases. They exercise warm projection reuse, direct-edit invalidation, watcher failure/rearm, page reuse and bounded candidate scanning. These are local temporary-store fixtures. They do not explain or clear the previously observed 20-second timeout from the installed scoped task-list HTTP route; that request was not repeated, and no service was restarted.

## Current live RAG workspace inventory (LAH-036)

One read-only `local_ai_rag(action="list", limit=100, offset=0)` completed with `total=41` and returned the full page in one response (`req_4ebd4493dbcd`). This supersedes older partial-page notes for the current snapshot; counts changed across prior snapshots (70, 44, now 41), so totals are time-specific. Six rows were marked `root_available=false`; read-only `Test-Path` checks confirmed all six registered Shpotify/Harfusha worktree paths are absent. The list therefore exposes stale registered entries honestly, but inventory still includes them. No registry cleanup or external workspace access was performed. This verifies listing and availability flags, not index freshness or search quality.

## Live artifact listing (LAH-037)

Read-only `local_ai_artifact(action="list")` returned success with three artifact metadata records (`req_41d366802981`): all were `vision-output`, sizes 193, 116 and 23 bytes. No artifact content was fetched. This verifies current list response and metadata projection only; the schema has no offset pagination, and complete historical inventory cannot be established through this action.

## Historical full-suite failure reconciliation (LAH-038)

Rechecked the three failures named in the older nine-failure rerun against the current tree. The obsolete projection test `test_projection_generation_reprobes_when_tip_commit_object_disappears` is absent; current projection/watcher and bounded task-query replacements passed 13/13 in LAH-035. Current desktop readiness and telemetry timeline cohorts passed 19/19, including the `retryable=None/False` no-probe regression and timeline dispatch with the `search` argument. These explain or supersede the three earlier reproductions. They do not reconcile the separate later 13-failure full-suite run, whose per-test failure output is unavailable; that broad run remains open and was not repeated.

## PubSub timeout validation (LAH-039)

Fixed `wait_for_event` accepting NaN and infinite timeouts. NaN could prevent the deadline comparison from terminating. Invalid values now fail before subscription. Large integer timeouts are capped before conversion to float. PubSub filter and bounded lifecycle tests passed 22/22. No live subscription was opened.

## PubSub HTTP timeout forwarding (LAH-040)

The HTTP wait route now forwards the original JSON timeout to the shared validator. Previously `float()` converted booleans and numeric strings before validation. Existing wait-event loopback and timeout fixture cohorts passed 18/18. Invalid-timeout rejection is covered at the shared bus boundary; a dedicated HTTP invalid-input regression remains outstanding.

LAH-040 follow-up. The isolated loopback HTTP/MCP test now also sends boolean, string and NaN timeouts. All returned HTTP 400 before subscription. The expanded loopback test passed 1/1 in 8.94 seconds.

## PubSub poll input validation (LAH-041)

Poll now validates the cursor as a non-negative SQLite integer and handles timestamp conversion overflow. HTTP forwards original JSON values to the shared validator. The focused PubSub suite passed 29/29 and loopback HTTP verified 400 for invalid cursor, limit and timestamp values (1/1). Changes apply to the checkout; installed Hub was unchanged.

## Repeated PubSub queue overflow (LAH-042)

Added a temporary SQLite regression that publishes 25 messages into a 10-slot subscription without draining it. The remaining messages and gap ranges account for all 25 sequences, and durable polling recovers the complete payload sequence. Queue task accounting returns to zero. The bounded lifecycle module passed 17/17. This covers controlled overflow in one process.

## Current behavioral coverage inventory (LAH-043)

`tools/surface_inventory.py --check-source` passed with 673 rows and no source drift. A fresh inventory classification found 316 rows with an asserted behavior test linked and 357 without one. These counts describe static test linkage. Linked assertions still require scope review and execution, and some operations already have separate live evidence in this report. The registry does not establish full functional acceptance. Unlinked examples include desktop resources, hardware, models, Git status and agent memory. Review their existing runtime evidence before selecting additional tests.

## Git status over loopback HTTP (LAH-044)

Added real loopback requests against a temporary Git repository and a plain directory. `/api/git/status` reported one modified tracked file, one staged file and one untracked file in the correct categories. The plain directory returned `is_git=false`, `status_complete=true`, and branch `none`. The focused test passed 1/1 in 6.55 seconds. The repository and commit stayed inside pytest's temporary directory.


Git status boundary follow-up. The bounded-output tests and real temporary repository HTTP/service tests passed 5/5. Simulated truncated Git output returns an explicit incomplete error. This verifies capture behavior with controlled process results and ordinary status states over a real local repository.

## Doctor diagnostics surface and provider checks (LAH-045)

Source review confirmed both `GET /api/doctor` and `POST /api/doctor` dispatch to the diagnostic service. `HubClient.doctor()` uses the implemented GET route; no client or routing fix was warranted, and a tentative local edit was reverted. Focused transport, provider-selection, and GET/POST error-redaction tests passed 7/7. Provider fixtures cover disabled backends, mixed Ollama/llama.cpp health, CPU fallback reporting, and selected-provider behavior. Error-path tests confirm internal exception details stay out of responses and logs.

One current read-only Hub readiness call succeeded (`req_15dbbe13b35e`, version 8.2.1, online, not globally degraded); it reported `preprocessing.status` degraded. This call did not exercise `/api/doctor`. No live doctor endpoint response, real inference backend check, SQLite inventory, or GPU sampling was captured. Those remain unverified in the installed service. The test evidence is checkout-level and mocked at provider boundaries.

LAH-045 live follow-up. One `GET /api/doctor` request through `HubClient(auto_start=False)` completed in 9.9 seconds. It returned `success=true`; five checks all reported `OK`: Ollama backend, llama.cpp backend, NVIDIA GPU telemetry, SQLite database inventory, and preprocessor. Client closed after response. This confirms one current endpoint pass and avoids autostart. It is a point-in-time health snapshot, not inference quality, GPU execution placement under load, database integrity, preprocessing freshness, or sustained availability. The earlier Hub readiness probe separately marked `preprocessing.status` degraded; doctor only reports preprocessor enabled state and tracked-project count, so its `OK` must not be read as proof of preprocessing health.

## Live model catalog listing (LAH-046)

One read-only `GET /api/models/manage` through `HubClient(auto_start=False)` returned `success=true` with 14 catalog entries. Only aggregate count was retained. No model was loaded, downloaded, selected, or modified. This proves response reachability and list projection at one point in time. It does not verify each weight file's integrity or location, model readiness, inference quality, GPU placement, or consistency with fine-tuned role assignments.

## Desktop routing and hash reuse (LAH-047)

The existing live Local AI Hub window (PID 60296) exposed accessibility controls. Installed models displayed 21 variants. Routing & configuration loaded after Refresh and showed MiniCPM for background/draft/fast/context relevance, Basalt STQ3 for reasoning/general/OpenCode and Qwen NVFP4 vision. This is actual desktop readback of configured intent. It does not prove weight availability or inference. No benchmark was started. User input interrupted one click; a fresh accessibility observation confirmed the loaded view.

Three focused isolated hash-cache tests passed. The role-switch fixture performs two hashes across five alternating role requests and a fresh cache hashes again. Changed/missing files and Laya worker reload receipt reuse are covered. This does not measure hashing of production weights or establish every provider uses the same cache.

LAH-047 UI follow-up: existing desktop Projects view showed 60 loaded, 13 content ready, 2 empty, 24 metadata only, 2 indexing, 6 missing folders. Current checkout showed Waiting for preprocessing slot (max 9); other rows displayed failed card enrichment counts. Accessibility readback proves displayed labels only. No indexing controls were invoked.

LAH-047 fallback follow-up. Isolated connection-refusal and passive-monitor tests plus fallback policy checks passed 3/3. Passive monitoring did not start or repeat the failed transport. This does not yet prove the entire native-client workflow under every restricted mode. Continue with broker denial and allowed cheap operations. Native goal API exposes status updates only, so steering acceptance criteria were added to task_inventory of plan_e2840d6c5f47 (successful request req_366d73d7b681). Original goal remains active.

## Routing default correction and live path check (LAH-048)

`RoutingEngine()` previously selected `qwen2.5-coder:3b` without a configured fast role. Changed missing/empty role to a deterministic decision with empty target, zero confidence and an explicit reason. Configured routes remain unchanged. Focused routing tests passed 9/9. Broker policy tests passed 2/2 and distinguish unknown commands from denied commands. These tests do not prove execution of every native fallback path.

Current effective config selects MiniCPM for fast/draft/background, Basalt STQ3 for heavy/reasoning/general/OpenCode and Qwen NVFP4 for vision. Read-only filesystem check found the configured STQ3 pack absent and its executable present. No model was loaded or substituted. Explicit benchmark requests still accept a literal model name in `BenchmarkRunner.run`; the existing shared benchmark source has other owners' edits. Retired alias rejection and remaining hardcoded defaults require coordinated review. No benchmark was run.

## Speculative model defaults (LAH-049)

VRAM status and speculative pairing previously invented Qwen model names when fast/draft roles were absent, including on unavailable telemetry. Changed all six defaults to empty strings. Pair configuration remains false until both roles are explicitly configured. Added assertion for missing draft. VRAM telemetry validity and balancer tests passed 45/45. This is checkout evidence using controlled telemetry.

The explicit benchmark path still forwards a supplied model name to generation. Its source is concurrently modified by another owner. A safe policy for retired names must be integrated with that owner’s changes and the actual hardware/profile scope. No benchmark or model load was attempted. Existing capability metadata for historical model names is not proof of an active route.

## Restricted hardware subagent defaults (LAH-050)

CPU, integrated and low profile defaults still contained legacy Qwen subagent model names. Replaced these with disabled, empty advisory profiles. Effective hardware profile resolution can still populate explicitly supported roles and operator overrides. New static profile regression passed 3/3, and focused resolved hardware profile tests passed 19/19. No model was started. Explicit benchmark alias enforcement remains open because benchmark.py has concurrent changes.

## Retired benchmark admission (LAH-051)

Added a narrow pre-dispatch rejection for the retired Qwen 2.5 Coder 3B benchmark name and its known Q4 alias, including case and surrounding whitespace. Both hardware and T12 entry points reject explicit names and resolved role defaults before runtime/scheduler calls. This preserves existing benchmark changes. Five new cases and the timeout identity cohort passed, 24/24 total. No real inference ran. Other explicit model names remain subject to normal runtime policy. This guard applies to all installations using these entry points; it does not cover unrelated inference entry points or prove provider-level enforcement.

## Passive transport fallback fixture (LAH-052)

Added an isolated host fallback fixture with a refused passive desktop request and a separate read-only local file operation. It verifies `request_not_sent`, no unknown outcome, no autostart and one passive transport attempt. The test passed 1/1. Ordinary GET can retry a proven unsent request once, so the first fixture expectation was incorrect and was corrected to exercise the passive contract. This is a host-side example. It does not prove a specific external agent follows the generated fallback instructions or grants native permissions. Broker denial tests are recorded in LAH-048.

## Observability traceability (LAH-053)

Current source review connects `preprocess_status.py` phase counts, measured flag, ETA, progress age and waiting reason to desktop `records.rs` project columns and `tray.rs` summary. The existing `project_inventory_surfaces_progress_and_index_health_metrics` fixture asserts the desktop column projection. `test_preprocess_phase_progress.py` covers phase-local progress and unknown denominators. `test_preprocess_observability_projection.py` covers admitted steps, unknown versus zero counts and live counters. `test_preprocess_index_detail.py` covers unknown external index detail. These are source links to existing fixtures; the historical 21/21 result was not rerun. Live Projects UI readback in LAH-047 showed waiting and completed states. Actual live ETA progression and all 39 original hunks have not been independently proven by this source review.

LAH-051 follow-up. Hardware benchmark now resolves configured role names before checking the resolved model against retirement policy, matching the T12 path. Previously `fast_code` was forwarded as a model name. Added rejection and successful role-resolution fixtures. Seven focused tests passed; the broader benchmark and timeout cohort passed 64/64 before the final positive fixture was added.

LAH-051/052 follow-up. T12 contract and retired model tests passed 26/26. Added ambiguous transport regression: a command POST with unknown outcome reports `outcome_unknown=true`, `retryable=false` and is sent only once. Passive/ambiguous transport fixture passed 2/2. Host-side enforcement remains dependent on the external agent.

## Deferred hardware feature discovery (LAH-054)

A combined routing regression run found 246 passed and two failures for explicit high/HIGH profiles with deferred hardware inventory. Manual semantic actions disappeared because no resolved text role was present in the transport configuration. Updated feature discovery to retain task actions for deferred explicit text-capable profiles, while keeping `_text_route_configured` and `has_any_model()` separate. Runtime still checks actual model availability. CPU and integrated profiles do not gain this deferred route. Focused feature and regression tests passed 124/124 after the change. The full combined cohort has not been rerun since the fix.

## Routing cohort and host-specific benchmark policy (LAH-055)

The first combined rerun found 246 passed and six failures because the benchmark retirement guard was absent from the shared source. Restored the guard at both benchmark entry points, scoped to AdamPC to retain model selection on other hosts. Eight focused tests passed, including a different-host policy check. The combined routing, hardware, VRAM and benchmark cohort then passed 253/253. This is isolated source-test evidence. No model was loaded or deployed, and provider-level admission outside these entry points remains unverified.

## Explicit feature opt-outs (LAH-056)

Added deferred-inventory regressions for `features.tasks=false` and `features.local_models=false`. Both suppress semantic task discovery without claiming a configured model. Deferred capability and independent transcription tests passed 11/11. This checks local feature projection, not a running provider.

## Benchmark role identity (LAH-057)

When both primary and fast roles were configured, the T12 default selected primary but labeled the result fast. Corrected the recorded role to match the selected default. The retired-model and timeout identity cohort passed 28/28. No inference was dispatched.

## Resident model identity snapshot (LAH-058)

`/api/ps` previously looked up installed digests independently for every resident row. It now compares against one complete installed inventory snapshot when the runtime exposes it. An incomplete or failed snapshot leaves identity unknown; it does not fall back to another provider lookup. Untagged names resolve to `:latest` without confusing a registry port with a tag. Legacy runtimes without the snapshot interface retain per-row lookup. The comparison shares the caller's monotonic deadline and rejects non-finite timeouts. Some provider inventory implementations do not enforce that deadline internally, so a hard wall-clock guarantee remains unverified. Snapshot, compatibility and HTTP model tests passed 54/54 using fixtures and loopback handlers. No live model was loaded or queried.

## Inventory deadline propagation (LAH-059)

The Ollama listing now passes the shared deadline to the interruptible, single-attempt `/api/tags` transport. The llama.cpp listing receives the same deadline, and tiered listing skips subsequent tiers after expiry. A successful llama.cpp fallback no longer marks a failed configured Ollama inventory complete. A loopback server deliberately withheld its response and the `/api/ps` projection returned 503 with unknown identity within the test bound. The focused inventory, HTTP and provider-availability cohort passed 125/125. This verifies the loopback transport path. Native provider internals and OS calls still lack a universal hard wall-clock guarantee.

## Desktop residency projection (LAH-060)

The status projection could discard malformed or loading rows while retaining a complete flag, allowing desktop labels to imply no models were loaded. It now marks such results partial and retains confirmed rows. Provider exceptions and malformed envelopes return unknown inventory. The desktop `resident_inventory` and diagnostic label consume these flags in source. Focused projection and status tests passed 20/20, with 79 unrelated tests deselected. This does not verify the installed desktop binary with the new backend change.

## Native fallback evidence through MCP (LAH-061)

An actual MCP repository-search call with an injected transport failure preserves the terminal, unsent response. An ambiguous transport failure also preserves `outcome_unknown=true`. Its `terminal=true` describes the ended client attempt and does not establish a known remote outcome. Native fallback must exclude unknown and in-progress outcomes even when terminal and non-retryable. Passive GET failures remain retryable and do not authorize fallback. The focused transport, policy and command admission cohort passed 19/19. Actual behavior of an external host agent remains unverified.

Follow-up: an explicitly replay-safe search can retry internally with the same request identity before returning its final result. An experiment disabling all ambiguous transport retries broke eight established replay contracts and was reverted. The expanded client transport and policy cohort passed 79/79. The no-repeat rule applies after the client returns an unknown outcome to the host.

## Installed desktop model browsing (LAH-062)

The running Local AI Hub desktop window showed Loaded models with “No models in memory”. Navigating to Installed models displayed 16 variants, including MiniCPM5 with llama.cpp and a 131072-token context. Filtering by `minicpm5` reduced the visible list to one variant. Opening its detail view showed the model name, reported library state, source and context. This is accessibility readback from the installed UI, not proof of actual model placement. A subsequent Technical details click was interrupted by detected user input and was not completed. No benchmark or model load was started. The search/detail view was left open.

## Basalt file change identity (LAH-063)

Basalt receipt identity previously used Windows creation time, which does not detect an in-place same-size rewrite with restored mtime. It now includes the native file change time using the same reader as the managed model cache. A real temporary-file rewrite with restored mtime invalidated the prior receipt. The Basalt identity and MiniCPM fixture cohort passed 28/28. Old receipts lack the new identity field and require explicit requalification before reuse with this source. No installed receipt or model was changed. Normal receipt checks remain stat-only.

LAH-063 follow-up. The explicit provisioning helper rehashes an older receipt once without downloading an existing exact artifact, reuses the upgraded receipt across five calls, and rejects a replaced file with a digest mismatch. Provisioning and identity fixtures passed 26/26. This is a temporary-file test, not a production requalification.

## Local preprocessing pipeline (LAH-064)

Added an isolated integration test using a real temporary Python/Markdown project, repository tools, SQLite stores and code index. It drives inventory, hashing, code indexing and lexical indexing in bounded steps, retrieves the indexed Python declaration with verified body, and reads the project status projection. Both source rows are present; the status correctly remains pending at the RAG phase. The test passed 1/1. Registration was seeded and scheduler admission was stubbed to avoid background work. No embedding, LLM card generation, live scheduling or desktop deployment was exercised.

LAH-064 follow-up. The same integration now edits and then deletes the Python file. Re-indexing returns the replacement declaration, rejects the old one, updates lexical text, and removes the deleted source row and declaration. The expanded test passed 1/1 in 2.43 seconds.

LAH-064 RAG follow-up. The temporary project now also exercises real RAG SQLite indexing and lexical search with a synthetic embedding provider. Re-indexing unchanged content does not call the provider again. Edited content replaces the old search result, and removing the path removes its result. Lexical searches do not call the provider. The expanded test passed 1/1. This does not measure embedding quality or execute any real model; RAG steps are driven explicitly outside the background scheduler.

LAH-064 scheduling follow-up. The test now drives `ProjectPreprocessor._step_rag` against the real RAG store, including its synchronization audit and processed-hash publication. The project workspace uses the actual RAG workspace identity. Initial indexing, unchanged recheck, edit and deletion all passed in the same 1/1 test. The background scheduler and embedding provider remain controlled fixtures.

The same test additionally removes a published RAG path while leaving the preprocessing hash intact. The synchronization audit detects the missing index row and restores its searchable result. The test passed 1/1.

LAH-064 failure follow-up. A synthetic embedding response with `outcome_unknown=true` causes the real RAG preprocessing step to raise `rag_outcome_unknown`. The provider is called once, the new file's RAG hash is not acknowledged, and no indexed path is published. The expanded integration test passed 1/1. This covers the failure boundary without invoking or retrying a real model.

## Persisted failure identity (LAH-065)

The RAG failure is now driven through the actual project failure recorder and status projection. Previously only the exception class survived in project status. The recorder now stores a bounded identifier and the status exposes `error_code` while the error is active. The integration checks the paused database state, zero retry deadline and `rag_outcome_unknown` in the status, with no second embedding call. A stale test schema and an expectation that reported unavailable index progress as zero were corrected. The focused pipeline, failure telemetry and status scaling tests passed 29/29. This is local SQLite and source evidence, with a synthetic embedding provider, without deployed UI or live inference.

The compact live status projection now preserves `error_code` as well. Its focused projection test passed 1/1. This verifies the status payload, not the installed desktop rendering.

## Missing Basalt pack before eviction (LAH-066)

Read-only filesystem inspection confirmed the configured STQ3 pack is absent while the configured executable and Python exist. The model preparation path now checks the selected pack and executable before querying inventory or evicting another model. A temporary-file test verifies the missing-pack rejection, no eviction or admission, and the missing-executable result. The focused Basalt preparation and experimental-role tests passed 33/33. No weights were downloaded, no STQ4 substitution was made, and no inference or deployment ran. The configured STQ3 route still needs its exact qualified pack to become usable.

## Safe configured fallback after missing pack (LAH-067)

The scheduler now preserves the specific pre-dispatch Basalt file rejection. Generation may try a configured alternate for an implicit model selection only when the rejection identifies the same missing-file reason, confirms no operation started, and carries no uncertain or partial outcome. Explicit model requests retain their failure. A real scheduler fixture and generation fixtures cover rejection, fallback, explicit selection and unknown outcome. The focused fallback and execution-policy selection passed 39/39; the scheduler and Basalt unit selection also passed 18/18 before the final guard tightening. No actual model was loaded or downloaded.

## Paused indexing error detail in desktop (LAH-068)

The desktop project detail now shows a bounded error identifier for an error-paused project, using the existing indexing-error display in the overview and project view. Manual pauses and recovered projects do not display historical codes. Rust syntax parsed successfully with `rustfmt`. Regression assertions were added to the existing desktop tests. They have not been executed because a separate release build was already running; installed UI rendering remains unverified.

LAH-068 follow-up. The exact two Rust projection functions were extracted and compiled with a minimal local JSON-value stand-in. Three isolated tests passed for error pause, manual pause/recovery and invalid-code fallback. The full desktop test and rendered UI remain unverified. Separate Cargo processes were active, so no additional Cargo build was started.

A second isolated Rust run compiled those same source functions against the existing real `serde_json` dependency. All three cases passed. This still does not exercise the complete desktop binary or its rendering.

## HTTP failure projection (LAH-069)

An isolated Local AI Hub HTTP server was started on an ephemeral loopback port with a temporary state directory and an inert model endpoint. A paused project with a seeded RAG failure was retrieved through both `/api/preprocess/status` and `/api/live/status?light=1`. Both returned `rag_outcome_unknown`, and the compact response omitted project stats. The focused test passed 1/1 in 11.89 seconds. No model inference, installed-service change or desktop rendering was exercised.

## Real scheduler fallback integration (LAH-070)

An integration test connecting generation to the real `AffinityScheduler` exposed a gap in LAH-067. Preparation rejection bypassed the generation callback, so its fallback marker was never set. The shared bounded rejection check now also runs on the scheduler result. The test verifies two preparation attempts but only one generation call, on the configured fallback. The focused scheduler and fallback cases passed 5/5, including explicit selection and unknown-outcome denial. Runtime model operations were synthetic.

## Missing pack at router construction (LAH-071)

Source review found that route construction rejected a missing pack before the new preparation guard could run, disabling the entire Basalt router. Construction now accepts absolute configured paths without requiring their files to exist yet. Preparation checks the pack, executable and Python before eviction. A real router-construction fixture verifies that a missing pack does not hide a second provisioned route, and that only the present pack appears in the listing. The focused provider, preparation and experimental-role tests passed 51/51. Hardware detection and files were fixtures; no weights or installation changed.

## Actual configured Basalt route and capability metadata (LAH-072)

Read-only construction from the local `config.runtime.toml` with actual hardware detection completed in 1.16 seconds. The router exists, the STQ3 route reports `basalt_model_pack_missing`, and its provisioned listing is empty. This used the runtime overlay alone, not the complete installed service configuration. The router's capability metadata now reports incomplete capabilities and the missing-file reason for an unavailable route. Focused provider, preparation and scheduler-fallback tests passed 33/33. No process or model was started.

Follow-up used `load_config(probe_hardware=False, include_capability_evidence=False)` to merge the actual local configuration, then constructed the router with real hardware detection. Fast/draft/background/context roles resolve to MiniCPM5, heavy/general/reasoning/OpenCode to STQ3, vision to Qwen 9B NVFP4 and preprocessing to Qwen 3.5 4B Q4. The STQ3 pack is still missing. This verifies configured identities, not installed provider availability or running-service configuration.

A single read-only local Ollama `/api/tags` request returned 14 identities. MiniCPM5 was present; the configured vision and preprocessing names were absent from that catalog. Separate filesystem inspection found the configured llama.cpp vision GGUF and projector, and the MiniCPM GGUF, in the managed directory. Catalog absence therefore does not establish vision unavailability. The preprocessing route's effective backend and physical model still require separate verification. No inference or downloads occurred.

Preprocessing follow-up. The actual configured Qwen 3.5 4B Q4 model has a registered artifact specification. Read-only inspection found its expected filename in `C:/AI/models/local-ai-hub/preprocessing` and `C:/AI/models/research/small-profile-models`; both sizes match the registry. `_local_preprocessing_artifacts` selected a local artifact set. This checks presence and size only. Hash identity, selected live device, and inference quality remain unverified. No files were moved or changed.

## Managed model hash lifecycle (LAH-073)

The actual llama.cpp managed asset verification method was exercised with small temporary files and a counted SHA-256 reader. Five alternating requests for two roles performed two hashes. A fresh process-cache instance required a new hash. Replacing the same role's bytes while restoring mtime invalidated the old digest; the new digest was verified and then reused. The focused test passed 1/1. This measures the verification method and simulated process-cache lifetime, without launching llama.cpp or hashing production weights.

## Preprocessing route selection on this host (LAH-074)

Read-only hardware discovery without OpenVINO reported the high profile and one NVIDIA adapter. With the merged local configuration and actual artifact paths, the native preprocessing selector produced a CUDA lane for Qwen 3.5 4B Q4. The isolated CPU selector also produced a CPU lane for the same model. Both returned configuration only. No native process, GPU inference, CPU inference, model qualification, or live fallback was performed. Actual device placement and quality remain unverified.

## Live artifact source provenance (LAH-075)

The live `local_ai_artifact` source action returned the requested current `basalt_provider.py` lines 385–405 with `complete=true`, no continuation, and SHA-256 `f74ce1839a12186942e9522e9cce9b775a8030ffd6844f32d1b3a53cc26f0eda`. A local file hash matched. This verifies the live source-slice route against this checkout at that instant. It does not establish that the installed service runs this source. The all-project Plan/Operations proposal remains owned separately and was not integrated here.

## Git MCP transport observation (LAH-076)

A read-only `local_ai_repo` `git_status` request failed at the host transport while sending to loopback port 11436. The tool returned an error without a structured terminal/non-retryable result. No identical retry or native fallback was attempted. A separate OS observation found a Python listener on that port, which does not prove MCP request health. The requested MCP Git result and comparison remain unverified. No service was restarted.

## Contradictory fallback evidence (LAH-077)

The missing-Basalt fallback guard now rejects malformed reason values and contradictory success, partial, incomplete, sent or dispatched flags. Eight new negative cases and the existing missing-pack integration cases passed together, 12/12. This is isolated source-level evidence without model execution.

## Installed all-project endpoints (LAH-078)

The newer owner checkpoint in `DEVELOPMENT_STATUS.md` records integration of the complete Plan/Operations route, superseding the earlier proposal-only state in LAH-075. Source inspection confirms the registered plan catalog and operation inventory HTTP handlers and desktop global-scope code exist. The owner reports 29/29 Python checks, 8/8 continuation/dispatch checks, 26/26 Rust tests and one isolated HTTP/desktop-bridge roundtrip. These tests were not repeated here.

One read-only request to each installed endpoint returned HTTP 200. `/api/coord/plan-catalog` reported `scope=all_projects`, `metadata_only=true`, `available=true`, `partial=true` and 20 project rows. `/api/operations/inventory?kind=work_orders&limit=1` reported 61 registered, 55 authorized, 6 excluded and 0 unchecked roots; its scope was partial. Full pagination, installed source identity and interactive native rendering remain unverified. No mutations or deployment occurred.

LAH-078 follow-up. To collect the previously omitted continuation cursors, a bounded read-only traversal fetched 7 plan pages to the end cursor. It observed 57 project rows across 55 distinct roots, with 61 registrations; `partial=true` remains appropriate for excluded roots. Operations pagination returned 348/348 async-job summaries across four pages, and zero work-order and swarm summaries in the authorized scope. All three scopes reported partial. No private payloads or root names were retained. This proves these observed installed responses, not exhaustive access to excluded roots or native UI rendering.

## Native all-project navigation (LAH-079)

In the existing installed desktop window, Plans across projects rendered an incomplete-results notice and its Next plans control moved to the following page. The first page displayed 20 checked projects and 61 registered; the next displayed 10 checked projects and a First page control. Work orders displayed “Inventory unavailable or scope changed.” A separate read-only installed HTTP request for `work_orders`, offset 0, limit 50 returned success, zero items, no continuation and a 64-character scope revision with `partial=true`. The source validator also requires the revision to contain lowercase hexadecimal characters. The cause of the UI discrepancy and installed binary/source identity remain unverified. No restart or deployment was performed.

The observed desktop process used `bin/desktop/8.2.1/local-ai-hub-desktop.exe`. A subsequent UI observation failed because the foreground window did not report a process ID. No further interaction or process manipulation was attempted.

## Rootless operation navigation (LAH-080)

Source review found that `read_after_navigation` returned at the repository requirement before calling the global operation refresh. It now routes Async jobs, Work orders and Agent swarms through the same rootless refresh as Plans. A regression test was added to the desktop test module. An isolated Rust harness compiled the actual navigation method with stubbed dependencies and passed 1/1 across all three operations, Plans, a repository-only view and pending-read suppression. Rust parsing and scoped diff checks passed. The full desktop regression test was not run because another serial Cargo build was active. Installed UI behavior after this source fix remains unverified.

## Real swarm store contract (LAH-081)

An isolated test created a swarm through the actual coordinator in a temporary SQLite database, then read the registered inventory with its real `CODING` state filter. The returned identity and state matched, and the private goal was absent. `tests/test_registered_operation_real_store.py` passed 1/1. Repository authorization was stubbed for the temporary root. No live swarm or agent execution was started.

## Real work-order schema (LAH-082)

The same isolated test module now also creates the actual work-order schema with execution disabled and inserts a synthetic row. The inventory returned its ID, state and task ID while excluding private task and result text. After explicitly closing the test SQLite connection, both real-store tests passed with exit code 0. No work was submitted or executed. Scope authorization remains stubbed.

## Real async progress schema (LAH-083)

The actual async manager created a temporary database with execution disabled. Synthetic queued and running rows verified zero for queued work, unknown progress for a previous attempt, and 37.5% for the current attempt. Private prompt text was absent. The three real-store tests passed together with exit code 0. No jobs were dispatched; repository authorization was stubbed.

## Installed telemetry report (LAH-084)

One read-only GET to `/api/telemetry/report?days=1&scope=window&error_limit=1&flush=0` returned HTTP 200 in 0.87 seconds. The report identified a one-day window and included summary, decision-grade, queue, route, privacy and runtime snapshot fields. No event contents were retained. This verifies response availability and shape only. Metric accuracy, completeness and installed source identity remain unverified. No flush or reset was requested.
