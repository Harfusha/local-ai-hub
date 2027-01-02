# Model distribution

Use the current source catalog and effective host configuration, not an old
default table. A repository, pinned digest or configured model ID identifies a
candidate; none proves that its bytes are installed, the requested device can
run it, or a workload has passed qualification. Current artifact identity and
recipe declarations live in [selected stock packs](../src/local_ai_hub/selected_stock_packs.py)
and [defaults.toml](../src/local_ai_hub/defaults.toml).
The optional [GGUF distribution registry](../src/local_ai_hub/model_distribution.py)
is currently empty; it is not the native managed stock catalog.

## Current role and artifact policy

| Role | Selected identity or policy | Distribution and qualification |
|---|---|---|
| Typed Decision | Deterministic baseline, then an eligible classical CPU Decision artifact. | Neural Laya Decision checkpoints are retired. Legacy Laya field/API names are compatibility surfaces, not a reason to provision a checkpoint. Real training requires reviewed local data; qualification and activation are separate. |
| Embedding | Nomic Embed Text v2 MoE Q5_K_M GGUF, 256 dimensions; one selected model identity. | Logical model `nomic-ai/nomic-embed-text-v2-moe`; artifact source `nomic-ai/nomic-embed-text-v2-moe-GGUF`. Managed llama.cpp CPU is the shipped fallback/default; a CUDA route is a separate exact hardware-bound candidate. |
| Retrieval ranking | Deterministic hybrid fusion; lexical fallback is degraded and used only when the retrieval contract permits it. | Neural reranker retired; do not install BGE or another cross-encoder for this role. |
| Preprocessing, discrete GPU | `ggml-org/Qwen3.5-4B-GGUF` Q4_K_M plus the exact paired DFlash2 Q4_K_M draft. | Managed CUDA short 4k and long 64k recipe candidates, n7 and Q4_0 K/V; select by actual workload and fit, not a named hardware tier. |
| Preprocessing, constrained hardware | `google/gemma-4-E2B-it-qat-q4_0-gguf` E2B QAT Q4_0. | CPU fallback and exact Arc/OpenVINO stock candidates. NPU/iGPU support on any vendor is a qualification question, not blanket support or a blanket ban from one failed Intel trial. |
| Foreground Fast / primary / Max | Selected MiniCPM5 NVFP4+DSpark (Basalt), Qwen4 35B STQ3 (Basalt), and Mistral95 IQ2_XXS (Magnitude) identities. | Pinned references in [model tiers](../src/local_ai_hub/model_tiers.py), not stock install recipes or active defaults. Max is a model role, not a hardware tier; its exact configured Magnitude route and current admission are required. |
| Vision | Qwen3.5 9B NVFP4 and matching projector. | Stock candidate with a partial quality gap; actual model, projector, runtime, KV and reserve fit plus workload qualification are required before advertising execution. |

The operating order is deterministic preparation and validation, classical ML
when qualified, then AI where the remaining work warrants it. Preprocessing,
retrieval, foreground and vision are distinct roles. Preserve the Nomic model
identity and configured 256-dimensional space: a backend or vector-space
change needs its own qualification and index migration, never silent BGE
fallback, mixed-vector reuse or truncation. For the notebook, retain the
qualified CPU path when available; other vendor-supported iGPU/NPU candidates
require exact device, runtime, operator/precision, placement, resource and
quality proof. Failed or unavailable acceleration can fall back to an
independently qualified CPU route. OpenVINO/ROCm/Metal/SYCL and vendor-specific
support declarations do not establish GGUF interoperability.

Prefer official Basalt where its exact platform, artifact, resources and
quality qualify; consider Magnitude for materially oversized candidates only
where its actual placement/offload plan and measured quality qualify. Neither
provider is a prerequisite for general hardware support. Use an independently
qualified native fallback when specialized providers do not fit. Vulkan and
PAI-Basalt are not selected distribution routes. See
[hardware defaults](HARDWARE_MODEL_DEFAULTS.md) and the current [feature](../src/local_ai_hub/features.py) and
[operation contracts](../src/local_ai_hub/operation_contracts.py) for execution boundaries.

## Downloads, cache and integrity

Use [selected pack runbook](SELECTED_MODEL_PACK_RUNBOOK.md) for managed native
manifests, staging, receipts, qualification and activation. For an unmatched
host or missing role recipe, run the existing advisory discovery command with
an input containing the role and `"candidate_catalog":"selected_stock_models"`:

```text
python -m tools.recipe_discovery --input request.json
```

With no supplied hardware snapshot it detects the local inventory. The plan
separates signed compatible recipes, unqualified candidate declarations,
missing capability/backend evidence and theoretical vendor alternatives.
Fast, primary and Max currently report their exact selected role/backend gap
even when the stock candidate list is empty; this is not an executable
recipe or a download request. Confirm exact artifact and runtime closure,
physical fit and measured workload before staging or selecting a route.

`models.allow_hf_downloads` and `features.pull_models_during_setup` default to
`false`. A configured tag or repository does not authorize network
acquisition, start Ollama, or register a model. Missing artifacts remain
unavailable until separately approved provisioning. Reuse an existing cache
only within its verified identity and integrity contract. The installer and
managed runtime own exact artifact verification, safe staging, rollback and
actual runtime readiness. Do not copy model weights, compiled device caches
or state databases between hosts as if those proved compatibility.

