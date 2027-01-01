from __future__ import annotations

from .json_utils import dumps as json_dumps

import copy
import logging
import math
import re
from typing import Any

from . import __version__
from .cache import SQLiteCache, SingleFlightCache, TieredCache, stable_hash
from .execution_admission import request_budgeted
from .request_budget import current_execution_budget
from .monotonic_deadline import DeadlineExceededError, MonotonicDeadline, current_deadline, deadline_scope
from .planner import AdaptivePlanner
from .scheduler import shared_admission_rejection
from .budget import estimate_tokens
from .task_products import TaskProductStore, lookup_named_gaps, publish_named_source_products
from .prompt_contracts import MODEL_SUBSTITUTION_CONTRACT_VERSION, TASK_PREPARATION_SYSTEM
from .state_paths import configured_state_dir

logger = logging.getLogger(__name__)

_UNCERTAIN_OUTCOME_FLAGS = ("outcome_unknown", "cleanup_unconfirmed", "in_progress", "_lah_partial_response")
_OUTCOME_RECOVERY_FIELDS = (
    "model", "scheduler_job_id", "scheduler_state", "job_id", "operation_id", "request_id",
    "state", "status", "retry_after_seconds", "poll_after_seconds",
)



def _decision_evidence_ids(evidence: Any) -> list[str]:
    """Collect ordered unique references, without altering evidence/product rows."""
    ids: list[str] = []
    seen: set[str] = set()
    for item in evidence if isinstance(evidence, (list, tuple)) else ():
        evidence_id = item.get("evidence_id") if isinstance(item, dict) else None
        if not isinstance(evidence_id, str) or not evidence_id or evidence_id in seen:
            continue
        seen.add(evidence_id)
        ids.append(evidence_id)
        if len(ids) == 64:
            break
    return ids


def _uncertain_outcome(result: Any) -> bool:
    return isinstance(result, dict) and any(result.get(key) for key in _UNCERTAIN_OUTCOME_FLAGS)


def _incomplete_stage_output(result: Any) -> bool:
    return isinstance(result, dict) and (
        result.get("partial") is True or result.get("incomplete") is True
        or result.get("complete") is False or result.get("output_truncated") is True
        or result.get("stop_reason") == "length"
        or result.get("final_response_produced") is False
        or result.get("final_response_status") in ("empty", "truncated", "incomplete")
    )


def _cancelled_outcome(result: Any) -> bool:
    return isinstance(result, dict) and (result.get("cancelled") is True or result.get("preempted") is True)


def _tool_format_unavailable(result: Any) -> bool:
    """Only retry a rejected tool format without tools."""
    if not isinstance(result, dict) or _uncertain_outcome(result) or _cancelled_outcome(result):
        return False
    from .tool_agent import tool_format_unavailable
    return tool_format_unavailable(result)


def _outcome_recovery_metadata(*results: Any) -> dict[str, Any]:
    """Keep recovery handles and unresolved lifetime even when a caller stops waiting."""
    values = [value for value in results if isinstance(value, dict)]
    metadata = {key: value[key] for value in values for key in _UNCERTAIN_OUTCOME_FLAGS if value.get(key)}
    metadata.update({key: value[key] for value in values for key in _OUTCOME_RECOVERY_FIELDS if key in value})
    if any(_uncertain_outcome(value) or isinstance(value.get("terminal"), bool) for value in values):
        metadata.update(
            terminal=not any(value.get("in_progress") or value.get("terminal") is False for value in values),
            retryable=False,
        )
    return metadata


def _safe_int(val: Any, default: int, min_val: int | None = None, max_val: int | None = None) -> int:
    if val is None or isinstance(val, bool):
        return default
    try:
        if isinstance(val, float) and not math.isfinite(val):
            return default
        res = int(val)
    except (ValueError, TypeError, OverflowError):
        return default
    if min_val is not None and res < min_val:
        return min_val
    if max_val is not None and res > max_val:
        return max_val
    return res


def _safe_float(val: Any, default: float, min_val: float | None = None, max_val: float | None = None) -> float:
    if isinstance(val, bool) or val is None:
        return default
    try:
        res = float(val)
        if not math.isfinite(res):
            return default
    except (ValueError, TypeError, OverflowError):
        return default
    if min_val is not None and res < min_val:
        return min_val
    if max_val is not None and res > max_val:
        return max_val
    return res


def _is_repetition_loop(response: Any) -> bool:
    return isinstance(response, dict) and bool(
        response.get("repetition_loop_detected") or response.get("_lah_repetition_loop_detected")
    )


def _repetition_loop_failure(response: dict[str, Any], *, stage: str, mode: str) -> dict[str, Any]:
    return {
        "success": False,
        "error": str(response.get("error") or "local reasoning stopped after repetitive model output"),
        "model": response.get("model"),
        "terminal": True,
        "retryable": False,
        "repetition_loop_detected": True,
        "pipeline": {"mode": mode, "degraded": True, "failed_stage": stage},
}


def _stage_tool_evidence(stage: dict[str, Any]) -> dict[str, Any] | None:
    """Project observed dispatches, preserving missing and reused evidence."""
    agent = stage.get("tool_agent")
    counts = agent.get("tool_evidence") if isinstance(agent, dict) else None
    keys = ("attempted", "completed", "failed", "unknown")
    if not isinstance(counts, dict) or any(type(counts.get(k)) is not int or counts[k] < 0 for k in keys):
        return None
    if counts["attempted"] != sum(counts[k] for k in keys[1:]):
        return None
    cache = stage.get("tool_agent_cache")
    flags = [stage.get("stage_cache_hit"), stage.get("stage_coalesced")]
    flags.extend([cache.get("hit"), cache.get("coalesced")] if isinstance(cache, dict) else [None, None])
    if flags[1] is True or flags[3] is True:
        reuse = "coalesced"
    elif flags[0] is True or flags[2] is True:
        reuse = "cached"
    else:
        reuse = "fresh" if all(flag is False for flag in flags) else "unknown"
    return {"counts": {key: counts[key] for key in keys}, "reuse": reuse}


