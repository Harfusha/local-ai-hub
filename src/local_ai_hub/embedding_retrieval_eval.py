"""Deterministic scoring primitives shared by embedding candidate evaluators."""
from __future__ import annotations

import math
from typing import Any


def _finite_number(value: Any) -> bool:
    if type(value) not in (int, float):
        return False
    try:
        return math.isfinite(float(value))
    except (OverflowError, ValueError):
        return False


def rank_embedding_vectors(query_vector: Any, documents: list[dict[str, Any]],
                           document_vectors: list[Any]) -> list[tuple[float, str]]:
    """Rank one query against already verified vectors from any candidate owner."""
    if (type(documents) is not list or not documents or type(document_vectors) is not list
            or len(documents) != len(document_vectors) or type(query_vector) is not list
            or not query_vector or len(query_vector) > 4096):
        raise ValueError("embedding result is incomplete")
    dimension = len(query_vector)

    def valid_vector(vector: Any) -> bool:
        return (type(vector) is list and len(vector) == dimension
                and all(_finite_number(value) for value in vector))

    if not valid_vector(query_vector) or any(not valid_vector(row) for row in document_vectors):
        raise ValueError("query and document embedding dimensions or values are invalid")
    query_values = [float(value) for value in query_vector]
    query_norm = math.hypot(*query_values)
    if not math.isfinite(query_norm) or query_norm == 0:
        raise ValueError("query embedding output is invalid")
    scored: list[tuple[float, str]] = []
    seen: set[str] = set()
    for doc, candidate in zip(documents, document_vectors, strict=True):
        document_id = doc.get("document_id") if type(doc) is dict else None
        if type(document_id) is not str or not document_id or document_id in seen:
            raise ValueError("candidate document identity is invalid")
        seen.add(document_id)
        document_values = [float(value) for value in candidate]
        document_norm = math.hypot(*document_values)
        if not math.isfinite(document_norm) or document_norm == 0:
            raise ValueError("document embedding output is invalid")
        score = math.fsum((a / query_norm) * (b / document_norm)
                          for a, b in zip(query_values, document_values, strict=True))
        if not math.isfinite(score):
            raise ValueError("embedding output contains invalid values")
        scored.append((score, document_id))
    scored.sort(key=lambda item: (-item[0], item[1]))
    return scored


def retrieval_metrics(cases: list[dict[str, Any]], ranked: dict[str, list[str]], *,
                      full_relevance: bool) -> dict[str, float]:
    """Score explicit query judgments against exact deterministic rankings."""
    if (type(cases) is not list or not cases or type(ranked) is not dict
            or type(full_relevance) is not bool):
        raise ValueError("retrieval scoring inputs are incomplete")
    case_ids: set[str] = set()
    prefix = "" if full_relevance else "known_"
    sums = {prefix + name: 0.0 for name in ("recall_at_5", "recall_at_10", "mrr")}
    if full_relevance:
        sums["ndcg_at_10"] = 0.0
    for case in cases:
        if type(case) is not dict:
            raise ValueError("retrieval case is invalid")
        case_id, relevant = case.get("case_id"), case.get("relevant_document_ids")
        if (type(case_id) is not str or not case_id or case_id in case_ids
                or type(relevant) is not list or not relevant
                or any(type(item) is not str or not item for item in relevant)
                or len(set(relevant)) != len(relevant)):
            raise ValueError("retrieval case identity or labels are invalid")
        case_ids.add(case_id)
        rows = ranked.get(case_id)
        if (type(rows) is not list or not rows or any(type(item) is not str or not item for item in rows)
                or len(set(rows)) != len(rows) or not set(relevant).issubset(rows)):
            raise ValueError("retrieval ranking is incomplete or inconsistent with labels")
        ranks = {item: index for index, item in enumerate(rows, 1)}
        hits = sorted(ranks[item] for item in relevant)
        sums[prefix + "recall_at_5"] += sum(rank <= 5 for rank in hits) / len(relevant)
        sums[prefix + "recall_at_10"] += sum(rank <= 10 for rank in hits) / len(relevant)
        sums[prefix + "mrr"] += 1 / hits[0] if hits else 0.0
        if full_relevance:
            dcg = sum(1 / math.log2(rank + 1) for rank in hits if rank <= 10)
            ideal = sum(1 / math.log2(rank + 1) for rank in range(1, min(len(relevant), 10) + 1))
            sums["ndcg_at_10"] += dcg / ideal if ideal else 0.0
    if set(ranked) != case_ids:
        raise ValueError("retrieval rankings contain missing or extra cases")
    return {name: value / len(cases) for name, value in sums.items()}


def retrieval_metrics_by_language(cases: list[dict[str, Any]], ranked: dict[str, list[str]], *,
                                  full_relevance: bool) -> dict[str, dict[str, float]]:
    languages = sorted({case.get("language") for case in cases})
    case_ids = {case.get("case_id") for case in cases if type(case) is dict}
    if (any(type(language) is not str or not language for language in languages)
            or len(case_ids) != len(cases) or set(ranked) != case_ids):
        raise ValueError("retrieval case or ranking set is invalid")
    result = {}
    for language in languages:
        selected = [case for case in cases if case["language"] == language]
        selected_ranked = {case["case_id"]: ranked[case["case_id"]] for case in selected}
        result[language] = retrieval_metrics(selected, selected_ranked, full_relevance=full_relevance)
    return result


def evaluate_retrieval_vectors(documents: list[dict[str, Any]], document_vectors: list[Any],
                               cases: list[dict[str, Any]], query_vectors: dict[str, Any], *,
                               full_relevance: bool = True) -> dict[str, Any]:
    """Produce ranks and exact aggregate/per-language metrics from owned vectors."""
    if (type(cases) is not list or type(query_vectors) is not dict
            or any(type(case) is not dict for case in cases)):
        raise ValueError("retrieval evaluation inputs are invalid")
    case_ids = [case.get("case_id") for case in cases]
    if (any(type(case_id) is not str or not case_id for case_id in case_ids)
            or len(set(case_ids)) != len(case_ids) or set(query_vectors) != set(case_ids)):
        raise ValueError("retrieval query vector identity is invalid")
    ranked = {
        case["case_id"]: [document_id for _, document_id in rank_embedding_vectors(
            query_vectors[case["case_id"]], documents, document_vectors)]
        for case in cases
    }
    return {"ranked_document_ids": ranked,
            "retrieval_metrics": retrieval_metrics(cases, ranked, full_relevance=full_relevance),
            "retrieval_metrics_by_query_language": retrieval_metrics_by_language(
                cases, ranked, full_relevance=full_relevance),
            "retrieval_judgment_scope": "full_relevance" if full_relevance else "known_positive_only"}
