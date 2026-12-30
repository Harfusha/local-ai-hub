from types import SimpleNamespace

import pytest

from local_ai_hub.scheduler import AffinityScheduler


def _scheduler(leases=None):
    return SimpleNamespace(
        _pending=[], _inflight=0, _inflight_background=0, _switching=False,
        _last_foreground_activity=0, background_idle_grace=0,
        _background_cpu_leases=leases or {},
    )


def _resource(usage, cores):
    return {
        "available": True, "sample_age_seconds": 0.1,
        "cpu_usage_percent": usage, "logical_cores": cores,
        "memory_total_bytes": 16 * 1024**3,
        "memory_available_bytes": 12 * 1024**3,
    }


@pytest.mark.parametrize("usage,cores,threads,expected", [
    (85, 32, 4, "accepted"),
    (90, 8, 1, "rejected"),
    (100, 64, 1, "rejected"),
    (50, 8, 4, "accepted"),
    (50, 8, 5, "rejected"),
])
def test_cpu_admission_uses_available_threads(usage, cores, threads, expected):
    result = AffinityScheduler._background_cpu_admission_locked(
        _scheduler(), _resource(usage, cores), required_memory_bytes=1024**3,
        cpu_threads=threads, allow_during_foreground=True,
    )
    assert result["state"] == expected
    if expected == "rejected":
        assert result["reason"] == "cpu_pressure"


def test_cpu_reservations_and_memory_still_limit_admission():
    leases = {"one": {"owner": "other", "required_memory_bytes": 1024**3, "cpu_threads": 3}}
    scheduler = _scheduler(leases)
    result = AffinityScheduler._background_cpu_admission_locked(
        scheduler, _resource(85, 32), required_memory_bytes=1024**3,
        cpu_threads=2, allow_during_foreground=True,
    )
    assert result["reason"] == "cpu_pressure"
    result = AffinityScheduler._background_cpu_admission_locked(
        scheduler, _resource(85, 32), required_memory_bytes=16 * 1024**3,
        cpu_threads=1, allow_during_foreground=True,
    )
    assert result["reason"] == "system_memory_pressure"


def test_cpu_admission_does_not_double_count_prepared_resident_leases():
    import time

    gib = 1024**3
    resident = {"lease_id": "resident", "owner": "resident-owner",
                "required_memory_bytes": 4 * gib, "cpu_threads": 1}
    pending = {"lease_id": "pending", "owner": "pending-owner",
               "required_memory_bytes": gib, "cpu_threads": 1}
    scheduler = _scheduler({"resident": resident, "pending": pending})
    scheduler._cpu_model_leases = {
        "resident-model": {"lease_id": "resident", "prepared": True,
                           "prepared_at_monotonic": time.monotonic() - 1.0, "outcome_unknown": False},
    }
    resource = _resource(0, 8)
    resource["memory_available_bytes"] = 2 * gib

    result = AffinityScheduler._background_cpu_admission_locked(
        scheduler, resource, required_memory_bytes=gib // 2, cpu_threads=1,
        allow_during_foreground=True,
    )

    assert result["state"] == "accepted"
    assert result["reserved_memory_bytes"] == gib
    assert result["reserved_cpu_threads"] == 2


@pytest.mark.parametrize(
    ("outcome_unknown", "prepared_at_offset", "expected_state"),
    [(False, -10.0, "accepted"), (False, -0.1, "rejected"), (True, -10.0, "rejected")],
)
def test_acquire_background_cpu_accounts_for_prepared_lease_memory_once(
    monkeypatch, outcome_unknown, prepared_at_offset, expected_state,
):
    import threading
    import time
    from local_ai_hub import hardware

    gib = 1024**3
    resident = {"lease_id": "resident", "owner": "resident-owner",
                "required_memory_bytes": 4 * gib, "cpu_threads": 1}
    pending = {"lease_id": "pending", "owner": "pending-owner",
               "required_memory_bytes": gib, "cpu_threads": 1}
    scheduler = AffinityScheduler.__new__(AffinityScheduler)
    scheduler.__dict__.update(vars(_scheduler({"resident": resident, "pending": pending})))
    scheduler._cpu_model_leases = {
        "resident-model": {
            "lease_id": "resident", "prepared": True,
            "prepared_at_monotonic": time.monotonic() + prepared_at_offset,
            "outcome_unknown": outcome_unknown,
        },
    }
    scheduler._cond = threading.RLock()
    resource = _resource(0, 8)
    resource["sample_age_seconds"] = 1.0
    resource["memory_available_bytes"] = 2 * gib
    scheduler.runtime = SimpleNamespace(cpu_resource_status=lambda: resource)
    monkeypatch.setattr(hardware, "_windows_commit_available_bytes", lambda: 2 * gib)

    result = AffinityScheduler.acquire_background_cpu(
        scheduler, "candidate-owner", gib // 2, cpu_threads=1, allow_during_foreground=True,
    )

    assert result["state"] == expected_state
    resident_is_in_sample = not outcome_unknown and prepared_at_offset < -1.0
    expected_reserved_memory = gib if resident_is_in_sample else 5 * gib
    assert result["reserved_memory_bytes"] == expected_reserved_memory
    assert result["reserved_cpu_threads"] == 2
    assert len(scheduler._background_cpu_leases) == (3 if resident_is_in_sample else 2)