class LocalAgentPipeline:
    """Bounded repository preparation followed by an eligible semantic recipe.

    Exact products may be reused; tool loops retain their request-specific state.
    Profile names and confidence scores do not establish semantic completion.
    """

    def __init__(self, config: dict[str, Any], services: Any, token_router: Any, tool_agent: Any | None = None):
        self.config = config if isinstance(config, dict) else {}
        self.services = services
        self.token_router = token_router
        self.tool_agent = tool_agent
        self.planner = AdaptivePlanner(self.config)
        cfg = self.config.get("local_pipeline", {}) if isinstance(self.config.get("local_pipeline"), dict) else {}
        self.enabled = bool(cfg.get("enabled", True))
        self.default_mode = str(cfg.get("default_mode", "adaptive"))
        self.critic_risk_score = _safe_int(cfg.get("critic_min_risk_score"), 4)
        self.critic_min_complexity_score = _safe_int(cfg.get("critic_min_complexity_score"), 3)
        self.worker_complexity_score = _safe_int(cfg.get("worker_min_complexity_score"), 2)
        self.max_explorer_tokens = _safe_int(cfg.get("explorer_max_tokens"), 650, min_val=1)
        self.max_worker_tokens = _safe_int(cfg.get("worker_max_tokens"), 32768, min_val=1)
        self.max_critic_tokens = _safe_int(cfg.get("critic_max_tokens"), 750, min_val=1)
        # A second pass is optional even on capable hardware.
        self.same_model_worker_passes = max(1, _safe_int(cfg.get("same_model_worker_passes"), 1))
        self.second_pass_min_complexity_score = _safe_int(cfg.get("second_pass_min_complexity_score"), 2)
        self.explorer_skip_worker_confidence = _safe_float(cfg.get("explorer_skip_worker_confidence"), 0.90, min_val=0.0, max_val=1.0)
        self.direct_smart_enabled = bool(cfg.get("direct_smart_enabled", "direct_smart_complexity_score" in cfg or "direct_smart_risk_score" in cfg))
        self.direct_smart_complexity_score = _safe_int(cfg.get("direct_smart_complexity_score"), 99)
        self.direct_smart_risk_score = _safe_int(cfg.get("direct_smart_risk_score"), 99)
        # Only an explicit pipeline limit may shorten the actual answer.
        # MCP response projection has its own independent display budget.
        self.max_final_chars = max(0, _safe_int(cfg.get("max_final_chars"), 0))
        self.refine_runs = 0
        self.execution_policy_fp = stable_hash({
            "model_execution": self.config.get("model_execution", {}) if isinstance(self.config.get("model_execution"), dict) else {},
            "model_substitution_contract": MODEL_SUBSTITUTION_CONTRACT_VERSION,
            "stage_output_policy": 2,
            "stage_output_limits": [self.max_explorer_tokens, self.max_worker_tokens, self.max_critic_tokens],
        })
        state_dir = configured_state_dir(self.config)
        l2 = SQLiteCache(state_dir / "cache.sqlite", "pipeline-stage", _safe_int(cfg.get("ttl_seconds"), 604800), _safe_int(cfg.get("max_entries"), 12000))
        resilience_cfg = self.config.get("resilience", {}) if isinstance(self.config.get("resilience"), dict) else {}
        wait_timeout = _safe_float(resilience_cfg.get("singleflight_wait_timeout_seconds"), 45.0)
        self.cache = SingleFlightCache(TieredCache(l2, _safe_int(cfg.get("l1_entries"), 256), _safe_int(cfg.get("l1_ttl_seconds"), 1800)), wait_timeout_seconds=wait_timeout)
        self.task_products = (TaskProductStore(services.artifacts, self.cache.cache)
                              if callable(getattr(getattr(services, "artifacts", None), "put", None)) else None)
        self.runs = 0
        self.critic_runs = 0
        self.worker_runs = 0

    def _stage(self, key_payload: dict[str, Any], compute: Any) -> dict[str, Any]:
        from .client import CURRENT_REQUEST_CANCEL_EVENT
        cancel_event = CURRENT_REQUEST_CANCEL_EVENT.get()
        deadline = current_deadline()
        stage = str(key_payload.get("role") or "pipeline stage")
        if deadline is not None:
            deadline.check(stage)
        model_stage = stage in {"explorer", "worker", "worker-refine", "critic"}
        key = stable_hash({**key_payload, "model_output_contract": 1} if model_stage else key_payload)
        def _wrapped_compute() -> dict[str, Any]:
            if deadline is not None:
                deadline.check(stage)
            res = compute()
            if (model_stage and isinstance(res, dict) and res.get("success") is True
                    and isinstance(res.get("text"), str) and not _uncertain_outcome(res)
                    and not _incomplete_stage_output(res)):
                from .tool_agent import ToolAwareLocalAgent

                invalid = ToolAwareLocalAgent._invalid_json_answer(res["text"], stage, str(res.get("model") or ""))
                if invalid is not None:
                    res = invalid
            uncertain = _uncertain_outcome(res)
            if deadline is not None and not uncertain:
                deadline.check(stage)
            if isinstance(res, dict):
                if uncertain:
                    res = {**res, "success": False, "_cacheable": False}
                if _incomplete_stage_output(res) or not res.get("success", True):
                    res["_cacheable"] = False
                return res
            return {"success": False, "result": res, "_cacheable": False}

        if cancel_event is not None or key_payload.get("role") in {"explorer", "worker", "worker-refine", "critic"}:
            result = ({"success": False, "cancelled": True, "reason": "cancelled"}
                      if cancel_event is not None and cancel_event.is_set() else _wrapped_compute())
            hit, coalesced = False, False
            if cancel_event is not None and cancel_event.is_set() and not _uncertain_outcome(result):
                result = {"success": False, "cancelled": True, "reason": "cancelled"}
        else:
            result, hit, coalesced = self.cache.get_or_compute(
                key, _wrapped_compute,
                **({"wait_timeout_seconds": deadline.remaining_seconds} if deadline is not None else {}),
            )
        uncertain = _uncertain_outcome(result)
        if deadline is not None and not uncertain:
            deadline.check(stage)
        out = copy.deepcopy(result) if isinstance(result, dict) else {"success": False, "result": result}
        out["stage_cache_hit"] = bool(hit)
        out["stage_coalesced"] = bool(coalesced)
        return out

    @staticmethod
    def _risk_score(impact: dict[str, Any] | None) -> int:
        if not isinstance(impact, dict):
            return 0
        risk = impact.get("risk", {})
        try:
            return int(risk.get("score", 0))
        except Exception:
            return 0

    @staticmethod
    def _select_worker_model(
        route: dict[str, Any] | None, mode: str, risk_score: int,
        direct_smart_risk_score: int, fast_model: str, heavy_model: str,
        reasoning_model: str | None = None, generic_model: str | None = None,
    ) -> str:
        """Use the configured worker role, including the reasoning route for heavy analysis."""
        route_dict = route if isinstance(route, dict) else {}
        if route_dict.get("model_tier") == "max" or route_dict.get("fallback_used") is True:
            selected = route_dict.get("model")
            return selected if isinstance(selected, str) and selected.strip() else ""
        strategy = LocalAgentPipeline._select_worker_strategy(route_dict, mode, risk_score, direct_smart_risk_score, generic_model)
        if strategy == "smart":
            if route_dict.get("laya_model_route") == "smart":
                smart_role = route_dict.get("laya_model_role", "reasoning" if route_dict.get("task_type") == "reasoning" else "heavy_code")
            else:
                # Match ModelRouter's ordinary heavy reasoning role. An independently
                # verified Laya role above is authoritative, even if it is heavy_code.
                smart_role = "reasoning" if route_dict.get("task_type") == "reasoning" and route_dict.get("complexity") == "heavy" else "heavy_code"
            if smart_role == "reasoning" and isinstance(reasoning_model, str) and reasoning_model:
                return reasoning_model
            return heavy_model
        if strategy == "generic":
            return generic_model
        return fast_model

    @staticmethod
    def _select_worker_strategy(route: dict[str, Any] | None, mode: str, risk_score: int,
                                direct_smart_risk_score: int, generic_model: str | None = None) -> str:
        route_dict = route if isinstance(route, dict) else {}
        explicit = route_dict.get("laya_model_route")
        if explicit in ("fast", "smart") or (explicit == "generic" and generic_model):
            return explicit
        return "smart" if (
            mode == "quality" or route_dict.get("complexity") == "heavy"
            or _safe_int(route_dict.get("complexity_score"), 0) >= 3
            or risk_score >= direct_smart_risk_score
        ) else "fast"

    @request_budgeted
    def solve_repo(self, args: dict[str, Any]) -> dict[str, Any]:
        """Bound preparation, model stages and recovery by one request deadline."""
        server = self.config.get("server", {})
        timeout = server.get("request_timeout_seconds", 300.0) if isinstance(server, dict) else 300.0
        try:
            deadline = MonotonicDeadline.from_timeout(timeout)
        except ValueError as exc:
            return {"success": False, "error": str(exc), "error_code": "invalid_request_timeout",
                    "terminal": True, "retryable": False}
        progress: dict[str, Any] = {}
        with deadline_scope(deadline) as effective_deadline:
            try:
                result = self._solve_repo(args, progress)
                if not result.get("cancelled"):
                    effective_deadline.check(str(progress.get("phase", "repository solve")))
                return result
            except DeadlineExceededError as exc:
                from .client import CURRENT_REQUEST_CANCEL_EVENT
                cancel_event = CURRENT_REQUEST_CANCEL_EVENT.get()
                unresolved = [value for value in progress.get("canonical", {}).values() if _uncertain_outcome(value)]
                recovery = _outcome_recovery_metadata(*unresolved)
                if cancel_event is not None and cancel_event.is_set():
                    return {"success": False, "cancelled": True, "reason": "cancelled", **recovery}
                return {
                    "success": False, "incomplete": True, "timed_out": True,
                    "error": str(exc), "error_code": "request_deadline_exceeded",
                    "terminal": True, "retryable": False, **recovery,
                    "canonical": progress.get("canonical", {}),
                    "repo_context": progress.get("repo_context", {}),
                    "pipeline": {"mode": args.get("mode", self.default_mode), "degraded": True,
                                 "failed_stage": progress.get("phase", "preparation")},
                }

    def _solve_repo(self, args: dict[str, Any], progress: dict[str, Any]) -> dict[str, Any]:
        from .client import CURRENT_REQUEST_CANCEL_EVENT
        cancel_event = CURRENT_REQUEST_CANCEL_EVENT.get()
        deadline = current_deadline()
        def checkpoint(phase: str, **evidence: Any) -> None:
            progress["phase"] = phase
            progress.setdefault("canonical", {}).update(evidence)
            if deadline is not None:
                deadline.check(phase)
        def cancelled() -> bool:
            return cancel_event is not None and cancel_event.is_set()
        def cancelled_result(result: dict[str, Any] | None = None) -> dict[str, Any]:
            return {"success": False, "cancelled": True, "reason": "cancelled", **_outcome_recovery_metadata(result)}
        def unresolved_stage(result: dict[str, Any], stage: str) -> dict[str, Any] | None:
            if _cancelled_outcome(result) and not _uncertain_outcome(result):
                progress.setdefault("canonical", {})[stage] = result
                return {**result, "success": False, "terminal": True, "retryable": False,
                        "incomplete": True, "canonical": progress.get("canonical", {}),
                        "pipeline": {"mode": args.get("mode", self.default_mode), "failed_stage": stage,
                                     "skipped_stages": ["fallback_after_cancellation"]}}
            if not _uncertain_outcome(result) and _incomplete_stage_output(result):
                progress.setdefault("canonical", {})[stage] = result
                return {**result, "success": False, "complete": False, "incomplete": True,
                        "terminal": True, "retryable": False,
                        "error_code": result.get("error_code") or "pipeline_stage_output_incomplete",
                        "error": result.get("error") or "Local stage returned incomplete output.",
                        "canonical": progress.get("canonical", {}),
                        "repo_context": progress.get("repo_context", {}),
                        "pipeline": {"mode": args.get("mode", self.default_mode), "degraded": True,
                                     "failed_stage": stage, "skipped_stages": ["fallback_after_partial_output"]}}
            if (shared_admission_rejection(result) or result.get("error_code") in {
                "execution_budget_exceeded", "execution_contract_mismatch", "execution_scope_missing", "request_deadline_exceeded",
                "qualified_input_truncated", "execution_scope_blocked",
            }):
                progress.setdefault("canonical", {})[stage] = result
                return {**result, "success": False, "complete": False, "incomplete": True,
                        "result_kind": "partial_evidence", "canonical": progress.get("canonical", {}),
                        "repo_context": progress.get("repo_context", {}),
                        "coverage": {"complete": False, "unresolved": [progress.get("canonical", {}).get("task", "requested output")]},
                        "pipeline": {"mode": args.get("mode", self.default_mode), "degraded": True,
                                     "failed_stage": stage, "skipped_stages": ["fallback_after_admission_rejection"]}}
            if not _uncertain_outcome(result):
                return None
            progress.setdefault("canonical", {})[stage] = result
            return {
                "success": False, "incomplete": True,
                "error": str(result.get("error") or "local stage outcome is unresolved"),
                "error_code": result.get("error_code") or "pipeline_outcome_unknown",
                **_outcome_recovery_metadata(result),
                "canonical": progress.get("canonical", {}),
                "repo_context": progress.get("repo_context", {}),
                "pipeline": {"mode": args.get("mode", self.default_mode), "degraded": True, "failed_stage": stage},
            }
        if cancelled():
            return cancelled_result()
        checkpoint("preparation")
        from .repository_scope import RepositoryScopeError, authorized_repository_root, reject_retired_tenancy_fields

        try:
            reject_retired_tenancy_fields(args)
            root = authorized_repository_root(self.services.config, args.get("root"))
        except RepositoryScopeError as exc:
            return {"success": False, "error": str(exc), "error_code": exc.code, "terminal": True, "retryable": False}
        progress["repo_context"] = {"root": root, "evidence": []}
        if not self.enabled:
            return self.services.delegate_repo(args)
        self.runs += 1
        task = args.get("task", "")
        if not isinstance(task, str) or not task.strip():
            return {"success": False, "error": "task must be a nonempty string", "terminal": True, "retryable": False}
        task = task.strip()
        progress["canonical"] = {"task": task}
        mode = args.get("mode", self.default_mode)
        if not isinstance(mode, str) or mode not in {"fast", "adaptive", "quality"}:
            return {"success": False, "error": "mode must be fast, adaptive or quality", "terminal": True, "retryable": False}

        route = self.services.router.classify(task, "", str(args.get("task_type", "auto") if isinstance(args, dict) else "auto"), str(args.get("complexity", "auto") if isinstance(args, dict) else "auto"))
        checkpoint("routing", route=route)
        if args.get("publish_task_products") is not None and type(args["publish_task_products"]) is not bool:
            return {"success": False, "error": "publish_task_products must be a boolean", "terminal": True, "retryable": False}
        named = None
        products = []
        if args.get("evidence_gaps") is not None:
            named = lookup_named_gaps(getattr(self.services, "repo_tools", None), root=root,
                                      gaps=args["evidence_gaps"], evidence_store=(getattr(self.services, "evidence_store", None)
                                                      if args.get("publish_task_products") is True else None),
                                      cancel_event=cancel_event)
            progress["repo_context"] = {"root": root, "evidence": named.get("evidence", []),
                                        "semantic_used": False, "context_source": "named_evidence"}
            # Reading an exact source does not require persisting a second copy.
            if args.get("publish_task_products") is True:
                products = publish_named_source_products(named, self.task_products)
            checkpoint("named evidence", task_products=products)
            if named.get("complete") is not True:
                return {"success": False, "complete": False, "incomplete": True, "result_kind": "partial_evidence",
                        "error_code": named.get("error_code") or "named_evidence_incomplete",
                        "error": named.get("error") or "The explicitly required evidence could not be read completely.",
                        "canonical": progress["canonical"], "repo_context": progress["repo_context"],
                        "coverage": {"complete": False, "unresolved": named.get("unresolved", [])},
                        "terminal": True, "retryable": False, "operation_not_started": True,
                        "pipeline": {"mode": mode, "stages": ["named_evidence"], "ollama_calls": 0}}
        deterministic = ({"success": True, "confidence": 0.0, "direct_answer": False,
                          "requires_synthesis": True, "evidence": named["evidence"]} if named is not None else
                         self.services.deterministic_query(root, task, 30) if getattr(self.services, "deterministic", None) is not None
                         else {"success": False, "confidence": 0.0})
        progress["repo_context"]["evidence"] = deterministic.get("evidence", [])
        checkpoint("deterministic", deterministic=deterministic)
        # Local AI fast path: pure lookup/discovery questions can be answered from parsed facts
        # and exact evidence without any RAG, reranker, embeddings or Ollama inference.
        if deterministic.get("success") and deterministic.get("direct_answer") and not route.get("semantic_required", False):
            text = self.services.deterministic.render_answer(deterministic)
            return {
                "success": True, "text": text,
                "canonical": {"task": task, "route": route, "deterministic": deterministic},
                "repo_context": {"root": deterministic.get("root", root), "evidence": deterministic.get("evidence", []), "local_context_tokens": 0, "semantic_used": False},
                "pipeline": {"mode": mode, "degraded": False, "stages": ["deterministic-script"], "confidence": deterministic.get("confidence"), "ollama_calls": 0},
            }
        # Resource admission belongs to the actual model submission. A global
        # GPU status cannot reject cached results or a different execution path.
        mutation_terms = self.config.get("local_pipeline", {}).get("mutation_terms", [
            "fix", "implement", "change", "modify", "refactor", "review diff", "regression", "patch", "rewrite", "add", "remove", "update"
        ])
        # Match complete terms so "address" and "prefix" do not trigger Git impact scans.
        mutation_requested = any(
            re.search(r"(?<!\w)" + re.escape(term.strip()) + r"(?!\w)", task, re.IGNORECASE)
            for term in mutation_terms if isinstance(term, str) and term.strip()
        )
        needs_impact = (route.get("task_type") in {"review", "patch"}
                        or deterministic.get("intent") == "implementation"
                        or mutation_requested or bool(args.get("staged", False)))
        impact = self.services.repo_impact(root, str(args.get("base", "HEAD") if isinstance(args, dict) else "HEAD"), bool(args.get("staged", False) if isinstance(args, dict) else False)) if needs_impact else {
            "success": True, "changed_files": [], "suggested_tests": [], "risk": {"score": 0, "level": "low", "reasons": ["impact scan skipped for non-change task"]}
        }
        checkpoint("impact", impact=impact)
        risk_score = self._risk_score(impact)
        task_id = args.get("task_id")
        deterministic_evidence = deterministic.get("evidence") if isinstance(deterministic, dict) else None
        evidence_ids = _decision_evidence_ids(deterministic_evidence)
        from .laya_usage import laya_retrieval_backend_observed, record_laya_usage
        available_routes = getattr(self.services, "_available_laya_model_route_options", None)
        evaluate_laya = getattr(self.services, "evaluate_laya_advisory", None)
        if (
            evidence_ids
            and callable(available_routes) and callable(evaluate_laya)
        ):
            try:
                task_type = str(route.get("task_type", "general"))
                complexity = str(route.get("complexity", "fast"))
                current_role = (
                    "heavy_code" if complexity == "heavy" else "fast_code"
                ) if task_type in {"code", "review"} else (
                    "reasoning" if complexity == "heavy" else "heavy_code"
                ) if task_type == "reasoning" else "general"
                verified_routes = available_routes(current_role)
                options = [option for option in ("fast", "smart", "generic") if option in verified_routes]
                baseline_suggestion = {
                    "fast_code": "fast", "heavy_code": "smart", "reasoning": "smart",
                    # General work may have its own distinct, installed
                    # route. Let Laya choose it when the installed inventory
                    # proves there are at least two real alternatives.
                    "general": "generic",
                }.get(current_role)
                if len(options) >= 2 and baseline_suggestion in options:
                    baseline = {
                        "method": "model_router_classify",
                        "suggestion": baseline_suggestion,
                        "evidence_id": evidence_ids[0],
                    }
                    operation = {
                        "action": "evaluate_decision",
                        **({"task_id": task_id.strip()} if isinstance(task_id, str) and task_id.strip() else {}),
                        "decision": {
                            "category": "model_route",
                            "evidence_ids": evidence_ids,
                            "options": options,
                            "state": {
                                "task_type": task_type,
                                "complexity": complexity,
                                "semantic_required": "true" if route.get("semantic_required") is True else "false",
                                "context_present": "true",
                            },
                            "training_content": {"task_input": task.encode("utf-8", errors="replace")[:4096].decode("utf-8", errors="ignore")},
                        },
                    }
                    route = dict(route)
                    route["laya_advisory_evaluated"] = True
                    laya_model_route = evaluate_laya(operation, root=root, baseline=baseline)
                    # Model advice does not change impact analysis or workflow
                    # authorization. Preserve an explicit quality-mode preference.
                    if laya_model_route in options and (
                        mode != "quality" or laya_model_route in {"smart", baseline_suggestion}
                    ):
                        route["laya_model_route"] = laya_model_route
                        record_laya_usage(self.services, "model_route",
                            "accepted_unchanged" if laya_model_route == baseline_suggestion else "applied",
                            "same_as_baseline" if laya_model_route == baseline_suggestion else "changed_route")
                        if laya_model_route == "smart":
                            route["laya_model_role"] = current_role if current_role in {"heavy_code", "reasoning"} else "heavy_code"
                    elif laya_model_route in options:
                        record_laya_usage(self.services, "model_route", "declined", "quality_policy")
                else:
                    record_laya_usage(self.services, "model_route", "not_eligible", "no_alternatives")
            except Exception as exc:
                logger.debug("Laya model route fallback: %s", type(exc).__name__)
        checkpoint("routing advice", route=route)
        graph = self.services.code_query(root, task, 24) if named is None and getattr(self.services, "code_index", None) is not None else {"success": False, "confidence": 0.0}
        checkpoint("code index", code_index=graph)
        graph_for_plan = dict(graph) if isinstance(graph, dict) else {}
        graph_for_plan["confidence"] = max(float(graph_for_plan.get("confidence", 0.0) or 0.0), float(deterministic.get("confidence", 0.0) or 0.0) * 0.92)
        det_ev = deterministic.get("evidence") if isinstance(deterministic, dict) else None
        det_ev_count = len(det_ev) if isinstance(det_ev, (list, tuple)) else 0
        preliminary = self.planner.plan(route, risk_score, graph_for_plan, det_ev_count, mode)
        workflow = self.config.get("workflow", {})
        high_conf_threshold = float(workflow.get("high_confidence_threshold", 0.90))
        budget = int(args.get("context_tokens", 0) or 0)
        context_budget_explicit = budget > 0
        if not budget:
            # Minimum-sufficient-context: deterministic graph confidence shrinks retrieval before any LLM call.
            if float(preliminary.get("confidence", 0)) >= high_conf_threshold:
                budget = int(workflow.get("direct_repo_context_tokens", 900))
            elif route.get("complexity") == "heavy":
                budget = int(workflow.get("heavy_repo_context_tokens", 4200))
            else:
                budget = int(workflow.get("fast_repo_context_tokens", 2200))
        det_cfg = self.config.get("deterministic", {})
        det_context_threshold = float(det_cfg.get("context_confidence", 0.80))
        use_det_context = (
            getattr(self.services, "deterministic", None) is not None
            and deterministic.get("success")
            and float(deterministic.get("confidence", 0.0) or 0.0) >= det_context_threshold
            and (deterministic.get("evidence") or deterministic.get("dependencies") or deterministic.get("scripts") or deterministic.get("facts") or deterministic.get("code_index"))
        )
        # Laya may trim only an automatically chosen hybrid-context budget for
        # low-risk, non-heavy work. User limits, deterministic context packs,
        # and larger context requests remain under deterministic control.
        if (
            named is None and not context_budget_explicit and not use_det_context
            and route.get("complexity") != "heavy"
            and risk_score < self.direct_smart_risk_score
            and evidence_ids
            and callable(evaluate_laya)
        ):
            try:
                operation = {
                    "action": "evaluate_decision",
                    **({"task_id": task_id.strip()} if isinstance(task_id, str) and task_id.strip() else {}),
                    "decision": {
                        "category": "context_budget",
                        "evidence_ids": evidence_ids,
                        "options": ["compact", "standard"],
                        "state": {
                            "task_type": str(route.get("task_type", "general")),
                            "complexity": str(route.get("complexity", "fast")),
                            "context_source": "hybrid",
                        },
                        "training_content": {
                            "task_input": task.encode("utf-8", errors="replace")[:4096].decode("utf-8", errors="ignore"),
                        },
                    },
                }
                suggestion = evaluate_laya(
                    operation, root=root,
                    baseline={
                        "method": "repo_context_token_budget",
                        "suggestion": "standard",
                        "evidence_id": evidence_ids[0],
                    },
                )
                compact_budget = max(512, int(budget * 0.75))
                if suggestion == "compact" and compact_budget < budget:
                    budget = compact_budget
                    route = dict(route)
                    route["laya_context_budget"] = "compact"
                    record_laya_usage(self.services, "context_budget", "applied", "changed_budget")
                elif suggestion == "standard":
                    record_laya_usage(self.services, "context_budget", "accepted_unchanged", "same_as_baseline")
            except Exception as exc:
                logger.debug("Laya context budget fallback: %s", type(exc).__name__)
        checkpoint("context budget")
        if named is not None:
            packed = {"success": True, "root": root, "context": named["context"], "evidence": named["evidence"],
                      "estimated_tokens": estimate_tokens(named["context"]), "semantic_used": False,
                      "context_source": "named_evidence", "scanned_files": len(named["sources"])}
            if context_budget_explicit and packed["estimated_tokens"] > budget:
                return {"success": False, "complete": False, "incomplete": True, "result_kind": "partial_evidence",
                        "error_code": "context_budget_exceeded", "error": "Required named evidence exceeds the explicit context budget.",
                        "canonical": progress["canonical"], "repo_context": progress["repo_context"],
                        "terminal": True, "retryable": False, "operation_not_started": True}
        elif use_det_context:
            packed = self.services.deterministic.context_pack(
                root, task,
                max_chars=int(det_cfg.get("context_max_chars", 5200)),
                max_raw_evidence=int(det_cfg.get("context_raw_evidence", 5)),
            )
            packed["context_source"] = "deterministic"
        else:
            laya_retrieval_strategy = None
            # Retrieval is an active typed decision with a closed option set.
            # Typed model-route and context-budget advisories ran above; avoid
            # applying a second untyped coordinator recommendation here.
            laya_cfg = self.config.get("laya", {})
            if (
                isinstance(laya_cfg, dict) and laya_cfg.get("enabled") is True
                and evidence_ids
                and callable(evaluate_laya)
            ):
                try:
                    features = self.config.get("features", {})
                    rag_available = (
                        getattr(self.services, "rag", None) is not None
                        and (not isinstance(features, dict) or features.get("rag", True) is True)
                    )
                    code_available = getattr(self.services, "code_index", None) is not None
                    options = ["ast_graph"] if code_available else []
                    options.append("lexical_bm25")
                    if rag_available:
                        options.append("dense_rag")
                    options.append("hybrid")
                    baseline = {
                        "method": "hybrid_context_default",
                        "suggestion": "hybrid",
                        "evidence_id": evidence_ids[0],
                    }
                    operation = {
                        "action": "evaluate_decision",
                        **({"task_id": task_id.strip()} if isinstance(task_id, str) and task_id.strip() else {}),
                        "decision": {
                            "category": "retrieval_strategy",
                            "evidence_ids": evidence_ids,
                            "options": options,
                            "state": {
                                "context_source": "hybrid",
                                "rag_available": "true" if rag_available else "false",
                                "code_index_available": "true" if code_available else "false",
                            },
                            "training_content": {
                                "task_input": task.encode("utf-8", errors="replace")[:4096].decode("utf-8", errors="ignore"),
                            },
                        },
                    }
                    suggestion = evaluate_laya(operation, root=root, baseline=baseline)
                    internal_strategy = {
                        "ast_graph": "ast_symbol",
                        "lexical_bm25": "lexical_bm25",
                        "dense_rag": "semantic_hnsw",
                        "hybrid": "hybrid",
                    }.get(suggestion)
                    if internal_strategy is not None and suggestion in options:
                        laya_retrieval_strategy = internal_strategy
                        route = dict(route)
                        route["laya_retrieval_strategy"] = suggestion
                except Exception as exc:
                    logger.debug("Laya typed retrieval advisory fallback: %s", type(exc).__name__)
            checkpoint("retrieval advice")
            packed = self.services._hybrid_context(
                root, task, workspace=args.get("workspace"), max_tokens=budget,
                quality_first=True, laya_retrieval_strategy=laya_retrieval_strategy,
            )
            if isinstance(packed, dict):
                packed.setdefault("context_source", "hybrid")
            if laya_retrieval_strategy is not None:
                if laya_retrieval_strategy == "hybrid" and isinstance(packed, dict) and packed.get("success") is True:
                    record_laya_usage(self.services, "retrieval_strategy", "accepted_unchanged", "same_as_baseline")
                elif laya_retrieval_backend_observed(packed, laya_retrieval_strategy):
                    record_laya_usage(self.services, "retrieval_strategy", "applied", "selected_retrieval")
                else:
                    route.pop("laya_retrieval_strategy", None)
                    record_laya_usage(self.services, "retrieval_strategy", "declined", "retrieval_failed")
        progress["repo_context"] = {
            "root": packed.get("root", root), "evidence": packed.get("evidence", []),
            "local_context_tokens": packed.get("estimated_tokens", 0),
            "semantic_used": packed.get("semantic_used", False),
            "context_source": packed.get("context_source", "hybrid"),
            **({"business_logic_context": packed["business_logic_context"]}
               if isinstance(packed.get("business_logic_context"), dict) else {}),
        }
        checkpoint("context")
        if not packed.get("success"):
            return packed
        packed_ev = packed.get("evidence") if isinstance(packed, dict) else None
        packed_ev_count = len(packed_ev) if isinstance(packed_ev, (list, tuple)) else 0
        # The hybrid pack may provide the first persisted evidence in this
        # request. Trace-only context IDs cannot authorize a Laya advisory.
        guidance_evidence_ids = list(dict.fromkeys(
            evidence_id for evidence_id in [
                item.get("evidence_id") for item in (packed_ev if isinstance(packed_ev, (list, tuple)) else ())
                if isinstance(item, dict)
            ] + evidence_ids
            if isinstance(evidence_id, str) and evidence_id
            and not evidence_id.startswith(("local-", "rag-"))
        ))[:64]
        laya_cfg = self.config.get("laya", {})
        if (
            isinstance(laya_cfg, dict) and laya_cfg.get("enabled") is True
            and guidance_evidence_ids
            and callable(evaluate_laya)
        ):
            try:
                guidance_options = ["inspect_source", "retrieve_evidence"]
                suggested_tests = impact.get("suggested_tests", ()) if isinstance(impact, dict) else ()
                if isinstance(suggested_tests, (list, tuple)) and suggested_tests:
                    guidance_options.append("run_test")
                risk_level = str(impact.get("risk", {}).get("level", "unknown")) if isinstance(impact, dict) and isinstance(impact.get("risk"), dict) else "unknown"
                if risk_level in {"high", "critical"}:
                    guidance_options.append("ask_human")
                if len(guidance_options) >= 2:
                    if risk_level in {"high", "critical"}:
                        guidance_baseline = "ask_human"
                    elif "run_test" in guidance_options:
                        guidance_baseline = "run_test"
                    elif packed_ev_count:
                        guidance_baseline = "inspect_source"
                    else:
                        guidance_baseline = "retrieve_evidence"
                    task_input = task.encode("utf-8", errors="replace")[:4096].decode("utf-8", errors="ignore")
                    suggestion = evaluate_laya(
                        {
                            "action": "evaluate_decision",
                            **({"task_id": task_id.strip()} if isinstance(task_id, str) and task_id.strip() else {}),
                            "decision": {
                                "category": "next_step",
                                "evidence_ids": guidance_evidence_ids,
                                "options": guidance_options,
                                "state": {
                                    "task_type": str(route.get("task_type", "general")),
                                    "complexity": str(route.get("complexity", "fast")),
                                    "risk_level": risk_level,
                                    "evidence_count": str(len(guidance_evidence_ids)),
                                    "suggested_test_count": str(len(suggested_tests)) if isinstance(suggested_tests, (list, tuple)) else "0",
                                },
                                "training_content": {"task_input": task_input},
                            },
                        },
                        root=root,
                        baseline={
                            "method": "pipeline_step_progress",
                            "suggestion": guidance_baseline,
                            "evidence_id": guidance_evidence_ids[0],
                        },
                    )
                    if suggestion in guidance_options:
                        route = dict(route)
                        route["laya_next_step"] = suggestion
            except Exception as exc:
                logger.debug("Laya next-step advisory fallback: %s", type(exc).__name__)
        checkpoint("next-step advice")
        callback = args.get("_laya_tool_output_callback")
        has_retrieved_evidence_id = isinstance(packed_ev, (list, tuple)) and any(
            isinstance(item, dict) and isinstance(item.get("evidence_id"), str) and item["evidence_id"].strip()
            for item in packed_ev
        )
        laya_tool_callback_kwargs = (
            {"laya_tool_output_callback": callback}
            if callable(callback) and isinstance(args.get("task_id"), str)
            and bool(args["task_id"].strip()) and has_retrieved_evidence_id
            else {}
        )
        plan = self.planner.plan(route, risk_score, graph_for_plan, packed_ev_count + det_ev_count, mode)
        # Local AI: if smart execution is inevitable, do not pay a fast-tier scout + model swap first.
        # Deterministic facts/search still run, so the smart worker receives scoped evidence.
        direct_smart = self.direct_smart_enabled and bool(plan.get("worker")) and self.config.get("models", {}).get("heavy_code") != self.config.get("models", {}).get("fast_code") and (
            mode == "quality"
            or risk_score >= self.direct_smart_risk_score
            or route.get("complexity") == "heavy"
            or int(route.get("complexity_score", 0) or 0) >= self.direct_smart_complexity_score
        )
        if direct_smart and plan.get("explorer") and not plan.get("preparation"):
            plan = dict(plan)
            plan["explorer"] = False
            plan["reason"] = "direct-smart-no-redundant-scout"
        # Delegation and subagent-budget advice has no execution consumer.
        # Keep the deterministic plan without starting advisory inference.
        if not any(plan.get(x) for x in ("explorer", "worker", "critic")) and not deterministic.get("requires_synthesis", True):
            return {
                "success": True,
                "text": self.services.deterministic.render_answer(deterministic) if getattr(self.services, "deterministic", None) is not None else "Deterministic repository evidence is sufficient; no local LLM inference required.",
                "canonical": {"task": task, "route": route, "risk": impact.get("risk", {}), "plan": plan, "code_index": graph, "deterministic": deterministic},
                "repo_context": {"root": packed.get("root"), "evidence": packed.get("evidence", []), "local_context_tokens": packed.get("estimated_tokens", 0), "semantic_used": packed.get("semantic_used", False), "context_source": packed.get("context_source", "hybrid"),
                                 **({"business_logic_context": packed["business_logic_context"]}
                                    if isinstance(packed.get("business_logic_context"), dict) else {})},
                "pipeline": {"mode": mode, "degraded": False, "stages": ["deterministic"], "confidence": plan.get("confidence")},
            }

        if deterministic.get("requires_synthesis", False) and not any(plan.get(x) for x in ("explorer", "worker", "critic")):
            plan = dict(plan); plan["explorer"] = True; plan["reason"] = "deterministic-facts-need-synthesis"
        context_fp = stable_hash({"root": packed.get("root"), "evidence": packed.get("evidence"), "context": packed.get("context"), "deterministic": deterministic})
        # Stage caches need the exact assembled context. Semantic reuse only needs a
        # safe repository snapshot, otherwise minor ranking/order changes make every
        # paraphrase a miss. Degraded or stale repository state keeps the stricter
        # full-context scope to avoid reusing an answer across an unknown edit.
        semantic_context_fp = context_fp
        try:
            repo_state = self.services._repo_cache_state(root) or {}
            revision = str(repo_state.get("fingerprint") or "")
            if revision and not repo_state.get("stale") and not repo_state.get("degraded"):
                semantic_context_fp = stable_hash({"root": packed.get("root"), "revision": revision})
        except Exception:
            pass
        # Use the same effective role resolver used by Laya inventory checks.
        role_resolver = getattr(getattr(self.services, "router", None), "model_for_role", None)
        configured_models = self.config.get("models", {})

        def role_model(role: str, fallback: str) -> str:
            if callable(role_resolver):
                resolved = role_resolver(role)
                if isinstance(resolved, str) and resolved.strip():
                    return resolved
            return str(configured_models.get(role) or fallback)

        fast_model = role_model("fast_code", "")
        heavy_model = role_model("heavy_code", fast_model)
        reasoning_model = role_model("reasoning", heavy_model)
        generic_model = role_model("general", fast_model)

        def can_use_tool_agent() -> bool:
            # A tool-loop evaluation is not required for an advisory local route.
            # The tool service enforces command permissions and the model request
            # still uses ordinary provider, budget, cancellation and context admission.
            return self.tool_agent is not None

        worker_strategy = self._select_worker_strategy(route, mode, risk_score, self.direct_smart_risk_score, generic_model)
        explorer_strategy = (worker_strategy if plan.get("preparation") or route.get("laya_model_route") in {"fast", "smart", "generic"} else "fast")
        explorer_model = (
            self._select_worker_model(route, mode, risk_score, self.direct_smart_risk_score,
                                      fast_model, heavy_model, reasoning_model, generic_model)
            if plan.get("preparation") or route.get("laya_model_route") in {"fast", "smart", "generic"} else fast_model
        )
        # Keep preparation distinct from an answer: the worker must still solve the task.
        preparation = bool(plan.get("preparation"))
        worker_tokens = self.max_worker_tokens
        caller_tokens = args.get("max_tokens")
        if type(caller_tokens) is int and caller_tokens > 0:
            worker_tokens = min(worker_tokens, caller_tokens)
        explorer_tokens = max(self.max_explorer_tokens, self.max_worker_tokens) if preparation else self.max_explorer_tokens
        preparation_ledger = current_execution_budget() if preparation else None
        preparation_start_output = 0
        if preparation_ledger is not None:
            preparation_start_output = int(preparation_ledger.snapshot()["usage"]["output_tokens"])
            remaining = int(preparation_ledger.limits["max_output_tokens"]) - preparation_start_output
            # Preparation is useful only if the worker has capacity to finish.
            explorer_tokens = min(explorer_tokens, max(1, remaining // 2))
        preparation_prompt = TASK_PREPARATION_SYSTEM
        explorer_prompt = (preparation_prompt if preparation else
            "You are a read-only repository explorer. Terse technical output only: zero conversational filler, pleasantries, or preamble. Identify the minimum relevant symbols/files, likely root cause or change points, and missing evidence. Return a concise flat list of at most 5 items. Never nest bullet points, never repeat section headers or categories, and do not quote large evidence blocks. Never invent unseen repository facts.")
        if bool(plan.get("explorer")):
            checkpoint("explorer")
            explorer = self._stage(
                {"app_version": __version__, "execution": self.execution_policy_fp, "role": "explorer", "task_strategy": explorer_strategy, "task": task, "context": context_fp, "model": explorer_model, "preparation": preparation, "output_ceiling": explorer_tokens},
                lambda: (
                    self.tool_agent.run(
                        explorer_model, "explorer", task, root,
                        max_tokens=explorer_tokens, priority=7, adaptive_output=preparation, workspace=args.get("workspace"),
                        preference=mode, task_strategy=explorer_strategy,
                        seed_context=str(packed.get("context", "")),
                        bootstrap={"deterministic": deterministic, "code_index": graph},
                        _internal_bootstrap_projection=True,
                        system_suffix=(preparation_prompt if preparation else "Return compact JSON when possible: hypotheses[{claim,confidence,evidence_ids}], candidate_files, missing_evidence. Identify only the minimum relevant surface."),
                        **laya_tool_callback_kwargs,
                    ) if can_use_tool_agent() else
                    self.services._generate(
                        explorer_model,
                        f"TASK:\n{task}\n\nREPO EVIDENCE:\n{packed.get('context','')}",
                        explorer_prompt,
                        explorer_tokens, 0.05, source="pipeline:explorer", priority=7, adaptive_output=preparation,
                        semantic_query=task, semantic_context_fingerprint=semantic_context_fp, internal=True,
                        route={"preference": mode, "task_strategy": explorer_strategy},
                    )
                ),
            )
        else:
            ev_list = packed.get("evidence") if isinstance(packed, dict) else None
            ev_items = ev_list if isinstance(ev_list, (list, tuple)) else []
            explorer = {
                "success": True, "model": "deterministic", "text": "", "stage_cache_hit": True,
                "structured": {"role": "explorer", "summary": "deterministic evidence/graph sufficient for exploration", "confidence": plan.get("confidence"), "evidence_ids": [str(x.get("evidence_id")) for x in ev_items if isinstance(x, dict) and x.get("evidence_id")][:10], "candidate_files": [str(x.get("path")) for x in ev_items if isinstance(x, dict) and x.get("path")][:12], "missing_evidence": []},
            }
        if cancelled():
            return cancelled_result(explorer)
        if unresolved := unresolved_stage(explorer, "explorer"):
            return unresolved
        checkpoint("explorer", explorer=explorer)
        if (bool(plan.get("explorer")) and not explorer.get("success") and self.tool_agent is not None
                and _tool_format_unavailable(explorer) and not _is_repetition_loop(explorer)
                and not shared_admission_rejection(explorer)):
            # The plain retry belongs to the same logical preparation stage.
            # Keep its original output ceiling and actual context fitting, so
            # a certain rejected tool attempt cannot spend the worker's share.
            fallback_tokens = explorer_tokens
            if preparation_ledger is not None:
                used = int(preparation_ledger.snapshot()["usage"]["output_tokens"])
                spent = max(0, used - preparation_start_output)
                fallback_tokens = min(fallback_tokens - spent,
                                      int(preparation_ledger.limits["max_output_tokens"]) - used)
            if fallback_tokens > 0:
                explorer = self.services._generate(
                    explorer_model,
                    f"TASK:\n{task}\n\nREPO EVIDENCE:\n{packed.get('context','')}",
                    explorer_prompt,
                    fallback_tokens, 0.05, source="pipeline:explorer-fallback", priority=7,
                    adaptive_output=preparation,
                    semantic_query=task, semantic_context_fingerprint=semantic_context_fp, internal=True,
                    route={"preference": mode, "task_strategy": explorer_strategy},
                )
            # An exhausted preparation allowance keeps the original failure;
            # the already-planned worker can use retrieved evidence as before.
        if cancelled():
            return cancelled_result(explorer)
        if unresolved := unresolved_stage(explorer, "explorer"):
            return unresolved
        checkpoint("explorer recovery", explorer=explorer)
        explorer_failure = None
        if not explorer.get("success"):
            if not plan.get("worker"):
                if _is_repetition_loop(explorer):
                    return _repetition_loop_failure(explorer, stage="explorer", mode=mode)
                return {**explorer, "success": False, "incomplete": True,
                        "canonical": progress.get("canonical", {}), "repo_context": progress.get("repo_context", {}),
                        "pipeline": {"mode": mode, "degraded": True, "failed_stage": "explorer"}}
            # The worker already has the retrieved evidence. A failed scout
            # must not prevent that independently planned stage from running.
            explorer_failure = str(explorer.get("error_code") or "explorer_failed")
            explorer = {"success": False, "model": explorer.get("model"),
                        "structured": {"summary": "Explorer unavailable; use retrieved evidence.",
                                       "missing_evidence": []}}

        need_worker = bool(plan.get("worker"))
        # A successful fast-tier scout can terminate an adaptive low-risk task. This makes
        # escalation evidence-driven rather than a fixed fast-to-smart chain.
        if need_worker and not preparation and not explorer_failure and bool(plan.get("explorer")) and mode == "adaptive" and risk_score < self.direct_smart_risk_score and route.get("task_type") != "review":
            structured = explorer.get("structured") if isinstance(explorer.get("structured"), dict) else {}
            try:
                explorer_confidence = float(structured.get("confidence", 0.0) or 0.0)
            except Exception:
                explorer_confidence = 0.0
            missing = structured.get("missing_evidence", []) if isinstance(structured, dict) else []
            has_grounded_evidence = bool(
                packed.get("evidence")
                or (isinstance(structured, dict) and (structured.get("evidence") or structured.get("evidence_ids")))
            )
            if (
                explorer_confidence >= self.explorer_skip_worker_confidence
                and not missing
                and has_grounded_evidence
            ):
                need_worker = False
                plan = dict(plan)
                plan["worker"] = False
                if risk_score < self.critic_risk_score:
                    plan["critic"] = False
                plan["reason"] = "7b-confidence-sufficient"
        if need_worker:
            checkpoint("worker")
            self.worker_runs += 1
            worker_model = self._select_worker_model(
                route, mode, risk_score, self.direct_smart_risk_score, fast_model, heavy_model,
                reasoning_model=reasoning_model, generic_model=generic_model,
            )

            def compute_worker() -> dict[str, Any]:
                if can_use_tool_agent():
                    tool_result = self.tool_agent.run(
                        worker_model, "worker", task, root, max_tokens=worker_tokens, priority=6, adaptive_output=True,
                        workspace=args.get("workspace"),
                        preference=mode, task_strategy=worker_strategy,
                        seed_context=f"EXPLORER STATE:\n{json_dumps(explorer.get('structured') or {'summary': explorer.get('text','')}, ensure_ascii=False, separators=(',',':'))}\n\nEVIDENCE:\n{packed.get('context','')}",
                        bootstrap={"deterministic": deterministic, "code_index": graph},
                        _internal_bootstrap_projection=True,
                        system_suffix="Produce the smallest correct diagnosis/implementation plan, exact file/symbol actions, edge cases and validation. Return a concise flat list. Never nest bullet points or repeat section headers. Do not repeat evidence.",
                        **laya_tool_callback_kwargs,
                    )
                    if tool_result.get("success"):
                        return tool_result
                    if _uncertain_outcome(tool_result) or shared_admission_rejection(tool_result) or _cancelled_outcome(tool_result):
                        return tool_result
                    if _is_repetition_loop(tool_result) or not _tool_format_unavailable(tool_result):
                        return tool_result
                    # A rejected tool format can use the plain prompt.
                return self.services._generate(
                    worker_model,
                    f"TASK:\n{task}\n\nEXPLORER STATE:\n{json_dumps(explorer.get('structured') or {'summary': explorer.get('text','')}, ensure_ascii=False, separators=(',',':'))}\n\nEXACT/RETRIEVED EVIDENCE:\n{packed.get('context','')}",
                    "You are the scoped implementation worker. Produce the smallest correct implementation/diagnosis plan, explicit file/symbol actions, edge cases and validation. Return a concise flat list. Never nest bullet points or repeat section headers. Do not repeat evidence. If evidence is insufficient, say exactly what is missing.",
                    worker_tokens, 0.08, source="pipeline:worker", priority=6, adaptive_output=True,
                    semantic_query=task, semantic_context_fingerprint=semantic_context_fp, internal=True,
                    route={"preference": mode, "task_strategy": worker_strategy},
                )

            worker = self._stage(
                {"app_version": __version__, "execution": self.execution_policy_fp, "role": "worker", "task_strategy": worker_strategy, "task": task, "context": context_fp, "explorer": stable_hash(explorer.get("structured") or explorer.get("text", "")), "model": worker_model, "output_ceiling": worker_tokens},
                compute_worker,
            )
            if cancelled():
                return cancelled_result(worker)
            if unresolved := unresolved_stage(worker, "worker"):
                return unresolved
            checkpoint("worker", worker=worker)
            if not worker.get("success"):
                if _is_repetition_loop(worker):
                    return _repetition_loop_failure(worker, stage="worker", mode=mode)
                return {**worker, "success": False, "incomplete": True,
                        "canonical": progress.get("canonical", {}), "repo_context": progress.get("repo_context", {}),
                        "pipeline": {"mode": mode, "degraded": True, "failed_stage": "worker"}}

            # If heavy and fast intentionally share one model, an optional bounded second pass
            # can improve quality without introducing another model load.
            same_fast_model = bool(worker_model) and worker_model == fast_model
            do_refine = same_fast_model and self.same_model_worker_passes > 1 and (
                mode == "quality" or int(route.get("complexity_score", 0) or 0) >= self.second_pass_min_complexity_score
            )
            if do_refine:
                checkpoint("worker refinement")
                self.refine_runs += 1
                first_state = worker.get("structured") or {"summary": worker.get("text", "")}
                def compute_refine() -> dict[str, Any]:
                    if can_use_tool_agent():
                        refined = self.tool_agent.run(
                            worker_model, "worker", task, root, max_tokens=max(700, int(self.max_worker_tokens * 0.8)), priority=6,
                            workspace=args.get("workspace"),
                            preference=mode, task_strategy=worker_strategy,
                            seed_context=f"FIRST PASS:\n{json_dumps(first_state, ensure_ascii=False, separators=(',',':'))}\n\nEVIDENCE:\n{packed.get('context','')}",
                            bootstrap={"deterministic": deterministic, "code_index": graph},
                            _internal_bootstrap_projection=True,
                            system_suffix="Refinement of the same model: recheck the first result, correct concrete mistakes, remove unsupported claims, and return only the improved final actions/risks/validation as a concise flat list without nested bullets or repeating headers.",
                            **laya_tool_callback_kwargs,
                        )
                        if refined.get("success"):
                            return refined
                        if _uncertain_outcome(refined) or shared_admission_rejection(refined) or _cancelled_outcome(refined):
                            return refined
                        if _is_repetition_loop(refined) or not _tool_format_unavailable(refined):
                            return refined
                    return self.services._generate(
                        worker_model,
                        f"TASK:\n{task}\n\nFIRST PASS:\n{json_dumps(first_state, ensure_ascii=False, separators=(',',':'))}\n\nEVIDENCE:\n{packed.get('context','')}",
                        "You are the second-pass verifier/refiner. Return a concise flat list. Never nest bullet points or repeat section headers. Correct concrete mistakes, remove unsupported claims and return only the improved final plan/actions/risks/validation. Do not restate evidence.",
                        max(700, int(self.max_worker_tokens * 0.8)), 0.03, source="pipeline:worker-refine", priority=6,
                        semantic_query=task, semantic_context_fingerprint=semantic_context_fp, internal=True,
                        route={"preference": mode, "task_strategy": worker_strategy},
                    )
                refined = self._stage(
                    {"app_version": __version__, "execution": self.execution_policy_fp, "role": "worker-refine", "task_strategy": worker_strategy, "task": task, "context": context_fp, "first": stable_hash(first_state), "model": worker_model},
                    compute_refine,
                )
                if cancelled():
                    return cancelled_result(refined)
                if unresolved := unresolved_stage(refined, "refinement"):
                    return unresolved
                checkpoint("worker refinement", refinement=refined)
                if refined.get("success"):
                    worker = refined
        else:
            worker = explorer

        need_critic = bool(plan.get("critic"))
        if need_critic and mode != "quality" and (
            risk_score < self.critic_risk_score
            or int(route.get("complexity_score", 0) or 0) < self.critic_min_complexity_score
        ):
            need_critic = False
            plan = dict(plan)
            plan["critic"] = False
            plan["reason"] = "critic-risk-gated"
        critic: dict[str, Any] | None = None
        if need_critic:
            checkpoint("critic")
            self.critic_runs += 1
            critic_model = self._select_worker_model(
                route, mode, risk_score, self.direct_smart_risk_score, fast_model, heavy_model,
                reasoning_model=reasoning_model, generic_model=generic_model,
            )
            def compute_critic() -> dict[str, Any]:
                if can_use_tool_agent():
                    tool_result = self.tool_agent.run(
                        critic_model, "critic", task, root, max_tokens=self.max_critic_tokens, priority=6,
                        workspace=args.get("workspace"),
                        preference=mode, task_strategy=worker_strategy,
                        seed_context=f"CANDIDATE STATE:\n{json_dumps(worker.get('structured') or {'summary': worker.get('text','')}, ensure_ascii=False, separators=(',',':'))}\n\nEVIDENCE:\n{packed.get('context','')}",
                        bootstrap={"deterministic": deterministic, "code_index": graph},
                        _internal_bootstrap_projection=True,
                        system_suffix="Terse technical output only: zero conversational filler. Recheck only material correctness gaps, unsafe assumptions, missed edge cases or missing validation. Return a flat list without nested bullets. If none, say NO_MATERIAL_ISSUE. Do not praise or restate.",
                        **laya_tool_callback_kwargs,
                    )
                    if tool_result.get("success"):
                        return tool_result
                    if _uncertain_outcome(tool_result) or shared_admission_rejection(tool_result) or _cancelled_outcome(tool_result):
                        return tool_result
                    if _is_repetition_loop(tool_result) or not _tool_format_unavailable(tool_result):
                        return tool_result
                return self.services._generate(
                    critic_model,
                    f"TASK:\n{task}\n\nCANDIDATE STATE:\n{json_dumps(worker.get('structured') or {'summary': worker.get('text','')}, ensure_ascii=False, separators=(',',':'))}\n\nEVIDENCE:\n{packed.get('context','')}",
                    "You are a skeptical reviewer. This second pass is refinement, not independent verification. Terse technical output only: zero conversational filler, pleasantries, or preamble. Return only concrete correctness gaps, unsafe assumptions, missed edge cases or missing validation as a flat list without nested bullets. If no material issue is found, say NO_MATERIAL_ISSUE. Do not praise or restate.",
                    self.max_critic_tokens, 0.05, source="pipeline:critic", priority=6,
                    semantic_query=task, semantic_context_fingerprint=semantic_context_fp, internal=True,
                    route={"preference": mode, "task_strategy": worker_strategy},
                )

            critic = self._stage(
                {"app_version": __version__, "execution": self.execution_policy_fp, "role": "critic", "task_strategy": worker_strategy, "task": task, "context": context_fp, "candidate": stable_hash(worker.get("structured") or worker.get("text", "")), "model": critic_model},
                compute_critic,
            )
            if cancelled():
                return cancelled_result(critic)
            if unresolved := unresolved_stage(critic, "critic"):
                return unresolved
            checkpoint("critic", critic=critic)
            if not critic.get("success"):
                return {
                    **critic,
                    "success": False,
                    "incomplete": True,
                    "verification_incomplete": True,
                    "canonical": progress.get("canonical", {}),
                    "repo_context": progress.get("repo_context", {}),
                    "pipeline": {
                        "mode": mode,
                        "degraded": True,
                        "failed_stage": "critic",
                        "stages": (["explorer"] if plan.get("explorer") else ["deterministic-explorer"])
                        + (["worker"] if need_worker else []),
                    },
                }
            if _is_repetition_loop(critic):
                critic = {**critic, "success": False, "error_code": "repetition_loop"}

        if cancelled():
            return cancelled_result()
        critic_success = bool(critic and critic.get("success"))
        pipeline_stages = (["explorer"] if plan.get("explorer") else ["deterministic-explorer"]) + (["worker"] if need_worker else [])
        if critic_success:
            pipeline_stages.append("critic")

        worker_structured = worker.get("structured") if isinstance(worker.get("structured"), dict) else None
        canonical_text = str(worker_structured.get("summary", "") if worker_structured else worker.get("text", ""))
        if worker_structured and worker_structured.get("actions"):
            canonical_text += "\nACTIONS: " + json_dumps(worker_structured.get("actions"), ensure_ascii=False, separators=(",", ":"))
        if critic and critic.get("success"):
            critic_structured = critic.get("structured") if isinstance(critic.get("structured"), dict) else None
            critic_text = str(critic_structured.get("summary", "") if critic_structured else critic.get("text", ""))
            if "NO_MATERIAL_ISSUE" not in critic_text.upper() and critic_text:
                canonical_text += "\n\nLOCAL CRITIC:\n" + critic_text
        original_text_chars = len(canonical_text)
        text_truncated = bool(self.max_final_chars and original_text_chars > self.max_final_chars)
        if text_truncated:
            canonical_text = canonical_text[:self.max_final_chars]

        result = {
            "success": True,
            "complete": False,
            "advisory_only": True,
            "result_kind": "advisory_answer",
            "coverage": {"complete": False, "requested_output": task,
                         "unresolved": ["Validate the proposed conclusion against its connected sources and applicable checks."]},
            "text": canonical_text,
            **({"output_truncated": True, "original_text_chars": original_text_chars} if text_truncated else {}),
            "tool_evidence": {
                **({"explorer": _stage_tool_evidence(explorer)} if plan.get("explorer") else {}),
                **({"worker": _stage_tool_evidence(worker)} if need_worker else {}),
                **({"critic": _stage_tool_evidence(critic)} if critic else {}),
            },
            "canonical": {
                "task": task,
                "route": route,
                "risk": impact.get("risk", {}) if isinstance(impact, dict) else {},
                "plan": plan,
                "code_index": {k: graph.get(k) for k in ("terms", "symbols", "references", "edges", "confidence") if isinstance(graph, dict) and k in graph},
                "deterministic": {k: deterministic.get(k) for k in ("intent", "confidence", "facts", "dependencies", "scripts", "test_candidates", "evidence") if isinstance(deterministic, dict) and k in deterministic},
                "explorer": {"model": explorer.get("model"), "cache_hit": explorer.get("stage_cache_hit", False)},
                "worker": {"used": need_worker, "model": worker.get("model"), "cache_hit": worker.get("stage_cache_hit", False)},
                "critic": {"used": bool(critic), "success": critic_success if critic else None, "model": critic.get("model") if critic else None, "cache_hit": critic.get("stage_cache_hit", False) if critic else False},
                "structured": {"explorer": explorer.get("structured"), "worker": worker.get("structured"), "critic": critic.get("structured") if critic else None},
                **({"task_products": products} if products else {}),
            },
            "repo_context": {
                "root": packed.get("root"), "evidence": packed.get("evidence", []),
                "local_context_tokens": packed.get("estimated_tokens", 0), "semantic_used": packed.get("semantic_used", False), "context_source": packed.get("context_source", "hybrid"),
                "scanned_files": packed.get("scanned_files", 0),
            },
            "impact": {k: impact.get(k) for k in ("changed_files", "suggested_tests", "risk") if isinstance(impact, dict) and k in impact},
            "pipeline": {
                "mode": mode,
                "degraded": bool(explorer_failure or (need_critic and not critic_success)),
                "failed_stage": "critic" if need_critic and not critic_success else "explorer" if explorer_failure else None,
                **({"explorer_failure": explorer_failure} if explorer_failure else {}),
                "verification_incomplete": bool(need_critic and not critic_success),
                "confidence": plan.get("confidence"),
                "stages": pipeline_stages,
            },
        }
        return result

    def stats(self) -> dict[str, Any]:
        return {
            "enabled": self.enabled, "runs": self.runs, "worker_runs": self.worker_runs, "refine_runs": self.refine_runs, "critic_runs": self.critic_runs,
            "tool_agent": self.tool_agent.stats() if self.tool_agent is not None else {"enabled": False},
            "cache": self.cache.cache.stats() if hasattr(self.cache.cache, "stats") else {},
            "singleflight": {"hits": self.cache.hits, "misses": self.cache.misses, "coalesced_waiters": self.cache.coalesced_waiters},
        }
