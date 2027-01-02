# Local model capabilities and routing

Configuration, action discovery, backend readiness and task quality are separate
questions. A model name or hardware profile does not prove installed weights,
image/tool support, GPU residency or acceptable output. The connected MCP schema
reports actions enabled by that installation's current configuration and
profile. Ordinary requests check the actual configured provider/model and current
request/resource limits. Optional evaluation evidence describes measured task
quality; it does not gate normal dispatch. See
[execution policy](EXECUTION_POLICY.md) for request budgets and resource admission.

Pass the absolute checkout `root` to `local_ai_coord(action="client_status")`
when checking project instructions. A plugin's working directory can differ
from the checkout. The probe checks files for the reported host. Finding
instructions alone establishes neither host trust nor hook delivery.

A managed llama.cpp route may specify an absolute `model_dir` alongside its
`model_filename` and optional pinned `model_sha256` in
`[llama_cpp.models."<logical>"]`. The filename must be a regular GGUF file
directly inside that directory. Without a route override, the global
`llama_cpp.model_dir` applies as before. The route override selects only the
model file. Projectors and draft files remain confined to the global managed
directory. Isolated preprocessing profiles cannot override their directory.
Startup digest verification, stat-bound identity receipts, alias checks and
resource admission still apply. A declared route does not establish native
model compatibility, residency or successful inference.

When llama.cpp and Ollama run together, the scheduler can reuse a loaded
managed CUDA text model without reserving its weights twice. It checks the
supervisor's launch record (`state/llama.cpp.residency.json`), listener,
preset, pinned model file, exact alias, measured placement and context size.
A missing or stale record leaves normal VRAM admission in force. This record
does not authorize unloading a model or controlling another process.

On Windows, startup verifies large managed files with the system SHA-256
provider. The catalog pins and file identity checks still apply. Before a
foreground managed load that exceeds measured free VRAM, the scheduler may
expire an idle CUDA auxiliary worker. It skips busy workers and samples device
memory again before admission. Pressure and context limits still apply even
when inference succeeds. Check `admission_state` independently of
`fallback_used`, retries and model output.

Set `models.primary` to an installed, suitable text model ID to use one
foreground identity for coding, reasoning, general assistance and configured OpenCode.
Task strategy still controls the request's reasoning and context settings.
Vision, background, draft, embedding and preprocessing routes remain
independent. An empty or omitted primary keeps the configured role choices.
The Hub does not infer a quality-qualified primary from a model name or
download one when this setting is used.

For a managed CUDA MoE route with `moe_cache_fit`, the Hub supplies a
2048 MiB `fit-target` when the runner advertises both fit options. Override
it per model with `moe_vram_reserve_mib` when needed. The declared context
is also the fit floor. Native placement is calculated at model load; an
already loaded runner cannot resize its placement in place. Explicit
placement options remain fixed. Unsupported runners retain their native
defaults unless an explicit reserve was requested.

Between requests, a managed single-NVIDIA-GPU route may refit an owned,
observed CUDA MoE allocation when fresh free VRAM falls below its reserve.
The scheduler waits for active work to finish, confirms unload, checks fresh
capacity and reloads the same model with its declared context. The runner
recalculates placement at load; this clears its prompt cache. A pressure
episode triggers at most one refit until free VRAM recovers above the
reserve plus a 25% margin. Unknown device identity or placement leaves
ordinary preparation in charge. Other backends and fixed placements are
unchanged. This is request-boundary reload, with no in-place resize.

For managed Ollama, `ollama.kv_cache_type` selects `q4_0` (default), `q8_0`
or `f16` at server startup. Higher precision uses more GPU memory. The setting
applies to all models on that managed server. The background endpoint keeps
its own settings.

The 3B Python JSON review checks citations and asks for a concrete input,
actual result and expected result. A review flagged `requires_verification`
is inconclusive even when the raw model text says `pass`. Check the reported
reason and any separate static findings. A pass cannot prove correctness.

For an installation inside a project checkout, enable
`workspace_cache.warm_installation_tasks` to prepare the local task list at
startup. The first request still checks the current checkout and records.

## Baseline profile text routes

