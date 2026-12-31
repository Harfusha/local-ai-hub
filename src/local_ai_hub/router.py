from __future__ import annotations

import math
from typing import Any, TypeGuard

from .model_retirement import is_retired_model_on_host
from .model_tiers import MAX_MODEL_ID, MODEL_OVERRIDE_ROLE_KEYS, max_model_route_ready, qualified_max_fallback


def benchmark_models(config: dict[str, Any]) -> list[str]:
    """Resolve the same distinct foreground identities for budgeting and dispatch."""
    router = ModelRouter(config)
    roles = ("primary",) if router.model_for_role("primary") else ("fast_code", "heavy_code", "reasoning", "general")
    return list(dict.fromkeys(model for role in roles if (model := router.model_for_role(role))))


def _safe_int(val: Any, default: int = 0) -> int:
    if val is None or isinstance(val, bool):
        return default
    try:
        if isinstance(val, float) and not math.isfinite(val):
            return default
        return int(val)
    except (ValueError, TypeError, OverflowError):
        return default


DEFAULT_COMPLEX_TERMS = {
    "architecture", "architect", "concurrency", "race condition", "deadlock", "security",
    "migration", "refactor", "performance", "distributed", "transaction", "rollback",
    "multi-thread", "multithread", "async", "root cause", "cross-file", "multi-file",
    "breaking change", "public API contract", "database schema", "protocol",
}
DEFAULT_REASON_TERMS = {
    "why", "reason", "analyze", "analyse", "tradeoff", "trade-off", "root cause",
    "explain", "design", "architecture", "debug", "diagnose", "hypothesis",
}
DEFAULT_CODE_TERMS = {
    "code", "function", "class", "method", "diff", "patch", "test", "bug", "compile",
    "php", "python", "javascript", "typescript", "java", "c#", "rust", "golang", "sql",
    "api", "repository", "repo", "refactor", "implementation",
}
DEFAULT_REVIEW_TERMS = {"review", "audit", "inspect", "critique", "second opinion", "check this"}
DEFAULT_SEMANTIC_TERMS = {
    "explore", "exploring", "understand", "explain", "summarize", "summarise",
    "compare", "brainstorm", "propose", "suggest", "alternative", "counterargument",
    "prozkoumej", "prozkoumat", "vysvětli", "vysvetli", "shrň", "srovnej",
    "druhý názor", "druhy nazor", "zamysli",
}


def review_diff_complexity(
    args: dict[str, Any] | None, det_diff: dict[str, Any] | None, diff: dict[str, Any] | None
) -> str:
    """Escalate substantial or high-risk diff reviews to the heavy model tier."""
    args_dict = args if isinstance(args, dict) else {}
    det_dict = det_diff if isinstance(det_diff, dict) else {}
    diff_dict = diff if isinstance(diff, dict) else {}

    complexity = str(args_dict.get("complexity", "auto"))
    if complexity == "heavy":
        return "heavy"
    # An explicit fast preference is not a quality or risk downgrade.
    # Inspect the actual change before deciding that a short review is easy.

    risk = det_dict.get("risk", {})
    risk = risk if isinstance(risk, dict) else {}
    risk_score = _safe_int(risk.get("score") or det_dict.get("risk_score"), 0)
    risk_level = str(risk.get("level") or det_dict.get("risk_level") or "").lower()
    changed_files = diff_dict.get("changed_files")
    changed_file_count = len(changed_files) if isinstance(changed_files, list) else 0
    estimated_tokens = _safe_int(diff_dict.get("estimated_tokens"), 0)
    if (
        risk_level in {"high", "critical"}
        or risk_score >= 60
        or changed_file_count >= 6
        or estimated_tokens >= 3000
    ):
        return "heavy"
    return "fast" if complexity == "fast" else "auto"


