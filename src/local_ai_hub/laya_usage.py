"""Low-cardinality operational usage, separate from Laya's model output."""
from __future__ import annotations

import json
from typing import Any

from .laya_decisions import DecisionCategory

_OUTCOMES = {"suggested", "cached", "unavailable", "not_eligible", "applied", "accepted_unchanged", "declined"}
_REASONS = {"explicit_model", "no_repository", "no_evidence", "unverified_evidence", "no_alternatives",
            "runtime_unavailable", "invalid_suggestion", "quality_policy", "same_as_baseline", "changed_route",
            "changed_budget", "selected_retrieval", "retrieval_failed", "guidance", "provider", "cache"}


def record_laya_usage(services: Any, category: str, outcome: str, reason: str) -> None:
    """One bounded status event at an actual advisory boundary, never on a poll."""
    if (not all(isinstance(item, str) for item in (category, outcome, reason))
            or category not in {item.value for item in DecisionCategory} or outcome not in _OUTCOMES or reason not in _REASONS):
        return
    record = getattr(getattr(services, "telemetry", None), "record_snapshot", None)
    if callable(record):
        try:
            record("laya_advisory_usage", {"category": category, "outcome": outcome, "reason": reason})
        except Exception:
            pass


def summarize_laya_usage(rows: list[tuple[Any, ...]]) -> dict[str, Any]:
    by_category: dict[str, dict[str, int]] = {}
    reasons: dict[str, int] = {}
    valid = 0
    categories = {item.value for item in DecisionCategory}
    for (raw,) in rows[:1000]:
        try:
            row = json.loads(raw)
            category, outcome, reason = row["category"], row["outcome"], row["reason"]
            if set(row) != {"category", "outcome", "reason"} or category not in categories or outcome not in _OUTCOMES or reason not in _REASONS:
                continue
        except (ValueError, KeyError, TypeError):
            continue
        counts = by_category.setdefault(category, {})
        counts[outcome] = counts.get(outcome, 0) + 1
        reasons[reason] = reasons.get(reason, 0) + 1
        valid += 1
    return {"available": bool(valid), "records": valid, "by_category": by_category,
            "reason_counts": reasons, "truncated": len(rows) > 1000}


def laya_retrieval_backend_observed(pack: Any, strategy: str) -> bool:
    """An advisory was applied only when its chosen backend actually ran.

    This is execution evidence, not proof that relevance or quality improved.
    Other unavailable backends need not erase a genuinely observed selection.
    """
    backend = {"ast_symbol": "code_index", "lexical_bm25": "lexical", "semantic_hnsw": "rag"}.get(strategy)
    if (backend is None or not isinstance(pack, dict) or pack.get("success") is not True
            or not isinstance(pack.get("context"), str) or not pack["context"].strip()
            or not isinstance(pack.get("evidence"), list) or not pack["evidence"]
            or pack.get("fallback_from") or pack.get("context_source") == "deterministic-fast-fallback"):
        return False
    retrieval = pack.get("retrieval")
    if not isinstance(retrieval, dict):
        return False
    states, fallbacks = retrieval.get("backend_states"), retrieval.get("fallbacks")
    if not isinstance(states, dict) or states.get(backend) != "used" or not isinstance(fallbacks, list):
        return False
    if any(not isinstance(item, dict) or item.get("backend") == backend for item in fallbacks):
        return False
    return backend != "rag" or pack.get("semantic_used") is True


def bind_laya_observation(destination: dict[str, str], result: Any, category: str, suggestion: str) -> None:
    """Keep only opaque identity from a freshly executed, validated advisory."""
    import re
    from collections.abc import Mapping

    destination.clear()
    if category != "retrieval_strategy" or suggestion not in {"ast_graph", "lexical_bm25", "dense_rag", "hybrid"}:
        return
    decision = result.get("decision") if isinstance(result, Mapping) else None
    if not isinstance(decision, Mapping) or decision.get("category") != category:
        return
    decision_id = decision.get("decision_id")
    if not isinstance(decision_id, str) or re.fullmatch(r"laya_[0-9a-f]{32}", decision_id) is None:
        return
    destination.update(decision_id=decision_id, suggestion=suggestion)
    candidate = result.get("candidate")
    candidate_id = candidate.get("candidate_id") if isinstance(candidate, Mapping) else None
    if isinstance(candidate_id, str) and re.fullmatch(r"[A-Za-z0-9_.:-]{1,128}", candidate_id):
        destination["candidate_id"] = candidate_id
    runtime = result.get("runtime")
    revision = runtime.get("revision") if isinstance(runtime, Mapping) else None
    if isinstance(revision, str) and re.fullmatch(r"[A-Za-z0-9_.:-]{1,128}", revision):
        destination["model_revision"] = revision


