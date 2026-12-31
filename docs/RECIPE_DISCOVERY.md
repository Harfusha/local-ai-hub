# Recipe discovery

Recipe discovery returns a deterministic qualification plan when supplied hardware and approved candidate records have no adequate qualified route. It does not install weights, run benchmarks, activate a recipe, or treat synthetic hardware as physical evidence.

When the selected stock catalog has no qualified path, `discovery_next_steps` ranks
hardware-compatible candidates, lists exclusion reasons and links the upstream
runtime documentation. Artifact sizes are not peak RAM or VRAM estimates.
The optional `local_model_paths` object maps candidate IDs to absolute GGUF
paths under `C:/AI/models`. For CPU candidates the planner may inspect bounded
GGUF metadata to estimate RAM and FP16 KV cache. Matching filename and size
do not authenticate weights. The estimate explicitly leaves identity unverified.
No weights are loaded, downloaded or hashed by this inspection.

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

HTTP discovery also returns `experiment_schedule_plan`, a read-only binding of the generated baseline-first schedule to the candidate store. It checks canonical experiment identities and suppresses only trusted verified results. The response does not execute experiments or grant authorization; missing candidate-store state or exact identity data remains visible as a blocker.

When no qualified baseline exists, candidates that satisfy the requested role and every reported hard hardware/resource requirement can still receive a baseline-first qualification schedule. They remain rejected for selection and fallback; unknown or unsupported hard capabilities and resource shortfalls keep their experiments out of the proposal list. This schedule is advisory and never grants execution approval.

Unqualified baseline proposals honor an explicit portable `qualification_baseline_priority` from the catalog, then preferred-capability matches, then stable candidate ID. It does not change qualified-candidate selection.

Plans use the experiment store's canonical identity when the candidate supplies exact model/runtime closure identity and the benchmark suite supplies suite ID, data digest, seed, and methodology. Canonical proposals include their bounded candidate/spec pair as `scheduler_input`; agents can pass that exact pair to the in-process scheduler after separately confirming admission and authorization. Incomplete requests remain marked `plan_only_missing:...`, have `scheduler_input: null`, and their short proposal hashes are not accepted as experiment-store identities.

`run_recipe_experiment_schedule` provides a bounded in-process scheduler for an integration that supplies an installed/admitted check, a native benchmark runner, and a receipt verifier. It requires the caller to authorize exact canonical experiment IDs, requires the baseline first, obeys a positive run budget, skips only stored verified results, and persists runner outcomes as unverified when receipt verification is absent or fails. It has no install or activation callback. CLI, HTTP, and MCP now expose a read-only baseline-first schedule with exact identities and prior-result suppression. This does not wire the execution scheduler into the Hub runtime: no production benchmark adapter or trusted receipt verifier is connected, so public routes execute no experiment and cannot qualify a new candidate yet.

Callers are expected to source candidate records from an approved model/runtime catalog. The planner preserves supplied model, backend, version, revision, and digest provenance, but marks caller-supplied qualification claims and experiment support unverified until receipts are checked. It does not infer support from device names or theoretical throughput.

HTTP and CLI planning inputs are untrusted. Submitted measurements and their claimed IDs are ignored for ranking, baseline satisfaction, Pareto calculation, and repeat suppression. The planner has an internal `trusted_measurements` switch, but this repository currently has no receipt verifier or trusted attempt registry wired to it. Do not treat caller-supplied receipt fields or the switch itself as proof. Null optional metrics remain unknown and never rank as zero.

## Evidence boundary

The planner uses caller-supplied hardware or the local host snapshot and caller-supplied candidate records. The candidate store persists immutable version records and these listing interfaces expose them read-only. An in-process quality gate can publish only when an integration supplies already authenticated `TrustedRecipeEvidence`; no production receipt verifier or benchmark runner supplies that evidence today. The store records a trusted-caller evidence assertion but does not authenticate its author. The new in-process scheduler is not wired into the Hub service. Physical placement, runtime compatibility, installation, activation, and rollback remain unimplemented or unverified. Source routes and tests do not prove that a deployed service exposes them.

Existing `task_qualification` quality receipts are not sufficient recipe receipts: they do not bind the full runtime closure digest or a recipe-run cleanup receipt. The CLI, HTTP and MCP inspection action reports these gaps, keeps the result `unverified_attempt`, and never wraps supplied records as `TrustedRecipeEvidence`.
