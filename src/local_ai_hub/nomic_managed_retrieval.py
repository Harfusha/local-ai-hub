"""Explicit ADC Nomic CUDA retrieval boundary; declaration alone is never authority."""
from __future__ import annotations

import math
from typing import Any

from .nomic_contract import NOMIC_V2_MOE_MODEL, nomic_input_protocol_id
from .nomic_managed_preset import NOMIC_Q5_SHA256
from .nomic_retrieval_config import (
    declared_nomic_device, nomic_cpu_operator_unqualified,
    nomic_cpu_owner_config, nomic_cpu_retrieval_declared, nomic_cpu_retrieval_space_id,
    nomic_cuda_owner_config, nomic_cuda_retrieval_declared, nomic_cuda_retrieval_space_id,
    nomic_cuda_runtime_fingerprint,
    parse_nomic_cpu_runtime_receipt,
)


def nomic_managed_retrieval_requested(config: dict[str, Any]) -> bool:
    # Explicit selection remains authoritative even if mutable selectors drift.
    # A malformed declaration is pending, not permission for another route.
    try:
        return nomic_cuda_retrieval_declared(config) or nomic_cpu_retrieval_declared(config)
    except (AttributeError, KeyError, TypeError, ValueError):
        return True


def _reviewed_pair_matches(evidence: dict[str, Any], query_id: str, document_id: str) -> bool:
    """Bind the two admitted purposes to unambiguous records from one evaluation dataset."""
    if not query_id or not document_id or query_id == document_id:
        return False
    rows = evidence.get("embedding_retrieval_qualifications", ())
    query = [row for row in rows if isinstance(row, dict) and row.get("receipt_id") == query_id]
    document = [row for row in rows if isinstance(row, dict) and row.get("receipt_id") == document_id]
    if len(query) != 1 or len(document) != 1:
        return False
    # The matrix has already verified the dataset hash and its host measurement.
    return (query[0]["dataset_hash"] == document[0]["dataset_hash"]
            and query[0].get("paired_qualification_id", document_id) == document_id
            and document[0].get("paired_qualification_id", query_id) == query_id)


def configured_nomic_retrieval_route(config: dict[str, Any], *, operation: str,
                                     language: str | None = None) -> dict[str, Any] | None:
    """Resolve an explicitly configured production route without quality receipts.

    This describes the declared backend and pinned artifact only. The caller still
    has to establish owner identity, runtime readiness, resource admission and
    successful execution before using the route.
    """
    if operation not in {"query", "document"}:
        return None
    language = language.strip().casefold() if isinstance(language, str) and language.strip() else "und"
    try:
        if declared_nomic_device(config) != "cuda:0":
            return None
        features = config.get("features", {})
        if (type(features) is not dict or features.get("rag", True) is not True
                or features.get("local_models", True) is not True):
            return None
        models = config.get("models")
        if type(models) is not dict or models.get("embedding") != NOMIC_V2_MOE_MODEL:
            return None

        # Reuse the production owner's complete declaration validator. It checks
        # the canonical loopback URL and port, state directory, CUDA0 selector,
        # no-download policy, exact filename and SHA, and managed preset contract.
        owner_config = nomic_cuda_owner_config(config)
        owner_models = owner_config.get("llama_cpp", {}).get("models", {})
        owner_entry = owner_models.get(NOMIC_V2_MOE_MODEL) if type(owner_models) is dict else None
        if (type(owner_entry) is not dict or owner_entry.get("served_model") != NOMIC_V2_MOE_MODEL
                or owner_entry.get("model_sha256") != NOMIC_Q5_SHA256):
            return None
        return {
            "operation": operation,
            "language": language,
            "model": NOMIC_V2_MOE_MODEL,
            "backend": "llama_cpp",
            "device": "cuda:0",
            "model_digest": NOMIC_Q5_SHA256,
            # This identifies the configured native runtime contract. It does
            # not establish that the provider is installed, loaded or ready.
            "runtime_fingerprint": nomic_cuda_runtime_fingerprint(),
            "embedding_space_id": nomic_cuda_retrieval_space_id(config),
        }
    except (AttributeError, KeyError, TypeError, ValueError, OSError, RuntimeError):
        return None


