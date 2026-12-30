"""Explicit runtime-only Nomic candidate. Never an ordinary RAG/cache route."""
from __future__ import annotations

import math
import os
import re
import threading
import time
from typing import Any

from .nomic_contract import NOMIC_V2_MOE_MODEL, is_nomic_v2_moe_model
from .nomic_managed_preset import (
    NOMIC_Q5_SHA256, NOMIC_HTTP_BATCH_SIZE,
    managed_nomic_preset, nomic_tokenize_payload, validate_managed_nomic_space,
)


def native_nomic_requested(backend: Any, model: Any) -> bool:
    return (type(backend) is str and backend.strip().casefold() in {"llama_cpp", "gguf"}
            and isinstance(model, str) and is_nomic_v2_moe_model(model))


def native_nomic_candidate_required() -> dict[str, Any]:
    return {"success": False, "error_code": "nomic_native_runtime_candidate_only",
            "error": "Native Nomic requires an explicitly qualified owned runtime candidate; ordinary retrieval is not active.",
            "operation_not_started": True, "request_not_sent": True, "terminal": True, "retryable": False}


def _rejection(code: str, *, unknown: bool = False) -> dict[str, Any]:
    result = {"success": False, "error_code": code, "terminal": not unknown, "retryable": False,
              "candidate_only": True, "production_authorized": False}
    if unknown:
        result.update(outcome_unknown=True, cleanup_unconfirmed=True)
    else:
        result.update(operation_not_started=True, request_not_sent=True)
    return result


def _positive_vectors(result: Any, receipt: dict[str, Any], count: int) -> bool:
    if (type(result) is not dict or result.get("success") is not True
            or any(result.get(key) != value for key, value in receipt.items())
            or result.get("embedding_backend") != "llama_cpp" or result.get("embedding_device") != "cuda:0"
            or any(key in result and result[key] is not False for key in
                   ("outcome_unknown", "cleanup_unconfirmed", "in_progress", "partial", "cancelled", "timed_out"))):
        return False
    vectors = result.get("embeddings")
    return (type(vectors) is list and len(vectors) == count and all(
        type(row) is list and len(row) == 256 and all(type(value) in (int, float) and math.isfinite(value) for value in row)
        for row in vectors))


def run_nomic_runtime_candidate(embedder: Any, texts: list[str], *, expected_model_digest: str,
                                expected_backend: Any, expected_device: Any, query: bool,
                                priority: int, wait_timeout_seconds: Any, cancel_event: Any, language: str) -> dict[str, Any]:
    """One explicit, uncached benchmark request; returns only after positive drain."""
    return _run_owned_nomic(embedder, texts, expected_model_digest=expected_model_digest,
                            expected_backend=expected_backend, expected_device=expected_device,
                            query=query, priority=priority, wait_timeout_seconds=wait_timeout_seconds,
                            cancel_event=cancel_event, language=language)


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


