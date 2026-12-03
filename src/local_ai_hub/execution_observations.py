"""Physical-boundary adapters for the existing tuner, scheduler and breakers.

These helpers consume a current qualified route. They never qualify a model,
select a replacement backend, load weights or execute a calibration request.
"""
from __future__ import annotations

from collections.abc import Mapping
import hashlib
import json
import math
from typing import Any

from .llm_context_recovery import memory_allocation_error
from .model_capability_matrix import current_host_identity, execution_identity, execution_settings_identity
from .resilience import ExecutionCircuitAdmission


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        parsed = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return parsed if math.isfinite(parsed) and parsed >= 0 else None


def _hash(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def _endpoint(runtime: Any, model: str, provider: str) -> str | None:
    """Resolve existing serving configuration without health checks or handoff."""
    selected = runtime
    selector = getattr(runtime, "_runtime_for_model", None)
    if callable(selector):
        try:
            _tier, selected, _peer = selector(model)
        except (TypeError, ValueError, AttributeError):
            return None
    if provider.startswith("llama.cpp"):
        entry_reader = getattr(getattr(selected, "llama_cpp", None), "_entry", None)
        try:
            entry = entry_reader(model) if callable(entry_reader) else None
        except (TypeError, ValueError, AttributeError):
            return None
        endpoint = entry[1] if isinstance(entry, tuple) and len(entry) == 2 else None
    else:
        endpoint = getattr(selected, "base_url", None)
    return endpoint.rstrip("/") if isinstance(endpoint, str) and 0 < len(endpoint) <= 2048 and "\0" not in endpoint else None


def execution_context(
    config: Mapping[str, Any], runtime: Any, qualification: Mapping[str, Any] | None,
    payload: Mapping[str, Any], *, input_tokens: int, output_tokens: int,
    concurrency: int = 1, load_state: str = "warm",
) -> dict[str, Any] | None:
    """Bind observations to the final packed settings and verified local host."""
    if not isinstance(qualification, Mapping) or not isinstance(payload, Mapping):
        return None
    identity = execution_identity(qualification)
    options = payload.get("options")
    if identity is None or not isinstance(options, Mapping):
        return None
    try:
        if identity["execution_settings_hash"] != execution_settings_identity(payload):
            return None
    except (TypeError, ValueError):
        return None
    if (type(input_tokens) is not int or type(output_tokens) is not int
            or min(input_tokens, output_tokens) < 0 or type(concurrency) is not int or not 1 <= concurrency <= 1024
            or not isinstance(load_state, str) or load_state not in ("cold", "warm")):
        return None
    context_tokens = options.get("num_ctx")
    if type(context_tokens) is not int or not 1 <= context_tokens <= 2**24 or input_tokens + output_tokens > context_tokens:
        return None
    if options.get("num_predict") != output_tokens or type(options.get("num_predict")) is not int:
        return None
    model = payload.get("model")
    if not isinstance(model, str) or model != qualification.get("model"):
        return None
    performance = qualification.get("performance")
    if not isinstance(performance, Mapping):
        return None
    memory = performance.get("memory_budget_bytes")
    host = current_host_identity(config)
    if (qualification.get("host_id") != host or type(memory) is not int or not 1 <= memory <= 2**60
            or any(not isinstance(qualification.get(key), str) or not qualification[key]
                   for key in ("device", "runtime_version"))):
        return None
    endpoint = _endpoint(runtime, model, identity["provider"])
    if endpoint is None:
        return None
    exact = {**identity, "model": model, "host_id": host, "device": qualification["device"],
             "runtime_version": qualification["runtime_version"], "memory_budget_bytes": memory}
    shape = {"context_tokens": context_tokens, "concurrency": concurrency,
             "output_bucket": 0 if output_tokens == 0 else max(32, 1 << (output_tokens - 1).bit_length())}
    return {
        "identity": exact, "endpoint": endpoint, "resource_shape": _hash(shape),
        "input_tokens": input_tokens, "output_tokens": output_tokens, "context_tokens": context_tokens,
        "concurrency": concurrency, "load_state": load_state, "performance": dict(performance),
        "qualified_p95_total_ms": _number(qualification.get("p95_total_ms")),
    }


def _bucket(context: Mapping[str, Any]) -> dict[str, Any]:
    return {key: context[key] for key in ("input_tokens", "output_tokens", "context_tokens", "concurrency")}


def admit_execution_estimate(
    tuner: Any, context: Mapping[str, Any] | None, *, remaining_seconds: float, queue_ms: float | None = None,
) -> dict[str, Any]:
    """Check a known complete latency estimate without double-counting cold load.

    Sparse runtime buckets retain the reviewed host measurement as their baseline;
    they cannot replace it with an optimistic fast average. An unfinished attempt
    raises the conservative estimate until sustained healthy observations recover.
    """
    if context is None:
        return {"success": True, "scheduler_options": {}, "estimate": {"state": "unknown"}}
    remaining = _number(remaining_seconds)
    if remaining is None:
        return {"success": False, "incomplete": True, "terminal": True, "retryable": False,
                "operation_not_started": True, "error_code": "invalid_execution_deadline",
                "error": "A finite remaining execution deadline is required."}
    performance = context["performance"]
    estimate_reader = getattr(tuner, "execution_estimate", None)
    estimates = {}
    if callable(estimate_reader):
        for state in ("warm", "cold"):
            estimates[state] = estimate_reader(context["identity"], **_bucket(context), load_state=state)
    current = estimates.get(context["load_state"], {})
    measured = current.get("state") == "measured"
    known_total = _number(current.get("p95_total_ms")) if measured else context.get("qualified_p95_total_ms")
    source = "runtime_bucket" if measured else "qualified_host_envelope"
    if context["load_state"] == "warm" and not measured and performance.get("load_state") == "warm":
        known_total = _number(performance.get("p95_total_ms"))
    if known_total is None:
        return {"success": True, "scheduler_options": {}, "estimate": {"state": "unknown"}}
    unfinished = _number(current.get("unfinished_lower_bound_ms"))
    if current.get("state") == "degraded" and unfinished is not None:
        known_total = max(known_total, unfinished)
    measured_queue = (_number(current.get("p95_queue_ms")) if measured
                      else _number(performance.get("queue_p95_ms")))
    current_queue = _number(queue_ms)
    if queue_ms is not None and current_queue is None:
        return {"success": False, "incomplete": True, "terminal": True, "retryable": False,
                "operation_not_started": True, "error_code": "invalid_queue_measurement",
                "error": "The queue estimate must be finite and nonnegative."}
    if current_queue is not None:
        known_total += max(0.0, current_queue - (measured_queue or 0.0))
    estimate = {"state": current.get("state", "qualified_host_envelope"), "source": source,
                "p95_total_ms": known_total, "remaining_ms": remaining * 1000,
                "queue_ms": current_queue if current_queue is not None else measured_queue,
                "load_state": context["load_state"]}
    if known_total > remaining * 1000:
        return {"success": False, "incomplete": True, "terminal": True, "retryable": False,
                "operation_not_started": True, "error_code": "execution_estimate_exceeds_deadline",
                "error": "Measured queue, model load and inference do not fit the remaining request deadline.",
                "estimate": estimate, "scheduler_options": {}}
    scheduler_options = {}
    warm, cold = estimates.get("warm", {}), estimates.get("cold", {})
    if warm.get("state") == "measured":
        work_ms = _number(warm.get("p95_execution_ms"))
        validation_ms = _number(warm.get("p95_validation_ms")) or 0.0
        load_ms = (_number(cold.get("p95_load_ms")) if cold.get("state") == "measured"
                   else _number(performance.get("cold_load_p95_ms")))
        if work_ms is not None and work_ms + validation_ms > 0:
            scheduler_options = {"estimated_service_ms": work_ms + validation_ms,
                                 "estimated_load_ms": load_ms, "execution_scope": warm["scope_id"]}
    return {"success": True, "estimate": estimate, "scheduler_options": scheduler_options}


def begin_execution_recovery(breakers: Any, context: Mapping[str, Any] | None) -> ExecutionCircuitAdmission | None:
    if context is None:
        return None
    return breakers.allow_execution(
        context["identity"], endpoint=context["endpoint"], resource_shape=context["resource_shape"],
    )


def finish_execution_observation(
    tuner: Any, breakers: Any, context: Mapping[str, Any] | None, admission: ExecutionCircuitAdmission | None,
    result: Mapping[str, Any], elapsed_ms: float, *, physical_id: str,
    queue_ms: float = 0.0, validation_ms: float = 0.0,
    scheduler_timing: Mapping[str, Any] | None = None,
) -> bool:
    """Finish once inside the physical owner, even after its original caller leaves.

    With ``scheduler_timing``, ``elapsed_ms`` is backend wall time only. The
    scheduler's queue and separately measured preparation are added exactly once;
    its final peak concurrency and verified cold/warm state own the runtime bucket.
    """
    if context is None or not isinstance(result, Mapping):
        return False
    shared = result.get("shared_work")
    reused = bool(result.get("cache_hit") or result.get("coalesced")
                  or result.get("_lah_cache_origin") in ("semantic", "stale", "exact")
                  or (isinstance(shared, Mapping) and shared.get("role") in ("subscriber", "cache")))
    provider = result.get("_lah_provider")
    if (reused or result.get("operation_not_started") or result.get("_lah_retry_count")
            or (provider is not None and provider != context["identity"]["provider"])):
        if admission is not None:
            breakers.abandon_execution(admission)
        return False
    uncertain = any(result.get(key) for key in (
        "in_progress", "outcome_unknown", "cleanup_unconfirmed", "cancelled", "preempted",
    ))
    code = str(result.get("error_code") or "")
    error = str(result.get("error") or "").lower()
    if admission is not None:
        if uncertain:
            breakers.abandon_execution(admission)
        elif memory_allocation_error(error) or code in {"out_of_memory", "memory_allocation_failed", "vram_budget"}:
            breakers.execution_failure(admission, failure_kind="resource")
        elif code in {"local_backend_unavailable", "connection_refused", "connection_reset", "broken_pipe"} or any(
            marker in error for marker in ("connection refused", "connection reset", "broken pipe", "winerror 10061", "winerror 10054")
        ):
            breakers.execution_failure(admission, failure_kind="backend")
        elif result.get("success", "error" not in result):
            breakers.execution_success(admission)
        else:
            breakers.abandon_execution(admission)
    observe = getattr(tuner, "observe_execution", None)
    if not callable(observe):
        return False
    preparation_ms = 0.0
    if scheduler_timing is not None:
        if (not isinstance(scheduler_timing, Mapping)
                or scheduler_timing.get("model") != context["identity"].get("model")
                or scheduler_timing.get("load_state") not in ("cold", "warm")
                or type(scheduler_timing.get("concurrency")) is not int
                or not 1 <= scheduler_timing["concurrency"] <= 1024):
            return False
        measured_queue = _number(scheduler_timing.get("queue_ms"))
        preparation = _number(scheduler_timing.get("preparation_ms"))
        backend_elapsed = _number(elapsed_ms)
        if measured_queue is None or preparation is None or backend_elapsed is None:
            return False
        context = {**context, "load_state": scheduler_timing["load_state"],
                   "concurrency": scheduler_timing["concurrency"]}
        queue_ms, preparation_ms = measured_queue, preparation
        elapsed_ms = backend_elapsed + queue_ms + preparation_ms
    return bool(observe(
        context["identity"], result, elapsed_ms, **_bucket(context), load_state=context["load_state"],
        physical_id=physical_id, queue_ms=queue_ms, validation_ms=validation_ms, preparation_ms=preparation_ms,
    ))


def prefer_scoped_resident(tuner: Any, desired: Mapping[str, Any] | None,
                           resident: Mapping[str, Any] | None) -> bool:
    """A residency hint for two already-qualified, identically bounded task routes."""
    preference = getattr(tuner, "prefer_resident_execution", None)
    if desired is None or resident is None or not callable(preference) or _bucket(desired) != _bucket(resident):
        return False
    return bool(preference(desired["identity"], resident["identity"], **_bucket(desired)))
