"""Qualification and bounded accounting for retrieval and advisory inference.

Adapters describe the actual immutable model, provider, device and final input.
This module shares the capability matrix with generation; it never chooses a
larger model or turns a failed optional enrichment into a retrieval failure.
"""
from __future__ import annotations

from collections.abc import Mapping
from contextlib import contextmanager
from contextvars import ContextVar
import hashlib
import importlib.metadata
import json
from typing import Any, Iterator

from .budget import estimate_tokens
from .execution_admission import capability_rejection, installed_policy
from .model_capability_matrix import execution_settings_identity, load_execution_manifest, select_task_route
from .request_budget import BudgetExceededError, current_execution_budget

_AUXILIARY_BOUNDARY: ContextVar[tuple[Mapping[str, Any], str] | None] = ContextVar("auxiliary_boundary", default=None)


@contextmanager
def auxiliary_boundary(config: Mapping[str, Any], purpose: str) -> Iterator[None]:
    token = _AUXILIARY_BOUNDARY.set((config, purpose))
    try:
        yield
    finally:
        _AUXILIARY_BOUNDARY.reset(token)


def admit_auxiliary_attempt(runtime: Any, payload: Mapping[str, Any], attempt: int) -> dict[str, Any] | None:
    """Final Ollama /api/embed handoff. Return None on admission, otherwise a result."""
    boundary = _AUXILIARY_BOUNDARY.get()
    config = boundary[0] if boundary else getattr(runtime, "config", {})
    if not installed_policy(config):
        return None
    if (type(payload.get("input")) is list and not payload["input"]
            and set(payload) <= {"model", "input", "keep_alive"}
            and isinstance(payload.get("model"), str) and payload["model"].strip()):
        # Ollama EmbedHandler returns an empty vector batch immediately after
        # model loading, before tokenization/encoding. Keep this exemption
        # narrower than an empty text: [""] still requires admission.
        return None
    if boundary is None:
        return capability_rejection("Auxiliary inference requires a server-owned task boundary.")
    try:
        texts = payload.get("input")
        if not isinstance(texts, list) or not texts or not all(isinstance(text, str) for text in texts):
            return capability_rejection("Embedding input must be an explicit bounded text batch.")
        model = payload.get("model", "")
        execution = ollama_auxiliary_execution(runtime, model, payload, "embedding-v1")
        admit_auxiliary(config, kind="embedding", model=model, purpose=boundary[1],
            payload=payload, execution=execution, input_tokens=auxiliary_tokens(texts), resource_counts={"items": len(texts)})
        if attempt > 1:
            budget = current_execution_budget()
            if budget is None:
                return capability_rejection("The auxiliary request budget is unavailable.")
            budget.reserve(model, auxiliary_tokens(texts), 0, kind="embedding", retry=True).complete()
        return None
    except (AuxiliaryAdmissionError, BudgetExceededError) as error:
        return error.result()


class AuxiliaryAdmissionError(RuntimeError):
    def __init__(self, result: Mapping[str, Any]):
        self._result = dict(result)
        super().__init__(str(result.get("error", "auxiliary inference was not admitted")))

    def result(self) -> dict[str, Any]:
        return dict(self._result)


def canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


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
        try:
            runtime_version = importlib.metadata.version(package) if package else None
        except importlib.metadata.PackageNotFoundError:
            runtime_version = None
    return {
        "model_digest": model_digest, "provider": provider, "device": device,
        "runtime_version": runtime_version, "quantization": quantization,
        "tokenizer_digest": tokenizer_digest or model_digest,
        "template_digest": hashlib.sha256(prompt.encode("utf-8")).hexdigest(),
        "prompt_contract": contract, "recipe_version": "auxiliary-v1",
        "stop_contract": "no-generated-tokens-v1",
        "execution_settings_hash": execution_settings_identity(payload),
    }


def ollama_auxiliary_execution(runtime: Any, model: str, payload: Mapping[str, Any], contract: str) -> dict[str, Any]:
    """Observe the selected local backend; a configured tag is not provenance."""
    check_auxiliary_budget("auxiliary backend identity")
    try:
        digest = runtime.model_digest(model)
        version = runtime.version()
        details = runtime.request("/api/show", {"model": model}, timeout=auxiliary_timeout(2.0))
        options = payload.get("options", {})
        device = "cpu" if isinstance(options, Mapping) and options.get("num_gpu") == 0 else ""
        if not device:
            rows = runtime.loaded_model_details()
            for row in rows if isinstance(rows, list) else ():
                if row.get("name", row.get("model")) != model:
                    continue
                if isinstance(row.get("device"), str):
                    device = row["device"]
                elif type(row.get("size_vram")) is int and type(row.get("size")) is int and row["size"] > 0:
                    device = "gpu" if row["size_vram"] > 0 else "cpu"
                break
        quantization = details.get("details", {}).get("quantization_level", "") if isinstance(details, Mapping) else ""
        template = details.get("template", "") if isinstance(details, Mapping) else ""
    except (BudgetExceededError, AuxiliaryAdmissionError):
        raise
    except Exception:
        digest, version, device, quantization, template = None, None, "", "", ""
    return auxiliary_identity(model_digest=digest, provider="ollama", device=device,
        runtime_version=version, payload=payload, contract=contract,
        quantization=str(quantization), prompt=str(template))


