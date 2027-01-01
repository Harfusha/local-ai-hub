from __future__ import annotations

from .json_utils import dumps as json_dumps
from .file_locks import exclusive_file_update, replace_with_windows_retry

import hashlib
import json
import math
import os
import platform
import secrets
import statistics
import sys
import threading
import time
import tracemalloc
from collections.abc import Callable
from pathlib import Path
from dataclasses import dataclass
from copy import deepcopy
from typing import Any, Mapping

import psutil

from . import model_quality
from .benchmark_sampling import benchmark_sample_interval
from .execution_admission import explicit_evaluation_request, installed_policy, request_budgeted
from .monotonic_deadline import current_deadline
from .request_budget import BudgetExceededError
from .model_retirement import retired_benchmark_response as _retired_benchmark_response


_NATIVE_BENCHMARK_CONTEXTS = frozenset({65536, 131072, 262144})


@dataclass(frozen=True)
class _NativeBenchmarkContext:
    """One exact configured native route; never itself a load/admission permit."""

    backend: str
    owner: Any
    provider: Any
    route: Any
    model: str
    context: int
    digest: str
    declared: Mapping[str, Any]

    def _generation(self, runtime: Any, config: Mapping[str, Any]) -> tuple[Any, ...] | None:
        """Lock-free final ownership/config fence; provider still enforces physical guard."""
        from .basalt_routes import configured_basalt_routes

        try:
            owner = getattr(runtime, "fast", runtime)
            if owner is not self.owner or self.provider.route is not self.route:
                return None
            if self.backend == "magnitude":
                if (owner.magnitude is not self.provider or config.get("magnitude") != self.declared
                        or owner.config.get("magnitude") != self.declared):
                    return None
                from .basalt_capacity import NativeCapacityGrant
                grant = self.provider.grant
                service = self.provider.service
                if (not isinstance(grant, NativeCapacityGrant) or grant.model != self.model
                        or grant.context_tokens != self.context or grant.kv != self.route.kv
                        or not 0 < grant.model_budget_bytes <= self.route.vram_cap_bytes
                        or grant.reserve_bytes != self.route.vram_reserve_mib * 1024**2
                        or not isinstance(self.provider.native_id, str) or not self.provider.native_id):
                    return None
                binding = (service, getattr(service, "guard", None), self.provider.instance, grant, self.provider.native_id)
            else:
                if (owner.basalt.provider_for_model(self.model) is not self.provider
                        or configured_basalt_routes(config).get(self.model) != self.declared
                        or configured_basalt_routes(owner.config).get(self.model) != self.declared):
                    return None
                binding = (self.provider.runtime, self.provider.runtime.ready, self.provider._loaded_proof_binding)
            return binding if all(value is not None for value in binding) else None
        except (AttributeError, OSError, RuntimeError, TypeError, ValueError):
            return None

    def authority_current(self, runtime: Any, config: Mapping[str, Any], binding: tuple[Any, ...]) -> bool:
        current = self._generation(runtime, config)
        return current is not None and all(a is b for a, b in zip(binding, current, strict=True))

    def resident(self, runtime: Any, config: Mapping[str, Any]) -> tuple[dict[str, Any], tuple[Any, ...]] | None:
        """Bind fresh native inventory to the same retained process generation."""
        binding = self._generation(runtime, config)
        if binding is None:
            return None
        try:
            inventory = self.provider.inventory if self.backend == "magnitude" else self.owner.basalt.inventory
            budget = current_deadline()
            snapshot = (inventory(deadline=budget.deadline) if self.backend == "basalt-cuda" and budget is not None
                        else inventory())
            rows = snapshot.get("models")
            if (snapshot.get("complete") is not True or not isinstance(rows, list) or len(rows) != 1
                    or not self.authority_current(runtime, config, binding)):
                return None
            row = rows[0]
            if (not isinstance(row, dict) or row.get("name") != self.model or row.get("model") != self.model
                    or row.get("backend") != self.backend or row.get("status") != "loaded"
                    or row.get("digest") != self.digest or row.get("context_length") != self.context
                    or not isinstance(row.get("endpoint_id"), str) or not row["endpoint_id"]
                    or (self.backend == "basalt-cuda" and row.get("identity_verified") is not True)):
                return None
            return row, binding
        except (AttributeError, OSError, RuntimeError, TypeError, ValueError):
            return None


def _configured_native_benchmark_context(runtime: Any, config: Mapping[str, Any], model: str,
                                         context: int) -> _NativeBenchmarkContext | None:
    """Only fixed, explicitly configured native contexts with existing proof contracts."""
    from .magnitude_provider import MagnitudeProvider, MagnitudeRoute
    from .basalt_provider import BasaltProvider, BasaltProviderRouter, BasaltRoute
    from .basalt_distribution import STQ3_REFERENCE
    from .basalt_routes import configured_basalt_routes

    if context not in _NATIVE_BENCHMARK_CONTEXTS:
        return None
    owner = getattr(runtime, "fast", runtime)
    try:
        magnitude = getattr(owner, "magnitude", None)
        if isinstance(magnitude, MagnitudeProvider) and magnitude.supports(model):
            route = magnitude.route
            declared = config.get("magnitude")
            if (isinstance(declared, Mapping) and declared == owner.config.get("magnitude")
                    and route.context == context and route == MagnitudeRoute.from_config(dict(config))):
                return _NativeBenchmarkContext("magnitude", owner, magnitude, route, model, context, route.sha256,
                                               deepcopy(declared))
            return None
        router = getattr(owner, "basalt", None)
        if not isinstance(router, BasaltProviderRouter) or model != STQ3_REFERENCE["logical_model"]:
            return None
        provider = router.provider_for_model(model)
        if not isinstance(provider, BasaltProvider):
            return None
        route = provider.route
        declared = configured_basalt_routes(config).get(model)
        hardware = owner.config.get("_hardware")
        if (declared and declared == configured_basalt_routes(owner.config).get(model)
                and isinstance(hardware, dict)
                and route == BasaltRoute.from_config({"basalt": declared}, detected_hardware=hardware)
                and declared.get("context_tokens") == route.native.context == context
                and route.native.native_profile == "stable"
                # Use the existing exact long-context native proof; do not extend
                # its entitlement to a different STQ3 setting or experimental Mini.
                and provider.explicit_long_context_limit(model) == context):
            return _NativeBenchmarkContext("basalt-cuda", owner, provider, route, model, context,
                                           STQ3_REFERENCE["sha256"], deepcopy(declared))
    except (AttributeError, OSError, RuntimeError, TypeError, ValueError):
        pass
    return None


_T12_EVALUATOR_ID = "model_quality.evaluate_case:t12.v2"


def _failed_context_projection(requested: Any) -> dict[str, Any]:
    """Record only a bounded explicit requested window, never failed-run residency."""
    # Positive signed-32-bit values are safe diagnostic integers even if the
    # request was outside the supported native/generic window. Booleans,
    # arbitrary strings and unbounded integers are not context receipts.
    if type(requested) is not int or not 0 < requested <= 2**31 - 1:
        return {}
    return {"requested_context_tokens": requested, "context_qualified": False,
            "context_qualification_status": "unknown"}


def _preparation_failure_projection(value: Any) -> dict[str, Any]:
    """Keep only bounded scheduler diagnostics, never native exception messages."""
    if not isinstance(value, Mapping):
        return {}
    result: dict[str, Any] = {}
    for key in ("stage", "reason", "exception_type"):
        item = value.get(key)
        if isinstance(item, str) and item.isascii() and len(item) <= 80 and item.isidentifier():
            result[key] = item
    if type(value.get("generation_dispatched")) is bool:
        result["generation_dispatched"] = value["generation_dispatched"]
    return result if "stage" in result and "reason" in result else {}


_T12_TASK_MODEL_KEYS = {
    "reason": "reasoning",
    "review": "heavy_code",
    "compress": "fast_code",
    "complete": "fast_code",
    "scaffold": "heavy_code",
}
_T12_SCENARIO_NAMES = frozenset({"scheduler", "batch", "deadline", "overload", "cancel", "fallback"})


def _positive_metric_int(value: Any) -> int | None:
    """Accept finite positive backend metrics without coercing strings or booleans."""
    if type(value) not in (int, float):
        return None
    try:
        if not math.isfinite(value) or value < 1:
            return None
        return int(value)
    except (OverflowError, ValueError):
        return None


def _positive_backend_token_count(value: Any) -> int | None:
    """A token count must be integral; do not truncate fractional observations."""
    count = _positive_metric_int(value)
    return count if count is not None and value == count else None


_isolated_measurement_lock = threading.Lock()


def run_isolated_measurements(
    operation: Callable[[], Any],
    *,
    workload_id: str,
    environment_id: str,
    warmups: int = 1,
    repeats: int = 5,
) -> dict[str, Any]:
    """Run one process-wide allocation measurement at a time."""
    if not _isolated_measurement_lock.acquire(blocking=False):
        raise RuntimeError("another isolated benchmark is running")
    try:
        return _run_isolated_measurements(
            operation, workload_id=workload_id, environment_id=environment_id,
            warmups=warmups, repeats=repeats,
        )
    finally:
        _isolated_measurement_lock.release()


def _run_isolated_measurements(
    operation: Callable[[], Any],
    *,
    workload_id: str,
    environment_id: str,
    warmups: int = 1,
    repeats: int = 5,
) -> dict[str, Any]:
    """Measure first invocation and warm repeats, without persisting payloads.

    The operation owns its isolation boundary (for example, a temporary database
    and fixed fixture). Records include Python allocation peak, process RSS before
    and after calls, invocation counts, and reported token counts when available.
    """
    if not callable(operation):
        raise TypeError("operation must be callable")
    if not isinstance(workload_id, str) or not workload_id.strip():
        raise ValueError("workload_id is required")
    if not isinstance(environment_id, str) or not environment_id.strip():
        raise ValueError("environment_id is required")
    if isinstance(warmups, bool) or not isinstance(warmups, int) or warmups < 0:
        raise ValueError("warmups must be a non-negative integer")
    if isinstance(repeats, bool) or not isinstance(repeats, int) or repeats < 1:
        raise ValueError("repeats must be a positive integer")
    if tracemalloc.is_tracing():
        raise RuntimeError("isolated benchmark requires tracemalloc to be stopped")

    def measure(phase: str) -> dict[str, Any]:
        process = psutil.Process(os.getpid())
        rss_before = process.memory_info().rss
        tracemalloc.start()
        started = time.perf_counter_ns()
        try:
            result = operation()
            elapsed_ns = time.perf_counter_ns() - started
            _, peak_bytes = tracemalloc.get_traced_memory()
        finally:
            tracemalloc.stop()
        rss_after = process.memory_info().rss
        token_count = None
        if isinstance(result, Mapping):
            candidate = result.get("tokens_generated")
            if isinstance(candidate, int) and not isinstance(candidate, bool) and candidate >= 0:
                token_count = candidate
        return {
            "phase": phase,
            "latency_ns": elapsed_ns,
            "python_peak_bytes": peak_bytes,
            "process_rss_before_bytes": rss_before,
            "process_rss_after_bytes": rss_after,
            "process_rss_delta_bytes": rss_after - rss_before,
            "tokens": token_count,
        }

    # First invocation is cold. Warmups prime the same isolated callable state;
    # they count as calls but stay outside reported warm latency samples.
    cold = measure("cold")
    for _ in range(warmups):
        operation()
    warm = [measure("warm") for _ in range(repeats)]
    latencies = sorted(sample["latency_ns"] for sample in warm)
    p95_index = max(0, math.ceil(0.95 * len(latencies)) - 1)
    token_samples = [
        sample["tokens"] for sample in [cold, *warm] if sample["tokens"] is not None
    ]
    return {
        "workload_id": workload_id,
        "environment_id": environment_id,
        "environment": {
            "python_version": platform.python_version(),
            "python_implementation": platform.python_implementation(),
            "os": platform.system(),
            "os_release": platform.release(),
            "machine": platform.machine(),
            "cpu_count": os.cpu_count(),
            "python_executable_basename": Path(sys.executable).name,
        },
        "cold_basis": "first_invocation_of_supplied_callable",
        "cold": cold,
        "sample_records": [cold, *warm],
        "warm": {
            "samples": repeats,
            "call_count": repeats,
            "p50_latency_ns": int(statistics.median(latencies)),
            "p95_latency_ns": latencies[p95_index],
            "peak_python_bytes": max(sample["python_peak_bytes"] for sample in warm),
            "max_process_rss_after_bytes": max(
                sample["process_rss_after_bytes"] for sample in warm
            ),
        },
        "call_count": 1 + warmups + repeats,
        "measured_call_count": 1 + repeats,
        "warmup_call_count": warmups,
        "tokens_total": sum(token_samples) if token_samples else None,
        "token_samples": len(token_samples),
        "memory_scope": ["python_tracemalloc_peak", "process_rss_before_after"],
    }


