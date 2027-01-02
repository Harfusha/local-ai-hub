"""Explicit runtime-only Nomic candidate. Never an ordinary RAG/cache route."""
from __future__ import annotations

import hashlib
import math
import os
import re
import secrets
import threading
import time
from typing import Any

from .nomic_contract import NOMIC_V2_MOE_MODEL, is_nomic_v2_moe_model
from .nomic_managed_preset import (
    NOMIC_Q5_FILENAME, NOMIC_Q5_SHA256, NOMIC_HTTP_BATCH_SIZE, NOMIC_CPU_HTTP_BATCH_SIZE,
    managed_nomic_preset, nomic_tokenize_payload, validate_managed_nomic_space,
)


# Match the existing local admin budget for a whole-index callback only.
_SHADOW_TIMEOUT_SECONDS = 300


def native_nomic_requested(backend: Any, model: Any) -> bool:
    return (type(backend) is str and backend.strip().casefold() in {"llama_cpp", "gguf"}
            and isinstance(model, str) and is_nomic_v2_moe_model(model))


def native_nomic_candidate_required() -> dict[str, Any]:
    return {"success": False, "error_code": "nomic_native_runtime_candidate_only",
            "error": "Native Nomic requires an explicitly qualified owned runtime candidate; ordinary retrieval is not active.",
            "candidate_only": True, "production_authorized": False, "fallback": False,
            "operation_not_started": True, "request_not_sent": True, "terminal": True, "retryable": False}


def _rejection(code: str, *, unknown: bool = False) -> dict[str, Any]:
    result = {"success": False, "error_code": code, "terminal": not unknown, "retryable": False,
              "candidate_only": True, "production_authorized": False}
    if unknown:
        result.update(outcome_unknown=True, cleanup_unconfirmed=True)
    else:
        result.update(operation_not_started=True, request_not_sent=True)
    return result


_NOMIC_FAILURE_STAGES = frozenset({
    "reservation_claim", "reservation_keepalive", "owner_initialization",
    "owned_session_entry", "receipt_validation", "route_validation",
    "document_split", "embedding_dispatch", "vector_validation",
})


def _runtime_failure(error: BaseException, stage: str, *, measured: bool) -> dict[str, Any]:
    """Return bounded failure diagnostics without exposing exception messages."""
    result = _rejection("nomic_candidate_measurement_unconfirmed" if measured
                        else "nomic_candidate_runtime_failed")
    result["failure_stage"] = (stage if type(stage) is str and stage in _NOMIC_FAILURE_STAGES
                                else "candidate_execution")
    error_type = type(error).__name__
    result["failure_type"] = error_type if re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,47}", error_type) else "UnknownError"
    if type(error).__module__ == "local_ai_hub.nomic_managed_owner" and error_type == "NomicOwnerError":
        owner_code = getattr(error, "failure_code", None)
        if type(owner_code) is str and re.fullmatch(r"[a-z][a-z0-9_]{2,47}", owner_code):
            result["failure_code"] = owner_code
    return result


class _CandidateShadowCallbackFinished(Exception):
    """Leave ordinary session code after a callback-owned candidate session."""


def _run_candidate_shadow_callback(callback: Any, owner: Any, deadline: float,
                                   should_stop: Any) -> dict[str, Any]:
    """Call one private shadow producer with the exact admitted owner."""
    def failed(code: str, *, unknown: bool = False) -> dict[str, Any]:
        result = _rejection(code, unknown=unknown)
        result["activation_allowed"] = False
        return result

    if not callable(callback) or owner is None:
        return failed("nomic_shadow_candidate_callback_unavailable")
    try:
        result = callback(owner, deadline=deadline, should_stop=should_stop)
    except Exception:
        return failed("nomic_shadow_candidate_callback_failed", unknown=True)
    if type(result) is not dict:
        return failed("nomic_shadow_candidate_callback_result_invalid", unknown=True)
    safe = dict(result)
    if safe.get("success") is True:
        terminal_method = getattr(owner, "candidate_shadow_terminal_receipt", None)
        from dataclasses import asdict
        from .nomic_managed_owner import NomicShadowTerminalReceipt, _receipt_sha256

        # The managed receipt uses slots. Compare the same detached data as
        # the producer, including numeric types that compare equal in Python.
        snapshot = safe.get("owner_terminal_receipt")
        try:
            terminal = terminal_method() if callable(terminal_method) else None
            terminal_data = asdict(terminal) if isinstance(terminal, NomicShadowTerminalReceipt) else terminal
            confirmed = (type(terminal_data) is dict and terminal_data.get("cleanup_confirmed") is True
                         and type(snapshot) is dict and snapshot == terminal_data
                         and _receipt_sha256(snapshot) == _receipt_sha256(terminal_data))
        except (AttributeError, OSError, RuntimeError, TypeError, ValueError, OverflowError):
            confirmed = False
        if not confirmed:
            return failed("nomic_shadow_candidate_terminal_receipt_unconfirmed", unknown=True)
    safe.update(candidate_only=True, production_authorized=False, activation_allowed=False)
    return safe


def _positive_vectors(result: Any, receipt: dict[str, Any], count: int, *, device: str = "cuda:0") -> bool:
    if (type(result) is not dict or result.get("success") is not True
            or any(result.get(key) != value for key, value in receipt.items())
            or result.get("embedding_backend") != "llama_cpp" or result.get("embedding_device") != device
            or any(key in result and result[key] is not False for key in
                   ("outcome_unknown", "cleanup_unconfirmed", "in_progress", "partial", "cancelled", "timed_out"))):
        return False
    vectors = result.get("embeddings")
    return (type(vectors) is list and len(vectors) == count and all(
        type(row) is list and len(row) == 256 and all(type(value) in (int, float) and math.isfinite(value) for value in row)
        for row in vectors))


def _certified_nomic_document_chunks(owner: Any, texts: list[str], document_splitter: Any,
                                     retrieval_route: dict[str, Any], should_stop: Any) -> list[list[str]]:
    """Preserve existing exact split/token/round-trip contract for CPU and CUDA."""
    from .nomic_managed_owner import NomicOwnerError
    groups: list[list[str]] = []
    for text in texts:
        seen: set[str] = set()
        def fits(part: str) -> bool:
            if should_stop():
                raise NomicOwnerError("Nomic document tokenization cancelled")
            count = owner.document_token_count(part, route=retrieval_route)
            if type(count) is not int or count < 1:
                raise NomicOwnerError("Invalid Nomic document token count")
            if count <= 512:
                seen.add(part)
                return True
            return False
        parts = document_splitter([text], fits, require_fit=True)
        if (type(parts) is not list or not parts or any(type(part) is not str for part in parts)
                or "".join(parts) != text
                or any(part.strip() and part not in seen for part in parts)):
            raise NomicOwnerError("Nomic chunk input was not certified")
        nonblank = [part for part in parts if part.strip()]
        if not nonblank:
            raise NomicOwnerError("Nomic chunking returned no content")
        groups.append(nonblank)
    return groups


def run_nomic_runtime_candidate(embedder: Any, texts: list[str], *, expected_model_digest: str,
                                expected_backend: Any, expected_device: Any, query: bool,
                                priority: int, wait_timeout_seconds: Any, cancel_event: Any, language: str) -> dict[str, Any]:
    """One explicit, uncached benchmark request; returns only after positive drain."""
    return _run_owned_nomic(embedder, texts, expected_model_digest=expected_model_digest,
                            expected_backend=expected_backend, expected_device=expected_device,
                            query=query, priority=priority, wait_timeout_seconds=wait_timeout_seconds,
                            cancel_event=cancel_event, language=language, runtime_candidate_only=True)


class _ShadowBinding:
    """Bind the candidate to an unloaded registered owner, never to a replacement embedder."""

    def __init__(self, embedder: Any, *, allow_heldout_only: bool = False):
        from copy import deepcopy
        from .nomic_retrieval_config import nomic_cpu_heldout_only, nomic_shadow_owner_config

        self.owner = embedder
        self.registered = embedder.config
        self.snapshot = deepcopy(self.registered)
        self.heldout_only = nomic_cpu_heldout_only(self.snapshot)
        self.config = nomic_shadow_owner_config(self.snapshot, allow_heldout_only=allow_heldout_only)
        self.install_identity = None
        if self.config is None:
            raise ValueError("Nomic staging profile unavailable")
        if self.heldout_only:
            from .nomic_cpu_candidate_registration import current_candidate_install_identity
            self.install_identity = current_candidate_install_identity(self.snapshot)
        if not self.current():
            raise ValueError("Nomic staging profile unavailable")

    def current(self) -> bool:
        owner = self.owner
        models = self.snapshot["models"]
        section = self.registered.get("nomic_shadow")
        current = (type(section) is dict and section.get("enabled") is True
                   and owner.config is self.registered and self.registered == self.snapshot
                   and owner.enabled is True and owner.model_name == models["embedding"]
                   and owner.backend == models.get("embedding_backend", "auto")
                   and owner.device == models.get("embedding_device", "cpu"))
        if not current:
            return False
        if self.heldout_only:
            from .nomic_cpu_candidate_registration import current_candidate_install_identity
            try:
                return (owner.backend == "llama_cpp" and owner.device == "cpu"
                        and self.install_identity is not None
                        and current_candidate_install_identity(self.registered) == self.install_identity)
            except (AttributeError, KeyError, TypeError, OSError, ValueError, RuntimeError):
                return False
        return (owner.backend in {"auto", "sentence-transformers", "openvino"}
                and owner.device in {"auto", "cuda", "cuda:0", "cpu", "npu"})

    def idle(self) -> bool:
        try:
            inflight = self.owner.flight_group.stats()["inflight"]
            return (self.current() and self.owner._snapshot_pin is None
                    and self.owner._model is None and type(inflight) is int and inflight == 0)
        except (AttributeError, KeyError, TypeError, ValueError, OSError, RuntimeError):
            return False


