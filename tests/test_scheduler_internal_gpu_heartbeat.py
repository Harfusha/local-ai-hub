from __future__ import annotations

import threading
import time

from local_ai_hub.external_gpu_reservation import ExternalGpuReservationStore
from local_ai_hub.scheduler import AffinityScheduler


def test_uncertain_internal_gpu_fence_expires_and_scheduler_recovers_when_idle(tmp_path):
    path = tmp_path / "external-gpu-reservation"
    store = ExternalGpuReservationStore(path, ttl_seconds=0.12)
    digest = "a" * 64
    assert store.claim_internal(digest)

    scheduler = AffinityScheduler.__new__(AffinityScheduler)
    scheduler._cond = threading.Condition()
    scheduler._internal_gpu_digest = digest
    scheduler._internal_gpu_uncertain = False
    scheduler._internal_gpu_uncertain_since = None
    scheduler._external_gpu_path = path
    scheduler._external_gpu_store = store
    scheduler._external_gpu_token = None
    scheduler._external_gpu_owned = False
    scheduler._external_gpu_generation = None
    scheduler._external_gpu_expiry_monotonic = None
    scheduler._external_gpu_operator_release_marker = None
    scheduler._inflight = 0
    scheduler._switching = False
    scheduler._gpu_prepare_in_progress = False
    scheduler._background_gpu_lease = False
    scheduler._running = True
    scheduler._start_internal_gpu_heartbeat(digest, store)
    heartbeat_stop = scheduler._internal_gpu_heartbeat_stop

    try:
        with scheduler._cond:
            scheduler._mark_internal_gpu_uncertain_locked()
        time.sleep(0.45)

        assert scheduler._external_gpu_reserved() is False
        assert store.owns_internal_fence(digest) is False
        assert scheduler._internal_gpu_uncertain is False
        assert scheduler._internal_gpu_digest is None
    finally:
        scheduler._running = False
        heartbeat_stop.set()
        store.release_internal(digest)


def test_expired_uncertain_internal_fence_waits_for_bound_resident_lease(tmp_path):
    now = [time.time() - 10]
    store = ExternalGpuReservationStore(tmp_path / "gpu", ttl_seconds=1, clock=lambda: now[0])
    digest = "b" * 64
    assert store.claim_internal(digest)
    lease = store.acquire_capacity_lease(
        owner="laya-runtime:resident", requested_bytes=2, total_bytes=16,
        available_bytes=12, expected_internal_digest=digest,
    )
    assert lease is not None
    scheduler = AffinityScheduler.__new__(AffinityScheduler)
    scheduler._cond = threading.Condition()
    scheduler._external_gpu_path = store.path
    scheduler._external_gpu_store = store
    scheduler._internal_gpu_digest = digest
    scheduler._internal_gpu_uncertain = True
    scheduler._internal_gpu_uncertain_since = time.monotonic() - 2
    scheduler._inflight = 0
    scheduler._switching = False
    scheduler._gpu_prepare_in_progress = False
    scheduler._background_gpu_lease = False
    now[0] += 2

    # Expiry and no scheduler jobs do not prove that the linked resident
    # runtime stopped. Preserve the exact fence through its normal lifetime.
    assert scheduler._external_gpu_reserved() is True
    assert store.owns_internal_fence(digest) is True
    assert scheduler._internal_gpu_uncertain is True
    status = scheduler.gpu_reservation_operation(action="status")
    assert status["expired"] is True
    assert status["manual_intervention_required"] is False
    assert status["recovery_pending"] is True
    assert status["reason_code"] == "expired_internal_fence_waiting_capacity_lease"
    assert status["blocking_capacity_leases_count"] == 1

    # Once the resident owner confirms cleanup, the original exact digest
    # can recover without operator override, external reaping, or restart.
    assert store.release_capacity_lease(lease["lease_id"], lease["owner"], lease["generation"])
    assert scheduler._external_gpu_reserved() is False
    assert store.owns_internal_fence(digest) is False
    assert scheduler._internal_gpu_uncertain is False

def test_recovery_requires_drained_scheduler_and_rechecks_expiry_under_lock(tmp_path):
    now = [100.0]
    store = ExternalGpuReservationStore(tmp_path / "reservation", ttl_seconds=5, clock=lambda: now[0])
    digest = "d" * 64
    assert store.claim_internal(digest)
    generation = store.read()["generation"]
    scheduler = AffinityScheduler.__new__(AffinityScheduler)
    scheduler._cond = threading.Condition()
    scheduler._external_gpu_store = store
    scheduler._external_gpu_path = store.path
    scheduler._internal_gpu_digest = digest
    scheduler._internal_gpu_uncertain = True
    scheduler._internal_gpu_uncertain_since = time.monotonic() - 15
    scheduler._switching = scheduler._gpu_prepare_in_progress = scheduler._background_gpu_lease = False
    scheduler._inflight = 1
    now[0] += 15
    assert scheduler._external_gpu_reserved()
    assert store.owns_internal_fence(digest)
    assert not store.release_expired_internal(digest, "wrong-generation")
    assert store.renew_internal(digest)
    scheduler._inflight = 0
    assert scheduler._external_gpu_reserved()
    assert not store.release_expired_internal(digest, generation)
    now[0] += 6
    assert not scheduler._external_gpu_reserved()
    assert store.read() is None


