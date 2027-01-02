# Recipe discovery

## Prepare a benchmark suite from held-out data

CLI input and the discovery API accept `benchmark_data` in place of
`benchmark_suite`. Supply `kind: preprocessing`, `suite_id`, integer
`seed`, `quality_floor`, `cases` and `output_schema`. Cases must satisfy
the grounded preprocessing benchmark validator. For the CPU Nomic route,
supply `kind: nomic_cpu_embedding`, `seed: 0`, `quality_floor` and
`dataset_json` as the exact UTF-8 held-out document dataset text. The
existing retrieval validator checks the bilingual document judgments.

The planner returns the resulting suite identity and methodology without
including the supplied data in the suite. Only profiles supported by the
selected benchmark route are eligible. Optional `max_experiments` bounds
the plan from 1 to 100 and defaults to 10. Keep the original data for the
separately approved execution request. Preparation does not run a model,
install weights or authorize execution. Supplying both inputs is rejected.

Optimization rows depend on their own candidate's baseline experiment. Until a trusted native baseline receipt passes the configured quality floor, the row has `status: baseline_required` and no `scheduler_input`. The proposed parameters remain visible. Rebuild the plan with the verified receipt to make the optimization available for separate approval. Completed or attempted baselines do not consume a new execution slot.

Recipe discovery returns a deterministic qualification plan when supplied hardware and approved candidate records have no adequate qualified route. It does not install weights, run benchmarks, activate a recipe, or treat synthetic hardware as physical evidence.

For unmatched hardware, capability_recipe_matrix describes OS/architecture, explicit CPU ISA, accelerator topology, memory policy and backend routes. source_candidate means a matching Hub source manifest exists; theoretical means upstream may support the route; untested means evidence is incomplete; unsupported means discovery excludes the route. None means native qualification. Missing ISA, topology, runtime or memory stays unknown. Shared RAM is not dedicated VRAM, and multiple devices are not pooled without an exact qualified launch path. Basalt Fast/Main and Magnitude Max remain separate distribution roles. Current stock recipe registry has no fast_code, primary or max binding, so those selectors return no invented recipe candidate. Magnitude Max is a distinct model role eligible only when its exact route, current resource admission and measured quality/performance evidence pass. Effective resource budgets, context and concurrency constrain each request. Without Magnitude, Max is unsupported and existing Fast/Heavy routes remain available; no backend is forced. Basalt and Magnitude are preferred only after exact identity, platform/device/driver, resource and quality evidence match; otherwise choose best qualified Pareto fit among already registered candidates. Other registered recipe roles remain independent and never silently replace these role identities. Unknown hardware gets inventory, memory-estimation and exact-backend benchmark next steps; no automatic promotion occurs.

Vision eligibility depends on the exact model and projector, runtime support, measured available memory and qualification evidence. The current stock Qwen9B NVFP4 model+projector total 9,383,719,936 bytes before KV/runtime headroom and remains candidate_partial_quality_gap; native text-only candidate configuration therefore reports a vision candidate or resource shortfall, never dispatch eligibility. A real qualified route and current admission are still required.

Vendor-supported accelerator routes for Nomic Q5, Qwen3.5 4B and Gemma E2B remain candidate-only until the exact vendor, device, architecture and runtime match. OpenVINO can target supported Intel CPU/GPU/NPU; ROCm and llama.cpp HIP can target only listed AMD devices; Metal is Apple-only; Qualcomm GenieX uses separate GGUF llama_cpp and QAIRT model/runtime paths. Discovery must verify model operators and precision, quality parity, resource fit and native placement before use. Failed or unsupported routes fall back to separate CPU recipes. Nomic route changes require a new parity check and cannot reuse an index as if embeddings were equivalent. DFlash2 remains limited to its exact validated backend.

