"""Run a candidate-only embedding retrieval benchmark on a local snapshot.

Model and per-call limits are cooperative; synchronous inference cannot be forcibly interrupted.
No model is downloaded and no qualification receipt or active route is created.
The operator supplies the labelled corpus and attests that it is held out.

Dataset JSON shape: {"schema":"embedding_retrieval_dataset.v1",
"held_out":true,"operator_id":"...","documents":[{"document_id":"...",
"text":"...","language":"en"}],"cases":[{"case_id":"...","text":"...",
"language":"en","relevant_document_ids":["..."]}]}.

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
import importlib.metadata
import json
import math
import os
import platform
import tempfile
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

MAX_DATASET_BYTES = 50_000_000
MAX_CASES = 100
MAX_DOCUMENTS = 500
MAX_TEXT_BYTES = 16_384
MAX_SNAPSHOT_FILES = 20_000
MAX_SNAPSHOT_DIRECTORIES = 4_096
MAX_SNAPSHOT_BYTES = 2 * 1024 * 1024 * 1024
MAX_BENCHMARK_SECONDS = 600.0
MAX_CANDIDATE_REPORT_BYTES = 50_000_000
MAX_REVIEW_POLICY_BYTES = 1_000_000
RETRIEVAL_METRICS = ("recall_at_5", "recall_at_10", "mrr", "ndcg_at_10")
SOURCE_FILE = Path(__file__).resolve().parents[1] / "src" / "local_ai_hub" / "embeddings.py"
EVALUATOR_FILE = Path(__file__).resolve()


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
    if dataset.get("held_out") is not True or not isinstance(dataset.get("operator_id"), str) or not dataset["operator_id"].strip():
        raise ValueError("dataset requires operator attestation and a non-empty operator_id")
    documents, cases = dataset.get("documents"), dataset.get("cases")
    if not isinstance(documents, list) or not 1 <= len(documents) <= MAX_DOCUMENTS:
        raise ValueError(f"dataset must contain 1..{MAX_DOCUMENTS} documents")
    if not isinstance(cases, list) or not 1 <= len(cases) <= MAX_CASES:
        raise ValueError(f"dataset must contain 1..{MAX_CASES} cases")
    document_ids: set[str] = set()
    for row in documents:
        if (not isinstance(row, dict) or not isinstance(row.get("document_id"), str)
                or not row["document_id"].strip() or row["document_id"] in document_ids
                or not isinstance(row.get("text"), str) or not row["text"].strip()
                or len(row["text"].encode("utf-8")) > MAX_TEXT_BYTES
                or not isinstance(row.get("language"), str) or not row["language"].strip()):
            raise ValueError("each document needs a unique id, bounded text, and language")
        document_ids.add(row["document_id"])
    case_ids: set[str] = set()
    for row in cases:
        relevant = row.get("relevant_document_ids") if isinstance(row, dict) else None
        if (not isinstance(row, dict) or not isinstance(row.get("case_id"), str)
                or not row["case_id"].strip() or row["case_id"] in case_ids
                or not isinstance(row.get("text"), str) or not row["text"].strip()
                or len(row["text"].encode("utf-8")) > MAX_TEXT_BYTES
                or not isinstance(row.get("language"), str) or not row["language"].strip()
                or not isinstance(relevant, list) or not relevant
                or any(not isinstance(item, str) or not item.strip() or item not in document_ids for item in relevant)
                or len(set(relevant)) != len(relevant)):
            raise ValueError("each case needs a unique id, bounded text, language, and labelled documents")
        case_ids.add(row["case_id"])


def _local_snapshot(root: Path) -> Path:
    if not root.is_absolute() or str(root).startswith(("\\\\", "//")):
        raise ValueError("snapshot must be an absolute local path, not UNC or network")
    if os.name != "nt":
        raise ValueError("candidate snapshots require a local Windows fixed drive")
    if not root.drive:
        raise ValueError("snapshot must be on a local fixed drive")
    import ctypes
    from ctypes import wintypes

    if ".." in root.parts:
        raise ValueError("snapshot path cannot contain parent traversal")
    root = Path(os.path.normpath(str(root)))
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.GetDriveTypeW.argtypes = [wintypes.LPCWSTR]
    kernel32.GetDriveTypeW.restype = wintypes.UINT
    if kernel32.GetDriveTypeW(root.drive + "\\") != 3:
        raise ValueError("snapshot must be on a local fixed drive")
    kernel32.GetFileAttributesW.argtypes = [wintypes.LPCWSTR]
    kernel32.GetFileAttributesW.restype = wintypes.DWORD
    current = Path(root.anchor)
    for part in root.parts[1:]:
        current /= part
        attributes = kernel32.GetFileAttributesW(str(current))
        if attributes == 0xFFFFFFFF:
            raise OSError(ctypes.get_last_error(), "cannot inspect snapshot path", str(current))
        if attributes & 0x400:
            raise ValueError("snapshot path contains a symlink or reparse point")
    resolved = root.resolve(strict=True)
    if (not resolved.is_absolute() or not resolved.drive
            or str(resolved).startswith(("\\\\", "//"))
            or kernel32.GetDriveTypeW(resolved.drive + "\\") != 3):
        raise ValueError("resolved snapshot must remain on a local fixed drive")
    return resolved


def _snapshot_digest(root: Path) -> str:
    """Hash relative paths, file sizes, and contents for a local model tree."""
    root = _local_snapshot(root)
    if not root.is_dir():
        raise ValueError("model snapshot must be a local directory")
    files: list[Path] = []
    directories, total_bytes = 1, 0
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.GetFileAttributesW.argtypes = [wintypes.LPCWSTR]
    kernel32.GetFileAttributesW.restype = wintypes.DWORD
    for current, dirs, names in os.walk(root, followlinks=False):
        current_path = Path(current)
        dirs.sort()
        names.sort()
        for name in dirs:
            path = current_path / name
            attributes = kernel32.GetFileAttributesW(str(path))
            if attributes == 0xFFFFFFFF:
                raise OSError(ctypes.get_last_error(), "cannot inspect snapshot path", str(path))
            directories += 1
            if attributes & 0x400 or directories > MAX_SNAPSHOT_DIRECTORIES:
                raise ValueError("snapshot contains a symlink or exceeds its directory limit")
        for name in names:
            path = current_path / name
            attributes = kernel32.GetFileAttributesW(str(path))
            if attributes == 0xFFFFFFFF:
                raise OSError(ctypes.get_last_error(), "cannot inspect snapshot path", str(path))
            if attributes & 0x400:
                raise ValueError("snapshot contains a symlink")
            files.append(path)
            total_bytes += path.stat().st_size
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
        digest.update(path.stat().st_size.to_bytes(8, "big"))
        with path.open("rb") as stream:
            while chunk := stream.read(1024 * 1024):
                if time.monotonic() >= deadline:
                    raise ValueError("snapshot hashing exceeded its 30 second limit")
                digest.update(chunk)
    return digest.hexdigest()


def _host_fingerprint() -> str:
    from local_ai_hub.model_capability_matrix import current_host_identity

    value = current_host_identity()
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


def _retrieval_metrics(cases: list[dict[str, Any]], ranked: dict[str, list[str]]) -> dict[str, float]:
    sums = {name: 0.0 for name in ("recall_at_5", "recall_at_10", "mrr", "ndcg_at_10")}
    for case in cases:
        relevant = set(case["relevant_document_ids"])
        ranks = {item: index for index, item in enumerate(ranked[case["case_id"]], 1)}
        hits = sorted(ranks[item] for item in relevant if item in ranks)
        dcg = sum(1 / math.log2(rank + 1) for rank in hits if rank <= 10)
        ideal = sum(1 / math.log2(rank + 1) for rank in range(1, min(len(relevant), 10) + 1))
        sums["recall_at_5"] += sum(rank <= 5 for rank in hits) / len(relevant)
        sums["recall_at_10"] += sum(rank <= 10 for rank in hits) / len(relevant)
        sums["mrr"] += 1 / hits[0] if hits else 0.0
        sums["ndcg_at_10"] += dcg / ideal if ideal else 0.0
    return {name: value / len(cases) for name, value in sums.items()}


def _metrics_by_language(cases: list[dict[str, Any]], ranked: dict[str, list[str]]) -> dict[str, dict[str, float]]:
    languages = sorted({case["language"] for case in cases})
    return {language: _retrieval_metrics([case for case in cases if case["language"] == language], ranked)
            for language in languages}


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
    if not isinstance(report, dict) or report.get("schema") != "embedding_retrieval_candidate_report.v1":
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
    actual_case_counts = ({language: sum(case.get("language") == language for case in dataset["cases"])
                           for language in sorted({case.get("language") for case in dataset.get("cases", [])})}
                          if dataset_valid else {})
    if reported_dataset.get("case_count") != len(dataset.get("cases", [])):
        incomplete.append("candidate_dataset_case_count_mismatch")
    if reported_dataset.get("document_count") != len(dataset.get("documents", [])):
        incomplete.append("candidate_dataset_document_count_mismatch")
    if reported_dataset.get("case_count_by_query_language") != actual_case_counts:
        incomplete.append("candidate_dataset_language_counts_mismatch")

    evaluator = report.get("evaluator") if isinstance(report.get("evaluator"), dict) else {}
    source = report.get("source") if isinstance(report.get("source"), dict) else {}
    model = report.get("model") if isinstance(report.get("model"), dict) else {}
    runtime = report.get("runtime") if isinstance(report.get("runtime"), dict) else {}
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
    if evaluator.get("id") != "qualify_embedding_retrieval.v1":
        incomplete.append("candidate_evaluator_id_invalid")
    if source.get("path") != "src/local_ai_hub/embeddings.py":
        incomplete.append("candidate_source_identity_invalid")
    if model.get("identity_basis") != "snapshot_tree_sha256":
        incomplete.append("candidate_model_identity_basis_invalid")
    if not isinstance(model.get("embedding_space_id"), str) or not model["embedding_space_id"].strip():
        incomplete.append("candidate_embedding_space_id_missing")
    runtime_digest = model.get("embedding_runtime_digest")
    if not _sha256(runtime_digest):
        incomplete.append("candidate_model_runtime_digest_missing_or_invalid")
    elif runtime_digest != model.get("tree_sha256"):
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
    if runtime.get("backend") != "sentence-transformers" or runtime.get("device") != "cpu":
        incomplete.append("candidate_runtime_route_invalid")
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

    case_counts = reported_dataset.get("case_count_by_query_language")
    thresholds = policy.get("quality_thresholds_by_language")
    if not isinstance(case_counts, dict) or not case_counts:
        incomplete.append("candidate_language_case_counts_missing")
        case_counts = {}
    if not isinstance(thresholds, dict) or not thresholds:
        incomplete.append("review_language_thresholds_missing")
        thresholds = {}

    cases = dataset.get("cases", []) if dataset_valid else []
    documents = dataset.get("documents", []) if dataset_valid else []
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
    if rankings_valid and set(rankings) == expected_case_ids:
        verified_overall = _retrieval_metrics(cases, rankings)
        by_language = _metrics_by_language(cases, rankings)
        if not _reported_metrics_match(report.get("retrieval_metrics"), verified_overall):
            incomplete.append("candidate_retrieval_metrics_mismatch")
        if not _reported_language_metrics_match(report.get("retrieval_metrics_by_query_language"), by_language):
            incomplete.append("candidate_language_metrics_mismatch")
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
        for metric in RETRIEVAL_METRICS:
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
    if not _positive_number(p95) or type(samples) is not int or samples <= 0:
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
    review["reviewed_at"] = datetime.now(timezone.utc).isoformat()
    review["review_policy_expires_at"] = _review_json_safe(policy.get("expires_at"))
    review["candidate_identity_claims"] = {
        "run_id": report.get("run_id"), "evaluator": evaluator, "source": source,
        "model": model, "host_fingerprint": report.get("host_fingerprint"), "runtime": runtime,
    }
    review["candidate_identity_claims"] = _review_json_safe(review["candidate_identity_claims"])
    review["observations"] = _review_json_safe({
        "case_count_by_query_language": case_counts,
        "recomputed_retrieval_metrics": verified_overall,
        "retrieval_metrics_by_query_language": by_language,
        "query_embedding_plus_bruteforce_p95_ms": p95,
        "query_samples": samples,
        "peak_working_set_bytes": peak,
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


def _runtime_versions(backend: str) -> dict[str, str]:
    packages = ("sentence-transformers", "torch") if backend == "sentence-transformers" else ("openvino",)
    try:
        return {package: importlib.metadata.version(package) for package in packages}
    except importlib.metadata.PackageNotFoundError as exc:
        raise ValueError(f"required local runtime package is not installed: {exc.name}") from exc


def run_candidate_benchmark(dataset_path: Path, *, snapshot: Path,
                            latency_budget_ms: float, memory_budget_bytes: int) -> dict[str, Any]:
    dataset, dataset_sha256 = _read_dataset(dataset_path)
    if any(os.environ.get(key) != "1" for key in ("HF_HUB_OFFLINE", "TRANSFORMERS_OFFLINE")):
        raise ValueError("run through the CLI so model loading is forced offline")
    snapshot_digest = _snapshot_digest(snapshot)
    if not _positive_number(latency_budget_ms):
        raise ValueError("latency budget must be positive and finite")
    if type(memory_budget_bytes) is not int or memory_budget_bytes <= 0:
        raise ValueError("memory budget must be a positive byte count")
    docs, cases = dataset["documents"], dataset["cases"]
    source_digest = hashlib.sha256(SOURCE_FILE.read_bytes()).hexdigest()
    evaluator_digest = hashlib.sha256(EVALUATOR_FILE.read_bytes()).hexdigest()
    run_id = str(uuid.uuid4())
    benchmark_started = time.perf_counter()
    deadline = benchmark_started + MAX_BENCHMARK_SECONDS
    languages = sorted({row["language"] for row in docs + cases})
    # CPU-only avoids taking a shared GPU reservation or bypassing the Hub's GPU fence.
    config = {
        "models": {"embedding": str(snapshot.resolve()), "embedding_backend": "sentence-transformers",
                   "embedding_device": "cpu", "embedding_sha256": snapshot_digest,
                   "embedding_digest": snapshot_digest},
        "features": {"rag": True}, "cpu_retrieval": {"embedding_trust_remote_code": False},
        "cache": {"embeddings": False},
    }
    model = None
    try:
        from local_ai_hub.embeddings import EmbeddingModel

        with tempfile.TemporaryDirectory(prefix="lah-embedding-candidate-") as state_dir:
            config["server"] = {"state_dir": state_dir}
            model = EmbeddingModel(config)
            started = time.perf_counter()
            if time.monotonic() >= deadline:
                raise ValueError("benchmark exceeded its 10 minute limit")
            documents = model.encode(
                [row["text"] for row in docs], query=False,
                wait_timeout_seconds=min(30.0, deadline - time.monotonic()),
            )
            document_latency_ms = (time.perf_counter() - started) * 1000
            if (not isinstance(documents, dict) or documents.get("success") is not True
                    or documents.get("model_digest") != snapshot_digest
                    or documents.get("backend") != "sentence-transformers" or documents.get("device") != "cpu"
                    or documents.get("degraded") is True):
                raise ValueError("document embedding lacks exact runtime snapshot digest or CPU route")
            space_id = documents.get("embedding_space_id")
            if not isinstance(space_id, str) or not space_id:
                raise ValueError("document embedding space identity is unavailable")
            doc_vectors = documents.get("embeddings")
            if not isinstance(doc_vectors, list) or len(doc_vectors) != len(docs):
                raise ValueError("document embedding result is incomplete")
            ranked: dict[str, list[str]] = {}
            query_latencies: list[float] = []
            for case in cases:
                if time.monotonic() >= deadline:
                    raise ValueError("benchmark exceeded its 10 minute limit")
                started = time.perf_counter()
                result = model.encode(
                    [case["text"]], query=True,
                    wait_timeout_seconds=min(30.0, deadline - time.monotonic()),
                )
                if (not isinstance(result, dict) or result.get("success") is not True
                        or result.get("model_digest") != snapshot_digest
                        or result.get("backend") != "sentence-transformers" or result.get("device") != "cpu"
                        or result.get("degraded") is True or result.get("embedding_space_id") != space_id):
                    raise ValueError(f"query embedding lacks exact runtime snapshot digest or CPU route for {case['case_id']}")
                vector = result.get("embeddings", [None])[0]
                if not isinstance(vector, list) or not vector:
                    raise ValueError("query embedding result is empty")
                scored = []
                for doc, candidate in zip(docs, doc_vectors, strict=True):
                    if not isinstance(candidate, list) or len(candidate) != len(vector):
                        raise ValueError("query and document embedding dimensions differ")
                    dot = sum(float(a) * float(b) for a, b in zip(vector, candidate, strict=True))
                    norm_q = math.sqrt(sum(float(value) ** 2 for value in vector))
                    norm_d = math.sqrt(sum(float(value) ** 2 for value in candidate))
                    score = dot / (norm_q * norm_d) if norm_q and norm_d else float("-inf")
                    if not math.isfinite(score):
                        raise ValueError("embedding output contains invalid values")
                    scored.append((score, doc["document_id"]))
                ranked[case["case_id"]] = [doc_id for _, doc_id in sorted(scored, key=lambda item: (-item[0], item[1]))]
                query_latencies.append((time.perf_counter() - started) * 1000)
            measured_peak = _peak_working_set_bytes()
            if measured_peak is None:
                raise ValueError("operating system peak working-set measurement is unavailable")
            if _snapshot_digest(snapshot) != snapshot_digest:
                raise ValueError("model snapshot changed during the benchmark")
            runtime = {"backend": "sentence-transformers", "device": "cpu",
                       "python": platform.python_version(),
                       "packages": _runtime_versions("sentence-transformers")}
            if hashlib.sha256(SOURCE_FILE.read_bytes()).hexdigest() != source_digest:
                raise ValueError("embeddings.py changed during the benchmark")
            if hashlib.sha256(EVALUATOR_FILE.read_bytes()).hexdigest() != evaluator_digest:
                raise ValueError("qualification evaluator changed during the benchmark")
            case_counts_by_language = {
                language: sum(case["language"] == language for case in cases)
                for language in sorted({case["language"] for case in cases})
            }
            return {
                "schema": "embedding_retrieval_candidate_report.v1", "candidate_status": "candidate_only",
                "qualification_receipt_issued": False, "activation_allowed": False,
                "run_id": run_id,
                "evaluator": {"id": "qualify_embedding_retrieval.v1", "sha256": evaluator_digest},
                "dataset": {"sha256": dataset_sha256,
                            "operator_id": dataset["operator_id"], "held_out_claimed_by_operator": True,
                            "case_count": len(cases), "case_count_by_query_language": case_counts_by_language,
                            "document_count": len(docs), "languages": languages},
                "source": {"path": "src/local_ai_hub/embeddings.py", "sha256": source_digest},
                "model": {"identity_basis": "snapshot_tree_sha256", "tree_sha256": snapshot_digest,
                          "embedding_runtime_digest": documents["model_digest"],
                          "embedding_space_id": space_id, "digest_matched_by_embedding_runtime": True},
                "host_fingerprint": _host_fingerprint(), "runtime": runtime,
                "purpose": ["embedding_retrieval.query.v1", "embedding_retrieval.document.v1"],
                "ranked_document_ids": ranked,
                "retrieval_metrics": _retrieval_metrics(cases, ranked),
                "retrieval_metrics_by_query_language": _metrics_by_language(cases, ranked),
                "measurements": {"source": "measured_in_this_process",
                                 "document_embedding_load_and_encode_ms": document_latency_ms,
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
    parser.add_argument("--dataset", type=Path, required=True, help="Operator-supplied held-out labelled corpus JSON")
    parser.add_argument("--snapshot", type=Path, help="Existing local model snapshot directory; downloads are disabled")
    parser.add_argument("--latency-budget-ms", type=float)
    parser.add_argument("--memory-budget-bytes", type=int)
    parser.add_argument("--candidate-report", type=Path,
                        help="Review this exact candidate report against --review-policy; does not run inference")
    parser.add_argument("--review-policy", type=Path,
                        help="Explicit reviewer policy bound to report and dataset SHA-256 values")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        if args.candidate_report is not None or args.review_policy is not None:
            if args.candidate_report is None or args.review_policy is None or args.snapshot is not None:
                parser.error("review requires --candidate-report and --review-policy, and forbids --snapshot")
            report = review_candidate_report(args.candidate_report, args.dataset, args.review_policy)
        else:
            if args.snapshot is None or args.latency_budget_ms is None or args.memory_budget_bytes is None:
                parser.error("candidate run requires --snapshot, --latency-budget-ms, and --memory-budget-bytes")
            old_offline = {key: os.environ.get(key) for key in ("HF_HUB_OFFLINE", "TRANSFORMERS_OFFLINE")}
            try:
                os.environ["HF_HUB_OFFLINE"] = os.environ["TRANSFORMERS_OFFLINE"] = "1"
                report = run_candidate_benchmark(args.dataset, snapshot=args.snapshot,
                                                 latency_budget_ms=args.latency_budget_ms,
                                                 memory_budget_bytes=args.memory_budget_bytes)
            finally:
                for key, value in old_offline.items():
                    if value is None:
                        os.environ.pop(key, None)
                    else:
                        os.environ[key] = value
        _write_report(args.output, report)
    except (OSError, ValueError, TypeError, RuntimeError, json.JSONDecodeError) as exc:
        parser.exit(1, f"Candidate report not created: {exc}\n")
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