For the default profile mappings, background code, fast code, general, heavy
code and reasoning use `qwen3.5:4b-q4_K_M` on balanced and
`gemma4:12b-it-q4_K_M` on high and max. High and max use
`qwen3.5:9b-q4_K_M` for vision. Integrated has no default route for these
roles. Explicit configuration can override these mappings. Availability still
requires a compatible installed model and sufficient resources.

## Optional evaluation status

Capability `state` describes evaluation evidence: `green` means the recorded
evaluation and compatible host observation exist, `amber` means evaluation
exists without a matching host observation, `red` records an explicit failed or
withdrawn evaluation, and `grey` means evidence is missing or incomplete. These
states are informational for ordinary requests. Model names, parameter counts
and profiles are estimates only; actual provider readiness and resource fit are
checked when a request runs.

Explicit evaluation records bind the compared model artifact and variant, task,
language, context, backend, output schema, budgets and host evidence. The
bounded-assist evaluator accepts only its task's registered schema ID. Missing
or mismatched fields make that evaluation incomplete; they do not make a
configured ordinary request unavailable.

For bounded assistance, an explicit configured text model takes precedence.
On high and max profiles, classification and summarization prefer the configured
reasoning model. Other profiles and extraction retain the fast text route.
The scheduler still checks resource availability before dispatch. Summaries
must preserve numeric literals from the cited passages and end with sentence
punctuation unless copied verbatim from a cited passage. These checks cannot
prove that a paraphrase preserves the meaning of its source.

`operational_state` reports whether a configured capability is available to
attempt, blocked by an explicit profile/configuration choice, or waiting for its
runtime. A busy queue is temporary admission pressure, not an evaluation result.
Discovery and runtime handlers check current configuration and request state, so
stale client schemas cannot authorize a removed action. Portable provider markers
bind generated file content and invalidate stale same-version caches; they do
not encode host identity or evaluation evidence. Effective setup output is
configuration-aware; changed generated content requires refreshing its managed
snapshot, while evaluation changes alone do not.
`bounded_assistance` can retain green evidence while reporting
`operational_state="feature_disabled"` and `reason="model_tasks_disabled"` when
the configured model-task runtime is disabled.
Neural reranking has been completely retired (2026-12-29). Hybrid retrieval fuses
Nomic Embed Text v2 MoE (256d Matryoshka) or the compatible legacy 384d BGE embedding
index with BM25/FTS5, exact identifiers/symbols, intent-weighted RRF, bounded
deterministic boosts, and SimHash deduplication.

For the bundled BGE embedding model (`Harfusha/local-ai-hub-bge-small-en-v1-5-code`), a complete cached snapshot
with the configured revision and matching weight hash loads offline even when
downloads are enabled. A hash mismatch stops loading. If a CUDA worker cannot
open a resolved local snapshot, it reports the original error and keeps the
requested model identity.

### Opt-in Nomic Q5 CUDA retrieval

The ADC Nomic route is opt-in. Its project configuration uses
`[nomic_retrieval]` with `enabled = true`, an absolute local `model_dir`, and a
dedicated loopback `url`; the existing `[server].state_dir` must also be set.
The owner config requires `models.embedding_device = "cuda:0"` and
`models.allow_hf_downloads = false`. This declaration selects the intended
route; it does not prove that the pinned model or runtime is installed, that
the endpoint is owned by the managed process, or that CUDA inference is ready.

Readiness requires a successful native qualification and launch receipt for
the exact Nomic Q5 artifact and pinned managed llama.cpp runtime contract,
including actual CUDA0 placement and the expected 256-dimensional normalized
embedding protocol. Configured fingerprints describe the expected contract;
they are not runtime evidence. Missing or mismatched qualification, launch,
device, or response evidence keeps indexing unavailable. Failed or incomplete
embedding must fail closed: this route has no BGE, CPU, SYCL, or alternate
provider fallback.

Nomic vectors use a distinct space identity and physical index file named
`rag-nomic-q5-d256-<full-fingerprint>.sqlite3`. Keep the existing BGE index
and its configuration intact. Before setup or update, capture the current
index/configuration identity and migration evidence; build and validate the
Nomic index separately, then switch only after the new index is complete and
qualified. Never reset, overwrite, or mix the BGE index as part of Nomic
activation. See [`nomic_retrieval_config.py`](../src/local_ai_hub/nomic_retrieval_config.py)
for the current declaration, runtime fingerprint, space identity, and filename
contract.

