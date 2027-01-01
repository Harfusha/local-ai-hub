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
remain explicitly marked. For `file-card:<analyzer-version>` contracts, use
`run_reviewed_file_card_holdout`. It applies the repository's exact file-card
schema and adds a `file_card_grounding` report. The scorer checks that every
emitted claim has a source quotation, then reports precision and recall against
human-reviewed reference claims. A matching quotation proves source provenance,
not that the source entails the claim. Candidate qualification requires explicit
minimum grounding, reference precision and recall limits for each language.
The report binds these scores to the paired case output hashes and reviewed
holdout. Unsupported contract versions fail closed.

Candidate qualification reports p95 TTFT and prefill time and end-to-end
output tokens per second. End-to-end throughput includes all measured elapsed
time. For reviewed local evidence, supply positive `max_p95_ttft_ms`,
`max_p95_prefill_ms` and `min_e2e_tokens_per_second` limits. Both arms need
complete timing measurements for the timing gates to pass. Gates apply overall
and per language and phase. Unknown timing remains unknown.

Measurements alone cannot qualify or activate a model. Review the real holdout,
runtime provenance, resource measurements and training receipt before any
separate qualification or activation.
