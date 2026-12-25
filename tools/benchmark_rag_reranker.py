"""Compare active Hub reranking, baseline retrieval, and offline CPU/CUDA reranking.

The live endpoint is measured with reranking off and on. CPU cross-encoder runs
use isolated state; CUDA runs use the configured shared Hub state so admission
retains its cross-process fence. Downloads are disabled. Labels name one verified
relevant path per query; they are not exhaustive judgments.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import math
import os
import platform
import re
import statistics
import tempfile
import time
import uuid
import tomllib
from pathlib import Path
from typing import Any

os.environ["HF_HUB_OFFLINE"] = "1"
os.environ["TRANSFORMERS_OFFLINE"] = "1"

from local_ai_hub.client import HubClient
from local_ai_hub.model_capability_matrix import RERANKER_EVALUATION_ID, RERANKER_PURPOSE
from local_ai_hub.process_utils import canonical_workspace_id
from local_ai_hub.reranker_evaluation import OfflineEvaluationReranker
from tools.benchmark_live_search import validate_cases


CASE_FILE = Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "search_benchmark_cases.json"
RERANKER_EVALUATOR_ID = "local_ai_hub.offline_reranker_qualification.v1"
RERANKER_SUITE_VERSION = "rag_reranker.source_anchored.v1"
MAX_CASE_FILE_BYTES = 4 * 1024 * 1024
MAX_BENCHMARK_CASES = 1000
MAX_QUERY_BYTES = 16 * 1024
MAX_EVIDENCE_PER_CASE = 100
MAX_EXPECTED_PATHS_PER_CASE = 100
MAX_QUALIFICATION_SOURCE_FILES = 5000
MAX_QUALIFICATION_SOURCE_BYTES = 256 * 1024 * 1024


def process_peak_working_set_bytes() -> int | None:
    """Return the OS process high-water RSS, without sampling or estimating."""
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes

        class PROCESS_MEMORY_COUNTERS_EX(ctypes.Structure):
            _fields_ = [
                ("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD),
                ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
                ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t), ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t),
                ("PrivateUsage", ctypes.c_size_t),
            ]

        counters = PROCESS_MEMORY_COUNTERS_EX()
        counters.cb = ctypes.sizeof(counters)
        psapi = ctypes.WinDLL("Psapi.dll", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.GetCurrentProcess.restype = wintypes.HANDLE
        psapi.GetProcessMemoryInfo.argtypes = [
            wintypes.HANDLE, ctypes.POINTER(PROCESS_MEMORY_COUNTERS_EX), wintypes.DWORD,
        ]
        psapi.GetProcessMemoryInfo.restype = wintypes.BOOL
        if not psapi.GetProcessMemoryInfo(kernel32.GetCurrentProcess(), ctypes.byref(counters), counters.cb):
            return None
        value = int(counters.PeakWorkingSetSize)
        return value if value > 0 else None
    try:
        import resource

        peak = int(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)
        # Darwin reports bytes; Linux and the BSDs report KiB.
        value = peak if platform.system() == "Darwin" else peak * 1024
        return value if value > 0 else None
    except (ImportError, OSError, ValueError):
        return None


def load_benchmark_dataset(root: Path, case_file: Path | None = None) -> tuple[dict, list[dict]]:
    """Load source-anchored labels and return positive cases for ranking."""
    selected_case_file = case_file or CASE_FILE
    if not selected_case_file.is_absolute():
        selected_case_file = root / selected_case_file
    if selected_case_file.is_symlink() or (
        hasattr(selected_case_file, "is_junction") and selected_case_file.is_junction()
    ):
        raise ValueError("benchmark case file cannot be a symlink or junction")
    selected_case_file = selected_case_file.resolve(strict=True)
    if not selected_case_file.is_file():
        raise ValueError("benchmark case file must be a regular file")
    if selected_case_file.stat().st_size > MAX_CASE_FILE_BYTES:
        raise ValueError(f"benchmark case file exceeds {MAX_CASE_FILE_BYTES} bytes")
    with selected_case_file.open("rb") as case_stream:
        payload = case_stream.read(MAX_CASE_FILE_BYTES + 1)
    if len(payload) > MAX_CASE_FILE_BYTES:
        raise ValueError(f"benchmark case file exceeds {MAX_CASE_FILE_BYTES} bytes")
    data = json.loads(payload.decode("utf-8"))
    if not isinstance(data, dict) or data.get("schema_version") != 1:
        raise ValueError("unsupported search benchmark case schema")
    data["_loaded_case_file_sha256"] = hashlib.sha256(payload).hexdigest()
    cases = data.get("cases")
    if not isinstance(cases, list):
        raise ValueError("benchmark cases must be a list")
    if len(cases) > MAX_BENCHMARK_CASES:
        raise ValueError(f"benchmark case count exceeds {MAX_BENCHMARK_CASES}")
    for case in cases:
        if not isinstance(case, dict):
            raise ValueError("benchmark cases must contain objects")
        evidence = case.get("evidence", [])
        if not isinstance(evidence, list) or len(evidence) > MAX_EVIDENCE_PER_CASE:
            raise ValueError(f"case evidence count exceeds {MAX_EVIDENCE_PER_CASE}")
        expected_paths = case.get("expected_paths", [])
        if not isinstance(expected_paths, list) or len(expected_paths) > MAX_EXPECTED_PATHS_PER_CASE:
            raise ValueError(f"expected path count exceeds {MAX_EXPECTED_PATHS_PER_CASE}")
        if isinstance(case, dict) and "query_b64" in case:
            encoded = case.pop("query_b64")
            if type(encoded) is not str:
                raise ValueError("query_b64 must be a string")
            try:
                case["query"] = base64.b64decode(encoded, validate=True).decode("utf-8")
            except (ValueError, UnicodeError) as exc:
                raise ValueError("query_b64 must encode UTF-8 text") from exc
        query = case.get("query")
        if type(query) is not str or len(query.encode("utf-8")) > MAX_QUERY_BYTES:
            raise ValueError(f"benchmark query exceeds {MAX_QUERY_BYTES} UTF-8 bytes")
    validate_cases(root, cases)
    return data, [case for case in cases if case.get("negative") is not True]


def load_benchmark_cases(root: Path) -> list[dict]:
    return load_benchmark_dataset(root)[1]


def rank_of_path(items: list[dict], path: str) -> int | None:
    return next((index for index, item in enumerate(items, 1) if item.get("path") == path), None)


def rank_of_paths(items: list[dict], paths: list[str]) -> int | None:
    relevant = set(paths)
    seen: set[str] = set()
    unique_rank = 0
    for item in items:
        path = item.get("path")
        if type(path) is not str or path in seen:
            continue
        seen.add(path)
        unique_rank += 1
        if path in relevant:
            return unique_rank
    return None


def local_embedding_model_path(value: str | Path) -> Path:
    path = Path(value).expanduser()
    try:
        resolved = path.resolve(strict=True)
    except OSError as exc:
        raise ValueError("embedding model must be an existing local directory") from exc
    if not path.is_absolute() or not resolved.is_dir():
        raise ValueError("embedding model must be an absolute existing local directory")
    return resolved


def rank_embeddings(query_vector: list[float], vectors: list[list[float]],
                    candidates: list[dict]) -> list[dict]:
    if len(vectors) != len(candidates):
        raise ValueError("embedding vectors and candidates must have equal length")
    if not vectors:
        return []
    dimension = len(query_vector)
    if dimension == 0 or any(len(vector) != dimension for vector in vectors):
        raise ValueError("query and document vectors must have the same nonzero dimension")
    all_vectors = [query_vector, *vectors]
    if any(
        type(value) not in (int, float) or not math.isfinite(value)
        for vector in all_vectors for value in vector
    ):
        raise ValueError("embedding vectors must contain finite numbers")
    query_norm = math.sqrt(sum(value * value for value in query_vector))
    if query_norm == 0 or not math.isfinite(query_norm):
        raise ValueError("embedding vectors must have a finite nonzero norm")
    query = [value / query_norm for value in query_vector]
    scored = []
    for vector, candidate in zip(vectors, candidates):
        norm = math.sqrt(sum(value * value for value in vector))
        if norm == 0 or not math.isfinite(norm):
            raise ValueError("embedding vectors must have a finite nonzero norm")
        score = sum(a * b / norm for a, b in zip(query, vector))
        scored.append({**candidate, "score": score})
    return sorted(scored, key=lambda item: -item["score"])


def rank_summary(ranks: list[int | None], *, k: int = 8) -> dict:
    if type(k) is not int or k < 1:
        raise ValueError("k must be a positive integer")
    hits = [rank for rank in ranks if rank is not None]
    return {
        f"recall_at_{k}": sum(rank <= k for rank in hits) / len(ranks) if ranks else None,
        "mrr": sum(1 / rank for rank in hits) / len(ranks) if ranks else None,
        "cases": len(ranks),
        "hits": len(hits),
    }


def _ranking_has_no_fallback(result: dict) -> bool:
    return (
        result.get("fallback") is None
        and result.get("fallbacks") in (None, [])
        and all(result.get(key) is None or result.get(key) is False for key in (
            "fallback_used", "outcome_unknown", "cleanup_unconfirmed", "in_progress",
        ))
    )


def _active_hub_pair_eligible(source: dict, reranked: dict) -> bool:
    for result, applied, component in ((source, False, "NOT_REQUESTED"), (reranked, True, "OK")):
        components = result.get("component_status")
        items = result.get("results")
        if not (
            result.get("success") is True and result.get("reranked") is applied
            and result.get("degraded") is False and _ranking_has_no_fallback(result)
            and isinstance(components, dict) and components.get("reranker") == component
            and isinstance(items, list)
            and all(isinstance(item, dict) and isinstance(item.get("path"), str) and item["path"] for item in items)
        ):
            return False
    return bool(reranked["results"])


def _hub_result_rank(result: dict, expected_paths: list[str]) -> int | None:
    items = result.get("results")
    return rank_of_paths([item for item in items if isinstance(item, dict)], expected_paths) if isinstance(items, list) else None


def _offline_reranker_indices(result: dict, candidate_count: int) -> list[int] | None:
    items = result.get("results")
    if result.get("success") is not True or not isinstance(items, list):
        return None
    indices = []
    for item in items:
        index = item.get("index") if isinstance(item, dict) else None
        if type(index) is not int or not 0 <= index < candidate_count or index in indices:
            return None
        indices.append(index)
    return indices


def _offline_reranker_pair_eligible(result: dict, candidates: list[dict], indices: list[int] | None,
                                    *, requested_device: str) -> bool:
    # A model comparison needs the complete permutation of the exact input pool,
    # not a successful-but-empty/partial response or a fallback to another route.
    if (not candidates or indices is None or len(indices) != len(candidates)
            or result.get("degraded") not in (None, False) or not _ranking_has_no_fallback(result)):
        return False
    device = result.get("device")
    if not isinstance(device, str) or device.split(":", 1)[0].lower() != requested_device:
        return False
    if not isinstance(result.get("backend"), str) or not result["backend"]:
        return False
    if not all(isinstance(item, dict) and isinstance(item.get("path"), str) and item["path"] for item in candidates):
        return False
    scores = [item.get("score") for item in result["results"]]
    return (all(type(score) in (int, float) and math.isfinite(score) for score in scores)
            and all(left >= right for left, right in zip(scores, scores[1:])))


def _known_path_recall_at_k(ranked_paths: list[str], expected_paths: list[str], *, k: int) -> float | None:
    expected = set(expected_paths)
    if not expected:
        return None
    unique = list(dict.fromkeys(path for path in ranked_paths if type(path) is str))
    return len(expected.intersection(unique[:k])) / len(expected)


def _matched_quality(rows: list[dict], rank_key: str, recall_key: str) -> dict:
    summary = rank_summary([row[rank_key] for row in rows])
    summary["hit_rate_at_8"] = summary["recall_at_8"]
    recalls = [row.get(recall_key) for row in rows]
    summary["recall_at_8"] = (sum(recalls) / len(recalls)
                              if recalls and all(type(value) in (int, float) for value in recalls) else None)
    return summary


def _matched_reranking_metrics(rows: list[dict]) -> dict:
    pairs = {}
    for name, eligibility, baseline, reranked, scope in (
        ("offline", "offline_reranker_pair_eligible", "baseline_rank", "reranked_rank", "same candidate pool"),
        ("active_hub", "active_hub_pair_eligible", "active_hub_baseline_rank", "active_hub_reranker_rank",
         "end-to-end same queries; candidate pools may differ"),
    ):
        eligible = [row for row in rows if row.get(eligibility) is True]
        pairs[name] = {
            "scope": scope,
            "total_cases": len(rows),
            "eligible_cases": len(eligible),
            "excluded_cases": len(rows) - len(eligible),
            "coverage": len(eligible) / len(rows) if rows else None,
            "quality_metric_version": "source_anchored_known_path_recall.v2",
            "baseline": _matched_quality(eligible, baseline, baseline + "_known_path_recall_at_8"),
            "reranked": _matched_quality(eligible, reranked, reranked + "_known_path_recall_at_8"),
        }
    return pairs


def _ndcg_at_k(ranked_paths: list[str], expected_paths: list[str], *, k: int) -> float | None:
    if not expected_paths:
        return None
    unique_paths = list(dict.fromkeys(path for path in ranked_paths if type(path) is str))
    ranks = {path: index for index, path in enumerate(unique_paths, 1)}
    relevant_ranks = sorted(ranks[path] for path in set(expected_paths) if path in ranks and ranks[path] <= k)
    dcg = sum(1 / math.log2(rank + 1) for rank in relevant_ranks)
    ideal_hits = min(len(set(expected_paths)), k)
    idcg = sum(1 / math.log2(rank + 1) for rank in range(1, ideal_hits + 1))
    return dcg / idcg if idcg else 0.0


def offline_embedding_rank_summary(rows: list[dict], *, model_configured: bool, k: int = 8) -> dict | None:
    if not model_configured:
        return None
    measured_rows = []
    for row in rows:
        metrics = row.get("offline_embedding_metrics")
        successful_repeats = metrics.get("successful_repeats") if isinstance(metrics, dict) else None
        samples = row.get("offline_embedding_samples")
        final_sample = samples[-1] if isinstance(samples, list) and samples else None
        # An earlier successful repeat measures latency, not the final ranking.
        if (type(successful_repeats) is int and successful_repeats > 0
                and isinstance(final_sample, dict) and final_sample.get("success") is True):
            measured_rows.append(row)
    if not measured_rows:
        return None
    summary = rank_summary([row.get("offline_embedding_rank") for row in measured_rows], k=k)
    ranks = [row.get("offline_embedding_rank") for row in measured_rows]
    summary["recall_at_5"] = sum(rank is not None and rank <= 5 for rank in ranks) / len(ranks)
    summary["recall_at_10"] = sum(rank is not None and rank <= 10 for rank in ranks) / len(ranks)
    summary["legacy_recall_semantics"] = "first_relevant_hit_rate"
    summary["total_cases"] = len(rows)
    summary["eligible_cases"] = len(measured_rows)
    summary["excluded_cases"] = len(rows) - len(measured_rows)
    summary["coverage"] = len(measured_rows) / len(rows)
    for cutoff in dict.fromkeys((5, k, 10)):
        summary[f"hit_rate_at_{cutoff}"] = summary[f"recall_at_{cutoff}"]
        recalls = [_known_path_recall_at_k(row.get("offline_embedding_ranked_paths", []),
                                           row.get("expected_paths", []), k=cutoff) for row in measured_rows]
        summary[f"known_path_recall_at_{cutoff}"] = (sum(recalls) / len(recalls)
            if recalls and all(value is not None for value in recalls) else None)
    ndcg = [
        _ndcg_at_k(row.get("offline_embedding_ranked_paths", []), row.get("expected_paths", []), k=10)
        for row in measured_rows
    ]
    measured_ndcg = [score for score in ndcg if score is not None]
    summary["ndcg_at_10"] = sum(measured_ndcg) / len(measured_ndcg) if measured_ndcg else None
    return summary


def negative_candidate_summary(rows: list[dict]) -> dict:
    evaluated = [
        row for row in rows
        if row.get("candidate_source") in {"lexical", "lexical_empty"}
    ]
    false_positives = sum(type(row.get("candidate_count")) is int and row["candidate_count"] > 0 for row in evaluated)
    return {
        "negative_cases": len(rows),
        "lexical_cases_evaluated": len(evaluated),
        "candidate_false_positive_cases": false_positives,
        "candidate_false_positive_rate": false_positives / len(evaluated) if evaluated else None,
    }


def _qualification_source_pool(root: Path, cases: list[dict], *, max_file_bytes: int = 2_000_000,
                               max_files: int = MAX_QUALIFICATION_SOURCE_FILES,
                               max_total_bytes: int = MAX_QUALIFICATION_SOURCE_BYTES) -> tuple[list[dict], str]:
    """Load the bounded union of expected and source-anchored evidence files."""
    paths = sorted({
        Path(path).as_posix()
        for case in cases
        for path in (
            *case.get("expected_paths", []),
            *(item["path"] for item in case.get("evidence", []) if isinstance(item, dict) and type(item.get("path")) is str),
        )
    })
    if len(paths) > max_files:
        raise ValueError(f"qualification source count exceeds {max_files} files")
    documents: list[dict] = []
    manifest: list[dict] = []
    total_bytes = 0
    base = root.resolve(strict=True)
    for relative in paths:
        target = base / relative
        cursor = base
        for part in Path(relative).parts:
            cursor = cursor / part
            if cursor.is_symlink() or (hasattr(cursor, "is_junction") and cursor.is_junction()):
                raise ValueError(f"qualification source cannot traverse a symlink or junction: {relative}")
        resolved = target.resolve(strict=True)
        try:
            resolved.relative_to(base)
        except ValueError as exc:
            raise ValueError(f"qualification source escapes root: {relative}") from exc
        before = resolved.stat()
        if not resolved.is_file():
            raise ValueError(f"qualification source is not a file: {relative}")
        if before.st_size > max_file_bytes:
            raise ValueError(f"qualification source exceeds {max_file_bytes} bytes: {relative}")
        if total_bytes + before.st_size > max_total_bytes:
            raise ValueError(f"qualification source total exceeds {max_total_bytes} bytes")
        with resolved.open("rb") as source:
            opened = os.fstat(source.fileno())
            identity_before = (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns)
            identity_opened = (opened.st_dev, opened.st_ino, opened.st_size, opened.st_mtime_ns)
            if identity_opened != identity_before:
                raise ValueError(f"qualification source changed before reading: {relative}")
            payload = source.read(max_file_bytes + 1)
            after = os.fstat(source.fileno())
        if len(payload) > max_file_bytes:
            raise ValueError(f"qualification source exceeds {max_file_bytes} bytes: {relative}")
        identity_after = (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns)
        identity_final_stat = resolved.stat()
        identity_final = (identity_final_stat.st_dev, identity_final_stat.st_ino,
                          identity_final_stat.st_size, identity_final_stat.st_mtime_ns)
        if identity_after != identity_before or identity_final != identity_before:
            raise ValueError(f"qualification source changed while reading: {relative}")
        digest = hashlib.sha256(payload).hexdigest()
        total_bytes += len(payload)
        manifest.append({"path": relative, "bytes": len(payload), "sha256": digest})
        text = payload.decode("utf-8", errors="replace")
        documents.append({
            "path": relative,
            "text": f"PATH: {relative}\n{text[:65536]}",
            "_source_bytes": payload,
            "source_sha256": digest,
            "source_bytes": len(payload),
            "text_truncated": len(text) > 65536,
        })
    encoded_manifest = json.dumps(manifest, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return documents, hashlib.sha256(encoded_manifest.encode("utf-8")).hexdigest()


def _qualification_case_metrics(ranked_paths: list[str], expected_paths: list[str], *, k: int = 10) -> dict:
    if not expected_paths:
        return {"negative_correct": not ranked_paths, "returned_candidates": len(ranked_paths)}
    expected = set(expected_paths)
    unique = list(dict.fromkeys(ranked_paths))
    ranks = {path: index for index, path in enumerate(unique, 1)}
    relevant_ranks = sorted(ranks[path] for path in expected if path in ranks)
    first_rank = relevant_ranks[0] if relevant_ranks else None
    dcg = sum(1 / math.log2(rank + 1) for rank in relevant_ranks if rank <= k)
    dcg8 = sum(1 / math.log2(rank + 1) for rank in relevant_ranks if rank <= 8)
    ideal_hits = min(len(expected), k)
    idcg = sum(1 / math.log2(rank + 1) for rank in range(1, ideal_hits + 1))
    idcg8 = sum(1 / math.log2(rank + 1) for rank in range(1, min(len(expected), 8) + 1))
    return {
        "recall_at_5": sum(rank <= 5 for rank in relevant_ranks) / len(expected) if expected else None,
        "recall_at_8": sum(rank <= 8 for rank in relevant_ranks) / len(expected) if expected else None,
        "recall_at_10": sum(rank <= 10 for rank in relevant_ranks) / len(expected) if expected else None,
        "mrr": 1 / first_rank if first_rank else 0.0,
        "ndcg_at_10": dcg / idcg if idcg else 0.0,
        "ndcg_at_8": dcg8 / idcg8 if idcg8 else 0.0,
        "first_relevant_rank": first_rank,
    }


def _qualification_metrics(rows: list[dict], *, ranking: str = "reranked") -> dict:
    measured = [row for row in rows if row.get("success") is True and row.get("expected_paths")]
    if not measured:
        return {"measured_cases": 0, "recall_at_5": None, "recall_at_10": None,
                "mrr": None, "ndcg_at_10": None,
                "end_to_end_retrieval_latency_ms": latency_summary([]),
                "latency_scope": "end_to_end_reranked_retrieval" if ranking == "reranked" else "end_to_end_baseline_retrieval"}
    metrics = [row["metrics"][ranking] for row in measured]
    sample_key = "reranked_retrieval_latency_ms" if ranking == "reranked" else "baseline_retrieval_latency_ms"
    latency = [float(sample[sample_key]) for row in measured for sample in row.get("samples", [])
               if sample.get("success") is True and type(sample.get(sample_key)) in (int, float)]
    successful_samples = len(latency)
    return {
        "measured_cases": len(measured),
        "successful_repeats": successful_samples,
        "recall_at_5": statistics.mean(item["recall_at_5"] for item in metrics),
        "recall_at_10": statistics.mean(item["recall_at_10"] for item in metrics),
        "mrr": statistics.mean(item["mrr"] for item in metrics),
        "ndcg_at_10": statistics.mean(item["ndcg_at_10"] for item in metrics),
        "end_to_end_retrieval_latency_ms": latency_summary([{"latency_ms": value} for value in latency]),
        "latency_scope": "end_to_end_reranked_retrieval" if ranking == "reranked" else "end_to_end_baseline_retrieval",
    }


def _qualification_negative_metrics(rows: list[dict], *, ranking: str) -> dict:
    negatives = [row for row in rows if row.get("success") is True and not row.get("expected_paths")]
    correct = [row["metrics"][ranking]["negative_correct"] for row in negatives]
    return {
        "measured_cases": len(negatives),
        "correct_empty_results": sum(value is True for value in correct),
        "false_positive_cases": sum(value is False for value in correct),
        "false_positive_rate": sum(value is False for value in correct) / len(correct) if correct else None,
        "criterion": "no retrieved candidates for a source-anchored negative query",
    }


def _qualification_gate_metrics(rows: list[dict], *, ranking: str) -> dict:
    measured = [row for row in rows if row.get("success") is True and row.get("expected_paths")]
    keys = (("ndcg_at_8", "ndcg_at_k"), ("mrr", "reciprocal_rank"), ("recall_at_8", "recall_at_k"))
    values = {}
    for source_key, output_key in keys:
        metric_values = [row["metrics"][ranking].get(source_key) for row in measured]
        values[output_key] = statistics.mean(metric_values) if metric_values else None
    return {"status": "measured" if measured else "unmeasured", "k": 8, **values}


def _qualification_group_metrics(rows: list[dict]) -> tuple[dict[str, dict], bool]:
    grouped: dict[str, dict] = {}
    keys = ("ndcg_at_k", "reciprocal_rank", "recall_at_k")
    passed = True
    for field in ("language", "category", "schema_group"):
        values = sorted({row.get(field) for row in rows if type(row.get(field)) is str and row[field].strip()})
        if not values:
            continue
        grouped[field] = {}
        for value in values:
            subset = [row for row in rows if row.get(field) == value]
            positives = [row for row in subset if row.get("expected_paths")]
            negatives = [row for row in subset if not row.get("expected_paths")]
            baseline = _qualification_gate_metrics(positives, ranking="baseline")
            candidate = _qualification_gate_metrics(positives, ranking="reranked")
            positive_metrics_non_degrading = (not positives) or all(
                type(candidate.get(key)) in (int, float)
                and type(baseline.get(key)) in (int, float)
                and candidate[key] >= baseline[key]
                for key in keys
            )
            baseline_negative = _qualification_negative_metrics(negatives, ranking="baseline")
            candidate_negative = _qualification_negative_metrics(negatives, ranking="reranked")
            negative_metrics_non_degrading = (not negatives) or (
                type(baseline_negative.get("false_positive_rate")) in (int, float)
                and type(candidate_negative.get("false_positive_rate")) in (int, float)
                and candidate_negative["false_positive_rate"] <= baseline_negative["false_positive_rate"]
            )
            non_degrading = positive_metrics_non_degrading and negative_metrics_non_degrading
            passed = passed and non_degrading
            grouped[field][value] = {
                "total_cases": len(subset),
                "baseline": baseline,
                "candidate": candidate,
                "negative_baseline": baseline_negative,
                "negative_candidate": candidate_negative,
                "non_degrading": non_degrading,
            }
    return grouped, passed


def run_offline_qualification_candidate(root: Path, *, case_file: Path | None = None,
                                        repeats: int = 3, device: str = "cpu",
                                        embedding_model_path: Path | None = None,
                                        memory_budget_bytes: int | None = None) -> dict:
    """Measure the real RAG retrieval/rerank path over isolated local state."""
    if type(repeats) is not int or not 1 <= repeats <= 20:
        raise ValueError("repeats must be between 1 and 20")
    if device != "cpu":
        raise ValueError("offline qualification currently supports CPU only; use the GPU-aware benchmark for CUDA")
    if embedding_model_path is None:
        raise ValueError("offline qualification requires an explicit local embedding model directory")
    local_embedding_path = local_embedding_model_path(embedding_model_path)
    root = root.resolve(strict=True)
    dataset, cases = load_benchmark_dataset(root, case_file)
    case_file_digest = dataset.pop("_loaded_case_file_sha256", None)
    if type(case_file_digest) is not str or re.fullmatch(r"[0-9a-f]{64}", case_file_digest) is None:
        raise ValueError("benchmark case bytes digest is unavailable")
    all_cases = dataset["cases"]
    if len(cases) < 20:
        raise ValueError(f"offline qualification requires at least 20 positive cases; found {len(cases)}")
    selected_case_file = case_file or CASE_FILE
    if not selected_case_file.is_absolute():
        selected_case_file = root / selected_case_file
    selected_case_file = selected_case_file.resolve(strict=True)
    if selected_case_file == CASE_FILE.resolve(strict=True):
        raise ValueError("qualification dataset must be separate from the development case set")
    development = json.loads(CASE_FILE.read_text(encoding="utf-8"))
    if not isinstance(development, dict) or development.get("schema_version") != 1 \
            or not isinstance(development.get("cases"), list):
        raise ValueError("development case set has an unsupported schema")
    if not isinstance(dataset.get("case_set"), str) or not dataset["case_set"].strip() \
            or dataset["case_set"] == development.get("case_set"):
        raise ValueError("qualification dataset must name a distinct case_set from development")
    development_ids = {case.get("id") for case in development["cases"]
                       if isinstance(case, dict) and type(case.get("id")) is str}
    development_queries = {" ".join(str(case.get("query", "")).casefold().split())
                           for case in development["cases"] if isinstance(case, dict)}
    overlap = [case.get("id") for case in all_cases if isinstance(case, dict) and (
        case.get("id") in development_ids
        or " ".join(str(case.get("query", "")).casefold().split()) in development_queries
    )]
    if overlap:
        raise ValueError(f"qualification cases overlap the development set: {overlap[:3]}")
    if memory_budget_bytes is not None and (type(memory_budget_bytes) is not int or memory_budget_bytes <= 0):
        raise ValueError("memory budget must be a positive explicit byte count")
    documents, source_manifest_digest = _qualification_source_pool(root, all_cases)

    from local_ai_hub.hardware import detect_hardware
    from local_ai_hub.model_capability_matrix import host_fingerprint

    hardware_snapshot = detect_hardware("auto")
    host_id = host_fingerprint(hardware_snapshot)
    rows: list[dict] = []
    embedding_identity: dict[str, Any] = {}
    with tempfile.TemporaryDirectory(prefix="hub-reranker-qualification-") as temp_dir:
        temp_root = Path(temp_dir)
        state_dir = temp_root / "state"
        corpus_root = temp_root / "corpus"
        state_dir.mkdir()
        corpus_root.mkdir()
        for item in documents:
            destination = corpus_root / item["path"]
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(item["_source_bytes"])
        # Validate source anchors against the exact bytes that are indexed and evaluated.
        validate_cases(corpus_root, all_cases)

        from local_ai_hub.reranker_contracts import BGE_RERANKER, BGE_REVISION, BGE_WEIGHT_SHA256

        config = {
            "server": {"state_dir": str(state_dir)},
            "features": {"rag": True, "reranker": True},
            "models": {
                "reranker": BGE_RERANKER, "reranker_device": "cpu",
                "reranker_revision": BGE_REVISION, "reranker_sha256": BGE_WEIGHT_SHA256,
                "reranker_backend": "torch", "allow_hf_downloads": False,
                "embedding": str(local_embedding_path), "embedding_device": "cpu",
                "embedding_backend": "sentence-transformers",
            },
            "cpu_retrieval": {
                "reranker_batch_size": 4, "reranker_max_length": 512,
                "embedding_batch_size": 16,
            },
            "rag": {"rerank_candidates": 16},
            "cache": {"reranker": False, "embeddings": False},
        }
        from local_ai_hub.embeddings import EmbeddingModel
        from local_ai_hub.rag import RAGStore

        embedding_model = EmbeddingModel(config)
        reranker = OfflineEvaluationReranker(config, capture_stock_identity=True)

        class OfflineRAGServices:
            def __init__(self, embedder):
                self.embeddings = embedder

            def embed(self, texts, *, priority=3, query=False, **_kwargs):
                result = self.embeddings.encode(texts, query=query, priority=priority)
                if isinstance(result, dict) and result.get("success") is True:
                    embedding_identity.update({
                        key: result.get(key) for key in (
                            "model", "model_digest", "model_revision", "backend", "device",
                            "embedding_space_id", "embedding_dimension", "normalized",
                        ) if result.get(key) is not None
                    })
                return result

        rag_services = OfflineRAGServices(embedding_model)
        rag = RAGStore(config, rag_services, reranker)
        # Keep each measured pair uncached while both cache stores remain confined
        # to temporary state; otherwise warm cache latency would not measure inference.
        rag.search_flight.enabled = False
        try:
            loaded = reranker.prewarm() is True
            model_digest = reranker.active_model_digest() if loaded else None
            runtime_fingerprint = reranker.active_runtime_fingerprint() if loaded else None
            loaded_snapshot_path = reranker._snapshot_path
            loaded_backend = reranker.active_backend if loaded else None
            loaded_device = reranker.active_device if loaded else None
            identity_complete = (
                type(model_digest) is str and re.fullmatch(r"[0-9a-f]{64}", model_digest) is not None
                and type(runtime_fingerprint) is str
                and re.fullmatch(r"[0-9a-f]{64}", runtime_fingerprint) is not None
                and type(host_id) is str and re.fullmatch(r"[0-9a-f]{64}", host_id) is not None
                and isinstance(loaded_snapshot_path, Path) and loaded_snapshot_path.is_dir()
                and not loaded_snapshot_path.is_symlink()
                and type(loaded_backend) is str and type(loaded_device) is str
            )
            workspace = rag.workspace_id(str(corpus_root))
            indexed = rag.index(str(corpus_root), workspace=workspace)
            if not isinstance(indexed, dict) or indexed.get("success") is not True:
                raise RuntimeError(f"isolated RAG index failed: {indexed.get('error') if isinstance(indexed, dict) else 'invalid result'}")
            indexed_files = indexed.get("files")
            skipped_files = indexed.get("skipped_files")
            uncertain_paths = indexed.get("read_uncertain_paths")
            if type(indexed_files) is not int:
                index_completeness_reason = "RAG index did not report a valid indexed file count."
            elif indexed_files != len(documents):
                index_completeness_reason = (
                    f"RAG index file count mismatch: indexed {indexed_files}, "
                    f"source snapshot has {len(documents)} files."
                )
            elif type(skipped_files) is not int or not isinstance(uncertain_paths, list):
                index_completeness_reason = "RAG index omitted valid skipped-file or uncertain-read counts."
            elif skipped_files or uncertain_paths:
                index_completeness_reason = (
                    f"RAG index is partial: {skipped_files} skipped files, "
                    f"{len(uncertain_paths)} uncertain reads."
                )
            else:
                index_completeness_reason = None
            index_complete = index_completeness_reason is None
            embedding_identity_complete = (
                type(embedding_identity.get("model_digest")) is str
                and re.fullmatch(r"[0-9a-f]{64}", embedding_identity["model_digest"]) is not None
                and type(embedding_identity.get("embedding_space_id")) is str
                and bool(embedding_identity["embedding_space_id"])
                and type(embedding_identity.get("backend")) is str
                and type(embedding_identity.get("device")) is str
            )
            for case in all_cases:
                sample_rows = []
                baseline_paths: list[str] = []
                reranked_paths: list[str] = []
                candidate_count = 0
                if loaded and identity_complete and embedding_identity_complete:
                    for repeat_index in range(repeats):
                        started = time.perf_counter()
                        baseline_result = rag.search(
                            case["query"], workspace=workspace, top_k=16, use_reranker=False,
                            semantic_only=True,
                        )
                        baseline_elapsed_ms = (time.perf_counter() - started) * 1000
                        started = time.perf_counter()
                        reranked_result = rag.search(
                            case["query"], workspace=workspace, top_k=16, use_reranker=True,
                            semantic_only=True,
                        )
                        reranker_elapsed_ms = (time.perf_counter() - started) * 1000
                        baseline_paths_now = [
                            item["path"] for item in baseline_result.get("results", [])
                            if isinstance(item, dict) and type(item.get("path")) is str
                        ] if isinstance(baseline_result, dict) else []
                        reranked_paths_now = [
                            item["path"] for item in reranked_result.get("results", [])
                            if isinstance(item, dict) and type(item.get("path")) is str
                        ] if isinstance(reranked_result, dict) else []
                        candidate_count = len(baseline_paths_now)
                        same_candidates = (
                            len(baseline_paths_now) == len(reranked_paths_now)
                            and set(baseline_paths_now) == set(reranked_paths_now)
                        )
                        positive_route_measured = (
                            not case["expected_paths"] or bool(baseline_paths_now)
                        )
                        success = (
                            isinstance(baseline_result, dict) and baseline_result.get("success") is True
                            and isinstance(reranked_result, dict) and reranked_result.get("success") is True
                            and baseline_result.get("degraded") is not True
                            and reranked_result.get("degraded") is not True
                            and not baseline_result.get("fallback")
                            and not reranked_result.get("fallback")
                            and positive_route_measured
                            and (reranked_result.get("reranked") is True or not baseline_paths_now)
                            and baseline_result.get("retrieval_mode") != "lexical_fallback"
                            and reranked_result.get("retrieval_mode") != "lexical_fallback"
                            and same_candidates
                        )
                        sample_rows.append({
                            "repeat": repeat_index + 1,
                            "success": success,
                            "baseline_retrieval_latency_ms": round(baseline_elapsed_ms, 3),
                            "reranked_retrieval_latency_ms": round(reranker_elapsed_ms, 3),
                            "candidate_count": candidate_count,
                            "same_candidate_set": same_candidates,
                            "reranked": reranked_result.get("reranked") if isinstance(reranked_result, dict) else None,
                        })
                        if success:
                            baseline_paths = baseline_paths_now
                            reranked_paths = reranked_paths_now
                        else:
                            break
                success = len(sample_rows) == repeats and all(row["success"] for row in sample_rows)
                rows.append({
                    "case_id": case["id"],
                    "query_sha256": hashlib.sha256(
                        " ".join(case["query"].casefold().split()).encode("utf-8")
                    ).hexdigest(),
                    "language": case.get("language"),
                    "expected_paths": list(case["expected_paths"]),
                    "negative": not bool(case["expected_paths"]),
                    "candidate_count": candidate_count,
                    "candidate_source": "isolated_local_ai_hub_rag_semantic_retrieval",
                    "success": success,
                    "metrics": {
                        "baseline": _qualification_case_metrics(baseline_paths, case["expected_paths"]),
                        "reranked": _qualification_case_metrics(reranked_paths, case["expected_paths"]),
                    } if success else None,
                    "baseline_paths": baseline_paths if success else [],
                    "reranked_paths": reranked_paths if success else [],
                    "samples": sample_rows,
                })
        finally:
            reranker.close()
            embedding_model.close()

    paired_candidate_set_verified = bool(rows) and all(
        row.get("success") is True
        and bool(row.get("samples"))
        and all(sample.get("success") is True and sample.get("same_candidate_set") is True
                for sample in row["samples"])
        for row in rows
    )
    baseline_aggregate = _qualification_metrics(rows, ranking="baseline")
    reranked_aggregate = _qualification_metrics(rows, ranking="reranked")
    measured_enough = reranked_aggregate["measured_cases"] >= 20
    identity_complete = identity_complete and embedding_identity_complete
    gate_metrics = {
        "baseline": _qualification_gate_metrics(rows, ranking="baseline"),
        "candidate": _qualification_gate_metrics(rows, ranking="reranked"),
    }
    process_peak = process_peak_working_set_bytes()
    memory_measured = type(process_peak) is int and process_peak > 0
    budget_valid = type(memory_budget_bytes) is int and memory_budget_bytes > 0
    metrics_non_degrading = all(
        type(gate_metrics["candidate"].get(key)) in (int, float)
        and type(gate_metrics["baseline"].get(key)) in (int, float)
        and gate_metrics["candidate"][key] >= gate_metrics["baseline"][key]
        for key in ("ndcg_at_k", "reciprocal_rank", "recall_at_k")
    )
    negative_baseline = _qualification_negative_metrics(rows, ranking="baseline")
    negative_candidate = _qualification_negative_metrics(rows, ranking="reranked")
    negative_non_degrading = (
        type(negative_baseline.get("false_positive_rate")) in (int, float)
        and type(negative_candidate.get("false_positive_rate")) in (int, float)
        and negative_candidate["false_positive_rate"] <= negative_baseline["false_positive_rate"]
    )
    all_cases_measured = bool(rows) and all(row.get("success") is True for row in rows)
    candidate_group_metrics, candidate_groups_non_degrading = _qualification_group_metrics(rows)
    candidate_passed = (index_complete and all_cases_measured and metrics_non_degrading and negative_non_degrading
                        and candidate_groups_non_degrading)
    paired_delta = {
        metric: (
            reranked_aggregate[metric] - baseline_aggregate[metric]
            if type(reranked_aggregate.get(metric)) in (int, float)
            and type(baseline_aggregate.get(metric)) in (int, float) else None
        )
        for metric in ("recall_at_5", "recall_at_10", "mrr", "ndcg_at_10")
    }
    return {
        "schema_version": 1,
        "report_type": "offline_reranker_qualification_candidate",
        "candidate_status": "candidate_metrics_measured" if (
            measured_enough and identity_complete and budget_valid and memory_measured
            and process_peak <= memory_budget_bytes and candidate_passed
        ) else "incomplete",
        "qualification_state": "grey",
        "production_qualification": False,
        "qualification_blockers": [
            "An independent corpus holdout and independent relevance-label provenance are not established by this same-root source-anchored evaluation.",
            *([index_completeness_reason] if index_completeness_reason else []),
            "Operator review has not been recorded.",
            "No production qualification receipt is produced by this benchmark.",
            *(["An explicit positive memory budget in bytes was not supplied."] if not budget_valid else []),
            *(["The operating-system process peak working set could not be measured."] if not memory_measured else []),
            *(["Measured process peak exceeds the explicitly supplied memory budget."]
              if memory_measured and budget_valid and process_peak > memory_budget_bytes else []),
            *(["Candidate retrieval metrics failed the non-degradation criteria."] if not candidate_passed else []),
        ],
        "operator_review": {"status": "pending", "required": True},
        "host_receipt": None,
        "host_receipt_status": "not_recorded",
        "memory_measurements": {
            "status": "measured" if memory_measured else "not_measured",
            "scope": "whole_benchmark_process_peak_working_set_including_embedder_and_reranker",
            "peak_memory_bytes": process_peak if memory_measured else None,
            "budget_source": "explicit_operator_argument" if budget_valid else "missing",
            "memory_budget_bytes": memory_budget_bytes if budget_valid else None,
            "within_budget": bool(memory_measured and budget_valid and process_peak <= memory_budget_bytes),
        },
        "run_id": str(uuid.uuid4()),
        "suite_version": RERANKER_SUITE_VERSION,
        "evaluator_id": RERANKER_EVALUATOR_ID,
        "purpose": RERANKER_PURPOSE,
        "evaluation_id": RERANKER_EVALUATION_ID,
        "max_candidates": 16,
        "max_length": 512,
        "candidate_evaluation_passed": candidate_passed,
        "candidate_failed_cases": sum(row.get("success") is not True for row in rows),
        "language_coverage": sorted({case["language"] for case in all_cases
                                      if isinstance(case, dict) and type(case.get("language")) is str
                                      and case["language"].strip()}),
        "scope": "real semantic RAG retrieval and reranking over an isolated temporary corpus made only from the same-root case expected_paths and source-anchored evidence paths; no full-repository corpus, Hub client, or production state",
        "environment": {
            "host_fingerprint_sha256": host_id or None,
            "host_inventory": hardware_snapshot,
            "runtime_fingerprint_sha256": runtime_fingerprint if loaded else None,
            "python_version": platform.python_version(),
            "platform": platform.platform(),
            "backend": loaded_backend,
            "device": loaded_device,
            "model": reranker.active_model_name(),
            "loaded_snapshot_path": str(loaded_snapshot_path.resolve(strict=False))
            if loaded and isinstance(loaded_snapshot_path, Path) else None,
            "loaded_snapshot_digest_sha256": model_digest,
            "identity_complete": identity_complete,
            "embedding_model": embedding_identity.get("model"),
            "embedding_model_digest_sha256": embedding_identity.get("model_digest"),
            "embedding_model_revision": embedding_identity.get("model_revision"),
            "embedding_space_id": embedding_identity.get("embedding_space_id"),
            "embedding_backend": embedding_identity.get("backend"),
            "embedding_device": embedding_identity.get("device"),
        },
        "dataset": {
            "case_set": dataset.get("case_set"),
            "case_file_sha256": case_file_digest,
            "source_manifest_sha256": source_manifest_digest,
            "positive_cases": len(cases),
            "total_cases_including_negatives": len(dataset.get("cases", [])),
            "negative_cases": sum(not bool(case.get("expected_paths")) for case in dataset.get("cases", [])),
            "minimum_measured_cases": 20,
            "candidate_source_file_count": len(documents),
            "candidate_source_files_sha256": source_manifest_digest,
            "isolated_index": True,
            "index_completeness": {
                "status": "complete" if index_complete else "incomplete",
                "source_pool_files": len(documents),
                "indexed_files": indexed.get("files"),
                "skipped_files": indexed.get("skipped_files", 0),
                "read_uncertain_paths": indexed.get("read_uncertain_paths", []),
                "reason": index_completeness_reason,
            },
            "candidate_pool_policy": "union_of_expected_paths_and_source_anchored_evidence_paths",
            "cases_in_distinct_case_set": len(all_cases),
            "development_case_set": development.get("case_set"),
            "development_case_file_sha256": hashlib.sha256(
                CASE_FILE.resolve(strict=True).read_bytes()
            ).hexdigest(),
            "case_ids_and_normalized_queries_disjoint_from_development": True,
        },
        "repeats_per_case": repeats,
        "baseline": {
            "status": "measured" if baseline_aggregate["measured_cases"] >= 20 else "insufficient_measured_cases",
            "route": "local_ai_hub.rag.RAGStore.search",
            "mode": "semantic_only",
            "top_k": 16,
            "state": "temporary_isolated",
            "paired_candidate_set_verified_per_case": paired_candidate_set_verified,
        },
        "metrics": {
            "status": "measured_pair" if measured_enough else "insufficient_measured_cases",
            "baseline": baseline_aggregate,
            "reranked": reranked_aggregate,
            "reranker_delta": paired_delta,
            "negative_baseline": negative_baseline,
            "negative_reranked": negative_candidate,
            "candidate_metrics_k8": gate_metrics,
            "candidate_group_metrics": candidate_group_metrics,
            "candidate_groups_non_degrading": candidate_groups_non_degrading,
            "candidate_metrics_non_degrading": candidate_passed,
        },
        "metric_use": "candidate evidence only; operator review and host receipt are still required",
        "cases": rows,
        "limitations": [
            "Human relevance labels are source-anchored but not exhaustive.",
            "Source containment uses path-based resolution and metadata checks, which do not exclude a concurrent parent/path replacement race on every supported OS; anchors are revalidated against the copied snapshot bytes before indexing.",
            "Corpus contains only labeled expected/evidence paths; measured negatives are false-positive checks on these cases, not exhaustive relevance judgments.",
            "Case IDs and normalized queries differ from the pinned development case set, but both use the same source root/corpus basis; this is not an independent corpus holdout and does not establish independent label provenance.",
            "Peak memory is the whole benchmark process high-water working set, including embedding model, reranker and Python runtime; it is a conservative process-level measure, not model-only attribution.",
            "This report does not authorize production qualification or promotion.",
        ],
    }


def latency_summary(samples: list[dict]) -> dict:
    values = sorted(float(sample["latency_ms"]) for sample in samples)
    if not values:
        return {"median_ms": None, "p95_ms": None}
    p95_index = max(0, math.ceil(len(values) * 0.95) - 1)
    return {"median_ms": statistics.median(values), "p95_ms": values[p95_index]}


def offline_device_metrics(requested_device: str, result: dict, samples: list[dict],
                           candidate_count: int) -> dict:
    has_candidates = type(candidate_count) is int and candidate_count > 0
    actual_device = result.get("device") if has_candidates and type(result.get("device")) is str else None
    backend = result.get("backend") if has_candidates and type(result.get("backend")) is str else None
    successful = [sample for sample in samples if sample.get("success") is True] if has_candidates else []
    latencies = latency_summary(successful)
    elapsed_ms = sum(float(sample["latency_ms"]) for sample in successful)
    throughput = (
        candidate_count * len(successful) * 1000 / elapsed_ms
        if successful and elapsed_ms > 0 else None
    )
    fallback = None
    if requested_device == "cuda" and actual_device is not None:
        fallback = not actual_device.lower().startswith("cuda")
    warm_samples = [sample for sample in successful if sample.get("phase") == "warm"]
    cold_sample = next((sample for sample in successful if sample.get("phase") == "cold"), None)
    return {
        "requested_device": requested_device,
        "actual_device": actual_device,
        "backend": backend,
        "fallback_observed": fallback,
        "latency": latencies,
        "cold_latency_ms": cold_sample.get("latency_ms") if cold_sample else None,
        "warm_latency": latency_summary(warm_samples),
        "candidates_per_second": throughput,
        "successful_repeats": len(successful),
    }


def offline_embedding_metrics(requested_device: str, query_result: dict,
                              document_result: dict, samples: list[dict],
                              candidate_count: int) -> dict:
    successful = [sample for sample in samples if sample.get("success") is True]
    observed_result = document_result if document_result.get("success") is True else query_result
    device = observed_result.get("device") if observed_result.get("success") is True else None
    backend = observed_result.get("backend") if observed_result.get("success") is True else None
    elapsed_ms = sum(float(sample["latency_ms"]) for sample in successful)
    fallback = None
    if requested_device == "cuda" and type(device) is str:
        fallback = not device.lower().startswith("cuda")
    cold = next((sample for sample in successful if sample.get("phase") == "cold"), None)
    return {
        "requested_device": requested_device,
        "actual_device": device,
        "backend": backend,
        "model": observed_result.get("model"),
        "model_digest": observed_result.get("model_digest"),
        "model_revision": observed_result.get("model_revision"),
        "embedding_space_id": (
            query_result.get("embedding_space_id")
            if query_result.get("success") is True and document_result.get("success") is True else None
        ),
        "normalized": observed_result.get("normalized"),
        "fallback_observed": fallback,
        "embedding_space_match": (
            query_result.get("embedding_space_id") == document_result.get("embedding_space_id")
            if query_result.get("success") is True and document_result.get("success") is True else None
        ),
        "latency": latency_summary(successful),
        "cold_latency_ms": cold.get("latency_ms") if cold else None,
        "warm_latency": latency_summary([sample for sample in successful if sample.get("phase") == "warm"]),
        "embeddings_per_second": (
            (candidate_count + 1) * len(successful) * 1000 / elapsed_ms
            if successful and elapsed_ms > 0 else None
        ),
        "successful_repeats": len(successful),
    }


def benchmark_state_dir(config_path: Path, requested_device: str, isolated_state_dir: str) -> str:
    if requested_device == "cpu":
        return isolated_state_dir
    try:
        config = tomllib.loads(config_path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise ValueError("CUDA benchmark requires a readable Hub config with an explicit shared state_dir") from exc
    server = config.get("server")
    state_dir = server.get("state_dir") if isinstance(server, dict) else None
    if type(state_dir) is not str or not Path(state_dir).expanduser().is_absolute():
        raise ValueError("CUDA benchmark requires an absolute server.state_dir so GPU admission shares the Hub fence")
    return str(Path(state_dir).expanduser())


def _search_variant(client: HubClient, root: Path, workspace: str, query: str,
                    *, use_reranker: bool, repeats: int) -> tuple[dict, list[dict]]:
    samples: list[dict] = []
    response: dict = {}
    for _ in range(repeats):
        started = time.perf_counter()
        response = client.post("/api/rag/search", {
            "root": str(root), "workspace": workspace, "query": query,
            "top_k": 8, "use_reranker": use_reranker,
        }, timeout=30)
        elapsed = (time.perf_counter() - started) * 1000
        if response.get("success") is not True:
            raise RuntimeError(f"RAG search failed: {response.get('error')}")
        cache = response.get("search_cache")
        samples.append({
            "latency_ms": round(elapsed, 3),
            "cache_hit": cache.get("hit") if isinstance(cache, dict) else None,
            "reranked": response.get("reranked"),
            "degraded": response.get("degraded"),
            "fallbacks": response.get("fallbacks"),
        })
    return response, samples


def _offline_embedding_candidates(client, root: Path, query: str,
                                  source: dict) -> tuple[list[dict], str]:
    """Use an independent lexical pool; fall back to RAG only if lexical search fails."""
    try:
        response = client.post("/api/search", {
            "root": str(root), "query": query, "search_mode": "lexical",
            "limit": 10, "offset": 0,
        }, timeout=30)
    except (OSError, TimeoutError, ValueError):
        response = {}
    lexical_empty = False
    if isinstance(response, dict) and response.get("success") is True:
        results = response.get("results", [])
        if isinstance(results, list):
            if results:
                return results, "lexical"
            lexical_empty = True
    rag_candidates = source.get("results", []) if isinstance(source, dict) else []
    if isinstance(rag_candidates, list) and rag_candidates:
        return rag_candidates, "rag_fallback"
    return [], "lexical_empty" if lexical_empty else "lexical_unavailable"


def _benchmark_embeddings(model, query: str, candidates: list[dict], *,
                          repeats: int, requested_device: str,
                          cold_inference_recorded: bool = False) -> tuple[list[dict], list[dict], dict, bool]:
    samples: list[dict] = []
    ranked: list[dict] = []
    query_result: dict = {}
    document_result: dict = {}
    if not candidates:
        sample = {"latency_ms": 0.0, "phase": "rejected", "success": False, "error": "no_candidates"}
        failure = {"success": False, "error": "no_candidates"}
        metrics = offline_embedding_metrics(requested_device, failure, failure, [sample], candidate_count=0)
        return ranked, [sample], metrics, cold_inference_recorded
    texts = [str(item.get("text", "")) for item in candidates]
    for repeat in range(repeats):
        started = time.perf_counter()
        query_result = model.encode([query], query=True)
        if query_result.get("success") is True:
            document_result = model.encode(texts, query=False) if texts else {
                **query_result, "embeddings": [],
            }
        else:
            document_result = {"success": False, "error": query_result.get("error")}
        elapsed = (time.perf_counter() - started) * 1000
        succeeded = query_result.get("success") is True and document_result.get("success") is True
        sample = {
            "latency_ms": round(elapsed, 3),
            "phase": "cold" if not cold_inference_recorded else "warm",
            "success": succeeded,
        }
        if succeeded:
            if query_result.get("embedding_space_id") != document_result.get("embedding_space_id"):
                succeeded = False
                sample["success"] = False
                sample["error"] = "query and document embedding spaces differ"
            else:
                try:
                    ranked = rank_embeddings(
                        query_result["embeddings"][0], document_result["embeddings"], candidates,
                    )
                except (KeyError, IndexError, TypeError, ValueError) as exc:
                    succeeded = False
                    sample["success"] = False
                    sample["error"] = str(exc)
        samples.append(sample)
        if query_result.get("success") is True or document_result.get("success") is True:
            cold_inference_recorded = True
        if not succeeded:
            ranked = []
            break
    metrics = offline_embedding_metrics(
        requested_device, query_result, document_result, samples, len(candidates),
    )
    return ranked, samples, metrics, cold_inference_recorded


def run(root: Path, config_path: Path, *, repeats: int = 3, offline_device: str = "cpu",
        embedding_model_path: Path | None = None, embedding_device: str = "cpu",
        case_file: Path | None = None) -> dict:
    if type(repeats) is not int or not 1 <= repeats <= 20:
        raise ValueError("repeats must be between 1 and 20")
    if type(offline_device) is not str or offline_device not in {"cpu", "cuda"}:
        raise ValueError("offline_device must be 'cpu' or 'cuda'")
    if type(embedding_device) is not str or embedding_device not in {"cpu", "cuda"}:
        raise ValueError("embedding_device must be 'cpu' or 'cuda'")
    model_path = local_embedding_model_path(embedding_model_path) if embedding_model_path is not None else None
    root = root.resolve(strict=True)
    dataset, cases = load_benchmark_dataset(root, case_file)
    client = HubClient(config_path=str(config_path), auto_start=False)
    workspace = canonical_workspace_id(root)
    with tempfile.TemporaryDirectory(prefix="hub-reranker-eval-") as directory:
        state_dir = benchmark_state_dir(config_path, offline_device, directory)
        embedding_state_dir = (
            benchmark_state_dir(config_path, embedding_device, directory) if model_path is not None else state_dir
        )
        config = {"server": {"state_dir": state_dir}, "features": {"reranker": True},
                  "models": {"reranker": "BAAI/bge-reranker-v2-m3", "reranker_device": offline_device,
                             "reranker_backend": "torch", "allow_hf_downloads": False},
                  "cpu_retrieval": {"reranker_batch_size": 4, "reranker_max_length": 512},
                  "cache": {"reranker": False}}
        reranker = OfflineEvaluationReranker(config)
        embedding_model = None
        if model_path is not None:
            from local_ai_hub.embeddings import EmbeddingModel

            embedding_model = EmbeddingModel({
                "server": {"state_dir": embedding_state_dir},
                "features": {"rag": True},
                "models": {
                    "embedding": str(model_path),
                    "embedding_device": embedding_device,
                    "embedding_backend": "sentence-transformers",
                    "allow_hf_downloads": False,
                },
                "cpu_retrieval": {"embedding_batch_size": 16},
                "cache": {"embeddings": False},
            })
        cold_inference_recorded = False
        embedding_cold_inference_recorded = False
        offline_all_samples: list[dict] = []
        rows = []
        negative_rows = []
        try:
            for case in cases:
                query = case["query"]
                expected_paths = case["expected_paths"]
                source, baseline_samples = _search_variant(
                    client, root, workspace, query, use_reranker=False, repeats=repeats,
                )
                active_reranked, active_samples = _search_variant(
                    client, root, workspace, query, use_reranker=True, repeats=repeats,
                )
                candidates, embedding_candidate_source = _offline_embedding_candidates(
                    client, root, query, source,
                )
                offline_samples = []
                ranked = {
                    "success": False,
                    "error": "no_candidates" if not candidates else "reranker did not run",
                    "results": [],
                }
                embedding_ranked: list[dict] = []
                embedding_samples: list[dict] = []
                embedding_metrics = None
                candidate_texts = [str(item.get("text", "")) for item in candidates]
                for _ in range(repeats if candidates else 0):
                    started = time.perf_counter()
                    attempt_result = reranker.rerank(query, candidate_texts, top_k=len(candidates))
                    elapsed = (time.perf_counter() - started) * 1000
                    succeeded = attempt_result.get("success") is True
                    sample = {
                        "latency_ms": round(elapsed, 3),
                        "phase": ("cold" if not cold_inference_recorded else "warm") if succeeded else "rejected",
                        "success": succeeded,
                    }
                    offline_samples.append(sample)
                    offline_all_samples.append(sample)
                    if succeeded:
                        ranked = attempt_result
                    else:
                        ranked = attempt_result
                        break
                    cold_inference_recorded = True
                offline_metrics = offline_device_metrics(
                    offline_device, ranked, offline_samples, len(candidates),
                )
                if embedding_model is not None:
                    (embedding_ranked, embedding_samples, embedding_metrics,
                     embedding_cold_inference_recorded) = _benchmark_embeddings(
                        embedding_model, query, candidates, repeats=repeats,
                        requested_device=embedding_device,
                        cold_inference_recorded=embedding_cold_inference_recorded,
                    )
                rerank_ms = offline_metrics["latency"]["median_ms"]
                offline_reranker_available = ranked.get("success") is True
                offline_error = None if offline_reranker_available else ranked.get("error")
                offline_indices = _offline_reranker_indices(ranked, len(candidates))
                reordered = [candidates[index] for index in offline_indices] if offline_indices is not None else []
                rows.append({"case_id": case["id"], "language": case.get("language"),
                             "query": query, "expected_paths": expected_paths,
                             "baseline_rank": rank_of_paths(candidates, expected_paths),
                             "reranked_rank": rank_of_paths(reordered, expected_paths),
                             "active_hub_baseline_rank": _hub_result_rank(source, expected_paths),
                             "active_hub_reranker_rank": _hub_result_rank(active_reranked, expected_paths),
                             "baseline_rank_known_path_recall_at_8": _known_path_recall_at_k(
                                 [item.get("path") for item in candidates], expected_paths, k=8),
                             "reranked_rank_known_path_recall_at_8": _known_path_recall_at_k(
                                 [item.get("path") for item in reordered], expected_paths, k=8),
                             "active_hub_baseline_rank_known_path_recall_at_8": _known_path_recall_at_k(
                                 [item.get("path") for item in source.get("results", [])
                                  if isinstance(item, dict)] if isinstance(source.get("results"), list) else [],
                                 expected_paths, k=8),
                             "active_hub_reranker_rank_known_path_recall_at_8": _known_path_recall_at_k(
                                 [item.get("path") for item in active_reranked.get("results", [])
                                  if isinstance(item, dict)] if isinstance(active_reranked.get("results"), list) else [],
                                 expected_paths, k=8),
                             "active_hub_pair_eligible": _active_hub_pair_eligible(source, active_reranked),
                             "offline_reranker_pair_eligible": _offline_reranker_pair_eligible(
                                 ranked, candidates, offline_indices, requested_device=offline_device,
                             ),
                             "baseline_latency": latency_summary(baseline_samples),
                             "active_hub_latency": latency_summary(active_samples),
                             "baseline_samples": baseline_samples,
                             "active_hub_samples": active_samples,
                             "active_hub_reranked": active_reranked.get("reranked"),
                             "active_hub_degraded": active_reranked.get("degraded"),
                             "active_hub_fallbacks": active_reranked.get("fallbacks"),
                             "active_hub_cache": active_reranked.get("search_cache"),
                             "offline_rerank_metrics": offline_metrics,
                             "offline_rerank_samples": offline_samples,
                             "offline_rerank_median_ms": rerank_ms,
                             "offline_reranker_available": offline_reranker_available,
                              "offline_reranker_error": offline_error,
                              "offline_embedding_rank": rank_of_paths(embedding_ranked, expected_paths),
                              "offline_embedding_ranked_paths": [item.get("path") for item in embedding_ranked],
                              "offline_embedding_metrics": embedding_metrics,
                              "offline_embedding_samples": embedding_samples,
                              "offline_embedding_candidate_source": embedding_candidate_source,
                             "candidate_paths": [item.get("path") for item in candidates],
                             "reranked_paths": [item.get("path") for item in reordered],
                             "rag_degraded": source.get("degraded"), "rag_hybrid": source.get("hybrid")})
            for case in dataset["cases"]:
                if case.get("negative") is not True:
                    continue
                candidates, candidate_source = _offline_embedding_candidates(
                    client, root, case["query"], {},
                )
                negative_rows.append({
                    "case_id": case["id"],
                    "language": case.get("language"),
                    "candidate_source": candidate_source,
                    "candidate_count": len(candidates),
                    "candidate_false_positive": (
                        bool(candidates)
                        if candidate_source in {"lexical", "lexical_empty"}
                        else None
                    ),
                })
        finally:
            client.close()
        final_device = next((row["offline_rerank_metrics"]["actual_device"] for row in reversed(rows)
                             if row["offline_rerank_metrics"]["actual_device"]), None)
        successful_samples = [sample for sample in offline_all_samples if sample["success"]]
        total_successful_ms = sum(float(sample["latency_ms"]) for sample in successful_samples)
        total_candidate_items = sum(
            len(row["candidate_paths"]) * row["offline_rerank_metrics"]["successful_repeats"]
            for row in rows
        )
        device_fallback = (
            None if final_device is None else offline_device == "cuda"
            and not final_device.lower().startswith("cuda")
        )
        return {"scope": "active Hub search plus optional offline CPU/CUDA cross-encoder and local embedding model; CPU state isolated, CUDA admission shared; no downloads; labels not exhaustive",
                "model": config["models"]["reranker"], "device": offline_device, "max_length": 512,
                "requested_device": offline_device, "actual_device": final_device,
                "device_fallback_observed": device_fallback,
                "offline_latency": latency_summary(successful_samples),
                "offline_cold_latency_ms": next(
                    (sample["latency_ms"] for sample in successful_samples if sample["phase"] == "cold"), None
                ),
                "offline_warm_latency": latency_summary([
                    sample for sample in successful_samples if sample["phase"] == "warm"
                ]),
                "offline_successful_repeats": len(successful_samples),
                "offline_candidates_per_second": (
                    total_candidate_items * 1000 / total_successful_ms if total_successful_ms > 0 else None
                ),
                "peak_vram_mb": None,
                "peak_vram_measurement": "not captured outside the shared GPU admission lease",
                "offline_embedding_model": str(model_path) if model_path else None,
                "offline_embedding_device": embedding_device if model_path else None,
                "offline_embedding_memory": {
                    "peak_ram_mb": None,
                    "peak_vram_mb": None,
                    "measurement": "not captured",
                },
                "case_set": dataset.get("case_set"),
                "negative_cases_excluded": sum(case.get("negative") is True for case in dataset["cases"]),
                "negative_candidate_summary": negative_candidate_summary(negative_rows),
                "negative_candidate_cases": negative_rows,
                "offline_embedding_candidate_sources": {
                    candidate_source: sum(
                        row.get("offline_embedding_candidate_source") == candidate_source for row in rows
                    )
                    for candidate_source in sorted({
                        row.get("offline_embedding_candidate_source") for row in rows
                    })
                },
                "repeats": repeats, "metrics": {
                    "matched_reranking": _matched_reranking_metrics(rows),
                    "legacy_unmatched_metrics": ["baseline", "offline_reranked", "active_hub_reranker"],
                    "legacy_unmatched_recall_semantics": "first_relevant_hit_rate",
                    "baseline": rank_summary([row["baseline_rank"] for row in rows]),
                    "offline_reranked": rank_summary([
                        row["reranked_rank"] for row in rows if row["offline_reranker_available"]
                    ]),
                    "active_hub_reranker": rank_summary([row["active_hub_reranker_rank"] for row in rows]),
                    "offline_embeddings": offline_embedding_rank_summary(
                        rows, model_configured=model_path is not None,
                    ),
                }, "cases": rows}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--config", type=Path)
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--offline-device", choices=("cpu", "cuda"), default="cpu",
                        help="Device for the cross-encoder. CUDA requires absolute server.state_dir in --config to share Hub GPU admission.")
    parser.add_argument("--embedding-model-dir", type=Path,
                        help="Optional absolute local SentenceTransformers model directory; no downloads are allowed.")
    parser.add_argument("--embedding-device", choices=("cpu", "cuda"), default="cpu",
                        help="Device for the optional local embedding model; CUDA requires shared Hub state_dir.")
    parser.add_argument("--cases", type=Path,
                        help="Optional existing benchmark case file; labels remain source-anchor validated.")
    parser.add_argument("--offline-qualification-candidate", action="store_true",
                        help="Run paired semantic retrieval/reranker evaluation in temporary local state; requires --embedding-model-dir and performs no Hub requests or downloads.")
    parser.add_argument("--memory-budget-bytes", type=int,
                        help="Explicit per-host process peak working-set budget for the offline qualification candidate; never inferred from installed RAM.")
    args = parser.parse_args()
    config_path = args.config or args.root / "config.toml"
    if args.offline_qualification_candidate:
        if (args.offline_device != "cpu" or args.embedding_model_dir is None or args.embedding_device != "cpu"
                or type(args.memory_budget_bytes) is not int or args.memory_budget_bytes <= 0):
            parser.error("offline qualification candidate requires CPU reranking/embeddings, --embedding-model-dir, and a positive explicit --memory-budget-bytes")
        report = run_offline_qualification_candidate(
            args.root, case_file=args.cases, repeats=args.repeats,
            embedding_model_path=args.embedding_model_dir,
            memory_budget_bytes=args.memory_budget_bytes,
        )
    else:
        report = run(args.root, config_path, repeats=args.repeats,
                     offline_device=args.offline_device,
                     embedding_model_path=args.embedding_model_dir,
                     embedding_device=args.embedding_device,
                     case_file=args.cases)
    print(json.dumps(report, ensure_ascii=False, indent=2))