def test_digest_only_fence_never_authorizes_scheduler_or_release(tmp_path):
    path = tmp_path / "external-gpu-reservation"
    digest = "a" * 64
    path.write_text(digest, encoding="ascii")
    store = ExternalGpuReservationStore(path)
    scheduler = AffinityScheduler.__new__(AffinityScheduler)
    scheduler._external_gpu_path = path
    scheduler._external_gpu_store = store
    scheduler._internal_gpu_digest = digest

    assert not store.owns_internal_fence(digest)
    assert not store.renew_internal(digest)
    assert not store.release_internal(digest)
    assert store.capacity_snapshot(expected_internal_digest=digest) is None
    assert store.acquire_capacity_lease(
        owner="test", requested_bytes=1, total_bytes=4, available_bytes=4,
        expected_internal_digest=digest,
    ) is None
    assert scheduler._owned_internal_gpu_digest() is None
    assert scheduler._external_gpu_blocks_scheduler()
    assert scheduler._external_gpu_reserved()
    assert path.read_text(encoding="ascii") == digest

def test_foreign_internal_owner_cannot_be_admitted_or_released(tmp_path, monkeypatch):
    path = tmp_path / "external-gpu-reservation"
    store = ExternalGpuReservationStore(path)
    digest = "b" * 64
    with monkeypatch.context() as foreign:
        foreign.setattr(store, "_internal_owner", lambda: "hub-scheduler:987654321")
        assert store.claim_internal(digest)
    assert not store.owns_internal_fence(digest)
    assert not store.renew_internal(digest)
    assert not store.release_internal(digest)
    assert store.capacity_snapshot(expected_internal_digest=digest) is None
    assert store.acquire_capacity_lease(
        owner="test", requested_bytes=1, total_bytes=4, available_bytes=4,
        expected_internal_digest=digest,
    ) is None
    assert path.read_text(encoding="ascii") == digest

def test_missing_fence_does_not_confirm_release_of_remaining_metadata(tmp_path):
    path = tmp_path / "external-gpu-reservation"
    store = ExternalGpuReservationStore(path)
    digest = "c" * 64
    assert store.claim_internal(digest)
    path.unlink()
    scheduler = AffinityScheduler.__new__(AffinityScheduler)
    scheduler._external_gpu_path = path
    scheduler._external_gpu_store = store
    scheduler._internal_gpu_digest = digest
    scheduler._internal_gpu_uncertain = False
    scheduler._gpu_prepare_in_progress = False
    scheduler._cond = threading.Condition()
    with scheduler._cond:
        assert not scheduler._release_internal_gpu()
    assert scheduler._internal_gpu_digest == digest
    assert store.metadata_path.exists()
    assert scheduler._external_gpu_reserved()
    scheduler._internal_gpu_digest = None
    assert scheduler._external_gpu_reserved()

def test_gpu_store_io_failure_preserves_fence_state(tmp_path, monkeypatch):
    store = ExternalGpuReservationStore(tmp_path / "gpu", ttl_seconds=0.1)
    scheduler = AffinityScheduler.__new__(AffinityScheduler)
    scheduler._external_gpu_path = store.path
    scheduler._external_gpu_store = store
    scheduler._internal_gpu_digest = "d" * 64
    scheduler._internal_gpu_uncertain = False
    scheduler._gpu_prepare_in_progress = False
    scheduler._running = True
    scheduler._cond = threading.Condition()

    def unavailable(*_args):
        raise OSError("reservation store unavailable")

    monkeypatch.setattr(store, "owns_internal_fence", unavailable)
    monkeypatch.setattr(store, "release_internal", unavailable)
    monkeypatch.setattr(store, "renew_internal", unavailable)
    assert scheduler._owned_internal_gpu_digest() is None
    assert scheduler._external_gpu_blocks_scheduler()
    with scheduler._cond:
        assert not scheduler._release_internal_gpu()
    assert scheduler._internal_gpu_digest == "d" * 64
    scheduler._start_internal_gpu_heartbeat(scheduler._internal_gpu_digest, store)
    try:
        with scheduler._cond:
            assert scheduler._cond.wait_for(lambda: scheduler._internal_gpu_uncertain, timeout=2)
    finally:
        scheduler._internal_gpu_heartbeat_stop.set()


def test_gpu_claim_io_failure_does_not_create_local_ownership(tmp_path, monkeypatch):
    store = ExternalGpuReservationStore(tmp_path / "gpu")
    scheduler = AffinityScheduler.__new__(AffinityScheduler)
    scheduler._external_gpu_path = store.path
    scheduler._external_gpu_store = store
    scheduler._internal_gpu_digest = None
    scheduler._internal_gpu_uncertain = False

    def unavailable(*_args):
        raise OSError("reservation store unavailable")

    monkeypatch.setattr(store, "claim_internal", unavailable)
    assert not scheduler._claim_internal_gpu()
    assert scheduler._internal_gpu_digest is None

def test_owned_fence_observation_does_not_wait_for_mutation_lock(tmp_path, monkeypatch):
    store = ExternalGpuReservationStore(tmp_path / "gpu")
    digest = "e" * 64
    assert store.claim_internal(digest)

    def unexpected_lock():
        raise AssertionError("read-only ownership check acquired the mutation lock")

    monkeypatch.setattr(store, "_locked", unexpected_lock)
    assert store.owns_internal_fence(digest)


def test_owned_fence_observation_rejects_changed_generation(tmp_path, monkeypatch):
    store = ExternalGpuReservationStore(tmp_path / "gpu")
    digest = "f" * 64
    assert store.claim_internal(digest)
    read_metadata = store._read_metadata_unlocked
    calls = 0

    def changing_metadata():
        nonlocal calls
        calls += 1
        record = read_metadata()
        if calls > 1 and record:
            return {**record, "generation": "changed"}
        return record

    monkeypatch.setattr(store, "_read_metadata_unlocked", changing_metadata)
    assert not store.owns_internal_fence(digest)
