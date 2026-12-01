# Local model capabilities and routing

Configuration, action discovery, backend readiness and task quality are separate
questions. A model name or hardware profile does not prove installed weights,
image/tool support, GPU residency or acceptable output. The connected MCP schema
reports the actions available to that configured installation.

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
| `cpu` | `qwen2.5-coder:3b` | `qwen2.5-coder:3b` | `qwen2.5-coder:7b` | `qwen3.5:9b` | `qwen2.5-coder:7b` | `qwen3-vl:4b` |
| `integrated` | `qwen2.5-coder:3b` | `qwen2.5-coder:3b` | `qwen2.5-coder:7b` | `qwen3.5:9b` | `qwen2.5-coder:7b` | `qwen3-vl:4b` |
| `low` | `qwen2.5-coder:3b` | `qwen2.5-coder:3b` | `qwen2.5-coder:7b` | `qwen3.5:9b` | `qwen2.5-coder:7b` | `qwen3-vl:4b` |
| `balanced` | `qwen2.5-coder:3b` | `qwen2.5-coder:3b` | `qwen2.5-coder:7b` | `qwen3.5:9b` | `qwen2.5-coder:7b` | `minicpm-v:8b` |
| `medium` | `qwen2.5-coder:3b` | `qwen2.5-coder:7b` | `qwen2.5-coder:7b` | `qwen3.5:9b` | `qwen3.5:9b` | `minicpm-v:8b` |
| `high` | `qwen2.5-coder:3b-instruct-q4_K_M` | `qwen2.5-coder:7b-instruct-q4_K_M` | `qwen2.5-coder:14b-instruct-q4_K_M` | `qwen3.5:9b-q4_K_M` | `qwen3.5:9b-q4_K_M` | `minicpm-v:8b` |
| `max` | `qwen2.5-coder:7b-instruct-q4_K_M` | `qwen2.5-coder:7b-instruct-q4_K_M` | `qwen2.5-coder:14b-instruct-q4_K_M` | `qwen2.5-coder:14b-instruct-q4_K_M` | `qwen3.5:9b-q4_K_M` | `minicpm-v:8b` |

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

Brief status exposes configuration-level capability reasons and
`provider_readiness="not_checked"` where readiness was not inspected. A generated
policy or a true feature flag must not be used as a model benchmark receipt.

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
calibration does not qualify a model for a task. Generation and stage cache
identities include the substitution contract so older cached substitutions do
not bypass these checks.

FP4 eligibility comes from the shipped
[static catalog](../src/local_ai_hub/data/fp4_model_support.json), including its
pinned observations and platform/provider restrictions. GPU FP4 capability alone
does not rewrite tags. The installer reads that catalog; it does not establish a
fresh benchmark or independently qualify every listed model.

Transcription has its own opt-in provider/cache settings. The Whisper CLI path
requires verified cached weights by default; downloads use its separate
`allow_model_downloads` permission. Current CLI admission uses explicit CPU
selection; a model name does not imply GPU transcription support.

## Interpreting results

A benchmark runner's `success=true` means the runner completed, not that every
case met quality criteria. Check per-case status, model identity, provider,
context, actual token count, repetitions and task-specific scoring. A configured
vision-only role cannot be qualified by an unrelated text request.

Dated model inventories and RTX measurements are preserved in the
[historical capability snapshot](history/2026-12-01-model-capabilities.md) and
[historical host inventory](history/2026-12-01-local-model-capability-inventory.md).
They do not identify today's installed models or validate this branch. The
[current capability inventory](LOCAL_MODEL_CAPABILITY_INVENTORY.md) maps source
surfaces to their controlling contracts.
