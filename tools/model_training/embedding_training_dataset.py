"""Independent embedding training, validation and final test data contracts.

The runtime triplet inbox is teacher-labeled evidence, not an independent qrels
set. Keep it intact; the trainer consumes explicit curated partitions only.
This module is CPU-only metadata and ranking scoring, no model or index access.
"""
from __future__ import annotations

from collections import defaultdict
from pathlib import Path
import hashlib
import json
import math
import re
import unicodedata
from typing import Any, Mapping, Sequence

from src.local_ai_hub.training_document_identity import DocumentJudgments, exact_code_identity, exact_document_key

SCHEMA = "embedding_retrieval_dataset.v1"
MAX_DOCUMENTS = 4096
MAX_CASES = 1024
MAX_TEXT_BYTES = 16384
_SHA = re.compile(r"[0-9a-f]{64}\Z")
LABEL_SOURCES = {"human_reviewed", "source_anchored", "public_qrels"}
METRICS = ("hit_at_1", "hit_at_3", "recall_at_5", "recall_at_10", "mrr", "ndcg_at_10")


def _text(value: object, field: str) -> str:
    if not isinstance(value, str) or not value.strip() or len(value.encode("utf-8")) > MAX_TEXT_BYTES:
        raise ValueError(f"missing or oversized {field}")
    return value


def _digest(value: object, field: str) -> str:
    if not isinstance(value, str) or not _SHA.fullmatch(value):
        raise ValueError(f"missing stable source hash {field}")
    return value


def _content(value: str, *, query: bool = False) -> str:
    normalized = " ".join(unicodedata.normalize("NFKC", value).split())
    if query:
        normalized = normalized.casefold()
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def _labels(source: object, reference: object) -> None:
    if not isinstance(source, str) or source not in LABEL_SOURCES:
        raise ValueError("curated source/human/public relevance labels required; model-ranked top/bottom pairs are not independent labels")
    _text(reference, "label_reference")


def _keys() -> dict[str, set[str]]:
    return {key: set() for key in ("project", "query_group", "query_text", "source", "document_text")}


def _size(rows: Any, role: str, maximum: int | None = None) -> list:
    if not isinstance(rows, list) or not rows or (maximum is not None and len(rows) > maximum):
        raise ValueError(f"{role} needs a non-empty bounded list")
    return rows


def validate_train(rows: Any) -> dict[str, set[str]]:
    """Explicit curated train split, with judged negatives and source anchors."""
    keys = _keys()
    ids = set()
    judgments = DocumentJudgments()
    for row in _size(rows, "training triplets"):
        if not isinstance(row, dict) or row.get("split") != "train":
            raise ValueError("training input must contain explicit train rows only")
        identifier = _text(row.get("triplet_id"), "triplet_id")
        if identifier in ids:
            raise ValueError("duplicate training triplet_id")
        ids.add(identifier)
        _labels(row.get("label_source"), row.get("label_reference"))
        code = exact_code_identity(row, row.get("label_source"))
        query_group = _text(row.get("query_group_id"), "query_group_id")
        query_text = _content(_text(row.get("query"), "query"), query=True)
        positive_text = _text(row.get("positive"), "positive")
        negative_text = _text(row.get("negative"), "negative")
        positive, negative = _content(positive_text), _content(negative_text)
        positive_exact, negative_exact = exact_document_key(positive_text), exact_document_key(negative_text)
        if (positive_exact == negative_exact if code else positive == negative):
            raise ValueError("training positive and negative have identical content" if code else
                             "training positive and negative have identical normalized content")
        keys["project"].update((_text(row.get("group_id"), "group_id"),
                                _text(row.get("negative_group_id"), "negative_group_id")))
        keys["source"].update((_digest(row.get("positive_source_sha256"), "positive_source_sha256"),
                               _digest(row.get("negative_source_sha256"), "negative_source_sha256")))
        keys["query_group"].add(query_group)
        keys["query_text"].add(query_text)
        keys["document_text"].update((positive, negative))
        # Same exact text or explicitly linked paraphrase family cannot train
        # one document both as relevant and nonrelevant for that query.
        for group in (f"group:{query_group}", f"text:{query_text}"):
            if (not judgments.record(group, exact=positive_exact, normalized=positive, code=code, relevant=True)
                    or not judgments.record(group, exact=negative_exact, normalized=negative, code=code, relevant=False)):
                raise ValueError("conflicting hard-negative labels for the same query or paraphrase group")
    return keys