def test_cpu_memory_admission_uses_model_estimate_without_total_ram_percentage_reserve():
    resource = _resource(10, 8)
    resource["memory_available_bytes"] = 16 * 1024**3 // 10
    result = AffinityScheduler._background_cpu_admission_locked(
        _scheduler(), resource, required_memory_bytes=1024**3,
        cpu_threads=1, allow_during_foreground=True,
    )

    assert result["state"] == "accepted"
    assert result["memory_headroom_bytes"] == 256 * 1024**2


def _windows_cold_memory_sample(monkeypatch, total, available, commit):
    from local_ai_hub import hardware, scheduler as scheduler_module

    def unexpected(*_args, **_kwargs):
        raise AssertionError("Windows cold-load preflight must not use a split memory or Linux probe")

    monkeypatch.setattr(scheduler_module, "os", SimpleNamespace(name="nt"))
    monkeypatch.setattr(hardware, "_memory_bytes", unexpected)
    monkeypatch.setattr(hardware, "_windows_commit_available_bytes", unexpected)
    monkeypatch.setattr(hardware, "linux_cgroup_headroom_bytes", unexpected)
    monkeypatch.setattr(scheduler_module, "Path", unexpected)
    monkeypatch.setattr(hardware, "_windows_memory_status", lambda: SimpleNamespace(
        ullTotalPhys=total, ullAvailPhys=available,
        ullTotalPageFile=total, ullAvailPageFile=commit,
    ))


def test_foreground_cpu_memory_admission_includes_windows_commit_headroom(monkeypatch):
    gib = 1024**3
    _windows_cold_memory_sample(monkeypatch, 16 * gib, 8 * gib, gib)
    result = AffinityScheduler._cpu_route_memory_admission(
        _scheduler(), "candidate-model", {"required_memory_bytes": 2 * gib},
    )

    assert result["state"] == "rejected"
    assert result["reason"] == "system_memory_pressure"
    assert result["cpu_memory_available_bytes"] == gib
    assert result["cpu_memory_physical_available_bytes"] == 8 * gib
    assert result["cpu_memory_commit_available_bytes"] == gib


def test_cold_cpu_admission_never_combines_windows_memory_snapshots(monkeypatch):
    from local_ai_hub import hardware

    gib = 1024**3
    _windows_cold_memory_sample(monkeypatch, 32 * gib, 12 * gib, gib)
    snapshots = iter([
        (12 * gib, gib),
        (gib, 12 * gib),
    ])
    calls = []

    def next_status():
        calls.append("memory")
        physical, commit = next(snapshots)
        return SimpleNamespace(
            ullTotalPhys=32 * gib, ullAvailPhys=physical,
            ullTotalPageFile=40 * gib, ullAvailPageFile=commit,
        )

    monkeypatch.setattr(hardware, "_windows_memory_status", next_status)
    for count, physical, commit in ((1, 12 * gib, gib), (2, gib, 12 * gib)):
        result = AffinityScheduler._cpu_route_memory_admission(
            _scheduler(), "candidate-model", {"required_memory_bytes": 2 * gib},
        )
        assert calls == ["memory"] * count
        assert result["state"] == "rejected"
        assert result["reason"] == "system_memory_pressure"
        assert result["cpu_memory_available_bytes"] == gib
        assert result["cpu_memory_physical_available_bytes"] == physical
        assert result["cpu_memory_commit_available_bytes"] == commit


