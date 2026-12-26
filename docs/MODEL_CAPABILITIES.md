# Local model capabilities and routing

Configuration, action discovery, backend readiness and task quality are separate
questions. A model name or hardware profile does not prove installed weights,
image/tool support, GPU residency or acceptable output. The connected MCP schema
reports actions enabled by that installation's current configuration and
profile. Ordinary requests check the actual configured provider/model and current
request/resource limits. Optional evaluation evidence describes measured task
quality; it does not gate normal dispatch. See
[execution policy](EXECUTION_POLICY.md) for request budgets and resource admission.

Set `models.primary` to an installed, suitable text model ID to use one
foreground identity for coding, reasoning, general assistance and configured OpenCode.
Task strategy still controls the request's reasoning and context settings.
Vision, background, draft, embedding, reranking and preprocessing routes remain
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
Reranking availability follows the RAG and reranker config. Evaluation manifests
are informational and never gate a configured local reranker; the actual runtime
load and request report missing packages, incompatible vectors, resource pressure,
or provider errors when they occur.

For the bundled BGE embedding and reranking models, a complete cached snapshot
with the configured revision and matching weight hash loads offline even when
downloads are enabled. A hash mismatch stops loading. If a CUDA worker cannot
open a resolved local snapshot, it reports the original error and keeps the
requested model identity.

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
| `models.embedding` | `Harfusha/local-ai-hub-bge-small-en-v1-5-code` | Configured embedding artifact; provider, dimensions and vector-space identity are checked at use. |
| `models.reranker` | `BAAI/bge-reranker-v2-m3` | Configured reranker artifact; runtime/provider availability is checked when used. |
| `features.pull_models_during_setup` | `false` | Explicit setup download permission. Configured models do not require a quality receipt; availability is checked at runtime. |
| `features.bounded_local_work` | `true` | The flag exposes bounded submission; runtime still checks the executor, task/path scope, applicable authorization and request/resource limits. Quality evaluations do not gate submission. |
| `background_gpu.enabled` | `true` | Idle background preprocessing still requires compatible provider and scheduler admission; the CPU profile disables the GPU worker and retains the CPU lane. |

Automatic hardware overlays and explicit user overrides produce the effective
configuration. `medium`, `high` and `max` permit complex advisory analysis and
code proposals when a selected local model has a configured provider; `balanced`
and above permit bounded review and search summaries. Local vision additionally
requires a configured vision-capable route; automated browser/application
operations require explicit `[automation].enabled=true` and scoped authorization.
The profile ceiling is not a provider-readiness claim. See [distribution](MODEL_DISTRIBUTION.md)
for pinned artifacts and [configuration](CONFIGURATION.md) for overrides.

## Effective model routing

`models.primary` selects the foreground generative model across task strategies. Without it, `ModelRouter` resolves configured role fallbacks. Vision, background and draft routes remain separate where configured. Hardware profiles supply candidates, and request admission checks actual placement and available resources. A configured name does not prove installation, quality or throughput. Explicit overrides remain authoritative.

The tables and measurements below describe earlier profile targets. Use the effective configuration and `hardware.profile_overrides` for current candidates. Do not infer a live model from a historical table.

## Historical profile routing targets

| Profile | `background_code` | `fast_code` | `heavy_code` | `reasoning` | `general` | `vision` |
| --- | --- | --- | --- | --- | --- | --- |
| `cpu` | — | — | — | — | — | — |
| `integrated` | — | — | — | — | — | — |
| `low` | — | — | — | — | — | — |
| `balanced` | `qwen3.5:4b-q4_K_M` | `qwen3.5:4b-q4_K_M` | `qwen3.5:4b-q4_K_M` | — | `qwen3.5:4b-q4_K_M` | — |
| `medium` | `qwen3.5:9b-q4_K_M` | `qwen3.5:9b-q4_K_M` | `qwen3.5:9b-q4_K_M` | `qwen3.5:9b-q4_K_M` | `qwen3.5:9b-q4_K_M` | `qwen3.5:9b-q4_K_M` |
| `high` | `gemma4:12b-it-q4_K_M` | `gemma4:12b-it-q4_K_M` | `gemma4:12b-it-q4_K_M` | `gemma4:12b-it-q4_K_M` | `gemma4:12b-it-q4_K_M` | `qwen3.5:9b-q4_K_M` |
| `max` | `gemma4:12b-it-q4_K_M` | `gemma4:12b-it-q4_K_M` | `gemma4:12b-it-q4_K_M` | `gemma4:12b-it-q4_K_M` | `gemma4:12b-it-q4_K_M` | `qwen3.5:9b-q4_K_M` |