def active_nomic_retrieval_route(config: dict[str, Any], *, operation: str,
                                 language: str | None = None) -> dict[str, Any] | None:
    """Resolve configured CUDA production or the separately declared CPU route."""
    try:
        device = declared_nomic_device(config)
    except (AttributeError, KeyError, TypeError, ValueError):
        return None
    if device == "cuda:0":
        return configured_nomic_retrieval_route(config, operation=operation, language=language)
    if device == "cpu" and nomic_cpu_operator_unqualified(config):
        return operator_selected_nomic_cpu_retrieval_route(
            config, operation=operation, language=language)
    # The default CPU declaration still uses its paired held-out/runtime receipt contract.
    return qualified_nomic_retrieval_route(config, operation=operation, language=language)


def operator_selected_nomic_cpu_retrieval_route(config: dict[str, Any], *, operation: str,
                                                  language: str | None = None) -> dict[str, Any] | None:
    """Admit explicit local use without representing it as quality-qualified."""
    if operation not in {"query", "document"} or not nomic_cpu_operator_unqualified(config):
        return None
    try:
        owner_config = nomic_cpu_owner_config(config)
        section = owner_config["nomic_cpu_retrieval"]
        from .nomic_managed_owner import observe_nomic_cpu_runtime
        runtime = observe_nomic_cpu_runtime(owner_config)
        if (runtime is None or runtime["runtime_fingerprint"] != section["runtime_fingerprint"]
                or runtime["cpu_capabilities_sha256"] != section["cpu_capabilities_sha256"]):
            return None
        language = language.strip().casefold() if isinstance(language, str) and language.strip() else "und"
        return {"operation": operation, "language": language, "model": NOMIC_V2_MOE_MODEL,
                "backend": "llama_cpp", "device": "cpu", "model_digest": NOMIC_Q5_SHA256,
                "runtime_fingerprint": runtime["runtime_fingerprint"],
                "embedding_space_id": nomic_cpu_retrieval_space_id(owner_config),
                "cpu_capabilities_sha256": runtime["cpu_capabilities_sha256"],
                "cpu_runtime_receipt_id": runtime["receipt_id"],
                "cpu_owner_pid": runtime["owner_pid"],
                "cpu_process_generation": runtime["process_generation"],
                "cpu_launch_receipt_id": runtime["launch_receipt_id"],
                "cpu_runtime_manifest_sha256": runtime["runtime_manifest_sha256"],
                "quality_state": "unqualified", "operator_selected": True,
                "automatic_promotion": False, "held_out_confirmed": False}
    except (AttributeError, KeyError, TypeError, ValueError, OSError, RuntimeError):
        return None


def qualified_nomic_retrieval_route(config: dict[str, Any], *, operation: str,
                                    language: str | None = None) -> dict[str, Any] | None:
    """Reuse the actual reviewed held-out/live host evidence resolver, not a new bool."""
    if operation not in {"query", "document"}:
        return None
    try:
        if declared_nomic_device(config) == "cpu":
            return qualified_nomic_cpu_retrieval_route(config, operation=operation, language=language)
    except (AttributeError, KeyError, TypeError, ValueError):
        return None
    language = language.strip().casefold() if isinstance(language, str) and language.strip() else "und"
    try:
        if not nomic_cuda_retrieval_declared(config):
            return None
        features = config.get("features", {})
        if (not isinstance(features, dict) or features.get("rag", True) is not True
                or features.get("local_models", True) is not True):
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
        if (matching["query"]["host_fingerprint"] != matching["document"]["host_fingerprint"]
                or not _reviewed_pair_matches(evidence, matching["query"]["receipt_id"],
                                              matching["document"]["receipt_id"])):
            return None
        return {"operation": operation, "language": language, "model": NOMIC_V2_MOE_MODEL,
                "backend": "llama_cpp", "device": "cuda:0", "model_digest": NOMIC_Q5_SHA256,
                "runtime_fingerprint": fingerprint, "embedding_space_id": space,
                "qualification_id": matching[operation]["receipt_id"],
                "paired_qualification_id": matching["document" if operation == "query" else "query"]["receipt_id"],
                "host_fingerprint": matching[operation]["host_fingerprint"]}
    except (AttributeError, KeyError, TypeError, ValueError, OSError, RuntimeError):
        return None