def run_nomic_shadow_index_candidate(
    embedder: Any, *, priority: int, wait_timeout_seconds: float,
    cancel_event: Any, callback: Any,
) -> dict[str, Any]:
    """Run one callback-owned shadow build under the existing admitted Nomic owner."""
    device = getattr(embedder, "device", None)
    binding = None
    try:
        if "nomic_shadow" in getattr(embedder, "config", {}):
            binding = _ShadowBinding(embedder)
            device = binding.config["models"]["embedding_device"]
    except (AttributeError, KeyError, TypeError, ValueError, OSError, RuntimeError):
        return _rejection("nomic_shadow_owner_configuration_invalid")
    if device not in {"cpu", "cuda:0"}:
        return _rejection("nomic_candidate_device_unavailable")
    return _run_owned_nomic(
        embedder, [], expected_model_digest=NOMIC_Q5_SHA256,
        expected_backend="llama_cpp", expected_device=device, query=False,
        priority=priority, wait_timeout_seconds=wait_timeout_seconds,
        cancel_event=cancel_event, language="und", runtime_candidate_only=True,
        shadow_index_callback=callback, shadow_binding=binding,
    )


def run_nomic_measurement_candidate(
    embedder: Any, *, approved_manifest_sha256: str, runtime_manifest_raw: bytes,
    run_id: str, valid_until: str, priority: int, wait_timeout_seconds: float,
    cancel_event: Any, measurement_model_dir: str | None = None, measurement_url: str | None = None,
    measurement_encoding_format: str | None = None,
) -> dict[str, Any]:
    """Internal synthetic-only workload, never exposed by the ordinary candidate action."""
    from .nomic_candidate_workload import NomicMeasuredWorkload
    try:
        workload = NomicMeasuredWorkload(approved_manifest_sha256=approved_manifest_sha256,
                                         runtime_manifest_raw=runtime_manifest_raw,
                                         run_id=run_id, valid_until=valid_until,
                                         wire_encoding=measurement_encoding_format)
    except (ValueError, TypeError, OSError, RuntimeError, OverflowError):
        return _rejection("nomic_candidate_measurement_manifest_invalid")
    target = None
    if measurement_model_dir is not None or measurement_url is not None:
        if type(measurement_model_dir) is not str or type(measurement_url) is not str:
            return _rejection("nomic_candidate_measurement_target_invalid")
        target = (measurement_model_dir, measurement_url)
    first = workload.requests[0]
    return _run_owned_nomic(embedder, list(first["texts"]), expected_model_digest=NOMIC_Q5_SHA256,
                            expected_backend="llama_cpp", expected_device="cuda:0",
                            query=first["role"] == "query", priority=priority,
                            wait_timeout_seconds=wait_timeout_seconds, cancel_event=cancel_event,
                            language=first["language"], measurement_workload=workload,
                            measurement_target=target)


def run_nomic_heldout_candidate(
    embedder: Any, *, device: str, approved_runtime_manifest_sha256: str, runtime_manifest_raw: bytes,
    heldout_attestation: dict[str, Any], dataset_sha256: str, requests: list[dict[str, Any]],
    run_id: str, valid_until: str, priority: int, wait_timeout_seconds: float,
    cancel_event: Any, measurement_model_dir: str, measurement_url: str,
) -> dict[str, Any]:
    """Run operator-attested held-out requests through existing registered owner only."""
    from .nomic_candidate_workload import NomicHeldOutMeasurementWorkload
    if type(device) is str and device == "cpu":
        # The CPU owner has a separate launch/cleanup receipt, but no
        # retained-job observer for per-request held-out timing and pre-close
        # peak RSS. Keep that route closed until those measurements exist.
        return _rejection("nomic_cpu_heldout_owner_observer_unavailable")
    if type(device) is not str or device != "cuda:0":
        return _rejection("nomic_candidate_device_unavailable")
    try:
        workload = NomicHeldOutMeasurementWorkload(
            approved_runtime_manifest_sha256=approved_runtime_manifest_sha256,
            runtime_manifest_raw=runtime_manifest_raw, heldout_attestation=heldout_attestation,
            dataset_sha256=dataset_sha256, requests=requests, run_id=run_id, valid_until=valid_until,
            device=device)
    except (ValueError, TypeError, OSError, RuntimeError, OverflowError):
        return _rejection("nomic_candidate_heldout_manifest_invalid")
    if type(measurement_model_dir) is not str or type(measurement_url) is not str:
        return _rejection("nomic_candidate_measurement_target_invalid")
    first = workload.requests[0]
    result = _run_owned_nomic(
        embedder, [first["text"]], expected_model_digest=NOMIC_Q5_SHA256,
        expected_backend="llama_cpp", expected_device="cuda:0", query=first["role"] == "query",
        priority=priority, wait_timeout_seconds=wait_timeout_seconds, cancel_event=cancel_event,
        language=first["language"], measurement_workload=workload,
        measurement_target=(measurement_model_dir, measurement_url))
    if result.get("success") is not True:
        return result
    return {"success": True, "candidate_only": True, "production_authorized": False,
            "device": device,
            "qualification": False, "qualification_receipt_issued": False, "activation_allowed": False,
            "fallback": False, "cleanup_confirmed": True, "metadata": result,
            "rankings_vectors": workload.take_vectors()}


