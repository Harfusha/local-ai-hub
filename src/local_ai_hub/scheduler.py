from __future__ import annotations

import contextvars
import copy
import hashlib
import json
import logging
import math
import os
import re
import secrets
import threading
import time
from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from .external_gpu_reservation import ExternalGpuReservationStore
from .gpu_monitor import is_battery_saver_active
from .inference_route import scoped_required_inference_device
from .model_policy import ModelExecutionPolicy
from .state_paths import configured_state_dir
from .trace_context import observer


_INVALID_EXTERNAL_RESERVATION = "invalid"
_MAX_GPU_CAPACITY_SAMPLE_AGE_SECONDS = 5.0
_MAX_HOST_RESOURCE_SAMPLE_AGE_SECONDS = 8.0
_FOREGROUND_GPU_SAMPLE_WAIT_SECONDS = 1.5
_EXTERNAL_GPU_RESERVATION_FILENAME = "external-gpu-reservation"


class _ExecutionTiming:
    """One physical callback's measured preparation, wait and concurrency."""

    def __init__(self, job: Job, concurrency: int) -> None:
        self._lock = threading.Lock()
        self._value = {
            "job_id": job.id, "model": job.model,
            "queue_ms": max(0.0, (job.started_at - job.created_at) * 1000 - job.preparation_ms),
            "preparation_ms": job.preparation_ms, "load_state": job.execution_load_state,
            "concurrency": concurrency,
        }

    def observe_concurrency(self, concurrency: int) -> None:
        with self._lock:
            self._value["concurrency"] = max(self._value["concurrency"], concurrency)

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return dict(self._value)


_CURRENT_EXECUTION_TIMING: contextvars.ContextVar[_ExecutionTiming | None] = contextvars.ContextVar(
    "local_ai_scheduler_execution_timing", default=None,
)


def current_execution_timing() -> dict[str, Any] | None:
    """Read scheduler-owned timing only inside its actual execute callback.

    Queue time excludes preparation attributed to this physical job. A successful
    queued preparation is charged once to the first dispatched job; later jobs
    and completed prewarms use verified warm residency. Concurrency is the maximum
    number of overlapping physical callbacks observed so far, so read again when
    recording the completed physical observation.
    """
    timing = _CURRENT_EXECUTION_TIMING.get()
    return timing.snapshot() if timing is not None else None


def _cpu_time_counters() -> tuple[float, float] | None:
    """Read actual cumulative busy/idle counters without loading an accelerator."""
    if os.name == "nt":
        try:
            import ctypes
            from ctypes import wintypes
            idle, kernel, user = wintypes.FILETIME(), wintypes.FILETIME(), wintypes.FILETIME()
            if not ctypes.windll.kernel32.GetSystemTimes(ctypes.byref(idle), ctypes.byref(kernel), ctypes.byref(user)):
                return None
            def value(item: Any) -> float:
                return float((item.dwHighDateTime << 32) | item.dwLowDateTime)
            return value(kernel) + value(user), value(idle)
        except (AttributeError, OSError, TypeError, ValueError):
            return None
    try:
        with open("/proc/stat", encoding="ascii") as stream:
            row = stream.readline().split()
        if row and row[0] == "cpu" and len(row) >= 5:
            # Guest times are already included in user/nice; avoid counting them
            # twice. I/O wait is idle capacity, not useful model CPU execution.
            values = [float(value) for value in row[1:9]]
            return sum(values), values[3] + (values[4] if len(values) > 4 else 0.0)
    except (OSError, ValueError):
        pass
    try:
        import psutil
        counters = psutil.cpu_times()
        total = sum(counters) - float(getattr(counters, "guest", 0)) - float(getattr(counters, "guest_nice", 0))
        return total, float(counters.idle) + float(getattr(counters, "iowait", 0))
    except (ImportError, OSError, AttributeError, ValueError):
        return None


def _external_gpu_reservation_path(config: Mapping[str, Any]) -> Path:
    scheduler_cfg = config.get("scheduler", {})
    scheduler_cfg = scheduler_cfg if isinstance(scheduler_cfg, Mapping) else {}
    raw_shared_path = scheduler_cfg.get("external_gpu_reservation_path")
    if raw_shared_path is None or raw_shared_path == "":
        return configured_state_dir(config) / _EXTERNAL_GPU_RESERVATION_FILENAME
    if not isinstance(raw_shared_path, (str, os.PathLike)) or isinstance(raw_shared_path, bool):
        raise ValueError("scheduler.external_gpu_reservation_path must be an absolute local path")
    path = Path(raw_shared_path).expanduser()
    if (not path.is_absolute() or path.name != _EXTERNAL_GPU_RESERVATION_FILENAME
            or path.drive.startswith("\\\\") or not path.parent.is_dir()):
        raise ValueError("scheduler.external_gpu_reservation_path must name a fence under an existing local directory")
    for entry in (path, *path.parents):
        is_junction = getattr(entry, "is_junction", None)
        if entry.is_symlink() or (callable(is_junction) and is_junction()):
            raise ValueError("scheduler.external_gpu_reservation_path cannot traverse a link or junction")
    return path.resolve()


def _gpu_telemetry_freshness_reason(resource: Mapping[str, Any]) -> str | None:
    """Reject stale or malformed freshness metadata before using measured VRAM."""
    telemetry_stale = resource.get("telemetry_stale", False)
    if telemetry_stale is True:
        return "vram_telemetry_stale"
    if type(telemetry_stale) is not bool:
        return "vram_telemetry_unavailable"
    if resource.get("available") is not True:
        return None
    sample_age_seconds = resource.get("sample_age_seconds")
    if (
        isinstance(sample_age_seconds, bool)
        or not isinstance(sample_age_seconds, (int, float))
        or not math.isfinite(sample_age_seconds)
        or sample_age_seconds < 0
    ):
        return "vram_telemetry_unavailable"
    if sample_age_seconds > _MAX_GPU_CAPACITY_SAMPLE_AGE_SECONDS:
        return "vram_telemetry_stale"
    return None


def _host_resource_pressure_level(resource: Mapping[str, Any]) -> str | None:
    """Derive host pressure only from fresh measured RAM or CPU samples."""
    now = time.time()
    pressures: list[float] = []

    def fresh_timestamp(value: Any) -> bool:
        return (
            isinstance(value, (int, float)) and not isinstance(value, bool)
            and math.isfinite(value) and 0 <= now - float(value) <= _MAX_HOST_RESOURCE_SAMPLE_AGE_SECONDS
        )

    total = resource.get("host_ram_total_bytes")
    available = resource.get("host_ram_available_bytes")
    if (fresh_timestamp(resource.get("host_ram_sample_timestamp"))
            and isinstance(total, int) and not isinstance(total, bool) and total > 0
            and isinstance(available, int) and not isinstance(available, bool)
            and 0 <= available <= total):
        pressures.append(100.0 * (total - available) / total)

    cpu = resource.get("host_cpu_utilization_pct")
    if (resource.get("host_cpu_sample_state") == "available"
            and fresh_timestamp(resource.get("host_cpu_sample_timestamp"))
            and isinstance(cpu, (int, float)) and not isinstance(cpu, bool)
            and math.isfinite(cpu) and 0 <= cpu <= 100):
        pressures.append(float(cpu))

    if not pressures:
        return None
    pressure = max(pressures)
    if pressure >= 95.0:
        return "critical"
    if pressure >= 85.0:
        return "high"
    if pressure >= 70.0:
        return "moderate"
    return "nominal"


def _read_external_reservation(path: Any) -> str | None:
    try:
        if path.is_symlink():
            return _INVALID_EXTERNAL_RESERVATION
        with path.open("rb") as stream:
            value = stream.read(65)
    except FileNotFoundError:
        return None
    except OSError:
        return _INVALID_EXTERNAL_RESERVATION
    try:
        digest = value.decode("ascii")
    except UnicodeDecodeError:
        return _INVALID_EXTERNAL_RESERVATION
    return digest if re.fullmatch(r"[0-9a-f]{64}", digest) else _INVALID_EXTERNAL_RESERVATION


_T12_SCENARIO_NAMES = frozenset({"scheduler", "batch", "deadline", "overload", "cancel", "fallback"})
_T12_RESERVED_FIELDS = frozenset({"success", "error_type", "scenario", "status", "metrics", "receipt_id"})
_T12_FIXTURE_CONTRACT_FIELDS = frozenset({"fixture", "fixture_metrics", "measurements", "observations", "receipt_id", "results"})


def _bounded_json_copy(value: Any, budget: list[int], depth: int = 0) -> Any:
    """Copy bounded JSON data for benchmark contracts and observed metrics."""
    if depth > 8 or budget[0] >= 2048:
        raise ValueError("scenario_value_limit")
    budget[0] += 1

    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, str):
        budget[1] += len(value)
        if len(value) > 4096 or budget[1] > 16384:
            raise ValueError("scenario_value_limit")
        return value
    if isinstance(value, int):
        if value.bit_length() > 63:
            raise ValueError("scenario_value_limit")
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError("scenario_value_limit")
        return value
    if isinstance(value, list):
        if len(value) > 256:
            raise ValueError("scenario_value_limit")
        return [_bounded_json_copy(item, budget, depth + 1) for item in value]
    if isinstance(value, Mapping):
        if len(value) > 128:
            raise ValueError("scenario_value_limit")
        copied: dict[str, Any] = {}
        for key, item in value.items():
            if not isinstance(key, str) or not key or len(key) > 256:
                raise ValueError("scenario_value_limit")
            budget[1] += len(key)
            if budget[1] > 16384:
                raise ValueError("scenario_value_limit")
            copied[key] = _bounded_json_copy(item, budget, depth + 1)
        return copied
    raise ValueError("scenario_value_type")


@dataclass(kw_only=True)
class Job:
    id: int
    model: str
    source: str
    priority: int
    execute: Callable[[], dict[str, Any]]
    background: bool = False
    created_at: float = field(default_factory=time.monotonic)
    created_wall: float = field(default_factory=time.time)
    done: threading.Event = field(default_factory=threading.Event)
    result: dict[str, Any] = field(default_factory=dict)
    error: str | None = None
    gpu_outcome_unknown: bool = False
    caller_timed_out: bool = False
    dispatched_at: float = 0.0
    started_at: float = 0.0
    finished_at: float = 0.0
    context: contextvars.Context = field(default_factory=contextvars.copy_context)
    trace_id: str = ""
    admission: dict[str, Any] = field(default_factory=dict)
    required_inference_device: str | None = None
    cancel_event: threading.Event | None = None
    deadline: float | None = None
    estimated_service_ms: float | None = None
    estimated_load_ms: float | None = None
    execution_scope: str = ""
    execution_resource: dict[str, Any] | None = None
    cpu_outcome_unknown: bool = False
    fairness_wait_ms: float = 0.0
    fairness_checked_at: float | None = None
    capacity_retry_at: float = 0.0
    capacity_estimate_required: bool = False
    model_switch_receipt: dict[str, Any] | None = None
    gpu_capacity_lease: dict[str, Any] | None = None
    preparation_ms: float = 0.0
    execution_load_state: str = "unknown"
    execution_timing: _ExecutionTiming | None = None


class QueueFullError(RuntimeError):
    def __init__(self, message: str, *, reason: str = "queue_limit", retryable: bool | None = None, admission: dict[str, Any] | None = None):
        self.admission = admission or {
            "state": "rejected", "reason": reason, "queue_age_ms": 0,
            "retryable": True if retryable is None else bool(retryable),
        }
        self.admission_state = str(self.admission["state"])
        self.reason = str(self.admission.get("reason", reason))
        self.retryable = bool(self.admission.get("retryable", True) if retryable is None else retryable)
        self.terminal = not self.retryable
        super().__init__(message)


def admission_rejection_message(reason: str, *, background: bool) -> str:
    """Describe admission failures without misclassifying foreground requests."""
    reason = str(reason or "resource_pressure")
    if reason == "vram_budget":
        return "insufficient VRAM for model admission"
    if reason == "vram_telemetry_unavailable":
        return "VRAM telemetry unavailable; refusing model admission"
    if reason == "resource_pressure":
        return (
            "resource pressure blocks background admission"
            if background
            else "resource pressure blocks foreground admission"
        )
    return f"model admission rejected: {reason}"


class ModelUnavailableError(RuntimeError):
    def __init__(self, message: str, *, reason: str = "model_unavailable", retryable: bool = True):
        self.admission = {
            "state": "rejected", "reason": reason, "queue_age_ms": 0, "retryable": bool(retryable),
        }
        self.admission_state = "rejected"
        self.retryable = bool(retryable)
        self.terminal = not self.retryable
        super().__init__(message)


class SchedulerTimeoutError(TimeoutError):
    """Caller deadline expired while a scheduler job was still pending/running.

    The job is intentionally not force-cancelled once dispatched: the runtime
    request may own a socket or a model runner that cannot be safely interrupted
    from this thread.  Structured metadata lets the service return a safe,
    retryable response without pretending the work was cancelled.
    """

    def __init__(self, job: Job, state: str, wait_timeout: float, *, wait_reason: str | None = None):
        self.job = job
        self.job_id = job.id
        self.state = state
        self.wait_timeout = max(0.0, float(wait_timeout))
        self.wait_reason = wait_reason
        self.retryable = True
        self.terminal = False
        self.error_code = "scheduler_caller_timeout"
        super().__init__(f"job {job.id} did not finish before caller timeout ({state})")


class SchedulerCancelledError(InterruptedError):
    """Caller cancellation ended its wait before a scheduler job completed."""

    def __init__(self, job: Job, state: str):
        self.job = job
        self.job_id = job.id
        self.state = state
        self.error_code = "scheduler_caller_cancelled"
        super().__init__(f"job {job.id} was cancelled by its caller ({state})")


def _safe_int(val: Any, default: int, min_val: int | None = None, max_val: int | None = None) -> int:
    if isinstance(val, bool) or val is None:
        return default
    try:
        if isinstance(val, float) and not math.isfinite(val):
            return default
        res = int(val)
    except (ValueError, TypeError, OverflowError):
        return default
    if min_val is not None and res < min_val:
        return min_val
    if max_val is not None and res > max_val:
        return max_val
    return res


def _safe_float(val: Any, default: float, min_val: float | None = None, max_val: float | None = None) -> float:
    if isinstance(val, bool) or val is None:
        return default
    try:
        res = float(val)
        if not math.isfinite(res):
            return default
    except (ValueError, TypeError, OverflowError):
        return default
    if min_val is not None and res < min_val:
        return min_val
    if max_val is not None and res > max_val:
        return max_val
    return res


