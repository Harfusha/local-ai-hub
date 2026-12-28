# Local Hub recovery verification

The legacy qualification-denial checkpoint recovery and model-policy suites
passed 64 focused tests. They cover re-entry for historical qualification
denials while retaining unknown outcomes and active claims. No live model was
invoked by these tests.

## Installed-candidate HTTP verification

An isolated installation of the wheel in `local-hub-core-acceptance-bruvlxxg`
ran the HTTP/MCP lifecycle, scope, feature and desktop parity tests against its
installed package. Eight tests passed. Wheel SHA-256
`afa59fb04dff1457e388a42dde3617a0689cbc8bfe0d0b701246c61b3c45ac82`.
The test output confirmed the imported repository scope module came from the
isolated installation. The existing managed service was left running.

The focused feature, scheduler and execution-admission source suites also
passed 205 tests. These checks do not prove physical model inference.

## Unavailable registration visibility

An isolated HTTP/MCP lifecycle test exposed a missing registration when a
registered directory had been replaced by a regular file. The inventory now
permits display of that unavailable registration when its parent is authorized.
Repository operations still require a directory, and redirects remain rejected.
Seven HTTP, feature and desktop parity tests and one scope test passed. This
source fix has not been installed into the running service.

## Update control and preservation

The installed package differs from the checkout in ten Python modules, mostly
Magnitude integration. The managed service controller also stops managed Ollama
and the supervisor stops managed llama.cpp on shutdown. A managed llama-server
process was present during inspection. No restart was issued under the current
instruction to preserve running applications.

The development installer now accepts `-SkipAgentConfig`, forwarding the
existing setup option so a Core update can preserve conflicting provider
configuration. Five isolated installer tests passed. This option does not
resolve the managed-service shutdown boundary.

## Second Core candidate

The newer candidate in `local-hub-core-candidate-l8jsynuz` matched all checked
source package files at build verification. Wheel SHA-256
`8a507d8f2d5ee86997b212a329d4805a2226931999fee2f39cf20391d5839835`.
All 703 packaged Python files matched the snapshot. Isolated installation
and imports succeeded. The focused Magnitude and task evaluation suites passed
135 tests. These are source and packaging checks, with no physical model run.
The candidate was not deployed while indexing and concurrent integration
work were active. The live Hub reported no active model, but the operation
inventory could not establish complete scope due to missing registrations.
This does not prove that a service restart would be unobtrusive.
The checkout subsequently changed in `magnitude_provider.py`, `mcp_wire.py`
and `task_qualification.py`. A new focused test passed for owned-process RAM
sampling and rejection of reused PIDs without listener discovery.

## Candidate build and concurrent changes

An isolated Core wheel built successfully with SHA-256
`fa473b9748797908bc5bb0f9cc227987fd884c8036324a60429b22a54569e2be`.
An isolated installation and imports of the scheduler, features, Ollama,
Magnitude provider and file identity module succeeded. The checkout changed
during the build in `magnitude_provider.py` and `task_qualification.py`, so
this wheel was not installed as the current master. No service restart was
performed for this candidate.

The focused Magnitude suite passed 59 tests after correcting the listener
fixture to use the base interpreter directly. Windows virtual-environment
launchers can create a separate listener process, which the ownership guard
correctly rejects. The guard was not relaxed. No model was loaded by these tests.

## Registry audit, 27 December

The paginated Hub inventory returned all 67 registrations at one inventory
revision. Five were running, six queued, 23 waiting, 26 stale metadata-only
folders, six missing and one complete. Of 35 checkout candidates, 33 had
pending content, one had indexed content and one was empty. These figures are
an observation during scheduling and do not establish full source coverage.

The six missing roots refer to Harfusha `harfusha-finish` and Shpotify
`shpotify-finish-integration`, `shpotify-finish-pwa`, `shpotify-goal-czech`,
`shpotify-goal-main` and `shpotify-runtime-logs-audio`. Read-only Git worktree
lists of the main Harfusha and Shpotify checkouts contain only their respective
main checkouts. No matching registered Git worktrees were available there.
The missing roots and metadata-only folders were preserved without fabricating
source or redirecting their registrations to different checkouts.

## Deployment boundary and unresolved reranking

The installed Core is the recorded source snapshot. Concurrent changes to
`scheduler.py`, `ollama.py`, `model_policy.py` and `magnitude_provider.py` now
differ from that snapshot and include further Magnitude integration work.
Those changes were left intact and have not been deployed or verified live.
The configured Magnitude route was not enabled for the recorded checks.

After the explicit reranking request returned an unknown outcome, the GPU
capacity status reported an auxiliary reranker lease. Its completion was not
confirmed. No lease was forcibly released and the request was not repeated.
The model worker can retain its capacity until its cleanup event is set.
GPU telemetry alone cannot establish that the worker has drained. Full
reranking and complete indexing remain unverified.

## Core snapshot deployment

The Core wheel was rebuilt from a separate source snapshot and installed into
the existing environment. Its SHA-256 is
`972f0f85ff5e0d5ad2a59bd21edad279ba6ef4598713b81e2d45b4bfa8d95e39`.
The managed Hub restarted successfully. Eight previously running checkpoints
were queued after restart with no pause or error. Installed scheduler,
Magnitude provider, Ollama and feature modules matched the snapshot.
Sixty-three focused tests passed. A test exposed and fixed a local import
shadowing `admit_transport` in the Ollama path. The Magnitude protocol test
was updated to cover the advertised bodyless load-plan contract. No Magnitude
model was loaded by these tests.

A subsequent bounded assist request `req_383588c7a5fb` reached its deadline
before any physical model call. The Hub was online with nominal VRAM pressure
and no external GPU reservation. Successful assist completion remains
unverified. All twelve reported capabilities were available without a mandatory
qualification receipt.

An installed-desktop Projects read initially failed after the restart. Desktop
inventory pages now request 25 records within the existing deadline and expose
the server error code. Fourteen focused tests passed. A subsequent installed
executable probe read Projects successfully. An explicit reranking request on
the restored fixture returned `reranker_outcome_unknown` after 24 seconds.
It was not replayed. The cause of the earlier Projects failure was not
conclusively established.

## Installed executable verification

The installed desktop SHA-256 is `c099fdc92623e0d13244e4836c3aba96f50aa2dad57bb5ff193e6597564b35e1`. Its explicit `--verify-installed` mode uses the UI's bounded transport to probe the live Hub, read Projects and import a marked synthetic fixture. The installed executable exited 0 and reported HTTP 200, two file references, two cards and two RAG chunks. Read-only inspection confirmed both fixture files matched their stored SHA-256 hashes. The report is `artifacts/build/verification/desktop-restore-e2e-20261222-01/installed-report-99fe42a8d56b404295b5e2b3e5d05e53.json`. A second invocation rejected the registered target before import. Interactive window navigation remains unverified. Previous executables and the autostart entry were retained.

The configured MiniCPM assist route generated 96 physical tokens for `req_25d261b1cfa0` and returned `model_output_truncated`. A subsequent bounded request was refused by VRAM admission before generation. The restored-fixture RAG search `req_296742a7cc08` returned one result. Its semantic component status was not retained, so this does not prove semantic retrieval.

The inventory after checkpoint recovery had 66 registrations, including two new synthetic checks. Thirty-four directories were checkout candidates, 26 contained only metadata and six were missing. Across all registrations, two were complete, seven running, two queued, 49 waiting and six in error. These are point-in-time scheduler states, with resource admission still enforced.

## Explicit checkpoint recovery

After inspecting the seven restart-paused RAG checkpoints and confirming their roots exist, scoped `preprocess_resume` requests succeeded for Shpotify, Scan2Cad, WoodTycoon, home-crypto, DRD-OS, the Shpotify Home worktree and hub-goal-candidate. Each returned queued inventory. This proves admission, not completion. Six other paused error records point to missing worktree directories. Their stored indexes were preserved.

## Installed desktop and inference checks

An isolated tray launch of the installed executable stayed alive for eight seconds. Only the test process was terminated. This does not verify interactive navigation or restore. A hardware benchmark on installed Ollama `qwen3.5:2b-q4_K_M` succeeded with one physical call, two generated tokens and about 1.60 GB observed model VRAM. Request `req_bc7ca9926811` reported 3.93 s TTFT. A separate assist request for that model was rejected before dispatch because it is not a configured assist model. No qualification receipt was required for the benchmark.

## Current indexing and route limits

The live RAG list returned 44 workspaces, including a running code index for this checkout. A separate read-only snapshot of the preprocessing registry contained 64 projects: 2 complete, 7 running, 2 queued, 40 waiting and 13 error. Seven error rows were paused with `checkpoint_outcome_unknown` after service restart. Six other error rows were also paused. These checkpoints were retained for explicit recovery. One waiting row reported GPU admission timeout. Counts change as scheduling proceeds.

A live delegate request selected the Basalt Qwen route and was rejected before generation with `basalt_inventory_incomplete`. The prior assist request also stopped during preparation. Neither proves successful generation. The inventory guard remains active. Existing incompatible RAG embedding spaces were preserved during restore.

The built desktop was subsequently installed by renaming the original executable to `local-ai-hub-desktop.exe.rollback-38c572f0e0074d658d1d51aed6418302` and using the installer at the original path. The installed SHA-256 is `916760eaf2e7e4c8d81d1d73385e62c30d9c94c1bc462b9b2770fce3f2887e83`. The Windows Run entry still points to the original path with `--tray`. The already running process continues to use the previous executable. The new installed desktop has not yet been verified interactively. No user application was stopped.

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

Autostart před aktivací byl ověřen pouze čtením. HKCU Run obsahuje položky LocalAIHubSupervisor a Local AI Hub odkazující na Hub. Existují service.managed a hub.owner.json, service.disabled chybí. Nový start po přihlášení tímto ověřen nebyl.

Aktuální /ready hlásil zdrojový fingerprint cf5e9dbb6d655f7dc944b73b21882280ba8762ac0c2d8090d59104633a140c7f, zatímco zdrojový strom při samostatném měření 49fac6fa9f61895a7e515a7bd1404ba5aaebdd4be1f77b2a450ffc94079ff3c0. Strom obsahoval souběžné změny. Identita živé služby tedy neodpovídala tehdejšímu pracovnímu stromu.

## 2026-12-26 — installed master verification

Master d5864741 built from a clean Git export. cf12efec subsequently fixed the desktop bridge source selection only; application sources match the installed build. The Windows junction inspection fix permits read-only current-version inspection of the canonical external model links. Actual migration and backup still reject links. Two Windows junction tests passed. Live state inspection found schema 24 and no migration required.

The first installer transaction failed while copying the virtual environment (Windows error 183). The original environment was restored from the recovery directory, the service restarted and pip check passed. A subsequent package-only installation succeeded with a file-level rollback copy. The clean wheel and watchdog were installed without network access. The managed service reported runtime fingerprint 3b31bb0e50ce1325e0bc059b481a7b5c0e40ff993e89256f939cbf4688591092. Installation ID, configuration hashes and HKCU autostart entries were unchanged. Rollback files and the failed transaction evidence remain under build/hub-candidate-d5864741e0782b88b2b83af3b0f265abc78e1cc2.

The installed desktop executable was replaced with the clean release build, SHA-256 fbc2b2d0c2470c881b72263d8955e9b60ef8fd88557b38feb1e6df6ab28283db. The prior executable is retained in the candidate directory. Build used locked offline dependencies, one job, LTO disabled and 16 codegen units. A new installed desktop window with isolated settings displayed live projects and indexing. An unrelated Windows Security prompt prevented interactive UI verification. The old desktop process was still running. Login-time autostart remains untested.

Live API witnesses included CUDA embedding HTTP 200, CUDA reranking HTTP 200, MiniCPM generation returning READY, and synthetic archive restoration of two files and two cards into a new workspace. Retrieval of normalize_path returned two results. The configured Basalt STQ3 pack is absent and generation returned HTTP 502 basalt_model_pack_missing. Explicit generic Qwen3.5 4B generation returned HTTP 502 model_preparation_failed; preprocessing inference is not proven. STQ4 was not substituted.

