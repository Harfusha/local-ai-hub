# Offline Nomic Q5 conversion

The conversion adapter accepts a completed local Nomic training run and pinned
operator-provided conversion tools. It creates a new candidate under
`C:/AI/models`. It never downloads, publishes, qualifies or activates a model.
The installed converter and quantizer must actually support the checkpoint
architecture. This has not been established by the synthetic tests.

Run from the checkout only after obtaining a CPU conversion slot.

```powershell
python -m tools.model_training.export_nomic_q5 --fingerprint-converter <absolute-convert_hf_to_gguf.py>
python -m tools.model_training.export_nomic_q5 --checkpoint <final_model> --receipt <training_receipt.json> --receipt-sha256 <sha256> --converter <convert_hf_to_gguf.py> --converter-sha256 <sha256> --converter-source-sha256 <source-sha256> --quantizer <llama-quantize> --quantizer-sha256 <sha256> --output <new-directory> --execute
```

Use absolute local paths and lowercase SHA-256 values for the converter and
quantizer. The first command fingerprints the converter source tree. Omit
`--execute` to validate inputs and inspect the plan without conversion. Obtain
a CPU resource slot before executing. The output must be a new directory.

This fingerprints the entry script and the `conversion` and `gguf-py/gguf`
trees, excluding bytecode caches. Pin the Python environment and installed
dependencies separately. The fingerprint alone does not establish support
for the actual checkpoint. Older exports without this provenance are rejected
by the verifier. The adapter checks the checkpoint against the pinned
`training_receipt.json`, checks tool hashes, and checks GGUF architecture,
768-dimensional metadata, tensor offsets and Q5_K tensor presence. The output
receipt records tool hashes without local paths.

The adapter disables CUDA visibility and requests offline operation. The
`--execute` flag records operator intent and does not acquire a shared scheduler
lease. Temporary conversion files are removed on exit. The resulting Q5
candidate still needs runtime compatibility, 256D retrieval-quality, latency
and memory qualification against the baseline before any activation.

## Paired measurement

`tools.model_training.qualify_nomic_export.measure_nomic_export` verifies the
export and a pinned baseline GGUF, then scores both on the same operator-attested
document holdout. Supply two `OwnedEncoder` callbacks from an independently
admitted local runtime owner. Each callback receives the model path, prefixed
texts and `query` keyword, and returns its identity and vectors. The owner
must verify the actual loaded artifact, runtime, hardware fingerprint and
device. Both owners must report the same hardware fingerprint and retain the
resource lease until cleanup. No runtime is started by this module.

The measurement also requires the exact training manifest, dataset and
receipt. It checks all training-run splits for exact and near-text overlap and
compares source, project and query-group identities against a separate
`nomic_holdout_provenance.v1` JSON document. That document binds
`operator_id`, `dataset_sha256`, `documents` (ID to `group_id` and
`source_sha256`) and `queries` (case ID to `group_id` and
`query_group_id`). Its provenance is operator-attested and unauthenticated.
Bounded scans fail closed when their budget is exceeded.

The report includes 256D retrieval metrics, per-language metrics, paired
deltas and batch latency. Encoder identity and admission are supplied by the
owner. This report does not verify physical placement, memory, cold starts or
the truth of the operator's provenance claims and cannot issue a qualification receipt or
activate a model. The current stock-only Hub runtime does not admit arbitrary
trained GGUFs. A separately qualified owned runtime adapter is still needed
for a real measurement.

## Cross-hardware screening

Run `python -m tools.model_training.nomic_cross_hardware --corpus corpus.json --cpu-report cpu.json --cuda-report cuda.json --tolerances limits.json` on local owner-supplied query vectors. The corpus is an ordered list of `case_id` and unprefixed `text` objects. Each report uses `nomic-query-vectors.v1`, the canonical corpus SHA-256, an identity with artifact, runtime and hardware SHA-256, device (`cpu` or `cuda:0`) and dimension 256, an evidence class, and cases containing `case_id` and `vector`. Limits specify `cosine_distance`, `max_absolute` and `l2_distance`.

The comparator checks exact artifact and corpus identity, case coverage and finite nonzero vectors. It reports per-case drift and report fingerprints. Device placement remains owner-reported. This screening does not establish retrieval quality, runtime admission or activation eligibility.

## Quality screening

Save the measurement as strict JSON. Run the review with an operator-written
policy bound to the exact report bytes.

```powershell
python -m tools.model_training.review_nomic_export --report <report.json> --policy <policy.json>
```

The `nomic_export_quality_policy.v2` policy contains `report_sha256`,
`bindings` (dataset, export manifest, checkpoint tree, baseline, candidate,
hardware and runtime SHA-256 values plus device), `languages` (per-language minimum query
count, metric minimums and maximum regressions), and `max_batch_p95_ms` for
queries and documents. Exact field names are enforced by the reviewer.
The operator must set limits from the intended acceptance criteria. No default
thresholds or production approval are supplied. A passing result only makes
the report eligible for native review. New measurements and runtime bindings
use v2. Retain historical v1 receipts separately. They cannot establish the
hardware-bound v2 result.

## Runtime resource review

`python -m tools.model_training.review_nomic_runtime` accepts
`--dataset`, `--quality`, `--quality-policy`, `--runtime` and
`--resource-policy`. The resource policy uses schema
`nomic_runtime_review_policy.v1` and binds the exact SHA-256 bytes of each
input using `dataset_sha256`, `quality_sha256`, `quality_policy_sha256`
and `runtime_sha256`. Supply `candidate_max` and `max_regression` maps
for both query and document roles. Each role requires `load_ms`, `cold_ms`,
`warm_p95_ms`, `peak_rss_bytes` and `peak_vram_bytes`. Limits are
operator-selected. The review checks paired quality, runtime identity and
resource limits. Synthetic and unverified evidence cannot become eligible for
independent review. No result authorizes activation.
