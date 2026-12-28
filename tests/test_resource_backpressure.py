from __future__ import annotations

import ctypes
import os
import subprocess
import sys
import time
from types import SimpleNamespace

import pytest

from local_ai_hub.async_jobs import AsyncJobManager
import local_ai_hub.async_jobs as async_jobs
from local_ai_hub import gpu_monitor
from local_ai_hub.inference_route import required_inference_device
from local_ai_hub.model_policy import ModelExecutionPolicy
from local_ai_hub.scheduler import AffinityScheduler, QueueFullError, _host_resource_pressure_level
from tests.scheduler_fixture_support import fresh_gpu_resource


@pytest.fixture
def isolated_gpu_platform(monkeypatch):
    monkeypatch.setattr(gpu_monitor, "os", SimpleNamespace(**vars(gpu_monitor.os)))
    monkeypatch.setattr(gpu_monitor, "sys", SimpleNamespace(**vars(gpu_monitor.sys)))


class _Runtime:
    def __init__(self, resource: dict[str, object] | None = None, cache_stats: dict[str, int] | None = None) -> None:
        self.resource = fresh_gpu_resource() if resource is None else resource
        self.cache = cache_stats or {}
        self.resource_status_calls: list[bool] = []
        self.prepare_devices: list[str | None] = []

    def resource_status(self, *, force: bool = False) -> dict[str, object]:
        self.resource_status_calls.append(force)
        return dict(self.resource)

    def cache_stats(self) -> dict[str, int]:
        return dict(self.cache)

    def loaded_model_details(self) -> list[dict[str, object]]:
        return []

    def model_digest(self, _model: str, *, force_refresh: bool = False) -> str:
        return "a" * 64

    def loaded_models(self) -> list[str]:
        return []

    def unload_model(self, _model: str) -> bool:
        return True

    def prepare_model(self, _model: str, **_kwargs: object) -> list[str]:
        self.prepare_devices.append(required_inference_device())
        return []


def _scheduler(tmp_path, resource: dict[str, object] | None = None, **scheduler_cfg) -> AffinityScheduler:
    config = {
        "models": {"fast_code": "fast"},
        "scheduler": {"max_parallel": 1, "max_queue": 8, **scheduler_cfg},
    }
    return AffinityScheduler(_Runtime(resource), config)


def test_foreground_admission_is_degraded_under_resource_pressure(tmp_path) -> None:
    scheduler = _scheduler(
        tmp_path,
        fresh_gpu_resource(pressure_level="high", context_budget_factor=0.5, throttle_background=True),
    )
    try:
        result = scheduler.submit("fast", source="test", execute=lambda: {"success": True})
        assert result["admission"]["state"] == "degraded"
        assert result["admission"]["reason"] == "resource_pressure"
        assert result["admission"]["context_budget_factor"] == 0.5
        assert result["admission"]["queue_age_ms"] >= 0
        assert result["admission"]["retryable"] is False
    finally:
        scheduler.close()


@pytest.mark.parametrize(("percent", "battery_saver"), [(79, True), (80, False)])
def test_battery_saver_blocks_background_but_keeps_foreground_admission(tmp_path, percent, battery_saver) -> None:
    resource = {
        **fresh_gpu_resource(),
        "on_battery": True,
        "battery_percent": percent,
    }
    scheduler = _scheduler(tmp_path, resource, max_parallel=3)
    try:
        assert scheduler._active_parallel_limit() == (1 if battery_saver else 3)
        if battery_saver:
            with pytest.raises(QueueFullError) as exc_info:
                scheduler.submit("fast", source="test", execute=lambda: {}, background=True)
            assert exc_info.value.admission["reason"] == "battery_saver"
        else:
            background = scheduler.submit("fast", source="test", execute=lambda: {}, background=True)
            assert background["admission"]["state"] == "accepted"

        result = scheduler.submit("fast", source="test", execute=lambda: {}, background=False)
        assert result["admission"]["state"] == ("degraded" if battery_saver else "accepted")
        assert result["admission"]["context_budget_factor"] == (0.5 if battery_saver else 1.0)
    finally:
        scheduler.close()


def test_battery_saver_caps_context_in_model_policy_payload() -> None:
    policy = ModelExecutionPolicy({
        "models": {"fast_code": "qwen2.5-coder:7b"},
        "model_execution": {"fast": {
            "context_tokens": 32768, "large_context_tokens": 32768,
            "max_context_tokens": 65536,
        }},
    })
    normal = policy.profile("qwen2.5-coder:7b", role="fast", input_tokens=1, output_tokens=128, vram_free_mb=16384)
    payload, battery = policy.apply_payload(
        "qwen2.5-coder:7b", {"options": {"num_predict": 128}}, role="fast",
        input_tokens=1, output_tokens=128, vram_free_mb=16384, context_budget_factor=0.5,
    )

    assert battery.num_ctx == normal.num_ctx // 2
    assert payload["options"]["num_ctx"] == battery.num_ctx


@pytest.mark.parametrize("power, expected", [
    ({"on_battery": True, "battery_percent": 79}, True),
    ({"on_battery": True, "battery_percent": 80}, False),
    ({"on_battery": False, "battery_percent": 20}, False),
    ({"on_battery": True}, False),
    ({"on_battery": 1, "battery_percent": 79}, False),
])
def test_battery_saver_requires_known_battery_state_and_charge(power, expected) -> None:
    assert gpu_monitor.is_battery_saver_active(power) is expected


def test_linux_power_status_reads_battery_and_external_power(tmp_path, monkeypatch, isolated_gpu_platform) -> None:
    supplies = tmp_path / "power_supply"
    battery = supplies / "BAT0"
    external = supplies / "AC"
    battery.mkdir(parents=True)
    external.mkdir()
    (battery / "type").write_text("Battery\n", encoding="ascii")
    (battery / "capacity").write_text("79\n", encoding="ascii")
    (battery / "status").write_text("Discharging\n", encoding="ascii")
    (external / "type").write_text("Mains\n", encoding="ascii")
    (external / "online").write_text("0\n", encoding="ascii")
    monkeypatch.setattr(gpu_monitor.os, "name", "posix")
    monkeypatch.setattr(gpu_monitor.sys, "platform", "linux")
    monkeypatch.setattr(gpu_monitor, "Path", lambda _path: supplies)

    assert gpu_monitor.get_system_power_status() == {"on_battery": True, "battery_percent": 79}


def test_windows_power_status_reads_system_power_fields(monkeypatch, isolated_gpu_platform) -> None:
    def get_power_status(pointer):
        fields = ctypes.cast(pointer, ctypes.POINTER(ctypes.c_ubyte))
        fields[0] = 0
        fields[2] = 79
        return 1

    monkeypatch.setattr(gpu_monitor.os, "name", "nt")
    monkeypatch.setattr(
        gpu_monitor.ctypes, "windll",
        SimpleNamespace(kernel32=SimpleNamespace(GetSystemPowerStatus=get_power_status)),
        raising=False,
    )

    assert gpu_monitor.get_system_power_status() == {"on_battery": True, "battery_percent": 79}


def test_macos_power_status_reads_pmset_output(monkeypatch, isolated_gpu_platform) -> None:
    monkeypatch.setattr(gpu_monitor.os, "name", "posix")
    monkeypatch.setattr(gpu_monitor.sys, "platform", "darwin")
    monkeypatch.setattr(
        gpu_monitor.subprocess, "run",
        lambda *_args, **_kwargs: SimpleNamespace(returncode=0, stdout="Now drawing from 'Battery Power'\n 79%; discharging\n"),
    )

    assert gpu_monitor.get_system_power_status() == {"on_battery": True, "battery_percent": 79}


@pytest.mark.parametrize("platform", ["windows", "linux", "macos"])
def test_system_power_status_probe_failure_preserves_unknown(platform, monkeypatch, isolated_gpu_platform) -> None:
    def fail_probe(*_args, **_kwargs):
        raise RuntimeError("probe failed")

    if platform == "windows":
        monkeypatch.setattr(gpu_monitor.os, "name", "nt")
        monkeypatch.setattr(
            gpu_monitor.ctypes, "windll",
            SimpleNamespace(kernel32=SimpleNamespace(
                GetSystemPowerStatus=fail_probe,
            )),
            raising=False,
        )
    elif platform == "linux":
        monkeypatch.setattr(gpu_monitor.os, "name", "posix")
        monkeypatch.setattr(gpu_monitor.sys, "platform", "linux")
        monkeypatch.setattr(
            gpu_monitor, "Path",
            lambda _path: SimpleNamespace(iterdir=fail_probe),
        )
    else:
        monkeypatch.setattr(gpu_monitor.os, "name", "posix")
        monkeypatch.setattr(gpu_monitor.sys, "platform", "darwin")
        monkeypatch.setattr(
            gpu_monitor.subprocess, "run",
            fail_probe,
        )

    assert gpu_monitor.get_system_power_status() == {}