def foreground_route_role(route: dict[str, Any]) -> str:
    """Resolve the selected role independently of reasoning depth."""
    if route.get("model_tier") == "max":
        return "max"
    if route.get("fallback_used") is True:
        return "heavy_code"
    task_type = route.get("task_type", "general")
    advisory_role = route.get("advisory_execution_role")
    if isinstance(advisory_role, str) and advisory_role in {"fast_code", "heavy_code", "reasoning", "general"}:
        return advisory_role
    resident_role = route.get("resident_execution_role")
    if isinstance(resident_role, str) and resident_role in {"fast_code", "heavy_code", "reasoning", "general"}:
        return resident_role
    advice = route.get("laya_model_route")
    if advice == "fast":
        return "fast_code"
    if advice == "generic":
        return "general"
    if advice == "smart":
        return "reasoning" if task_type == "reasoning" else "heavy_code"
    if not isinstance(task_type, str):
        return "general"
    return {"code": "fast_code", "review": "heavy_code", "reasoning": "reasoning"}.get(task_type, "general")


class ModelRouter:
    def __init__(self, config: dict[str, Any] | None = None):
        cfg = config if isinstance(config, dict) else {}
        self.config = cfg
        models_cfg = cfg.get("models")
        if isinstance(models_cfg, dict):
            self.models = dict(models_cfg)
        else:
            self.models = {}
        self.routing = cfg.get("routing", {}) if isinstance(cfg.get("routing"), dict) else {}
        self.complex_terms = set(self.routing.get("complex_terms", DEFAULT_COMPLEX_TERMS))
        self.reason_terms = set(self.routing.get("reason_terms", DEFAULT_REASON_TERMS))
        self.code_terms = set(self.routing.get("code_terms", DEFAULT_CODE_TERMS))
        self.review_terms = set(self.routing.get("review_terms", DEFAULT_REVIEW_TERMS))
        self.semantic_terms = set(self.routing.get("semantic_terms", DEFAULT_SEMANTIC_TERMS))

    def is_complex_term(self, term: str) -> bool:
        return str(term or "").strip().lower() in self.complex_terms

    def is_semantic_term(self, term: str) -> bool:
        return str(term or "").strip().lower() in self.semantic_terms

    def model_for_role(self, role: str) -> str:
        clean_role = str(role or "").strip().lower()
        def valid(model: object) -> TypeGuard[str]:
            return (isinstance(model, str) and bool(model) and model == model.strip()
                    and "\x00" not in model and not is_retired_model_on_host(model))

        model = self.models.get(clean_role)
        if model == MAX_MODEL_ID and not max_model_route_ready(self.config):
            return ""
        if clean_role == "max":
            return model if valid(model) and model == MAX_MODEL_ID \
                and max_model_route_ready(self.config) else ""
        if valid(model):
            return model
        if clean_role in {"fast_code", "heavy_code", "reasoning", "general", "opencode"}:
            primary = self.models.get("primary")
            if valid(primary):
                return primary
            # A single configured foreground identity is unambiguous. Never
            # choose among different models by a hardcoded role priority.
            candidates = {model for role in ("fast_code", "general", "heavy_code", "reasoning", "opencode")
                          if valid(model := self.models.get(role))}
            if len(candidates) == 1:
                return candidates.pop()
        return ""

    def complexity_score(self, task: str, context: str = "") -> int:
        task_str = str(task or "").replace("\x00", "")
        ctx_str = str(context or "").replace("\x00", "")
        text = f"{task_str}\n{ctx_str}".lower()
        return sum(1 for term in self.complex_terms if term in text)

    def classify(self, task: str, context: str = "", task_type: str = "auto", complexity: str = "auto") -> dict[str, Any]:
        task_str = str(task or "").replace("\x00", "")
        ctx_str = str(context or "").replace("\x00", "")
        text = f"{task_str}\n{ctx_str}".lower()
        task_text = task_str.lower()
        t_type = str(task_type or "auto").strip().lower()
        # Source text is data for bounded classification/extraction, not an
        # instruction to escalate when it happens to contain risk terms.
        score = self.complexity_score(task_str, "" if t_type in {"classify", "extract"} else ctx_str)
        c_type = str(complexity or "auto").strip().lower()
        semantic_request = (
            t_type in {"general", "reasoning", "review"}
            or any(term in task_text for term in self.semantic_terms | self.reason_terms | self.review_terms)
        )

        if t_type == "auto":
            if any(term in task_text for term in self.review_terms):
                t_type = "review"
            elif any(term in task_text for term in self.semantic_terms | self.reason_terms):
                t_type = "reasoning"
            elif any(term in text for term in self.code_terms):
                t_type = "code"
            else:
                t_type = "general"

        heavy_key = "review_heavy_min_score" if t_type == "review" else "heavy_min_score"
        heavy_threshold = _safe_int(self.routing.get(heavy_key, self.routing.get("heavy_min_score", 5)), 5)
        if c_type == "heavy":
            score = max(score, heavy_threshold)
        # fast is a latency preference, never an exemption from detected
        # reasoning depth, connected evidence or risk.
        heavy = score >= heavy_threshold
        if t_type in {"code", "review"}:
            # Keep task identity stable as the reasoning budget changes.
            role = "heavy_code" if t_type == "review" else "fast_code"
            model = self.model_for_role(role)
            if not model:
                model = self.model_for_role("fast_code" if role == "heavy_code" else "heavy_code")
        elif t_type == "reasoning":
            # Reasoning identity is independent of the requested depth.
            model = self.model_for_role("reasoning")
            if not model:
                model = self.model_for_role("heavy_code")
        else:
            model = self.model_for_role("general")
        model_tier = "heavy" if heavy else "fast"
        model_tier_reason = "Existing fast/heavy role routing; Max tier disabled by default."
        fallback_used = False
        heavy_thresholds = (
            _safe_int(self.routing.get("heavy_min_score"), 5),
            _safe_int(self.routing.get("review_heavy_min_score"), 5),
        )
        max_min_score = _safe_int(self.routing.get("max_min_score"), max(heavy_thresholds) + 1)
        if self.routing.get("max_tier_enabled") is True and score >= max_min_score:
            max_model = self.model_for_role("max")
            if max_model:
                model = max_model
                model_tier = "max"
                model_tier_reason = (
                    f"Max selected: score {score} meets configured threshold {max_min_score}; "
                    "exact qualified Magnitude identity and quality receipt are present."
                )
            else:
                fallback_model = self.model_for_role("heavy_code")
                fallback_evidence = qualified_max_fallback(fallback_model)
                if fallback_evidence:
                    model = fallback_model
                    model_tier = "heavy"
                    fallback_used = True
                    model_tier_reason = f"Max route unavailable; qualified Heavy fallback selected. {fallback_evidence}."
                else:
                    model = ""
                    model_tier = "max"
                    model_tier_reason = (
                        "Max route unavailable and no qualified Heavy fallback is configured; "
                        "request was not routed to an unqualified model."
                    )
        elif self.routing.get("max_tier_enabled") is True:
            model_tier_reason = (
                f"Max tier enabled but score {score} is below configured threshold {max_min_score}; "
                f"selected {model_tier} role."
            )
        # Role resolution already falls back to primary when the role is
        # unconfigured. Preserve an explicit role choice from the effective
        # configuration; task depth only changes execution strategy.

        return {
            "task_type": t_type,
            "complexity_score": score,
            "input_chars": len(task_str) + len(ctx_str),
            "exceeds_fast_context_limit": len(task_str) + len(ctx_str) > _safe_int(
                self.routing.get("max_fast_context_chars"), 90000
            ),
            "complexity": "heavy" if heavy else "fast",
            "model": model,
            "model_tier": model_tier,
            "model_tier_reason": model_tier_reason,
            "fallback_used": fallback_used,
            "semantic_required": semantic_request,
            "requested_complexity": c_type,
        }

    def apply_model_override(self, route: dict[str, Any] | None, requested_model: str = "") -> dict[str, Any]:
        route_dict = dict(route) if isinstance(route, dict) else {}
        requested = str(requested_model or "").replace("\x00", "").strip()
        if not requested:
            return route_dict
        configured = {
            role: model
            for role in MODEL_OVERRIDE_ROLE_KEYS
            if isinstance(model := self.models.get(role), str) and model and model == model.strip()
            and "\x00" not in model and not is_retired_model_on_host(model)
            and (model != MAX_MODEL_ID or max_model_route_ready(self.config))
        }
        if requested not in configured.values():
            raise ValueError("model override must match a configured text model")

        result = dict(route_dict)
        result["original_model"] = route_dict.get("model")
        result["model"] = requested
        result["model_override"] = True
        if requested == MAX_MODEL_ID:
            result["model_tier"] = "max"
            result["model_tier_reason"] = "Explicit OpenCode model selection; Max identity and qualification receipt matched."
        return result
