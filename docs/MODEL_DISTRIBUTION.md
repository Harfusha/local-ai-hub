# Model distribution

The repository configures the inference artifacts below. Treat repository names
as configured sources, not proof that downloads are reachable or weights are
already installed. Current revisions, filenames and integrity checks live in
[defaults.toml](../src/local_ai_hub/defaults.toml) and the
[distribution registry](../src/local_ai_hub/model_distribution.py); avoid copying
hashes into another configuration or relying on an old documentation table.

## Configured artifacts

| Role | Configured repository | Artifact and loading path |
|---|---|---|
| Laya decisions | `Harfusha/local-ai-hub-laya-run-expanded` | Pinned local checkpoint, loaded lazily for an eligible typed decision; read-only runtime status does not load it. |
| Embedding | `nomic-ai/nomic-embed-text-v2-moe` | Exact local Nomic Embed Text v2 MoE Q5_K_M GGUF, 256 dimensions; the only supported embedding identity. |
| Reranker | `BAAI/bge-reranker-v2-m3` | Official stock BGE v2 M3 CrossEncoder, resolved when the reranker loads. |
| Preprocessing, dGPU | `ggml-org/Qwen3.5-4B-GGUF` plus the paired DFlash2 draft | Exact Q4_K_M target and Q4_K_M draft; n7, Q4_0 K/V, short 4k or long 64k profile. |
| Preprocessing, weak hardware | `ggml-org/gemma-4-E2B-it-qat-GGUF` | Gemma E2B QAT Q4_0; CPU fallback candidate. Arc iGPU promotion remains gated on exact b13840/OpenVINO and 16k acceptance. |

The preprocessing models remain separate from foreground roles. Nomic is the
only embedding space; failed or unavailable Nomic must not fall through to a
different model or index namespace. Older sections below record historical
evaluations and installations; they do not override these selected model
identities or prove current activation. Laya and reranker descriptions remain
separate roles and are outside this three-model runtime selection.
See [model capabilities](MODEL_CAPABILITIES.md) for hardware-profile defaults,
provider gates and quality floors. Ollama is disabled by default; a configured
tag does not enable or start it.

## Downloads, cache and integrity

The selected local model manifests and runtime receipts are documented in the
[selected pack runbook](SELECTED_MODEL_PACK_RUNBOOK.md). Prepared local
manifests are host-bound candidates, not portable release packages. No
cross-host installer or public distribution is claimed until a versioned
capability manifest, verified artifact provenance, safe staging, rollback and
owner qualification exist.

`models.allow_hf_downloads` defaults to `false`; missing Hugging Face weights
stay cache-only until an operator explicitly enables provisioning. Enabling the
setting permits network access for missing configured artifacts. An existing
cache can satisfy first use without a download.

Setup no longer provisions the neural Laya Decision checkpoint. Decision can use
qualified classical CPU artifacts on demand. Legacy Laya checkpoint settings
may remain in older configurations; do not use them to provision Decision weights.

Hugging Face checkpoint resolution uses the configured pinned revision and
expected file hashes. Downloaded preprocessing GGUF files are verified against
the registry before registration and cached under the configured model/state
location. A checksum mismatch rejects the artifact. An already registered
Ollama tag can be reused without re-downloading the GGUF when Ollama can read
its model metadata. This check does not attest all the installed model bytes.

The relevant runtime must also be installed, such as `local-nlp` for the
configured embedding/reranker path. The trained GGUF registration path requires
a configured, available Ollama provider. Follow
[installation](INSTALLATION.md) and inspect actual runtime status before treating
a model as usable. The runtime and download settings are separate controls.

## Evaluation and provenance

A pinned artifact identifies selected bytes; it does not establish accuracy,
latency, safe device placement or current release acceptance. Compare model
outputs against a fixed held-out dataset and record the exact artifact,
provider, hardware, revision and evaluation command. See
[model training](MODEL_TRAINING.md) for the workflow.

### Reranker decision, 2026-12-24

Matched CUDA FP32 evaluation compared stock BGE with the retired fine-tuned
checkpoint on 104 fixed queries (1,376 candidate pairs). Stock achieved 84.6%
top-1 and MRR 0.899; the fine-tuned model achieved 74.0% and 0.816. On the
40 exploratory code queries the top-1 results were 32/40 versus 19/40; on the
64 public MTEB Czech/English query lists they were 56/64 versus 58/64.
Pair throughput was 172.4 versus 170.9 pairs/s, with the same 2.44 GiB of
framework-reserved GPU memory. The code fixture is exploratory, not a
verified independent training split; public source qrels are separate.

AdamPC now serves stock BGE v2 M3 through its existing Hub install: the
restart completed, the live reranking endpoint selected the correct source
candidate and reported Torch/CUDA, and the retired exact local cache was
removed only after that proof. Embedding and Laya were unchanged. The notebook
requires separate runtime and NPU verification before removing its old cache.

Next: compare GTE multilingual (306M), mMiniLM multilingual (118M, including
vendor OpenVINO INT8) and Jina multilingual (278M, official ONNX) with stock
using the frozen source-anchored validation and hold-out candidate lists and
public qrels. Record separate Czech/code and hard semantic relevance results,
latency, RAM and actual backend; do not promote by parameter count or vendor
scores. Keep the independently judged training pipeline available, but never
train on automatic scores captured from the model being evaluated.

Earlier reported model scores, the old hash table and publication notes remain
in the [historical distribution snapshot](history/2026-12-01-model-distribution.md).
They describe earlier evaluations and do not choose today's default profile or
validate a new installation. Check the distributed model's own license and model
card when redistributing an artifact.

### Basalt explicit native prompt chunk (AdamPC)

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