These are conservative portable defaults from `hardware.PROFILE_OVERRIDES`
before physical inventory and provider selection. Empty roles are intentionally
unconfigured: CPU and integrated are auxiliary-only by default, with no
foreground text, vision or OpenCode model. Low below 4 GiB dedicated VRAM is
also auxiliary-only; at 4–<6 GiB a compatible explicitly configured provider may
use bounded Qwen3.5 2B Q4 (at least 8 GiB RAM) or 4B Q4 (at least 5 GiB VRAM and
12 GiB RAM), not heavy reasoning or code-generation actions. Balanced uses one
bounded model (4B, or 9B if at least 9 GiB dedicated VRAM and 16 GiB RAM are
detected). A manually selected workstation profile without adequate GPU does not
pull workstation weights. These are capacity projections, not measured CPU/iGPU
latency. With no matching configured provider, the foreground model actions are
not enabled merely because a profile lists a candidate.

For a compatible Windows x64 NVIDIA host using automatic mixed native CUDA
and Ollama routing, the existing pinned native installer selects:
- Medium 10–<12 GiB: MiniCPM5 IQ3 with 16k Q4 KV; no standalone OpenCode.
- Medium 12–<15 GiB, at least 16 GiB RAM: MiniCPM5 Q4 (32k) and Gemma 12B Q4
  for harder advisory reasoning; no standalone OpenCode.
- High ≥15 GiB with at least 24 GiB RAM: measured MiniCPM5 Q4 and Qwen3.8 27B
  IQ3 (64k Q4 KV for Qwen, 128k route cap for MiniCPM). Qwen owns the hardest
  reasoning and OpenCode, MiniCPM handles ordinary/advisory work.
- Max ≥24 GiB with at least 24 GiB RAM: the exact Qwen3.8 27B UD-Q4_K_M
  GGUF (15.43 GiB weights) is a conservative capacity projection at 64k Q4 KV;
  20–<24 GiB retains IQ3. No claim is made that Q4 is fully resident or faster
  until runtime admission and measurement confirm it.

Other provider/platform combinations use compatible portable Qwen/Gemma tags,
rather than pretending a managed Windows CUDA GGUF alias is pullable everywhere.
Max may select the official Ollama Qwen3.8 27B Q4 tag on sufficiently large
dedicated or Apple unified memory; its projector and context need additional
space. Vision remains a separately declared Qwen3.5 9B route when enabled.
Only actual healthy provider routes and available resources permit dispatch.
Explicit model/provider overrides retain precedence per role. One model is
scheduled resident at a time; no automatic Vulkan. The trained Harfusha BGE-small
code embedding and expanded Laya checkpoint retain their pinned identities. The
current reranker is the stock BAAI BGE v2 M3 replacement; preprocessing uses the
selected stock Gemma E2B or Qwen3.5 4B artifact, not retired trained preprocessing
weights. These auxiliary roles are independent of foreground provider selection.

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
Current free capacity must still pass admission; explicit settings win. The
separate CPU lane remains eligible during a GPU-only cooldown, with its own
resource and retry guards. The broader CPU context is unchanged at 32768 tokens.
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

The 2026-12-23 device-routing decision separates accelerator roles from the text capability ceiling. Preserve the current embedding and Laya identities until paired evidence supports a change. Stock BGE v2 M3 is the configured reranker replacement; verify the stock route on each host before retiring any degraded trained local copy. Preprocessing is selected independently per hardware. Retrieval prefers a usable, compatible NPU, then an explicitly identified iGPU, then other supported providers/CPU. Preprocessing and Laya prefer an explicitly identified iGPU; do not treat an unpinned GPU alias, an unsupported runtime or a CPU fallback as proof of iGPU use. Dedicated GPU or CPU fallback is reported honestly, and unsupported Vulkan is not automatically enabled. These preferences do not qualify a previously unverified runtime.

