"""Runtime validation and bounded accounting for auxiliary inference.

Adapters describe the actual immutable model, provider, device and final input.
This module validates server-selected routes without turning optional model
qualification receipts into a runtime gate.
"""
from __future__ import annotations

from collections.abc import Callable, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from functools import lru_cache
import hashlib
import importlib.metadata
import json
import sys
from typing import Any, Iterator, NoReturn, TypeGuard

from .budget import estimate_tokens
from .model_capability_matrix import execution_settings_identity
from .request_budget import BudgetExceededError, current_execution_budget

_AUXILIARY_BOUNDARY: ContextVar[tuple[Mapping[str, Any], str] | None] = ContextVar("auxiliary_boundary", default=None)


def auxiliary_result_is_terminal(result: Any) -> bool:
    """Whether a returned auxiliary result permits releasing request capacity."""
    if not isinstance(result, dict):
        return False
    uncertainty_flags = (
        "outcome_unknown", "timed_out", "cancelled", "preempted",
        "cleanup_unconfirmed", "_lah_partial_response", "in_progress",
        "output_truncated", "partial",
    )
    return (
        (type(result.get("success")) is bool or result.get("operation_not_started") is True)
        and not any(key in result and result[key] is not False for key in uncertainty_flags)
    )


_AUXILIARY_PURPOSES = {
    "embedding": frozenset({"document", "query"}),
    "reranking": frozenset({"relevance"}),
}
_AUXILIARY_IDENTITY_FIELDS = (
    "model_digest", "provider", "device", "runtime_version", "quantization",
    "tokenizer_digest", "template_digest", "prompt_contract", "recipe_version",
    "stop_contract", "execution_settings_hash",
)


@contextmanager
def auxiliary_boundary(config: Mapping[str, Any], purpose: str) -> Iterator[None]:
    token = _AUXILIARY_BOUNDARY.set((config, purpose))
    try:
        yield
    finally:
        _AUXILIARY_BOUNDARY.reset(token)


def admit_auxiliary_attempt(runtime: Any, payload: Mapping[str, Any], attempt: int, *,
                            observed_identity: dict[str, Any] | None = None) -> dict[str, Any] | None:
    """Final Ollama /api/embed handoff. Return None on admission, otherwise a result."""
    boundary = _AUXILIARY_BOUNDARY.get()
    config = boundary[0] if boundary else getattr(runtime, "config", {})
    if not isinstance(payload, Mapping):
        return _auxiliary_rejection("Embedding request payload must be an object.", "invalid_auxiliary_input")
    model = payload.get("model")
    if not _bounded_text(model):
        return _auxiliary_rejection("Auxiliary model name is invalid.", "invalid_auxiliary_model")
    purpose = boundary[1] if boundary is not None else "document"
    try:
        if not isinstance(config, Mapping):
            _reject_auxiliary("Auxiliary configuration is unavailable.", "invalid_auxiliary_config")
        if type(attempt) is not int or attempt < 1:
            _reject_auxiliary("Embedding attempt number is invalid.", "invalid_auxiliary_input")
        _validate_auxiliary_configuration(
            config, kind="embedding", model=model, purpose=purpose, require_configured_model=True,
        )
        check_auxiliary_budget("ollama embedding admission")
    except (AuxiliaryAdmissionError, BudgetExceededError) as error:
        return error.result()
    if (type(payload.get("input")) is list and not payload["input"]
            and set(payload) <= {"model", "input", "keep_alive"}
            and _bounded_text(payload.get("model"))
            and ("keep_alive" not in payload or _bounded_text(payload["keep_alive"])
                 or type(payload["keep_alive"]) is int)):
        # Ollama EmbedHandler returns an empty vector batch immediately after
        # model loading, before tokenization/encoding. Keep this exemption
        # narrower than an empty text: [""] still requires admission.
        return None
    if boundary is None:
        return _auxiliary_rejection(
            "Auxiliary inference requires a server-owned task boundary.",
            "auxiliary_boundary_missing",
        )
    try:
        texts = payload.get("input")
        if not isinstance(texts, list):
            _reject_auxiliary("Embedding input must be an explicit bounded text batch.", "invalid_auxiliary_input")
        input_tokens = auxiliary_tokens(texts)
        _validate_auxiliary_payload(
            kind="embedding", model=model, payload=payload, input_tokens=input_tokens,
            resource_counts={"items": len(texts)},
        )
        execution = ollama_auxiliary_execution(runtime, model, payload, "embedding-v1")
        admit_auxiliary(config, kind="embedding", model=model, purpose=boundary[1],
            payload=payload, execution=execution, input_tokens=input_tokens,
            resource_counts={"items": len(texts)})
        if observed_identity is not None:
            observed_identity["model_digest"] = execution.get("model_digest")
        if attempt > 1:
            budget = current_execution_budget()
            # Ordinary requests use the transport's bounded attempts/deadline.
            # Charge retries only when an enclosing caller supplied a budget.
            if budget is not None:
                budget.reserve(model, input_tokens, 0, kind="embedding", retry=True).complete()
        return None
    except (AuxiliaryAdmissionError, BudgetExceededError) as error:
        return error.result()


