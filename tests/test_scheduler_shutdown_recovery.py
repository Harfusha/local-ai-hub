from threading import Event
from threading import Condition
import time
from types import SimpleNamespace

from local_ai_hub.scheduler import AffinityScheduler, Job
from local_ai_hub.external_gpu_reservation import ExternalGpuReservationStore
from tests.scheduler_fixture_support import fresh_gpu_resource


def test_shutdown_drains_activated_queued_job_without_dispatch(monkeypatch):
    runtime = SimpleNamespace(resource_status=lambda **_kw: fresh_gpu_resource(),
                              loaded_model_details=lambda **_kw: [])
    scheduler = AffinityScheduler(runtime, {"scheduler": {"max_parallel": 1, "max_queue": 8}})
    blocker_started, release_blocker = Event(), Event()
    executions, releases = [], []
    job = Job(id=1, model="fixture", source="test", priority=0,
              execute=lambda: executions.append("unexpected") or {"success": True},
              gpu_capacity_lease={"lease_id": "lease", "owner": "owner", "generation": "generation"})
    monkeypatch.setattr(scheduler, "release_gpu_capacity_lease",
                        lambda *identity: releases.append(identity) or True)

    def block_worker():
        blocker_started.set()
        release_blocker.wait(5)

    try:
        assert scheduler._executor is not None
        blocker = scheduler._executor.submit(block_worker)
        assert blocker_started.wait(2)
        with scheduler._cond:
            scheduler._pending.append(job)
            scheduler._activate_job_locked(job)
            scheduler._executor.submit(scheduler._run_job, job)
        scheduler.close()
        release_blocker.set()
        assert job.done.wait(3)
        blocker.result(timeout=2)
        assert executions == []
        assert releases == [("lease", "owner", "generation")]
        assert job.result["operation_not_started"] is True
        assert job.result["cancelled"] is True
        assert job.gpu_capacity_lease is None
        assert scheduler._inflight == 0
    finally:
        release_blocker.set()
        scheduler.close()


def test_unexpected_provider_cleanup_failure_fences_and_finishes(monkeypatch):
    def failed_close():
        raise ValueError("fixture cleanup failure")

    magnitude = SimpleNamespace(supports=lambda _model: True, service=object(),
                                grant=SimpleNamespace(lease_id="lease"), close=failed_close)
    runtime = SimpleNamespace(resource_status=lambda **_kw: fresh_gpu_resource(),
                              loaded_model_details=lambda **_kw: [], magnitude=magnitude)
    scheduler = AffinityScheduler(runtime, {"scheduler": {"max_parallel": 1, "max_queue": 8}})
    job = Job(id=2, model="fixture", source="test", priority=0, execute=lambda: {"success": True},
              gpu_capacity_lease={"lease_id": "lease", "owner": "owner", "generation": "generation"})
    releases = []
    monkeypatch.setattr(scheduler, "release_gpu_capacity_lease", lambda *identity: releases.append(identity) or True)
    try:
        with scheduler._cond:
            scheduler._pending.append(job)
            scheduler._activate_job_locked(job)
        scheduler._run_job(job)
        assert job.done.is_set() and scheduler._inflight == 0
        assert job.result["cleanup_unconfirmed"] is True
        assert job.result["outcome_unknown"] is True
        assert job.gpu_outcome_unknown is True and scheduler._internal_gpu_uncertain
        assert job.gpu_capacity_lease is not None and releases == []
    finally:
        scheduler.close()


def test_unknown_native_shared_job_requires_authorized_recovery(tmp_path):
    store = ExternalGpuReservationStore(tmp_path / "gpu", ttl_seconds=1)
    lease = store.acquire_capacity_lease(owner="scheduler-job:7", requested_bytes=4,
                                         total_bytes=16, available_bytes=12, require_unreserved=True)
    assert lease is not None
    scheduler = AffinityScheduler.__new__(AffinityScheduler)
    scheduler._cond = Condition()
    scheduler._external_gpu_path = store.path
    scheduler._external_gpu_store = store
    scheduler._internal_gpu_digest = None
    scheduler._internal_gpu_uncertain = True
    scheduler._internal_gpu_uncertain_since = time.monotonic() - 2
    scheduler._inflight = 0
    scheduler._switching = False
    scheduler._gpu_prepare_in_progress = False
    scheduler._background_gpu_lease = False
    assert scheduler._external_gpu_blocks_scheduler() is True
    assert scheduler._internal_gpu_uncertain is True
    assert store.release_capacity_lease(lease["lease_id"], lease["owner"], lease["generation"])
    # Releasing capacity does not establish that the unknown operation stopped.
    assert scheduler._external_gpu_blocks_scheduler() is True
    assert scheduler._internal_gpu_uncertain is True
    assert not store.release_current_with_consent(consent=False, audit_reason="fixture recovery")
    assert store.release_current_with_consent(consent=True, audit_reason="fixture recovery")
    assert scheduler._external_gpu_blocks_scheduler() is False
    assert scheduler._internal_gpu_uncertain is False
