import threading
from types import SimpleNamespace

from local_ai_hub.scheduler import AffinityScheduler


def test_unconfirmed_idle_unload_preserves_gpu_fence():
    from types import SimpleNamespace

    scheduler = AffinityScheduler.__new__(AffinityScheduler)
    scheduler._cond = threading.Condition()
    scheduler._active_model = "fixture"
    scheduler._idle_owned_model = "fixture"
    scheduler._internal_gpu_digest = "a" * 64
    scheduler._internal_gpu_uncertain = False
    scheduler._inflight = 0
    scheduler._background_gpu_lease = False
    scheduler._stats = {}
    scheduler.runtime = SimpleNamespace(
        unload_model=lambda *args, **kwargs: True,
        loaded_model_inventory=lambda **kwargs: {"complete": False, "models": []},
    )
    released = []
    scheduler._external_gpu_store = SimpleNamespace(release_internal=lambda digest: released.append(digest) or True)
    scheduler._perform_idle_unload("fixture")
    assert scheduler._internal_gpu_uncertain
    assert scheduler._internal_gpu_digest == "a" * 64
    assert released == []
    assert scheduler._idle_unload_state == "unconfirmed"


def test_windows_cpu_provider_without_commit_telemetry_fails_closed(monkeypatch):
    from types import SimpleNamespace
    import local_ai_hub.hardware as hardware
    import local_ai_hub.scheduler as scheduler_module

    scheduler = AffinityScheduler.__new__(AffinityScheduler)
    scheduler.runtime = SimpleNamespace(cpu_resource_status=lambda: {
        "available": True, "sample_age_seconds": 0.1, "cpu_usage_percent": 1,
        "memory_total_bytes": 64 * 1024**3, "memory_available_bytes": 48 * 1024**3,
        "logical_cores": 8,
    })
    monkeypatch.setattr(scheduler_module, "os", SimpleNamespace(name="nt"))
    monkeypatch.setattr(hardware, "_windows_commit_available_bytes", lambda: None)
    assert scheduler._cpu_resource_status()["telemetry_error"] == "memory_commit_unavailable"
    monkeypatch.setattr(hardware, "_windows_commit_available_bytes", lambda: 1024**3)
    assert scheduler._cpu_resource_status()["memory_available_bytes"] == 1024**3


def test_fresh_commit_exhaustion_overrides_available_physical_ram():
    import time
    from local_ai_hub.scheduler import _host_resource_pressure_level

    now = time.time()
    sample = {"host_ram_total_bytes": 64 * 1024**3, "host_ram_available_bytes": 48 * 1024**3,
              "host_ram_sample_timestamp": now, "host_commit_sample_state": "available",
              "host_commit_sample_timestamp": now, "host_commit_available_bytes": 0}
    assert _host_resource_pressure_level(sample) == "critical"
    sample["host_commit_sample_timestamp"] = now - 60
    assert _host_resource_pressure_level(sample) == "nominal"
    sample["host_commit_sample_timestamp"] = now
    sample["host_commit_available_bytes"] = 1024**3
    assert _host_resource_pressure_level(sample) == "nominal"


def test_background_admission_respects_commit_exhaustion(tmp_path):
    import time
    from tests.test_scheduler_execution_timing import _scheduler

    scheduler, _ = _scheduler(tmp_path)
    now = time.time()
    sample = {"available": True, "telemetry_stale": False, "sample_age_seconds": 0.1,
              "vram_total_mb": 8192, "vram_available_mb": 6144, "pressure_level": "nominal",
              "host_ram_total_bytes": 64 * 1024**3, "host_ram_available_bytes": 48 * 1024**3,
              "host_ram_sample_timestamp": now, "host_commit_sample_state": "available",
              "host_commit_sample_timestamp": now, "host_commit_available_bytes": 0}
    try:
        admission = scheduler._admission(background=True, model="other", resource=sample)
        assert admission["state"] == "rejected"
        assert admission["reason"] == "resource_pressure"
    finally:
        scheduler.close()


def test_concurrent_scheduler_capacity_and_cancelled_unstarted_job(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from local_ai_hub.external_gpu_reservation import ExternalGpuReservationStore
    from local_ai_hub.scheduler import Job

    scheduler = AffinityScheduler.__new__(AffinityScheduler)
    scheduler._cond = threading.Condition()
    scheduler._internal_gpu_uncertain = False
    scheduler._internal_gpu_digest = None
    scheduler._preparing_gpu_job = None
    scheduler._external_gpu_store = ExternalGpuReservationStore(tmp_path / "gpu")
    scheduler._resource_status = lambda: {
        "available": True, "telemetry_stale": False, "sample_age_seconds": 0.1,
        "vram_total_mb": 8192, "vram_available_mb": 4096,
    }
    barrier = threading.Barrier(2, timeout=3)

    def acquire(owner):
        barrier.wait()
        return scheduler.acquire_gpu_capacity_lease(owner, 3 * 1024**3)

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(acquire, f"scheduler-job:{i}") for i in range(2)]
        results = [future.result(timeout=5) for future in futures]
    assert sorted(result["state"] for result in results) == ["admitted", "rejected"]
    lease = next(result for result in results if result["state"] == "admitted")
    assert len(scheduler._external_gpu_store.capacity_snapshot()["leases"]) == 1
    assert not scheduler.release_gpu_capacity_lease(lease["lease_id"], "wrong-owner", lease["generation"])
    cancel = threading.Event()
    cancel.set()
    job = Job(id=1, model="fixture", source="test", priority=0, execute=lambda: {},
              cancel_event=cancel, gpu_capacity_lease=lease)
    with scheduler._cond:
        scheduler._release_unstarted_gpu_capacity_locked(job)
    assert job.gpu_capacity_lease is None
    assert scheduler._external_gpu_store.capacity_snapshot()["leases"] == []


