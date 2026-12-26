# Local Hub recovery verification

## Retrieval follow-up

The live Hub RAG search timed out. Source now orders FTS candidates by the built-in rank column. On the existing 21 GB database opened read only, the equivalent query returned three rows in 1.34 seconds and the query plan no longer used a temporary ordering B-tree. 51 focused retrieval tests passed. This change awaits a runtime reload and live verification. The small-index request lost its tool handle during host generation reset, so its outcome is unknown.

The actual source `_search_fts_candidates` method against the same read-only database returned three matching paths in 0.914 seconds. A new regression checks that the query plan has no temporary ordering B-tree. All four FTS status tests passed. The running service predates this change and other owners continued modifying source, so no additional restart was performed.

## Compact card input

The live database contained 530 enrichment failures with the admitted-context error. Source now packs complete numbered lines for compact file cards within the prompt budget. Citation IDs remain unchanged and final resource checks still apply. The compact suite and new packing tests passed 41 checks. This change has not been loaded into the running service or verified against a new live model request.

Those 530 rows belong to the retired `qwen2.5-coder-prep-v4:3b` model. The configured Qwen3.5 4B route separately had 94 complete, 14 failed, 74 terminal failures, 3 unknown and 2 pending at inspection. No historical claims were reset. The compact prompt now also limits citation line IDs in the output schema to the supplied lines and accounts for schema tokens. Three focused checks passed after that change.

A simulated backend handoff exposed an additional schema-token overhead failure. The implementation now reserves that overhead before packing lines. The isolated generation handoff and three other focused checks passed. This is a simulated backend result, with no live model dispatch.

## Installation

The existing master checkout was used. The native release was built with `cargo build --manifest-path desktop/Cargo.toml --release --locked -j 1`. The installed desktop executable matches the build by SHA-256. Its previous copy is retained beside it as `local-ai-hub-desktop.exe.rollback-goal-20261226T001913`. The existing Windows Run entry still points to the installed executable with `--tray`, and `start-at-login=true` remains in the desktop settings. The installed window opened and reported Hub online. The service runs from the existing checkout and was restarted with `tools/hubctl.py restart`. The service reported version 8.2.1. Shutdown logged a helper thread timeout.

## Verification

- Installed desktop opened and displayed Hub capabilities, including 13 available to attempt and informational qualification evidence. The Projects view loaded all 60 entries; a prior refresh reported a bounded transport failure. At the final UI read, 13 were content-ready, 2 empty, 24 metadata-only, 2 indexing, and 6 needed attention.
- Focused feature checks passed 27 tests. Desktop tray startup test passed. Focused backup, installer recovery and HTTP recovery tests passed 70 tests. The isolated desktop project archive round-trip test now passes after correcting its monkeypatch target from the router facade to its `legacy_store` implementation. This verifies isolated archive export/import behavior, not a destructive restore over installed user data.
- The qualification harness integration test still fails because its synthetic evidence does not qualify; the candidate qualification check reports the same failing case. This is separate from runtime admission, which is currently advisory and based on runtime resource checks.
- A live 3B hardware benchmark reported 22 generated tokens and observed GPU allocation. Its response was truncated by the response budget. A separate configured text request was rejected for VRAM admission before generation. A reasoning request failed the native RAM budget before dispatch.
- Six available waiting projects accepted idempotent preprocessing registration. At the latest read-only database check, 30 projects were complete, 2 running, 22 queued or waiting, and 6 errored because their registered roots are unavailable. The latter records and their data were retained. Completion of all available indexes remains unverified.

## Remaining work

## Registry inventory

A read-only join of the 60 project records and file references found 54 existing directories and 6 missing directories. Of the existing directories, 26 had zero file references, including 17 marked complete and 9 queued. Most inspected zero-reference worktree directories contained only `.serena` metadata. Directory existence alone does not establish a checkout. The other available roots had 42,197 file references with card keys. These keys do not establish semantic enrichment or successful retrieval.

The missing directories are `harfusha-finish/harfusha` and the Shpotify worktrees `shpotify-finish-integration`, `shpotify-finish-pwa`, `shpotify-goal-czech`, `shpotify-goal-main`, and `shpotify-runtime-logs-audio` under `.codex/worktrees`. Preserve their stored indexes and registrations until their original checkout identities can be restored.

The reusable read-only `tools/audit_preprocess_inventory.py` uses the same metadata-only detection as the desktop. Run it with the path to `state/preprocess.sqlite3` to list each root. At the latest check, 15 roots outside the Serena-only category were complete, 6 running, 6 waiting and 3 queued. Two of those 15 complete roots had zero file references and need separate inspection. Another 24 directories contained only Serena metadata, including 15 marked complete and 9 queued. Six directories were missing. These counts can change while the scheduler runs.

