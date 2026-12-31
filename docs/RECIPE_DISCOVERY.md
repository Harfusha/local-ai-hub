# Recipe discovery

Recipe discovery returns a deterministic qualification plan when supplied hardware and approved candidate records have no adequate qualified route. It does not install weights, run benchmarks, activate a recipe, or treat synthetic hardware as physical evidence.

## Interfaces

- CLI: `python tools/recipe_discovery.py --input request.json`
- HTTP: authenticated `POST /api/recipe-discovery` with a JSON request body

Both accept `hardware`, `candidates`, and `role`, with optional `measurements`, `benchmark_suite`, and `priority`. CLI also accepts JSON on stdin (`--input -`) and writes to stdout unless `--output` is supplied.

The result uses schema `hub-recipe-discovery-plan/1`. It reports compatible and rejected candidates with reasons, nearest rejected candidates, a non-activating fallback candidate with unverified qualification provenance, experiment proposals, benchmark requirements, Pareto fronts for comparable completed measurements, and evidence gaps. Every proposal has `execution_authorized: false`.

Callers are expected to source candidate records from an approved model/runtime catalog. The planner preserves supplied model, backend, version, revision, and digest provenance, but marks caller-supplied qualification claims and experiment support unverified until receipts are checked. It does not infer support from device names or theoretical throughput. Measurements must include completion, truncation/fallback state, a shared comparison key, quality score, and duration. Incomplete, truncated, fallback, or incomparable measurements do not count as qualification evidence.

## Evidence boundary

This interface currently plans from caller-supplied records. It does not yet collect live hardware, enumerate the installed qualified registry, schedule or execute experiments, persist benchmark receipts, or publish a candidate recipe. Physical placement and runtime compatibility remain explicit evidence gaps until verified by the managed runtime.