def test_macos_power_status_malformed_output_preserves_unknown(monkeypatch, isolated_gpu_platform) -> None:
    monkeypatch.setattr(gpu_monitor.os, "name", "posix")
    monkeypatch.setattr(gpu_monitor.sys, "platform", "darwin")
    monkeypatch.setattr(
        gpu_monitor.subprocess, "run",
        lambda *_args, **_kwargs: SimpleNamespace(returncode=0, stdout=None),
    )

    assert gpu_monitor.get_system_power_status() == {}


def test_foreground_vram_rejection_is_not_mislabeled_as_background():
    scheduler = _scheduler(None, {"available": True, "telemetry_stale": False, "sample_age_seconds": 0.0,
                                  "pressure_level": "nominal", "context_budget_factor": 1.0,
                                  "throttle_background": False, "vram_total_mb": 8192,
                                  "vram_available_mb": 512})
    scheduler._model_vram_bytes = {"fast": 3 * 1024 * 1024 * 1024}
    scheduler._active_model = None
    scheduler.unload_others = False
    executed = []
    try:
        with pytest.raises(QueueFullError) as exc_info:
            scheduler.submit("fast", source="second-opinion", execute=lambda: executed.append(True), background=False)
        assert exc_info.value.admission["reason"] == "vram_budget"
        assert "VRAM" in str(exc_info.value) and "background" not in str(exc_info.value)
        assert executed == []
    finally:
        scheduler.close()


def test_switch_does_not_credit_configured_vram_as_reclaimed():
    scheduler = _scheduler(None, {"available": True, "telemetry_stale": False, "sample_age_seconds": 0.0,
                                  "pressure_level": "nominal", "context_budget_factor": 1.0,
                                  "throttle_background": False, "vram_total_mb": 8192,
                                  "vram_available_mb": 512})
    scheduler._model_vram_bytes = {"old": 4 * 1024**3, "new": 3 * 1024**3}
    scheduler._active_model = "old"
    scheduler.unload_others = True
    scheduler._supports_post_unload_admission = lambda *args, **kwargs: True
    try:
        admission = scheduler._admission(background=False, model="new")
        assert admission["vram_admission"] == "deferred", admission
        assert admission["vram_admission_budget_bytes"] <= 512 * 1024**2
    finally:
        scheduler.close()


def test_case_distinct_active_model_can_defer_until_unload():
    scheduler = _scheduler(None, fresh_gpu_resource(vram_total_mb=8192, vram_available_mb=512))
    scheduler._model_vram_bytes = {"fast": 3 * 1024**3}
    scheduler._active_model = "FAST"
    scheduler.unload_others = True
    scheduler._supports_post_unload_admission = lambda *args, **kwargs: True
    try:
        admission = scheduler._admission(background=False, model="fast")
        assert admission["vram_admission"] == "deferred", admission
    finally:
        scheduler.close()


def test_vram_estimates_do_not_merge_case_distinct_models():
    scheduler = _scheduler(None, model_vram_estimates_bytes={"FAST": 9000, "fast": 1000})
    scheduler.model_policy = SimpleNamespace(profile=lambda *_a, **_kw: SimpleNamespace(num_ctx=8192))
    try:
        rows = [{"name": name, "vram_bytes": size, "placement_observed": True, "context_length": 8192}
                for name, size in (("FAST", 9000), ("fast", 1000))]
        assert scheduler._record_profile_vram(rows) == {"FAST": 9000, "fast": 1000}
        assert scheduler._admission_estimates("FAST")[:2] == (9000, 9000)
        assert scheduler._admission_estimates("fast")[:2] == (1000, 1000)
        assert scheduler._admission_estimates("Fast") == (None, None, True)
        scheduler._record_profile_vram([{**rows[0], "context_length": 4096}, rows[1]])
        assert scheduler._admission_estimates("fast")[:2] == (1000, 1000)
        assert scheduler._admission_estimates("FAST") == (None, None, True)
    finally:
        scheduler.close()


def test_gpu_profile_rejects_inference_when_capacity_telemetry_is_missing(tmp_path) -> None:
    scheduler = _scheduler(tmp_path, {
        "available": False,
        "pressure_level": "unknown",
        "telemetry_error": "sample_pending",
    })
    scheduler.config["hardware"] = {"profile": "high"}
    scheduler.config["_hardware"] = {"profile": "high"}
    executed = []
    try:
        with pytest.raises(QueueFullError) as exc_info:
            scheduler.submit("fast", source="opencode", execute=lambda: executed.append(True))

        assert exc_info.value.admission["reason"] == "vram_telemetry_unavailable"
        assert exc_info.value.admission["vram_admission"] == "unknown"
        assert scheduler.runtime.resource_status_calls and all(
            force is False for force in scheduler.runtime.resource_status_calls
        )
        assert executed == []
    finally:
        scheduler.close()


@pytest.mark.parametrize("resource", [
    {"available": False, "pressure_level": "unknown", "telemetry_error": "sample_pending"},
    {**fresh_gpu_resource(), "telemetry_stale": True, "sample_age_seconds": 9.0},
])
def test_managed_cpu_route_can_run_without_fresh_gpu_sample(tmp_path, resource, monkeypatch) -> None:
    from local_ai_hub import hardware

    scheduler = _scheduler(tmp_path, resource)
    scheduler.runtime.cpu_route_device_for_model = lambda _model: "none"
    scheduler.runtime.cpu_memory_estimate_for_model = lambda *_args, **_kwargs: {"required_memory_bytes": 1024**3}
    monkeypatch.setattr(hardware, "_memory_bytes", lambda: (16 * 1024**3, 8 * 1024**3))
    monkeypatch.setattr(hardware, "_windows_commit_available_bytes", lambda: 8 * 1024**3)
    try:
        result = scheduler.submit(
            "fast", source="cpu-route", background=False,
            execute=lambda: {
                "success": True,
                "_lah_provider": "llama.cpp-cpu",
                "required_device": required_inference_device(),
            },
        )
        assert result["success"] is True
        assert result["required_device"] == "none"
        assert result["admission"]["inference_device"] == "none"
        assert result["admission"]["vram_admission"] == "not_required"
        assert scheduler.runtime.prepare_devices == ["none"]
        assert scheduler.runtime.resource_status_calls and all(
            force is False for force in scheduler.runtime.resource_status_calls
        )
    finally:
        scheduler.close()


def test_managed_cpu_route_checks_actual_ram_for_cold_model_load(tmp_path, monkeypatch) -> None:
    from local_ai_hub import hardware

    scheduler = _scheduler(tmp_path, {"available": False, "pressure_level": "unknown"})
    scheduler.runtime.cpu_route_device_for_model = lambda _model: "none"
    estimated_contexts = []
    scheduler.runtime.cpu_memory_estimate_for_model = lambda _model, context, **_kwargs: estimated_contexts.append(context) or {
        "required_memory_bytes": 6 * 1024**3,
        "size_bytes": 4 * 1024**3,
        "context_tokens": 8192,
        "context_slots": 1,
        "kv_cache_bytes": 1024**3,
    }
    calls = []
    scheduler.runtime.prepare_model = lambda _model, **_kwargs: calls.append("prepare") or []
    monkeypatch.setattr(hardware, "_memory_bytes", lambda: (16 * 1024**3, 5 * 1024**3))
    monkeypatch.setattr(hardware, "_windows_commit_available_bytes", lambda: 10 * 1024**3)
    try:
        with pytest.raises(QueueFullError) as exc_info:
            scheduler.submit("fast", source="cpu-route", execute=lambda: {"success": True})
        assert exc_info.value.reason == "system_memory_pressure"
        assert exc_info.value.admission["operation_not_started"] is True
        assert calls == []

        monkeypatch.setattr(hardware, "_memory_bytes", lambda: (16 * 1024**3, 10 * 1024**3))
        result = scheduler.submit("fast", source="cpu-route", cpu_context_tokens=4096,
                                  execute=lambda: {"success": True})
        assert result["success"] is True
        assert result["admission"]["cpu_memory_admission"] == "admitted"
        assert calls == ["prepare"]
        assert estimated_contexts[-1] == 4096
    finally:
        scheduler.close()


