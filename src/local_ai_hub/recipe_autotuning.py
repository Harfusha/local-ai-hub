"""Incremental, evidence-driven tuning proposals. Execution requires separate admission."""
from __future__ import annotations

import math
from statistics import median
from typing import Any

from .optimization_feature_compatibility import option_compatibility_reason
from .recipe_candidate_store import RecipeCandidateStore, _resolve_experiment_role, canonical_experiment_identity
from .recipe_metrics import PRIORITY_METRICS, aggregate_optional, dominates, priority_metric_value

_KNOBS = frozenset({"context_length", "threads", "threads_batch", "batch_size", "ubatch_size", "parallel"})
_EMBEDDING_KNOBS = frozenset({"embedding_batch_size", "embedding_parallelism", "dimensions", "pooling", "transfer_compression"})
_EMBEDDING_SPACE_KNOBS = frozenset({"dimensions", "pooling", "transfer_compression"})
_RETRIEVAL_METRICS = frozenset({"recall_at_k", "ndcg_at_k", "mean_reciprocal_rank"})
_CATEGORICAL_KNOBS = {
    "flash_attention": frozenset({"on", "off", "auto"}),
    "cache_type_k": frozenset({"f16", "q8_0", "q4_0"}),
    "cache_type_v": frozenset({"f16", "q8_0", "q4_0"}),
}