Canonical sources are [defaults.toml](../src/local_ai_hub/defaults.toml),
[hardware.py](../src/local_ai_hub/hardware.py),
[features.py](../src/local_ai_hub/features.py),
[operation_contracts.py](../src/local_ai_hub/operation_contracts.py) and
[prompt_contracts.py](../src/local_ai_hub/prompt_contracts.py).

## Backend and download defaults

| Setting | Shipped baseline | Meaning |
| --- | --- | --- |
| `ollama.enabled` | `false` | Ollama use is disabled until explicitly enabled. |
| `server.auto_start_ollama` | `false` | The Hub does not start Ollama by default. |
| `llama_cpp.mode` | `"auto"` | Discover configured existing loopback endpoints; `"on"` selects the managed setup path. |
| `models.allow_hf_downloads` | `false` | Missing Hugging Face artifacts stay cache-only unless explicitly enabled for provisioning. Inference never provisions models. |
| `models.embedding` | `Harfusha/local-ai-hub-bge-small-en-v1-5-code` | Temporary compatibility default for existing 384d indexes; `nomic-ai/nomic-embed-text-v2-moe` (256d Matryoshka) is the unified target family (`nomic_contract.py`). |
| `features.pull_models_during_setup` | `false` | Explicit setup download permission. Configured models do not require a quality receipt; availability is checked at runtime. |
| `features.bounded_local_work` | `true` | The flag exposes bounded submission; runtime still checks the executor, task/path scope, applicable authorization and request/resource limits. Quality evaluations do not gate submission. |
| `background_gpu.enabled` | `true` | Idle background preprocessing still requires compatible provider and scheduler admission; the CPU profile disables the GPU worker and retains the CPU lane. |

The dedicated Nomic CPU route remains strict by default and requires its paired
held-out evidence. An operator can explicitly set
`nomic_cpu_retrieval.quality_policy = "operator_selected_unqualified"` to use
the exact local Q5 runtime without claiming quality qualification. This route
still verifies the installed model/runtime and CPU profile, keeps 256d normalized
vectors in a separate retrieval space, reports `quality_state = "unqualified"`,
and never creates held-out evidence or permits automatic promotion. Set the
policy to `"require_held_out"` to restore the strict gate.

Automatic hardware overlays and explicit user overrides produce the effective
configuration. `medium`, `high` and `max` permit complex advisory analysis and
code proposals when a selected local model has a configured provider; `balanced`
and above permit bounded review and search summaries. Local vision additionally
requires a configured vision-capable route; automated browser/application
operations require explicit `[automation].enabled=true` and scoped authorization.
The profile ceiling is not a provider-readiness claim. See [distribution](MODEL_DISTRIBUTION.md)
for pinned artifacts and [configuration](CONFIGURATION.md) for overrides.

## Effective model routing

`models.primary` supplies the default foreground generative model across task strategies. Explicit role choices take precedence. Without a primary, `ModelRouter` uses the requested role or the single unambiguous configured foreground identity. It leaves missing roles unconfigured when several different identities remain. Vision, background and draft routes remain separate where configured. Hardware profiles supply candidates, and request admission checks actual placement and available resources. A configured name does not prove installation, quality or throughput.

Runtime fallback to a different foreground model requires an explicit entry in
`resilience.model_fallbacks`, mapping the requested model ID to an ordered list
of compatible model IDs. The default is empty. `max_model_fallbacks` bounds the
number of alternatives. Task role names do not establish compatibility.

The tables and measurements below describe earlier profile targets. Use the effective configuration and `hardware.profile_overrides` for current candidates. Do not infer a live model from a historical table.

## Hardware profile candidates

The authoritative portable and native candidate selection lives in
`hardware.profile_overrides`, `native_text_profile` and
`native_only_text_profile`. Profiles describe hardware capacity. Task
strategies control context, reasoning and scheduling independently of the
selected model identity. Explicit operator and project choices take precedence.