def admit_auxiliary(
    config: Mapping[str, Any], *, kind: str, model: str, purpose: str,
    payload: Mapping[str, Any], execution: Mapping[str, Any],
    input_tokens: int, resource_counts: Mapping[str, int],
    language: str = "en", domain: str = "retrieval",
) -> dict[str, Any]:
    """Revalidate the exact final auxiliary route, including completed cache hits."""
    check_auxiliary_budget(kind)
    if not installed_policy(config):
        return {"success": True, "qualification": {}}
    if any(not isinstance(execution.get(key), str) or not execution[key].strip()
           for key in ("model_digest", "provider", "device", "runtime_version")):
        raise AuxiliaryAdmissionError(capability_rejection("The actual auxiliary model identity or device is unavailable."))
    if execution.get("execution_settings_hash") != execution_settings_identity(payload):
        raise AuxiliaryAdmissionError(capability_rejection("The actual auxiliary settings differ from the qualified execution."))
    manifest = load_execution_manifest(config)
    tasks = dict(manifest.get("tasks", {}))
    cell = dict(tasks.get(kind, {}))
    cell["routes"] = [route for route in cell.get("routes", ())
                      if route.get("device") == execution["device"]
                      and route.get("runtime_version") == execution["runtime_version"]]
    tasks[kind] = cell
    budget = current_execution_budget()
    selected = select_task_route(
        {**manifest, "tasks": tasks}, kind, purpose=purpose, language=language,
        domain=domain, modality={"embedding": "embedding", "reranking": "ranking"}.get(kind, "text"), input_tokens=input_tokens, output_tokens=0,
        variant=model, execution=execution, resource_counts=resource_counts,
        max_total_ms=budget.deadline.remaining_seconds * 1000 if budget else None,
    )
    if selected is None:
        raise AuxiliaryAdmissionError(capability_rejection("No current qualification covers this exact auxiliary task and payload."))
    return {"success": True, "qualification": selected}


def auxiliary_preflight(config: Mapping[str, Any], *, kind: str, model: str, purpose: str) -> None:
    """Avoid cold model setup when no current task receipt could admit it."""
    check_auxiliary_budget(kind + " setup")
    if not installed_policy(config):
        return
    cell = load_execution_manifest(config).get("tasks", {}).get(kind, {})
    if not any(route.get("model") == model and route.get("purpose") == purpose
               for route in cell.get("routes", ())):
        raise AuxiliaryAdmissionError(capability_rejection("The requested auxiliary task has no current qualified route."))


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
            raise AuxiliaryAdmissionError(capability_rejection("The final auxiliary input would be truncated by its tokenizer or model."))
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

    budget = current_execution_budget()
    if budget is None:
        result, _ = flight_group.do(key, operation, timeout_seconds=wait_timeout, cancel_event=cancel_event)
        return result
    budget.check(kind + " subscription")
    compute_budget = budget.clone_for_compute()
    # Each subscriber admits exactly this batch plan. A shared physical worker
    # cannot silently add retry batches that its other subscribers never funded.
    compute_budget.narrow({"max_auxiliary_calls": len(batch_input_tokens),
                           "max_auxiliary_input_tokens": sum(batch_input_tokens), "max_retries": 0})
    tickets = []

    def subscribe(work: Any) -> None:
        tickets.extend(budget.reserve_auxiliary_batches(model, batch_input_tokens, kind=kind, shared_work_id=work.work_id))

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

    inherited_cancel = CURRENT_REQUEST_CANCEL_EVENT.get()
    job_cancel = capture_job_cancellation()

    class SubscriptionCancellation:
        def is_set(self) -> bool:
            return bool(
                (inherited_cancel is not None and inherited_cancel.is_set())
                or (cancel_event is not None and cancel_event.is_set())
                or (job_cancel is not None and job_cancel())
            )

    result, _, _ = flight_group.get_or_compute_shared(
        key, compute, work_timeout_seconds=compute_budget.deadline.remaining_seconds,
        subscriber_timeout_seconds=min(budget.deadline.remaining_seconds, wait_timeout) if wait_timeout is not None else budget.deadline.remaining_seconds,
        cancel_event=SubscriptionCancellation(), on_subscribe=subscribe,
    )
    for ticket in tickets:
        ticket.complete()
    return result