class AffinityScheduler:
    """Shared model-affinity scheduler with idle-only background work.

    Interactive work always wins. Background/preprocessing jobs are dispatched only
    after an idle grace period and are considered when no foreground work is queued.
    Background work is deliberately split into small jobs by the preprocessor so a
    foreground request can take over between micro-steps.
    """

    def __init__(self, runtime: Any, config: dict[str, Any], *, execution_pool: Any | None = None):
        config = config if isinstance(config, dict) else {}
        cfg = config.get("scheduler", {}) if isinstance(config.get("scheduler"), dict) else {}
        for retired_key in ("max_queued_per_tenant", "max_inflight_per_tenant"):
            if retired_key in cfg:
                raise ValueError(f"scheduler.{retired_key} was removed; Local AI Hub has a single local owner")
        bg_cfg = config.get("preprocessing", {}) if isinstance(config.get("preprocessing"), dict) else {}
        self.config = config
        self.runtime = runtime
        self.model_policy = ModelExecutionPolicy(config)
        self.max_parallel = _safe_int(cfg.get("max_parallel"), 1, min_val=1)
        if execution_pool is not None:
            limits = getattr(execution_pool, "category_limits", {})
            inference_limit = limits.get("inference") if isinstance(limits, dict) else None
            if type(inference_limit) is int and inference_limit > 0:
                self.max_parallel = min(self.max_parallel, inference_limit)
        self.max_queue = _safe_int(cfg.get("max_queue"), 256, min_val=1)
        self.batch_jobs = _safe_int(cfg.get("affinity_batch_jobs"), 8, min_val=1)
        self.batch_seconds = _safe_float(cfg.get("affinity_batch_seconds"), 75.0, min_val=0.0)
        self.max_other_wait = _safe_float(cfg.get("max_other_model_wait_seconds"), 45.0, min_val=0.0)
        self.switch_cooldown = _safe_float(cfg.get("switch_cooldown_seconds"), 1.0, min_val=0.0)
        self.switch_failure_cooldown = _safe_float(cfg.get("model_switch_failure_cooldown_seconds"), 20.0, min_val=1.0)
        self.idle_timeout_seconds = _safe_float(cfg.get("idle_timeout_seconds"), 300.0, min_val=0.0)
        resilience_cfg = config.get("resilience", {}) if isinstance(config.get("resilience"), dict) else {}
        server_timeout = _safe_float(config.get("server", {}).get("request_timeout_seconds") if isinstance(config.get("server"), dict) else 210, 210.0, min_val=1.0)
        configured_default_wait = _safe_float(resilience_cfg.get("scheduler_wait_timeout_seconds"), server_timeout + 15.0, min_val=0.05)
        client_cfg = config.get("client", {}) if isinstance(config.get("client"), dict) else {}
        max_client_timeout = _safe_float(client_cfg.get("max_request_timeout_seconds"), 900.0, min_val=1.0)
        self.max_caller_wait_timeout = _safe_float(cfg.get("max_caller_wait_timeout_seconds"), max_client_timeout, min_val=0.05)
        self.default_caller_wait_timeout = min(configured_default_wait, self.max_caller_wait_timeout)
        self.unload_others = _safe_int(cfg.get("max_loaded_models"), 1) <= 1
        self.background_idle_grace = _safe_float(bg_cfg.get("idle_grace_seconds"), 3.0, min_val=0.0)
        self.background_switch_grace = max(self.background_idle_grace, _safe_float(bg_cfg.get("model_switch_idle_seconds"), 10.0, min_val=0.0))
        self.status_max_items = _safe_int(cfg.get("status_max_items"), 64, min_val=1, max_val=256)
        self.cache_stats_max_items = _safe_int(cfg.get("cache_stats_max_items"), 32, min_val=1, max_val=256)

        self._cond = threading.Condition()
        self._pending: list[Job] = []
        self._job_id = 0
        self._active_model: str | None = None
        self._verified_resident_model: str | None = None
        self._pending_preparation_timing: dict[str, Any] | None = None
        self._active_since = 0.0
        self._active_dispatched = 0
        self._inflight = 0
        self._inflight_background = 0
        self._inflight_jobs: dict[int, Job] = {}
        self._switch_sequence = 0
        self._last_switch = 0.0
        self._switching = False
        self._idle_owned_model: str | None = None
        self._last_model_activity = time.monotonic()
        self._started_at = time.time()
        self._idle_unload_state = "not_requested"
        self._idle_maintenance_callbacks: list[Callable[[], Any]] = []
        self._model_blocked_until: dict[str, float] = {}
        self._model_last_error: dict[str, str] = {}
        self._model_vram_bytes: dict[str, int] = {}
        self._vram_context_gaps: dict[str, str] = {}
        self._background_cpu_leases: dict[str, dict[str, Any]] = {}
        self._cpu_model_leases: dict[str, dict[str, Any]] = {}
        self._active_execution_resource: dict[str, Any] | None = None
        self._preparing_execution_resource: dict[str, Any] | None = None
        self._cpu_sample_lock = threading.Lock()
        self._cpu_sample_previous: tuple[float, float, float] | None = None
        self._cpu_sample_usage: tuple[float, float] | None = None
        self._running = True
        self._last_foreground_activity = time.monotonic()
        self._foreground_generation = 0
        self._foreground_preempt_hook: Callable[[], bool | None] | None = None
        self._foreground_preempting = False
        self._background_gpu_lease = False
        self._external_gpu_path = None
        self._external_gpu_store = None
        server_cfg = config.get("server", {}) if isinstance(config, Mapping) else {}
        scheduler_cfg = config.get("scheduler", {}) if isinstance(config, Mapping) else {}
        has_state_dir = isinstance(server_cfg, Mapping) and bool(server_cfg.get("state_dir"))
        has_shared_reservation_path = (
            isinstance(scheduler_cfg, Mapping)
            and scheduler_cfg.get("external_gpu_reservation_path") not in (None, "")
        )
        if has_state_dir or has_shared_reservation_path:
            self._external_gpu_path = _external_gpu_reservation_path(config)
            self._external_gpu_store = ExternalGpuReservationStore(self._external_gpu_path)
        self._external_gpu_token = _read_external_reservation(self._external_gpu_path) if self._external_gpu_path else None
        self._external_gpu_owned = False
        self._external_gpu_generation: str | None = None
        self._external_gpu_expiry_monotonic: float | None = None
        self._external_gpu_operator_release_marker = (
            self._external_gpu_store.operator_release_marker() if self._external_gpu_store is not None else None
        )
        if self._external_gpu_store is not None:
            reservation = self._external_gpu_store.read()
            if reservation is not None and reservation.get("token_digest") == self._external_gpu_token:
                self._external_gpu_generation = reservation.get("generation")
                self._external_gpu_expiry_monotonic = time.monotonic() + max(
                    0.0, float(reservation["expires_at"]) - time.time()
                )
        self._internal_gpu_digest: str | None = None
        self._internal_gpu_uncertain = False
        self._internal_gpu_uncertain_since: float | None = None
        self._internal_gpu_heartbeat_stop: threading.Event | None = None
        self._gpu_prepare_in_progress = False
        self._switch_not_started = False
        self._execution_pool = execution_pool
        self._owns_executor = execution_pool is None
        self._executor = (
            ThreadPoolExecutor(max_workers=self.max_parallel, thread_name_prefix="local-ai")
            if execution_pool is None
            else None
        )
        self._stats = {
            "submitted": 0,
            "completed": 0,
            "failed": 0,
            "model_switches": 0,
            "affinity_dispatches": 0,
            "evictions": 0,
            "queue_rejections": 0,
            "prewarms": 0,
            "caller_timeouts": 0,
            "cancelled_pending": 0,
            "switch_time_ms": 0.0,
            "successful_switch_time_ms": 0.0,
            "background_submitted": 0,
            "background_dispatched": 0,
            "background_completed": 0,
            "background_failed": 0,
            "background_yields": 0,
            "background_gpu_lease_rejections": 0,
            "model_switch_failures": 0,
            "model_fast_rejections": 0,
        }

        try:
            # Do not blindly trust a model loaded by another Ollama client. A runner
            # with a tiny default context must pass through prepare_model() before it
            # becomes the scheduler's active profile.
            details = runtime.loaded_model_details() if hasattr(runtime, "loaded_model_details") else []
            self._record_profile_vram(details)
            for row in details:
                name = str(row.get("name", "")) if isinstance(row, dict) else ""
                ctx = int(row.get("context_length", 0) or 0) if isinstance(row, dict) else 0
                if name and ctx >= self.model_policy.profile(name).num_ctx:
                    requires_admission = getattr(runtime, "requires_post_unload_admission", None)
                    if callable(requires_admission) and requires_admission(name):
                        # Mixed backends must establish provider ownership and the
                        # port guard even when a matching runner already exists.
                        continue
                    self._active_model = name
                    self._verified_resident_model = name
                    self._active_since = time.monotonic()
                    break
        except Exception:
            pass

        self._dispatcher = threading.Thread(target=self._dispatch_loop, name="local-ai-dispatcher", daemon=True)
        self._dispatcher.start()

    def run_benchmark_scenario(
        self,
        *,
        name: str,
        contract: Mapping[str, Any],
        resource_sampler: Any | None = None,
    ) -> dict[str, Any]:
        """Expose only validated measurements from a runtime scenario executor.

        The runtime owns scenario execution and receipt provenance. This adapter
        never treats input contract values as observations or creates receipts.
        """
        if not isinstance(name, str) or name not in _T12_SCENARIO_NAMES:
            return {"success": False, "error_type": "unsupported_scenario"}
        if not isinstance(contract, Mapping):
            return {"success": False, "error_type": "invalid_scenario_contract"}

        try:
            if len(contract) > 32:
                return {"success": False, "error_type": "invalid_scenario_contract"}
            safe_contract: dict[str, Any] = {}
            contract_budget = [0, 0]
            for key, value in contract.items():
                if not isinstance(key, str) or not key or len(key) > 128:
                    return {"success": False, "error_type": "invalid_scenario_contract"}
                if key.casefold() in _T12_FIXTURE_CONTRACT_FIELDS:
                    return {"success": False, "error_type": "invalid_scenario_contract"}
                safe_contract[key] = _bounded_json_copy(value, contract_budget)
        except Exception:
            return {"success": False, "error_type": "invalid_scenario_contract"}

        if safe_contract.get("scenario") != name:
            return {"success": False, "error_type": "invalid_scenario_contract"}
        required_fields = safe_contract.get("required_fields")
        if (
            not isinstance(required_fields, list)
            or not required_fields
            or len(required_fields) > 64
            or any(
                not isinstance(field, str)
                or not field
                or len(field) > 128
                or field in _T12_RESERVED_FIELDS
                for field in required_fields
            )
            or len(set(required_fields)) != len(required_fields)
        ):
            return {"success": False, "error_type": "invalid_scenario_contract"}
        requested_fields = tuple(required_fields)

        execute_scenario = getattr(self.runtime, "run_benchmark_scenario", None)
        if not callable(execute_scenario):
            return {"success": False, "error_type": "scenario_executor_unavailable"}

        try:
            execute_args: dict[str, Any] = {"name": name, "contract": safe_contract, "scheduler": self}
            if callable(getattr(resource_sampler, "sample_vram", None)):
                execute_args["resource_sampler"] = resource_sampler
            result = execute_scenario(**execute_args)
        except Exception as exc:
            return {"success": False, "error_type": type(exc).__name__}
        if not isinstance(result, Mapping):
            return {"success": False, "error_type": "scenario_execution_failed"}
        try:
            if result.get("scenario") == name and result.get("status") == "unmeasured":
                missing_fields = result.get("missing_fields")
                safe_missing = [
                    field for field in missing_fields
                    if isinstance(field, str) and field and len(field) <= 128
                ] if isinstance(missing_fields, list) else []
                return {
                    "success": False,
                    "error_type": "scenario_measurement_missing",
                    "missing_fields": sorted(set(safe_missing)),
                }
            if (
                result.get("success", True) is not True
                or result.get("scenario") != name
                or result.get("status") != "measured"
            ):
                return {"success": False, "error_type": "scenario_result_invalid"}
            metrics = result.get("metrics")
            if not isinstance(metrics, Mapping) or len(metrics) > 256:
                return {"success": False, "error_type": "scenario_result_invalid"}
            if any(not isinstance(field, str) for field in metrics):
                return {"success": False, "error_type": "scenario_result_invalid"}
            receipt_id = result.get("receipt_id")
            if not isinstance(receipt_id, str) or not receipt_id.strip() or len(receipt_id) > 256:
                return {"success": False, "error_type": "scenario_receipt_unavailable"}

            report: dict[str, Any] = {"success": True}
            metric_budget = [0, 0]
            missing_metrics: list[str] = []
            for metric_name in requested_fields:
                if metric_name not in metrics or metrics[metric_name] is None:
                    missing_metrics.append(metric_name)
                    continue
                report[metric_name] = _bounded_json_copy(metrics[metric_name], metric_budget)
            if missing_metrics:
                return {
                    "success": False,
                    "error_type": "scenario_measurement_missing",
                    "missing_fields": missing_metrics,
                }
            report["receipt_id"] = receipt_id.strip()
            return report
        except Exception:
            return {"success": False, "error_type": "scenario_result_invalid"}

    def _resource_status(self) -> dict[str, Any]:
        candidates = [
            getattr(self.runtime, "resource_status", None),
            getattr(self.runtime, "vram_status", None),
            getattr(getattr(self.runtime, "vram_balancer", None), "status", None),
            getattr(getattr(self.runtime, "resource_monitor", None), "status", None),
        ]
        for candidate in candidates:
            if not callable(candidate):
                continue
            try:
                value = candidate()
            except Exception:
                continue
            if isinstance(value, dict):
                return value
        configured = self.config.get("resource_pressure", self.config.get("scheduler", {}).get("resource_pressure", {}))
        return dict(configured) if isinstance(configured, dict) else {}

    def _record_profile_vram(self, rows: list[dict[str, Any]]) -> dict[str, int]:
        """Keep raw totals for receipts, but never extrapolate a smaller KV cache."""
        sizes: dict[str, int] = {}
        unsuitable: set[str] = set()
        short: set[str] = set()
        profile = getattr(getattr(self, "model_policy", None), "profile", None)
        for row in rows:
            if not isinstance(row, dict):
                continue
            name = str(row.get("name", row.get("model", "")) or "").strip()
            key = name.casefold()
            size = row.get("vram_bytes")
            if (not key or isinstance(size, bool) or not isinstance(size, (int, float))
                    or not math.isfinite(size) or size <= 0):
                continue
            sizes[key] = sizes.get(key, 0) + int(round(size))
            if callable(profile):
                context = row.get("context_length")
                if type(context) is not int or context < profile(name).num_ctx:
                    unsuitable.add(key)
                    if type(context) is int and context > 0:
                        short.add(key)
        # A partial sum across multiple runners would underestimate capacity.
        # Missing telemetry cannot undo a proven context mismatch.
        if callable(profile) and sizes:
            with self._cond:
                for key, size in sizes.items():
                    if key in short:
                        self._vram_context_gaps[key] = "short"
                    elif key in unsuitable:
                        self._vram_context_gaps.setdefault(key, "unknown")
                    self._model_vram_bytes[key] = size
                    if key not in unsuitable and size > 0:
                        self._vram_context_gaps.pop(key, None)
        return sizes

    def _observe_model_vram_bytes(
        self,
        model: str,
        *,
        should_stop: Callable[[], bool] | None = None,
        deadline: float | None = None,
    ) -> int | None:
        model_key = str(model or "").strip().casefold()
        provider = getattr(self.runtime, "loaded_model_details", None)
        if not model_key or not callable(provider):
            return None
        try:
            rows = provider(force_refresh=True, should_stop=should_stop, deadline=deadline)
        except TypeError:
            try:
                rows = provider(should_stop=should_stop, deadline=deadline)
            except TypeError:
                try:
                    rows = provider()
                except Exception:
                    return None
            except Exception:
                return None
        except Exception:
            return None
        if not isinstance(rows, list):
            return None
        return self._record_profile_vram(rows).get(model_key) or None

    def _configured_model_vram_estimate(self, model_key: str) -> int | None:
        config = getattr(self, "config", {})
        scheduler_config = config.get("scheduler", {}) if isinstance(config, dict) else {}
        estimates = scheduler_config.get("model_vram_estimates_bytes", {}) if isinstance(scheduler_config, dict) else {}
        if not isinstance(estimates, dict):
            return None
        for model, value in estimates.items():
            if (
                str(model or "").strip().casefold() == model_key
                and isinstance(value, int)
                and not isinstance(value, bool)
                and value > 0
            ):
                return value
        return None

    def _admission_estimates(self, model_key: str) -> tuple[int | None, int | None, bool]:
        """Keep observed bytes for diagnostics even when the profile cannot use them."""
        measured = getattr(self, "_model_vram_bytes", {}).get(model_key)
        gap = getattr(self, "_vram_context_gaps", {}).get(model_key)
        if gap or type(measured) is not int or measured <= 0:
            measured = None
        configured = self._configured_model_vram_estimate(model_key)
        config = getattr(self, "config", {})
        scheduler = config.get("scheduler", {}) if isinstance(config, dict) else {}
        table = scheduler.get("model_vram_estimate_calibrations") if isinstance(scheduler, dict) else None
        entry = next((value for name, value in table.items()
                      if str(name).strip().casefold() == model_key), None) if isinstance(table, dict) else None
        profile = getattr(getattr(self, "model_policy", None), "profile", None)
        if (configured is not None and isinstance(entry, dict)
                and type(entry.get("bytes")) is int and entry["bytes"] == configured
                and type(entry.get("context_tokens")) is int and entry["context_tokens"] > 0
                and callable(profile)):
            required = profile(model_key).num_ctx
            if type(required) is int and required > 0:
                if entry["context_tokens"] < required:
                    return measured, None, measured is None
                return measured, configured, False
        if gap == "short":
            return None, None, True
        return measured, configured, False

    def _supports_post_unload_admission(self, model: str) -> bool:
        runtime = getattr(self, "runtime", None)
        capability = getattr(runtime, "supports_post_unload_admission", None)
        if not callable(capability):
            return False
        live_resource_providers = (
            getattr(runtime, "resource_status", None),
            getattr(runtime, "vram_status", None),
            getattr(getattr(runtime, "vram_balancer", None), "status", None),
            getattr(getattr(runtime, "resource_monitor", None), "status", None),
        )
        if not any(callable(provider) for provider in live_resource_providers):
            return False
        try:
            return bool(capability(model))
        except Exception:
            return False

    def _is_gpu_resident_for_model(self, model: str) -> bool:
        runtime = getattr(self, "runtime", None)
        details = getattr(runtime, "loaded_model_details", None)
        policy = getattr(runtime, "model_policy", None)
        profile = getattr(policy, "profile", None)
        if not callable(details) or not callable(profile):
            return False
        try:
            required_context = profile(model).num_ctx
            try:
                rows = details(force_refresh=True)
            except TypeError:
                rows = details()
        except Exception:
            return False
        if not isinstance(required_context, int) or isinstance(required_context, bool) or required_context <= 0:
            return False
        target = str(model or "").strip().casefold()
        return any(
            isinstance(row, dict)
            and str(row.get("name", row.get("model", ""))).strip().casefold() == target
            and isinstance(row.get("vram_bytes"), int) and not isinstance(row.get("vram_bytes"), bool)
            and row["vram_bytes"] > 0
            and type(row.get("cpu_bytes")) is int and row["cpu_bytes"] == 0
            and isinstance(row.get("context_length"), int) and not isinstance(row.get("context_length"), bool)
            and row["context_length"] >= required_context
            for row in rows
        ) if isinstance(rows, list) and target else False

    def _post_unload_vram_admission(self, model: str) -> dict[str, Any]:
        # Normal status is deliberately nonblocking. Admission after unloading
        # needs a fresh measurement, using the balancer's existing bounded,
        # coalesced wait rather than treating sample_pending as device absence.
        balancer_status = getattr(getattr(self.runtime, "vram_balancer", None), "status", None)
        if callable(balancer_status):
            try:
                resource = balancer_status(force=True)
            except Exception as exc:
                # A telemetry boundary fails closed; never reuse stale capacity.
                logging.getLogger(__name__).warning(
                    "post-unload GPU telemetry failed (%s)", type(exc).__name__,
                )
                resource = {"available": False}
            if not isinstance(resource, dict) or resource.get("available") is not True:
                resource = {"available": False}
        else:
            resource = self._resource_status()
        freshness_reason = _gpu_telemetry_freshness_reason(resource)
        if freshness_reason is not None:
            return {
                "state": "rejected", "reason": freshness_reason,
                "vram_admission": "rejected", "vram_admission_phase": "post_unload",
                "vram_estimate_source": "unknown",
            }
        total_mb = resource.get("vram_total_mb")
        available_mb = resource.get("vram_available_mb")
        valid_total = (
            isinstance(total_mb, (int, float)) and not isinstance(total_mb, bool)
            and math.isfinite(total_mb) and total_mb > 0
        )
        valid_available = (
            isinstance(available_mb, (int, float)) and not isinstance(available_mb, bool)
            and math.isfinite(available_mb) and available_mb >= 0
        )
        model_key = str(model or "").strip().casefold()
        measured, configured, _ = self._admission_estimates(model_key)
        required_values = [value for value in (measured, configured) if value is not None]
        required = max(required_values) if required_values else None
        estimate_source = (
            "measured_and_configured" if measured is not None and configured is not None
            else "configured" if configured is not None
            else "measured" if measured is not None
            else "unknown"
        )
        if resource.get("available") is False or not valid_total or not valid_available:
            return {
                "state": "rejected", "reason": "post_unload_vram_unavailable",
                "vram_admission": "rejected", "vram_admission_phase": "post_unload",
                "vram_estimate_source": estimate_source,
            }
        total_bytes = int(round(float(total_mb) * 1024 * 1024))
        available_bytes = int(round(min(float(total_mb), float(available_mb)) * 1024 * 1024))
        result: dict[str, Any] = {
            "state": "rejected", "reason": "target_vram_estimate_unavailable",
            "vram_admission": "rejected", "vram_admission_phase": "post_unload",
            "vram_budget_bytes": total_bytes, "vram_available_bytes": available_bytes,
            "vram_admission_budget_bytes": available_bytes,
            "vram_estimate_source": estimate_source,
        }
        if required is None:
            return result
        result["vram_required_bytes"] = required
        result["vram_incremental_required_bytes"] = required
        if available_bytes >= required:
            result.update(state="admitted", reason="capacity_available_after_unload", vram_admission="admitted")
        else:
            result["reason"] = "vram_budget_after_unload"
        return result

    def _admission(self, *, background: bool, model: str | None = None) -> dict[str, Any]:
        resource = self._resource_status()
        if not background and resource.get("telemetry_error") == "sample_pending":
            # A foreground request may arrive while the one existing startup
            # probe is still running. Join that probe for a short bounded
            # interval instead of rejecting an otherwise valid GPU route on
            # the transient pending marker. No second probe is started, and a
            # missing/stale result remains unavailable below.
            balancer_status = getattr(
                getattr(self.runtime, "vram_balancer", None), "status", None,
            )
            if callable(balancer_status):
                try:
                    refreshed = balancer_status(
                        force=True,
                        max_wait_seconds=_FOREGROUND_GPU_SAMPLE_WAIT_SECONDS,
                    )
                except Exception:
                    refreshed = None
                if isinstance(refreshed, dict):
                    resource = refreshed
        pressure = str(resource.get("pressure_level", "nominal") or "nominal").lower()
        host_pressure = _host_resource_pressure_level(resource)
        pressure_order = {"unknown": -1, "nominal": 0, "moderate": 1, "high": 2, "critical": 3}
        if host_pressure is not None and pressure_order.get(host_pressure, -1) > pressure_order.get(pressure, -1):
            pressure = host_pressure
        route_for_model = getattr(self.runtime, "cpu_route_device_for_model", None)
        try:
            required_device = route_for_model(model) if callable(route_for_model) else None
        except Exception:
            required_device = None
        cpu_route = required_device == "none"
        if resource.get("available") is not True:
            if not cpu_route:
                return {
                    "state": "rejected",
                    "reason": "vram_telemetry_unavailable",
                    "pressure_level": "unknown",
                    "queue_age_ms": 0,
                    "retryable": True,
                    "vram_admission": "unknown",
                    "vram_estimate_source": "unknown",
                }
        if "throttle_background" in resource and type(resource.get("throttle_background")) is not bool:
            return {
                "state": "rejected",
                "reason": "resource_telemetry_invalid",
                "pressure_level": pressure,
                "queue_age_ms": 0,
                "retryable": True,
                "vram_admission": "unknown",
                "vram_estimate_source": "unknown",
            }
        vram_fields: dict[str, int] = {}
        shared_capacity_enforced = False
        # Skip GPU-specific telemetry only when the runtime's selected managed
        # route guarantees CPU for this model across startup and reconnect.
        freshness_reason = None if cpu_route else _gpu_telemetry_freshness_reason(resource)
        if freshness_reason is not None:
            return {
                "state": "rejected",
                "reason": freshness_reason,
                "pressure_level": pressure,
                "queue_age_ms": 0,
                "retryable": True,
                "vram_admission": "unknown",
                "vram_estimate_source": "unknown",
            }
        total_mb = resource.get("vram_total_mb")
        available_mb = resource.get("vram_available_mb")
        valid_total = (
            isinstance(total_mb, (int, float)) and not isinstance(total_mb, bool)
            and math.isfinite(total_mb) and total_mb > 0
        )
        valid_available = (
            isinstance(available_mb, (int, float)) and not isinstance(available_mb, bool)
            and math.isfinite(available_mb) and available_mb >= 0
        )
        if not cpu_route and resource.get("available") is not True and valid_total and valid_available:
            # A timeout may retain last-known numbers for display. They are not
            # current capacity and must not admit a model.
            return {
                "state": "rejected",
                "reason": "vram_telemetry_unavailable",
                "pressure_level": pressure,
                "queue_age_ms": 0,
                "retryable": True,
                "vram_admission": "unknown",
                "vram_estimate_source": "unknown",
            }
        if not cpu_route and valid_total and valid_available:
            vram_fields = {
                "vram_budget_bytes": int(round(float(total_mb) * 1024 * 1024)),
                "vram_available_bytes": int(round(min(float(total_mb), float(available_mb)) * 1024 * 1024)),
            }
            store = getattr(self, "_external_gpu_store", None)
            if store is not None:
                internal = self._owned_internal_gpu_digest()
                try:
                    snapshot = store.capacity_snapshot(expected_internal_digest=internal) if internal else store.capacity_snapshot()
                except OSError:
                    snapshot = None
                if snapshot is None:
                    return {
                        "state": "rejected", "reason": "gpu_capacity_unknown",
                        "queue_age_ms": 0, "retryable": True,
                        "vram_admission": "unknown", "vram_estimate_source": "unknown",
                    }
                reservation = snapshot["reservation"]
                shared_capacity_enforced = bool(reservation is not None or snapshot["leases"])
                lease_total = sum(item["requested_bytes"] for item in snapshot["leases"])
                shared_capacity = max(0, vram_fields["vram_budget_bytes"] - lease_total)
                vram_fields["vram_admission_budget_bytes"] = min(
                    vram_fields["vram_available_bytes"], shared_capacity,
                )
        model_key = str(model or "").strip().casefold()
        active_key = str(getattr(self, "_active_model", None) or "").strip().casefold()
        can_defer_switch = bool(
            model_key and active_key and active_key != model_key
            and bool(getattr(self, "unload_others", False))
            and self._supports_post_unload_admission(model or "")
        )
        estimates = getattr(self, "_model_vram_bytes", {})
        incremental_required: int | None = None
        admission_budget: int | None = None
        vram_admission_state: str | None = None
        vram_estimate_source = "unknown"
        if vram_fields:
            reclaimable = 0
            if (
                bool(getattr(self, "unload_others", False))
                and active_key
                and active_key != model_key
                and isinstance(estimates, dict)
            ):
                active_size = estimates.get(active_key)
                if isinstance(active_size, int) and not isinstance(active_size, bool) and active_size > 0:
                    # Configured sizes are upper bounds, not observed bytes that
                    # unloading is guaranteed to return to the device.
                    reclaimable = active_size
            admission_budget = min(
                vram_fields.get("vram_admission_budget_bytes", vram_fields["vram_budget_bytes"]),
                vram_fields["vram_available_bytes"] + reclaimable,
            )
            incremental_required, configured_estimate, short_context = self._admission_estimates(model_key)
            if incremental_required is not None:
                vram_estimate_source = "measured"
            if configured_estimate is not None and (
                incremental_required is None or configured_estimate > incremental_required
            ):
                incremental_required = configured_estimate
                vram_estimate_source = "configured"
            if (
                not shared_capacity_enforced
                and (incremental_required is None or incremental_required > admission_budget)
                and self._is_gpu_resident_for_model(model or "")
            ):
                incremental_required = 0
                vram_estimate_source = "resident"
            vram_fields["vram_admission_budget_bytes"] = admission_budget
            if incremental_required is None and short_context:
                return {
                    "state": "rejected", "reason": "target_vram_estimate_unavailable",
                    "queue_age_ms": 0, "retryable": True, **vram_fields,
                    "vram_admission": "rejected", "vram_estimate_source": "unknown",
                }
            if incremental_required is None:
                vram_admission_state = "deferred" if can_defer_switch else "unknown"
            else:
                vram_fields["vram_incremental_required_bytes"] = incremental_required
                if incremental_required <= admission_budget:
                    vram_admission_state = "admitted"
                else:
                    vram_admission_state = "deferred" if (can_defer_switch or shared_capacity_enforced) else "rejected"
        factor = resource.get("context_budget_factor", 1.0)
        try:
            factor = max(0.0, min(1.0, float(factor)))
        except (TypeError, ValueError, OverflowError):
            factor = 1.0
        battery_saver = resource.get("battery_saver") is True or is_battery_saver_active(resource)
        if battery_saver:
            factor = min(factor, 0.5)
        throttled = (
            resource.get("throttle_background", False) is True
            or host_pressure in {"high", "critical"}
            or battery_saver
        )
        battery_rejected = background and battery_saver
        pressure_rejected = background and throttled and pressure in {"high", "critical"}
        budget_rejected = bool(vram_fields) and (
            vram_admission_state == "rejected"
            or (
                vram_fields["vram_available_bytes"] <= 0
                and (incremental_required is None or incremental_required > 0)
                and not can_defer_switch
            )
        )
        if battery_rejected or pressure_rejected or budget_rejected:
            result = {
                "state": "rejected", "reason": "battery_saver" if battery_rejected else "resource_pressure", "pressure_level": pressure,
                "context_budget_factor": factor, "queue_age_ms": 0, "retryable": True,
                **vram_fields,
            }
            if vram_fields and not battery_rejected:
                result["vram_admission"] = "rejected"
            result["vram_estimate_source"] = vram_estimate_source
            if budget_rejected and not battery_rejected:
                result["reason"] = "vram_budget"
            return result
        if vram_admission_state == "deferred":
            result = {
                "state": "degraded", "reason": (
                    "gpu_capacity_deferred" if shared_capacity_enforced
                    else "vram_admission_deferred_until_unload"
                ),
                "pressure_level": pressure, "context_budget_factor": factor,
                "queue_age_ms": 0, "retryable": True, **vram_fields,
            }
            result["vram_admission"] = "deferred"
            result["vram_estimate_source"] = vram_estimate_source
            return result
        degraded = pressure in {"moderate", "high", "critical"} or factor < 1.0
        result = {
            "state": "degraded" if degraded else "accepted",
            "reason": "resource_pressure" if degraded else "capacity_available",
            "pressure_level": pressure, "context_budget_factor": factor,
            "queue_age_ms": 0, "retryable": False,
            **vram_fields,
        }
        result["host_resource_pressure_level"] = host_pressure or "unknown"
        if cpu_route:
            result["inference_device"] = "none"
            result["vram_admission"] = "not_required"
        if vram_fields:
            result["vram_admission"] = vram_admission_state or "unknown"
        result["vram_estimate_source"] = vram_estimate_source
        return result

    @staticmethod
    def _bounded_mapping(value: Any, limit: int) -> dict[str, Any]:
        if not isinstance(value, dict):
            return {"items": {}, "truncated": False, "total": 0, "limit": limit}
        items = dict(sorted(value.items(), key=lambda item: str(item[0]))[:limit])
        return {"items": items, "truncated": len(value) > limit, "total": len(value), "limit": limit}

    def _cache_stats(self) -> dict[str, Any]:
        provider = getattr(self.runtime, "cache_stats", None)
        if not callable(provider):
            return self._bounded_mapping({}, self.cache_stats_max_items)
        try:
            return self._bounded_mapping(provider(), self.cache_stats_max_items)
        except Exception:
            return {"items": {}, "truncated": False, "total": 0, "limit": self.cache_stats_max_items, "degraded": True}

    def _queue_job_locked(
        self,
        model: str,
        *,
        source: str,
        execute: Callable[[], dict[str, Any]],
        priority: int,
        background: bool,
        cancel_event: threading.Event | None = None,
        deadline: float | None = None,
        estimated_service_ms: float | None = None,
        estimated_load_ms: float | None = None,
        execution_scope: str = "",
        execution_resource: dict[str, Any] | None = None,
    ) -> Job:
        if execution_resource is None:
            self._external_gpu_reserved()
        if execution_resource is None and self._internal_gpu_uncertain:
            raise QueueFullError("previous GPU inference outcome is unknown; reservation retained",
                                 reason="gpu_outcome_unknown", admission={"state": "rejected", "retryable": False})
        if execution_resource is None and any(record.get("outcome_unknown")
                                              for record in getattr(self, "_cpu_model_leases", {}).values()):
            raise QueueFullError("CPU backend cleanup is unconfirmed; model switching is blocked",
                                 reason="cpu_outcome_unknown", retryable=False,
                                 admission={"state": "rejected", "reason": "cpu_outcome_unknown", "retryable": False})
        now = time.monotonic()
        blocked_until = self._model_blocked_until.get(model, 0.0)
        if blocked_until > now:
            self._stats["model_fast_rejections"] += 1
            remaining = max(1, int(blocked_until - now + 0.999))
            detail = self._model_last_error.get(model, "model preparation failed")
            raise ModelUnavailableError(f"model {model!r} temporarily unavailable ({detail}); retry after ~{remaining}s")
        if blocked_until:
            self._model_blocked_until.pop(model, None)
            self._model_last_error.pop(model, None)
        admission = (self._cpu_execution_admission(execution_resource)
                     if execution_resource is not None else self._admission(background=background, model=model))
        if admission["state"] == "rejected":
            self._stats["queue_rejections"] += 1
            reason = str(admission.get("reason", "resource_pressure"))
            message = admission_rejection_message(reason, background=background)
            raise QueueFullError(message, reason=reason, admission=admission)
        if len(self._pending) >= self.max_queue:
            background_jobs = sorted(
                (job for job in self._pending if job.background and job.execution_resource is None),
                key=lambda job: (job.priority, -job.created_at, -job.id),
            ) if not background else []
            displaced = None
            for candidate in background_jobs:
                lease = candidate.gpu_capacity_lease
                if lease is not None:
                    if not self.release_gpu_capacity_lease(lease["lease_id"], lease["owner"], lease["generation"]):
                        continue
                    candidate.gpu_capacity_lease = None
                displaced = candidate
                break
            if displaced is not None:
                # Preserve the global queue bound while allowing interactive work to
                # displace work that has not started yet and can still be cancelled.
                self._pending.remove(displaced)
                if displaced.cancel_event is not None:
                    displaced.cancel_event.set()
                displaced.error = "cancelled before dispatch to admit foreground work"
                displaced.finished_at = now
                displaced.done.set()
                self._stats["cancelled_pending"] += 1
            else:
                self._stats["queue_rejections"] += 1
                admission = {"state": "rejected", "reason": "queue_limit", "queue_age_ms": 0, "retryable": True}
                raise QueueFullError("scheduler queue limit reached", admission=admission)
        self._job_id += 1
        trace_observer = observer()
        trace_id = str(getattr(trace_observer, "trace_id", "") or "")
        job = Job(
            id=self._job_id, model=model, source=source, priority=priority, execute=execute,
            background=background, trace_id=trace_id, admission=admission,
            required_inference_device=admission.get("inference_device"),
            cancel_event=cancel_event, deadline=deadline,
            estimated_service_ms=estimated_service_ms, estimated_load_ms=estimated_load_ms,
            execution_scope=execution_scope,
            execution_resource=execution_resource,
        )
        self._pending.append(job)
        if trace_observer is not None and trace_id:
            try:
                trace_observer.store.link(trace_id, scheduler_job_id=str(job.id))
                trace_observer.event("scheduled", {"scheduler_job_id": job.id, "model": model, "background": background})
            except Exception:
                pass
        self._stats["submitted"] += 1
        if background:
            self._stats["background_submitted"] += 1
        return job

    def submit(
        self,
        model: str,
        *,
        source: str,
        execute: Callable[[], dict[str, Any]],
        priority: int = 5,
        wait_timeout: float | None = None,
        background: bool = False,
        cancel_event: threading.Event | None = None,
        estimated_service_ms: float | None = None,
        estimated_load_ms: float | None = None,
        execution_scope: str = "",
        execution_resource: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        if not isinstance(model, str) or not model or "\x00" in model:
            raise ValueError("invalid_model")
        if not isinstance(source, str) or not source.strip() or "\x00" in source:
            raise ValueError("invalid_source")
        if isinstance(priority, bool) or not isinstance(priority, int) or not 0 <= priority <= 9:
            raise ValueError("priority must be an integer between 0 and 9")
        for metric_name, value in (("estimated_service_ms", estimated_service_ms), ("estimated_load_ms", estimated_load_ms)):
            try:
                invalid = value is not None and (
                    isinstance(value, bool) or not isinstance(value, (int, float))
                    or not math.isfinite(float(value)) or value < 0
                    or (metric_name == "estimated_service_ms" and value == 0)
                )
            except OverflowError:
                invalid = True
            if invalid:
                raise ValueError(f"{metric_name} must be a finite nonnegative measurement")
        if (not isinstance(execution_scope, str) or len(execution_scope) > 256 or "\0" in execution_scope
                or ((estimated_service_ms is not None or estimated_load_ms is not None) and not execution_scope.strip())):
            raise ValueError("timing estimates require an exact execution_scope")
        execution_resource = self._validated_execution_resource(model, execution_resource)
        if wait_timeout is not None:
            if isinstance(wait_timeout, bool) or not isinstance(wait_timeout, (int, float)):
                raise ValueError("wait_timeout must be finite and positive")
            try:
                wait_timeout = float(wait_timeout)
            except (ValueError, OverflowError) as exc:
                raise ValueError("wait_timeout must be finite and positive") from exc
            if not math.isfinite(wait_timeout) or wait_timeout <= 0:
                raise ValueError("wait_timeout must be finite and positive")
        # Never let an omitted/accidentally huge caller timeout turn a stuck runtime
        # into a permanently occupied HTTP/MCP handler. Explicit shorter deadlines
        # are preserved; longer ones are capped by one configurable hard ceiling.
        effective_wait_timeout = (
            self.default_caller_wait_timeout
            if wait_timeout is None
            else min(wait_timeout, self.max_caller_wait_timeout)
        )
        from .request_budget import remaining_request_seconds
        request_budget_remaining = remaining_request_seconds()
        if request_budget_remaining is not None:
            if request_budget_remaining <= 0:
                raise TimeoutError("async request completion reserve exhausted before scheduler admission")
            effective_wait_timeout = min(effective_wait_timeout, request_budget_remaining)
        request_deadline = time.monotonic() + effective_wait_timeout
        if background:
            # Background work cannot smuggle itself above foreground work through a
            # caller-supplied priority.
            priority = min(priority, 1)
        preempt_hook: Callable[[], bool | None] | None = None
        with self._cond:
            try:
                job = self._queue_job_locked(
                    model, source=source, execute=execute, priority=priority,
                    background=background, cancel_event=cancel_event, deadline=request_deadline,
                    estimated_service_ms=estimated_service_ms, estimated_load_ms=estimated_load_ms,
                    execution_scope=execution_scope,
                    execution_resource=execution_resource,
                )
            except QueueFullError as exc:
                if exc.reason in {"gpu_outcome_unknown", "cpu_outcome_unknown"}:
                    return {"success": False, "error": str(exc), "error_code": exc.reason,
                            "outcome_unknown": True, "retryable": False}
                raise
            if not background:
                # Mark foreground intent before notifying the dispatcher. This closes
                # the race where an idle GPU worker could acquire the GPU between a
                # user request arriving and the foreground model beginning to load.
                self._last_foreground_activity = time.monotonic()
                self._foreground_generation += 1
                if (execution_resource is None and self._foreground_preempt_hook is not None
                        and not self._foreground_preempting):
                    preempt_hook = self._foreground_preempt_hook
                    self._foreground_preempting = True
                    self._background_gpu_lease = True

        # Gate dispatch while the disposable background runner is being preempted.
        # Run the hook separately so a blocked stop cannot exceed the caller deadline.
        if preempt_hook is not None:
            try:
                threading.Thread(
                    target=self._run_foreground_preempt_hook,
                    args=(preempt_hook,),
                    name="local-ai-preempt",
                    daemon=True,
                ).start()
            except Exception:
                with self._cond:
                    self._foreground_preempting = False
                    self._background_gpu_lease = False
                    self._cond.notify_all()
        else:
            with self._cond:
                if not background and execution_resource is None and not self._foreground_preempting:
                    self._background_gpu_lease = False
                self._cond.notify_all()

        deadline = request_deadline
        while not job.done.is_set():
            remaining = max(0.0, deadline - time.monotonic())
            wait_slice = min(0.05, remaining) if cancel_event is not None else remaining
            if job.done.wait(wait_slice):
                break

            if cancel_event is not None and cancel_event.is_set():
                with self._cond:
                    if job.done.is_set():
                        break
                    state = "running" if job.started_at else "dispatching"
                    if job in self._pending:
                        self._pending.remove(job)
                        self._stats["cancelled_pending"] += 1
                        job.error = "caller cancelled before dispatch"
                        job.finished_at = time.monotonic()
                        job.done.set()
                        state = "pending"
                        self._cond.notify_all()
                raise SchedulerCancelledError(job, state)

            if time.monotonic() >= deadline:
                with self._cond:
                    if job.done.is_set():
                        break
                    job.caller_timed_out = True
                    self._stats["caller_timeouts"] += 1
                    if job.cancel_event is not None:
                        job.cancel_event.set()
                    state = "running" if job.started_at else "dispatching"
                    if job in self._pending:
                        self._pending.remove(job)
                        self._stats["cancelled_pending"] += 1
                        job.error = "caller timed out before dispatch"
                        job.finished_at = time.monotonic()
                        job.done.set()
                        state = "pending"
                        self._cond.notify_all()
                wait_reason = None
                if state == "pending":
                    try:
                        wait_reason = self._job_public(job, time.monotonic(), state="queued").get("wait_reason")
                    except Exception:
                        wait_reason = None
                raise SchedulerTimeoutError(
                    job, state, effective_wait_timeout,
                    wait_reason=wait_reason if isinstance(wait_reason, str) else None,
                )
        queue_wait_ms = max(0.0, ((job.started_at or job.finished_at or time.monotonic()) - job.created_at) * 1000)
        service_ms = max(0.0, (job.finished_at - job.started_at) * 1000) if job.finished_at and job.started_at else 0.0
        if job.error:
            admission = dict(job.admission)
            admission["queue_age_ms"] = round(queue_wait_ms, 1)
            admission["fairness_wait_ms"] = round(job.fairness_wait_ms, 1)
            result = {
                "success": False,
                "error": job.error,
                "job_id": job.id,
                "admission": admission,
                "admission_state": admission["state"],
                "_lah_scheduler_queue_wait_ms": queue_wait_ms,
                "_lah_scheduler_service_ms": service_ms,
                "_lah_scheduler_fairness_wait_ms": round(job.fairness_wait_ms, 1),
                "_lah_scheduler_background": job.background,
            }
            if job.gpu_outcome_unknown or job.cpu_outcome_unknown:
                result.update(outcome_unknown=True, terminal=True, retryable=False)
            if job.model_switch_receipt is not None:
                result["_lah_scheduler_model_switch"] = dict(job.model_switch_receipt)
            return result
        if isinstance(job.result, dict):
            job.result.setdefault("job_id", job.id)
            admission = dict(job.admission)
            admission["queue_age_ms"] = round(queue_wait_ms, 1)
            admission["fairness_wait_ms"] = round(job.fairness_wait_ms, 1)
            job.result.setdefault("admission", admission)
            job.result.setdefault("admission_state", admission["state"])
            job.result.setdefault("_lah_scheduler_queue_wait_ms", queue_wait_ms)
            job.result.setdefault("_lah_scheduler_service_ms", service_ms)
            job.result.setdefault("_lah_scheduler_fairness_wait_ms", round(job.fairness_wait_ms, 1))
            if job.model_switch_receipt is not None:
                job.result.setdefault("_lah_scheduler_model_switch", dict(job.model_switch_receipt))
            job.result.setdefault("_lah_scheduler_background", job.background)
        return job.result

    def _run_foreground_preempt_hook(self, hook: Callable[[], bool | None]) -> None:
        stopped = False
        try:
            stopped = hook() is not False
        except Exception:
            pass
        finally:
            with self._cond:
                self._foreground_preempting = False
                if stopped:
                    self._background_gpu_lease = False
                self._cond.notify_all()

    def enqueue(
        self,
        model: str,
        *,
        source: str,
        execute: Callable[[], dict[str, Any]],
        priority: int = 1,
        background: bool = True,
    ) -> Job:
        """Queue work without binding its lifecycle to a caller timeout."""
        priority = max(0, min(int(priority), 9))
        if background:
            priority = min(priority, 1)
        with self._cond:
            job = self._queue_job_locked(model, source=source, execute=execute, priority=priority, background=background)
            self._cond.notify_all()
            return job

    def set_foreground_preempt_hook(self, hook: Callable[[], bool | None] | None) -> None:
        with self._cond:
            self._foreground_preempt_hook = hook

    def add_idle_maintenance_callback(self, callback: Callable[[], Any]) -> None:
        """Register a short nonblocking idle lifecycle poll on the existing dispatcher."""
        if not callable(callback):
            raise TypeError("idle maintenance callback must be callable")
        with self._cond:
            if callback not in self._idle_maintenance_callbacks:
                self._idle_maintenance_callbacks.append(callback)

    def _run_idle_maintenance_callbacks(self) -> None:
        now = time.monotonic()
        if now - getattr(self, "_last_external_gpu_reconcile", 0.0) >= 1.0:
            self._last_external_gpu_reconcile = now
            # Reap expired fences even when readiness prevents a new job from queueing.
            try:
                with self._cond:
                    self._external_gpu_reserved()
            except Exception:
                logging.getLogger(__name__).exception("external GPU reservation reconciliation failed")
        with self._cond:
            callbacks = tuple(self._idle_maintenance_callbacks)
        for callback in callbacks:
            try:
                callback()
            except Exception:
                logging.getLogger(__name__).exception("idle maintenance callback failed")

    def foreground_idle_seconds(self) -> float:
        with self._cond:
            return max(0.0, time.monotonic() - self._last_foreground_activity)

    def _external_gpu_reserved(self) -> bool:
        """Observe an external reservation created by another scheduler instance."""
        store = getattr(self, "_external_gpu_store", None)
        reaped = False
        record = None
        if store is not None:
            try:
                reaped, record, release_marker = store.scheduler_snapshot()
            except OSError:
                return True
            if (record is not None
                    and record.get("generation") == getattr(self, "_external_gpu_generation", None)):
                self._external_gpu_expiry_monotonic = time.monotonic() + max(
                    0.0, float(record["expires_at"]) - time.time()
                )
        path = getattr(self, "_external_gpu_path", None)
        current = _read_external_reservation(path) if path else None
        previous_release_marker = getattr(self, "_external_gpu_operator_release_marker", None)
        if store is not None and release_marker is not None and release_marker != previous_release_marker:
            no_reservation_file = bool(
                current is None
                and path is not None
                and not path.exists()
                and not path.is_symlink()
                and not store.metadata_path.exists()
                and not store.metadata_path.is_symlink()
            )
            if no_reservation_file:
                with self._cond:
                    scheduler_idle = not (
                        self._inflight
                        or self._switching
                        or self._gpu_prepare_in_progress
                        or self._background_gpu_lease
                    )
                    if scheduler_idle:
                        # Queued waiters are not active GPU work. Explicit operator
                        # consent may clear a stale fence unless execution is active.
                        self._external_gpu_operator_release_marker = release_marker
                        self._external_gpu_token = None
                        self._external_gpu_generation = None
                        self._external_gpu_owned = False
                        self._external_gpu_expiry_monotonic = None
                        self._internal_gpu_digest = None
                        self._internal_gpu_uncertain = False
                        self._cond.notify_all()
                    else:
                        return True
            else:
                # Consume the marker when another or malformed reservation remains;
                # it must not authorize clearing a later, unrelated lease.
                self._external_gpu_operator_release_marker = release_marker
        if getattr(self, "_internal_gpu_uncertain", False):
            with self._cond:
                active = bool(
                    self._inflight or self._switching or self._gpu_prepare_in_progress
                    or self._background_gpu_lease
                )
                since = getattr(self, "_internal_gpu_uncertain_since", None)
                ttl = float(getattr(store, "ttl_seconds", 60.0)) if store is not None else 60.0
                uncertainty_expired = (
                    since is not None and time.monotonic() - since >= max(0.0, ttl)
                )
                reservation_absent = (
                    path is None
                    or (
                        current is None
                        and not path.exists()
                        and not path.is_symlink()
                        and (store is None or (
                            not store.metadata_path.exists()
                            and not store.metadata_path.is_symlink()
                        ))
                    )
                )
                internal_digest = getattr(self, "_internal_gpu_digest", None)
                if (
                    not active
                    and uncertainty_expired
                    and path is not None
                    and store is not None
                    and isinstance(internal_digest, str)
                    and current in {None, internal_digest}
                ):
                    # A digest-only fence is ours only when the store can match
                    # and safely remove that exact digest under its file lock.
                    reservation_absent = store.release_internal(internal_digest)
                    if reservation_absent:
                        current = None
                if not active and uncertainty_expired and reservation_absent:
                    self._internal_gpu_uncertain = False
                    self._internal_gpu_uncertain_since = None
                    self._internal_gpu_digest = None
                    self._cond.notify_all()
                else:
                    return True
        if getattr(self, "_external_gpu_token", None) and getattr(self, "_external_gpu_owned", False):
            if current is not None:
                return True
            expiry = getattr(self, "_external_gpu_expiry_monotonic", None)
            expired_in_memory = expiry is not None and time.monotonic() >= expiry
            if not reaped and not expired_in_memory:
                return True
            self._external_gpu_token = None
            self._external_gpu_generation = None
            self._external_gpu_owned = False
            self._external_gpu_expiry_monotonic = None
        if getattr(self, "_external_gpu_token", None):
            self._external_gpu_token = current
        owned = getattr(self, "_internal_gpu_digest", None)
        if current is None and owned is not None:
            self._internal_gpu_digest = None
            owned = None
        return current != owned if owned else bool(current)

    def _external_gpu_blocks_scheduler(self) -> bool:
        """Legacy or unreadable ownership remains exclusive; budgeted sharing is admitted per job."""
        internal = getattr(self, "_internal_gpu_digest", None)
        path = getattr(self, "_external_gpu_path", None)
        if internal and path is not None and _read_external_reservation(path) == internal:
            return False
        store = getattr(self, "_external_gpu_store", None)
        if store is None:
            return self._external_gpu_reserved()
        try:
            snapshot = store.capacity_snapshot()
        except OSError:
            return True
        if snapshot is None:
            return True
        reservation = snapshot["reservation"]
        if reservation is None:
            return False
        budget = reservation.get("owner_vram_budget_bytes")
        return isinstance(budget, bool) or not isinstance(budget, int) or budget <= 0

    def _owned_internal_gpu_digest(self) -> str | None:
        digest = getattr(self, "_internal_gpu_digest", None)
        path = getattr(self, "_external_gpu_path", None)
        if isinstance(digest, str) and path is not None and _read_external_reservation(path) == digest:
            return digest
        return None

    def _capacity_sharing_active(self) -> bool:
        internal = self._owned_internal_gpu_digest()
        if internal:
            # This internal digest-only fence is owned by this scheduler. The
            # capacity store exposes only explicitly generation-bound leases.
            store = getattr(self, "_external_gpu_store", None)
            if store is None:
                return False
            try:
                snapshot = store.capacity_snapshot(expected_internal_digest=internal)
            except OSError:
                return True
            return snapshot is None or bool(snapshot["leases"])
        store = getattr(self, "_external_gpu_store", None)
        if store is None:
            return False
        try:
            snapshot = store.capacity_snapshot()
        except OSError:
            return True
        if snapshot is None:
            return True
        return bool(snapshot["reservation"] is not None or snapshot["leases"])

    def _claim_job_capacity(self, job: Job) -> bool:
        if job.execution_resource is not None:
            admission = self._claim_cpu_execution(job.execution_resource)
            job.admission = {key: value for key, value in admission.items() if key != "payload"}
            job.capacity_retry_at = 0.0 if admission.get("state") == "accepted" else time.monotonic() + 1.0
            return admission.get("state") == "accepted"
        if any(record.get("outcome_unknown") for record in getattr(self, "_cpu_model_leases", {}).values()):
            job.admission = {"state": "rejected", "reason": "cpu_outcome_unknown", "retryable": False}
            return False
        if job.required_inference_device == "none":
            job.capacity_retry_at = 0.0
            return True
        store = getattr(self, "_external_gpu_store", None)
        if store is None or not self._capacity_sharing_active():
            job.capacity_retry_at = 0.0
            job.capacity_estimate_required = False
            return True
        now = time.monotonic()
        if job.capacity_retry_at > now:
            return False
        if job.gpu_capacity_lease is not None:
            return True
        admission = self._admission(background=job.background, model=job.model)
        job.capacity_estimate_required = (
            admission.get("state") in {"accepted", "degraded"}
            and admission.get("vram_admission") in {"unknown", "deferred"}
            and admission.get("vram_estimate_source") == "unknown"
        )
        if (admission.get("state") not in {"accepted", "degraded"}
                or admission.get("vram_admission") != "admitted"):
            job.admission = admission
            if admission.get("retryable") is True:
                job.capacity_retry_at = now + 1.0
            return False
        required = admission.get("vram_incremental_required_bytes")
        if not isinstance(required, int) or isinstance(required, bool):
            job.capacity_retry_at = now + 1.0
            return False
        job.admission = admission
        if required == 0:
            job.capacity_retry_at = 0.0
            return True
        total = admission.get("vram_budget_bytes")
        available = admission.get("vram_available_bytes")
        if not isinstance(total, int) or not isinstance(available, int):
            job.capacity_retry_at = now + 1.0
            return False
        internal = self._owned_internal_gpu_digest()
        snapshot = store.capacity_snapshot(expected_internal_digest=internal) if internal else store.capacity_snapshot()
        if snapshot is None:
            job.capacity_retry_at = now + 1.0
            return False
        reservation = snapshot["reservation"]
        try:
            lease = store.acquire_capacity_lease(
                owner=f"scheduler-job:{job.id}",
                requested_bytes=required,
                total_bytes=total,
                available_bytes=available,
                expected_reservation_generation=(
                    reservation["generation"] if reservation is not None else None
                ),
                expected_internal_digest=internal,
            )
        except (OSError, ValueError):
            job.capacity_retry_at = now + 1.0
            return False
        if lease is None:
            job.capacity_retry_at = now + 1.0
            return False
        job.gpu_capacity_lease = lease
        job.capacity_retry_at = 0.0
        return True

    def _claim_internal_gpu(self) -> bool:
        """Atomically exclude external sessions while internal GPU work is active."""
        import secrets

        if getattr(self, "_internal_gpu_uncertain", False):
            return False
        if self._capacity_sharing_active():
            return not self._external_gpu_blocks_scheduler()
        path = getattr(self, "_external_gpu_path", None)
        if path is None:
            return True
        if getattr(self, "_internal_gpu_digest", None):
            return _read_external_reservation(path) == self._internal_gpu_digest
        if getattr(self, "_external_gpu_token", None):
            return False
        digest = hashlib.sha256(secrets.token_bytes(32)).hexdigest()
        store = getattr(self, "_external_gpu_store", None)
        if store is not None:
            if not store.claim_internal(digest):
                return False
            self._internal_gpu_digest = digest
            self._start_internal_gpu_heartbeat(digest, store)
            return True
        try:
            with path.open("xb") as stream:
                stream.write(digest.encode("ascii"))
                stream.flush()
                os.fsync(stream.fileno())
        except FileExistsError:
            return False
        except OSError:
            self._external_gpu_token = _read_external_reservation(path) or _INVALID_EXTERNAL_RESERVATION
            self._external_gpu_owned = True
            return False
        self._internal_gpu_digest = digest
        return True

    def _start_internal_gpu_heartbeat(self, digest: str, store: Any) -> None:
        stop = threading.Event()
        self._internal_gpu_heartbeat_stop = stop
        try:
            ttl = float(store.ttl_seconds)
        except (TypeError, ValueError):
            ttl = 60.0
        interval = max(0.1, min(ttl / 3.0, 20.0))

        def keepalive() -> None:
            while not stop.wait(interval):
                with self._cond:
                    # Once execution reports an unknown outcome, stop the lease
                    # heartbeat. The scheduler's idle expiry path keeps admissions
                    # fenced until TTL, then clears stale in-memory state.
                    if (self._internal_gpu_digest != digest or self._internal_gpu_uncertain
                            or not self._running):
                        return
                if store.renew_internal(digest):
                    continue
                with self._cond:
                    if self._internal_gpu_digest == digest and not self._internal_gpu_uncertain:
                        self._mark_internal_gpu_uncertain_locked()
                        self._cond.notify_all()
                return

        worker = threading.Thread(target=keepalive, name="local-ai-gpu-lease", daemon=True)
        worker.start()

    def _mark_internal_gpu_uncertain_locked(self) -> None:
        if not self._internal_gpu_uncertain:
            self._internal_gpu_uncertain_since = time.monotonic()
        self._internal_gpu_uncertain = True

    def _release_internal_gpu(self) -> bool:
        if getattr(self, "_internal_gpu_uncertain", False) or getattr(self, "_gpu_prepare_in_progress", False):
            return False
        digest = getattr(self, "_internal_gpu_digest", None)
        if not digest:
            return True
        path = getattr(self, "_external_gpu_path", None)
        if path is None:
            return True
        store = getattr(self, "_external_gpu_store", None)
        if store is not None:
            heartbeat_stop = getattr(self, "_internal_gpu_heartbeat_stop", None)
            if not store.release_internal(digest):
                if path is not None and not path.exists():
                    if heartbeat_stop is not None:
                        heartbeat_stop.set()
                        self._internal_gpu_heartbeat_stop = None
                    self._internal_gpu_digest = None
                    self._cond.notify_all()
                    return True
                return False
            if heartbeat_stop is not None:
                heartbeat_stop.set()
                self._internal_gpu_heartbeat_stop = None
            self._internal_gpu_digest = None
            self._cond.notify_all()
            return True
        for attempt in range(6):
            if _read_external_reservation(path) != digest:
                return False
            try:
                path.unlink()
                self._internal_gpu_digest = None
                self._cond.notify_all()
                return True
            except OSError as exc:
                if getattr(exc, "winerror", None) != 32 or attempt == 5:
                    return False
                time.sleep(0.01)
        return False

    def acquire_background_gpu(self, min_idle_seconds: float) -> bool:
        """Atomically lend the single GPU to Local AI's disposable background runtime.

        Foreground intent always wins. The active foreground runner is unloaded before
        the lease is granted so the secondary Ollama server never intentionally shares
        constrained accelerator memory with the foreground runner.
        """
        with self._cond:
            now = time.monotonic()
            if self._external_gpu_reserved() or self._capacity_sharing_active():
                return False
            if self._background_gpu_lease:
                return True
            if self._switching or self._inflight or self._pending:
                return False
            if now - self._last_foreground_activity < max(0.0, float(min_idle_seconds)):
                return False
            if not self._claim_internal_gpu():
                return False
            active = self._active_model
            self._switching = True
        inventory_safe = False
        try:
            deadline = time.monotonic() + 3.0
            reader = getattr(self.runtime, "loaded_model_inventory", None)
            if not callable(reader):
                raise RuntimeError("strict model inventory unavailable")
            def read_inventory() -> list[dict[str, Any]]:
                snapshot = reader(deadline=deadline, force_refresh=True)
                if (not isinstance(snapshot, dict) or snapshot.get("complete") is not True
                        or snapshot.get("backend_available") is not True
                        or not isinstance(snapshot.get("errors"), dict) or snapshot["errors"]
                        or not isinstance(snapshot.get("models"), list)):
                    raise RuntimeError("model inventory incomplete")
                rows = snapshot["models"]
                if any(not isinstance(row, dict) or not isinstance(row.get("name"), str)
                       or not row["name"].strip() for row in rows):
                    raise RuntimeError("model inventory malformed")
                return rows

            loaded = read_inventory()
            known_models = set(str(v) for v in self.config.get("models", {}).values() if v)
            if any(row["name"] not in known_models and row["name"] != active for row in loaded):
                raise RuntimeError("foreign model is loaded")
            for row in loaded:
                tier = row.get("tier")
                runtime = getattr(self.runtime, tier, None) if tier in ("fast", "smart") else self.runtime
                unload = getattr(runtime, "unload_inventory_model", None)
                if not callable(unload) or unload(row, deadline=deadline) is not True:
                    raise RuntimeError("model unload unconfirmed")
            inventory_safe = not loaded or not read_inventory()
        except Exception:
            inventory_safe = False
        finally:
            with self._cond:
                # Re-check foreground activity because unloading happens outside the
                # scheduler lock. A request that arrived meanwhile invalidates lease.
                now = time.monotonic()
                clean = (
                    inventory_safe and not self._external_gpu_reserved() and not self._capacity_sharing_active()
                    and not self._pending and self._inflight == 0
                    and now - self._last_foreground_activity >= max(0.0, float(min_idle_seconds))
                )
                if clean:
                    self._active_model = None
                    self._active_since = 0.0
                    self._active_dispatched = 0
                    self._background_gpu_lease = True
                elif not inventory_safe:
                    self._stats["background_gpu_lease_rejections"] += 1
                if not clean:
                    self._release_internal_gpu()
                self._switching = False
                self._cond.notify_all()
        return bool(clean)

    def reserve_external_gpu(self, owner: str, *, owner_vram_budget_bytes: int) -> str | None:
        """Reserve an idle scheduler for a future coordinated external session.

        The caller must hold the returned capability until all external inference
        has stopped. Process restart preserves the fence in the configured state dir.
        """
        import secrets

        if not isinstance(owner, str) or not owner.strip():
            raise ValueError("owner must be a non-empty execution identity")
        if isinstance(owner_vram_budget_bytes, bool) or not isinstance(owner_vram_budget_bytes, int) or owner_vram_budget_bytes <= 0:
            raise ValueError("owner_vram_budget_bytes must be a positive integer")
        store = getattr(self, "_external_gpu_store", None)
        if not self._external_gpu_path or store is None:
            return None

        with self._cond:
            if (not self._running or not self._external_gpu_path or self._external_gpu_reserved() or self._internal_gpu_digest or self._background_gpu_lease
                    or self._switching or self._inflight or self._pending):
                return None
            token = secrets.token_urlsafe(32)
            digest = hashlib.sha256(token.encode("ascii")).hexdigest()
            record = store.reserve(
                digest, owner=owner.strip(), owner_vram_budget_bytes=owner_vram_budget_bytes,
            )
            if record is None:
                return None
            self._external_gpu_token = digest
            self._external_gpu_generation = record["generation"]
            self._external_gpu_owned = True
            self._external_gpu_expiry_monotonic = time.monotonic() + float(store.ttl_seconds)
            self._cond.notify_all()
            return token

    def acquire_gpu_capacity_lease(self, owner: str, requested_bytes: int) -> dict[str, Any]:
        """Reserve measured GPU capacity for a resident model or inference request."""
        store = getattr(self, "_external_gpu_store", None)
        if store is None:
            return {"state": "rejected", "reason": "gpu_capacity_store_unavailable"}
        if not isinstance(owner, str) or not owner.strip():
            raise ValueError("owner must be a non-empty execution identity")
        if isinstance(requested_bytes, bool) or not isinstance(requested_bytes, int) or requested_bytes <= 0:
            raise ValueError("requested_bytes must be a positive integer")
        resource = self._resource_status()
        total_mb = resource.get("vram_total_mb")
        available_mb = resource.get("vram_available_mb")
        freshness_reason = _gpu_telemetry_freshness_reason(resource)
        if freshness_reason is not None:
            return {"state": "rejected", "reason": freshness_reason}
        if (resource.get("available") is not True
                or isinstance(total_mb, bool) or not isinstance(total_mb, (int, float))
                or not math.isfinite(total_mb) or total_mb <= 0
                or isinstance(available_mb, bool) or not isinstance(available_mb, (int, float))
                or not math.isfinite(available_mb) or available_mb < 0):
            return {"state": "rejected", "reason": "vram_telemetry_unavailable"}
        total_bytes = int(round(float(total_mb) * 1024 * 1024))
        available_bytes = int(round(min(float(total_mb), float(available_mb)) * 1024 * 1024))
        try:
            internal = self._owned_internal_gpu_digest()
            snapshot = store.capacity_snapshot(expected_internal_digest=internal) if internal else store.capacity_snapshot()
            if snapshot is None:
                return {"state": "rejected", "reason": "gpu_capacity_unknown"}
            reservation = snapshot["reservation"]
            lease = store.acquire_capacity_lease(
                owner=owner.strip(), requested_bytes=requested_bytes,
                total_bytes=total_bytes, available_bytes=available_bytes,
                expected_reservation_generation=(
                    reservation["generation"] if reservation is not None else None
                ),
                expected_internal_digest=internal,
            )
        except (OSError, ValueError):
            return {"state": "rejected", "reason": "gpu_capacity_unknown"}
        if lease is None:
            return {"state": "rejected", "reason": "insufficient_capacity"}
        return {"state": "admitted", **lease}

    def release_gpu_capacity_lease(self, lease_id: str, owner: str, generation: str) -> bool:
        store = getattr(self, "_external_gpu_store", None)
        if store is None:
            return False
        try:
            return store.release_capacity_lease(lease_id, owner, generation)
        except OSError:
            return False

    def release_external_gpu(self, token: str) -> bool:
        import secrets

        with self._cond:
            current = self._external_gpu_token
            if not isinstance(token, str) or not token.isascii() or current in (None, _INVALID_EXTERNAL_RESERVATION):
                return False
            digest = hashlib.sha256(token.encode("ascii")).hexdigest()
            if not secrets.compare_digest(current, digest) or _read_external_reservation(self._external_gpu_path) != current:
                return False
            store = getattr(self, "_external_gpu_store", None)
            if store is not None:
                generation = getattr(self, "_external_gpu_generation", None)
                if generation is None:
                    reservation = store.read()
                    if reservation is not None and secrets.compare_digest(reservation["token_digest"], current):
                        generation = reservation["generation"]
                if not generation or not store.release(current, generation):
                    return False
                self._external_gpu_token = None
                self._external_gpu_generation = None
                self._external_gpu_owned = False
                self._external_gpu_expiry_monotonic = None
                self._last_foreground_activity = time.monotonic()
                self._cond.notify_all()
                return True
            for attempt in range(6):
                try:
                    self._external_gpu_path.unlink()
                    break
                except OSError as exc:
                    # Another scheduler may briefly have the reservation open for
                    # reading; Windows forbids unlink while that handle is open.
                    if getattr(exc, "winerror", None) != 32 or attempt == 5:
                        return False
                    time.sleep(0.01)
                    if _read_external_reservation(self._external_gpu_path) != current:
                        return False
            self._external_gpu_token = None
            self._external_gpu_owned = False
            self._external_gpu_expiry_monotonic = None
            self._last_foreground_activity = time.monotonic()
            self._cond.notify_all()
            return True

    @property
    def external_gpu_ttl_seconds(self) -> float:
        store = getattr(self, "_external_gpu_store", None)
        if store is not None and hasattr(store, "ttl_seconds"):
            try:
                return float(store.ttl_seconds)
            except (TypeError, ValueError):
                pass
        return 60.0

    def renew_external_gpu(self, token: str, *, state: str = "idle") -> bool:
        if not isinstance(token, str) or not token.isascii():
            return False
        with self._cond:
            store = getattr(self, "_external_gpu_store", None)
            current = getattr(self, "_external_gpu_token", None)
            generation = getattr(self, "_external_gpu_generation", None)
            if store is None or current is None or not generation:
                return False
            digest = hashlib.sha256(token.encode("ascii")).hexdigest()
            if not secrets.compare_digest(current, digest):
                return False
            return store.renew(digest, generation, state=state)

    def release_expired_external_gpu(self, generation: str, *, consent: bool, audit_reason: str) -> bool:
        """Release an expired idle lease after explicit operator consent."""
        store = getattr(self, "_external_gpu_store", None)
        if store is None:
            return False
        released = store.release_with_consent(generation, consent=consent, audit_reason=audit_reason)
        if released:
            with self._cond:
                if getattr(self, "_external_gpu_generation", None) == generation:
                    self._external_gpu_generation = None
                    self._external_gpu_token = None
                    self._external_gpu_owned = False
                self._cond.notify_all()
        return released

    def release_background_gpu(self) -> bool:
        with self._cond:
            self._background_gpu_lease = False
            released = self._release_internal_gpu()
            if not released:
                self._mark_internal_gpu_uncertain_locked()
            self._cond.notify_all()
            return released

    def foreground_pending(self) -> bool:
        with self._cond:
            return any(not j.background for j in self._pending)

    def foreground_busy(self) -> bool:
        """True when background work should yield before starting another micro-step."""
        with self._cond:
            foreground_inflight = self._inflight - self._inflight_background
            foreground_ready = any(
                not j.background and j.capacity_retry_at <= time.monotonic()
                for j in self._pending
            )
            return bool(self._external_gpu_reserved() or self._capacity_sharing_active() or foreground_inflight > 0 or foreground_ready or self._switching)

    def background_allowed(
        self, *, require_switch_idle: bool = False,
        external_gpu_reserved: bool | None = None,
        capacity_sharing_active: bool | None = None,
    ) -> bool:
        if external_gpu_reserved is None:
            external_gpu_reserved = self._external_gpu_reserved()
        if capacity_sharing_active is None:
            capacity_sharing_active = self._capacity_sharing_active()
        with self._cond:
            now = time.monotonic()
            foreground_ready = any(
                not j.background and j.capacity_retry_at <= now
                for j in self._pending
            )
            if external_gpu_reserved or capacity_sharing_active or self._inflight - self._inflight_background > 0 or foreground_ready:
                return False
            grace = self.background_switch_grace if require_switch_idle else self.background_idle_grace
            return now - self._last_foreground_activity >= grace

    def _cpu_resource_status(self) -> dict[str, Any]:
        provider = getattr(self.runtime, "cpu_resource_status", None)
        if callable(provider):
            try:
                result = provider()
                return result if isinstance(result, dict) else {}
            except Exception:
                return {}
        # GPU free-memory readings cannot stand in for system RAM or CPU load.
        # Native counters need two recent samples before they establish capacity.
        from .hardware import _memory_bytes
        now = time.monotonic()
        counters = _cpu_time_counters()
        if counters is None:
            return {}
        with self._cpu_sample_lock:
            previous = self._cpu_sample_previous
            if previous is None or now - previous[0] > 5.0:
                self._cpu_sample_previous = (now, counters[0], counters[1])
                self._cpu_sample_usage = None
                return {}
            if now - previous[0] >= 0.05:
                self._cpu_sample_previous = (now, counters[0], counters[1])
                total_delta, idle_delta = counters[0] - previous[1], counters[1] - previous[2]
                if total_delta <= 0 or idle_delta < 0 or idle_delta > total_delta:
                    self._cpu_sample_usage = None
                    return {}
                self._cpu_sample_usage = (now, 100.0 * (1.0 - idle_delta / total_delta))
            sampled = self._cpu_sample_usage
        if sampled is None:
            return {}
        total_memory, available_memory = _memory_bytes()
        # Container limits are shared system RAM constraints too. Never advertise
        # the physical host's free RAM when a smaller cgroup allowance applies.
        try:
            maximum = Path("/sys/fs/cgroup/memory.max").read_text(encoding="ascii").strip()
            current = Path("/sys/fs/cgroup/memory.current").read_text(encoding="ascii").strip()
            if maximum.isdigit() and current.isdigit():
                total_memory = min(total_memory, int(maximum))
                available_memory = min(available_memory, max(0, int(maximum) - int(current)))
        except OSError:
            pass
        cores = os.cpu_count() or 0
        try:
            cores = min(cores, len(os.sched_getaffinity(0)))
        except (AttributeError, OSError):
            pass
        return {
            "available": True, "sample_age_seconds": max(0.0, time.monotonic() - sampled[0]), "telemetry_stale": False,
            "cpu_usage_percent": sampled[1],
            "logical_cores": cores, "memory_total_bytes": total_memory,
            "memory_available_bytes": available_memory,
        }

    def prime_cpu_resource_status(self) -> dict[str, Any]:
        """Collect a second real CPU sample on cold start before one-shot admission."""
        first = self._cpu_resource_status()
        if first.get("available") is True:
            return first
        # Native CPU utilization is a delta. A brief wait outside scheduler locks
        # lets a fresh process obtain that delta instead of rejecting its first
        # legitimate CPU operation as if telemetry were permanently unavailable.
        time.sleep(0.15)
        return self._cpu_resource_status()

    @staticmethod
    def _cpu_execution_key(resource: Mapping[str, Any] | None) -> str:
        if resource is None:
            return ""
        identity = {key: resource.get(key) for key in (
            "model", "provider", "qualification_id", "model_digest", "device", "runtime_version",
            "route_kind", "execution_settings_hash", "required_memory_bytes", "cpu_threads",
        )}
        identity["context_tokens"] = resource["payload"]["options"]["num_ctx"]
        return hashlib.sha256(json.dumps(identity, sort_keys=True, separators=(",", ":")).encode()).hexdigest()

    def _validated_execution_resource(self, model: str, value: Any) -> dict[str, Any] | None:
        """Accept only an explicit current CPU route, never a model/profile guess."""
        if value is None:
            return None
        from .model_capability_matrix import execution_settings_identity, load_execution_manifest

        if isinstance(value, Mapping) and value.get("route_kind") == "runtime_cpu":
            payload = value.get("payload")
            options = payload.get("options") if isinstance(payload, Mapping) else None
            digest = value.get("model_digest")
            if (value.get("device_kind") != "cpu" or value.get("provider") != "ollama"
                    or value.get("model") != model
                    or not self._cpu_request_valid(value.get("required_memory_bytes"), value.get("cpu_threads"), True)
                    or not isinstance(value.get("model_size_bytes"), int)
                    or isinstance(value.get("model_size_bytes"), bool) or value["model_size_bytes"] <= 0
                    or value["required_memory_bytes"] < value["model_size_bytes"]
                    or (digest is not None and (not isinstance(digest, str)
                        or not re.fullmatch(r"(?:sha256:)?[0-9a-f]{64}", digest, re.IGNORECASE)))
                    or not isinstance(options, Mapping) or type(options.get("num_gpu")) is not int
                    or options["num_gpu"] != 0 or type(options.get("num_thread")) is not int
                    or options["num_thread"] != value["cpu_threads"]
                    or type(options.get("num_ctx")) is not int or options["num_ctx"] <= 0
                    or execution_settings_identity(payload) != value.get("execution_settings_hash")):
                raise ValueError("invalid configured CPU execution resource")
            return {"route_kind": "runtime_cpu", "model": model, "provider": "ollama",
                    "device_kind": "cpu", "model_digest": digest.lower().removeprefix("sha256:") if digest else None,
                    "model_size_bytes": value["model_size_bytes"],
                    "required_memory_bytes": value["required_memory_bytes"], "cpu_threads": value["cpu_threads"],
                    "execution_settings_hash": value["execution_settings_hash"],
                    "payload": copy.deepcopy(dict(payload))}

        required = ("model", "provider", "qualification_id", "model_digest", "device", "runtime_version",
                    "execution_settings_hash")
        if (not isinstance(value, Mapping) or value.get("device_kind") != "cpu"
                or value.get("provider") not in {"ollama", "llama.cpp-cpu"}
                or value.get("model") != model
                or any(not isinstance(value.get(key), str) or not 0 < len(value[key]) <= 256 or "\0" in value[key]
                       for key in required)
                or not self._cpu_request_valid(value.get("required_memory_bytes"), value.get("cpu_threads"), True)):
            raise ValueError("invalid exact CPU execution resource")
        payload = value.get("payload")
        options = payload.get("options") if isinstance(payload, Mapping) else None
        if (not isinstance(options, Mapping) or type(options.get("num_gpu")) is not int or options["num_gpu"] != 0
                or type(options.get("num_thread")) is not int or options["num_thread"] != value["cpu_threads"]
                or execution_settings_identity(payload) != value["execution_settings_hash"]):
            raise ValueError("CPU payload differs from its exact qualified resource")
        manifest = load_execution_manifest(self.config)
        route = next((route for cell in manifest.get("tasks", {}).values() if cell.get("state") == "green"
                      for route in cell.get("routes", ()) if route.get("device_kind") == "cpu"
                      and all(route.get(key) == value[key] for key in required)), None)
        performance = route.get("performance", {}) if route else {}
        if (route is None or type(performance.get("peak_memory_bytes")) is not int
                or value["required_memory_bytes"] < performance["peak_memory_bytes"]
                or value["required_memory_bytes"] > performance.get("memory_budget_bytes", 0)):
            raise QueueFullError("CPU execution has no current measured qualification",
                                 reason="cpu_execution_unqualified", retryable=False,
                                 admission={"state": "rejected", "reason": "cpu_execution_unqualified",
                                            "retryable": False, "operation_not_started": True})
        limits = route.get("limits", {})
        if (type(options.get("num_ctx")) is not int or not 0 < options["num_ctx"] <= limits.get("max_context_tokens", 0)
                or type(options.get("num_predict")) is not int
                or not 0 < options["num_predict"] <= limits.get("max_output_tokens", 0)):
            raise ValueError("CPU payload exceeds its measured context or output envelope")
        return {**{key: value[key] for key in required}, "device_kind": "cpu",
                "required_memory_bytes": value["required_memory_bytes"], "cpu_threads": value["cpu_threads"],
                "payload": copy.deepcopy(dict(payload))}

    def _cpu_execution_admission(self, resource: dict[str, Any]) -> dict[str, Any]:
        from .operational_mode import load_operational_mode, operational_mode_gate_error

        mode = load_operational_mode(configured_state_dir(self.config))
        if operational_mode_gate_error(mode, "model_execution") is not None:
            return {"state": "rejected", "reason": "operational_mode_blocked", "retryable": True, "device": "cpu"}
        key = self._cpu_execution_key(resource)
        records = getattr(self, "_cpu_model_leases", {})
        if any(record.get("outcome_unknown") and record.get("provider") == resource["provider"] for record in records.values()):
            return {"state": "rejected", "reason": "cpu_outcome_unknown", "retryable": False, "device": "cpu"}
        if resource.get("route_kind") == "runtime_cpu":
            existing = records.get(key)
            return self._background_cpu_admission_locked(
                self._cpu_resource_status(),
                required_memory_bytes=0 if existing else resource["required_memory_bytes"],
                cpu_threads=resource["cpu_threads"], allow_during_foreground=True,
                exclude_owner=existing["owner"] if existing else None,
            )
        existing = records.get(key)
        return self._background_cpu_admission_locked(
            self._cpu_resource_status(), required_memory_bytes=0 if existing else resource["required_memory_bytes"],
            cpu_threads=resource["cpu_threads"], allow_during_foreground=True,
            exclude_owner=existing["owner"] if existing else None,
        )

    def _claim_cpu_execution(self, resource: dict[str, Any]) -> dict[str, Any]:
        with self._cond:
            admission = self._cpu_execution_admission(resource)
            if admission["state"] != "accepted":
                return admission
            key = self._cpu_execution_key(resource)
            owner = "scheduler-cpu:" + key
            admitted = self.acquire_background_cpu(owner, resource["required_memory_bytes"], resource["cpu_threads"], True)
            if admitted["state"] != "accepted":
                return admitted
            existing = self._cpu_model_leases.get(key, {})
            self._cpu_model_leases[key] = {
                "model": resource["model"], "lease_id": admitted["lease_id"], "owner": owner,
                "provider": resource["provider"],
                "prepared": existing.get("prepared", False), "outcome_unknown": existing.get("outcome_unknown", False),
            }
            return {**admitted, **resource, "state": "accepted"}

    def _release_cpu_model_leases_locked(self, model: str) -> None:
        """The caller must have confirmed absence through the existing inventory owner."""
        for key, record in list(getattr(self, "_cpu_model_leases", {}).items()):
            if record["model"] == model and self.release_background_cpu(record["lease_id"], record["owner"]):
                self._cpu_model_leases.pop(key)

    @staticmethod
    def _cpu_request_valid(required_memory_bytes: Any, cpu_threads: Any, allow_during_foreground: Any) -> bool:
        return bool(
            type(required_memory_bytes) is int and 0 < required_memory_bytes <= 2**60
            and type(cpu_threads) is int and 1 <= cpu_threads <= 1024
            and type(allow_during_foreground) is bool
        )

    def _background_cpu_admission_locked(
        self, resource: Mapping[str, Any], *, required_memory_bytes: int, cpu_threads: int,
        allow_during_foreground: bool, exclude_owner: str | None = None,
    ) -> dict[str, Any]:
        denied = {"state": "rejected", "retryable": True, "device": "cpu"}
        age, usage = resource.get("sample_age_seconds"), resource.get("cpu_usage_percent")
        total, available = resource.get("memory_total_bytes"), resource.get("memory_available_bytes")
        cores = resource.get("logical_cores")
        if (resource.get("available") is not True or resource.get("telemetry_stale", False) is not False
                or isinstance(age, bool) or not isinstance(age, (int, float)) or not math.isfinite(age) or not 0 <= age <= 5
                or isinstance(usage, bool) or not isinstance(usage, (int, float)) or not math.isfinite(usage) or not 0 <= usage <= 100
                or type(total) is not int or type(available) is not int or not 0 <= available <= total or total <= 0
                or type(cores) is not int or cores < 1):
            return {**denied, "reason": "cpu_memory_telemetry_unavailable"}
        now = time.monotonic()
        foreground_ready = any(not job.background and job.capacity_retry_at <= now for job in self._pending)
        foreground_busy = self._inflight - self._inflight_background > 0 or foreground_ready or self._switching
        if not allow_during_foreground and (
            foreground_busy or now - self._last_foreground_activity < self.background_idle_grace
        ):
            return {**denied, "reason": "foreground_priority"}
        leases = [lease for lease in self._background_cpu_leases.values() if lease["owner"] != exclude_owner]
        reserved_memory = sum(lease["required_memory_bytes"] for lease in leases)
        reserved_threads = sum(lease["cpu_threads"] for lease in leases)
        memory_headroom = max(256 * 1024**2, int(total * 0.1))
        measured = {
            "cpu_usage_percent": float(usage), "memory_total_bytes": total,
            "memory_available_bytes": available, "reserved_memory_bytes": reserved_memory,
            "required_memory_bytes": required_memory_bytes, "memory_headroom_bytes": memory_headroom,
            "logical_cores": cores, "reserved_cpu_threads": reserved_threads, "cpu_threads": cpu_threads,
        }
        if usage >= 80.0 or cpu_threads + reserved_threads > max(1, math.floor(cores * (1.0 - usage / 100.0))):
            return {**denied, **measured, "reason": "cpu_pressure"}
        if required_memory_bytes + reserved_memory + memory_headroom > available:
            return {**denied, **measured, "reason": "system_memory_pressure"}
        return {"state": "accepted", "reason": "cpu_capacity_available", "retryable": False,
                "device": "cpu", **measured}

    def background_cpu_admission(
        self, *, required_memory_bytes: int, cpu_threads: int = 1, allow_during_foreground: bool = False,
    ) -> dict[str, Any]:
        """Admit a bounded CPU phase using fresh shared RAM and CPU measurements.

        Qualification and operating-mode permission belong to the caller. An
        external GPU lease alone does not deny permitted CPU-only work; actual
        shared memory, CPU pressure and local foreground intent still apply.
        """
        if not self._cpu_request_valid(required_memory_bytes, cpu_threads, allow_during_foreground):
            return {"state": "rejected", "reason": "cpu_resource_request_invalid", "retryable": False}
        resource = self._cpu_resource_status()
        with self._cond:
            return self._background_cpu_admission_locked(
                resource, required_memory_bytes=required_memory_bytes, cpu_threads=cpu_threads,
                allow_during_foreground=allow_during_foreground,
            )

    def acquire_background_cpu(
        self, owner: str, required_memory_bytes: int, cpu_threads: int = 1, allow_during_foreground: bool = False,
    ) -> dict[str, Any]:
        """Reserve capacity for one CPU session until its backend confirms stop."""
        if (not isinstance(owner, str) or not 1 <= len(owner) <= 256 or "\0" in owner
                or not self._cpu_request_valid(required_memory_bytes, cpu_threads, allow_during_foreground)):
            return {"state": "rejected", "reason": "cpu_resource_request_invalid", "retryable": False}
        resource = self._cpu_resource_status()
        with self._cond:
            existing = next((lease for lease in self._background_cpu_leases.values() if lease["owner"] == owner), None)
            if existing is not None:
                if existing["required_memory_bytes"] != required_memory_bytes or existing["cpu_threads"] != cpu_threads:
                    return {"state": "rejected", "reason": "cpu_lease_conflict", "retryable": False}
                # The session's peak RAM was already reserved; current telemetry
                # includes its resident memory. Recheck CPU/foreground/headroom,
                # without charging those same weights a second time.
                admitted = self._background_cpu_admission_locked(
                    resource, required_memory_bytes=0, cpu_threads=cpu_threads,
                    allow_during_foreground=allow_during_foreground, exclude_owner=owner,
                )
                if admitted["state"] != "accepted":
                    return {**admitted, "lease_retained": True, "lease_id": existing["lease_id"]}
                return {**admitted, "reason": "existing_cpu_lease", **existing}
            admitted = self._background_cpu_admission_locked(
                resource, required_memory_bytes=required_memory_bytes, cpu_threads=cpu_threads,
                allow_during_foreground=allow_during_foreground,
            )
            if admitted["state"] != "accepted":
                return admitted
            if len(self._background_cpu_leases) >= 32:
                return {"state": "rejected", "reason": "cpu_session_capacity", "retryable": True}
            lease = {"lease_id": secrets.token_hex(16), "owner": owner,
                     "required_memory_bytes": required_memory_bytes, "cpu_threads": cpu_threads}
            self._background_cpu_leases[lease["lease_id"]] = lease
            return {**admitted, **lease}

    def release_background_cpu(self, lease_id: str, owner: str) -> bool:
        """Release only the caller's lease, after its CPU backend stop/drain acknowledgement."""
        if not isinstance(lease_id, str) or not isinstance(owner, str):
            return False
        with self._cond:
            lease = self._background_cpu_leases.get(lease_id)
            if lease is None or lease["owner"] != owner:
                return False
            self._background_cpu_leases.pop(lease_id)
            self._cond.notify_all()
            return True

    def foreground_generation(self) -> int:
        with self._cond:
            return self._foreground_generation

    def note_background_yield(self) -> None:
        with self._cond:
            self._stats["background_yields"] += 1

    def _eligible_jobs(self, now: float) -> list[Job]:
        ready = [job for job in self._pending if job.capacity_retry_at <= now
                 and (job.deadline is None or now < job.deadline)]
        foreground = [job for job in ready if not job.background]
        if foreground:
            return foreground
        if now - self._last_foreground_activity < self.background_idle_grace:
            return []
        return ready

    def _claim_idle_unload(self, now: float) -> str | None:
        """Caller holds _cond; reserve residency before releasing that lock."""
        cpu_only = getattr(self, "_active_execution_resource", None) is not None
        if (not self._running or self.idle_timeout_seconds <= 0 or self._switching
                or self._pending or self._inflight
                or (not cpu_only and (self._background_gpu_lease or self._external_gpu_reserved()
                                     or self._capacity_sharing_active()))
                or not self._active_model or self._idle_owned_model != self._active_model
                or now - self._last_model_activity < self.idle_timeout_seconds):
            return None
        if not cpu_only and not self._claim_internal_gpu():
            return None
        self._switching = True
        self._preparing_execution_resource = self._active_execution_resource if cpu_only else None
        self._idle_unload_state = "releasing"
        return self._active_model

    def _perform_idle_unload(self, model: str) -> None:
        released = False
        inventory_verified = False
        deadline = time.monotonic() + 5.0
        should_stop = lambda: not self._running
        try:
            unload = getattr(self.runtime, "unload_model", None)
            if callable(unload):
                released = bool(unload(model, should_stop=should_stop, deadline=deadline))
                inventory = getattr(self.runtime, "loaded_model_inventory", None)
                if released and callable(inventory):
                    released = False
                    snapshot = inventory(
                        should_stop=should_stop,
                        deadline=deadline,
                        force_refresh=True,
                    )
                    if (
                        isinstance(snapshot, dict)
                        and snapshot.get("complete") is True
                        and snapshot.get("backend_available") is True
                        and snapshot.get("errors") == {}
                        and isinstance(snapshot.get("models"), list)
                    ):
                        model_key = str(model).strip().casefold()
                        still_loaded = any(
                            isinstance(row, dict)
                            and any(
                                isinstance(row.get(field), str)
                                and row[field].strip().casefold() == model_key
                                for field in ("name", "model")
                            )
                            for row in snapshot["models"]
                        )
                        inventory_verified = not still_loaded
                        released = inventory_verified
        except Exception:
            pass
        finally:
            with self._cond:
                # Even an unconfirmed unload may have removed the runner. The next
                # queued request must prepare it afresh, rather than trust affinity.
                if self._active_model == model:
                    self._active_model = None
                    self._active_since = 0.0
                    self._active_dispatched = 0
                self._idle_owned_model = None
                self._idle_unload_state = (
                    "verified_unloaded" if inventory_verified
                    else "request_accepted" if released
                    else "unconfirmed"
                )
                if inventory_verified:
                    self._release_cpu_model_leases_locked(model)
                self._active_execution_resource = None
                counter = "idle_unloads" if released else "idle_unload_failures"
                self._stats[counter] = int(self._stats.get(counter, 0)) + 1
                self._switching = False
                self._preparing_execution_resource = None
                if not self._inflight and not self._background_gpu_lease:
                    self._release_internal_gpu()
                self._cond.notify_all()

    def _activate_job_locked(self, job: Job) -> None:
        self._pending.remove(job)
        job.dispatched_at = time.monotonic()
        self._assign_execution_timing_locked(job)
        self._inflight += 1
        self._inflight_jobs[job.id] = job
        if job.background:
            self._inflight_background += 1
            self._stats["background_dispatched"] += 1
        self._active_dispatched += 1
        self._stats["affinity_dispatches"] += 1

    def _dispatch_loop(self) -> None:
        pending_initial_inventory: set[str] | None = None
        next_idle_maintenance = 0.0
        while self._running:
            if pending_initial_inventory is None and time.monotonic() >= next_idle_maintenance:
                self._run_idle_maintenance_callbacks()
                next_idle_maintenance = time.monotonic() + 1.0
            read_initial_inventory = False
            target_switch: str | None = None
            idle_unload: str | None = None
            selected: Job | None = None
            preparation_job: Job | None = None
            with self._cond:
                while self._running:
                    now = time.monotonic()
                    # Let a fresh inventory receive one dispatch pass before maintenance.
                    if pending_initial_inventory is None and now >= next_idle_maintenance:
                        break
                    initial_inventory, pending_initial_inventory = pending_initial_inventory, None
                    if self._gpu_prepare_in_progress:
                        self._cond.wait(timeout=0.10)
                        continue
                    if (self._internal_gpu_digest and not self._pending and not self._inflight
                            and not self._switching and not self._background_gpu_lease):
                        self._release_internal_gpu()
                    eligible = self._eligible_jobs(now)
                    gpu_blocked = self._external_gpu_blocks_scheduler()
                    cpu_jobs = [job for job in eligible if job.execution_resource is not None]
                    if cpu_jobs and not self._inflight:
                        candidates = cpu_jobs if gpu_blocked or self._background_gpu_lease else eligible
                        candidate_model = self._choose_initial_model(
                            candidates, now, loaded_models={self._active_model} if self._active_model else set(),
                        )
                        ordered = sorted((job for job in candidates if job.model == candidate_model),
                                         key=lambda job: (-min(9, job.priority + int((now - job.created_at) // 30)),
                                                          job.created_at, job.id))
                        candidate = ordered[0] if ordered else None
                        if candidate is not None and candidate.execution_resource is not None:
                            resource_key = self._cpu_execution_key(candidate.execution_resource)
                            active_key = self._cpu_execution_key(self._active_execution_resource)
                            if self._active_model == candidate.model and active_key == resource_key:
                                if self._claim_job_capacity(candidate):
                                    selected = candidate
                                    self._activate_job_locked(selected)
                                    break
                            else:
                                target_switch, preparation_job = candidate.model, candidate
                                self._preparing_execution_resource = candidate.execution_resource
                                self._switching = self._gpu_prepare_in_progress = True
                                self._switch_not_started = False
                                break
                    if gpu_blocked:
                        if self._active_execution_resource is not None:
                            idle_unload = self._claim_idle_unload(now)
                            if idle_unload is not None:
                                break
                        self._cond.wait(timeout=0.10)
                        continue
                    idle_unload = self._claim_idle_unload(now)
                    if idle_unload is not None:
                        break
                    if self._background_gpu_lease:
                        self._cond.wait(timeout=0.10)
                        continue
                    eligible = [job for job in self._eligible_jobs(now) if job.execution_resource is None]
                    if eligible and any(record.get("outcome_unknown") for record in self._cpu_model_leases.values()):
                        # The default GPU switch can unload other runtime models;
                        # it must not erase an uncertain CPU owner to make room.
                        self._cond.wait(timeout=0.10)
                        continue
                    if eligible and self._active_execution_resource is not None:
                        if self._inflight:
                            self._cond.wait(timeout=0.10)
                            continue
                        # CPU placement is never evidence that the GPU profile is ready.
                        self._active_model = self._verified_resident_model = None
                        self._active_execution_resource = None
                    if eligible and not self._claim_internal_gpu():
                        self._cond.wait(timeout=0.10)
                        continue
                    if eligible and self._active_model is None and self._inflight == 0:
                        if initial_inventory is None:
                            read_initial_inventory = True
                            break
                        target_switch = self._choose_initial_model(eligible, now, loaded_models=initial_inventory)
                        if target_switch and self._capacity_sharing_active():
                            target_jobs = [job for job in eligible if job.model == target_switch]
                            if not any(self._claim_job_capacity(job) for job in target_jobs):
                                target_switch = None
                        if target_switch:
                            self._preparing_execution_resource = None
                            self._switching = True
                            self._gpu_prepare_in_progress = True
                            self._switch_not_started = False
                            break

                    if eligible and self._active_model is not None:
                        if self._should_switch(now, eligible) and self._inflight == 0:
                            target_switch = self._choose_next_model(
                                eligible, exclude=self._active_model, now=now,
                            )
                            if target_switch and self._capacity_sharing_active():
                                target_jobs = [job for job in eligible if job.model == target_switch]
                                if not any(self._claim_job_capacity(job) for job in target_jobs):
                                    target_switch = None
                            if target_switch:
                                self._preparing_execution_resource = None
                                self._switching = True
                                self._gpu_prepare_in_progress = True
                                self._switch_not_started = False
                                break
                        if self._inflight < self._active_parallel_limit():
                            selected = None
                            remaining_candidates = list(eligible)
                            while remaining_candidates:
                                candidate = self._choose_job_for_active_model(now, remaining_candidates)
                                if candidate is None:
                                    break
                                if self._claim_job_capacity(candidate):
                                    selected = candidate
                                    break
                                remaining_candidates.remove(candidate)
                            if selected is not None:
                                self._activate_job_locked(selected)
                                break

                    self._cond.wait(timeout=0.15)

            if not self._running:
                if idle_unload is not None:
                    with self._cond:
                        self._switching = False
                break

            if read_initial_inventory:
                # Queue and ownership can change while this backend read is in flight.
                pending_initial_inventory = self._read_initial_model_inventory()
                continue

            if idle_unload is not None:
                self._perform_idle_unload(idle_unload)
                continue

            if target_switch:
                with self._cond:
                    if preparation_job is None:
                        preparation_job = next((job for job in self._pending if job.model == target_switch
                                                and job.execution_resource is None and not job.done.is_set()), None)
                execution_resource = preparation_job.execution_resource if preparation_job is not None else None
                try:
                    with self._cond:
                        required_device = next((
                            job.required_inference_device for job in self._pending
                            if job.model == target_switch and not job.done.is_set()
                            and (job.cancel_event is None or not job.cancel_event.is_set())
                            and (job.deadline is None or time.monotonic() < job.deadline)
                            and job.required_inference_device is not None
                        ), None)
                    self._perform_switch(
                        target_switch,
                        should_stop=lambda target=target_switch, resource=execution_resource: not self._has_active_preparation_waiter(
                            target, resource,
                        ),
                        deadline=preparation_job.deadline if preparation_job is not None else None,
                        execution_resource=execution_resource,
                        preparation_context=preparation_job.context.copy() if preparation_job is not None else None,
                        required_inference_device=required_device,
                    )
                except Exception as exc:
                    with self._cond:
                        if not bool(getattr(exc, "operation_not_started", False)):
                            if execution_resource is None:
                                self._mark_internal_gpu_uncertain_locked()
                            else:
                                record = self._cpu_model_leases.get(self._cpu_execution_key(execution_resource))
                                if record is not None:
                                    record["outcome_unknown"] = True
                        for job in [j for j in self._pending if j.model == target_switch
                                    and self._cpu_execution_key(j.execution_resource) == self._cpu_execution_key(execution_resource)]:
                            self._pending.remove(job)
                            if job.gpu_capacity_lease is not None and bool(getattr(exc, "operation_not_started", False)):
                                lease = job.gpu_capacity_lease
                                if self.release_gpu_capacity_lease(lease["lease_id"], lease["owner"], lease["generation"]):
                                    job.gpu_capacity_lease = None
                            job.error = f"model preparation failed: {type(exc).__name__}"
                            job.finished_at = time.monotonic()
                            job.done.set()
                        self._switching = False
                with self._cond:
                    self._gpu_prepare_in_progress = False
                    self._preparing_execution_resource = None
                    self._cond.notify_all()
                continue

            if selected is not None:
                try:
                    if self._execution_pool is None:
                        self._executor.submit(self._run_job, selected)
                    else:
                        self._execution_pool.submit("inference", self._run_job, selected)
                except Exception as exc:
                    with self._cond:
                        lease = selected.gpu_capacity_lease
                        if lease is not None:
                            if self.release_gpu_capacity_lease(lease["lease_id"], lease["owner"], lease["generation"]):
                                selected.gpu_capacity_lease = None
                        self._inflight = max(0, self._inflight - 1)
                        self._inflight_jobs.pop(selected.id, None)
                        if selected.background:
                            self._inflight_background = max(0, self._inflight_background - 1)
                        self._active_dispatched = max(0, self._active_dispatched - 1)
                        selected.error = f"dispatch failed: {exc}"
                        selected.done.set()
                        self._cond.notify_all()

    def _active_parallel_limit(self) -> int:
        if getattr(self, "_active_execution_resource", None) is not None:
            return 1
        if not self._active_model:
            limit = self.max_parallel
        else:
            limit = max(1, min(self.max_parallel, self.model_policy.parallel_limit(self._active_model)))
        try:
            resource = self._resource_status()
            host_pressure = _host_resource_pressure_level(resource)
        except Exception:
            resource = {}
            host_pressure = None
        if host_pressure in {"high", "critical"} or is_battery_saver_active(resource) or resource.get("battery_saver") is True:
            return min(limit, 1)
        return limit

    def _read_initial_model_inventory(self) -> set[str]:
        try:
            return set(self.runtime.loaded_models())
        except Exception:
            return set()

    @staticmethod
    def _expected_job_ms(job: Job, *, switching: bool) -> float | None:
        if not job.execution_scope or job.estimated_service_ms is None:
            return None
        if switching and job.estimated_load_ms is None:
            return None
        # Service is the measured warm work, so model load is added exactly once.
        load_ms = (job.estimated_load_ms or 0.0) if switching else 0.0
        return job.estimated_service_ms + load_ms

    def _urgent_other_jobs(self, jobs: list[Job], now: float) -> list[tuple[float, Job]]:
        foreground = [job for job in jobs if not job.background]
        active = [job for job in foreground if job.model == self._active_model]
        if self.max_other_wait > 0 and any(now - job.created_at >= self.max_other_wait for job in active):
            return []
        delay = min((value for job in active
                     if (value := self._expected_job_ms(job, switching=False)) is not None), default=0.0)
        urgent = []
        for job in foreground:
            if job.model == self._active_model or job.deadline is None:
                continue
            cost = self._expected_job_ms(job, switching=True)
            if cost is not None:
                slack = (job.deadline - now) * 1000 - cost
                if 0 <= slack < delay:
                    urgent.append((slack, job))
        return urgent

    def _choose_initial_model(
        self, jobs: list[Job], now: float, *, loaded_models: set[str] | None = None,
    ) -> str | None:
        if loaded_models is None:
            loaded_models = self._read_initial_model_inventory()
        switch_count = max(0, int(self._stats.get("model_switches", 0)))
        switch_cost = (
            max(0.0, float(self._stats.get("successful_switch_time_ms", 0.0))) / switch_count / 30_000.0
            if switch_count
            else 0.0
        )

        def score(job: Job) -> tuple[float, int, float]:
            wait_bonus = 0 if job.background else int(max(0.0, now - job.created_at) // 30.0)
            effective_priority = min(9, job.priority + wait_bonus)
            switch_penalty = 0.0 if job.model in loaded_models else switch_cost
            return (effective_priority - switch_penalty, job.priority, -job.created_at)

        candidate = max(jobs, key=score, default=None)
        if candidate and candidate.background and now - self._last_foreground_activity < self.background_switch_grace:
            return None
        return candidate.model if candidate else None

    @staticmethod
    def _models_waiting_from(jobs: list[Job], exclude: str | None = None) -> list[str]:
        seen: set[str] = set()
        models: list[str] = []
        for job in sorted(jobs, key=lambda j: j.created_at):
            if job.model == exclude or job.model in seen:
                continue
            seen.add(job.model)
            models.append(job.model)
        return models

    def _oldest_wait_for_other_model(self, now: float, jobs: list[Job]) -> float:
        waits = [now - j.created_at for j in jobs if j.model != self._active_model]
        return max(waits, default=0.0)

    def _has_active_pending(self, jobs: list[Job]) -> bool:
        return any(j.model == self._active_model for j in jobs)

    def _should_switch(self, now: float, jobs: list[Job]) -> bool:
        if not self._models_waiting_from(jobs, exclude=self._active_model):
            return False
        if self._urgent_other_jobs(jobs, now):
            # The dispatcher still waits for live capacity owners to drain. This
            # only ends an affinity batch when another admitted foreground job
            # would otherwise miss an achievable measured deadline.
            return True
        if now - self._last_switch < self.switch_cooldown:
            return False
        # Background jobs may only cause a model swap after a longer idle window.
        if jobs and all(j.background for j in jobs) and now - self._last_foreground_activity < self.background_switch_grace:
            return False
        if not self._has_active_pending(jobs):
            return True
        if self.batch_jobs > 0 and self._active_dispatched >= self.batch_jobs:
            return True
        if self.batch_seconds > 0 and self._active_since and now - self._active_since >= self.batch_seconds:
            return True
        # Anti-starvation is for real requests; background jobs must never force a
        # switch merely because they have been waiting for a long time.
        foreground_jobs = [j for j in jobs if not j.background]
        if foreground_jobs and self.max_other_wait > 0 and self._oldest_wait_for_other_model(now, foreground_jobs) >= self.max_other_wait:
            return True
        return False

    def _choose_next_model(self, jobs: list[Job], exclude: str | None, now: float) -> str | None:
        candidates = [j for j in jobs if j.model != exclude]
        if not candidates:
            return None
        foreground = [j for j in candidates if not j.background]
        if foreground:
            candidates = foreground
            if self.max_other_wait > 0:
                starving = [j for j in candidates if now - j.created_at >= self.max_other_wait]
                if starving:
                    return min(starving, key=lambda j: j.created_at).model
            urgent = self._urgent_other_jobs(jobs, now)
            if urgent:
                return min(urgent, key=lambda item: (item[0], item[1].created_at))[1].model
        elif now - self._last_foreground_activity < self.background_switch_grace:
            return None

        groups: dict[str, list[Job]] = {}
        for job in candidates:
            groups.setdefault(job.model, []).append(job)

        def score(item: tuple[str, list[Job]]) -> tuple[float, float, float]:
            _model, grouped = item
            count = len(grouped)
            max_priority = max(j.priority for j in grouped)
            oldest = min(j.created_at for j in grouped)
            return (-(count * 2 + max_priority), oldest, -count)

        return min(groups.items(), key=score)[0]

    def _choose_job_for_active_model(self, now: float, jobs: list[Job]) -> Job | None:
        candidates = [
            j for j in jobs
            if j.model == self._active_model
        ]
        if not candidates:
            return None
        foreground = [j for j in candidates if not j.background]
        if foreground:
            candidates = foreground
        elif not self.background_allowed(require_switch_idle=False):
            return None

        def effective_priority(job: Job) -> int:
            wait = now - job.created_at
            # Let an old foreground request catch up with higher-priority arrivals.
            # Equal-priority requests retain oldest-first ordering.
            return min(9, job.priority + int(wait // 30.0)) if not job.background else job.priority

        measured_ordering = any(self._expected_job_ms(job, switching=False) is not None for job in candidates)

        def score(job: Job) -> tuple[int, int, float, float, int]:
            priority = effective_priority(job)
            urgency = 0
            slack = float("inf")
            cost = self._expected_job_ms(job, switching=False)
            if (measured_ordering and not job.background and self.max_other_wait > 0
                    and now - job.created_at >= self.max_other_wait):
                urgency = -2
            elif not job.background and job.deadline is not None and cost is not None:
                remaining = (job.deadline - now) * 1000 - cost
                competing = [value for other in candidates if other is not job
                             and effective_priority(other) == priority
                             and (value := self._expected_job_ms(other, switching=False)) is not None]
                if competing and 0 <= remaining < min(competing):
                    urgency, slack = -1, remaining
            return (-priority, urgency, slack, job.created_at, job.id)

        selected = min(candidates, key=score)
        selected_priority = effective_priority(selected)
        for job in candidates:
            if (
                job is not selected
                and effective_priority(job) == selected_priority
                and job.fairness_checked_at is not None
            ):
                job.fairness_wait_ms += max(0.0, now - job.fairness_checked_at) * 1000
            job.fairness_checked_at = now
        return selected

    def _has_active_preparation_waiter(self, target: str, resource: dict[str, Any] | None = None) -> bool:
        now = time.monotonic()
        with self._cond:
            return any(
                job.model == target
                and self._cpu_execution_key(job.execution_resource) == self._cpu_execution_key(resource)
                and not job.done.is_set()
                and (job.cancel_event is None or not job.cancel_event.is_set())
                and (job.deadline is None or now < job.deadline)
                for job in self._pending
            )

    def _perform_switch(
        self,
        target: str,
        *,
        should_stop: Callable[[], bool] | None = None,
        deadline: float | None = None,
        execution_resource: dict[str, Any] | None = None,
        preparation_context: contextvars.Context | None = None,
        required_inference_device: str | None = None,
    ) -> bool:
        evicted: list[str] = []
        vram_before_bytes: int | None = None
        observed_vram_bytes: int | None = None
        started = time.perf_counter()
        prepare_duration_ms = 0.0
        error = ""
        cancelled = False
        admission_rejected = False
        post_unload_admission: dict[str, Any] | None = None
        resource_key = self._cpu_execution_key(execution_resource)
        new_cpu_lease = False

        def matches(job: Job) -> bool:
            return job.model == target and self._cpu_execution_key(getattr(job, "execution_resource", None)) == resource_key

        def uncertain_preparation() -> None:
            if execution_resource is None:
                self._mark_internal_gpu_uncertain_locked()
            else:
                record = self._cpu_model_leases.get(resource_key)
                if record is not None:
                    record["outcome_unknown"] = True

        with self._cond:
            preparation_for_queued_work = any(
                matches(job) and not job.done.is_set() for job in self._pending
            )
        if should_stop is not None and should_stop():
            cancelled = True
            with self._cond:
                self._switch_not_started = True
        else:
            try:
                if execution_resource is not None:
                    execution_resource = self._validated_execution_resource(target, execution_resource)
                    with self._cond:
                        new_cpu_lease = resource_key not in self._cpu_model_leases
                    cpu_admission = self._claim_cpu_execution(execution_resource)
                    if cpu_admission["state"] != "accepted":
                        raise QueueFullError("CPU resource admission rejected", reason=cpu_admission["reason"],
                                             admission={**cpu_admission, "operation_not_started": True})
                else:
                    vram_before_bytes = self._observe_model_vram_bytes(
                        target, should_stop=should_stop, deadline=deadline,
                    )
                shared_capacity = self._capacity_sharing_active() if execution_resource is None else False
                prepare_kwargs: dict[str, Any] = {
                    "unload_others": execution_resource is None and self.unload_others and not shared_capacity,
                }
                if execution_resource is not None:
                    prepare_kwargs["execution_admission"] = cpu_admission
                active_model = str(getattr(self, "_active_model", None) or "").strip()
                required_check = getattr(self.runtime, "requires_post_unload_admission", None)
                requires_admission = (
                    bool(required_check(target)) if execution_resource is None and callable(required_check) and not shared_capacity else False
                )
                supports_admission = execution_resource is None and self._supports_post_unload_admission(target)
                if requires_admission and not supports_admission:
                    raise RuntimeError("required post-unload VRAM admission is unavailable")
                if (
                    supports_admission and (requires_admission or (
                        bool(prepare_kwargs["unload_others"]) and active_model
                        and active_model.casefold() != target.strip().casefold()
                    ))
                ):
                    def check_post_unload_admission() -> dict[str, Any]:
                        nonlocal post_unload_admission
                        post_unload_admission = self._post_unload_vram_admission(target)
                        return post_unload_admission

                    prepare_kwargs["post_unload_admission"] = check_post_unload_admission
                if should_stop is not None or deadline is not None:
                    prepare_kwargs.update(should_stop=should_stop, deadline=deadline)
                prepare_started = time.perf_counter()
                try:
                    def prepare_model_with_route() -> Any:
                        with scoped_required_inference_device(required_inference_device):
                            return self.runtime.prepare_model(target, **prepare_kwargs)

                    prepared = (
                        preparation_context.run(prepare_model_with_route)
                        if preparation_context is not None else prepare_model_with_route()
                    )
                finally:
                    prepare_duration_ms = (time.perf_counter() - prepare_started) * 1000
                # Runtime adapters historically returned either a list of evicted models
                # or None. Treat a falsey/non-list success value as no evictions instead
                # of letting an adapter quirk kill the dispatcher thread.
                evicted = list(prepared) if isinstance(prepared, (list, tuple, set)) else []
            except Exception as exc:
                admission = getattr(exc, "admission", None)
                if isinstance(admission, dict) and admission.get("state") == "rejected":
                    admission_rejected = True
                    post_unload_admission = dict(admission)
                    with self._cond:
                        if execution_resource is not None and not (
                            getattr(exc, "operation_not_started", False) or admission.get("operation_not_started") is True
                        ):
                            uncertain_preparation()
                        else:
                            self._switch_not_started = True
                    evicted_models = getattr(exc, "evicted_models", None)
                    evicted = list(evicted_models) if isinstance(evicted_models, (list, tuple, set)) else []
                    error = f"{type(exc).__name__}: {admission.get('reason', 'post-unload admission rejected')}"[:300]
                elif bool(getattr(exc, "preparation_cancelled", False)):
                    cancelled = True
                    with self._cond:
                        if bool(getattr(exc, "operation_not_started", False)):
                            self._switch_not_started = True
                        else:
                            uncertain_preparation()
                else:
                    error = f"{type(exc).__name__}: {exc}"[:300]
                    with self._cond:
                        if bool(getattr(exc, "operation_not_started", False)):
                            self._switch_not_started = True
                        else:
                            uncertain_preparation()
                if new_cpu_lease and (getattr(exc, "operation_not_started", False)
                                      or (isinstance(admission, dict) and admission.get("operation_not_started") is True)):
                    with self._cond:
                        record = self._cpu_model_leases.pop(resource_key, None)
                        if record is not None:
                            self.release_background_cpu(record["lease_id"], record["owner"])
        if not cancelled and not error and execution_resource is None:
            observed_vram_bytes = self._observe_model_vram_bytes(
                target,
                should_stop=should_stop,
                deadline=deadline,
            )
        confirmed_cpu_evictions: list[str] = []
        if evicted and getattr(self, "_cpu_model_leases", {}):
            inventory = getattr(self.runtime, "loaded_model_inventory", None)
            try:
                snapshot = inventory(should_stop=should_stop, deadline=deadline, force_refresh=True) if callable(inventory) else None
                if (isinstance(snapshot, dict) and snapshot.get("complete") is True
                        and snapshot.get("backend_available") is True and snapshot.get("errors") == {}
                        and isinstance(snapshot.get("models"), list)):
                    loaded = {str(row.get("name", row.get("model", ""))).strip().casefold()
                              for row in snapshot["models"] if isinstance(row, dict)}
                    confirmed_cpu_evictions = [model for model in evicted if isinstance(model, str)
                                               and model.strip().casefold() not in loaded]
            except (OSError, RuntimeError, TypeError, ValueError):
                pass
        elapsed_ms = (time.perf_counter() - started) * 1000
        with self._cond:
            for model in confirmed_cpu_evictions:
                self._release_cpu_model_leases_locked(model)
            self._stats["switch_time_ms"] = round(float(self._stats.get("switch_time_ms", 0.0)) + elapsed_ms, 1)
            self._stats["evictions"] += len(evicted)
            self._switch_sequence = max(0, int(getattr(self, "_switch_sequence", 0))) + 1
            switch_receipt = {
                "switch_event_id": self._switch_sequence,
                "model": target,
                "model_prepare_ms": round(prepare_duration_ms, 1),
                "model_switch_ms": round(elapsed_ms, 1),
                "evicted_models": list(evicted),
                "eviction_count": len(evicted),
                "vram_before_bytes": vram_before_bytes,
                "vram_after_bytes": observed_vram_bytes,
                "post_unload_admission": dict(post_unload_admission) if post_unload_admission is not None else None,
                "admission_rejected": admission_rejected,
                "success": not cancelled and not error and not admission_rejected,
                "cancelled": cancelled,
                "device_kind": "cpu" if execution_resource is not None else "gpu",
            }
            if error and not admission_rejected:
                switch_receipt["failure"] = True
            for job in self._pending:
                if matches(job) and not job.done.is_set():
                    job.model_switch_receipt = dict(switch_receipt)
                    if post_unload_admission is not None:
                        job.admission.update(post_unload_admission)
                        if post_unload_admission.get("state") == "admitted":
                            job.admission["state"] = "accepted"
            self._active_dispatched = 0
            self._last_switch = time.monotonic()
            if cancelled:
                now = time.monotonic()
                abandoned = [
                    job for job in self._pending
                    if matches(job)
                    and (
                        job.done.is_set()
                        or (job.cancel_event is not None and job.cancel_event.is_set())
                        or (job.deadline is not None and now >= job.deadline)
                    )
                ]
                for job in abandoned:
                    self._pending.remove(job)
                    self._stats["cancelled_pending"] += 1
                self._stats["model_switch_cancellations"] = int(self._stats.get("model_switch_cancellations", 0)) + 1
                # Preparation may already have unloaded the old model. Force the next
                # dispatch to re-check residency instead of trusting a stale affinity.
                self._active_model = None
                self._active_since = 0.0
            elif admission_rejected:
                self._stats["model_switch_admission_rejections"] = int(
                    self._stats.get("model_switch_admission_rejections", 0)
                ) + 1
                failed = [job for job in self._pending if matches(job)]
                for job in failed:
                    self._pending.remove(job)
                    reason = str((post_unload_admission or {}).get("reason", "post-unload admission rejected"))
                    job.error = f"model preparation admission rejected: {reason}"
                    if execution_resource is not None:
                        job.cpu_outcome_unknown = bool(self._cpu_model_leases.get(resource_key, {}).get("outcome_unknown"))
                    job.finished_at = time.monotonic()
                    job.done.set()
                self._active_model = None
                self._active_since = 0.0
            elif error:
                self._stats["model_switch_failures"] += 1
                if execution_resource is None:
                    self._model_blocked_until[target] = time.monotonic() + self.switch_failure_cooldown
                    self._model_last_error[target] = error
                # The switch happened with no in-flight work. Fail the already queued
                # requests for this model now; leaving them parked until a cooldown
                # expires turns a preparation failure into an apparent hub hang.
                failed = [job for job in self._pending if matches(job)]
                for job in failed:
                    self._pending.remove(job)
                    job.error = f"model preparation failed: {error}"
                    if execution_resource is not None:
                        record = self._cpu_model_leases.get(resource_key, {})
                        job.cpu_outcome_unknown = bool(record.get("outcome_unknown"))
                    job.finished_at = time.monotonic()
                    job.done.set()
                self._active_model = None
                self._active_since = 0.0
            else:
                if target != self._active_model:
                    self._stats["model_switches"] += 1
                    self._stats["successful_switch_time_ms"] = round(
                        float(self._stats.get("successful_switch_time_ms", 0.0)) + elapsed_ms, 1
                    )
                self._model_blocked_until.pop(target, None)
                self._model_last_error.pop(target, None)
                self._active_model = target
                self._verified_resident_model = target
                self._active_execution_resource = execution_resource
                if execution_resource is not None:
                    self._cpu_model_leases[resource_key]["prepared"] = True
                self._pending_preparation_timing = (
                    {"model": target, "preparation_ms": prepare_duration_ms,
                     "completed_at": time.monotonic(), "switch_event_id": self._switch_sequence,
                     "execution_key": resource_key}
                    if preparation_for_queued_work else None
                )
                self._active_since = time.monotonic()
                self._idle_owned_model = target
                self._last_model_activity = self._active_since
            self._switching = False
            self._cond.notify_all()
        return not error and not cancelled and not admission_rejected

    def _prewarm_model_available(self, model: str) -> bool:
        """Allow prewarm for an installed model; runtime admission checks capacity."""
        if not isinstance(model, str) or not model.strip():
            return False
        installed = getattr(self.runtime, "installed_models", None)
        if callable(installed):
            try:
                models = installed()
            except Exception:
                return False
            if not isinstance(models, list) or model not in models:
                return False
        from .execution_admission import installed_policy
        if installed_policy(self.config):
            from .operational_mode import load_operational_mode, operational_mode_gate_error
            try:
                return operational_mode_gate_error(
                    load_operational_mode(configured_state_dir(self.config)), "prewarm",
                ) is None
            except (OSError, RuntimeError, TypeError, ValueError):
                return False
        return True

    def prewarm(self, model: str) -> bool:
        """Warm one model only while completely idle; never delays queued user work."""
        if not self._prewarm_model_available(model):
            return False
        with self._cond:
            if (self._pending or self._inflight or self._switching or self._background_gpu_lease
                    or self._external_gpu_reserved() or self._capacity_sharing_active()
                    or any(record.get("outcome_unknown") for record in getattr(self, "_cpu_model_leases", {}).values())):
                return False
            if self._active_model == model:
                return True
            if not self._claim_internal_gpu():
                return False
            self._switching = True
            self._preparing_execution_resource = None
            self._gpu_prepare_in_progress = True
            self._switch_not_started = False
        try:
            is_online = getattr(self.runtime, "is_online", None)
            ensure_running = getattr(self.runtime, "ensure_running", None)
            runtime_online = bool(is_online()) if callable(is_online) else True
            if not runtime_online and not callable(ensure_running):
                with self._cond:
                    self._switch_not_started = True
                success = False
            elif not runtime_online and not ensure_running():
                success = False
            else:
                from .execution_admission import installed_policy
                if installed_policy(self.config):
                    from .operational_mode import load_operational_mode, operational_mode_gate_error

                    def should_stop() -> bool:
                        with self._cond:
                            queued = bool(self._pending or self._inflight or not self._running)
                        return queued or operational_mode_gate_error(
                            load_operational_mode(configured_state_dir(self.config)), "prewarm",
                        ) is not None

                    success = self._perform_switch(model, should_stop=should_stop,
                                                   deadline=time.monotonic() + min(30.0, self.default_caller_wait_timeout))
                else:
                    success = self._perform_switch(model)
        except Exception as exc:
            with self._cond:
                if not bool(getattr(exc, "operation_not_started", False)):
                    self._mark_internal_gpu_uncertain_locked()
                self._gpu_prepare_in_progress = False
                self._cond.notify_all()
            raise
        with self._cond:
            if not success and not self._switch_not_started:
                self._mark_internal_gpu_uncertain_locked()
            self._gpu_prepare_in_progress = False
            if not self._inflight and not self._switching and not self._background_gpu_lease:
                self._release_internal_gpu()
        if success:
            with self._cond:
                self._stats["prewarms"] += 1
        return success

    def _assign_execution_timing_locked(self, job: Job) -> None:
        """Assign one load owner while the dispatcher still owns queue state."""
        prepared = getattr(self, "_pending_preparation_timing", None)
        verified = (getattr(self, "_verified_resident_model", None) == job.model
                    and self._active_model == job.model
                    and self._cpu_execution_key(getattr(self, "_active_execution_resource", None))
                    == self._cpu_execution_key(job.execution_resource))
        job.execution_load_state = "warm" if verified else "unknown"
        if (isinstance(prepared, dict) and prepared.get("model") == job.model
                and prepared.get("execution_key", "") == self._cpu_execution_key(job.execution_resource)):
            if (verified and prepared.get("switch_event_id") == self._switch_sequence
                    and job.created_at <= prepared["completed_at"]):
                job.preparation_ms = prepared["preparation_ms"]
                job.execution_load_state = "cold"
            self._pending_preparation_timing = None

    def _run_job(self, job: Job) -> None:
        job.started_at = time.monotonic()
        execute_started = False
        try:
            cancelled = job.cancel_event is not None and job.cancel_event.is_set()
            expired = job.deadline is not None and time.monotonic() >= job.deadline
            if cancelled or expired:
                outcome = "cancelled" if cancelled else "timed_out"
                job.result = {
                    "success": False, outcome: True, "operation_not_started": True,
                    "request_not_sent": True, "terminal": True, "retryable": not cancelled,
                    "error": "caller cancelled before execution" if cancelled else "caller timed out before execution",
                    "error_code": "scheduler_caller_cancelled" if cancelled else "scheduler_caller_timeout",
                }
            else:
                execute_started = True
                with self._cond:
                    active_timings = [other.execution_timing for other in self._inflight_jobs.values()
                                      if other is not job and other.execution_timing is not None and not other.finished_at]
                    concurrency = len(active_timings) + 1
                    for timing in active_timings:
                        timing.observe_concurrency(concurrency)
                    job.execution_timing = _ExecutionTiming(job, concurrency)

                def execute_with_timing_and_route() -> dict[str, Any]:
                    token = _CURRENT_EXECUTION_TIMING.set(job.execution_timing)
                    try:
                        with scoped_required_inference_device(job.required_inference_device):
                            return job.execute()
                    finally:
                        _CURRENT_EXECUTION_TIMING.reset(token)

                job.result = job.context.run(execute_with_timing_and_route)
                if not isinstance(job.result, dict):
                    job.result = {"success": True, "result": job.result}
                with self._cond:
                    self._stats["completed"] += 1
                    if job.background:
                        self._stats["background_completed"] += 1
                    else:
                        self._last_foreground_activity = time.monotonic()
        except Exception as exc:
            job.error = str(exc)
            with self._cond:
                self._stats["failed"] += 1
                if job.background:
                    self._stats["background_failed"] += 1
                else:
                    self._last_foreground_activity = time.monotonic()
        finally:
            job.finished_at = time.monotonic()
            with self._cond:
                result = job.result if isinstance(job.result, dict) else {}
                uncertainty_flags = ("outcome_unknown", "timed_out", "cleanup_unconfirmed",
                                     "_lah_partial_response", "in_progress")
                # An explicit cancel/preempt result is clean only after the execute
                # callback returns, with no uncertainty flags or worker exception.
                # Ambiguous or incomplete backend cleanup remains fail-closed.
                clean_cancel = (
                    (result.get("preempted") is True or result.get("cancelled") is True)
                    and result.get("output_truncated") is not True
                    and not any(key in result and result[key] is not False for key in uncertainty_flags)
                    and not bool(job.error)
                )
                uncertain = (bool(job.error)
                             or any(key in result and result[key] is not False for key in uncertainty_flags)
                             or result.get("preempted") is True or result.get("cancelled") is True
                             or (result.get("output_truncated") is True and result.get("success") is not False))
                failed = (result.get("success") is False or bool(result.get("error"))) and not clean_cancel
                completed_at_limit = (result.get("_lah_backend_completed") is True
                                      and result.get("output_truncated") is True
                                      and result.get("stop_reason") == "length"
                                      and result.get("error_code") == "model_output_truncated"
                                      and result.get("terminal") is True and result.get("retryable") is False)
                clean_app_error = (
                    result.get("completed_cleanly_with_app_error") is True
                    or result.get("app_error") is True
                    or (
                        result.get("_lah_backend_completed") is True
                        and not result.get("output_truncated")
                        and not uncertain
                    )
                )
                if execute_started and not clean_cancel and (
                    uncertain
                    or (failed and not clean_app_error and result.get("operation_not_started") is not True and not completed_at_limit)
                ):
                    if job.execution_resource is None:
                        self._mark_internal_gpu_uncertain_locked()
                        job.gpu_outcome_unknown = True
                    else:
                        record = self._cpu_model_leases.get(self._cpu_execution_key(job.execution_resource))
                        if record is not None:
                            record["outcome_unknown"] = True
                        job.cpu_outcome_unknown = True
                    if isinstance(job.result, dict) and not job.error:
                        job.result.update(success=False, outcome_unknown=True, terminal=True, retryable=False)
                if job.gpu_capacity_lease is not None and (not execute_started or not uncertain or clean_cancel):
                    lease = job.gpu_capacity_lease
                    released = self.release_gpu_capacity_lease(
                        lease["lease_id"], lease["owner"], lease["generation"],
                    )
                    if released:
                        job.gpu_capacity_lease = None
                    else:
                        result.update(success=False, cleanup_unconfirmed=True, terminal=True, retryable=False)
                reprepare = (not uncertain and result.get("success") is False
                             and result.get("operation_not_started") is True
                             and result.get("error_code") == "model_preparation_required")
                if reprepare and getattr(self, "_active_model", None) == job.model:
                    self._active_model = None
                    self._active_since = 0.0
                    self._active_dispatched = 0
                    self._idle_owned_model = None
                self._inflight -= 1
                self._last_model_activity = job.finished_at
                if getattr(self, "_active_model", None) == job.model:
                    self._idle_owned_model = job.model
                self._inflight_jobs.pop(job.id, None)
                if job.background:
                    self._inflight_background = max(0, self._inflight_background - 1)
                job.done.set()
                self._cond.notify_all()

    def ensure_dispatcher(self) -> bool:
        with self._cond:
            if not self._running:
                return False
            if self._dispatcher.is_alive():
                return True
            self._dispatcher = threading.Thread(target=self._dispatch_loop, name="local-ai-dispatcher", daemon=True)
            self._dispatcher.start()
            self._cond.notify_all()
            return True

    def _job_public(
        self, job: Job, now: float, *, state: str, position: int = 0,
        external_gpu_blocked: bool | None = None,
        capacity_sharing_active: bool | None = None,
    ) -> dict[str, Any]:
        wait_ms = max(0, int(((job.started_at or now) - job.created_at) * 1000))
        service_ms = max(0, int((now - job.started_at) * 1000)) if job.started_at and state == "running" else 0
        admission_reason = job.admission.get("reason")
        capacity_wait_reason = None
        if job.capacity_estimate_required:
            capacity_wait_reason = "gpu-vram-estimate-required"
        elif job.admission.get("state") == "rejected" and isinstance(admission_reason, str):
            capacity_wait_reason = admission_reason.replace("_", "-")
        if state == "queued" and job.execution_resource is None and (
            self._external_gpu_blocks_scheduler()
            if external_gpu_blocked is None else external_gpu_blocked
        ):
            wait_reason = "gpu-reservation"
        elif state == "queued" and capacity_wait_reason and (
            self._capacity_sharing_active()
            if capacity_sharing_active is None else capacity_sharing_active
        ):
            wait_reason = capacity_wait_reason
        elif state == "queued" and admission_reason == "gpu_capacity_deferred":
            wait_reason = "gpu-capacity"
        elif job.background:
            wait_reason = "background-idle"
        elif self._switching and job.model != self._active_model:
            wait_reason = "model-switch"
        elif job.model != self._active_model:
            wait_reason = "model-affinity"
        elif self._inflight >= self._active_parallel_limit():
            wait_reason = "model-capacity"
        else:
            wait_reason = "ready"
        return {
            "job_id": job.id, "trace_id": job.trace_id, "state": state, "position": position,
            "model": job.model, "source": job.source,
            "priority": job.priority, "background": job.background,
            "created_at": job.created_wall, "wait_ms": wait_ms, "service_ms": service_ms,
            "wait_reason": wait_reason, "caller_timed_out": job.caller_timed_out,
            "admission": {**job.admission, "queue_age_ms": wait_ms},
            "admission_state": job.admission.get("state", "accepted"),
            **({"execution_scope": job.execution_scope, "estimated_service_ms": job.estimated_service_ms,
                "estimated_load_ms": job.estimated_load_ms,
                "deadline_remaining_ms": max(0.0, (job.deadline - now) * 1000) if job.deadline is not None else None}
               if job.execution_scope else {}),
        }

    def status(self) -> dict[str, Any]:
        # Status is advisory, never admission. Read external state and runtime stats
        # once before the queue lock; these reads may block scheduler progress.
        external_gpu_reserved = self._external_gpu_reserved()
        external_gpu_blocked = self._external_gpu_blocks_scheduler()
        capacity_sharing_active = self._capacity_sharing_active()
        cache_stats = self._cache_stats()
        with self._cond:
            by_model: dict[str, int] = {}
            background_queued = 0
            now = time.monotonic()
            gpu_inflight = sum(getattr(job, "execution_resource", None) is None for job in self._inflight_jobs.values())
            if self._internal_gpu_uncertain:
                gpu_admission_state = "outcome_unknown"
            elif external_gpu_blocked:
                gpu_admission_state = "external_reservation"
            elif self._background_gpu_lease:
                gpu_admission_state = "background_lease"
            elif ((self._switching or self._gpu_prepare_in_progress)
                  and getattr(self, "_preparing_execution_resource", None) is None):
                gpu_admission_state = "preparing_model"
            elif gpu_inflight:
                gpu_admission_state = "inference_active"
            else:
                gpu_admission_state = "available"
            ordered_pending = sorted(self._pending, key=lambda j: (-j.priority, j.created_at))
            pending_jobs: list[dict[str, Any]] = []
            model_positions: dict[str, int] = {}
            for job in ordered_pending:
                by_model[job.model] = by_model.get(job.model, 0) + 1
                background_queued += int(job.background)
                model_positions[job.model] = model_positions.get(job.model, 0) + 1
                if len(pending_jobs) < self.status_max_items:
                    item = self._job_public(
                        job, now, state="queued", position=model_positions[job.model],
                        external_gpu_blocked=external_gpu_blocked,
                        capacity_sharing_active=capacity_sharing_active,
                    )
                    pending_jobs.append(item)
            inflight_jobs = [self._job_public(job, now, state="running") for job in sorted(self._inflight_jobs.values(), key=lambda j: j.started_at or j.created_at)]
            return {
                "active_model": self._active_model,
                "idle_timeout_seconds": self.idle_timeout_seconds,
                "idle_unload_state": self._idle_unload_state,
                "active_parallel_limit": self._active_parallel_limit(),
                "global_parallel_limit": self.max_parallel,
                "switching": self._switching,
                "gpu_admission_state": gpu_admission_state,
                "capacity_sharing_active": capacity_sharing_active,
                "background_gpu_lease": self._background_gpu_lease,
                "background_cpu": {
                    "active_leases": len(self._background_cpu_leases),
                    "reserved_memory_bytes": sum(lease["required_memory_bytes"] for lease in self._background_cpu_leases.values()),
                    "reserved_cpu_threads": sum(lease["cpu_threads"] for lease in self._background_cpu_leases.values()),
                },
                "cpu_execution": {
                    "resident_leases": len(self._cpu_model_leases),
                    "outcome_unknown": any(record.get("outcome_unknown") for record in self._cpu_model_leases.values()),
                    "inflight": self._inflight - gpu_inflight,
                    "preparing": bool(self._gpu_prepare_in_progress and self._preparing_execution_resource is not None),
                },
                "inflight": self._inflight,
                "inflight_background": self._inflight_background,
                "foreground_inflight": self._inflight - self._inflight_background,
                "queued": len(self._pending),
                "background_queued": background_queued,
                "foreground_queued": len(self._pending) - background_queued,
                "queued_by_model": by_model,
                "pending_jobs": pending_jobs,
                "pending_jobs_total": len(self._pending),
                "pending_jobs_truncated": len(self._pending) > self.status_max_items,
                "inflight_jobs": inflight_jobs,
                "active_batch_dispatched": self._active_dispatched,
                "background_allowed": not (
                    external_gpu_reserved or capacity_sharing_active or self._internal_gpu_uncertain
                    or self._inflight - self._inflight_background > 0
                    or any(not j.background and j.capacity_retry_at <= now for j in self._pending)
                ) and now - self._last_foreground_activity >= self.background_idle_grace,
                "blocked_models": {m: max(0, int((until - now) * 1000)) for m, until in self._model_blocked_until.items() if until > now},
                "last_foreground_activity_ms": max(0, int((now - self._last_foreground_activity) * 1000)),
                "stats": dict(self._stats),
                "cache_stats": cache_stats,
            }

    def gpu_reservation_operation(
        self, *, action: str, generation: str = "", consent: bool | None = None,
        audit_reason: str = "", lease_id: str = "", owner: str = "",
        ollama_runner_probe: Callable[[], bool] | None = None,
    ) -> dict[str, Any]:
        """Read or release the reservation using this scheduler's live state store."""
        store = self._external_gpu_store
        if store is None:
            return {"success": False, "error": "GPU reservation store unavailable"}
        if action == "status":
            with self._cond:
                reaped = store.reap_expired()
                digest = self._internal_gpu_digest
                record, present, reason_code, capacity_leases, internal_digest = store.status_snapshot()
                target_generation = (
                    record["generation"] if record is not None
                    else f"internal:{digest}" if (present and digest and not self._internal_gpu_uncertain
                                                    and internal_digest == digest)
                    else None
                )
                blocking_leases = (
                    None if capacity_leases is None or (present and target_generation is None)
                    else [item for item in capacity_leases
                          if target_generation is not None
                          and item["reservation_generation"] == target_generation]
                )
                ordered_leases = sorted(blocking_leases or (), key=lambda item: (item["created_at"], item["lease_id"]))
                lease_identity_fields = ("lease_id", "owner", "generation", "requested_bytes", "created_at")
                lease_status = {
                    "blocking_capacity_leases": [
                        {key: item[key] for key in lease_identity_fields} for item in ordered_leases[:8]
                    ] if blocking_leases is not None else None,
                    "blocking_capacity_leases_count": len(blocking_leases) if blocking_leases is not None else None,
                    "blocking_capacity_leases_truncated": len(ordered_leases) > 8,
                }
                if (record is None and present and digest and not self._internal_gpu_uncertain
                        and internal_digest == digest):
                    return {"success": True, "reservation_present": True,
                            "state": "internal", "manual_intervention_required": False,
                            "reaped": reaped, **lease_status}
            if record is None:
                result = {
                    "success": True, "reservation_present": present,
                    "state": "unknown" if present else "free",
                    "manual_intervention_required": present,
                    "reaped": reaped,
                    **lease_status,
                }
                if reason_code:
                    result["reason_code"] = reason_code
                return result
            return {
                "success": True, "reservation_present": True,
                "generation": record["generation"], "owner": record["owner"],
                "state": record["state"], "created_at": record["created_at"],
                "expires_at": record["expires_at"],
                "expired": record["expires_at"] <= time.time(),
                "reaped": reaped,
                **lease_status,
            }
        if action == "release_authorized":
            if (type(consent) is not bool or not consent
                    or not isinstance(audit_reason, str) or not audit_reason.strip()):
                return {"success": False, "operation_not_started": True,
                        "error": "unknown reservation release requires consent=true and audit_reason"}
            released = store.release_current_with_consent(
                consent=consent, audit_reason=audit_reason,
            )
            result = {"success": released, "mutation_applied": released}
            if not released:
                result["error"] = "no valid current GPU reservation could be released"
            else:
                self.status()  # observe the operator marker and clear stale in-memory admission
            return result
        if action == "release_laya_capacity_lease":
            if (type(consent) is not bool or not consent
                    or not isinstance(lease_id, str) or not lease_id
                    or not isinstance(owner, str) or not owner
                    or not isinstance(generation, str) or not generation
                    or not isinstance(audit_reason, str) or not audit_reason.strip()):
                return {"success": False, "operation_not_started": True,
                        "error": "orphaned Laya capacity release requires exact lease identity, consent=true, and audit_reason"}
            try:
                released = store.release_orphaned_laya_capacity_lease(
                    lease_id, owner, generation, consent=consent, audit_reason=audit_reason,
                )
            except OSError:
                released = False
            result = {
                "success": released, "mutation_applied": released,
                "lease_id": lease_id, "generation": generation,
            }
            if not released:
                result["error"] = "lease is missing, changed, reservation-bound, or owner process is not confirmed gone"
            return result
        if action == "release_scheduler_capacity_lease":
            parts = owner.split(":") if isinstance(owner, str) else []
            if (type(consent) is not bool or not consent
                    or not isinstance(lease_id, str) or not lease_id
                    or not isinstance(owner, str) or len(owner) > 256
                    or len(parts) != 2 or parts[0] != "scheduler-job"
                    or not parts[1].isdigit() or (len(parts[1]) > 1 and parts[1].startswith("0"))
                    or not isinstance(generation, str) or not generation
                    or not isinstance(audit_reason, str) or not audit_reason.strip()
                    or not callable(ollama_runner_probe)):
                return {"success": False, "operation_not_started": True,
                        "error": "scheduler lease release requires exact identity, consent, audit_reason and an Ollama probe"}
            job_id = int(parts[1])
            with self._cond:
                if (any(getattr(job, "id", None) == job_id for job in self._pending)
                        or job_id in self._inflight_jobs):
                    return {"success": False, "operation_not_started": True,
                            "error": "matching scheduler job is still present"}
                try:
                    runner_present = ollama_runner_probe()
                except Exception:
                    runner_present = None
                if type(runner_present) is not bool or runner_present:
                    return {"success": False, "operation_not_started": True,
                            "error": "Ollama runner state is active or unavailable"}
                try:
                    released = store.release_orphaned_scheduler_capacity_lease(
                        lease_id, owner, generation, created_before=self._started_at,
                        consent=consent, audit_reason=audit_reason,
                    )
                except OSError:
                    released = False
            result = {
                "success": released, "mutation_applied": released,
                "lease_id": lease_id, "generation": generation,
            }
            if not released:
                result.update(
                    error="lease is missing, changed, created during this Hub run, or reservation-bound",
                    error_code="gpu_lease_conflict", status_code=409,
                    terminal=True, retryable=False,
                )
            return result
        if action != "release":
            return {"success": False, "operation_not_started": True,
                    "error": "unsupported GPU reservation operation", "status_code": 400,
                    "terminal": True, "retryable": False}
        if (type(consent) is not bool or not consent
                or not isinstance(generation, str) or not generation.strip()
                or not isinstance(audit_reason, str) or not audit_reason.strip()):
            return {"success": False, "operation_not_started": True,
                    "error": "gpu reservation release requires consent=true, generation, and audit_reason",
                    "status_code": 400, "terminal": True, "retryable": False}
        released = store.release_with_consent(generation, consent=consent, audit_reason=audit_reason)
        result = {"success": released, "mutation_applied": released, "generation": generation}
        if not released:
            result.update(error="lease is missing, active, unexpired, or changed",
                          status_code=409, terminal=True, retryable=False)
        return result

    def gpu_reservation_snapshot(self) -> dict[str, Any]:
        """Return a compact reservation view without reaping or changing lease state."""
        store = self._external_gpu_store
        if store is None:
            return {"success": False, "error": "GPU reservation store unavailable"}
        with self._cond:
            digest = self._internal_gpu_digest
            record, present, reason_code, _capacity_leases, internal_digest = store.status_snapshot()
            if (record is None and present and digest and not self._internal_gpu_uncertain
                    and internal_digest == digest):
                return {
                    "success": True,
                    "reservation_present": True,
                    "state": "internal",
                    "expired": False,
                    "manual_intervention_required": False,
                }
            if record is None:
                result = {
                    "success": True,
                    "reservation_present": present,
                    "state": "unknown" if present else "free",
                    "expired": False,
                    "manual_intervention_required": present,
                }
                if reason_code:
                    result["reason_code"] = reason_code
                return result
            expired = record["expires_at"] <= time.time()
            return {
                "success": True,
                "reservation_present": True,
                "state": record["state"],
                "expired": expired,
                "manual_intervention_required": False,
            }

    def is_running(self) -> bool:
        with self._cond:
            return bool(self._running)

    def active_model(self) -> str | None:
        with self._cond:
            return self._active_model

    def pending_count(self) -> int:
        with self._cond:
            return len(self._pending)

    def inflight_count(self) -> int:
        with self._cond:
            return self._inflight

    def close(self) -> None:
        with self._cond:
            self._running = False
            # Release callers waiting on jobs that will never be dispatched.
            for job in self._pending:
                job.error = "scheduler shutting down"
                job.done.set()
            self._pending.clear()
            # Running work can only stop cooperatively. Signal each caller-owned
            # cancellation event before shutting down the executor.
            for job in self._inflight_jobs.values():
                if job.cancel_event is not None:
                    job.cancel_event.set()
            # A clean shutdown must not leave this process's idle internal GPU
            # fence behind for the lease TTL. Keep it when any GPU operation may
            # still be active or its outcome is uncertain; those cases stay
            # fail-closed and recover through the normal expiry path.
            safe_to_release_internal_gpu = not (
                self._inflight
                or self._inflight_jobs
                or self._switching
                or self._gpu_prepare_in_progress
                or self._background_gpu_lease
                or self._internal_gpu_uncertain
            )
            if safe_to_release_internal_gpu:
                try:
                    self._release_internal_gpu()
                except Exception:
                    # Shutdown continues; an unreleased fence remains fail-closed
                    # and will be reaped only after its lease expires.
                    pass
            self._cond.notify_all()
        if self._owns_executor and self._executor is not None:
            self._executor.shutdown(wait=False, cancel_futures=True)
        if self._dispatcher.is_alive() and threading.current_thread() is not self._dispatcher:
            self._dispatcher.join(timeout=1.0)
