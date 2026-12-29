from __future__ import annotations

from .monotonic_deadline import resident_relevance_stage

import threading
import time
import math
import numbers
import re
from typing import Any

from .gpu_monitor import (
    GPU_TELEMETRY_CACHE_SECONDS,
    get_gpu_telemetry, get_gpu_telemetry_for_hardware, get_host_resource_telemetry,
    is_battery_saver_active,
)


_MODEL_SIZE_B_RE = re.compile(r"(?<![a-z0-9])(\d+(?:\.\d+)?)b(?![a-z0-9])", re.IGNORECASE)


def _model_size_billions(model: str) -> float | None:
    matches = _MODEL_SIZE_B_RE.findall(model)
    if len(matches) != 1:
        return None
    try:
        size = float(matches[0])
    except (TypeError, ValueError, OverflowError):
        return None
    return size if math.isfinite(size) and size > 0 else None


def _speculative_pair_state(
    models_cfg: dict[str, Any], *, target_model: str, draft_model: str, pressure_recommends: bool
) -> dict[str, Any]:
    if not isinstance(models_cfg, dict):
        models_cfg = {}
    configured = bool(
        isinstance(models_cfg.get("fast_code"), str)
        and models_cfg["fast_code"].strip()
        and isinstance(models_cfg.get("draft_code"), str)
        and models_cfg["draft_code"].strip()
    )
    target_size = _model_size_billions(target_model)
    draft_size = _model_size_billions(draft_model)
    if not configured:
        pair_status = "unconfigured"
    elif target_size is None or draft_size is None:
        pair_status = "model_size_unknown"
    elif draft_size >= target_size:
        pair_status = "draft_not_smaller_than_target"
    else:
        pair_status = "valid"
    recommended = pressure_recommends and pair_status == "valid"
    return {
        "configured": configured,
        "pair_status": pair_status,
        "draft_size_billions": draft_size,
        "target_size_billions": target_size,
        "recommended": recommended,
        "recommendation_reason": (
            "pressure_recommends_speculation" if recommended else
            pair_status if pressure_recommends else "pressure_does_not_recommend"
        ),
        # VRAM telemetry cannot prove that a runtime has activated speculative decoding.
        "runtime_active": None,
        "runtime_status": "unknown",
    }