class AuxiliaryAdmissionError(RuntimeError):
    def __init__(self, result: Mapping[str, Any]):
        self._result = dict(result)
        super().__init__(str(result.get("error", "auxiliary inference was not admitted")))

    def result(self) -> dict[str, Any]:
        return dict(self._result)


def _auxiliary_rejection(reason: str, code: str = "invalid_auxiliary_request") -> dict[str, Any]:
    return {
        "success": False, "error_code": code, "error": reason,
        "terminal": True, "retryable": False, "operation_not_started": True,
    }


def _reject_auxiliary(reason: str, code: str = "invalid_auxiliary_request") -> NoReturn:
    raise AuxiliaryAdmissionError(_auxiliary_rejection(reason, code))


def _bounded_text(value: Any) -> TypeGuard[str]:
    return (
        type(value) is str and bool(value.strip()) and value == value.strip()
        and not any(ord(char) < 32 for char in value)
    )


def _valid_input_text(value: Any) -> bool:
    return type(value) is str and bool(value.strip()) and "\x00" not in value


def _execution_envelope_sha256(execution: Mapping[str, Any]) -> str:
    envelope = {key: execution.get(key) for key in _AUXILIARY_IDENTITY_FIELDS}
    return hashlib.sha256(canonical_json(envelope).encode("utf-8")).hexdigest()


def _configured_model(config: Mapping[str, Any], kind: str) -> str:
    models = config.get("models", {})
    if not isinstance(models, Mapping):
        _reject_auxiliary("Configured auxiliary model settings are invalid.", "invalid_auxiliary_config")
    key, default = {
        "embedding": ("embedding", "qwen3-embedding:0.6b"),
        "reranking": ("reranker", "BAAI/bge-reranker-base"),
    }[kind]
    # An explicitly empty setting disables the route. Only an absent key
    # receives the portable default.
    value = models.get(key, default)
    if not _bounded_text(value):
        _reject_auxiliary("Configured auxiliary model name is invalid.", "invalid_auxiliary_config")
    return value


def _validate_auxiliary_configuration(
    config: Mapping[str, Any], *, kind: str, model: str, purpose: str,
    require_configured_model: bool,
) -> None:
    purposes = _AUXILIARY_PURPOSES.get(kind)
    if purposes is None or type(purpose) is not str or purpose not in purposes:
        _reject_auxiliary("Unsupported auxiliary task or purpose.", "unsupported_auxiliary_task")
    if not _bounded_text(model):
        _reject_auxiliary("Auxiliary model name is invalid.", "invalid_auxiliary_model")
    configured = _configured_model(config, kind)
    if require_configured_model and model != configured:
        _reject_auxiliary("Auxiliary model does not match the configured route.", "auxiliary_model_mismatch")
    if kind == "reranking" and model != configured:
        _reject_auxiliary("Reranker model does not match the configured route.", "auxiliary_model_mismatch")
    models = config.get("models", {})
    backend_key = "embedding_backend" if kind == "embedding" else "reranker_backend"
    device_key = "embedding_device" if kind == "embedding" else "reranker_device"
    for key in (backend_key, device_key):
        value = models.get(key, "auto")
        if value not in (None, "", "auto") and not _bounded_text(value):
            _reject_auxiliary("Auxiliary backend or device setting is invalid.", "invalid_auxiliary_config")
    features = config.get("features", {})
    if not isinstance(features, Mapping):
        _reject_auxiliary("Auxiliary feature settings are invalid.", "invalid_auxiliary_config")
    feature_names = ("rag", "local_models") if kind == "embedding" else ("rag", "local_models", "reranker")
    for feature in feature_names:
        value = features.get(feature, True)
        if type(value) is not bool:
            _reject_auxiliary(f"Auxiliary feature setting {feature} is invalid.", "invalid_auxiliary_config")
        if not value:
            _reject_auxiliary(f"Auxiliary feature {feature} is disabled.", "auxiliary_feature_disabled")


