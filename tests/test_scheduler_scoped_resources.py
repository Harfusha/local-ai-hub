from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest

from local_ai_hub import scheduler as scheduler_module
from local_ai_hub.scheduler import AffinityScheduler, Job


def _resource(**changes):
    return {"available": True, "sample_age_seconds": 0.1, "telemetry_stale": False,
            "cpu_usage_percent": 20.0, "logical_cores": 4,
            "memory_total_bytes": 8 * 1024**3, "memory_available_bytes": 6 * 1024**3, **changes}


def _scheduler(resource=None):
    scheduler = object.__new__(AffinityScheduler)
    scheduler.runtime = SimpleNamespace(cpu_resource_status=lambda: _resource() if resource is None else resource)
    scheduler._cond = threading.Condition()
    scheduler._pending = []
    scheduler._inflight = scheduler._inflight_background = 0
    scheduler._switching = False
    scheduler._last_foreground_activity = 0.0
    scheduler.background_idle_grace = 0.0
    scheduler._background_cpu_leases = {}
    scheduler._cpu_sample_lock = threading.Lock()
    scheduler._cpu_sample_previous = None
    scheduler._cpu_sample_usage = None
    scheduler._external_gpu_reserved = lambda: pytest.fail("CPU admission consulted GPU ownership")
    return scheduler


def test_cpu_only_admission_uses_ram_and_cpu_without_reusing_gpu_free_memory():
    scheduler = _scheduler()
    decision = scheduler.background_cpu_admission(required_memory_bytes=512 * 1024**2)
    assert decision["state"] == "accepted" and decision["device"] == "cpu"
    assert "vram_available_bytes" not in decision
    scheduler.runtime.cpu_resource_status = lambda: {"available": True, "vram_available_mb": 24000}
    assert scheduler.background_cpu_admission(required_memory_bytes=1)["reason"] == "cpu_memory_telemetry_unavailable"


@pytest.mark.parametrize("changes, reason", [
    ({"available": False}, "cpu_memory_telemetry_unavailable"),
    ({"sample_age_seconds": 6}, "cpu_memory_telemetry_unavailable"),
    ({"cpu_usage_percent": float("nan")}, "cpu_memory_telemetry_unavailable"),
    ({"memory_available_bytes": True}, "cpu_memory_telemetry_unavailable"),
    ({"cpu_usage_percent": 95.0}, "cpu_pressure"),
    ({"memory_available_bytes": 256 * 1024**2}, "system_memory_pressure"),
])
def test_cpu_sessions_defer_on_unknown_or_insufficient_actual_resources(changes, reason):
    scheduler = _scheduler(_resource(**changes))
    result = scheduler.acquire_background_cpu("session", 512 * 1024**2)
    assert result["state"] == "rejected" and result["reason"] == reason
    assert scheduler._background_cpu_leases == {}


def test_concurrent_cpu_sessions_reserve_shared_ram_and_release_only_owned_lease():
    scheduler = _scheduler()
    barrier = threading.Barrier(2)

    def acquire(owner):
        barrier.wait(timeout=3)
        return scheduler.acquire_background_cpu(owner, 4 * 1024**3)

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(acquire, owner) for owner in ("one", "two")]
        results = [future.result(timeout=3) for future in futures]
    accepted = next(result for result in results if result["state"] == "accepted")
    rejected = next(result for result in results if result["state"] == "rejected")
    assert rejected["reason"] == "system_memory_pressure"
    assert len(scheduler._background_cpu_leases) == 1
    assert not scheduler.release_background_cpu(accepted["lease_id"], "different-owner")
    assert len(scheduler._background_cpu_leases) == 1
    assert scheduler.release_background_cpu(accepted["lease_id"], accepted["owner"])
    assert not scheduler.release_background_cpu(accepted["lease_id"], accepted["owner"])
    assert scheduler.acquire_background_cpu("replacement", 4 * 1024**3)["state"] == "accepted"


def test_cpu_reuse_rechecks_foreground_intent_and_retains_lease_on_denial():
    scheduler = _scheduler()
    lease = scheduler.acquire_background_cpu("session", 512 * 1024**2)
    scheduler._pending = [Job(id=1, model="foreground", source="test", priority=5, execute=lambda: {})]
    denied = scheduler.acquire_background_cpu("session", 512 * 1024**2)
    assert denied["reason"] == "foreground_priority" and denied["lease_retained"]
    assert denied["lease_id"] == lease["lease_id"]
    assert len(scheduler._background_cpu_leases) == 1
    explicitly_permitted = scheduler.background_cpu_admission(
        required_memory_bytes=32 * 1024**2, allow_during_foreground=True,
    )
    assert explicitly_permitted["state"] == "accepted"


