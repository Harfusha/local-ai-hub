# Configuration

## Recovering an invalid runtime override

If the Hub cannot start because `config.runtime.toml` is invalid, use the installed Python environment to inspect the override without starting services.

```powershell
.\.venv\Scripts\python.exe tools\recover_config.py --config "$env:USERPROFILE\.local-ai-hub\config.toml" inspect
```

If `recovery_required` is true, use the returned revision for an explicit reset. The command validates the base configuration, preserves the broken override in a local `.bak` file, and rejects a changed revision.

```powershell
.\.venv\Scripts\python.exe tools\recover_config.py --config "$env:USERPROFILE\.local-ai-hub\config.toml" reset --expected-revision <revision>
```

The backup may contain sensitive settings. Keep it private and review it before removing it. Restart the Hub separately after recovery. Valid overrides are never reset by this command.

[Documentation index](README.md) · [Installation](INSTALLATION.md) · [Model capabilities](MODEL_CAPABILITIES.md)

[`src/local_ai_hub/defaults.toml`](../src/local_ai_hub/defaults.toml) is the source reference. Installed copies can place `defaults.toml` beside `config.toml`; do not edit defaults to customize an installation. The effective order is defaults → selected hardware profile → user `config.toml` → adjacent `config.runtime.toml`. Runtime overrides can therefore supersede a value in the primary file.

An explicit configuration path wins; otherwise `LOCAL_AI_CONFIG` is used, followed by an existing `~/.local-ai-hub/config.toml`, a source-root `config.toml`, and finally the home path with defaults when no file exists. Use the reported `_config_path`/doctor output to identify the file being used. Malformed explicit TOML and invalid transport/resource limits fail fast. Source implementation: [`config.py`](../src/local_ai_hub/config.py).

The snippets below are override fragments. A complete user/runtime file also needs:

```toml
[local_ai_hub]
config_schema_version = 1
```

Runtime accepts only configuration files stamped with `local_ai_hub.config_schema_version = 1`; defaults do not make an unversioned user file current. Setup creates a current-schema file for a fresh installation. When updating an existing installation, Setup migrates config and runtime overrides, verifies adjacent recovery copies, and stamps the current version. A fresh installation rejects unversioned or retired settings; run the updater before starting an existing installation with an unversioned config. Native desktop runtime overrides use the current schema marker.

Enabled Basalt routes must be declared under `basalt.models`, keyed by logical model identity. The updater converts the retired single-route `basalt.model` configuration to an explicit model entry while preserving its settings and recovery copy. Runtime rejects enabled configurations without a model mapping. Run the updater before starting an installation that uses the retired form.

## HTTP authentication

The HTTP server accepts loopback peers only and binds to `127.0.0.1`. Hub API credentials do not exist; loopback HTTP/MCP calls need no Hub token. The retired `security.api_token`, `security.supervisor_token`, `security.action_tokens`, and `security.api_token_permissions` keys reject by presence, including empty values. Retired user, tenant, and principal fields also reject by presence. The local request throttle defaults to 600 requests per 60 seconds; set `security.rate_limit_requests = 0` to disable that throttle. Explicit repository roots, operation contracts, revision/lease checks and confirmations still apply. `security.allowed_roots` is optional: absent means the local-owner policy, an explicit `[]` denies all roots, and a nonempty list confines root-scoped operations. Root paths must still be absolute, existing and free of redirecting links. See [Security model](SECURITY_MODEL.md).

## Telemetry and trace detail

`[telemetry].mode` is the single detail control: `off` disables persisted telemetry, `minimal` keeps aggregate request counts and fatal errors, and `full` enables detailed traces and endpoint latency data. The native desktop writes the canonical `telemetry.mode` setting (`full` or `minimal`); operators can also set that value in the active configuration. Trace retention and size limits, including `max_list_limit`, also live under `[telemetry]`.

The retired `[debug_traces]` and `[observability.debug_traces]` tables are converted during setup/update into `[telemetry]`; each changed config is first copied to a verified adjacent backup. Runtime config loading rejects these retired tables. Run the installer/update before starting a config that still contains them.

The retired `features.dashboard` flag is removed during the one-time setup/update migration and retained in the verified recovery copy. Runtime config loading rejects it. The native desktop is the supported graphical operator interface; CLI, HTTP and MCP remain available.

## Hardware

`[hardware].profile = "auto"` detects OS, architecture, RAM and NVIDIA/AMD/Intel/Apple graphics. Profiles are `cpu`, `integrated`, `low`, `balanced`, `medium`, `high`, and `max`. They tune model choices, context, concurrency and batching; they are presets rather than hardware locks.