def test_scheduler_credits_only_observed_resident_bytes(tmp_path):
    import time
    from local_ai_hub.external_gpu_reservation import ExternalGpuReservationStore

    gib = 1024**3
    store = ExternalGpuReservationStore(tmp_path / "gpu")
    device_a, device_b = "a" * 64, "b" * 64
    cold = store.acquire_capacity_lease(owner="preprocess-runtime:test", requested_bytes=4 * gib,
                                        total_bytes=8 * gib, available_bytes=8 * gib,
                                        capacity_gpu_identity=device_a)
    assert cold is not None
    observed_at = time.time()
    assert store.reconcile_preprocessing_capacity_lease(
        cold, 2 * gib, observed_at, capacity_gpu_identity=device_b) is None
    resident = store.reconcile_preprocessing_capacity_lease(
        cold, 2 * gib, observed_at, capacity_gpu_identity=device_a)
    assert resident is not None
    scheduler = AffinityScheduler.__new__(AffinityScheduler)
    scheduler._cond = threading.Condition()
    scheduler._internal_gpu_uncertain = False
    scheduler._internal_gpu_digest = None
    scheduler._external_gpu_store = store
    sample = {"available": True, "telemetry_stale": False, "sample_age_seconds": 0.1,
              "vram_total_mb": 8192, "vram_available_mb": 2048,
              "capacity_gpu_identity": device_a, "sample_timestamp": observed_at - 0.01}
    scheduler._resource_status = lambda: sample
    assert scheduler.acquire_gpu_capacity_lease("scheduler-job:old", gib)["state"] == "rejected"
    sample["sample_timestamp"] = time.time()
    sample["capacity_gpu_identity"] = device_b
    assert scheduler.acquire_gpu_capacity_lease("scheduler-job:other-device", gib)["state"] == "rejected"
    sample["capacity_gpu_identity"] = device_a
    admitted = scheduler.acquire_gpu_capacity_lease("scheduler-job:new", gib)
    assert admitted["state"] == "admitted"
    assert scheduler.release_gpu_capacity_lease(admitted["lease_id"], admitted["owner"], admitted["generation"])
    sample["sample_timestamp"] = time.time() + 60
    assert scheduler.acquire_gpu_capacity_lease("scheduler-job:future", gib)["reason"] == "vram_telemetry_stale"
    assert store.release_capacity_lease(resident["lease_id"], resident["owner"], resident["generation"])


def test_capacity_lease_rejects_uncertain_gpu_owner():
    calls = []

    def acquire(**kwargs):
        calls.append(kwargs)
        return {"lease_id": "lease", "owner": kwargs["owner"], "generation": "generation"}

    scheduler = AffinityScheduler.__new__(AffinityScheduler)
    scheduler._cond = threading.Condition()
    scheduler._internal_gpu_uncertain = True
    scheduler._internal_gpu_digest = None
    scheduler._external_gpu_store = SimpleNamespace(
        capacity_snapshot_with_reason=lambda **kwargs: ({"reservation": None, "leases": []}, None),
        acquire_capacity_lease=acquire,
    )
    scheduler._resource_status = lambda: {
        "available": True, "telemetry_stale": False, "sample_age_seconds": 0.1,
        "vram_total_mb": 8192, "vram_available_mb": 4096,
    }
    rejected = scheduler.acquire_gpu_capacity_lease("scheduler-job:test", 1024)
    assert rejected == {"state": "rejected", "reason": "gpu_outcome_unknown"}
    assert calls == []
    scheduler._internal_gpu_uncertain = False
    admitted = scheduler.acquire_gpu_capacity_lease("scheduler-job:test", 1024)
    assert admitted["state"] == "admitted"
    assert len(calls) == 1


def test_status_exposes_unbound_capacity_leases():
    lease = {
        "lease_id": "lease", "owner": "scheduler-job:1", "generation": "generation",
        "requested_bytes": 1024, "created_at": 1.0, "reservation_generation": None,
    }
    scheduler = AffinityScheduler.__new__(AffinityScheduler)
    scheduler._cond = threading.Condition()
    scheduler._internal_gpu_digest = None
    scheduler._internal_gpu_uncertain = False
    scheduler._external_gpu_store = SimpleNamespace(
        reap_expired=lambda: False,
        status_snapshot=lambda: (None, False, None, [lease], None),
    )
    result = scheduler.gpu_reservation_operation(action="status")
    assert result["state"] == "capacity_leased"
    assert result["blocking_capacity_leases_count"] == 1
    assert result["blocking_capacity_leases"][0]["lease_id"] == "lease"


def test_status_fails_closed_when_capacity_store_is_unreadable():
    scheduler = AffinityScheduler.__new__(AffinityScheduler)
    scheduler._cond = threading.Condition()
    scheduler._internal_gpu_digest = None
    scheduler._internal_gpu_uncertain = False
    scheduler._external_gpu_store = SimpleNamespace(
        reap_expired=lambda: False,
        status_snapshot=lambda: (None, False, None, None, None),
    )
    result = scheduler.gpu_reservation_operation(action="status")
    assert result["state"] == "unknown"
    assert result["reason_code"] == "gpu_capacity_store_unavailable"
