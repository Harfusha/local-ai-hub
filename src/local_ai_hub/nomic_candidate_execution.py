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
    """One explicit, uncached benchmark request; returns only after positive drain.

    No ordinary embedding-space ID is issued. An enclosing server/caller budget
    must exist. Retain the original native owner on any cleanup uncertainty.
    """
    from .auxiliary_execution import (AuxiliaryAdmissionError, admit_auxiliary, auxiliary_call,
                                      auxiliary_identity, auxiliary_preflight, check_auxiliary_budget)
    from .model_lifecycle import acquire_locks
    from .monotonic_deadline import current_deadline
    from .nomic_managed_owner import (NOMIC_CUDA_ENGINE_SHA256, NOMIC_CUDA_BUILD,
                                      NOMIC_OWNED_EXECUTION_PROTOCOL, NomicExclusiveLease,
                                      NomicManagedOwner, NomicOwnerError)
    from .request_budget import BudgetExceededError, current_execution_budget

    if (expected_backend != "llama_cpp" or expected_device != "cuda:0"
            or expected_model_digest != NOMIC_Q5_SHA256 or embedder.backend != "llama_cpp"
            or embedder.device != "cuda:0" or embedder.model_name != NOMIC_V2_MOE_MODEL
            or type(query) is not bool or type(priority) is not int
            or type(language) is not str or not language or language != language.strip()
            or len(language) > 64 or any(ord(char) < 32 for char in language)
            or type(wait_timeout_seconds) not in (int, float)
            or not 0 < wait_timeout_seconds <= 30
            or type(texts) is not list or not 1 <= len(texts) <= 1024):
        return _rejection("nomic_candidate_invalid_or_unqualified")
    # Runtime-candidate input is bounded before any cold load or /tokenize.
    # This never truncates or changes text; production input policy unchanged.
    try:
        if any(type(text) is not str or not text.strip() or "\x00" in text
               or len(text.encode("utf-8")) > 65536 for text in texts):
            return _rejection("nomic_candidate_invalid_input")
        selected = list(texts)
        config = embedder.config
        settings = config["llama_cpp"]
        preset = managed_nomic_preset(embedder.model_name, settings["models"][embedder.model_name], settings)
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
            if time.monotonic() >= deadline or (cancel_event is not None and cancel_event.is_set()):
                return True
            check_auxiliary_budget("Nomic runtime candidate")
            return False
        except (BudgetExceededError, AuxiliaryAdmissionError, AttributeError, RuntimeError):
            return True

    if stop():
        return _rejection("nomic_candidate_cancelled_or_expired")
    try:
        auxiliary_preflight(config, kind="embedding", model=embedder.model_name, purpose=purpose)
        gate = embedder._embedding_gpu_gate
        # Same existing GPU gate order as ordinary local execution. Never
        # acquire encoder first and wait for the GPU gate behind another load.
        with gate.slot(priority, timeout=max(0.0, deadline - time.monotonic())):
            with acquire_locks((embedder._encoder_lock,), max(0.0, deadline - time.monotonic())) as acquired:
                if not acquired or stop():
                    return _rejection("nomic_candidate_busy_or_expired")
                if (embedder._model is not None or embedder._snapshot_pin is not None
                        or getattr(embedder, "_nomic_candidate_active", False)
                        or getattr(embedder, "_nomic_candidate_hold", False)
                        or getattr(embedder, "_nomic_candidate_owner", None) is not None):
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
                    reservation = embedder._claim_embedding_gpu(exclusive_only=True)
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
                            if not stop() and lease.current():
                                owner = NomicManagedOwner(config, lease)
                                embedder._nomic_candidate_owner = owner
                                with owner.admitted_session(deadline, stop):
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
                                    vectors = []
                                    for start in range(0, len(selected), NOMIC_HTTP_BATCH_SIZE):
                                        if stop():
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
                                            inference_attempted = True
                                            part = owner.embed(batch, query=query, deadline=deadline, should_stop=stop)
                                            if not _positive_vectors(part, receipt, len(batch)):
                                                raise NomicOwnerError("Nomic candidate vector identity mismatch")
                                            vectors.extend(part["embeddings"])
                                    result = {"success": True, **receipt, "embeddings": vectors,
                                              "backend": "llama_cpp", "device": "cuda:0",
                                              "candidate_only": True, "production_authorized": False,
                                              "qualification": False, "embedding_space_id": None,
                                              "cache_hits": 0, "computed": len(selected),
                                              "budget_input_token_upper_bound": 512 * len(selected)}
                        # Never publish result before exit from owned session.
                except (AuxiliaryAdmissionError, BudgetExceededError) as error:
                    result = error.result()
                except (NomicOwnerError, OSError, RuntimeError, TypeError, ValueError, OverflowError):
                    result = _rejection("nomic_candidate_runtime_failed")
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
                if result is None or stop():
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
                return result
    except (AuxiliaryAdmissionError, BudgetExceededError) as error:
        return {**error.result(), "candidate_only": True, "production_authorized": False}
    except TimeoutError:
        return _rejection("nomic_candidate_busy_or_expired")