Indexing remains incomplete. The observed registry had 62 projects, six missing roots and 26 metadata-only aliases. Four projects were paused for unconfirmed outcomes. Read-only database inspection found 11 waiting projects with gpu_gate_busy and two with GPU admission timeout. These are persisted states, not proof of current GPU ownership. No reservations were force-released and no paused jobs were replayed. Continue with verified root restoration, safe GPU admission diagnosis and installed UI acceptance.

The installed Ollama catalog contained Qwen3.5 2B and 9B, but no configured Qwen3.5 4B tag. The Basalt research directory contained STQ4 and MiniCPM NVFP4, but no STQ3 pack. No model was pulled or substituted. Missing registered roots are five historical Shpotify worktrees and one historical harfusha worktree. Their identity cannot be inferred from another checkout. Preserve the records until exact roots or an operator-approved mapping are available.

The Windows Security firewall prompt belongs to Software Inc.exe. Leave its permission decision to the operator. Interactive Hub navigation and normal desktop restart remain unverified while the prompt is present.

### Qwen preprocessing route clarification

The canonical local GGUF exists at C:/AI/models/local-ai-hub/preprocessing/Qwen3.5-4B-Q4_K_M.gguf, with the expected 3,032,091,584-byte size. The generic generation request used a different path and failed. The live background status reports the CUDA candidate as unqualified or not running, with zero completed background batches and no recorded error. Actual preprocessing generation remains unverified. No provider or model was changed.

A runtime snapshot reported 6,243 embedded chunks, 11,073 reused chunks, 1,070 code-index files and 892 deterministic files since service start. GPU admission reported available at that instant. This proves indexing activity, and leaves per-project completion unproven. Global recheck_all would resume paused projects, including unconfirmed outcomes, so it was not invoked.

### Per-project installed inventory

Read-only live snapshot saved to ignored local artifact build/hub-verification/index-20261226-025649.json. Contains per-root phase, coverage, counts and unknown enrichment counts without source content. Of 62 registrations, 30 pending, 6 unavailable, 26 metadata-only aliases. All 30 pending roots had some RAG chunks. Two had unknown card outcomes. No root met the complete content-ready contract. This is a point-in-time snapshot, not completion evidence.

A bounded search of C:/AI/benchmarks and C:/AI/models found no STQ3 Basalt pack. Existing STQ4 remains untouched. Persisted file-card diagnostics also include 530 context-capacity failures and 310 unknown cancelled outcomes. Context failures need a pre-dispatch evidence-budget fix. Unknown outcomes require independent confirmation before retry. Shared source changes for those paths remain owned by their current editors.

### Installed vision admission witness

One synthetic PNG request to POST /api/task/vision selected qwen3.5:9b-nvfp4-vision and returned HTTP 503 vram_budget in 0.8 seconds, operation_not_started=true, retryable=true. No cloud fallback was requested. At the subsequent nvidia-smi observation RTX 5070 Ti reported 2,794 MiB free of 16,303 MiB. Other applications were active. The configured vision estimate is 11,531,203,584 bytes. Admission correctly refused under the observed resource pressure. No model was loaded or other application stopped. Vision inference remains unproven.

### Unknown card outcome reconciliation

Read-only inspection used installed card identity and validation rules with local configuration. Of 389 historical unknown card outcomes, 386 belonged to a different model or pipeline identity. The remaining 3 had no exact valid current cached card. A hash-and-model match alone existed for 159 rows but is insufficient to establish the current pipeline result. No unknown outcome was replayed or marked complete.

The installed card validator accepted 95 exact current-pipeline cached cards in read-only inspection. Their recorded model identities were 27 Qwen3.5 4B and 68 Basalt STQ3. Latest creation times were 2026-12-26 01:01 and 2026-12-25 07:38 respectively, before the current service start. These are historical validated cache records, not proof of new inference. Current pipeline also contained 73 terminal compact source/schema failures and 3 unknown outcomes.

### Real repository retrieval

Installed POST /api/rag/search on the registered Local AI Hub workspace returned HTTP 200 in 1.0 seconds for "PreprocessCardStoreMixin _claim_file_card_enrichment". Three hits included src/local_ai_hub/preprocess_card_store.py and tests/test_preprocess_legacy_qualification_retry.py. Reranking was disabled for this witness. The workspace remains pending and this does not establish full index coverage.

Reproducible read-only audit added in commit 421fd3f0. Run tools/audit_card_pipeline.py with the database path and --config config.toml. The focused synthetic test passed 1/1. Live execution reproduced 95 validated cached cards and distinguished current unknown outcomes from older pipeline records. This tool performs no inference or repair.

### Installed desktop inventory and UI boundary

The installed desktop Projects / Index inventory view displayed 42 RAG workspaces. Its Local AI Hub row showed Available, Recorded preprocessing: Waiting, 3,626 files and 251,406 chunks. This is a live UI observation, not proof of completed indexing.

The read-only registry/RAG comparison is saved in ignored local artifact build/hub-verification/registry-vs-rag-20261226-075453.json. At observation time the registry contained 62 projects; 26 had no matching RAG workspace (25 metadata-only aliases and one pending synthetic restore). RAG and registry counts describe different populations. No unmatched entries were removed.

The installed desktop bridge restored the synthetic archive into an isolated new target and retrieval returned two results. Interactive restore controls remain unverified: the foreground screenshot showed a Windows Firewall prompt for grant81.exe, publisher unknown. No firewall permission was granted. Resume interactive acceptance after the operator resolves that prompt. Missing STQ3 and unavailable historical project roots remain blockers; do not substitute STQ4 or replay unknown outcomes.

### Acceptance scope from Dot/Miguel handoff

The native goal interface exposes status changes only; its objective cannot be edited in place. This existing recovery plan records the expanded acceptance scope while retaining the original goal.

- Core: advisory model evaluations must not block configured usable routes. Retain authorization, resource admission, real capability checks and native client fallback when Hub is unavailable.
- Routes: verify MiniCPM5 15B Q4 for fast/draft/background/context relevance; Qwen4 35B Basalt STQ3 for other roles including OpenCode; Qwen 9B NVFP4 for vision; Qwen3.5 4B Q4 for preprocessing. On AdamPC, preprocessing must run on CUDA GPU; do not use CPU inference or CPU fallback for this route. A different, measured smaller profile applies only to hardware that cannot run the configured GPU route. Verify Laya NPU > GPU > iGPU > CPU and NPU embedding/reranking with valid fallback. Prove actual placement and inference, not just configuration.
- AdamPC local runtime override now sets `background_gpu.cpu_fallback_enabled = false`. `load_config(probe_hardware=False)` resolves profile `high`, model `qwen3.5:4b-q4_K_M`, and CPU fallback `false` from `config.toml` plus `config.runtime.toml`. The active Hub process and embedding lease were not restarted or altered, so the new setting is not yet proven active in the live worker.
- Fresh live status request `req_dbeb9161d743` returned Hub 8.2.1 online, profile `high`, no active model, GPU admission available, nominal VRAM, and MCP queue depth 0. This does not prove preprocessing-worker idleness or config reload. The process family is still running from the shared source checkout, so no restart was issued against that WIP.
- One bounded live `/api/benchmark/run` attempt for `qwen3.5:4b-q4_K_M` used CUDA-capable host, explicit 4,096 context, 64 output tokens, and a one-call budget. It terminated before dispatch with `model_preparation_failed` / `unclassified_failure`; model calls and physical calls were both 0. Telemetry request `req_20cc62e62165` records an HTTP 500 but no detailed trace row, so the exact preparation cause remains unknown. At observation time the GPU lease belonged to live `embedding:24824`; no CPU listener process was found. This is a failed live route attempt, not inference evidence and not proof the dedicated preprocessing CUDA route failed.
- The clean offline desktop build resumed from the partial target and completed for revision `bcfd59b78063c9cdbdf6056e6a3cb92fb2907dc4`. `cargo build --offline --locked --release -j 1` succeeded in 410.29 seconds. Binary: `C:/AI/benchmarks/hub-desktop-target-bcfd59b7/release/local-ai-hub-desktop.exe`, 20,281,856 bytes; reported and independently recomputed SHA-256 `b11de50c5f810b391a0ec459f74d1aac61ea1d1e1838f5523db535b81e18097e`. Build report: `C:/AI/benchmarks/hub-desktop-build-bcfd59b7-resume.json`. Rust emitted two deprecated `egui::Id::new` warnings and one dead-code warning. Installed desktop executable SHA-256 remains `2f78571dd77a1db2e915b5d540450523f1316665112cd522ab6c2fa62785ea6b`; it differs from candidate, confirming no installation occurred. This proves clean-source desktop compilation only. It does not bundle or update the running Python service, resolve the absent Basalt STQ3 pack, or prove installed UI/runtime behavior.
- Current exact STQ3 configuration still points to a missing `C:/AI/models/research/basalt-20261224/Qwen4-35B-A3B-STQ-3.000bpw-16GB.basalt`. A 21,763,354,624-byte `.restore-20261226.partial` file exists beside it; its completion and identity are unverified and it was left untouched. The configured Basalt executable and qwen4-stq3 identity proof files exist. STQ4 remains present but is not qualified as a substitute.
- The observed STQ3 transfer ended with status `failed`, detail `Safe stop: reserve, size or target collision`, at 23,664,783,360 of 28,511,192,485 expected bytes. Exact status artifact: `C:/AI/benchmarks/basalt-20261224/restore-stq3-20261226-status.json`. Its 45 GiB plus 512 MiB post-write reserve requires at least 5,823,681,957 more free bytes to write the remaining pack at current C: free space. Existing partial remains in place and unverified. No retry, URL inspection, reserve reduction, or cleanup of unrelated data was performed. Verify only after an operator-authorized space change and a completed transfer.
- Read-only root inventory at 2026-12-26 11:03 local time found 62 registrations, 56 existing directories, 6 missing worktree directories, 26 metadata-only aliases, 50,228 file references, 27 roots with zero references, and 45,656 references with card keys. Scheduler state: 1 queued, 8 running, 41 waiting, 8 error, 4 paused; one inventory generation remains pending. Two errors report `execution budget exhausted`; six missing-root errors have no detail. A separate bounded RAG audit reached its internal 15-second deadline after only 5 workspaces, so it does not establish full RAG coverage. Both reports are under `C:/AI/benchmarks/hub-project-inventory-*`; no index writes occurred.
- A later direct read-only snapshot still found 62 roots, 50,228 file references, and 45,656 card-key references. States had advanced to 1 running RAG, 1 running lexical, 6 queued Serena optional, 39 waiting RAG, 2 waiting Serena optional, 8 errors, 4 paused, and 1 queued inventory; one inventory generation remains pending. The STQ3 partial did not grow and no matching `curl.exe` remained. No index or pack mutation was initiated.
- Read-only install baseline confirms HKCU Run `Local AI Hub` still points to installed `8.2.1\local-ai-hub-desktop.exe --tray` and `LocalAIHubSupervisor` still points to the existing `tools\service_entry.py` launcher. `config.toml`, `config.runtime.toml`, `state\preprocess.sqlite3`, and `state\rag.sqlite3` remain present; preprocessing and RAG databases continued receiving writes from existing work. No install or registry/config/data mutation was made.
- Config preservation baseline after the CPU-fallback override: `config.toml` 5,593 bytes, SHA-256 `28772c876427ff486d18d29a2435db83473874df14f36b34afbcb28a091786b4`; `config.runtime.toml` 6,534 bytes, SHA-256 `72eeb62f881794196d832875a528e9bf7f40f5c806c8721dba2768841dcb417c`. Reuse these values for post-install preservation verification.
- Current installer preflight confirms `install.ps1` refuses any dirty source checkout. The required default branch is still `master`, now with 517 dirty/untracked paths. The verified desktop binary came from a clean Git archive, but the service and install script cannot be updated through this shared checkout without overwriting user work. No installer was run.
- Latest safe-space recheck found C: free 47,898,177,536 bytes, the STQ3 partial unchanged at 23,664,783,360 bytes, and no matching curl process. With 4,846,409,125 bytes remaining plus the configured 48,855,252,992-byte preserve threshold, completion currently requires another 5,803,484,581 free bytes.
- Remove implicit retired benchmark/default routes on AdamPC without removing capabilities on other hardware. Verify explicit benchmark selection. No automatic pulls. Validate static assets at startup or real weight replacement, not ordinary switching.
- Indexing: reconcile all 62 registrations with actual content coverage. Recover available roots without duplicate work; preserve six missing roots and metadata-only aliases pending identity evidence. Reconcile unknown outcomes before retry. Require per-project content-ready evidence.
- Installation: only a reviewed clean master with verified required packs; preserve settings, data, autostart and rollback. Never install shared unknown WIP or substitute STQ4 for missing STQ3.
- Desktop acceptance: exercise restore, indexing and real AI routes in the installed application. Record source, isolated tests, installed runtime and interactive UI separately. Firewall decision remains with operator. Coordinate shared WIP; do not overwrite other owners.

