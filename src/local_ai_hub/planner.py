from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field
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
    counts = [row.get("case_count") for row in (better, other)]
    if any(type(count) is not int or count < 20 for count in counts) or counts[0] != counts[1]:
        return False
    metrics = [row.get("quality_metrics") for row in (better, other)]
    if any(not isinstance(value, Mapping) for value in metrics):
        return False
    improvement = False
    for key, direction in _QUALITY_METRICS.items():
        values = [value.get(key) for value in metrics]
        if any(type(value) not in (int, float) or not math.isfinite(value) or not 0 <= value <= 1
               for value in values):
            return False
        preferred, baseline = values
        if direction * (preferred - baseline) < 0:
            return False
        preferred_interval = _quality_interval(preferred, counts[0])
        baseline_interval = _quality_interval(baseline, counts[1])
        improvement = improvement or (preferred_interval[0] > baseline_interval[1] if direction > 0
                                      else preferred_interval[1] < baseline_interval[0])
    return improvement


def rank_qualified_routes(routes: list[Mapping[str, Any]], preference: str = "adaptive") -> list[Mapping[str, Any]]:
    """Rank already admitted complete executions without expanding eligibility."""
    candidates = list(routes)
    if preference == "quality":
        candidates = [row for row in candidates if not any(
            other is not row and demonstrated_quality_advantage(other, row) for other in routes
        )]
    return sorted(candidates, key=lambda row: (float(row.get("p95_total_ms", float("inf"))),
                                                str(row.get("model", "")), str(row.get("qualification_id", ""))))


@dataclass(frozen=True)
class TaskDescriptor:
    """Output and competence requirements, separate from cost and authority."""

    action: str
    task_kind: str
    purpose: str
    language: str = "en"
    domain: str = "general"
    modality: str = "text"
    requested_output: str = "answer"
    coverage_required: str = "complete_requested_scope"
    semantic_required: bool = True