def test_cpu_memory_admission_does_not_treat_unverified_active_name_as_resident(tmp_path, monkeypatch):
    from local_ai_hub import hardware

    scheduler = _scheduler(tmp_path, {"available": False})
    monkeypatch.setattr(hardware, "_memory_bytes", lambda: (16 * 1024**3, 5 * 1024**3))
    monkeypatch.setattr(hardware, "_windows_commit_available_bytes", lambda: 10 * 1024**3)
    scheduler._active_model = "fast"
    scheduler._verified_resident_model = None
    try:
        result = scheduler._cpu_route_memory_admission("fast", {"required_memory_bytes": 6 * 1024**3})
        assert result["state"] == "rejected"
        assert result["cpu_memory_required_bytes"] == 6 * 1024**3
    finally:
        scheduler.close()


def test_cpu_profile_does_not_bypass_missing_gpu_sample_for_gpu_route(tmp_path) -> None:
    scheduler = _scheduler(tmp_path, {
        "available": False,
        "pressure_level": "unknown",
        "telemetry_error": "sample_pending",
    })
    scheduler.config["hardware"] = {"profile": "cpu"}
    scheduler.config["_hardware"] = {"profile": "cpu"}
    scheduler._model_vram_bytes["fast"] = 1024
    try:
        admission = scheduler._admission(background=False, model="fast")
        assert admission["state"] == "rejected"
        assert admission["reason"] == "vram_telemetry_unavailable"
        assert scheduler.runtime.resource_status_calls == [False]
    finally:
        scheduler.close()


def test_cpu_profile_does_not_bypass_stale_gpu_sample(tmp_path) -> None:
    resource = fresh_gpu_resource()
    resource.update(telemetry_stale=True, sample_age_seconds=9.0)
    scheduler = _scheduler(tmp_path, resource)
    scheduler.config["hardware"] = {"profile": "cpu"}
    scheduler.config["_hardware"] = {"profile": "cpu"}
    try:
        admission = scheduler._admission(background=False, model="cpu-model")
        assert admission["state"] == "rejected"
        assert admission["reason"] == "vram_telemetry_stale"
        assert scheduler.runtime.resource_status_calls == [False]
    finally:
        scheduler.close()


def _host_sample(*, ram_used_pct=0.0, cpu_pct=None, cpu_state="unknown", age=0.0):
    total = 16 * 1024**3
    available = int(total * (1.0 - ram_used_pct / 100.0))
    sample_time = time.time() - age
    return {
        "host_ram_total_bytes": total,
        "host_ram_available_bytes": available,
        "host_ram_sample_timestamp": sample_time,
        "host_cpu_utilization_pct": cpu_pct,
        "host_cpu_sample_timestamp": sample_time if cpu_pct is not None else None,
        "host_cpu_sample_state": cpu_state,
    }


def test_fresh_host_cpu_or_ram_pressure_caps_existing_scheduler_parallelism(tmp_path):
    for sample in (
        _host_sample(cpu_pct=91.0, cpu_state="available"),
        _host_sample(ram_used_pct=92.0),
    ):
        scheduler = _scheduler(tmp_path, {**fresh_gpu_resource(), **sample}, max_parallel=4)
        try:
            scheduler._active_model = None
            assert _host_resource_pressure_level(scheduler._resource_status()) == "high"
            assert scheduler._active_parallel_limit() == 1
        finally:
            scheduler.close()


def test_missing_stale_and_first_host_cpu_samples_do_not_limit_scheduler(tmp_path):
    samples = (
        {},
        _host_sample(cpu_pct=99.0, cpu_state="available", age=30.0),
        _host_sample(cpu_pct=None, cpu_state="warming_up"),
    )
    for sample in samples:
        scheduler = _scheduler(tmp_path, {**fresh_gpu_resource(), **sample}, max_parallel=4)
        try:
            scheduler._active_model = None
            assert _host_resource_pressure_level(scheduler._resource_status()) in {None, "nominal"}
            assert scheduler._active_parallel_limit() == 4
        finally:
            scheduler.close()


def test_host_pressure_overlays_but_does_not_replace_vram_admission(tmp_path):
    resource = fresh_gpu_resource(pressure_level="nominal")
    baseline_scheduler = _scheduler(tmp_path, resource)
    try:
        baseline = baseline_scheduler._admission(background=False, model="fast")
    finally:
        baseline_scheduler.close()
    with_host = _scheduler(
        tmp_path, {**resource, **_host_sample(ram_used_pct=96.0)}, max_parallel=4,
    )
    try:
        admission = with_host._admission(background=False, model="fast")
        assert admission["host_resource_pressure_level"] == "critical"
        assert admission["pressure_level"] == "critical"
        assert admission.get("vram_admission") == baseline.get("vram_admission")
        assert admission.get("vram_available_bytes") == baseline.get("vram_available_bytes")
    finally:
        with_host.close()


def test_host_pressure_telemetry_read_for_admission_is_nonblocking(tmp_path):
    runtime = _Runtime({**fresh_gpu_resource(), **_host_sample(ram_used_pct=90.0)})
    scheduler = AffinityScheduler(runtime, {
        "models": {"fast_code": "fast"}, "scheduler": {"max_parallel": 4},
    })
    try:
        scheduler._active_model = None
        assert scheduler._active_parallel_limit() == 1
        assert runtime.resource_status_calls == [False]
    finally:
        scheduler.close()


def test_host_pressure_degrades_foreground_and_rejects_background_under_cpu_route(tmp_path):
    resource = {
        "available": False, "pressure_level": "unknown",
        **_host_sample(ram_used_pct=90.0),
    }
    scheduler = _scheduler(tmp_path, resource, max_parallel=4)
    scheduler.runtime.cpu_route_device_for_model = lambda _model: "none"
    try:
        foreground = scheduler._admission(background=False, model="fast")
        background = scheduler._admission(background=True, model="fast")
        assert foreground["state"] == "degraded"
        assert foreground["host_resource_pressure_level"] == "high"
        assert background["state"] == "rejected"
        assert background["reason"] == "resource_pressure"
    finally:
        scheduler.close()


def test_host_sampler_reads_live_ram_without_inventory_cache_and_keeps_cpu_unknown(monkeypatch, isolated_gpu_platform):
    import local_ai_hub.gpu_monitor as gpu_monitor

    monkeypatch.setattr(gpu_monitor.os, "name", "posix")
    monkeypatch.setattr(gpu_monitor.sys, "platform", "linux")
    monkeypatch.setattr(gpu_monitor, "_memory_bytes", lambda: (16 * 1024**3, 3 * 1024**3))
    monkeypatch.setattr(gpu_monitor, "_cpu_counters", lambda _platform: None)
    monkeypatch.setattr(gpu_monitor, "detect_hardware", lambda: pytest.fail("must not use cached hardware inventory"))
    sample = gpu_monitor.get_host_resource_telemetry()
    assert sample["host_ram_total_bytes"] == 16 * 1024**3
    assert sample["host_ram_available_bytes"] == 3 * 1024**3
    assert sample["host_ram_sample_timestamp"] > 0
    assert "host_cpu_utilization_pct" not in sample


def test_linux_host_cpu_sampler_emits_only_valid_counter_deltas(monkeypatch, isolated_gpu_platform):
    import local_ai_hub.gpu_monitor as gpu_monitor

    monkeypatch.setattr(gpu_monitor.os, "name", "posix")
    monkeypatch.setattr(gpu_monitor.sys, "platform", "linux")
    monkeypatch.setattr(gpu_monitor, "_memory_bytes", lambda: (8 * 1024**3, 4 * 1024**3))
    monkeypatch.setattr(gpu_monitor, "_CPU_COUNTER_BASELINES", {})
    samples = iter([(100, 200), (130, 300), None])
    monkeypatch.setattr(gpu_monitor, "_cpu_counters", lambda _platform: next(samples))

    first = gpu_monitor.get_host_resource_telemetry()
    assert "host_cpu_utilization_pct" not in first
    second = gpu_monitor.get_host_resource_telemetry()
    assert second["host_cpu_utilization_pct"] == 30.0
    assert second["host_cpu_sample_timestamp"] > 0
    missing = gpu_monitor.get_host_resource_telemetry()
    assert "host_cpu_utilization_pct" not in missing