def qualified_nomic_cpu_retrieval_route(config: dict[str, Any], *, operation: str,
                                        language: str | None = None) -> dict[str, Any] | None:
    """CPU route requires one typed runtime/lease/cleanup receipt and paired current qualifications."""
    if operation not in {"query", "document"}:
        return None
    language = language.strip().casefold() if isinstance(language, str) and language.strip() else "und"
    try:
        features = config.get("features", {})
        if (not isinstance(features, dict) or features.get("rag", True) is not True
                or features.get("local_models", True) is not True
                or not nomic_cpu_retrieval_declared(config) or nomic_cuda_retrieval_declared(config)):
            return None
        from .nomic_retrieval_config import nomic_cpu_owner_config
        nomic_cpu_owner_config(config)
        from .model_capability_matrix import (
            EMBEDDING_RETRIEVAL_PURPOSES, _embedding_retrieval_cell, load_capability_evidence,
        )
        evidence = load_capability_evidence(config)
        cell = _embedding_retrieval_cell(
            config, evidence.get("embedding_retrieval_qualifications", ()),
            evidence.get("embedding_retrieval_host_results", ()),
            portable_cpu_capabilities_sha256=config["nomic_cpu_retrieval"]["cpu_capabilities_sha256"])
        if cell.get("state") != "green":
            return None
        section = config["nomic_cpu_retrieval"]
        qpurpose, dpurpose = EMBEDDING_RETRIEVAL_PURPOSES["query"], EMBEDDING_RETRIEVAL_PURPOSES["document"]
        qual_rows = [row for row in evidence.get("embedding_retrieval_qualifications", ())
                     if isinstance(row, dict) and row.get("model") == NOMIC_V2_MOE_MODEL
                     and row.get("model_digest") == NOMIC_Q5_SHA256 and row.get("backend") == "llama_cpp"
                     and row.get("device") == "cpu" and row.get("language") == language
                     and row.get("runtime_fingerprint") == section["runtime_fingerprint"]
                     and row.get("cpu_capabilities_sha256") == section["cpu_capabilities_sha256"]]
        by_purpose = {purpose: [row for row in qual_rows if row.get("purpose") == purpose]
                      for purpose in (qpurpose, dpurpose)}
        if any(len(by_purpose[purpose]) != 1 for purpose in (qpurpose, dpurpose)):
            return None
        query_row, document_row = by_purpose[qpurpose][0], by_purpose[dpurpose][0]
        if not _reviewed_pair_matches(evidence, query_row["receipt_id"], document_row["receipt_id"]):
            return None
        runtime = parse_nomic_cpu_runtime_receipt(query_row.get("nomic_cpu_runtime_receipt"))
        if (document_row.get("nomic_cpu_runtime_receipt") != query_row.get("nomic_cpu_runtime_receipt")
                or query_row.get("nomic_cpu_runtime_receipt_id") != runtime.receipt_id
                or document_row.get("nomic_cpu_runtime_receipt_id") != runtime.receipt_id
                or query_row.get("cleanup_receipt_id") != runtime.cleanup_receipt_id
                or document_row.get("cleanup_receipt_id") != runtime.cleanup_receipt_id
                or query_row.get("capacity_lease_receipt_id") != runtime.capacity_lease_receipt_id
                or document_row.get("capacity_lease_receipt_id") != runtime.capacity_lease_receipt_id
                or query_row.get("owner_pid") != runtime.owner_pid
                or document_row.get("owner_pid") != runtime.owner_pid
                or query_row.get("process_generation") != runtime.process_generation
                or document_row.get("process_generation") != runtime.process_generation
                or query_row.get("launch_receipt_id") != runtime.launch_receipt_id
                or document_row.get("launch_receipt_id") != runtime.launch_receipt_id
                or query_row.get("runtime_manifest_sha256") != runtime.runtime_manifest_sha256
                or document_row.get("runtime_manifest_sha256") != runtime.runtime_manifest_sha256
                or runtime.cpu_capabilities_sha256 != section["cpu_capabilities_sha256"]
                or query_row.get("paired_qualification_id") != document_row.get("receipt_id")
                or document_row.get("paired_qualification_id") != query_row.get("receipt_id")
                or runtime.runtime_fingerprint != section["runtime_fingerprint"]):
            return None
        routes = [route for route in cell.get("routes", ()) if route.get("language") == language
                  and route.get("backend") == "llama_cpp" and route.get("device") == "cpu"
                  and route.get("runtime_fingerprint") == runtime.runtime_fingerprint
                  and route.get("receipt_id") in {query_row.get("receipt_id"), document_row.get("receipt_id")}]
        if len(routes) != 2 or {row.get("receipt_id") for row in routes} != {
                query_row.get("receipt_id"), document_row.get("receipt_id")}:
            return None
        live_hosts = {row.get("host_fingerprint") for row in routes}
        if (len(live_hosts) != 1 or runtime.host_fingerprint not in live_hosts
                or any(row.get("cpu_capabilities_sha256") != section["cpu_capabilities_sha256"]
                       for row in routes)):
            return None
        selected = query_row if operation == "query" else document_row
        paired = document_row if operation == "query" else query_row
        space = nomic_cpu_retrieval_space_id(config)
        return {"operation": operation, "language": language, "model": NOMIC_V2_MOE_MODEL,
                "backend": "llama_cpp", "device": "cpu", "model_digest": NOMIC_Q5_SHA256,
                "runtime_fingerprint": runtime.runtime_fingerprint, "embedding_space_id": space,
                "qualification_id": selected["receipt_id"], "paired_qualification_id": paired["receipt_id"],
                "host_fingerprint": runtime.host_fingerprint,
                "cpu_capabilities_sha256": runtime.cpu_capabilities_sha256,
                "cpu_runtime_receipt_id": runtime.receipt_id,
                "cpu_owner_pid": runtime.owner_pid,
                "cpu_process_generation": runtime.process_generation,
                "cpu_launch_receipt_id": runtime.launch_receipt_id,
                "cpu_runtime_manifest_sha256": runtime.runtime_manifest_sha256,
                "cpu_capacity_lease_receipt_id": runtime.capacity_lease_receipt_id,
                "cpu_cleanup_receipt_id": runtime.cleanup_receipt_id}
    except (AttributeError, KeyError, TypeError, ValueError, OSError, RuntimeError):
        return None