def test_cold_cpu_admission_refuses_invalid_windows_memory_pairs(monkeypatch):
    from local_ai_hub import hardware

    gib = 1024**3
    _windows_cold_memory_sample(monkeypatch, 32 * gib, 12 * gib, gib)
    for total, physical, commit_total, commit in [
        (32, 33, 40, 8),
        (0, 0, 40, 8),
        (32, 8, 0, 0),
        (32, 8, 40, 41),
        (32, -1, 40, 8),
        (32, 8, 40, -1),
    ]:
        calls = []

        def read():
            calls.append("memory")
            return SimpleNamespace(
                ullTotalPhys=total * gib, ullAvailPhys=physical * gib,
                ullTotalPageFile=commit_total * gib, ullAvailPageFile=commit * gib,
            )

        monkeypatch.setattr(hardware, "_windows_memory_status", read)
        result = AffinityScheduler._cpu_route_memory_admission(
            _scheduler(), "candidate-model", {"required_memory_bytes": gib},
        )
        assert calls == ["memory"]
        assert result["state"] == "rejected"
        assert result["reason"] == "cpu_memory_telemetry_unavailable"
        assert result["operation_not_started"] is True

    def unavailable():
        raise OSError("unavailable")

    monkeypatch.setattr(hardware, "_windows_memory_status", unavailable)
    result = AffinityScheduler._cpu_route_memory_admission(
        _scheduler(), "candidate-model", {"required_memory_bytes": gib},
    )
    assert result["state"] == "rejected"
    assert result["reason"] == "cpu_memory_telemetry_unavailable"
    assert result["operation_not_started"] is True


@pytest.mark.parametrize(("running", "switching", "resident", "expected"), [
    (True, False, "Model", 0),
    (True, False, "model", 1024**3),
    (False, False, "Model", 1024**3),
    (True, True, "Model", 1024**3),
])
def test_cpu_memory_admission_only_credits_exact_running_residency(
    monkeypatch, running, switching, resident, expected,
):
    gib = 1024**3
    _windows_cold_memory_sample(monkeypatch, 16 * gib, 8 * gib, 8 * gib)
    scheduler = _scheduler()
    scheduler._running = running
    scheduler._switching = switching
    scheduler._active_model = scheduler._verified_resident_model = resident
    result = AffinityScheduler._cpu_route_memory_admission(scheduler, "Model", {"required_memory_bytes": gib})
    assert result["cpu_memory_required_bytes"] == expected


@pytest.mark.parametrize(("strategy", "background", "expected"), [
    ("same", False, 0), ("different", False, 1024**3), ("same", True, 1024**3),
])
def test_cpu_memory_admission_checks_residency_route(monkeypatch, strategy, background, expected):
    gib = 1024**3
    _windows_cold_memory_sample(monkeypatch, 16 * gib, 8 * gib, 8 * gib)
    scheduler = AffinityScheduler.__new__(AffinityScheduler)
    scheduler.__dict__.update(vars(_scheduler()))
    scheduler._running = True
    scheduler._active_model = scheduler._verified_resident_model = "Model"
    scheduler._active_task_strategy = "foreground"
    scheduler.runtime = SimpleNamespace(supports_task_strategy_routing=True,
                                        residency_route_key=lambda model, task: (
                                            "shared" if task in {"same", "foreground"} else task))
    result = scheduler._cpu_route_memory_admission(
        "Model", {"required_memory_bytes": gib}, task_strategy=strategy, background=background,
    )
    assert result["cpu_memory_required_bytes"] == expected


