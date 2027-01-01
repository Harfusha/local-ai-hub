"""Deterministic scoring primitives shared by embedding candidate evaluators."""
from __future__ import annotations

import math
import hashlib
import json
import re
from collections.abc import Iterable, Iterator
from operator import mul
from typing import Any


def _finite_number(value: Any) -> bool:
    if type(value) not in (int, float):
        return False
    try:
        return math.isfinite(float(value))
    except (OverflowError, ValueError):
        return False


def parse_heldout_retrieval_dataset(raw: bytes) -> tuple[dict[str, Any], str]:
    """Parse strict document-scope holdout and bind exact source bytes."""
    if type(raw) is not bytes or not 1 <= len(raw) <= 3_000_000:
        raise ValueError("held-out dataset size is invalid")

    def object_without_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("held-out dataset has duplicate JSON keys")
            result[key] = value
        return result

    dataset = json.loads(raw.decode("utf-8"), object_pairs_hook=object_without_duplicate_keys)
    top_keys = {"schema", "held_out", "operator_id", "dataset_role", "label_scope", "documents", "cases"}
    if (type(dataset) is not dict or set(dataset) - top_keys
            or dataset.get("schema") not in ("embedding_retrieval_dataset.v1", "embedding_retrieval_dataset.v2")
            or dataset.get("held_out") is not True
            or dataset.get("dataset_role") != "holdout"
            or dataset.get("label_scope") != "document"
            or type(dataset.get("operator_id")) is not str or not dataset["operator_id"].strip()
            or len(dataset["operator_id"]) > 128
            or any(ord(char) < 0x20 for char in dataset["operator_id"])):
        raise ValueError("dataset must be an operator-attested document holdout")
    documents, cases = dataset.get("documents"), dataset.get("cases")
    if (type(documents) is not list or not 1 <= len(documents) <= 80
            or type(cases) is not list or not 1 <= len(cases) <= 80):
        raise ValueError("held-out dataset request counts are invalid")
    document_ids: set[str] = set()
    document_inputs: set[tuple[str, str]] = set()
    for row in documents:
        if (type(row) is not dict or set(row) != {"document_id", "text", "language"}
                or type(row["document_id"]) is not str or not row["document_id"].strip()
                or len(row["document_id"]) > 128
                or any(ord(char) < 0x20 for char in row["document_id"])
                or row["document_id"] in document_ids or type(row["text"]) is not str
                or not row["text"].strip() or "\x00" in row["text"]
                or len(row["text"].encode("utf-8")) > 16_384 or type(row["language"]) is not str
                or re.fullmatch(r"[a-z][a-z0-9-]{0,62}", row["language"]) is None):
            raise ValueError("held-out document row is invalid")
        document_input = (row["language"], " ".join(row["text"].split()))
        if document_input in document_inputs:
            raise ValueError("held-out document inputs must be distinct per language")
        document_inputs.add(document_input)
        document_ids.add(row["document_id"])
    case_ids: set[str] = set()
    query_inputs: set[tuple[str, str]] = set()
    for row in cases:
        allowed = {"case_id", "text", "language", "relevant_document_ids", "judged_negative_document_ids"}
        if dataset["schema"] == "embedding_retrieval_dataset.v2":
            allowed.add("content_type")
        relevant = row.get("relevant_document_ids") if type(row) is dict else None
        negative = row.get("judged_negative_document_ids") if type(row) is dict else None
        if (type(row) is not dict or set(row) != allowed
                or type(row["case_id"]) is not str or not row["case_id"].strip()
                or len(row["case_id"]) > 128
                or any(ord(char) < 0x20 for char in row["case_id"])
                or row["case_id"] in case_ids or type(row["text"]) is not str
                or not row["text"].strip() or "\x00" in row["text"]
                or len(row["text"].encode("utf-8")) > 16_384 or type(row["language"]) is not str
                or re.fullmatch(r"[a-z][a-z0-9-]{0,62}", row["language"]) is None
                or type(relevant) is not list or not relevant
                or type(negative) is not list
                or any(type(item) is not str for item in [*relevant, *negative])
                or len(set(relevant)) != len(relevant) or len(set(negative)) != len(negative)
                or set(relevant) & set(negative) or set(relevant) | set(negative) != document_ids):
            raise ValueError("held-out case row must fully judge the document pool")
        if dataset["schema"] == "embedding_retrieval_dataset.v2" and row["content_type"] not in ("code", "text"):
            raise ValueError("held-out query content type must be code or text")
        query_input = (row["language"], " ".join(row["text"].split()))
        if query_input in query_inputs:
            raise ValueError("held-out query inputs must be distinct per language")
        query_inputs.add(query_input)
        case_ids.add(row["case_id"])
    languages = {row["language"] for row in cases}
    if languages != {"cs", "en"} or {row["language"] for row in documents} != languages:
        raise ValueError("held-out dataset must cover Czech and English")
    for language in languages:
        if sum(row["language"] == language for row in documents) < 20:
            raise ValueError("held-out language has fewer than 20 document inputs")
    for language in {row["language"] for row in documents}:
        if sum(row["language"] == language for row in cases) < 20:
            raise ValueError("held-out language has fewer than 20 query inputs")
    if dataset["schema"] == "embedding_retrieval_dataset.v2":
        for language in languages:
            if {row["content_type"] for row in cases if row["language"] == language} != {"code", "text"}:
                raise ValueError("held-out language must cover code and text queries")
    return dataset, hashlib.sha256(raw).hexdigest()