def run_nomic_cpu_heldout_candidate(
    embedder: Any, *, approved_runtime_manifest_sha256: str, runtime_manifest_raw: bytes,
    heldout_attestation: dict[str, Any], dataset_sha256: str, requests: list[dict[str, Any]],
    run_id: str, valid_until: str, priority: int, wait_timeout_seconds: float,
    cancel_event: Any, measurement_model_dir: str, measurement_url: str,
) -> dict[str, Any]:
    """Run held-out CPU requests through one existing registered owner session."""
    from datetime import datetime, timezone
    from .nomic_candidate_measurements import NOMIC_NTB_CPU_RUNTIME_ROSTER_SHA
    from .nomic_candidate_workload import NomicHeldOutMeasurementWorkload, SYNTHETIC_MANIFEST_SHA

    try:
        if (type(runtime_manifest_raw) is not bytes
                or hashlib.sha256(runtime_manifest_raw).hexdigest() != approved_runtime_manifest_sha256):
            return _rejection("nomic_cpu_runtime_manifest_unavailable")
        if (type(dataset_sha256) is not str or re.fullmatch(r"[0-9a-f]{64}", dataset_sha256) is None
                or dataset_sha256 == SYNTHETIC_MANIFEST_SHA):
            return _rejection("nomic_cpu_heldout_manifest_invalid")
        now = datetime.now(timezone.utc)
        expiry = datetime.fromisoformat(valid_until.replace("Z", "+00:00"))
        NomicHeldOutMeasurementWorkload._validate_attestation(
            heldout_attestation, dataset_sha256, expiry, now)
        normalized_requests = NomicHeldOutMeasurementWorkload._validate_requests(requests)
        if type(run_id) is not str or re.fullmatch(r"[a-zA-Z0-9._:-]{1,128}", run_id) is None:
            return _rejection("nomic_cpu_heldout_manifest_invalid")
        if (type(priority) is not int or type(wait_timeout_seconds) not in (int, float)
                or not math.isfinite(wait_timeout_seconds) or not 0 < wait_timeout_seconds <= 600
                or type(measurement_model_dir) is not str or type(measurement_url) is not str):
            return _rejection("nomic_cpu_heldout_manifest_invalid")
    except (AttributeError, TypeError, ValueError, UnicodeError, OverflowError, RuntimeError):
        return _rejection("nomic_cpu_heldout_manifest_invalid")

    binding = None
    try:
        if "nomic_shadow" in getattr(embedder, "config", {}):
            from .nomic_retrieval_config import nomic_cpu_heldout_only
            heldout_only = nomic_cpu_heldout_only(embedder.config)
            binding = (_ShadowBinding(embedder, allow_heldout_only=True) if heldout_only
                       else _ShadowBinding(embedder))
            target = binding.snapshot["nomic_shadow"]
            if (target["device"] != "cpu" or target["model_dir"] != measurement_model_dir
                    or target["url"] != measurement_url or not binding.idle()
                    or (heldout_only
                        and target["runtime_manifest_sha256"] != approved_runtime_manifest_sha256)):
                return _rejection("nomic_holdout_target_invalid")
            if heldout_only:
                # A manually supplied candidate declaration is not artifact or
                # owner proof. Recheck the complete pinned local pack and raw
                # manifest before the registered CPU owner can acquire capacity.
                from .nomic_cpu_candidate_registration import preview_nomic_cpu_heldout_registration
                verified = preview_nomic_cpu_heldout_registration(
                    binding.snapshot, install_root=binding.install_identity.install_root,
                    model_dir=measurement_model_dir, url=measurement_url,
                    approved_runtime_manifest_sha256=approved_runtime_manifest_sha256)
                if (verified.get("status") != "candidate_preflight_passed"
                        or verified.get("candidate_only") is not True
                        or verified.get("activation_allowed") is not False
                        or verified.get("desired_sections") != {"nomic_shadow": target}
                        or not binding.idle() or datetime.now(timezone.utc) >= expiry):
                    return _rejection("nomic_holdout_target_invalid")
    except (AttributeError, KeyError, TypeError, ValueError, OSError, RuntimeError):
        return _rejection("nomic_holdout_target_invalid")

    first = normalized_requests[0]
    workload = {
        "run_id": run_id, "dataset_sha256": dataset_sha256,
        "valid_until": expiry.isoformat(), "started_at": now.isoformat(),
        "approved_runtime_manifest_sha256": approved_runtime_manifest_sha256,
        "runtime_manifest_raw_sha256": hashlib.sha256(runtime_manifest_raw).hexdigest(),
        "requests": normalized_requests,
    }
    result = _run_owned_nomic(
        embedder, [first["text"]], expected_model_digest=NOMIC_Q5_SHA256,
        expected_backend="llama_cpp", expected_device="cpu", query=first["role"] == "query",
        priority=priority, wait_timeout_seconds=wait_timeout_seconds, cancel_event=cancel_event,
        language=first["language"], runtime_candidate_only=True,
        cpu_heldout_workload=workload, shadow_binding=binding)
    if result.get("success") is not True:
        return result
    terminal = result.get("cpu_terminal_receipt")
    runtime_receipt = result.get("owner_receipt")
    vectors = result.get("rankings_vectors")
    if (type(terminal) is not dict or terminal.get("schema") != "nomic_cpu_heldout_terminal.v2"
            or type(runtime_receipt) is not dict or type(vectors) is not list
            or terminal.get("run_id") != run_id or terminal.get("dataset_sha256") != dataset_sha256
            or terminal.get("runtime_manifest_sha256") != approved_runtime_manifest_sha256
            or terminal.get("runtime_roster_sha256") != NOMIC_NTB_CPU_RUNTIME_ROSTER_SHA
            or terminal.get("cpu_runtime_receipt") != runtime_receipt
            or runtime_receipt.get("schema") != "hub-nomic-cpu-runtime-receipt/1"
            or runtime_receipt.get("runtime_manifest_sha256") != approved_runtime_manifest_sha256
            or runtime_receipt.get("runtime_roster_sha256") != NOMIC_NTB_CPU_RUNTIME_ROSTER_SHA
            or terminal.get("runtime_fingerprint") != runtime_receipt.get("runtime_fingerprint")
            or runtime_receipt.get("cleanup_confirmed") is not True
            or terminal.get("candidate_only") is not True
            or terminal.get("production_authorized") is not False
            or terminal.get("qualification_receipt_issued") is not False
            or terminal.get("activation_allowed") is not False):
        return _rejection("nomic_cpu_heldout_result_invalid", unknown=True)
    expected_rows = {row["request_id"]: (row["role"], row["language"]) for row in normalized_requests}
    if (len(vectors) != len(expected_rows)
            or any(type(row) is not dict or row.get("request_id") not in expected_rows
                   or (row.get("role"), row.get("language")) != expected_rows[row["request_id"]]
                   for row in vectors)
            or len({row["request_id"] for row in vectors if type(row) is dict}) != len(expected_rows)):
        return _rejection("nomic_cpu_heldout_result_invalid", unknown=True)
    return {"success": True, "candidate_only": True, "production_authorized": False,
            "device": "cpu", "cleanup_confirmed": True,
            "metadata": {"run_id": run_id, "dataset_sha256": dataset_sha256, "device": "cpu",
                         "host_fingerprint": terminal.get("host_fingerprint"),
                         "owner_receipt": runtime_receipt, "cpu_terminal_receipt": terminal},
            "rankings_vectors": vectors}