def _validate_auxiliary_payload(
    *, kind: str, model: str, payload: Mapping[str, Any], input_tokens: int,
    resource_counts: Mapping[str, int],
) -> None:
    # Provider adapters handle tokenization and batch limits. Validate the final
    # shape and the counts used to charge this request before handing it off.
    if type(input_tokens) is not int or input_tokens < 1 or not isinstance(payload, Mapping):
        _reject_auxiliary("Invalid auxiliary payload or token count.", "invalid_auxiliary_input")
    items = payload.get("input")
    if not isinstance(items, list) or not items or payload.get("model", model) != model:
        _reject_auxiliary("Invalid auxiliary input or model.", "invalid_auxiliary_input")
    if kind == "embedding":
        count_key = "items"
        valid = all(_valid_input_text(text) for text in items)
    else:
        count_key = "candidates"
        valid = all(isinstance(pair, (list, tuple)) and len(pair) == 2
                    and all(_valid_input_text(text) for text in pair) for pair in items)
    if not valid or not isinstance(payload.get("options", {}), Mapping):
        _reject_auxiliary("Invalid auxiliary inputs or options.", "invalid_auxiliary_input")
    if (not isinstance(resource_counts, Mapping) or type(resource_counts.get(count_key)) is not int
            or resource_counts != {count_key: len(items)}):
        _reject_auxiliary("Auxiliary item count does not match its payload.", "invalid_auxiliary_count")
    try:
        canonical_json(payload)
    except (TypeError, ValueError, UnicodeError, RecursionError):
        _reject_auxiliary("Auxiliary payload is not valid JSON.", "invalid_auxiliary_input")


def canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


@lru_cache(maxsize=32)
def _process_distribution_version(package: str, lookup: Callable[[str], str]) -> str:
    """The process runtime version is static; retry only missing distributions."""
    version = lookup(package)
    if not isinstance(version, str) or not version.strip():
        raise importlib.metadata.PackageNotFoundError(package)
    return version


def auxiliary_identity(
    *, model_digest: Any, provider: str, device: str, payload: Mapping[str, Any],
    contract: str, runtime_version: str | None = None, prompt: str = "",
    quantization: str = "provider-default", tokenizer_digest: str | None = None,
) -> dict[str, Any]:
    """Describe a versioned adapter recipe bound to immutable artifact bytes.

Local snapshot revisions bind both tokenizer and weights. Backends with an
independent tokenizer must provide its observed digest explicitly.
    """
    if runtime_version is None:
        package = {"torch": "torch", "sentence-transformers": "sentence-transformers",
                   "openvino": "openvino", "onnx-cpu": "onnxruntime",
                   "onnx-cuda": "onnxruntime-gpu", "onnx-directml": "onnxruntime-directml"}.get(provider)
        # Vendor ORT distributions expose the same already-loaded runtime
        # module, even when their distribution names differ (e.g. Vitis AI).
        if str(provider).startswith("onnx-"):
            version = getattr(sys.modules.get("onnxruntime"), "__version__", None)
            if isinstance(version, str) and version.strip():
                runtime_version = version
        if runtime_version is None:
            try:
                runtime_version = (_process_distribution_version(package, importlib.metadata.version)
                                   if package else None)
            except importlib.metadata.PackageNotFoundError:
                runtime_version = None
    identity = {
        "model_digest": model_digest, "provider": provider, "device": device,
        "runtime_version": runtime_version, "quantization": quantization,
        "tokenizer_digest": tokenizer_digest or model_digest,
        "template_digest": hashlib.sha256(prompt.encode("utf-8")).hexdigest(),
        "prompt_contract": contract, "recipe_version": "auxiliary-v1",
        "stop_contract": "no-generated-tokens-v1",
        "execution_settings_hash": execution_settings_identity(payload),
    }
    identity["execution_envelope_sha256"] = _execution_envelope_sha256(identity)
    return identity


