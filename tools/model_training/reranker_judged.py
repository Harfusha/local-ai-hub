"""Independent judged reranker data, leakage-safe partitions and list ranking metrics."""
from __future__ import annotations

import hashlib
import json
import math
import random
import unicodedata
from collections import defaultdict
from pathlib import Path
from typing import Any, Callable

from src.local_ai_hub.training_document_identity import DocumentJudgments, exact_code_identity, exact_document_key

from .embedding_training_dataset import validate_evaluation


def _identity(text: str) -> str:
    # Conservative duplicate detection: ignore only case/whitespace/Unicode normalization.
    return hashlib.sha256(" ".join(unicodedata.normalize("NFC", text).casefold().split()).encode()).hexdigest()


def _field(row: dict[str, Any], key: str) -> Any:
    return row.get(key) or (row.get("metadata") or {}).get(key)


def judged_triplets(rows: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], int]:
    accepted = []
    excluded = 0
    judgments = DocumentJudgments()
    for row in rows:
        label_source = _field(row, "label_source")
        code = exact_code_identity(row, label_source)
        if label_source not in {"human_judged", "human_reviewed", "public_qrels", "source_anchored"}:
            excluded += 1
            continue
        for key in ("query", "positive", "negative", "project_id", "source_id", "judgment_id"):
            value = _field(row, key)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"Independently judged triplet requires {key}")
        if label_source == "source_anchored" or code:
            for key in ("label_reference", "query_group_id", "negative_group_id", "positive_source_sha256", "negative_source_sha256"):
                if not isinstance(_field(row, key), str) or not _field(row, key).strip():
                    raise ValueError(f"Source-anchored triplet requires {key}")
        key_for_label = exact_document_key if code else _identity
        if key_for_label(row["positive"]) == key_for_label(row["negative"]):
            raise ValueError("Judged triplet labels the same document both ways")
        query = _identity(row["query"])
        for key in ("positive", "negative"):
            doc = row[key]
            if not judgments.record(query, exact=exact_document_key(doc), normalized=_identity(doc),
                                    code=code, relevant=key == "positive"):
                raise ValueError("Conflicting independent labels for a query/document pair")
        accepted.append(row)
    if not accepted:
        raise ValueError(f"No independently judged triplets; {excluded} unreviewed/model-predicted rows excluded")
    return accepted, excluded


def _keys(row: dict[str, Any]) -> set[tuple[str, str]]:
    keys = {("query", _identity(row["query"])), ("document", _identity(row["positive"])),
            ("document", _identity(row["negative"])), ("project", _identity(_field(row, "project_id"))),
            ("source", _identity(_field(row, "source_id")))}
    for key, category in (("negative_group_id", "project"), ("query_project_id", "project"),
                          ("query_group_id", "query_group"),
                          ("positive_source_sha256", "source"), ("negative_source_sha256", "source")):
        value = _field(row, key)
        if value:
            keys.add((category, _identity(value)))
    return keys


