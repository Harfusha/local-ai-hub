"""Run a candidate-only embedding retrieval benchmark on a local snapshot.

Model and per-call limits are cooperative; synchronous inference cannot be forcibly interrupted.
No model is downloaded and no qualification receipt or active route is created.
The operator supplies the labelled corpus and attests that it is held out.

Dataset JSON shape: {"schema":"embedding_retrieval_dataset.v1",
"held_out":true,"operator_id":"...","documents":[{"document_id":"...",
"text":"...","language":"en"}],"cases":[{"case_id":"...","text":"...",
"language":"en","relevant_document_ids":["..."],"judged_negative_document_ids":["..."]}]}.
Full metrics and review require complete explicit relevance judgments for the
ranked pool. Known-positive-only diagnostics omit nDCG and cannot pass review.
Use --prepare-holdout-from to export file labels and source chunks from a Git commit.
Use --label-fixture for separately reviewed labels bound to that source revision.
The file holdout requires a pinned --snapshot-sha256 for measurement.

Candidate-review policy shape:
{"schema":"embedding_retrieval_reviewer_policy.v1","decision":"approve_candidate",
"reviewer_id":"...","bindings":{"candidate_report_sha256":"...",
"dataset_sha256":"...","run_id":"...","evaluator_sha256":"...",
"source_sha256":"...","model_tree_sha256":"...","host_fingerprint":"..."},
"dataset_review":{"operator_id":"...","held_out_confirmed":true,
"label_provenance":"..."},"quality_thresholds_by_language":{"<language>":{
"min_case_count":"REVIEWER_SET_POSITIVE_INTEGER","minimums":{"recall_at_5":"REVIEWER_SET_0_TO_1",
"recall_at_10":"REVIEWER_SET_0_TO_1","mrr":"REVIEWER_SET_0_TO_1",
"ndcg_at_10":"REVIEWER_SET_0_TO_1"}}},"candidate_measurement_limits":{
"max_query_embedding_plus_bruteforce_p95_ms":"REVIEWER_SET_POSITIVE_MS",
"max_process_peak_working_set_bytes":"REVIEWER_SET_POSITIVE_BYTES"},
"expires_at":"REVIEWER_SET_TIMEZONE_AWARE_EXPIRY"}.
No policy threshold or runtime limit is inferred or supplied by the tool.
The resulting report is a candidate review only: reviewer identity and provenance claims
are not authenticated, and no active capability evidence or route is written.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import platform
import re
import stat
import subprocess
import tempfile
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from local_ai_hub.cache import stable_hash
from local_ai_hub.embedding_retrieval_eval import (
    evaluate_retrieval_vectors, rank_embedding_vectors,
    retrieval_metrics as _shared_retrieval_metrics,
    retrieval_metrics_by_language as _shared_retrieval_metrics_by_language,
)

if __package__:
    from .model_training.embedding_training_dataset import full_candidate_judgments
else:  # Supported direct script invocation.
    from model_training.embedding_training_dataset import full_candidate_judgments

MAX_DATASET_BYTES = 50_000_000
MAX_CASES = 128
MAX_DOCUMENTS = 500
DOCUMENT_BATCH_SIZE = 16
MAX_TEXT_BYTES = 16_384
FILE_CHUNK_BYTES = 2_048
LABEL_FIXTURE = "tests/fixtures/relevance_quality_corpus.json"
MAX_SNAPSHOT_FILES = 20_000
MAX_SNAPSHOT_DIRECTORIES = 4_096
MAX_SNAPSHOT_BYTES = 2 * 1024 * 1024 * 1024
MAX_BENCHMARK_SECONDS = 600.0
MAX_CANDIDATE_REPORT_BYTES = 50_000_000
MAX_REVIEW_POLICY_BYTES = 1_000_000
RETRIEVAL_METRICS = ("recall_at_5", "recall_at_10", "mrr", "ndcg_at_10")
SOURCE_FILE = Path(__file__).resolve().parents[1] / "src" / "local_ai_hub" / "embeddings.py"
EVALUATOR_FILE = Path(__file__).resolve()
RANKER_FILE = Path(__file__).resolve().parents[1] / "src" / "local_ai_hub" / "embedding_retrieval_eval.py"


def _evaluator_digest() -> str:
    digest = hashlib.sha256()
    for path in (EVALUATOR_FILE, RANKER_FILE):
        raw = path.read_bytes()
        digest.update(path.name.encode("utf-8"))
        digest.update(len(raw).to_bytes(8, "big"))
        digest.update(raw)
    return digest.hexdigest()


def _read_dataset(path: Path) -> tuple[dict[str, Any], str]:
    with path.open("rb") as stream:
        raw = stream.read(MAX_DATASET_BYTES + 1)
    if len(raw) > MAX_DATASET_BYTES:
        raise ValueError(f"dataset exceeds {MAX_DATASET_BYTES} bytes")
    dataset = json.loads(raw, object_pairs_hook=_reject_duplicate_json_keys)
    _validate_dataset(dataset)
    return dataset, hashlib.sha256(raw).hexdigest()


def _validate_dataset(dataset: Any) -> None:
    if not isinstance(dataset, dict) or dataset.get("schema") != "embedding_retrieval_dataset.v1":
        raise ValueError("dataset must use embedding_retrieval_dataset.v1")
    dataset_role = dataset.get("dataset_role", "holdout")
    if dataset_role not in {"holdout", "calibration"}:
        raise ValueError("dataset_role must be holdout or calibration")
    if (dataset.get("held_out") is not (dataset_role == "holdout")
            or not isinstance(dataset.get("operator_id"), str) or not dataset["operator_id"].strip()):
        raise ValueError("dataset role, held_out flag, and non-empty operator_id must agree")
    if dataset_role == "calibration":
        provenance = dataset.get("provenance")
        if (not isinstance(provenance, dict)
                or provenance.get("calibration_purpose") not in {"no_match_cutoff", "semantic_no_match"}):
            raise ValueError("calibration dataset requires a supported calibration_purpose")
    documents, cases = dataset.get("documents"), dataset.get("cases")
    if not isinstance(documents, list) or not 1 <= len(documents) <= MAX_DOCUMENTS:
        raise ValueError(f"dataset must contain 1..{MAX_DOCUMENTS} documents")
    if not isinstance(cases, list) or not 1 <= len(cases) <= MAX_CASES:
        raise ValueError(f"dataset must contain 1..{MAX_CASES} cases")
    scope = dataset.get("label_scope", "document")
    if scope not in ("document", "file"):
        raise ValueError("dataset label_scope must be document or file")
    document_ids: set[str] = set()
    for row in documents:
        if (not isinstance(row, dict) or not isinstance(row.get("document_id"), str)
                or not row["document_id"].strip() or row["document_id"] in document_ids
                or not isinstance(row.get("text"), str) or not row["text"].strip()
                or len(row["text"].encode("utf-8")) > MAX_TEXT_BYTES
                or not isinstance(row.get("language"), str) or not row["language"].strip()):
            raise ValueError("each document needs a unique id, bounded text, and language")
        document_ids.add(row["document_id"])
    labelled_ids = document_ids
    labels = "relevant_document_ids"
    if scope == "file":
        _validate_file_provenance(dataset)
        labelled_ids = {row["path"] for row in documents}
        labels = "expected_paths"
    case_ids: set[str] = set()
    for row in cases:
        relevant = row.get(labels) if isinstance(row, dict) else None
        if (not isinstance(row, dict) or not isinstance(row.get("case_id"), str)
                or not row["case_id"].strip() or row["case_id"] in case_ids
                or not isinstance(row.get("text"), str) or not row["text"].strip()
                or len(row["text"].encode("utf-8")) > MAX_TEXT_BYTES
                or not isinstance(row.get("language"), str) or not row["language"].strip()
                or not isinstance(relevant, list)
                or (scope == "document" and not relevant)
                or any(not isinstance(item, str) or not item.strip() or item not in labelled_ids for item in relevant)
                or len(set(relevant)) != len(relevant)):
            raise ValueError("each case needs a unique id, bounded text, language, and labelled documents")
        negative_key, unknown_key = ("judged_negative_paths", "unjudged_paths") if scope == "file" else (
            "judged_negative_document_ids", "unjudged_document_ids")
        negatives, unknown = row.get(negative_key, []), row.get(unknown_key, [])
        if (any(not isinstance(ids, list) or any(not isinstance(item, str) or item not in labelled_ids for item in ids)
                or len(set(ids)) != len(ids) for ids in (negatives, unknown))
                or set(relevant) & set(negatives) or set(relevant) & set(unknown) or set(negatives) & set(unknown)):
            raise ValueError("explicit relevance judgments must be unique, known and disjoint")
        if scope == "file" and (row.get("negative") is not (not relevant)
                               or not isinstance(row.get("category"), str) or not row["category"].strip()
                               or not isinstance(row.get("expected_symbols"), list)
                               or any(not isinstance(symbol, str) for symbol in row["expected_symbols"])):
            raise ValueError("file cases require consistent expected paths, no-match flag, category, and symbol labels")
        if (dataset_role == "calibration" and row.get("negative") is True
                and dataset.get("provenance", {}).get("calibration_purpose") == "semantic_no_match"):
            review = row.get("semantic_no_match_review")
            if (not isinstance(review, dict) or review.get("review_status") != "independently_reviewed"
                    or not isinstance(review.get("reviewer_id"), str)
                    or not review["reviewer_id"].strip()
                    or review["reviewer_id"] == dataset.get("operator_id")
                    or not isinstance(review.get("rationale"), str) or not review["rationale"].strip()
                    or review.get("reviewed_source_revision") != dataset.get("provenance", {}).get("source_revision")
                    or not _sha256(review.get("reviewed_fixture_sha256"))
                    or review.get("reviewed_pool_sha256") != dataset.get("provenance", {}).get("source_pool_sha256")):
                raise ValueError("semantic no-match cases require an independent pool-bound reviewer rationale")
        case_ids.add(row["case_id"])
    if scope == "file" and {path for row in cases for path in row[labels]} != labelled_ids:
        raise ValueError("file holdout requires source chunks for exactly the labelled file pool")


def _commit_id(value: Any) -> bool:
    return isinstance(value, str) and re.fullmatch(r"[a-f0-9]{40}(?:[a-f0-9]{24})?", value) is not None


def _source_pool_sha256(paths: list[str], source_sha256: dict[str, str]) -> str:
    payload = [
        {"path": path, "source_blob_sha256": source_sha256[path]}
        for path in sorted(paths)
    ]
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _semantic_review_input_sha256(source: dict[str, Any]) -> str:
    """Fingerprint canonical calibration labels before independent review metadata."""
    payload = dict(source)
    metadata = source.get("metadata")
    rows = source.get("queries")
    if not isinstance(metadata, dict) or not isinstance(rows, list):
        raise ValueError("semantic review input must include metadata and query rows")
    payload["metadata"] = {
        key: value for key, value in metadata.items() if key != "semantic_label_review"
    }
    payload["queries"] = [
        {key: value for key, value in row.items() if key != "semantic_no_match_review"}
        if isinstance(row, dict) else row
        for row in rows
    ]
    raw = (json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _relative_git_path(path: Any) -> bool:
    return (isinstance(path, str) and "\\" not in path and "\x00" not in path
            and all(part not in ("", ".", "..") for part in path.split("/")))


def _validate_file_provenance(dataset: dict[str, Any]) -> None:
    origin = dataset.get("provenance")
    if (not isinstance(origin, dict) or not _commit_id(origin.get("source_revision"))
            or not _sha256(origin.get("label_fixture_sha256"))
            or origin.get("chunk_max_bytes") != FILE_CHUNK_BYTES):
        raise ValueError("file holdout requires pinned source and label fixture provenance")
    fixture_path = origin.get("label_fixture_path")
    fixture_origin = origin.get("label_fixture_origin", "git")
    if fixture_origin == "external":
        if not _relative_git_path(fixture_path) or "/" in fixture_path:
            raise ValueError("external label fixture provenance requires an artifact filename")
    elif fixture_origin != "git" or fixture_path != LABEL_FIXTURE:
        raise ValueError("invalid Git label fixture provenance")
    paths = origin.get("source_files_sha256")
    if not isinstance(paths, dict) or not paths or any(
        not _relative_git_path(path) or not _sha256(digest) for path, digest in paths.items()
    ):
        raise ValueError("file holdout requires source file SHA-256 values")
    chunk_paths = set()
    for row in dataset["documents"]:
        path = row.get("path")
        offset = row.get("byte_start")
        if (not _relative_git_path(path) or path not in paths
                or type(offset) is not int or offset < 0
                or row["document_id"] != f"{path}#{offset}"
                or len(row["text"].encode("utf-8")) > FILE_CHUNK_BYTES):
            raise ValueError("invalid file holdout chunk")
        chunk_paths.add(path)
    if chunk_paths != paths.keys():
        raise ValueError("file holdout chunks must cover the fingerprinted files")
    if dataset.get("dataset_role", "holdout") == "calibration":
        calibration_purpose = origin.get("calibration_purpose")
        source_pool = origin.get("source_pool")
        blob_oids = origin.get("source_blob_object_ids")
        blob_sha256 = origin.get("source_blob_sha256")
        if (calibration_purpose not in {"no_match_cutoff", "semantic_no_match"}
                or not isinstance(source_pool, list) or not source_pool
                or any(not _relative_git_path(path) for path in source_pool)
                or set(source_pool) != set(paths)
                or len(source_pool) != len(set(source_pool))
                or not isinstance(blob_oids, dict) or set(blob_oids) != set(paths)
                or any(not isinstance(oid, str) or not re.fullmatch(r"[a-f0-9]{40}", oid)
                       for oid in blob_oids.values())
                or not isinstance(blob_sha256, dict) or set(blob_sha256) != set(paths)
                or any(blob_sha256[path] != paths[path] for path in paths)):
            raise ValueError("calibration provenance must bind pool, Git OIDs, and raw blob SHA-256 values")
        if (calibration_purpose == "semantic_no_match"
                and origin.get("source_pool_sha256") != _source_pool_sha256(source_pool, blob_sha256)):
            raise ValueError("semantic no-match review must bind the exact source pool fingerprint")
        if calibration_purpose == "semantic_no_match":
            review_record = origin.get("semantic_label_review")
            negative_cases = [row for row in dataset["cases"] if row.get("negative") is True]
            if (not isinstance(review_record, dict)
                    or review_record.get("review_status") != "independently_reviewed"
                    or not isinstance(review_record.get("reviewer_id"), str)
                    or not review_record["reviewer_id"].strip()
                    or review_record.get("reviewed_source_revision") != origin.get("source_revision")
                    or review_record.get("reviewed_pool_sha256") != origin.get("source_pool_sha256")
                    or not _sha256(review_record.get("reviewed_fixture_sha256"))
                    or review_record.get("reviewed_case_count") != len(negative_cases)
                    or type(review_record.get("scenario_count")) is not int
                    or not 1 <= review_record["scenario_count"] <= len(negative_cases)):
                raise ValueError("semantic calibration requires a pool-bound independent review record")
            if any(
                row["semantic_no_match_review"].get("reviewer_id") != review_record["reviewer_id"]
                or row["semantic_no_match_review"].get("reviewed_fixture_sha256") != review_record["reviewed_fixture_sha256"]
                or row["semantic_no_match_review"].get("reviewed_source_revision") != review_record["reviewed_source_revision"]
                or row["semantic_no_match_review"].get("reviewed_pool_sha256") != review_record["reviewed_pool_sha256"]
                for row in negative_cases
            ):
                raise ValueError("semantic no-match labels disagree with their review record")


def _git_output(root: Path, *args: str) -> bytes:
    result = subprocess.run(
        ["git", "--no-replace-objects", "--literal-pathspecs", "-C", str(root), *args],
        capture_output=True, check=False, timeout=30, env={**os.environ, "GIT_NO_LAZY_FETCH": "1"},
    )
    if result.returncode:
        raise ValueError(f"Git {args[0]} failed: {result.stderr.decode('utf-8', errors='replace').strip()}")
    return result.stdout


def _committed_blobs(root: Path, revision: str, paths: list[str], byte_limit: int) -> dict[str, bytes]:
    listing = _git_output(root, "ls-tree", "-r", "-z", "-l", revision, "--", *paths)
    entries = {}
    total_bytes = 0
    for entry in listing.split(b"\0")[:-1]:
        metadata, raw_path = entry.split(b"\t", 1)
        mode, kind, object_id, size = metadata.split()
        path = raw_path.decode("utf-8")
        if kind != b"blob" or mode not in (b"100644", b"100755"):
            raise ValueError(f"expected a regular committed file: {path}")
        entries[path] = object_id.decode("ascii")
        total_bytes += int(size)
    missing = set(paths) - entries.keys()
    if missing:
        raise ValueError(f"labelled source files missing at {revision}: {', '.join(sorted(missing))}")
    if total_bytes > byte_limit:
        raise ValueError(f"committed source exceeds the {byte_limit} byte export limit")
    return {path: _git_output(root, "cat-file", "blob", entries[path]) for path in paths}


def _committed_blob_object_ids(root: Path, revision: str, paths: list[str]) -> dict[str, str]:
    listing = _git_output(root, "ls-tree", "-r", "-z", "-l", revision, "--", *paths)
    entries: dict[str, str] = {}
    for entry in listing.split(b"\0")[:-1]:
        metadata, raw_path = entry.split(b"\t", 1)
        mode, kind, object_id, _size = metadata.split()
        path = raw_path.decode("utf-8")
        if kind != b"blob" or mode not in (b"100644", b"100755"):
            raise ValueError(f"expected a regular committed file: {path}")
        entries[path] = object_id.decode("ascii")
    if set(paths) != entries.keys():
        raise ValueError("source pool differs from files in the pinned Git tree")
    return entries


def _prepare_holdout(root: Path, revision: str, operator_id: str, *,
                     label_fixture: Path | None = None,
                     dataset_role: str = "holdout") -> dict[str, Any]:
    if dataset_role not in {"holdout", "calibration"}:
        raise ValueError("dataset_role must be holdout or calibration")
    if not _commit_id(revision) or _git_output(root, "rev-parse", "--verify", f"{revision}^{{commit}}").strip() != revision.encode():
        raise ValueError("provide a complete Git commit SHA for the holdout source")
    if dataset_role == "calibration" and label_fixture is None:
        raise ValueError("calibration export requires an external source-reviewed label fixture")
    if label_fixture is None:
        raw = _committed_blobs(root, revision, [LABEL_FIXTURE], MAX_DATASET_BYTES)[LABEL_FIXTURE]
        source = json.loads(raw, object_pairs_hook=_reject_duplicate_json_keys)
        label_provenance = {"label_fixture_path": LABEL_FIXTURE, "label_fixture_sha256": hashlib.sha256(raw).hexdigest()}
    else:
        source, _, label_sha = _read_bound_json(label_fixture, MAX_DATASET_BYTES, "label fixture")
        if not isinstance(source, dict) or source.get("source_revision") != revision:
            raise ValueError("label fixture source_revision must equal the pinned source commit")
        label_provenance = {"label_fixture_origin": "external", "label_fixture_path": label_fixture.name,
                            "label_fixture_sha256": label_sha}
    rows = source.get("queries") if isinstance(source, dict) else None
    schema_value = source.get("schema") if dataset_role == "calibration" else source.get("schema_version")
    if (not isinstance(rows, list) or not 1 <= len(rows) <= MAX_CASES
            or schema_value != "relevance_corpus.v1"
            or source.get("total_queries") != len(rows)):
        raise ValueError("invalid relevance_corpus.v1 holdout")
    calibration_purpose = source.get("calibration_purpose") if dataset_role == "calibration" else None
    if dataset_role == "calibration" and (
        source.get("dataset_role") != "calibration"
        or calibration_purpose not in {"no_match_cutoff", "semantic_no_match"}
    ):
        raise ValueError("calibration fixture must declare a supported separate calibration purpose")

    cases, paths, negative_terms = [], set(), set()
    for row in rows:
        expected = row.get("expected_paths") if isinstance(row, dict) else None
        if not isinstance(expected, list) or any(not _relative_git_path(path) for path in expected):
            raise ValueError("fixture expected_paths must contain repository-relative file paths")
        if dataset_role == "calibration":
            language = row.get("language")
            query = row.get("query")
            negative = row.get("negative")
            evidence = row.get("evidence")
            negative_term = row.get("negative_exact_term")
            if language not in {"cs", "en"} or not isinstance(query, str) or not query.strip():
                raise ValueError("calibration cases require a non-empty cs or en query")
            if negative is True:
                if (expected or row.get("expected_symbols") != []
                        or not isinstance(evidence, list) or evidence):
                    raise ValueError("calibration no-match cases must not declare positive evidence")
                if calibration_purpose == "no_match_cutoff":
                    if not isinstance(negative_term, str) or not negative_term or negative_term not in query:
                        raise ValueError("calibration no-match cases need an absent exact term in the query")
                    if negative_term in negative_terms:
                        raise ValueError("calibration no-match terms must be unique")
                    negative_terms.add(negative_term)
                else:
                    review = row.get("semantic_no_match_review")
                    if (not isinstance(review, dict) or review.get("review_status") != "independently_reviewed"
                            or not isinstance(review.get("reviewer_id"), str)
                            or not review["reviewer_id"].strip() or review["reviewer_id"] == operator_id
                            or not isinstance(review.get("rationale"), str) or not review["rationale"].strip()
                            or review.get("reviewed_source_revision") != revision
                            or not _sha256(review.get("reviewed_fixture_sha256"))):
                        raise ValueError("semantic no-match cases require an independent reviewer and rationale")
            elif negative is False:
                if len(expected) != 1 or not isinstance(evidence, list) or len(evidence) != 1:
                    raise ValueError("calibration positive cases require one expected file and source evidence")
                if ({item.get("path") for item in evidence if isinstance(item, dict)} != set(expected)
                        or any(type(item.get("anchor")) is not str or not item["anchor"]
                               for item in evidence if isinstance(item, dict))):
                    raise ValueError("calibration evidence must provide a literal anchor for every expected file")
            else:
                raise ValueError("calibration cases must explicitly label negative true or false")
        paths.update(expected)
        cases.append({
            "case_id": row.get("id"), "text": row.get("query"), "language": row.get("language"),
            "category": row.get("category"), "expected_paths": expected,
            "expected_symbols": row.get("expected_symbols"), "negative": row.get("negative"),
            **{name: row[name] for name in ("judged_negative_paths", "unjudged_paths") if name in row},
            **({"negative_exact_term": row["negative_exact_term"]}
               if dataset_role == "calibration" and calibration_purpose == "no_match_cutoff"
               and row.get("negative") is True else {}),
            **({"semantic_no_match_review": row["semantic_no_match_review"]}
               if dataset_role == "calibration" and calibration_purpose == "semantic_no_match"
               and row.get("negative") is True else {}),
        })
    if not 1 <= len(paths) <= MAX_DOCUMENTS:
        raise ValueError(f"file holdout requires 1..{MAX_DOCUMENTS} labelled source files")
    calibration_metadata: dict[str, Any] | None = None
    if dataset_role == "calibration":
        calibration_metadata = source.get("metadata")
        source_pool = calibration_metadata.get("source_pool") if isinstance(calibration_metadata, dict) else None
        if (not isinstance(source_pool, list) or not source_pool
                or any(not _relative_git_path(path) for path in source_pool)
                or len(source_pool) != len(set(source_pool)) or set(source_pool) != paths
                or calibration_metadata.get("source_fingerprint") != "git_blob_object_id_sha1"
                or calibration_metadata.get("source_sha256_algorithm") != "sha256_raw_blob_bytes"):
            raise ValueError("calibration source_pool and fingerprints must exactly cover labelled source files")
        blob_oids = calibration_metadata.get("source_blob_object_ids")
        blob_sha256 = calibration_metadata.get("source_blob_sha256")
        if (not isinstance(blob_oids, dict) or not isinstance(blob_sha256, dict)
                or set(blob_oids) != paths or set(blob_sha256) != paths
                or any(not isinstance(oid, str) or not re.fullmatch(r"[a-f0-9]{40}", oid)
                       for oid in blob_oids.values())
                or any(not _sha256(digest) for digest in blob_sha256.values())):
            raise ValueError("calibration source fingerprints must cover every source_pool file")
        source_pool_sha256 = _source_pool_sha256(sorted(paths), blob_sha256)
        if (calibration_purpose == "semantic_no_match"
                and calibration_metadata.get("source_pool_sha256") != source_pool_sha256):
            raise ValueError("semantic no-match labels must bind the exact source pool fingerprint")
        semantic_label_review = None
        if calibration_purpose == "semantic_no_match":
            semantic_label_review = calibration_metadata.get("semantic_label_review")
            negative_rows = [row for row in rows if row.get("negative") is True]
            if (isinstance(semantic_label_review, dict)
                    and semantic_label_review.get("reviewed_fixture_sha256") != _semantic_review_input_sha256(source)):
                raise ValueError("semantic review fixture digest mismatch")
            if (not isinstance(semantic_label_review, dict)
                    or semantic_label_review.get("review_status") != "independently_reviewed"
                    or not isinstance(semantic_label_review.get("reviewer_id"), str)
                    or not semantic_label_review["reviewer_id"].strip()
                    or semantic_label_review["reviewer_id"] == operator_id
                    or semantic_label_review.get("reviewed_source_revision") != revision
                    or semantic_label_review.get("reviewed_pool_sha256") != source_pool_sha256
                    or not _sha256(semantic_label_review.get("reviewed_fixture_sha256"))
                    or semantic_label_review.get("reviewed_case_count") != len(negative_rows)
                    or type(semantic_label_review.get("scenario_count")) is not int
                    or not 1 <= semantic_label_review["scenario_count"] <= len(negative_rows)):
                raise ValueError("semantic no-match fixture lacks a valid independent review record")
    files = _committed_blobs(root, revision, sorted(paths), MAX_DOCUMENTS * FILE_CHUNK_BYTES)
    if dataset_role == "calibration":
        assert calibration_metadata is not None
        pinned_oids = _committed_blob_object_ids(root, revision, sorted(paths))
        if any(calibration_metadata["source_blob_object_ids"][path] != pinned_oids[path]
               or calibration_metadata["source_blob_sha256"][path] != hashlib.sha256(files[path]).hexdigest()
               for path in paths):
            raise ValueError("calibration source fingerprints do not match the pinned Git blobs")
        if calibration_purpose == "semantic_no_match":
            for row in rows:
                if row.get("negative") is True:
                    review = row["semantic_no_match_review"]
                    if review.get("reviewed_pool_sha256") != source_pool_sha256:
                        raise ValueError(f"semantic no-match review pool fingerprint mismatch: {row['id']}")
                    if any(review.get(key) != semantic_label_review.get(key) for key in (
                        "reviewer_id", "reviewed_fixture_sha256", "reviewed_source_revision", "reviewed_pool_sha256",
                    )):
                        raise ValueError(f"semantic no-match review provenance mismatch: {row['id']}")
        file_text = {path: body.decode("utf-8", errors="strict") for path, body in files.items()}
        for row in rows:
            if row["negative"] is True and calibration_purpose == "no_match_cutoff":
                term = row["negative_exact_term"]
                if any(term in body for body in file_text.values()):
                    raise ValueError(f"calibration no-match term occurs in the pinned candidate pool: {row['id']}")
            else:
                for evidence in row["evidence"]:
                    if evidence["anchor"] not in file_text[evidence["path"]]:
                        raise ValueError(f"calibration source anchor missing at {revision}: {row['id']}")
    documents = []
    for path, body in files.items():
        start = 0
        while start < len(body):
            end = min(start + FILE_CHUNK_BYTES, len(body))
            while end < len(body) and body[end] & 0xC0 == 0x80:
                end -= 1
            chunk = body[start:end].decode("utf-8")
            if chunk.strip():
                documents.append({"document_id": f"{path}#{start}", "path": path, "byte_start": start,
                                  "text": chunk, "language": "source_code"})
            start = end
    dataset = {
        "schema": "embedding_retrieval_dataset.v1", "held_out": dataset_role == "holdout",
        "dataset_role": dataset_role, "operator_id": operator_id,
        "label_scope": "file", "cases": cases, "documents": documents,
        "provenance": {
            "source_revision": revision,
            **({"calibration_purpose": calibration_purpose} if dataset_role == "calibration" else {}),
            **({"source_pool": sorted(paths),
                **({"source_pool_sha256": source_pool_sha256}
                   if calibration_metadata is not None and calibration_purpose == "semantic_no_match" else {}),
                **({"semantic_label_review": semantic_label_review}
                   if calibration_metadata is not None and calibration_purpose == "semantic_no_match" else {}),
                "source_blob_object_ids": calibration_metadata["source_blob_object_ids"],
                "source_blob_sha256": calibration_metadata["source_blob_sha256"]}
               if calibration_metadata is not None else {}),
            **label_provenance,
            "source_files_sha256": {path: hashlib.sha256(body).hexdigest() for path, body in files.items()},
            "chunk_max_bytes": FILE_CHUNK_BYTES,
        },
    }
    _validate_dataset(dataset)
    return dataset


def run_lexical_reference(dataset_path: Path, *, source_root: Path) -> dict[str, Any]:
    """Return raw production lexical rankings for a reviewed calibration dataset only."""
    dataset, dataset_sha256 = _read_dataset(dataset_path)
    if dataset.get("dataset_role") != "calibration" or dataset.get("label_scope") != "file":
        raise ValueError("lexical reference requires a calibration dataset with file-level labels")
    provenance = dataset["provenance"]
    revision = provenance["source_revision"]
    file_sha256 = provenance["source_files_sha256"]
    paths = sorted(file_sha256)
    declared_pool = provenance.get("source_pool")
    if declared_pool is not None and (not isinstance(declared_pool, list) or set(declared_pool) != set(paths)):
        raise ValueError("dataset source_pool must exactly match fingerprinted files")
    if not paths or len(paths) > 64:
        raise ValueError("lexical reference requires 1..64 pinned source files")
    blobs = _committed_blobs(source_root, revision, paths, MAX_DOCUMENTS * FILE_CHUNK_BYTES)
    for path, body in blobs.items():
        if hashlib.sha256(body).hexdigest() != file_sha256[path]:
            raise ValueError(f"pinned source file changed since dataset export: {path}")

    # Use the Hub's production lexical workspace engine directly. Its bounded
    # candidate_paths mode intentionally reports partial repository coverage;
    # here the candidate universe is the complete, separately fingerprinted pool.
    from local_ai_hub.repo_tools import RepositoryTools

    with tempfile.TemporaryDirectory(prefix="embedding-lexical-pool-") as temp_dir:
        pool_root = Path(temp_dir)
        for path, body in blobs.items():
            destination = pool_root / Path(path)
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(body)
        lexical = RepositoryTools({"search": {"use_git_grep_fallback": False}})
        rows = []
        for case in dataset["cases"]:
            result = lexical.search(
                str(pool_root), case["text"], limit=128, candidate_paths=paths,
                exact_count=False, installation_intent_priority=False,
            )
            if result.get("success") is not True or not isinstance(result.get("results"), list):
                raise ValueError(f"production lexical reference failed for {case['case_id']}: {result.get('error')}")
            if (result.get("truncated") is not False or result.get("has_more") is not False
                    or result.get("degraded") is True):
                raise ValueError(f"production lexical ranking is incomplete for {case['case_id']}")
            best: dict[str, float] = {}
            order: list[str] = []
            scored_hit_count = 0
            for hit in result["results"]:
                if not isinstance(hit, dict) or not isinstance(hit.get("path"), str):
                    raise ValueError(f"production lexical result is malformed for {case['case_id']}")
                hit_path = Path(hit["path"])
                if hit_path.is_absolute():
                    try:
                        relative = hit_path.resolve(strict=False).relative_to(pool_root.resolve()).as_posix()
                    except ValueError:
                        raise ValueError("lexical result escaped the pinned candidate pool")
                else:
                    relative = hit_path.as_posix().replace("\\", "/")
                if relative not in file_sha256:
                    raise ValueError("lexical result named a file outside the pinned candidate pool")
                score = hit.get("score")
                if score is None:
                    numeric_score = None
                elif isinstance(score, bool) or not isinstance(score, (int, float)) or not math.isfinite(score):
                    raise ValueError(f"production lexical score is malformed for {case['case_id']}")
                else:
                    numeric_score = float(score)
                    scored_hit_count += 1
                if relative not in best:
                    order.append(relative)
                if numeric_score is not None:
                    best[relative] = max(best.get(relative, float("-inf")), numeric_score)
            if scored_hit_count and scored_hit_count != len(result["results"]):
                raise ValueError(f"production lexical ranking mixes scored and unscored hits for {case['case_id']}")
            if best:
                ranked_paths = sorted(best, key=lambda path: (-best[path], path))
                ranked_paths.extend(path for path in order if path not in best)
            else:
                ranked_paths = order
            rows.append({
                "case_id": case["case_id"], "language": case["language"],
                "expected_paths": list(case["expected_paths"]), "negative": case.get("negative"),
                "ranked_file_paths": ranked_paths,
                "returned_hit_count": len(result["results"]),
                "candidate_path_count": len(paths),
                "candidate_search_count_exact": result.get("count_exact") is True,
                "truncated": result.get("truncated"),
            })

    return {
        "schema": "embedding_retrieval_lexical_reference.v1",
        "candidate_status": "reference_only",
        "qualification_receipt_issued": False,
        "activation_allowed": False,
        "dataset": {
            "sha256": dataset_sha256,
            "dataset_role": dataset.get("dataset_role", "holdout"),
            "held_out_claimed_by_operator": dataset.get("held_out") is True,
            "case_count": len(dataset["cases"]),
            "source_revision": revision,
            "source_files_sha256": file_sha256,
        },
        "retrieval": {
            "implementation": "local_ai_hub.repo_tools.RepositoryTools.search",
            "scope": "file",
            "candidate_universe": "exact fingerprinted source_files_sha256 pool",
            "coverage_note": "candidate_paths search is bounded and marks repository coverage incomplete; rankings are interpreted only within this complete declared file pool",
            "query_count": len(rows),
            "metrics_computed": False,
            "threshold_selection": False,
        },
        "cases": rows,
    }


def _snapshot_path_info(path: Path) -> os.stat_result:
    info = path.lstat()
    if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
        raise ValueError(f"snapshot path contains a symlink or reparse point: {path.name}")
    return info


def _local_snapshot(root: Path) -> Path:
    if not root.is_absolute() or str(root).startswith(("\\\\", "//")):
        raise ValueError("snapshot must be an absolute local path, not UNC or network")
    if os.name != "nt":
        raise ValueError("candidate snapshots require a local Windows fixed drive")
    if not root.drive:
        raise ValueError("snapshot must be on a local fixed drive")
    if ".." in root.parts:
        raise ValueError("snapshot path cannot contain parent traversal")
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.GetDriveTypeW.argtypes = [wintypes.LPCWSTR]
    kernel32.GetDriveTypeW.restype = wintypes.UINT
    if kernel32.GetDriveTypeW(root.drive + "\\") != 3:
        raise ValueError("snapshot must be on a local fixed drive")
    for path in (*reversed(root.parents), root):
        _snapshot_path_info(path)
    resolved = root.resolve(strict=True)
    if resolved.drive.casefold() != root.drive.casefold():
        raise ValueError("resolved snapshot must remain on the same local fixed drive")
    return resolved


def _snapshot_digest(root: Path) -> str:
    """Hash relative paths, file sizes, and contents for a local model tree."""
    root = _local_snapshot(root)
    if not root.is_dir():
        raise ValueError("model snapshot must be a local directory")
    files: list[Path] = []
    directories, total_bytes = 1, 0
    for current, dirs, names in os.walk(root, followlinks=False):
        current_path = Path(current)
        dirs.sort()
        names.sort()
        for name in dirs:
            _snapshot_path_info(current_path / name)
            directories += 1
            if directories > MAX_SNAPSHOT_DIRECTORIES:
                raise ValueError("snapshot exceeds its directory limit")
        for name in names:
            path = current_path / name
            info = _snapshot_path_info(path)
            if not stat.S_ISREG(info.st_mode):
                raise ValueError("snapshot contains a non-regular file")
            files.append(path)
            total_bytes += info.st_size
            if len(files) > MAX_SNAPSHOT_FILES or total_bytes > MAX_SNAPSHOT_BYTES:
                raise ValueError("snapshot exceeds its file or byte limit")
    digest = hashlib.sha256()
    deadline = time.monotonic() + 30.0
    for path in sorted(files, key=lambda item: item.relative_to(root).as_posix()):
        if time.monotonic() >= deadline:
            raise ValueError("snapshot hashing exceeded its 30 second limit")
        relative = path.relative_to(root).as_posix().encode("utf-8")
        digest.update(len(relative).to_bytes(4, "big"))
        digest.update(relative)
        digest.update(_snapshot_path_info(path).st_size.to_bytes(8, "big"))
        with path.open("rb") as stream:
            while chunk := stream.read(1024 * 1024):
                if time.monotonic() >= deadline:
                    raise ValueError("snapshot hashing exceeded its 30 second limit")
                digest.update(chunk)
    return digest.hexdigest()


def _host_fingerprint() -> str:
    from local_ai_hub.hardware import detect_hardware
    from local_ai_hub.model_capability_matrix import host_fingerprint

    value = host_fingerprint(detect_hardware())
    if not value:
        raise ValueError("host fingerprint is unavailable")
    return value


def _peak_working_set_bytes() -> int | None:
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes

        class Counters(ctypes.Structure):
            _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD),
                        ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
                        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t),
                        ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t), ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                        ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t),
                        ("PrivateUsage", ctypes.c_size_t)]

        counters = Counters()
        counters.cb = ctypes.sizeof(counters)
        psapi, kernel32 = ctypes.WinDLL("Psapi.dll", use_last_error=True), ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.GetCurrentProcess.restype = wintypes.HANDLE
        psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(Counters), wintypes.DWORD]
        psapi.GetProcessMemoryInfo.restype = wintypes.BOOL
        if psapi.GetProcessMemoryInfo(kernel32.GetCurrentProcess(), ctypes.byref(counters), counters.cb):
            value = int(counters.PeakWorkingSetSize)
            return value if value > 0 else None
        return None
    try:
        import resource

        value = int(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)
        value = value if platform.system() == "Darwin" else value * 1024
        return value if value > 0 else None
    except (ImportError, OSError, ValueError):
        return None


def _p95(values: list[float]) -> float:
    ordered = sorted(values)
    return ordered[max(0, math.ceil(len(ordered) * 0.95) - 1)]


def _full_relevance_judgments(dataset: dict[str, Any]) -> bool:
    """Qualify only exhaustive labels for the actual ranked pool (files, not chunks)."""
    file_scope = dataset.get("label_scope") == "file"
    ids = {doc["path" if file_scope else "document_id"] for doc in dataset["documents"]}
    positive_cases = [case for case in dataset["cases"] if not file_scope or not case["negative"]]
    for case in positive_cases:
        if file_scope:
            case = {"relevant_document_ids": case["expected_paths"],
                    "judged_negative_document_ids": case.get("judged_negative_paths"),
                    "unjudged_document_ids": case.get("unjudged_paths", [])}
        try:
            candidates, _, _ = full_candidate_judgments(case, ids, minimum_candidates=2)
        except ValueError:
            return False
        if set(candidates) != ids:
            return False  # The qualification benchmark ranks the entire corpus.
    return bool(positive_cases)


def _retrieval_metrics(cases: list[dict[str, Any]], ranked: dict[str, list[str]], *, full_relevance: bool) -> dict[str, float]:
    return _shared_retrieval_metrics(cases, ranked, full_relevance=full_relevance)


def _metrics_by_language(cases: list[dict[str, Any]], ranked: dict[str, list[str]], *, full_relevance: bool) -> dict[str, dict[str, float]]:
    return _shared_retrieval_metrics_by_language(cases, ranked, full_relevance=full_relevance)


def _case_counts(cases: list[dict[str, Any]]) -> dict[str, int]:
    return {language: sum(case["language"] == language for case in cases)
            for language in sorted({case["language"] for case in cases})}


def _dataset_metrics(dataset: dict[str, Any], ranked: dict[str, list[str]]) -> tuple[
    dict[str, float], dict[str, dict[str, float]],
]:
    full_relevance = _full_relevance_judgments(dataset)
    cases = dataset["cases"]
    if dataset.get("label_scope") == "file":
        paths = {document["document_id"]: document["path"] for document in dataset["documents"]}
        cases = [{
            **case,
            "relevant_document_ids": case["expected_paths"],
            "judged_negative_document_ids": case.get("judged_negative_paths"),
            "unjudged_document_ids": case.get("unjudged_paths", []),
        } for case in cases if not case["negative"]]
        # A file's first chunk in descending cosine order defines its rank.
        ranked = {case["case_id"]: list(dict.fromkeys(paths[item] for item in ranked[case["case_id"]]))
                  for case in cases}
    return (_retrieval_metrics(cases, ranked, full_relevance=full_relevance),
            _metrics_by_language(cases, ranked, full_relevance=full_relevance))


def _valid_no_match_observations(observations: Any, dataset: dict[str, Any],
                                 ranked: dict[str, list[str]]) -> bool:
    expected_ids = {row["case_id"] for row in dataset["cases"] if row["negative"]}
    if not isinstance(observations, dict) or observations.keys() != expected_ids:
        return False
    paths = {document["document_id"]: document["path"] for document in dataset["documents"]}
    for case_id, row in observations.items():
        top = ranked[case_id][0]
        if (not isinstance(row, dict) or row.get("top1_chunk_id") != top
                or row.get("top1_file_path") != paths[top] or not _finite_number(row.get("top1_cosine"))
                or not -1.0 <= row["top1_cosine"] <= 1.0):
            return False
    return True


def _reject_duplicate_json_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key: {key}")
        result[key] = value
    return result


def _read_bound_json(path: Path, limit: int, label: str) -> tuple[Any, bytes, str]:
    with path.open("rb") as stream:
        raw = stream.read(limit + 1)
    if len(raw) > limit:
        raise ValueError(f"{label} exceeds {limit} bytes")
    value = json.loads(raw, object_pairs_hook=_reject_duplicate_json_keys)
    return value, raw, hashlib.sha256(raw).hexdigest()


def _sha256(value: Any) -> bool:
    return (type(value) is str and len(value) == 64
            and all(char in "0123456789abcdef" for char in value))


def _positive_number(value: Any) -> bool:
    return _finite_number(value) and float(value) > 0


def _finite_number(value: Any) -> bool:
    if type(value) not in (int, float):
        return False
    try:
        return math.isfinite(float(value))
    except (OverflowError, ValueError):
        return False


def _review_base(candidate_sha256: str | None = None, dataset_sha256: str | None = None) -> dict[str, Any]:
    return {
        "schema": "embedding_retrieval_candidate_review.v1",
        "candidate_review_only": True,
        "qualification_receipt_issued": False,
        "activation_allowed": False,
        "provenance_assessment": {
            "candidate_and_dataset_byte_hashes": "verified_for_supplied_files",
            "operator_dataset_claims": "not_independently_verified",
            "reviewer_identity": "unverified_claim",
            "held_out_and_label_provenance": "operator_and_reviewer_claim_only",
            "runtime_measurements": "candidate_process_measurements_not_production_host_receipt",
        },
        "bindings": {
            "candidate_report_sha256": candidate_sha256,
            "dataset_sha256": dataset_sha256,
        },
    }


def _holdout_request_identities(dataset, run_id):
    from local_ai_hub.nomic_candidate_measurements import canonical_digest
    from local_ai_hub.nomic_managed_preset import NomicHoldoutInputs

    inputs = NomicHoldoutInputs()
    expected = {}
    for role, records, id_key in (("document", dataset.get("documents", []), "document_id"),
                                  ("query", dataset.get("cases", []), "case_id")):
        for record in records:
            source = json.dumps({"role": role, "language": record["language"], "text": record["text"]},
                                sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
            source_sha = hashlib.sha256(source).hexdigest()
            request_id = hashlib.sha256(
                f"{run_id}\0{role}\0{record[id_key]}\0{source_sha}".encode("utf-8")).hexdigest()
            prefix = inputs.add(record["text"], query=role == "query", language=record["language"])
            input_sha = canonical_digest([prefix])
            expected[request_id] = (role, record["language"], input_sha)
    return expected


def _validated_cuda_session(result, dataset, digest):
    """Replay the exact owner evidence, then bind it to the supplied document pool."""
    from local_ai_hub.nomic_candidate_measurements import (
        RUNTIME_ROSTER_SHA, canonical_digest, collect_candidate_session,
    )
    from local_ai_hub.nomic_managed_preset import NOMIC_Q5_SHA256

    measurement = result["candidate_measurement"]
    packet = measurement["cuda_session"]
    session = collect_candidate_session(**packet, now=datetime.now(timezone.utc).isoformat())
    run_id = session["run_id"]
    if (not re.fullmatch(r"[a-f0-9]{32}", run_id)
            or result.get("run_id", run_id) != run_id or result.get("synthetic_only", False) is not False
            or "cpu_terminal_receipt" in measurement or "cpu_runtime_receipt" in measurement
            or type(result["request_count"]) is not int
            or session["dataset_sha256"] != digest or result["model_digest"] != NOMIC_Q5_SHA256
            or measurement["runtime_manifest_sha256"] != RUNTIME_ROSTER_SHA
            or any(session[key] != result[key] for key in ("host_fingerprint", "runtime_fingerprint"))
            or any(session[key] != measurement[key] for key in (
                "owner_identity_sha256", "terminal_sha256", "observation_sha256",
                "cold_load_ms", "peak_memory_bytes", "peak_memory_basis"))
            or type(measurement["peak_memory_bytes"]) is not int
            or not _finite_number(measurement["cold_load_ms"])):
        raise ValueError("CUDA session identity mismatch")

    expected = _holdout_request_identities(dataset, run_id)
    if list(expected) != [row["request_id"] for row in session["requests"]]:
        raise ValueError("CUDA request order mismatch")
    counts = {(role, lang): 0 for role in ("document", "query") for lang in ("cs", "en")}
    public = []
    for row in session["requests"]:
        role, language, input_sha = expected[row["request_id"]]
        if (row["item_count"] != 1 or (row["role"], row["language"], row["input_sha256"])
                != (role, language, input_sha)):
            raise ValueError("CUDA request identity mismatch")
        counts[role, language] += 1
        public.append({
            "request_id": row["request_id"], "role": role, "language": language,
            "input_sha256": input_sha, "latency_ms": row["total_ms"],
            "owner_identity_sha256": session["owner_identity_sha256"],
            "runtime_fingerprint": session["runtime_fingerprint"],
            "cleanup_confirmed": True, "cleanup_receipt_id": None,
        })
    if min(counts.values()) < 20 or canonical_digest(public) != canonical_digest(result["requests"]):
        raise ValueError("CUDA public request evidence mismatch")
    return session


def _nomic_cpu_receipt_reasons(report: dict[str, Any], dataset: dict[str, Any],
                               dataset_sha256: str) -> list[str]:
    """Verify exported registered-owner CPU evidence without starting a runtime."""
    reasons: list[str] = []
    try:
        from local_ai_hub.nomic_candidate_measurements import (
            canonical_digest, cpu_heldout_owner_identity, nomic_cpu_capability_fingerprint,
        )
        from local_ai_hub.nomic_contract import NOMIC_V2_MOE_MODEL
        from local_ai_hub.nomic_managed_preset import NOMIC_Q5_SHA256
        from local_ai_hub.nomic_retrieval_config import (
            NOMIC_CPU_PROFILE, NOMIC_CPU_RUNTIME_ROSTER_SHA,
            nomic_input_protocol_id, parse_nomic_cpu_runtime_receipt,
        )

        measurement = report.get("candidate_measurement")
        if type(measurement) is not dict:
            return ["candidate_nomic_cpu_measurement_missing"]
        owner = measurement.get("cpu_runtime_receipt")
        terminal = measurement.get("cpu_terminal_receipt")
        host = report.get("host_fingerprint")
        if type(host) is not str or not _sha256(host):
            reasons.append("candidate_nomic_cpu_host_invalid")
        try:
            parsed_owner = parse_nomic_cpu_runtime_receipt(
                owner, expected_host_fingerprint=host if _sha256(host) else None,
            )
        except (TypeError, ValueError, OverflowError):
            parsed_owner = None
            reasons.append("candidate_nomic_cpu_runtime_receipt_invalid")
        if type(terminal) is not dict:
            reasons.append("candidate_nomic_cpu_terminal_receipt_missing")
            return sorted(set(reasons))

        terminal_keys = {
            "schema", "runner_version", "run_id", "dataset_sha256", "model_digest", "backend", "device",
            "cpu_capabilities", "cpu_capabilities_sha256", "measured_at", "valid_until", "host_fingerprint",
            "runtime_fingerprint", "runtime_manifest_sha256", "runtime_roster_sha256",
            "owner_identity_sha256", "owner_process_created", "cpu_runtime_receipt", "cold_started_ns",
            "ready_ns", "terminal_ns", "preclose_peak_rss_bytes", "preclose_peak_rss_basis",
            "retained_job_peak_bytes", "retained_job_peak_basis", "requests", "request_plan_sha256",
            "request_results_sha256", "request_count", "cleanup_receipt_id", "cleanup_confirmed",
            "candidate_only", "production_authorized", "qualification_receipt_issued", "activation_allowed",
            "fallback", "terminal_sha256",
        }
        if set(terminal) != terminal_keys:
            reasons.append("candidate_nomic_cpu_terminal_fields_invalid")
        if terminal.get("schema") != "nomic_cpu_heldout_terminal.v2":
            reasons.append("candidate_nomic_cpu_terminal_version_invalid")
        if terminal.get("runner_version") != "nomic_cpu_heldout_runner.v2":
            reasons.append("candidate_nomic_cpu_runner_version_invalid")
        if (terminal.get("candidate_only") is not True
                or terminal.get("production_authorized") is not False
                or terminal.get("qualification_receipt_issued") is not False
                or terminal.get("activation_allowed") is not False
                or terminal.get("fallback") is not False):
            reasons.append("candidate_nomic_cpu_authority_flags_invalid")
        if terminal.get("dataset_sha256") != dataset_sha256:
            reasons.append("candidate_nomic_cpu_dataset_digest_mismatch")
        if (terminal.get("model_digest") != NOMIC_Q5_SHA256
                or terminal.get("backend") != "llama_cpp" or terminal.get("device") != "cpu"):
            reasons.append("candidate_nomic_cpu_model_route_invalid")
        if terminal.get("host_fingerprint") != host:
            reasons.append("candidate_nomic_cpu_host_mismatch")
        if parsed_owner is not None:
            if (owner.get("model_digest") != NOMIC_Q5_SHA256 or owner.get("backend") != "llama_cpp"
                    or owner.get("device") != "cpu" or owner.get("cleanup_confirmed") is not True
                    or not owner.get("owner_started")
                    or terminal.get("cpu_runtime_receipt") != owner
                    or terminal.get("runtime_fingerprint") != parsed_owner.runtime_fingerprint
                    or report.get("runtime_fingerprint") != parsed_owner.runtime_fingerprint
                    or terminal.get("host_fingerprint") != parsed_owner.host_fingerprint
                    or terminal.get("runtime_manifest_sha256") != parsed_owner.runtime_manifest_sha256
                    or terminal.get("runtime_roster_sha256") != NOMIC_CPU_RUNTIME_ROSTER_SHA
                    or parsed_owner.runtime_roster_sha256 != NOMIC_CPU_RUNTIME_ROSTER_SHA
                    or measurement.get("runtime_manifest_sha256") != parsed_owner.runtime_manifest_sha256
                    or measurement.get("runtime_roster_sha256") != NOMIC_CPU_RUNTIME_ROSTER_SHA):
                reasons.append("candidate_nomic_cpu_runtime_binding_mismatch")
            runtime_summary = report.get("runtime")
            if (type(runtime_summary) is not dict
                    or runtime_summary.get("backend") != "llama_cpp"
                    or runtime_summary.get("device") != "cpu"
                    or runtime_summary.get("runtime_fingerprint") != parsed_owner.runtime_fingerprint
                    or runtime_summary.get("runtime_manifest_sha256") != parsed_owner.runtime_manifest_sha256
                    or runtime_summary.get("runtime_roster_sha256") != NOMIC_CPU_RUNTIME_ROSTER_SHA):
                reasons.append("candidate_nomic_cpu_runtime_summary_mismatch")
        expected_space = canonical_digest({
            "model": NOMIC_V2_MOE_MODEL, "model_sha256": NOMIC_Q5_SHA256,
            "backend": "llama_cpp", "device": "cpu", "dimension": 256,
            "normalized": True, "input_protocol": nomic_input_protocol_id(256),
            "runtime_fingerprint": terminal.get("runtime_fingerprint"),
            "cpu_capabilities_sha256": terminal.get("cpu_capabilities_sha256"),
            "profile": NOMIC_CPU_PROFILE,
        })
        model = report.get("model")
        if type(model) is not dict or model.get("embedding_space_id") != expected_space:
            reasons.append("candidate_nomic_cpu_embedding_space_mismatch")
        if (measurement.get("terminal_sha256") != terminal.get("terminal_sha256")
                or not _sha256(terminal.get("terminal_sha256"))):
            reasons.append("candidate_nomic_cpu_terminal_digest_binding_mismatch")
        try:
            terminal_without_digest = {key: value for key, value in terminal.items() if key != "terminal_sha256"}
            if canonical_digest(terminal_without_digest) != terminal.get("terminal_sha256"):
                reasons.append("candidate_nomic_cpu_terminal_digest_invalid")
        except (TypeError, ValueError, OverflowError):
            reasons.append("candidate_nomic_cpu_terminal_digest_invalid")

        try:
            process_created = terminal.get("owner_process_created")
            owner_pid = owner.get("owner_pid") if type(owner) is dict else None
            owner_identity = cpu_heldout_owner_identity(owner, (owner_pid, process_created))
            if (terminal.get("owner_identity_sha256") != owner_identity
                    or measurement.get("owner_identity_sha256") != owner_identity):
                reasons.append("candidate_nomic_cpu_owner_identity_mismatch")
        except (TypeError, ValueError, OverflowError):
            reasons.append("candidate_nomic_cpu_owner_identity_invalid")

        caps = terminal.get("cpu_capabilities")
        try:
            expected_capabilities = nomic_cpu_capability_fingerprint(caps, host_fingerprint=host)
            if (terminal.get("cpu_capabilities_sha256") != expected_capabilities
                    or measurement.get("cpu_capabilities_sha256") != expected_capabilities
                    or owner.get("cpu_capabilities_sha256") != expected_capabilities):
                reasons.append("candidate_nomic_cpu_capability_binding_mismatch")
        except (TypeError, ValueError, OverflowError):
            reasons.append("candidate_nomic_cpu_capabilities_invalid")

        if (type(terminal.get("cleanup_confirmed")) is not bool or terminal.get("cleanup_confirmed") is not True
                or terminal.get("cleanup_receipt_id") != (owner.get("cleanup_receipt_id") if type(owner) is dict else None)
                or type(terminal.get("cleanup_receipt_id")) is not str
                or type(terminal.get("preclose_peak_rss_bytes")) is not int
                or terminal.get("preclose_peak_rss_bytes", 0) <= 0
                or terminal.get("preclose_peak_rss_basis") != "retained_process_peak_working_set_bytes"
                or type(terminal.get("retained_job_peak_bytes")) is not int
                or terminal.get("retained_job_peak_bytes", 0) <= 0
                or terminal.get("retained_job_peak_basis") != "retained_windows_job_peak_memory_used_bytes"
                or type(terminal.get("cold_started_ns")) is not int
                or type(terminal.get("ready_ns")) is not int
                or type(terminal.get("terminal_ns")) is not int
                or not (0 <= terminal.get("cold_started_ns", -1) <= terminal.get("ready_ns", -1)
                        <= terminal.get("terminal_ns", -1) < 2**63)):
            reasons.append("candidate_nomic_cpu_cleanup_or_measurement_invalid")
        if (type(measurement.get("peak_memory_bytes")) is not int
                or type(measurement.get("preclose_peak_rss_bytes")) is not int
                or measurement.get("peak_memory_bytes") != terminal.get("retained_job_peak_bytes")
                or measurement.get("peak_memory_basis") != terminal.get("retained_job_peak_basis")
                or measurement.get("preclose_peak_rss_bytes") != terminal.get("preclose_peak_rss_bytes")
                or not _finite_number(measurement.get("cold_load_ms"))
                or abs(float(measurement.get("cold_load_ms", -1))
                       - (terminal.get("ready_ns", 0) - terminal.get("cold_started_ns", 0)) / 1e6) > 0.001):
            reasons.append("candidate_nomic_cpu_measurement_mismatch")

        try:
            measured_at = datetime.fromisoformat(str(terminal.get("measured_at", "")).replace("Z", "+00:00"))
            valid_until = datetime.fromisoformat(str(terminal.get("valid_until", "")).replace("Z", "+00:00"))
            if (measured_at.tzinfo is None or valid_until.tzinfo is None
                    or not measured_at <= datetime.now(timezone.utc) < valid_until
                    or valid_until > measured_at + __import__("datetime").timedelta(hours=24)):
                reasons.append("candidate_nomic_cpu_receipt_expired_or_invalid")
        except (TypeError, ValueError, OverflowError):
            reasons.append("candidate_nomic_cpu_receipt_expiry_invalid")

        requests = terminal.get("requests")
        public_requests = report.get("requests")
        run_id = terminal.get("run_id")
        if type(report.get("run_id")) is str and report.get("run_id") != run_id:
            reasons.append("candidate_nomic_cpu_run_id_mismatch")
        if type(run_id) is not str or not run_id:
            reasons.append("candidate_nomic_cpu_run_id_invalid")
            expected = {}
        else:
            expected = _holdout_request_identities(dataset, run_id)
        if (type(requests) is not list or type(public_requests) is not list
                or len(requests) != len(expected) or len(public_requests) != len(expected)
                or type(terminal.get("request_count")) is not int or terminal.get("request_count") != len(expected)):
            reasons.append("candidate_nomic_cpu_request_count_mismatch")
        else:
            request_rows: dict[str, dict[str, Any]] = {}
            for row in requests:
                if type(row) is not dict or type(row.get("request_id")) is not str or row["request_id"] in request_rows:
                    reasons.append("candidate_nomic_cpu_request_receipt_invalid")
                    continue
                request_rows[row["request_id"]] = row
            public_rows: dict[str, dict[str, Any]] = {}
            for row in public_requests:
                if type(row) is not dict or type(row.get("request_id")) is not str or row["request_id"] in public_rows:
                    reasons.append("candidate_nomic_cpu_public_request_invalid")
                    continue
                public_rows[row["request_id"]] = row
            if set(request_rows) != set(expected) or set(public_rows) != set(expected):
                reasons.append("candidate_nomic_cpu_request_roster_mismatch")
            elif list(request_rows) != list(expected) or list(public_rows) != list(expected):
                reasons.append("candidate_nomic_cpu_request_order_mismatch")
            if not 80 <= len(expected) <= 160:
                reasons.append("candidate_nomic_cpu_request_count_outside_contract")
            counts = {(role, language): 0
                      for role in ("query", "document") for language in ("cs", "en")}
            previous_completed_ns = None
            ready_ns = terminal.get("ready_ns")
            terminal_ns = terminal.get("terminal_ns")
            if type(ready_ns) is int and type(terminal_ns) is int:
                for measured_row in requests:
                    if type(measured_row) is not dict:
                        continue
                    started_ns = measured_row.get("started_ns")
                    completed_ns = measured_row.get("completed_ns")
                    if (type(started_ns) is not int or type(completed_ns) is not int
                            or not 0 <= started_ns < 2**63 or not 0 <= completed_ns < 2**63
                            or started_ns < ready_ns or completed_ns < started_ns
                            or completed_ns > terminal_ns
                            or (previous_completed_ns is not None and started_ns < previous_completed_ns)):
                        reasons.append("candidate_nomic_cpu_request_timing_invalid")
                        break
                    previous_completed_ns = completed_ns
                    role_key = (measured_row.get("role"), measured_row.get("language"))
                    if role_key in counts:
                        counts[role_key] += 1
            if any(count < 20 for count in counts.values()):
                reasons.append("candidate_nomic_cpu_request_coverage_invalid")
            for request_id, (role, language, input_sha) in expected.items():
                row = request_rows.get(request_id, {})
                public = public_rows.get(request_id, {})
                if (set(row) != {"request_id", "role", "language", "input_sha256", "started_ns",
                                 "completed_ns", "latency_ms", "owner_identity_sha256", "result_verified"}
                        or row.get("role") != role or row.get("language") != language or row.get("input_sha256") != input_sha
                        or row.get("result_verified") is not True
                        or row.get("owner_identity_sha256") != terminal.get("owner_identity_sha256")
                        or type(row.get("started_ns")) is not int or type(row.get("completed_ns")) is not int
                        or row.get("completed_ns", -1) < row.get("started_ns", 0)
                        or type(row.get("latency_ms")) is not float or not _finite_number(row.get("latency_ms"))
                        or row["latency_ms"] < 0
                        or abs(row.get("latency_ms", -1) - (row.get("completed_ns", 0) - row.get("started_ns", 0)) / 1e6) > 0.001):
                    reasons.append("candidate_nomic_cpu_request_receipt_mismatch")
                if (set(public) != {"request_id", "role", "language", "input_sha256", "latency_ms",
                                   "owner_identity_sha256", "runtime_fingerprint",
                                   "cleanup_confirmed", "cleanup_receipt_id"}
                        or public.get("role") != role or public.get("language") != language
                        or public.get("input_sha256") != input_sha
                        or public.get("owner_identity_sha256") != terminal.get("owner_identity_sha256")
                        or public.get("runtime_fingerprint") != terminal.get("runtime_fingerprint")
                        or public.get("cleanup_confirmed") is not True
                        or public.get("cleanup_receipt_id") != terminal.get("cleanup_receipt_id")
                        or not _finite_number(public.get("latency_ms"))
                        or abs(float(public.get("latency_ms", -1)) - float(row.get("latency_ms", -2))) > 0.001):
                    reasons.append("candidate_nomic_cpu_public_request_mismatch")
            if (canonical_digest([{key: row[key] for key in ("request_id", "role", "language", "input_sha256")}
                                  for row in requests if type(row) is dict and all(key in row for key in (
                                      "request_id", "role", "language", "input_sha256"))]) != terminal.get("request_plan_sha256")
                    or canonical_digest([{key: row[key] for key in ("request_id", "completed_ns", "latency_ms", "result_verified")}
                                         for row in requests if type(row) is dict and all(key in row for key in (
                                             "request_id", "completed_ns", "latency_ms", "result_verified"))])
                    != terminal.get("request_results_sha256")):
                reasons.append("candidate_nomic_cpu_request_digest_mismatch")
    except (AttributeError, KeyError, TypeError, ValueError, OverflowError, UnicodeError):
        reasons.append("candidate_nomic_cpu_evidence_invalid")
    return sorted(set(reasons))


def _registered_nomic_report(result, raw_dataset):
    from local_ai_hub.embedding_retrieval_eval import parse_heldout_retrieval_dataset
    from local_ai_hub.nomic_candidate_measurements import canonical_digest
    from local_ai_hub.nomic_contract import NOMIC_V2_MOE_MODEL, nomic_input_protocol_id
    from local_ai_hub.nomic_retrieval_config import NOMIC_CPU_PROFILE

    dataset, digest = parse_heldout_retrieval_dataset(raw_dataset)
    measurement = result["candidate_measurement"]
    cuda = result["device"] == "cuda:0"
    producer = measurement["producer"]
    if (result["success"] is not True or result["candidate_only"] is not True
            or result["production_authorized"] is not False or result["cleanup_confirmed"] is not True
            or result["backend"] != "llama_cpp" or result["device"] not in ("cpu", "cuda:0")
            or result["dataset_sha256"] != digest or result["operator_id"] != dataset["operator_id"]
            or result["held_out_claimed_by_operator"] is not True
            or type(result["request_count"]) is not int or type(result["requests"]) is not list
            or result["request_count"] != len(result["requests"])
            or result["request_count"] != len(dataset["documents"]) + len(dataset["cases"])
            or result["retrieval_judgment_scope"] != "full_relevance"
            or result.get("terminal", True) is not True
            or any(result.get(key, False) is not False for key in (
                "partial", "outcome_unknown", "fallback", "cleanup_unconfirmed", "in_progress", "cancelled",
                "timed_out", "retryable", "request_not_sent", "operation_not_started", "synthetic_only"))
            or measurement["provenance_status"] != "unverified_operator_assertion"
            or not _sha256(measurement["operator_attestation_sha256"])
            or not _sha256(producer["service_sha256"])):
        raise ValueError("invalid registered Nomic measurement")
    # Service-only reports omit the HTTP counters. If present they must
    # describe exactly one charged 512-token call per held-out input.
    if "measurement_budget_usage" in result:
        count = result["request_count"]
        expected_usage = {"auxiliary_calls": count, "physical_calls": count,
                          "auxiliary_input_tokens": count * 512, "physical_input_tokens": count * 512}
        usage = result["measurement_budget_usage"]
        if (type(usage) is not dict or usage.keys() != expected_usage.keys()
                or any(type(usage[key]) is not int or usage[key] != value for key, value in expected_usage.items())):
            raise ValueError("registered Nomic measurement budget mismatch")
    if cuda:
        from local_ai_hub.nomic_managed_preset import nomic_cuda_embedding_space

        terminal = _validated_cuda_session(result, dataset, digest)
        space = nomic_cuda_embedding_space(NOMIC_V2_MOE_MODEL)["embedding_space_id"]
        roster = measurement["runtime_manifest_sha256"]
    else:
        if "cuda_session" in measurement or "observation_sha256" in measurement:
            raise ValueError("CUDA evidence on a CPU report")
        terminal = measurement["cpu_terminal_receipt"]
        roster = measurement["runtime_roster_sha256"]
        space = canonical_digest({
            "model": NOMIC_V2_MOE_MODEL, "model_sha256": result["model_digest"],
            "backend": "llama_cpp", "device": "cpu", "dimension": 256, "normalized": True,
            "input_protocol": nomic_input_protocol_id(256), "runtime_fingerprint": result["runtime_fingerprint"],
            "cpu_capabilities_sha256": measurement["cpu_capabilities_sha256"], "profile": NOMIC_CPU_PROFILE,
        })
    if type(terminal["run_id"]) is not str or not re.fullmatch(r"[a-f0-9]{32}", terminal["run_id"]):
        raise ValueError("invalid registered Nomic run ID")
    derived = {
        "candidate_status": "candidate_only", "run_id": terminal["run_id"],
        "source": {"path": "src/local_ai_hub/nomic_candidate_execution.py", "sha256": producer["source_sha256"]},
        "evaluator": {"id": "embedding_retrieval_eval.v1", "sha256": producer["evaluator_sha256"]},
        "dataset": {"sha256": digest, "operator_id": dataset["operator_id"], "held_out_claimed_by_operator": True,
                    "document_count": len(dataset["documents"]), "case_count": len(dataset["cases"]),
                    "case_count_by_query_language": _case_counts(dataset["cases"])},
        "model": {"identity_basis": "gguf_sha256", "tree_sha256": result["model_digest"],
                  "embedding_runtime_digest": result["model_digest"], "embedding_space_id": space,
                  "digest_matched_by_embedding_runtime": True},
        "runtime": {"backend": "llama_cpp", "device": result["device"], "runtime_fingerprint": result["runtime_fingerprint"],
                    "runtime_manifest_sha256": measurement["runtime_manifest_sha256"],
                    "runtime_roster_sha256": roster},
        "purpose": ["embedding_retrieval.query.v1", "embedding_retrieval.document.v1"],
    }
    # Never silently replace a contradictory identity supplied alongside
    # the native receipt. Exact duplicates are safe to replay.
    for key in derived.keys() & result.keys():
        if canonical_digest(result[key]) != canonical_digest(derived[key]):
            raise ValueError("registered Nomic identity contradicts the supplied evidence")
    return {**result, **derived}


def _registered_measurement_groups(report: dict[str, Any], budgets: dict[str, Any]) -> list[dict[str, Any]]:
    """Called after the registered report and its bound request roster pass review."""
    from local_ai_hub.nomic_candidate_measurements import (
        _aggregate_verified_sessions, aggregate_candidate_measurements,
    )

    measurement = report["candidate_measurement"]
    languages = ["cs", "en"]
    if report["device"] == "cuda:0":
        return aggregate_candidate_measurements(
            [measurement["cuda_session"]], languages=languages, budgets=budgets,
            now=datetime.now(timezone.utc).isoformat())["groups"]

    # CPU timing begins after readiness. Keep the separately measured startup
    # cost and derive durations from the retained owner's monotonic clock.
    terminal = measurement["cpu_terminal_receipt"]
    session = {key: terminal[key] for key in (
        "run_id", "dataset_sha256", "host_fingerprint", "runtime_fingerprint",
        "owner_identity_sha256", "valid_until")}
    session.update(
        started_at=terminal["measured_at"],
        cold_load_ms=(terminal["ready_ns"] - terminal["cold_started_ns"]) / 1e6,
        peak_memory_bytes=terminal["retained_job_peak_bytes"],
        requests=[{**row, "load_state": "warm",
                   "total_ms": (row["completed_ns"] - row["started_ns"]) / 1e6}
                  for row in terminal["requests"]],
    )
    return _aggregate_verified_sessions(
        [session], languages, budgets, cpu_capabilities=terminal["cpu_capabilities_sha256"])["groups"]


def review_candidate_report(candidate_report_path: Path, dataset_path: Path,
                            reviewer_policy_path: Path) -> dict[str, Any]:
    """Review measured candidate evidence against explicit, bound reviewer claims.

    This function never issues a qualification receipt or enables a route. The
    reviewer ID, held-out assertion, labels and thresholds remain unauthenticated
    claims; this output is only a review artifact for the exact supplied bytes.
    """
    incomplete: list[str] = []
    failed: list[str] = []
    try:
        report, _report_bytes, report_sha = _read_bound_json(
            candidate_report_path, MAX_CANDIDATE_REPORT_BYTES, "candidate report",
        )
        dataset, _dataset_bytes, dataset_sha = _read_bound_json(
            dataset_path, MAX_DATASET_BYTES, "dataset",
        )
        policy, _policy_bytes, policy_sha = _read_bound_json(
            reviewer_policy_path, MAX_REVIEW_POLICY_BYTES, "reviewer policy",
        )
    except (OSError, ValueError, UnicodeError, json.JSONDecodeError) as exc:
        review = _review_base()
        review.update(review_result="candidate_review_incomplete", reasons=[f"input_unreadable:{type(exc).__name__}"])
        return review

    review = _review_base(report_sha, dataset_sha)
    review["review_policy_sha256"] = policy_sha
    registered = isinstance(report, dict) and report.get("schema") == "nomic_embedding_retrieval_candidate.v1"
    registered_cuda = registered and report.get("device") == "cuda:0"
    if registered:
        try:
            report = _registered_nomic_report(report, _dataset_bytes)
        except (KeyError, TypeError, ValueError, OverflowError, AttributeError):
            review.update(review_result="candidate_review_incomplete", reasons=[
                "registered_cuda_result_invalid" if registered_cuda else "registered_cpu_result_invalid"
            ])
            return review
    elif not isinstance(report, dict) or report.get("schema") != "embedding_retrieval_candidate_report.v1":
        incomplete.append("candidate_report_schema_invalid")
        report = {}
    dataset_valid = False
    if not isinstance(dataset, dict) or dataset.get("schema") != "embedding_retrieval_dataset.v1":
        incomplete.append("dataset_schema_invalid")
        dataset = {}
    else:
        try:
            _validate_dataset(dataset)
            dataset_valid = True
        except ValueError:
            incomplete.append("dataset_content_invalid")
    full_relevance = dataset_valid and _full_relevance_judgments(dataset)
    judgment_scope = "full_relevance" if full_relevance else "known_positive_only" if dataset_valid else "invalid"
    if dataset_valid and not full_relevance:
        incomplete.append("full_relevance_judgments_required")
    if report.get("retrieval_judgment_scope", judgment_scope) != judgment_scope:
        incomplete.append("candidate_retrieval_judgment_scope_mismatch")
    if not isinstance(policy, dict) or policy.get("schema") != "embedding_retrieval_reviewer_policy.v1":
        incomplete.append("review_policy_schema_invalid")
        policy = {}

    reported_dataset = report.get("dataset") if isinstance(report.get("dataset"), dict) else {}
    if (report.get("candidate_status") != "candidate_only"
            or report.get("qualification_receipt_issued") is not False
            or report.get("activation_allowed") is not False):
        incomplete.append("candidate_report_not_candidate_only")
    if reported_dataset.get("sha256") != dataset_sha:
        incomplete.append("dataset_sha256_mismatch")
    if dataset.get("held_out") is not True or not isinstance(dataset.get("operator_id"), str):
        incomplete.append("dataset_operator_attestation_missing")
    if reported_dataset.get("held_out_claimed_by_operator") is not True:
        incomplete.append("candidate_dataset_attestation_missing")
    actual_case_counts = _case_counts(dataset["cases"]) if dataset_valid else {}
    if reported_dataset.get("case_count") != len(dataset.get("cases", [])):
        incomplete.append("candidate_dataset_case_count_mismatch")
    if reported_dataset.get("document_count") != len(dataset.get("documents", [])):
        incomplete.append("candidate_dataset_document_count_mismatch")
    if reported_dataset.get("case_count_by_query_language") != actual_case_counts:
        incomplete.append("candidate_dataset_language_counts_mismatch")
    scope = dataset.get("label_scope", "document")
    if report.get("retrieval_scope", "document") != scope:
        incomplete.append("candidate_retrieval_scope_mismatch")
    if policy.get("retrieval_scope", "document") != scope:
        incomplete.append("review_retrieval_scope_mismatch")
    if scope == "file" and reported_dataset.get("provenance") != dataset.get("provenance"):
        incomplete.append("candidate_file_provenance_mismatch")

    evaluator = report.get("evaluator") if isinstance(report.get("evaluator"), dict) else {}
    source = report.get("source") if isinstance(report.get("source"), dict) else {}
    model = report.get("model") if isinstance(report.get("model"), dict) else {}
    runtime = report.get("runtime") if isinstance(report.get("runtime"), dict) else {}
    runtime_fingerprint = report.get("runtime_fingerprint")
    identity = {
        "run_id": report.get("run_id"),
        "evaluator_sha256": evaluator.get("sha256"),
        "source_sha256": source.get("sha256"),
        "model_tree_sha256": model.get("tree_sha256"),
        "host_fingerprint": report.get("host_fingerprint"),
    }
    for name, value in identity.items():
        if type(value) is not str or not value.strip():
            incomplete.append(f"candidate_{name}_missing")
        elif name != "run_id" and not _sha256(value):
            incomplete.append(f"candidate_{name}_invalid")
    if registered:
        measurement = report["candidate_measurement"]
        identity["service_sha256"] = measurement["producer"]["service_sha256"]
        device_fields = (("observation_sha256",) if registered_cuda
                         else ("runtime_roster_sha256", "cpu_capabilities_sha256"))
        for field in ("terminal_sha256", "operator_attestation_sha256", "runtime_manifest_sha256",
                      *device_fields):
            identity[field] = measurement.get(field)
    if evaluator.get("id") != ("embedding_retrieval_eval.v1" if registered else "qualify_embedding_retrieval.v1"):
        incomplete.append("candidate_evaluator_id_invalid")
    if source.get("path") != ("src/local_ai_hub/nomic_candidate_execution.py" if registered
                              else "src/local_ai_hub/embeddings.py"):
        incomplete.append("candidate_source_identity_invalid")
    nomic_cpu_route = runtime.get("backend") == "llama_cpp" and runtime.get("device") == "cpu"
    runtime_digest = model.get("embedding_runtime_digest")
    if not _sha256(runtime_digest):
        incomplete.append("candidate_model_runtime_digest_missing_or_invalid")
    if nomic_cpu_route or registered_cuda:
        from local_ai_hub.nomic_managed_preset import NOMIC_Q5_SHA256

        if model.get("identity_basis") != "gguf_sha256":
            incomplete.append("candidate_model_identity_basis_invalid")
        if (model.get("tree_sha256") != NOMIC_Q5_SHA256
                or runtime_digest != NOMIC_Q5_SHA256):
            incomplete.append("candidate_nomic_model_digest_mismatch" if registered_cuda
                              else "candidate_nomic_cpu_model_digest_mismatch")
        if model.get("digest_matched_by_embedding_runtime") is not True:
            incomplete.append("candidate_model_digest_attestation_missing")
        if runtime_fingerprint != runtime.get("runtime_fingerprint"):
            incomplete.append("candidate_runtime_fingerprint_mismatch")
        if nomic_cpu_route:
            incomplete.extend(_nomic_cpu_receipt_reasons(report, dataset, dataset_sha))
    else:
        if model.get("identity_basis") != "snapshot_tree_sha256":
            incomplete.append("candidate_model_identity_basis_invalid")
        if _sha256(runtime_digest) and runtime_digest != model.get("tree_sha256"):
            incomplete.append("candidate_model_runtime_digest_mismatch")
        if model.get("digest_matched_by_embedding_runtime") is not True:
            incomplete.append("candidate_model_digest_attestation_missing")
        if (not isinstance(runtime.get("backend"), str) or not runtime["backend"].strip()
                or not isinstance(runtime.get("device"), str) or not runtime["device"].strip()
                or not isinstance(runtime.get("python"), str) or not runtime["python"].strip()
                or not isinstance(runtime.get("packages"), dict) or not runtime["packages"]
                or any(not isinstance(key, str) or not key.strip() or not isinstance(value, str) or not value.strip()
                       for key, value in (runtime.get("packages", {}) if isinstance(runtime.get("packages"), dict) else {}).items())):
            incomplete.append("candidate_runtime_identity_missing")
        elif runtime_fingerprint != stable_hash(runtime):
            incomplete.append("candidate_runtime_fingerprint_mismatch")
        if runtime.get("backend") != "sentence-transformers" or runtime.get("device") != "cpu":
            incomplete.append("candidate_runtime_route_invalid")
    if not isinstance(model.get("embedding_space_id"), str) or not model["embedding_space_id"].strip():
        incomplete.append("candidate_embedding_space_id_missing")
    purposes = report.get("purpose")
    if (not isinstance(purposes, list)
            or any(not isinstance(item, str) for item in purposes)
            or set(purposes) != {"embedding_retrieval.query.v1", "embedding_retrieval.document.v1"}):
        incomplete.append("candidate_purpose_identity_invalid")
    if reported_dataset.get("operator_id") != dataset.get("operator_id"):
        incomplete.append("dataset_operator_id_mismatch")

    bindings = policy.get("bindings") if isinstance(policy.get("bindings"), dict) else {}
    expected_bindings = {"candidate_report_sha256": report_sha, "dataset_sha256": dataset_sha, **identity}
    for name, expected in expected_bindings.items():
        supplied = bindings.get(name)
        if not isinstance(supplied, str) or not supplied.strip():
            incomplete.append(f"review_binding_missing:{name}")
        elif supplied != expected:
            incomplete.append(
                "candidate_report_sha256_mismatch" if name == "candidate_report_sha256"
                else f"review_binding_mismatch:{name}"
            )

    reviewer_id = policy.get("reviewer_id")
    if not isinstance(reviewer_id, str) or not reviewer_id.strip():
        incomplete.append("reviewer_id_missing")
    elif registered and reviewer_id.strip().casefold() == dataset["operator_id"].strip().casefold():
        incomplete.append("independent_reviewer_required")
    dataset_review = policy.get("dataset_review") if isinstance(policy.get("dataset_review"), dict) else {}
    review["reviewer_claim"] = {
        "reviewer_id": reviewer_id if isinstance(reviewer_id, str) else None,
        "decision": _review_json_safe(policy.get("decision")),
        "identity_authenticated": False,
        "dataset_review": _review_json_safe(dataset_review),
    }
    if dataset_review.get("operator_id") != dataset.get("operator_id"):
        incomplete.append("review_dataset_operator_id_mismatch")
    if dataset_review.get("held_out_confirmed") is not True:
        incomplete.append("reviewer_held_out_claim_missing")
    if not isinstance(dataset_review.get("label_provenance"), str) or not dataset_review["label_provenance"].strip():
        incomplete.append("reviewer_label_provenance_missing")

    try:
        expires = datetime.fromisoformat(str(policy.get("expires_at", "")).replace("Z", "+00:00"))
        if expires.tzinfo is None:
            raise ValueError("expiry must include timezone")
        if expires <= datetime.now(timezone.utc):
            incomplete.append("review_policy_expired")
    except (TypeError, ValueError, OverflowError):
        incomplete.append("review_policy_expiry_invalid")

    case_counts = reported_dataset.get(
        "positive_case_count_by_query_language" if scope == "file" else "case_count_by_query_language"
    )
    thresholds = policy.get("quality_thresholds_by_language")
    if not isinstance(case_counts, dict) or not case_counts:
        incomplete.append("candidate_language_case_counts_missing")
        case_counts = {}
    if not isinstance(thresholds, dict) or not thresholds:
        incomplete.append("review_language_thresholds_missing")
        thresholds = {}

    cases = dataset.get("cases", []) if dataset_valid else []
    documents = dataset.get("documents", []) if dataset_valid else []
    if scope == "file" and dataset_valid:
        positives = [case for case in cases if not case["negative"]]
        if case_counts != _case_counts(positives):
            incomplete.append("candidate_positive_case_counts_mismatch")
        if reported_dataset.get("no_match_case_count") != len(cases) - len(positives):
            incomplete.append("candidate_no_match_case_count_mismatch")
        if reported_dataset.get("file_count") != len(dataset["provenance"]["source_files_sha256"]):
            incomplete.append("candidate_file_count_mismatch")
    expected_case_ids = {case["case_id"] for case in cases}
    expected_document_ids = {document["document_id"] for document in documents}
    raw_rankings = report.get("ranked_document_ids")
    rankings: dict[str, list[str]] = {}
    rankings_valid = isinstance(raw_rankings, dict)
    if not rankings_valid:
        incomplete.append("candidate_rankings_missing")
    else:
        if set(raw_rankings) != expected_case_ids:
            incomplete.append("candidate_ranking_case_set_mismatch")
            rankings_valid = False
        for case_id, ranked_ids in raw_rankings.items():
            if case_id not in expected_case_ids:
                continue
            if not isinstance(ranked_ids, list) or any(not isinstance(item, str) or not item for item in ranked_ids):
                incomplete.append(f"candidate_ranking_ids_invalid:{case_id}")
                rankings_valid = False
                continue
            if len(ranked_ids) != len(set(ranked_ids)):
                incomplete.append(f"candidate_ranking_duplicate_document_id:{case_id}")
                rankings_valid = False
            unknown_ids = set(ranked_ids) - expected_document_ids
            if unknown_ids:
                incomplete.append(f"candidate_ranking_unknown_document_id:{case_id}")
                rankings_valid = False
            if expected_document_ids - set(ranked_ids):
                incomplete.append(f"candidate_ranking_document_set_mismatch:{case_id}")
                rankings_valid = False
            rankings[case_id] = ranked_ids

    verified_overall: dict[str, float] | None = None
    by_language: dict[str, dict[str, float]] = {}
    if dataset_valid and rankings_valid and set(rankings) == expected_case_ids:
        verified_overall, by_language = _dataset_metrics(dataset, rankings)
        if not _reported_metrics_match(report.get("retrieval_metrics"), verified_overall):
            incomplete.append("candidate_retrieval_metrics_mismatch")
        if not _reported_language_metrics_match(report.get("retrieval_metrics_by_query_language"), by_language):
            incomplete.append("candidate_language_metrics_mismatch")
        if scope == "file" and not _valid_no_match_observations(report.get("negative_no_match"), dataset, rankings):
            incomplete.append("candidate_no_match_observations_mismatch")
    else:
        incomplete.append("candidate_metrics_unverifiable_without_rankings")

    if set(by_language) != set(case_counts):
        incomplete.append("candidate_language_case_set_mismatch")
    if set(thresholds) != set(by_language):
        incomplete.append("review_language_set_mismatch")
    for language in sorted(set(by_language) | set(case_counts) | set(thresholds)):
        threshold = thresholds.get(language)
        metrics = by_language.get(language)
        case_count = case_counts.get(language)
        if not isinstance(language, str) or not language.strip() or language.casefold() in {
            "*", "auto", "default", "unknown", "unspecified", "none",
        }:
            incomplete.append(f"review_language_invalid:{language}")
        if type(case_count) is not int or case_count <= 0:
            incomplete.append(f"candidate_language_case_count_invalid:{language}")
        if not isinstance(threshold, dict):
            incomplete.append(f"review_thresholds_missing:{language}")
            continue
        min_case_count = threshold.get("min_case_count")
        if type(min_case_count) is not int or min_case_count <= 0:
            incomplete.append(f"review_min_case_count_missing_or_invalid:{language}")
        elif type(case_count) is int and case_count < min_case_count:
            failed.append(f"quality_case_count_below_minimum:{language}")
        minimums = threshold.get("minimums")
        if not isinstance(minimums, dict):
            incomplete.append(f"review_thresholds_missing:{language}")
            continue
        for metric in RETRIEVAL_METRICS if full_relevance else ():
            minimum = minimums.get(metric)
            observed = metrics.get(metric) if isinstance(metrics, dict) else None
            if not _positive_or_zero_unit(minimum):
                incomplete.append(f"review_threshold_missing_or_invalid:{language}:{metric}")
            if not _positive_or_zero_unit(observed):
                incomplete.append(f"candidate_metric_missing_or_invalid:{language}:{metric}")
            elif _positive_or_zero_unit(minimum) and float(observed) < float(minimum):
                failed.append(f"quality_threshold_failed:{language}:{metric}")
        if set(minimums) != set(RETRIEVAL_METRICS):
            incomplete.extend(f"review_thresholds_missing:{language}:{name}"
                              for name in sorted(set(RETRIEVAL_METRICS) - set(minimums)))
            incomplete.extend(f"review_threshold_unknown:{language}:{name}"
                              for name in sorted(set(minimums) - set(RETRIEVAL_METRICS)))

    measurements = report.get("measurements") if isinstance(report.get("measurements"), dict) else {}
    limits = (policy.get("candidate_measurement_limits")
              if isinstance(policy.get("candidate_measurement_limits"), dict) else {})
    p95 = measurements.get("query_embedding_plus_bruteforce_p95_ms")
    samples = measurements.get("query_samples")
    peak = measurements.get("peak_working_set_bytes")
    max_p95 = limits.get("max_query_embedding_plus_bruteforce_p95_ms")
    max_peak = limits.get("max_process_peak_working_set_bytes")
    if registered:
        # Owner timings exclude ranking. Never compare them with a search latency limit.
        if registered_cuda:
            rows = report["requests"]
            peak = measurement["peak_memory_bytes"]
        else:
            terminal = measurement["cpu_terminal_receipt"]
            rows = terminal["requests"] if not incomplete else []
            peak = terminal.get("retained_job_peak_bytes")
        latencies = [row["latency_ms"] for row in rows if row["role"] == "query"]
        samples = len(latencies)
        p95 = _p95(latencies) if latencies else None
        max_p95 = limits.get("max_query_embedding_p95_ms")
        max_peak = limits.get("max_retained_job_peak_bytes")
    if not (_positive_number(p95) or (registered and _finite_number(p95) and p95 == 0)) or type(samples) is not int or samples <= 0:
        incomplete.append("candidate_runtime_measurement_missing_or_invalid")
    elif type(reported_dataset.get("case_count")) is int and samples != reported_dataset["case_count"]:
        incomplete.append("candidate_runtime_sample_count_mismatch")
    if not _positive_number(max_p95):
        incomplete.append("review_candidate_measurement_latency_limit_missing_or_invalid")
    elif _positive_number(p95) and float(p95) > float(max_p95):
        failed.append("review_candidate_measurement_latency_limit_exceeded")
    if type(peak) is not int or peak <= 0:
        incomplete.append("candidate_memory_measurement_missing_or_invalid")
    if type(max_peak) is not int or max_peak <= 0:
        incomplete.append("review_candidate_measurement_memory_limit_missing_or_invalid")
    elif type(peak) is int and peak > max_peak:
        failed.append("review_candidate_measurement_memory_limit_exceeded")

    if policy.get("decision") == "reject_candidate":
        failed.append("reviewer_rejected_candidate")
    elif policy.get("decision") != "approve_candidate":
        incomplete.append("review_decision_missing_or_invalid")
    groups = []
    if registered and "by_role_and_language" in limits and not incomplete:
        try:
            groups = _registered_measurement_groups(report, limits["by_role_and_language"])
        except (KeyError, TypeError, ValueError, OverflowError):
            incomplete.append("candidate_measurement_groups_invalid")
        for group in groups:
            if not group["within_declared_budgets"]:
                failed.append(f"measurement_budget_exceeded:{group['role']}:{group['language']}")
        if failed:
            for group in groups:
                group["host_measurement_draft"] = None
    review["reviewed_at"] = datetime.now(timezone.utc).isoformat()
    review["review_policy_expires_at"] = _review_json_safe(policy.get("expires_at"))
    review["candidate_identity_claims"] = {
        "run_id": report.get("run_id"), "evaluator": evaluator, "source": source,
        "model": model, "host_fingerprint": report.get("host_fingerprint"), "runtime": runtime,
        "runtime_fingerprint": runtime_fingerprint,
    }
    review["candidate_identity_claims"] = _review_json_safe(review["candidate_identity_claims"])
    review["observations"] = _review_json_safe({
        "retrieval_scope": scope,
        "retrieval_judgment_scope": judgment_scope,
        "case_count_by_query_language": case_counts,
        "recomputed_retrieval_metrics": verified_overall,
        "retrieval_metrics_by_query_language": by_language,
        ("query_embedding_p95_ms" if registered else "query_embedding_plus_bruteforce_p95_ms"): p95,
        "query_samples": samples,
        **({"measurement_groups": groups} if groups else {}),
        ("retained_job_peak_bytes" if registered else "peak_working_set_bytes"): peak,
        "reviewer_thresholds": {
            "quality_by_language": _review_json_safe(thresholds),
            "candidate_measurement_limits": _review_json_safe(limits),
        },
    })
    review["checks"] = {"incomplete_reasons": sorted(set(incomplete)),
                        "failed_conditions": sorted(set(failed))}
    review["reasons"] = sorted(set(incomplete + failed))
    review["review_result"] = (
        "candidate_review_incomplete" if incomplete else
        "candidate_review_failed" if failed else
        "candidate_review_passed"
    )
    return review


def _positive_or_zero_unit(value: Any) -> bool:
    return _finite_number(value) and 0.0 <= float(value) <= 1.0


def _review_json_safe(value: Any) -> Any:
    if type(value) is float and not math.isfinite(value):
        return "NaN" if math.isnan(value) else "+Infinity" if value > 0 else "-Infinity"
    if isinstance(value, dict):
        return {key: _review_json_safe(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_review_json_safe(item) for item in value]
    return value


def _reported_metrics_match(reported: Any, expected: dict[str, float]) -> bool:
    if not isinstance(reported, dict) or set(reported) != set(expected):
        return False
    return all(
        _positive_or_zero_unit(reported.get(name))
        and float(reported[name]) == value
        for name, value in expected.items()
    )


def _reported_language_metrics_match(reported: Any, expected: dict[str, dict[str, float]]) -> bool:
    if not isinstance(reported, dict) or set(reported) != set(expected):
        return False
    return all(_reported_metrics_match(reported.get(language), metrics)
               for language, metrics in expected.items())


def run_candidate_benchmark(dataset_path: Path, *, snapshot: Path,
                             latency_budget_ms: float, memory_budget_bytes: int,
                             expected_snapshot_sha256: str | None = None) -> dict[str, Any]:
    dataset, dataset_sha256 = _read_dataset(dataset_path)
    scope = dataset.get("label_scope", "document")
    if any(os.environ.get(key) != "1" for key in ("HF_HUB_OFFLINE", "TRANSFORMERS_OFFLINE")):
        raise ValueError("run through the CLI so model loading is forced offline")
    if scope == "file" or expected_snapshot_sha256 is not None:
        if not _sha256(expected_snapshot_sha256):
            raise ValueError("provide the expected model tree SHA-256 with --snapshot-sha256")
    if not _positive_number(latency_budget_ms):
        raise ValueError("latency budget must be positive and finite")
    if type(memory_budget_bytes) is not int or memory_budget_bytes <= 0:
        raise ValueError("memory budget must be a positive byte count")
    snapshot_digest = _snapshot_digest(snapshot)
    if expected_snapshot_sha256 is not None and snapshot_digest != expected_snapshot_sha256:
        raise ValueError("model snapshot tree does not match the expected SHA-256")
    docs, cases = dataset["documents"], dataset["cases"]
    source_digest = hashlib.sha256(SOURCE_FILE.read_bytes()).hexdigest()
    evaluator_digest = _evaluator_digest()
    run_id = str(uuid.uuid4())
    benchmark_started = time.perf_counter()
    deadline = benchmark_started + MAX_BENCHMARK_SECONDS
    languages = sorted({row["language"] for row in docs + cases})
    # CPU-only avoids taking a shared GPU reservation or bypassing the Hub's GPU fence.
    config = {
        "models": {"embedding": str(snapshot.resolve()), "embedding_backend": "sentence-transformers",
                   "embedding_device": "cpu"},
        "features": {"rag": True}, "cpu_retrieval": {"embedding_trust_remote_code": False},
        "cache": {"embeddings": False},
    }
    model = None
    try:
        from local_ai_hub.embeddings import EmbeddingModel, embedding_runtime_identity

        runtime = embedding_runtime_identity("sentence-transformers", "cpu")
        if not runtime:
            raise ValueError("required embedding runtime metadata is unavailable")

        with tempfile.TemporaryDirectory(prefix="lah-embedding-candidate-") as state_dir:
            config["server"] = {"state_dir": state_dir}
            model = EmbeddingModel(config)
            started = time.perf_counter()
            doc_vectors = []
            space_id = None
            for offset in range(0, len(docs), DOCUMENT_BATCH_SIZE):
                remaining = deadline - time.perf_counter()
                if remaining <= 0:
                    raise ValueError("benchmark exceeded its 10 minute limit")
                batch = docs[offset:offset + DOCUMENT_BATCH_SIZE]
                documents = model.encode_qualified(
                    [row["text"] for row in batch], expected_model_digest=snapshot_digest, query=False,
                    wait_timeout_seconds=min(30.0, remaining),
                )
                if isinstance(documents, dict) and documents.get("timed_out") is True:
                    raise ValueError(f"qualified document embedding timed out at document offset {offset}")
                if (not isinstance(documents, dict) or documents.get("success") is not True
                        or documents.get("model_digest") != snapshot_digest
                        or documents.get("backend") != "sentence-transformers" or documents.get("device") != "cpu"
                        or documents.get("degraded") is True):
                    raise ValueError("document embedding lacks exact runtime snapshot digest or CPU route")
                batch_space_id = documents.get("embedding_space_id")
                if not isinstance(batch_space_id, str) or not batch_space_id:
                    raise ValueError("document embedding space identity is unavailable")
                if space_id is not None and batch_space_id != space_id:
                    raise ValueError("document embedding space identity changed between batches")
                space_id = batch_space_id
                vectors = documents.get("embeddings")
                if not isinstance(vectors, list) or len(vectors) != len(batch):
                    raise ValueError("document embedding result is incomplete")
                doc_vectors.extend(vectors)
            document_latency_ms = (time.perf_counter() - started) * 1000
            ranked: dict[str, list[str]] = {}
            query_vectors: dict[str, list[float]] = {}
            no_match: dict[str, dict[str, Any]] = {}
            file_paths = {row["document_id"]: row["path"] for row in docs} if scope == "file" else {}
            query_latencies: list[float] = []
            for case in cases:
                if time.perf_counter() >= deadline:
                    raise ValueError("benchmark exceeded its 10 minute limit")
                started = time.perf_counter()
                result = model.encode_qualified(
                    [case["text"]], expected_model_digest=snapshot_digest, query=True,
                    wait_timeout_seconds=min(30.0, deadline - time.perf_counter()),
                )
                if (not isinstance(result, dict) or result.get("success") is not True
                        or result.get("model_digest") != snapshot_digest
                        or result.get("backend") != "sentence-transformers" or result.get("device") != "cpu"
                        or result.get("degraded") is True or result.get("embedding_space_id") != space_id):
                    raise ValueError(f"query embedding lacks exact runtime snapshot digest or CPU route for {case['case_id']}")
                scored = rank_embedding_vectors(result.get("embeddings", [None])[0], docs, doc_vectors)
                query_vectors[case["case_id"]] = result["embeddings"][0]
                ranked[case["case_id"]] = [doc_id for _, doc_id in scored]
                query_latencies.append((time.perf_counter() - started) * 1000)
                if scope == "file" and case["negative"]:
                    cosine, chunk_id = scored[0]
                    no_match[case["case_id"]] = {
                        "top1_chunk_id": chunk_id, "top1_file_path": file_paths[chunk_id],
                        "top1_cosine": max(-1.0, min(1.0, cosine)),
                    }
            if time.perf_counter() >= deadline:
                raise ValueError("benchmark exceeded its 10 minute limit")
            measured_peak = _peak_working_set_bytes()
            if measured_peak is None:
                raise ValueError("operating system peak working-set measurement is unavailable")
            if _snapshot_digest(snapshot) != snapshot_digest:
                raise ValueError("model snapshot changed during the benchmark")
            if hashlib.sha256(SOURCE_FILE.read_bytes()).hexdigest() != source_digest:
                raise ValueError("embeddings.py changed during the benchmark")
            if _evaluator_digest() != evaluator_digest:
                raise ValueError("qualification evaluator changed during the benchmark")
            dataset_metadata = {
                "sha256": dataset_sha256, "operator_id": dataset["operator_id"],
                "dataset_role": dataset.get("dataset_role", "holdout"),
                "held_out_claimed_by_operator": dataset.get("held_out") is True,
                "case_count": len(cases),
                "case_count_by_query_language": _case_counts(cases),
                "document_count": len(docs), "languages": languages,
            }
            if scope == "file":
                dataset_metadata.update(
                    provenance=dataset["provenance"], file_count=len(set(file_paths.values())),
                    positive_case_count_by_query_language=_case_counts([row for row in cases if not row["negative"]]),
                    no_match_case_count=len(no_match),
                )
            if scope == "file":
                metrics, language_metrics = _dataset_metrics(dataset, ranked)
            else:
                evaluated = evaluate_retrieval_vectors(
                    docs, doc_vectors, cases, query_vectors,
                    full_relevance=_full_relevance_judgments(dataset))
                if evaluated["ranked_document_ids"] != ranked:
                    raise ValueError("shared vector evaluator disagrees with measured rankings")
                metrics = evaluated["retrieval_metrics"]
                language_metrics = evaluated["retrieval_metrics_by_query_language"]
            dataset_role = dataset.get("dataset_role", "holdout")
            return {
                "schema": "embedding_retrieval_candidate_report.v1",
                "candidate_status": "calibration_only" if dataset_role == "calibration" else "candidate_only",
                "dataset_role": dataset_role,
                "qualification_receipt_issued": False, "activation_allowed": False,
                "run_id": run_id,
                "evaluator": {"id": "qualify_embedding_retrieval.v1", "sha256": evaluator_digest},
                "dataset": dataset_metadata,
                "source": {"path": "src/local_ai_hub/embeddings.py", "sha256": source_digest},
                "model": {"identity_basis": "snapshot_tree_sha256", "tree_sha256": snapshot_digest,
                          "embedding_runtime_digest": documents["model_digest"],
                          "embedding_space_id": space_id, "digest_matched_by_embedding_runtime": True},
                "host_fingerprint": _host_fingerprint(), "runtime": runtime,
                "runtime_fingerprint": stable_hash(runtime),
                "purpose": ["embedding_retrieval.query.v1", "embedding_retrieval.document.v1"],
                "ranked_document_ids": ranked,
                "retrieval_scope": scope,
                "retrieval_judgment_scope": "full_relevance" if _full_relevance_judgments(dataset) else "known_positive_only",
                "retrieval_metrics": metrics,
                "retrieval_metrics_by_query_language": language_metrics,
                **({"negative_no_match": no_match} if scope == "file" else {}),
                "measurements": {"source": "measured_in_this_process",
                                 "document_embedding_load_and_encode_ms": document_latency_ms,
                                 "document_embedding_max_batch_size": DOCUMENT_BATCH_SIZE,
                                 "total_runtime_ms": (time.perf_counter() - benchmark_started) * 1000,
                                 "query_embedding_plus_bruteforce_p95_ms": _p95(query_latencies),
                                 "query_samples": len(query_latencies), "peak_working_set_bytes": measured_peak,
                                 "latency_budget_ms": latency_budget_ms, "memory_budget_bytes": memory_budget_bytes,
                                 "over_latency_budget": _p95(query_latencies) > latency_budget_ms,
                                 "over_memory_budget": measured_peak > memory_budget_bytes,
                                 "p95_method": "nearest_rank",
                                 "p95_interpretation": "descriptive only; small sample counts are not stable",
                                 "deadline_limit_seconds": MAX_BENCHMARK_SECONDS,
                                 "deadline_mode": "cooperative; checked between and after synchronous calls; a blocked call cannot be interrupted"},
                "qualification_limit": "Candidate evidence only; held-out status and labels are operator attestations, not independently established.",
            }
    finally:
        if model is not None and model.release() is not True:
            raise RuntimeError("candidate embedder cleanup was not confirmed")


def _write_report(path: Path, report: dict[str, Any]) -> None:
    data = json.dumps(report, indent=2, sort_keys=True, allow_nan=False) + "\n"
    temp_path = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                         prefix=f".{path.name}.", suffix=".tmp", delete=False) as stream:
            temp_path = Path(stream.name)
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.link(temp_path, path)
    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    dataset_input = parser.add_mutually_exclusive_group(required=True)
    dataset_input.add_argument("--dataset", type=Path, help="Operator-supplied held-out labelled corpus JSON")
    dataset_input.add_argument("--prepare-holdout-from", type=Path, metavar="REPO_ROOT",
                               help="Export the relevance fixture and source texts from a committed Git tree")
    dataset_input.add_argument("--prepare-calibration-from", type=Path, metavar="REPO_ROOT",
                               help="Export source-verified calibration labels without marking them held out")
    parser.add_argument("--source-revision", help="Full Git commit SHA for a source-tree export")
    parser.add_argument("--operator-id", help="Dataset author attestation for a source-tree export")
    parser.add_argument("--label-fixture", type=Path,
                        help="Source-anchored relevance_corpus.v1 labels for a source-tree export")
    parser.add_argument("--snapshot", type=Path, help="Existing local model snapshot directory; downloads are disabled")
    parser.add_argument("--snapshot-sha256", help="Expected model tree SHA-256, required for the file holdout")
    parser.add_argument("--latency-budget-ms", type=float)
    parser.add_argument("--memory-budget-bytes", type=int)
    parser.add_argument("--lexical-reference", action="store_true",
                        help="Write raw production lexical rankings over the pinned dataset file pool")
    parser.add_argument("--source-root", type=Path,
                        help="Git repository containing the dataset's pinned source revision")
    parser.add_argument("--candidate-report", type=Path,
                        help="Review this exact candidate report against --review-policy; does not run inference")
    parser.add_argument("--review-policy", type=Path,
                        help="Explicit reviewer policy bound to report and dataset SHA-256 values")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        if args.lexical_reference:
            if (args.dataset is None or args.source_root is None or any(value is not None for value in (
                args.prepare_holdout_from, args.prepare_calibration_from, args.snapshot,
                args.snapshot_sha256, args.latency_budget_ms, args.memory_budget_bytes,
                args.candidate_report, args.review_policy, args.source_revision, args.operator_id,
                args.label_fixture,
            ))):
                parser.error("--lexical-reference requires --dataset and --source-root only; it performs no model inference")
            report = run_lexical_reference(args.dataset, source_root=args.source_root)
            _write_report(args.output, report)
            print(json.dumps({"lexical_reference": str(args.output),
                              "case_count": report["retrieval"]["query_count"],
                              "candidate_status": report["candidate_status"]}))
            return
        prepare_root = args.prepare_holdout_from or args.prepare_calibration_from
        if prepare_root is not None:
            if not args.source_revision or not args.operator_id or any(value is not None for value in (
                args.snapshot, args.snapshot_sha256, args.latency_budget_ms, args.memory_budget_bytes,
                args.candidate_report, args.review_policy,
            )):
                parser.error("source-tree export requires --source-revision and --operator-id and takes no model or review options")
            role = "calibration" if args.prepare_calibration_from is not None else "holdout"
            dataset = _prepare_holdout(prepare_root, args.source_revision, args.operator_id,
                                       label_fixture=args.label_fixture, dataset_role=role)
            _write_report(args.output, dataset)
            print(json.dumps({f"{role}_dataset": str(args.output), "case_count": len(dataset["cases"]),
                              "held_out": dataset["held_out"]}))
            return
        if args.source_revision is not None or args.operator_id is not None or args.label_fixture is not None:
            parser.error("--source-revision, --operator-id and --label-fixture require a source-tree export")
        if args.source_root is not None:
            parser.error("--source-root requires --lexical-reference")
        if args.candidate_report is not None or args.review_policy is not None:
            if args.candidate_report is None or args.review_policy is None or any(value is not None for value in (
                args.snapshot, args.snapshot_sha256, args.latency_budget_ms, args.memory_budget_bytes,
            )):
                parser.error("review requires --candidate-report and --review-policy and takes no model options")
            report = review_candidate_report(args.candidate_report, args.dataset, args.review_policy)
        else:
            if args.snapshot is None or args.latency_budget_ms is None or args.memory_budget_bytes is None:
                parser.error("candidate run requires --snapshot, --latency-budget-ms, and --memory-budget-bytes")
            old_offline = {key: os.environ.get(key) for key in ("HF_HUB_OFFLINE", "TRANSFORMERS_OFFLINE")}
            try:
                os.environ["HF_HUB_OFFLINE"] = os.environ["TRANSFORMERS_OFFLINE"] = "1"
                report = run_candidate_benchmark(args.dataset, snapshot=args.snapshot,
                                                 latency_budget_ms=args.latency_budget_ms,
                                                  memory_budget_bytes=args.memory_budget_bytes,
                                                  expected_snapshot_sha256=args.snapshot_sha256)
            finally:
                for key, value in old_offline.items():
                    if value is None:
                        os.environ.pop(key, None)
                    else:
                        os.environ[key] = value
        _write_report(args.output, report)
    except (OSError, ValueError, TypeError, RuntimeError, subprocess.TimeoutExpired) as exc:
        parser.exit(1, f"Output not created: {exc}\n")
    if report.get("schema") == "embedding_retrieval_candidate_review.v1":
        print(json.dumps({"candidate_review_report": str(args.output),
                          "review_result": report["review_result"],
                          "qualification_receipt_issued": False, "activation_allowed": False}))
        if report["review_result"] != "candidate_review_passed":
            raise SystemExit(2)
    else:
        print(json.dumps({"candidate_report": str(args.output), "qualification_receipt_issued": False}))


if __name__ == "__main__":
    main()