@dataclass(frozen=True)
class StrategyDecision:
    action: str
    task_kind: str
    strategy: str
    generation_id: str
    eligible: bool
    reason: str
    result_kind: str
    route: dict[str, Any] | None = None
    selected_stages: tuple[str, ...] = ()
    skipped_stages: tuple[str, ...] = ()
    coverage: dict[str, Any] = field(default_factory=dict)
    resource_admission: str = "pending_scheduler"
    remaining_budget: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def generation_task(source: str, route: Mapping[str, Any] | None = None) -> TaskDescriptor:
    """Describe an existing inference boundary without granting a capability."""
    route = route or {}
    prefix = source.replace("-", "_").split(":", 1)[0]
    action = "local_ai_task." + prefix
    kind, domain = "semantic_analysis", "general"
    if prefix == "delegate":
        delegated_kind = str(route.get("task_type") or source.partition(":")[2])
        if delegated_kind == "review":
            action, kind, domain = "local_ai_task.review", "repository_review", "code"
        elif delegated_kind == "code":
            kind, domain = "code_generation", "code"
        elif delegated_kind == "reasoning":
            action = "local_ai_task.reason"
    elif prefix in {"pipeline", "solve", "repo"}:
        action, kind, domain = "local_ai_repo.solve", "cross_file_design", "code"
    elif prefix == "preprocess":
        action, kind, domain = "preprocess.file_card", "preprocess", "code"
    elif prefix in {"review", "review_diff"}:
        kind, domain = "repository_review", "code"
    elif prefix in {"complete_code", "scaffold", "speculative_draft", "generate_tests", "code"}:
        kind, domain = "code_generation", "code"
    elif prefix in {"compress", "vision", "automation", "transcription"}:
        kind = prefix
    elif prefix in {"laya", "laya_advice"}:
        action, kind = "local_ai_coord.laya_decision", "laya_advice"
    purpose = "file_card" if kind == "preprocess" else action
    return TaskDescriptor(
        action=action, task_kind=str(route.get("task_kind") or kind),
        purpose=str(route.get("purpose") or purpose),
        language=str(route.get("language") or "en"),
        domain=str(route.get("domain") or domain),
        modality=str(route.get("modality") or ("vision" if kind == "vision" else "text")),
    )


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
    """Cheap deterministic execution-DAG planner.

    The planner intentionally runs before local LLM inference. It estimates whether
    deterministic graph/retrieval evidence is already sufficient, then enables only
    the minimum expensive stages required by complexity, risk and confidence.
    """

    def __init__(self, config: dict[str, Any] | None = None):
        self.config = config if isinstance(config, dict) else {}
        cfg = config.get("execution_planner", {}) if isinstance(config, dict) else {}
        if not isinstance(cfg, dict):
            cfg = {}
        self.enabled = bool(cfg.get("enabled", True))
        self.direct_confidence = _safe_float(cfg.get("direct_confidence"), 0.93)
        self.worker_below = _safe_float(cfg.get("worker_below_confidence"), 0.78)
        self.critic_below = _safe_float(cfg.get("critic_below_confidence"), 0.68)
        self.critic_risk_score = _safe_int(cfg.get("critic_risk_score"), 4)
        self.graph_weight = _safe_float(cfg.get("graph_weight"), 0.65)
        self.evidence_weight_per_item = _safe_float(cfg.get("evidence_weight_per_item"), 0.045, 0.0, 10.0)
        self.max_evidence_confidence = _safe_float(cfg.get("max_evidence_confidence"), 0.35)

    def decide(self, task: TaskDescriptor, *, manifest: Mapping[str, Any],
               input_tokens: int, output_tokens: int, model: str = "",
               exact_complete: bool = False, preference: str = "adaptive",
               budget: Any = None, envelope: Mapping[str, Any] | None = None) -> StrategyDecision:
        """Choose one qualified complete recipe; never infer quality from size."""
        from .model_capability_matrix import select_task_route

        generation = str(manifest.get("generation_id", "unknown"))
        remaining = budget.snapshot() if budget is not None else {}
        if exact_complete and not task.semantic_required:
            return StrategyDecision(task.action, task.task_kind, "exact", generation, True,
                                    "requested_output_satisfied", "answer", selected_stages=("exact",),
                                    coverage={"complete": True, "requirement": task.coverage_required},
                                    resource_admission="not_required", remaining_budget=remaining)
        maximum_ms = budget.deadline.remaining_seconds * 1000 if budget is not None else None
        route = select_task_route(
            manifest, task.task_kind, purpose=task.purpose, language=task.language,
            domain=task.domain, modality=task.modality, input_tokens=input_tokens,
            output_tokens=output_tokens, variant=model, max_total_ms=maximum_ms,
            preference=preference,
            **{name: (envelope or {}).get(name, 0) for name in
               ("label_count", "field_count", "image_count", "audio_seconds")},
        )
        if route is None:
            return StrategyDecision(task.action, task.task_kind, "evidence_handoff", generation,
                                    False, "no_qualified_route_within_envelope", "partial_evidence",
                                    skipped_stages=("inference",), coverage={"complete": False,
                                    "unresolved": [task.requested_output]}, remaining_budget=remaining)
        # A tested quality advantage is required before adding another pass.
        # The existing route table is already ordered by measured feasible cost.
        # Preferences never turn a single qualified pass into mandatory scouting
        # or an unqualified critic. Independent assessment is a distinct action.
        strategy = "bounded_specialist" if task.task_kind in {"classify", "extract", "summarize", "compress", "preprocess"} else "direct_qualified"
        return StrategyDecision(task.action, task.task_kind, strategy, generation, True,
                                "qualified_and_measured", "advisory_answer", route=route,
                                selected_stages=("inference",), skipped_stages=("unnecessary_scout", "unqualified_critic"),
                                coverage={"complete": False, "requirement": task.coverage_required},
                                remaining_budget=remaining)

    def is_enabled(self) -> bool:
        return self.enabled

    def is_heavy(self, route: dict[str, Any] | None) -> bool:
        if not isinstance(route, dict):
            return False
        return route.get("complexity") == "heavy" or _safe_int(route.get("complexity_score"), 0) >= 3

    def should_use_critic(self, risk: int, task_type: str = "") -> bool:
        return _safe_int(risk, 0) >= self.critic_risk_score or str(task_type or "").strip().lower() == "review"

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

        # Preserve the candidate's semantic-first behavior while retaining the
        # profile PR's explicit quality and disabled-planner contracts.
        if semantic_required and mode_str != "quality":
            advanced = heavy or risk_int >= self.critic_risk_score
            return {
                "confidence": round(confidence, 4),
                "confidence_components": components,
                "explorer": not advanced,
                "worker": advanced,
                "critic": bool(task_type == "review" and advanced),
                "reason": "direct-qualified-heavy" if advanced else "bounded-semantic-pass",
            }

        if not self.enabled:
            return {
                "confidence": round(confidence, 4),
                "confidence_components": components,
                "explorer": True,
                "worker": heavy,
                "critic": risk_int >= self.critic_risk_score or task_type == "review",
                "reason": "planner-disabled-default",
            }

        if mode_str == "quality":
            needs_worker = heavy or risk_int >= self.critic_risk_score
            needs_critic = task_type == "review" and needs_worker
            return {
                "confidence": round(confidence, 4),
                "confidence_components": components,
                "explorer": not needs_worker,
                "worker": needs_worker,
                "critic": needs_critic,
                "reason": "quality-qualified-heavy" if needs_worker else "quality-bounded",
            }

        # Evidence quantity is diagnostic only. It never certifies that a
        # semantic output is complete, and fast mode cannot lower task demands.
        needs_worker = heavy or risk_int >= self.critic_risk_score
        return {"confidence": round(confidence, 4), "confidence_components": components,
                "explorer": not needs_worker, "worker": needs_worker, "critic": False,
                "reason": "direct-qualified-heavy" if needs_worker else "bounded-semantic-pass",
                "coverage_complete": False, "preference": mode_str,
                "task_type": task_type}