### Missing root identity check

The 26 records classified as metadata-only in the earlier inventory were checked on disk. All contained .serena directories, two also contained .local-ai-hub and one contained screenshots. None had a .git entry. No source tree was found at those roots.

Git worktree list on the existing Shpotify and harfusha main checkouts listed only their respective main checkouts. Branch name searches for the six missing worktrees returned no matches. This does not establish that the commits are absent from all backups. Preserve the registry and indexes until the original directories or exact recovery identities are available.

Per-root observations and Git worktree listings are saved in ignored local artifact build/hub-verification/root-recovery-20261226.json. The file records directory names only. Recovery identity remains unverified.

### Laya device discovery

Commit a363a436 fixes CUDA and XPU device discovery when the properties provide a name but the backend has no separate name accessor. Previously the accessor was evaluated eagerly and the device could be skipped. A synthetic discovery and priority test passed 1/1. This change is source only. Actual device placement in the installed desktop remains unverified.

### Auxiliary model settings

Commit 3e647595 prevents an explicitly empty embedding or reranker setting from silently selecting a portable default at inference admission. Missing keys retain the portable default. Nine isolated tests passed. No installed runtime was changed.

### Additional model storage check

D:/AI/models and C:/AI/models resolve to the same directory according to Windows file identity and Python samefile. A metadata scan of the alias found 4,917 files and no file matching the expected STQ3 pack size. Searches of C:/AI/downloads, C:/AI/cache and the user's Downloads found no matching pack name or size. No files were moved or downloaded.

After the auxiliary setting fix, the existing isolated tests for configured embedding without qualification and reranker microbatch/cache behavior passed 2/2. These checks used test doubles and do not establish device placement.

### Isolated CPU preprocessing route attempt

The source worker found the configured Qwen3.5 4B Q4 assets and the local CPU runtime. Two bounded synthetic attempts returned background GPU and CPU fallback unavailable. The second returned no CPU admission error and no CPU route error, consistent with yielding to foreground work before a CPU attempt. It retained the shared external GPU fence. No successful generation or device placement was established. The first attempt did not capture the detailed CPU failure. No model was downloaded and temporary runtime copies were removed after the owned workers closed.

### CUDA preprocessing correction

The installed package requested 65,536 tokens for the Qwen3.5 4B Q4 CUDA worker. The cold estimate was 12,380,049,072 bytes plus 1 GiB reserve. A fresh sample reported 9,298 MiB available and shared admission rejected the request. This was an allocation mismatch with the existing 8,192-token file-card policy.

Commit bcfd59b7 bounds native preprocessing presets to 4,096–8,192 tokens, matching the existing card policy. Four focused tests passed. A synthetic generation from the clean master source archive returned READY on CUDA0 in 17.03 seconds using 8,192 tokens. CPU fallback was disabled, local runtime binaries and canonical weights were reused, downloads were disabled, and the shared GPU scheduler admitted the request. This proves one isolated source CUDA generation. It does not prove installed desktop activation, full card quality or completed indexing.

The installed package still contains the old context allocation. No installation or service restart was performed. The missing STQ3 pack and shared uncommitted changes still affect full deployment acceptance.

A second clean-master CUDA check used the actual compact file-card system prompt and schema on a synthetic withdrawal function. Generation succeeded on CUDA0 in 18.23 seconds. The host expanded the cited source lines and the enriched-card validator accepted the result with two business rules. This checks one synthetic card and its schema and source spans. It does not establish general model quality or live indexing completion.

### Reproducible CUDA card acceptance

On 2026-12-26 the standalone acceptance script C:/AI/benchmarks/hub_cuda_preprocessing_acceptance.py ran against the clean Git archive at bcfd59b78063c9cdbdf6056e6a3cb92fb2907dc4. The Qwen3.5 4B Q4 synthetic file card passed the real enriched-card validator on CUDA0 in 25.82 seconds including setup and cleanup. CPU fallback and downloads were disabled. Shared GPU admission remained active. Evidence is C:/AI/benchmarks/hub-cuda-preprocessing-bcfd59b7.json. This is source-runtime evidence only; installed desktop and full indexing remain unverified.
### CUDA card database round-trip

At clean master bcfd59b7, the isolated preprocessing worker generated and stored a Qwen3.5 4B Q4 card on CUDA0. The persisted card passed the grounded-card validator. Total elapsed time was 21.44 seconds. Evidence: C:/AI/benchmarks/hub-cuda-persist-grounded-bcfd59b7.json. The script is C:/AI/benchmarks/hub_cuda_preprocessing_acceptance.py with --persist-card. The first run used the pre-storage validator and reported false for a stored card containing grounded metadata. The corrected check uses the same grounded validator as the write path. Both reports are retained. The test seeds one synthetic file reference and does not prove full project inventory, RAG indexing or installed desktop behavior. Production data was not modified.
### Isolated project indexing and retrieval

Clean master bcfd59b7 completed the real project preprocessor and RAG indexing for a synthetic Python project, then returned one search hit. The run took 86.11 seconds. Observed phases included inventory, hash, code_index, deterministic, lexical, rag, serena_optional, modules, project, hot_queries, diagnostics and complete. Search ran without the reranker. The sampled phase list does not prove file-card enrichment ran in this project; the separate CUDA persistence check covers that operation. No production project or index was modified. Evidence: C:/AI/benchmarks/hub-project-index-20261226T085933Z.json. Reproducer: C:/AI/benchmarks/hub_project_index_acceptance.py.

Earlier setup attempts failed before indexing because the temporary state was not initialized and the synthetic project was under the extracted installation root. Both were corrected. Windows retained temporary SQLite files from a failed attempt; cleanup was rejected by the command policy. These files remain under C:/AI/benchmarks/hub-index-acceptance-8ie0bkkh. Installed desktop, every registered project and deployment remain outstanding.
### Read-only identity of six missing project roots

Compared each missing root's existing file-reference hashes in the live preprocessing database against local Shpotify and Harfusha Git histories. The top historical commits matched all 32 sampled source paths for all six roots. Full matching among indexed paths was 1,470/1,493, 1,477/1,498, 1,490/1,506, 1,477/1,493 and 1,516/1,519 for the five Shpotify roots, and 237/243 for Harfusha. Blob-object search found exact historical objects for every indexed path except five: `tools/benchmarks/s2_recommendation_pool_measurement.php`, `public/assets/music.js` for two roots, `docs/FINAL_COMPLETION_PLAN.md`, and `tests/Browser/smoke.py`. Reports are C:/AI/benchmarks/hub-missing-root-identity-20261226T091059Z.json and C:/AI/benchmarks/hub-missing-root-blobs-20261226T091318Z.json. Scripts are C:/AI/benchmarks/hub_missing_root_identity.py and C:/AI/benchmarks/hub_missing_root_blob_manifest.py.

These are strong historical content matches, but they do not prove the full checkout tree or unindexed files are identical. The six target directories are empty. No checkout or index was rebuilt. The remaining unresolved references and unindexed content keep identity short of full restoration proof.
Follow-up checked each of the five unresolved indexed files against the current Shpotify/Harfusha main checkouts. Every available same-path file had a different SHA-256 from the historical index record. The local main checkout therefore cannot supply a byte-identical replacement for those references. This confirms those records must stay unresolved unless the corresponding original blobs or working trees are recovered. No files were restored and no hashes or index records were changed.
### Live index state reread, 26 December

A bounded read-only inventory of the current installed state database observed 62 registrations: 56 existing directories, 6 missing roots, 26 metadata-only aliases, and 27 roots with zero file references. Per-project RAG coverage observed chunks in 36 workspaces and none in 26. The scheduler states were 6 running, 41 waiting, 8 error, 4 paused, and 3 queued. These are point-in-time database observations, not proof of fresh content or retrievability. In the bounded per-reference join every root query completed within the audit limit; this flag means the audit reached its end, not that every source reference is indexed. The six missing roots retain stored file references and the historical identity results above. No production state changed.
Follow-up cross-reference search found the same content hashes for several unresolved Shpotify paths in other missing-root registrations, but no available same-hash replacement on disk. The current Shpotify and Harfusha main checkouts have same-path files with different hashes for every unresolved reference. Current Hub status endpoint returned online 8.2.1, high profile, nominal VRAM, GPU admission available, no active model. The desktop window is open but minimized. CUA state inspection refused to read it while minimized; this turn did not verify actual visible UI state.
### Inference transport qualification gate review

Reviewed current `execution_admission.admit_transport` and the explicit `qualification_boundary` in the shared dirty workspace. The qualification context is scoped to one explicitly reserved evaluation payload/provider and cannot be set by an ordinary client request. Its transport exception checks the exact budget, payload and provider. Normal installed dispatch still requires Hub-owned execution scope, exact configured route, valid context/output envelope and local-only policy where configured. I found no blanket requirement for a model qualification receipt in this transport function. This is a source review only. The files are concurrently dirty, so no change or test run was made. This does not establish that every feature, route, or UI surface is free of a separate gate.
### Targeted transport admission tests

Ran the two currently modified source suites `tests/test_execution_admission.py` and `tests/test_native_transport_admission.py` serially against the present shared checkout. Result: 36 passed in 6.37 seconds. Test names and assertions cover installed automatic and explicit routes with no model quality receipt, receipt revocation, exact model/provider/context matching, bounded budgets, local-only enforcement and missing execution-scope rejection. This is focused source test evidence. It does not verify installed runtime or all feature routes.
### Live configured fast-assist route

One bounded live assist request selected the configured `minicpm5:15b-a2.5b-q4-k-m` route but was rejected before dispatch with `vram_budget_after_unload` (HTTP 409, `operation_not_started=true`, `retryable=false`, zero physical calls). The request budget was one model call, 64 output tokens, no retries or switches. A subsequent live status read reported Hub 8.2.1 online, GPU admission available, nominal VRAM pressure and no active model. This shows status pressure telemetry does not ensure the selected 15B route fits its actual post-unload reservation. No fallback, context override, model load or GPU resource change was attempted. Request IDs: `req_444b11057b05` and `req_869fdb32fc96`.
A second single-shot MiniCPM route check used the hardware benchmark with context 4,096 and output 32. It also returned `vram_budget_after_unload`, `operation_not_started=true`, `retryable=false` and zero physical model calls. Request ID `req_de091706d12f`. Lowering the bounded context to 4,096 did not change admission. This confirms the live configured MiniCPM 15B foreground route is currently unavailable under the active VRAM reservation policy. No lower-tier model substitution or limit relaxation was attempted.
### MiniCPM admission diagnosis

The installed runtime overlay configures the fast MiniCPM model with an 11 GiB scheduler VRAM estimate (`11811160064` bytes), 131,072-token managed context, and GPU headroom settings that preserve the greater of 2 GiB and 20 percent. A bounded request with an explicit 4,096 context still failed `vram_budget_after_unload` before any model call. Live status reports only `nominal` pressure and omits the fresh byte budget, so current available post-reserve VRAM cannot be reconstructed from that status response. The earlier 9,083 MiB free sample is stale for this request. Evidence establishes that current admission rejected the model, not that the estimate itself is wrong. Limits were preserved.
At 09:23 UTC a fresh `nvidia-smi` sample showed RTX 5070 Ti total 16,303 MiB, used 10,510 MiB and free 5,486 MiB (3% utilization). The configured headroom is max(2 GiB, 20% of total), approximately 3,261 MiB, leaving roughly 2,225 MiB before the model estimate. The configured MiniCPM estimate is 11 GiB. This current host sample explains the rejection while preserving headroom. It does not identify which applications own every GPU allocation; `ollama ps` showed no resident Ollama model. No application was stopped and no reservation was changed.
With the 11 GiB estimate and the 3,261 MiB preservation reserve, admission needs about 14,525 MiB free. The contemporaneous sample had 5,486 MiB free, a shortfall of about 9,039 MiB. NVIDIA's per-process listing returned `[N/A]` for usage, so this check cannot safely attribute or reclaim the occupied memory. Any release of another application's GPU allocation is outside this turn's verified scope.
### Clean release build attempt

