# Execution budgets, resource admission and optional quality evaluation

[Documentation index](README.md) · [Model capabilities](MODEL_CAPABILITIES.md) · [Configuration](CONFIGURATION.md)

Configured actions do not require a model-quality qualification receipt for
ordinary execution. The request checks the selected configured provider and
model, request shape and budget, current context/resource fit, and the result
contract. Quality evaluations and host comparisons are useful for explicit
model evaluation or promotion; they are not a prerequisite for normal dispatch.
An enabled feature or model name still does not prove that the provider is
reachable, that weights are installed, or that a request fits current resources.

Routine local writes are permitted by default. Explicit capability denials,
expired grants and protected actions still apply. Read-only inspection remains
available after a task budget is exhausted or its budget store is unavailable.
Tracked mutations and process execution still require the applicable budget
and policy. Exhausting external calls alone leaves local edits and local
processes available while token and compute budgets remain. External dispatch
continues to require its own reservation.
Light status can report a loaded capability snapshot; full status refreshes
evaluation evidence. The response identifies the evidence source.

## Optional model-evaluation evidence

`model_capability_matrix.py` stores and summarizes explicit evaluation evidence
in `model-capability-evidence.json`. The evidence can bind model bytes, provider,
quantization, tokenizer, template, prompt contract, recipe, stop contract,
execution settings, task kind, purpose, language, domain and modality. Host
observations can record the physical host, runtime, device and measured resource
envelope. These records describe evaluation coverage; missing or stale records
do not disable an otherwise configured ordinary request.

Evaluation evidence can compare these identities and envelopes across runs.
Runtime admission independently checks current request limits and actual
provider/model/resource state. Input fields, image/audio size, context, output
tokens and auxiliary batch sizes remain bounded by the operation contract.

| State | Meaning |
| --- | --- |
| `green` | Evaluation evidence and a compatible measured host observation exist. |
| `amber` | Evaluation evidence exists, but a compatible measured host observation is missing. |
| `red` | An explicit evaluation failed or was withdrawn. This does not block ordinary configured dispatch. |
| `grey` | Evaluation evidence is missing or incomplete. This does not mean the runtime route is unavailable. |

Evaluation generation IDs identify the evidence snapshot used for reporting.
They do not authorize or disable ordinary requests. Runtime checks actual
configuration and resources when work is dispatched; status may show evaluation
coverage separately from provider readiness.

The finite input/context/output limits are ceilings, not permission to truncate
the requested evidence. Preflight token estimates include the complete packed
messages, schemas and tool definitions; they are not an exact serving-tokenizer
count. Reported backend usage settles the reservation after execution. Actual
context allocation must fit the measured context envelope and leave room for
output and the policy reserve.

## Whole-request execution budgets

`request_budget.py` owns one ledger for nested service work. HTTP, MCP and SDK
entrypoints pass the same `execution_budget` object of caller limits to that
owner. Nested model stages, preprocessing, auxiliary inference and backend retry
attempts consume the applicable shared allowance. A durable async job persists
its reservation before backend handoff; restart or retry does not refill it.
Unknown or interrupted usage keeps a conservative charge.

Automatic interactive defaults use the **effective** hardware profile:

| Profile | Seconds | Model calls | Total output tokens |
| --- | ---: | ---: | ---: |
| `cpu` | 15 | 1 | 256 |
| `integrated` | 15 | 1 | 384 |
| `low` | 20 | 1 | 512 |
| `balanced` | 30 | 2 | 1,024 |
| `medium` | 45 | 2 | 1,536 |
| `high` | 60 | 3 | 2,048 |
| `max` | 60 | 3 | 3,072 |

Input limits use the operator's configured ceilings. The selected model's
actual context and resource constraints determine whether the packed input fits.

These provisional defaults do not prove that any model fits a host. An explicit
longer request may use a larger allowance within `[execution_budget.limits]` and
the server timeout. Boolean, negative, non-finite and unknown limit values are
rejected. Choosing async delivery does not enlarge the default allowance.

An explicit `max_tokens` and the defaults for delegate, reason, review,
second opinion and vision raise the automatic output ceiling up to the operator
limit. Synchronous text workflows allow configured model fallbacks within
server limits. Durable jobs retain their persisted attempt budget. Additional
attempts remain bounded by the request's call budget.
These workflows and vision use the server deadline for cold loading and inference,
subject to shorter stage timeouts and any explicit execution budget.
`review_diff` uses its bounded segment and recovery workflow
to size the default call, input, output and deadline ceilings. Explicit
`execution_budget` limits and server limits still take precedence. Actual
model context and resource admission remain enforced at dispatch.

