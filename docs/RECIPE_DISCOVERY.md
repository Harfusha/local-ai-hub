# Recipe discovery

Recipe discovery returns a deterministic qualification plan when supplied hardware and approved candidate records have no adequate qualified route. It does not install weights, run benchmarks, activate a recipe, or treat synthetic hardware as physical evidence.

## Interfaces

- CLI planning: `python tools/recipe_discovery.py --input request.json`
- CLI read-only listing: `python tools/recipe_discovery.py --list-candidates --state-dir <state-dir>`
- HTTP planning: authenticated `POST /api/recipe-discovery` with a JSON request body
- HTTP read-only listing: authenticated `GET /api/recipe-candidates` (no query parameters)

Both accept `hardware`, `candidates`, and `role`, with optional `measurements`, `benchmark_suite`, and `priority`. CLI also accepts JSON on stdin (`--input -`) and writes to stdout unless `--output` is supplied.

The result uses schema `hub-recipe-discovery-plan/1`. It reports compatible and rejected candidates with reasons, nearest rejected candidates, a non-activating fallback candidate with unverified qualification provenance, experiment proposals, benchmark requirements, Pareto fronts for comparable verified measurements, and evidence gaps. Every proposal has `execution_authorized: false`.

Callers are expected to source candidate records from an approved model/runtime catalog. The planner preserves supplied model, backend, version, revision, and digest provenance, but marks caller-supplied qualification claims and experiment support unverified until receipts are checked. It does not infer support from device names or theoretical throughput.

HTTP and CLI planning inputs are untrusted. Submitted measurements and their claimed IDs are ignored for ranking, baseline satisfaction, Pareto calculation, and repeat suppression. The planner has an internal `trusted_measurements` switch, but this repository currently has no receipt verifier or trusted attempt registry wired to it. Do not treat caller-supplied receipt fields or the switch itself as proof. Null optional metrics remain unknown and never rank as zero.

## Evidence boundary

The planner still uses caller-supplied hardware and candidate records. The candidate store persists immutable version records and these listing interfaces expose them read-only; there is no integrated qualification runner, receipt verifier, or candidate publisher. The store records a trusted-caller evidence assertion but does not authenticate its author. Live hardware discovery, experiment scheduling/execution, physical placement, runtime compatibility, installation, activation, and rollback remain unimplemented or unverified. Source routes and tests do not prove that a deployed service exposes them.