def record_verified_retrieval_receipt(
    services: Any, observation: dict[str, str], *, root: str, request_identity: dict[str, Any],
    baseline: dict[str, Any], applied: dict[str, Any], baseline_seconds: float, applied_seconds: float,
) -> None:
    """Record actual paired evidence parity; never convert a model suggestion into a label.

    This is internal measurement at the actual retrieval boundary, not a caller
    assertion of relevance. Both packs must resolve against current local source.
    No text, paths, query, evidence bodies or task/session identifiers are stored.
    """
    import math
    import re
    from .cache import stable_hash

    if (re.fullmatch(r"laya_[0-9a-f]{32}", observation.get("decision_id", "")) is None
            or observation.get("suggestion") not in {"ast_graph", "lexical_bm25", "dense_rag"}):
        return
    if not all(type(seconds) in (float, int) and math.isfinite(seconds) and seconds >= 0
               for seconds in (baseline_seconds, applied_seconds)):
        return
    record = getattr(getattr(services, "telemetry", None), "record_snapshot", None)
    get_many = getattr(getattr(services, "evidence_store", None), "get_many", None)
    if not callable(record) or not callable(get_many):
        return

    def identities(pack: dict[str, Any]) -> list[str] | None:
        evidence = pack.get("evidence")
        if pack.get("success") is not True or not isinstance(evidence, list) or not 1 <= len(evidence) <= 64:
            return None
        if not isinstance(pack.get("context"), str) or not pack["context"].strip():
            return None
        ids = [row.get("evidence_id") if isinstance(row, dict) else None for row in evidence]
        if not all(isinstance(item, str) and item for item in ids):
            return None
        return ids

    try:
        before_ids, after_ids = identities(baseline), identities(applied)
        if before_ids is None or after_ids is None:
            return
        unique = list(dict.fromkeys([*before_ids, *after_ids]))
        # Bounded by the actual pack sizes; re-resolve both after execution so
        # stale source or a concurrent edit cannot become a verified receipt.
        for start in range(0, len(unique), 64):
            requested = unique[start:start + 64]
            rows = get_many(requested, verify=True, root=root)
            if not isinstance(rows, list) or len(rows) != len(requested) or not all(
                isinstance(row, dict) and row.get("success") is True and row.get("root") == root
                and row.get("evidence_id") == expected and row.get("stale") is False
                and row.get("source_verified") is True
                for row, expected in zip(rows, requested, strict=True)
            ):
                return
        baseline_context_hash = stable_hash(baseline["context"])
        applied_context_hash = stable_hash(applied["context"])
        same_evidence = before_ids == after_ids
        same_context = baseline_context_hash == applied_context_hash
        # Ordered evidence and context equality establish exact output parity,
        # not relevance for a changed result or superiority across all routes.
        record("laya_verified_retrieval_receipt", {
            "decision_id": observation["decision_id"],
            "candidate_id": observation.get("candidate_id"),
            "model_revision": observation.get("model_revision"),
            "repository_scope_sha256": stable_hash(root),
            "request_sha256": stable_hash({"root": root, "identity": request_identity}),
            "baseline_strategy": "hybrid", "applied_strategy": observation["suggestion"],
            "baseline_evidence_sha256": stable_hash(before_ids), "applied_evidence_sha256": stable_hash(after_ids),
            "baseline_context_sha256": baseline_context_hash, "applied_context_sha256": applied_context_hash,
            "baseline_evidence_count": len(before_ids), "applied_evidence_count": len(after_ids),
            "same_ordered_evidence": same_evidence, "same_context": same_context,
            "baseline_ms": round(baseline_seconds * 1000, 3), "applied_ms": round(applied_seconds * 1000, 3),
            "baseline_cache_hit": baseline.get("cache_hit") if type(baseline.get("cache_hit")) is bool else None,
            "applied_cache_hit": applied.get("cache_hit") if type(applied.get("cache_hit")) is bool else None,
            "baseline_degraded": baseline.get("degraded") is True,
            "applied_degraded": applied.get("degraded") is True,
            "verification": "exact_current_evidence", "gold_eligible": False,
        })
    except Exception:
        # Receipt collection is advisory-only and cannot break retrieval.
        return