def production_embedding_result(route: dict[str, Any], receipt: dict[str, Any],
                                vectors: list[list[float]]) -> dict[str, Any]:
    """Project actual validated native vectors only; called inside the owned session.

    The shared executor rechecks qualification, owner and terminal cleanup before
    exposing this draft. Native process/lease identities remain private.
    """
    if route.get("backend") == "llama_cpp" and route.get("device") == "cpu":
        runtime = parse_nomic_cpu_runtime_receipt(receipt.get("nomic_cpu_runtime_receipt"))
        if route.get("quality_state") == "unqualified":
            if (route.get("operator_selected") is not True
                    or route.get("automatic_promotion") is not False
                    or route.get("held_out_confirmed") is not False
                    or runtime.runtime_fingerprint != route.get("runtime_fingerprint")
                    or runtime.cpu_capabilities_sha256 != route.get("cpu_capabilities_sha256")
                    or route.get("model_digest") != NOMIC_Q5_SHA256
                    or not vectors or any(type(row) is not list or len(row) != 256
                        or any(type(value) not in (int, float) or not math.isfinite(value) for value in row)
                        or abs(math.fsum(value * value for value in row) - 1.0) > 1e-5 for row in vectors)):
                raise ValueError("Nomic CPU operator-selected vector identity mismatch")
            return {"success": True, "model": NOMIC_V2_MOE_MODEL, "backend": "llama_cpp",
                    "device": "cpu", "model_digest": NOMIC_Q5_SHA256,
                    "embedding_input_protocol": nomic_input_protocol_id(256),
                    "embedding_dimension": 256, "normalized": True, "degraded": False,
                    "cleanup_confirmed": True, "runtime_fingerprint": route["runtime_fingerprint"],
                    "embedding_space_id": route["embedding_space_id"],
                    "cpu_runtime_receipt_id": runtime.receipt_id,
                    "quality_state": "unqualified", "operator_selected": True,
                    "automatic_promotion": False, "held_out_confirmed": False,
                    "embeddings": vectors, "computed": len(vectors), "cache_hits": 0}
        if (runtime.runtime_fingerprint != route.get("runtime_fingerprint")
                or runtime.cpu_capabilities_sha256 != route.get("cpu_capabilities_sha256")
                or route.get("model_digest") != NOMIC_Q5_SHA256
                or not route.get("qualification_id") or not route.get("paired_qualification_id")
                or not vectors or any(type(row) is not list or len(row) != 256
                    or any(type(value) not in (int, float) or not math.isfinite(value) for value in row)
                    or abs(math.fsum(value * value for value in row) - 1.0) > 1e-5 for row in vectors)):
            raise ValueError("Nomic CPU retrieval vector identity mismatch")
        return {"success": True, "model": NOMIC_V2_MOE_MODEL, "backend": "llama_cpp",
                "device": "cpu", "model_digest": NOMIC_Q5_SHA256,
                "embedding_input_protocol": nomic_input_protocol_id(256),
                "embedding_dimension": 256, "normalized": True, "degraded": False,
                "cleanup_confirmed": True,
                "runtime_fingerprint": route["runtime_fingerprint"],
                "embedding_space_id": route["embedding_space_id"],
                "qualification_id": route["qualification_id"],
                "paired_qualification_id": route["paired_qualification_id"],
                "host_fingerprint": runtime.host_fingerprint,
                "qualification_host_fingerprint": route["host_fingerprint"],
                "cpu_capabilities_sha256": runtime.cpu_capabilities_sha256,
                "cpu_runtime_receipt_id": runtime.receipt_id,
                "cpu_owner_pid": runtime.owner_pid,
                "cpu_process_generation": runtime.process_generation,
                "cpu_launch_receipt_id": runtime.launch_receipt_id,
                "cpu_capacity_lease_receipt_id": runtime.capacity_lease_receipt_id,
                "cpu_cleanup_receipt_id": runtime.cleanup_receipt_id,
                "cpu_runtime_manifest_sha256": runtime.runtime_manifest_sha256,
                "embeddings": vectors, "computed": len(vectors), "cache_hits": 0}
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
            or route.get("model") != NOMIC_V2_MOE_MODEL
            or route.get("backend") != "llama_cpp"
            or route.get("device") != "cuda:0"
            or route.get("model_digest") != NOMIC_Q5_SHA256
            or route.get("runtime_fingerprint") != nomic_cuda_runtime_fingerprint()
            or type(route.get("embedding_space_id")) is not str or not route["embedding_space_id"]
            or not vectors or any(type(row) is not list or len(row) != 256
                or any(type(value) not in (int, float) or not math.isfinite(value) for value in row)
                or abs(math.fsum(value * value for value in row) - 1.0) > 1e-5 for row in vectors)):
        raise ValueError("Nomic retrieval vector identity mismatch")
    result = {"success": True, "model": NOMIC_V2_MOE_MODEL, "backend": "llama_cpp",
              "device": "cuda:0", "model_digest": NOMIC_Q5_SHA256,
              "embedding_input_protocol": nomic_input_protocol_id(256),
              "embedding_dimension": 256, "normalized": True, "degraded": False,
              "runtime_fingerprint": route["runtime_fingerprint"],
              "embedding_space_id": route["embedding_space_id"],
              "embeddings": vectors, "computed": len(vectors), "cache_hits": 0}
    qualification_id = route.get("qualification_id")
    paired_qualification_id = route.get("paired_qualification_id")
    if qualification_id is not None or paired_qualification_id is not None:
        if (type(qualification_id) is not str or not qualification_id
                or type(paired_qualification_id) is not str or not paired_qualification_id
                or qualification_id == paired_qualification_id):
            raise ValueError("Nomic retrieval qualification pair is incomplete")
        result["qualification_id"] = qualification_id
        result["paired_qualification_id"] = paired_qualification_id
        host_fingerprint = route.get("host_fingerprint")
        if type(host_fingerprint) is str and host_fingerprint:
            result["host_fingerprint"] = host_fingerprint
    return result