def test_cpu_counter_requires_two_distinct_samples_before_pressure_use():
    from local_ai_hub.vram_balancer import VRAMBalancer

    balancer = VRAMBalancer()
    first = balancer._apply_host_cpu_warmup({
        "host_cpu_utilization_pct": 97.0, "host_cpu_sample_timestamp": 100.0,
    })
    assert first["host_cpu_utilization_pct"] is None
    assert first["host_cpu_sample_state"] == "warming_up"
    repeated = balancer._apply_host_cpu_warmup({
        "host_cpu_utilization_pct": 97.0, "host_cpu_sample_timestamp": 100.0,
    })
    assert repeated["host_cpu_utilization_pct"] is None
    assert repeated["host_cpu_sample_state"] == "sample_reused"
    second = balancer._apply_host_cpu_warmup({
        "host_cpu_utilization_pct": 97.0, "host_cpu_sample_timestamp": 101.5,
    })
    assert second["host_cpu_utilization_pct"] == 97.0
    assert second["host_cpu_sample_state"] == "available"


def test_linux_cpu_counter_parser_reads_only_aggregate_bounded_line(monkeypatch):
    import builtins
    from io import BytesIO
    import local_ai_hub.gpu_monitor as gpu_monitor

    monkeypatch.setattr(builtins, "open", lambda *_args, **_kwargs: BytesIO(
        b"cpu 10 2 3 80 5 1 1 0 99 99\ncpu0 1 0 0 8\n"
    ))
    # Guest fields (after the first eight counters) are excluded to avoid
    # double-counting; iowait is idle.
    assert gpu_monitor._linux_cpu_counters() == (17, 102, 10, 2, 3, 80, 5, 1, 1, 0)


def test_macos_cpu_states_aggregate_and_reject_incomplete_or_invalid_samples():
    import local_ai_hub.gpu_monitor as gpu_monitor

    assert gpu_monitor._aggregate_macos_cpu_states([10, 5, 80, 5, 20, 10, 60, 10], 2) == (
        60, 200, 10, 5, 80, 5, 20, 10, 60, 10,
    )
    assert gpu_monitor._aggregate_macos_cpu_states([10, 5, 80], 1) is None
    assert gpu_monitor._aggregate_macos_cpu_states([10, -1, 80, 5], 1) is None


@pytest.mark.parametrize(("return_code", "expected"), [
    (0, (30, 100, 10, 20, 70, 0)),
    (5, None),
])
def test_macos_mach_counter_call_releases_allocated_buffer_on_success_and_error(
    monkeypatch, return_code, expected,
):
    import ctypes
    from types import SimpleNamespace
    import local_ai_hub.gpu_monitor as gpu_monitor

    lib = SimpleNamespace()
    released = []
    lib.mach_host_self = lambda: 1

    def host_processor_info(_host, _flavor, cpu_count_out, info_out, info_count_out):
        ctypes.cast(cpu_count_out, ctypes.POINTER(ctypes.c_uint32))[0] = 1
        states = (ctypes.c_uint32 * 4)(10, 20, 70, 0)
        lib.states = states
        ctypes.cast(info_out, ctypes.POINTER(ctypes.POINTER(ctypes.c_uint32)))[0] = ctypes.cast(
            states, ctypes.POINTER(ctypes.c_uint32),
        )
        ctypes.cast(info_count_out, ctypes.POINTER(ctypes.c_uint32))[0] = 4
        return return_code

    def vm_deallocate(task, address, size):
        released.append((task, address.value, size))
        return 0

    lib.host_processor_info = host_processor_info
    lib.vm_deallocate = vm_deallocate
    monkeypatch.setattr(gpu_monitor.ctypes, "CDLL", lambda _path: lib)
    monkeypatch.setattr(gpu_monitor, "_macos_task_self_port", lambda _lib: 77)

    assert gpu_monitor._macos_cpu_counters() == expected
    assert len(released) == 1
    assert released[0][0] == 77
    assert released[0][1] == ctypes.addressof(lib.states)
    assert released[0][2] == 4 * ctypes.sizeof(ctypes.c_uint32)


def test_cpu_delta_counter_warmup_reset_missing_and_platform_absence(monkeypatch):
    import local_ai_hub.gpu_monitor as gpu_monitor

    monkeypatch.setattr(gpu_monitor, "_CPU_COUNTER_BASELINES", {})
    assert gpu_monitor._cpu_delta_percent("linux", (100, 200)) is None  # first sample
    assert gpu_monitor._cpu_delta_percent("linux", (130, 300)) == 30.0
    assert gpu_monitor._cpu_delta_percent("linux", (130, 300)) is None  # no delta
    assert gpu_monitor._cpu_delta_percent("linux", (5, 10)) is None  # counter reset/rebase
    assert gpu_monitor._cpu_delta_percent("linux", (10, 30)) == 25.0
    assert gpu_monitor._cpu_delta_percent("linux", None) is None
    assert gpu_monitor._cpu_delta_percent("linux", (20, 50)) == 50.0
    assert gpu_monitor._cpu_counters("win32") is None


def test_cpu_delta_rejects_busy_over_total_and_rebases_after_component_reset(monkeypatch):
    import local_ai_hub.gpu_monitor as gpu_monitor

    monkeypatch.setattr(gpu_monitor, "_CPU_COUNTER_BASELINES", {})
    assert gpu_monitor._cpu_delta_percent("linux", (10, 100)) is None
    assert gpu_monitor._cpu_delta_percent("linux", (30, 110)) is None  # busy delta exceeds total
    assert gpu_monitor._cpu_delta_percent("linux", (35, 120)) == 50.0  # rebased at prior sample

    monkeypatch.setattr(gpu_monitor, "_CPU_COUNTER_BASELINES", {})
    assert gpu_monitor._cpu_delta_percent("darwin", (100, 200, 60, 40, 90, 10)) is None
    # Aggregate totals still rise, but an individual cumulative state rolled back.
    assert gpu_monitor._cpu_delta_percent("darwin", (110, 210, 40, 70, 90, 10)) is None
    assert gpu_monitor._cpu_delta_percent("darwin", (120, 230, 50, 80, 90, 10)) == 50.0


def test_vram_status_does_not_wait_for_host_resource_probe():
    import threading
    from unittest.mock import patch
    from local_ai_hub.vram_balancer import VRAMBalancer

    started = threading.Event()
    release = threading.Event()

    def blocked_host_sample():
        started.set()
        release.wait(timeout=2.0)
        return {}

    balancer = VRAMBalancer()
    with patch("local_ai_hub.vram_balancer.get_gpu_telemetry", return_value=fresh_gpu_resource()), patch(
        "local_ai_hub.vram_balancer.get_host_resource_telemetry", side_effect=blocked_host_sample,
    ):
        began = time.monotonic()
        status = balancer.status()
        assert time.monotonic() - began < 0.2
        assert status["telemetry_sampling"] is True
        assert started.wait(timeout=1.0)
        release.set()
        completed = balancer.status(force=True)
        assert completed["available"] is True


def test_stale_gpu_sample_is_rejected_without_forced_refresh(tmp_path) -> None:
    resource = fresh_gpu_resource()
    resource.update(telemetry_stale=True, sample_age_seconds=9.0)
    scheduler = _scheduler(tmp_path, resource)
    scheduler.config["hardware"] = {"profile": "high"}
    scheduler.config["_hardware"] = {"profile": "high"}
    try:
        with pytest.raises(QueueFullError) as exc_info:
            scheduler.submit("fast", source="test", execute=lambda: {"success": True})

        assert exc_info.value.admission["reason"] == "vram_telemetry_stale"
        assert scheduler.runtime.resource_status_calls == [False]
    finally:
        scheduler.close()


def test_async_vram_rejection_is_not_mislabeled_as_background():
    scheduler = _scheduler(None, {"available": True, "telemetry_stale": False, "sample_age_seconds": 0.0,
                                  "pressure_level": "nominal", "context_budget_factor": 1.0,
                                  "throttle_background": False, "vram_total_mb": 8192,
                                  "vram_available_mb": 0})
    try:
        with pytest.raises(QueueFullError) as exc_info:
            scheduler.enqueue("fast", source="manual", execute=lambda: {"success": True}, background=False)
        assert exc_info.value.admission["reason"] == "vram_budget"
        assert "VRAM" in str(exc_info.value) and "background" not in str(exc_info.value)
    finally:
        scheduler.close()