def _run_owned_nomic(embedder: Any, texts: list[str], *, expected_model_digest: str,
                     expected_backend: Any, expected_device: Any, query: bool,
                     priority: int, wait_timeout_seconds: Any, cancel_event: Any, language: str,
                     retrieval_route: dict[str, Any] | None = None,
                     document_splitter: Any = None,
                     measurement_workload: Any = None,
                     measurement_target: tuple[str, str] | None = None) -> dict[str, Any]:
    """One actual owner session shared by distinct candidate and admitted retrieval calls.

    The caller cannot manufacture a production route by changing a result flag.
    Re-resolve the current qualified route before admission and after terminal
    cleanup. Ordinary vectors are issued only for a positively bound route.
    """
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
    if projected_measurement and (not measured or type(measurement_target) is not tuple
                                  or len(measurement_target) != 2 or any(type(v) is not str for v in measurement_target)):
        return _rejection("nomic_candidate_measurement_target_invalid")
    if measured:
        from .nomic_candidate_workload import NomicMeasuredWorkload

        if type(measurement_workload) is not NomicMeasuredWorkload or production or document_splitter is not None:
            return _rejection("nomic_candidate_invalid_or_unqualified")
        first = measurement_workload.requests[0]
        if (texts != first["texts"] or query is not (first["role"] == "query")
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
    else:
        incumbent_valid = (embedder.backend == "llama_cpp" and embedder.device == "cuda:0"
                           and embedder.model_name == NOMIC_V2_MOE_MODEL)
    if (expected_backend != "llama_cpp" or expected_device != "cuda:0"
            or expected_model_digest != NOMIC_Q5_SHA256 or not incumbent_valid
            or type(query) is not bool or type(priority) is not int
            or type(language) is not str or not language or language != language.strip()
            or len(language) > 64 or any(ord(char) < 32 for char in language)
            or type(wait_timeout_seconds) not in (int, float)
            or not 0 < wait_timeout_seconds <= (600 if measured else 30)
            or type(texts) is not list or not 1 <= len(texts) <= 1024):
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
        if projected_measurement:
            config = nomic_cuda_measurement_owner_config(live_config, model_dir=measurement_target[0],
                                                        url=measurement_target[1])
            owner_state_dir = config["server"]["state_dir"]
            logical = NOMIC_V2_MOE_MODEL
        if production:
            from .nomic_managed_retrieval import qualified_nomic_retrieval_route
            from .nomic_retrieval_config import nomic_cuda_owner_config
            if retrieval_route != qualified_nomic_retrieval_route(
                    config, operation="query" if query else "document", language=language):
                return _rejection("nomic_retrieval_qualification_unavailable")
            config = nomic_cuda_owner_config(config)
            owner_state_dir = config["server"]["state_dir"]
        settings = config["llama_cpp"]
        preset = managed_nomic_preset(logical, settings["models"][logical], settings)
        if preset is None:
            return _rejection("nomic_candidate_preset_unavailable")
        validate_managed_nomic_space(config, preset)
        # Exact prefix validation before admission, without running a tokenizer.
        prefixed = [nomic_tokenize_payload(preset, text, query=query)["content"] for text in selected]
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
                    or (measured and not current_route())):
                return True
            check_auxiliary_budget("Nomic runtime candidate")
            return False
        except (BudgetExceededError, AuxiliaryAdmissionError, AttributeError, RuntimeError):
            return True

    def current_route() -> bool:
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
            from .nomic_managed_retrieval import qualified_nomic_retrieval_route
            from .nomic_retrieval_config import nomic_cuda_owner_config
            current_owner_config = nomic_cuda_owner_config(embedder.config)
            return (retrieval_route == qualified_nomic_retrieval_route(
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
                try:
                    reservation = (embedder._claim_nomic_measurement_gpu(config, measurement_target)
                                   if projected_measurement else embedder._claim_embedding_gpu(exclusive_only=True))
                    if (type(reservation) is not tuple or len(reservation) != 2
                            or type(reservation[0]) is not str or not re.fullmatch(r"[a-f0-9]{64}", reservation[0])
                            or type(reservation[1]) is not str or not re.fullmatch(r"[a-f0-9]{32}", reservation[1])):
                        result = _rejection("nomic_candidate_exclusive_reservation_unavailable")
                        cleanup = reservation is False or reservation is None
                    else:
                        token, generation = reservation
                        parent_owner = f"embedding:{os.getpid()}:{threading.get_ident()}"
                        with store.keepalive(token, generation, state="active") as lost:
                            lease = NomicExclusiveLease(store, token, generation, parent_owner, lost)
                            if not stop() and lease.current() and current_route():
                                owner = NomicManagedOwner(config, lease)
                                embedder._nomic_candidate_owner = owner
                                if measured:
                                    measurement_workload.before_start(owner, preset, budget, deadline, stop)
                                    # Native startup may now occur; never claim an unsent operation.
                                    inference_attempted = True
                                session = owner.measured_candidate_session if measured else owner.admitted_session
                                wire_options = ({"wire_encoding": measurement_workload.wire_encoding}
                                                if measured and measurement_workload.wire_encoding is not None else {})
                                with session(deadline, stop, **wire_options) as session_scope:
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
                                    if not current_route():
                                        raise NomicOwnerError("Nomic retrieval qualification changed")
                                    if measured:
                                        measurement_workload.run(owner, session_scope, receipt, preset, deadline, stop)
                                    elif document_splitter is not None:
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
                                                  "runtime_fingerprint": retrieval_route["runtime_fingerprint"],
                                                  "qualification_id": retrieval_route["qualification_id"]}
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
                                                inference_attempted = True
                                                part = owner.embed(batch, query=query, deadline=deadline, should_stop=stop)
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
                except (AuxiliaryAdmissionError, BudgetExceededError) as error:
                    result = error.result()
                except (NomicOwnerError, OSError, RuntimeError, TypeError, ValueError, OverflowError):
                    result = _rejection("nomic_candidate_measurement_unconfirmed" if measured
                                        else "nomic_candidate_runtime_failed")
                except (KeyError, AttributeError):
                    if not measured:
                        raise
                    result = _rejection("nomic_candidate_measurement_unconfirmed")
                finally:
                    try:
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
    from .nomic_managed_retrieval import qualified_nomic_retrieval_route

    try:
        config = embedder.config
        settings = config["llama_cpp"]
        entry = settings["models"][NOMIC_V2_MOE_MODEL]
        preset = managed_nomic_preset(NOMIC_V2_MOE_MODEL, entry, settings)
        if preset is None:
            raise ValueError("Nomic managed preset unavailable")
        retrieval_route = qualified_nomic_retrieval_route(
            config, operation="query" if query else "document", language=language)
        if (not isinstance(retrieval_route, dict)
                or any(not isinstance(retrieval_route.get(key), str) or not retrieval_route[key].strip()
                       for key in ("qualification_id", "paired_qualification_id", "embedding_space_id",
                                   "runtime_fingerprint", "host_fingerprint"))):
            raise ValueError("Nomic query/document retrieval qualification unavailable")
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
        expected_backend="llama_cpp", expected_device="cuda:0", query=query,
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
    if (result.get("success") is not True
            or result.get("model_digest") != NOMIC_Q5_SHA256
            or result.get("backend") != "llama_cpp"
            or result.get("device") != "cuda:0"
            or result.get("cleanup_confirmed") is not True
            or result.get("qualification_id") != retrieval_route["qualification_id"]
            or result.get("paired_qualification_id") != retrieval_route["paired_qualification_id"]
            or result.get("host_fingerprint") != retrieval_route["host_fingerprint"]
            or result.get("runtime_fingerprint") != retrieval_route["runtime_fingerprint"]
            or result.get("embedding_space_id") != retrieval_route["embedding_space_id"]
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
        "device": "cuda:0",
        "embedding_backend": "llama_cpp",
        "embedding_device": "cuda:0",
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