def test_native_cpu_sampling_needs_two_samples_without_frequent_calls_resetting_window(monkeypatch):
    import local_ai_hub.hardware as hardware

    scheduler = _scheduler()
    scheduler.runtime = SimpleNamespace()
    now = [100.0]
    counters = [(100.0, 80.0)]
    monkeypatch.setattr(scheduler_module.time, "monotonic", lambda: now[0])
    monkeypatch.setattr(scheduler_module, "_cpu_time_counters", lambda: counters[0])
    monkeypatch.setattr(hardware, "_memory_bytes", lambda: (8 * 1024**3, 6 * 1024**3))
    assert scheduler._cpu_resource_status() == {}
    now[0] += 0.01
    counters[0] = (101.0, 80.8)
    assert scheduler._cpu_resource_status() == {}
    now[0] += 0.09
    counters[0] = (110.0, 88.0)
    assert scheduler._cpu_resource_status()["cpu_usage_percent"] == pytest.approx(20.0)
    now[0] += 0.01
    assert scheduler._cpu_resource_status()["sample_age_seconds"] == pytest.approx(0.01)
    now[0] += 6
    assert scheduler._cpu_resource_status() == {}


def test_cpu_resource_prime_takes_one_delayed_second_sample_only_when_needed(monkeypatch):
    scheduler = _scheduler()
    samples = [{}, _resource()]
    waits = []
    scheduler._cpu_resource_status = lambda: samples.pop(0)
    monkeypatch.setattr(scheduler_module.time, "sleep", waits.append)

    result = scheduler.prime_cpu_resource_status()

    assert result["available"] is True
    assert waits == [0.15]


def test_cpu_resource_prime_keeps_unavailable_telemetry_unavailable(monkeypatch):
    scheduler = _scheduler()
    samples = [{}, {}]
    waits = []
    scheduler._cpu_resource_status = lambda: samples.pop(0)
    monkeypatch.setattr(scheduler_module.time, "sleep", waits.append)

    assert scheduler.prime_cpu_resource_status() == {}
    assert waits == [0.15]


def _fair_scheduler():
    scheduler = _scheduler()
    scheduler._active_model = "resident"
    scheduler.max_other_wait = 10.0
    scheduler._last_switch = 99.8
    scheduler.switch_cooldown = 10.0
    scheduler.batch_jobs = 0
    scheduler._active_dispatched = 1
    scheduler.batch_seconds = 0.0
    scheduler._active_since = 99.0
    scheduler.background_switch_grace = 0.0
    return scheduler


def _job(number, model, *, service=2000.0, load=500.0, deadline=200.0, created_at=99.0):
    return Job(id=number, model=model, source="test", priority=5, execute=lambda: {},
               created_at=created_at, deadline=deadline, estimated_service_ms=service,
               estimated_load_ms=load, execution_scope="qualified-shape")


def test_measured_feasible_deadline_ends_affinity_before_extra_resident_work():
    scheduler = _fair_scheduler()
    resident = _job(1, "resident")
    urgent = _job(2, "other", service=500, load=500, deadline=102)
    assert scheduler._should_switch(100.0, [resident, urgent])
    assert scheduler._choose_next_model([resident, urgent], exclude="resident", now=100.0) == "other"
    urgent.deadline = 100.5
    assert not scheduler._should_switch(100.0, [resident, urgent]), "infeasible work cannot preempt useful work"
    urgent.deadline = 102
    urgent.estimated_load_ms = None
    assert not scheduler._should_switch(100.0, [resident, urgent]), "unknown cold load cannot establish feasibility"


def test_deadline_preference_never_starves_old_foreground_work():
    scheduler = _fair_scheduler()
    resident = _job(1, "resident", created_at=89.0)
    urgent = _job(2, "other", service=500, load=500, deadline=101.5)
    assert not scheduler._should_switch(100.0, [resident, urgent])
    same_model = _job(3, "resident", service=400, deadline=100.8, created_at=99.9)
    resident.created_at = 99.0
    assert scheduler._choose_job_for_active_model(100.0, [resident, same_model]) is same_model
    resident.created_at = 89.0
    assert scheduler._choose_job_for_active_model(100.0, [resident, same_model]) is resident


@pytest.mark.parametrize("measurement", [True, float("nan"), float("inf"), -1, 10**400])
def test_invalid_timing_estimate_cannot_change_scheduler_order(measurement):
    scheduler = _fair_scheduler()
    with pytest.raises(ValueError):
        scheduler.submit("model", source="test", execute=lambda: {},
                         estimated_service_ms=measurement, execution_scope="qualified-shape")
