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
