"""Offline, labeled quality/latency benchmark for the configured local reranker.

Uses only already-cached model files; no model download or RAG candidate generation.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import statistics
import time
from typing import Any

from local_ai_hub.config import load_config
from local_ai_hub.reranker import Reranker


CASES: list[dict[str, Any]] = [
    {
        "query": "Local AI Hub installation",
        "candidates": [
            {"id": "search", "text": "Repository search supports lexical, RAG, and hybrid modes."},
            {"id": "index", "text": "Code-index SQLite budget controls storage and eviction."},
            {"id": "install", "text": "Install Local AI Hub with tools/hubctl.py generate --install, then restart the Hub."},
        ],
        "relevant_ids": ["install"],
    },
    {
        "query": "Jak nainstaluji Local AI Hub?",
        "candidates": [
            {"id": "update", "text": "Update Local AI Hub components and refresh installed agent instructions."},
            {"id": "search", "text": "Search source files by exact text, symbols, or semantic meaning."},
            {"id": "install", "text": "Install Local AI Hub with tools/hubctl.py generate --install, then restart the Hub."},
        ],
        "relevant_ids": ["install"],
    },
    {
        "query": "Jak omezit velikost code indexu?",
        "candidates": [
            {"id": "search", "text": "Search combines exact lexical matches with semantic candidates."},
            {"id": "mcp", "text": "MCP exposes repository tools and search modes to coding agents."},
            {"id": "index", "text": "Set code_index.max_index_bytes; cold unused index rows are evicted and SQLite pages reclaimed."},
        ],
        "relevant_ids": ["index"],
    },
    {
        "query": "Find source files by intent and exact keywords",
        "candidates": [
            {"id": "install", "text": "Install and update Local AI Hub agent configuration."},
            {"id": "index", "text": "Set a size budget for the SQLite code index."},
            {"id": "hybrid", "text": "Hybrid search fuses lexical and semantic candidates, deduplicates paths, and ranks agreement."},
        ],
        "relevant_ids": ["hybrid"],
    },
    {
        "query": "repo_search",
        "candidates": [
            {"id": "mcp", "text": "MCP schema for repo_search and search_mode."},
            {"id": "services", "text": "LocalAIServices.repo_search implements lexical, rag, and hybrid modes."},
            {"id": "docs", "text": "Documentation explains repository search behavior."},
        ],
        "relevant_ids": ["services", "mcp"],
    },
]


def validate_cases(cases: list[dict[str, Any]]) -> None:
    if not cases:
        raise ValueError("benchmark query set must not be empty")
    seen_queries: set[str] = set()
    for case in cases:
        query = case.get("query")
        candidates = case.get("candidates")
        relevant_ids = case.get("relevant_ids")
        if type(query) is not str or not query.strip() or query in seen_queries:
            raise ValueError("queries must be unique non-empty strings")
        seen_queries.add(query)
        if not isinstance(candidates, list) or not candidates:
            raise ValueError(f"{query!r}: candidates must be a non-empty list")
        ids = [item.get("id") for item in candidates if isinstance(item, dict)]
        if len(ids) != len(candidates) or any(type(value) is not str or not value for value in ids):
            raise ValueError(f"{query!r}: candidate ids and text are required")
        if len(set(ids)) != len(ids):
            raise ValueError(f"{query!r}: candidate ids must be unique")
        if any(type(item.get("text")) is not str or not item["text"] for item in candidates):
            raise ValueError(f"{query!r}: candidate text must be non-empty")
        if not isinstance(relevant_ids, list) or any(value not in ids for value in relevant_ids):
            raise ValueError(f"{query!r}: every relevant id must name a candidate")


def evaluate_ranking(ranked_ids: list[str], relevant_ids: list[str]) -> dict[str, Any]:
    ranked = list(dict.fromkeys(ranked_ids))
    relevant = set(relevant_ids)
    if not relevant:
        return {
            "recall_at_k": None,
            "precision_at_k": None,
            "reciprocal_rank": None,
            "ndcg_at_k": None,
        }
    found = relevant.intersection(ranked)
    first_rank = next((rank for rank, item in enumerate(ranked, 1) if item in relevant), None)
    dcg = sum(1.0 / math.log2(rank + 1) for rank, item in enumerate(ranked, 1) if item in relevant)
    ideal_count = min(len(relevant), len(ranked))
    idcg = sum(1.0 / math.log2(rank + 1) for rank in range(1, ideal_count + 1))
    return {
        "recall_at_k": len(found) / len(relevant),
        "precision_at_k": len(found) / len(ranked) if ranked else 0.0,
        "reciprocal_rank": 1.0 / first_rank if first_rank else 0.0,
        "ndcg_at_k": dcg / idcg if idcg else 0.0,
    }


def _percentile(values: list[float], percentile: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    return ordered[max(0, math.ceil(percentile * len(ordered)) - 1)]


def cache_state(result: dict[str, Any], document_count: int) -> str:
    """Distinguish fully warm hits from partial-cache calls that still infer."""
    if result.get("cache_enabled") is not True:
        return "bypassed"
    hits = result.get("cache_hits")
    computed = result.get("computed")
    if type(hits) is not int or type(computed) is not int:
        return "unknown"
    if hits == document_count and computed == 0:
        return "warm_hit"
    if hits > 0 and computed > 0:
        return "mixed_hit_and_inference"
    if hits > 0:
        return "partial_hit"
    return "inference_or_cold"


def _result_receipt(
    result: dict[str, Any], ids: list[str], expected_model: str,
) -> tuple[list[str] | None, dict[str, Any]]:
    """Project only complete scores and the identity returned by this exact call."""
    identity: dict[str, str | None] = {}
    for key in ("model", "backend", "device"):
        value = result.get(key)
        identity[key] = (
            value if type(value) is str and value and value == value.strip()
            and not any(ord(char) < 32 for char in value) else None
        )
    ranked: list[str] | None = None
    status = "failed"
    complete = False
    if result.get("success") is True:
        status = "invalid_scores"
        records = result.get("results")
        if type(records) is list and len(records) == len(ids):
            scores: list[tuple[int, float]] = []
            seen: set[int] = set()
            for item in records:
                if not isinstance(item, dict):
                    break
                index, score = item.get("index"), item.get("score")
                if (type(index) is not int or index < 0 or index >= len(ids) or index in seen
                        or type(score) not in (int, float)):
                    break
                try:
                    value = float(score)
                except (ValueError, OverflowError):
                    break
                if not math.isfinite(value):
                    break
                seen.add(index)
                scores.append((index, value))
            if len(scores) == len(ids):
                complete = True
                if identity["model"] is not None and identity["model"] != expected_model:
                    status = "model_mismatch"
                else:
                    # Preserve the existing stable descending order, including ties.
                    scores.sort(key=lambda item: -item[1])
                    ranked = [ids[index] for index, _ in scores]
                    status = "observed" if all(identity.values()) else "identity_unknown"
    hits, computed, cache_enabled = (
        result.get("cache_hits"), result.get("computed"), result.get("cache_enabled")
    )
    cache_complete = (
        type(hits) is int and type(computed) is int and type(cache_enabled) is bool
        and hits >= 0 and computed >= 0 and hits + computed == len(ids)
        and (cache_enabled or hits == 0)
    )
    return ranked, {
        "runtime_identity": identity,
        "runtime_identity_status": status,
        "score_inventory_complete": complete,
        "cache_accounting_complete": cache_complete,
    }


def _npu_evidence(rows: list[dict[str, Any]], requested_device: object) -> dict[str, Any]:
    """A final resident device is not evidence that every earlier call used NPU."""
    requested = requested_device.upper() if type(requested_device) is str else ""
    npu_requested = re.fullmatch(r"NPU(?:\.[0-9]+)?", requested) is not None
    attempts = [sample for row in rows for sample in (row["inference_sample"], *row["samples"])]

    def matches(sample: dict[str, Any]) -> bool:
        identity = sample["runtime_identity"]
        device = identity.get("device")
        actual = device.upper() if type(device) is str else ""
        return (sample["success"] and sample["runtime_identity_status"] == "observed"
                and identity.get("backend") == "openvino"
                and re.fullmatch(r"NPU(?:\.[0-9]+)?", actual) is not None
                and (requested == "NPU" or actual == requested))

    verified = sum(
        item["runtime_identity_status"] == "observed" and item["success"] for item in attempts
    )
    matches_count = sum(matches(item) for item in attempts) if npu_requested else None
    cache_accounting = sum(item["cache_accounting_complete"] for item in attempts)
    full_inference = sum(
        row["inference_sample"]["success"]
        and type(row["inference_sample"]["computed"]) is int
        and row["inference_sample"]["computed"] == len(row["baseline_order"])
        and type(row["inference_sample"]["cache_hits"]) is int
        and row["inference_sample"]["cache_hits"] == 0
        and row["inference_sample"]["cache_enabled"] is False
        for row in rows
    )
    return {
        "scope": "exact per-call reported route and score evidence; not native hardware qualification",
        "attempt_count": len(attempts),
        "observed_identity_count": verified,
        "complete_cache_accounting_attempt_count": cache_accounting,
        "requested_npu": npu_requested,
        "matching_requested_npu_attempt_count": matches_count,
        "full_uncached_inference_case_count": full_inference,
        "case_count": len(rows),
        "all_attempts_match_requested_npu": (
            bool(attempts) and matches_count == len(attempts) if npu_requested else None
        ),
        "complete_requested_npu_inference_witness": (
            bool(rows) and matches_count == len(attempts)
            and cache_accounting == len(attempts) and full_inference == len(rows)
            if npu_requested else None
        ),
    }


def run(*, repeats: int = 3, config_path: str | None = None) -> dict[str, Any]:
    if type(repeats) is not int or not 1 <= repeats <= 50:
        raise ValueError("repeats must be between 1 and 50")
    validate_cases(CASES)
    offline_vars = {key: os.environ.get(key) for key in ("HF_HUB_OFFLINE", "TRANSFORMERS_OFFLINE")}
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["TRANSFORMERS_OFFLINE"] = "1"
    reranker: Reranker | None = None
    try:
        config = load_config(config_path, probe_hardware=False)
        models = config.setdefault("models", {})
        models["allow_hf_downloads"] = False
        reranker = Reranker(config)
        model_loaded_at_start = reranker.is_loaded()
        rows: list[dict[str, Any]] = []
        for case in CASES:
            documents = [item["text"] for item in case["candidates"]]
            ids = [item["id"] for item in case["candidates"]]
            baseline = evaluate_ranking(ids, case["relevant_ids"])
            samples: list[dict[str, Any]] = []
            configured_cache = bool(getattr(reranker, "cache_enabled", True))
            try:
                reranker.cache_enabled = False
                inference_model_load_included = not reranker.is_loaded()
                inference_started = time.perf_counter()
                inference_result = reranker.rerank(
                    case["query"], documents, top_k=len(documents), priority=1
                )
                inference_ms = (time.perf_counter() - inference_started) * 1000
            finally:
                reranker.cache_enabled = configured_cache
            inference_result = inference_result if isinstance(inference_result, dict) else {}
            inference_ranked, inference_receipt = _result_receipt(
                inference_result, ids, reranker.model_name
            )
            latency_by_cache_state: dict[str, dict[str, Any]] = {}
            for _ in range(repeats):
                model_load_included = not reranker.is_loaded()
                started = time.perf_counter()
                result = reranker.rerank(case["query"], documents, top_k=len(documents), priority=1)
                elapsed_ms = (time.perf_counter() - started) * 1000
                result = result if isinstance(result, dict) else {}
                cache_hits = result.get("cache_hits")
                computed = result.get("computed")
                sample_ranked, sample_receipt = _result_receipt(
                    result, ids, reranker.model_name
                )
                st = cache_state(result, len(documents))
                samples.append({
                    "latency_ms": round(elapsed_ms, 3),
                    "cache_state": st,
                    "cache_hits": cache_hits,
                    "computed": computed,
                    "cache_enabled": result.get("cache_enabled"),
                    "model_load_included": model_load_included,
                    "success": sample_ranked is not None,
                    "ranked_order": sample_ranked or [],
                    **sample_receipt,
                })
                group = latency_by_cache_state.setdefault(st, {"latencies_ms": [], "sample_count": 0})
                group["latencies_ms"].append(round(elapsed_ms, 3))
                group["sample_count"] += 1
            for group in latency_by_cache_state.values():
                latencies = group.pop("latencies_ms", [])
                group["median_ms"] = round(statistics.median(latencies), 3) if latencies else None
                group["p95_ms"] = round(_percentile(latencies, 0.95), 3) if latencies else None
            rows.append({
                "query": case["query"],
                "relevant_ids": case["relevant_ids"],
                "baseline_order": ids,
                "baseline": baseline,
                "reranked_order": inference_ranked,
                "reranked": evaluate_ranking(inference_ranked, case["relevant_ids"]) if inference_ranked is not None else None,
                "latency_by_cache_state": latency_by_cache_state,
                "inference_sample": {
                    "latency_ms": round(inference_ms, 3),
                    "cache_state": "bypassed_for_inference",
                    "model_load_included": inference_model_load_included,
                    "success": inference_ranked is not None,
                    "computed": inference_result.get("computed"),
                    "cache_hits": inference_result.get("cache_hits"),
                    "cache_enabled": inference_result.get("cache_enabled"),
                    **inference_receipt,
                    **({"error": inference_result["error"]} if "error" in inference_result else {}),
                },
                "reranker_success": (
                    inference_ranked is not None
                    and all(item["success"] for item in samples)
                ),
                "samples": samples,
                "median_ms": statistics.median(item["latency_ms"] for item in samples),
                "p95_ms": _percentile([item["latency_ms"] for item in samples], 0.95),
            })
        return {
            "scope": "synthetic manually labeled reranker candidates; no candidate generation or HTTP/MCP",
            "hardware_profile": config.get("hardware", {}).get("profile"),
            "model": reranker.model_name,
            "reranker_enabled": reranker.is_enabled(),
            "requested_device": reranker.device,
            "active_backend": reranker.active_backend,
            "active_device": reranker.active_device,
            "npu_runtime_evidence": _npu_evidence(rows, reranker.device),
            "model_loaded_at_start": model_loaded_at_start,
            "model_downloads_allowed": False,
            "repeats": repeats,
            "cases": rows,
        }
    finally:
        if reranker is not None and reranker.is_loaded():
            reranker.release()
        for key, value in offline_vars.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--config")
    args = parser.parse_args()
    try:
        print(json.dumps(run(repeats=args.repeats, config_path=args.config), ensure_ascii=False, indent=2))
    except Exception as exc:
        print(json.dumps({"success": False, "error": type(exc).__name__, "message": str(exc)}, ensure_ascii=False))
        raise SystemExit(1)


if __name__ == "__main__":
    main()
