# Recipe discovery

Recipe discovery returns a deterministic qualification plan when supplied hardware and approved candidate records have no adequate qualified route. It does not install weights, run benchmarks, activate a recipe, or treat synthetic hardware as physical evidence.

## Interfaces

- CLI: `python tools/recipe_discovery.py --input request.json`
- HTTP: authenticated `POST /api/recipe-discovery` with a JSON request body

Both accept `hardware`, `candidates`, and `role`, with optional `measurements`, `benchmark_suite`, and `priority`. CLI also accepts JSON on stdin (`--input -`) and writes to stdout unless `--output` is supplied.

The result uses schema `hub-recipe-discovery-plan/1`. It reports compatible and rejected candidates with reasons, nearest rejected candidates, a non-activating fallback candidate with unverified qualification provenance, experiment proposals, benchmark requirements, Pareto fronts for comparable verified measurements, and evidence gaps. Every proposal has `execution_authorized: false`.

Callers are expected to source candidate records from an approved model/runtime catalog. The planner preserves supplied model, backend, version, revision, and digest provenance, but marks caller-supplied qualification claims and experiment support unverified until receipts are checked. It does not infer support from device names or theoretical throughput.

HTTP and CLI inputs are untrusted. Submitted measurements and their claimed IDs are ignored for ranking, baseline satisfaction, Pareto calculation, and repeat suppression. Internal callers may pass `trusted_measurements=True` only after verifying immutable receipts and may supply `attempted_experiment_ids` from the trusted attempt registry to suppress exact repeats. A completed attempt cannot satisfy its baseline. Each accepted measurement must include exact completion/truncation/fallback/synthetic flags, native execution and physical placement, confirmed cleanup, measurement and experiment IDs, comparison key, receipt SHA-256, quality score, and duration. Optional energy and memory values must be finite nonnegative numbers when present. Null optional metrics remain unknown and never rank as zero.

## Evidence boundary

This interface currently plans from caller-supplied records. It does not yet collect live hardware, enumerate the installed qualified registry, schedule or execute experiments, persist benchmark receipts, or publish a candidate recipe. Physical placement and runtime compatibility remain explicit evidence gaps until verified by the managed runtime. A source route and source tests do not prove that the installed service exposes this endpoint; the live AdamPC Hub returned HTTP 404 on port 11435 during the 2026-12-31 check.