def test_cpu_memory_admission_does_not_double_count_prepared_resident_leases(monkeypatch):
    import time

    gib = 1024**3
    _windows_cold_memory_sample(monkeypatch, 16 * gib, 2 * gib, 2 * gib)
    resident = {"lease_id": "resident", "required_memory_bytes": 4 * gib, "cpu_threads": 1}
    pending = {"lease_id": "pending", "required_memory_bytes": gib, "cpu_threads": 1}
    scheduler = _scheduler({"resident": resident, "pending": pending})
    scheduler._cpu_model_leases = {
        "resident-model": {
            "lease_id": "resident", "prepared": True,
            "prepared_at_monotonic": time.monotonic() - 1.0, "outcome_unknown": False,
        },
    }

    result = AffinityScheduler._cpu_route_memory_admission(
        scheduler, "candidate-model", {"required_memory_bytes": gib // 2},
    )

    assert result["state"] == "accepted"
    assert result["cpu_memory_reserved_bytes"] == gib
    assert result["cpu_memory_required_bytes"] == gib // 2


def test_managed_cpu_route_without_estimator_is_not_admitted_as_unchecked():
    scheduler = SimpleNamespace(runtime=SimpleNamespace(cpu_route_device_for_model=lambda model: "none"))
    estimate = AffinityScheduler._cpu_route_memory_estimate(scheduler, "model")
    assert estimate == {"unavailable": True}
    result = AffinityScheduler._cpu_route_memory_admission(scheduler, "model", estimate)
    assert result["state"] == "rejected"
    assert result["reason"] == "cpu_memory_estimate_unavailable"


def test_cpu_resource_provider_capacity_is_capped_by_commit(monkeypatch):
    from local_ai_hub import hardware

    gib = 1024**3
    monkeypatch.setattr(hardware, "_windows_commit_available_bytes", lambda: 2 * gib)
    runtime = SimpleNamespace(cpu_resource_status=lambda: {
        "available": True, "memory_total_bytes": 16 * gib,
        "memory_available_bytes": 8 * gib,
    })

    result = AffinityScheduler._cpu_resource_status(SimpleNamespace(runtime=runtime))

    assert result["memory_available_bytes"] == 2 * gib
    assert result["memory_physical_available_bytes"] == 8 * gib
    assert result["memory_commit_available_bytes"] == 2 * gib


def test_uma_gpu_capacity_uses_one_shared_physical_commit_pool():
    import time
    from local_ai_hub.scheduler import _gpu_capacity_bytes

    gib = 1024**3
    now = time.time()
    capacity = _gpu_capacity_bytes({
        "available": True,
        "integrated": True,
        "vram_total_mb": 10 * 1024,
        "vram_available_mb": 8 * 1024,
        "host_ram_available_bytes": 8 * gib,
        "host_ram_sample_timestamp": now,
        "host_commit_available_bytes": 6 * gib,
        "host_commit_sample_timestamp": now,
        "host_commit_sample_state": "available",
    })

    assert capacity == (10 * gib, 6 * gib)
    # The 10 GiB adapter budget and 8 GiB host availability are not added.
    # A 5 GiB host working set plus 5 GiB iGPU set therefore cannot fit.
    assert capacity[1] < 10 * gib


def test_uma_policy_headroom_is_admitted_without_fabricating_dedicated_vram():
    import os
    import time
    from local_ai_hub.scheduler import _gpu_capacity_bytes
    from local_ai_hub.vram_balancer import VRAMBalancer

    gib = 1024**3
    now = time.time()
    status = VRAMBalancer()._status_from_telemetry({
        "available": True,
        "vendor": "intel",
        "integrated": True,
        "shared_memory": True,
        "vram_total_mb": 0,
        "vram_available_mb": None,
        "unified_memory_mb": 32 * 1024,
        "unified_memory_available_mb": 18 * 1024,
        "timestamp": now,
        "host_ram_available_bytes": 16 * gib,
        "host_ram_sample_timestamp": now,
        "host_commit_available_bytes": 12 * gib,
        "host_commit_sample_timestamp": now,
        "host_commit_sample_state": "available",
    })
    assert status["vram_available_mb"] is None
    assert status["policy_measurement_basis"] == "shared_unified_observed"
    assert _gpu_capacity_bytes(status) == (32 * gib, (12 if os.name == "nt" else 16) * gib)
    assert _gpu_capacity_bytes({**status, "host_ram_sample_timestamp": now - 60}) is None
    assert _gpu_capacity_bytes({**status, "policy_headroom_mb": None}) is None


def test_uma_gpu_capacity_becomes_unknown_when_present_host_sample_is_stale():
    import time
    from local_ai_hub.scheduler import _gpu_capacity_bytes

    capacity = _gpu_capacity_bytes({
        "available": True,
        "shared_memory": True,
        "vram_total_mb": 10 * 1024,
        "vram_available_mb": 8 * 1024,
        "host_ram_available_bytes": 8 * 1024**3,
        "host_ram_sample_timestamp": time.time() - 60,
    })

    assert capacity is None


def test_uma_gpu_capacity_requires_a_host_ram_sample():
    from local_ai_hub.scheduler import _gpu_capacity_bytes

    capacity = _gpu_capacity_bytes({
        "available": True,
        "integrated": True,
        "vram_total_mb": 10 * 1024,
        "vram_available_mb": 8 * 1024,
    })

    assert capacity is None


def test_uma_gpu_capacity_requires_windows_commit_sample():
    import os
    import time
    from local_ai_hub import scheduler as scheduler_module

    if os.name != "nt":
        pytest.skip("Windows commit telemetry is platform-specific")
    capacity = scheduler_module._gpu_capacity_bytes({
        "available": True,
        "integrated": True,
        "vram_total_mb": 10 * 1024,
        "vram_available_mb": 8 * 1024,
        "host_ram_available_bytes": 8 * 1024**3,
        "host_ram_sample_timestamp": time.time(),
        "host_commit_sample_state": "available",
    })

    assert capacity is None


def test_uma_gpu_capacity_rejects_null_windows_commit_value():
    import os
    import time
    from local_ai_hub import scheduler as scheduler_module

    if os.name != "nt":
        pytest.skip("Windows commit telemetry is platform-specific")
    capacity = scheduler_module._gpu_capacity_bytes({
        "available": True,
        "integrated": True,
        "vram_total_mb": 10 * 1024,
        "vram_available_mb": 8 * 1024,
        "host_ram_available_bytes": 8 * 1024**3,
        "host_ram_sample_timestamp": time.time(),
        "host_commit_available_bytes": None,
        "host_commit_sample_timestamp": time.time(),
        "host_commit_sample_state": "available",
    })

    assert capacity is None