A clean offline release build was started from the complete Git archive at bcfd59b78063c9cdbdf6056e6a3cb92fb2907dc4, targeting C:/AI/benchmarks/hub-desktop-target-bcfd59b7. Before a release binary completed, process inspection found another owner compiling DRD-OS test binaries (`cargo ... -j 2`). The Local AI Hub cargo processes were identified by their exact target path and stopped; the DRD-OS build was left running. No compile error had appeared before cancellation. The report C:/AI/benchmarks/hub-desktop-build-bcfd59b7.json contains the partial compile log and cancellation reason. The target directory has only partial build outputs and no verified installable executable. Resume the clean build after the shared Cargo slot is free.
The clean build launcher now supports `--resume` against the existing partial target and writes a distinct resume report. Its syntax passed an AST parse. A new external DRD-OS Cargo build was active on the next check, so the Local AI Hub build was not resumed. The partial target remains outside the repository. No user-owned build was interrupted.
A read-only check of HKCU Run confirmed `Local AI Hub` still points to `C:\Users\Adam\.local-ai-hub\bin\desktop\8.2.1\local-ai-hub-desktop.exe --tray`, and `LocalAIHubSupervisor` still points to the existing Python service launcher. The installed desktop executable is present. No registry values, settings or backups were changed. The clean release candidate still has no executable because its build is incomplete.
At 09:31 UTC an active external GPU lease appeared for the embedding worker in the Hub process. Its lease renewed before expiration at the next observation, which confirms live owner activity. The lease reports an owner budget of 17,094,934,528 bytes. Its budget is not an observed per-process allocation and cannot be subtracted as if it were. No lease, worker or reservation was changed. Do not retry MiniCPM admission into this live reservation. The earlier 09:23 VRAM measurement predates this lease and remains separate evidence.
### STQ3 recovery update

The external restore status now reports `verified`, 28,511,192,485 bytes, SHA-256 `14b16ffb561d76d23ea2adb5700294f5392e88f6ac3ac967667fb97207a6457b`. The configured final path exists with the expected size. C: free space is now 21,103,271,936 bytes. The earlier missing-pack blocker has changed. The installer still requires an exact clean Git checkout and the shared master remains dirty. No installation was performed.
### Index recovery findings

Read-only inspection of current `projects.last_error` found RAG failures for `C:/Ostatní/MutagenApp` and `C:/Ostatní/home-crypto` with `execution budget exhausted: auxiliary_calls`. The Hub repository also reports a tensor batching error. `preprocess_registry.resume(root)` can reset a specific project, but manual resume also resets exhausted card attempts. The all-project resume clears pause flags. Preserve explicitly paused projects and reconcile live claims before any targeted retry. No resume was issued while the old worker configuration remains loaded.
The current working source defines separate `rag_index` auxiliary limits (8,192 calls and 134,217,728 input tokens by default). `tests/test_request_budget.py::test_rag_index_has_separate_bounded_bulk_auxiliary_budget` passed on the shared working source (1 passed). This does not establish that the running service uses this revision or that failed projects have recovered. The budget and preprocessing files contain concurrent edits, so their changes remain with their owners.
### Installed desktop and service update

The offline desktop build from `84c1f453eabc1abf71a164bb57b7a49b3221daea` succeeded. Desktop source trees remained identical through `78bb53bb`. The local installer installed SHA-256 `051221b7c1f37e52c41ffc0d644e631b7d7d4d526ea746cb139032bd34d48739` into the existing 8.2.1 desktop path. Windows denied replacement while the old desktop ran. A close request did not exit it, so its verified process was stopped before the successful installation. The service restart returned success with `hub_ready=true`, `ollama_online=true`. Both config hashes matched the recorded baseline and both HKCU autostart entries remained present. The desktop launch command succeeded. Actual rendered UI and interactive acceptance remain unverified.

After restart, targeted resume succeeded for MutagenApp and home-crypto, which had exhausted auxiliary budgets. Both entered `running` in the database; their old error strings still existed at observation time. Four explicitly paused projects were left paused. Completion and retrieval remain unverified.

Live foreground classification request `req_806b5e2f3182` selected MiniCPM5 15B Q4 and received HTTP 503 `vram_budget_after_unload` before physical inference. No retry or model switch was performed. Earlier malformed requests were rejected by argument validation before dispatch.
### Python package deployment verification

The first restart used the old package from the virtual environment. Built a wheel from Git revision `b08f7e15b962e54873f1626081c8c72d8a448fc1` and installed it offline with no dependency changes after stopping the service. Wheel SHA-256 `d694654ab90c660ff2071c300a799b8115c1b156847b78226bfd4df2e167a793`. Service start succeeded with `hub_ready=true`. All 680 installed Python files matched the wheel byte for byte. Effective CPU fallback is false.

The two resumed projects later had no current error and were queued or running. Latest read-only inventory showed 7 errors, 4 paused, 8 queued, 1 running and 42 waiting. Six errors are missing worktree roots. The remaining staging root reported `language routes returned different embedding spaces`. Preserve its index until embedding identity is resolved. No unknown card outcomes were replayed.
### Live retrieval acceptance

Live RAG search `req_32e46a076943` returned HTTP 504 after 26.1 seconds with `reranker_outcome_unknown` and `cleanup_unconfirmed=true`. No results were returned. Telemetry recorded an auxiliary embedding attempt, and a subsequent status snapshot reported sentence-transformers loaded on CUDA. It reported the reranker unloaded, which does not establish cleanup of the timed-out request. The search was not repeated. The live retrieval path remains unverified until the reranker outcome is reconciled.

### Master installation and live desktop follow-up

After the supported service stop completed, installed the offline wheel built
from commit `e4337319` (SHA-256
`c7f791d4a0eead9979481b860dcd55c3a31ec0c53ad937e6af08e54eb39d99cc`).
Service start reported ready and all 680 installed Python files matched the
wheel. The desktop source is unchanged since the previously installed build.
Both local configuration hashes remain at the recorded baseline. No model
downloads or permission changes were made.

After the old service stopped, a distinct live RAG search
`req_afa863d74550` returned three results in 19.6 seconds. Telemetry records
embedding and reranking attempts for the same request. The compact response
does not prove the contribution of each component to the returned ranking.
At the subsequent database snapshot, five projects were running, four queued,
42 waiting, four explicitly paused and seven in error. Six error roots are
unavailable worktrees; the remaining root reports an embedding-space mismatch.
No missing roots or paused projects were forcibly reset.

The installed native Overview rendered with Hub online. A click on Projects
was blocked by an unrelated Windows Firewall permission dialog for
`map77.exe`. No permission was granted. Interactive project navigation and
full desktop acceptance remain unverified until that dialog is dismissed by
the operator.

The installed MCP repository source action also returned a valid bounded
slice and continuation under the minimal response profile for
`preprocess_status.py` lines 1270–1278. This verifies the previously failing
projection on the installed service. The running master wheel does not
include subsequent uncommitted changes in the shared checkout.

### RAG identity recovery

Commit `36d3185e` adds one bounded retry after successful embedding calls
produce different spaces before publication. A second mismatch still fails
without publishing vectors. Structural identity checks remain unchanged.
The isolated incremental-index test file passed 38 tests, with 3 skipped
because symlinks were unavailable. The new cases cover stabilization and
continued oscillation.

The offline wheel from `36d3185e` has SHA-256
`f219a1996583bb0b766bd5126db096df391824ac9f8339a972215961e7c94268`.
The supported service restart succeeded with `hub_ready=true` and all 680
installed Python files matching the wheel. The previously failed staging
root was resumed through `preprocess_resume`, request
`req_99703aae070d`. Its database state changed to running/inventory with
pause cleared. Completion and resolution of the original embedding mismatch
remain unverified. Six missing worktree registrations and four explicitly
paused projects were left untouched.

The staging project subsequently reached `queued/deterministic` with no
current error. This is progress, not a completed full index.

A separate live hardware benchmark explicitly selected
`qwen3.5:4b-q4_K_M` via the Hub scheduler. Request
`req_69feae8cc7f1` returned HTTP 502
`model_preparation_failed` / `model_preparation: unclassified_failure`.
Inference attempts were reported unknown. No repeat was made. This
benchmark does not establish a successful current preprocessing inference.
Earlier CUDA preprocessing logs show Qwen3.5 generation, but predate this
installation. The current native desktop is still obscured by the unrelated
`map77.exe` firewall prompt.

Commit `dd6abf1e` adds the exception type for unclassified preparation
failures, using a fixed allowlist and omitting native exception messages.
The focused scheduler regression passed 1/1. The offline wheel
SHA-256 `9acb110259e085491dd92f97ce7f6b60559bbfea7497a3956b02774aa9873e7d`
was installed through a supported service stop/start. The service reported
ready and all 680 installed Python files matched. The staging root remained
queued without a current error. The previous benchmark was not replayed.

The committed master through `71525ae9` adds benchmark diagnostic
projection over HTTP and MCP, native Ollama identity checks, and desktop
registry pagination fixes. Four focused diagnostic/identity tests and 80
catalog, coordination, inventory and feature-gate tests passed on source.
The offline wheel SHA-256
`08117f650d192c09f45d4b66e153a8155825f1d11ea06d3a59b3178f04e82354`
installed successfully and the service reported ready. No new benchmark
was dispatched. New uncommitted changes remain outside the wheel.

### Installed master and remaining acceptance, 2026-12-26

The Python wheel built from master 43716362 was installed offline after the
supported service stop. SHA-256
`f63a425e53a860cf3366c3e6679b217f1a9cf078953cfc256fc2d7e6177b8b04`.
The service reported hub_ready=true, PID 65440 and supervisor PID 12904.
All 680 installed Python files matched the wheel. The native desktop built
from 5d6ea4d8 is installed and running as PID 51704. Its SHA-256 is
`78c2f4de54bd653b28c1f7568bdfa9608d3e260c71805f16391bb9bad82fe1e6`.
The Windows Run entry points to that executable with --tray. The earlier
desktop executable was retained under C:/AI/benchmarks/hub-master-3c6b9a88.
The later desktop cancellation control is source-only until the next build.

A restart fenced interrupted checkpoints. Read-only inspection of nine
deterministic roots found their existing source-index hashes matched the
corresponding inventory hashes. Supported scoped resume requests succeeded:
req_7c60d0dcffef, req_5116c5a8d6ee, req_51d497ff1e8a,
req_4bf90527732f, req_c4a8547a9ccb, req_5765463566a6,
req_f964e802b6ff, req_675fe3e3da29 and req_fe1485f3cac2.
This confirms admission, not completed indexing. Three RAG checkpoints
remained unconfirmed. Two of their projects contained running card claims.
Six missing roots and four operator-paused projects were left untouched.
One project still reported different embedding spaces. No GPU reservation
was forcibly released. The installed service has not established a new
successful end-to-end Qwen generation. Earlier isolated CUDA card evidence
remains separate from installed-desktop acceptance.

Interactive desktop acceptance remains blocked by the unrelated Windows
Firewall prompt previously observed. No permission was granted. Full indexing
and all real AI routes remain unverified. The source-only changes after
43716362 include further asynchronous admission and desktop cancellation
work. No further service restart was performed for those changes.

### Further scoped recovery and admission, 2026-12-26

Read-only inspection found expired historical file-card leases for Jellyfin
and WoodTycoon (last updates before the current service started). The
supported scoped resumes returned queued/inventory, unpaused, under
req_3548ff55bf39 and req_2e773bffcdab. The desktop-restore fixture had two
live files whose SHA-256 inventory hashes and raw SHA-1 RAG source hashes
matched the stored publications. Its scoped resume returned queued under
req_05bd978af7d5. None of these admissions proves completion.