Rooted advisory profiles use the configured local tool-loop step limit and
profile output size to budget their model calls. The tool loop caps steps at
three. Explicit execution limits and server ceilings still take precedence.
The manual model benchmark budgets one short call per distinct configured
model. A hardware benchmark uses its requested output length and one call.

For example, a caller may bound one request explicitly:

```json
{
  "execution_budget": {
    "timeout_seconds": 25,
    "max_model_calls": 1,
    "max_input_tokens_per_call": 2048,
    "max_input_tokens": 2048,
    "max_output_tokens": 256,
    "max_retries": 0,
    "max_model_switches": 0,
    "max_auxiliary_calls": 0,
    "max_auxiliary_input_tokens": 0
  }
}
```

Response serialization limits such as `max_response_tokens` are separate; they
never authorize more inference. Client-side repository pipelines comprise
independent HTTP step requests. They reject a purported aggregate execution
budget instead of copying one full allowance into every step. The search-plus-
summary client composition has the same restriction. Use a single server-owned
solve, batch or durable job when one aggregate model allowance is required.

## Planning and partial results

Exact evidence that satisfies the requested output takes the zero-inference
path in every profile and mode, including `quality`. A high evidence count or
confidence score alone does not establish semantic completion. Bounded assist
has a fixed supplied-text contract; repository reasoning uses its configured
route. A stronger profile does not add mandatory scouting, a critic or
same-model refinement.

The planner selects a configured route that fits the remaining request and
resource envelope. Unsupported input, exhausted allowance and uncertain
backend outcomes stop further inference. Repository solve returns its usable
exact evidence and the unresolved requirement. Generated suggestions remain
advisory; they cannot replace tests or mutation permission. Extraction checks
that a returned value is represented by its exact quoted source span.

Automatic preprocessing uses its configured local route and keeps deterministic
cards when enrichment cannot run. It does not escalate to a foreground reasoning
model after a prep failure. CPU overlap checks working-set/thread capacity;
unknown cleanup retains ownership until termination is established. A
configured NPU with only lexical scoring is reported as a heuristic fallback.

## GPU and adaptive MoE admission

GPU capacity stays `unknown` when current device telemetry is missing or stale;
the scheduler does not turn that state into measured free VRAM. A foreground
cold load may nevertheless use an explicitly configured managed CUDA MoE
`moe_cache_fit` route on the pinned b13584 runtime when no external GPU lease
store is active and fresh host RAM headroom is observed (on Windows, fresh
available commit is required too). Admission is marked `adaptive` with
`vram_capacity_state="unknown"`; the runner must still choose placement from
its own live device and host headroom, and startup can fail if its preset cannot
apply the requested fit. This does not claim that a model loaded or fits.
Background work, external GPU lease accounting, and routes without explicit
runner fit keep requiring their normal resource evidence. Current resident
placement is credited only from measured runtime inventory with sufficient
effective context.

## CPU resource admission

A CPU route checks the selected provider and model identity, final execution
settings, and current RAM/thread/context fit. The scheduler reserves CPU
capacity from host measurements and keeps the model's RAM reservation while it
remains resident. A CPU profile or small model name does not authorize a
GPU-to-CPU fallback; ordinary execution does not need a model qualification
receipt.

Ollama preparation sends an empty prompt with `num_predict=0`, explicit
`num_gpu=0`, and the admitted request's context and thread settings. It verifies
the resulting CPU placement and exact context before dispatch. Existing GPU or
mixed placement is rejected without relocation. The tiered runtime carries the
same CPU intent through preparation and dispatch without unloading peer GPU
models; changed provider, model or execution settings require fresh preparation.

Native llama.cpp CPU execution verifies the actual local server process, GGUF
bytes, tokenizer, template, runtime and sampler settings. A cold load requires
the owned managed router's CPU-only preset and no conflicting loaded alias.
The provider's actual allocated context must fit the measured memory envelope,
even when a request uses a smaller logical context. Verification and loading
share the request deadline and cancellation. Unknown preparation or drain keeps
the reservation until confirmed backend termination or absence.