@pytest.mark.parametrize(("placement_observed", "size_bytes", "vram_bytes", "cpu_bytes", "context_length", "expected"), [
    (True, 6 * 1024**3, 6 * 1024**3, 0, 16384, "admitted"),
    (True, 6 * 1024**3, 6 * 1024**3 - 512 * 1024**2, 512 * 1024**2, 16384, "admitted"),
    (False, 6 * 1024**3, 6 * 1024**3 - 512 * 1024**2, 512 * 1024**2, 16384, "rejected"),
    (True, 6 * 1024**3, 6 * 1024**3 - 512 * 1024**2, 0, 16384, "rejected"),
    (True, 6 * 1024**3, 6 * 1024**3, 0, 8192, "rejected"),
])
def test_vram_admission_recognizes_only_observed_resident_model_with_sufficient_context(
    placement_observed: bool, size_bytes: int, vram_bytes: int, cpu_bytes: int,
    context_length: int, expected: str,
) -> None:
    scheduler = _scheduler(None, {
        "available": True, "telemetry_stale": False, "sample_age_seconds": 0.0,
        "pressure_level": "nominal", "context_budget_factor": 1.0,
        "throttle_background": False, "vram_total_mb": 8192,
        "vram_available_mb": 512,
    }, max_loaded_models=2)
    scheduler._model_vram_bytes = {"fast": 3 * 1024 * 1024 * 1024}
    scheduler._active_model = "other"
    scheduler.runtime.loaded_model_details = lambda **_kwargs: [{
        "name": "fast", "size_bytes": size_bytes,
        "vram_bytes": vram_bytes, "cpu_bytes": cpu_bytes,
        "context_length": context_length, "placement_observed": placement_observed, "digest": "a" * 64,
    }]
    scheduler.runtime.model_policy = SimpleNamespace(
        profile=lambda _model: SimpleNamespace(num_ctx=16384),
    )
    try:
        result = scheduler._admission(background=False, model="fast")
        assert result["vram_admission"] == expected
        if expected == "admitted":
            assert result["vram_incremental_required_bytes"] == 0
            assert result["vram_estimate_source"] == "resident"
    finally:
        scheduler.close()


def test_llama_runner_measured_hybrid_placement_is_reused_at_request_admission() -> None:
    from local_ai_hub.llama_cpp import _runner_memory_fields

    measured = _runner_memory_fields({
        "status": {"value": "loaded"},
        "memory": {"status": "measured", "effective": {"n_ctx": 8192, "devices": [
            {"kind": "device", "name": "CUDA0", "total": 16 * 1024**3,
             "free": 512 * 1024**2, "model": 9 * 1024**3,
             "context": 1024**3, "compute": 1024**3},
            {"kind": "host", "name": "Host", "model": 24 * 1024**3,
             "context": 0, "compute": 256 * 1024**2},
        ]}},
    })
    scheduler = _scheduler(None, {
        "available": True, "telemetry_stale": False, "sample_age_seconds": 0.0,
        "pressure_level": "nominal", "context_budget_factor": 1.0,
        "throttle_background": False, "vram_total_mb": 16384,
        "vram_available_mb": 512,
    }, max_loaded_models=2)
    scheduler._model_vram_bytes = {"fast": 3 * 1024**3}
    scheduler._active_model = "other"
    scheduler.runtime.loaded_model_details = lambda **_kwargs: [{"name": "fast", "digest": "a" * 64, **measured}]
    scheduler.runtime.model_policy = SimpleNamespace(profile=lambda _model: SimpleNamespace(num_ctx=8192))
    try:
        result = scheduler._admission(background=False, model="fast", request_context_tokens=8192)
        assert result["vram_admission"] == "admitted"
        assert result["vram_incremental_required_bytes"] == 0
        assert result["vram_estimate_source"] == "resident"
    finally:
        scheduler.close()


@pytest.mark.parametrize(("adaptive_fit", "expected"), [(True, "adaptive"), (False, "rejected")])
def test_configured_vram_upper_bound_yields_only_to_explicit_runner_adaptive_moe_fit(
    adaptive_fit: bool, expected: str,
) -> None:
    scheduler = _scheduler(None, {
        "available": True, "telemetry_stale": False, "sample_age_seconds": 0.0,
        "pressure_level": "nominal", "context_budget_factor": 1.0,
        "throttle_background": False, "vram_total_mb": 8192,
        "vram_available_mb": 1024,
    }, model_vram_estimates_bytes={"fast": 4 * 1024**3})
    observed_strategies = []
    scheduler.runtime.adaptive_moe_fit_for_model = lambda model, *, task_strategy=None: (
        observed_strategies.append(task_strategy) or (model == "fast" and adaptive_fit)
    )
    try:
        result = scheduler._admission(background=False, model="fast", task_strategy="vision")
        assert result["vram_admission"] == expected
        assert observed_strategies == ["vision"]
        if adaptive_fit:
            assert result["state"] == "accepted"
            assert result["vram_estimate_source"] == "runner_adaptive_moe_fit"
            assert "vram_incremental_required_bytes" not in result
        else:
            assert result["reason"] == "vram_budget"
            assert result["vram_incremental_required_bytes"] == 4 * 1024**3
    finally:
        scheduler.close()


@pytest.mark.parametrize(("background", "external_store", "host_headroom", "expected"), [
    (False, None, True, "adaptive"),
    (True, None, True, "unknown"),
    (False, object(), True, "unknown"),
    (False, None, False, "unknown"),
])
def test_unknown_vram_uses_runner_fit_only_for_foreground_without_external_lease(
    background: bool, external_store: object | None, host_headroom: bool, expected: str,
) -> None:
    now = time.time()
    host_sample = ({
        "host_ram_total_bytes": 32 * 1024**3,
        "host_ram_available_bytes": 8 * 1024**3,
        "host_ram_sample_timestamp": now,
        **({
            "host_commit_available_bytes": 8 * 1024**3,
            "host_commit_sample_timestamp": now,
            "host_commit_sample_state": "available",
        } if os.name == "nt" else {}),
    } if host_headroom else {})
    scheduler = _scheduler(None, {
        "available": False, "telemetry_stale": True,
        "pressure_level": "unknown", "context_budget_factor": 1.0,
        "throttle_background": False,
        **host_sample,
    })
    scheduler.runtime.adaptive_moe_fit_for_model = lambda model, *, task_strategy=None: model == "fast"
    scheduler._external_gpu_store = external_store
    try:
        result = scheduler._admission(background=background, model="fast", task_strategy="reasoning")
        assert result["vram_admission"] == expected
        if expected == "adaptive":
            assert result["state"] == "accepted"
            assert result["reason"] == "runner_adaptive_moe_fit_capacity_unknown"
            assert result["vram_estimate_source"] == "runner_adaptive_moe_fit"
            assert result["vram_capacity_state"] == "unknown"
        else:
            assert result["state"] == "rejected"
            assert result["reason"] == "vram_telemetry_unavailable"
    finally:
        scheduler.close()


def test_post_unload_admission_uses_runner_fit_only_for_explicit_strategy() -> None:
    now = time.time()
    scheduler = _scheduler(None, {
        "available": True, "telemetry_stale": False, "sample_age_seconds": 0.0,
        "pressure_level": "nominal", "context_budget_factor": 1.0,
        "throttle_background": False, "vram_total_mb": 8192,
        "vram_available_mb": 1024,
        "host_ram_total_bytes": 32 * 1024**3,
        "host_ram_available_bytes": 8 * 1024**3,
        "host_ram_sample_timestamp": now,
        **({
            "host_commit_available_bytes": 8 * 1024**3,
            "host_commit_sample_timestamp": now,
            "host_commit_sample_state": "available",
        } if os.name == "nt" else {}),
    }, model_vram_estimates_bytes={"fast": 4 * 1024**3})
    observed_strategies = []
    scheduler.runtime.adaptive_moe_fit_for_model = lambda model, *, task_strategy=None: (
        observed_strategies.append(task_strategy) or (model == "fast" and task_strategy == "vision")
    )
    try:
        result = scheduler._post_unload_vram_admission("fast", task_strategy="vision", adaptive_refit=True)
        assert result["state"] == "admitted"
        assert result["vram_admission"] == "adaptive"
        assert result["vram_estimate_source"] == "runner_adaptive_moe_fit"
        assert observed_strategies == ["vision"]
    finally:
        scheduler.close()


def test_post_unload_adaptive_refit_requires_fresh_host_headroom() -> None:
    scheduler = _scheduler(None, {
        "available": True, "telemetry_stale": False, "sample_age_seconds": 0.0,
        "pressure_level": "nominal", "context_budget_factor": 1.0,
        "throttle_background": False, "vram_total_mb": 8192,
        "vram_available_mb": 4096,
    })
    scheduler.runtime.adaptive_moe_fit_for_model = lambda model, *, task_strategy=None: model == "fast"
    try:
        result = scheduler._post_unload_vram_admission("fast", adaptive_refit=True)
        assert result["state"] == "rejected"
        assert result["reason"] == "host_memory_headroom_unavailable"
        assert result["vram_admission"] == "unknown"
    finally:
        scheduler.close()