def ollama_auxiliary_execution(runtime: Any, model: str, payload: Mapping[str, Any], contract: str) -> dict[str, Any]:
    """Observe the model identity without requiring a resident model."""
    check_auxiliary_budget("auxiliary backend identity")
    try:
        digest = runtime.model_digest(model)
        version = runtime.version()
        options = payload.get("options", {})
        device = "cpu" if isinstance(options, Mapping) and options.get("num_gpu") == 0 else ""
    except (BudgetExceededError, AuxiliaryAdmissionError):
        raise
    except Exception:
        digest, version, device = None, None, ""
    return auxiliary_identity(model_digest=digest, provider="ollama", device=device,
        runtime_version=version, payload=payload, contract=contract)


def admit_auxiliary(
    config: Mapping[str, Any], *, kind: str, model: str, purpose: str,
    payload: Mapping[str, Any], execution: Mapping[str, Any],
    input_tokens: int, resource_counts: Mapping[str, int],
    language: str = "en", domain: str = "retrieval",
) -> dict[str, Any]:
    """Validate the actual final auxiliary route, including completed cache hits."""
    check_auxiliary_budget(kind)
    _validate_auxiliary_configuration(
        config, kind=kind, model=model, purpose=purpose, require_configured_model=False,
    )
    if domain != "retrieval":
        _reject_auxiliary("Auxiliary task domain is invalid.", "unsupported_auxiliary_task")
    if (type(language) is not str or not language or language != language.strip()
            or len(language) > 64 or any(ord(char) < 32 for char in language)):
        _reject_auxiliary("Auxiliary language is invalid.", "invalid_auxiliary_input")
    _validate_auxiliary_payload(
        kind=kind, model=model, payload=payload, input_tokens=input_tokens,
        resource_counts=resource_counts,
    )
    if not isinstance(execution, Mapping):
        _reject_auxiliary("Actual auxiliary execution identity is unavailable.", "auxiliary_identity_unavailable")
    for key in ("provider", "device", "runtime_version"):
        # Ollama selects its device when loading the model. A cold embedding
        # request has no placement to observe yet; the model digest still
        # identifies the vector space and Ollama owns resource admission.
        if (key == "device" and kind == "embedding" and execution.get("provider") == "ollama"
                and execution.get("device") == ""):
            continue
        if not _bounded_text(execution.get(key)):
            _reject_auxiliary("Actual auxiliary model identity or device is unavailable.", "auxiliary_identity_unavailable")
    if execution.get("execution_settings_hash") != execution_settings_identity(payload):
        _reject_auxiliary("Actual auxiliary settings changed before handoff.", "auxiliary_settings_changed")
    expected_envelope = _execution_envelope_sha256(execution)
    if execution.get("execution_envelope_sha256") != expected_envelope:
        _reject_auxiliary("Actual auxiliary execution identity changed before handoff.", "auxiliary_identity_changed")
    digest = execution.get("model_digest")
    # Scores are request-local when the reranker has no cacheable revision.
    # Embeddings, in contrast, must identify the vector space before storage.
    if kind == "reranking" and digest is None:
        return {"success": True, "qualification": {}}
    if not _bounded_text(digest):
        _reject_auxiliary("Actual model digest is unavailable.", "auxiliary_identity_unavailable")
    digest_value = digest.removeprefix("sha256:")
    if len(digest_value) not in {40, 64} or any(char not in "0123456789abcdefABCDEF" for char in digest_value):
        _reject_auxiliary("Actual auxiliary model digest is invalid.", "auxiliary_identity_unavailable")
    return {"success": True, "qualification": {}}


def auxiliary_preflight(config: Mapping[str, Any], *, kind: str, model: str, purpose: str) -> None:
    """Validate configured model route before cold setup without requiring a receipt."""
    check_auxiliary_budget(kind + " setup")
    _validate_auxiliary_configuration(
        config, kind=kind, model=model, purpose=purpose, require_configured_model=True,
    )