Ordinary guaranteed-CPU generation does not require a model qualification
receipt. Before queueing, it estimates weights from the selected local GGUF
file size and an fp16 upper bound for K/V cache from that file's architecture
metadata, then checks current host RAM and repeats the check before dispatch.
This estimate is a resource check; it does not certify output quality. An
already resident model is not counted twice.

## Bounded transcription

The installed transcription path uses
[`whisper_execution.py`](../src/local_ai_hub/whisper_execution.py) and its owned
[`whisper_worker.py`](../src/local_ai_hub/whisper_worker.py) process. Its recipe is
`whisper-bounded-v2`, task kind `transcription`, purpose `transcribe`, modality
`audio`, provider `whisper`, and model variant `whisper:<official-model-name>`.
Evaluation receipts and latency benchmarks are informational, not execution
requirements. Runtime verifies the official local checkpoint and tokenizer,
reserves CPU memory from checkpoint size, and applies the ordinary request
deadline, cancellation, and model-call/token budget. Fixture tests establish
boundary behavior, not transcription quality on a real language corpus.

The request supplies an audio path and an installed official model name, for
example `{"audio":"/ABS/speech.wav","model":"base","language":"en","max_tokens":224}`.
`max_tokens` is a positive integer through 444 and is a per-chunk ceiling; the
remaining aggregate output allowance can reduce it. Missing language or `auto`
uses Whisper's built-in language detection; a language code can be supplied when
known. The installed path requires verified local weights and never downloads
missing weights, regardless of the portable CLI adapter's download switch.

Audio is read as bounded 16 kHz mono PCM WAV, or converted by an owned ffmpeg
process when available. Actual decoded duration must fit the 300-second
implementation ceiling. The service checks the complete number of chunks and
aggregate token allowance against the remaining request budget before starting
inference; each chunk then shares the same deadline.
Each chunk is at most 30 seconds and receives part of the remaining output-token
allowance. The worker uses explicit `DecodingOptions.sample_len`, temperature zero,
no beam search, no best-of sampling and no previous-chunk prompt. It performs one
encoder/decoder pass per chunk without a model or temperature fallback sweep.

Weight hashing, audio conversion, model setup and decoding share the original
deadline and cancellation. The worker checks the actual decoder context and
revalidates the decode settings and local model identity after loading,
immediately before inference. Reaching
the sampled-token ceiling yields `transcription_output_limit` with an incomplete
transcript. CPU capacity is released after confirmed process completion or drain;
unknown termination retains ownership. No quality or performance claim follows
from merely enabling transcription or installing Whisper.

## Physical work and independent subscribers

The existing single-flight cache owns shared pure inference. Identical admitted
requests can subscribe to one physical computation. Its cancellation event and
deadline belong to that computation. Each subscriber has its own wait deadline,
cancellation and logical allowance. One subscriber leaving cannot cancel work
still needed by another; the final subscriber leaving requests cancellation.

The key remains occupied until backend completion and registered drain
acknowledgements. An unresolved cached result is quarantined with its recovery
metadata; it is not treated as a miss that starts duplicate work. Completed exact
cache reuse consumes no new inference allowance. Physical and logical counters
are separate, and shared results do not create multiple performance samples.

Whole mutable tool sessions and independent assessments are not coalesced.
`second_opinion` and critic assessments bypass previous generation reuse. An
additional pass by the same model is refinement, never independent verification.

`RuntimeTuner` stores exact identity/bucket observations with cold/warm, input,
output, context and concurrency scope. At least twenty complete observations are
needed for a measured runtime percentile. Timeout observations are censored;
missing telemetry remains unknown. Scoped backend outages share recovery across
affected models; a resource failure blocks its model/device/settings/shape, while
unrelated work remains eligible. Recovery uses bounded exclusive probes.

## Generated instructions and provider activation

`generated_assets.py` renders and validates all managed files before publication,
publishes the generation marker last and restores the previous managed bytes if
replacement fails. Modified managed files are conflicts; unrelated user settings
are preserved. `generated/capability-generation.json` records file hashes and the
capability generation. Provider payloads have their own content markers.

Publication means `published_pending_provider_reload`. Setup/handshake checks
read actual provider cache bytes. The same package version can need refresh when
generated content changes. A successful refresh command or version-only running
process is not proof of activation. Existing supported provider CLI refresh
operations are followed by hash verification; foreign/newer installations are
preserved and an unverified generation is reported explicitly.