DRD-OS retains an embedding-space mismatch. Its existing RAG chunks contain
two distinct space IDs (23,390 and 61,004 chunks); no vectors were deleted
or relabeled. Six registered roots are absent and four projects remain
explicitly paused.

A bounded live MiniCPM compression request was rejected before inference
with vram_budget (req_d6da5afc6d7b, zero physical calls). The RTX 5070 Ti
had about 9 GiB free and a separate diffusion process was active. No
reservation was released and no model was substituted. This is an admission
result, not proof of generation. Installed desktop acceptance remains open.

### Basalt pack recheck and live route

The configured STQ3 pack now exists (28,511,192,485 bytes). The local
execution proof matches the current pack, executable and six renderer files
using stat-bound receipts; no multi-gigabyte rehash was performed. This
supersedes the earlier missing-path observation. It does not prove loading.

A single bounded live reason request on the configured Basalt route returned
req_335603e137e6, native_plan_ram_reserve_low. Generation was not dispatched
and physical model calls were zero. At inspection Windows reported about
11.2 GiB free physical RAM and the GPU about 13.6 GiB free. No reserve or
resource cap was changed. No retry or model substitution was performed.

A live DRD-OS RAG search returned success (req_7a5a16eba8c7). Its matching
telemetry records a successful Harfusha/local-ai-hub-bge-small-en-v1-5-code
auxiliary embedding stage and HTTP search. This verifies one retrieval
request, without proving complete or single-space index coverage.

The installed native Overview is visible and reports Hub online. Interactive
navigation was blocked by a Windows Firewall dialog for unrelated auto91.exe
(unknown publisher). No network permission was granted. Raising the Hub window
did not remove the overlay, and the click was rejected by the UI controller.
Full interactive desktop acceptance remains unverified.

### Installed desktop and service alignment

Master ac2ef46e was built from a Git archive. The offline Python wheel
SHA-256 is f4635133bc438ac8fdfe16a2cd6499e255c9651b274e7d5c6ff64b61971dc0b1.
All 680 installed Python files match it. The native release built successfully
with three existing warnings and was installed with SHA-256
578c84eae733c39c497d8c2926ac46d4f01984e0ce76a3691a8a4152d2b48e1b.
The old desktop and prior Python wheel remain in
C:/AI/benchmarks/hub-master-ac2ef46e and hub-master-43716362 respectively.
The service reports hub_ready and Ollama online. Both config hashes match
their pre-update values and the desktop and supervisor Run entries remain.

The controlled service restart fenced seven formerly running roots. The
pre-update 62-root snapshot is stored outside Git under the new build folder.
For six code-index roots, the inventory/source comparison found no conflicting
hashes; the code-index worker selects missing or changed content hashes.
WoodTycoon was in the RAG phase. Scoped resume admissions succeeded under
req_503731f0405f, req_3e6a4e7cad8f, req_df7b7a805e5e,
req_e596fb860ad7, req_3628544b6d07, req_02b7558f2f50 and
req_75512ad4ae53. Admission does not prove completed indexing. DRD-OS
was also resumed after its live search established a reindex target
(req_5e01fac96b1d). Six missing roots and four operator-paused roots
were preserved. Native Overview opened online, but the unrelated firewall
overlay still blocked navigation. Full desktop and AI acceptance remain open.

### Shutdown checkpoint follow-up

The ac2ef46e restart fenced seven active roots despite a successful service
stop. Source now waits for preprocessing workers against a shared deadline,
retains their write resources while a checkpoint is unfinished, and reports
unconfirmed cleanup instead of silently treating it as clean. The HTTP server
allows up to 12 seconds for cooperative shutdown within the supervisor's
15-second grace period. This follow-up is source-only.

The isolated shutdown, resume durability and close-phase tests passed 28/28.
The exact ac2ef46e archive also passed 21/21 isolated desktop project-bundle
roundtrip, offline recovery and durable-state migration tests. These exercises
used temporary state, not a production restore or interactive desktop.

Live MiniCPM compression req_7d32119f5cb8 made one physical model call but
returned output_truncated. A separate bounded request req_5593c0534218 was
rejected before dispatch by VRAM admission. No completed generation is claimed.

### Master 298e65b3 installation

The Python wheel built from the exact master archive has SHA-256
`a9ec2910812f39d965cc685c03835c6aa0a6d6d20c71740c9b8082a2959ef768`.
The supported supervisor stop, offline wheel reinstall and start succeeded.
All 681 installed Python files matched the archive. Desktop source did not
change since ac2ef46e, so the existing desktop binary was retained. Both
configuration hashes and the Windows Run entries remained unchanged.
The prior wheel remains under C:/AI/benchmarks/hub-master-01556edd/wheel.

The 62-root snapshot is in C:/AI/benchmarks/hub-master-298e65b3.
After the restart, all nine previously running or queued roots were queued
without a checkpoint error, and the scheduler resumed processing. A later
read showed eight queued and one running, 43 waiting, four paused and six
missing-root errors. This proves admission and checkpoint retention, not
completion of all indexes. Paused and missing registrations were preserved.
The effective runtime configuration disables CPU background fallback and
selects CUDA for preprocessing. GPU readiness does not prove a new successful
Qwen file-card inference; the latest recorded Qwen attempt predates this install.
Installed interactive navigation and full recovery acceptance remain open.

### Installed desktop navigation follow-up

The installed native desktop navigated from Repository knowledge to Projects
and Models overview. Projects displayed 62 loaded, 26 metadata-only, six
missing folders, and live file hashing progress (Hub online). Models overview
displayed no loaded models at observation time. Navigation now worked despite
the earlier overlay blocker. The screenshot showed 0 content-ready projects;
this is the UI's displayed classification at that instant. Full interactive
restore and GPU generation remain unverified. A later screenshot showed an
unrelated foreground application, so further UI interaction was stopped.

### Live MiniCPM compression

Installed MCP `compress` request `req_30dcbbef8d81` succeeded with
`minicpm5:15b-a2.5b-q4-k-m`. It returned the requested summary. The execution
budget reported one physical call, one model call, 595 input tokens, 195 output
tokens, no retries and no model switches. Cloud fallback was disabled. This
proves a completed local model route. The response did not establish exact
GPU placement, so no CUDA placement claim is made. A subsequent GPU sample
showed 13,218 MiB used and 19% utilization, with multiple llama-server processes;
it cannot attribute those measurements to this request.

### Live vision and Basalt reasoning

Installed MCP vision request `req_acfbb3e5d16d` returned success with
`qwen3.5:9b-nvfp4-vision` on the versioned overview screenshot. The result
identified the heading and navigation. Raw output artifact
`art_fcafefa0ef3f2d6fcf99fbd5` was returned. This verifies the vision request
and response, not exhaustive UI accessibility or GPU placement.

A separate bounded `reason` request for `basalt:qwen4-35b-a3b-stq3`,
`req_acb84b0a4b8b`, stopped in native planning with `native_plan_refused`.
The response reported zero physical calls and `generation_dispatched=false`.
The safe error category does not identify which native feasibility condition
failed. No retry or resource-limit override was made. Basalt generation
remains unverified.

### Basalt refusal diagnostics follow-up

Source commit f6d53c58 splits the previously ambiguous native planning refusal
into a refused feasibility verdict and an invalid device count. Neither path
admits inference. The focused Basalt runtime and diagnostics suites passed
53/53. This diagnostic change is source-only and has not been installed.

### Native plan refusal and cleanup classification

A separate plan-only diagnostic using the configured STQ3 pack, 262144 context,
NVFP4 and the existing reserves returned `ram` with one GPU. The exact runtime
validation then reported `Basalt RAM reserve low`. Physical free RAM at the
subsequent OS sample was 7.34 GiB. Resource limits were retained. No generation
was dispatched by the failed reasoning requests.

Source commit b9976c5b marks a native-plan refusal as unstarted only after
successful cleanup. Cleanup failures retain uncertainty. This prevents a
plan-only failure from fencing a GPU lease as an unknown inference. The focused
suites passed 55/55 after fixing a temporary-directory cleanup in the test.
This change is source-only; installed behavior remains unverified.

### Updated installed master 1f4a3d5d

The exact archive wheel SHA-256 is
`f1646e974e0626bebae49b7b41700903bcb18057af2da961b1b96b82d60ef17c`.
Offline installation and supervisor restart succeeded. All 681 installed
Python files matched the archive. Desktop source is unchanged from the
installed desktop release. Config hashes and both Windows Run entries were
preserved. The live Hub and Ollama reported online under
`req_ec5e5afa6b60`. The restart left nine roots queued, four paused and six
missing-root errors, with zero checkpoint errors at the first read. The
62-root pre-update snapshot and wheel are in
C:/AI/benchmarks/hub-master-1f4a3d5d. This does not prove full indexing or
successful Basalt generation.

### Live RAG after the update

DRD-OS semantic search `req_311893b1285e` returned
`source_read_uncertain`, no results and `fully_indexed=false` while the
project was in code indexing. The durable RAG metadata lists three uncertain
paths. All three existed at the subsequent filesystem check, including two
actively edited plan documents. Existence alone does not establish a successful
index read. The normal RAG index path retries uncertain paths and clears them
only after publication. No duplicate search or forced reindex was issued.

### Preparation outcome propagation

Source commit eff88ba5 propagates an explicitly confirmed unstarted model
preparation to the caller as `operation_not_started` and `request_not_sent`.
Unknown GPU or CPU outcomes still take precedence. The scheduler and Basalt
focused suites passed 63/63. This follow-up is not yet installed.

The three DRD-OS uncertain source paths were subsequently readable using the
bounded no-follow reader, but their current hashes differed from stored RAG
hashes. The normal index publication must refresh those records before they
can be considered current.

### Updated installed master a2581a1d

The exact archive wheel SHA-256 is
`8620662762e4c75369b38c753c2dde390576c4445e26fceaeF99532b9e2b8e2b`.
The offline reinstall and supervisor restart succeeded. All 681 installed
Python files matched the archive. Desktop source was unchanged. Config hashes
and Windows Run entries were preserved. The first database read showed eight
queued, one running, 43 waiting, four paused and six missing-root errors, with
zero checkpoint errors. The pre-update snapshot and wheel are under
C:/AI/benchmarks/hub-master-a2581a1d.

Source commit a2581a1d defers confirmed unstarted resource refusals without
spending file-card attempts. Scheduler and deferral tests passed 45/45. Live
resource recovery and successful new Qwen preprocessing remain unverified.

### Installed master 62b0a659

Built the Python wheel and native release from the exact commit archive. Wheel
SHA-256 `218181719953191de7985d1c9cc18f5aa66d481eb6bb420d3d60f729fe93b450`.
Desktop SHA-256 `361b7a573dcffdb5dc73b66b3aa8d731c109965e1c41b530313c0e2cb054bb21`.
Offline reinstall and supervisor restart succeeded. All 684 installed Python
files matched the wheel. Both config hashes, both Windows Run entries and all
62 registered roots were preserved. Previous desktop executable is retained
as `local-ai-hub-desktop.exe.rollback-62b0a659`. The wheel and pre-update
registry snapshot are under C:/AI/benchmarks/hub-master-62b0a659.

The installed native window displayed Hub online, Projects with 62 loaded
registrations and live hashing, and Models overview. At observation time no
project was content-ready. Four roots paused for unconfirmed RAG embedding
were resumed individually through the supported API after the prior Hub
process stopped; all four requests succeeded. Six missing roots remain
registered and paused. Completion of those resumed indexes is unverified.

The configured Qwen3.5 4B preprocessing route uses the dedicated CUDA policy
with CPU fallback disabled. The live background worker reported zero completed
sessions since restart and no server online, so fresh GPU inference is still
unverified. A real semantic search returned `req_f88e64c856a7`,
`reranker_outcome_unknown`, `cleanup_unconfirmed` and HTTP 504 after 24 seconds.
No duplicate search was issued. Reranker completion and release remain unknown.

### Installed master 3b25301a