def _unit_vector(vector: Any, role: str) -> list[float]:
    if (type(vector) is not list or not vector or len(vector) > 4096
            or not all(_finite_number(value) for value in vector)):
        raise ValueError("query and document embedding dimensions or values are invalid")
    values = [float(value) for value in vector]
    norm = math.hypot(*values)
    if not math.isfinite(norm) or norm == 0:
        raise ValueError(f"{role} embedding output is invalid")
    return [value / norm for value in values]


def _unit_documents(documents: list[dict[str, Any]], document_vectors: list[Any]
                    ) -> Iterator[tuple[str, list[float]]]:
    if (type(documents) is not list or not documents or type(document_vectors) is not list
            or len(documents) != len(document_vectors)):
        raise ValueError("embedding result is incomplete")
    seen: set[str] = set()
    for doc, candidate in zip(documents, document_vectors, strict=True):
        document_id = doc.get("document_id") if type(doc) is dict else None
        if type(document_id) is not str or not document_id or document_id in seen:
            raise ValueError("candidate document identity is invalid")
        seen.add(document_id)
        yield document_id, _unit_vector(candidate, "document")


def _rank_documents(query_vector: Any, documents: Iterable[tuple[str, list[float]]]) -> list[tuple[float, str]]:
    query = _unit_vector(query_vector, "query")
    scored: list[tuple[float, str]] = []
    for document_id, vector in documents:
        if len(query) != len(vector):
            raise ValueError("query and document embedding dimensions or values are invalid")
        score = math.fsum(map(mul, query, vector))
        if not math.isfinite(score):
            raise ValueError("embedding output contains invalid values")
        scored.append((score, document_id))
    scored.sort(key=lambda item: (-item[0], item[1]))
    return scored


def rank_embedding_vectors(query_vector: Any, documents: list[dict[str, Any]],
                           document_vectors: list[Any]) -> list[tuple[float, str]]:
    """Rank one query without retaining the normalized document pool."""
    return _rank_documents(query_vector, _unit_documents(documents, document_vectors))