Portable repository snapshots remain reproducible from shipped defaults. Actual
installed instructions project the installation's manifest. Regenerate portable
snapshots with `python tools/sync_provider_docs.py --write`; do not copy one
machine's installed output into the source tree.

## Explicit qualification and evidence limits

The local qualification adapter uses the existing benchmark/scheduler/runtime
owners and the same bounded-assist prompt and payload policy as live calls.
Its currently supported live suite kinds are `classify`, `extract` and
`summarize`. Supply independent labelled held-out cases, an already installed
model and explicit run limits:

```bash
python -m tools.qualify_task_model --run --cases /ABS/suite.json \
  --model EXACT_INSTALLED_TAG --state-dir /ABS/HUB/STATE \
  --timeout-seconds 300 --max-calls 40 --output /ABS/new-run.json
python -m tools.qualify_task_model --report /ABS/new-run.json \
  --state-dir /ABS/HUB/STATE --reviewed --activate
```

The first command does not download weights or activate its own result. The
second requires operator review. Passing task metrics without compatible live
host evidence remains unavailable. Raw case output and provenance are retained
in the existing artifact store. Cold calls are the default; `--warm` measures a
separate residency condition. Backend RSS measurements require verified listener
process ownership; unavailable memory telemetry cannot be replaced with process-
wide or guessed numbers.

Each case records `transport_dispatches` separately from its logical outcome:
`{"status":"observed","count":N}` comes from the runtime's HTTP dispatch
callback and includes retries/redirects. A runtime without that callback records
`{"status":"unknown","count":null}`; missing instrumentation is not zero.
These are internal qualification measurements, not user adoption or service
telemetry aggregates.

A suite can specify `scope.latency_budget_ms` as a finite, positive per-request
target. A measured host observation qualifies only when its p95 fits that target.
`--timeout-seconds` bounds the complete benchmark run.

### Offline embedding evaluation

Use `python -m tools.qualify_embedding_retrieval` with an operator-attested
held-out corpus and an existing snapshot on a local Windows fixed drive. The
snapshot path and its contents must be free of symlinks and other reparse
points. The candidate report binds the corpus, evaluator, embedding source,
snapshot digest, runtime and the observed host. A reviewer supplies per-language
quality thresholds and latency and memory limits. This report is for explicit
model comparison or promotion; it does not activate or disable ordinary
retrieval. At runtime, retrieval checks the configured route, loaded
provider/model identity, vector dimension and current resource availability.

### Native CPU qualification

`--provider auto` preserves the configured backend. The shipped native
configuration does not silently enable Ollama for evaluation. An explicit
`--provider ollama` or `--ollama-url http://127.0.0.1:11434` selects Ollama in the
evaluation process's private configuration only; it does not change installed
settings. Provider fallback and model-switch retries are disabled for the run.