def split_judged_triplets(rows: list[dict[str, Any]], *, seed: int) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Connected components keep repeated queries, both labels and project/source together."""
    parent = list(range(len(rows)))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    seen: dict[tuple[str, str], int] = {}
    for i, row in enumerate(rows):
        for key in _keys(row):
            other = seen.setdefault(key, i)
            a, b = find(i), find(other)
            if a != b:
                parent[a] = b
    groups: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for i, row in enumerate(rows):
        groups[find(i)].append(row)
    if len(groups) < 2:
        raise ValueError("Need at least two disjoint query/document/project/source groups")
    train, heldout, unassigned = [], [], []
    for group in groups.values():
        splits = {row.get("split") for row in group} - {None, ""}
        if splits - {"train", "val", "test", "heldout"}:
            raise ValueError("Unknown independently judged data split")
        if "train" in splits and splits & {"val", "test", "heldout"}:
            raise ValueError("Connected judged group spans train and held-out labels")
        if "train" in splits:
            train.extend(group)
        elif splits:
            heldout.extend(group)
        else:
            unassigned.append(group)
    random.Random(seed).shuffle(unassigned)
    target = max(1, round(len(rows) * .2))
    for i, group in enumerate(unassigned):
        if len(heldout) < target and (train or i < len(unassigned) - 1):
            heldout.extend(group)
        else:
            train.extend(group)
    if not train or not heldout:
        raise ValueError("Need disjoint training and held-out judged groups")
    return train, heldout


def judged_candidate_lists(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Combine only actual judged candidates for each query, never label unrelated docs."""
    queries: dict[str, dict[str, Any]] = {}
    judgments = DocumentJudgments()
    for row in rows:
        code = exact_code_identity(row, _field(row, "label_source"))
        key = _identity(row["query"])
        case = queries.setdefault(key, {"query": row["query"], "buckets": {}})
        for field in ("positive", "negative"):
            doc = row[field]
            normalized, exact = _identity(doc), exact_document_key(doc)
            relevance = field == "positive"
            if not judgments.record(key, exact=exact, normalized=normalized, code=code, relevant=relevance):
                raise ValueError("Conflicting independent labels for a query/document pair")
            bucket = case["buckets"].setdefault(normalized, {"exact": {}, "legacy": None})
            candidate = {"id": exact if code else normalized, "text": doc, "relevant": relevance}
            if code:
                bucket["exact"].setdefault(exact, candidate)
            elif bucket["legacy"] is None:
                bucket["legacy"] = candidate
    cases = []
    for qid, case in sorted(queries.items()):
        # Prefer explicit code identities in a normalized bucket; legacy
        # equivalents with the same label are already represented, not extra docs.
        candidates = [candidate for bucket in case["buckets"].values()
                      for candidate in (bucket["exact"].values() if bucket["exact"] else [bucket["legacy"]])]
        if len(candidates) >= 3:
            cases.append({"query_id": qid, "query": case["query"], "candidates": candidates})
    if not cases:
        raise ValueError("Held-out judgments need actual candidate lists of at least three documents per query")
    return cases


def load_anchored_candidate_lists(path: Path, internal: list[dict[str, Any]], role: str) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    # Use the same frozen-corpus identity, source-hash, duplicate and explicit
    # qrels contract as embeddings. A candidate list is not merely triplets:
    # query origin can differ from either document's project.
    validate_evaluation(raw, role)
    provenance = raw["provenance"]
    documents = {doc["document_id"]: doc for doc in raw["documents"]}
    cases, triplets = [], []
    for case in raw["cases"]:
        ids = case["candidate_document_ids"]
        relevant, negative = set(case["relevant_document_ids"]), set(case["judged_negative_document_ids"])
        candidates = [{"id": doc_id, "text": documents[doc_id]["text"], "relevant": doc_id in relevant} for doc_id in ids]
        cases.append({"query_id": case["case_id"], "query": case["text"], "candidates": candidates,
                      "query_project_id": case["group_id"], "query_group_id": case["query_group_id"],
                      "language": case["language"]})
        for p in (documents[i] for i in ids if i in relevant):
            for n in (documents[i] for i in ids if i in negative):
                triplets.append({"query": case["text"], "positive": p["text"], "negative": n["text"],
                                 "project_id": p["group_id"], "source_id": p["source_sha256"],
                                 "negative_group_id": n["group_id"], "query_group_id": case["query_group_id"],
                                 "query_project_id": case["group_id"], "language": case["language"],
                                 "positive_source_sha256": p["source_sha256"], "negative_source_sha256": n["source_sha256"],
                                 "judgment_id": case["case_id"], "label_source": provenance["label_source"],
                                 "label_reference": provenance["label_reference"]})
    triplets, _ = judged_triplets(triplets)
    existing = set().union(*(_keys(row) for row in internal))
    document_keys = {(key, _identity(doc[field])) for doc in documents.values()
                     for key, field in (("document", "text"), ("project", "group_id"), ("source", "source_sha256"))}
    if existing & document_keys or any(existing & _keys(row) for row in triplets):
        raise ValueError(f"{role} leaks query, document, project or source from another partition")
    return cases, triplets


