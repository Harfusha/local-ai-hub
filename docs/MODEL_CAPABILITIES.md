# Local model capabilities and routing

Configuration, action discovery, backend readiness and task quality are separate
questions. A model name or hardware profile does not prove installed weights,
image/tool support, GPU residency or acceptable output. The connected MCP schema
reports the actions available to that installation after current task evidence
and host envelope checks. See [qualified execution](EXECUTION_POLICY.md) for the
canonical manifest, request budgets and provider activation contract.

## Capability semaphore

Capability `state` is evidence status: `green` qualifies the exact bounded
route, `amber` qualifies only stated and runtime-enforced conditions, `red`
records a known quality or compatibility failure, and `grey` means evidence is
missing, stale or otherwise unverified. Model names, parameter counts and
profiles are estimates only; they never promote a route to green. Qualification
is scoped to model artifact and variant, task, language, context, backend,
output schema, budgets and host evidence.

Each general task qualification and host measurement must carry the same
nonempty output-schema ID, task, purpose, language and qualification receipt ID.
The bounded-assist evaluator accepts only its task's registered schema ID.
Missing or mismatched fields leave the route unavailable until fresh evidence is
recorded; old evidence is not upgraded by a matching model name.

`operational_state` is separate: it reports whether a qualified capability is
currently available, blocked by profile/configuration, unqualified, or waiting
for its verified runtime to become ready. A busy queue is temporary admission
pressure, not a change to qualification. Discovery and runtime handlers both
recheck current evidence, so stale client schemas cannot authorize a removed
route. Portable provider markers bind generated file content and invalidate
stale same-version caches; they do not encode host identity or qualification
evidence. Effective setup output is configuration-aware, but qualification
changes after setup require regenerating installed instructions. The live MCP
schema and runtime gate remain authoritative while provider clients reload.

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
| `models.allow_hf_downloads` | `true` | Missing configured Hugging Face artifacts may be fetched; set `false` for cache-only use. |
| `models.embedding` | `Harfusha/local-ai-hub-bge-small-en-v1-5-code` | Configured embedding artifact, subject to pinned-file checks, runtime installation and device readiness. |
| `models.reranker` | `Harfusha/local-ai-hub-bge-reranker-v2-m3-code` | Configured reranker artifact; an enabled flag does not establish successful inference. |
| `features.pull_models_during_setup` | `true` | A setup download permission, not evidence that Ollama is enabled or a model is installed. Backend-specific setup gates still apply. |
| `features.local_reranking` | `true` | Optional RAG reranking is configuration-enabled; provider/device failure can still prevent inference. |
| `features.bounded_local_work` | `true` | The flag alone cannot admit a work submission: profile, executor, scope, permissions and quality gates remain. |
| `background_gpu.enabled` | `false` | Idle background GPU work requires explicit enabling and scheduler admission. |

Automatic hardware overlays and explicit user overrides produce the effective
configuration. In particular, `medium`, `high` and `max` profiles enable semantic
analysis, local vision, code generation and automation feature flags; `balanced`
and above enable search summaries. Do not describe those flags as universally
default-off. A vision route or enabled capability still needs a ready provider
and any operation-specific authorization. See [distribution](MODEL_DISTRIBUTION.md)
for pinned artifacts and [configuration](CONFIGURATION.md) for overrides.

## Profile routing targets

| Profile | `background_code` | `fast_code` | `heavy_code` | `reasoning` | `general` | `vision` |
| --- | --- | --- | --- | --- | --- | --- |
| `cpu` | `qwen2.5-coder:3b` | `qwen2.5-coder:3b` | `qwen2.5-coder:7b` | `mimo-v2.6:9b-q4_K_M` | `qwen2.5-coder:7b` | `qwen3-vl:4b` |
| `integrated` | `qwen2.5-coder:3b` | `qwen2.5-coder:3b` | `qwen2.5-coder:7b` | `mimo-v2.6:9b-q4_K_M` | `qwen2.5-coder:7b` | `qwen3-vl:4b` |
| `low` | `qwen2.5-coder:3b` | `qwen2.5-coder:3b` | `qwen2.5-coder:7b` | `mimo-v2.6:9b-q4_K_M` | `qwen2.5-coder:7b` | `qwen3-vl:4b` |
| `balanced` | `qwen2.5-coder:3b` | `qwen2.5-coder:3b` | `qwen2.5-coder:7b` | `mimo-v2.6:9b-q4_K_M` | `qwen2.5-coder:7b` | `mimo-v2.6:9b-q4_K_M` |
| `medium` | `qwen2.5-coder:3b` | `qwen2.5-coder:7b` | `qwen2.5-coder:7b` | `mimo-v2.6:9b-q4_K_M` | `mimo-v2.6:9b-q4_K_M` | `mimo-v2.6:9b-q4_K_M` |
| `high` | `qwen2.5-coder:3b-instruct-q4_K_M` | `qwen2.5-coder:7b-instruct-q4_K_M` | `qwen2.5-coder:14b-instruct-q4_K_M` | `mimo-v2.6:9b-q4_K_M` | `mimo-v2.6:9b-q4_K_M` | `mimo-v2.6:9b-q4_K_M` |
| `max` | `qwen2.5-coder:7b-instruct-q4_K_M` | `qwen2.5-coder:7b-instruct-q4_K_M` | `qwen2.5-coder:14b-instruct-q4_K_M` | `mimo-v2.6:9b-q4_K_M` | `mimo-v2.6:9b-q4_K_M` | `mimo-v2.6:9b-q4_K_M` |