MCP resolves `auto` with the same hardware detection as the Hub before
publishing its tool catalog. This probe can add time to the initial handshake
and runs independently of the daemon. An explicit profile skips hardware
detection in the MCP process.

### Optional experimental Fast plain-text model

Keep the ordinary `models.fast_code` model configured for structured output,
code completion, pipeline work and other unsupported requests. An operator
who has separately provisioned the exact MiniCPM5 Basalt DSpark route may
opt in to a distinct preference without replacing that role:

```toml
[routing]
fast_plain_text_model = "basalt:minicpm5-15b-nvfp4-dspark-pr3129"

[resilience.model_fallbacks]
"basalt:minicpm5-15b-nvfp4-dspark-pr3129" = ["<exact configured fast_code model ID>"]
```

Replace the placeholder with the actual ordinary configured model identity.
Omitting the setting or setting it to an empty string disables the preference.
The mapping must authorize exactly that ordinary Fast model, and the existing
fallback policy must permit it. An explicitly registered native route with a
32K or 64K text-only profile is necessary; a registered name or hardware
profile alone is insufficient. No assets are downloaded or started by setting
or inspecting this preference.

Selection is limited to direct, positively classified Fast code advisories
with an explicit output budget, plain text, no conversation/profile request,
and complete input fitting the conservative current policy. An explicit
model, a project-local override or unresolved project configuration, a
verified Laya decision, resident-first policy or substitution, a complex request or an
unknown fit preserves the ordinary route. The model is selected before
generation and cache admission; actual native identity and physical resource
checks remain downstream. Structured output, raw/FIM, preprocessing, tools,
images, pipeline and complex models retain their existing routes.

### Shared-memory iGPU and Intel NPU

The `integrated` profile targets shared-memory graphics and reduces model residency/context/concurrency pressure. It must not be sized from a nominal dedicated-VRAM aperture alone. Model roles and preprocessing are separate; use the current [profile matrix](MODEL_CAPABILITIES.md) rather than a second hard-coded model list here. Explicit overrides remain authoritative. For Intel iGPU generation, see [llama.cpp SYCL](LLAMA_CPP_SYCL.md).

Embedding defaults use `embedding_backend = "auto"` and `embedding_device = "auto"`. `nomic-ai/nomic-embed-text-v2-moe` (Matryoshka 256d) is supported as the unified target family via `llama_cpp` / `nomic_contract.py`, while `defaults.toml` temporarily retains `Harfusha/local-ai-hub-bge-small-en-v1-5-code` to preserve compatibility with existing 384d indexes until safe reindex and verified per-HW exports complete. Neural reranking has been retired. Routing probes installed provider runtimes and tries supported routes in this order: NPU, dedicated GPU, integrated GPU, CPU. Intel NPU/GPU uses OpenVINO (requiring ONNX -> OpenVINO IR with static shapes; CUDA GGUF is not an NPU format); NVIDIA uses llama.cpp CUDA / PyTorch CUDA; supported AMD ROCm builds use PyTorch's CUDA-compatible device API; and ONNX Runtime DirectML is a Windows fallback for detected DX12 GPUs. AMD Ryzen AI NPU is considered only when its Vitis AI execution provider is installed. Provider packages and drivers are optional and are never installed by the router. Missing Hugging Face weights stay cache-only by default; explicitly enabling `models.allow_hf_downloads` permits provisioning for supported non-ONNX candidates. ONNX candidates always require locally cached model weights. Active backend/device and route-specific cache identities keep results tied to the selected provider. Set a concrete backend/device to override automatic routing; CPU fallback remains available to `auto`.

Vision uses the normal configured model route by default. To choose CPU as the primary
placement, set `[model_execution.vision].device = "cpu"`; optional
`cpu_threads` selects the worker count. Before dispatch, the Hub reads the model's
local size and architecture, estimates weights plus requested-context KV memory,
and acquires the shared CPU/RAM lease. It does not need a model-quality receipt.

File cards use the primary preprocessing model by default. Set `[preprocessing].draft_model` to opt into an extra draft before each card. The configured refiner remains available for fallback. Predictive task context warmup is opt-in through `[preprocessing].task_context_warmup`.

File-card enrichment's separate background GPU worker is disabled by default. Set `[background_gpu].enabled = true` to opt in after foreground idle grace and scheduler admission; its existing limits, preemption and game-mode gates remain active. Before starting a batch or a queued inference, the worker compares the model-specific estimate with currently available physical memory and Windows commit headroom, preserving a 256 MiB runtime reserve. On cgroup v2 it also accounts for the container memory limit. Unknown telemetry defers admission; already running requests are not interrupted. The configured preprocessing model and foreground hardware-profile routing remain authoritative.