After the synthetic restore, the raw registry reported 61 roots with 30 complete, 7 running, 7 waiting, 11 queued and 6 errors. Raw completion includes metadata-only directories and cannot establish successful source indexing.

Further inspection of the zero-reference `klinika-coverage` and `shpotify-release-candidate` roots found only Serena metadata and a Hub plan lock, plus an empty screenshots directory in the latter. The current detector does not recognize those combinations. They are not verified source checkouts. The later synthetic restore added one registration, bringing the observed total to 61.

Source detection now also recognizes the exact plan lock and empty generated directories, while retaining directories containing real files as possible checkouts. Eleven focused status tests passed. A read-only inventory using the updated source classified 26 metadata-only roots, 6 missing roots and 29 other directories. Of those 29, 13 were complete, 7 waiting, 7 running and 2 queued. This classification has not been verified in the installed runtime.

## Installed desktop archive check

The installed desktop exported the synthetic `desktop-restore-e2e-20261222-01/project` to a new `snapshot-ui-20261226-0105.zip`. ZIP integrity and the manifest checksum passed. It contained two file references, two cards and two search chunks. The UI target selection could not be completed after the Windows input helper reported `foreground window did not report a process id`; its activation retry failed as well.

The same desktop transfer implementation then imported the archive once into the new synthetic `restore-ui-20261226-0105` directory through the live Hub. HTTP 200 reported complete, two files and two cards imported. A read-only database check confirmed both restored reference hashes match the source files in the new target. The registry still reported running at inspection. This proves live backend import and desktop export, with the final UI import interaction unverified. No existing project was overwritten.

The subsequent live MCP RAG search returned `outcome_unknown=true` after transport failure, request `req_57bd66397e51`. It was not replayed. The service readiness source identity changed to `734ba304e33f91d1449a4d218aa6aa6eaaca23f40b3b1e2107597d84ddc4d546` during concurrent work. Its identity must be reconciled with the final release before claiming deployment acceptance.

## Native parser failure containment

The service log showed native access violations during Rust and C# module traversal. Source now splits failed isolated module batches within the existing deadline and an eight-attempt limit. Unrecoverable inputs remain uncached and are counted separately from syntax errors in graph results and exports. A fully unavailable batch still reports parser unavailability. Twenty-five focused parser, cache and graph tests passed, including simulated native failures. This contains the observed failure mode; the native crash cause and live indexing improvement remain unverified. These source edits have not been separately deployed.

## Preprocessing without a configured model

Module and project synthesis no longer implicitly select `qwen2.5-coder:0.5b` when the preprocessing route is unset. They use the existing deterministic summary path. Explicit configured routes remain available. Three focused checks passed. This is source and isolated-test evidence only.

An additional isolated project test confirmed the no-model project revision is stored and reused on the next step. The revision check now uses the same effective synthesis setting as the stored revision. Both no-model regression tests pass.

The original Shpotify and Harfusha Git repositories currently list only their main checkout. No matching registered Git worktrees were found for the six missing roots. Their original identities remain unresolved. No branch or worktree was recreated.

A read-only comparison sampled up to 64 indexed files per missing root, limited to 128 KiB per file. The current Harfusha main directory matched 25/64 hashes. Shpotify main matched 54/64 for the integration root and 50/64 for each of the other four. Searching the latest 100 reachable commits per repository found at best 15/64 for Harfusha and 48/64 for Shpotify. These samples disprove a direct identity match; they do not prove the original snapshots are irrecoverable. No registration was remapped. Recover the exact checkout or obtain operator approval for a new index identity before changing these roots.

## Hot-query fallback

At the latest read-only registry sample, 19 waiting projects reported `Embedding GPU admission timed out`. Source now identifies a pre-dispatch internal gate collision as `gpu_gate_busy` and uses the existing 10-second contention retry instead of the 60-second dependency retry. No GPU reservation is bypassed. Nine focused gate/retry tests passed; the live registry was not edited and runtime throughput is unverified.

Source now reserves part of the existing hot-query deadline for the same bounded lexical fallback used by RAG search. A successful lexical capsule records its fallback reason and does not launch a second semantic search through hybrid context. Unknown outcomes and refusals still stop the step. The focused regression and existing hot-query checks passed. This is source-only evidence; semantic coverage of the capsule remains degraded until a later refresh.

## Checkout-aware slot allocation

The live projects endpoint reported eight running slots but one executing project, with seven projects waiting for a slot. Source allocation now excludes missing and metadata-only roots, including queued roots under cooldown, and preserves their registrations and retry timestamps. An isolated in-memory copy of the live registry allocated seven running and two queued slots to checkout candidates; nine metadata-only queued entries became waiting in the copy. No live database rows were changed by this experiment. Eighty-seven focused scheduler tests passed after updating two stale test fixtures. Runtime deployment and actual throughput improvement remain unverified.