def check_auxiliary_budget(stage: str) -> None:
    from .client import CURRENT_REQUEST_CANCEL_EVENT
    from .async_jobs import current_job_should_stop

    budget = current_execution_budget()
    cancel = CURRENT_REQUEST_CANCEL_EVENT.get()
    if (cancel is not None and cancel.is_set()) or current_job_should_stop():
        raise BudgetExceededError("cancelled", budget)
    if budget is not None:
        budget.check(stage)
    else:
        from .monotonic_deadline import current_deadline

        deadline = current_deadline()
        if deadline is not None and deadline.is_expired:
            raise BudgetExceededError("deadline", budget)


def auxiliary_tokens(payload: Any) -> int:
    return estimate_tokens(canonical_json(payload))


def reject_auxiliary_model_input_too_long() -> None:
    """Retain the same typed rejection for exact adapter token inventories."""
    _reject_auxiliary("The final auxiliary input would be truncated by its tokenizer or model.", "invalid_auxiliary_input")


def auxiliary_model_tokens(model: Any, inputs: list[Any], *, max_length: int | None = None) -> int:
    """Count with the loaded tokenizer; use a byte upper bound when isolated.

The fallback includes special-token headroom and cannot silently authorize a
truncating input using an optimistic character/token estimate.
    """
    tokenizer = getattr(model, "tokenizer", None)
    encode = getattr(tokenizer, "encode", None)
    total = 0
    for item in inputs:
        parts = item if isinstance(item, (list, tuple)) else (item,)
        tokens = None
        if callable(encode):
            try:
                encoded = encode(str(parts[0]), text_pair=str(parts[1]) if len(parts) > 1 else None,
                                 add_special_tokens=True, truncation=False)
                if isinstance(encoded, (list, tuple)):
                    tokens = len(encoded)
            except Exception:
                pass
        if tokens is None:
            tokens = sum(len(str(part).encode("utf-8")) for part in parts) + 32
        if max_length is not None and tokens > max_length:
            reject_auxiliary_model_input_too_long()
        total += tokens
    return total


@contextmanager
def auxiliary_call(*, model: str, kind: str, input_tokens: int, retry: bool = False, completed: bool = True) -> Iterator[None]:
    """Reserve every physical batch, retaining its charge on failure or cancellation."""
    check_auxiliary_budget(kind)
    budget = current_execution_budget()
    ticket = budget.reserve(model, input_tokens, 0, kind=kind, retry=retry) if budget else None
    try:
        yield
    except BaseException:
        if ticket is not None:
            ticket.complete()
        raise
    else:
        if ticket is not None:
            ticket.complete(input_tokens=input_tokens, output_tokens=0, confirmed=True)
        if completed:
            check_auxiliary_budget(kind + " completion")


def auxiliary_timeout(default: float = 60.0) -> float:
    check_auxiliary_budget("auxiliary wait")
    from .monotonic_deadline import current_deadline

    deadline = current_deadline()
    return deadline.remaining_or_default(default) if deadline is not None else default