For Intel integrated graphics, `[openvino]` controls optional retrieval acceleration. The SentenceTransformers wrapper remains on CPU while the underlying Optimum/OpenVINO model is compiled for the selected accelerator, so this path does not require a torch-native NPU device. Explicit device requests fail when that device is unavailable; `cpu_fallback = true` opts into CPU fallback for an explicit OpenVINO route that cannot load.

`[ollama].enabled = false` is the default and prevents setup/service installation, startup, pulls, and health probes. `[ollama].allow_integrated_gpu` and `enable_vulkan` matter only after Ollama is explicitly enabled. With `headless.manage_ollama = true`, the supervisor owns an explicitly enabled Ollama process; otherwise the Hub does not run it. `llama_cpp.mode = "auto"` only probes an existing eligible endpoint and never installs a runtime. With Ollama disabled, `llama_cpp.mode = "on"` explicitly selects managed pinned runtime/model provisioning; `"off"` disables llama.cpp. Setup's Ollama provisioning requires `ollama.enabled`, `server.auto_start_ollama` and `llama_cpp.fallback_to_ollama` together; model-pull choices remain separate. An experimental `llama_cpp.managed_with_ollama` route additionally supports explicitly selected managed CUDA alongside Ollama; it requires a pinned logical model and excludes `smart_ollama`. Follow the [mixed-runtime requirements](LLAMA_CPP_SYCL.md) rather than treating this as an automatic fallback.

Optional per-model `llama_cpp.models.<name>` settings map to that model's llama.cpp preset: `n_cpu_moe`, `moe_cache_mib`, `moe_ram_cache_mib`, `load_mode`, `lazy_mode`, `no_repack`, `cache_type_k`, `cache_type_v`, `flash_attention`, `batch_size`, `ubatch_size`, `spec_type`, `spec_draft_n_max`, and `spec_draft_model_filename`. The pinned CPU/SYCL b10964 and CUDA b13584 runners support lazy mode and speculative MTP/EAGLE3/DFlash; b13584 adds DFlash2 and MoE fit/cache-share options. These settings are absent by default and do not qualify output quality or speed. EAGLE3 and DFlash draft modes require an existing local draft GGUF in the managed model directory; Hub does not fetch it. `moe_cache_mib`, `moe_cache_fit`, and `moe_cache_cpu_share` are supported by the pinned CUDA b13584 runner only; managed CPU/SYCL rejects them because b10964 does not expose those flags. Fit lets llama.cpp choose unspecified MoE placement/cache/loading/batch values at model load from current resources; CPU share is always explicit and remains `0` unless configured. A positive CPU share requires an enabled GPU MoE cache and CPU experts: set positive `moe_cache_mib` and `n_cpu_moe`, or leave both unset for `moe_cache_fit = true` to choose them. Explicit zero disables that fitted value and does not satisfy this requirement. Per-model preset values also carry to the managed context-recovery alias. KV `f16` is also supported; `flash_attention` is `auto`, `on`, or `off`. With `off`, the effective V cache must be `f16`. Use model-specific compatibility settings without changing other routes.

`moe_ram_cache_mib` is an explicit experimental setting for managed CUDA model routes with CPU MoE experts (or `moe_cache_fit = true`). The shared router child environment can represent one selected route, or multiple routes only when every route explicitly sets the same value; mixed or missing values fail as ambiguous. A positive value requires CUDA and the exact binary's `--help` to advertise `LLAMA_MOE_RAM_CACHE_MIB`; Hub passes the value only to that CUDA child. An explicit `0` replaces an inherited cache value with `0` in the child environment. An omitted setting leaves the operator environment untouched. The pinned stock b13584 package does not advertise this custom capability, so it cannot silently enable the RAM tier; unsupported positive configuration fails with a capability error. The setting is unset by default. Operator reports paired custom-runtime cache-traffic results, but model-quality evidence failed; no default, speed claim, or runner-installation change follows from it.