CPU and integrated profiles do not select a foreground model by default.
Other profiles may select a portable candidate according to observed hardware.
On supported Windows NVIDIA hosts, native profiles can register a primary
MiniCPM or smaller Qwen candidate and, where capacity permits, an additional
explicitly selectable route. A registered route does not establish that its
weights are installed or that it has passed a quality or throughput comparison.
Check the effective configuration and actual runtime placement before making
performance claims. No profile implicitly downloads a model.

The embedding route remains independent of foreground
selection. Preprocessing has its own configured route. Changing a foreground
model does not replace these artifacts.

For delegation, reasoning and review, an explicit configured model takes
precedence over the project's `model_profile`, even if the selected tag
matches the host default. The project prompt still applies. Residency and
Laya suggestions only affect automatic selection. The chosen model remains
subject to its context and resource limits.

The preprocessing route keys are `cpu=gemma4:e2b-it-qat-q4_0`,
`integrated=gemma4:e2b-it-qat-q4_0`, `low=gemma4:e2b-it-qat-q4_0`,
`balanced=qwen3.5:4b-q4_K_M`, `medium=qwen3.5:4b-q4_K_M`,
`high=qwen3.5:4b-q4_K_M`, and `max=qwen3.5:4b-q4_K_M`.

All profiles use the same direct source-grounded semantic preprocessing workflow.
The compact extraction path preserves parsed facts and resolves evidence line
ranges into exact source quotations. A compatible iGPU, dedicated GPU or CPU
route is selected based on measured hardware capacity; no Vulkan by default.
The low profile defaults to E2B on CPU. One observed dedicated NVIDIA adapter
with at least 5663 MiB total VRAM and 12 GiB installed RAM may retain Qwen3.5 4B
Q4 on GPU (estimated full weights plus 8192-token context and 1 GiB reserve).
Qwen3.5 4B is GPU-only: failed GPU admission defers or reports the work and
never moves that model to CPU or iGPU. The separate CPU lane uses its configured
CPU model, with its own resource and retry guards. The broader CPU context is
unchanged at 32768 tokens.
The optional cascade is disabled by default after matched comparisons showed
additional latency without a material semantic improvement.

On AdamPC, the frozen compact-card comparison (12 cases, 35 required claims)
found managed resident Basalt STQ3 at 34/35 grounded, 10/12 safe, 21.81 s summed
request time / 30.04 s total; direct Qwen3.5 4B was 32/35 grounded, 9/12 safe,
16.75 s including cold load. These are different runtime/load conditions, not
proof that a cold Basalt switch is beneficial. Keep the dedicated GPU candidate
and E2B CPU/iGPU route; isolated preprocessing runtimes never instantiate a
second copy of the foreground Basalt registry. The optional warm-only route
`[preprocessing] warm_basalt_model = ""` is disabled on every shipped profile.
It accepts an exact enabled, namespaced Basalt logical ID for direct compact
file cards only. The scheduler checks native ownership and resident context at
admission and again immediately before dispatch; it cannot start or switch a
model. It yields to foreground work, preserves pause/hold and card budgets, and
uses the ordinary dedicated worker only after a definitively unstarted warm
attempt. A started unknown or malformed result cannot trigger replacement
inference; the deterministic baseline remains available. The cool path retains
normal batched preprocessing. This source route has synthetic regression proof,
not yet a physical managed-card proof. On AdamPC, set the exact installed
`basalt:qwen4-35b-a3b-stq3` alias only after that genuine warm compact-card proof;
leave other devices disabled, with their ordinary hardware-appropriate models.

File-card generation uses prompt contract `file-card-v13` with output schema
`preprocess.file-card.v9`. The host assigns provenance and removes model confidence.
The prompt asks for a source-grounded description
of file behavior and exact quotations. It can return domain-neutral business
rules only when each rule has a matching source quote. It may also return a
short process flow only when one contiguous source slice directly supports its
entry, steps, and transitions. Rules and flows are unreviewed interpretations,
not runtime proof. Qualification receipts bind to the exact prompt and schema;
prompt qualification is evaluation metadata and does not gate ordinary card
generation.

Semantic RAG uses the configured embedding model and backend for document and
query vectors. Evaluation receipts and host measurements describe quality and
performance; they do not enable or block indexing. Each actual vector response
supplies the embedding-space identity. Query dimensions and stored vector-space
identity are still checked before semantic ranking so incompatible vectors are
never mixed; lexical retrieval remains available when the runtime is unavailable.

