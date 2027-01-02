from __future__ import annotations

import contextvars
from contextlib import contextmanager
import copy
from functools import wraps
import hashlib
import json
import logging
import math
import os
import re
import secrets
import sys
import threading
import time
from collections.abc import Iterator, Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, TYPE_CHECKING

if TYPE_CHECKING:
    from .basalt_provider import BasaltProvider
    from .service_cancellation import _LinkedCancelEvent

from .basalt_capacity import NativeCapacityGrant
from .external_gpu_reservation import ExternalGpuReservationStore, GPU_CAPACITY_SNAPSHOT_REASONS
from .gpu_monitor import is_battery_saver_active
from .inference_route import scoped_required_inference_device
from .model_policy import ModelExecutionPolicy, observe_basalt_context, observed_basalt_context
from .monotonic_deadline import current_resident_relevance_deadline, resident_relevance_stage
from .opencode_priority import is_opencode_proxy, opencode_has_priority, track_opencode_demand
from .state_paths import configured_state_dir
from .trace_context import observer


_INVALID_EXTERNAL_RESERVATION = "invalid"
_MAX_GPU_CAPACITY_SAMPLE_AGE_SECONDS = 5.0
_MAX_HOST_RESOURCE_SAMPLE_AGE_SECONDS = 8.0
_HOST_MEMORY_HEADROOM_BYTES = 256 * 1024**2
_FOREGROUND_GPU_SAMPLE_WAIT_SECONDS = 1.5
# Background admission can wait for the bounded Windows GPU probe outside
# the queue lock without imposing a short foreground response budget.
_SHARED_GPU_SAMPLE_WAIT_SECONDS = 3.0
_EXTERNAL_GPU_RESERVATION_FILENAME = "external-gpu-reservation"
_STARTUP_INVENTORY_TIMEOUT_SECONDS = 1.5
_RESIDENT_VISION_SUBMIT_CLAIM: contextvars.ContextVar[object | None] = contextvars.ContextVar(
    "resident_vision_submit_claim", default=None,
)


def _track_submit_admission(method: Callable[..., dict[str, Any]]) -> Callable[..., dict[str, Any]]:
    """Fence generic submissions while resident vision proves managed residency."""
    @wraps(method)
    def wrapped(self: AffinityScheduler, *args: Any, **kwargs: Any) -> dict[str, Any]:
        claim = _RESIDENT_VISION_SUBMIT_CLAIM.get()
        with self._cond:
            active_claim = getattr(self, "_resident_vision_claim", None)
            if ((active_claim is not None or claim is not None) and active_claim is not claim):
                return self._resident_vision_busy_result()
            self._submit_admissions = getattr(self, "_submit_admissions", 0) + 1
        try:
            return method(self, *args, **kwargs)
        finally:
            with self._cond:
                self._submit_admissions = max(0, getattr(self, "_submit_admissions", 1) - 1)
                self._cond.notify_all()
    return wrapped