def full_candidate_judgments(case: Mapping[str, Any], document_ids: set[str], *, minimum_candidates: int = 3) -> tuple[list[str], set[str], set[str]]:
    """Full-ranking metrics require explicit exhaustive positive/negative judgments.

    Never silently label an absent judgment negative. Positive-only known-anchor
    retrieval uses a separate evaluation contract, not full qrels metrics.
    """
    candidates = case["candidate_document_ids"] if "candidate_document_ids" in case else sorted(document_ids)
    if (not isinstance(candidates, list) or len(candidates) < minimum_candidates
            or any(not isinstance(i, str) or i not in document_ids for i in candidates)
            or len(set(candidates)) != len(candidates)):
        raise ValueError(f"evaluation requires >={minimum_candidates} unique known candidates")
    relevant = case.get("relevant_document_ids")
    negative = case.get("judged_negative_document_ids")
    unknown = case.get("unjudged_document_ids", [])
    if (not isinstance(unknown, list) or unknown
            or any(not isinstance(ids, list) or not ids
                   or any(not isinstance(i, str) for i in ids) or len(set(ids)) != len(ids)
                   for ids in (relevant, negative))):
        raise ValueError("full relevance evaluation requires explicit positive and judged_negative_document_ids; unjudged candidates require a separate known-positive evaluation")
    positives, negatives = set(relevant), set(negative)
    if positives & negatives or positives | negatives != set(candidates):
        raise ValueError("full relevance judgments must be disjoint and cover every candidate exactly")
    return candidates, positives, negatives


def validate_evaluation(dataset: Any, role: str) -> dict[str, set[str]]:
    """True qrels against a frozen unique candidate corpus, not triplet IDs."""
    if (role not in {"validation", "holdout"} or not isinstance(dataset, dict)
            or dataset.get("schema") != SCHEMA or dataset.get("dataset_role") != role
            or dataset.get("held_out") is not (role == "holdout")):
        raise ValueError(f"explicit {role} dataset role required")
    provenance = dataset.get("provenance")
    if not isinstance(provenance, dict):
        raise ValueError("independently judged evaluation provenance required")
    _labels(provenance.get("label_source"), provenance.get("label_reference"))
    keys = _keys()
    documents = _size(dataset.get("documents"), "evaluation documents", MAX_DOCUMENTS)
    cases = _size(dataset.get("cases"), "evaluation cases", MAX_CASES)
    doc_ids = set()
    for row in documents:
        if not isinstance(row, dict):
            raise ValueError("invalid evaluation document")
        identifier = _text(row.get("document_id"), "document_id")
        digest = _content(_text(row.get("text"), "document text"))
        if identifier in doc_ids or digest in keys["document_text"]:
            raise ValueError("duplicate evaluation document ID/content; deduplicate and merge relevance labels first")
        doc_ids.add(identifier)
        keys["document_text"].add(digest)
        keys["project"].add(_text(row.get("group_id"), "document group_id"))
        keys["source"].add(_digest(row.get("source_sha256"), "document source_sha256"))
        _text(row.get("language"), "document language")
    case_ids = set()
    query_texts = set()
    for row in cases:
        if not isinstance(row, dict):
            raise ValueError("invalid evaluation case")
        identifier = _text(row.get("case_id"), "case_id")
        query = _content(_text(row.get("text"), "query text"), query=True)
        if identifier in case_ids or query in query_texts:
            raise ValueError("duplicate evaluation query ID/text; merge its qrels instead")
        case_ids.add(identifier)
        query_texts.add(query)
        keys["query_text"].add(query)
        keys["query_group"].add(_text(row.get("query_group_id"), "query_group_id"))
        keys["project"].add(_text(row.get("group_id"), "query group_id"))
        _text(row.get("language"), "query language")
        full_candidate_judgments(row, doc_ids)
    return keys