def plan_discovery_tuning(store: RecipeCandidateStore, discovery: dict, policy: dict) -> dict[str, Any]:
    """Plan candidate baselines in discovery order within the shared experiment budget."""
    if (type(discovery) is not dict or discovery.get("schema") != "hub-recipe-discovery-plan/1"
            or type(policy) is not dict):
        raise ValueError("recipe_tuning_discovery_invalid")
    benchmark = discovery.get("benchmark", {})
    schedules = benchmark.get("candidate_schedules") if isinstance(benchmark, dict) else None
    budget = benchmark.get("max_experiments") if isinstance(benchmark, dict) else None
    per_candidate = policy.get("max_proposals", 4)
    if (not isinstance(schedules, list) or type(budget) is not int or not 1 <= budget <= 100
            or type(per_candidate) is not int or not 1 <= per_candidate <= 16):
        raise ValueError("recipe_tuning_discovery_invalid")
    by_candidate, deferred, seen = [], [], set()
    for index, entry in enumerate(schedules):
        if not isinstance(entry, dict) or type(entry.get("candidate_id")) is not str:
            raise ValueError("recipe_tuning_discovery_invalid")
        candidate_id = entry["candidate_id"]
        if not candidate_id or candidate_id in seen:
            raise ValueError("recipe_tuning_discovery_invalid")
        seen.add(candidate_id)
        if budget == 0 or index >= 100:
            deferred.append(candidate_id)
            continue
        rows = entry.get("schedule")
        baseline = rows[0] if isinstance(rows, list) and rows else {}
        source = baseline.get("scheduler_input") if isinstance(baseline, dict) else None
        if not isinstance(source, dict):
            tuning = {"status": "canonical_baseline_required", "proposals": [], "activation_authorized": False}
        else:
            candidate, spec = source.get("candidate"), source.get("spec")
            if not isinstance(candidate, dict) or candidate.get("id") != candidate_id or not isinstance(spec, dict):
                raise ValueError("recipe_tuning_discovery_invalid")
            # Reserve a share for later candidates before spending on optimizations.
            remaining_candidates = min(len(schedules) - index, 100 - index)
            allowance = max(1, budget // remaining_candidates)
            hardware = discovery.get("hardware", {})
            status = hardware.get("capability_status", {}) if isinstance(hardware, dict) else {}
            tuning = plan_recipe_tuning(store, candidate, spec,
                                        **{**policy, "capability_status": status,
                                           "max_proposals": min(per_candidate, allowance)})
            budget -= len(tuning["proposals"])
        by_candidate.append({"candidate_id": candidate_id, "tuning": tuning})
    first = by_candidate[0]["tuning"] if by_candidate else {
        "status": "canonical_baseline_required", "proposals": [], "activation_authorized": False,
    }
    return {"tuning": first, "tuning_by_candidate": by_candidate, "tuning_deferred_candidate_ids": deferred}


def plan_recipe_tuning(
    store: RecipeCandidateStore, candidate: dict, baseline_spec: dict, *, quality_floor: float,
    maximum_quality_spread: float, maximum_duration_ratio: float, max_proposals: int = 4,
    priorities: tuple[str, ...] = ("speed", "quality", "energy"),
    capability_status: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Propose baseline, single changes, then pairs of independently successful changes."""
    if (not isinstance(priorities, (list, tuple)) or not priorities
            or any(type(p) is not str or p not in PRIORITY_METRICS for p in priorities)
            or len(set(priorities)) != len(priorities)):
        raise ValueError("recipe_tuning_policy_invalid")
    numbers = (quality_floor, maximum_quality_spread, maximum_duration_ratio)
    if (any(type(n) not in (int, float) or not math.isfinite(n) for n in numbers)
            or not 0 <= quality_floor <= 1 or not 0 <= maximum_quality_spread <= 1
            or maximum_duration_ratio < 1 or type(max_proposals) is not int or not 1 <= max_proposals <= 16):
        raise ValueError("recipe_tuning_policy_invalid")
    if not isinstance(candidate, dict) or not isinstance(baseline_spec, dict):
        raise ValueError("recipe_tuning_baseline_required")
    recipe = candidate.get("recipe")
    if not isinstance(recipe, dict) or baseline_spec.get("config", {}) not in ({}, recipe):
        raise ValueError("recipe_tuning_baseline_required")
    baseline = {**baseline_spec, "config": dict(recipe)}
    embedding = _resolve_experiment_role(candidate, baseline) == "embedding"
    method = baseline.get("methodology", {})
    retrieval_metric = method.get("retrieval_quality_metric") if isinstance(method, dict) else None

    def evidence(spec: dict) -> dict:
        identity = canonical_experiment_identity(candidate, spec)
        if embedding:
            if not isinstance(method, dict) or "retrieval_quality_metric" not in method:
                return {"id": identity, "status": "retrieval_evidence_required"}
            metric, k, count = (method.get(key) for key in
                                ("retrieval_quality_metric", "retrieval_k", "retrieval_query_count"))
            if (type(metric) is not str or metric not in _RETRIEVAL_METRICS
                    or type(k) is not int or not 1 <= k <= 128 or type(count) is not int or count < 1):
                return {"id": identity, "status": "retrieval_evidence_invalid"}
        record = store.find_experiment(identity)
        rows = record.get("verified_measurements", []) if record and record["status"] == "verified_result" else []
        if not rows:
            claimed = record is not None or store.has_execution_claim(identity)
            return {"id": identity, "status": "attempted_unverified" if claimed else "unseen"}
        if (len(rows) < 3 or len({r.get("measurement_id") for r in rows}) != len(rows)
                or len({r.get("receipt_sha256") for r in rows}) != len(rows)):
            return {"id": identity, "status": "repeat_evidence_required"}
        qualities = [r.get("quality_score") for r in rows]
        durations = [r.get("duration_ms") for r in rows]
        if (any(type(v) not in (int, float) or not math.isfinite(v) or not 0 <= v <= 1 for v in qualities)
                or any(type(v) not in (int, float) or not math.isfinite(v) or v <= 0 for v in durations)):
            return {"id": identity, "status": "invalid_measurements"}
        if embedding:
            workload = spec.get("workload", {})
            dataset_sha = workload.get("data_sha256") if isinstance(workload, dict) else None
            for row, quality in zip(rows, qualities):
                observed = row.get("retrieval_quality")
                if (not isinstance(observed, dict) or observed.get("complete") is not True
                        or observed.get("dataset_sha256") != dataset_sha or observed.get("metric") != metric
                        or type(observed.get("k")) is not int or observed["k"] != k
                        or type(observed.get("query_count")) is not int or observed["query_count"] != count
                        or type(observed.get("score")) not in (int, float)
                        or not math.isclose(observed["score"], quality, rel_tol=0, abs_tol=1e-12)):
                    return {"id": identity, "status": "retrieval_evidence_invalid"}
        if (min(qualities) < quality_floor or max(qualities) - min(qualities) > maximum_quality_spread
                or max(durations) / min(durations) > maximum_duration_ratio):
            return {"id": identity, "status": "quality_or_stability_failed"}
        return {"id": identity, "status": "verified_stable", "quality": min(qualities),
                "duration_ms": median(durations), **aggregate_optional(rows),
                "embedding_space_review_required": embedding and any(
                    key in _EMBEDDING_SPACE_KNOBS and value != recipe.get(key)
                    for key, value in spec.get("config", {}).items()
                )}

    def spec_for(overrides: dict) -> dict:
        return {**baseline, "config": dict(overrides)}

    def valid(overrides: dict) -> bool:
        config = {**recipe, **overrides}
        def valid_value(key: str, value: Any) -> bool:
            if key in _EMBEDDING_KNOBS:
                if not embedding:
                    return False
                if key in _EMBEDDING_SPACE_KNOBS and (type(retrieval_metric) is not str or retrieval_metric not in _RETRIEVAL_METRICS):
                    return False
                if key == "pooling":
                    return type(value) is str and value in {"mean", "cls", "last"}
                if key == "transfer_compression":
                    return type(value) is str and value in {"none", "fp16", "int8"}
                return type(value) is int and value > 0
            if key in _CATEGORICAL_KNOBS:
                return type(value) is str and value in _CATEGORICAL_KNOBS[key]
            return key in _KNOBS and type(value) is int and value > 0

        return (all(valid_value(k, v) for k, v in overrides.items())
                and any(recipe.get(k) != v for k, v in overrides.items())
                and (type(config.get("ubatch_size")) is not int or type(config.get("batch_size")) is not int
                     or config["ubatch_size"] <= config["batch_size"]))

    if capability_status is not None and not isinstance(capability_status, dict):
        raise ValueError("recipe_tuning_capability_status_invalid")
    capability_status = capability_status or {}
    excluded_options = []
    base = evidence(baseline)
    proposals = []
    measured = [base] if base["status"] == "verified_stable" else []
    combination_search_truncated = False

    def priority_values(row: dict) -> tuple:
        return tuple(priority_metric_value(row, p, quality_key="quality") for p in priorities)

    def improves_baseline(row: dict) -> bool:
        # Missing resource measurements cannot establish a resource improvement.
        if (priorities[0] in {"ram", "vram", "energy"}
                and (row.get(PRIORITY_METRICS[priorities[0]]) is None
                     or base.get(PRIORITY_METRICS[priorities[0]]) is None)):
            return False
        if any((row.get(PRIORITY_METRICS[p]) is None) != (base.get(PRIORITY_METRICS[p]) is None)
               for p in priorities if p in {"ram", "vram", "energy"}):
            return False
        return priority_values(row) < priority_values(base)

    def result() -> dict:
        def measured_dominates(a: dict, b: dict) -> bool:
            return dominates({**a, "quality_score": a["quality"]}, {**b, "quality_score": b["quality"]})

        def rank(row: dict) -> tuple:
            return (*priority_values(row), row["id"])

        frontier = [row for row in measured if not any(
            measured_dominates(other, row) for other in measured if other is not row
        )]
        frontier.sort(key=rank)
        rankable = [row for row in frontier if priority_metric_value(row, priorities[0], quality_key="quality") != math.inf]
        return {"baseline": base, "proposals": proposals, "excluded_options": excluded_options,
                "pareto_frontier": frontier,
                "recommended_experiment_id": rankable[0]["id"] if rankable else None,
                "recommendation_state": "recommended" if rankable else
                                        "priority_evidence_required" if frontier else "no_verified_frontier",
                "combination_search_truncated": combination_search_truncated,
                "activation_authorized": False}

    def propose(kind: str, spec: dict, proof: dict, components: list[str]) -> None:
        if proof["status"] == "unseen" and len(proposals) < max_proposals:
            proposals.append({"kind": kind, "experiment_id": proof["id"], "components": components,
                              "scheduler_input": {"candidate": candidate, "spec": spec},
                              "execution_authorized": False,
                              "embedding_space_review_required": embedding and any(
                                  key in _EMBEDDING_SPACE_KNOBS and value != recipe.get(key)
                                  for key, value in spec.get("config", {}).items()
                              )})

    if base["status"] != "verified_stable":
        propose("baseline", baseline, base, [])
        return result()

    declared = candidate.get("runtime_supported_parameters", ())
    options = candidate.get("experiment_options", ())
    if (not isinstance(declared, (list, tuple)) or any(type(key) is not str for key in declared)
            or not isinstance(options, (list, tuple)) or len(options) > 64):
        raise ValueError("recipe_tuning_options_invalid")
    supported = set(declared) & (_KNOBS | _CATEGORICAL_KNOBS.keys() | (_EMBEDDING_KNOBS if embedding else frozenset()))
    singles = []
    seen = {base["id"]}
    def option_rank(option: Any) -> float:
        if not isinstance(option, dict):
            return 0
        gain, cost = option.get("expected_gain", 0), option.get("estimated_cost_ms", 1)
        if (type(gain) not in (int, float) or not math.isfinite(gain) or gain < 0
                or type(cost) not in (int, float) or not math.isfinite(cost) or cost <= 0):
            return 0
        return gain / cost

    for option in sorted(options, key=option_rank, reverse=True):
        if not isinstance(option, dict) or not isinstance(option.get("parameters"), dict):
            continue
        requires = option.get("requires", [])
        if (not isinstance(requires, (list, tuple))
                or any(type(name) is not str or not name for name in requires)):
            excluded_options.append({"option_id": option.get("id"), "reason": "invalid_capability_requirements"})
            continue
        missing = {name: capability_status.get(name, "unknown") for name in requires
                   if capability_status.get(name) != "supported"}
        if missing:
            excluded_options.append({"option_id": option.get("id"), "reason": "capability_evidence_required",
                                     "capabilities": missing})
            continue
        overrides = option["parameters"]
        reason = option_compatibility_reason(candidate, overrides, _resolve_experiment_role(candidate, baseline))
        if reason:
            excluded_options.append({"option_id": option.get("id"), "reason": reason})
            continue
        if not overrides or not set(overrides) <= supported or not valid(overrides):
            continue
        spec = spec_for(overrides)
        proof = evidence(spec)
        if proof["id"] in seen:
            continue
        seen.add(proof["id"])
        if proof["status"] == "verified_stable":
            measured.append(proof)
        if proof["status"] == "verified_stable" and improves_baseline(proof):
            singles.append((overrides, proof))
        elif proof["status"] == "unseen":
            propose("single", spec, proof, [])

    singles.sort(key=lambda pair: (*priority_values(pair[1]), pair[1]["id"]))
    # Expand only measured improvements. A successful pair can itself be
    # combined with a disjoint successful change on a later tuning pass.
    # Bound identity lookups even when a catalog declares many independent knobs.
    frontier = list(singles)
    checks = 0
    while frontier:
        next_frontier = []
        for left, a in frontier:
            for right, b in singles:
                if set(left) & set(right):
                    continue
                overrides = {**left, **right}
                if not valid(overrides):
                    continue
                spec = spec_for(overrides)
                identity = canonical_experiment_identity(candidate, spec)
                if identity in seen:
                    continue
                if checks >= 256:
                    combination_search_truncated = True
                    return result()
                seen.add(identity)
                checks += 1
                proof = evidence(spec)
                if proof["status"] == "verified_stable":
                    measured.append(proof)
                    if improves_baseline(proof):
                        next_frontier.append((overrides, proof))
                propose("combined", spec, proof, sorted([a["id"], b["id"]]))
        frontier = sorted(next_frontier, key=lambda pair: (*priority_values(pair[1]), pair[1]["id"]))
    return result()