## Target hardware policy (planned, not an execution claim)

The 2026-12-29 decision retires neural reranking completely and targets a single embedding family (`nomic-ai/nomic-embed-text-v2-moe`, Matryoshka 256d) paired with deterministic hybrid retrieval. `defaults.toml` temporarily retains `Harfusha/local-ai-hub-bge-small-en-v1-5-code` until non-destructive reindex and verified per-HW exports (ONNX -> OpenVINO IR with static shapes for Intel NPU/iGPU; CUDA GGUF Q5_K_M is NOT an NPU format) are completed. Preprocessing and Laya keep their independent routes. Historical GTE/BGE reranker metrics are preserved only as inactive benchmark evidence.

The Laya OpenVINO 5.1 NPU worker accepts only the exact runtime build `2026.5.1-23908-ab249a03430-releases/2026/5.1`. It records the unique physical NPU (`3720`) from the same Core before and after compilation, then requires the compiled model to report exactly `NPU.0` before and after each dispatch. A mismatch fails closed. This source contract does not prove that the build, model, or NPU route is installed or qualified on a host.

| Profile | Hardware description | Selection policy |
| --- | --- | --- |
| `cpu`, `integrated` | CPU or shared system memory | Preserve deterministic and auxiliary routes. Foreground inference requires a configured suitable provider. Shared memory uses the host budget. |
| `low`, `balanced` | Smaller dedicated GPU budgets | Select a supported candidate for available resources. Context and actual provider admission determine execution. |
| `medium`, `high`, `max` | Larger dedicated GPU budgets | Select one primary foreground candidate. Task strategy controls context and reasoning independently of model identity. |

Profiles are hardware recommendations. They do not prove installed weights,
quality, current free memory or provider readiness. Explicit routes and
specialized vision, preprocessing and embedding models remain
independent. Dedicated GPU memory, shared RAM and commit headroom must not be
treated as interchangeable. On a constrained request, report resource
adjustments and preserve the requested modality and output contract.

Historical reference measurements do not qualify a new model or host.
On the reference Intel Core Ultra 155H iGPU, Qwen3.5 4B/9B preparation
scored 3/10 and 2/10. Direct difficult tasks scored 0/6 for Qwen3.5 4B
and Qwen3-VL4B. Gemma E4B QAT scored 3/10, with 16.46 tok/s and 6.16 GiB
peak RAM. On RTX 5070 Ti, Qwen3.8 IQ3 preparation scored 5/6 complex tasks
and MiniCPM Q4 normal Caveman 3/6. These results do not establish a
universal model ranking or a new default.

The effective capability registry and operation availability share feature
settings and configured provider routes. Actual request admission checks
resources and permissions. Evaluation receipts are not a general access gate.

### Native-only CUDA installer candidate

`native_only_text_profile` plans exact registered Windows x64 NVIDIA assets without activating them, downloading weights or starting inference. CPU, integrated and Low (<6 GiB) remain without a default native foreground route until a smaller artifact/fit is proven. Balanced uses Qwen3.5 4B Q4; Medium proposes MiniCPM5 IQ3 or Q4 depending on capacity; High and Max propose MiniCPM5 Q4 as the primary foreground identity. An alternate registered Qwen route can be selected explicitly where supported. Max Q4 and native vision require separately registered/verified artifacts and fit. Other hardware remains on explicitly supported existing providers. Basalt's compatible-hardware detection does not qualify or install a model; existing explicitly configured providers and user roles are not replaced by this planner. A separate registered Basalt Windows x64 v0.11.0 STQ3 reference candidate is now visible in an eligible fresh opt-in review, unselected and unprovisioned. It pins the exact 28.51 GB community STQ3 model revision and official runtime archive digest; current native CUDA remains the selected fallback until on-device guarded acceptance. Other published STQ tiers are theoretical and not automatically selected; Linux/Arm platform prerequisites are diagnostic only. The reference uses 10 GB decimal owned physical RAM (9536 MiB rounded down), 6 GiB host floor, 2 GiB free VRAM floor and resident budget4 GiB, not a 10 GiB physical cap. Native setup must verify required driver/OS/cuBLAS and the frozen private Python environment, never auto-install drivers or treat file presence as model qualification.

