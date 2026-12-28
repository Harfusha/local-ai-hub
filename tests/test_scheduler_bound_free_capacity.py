"""Atomic ordinary scheduler capacity must not spend one measured free pool twice."""
from types import SimpleNamespace
import time

import pytest

from local_ai_hub.external_gpu_reservation import ExternalGpuReservationStore
from local_ai_hub.scheduler import AffinityScheduler, Job

GIB = 1024**3
GPU = "a" * 64
OTHER_GPU = "b" * 64


def setup(tmp_path, *, free=4, needed=4, identity=GPU, timestamp=None, bound=True):
    store = ExternalGpuReservationStore(tmp_path / "gpu")
    owner = store.reserve("e" * 64, owner="external-owner", owner_vram_budget_bytes=16 * GIB)
    assert owner is not None
    scheduler = object.__new__(AffinityScheduler)
    scheduler._external_gpu_store = store
    scheduler._internal_gpu_digest = None
    scheduler._cpu_model_leases = {}
    scheduler._active_model = None
    scheduler._active_task_strategy = None
    scheduler.unload_others = False
    scheduler.runtime = SimpleNamespace()
    scheduler._owned_internal_gpu_digest = lambda: None
    scheduler._native_cold_shared_config = lambda job: None
    scheduler._native_cold_config_for_model = lambda *a, **k: None
    scheduler._same_strategy_route = lambda *a, **k: True
    scheduler._admission_estimates = lambda *a, **k: (None, needed * GIB, False)
    scheduler._adaptive_moe_fit_enabled = lambda *a, **k: False
    scheduler._is_gpu_resident_for_model = lambda *a, **k: False
    scheduler._defer_or_reject_capacity_locked = lambda job, admission: False
    stamp = time.time() if timestamp is None else timestamp
    resource = {"available": True, "vendor": "nvidia", "vram_total_mb": 16 * 1024,
                "vram_available_mb": free * 1024, "sample_age_seconds": 0.1,
                "pressure_level": "nominal"}
    if bound:
        resource.update(timestamp=stamp, capacity_gpu_index=0, capacity_gpu_identity=identity)
    scheduler._resource_status = lambda: dict(resource)
    job = Job(id=1, model="synthetic", source="test", priority=3, execute=lambda: {})
    return scheduler, store, owner, job, stamp


def pending(store, owner, stamp, *, requested=4, free=4):
    row = store.acquire_capacity_lease(owner="laya:pending", requested_bytes=requested * GIB,
        total_bytes=16 * GIB, available_bytes=free * GIB,
        expected_reservation_generation=owner["generation"], free_sample_timestamp=stamp,
        capacity_gpu_identity=GPU)
    assert row is not None
    return row


def test_pending_claim_cannot_spend_same_free_sample_twice(tmp_path):
    s, store, owner, job, stamp = setup(tmp_path)
    old = pending(store, owner, stamp)
    # Full-device *declared* owner budget stays advisory. Four free GiB
    # are already committed to the pending lease, not yet physically allocated.
    admission = s._admission(background=False, model=job.model, wait_for_sample=False)
    assert admission["vram_admission"] == "admitted"
    assert admission["vram_available_bytes"] == 4 * GIB
    assert not s._claim_job_capacity(job)
    assert job.gpu_capacity_lease is None
    assert store.capacity_snapshot()["leases"] == [old]
    assert store.read()["generation"] == owner["generation"]


@pytest.mark.parametrize("bound", [True, False])
def test_valid_concurrent_claims_remain_admitted(tmp_path, bound):
    s, store, owner, job, stamp = setup(tmp_path, free=8, bound=bound)
    old = pending(store, owner, stamp, requested=2, free=8)
    assert s._claim_job_capacity(job)
    assert store.capacity_snapshot()["leases"] == [old, job.gpu_capacity_lease]
    assert job.gpu_capacity_lease["reservation_generation"] == owner["generation"]


@pytest.mark.parametrize("identity,bound,admit", [(GPU, True, True), (OTHER_GPU, True, False),
    ("bad", True, False), (GPU, False, False)])
def test_residency_credit_only_for_same_device_bound_sample(tmp_path, identity, bound, admit):
    s, store, owner, job, stamp = setup(tmp_path, free=6, identity=identity, bound=bound)
    old = store.acquire_capacity_lease(owner="preprocess-runtime:test", requested_bytes=6 * GIB,
        total_bytes=16 * GIB, available_bytes=10 * GIB, expected_reservation_generation=owner["generation"],
        capacity_gpu_identity=GPU)
    assert old is not None
    present = store.reconcile_preprocessing_capacity_lease(old, 4 * GIB, time.time(),
        capacity_gpu_identity=GPU)
    assert present is not None
    if bound:
        resource = s._resource_status()
        resource["timestamp"] = time.time()  # positively post-residency sample
        s._resource_status = lambda: dict(resource)
    assert s._claim_job_capacity(job) is admit
    observed = store.capacity_snapshot()["leases"]
    assert present in observed
    assert len(observed) == (2 if admit else 1)


@pytest.mark.parametrize("offset", [-6, 6])
def test_contradictory_wall_timestamp_never_grants_new_capacity(tmp_path, offset):
    s, store, owner, job, _ = setup(tmp_path, free=8, timestamp=time.time() + offset)
    assert not s._claim_job_capacity(job)
    assert store.capacity_snapshot()["leases"] == [] and store.read()["generation"] == owner["generation"]


def test_unbound_sample_still_protects_pending_free_pool(tmp_path):
    s, store, owner, job, stamp = setup(tmp_path, bound=False)
    old = pending(store, owner, stamp)
    assert not s._claim_job_capacity(job)
    assert store.capacity_snapshot()["leases"] == [old]


def test_warm_zero_incremental_route_does_not_create_new_lease(tmp_path):
    s, store, owner, job, stamp = setup(tmp_path, needed=8)
    old = pending(store, owner, stamp)
    s._is_gpu_resident_for_model = lambda *a, **k: True
    assert s._claim_job_capacity(job)
    assert job.gpu_capacity_lease is None and store.capacity_snapshot()["leases"] == [old]