The Python wheel was built from the exact committed archive, SHA-256
`e9303840bd92de610344b73680d60d6bacf30a85b4d19de2c549968efe9fdc49`.
The supported service stop, offline reinstall and service start succeeded.
All 689 package files matched the wheel. Both config hashes, both Windows Run
entries and all 62 registered root identities were unchanged. The prior wheel
remains under C:/AI/benchmarks/hub-master-62b0a659/wheel. The new snapshot and
wheel are under C:/AI/benchmarks/hub-master-3b25301a.

The only desktop source change since 62b0a659 is inside the `#[cfg(test)]`
module `global_visual_review`. The installed production executable remains
SHA-256 `361b7a573dcffdb5dc73b66b3aa8d731c109965e1c41b530313c0e2cb054bb21`.
The native accessibility tree reported Hub online. An unrelated Software Inc
Windows Firewall permission dialog covered the window, preventing reliable
interactive acceptance. No permission was granted.

The first post-start snapshot had 2 running, 21 waiting, 7 queued, 26 stale
and 6 missing roots, with zero content-ready projects and zero background GPU
sessions. Index completion, a fresh Qwen CUDA inference and desktop restore
interaction remain unverified. Shared uncommitted changes were excluded.

One distinct live compression request, `req_21dda9221560`, selected the
configured MiniCPM fast route. It returned `vram_budget` without text.
The configured estimate is 11,811,160,064 bytes. A subsequent hardware sample
showed 13,647 MiB free, while the balancer's earlier policy sample reported
8,965 MiB available. These samples have different timestamps and do not prove
admission would now succeed. The request was not repeated. The live GPU
resource limits were left unchanged.

### Installed desktop bridge restore

The desktop bridge imported `snapshot-ui-20261226-0105.zip` once into the new
synthetic target `restore-master-3b25301a`. HTTP 200 returned `complete`.
The registered target contained two file references, two cards and two RAG files.
Read-only SQLite inspection confirmed both stored source SHA-1 hashes match
the target files and the archive records. The copied source bytes also matched
the fixture. The new synthetic registration brought the total to 63. Native
window interaction remains unverified because of the unrelated firewall dialog.

### Live GPU and restored-project search

Installed Hub embedding request `req_58bd434b9f94` succeeded with
`Harfusha/local-ai-hub-bge-small-en-v1-5-code`, sentence-transformers on CUDA,
one 384-dimensional vector. Rerank request `req_c6ceb09f481e` succeeded with
`BAAI/bge-reranker-v2-m3`, torch on CUDA, two results.

Search `req_f481309439c6` against the newly restored synthetic root returned
two correct file paths in lexical mode. The captured response did not retain
the semantic fallback reason. The restored vectors exist in the archive and
database, but semantic ranking for this search is unverified. No search was
replayed. The Qwen preprocessing GPU route still has no completed session.

### Small registered project resumed

The waiting `vitkovskeNpc` project had 17 pending cards and no unknown card
outcomes. One supported resume request, `req_646f41f48a7d`, succeeded. A later
snapshot showed it running inventory with 17 pending cards. No force refresh
or repeated resume was issued. The installed scheduler reported background
admission available at the subsequent observation, with no background GPU
session yet completed. This is queue progress, not proof of Qwen inference.

### Installed master 37d8d20c

Built the exact committed archive, excluding subsequent shared WIP. The
Python wheel SHA-256 is `8952cb07abfb6ad4e6402bd15ae0318b7aaa9d190a68680ccdbef1cab4f115bc`.
The native release completed in 5m 35s with three compiler warnings. Its
SHA-256 is `51038ea600049e0fdd1cf30adae01180dc0563064e5b5a936c0ee24ac08c7d0e`.
Focused integrated tests passed 52/52. The supported service stop/start,
offline wheel installation and desktop replacement succeeded. All 690 installed
package files matched the wheel. Both config hashes, both Windows Run entries
and all 63 previous registered roots were preserved. Rollback executable is
`bin/desktop/8.2.1/local-ai-hub-desktop.exe.rollback-37d8d20c`. Previous wheel
remains in C:/AI/benchmarks/hub-master-3b25301a/wheel.

The installed paged Projects endpoint returned two rows, total 63 and a
continuation offset of 2. A later read-only database snapshot showed seven
running projects across hash, inventory and RAG. Six missing-root errors remain.
The native window displayed Hub online. A click on Projects was intercepted by
the unrelated Software Inc Windows Firewall permission dialog. No permission
was granted. Native navigation remains unverified. Background Qwen had zero
sessions at the first post-start snapshot, with CPU fallback disabled. New
Qwen CUDA inference and completion of all project indexes remain unverified.

### GPU preprocessing acceptance fixture

Registered one synthetic ledger project under
`C:/AI/benchmarks/hub-master-37d8d20c/cuda-preprocessing-e2e` using request
`req_4e7d0bf0ae66`. The first subsequent database observation showed
`waiting/inventory`, not a completed model call. No CPU fallback or forced
refresh was enabled. The installed configuration selects Qwen3.5 4B and disables
CPU fallback. GPU inference remains unproven.

Six paused missing-root registrations point to absent Shpotify and Harfusha
worktree source directories. Their parent directories contain no source files.
They remain registered for recovery. No replacement source was fabricated.

### Basalt OpenCode route admission

The configured STQ3 pack is now present at its exact configured path. Its
file identity and the engine identity match the existing `qwen4-stq3-v011.json`
proof. No 28.5 GB rehash or STQ4 substitution was performed.

One explicit OpenCode gateway request `req_b774e02ffc5e` for
`basalt:qwen4-35b-a3b-stq3` returned HTTP 503 with
`native_plan_ram_reserve_low` and `operation_not_started=true`. A subsequent
Windows memory sample showed 7.12 GiB free physical RAM and 19.19 GiB free
virtual memory. The sample is not the exact admission-time measurement. The
resource limit was preserved and the request was not repeated. Successful
Basalt inference remains unverified.

## Follow-up verification — 27 December 2026

- At inspection time, Git reported `master` at `b62060c5c2081d22903df23cb43f69106b5826f`, 102 tracked modified files, 3 untracked files, and no staged paths. No foreign changes or generated files were removed.
- Focused contracts for configured generation without task qualification passed 7/7. The fixture supplies a configured `models.general` route, so it tests qualification behavior without treating an absent model as configured. The installer candidate dry-run suite passed 3/3 in isolated temporary Git repositories; it did not install the candidate.
- Hub status: 8.2.1 online, Ollama online, no active model, profile `high`; current VRAM telemetry reports nominal pressure. A real request for `basalt:qwen4-35b-a3b-stq3` returned `native_plan_ram_reserve_low` before dispatch (`req_d553cebe8f94`). A bounded `assist` request selected `minicpm5:15b-a2.5b-q4-k-m` and was rejected before dispatch with `vram_budget_after_unload` (`req_80649bd7aa77`). Three embedding capacity leases were present; none was released. Successful live inference remains unverified.
- Current RAG listing reports 44 workspaces. Several are waiting or running and several registered roots are unavailable. This denominator differs from prior 60/61 snapshots. Full available-root completion remains unverified; no duplicate indexing request was submitted.
- The installed desktop process uses the `.venv` Python, but `local_ai_hub` imports from `site-packages` version 8.2.1. Installed `features.py` and `ollama.py` differ from this checkout; the installed package lacks `static_capability_surface.py`. The checked desktop window reported Hub online. Both Windows Run autostart entries remain present. Desktop archive restore in the installed UI remains unverified.
### Update attempt on 2026-12-27

The development installer refused to publish the Core candidate. State preflight
reported version 24 current on the current checkout. The next guard rejected the
installed Codex generation because `generated/capability-generation.json` and
the verified Codex plugin marker have different capability generation IDs.
Seven of eight Codex payload paths in the global manifest differ from disk.
The installer did not commit the payload. Preserve the existing files until
their ownership and intended generation can be reconciled.

The development source identity check now forwards the explicit dirty-source
option on repeated verification. The focused source identity tests passed
(19 tests). Desktop restoration of the synthetic archive returned
`rag_embedding_space_conflict` (HTTP 500), preserving destination state.
Successful desktop restore and installed Core verification remain open.
### Core package deployment

On 2026-12-27 the Core wheel was built from the current checkout and installed
with `pip --no-deps --force-reinstall` into the existing Hub environment.
The previous package was archived in the temporary wheel staging directory
`local-ai-hub-core-9e550fce2e2e4701a966e9a5f70fe356` under the user's temp directory.
The wheel SHA-256 was `385408df9cb121640bfa123501214ebba1375c076f39179c93e1a827d6ca1c6a`.
Installed `features.py`, `ollama.py`, `static_capability_surface.py` and
`preprocess_phases.py` matched the checkout. The managed `hubctl restart`
returned `restarted`, and the subsequent status reported Hub and Ollama online.
The full installer remained blocked by the Codex generation conflict. Desktop
binary and provider configurations were not replaced by this package operation.
Live inference, full indexing and desktop restore still require verification.
After the Core package restart, live request `req_8dc7c4ca3fd1` selected
`minicpm5:15b-a2.5b-q4-k-m` and returned HTTP 409 with
`model_preparation_failed` / `unclassified_failure`. Generation was not
dispatched. Runtime status reported `exception_type=other`. The request was
not repeated. Successful foreground inference remains unverified.
### Desktop release build

`cargo build --manifest-path desktop/Cargo.toml --release --locked -j 1`
completed successfully on 2026-12-27. The binary SHA-256 is
`916760eaf2e7e4c8d81d1d73385e62c30d9c94c1bc462b9b2770fce3f2887e83`.
The desktop installer could not replace the running 8.2.1 executable
(`WinError 5`, access denied). A copy of the previous executable is in the
Core wheel staging directory recorded above. The running desktop was left open.
Installation and verification of the new desktop remain pending.
Scheduler now reports `ModelPreparationNotStarted` as
`preparation_not_started` with `operation_not_started=true`. Previously this
typed exception could appear as an unclassified failure. The focused scheduler
test passed. This change does not establish that the earlier MiniCPM failure
was this exception and has not yet been deployed.
The scheduler update was deployed in wheel SHA-256
`6cd96ddf8a76349dc2fadc43f79dd4fa5a7181f82542ea624f8cd608223310f0`.
Managed restart succeeded and Hub reported online. Live delegate request
`req_f32e1529878e` selected `basalt:qwen4-35b-a3b-stq3` and returned HTTP 409
`basalt_inventory_incomplete`, with `operation_not_started=true`. No generation
was dispatched. Resource admission remains enabled.

### Installed Core and desktop verification, 2026-12-27

The operator authorized a controlled managed-service restart. The current
source wheel was installed into the existing Hub environment, with SHA-256
`1c9943bc897b8ac895bd21ef3e362cda69937f526fd38690747ef02ef2b01131`.
All 703 installed Python files matched the wheel. Managed start reported
Hub and Ollama online. Shutdown reported cleanup unconfirmed. The Windows
`LocalAIHubSupervisor` Run entry remained present. Existing settings and data
were retained. The full installer was not used because of the Codex ownership
conflict. Forty-eight targeted lifecycle, model and scheduler tests passed.

Live capability status exposed 12 available capabilities without mandatory
qualification. All-project index status at revision
`50af4cb1d7d65e1c8dd94857ce108b07595afd23688aaeb63525f03fd1c3d7ea`
contained 67 entries: 25 waiting, 8 queued, 1 running, 26 metadata-only stale,
6 missing paused and 1 complete. No available root was paused. Six registered
worktree roots were absent and could not be indexed. No substitute source was
created. The later restore registered one additional test project. Indexing
was still in progress at the time of this observation.

The installed desktop executable (SHA-256
`c099fdc92623e0d13244e4836c3aba96f50aa2dad57bb5ff193e6597564b35e1`)
passed its post-deployment restore verification. The report is at
`artifacts/build/verification/desktop-restore-e2e-20261222-01/post-deploy-report-2273b64503084477807c05758e89849a.json`.
Projects read returned HTTP 200 with two file references, two cards and two
RAG chunks. This verifies restoration of index metadata. The archive contained
only bundle.json and did not restore source file contents. A desktop bridge
page-size change from 25 to 100 resolved an inventory timeout for this run;
the focused parity test passed.