| Effective profile | Dedicated VRAM | Proposed text models | Default capability ceiling |
| --- | --- | --- | --- |
| `cpu` | None | No foreground model by default; optional explicit bounded model | Deterministic/indexed tools and auxiliary processing; no general local reasoning or autonomous coding by default |
| `integrated` | Shared RAM, not dedicated VRAM | Auxiliary preprocessing candidate only by default; no foreground LLM | Deterministic/indexed tools, NPU/iGPU retrieval/preprocessing/Laya, no general coding by default |
| `low` | <6 GiB | <4 GiB auxiliary-only; 4–<6 GiB bounded Qwen 2B or 4B Q4 only on actual fit | Limited simple tasks only when supported; no complex reasoning/delegation/scaffolding or autonomous work |
| `balanced` | 6–<10 GiB | Qwen 3.5 4B or 9B Q4 if genuinely resident with context/reserve | Simple + bounded medium assistance; no autonomous complex coding |
| `medium` | 10–<15 GiB | MiniCPM5 15B Q4/IQ3 according to actual fit; Gemma 12B Q4 alternative for role-specific needs | Fast + Smart advisory work, scoped code proposals; no default Max autonomous route |
| `high` | 15–<20 GiB | MiniCPM5 15B Q4 + Qwen 3.8 27B IQ3 (reference RTX 5070 Ti measured) | Fast/Smart/Max, complex and standalone coding as permitted by the caller |
| `max` | ≥20 GiB | Qwen 27B Q4 or a larger compatible MoE only when it fits with the intended context and measured quality | Full capable action set subject to the actual model/runtime/resource limits |

Apple unified-memory thresholds remain separate; do not treat shared RAM as dedicated VRAM. All profiles retain deterministic project introspection, lexical/RAG retrieval and specialized preprocessing/Laya where the actual provider is usable. The model proposals for unmeasured hardware are estimates, not measured performance claims. On the reference Intel Core Ultra 155H iGPU, Qwen3.5 4B/9B prepared 3/10 and 2/10, direct difficult tasks 0/6 for Qwen3.5 4B and Qwen3-VL4B; Gemma E4B QAT direct 3/10 (one hard task), 16.46 tok/s and 6.16 GiB peak RAM. These do not support general Smart/Max routing there. On RTX 5070 Ti, Qwen3.8 IQ3 own preparation 5/6 complex tasks; MiniCPM Q4 normal Caveman 3/6 and much faster; Qwen Q4 partial offload was much slower. Do not equate model architecture or number of parameters with capability.

The effective `CAPABILITY_REGISTRY`, `FeatureSet.operation_enabled` and operation/schema generation share the minimum tiers below. Low-VRAM bounded assistance is available only if a selected text role has a configured provider route. A stale unrelated native mapping does not enable semantic actions. CPU/integrated and auxiliary-only Low profiles retain deterministic, retrieval, preprocessing, Laya and independent tools, but no general model actions by default. Per-request evaluation receipts are not access gates; runtime provider admission, context and resource availability are separate.

### Native-only CUDA installer candidate

`native_only_text_profile` plans exact registered Windows x64 NVIDIA assets without activating them, downloading weights or starting inference. CPU, integrated and Low (<6 GiB) remain without a default native foreground route until a smaller artifact/fit is proven. Balanced uses Qwen3.5 4B Q4; Medium proposes MiniCPM5 IQ3 or Q4 depending on capacity; High and Max propose MiniCPM5 Q4 ordinary plus Qwen3.8 27B IQ3 for reasoning/OpenCode on sufficient hardware. Max Q4 and native vision require separately registered/verified artifacts and fit. Other hardware remains on explicitly supported existing providers. Basalt's compatible-hardware detection does not qualify or install a model; existing explicitly configured providers and user roles are not replaced by this planner. A separate registered Basalt Windows x64 v0.11.0 STQ3 reference candidate is now visible in an eligible fresh opt-in review, unselected and unprovisioned. It pins the exact 28.51 GB community STQ3 model revision and official runtime archive digest; current native CUDA remains the selected fallback until on-device guarded acceptance. Other published STQ tiers are theoretical and not automatically selected; Linux/Arm platform prerequisites are diagnostic only. The reference uses 10 GB decimal owned physical RAM (9536 MiB rounded down), 6 GiB host floor, 2 GiB free VRAM floor and resident budget4 GiB, not a 10 GiB physical cap. Native setup must verify required driver/OS/cuBLAS and the frozen private Python environment, never auto-install drivers or treat file presence as model qualification.

