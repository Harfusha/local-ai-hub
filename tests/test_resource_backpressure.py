from __future__ import annotations

import subprocess
import sys
from types import SimpleNamespace

import pytest

from local_ai_hub.async_jobs import AsyncJobManager
import local_ai_hub.async_jobs as async_jobs
from local_ai_hub.inference_route import required_inference_device
from local_ai_hub.scheduler import AffinityScheduler, QueueFullError
from tests.scheduler_fixture_support import fresh_gpu_resource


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
        assert scheduler.runtime.resource_status_calls == [False]
        assert executed == []
    finally:
        scheduler.close()


@pytest.mark.parametrize("resource", [
    {"available": False, "pressure_level": "unknown", "telemetry_error": "sample_pending"},
    {**fresh_gpu_resource(), "telemetry_stale": True, "sample_age_seconds": 9.0},
])
def test_managed_cpu_route_can_run_without_fresh_gpu_sample(tmp_path, resource) -> None:
    scheduler = _scheduler(tmp_path, resource)
    scheduler.runtime.cpu_route_device_for_model = lambda _model: "none"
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
        assert scheduler.runtime.resource_status_calls == [False]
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


@pytest.mark.parametrize(("cpu_bytes", "context_length", "expected"), [
    (0, 16384, "admitted"),
    (512 * 1024 * 1024, 16384, "rejected"),
    (0, 8192, "rejected"),
])
def test_vram_admission_recognizes_only_gpu_resident_model_with_sufficient_context(
    cpu_bytes: int, context_length: int, expected: str,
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
        "name": "fast", "size_bytes": 6 * 1024**3,
        "vram_bytes": 6 * 1024**3 - cpu_bytes,
        "cpu_bytes": cpu_bytes, "context_length": context_length,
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
        assert len(status["cache_stats"]["items"]) == 3
        assert all(not job.done.is_set() for job in jobs)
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
            "server": {"state_dir": str(tmp_path / "state")},
            "async_jobs": {"max_pending": 1},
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


def test_async_admission_degrades_with_context_pressure(tmp_path) -> None:
    class _PressureScheduler:
        def _resource_status(self) -> dict[str, object]:
            return {"pressure_level": "high", "context_budget_factor": 0.5, "throttle_background": False}

    manager = AsyncJobManager(
        {
            "server": {"state_dir": str(tmp_path / "state")},
            "async_jobs": {"max_pending": 1},
        },
        scheduler=_PressureScheduler(),
        artifacts=None,
        executor=lambda _action, _payload: {"success": True},
    )
    try:
        submitted = manager.submit("reason", {"task": "pressure"}, dispatch_delay_seconds=30)
        assert submitted["admission"]["state"] == "degraded"
        assert submitted["admission"]["context_budget_factor"] == 0.5
    finally:
        manager.cancel(submitted["job_id"])
        manager.close()


def test_async_cancel_terminates_registered_process(tmp_path) -> None:
    manager = AsyncJobManager(
        {"server": {"state_dir": str(tmp_path / "state")}},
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
        {"server": {"state_dir": str(tmp_path / "state")}},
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
        {"server": {"state_dir": str(tmp_path / "state")}},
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
        {"server": {"state_dir": str(tmp_path / "state")}},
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
        {"server": {"state_dir": str(tmp_path / "state")}},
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
