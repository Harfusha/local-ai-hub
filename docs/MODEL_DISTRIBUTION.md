# Trained model distribution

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
| Embedding | `Harfusha/local-ai-hub-bge-small-en-v1-5-code` | SentenceTransformers model, resolved when the embedding backend loads. |
| Reranker | `Harfusha/local-ai-hub-bge-reranker-v2-m3-code` | CrossEncoder model, resolved when the reranker loads. |
| Preprocessing, `low` through `max` | `Harfusha/local-ai-hub-preprocess-qwen25-coder-3b` | `qwen2.5-coder-prep-v4:3b`, GGUF Q4_K_M, provisioned through the trained-model Ollama path. |
| Preprocessing, `cpu` and `integrated` | `Harfusha/local-ai-hub-preprocess-qwen25-coder-1-5b` | `qwen2.5-coder-prep-v3:1.5b`, GGUF Q4_K_M, same provisioning path. |
| Optional smaller preprocessing artifact | `Harfusha/local-ai-hub-preprocess-qwen25-coder-0-5b` | `qwen2.5-coder-prep-v3:0.5b`, GGUF Q4_K_M; not the default profile selection. |

These trained preprocessing tags are separate from foreground code models.
See [model capabilities](MODEL_CAPABILITIES.md) for hardware-profile defaults,
provider gates and quality floors. Ollama is disabled by default; a configured
tag does not enable or start it.

## Downloads, cache and integrity

`models.allow_hf_downloads` defaults to `false`; missing Hugging Face weights
stay cache-only until an operator explicitly enables provisioning. Enabling the
setting permits network access for missing configured artifacts. An existing
cache can satisfy first use without a download.

`models.allow_laya_downloads` controls the pinned Laya checkpoint separately
when set. Managed setup verifies cached or downloaded weights and tests the CPU
route when CPU use is enabled.

Hugging Face checkpoint resolution uses the configured pinned revision and
expected file hashes. Downloaded preprocessing GGUF files are verified against
the registry before registration and cached under the configured model/state
location. A checksum mismatch rejects the artifact. An already registered
Ollama tag can be reused without re-downloading the GGUF when Ollama can read
its model metadata. This check does not attest all the installed model bytes.

The relevant runtime must also be installed: `local-nlp` for the configured
embedding/reranker path and `laya-runtime` for Laya. The trained GGUF registration
path requires a configured, available Ollama provider. Follow
[installation](INSTALLATION.md) and inspect actual runtime status before treating
a model as usable. The runtime and download settings are separate controls.

## Evaluation and provenance

A pinned artifact identifies selected bytes; it does not establish accuracy,
latency, safe device placement or current release acceptance. Compare model
outputs against a fixed held-out dataset and record the exact artifact,
provider, hardware, revision and evaluation command. See
[model training](MODEL_TRAINING.md) for the workflow.

Earlier reported model scores, the old hash table and publication notes remain
in the [historical distribution snapshot](history/2026-12-01-model-distribution.md).
They describe earlier evaluations and do not choose today's default profile or
validate a new installation. Check the distributed model's own license and model
card when redistributing an artifact.