An explicitly selected `llama_cpp.lazy_load_models = true` native-only configuration requires managed CUDA, selected logical models with exact individual filenames/digests, `allow_cpu_fallback = false`, disabled Ollama and no Ollama fallback. Setup provisions/verifies files only when model downloads are authorized; with downloads disabled it verifies cached assets or reports them missing. The supervisor never eagerly starts this policy. The scheduler owns first-request router startup and verifies exclusive CUDA residency and fresh post-unload admission before model load. Requests do not fetch missing assets. A successful provisioning receipt lets the unloaded model appear in the installed listing without hashing the whole artifact during status; changed/missing file identity invalidates that listing. Model loaded state remains separately observed. Candidate recommendations are theoretical outside the measured reference. Only a fresh installer with explicit local-model provisioning opt-in and no existing config, provider/model or conflicting tuning selects the plan into its reviewed temporary configuration. Existing installations and generate-only runs are unchanged. The Windows review lists exact candidate artifact names and sizes, not a legacy pinned model, and successful lazy setup reports provisioned-on-demand separately from runtime admission. No configuration change or download is performed by inspection alone.

## Capability profiles

These are effective hardware policy minimums for configured operations, not measured performance or physical model qualification. A compatible configured model route is also required for local model actions.

| Capability | Minimum profile | Additional gate |
| --- | --- | --- |
| Repository search summaries | `balanced` | Per-call `summarize_results=true`; advisory local inference uses normal request/context budgets. Exact search rows remain authoritative; evaluation receipts do not gate access. |
| Local bounded exploration and review (`explore`, `review`) | `balanced` | Advisory only, configured local model. |
| Local complex text actions (`delegate`, `reason`, `second_opinion`, `continue`, `batch`) | `medium` | Advisory only, configured local model and normal request/context budgets. |
| Repository diff review | `balanced` | Available with local task inference, repository scope and cancellation. |
| Repository delegation and `solve` | `medium` | Available with local task inference; results advisory. |
| Vision | `balanced` | Tasks and `features.vision` enabled. Native providers must map the named model; Basalt must enable image input. Each request verifies actual capability and resources. |
| Code-generation proposals (`complete_code`, `scaffold`, `speculative_draft`) | `medium` | Available with local task inference. Evaluation is informational; generated code is returned as an unvalidated proposal and is never applied by this action. |
| Speculative lint | `cpu` | Runs local commands only when `speculative_lint.enabled=true`; command scope and runtime limits remain enforced. |
| Local automation | `cpu` | `[automation].enabled=true`; the broker checks the configured target, owned session and each requested operation. Model evaluation does not authorize or block a direct operation. |
| RAG reranking | `cpu` | RAG and reranker are enabled; installed runtime/provider availability is checked when used. |
| Bounded work `submit` / `continue` | `high` | Bounded-work opt-in and enabled executor. File scope remains explicit; only listed commands can run, and an empty command list runs no shell. Model evaluation and manual permissions objects are not required. |

Grouped code-generation status lists the configured actions in
`eligible_actions`. Availability reflects feature settings. Provider readiness
and resource capacity are checked for the actual request. Historical evaluation
results remain separate evidence.

`cpu`, `integrated`, `low`, `balanced`, `medium`, `high` and `max` are distinct
configuration profiles. Consult the live schema for enabled actions and the
runtime response for resource admission.

In `/api/capabilities`, the summary and the detailed embedding and reranking
entries use the same fields. Read `available`, `operational_state` and `reason`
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

## Model scope and bounded execution

The prompt capability map describes intended work: the 0.5B tier handles extraction,
classification and compression; the 1.5B Qwen2.5-Coder tier is preprocessing-only;
the declared foreground 3B model handles bounded review/test plans; declared 7B
and larger code/reasoning models handle broader advisory analysis. Declared
vision models handle image observations.
No role replaces security decisions, final verification or authorized mutation.
A candidate outside the map does not acquire capability from its parameter count.

Capability lookup recognizes exact catalog identities and explicitly listed
quantization aliases while preserving the requested model identity. An unknown
model has no declared task capabilities; a name containing `7b`, `14b` or `vl`,
or assignment to a vision role, does not grant them. The pinned `prep-v3` and
`prep-v4` models are intended for preprocessing. This map describes intended
use, not measured quality, installation status or provider readiness.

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

Embeddings and reranking use their independently configured provider/device.
Hardware overlays can select CUDA or Intel OpenVINO paths. Read runtime status
before claiming GPU/NPU use. When reranking cannot run, retrieval may retain its
candidates with heuristic ranking; that is degradation, not a successful model
inference. CPU execution must follow the configured provider/device policy.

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