def test_observed_resident_model_uses_the_effective_request_context() -> None:
    scheduler = _scheduler(None, {
        "available": True, "telemetry_stale": False, "sample_age_seconds": 0.0,
        "pressure_level": "nominal", "context_budget_factor": 1.0,
        "throttle_background": False, "vram_total_mb": 8192,
        "vram_available_mb": 512,
    }, max_loaded_models=2)
    scheduler._model_vram_bytes = {"fast": 3 * 1024**3}
    scheduler._active_model = "other"
    scheduler.runtime.loaded_model_details = lambda **_kwargs: [{
        "name": "fast", "size_bytes": 6 * 1024**3,
        "vram_bytes": 5 * 1024**3, "cpu_bytes": 1024**3,
        "context_length": 8192, "placement_observed": True, "digest": "a" * 64,
    }]
    scheduler.runtime.model_policy = SimpleNamespace(profile=lambda _model: SimpleNamespace(num_ctx=32768))
    try:
        result = scheduler._admission(
            background=False, model="fast", request_context_tokens=8192,
        )
        assert result["vram_admission"] == "admitted"
        assert result["vram_incremental_required_bytes"] == 0
        assert result["vram_estimate_source"] == "resident"
    finally:
        scheduler.close()


@pytest.mark.parametrize(("task_strategy", "expected"), [("fast", True), ("smart", False)])
def test_resident_context_uses_explicit_task_strategy(task_strategy: str, expected: bool) -> None:
    from local_ai_hub.model_policy import ModelExecutionPolicy

    scheduler = _scheduler(None)
    scheduler.runtime.supports_task_strategy_routing = True
    scheduler.runtime.model_policy = ModelExecutionPolicy({
        "model_execution": {
            "fast": {"context_tokens": 8192, "large_context_tokens": 8192},
            "smart": {"context_tokens": 16384, "large_context_tokens": 16384},
        },
    })
    row = {
        "name": "shared-model", "size_bytes": 6 * 1024**3,
        "vram_bytes": 5 * 1024**3, "cpu_bytes": 1024**3,
        "context_length": 8192, "placement_observed": True, "digest": "a" * 64,
    }
    scheduler.runtime.loaded_model_details_for_strategy = (
        lambda model, *, task_strategy=None, **_kwargs: [row]
    )
    try:
        assert scheduler._is_gpu_resident_for_model(
            "shared-model", task_strategy=task_strategy,
        ) is expected
    finally:
        scheduler.close()


@pytest.mark.parametrize("task_strategy", [None, "fast"])
def test_residency_from_other_tier_does_not_bypass_vram_admission(task_strategy: str | None) -> None:
    scheduler = _scheduler(None, {
        "available": True, "telemetry_stale": False, "sample_age_seconds": 0.0,
        "pressure_level": "nominal", "context_budget_factor": 1.0,
        "throttle_background": False, "vram_total_mb": 8192,
        "vram_available_mb": 512,
    }, model_vram_estimates_bytes={"shared-model": 3 * 1024**3})
    scheduler.runtime.supports_task_strategy_routing = True
    scheduler.runtime.model_policy = SimpleNamespace(
        profile=lambda _model, **_kwargs: SimpleNamespace(num_ctx=8192),
    )
    scheduler.runtime.loaded_model_details = lambda **_kwargs: [{
        "name": "shared-model", "size_bytes": 6 * 1024**3,
        "vram_bytes": 5 * 1024**3, "cpu_bytes": 1024**3,
        "context_length": 8192, "placement_observed": True, "digest": "a" * 64,
    }]
    routed_calls = []
    scheduler.runtime.loaded_model_details_for_strategy = (
        lambda model, *, task_strategy=None, **_kwargs: routed_calls.append((model, task_strategy)) or []
    )
    try:
        result = scheduler._admission(
            background=False, model="shared-model", task_strategy=task_strategy,
        )
        assert result["state"] == "rejected"
        assert result["reason"] == "vram_budget"
        assert result["vram_admission"] == "rejected"
        assert routed_calls == [("shared-model", task_strategy)]
    finally:
        scheduler.close()


def test_observed_resident_model_is_not_recharged_against_external_gpu_lease() -> None:
    scheduler = _scheduler(None, {
        "available": True, "telemetry_stale": False, "sample_age_seconds": 0.0,
        "pressure_level": "nominal", "context_budget_factor": 1.0,
        "throttle_background": False, "vram_total_mb": 8192,
        "vram_available_mb": 512,
    }, max_loaded_models=2)
    scheduler._model_vram_bytes = {"fast": 3 * 1024**3}
    scheduler._active_model = "other"
    scheduler.runtime.loaded_model_details = lambda **_kwargs: [{
        "name": "fast", "size_bytes": 6 * 1024**3,
        "vram_bytes": 5 * 1024**3, "cpu_bytes": 1024**3,
        "context_length": 16384, "placement_observed": True, "digest": "a" * 64,
    }]
    scheduler.runtime.model_policy = SimpleNamespace(profile=lambda _model: SimpleNamespace(num_ctx=16384))
    scheduler._owned_internal_gpu_digest = lambda: None
    scheduler._external_gpu_store = SimpleNamespace(capacity_snapshot_with_reason=lambda **_kwargs: ({
        "reservation": None,
        "leases": [{"requested_bytes": 1024**3}],
    }, "ok"))
    try:
        result = scheduler._admission(background=False, model="fast")
        assert result["vram_admission"] == "admitted"
        assert result["vram_incremental_required_bytes"] == 0
        assert result["vram_estimate_source"] == "resident"
    finally:
        scheduler.close()


def test_stale_active_model_does_not_bypass_vram_admission() -> None:
    scheduler = _scheduler(None, {
        "available": True, "telemetry_stale": False, "sample_age_seconds": 0.0,
        "pressure_level": "nominal", "context_budget_factor": 1.0,
        "throttle_background": False, "vram_total_mb": 8192,
        "vram_available_mb": 512,
    })
    scheduler._model_vram_bytes = {"fast": 3 * 1024 * 1024 * 1024}
    scheduler._active_model = "fast"
    scheduler.runtime.loaded_model_details = lambda **_kwargs: []
    scheduler.runtime.model_policy = SimpleNamespace(
        profile=lambda _model: SimpleNamespace(num_ctx=16384),
    )
    try:
        result = scheduler._admission(background=False, model="fast")
        assert result["vram_admission"] == "rejected"
        assert result["vram_incremental_required_bytes"] == 3 * 1024 * 1024 * 1024
    finally:
        scheduler.close()


@pytest.mark.parametrize("changes,uncertain", [
    ({}, False),
    ({"_lah_backend_completed": False}, True),
    ({"stop_reason": "other"}, True),
    ({"outcome_unknown": True}, True),
    ({"timed_out": True}, True),
    ({"preempted": True}, True),
    ({"cancelled": True}, True),
    ({"cleanup_unconfirmed": True}, True),
    ({"_lah_partial_response": True}, True),
    ({"in_progress": True}, True),
    ({"timed_out": "true"}, True),
    ({"outcome_unknown": 1}, True),
    ({"cleanup_unconfirmed": None}, True),
    ({"error_code": "other"}, True),
    ({"terminal": False}, True),
    ({"retryable": True}, True),
])
def test_only_confirmed_length_completion_avoids_unknown_gpu_reservation(changes, uncertain):
    scheduler = _scheduler(None)
    response = {"success": False, "output_truncated": True, "stop_reason": "length",
                "error_code": "model_output_truncated", "terminal": True, "retryable": False,
                "_lah_backend_completed": True, **changes}
    try:
        result = scheduler.submit("fast", source="test", execute=lambda: response)
        assert result["success"] is False
        assert scheduler._internal_gpu_uncertain is uncertain
    finally:
        scheduler.close()


def test_background_admission_rejects_critical_pressure() -> None:
    scheduler = _scheduler(
        None,
        fresh_gpu_resource(pressure_level="critical", context_budget_factor=0.25, throttle_background=True),
    )
    try:
        with pytest.raises(QueueFullError) as exc_info:
            scheduler.enqueue("fast", source="background", execute=lambda: {"success": True})
        error = exc_info.value
        assert error.admission["state"] == "rejected"
        assert error.admission["reason"] == "resource_pressure"
        assert error.admission["retryable"] is True
    finally:
        scheduler.close()


