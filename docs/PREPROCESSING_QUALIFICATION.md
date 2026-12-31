# Paired preprocessing measurement

`run_preprocessing_holdout` in `tools.model_training.qualify_preprocessing`
checks train/dev/test identities and source hashes before measuring the test
split. Each JSONL row includes `id`, `group_id`, `source`, `source_sha256`,
`language`, `phase` (cold or warm), `messages`, `expected` and `evidence`.
Evidence entries contain a dotted expected-output field and exact source
`start`, `end` and `quote`. Reviewers must verify that each span actually
supports the field. Matching a span alone cannot establish semantic truth.

The caller supplies the output JSON schema, exact baseline and candidate
identities and a runtime-owner admission callback. Each identity contains
SHA-256 values for the artifact, runtime, hardware and generation settings.
The owner receives only the ID, language, phase and messages. Its response must
echo the identity and the SHA-256 of the UTF-8 canonical JSON prompt
(`sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False`).
It also supplies text, completion status, elapsed/TTFT/prefill milliseconds,
output token count and peak RAM/VRAM bytes. Unavailable TTFT or prefill timings
may be null and remain unknown in the report. The owner is responsible for
actually measuring the requested cold or warm phase and enforcing resource
admission. The evaluator does not launch a server.

Reports retain hashes, per-case scores and aggregate metrics without raw
prompts or outputs. Split checks reject shared IDs, groups and exact source
hashes. Prepare grouped near-duplicate-safe splits upstream. Synthetic reports
remain explicitly marked. Measurements alone cannot qualify or activate a
model. Review the real holdout, runtime provenance, resource measurements and
training receipt before any separate qualification or activation.