These model maps come from `hardware.PROFILE_OVERRIDES`. The `max` heavy-code
route upgrades to `qwen2.5-coder:32b-instruct-q4_K_M` only when one detected GPU
reports at least 32 GiB VRAM. The baseline stays 14B without that evidence.
Explicit model overrides and the FP4 catalog may alter effective tags.

The preprocessing route keys are `cpu=qwen2.5-coder-prep-v3:1.5b`,
`integrated=qwen2.5-coder-prep-v3:1.5b`, `low=qwen2.5-coder-prep-v4:3b`,
`balanced=qwen2.5-coder-prep-v4:3b`, `medium=qwen2.5-coder-prep-v4:3b`,
`high=qwen2.5-coder-prep-v4:3b`, and `max=qwen2.5-coder-prep-v4:3b`.

These are separate trained preprocessing models. Draft/refiner roles also
remain separate from the foreground model map. A profile named `cpu` does not guarantee acceptable latency for every
configured foreground model.

File-card generation uses prompt contract `file-card-v8` with output schema
`preprocess.file-card.v7`. The prompt asks for a source-grounded description
of the file's behavior and a supporting quotation. Qualification must use the
current prompt contract and exact prompt text.

Semantic RAG uses both a reviewed retrieval route for the document or query
language and an embedding execution qualification for the corresponding
`document` or `query` purpose. If a reviewed document route still lacks its
execution qualification, background preprocessing stays queued for a later
retry and keeps any existing vectors.

## Capability ceilings

This table reports minimum profiles from `CAPABILITY_REGISTRY`, not measured
hardware performance or a promise that each feature is enabled.

| Capability | Minimum profile | Additional gate |
| --- | --- | --- |
| Repository search summaries | `balanced` | `features.search_summaries=true`, a per-call `summarize_results=true`, usable model route. |
| Diff review and semantic task analysis | `balanced` | `features.local_semantic_analysis=true`; task-specific quality requirements. |
| Repository `solve` | `medium` | `features.local_semantic_analysis=true`; current source evidence. |
| Vision | `cpu` | `features.local_vision=true`, valid configured vision role and ready provider. `features.vision` alone is insufficient. |
| Code-generation proposals | `medium` | `features.local_code_generation=true`; proposal authority is not permission to apply files. |
| Local automation | `medium` | `features.local_automation=true`, automation runtime configuration and explicit operation authorization. |
| RAG reranking | `cpu` | `features.local_reranking=true` and a usable configured reranker. |
| Bounded work `submit` / `continue` | `high` | Bounded-work flag, enabled work executor, exact file/command scope, task-quality gate and permissions. |

`cpu`, `integrated`, `low`, `balanced`, `medium`, `high` and `max` are distinct
profiles. Low-tier management, compression, route selection, evaluation and
existing-job recovery have separate action contracts. Unknown profile names are
handled conservatively by feature discovery. Consult the live schema instead of
copying a static action list from another profile.

Status exposes configuration gates separately from `execution_capabilities`, its
stable generation and each task's green/amber/red/grey evidence state.
`provider_readiness="measured"` refers to an eligible measured envelope; live
queue/resource admission remains per-request. Missing evidence is unknown, and
a generated policy or true feature flag is never a benchmark receipt.

## Model scope and bounded execution

The prompt capability map limits intended work: the 0.5B tier handles extraction,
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
`prep-v4` models retain their preprocessing-only scope. This map describes
intended use, not measured quality, installation status or provider readiness.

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

Automatic resident-model reuse and generation fallback require the replacement
to cover the requested model's declared scope for the operation. A tiny,
preprocessing-only, unknown or vision-only model cannot acquire code/reasoning
scope from a configured role label. Existing fallback tier restrictions still
apply. An explicitly selected model or heavy complexity bypasses resident-model
optimization; direct requests for custom models remain possible. Timing
calibration does not qualify a model for a task. Pure generation cache identities include the qualification and execution
contracts. Whole mutable tool stages do not reuse a previous assessment;
independent checks also bypass completed-generation reuse.

FP4 eligibility comes from the shipped
[static catalog](../src/local_ai_hub/data/fp4_model_support.json), including its
pinned observations and platform/provider restrictions. GPU FP4 capability alone
does not rewrite tags. The installer reads that catalog; it does not establish a
fresh benchmark or independently qualify every listed model.
The current Ollama `qwen3.5:9b-nvfp4` tag is MLX-only, so it is not eligible for
Windows auto-routing; the older CUDA measurement does not qualify this artifact.

Transcription is opt-in. An installed Hub uses the `whisper-bounded-v1` Python
worker recipe with verified cached OpenAI Whisper weights, an explicit qualified
language and CPU execution. Its current receipt must cover the exact checkpoint,
tokenizer, package version, decoding settings, audio duration and measured CPU/RAM
envelope. The worker reads the receipt again after model loading. Missing or
revoked evidence prevents decoding; the general bounded-assist qualification
suite does not qualify speech recognition.

Each call decodes one audio chunk of at most 30 seconds with one greedy trajectory
and an enforced sampled-token limit. The shared request budget bounds all chunks,
model loads, verification, conversion and cancellation waits. Audio must fit both
the measured duration limit and the implementation's 300-second ceiling. Explicit
language avoids an extra language-detection inference. Reaching the token limit
returns an incomplete transcript, and uncertain worker cleanup retains the CPU
reservation. The installed request path never downloads missing weights.

The older CLI adapter is retained for portable source fixtures; its separate
`allow_model_downloads` switch does not authorize downloads by the installed
bounded worker. See [bounded transcription](EXECUTION_POLICY.md#bounded-transcription)
for request fields and evidence limits.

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