For native llama.cpp, the selected model must already be loaded on a running
local server. The adapter verifies the listener's process ownership, the actual
GGUF and executable bytes, tokenizer metadata, template, runtime build,
default sampler parameters, and explicit CPU/thread controls. Metadata alone,
a model alias, a configured CPU profile, or missing VRAM measurements cannot
establish CPU placement. The server must expose the documented
[`/models` and `/props` metadata](https://github.com/ggml-org/llama.cpp/blob/master/tools/server/README.md);
an unloaded model is rejected before querying model-specific properties.
Unknown metadata, process ownership or native CUDA/SYCL placement remains
unverified. The existing Ollama path retains its own placement measurements.

```bash
python -m tools.qualify_task_model --run --provider llama_cpp \
  --cases /ABS/suite.json --model CONFIGURED_LOGICAL_MODEL \
  --state-dir /ABS/HUB/STATE --timeout-seconds 300 --max-calls 40 \
  --output /ABS/new-native-run.json
```

Cold native calibration requires the existing owned managed router and its
on-disk CPU-only preset. Within execution ownership, each case confirms unload,
loads that same verified model, observes the actual child process again, and
makes one generation attempt. It never starts a missing router, downloads
weights, changes a preset, or sweeps other devices. A conflicting loaded alias
blocks the cold plan. An already loaded external server can be measured with
`--warm`; `--llama-cpp-url` selects its explicit loopback endpoint. A warm-only
run does not establish cold-start cost or make an unmeasured cold route green.

Managed CPU presets default to one decoding thread, one batch thread and one
slot only when the operator has not set these values. Existing explicit
settings are retained. `--cpu-threads N` must match the observed native process;
it cannot change a running server. The receipt includes fingerprint-matching
material execution parameters so dispatch can reproduce the CPU request. The
native default sampler/process fingerprint is material even when individual
request samplers are supplied. Identity is rechecked before and after inference.

The logical context limit and the server's total allocated context are recorded
separately: a smaller request cannot claim the memory cost of a smaller native
KV allocation. Host evidence binds the actual allocation and measured process
tree RSS. This adapter currently qualifies bounded text assist through the
normal chat template. It does not certify native GPU execution or raw/FIM
completion; native raw requests are rejected instead of silently templated.
Unit fixtures verify these checks and do not constitute live hardware evidence.

The profile report includes all seven profiles and distinguishes selected
configuration from observed physical hardware. Simulated contracts, an assigned
`max` profile on a CPU, absent hosts and a narrow assist suite do not count as
full release qualification. Real CPU usefulness, GPU quality/performance and
calling-agent outcome comparisons require the corresponding live task corpus
and target hardware. Automated tests of these contracts do not supply those
measurements or prove a speedup.

## Offline calling-agent outcome comparisons (A60)

[`caller_outcome_evaluation.py`](../src/local_ai_hub/caller_outcome_evaluation.py)
compares supplied final outcomes from an agent-only arm and one or more
Hub-assisted arms. It performs no inference, starts no Hub, contacts no provider,
does not read evidence-reference URLs or paths, and cannot activate a model.
The older task telemetry evaluation, shadow annotations and T15 command timings
remain their own evidence scopes; none supplies the missing final-agent records.

Run the report on explicitly collected records:

```bash
python -m tools.evaluate_caller_outcomes --records /ABS/caller-runs.json \
  --manifest /ABS/resolved-capabilities.json --output /ABS/new-comparison.json
```

Omit `--manifest` when there is no matching saved capability snapshot. Omit
`--output` to print the report. A file output must be new; existing evidence is
not overwritten. Record input is limited to 16 MiB, 4,096 records, 512 paired
observations and eight Hub variants per observation. Manifest input is limited
to 4 MiB. Duplicate JSON keys, non-finite numbers and unknown record fields fail
validation.

For local integrity checks, pass `--evidence-root /ABS/receipts`. Each
`raw_evidence.ref` must then be a relative, non-linked path under that root.
Each file contains a JSON object with `schema` set to
`local-ai-hub.caller-run-receipt.v1` and `record` containing the corresponding
record fields except `raw_evidence`. The evaluator checks the file SHA-256 and
exact field values, with a 1 MiB per-file and 64 MiB total limit. This checks
local receipt integrity and consistency. Provider origin and review authenticity
still require independent evidence.

The input document has `schema: "local-ai-hub.caller-outcome-records.v1"` and a
`records` array. Each record has the following fields. The identifiers and
measurements must come from the actual runs; the evaluator does not generate
baseline results or turn test fixtures into observations.

| Field | Contract |
| --- | --- |
| `run_id`, `pair_id`, `case_id` | Bounded opaque identifiers. A pair is one trial of one case. Every run and raw evidence reference is distinct; repeats retain the original case ID. |
| `arm`, `variant` | `agent_only` with variant `agent_only`, or `hub_assisted` with a named variant. Each pair contains one baseline and every compared Hub variant. |
| `preference` | The requested `adaptive`, `fast`, `quality` or `exact` mode. Results are separated by preference. |
| `measurement_kind` | `live`. Simulated or estimated runs are rejected. This is a source declaration, not independent authentication by the report. |
| `scope` | Exact comparison identities described below; all must match within a pair. |
| `raw_evidence` | `ref` and lower-case `sha256` identifying the run record. References are retained for review. The optional evidence-root mode checks local normalized receipts. |
| `review` | `method` is `independent_review`, `deterministic_oracle` or `unreviewed`. Known correctness/coverage requires `reviewer_ref` and `evidence_ref` for the independent review or explicit oracle. |
| `outcome` | Nullable `final_correctness` (boolean), `coverage` (0–1), `interventions`, `wall_time_ms`, `downstream_corrections` and `failures`. Counts are nonnegative integers; time is finite and nonnegative. |
| `cloud_usage` | Provider-reported measurements or an explicit unavailable source, as described below. |
| `local_usage` | Actual local measurements or an explicit unavailable source, as described below. |
| `hub` | Optional exact execution references to a saved manifest, as described below. Never a caller-supplied `qualified` boolean. |

`scope` requires lower-case SHA-256 values for `goal_sha256`, `input_sha256`,
`permissions_sha256`, `cache_state_sha256`, `host_fingerprint`,
`caller_fingerprint`, `rubric_sha256`, `harness_sha256` and
`resource_scope_sha256`, plus an opaque `host_id` and `cache_state` of `cold` or
`warm`. The caller fingerprint binds its model, instructions and settings;
the input fingerprint binds the actual repository/evidence snapshot. The cache
fingerprint describes the controlled starting state, not the cache after the
run. The resource scope identifies the measurement protocol and owned process
scope. Different goals, permissions, starting caches, hosts, callers or rubrics
cannot silently become a pair. A case cannot be renamed to inflate the count of
different cases. Each alternative in a comparison stratum must cover the same
paired observations.

`cloud_usage.source` is `provider_reported` or `unavailable`. Known values require
`provider`, `model` and `measurement_ref`. Optional nullable metrics are
`input_tokens`, `output_tokens`, `cached_input_tokens`,
`cache_write_input_tokens` and `cost_usd`. Normalize total `input_tokens` to
include cached input; each cache field cannot exceed that total. Preserve the
original provider response in the measurement evidence. Report actual charged
USD only when supplied by that evidence; the tool does not apply estimated token
prices. Missing billed tokens, cache information and charges remain unknown.

`local_usage.source` is `measured` or `unavailable`; known values require a
`measurement_ref`. Optional nullable metrics are `model_calls` (all local
generative and auxiliary inference), `input_tokens`, `output_tokens`,
`cpu_time_ms`, `gpu_time_ms`, `peak_ram_bytes`, `peak_vram_bytes` and
`energy_joules`. Local work is measured for both arms, including deterministic
work in the agent-only arm. The report keeps these units separate; it does not
convert RAM, device time or energy into invented monetary savings.

Optional `hub` contains `capability_generation` and an `executions` array with at
most 32 distinct identities. Every entry contains `qualification_id`,
`model_digest`, `provider`, `device`, `runtime_version` and positive `call_count`.
The sum must equal the measured local model-call count. With a supplied resolved
schema2 manifest, the report matches the generation, host and every execution
against its green routes. Complete matches enable descriptive alternative-to-
alternative comparisons under the same preference. This verifies references
against that supplied snapshot only; it does not authenticate the snapshot,
recheck the current backend or certify new qualifications. Missing or mismatched
references are visible and cannot enter that qualified-alternative comparison.

The report retains per-pair outcome/measurement evidence and reports matched
sample counts and missing counts for every metric. Mean deltas give each unique
case equal weight, so repeated trials do not multiply that case's influence.
Measured totals cover only the paired observations with both values present.
Peak memory is summarized with maxima, never added. Wall-time p95 requires at
least twenty paired observations; repeated trials are still reported as one
case. Different hosts, permissions, cache protocols and evaluator/caller
fingerprints form separate strata.

Correctness, coverage, downstream corrections and failures determine the
descriptive quality status. Any observed regression remains visible even when
latency or token use improves. Missing quality fields remain incomplete.
Small samples and descriptive non-regression do not establish statistical
superiority. Every report states `inference_performed: false`,
`qualification_created: false`, `automatic_promotion: false` and
`timing_is_quality_evidence: false`; it makes no automatic winner or activation
decision. Review the referenced raw records before making an outcome claim.

Direct HTTP embedding and reranking requests may supply an optional execution_budget. Cold loading observes the same request deadline as inference. A timed-out worker whose cleanup is unconfirmed is reported as an unknown outcome and must not be blindly retried. HTTP reports dependency deadline failures as 504.

Direct embedding and reranking requests also honor the existing X-LocalAI-Cancel-On-Disconnect opt-in. The server signals cancellation to the worker; an unconfirmed cleanup remains an unknown outcome.

## Work-order validation

Ordinary execute orders do not run commands discovered by a model or repository scan. Supply `approved_commands` to run a specific permitted check. Bounded orders also run only their approved commands. Explicit verified-execution contracts can request test or benchmark evidence; they still require approved_commands to execute checks. An ordinary task with criteria may finish its work order with verification marked unverified; its task is not automatically accepted. Formal test, benchmark and source-review obligations use their own evidence checks without a separate whole-task model verdict.