def test_scheduler_status_marks_bounded_pending_and_cache_stats() -> None:
    cache = {f"entry-{index}": index for index in range(8)}
    runtime = _Runtime(cache_stats=cache)
    scheduler = AffinityScheduler(
        runtime,
        {
            "models": {"fast_code": "fast"},
            "scheduler": {
                "max_parallel": 1,
                "max_queue": 8,
                "status_max_items": 2,
                "cache_stats_max_items": 3,
            },
        },
    )
    try:
        jobs = [scheduler.enqueue("fast", source=f"queued-{i}", execute=lambda: {"success": True}) for i in range(3)]
        status = scheduler.status()
        assert len(status["pending_jobs"]) == 2
        assert status["pending_jobs_total"] == 3
        assert status["pending_jobs_truncated"] is True
        assert status["cache_stats"]["truncated"] is True
        assert status["cache_stats"]["state"] == "limited"
        assert len(status["cache_stats"]["items"]) == 3
        assert all(not job.done.is_set() for job in jobs)
    finally:
        scheduler.close()


@pytest.mark.parametrize(("provider", "expected_state", "expected_total"), [
    (None, "unknown", None),
    (lambda: {}, "known", 0),
    (lambda: [], "unknown", None),
])
def test_scheduler_cache_stats_distinguish_unknown_from_observed_zero(
    provider, expected_state: str, expected_total: int | None,
) -> None:
    runtime = _Runtime()
    runtime.cache_stats = provider
    scheduler = AffinityScheduler(runtime, {"models": {"fast_code": "fast"}})
    try:
        stats = scheduler.status()["cache_stats"]
        assert stats["state"] == expected_state
        assert stats["total"] == expected_total
    finally:
        scheduler.close()


def test_scheduler_cache_stats_report_provider_failure_without_fabricating_zero() -> None:
    runtime = _Runtime()

    def fail():
        raise RuntimeError("synthetic provider failure")

    runtime.cache_stats = fail
    scheduler = AffinityScheduler(runtime, {"models": {"fast_code": "fast"}})
    try:
        stats = scheduler.status()["cache_stats"]
        assert stats["state"] == "degraded"
        assert stats["total"] is None
    finally:
        scheduler.close()


def test_async_admission_states_and_queued_result_are_explicit(tmp_path) -> None:
    class _NominalScheduler:
        def resource_status(self) -> dict[str, object]:
            return {
                "available": True, "telemetry_stale": False, "sample_age_seconds": 0.0,
                "pressure_level": "nominal", "context_budget_factor": 1.0, "throttle_background": False,
            }

    manager = AsyncJobManager(
        {
            "models": {"general": "fixture"}, "server": {"state_dir": str(tmp_path / "state")},
            "async_jobs": {"max_pending": 1},
            "_hardware": {"profile": "high"},
        },
        scheduler=_NominalScheduler(),
        artifacts=None,
        executor=lambda _action, _payload: {"success": True},
    )
    try:
        first = manager.submit("reason", {"task": "first"}, dispatch_delay_seconds=30)
        assert first["admission"]["state"] == "accepted"
        assert first["state"] == "queued"
        assert manager.result(first["job_id"])["success"] is False

        second = manager.submit("reason", {"task": "second"})
        assert second["admission"]["state"] == "rejected"
        assert second["state"] == "rejected"
        assert second["retryable"] is True
        assert second["terminal"] is False
    finally:
        manager.cancel(first["job_id"])
        manager.close()


def test_async_queue_defers_model_capacity_check_until_dispatch(tmp_path) -> None:
    class _PressureScheduler:
        def __init__(self) -> None:
            self.probes = 0

        def _resource_status(self) -> dict[str, object]:
            self.probes += 1
            return {"pressure_level": "high", "context_budget_factor": 0.5, "throttle_background": False}

    scheduler = _PressureScheduler()
    manager = AsyncJobManager(
        {
            "models": {"general": "fixture"}, "server": {"state_dir": str(tmp_path / "state")},
            "async_jobs": {"max_pending": 1},
            "_hardware": {"profile": "high"},
        },
        scheduler=scheduler,
        artifacts=None,
        executor=lambda _action, _payload: {"success": True},
    )
    try:
        submitted = manager.submit("reason", {"task": "pressure"}, dispatch_delay_seconds=30)
        assert submitted["admission"]["state"] == "accepted"
        assert submitted["admission"]["reason"] == "model_capacity_checked_at_dispatch"
        assert scheduler.probes == 0
    finally:
        manager.cancel(submitted["job_id"])
        manager.close()


def test_async_cancel_terminates_registered_process(tmp_path) -> None:
    manager = AsyncJobManager(
        {"models": {"general": "fixture"}, "server": {"state_dir": str(tmp_path / "state")}, "_hardware": {"profile": "high"}},
        scheduler=None,
        artifacts=None,
        executor=lambda _action, _payload: {"success": True},
    )
    process = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    try:
        submitted = manager.submit("reason", {"task": "process"}, dispatch_delay_seconds=30)
        manager.register_process(submitted["job_id"], process)
        cancelled = manager.cancel(submitted["job_id"])
        process.wait(timeout=3)
        assert cancelled["admission"]["state"] == "accepted"
        assert process.poll() is not None
        assert manager.status(submitted["job_id"])["state"] == "cancelled"
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()
        manager.close()


def test_async_cleanup_uses_managed_process_tree_owner(tmp_path, monkeypatch) -> None:
    manager = AsyncJobManager(
        {"server": {"state_dir": str(tmp_path / "state")}, "_hardware": {"profile": "high"}},
        scheduler=None,
        artifacts=None,
        executor=lambda _action, _payload: {"success": True},
    )

    class _ManagedProcess:
        pid = 12345
        _local_ai_process_group = 12345
        _local_ai_process_identity = {"pid": 12345, "creation_identity": 1}

        def __init__(self) -> None:
            self.waited = False

        def poll(self):
            return 0 if self.waited else None

        def wait(self, timeout=None):
            self.waited = True
            return 0

        def terminate(self):
            raise AssertionError("managed process tree must use its ownership handle")

    process = _ManagedProcess()
    calls = []
    monkeypatch.setattr(
        async_jobs,
        "terminate_tree",
        lambda pid, **kwargs: calls.append((pid, kwargs)) or True,
    )
    try:
        manager.register_process("job", process)
        manager._cleanup_processes("job")
        assert calls == [(process.pid, {"grace_seconds": 1.0, "process_handle": process})]
        assert process.waited is True
    finally:
        manager.close()


def test_async_cleanup_does_not_assume_exited_leader_means_tree_stopped(tmp_path, monkeypatch) -> None:
    manager = AsyncJobManager(
        {"server": {"state_dir": str(tmp_path / "state")}, "_hardware": {"profile": "high"}},
        scheduler=None,
        artifacts=None,
        executor=lambda _action, _payload: {"success": True},
    )

    class _ExitedManagedProcess:
        pid = 12348
        _local_ai_process_group = 12348
        _local_ai_process_identity = {"pid": 12348, "creation_identity": 4}

        def poll(self):
            return 0

        def wait(self, timeout=None):
            return 0

        def terminate(self):
            raise AssertionError("managed process tree must not use leader-only termination")

    process = _ExitedManagedProcess()
    calls = []
    monkeypatch.setattr(
        async_jobs,
        "terminate_tree",
        lambda pid, **kwargs: calls.append((pid, kwargs)) or False,
    )
    try:
        manager.register_process("job", process)
        assert manager._cleanup_processes("job") is False
        assert calls == [(process.pid, {"grace_seconds": 1.0, "process_handle": process})]
        assert manager._processes["job"] == [process]
    finally:
        manager.close()


def test_async_cancel_reports_unknown_when_tree_cleanup_is_unconfirmed(tmp_path, monkeypatch) -> None:
    manager = AsyncJobManager(
        {"models": {"general": "fixture"}, "server": {"state_dir": str(tmp_path / "state")}, "_hardware": {"profile": "high"}},
        scheduler=None,
        artifacts=None,
        executor=lambda _action, _payload: {"success": True},
    )

    class _ManagedProcess:
        pid = 12346
        _local_ai_process_group = 12346
        _local_ai_process_identity = {"pid": 12346, "creation_identity": 2}

        def poll(self):
            return None

        def wait(self, timeout=None):
            raise AssertionError("unconfirmed cleanup must not wait as if the tree stopped")

        def terminate(self):
            raise AssertionError("managed process tree must not fall back to a leader signal")

    monkeypatch.setattr(async_jobs, "terminate_tree", lambda *_args, **_kwargs: False)
    process = _ManagedProcess()
    try:
        submitted = manager.submit("reason", {"task": "cleanup"}, dispatch_delay_seconds=30)
        manager.register_process(submitted["job_id"], process)
        cancelled = manager.cancel(submitted["job_id"])
        assert cancelled["state"] == "outcome_unknown"
        assert cancelled["outcome_unknown"] is True
        assert cancelled["retryable"] is False
        assert manager.status(submitted["job_id"])["state"] == "outcome_unknown"
        assert manager._processes[submitted["job_id"]] == [process]
    finally:
        manager.close()