Setup does not provision the retired neural Decision checkpoint or a neural
reranker. Qualified classical CPU Decision artifacts and managed Nomic or
preprocessing candidates use their own existing training, installation and
runtime paths. Local NLP/OpenVINO dependencies do not themselves install or
qualify a model. Follow [installation](INSTALLATION.md) and the proper role
runbook rather than the optional Ollama GGUF registration path by default.

## Evaluation and provenance

A pinned artifact identifies selected bytes; it does not establish accuracy,
latency, safe device placement or current release acceptance. Compare model
outputs against a fixed held-out dataset and record the exact artifact,
provider, hardware, revision and evaluation command. See
[model training](MODEL_TRAINING.md) for the workflow.

### Historical reranker comparison (2026-12-24; retired role)

Matched CUDA FP32 evaluation compared stock BGE with the retired fine-tuned
checkpoint on 104 fixed queries (1,376 candidate pairs). Stock achieved 84.6%
top-1 and MRR 0.899; the fine-tuned model achieved 74.0% and 0.816. On the
40 exploratory code queries the top-1 results were 32/40 versus 19/40; on the
64 public MTEB Czech/English query lists they were 56/64 versus 58/64.
Pair throughput was 172.4 versus 170.9 pairs/s, with the same 2.44 GiB of
framework-reserved GPU memory. The code fixture is exploratory, not a
verified independent training split; public source qrels are separate.

At that checkpoint, AdamPC served stock BGE v2 M3 through its existing Hub
install: the restart completed, the live reranking endpoint selected the correct
source candidate and reported Torch/CUDA, and the retired exact local cache was
removed only after that proof. Embedding and Laya were unchanged at the time.
This observation is not a current deployment instruction.

The historical follow-up proposed GTE multilingual (306M), mMiniLM multilingual
(118M, including vendor OpenVINO INT8) and Jina multilingual (278M, official
ONNX). That exploration was superseded by retirement of the neural reranker.
Retain the independent relevance judgments for retrieval evaluation, not as an
instruction to provision or benchmark another cross-encoder.

Earlier reported model scores, the old hash table and publication notes remain
in the [historical distribution snapshot](history/2026-12-01-model-distribution.md).
They describe earlier evaluations and do not choose today's default profile or
validate a new installation. Check the distributed model's own license and model
card when redistributing an artifact.

### Historical Basalt explicit native prompt chunk (AdamPC)

The exact Qwen4 35B-A3B STQ3 pack on AdamPC passed isolated 131,072- and
262,144-token native context settings with NVFP4 KV, spec 8, resident budget
3 GiB, and explicit native `--prefill 4096`. The measured long prompts were
81,150 and 208,415 native tokens, respectively; all four/five expected facts
were recovered. The latter completed in 38.353 s, 248.4 decode tokens/s and
8.95 GB peak owned RSS. This is placement and synthetic long-context evidence,
not general quality qualification or a live default change.

An explicit model entry under `[basalt.models."<logical-id>"]` may declare
`prefill_chunk_tokens = 4096` with its exact `context_tokens` setting (131072
or 262144 for the above measured route). It is serialized into both native
planning and serving configuration, checked against the owned engine process
before readiness, then included in execution identity. Leave the key absent
for native automatic chunking. Do not set it as a shared multi-model option;
MiniCPM's experimental profile remains unchanged. The configured backend
context and operator model-execution tier limits are separate: each must allow
the desired request and actual native admission is still required. Other models
and hardware profiles are not qualified by these observations.

For this measured pack and engine digest, an explicit native chat/OpenCode
request above 64k can select the configured 128k/256k context without the
ordinary cold 64k heuristic. The already verified local artifact receipt,
exact model-local settings and unchanged physical guard are required; this
is not an automatic default, a resident assertion, or an admission bypass.
Insufficient role/context budget rejects the explicit request before dispatch
rather than silently shortening it. The scheduler still receives the exact
effective context, and native planning/owned-process checks remain decisive.

The managed proxy now also adapts the selected fixed native context for
requests without an explicit window. It widens inherited request-ledger
defaults only for this exact route, preserving explicitly configured operator
limits and caller caps. Positive output ceilings are fitted against actual
native tokenization (not the Hub's approximate token counter) at the full
fixed window; a lower explicitly requested logical window remains bounded.
OpenCode metadata may advertise the verified 256k context and a 64k output
ceiling for this model only; the gateway and scheduler still enforce the
specific selected route.

Offline proposed AdamPC configuration (not applied): selected STQ3 entry
`context_tokens = 262144`, `prefill_chunk_tokens = 4096`, `kv = "nvfp4"`,
`resident_budget_gib = 3`, `vram_reserve_mib = 2560`; retain spec 8, 10 GB
owned RAM cap, 16 GB VRAM-delta cap and 6144 MiB RAM reserve. Set generic/fast
logical defaults to 65536, smart/OpenCode to 131072, large context 131072,
maximum 262144 and prompt maximum 258048 in these four tiers. Existing native
reasoning Qwen27 (65536), vision (8192) and background profile projections
were checked unchanged in the prospective configuration. The global ledger
and model role selections remain unchanged. After controlled idle restart,
prove exact 256k native startup and one full synthetic archive chat request;
record native input count, all five facts, actual resource ceilings and
settled ledger usage. Previously observed native benchmark remains independent
of this unperformed live managed request.