class VRAMBalancer:
    """Hardware-adaptive GPU VRAM pressure monitor and speculative inference balancer.

    Monitors dedicated/unified GPU graphics memory, dynamically scales context token budgets,
    pairs fast draft models for speculative decoding, and signals background worker throttling
    to prevent desktop GPU OOM crashes.
    """

    # GPU telemetry is cached for this interval. Faster polling repeats samples.
    benchmark_sample_interval_seconds = GPU_TELEMETRY_CACHE_SECONDS

    def __init__(self, config: dict[str, Any] | None = None) -> None:
        self.config = dict(config) if isinstance(config, dict) else {}
        self._lock = threading.RLock()
        self._condition = threading.Condition(self._lock)
        self._sampling = False
        self._sampling_started_at = 0.0
        self._sampling_generation = 0
        self._sampling_token: int | None = None
        self._sampling_workers: set[int] = set()
        self._max_sampling_workers = 2
        self._sampling_start_error: str | None = None
        # Windows GPU telemetry can include process startup beyond the bounded
        # PowerShell probe timeout; leave room for the sample to complete.
        self._sample_wait_timeout_seconds = 8.0
        self._last_status: dict[str, Any] = {}
        self._last_check_time = 0.0
        self._status_generation = 0
        self._host_cpu_sample_timestamp: float | None = None
        self._pinned_model: str | None = None
        self._pin_expires: float = 0.0

    @resident_relevance_stage("resource_status")
    def status(self, force: bool = False, *, max_wait_seconds: float | None = None,
               after_unload: bool = False, cancel_event: threading.Event | None = None,
               join_pending_only: bool = False) -> dict[str, Any]:
        """Read cached pressure; force refreshes, while a pending join never starts another probe."""
        force = force or after_unload or join_pending_only
        with self._condition:
            request_generation = self._status_generation
            now = time.monotonic()
            if not force and self._last_status and (now - self._last_check_time < 2.0):
                return self._current_status_locked()

            if not force:
                if not self._sampling:
                    self._start_sampling_locked()
                if self._sampling and now - self._sampling_started_at >= self._sample_wait_timeout_seconds:
                    result = self._sampling_timeout_fallback_locked()
                    self._sampling = False
                    self._sampling_token = None
                    self._sampling_started_at = 0.0
                    self._start_sampling_locked()
                    result["telemetry_sampling"] = self._sampling
                    result["telemetry_active_probes"] = len(self._sampling_workers)
                elif not self._sampling:
                    result = self._sampling_timeout_fallback_locked()
                    if self._sampling_start_error == "sample_start_failed":
                        result["telemetry_wait_timed_out"] = False
                        result["telemetry_error"] = "sample_start_failed"
                    else:
                        result["telemetry_wait_timed_out"] = True
                        result["telemetry_error"] = "sample_wait_timeout"
                    result["telemetry_sampling"] = False
                    result["telemetry_active_probes"] = len(self._sampling_workers)
                else:
                    result = self._sampling_pending_status_locked()
                    result["telemetry_wait_timed_out"] = False
                    result["telemetry_error"] = "sample_pending" if self._sampling else "sample_start_failed"
                    result["telemetry_sampling"] = self._sampling
                return result

            wait_budget = self._sample_wait_timeout_seconds
            if max_wait_seconds is not None:
                wait_budget = min(wait_budget, max(0.0, max_wait_seconds))
            wait_deadline = time.monotonic() + wait_budget

            # A caller can abandon its wait without stopping a shared probe.
            def check_cancelled() -> None:
                if cancel_event is not None and cancel_event.is_set():
                    raise InterruptedError("GPU sample wait cancelled")

            def wait_for_probe() -> bool:
                check_cancelled()
                remaining = wait_deadline - time.monotonic()
                if remaining <= 0:
                    return False
                self._condition.wait(timeout=min(remaining, 0.05) if cancel_event is not None else remaining)
                return True

            while self._sampling:
                if not wait_for_probe():
                    return self._sampling_timeout_fallback_locked()
                # A probe started before unloading can still report the old capacity.
                if not after_unload and self._status_generation > request_generation and self._last_status:
                    return self._current_status_locked()

            if join_pending_only and not after_unload:
                # The observed pending probe may have completed before this
                # waiter acquired the lock (including a failed sample). Reuse
                # its authoritative result, never start a second refresh.
                check_cancelled()
                return (self._current_status_locked() if self._last_status
                        else self._sampling_timeout_fallback_locked())

            if not self._sampling:
                check_cancelled()
                if time.monotonic() >= wait_deadline:
                    return self._sampling_timeout_fallback_locked()
                request_generation = self._status_generation
                self._start_sampling_locked(refresh=after_unload)
                if not self._sampling:
                    result = self._sampling_timeout_fallback_locked()
                    if self._sampling_start_error == "sample_start_failed":
                        result["telemetry_wait_timed_out"] = False
                        result["telemetry_error"] = "sample_start_failed"
                    else:
                        result["telemetry_wait_timed_out"] = True
                        result["telemetry_error"] = "sample_worker_capacity"
                    return result

            while self._sampling:
                if not wait_for_probe():
                    return self._sampling_timeout_fallback_locked()
                if self._status_generation > request_generation and self._last_status:
                    return self._current_status_locked()
            if self._status_generation > request_generation and self._last_status:
                return self._current_status_locked()
            if not force and self._last_status and (time.monotonic() - self._last_check_time < 2.0):
                return self._current_status_locked()
            return self._sampling_timeout_fallback_locked()

    def _start_sampling_locked(self, *, refresh: bool = False) -> None:
        """Start at most one bounded probe; caller holds the state condition."""
        if len(self._sampling_workers) >= self._max_sampling_workers:
            self._sampling = False
            self._sampling_token = None
            self._sampling_started_at = 0.0
            self._sampling_start_error = "sample_worker_capacity"
            return
        self._sampling_generation += 1
        token = self._sampling_generation
        self._sampling = True
        self._sampling_token = token
        self._sampling_started_at = time.monotonic()
        self._sampling_start_error = None
        self._sampling_workers.add(token)
        try:
            threading.Thread(
                target=self._sample_gpu_telemetry,
                args=(token, refresh),
                daemon=True,
                name="vram-telemetry",
            ).start()
        except RuntimeError:
            self._sampling_workers.discard(token)
            self._sampling = False
            self._sampling_token = None
            self._sampling_started_at = 0.0
            self._sampling_start_error = "sample_start_failed"
            self._condition.notify_all()

    def _sample_gpu_telemetry(self, token: int, refresh: bool = False) -> None:
        try:
            # GPU telemetry can invoke bounded subprocess probes. Keep those waits
            # out of the state lock and status caller so both stay responsive.
            hardware = self.config.get("_hardware")
            configured_igpu = False
            if isinstance(hardware, dict):
                inventory = [
                    *(hardware.get("gpus") or []),
                    *(hardware.get("openvino_gpu_devices") or []),
                    *(
                        device
                        for device in (hardware.get("openvino_devices") or [])
                        if isinstance(device, dict)
                        and str(device.get("kind", "")).lower() == "gpu"
                    ),
                ]
                configured_igpu = any(
                    isinstance(gpu, dict)
                    and (
                        gpu.get("integrated") is True
                        or str(gpu.get("vendor", "")).lower() == "intel"
                        and "(igpu)" in str(gpu.get("name", "")).lower()
                    )
                    for gpu in inventory
                )
            options = {"refresh": True} if refresh else {}
            telemetry = (get_gpu_telemetry_for_hardware(hardware, **options)
                         if configured_igpu else get_gpu_telemetry(**options))
            try:
                host_telemetry = get_host_resource_telemetry()
            except Exception:
                host_telemetry = {}
            telemetry.update(host_telemetry)
            telemetry.update(self._apply_host_cpu_warmup(host_telemetry))
            self._status_from_telemetry(telemetry, sampling_generation=token)
        except Exception:
            with self._condition:
                if self._sampling_token == token:
                    fallback = self._sampling_timeout_fallback_locked()
                    fallback["telemetry_sampling"] = False
                    fallback["telemetry_active_probes"] = max(0, len(self._sampling_workers) - 1)
                    fallback["telemetry_error"] = "sample_failed"
                    self._last_status = fallback
                    self._last_check_time = time.monotonic()
                    self._status_generation += 1
        finally:
            with self._condition:
                self._sampling_workers.discard(token)
                if self._sampling_token == token:
                    self._sampling = False
                    self._sampling_token = None
                    self._sampling_started_at = 0.0
                self._condition.notify_all()

    def _apply_host_cpu_warmup(self, telemetry: dict[str, Any]) -> dict[str, Any]:
        """Use a CPU counter only after observing two distinct source samples."""
        result = dict(telemetry) if isinstance(telemetry, dict) else {}
        value = result.get("host_cpu_utilization_pct")
        timestamp = result.get("host_cpu_sample_timestamp")
        valid = (
            isinstance(value, numbers.Real) and not isinstance(value, bool)
            and math.isfinite(float(value)) and 0 <= float(value) <= 100
            and isinstance(timestamp, numbers.Real) and not isinstance(timestamp, bool)
            and math.isfinite(float(timestamp))
        )
        if not valid:
            result["host_cpu_utilization_pct"] = None
            result["host_cpu_sample_state"] = "unknown"
            return result
        assert isinstance(timestamp, numbers.Real)
        sample_timestamp = float(timestamp)
        with self._condition:
            previous = self._host_cpu_sample_timestamp
            if previous is None:
                self._host_cpu_sample_timestamp = sample_timestamp
                result["host_cpu_utilization_pct"] = None
                result["host_cpu_sample_state"] = "warming_up"
            elif sample_timestamp <= previous:
                result["host_cpu_utilization_pct"] = None
                result["host_cpu_sample_state"] = "sample_reused"
            else:
                self._host_cpu_sample_timestamp = sample_timestamp
                result["host_cpu_sample_state"] = "available"
        return result

    def _current_status_locked(self) -> dict[str, Any]:
        """Refresh sample age on every cached read before admission uses it."""
        result = dict(self._last_status)
        timestamp = result.get("sample_timestamp")
        if (isinstance(timestamp, (int, float)) and not isinstance(timestamp, bool)
                and math.isfinite(timestamp)):
            age = time.time() - float(timestamp)
            result["sample_age_seconds"] = round(age, 4) if age >= 0 else None
            result["telemetry_stale"] = bool(
                result.get("telemetry_stale") or age < 0 or age > self._sample_wait_timeout_seconds
            )
        elif result.get("available") is True:
            result["sample_age_seconds"] = None
            result["telemetry_stale"] = True
        return result

    def _sampling_pending_status_locked(self) -> dict[str, Any]:
        """Keep a recent valid sample available during its bounded refresh window."""
        now = time.monotonic()
        sample_age = max(0.0, now - self._last_check_time)
        if (
            self._last_status
            and self._last_status.get("available") is True
            and self._last_status.get("pressure_level") != "unknown"
            and sample_age <= self._sample_wait_timeout_seconds
        ):
            result = self._current_status_locked()
            result["telemetry_stale"] = True
            result["telemetry_wait_timed_out"] = False
            result["telemetry_sampling"] = self._sampling
            result["telemetry_error"] = "sample_pending"
            return result
        result = self._sampling_timeout_fallback_locked()
        if self._sampling:
            result["telemetry_error"] = "sample_pending"
            result["telemetry_wait_timed_out"] = False
        return result

    def _sampling_timeout_fallback_locked(self) -> dict[str, Any]:
        """Return conservative status when another telemetry probe stalls.

        Caller holds ``_condition``. Never start a duplicate probe after timeout.
        """
        now = time.monotonic()
        if self._last_status:
            result = self._current_status_locked()
            result["available"] = False
            result["pressure_level"] = "unknown"
            result["pressure_hysteresis_active"] = None
            result["context_budget_factor"] = min(
                0.25, float(result.get("context_budget_factor", 0.25) or 0.25)
            )
            result["dynamic_context_tokens"] = max(
                0, int((result.get("dynamic_context_tokens", 0) or 0) * 0.25)
            )
            speculative = result.get("speculative_inference")
            if isinstance(speculative, dict):
                result["speculative_inference"] = dict(speculative)
                result["speculative_inference"]["recommended"] = False
                result["speculative_inference"]["runtime_active"] = None
                result["speculative_inference"]["runtime_status"] = "unknown"
                result["speculative_inference"]["recommendation_reason"] = "telemetry_unavailable"
                result["speculative_inference"]["strategy"] = "telemetry_unavailable"
        else:
            models_cfg = self.config.get("models", {})
            result = {
                "available": False,
                "gpu_name": "GPU",
                "vendor": "unknown",
                "vram_total_mb": 0.0,
                "vram_used_mb": 0.0,
                "vram_available_mb": 0.0,
                "vram_used_pct": 0.0,
                "pressure_level": "unknown",
                "pressure_hysteresis_active": None,
                "context_budget_factor": 0.25,
                "dynamic_context_tokens": 0,
                "throttle_background": True,
                "speculative_inference": {
                    "draft_model": str(models_cfg.get("draft_code") or ""),
                    "target_model": str(models_cfg.get("fast_code") or ""),
                    "strategy": "telemetry_unavailable",
                    **_speculative_pair_state(
                        models_cfg,
                        target_model=str(models_cfg.get("fast_code") or ""),
                        draft_model=str(models_cfg.get("draft_code") or ""),
                        pressure_recommends=False,
                    ),
                },
                "pinned_model": None,
            }
        result["available"] = False
        result["pressure_level"] = "unknown"
        result["context_budget_factor"] = min(
            0.25, float(result.get("context_budget_factor", 0.25) or 0.25)
        )
        result["throttle_background"] = True
        result["telemetry_stale"] = True
        result["telemetry_wait_timed_out"] = True
        result["telemetry_sampling"] = self._sampling
        result["telemetry_active_probes"] = len(self._sampling_workers)
        result["telemetry_error"] = "sample_wait_timeout"
        result["sample_timestamp"] = None
        result["sample_age_seconds"] = None
        if self._pinned_model and self._pin_expires > now:
            result["pinned_model"] = {
                "model": self._pinned_model,
                "ttl_remaining_seconds": round(max(0.0, self._pin_expires - now), 1),
            }
        else:
            result["pinned_model"] = None
        return result

    @staticmethod
    def _safe_float(val: Any, default: float = 0.0) -> float:
        if isinstance(val, bool):
            return default
        try:
            res = float(val or 0)
            return res if math.isfinite(res) else default
        except (TypeError, ValueError, OverflowError):
            return default

    def _status_from_telemetry(
        self,
        gpu: dict[str, Any],
        *,
        sampling_generation: int | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            if sampling_generation is not None and sampling_generation != self._sampling_token:
                return self._current_status_locked()
            now = time.monotonic()
            host_keys = (
                "host_ram_total_bytes", "host_ram_available_bytes", "host_ram_sample_timestamp",
                "host_commit_available_bytes", "host_commit_sample_timestamp", "host_commit_sample_state",
                "host_cpu_utilization_pct", "host_cpu_sample_timestamp", "host_cpu_sample_state",
                "on_battery", "battery_percent",
            )
            host_fields = {key: gpu[key] for key in host_keys if key in gpu} if isinstance(gpu, dict) else {}
            battery_saver = is_battery_saver_active(host_fields)
            def unknown_sample(reason: str) -> dict[str, Any]:
                result = self._sampling_timeout_fallback_locked()
                result["telemetry_sampling"] = False
                result["telemetry_active_probes"] = max(0, len(self._sampling_workers) - 1)
                result["telemetry_wait_timed_out"] = False
                result["telemetry_error"] = reason
                result["sample_timestamp"] = None
                result["sample_age_seconds"] = None
                result["battery_saver"] = battery_saver
                if battery_saver:
                    result["context_budget_factor"] = min(0.5, float(result.get("context_budget_factor", 1.0)))
                    result["throttle_background"] = True
                # A partial host probe must not refresh old RAM or commit values.
                for key in host_keys:
                    result.pop(key, None)
                result.update(host_fields)
                self._last_status = result
                self._last_check_time = now
                self._status_generation += 1
                return result

            if not isinstance(gpu, dict):
                return unknown_sample("sample_invalid")
            if gpu.get("available") is False:
                if gpu.get("telemetry_error") == "nvidia_smi_unavailable":
                    return unknown_sample("nvidia_smi_unavailable")
                return unknown_sample("sample_unavailable")
            if gpu.get("available") is not True:
                return unknown_sample("sample_invalid")
            available = True

            for key in ("integrated", "shared_memory"):
                if key in gpu and not isinstance(gpu[key], bool):
                    return unknown_sample("sample_invalid")
            is_integrated = gpu.get("integrated", False) or gpu.get("shared_memory", False)

            metric_names = (
                "vram_total_mb",
                "unified_memory_mb",
                "reported_adapter_memory_mb",
                "vram_used_mb",
                "unified_memory_used_mb",
                "shared_memory_used_mb",
                "vram_available_mb",
                "unified_memory_available_mb",
                "shared_memory_available_mb",
                "vram_used_pct",
                "unified_memory_used_pct",
                "shared_memory_used_pct",
            )
            metrics: dict[str, float | None] = {}
            for key in metric_names:
                if key not in gpu or gpu[key] is None:
                    metrics[key] = None
                    continue
                raw_value = gpu[key]
                if isinstance(raw_value, bool) or not isinstance(raw_value, numbers.Real):
                    return unknown_sample("sample_invalid")
                try:
                    value = float(raw_value)
                except (OverflowError, TypeError, ValueError):
                    return unknown_sample("sample_invalid")
                if not math.isfinite(value) or value < 0:
                    return unknown_sample("sample_invalid")
                if key.endswith("_pct") and value > 100:
                    return unknown_sample("sample_invalid")
                metrics[key] = value

            dedicated_keys = (
                "vram_used_mb",
                "vram_available_mb",
                "vram_used_pct",
            )
            shared_keys = (
                "unified_memory_used_mb",
                "shared_memory_used_mb",
                "unified_memory_available_mb",
                "shared_memory_available_mb",
                "unified_memory_used_pct",
                "shared_memory_used_pct",
            )

            def has_measured_pool(keys: tuple[str, ...]) -> bool:
                return any(metrics[key] is not None for key in keys)

            # Never compare usage from one memory pool with another pool's capacity.
            # Windows' reported adapter size and zeroed VRAM fields are inventory only.
            if "reported_adapter_memory_mb" in gpu and not is_integrated:
                pool_keys: tuple[str, ...] = ()
                total_mb = 0.0
                measurement_basis = "inventory_only"
            elif is_integrated:
                if (
                    metrics["unified_memory_mb"] is not None
                    and metrics["unified_memory_mb"] > 0
                    and has_measured_pool(shared_keys)
                ):
                    pool_keys = shared_keys
                    total_mb = metrics["unified_memory_mb"]
                    measurement_basis = "shared_unified_observed"
                elif (
                    metrics["vram_total_mb"] is not None
                    and metrics["vram_total_mb"] > 0
                    and has_measured_pool(dedicated_keys)
                ):
                    pool_keys = dedicated_keys
                    total_mb = metrics["vram_total_mb"]
                    measurement_basis = "dedicated_observed"
                else:
                    pool_keys = ()
                    total_mb = 0.0
                    measurement_basis = "unmeasured"
            elif (
                metrics["vram_total_mb"] is not None
                and metrics["vram_total_mb"] > 0
                and has_measured_pool(dedicated_keys)
            ):
                pool_keys = dedicated_keys
                total_mb = metrics["vram_total_mb"]
                measurement_basis = "dedicated_observed"
            elif (
                metrics["unified_memory_mb"] is not None
                and metrics["unified_memory_mb"] > 0
                and has_measured_pool(shared_keys)
            ):
                pool_keys = shared_keys
                total_mb = metrics["unified_memory_mb"]
                measurement_basis = "shared_unified_observed"
            else:
                pool_keys = ()
                total_mb = 0.0
                measurement_basis = "unmeasured"

            if total_mb is None or total_mb <= 0 or not pool_keys:
                return unknown_sample("sample_unavailable")

            measured_percentages = [
                percent_value
                for key in pool_keys
                if key.endswith("_pct") and (percent_value := metrics[key]) is not None
            ]
            measured_used = [
                used_metric
                for key in pool_keys
                if key.endswith("_used_mb") and (used_metric := metrics[key]) is not None
            ]
            measured_available = [
                available_metric
                for key in pool_keys
                if key.endswith("_available_mb") and (available_metric := metrics[key]) is not None
            ]
            pressure_percentages = list(measured_percentages)
            for used_value in measured_used:
                if used_value > total_mb:
                    return unknown_sample("sample_invalid")
                pressure_percentages.append(100.0 * used_value / total_mb)
            for available_value in measured_available:
                if available_value > total_mb:
                    return unknown_sample("sample_invalid")
                pressure_percentages.append(100.0 * (total_mb - available_value) / total_mb)

            policy_pressure_pct = round(max(pressure_percentages), 4)
            policy_headroom_mb = round(
                min(total_mb * (1.0 - value / 100.0) for value in pressure_percentages),
                4,
            )
            # Preserve telemetry as reported. Policy bounds above may combine
            # contradictory measurements conservatively, but are never raw readings.
            used_pct = policy_pressure_pct
            avail_mb = policy_headroom_mb

            if used_pct >= 95.0 or avail_mb < 1024:
                level = "critical"
                factor = 0.25
                strategy = "fast_tier_throttled"
                throttle = True
            elif used_pct >= 85.0 or avail_mb < 2048:
                level = "high"
                factor = 0.5
                strategy = "speculative_draft_or_fast_tier"
                throttle = True
            elif used_pct >= 70.0 or avail_mb < 4096:
                level = "moderate"
                factor = 0.75
                strategy = "speculative_draft_recommended"
                throttle = False
            else:
                level = "nominal"
                factor = 1.0
                strategy = "full_capacity"
                throttle = False

            # Escalate immediately when resources tighten. Relax only after a
            # wider recovery margin, so samples around a boundary cannot make
            # consecutive requests oscillate between placement budgets.
            previous_level = self._last_status.get("pressure_level")
            pressure_rank = {"nominal": 0, "moderate": 1, "high": 2, "critical": 3}
            release_margin = {
                "critical": (90.0, 1536.0),
                "high": (80.0, 2560.0),
                "moderate": (65.0, 4608.0),
            }
            if (
                previous_level in release_margin
                and pressure_rank.get(level, -1) < pressure_rank[previous_level]
            ):
                release_pressure, release_headroom = release_margin[previous_level]
                if policy_pressure_pct >= release_pressure or policy_headroom_mb < release_headroom:
                    level = previous_level
                    factor, strategy, throttle = {
                        "critical": (0.25, "fast_tier_throttled", True),
                        "high": (0.5, "speculative_draft_or_fast_tier", True),
                        "moderate": (0.75, "speculative_draft_recommended", False),
                    }[previous_level]
                    pressure_hysteresis_active = True
                else:
                    pressure_hysteresis_active = False
            else:
                pressure_hysteresis_active = False

            if battery_saver:
                factor = min(factor, 0.5)
                throttle = True

            base_context = int(self.config.get("token_budget", {}).get("default_context", 32768))
            dynamic_context = max(4096, int(base_context * factor))

            models_cfg = self.config.get("models", {})
            if not isinstance(models_cfg, dict):
                models_cfg = {}
            target_model = str(models_cfg.get("fast_code") or "")
            draft_model = str(models_cfg.get("draft_code") or "")
            speculative_state = _speculative_pair_state(
                models_cfg,
                target_model=target_model,
                draft_model=draft_model,
                pressure_recommends=level in {"moderate", "high"},
            )
            speculative_strategy = strategy
            if level in {"moderate", "high"} and speculative_state["pair_status"] != "valid":
                speculative_strategy = "fast_tier_only_pair_incompatible"

            sample_ts = gpu.get("timestamp")
            if (
                isinstance(sample_ts, (int, float))
                and not isinstance(sample_ts, bool)
                and math.isfinite(sample_ts)
            ):
                sample_timestamp = float(sample_ts)
                age = time.time() - sample_timestamp
                sample_age_seconds = round(age, 4) if age >= 0 else None
            else:
                sample_timestamp = None
                sample_age_seconds = None

            res = {
                "available": available,
                "sample_timestamp": sample_timestamp,
                "sample_age_seconds": sample_age_seconds,
                "telemetry_sampling": False,
                "telemetry_stale": (
                    sample_age_seconds is None
                    or sample_age_seconds > self._sample_wait_timeout_seconds
                ),
                "telemetry_wait_timed_out": False,
                "telemetry_error": None,
                "gpu_name": gpu.get("gpu_name", "GPU"),
                "vendor": gpu.get("vendor", "unknown"),
                "capacity_gpu_index": gpu.get("capacity_gpu_index"),
                "capacity_gpu_identity": gpu.get("capacity_gpu_identity"),
                "vram_total_mb": total_mb,
                "vram_used_mb": metrics["vram_used_mb"],
                "vram_available_mb": metrics["vram_available_mb"],
                "vram_used_pct": metrics["vram_used_pct"],
                "policy_pressure_pct": policy_pressure_pct,
                "policy_headroom_mb": policy_headroom_mb,
                "policy_measurement_basis": measurement_basis,
                "policy_pressure_is_derived": (
                    not bool(measured_percentages)
                    or policy_pressure_pct > max(measured_percentages)
                ),
                "pressure_level": level,
                "pressure_hysteresis_active": pressure_hysteresis_active,
                "context_budget_factor": factor,
                "dynamic_context_tokens": dynamic_context,
                "throttle_background": throttle,
                "battery_saver": battery_saver,
                "speculative_inference": {
                    "draft_model": draft_model,
                    "target_model": target_model,
                    "strategy": speculative_strategy,
                    **speculative_state,
                },
                "pinned_model": (
                    {
                        "model": self._pinned_model,
                        "ttl_remaining_seconds": round(max(0.0, self._pin_expires - now), 1),
                    }
                    if (self._pinned_model and now < self._pin_expires)
                    else None
                ),
            }
            # Adapter counters can describe an integrated device even when
            # no unified counters exist. Keep its host RAM/commit guard active.
            for key in ("integrated", "shared_memory"):
                if key in gpu:
                    res[key] = gpu[key]
            res.update(host_fields)
            if self._pinned_model and now >= self._pin_expires:
                self._pinned_model = None
            self._last_status = res
            self._last_check_time = now
            self._status_generation += 1
            return res

    def sample_vram(self) -> dict[str, Any]:
        """Take a fresh VRAM snapshot for benchmark measurements."""
        return dict(self.status(force=True))

    def _invalidate_status_locked(self) -> None:
        """Invalidate cached pin metadata; caller must hold ``_lock``."""
        self._last_status = {}
        self._last_check_time = 0.0
        self._status_generation += 1

    def pin_model(self, model_name: str, ttl_seconds: float = 300.0) -> dict[str, Any]:
        """Pin a warm model in VRAM to prevent cache thrashing."""
        if not isinstance(model_name, str) or not model_name.strip() or "\x00" in model_name:
            raise ValueError("model_name must be a non-empty string")
        try:
            ttl = float(ttl_seconds)
        except (TypeError, ValueError, OverflowError) as exc:
            raise ValueError("ttl_seconds must be finite and positive") from exc
        if isinstance(ttl_seconds, bool) or not math.isfinite(ttl) or ttl <= 0:
            raise ValueError("ttl_seconds must be finite and positive")
        with self._lock:
            self._pinned_model = model_name.strip()
            self._pin_expires = time.monotonic() + ttl
            self._invalidate_status_locked()
            return {
                "pinned": True,
                "model": self._pinned_model,
                "ttl_seconds": ttl,
            }

    def get_pinned_model(self) -> str | None:
        """Return currently warm-pinned model if TTL has not expired."""
        with self._lock:
            if self._pinned_model and time.monotonic() < self._pin_expires:
                return self._pinned_model
            if self._pinned_model is not None:
                self._invalidate_status_locked()
            self._pinned_model = None
            return None

    def is_model_pinned(self, model_name: str) -> bool:
        """Return True if model is currently warm-pinned and not expired."""
        target = model_name.strip() if isinstance(model_name, str) and "\x00" not in model_name else ""
        if not target:
            return False
        pinned = self.get_pinned_model()
        return pinned == target

    def pinned_model_info(self) -> dict[str, Any] | None:
        """Return active pin metadata if model is currently pinned."""
        with self._lock:
            now = time.monotonic()
            if self._pinned_model and now < self._pin_expires:
                return {
                    "model": self._pinned_model,
                    "ttl_remaining_seconds": round(max(0.0, self._pin_expires - now), 1),
                }
            if self._pinned_model is not None:
                self._invalidate_status_locked()
                self._pinned_model = None
            return None

    def unpin_model(self) -> None:
        """Clear warm model pin."""
        with self._lock:
            self._pinned_model = None
            self._pin_expires = 0.0
            self._invalidate_status_locked()

    def should_throttle_background(self) -> bool:
        """Return True if VRAM pressure requires background GPU tasks to pause or downscale."""
        st = self.status()
        return bool(st.get("throttle_background", False))

    def recommended_context_budget(self, base_tokens: int = 32768) -> int:
        """Compute dynamically scaled context tokens based on graphics memory headroom."""
        if isinstance(base_tokens, bool) or not isinstance(base_tokens, int) or base_tokens < 1:
            raise ValueError("base_tokens must be a positive integer")
        st = self.status()
        try:
            factor = float(st.get("context_budget_factor", 1.0))
        except (TypeError, ValueError, OverflowError):
            factor = 0.125
        if not math.isfinite(factor):
            factor = 0.125
        factor = min(1.0, max(0.0, factor))
        numerator, denominator = factor.as_integer_ratio()
        return max(min(4096, base_tokens), base_tokens * numerator // denominator)

    def get_speculative_pairing(self) -> dict[str, Any]:
        """Return model pair and separate recommendation/configuration/runtime states."""
        st = self.status()
        spec = st.get("speculative_inference", {})
        return {
            "target_model": spec.get("target_model", ""),
            "draft_model": spec.get("draft_model", ""),
            "strategy": spec.get("strategy", "full_capacity"),
            "recommended": spec.get("recommended", False),
            "configured": spec.get("configured", False),
            "pair_status": spec.get("pair_status", "unknown"),
            "runtime_active": spec.get("runtime_active"),
            "runtime_status": spec.get("runtime_status", "unknown"),
        }

    def is_sampling(self) -> bool:
        """Return True if GPU telemetry sampling thread is currently active."""
        with self._lock:
            return bool(self._sampling)

    def active_pinned_model(self) -> str | None:
        """Return name of currently pinned model if any."""
        return self.get_pinned_model()

    def current_pressure_level(self) -> str:
        """Return current pressure level string."""
        st = self.status()
        return str(st.get("pressure_level", "unknown"))