def validate_partitions(train: list[dict], validation: dict, holdout: dict) -> dict[str, Any]:
    """Project, paraphrase, exact query/source/document disjoint partitions."""
    groups = {"train": validate_train(train), "validation": validate_evaluation(validation, "validation"),
              "holdout": validate_evaluation(holdout, "holdout")}
    for first, second in (("train", "validation"), ("train", "holdout"), ("validation", "holdout")):
        for field in groups[first]:
            if groups[first][field] & groups[second][field]:
                raise ValueError(f"{field} leakage between {first} and {second}")
    return {"counts": {"train_triplets": len(train), "validation_queries": len(validation["cases"]),
                       "validation_documents": len(validation["documents"]), "holdout_queries": len(holdout["cases"]),
                       "holdout_documents": len(holdout["documents"])},
            "project_group_counts": {role: len(keys["project"]) for role, keys in groups.items()},
            "disjoint": list(_keys()), "label_provenance_is_attested_not_authenticated": True}


def _unique_json(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON key in retrieval dataset")
        result[key] = value
    return result


def load_partitions(train_path: Path, validation_path: Path, holdout_path: Path):
    paths = (train_path, validation_path, holdout_path)
    if len({path.resolve() for path in paths}) != 3:
        raise ValueError("train, validation and final holdout paths must be distinct")
    limits = (256 * 1024**2, 64 * 1024**2, 64 * 1024**2)
    raw = []
    for path, limit in zip(paths, limits):
        with path.open("rb") as stream:
            value = stream.read(limit + 1)
        if len(value) > limit:
            raise ValueError("retrieval dataset exceeds bounded byte limit")
        raw.append(value)
    train = [json.loads(line, object_pairs_hook=_unique_json) for line in raw[0].decode("utf-8").splitlines() if line.strip()]
    validation, holdout = (json.loads(value, object_pairs_hook=_unique_json) for value in raw[1:])
    report = validate_partitions(train, validation, holdout)
    report["sha256"] = {key: hashlib.sha256(value).hexdigest() for key, value in zip(("train", "validation", "holdout"), raw)}
    return train, validation, holdout, report


def evaluate_rankings(dataset: dict, ranked_by_case: Mapping[str, Sequence[str]]) -> dict[str, Any]:
    """Score all labelled relevant docs and never silently omit a case/candidate."""
    cases = dataset["cases"]
    documents = {row["document_id"] for row in dataset["documents"]}
    if set(ranked_by_case) != {row["case_id"] for row in cases}:
        raise ValueError("rankings must cover every evaluation case exactly")
    grouped: dict[str, list[dict[str, float]]] = defaultdict(list)
    per_case = {}
    for case in cases:
        candidate_ids, relevant, _negative = full_candidate_judgments(case, documents)
        candidates = set(candidate_ids)
        ranked = ranked_by_case[case["case_id"]]
        if len(ranked) != len(candidates) or set(ranked) != candidates:
            raise ValueError("ranking must contain every candidate exactly once")
        ranks = [i + 1 for i, identifier in enumerate(ranked) if identifier in relevant]
        ideal = sum(1 / math.log2(i + 2) for i in range(min(10, len(relevant))))
        metric = {"hit_at_1": float(ranks[0] == 1), "hit_at_3": float(ranks[0] <= 3),
                  "recall_at_5": sum(rank <= 5 for rank in ranks) / len(relevant),
                  "recall_at_10": sum(rank <= 10 for rank in ranks) / len(relevant),
                  "mrr": 1 / ranks[0],
                  "ndcg_at_10": sum(1 / math.log2(rank + 1) for rank in ranks if rank <= 10) / ideal}
        grouped["all"].append(metric)
        grouped[case["language"]].append(metric)
        per_case[case["case_id"]] = metric
    return {"by_language": {language: {"queries": len(rows), **{key: sum(r[key] for r in rows) / len(rows) for key in METRICS}}
                            for language, rows in sorted(grouped.items())}, "per_case": per_case}


def compare_metrics(before: dict, after: dict) -> dict[str, Any]:
    """Descriptive paired result, not an automatic activation/quality gate."""
    left, right = before["by_language"], after["by_language"]
    if left.keys() != right.keys() or before["per_case"].keys() != after["per_case"].keys():
        raise ValueError("baseline and candidate evaluation cases differ")
    delta = {language: {key: round(right[language][key] - left[language][key], 6) for key in METRICS} for language in left}
    overall = delta["all"]
    improvement = overall["mrr"] > 0 and overall["hit_at_1"] >= 0
    regression = any(row[key] < 0 for row in delta.values() for key in ("mrr", "recall_at_10"))
    return {"delta_by_language": delta, "outcome": "improved" if improvement and not regression else "tradeoff" if any(value > 0 for value in overall.values()) else "not_improved",
            "candidate_activation": False, "paired_cases": len(after["per_case"])}
