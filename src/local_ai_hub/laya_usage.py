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