def run_auxiliary_shared(
    flight_group: Any, key: str, operation: Any, *, model: str, kind: str,
    batch_input_tokens: list[int], wait_timeout: float | None = None, drain_event: Any = None,
    cancel_event: Any | None = None,
) -> dict[str, Any]:
    """Separate subscriber allowance from the worker's bounded physical ledger."""
    from .client import CURRENT_REQUEST_CANCEL_EVENT
    from .async_jobs import capture_job_cancellation
    from .monotonic_deadline import MonotonicDeadline, deadline_scope
    from .request_budget import execution_budget_scope
    from .trace_context import current as current_trace_context

    inherited_cancel = CURRENT_REQUEST_CANCEL_EVENT.get()
    job_cancel = capture_job_cancellation()

    class SubscriptionCancellation:
        def is_set(self) -> bool:
            return bool(
                (inherited_cancel is not None and inherited_cancel.is_set())
                or (cancel_event is not None and cancel_event.is_set())
                or (job_cancel is not None and job_cancel())
            )

    budget = current_execution_budget()
    if budget is None:
        # Even direct callers need a bounded subscription and an owned worker.
        # The first subscriber must not run the operation synchronously.
        from .monotonic_deadline import current_deadline
        check_auxiliary_budget(kind + " subscription")
        deadline = current_deadline()
        wait = flight_group.default_timeout if wait_timeout is None else wait_timeout
        if deadline is not None:
            wait = min(wait, deadline.remaining_seconds)
        if wait <= 0:
            raise BudgetExceededError("deadline", None)

        def compute_unbudgeted(work: Any) -> dict[str, Any]:
            token = CURRENT_REQUEST_CANCEL_EVENT.set(work.cancel_event)
            try:
                with deadline_scope(MonotonicDeadline.from_deadline(work.deadline)):
                    try:
                        result = operation()
                    except (AuxiliaryAdmissionError, BudgetExceededError) as error:
                        result = error.result()
                    if not isinstance(result, dict):
                        return {"success": False, "error": "auxiliary backend returned an invalid result"}
                    if any(result.get(flag) for flag in ("outcome_unknown", "cleanup_unconfirmed", "in_progress")) and callable(drain_event):
                        event = drain_event()
                        if callable(getattr(event, "is_set", None)):
                            work.retain_until(event)
                    return result
            finally:
                CURRENT_REQUEST_CANCEL_EVENT.reset(token)

        result, _, _ = flight_group.get_or_compute_shared(
            key, compute_unbudgeted, work_timeout_seconds=flight_group.default_timeout,
            subscriber_timeout_seconds=wait, cancel_event=SubscriptionCancellation(),
            on_subscribe=lambda work: work.capture_trace_identity(current_trace_context()),
        )
        return result if isinstance(result, dict) else {"success": False, "error": "auxiliary backend returned an invalid result"}
    budget.check(kind + " subscription")
    compute_budget = budget.clone_for_compute()
    # Each subscriber admits exactly this batch plan. A shared physical worker
    # cannot silently add retry batches that its other subscribers never funded.
    compute_budget.narrow({"max_auxiliary_calls": len(batch_input_tokens),
                           "max_auxiliary_input_tokens": sum(batch_input_tokens), "max_retries": 0})
    tickets = []

    def subscribe(work: Any) -> None:
        tickets.extend(budget.reserve_auxiliary_batches(model, batch_input_tokens, kind=kind, shared_work_id=work.work_id))
        work.capture_trace_identity(current_trace_context())

    def compute(work: Any) -> dict[str, Any]:
        token = CURRENT_REQUEST_CANCEL_EVENT.set(work.cancel_event)
        try:
            with execution_budget_scope(compute_budget, independent=True), deadline_scope(MonotonicDeadline.from_deadline(work.deadline)):
                try:
                    result = operation()
                    if isinstance(result, dict) and result.get("success") is True and not any(result.get(flag) for flag in ("outcome_unknown", "cleanup_unconfirmed", "in_progress")):
                        check_auxiliary_budget(kind + " shared completion")
                except (AuxiliaryAdmissionError, BudgetExceededError) as error:
                    result = error.result()
                if isinstance(result, dict):
                    result = dict(result)
                    if any(result.get(flag) for flag in ("outcome_unknown", "cleanup_unconfirmed", "in_progress")) and callable(drain_event):
                        event = drain_event()
                        if callable(getattr(event, "is_set", None)):
                            work.retain_until(event)
                    result["physical_execution_budget"] = compute_budget.snapshot()
                    return result
                return {"success": False, "error": "auxiliary backend returned an invalid result"}
        finally:
            CURRENT_REQUEST_CANCEL_EVENT.reset(token)

    result, _, _ = flight_group.get_or_compute_shared(
        key, compute, work_timeout_seconds=compute_budget.deadline.remaining_seconds,
        subscriber_timeout_seconds=min(budget.deadline.remaining_seconds, wait_timeout) if wait_timeout is not None else budget.deadline.remaining_seconds,
        cancel_event=SubscriptionCancellation(), on_subscribe=subscribe,
    )
    for ticket in tickets:
        ticket.complete()
    return result if isinstance(result, dict) else {"success": False, "error": "auxiliary backend returned an invalid result"}