def _run_owned_nomic(embedder: Any, texts: list[str], *, expected_model_digest: str,
                     expected_backend: Any, expected_device: Any, query: bool,
                     priority: int, wait_timeout_seconds: Any, cancel_event: Any, language: str,
                     retrieval_route: dict[str, Any] | None = None,
                     document_splitter: Any = None,
                     measurement_workload: Any = None,
                     measurement_target: tuple[str, str] | None = None,
                     runtime_candidate_only: bool = False,
                     cpu_heldout_workload: dict[str, Any] | None = None,
                     shadow_index_callback: Any = None,
                     shadow_binding: _ShadowBinding | None = None) -> dict[str, Any]:
    """One actual owner session shared by distinct candidate and admitted retrieval calls.

    The caller cannot manufacture a production route by changing a result flag.
    Re-resolve the current qualified route before admission and after terminal
    cleanup. Ordinary vectors are issued only for a positively bound route.
    """
    if shadow_binding is not None:
        # Only the explicit staging callback or validated CPU holdout can
        # borrow an unloaded BGE registration. Ordinary queries never can.
        staging = shadow_index_callback is not None and not texts and not query and cpu_heldout_workload is None
        cpu_evaluation = (expected_device == "cpu" and cpu_heldout_workload is not None
                          and shadow_index_callback is None)
        if (not (staging or cpu_evaluation) or not runtime_candidate_only
                or retrieval_route is not None or document_splitter is not None
                or measurement_target is not None or measurement_workload is not None
                or shadow_binding.owner is not embedder or not shadow_binding.current()
                or shadow_binding.config["models"]["embedding_device"] != expected_device):
            return _rejection("nomic_shadow_owner_configuration_invalid")
    if expected_device == "cpu":
        return _run_owned_nomic_cpu(embedder, texts, expected_model_digest=expected_model_digest,
                                    expected_backend=expected_backend, query=query, priority=priority,
                                    wait_timeout_seconds=wait_timeout_seconds, cancel_event=cancel_event,
                                    language=language, retrieval_route=retrieval_route,
                                    document_splitter=document_splitter,
                                    runtime_candidate_only=runtime_candidate_only,
                                    cpu_heldout_workload=cpu_heldout_workload,
                                    shadow_index_callback=shadow_index_callback, shadow_binding=shadow_binding)
    from .auxiliary_execution import (AuxiliaryAdmissionError, admit_auxiliary, auxiliary_call,
                                      auxiliary_identity, auxiliary_preflight, check_auxiliary_budget)
    from .model_lifecycle import acquire_locks
    from .monotonic_deadline import current_deadline
    from .nomic_managed_owner import (NOMIC_CUDA_ENGINE_SHA256, NOMIC_CUDA_BUILD,
                                      NOMIC_OWNED_EXECUTION_PROTOCOL, NomicExclusiveLease,
                                      NomicManagedOwner, NomicOwnerError)
    from .request_budget import BudgetExceededError, current_execution_budget

    production = retrieval_route is not None
    measured = measurement_workload is not None
    projected_measurement = measurement_target is not None
    shadow_candidate = shadow_index_callback is not None
    if shadow_candidate and (not callable(shadow_index_callback) or not runtime_candidate_only
                             or production or measured or document_splitter is not None
                             or cpu_heldout_workload is not None):
        return _rejection("nomic_shadow_candidate_callback_invalid")
    if projected_measurement and (not measured or type(measurement_target) is not tuple
                                  or len(measurement_target) != 2 or any(type(v) is not str for v in measurement_target)):
        return _rejection("nomic_candidate_measurement_target_invalid")
    if measured:
        from .nomic_candidate_workload import NomicHeldOutMeasurementWorkload, NomicMeasuredWorkload

        if type(measurement_workload) not in (NomicMeasuredWorkload, NomicHeldOutMeasurementWorkload) \
                or production or document_splitter is not None:
            return _rejection("nomic_candidate_invalid_or_unqualified")
        first = measurement_workload.requests[0]
        first_texts = first["texts"] if type(measurement_workload) is NomicMeasuredWorkload else [first["text"]]
        if (texts != first_texts or query is not (first["role"] == "query")
                or language != first["language"]):
            return _rejection("nomic_candidate_invalid_or_unqualified")
    if document_splitter is not None and (not production or query is not False or not callable(document_splitter)):
        return _rejection("nomic_candidate_invalid_or_unqualified")
    if projected_measurement:
        from .nomic_retrieval_config import nomic_cuda_measurement_owner_config
        def projected_incumbent_matches() -> bool:
            models = embedder.config.get("models") if type(embedder.config) is dict else None
            return (type(models) is dict and models.get("embedding") == embedder.model_name
                    and embedder.model_name == "Harfusha/local-ai-hub-bge-small-en-v1-5-code"
                    and embedder.backend in {"auto", "sentence-transformers"}
                    and embedder.device in {"auto", "cuda", "cuda:0"})
        incumbent_valid = projected_incumbent_matches()
    elif shadow_binding is not None:
        incumbent_valid = shadow_binding.current()
    else:
        incumbent_valid = (embedder.backend == "llama_cpp" and embedder.device == "cuda:0"
                           and embedder.model_name == NOMIC_V2_MOE_MODEL)
    if (expected_backend != "llama_cpp" or expected_device != "cuda:0"
            or expected_model_digest != NOMIC_Q5_SHA256 or not incumbent_valid
            or type(query) is not bool or type(priority) is not int
            or type(language) is not str or not language or language != language.strip()
            or len(language) > 64 or any(ord(char) < 32 for char in language)
            or type(wait_timeout_seconds) not in (int, float)
            or not 0 < wait_timeout_seconds <= (
                _SHADOW_TIMEOUT_SECONDS if shadow_candidate else 600 if measured else 30)
            or type(texts) is not list
            or (not (shadow_candidate and len(texts) == 0) and not 1 <= len(texts) <= 1024)):
        return _rejection("nomic_candidate_invalid_or_unqualified")
    # Runtime-candidate input is bounded before any cold load or /tokenize.
    # This never truncates or changes text; production input policy unchanged.
    try:
        if any(type(text) is not str or not text.strip() or "\x00" in text
               or len(text.encode("utf-8")) > 65536 for text in texts):
            return _rejection("nomic_candidate_invalid_input")
        selected = list(texts)
        live_config = embedder.config
        config = live_config
        logical = embedder.model_name
        if shadow_binding is not None:
            config = shadow_binding.config
            logical = NOMIC_V2_MOE_MODEL
        if projected_measurement:
            config = nomic_cuda_measurement_owner_config(live_config, model_dir=measurement_target[0],
                                                        url=measurement_target[1])
            owner_state_dir = config["server"]["state_dir"]
            logical = NOMIC_V2_MOE_MODEL
        if production:
            from .nomic_managed_retrieval import active_nomic_retrieval_route
            from .nomic_retrieval_config import nomic_cuda_owner_config
            if retrieval_route != active_nomic_retrieval_route(
                    config, operation="query" if query else "document", language=language):
                return _rejection("nomic_embedding_route_unavailable")
            config = nomic_cuda_owner_config(config)
            owner_state_dir = config["server"]["state_dir"]
        settings = config["llama_cpp"]
        preset = managed_nomic_preset(logical, settings["models"][logical], settings)
        if preset is None:
            return _rejection("nomic_candidate_preset_unavailable")
        validate_managed_nomic_space(config, preset)
        # Exact prefix validation before admission, without running a tokenizer.
        prefixed = ([] if shadow_candidate else
                    [nomic_tokenize_payload(preset, text, query=query)["content"] for text in selected])
    except (AttributeError, KeyError, TypeError, ValueError, UnicodeError, OverflowError):
        return _rejection("nomic_candidate_preset_or_input_invalid")

    budget = current_execution_budget()
    if budget is None:
        return _rejection("nomic_candidate_budget_required")
    parent_deadline = current_deadline()
    deadline = min(time.monotonic() + wait_timeout_seconds, budget.deadline.deadline,
                   parent_deadline.deadline if parent_deadline is not None else float("inf"))
    purpose = "query" if query else "document"
    def stop() -> bool:
        try:
            if (time.monotonic() >= deadline or (cancel_event is not None and cancel_event.is_set())
                    or ((measured or shadow_binding is not None) and not current_route())):
                return True
            check_auxiliary_budget("Nomic runtime candidate")
            return False
        except (BudgetExceededError, AuxiliaryAdmissionError, AttributeError, RuntimeError):
            return True

    def current_route() -> bool:
        if shadow_binding is not None:
            return shadow_binding.current()
        if projected_measurement:
            try:
                current = nomic_cuda_measurement_owner_config(embedder.config, model_dir=measurement_target[0],
                                                              url=measurement_target[1])
                current_settings = current["llama_cpp"]
                current_preset = managed_nomic_preset(logical, current_settings["models"][logical], current_settings)
                validate_managed_nomic_space(current, current_preset)
                return (embedder.config is live_config and current == config and current_preset == preset
                        and current["server"]["state_dir"] == owner_state_dir
                        and projected_incumbent_matches())
            except (AttributeError, KeyError, TypeError, ValueError, OSError, RuntimeError):
                return False
        if measured:
            try:
                current_settings = embedder.config["llama_cpp"]
                current_preset = managed_nomic_preset(embedder.model_name,
                    current_settings["models"][embedder.model_name], current_settings)
                validate_managed_nomic_space(embedder.config, current_preset)
                return embedder.config is config and current_preset == preset
            except (AttributeError, KeyError, TypeError, ValueError, OSError, RuntimeError):
                return False
        if not production:
            return True
        try:
            from .nomic_managed_retrieval import active_nomic_retrieval_route
            from .nomic_retrieval_config import nomic_cuda_owner_config
            current_owner_config = nomic_cuda_owner_config(embedder.config)
            return (retrieval_route == active_nomic_retrieval_route(
                        embedder.config, operation=purpose, language=language)
                    and config == current_owner_config
                    and current_owner_config["server"]["state_dir"] == owner_state_dir)
        except (AttributeError, KeyError, TypeError, ValueError, OSError, RuntimeError):
            return False

    if stop() or not current_route():
        return _rejection("nomic_candidate_cancelled_or_expired")
    try:
        auxiliary_preflight(config, kind="embedding", model=logical, purpose=purpose)
        if measured:
            auxiliary_preflight(config, kind="embedding", model=logical, purpose="document")
            try:
                measurement_workload.preflight_runtime(config)
            except (OSError, RuntimeError, TypeError, ValueError, AttributeError, KeyError, OverflowError):
                return _rejection("nomic_candidate_runtime_preflight_failed")
        gate = embedder._embedding_gpu_gate
        # Same existing GPU gate order as ordinary local execution. Never
        # acquire encoder first and wait for the GPU gate behind another load.
        with gate.slot(priority, timeout=max(0.0, deadline - time.monotonic())):
            with acquire_locks((embedder._encoder_lock,), max(0.0, deadline - time.monotonic())) as acquired:
                if not acquired or stop() or not current_route():
                    return _rejection("nomic_candidate_busy_or_expired")
                if (embedder._model is not None or embedder._snapshot_pin is not None
                        or getattr(embedder, "_nomic_candidate_active", False)
                        or getattr(embedder, "_nomic_candidate_hold", False)
                        or getattr(embedder, "_nomic_candidate_owner", None) is not None):
                    return _rejection("nomic_candidate_owner_unavailable")
                if shadow_binding is not None and not shadow_binding.idle():
                    return _rejection("nomic_candidate_owner_unavailable")
                if projected_measurement:
                    try:
                        inflight = embedder.flight_group.stats()["inflight"]
                    except (AttributeError, KeyError, TypeError, ValueError, OSError, RuntimeError):
                        return _rejection("nomic_candidate_owner_unavailable")
                    if type(inflight) is not int or inflight != 0:
                        return _rejection("nomic_candidate_owner_unavailable")
                store = embedder._gpu_reservation_store
                if store is None:
                    return _rejection("nomic_candidate_reservation_unavailable")
                embedder._nomic_candidate_active = True
                owner = None
                reservation = None
                result = None
                cleanup = False
                inference_attempted = False
                failure_stage = "reservation_claim"
                try:
                    if shadow_binding is not None:
                        reservation = embedder._claim_nomic_shadow_gpu(config)
                    elif projected_measurement:
                        reservation = embedder._claim_nomic_measurement_gpu(config, measurement_target)
                    else:
                        reservation = embedder._claim_embedding_gpu(exclusive_only=True)
                    if (type(reservation) is not tuple or len(reservation) != 2
                            or type(reservation[0]) is not str or not re.fullmatch(r"[a-f0-9]{64}", reservation[0])
                            or type(reservation[1]) is not str or not re.fullmatch(r"[a-f0-9]{32}", reservation[1])):
                        result = _rejection("nomic_candidate_exclusive_reservation_unavailable")
                        cleanup = reservation is False or reservation is None
                    else:
                        token, generation = reservation
                        parent_owner = f"embedding:{os.getpid()}:{threading.get_ident()}"
                        failure_stage = "reservation_keepalive"
                        with store.keepalive(token, generation, state="active") as lost:
                            lease = NomicExclusiveLease(store, token, generation, parent_owner, lost)
                            if not stop() and lease.current() and current_route():
                                failure_stage = "owner_initialization"
                                owner = NomicManagedOwner(config, lease)
                                embedder._nomic_candidate_owner = owner
                                if shadow_candidate:
                                    inference_attempted = True
                                    result = _run_candidate_shadow_callback(
                                        shadow_index_callback, owner, deadline, stop)
                                    raise _CandidateShadowCallbackFinished()
                                if measured:
                                    measurement_workload.before_start(owner, preset, budget, deadline, stop)
                                    # Native startup may now occur; never claim an unsent operation.
                                    inference_attempted = True
                                session = owner.measured_candidate_session if measured else owner.admitted_session
                                wire_options = ({"wire_encoding": measurement_workload.wire_encoding}
                                                if measured and measurement_workload.wire_encoding is not None else {})
                                failure_stage = "owned_session_entry"
                                with session(deadline, stop, **wire_options) as session_scope:
                                    failure_stage = "receipt_validation"
                                    receipt = owner._receipt
                                    if (type(receipt) is not dict or receipt.get("model_digest") != NOMIC_Q5_SHA256
                                            or receipt.get("engine_sha256") != NOMIC_CUDA_ENGINE_SHA256
                                            or receipt.get("model") != NOMIC_V2_MOE_MODEL
                                            or receipt.get("alias") != preset.alias or receipt.get("device") != "CUDA0"
                                            or receipt.get("reservation_generation") != generation
                                            or receipt.get("embedding_execution_protocol") != NOMIC_OWNED_EXECUTION_PROTOCOL
                                            or receipt.get("embedding_dimension") != 256
                                            or receipt.get("embedding_normalized") is not True
                                            or not isinstance(receipt.get("build_info"), str)
                                            or NOMIC_CUDA_BUILD not in receipt["build_info"]):
                                        raise NomicOwnerError("Nomic candidate actual receipt unavailable")
                                    failure_stage = "route_validation"
                                    if not current_route():
                                        raise NomicOwnerError("Nomic retrieval qualification changed")
                                    if measured:
                                        measurement_workload.run(owner, session_scope, receipt, preset, deadline, stop)
                                    elif document_splitter is not None:
                                        failure_stage = "document_split"
                                        groups = []
                                        seen = set()
                                        def fits(part):
                                            if stop():
                                                raise NomicOwnerError("Nomic document tokenization cancelled")
                                            nonlocal inference_attempted
                                            inference_attempted = True  # A native tokenizer request may be sent.
                                            count = owner.document_token_count(part, route=retrieval_route)
                                            if type(count) is not int or count < 1:
                                                raise NomicOwnerError("Invalid Nomic document token count")
                                            if count <= 512:
                                                seen.add(part)
                                                return True
                                            return False
                                        for text in selected:
                                            parts = document_splitter([text], fits, require_fit=True)
                                            if (type(parts) is not list or not parts
                                                    or any(type(part) is not str for part in parts)
                                                    or "".join(parts) != text
                                                    or any(part.strip() and part not in seen for part in parts)):
                                                raise NomicOwnerError("Nomic chunk input was not certified")
                                            nonblank = [part for part in parts if part.strip()]
                                            if not nonblank:
                                                raise NomicOwnerError("Nomic chunking returned no content")
                                            groups.append(nonblank)
                                        # Only a positively drained, exact tokenization operation
                                        # can provide chunks. It does not publish vectors.
                                        result = {"success": True, "chunks": groups,
                                                  "embedding_space_id": retrieval_route["embedding_space_id"],
                                                  "runtime_fingerprint": retrieval_route["runtime_fingerprint"]}
                                        qualification_id = retrieval_route.get("qualification_id")
                                        paired_qualification_id = retrieval_route.get("paired_qualification_id")
                                        if qualification_id is not None or paired_qualification_id is not None:
                                            if (type(qualification_id) is not str or not qualification_id
                                                    or type(paired_qualification_id) is not str
                                                    or not paired_qualification_id
                                                    or qualification_id == paired_qualification_id):
                                                raise NomicOwnerError("Nomic route qualification pair changed")
                                            result["qualification_id"] = qualification_id
                                            result["paired_qualification_id"] = paired_qualification_id
                                    else:
                                        vectors = []
                                        for start in range(0, len(selected), NOMIC_HTTP_BATCH_SIZE):
                                            if stop() or not current_route():
                                                raise BudgetExceededError("cancelled", budget)
                                            batch = selected[start:start + NOMIC_HTTP_BATCH_SIZE]
                                            # Exact declared V5 native payload; owner itself
                                            # verifies same text via exact tokenizer before
                                            # the only /v1/embeddings dispatch. The bounded
                                            # charge is 512 per item, not an observed token
                                            # count, and is never refunded on failure.
                                            payload = {"model": preset.alias,
                                                       "input": prefixed[start:start + len(batch)],
                                                       "encoding_format": "float", "embd_normalize": 2}
                                            upper_bound = 512 * len(batch)
                                            identity = auxiliary_identity(model_digest=receipt["model_digest"],
                                                        provider="llama_cpp", device="cuda:0", payload=payload,
                                                        contract=NOMIC_OWNED_EXECUTION_PROTOCOL,
                                                        runtime_version=receipt["build_info"], quantization="Q5_K_M")
                                            admit_auxiliary(config, kind="embedding", model=preset.alias, purpose=purpose,
                                                            payload=payload, execution=identity, input_tokens=upper_bound,
                                                            resource_counts={"items":len(batch)}, language=language)
                                            with auxiliary_call(model=embedder.model_name, kind="embedding", input_tokens=upper_bound):
                                                if production and (stop() or not current_route()):
                                                    raise NomicOwnerError("Nomic retrieval qualification changed before dispatch")
                                                failure_stage = "embedding_dispatch"
                                                inference_attempted = True
                                                part = owner.embed(batch, query=query, deadline=deadline, should_stop=stop)
                                                failure_stage = "vector_validation"
                                                if not _positive_vectors(part, receipt, len(batch)):
                                                    raise NomicOwnerError("Nomic candidate vector identity mismatch")
                                                vectors.extend(part["embeddings"])
                                        if production:
                                            from .nomic_managed_retrieval import production_embedding_result
                                            result = production_embedding_result(retrieval_route, receipt, vectors)
                                        else:
                                            from .nomic_retrieval_config import nomic_cuda_runtime_fingerprint
                                            result = {"success": True, **receipt, "embeddings": vectors,
                                                      "backend": "llama_cpp", "device": "cuda:0",
                                                      "runtime_fingerprint": nomic_cuda_runtime_fingerprint(),
                                                      "candidate_only": True, "production_authorized": False,
                                                      "qualification": False, "embedding_space_id": None,
                                                      "cache_hits": 0, "computed": len(selected),
                                                      "budget_input_token_upper_bound": 512 * len(selected)}
                                if measured:
                                    result = measurement_workload.owner_finished(owner, session_scope)
                        # Never publish result before exit from owned session.
                except _CandidateShadowCallbackFinished:
                    pass
                except (AuxiliaryAdmissionError, BudgetExceededError) as error:
                    result = error.result()
                except (NomicOwnerError, OSError, RuntimeError, TypeError, ValueError, OverflowError) as error:
                    result = _runtime_failure(error, failure_stage, measured=measured)
                except (KeyError, AttributeError):
                    if not measured:
                        raise
                    result = _rejection("nomic_candidate_measurement_unconfirmed")
                finally:
                    try:
                        if (shadow_candidate and owner is not None and not owner.cleanup_event.is_set()
                                and getattr(owner, "_managed_process", None) is None):
                            try:
                                owner.close()
                            except Exception:
                                pass
                        if type(reservation) is tuple and len(reservation) == 2:
                            # Exact exclusive claim only. A malformed claim is
                            # never launch authority or guessed release target.
                            if (type(reservation[0]) is str and re.fullmatch(r"[a-f0-9]{64}", reservation[0])
                                    and type(reservation[1]) is str and re.fullmatch(r"[a-f0-9]{32}", reservation[1])
                                    and (owner is None or owner.cleanup_event.is_set())):
                                cleanup = embedder._release_embedding_gpu(reservation) is True
                            if not cleanup:
                                embedder._nomic_candidate_hold = True
                        elif reservation is not False and reservation is not None:
                            embedder._nomic_candidate_hold = True
                        if cleanup:
                            embedder._nomic_candidate_owner = None
                    finally:
                        embedder._nomic_candidate_active = False
                if not cleanup:
                    return _rejection("nomic_candidate_cleanup_unconfirmed", unknown=True)
                if shadow_candidate and inference_attempted and result is not None:
                    from .rag_outcomes import released_shadow_result
                    return released_shadow_result(result, stopped=stop() or not current_route())
                if result is None or stop() or not current_route():
                    output = _rejection("nomic_candidate_cancelled_or_expired")
                    output["cleanup_confirmed"] = True
                    if inference_attempted:
                        output.pop("operation_not_started", None)
                        output.pop("request_not_sent", None)
                    return output
                if result.get("success") is not True:
                    output = dict(result)
                    output.pop("embeddings", None)
                    if inference_attempted:
                        output.pop("operation_not_started", None)
                        output.pop("request_not_sent", None)
                    output.update(candidate_only=True, production_authorized=False, cleanup_confirmed=True)
                    return output
                result["cleanup_confirmed"] = True
                if measured:
                    try:
                        return measurement_workload.parent_finished(store, reservation, owner)
                    except (OSError, RuntimeError, TypeError, ValueError, OverflowError, KeyError, AttributeError):
                        output = _rejection("nomic_candidate_measurement_terminal_unconfirmed")
                        output.pop("operation_not_started", None)
                        output.pop("request_not_sent", None)
                        output["cleanup_confirmed"] = True
                        return output
                return result
    except (AuxiliaryAdmissionError, BudgetExceededError) as error:
        return {**error.result(), "candidate_only": True, "production_authorized": False}
    except TimeoutError:
        return _rejection("nomic_candidate_busy_or_expired")


