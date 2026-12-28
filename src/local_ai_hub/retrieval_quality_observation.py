"""Explicit evaluation against an existing, source-verified human review."""
from __future__ import annotations

import math
import re
from typing import Any


def record_reviewed_quality(telemetry: Any, store: Any, policy: Any, root: str,
                            candidate_id: str, query: str, ranked_ids: list[str], *,
                            trace_id: str = "", k: int = 5) -> dict[str, Any]:
    """Evaluate only the reviewed candidate slate. Caller supplies actual ranked IDs."""
    if type(k) is not int or not 1 <= k <= 128 or not isinstance(ranked_ids, list) or len(ranked_ids) > 128:
        raise ValueError("invalid ranking or k")
    if trace_id and not re.fullmatch(r"[0-9a-f]{32}", trace_id):
        raise ValueError("invalid retrieval trace ID")
    candidate = store.get(policy, root, candidate_id)
    review = candidate.get("review") or {}
    if candidate.get("status") != "reviewed" or review.get("query") != query:
        return {"available": False, "reason": "review_or_query_mismatch"}
    labels = review.get("judgments") or {}
    if (not isinstance(labels, dict) or any(type(x) is not str for x in ranked_ids)
            or len(set(ranked_ids)) != len(ranked_ids)):
        raise ValueError("invalid ranked document IDs")
    ranked = ranked_ids[:k]
    relevant = {key for key, label in labels.items() if label == "relevant"}
    judged = sum(labels.get(key) in {"relevant", "nonrelevant"} for key in ranked)
    complete = judged == len(ranked) and all(label in {"relevant", "nonrelevant"} for label in labels.values())
    metrics: dict[str, Any] = {"available": complete and bool(relevant), "k": k,
                                "judged": judged, "returned": len(ranked), "scope": "reviewed_slate"}
    if metrics["available"]:
        hits = [i for i, key in enumerate(ranked, 1) if key in relevant]
        dcg = sum(1 / math.log2(i + 1) for i in hits)
        ideal = sum(1 / math.log2(i + 1) for i in range(1, min(k, len(relevant)) + 1))
        metrics.update(precision_at_k=len(hits) / k,
                       recall_at_k=len(hits) / len(relevant),
                       reciprocal_rank=1 / hits[0] if hits else 0.0, ndcg_at_k=dcg / ideal)
    else:
        metrics["reason"] = "incomplete_or_no_positive_labels"
    if telemetry is not None and getattr(telemetry, "mode", None) not in {"off", "minimal", "unavailable"}:
        try:
            telemetry.record_snapshot("retrieval_quality", {**metrics, "trace_id": trace_id})
        except Exception:
            pass
    return metrics