def retrieval_metrics(cases: list[dict[str, Any]], ranked: dict[str, list[str]], *,
                      full_relevance: bool) -> dict[str, float]:
    """Score explicit query judgments against exact deterministic rankings."""
    if (type(cases) is not list or not cases or type(ranked) is not dict
            or type(full_relevance) is not bool):
        raise ValueError("retrieval scoring inputs are incomplete")
    # A caller's requested scope is not proof that the complete ranked corpus
    # has exhaustive labels. Downgrade to known-positive metrics unless every
    # ranked row is covered by disjoint positive and judged-negative labels.
    if full_relevance:
        def exhaustive(case: Any) -> bool:
            if type(case) is not dict:
                return False
            case_id = case.get("case_id")
            relevant = case.get("relevant_document_ids")
            negative = case.get("judged_negative_document_ids")
            unjudged = case.get("unjudged_document_ids", [])
            rows = ranked.get(case_id) if type(case_id) is str else None
            if (type(relevant) is not list or type(negative) is not list
                    or type(unjudged) is not list or unjudged or type(rows) is not list
                    or any(type(item) is not str or not item for item in relevant + negative + rows)):
                return False
            positives, negatives = set(relevant), set(negative)
            return (len(positives) == len(relevant) and len(negatives) == len(negative)
                    and positives.isdisjoint(negatives) and positives | negatives == set(rows))

        full_relevance = all(exhaustive(case) for case in cases)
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
    groups: dict[str, list[dict[str, Any]]] = {}
    for case in cases:
        language = case.get("language") if type(case) is dict else None
        if type(language) is not str or not language:
            raise ValueError("retrieval case or ranking set is invalid")
        groups.setdefault(language, []).append(case)
    case_ids = {case.get("case_id") for case in cases}
    if len(case_ids) != len(cases) or set(ranked) != case_ids:
        raise ValueError("retrieval case or ranking set is invalid")
    result = {}
    for language, selected in sorted(groups.items()):
        selected_ranked = {case["case_id"]: ranked[case["case_id"]] for case in selected}
        result[language] = retrieval_metrics(selected, selected_ranked, full_relevance=full_relevance)
    return result


def retrieval_metrics_by_content_type(cases: list[dict[str, Any]], ranked: dict[str, list[str]], *,
                                      full_relevance: bool) -> dict[str, dict[str, float]]:
    """Score explicitly annotated code/text queries; never infer type from language."""
    if (type(cases) is not list or not cases or type(ranked) is not dict
            or any(type(case) is not dict or case.get("content_type") not in ("code", "text")
                   or type(case.get("case_id")) is not str for case in cases)):
        raise ValueError("retrieval query content types are invalid")
    case_ids = [case["case_id"] for case in cases]
    if len(set(case_ids)) != len(case_ids) or set(ranked) != set(case_ids):
        raise ValueError("retrieval case or ranking set is invalid")
    return {
        content_type: retrieval_metrics(
            [case for case in cases if case["content_type"] == content_type],
            {case["case_id"]: ranked[case["case_id"]] for case in cases
             if case["content_type"] == content_type},
            full_relevance=full_relevance,
        )
        for content_type in sorted({case["content_type"] for case in cases})
    }


def evaluate_retrieval_vectors(documents: list[dict[str, Any]], document_vectors: list[Any],
                               cases: list[dict[str, Any]], query_vectors: dict[str, Any], *,
                               full_relevance: bool = True) -> dict[str, Any]:
    """Produce ranks and exact aggregate/per-language metrics from owned vectors."""
    if (type(cases) is not list or type(query_vectors) is not dict
            or any(type(case) is not dict for case in cases)):
        raise ValueError("retrieval evaluation inputs are invalid")
    case_ids: list[str] = []
    for case in cases:
        case_id = case.get("case_id")
        if type(case_id) is not str or not case_id:
            raise ValueError("retrieval query vector identity is invalid")
        case_ids.append(case_id)
    if len(set(case_ids)) != len(case_ids) or set(query_vectors) != set(case_ids):
        raise ValueError("retrieval query vector identity is invalid")
    # Reuse only within this evaluation. Never cache vectors across owners or runs.
    pool = list(_unit_documents(documents, document_vectors))
    ranked = {
        case_id: [document_id for _, document_id in _rank_documents(query_vectors[case_id], pool)]
        for case_id in case_ids
    }
    return evaluate_retrieval_rankings(cases, ranked, full_relevance=full_relevance)


def evaluate_retrieval_rankings(cases: list[dict[str, Any]], ranked: dict[str, list[str]], *,
                                full_relevance: bool) -> dict[str, Any]:
    """Score the same ordered IDs during owner evaluation and HTTP replay."""
    metrics = retrieval_metrics(cases, ranked, full_relevance=full_relevance)
    result = {"ranked_document_ids": ranked,
              "retrieval_metrics": metrics,
              "retrieval_metrics_by_query_language": retrieval_metrics_by_language(
                  cases, ranked, full_relevance=full_relevance),
              "retrieval_judgment_scope": "full_relevance" if "ndcg_at_10" in metrics else "known_positive_only"}
    if any("content_type" in case for case in cases):
        result["retrieval_metrics_by_query_content_type"] = retrieval_metrics_by_content_type(
            cases, ranked, full_relevance=full_relevance)
    return result