def run_nomic_managed_retrieval(embedder: Any, texts: list[str], *, query: bool,
                                priority: int, wait_timeout_seconds: float,
                                cancel_event: Any, language: str | None,
                                document_splitter: Any = None) -> dict[str, Any]:
    """Enter the exact native owner lifecycle for an explicitly configured route."""
    from .nomic_candidate_execution import _run_owned_nomic, native_nomic_candidate_required
    if type(query) is not bool:
        return native_nomic_candidate_required()
    route = active_nomic_retrieval_route(embedder.config,
                operation="query" if query else "document", language=language)
    if route is None:
        return {"success": False, "error_code": "nomic_embedding_route_unavailable",
                "operation_not_started": True, "request_not_sent": True,
                "terminal": True, "retryable": False}
    result = _run_owned_nomic(embedder, texts, expected_model_digest=NOMIC_Q5_SHA256,
                expected_backend="llama_cpp", expected_device=route["device"], query=query,
                priority=priority, wait_timeout_seconds=wait_timeout_seconds, cancel_event=cancel_event,
                language=route["language"], retrieval_route=route, document_splitter=document_splitter)
    if type(result) is not dict:
        return {"success": False, "error_code": "nomic_runtime_result_unavailable",
                "operation_not_started": True, "request_not_sent": True,
                "terminal": True, "retryable": False, "production_authorized": False}
    if result.get("success") is not True:
        result = dict(result)
        result.pop("candidate_only", None)
        result.pop("production_authorized", None)
        result.pop("embeddings", None)
        result.pop("chunks", None)
    return result