def run_nomic_embedding_provider(
    embedder: Any, texts: list[str], *, query: bool, priority: int = 3,
    wait_timeout_seconds: float | None = None, cancel_event: Any = None,
    language: str = "und",
) -> dict[str, Any]:
    """Serve ordinary RAG only after an exact Nomic owner receipt and cleanup.

    The runtime-candidate hook remains non-production. This provider wrapper
    gives the verified request a deterministic vector-space identity so RAG
    can keep Nomic vectors separate from every prior embedding space.
    """
    from .nomic_managed_preset import NOMIC_Q5_SHA256, managed_nomic_preset
    from .nomic_managed_retrieval import active_nomic_retrieval_route

    try:
        config = embedder.config
        settings = config["llama_cpp"]
        entry = settings["models"][NOMIC_V2_MOE_MODEL]
        preset = managed_nomic_preset(NOMIC_V2_MOE_MODEL, entry, settings)
        if preset is None:
            raise ValueError("Nomic managed preset unavailable")
        retrieval_route = active_nomic_retrieval_route(
            config, operation="query" if query else "document", language=language)
        if (not isinstance(retrieval_route, dict)
                or any(not isinstance(retrieval_route.get(key), str) or not retrieval_route[key].strip()
                       for key in ("model", "backend", "device", "model_digest", "embedding_space_id",
                                   "runtime_fingerprint"))):
            raise ValueError("Nomic query/document retrieval route unavailable")
        qualification_id = retrieval_route.get("qualification_id")
        paired_qualification_id = retrieval_route.get("paired_qualification_id")
        if qualification_id is not None or paired_qualification_id is not None:
            if (type(qualification_id) is not str or not qualification_id
                    or type(paired_qualification_id) is not str or not paired_qualification_id
                    or qualification_id == paired_qualification_id
                    or type(retrieval_route.get("host_fingerprint")) is not str
                    or not retrieval_route["host_fingerprint"]):
                raise ValueError("Nomic retrieval qualification pair unavailable")
    except (AttributeError, KeyError, TypeError, ValueError):
        return {"success": False, "error_code": "nomic_provider_route_unavailable",
                "operation_not_started": True, "request_not_sent": True,
                "terminal": True, "retryable": False, "fallback": False,
                "candidate_only": False, "production_authorized": False}

    if wait_timeout_seconds is not None and (
            type(wait_timeout_seconds) not in (int, float)
            or not math.isfinite(float(wait_timeout_seconds)) or wait_timeout_seconds <= 0):
        return {"success": False, "error_code": "nomic_provider_invalid_timeout",
                "operation_not_started": True, "request_not_sent": True,
                "terminal": True, "retryable": False, "fallback": False}
    timeout = 30.0 if wait_timeout_seconds is None else min(30.0, float(wait_timeout_seconds))
    result = _run_owned_nomic(
        embedder, texts, expected_model_digest=NOMIC_Q5_SHA256,
        expected_backend="llama_cpp", expected_device=retrieval_route["device"], query=query,
        priority=priority, wait_timeout_seconds=timeout, cancel_event=cancel_event,
        language=language, retrieval_route=retrieval_route,
    )
    if not isinstance(result, dict) or result.get("success") is not True:
        failure = dict(result) if isinstance(result, dict) else {
            "success": False, "error_code": "nomic_provider_invalid_result",
            "terminal": True, "retryable": False,
        }
        if str(failure.get("error_code", "")).startswith("nomic_candidate_"):
            failure["error_code"] = str(failure["error_code"]).replace("nomic_candidate_", "nomic_provider_", 1)
        failure.pop("embeddings", None)
        failure["candidate_only"] = False
        failure["production_authorized"] = False
        return failure

    vectors = result.get("embeddings")
    has_qualification = ("qualification_id" in retrieval_route
                         or "paired_qualification_id" in retrieval_route)
    if (result.get("success") is not True
            or result.get("model_digest") != NOMIC_Q5_SHA256
            or result.get("backend") != "llama_cpp"
            or result.get("device") != retrieval_route["device"]
            or result.get("cleanup_confirmed") is not True
            or result.get("model") != retrieval_route["model"]
            or result.get("runtime_fingerprint") != retrieval_route["runtime_fingerprint"]
            or result.get("embedding_space_id") != retrieval_route["embedding_space_id"]
            or (has_qualification and (
                result.get("qualification_id") != retrieval_route.get("qualification_id")
                or result.get("paired_qualification_id") != retrieval_route.get("paired_qualification_id")
                or result.get("host_fingerprint") != retrieval_route.get("host_fingerprint")))
            or (not has_qualification and any(key in result for key in (
                "qualification_id", "paired_qualification_id", "host_fingerprint")))
            or type(vectors) is not list or len(vectors) != len(texts)
            or any(type(vector) is not list or len(vector) != 256
                   or any(type(value) not in (int, float) or not math.isfinite(value) for value in vector)
                   or abs(math.fsum(value * value for value in vector) - 1.0) > 1e-5
                   for vector in vectors)):
        return {"success": False, "error_code": "nomic_provider_receipt_mismatch",
                "operation_not_started": False, "outcome_unknown": False,
                "terminal": True, "retryable": False, "fallback": False,
                "candidate_only": False, "production_authorized": False}

    result.update({
        "model": NOMIC_V2_MOE_MODEL,
        "backend": "llama_cpp",
        "device": retrieval_route["device"],
        "embedding_backend": "llama_cpp",
        "embedding_device": retrieval_route["device"],
        "embedding_dimension": 256,
        "embedding_normalized": True,
        "normalized": True,
        "embedding_space_id": retrieval_route["embedding_space_id"],
        "candidate_only": False,
        "production_authorized": True,
        "fallback": False,
        "degraded": False,
        "cache_hits": 0,
        "computed": len(texts),
    })
    return result