Current upstream references: [llama.cpp build guide](https://github.com/ggml-org/llama.cpp/blob/master/docs/build.md), [ROCm llama.cpp guide](https://rocm.docs.amd.com/projects/ai-ecosystem/en/latest/inference/llamacpp.html), [llama.cpp SYCL guide](https://github.com/ggml-org/llama.cpp/blob/master/docs/backend/SYCL.md), [llama.cpp OpenVINO guide](https://github.com/ggml-org/llama.cpp/blob/master/docs/backend/OPENVINO.md), [Qualcomm GenieX](https://github.com/qualcomm/geniex). Upstream build support does not establish a Hub package, device placement, operator coverage, precision support or performance qualification.

Automatic hardware snapshots separate static inventory from sampled resources. Accelerator rows omit names and serials, retain explicitly reported vendor/backend/family, integrated/shared-memory and reported-memory facts, and keep operation/precision support unknown when providers do not report it. Explicit NVIDIA compute capability can add an `sm_NN` capability; explicit GPU classification can add `igpu` or `dgpu`; an observed NPU list reports only `npu_device_present`. These facts do not prove runtime availability or device binding. CPU ISA evidence exposes positive-only `cpu_isa_flags` plus exact Boolean `cpu_isa_status`, preserving explicit unsupported values separately from unknown. Missing or malformed detection remains unknown. macOS ARM and Intel ISA checks use architecture-specific `hw.optional` sysctl keys.

When the selected stock catalog has no qualified path, `discovery_next_steps` ranks
hardware-compatible candidates, lists exclusion reasons and links the upstream
runtime documentation. `preferred_model_ids` can prioritize reuse in this list.
It is a ranking hint and does not establish approval, compatibility, or
qualification. Artifact sizes are not peak RAM or VRAM estimates.
The optional `local_model_paths` object maps candidate IDs to absolute GGUF
paths under `C:/AI/models`. For CPU candidates the planner may inspect bounded
GGUF metadata to estimate RAM and FP16 KV cache. Matching filename and size
do not authenticate weights. The estimate explicitly leaves identity unverified.
No weights are loaded, downloaded or hashed by this inspection.

For an explicitly authorized local runtime syntax probe, use
`python tools/recipe_discovery.py --probe-staged-runtime request.json`.
The request contains `probe_authorized: true`, `stage_receipt_path` and
`stage_receipt_sha256`. The probe verifies the pinned runtime files, rejects
extra adjacent native binaries and runs only the exact executable's help command
with a three-second timeout. It returns advertised options and, when supported,
a command template. It does not load a model or verify device placement,
precision values or quality.

Signed preprocessing versions are considered for the selected stock catalog when
their model, runtime, catalog parameters and portable hardware requirements
match. Discovery leaves the stock recipe unchanged when evidence is missing or
incompatible, or when signed workloads cannot be compared. A
`qualified_recipe_version` request selects a specific compatible signed version
and fails if it is unavailable. CLI selection requires `--state-dir`; imported
bundles additionally require an explicitly trusted public key. Selection and
runtime syntax inspection remain advisory and never authorize activation.

## Paired embedding comparison

CLI `--input` and `POST /api/recipe-discovery` accept a request containing only
`embedding_comparison`. Its fields are `arms` (baseline and candidate, each
with candidate and spec), `dataset_json` (the exact UTF-8 held-out dataset text),
`hardware_sha256` and `quality_floor`. Both specs must bind the same dataset,
seed and `embedding-heldout-retrieval-v1` methodology with metric `ndcg_at_10`.
The response contains the comparison identity and ordered steps. Planning does
not open a runtime or authorize execution.

The Python benchmark requires an admitted embedding owner and a recipe store.
It evaluates each arm in its own embedding space, checks identity and cleanup,
records unreviewed observations and rejects duplicate attempts. A failed baseline
quality floor stops the candidate. Native receipt verification, repeated quality
review and publication remain separate requirements.

## Interfaces

- CLI planning: `python tools/recipe_discovery.py --input request.json`
- CLI candidate listing: `python tools/recipe_discovery.py --list-candidates --state-dir <state-dir>`
- CLI experiment attempt record/read: `--record-attempt <json-file>` or `--get-attempt <sha256>`, both with `--state-dir <absolute-state-dir>`
- CLI task receipt inspection: `--inspect-task-qualification <json-file>`; treats supplied run and receipt as untrusted and reports missing recipe proof
- CLI experiment planning: `--plan-experiments <json-file> --state-dir <absolute-state-dir>`; returns portable baseline-first experiment identities, skips verified results, and never executes work
- HTTP planning: authenticated `POST /api/recipe-discovery` with a JSON request body
- HTTP candidate listing: authenticated `GET /api/recipe-candidates` (no query parameters)
- HTTP experiment attempt record/read: authenticated `POST /api/recipe-experiments` with `{"action":"record",...}` or `{"action":"get","experiment_id":"<sha256>"}`
- HTTP task receipt inspection: authenticated `POST /api/recipe-experiments` with `{"action":"experiment_inspect","candidate":{...},"spec":{...},"run":{...},"qualification":{...}}`
- HTTP experiment planning: authenticated `POST /api/recipe-experiments` with `{"action":"experiment_plan","experiments":[{"candidate":{...},"spec":{...},"baseline":true},...],"max_experiments":8}`
- MCP planning: `local_ai_recipe_candidates(action="plan", request={...})`
- MCP candidate listing: `local_ai_recipe_candidates(action="list")`
- MCP experiment attempt record/read: `local_ai_recipe_candidates(action="experiment_record", request={...})` and `action="experiment_get"`
- MCP task receipt inspection: `local_ai_recipe_candidates(action="experiment_inspect", request={candidate, spec, run, qualification, run_artifact_id})`
- MCP experiment planning: `local_ai_recipe_candidates(action="experiment_plan", request={experiments, max_experiments})`; read-only and baseline-first

Both accept `candidates` and `role`, with optional `hardware`, `measurements`, `benchmark_suite`, and `priority`. If `hardware` is omitted, the CLI and HTTP route use the local bounded hardware adapter. Supplying `hardware` keeps deterministic simulation/replay available. CLI also accepts JSON on stdin (`--input -`) and writes to stdout unless `--output` is supplied.

Automatic detection separates static inventory from sampled availability and includes source/freshness metadata in `hardware_evidence.snapshot`. Only backend hints explicitly returned by the existing Hub inventory provider become capability flags. Windows reports OS-visible ISA through `IsProcessorFeaturePresent`; Linux reports ISA flags common to all processor records. Only positive flags are exposed; unlisted ISA remains unknown. Other CPU ISA remains unknown. Supported device operations and precision remain unknown because no current provider establishes them. RAM and dedicated free VRAM are reported in MiB; VRAM is included only for a valid live, non-integrated, non-shared sample for one selected GPU. No physical placement is proven by this snapshot.

Experiment recording stores exact model/runtime, workload, seed, method, and config identity. It does not execute work or authenticate supplied results; attempts remain `unverified_attempt`. Only trusted in-process benchmark receipts can support a qualified candidate. Discovery suppresses verified experiment identities; an unverified attempt remains eligible for retry. Requests may include `attempted_experiment_ids` as caller hints. HTTP planning also reads persisted qualified and verified evidence.

Requests may include `attempted_experiment_ids` to suppress proposals already tried by the caller. HTTP also reads experiment IDs from stored candidate evidence; CLI can do so with `--state-dir`. These IDs are suppression hints only: content-hash integrity does not authenticate receipt authors, so they never count as verified measurements or qualification evidence.

The result uses schema `hub-recipe-discovery-plan/1`. It reports compatible and rejected candidates with reasons, nearest rejected candidates, a non-activating fallback candidate with unverified qualification provenance, experiment proposals, benchmark requirements, Pareto fronts for comparable verified measurements, and evidence gaps. Every proposal has `execution_authorized: false`.

Discovery returns `benchmark.candidate_schedules` with an independent baseline-first schedule for each candidate. The shared experiment budget reserves baseline slots first, then allocates remaining slots to optimizations. `benchmark.schedule` is the primary candidate's schedule. Supply `schedule_candidate_id` in the CLI input or discovery API/MCP request to prioritize and bind a different candidate's schedule to the store, including when the budget allows only one baseline. A schedule cannot use a different model or runtime as its baseline.

Pareto comparisons use complete, matching measured dimensions. Besides quality and full task duration, optional dimensions include `energy_j`, `peak_memory_mib`, `peak_vram_mib`, `ttft_ms`, `throughput_per_second`, and cold/warm startup milliseconds. Throughput is higher-is-better. Unknown measurements remain unknown. Discovery accepts `max_peak_vram_mib`, `max_ttft_ms`, `max_cold_start_ms`, `max_warm_start_ms`, and `min_throughput_per_second` limits alongside existing limits.

Qualification thresholds may specify `required_metrics`, `maximum_metrics` for lower-is-better optional metrics, and `minimum_metrics` for throughput. Each required or limited metric must be present in every baseline and candidate repeat. Limits apply to the worst candidate repeat. Preprocessing throughput is output tokens divided by full elapsed wall time. Startup and energy are never inferred from task duration.

For repeated CPU preprocessing qualification, use `tools/recipe_preprocessing_campaign.py plan --request request.json`. The request contains stock `arms` with candidate IDs and specs, `cases`, `output_schema`, `hardware_sha256`, and `repetitions` from 3 to 5. The local desktop operator action accepts the resulting `campaign_id` and `repetitions` alongside the existing comparison request and explicit confirmation. Each repetition runs a fresh paired comparison under the existing resource fence. Claims survive interruption and prevent automatic replay.

Use the same request plus `thresholds` with `review --state-dir <absolute-path>`. Review verifies locally signed receipts and applies the quality and stability gate. `publish` additionally requires `--review-sha256 <approved-review-digest>`. Publication signs the versioned recipe and never activates it. Compatibility requirements conservatively retain observed CPU flags, core count, and installed RAM. These are proven host bounds, not inferred minimum hardware requirements.

HTTP discovery also returns `experiment_schedule_plan`, a read-only binding of the generated baseline-first schedule to the candidate store. It checks canonical experiment identities and suppresses only trusted verified results. The response does not execute experiments or grant authorization; missing candidate-store state or exact identity data remains visible as a blocker.

When no qualified baseline exists, candidates that satisfy the requested role and every reported hard hardware/resource requirement can still receive a baseline-first qualification schedule. They remain rejected for selection and fallback; unknown or unsupported hard capabilities and resource shortfalls keep their experiments out of the proposal list. This schedule is advisory and never grants execution approval.

Unqualified baseline proposals honor an explicit portable `qualification_baseline_priority` from the catalog, then preferred-capability matches, then stable candidate ID. It does not change qualified-candidate selection.

Plans use the experiment store's canonical identity when the candidate supplies exact model/runtime closure identity and the benchmark suite supplies suite ID, data digest, seed, and methodology. Canonical proposals include their bounded candidate/spec pair as `scheduler_input`; agents can pass that exact pair to the in-process scheduler after separately confirming admission and authorization. Incomplete requests remain marked `plan_only_missing:...`, have `scheduler_input: null`, and their short proposal hashes are not accepted as experiment-store identities.

`run_recipe_experiment_schedule` provides a bounded in-process scheduler for an integration that supplies an installed/admitted check, a native benchmark runner, and a receipt verifier. It requires exact authorized experiment IDs, a verified baseline and a positive run budget. Durable exclusive claims prevent repeated execution after a crash or uncertain outcome. Prior unverified attempts require operator review. The scheduler has no install or activation callback. CLI, HTTP and MCP expose read-only schedules. The generic scheduler still requires a backend-specific execution and receipt adapter; discovery does not authorize execution.

For selected stock models, `discovery_next_steps` contains alternatives and
`capability_evidence_gaps`. Each gap includes the candidate declaration,
hardware snapshot reference, missing evidence, and an `optimization_plan` with
proposed experiments and benchmark acceptance rules. Parameter declarations
remain unverified. Unknown platform evidence requires verification, while a
confirmed platform mismatch remains excluded. If no candidate fits,
`next_actions` guides a new inventory and compatibility check.

The task execution adapter can validate a suite and return unverified
observations for an explicitly authorized task. It cannot certify model
revision, runtime closure or cleanup without authenticated receipts. Discovery
does not authorize execution or promotion.

For stock candidates, pass `--probe-request probe.json` alongside `--input plan.json` to explicitly inspect a staged runtime. The request uses the same authorization and receipt fields as `--probe-staged-runtime`. The resulting plan includes command templates for catalog-bounded changes only when the pinned runtime advertises the required syntax. Unavailable commands have no scheduler input. The templates retain the allocated-port placeholder and local staged paths. Syntax inspection does not verify parameter values, device placement, task quality, or execution admission.

The existing local desktop operator action `evaluate_nomic_holdout_candidate` accepts an optional CPU-only `recipe_experiment` object containing `candidate_id`, `spec` and `experiment_id`. Use the baseline `scheduler_input.spec` and identity from discovery with seed 0, suite ID `embedding_retrieval_dataset.v1`, the exact dataset SHA-256, and methodology `{"id":"nomic-heldout-document-ndcg-v1"}`. The usual explicit confirmation, journal identity, dataset attestation, runtime manifest, resource fence and execution budget still apply. The response includes the recorded recipe observation. Repeated or uncertain attempts fail closed.

The internal `run_recorded_nomic_cpu_recipe` bridge supports the pinned Nomic CPU baseline. It delegates to the existing held-out owner, which requires an execution budget and acquires its own capacity lease. It checks the dataset, operator attestation, exact runtime and cleanup receipts. A durable exclusive claim prevents a second run after an uncertain or completed attempt. Optimized settings and other backends require their own owner support.

## Local CUDA preprocessing comparison

Use `python tools/recipe_preprocessing_execute.py --cuda --request <absolute-file>
--sha256 <digest> --confirm` for one explicitly approved comparison. The request
must be under `C:/AI/benchmarks` and contain the same fields as the CPU
comparison plus `gpu_identity` and integer `gpu_limit_mib` (1–32768).
Both arms use the same staged Qwen CUDA profile. The GPU identity must match
the scheduler's live capacity lease. The owner checks the process allocation
with NVIDIA telemetry, using the Windows dedicated-memory counter when NVML
reports N/A. Missing or ambiguous telemetry fails closed. Results remain
unreviewed and cannot activate a recipe.

## Local CPU preprocessing comparison

`POST /api/models/manage` accepts the operator-only action
`evaluate_cpu_preprocessing_recipes`. It compares the pinned
`gemma-cpu-short-4k` baseline against one catalog-supported setting on an
already staged pack. It never downloads, installs, activates or promotes a
recipe. The baseline must pass every grounded case before the candidate runs.

The request requires `confirm: true`, a fresh 32-character hexadecimal
`run_id`, a UTC `valid_until` at most 15 minutes ahead, `comparison_id`,
the locally observed `hardware_sha256`, `memory_limit_mib` (1–32768),
`arms`, `cases`, `output_schema`, and the base64 stage receipt and its
SHA-256 in `stage_receipt_b64` and `stage_receipt_sha256`. Each arm has
`candidate_id` and `spec`. Use the catalog recipe as the baseline config
and one advertised experiment option as the candidate config. Both specs
use the same workload, seed and methodology
`{"id":"preprocessing-paired-grounded-v1"}`. Compute the workload digest
from the canonical JSON of `{"cases": cases, "output_schema": output_schema}`
and the comparison ID with `preprocessing_comparison_identity`.

Cases contain ID, language, cold/warm phase, source, messages, expected
output and source-span evidence. At most eight cases are accepted. Schema
references are rejected. The stage must already exist under
`C:/AI/models` and the Hub state runtime directory. The owner verifies
the pinned pack, obtains a scheduler CPU lease and contains the server in a
Windows job. The live hardware fingerprint must match. Unconfirmed cleanup
retains the lease. A prior claim or attempt prevents automatic repetition. After a successful
comparison and confirmed cleanup, the exact baseline observations are signed
locally for reuse by subsequent candidates on the same hardware and dataset.
The cache contains output hashes and metrics, not model text. A changed or
invalid signature fails closed. These observations remain unreviewed and
cannot qualify or activate a recipe.

The local CLI submits a reviewed request file without starting the Hub:

```powershell
python tools/recipe_preprocessing_execute.py --request C:/AI/benchmarks/request.json --sha256 <reviewed-sha256> --confirm
```

The file contains only `comparison_id`, `hardware_sha256`,
`memory_limit_mib`, `arms`, `cases`, `output_schema`,
`stage_receipt_b64` and `stage_receipt_sha256`. The client adds a fresh
request ID and expiry. A transport failure after dispatch requires checking
the journal before any retry.

The local caller must use the authenticated desktop channel, loopback,
`X-LocalAI-Client: desktop`, `X-LocalAI-Cancel-On-Disconnect: 1` and
`X-LocalAI-Request-ID` equal to `run_id`. Browser-origin requests are
rejected. Results remain unreviewed and cannot authorize activation. Other
backends and trusted qualification receipts remain separate work.

The desktop can explicitly authorize each of three repeats using indexes 0, 1 and 2, or authorize three sequential runs together. Group execution prepares all three identities first, checks that their inputs match, and stops on an uncertain or duplicate observation. Each request retains the existing Hub admission and execution budget. Review compares the same recipe, dataset, runtime and host against operator-supplied quality and stability limits. The local desktop publication action requires confirmation and the exact review SHA-256. Publication requires live in-process observation provenance. Restarting before publication leaves the observations reviewable but cannot authorize publication. Publication creates a signed qualified version and never activates a route.

Use `python tools/recipe_discovery.py --verify-staged-pack input.json` to recheck a staged stock pack. The JSON requires `role`, `candidate_id`, `receipt_path`, `receipt_sha256`, `manifest_path`, `model_root` and `runtime_root`. Supply the receipt digest from the existing installation record. This reads and hashes every pinned member, which can take time for large weights. It starts no runtime and grants no admission or activation.

For repeated Nomic CPU observations, use `python tools/recipe_discovery.py --review-nomic review.json --state-dir <absolute-state-dir>`. The input contains `observation_sha256s` (three distinct hashes), `minimum_quality`, `maximum_quality_spread` and `maximum_duration_ratio`. Each observation must match its recorded attempt and the same recipe, dataset, runtime and host. Repeat indexes must differ. This checks local content integrity only. The report does not authorize publication or activation.

The benchmark recommendation is advisory. It requires a finite quality floor in [0, 1], trusted comparable measurements with explicit stable repeated runs and a compatible qualified candidate. Configured duration, peak memory and energy limits must be positive and measured. Eligible Pareto results are ranked by the requested priority. No recommendation authorizes activation.

Callers are expected to source candidate records from an approved model/runtime catalog. The planner preserves supplied model, backend, version, revision, and digest provenance, but marks caller-supplied qualification claims and experiment support unverified until receipts are checked. It does not infer support from device names or theoretical throughput.

HTTP and CLI planning inputs are untrusted. Submitted measurements and their claimed IDs are ignored for ranking, baseline satisfaction, Pareto calculation, and repeat suppression. The planner has an internal `trusted_measurements` switch, but this repository currently has no receipt verifier or trusted attempt registry wired to it. Do not treat caller-supplied receipt fields or the switch itself as proof. Null optional metrics remain unknown and never rank as zero.

## Qualified stock installation

`plan_qualified_stock_installation` selects from signed qualified stock versions using
portable hardware requirements and a separate hardware ceiling. Its plan digest
binds the profile, manifest, qualified version and compatible local capability.
It grants no installation or activation permission.

`install_qualified_stock_recipe` rechecks that digest and requires explicit
installation and activation authorization. Missing remote artifacts also require
`downloads_authorized=True`; verified local members and cached runtime archives
can be reused without download permission. It delegates staging, native smoke,
registration and rollback to the existing managed installer and shared artifact
store. Registry and owner-admission callbacks must be supplied by the owning
integration. For preprocessing, the plan also binds the exact recipe settings.
The installation requires a `register_qualified(stage, candidate, version)`
adapter that registers those settings and returns the model, runtime and recipe
IDs. The bounded native smoke uses the same settings and binds their digest and
qualified version into the installation receipt. The read-only
`preprocessing_install_binding` rechecks the signed plan, receipt, smoke binding
and every staged file before exposing a pending runtime contract. It does not
prove live runtime ownership or activation. No download or activation occurs
during planning. The local
installer verifies the signed recipe against the exact stock model, runtime
and settings before preparing artifacts.

## Evidence boundary

The planner uses caller-supplied hardware or the local host snapshot. The Nomic owner bridge supplies authenticated in-process evidence for explicit publication. Qualified records are signed with a local Ed25519 key. Windows protects the private key with DPAPI. POSIX restricts the key directory and file to the owning user. Discovery overlays only exact stock recipe identities whose signatures verify. It does not activate a route. The signed review includes the observed ISA flags and the Nomic CPU profile's minimum four logical cores and 32 GiB installed RAM. Discovery checks these portable requirements and the runtime OS/architecture. Unknown capabilities fail closed. Current available memory remains a separate admission check.

Use `--export-qualified-version SHA256 --state-dir <absolute-state-dir> --output bundle.json` to export a signed bundle. Import with `--import-qualified bundle.json --state-dir <absolute-state-dir> --trusted-public-key BASE64`. Obtain and verify the public key independently. Import does not add trust to configuration. To use the imported record in discovery, explicitly configure the same base64 public key in `recipe_discovery.trusted_public_keys`. Never transfer the private key. The bundle contains the signed record and public signature only.

Physical placement, runtime compatibility, installation, activation and rollback require separate evidence on the target machine. Source routes and tests do not prove that a deployed service exposes them.

Existing `task_qualification` quality receipts are not sufficient recipe receipts: they do not bind the full runtime closure digest or a recipe-run cleanup receipt. The CLI, HTTP and MCP inspection action reports these gaps, keeps the result `unverified_attempt`, and never wraps supplied records as `TrustedRecipeEvidence`.

## Qualified CPU preprocessing settings

The current native owner supports the `gemma-cpu-short-4k` stock profile.
Preview verifies the local installation and current configuration without
starting a model or changing settings. Use
`python tools/recipe_discovery.py --preprocessing-settings request.json --config-path <absolute-config> --state-dir <absolute-state-dir>`.
The request contains `{"action":"preview","expected_plan_sha256":"<sha256>","install_receipt_sha256":"<sha256>","memory_limit_mib":4096}`.
For an explicitly authorized write, change the action to `apply`, include
`expected_projection_sha256` from the preview, and pass
`--authorize-settings-write`. Retain the returned receipt. To restore the
previous override, submit `{"action":"rollback","receipt":{...}}` with the
same paths and authorization flag. Rollback rejects changed settings or a
different configuration path.

The write leaves activation pending. The normal worker must load the settings,
verify the installation again and obtain scheduler capacity before starting its
owned CPU process. No service restart, model download or runtime success is
implied by a settings receipt.

## Fresh setup staging

Release maintainers can prepare package data from already signed, qualified
stock bundles with `python tools/build_qualified_recipe_catalog.py`. Supply
each bundle with `--bundle`, each approved Ed25519 public key with
`--trusted-public-key`, and a new absolute directory with `--output`.
Review the generated `qualified_recipe_trust.json` and `qualified_recipes/`
before including them under `src/local_ai_hub/data/` in a release.
The builder verifies signatures and exact stock identities. Installed
packages trust these reviewed public keys automatically. No private keys,
weights, or activation authority are included. Without a released catalog
or explicitly configured trusted keys, fresh setup cannot stage recipes.

Fresh setup stages compatible signed stock recipes when model provisioning is
enabled and `recipe_discovery.trusted_public_keys` contains approved release
signers. Existing installations and explicit Ollama-only selections are left
unchanged. Set `recipe_discovery.models_root` or
`LOCAL_AI_HUB_MODELS_ROOT` to an absolute central model directory. Windows
defaults to `C:/AI/models`. The content store lives under that directory.
No compatible signed recipe means no staging for that role. Setup does not
run native smoke or activate the staged recipe by default. To authorize the
fresh-setup preprocessing smoke and pending settings write, set
`recipe_discovery.prepare_on_setup = true` and an integer
`recipe_discovery.setup_memory_limit_mib` (512–32768). Setup submits a
one-shot local intent after Hub readiness. The Hub checks the current resource
slot and exact plan and configuration revisions. The qualified
`gemma-cpu-short-4k` CPU path and qualified Qwen CUDA profiles support
this step. CUDA additionally requires an explicit integer
`recipe_discovery.setup_vram_budget_mib` (512–131072) and a fresh matching
device admission. An uncertain result must
not be retried automatically. Runtime adoption remains subject to the worker's
normal batch-boundary checks. To additionally authorize setup smoke for
embedding or vision, list the desired roles in
`recipe_discovery.setup_smoke_roles`, for example `["embedding", "vision"]`.
The same memory and CUDA budgets apply. These roles receive a signed smoke
receipt only. Setup does not write their runtime settings or activate them.
An uncertain result stops further setup smoke requests.

## Stage a qualified stock pack

The local desktop HTTP route `POST /api/models/manage` also accepts
`stage_qualified_stock_recipe`. Supply the exact plan digest, role, absolute
store/model/runtime roots, a fresh journaled run ID and UTC expiry, and explicit
confirmation. `authorize_downloads` is a separate boolean. The operator must
choose canonical model storage. Browser-origin requests and unjournaled requests
are rejected. Once staging starts, a disconnected client must inspect the request
journal before retrying. This route returns pending-smoke evidence only.

To submit through the desktop journal, put the request JSON under
`C:/AI/benchmarks` and run
`python tools/desktop_dispatch_recipe_staging.py --request <absolute-file> --sha256 <digest> --confirm`.
The file contains `role`, `expected_plan_sha256`, `artifact_store_root`,
`model_root`, and `runtime_root`, plus optional `artifact_paths` and
`selection_policy`. Add `--authorize-downloads` only after reviewing the
download. A transport failure after submission requires checking the journal.

For a staged embedding or vision pack, the desktop journal also accepts
`python tools/desktop_dispatch_recipe_stock_smoke.py --plan-sha256 <digest> --stage-sha256 <digest> --memory-limit-mib <budget> --confirm`.
For CUDA add `--role vision` (or `--role embedding`) and
`--vram-budget-mib <budget>`. CUDA requires one verified discrete NVIDIA
device and fresh scheduler-bound telemetry.
Pass the same `--selection-policy` JSON if used for planning. This explicitly
authorizes one bounded native startup/identity check. The memory value is a
scheduler reservation, not an operating-system memory cap. The staged model
must be under `C:/AI/models` and runtime under the Hub state directory's
`runtime` folder. The signed smoke receipt does not prove quality or activate
the model. Check the journal after an
uncertain result before any retry. Other GPU backends require their own verified
device/runtime owner integration.

After inspecting `--plan-qualified-install ROLE --state-dir <absolute-state-dir>`,
an operator can stage the exact signed plan with
`python tools/recipe_discovery.py --stage-qualified-install request.json --state-dir <absolute-state-dir> --authorize-staging`.
The request contains `role`, `expected_plan_sha256`, `artifact_store_root`,
`model_root`, and `runtime_root` as absolute paths where applicable. Optional
`artifact_paths` maps `kind:filename` to an absolute local source. The store
and destination roots must share a volume. Model paths must use the machine's
canonical model storage.

Missing pinned artifacts require the additional
`--authorize-artifact-downloads` flag. Imported signed versions require the
same independently trusted `--trusted-public-key` values used for planning.
The result records a stage receipt and reports `staged_pending_smoke`.
Staging verifies bytes and creates immutable files. It does not run native
smoke, register a runtime, change settings, or activate a model. Retain the
receipt if evidence persistence fails and inspect the stage before retrying.

## Native smoke for staged CPU preprocessing

The local Hub can check a staged `gemma-cpu-short-4k` pack using its shared
scheduler and contained CPU owner. The request file contains
`expected_plan_sha256`, `stage_receipt_sha256`, and `memory_limit_mib`.
For a reviewed file under `C:/AI/benchmarks`, use
`python tools/recipe_preprocessing_execute.py --request <absolute-json> --sha256 <sha256> --smoke-staged --confirm`.
The desktop dispatch requires a live local Hub, a durable request ID, an
exclusive resource slot and explicit confirmation. The stage must be under
`C:/AI/models` and the Hub state directory's `runtime` tree.
The operation verifies the exact staged files, checks a bounded native response,
and records signed evidence only after confirmed cleanup. It returns an
`install_receipt_sha256` for the settings preview. Settings application and
runtime activation remain separate authorized operations. Do not retry an
unconfirmed request before inspecting its journal and resource state.

## Desktop settings operations

The preprocessing operator panel supports separate Preview, Apply and Rollback
actions. Select the matching action and confirm the exact request file SHA-256.
The file under `C:/AI/benchmarks` contains `settings_action` and
`settings_request`. Preview uses `expected_plan_sha256`,
`install_receipt_sha256` and `memory_limit_mib`. Apply also requires
`expected_projection_sha256` from the reviewed preview. Rollback uses
`{"receipt": {...}}` as its settings request and the receipt returned by Apply.
The selected action must match the file. The Hub checks the local operator,
journal identity, expiry and configuration revision. No action restarts a
service or proves runtime activation.

## Combined stock preparation

For qualified embedding, vision or supported CPU preprocessing plans, the local operator can request staging
and bounded native smoke together using
`tools/desktop_dispatch_recipe_staging.py --request <file> --sha256 <digest> --confirm
--authorize-smoke --memory-limit-mib <limit>`. CUDA also requires
`--vram-budget-mib <limit>`. Add `--authorize-downloads` only when downloads
are approved. The request uses the existing staging fields and canonical model
and runtime roots. The Hub rechecks the plan and exclusive capacity before
smoke. The result retains stage and signed smoke evidence; settings and runtime
activation remain separate. If smoke is unconfirmed, inspect the returned
stage receipt and journal before any further operation. CPU preprocessing
uses its dedicated smoke verifier and returns pending runtime verification.

For the supported CPU preprocessing recipe, add
`--authorize-settings-write --expected-config-revision <sha256>` to the
explicit smoke command to write pending settings after verification. The
revision is checked before staging and again before the existing revision-fenced
settings writer runs. The result includes the settings receipt for rollback.
This option never reloads a service or proves runtime activation. If the
write is unconfirmed, inspect the configuration revision and journal before
any further operation.

## Local CPU embedding comparison

The same local operator route accepts `evaluate_cpu_embedding_recipes` for
the pinned Nomic CPU pack. Use `tools/recipe_preprocessing_execute.py
--embedding --request <absolute-file> --sha256 <digest> --confirm`.
The reviewed file under `C:/AI/benchmarks` contains `comparison_id`,
`hardware_sha256`, `memory_limit_mib`, `arms`, `dataset_json`,
`quality_floor`, `stage_receipt_b64` and `stage_receipt_sha256`.
Use the comparison identity from the read-only discovery plan. Both arms
must use the same held-out dataset and seed, with the baseline using the
catalog recipe. The candidate must use a supported catalog change.
The Hub requires the local journal, unexpired confirmation, matching hardware,
verified staged pack and exclusive resource slot. Results remain unreviewed;
this action cannot install, activate or promote a model. The desktop CPU recipe
panel offers an Embedding mode with the same reviewed request file and explicit
confirmation. An uncertain request
must be checked in the journal before any further attempt.

## Qualified managed vision settings

The vision settings route requires an existing staged CUDA stock pack and a
verified one-shot staged smoke receipt. Preview checks the signed plan and
stage receipts, exact runtime closure files and runtime marker, model/projector
identity, VRAM budget and route conflicts. It does not start a model. Use
`python tools/recipe_discovery.py --vision-settings request.json --config-path
<absolute-config> --state-dir <absolute-state-dir>`. The JSON request uses
`action: preview` with `expected_plan_sha256`, `stage_receipt_sha256`,
`smoke_receipt_sha256` and `vram_budget_mib`. Apply requires
`expected_projection_sha256` from preview and `--authorize-settings-write`.
Rollback requires the returned settings receipt and the same explicit flag.
This writes a pending managed route; it does not prove a running owner or
activate inference. Runtime load and ownership evidence remain separate gates.