## Live AI route checks

Two distinct installed-service checks used synthetic input and the existing pinned local models. `/api/embed` returned HTTP 200, success, a 384-dimensional vector on Sentence Transformers/CUDA in 11.6 seconds. `/api/rerank` returned HTTP 200, success and two results on Torch/CUDA in 26.05 seconds. Response contents and ranking order were not retained, so relevance was not verified. These checks do not prove the new `auto` settings were loaded.

The installation drive contained approximately 70.0 GB of state files and 193.2 GB free at inspection. State includes approximately 30.9 GB under `models` and 21.6 GB in `rag.sqlite3`. This is a size inventory, not a consistent backup or proof of enough space for every staging step. `install.ps1` refuses dirty source. Concurrent Cargo/Rust builds were running; no installation or restart was started.

A single synthetic vision description request selected `qwen3.5:9b-nvfp4-vision` and returned HTTP 409, `mixed_managed_backend_unavailable`, after 31.13 seconds. No description was generated. The GGUF and projector files exist in the canonical model store; their existence does not prove backend readiness. The request was not repeated until the backend reported online. The service identity changed to `e67dc981b65f61783e637a1aea6be6f5a75486758f5c15edf0d39672b759b390` during this work, while the inspected checkout fingerprint was `36872752a0e053ba1f692396a408769e116217ebf0ab8b862da396334a16a756`. The latest status reported both device settings as `auto`, with embedding active on CPU and reranker not loaded. This does not establish a matching deployment.

After the managed CUDA backend reported online, a new vision request returned HTTP 409 `mixed_vram_admission_required` with `operation_not_started=true`. Source inspection found that the scheduler skipped the required admission callback when GPU capacity was shared. The source now forwards the callback in that case; it still checks fresh capacity and external leases. A regression test reproduces the shared-capacity case, and 64 focused scheduler tests passed. This fix is not verified in the installed service.

The local runtime overlay previously pinned embedding and reranking to CUDA. Both device settings were changed to `auto` to permit NPU-first selection and fallback. Loading the merged configuration confirmed `auto` backends and devices with OpenVINO priority `NPU`, `GPU`, `CPU`. The current shell's OpenVINO probe reported CPU and GPU only. Thirty focused accelerator tests passed. No service restart or live embedding/reranking inference was performed for this change.

Source now records failed RAG searches at INFO with bounded error code, stopped stage, fallback code and timeout/unknown flags. The diagnostic excludes query text, result contents and free-form errors. Forty-three focused metadata and deadline tests passed. This change is not deployed and does not establish the cause of the earlier HTTP 504.

One live RAG request against the restored synthetic project returned HTTP 504 after 12.08 seconds. Its response body was not retained, so the failing component is unknown. The request was not repeated.

Default bounded summarization selected the configured Qwen4 STQ3 route and returned HTTP 500, `model_preparation_failed`. The configured STQ3 pack is absent and the Basalt executable exists. Source preflight now reports `configuration/model_pack_missing` with `operation_not_started` before spawning any process. It preserves the resource admission checks and does not substitute STQ4. Fifty focused Basalt tests passed.

An explicit configured MiniCPM classification reached generation but returned HTTP 422 `model_output_truncated` at 64 output tokens. A separate 256-token attempt returned HTTP 503 `vram_budget`, `operation_not_started`, in 0.21 seconds. No completed semantic answer was established and no further attempts were made.

Verify scheduler completion and actual retrieval for each available root, diagnose the desktop transport failure, and verify configured inference routes when capacity permits. The isolated archive round-trip passes; an installed user-data restore was not attempted because that would overwrite live state. The checkout contains extensive pre-existing changes, so release provenance is the working tree at build time. No commit was made.

## Installed desktop inventory observation

The open Local AI Hub desktop window displayed Work orders → Operations across projects with “Inventory unavailable or scope changed.” The first HTTP probe accidentally targeted the llama-server port (12438) and returned 404. The correct Hub port (11435) returned HTTP 200 with a valid empty work-orders page and partial scope. The UI failure therefore remains unexplained. The checkout contains uncommitted desktop inventory changes. No UI action or deployment was performed. Verify matching desktop and backend identities and the UI request transport after an authorized clean release build.

The current checkout's read-only desktop JSON bridge returned `ok=true`, `success=true`, `kind=work_orders`, `total=0`, `scope.partial=true` against the live Hub. This verifies the checkout bridge and API together. It does not verify the installed desktop binary or its selected checkout.

Source indexing uses priorities 0 and 2. The GPU gate previously immediately deferred only priorities 0 and 1, so background priority 2 could occupy a worker for up to 120 seconds. Admission now uses the gate's configured foreground threshold. Six focused tests passed. No live throughput or deployment claim is made.