def _run_owned_nomic_cpu(embedder: Any, texts: list[str], *, expected_model_digest: str,
                         expected_backend: Any, query: bool, priority: int,
                         wait_timeout_seconds: Any, cancel_event: Any, language: str,
                         retrieval_route: dict[str, Any] | None,
                         document_splitter: Any = None,
                         runtime_candidate_only: bool = False,
                         cpu_heldout_workload: dict[str, Any] | None = None,
                         shadow_index_callback: Any = None,
                         shadow_binding: _ShadowBinding | None = None) -> dict[str, Any]:
    """CPU route through same owner session with scheduler capacity lease only."""
    from .auxiliary_execution import (AuxiliaryAdmissionError, admit_auxiliary, auxiliary_call,
                                      auxiliary_identity, auxiliary_preflight)
    from .model_lifecycle import acquire_locks
    from .monotonic_deadline import current_deadline
    from .nomic_managed_owner import (NOMIC_OWNED_EXECUTION_PROTOCOL, NomicCpuCapacityLease,
                                      NomicManagedOwner, NomicOwnerError, observe_nomic_cpu_runtime,
                                      nomic_cpu_runtime_files_current)
    from .nomic_managed_retrieval import production_embedding_result, qualified_nomic_retrieval_route
    from .nomic_retrieval_config import nomic_cpu_owner_config, parse_nomic_cpu_runtime_receipt
    from .request_budget import BudgetExceededError, current_execution_budget
    shadow_candidate = shadow_index_callback is not None
    if (type(runtime_candidate_only) is not bool
            or (retrieval_route is None and not runtime_candidate_only)
            or (retrieval_route is not None and runtime_candidate_only)
            or (runtime_candidate_only and document_splitter is not None)
            or (cpu_heldout_workload is not None and (not runtime_candidate_only or document_splitter is not None))
            or (shadow_candidate and (not callable(shadow_index_callback) or not runtime_candidate_only
                                      or retrieval_route is not None or document_splitter is not None
                                      or cpu_heldout_workload is not None))
            or (document_splitter is not None and (query is not False or not callable(document_splitter)))
            or expected_backend != "llama_cpp" or expected_model_digest != NOMIC_Q5_SHA256
            or (retrieval_route is not None and
                (retrieval_route.get("backend") != "llama_cpp" or retrieval_route.get("device") != "cpu"))
            or type(query) is not bool or type(priority) is not int or type(texts) is not list
            or (not (shadow_candidate and len(texts) == 0) and not 1 <= len(texts) <= 1024)
            or type(language) is not str or not language
            or type(wait_timeout_seconds) not in (int, float)
            or not 0 < wait_timeout_seconds <= (
                _SHADOW_TIMEOUT_SECONDS if shadow_candidate else 600 if cpu_heldout_workload is not None else 30)
            or (shadow_binding is not None and (
                (not shadow_candidate and cpu_heldout_workload is None) or not shadow_binding.idle()))
            or (shadow_binding is None and (embedder.model_name != NOMIC_V2_MOE_MODEL
                                           or embedder.backend != "llama_cpp" or embedder.device != "cpu"))):
        return _rejection("nomic_cpu_candidate_invalid_or_unqualified")
    try:
        if any(type(text) is not str or not text.strip() or "\x00" in text
               or len(text.encode("utf-8")) > 65536 for text in texts):
            return _rejection("nomic_candidate_invalid_input")
        config = shadow_binding.config if shadow_binding is not None else nomic_cpu_owner_config(embedder.config)
        if not runtime_candidate_only:
            if retrieval_route != qualified_nomic_retrieval_route(
                    embedder.config, operation="query" if query else "document", language=language):
                return _rejection("nomic_retrieval_qualification_unavailable")
        runtime = observe_nomic_cpu_runtime(config)
        if (runtime is None
                or (shadow_binding is not None and runtime.get("cpu_capabilities_sha256")
                    != config["nomic_cpu_retrieval"]["cpu_capabilities_sha256"])
                or (retrieval_route is not None
                    and runtime["runtime_fingerprint"] != retrieval_route["runtime_fingerprint"])
                or runtime["runtime_fingerprint"] != config["nomic_cpu_retrieval"]["runtime_fingerprint"]):
            return _rejection("nomic_cpu_runtime_manifest_unavailable")
        if cpu_heldout_workload is not None and (
                type(cpu_heldout_workload) is not dict
                or set(cpu_heldout_workload) != {
                    "run_id", "dataset_sha256", "valid_until", "started_at",
                    "approved_runtime_manifest_sha256", "runtime_manifest_raw_sha256", "requests"}
                or cpu_heldout_workload.get("approved_runtime_manifest_sha256") != runtime.get("runtime_manifest_sha256")
                or cpu_heldout_workload.get("runtime_manifest_raw_sha256") != runtime.get("runtime_manifest_sha256")
                or type(cpu_heldout_workload.get("requests")) is not list
                or not cpu_heldout_workload["requests"]
                or type(cpu_heldout_workload["requests"][0]) is not dict
                or len(texts) != 1 or cpu_heldout_workload["requests"][0].get("text") != texts[0]
                or cpu_heldout_workload["requests"][0].get("role") != ("query" if query else "document")
                or cpu_heldout_workload["requests"][0].get("language") != language):
            return _rejection("nomic_cpu_heldout_runtime_identity_unavailable")
        settings = config["llama_cpp"]
        preset = managed_nomic_preset(NOMIC_V2_MOE_MODEL, settings["models"][NOMIC_V2_MOE_MODEL], settings)
        if preset is None:
            return _rejection("nomic_candidate_preset_unavailable")
        validate_managed_nomic_space(config, preset, cpu_owner=True)
        prefixed = ([] if shadow_candidate else
                    [nomic_tokenize_payload(preset, text, query=query)["content"] for text in texts])
        model_path = os.path.join(config["nomic_cpu_retrieval"]["model_dir"], NOMIC_Q5_FILENAME)
        model_size = os.stat(model_path).st_size
        if type(model_size) is not int or model_size <= 0:
            return _rejection("nomic_cpu_model_unavailable")
    except (AttributeError, KeyError, TypeError, ValueError, UnicodeError, OSError, RuntimeError, OverflowError):
        return _rejection("nomic_cpu_runtime_manifest_unavailable")
    budget = current_execution_budget()
    scheduler = getattr(embedder, "_nomic_cpu_scheduler", None)
    if budget is None or scheduler is None:
        return _rejection("nomic_cpu_capacity_unavailable")
    owner_id = f"nomic-cpu:{os.getpid()}:{threading.get_ident()}:{secrets.token_hex(8)}"
    lease = NomicCpuCapacityLease.acquire(scheduler, owner=owner_id,
                    required_memory_bytes=model_size + 256 * 1024 * 1024, cpu_threads=4,
                    allow_during_foreground=False)
    if lease is None:
        return _rejection("nomic_cpu_capacity_unavailable")
    inherited = current_deadline()
    deadline = min(time.monotonic() + wait_timeout_seconds, budget.deadline.deadline,
                   inherited.deadline if inherited is not None else float("inf"))
    def stop(*, released: bool = False) -> bool:
        try:
            if (time.monotonic() >= deadline or (not released and not lease.current())
                    or (shadow_binding is not None and not shadow_binding.current())
                    or (cancel_event is not None and cancel_event.is_set())):
                return True
            budget.check("Nomic CPU runtime candidate")
            return False
        except Exception:
            return True
    owner = None
    result: dict[str, Any] | None = None
    heldout_memory: dict[str, Any] | None = None
    heldout_vectors: list[dict[str, Any]] = []
    heldout_rows: list[dict[str, Any]] = []
    heldout_cold_started_ns = heldout_ready_ns = 0
    heldout_dispatched = False
    try:
        auxiliary_preflight(config, kind="embedding", model=NOMIC_V2_MOE_MODEL,
                            purpose="query" if query else "document")
        gate = embedder._cpu_gate
        with gate.slot(priority, timeout=max(0.0, deadline - time.monotonic())):
            with acquire_locks((embedder._encoder_lock,), max(0.0, deadline - time.monotonic())) as acquired:
                if (not acquired or stop() or embedder._model is not None
                        or (shadow_binding is not None and not shadow_binding.idle())
                        or getattr(embedder, "_nomic_candidate_active", False)
                        or getattr(embedder, "_nomic_candidate_hold", False)
                        or getattr(embedder, "_nomic_candidate_owner", None) is not None):
                    return _rejection("nomic_cpu_owner_busy_or_expired")
                owner = NomicManagedOwner(config, lease)
                embedder._nomic_candidate_active = True
                embedder._nomic_candidate_owner = owner
                if shadow_candidate:
                    result = _run_candidate_shadow_callback(
                        shadow_index_callback, owner, deadline, stop)
                    raise _CandidateShadowCallbackFinished()
                heldout_cold_started_ns = time.perf_counter_ns()
                with owner.admitted_session(deadline, stop):
                    receipt = owner._receipt
                    if (type(receipt) is not dict or receipt.get("device") != "cpu"
                            or receipt.get("model_digest") != NOMIC_Q5_SHA256
                            or receipt.get("embedding_execution_protocol") != NOMIC_OWNED_EXECUTION_PROTOCOL):
                        raise NomicOwnerError("Nomic CPU owner receipt unavailable")
                    purpose = "query" if query else "document"
                    vectors: list[list[float]] = []
                    chunks: list[list[str]] | None = None
                    if cpu_heldout_workload is not None:
                        from .nomic_candidate_measurements import (
                            cpu_heldout_owner_identity, cpu_heldout_terminal_receipt)
                        from .nomic_candidate_observer import candidate_input_digest

                        cap_sha = runtime.get("cpu_capabilities_sha256")
                        capabilities = runtime.get("cpu_capabilities")
                        if (not isinstance(capabilities, dict) or type(cap_sha) is not str
                                or type(owner._owned_job) is not int or not owner._owned_job):
                            raise NomicOwnerError("Nomic CPU held-out identity unavailable")
                        heldout_ready_ns = time.perf_counter_ns()
                        process_identity_value = owner.process_identity()
                        if process_identity_value is None:
                            raise NomicOwnerError("Nomic CPU held-out process unavailable")
                        owner_sha = cpu_heldout_owner_identity({
                            "schema": "hub-nomic-cpu-runtime-receipt/1",
                            "model_digest": receipt["model_digest"], "backend": "llama_cpp", "device": "cpu",
                            "runtime_manifest_sha256": runtime["runtime_manifest_sha256"],
                            "runtime_roster_sha256": runtime["runtime_roster_sha256"],
                            "runtime_fingerprint": runtime["runtime_fingerprint"],
                            "host_fingerprint": runtime["host_fingerprint"],
                            "engine_sha256": runtime["engine_sha256"],
                            "owner_pid": process_identity_value[0],
                            "process_generation": owner.lease.generation,
                            "launch_receipt_id": owner._capacity_lease["launch_id"],
                            "capacity_lease_receipt_id": owner.lease.lease_id,
                        }, process_identity_value)
                        for item in cpu_heldout_workload["requests"]:
                            if stop() or not nomic_cpu_runtime_files_current(runtime):
                                raise NomicOwnerError("Nomic CPU held-out request expired or runtime changed")
                            item_query = item["role"] == "query"
                            text = item["text"]
                            item_prefixed = nomic_tokenize_payload(preset, text, query=item_query)["content"]
                            payload = {"model": preset.alias, "input": [item_prefixed],
                                       "encoding_format": "float", "embd_normalize": 2}
                            item_identity = auxiliary_identity(
                                model_digest=receipt["model_digest"], provider="llama_cpp", device="cpu",
                                payload=payload, contract=NOMIC_OWNED_EXECUTION_PROTOCOL,
                                runtime_version=receipt["build_info"], quantization="Q5_K_M")
                            admit_auxiliary(config, kind="embedding", model=preset.alias,
                                            purpose=item["role"], payload=payload, execution=item_identity,
                                            input_tokens=512, resource_counts={"items": 1},
                                            language=item["language"])
                            input_sha = candidate_input_digest(preset, [text], query=item_query)
                            started_ns = time.perf_counter_ns()
                            with auxiliary_call(model=NOMIC_V2_MOE_MODEL, kind="embedding", input_tokens=512):
                                heldout_dispatched = True
                                part = owner.embed([text], query=item_query, deadline=deadline, should_stop=stop)
                            if not _positive_vectors(part, receipt, 1, device="cpu"):
                                raise NomicOwnerError("Nomic CPU held-out vector identity mismatch")
                            completed_ns = time.perf_counter_ns()
                            heldout_rows.append({
                                "request_id": item["request_id"], "role": item["role"],
                                "language": item["language"], "input_sha256": input_sha,
                                "started_ns": started_ns, "completed_ns": completed_ns,
                                "latency_ms": (completed_ns - started_ns) / 1e6,
                                "owner_identity_sha256": owner_sha, "result_verified": True})
                            heldout_vectors.append({"request_id": item["request_id"], "role": item["role"],
                                                    "language": item["language"],
                                                    "embedding": part["embeddings"][0]})
                            item["text"] = ""
                        heldout_memory = owner.cpu_heldout_memory_snapshot(deadline, stop)
                        if heldout_memory.get("process_identity") != process_identity_value:
                            raise NomicOwnerError("Nomic CPU held-out owner changed")
                    elif document_splitter is not None:
                        chunks = _certified_nomic_document_chunks(
                            owner, texts, document_splitter, retrieval_route, stop)
                    else:
                        for start in range(0, len(texts), NOMIC_CPU_HTTP_BATCH_SIZE):
                            if stop():
                                raise NomicOwnerError("Nomic CPU request expired")
                            batch = texts[start:start + NOMIC_CPU_HTTP_BATCH_SIZE]
                            payload = {"model": preset.alias, "input": prefixed[start:start + len(batch)],
                                       "encoding_format": "float", "embd_normalize": 2}
                            upper = 512 * len(batch)
                            identity = auxiliary_identity(model_digest=receipt["model_digest"], provider="llama_cpp",
                                    device="cpu", payload=payload, contract=NOMIC_OWNED_EXECUTION_PROTOCOL,
                                    runtime_version=receipt["build_info"], quantization="Q5_K_M")
                            admit_auxiliary(config, kind="embedding", model=preset.alias, purpose=purpose,
                                            payload=payload, execution=identity, input_tokens=upper,
                                            resource_counts={"items": len(batch)}, language=language)
                            with auxiliary_call(model=NOMIC_V2_MOE_MODEL, kind="embedding", input_tokens=upper):
                                part = owner.embed(batch, query=query, deadline=deadline, should_stop=stop)
                            if not _positive_vectors(part, receipt, len(batch), device="cpu"):
                                raise NomicOwnerError("Nomic CPU vector identity mismatch")
                            vectors.extend(part["embeddings"])
                runtime_receipt = owner.cpu_runtime_receipt
                if runtime_receipt is None or not lease.lost.is_set():
                    raise NomicOwnerError("Nomic CPU cleanup receipt unavailable")
                if retrieval_route is not None:
                    # The lease has drained. Recheck authorization and the live
                    # owner evidence before publishing either chunks or vectors.
                    try:
                        proof = parse_nomic_cpu_runtime_receipt(
                            runtime_receipt, expected_host_fingerprint=runtime["host_fingerprint"])
                        current = (
                            proof.capacity_lease_receipt_id == lease.lease_id
                            and proof.process_generation == lease.generation
                            and proof.runtime_fingerprint == retrieval_route["runtime_fingerprint"]
                            and proof.runtime_manifest_sha256 == retrieval_route["cpu_runtime_manifest_sha256"]
                            and proof.cpu_capabilities_sha256 == retrieval_route["cpu_capabilities_sha256"]
                            and nomic_cpu_runtime_files_current(runtime)
                            and retrieval_route == qualified_nomic_retrieval_route(
                                embedder.config, operation=purpose, language=language)
                            and not stop(released=True))
                    except (AttributeError, KeyError, TypeError, ValueError, OSError, RuntimeError):
                        current = False
                    if not current:
                        return {"success": False, "error_code": "nomic_cpu_retrieval_result_unverified",
                                "cleanup_confirmed": True, "terminal": True, "retryable": False,
                                "production_authorized": False, "fallback": False}
                if cpu_heldout_workload is not None:
                    if heldout_memory is None or heldout_ready_ns <= heldout_cold_started_ns:
                        raise NomicOwnerError("Nomic CPU held-out measurement missing")
                    from datetime import datetime, timezone
                    runtime_receipt = owner.cpu_runtime_receipt
                    if runtime_receipt is None or not lease.lost.is_set():
                        raise NomicOwnerError("Nomic CPU held-out cleanup receipt unavailable")
                    if (stop(released=True) or not nomic_cpu_runtime_files_current(runtime)
                            or runtime_receipt.get("capacity_lease_receipt_id") != lease.lease_id
                            or runtime_receipt.get("process_generation") != lease.generation
                            or runtime_receipt.get("cpu_capabilities_sha256") != runtime.get("cpu_capabilities_sha256")
                            or runtime_receipt.get("runtime_manifest_sha256") != runtime.get("runtime_manifest_sha256")
                            or runtime_receipt.get("runtime_roster_sha256") != runtime.get("runtime_roster_sha256")
                            or runtime_receipt.get("runtime_fingerprint") != runtime.get("runtime_fingerprint")
                            or runtime_receipt.get("host_fingerprint") != runtime.get("host_fingerprint")):
                        raise NomicOwnerError("Nomic CPU held-out runtime identity changed")
                    terminal_ns = time.perf_counter_ns()
                    terminal = cpu_heldout_terminal_receipt(
                        run_id=cpu_heldout_workload["run_id"],
                        dataset_sha256=cpu_heldout_workload["dataset_sha256"],
                        runtime_receipt=runtime_receipt,
                        process_identity=heldout_memory["process_identity"],
                        cpu_capabilities=runtime["cpu_capabilities"],
                        cpu_capabilities_sha256=runtime["cpu_capabilities_sha256"],
                        measured_at=cpu_heldout_workload["started_at"],
                        valid_until=cpu_heldout_workload["valid_until"],
                        now=datetime.now(timezone.utc).isoformat(),
                        request_rows=heldout_rows,
                        preclose_peak_rss_bytes=heldout_memory["preclose_peak_rss_bytes"],
                        retained_job_peak_bytes=heldout_memory["retained_job_peak_bytes"],
                        cold_started_ns=heldout_cold_started_ns, ready_ns=heldout_ready_ns,
                        terminal_ns=terminal_ns)
                    result = {"success": True, "candidate_only": True, "production_authorized": False,
                              "device": "cpu", "run_id": cpu_heldout_workload["run_id"],
                              "dataset_sha256": cpu_heldout_workload["dataset_sha256"],
                              "host_fingerprint": runtime_receipt["host_fingerprint"],
                              "owner_receipt": runtime_receipt, "cpu_terminal_receipt": terminal,
                              "rankings_vectors": heldout_vectors, "cleanup_confirmed": True}
                elif runtime_candidate_only:
                    result = {"success": True, **receipt, "embeddings": vectors,
                              "backend": "llama_cpp", "device": "cpu",
                              "runtime_fingerprint": runtime_receipt["runtime_fingerprint"],
                              "runtime_manifest_sha256": runtime_receipt["runtime_manifest_sha256"],
                              "cpu_runtime_receipt": runtime_receipt,
                              "candidate_only": True, "production_authorized": False,
                              "qualification": False, "embedding_space_id": None,
                              "cleanup_confirmed": True, "cache_hits": 0, "computed": len(texts)}
                elif chunks is not None:
                    result = {"success": True,
                              "embedding_space_id": retrieval_route["embedding_space_id"],
                              "runtime_fingerprint": retrieval_route["runtime_fingerprint"],
                              "qualification_id": retrieval_route["qualification_id"],
                              "chunks": chunks, "cleanup_confirmed": True}
                else:
                    result = production_embedding_result(
                        retrieval_route, {"nomic_cpu_runtime_receipt": runtime_receipt}, vectors)
                    result["cpu_process_generation"] = runtime_receipt["process_generation"]
                    result["cpu_launch_receipt_id"] = runtime_receipt["launch_receipt_id"]
                    result["cpu_cleanup_receipt_id"] = runtime_receipt["cleanup_receipt_id"]
                    result["cpu_runtime_manifest_sha256"] = runtime_receipt["runtime_manifest_sha256"]
    except _CandidateShadowCallbackFinished:
        pass
    except (AuxiliaryAdmissionError, BudgetExceededError) as error:
        if (cpu_heldout_workload is not None and owner is not None
                and not (lease.lost.is_set() and owner._job_closed and owner._marker_cleaned)):
            result = _rejection("nomic_cpu_heldout_measurement_unavailable", unknown=True)
        else:
            result = error.result()
    except (NomicOwnerError, OSError, RuntimeError, TypeError, ValueError, OverflowError, KeyError, AttributeError):
        if cpu_heldout_workload is not None:
            cleanup_confirmed = (owner is None or (lease.lost.is_set()
                                  and owner._job_closed and owner._marker_cleaned))
            result = _rejection("nomic_cpu_heldout_measurement_unavailable", unknown=not cleanup_confirmed)
        else:
            result = _rejection("nomic_cpu_runtime_failed")
    finally:
        if (shadow_candidate and owner is not None and not owner.cleanup_event.is_set()
                and getattr(owner, "_managed_process", None) is None):
            try:
                owner.close()
            except Exception:
                pass
        if cpu_heldout_workload is not None:
            for item in cpu_heldout_workload.get("requests", []):
                if type(item) is dict:
                    item["text"] = ""
        if owner is None:
            lease.release(cleanup_confirmed=True)
        elif embedder._nomic_candidate_owner is owner:
            if lease.lost.is_set():
                embedder._nomic_candidate_owner = None
            else:
                embedder._nomic_candidate_hold = True
                if cpu_heldout_workload is None:
                    result = _rejection("nomic_cpu_cleanup_unconfirmed", unknown=True)
            embedder._nomic_candidate_active = False
    if (cpu_heldout_workload is not None and owner is not None
            and type(result) is dict and result.get("success") is not True):
        # Owner startup is already work, even before the first embedding call.
        result.pop("operation_not_started", None)
        if heldout_dispatched:
            result.pop("request_not_sent", None)
        if (lease.lost.is_set() and owner._job_closed and owner._marker_cleaned
                and not result.get("cleanup_unconfirmed")):
            result["cleanup_confirmed"] = True
    if shadow_candidate and owner is not None and type(result) is dict and lease.lost.is_set():
        from .rag_outcomes import released_shadow_result
        return released_shadow_result(result, stopped=stop(released=True))
    return result if type(result) is dict else _rejection("nomic_cpu_runtime_failed")