def load_public_candidate_lists(path: Path, internal: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Read frozen public qrels, with original query/candidate lists and source revision."""
    raw = json.loads(path.read_text(encoding="utf-8"))
    revision = raw.get("dataset_revision")
    hashes = raw.get("partition_sha256")
    if not isinstance(revision, str) or not revision or not isinstance(hashes, dict) or not hashes:
        raise ValueError("Public candidate lists require dataset revision and partition provenance")
    if any(not isinstance(value, str) or len(value) != 64 or any(c not in "0123456789abcdef" for c in value.lower())
           for value in hashes.values()):
        raise ValueError("Invalid public partition provenance")
    keys = set().union(*(_keys(row) for row in internal))
    cases = raw.get("cases", [])
    if not isinstance(cases, list) or not cases:
        raise ValueError("Missing public candidate lists")
    for case in cases:
        if not isinstance(case.get("query"), str) or not case["query"].strip() or not case.get("query_id"):
            raise ValueError("Invalid public query")
        candidates = case.get("candidates", [])
        if len(candidates) < 3 or len({c["id"] for c in candidates}) != len(candidates):
            raise ValueError("Public candidate lists require distinct source candidates")
        if any(not isinstance(c.get("text"), str) or not c["text"].strip() or type(c.get("relevant")) is not bool
               for c in candidates) or not any(c["relevant"] for c in candidates) or all(c["relevant"] for c in candidates):
            raise ValueError("Public qrels must have judged relevant and nonrelevant candidates")
        if ("query", _identity(case["query"])) in keys or any(("document", _identity(c["text"])) in keys for c in candidates):
            raise ValueError("Public candidate list overlaps internal training/held-out query or document")
    return cases


def ranking_metrics(cases: list[dict[str, Any]], score_pairs: Callable[[list[tuple[str, str]]], list[float]]) -> dict[str, Any]:
    if not cases:
        raise ValueError("No judged candidate lists to evaluate")
    # Validate the full evaluation before invoking any scoring callback.
    for case in cases:
        candidates = case["candidates"]
        if (not isinstance(candidates, list) or len(candidates) < 3
                or any(not isinstance(c, dict) or type(c.get("relevant")) is not bool for c in candidates)
                or not any(c["relevant"] for c in candidates) or all(c["relevant"] for c in candidates)):
            raise ValueError("ranking metrics require explicitly judged relevant and nonrelevant candidates")
    totals = defaultdict(float)
    pairs_count = 0
    for case in cases:
        candidates = case["candidates"]
        scores = score_pairs([(case["query"], c["text"]) for c in candidates])
        if len(scores) != len(candidates) or any(not math.isfinite(score) for score in scores):
            raise ValueError("Invalid candidate ranking scores")
        ranked = sorted(zip(candidates, scores), key=lambda x: (-x[1], str(x[0]["id"])))
        relevance = [c["relevant"] for c, _ in ranked]
        if not any(relevance):
            raise ValueError("No relevant judged candidate")
        totals["mrr"] += 1 / (relevance.index(True) + 1)
        for k in (1, 3, 5, 10):
            totals[f"hit_at_{k}"] += any(relevance[:k])
            totals[f"recall_at_{k}"] += sum(relevance[:k]) / sum(relevance)
        ideal = sum(1 / math.log2(i + 2) for i in range(min(10, sum(relevance))))
        totals["ndcg_at_10"] += sum(1 / math.log2(i + 2) for i, rel in enumerate(relevance[:10]) if rel) / ideal
        pairs_count += len(candidates)
    return {"queries": len(cases), "candidates": pairs_count,
            **{metric: value / len(cases) for metric, value in totals.items()}}


def evaluation_identity(train: list[dict[str, Any]], heldout: list[dict[str, Any]], public: Any) -> str:
    # Recorded split/data identity prevents resuming old leaked or changed checkpoints.
    raw = json.dumps([train, heldout, public], sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(raw.encode()).hexdigest()