For managed CUDA routes with an explicit MoE fit, CPU expert placement or MoE cache setting, the router passes `--models-memory-margin 1` only when the exact `--help` advertises it. The one MiB margin enables b13584 host/device memory reporting and is also the runner's small per-device keep-free target. `/models` then reports measured `memory.effective` allocations for a loaded instance; this does not establish pre-load Windows commit headroom. b13584 starts short-lived metadata-only children at router startup and preset changes to measure model memory without allocating model weights. The Hub's existing `--models-max 1` remains the slot limit. For one selected CUDA adaptive-auto route, the Hub compares fresh Windows commit availability with that route's GGUF file size plus b13584's 4 GiB host pin reserve. When commit is below that model-specific amount and the exact binary advertises both `--moe-cache-fit` and `--load-mode`, the new child gets `LLAMA_MOE_CACHE_DIRECT_IO=1`; inherited false values are removed otherwise so runner auto selection remains active. This changes startup placement only, not a running child. Missing commit or file-size evidence leaves the runner's native auto behavior in control; it does not prove OOM safety. Other routes, including CPU fallback, do not use this CUDA placement adjustment.

## Laya session lifecycle

`[laya].enabled` defaults to `true`; set it to `false` to disable active Laya inference and runtime-output capture while keeping `runtime_status` and candidate lifecycle actions available. Laya runs as an active advisory; `laya.mode` is rejected if present. `[laya].idle_unload_seconds` defaults to 600 seconds, accepts 0–86,400, and `0` disables idle unload. Idle time starts after inference completes; the session remains loaded during in-flight requests and unloads after the configured idle interval.

Idle time starts when an inference finishes. The shared session manager unloads only after active inference ends and closes the provider session on expiry. Its default optional adapter uses Laya's public `Router` API with one local multilingual checkpoint and disables the optional secondary model lane. Injected providers need a working close callback. If cleanup after a load/device failure is unconfirmed, the adapter stops instead of trying another device while the first session may still be resident. Shutdown waits for in-flight calls and closes the session. No model loads during startup. The existing scheduler dispatcher manages this lifecycle. Model weights in disk cache are not deleted.

Managed setup installs Laya dependencies in `tool-envs/laya`. For an operator-selected local checkpoint, set `checkpoint_path`. The host observes the local files once and passes their hashes to the worker for load-time consistency checks. Optional `revision` and `expected_sha256` values can enforce an independently known identity. Observed hashes do not establish origin. Restart the host after intentionally replacing an unpinned local snapshot. Hugging Face checkpoints use an allowlisted repository, pinned commit, and `hf_sha256` manifest; downloaded or cached files are checked against those hashes. `models.allow_laya_downloads` independently controls Laya downloads and defaults to cache-only. Explicitly set it to `true` to permit fetching missing pinned files. `models.allow_hf_downloads` does not grant Laya download permission.

The managed worker discovers available compatible devices in its isolated environment. The default allows CPU fallback, and an explicit CPU hardware profile uses CPU. Setup installs the runtime without running model prompts or quality checks. The model loads on first use; ordinary repository, task, session, and evidence handling remains in place. Taskless outcomes provide request telemetry. Candidate capture remains an opt-in workflow.

The normal Hub status response includes `laya_runtime` lifecycle metadata, and the existing diagnostics ZIP includes the same metadata at `laya/report.json.runtime`. These fields report session availability, whether provider close is configured, in-flight calls, timeout and close errors. `runtime_verification` remains `NOT_VERIFIED` until a connected provider independently verifies placement and release; these status fields do not claim device support or reclaimed memory.

### Local review

Candidate review runs through the loopback-only, root-scoped Hub API/MCP surface. With no reviewer keys configured, the operator can confirm a candidate using the versioned rubric and one allowed target; no SSH keys, per-example consent receipt, or separate approval record is required. `model_review` accepts only a candidate ID and invokes the Hub application's configured local reasoning route; callers cannot submit decisions, confidence, or model identity. The route checks the configured model and runtime identity before and after review, and accepts output only from the pinned model through the local Ollama provider. Missing models, unavailable runtime, invalid output, or identity changes fail closed without storing a review. Configuration alone does not prove that the model is installed or available. Model reviews keep separate provenance and can never be exported as human-confirmed labels. Remote reviewer quorum and cloud review are not used.

## Code intelligence

`[code_intelligence]` controls Serena enablement, command, query/index deadlines, failure threshold, maximum persistent sessions and session idle TTL. `direct_agent_mcp=false` is recommended because the hub exposes Serena through the compact MCP surface.

## Server/security

The Hub is local-only: its HTTP server binds to `127.0.0.1`, and remote binding or remote Hub access is unsupported. The same-machine Browser Bridge remains available. `request_body_timeout_seconds` bounds slow uploads, `max_concurrent_requests` caps live HTTP handlers, and `overload_wait_seconds` controls the tiny admission wait before a retryable 503.

## Diagnostics support archive