class HardwareBenchmarkRunner:
    """Hardware capability and inference latency benchmark harness.

    Measures Time-To-First-Token (TTFT), token generation throughput (TPS),
    VRAM footprint, and computes composite hardware performance ratings.
    """

    def __init__(
        self,
        benchmarks_path: Path | str,
        runtime: Any = None,
        vram_balancer: Any = None,
        config: dict[str, Any] | None = None,
        scheduler: Any = None,
    ) -> None:
        self.benchmarks_path = Path(benchmarks_path)
        self.runtime = runtime
        self.vram_balancer = vram_balancer
        self.config = config or {}
        self.scheduler = scheduler
        self._file_lock = threading.Lock()

    def _default_model(self) -> str:
        from .model_retirement import default_evaluation_model
        return default_evaluation_model(self.config.get("models"))

    def run_t12_case(
        self,
        *,
        task: str,
        model: str,
        prompt: str,
        num_tokens: int,
        expected: dict[str, Any],
        evidence_paths: list[str],
        case_deadline: float | None = None,
    ) -> dict[str, Any]:
        """Run one live T12 case and persist only measured, prompt-free data."""
        if not self.runtime:
            return {"success": False, "error": "Runtime not configured for T12 benchmark"}
        if not callable(getattr(self.scheduler, "submit", None)):
            return {"success": False, "error": "Scheduler not configured for T12 benchmark"}

        models = self.config.get("models", {})
        if not isinstance(models, Mapping):
            models = {}
        requested_model = str(model or "").strip()
        routed_profile: str | None = None
        if requested_model in models:
            value = models[requested_model]
            target_model = value.strip() if isinstance(value, str) else ""
            routed_profile = requested_model
        elif requested_model:
            target_model = requested_model
        else:
            target_model = self._default_model()
            for role in ("primary", "general", "fast_code", "heavy_code", "reasoning", "opencode"):
                if target_model and models.get(role) == target_model:
                    routed_profile = role
                    break
        if not target_model:
            return {"success": False, "error": "No benchmark model configured",
                    "operation_not_started": True, "terminal": True, "retryable": False}
        if rejection := _retired_benchmark_response(target_model):
            return rejection

        task_profile = _T12_TASK_MODEL_KEYS.get(str(task).strip().casefold())
        if task_profile and task_profile in models and str(models[task_profile]) == target_model:
            routed_profile = task_profile
        elif routed_profile is None:
            matching_profiles = [key for key, value in models.items() if str(value) == target_model]
            if len(matching_profiles) == 1:
                routed_profile = str(matching_profiles[0])

        response_parts: list[str] = []
        backend_metrics: dict[str, int] = {}
        first_visible_token_at: float | None = None
        sampled_vram_bytes: list[int] = []
        sampled_vram_lock = threading.Lock()
        sampler_stop = threading.Event()
        sampler_thread: threading.Thread | None = None

        def sample_vram() -> None:
            callback = getattr(self.vram_balancer, "sample_vram", None)
            if not callable(callback):
                return
            try:
                sample = callback()
            except Exception:
                return
            if not isinstance(sample, Mapping) or sample.get("available") is False:
                return
            used_mb = sample.get("vram_used_mb")
            if (
                isinstance(used_mb, bool)
                or not isinstance(used_mb, (int, float))
                or not math.isfinite(used_mb)
                or used_mb < 0
            ):
                return
            value = int(round(float(used_mb) * 1024 * 1024))
            with sampled_vram_lock:
                sampled_vram_bytes.append(value)

        def sample_vram_loop() -> None:
            while not sampler_stop.is_set():
                sample_vram()
                if sampler_stop.wait(benchmark_sample_interval(self.vram_balancer)):
                    return

        def record_backend_metrics(chunk: Mapping[str, Any]) -> None:
            load_duration = chunk.get("load_duration")
            if (
                not isinstance(load_duration, bool)
                and isinstance(load_duration, (int, float))
                and math.isfinite(load_duration)
                and load_duration >= 0
            ):
                backend_metrics["load_duration_ns"] = int(load_duration)
            prefill_count = chunk.get("prompt_eval_count")
            if (
                not isinstance(prefill_count, bool)
                and isinstance(prefill_count, (int, float))
                and math.isfinite(prefill_count)
                and prefill_count >= 0
            ):
                backend_metrics["prefill_tokens"] = int(prefill_count)
            prefill_duration = chunk.get("prompt_eval_duration")
            if (
                not isinstance(prefill_duration, bool)
                and isinstance(prefill_duration, (int, float))
                and math.isfinite(prefill_duration)
                and prefill_duration > 0
            ):
                backend_metrics["prefill_duration_ns"] = int(prefill_duration)
            eval_count = chunk.get("eval_count")
            if (
                not isinstance(eval_count, bool)
                and isinstance(eval_count, int)
                and eval_count >= 0
            ):
                backend_metrics["eval_count"] = eval_count
            eval_duration = chunk.get("eval_duration")
            if (
                not isinstance(eval_duration, bool)
                and isinstance(eval_duration, (int, float))
                and math.isfinite(eval_duration)
                and eval_duration > 0
            ):
                backend_metrics["eval_duration_ns"] = int(eval_duration)

        def append_visible(value: Any, *, streamed: bool = True) -> None:
            nonlocal first_visible_token_at
            visible = str(value or "")
            if visible:
                if streamed and first_visible_token_at is None:
                    first_visible_token_at = time.perf_counter()
                response_parts.append(visible)

        options = {
            "num_predict": max(1, int(num_tokens)),
            "think": False,
            "format": "json",
            "temperature": 0,
        }

        case_effective_deadline: float | None = None

        def execute() -> dict[str, Any]:
            nonlocal sampler_thread
            if case_effective_deadline is not None and time.monotonic() >= case_effective_deadline:
                return {"success": False, "operation_not_started": True, "request_not_sent": True,
                        "terminal": True, "retryable": False, "error": "qualification deadline expired"}
            if callable(getattr(self.vram_balancer, "sample_vram", None)):
                sampler_thread = threading.Thread(target=sample_vram_loop, name="t12-vram-sampler", daemon=True)
                sampler_thread.start()
            try:
                stream = getattr(self.runtime, "generate_stream", None)
                if callable(stream):
                    for chunk in stream(
                        target_model,
                        prompt,
                        options=options,
                    ):
                        if isinstance(chunk, Mapping):
                            if chunk.get("error") or chunk.get("success") is False:
                                return {"success": False, "transport_success": False, "error": str(chunk.get("error") or "Runtime request failed")}
                            record_backend_metrics(chunk)
                            append_visible(chunk.get("response", chunk.get("text", "")))
                        else:
                            append_visible(chunk)
                    return {"success": bool(response_parts), "transport_success": True, "response_received": bool(response_parts)}

                request_stream = getattr(self.runtime, "request_stream", None)
                if callable(request_stream):
                    response = request_stream(
                        "/api/generate",
                        {
                            "model": target_model,
                            "prompt": prompt,
                            "stream": True,
                            "options": {
                                key: value for key, value in options.items()
                                if key not in {"think", "format"}
                            },
                            "think": False,
                            "format": "json",
                        },
                        append_visible,
                        timeout=(max(0.0, case_effective_deadline - time.monotonic())
                                 if case_effective_deadline is not None else wait_timeout),
                    )
                    if not isinstance(response, Mapping):
                        return {"success": False, "transport_success": False, "error": "Runtime returned a non-object response"}
                    if response.get("error") or response.get("success") is False:
                        # The scheduler needs transport evidence to decide whether GPU work ended.
                        return {
                            "success": False, "transport_success": False, "error": str(response.get("error") or "Runtime request failed"),
                            **{key: response[key] for key in (
                                "_lah_backend_completed", "outcome_unknown", "timed_out", "cleanup_unconfirmed",
                                "_lah_partial_response", "in_progress", "preempted", "cancelled",
                                "operation_not_started", "output_truncated", "stop_reason", "error_code",
                                "terminal", "retryable",
                            ) if key in response},
                        }
                    record_backend_metrics(response)
                    if not response_parts:
                        append_visible(response.get("response", response.get("text", "")), streamed=False)
                    return {"success": bool(response_parts), "transport_success": True, "response_received": bool(response_parts)}

                generate = getattr(self.runtime, "generate", None)
                if not callable(generate):
                    return {"success": False, "transport_success": False, "error": "Runtime does not support generation"}
                response = generate(
                    target_model,
                    prompt,
                    options=options,
                )
                if not isinstance(response, Mapping):
                    return {"success": False, "transport_success": False, "error": "Runtime returned a non-object response"}
                if response.get("error") or response.get("success") is False:
                    return {"success": False, "transport_success": False, "error": str(response.get("error") or "Runtime request failed")}
                record_backend_metrics(response)
                append_visible(response.get("response", response.get("text", "")), streamed=False)
                return {"success": bool(response_parts), "transport_success": True, "response_received": bool(response_parts)}
            finally:
                sampler_stop.set()
                if sampler_thread is not None:
                    sampler_thread.join(timeout=0.5)

        call_started_at = time.perf_counter()
        call_started_monotonic = time.monotonic()
        scheduler_result: Mapping[str, Any] = {}
        submit_error = ""
        timeout_details: dict[str, Any] = {}
        server_config = self.config.get("server", {})
        server_config = server_config if isinstance(server_config, Mapping) else {}
        configured_timeout = server_config.get(
            "request_timeout_seconds",
            getattr(self.scheduler, "default_caller_wait_timeout", 120.0),
        )
        try:
            configured_seconds = float(configured_timeout)
            if not math.isfinite(configured_seconds):
                raise ValueError("nonfinite timeout")
        except (TypeError, ValueError, OverflowError):
            configured_seconds = 30.0
        if case_deadline is None:
            wait_timeout = max(0.05, min(120.0, configured_seconds))
        else:
            # Explicit qualification may include a long cold load. The
            # scheduler and the enclosing request still enforce their caps.
            if not math.isfinite(case_deadline):
                return {"success": False, "operation_not_started": True, "terminal": True,
                        "retryable": False, "error": "invalid qualification deadline"}
            wait_timeout = min(configured_seconds, case_deadline - time.monotonic())
            if wait_timeout <= 0:
                return {"success": False, "operation_not_started": True, "terminal": True,
                        "retryable": False, "error": "qualification deadline expired"}
        scheduler_limit = getattr(self.scheduler, "max_caller_wait_timeout", wait_timeout)
        if isinstance(scheduler_limit, (int, float)) and not isinstance(scheduler_limit, bool):
            wait_timeout = min(wait_timeout, max(0.05, float(scheduler_limit)))
        if case_deadline is not None:
            case_effective_deadline = min(case_deadline, call_started_monotonic + wait_timeout)
            wait_timeout = case_effective_deadline - time.monotonic()
            if wait_timeout <= 0:
                return {"success": False, "operation_not_started": True, "terminal": True,
                        "retryable": False, "error": "qualification deadline expired"}
        try:
            scheduler_result_raw = self.scheduler.submit(
                target_model, source="benchmark", execute=execute, priority=2, wait_timeout=wait_timeout,
            )
            if isinstance(scheduler_result_raw, Mapping):
                scheduler_result = scheduler_result_raw
            else:
                submit_error = "scheduler_invalid_result"
        except Exception as exc:
            submit_error = type(exc).__name__
            if isinstance(exc, TimeoutError):
                from .scheduler import SchedulerTimeoutError

                timeout_details = {"timed_out": True}
                if isinstance(exc, SchedulerTimeoutError):
                    timeout_details["job_id"] = exc.job_id
                    timeout_details["scheduler_state"] = exc.state
                    if isinstance(exc.wait_reason, str):
                        timeout_details["wait_reason"] = exc.wait_reason
                    if exc.state == "pending":
                        timeout_details.update(request_not_sent=True, operation_not_started=True)
                    else:
                        timeout_details.update(outcome_unknown=True, retryable=False)
                else:
                    timeout_details.update(outcome_unknown=True, retryable=False)
            admission = getattr(exc, "admission", None)
            if isinstance(admission, Mapping):
                scheduler_result = {"success": False, "admission": admission}
        if not timeout_details and (scheduler_result.get("timed_out") is True
                                    or scheduler_result.get("outcome_unknown") is True
                                    or scheduler_result.get("in_progress") is True):
            timeout_details = {
                key: scheduler_result[key] for key in (
                    "timed_out", "outcome_unknown", "request_not_sent", "operation_not_started",
                    "in_progress", "retryable", "terminal",
                ) if type(scheduler_result.get(key)) is bool
            }
            job_id = scheduler_result.get("job_id")
            if (isinstance(job_id, str) and job_id) or (type(job_id) is int and job_id >= 0):
                timeout_details["job_id"] = job_id
            if (scheduler_result.get("outcome_unknown") is True or
                    scheduler_result.get("in_progress") is True or
                    (scheduler_result.get("timed_out") is True
                     and scheduler_result.get("request_not_sent") is not True
                     and scheduler_result.get("operation_not_started") is not True)):
                timeout_details.update(outcome_unknown=True, retryable=False)
        call_finished_at = time.perf_counter()

        measurements: dict[str, Any] = {}
        measurements["end_to_end_latency_ms"] = round(
            max(0.0, (call_finished_at - call_started_at) * 1000), 2
        )
        queue_wait_ms = scheduler_result.get("_lah_scheduler_queue_wait_ms")
        if (
            not isinstance(queue_wait_ms, bool)
            and isinstance(queue_wait_ms, (int, float))
            and math.isfinite(queue_wait_ms)
            and queue_wait_ms >= 0
        ):
            measurements["queue_wait_ms"] = round(float(queue_wait_ms), 2)
        fairness_wait_ms = scheduler_result.get("_lah_scheduler_fairness_wait_ms")
        if (
            isinstance(fairness_wait_ms, bool)
            or not isinstance(fairness_wait_ms, (int, float))
            or not math.isfinite(fairness_wait_ms)
            or fairness_wait_ms < 0
        ):
            admission_metrics = scheduler_result.get("admission")
            fairness_wait_ms = admission_metrics.get("fairness_wait_ms") if isinstance(admission_metrics, Mapping) else None
        if (
            not isinstance(fairness_wait_ms, bool)
            and isinstance(fairness_wait_ms, (int, float))
            and math.isfinite(fairness_wait_ms)
            and fairness_wait_ms >= 0
        ):
            measurements["fairness_wait_ms"] = round(float(fairness_wait_ms), 2)
        switch_receipt = scheduler_result.get("_lah_scheduler_model_switch")
        if isinstance(switch_receipt, Mapping):
            event_id = switch_receipt.get("switch_event_id")
            if isinstance(event_id, int) and not isinstance(event_id, bool) and event_id >= 0:
                measurements["switch_event_id"] = event_id
            for source_key in ("model_prepare_ms", "model_switch_ms"):
                value = switch_receipt.get(source_key)
                if (
                    not isinstance(value, bool)
                    and isinstance(value, (int, float))
                    and math.isfinite(value)
                    and value >= 0
                ):
                    measurements[source_key] = round(float(value), 2)
            evicted_models = switch_receipt.get("evicted_models")
            if isinstance(evicted_models, list) and all(
                isinstance(model_name, str) for model_name in evicted_models
            ):
                measurements["evicted_models"] = list(evicted_models)
            eviction_count = switch_receipt.get("eviction_count")
            if isinstance(eviction_count, int) and not isinstance(eviction_count, bool) and eviction_count >= 0:
                measurements["eviction_count"] = eviction_count
            for source_key in ("vram_before_bytes", "vram_after_bytes"):
                value = switch_receipt.get(source_key)
                if value is None:
                    if source_key in switch_receipt:
                        measurements[source_key] = None
                elif isinstance(value, int) and not isinstance(value, bool) and value >= 0:
                    measurements[source_key] = value
            if isinstance(switch_receipt.get("success"), bool):
                measurements["model_switch_success"] = switch_receipt["success"]
        admission = scheduler_result.get("admission")
        queue_age_ms = admission.get("queue_age_ms") if isinstance(admission, Mapping) else None
        if (
            isinstance(queue_age_ms, bool)
            or not isinstance(queue_age_ms, (int, float))
            or not math.isfinite(queue_age_ms)
            or queue_age_ms < 0
        ):
            queue_age_ms = queue_wait_ms
        if (
            not isinstance(queue_age_ms, bool)
            and isinstance(queue_age_ms, (int, float))
            and math.isfinite(queue_age_ms)
            and queue_age_ms >= 0
        ):
            measurements["queue_age_ms"] = round(float(queue_age_ms), 2)
            measurements["deadline_queue_ms"] = round(float(queue_age_ms), 2)
        if first_visible_token_at is not None:
            measurements["ttft_ms"] = round(max(0.0, (first_visible_token_at - call_started_at) * 1000), 2)
        load_duration_ns = backend_metrics.get("load_duration_ns")
        if load_duration_ns is not None:
            measurements["load_duration_ms"] = round(load_duration_ns / 1_000_000, 2)
            measurements["deadline_model_load_ms"] = measurements["load_duration_ms"]
        scheduler_switched = (
            isinstance(switch_receipt, Mapping)
            and switch_receipt.get("success") is True
            and str(switch_receipt.get("model", "")).strip().casefold() == target_model.casefold()
        )
        if scheduler_switched:
            measurements["model_switch_event"] = True
        if load_duration_ns is not None or scheduler_switched:
            # Duration and scheduler preparation do not prove a physical load.
            # A provider may already have the weights resident during a switch.
            state = switch_receipt.get("load_state") if scheduler_switched else None
            measurements["model_load_event"] = True if state == "cold" else False if state == "warm" else None
            measurements["model_reuse_event"] = True if state == "warm" else False if state == "cold" else None
        eval_duration_ns = backend_metrics.get("eval_duration_ns")
        prefill_duration_ns = backend_metrics.get("prefill_duration_ns")
        if prefill_duration_ns is not None:
            measurements["prefill_ms"] = round(prefill_duration_ns / 1_000_000, 2)
        if eval_duration_ns is not None:
            measurements["generation_ms"] = round(eval_duration_ns / 1_000_000, 2)
            measurements["deadline_generation_ms"] = measurements["generation_ms"]
        inference_parts = [
            measurements[key] for key in ("prefill_ms", "generation_ms") if key in measurements
        ]
        if inference_parts:
            measurements["inference_ms"] = round(sum(inference_parts), 2)
        if eval_duration_ns is not None:
            eval_count = backend_metrics.get("eval_count")
            if eval_count is not None and eval_count > 0:
                measurements["tokens_per_second"] = round(
                    eval_count / (eval_duration_ns / 1_000_000_000), 2
                )
        if "prefill_tokens" in backend_metrics:
            measurements["prefill_tokens"] = backend_metrics["prefill_tokens"]
        admission = admission if isinstance(admission, Mapping) else {}
        for source_key, result_key in (
            ("vram_budget_bytes", "vram_budget_bytes"),
            ("vram_available_bytes", "vram_available_bytes"),
            ("vram_admission_budget_bytes", "vram_admission_budget_bytes"),
            ("vram_incremental_required_bytes", "vram_incremental_required_bytes"),
        ):
            value = admission.get(source_key)
            if (
                not isinstance(value, bool)
                and isinstance(value, (int, float))
                and math.isfinite(value)
                and value >= 0
            ):
                measurements[result_key] = int(value)
        vram_admission = admission.get("vram_admission")
        if isinstance(vram_admission, str) and vram_admission in {"admitted", "rejected"}:
            measurements["vram_admitted"] = vram_admission
        estimate_source = admission.get("vram_estimate_source")
        if isinstance(estimate_source, str) and estimate_source in {"measured", "configured", "resident", "mixed", "unknown"}:
            measurements["vram_estimate_source"] = estimate_source

        loaded_model_details = getattr(self.runtime, "loaded_model_details", None)
        if callable(loaded_model_details):
            try:
                try:
                    loaded_rows = loaded_model_details(force_refresh=True)
                except TypeError:
                    loaded_rows = loaded_model_details()
            except Exception:
                loaded_rows = []
            loaded_rows = loaded_rows if isinstance(loaded_rows, list) else []
            matching_placement = [
                row for row in loaded_rows
                if isinstance(row, Mapping)
                and str(row.get("name", row.get("model", ""))).strip().casefold() == target_model.casefold()
                and row.get("placement_observed") is True
                and isinstance(row.get("vram_bytes"), (int, float))
                and not isinstance(row.get("vram_bytes"), bool)
                and math.isfinite(row["vram_bytes"])
                and row["vram_bytes"] >= 0
            ]
            if len(matching_placement) == 1:
                vram = int(matching_placement[0]["vram_bytes"])
                measurements["vram_required_bytes"] = vram
                measurements["vram_required_source"] = "loaded_model_details"
                measurements["observed_device_kind"] = "gpu" if vram else "cpu"
        with sampled_vram_lock:
            if sampled_vram_bytes:
                measurements["peak_vram_bytes"] = max(sampled_vram_bytes)
                measurements["peak_vram_scope"] = "device_wide_sampled_during_inference"

        digest_provider = getattr(self.runtime, "model_digest", None)
        if callable(digest_provider):
            try:
                model_digest = digest_provider(target_model)
            except Exception:
                model_digest = None
            if isinstance(model_digest, str) and model_digest:
                measurements["model_digest"] = model_digest

        deadline_seconds = (case_effective_deadline - call_started_monotonic
                            if case_effective_deadline is not None else wait_timeout)
        deadline_ms = round(deadline_seconds * 1000.0, 2)
        measurements["deadline_ms"] = deadline_ms
        measurements["deadline_exceeded"] = measurements["end_to_end_latency_ms"] > deadline_ms
        if measurements["deadline_exceeded"]:
            queue_ms = measurements.get("deadline_queue_ms", 0.0)
            load_ms = measurements.get("deadline_model_load_ms", 0.0)
            if isinstance(queue_ms, (int, float)) and queue_ms >= deadline_ms:
                measurements["deadline_stage"] = "queue"
            elif (
                isinstance(queue_ms, (int, float)) and isinstance(load_ms, (int, float))
                and queue_ms + load_ms >= deadline_ms
            ):
                measurements["deadline_stage"] = "model_load"
            else:
                measurements["deadline_stage"] = "generation"
        else:
            measurements["deadline_stage"] = "generation"

        transport_success = (
            scheduler_result.get("transport_success", scheduler_result.get("success")) is True
            and not submit_error and not timeout_details and not scheduler_result.get("error")
        )
        response_text = "".join(response_parts)
        structured_json_valid = False
        try:
            structured_output = json.loads(response_text) if response_text else {}
            structured_json_valid = bool(response_text)
        except (TypeError, ValueError):
            structured_output = response_text
        evaluation = {}
        try:
            evaluation = model_quality.evaluate_case(
                str(task),
                evidence_paths if isinstance(evidence_paths, list) else [],
                structured_output,
                expected if isinstance(expected, Mapping) else {},
                transport_success=transport_success,
            )
            quality_score_pct = round(float(evaluation.get("grounded_relevance", 0.0)) * 100, 2)
            quality_schema_pass = bool(evaluation.get("schema_pass"))
            quality_expected_match = bool(model_quality._expected_matches(
                structured_output if isinstance(structured_output, Mapping) else {},
                expected if isinstance(expected, Mapping) else {},
            ))
            quality_paths_grounded = not bool(evaluation.get("hallucinated_paths"))
        except Exception:
            quality_score_pct = None
            quality_schema_pass = False
            quality_expected_match = False
            quality_paths_grounded = False
            if not submit_error:
                submit_error = "quality_evaluator_failed"

        success = (bool(scheduler_result.get("success", bool(response_text))) and bool(response_text)
                   and not submit_error and not timeout_details)
        if success:
            failure_code = None
        else:
            error_detail = str(scheduler_result.get("error") or submit_error or "").casefold()
            admission = scheduler_result.get("admission")
            admission_reason = admission.get("reason") if isinstance(admission, Mapping) else None
            admission_rejected_vram = (
                admission_reason == "vram_budget"
                or isinstance(admission, Mapping) and admission.get("vram_admission") == "rejected"
            )
            if admission_rejected_vram:
                failure_code = "resource_exhausted"
            elif admission_reason == "queue_limit":
                failure_code = "queue_rejected"
            elif any(term in error_detail for term in ("timeout", "timed out", "deadline")):
                failure_code = "request_timeout"
            elif any(term in error_detail for term in ("out of memory", "not enough memory", "failed to allocate", "vram")):
                failure_code = "resource_exhausted"
            elif any(term in error_detail for term in ("modelunavailable", "model not found", "model unavailable")):
                failure_code = "model_unavailable"
            elif any(term in error_detail for term in ("connection refused", "connection error", "backend unavailable")):
                failure_code = "backend_unavailable"
            elif "cancel" in error_detail:
                failure_code = "cancelled"
            elif "runtimeerror" in error_detail:
                failure_code = "runtime_error"
            elif not response_text:
                failure_code = "empty_response"
            elif submit_error:
                failure_code = "scheduler_submission_failed"
            elif scheduler_result.get("error"):
                failure_code = "runtime_request_failed"
            else:
                failure_code = "inference_failed"
        measurements["transport_success"] = transport_success
        measurements["response_received"] = bool(response_text)
        if evaluation and not timeout_details:
            measurements["response_valid"] = evaluation["response_valid"]
            measurements["response_issue"] = evaluation["response_issue"]
        case_result: dict[str, Any] = {
            "success": success,
            "model": target_model,
            "quality_evaluator_id": _T12_EVALUATOR_ID,
            "structured_json_valid": structured_json_valid,
            "quality_schema_pass": quality_schema_pass,
            "quality_expected_match": quality_expected_match,
            "quality_paths_grounded": quality_paths_grounded,
            **measurements,
        }
        if failure_code:
            case_result["failure_code"] = failure_code
        if quality_score_pct is not None:
            case_result["quality_score_pct"] = quality_score_pct
        if routed_profile is not None:
            case_result["routed_profile"] = routed_profile
        hardware_profile = self.config.get("_hardware")
        if hardware_profile is not None:
            case_result["hardware_profile"] = hardware_profile
        error = submit_error or str(scheduler_result.get("error", "") or "")
        if error:
            case_result["error"] = error
        preparation_failure = _preparation_failure_projection(scheduler_result.get("preparation_failure"))
        if preparation_failure:
            case_result["preparation_failure"] = preparation_failure
        if timeout_details:
            for key in ("quality_score_pct", "structured_json_valid", "quality_schema_pass",
                        "quality_expected_match", "quality_paths_grounded"):
                case_result.pop(key, None)
            case_result.update(timeout_details)

        record: dict[str, Any] = {
            "record_type": "t12_case",
            "timestamp": time.time(),
            "model": target_model,
            "quality_evaluator_id": _T12_EVALUATOR_ID,
            "quality_score_pct": quality_score_pct,
            "success": success,
        }
        if routed_profile is not None:
            record["routed_profile"] = routed_profile
        record.update(measurements)
        record.update({
            "structured_json_valid": structured_json_valid,
            "quality_schema_pass": quality_schema_pass,
            "quality_expected_match": quality_expected_match,
            "quality_paths_grounded": quality_paths_grounded,
        })
        if timeout_details:
            for key in ("quality_score_pct", "structured_json_valid", "quality_schema_pass",
                        "quality_expected_match", "quality_paths_grounded"):
                record.pop(key, None)
            record.update(timeout_details)
        self._persist_record(record)
        return case_result

    def run_benchmark_scenario(self, *, name: str, contract: Mapping[str, Any]) -> dict[str, Any]:
        """Forward a T12 scenario contract to scheduler-owned instrumentation.

        Scenario measurements are never synthesized here. The runner only
        exposes all requested fields with the executor's receipt ID.
        """
        if not isinstance(name, str) or name not in _T12_SCENARIO_NAMES:
            return {"success": False, "error_type": "unsupported_scenario"}
        if not isinstance(contract, Mapping) or contract.get("scenario") != name:
            return {"success": False, "error_type": "invalid_scenario_contract"}
        required_fields = contract.get("required_fields")
        if (
            not isinstance(required_fields, list)
            or not required_fields
            or len(required_fields) > 64
            or any(
                not isinstance(field, str)
                or not field
                or field in {"success", "error_type", "scenario", "status", "metrics", "receipt_id"}
                for field in required_fields
            )
            or len(set(required_fields)) != len(required_fields)
        ):
            return {"success": False, "error_type": "invalid_scenario_contract"}

        execute_scenario = getattr(self.scheduler, "run_benchmark_scenario", None)
        if not callable(execute_scenario):
            return {"success": False, "error_type": "scenario_executor_unavailable"}
        try:
            scenario_args: dict[str, Any] = {"name": name, "contract": dict(contract)}
            if callable(getattr(self.vram_balancer, "sample_vram", None)):
                scenario_args["resource_sampler"] = self.vram_balancer
            result = execute_scenario(**scenario_args)
        except Exception as exc:
            failure = {"success": False, "error_type": type(exc).__name__}
            if isinstance(exc, TimeoutError):
                from .scheduler import SchedulerTimeoutError

                failure["timed_out"] = True
                if isinstance(exc, SchedulerTimeoutError):
                    failure["job_id"] = exc.job_id
                    if isinstance(exc.wait_reason, str):
                        failure["wait_reason"] = exc.wait_reason
                    if exc.state == "pending":
                        failure.update(request_not_sent=True, operation_not_started=True)
                    else:
                        failure.update(outcome_unknown=True, retryable=False)
                else:
                    failure.update(outcome_unknown=True, retryable=False)
            return failure
        if not isinstance(result, Mapping):
            return {"success": False, "error_type": "scenario_execution_failed"}
        if (result.get("outcome_unknown") is True or result.get("in_progress") is True
                or (result.get("timed_out") is True
                    and result.get("request_not_sent") is not True
                    and result.get("operation_not_started") is not True)):
            failure = {"success": False, "error_type": "scenario_outcome_unknown",
                       "outcome_unknown": True, "retryable": False}
            if isinstance(result.get("job_id"), str) or type(result.get("job_id")) is int:
                failure["job_id"] = result["job_id"]
            return failure
        if result.get("success") is False or result.get("timed_out") is True:
            error_type = result.get("error_type")
            if not isinstance(error_type, str) or not error_type.isidentifier():
                error_type = "scenario_execution_failed"
            report: dict[str, Any] = {"success": False, "error_type": error_type}
            for field in ("timed_out", "request_not_sent", "operation_not_started"):
                if result.get(field) is True:
                    report[field] = True
            if isinstance(result.get("job_id"), str) or type(result.get("job_id")) is int:
                report["job_id"] = result["job_id"]
            missing_fields = result.get("missing_fields")
            if isinstance(missing_fields, list):
                report["missing_fields"] = sorted({
                    field for field in missing_fields
                    if isinstance(field, str) and field and len(field) <= 128
                })
            return report

        measurements = {field: result[field] for field in required_fields if field in result}
        receipt_id = result.get("receipt_id")
        if (
            len(measurements) != len(set(required_fields))
            or any(value is None for value in measurements.values())
            or not isinstance(receipt_id, str)
            or not receipt_id.strip()
        ):
            return {"success": False, "error_type": "scenario_evidence_incomplete"}

        report: dict[str, Any] = {"success": True, **measurements}
        report["receipt_id"] = receipt_id.strip()
        return report

    @request_budgeted
    def run(
        self,
        model: str = "",
        prompt: str = "def fibonacci(n: int) -> int:\n    \"\"\"Compute fibonacci recursively.\"\"\"\n",
        num_tokens: int = 40,
        context_tokens: int | None = None,
        execution_budget: Mapping[str, int | float] | None = None,
    ) -> dict[str, Any]:
        result = self._run_attempt(model=model, prompt=prompt, num_tokens=num_tokens,
                                   context_tokens=context_tokens, execution_budget=execution_budget)
        if "inference_attempts_status" not in result:
            if result.get("operation_not_started") is True or result.get("request_not_sent") is True:
                result["inference_attempts"] = 0
                result["inference_attempts_status"] = "observed_zero"
            else:
                result["inference_attempts"] = None
                result["inference_attempts_status"] = "unknown"
        if result.get("success") is not True:
            context_evidence = _failed_context_projection(context_tokens)
            record = {
                "record_type": "hardware_attempt", "success": False, "timestamp": time.time(),
                "model": result.get("model") if isinstance(result.get("model"), str) else model,
                "error_code": result.get("error_code"),
                "outcome_unknown": result.get("outcome_unknown") is True,
                "request_not_sent": result.get("request_not_sent") is True,
                "operation_not_started": result.get("operation_not_started") is True,
                "retryable": result.get("retryable") is True,
                "inference_attempts": result.get("inference_attempts"),
                "inference_attempts_status": result.get("inference_attempts_status", "unknown"),
                **context_evidence,
            }
            if result.get("scheduler_state") in ("pending", "dispatching", "running"):
                record["scheduler_state"] = result["scheduler_state"]
            for key in ("wait_reason", "job_id"):
                value = result.get(key)
                if (isinstance(value, str) and value.isascii() and 0 < len(value) <= 80
                        and all(char.isalnum() or char in "_-" for char in value)):
                    record[key] = value
            self._persist_record(record)
            return {**result, **context_evidence, "attempt_recorded": True}
        return result

    def _run_attempt(
        self,
        model: str = "",
        prompt: str = "def fibonacci(n: int) -> int:\n    \"\"\"Compute fibonacci recursively.\"\"\"\n",
        num_tokens: int = 40,
        context_tokens: int | None = None,
        execution_budget: Mapping[str, int | float] | None = None,
    ) -> dict[str, Any]:
        if (not isinstance(model, str) or not isinstance(prompt, str)
                or type(num_tokens) is not int or num_tokens < 1):
            return {"success": False, "error": "model and prompt must be strings and num_tokens a positive integer",
                    "status_code": 400, "operation_not_started": True, "terminal": True, "retryable": False}
        target_model = model.strip() or self._default_model()
        models = self.config.get("models", {})
        if isinstance(models, Mapping) and target_model in models:
            value = models[target_model]
            target_model = value.strip() if isinstance(value, str) else ""
        if not target_model:
            return {"success": False, "error": "No benchmark model configured",
                    "status_code": 400, "operation_not_started": True, "terminal": True, "retryable": False}
        if rejection := _retired_benchmark_response(target_model):
            return rejection
        if not self.runtime:
            return {"success": False, "error": "Runtime not configured for benchmark", "status_code": 503,
                    "operation_not_started": True, "terminal": True, "retryable": False}
        def native_context_rejected(message: str) -> dict[str, Any]:
            return {"success": False, "model": target_model, "error": message,
                    "error_code": "benchmark_context_unavailable", "status_code": 400,
                    "operation_not_started": True, "request_not_sent": True, "terminal": True, "retryable": False}

        native_context: _NativeBenchmarkContext | None = None
        if type(context_tokens) is int and context_tokens > 32768:
            if model.strip() == target_model:
                native_context = _configured_native_benchmark_context(self.runtime, self.config, target_model, context_tokens)
            if native_context is not None:
                from .model_policy import ModelExecutionPolicy
                policy = getattr(self.runtime, "model_policy", None)
                if (not installed_policy(self.config) or not isinstance(policy, ModelExecutionPolicy)
                        or not callable(getattr(self.scheduler, "submit", None))
                        or not callable(getattr(self.runtime, "request_stream", None))):
                    return native_context_rejected("Long native benchmark requires an installed, scheduler-admitted stream route")
                if not policy.native_benchmark_context_allowed(target_model, native_context.context):
                    return native_context_rejected("Long native benchmark exceeds the configured execution context policy")
        if context_tokens is not None and native_context is None and (
            type(context_tokens) is not int or not 4096 <= context_tokens <= 32768
        ):
            return {
                "success": False,
                "model": target_model,
                "error": "context_tokens must be an integer between 4096 and 32768",
                "error_code": "benchmark_context_unavailable",
                "status_code": 400, "operation_not_started": True, "terminal": True, "retryable": False,
            }
        generation_options: dict[str, Any] = {
            "num_predict": max(1, int(num_tokens)),
        }
        if context_tokens is not None:
            generation_options["num_ctx"] = context_tokens

        # Hash large local candidates before acquiring a GPU lease or starting the load timer.
        owner = getattr(self.runtime, "fast", self.runtime)
        magnitude = getattr(owner, "magnitude", None)
        magnitude_config = self.config.get("magnitude", {})
        configured_magnitude = (isinstance(magnitude_config, Mapping) and magnitude_config.get("enabled") is True
                                and magnitude_config.get("model") == target_model)
        if ((configured_magnitude or (magnitude is not None and magnitude.supports(target_model)))
                and not callable(getattr(self.scheduler, "submit", None))):
            return {"success": False, "model": target_model,
                    "error": "Scheduler required for Magnitude benchmark admission",
                    "operation_not_started": True, "terminal": True, "retryable": False}
        if configured_magnitude and (magnitude is None or not magnitude.supports(target_model)):
            return {"success": False, "model": target_model, "error": "Magnitude route unavailable",
                    "operation_not_started": True, "terminal": True, "retryable": False}
        magnitude_candidate = None
        magnitude_identity = None
        def verify_magnitude_candidate() -> dict[str, Any] | None:
            nonlocal magnitude_candidate
            if magnitude is not None and magnitude.supports(target_model):
                budget = current_deadline()
                deadline = (budget.deadline if budget is not None else time.monotonic() +
                            float(self.config.get("server", {}).get("request_timeout_seconds", 30)))
                try:
                    magnitude_candidate = magnitude.verify_candidate(deadline=deadline)
                    closure_digest = (magnitude_candidate.get("runtime_closure_sha256")
                                      if isinstance(magnitude_candidate, Mapping) else None)
                    if (not isinstance(magnitude_candidate, Mapping)
                            or not isinstance(magnitude_candidate.get("model_sha256"), str)
                            or len(magnitude_candidate["model_sha256"]) != 64
                            or any(char not in "0123456789abcdef" for char in magnitude_candidate["model_sha256"])
                            or magnitude_candidate.get("runtime_closure_verified") is not True
                            or not isinstance(closure_digest, str) or len(closure_digest) != 64
                            or any(char not in "0123456789abcdef" for char in closure_digest)):
                        raise ValueError("Invalid Magnitude candidate identity or runtime closure")
                except Exception as exc:
                    return {"success": False, "model": target_model, "error": "Magnitude candidate verification failed",
                            "failure_type": type(exc).__name__, "operation_not_started": True,
                            "terminal": True, "retryable": False}
            return None

        if native_context is None and (verification_error := verify_magnitude_candidate()):
            return verification_error

        from .model_policy import resource_device_for_model
        cpu_route = resource_device_for_model(self.runtime, target_model) == "cpu"
        if native_context is not None and cpu_route:
            return native_context_rejected("Long native benchmark requires its configured GPU route")
        if cpu_route:
            generation_options["num_gpu"] = 0
            if not callable(getattr(self.scheduler, "submit", None)):
                return {"success": False, "model": target_model, "error": "CPU route requires scheduler admission",
                        "operation_not_started": True, "terminal": True, "retryable": False}
        initial_vram = {}
        sample_vram = getattr(self.vram_balancer, "sample_vram", None)
        if context_tokens is not None and not cpu_route:
            if native_context is not None and not callable(sample_vram):
                return native_context_rejected("Current native VRAM context admission unavailable")
            if not callable(sample_vram):
                return {
                    "success": False, "operation_not_started": True, "terminal": True, "retryable": False,
                    "model": target_model,
                    "error": "current dynamic VRAM context budget unavailable",
                }
            try:
                initial_vram = sample_vram()
            except Exception:
                if native_context is not None:
                    return native_context_rejected("Current native VRAM context admission unavailable")
                return {
                    "success": False, "operation_not_started": True, "terminal": True, "retryable": False,
                    "model": target_model,
                    "error": "current dynamic VRAM context budget unavailable",
                }
            dynamic_context_tokens = (
                initial_vram.get("dynamic_context_tokens")
                if isinstance(initial_vram, Mapping)
                and initial_vram.get("available") is True
                else None
            )
            if native_context is not None and (
                not isinstance(initial_vram, Mapping) or initial_vram.get("telemetry_stale") is not False
                or initial_vram.get("battery_saver") is not False
                or type(initial_vram.get("context_budget_factor")) not in (int, float)
                or initial_vram["context_budget_factor"] != 1.0
                or type(dynamic_context_tokens) is not int or dynamic_context_tokens < 4096
            ):
                return native_context_rejected("Current native VRAM context admission unavailable or reduced by resource policy")
            if (
                isinstance(dynamic_context_tokens, bool)
                or not isinstance(dynamic_context_tokens, int)
                or dynamic_context_tokens < 4096
            ):
                return {
                    "success": False, "operation_not_started": True, "terminal": True, "retryable": False,
                    "model": target_model,
                    "error": "current dynamic VRAM context budget unavailable",
                }
            # For an exact fixed native cache the generic token-saving base
            # (normally 32K) cannot describe its physical capacity. The fresh
            # non-reduced sample above and ordinary scheduler/native plan still
            # control resource admission. The smaller generic rule is unchanged.
            if native_context is None and context_tokens > dynamic_context_tokens:
                return {
                    "success": False, "operation_not_started": True, "terminal": True, "retryable": False,
                    "model": target_model,
                    "error": "context_tokens exceeds current dynamic VRAM context budget",
                }
        elif not cpu_route and callable(sample_vram):
            try:
                initial_vram = sample_vram()
            except Exception:
                pass

        # No expensive candidate verification for a known-invalid long-window
        # resource sample. The existing pre-lease/cold load verification remains.
        if native_context is not None and (verification_error := verify_magnitude_candidate()):
            return verification_error

        t0: float | None = None
        generation_end: float | None = None
        first_token_time: float | None = None
        tokens_count = 0
        token_count_estimated = True
        prompt_eval_count: int | None = None
        prompt_eval_duration_ns: int | None = None
        context_recovery: dict[str, Any] | None = None
        backend_provider: str | None = None
        response_text = ""
        thinking_chars = 0
        generation_duration_ns: int | None = None
        load_duration_ns: int | None = None
        streaming = False
        sampled_vram_bytes: list[int] = []
        sampled_vram_lock = threading.Lock()
        sampler_stop = threading.Event()
        sampler_thread: threading.Thread | None = None
        loaded_model_vram_bytes: int | None = None
        loaded_model_vram_status = "unavailable"
        loaded_model_context_tokens: int | None = None
        reports_http_attempts = getattr(self.runtime, "_supports_http_attempt_telemetry", False) is True
        inference_attempts = 0
        inference_attempts_lock = threading.Lock()

        def record_inference_attempt(_started_at: float, _success: bool, _error_type: str) -> None:
            nonlocal inference_attempts
            with inference_attempts_lock:
                inference_attempts += 1

        def attempt_observation(result: Mapping[str, Any] | None = None) -> dict[str, Any]:
            if reports_http_attempts:
                with inference_attempts_lock:
                    count = inference_attempts
                if count:
                    return {"inference_attempts": count, "inference_attempts_status": "observed"}
                if isinstance(result, Mapping) and (
                    result.get("operation_not_started") is True or result.get("request_not_sent") is True
                ):
                    return {"inference_attempts": 0, "inference_attempts_status": "observed_zero"}
                return {"inference_attempts": None, "inference_attempts_status": "unknown"}
            if isinstance(result, Mapping) and (
                result.get("operation_not_started") is True or result.get("request_not_sent") is True
            ):
                return {"inference_attempts": 0, "inference_attempts_status": "observed_zero"}
            return {"inference_attempts": None, "inference_attempts_status": "unknown"}

        def observe_loaded_model_vram() -> None:
            nonlocal loaded_model_vram_bytes, loaded_model_vram_status, loaded_model_context_tokens
            # Only the runner that handled this request can supply placement.
            loaded_model_vram_bytes = None
            loaded_model_vram_status = "unavailable"
            loaded_model_context_tokens = None
            details_provider = getattr(self.runtime, "loaded_model_details", None)
            if not callable(details_provider):
                return
            try:
                loaded_details = details_provider(force_refresh=True)
            except TypeError:
                try:
                    loaded_details = details_provider()
                except Exception:
                    return
            except Exception:
                return
            if not isinstance(loaded_details, list):
                return
            matching_contexts = [
                row["context_length"]
                for row in loaded_details
                if isinstance(row, dict)
                and str(row.get("name", row.get("model", ""))).strip().casefold()
                == target_model.strip().casefold()
                and type(row.get("context_length")) is int
                and row["context_length"] > 0
            ]
            if matching_contexts and len(set(matching_contexts)) == 1:
                loaded_model_context_tokens = matching_contexts[0]
            matching_vram = [
                int(round(float(row["vram_bytes"])))
                for row in loaded_details
                if isinstance(row, dict)
                and str(row.get("name", row.get("model", ""))).strip().casefold()
                == target_model.strip().casefold()
                and row.get("placement_observed") is True
                and isinstance(row.get("vram_bytes"), (int, float))
                and not isinstance(row.get("vram_bytes"), bool)
                and math.isfinite(row["vram_bytes"])
                and row["vram_bytes"] >= 0
            ]
            if len(matching_vram) == 1:
                loaded_model_vram_bytes = matching_vram[0]
                loaded_model_vram_status = "observed_loaded_model"

        def sample_vram_once() -> None:
            callback = getattr(self.vram_balancer, "sample_vram", None)
            if not callable(callback):
                return
            try:
                sample = callback()
            except Exception:
                return
            if not isinstance(sample, Mapping):
                return
            used_mb = sample.get("vram_used_mb")
            if (
                isinstance(used_mb, bool)
                or not isinstance(used_mb, (int, float))
                or not math.isfinite(used_mb)
                or used_mb < 0
            ):
                return
            with sampled_vram_lock:
                sampled_vram_bytes.append(int(round(float(used_mb) * 1024 * 1024)))

        def sample_vram_loop() -> None:
            while not sampler_stop.is_set():
                sample_vram_once()
                if sampler_stop.wait(benchmark_sample_interval(self.vram_balancer)):
                    return

        def execute_generation() -> dict[str, Any]:
            nonlocal t0, generation_end
            nonlocal sampler_thread
            nonlocal first_token_time, tokens_count, token_count_estimated, response_text
            nonlocal thinking_chars, generation_duration_ns, load_duration_ns, streaming
            nonlocal prompt_eval_count, prompt_eval_duration_ns
            nonlocal context_recovery
            nonlocal backend_provider, magnitude_identity
            nonlocal loaded_model_context_tokens, loaded_model_vram_bytes, loaded_model_vram_status
            native_resident = None
            if native_context is not None:
                native_resident = native_context.resident(self.runtime, self.config)
                if native_resident is None:
                    return native_context_rejected("Exact native benchmark context is not resident after scheduler admission")
            dispatch_started = False

            def native_authority(runtime: Any) -> bool:
                return (native_context is not None and native_resident is not None
                        and native_context.authority_current(runtime, self.config, native_resident[1]))

            def incomplete_result(value: Mapping[str, Any]) -> dict[str, Any] | None:
                flags = ("outcome_unknown", "cleanup_unconfirmed", "in_progress", "timed_out",
                         "cancelled", "preempted", "partial", "_lah_partial_response", "output_truncated")
                if not value.get("error") and value.get("success") is not False and not any(value.get(k) for k in flags):
                    return None
                failure = {"success": False, "error": str(value.get("error") or "benchmark inference incomplete"),
                           "retryable": False}
                for key in (*flags, "error_code", "job_id", "request_not_sent", "operation_not_started", "terminal"):
                    if key in value:
                        failure[key] = value[key]
                failure.update(attempt_observation(value))
                if value.get("cleanup_unconfirmed") or value.get("in_progress") or (
                    value.get("timed_out") and not value.get("request_not_sent") and not value.get("operation_not_started")
                ):
                    failure["outcome_unknown"] = True
                if context_recovery is not None:
                    failure["context_recovery"] = context_recovery
                return failure

            def observe_magnitude_identity() -> dict[str, Any] | None:
                reader = getattr(self.runtime, "execution_identity", None)
                if not callable(reader) or not isinstance(magnitude_candidate, Mapping):
                    return None
                identity = reader(target_model, provider="magnitude")
                if (not isinstance(identity, Mapping) or identity.get("model") != target_model
                        or identity.get("provider") != "magnitude" or identity.get("device_kind") != "gpu"
                        or identity.get("model_digest") != magnitude_candidate.get("model_sha256")
                        or not identity.get("model_digest") or not identity.get("device")
                        or not isinstance(identity.get("runtime_version"), str)
                        or not isinstance(magnitude_candidate.get("executable_sha256"), str)
                        or not identity["runtime_version"].endswith(":sha256:" + magnitude_candidate["executable_sha256"])
                        or not identity.get("template_digest")
                        or not identity.get("tokenizer_digest") or not identity.get("quantization")):
                    return None
                return dict(identity)

            try:
                before_identity = observe_magnitude_identity() if magnitude_candidate is not None else None
                if magnitude_candidate is not None and before_identity is None:
                    return {"success": False, "error": "Magnitude execution identity unavailable",
                            "operation_not_started": True, "request_not_sent": True,
                            "terminal": True, "retryable": False}
                t0 = time.perf_counter()
                if not cpu_route and callable(getattr(self.vram_balancer, "sample_vram", None)):
                    sampler_thread = threading.Thread(
                        target=sample_vram_loop, name="hardware-benchmark-vram-sampler", daemon=True,
                    )
                    sampler_thread.start()
                if callable(getattr(self.runtime, "generate_stream", None)) and not installed_policy(self.config):
                    streaming = True
                    # Keep reasoning work out of this short hardware measurement.
                    dispatch_started = True
                    for chunk in self.runtime.generate_stream(
                        target_model,
                        prompt,
                        options={**generation_options, "think": False},
                    ):
                        if isinstance(chunk, Mapping):
                            provider = chunk.get("_lah_provider")
                            if isinstance(provider, str) and provider.strip():
                                backend_provider = provider.strip()[:120]
                            recovery = chunk.get("context_recovery")
                            if isinstance(recovery, Mapping):
                                context_recovery = dict(recovery)
                        if isinstance(chunk, Mapping):
                            failure = incomplete_result(chunk)
                            if failure is not None:
                                return failure
                        if isinstance(chunk, dict):
                            recovery = chunk.get("context_recovery")
                            if isinstance(recovery, Mapping):
                                context_recovery = dict(recovery)
                            load_duration = chunk.get("load_duration")
                            if isinstance(load_duration, (int, float)) and math.isfinite(load_duration) and load_duration >= 0:
                                load_duration_ns = int(load_duration)
                            prompt_count = chunk.get("prompt_eval_count")
                            if (
                                isinstance(prompt_count, int)
                                and not isinstance(prompt_count, bool)
                                and prompt_count >= 0
                            ):
                                prompt_eval_count = prompt_count
                            prompt_duration = chunk.get("prompt_eval_duration")
                            if (
                                isinstance(prompt_duration, (int, float))
                                and not isinstance(prompt_duration, bool)
                                and math.isfinite(prompt_duration)
                                and prompt_duration >= 0
                            ):
                                prompt_eval_duration_ns = int(prompt_duration)
                            eval_count = _positive_backend_token_count(chunk.get("eval_count"))
                            if eval_count is not None:
                                tokens_count = eval_count
                                token_count_estimated = False
                            eval_duration = _positive_metric_int(chunk.get("eval_duration"))
                            if eval_duration is not None:
                                generation_duration_ns = eval_duration
                            visible = str(chunk.get("response", chunk.get("text", "")) or "")
                            response_text += visible
                            thinking_chars += len(str(chunk.get("thinking", "") or ""))
                        else:
                            visible = str(chunk or "")
                            response_text += visible
                        if visible and first_token_time is None:
                            first_token_time = time.perf_counter()
                    if not response_text and thinking_chars:
                        failure = {"success": False, "error": "benchmark produced thinking-only output",
                                   "measurement_warning": "thinking_only_output", "thinking_chars": thinking_chars}
                        if context_recovery is not None:
                            failure["context_recovery"] = context_recovery
                        return failure
                elif callable(getattr(self.runtime, "request_stream", None)):
                    streaming = True

                    def record_stream_chunk(chunk: Any) -> None:
                        nonlocal first_token_time, response_text
                        visible = str(chunk or "")
                        if visible:
                            response_text += visible
                            if first_token_time is None:
                                first_token_time = time.perf_counter()

                    request_payload = {
                            "model": target_model,
                            "prompt": prompt,
                            "stream": True,
                            "think": False,
                            "options": generation_options,
                        }
                    if installed_policy(self.config):
                        try:
                            vram_status = self.vram_balancer.status() if self.vram_balancer else {}
                            battery_saver = vram_status.get("battery_saver") is True
                            vram_free_mb = (
                                vram_status.get("vram_available_mb")
                                if vram_status.get("available", "vram_available_mb" in vram_status)
                                else None
                            )
                        except Exception:
                            battery_saver = False
                            vram_free_mb = None
                        dispatch_started = True
                        result = explicit_evaluation_request(
                            self.runtime, request_payload, on_delta=record_stream_chunk,
                            on_request_attempt=record_inference_attempt if reports_http_attempts else None,
                            context_budget_factor=0.5 if battery_saver else 1.0,
                            vram_free_mb=vram_free_mb,
                            **({"native_benchmark_context": native_context.context,
                                "native_benchmark_provider": native_context.backend,
                                "native_benchmark_authority": native_authority}
                               if native_context is not None else {}),
                        )
                    else:
                        dispatch_started = True
                        request_kwargs = ({"on_request_attempt": record_inference_attempt}
                                          if reports_http_attempts else {})
                        result = self.runtime.request_stream(
                            "/api/generate", request_payload, record_stream_chunk, **request_kwargs,
                        )
                    if not isinstance(result, dict):
                        return {"success": False, "error": "benchmark stream runtime returned a non-object response"}
                    result = {**result, **attempt_observation(result)}
                    recovery = result.get("context_recovery")
                    if isinstance(recovery, Mapping):
                        context_recovery = dict(recovery)
                    provider = result.get("_lah_provider")
                    if isinstance(provider, str) and provider.strip():
                        backend_provider = provider.strip()[:120]
                    incomplete = any(result.get(key) for key in (
                        "outcome_unknown", "cleanup_unconfirmed", "in_progress", "timed_out",
                        "cancelled", "preempted", "partial", "_lah_partial_response", "output_truncated",
                    ))
                    if result.get("error") or result.get("success") is False or incomplete:
                        failure = {"success": False, "error": str(result.get("error", "benchmark stream request failed"))}
                        for key in ("error_code", "job_id", "timed_out", "outcome_unknown", "cleanup_unconfirmed",
                                    "in_progress", "cancelled", "preempted", "partial", "_lah_partial_response",
                                    "output_truncated", "request_not_sent", "operation_not_started", "terminal",
                                    "_lah_backend_completed", "retryable"):
                            if key in result:
                                failure[key] = result[key]
                        if incomplete:
                            failure["retryable"] = False
                            if (result.get("cleanup_unconfirmed") or result.get("in_progress") or
                                (result.get("timed_out") and not result.get("request_not_sent") and
                                 not result.get("operation_not_started"))):
                                failure["outcome_unknown"] = True
                        if context_recovery is not None:
                            failure["context_recovery"] = context_recovery
                        return failure
                    if native_context is not None and (result.get("done") is not True
                            or backend_provider != native_context.backend or context_recovery is not None
                            or result.get("_lah_retry_count", 0) != 0):
                        return {"success": False, "error_code": "benchmark_context_unverified",
                                "error": "Native benchmark did not complete on its expected fixed route",
                                "retryable": False, "terminal": True}
                    if not response_text:
                        response_text = str(result.get("response", result.get("text", "")) or "")
                    thinking_chars = len(str(result.get("thinking", "") or ""))
                    tokens_count = _positive_backend_token_count(result.get("eval_count")) or 0
                    token_count_estimated = tokens_count <= 0
                    generation_duration_ns = _positive_metric_int(result.get("eval_duration"))
                    load_duration = result.get("load_duration")
                    if isinstance(load_duration, (int, float)) and math.isfinite(load_duration) and load_duration >= 0:
                        load_duration_ns = int(load_duration)
                    result_prompt_count = result.get("prompt_eval_count")
                    if (
                        isinstance(result_prompt_count, int)
                        and not isinstance(result_prompt_count, bool)
                        and result_prompt_count >= 0
                    ):
                        prompt_eval_count = result_prompt_count
                    result_prompt_duration = result.get("prompt_eval_duration")
                    if (
                        isinstance(result_prompt_duration, (int, float))
                        and not isinstance(result_prompt_duration, bool)
                        and math.isfinite(result_prompt_duration)
                        and result_prompt_duration > 0
                    ):
                        prompt_eval_duration_ns = int(result_prompt_duration)
                    if not response_text and thinking_chars:
                        failure = {"success": False, "error": "benchmark produced thinking-only output",
                                   "measurement_warning": "thinking_only_output", "thinking_chars": thinking_chars}
                        if context_recovery is not None:
                            failure["context_recovery"] = context_recovery
                        return failure
                elif callable(getattr(self.runtime, "generate", None)):
                    dispatch_started = True
                    res = self.runtime.generate(
                        target_model,
                        prompt,
                        options={**generation_options, "think": False},
                    )
                    if not isinstance(res, dict):
                        return {"success": False, "error": "benchmark runtime returned a non-object response"}
                    recovery = res.get("context_recovery")
                    if isinstance(recovery, Mapping):
                        context_recovery = dict(recovery)
                    provider = res.get("_lah_provider")
                    if isinstance(provider, str) and provider.strip():
                        backend_provider = provider.strip()[:120]
                    failure = incomplete_result(res)
                    if failure is not None:
                        return failure
                    recovery = res.get("context_recovery")
                    if isinstance(recovery, Mapping):
                        context_recovery = dict(recovery)
                    response_text = str(res.get("response", res.get("text", "")) or "")
                    thinking_chars = len(str(res.get("thinking", "") or ""))
                    tokens_count = _positive_backend_token_count(res.get("eval_count")) or 0
                    token_count_estimated = tokens_count <= 0
                    generation_duration_ns = _positive_metric_int(res.get("eval_duration"))
                    load_duration = res.get("load_duration")
                    if isinstance(load_duration, (int, float)) and math.isfinite(load_duration) and load_duration >= 0:
                        load_duration_ns = int(load_duration)
                    if not response_text:
                        failure = {"success": False, "error": "benchmark produced no visible output",
                                   "measurement_warning": "thinking_only_output" if thinking_chars else "empty_visible_output",
                                   "thinking_chars": thinking_chars}
                        if context_recovery is not None:
                            failure["context_recovery"] = context_recovery
                        return failure
                else:
                    return {"success": False, "error": "Runtime does not support generation"}
            except BudgetExceededError as exc:
                return {**exc.result(), **attempt_observation()}
            except Exception as exc:
                return {"success": False, "error": f"Benchmark generation failed: {exc}",
                        "retryable": False, **({"outcome_unknown": True} if dispatch_started else
                        {"operation_not_started": True, "request_not_sent": True}),
                        **attempt_observation()}
            finally:
                # Exclude sampler cleanup and placement metadata from latency.
                generation_end = time.perf_counter()
                sampler_stop.set()
                if sampler_thread is not None:
                    sampler_thread.join(timeout=0.5)
            if magnitude_candidate is not None:
                after_identity = observe_magnitude_identity()
                if after_identity != before_identity or backend_provider != "magnitude":
                    return {"success": False, "error": "Magnitude execution identity changed or provider unverified",
                            "terminal": True, "retryable": False, **attempt_observation()}
                magnitude_identity = after_identity
            # Observe after generation while the scheduler still owns execution.
            # Cold qualification can supply its in-stream snapshot here.
            if native_context is not None:
                post = native_context.resident(self.runtime, self.config)
                if (post is None or native_resident is None or post[0]["endpoint_id"] != native_resident[0]["endpoint_id"]
                        or not all(a is b for a, b in zip(post[1], native_resident[1], strict=True))):
                    return {"success": False, "error_code": "benchmark_context_unverified",
                            "error": "Native benchmark owner or allocated context changed during the attempt",
                            "retryable": False, "terminal": True}
                loaded_model_context_tokens = native_context.context
                row = post[0]
                if row.get("placement_observed") is True and type(row.get("vram_bytes")) is int and row["vram_bytes"] >= 0:
                    loaded_model_vram_bytes = row["vram_bytes"]
                    loaded_model_vram_status = "observed_loaded_model"
            else:
                observe_loaded_model_vram()
            if not response_text:
                failure = {"success": False, "error": "benchmark produced no visible output",
                           "measurement_warning": "thinking_only_output" if thinking_chars else "empty_visible_output",
                           "thinking_chars": thinking_chars, **attempt_observation()}
                if context_recovery is not None:
                    failure["context_recovery"] = context_recovery
                return failure
            return {"success": True, **attempt_observation({"success": True})}

        scheduler_result: Mapping[str, Any] = {}
        scheduler_submit = getattr(self.scheduler, "submit", None)
        if callable(scheduler_submit):
            server_config = self.config.get("server", {})
            server_config = server_config if isinstance(server_config, Mapping) else {}
            try:
                wait_timeout = max(0.05, min(120.0, float(server_config.get("request_timeout_seconds", 120.0))))
                scheduler_limit = getattr(self.scheduler, "max_caller_wait_timeout", wait_timeout)
                if isinstance(scheduler_limit, (int, float)) and not isinstance(scheduler_limit, bool):
                    wait_timeout = min(wait_timeout, max(0.05, float(scheduler_limit)))
            except (TypeError, ValueError, OverflowError):
                wait_timeout = 30.0
            deadline = current_deadline()
            if deadline is not None:
                wait_timeout = min(wait_timeout, deadline.remaining_seconds)
            try:
                scheduled = scheduler_submit(
                    target_model, source="benchmark", execute=execute_generation, priority=2,
                    wait_timeout=wait_timeout,
                    **({"cpu_context_tokens": context_tokens, "request_context_tokens": context_tokens}
                       if cpu_route and context_tokens is not None else
                       {"request_context_tokens": native_context.context} if native_context is not None else {}),
                )
            except Exception as exc:
                from .scheduler import QueueFullError, SchedulerTimeoutError

                result: dict[str, Any] = {"success": False, "model": target_model, "error": type(exc).__name__}
                if isinstance(exc, QueueFullError):
                    admission = exc.admission if isinstance(exc.admission, Mapping) else {}
                    reason = admission.get("reason")
                    result["error"] = str(exc)
                    if isinstance(reason, str) and reason:
                        result["error_code"] = reason
                    result["admission_state"] = exc.admission_state
                    result["retryable"] = exc.retryable
                    result["terminal"] = exc.terminal
                    vram_admission = admission.get("vram_admission")
                    if isinstance(vram_admission, str):
                        result["vram_admission"] = vram_admission
                    for key in ("vram_required_bytes", "vram_incremental_required_bytes",
                                "vram_available_bytes", "vram_admission_budget_bytes"):
                        value = admission.get(key)
                        if type(value) is int and value >= 0:
                            result[key] = value
                    for key, allowed in (
                        ("vram_admission_phase", {"post_unload", "pre_dispatch"}),
                        ("vram_estimate_source", {"measured", "configured", "measured_and_configured",
                                                  "runner_adaptive_moe_fit", "unknown"}),
                    ):
                        value = admission.get(key)
                        if isinstance(value, str) and value in allowed:
                            result[key] = value
                if isinstance(exc, TimeoutError):
                    result.update(timed_out=True, outcome_unknown=True, retryable=False)
                    if isinstance(exc, SchedulerTimeoutError):
                        result["error_code"] = exc.error_code
                        result["scheduler_state"] = exc.state
                        if isinstance(exc.wait_reason, str):
                            result["wait_reason"] = exc.wait_reason
                        if exc.state == "pending":
                            result.update(outcome_unknown=False, request_not_sent=True, operation_not_started=True)
                        result["job_id"] = exc.job_id
                return result
            if not isinstance(scheduled, Mapping):
                return {"success": False, "model": target_model, "error": "scheduler returned a non-object result"}
            scheduler_result = scheduled
            incomplete_schedule = any(scheduled.get(key) for key in (
                "outcome_unknown", "cleanup_unconfirmed", "in_progress", "timed_out",
                "cancelled", "preempted", "partial", "_lah_partial_response", "output_truncated",
            ))
            if scheduled.get("success") is not True or incomplete_schedule:
                result = {"success": False, "model": target_model,
                          "error": str(scheduled.get("error", "benchmark inference was not admitted"))}
                for key in ("error_code", "job_id", "admission", "admission_state", "timed_out",
                            "outcome_unknown", "cleanup_unconfirmed", "request_not_sent", "operation_not_started",
                            "in_progress", "cancelled", "preempted", "partial", "_lah_partial_response",
                            "output_truncated", "retryable", "terminal"):
                    if key in scheduled:
                        result[key] = scheduled[key]
                preparation_failure = _preparation_failure_projection(scheduled.get("preparation_failure"))
                if preparation_failure:
                    result["preparation_failure"] = preparation_failure
                if native_context is not None:
                    if type(scheduled.get("status_code")) is int:
                        result["status_code"] = scheduled["status_code"]
                    result.update(attempt_observation(scheduled))
                if incomplete_schedule:
                    result["retryable"] = False
                    if (scheduled.get("cleanup_unconfirmed") or scheduled.get("in_progress") or
                            (scheduled.get("timed_out") and not scheduled.get("request_not_sent") and
                             not scheduled.get("operation_not_started"))):
                        result["outcome_unknown"] = True
                return result
        else:
            if (magnitude is not None and magnitude.supports(target_model)) or configured_magnitude:
                return {"success": False, "model": target_model,
                        "error": "Scheduler required for Magnitude benchmark admission",
                        "operation_not_started": True, "terminal": True, "retryable": False}
            llama_config = self.config.get("llama_cpp", {})
            if isinstance(llama_config, Mapping) and llama_config.get("managed_with_ollama") is True:
                return {"success": False, "model": target_model,
                        "error": "Scheduler required for managed llama.cpp benchmark preparation"}
            direct = execute_generation()
            if direct.get("success") is not True:
                return {"success": False, "model": target_model, **direct}

        queue_wait_ms = scheduler_result.get("_lah_scheduler_queue_wait_ms")

        if not response_text:
            failure = {
                "success": False,
                "model": target_model,
                "error": "benchmark produced no visible output",
                "measurement_warning": "thinking_only_output" if thinking_chars else "empty_visible_output",
                "thinking_chars": thinking_chars,
            }
            if context_recovery is not None:
                failure["context_recovery"] = context_recovery
            return failure
        if tokens_count <= 0:
            tokens_count = len(response_text.split())
            token_count_estimated = True

        t_end = generation_end if generation_end is not None else time.perf_counter()

        generation_start = t0 if t0 is not None else t_end
        call_latency_ms = round(max(0.0, (t_end - generation_start) * 1000), 2)
        ttft_ms = (
            round(max(0.0, (first_token_time - generation_start) * 1000), 2)
            if streaming and first_token_time is not None
            else None
        )
        latency_basis = "ttft" if ttft_ms is not None else "full_call"
        score_latency_ms = ttft_ms if ttft_ms is not None else call_latency_ms
        gen_duration = max(0.001, (generation_duration_ns / 1e9) if generation_duration_ns else t_end - (first_token_time or generation_start) if streaming else t_end - generation_start)
        tps = round(tokens_count / gen_duration, 2) if tokens_count > 0 else 0.0

        # Composite score 0..100 based on the available latency measurement and TPS.
        score: float | None
        measurement_warning = ""
        if tokens_count < 2:
            score = None
            measurement_warning = "insufficient_output_tokens"
        else:
            # Use a smooth score: the previous hard 500 ms TTFT cutoff made
            # every realistic Windows model score the same 60/100 once TTFT was
            # above the cutoff.  This keeps 0..100 bounded while preserving
            # meaningful separation for routing and benchmark history.
            tps_part = min(60.0, (tps / 100.0) * 60.0)
            latency_part = min(40.0, 40.0 * math.exp(-max(0.0, score_latency_ms) / 3000.0))
            score = round(tps_part + latency_part, 1)

        final_vram = {}
        if not cpu_route and self.vram_balancer and hasattr(self.vram_balancer, "sample_vram"):
            try:
                final_vram = self.vram_balancer.sample_vram()
            except Exception:
                pass

        model_digest = None
        model_digest_status = "unavailable"
        digest_provider = getattr(self.runtime, "model_digest", None)
        if magnitude_identity is not None:
            model_digest = magnitude_identity["model_digest"]
            model_digest_status = "owned_magnitude_verified"
        elif native_context is not None:
            model_digest = native_context.digest
            model_digest_status = "backend_reported_installed"
        elif callable(digest_provider):
            try:
                candidate_digest = digest_provider(target_model)
            except Exception:
                candidate_digest = None
            if (
                isinstance(candidate_digest, str)
                and len(candidate_digest) == 64
                and all(char in "0123456789abcdefABCDEF" for char in candidate_digest)
            ):
                model_digest = candidate_digest.lower()
                model_digest_status = "backend_reported_installed"

        record: dict[str, Any] = {
            "timestamp": time.time(),
            "model": target_model,
            "request_identity": {
                "prompt_sha256": hashlib.sha256(prompt.encode("utf-8")).hexdigest(),
                "max_output_tokens": generation_options["num_predict"],
                "requested_context_tokens": context_tokens,
                "thinking": False,
            },
            "model_digest": model_digest,
            "model_digest_status": model_digest_status,
            "loaded_model_vram_bytes": loaded_model_vram_bytes,
            "loaded_model_vram_status": loaded_model_vram_status,
            "tokens_generated": tokens_count,
            "token_count_estimated": token_count_estimated,
            "whitespace_token_estimate": tokens_count if token_count_estimated else None,
            "token_count_method": (
                "whitespace_token_estimate_not_model_tokenization"
                if token_count_estimated
                else "backend_eval_count"
            ),
            "ttft_ms": ttft_ms,
            "call_latency_ms": call_latency_ms,
            "latency_basis": latency_basis,
            "tokens_per_second": tps,
            "hardware_score": score,
            "generation_duration_ms": round(gen_duration * 1000, 2),
            "load_duration_ms": round(load_duration_ns / 1_000_000, 2) if load_duration_ns is not None else None,
            "output_chars": len(response_text),
            "streaming": streaming,
            "initial_vram": initial_vram,
            "final_vram": final_vram,
            "vram_measurement_state": (
                "not_applicable" if cpu_route
                else "sampled"
                if isinstance(initial_vram, Mapping) and initial_vram.get("available") is True
                else "unavailable"
                if isinstance(initial_vram, Mapping) and initial_vram.get("available") is False
                else "unknown"
            ),
            **attempt_observation({"success": True}),
        }
        if magnitude_identity is not None:
            record["execution_identity"] = {key: magnitude_identity.get(key) for key in (
                "model", "model_digest", "provider", "quantization", "tokenizer_digest", "template_digest",
                "runtime_version", "device_kind", "device", "device_observation", "max_context_tokens", "identity_source",
            )}
            record["candidate_provenance"] = {key: magnitude_candidate.get(key) for key in (
                "schema", "declared_revision", "model_sha256", "executable_sha256", "manifest_sha256", "native_build",
                "runtime_closure_verified", "runtime_closure_sha256",
            )}
        if context_tokens is not None:
            record["requested_context_tokens"] = context_tokens
            context_qualified = (
                loaded_model_context_tokens is not None
                and loaded_model_context_tokens >= context_tokens
            )
            record["context_qualified"] = context_qualified
            record["context_qualification_status"] = (
                "unknown"
                if loaded_model_context_tokens is None
                else "verified"
                if context_qualified
                else "below_requested"
            )
        if context_recovery is not None:
            record["context_recovery"] = context_recovery
        if backend_provider is not None:
            record["backend_provider"] = backend_provider
        if loaded_model_context_tokens is not None:
            record["loaded_model_context_tokens"] = loaded_model_context_tokens
        if measurement_warning:
            record["measurement_warning"] = measurement_warning
        if prompt_eval_count is not None:
            record["prompt_eval_count"] = prompt_eval_count
            record["prompt_eval_count_method"] = "backend_prompt_eval_count"
        if prompt_eval_duration_ns is not None:
            record["prompt_eval_duration_ms"] = round(
                prompt_eval_duration_ns / 1_000_000, 2
            )
        if (
            prompt_eval_count is not None
            and prompt_eval_duration_ns is not None
            and prompt_eval_duration_ns > 0
        ):
            record["prefill_tokens_per_second"] = round(
                prompt_eval_count / (prompt_eval_duration_ns / 1_000_000_000), 2
            )
        if (
            not isinstance(queue_wait_ms, bool)
            and isinstance(queue_wait_ms, (int, float))
            and math.isfinite(queue_wait_ms)
            and queue_wait_ms >= 0
        ):
            record["queue_wait_ms"] = round(float(queue_wait_ms), 2)
        with sampled_vram_lock:
            if sampled_vram_bytes:
                record["peak_vram_bytes"] = max(sampled_vram_bytes)
                record["peak_vram_scope"] = "device_wide_sampled_during_inference"

        self._persist_record(record)
        return {"success": True, **record}

    def _persist_record(self, record: dict[str, Any]) -> None:
        self.benchmarks_path.parent.mkdir(parents=True, exist_ok=True)
        file_lock = getattr(self, "_file_lock", None)
        if file_lock is None:
            file_lock = threading.Lock()
            self._file_lock = file_lock
        with file_lock, exclusive_file_update(self.benchmarks_path):
            history: list[dict[str, Any]] = []
            if self.benchmarks_path.exists():
                history = json.loads(self.benchmarks_path.read_text(encoding="utf-8"))
                if not isinstance(history, list):
                    raise ValueError("benchmark history must be a JSON array")
            history.append(record)
            if len(history) > 50:
                history = history[-50:]
            content = json_dumps(history, indent=2)
            tmp_file = self.benchmarks_path.with_suffix(f".tmp.{os.getpid()}.{secrets.token_hex(4)}")
            tmp_file.write_text(content, encoding="utf-8")
            replace_with_windows_retry(tmp_file, self.benchmarks_path)

    def get_latest_summary(self) -> dict[str, Any]:
        # Status is polled frequently. Reparse only when the stored history
        # changes; callers receive a copy so they cannot alter the cache.
        try:
            stat = self.benchmarks_path.stat()
        except OSError:
            return {"available": False}
        identity = (stat.st_mtime_ns, stat.st_size, stat.st_ino)
        cached = getattr(self, "_latest_summary_cache", None)
        if cached is not None and cached[0] == identity:
            return dict(cached[1])
        summary = self._read_latest_summary()
        if summary.get("available"):
            self._latest_summary_cache = (identity, dict(summary))
        return summary

    def _read_latest_summary(self) -> dict[str, Any]:
        if not self.benchmarks_path.exists():
            return {"available": False}
        try:
            history = json.loads(self.benchmarks_path.read_text(encoding="utf-8"))
            if not history or not isinstance(history, list):
                return {"available": False}
            latest = next(
                (
                    record
                    for record in reversed(history)
                    if isinstance(record, dict) and record.get("record_type") != "t12_case"
                ),
                None,
            )
            if latest is None:
                return {"available": False}
            if latest.get("record_type") == "hardware_attempt" and latest.get("success") is False:
                return {
                    "available": False, "state": "failed_attempt",
                    "model": latest.get("model", ""), "timestamp": latest.get("timestamp"),
                    "outcome_unknown": latest.get("outcome_unknown") is True,
                    "request_not_sent": latest.get("request_not_sent") is True,
                    "operation_not_started": latest.get("operation_not_started") is True,
                    "retryable": latest.get("retryable") is True,
                    **_failed_context_projection(latest.get("requested_context_tokens")),
                }
            ttft_ms = latest.get("ttft_ms")
            call_latency_ms = latest.get("call_latency_ms")
            latency_basis = latest.get("latency_basis")
            if latest.get("streaming") is False:
                ttft_ms = None
            estimated = latest.get("token_count_estimated")
            count_method = latest.get("token_count_method")
            if not (
                (estimated is False and count_method == "backend_eval_count")
                or (estimated is True and count_method == "whitespace_token_estimate_not_model_tokenization")
            ):
                estimated = count_method = None
            return {
                "available": True,
                "model": latest.get("model", ""),
                "ttft_ms": ttft_ms,
                "call_latency_ms": call_latency_ms,
                "latency_basis": latency_basis,
                "tokens_per_second": latest.get("tokens_per_second"),
                "token_count_estimated": estimated,
                "token_count_method": count_method,
                "hardware_score": latest.get("hardware_score"),
                "timestamp": latest.get("timestamp"),
            }
        except Exception:
            return {"available": False}

    def history(self, limit: int = 10) -> list[dict[str, Any]]:
        if not self.benchmarks_path.exists():
            return []
        try:
            data = json.loads(self.benchmarks_path.read_text(encoding="utf-8"))
            if isinstance(data, list):
                return data[-limit:]
            return []
        except Exception:
            return []
