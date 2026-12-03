# Local-model capability inventory

This is a source map of inference and model-adjacent surfaces. It is not an
installed-model inventory or a hardware qualification. For current profile
thresholds, defaults and route targets, use [Model capabilities](MODEL_CAPABILITIES.md).
The connected MCP schema projects the canonical qualification manifest.
[Qualified execution](EXECUTION_POLICY.md) describes exact task/host identities,
request budgets and the distinction between evidence and live resource admission.

## Surface ownership

| Surface | Model involvement | Contract |
| --- | --- | --- |
| `local_ai_status` | Readiness/configuration diagnostics; do not treat a capability list as inference. | Compact `brief` schema; provider readiness can be `not_checked`. |
| `local_ai_task` | Compression, review/reasoning, optional vision/code proposals and model evaluation; job recovery itself need not run a model. | Per-action profile, feature, provider and quality gates. |
| `local_ai_repo` | Exact search/source/index/diff/impact are deterministic or indexed. `solve`, model review/delegation and opted-in summaries may invoke models. | Source evidence and coverage remain authoritative. |
| `local_ai_rag` | Embeddings and optional cross-encoder reranking; retrieval alone is not LLM answer synthesis. | Root/workspace binding, provider/device configuration and the reranker gate. |
| `local_ai_coord` | Plans, tasks, memory, leases and verification are deterministic state operations. `laya_decision` and explicit critic/model-review workflows can invoke their configured models. | Typed Laya/critic contracts do not grant mutation or completion authority. |
| `local_ai_work` | Explicitly admitted bounded work can run models and scoped edits. Status/wait/get/cancel are recovery controls. | High-profile submission ceiling, bounded permissions, current task-quality evidence and primary-agent review. |
| `local_ai_artifact` | Exact persisted source/evidence/artifact retrieval; no inference is implied. | Scope, freshness and bounded paging. |

## Source and route map

| Workflow | HTTP surface | Source |
| --- | --- | --- |
| Semantic tasks and compression | `/api/delegate`, `/api/reason`, `/api/review`, `/api/second-opinion`, `/api/compress` | [operation contracts](../src/local_ai_hub/operation_contracts.py), [MCP task adapter](../src/local_ai_hub/mcp_tools_task.py) |
| Routing | `/api/route` | HTTP accepts `query` / `text`; MCP translates its canonical task/context fields. |
| Repository analysis | `/api/solve/repo`, `/api/review/diff`, `/api/delegate/repo` | Profile/feature checks are action-specific; available exact tools do not imply these actions are enabled. |
| Search summaries | `/api/search` with `summarize_results=true` | Exact results stay separate from bounded generated summary and citation validation. |
| Async execution | `/api/async-jobs` | Underlying action admission is checked at submission/execution; existing-job recovery is separate. |
| Bounded edits | `/api/work-orders` | [work_orchestrator.py](../src/local_ai_hub/work_orchestrator.py) |
| Embedding retrieval and reranking | `/api/rag/search` and RAG indexing/ingestion routes | [rag.py](../src/local_ai_hub/rag.py), [features.py](../src/local_ai_hub/features.py) |
| Laya typed advice | `/api/laya/decision` | Root-scoped evidence and registered choices; optional real task identity. |
| Independent task critic | `/api/agent-state/verification` with `critic_review` | [execution_critic.py](../src/local_ai_hub/execution_critic.py), [verified execution](VERIFIED_EXECUTION.md) |
| Transcription / browser capture | `/api/task/transcribe`, `/api/task/browser` | Separate providers and permission policies; capture alone is not image-model inference. |

A route name, static inventory row or enabled feature does not prove that the
handler ran, a model loaded, GPU memory was reserved or output met quality
criteria. [API coverage](API_COVERAGE.md) records source inventory evidence and
must be interpreted with those limits.

## Before relying on a local-model role

1. Inspect the installation's actual configuration and live tool schema.
2. Check the selected provider and installed model identity without triggering an
   unrequested model download or changing another process's GPU reservation.
3. Run the applicable bounded role evaluation with real source evidence and
   explicit operation scope. Record failed, queued, cancelled and unknown
   outcomes as such.
4. Review task-quality results separately from latency, throughput and device
   measurements. Do not promote a role from a successful smoke response alone.

Model flags are not universal opt-ins: shipped reranking and bounded-work flags
are true, and hardware overlays enable more roles at `medium` and above. Backend,
profile, explicit scope and quality gates remain independent. Ordinary context
retrieval does not automatically launch Laya; explicit typed advice and critic
workflows have their own contracts.

## Historical observations

The [2026-12-01 archived inventory](history/2026-12-01-local-model-capability-inventory.md)
preserves earlier RTX 5070 Ti samples, request IDs, model lists and unresolved
evaluation notes. Those are dated observations of specific hosts/revisions.
They do not resolve current installed-model counts, current queue state or the
acceptance status of a newer revision. [Agent evaluation](agent-evaluation/README.md)
contains the evaluation protocol and recorded results.