`[diagnostics_export].max_archive_bytes` defaults to 8 GiB; `max_source_bytes` defaults to 64 GiB. The Service health export streams a ZIP64 archive through temporary disk space, so allow enough free space for the SQLite snapshots and compressed ZIP. The archive includes Hub source, redacted effective configuration, all Hub-owned state databases and operational logs across projects. Model weights and other project source stay out. Traces, logs, paths, tasks, and memories may contain private content; the archive is password-protected.

The existing `POST /api/diagnostics/export` request may be empty for a regular export. Candidate text stays out of that export: Laya candidate tables are removed from disposable database snapshots, and candidate-capture debug traces with linked content are removed. The archive includes `laya/report.json` with aggregate candidate counts and metadata-only Laya telemetry. To explicitly include train rows, send exactly `root` and `laya_candidate_export: { snapshot_id: "..." }`. Candidate capture is bound to an authorized repository, task/session, and validated evidence/source provenance. Repository/task/session scope, snapshot, hashes, and verified labels are rechecked; only the train split is added as `laya/candidates.train.jsonl`. The normal archive manifest reports omitted or included candidate rows. The source database and disk model cache are not modified.

Laya candidate capture stores actual outputs from active typed advisory/runtime calls when enabled. Laya capture runs only on actual active decisions; unrelated context, routing, budget, delegation, completion, and watchdog events do not trigger inference. Candidate data stays repository/task/session scoped, and export continues to require verified labels and a valid snapshot.

## Foreground repository state

`[workspace_cache]` keeps repository fingerprints off critical request paths. `fingerprint_ttl_seconds` controls the short in-memory reuse window. `git_probe_timeout_seconds` and `git_status_timeout_seconds` are hard foreground budgets; after a timeout, `slow_git_cooldown_seconds` temporarily reuses the last-good or bounded filesystem state rather than stalling the request. `max_changed_paths`, `max_untracked_walk_files`, and `degraded_fingerprint_max_files` bound work on unusually large repositories. Filesystem watchers remain the preferred warm-path invalidation source.

## Adaptive context guard

