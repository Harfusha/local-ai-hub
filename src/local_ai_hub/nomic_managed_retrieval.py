"""Explicit ADC Nomic CUDA retrieval boundary; declaration alone is never authority."""
from __future__ import annotations

import math
from typing import Any

from .nomic_contract import NOMIC_V2_MOE_MODEL, nomic_input_protocol_id
from .nomic_managed_preset import NOMIC_Q5_SHA256
from .nomic_retrieval_config import (
    nomic_cuda_retrieval_declared, nomic_cuda_retrieval_space_id,
    nomic_cuda_runtime_fingerprint,
)


def nomic_managed_retrieval_requested(config: dict[str, Any]) -> bool:
    # Explicit selection remains authoritative even if mutable selectors drift.
    # A malformed declaration is pending, not permission for another route.
    try:
        return nomic_cuda_retrieval_declared(config)
    except (AttributeError, KeyError, TypeError, ValueError):
        return True


def qualified_nomic_retrieval_route(config: dict[str, Any], *, operation: str,
                                    language: str | None = None) -> dict[str, Any] | None:
    """Reuse the actual reviewed held-out/live host evidence resolver, not a new bool."""
    if operation not in {"query", "document"}:
        return None
    language = language.strip().casefold() if isinstance(language, str) and language.strip() else "und"
    try:
        if not nomic_cuda_retrieval_declared(config):
            return None
        features = config.get("features", {})
        if (not isinstance(features, dict) or features.get("rag", True) is False
                or features.get("local_models", True) is False):
            return None
        space = nomic_cuda_retrieval_space_id(config)
        from .model_capability_matrix import (
            EMBEDDING_RETRIEVAL_PURPOSES, _embedding_retrieval_cell, load_capability_evidence,
        )
        evidence = load_capability_evidence(config)
        cell = _embedding_retrieval_cell(
            config, evidence.get("embedding_retrieval_qualifications", ()),
            evidence.get("embedding_retrieval_host_results", ()))
        if cell.get("state") != "green":
            return None
        fingerprint = nomic_cuda_runtime_fingerprint()
        matching = {}
        for role, purpose in EMBEDDING_RETRIEVAL_PURPOSES.items():
            rows = [row for row in cell.get("routes", ()) if
                    row.get("purpose") == purpose and row.get("language") == language
                    and row.get("model") == NOMIC_V2_MOE_MODEL
                    and row.get("model_digest") == NOMIC_Q5_SHA256
                    and row.get("backend") == "llama_cpp" and row.get("device") == "cuda:0"
                    and row.get("runtime_fingerprint") == fingerprint]
            if len(rows) != 1:
                return None
            matching[role] = rows[0]
        if matching["query"]["host_fingerprint"] != matching["document"]["host_fingerprint"]:
            return None
        return {"operation": operation, "language": language, "model": NOMIC_V2_MOE_MODEL,
                "backend": "llama_cpp", "device": "cuda:0", "model_digest": NOMIC_Q5_SHA256,
                "runtime_fingerprint": fingerprint, "embedding_space_id": space,
                "qualification_id": matching[operation]["receipt_id"],
                "paired_qualification_id": matching["document" if operation == "query" else "query"]["receipt_id"],
                "host_fingerprint": matching[operation]["host_fingerprint"]}
    except (AttributeError, KeyError, TypeError, ValueError, OSError, RuntimeError):
        return None


def production_embedding_result(route: dict[str, Any], receipt: dict[str, Any],
                                vectors: list[list[float]]) -> dict[str, Any]:
    """Project actual validated native vectors only; called inside the owned session.

    The shared executor rechecks qualification, owner and terminal cleanup before
    exposing this draft. Native process/lease identities remain private.
    """
    from .nomic_managed_owner import NOMIC_CUDA_ENGINE_SHA256, NOMIC_CUDA_BUILD, NOMIC_OWNED_EXECUTION_PROTOCOL
    if (receipt.get("model") != NOMIC_V2_MOE_MODEL
            or receipt.get("model_digest") != NOMIC_Q5_SHA256
            or receipt.get("engine_sha256") != NOMIC_CUDA_ENGINE_SHA256
            or receipt.get("device") != "CUDA0"
            or NOMIC_CUDA_BUILD not in str(receipt.get("build_info", ""))
            or receipt.get("embedding_execution_protocol") != NOMIC_OWNED_EXECUTION_PROTOCOL
            or receipt.get("embedding_input_protocol") != nomic_input_protocol_id(256)
            or receipt.get("embedding_dimension") != 256
            or receipt.get("embedding_normalized") is not True
            or route.get("model_digest") != NOMIC_Q5_SHA256
            or route.get("runtime_fingerprint") != nomic_cuda_runtime_fingerprint()
            or not vectors or any(type(row) is not list or len(row) != 256
                or any(type(value) not in (int, float) or not math.isfinite(value) for value in row)
                or abs(math.fsum(value * value for value in row) - 1.0) > 1e-5 for row in vectors)):
        raise ValueError("Nomic retrieval vector identity mismatch")
    return {"success": True, "model": NOMIC_V2_MOE_MODEL, "backend": "llama_cpp",
            "device": "cuda:0", "model_digest": NOMIC_Q5_SHA256,
            "embedding_input_protocol": nomic_input_protocol_id(256),
            "embedding_dimension": 256, "normalized": True, "degraded": False,
            "runtime_fingerprint": route["runtime_fingerprint"],
            "embedding_space_id": route["embedding_space_id"],
            "qualification_id": route["qualification_id"],
            "paired_qualification_id": route["paired_qualification_id"],
            "host_fingerprint": route["host_fingerprint"],
            "embeddings": vectors, "computed": len(vectors), "cache_hits": 0}


def run_nomic_managed_retrieval(embedder: Any, texts: list[str], *, query: bool,
                                priority: int, wait_timeout_seconds: float,
                                cancel_event: Any, language: str | None,
                                document_splitter: Any = None) -> dict[str, Any]:
    """Enter the same exact native owner lifecycle under a separately qualified route."""
    from .nomic_candidate_execution import _run_owned_nomic, native_nomic_candidate_required
    if type(query) is not bool:
        return native_nomic_candidate_required()
    route = qualified_nomic_retrieval_route(embedder.config,
                operation="query" if query else "document", language=language)
    if route is None:
        return {"success": False, "error_code": "nomic_retrieval_qualification_unavailable",
                "operation_not_started": True, "request_not_sent": True,
                "terminal": True, "retryable": False}
    result = _run_owned_nomic(embedder, texts, expected_model_digest=NOMIC_Q5_SHA256,
                expected_backend="llama_cpp", expected_device="cuda:0", query=query,
                priority=priority, wait_timeout_seconds=wait_timeout_seconds, cancel_event=cancel_event,
                language=route["language"], retrieval_route=route, document_splitter=document_splitter)
    if result.get("success") is not True:
        result = dict(result)
        result.pop("candidate_only", None)
        result.pop("production_authorized", None)
        result.pop("embeddings", None)
        result.pop("chunks", None)
    return result