An explicitly selected `llama_cpp.lazy_load_models = true` native-only configuration requires managed CUDA, selected logical models with exact individual filenames/digests, `allow_cpu_fallback = false`, disabled Ollama and no Ollama fallback. Setup provisions/verifies files only when model downloads are authorized; with downloads disabled it verifies cached assets or reports them missing. The supervisor never eagerly starts this policy. The scheduler owns first-request router startup and verifies exclusive CUDA residency and fresh post-unload admission before model load. Requests do not fetch missing assets. A successful provisioning receipt lets the unloaded model appear in the installed listing without hashing the whole artifact during status; changed/missing file identity invalidates that listing. Model loaded state remains separately observed. Candidate recommendations are theoretical outside the measured reference. Only a fresh installer with explicit local-model provisioning opt-in and no existing config, provider/model or conflicting tuning selects the plan into its reviewed temporary configuration. Existing installations and generate-only runs are unchanged. The Windows review lists exact candidate artifact names and sizes, not a legacy pinned model, and successful lazy setup reports provisioned-on-demand separately from runtime admission. No configuration change or download is performed by inspection alone.

### Experimental MiniCPM5 Basalt DSpark

The separately provisioned `basalt:minicpm5-15b-nvfp4-dspark-pr3129` identity is
not an installer default or a substitute for the ordinary MiniCPM GGUF route.
It admits plain text with Boolean thinking, not tools, images, numeric
reasoning efforts, raw/FIM completion or structured JSON output. Such
incompatible requests are refused before model preparation. File cards and
their preprocessing draft/refiner stages require structured output, so this
experimental route does not replace the ordinary configured preprocessing
model or a tool-capable complex role.