A live classify request timed out at the MCP transport with outcome unknown
and was not repeated. A separate Qwen 2B benchmark returned
`req_012f794c0af1`, `gpu-vram-estimate-required`, with zero inference attempts
and `request_not_sent=true`. The scheduler requires a usable capacity estimate
under shared GPU occupancy. A reranker lease remained present; it was not
forcibly released. Earlier actual Qwen inference was observed on the previous
installation. Successful inference on this deployment remains unverified.

### Follow-up deployment and live checks

A further synchronous assist call exceeded the MCP transport's 300-second
limit. The outcome was unknown and the call was not repeated. Bounded assist
now passes a 120-second generation timeout to the existing scheduler. Forty-two
focused assist tests passed. The deployed wheel SHA-256 is
`f574c38764e24a7adc8eef83ee7f18b334253c12ffd8d556d1c4864442ae7353`.
Compared with the preceding wheel, only `service_bounded_assist.py` changed
outside package metadata. Managed start succeeded, and Hub and Ollama reported
online. Other concurrent source changes were excluded from this deployment.

Hardware benchmark `req_8f1a327ade95` completed one observed Ollama inference
with `qwen2.5-coder:7b-instruct-q4_K_M`, 3 generated tokens, 9.18 s TTFT,
76.78 tokens/s and 4,647,592,917 observed loaded-model VRAM bytes at context
4096. This is a hardware benchmark, and does not establish semantic quality.
The installed extract request `req_77c51d66c324` returned a terminal
`vram_budget_after_unload` rejection before inference. No resource limits were
overridden. Successful bounded-assist generation remains unverified.

After restart the assembled inventory contained 68 registrations, 26 waiting,
5 queued, 4 running, 26 metadata-only aliases, 6 missing and 1 complete.
No available project was paused. Sampled metadata-only directories were empty;
these cannot establish source coverage. The missing paths and alias list remain
visible in the desktop inventory. The queue is asynchronous and full content
coverage has not been established.

### Current desktop and capacity follow-up

The installed desktop changed during concurrent work. Its observed SHA-256 was
`65ecd574c9429a1783a97cb2bf7b9e0552fe6bccedafd3b202b5aa19b08ce772`.
The actual executable completed a new isolated restore check with HTTP 200,
two file references, two cards and two RAG chunks. Report
`artifacts/build/verification/desktop-restore-e2e-20261222-01/current-report-179d8a79bc144f1981dec620b5b36fd8.json`.
This remains an index-metadata restore check.

A subsequent MiniCPM extraction returned `scheduler_caller_timeout` after
120 seconds (`req_4a8c1e9a0b32`). The scheduler reported one pending
cancellation, zero queued or in-flight jobs at the subsequent observation.
The extraction did not complete. The model was not retried. GPU resource
protection remains enabled.

### MCP, scheduler and checkpoint recovery follow-up

The current desktop binary had changed to SHA-256
`65ecd574c9429a1783a97cb2bf7b9e0552fe6bccedafd3b202b5aa19b08ce772`.
Its isolated restore passed with HTTP 200, two file references, two cards and
two RAG chunks. Report
`artifacts/build/verification/desktop-restore-e2e-20261222-01/current-report-179d8a79bc144f1981dec620b5b36fd8.json`.

A real asynchronous delegate with Qwen 7B was rejected because that model
was not configured as a text override. The configured MiniCPM delegate
`167168ccf67347759ff8e129ad34833e` initially reported an unknown outcome
for a pre-generation VRAM rejection. The scheduler now preserves the
not-started admission result. A new task
`79edb427e576441283dd052cfa0ac809` reached terminal failed with
`operation_not_started=true`, `outcome_unknown=false` and
`model_preparation_failed`. No GPU limit was bypassed.

The MCP client also failed status, result and wait calls because
`HubClient.post` did not accept the operational-policy metadata passed by
the adapter. The client now forwards it to the request layer. Job identity
and state survive both response projections. A real installed stdio MCP
session returned the terminal job ID and state successfully. The MCP
transport suite passed 35 tests, the mixed scheduler suite passed 12,
and the focused client and checkpoint tests passed. Earlier transport test
failures were resolved by configuring a synthetic text route in the isolated
test fixture and enabling the mocked review feature.

The installed wheel SHA-256 is
`02094bcb15d991909b5bb4be742999ad9589443baac4e2af7c725396be4b8008`.
The package was installed after the service controller confirmed the previous
Hub stopped. Hub and Ollama subsequently reported online. The wheel changes
were isolated from unrelated concurrent source edits.

The managed restarts left five projects with `checkpoint_outcome_unknown`.
The registered inventory was inspected and a scoped resume was accepted once
for DRD-OS, Pavel/klinika, hub-goal-candidate, shpotify-hailo-inference/Home
and the Hub checkout. Resume request IDs were respectively
`req_5978b2213fe4`, `req_010a0b7c3302`, `req_7b92a7229258`,
`req_290e6c401a3f`, and `req_5c08f196ef7f`. This rechecks inventory
without an operator-requested force refresh. Completion of those resumed
indexes remains unverified. Missing roots and metadata-only aliases remain
unresolved.

The final installed desktop verification passed after the wheel update.
Report `artifacts/build/verification/desktop-restore-e2e-20261222-01/final-report-8ef7603a3c5e42f2863ff1d7b37c294f.json`
records HTTP 200, two file references, two cards and two RAG chunks.
This fixture contains synthetic index metadata, not original project files.
A read-only inspection of the 26 metadata-only roots found 24 containing
only `.serena`; two also contained `.local-ai-hub` or screenshots. None had
project source files. Six other registered roots were absent. Restoring
their indexes requires the original source locations or restored source data.
The verification created one additional synthetic project registration.
The current desktop executable was observed with SHA-256
`a1676ccd0813089697e548350f9c3fa804ac84e6d51ee4a237a9e053c085e1d8`
and modification time 2026-12-27 21:20:43 UTC. The earlier executable hash
above refers to the previous observation. The installed Python package's
five updated modules matched the installed wheel byte for byte. The
`LocalAIHubSupervisor` current-user startup entry still points to the Hub
service entry point.

A live bounded classification of a checkpoint incident returned HTTP 503
(`req_8860a8859db8`) before model execution. The GPU total was
17,094,934,528 bytes and available capacity was 6,830,424,064 bytes.
The response did not report the required bytes. No model calls or retries occurred. Resource admission remains enforced. The installed
Ollama catalog did not list Mistral 95B. The local NemoChonk 95B Strata
reference directory contained tokenizer and documentation files only.
This does not prove availability of a runnable 95B model.

### Current master working-tree deployment

An isolated wheel was built from the current master working tree without
altering concurrent source changes. The wheel is at
`artifacts/build/verification/master-release-a7eb5615fde34ace9997ce2ae64b4451/wheel/local_ai_hub-8.2.1-py3-none-any.whl`
with SHA-256 `7787a0476193544cac01de6c97dd8c8c42dec1789a53061e5ab0068102ff1fa7`.
The focused suite passed 228 tests. A test fixture was corrected to declare
its configured text route. The managed service stopped, the wheel installed
offline and the service started. All 708 installed Python files matched the
wheel. This snapshot includes uncommitted work present in the checkout.

Post-deployment desktop verification passed with HTTP 200, two file references,
two cards and two RAG chunks. Report
`artifacts/build/verification/desktop-restore-e2e-20261222-01/master-report-673c21a0702343a88f1524bef8088ab9.json`.
This was a synthetic metadata restore. It added one registration.
The inventory at revision
`882085173fbeb1ba07fd526652c94e36230bfcff8e32f8c21c1c22e1be808ed0`
contained 70 registrations, 28 waiting, 2 running, 7 queued, 26 metadata-only,
6 missing and 1 complete. The complete entry was an empty verification fixture.
Full content readiness remains unproven.

The installed hardware benchmark `req_d72b60d92c8a` observed one Ollama
inference on Qwen 7B, 10 generated tokens, 106.14 tokens/s, 4.19 s TTFT and
4,647,592,917 loaded-model VRAM bytes at context 4096. RAG search
`req_84c7aac04e1a` returned the expected `ledger.py` in the small preprocessing
fixture. The response was not retained in full, so embedding and reranking
execution remain unverified. No runnable Mistral 95B was established.

### Native text admission follow-up

The configured native MiniCPM text route no longer requires a Fast delegate
or a 32K/64K context as a model qualification. The native profile still
validates supported contexts, text-only transport and physical limits.
Four new regression cases and 108 focused tests passed. The offline wheel
SHA-256 `c36c7e5cb58bb8fcc053812656759ce3bc70b71c0d708f109f46de7906cd9499`
was installed through the managed stop/start sequence. Its only Python
source difference from the preceding wheel was `service_generation.py`.
The installed desktop reported Hub online and Projects readable in
`artifacts/build/verification/desktop-restore-e2e-20261222-01/post-gate-report-d0a6b37e0d2745348826571fd0b9403f.json`.
The preceding full synthetic restore remains the restore evidence.

Post-deployment inventory revision
`6115fba2c05c7844fc1cfce9e3c73cdfa8b1ca16364fe03c55795e4377ae5938`
reported 71 registrations, 29 waiting, 7 queued, 2 running, 26 metadata-only,
6 missing and 1 complete. No checkpoint-unknown entry was present.
A live MiniCPM extraction made one physical inference but reached its
128-token limit (`req_ca06102e4457`). A separate summary request reached its
deadline before dispatch (`req_18225cc0e4b1`). Successful bounded assistance
remains unverified. A prior admission response's VRAM budget was the total
device capacity, not the model's required memory.

### Installed assistance and restore follow-up

Short extract, classify and summarize requests now disable implicit thinking
within their small token budgets. Explicit overrides remain supported.
111 focused tests passed, followed by 135 tests on the installed wheel's
source snapshot. The installed wheel SHA-256 is
`da7c7c70a9247319ede3f48ecaabdf7d660acca399b751e760b4e56ff6cb4e91`.
The managed service restart completed. Live MiniCPM extraction
`req_05aa30d4d586` returned the expected value 6 in 8.8 seconds.

The installed desktop full synthetic restore returned HTTP 200 and verified
two references, two cards and two RAG chunks. Evidence is in
`artifacts/build/verification/desktop-restore-e2e-20261222-01/assist-release-report-41b662f6aa2f47669d5ac2a8cc906aa0.json`.
This restores index metadata only, adds a synthetic registration and does
not restore missing source files.

### 95B model preflight

The local canonical store contains
`C:/AI/models/drd-os-text/NemoChonk-Nano-95B-A7B-Preview-IQ2_XXS.gguf`.
Its 29,718,532,096 bytes have SHA-256
`94871ab5ac1f5dee757dd244dbf304eb9788f3568918d660b581b0c8ea8a5988`.
GGUF metadata identifies nemochonk, 41 blocks, 512 experts and 10 used.
Preflight evidence is in
`C:/AI/benchmarks/hub-nemochonk95b-9cfdf20de8244c01bb02f53c5d29e07e/preflight.json`.
The installed llama.cpp library contains the architecture name. Successful
loading, Hub routing, quality and throughput remain unverified. Available
host memory was about 8.3 GB at preflight, and no GPU reservation was
acquired. No inference or model copy was started. The existing managed
preset verifies model hashes at startup, so adding this large asset directly
would also add startup I/O. Establish safe admission and deferred verification
before enabling a route.

The Harfusha deployment archive is a possible partial recovery source. Its
verified commit is available in the main repository, but its file set does
not establish identity with the missing indexed root. No source was copied.
Missing roots and metadata-only registrations still need original source
content or an independently verified equivalent before full indexing can be
claimed.

The existing GGUF CPU memory estimator returned no estimate for NemoChonk
at 4096 and 32768 tokens. Its header contains SSM state, an attention indexer
and hyper-connections. The estimator rejects these layouts without a validated
bound. See
`C:/AI/benchmarks/hub-nemochonk95b-9cfdf20de8244c01bb02f53c5d29e07e/gguf-memory-analysis.json`.
No model load occurred. An architecture-specific bound or verified native
placement is still required before safe admission.

The service was found stopped during follow-up. The managed start command
succeeded and live Hub status returned HTTP 200 with nominal VRAM pressure.
Preprocessing and accelerator dependency status still reported degraded.
The reason for the prior stop was not established.

### Additional live route checks

