"""Directions and conservative comparisons for recipe benchmark measurements."""
from __future__ import annotations

from collections.abc import Mapping, Sequence
import hashlib
import json
import math
from statistics import median
from typing import Any

METRIC_DIRECTIONS = {
    "quality_score": 1,
    "duration_ms": -1,
    "energy_j": -1,
    "peak_memory_mib": -1,
    "peak_vram_mib": -1,
    "ttft_ms": -1,
    "throughput_per_second": 1,
    "cold_start_ms": -1,
    "warm_start_ms": -1,
}
OPTIONAL_METRICS = tuple(key for key in METRIC_DIRECTIONS if key not in {"quality_score", "duration_ms"})
PRIORITY_METRICS = {
    "quality": "quality_score", "speed": "duration_ms", "ram": "peak_memory_mib",
    "vram": "peak_vram_mib", "energy": "energy_j",
}


def metric_number(value: Any) -> bool:
    return type(value) in (int, float) and math.isfinite(value) and value >= 0


def priority_metric_value(row: Mapping[str, Any], priority: str, *, quality_key: str = "quality_score") -> float:
    """Lower is better; absent or invalid measurements sort last."""
    key = quality_key if priority == "quality" else PRIORITY_METRICS[priority]
    value = row.get(key)
    if not metric_number(value):
        return math.inf
    return -value if priority == "quality" else value


def dominates(left: Mapping[str, Any], right: Mapping[str, Any]) -> bool:
    """Require equal measured dimensions. Unknown values never imply superiority."""
    left_keys = {key for key in METRIC_DIRECTIONS if metric_number(left.get(key))}
    right_keys = {key for key in METRIC_DIRECTIONS if metric_number(right.get(key))}
    if left_keys != right_keys or not {"quality_score", "duration_ms"} <= left_keys:
        return False
    a = [left[key] * direction for key, direction in METRIC_DIRECTIONS.items() if key in left_keys]
    b = [right[key] * direction for key, direction in METRIC_DIRECTIONS.items() if key in right_keys]
    return all(x >= y for x, y in zip(a, b)) and any(x > y for x, y in zip(a, b))


def aggregate_optional(rows: Sequence[Mapping[str, Any]]) -> dict[str, float | None]:
    """Use worst observed peaks and median timings; incomplete dimensions stay unknown."""
    result = {}
    for key in OPTIONAL_METRICS:
        values = [row.get(key) for row in rows]
        result[key] = (max(values) if key in {"peak_memory_mib", "peak_vram_mib"} else median(values)
                       ) if values and all(metric_number(value) for value in values) else None
    return result


def evaluate_retrieval_rankings(dataset: Mapping[str, Any], rankings: Mapping[str, Any], *,
                                metric: str, k: int) -> dict[str, Any]:
    """Score rankings against pinned judgments; count false hits and misses within top-k."""
    if (type(metric) is not str or metric not in {"recall_at_k", "ndcg_at_k", "mean_reciprocal_rank"}
            or type(k) is not int or not 1 <= k <= 128
            or not isinstance(dataset, Mapping) or not isinstance(rankings, Mapping)):
        raise ValueError("recipe_retrieval_evaluation_invalid")
    corpus = dataset.get("corpus_sha256")
    queries = dataset.get("queries")
    if (type(corpus) is not str or len(corpus) != 64 or any(c not in "0123456789abcdef" for c in corpus)
            or not isinstance(queries, list) or not queries or len(queries) > 10000):
        raise ValueError("recipe_retrieval_dataset_invalid")
    scores = {}
    true_positives_at_k = false_inclusions_at_k = false_omissions_at_k = 0
    retrieved_at_k = relevant_total = 0
    for query in queries:
        if not isinstance(query, Mapping):
            raise ValueError("recipe_retrieval_dataset_invalid")
        qid, text, judgments = query.get("id"), query.get("query"), query.get("judgments")
        if (type(qid) is not str or not qid.strip() or qid in scores or type(text) is not str or not text.strip()
                or not isinstance(judgments, Mapping) or not judgments
                or any(type(key) is not str or not key or type(label) is not bool
                       for key, label in judgments.items())):
            raise ValueError("recipe_retrieval_dataset_invalid")
        relevant = {key for key, label in judgments.items() if label}
        ranked = rankings.get(qid)
        if (not relevant or not isinstance(ranked, list) or len(ranked) != min(k, len(judgments))
                or any(type(key) is not str or key not in judgments for key in ranked)
                or len(set(ranked)) != len(ranked)):
            raise ValueError("recipe_retrieval_ranking_incomplete")
        hits = [index for index, key in enumerate(ranked, 1) if key in relevant]
        true_positives_at_k += len(hits)
        false_inclusions_at_k += sum(not judgments[key] for key in ranked)
        false_omissions_at_k += len(relevant) - len(hits)
        retrieved_at_k += len(ranked)
        relevant_total += len(relevant)
        if metric == "recall_at_k":
            score = len(hits) / len(relevant)
        elif metric == "mean_reciprocal_rank":
            score = 1 / hits[0] if hits else 0.0
        else:
            ideal = sum(1 / math.log2(i + 1) for i in range(1, min(k, len(relevant)) + 1))
            score = sum(1 / math.log2(i + 1) for i in hits) / ideal
        scores[qid] = score
    if set(rankings) != set(scores):
        raise ValueError("recipe_retrieval_ranking_incomplete")
    raw = json.dumps(dataset, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()
    return {"dataset_sha256": hashlib.sha256(raw).hexdigest(), "metric": metric, "k": k,
            "query_count": len(scores), "complete": True, "score": sum(scores.values()) / len(scores),
            "true_positives_at_k": true_positives_at_k,
            "false_inclusions_at_k": false_inclusions_at_k,
            "false_omissions_at_k": false_omissions_at_k,
            "precision_at_k": true_positives_at_k / retrieved_at_k if retrieved_at_k else 0.0,
            "recall_at_k": true_positives_at_k / relevant_total if relevant_total else 0.0,
            "native_qualification_proven": False}