def test_async_worker_records_unknown_when_process_tree_cleanup_fails(tmp_path, monkeypatch) -> None:
    import threading

    class _ManagedProcess:
        pid = 12347
        _local_ai_process_group = 12347
        _local_ai_process_identity = {"pid": 12347, "creation_identity": 3}

        def poll(self):
            return None

        def wait(self, timeout=None):
            raise AssertionError("unconfirmed cleanup must not report a stopped process")

        def terminate(self):
            raise AssertionError("managed process tree must not fall back to a leader signal")

    job_id = ""
    attempt_started = threading.Event()
    manager = None

    def execute(_action, _payload):
        assert job_id
        manager.register_process(job_id, _ManagedProcess())
        attempt_started.set()
        return {"success": True}

    manager = AsyncJobManager(
        {"models": {"general": "fixture"}, "server": {"state_dir": str(tmp_path / "state")}, "_hardware": {"profile": "high"}},
        scheduler=None,
        artifacts=None,
        executor=execute,
    )

    monkeypatch.setattr(async_jobs, "terminate_tree", lambda *_args, **_kwargs: False)
    try:
        submitted = manager.submit("reason", {"task": "cleanup"}, dispatch_delay_seconds=1.0)
        job_id = submitted["job_id"]
        assert attempt_started.wait(timeout=3.0), "async executor did not start"
        result = manager.wait(submitted["job_id"], timeout_seconds=3.0)
        assert result["state"] == "outcome_unknown"
        assert result["outcome_unknown"] is True
    finally:
        manager.close()


def test_queued_status_identifies_external_gpu_reservation(tmp_path):
    import time
    from local_ai_hub.scheduler import Job

    scheduler = _scheduler(tmp_path)
    reservation = tmp_path / "external-gpu-reservation"
    reservation.write_text("a" * 64, encoding="ascii")
    scheduler._external_gpu_path = reservation
    job = Job(id=1, model="fast", source="test", priority=5, execute=lambda: {})
    try:
        with scheduler._cond:
            scheduler._pending.append(job)
            queued = scheduler.status()["pending_jobs"][0]
            scheduler._pending.remove(job)
        assert queued["wait_reason"] == "gpu-reservation"
        running = scheduler._job_public(job, time.monotonic(), state="running")
        assert running["wait_reason"] != "gpu-reservation"
        assert reservation.exists()
    finally:
        scheduler.close()


def test_windows_cpu_admission_requires_commit_evidence(tmp_path, monkeypatch):
    from types import SimpleNamespace
    import local_ai_hub.hardware as hardware
    import local_ai_hub.scheduler as scheduler_module

    scheduler = _scheduler(tmp_path)
    try:
        monkeypatch.setattr(scheduler_module, "os", SimpleNamespace(name="nt"))
        monkeypatch.setattr(hardware, "_memory_bytes", lambda: (16 * 1024**3, 8 * 1024**3))
        monkeypatch.setattr(hardware, "_windows_commit_available_bytes", lambda: None)
        result = scheduler._cpu_route_memory_admission("fast", {"required_memory_bytes": 1024**3})
        assert result["reason"] == "cpu_memory_telemetry_unavailable"
        assert result["operation_not_started"] is True
    finally:
        scheduler.close()

@pytest.mark.parametrize(("resident", "installed", "expected"), [
    ("a" * 64, "a" * 64, True),
    ("a" * 64, "b" * 64, False),
    (None, "a" * 64, False),
    ("a" * 64, None, False),
])
def test_resident_budget_requires_current_artifact_identity(resident, installed, expected):
    scheduler = _scheduler(None)
    scheduler.runtime.model_policy = SimpleNamespace(profile=lambda *_a, **_kw: SimpleNamespace(num_ctx=8192))
    scheduler.runtime.loaded_model_details = lambda **_kw: [{
        "name": "alias", "size_bytes": 100, "vram_bytes": 80, "cpu_bytes": 20,
        "context_length": 8192, "placement_observed": True, "digest": resident,
    }]
    scheduler.runtime.model_digest = lambda *_a, **_kw: installed
    try:
        assert scheduler._is_gpu_resident_for_model("alias") is expected
    finally:
        scheduler.close()


@pytest.mark.parametrize(("digest", "context", "expected"), [
    ("a" * 64, 8192, True),
    ("b" * 64, 8192, False),
    ("a" * 64, 4096, False),
    (None, 8192, False),
])
def test_resident_budget_accepts_other_alias_only_for_same_artifact(digest, context, expected):
    scheduler = _scheduler(None)
    scheduler.runtime.model_policy = SimpleNamespace(profile=lambda *_a, **_kw: SimpleNamespace(num_ctx=8192))
    scheduler.runtime.loaded_model_details = lambda **_kw: [{
        "name": "previous-alias", "size_bytes": 100, "vram_bytes": 80, "cpu_bytes": 20,
        "context_length": context, "placement_observed": True, "digest": digest,
    }]
    scheduler.runtime.model_digest = lambda *_a, **_kw: "a" * 64
    try:
        assert scheduler._is_gpu_resident_for_model("requested-alias") is expected
    finally:
        scheduler.close()


def test_ollama_resident_budget_requires_prepared_context_size():
    scheduler = _scheduler(None)
    scheduler.runtime.model_policy = SimpleNamespace(profile=lambda *_a, **_kw: SimpleNamespace(num_ctx=8192))
    scheduler.runtime.loaded_model_details = lambda **_kw: [{
        "backend": "ollama", "name": "previous-alias", "size_bytes": 100,
        "vram_bytes": 80, "cpu_bytes": 20, "context_length": 16384,
        "placement_observed": True, "digest": "a" * 64,
    }]
    scheduler.runtime.model_digest = lambda *_a, **_kw: "a" * 64
    try:
        assert not scheduler._is_gpu_resident_for_model("requested-alias", request_context_tokens=4096)
    finally:
        scheduler.close()


@pytest.mark.parametrize("changes", [
    {"placement_observed": False},
    {"placement_observed": None},
    {"size_bytes": True},
    {"size_bytes": 0},
    {"vram_bytes": True},
    {"vram_bytes": 101},
    {"cpu_bytes": True},
    {"cpu_bytes": -1},
    {"size_bytes": 101},
    {"vram_bytes": 0},
    {"context_length": 4096},
    {"context_length": None},
    {"context_length": True},
])
def test_hybrid_residency_rejects_unknown_or_inconsistent_measurements(changes):
    scheduler = _scheduler(None)
    scheduler.runtime.model_policy = SimpleNamespace(profile=lambda *_a, **_kw: SimpleNamespace(num_ctx=8192))
    row = {
        "name": "alias", "size_bytes": 100, "vram_bytes": 80, "cpu_bytes": 20,
        "context_length": 8192, "placement_observed": True, "digest": "a" * 64,
    }
    row.update(changes)
    scheduler.runtime.loaded_model_details = lambda **_kw: [row]
    scheduler.runtime.model_digest = lambda *_a, **_kw: "a" * 64
    try:
        assert scheduler._is_gpu_resident_for_model("alias") is False
    finally:
        scheduler.close()


@pytest.mark.parametrize("missing", [
    "placement_observed", "size_bytes", "vram_bytes", "cpu_bytes", "context_length", "digest",
])
def test_hybrid_residency_rejects_missing_measurement_or_identity(missing):
    scheduler = _scheduler(None)
    scheduler.runtime.model_policy = SimpleNamespace(profile=lambda *_a, **_kw: SimpleNamespace(num_ctx=8192))
    row = {
        "name": "alias", "size_bytes": 100, "vram_bytes": 80, "cpu_bytes": 20,
        "context_length": 8192, "placement_observed": True, "digest": "a" * 64,
    }
    row.pop(missing)
    scheduler.runtime.loaded_model_details = lambda **_kw: [row]
    scheduler.runtime.model_digest = lambda *_a, **_kw: "a" * 64
    try:
        assert scheduler._is_gpu_resident_for_model("alias") is False
    finally:
        scheduler.close()
