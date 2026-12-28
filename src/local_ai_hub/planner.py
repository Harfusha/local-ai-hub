from __future__ import annotations

import math
from collections.abc import Mapping
from typing import Any


_QUALITY_METRICS = {
    "grounded_rate": 1, "schema_pass_rate": 1, "abstention_accuracy": 1,
    "hallucinated_path_rate": -1, "false_positive_rate": -1,
}


def _quality_interval(rate: float, count: int) -> tuple[float, float]:
    """Wilson interval; a noisy point estimate does not warrant extra work."""
    z2 = 1.96 ** 2
    scale = 1 + z2 / count
    center = (rate + z2 / (2 * count)) / scale
    radius = 1.96 * math.sqrt(rate * (1 - rate) / count + z2 / (4 * count * count)) / scale
    return center - radius, center + radius


def demonstrated_quality_advantage(better: Mapping[str, Any], other: Mapping[str, Any]) -> bool:
    """Compare reviewed outcomes on the same corpus, not model names or speed.

    All material quality rates must be no worse and at least one must have
    separated 95% intervals. This conservative ranking is not a new quality
    qualification and never promotes an otherwise ineligible route.
    """
    scope = ("dataset_hash", "suite_version", "task_kind", "purpose", "language", "domain", "modality")
    if any(not better.get(key) or better.get(key) != other.get(key) for key in scope):
        return False
    count = better.get("case_count")
    other_count = other.get("case_count")
    if type(count) is not int or type(other_count) is not int or count < 20 or count != other_count:
        return False
    preferred_metrics = better.get("quality_metrics")
    baseline_metrics = other.get("quality_metrics")
    if not isinstance(preferred_metrics, Mapping) or not isinstance(baseline_metrics, Mapping):
        return False
    improvement = False
    for key, direction in _QUALITY_METRICS.items():
        preferred = preferred_metrics.get(key)
        baseline = baseline_metrics.get(key)
        if (not isinstance(preferred, (int, float)) or type(preferred) not in (int, float)
                or not isinstance(baseline, (int, float)) or type(baseline) not in (int, float)
                or not math.isfinite(preferred) or not math.isfinite(baseline)
                or not 0 <= preferred <= 1 or not 0 <= baseline <= 1):
            return False
        if direction * (preferred - baseline) < 0:
            return False
        preferred_interval = _quality_interval(preferred, count)
        baseline_interval = _quality_interval(baseline, count)
        improvement = improvement or (preferred_interval[0] > baseline_interval[1] if direction > 0
                                      else preferred_interval[1] < baseline_interval[0])
    return improvement


def rank_qualified_routes(routes: list[Mapping[str, Any]], preference: str = "adaptive") -> list[Mapping[str, Any]]:
    """Rank already admitted complete executions without expanding eligibility."""
    def ranking(row: Mapping[str, Any]) -> tuple[bool, float, str, str]:
        # Quality evidence changes ordering only; it never removes a route.
        dominated = preference == "quality" and any(
            other is not row and demonstrated_quality_advantage(other, row) for other in routes
        )
        latency = _positive_latency(row.get("p95_total_ms"))
        return dominated, latency, str(row.get("model", "")), str(row.get("qualification_id", ""))

    return sorted(routes, key=ranking)


def _positive_latency(value: Any) -> float:
    if type(value) not in (int, float):
        return float("inf")
    try:
        latency = float(value)
    except OverflowError:
        return float("inf")
    return latency if math.isfinite(latency) and latency > 0 else float("inf")


def _safe_float(val: Any, default: float, min_val: float = 0.0, max_val: float = 1.0) -> float:
    if val is None or isinstance(val, bool):
        return default
    try:
        f = float(val)
        if not math.isfinite(f):
            return default
        return max(min_val, min(max_val, f))
    except (ValueError, TypeError, OverflowError):
        return default


def _safe_int(val: Any, default: int, min_val: int = 0) -> int:
    if val is None or isinstance(val, bool):
        return default
    try:
        i = int(val)
        return max(min_val, i)
    except (ValueError, TypeError, OverflowError):
        return default


class AdaptivePlanner:
    """Select local pipeline stages from task complexity and risk."""

    def __init__(self, config: dict[str, Any] | None = None):
        cfg = config.get("execution_planner", {}) if isinstance(config, dict) else {}
        if not isinstance(cfg, dict):
            cfg = {}
        self.critic_risk_score = _safe_int(cfg.get("critic_risk_score"), 4)
        self.worker_min_complexity_score = _safe_int(cfg.get("worker_min_complexity_score"), 2, min_val=1)
        self.graph_weight = _safe_float(cfg.get("graph_weight"), 0.65)
        self.evidence_weight_per_item = _safe_float(cfg.get("evidence_weight_per_item"), 0.045, 0.0, 10.0)
        self.max_evidence_confidence = _safe_float(cfg.get("max_evidence_confidence"), 0.35)

    def is_heavy(self, route: dict[str, Any] | None) -> bool:
        if not isinstance(route, dict):
            return False
        return route.get("complexity") == "heavy" or _safe_int(route.get("complexity_score"), 0) >= 3

    def _confidence(self, graph: dict[str, Any] | None, evidence_count: int) -> tuple[float, dict[str, float]]:
        if isinstance(graph, dict):
            raw_conf = graph.get("confidence")
            if raw_conf is None or isinstance(raw_conf, bool):
                graph_conf = 0.0
            else:
                try:
                    f = float(raw_conf)
                    graph_conf = max(0.0, min(1.0, f)) if math.isfinite(f) else 0.0
                except (ValueError, TypeError, OverflowError):
                    graph_conf = 0.0
        else:
            graph_conf = 0.0

        ev_count = _safe_int(evidence_count, 0)
        evidence_conf = min(self.max_evidence_confidence, ev_count * self.evidence_weight_per_item)
        confidence = min(0.99, max(0.0, graph_conf * self.graph_weight + evidence_conf))
        return confidence, {
            "graph": round(graph_conf, 4),
            "evidence": round(evidence_conf, 4),
        }

    def plan(
        self,
        route: dict[str, Any] | None,
        risk: int,
        graph: dict[str, Any] | None,
        evidence_count: int,
        mode: str = "adaptive",
    ) -> dict[str, Any]:
        route_dict = route if isinstance(route, dict) else {}
        mode_str = str(mode or "adaptive").strip().lower()
        risk_int = _safe_int(risk, 0)

        confidence, components = self._confidence(graph, evidence_count)
        heavy = self.is_heavy(route_dict)
        task_type = str(route_dict.get("task_type") or "general").strip().lower()
        semantic_required = bool(route_dict.get("semantic_required", False))

        exact_complete = route_dict.get("exact_complete") is True and not semantic_required
        if exact_complete:
            return {"confidence": round(confidence, 4), "confidence_components": components,
                    "explorer": False, "worker": False, "critic": False,
                    "reason": "exact-requested-output-satisfied", "coverage_complete": True}
        # Evidence quantity is diagnostic only. It never certifies that a
        # semantic output is complete, and fast mode cannot lower task demands.
        medium = _safe_int(route_dict.get("complexity_score"), 0) >= self.worker_min_complexity_score
        needs_worker = heavy or medium or risk_int >= self.critic_risk_score
        # Complex work receives a preparation pass, not an automatic second opinion.
        return {"confidence": round(confidence, 4), "confidence_components": components,
                "explorer": True, "worker": needs_worker, "critic": False,
                "preparation": needs_worker,
                "reason": "heavy-or-high-risk" if needs_worker else "bounded-semantic-pass",
                "coverage_complete": False, "preference": mode_str,
                "task_type": task_type}
