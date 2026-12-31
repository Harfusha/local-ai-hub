# Nomic held-out candidate evaluation

`POST /api/models/manage` accepts `evaluate_nomic_holdout_candidate` as a
local, operator-only measurement action. It uses the registered embedding
owner through the internal candidate hook. The active owner must satisfy the
exact Nomic Q5 candidate contract; a BGE or other owner is rejected without
fallback.

The request uses the existing desktop, loopback, durable request ID, and
cancel-on-disconnect headers. Its JSON body has exactly these fields:

```json
{
  "action": "evaluate_nomic_holdout_candidate",
  "model": "nomic-ai/nomic-embed-text-v2-moe",
  "confirm": true,
  "device": "cuda:0",
  "dataset_path": "C:\\AI\\benchmarks\\nomic-heldout.json",
  "dataset_sha256": "<64 lowercase hex characters>",
  "approved_manifest_sha256": "edd94067afd63cc66a514c60c33b8d815b4f41f70e7eb96f7482d892bc966d96",
  "runtime_manifest_b64": "<canonical base64 of the exact approved 5149-byte roster>",
  "heldout_attestation": {
    "schema": "nomic_operator_heldout_attestation.v1",
    "operator_id": "<reviewing operator>",
    "dataset_sha256": "<same dataset SHA-256>",
    "held_out_confirmed": true,
    "label_provenance": "<source and review description>",
    "attested_at": "<UTC ISO-8601 timestamp>",
    "valid_until": "<same UTC expiry as the request>"
  },
  "run_id": "<32 lowercase hex characters>",
  "valid_until": "<UTC ISO-8601 timestamp, at most 15 minutes ahead>"
}
```

The path must resolve to a regular file beneath `C:\AI\benchmarks\`, without
a path alias or symlink. The handler reads it once, checks the supplied SHA-256,
and passes those exact bytes to the evaluator. Dataset contents do not enter
the HTTP request journal.

The dataset schema is `embedding_retrieval_dataset.v1`. It must set
`held_out: true`, a non-empty `operator_id`, `dataset_role: "holdout"`, and
`label_scope: "document"`. It accepts at most 80 documents and 80 queries.
Each query must classify every document as relevant or judged negative. Every
language represented by either role needs at least 20 distinct inputs in both
roles. Exact duplicate inputs within a language are rejected.

The current candidate adapter accepts only `cuda:0`; CPU is rejected before
owner admission. The NTB CPU manifest is not an accepted CUDA roster and does
not establish a Hub route. The runtime manifest must be the exact pinned CUDA
roster, supplied canonically and checked against its SHA-256. Admission requires the local desktop operator, a matching durable request ID,
an exclusive resource-release token, idle scheduler and inference status, no
active background CPU lease, and no active delegate. The operation has a 600
second budget and at most 160 owner calls. Cancellation and unresolved owner
results remain explicit.

Successful output contains input digests, per-request latency, owner and
runtime fingerprints, one retained-owner peak, cold-load time, and terminal
cleanup digests, plus rankings and retrieval metrics. It contains no vectors
or source text. The service submits the entire request set through one
registered-owner workload and validates its observation and terminal receipt.
It remains candidate-only: the operator
declarations are not independent provenance proof, and the action does not
issue qualification, change model configuration, publish an embedding space,
activate a route, or modify an index. Independent held-out review, paired
quality evidence, cold-start measurements, retained-Job peak memory, and
per-device runtime qualification remain required. This action is not evidence
that the currently installed Hub has registered or can run the exact Nomic
candidate owner.

## Evidence readiness

No eligible independently reviewed Nomic holdout dataset is present. The
existing semantic calibration fixture is calibration data, the relevance
corpus is not a complete per-query document judgment set, and the frozen MTEB
benchmark has no reviewer attestation or train/calibration disjointness proof.
The requested `C:\AI\benchmarks\nomic-heldout.json` is absent. Do not relabel
any of those inputs as held out.

The transferred NTB package
`NTB-HP08-native-profile-20261231-r2.zip` has a verified archive SHA-256 of
`5bff63a3ecf1f2da51fa9d76e5ddac2e4930356b56ee1a34301b0fad17a5ca40`; its 16
payload manifest entries also verify. Its Nomic CPU manifest and launcher
smoke establish an isolated 768D request only. The long12 report establishes
paired rank identity for its tested arms, but is not independent judged
relevance. Its embedded CPU runtime roster does not match the current CUDA
owner pin `edd94067afd63cc66a514c60c33b8d815b4f41f70e7eb96f7482d892bc966d96`.
The verified `nomic-runtime-manifest.json` entry has SHA-256
`c4cde442cdfc34527d104007a7c495774a9ab8ea810a895483eb02b1f1b4b35c`, records
host `NTB-HP08`, and embeds CPU runtime roster SHA
`15c4a82d3a06d061d77de3d47bceaf0c038cfc7c090cfb83635122431be18cc6`. It has
no precomputed host fingerprint. Record a measured host fingerprint for audit,
but determine profile applicability from CPU architecture, ISA/features, RAM,
and exact runtime evidence rather than a hostname or serial match. No launcher
or model was run from that package.

The missing request input is a separately reviewed, source-anchored dataset
with at least 20 queries and 20 documents for each of `cs` and `en`, complete
per-query judgments over the same document pool, stable source references,
and explicit disjointness from training, calibration, and prior qualification
sets. The operator must supply the dataset SHA-256 and a time-bounded
`nomic_operator_heldout_attestation.v1` assertion; this assertion remains
unverified provenance and cannot qualify a route by itself.

The retained-owner workload accepts 80-160 distinct role/language requests
and records one request latency per item inside a single owner job. Its
terminal contract requires owner cleanup receipts and a pre-close retained-job
observation. The source path is wired through the HTTP adapter, but it has not
been exercised against a real held-out dataset or the installed Hub. NTB CPU
needs a separate observer and receipt contract for its CPU owner; do not pass
its manifest through the CUDA pin or route it through repeated one-request
probes.

## CPU observer contract status

The source defines a portable capability fingerprint under
`nomic_cpu_profile_capabilities.v1`, computed from measured `arch`, sorted
`isa_features`, `logical_cores`, `physical_ram_bytes`, the exact CPU runtime
manifest SHA-256, and the Nomic Q5 model SHA-256. Host fingerprint remains an
audit identity and is excluded from capability matching. The proposed terminal
receipt schema is `nomic_cpu_heldout_terminal.v1`; it carries the measured
capability snapshot and digest, runtime and owner identity, timing, 80-160
ordered request rows, pre-close retained process and Job peaks, and positive
cleanup receipt. It never contains request text or vectors.

This receipt builder is not yet wired to `run_nomic_heldout_candidate`, which
still rejects CPU before owner admission. `nomic_cpu_heldout_runner.v1` names
the proposed runner contract; it is not evidence that a CPU runner exists or
has run. Current hardware detection does not provide ISA features, so CPU
candidate admission must remain closed until the NTB owner supplies a measured
capability snapshot and the CPU runner is integrated and tested. No actual
NTB receipt, held-out dataset evaluation, or shadow index coverage is claimed.