For non-trivial repository work, use `local_ai_repo(action="context", mode="adaptive")` with the actual `task_id` or a canonical `phase` to request guarded, revision-aware context. Explicit `guarded=true` on the MCP action additionally requires a nonempty `task_id`; use `phase` for taskless repository context. Omitted `mode` selects `adaptive`. Both MCP and HTTP accept `fast` for bounded deterministic retrieval, while path controls require `adaptive`. A task or phase still selects the guarded handler, so `mode="fast"` does not bypass task scope or verification. See [HTTP context contracts](HTTP_API.md#repository-retrieval-and-context).

Adaptive context uses deterministic evidence by default. Set `workflow.context_model_relevance = true` to opt into the additional local relevance pass. A configured `models.semantic_critic_model` separately enables the optional review-phase critic. Skipped passes are reported as skipped and do not imply retrieval failure.

`[context.preloads]` configures optional, bounded preload inputs. Preloads are indexed and fingerprinted; their full contents are not copied into every response. Missing files or empty patterns are soft fallbacks, not configuration failures.

```toml
[context.preloads]
files = ["AGENTS.md", "README.md"]
patterns = ["docs/**/*.md"]
memory_kinds = ["finding", "reusable_candidate", "contract_mapping", "validation"]
max_files = 24
max_bytes = 120000
```

Use `preload_profile` to select a named project profile. Defaults have no mandatory project file, so repositories without optional preload paths still receive deterministic context.

Typical guard phases are `plan` (contract, scope, unknowns), `edit` (reuse candidates and exact symbols), `review` (drift and changed paths), `test` (receipts and affected tests), and `handoff` (decisions, checkpoints, and next actions). The complete accepted set is defined in [context_phases.py](../src/local_ai_hub/context_phases.py) and listed in the [HTTP context contract](HTTP_API.md#repository-retrieval-and-context); retired aliases reject. Each deterministic fact carries an opaque `evidence_id`; retain and cite those IDs when composing or validating work. `repo_revision`, `stale`, and `context_id` identify freshness and pack identity.

Guard warnings are machine-readable objects with `severity`, `code`, `message`, `evidence_ids`, `affected_paths`, `recommended_action`, and `requires_approval`. Context-compiler fallback warnings are smaller objects with `code`, `message`, and relevant path/error details. Local file writes and Git changes are allowed by default for personal development. Network access, secret access, system configuration, and privilege changes can still require explicit approval.

Agent OS memory is authoritative only while fresh and provenance-linked. Promotion from task/repository scope to project, user, or global scope requires explicit approval. A relevant repository revision change marks affected records `stale`; stale/conflicting records remain visible in diagnostics but are excluded from authoritative context until superseded or revalidated.

Deterministic/indexed evidence is authoritative. Local-model passes may rank evidence, find gaps, or compose bounded text only; they may not override, replace, or invent repository facts. If optional code intelligence or a local model is unavailable, the guard returns the deterministic/indexed pack plus a concise warning and preserves its useful evidence.

## Search/Git acceleration

`[search].git_files_timeout_seconds` and `git_grep_timeout_seconds` are hard Git subprocess budgets. `git_files_cache_ttl_seconds` coalesces bursty inventories and `git_files_slow_cooldown_seconds` prevents repeated Git probes after a timeout; the hub falls back to bounded Python/indexed paths instead of wedging foreground work.

## Scheduler and command deadlines

Startup prewarming is opt-in. Set `prewarm.enabled = true` to load the configured startup model. With prewarming disabled, models load on demand under normal scheduler limits.

`[scheduler].max_caller_wait_timeout_seconds` is a hard ceiling even when a caller omits or overspecifies its wait timeout. Model preparation failures use `model_switch_failure_cooldown_seconds` to fail repeated requests quickly. `[commands].coalesced_wait_seconds` bounds duplicate-command waiters; termination and post-kill drain windows are separately bounded. MCP and local clients additionally clamp their transport deadlines.

Repository solving uses `[server].request_timeout_seconds` as one monotonic
deadline across preparation, routing, context, explorer, worker and any explicitly
requested refinement. Complex local repository tasks use a preparation pass on the
selected worker model, with at least the worker output budget, then solve. Simple
requests use one pass; an automatic post-answer model critic is not scheduled.
Independent, explicitly requested verified-execution reviews remain separate. Model queues, cache waits and fallback attempts use the remaining
allowance, and nested scopes cannot extend an existing caller deadline. Expiry
returns incomplete results with collected exact evidence and completed earlier
phases. Unknown outcomes or unconfirmed cleanup stop fallback attempts and keep
their recovery metadata, even before expiry. Synchronous repository operations
are checked at phase boundaries; this setting does not forcibly interrupt
arbitrary synchronous work or establish an aggregate token/call budget.

RAG indexing runs as a durable async job. Its execution deadline uses the
lowest of `[async_jobs].wait_max_seconds`, `[server].request_timeout_seconds`,
and `[execution_budget.limits].timeout_seconds`; configured execution-budget
limits remain binding. Other model-call, token, retry, and auxiliary-call
limits remain in force.

## Preprocessing and SQLite

`[preprocessing].sqlite_busy_timeout_seconds` is intentionally short for foreground control writes. `sqlite_write_retries` applies bounded retry with short backoff rather than allowing a single SQLite operation to block for many seconds. Completed projects sleep until their configured recheck time and are woken immediately by relevant watcher events. `watcher_refresh_seconds` controls only watch-registration reconciliation; per-project single-owner execution prevents CPU/GPU background loops from duplicating the same durable step.

`max_filesystem_watches` limits recursive OS watches to 16 by default, with a maximum of 64. Recently requested roots take priority. Other roots use periodic inventory at `auto_recheck_seconds` cadence and cannot use watcher-based cache fingerprints until watched again.

## Client cold start

`[client].health_timeout_seconds`, `startup_wait_seconds` (default 30 s), `startup_poll_seconds`, and `start_lock_stale_seconds` bound MCP/CLI auto-start. Startup probes use `/ready`, not `/health`, so clients do not send requests while the app is still initializing. Startup locks whose owning PID is gone are discarded immediately instead of consuming the full wait budget.

## Optional tiered local runtime

`[smart_ollama]` is disabled by default and remains unavailable while `[ollama].enabled = false`. The Hub does not start a user-managed server or sidecar implicitly. For llama.cpp, `mode = "auto"` requires an existing eligible endpoint; `mode = "on"` is the explicit managed-runtime route described above. A disabled/unavailable route remains visible rather than silently selecting another provider.

## Local transcription

`[transcription].enabled` defaults to `true`, so the local transcription action is available without a quality receipt. It runs only with a verified Whisper checkpoint already present on disk. Missing weights do not trigger downloads: `[transcription].allow_model_downloads` remains `false` unless the operator explicitly opts in. Set `enabled = false` to hide the action and reject transcription requests.

## Agent integration

`[agents]` enables per-host setup for Codex, Claude, Gemini/Antigravity, Cursor, Windsurf Cascade, Devin Local, VS Code/Copilot, and OpenCode. Devin uses the setup-managed global MCP route by default. Set `agents.devin_plugin_route=true` to select the bundled Devin Agent Plugin MCP/skills route instead; setup skips adding Devin's global MCP and reports any existing duplicate route for review. Install the plugin manually with Devin's CLI and review host trust. `extra_mcp_json_paths` and `extra_vscode_mcp_paths` can target additional MCP hosts without hardcoding vendor directories. Setup preserves unrelated configuration and writes portable manifests under `generated/`. `[agent_output.*]` controls compact host-specific projections after canonical local work, so expensive caches remain shared rather than fragmented by client.

### Shared Codex HTTP MCP transport

Codex uses the [supervisor](../src/local_ai_hub/supervisor.py)'s loopback
Streamable HTTP listener by default. This shares one MCP server across Codex
sessions instead of starting one stdio adapter per session. Set `enabled = false`
to keep Codex on stdio. The listener is implemented in [mcp_http.py](../src/local_ai_hub/mcp_http.py):

```toml
[mcp_http]
enabled = true
port = 11436
```

Setup's `build_codex_mcp_entries` selects
`http://127.0.0.1:11436/mcp` for the setup-managed Codex entry. This is separate
from the REST API at port `11435`; pointing an MCP client at that REST service
does not provide an MCP handshake. Setup requires a successful bounded MCP
initialization handshake before switching a managed Codex configuration. For
an enabled native plugin, setup writes the verified route into its installation
manifest; direct plugin installs keep their bundled stdio route.

The supervisor logs listener startup failures while continuing its service
lifecycle. A flag, port setting or generated URL therefore does not establish a
running MCP listener. Verify the selected transport on the actual installation;
the checked-out runtime blockers in the [documentation baseline](history/2026-12-01-documentation-baseline.md)
also prevent treating this setup-generated route as accepted on every revision.

## Headless supervisor

`[headless].health_probe_timeout_seconds` bounds an individual health request. `startup_grace_seconds` gives a newly spawned hub a separate cold-start window, while `unhealthy_grace_seconds` controls recovery of an already-running process. Keep only one supervisor/hub instance per state directory.

## Bundles

`[bundles]` limits compressed bundle bytes, decoded JSON bytes and rows per table. Bundles contain repository-derived local state and should be protected accordingly.

## Agent Operating System state

`[agent_state]` controls the local Agent OS layer and defaults to enabled. Its `agent_state.sqlite` database is under `server.state_dir`. For Git-backed projects, canonical portable records live in `.local-ai-hub/agent-os/`, plans in `.local-ai-hub/plans/`, and reviewed knowledge in `.local-ai-hub/knowledge/`. SQLite contains projections **and** local operational records; rebuilding project projections does not make the entire database disposable.

The default retention/payload settings are `event_retention_days = 30`, `max_payload_bytes = 65536`, `snapshot_interval_events = 50`, and `cleanup_batch_size = 100`. These controls do not authorize deleting canonical project records or fabricating completion evidence. See [Operations](OPERATIONS.md#storage-ownership-and-backups) and [Verified execution](VERIFIED_EXECUTION.md).

`[agent_state.problem_reviewers]` maps configured reviewer IDs to base64-encoded raw Ed25519 public keys. Keep private keys outside Hub configuration. Signed problem dispositions must satisfy the current task/reviewer rules; they are separate from normal local-owner access. Consult the verified-execution contract before changing this mapping.

`[agent_state.learning_reviewers]` separately authorizes learning promotions with
the same reviewer-ID/public-key format. It defaults to an empty mapping, which
keeps promotion unavailable until a reviewer is configured. A problem reviewer
does not automatically gain learning-promotion authority. The signed receipt
binds the exact approved candidate snapshot, its versions, the canonical local
state-store path, action, reviewer and validity window. Keep signing keys outside
the Hub; neither an `approver` label nor ordinary write access substitutes for
the signature. See the [learning promotion workflow](HTTP_API.md#governed-learning-promotion)
for the HTTP and MCP fields and signing helper.

## Runtime override sidecar
Runtime overrides live in `config.runtime.toml` next to the active primary configuration. Desktop and CLI controls write only this sidecar; they do not rewrite `config.toml`, preserving comments, secrets and hand-maintained settings. Runtime overrides are merged last and require a Hub restart to take effect. Removing the sidecar resets only runtime overrides.

## Modular Features and Dynamic Generation

Every primary tool and capability can be toggled via `[features]` in `config.toml`:

```toml
[features]
status = true             # local_ai_status tool
repo = true               # local_ai_repo tool
tasks = true              # local_ai_task local model tool
rag = true                # local_ai_rag semantic retrieval tool
commands = true           # Internal command broker (used by work orchestrator)
coord = true              # local_ai_coord coordination/leases tool
artifacts = true          # local_ai_artifact evidence slice tool
code_intelligence = true  # Serena backend
preprocessing = true      # Background idle project warmup
subagents = true          # Named advisory subagent profiles
agent_os = true           # Durable execution: task contracts, receipts, memory
```

`features.coord` controls the coordination tool. During an update, the updater
converts retired `[coord]` and `[coordination]` settings into that switch,
preserving coordination behavior with and without `config.runtime.toml`.

When a feature is disabled:
- The MCP server unregisters the tool so connected agents do not receive its schema.
- Action lists and documentation for composite tools (`local_ai_repo`, `local_ai_task`, `local_ai_coord`) automatically omit unsupported actions.
- Dynamic agent skills (`SKILL.md`) and instruction policies (`AGENTS.md`, `CLAUDE.md`, `GEMINI.md`) omit all disabled tools, recipes, and models.

### Regenerating Artifacts

Generated installation skills, policies, MCP manifests and schemas are written to the selected target. Their source is the generator and shared policy/registry code; static companion skills and checked-in provider bundles also live in the repository. Regenerate owned outputs from that source instead of editing one generated copy. See [documentation maintenance](DOCUMENTATION.md) and [MCP and agents](MCP_AND_AGENTS.md).

Whenever you change feature toggles or models in `config.toml`:

```bash
# Regenerate skills, instructions, MCP manifests, and schemas:
python tools/hubctl.py generate

# Or via setup:
python tools/setup.py --generate-only
```

### Verifying generation on shared-memory Windows GPUs

Check a short, known-answer prompt after installation. An HTTP success response
does not establish that the generated text is correct. If an integrated-GPU
configuration produces garbled or repetitive text, compare it with this
conservative CPU configuration in the installed `config.toml`:

```toml
[ollama]
enable_vulkan = false
allow_integrated_gpu = false
flash_attention = false
kv_cache_type = "f16"
```

Remove or disable inherited `OLLAMA_VULKAN` / `OLLAMA_IGPU_ENABLE` overrides,
then restart the managed service (`python tools/service.py restart`). Verify
the actual answer again. This is a compatibility fallback, not a claim that
every AMD or Intel adapter requires CPU inference. Keep the model downloads;
switching execution backends does not require downloading them again.

---

## Token Economy & Caveman Configuration

Local AI Hub enables global token-saving optimizations by default across all devices and profiles:

```toml
[token_saving]
concise_local_output = true    # Default: true — injects Caveman style (full) into all local LLM generations
compress_local_input = true    # Default: true — compacts excessive whitespace in safe plain-text prompts
```

### Instruction & Skill Compression (`compress-instructions`)

To automatically compress agent instructions (`AGENTS.md`, `CLAUDE.md`, `GEMINI.md`, `rules.md`, `*.mdc`, `SKILL.md`) using local models in normal Caveman mode:

```bash
# Stage a candidate with byte-verified backup and semantic review; source files stay unchanged:
python tools/hubctl.py compress-instructions --root /path/to/project

# Inspect the exact staged manifest; copy its manifest_sha256 from the JSON result:
python tools/hubctl.py compress-instructions review-staged --root /path/to/project --manifest /path/from/staging/manifest.json

# Apply only those reviewed bytes using that exact digest:
python tools/hubctl.py compress-instructions apply-staged --root /path/to/project --manifest /path/from/staging/manifest.json --manifest-sha256 DIGEST_FROM_REVIEW

# Restore the original bytes using the same unchanged manifest digest:
python tools/hubctl.py compress-instructions restore-staged --root /path/to/project --manifest /path/from/staging/manifest.json --manifest-sha256 DIGEST_FROM_REVIEW
```

All compressions strictly enforce:
1. Exact preservation of code blocks, inline backticks, URLs, file paths, versions, and structure.
2. Independent semantic review for equivalence (`{"equivalent": true, "missing": [], "weakened": []}`).
3. Hash-verified backup retention with reversible manifests. Review/apply/restore remain bound to the configured staging directory and selected repository; apply/restore do not invoke inference or regenerate text.

The native desktop exposes the same staging and digest-bound review/apply/restore flow under **Settings → Instruction compression**. Direct compression `--apply` and cross-directory in-place writes were removed.