Vision request `req_e86d115dddce` stopped before inference with
`vram_budget_after_unload`. Default review request `req_4ee3b337d374`
stopped before inference with `native_plan_verdict_refused` on Basalt.
An explicit MiniCPM review `req_ed4bc5611300` also stopped before
inference. The returned admission recorded 4,346,517,168 available bytes
against 11,811,160,064 required bytes. It was not replayed.

A separate native Basalt GPU-plan-only check used the configured Qwen4
route and did not launch inference. The plan returned `ram`, with
3,831,083,008 host bytes available, and validation rejected it for
`Basalt RAM reserve low`. This was a base elastic plan, not an exact replay
of the scheduler's constrained plan. Evidence is in
`C:/AI/benchmarks/hub-basalt-plan-1b79f4642e104f4ba62157e28d6a091b/plan.txt`.
The installed preprocessing watcher source matches the checked-out source
and defers unstable project configurations without stopping the observer.
Older stderr records showed the previous unhandled exception.

After managed startup, the installed desktop probe verified Hub and
Projects in
`artifacts/build/verification/desktop-restore-e2e-20261222-01/post-restart-4f329983471f4a0b975c3c46ea36796b.json`.
Available memory and GPU leases can change. These rejected routes do not
prove successful vision or review inference.

### Configured fallback and desktop inventory follow-up

A confirmed model-specific VRAM refusal before dispatch can now proceed to
an explicitly configured fallback. Each candidate still passes its own
scheduler admission. Explicit model overrides, uncertain outcomes and
unconfirmed cleanup do not permit switching. No fallback mapping was added.
The focused fallback tests passed, including the real scheduler path.

The installed wheel SHA-256 is
`df8613705c4f122a5f75b63c8f19daa70de41e841427d6fa11952b3331490b2a`.
Its Python package differs from the preceding installation only in
`service_generation.py`. The managed service was restarted and the
installed fallback predicate verified. Successful live fallback inference
remains unverified.

The desktop project adapter now requests 25 records per page instead of 100.
Its focused tests passed. The installed desktop probe returned Hub online
and Projects readable in
`artifacts/build/verification/desktop-restore-e2e-20261222-01/post-page-limit-2757434de808471cae7c421bfe76e783.json`.
The preceding probe had returned `inventory_unavailable`.

A subsequent desktop adapter inventory returned 72 registrations and zero
invalid registrations. Statuses were 30 waiting, 3 running, 6 queued,
26 stale, 6 missing and 1 complete. The content summary identified
40 checkout candidates, 26 metadata-only projects and 6 missing roots.
Only 19 inventories were known, with 25,675 observed files. Full source and
card coverage was not measured. The complete entry was a verification
fixture. Existing queued and running work was not submitted again.

### Magnitude integration and installed follow-up

The installed Core now has an explicitly configured, opt-in NemoChonk 95B
route. The existing runtime configuration was extended without changing its
original 7,477 bytes. The route retains a 13 GiB VRAM cap, 2 GiB free VRAM
reserve and 6 GiB host reserve. Its model remains in the canonical model store.
The declared revision is operator supplied; upstream provenance was not
independently verified. Model bytes are verified before native launch.

The installed wheel SHA-256 is
`fa0cdc7a7047fb26cd781733f425e6bfa0b73adce10341d7d80b6bac64b26249`.
The managed service restarted. The installed desktop probe passed Hub and
Projects checks in
`artifacts/build/verification/desktop-restore-e2e-20261222-01/post-unload-db30635649a6454eb79d61caf1c895b8.json`.
The existing desktop executable and autostart were retained. The new unload
path checks the retained native service's fresh identity before stopping it.
Its focused provider and scheduler checks passed 87 tests.

The live 95B hardware benchmark `req_f885fc5f11f1` was rejected at model
preparation with `inventory_incomplete`. The response reported inference
attempt status unknown and was not replayed. No 95B throughput, answer quality
or successful loading is established. Earlier focused testing also observed
an intermittent mutable-provenance qualification test failure. That optional
qualification code is under another owner's active lease and remains an open
verification risk. A later focused run passed; it does not resolve the race.

Full indexing remains unverified. The last inventory included 26 metadata-only
and 6 missing roots, for which original source content or independently verified
equivalents are needed. Queued and running work was left undisturbed.

### Project page limit follow-up

The installed page endpoint now limits each status calculation to eight
projects and omits process-wide maintenance statistics from page reads.
Pagination still returns the complete authorized registration set with the
same revision checks. The desktop requests eight rows per page.

An earlier installed desktop probe failed with `inventory_unavailable`.
The new bounded diagnostic identified `status_read` with an
`OperationalError`. A separate read-only diagnostic found the registration
snapshot fast and the enrichment-enabled status calculation substantially
slower. The exact SQLite error code for that earlier failure was not captured.
The 24 focused tests passed. The managed service was restarted with wheel
SHA-256 `0cc607344cbb70f235c204ecac070b6d53930b10daddcb9741f0fe26df457a4b`.
The installed desktop then passed Hub and Projects checks in
`artifacts/build/verification/desktop-restore-e2e-20261222-01/post-cap-4664818552f84ba882467812cb367d08.json`.
One successful probe does not establish long-term stability or complete
content indexing.

### Installed recovery follow-up

Wheel `8462a50fdf31cfdee160fb7f719e86b11a4a81ef9c078cbe4219e4f55a5d71bd` preserves excluded registrations and fixes llama.cpp inventory identity. Focused inventory tests passed 22/22 and preprocessing tests 16/16. The installed desktop restored 2 files, 2 cards and 2 RAG chunks with HTTP 200. See `artifacts/build/verification/desktop-restore-e2e-20261222-01/recovery-report-17b366fe9cce4e8a8ef76de747ae7c0e.json`.

The subsequent 73-project inventory found 12 checkpoint errors. Ten available non-test roots accepted explicit resume requests, including the Hub root. Completion remains unverified. Missing and metadata-only roots require their original checkouts. A live MiniCPM request was deferred by GPU capacity admission with zero physical calls. No successful Mistral95B benchmark is established. See `artifacts/build/verification/installed-recovery-0e4fb6280e634e2c98ac3daac00d49b8.json` for installation evidence.


### Installed root identity follow-up

Wheel `4620a84517966c6480cdebddd8e956f7d364fbc088b068fdfdbe6de82fb1f44b` uses the launcher installation root and excludes build verification directories from background indexing while retaining registrations. The installed snapshot showed 11 paused build registrations, two preserved build errors and no non-build checkpoint errors. The installed desktop restore passed with HTTP 200, 2 files, 2 cards and 2 RAG chunks. See `artifacts/build/verification/desktop-restore-e2e-20261222-01/root-fix-report-db6453ec158441ec9f1de61adddc170c.json`. The 95B attempt `req_8af0ece65327` was rejected with `gpu_capacity_unknown`; `req_93c9eb6ab94e` reported an expired internal fence and absent owner. Explicit operator consent is required for release. No successful 95B inference is established.

### Final installed verification

The installed wheel `3d8098f1c4c869fe3e695eb7909bda68bdd16717ef78c3d1f84a7150222ed615` includes the matching Magnitude provider and verifies candidate identity before GPU admission under the existing deadline. Seven focused tests passed. The managed service was updated with existing state and autostart retained.

The installed desktop reported Hub online and projects readable in `artifacts/build/verification/desktop-final-10fffbab82f148cbb665b38a4a8befd0.json`. Earlier installed restore verification is linked above. The final index inventory revision `e13ea2fe01342e230a639bb84ee90d85b8f56aa87a031c5fcff3e5fdba12f89c` contained 74 registrations: 19 waiting, 7 running, 2 queued, 26 stale, 6 missing, 2 error and 12 paused. Two checkpoint outcomes remain unknown. Full indexing is unverified. Missing original checkouts cannot be reconstructed from metadata alone.

The operator authorized release of the identified stale GPU fence; the live reservation was already free, so no release was performed. The final 95B request `req_e881af768052` ended with unknown transport outcome. The durable benchmark history contains no successful corresponding result. It was not replayed. No 95B quality or throughput is established.

### Watcher recovery audit

Windows watchdog logs contain buffer-overflow notifications. Installed watchdog 7.1.1 emits `events_lost`, and the Hub handler requests durable inventory with a content recheck. Four focused watcher suites passed 12 tests. Historical `config_changed` dispatch exceptions are guarded by deferred reconciliation in the current source and installed registry. This does not establish that every live project has finished indexing.

The two `checkpoint_outcome_unknown` registrations in the final inventory are synthetic desktop restore fixtures under `artifacts/build/verification`, already paused. The 26 stale roots are metadata-only Codex worktree aliases. Read-only Git worktree listings for the corresponding main repositories did not identify those aliases as live Git worktrees. No revision mapping was established, so no substitute source was indexed. Six missing roots still require their original checkouts. Background external-index deferrals enforce scheduler admission and were left intact.

### Current master deployment and acceptance

Built the current working master into wheel `42db87c5defd1b9764049ba3a2218338caf771ef2fa6db98ecf9391c30542976`. The managed Core was stopped with GPU capacity free, installed offline and started. Existing state and settings were retained. The previous wheel remains available for rollback. The native release build succeeded with three compiler warnings. Installed desktop SHA-256 `b3bbc16dc86caa49588e99464464dedb43ff061b64e1303eb80411504e6cb040`; the previous executable is retained in `artifacts/build/verification/master-current-7308ba5ff4a74fceb7213f2581842cc2/desktop-rollback.exe`. No user desktop process was closed. An already-running desktop process may still use the previous executable until its next launch.

The isolated candidate passed 266 focused tests across scheduler recovery, GPU admission, project configuration and scope, feature parity, qualification bypass and preprocessing. The newly installed desktop restored 2 files, 2 cards and 2 RAG chunks with HTTP 200. See `artifacts/build/verification/desktop-restore-e2e-20261222-01/master-current-8bd960ec1b654a65a916af8021e18111.json`.

A real Qwen 7B Ollama benchmark completed with one inference, 3 backend-counted tokens, 71.92 tokens/s and 3900.17 ms TTFT. This short sample is not a quality evaluation. MiniCPM 15B request `req_06b11c52b5ab` ended after scheduler timeout with zero physical inference attempts. Mistral95B remains unverified. No uncertain request was replayed.

Post-deployment inventory revision `081cc5b6a3f34eb32063db78c311eb5063cf14c0f3b849d682f118c1ebfd561b` had 75 registrations, including the new restore fixture. Status counts were 22 waiting, 4 running, 3 queued, 26 stale, 6 missing, 2 error and 12 paused. Content projection reported 1 indexed, 42 pending, 26 metadata-only and 6 unavailable. Full indexing remains unverified. The two errors concern paused synthetic restore fixtures.

The Windows login entries for the managed supervisor and `Local AI Hub` desktop were present. The desktop entry targets the installed executable with `--tray`.

A bounded live RAG search (`req_f2058c6ef4d6`) returned results with degraded retrieval. The reranker was GPU-reserved and the embedding-space rebuild was pending. A single explicit root index request (`req_f2b45506a3b5`) was accepted as durable job `95e770dcaaf74671b7666bf3d7217bc4`. Its wait result reported running at `embedding chunks (192/16255)`. Completion is unverified. No duplicate indexing request was submitted.

The Hub-root index job ended with `source_changed_before_publish` and an unknown outcome. The source guard had rejected publication after a workspace change. The fix allows one rescan with cached exact vectors while preserving the original yield and cancellation callback. The job was not replayed.

Wheel `f9be3d137671a410c8c6aea40e8fd98b9f6adea7db3ee41c27adb4e8973dca36` was installed with the managed service stopped and started. The previous wheel remains available. The pinned wheel passed 68 targeted RAG and benchmark tests with 3 symlink tests skipped on Windows. The new background-yield test passed as part of 5 atomic-rescan tests against the isolated wheel.

The installed desktop again restored 2 files, 2 cards and 2 RAG chunks with HTTP 200. See `artifacts/build/verification/desktop-restore-e2e-20261222-01/master-rag-2a955f2166aa4e08ac653415953cf567.json`.

The separate Harfusha index job `ae577b782c08470d9d50f5bda6199068` last reported all 33,197 embedding chunks processed, with publication still pending. Its completion remains unverified. Deployment and further live indexing are coordinated by the designated deployment owner.
