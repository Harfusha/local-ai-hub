"""Verify an independently attested retrieval pool against the complete training run."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re
import unicodedata

from tools.model_training.artifact_identity import sha256_file
from tools.model_training.nomic_training_runner import _load_inputs

_SHA = re.compile(r"[0-9a-f]{64}\Z")


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate holdout provenance key")
        result[key] = value
    return result


def _identifier(value):
    return (type(value) is str and 0 < len(value) <= 128 and bool(value.strip())
            and all(ord(char) >= 32 for char in value))


def _normalize(text):
    for prefix in ("search_query: ", "search_document: "):
        if text.startswith(prefix):
            text = text[len(prefix):]
            break
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())


def _check_text_overlap(training, evaluation):
    left = {_normalize(text) for text in training}
    right = {_normalize(text) for text in evaluation}
    if "" in left or "" in right or left & right:
        raise ValueError("exact text leakage into independent holdout")
    if sum(map(len, left)) + sum(map(len, right)) > 1_000_000 or any(
            len(text) > 32_768 for text in left | right):
        raise ValueError("holdout isolation exceeds bounded text budget")

    def shingles(text):
        return {text[i:i + 4] for i in range(max(0, len(text) - 3))}

    a = [shingles(text) for text in left]
    b = [shingles(text) for text in right]
    work = 0
    for first in a:
        for second in b:
            work += 1
            if work > 250_000:
                raise ValueError("holdout isolation exceeds bounded comparison budget")
            if not first or not second or min(len(first), len(second)) / max(len(first), len(second)) < 0.8:
                continue
            work += min(len(first), len(second))
            if work > 10_000_000:
                raise ValueError("holdout isolation exceeds bounded shingle budget")
            intersection = len(first & second)
            if intersection / (len(first) + len(second) - intersection) >= 0.8:
                raise ValueError("near-duplicate leakage into independent holdout")


def verify_nomic_holdout_isolation(*, dataset: dict, dataset_sha256: str, provenance_raw: bytes,
                                   training_manifest: Path, training_dataset: Path,
                                   training_receipt: Path, export_manifest: dict) -> dict:
    """Check all training-run splits and attested source groups before measurement."""
    if type(provenance_raw) is not bytes or not 1 <= len(provenance_raw) <= 262_144:
        raise ValueError("bounded holdout provenance required")
    provenance = json.loads(provenance_raw.decode("utf-8"), object_pairs_hook=_unique)
    if (type(provenance) is not dict or set(provenance) != {
            "schema", "operator_id", "dataset_sha256", "documents", "queries"}
            or provenance["schema"] != "nomic_holdout_provenance.v1"
            or not _identifier(provenance["operator_id"])
            or provenance["operator_id"] != dataset["operator_id"]
            or provenance["dataset_sha256"] != dataset_sha256):
        raise ValueError("holdout provenance does not bind the attested dataset")
    if sha256_file(training_receipt) != export_manifest.get("training_receipt_sha256"):
        raise ValueError("training receipt differs from export")
    receipt = json.loads(training_receipt.read_text(encoding="utf-8"), object_pairs_hook=_unique)
    manifest, splits, manifest_sha = _load_inputs(training_manifest, training_dataset)
    if (type(receipt) is not dict or receipt.get("task_type") != "embedding_nomic_contrastive"
            or receipt.get("run_manifest_sha256") != manifest_sha
            or receipt.get("dataset_sha256") != manifest["dataset_input"]["sha256"]
            or receipt.get("model_tree_sha256") != export_manifest.get("checkpoint_tree_sha256")
            or receipt.get("activated") is not False):
        raise ValueError("training inputs do not match exported checkpoint")

    documents, queries = provenance["documents"], provenance["queries"]
    if (type(documents) is not dict or type(queries) is not dict
            or set(documents) != {row["document_id"] for row in dataset["documents"]}
            or set(queries) != {row["case_id"] for row in dataset["cases"]}):
        raise ValueError("holdout provenance must cover every document and query")
    eval_groups, eval_sources, eval_query_groups = set(), set(), set()
    for row in documents.values():
        if (type(row) is not dict or set(row) != {"group_id", "source_sha256"}
                or not _identifier(row["group_id"]) or type(row["source_sha256"]) is not str
                or not _SHA.fullmatch(row["source_sha256"])):
            raise ValueError("invalid holdout document provenance")
        eval_groups.add(row["group_id"])
        eval_sources.add(row["source_sha256"])
    for row in queries.values():
        if (type(row) is not dict or set(row) != {"group_id", "query_group_id"}
                or not all(_identifier(value) for value in row.values())):
            raise ValueError("invalid holdout query provenance")
        eval_groups.add(row["group_id"])
        eval_query_groups.add(row["query_group_id"])
    train_groups, train_sources, train_query_groups, texts = set(), set(), set(), []
    for rows in splits.values():
        for row in rows:
            train_groups.update((row["group_id"], row["negative_group_id"]))
            train_sources.update((row["positive_source_sha256"], row["negative_source_sha256"]))
            train_query_groups.add(row["query_group_id"])
            texts.extend(row[key] for key in ("query", "positive", "negative"))
    if train_groups & eval_groups or train_sources & eval_sources or train_query_groups & eval_query_groups:
        raise ValueError("group or source leakage into independent holdout")
    _check_text_overlap(texts, [row["text"] for row in dataset["documents"] + dataset["cases"]])
    if (sha256_file(training_manifest) != manifest_sha
            or sha256_file(training_dataset) != receipt["dataset_sha256"]
            or sha256_file(training_receipt) != export_manifest["training_receipt_sha256"]):
        raise ValueError("training inputs changed during isolation check")
    return {"schema": "nomic_holdout_isolation.v1", "training_manifest_sha256": manifest_sha,
            "training_dataset_sha256": receipt["dataset_sha256"],
            "training_receipt_sha256": sha256_file(training_receipt),
            "holdout_provenance_sha256": hashlib.sha256(provenance_raw).hexdigest(),
            "dataset_sha256": dataset_sha256, "exact_and_near_text_disjoint": True,
            "group_and_source_disjoint": True, "provenance_authenticated": False}