Automatic selection of this explicitly configured model is restricted to
positively classified Fast delegate text advisories on a configured 32K or 64K
native context, with Boolean thinking off. To opt in without replacing
`models.fast_code`, set the optional
[`routing.fast_plain_text_model`](CONFIGURATION.md#optional-experimental-fast-plain-text-model)
and exactly authorize the ordinary Fast fallback. Unknown context fit,
explicit model/profile selection, project-local configuration and an actual
Laya decision or resident-first policy keep the ordinary route. A complex, unknown, structured or
raw request must not consume an experimental fallback attempt. Explicit
plain-text proxy requests may request separately qualified 64K/128K profiles
through the existing identity, context and physical admission gates. Historical
controlled 64K/128K success is not current resource-fit evidence; the later
128K run stopped on host-resource admission. Experimental 256K INT8 is not
qualified. A configured limit is not a residency or generation guarantee.
Explicit model selections are never silently substituted. For an implicit
delegate with an explicit output budget, an initial MiniCPM refusal may
select one ordinary configured model from the existing explicit
model-to-model fallback mapping, only if the complete prompt and request
budget fit. This is a known-not-started selection, not a model retry: retain
the requested Mini identity, report the selected alternative separately, and
do not reuse or store the fallback answer in a model cache. No fallback is
authorized by a missing mapping, unavailable fit, cancellation or unresolved
outcome.

Keep the normal preparation policy, complete input and task/answer contract
separate from model choice. A concise preparation prompt is an experimental
quality/latency policy, not a basis for a universal promotion; retain measured
case outcomes, resource limits and honest budget-limited results. The
automatic Boolean-off setting is not a named native Low/High/XHigh effort.

## Capability profiles

The operation registry in `src/local_ai_hub/operation_contracts.py` is
authoritative for profile minima and feature gates. Hardware profile alone
does not establish model capability or readiness. The current registry uses
the CPU minimum for the following operations.

| Capability | Additional conditions |
| --- | --- |
| Repository search summaries | Explicit `summarize_results=true`; exact search rows remain authoritative. |
| Text assistance, review, reasoning, delegation and code proposals | Tasks enabled and a configured local route. Normal request budgets apply. Proposals do not apply changes. |
| Vision and transcription | Corresponding feature and supported local provider. |
| Speculative lint | Explicit feature enablement, command scope and runtime limits. |
| Local automation | Explicit enablement and authorized target, session and operation. |
| Bounded work submission | Bounded-work opt-in, enabled executor and explicit file/command scope. |

Model evaluation is informative and does not authorize or block ordinary
advisory operations. Runtime admission still enforces permissions, supported
modalities and available resources.

Grouped code-generation status lists the configured actions in
`eligible_actions`. Availability reflects feature settings. Provider readiness
and resource capacity are checked for the actual request. Historical evaluation
results remain separate evidence.

`cpu`, `integrated`, `low`, `balanced`, `medium`, `high` and `max` are distinct
configuration profiles. Consult the live schema for enabled actions and the
runtime response for resource admission.

With the backend and device both set to `auto`, embeddings
prefer a compatible NPU, then an identified integrated GPU, a dedicated GPU,
other GPU candidates and finally CPU. Note that CUDA GGUF is NOT a supported NPU
format; Intel NPU/iGPU requires verified ONNX -> OpenVINO IR static-shape export.
Conflicting backend and provider settings yield no candidate. A listed candidate still needs a working runtime.

In `/api/capabilities`, the summary and the detailed embedding
entry use the same fields. Read `available`, `operational_state` and `reason`
for current availability. The separate `state` and `evidence_reason` describe
prior evaluation. Missing evidence appears grey. A red evaluation can coexist
with an available feature. A green evaluation does not prove that a provider
is loaded. `provider_readiness="not_checked"` means the request did not
establish readiness. The scheduler checks resources when work is submitted.

`local_ai_status` applies the connected MCP adapter's configuration to the
server's capability list. An action hidden by the adapter reports
`operational_state="feature_disabled"` and `reason="disabled_in_mcp_adapter"`.
This leaves the server's evaluation state intact. A failed status request
without capability data returns an empty capability map. If a capability
has no valid boolean availability, the response omits that entry and marks
the status degraded.

The loopback endpoint `/api/capabilities?surface=static` returns a versioned
snapshot for MCP discovery. Version 2 uses the boolean
`feature_flags.diagnostic_artifacts_enabled`. It carries no diagnostic output.
Client and server must agree on the snapshot version, configuration and registry.
An incompatible snapshot leaves the client's local discovery settings in place.

A high configured profile can have a lower observed hardware ceiling. Configured
CPU-capable actions remain visible. With the work orchestrator enabled, a missing
text route or insufficient hardware leaves `status`, `wait`, `get` and `cancel`
available for existing work and hides `submit`.

## Model scope and bounded execution

Task strategy controls the execution budget independently of the selected model.
The prompt capability map describes intended advisory work for explicitly listed
identities. It does not select a model or establish its quality. Vision requires
a route that supports image input.
No role replaces security decisions, final verification or authorized mutation.
A candidate outside the map does not acquire capability from its parameter count.

Capability lookup recognizes exact catalog identities and explicitly listed
quantization aliases while preserving the requested model identity. An unknown
model has no declared task capabilities. A name containing `7b`, `14b` or `vl`,
or assignment to a vision role, does not establish capabilities. Preprocessing
uses its separately configured route. The map describes intended use, not measured
quality, installation status or provider readiness.

The tool-aware loop in [tool_agent.py](../src/local_ai_hub/tool_agent.py) caps a
run at three model steps and six tool calls, with lower configured limits still
respected. Bounded work has its own stricter scope/budget contract; do not equate
tool-agent limits with the general work-orchestrator configuration. The caller
and primary agent remain responsible for reviewing proposed edits and actual
validation results.

Semantic quality checks annotate weak, malformed, empty or unrelated output.
Model suggestions remain advisory, and operation errors remain errors. Exact
source evidence, permissions, revision checks and verification receipts are
controlling. Search-summary failure must not replace exact search results.

## Placement and fallback

Embeddings use their independently configured provider/device.
Hardware overlays can select CUDA, llama.cpp, or Intel OpenVINO paths. Read runtime status
before claiming GPU/NPU use. When embeddings cannot run, retrieval falls back visibly
to deterministic lexical/FTS5 search. CPU execution must follow the configured provider/device policy.

Automatic generation fallback follows the configured model roles and fallback
limit. Model-name capability guesses and quality tiers do not gate these calls.
An explicitly selected model bypasses substitution. Provider support, installed
availability, context budget, cancellation and resource admission are checked
at use. Preprocessing retains its separate configured route.
Timing calibration does not qualify a model for a task. Pure generation cache
identities include the execution contract. Whole mutable tool stages do not reuse
a previous assessment; independent checks also bypass completed-generation reuse.

FP4 eligibility comes from the shipped
[static catalog](../src/local_ai_hub/data/fp4_model_support.json), including its
pinned observations and platform/provider restrictions. GPU FP4 capability alone
does not rewrite tags. The installer reads that catalog; it does not establish a
fresh benchmark or independently qualify every listed model.
The current Ollama `qwen3.5:9b-nvfp4` tag is MLX-only, so it is not eligible for
Windows auto-routing; the older CUDA measurement does not qualify this artifact.

Local transcription is available when local task execution is enabled. It uses
the `whisper-bounded-v2` CPU worker with an already installed OpenAI Whisper
checkpoint verified against its official SHA-256. Evaluation and latency
measurements remain informational; they do not prevent a user-requested transcript.
The runtime checks actual model availability, reserves CPU memory from verified
checkpoint size, enforces the request deadline and model-call/token budget, and
never downloads missing weights on the installed path. Language may be explicit
or automatically detected by Whisper.

Each call decodes one audio chunk of at most 30 seconds with one greedy trajectory
and an enforced sampled-token limit. The shared request budget bounds all chunks,
model setup, verification, conversion and cancellation waits; total audio remains
bounded to 300 seconds. Reaching the token limit returns an incomplete transcript,
and uncertain worker cleanup retains its CPU reservation.

The older CLI adapter is retained for portable source fixtures; its separate
`allow_model_downloads` switch does not authorize downloads by the installed
bounded worker. See [bounded transcription](EXECUTION_POLICY.md#bounded-transcription)
for request fields and runtime limits.

## Interpreting results

A benchmark runner's `success=true` means the runner completed, not that every
case met quality criteria. Check per-case status, model identity, provider,
context, actual token count, repetitions and task-specific scoring. A configured
vision-only role cannot be qualified by an unrelated text request.

When the operating system reports battery power below 80%, the Hub pauses
background preprocessing, rejects new background inference and limits
foreground model context to half of its normal budget. Preprocessing resumes on
AC power or at 80% charge only when the battery policy owns the pause; manual
pauses remain in effect. Unknown power status does not activate battery saver.

Dated model inventories and RTX measurements are preserved in the
[historical capability snapshot](history/2026-12-01-model-capabilities.md) and
[historical host inventory](history/2026-12-01-local-model-capability-inventory.md).
They do not identify today's installed models or validate this branch. The
[current capability inventory](LOCAL_MODEL_CAPABILITY_INVENTORY.md) maps source
surfaces to their controlling contracts.

### Optional Basalt reference provisioning (Windows x64 CLI)

For a **fresh** compatible native CUDA installation only, explicitly enable local model provisioning in the setup choices JSON (`"pull_ollama_models": true`), then pass `--provision-basalt --basalt-uv C:/path/uv.exe --basalt-python C:/path/python.exe --basalt-cuda-dir C:/path/CUDA13/bin --basalt-models-root C:/AI/models` to `tools/setup.py --non-interactive --setup-choices <choices.json>`. All paths must name explicit local prerequisites; Python 3.12–3.14 and CUDA 13 cuBLAS/Lt must already be installed. Optional `--basalt-existing-pack` and `--basalt-existing-archive` reuse exact pinned files in place. Setup offers this registered High-class STQ3 reference only for Auto, High, or Max profiles with the matching hardware and prerequisites. Explicit CPU, Integrated, Low, Balanced, and Medium profiles cannot provision it; hardware discovery can still report observed compatibility or theoretical tiers without enabling or downloading them. Setup refuses incompatible hardware, explicit provider overrides, old installs, or skip-model-pull; it does not install drivers or acquire unrelated model downloads. The 28.51 GB pack and 106 MB release archive retain their original immutable identities; private environment storage is extra.

The optional stage runs after native fallback provisioning and verifies the native doctor without loading weights. The setup report's `model_provisioning.basalt_reference` is `provisioned_not_qualified` on success or `unavailable` on failure; no Basalt role or provider is enabled. A future explicit local scheduler acceptance is required before choosing a supported Basalt role. Graphical setup still shows the candidate without selecting it until local prerequisite selection is integrated.