def _startup_loaded_model_details(runtime: Any) -> list[dict[str, Any]]:
    """Read resident models under one deadline; unknown/incomplete inventory is not adopted."""
    deadline = time.monotonic() + _STARTUP_INVENTORY_TIMEOUT_SECONDS
    inventory_reader = getattr(runtime, "loaded_model_inventory", None)
    if callable(inventory_reader):
        snapshot = inventory_reader(deadline=deadline, force_refresh=True)
        if not isinstance(snapshot, dict) or snapshot.get("complete") is not True:
            return []
        rows = snapshot.get("models") if isinstance(snapshot, dict) else None
        return [row for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []

    details_reader = getattr(runtime, "loaded_model_details", None)
    if not callable(details_reader):
        return []
    rows = details_reader(deadline=deadline)
    return [row for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []


def _cpu_time_counters() -> tuple[float, float] | None:
    """Read actual cumulative busy/idle counters without loading an accelerator."""
    if sys.platform == "win32":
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


def _gpu_capacity_bytes(resource: Mapping[str, Any]) -> tuple[int, int] | None:
    """Return usable measured total/free capacity, or unknown for invalid samples."""
    if resource.get("available") is not True:
        return None
    total, available = resource.get("vram_total_mb"), resource.get("vram_available_mb")
    shared_pool = resource.get("policy_measurement_basis") == "shared_unified_observed"
    if shared_pool:
        # The balancer preserves raw dedicated VRAM as unknown on UMA. Its
        # measured policy headroom belongs to the single shared host pool.
        available = resource.get("policy_headroom_mb")
    if (isinstance(total, bool) or not isinstance(total, (int, float))
            or isinstance(available, bool) or not isinstance(available, (int, float))):
        return None
    try:
        total, available = float(total), float(available)
        if (not math.isfinite(total) or not math.isfinite(available) or total <= 0 or available < 0
                or (not shared_pool and available > total)):
            return None
        if resource.get("policy_measurement_basis") == "dedicated_observed":
            headroom = resource.get("policy_headroom_mb")
            if not _finite_resource_number(headroom) or not 0 <= headroom <= total:
                return None
            available = min(available, float(headroom))
        total_bytes = round(total * 1024 * 1024)
        free_bytes = round(min(total, available) * 1024 * 1024)
    except (OverflowError, ValueError):
        return None
    shared = shared_pool or resource.get("integrated") is True or resource.get("shared_memory") is True
    if shared:
        # iGPU allocations consume the same host pool. Never add DXGI/adapter
        # budget to host RAM; cap the single free pool by fresh host evidence.
        now = time.time()
        host_samples = [("host_ram_available_bytes", "host_ram_sample_timestamp")]
        if os.name == "nt":
            host_samples.append(("host_commit_available_bytes", "host_commit_sample_timestamp"))
        for value_key, timestamp_key in host_samples:
            if value_key not in resource or resource[value_key] is None:
                return None
            value = resource[value_key]
            timestamp = resource.get(timestamp_key)
            if (
                type(value) is not int or value < 0
                or not _finite_resource_number(timestamp)
                or not 0 <= now - float(timestamp) <= _MAX_HOST_RESOURCE_SAMPLE_AGE_SECONDS
            ):
                return None
            free_bytes = min(free_bytes, value)
        if os.name == "nt":
            if (
                resource.get("host_commit_sample_state") != "available"
                or type(resource.get("host_commit_available_bytes")) is not int
            ):
                return None
    return (total_bytes, free_bytes) if total_bytes > 0 else None


def _finite_resource_number(value: Any) -> bool:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    try:
        return math.isfinite(value)
    except (OverflowError, ValueError):
        return False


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
        or not _finite_resource_number(sample_age_seconds)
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
            and _finite_resource_number(value) and 0 <= now - float(value) <= _MAX_HOST_RESOURCE_SAMPLE_AGE_SECONDS
        )

    total = resource.get("host_ram_total_bytes")
    available = resource.get("host_ram_available_bytes")
    if (fresh_timestamp(resource.get("host_ram_sample_timestamp"))
            and isinstance(total, int) and not isinstance(total, bool) and total > 0
            and isinstance(available, int) and not isinstance(available, bool)
            and 0 <= available <= total):
        pressures.append((total - available) / total * 100.0)

    # Windows commit can be exhausted even with ample physical RAM. Use the
    # same minimum reserve as cold CPU admission when limiting background work.
    commit = resource.get("host_commit_available_bytes")
    if (resource.get("host_commit_sample_state") == "available"
            and fresh_timestamp(resource.get("host_commit_sample_timestamp"))
            and type(commit) is int and 0 <= commit < _HOST_MEMORY_HEADROOM_BYTES):
        pressures.append(100.0)

    cpu = resource.get("host_cpu_utilization_pct")
    if (resource.get("host_cpu_sample_state") == "available"
            and fresh_timestamp(resource.get("host_cpu_sample_timestamp"))
            and _finite_resource_number(cpu) and 0 <= cpu <= 100):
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


def _fresh_host_memory_headroom(resource: Mapping[str, Any], *, allow_zero: bool = False) -> bool:
    """Require current host RAM, plus Windows commit, before runner-owned MoE fit."""
    now = time.time()
    total = resource.get("host_ram_total_bytes")
    available = resource.get("host_ram_available_bytes")
    sampled_at = resource.get("host_ram_sample_timestamp")
    if (
        type(total) is not int or total <= 0
        or type(available) is not int or not (0 if allow_zero else 1) <= available <= total
        or isinstance(sampled_at, bool) or not isinstance(sampled_at, (int, float))
        or not _finite_resource_number(sampled_at)
        or not 0 <= now - float(sampled_at) <= _MAX_HOST_RESOURCE_SAMPLE_AGE_SECONDS
    ):
        return False
    if os.name == "nt":
        commit = resource.get("host_commit_available_bytes")
        commit_sampled_at = resource.get("host_commit_sample_timestamp")
        if (
            resource.get("host_commit_sample_state") != "available"
            or type(commit) is not int or commit < (0 if allow_zero else 1)
            or isinstance(commit_sampled_at, bool)
            or not isinstance(commit_sampled_at, (int, float))
            or not _finite_resource_number(commit_sampled_at)
            or not 0 <= now - float(commit_sampled_at) <= _MAX_HOST_RESOURCE_SAMPLE_AGE_SECONDS
        ):
            return False
    return True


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
    task_strategy: str | None = None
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
    cancel_event: threading.Event | _LinkedCancelEvent | None = None
    deadline: float | None = None
    queue_deadline: float | None = None
    execution_resource: dict[str, Any] | None = None
    cpu_memory_estimate: dict[str, Any] | None = None
    cpu_outcome_unknown: bool = False
    fairness_wait_ms: float = 0.0
    fairness_checked_at: float | None = None
    capacity_retry_at: float = 0.0
    capacity_estimate_required: bool = False
    model_switch_receipt: dict[str, Any] | None = None
    preparation_failure: dict[str, Any] | None = None
    preparation_cancelled_before_dispatch: bool = False
    gpu_capacity_lease: dict[str, Any] | None = None
    basalt_preparation_cleanup: tuple[NativeCapacityGrant, tuple[str, str, str]] | None = field(default=None, repr=False, compare=False)
    magnitude_job_binding: tuple[Any, Any, tuple[str, str, str]] | None = field(default=None, repr=False, compare=False)
    magnitude_binding_unknown: bool = False
    magnitude_cleanup_pending: bool = False
    resident_basalt_context: int | None = None
    resident_vision_context: int | None = None
    request_dependent_resident_relevance: bool = False
    request_dependent_resident_general: bool = False
    owned_preprocessing_drain_sample: tuple[float, str, int | None] | None = None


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


def shared_admission_rejection(result: Any) -> bool:
    """Whether changing the model cannot resolve this admission rejection."""
    return (isinstance(result, dict) and result.get("operation_not_started") is True
            and result.get("error_code") in {"queue_limit", "scheduler_caller_timeout", "gpu_outcome_unknown", "cpu_outcome_unknown"})


def admission_rejection_message(reason: str, *, background: bool, detail: str | None = None) -> str:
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
    if reason == "gpu_capacity_unknown" and isinstance(detail, str) and detail in GPU_CAPACITY_SNAPSHOT_REASONS:
        if detail == "expired_internal_reservation":
            return (f"model admission rejected: {reason} ({detail}). "
                    "Check gpu_reservation_status and confirm the owner has stopped before requesting release.")
        return f"model admission rejected: {reason} ({detail})"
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


class SchedulerAdmissionTimeoutError(TimeoutError):
    """The request deadline expired before a job was enqueued."""

    def result(self, model: str) -> dict[str, Any]:
        return {"success": False, "model": model, "operation_not_started": True,
                "request_not_sent": True, "timed_out": True, "terminal": True,
                "retryable": False, "error_code": "scheduler_admission_timeout",
                "error": str(self)}


class SchedulerTimeoutError(TimeoutError):
    """Caller deadline expired while a scheduler job was still pending/running.

    The job is intentionally not force-cancelled once dispatched: the runtime
    request may own a socket or a model runner that cannot be safely interrupted
    from this thread. Only work removed before dispatch is safe to retry.
    """

    def __init__(self, job: Job, state: str, wait_timeout: float, *, wait_reason: str | None = None):
        self.job = job
        self.job_id = job.id
        self.state = state
        self.wait_timeout = max(0.0, float(wait_timeout))
        self.wait_reason = wait_reason
        self.retryable = state == "pending"
        self.terminal = state == "pending"
        self.outcome_unknown = state != "pending"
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
        self._active_task_strategy: str | None = None
        self._verified_resident_model: str | None = None
        self._active_since = 0.0
        self._active_dispatched = 0
        self._submit_admissions = 0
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
        self._preparing_gpu_job: Job | None = None
        self._magnitude_native_owner: Job | None = None
        self._moe_replan_latch: str | None = None
        self._moe_host_replan_latch: str | None = None
        self._moe_host_growth_sample: tuple[str, float] | None = None
        self._moe_host_refit_at = 0.0
        self._cpu_sample_lock = threading.Lock()
        self._cpu_sample_previous: tuple[float, float, float] | None = None
        self._cpu_sample_usage: tuple[float, float] | None = None
        self._running = True
        self._last_foreground_activity = time.monotonic()
        self._foreground_generation = 0
        self._foreground_preempt_hook: Callable[[], bool | None] | None = None
        self._foreground_preempting = False
        self._background_gpu_lease = False
        self._shared_preprocessing_gpu_lease: dict[str, Any] | None = None
        self._shared_preprocessing_yield_requested = False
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
            details = _startup_loaded_model_details(runtime)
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
                    self._active_task_strategy = None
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
        config = getattr(self, "config", {})
        configured = config.get("resource_pressure", config.get("scheduler", {}).get("resource_pressure", {}))
        return dict(configured) if isinstance(configured, dict) else {}

    def _record_profile_vram(self, rows: list[dict[str, Any]]) -> dict[str, int]:
        """Keep raw totals for receipts, but never extrapolate a smaller KV cache."""
        sizes: dict[str, int] = {}
        unknown: set[str] = set()
        unsuitable: set[str] = set()
        short: set[str] = set()
        profile = getattr(getattr(self, "model_policy", None), "profile", None)
        for row in rows:
            if not isinstance(row, dict):
                continue
            name = str(row.get("name", row.get("model", "")) or "").strip()
            key = name
            size = row.get("vram_bytes")
            if not key:
                continue
            if (row.get("placement_observed") is not True or isinstance(size, bool)
                    or not isinstance(size, (int, float)) or not math.isfinite(size) or size < 0):
                unknown.add(key)
                continue
            if size == 0:
                # Known CPU-only rows contribute zero to a complete inventory.
                sizes.setdefault(key, 0)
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
        for key in unknown:
            sizes.pop(key, None)  # Partial inventories cannot establish total VRAM.
        zero = {key for key, size in sizes.items() if size == 0}
        for key in zero:
            sizes.pop(key)
        if unknown or zero or (callable(profile) and sizes):
            with self._cond:
                for key in unknown:
                    self._model_vram_bytes.pop(key, None)
                    self._vram_context_gaps[key] = "unknown"
                for key in zero:
                    self._model_vram_bytes.pop(key, None)
                    self._vram_context_gaps[key] = "cpu_only"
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
        model_key = str(model or "").strip()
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

    def _make_room_for_managed_load(self, model: str, resource: dict[str, Any],
                                    deadline: float) -> None:
        """Reclaim only idle auxiliary memory before normal foreground admission."""
        return

    def _configured_model_vram_estimate(self, model_key: str) -> int | None:
        config = getattr(self, "config", {})
        scheduler_config = config.get("scheduler", {}) if isinstance(config, dict) else {}
        estimates = scheduler_config.get("model_vram_estimates_bytes", {}) if isinstance(scheduler_config, dict) else {}
        if not isinstance(estimates, dict):
            return None
        value = estimates.get(model_key)
        return value if type(value) is int and value > 0 else None

    def _admission_estimates(
        self, model_key: str, *, background: bool = False, task_strategy: str | None = None,
    ) -> tuple[int | None, int | None, bool]:
        """Keep observed bytes for diagnostics even when the profile cannot use them."""
        measured = getattr(self, "_model_vram_bytes", {}).get(model_key)
        gaps = getattr(self, "_vram_context_gaps", {})
        gap = gaps.get(model_key)
        if gap is None and measured is None:
            # A differently cased observation may disprove context coverage,
            # but must never grant a measured memory credit.
            gap = "short" if any(isinstance(key, str) and key.casefold() == model_key.casefold()
                                 and value == "short" for key, value in gaps.items()) else None
        if gap or type(measured) is not int or measured <= 0:
            measured = None
        configured = self._configured_model_vram_estimate(model_key)
        config = getattr(self, "config", {})
        scheduler = config.get("scheduler", {}) if isinstance(config, dict) else {}
        estimates = scheduler.get("model_vram_estimates_bytes", {}) if isinstance(scheduler, dict) else {}
        ambiguous_case = (configured is None and isinstance(estimates, dict) and any(
            isinstance(key, str) and key.casefold() == model_key.casefold() for key in estimates
        ))
        if ambiguous_case and measured is None:
            return None, None, True
        table = scheduler.get("model_vram_estimate_calibrations") if isinstance(scheduler, dict) else None
        entry = table.get(model_key) if isinstance(table, dict) else None
        profile = getattr(getattr(self, "model_policy", None), "profile", None)
        if (configured is not None and isinstance(entry, dict)
                and type(entry.get("bytes")) is int and entry["bytes"] == configured
                and type(entry.get("context_tokens")) is int and entry["context_tokens"] > 0
                and callable(profile)):
            profile_kwargs: dict[str, Any] = {"background": True} if background else {}
            if task_strategy is not None:
                profile_kwargs["task_strategy"] = task_strategy
            required = profile(model_key, **profile_kwargs).num_ctx
            if type(required) is int and required > 0:
                if entry["context_tokens"] < required:
                    return measured, None, measured is None
                return measured, configured, False
        if gap == "short":
            return None, None, True
        return measured, configured, False

    def _adaptive_moe_fit_enabled(self, model: str, *, task_strategy: str | None = None) -> bool:
        provider = getattr(self.runtime, "adaptive_moe_fit_for_model", None)
        if not callable(provider):
            return False
        try:
            return provider(model, task_strategy=task_strategy) is True
        except TypeError:
            try:
                return provider(model) is True
            except Exception:
                return False
        except Exception:
            return False

    def _supports_post_unload_admission(
        self, model: str, *, task_strategy: str | None = None,
    ) -> bool:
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
            try:
                return bool(capability(model, task_strategy=task_strategy))
            except TypeError:
                return bool(capability(model))
        except Exception:
            return False

    def _is_gpu_resident_for_model(
        self, model: str, *, background: bool = False, request_context_tokens: int | None = None,
        task_strategy: str | None = None,
    ) -> bool:
        runtime = getattr(self, "runtime", None)
        route_details = getattr(runtime, "loaded_model_details_for_strategy", None)
        details = (
            (lambda **kwargs: route_details(model, task_strategy=task_strategy, **kwargs))
            if callable(route_details)
            else getattr(runtime, "loaded_model_details", None)
        )
        policy = getattr(runtime, "model_policy", None)
        profile = getattr(policy, "profile", None)
        if not callable(details) or not callable(profile):
            return False
        try:
            profile_kwargs: dict[str, Any] = {"background": True} if background else {}
            if task_strategy is not None:
                profile_kwargs["task_strategy"] = task_strategy
            profile_context = profile(model, **profile_kwargs).num_ctx
            required_context = (request_context_tokens if type(request_context_tokens) is int
                                and request_context_tokens > 0 else profile_context)
            try:
                rows = details(force_refresh=True)
            except TypeError:
                rows = details()
        except Exception:
            return False
        if not isinstance(required_context, int) or isinstance(required_context, bool) or required_context <= 0:
            return False
        target = str(model or "").strip()
        candidates = [row for row in rows if (
            isinstance(row, dict)
            and isinstance(row.get("name", row.get("model")), str)
            and bool(str(row.get("name", row.get("model"))).strip())
            and row.get("placement_observed") is True
            and type(row.get("size_bytes")) is int and row["size_bytes"] > 0
            and type(row.get("vram_bytes")) is int and 0 < row["vram_bytes"] <= row["size_bytes"]
            and type(row.get("cpu_bytes")) is int and row["cpu_bytes"] >= 0
            and row["vram_bytes"] + row["cpu_bytes"] == row["size_bytes"]
            and type(row.get("context_length")) is int
            and row["context_length"] >= required_context
            # Ollama preparation requests the policy's exact num_ctx. A larger
            # resident context can still trigger a runner replacement.
            and (row.get("backend") != "ollama" or row["context_length"] == profile_context)
        )] if isinstance(rows, list) and target else []
        if not candidates:
            return False
        # A different alias may share the same resident artifact. Conversely,
        # a mutable tag may point to new weights while its old runner is warm.
        # Only a fresh matching artifact grants zero-increment residency.
        try:
            route_reader = getattr(runtime, "resident_model_digest", None)
            reader = getattr(runtime, "model_digest", None)
            if callable(route_reader):
                installed = route_reader(model, task_strategy=task_strategy)
            elif callable(reader):
                installed = reader(model, force_refresh=True)
            else:
                return False
        except Exception:
            return False
        def digest(value: Any) -> str | None:
            normalized = value.removeprefix("sha256:").lower() if isinstance(value, str) else ""
            return normalized if re.fullmatch(r"[0-9a-f]{64}", normalized) else None
        installed_digest = digest(installed)
        return installed_digest is not None and any(digest(row.get("digest")) == installed_digest for row in candidates)

    def _post_unload_vram_admission(
        self, model: str, *, background: bool = False,
        should_stop: Callable[[], bool] | None = None, deadline: float | None = None,
        task_strategy: str | None = None, adaptive_refit: bool = False,
    ) -> dict[str, Any]:
        def check_cancelled() -> None:
            if should_stop is not None and should_stop():
                from .ollama_models import ModelPreparationCancelled
                raise ModelPreparationCancelled("GPU admission cancelled")
        check_cancelled()
        # Normal status is deliberately nonblocking. Admission after unloading
        # needs a fresh measurement, using the balancer's existing bounded,
        # coalesced wait rather than treating sample_pending as device absence.
        balancer_status = getattr(getattr(self.runtime, "vram_balancer", None), "status", None)
        if callable(balancer_status):
            try:
                wait_options: dict[str, Any] = {}
                from .vram_balancer import VRAMBalancer
                if isinstance(self.runtime.vram_balancer, VRAMBalancer):
                    wait_options["after_unload"] = True
                if deadline is not None or should_stop is not None:
                    # The balancer owns the probe's internal hard cap. If the
                    # caller has a deadline, preserve its remaining budget
                    # rather than imposing a shorter scheduler wait.
                    wait = (
                        max(0.0, deadline - time.monotonic())
                        if deadline is not None else _FOREGROUND_GPU_SAMPLE_WAIT_SECONDS
                    )
                    wait_options["max_wait_seconds"] = wait
                resource = balancer_status(force=True, **wait_options)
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
        check_cancelled()
        freshness_reason = _gpu_telemetry_freshness_reason(resource)
        if freshness_reason is not None:
            return {
                "state": "rejected", "reason": freshness_reason,
                "vram_admission": "rejected", "vram_admission_phase": "post_unload",
                "vram_estimate_source": "unknown",
            }
        capacity = _gpu_capacity_bytes(resource)
        model_key = str(model or "").strip()
        measured, configured, _ = self._admission_estimates(
            model_key, background=background, task_strategy=task_strategy,
        )
        runner_fit_available = self._adaptive_moe_fit_enabled(model or "", task_strategy=task_strategy)
        from .basalt_capacity import current_native_capacity_grant
        native_grant = current_native_capacity_grant(model)
        if native_grant is not None and native_grant.kv == "magnitude-native":
            # Magnitude's native plan is obtained after unloading. Keep the
            # complete leased budget free until that plan has been bound.
            if not native_grant.valid():
                return {"state": "rejected", "reason": "gpu_capacity_unknown",
                        "vram_admission": "unknown", "vram_admission_phase": "post_unload"}
            measured = None
            configured = native_grant.model_budget_bytes + native_grant.reserve_bytes
        if native_grant is not None and native_grant.kv != "magnitude-native" and runner_fit_available:
            measured = configured = None
        if adaptive_refit and runner_fit_available:
            # The old placement is being discarded. Its measured allocation
            # cannot describe the new native fit at the same context.
            measured = None
        adaptive_fit = runner_fit_available and measured is None and not (
            native_grant is not None and native_grant.kv == "magnitude-native")
        if adaptive_fit:
            configured = None
        if adaptive_refit and not _fresh_host_memory_headroom(resource):
            # The old residency is about to be discarded. Native fit can choose
            # its new GPU/RAM placement, but it still needs a current host RAM
            # sample and (on Windows) commit headroom after the unload.
            return {
                "state": "rejected", "reason": "host_memory_headroom_unavailable",
                "vram_admission": "unknown", "vram_admission_phase": "post_unload",
                "vram_estimate_source": "runner_adaptive_moe_fit",
            }
        required_values = [value for value in (measured, configured) if value is not None]
        required = max(required_values) if required_values else None
        estimate_source = (
            "measured_and_configured" if measured is not None and configured is not None
            else "configured" if configured is not None
            else "measured" if measured is not None
            else "runner_adaptive_moe_fit" if adaptive_fit
            else "unknown"
        )
        if capacity is None:
            return {
                "state": "rejected", "reason": "post_unload_vram_unavailable",
                "vram_admission": "rejected", "vram_admission_phase": "post_unload",
                "vram_estimate_source": estimate_source,
            }
        total_bytes, available_bytes = capacity
        store = getattr(self, "_external_gpu_store", None)
        if store is not None:
            try:
                snapshot, detail = store.capacity_snapshot_with_reason(
                    expected_internal_digest=self._owned_internal_gpu_digest(),
                )
                if snapshot is None:
                    return {"state": "rejected", "reason": "gpu_capacity_unknown", "detail": detail,
                            "vram_admission": "unknown", "vram_admission_phase": "post_unload"}
                leases = snapshot["leases"]
                if native_grant is not None:
                    own = [item for item in leases if item["lease_id"] == native_grant.lease_id]
                    if len(own) != 1 or snapshot["reservation"] is not None:
                        return {"state": "rejected", "reason": "gpu_capacity_unknown", "vram_admission": "unknown",
                                "vram_admission_phase": "post_unload"}
                    leases = [item for item in leases if item is not own[0]]
                leased = sum(item["requested_bytes"] for item in leases)
                available_bytes = min(available_bytes, max(0, total_bytes - leased))
            except (OSError, KeyError, TypeError, ValueError):
                return {"state": "rejected", "reason": "gpu_capacity_unknown",
                        "vram_admission": "unknown", "vram_admission_phase": "post_unload"}
        result: dict[str, Any] = {
            "state": "rejected", "reason": "target_vram_estimate_unavailable",
            "vram_admission": "rejected", "vram_admission_phase": "post_unload",
            "vram_budget_bytes": total_bytes, "vram_available_bytes": available_bytes,
            "vram_admission_budget_bytes": available_bytes,
            "vram_estimate_source": estimate_source,
        }
        if required is None:
            if adaptive_fit and available_bytes > 0:
                result.update(
                    state="admitted", reason="runner_adaptive_moe_fit_after_unload",
                    vram_admission="adaptive",
                )
            return result
        result["vram_required_bytes"] = required
        result["vram_incremental_required_bytes"] = required
        if available_bytes >= required:
            result.update(state="admitted", reason="capacity_available_after_unload", vram_admission="admitted")
        else:
            result["reason"] = "vram_budget_after_unload"
        return result

    @resident_relevance_stage("gpu_sample_wait")
    def _wait_for_pending_gpu_sample(
        self, resource: dict[str, Any], max_wait: float, *, cancel_event: threading.Event | _LinkedCancelEvent | None = None,
        refresh_stale: bool = False, join_pending_only: bool = False,
    ) -> dict[str, Any]:
        """Join a probe outside the scheduler lock; resident dispatch may request one fresh probe."""
        pending = resource.get("telemetry_error") == "sample_pending"
        stale = refresh_stale and _gpu_telemetry_freshness_reason(resource) == "vram_telemetry_stale"
        if (not pending and not stale) or max_wait <= 0 or (cancel_event is not None and cancel_event.is_set()):
            return resource
        status = getattr(getattr(self.runtime, "vram_balancer", None), "status", None)
        if callable(status):
            try:
                # The balancer already caps its probe join to its own sample
                # timeout. Do not apply a shorter scheduler cap here: NVIDIA's
                # bounded probe itself can take up to two seconds.
                from .vram_balancer import VRAMBalancer
                options: dict[str, Any] = {}
                if isinstance(self.runtime.vram_balancer, VRAMBalancer):
                    if cancel_event is not None:
                        options["cancel_event"] = cancel_event
                    if join_pending_only and pending:
                        options["join_pending_only"] = True
                refreshed = status(force=True, max_wait_seconds=max_wait, **options)
            except Exception:
                refreshed = None
            if isinstance(refreshed, dict):
                return refreshed
        return resource

    def _resident_basalt_capacity_available(self, model: str, context_tokens: int) -> bool:
        owner = getattr(self.runtime, "fast", self.runtime) if self._task_strategy_routing() else self.runtime
        try:
            provider = owner.basalt.provider_for_model(model)
            return bool(provider is not None and provider.supports(model)
                        and provider.runtime.resident_capacity_available(context_tokens))
        except (AttributeError, RuntimeError, TypeError, ValueError):
            return False

    def _admission(
        self, *, background: bool, model: str | None = None,
        cpu_memory_estimate: Mapping[str, Any] | None = None, wait_for_sample: bool = True,
        resource: dict[str, Any] | None = None, request_context_tokens: int | None = None,
        task_strategy: str | None = None, resident_basalt_context: int | None = None,
        queue_for_owned_preprocessing_drain: bool = False,
    ) -> dict[str, Any]:
        resource = self._resource_status() if resource is None else resource
        if not background and wait_for_sample:
            resource = self._wait_for_pending_gpu_sample(resource, _FOREGROUND_GPU_SAMPLE_WAIT_SECONDS)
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
        cpu_memory_fields: dict[str, int] = {}
        if cpu_route and cpu_memory_estimate is not None:
            checked = self._cpu_route_memory_admission(
                model or "", cpu_memory_estimate, task_strategy=task_strategy, background=background,
            )
            if checked.get("state") == "rejected":
                return {**checked, "pressure_level": pressure, "queue_age_ms": 0,
                        "vram_admission": "not_required", "vram_estimate_source": "not_applicable"}
            cpu_memory_fields = {key: value for key, value in checked.items()
                                 if isinstance(value, int) and not isinstance(value, bool)}
        if resource.get("available") is not True:
            if not cpu_route:
                adaptive_fit = bool(
                    model
                    and not background
                    and getattr(self, "_external_gpu_store", None) is None
                    and _fresh_host_memory_headroom(resource)
                    and self._adaptive_moe_fit_enabled(model, task_strategy=task_strategy)
                )
                if adaptive_fit:
                    # The exact managed MoE runner can fit cold placement from
                    # its own live CUDA and host headroom. Unknown Hub telemetry
                    # must not turn that explicit route into a blanket false
                    # refusal; external GPU leases and background admission
                    # still require their own fresh capacity evidence.
                    return {
                        "state": "accepted",
                        "reason": "runner_adaptive_moe_fit_capacity_unknown",
                        "pressure_level": pressure,
                        "host_resource_pressure_level": host_pressure or "unknown",
                        "queue_age_ms": 0,
                        "vram_admission": "adaptive",
                        "vram_estimate_source": "runner_adaptive_moe_fit",
                        "vram_capacity_state": "unknown",
                    }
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
        vram_fields: dict[str, Any] = {}
        shared_capacity_enforced = False
        owned_preprocessing_drain_available = False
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
        capacity = _gpu_capacity_bytes(resource)
        if not cpu_route and capacity is None:
            # A fresh timestamp alone does not establish usable device capacity.
            return {
                "state": "rejected",
                "reason": "vram_telemetry_unavailable",
                "pressure_level": pressure,
                "queue_age_ms": 0,
                "retryable": True,
                "vram_admission": "unknown",
                "vram_estimate_source": "unknown",
            }
        if not cpu_route and capacity is not None:
            vram_fields = {
                "vram_budget_bytes": capacity[0],
                "vram_available_bytes": capacity[1],
            }
            sample_timestamp = resource.get("sample_timestamp", resource.get("timestamp"))
            if isinstance(sample_timestamp, (int, float)) and not isinstance(sample_timestamp, bool) and math.isfinite(sample_timestamp):
                vram_fields["vram_sample_timestamp"] = sample_timestamp
            if (resource.get("vendor") == "nvidia" and type(resource.get("capacity_gpu_index")) is int
                    and isinstance(resource.get("capacity_gpu_identity"), str)
                    and resource.get("policy_measurement_basis") != "shared_unified_observed"
                    and resource.get("integrated") is not True and resource.get("shared_memory") is not True):
                vram_fields["capacity_gpu_index"] = resource["capacity_gpu_index"]
                vram_fields["capacity_gpu_identity"] = resource["capacity_gpu_identity"]
            store = getattr(self, "_external_gpu_store", None)
            if store is not None:
                internal = self._owned_internal_gpu_digest()
                try:
                    snapshot, detail = store.capacity_snapshot_with_reason(expected_internal_digest=internal)
                except OSError:
                    snapshot = None
                    detail = "capacity_store_error"
                if snapshot is None:
                    return {
                        "state": "rejected", "reason": "gpu_capacity_unknown", "detail": detail,
                        "queue_age_ms": 0, "retryable": True,
                        "vram_admission": "unknown", "vram_estimate_source": "unknown",
                    }
                reservation = snapshot["reservation"]
                shared_capacity_enforced = bool(reservation is not None or snapshot["leases"])
                if (queue_for_owned_preprocessing_drain is True and not background
                        and vram_fields["vram_available_bytes"] == 0 and reservation is None
                        and len(snapshot["leases"]) == 1
                        and callable(getattr(self, "_foreground_preempt_hook", None))):
                    # No physical credit: only the current, already observed
                    # local preprocessing residency can justify queueing a drain.
                    local = getattr(self, "_shared_preprocessing_gpu_lease", None)
                    row = snapshot["leases"][0]
                    device = vram_fields.get("capacity_gpu_identity")
                    sampled_at = vram_fields.get("vram_sample_timestamp")
                    observed_at = row.get("resident_observed_at")
                    resident_bytes = row.get("resident_bytes")
                    owned_preprocessing_drain_available = (
                        isinstance(local, dict) and local.get("state") == "admitted"
                        and isinstance(local.get("owner"), str)
                        and local["owner"].startswith("preprocess-runtime:")
                        and isinstance(device, str) and re.fullmatch(r"[a-f0-9]{64}", device) is not None
                        and vram_fields.get("capacity_gpu_index", -1) >= 0
                        and local.get("capacity_gpu_identity") == device
                        and sampled_at is not None and type(sampled_at) in (int, float)
                        and 0 <= time.time() - sampled_at <= _MAX_GPU_CAPACITY_SAMPLE_AGE_SECONDS
                        and type(observed_at) in (int, float) and math.isfinite(observed_at)
                        and observed_at <= sampled_at
                        and type(resident_bytes) is int and 0 < resident_bytes <= vram_fields["vram_budget_bytes"]
                        and all(local.get(key) == row.get(key) for key in (
                            "lease_id", "owner", "generation", "reservation_generation",
                            "requested_bytes", "capacity_gpu_identity", "resident_bytes", "resident_observed_at"))
                    )
                lease_total = sum(item["requested_bytes"] for item in snapshot["leases"])
                shared_capacity = max(0, vram_fields["vram_budget_bytes"] - lease_total)
                vram_fields["vram_admission_budget_bytes"] = min(
                    vram_fields["vram_available_bytes"], shared_capacity,
                )
        model_key = str(model or "").strip()
        active_key = str(getattr(self, "_active_model", None) or "").strip()
        strategy_changed = (
            not self._same_strategy_route(model or "", task_strategy, getattr(self, "_active_task_strategy", None),
                isolated=bool(background or resource is not None or getattr(self, "_active_execution_resource", None) is not None))
        )
        active_route_changed = bool(active_key and (active_key != model_key or strategy_changed))
        can_defer_switch = bool(
            model_key and active_route_changed
            and bool(getattr(self, "unload_others", False))
            and self._supports_post_unload_admission(model or "", task_strategy=task_strategy)
        )
        verified_warm = bool(
            resident_basalt_context is not None and background and not cpu_route
            and vram_fields and not shared_capacity_enforced and active_key == model_key
            and self._resident_basalt_idle_locked(model or "")
            and _fresh_host_memory_headroom(resource)
            and self._resident_basalt_capacity_available(model or "", resident_basalt_context)
        )
        if resident_basalt_context is not None and not verified_warm:
            return {"state": "rejected", "reason": "battery_saver" if (resource.get("battery_saver") is True or is_battery_saver_active(resource)) else "resource_pressure",
                    "pressure_level": pressure, "queue_age_ms": 0, "retryable": True, **vram_fields,
                    "vram_admission": "rejected", "vram_estimate_source": "unknown"}
        incremental_required: int | None = None
        admission_budget: int | None = None
        vram_admission_state: str | None = None
        vram_estimate_source = "unknown"
        if vram_fields:
            # Unload may reclaim less than the configured estimate. Admit a
            # switch only after unloading and sampling capacity again.
            admission_budget = min(
                vram_fields.get("vram_admission_budget_bytes", vram_fields["vram_budget_bytes"]),
                vram_fields["vram_available_bytes"],
            )
            measured, configured_estimate, short_context = self._admission_estimates(
                model_key, background=background, task_strategy=task_strategy,
            )
            native_cold = self._native_cold_config_for_model(model_key, background=background)
            magnitude_cold = bool(native_cold is not None and native_cold.kv == "magnitude-native"
                and (request_context_tokens is None or type(request_context_tokens) is int
                     and 0 < request_context_tokens <= native_cold.context))
            if native_cold is not None and (request_context_tokens is None or
                    type(request_context_tokens) is int and 0 < request_context_tokens <= native_cold.context):
                # A prior measured placement describes an unloaded generation,
                # not the next native elastic fit under current helper occupancy.
                measured = configured_estimate = None
                short_context = False
            adaptive_fit = self._adaptive_moe_fit_enabled(model or "", task_strategy=task_strategy) and measured is None
            if magnitude_cold:
                adaptive_fit = False
                vram_estimate_source = "native_plan_pending"
            if adaptive_fit:
                # The b13584 runner chooses MoE host placement/cache, load mode
                # and batch sizes from the live device/host headroom. Keep any
                # observed resident measurement authoritative; skip only a
                # static configured VRAM upper bound for a cold fit-capable load.
                configured_estimate = None
                vram_estimate_source = "runner_adaptive_moe_fit"
            incremental_required = measured
            if incremental_required is not None:
                vram_estimate_source = "measured"
            if configured_estimate is not None and (
                incremental_required is None or configured_estimate > incremental_required
            ):
                incremental_required = configured_estimate
                vram_estimate_source = "configured"
            if (
                (incremental_required is None or incremental_required > admission_budget)
                and self._is_gpu_resident_for_model(
                    model or "", background=background, request_context_tokens=request_context_tokens,
                    task_strategy=task_strategy,
                )
            ):
                incremental_required = 0
                vram_estimate_source = "resident"
            if verified_warm:
                incremental_required = 0
                vram_estimate_source = "resident_basalt"
            vram_fields["vram_admission_budget_bytes"] = admission_budget
            if incremental_required is None and short_context:
                return {
                    "state": "rejected", "reason": "target_vram_estimate_unavailable",
                    "queue_age_ms": 0, "retryable": True, **vram_fields,
                    "vram_admission": "rejected", "vram_estimate_source": "unknown",
                }
            if incremental_required is None:
                vram_admission_state = (
                    "deferred" if magnitude_cold else "adaptive" if adaptive_fit else "deferred" if can_defer_switch else "unknown"
                )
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
        pressure_rejected = background and throttled and pressure in {"high", "critical"} and not verified_warm
        queue_owned_preprocessing_drain = (
            owned_preprocessing_drain_available and not can_defer_switch
            and (incremental_required is None or incremental_required > 0)
        )
        if queue_owned_preprocessing_drain:
            # This admits only a queue entry so the existing foreground hook
            # can ask its owned worker to drain. The dispatch-time admission
            # never opts in and still requires fresh physical capacity.
            vram_admission_state = "deferred"
        budget_rejected = bool(vram_fields) and (
            vram_admission_state == "rejected"
            or (
                vram_fields["vram_available_bytes"] <= 0
                and (incremental_required is None or incremental_required > 0)
                and not can_defer_switch and not queue_owned_preprocessing_drain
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
            if queue_owned_preprocessing_drain:
                result["_owned_preprocessing_drain_pending"] = True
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
            result.update(cpu_memory_fields)
        if vram_fields:
            result["vram_admission"] = vram_admission_state or "unknown"
        result["vram_estimate_source"] = vram_estimate_source
        return result

    def _cpu_route_memory_estimate(
        self, model: str, context_tokens: int | None = None, *, background: bool = False,
        deadline: float | None = None, task_strategy: str | None = None,
    ) -> dict[str, Any] | None:
        """Get a bounded estimate for an exact managed CPU route, outside scheduler locks."""
        resolver = getattr(self.runtime, "cpu_route_device_for_model", None)
        try:
            if not callable(resolver) or resolver(model) != "none":
                return None
            provider = getattr(self.runtime, "cpu_memory_estimate_for_model", None)
            if not callable(provider):
                return {"unavailable": True}
            profile_kwargs: dict[str, Any] = {"background": background, "resource_device": "cpu"}
            if task_strategy is not None:
                profile_kwargs["task_strategy"] = task_strategy
            profile = self.model_policy.profile(model, **profile_kwargs)
            context = context_tokens if type(context_tokens) is int and context_tokens > 0 else profile.num_ctx
            estimate = provider(model, context, deadline=deadline)
            if not isinstance(estimate, Mapping):
                return {"unavailable": True}
            required = estimate.get("required_memory_bytes")
            if type(required) is not int or required <= 0 or required > 2**60:
                return {"unavailable": True}
            return dict(estimate)
        except Exception:
            return {"unavailable": True}

    @staticmethod
    def _prepared_cpu_resident_lease_ids(scheduler: Any, sampled_at_monotonic: float) -> set[str]:
        """Credit resident model RAM only when the memory sample postdates preparation."""
        if (isinstance(sampled_at_monotonic, bool) or not isinstance(sampled_at_monotonic, (int, float))
                or not math.isfinite(sampled_at_monotonic)):
            return set()
        records = getattr(scheduler, "_cpu_model_leases", {})
        if not isinstance(records, Mapping):
            return set()
        lease_ids: set[str] = set()
        for record in records.values():
            if not isinstance(record, Mapping) or record.get("prepared") is not True:
                continue
            if record.get("outcome_unknown") is not False:
                continue
            lease_id = record.get("lease_id")
            prepared_at = record.get("prepared_at_monotonic")
            if (isinstance(lease_id, str) and lease_id
                    and prepared_at is not None and type(prepared_at) in (int, float) and math.isfinite(prepared_at)
                    and prepared_at < sampled_at_monotonic):
                lease_ids.add(lease_id)
        return lease_ids

    def _cpu_route_memory_admission(
        self, model: str, estimate: Mapping[str, Any], *,
        task_strategy: str | None = None, background: bool = False,
    ) -> dict[str, Any]:
        """Check real host RAM for a cold, exact managed CPU model load."""
        if estimate.get("unavailable") is True:
            return {"state": "rejected", "reason": "cpu_memory_estimate_unavailable", "retryable": False,
                    "cpu_memory_admission": "unknown", "operation_not_started": True}
        required = estimate.get("required_memory_bytes")
        if type(required) is not int or required <= 0 or required > 2**60:
            return {"state": "rejected", "reason": "cpu_memory_estimate_unavailable", "retryable": False,
                    "cpu_memory_admission": "unknown", "operation_not_started": True}
        commit_available: int | None = None
        try:
            from .hardware import (
                _memory_bytes, _windows_commit_available_bytes, _windows_memory_status,
                linux_cgroup_headroom_bytes,
            )
            sampled_at_monotonic = time.monotonic()
            if os.name == "nt":
                # A single MEMORYSTATUSEX reading proves physical and commit
                # headroom together. Separate reads can overstate cold-load fit.
                status = _windows_memory_status()
                total, available = status.ullTotalPhys, status.ullAvailPhys
                commit_total, commit_available = status.ullTotalPageFile, status.ullAvailPageFile
                if (type(total) is not int or total <= 0 or type(available) is not int
                        or not 0 <= available <= total):
                    raise ValueError("invalid Windows physical memory telemetry")
                if (type(commit_total) is not int or commit_total <= 0
                        or type(commit_available) is not int or not 0 <= commit_available <= commit_total):
                    raise ValueError("invalid Windows commit telemetry")
            else:
                total, available = _memory_bytes()
                cgroup_read_ok, cgroup_headroom = linux_cgroup_headroom_bytes()
                if type(cgroup_read_ok) is not bool:
                    raise ValueError("invalid Linux cgroup telemetry status")
                if cgroup_read_ok:
                    if cgroup_headroom is not None:
                        if type(cgroup_headroom) is not int or cgroup_headroom < 0:
                            raise ValueError("invalid Linux cgroup headroom")
                        available = min(available, cgroup_headroom)
                elif sys.platform.startswith("linux"):
                    raise ValueError("Linux cgroup headroom unavailable")
                # Honor a smaller container limit where the host exposes cgroup v2.
                try:
                    maximum = Path("/sys/fs/cgroup/memory.max").read_text(encoding="ascii").strip()
                    current = Path("/sys/fs/cgroup/memory.current").read_text(encoding="ascii").strip()
                    if maximum.isdigit() and current.isdigit():
                        total = min(total, int(maximum))
                        available = min(available, max(0, int(maximum) - int(current)))
                except OSError:
                    pass
                commit_available = _windows_commit_available_bytes()
            physical_available = available
            if os.name == "nt" and commit_available is None:
                # Windows can have free physical pages while its commit limit
                # is exhausted. A cold allocation cannot be admitted from
                # physical availability alone.
                raise ValueError("Windows commit headroom unavailable")
            if commit_available is not None:
                if type(commit_available) is not int or commit_available < 0:
                    raise ValueError("invalid Windows commit telemetry")
                available = min(available, commit_available)
        except Exception:
            total, available = 0, 0
        if type(total) is not int or type(available) is not int or total <= 0 or not 0 <= available <= total:
            return {"state": "rejected", "reason": "cpu_memory_telemetry_unavailable", "retryable": True,
                    "cpu_memory_admission": "unknown", "operation_not_started": True}
        # A resident model is already included in the live available-RAM sample.
        # Only check a small generation reserve for repeated use of that model.
        active = (
            bool(getattr(self, "_running", False))
            and not getattr(self, "_switching", False)
            and getattr(self, "_active_model", None) == model
            and getattr(self, "_verified_resident_model", None) == model
            and getattr(self, "_active_execution_resource", None) is None
        )
        if active and getattr(getattr(self, "runtime", None), "supports_task_strategy_routing", False) is True:
            active = self._same_strategy_route(
                model, task_strategy, getattr(self, "_active_task_strategy", None), isolated=background,
            )
        model_bytes = 0 if active else required
        # Fresh host-memory telemetry includes a resident session only when its
        # sample was taken after that session finished preparing.
        prepared_lease_ids = AffinityScheduler._prepared_cpu_resident_lease_ids(self, sampled_at_monotonic)
        reserved = sum(
            lease.get("required_memory_bytes", 0) for lease_id, lease in self._background_cpu_leases.items()
            if lease_id not in prepared_lease_ids and type(lease.get("required_memory_bytes")) is int
        )
        headroom = _HOST_MEMORY_HEADROOM_BYTES
        fields = {"cpu_memory_required_bytes": model_bytes,
                  "cpu_memory_available_bytes": available,
                  "cpu_memory_physical_available_bytes": physical_available,
                  "cpu_memory_commit_available_bytes": commit_available,
                  "cpu_memory_reserved_bytes": reserved,
                  "cpu_memory_headroom_bytes": headroom}
        if model_bytes + reserved + headroom > available:
            return {"state": "rejected", "reason": "system_memory_pressure", "retryable": True,
                    "cpu_memory_admission": "rejected", "operation_not_started": True, **fields}
        return {"state": "accepted", "retryable": False, "cpu_memory_admission": "admitted", **fields}

    @staticmethod
    def _bounded_mapping(value: Any, limit: int) -> dict[str, Any]:
        if not isinstance(value, dict):
            return {"items": {}, "truncated": False, "total": 0, "limit": limit}
        items = dict(sorted(value.items(), key=lambda item: str(item[0]))[:limit])
        return {"items": items, "truncated": len(value) > limit, "total": len(value), "limit": limit}

    def _cache_stats(self) -> dict[str, Any]:
        provider = getattr(self.runtime, "cache_stats", None)
        if not callable(provider):
            return {
                "items": {}, "truncated": False, "total": None,
                "limit": self.cache_stats_max_items, "state": "unknown",
            }
        try:
            value = provider()
            if not isinstance(value, dict):
                return {
                    "items": {}, "truncated": False, "total": None,
                    "limit": self.cache_stats_max_items, "state": "unknown",
                }
            stats = self._bounded_mapping(value, self.cache_stats_max_items)
            stats["state"] = "limited" if stats["truncated"] else "known"
            return stats
        except Exception:
            return {
                "items": {}, "truncated": False, "total": None,
                "limit": self.cache_stats_max_items, "state": "degraded",
            }

    @staticmethod
    def _resident_basalt_unstarted() -> dict[str, Any]:
        return {"success": False, "error": "Resident Basalt unavailable for background work",
                "error_code": "resident_basalt_unavailable", "operation_not_started": True,
                "request_not_sent": True, "retryable": False, "terminal": True}

    @staticmethod
    def _resident_vision_unstarted() -> dict[str, Any]:
        return {"success": False, "error": "Resident managed vision is unavailable without a model switch",
                "error_code": "resident_vision_unavailable", "operation_not_started": True,
                "request_not_sent": True, "retryable": False, "terminal": True}

    def _resident_vision_idle_locked(self, model: str, *, pending_job: Job | None = None,
                                     dispatched: bool = False) -> bool:
        # Unlike ordinary foreground work, this request must never preempt,
        # prepare, change an execution route, or displace another queued job.
        return (self._running and self._active_model == model and self._verified_resident_model == model
                and self._active_execution_resource is None
                and self._same_strategy_route(model, None, self._active_task_strategy)
                and not (self._switching or self._gpu_prepare_in_progress or self._background_gpu_lease
                         or self._foreground_preempting or self._internal_gpu_uncertain)
                and self._inflight == (1 if dispatched else 0)
                and all(job is pending_job for job in self._pending)
                and not self._external_gpu_reserved() and not self._capacity_sharing_active())

    def _resident_vision_dispatch(self, job: Job) -> bool:
        with self._cond:
            return self._resident_vision_idle_locked(job.model, dispatched=True)

    def _resident_vision_adoption_idle_locked(self) -> bool:
        return (self._running and self._active_model is None and self._verified_resident_model is None
                and self._active_task_strategy is None and self._active_execution_resource is None
                and not (self._switching or self._gpu_prepare_in_progress or self._background_gpu_lease
                         or self._foreground_preempting or self._internal_gpu_uncertain)
                and self._inflight == 0 and not self._pending and self._idle_owned_model is None
                and getattr(self, "_submit_admissions", 0) == 0
                and not self._external_gpu_reserved() and not self._capacity_sharing_active())

    @staticmethod
    def _resident_vision_busy_result() -> dict[str, Any]:
        return {"success": False, "error": "The scheduler is temporarily reserved for resident vision dispatch",
                "error_code": "scheduler_busy", "operation_not_started": True, "request_not_sent": True,
                "retryable": True, "terminal": False}

    def submit_resident_vision(self, model: str, *, execute: Callable[[], dict[str, Any]],
                               context_tokens: int, wait_timeout: float | None = None,
                               cancel_event: threading.Event | None = None) -> dict[str, Any]:
        """Use an exact already-loaded managed vision route without loading or switching it."""
        if type(context_tokens) is not int or not 1 <= context_tokens <= 131072:
            raise ValueError("context_tokens must be positive and within the supported range")
        if wait_timeout is not None and (
            isinstance(wait_timeout, bool) or not isinstance(wait_timeout, (int, float))
            or not math.isfinite(wait_timeout) or wait_timeout <= 0
        ):
            raise ValueError("wait_timeout must be finite and positive")
        if cancel_event is not None and cancel_event.is_set():
            return self._resident_vision_unstarted()

        claim = object()
        adopted = False
        state_adopted = False
        already_owned = False
        previous_state: tuple[Any, ...] | None = None
        with self._cond:
            if getattr(self, "_resident_vision_claim", None) is not None:
                return self._resident_vision_busy_result()
            already_owned = self._resident_vision_idle_locked(model)
            if already_owned and getattr(self, "_submit_admissions", 0) != 0:
                return self._resident_vision_busy_result()
            if not already_owned:
                if getattr(self, "_submit_admissions", 0) != 0:
                    return self._resident_vision_busy_result()
                if not self._resident_vision_adoption_idle_locked():
                    return self._resident_vision_unstarted()
                adopted = True
                previous_state = (
                    self._active_model, self._verified_resident_model, self._active_task_strategy,
                    self._active_since, self._idle_owned_model, self._last_model_activity,
                    self._idle_unload_state,
                )
            # Reserve the scheduler before the runtime probe. No other request
            # may enqueue or start model preparation while exact residency is checked.
            self._resident_vision_claim = claim
            self._cond.notify_all()

        result: dict[str, Any] | None = None
        try:
            if cancel_event is not None and cancel_event.is_set():
                result = self._resident_vision_unstarted()
                return result
            if wait_timeout is None:
                verify_timeout = self.default_caller_wait_timeout
            else:
                verify_timeout = float(wait_timeout)
            verify_timeout = min(verify_timeout, self.max_caller_wait_timeout)
            from .request_budget import remaining_request_seconds
            request_remaining = remaining_request_seconds()
            if request_remaining is not None:
                verify_timeout = min(verify_timeout, request_remaining)
            if verify_timeout <= 0:
                result = self._resident_vision_unstarted()
                return result
            deadline = time.monotonic() + verify_timeout

            candidate_fn = getattr(type(self.runtime), "managed_vision_candidate", None)
            preflight = getattr(self.runtime, "managed_vision_preflight", None)
            if not callable(candidate_fn) or not callable(preflight):
                result = self._resident_vision_unstarted()
                return result
            try:
                candidate = candidate_fn(self.runtime, model)
                if not isinstance(candidate, dict):
                    result = self._resident_vision_unstarted()
                    return result
                if candidate.get("success") is False:
                    result = {**candidate, "model": model,
                              "operation_not_started": True, "request_not_sent": True}
                    return result
                proof: dict[str, Any] = {}
                preflight_error = preflight(
                    model, candidate, deadline=deadline,
                    should_stop=cancel_event.is_set if cancel_event is not None else (lambda: False),
                    proof=proof, resident_context_tokens=context_tokens,
                )
            except Exception:
                result = self._resident_vision_unstarted()
                return result
            if preflight_error is not None:
                result = preflight_error if isinstance(preflight_error, dict) else self._resident_vision_unstarted()
                return result
            if ((cancel_event is not None and cancel_event.is_set()) or time.monotonic() >= deadline):
                result = self._resident_vision_unstarted()
                return result

            with self._cond:
                if getattr(self, "_resident_vision_claim", None) is not claim:
                    result = self._resident_vision_busy_result()
                    return result
                if already_owned:
                    if not self._resident_vision_idle_locked(model):
                        result = self._resident_vision_unstarted()
                        return result
                else:
                    if not self._resident_vision_adoption_idle_locked():
                        result = self._resident_vision_unstarted()
                        return result
                    now = time.monotonic()
                    self._active_model = model
                    self._verified_resident_model = model
                    self._active_task_strategy = None
                    self._active_since = now
                    self._idle_owned_model = model
                    self._idle_unload_state = "not_requested"
                    self._last_model_activity = now
                    state_adopted = True
                self._cond.notify_all()

            try:
                submit_claim_token = _RESIDENT_VISION_SUBMIT_CLAIM.set(claim)
                try:
                    result = self.submit(
                        model, source="vision:resident-only", execute=execute, priority=5,
                        wait_timeout=wait_timeout, cancel_event=cancel_event,
                        request_context_tokens=context_tokens, resident_vision_context=context_tokens,
                    )
                finally:
                    _RESIDENT_VISION_SUBMIT_CLAIM.reset(submit_claim_token)
                return result
            except (QueueFullError, ModelUnavailableError):
                result = self._resident_vision_unstarted()
                return result
        finally:
            with self._cond:
                if getattr(self, "_resident_vision_claim", None) is claim:
                    self._resident_vision_claim = None
                if (adopted and state_adopted and previous_state is not None
                        and (result is None or (result.get("success") is False
                                                and result.get("operation_not_started") is True))
                        and self._active_model == model and self._verified_resident_model == model
                        and self._inflight == 0 and not self._pending):
                    (self._active_model, self._verified_resident_model, self._active_task_strategy,
                     self._active_since, self._idle_owned_model, self._last_model_activity,
                     self._idle_unload_state) = previous_state
                self._cond.notify_all()

    def _resident_basalt_idle_reason_locked(self, model: str, *, dispatched: bool = False) -> str:
        if not self._running:
            return "scheduler_stopped"
        if self._active_model != model:
            return "active_model_mismatch"
        if self._active_execution_resource is not None:
            return "cpu_execution_active"
        if self._switching:
            return "model_switching"
        if self._background_gpu_lease:
            return "dedicated_background_lease"
        if self._foreground_preempting:
            return "foreground_preempting"
        if self._inflight != (1 if dispatched else 0):
            return "inflight_work"
        if any(not job.background or getattr(job, "resident_basalt_context", None) is None for job in self._pending):
            return "pending_other_work"
        if self._external_gpu_reserved():
            return "external_reservation_or_uncertain"
        if self._capacity_sharing_active():
            return "capacity_sharing_or_unknown"
        return ""

    def _resident_basalt_idle_locked(self, model: str, *, dispatched: bool = False) -> bool:
        return not self._resident_basalt_idle_reason_locked(model, dispatched=dispatched)

    def _resident_basalt_context(self, model: str) -> int | None:
        # Tiered runtime routes every configured Basalt logical ID through its
        # one fast-owned native provider, never the isolated smart runtime.
        owner = getattr(self.runtime, "fast", self.runtime) if self._task_strategy_routing() else self.runtime
        return observed_basalt_context(owner, model)

    @resident_relevance_stage("resident_hint")
    def resident_basalt_context_hint(self, model: str) -> int | None:
        """Scheduling hint only; never authorizes or reserves a backend call."""
        deadline = current_resident_relevance_deadline()
        if deadline is not None and deadline.is_expired:
            return None
        if not self._cond.acquire(blocking=deadline is None):
            return None
        try:
            reason = ("pending_other_work" if deadline is not None and self._pending
                      else self._resident_basalt_idle_reason_locked(model))
        finally:
            self._cond.release()
        context = None if reason else self._resident_basalt_context(model)
        if deadline is not None and deadline.is_expired:
            return None
        if not reason and context is None:
            reason = "native_resident_inventory_unavailable"
        if not self._cond.acquire(blocking=deadline is None):
            return None
        try:
            # Diagnostic of an observed attempt only, never admission authority.
            self._resident_basalt_last_hint = {"model": model, "eligible": context is not None,
                                                "reason": reason or "resident_available", "context_tokens": context,
                                                "observed_at": time.time()}
        finally:
            self._cond.release()
        return context

    def _record_resident_basalt_admission(self, model: str, context_tokens: int, state: str,
                                          reason: str, admission: Mapping[str, Any] | None = None) -> None:
        metadata = admission if isinstance(admission, Mapping) else {}
        # Only structured admission enums and numeric capacity, never errors,
        # prompts, native paths, request IDs, or reservation identities.
        fields = {key: metadata[key] for key in ("pressure_level", "host_resource_pressure_level",
            "vram_admission", "vram_estimate_source", "resident_dispatch_reason", "native_dispatch_reason", "budget_reason", "dispatch_gpu_refresh") if isinstance(metadata.get(key), str)}
        fields.update({key: metadata[key] for key in ("operation_not_started", "request_not_sent") if type(metadata.get(key)) is bool})
        fields.update({key: metadata[key] for key in ("vram_available_bytes", "vram_budget_bytes",
            "vram_incremental_required_bytes", "dispatch_vram_free_bytes", "dispatch_ram_free_bytes",
            "dispatch_commit_free_bytes", "native_sample_age_ms", "native_vram_free_bytes", "native_ram_free_bytes",
            "native_commit_free_bytes", "native_owned_rss_bytes", "native_vram_reserve_bytes", "native_ram_reserve_bytes",
            "native_commit_reserve_bytes")
            if type(metadata.get(key)) is int})
        with self._cond:
            self._resident_basalt_last_admission = {"model": model, "context_tokens": context_tokens,
                "state": state, "reason": reason, "observed_at": time.time(), **fields}

    @resident_relevance_stage("resident_submit")
    def submit_resident_basalt(self, model: str, *, source: str, execute: Callable[[], dict[str, Any]],
                               context_tokens: int, wait_timeout: float | None = None,
                               cancel_event: threading.Event | None = None) -> dict[str, Any]:
        """Best-effort background work that can never schedule a model load or switch."""
        if type(context_tokens) is not int or context_tokens <= 0:
            raise ValueError("context_tokens must be positive")
        # A fresh native inventory is repeated by the worker immediately before
        # execution; this first check only avoids unnecessary queue admission.
        deadline = current_resident_relevance_deadline()
        general_request = source == "proxy:resident-general"
        if general_request:
            owner = getattr(self.runtime, "fast", self.runtime) if self._task_strategy_routing() else self.runtime
            observed, native_reason = observe_basalt_context(owner, model)
        else:
            observed, native_reason = self._resident_basalt_context(model), "resident_context_unavailable"
        def unstarted(reason: str) -> dict[str, Any]:
            if general_request:
                # A spent/cancelled request must not wait on another scheduler
                # lock just to update an advisory status; its response has the reason.
                if (deadline is None or not deadline.is_expired) and not (cancel_event is not None and cancel_event.is_set()):
                    self._record_resident_basalt_admission(model, context_tokens, "rejected", reason)
                return {**self._resident_basalt_unstarted(), "resident_dispatch_stage": "admission",
                        "resident_dispatch_reason": reason}
            return self._resident_basalt_unstarted()
        if deadline is not None:
            if deadline.is_expired or (cancel_event is not None and cancel_event.is_set()):
                return unstarted("cancelled_before_dispatch" if cancel_event is not None and cancel_event.is_set()
                                 else "native_inventory_deadline")
            wait_timeout = min(wait_timeout, deadline.remaining_seconds) if wait_timeout is not None else deadline.remaining_seconds
            if wait_timeout <= 0:
                return unstarted("native_inventory_deadline")
        if observed is None or observed < context_tokens:
            if not general_request:
                self._record_resident_basalt_admission(model, context_tokens, "rejected", "resident_context_unavailable")
            return unstarted(native_reason if observed is None else "native_context_changed")
        self._record_resident_basalt_admission(model, context_tokens, "attempting", "resident_verified")
        try:
            result = self.submit(model, source=source, execute=execute, priority=0,
                               background=True, task_strategy="background", wait_timeout=wait_timeout,
                               cancel_event=cancel_event, request_context_tokens=context_tokens,
                               resident_basalt_context=context_tokens)
            if general_request and result.get("error_code") == "resident_basalt_unavailable" and result.get("request_not_sent"):
                reason = (result.get("admission") or {}).get("resident_dispatch_reason")
                if isinstance(reason, str):
                    result.setdefault("resident_dispatch_stage", "dispatch")
                    result.setdefault("resident_dispatch_reason", reason)
            self._record_resident_basalt_admission(model, context_tokens,
                "completed" if result.get("success") is True else "not_completed",
                str(result.get("resident_dispatch_reason") or result.get("error_code") or "backend_result"),
                {**(result.get("admission") or {}), **{key: result[key] for key in
                    ("budget_reason", "operation_not_started", "request_not_sent") if key in result}})
            return result
        except QueueFullError as exc:
            # Admission rejection is definitive before dispatch. Unknown GPU/CPU
            # outcomes are returned separately by submit and must remain fenced.
            self._record_resident_basalt_admission(model, context_tokens, "rejected", exc.reason, exc.admission)
            return {**self._resident_basalt_unstarted(), "admission": exc.admission}

    def _queue_job_locked(
        self,
        model: str,
        *,
        source: str,
        execute: Callable[[], dict[str, Any]],
        priority: int,
        background: bool,
        cancel_event: threading.Event | _LinkedCancelEvent | None = None,
        deadline: float | None = None,
        execution_resource: dict[str, Any] | None = None,
        cpu_memory_estimate: dict[str, Any] | None = None,
        request_context_tokens: int | None = None,
        task_strategy: str | None = None,
        stale_resource: dict[str, Any] | None = None,
        resident_basalt_context: int | None = None,
        resident_vision_context: int | None = None,
        queue_for_owned_preprocessing_drain: bool = False,
    ) -> Job:
        def check_caller() -> None:
            if cancel_event is not None and cancel_event.is_set():
                # Cancellation handlers inspect job.done to distinguish a safe
                # pre-dispatch exit from a still-running backend operation.
                self._job_id += 1
                cancelled = Job(id=self._job_id, model=model, source=source, priority=priority,
                                execute=execute, background=background, cancel_event=cancel_event,
                                deadline=deadline)
                cancelled.error = "caller cancelled before dispatch"
                cancelled.finished_at = time.monotonic()
                cancelled.done.set()
                raise SchedulerCancelledError(cancelled, "pending")
            if deadline is not None and time.monotonic() >= deadline:
                raise SchedulerAdmissionTimeoutError("caller deadline exhausted before scheduler admission")

        check_caller()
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
        admission = (self._cpu_execution_admission(execution_resource, preprocessing=source.startswith("preprocess:"))
                     if execution_resource is not None else self._admission(
                         background=background, model=model, cpu_memory_estimate=cpu_memory_estimate,
                         request_context_tokens=request_context_tokens, task_strategy=task_strategy,
                         wait_for_sample=False,
                         resource=stale_resource, resident_basalt_context=resident_basalt_context,
                         **({"queue_for_owned_preprocessing_drain": True}
                            if queue_for_owned_preprocessing_drain is True else {}),
                     ))
        # Admission can take time. Recheck before displacing any queued work.
        check_caller()
        if admission["state"] == "rejected":
            self._stats["queue_rejections"] += 1
            reason = str(admission.get("reason", "resource_pressure"))
            message = admission_rejection_message(reason, background=background, detail=admission.get("detail"))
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
                    self._release_unstarted_gpu_capacity_locked(candidate)
                    if (candidate.gpu_capacity_lease is not None and candidate is not getattr(self, "_preparing_gpu_job", None)
                            and not getattr(candidate, "magnitude_cleanup_pending", False)):
                        continue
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
        owned_drain_sample = ((admission["vram_sample_timestamp"], admission["capacity_gpu_identity"], request_context_tokens)
                              if admission.pop("_owned_preprocessing_drain_pending", False) is True else None)
        job = Job(
            id=self._job_id, model=model, source=source, priority=priority, execute=execute,
            background=background, trace_id=trace_id, admission=admission,
            required_inference_device=admission.get("inference_device"),
            cancel_event=cancel_event, deadline=deadline,
            execution_resource=execution_resource,
            cpu_memory_estimate=cpu_memory_estimate,
            task_strategy=task_strategy, resident_basalt_context=resident_basalt_context,
            resident_vision_context=resident_vision_context,
            owned_preprocessing_drain_sample=owned_drain_sample,
            request_dependent_resident_relevance=(background and resident_basalt_context is not None
                and source == "context-relevance" and current_resident_relevance_deadline() is not None),
            request_dependent_resident_general=(background and resident_basalt_context is not None
                and source == "proxy:resident-general" and current_resident_relevance_deadline() is not None),
        )
        track_opencode_demand(job.source, job.done)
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

    @_track_submit_admission
    def submit(
        self,
        model: str,
        *,
        source: str,
        execute: Callable[[], dict[str, Any]],
        priority: int = 5,
        wait_timeout: float | None = None,
        queue_timeout_seconds: float | None = None,
        background: bool = False,
        cancel_event: threading.Event | _LinkedCancelEvent | None = None,
        execution_resource: dict[str, Any] | None = None,
        cpu_context_tokens: int | None = None,
        request_context_tokens: int | None = None,
        task_strategy: str | None = None,
        resident_basalt_context: int | None = None,
        resident_vision_context: int | None = None,
    ) -> dict[str, Any]:
        if not isinstance(model, str) or not model or "\x00" in model:
            raise ValueError("invalid_model")
        if not isinstance(source, str) or not source.strip() or "\x00" in source:
            raise ValueError("invalid_source")
        with self._cond:
            active_claim = getattr(self, "_resident_vision_claim", None)
            submit_claim = _RESIDENT_VISION_SUBMIT_CLAIM.get()
            if ((active_claim is not None or submit_claim is not None)
                    and active_claim is not submit_claim):
                return self._resident_vision_busy_result()
        if isinstance(priority, bool) or not isinstance(priority, int) or not 0 <= priority <= 9:
            raise ValueError("priority must be an integer between 0 and 9")
        if task_strategy is not None and task_strategy not in {"generic", "fast", "smart", "background", "vision", "opencode"}:
            raise ValueError("task_strategy must name a supported execution strategy")
        if (request_context_tokens is not None
                and (type(request_context_tokens) is not int or request_context_tokens <= 0)):
            raise ValueError("request_context_tokens must be a positive integer when supplied")
        execution_resource = self._validated_execution_resource(model, execution_resource)
        if resident_basalt_context is not None and (not background or execution_resource is not None
                or type(resident_basalt_context) is not int or resident_basalt_context <= 0):
            raise ValueError("resident Basalt only admits background GPU work")
        if resident_vision_context is not None and (background or execution_resource is not None
                or resident_basalt_context is not None or task_strategy is not None or source != "vision:resident-only"
                or type(resident_vision_context) is not int or resident_vision_context <= 0):
            raise ValueError("resident vision only admits the exact active foreground GPU route")
        if wait_timeout is not None:
            if isinstance(wait_timeout, bool) or not isinstance(wait_timeout, (int, float)):
                raise ValueError("wait_timeout must be finite and positive")
            try:
                wait_timeout = float(wait_timeout)
            except (ValueError, OverflowError) as exc:
                raise ValueError("wait_timeout must be finite and positive") from exc
            if not math.isfinite(wait_timeout) or wait_timeout <= 0:
                raise ValueError("wait_timeout must be finite and positive")
        if queue_timeout_seconds is not None:
            if (isinstance(queue_timeout_seconds, bool) or not isinstance(queue_timeout_seconds, (int, float))
                    or not math.isfinite(queue_timeout_seconds) or queue_timeout_seconds <= 0):
                raise ValueError("queue_timeout_seconds must be finite and positive")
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
                raise SchedulerAdmissionTimeoutError("async request completion reserve exhausted before scheduler admission")
            effective_wait_timeout = min(effective_wait_timeout, request_budget_remaining)
        from .service_cancellation import create_linked_cancel_event, resolve_request_cancel_event

        # A scheduler timeout signals only its own event. The linked parent
        # still propagates caller and request cancellation into the worker.
        parent_cancel = resolve_request_cancel_event(cancel_event)
        cancel_event = create_linked_cancel_event(
            threading.Event(), parent_stop=parent_cancel.is_set if parent_cancel is not None else None
        )
        request_deadline = time.monotonic() + effective_wait_timeout
        relevance_deadline = current_resident_relevance_deadline()
        if relevance_deadline is not None:
            request_deadline = min(request_deadline, relevance_deadline.deadline)
        if resident_vision_context is not None:
            with self._cond:
                if not self._resident_vision_idle_locked(model):
                    return self._resident_vision_unstarted()
        if background:
            # Background work cannot smuggle itself above foreground work through a
            # caller-supplied priority.
            priority = min(priority, 1)
        cpu_memory_estimate = self._cpu_route_memory_estimate(
            model, cpu_context_tokens, background=background, deadline=request_deadline,
            task_strategy=task_strategy,
        )
        # Sampling can block briefly. Do it before taking the queue lock so
        # cancellation, completion and other admissions can continue.
        stale_resource = None
        if execution_resource is None and not (cancel_event and cancel_event.is_set()):
            route_for_model = getattr(self.runtime, "cpu_route_device_for_model", None)
            try:
                cpu_route = callable(route_for_model) and route_for_model(model) == "none"
            except Exception:
                cpu_route = False
            if not cpu_route:
                resource = self._resource_status()
                resource = self._wait_for_pending_gpu_sample(
                    resource, max(0.0, request_deadline - time.monotonic()), cancel_event=cancel_event,
                    refresh_stale=not background,
                )
                # A stale sample can only reject GPU admission. Reuse it instead
                # of probing again immediately while holding the queue lock.
                if resource.get("telemetry_stale") is True:
                    stale_resource = resource
                elif not background and not (cancel_event and cancel_event.is_set()):
                    self._make_room_for_managed_load(model, resource, request_deadline)
        preempt_hook: Callable[[], bool | None] | None = None
        with self._cond:
            active_claim = getattr(self, "_resident_vision_claim", None)
            submit_claim = _RESIDENT_VISION_SUBMIT_CLAIM.get()
            if ((active_claim is not None or submit_claim is not None)
                    and active_claim is not submit_claim):
                return self._resident_vision_busy_result()
            relevance_deadline = current_resident_relevance_deadline()
            if resident_vision_context is not None and not self._resident_vision_idle_locked(model):
                return self._resident_vision_unstarted()
            if resident_basalt_context is not None and (not self._resident_basalt_idle_locked(model)
                    or (relevance_deadline is not None and (self._pending or relevance_deadline.is_expired
                        or (cancel_event is not None and cancel_event.is_set())))):
                result = self._resident_basalt_unstarted()
                if source == "proxy:resident-general":
                    reason = ("cancelled_before_dispatch" if cancel_event is not None and cancel_event.is_set()
                        else "native_inventory_deadline" if relevance_deadline is not None and relevance_deadline.is_expired
                        else "pending_other_work" if self._pending
                        else self._resident_basalt_idle_reason_locked(model) or "resident_admission_changed")
                    result.update(resident_dispatch_stage="admission", resident_dispatch_reason=reason)
                return result
            try:
                job = self._queue_job_locked(
                    model, source=source, execute=execute, priority=priority,
                    background=background, cancel_event=cancel_event, deadline=request_deadline,
                                    execution_resource=execution_resource,
                    cpu_memory_estimate=cpu_memory_estimate,
                    request_context_tokens=request_context_tokens,
                    task_strategy=task_strategy,
                    resident_basalt_context=resident_basalt_context,
                    resident_vision_context=resident_vision_context,
                    stale_resource=stale_resource,
                    **({"queue_for_owned_preprocessing_drain": True}
                       if not background and execution_resource is None
                       and resident_basalt_context is None and resident_vision_context is None
                       and getattr(self, "_shared_preprocessing_gpu_lease", None) else {}),
                )
                job.queue_deadline = (min(request_deadline, job.created_at + queue_timeout_seconds)
                                      if queue_timeout_seconds is not None else request_deadline)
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
                        and not self._foreground_preempting
                        and not self._foreground_can_keep_shared_preprocessing(job)):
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

        queue_deadline = job.queue_deadline or request_deadline
        while not job.done.is_set():
            deadline = (request_deadline if job.started_at and job.started_at <= queue_deadline
                        else queue_deadline)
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
                        self._release_unstarted_gpu_capacity_locked(job)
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
                    if (queue_deadline < request_deadline and job.started_at
                            and job.started_at <= queue_deadline):
                        continue
                    job.caller_timed_out = True
                    self._stats["caller_timeouts"] += 1
                    if job.cancel_event is not None:
                        job.cancel_event.set()
                    state = "running" if job.started_at else "dispatching"
                    if job in self._pending:
                        self._pending.remove(job)
                        self._release_unstarted_gpu_capacity_locked(job)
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
                    job, state, (queue_timeout_seconds if queue_timeout_seconds is not None and deadline < request_deadline else effective_wait_timeout),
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
            if (job.preparation_cancelled_before_dispatch and job.gpu_capacity_lease is None
                    and not job.gpu_outcome_unknown and not job.cpu_outcome_unknown
                    and not job.magnitude_cleanup_pending and not job.magnitude_binding_unknown):
                result.update(operation_not_started=True, request_not_sent=True, cancelled=True,
                              error_code="model_preparation_cancelled", terminal=True, retryable=False)
            if job.preparation_failure is not None:
                result.update(error_code="model_preparation_failed",
                              preparation_failure=dict(job.preparation_failure), terminal=True, retryable=False)
            if job.gpu_outcome_unknown or job.cpu_outcome_unknown:
                result.update(outcome_unknown=True, terminal=True, retryable=False)
                if job.result.get("cleanup_unconfirmed") is True:
                    result["cleanup_unconfirmed"] = True
            elif (getattr(job, "magnitude_job_binding", None) is not None
                  and job.result.get("operation_not_started") is True and job.result.get("request_not_sent") is True):
                result.update(operation_not_started=True, request_not_sent=True, terminal=True, retryable=False)
            elif job.preparation_failure is not None and job.preparation_failure.get("operation_not_started") is True:
                result.update(operation_not_started=True, request_not_sent=True)
                reason = str(job.preparation_failure.get("reason") or "")
                if reason in {"native_plan_ram_reserve_low", "system_physical_ram_reserve_low",
                              "system_commit_reserve_low", "device_vram_reserve_low",
                              "resource_telemetry_unavailable"}:
                    # This attempt ended before dispatch. A later request can
                    # be admitted after resources recover, without consuming
                    # the preprocessing card's inference attempts.
                    result.update(last_admission_state="rejected", last_admission_reason=reason,
                                  retryable=True, retry_after_seconds=max(60.0, self.switch_failure_cooldown))
            elif (not job.started_at and admission.get("state") == "rejected"
                  and admission.get("retryable") is False):
                result.update(operation_not_started=True, terminal=True, retryable=False,
                              error_code=admission.get("reason") or "capacity_admission_rejected")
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
        cpu_memory_estimate = self._cpu_route_memory_estimate(model, background=background)
        with self._cond:
            job = self._queue_job_locked(
                model, source=source, execute=execute, priority=priority, background=background,
                cpu_memory_estimate=cpu_memory_estimate, cancel_event=threading.Event(),
            )
            self._cond.notify_all()
            return job

    @contextmanager
    def auxiliary_foreground(self, deadline: float) -> Iterator[bool]:
        """Give foreground retrieval the same cooperative GPU priority as generation."""
        hook = None
        with self._cond:
            self._auxiliary_foreground_count = getattr(self, "_auxiliary_foreground_count", 0) + 1
            self._last_foreground_activity = time.monotonic()
            self._foreground_generation += 1
            if self._foreground_preempt_hook is not None and not self._foreground_preempting:
                hook = self._foreground_preempt_hook
                self._foreground_preempting = True
                self._background_gpu_lease = True
            self._cond.notify_all()
        try:
            if hook is not None:
                try:
                    threading.Thread(target=self._run_foreground_preempt_hook, args=(hook,),
                                     name="local-ai-preempt", daemon=True).start()
                except Exception:
                    with self._cond:
                        self._foreground_preempting = False
                        self._cond.notify_all()
            with self._cond:
                def draining_shared_preprocessing() -> bool:
                    return (bool(getattr(self, "_shared_preprocessing_yield_requested", False))
                            and bool(getattr(self, "_shared_preprocessing_gpu_lease", None)))
                while self._foreground_preempting or draining_shared_preprocessing():
                    remaining = deadline - time.perf_counter()
                    if remaining <= 0:
                        break
                    self._cond.wait(remaining)
                ready = (not self._foreground_preempting and not self._background_gpu_lease
                         and not draining_shared_preprocessing())
            yield ready
        finally:
            with self._cond:
                self._auxiliary_foreground_count -= 1
                self._last_foreground_activity = time.monotonic()
                self._cond.notify_all()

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
            # Only the owning, drained scheduler can recover its exact fence.
            # Never infer ownership from a timeout, dead PID or missing file.
            with self._cond:
                digest = getattr(self, "_internal_gpu_digest", None)
                since = getattr(self, "_internal_gpu_uncertain_since", None)
                if (not self._internal_gpu_uncertain or record is None or store is None
                        or not digest or current != digest or record.get("token_digest") != digest
                        or since is None or time.monotonic() - since < store.ttl_seconds
                        or self._inflight or self._switching or self._gpu_prepare_in_progress
                        or self._background_gpu_lease or getattr(self, "_native_resize_owner", None) is not None
                        or getattr(self, "_active_dispatched", 0)):
                    return True
                try:
                    if not store.release_expired_internal(digest, record["generation"]):
                        return True
                except OSError:
                    return True
                stop = getattr(self, "_internal_gpu_heartbeat_stop", None)
                if stop is not None:
                    stop.set()
                    self._internal_gpu_heartbeat_stop = None
                self._internal_gpu_digest = None
                self._internal_gpu_uncertain = False
                self._internal_gpu_uncertain_since = None
                self._cond.notify_all()
                return False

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
        if owned is not None:
            # Matching a digest alone cannot establish ownership, and an
            # absent fence does not prove that remaining metadata was released.
            return bool(self._owned_internal_gpu_digest() != owned)
        if store is not None and (store.metadata_path.exists() or store.metadata_path.is_symlink()):
            return True
        return bool(current)

    def _external_gpu_blocks_scheduler(self) -> bool:
        """Legacy or unreadable ownership remains exclusive; budgeted sharing is admitted per job."""
        if getattr(self, "_internal_gpu_uncertain", False) and self._external_gpu_reserved():
            return True
        internal = getattr(self, "_internal_gpu_digest", None)
        store = getattr(self, "_external_gpu_store", None)
        if internal:
            return self._owned_internal_gpu_digest() is None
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
        store = getattr(self, "_external_gpu_store", None)
        if isinstance(digest, str) and store is not None:
            try:
                if store.owns_internal_fence(digest):
                    return digest
            except OSError:
                # An unreadable owner record cannot authorize GPU work.
                return None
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

    def _magnitude_runtime_owner(self) -> Any:
        runtime = getattr(self, "runtime", None)
        return getattr(runtime, "fast", runtime) if self._task_strategy_routing() else runtime

    def _current_magnitude_provider(self) -> Any:
        return getattr(self._magnitude_runtime_owner(), "magnitude", None)

    def _unbound_magnitude_lease(self, job: Job) -> bool:
        """A live child with this lease but no exact job binding is not release authority."""
        lease = job.gpu_capacity_lease
        if lease is None:
            return False
        provider = self._current_magnitude_provider()
        if provider is None:
            return False
        try:
            grant = getattr(provider, "grant", None)
            return (getattr(provider, "service", None) is not None and provider.supports(job.model)
                    and (getattr(grant, "lease_id", None) == lease["lease_id"]
                         or grant is None and getattr(job, "admission", {}).get("native_plan_kv") == "magnitude-native"))
        except (AttributeError, RuntimeError, TypeError, ValueError):
            return getattr(job, "admission", {}).get("native_plan_kv") == "magnitude-native"

    @staticmethod
    def _job_capacity_identity(job: Job) -> tuple[str, str, str] | None:
        lease = job.gpu_capacity_lease
        if lease is None:
            return None
        lease_id, owner, generation = (lease.get("lease_id"), lease.get("owner"), lease.get("generation"))
        if not (isinstance(lease_id, str) and lease_id and isinstance(owner, str) and owner
                and isinstance(generation, str) and generation):
            return None
        return lease_id, owner, generation

    def _magnitude_binding_current(self, job: Job, *, closed: bool = False) -> bool:
        binding = getattr(job, "magnitude_job_binding", None)
        if binding is None:
            return False
        provider, owned, lease_identity = binding
        return (self._job_capacity_identity(job) == lease_identity
                and self._current_magnitude_provider() is provider and provider.route is owned.route
                and (provider.service is None and provider.grant is None and provider.instance is None
                     and provider.native_id is None if closed
                     else provider.service is owned.service and provider.grant is owned.grant))

    def _close_magnitude_job(self, job: Job) -> tuple[bool, bool]:
        """Close outside the scheduler condition, using only the captured generation."""
        binding = getattr(job, "magnitude_job_binding", None)
        if getattr(job, "magnitude_binding_unknown", False):
            return False, True
        if binding is None:
            return False, self._unbound_magnitude_lease(job)
        provider, owned, _lease_identity = binding
        if not self._magnitude_binding_current(job):
            return False, True
        try:
            closed = provider.close_job_cleanup(owned) is True and self._magnitude_binding_current(job, closed=True)
            if closed:
                # Normal loaded-model metadata is cached. Forget this exact
                # closed generation before the next cold preparation; a stale
                # alias would otherwise incorrectly select an exclusive load.
                owner = self._magnitude_runtime_owner()
                if getattr(owner, "magnitude", None) is not provider:
                    return False, True
                invalidate = getattr(owner, "_invalidate_loaded_cache", None)
                if callable(invalidate):
                    invalidate()
        except Exception:
            closed = False
        return closed, not closed

    def _forget_magnitude_owner_locked(self, job: Job, *, closed: bool) -> None:
        owner = getattr(self, "_magnitude_native_owner", None)
        if owner is job:
            self._magnitude_native_owner = None
        if closed and owner is job and getattr(self, "_active_model", None) == job.model:
            self._active_model = None
            if getattr(self, "_verified_resident_model", None) == job.model:
                self._verified_resident_model = None
            self._active_task_strategy = None
            self._active_since = 0.0
            self._active_dispatched = 0
            self._idle_owned_model = None

    def _magnitude_cleanup_failed_locked(self, job: Job) -> None:
        job.gpu_outcome_unknown = True
        job.result.update(success=False, cleanup_unconfirmed=True, outcome_unknown=True,
                          terminal=True, retryable=False)
        self._mark_internal_gpu_uncertain_locked()
        self._forget_magnitude_owner_locked(job, closed=False)


    def _record_preparation_terminal_locked(
        self, job: Job, *, switch_outcome_known: bool,
        native_cleanup_confirmed: bool | None = None,
    ) -> None:
        """Observe the terminal preparation; not a new cleanup or admission decision."""
        lease = job.gpu_capacity_lease
        if lease is None or job.dispatched_at or job.started_at:
            return
        if lease.get("owner") != f"scheduler-job:{job.id}":
            return
        store = getattr(self, "_external_gpu_store", None)
        record = getattr(store, "record_scheduler_preparation_terminal", None)
        if not callable(record):
            return
        failure = job.preparation_failure or {}
        stage = failure.get("stage") or "model_preparation"
        reason = failure.get("reason")
        if native_cleanup_confirmed is not None:
            stage = "cleanup"
            reason = "owned_cleanup_confirmed" if native_cleanup_confirmed else "owned_cleanup_unconfirmed"
        elif not reason:
            reason = "cancelled" if job.preparation_cancelled_before_dispatch else (
                job.admission.get("reason") if job.admission.get("state") == "rejected" else "unclassified_failure"
            )
        # A pre-dispatch failure is not, by itself, proof that native startup
        # never happened or that an owned process was closed.
        unstarted = failure.get("operation_not_started")
        try:
            recorded = record(
                lease, scheduler_started_at=self._started_at, model=job.model, stage=stage, reason=reason,
                operation_not_started=unstarted if type(unstarted) is bool else None,
                outcome_unknown=(not switch_outcome_known or job.gpu_outcome_unknown),
                native_cleanup_confirmed=native_cleanup_confirmed,
            )
        except Exception:
            # Diagnostic persistence must never change existing cleanup/release decisions.
            recorded = False
        if not recorded:
            logging.getLogger(__name__).warning("Scheduler preparation terminal diagnostic unavailable")

    def _finish_abandoned_magnitude_job(self, job: Job, lease: dict[str, Any]) -> None:
        closed, failed = self._close_magnitude_job(job)
        with self._cond:
            confirmed = (not failed and closed and job.gpu_capacity_lease == lease
                         and self._magnitude_binding_current(job, closed=True))
            if job.gpu_capacity_lease == lease:
                self._record_preparation_terminal_locked(job, switch_outcome_known=confirmed,
                                                         native_cleanup_confirmed=confirmed)
            if confirmed:
                self._forget_magnitude_owner_locked(job, closed=True)
            if confirmed and self.release_gpu_capacity_lease(lease["lease_id"], lease["owner"], lease["generation"]):
                job.gpu_capacity_lease = None
            else:
                self._magnitude_cleanup_failed_locked(job)
            job.magnitude_cleanup_pending = False
            self._cond.notify_all()

    def _basalt_preparation_cleanup_identity_locked(
        self, job: Job | None, grant: NativeCapacityGrant | None, exc: Exception, target: str,
    ) -> tuple[str, str, str] | None:
        """Bind native zero-Job proof to the exact current, undispatched capacity owner."""
        if (job is None or grant is None or grant.kv == "magnitude-native"
                or getattr(exc, "native_cleanup_grant", None) is not grant
                or getattr(self, "_preparing_gpu_job", None) is not job
                or job.model != target or grant.model != target or job.dispatched_at or job.started_at
                or job.gpu_outcome_unknown or self._internal_gpu_uncertain):
            return None
        identity = self._job_capacity_identity(job)
        if identity is None or identity[:2] != (grant.lease_id, f"scheduler-job:{job.id}"):
            return None
        try:
            return identity if grant.valid() is True and self._job_capacity_identity(job) == identity else None
        except (AttributeError, KeyError, OSError, RuntimeError, TypeError, ValueError):
            return None

    def _finish_removed_gpu_preparation_locked(self, job: Job, *, switch_outcome_known: bool) -> None:
        confirmed = None
        cleanup = getattr(job, "basalt_preparation_cleanup", None)
        if cleanup is not None:
            grant, identity = cleanup
            try:
                confirmed = (switch_outcome_known and not self._internal_gpu_uncertain
                             and not job.gpu_outcome_unknown and not job.dispatched_at and not job.started_at
                             and grant.model == job.model and identity[:2] == (grant.lease_id, f"scheduler-job:{job.id}")
                             and self._job_capacity_identity(job) == identity and grant.valid() is True
                             and self._job_capacity_identity(job) == identity)
            except (AttributeError, KeyError, OSError, RuntimeError, TypeError, ValueError):
                confirmed = False
            if not confirmed:
                job.gpu_outcome_unknown = True
                self._mark_internal_gpu_uncertain_locked()
                switch_outcome_known = False
        if cleanup is None:
            self._record_preparation_terminal_locked(job, switch_outcome_known=switch_outcome_known)
        else:
            self._record_preparation_terminal_locked(
                job, switch_outcome_known=switch_outcome_known, native_cleanup_confirmed=confirmed)
        if switch_outcome_known:
            self._release_unstarted_gpu_capacity_locked(job)
            if confirmed is True and job.gpu_capacity_lease is not None:
                job.gpu_outcome_unknown = True
                self._mark_internal_gpu_uncertain_locked()

    def _release_unstarted_gpu_capacity_locked(self, job: Job) -> None:
        # Preparation may still use the reservation after the caller leaves.
        lease = job.gpu_capacity_lease
        if lease is None or job is getattr(self, "_preparing_gpu_job", None):
            return
        if getattr(job, "magnitude_cleanup_pending", False):
            return
        if getattr(job, "magnitude_binding_unknown", False):
            self._magnitude_cleanup_failed_locked(job)
            return
        if getattr(job, "magnitude_job_binding", None) is not None:
            # Native worker cleanup can take seconds and its owner guard can
            # acquire this condition. Never perform physical cleanup under it.
            if getattr(self, "_magnitude_native_owner", None) is not job:
                self._magnitude_cleanup_failed_locked(job)
                return
            job.magnitude_cleanup_pending = True
            try:
                threading.Thread(target=self._finish_abandoned_magnitude_job, args=(job, lease),
                                 name="local-ai-magnitude-abandoned", daemon=True).start()
            except Exception:
                job.magnitude_cleanup_pending = False
                self._magnitude_cleanup_failed_locked(job)
            return
        if self._unbound_magnitude_lease(job):
            self._magnitude_cleanup_failed_locked(job)
            return
        if self.release_gpu_capacity_lease(lease["lease_id"], lease["owner"], lease["generation"]):
            job.gpu_capacity_lease = None

    def _defer_or_reject_capacity_locked(self, job: Job, admission: dict[str, Any]) -> bool:
        """Finish a definitive pre-dispatch rejection; defer only transient pressure."""
        job.admission = {key: value for key, value in admission.items() if key != "payload"}
        if admission.get("state") == "rejected" and admission.get("retryable") is False:
            if job in self._pending:
                self._pending.remove(job)
                job.error = f"capacity admission rejected: {admission.get('reason', 'unavailable')}"
                job.finished_at = time.monotonic()
                job.done.set()
                self._cond.notify_all()
            return False
        job.capacity_retry_at = time.monotonic() + 1.0
        return False

    def _ready_native_provider(self) -> BasaltProvider | None:
        from .basalt_provider import BasaltProvider, BasaltProviderRouter
        try:
            owner = getattr(self.runtime, "fast", self.runtime) if self._task_strategy_routing() else self.runtime
            router = owner.basalt
            if not isinstance(router, BasaltProviderRouter):
                return None
            providers = [provider for provider in router._providers.values()
                         if isinstance(provider, BasaltProvider) and provider.runtime.ready is not None]
            return providers[0] if len(providers) == 1 else None
        except (AttributeError, RuntimeError, TypeError, ValueError):
            return None

    def native_auxiliary_capacity_floor(self) -> int:
        """Keep the existing native guard's free reserve; no model/status probe."""
        condition = getattr(self, "_cond", None)
        if condition is None:
            return 0
        with condition:
            provider = self._ready_native_provider()
            if provider is None or provider.route.native.gpu_index != 0:
                return 0
            reserve_mib = provider.route.native.vram_reserve_mib
            if type(reserve_mib) is not int or reserve_mib < 0:
                return 0
            floor = reserve_mib * 1024**2
            jobs = list(getattr(self, "_inflight_jobs", {}).values())
            preparing = getattr(self, "_preparing_gpu_job", None)
            if preparing is not None:
                jobs.append(preparing)
            # Native shared planning leases already include this floor in
            # requested_bytes; do not charge it again to each auxiliary.
            if any(getattr(job, "model", None) == provider.route.logical_model
                   and getattr(job, "gpu_capacity_lease", None) is not None
                   and getattr(job, "admission", {}).get("native_reserved_free_bytes") == floor for job in jobs):
                return 0
            return floor

    def prepare_native_auxiliary_capacity(self, requested_bytes: int) -> dict[str, Any] | None:
        """Resize only an idle owned elastic native model when real CUDA headroom is short."""
        if type(requested_bytes) is not int or requested_bytes <= 0:
            return None
        from .basalt_resource_guard import sample_resources, ResourceTelemetryError
        from .gpu_monitor import gpu_capacity_identity
        from .monotonic_deadline import current_deadline
        from .request_budget import remaining_request_seconds
        deadline = time.monotonic() + 6.0
        request_deadline = current_deadline()
        if request_deadline is not None:
            deadline = min(deadline, request_deadline.deadline)
        remaining = remaining_request_seconds()
        if remaining is not None:
            deadline = min(deadline, time.monotonic() + remaining)
        with self._cond:
            provider = self._ready_native_provider()
            store = self._external_gpu_store
            if (provider is None or store is None or provider.route.logical_model != self._active_model
                    or provider.route.native.gpu_index != 0 or self._inflight or self._switching
                    or self._gpu_prepare_in_progress or self._background_gpu_lease or self._internal_gpu_digest
                    or self._internal_gpu_uncertain or not self._running or time.monotonic() >= deadline
                    or any(not job.background and not job.done.is_set() for job in self._pending)):
                return None
            runtime = provider.runtime
            if (not getattr(runtime, '_elastic_capacity_requested', False)
                    or not runtime.resident_capacity_available(provider.route.native.context)):
                return None
            ready, model, since, generation = runtime.ready, self._active_model, self._active_since, self._foreground_generation
            marker = object()
            self._native_resize_owner = marker
            self._gpu_prepare_in_progress = True
        def idle() -> bool:
            # The dispatcher observes the owned prepare flag under _cond.
            # Recheck the narrow generation without holding the scheduler lock across native I/O.
            return (getattr(self, '_native_resize_owner', None) is marker and self._gpu_prepare_in_progress
                    and not self._inflight and not self._switching and not self._internal_gpu_digest
                    and not self._background_gpu_lease
                    and not self._internal_gpu_uncertain and self._running and self._active_model == model
                    and self._active_since == since and self._foreground_generation == generation
                    and runtime.ready is ready and time.monotonic() < deadline)
        def unreserved() -> dict[str, Any] | None:
            snapshot = store.capacity_snapshot()
            return snapshot if snapshot is not None and snapshot['reservation'] is None else None
        def native_idle_unreserved() -> bool:
            try:
                return idle() and unreserved() is not None
            except OSError:
                return False
        def sample_wire(sample: Any) -> dict[str, Any] | None:
            age = time.monotonic() - sample.sampled_at
            identity = gpu_capacity_identity(sample.gpu_uuid)
            if not 0 <= age <= 2.0 or identity is None or sample.gpu_index != 0:
                return None
            return {'available': True, 'vendor': 'nvidia', 'backend': 'cuda',
                    'vram_total_mb': sample.vram_total_bytes / 1024**2,
                    'vram_available_mb': sample.vram_free_bytes / 1024**2,
                    'sample_age_seconds': age, 'timestamp': time.time() - age,
                    'capacity_gpu_index': sample.gpu_index, 'capacity_gpu_identity': identity}
        try:
            if not native_idle_unreserved():
                return None
            before = sample_resources(provider.route.native.gpu_index)
            guard = getattr(runtime, '_resource_guard', None)
            baseline = getattr(guard, 'baseline', None)
            if (baseline is None or (baseline.gpu_index, baseline.gpu_uuid, baseline.vram_total_bytes) !=
                    (before.gpu_index, before.gpu_uuid, before.vram_total_bytes)):
                return None
            wire = sample_wire(before)
            snapshot = unreserved()
            if wire is None or snapshot is None or not idle():
                return None
            leases = snapshot['leases']
            leased = sum(item['requested_bytes'] for item in leases)
            credit = sum(item.get('resident_bytes', 0) for item in leases
                         if item.get('resident_observed_at', math.inf) <= wire['timestamp'])
            if credit > before.vram_total_bytes - before.vram_free_bytes:
                credit = 0
            desired = provider.route.native.vram_reserve_mib * 1024**2 + requested_bytes + leased - credit
            if desired <= before.vram_free_bytes:
                return wire  # Another release already supplied enough; one normal claim retry.
            reserve_mib = max((desired + 1024**2 - 1) // 1024**2,
                              getattr(runtime, '_elastic_start_reserve_mib', 0),
                              getattr(runtime, '_elastic_last_applied_reserve_mib', 0))
            if reserve_mib * 1024**2 >= before.vram_total_bytes or not native_idle_unreserved():
                return None
            receipt = runtime.request_elastic_vram_reserve(reserve_mib, observed_free_bytes=before.vram_free_bytes,
                                                          deadline=deadline, idle_guard=native_idle_unreserved)
            if (not isinstance(receipt, dict) or receipt.get('status') != 'applied'
                    or receipt.get('reserve_mib') != reserve_mib or not native_idle_unreserved()):
                return None
            after = sample_resources(provider.route.native.gpu_index)
            if ((after.gpu_index, after.gpu_uuid, after.vram_total_bytes) !=
                    (before.gpu_index, before.gpu_uuid, before.vram_total_bytes)
                    or after.vram_free_bytes < desired or after.vram_free_bytes <= before.vram_free_bytes
                    or not native_idle_unreserved()):
                return None
            return sample_wire(after)
        except (ResourceTelemetryError, OSError, ValueError, RuntimeError):
            return None
        finally:
            with self._cond:
                if getattr(self, '_native_resize_owner', None) is marker:
                    self._native_resize_owner = None
                    self._gpu_prepare_in_progress = False
                    self._cond.notify_all()

    def _native_cold_shared_config(self, job: Job) -> Any | None:
        if job.execution_resource is not None or getattr(job, "required_inference_device", None) == "none":
            return None
        return self._native_cold_config_for_model(job.model, background=job.background)

    def _native_cold_config_for_model(self, model: str, *, background: bool) -> Any | None:
        # Magnitude always requires a bound native grant, including when a
        # background job explicitly selects that route. Basalt's native
        # planning contract remains limited to foreground stable routes.
        from .basalt_provider import BasaltProvider

        try:
            owner = getattr(self.runtime, "fast", self.runtime) if self._task_strategy_routing() else self.runtime
            magnitude = getattr(owner, "magnitude", None)
            if magnitude is not None and magnitude.supports(model):
                return magnitude.route
            if background:
                return None
            provider = owner.basalt.provider_for_model(model)
            cfg = provider.route.native
            if (isinstance(provider, BasaltProvider) and provider.supports(model)
                    and provider.runtime.ready is None and cfg.native_profile == "stable" and cfg.gpu_index == 0
                    and type(cfg.vram_cap_bytes) is int and cfg.vram_cap_bytes > 0
                    and type(cfg.vram_reserve_mib) is int and cfg.vram_reserve_mib > 0):
                return cfg
        except (AttributeError, RuntimeError, TypeError, ValueError):
            pass
        return None

    def _claim_native_planning_capacity(self, job: Job, cfg: Any, admission: dict[str, Any]) -> bool:
        store = getattr(self, "_external_gpu_store", None)
        total, available, sampled_at = (admission.get(key) for key in (
            "vram_budget_bytes", "vram_available_bytes", "vram_sample_timestamp"))
        internal = self._owned_internal_gpu_digest()
        # Magnitude's job-owned native generation may depend on the exact
        # existing scheduler fence during an ordinary resident-model switch.
        # Other native shared-fit routes retain their unreserved-only contract.
        if (store is None or (internal is not None and cfg.kv != "magnitude-native")
                or (getattr(self, "_internal_gpu_digest", None) is not None and internal is None)
                or type(total) is not int or type(available) is not int
                or not isinstance(sampled_at, (int, float)) or isinstance(sampled_at, bool) or not math.isfinite(sampled_at)
                or not 0 <= time.time() - sampled_at <= _MAX_GPU_CAPACITY_SAMPLE_AGE_SECONDS
                or type(admission.get("capacity_gpu_index")) is not int or admission["capacity_gpu_index"] != cfg.gpu_index
                or not isinstance(admission.get("capacity_gpu_identity"), str)):
            return False
        try:
            snapshot = (store.capacity_snapshot(expected_internal_digest=internal)
                        if internal is not None else store.capacity_snapshot())
        except OSError:
            return False
        if snapshot is None or snapshot["reservation"] is not None:
            return False
        leases = snapshot["leases"]
        if internal is not None and leases:
            # This is an exclusive old-model transition, not authority to
            # evict a model protected by another dependent capacity lease.
            return False
        leased = sum(item["requested_bytes"] for item in leases)
        credit = sum(item.get("resident_bytes", 0) for item in leases
                     if item.get("capacity_gpu_identity") == admission["capacity_gpu_identity"]
                     and item.get("resident_observed_at", math.inf) <= sampled_at)
        if credit > total - available:
            credit = 0
        reserve = cfg.vram_reserve_mib * 1024**2
        # Include the native reserve in this lease, so even ordinary existing
        # acquisition paths keep it unavailable for another model's growth.
        bound = min(cfg.vram_cap_bytes + reserve, total - leased, available - leased + credit)
        if bound <= reserve:
            return False
        try:
            lease = store.acquire_capacity_lease(owner=f"scheduler-job:{job.id}",
                requested_bytes=bound, total_bytes=total, available_bytes=available,
                require_unreserved=internal is None, free_sample_timestamp=sampled_at,
                capacity_gpu_identity=admission["capacity_gpu_identity"],
                **({"expected_internal_digest": internal} if internal is not None else {}))
        except (OSError, ValueError):
            return False
        if lease is None:
            return False
        job.gpu_capacity_lease = lease
        job.admission = {**admission, "native_shared_plan": True,
            "native_model_budget_bytes": bound - reserve, "native_reserved_free_bytes": reserve,
            "native_plan_context_tokens": cfg.context, "native_plan_kv": cfg.kv}
        job.capacity_retry_at = 0.0
        return True

    def _native_capacity_grant(self, job: Job | None) -> NativeCapacityGrant | None:
        if job is None or job.admission.get("native_shared_plan") is not True or job.gpu_capacity_lease is None:
            return None
        from .basalt_capacity import NativeCapacityGrant, NATIVE_ELASTIC_STARTUP_HEADROOM_BYTES

        store = self._external_gpu_store
        if store is None:
            return None
        reserve = job.admission["native_reserved_free_bytes"]
        budget = job.admission["native_model_budget_bytes"]
        lease = job.gpu_capacity_lease
        internal = self._owned_internal_gpu_digest() if lease.get("reservation_generation") is not None else None
        if (lease.get("reservation_generation") != (f"internal:{internal}" if internal is not None else None)
                or (internal is not None and job.admission.get("native_plan_kv") != "magnitude-native")):
            return None
        from .gpu_monitor import gpu_capacity_identity
        def bind(planned_bytes: int, sample: Any, *, startup_headroom_bytes: int = 0) -> bool:
            assert job is not None
            model_bytes = planned_bytes
            age = time.monotonic() - sample.sampled_at
            if (type(model_bytes) is not int or not 0 < model_bytes <= budget
                    or type(startup_headroom_bytes) is not int
                    or startup_headroom_bytes not in (0, NATIVE_ELASTIC_STARTUP_HEADROOM_BYTES)
                    or model_bytes + startup_headroom_bytes > budget or not 0 <= age <= 2.0
                    or sample.gpu_index != job.admission["capacity_gpu_index"]
                    or gpu_capacity_identity(sample.gpu_uuid) != job.admission["capacity_gpu_identity"]
                    or sample.vram_total_bytes != job.admission["vram_budget_bytes"]):
                return False
            with self._cond:
                if job.gpu_capacity_lease != lease or getattr(self, "_preparing_gpu_job", None) is not job:
                    return False
                try:
                    if internal is not None and self._owned_internal_gpu_digest() != internal:
                        return False
                    updated = store.bind_scheduler_native_capacity_lease(lease, model_bytes + startup_headroom_bytes + reserve,
                        total_bytes=sample.vram_total_bytes, available_bytes=sample.vram_free_bytes,
                        free_sample_timestamp=time.time() - age,
                        capacity_gpu_identity=gpu_capacity_identity(sample.gpu_uuid),
                        **({"expected_internal_digest": internal} if internal is not None else {}))
                except (OSError, ValueError):
                    return False
                if updated is None:
                    return False
                assert job is not None
                job.gpu_capacity_lease = updated
                job.admission["native_planned_vram_bytes"] = model_bytes
                job.admission["native_startup_headroom_bytes"] = startup_headroom_bytes
                job.admission["native_bound_vram_bytes"] = model_bytes + startup_headroom_bytes
                return True
        def valid() -> bool:
            assert job is not None
            with self._cond:
                current = job.gpu_capacity_lease
                if (current is None or any(current.get(key) != lease.get(key) for key in
                        ("lease_id", "owner", "generation", "reservation_generation"))
                        or (internal is not None and self._owned_internal_gpu_digest() != internal)):
                    return False
                try:
                    snapshot = (store.capacity_snapshot(expected_internal_digest=internal)
                                if internal is not None else store.capacity_snapshot())
                except OSError:
                    return False
                if (internal is not None and getattr(self, "_preparing_gpu_job", None) is job
                        and (snapshot is None or snapshot["leases"] != [current])):
                    return False
                return bool(snapshot and any(
                    item.get("lease_id") == current.get("lease_id")
                    and item.get("owner") == current.get("owner")
                    and item.get("generation") == current.get("generation")
                    and item.get("reservation_generation") == current.get("reservation_generation")
                    for item in snapshot.get("leases", [])))

        return NativeCapacityGrant(job.model, job.admission["native_plan_context_tokens"],
            job.admission["native_plan_kv"], budget, reserve, lease["lease_id"], bind, valid)

    def _claim_job_capacity(self, job: Job) -> bool:
        if job.done.is_set():
            return False
        # A queue-only drain must also pass the ordinary capacity claim at
        # the owning dispatch/prepare selection, not just at eligibility.
        if not self._owned_preprocessing_drain_ready_locked(job, time.monotonic()):
            return False
        if job.execution_resource is not None:
            admission = self._claim_cpu_execution(job.execution_resource, preprocessing=job.source.startswith("preprocess:"))
            job.admission = {key: value for key, value in admission.items() if key != "payload"}
            if admission.get("state") != "accepted":
                return self._defer_or_reject_capacity_locked(job, admission)
            job.capacity_retry_at = 0.0
            return True
        if any(record.get("outcome_unknown") for record in getattr(self, "_cpu_model_leases", {}).values()):
            return self._defer_or_reject_capacity_locked(
                job, {"state": "rejected", "reason": "cpu_outcome_unknown", "retryable": False})
        if job.required_inference_device == "none":
            # A route can become CPU-only after the initial estimate. Never
            # treat a missing estimate as an admitted cold CPU allocation.
            admission = self._cpu_route_memory_admission(
                job.model, job.cpu_memory_estimate if job.cpu_memory_estimate is not None else {"unavailable": True},
                task_strategy=job.task_strategy, background=job.background,
            )
            job.admission.update(admission)
            if admission.get("state") == "rejected":
                return self._defer_or_reject_capacity_locked(job, admission)
            job.capacity_retry_at = 0.0
            return True
        store = getattr(self, "_external_gpu_store", None)
        native_cfg = self._native_cold_shared_config(job)
        if store is None and native_cfg is not None:
            return self._defer_or_reject_capacity_locked(job, {
                "state": "rejected", "reason": "native_capacity_store_unavailable", "retryable": False})
        if store is None or (native_cfg is None and not self._capacity_sharing_active()):
            if (getattr(job, "owned_preprocessing_drain_sample", None) is not None
                    and not self._owned_preprocessing_drain_store_ready_locked(job)):
                job.capacity_retry_at = time.monotonic() + 1.0
                return False
            job.capacity_retry_at = 0.0
            job.capacity_estimate_required = False
            return True
        now = time.monotonic()
        if job.capacity_retry_at > now:
            return False
        if job.gpu_capacity_lease is not None:
            return True
        admission = self._admission(
            background=job.background, model=job.model, wait_for_sample=False,
            task_strategy=job.task_strategy,
        )
        job.capacity_estimate_required = (
            admission.get("state") in {"accepted", "degraded"}
            and admission.get("vram_admission") in {"unknown", "deferred"}
            and admission.get("vram_estimate_source") == "unknown"
        )
        if (native_cfg is not None and admission.get("state") in {"accepted", "degraded"}
                and admission.get("vram_admission") in {"adaptive", "admitted", "deferred"}):
            if self._claim_native_planning_capacity(job, native_cfg, admission):
                return True
            # An exclusive fence cannot supply the native capacity grant.
            # Wait for an exact device sample and a bound planning lease.
            # The transient capacity drain/defer path owns recovery.
            admission = {**admission, "vram_admission": "adaptive"}
        if (admission.get("state") not in {"accepted", "degraded"}
                or admission.get("vram_admission") != "admitted"):
            if (not job.background and getattr(self, "_shared_preprocessing_gpu_lease", None)
                    and self._shared_preprocessing_capacity_unavailable(admission)
                    and not getattr(self, "_shared_preprocessing_yield_requested", False)
                    and not self._foreground_preempting and self._foreground_preempt_hook is not None):
                # Capacity can change after initial submission. Request the
                # same owned drain hook without blocking the dispatcher lock.
                self._foreground_preempting = True
                self._background_gpu_lease = True
                try:
                    threading.Thread(target=self._run_foreground_preempt_hook,
                        args=(self._foreground_preempt_hook,), name="local-ai-preempt", daemon=True).start()
                except Exception:
                    self._foreground_preempting = self._background_gpu_lease = False
            return self._defer_or_reject_capacity_locked(job, admission)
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
        sampled_at = admission.get("vram_sample_timestamp")
        gpu_identity = admission.get("capacity_gpu_identity")
        gpu_index = admission.get("capacity_gpu_index")
        if sampled_at is not None and (
            type(sampled_at) not in (int, float) or not math.isfinite(sampled_at)
            or not 0 <= time.time() - sampled_at <= _MAX_GPU_CAPACITY_SAMPLE_AGE_SECONDS
        ):
            job.capacity_retry_at = now + 1.0
            return False
        bound_sample = (
            sampled_at is not None and type(gpu_index) is int and gpu_index >= 0
            and isinstance(gpu_identity, str) and re.fullmatch(r"[a-f0-9]{64}", gpu_identity) is not None
        )
        if not bound_sample:
            # Without an exact device/time binding, no outstanding lease can
            # be credited as already allocated. Bound their sum by measured free.
            total = min(total, available)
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
                # The atomic store distinguishes pending claims from verified
                # residency credit on this exact sample. Do not spend one
                # measured free pool twice across concurrent owners.
                **({"free_sample_timestamp": sampled_at, "capacity_gpu_identity": gpu_identity} if bound_sample else {}),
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
            return self._owned_internal_gpu_digest() == self._internal_gpu_digest
        if getattr(self, "_external_gpu_token", None):
            return False
        digest = hashlib.sha256(secrets.token_bytes(32)).hexdigest()
        store = getattr(self, "_external_gpu_store", None)
        if store is not None:
            try:
                claimed = store.claim_internal(digest)
            except OSError:
                return False
            if not claimed:
                return False
            self._internal_gpu_digest = digest
            self._start_internal_gpu_heartbeat(digest, store)
            return True
        # Internal work requires a durable owner record.
        return False

    def _start_internal_gpu_heartbeat(self, digest: str, store: Any) -> None:
        stop = threading.Event()
        self._internal_gpu_heartbeat_stop = stop
        try:
            ttl = float(store.ttl_seconds)
        except (TypeError, ValueError):
            ttl = 60.0
        interval = min(ttl / 3.0, 20.0) if math.isfinite(ttl) and ttl > 0 else 20.0

        def keepalive() -> None:
            while not stop.wait(interval):
                with self._cond:
                    # Once execution reports an unknown outcome, stop the lease
                    # heartbeat. The scheduler's idle expiry path keeps admissions
                    # fenced until TTL, then clears stale in-memory state.
                    if (self._internal_gpu_digest != digest or self._internal_gpu_uncertain
                            or not self._running):
                        return
                try:
                    renewed = store.renew_internal(digest)
                except OSError:
                    renewed = False
                if renewed:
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
        store = getattr(self, "_external_gpu_store", None)
        if store is None:
            return False
        try:
            released = store.release_internal(digest)
        except OSError:
            return False
        if not released:
            return False
        heartbeat_stop = getattr(self, "_internal_gpu_heartbeat_stop", None)
        if heartbeat_stop is not None:
            heartbeat_stop.set()
            self._internal_gpu_heartbeat_stop = None
        self._internal_gpu_digest = None
        self._cond.notify_all()
        return True

    def acquire_background_gpu(self, min_idle_seconds: float, *, require_new: bool = False) -> bool:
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
                return not require_new
            if require_new and (not self._running or self._foreground_preempting
                    or self._external_gpu_path is None or self._external_gpu_store is None):
                return False
            if self._switching or self._inflight or self._pending or getattr(self, '_native_resize_owner', None) is not None:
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
                        or not isinstance(snapshot.get("errors"), dict) or snapshot["errors"]
                        or not isinstance(snapshot.get("models"), list)):
                    raise RuntimeError("model inventory incomplete")
                if snapshot.get("backend_available") is not True:
                    # The auxiliary-only profile may deliberately have no
                    # foreground model provider. A complete inventory with
                    # zero configured backends is different from an outage.
                    # Do not waive strict inventory for a configured, offline
                    # or borrowed foreground endpoint.
                    llama_config = self.config.get("llama_cpp", {})
                    llama_mode = llama_config.get("mode")
                    llama_models = llama_config.get("models")
                    no_configured_foreground_llama = (
                        llama_mode == "off"
                        or (llama_mode == "auto" and isinstance(llama_models, dict) and not llama_models)
                    )
                    no_foreground_backend = (
                        self.config.get("ollama", {}).get("enabled") is False
                        and no_configured_foreground_llama
                        and self.config.get("basalt", {}).get("enabled", False) is False
                        and self.config.get("smart_ollama", {}).get("enabled", False) is False
                    )
                    if not (no_foreground_backend and active is None
                            and snapshot.get("backend_available") is False
                            and snapshot.get("backends") == {} and not snapshot["models"]):
                        raise RuntimeError("model inventory incomplete")
                rows = snapshot["models"]
                if any(not isinstance(row, dict) or not isinstance(row.get("name"), str)
                       or not row["name"].strip() for row in rows):
                    raise RuntimeError("model inventory malformed")
                return [row for row in rows if isinstance(row, dict)]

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
                    and (not require_new or (self._running and not self._foreground_preempting
                        and not self._internal_gpu_uncertain and self._owned_internal_gpu_digest() is not None))
                )
                if clean:
                    self._active_model = None
                    self._active_task_strategy = None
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
        freshness_reason = _gpu_telemetry_freshness_reason(resource)
        if freshness_reason is not None:
            return {"state": "rejected", "reason": freshness_reason}
        capacity = _gpu_capacity_bytes(resource)
        if capacity is None:
            return {"state": "rejected", "reason": "vram_telemetry_unavailable"}
        total_bytes, available_bytes = capacity
        device_available_bytes = available_bytes
        preprocessing_owner = owner.startswith("preprocess-runtime:")
        denial_reason = "insufficient_capacity"
        opencode_shared = opencode_has_priority() and owner.startswith(("laya-runtime:", "preprocess-runtime:"))
        if opencode_shared:
            from .gpu_sharing import sharing_budget

            budget = sharing_budget(resource, self.config)
            if budget is None or (requested_bytes > budget[1] and not preprocessing_owner):
                return {"state": "rejected", "reason": "opencode_gpu_headroom"}
            total_bytes, available_bytes = min(budget), budget[1]
            if requested_bytes > available_bytes:
                denial_reason = "opencode_gpu_headroom"
        native_floor = (max(0, self.native_auxiliary_capacity_floor() - (device_available_bytes - available_bytes))
                        if owner.startswith(("preprocess-runtime:", "laya-runtime:")) else 0)
        sample_timestamp = resource.get("sample_timestamp")
        if sample_timestamp is not None and (
            isinstance(sample_timestamp, bool) or not isinstance(sample_timestamp, (int, float))
            or not math.isfinite(sample_timestamp)
            or not 0 <= time.time() - sample_timestamp <= _MAX_GPU_CAPACITY_SAMPLE_AGE_SECONDS
        ):
            return {"state": "rejected", "reason": "vram_telemetry_stale"}
        bound_sample = (
            not opencode_shared and isinstance(resource.get("capacity_gpu_identity"), str)
            and bool(resource["capacity_gpu_identity"]) and sample_timestamp is not None
        )
        if not bound_sample:
            # Without a device-bound sample, residency credit cannot be trusted.
            # Conservatively bound all outstanding leases by measured free memory.
            total_bytes = min(total_bytes, available_bytes)
        if available_bytes <= 0 or native_floor > available_bytes:
            return {"state": "rejected", "reason": "insufficient_capacity"}
        try:
            internal = self._owned_internal_gpu_digest()
            snapshot, detail = store.capacity_snapshot_with_reason(expected_internal_digest=internal)
            if snapshot is None:
                return {"state": "rejected", "reason": "gpu_capacity_unknown", "detail": detail}
            reservation = snapshot["reservation"]
            if preprocessing_owner:
                # The native planner gets a bounded current capacity estimate,
                # never a lease on a rejected full-model placement. Its final
                # measured plan must still acquire the exact generation lease.
                fit_budget = min(max(0, available_bytes - native_floor), max(0, total_bytes - native_floor - sum(
                    item["requested_bytes"] for item in snapshot["leases"])))
                if requested_bytes > fit_budget:
                    return {"state": "rejected", "reason": denial_reason,
                            "fit_budget_bytes": fit_budget, "device_available_bytes": device_available_bytes}
            with self._cond:
                # An owned fence can still represent an unconfirmed worker. Never
                # grant another consumer capacity while its outcome is unknown.
                if self._internal_gpu_uncertain:
                    return {"state": "rejected", "reason": "gpu_outcome_unknown"}
                preparing = getattr(self, "_preparing_gpu_job", None)
                preparation_lease = getattr(preparing, "gpu_capacity_lease", None)
                if (internal is not None and preparing is not None and preparation_lease is not None
                        and preparing.admission.get("native_plan_kv") == "magnitude-native"
                        and preparation_lease.get("reservation_generation") == f"internal:{internal}"):
                    return {"state": "rejected", "reason": "foreground_model_preparing"}
                lease = store.acquire_capacity_lease(
                    owner=owner.strip(), requested_bytes=requested_bytes,
                    total_bytes=total_bytes, available_bytes=available_bytes,
                    expected_reservation_generation=(
                        reservation["generation"] if reservation is not None else None
                    ),
                    expected_internal_digest=internal,
                    **({"protected_free_bytes": native_floor} if native_floor else {}),
                    **({"free_sample_timestamp": sample_timestamp,
                        "capacity_gpu_identity": resource["capacity_gpu_identity"]} if bound_sample else {}),
                )
        except (OSError, ValueError):
            return {"state": "rejected", "reason": "gpu_capacity_unknown", "detail": "capacity_store_error"}
        if lease is None:
            return {"state": "rejected", "reason": "insufficient_capacity"}
        return {"state": "admitted", **lease, "opencode_shared": opencode_shared}

    def release_gpu_capacity_lease(self, lease_id: str, owner: str, generation: str) -> bool:
        store = getattr(self, "_external_gpu_store", None)
        if store is None:
            return False
        try:
            return bool(store.release_capacity_lease(lease_id, owner, generation))
        except OSError:
            return False

    def _preprocessing_gpu_admission_blocked_locked(self) -> bool:
        native_owner = getattr(self, "_magnitude_native_owner", None)
        return bool(self._switching or self._gpu_prepare_in_progress or self._foreground_preempting
                    or (native_owner is not None and native_owner.magnitude_cleanup_pending)
                    or self._background_gpu_lease or getattr(self, "_shared_preprocessing_gpu_lease", None)
                    or any(not job.background and not self._resident_foreground_admission(job.admission)
                           for job in self._pending if job.execution_resource is None))

    def _preprocessing_gpu_sample_fence_locked(self) -> tuple[Any, ...]:
        return (self._foreground_generation, self._active_model, self._active_since,
                self._internal_gpu_digest, self._external_gpu_generation)

    def acquire_preprocessing_gpu_capacity(self, owner: str, requested_bytes: int) -> dict[str, Any]:
        """Share actual GPU headroom without unloading foreground inventory."""
        if not owner.startswith("preprocess-runtime:"):
            raise ValueError("invalid preprocessing capacity owner")
        with self._cond:
            if self._preprocessing_gpu_admission_blocked_locked():
                return {"state": "rejected", "reason": "foreground_model_preparing"}
            sample_fence = self._preprocessing_gpu_sample_fence_locked()

        # An expired nonblocking cache read starts a probe and reports stale
        # until it finishes. Join that authoritative sample once, outside the
        # scheduler lock, rather than repeatedly rejecting the first caller.
        resource = self._resource_status()
        if (resource.get("telemetry_error") == "sample_pending"
                or _gpu_telemetry_freshness_reason(resource) == "vram_telemetry_stale"):
            resource = self._wait_for_pending_gpu_sample(resource, _SHARED_GPU_SAMPLE_WAIT_SECONDS,
                                                        refresh_stale=True, join_pending_only=True)
            freshness_reason = _gpu_telemetry_freshness_reason(resource)
            if freshness_reason is not None or _gpu_capacity_bytes(resource) is None:
                return {"state": "rejected", "reason": freshness_reason or "vram_telemetry_unavailable"}

        with self._cond:
            if (self._preprocessing_gpu_admission_blocked_locked()
                    or self._preprocessing_gpu_sample_fence_locked() != sample_fence):
                return {"state": "rejected", "reason": "foreground_model_preparing"}
            # Re-read the current nonblocking cache before the existing atomic
            # generation-bound reservation; do not admit an aged pre-lock sample.
            lease = self.acquire_gpu_capacity_lease(owner, requested_bytes)
            if lease.get("state") == "admitted":
                self._shared_preprocessing_gpu_lease = lease
                self._shared_preprocessing_yield_requested = False
                self._cond.notify_all()
            return lease

    def reconcile_preprocessing_gpu_capacity(
        self, lease: dict[str, Any], resident_bytes: int, observed_at: float,
    ) -> dict[str, Any] | None:
        with self._cond:
            if lease != getattr(self, "_shared_preprocessing_gpu_lease", None):
                return None
            store = self._external_gpu_store
            if store is None:
                return None
            try:
                updated = store.reconcile_preprocessing_capacity_lease(lease, resident_bytes, observed_at)
            except OSError:
                return None
            if updated is None:
                return None
            # Keep the original scheduler metadata and release authority.
            self._shared_preprocessing_gpu_lease = {**lease, **updated}
            if "capacity_gpu_identity" not in updated:
                self._shared_preprocessing_gpu_lease.pop("capacity_gpu_identity", None)
            self._cond.notify_all()
            return self._shared_preprocessing_gpu_lease

    def release_preprocessing_gpu_capacity(self, lease: dict[str, Any]) -> bool:
        with self._cond:
            if lease != getattr(self, "_shared_preprocessing_gpu_lease", None):
                return False
            if not self.release_gpu_capacity_lease(lease["lease_id"], lease["owner"], lease["generation"]):
                return False
            self._shared_preprocessing_gpu_lease = None
            self._shared_preprocessing_yield_requested = False
            self._cond.notify_all()
            return True

    @staticmethod
    def _resident_foreground_admission(admission: dict[str, Any]) -> bool:
        return (admission.get("vram_admission") == "admitted"
                and admission.get("vram_incremental_required_bytes") == 0
                and admission.get("vram_estimate_source") in {"resident", "resident_basalt"})

    def _foreground_can_keep_shared_preprocessing(self, job: Job) -> bool:
        # A verified zero-increment resident request need not wait for the
        # separate preprocessing runner's potentially slow cold startup.
        return bool(getattr(self, "_shared_preprocessing_gpu_lease", None)
                    and not self._background_gpu_lease
                    and self._resident_foreground_admission(job.admission))

    @staticmethod
    def _shared_preprocessing_capacity_unavailable(admission: dict[str, Any]) -> bool:
        required = admission.get("vram_incremental_required_bytes")
        available = admission.get("vram_admission_budget_bytes")
        state = admission.get("vram_admission")
        if state in {"admitted", "not_required"}:
            return False
        return (state in {"unknown", "adaptive", "deferred"}
                or (state == "rejected" and (type(required) is not int or type(available) is not int
                                              or required > available)))

    def foreground_shared_capacity_needs_drain(self) -> bool:
        with self._cond:
            if not getattr(self, "_shared_preprocessing_gpu_lease", None):
                return False
            if getattr(self, "_auxiliary_foreground_count", 0):
                self._shared_preprocessing_yield_requested = True
                return True
            for job in self._pending:
                if job.background or job.execution_resource is not None:
                    continue
                # Read live admission again after any preprocessing cold load.
                # Unknown fit must not strand a new foreground route: drain
                # accepted background work, then allow its own admission.
                admission = self._admission(background=False, model=job.model,
                    task_strategy=job.task_strategy, wait_for_sample=False)
                if (admission.get("state") in {"accepted", "degraded"}
                        and admission.get("vram_admission") == "adaptive"
                        and self._native_cold_shared_config(job) is not None):
                    continue  # The exact atomic native claim/plan decides first.
                if self._shared_preprocessing_capacity_unavailable(admission):
                    self._shared_preprocessing_yield_requested = True
                    return True
            return False

    def release_external_gpu(self, token: str) -> bool:
        import secrets

        with self._cond:
            current = self._external_gpu_token
            if not isinstance(token, str) or not token.isascii() or current is None or current == _INVALID_EXTERNAL_RESERVATION:
                return False
            digest = hashlib.sha256(token.encode("ascii")).hexdigest()
            if (self._external_gpu_path is None or not secrets.compare_digest(current, digest)
                    or _read_external_reservation(self._external_gpu_path) != current):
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
            return bool(store.renew(digest, generation, state=state))

    def release_expired_external_gpu(self, generation: str, *, consent: bool, audit_reason: str) -> bool:
        """Release an expired idle lease after explicit operator consent."""
        store = getattr(self, "_external_gpu_store", None)
        if store is None:
            return False
        released = bool(store.release_with_consent(generation, consent=consent, audit_reason=audit_reason))
        if released:
            with self._cond:
                if getattr(self, "_external_gpu_generation", None) == generation:
                    self._external_gpu_generation = None
                    self._external_gpu_token = None
                    self._external_gpu_owned = False
                self._cond.notify_all()
        return released

    def exclusive_background_gpu_generation(self) -> str | None:
        """Current real durable exclusive lease; never expose it externally."""
        with self._cond:
            if (not self._running or not self._background_gpu_lease or self._internal_gpu_uncertain):
                return None
            return self._owned_internal_gpu_digest()

    def release_background_gpu(self, *, expected_internal_digest: str | None = None) -> bool:
        with self._cond:
            if expected_internal_digest is not None and (
                    not self._background_gpu_lease or self._internal_gpu_uncertain
                    or self._owned_internal_gpu_digest() != expected_internal_digest):
                return False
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
            return bool(getattr(self, "_auxiliary_foreground_count", 0) or self._external_gpu_reserved() or self._capacity_sharing_active() or foreground_inflight > 0 or foreground_ready or self._switching)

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

    @staticmethod
    def _cpu_cgroup_available_bytes(available: Any) -> int | None:
        """Bound CPU admission by the tightest Linux cgroup memory limit."""
        if type(available) is not int or available < 0:
            return None
        if not sys.platform.startswith("linux"):
            return available
        from .hardware import linux_cgroup_headroom_bytes

        try:
            readable, headroom = linux_cgroup_headroom_bytes()
        except (OSError, ValueError):
            return None
        if readable is not True:
            return None
        if headroom is None:
            return available
        if type(headroom) is not int or headroom < 0:
            return None
        return min(available, headroom)

    def _cpu_resource_status(self) -> dict[str, Any]:
        provider = getattr(self.runtime, "cpu_resource_status", None)
        if callable(provider):
            try:
                result = provider()
                if not isinstance(result, dict):
                    return {}
                result = dict(result)
            except Exception:
                return {}
        else:
            result = None
        from .hardware import _memory_bytes, _windows_commit_available_bytes
        if result is not None:
            try:
                commit_available = _windows_commit_available_bytes()
            except Exception:
                return {**result, "available": False, "telemetry_error": "memory_commit_unavailable"}
            if os.name == "nt" and commit_available is None:
                return {**result, "available": False, "telemetry_error": "memory_commit_unavailable"}
            available_memory = self._cpu_cgroup_available_bytes(result.get("memory_available_bytes"))
            if available_memory is None:
                return {**result, "available": False, "telemetry_error": "memory_cgroup_unavailable"}
            if commit_available is not None:
                if (type(commit_available) is not int or commit_available < 0
                        or type(available_memory) is not int or available_memory < 0):
                    return {**result, "available": False, "telemetry_error": "memory_commit_unavailable"}
                result["memory_physical_available_bytes"] = available_memory
                result["memory_commit_available_bytes"] = commit_available
                result["memory_available_bytes"] = min(available_memory, commit_available)
            else:
                result["memory_physical_available_bytes"] = available_memory
                result["memory_commit_available_bytes"] = None
                result["memory_available_bytes"] = available_memory
            return dict(result)
        # GPU free-memory readings cannot stand in for system RAM or CPU load.
        # Native counters need two recent samples before they establish capacity.
        # Sample and update under the same lock. Concurrent requests must
        # never publish an older counter snapshot after a newer one.
        with self._cpu_sample_lock:
            counters = _cpu_time_counters()
            if counters is None:
                self._cpu_sample_previous = None
                self._cpu_sample_usage = None
                return {}
            now = time.monotonic()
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
        physical_available_memory = available_memory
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
        available_memory = self._cpu_cgroup_available_bytes(available_memory)
        if available_memory is None:
            return {"available": False, "telemetry_error": "memory_cgroup_unavailable"}
        try:
            commit_available_memory = _windows_commit_available_bytes()
        except Exception:
            return {"available": False, "telemetry_error": "memory_commit_unavailable"}
        if os.name == "nt" and commit_available_memory is None:
            return {"available": False, "telemetry_error": "memory_commit_unavailable"}
        if commit_available_memory is not None:
            if type(commit_available_memory) is not int or commit_available_memory < 0:
                return {"available": False, "telemetry_error": "memory_commit_unavailable"}
            available_memory = min(available_memory, commit_available_memory)
        cores = os.cpu_count() or 0
        try:
            if sys.platform != "win32":
                cores = min(cores, len(os.sched_getaffinity(0)))
        except (AttributeError, OSError):
            pass
        return {
            "available": True, "sample_age_seconds": max(0.0, time.monotonic() - sampled[0]), "telemetry_stale": False,
            "cpu_usage_percent": sampled[1],
            "logical_cores": cores, "memory_total_bytes": total_memory,
            "memory_available_bytes": available_memory,
            "memory_physical_available_bytes": physical_available_memory,
            "memory_commit_available_bytes": commit_available_memory,
        }

    def prime_cpu_resource_status(
        self, *, deadline: float | None = None, should_stop: Callable[[], bool] | None = None,
    ) -> dict[str, Any]:
        """Collect one real CPU delta without outliving the caller's budget."""
        provider = getattr(getattr(self, "runtime", None), "cpu_resource_status", None)
        first = provider() if callable(provider) else self._cpu_resource_status()
        if first.get("available") is True or (should_stop is not None and should_stop()):
            return first
        if callable(provider):
            # An external provider must explicitly identify a pending sample.
            if first.get("telemetry_error") != "sample_pending":
                return first
        elif getattr(self, "_cpu_sample_previous", None) is None:
            # No native counters were obtained, so waiting cannot produce a delta.
            return first
        now = time.monotonic()
        end = min(now + 0.15, deadline) if deadline is not None else now + 0.15
        # Native counters need at least 50 ms between snapshots.
        if end - now < 0.05:
            return first
        while True:
            if should_stop is not None and should_stop():
                return first
            remaining = end - time.monotonic()
            if remaining <= 0:
                break
            time.sleep(min(0.05, remaining))
        if should_stop is not None and should_stop():
            return first
        return provider() if callable(provider) else self._cpu_resource_status()

    @staticmethod
    def _cpu_execution_key(resource: Mapping[str, Any] | None) -> str:
        if resource is None:
            return ""
        identity = {key: resource.get(key) for key in (
            "model", "provider", "model_digest", "device", "runtime_version", "route_kind",
            "provider_settings_hash", "execution_settings_hash", "required_memory_bytes", "cpu_threads",
        )}
        identity["context_tokens"] = resource["payload"]["options"]["num_ctx"]
        return hashlib.sha256(json.dumps(identity, sort_keys=True, separators=(",", ":")).encode()).hexdigest()

    def _validated_execution_resource(self, model: str, value: Any) -> dict[str, Any] | None:
        """Accept only an explicit current CPU route, never a model/profile guess."""
        if value is None:
            return None
        from .model_capability_matrix import execution_settings_identity

        if isinstance(value, Mapping) and value.get("route_kind") == "runtime_cpu":
            payload = value.get("payload")
            options = payload.get("options") if isinstance(payload, Mapping) else None
            digest = value.get("model_digest")
            if (not isinstance(payload, Mapping) or value.get("device_kind") != "cpu" or value.get("provider") != "ollama"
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

        if not isinstance(value, Mapping) or value.get("route_kind") != "managed_native_cpu":
            raise ValueError("unsupported CPU execution resource")
        required = ("model_digest", "device", "runtime_version", "provider_settings_hash", "execution_settings_hash")
        if (value.get("device_kind") != "cpu" or value.get("provider") != "llama.cpp-cpu"
                or value.get("model") != model
                or any(not isinstance(value.get(key), str) or not 0 < len(value[key]) <= 256 or "\0" in value[key]
                       for key in required)
                or re.fullmatch(r"(?:sha256:)?[0-9a-f]{64}", value["model_digest"], re.IGNORECASE) is None
                or re.fullmatch(r"[0-9a-f]{64}", value["provider_settings_hash"], re.IGNORECASE) is None
                or not self._cpu_request_valid(value.get("required_memory_bytes"), value.get("cpu_threads"), True)):
            raise ValueError("invalid managed native CPU resource")
        payload = value.get("payload")
        options = payload.get("options") if isinstance(payload, Mapping) else None
        if (not isinstance(payload, Mapping) or not isinstance(options, Mapping) or type(options.get("num_gpu")) is not int or options["num_gpu"] != 0
                or type(options.get("num_thread")) is not int or options["num_thread"] != value["cpu_threads"]
                or type(options.get("num_ctx")) is not int or options["num_ctx"] <= 0
                or options.get("native_backend_settings_hash") != value["provider_settings_hash"]
                or execution_settings_identity(payload) != value["execution_settings_hash"]):
            raise ValueError("native CPU payload differs from its current runtime identity")
        return {key: value[key] for key in (
            "route_kind", "model", "provider", "device_kind", "model_digest", "device", "runtime_version",
            "provider_settings_hash", "execution_settings_hash", "required_memory_bytes", "cpu_threads",
        )} | {"payload": copy.deepcopy(dict(payload))}

    def _cpu_execution_admission(self, resource: dict[str, Any], *, preprocessing: bool = False) -> dict[str, Any]:
        from .operational_mode import load_operational_mode, operational_mode_gate_error, preprocessing_generation_gate_error

        state_dir = configured_state_dir(self.config)
        mode = load_operational_mode(state_dir)
        rejection = (preprocessing_generation_gate_error(state_dir, mode) if preprocessing
                     else operational_mode_gate_error(mode, "model_execution"))
        if rejection is not None:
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

    def _claim_cpu_execution(self, resource: dict[str, Any], *, preprocessing: bool = False) -> dict[str, Any]:
        with self._cond:
            admission = self._cpu_execution_admission(resource, preprocessing=preprocessing)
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
                "prepared": existing.get("prepared", False),
                "prepared_at_monotonic": existing.get("prepared_at_monotonic"),
                "outcome_unknown": existing.get("outcome_unknown", False),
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
        prepared_lease_ids = AffinityScheduler._prepared_cpu_resident_lease_ids(self, now - float(age))
        reserved_memory = sum(
            lease["required_memory_bytes"] for lease_id, lease in self._background_cpu_leases.items()
            if lease["owner"] != exclude_owner and lease_id not in prepared_lease_ids
        )
        reserved_threads = sum(lease["cpu_threads"] for lease in leases)
        commit_available = resource.get("memory_commit_available_bytes")
        if commit_available is not None:
            if type(commit_available) is not int or commit_available < 0:
                return {**denied, "reason": "cpu_memory_telemetry_unavailable"}
            available = min(available, commit_available)
        memory_headroom = _HOST_MEMORY_HEADROOM_BYTES
        measured = {
            "cpu_usage_percent": float(usage), "memory_total_bytes": total,
            "memory_available_bytes": available, "reserved_memory_bytes": reserved_memory,
            "required_memory_bytes": required_memory_bytes, "memory_headroom_bytes": memory_headroom,
            "logical_cores": cores, "reserved_cpu_threads": reserved_threads, "cpu_threads": cpu_threads,
        }
        # A percentage alone does not establish capacity on a many-core host.
        # Admit only the requested threads that fit the sampled idle capacity
        # after accounting for existing Hub reservations.
        available_threads = math.floor(cores * (100.0 - usage) / 100.0)
        if cpu_threads + reserved_threads > available_threads:
            return {**denied, **measured, "reason": "cpu_pressure"}
        if required_memory_bytes + reserved_memory + memory_headroom > available:
            return {**denied, **measured, "reason": "system_memory_pressure"}
        return {"state": "accepted", "reason": "cpu_capacity_available", "retryable": False,
                "device": "cpu", **measured}

    def background_cpu_admission(
        self, *, required_memory_bytes: int, cpu_threads: int = 1, allow_during_foreground: bool = False,
    ) -> dict[str, Any]:
        """Admit a bounded CPU phase using fresh shared RAM and CPU measurements.

        Route identity is checked before backend preparation. An external GPU
        lease alone does not deny CPU-only work; actual shared memory, CPU
        pressure and local foreground intent still apply.
        """
        if not self._cpu_request_valid(required_memory_bytes, cpu_threads, allow_during_foreground):
            return {"state": "rejected", "reason": "cpu_resource_request_invalid", "retryable": False}
        # Native counters need two samples after idle; prime before taking the
        # queue lock. External provider reads still use the full commit-memory check.
        if not callable(getattr(self.runtime, "cpu_resource_status", None)):
            self.prime_cpu_resource_status()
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
        # Native counters need two samples after idle; prime before taking the
        # queue lock. External provider reads still use the full commit-memory check.
        if not callable(getattr(self.runtime, "cpu_resource_status", None)):
            self.prime_cpu_resource_status()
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
            lease_id = secrets.token_hex(16)
            lease = {"lease_id": lease_id, "owner": owner,
                     "required_memory_bytes": required_memory_bytes, "cpu_threads": cpu_threads}
            self._background_cpu_leases[lease_id] = lease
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

    def background_cpu_lease_current(self, lease_id: str, owner: str, required_memory_bytes: int,
                                     cpu_threads: int) -> bool:
        """Verify exact live CPU lease identity for an owned native session."""
        if (not isinstance(lease_id, str) or not isinstance(owner, str)
                or type(required_memory_bytes) is not int or type(cpu_threads) is not int):
            return False
        with self._cond:
            lease = self._background_cpu_leases.get(lease_id)
            return (isinstance(lease, dict) and lease.get("lease_id") == lease_id
                    and lease.get("owner") == owner
                    and lease.get("required_memory_bytes") == required_memory_bytes
                    and lease.get("cpu_threads") == cpu_threads)

    def foreground_generation(self) -> int:
        with self._cond:
            return self._foreground_generation

    def note_background_yield(self) -> None:
        with self._cond:
            self._stats["background_yields"] += 1

    def _owned_preprocessing_drain_ready_locked(self, job: Job, now: float) -> bool:
        pending = getattr(job, "owned_preprocessing_drain_sample", None)
        if pending is None:
            return True
        if (job.done.is_set() or (job.cancel_event is not None and job.cancel_event.is_set())
                or (job.deadline is not None and now >= job.deadline)
                or self._background_gpu_lease or self._foreground_preempting
                or getattr(self, "_shared_preprocessing_gpu_lease", None)
                or getattr(self, "_internal_gpu_uncertain", False)
                or getattr(self, "_external_gpu_store", None) is None):
            return False
        # A normal nonshared dispatch may skip capacity-lease admission. The
        # special queue entry must first obtain a newer, exact positive device
        # sample and pass ordinary admission after the owned drain succeeds.
        previous_sample, device, request_context_tokens = pending
        admission = self._admission(background=False, model=job.model,
            cpu_memory_estimate=job.cpu_memory_estimate, request_context_tokens=request_context_tokens,
            task_strategy=job.task_strategy, wait_for_sample=False)
        sampled_at = admission.get("vram_sample_timestamp")
        available = admission.get("vram_available_bytes")
        budget = admission.get("vram_admission_budget_bytes")
        lease = job.gpu_capacity_lease
        # The ordinary claim already reserved the complete owner bound,
        # including a native reserve. Its own lease is not a competing
        # allocation; validate its full bound against measured free instead.
        exact_claim = (lease is not None and type(lease.get("requested_bytes")) is int
                       and type(available) is int and 0 < lease["requested_bytes"] <= available
                       and lease.get("capacity_gpu_identity") == device
                       and self._owned_preprocessing_drain_store_ready_locked(job))
        if (admission.get("state") not in {"accepted", "degraded"}
                or admission.get("vram_admission") not in {"admitted", "adaptive", "deferred"}
                or admission.get("capacity_gpu_identity") != device
                or type(admission.get("capacity_gpu_index")) is not int or admission["capacity_gpu_index"] < 0
                or sampled_at is None or type(sampled_at) not in (int, float) or not math.isfinite(sampled_at)
                or not previous_sample < sampled_at or not 0 <= time.time() - sampled_at <= _MAX_GPU_CAPACITY_SAMPLE_AGE_SECONDS
                or type(available) is not int or available <= 0
                or (not exact_claim if lease is not None else (type(budget) is not int or budget <= 0))):
            job.capacity_retry_at = now + 1.0
            return False
        # Eligibility is only a hint. Inventory, replan and contention waits
        # may retire this sample before a model is actually prepared/dispatched.
        # Do not overwrite an existing bound planning/capacity receipt.
        if job.gpu_capacity_lease is None:
            job.admission = admission
        return True

    def _owned_preprocessing_drain_store_ready_locked(self, job: Job) -> bool:
        # A foreign or unknown lease must not silently authorize preparing
        # after a nonshared selection. Preserve exact existing owner claims.
        store = self._external_gpu_store
        if store is None:
            return False
        expected_internal = getattr(self, "_internal_gpu_digest", None)
        internal = self._owned_internal_gpu_digest()
        if expected_internal is not None and internal != expected_internal:
            return False
        try:
            snapshot = store.capacity_snapshot(expected_internal_digest=internal)
        except (OSError, ValueError):
            return False
        expected_leases = [job.gpu_capacity_lease] if job.gpu_capacity_lease is not None else []
        return bool(snapshot is not None and snapshot["reservation"] is None
                    and snapshot["leases"] == expected_leases)

    def _require_owned_preprocessing_prepare_ready_locked(self, job: Job, target: str) -> None:
        if getattr(job, "owned_preprocessing_drain_sample", None) is None:
            return
        if (job.model != target or not any(item is job for item in self._pending)
                or not self._owned_preprocessing_drain_ready_locked(job, time.monotonic())
                or self._external_gpu_blocks_scheduler()
                or not self._owned_preprocessing_drain_store_ready_locked(job)):
            # This final check is before any provider preparation. A new
            # sharing/ownership change cannot turn a nonshared selection into
            # authority to prepare without its ordinary capacity claim.
            raise QueueFullError("owned preprocessing drain admission changed",
                reason="gpu_capacity_unknown", admission={
                    "state": "rejected", "reason": "gpu_capacity_unknown",
                    "operation_not_started": True, "retryable": False,
                    "vram_admission": "unknown", "vram_estimate_source": "unknown",
                })

    def _eligible_jobs(self, now: float) -> list[Job]:
        # Remove stale resident-only jobs before they can reach any initial load
        # or affinity switch selection. The caller may safely try a dedicated lane.
        for job in list(self._pending):
            stale_vision = (getattr(job, "resident_vision_context", None) is not None
                            and not self._resident_vision_idle_locked(job.model, pending_job=job))
            stale_basalt = (getattr(job, "resident_basalt_context", None) is not None
                            and not self._resident_basalt_idle_locked(job.model))
            if stale_vision or stale_basalt:
                self._pending.remove(job)
                self._release_unstarted_gpu_capacity_locked(job)
                job.result = self._resident_vision_unstarted() if stale_vision else self._resident_basalt_unstarted()
                job.finished_at = now
                job.done.set()
                self._cond.notify_all()
        ready = [job for job in self._pending if job.capacity_retry_at <= now
                 and (job.deadline is None or now < job.deadline)
                 and self._owned_preprocessing_drain_ready_locked(job, now)]
        foreground = [job for job in ready if not job.background]
        if foreground or any(getattr(job, "owned_preprocessing_drain_sample", None) is not None
                             and not job.done.is_set()
                             and not (job.cancel_event is not None and job.cancel_event.is_set())
                             and (job.deadline is None or now < job.deadline)
                             for job in self._pending):
            return foreground
        if now - self._last_foreground_activity < self.background_idle_grace:
            # This exact warm-only dependency belongs to the current request,
            # unlike autonomous preprocessing. Foreground priority and the
            # resident-only admission/dispatch guards above and below remain.
            return [job for job in ready if (job.request_dependent_resident_relevance or job.request_dependent_resident_general)
                    and not (job.cancel_event is not None and job.cancel_event.is_set())]
        return ready

    def unload_idle_model(self, model: str, *, cancel_event: Any = None, timeout: float = 5.0) -> dict[str, Any]:
        """Release a requested model only while scheduler work is fenced out."""
        from .ollama_models import ollama_model_identity
        deadline = time.monotonic() + min(5.0, max(0.0, timeout))
        with self._cond:
            if (not self._active_model or self._idle_owned_model != self._active_model
                    or ollama_model_identity(self._active_model) != ollama_model_identity(model)):
                return {"success": False, "error_code": "model_residency_not_owned", "operation_not_started": True,
                        "terminal": True, "retryable": False}
            if (not self._running or self._pending or self._inflight or self._switching
                    or self._gpu_prepare_in_progress or self._background_gpu_lease
                    or self._external_gpu_reserved() or self._capacity_sharing_active()
                    or any(row.get("outcome_unknown") for row in self._cpu_model_leases.values())
                    or not self._claim_internal_gpu()):
                return {"success": False, "error_code": "resource_release_busy", "operation_not_started": True,
                        "terminal": True, "retryable": True}
            self._switching = self._gpu_prepare_in_progress = True
        verified = False
        attempted = False
        try:
            def stopped() -> bool:
                return not self._running or (cancel_event is not None and cancel_event.is_set())
            unload = getattr(self.runtime, "unload_model", None)
            try:
                attempted = callable(unload) and not stopped() and time.monotonic() < deadline
                released = bool(unload(model, should_stop=stopped, deadline=deadline)) if attempted and callable(unload) else False
            except Exception:
                released = False
            inventory = getattr(self.runtime, "loaded_model_inventory", None)
            if released and callable(inventory) and time.monotonic() < deadline:
                try:
                    snapshot = inventory(should_stop=stopped, deadline=deadline, force_refresh=True)
                except Exception:
                    snapshot = None
                target = ollama_model_identity(model)
                rows = snapshot.get("models") if isinstance(snapshot, dict) else None
                valid_rows = isinstance(rows, list) and all(
                    isinstance(row, dict) and any(isinstance(row.get(key), str) and row[key].strip()
                        for key in ("name", "model")) for row in rows)
                verified = (isinstance(snapshot, dict) and snapshot.get("complete") is True
                    and snapshot.get("backend_available") is True and snapshot.get("errors") == {}
                    and valid_rows and isinstance(rows, list) and not any(isinstance(row.get(key), str) and row[key].strip()
                        and ollama_model_identity(row[key]) == target for row in rows for key in ("name", "model")))
            return {"success": verified, "done": verified, "model": model, "unload_verified": verified,
                    **({"done_reason": "unload"} if verified else {"error": "model unload unconfirmed",
                       "outcome_unknown": bool(attempted), "retryable": False})}
        finally:
            with self._cond:
                if attempted and self._active_model == model:
                    self._active_model = self._active_task_strategy = self._idle_owned_model = None
                    self._active_execution_resource = None
                    self._active_since = 0.0
                    self._active_dispatched = 0
                if verified:
                    self._release_cpu_model_leases_locked(model)
                elif attempted:
                    self._mark_internal_gpu_uncertain_locked()
                self._switching = self._gpu_prepare_in_progress = False
                self._release_internal_gpu()
                self._cond.notify_all()

    def _claim_idle_unload(self, now: float) -> str | None:
        """Caller holds _cond; reserve residency before releasing that lock."""
        cpu_only = getattr(self, "_active_execution_resource", None) is not None
        if cpu_only and any(record.get("outcome_unknown") for record in getattr(self, "_cpu_model_leases", {}).values()):
            return None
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
                    self._active_task_strategy = None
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
                else:
                    cpu_records = [record for record in getattr(self, "_cpu_model_leases", {}).values()
                                   if record["model"] == model]
                    if cpu_records:
                        for record in cpu_records:
                            record["outcome_unknown"] = True
                    elif getattr(self, "_internal_gpu_digest", None):
                        # A stop request or incomplete inventory cannot prove that
                        # GPU ownership ended. Keep the fence for reconciliation.
                        self._mark_internal_gpu_uncertain_locked()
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
        # Both dispatcher activation branches just obtained the capacity
        # claim under this condition; only this exact job consumes its gate.
        if getattr(job, "owned_preprocessing_drain_sample", None) is not None:
            job.owned_preprocessing_drain_sample = None
        job.dispatched_at = time.monotonic()
        self._inflight += 1
        self._inflight_jobs[job.id] = job
        if job.background:
            self._inflight_background += 1
            self._stats["background_dispatched"] += 1
        self._active_dispatched += 1
        self._stats["affinity_dispatches"] += 1

    def _moe_host_replan_needed(self, model: str, resource: Mapping[str, Any], plan: Any) -> bool:
        """Host pressure is independent of GPU availability and device type."""
        try:
            if isinstance(plan, dict) and _fresh_host_memory_headroom(resource, allow_zero=True):
                cache, host_reserve = plan.get("effective_mib"), plan.get("reserve_mib")
                if type(cache) is int and cache > 0 and type(host_reserve) is int and host_reserve > 0:
                    available = resource["host_ram_available_bytes"]
                    if os.name == "nt":
                        available = min(available, resource["host_commit_available_bytes"])
                    available_mib = available // (1024 ** 2)
                    if getattr(self, "_moe_host_replan_latch", None) == model:
                        if available_mib >= host_reserve + max(256, cache // 4):
                            self._moe_host_replan_latch = None
                    elif available_mib < host_reserve:
                        self._moe_host_replan_latch = model
                        self._moe_host_refit_at = time.monotonic()
                        self._moe_host_growth_sample = None
                        return True
                requested = plan.get("requested_mib")
                if (type(cache) is int and cache >= 0 and type(requested) is int and requested > cache
                        and type(host_reserve) is int and host_reserve > 0):
                    available = resource["host_ram_available_bytes"]
                    if os.name == "nt":
                        available = min(available, resource["host_commit_available_bytes"])
                    # Reload only for a meaningful gain confirmed by two distinct
                    # samples, and avoid oscillating after a pressure-driven trim.
                    gain = min(requested - cache, max(256, requested // 4))
                    sample = float(resource["host_ram_sample_timestamp"])
                    previous = getattr(self, "_moe_host_growth_sample", None)
                    if (available // (1024 ** 2) >= host_reserve + gain
                            and time.monotonic() - getattr(self, "_moe_host_refit_at", 0.0) >= 60):
                        if previous is not None and previous[0] == model and sample > previous[1]:
                            self._moe_host_growth_sample = None
                            self._moe_host_refit_at = time.monotonic()
                            return True
                        self._moe_host_growth_sample = (model, sample)
                    else:
                        self._moe_host_growth_sample = None
        except Exception:
            return False
        return False

    def _moe_replan_observation(self, model: str) -> dict[str, Any]:
        """Read process ownership and telemetry outside the queue lock."""
        try:
            reserve_reader = getattr(self.runtime, "moe_replan_reserve_mib", None)
            if not callable(reserve_reader) or not callable(getattr(self.runtime, "replan_moe_model", None)):
                return {}
            host_reader = getattr(self.runtime, "moe_ram_replan_budget", None)
            gpu_reader = getattr(self.runtime, "moe_gpu_replan_enabled", None)
            return {"resource": self._resource_status(), "reserve": reserve_reader(model),
                    "plan": host_reader(model) if callable(host_reader) else None,
                    "gpu_enabled": gpu_reader(model) if callable(gpu_reader) else True}
        except Exception:
            return {}

    def _moe_replan_needed(self, model: str, observation: Mapping[str, Any] | None = None) -> bool:
        """One native refit per sustained, freshly observed VRAM pressure episode."""
        try:
            observation = self._moe_replan_observation(model) if observation is None else observation
            resource = observation.get("resource", {})
            if self._moe_host_replan_needed(model, resource, observation.get("plan")):
                return True
            reserve = observation.get("reserve")
            if type(reserve) is not int or reserve <= 0:
                return False
            if (resource.get("available") is not True or _gpu_telemetry_freshness_reason(resource) is not None
                    or str(resource.get("vendor", "")).casefold() != "nvidia"
                    or resource.get("integrated") is True or resource.get("shared_memory") is True):
                return False
            hardware = self.config.get("_hardware", {})
            gpus = hardware.get("gpus", []) if isinstance(hardware, dict) else []
            cuda = [g for g in gpus if isinstance(g, dict) and str(g.get("vendor", "")).casefold() == "nvidia"]
            def name(value: Any) -> str:
                return " ".join(str(value or "").casefold().split())
            if (len(cuda) != 1 or not name(cuda[0].get("name"))
                    or name(cuda[0].get("name")) != name(resource.get("gpu_name"))):
                return False
            free = resource.get("vram_available_mb")
            if observation.get("gpu_enabled") is not True:
                return False
            if isinstance(free, bool) or not isinstance(free, (int, float)) or not math.isfinite(free) or free < 0:
                return False
            if self._moe_replan_latch == model:
                if free >= reserve + max(1, reserve // 4):
                    self._moe_replan_latch = None
                return False
            if free < reserve:
                self._moe_replan_latch = model
                return True
        except Exception:
            return False
        return False

    def _dispatch_loop(self) -> None:
        pending_initial_inventory: set[str] | None = None
        pending_moe_observation: tuple[str, dict[str, Any]] | None = None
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
            replan_moe = False
            read_moe_model: str | None = None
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
                            and not self._switching and not self._background_gpu_lease
                            and not getattr(self, "_shared_preprocessing_gpu_lease", None)):
                        self._release_internal_gpu()
                    eligible = self._eligible_jobs(now)
                    magnitude_owner = getattr(self, "_magnitude_native_owner", None)
                    if magnitude_owner is not None:
                        # A Magnitude child is job-owned, not a warm shared tier.
                        # Only its prepared job may inherit this physical load.
                        if magnitude_owner.magnitude_cleanup_pending:
                            self._cond.wait(timeout=0.10)
                            continue
                        if any(job is magnitude_owner for job in self._pending):
                            if (magnitude_owner.background and any(not job.background for job in eligible)
                                    or (magnitude_owner.cancel_event is not None and magnitude_owner.cancel_event.is_set())
                                    or (magnitude_owner.deadline is not None and now >= magnitude_owner.deadline)):
                                self._pending.remove(magnitude_owner)
                                self._release_unstarted_gpu_capacity_locked(magnitude_owner)
                                if magnitude_owner.cancel_event is not None:
                                    magnitude_owner.cancel_event.set()
                                magnitude_owner.result.update(success=False, cancelled=True, operation_not_started=True,
                                                              request_not_sent=True, terminal=True, retryable=False,
                                                              error_code="scheduler_caller_cancelled")
                                magnitude_owner.finished_at = now
                                magnitude_owner.done.set()
                                self._stats["cancelled_pending"] += 1
                                self._cond.notify_all()
                                continue
                            eligible = [job for job in eligible if job is magnitude_owner]
                        elif any(job is magnitude_owner for job in self._inflight_jobs.values()):
                            eligible = []
                        else:
                            self._release_unstarted_gpu_capacity_locked(magnitude_owner)
                            continue
                    if pending_moe_observation is not None and (
                        pending_moe_observation[0] != self._active_model or not eligible
                    ):
                        pending_moe_observation = None
                    # Reservation snapshots take a file lock. CPU-only work
                    # does not need a GPU admission decision either.
                    gpu_blocked = (self._external_gpu_blocks_scheduler()
                                   if any(job.execution_resource is None for job in eligible) else False)
                    cpu_jobs = [job for job in eligible if job.execution_resource is not None]
                    if cpu_jobs and not self._inflight:
                        candidates = cpu_jobs if gpu_blocked or self._background_gpu_lease else eligible
                        candidate_model = self._choose_initial_model(
                            candidates, now, loaded_models={self._active_model} if self._active_model else set(),
                        )
                        ordered = sorted((job for job in candidates if job.model == candidate_model),
                                         key=lambda job: (-self._effective_job_priority(job, now),
                                                          job.created_at, job.id))
                        candidate = ordered[0] if ordered else None
                        if candidate is not None and candidate.execution_resource is not None:
                            resource_key = self._cpu_execution_key(candidate.execution_resource)
                            active_key = self._cpu_execution_key(self._active_execution_resource)
                            if self._job_matches_active_route(candidate) and active_key == resource_key:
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
                    eligible = [job for job in (eligible if magnitude_owner is not None else self._eligible_jobs(now))
                                if job.execution_resource is None]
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
                        self._active_task_strategy = None
                        self._active_execution_resource = None
                    native_shared_cohort = (eligible and not self._inflight and not self._internal_gpu_digest
                        and self._active_model is None and not initial_inventory
                        and self._external_gpu_store is not None
                        and all(self._native_cold_shared_config(job) is not None for job in eligible))
                    if eligible and not native_shared_cohort and not self._claim_internal_gpu():
                        self._cond.wait(timeout=0.10)
                        continue
                    if eligible and self._active_model is None and self._inflight == 0:
                        if initial_inventory is None:
                            read_initial_inventory = True
                            break
                        target_switch = self._choose_initial_model(eligible, now, loaded_models=initial_inventory)
                        if target_switch:
                            target_jobs = [job for job in eligible if job.model == target_switch]
                            preparation_job = min(
                                target_jobs,
                                key=lambda job: (-self._effective_job_priority(job, now), job.created_at, job.id),
                                default=None,
                            )
                            if preparation_job is not None and (native_shared_cohort or self._capacity_sharing_active()
                                    or getattr(self._native_cold_shared_config(preparation_job), "kv", None) == "magnitude-native"):
                                route_jobs = [job for job in target_jobs if self._same_runtime_route(job, preparation_job)]
                                preparation_job = next((job for job in route_jobs if self._claim_job_capacity(job)), None)
                            if preparation_job is None:
                                target_switch = None
                        if target_switch:
                            self._preparing_gpu_job = preparation_job
                            self._preparing_execution_resource = None
                            self._switching = True
                            self._gpu_prepare_in_progress = True
                            self._switch_not_started = False
                            break

                    if eligible and self._active_model is not None:
                        if (self._inflight == 0 and not self._capacity_sharing_active()
                                and not self._external_gpu_reserved()):
                            candidate = self._choose_job_for_active_model(now, eligible)
                            if candidate is not None and not candidate.background:
                                if pending_moe_observation is None:
                                    read_moe_model = self._active_model
                                    break
                                _, observation = pending_moe_observation
                                pending_moe_observation = None
                                if self._moe_replan_needed(self._active_model, observation):
                                    preparation_job = candidate
                                    target_switch = candidate.model
                                    replan_moe = True
                                    self._preparing_gpu_job = candidate
                                    self._switching = self._gpu_prepare_in_progress = True
                                    self._switch_not_started = False
                                    break
                        if self._should_switch(now, eligible) and self._inflight == 0:
                            preparation_job = self._choose_next_job(
                                eligible, exclude=self._active_model, now=now,
                            )
                            target_switch = preparation_job.model if preparation_job is not None else None
                            if preparation_job is not None and (native_shared_cohort or self._capacity_sharing_active()
                                    or getattr(self._native_cold_shared_config(preparation_job), "kv", None) == "magnitude-native"):
                                target_jobs = [job for job in eligible if self._same_runtime_route(job, preparation_job)]
                                preparation_job = next(
                                    (job for job in target_jobs if self._claim_job_capacity(job)), None
                                )
                                if preparation_job is None:
                                    target_switch = None
                            if target_switch and preparation_job is not None:
                                self._preparing_gpu_job = preparation_job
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

            if read_moe_model is not None:
                # The queue and its active owner may change during process or
                # telemetry reads. Recheck both before acting on the result.
                pending_moe_observation = (read_moe_model, self._moe_replan_observation(read_moe_model))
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
                switch_outcome_known = False
                try:
                    with self._cond:
                        required_device = next((
                            job.required_inference_device for job in self._pending
                            if job.model == target_switch and not job.done.is_set()
                            and (job.cancel_event is None or not job.cancel_event.is_set())
                            and (job.deadline is None or time.monotonic() < job.deadline)
                            and job.required_inference_device is not None
                        ), None)
                    def should_stop_preparation(
                        target: str | None = target_switch, resource: dict[str, Any] | None = execution_resource,
                    ) -> bool:
                        return target is None or not self._has_active_preparation_waiter(
                            target, resource, preparation_job.task_strategy if preparation_job is not None else None,
                        )

                    self._perform_switch(
                        target_switch,
                        background=bool(preparation_job and preparation_job.background),
                        preprocessing=bool(preparation_job and preparation_job.source.startswith("preprocess:")),
                        should_stop=should_stop_preparation,
                        deadline=preparation_job.deadline if preparation_job is not None else None,
                        execution_resource=execution_resource,
                        preparation_context=preparation_job.context.copy() if preparation_job is not None else None,
                        required_inference_device=required_device,
                        task_strategy=preparation_job.task_strategy if preparation_job is not None else None,
                        replan_moe=replan_moe,
                    )
                    # Preparation can record an uncertain failure internally.
                    with self._cond:
                        switch_outcome_known = not self._internal_gpu_uncertain
                except Exception as exc:
                    switch_outcome_known = bool(getattr(exc, "operation_not_started", False))
                    with self._cond:
                        if not bool(getattr(exc, "operation_not_started", False)):
                            if execution_resource is None:
                                self._mark_internal_gpu_uncertain_locked()
                            else:
                                record = self._cpu_model_leases.get(self._cpu_execution_key(execution_resource))
                                if record is not None:
                                    record["outcome_unknown"] = True
                        for job in [j for j in self._pending if j.model == target_switch
                                    and (not self._task_strategy_routing() or (
                                        preparation_job is not None and self._same_runtime_route(j, preparation_job)
                                    ))
                                    and self._cpu_execution_key(j.execution_resource) == self._cpu_execution_key(execution_resource)]:
                            self._pending.remove(job)
                            if job.gpu_capacity_lease is not None and bool(getattr(exc, "operation_not_started", False)):
                                self._release_unstarted_gpu_capacity_locked(job)
                            job.error = f"model preparation failed: {type(exc).__name__}"
                            job.finished_at = time.monotonic()
                            job.done.set()
                        self._switching = False
                with self._cond:
                    gpu_job = self._preparing_gpu_job
                    self._preparing_gpu_job = None
                    if gpu_job is not None and not any(job is gpu_job for job in self._pending):
                        self._finish_removed_gpu_preparation_locked(gpu_job, switch_outcome_known=switch_outcome_known)
                    self._gpu_prepare_in_progress = False
                    self._preparing_execution_resource = None
                    self._cond.notify_all()
                continue

            if selected is not None:
                try:
                    if self._execution_pool is None:
                        assert self._executor is not None
                        self._executor.submit(self._run_job, selected)
                    else:
                        self._execution_pool.submit("inference", self._run_job, selected)
                except Exception as exc:
                    magnitude_closed, magnitude_failed = self._close_magnitude_job(selected)
                    with self._cond:
                        selected_lease = selected.gpu_capacity_lease
                        if magnitude_closed and self._magnitude_binding_current(selected, closed=True):
                            self._forget_magnitude_owner_locked(selected, closed=True)
                        if magnitude_failed:
                            self._magnitude_cleanup_failed_locked(selected)
                        elif selected_lease is not None:
                            if ((not magnitude_closed or self._magnitude_binding_current(selected, closed=True))
                                    and self.release_gpu_capacity_lease(selected_lease["lease_id"], selected_lease["owner"], selected_lease["generation"])):
                                selected.gpu_capacity_lease = None
                            elif magnitude_closed:
                                self._magnitude_cleanup_failed_locked(selected)
                        if magnitude_closed:
                            selected.result.update(operation_not_started=True, request_not_sent=True, terminal=True, retryable=False)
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
    def _effective_job_priority(job: Job, now: float) -> int:
        if job.background:
            return job.priority
        age_bonus = int(max(0.0, now - job.created_at) // 30)
        proxy_bonus = 2 if is_opencode_proxy(job.source) else 0
        return min(9, job.priority + age_bonus + proxy_bonus)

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
            effective_priority = self._effective_job_priority(job, now)
            switch_penalty = 0.0 if job.model in loaded_models else switch_cost
            return (effective_priority - switch_penalty, job.priority, -job.created_at)

        candidate = max(jobs, key=score, default=None)
        if candidate and candidate.background and now - self._last_foreground_activity < self.background_switch_grace:
            return None
        return candidate.model if candidate else None

    def _task_strategy_routing(self) -> bool:
        return getattr(getattr(self, "runtime", None), "supports_task_strategy_routing", False) is True

    def _strategy_route_key(self, model: str, strategy: str | None, *, isolated: bool = False) -> str | None:
        if not self._task_strategy_routing():
            return None
        if not isolated:
            resolver = getattr(self.runtime, "residency_route_key", None)
            if callable(resolver):
                try:
                    key = resolver(model, strategy)
                    if isinstance(key, str) and key:
                        return key
                except Exception:
                    pass  # Unknown residency never coalesces distinct strategies.
        return strategy

    def _same_strategy_route(self, model: str, first: str | None, second: str | None, *, isolated: bool = False) -> bool:
        return self._strategy_route_key(model, first, isolated=isolated) == self._strategy_route_key(model, second, isolated=isolated)

    def _job_matches_active_route(self, job: Job) -> bool:
        if job.model != self._active_model:
            return False
        if getattr(job, "resident_basalt_context", None) is not None:
            return self._active_execution_resource is None
        return self._same_strategy_route(job.model, job.task_strategy, getattr(self, "_active_task_strategy", None),
            isolated=bool(job.background or job.execution_resource is not None or getattr(self, "_active_execution_resource", None) is not None))

    def _same_runtime_route(self, first: Job, second: Job) -> bool:
        return first.model == second.model and self._same_strategy_route(
            first.model, first.task_strategy, second.task_strategy,
            isolated=bool(first.background or second.background or first.execution_resource is not None or second.execution_resource is not None),
        )

    def _models_waiting_from(self, jobs: list[Job], exclude: str | None = None) -> list[str]:
        seen: set[tuple[str, str | None]] = set()
        models: list[str] = []
        for job in sorted(jobs, key=lambda j: j.created_at):
            if self._job_matches_active_route(job) or (
                exclude is not None and job.model == exclude and not self._task_strategy_routing()
            ):
                continue
            key = (job.model, self._strategy_route_key(job.model, job.task_strategy, isolated=bool(job.background or job.execution_resource is not None)))
            if key in seen:
                continue
            seen.add(key)
            models.append(job.model)
        return models

    def _oldest_wait_for_other_model(self, now: float, jobs: list[Job]) -> float:
        waits = [now - j.created_at for j in jobs if not self._job_matches_active_route(j)]
        return max(waits, default=0.0)

    def _has_active_pending(self, jobs: list[Job]) -> bool:
        return any(self._job_matches_active_route(j) for j in jobs)

    def _should_switch(self, now: float, jobs: list[Job]) -> bool:
        if not self._models_waiting_from(jobs, exclude=self._active_model):
            return False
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

    def _choose_next_job(self, jobs: list[Job], exclude: str | None, now: float) -> Job | None:
        candidates = [j for j in jobs if not self._job_matches_active_route(j)
                      and (exclude is None or j.model != exclude or self._task_strategy_routing())]
        if not candidates:
            return None
        foreground = [j for j in candidates if not j.background]
        if foreground:
            candidates = foreground
            if self.max_other_wait > 0:
                starving = [j for j in candidates if now - j.created_at >= self.max_other_wait]
                if starving:
                    return min(starving, key=lambda j: j.created_at)
        elif now - self._last_foreground_activity < self.background_switch_grace:
            return None

        groups: dict[tuple[str, str | None], list[Job]] = {}
        for job in candidates:
            key = (job.model, self._strategy_route_key(job.model, job.task_strategy, isolated=bool(job.background or job.execution_resource is not None)))
            groups.setdefault(key, []).append(job)

        def score(item: tuple[tuple[str, str | None], list[Job]]) -> tuple[float, float, float]:
            _route, grouped = item
            count = len(grouped)
            max_priority = max(j.priority for j in grouped)
            oldest = min(j.created_at for j in grouped)
            return (-(count * 2 + max_priority), oldest, -count)

        _route, grouped = min(groups.items(), key=score)
        return min(grouped, key=lambda job: (-self._effective_job_priority(job, now), job.created_at, job.id))

    def _choose_next_model(self, jobs: list[Job], exclude: str | None, now: float) -> str | None:
        candidate = self._choose_next_job(jobs, exclude, now)
        return candidate.model if candidate is not None else None

    def _choose_job_for_active_model(self, now: float, jobs: list[Job]) -> Job | None:
        candidates = [
            j for j in jobs
            if self._job_matches_active_route(j)
        ]
        if not candidates:
            return None
        foreground = [j for j in candidates if not j.background]
        if foreground:
            candidates = foreground
        elif not self.background_allowed(require_switch_idle=False):
            # The scoped request dependency may skip only idle grace, never
            # the real foreground/reservation or resident-identity barriers.
            candidates = [job for job in candidates if (job.request_dependent_resident_relevance or job.request_dependent_resident_general)
                          and self._resident_basalt_idle_locked(job.model)
                          and (job.deadline is None or now < job.deadline)
                          and not (job.cancel_event is not None and job.cancel_event.is_set())]
            if not candidates:
                return None

        def effective_priority(job: Job) -> int:
            return self._effective_job_priority(job, now)

        selected = min(candidates, key=lambda job: (-effective_priority(job), job.created_at, job.id))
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

    def _has_active_preparation_waiter(
        self, target: str, resource: dict[str, Any] | None = None, task_strategy: str | None = None,
    ) -> bool:
        now = time.monotonic()
        with self._cond:
            return any(
                job.model == target
                and self._same_strategy_route(target, job.task_strategy, task_strategy,
                    isolated=bool(job.background or job.execution_resource is not None))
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
        background: bool = False,
        preprocessing: bool = False,
        should_stop: Callable[[], bool] | None = None,
        deadline: float | None = None,
        execution_resource: dict[str, Any] | None = None,
        preparation_context: contextvars.Context | None = None,
        required_inference_device: str | None = None,
        task_strategy: str | None = None,
        replan_moe: bool = False,
    ) -> bool:
        evicted: list[str] = []
        vram_before_bytes: int | None = None
        observed_vram_bytes: int | None = None
        started = time.perf_counter()
        prepare_duration_ms = 0.0
        error = ""
        preparation_failure = None
        cancelled = False
        admission_rejected = False
        post_unload_admission: dict[str, Any] | None = None
        resource_key = self._cpu_execution_key(execution_resource)
        new_cpu_lease = False
        native_grant: NativeCapacityGrant | None = None
        native_grant_job: Job | None = None

        def matches(job: Job) -> bool:
            return (job.model == target
                    and self._same_strategy_route(target, job.task_strategy, task_strategy,
                    isolated=bool(job.background or job.execution_resource is not None))
                    and self._cpu_execution_key(getattr(job, "execution_resource", None)) == resource_key)

        def uncertain_preparation() -> None:
            if execution_resource is None:
                self._mark_internal_gpu_uncertain_locked()
            else:
                record = self._cpu_model_leases.get(resource_key)
                if record is not None:
                    record["outcome_unknown"] = True

        if should_stop is not None and should_stop():
            cancelled = True
            with self._cond:
                self._switch_not_started = True
        else:
            try:
                if execution_resource is not None:
                    execution_resource = self._validated_execution_resource(target, execution_resource)
                    if execution_resource is None:
                        raise ValueError("CPU execution resource unavailable")
                    with self._cond:
                        new_cpu_lease = resource_key not in self._cpu_model_leases
                    cpu_admission = self._claim_cpu_execution(execution_resource, preprocessing=preprocessing)
                    if cpu_admission["state"] != "accepted":
                        raise QueueFullError("CPU resource admission rejected", reason=cpu_admission["reason"],
                                             admission={**cpu_admission, "operation_not_started": True})
                else:
                    vram_before_bytes = self._observe_model_vram_bytes(
                        target, should_stop=should_stop, deadline=deadline,
                    )
                shared_capacity = self._capacity_sharing_active() if execution_resource is None else False
                preparing = getattr(self, "_preparing_gpu_job", None)
                lease = getattr(preparing, "gpu_capacity_lease", None)
                internal = self._owned_internal_gpu_digest() if shared_capacity and lease is not None else None
                if (internal is not None and lease is not None and preparing is not None and preparing.model == target
                        and self._external_gpu_store is not None
                        and preparing.admission.get("native_plan_kv") == "magnitude-native"
                        and lease.get("reservation_generation") == f"internal:{internal}"):
                    # Our sole dependent planning lease is not a second model
                    # owner. Keep the existing exclusive fence and exact old
                    # model unload policy; any other dependent remains shared.
                    try:
                        snapshot = self._external_gpu_store.capacity_snapshot(expected_internal_digest=internal)
                    except (AttributeError, OSError):
                        snapshot = None
                    if snapshot is not None and snapshot["reservation"] is None and snapshot["leases"] == [lease]:
                        shared_capacity = False
                prepare_kwargs: dict[str, Any] = {
                    "unload_others": execution_resource is None and self.unload_others and not shared_capacity,
                }
                if execution_resource is not None:
                    prepare_kwargs["execution_admission"] = cpu_admission
                active_model = str(getattr(self, "_active_model", None) or "").strip()
                strategy_changed = (
                    not self._same_strategy_route(target, task_strategy, getattr(self, "_active_task_strategy", None),
                        isolated=bool(background or execution_resource is not None or getattr(self, "_active_execution_resource", None) is not None))
                )
                required_check = getattr(self.runtime, "requires_post_unload_admission", None)
                requires_admission = False
                if execution_resource is None and callable(required_check):
                    try:
                        requires_admission = bool(required_check(target, task_strategy=task_strategy))
                    except TypeError:
                        requires_admission = bool(required_check(target))
                supports_admission = execution_resource is None and self._supports_post_unload_admission(
                    target, task_strategy=task_strategy,
                )
                if requires_admission and not supports_admission:
                    raise RuntimeError("required post-unload VRAM admission is unavailable")
                if (
                    supports_admission and (requires_admission or (
                        bool(prepare_kwargs["unload_others"]) and active_model
                        and (active_model.casefold() != target.strip().casefold() or strategy_changed)
                    ))
                ):
                    def check_post_unload_admission() -> dict[str, Any]:
                        nonlocal post_unload_admission
                        post_unload_admission = self._post_unload_vram_admission(
                            target, background=background, should_stop=should_stop, deadline=deadline,
                            task_strategy=task_strategy,
                        )
                        if post_unload_admission.get("state") == "rejected":
                            # This callback runs before loading the target for
                            # generation. Preserve that fact through the job result.
                            post_unload_admission = {
                                **post_unload_admission,
                                "operation_not_started": True,
                                "retryable": False,
                            }
                        return post_unload_admission

                    prepare_kwargs["post_unload_admission"] = check_post_unload_admission
                if should_stop is not None or deadline is not None:
                    prepare_kwargs.update(should_stop=should_stop, deadline=deadline)
                prepare_started = time.perf_counter()
                try:
                    def prepare_model_with_route() -> Any:
                        nonlocal native_grant, native_grant_job
                        from .basalt_capacity import scoped_native_capacity_grant
                        preparing = getattr(self, "_preparing_gpu_job", None)
                        if preparing is not None and getattr(preparing, "owned_preprocessing_drain_sample", None) is not None:
                            with self._cond:
                                self._require_owned_preprocessing_prepare_ready_locked(preparing, target)
                        grant = self._native_capacity_grant(preparing)
                        native_grant, native_grant_job = grant, preparing
                        if grant is not None and grant.model != target:
                            raise RuntimeError("native shared capacity route changed")
                        magnitude = None
                        route = None
                        if preparing is not None and grant is not None and grant.kv == "magnitude-native":
                            from .magnitude_provider import MagnitudeProvider
                            magnitude = self._current_magnitude_provider()
                            if not isinstance(magnitude, MagnitudeProvider) or not magnitude.supports(target):
                                preparing.magnitude_binding_unknown = True
                                raise RuntimeError("native Magnitude owner changed")
                            route = magnitude.route
                            preparing.magnitude_binding_unknown = True
                        try:
                            with scoped_required_inference_device(required_inference_device), scoped_native_capacity_grant(grant):
                                if replan_moe:
                                    replan = getattr(self.runtime, "replan_moe_model", None)
                                    if not callable(replan):
                                        raise RuntimeError("native MoE replan unavailable")
                                    return replan(target, should_stop=should_stop, deadline=deadline,
                                        task_strategy=task_strategy,
                                        post_unload_admission=lambda: self._post_unload_vram_admission(
                                            target, background=False, should_stop=should_stop, deadline=deadline,
                                            task_strategy=task_strategy, adaptive_refit=True))
                                prepare_for_strategy = getattr(self.runtime, "prepare_model_for_strategy", None)
                                if task_strategy is not None and callable(prepare_for_strategy):
                                    return prepare_for_strategy(target, task_strategy=task_strategy, **prepare_kwargs)
                                return self.runtime.prepare_model(target, **prepare_kwargs)
                        finally:
                            if preparing is not None and magnitude is not None and route is not None and grant is not None:
                                known, binding = magnitude.capture_job_cleanup(route, grant)
                                with self._cond:
                                    if self._current_magnitude_provider() is not magnitude:
                                        known = False
                                    preparing.magnitude_binding_unknown = not known
                                    if known and binding is not None:
                                        existing = getattr(self, "_magnitude_native_owner", None)
                                        lease_identity = self._job_capacity_identity(preparing)
                                        if (existing is not None and existing is not preparing or lease_identity is None
                                                or lease_identity[:2] != (grant.lease_id, f"scheduler-job:{preparing.id}")):
                                            preparing.magnitude_binding_unknown = True
                                        else:
                                            preparing.magnitude_job_binding = (magnitude, binding, lease_identity)
                                            self._magnitude_native_owner = preparing
                                    if preparing.magnitude_binding_unknown:
                                        self._magnitude_cleanup_failed_locked(preparing)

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
                from .ollama_models import (
                    ManagedNativeModelNotSelected, ModelPreparationNotStarted, OllamaModelNotFoundError,
                )
                from .managed_routes import MANAGED_MODEL_NOT_SELECTED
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
                elif isinstance(exc, ModelPreparationNotStarted):
                    reason = (MANAGED_MODEL_NOT_SELECTED if isinstance(exc, ManagedNativeModelNotSelected)
                              else "preparation_not_started")
                    preparation_failure = {
                        "model": target, "stage": "model_preparation",
                        "reason": reason, "generation_dispatched": False,
                        "operation_not_started": True,
                    }
                    error = f"model_preparation: {reason}"
                    with self._cond:
                        self._switch_not_started = True
                else:
                    # Only typed, locally enumerated native preparation reasons are safe
                    # to expose via status. Never include a native exception body.
                    from .basalt_runtime import _PREPARATION_REASONS, _RESOURCE_REASONS
                    stage = getattr(exc, "preparation_stage", None)
                    failure_reason = getattr(exc, "preparation_reason", None)
                    valid_stages = {"configuration", "native_plan", "resource_admission", "native_launch", "native_readiness", "cleanup"}
                    valid_reasons = {*_PREPARATION_REASONS.values(), *_RESOURCE_REASONS,
                                     "cancelled", "deadline_expired", "os_error", "invalid_configuration",
                                     "unclassified_failure"}
                    if type(exc) is OllamaModelNotFoundError:
                        # The provider already verified the missing-model response.
                        # Do not expose its original response body or classify text guesses.
                        stage, failure_reason = "model_preparation", "ollama_model_not_found"
                    elif not (isinstance(stage, str) and stage in valid_stages
                              and isinstance(failure_reason, str) and failure_reason in valid_reasons):
                        stage, failure_reason = "model_preparation", "unclassified_failure"
                    preparation_failure = {
                        "model": target, "stage": stage, "reason": failure_reason, "generation_dispatched": False,
                    }
                    if bool(getattr(exc, "operation_not_started", False)):
                        preparation_failure["operation_not_started"] = True
                    if failure_reason == "unclassified_failure":
                        # Preserve a bounded diagnostic without exposing native messages,
                        # paths, command lines or credentials.
                        known_types = (RuntimeError, ValueError, TypeError, AttributeError,
                                       KeyError, OSError, TimeoutError, MemoryError)
                        preparation_failure["exception_type"] = (
                            type(exc).__name__ if type(exc) in known_types else "other"
                        )
                    error = f"{stage}: {failure_reason}"
                    with self._cond:
                        identity = (self._basalt_preparation_cleanup_identity_locked(native_grant_job, native_grant, exc, target)
                                    if execution_resource is None and stage == "native_readiness"
                                    and failure_reason == "owned_server_exited" else None)
                        if identity is not None and native_grant_job is not None and native_grant is not None:
                            native_grant_job.basalt_preparation_cleanup = (native_grant, identity)
                        elif bool(getattr(exc, "operation_not_started", False)):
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
                    self._release_unstarted_gpu_capacity_locked(job)
                    job.gpu_outcome_unknown = bool(
                        job is getattr(self, "_preparing_gpu_job", None) and self._internal_gpu_uncertain
                    )
                    job.preparation_cancelled_before_dispatch = not (job.dispatched_at or job.started_at)
                    job.error = "model preparation cancelled before inference"
                    job.finished_at = now
                    job.done.set()
                    self._stats["cancelled_pending"] += 1
                self._cond.notify_all()
                self._stats["model_switch_cancellations"] = int(self._stats.get("model_switch_cancellations", 0)) + 1
                # Preparation may already have unloaded the old model. Force the next
                # dispatch to re-check residency instead of trusting a stale affinity.
                self._active_model = None
                self._active_task_strategy = None
                self._active_since = 0.0
            elif admission_rejected:
                self._stats["model_switch_admission_rejections"] = int(
                    self._stats.get("model_switch_admission_rejections", 0)
                ) + 1
                failed = [job for job in self._pending if matches(job)]
                for job in failed:
                    self._pending.remove(job)
                    reason = str((post_unload_admission or {}).get("reason", "post-unload admission rejected"))
                    from .basalt_profiles import UNAVAILABLE_BASALT_FILES
                    if (reason in UNAVAILABLE_BASALT_FILES and post_unload_admission is not None
                            and post_unload_admission.get("operation_not_started") is True):
                        job.admission.update(post_unload_admission, retryable=False)
                    job.error = f"model preparation admission rejected: {reason}"
                    if execution_resource is not None:
                        job.cpu_outcome_unknown = bool(self._cpu_model_leases.get(resource_key, {}).get("outcome_unknown"))
                    job.finished_at = time.monotonic()
                    job.done.set()
                self._active_model = None
                self._active_task_strategy = None
                self._active_since = 0.0
            elif error:
                self._stats["model_switch_failures"] += 1
                if preparation_failure is not None:
                    self._last_model_preparation_failure = dict(preparation_failure)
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
                    job.preparation_failure = preparation_failure
                    if execution_resource is None:
                        job.gpu_outcome_unknown = bool(self._internal_gpu_uncertain)
                    else:
                        record = self._cpu_model_leases.get(resource_key, {})
                        job.cpu_outcome_unknown = bool(record.get("outcome_unknown"))
                    job.finished_at = time.monotonic()
                    job.done.set()
                self._active_model = None
                self._active_task_strategy = None
                self._active_since = 0.0
            else:
                if target != self._active_model or (
                    not self._same_strategy_route(target, task_strategy, getattr(self, "_active_task_strategy", None),
                        isolated=bool(background or execution_resource is not None or getattr(self, "_active_execution_resource", None) is not None))
                ):
                    self._stats["model_switches"] += 1
                    self._stats["successful_switch_time_ms"] = round(
                        float(self._stats.get("successful_switch_time_ms", 0.0)) + elapsed_ms, 1
                    )
                self._model_blocked_until.pop(target, None)
                self._model_last_error.pop(target, None)
                # A confirmed preparation may retire only its exact owning
                # queue gate (never another same-model job). Failed or
                # cancelled preparations do not consume it.
                preparing = getattr(self, "_preparing_gpu_job", None)
                if (preparing is not None and preparing.model == target
                        and getattr(preparing, "owned_preprocessing_drain_sample", None) is not None):
                    preparing.owned_preprocessing_drain_sample = None
                self._active_model = target
                self._active_task_strategy = task_strategy if self._task_strategy_routing() else None
                self._verified_resident_model = target
                self._active_execution_resource = execution_resource
                if execution_resource is not None:
                    self._cpu_model_leases[resource_key]["prepared"] = True
                    self._cpu_model_leases[resource_key]["prepared_at_monotonic"] = time.monotonic()
                self._active_since = time.monotonic()
                self._idle_owned_model = target
                # A verified release describes the previous residency only.
                self._idle_unload_state = "not_requested"
                self._last_model_activity = self._active_since
            self._switching = False
            self._cond.notify_all()
        return not error and not cancelled and not admission_rejected

    def _prewarm_model_available(self, model: str) -> bool:
        """Allow prewarm for an installed model; runtime admission checks capacity."""
        from .features import feature_allowed

        if not feature_allowed(self.config, "local_models"):
            return False
        if not isinstance(model, str) or not model.strip():
            return False
        installed = getattr(self.runtime, "installed_models", None)
        online = getattr(self.runtime, "is_online", None)
        managed = callable(getattr(self.runtime, "ensure_running", None))
        # A cold managed backend cannot report its inventory yet. Preparation
        # will start it under the scheduler's resource and cancellation fences.
        try:
            cold_managed = managed and callable(online) and not online()
        except Exception:
            # An unavailable probe cannot establish that the model is missing.
            cold_managed = managed
        if callable(installed) and not cold_managed:
            try:
                models = installed()
            except Exception:
                return False
            if not isinstance(models, list) or model not in models:
                return False
        from .operational_mode import load_operational_mode, operational_mode_gate_error
        try:
            return operational_mode_gate_error(
                load_operational_mode(configured_state_dir(self.config)), "prewarm",
            ) is None
        except (OSError, RuntimeError, TypeError, ValueError):
            return False

    def prewarm(self, model: str) -> bool:
        """Warm one model only while completely idle; never delays queued user work."""
        if opencode_has_priority():
            return False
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
            # Preparation owns backend startup, cancellation and the deadline.
            # Starting it here first bypasses those bounds and duplicates work.
            from .operational_mode import load_operational_mode, operational_mode_gate_error

            def should_stop() -> bool:
                with self._cond:
                    queued = bool(self._pending or self._inflight or not self._running)
                return queued or operational_mode_gate_error(
                    load_operational_mode(configured_state_dir(self.config)), "prewarm",
                ) is not None

            success = self._perform_switch(model, should_stop=should_stop,
                                           deadline=time.monotonic() + min(30.0, self.default_caller_wait_timeout))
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

    @resident_relevance_stage("dispatch_verify")
    def _verify_resident_basalt_dispatch(self, job: Job) -> bool:
        context = self._resident_basalt_context(job.model)
        details: dict[str, Any] = {}
        reason = ""
        if context is None or job.resident_basalt_context is None or context < job.resident_basalt_context:
            reason = "resident_context_unavailable"
        elif job.admission.get("vram_estimate_source") == "resident_basalt":
            resource = self._resource_status()
            if (resource.get("telemetry_error") == "sample_pending"
                    or _gpu_telemetry_freshness_reason(resource) == "vram_telemetry_stale"):
                # Queue admission and dispatch can straddle a normal asynchronous
                # telemetry refresh. Join/start one bounded real sample outside
                # the scheduler lock, not a bypass of freshness or capacity.
                max_wait = _FOREGROUND_GPU_SAMPLE_WAIT_SECONDS
                if job.deadline is not None:
                    max_wait = min(max_wait, job.deadline - time.monotonic())
                if job.queue_deadline is not None:
                    max_wait = min(max_wait, job.queue_deadline - time.monotonic())
                resource = self._wait_for_pending_gpu_sample(resource, max_wait,
                    cancel_event=job.cancel_event, refresh_stale=True)
                details["dispatch_gpu_refresh"] = ("fresh" if _gpu_telemetry_freshness_reason(resource) is None
                                                   and _gpu_capacity_bytes(resource) is not None else "unavailable")
                # The exact native endpoint/context must still exist after the wait.
                context = self._resident_basalt_context(job.model)
            if context is None or job.resident_basalt_context is None or context < job.resident_basalt_context:
                    reason = "resident_context_unavailable"
            capacity = _gpu_capacity_bytes(resource)
            if capacity is not None:
                details["dispatch_vram_free_bytes"] = capacity[1]
            for source, target in (("host_ram_available_bytes", "dispatch_ram_free_bytes"),
                                   ("host_commit_available_bytes", "dispatch_commit_free_bytes")):
                if type(resource.get(source)) is int:
                    details[target] = resource[source]
            if reason:
                pass
            elif _gpu_telemetry_freshness_reason(resource) is not None:
                reason = _gpu_telemetry_freshness_reason(resource) or "vram_telemetry_unavailable"
            elif capacity is None:
                reason = "vram_telemetry_unavailable"
            elif not _fresh_host_memory_headroom(resource):
                reason = "host_memory_telemetry_unavailable"
            elif resource.get("battery_saver") is True or is_battery_saver_active(resource):
                reason = "battery_saver"
            else:
                owner = getattr(self.runtime, "fast", self.runtime) if self._task_strategy_routing() else self.runtime
                try:
                    provider = owner.basalt.provider_for_model(job.model)
                    if provider is None or not provider.supports(job.model):
                        reason = "native_guard_capacity_unavailable"
                    else:
                        native = getattr(provider.runtime, "resident_capacity_diagnostic", None)
                        if callable(native):
                            proof = native(job.resident_basalt_context)
                            # Capture the same measurement used for the decision, no second sample.
                            details.update({key: value for key, value in proof.items() if key.startswith("native_") and type(value) is int})
                            if isinstance(proof.get("reason"), str):
                                details["native_dispatch_reason"] = proof["reason"]
                            if proof.get("reason") != "native_capacity_available":
                                reason = "native_guard_capacity_unavailable"
                        elif not self._resident_basalt_capacity_available(job.model, job.resident_basalt_context):
                            reason = "native_guard_capacity_unavailable"
                except (AttributeError, RuntimeError, TypeError, ValueError):
                    reason = "native_guard_capacity_unavailable"
        with self._cond:
            reason = reason or self._resident_basalt_idle_reason_locked(job.model, dispatched=True)
            if not reason and job.cancel_event and job.cancel_event.is_set():
                reason = "cancelled_before_dispatch"
            if not reason and job.deadline is not None and time.monotonic() >= job.deadline:
                reason = "deadline_before_dispatch"
            job.admission.update(details, resident_dispatch_reason=reason or "dispatch_verified")
        return not reason

    def _run_job(self, job: Job) -> None:
        job.started_at = time.monotonic()
        execute_started = False
        try:
            cancelled = not self._running or (job.cancel_event is not None and job.cancel_event.is_set())
            now = time.monotonic()
            expired = ((job.deadline is not None and now >= job.deadline)
                       or (job.queue_deadline is not None and now >= job.queue_deadline))
            if cancelled or expired:
                outcome = "cancelled" if cancelled else "timed_out"
                job.result = {
                    "success": False, outcome: True, "operation_not_started": True,
                    "request_not_sent": True, "terminal": True, "retryable": not cancelled,
                    "error": "caller cancelled before execution" if cancelled else "caller timed out before execution",
                    "error_code": "scheduler_caller_cancelled" if cancelled else "scheduler_caller_timeout",
                }
            elif (getattr(job, "magnitude_binding_unknown", False)
                    or getattr(job, "magnitude_job_binding", None) is not None and not self._magnitude_binding_current(job)
                    or getattr(job, "magnitude_job_binding", None) is None and self._unbound_magnitude_lease(job)):
                job.result = {"success": False, "error": "Magnitude scheduler owner changed before dispatch",
                              "error_code": "magnitude_job_owner_changed", "operation_not_started": True,
                              "request_not_sent": True, "terminal": True, "retryable": False}
            elif job.resident_vision_context is not None and not self._resident_vision_dispatch(job):
                job.result = self._resident_vision_unstarted()
            elif job.resident_basalt_context is not None and not (
                    job.context.run(self._verify_resident_basalt_dispatch, job) if (job.source == "context-relevance" or job.request_dependent_resident_general)
                    else self._verify_resident_basalt_dispatch(job)):
                job.result = self._resident_basalt_unstarted()
            else:
                execute_started = True
                def execute_with_route() -> dict[str, Any]:
                    from .client import CURRENT_REQUEST_CANCEL_EVENT
                    from .monotonic_deadline import MonotonicDeadline, deadline_scope

                    magnitude_binding = getattr(job, "magnitude_job_binding", None)
                    token = (CURRENT_REQUEST_CANCEL_EVENT.set(job.cancel_event)
                             if job.cancel_event is not None else None)
                    try:
                        with deadline_scope(MonotonicDeadline.from_deadline(job.deadline)), \
                                scoped_required_inference_device(job.required_inference_device):
                            if magnitude_binding is None:
                                return job.execute()
                            from .magnitude_provider import scoped_magnitude_job_binding
                            with scoped_magnitude_job_binding((magnitude_binding[0], magnitude_binding[1])):
                                return job.execute()
                    finally:
                        if token is not None:
                            CURRENT_REQUEST_CANCEL_EVENT.reset(token)

                job.result = job.context.run(execute_with_route)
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
            magnitude_closed, magnitude_cleanup_failed = self._close_magnitude_job(job)
            with self._cond:
                result = job.result if isinstance(job.result, dict) else {}
                if magnitude_closed and self._magnitude_binding_current(job, closed=True):
                    self._forget_magnitude_owner_locked(job, closed=True)
                if magnitude_cleanup_failed:
                    result.update(success=False, cleanup_unconfirmed=True, outcome_unknown=True,
                                  terminal=True, retryable=False)
                    job.result = result
                    self._magnitude_cleanup_failed_locked(job)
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
                # A timeout before dispatch has no backend work to fence.
                # Explicit uncertainty or partial output overrides that claim.
                not_started = (
                    result.get("operation_not_started") is True and not job.error
                    and not any(result.get(key) is True for key in
                                ("outcome_unknown", "cleanup_unconfirmed", "_lah_partial_response", "in_progress"))
                )
                uncertain = (bool(job.error)
                             or any(key in result and result[key] is not False
                                    for key in uncertainty_flags if key != "timed_out" or not not_started)
                             or ((result.get("preempted") is True or result.get("cancelled") is True) and not not_started)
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
                fence_required = magnitude_cleanup_failed or (execute_started and not clean_cancel and (
                    uncertain
                    or (failed and not clean_app_error and result.get("operation_not_started") is not True and not completed_at_limit)
                ))
                if fence_required:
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
                if job.gpu_capacity_lease is not None and not fence_required:
                    lease = job.gpu_capacity_lease
                    released = ((not magnitude_closed or self._magnitude_binding_current(job, closed=True))
                                and self.release_gpu_capacity_lease(lease["lease_id"], lease["owner"], lease["generation"]))
                    if released:
                        job.gpu_capacity_lease = None
                    else:
                        result.update(success=False, cleanup_unconfirmed=True, terminal=True, retryable=False)
                        if magnitude_closed:
                            self._magnitude_cleanup_failed_locked(job)
                reprepare = (not uncertain and result.get("success") is False
                             and result.get("operation_not_started") is True
                             and result.get("error_code") == "model_preparation_required")
                if reprepare and getattr(self, "_active_model", None) == job.model:
                    self._active_model = None
                    self._active_task_strategy = None
                    self._active_since = 0.0
                    self._active_dispatched = 0
                    self._idle_owned_model = None
                self._inflight -= 1
                self._last_model_activity = job.finished_at
                if fence_required and self._idle_owned_model == job.model:
                    self._idle_owned_model = None
                elif not fence_required and not magnitude_closed and self._job_matches_active_route(job):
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
        elif self._switching and not self._job_matches_active_route(job):
            wait_reason = "model-switch"
        elif not self._job_matches_active_route(job):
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
                "resident_basalt_last_hint": getattr(self, "_resident_basalt_last_hint", None),
                "resident_basalt_last_admission": getattr(self, "_resident_basalt_last_admission", None),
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
                "last_model_preparation_failure": getattr(self, "_last_model_preparation_failure", None),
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
            # Status is observational; scheduler_snapshot owns lifecycle reaping.
            # Durable external ownership and capacity are atomic in the store;
            # external clients must not wait on unrelated scheduler work.
            reaped = False
            record, present, reason_code, capacity_leases, internal_digest = store.status_snapshot()
            digest = None
            internal_owned = False
            if record is None and present and internal_digest is not None:
                # Only an ownerless internal fence requires matching live memory.
                # Re-read under the scheduler condition, after releasing the prior store lock.
                with self._cond:
                    record, present, reason_code, capacity_leases, internal_digest = store.status_snapshot()
                    digest = self._internal_gpu_digest
                    internal_owned = (record is None and present and digest is not None
                                      and not self._internal_gpu_uncertain and internal_digest == digest)
            target_generation = (
                (f"internal:{record['token_digest']}" if store._is_internal_record(record)
                 else record["generation"]) if record is not None
                else f"internal:{digest}" if internal_owned else None
            )
            blocking_leases = (
                None if capacity_leases is None or (present and target_generation is None)
                else [item for item in capacity_leases
                      if item["reservation_generation"] == target_generation]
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
            if internal_owned:
                return {"success": True, "reservation_present": True,
                        "state": "internal", "manual_intervention_required": False,
                        "reaped": reaped, **lease_status}
            if record is None:
                result = {
                    "success": True, "reservation_present": present,
                    "state": "unknown" if present or capacity_leases is None else "capacity_leased" if blocking_leases else "free",
                    "manual_intervention_required": present or capacity_leases is None,
                    "reaped": reaped,
                    **lease_status,
                }
                if reason_code:
                    result["reason_code"] = reason_code
                elif capacity_leases is None:
                    result["reason_code"] = "gpu_capacity_store_unavailable"
                return result
            expired = record["expires_at"] <= time.time()
            internal_fence_needs_resolution = expired and store._is_internal_record(record)
            result = {
                "success": True, "reservation_present": True,
                "generation": record["generation"], "owner": record["owner"],
                "state": record["state"], "created_at": record["created_at"],
                "expires_at": record["expires_at"],
                "expired": expired,
                "reaped": reaped,
                **lease_status,
            }
            if internal_fence_needs_resolution:
                # PID liveness is diagnostic only. Even an absent PID cannot
                # establish provider cleanup or authorize releasing this fence.
                from .process_utils import process_is_alive

                try:
                    alive = process_is_alive(int(record["owner"].split(":")[1]))
                except Exception:
                    alive = None
                result["owner_process_state"] = "alive" if alive is True else "absent" if alive is False else "unknown"
                # The live owning scheduler can recover its exact fence once
                # linked runtime capacity is released. Do not frame a known
                # retained capacity lease as an operator-release instruction.
                with self._cond:
                    waiting_for_capacity = bool(
                        blocking_leases
                        and record["owner"] == f"hub-scheduler:{os.getpid()}"
                        and getattr(self, "_internal_gpu_uncertain", False)
                        and isinstance(getattr(self, "_internal_gpu_digest", None), str)
                        and secrets.compare_digest(record["token_digest"], self._internal_gpu_digest)
                        and not (self._inflight or self._switching or self._gpu_prepare_in_progress
                                 or self._background_gpu_lease)
                    )
                result["manual_intervention_required"] = not waiting_for_capacity
                result["reason_code"] = ("expired_internal_fence_waiting_capacity_lease" if waiting_for_capacity
                                         else "expired_internal_fence_requires_operator_resolution")
                if waiting_for_capacity:
                    result["recovery_pending"] = True
            return result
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
                # A cancelled caller can leave the queue while its GPU preparation
                # or job-owned native cleanup still holds this exact capacity lease.
                preparing = getattr(self, "_preparing_gpu_job", None)
                native_owner = getattr(self, "_magnitude_native_owner", None)
                if (any(getattr(job, "id", None) == job_id for job in self._pending)
                        or job_id in self._inflight_jobs
                        or getattr(preparing, "id", None) == job_id
                        or (native_owner is not None
                            and self._job_capacity_identity(native_owner) == (lease_id, owner, generation))):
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
                    # The exact job and runner probes above establish that a
                    # lease created during this Hub run is orphaned too.
                    released = store.release_orphaned_scheduler_capacity_lease(
                        lease_id, owner, generation, created_before=time.time(),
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
                    error="lease is missing, changed, or reservation-bound",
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
            record, present, reason_code, capacity_leases, internal_digest = store.status_snapshot()
            if capacity_leases is None:
                return {"success": True, "reservation_present": present, "state": "unknown",
                        "expired": False, "manual_intervention_required": True,
                        "reason_code": "gpu_capacity_store_unavailable"}
            if not present and any(item["reservation_generation"] is not None for item in capacity_leases):
                return {"success": True, "reservation_present": False, "state": "unknown",
                        "expired": False, "manual_intervention_required": True,
                        "reason_code": "gpu_capacity_lease_binding_unknown"}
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
                    "state": "unknown" if present else "capacity_leased" if capacity_leases else "free",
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
                self._release_unstarted_gpu_capacity_locked(job)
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
                or getattr(self, "_magnitude_native_owner", None) is not None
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
            # Activated callbacks own their inflight accounting and capacity
            # leases. Let queued callbacks run their pre-dispatch cancellation
            # and finally blocks even when shutdown races executor submission.
            self._executor.shutdown(wait=False, cancel_futures=False)
        if self._dispatcher.is_alive() and threading.current_thread() is not self._dispatcher:
            self._dispatcher.join(timeout=1.0)
