from __future__ import annotations

import hashlib
import json
import time

from local_ai_hub.external_gpu_reservation import ExternalGpuReservationStore


def _digest(seed: str) -> str:
    return hashlib.sha256(seed.encode("utf-8")).hexdigest()


def test_capacity_snapshot_reports_bounded_failure_reasons(tmp_path):
    store = ExternalGpuReservationStore(tmp_path / "gpu")
    assert store.capacity_snapshot_with_reason() == ({"reservation": None, "leases": []}, None)
    assert store.capacity_snapshot_with_reason(expected_internal_digest=_digest("missing")) == (
        None, "internal_reservation_mismatch",
    )
    store.path.write_text(_digest("unowned"), encoding="ascii")
    assert store.capacity_snapshot_with_reason() == (None, "unowned_or_unreadable_reservation")
    assert store.capacity_snapshot() is None


def test_scheduler_preserves_capacity_failure_reason(tmp_path):
    from types import SimpleNamespace

    from local_ai_hub.scheduler import AffinityScheduler, admission_rejection_message

    store = ExternalGpuReservationStore(tmp_path / "gpu")
    store.path.write_text(_digest("unowned"), encoding="ascii")
    scheduler = object.__new__(AffinityScheduler)
    scheduler.runtime = SimpleNamespace(resource_status=lambda: {
        "available": True, "vram_total_mb": 8192, "vram_available_mb": 6144,
        "sample_age_seconds": 0.1, "telemetry_stale": False,
    })
    scheduler._external_gpu_store = store
    scheduler._external_gpu_path = None
    scheduler._internal_gpu_digest = None
    assert scheduler.acquire_gpu_capacity_lease("test-owner", 1024) == {
        "state": "rejected", "reason": "gpu_capacity_unknown",
        "detail": "unowned_or_unreadable_reservation",
    }
    admission = scheduler._admission(background=False, wait_for_sample=False, resource={
        "available": True, "vram_total_mb": 8192, "vram_available_mb": 6144,
        "sample_age_seconds": 0.1, "telemetry_stale": False,
    })
    assert admission["reason"] == "gpu_capacity_unknown"
    assert admission["detail"] == "unowned_or_unreadable_reservation"
    assert admission_rejection_message(admission["reason"], background=False, detail=admission["detail"]) == (
        "model admission rejected: gpu_capacity_unknown (unowned_or_unreadable_reservation)"
    )
    assert admission_rejection_message("gpu_capacity_unknown", background=False, detail="untrusted") == (
        "model admission rejected: gpu_capacity_unknown"
    )


def _write_legacy_reservation(store: ExternalGpuReservationStore, token_digest: str) -> None:
    now = time.time()
    store.path.write_text(token_digest, encoding="ascii")
    store.metadata_path.write_text(json.dumps({
        "schema_version": 1,
        "generation": "legacy-generation",
        "token_digest": token_digest,
        "owner": "legacy-owner",
        "state": "active",
        "created_at": now,
        "updated_at": now,
        "expires_at": now + 900,
    }), encoding="utf-8")


def test_legacy_reservation_without_budget_admits_measured_capacity(tmp_path):
    store = ExternalGpuReservationStore(tmp_path / "gpu")
    _write_legacy_reservation(store, _digest("owner"))

    assert store.read()["generation"] == "legacy-generation"
    lease = store.acquire_capacity_lease(
        owner="laya:task-1",
        requested_bytes=4 * 1024**3,
        total_bytes=16 * 1024**3,
        available_bytes=8 * 1024**3,
    )
    assert lease is not None
    assert lease["reservation_generation"] == "legacy-generation"
    assert store.read() is not None


def test_budgeted_reservation_admits_capacity_lease_without_releasing_fence(tmp_path):
    store = ExternalGpuReservationStore(tmp_path / "gpu")
    reservation = store.reserve(
        _digest("owner"), owner="external-owner", owner_vram_budget_bytes=16 * 1024**3,
    )

    lease = store.acquire_capacity_lease(
        owner="laya:task-1",
        requested_bytes=4 * 1024**3,
        total_bytes=16 * 1024**3,
        available_bytes=4 * 1024**3,
    )

    assert reservation is not None
    assert lease is not None
    assert lease["reservation_generation"] == reservation["generation"]
    assert store.read()["generation"] == reservation["generation"]
    assert not store.release(reservation["token_digest"], reservation["generation"])


def test_capacity_lease_rejects_stale_generation_and_insufficient_capacity(tmp_path):
    store = ExternalGpuReservationStore(tmp_path / "gpu")
    store.reserve(_digest("owner"), owner="external-owner", owner_vram_budget_bytes=12 * 1024**3)

    assert store.acquire_capacity_lease(
        owner="laya:task-1", requested_bytes=4 * 1024**3,
        total_bytes=16 * 1024**3, available_bytes=8 * 1024**3,
        expected_reservation_generation="stale-generation",
    ) is None
    assert store.acquire_capacity_lease(
        owner="laya:task-1", requested_bytes=4 * 1024**3,
        total_bytes=16 * 1024**3, available_bytes=3 * 1024**3,
    ) is None
    admitted = store.acquire_capacity_lease(
        owner="laya:task-1", requested_bytes=5 * 1024**3,
        total_bytes=16 * 1024**3, available_bytes=8 * 1024**3,
    )
    assert admitted is not None


def test_capacity_lease_releases_only_for_matching_owner_and_generation(tmp_path):
    store = ExternalGpuReservationStore(tmp_path / "gpu")
    store.reserve(_digest("owner"), owner="external-owner", owner_vram_budget_bytes=8 * 1024**3)
    lease = store.acquire_capacity_lease(
        owner="laya:task-1", requested_bytes=4 * 1024**3,
        total_bytes=16 * 1024**3, available_bytes=5 * 1024**3,
    )

    assert lease is not None
    assert not store.release_capacity_lease(lease["lease_id"], "other-owner", lease["generation"])
    assert not store.release_capacity_lease(lease["lease_id"], lease["owner"], "stale-generation")
    assert store.release_capacity_lease(lease["lease_id"], lease["owner"], lease["generation"])


def test_capacity_lease_release_clears_idle_embedding_reservation(tmp_path):
    store = ExternalGpuReservationStore(tmp_path / "gpu")
    reservation = store.reserve(
        _digest("embedding"), owner="embedding:123:456", owner_vram_budget_bytes=8 * 1024**3,
    )
    lease = store.acquire_capacity_lease(
        owner="hub:request", requested_bytes=2 * 1024**3,
        total_bytes=16 * 1024**3, available_bytes=8 * 1024**3,
        expected_reservation_generation=reservation["generation"],
    )
    second_lease = store.acquire_capacity_lease(
        owner="hub:second-request", requested_bytes=2 * 1024**3,
        total_bytes=16 * 1024**3, available_bytes=8 * 1024**3,
        expected_reservation_generation=reservation["generation"],
    )

    assert reservation is not None and lease is not None and second_lease is not None
    assert store.renew(reservation["token_digest"], reservation["generation"], state="idle")
    assert not store.release(reservation["token_digest"], reservation["generation"])

    assert store.release_capacity_lease(lease["lease_id"], lease["owner"], lease["generation"])
    assert store.read()["generation"] == reservation["generation"]
    assert store.capacity_snapshot()["leases"] == [second_lease]
    assert store.release_capacity_lease(
        second_lease["lease_id"], second_lease["owner"], second_lease["generation"],
    )
    assert store.read() is None


def test_capacity_lease_release_preserves_idle_external_reservation(tmp_path):
    store = ExternalGpuReservationStore(tmp_path / "gpu")
    reservation = store.reserve(
        _digest("external"), owner="external-owner", owner_vram_budget_bytes=8 * 1024**3,
    )
    lease = store.acquire_capacity_lease(
        owner="hub:request", requested_bytes=2 * 1024**3,
        total_bytes=16 * 1024**3, available_bytes=8 * 1024**3,
        expected_reservation_generation=reservation["generation"],
    )

    assert reservation is not None and lease is not None
    assert store.renew(reservation["token_digest"], reservation["generation"], state="idle")
    assert not store.release(reservation["token_digest"], reservation["generation"])

    assert store.release_capacity_lease(lease["lease_id"], lease["owner"], lease["generation"])
    assert store.read()["generation"] == reservation["generation"]
    assert store.capacity_snapshot()["leases"] == []


def test_authorized_orphaned_laya_capacity_lease_release_requires_dead_owner_and_null_reservation(
    tmp_path, monkeypatch,
):
    from local_ai_hub import process_utils

    store = ExternalGpuReservationStore(tmp_path / "gpu")
    dead = store.acquire_capacity_lease(
        owner="laya-runtime:12345:deadbeef", requested_bytes=2 * 1024**3,
        total_bytes=16 * 1024**3, available_bytes=16 * 1024**3,
    )
    active = store.acquire_capacity_lease(
        owner="laya-runtime:12346:deadbeef", requested_bytes=2 * 1024**3,
        total_bytes=16 * 1024**3, available_bytes=16 * 1024**3,
    )
    assert dead is not None and active is not None
    monkeypatch.setattr(process_utils, "process_is_alive", lambda pid: pid == 12346)

    assert not store.release_orphaned_laya_capacity_lease(
        dead["lease_id"], dead["owner"], "stale-generation",
        consent=True, audit_reason="operator approved exact stale lease",
    )
    assert not store.release_orphaned_laya_capacity_lease(
        dead["lease_id"], dead["owner"], dead["generation"],
        consent=False, audit_reason="operator approved exact stale lease",
    )
    assert store.release_orphaned_laya_capacity_lease(
        dead["lease_id"], dead["owner"], dead["generation"],
        consent=True, audit_reason="operator approved exact stale lease",
    )
    assert not store.release_orphaned_laya_capacity_lease(
        active["lease_id"], active["owner"], active["generation"],
        consent=True, audit_reason="operator approved exact stale lease",
    )
    assert [item["lease_id"] for item in store.capacity_snapshot()["leases"]] == [active["lease_id"]]
    event = json.loads(store.audit_path.read_text(encoding="utf-8").splitlines()[-1])
    assert event["action"] == "consented_capacity_lease_release_dead_laya_owner"
    assert event["lease_id"] == dead["lease_id"]
    assert event["reservation_generation"] is None


def test_orphaned_laya_release_does_not_audit_when_capacity_write_fails(tmp_path, monkeypatch):
    from local_ai_hub import process_utils

    store = ExternalGpuReservationStore(tmp_path / "gpu")
    lease = store.acquire_capacity_lease(
        owner="laya-runtime:12345:deadbeef", requested_bytes=2 * 1024**3,
        total_bytes=16 * 1024**3, available_bytes=16 * 1024**3,
    )
    assert lease is not None
    monkeypatch.setattr(process_utils, "process_is_alive", lambda _pid: False)
    monkeypatch.setattr(store, "_write_capacity_leases", lambda _payload: False)

    assert not store.release_orphaned_laya_capacity_lease(
        lease["lease_id"], lease["owner"], lease["generation"],
        consent=True, audit_reason="operator approved exact stale lease",
    )
    assert store._read_capacity_leases_unlocked()["leases"] == [lease]
    events = [
        json.loads(line) for line in store.audit_path.read_text(encoding="utf-8").splitlines()
    ] if store.audit_path.exists() else []
    assert not any(event["action"] == "consented_capacity_lease_release_dead_laya_owner" for event in events)


def test_orphaned_laya_release_rolls_back_when_audit_fails(tmp_path, monkeypatch):
    from local_ai_hub import process_utils

    store = ExternalGpuReservationStore(tmp_path / "gpu")
    lease = store.acquire_capacity_lease(
        owner="laya-runtime:12345:deadbeef", requested_bytes=2 * 1024**3,
        total_bytes=16 * 1024**3, available_bytes=16 * 1024**3,
    )
    assert lease is not None
    monkeypatch.setattr(process_utils, "process_is_alive", lambda _pid: False)

    def fail_after_capacity_change(_event):
        assert store._read_capacity_leases_unlocked()["leases"] == []
        raise OSError("audit unavailable")

    monkeypatch.setattr(store, "_append_audit", fail_after_capacity_change)

    assert not store.release_orphaned_laya_capacity_lease(
        lease["lease_id"], lease["owner"], lease["generation"],
        consent=True, audit_reason="operator approved exact stale lease",
    )
    assert store._read_capacity_leases_unlocked()["leases"] == [lease]


def test_scheduler_dispatches_exact_orphaned_laya_capacity_release(tmp_path, monkeypatch):
    from local_ai_hub import process_utils
    from local_ai_hub.scheduler import AffinityScheduler

    store = ExternalGpuReservationStore(tmp_path / "gpu")
    lease = store.acquire_capacity_lease(
        owner="laya-runtime:12345:deadbeef", requested_bytes=2 * 1024**3,
        total_bytes=16 * 1024**3, available_bytes=16 * 1024**3,
    )
    assert lease is not None
    monkeypatch.setattr(process_utils, "process_is_alive", lambda pid: False)
    scheduler = object.__new__(AffinityScheduler)
    scheduler._external_gpu_store = store

    result = scheduler.gpu_reservation_operation(
        action="release_laya_capacity_lease", lease_id=lease["lease_id"],
        owner=lease["owner"], generation=lease["generation"], consent=True,
        audit_reason="operator approved exact stale lease",
    )

    assert result["success"] and result["mutation_applied"]
    assert result["lease_id"] == lease["lease_id"]
    assert store.capacity_snapshot()["leases"] == []


def test_scheduler_capacity_release_requires_exact_prestart_job_lease(tmp_path, monkeypatch):
    store = ExternalGpuReservationStore(tmp_path / "gpu")
    created_at = time.time()
    monkeypatch.setattr(store, "_clock", lambda: created_at)
    lease = store.acquire_capacity_lease(
        owner="scheduler-job:7", requested_bytes=2 * 1024**3,
        total_bytes=16 * 1024**3, available_bytes=16 * 1024**3,
    )
    assert lease is not None

    assert store.release_orphaned_scheduler_capacity_lease(
        lease["lease_id"], lease["owner"], lease["generation"],
        created_before=created_at + 1, consent=True, audit_reason="operator approved exact stale scheduler lease",
    )
    assert store.capacity_snapshot()["leases"] == []
    event = json.loads(store.audit_path.read_text(encoding="utf-8").splitlines()[-1])
    assert event["action"] == "consented_scheduler_capacity_lease_release_no_runner"
    assert event["lease_id"] == lease["lease_id"]


def test_scheduler_capacity_release_rejects_current_or_reservation_bound_lease(tmp_path):
    store = ExternalGpuReservationStore(tmp_path / "gpu")
    created_at = time.time()
    store._clock = lambda: created_at
    reservation = store.reserve(_digest("owner"), owner="external-owner", owner_vram_budget_bytes=8 * 1024**3)
    lease = store.acquire_capacity_lease(
        owner="scheduler-job:7", requested_bytes=2 * 1024**3,
        total_bytes=16 * 1024**3, available_bytes=8 * 1024**3,
    )
    assert reservation is not None and lease is not None

    assert not store.release_orphaned_scheduler_capacity_lease(
        lease["lease_id"], lease["owner"], lease["generation"],
        created_before=created_at + 1, consent=True, audit_reason="operator approved exact stale scheduler lease",
    )
    assert store.capacity_snapshot()["leases"] == [lease]


def test_scheduler_releases_expired_reservation_bound_lease_only_without_job_or_runner(tmp_path):
    import threading

    from local_ai_hub.scheduler import AffinityScheduler

    store = ExternalGpuReservationStore(tmp_path / "gpu")
    created_at = time.time()
    store._clock = lambda: created_at
    reservation = store.reserve(
        _digest("owner"), owner="embedding:12345:67890", owner_vram_budget_bytes=8 * 1024**3,
    )
    lease = store.acquire_capacity_lease(
        owner="scheduler-job:7", requested_bytes=2 * 1024**3,
        total_bytes=16 * 1024**3, available_bytes=8 * 1024**3,
    )
    assert reservation is not None and lease is not None
    store._clock = lambda: reservation["expires_at"] + 1

    scheduler = object.__new__(AffinityScheduler)
    scheduler._external_gpu_store = store
    scheduler._cond = threading.Condition()
    scheduler._pending = []
    scheduler._inflight_jobs = {}
    scheduler._started_at = created_at + 1

    result = scheduler.gpu_reservation_operation(
        action="release_scheduler_capacity_lease", lease_id=lease["lease_id"],
        owner=lease["owner"], generation=lease["generation"], consent=True,
        audit_reason="operator approved expired reservation-bound scheduler lease",
        ollama_runner_probe=lambda: False,
    )

    assert result["success"] and result["mutation_applied"]
    assert store.capacity_snapshot()["leases"] == []


def test_scheduler_releases_current_run_orphaned_job_lease_only_without_live_job_or_ollama_runner(tmp_path):
    import threading
    from types import SimpleNamespace

    from local_ai_hub.scheduler import AffinityScheduler

    store = ExternalGpuReservationStore(tmp_path / "gpu")
    created_at = time.time()
    store._clock = lambda: created_at
    lease = store.acquire_capacity_lease(
        owner="scheduler-job:7", requested_bytes=2 * 1024**3,
        total_bytes=16 * 1024**3, available_bytes=16 * 1024**3,
    )
    assert lease is not None
    scheduler = object.__new__(AffinityScheduler)
    scheduler._external_gpu_store = store
    scheduler._cond = threading.Condition()
    scheduler._pending = [SimpleNamespace(id=7)]
    scheduler._inflight_jobs = {}
    scheduler._started_at = created_at - 1

    def release(probe):
        return scheduler.gpu_reservation_operation(
            action="release_scheduler_capacity_lease", lease_id=lease["lease_id"],
            owner=lease["owner"], generation=lease["generation"], consent=True,
            audit_reason="operator approved exact stale scheduler lease",
            ollama_runner_probe=probe,
        )

    assert not release(lambda: False)["success"]
    scheduler._pending = []
    assert not release(lambda: True)["success"]
    assert store.capacity_snapshot()["leases"] == [lease]

    result = release(lambda: False)
    assert result["success"] and result["mutation_applied"]
    assert store.capacity_snapshot()["leases"] == []


def test_scheduler_capacity_release_retains_cancelled_preparing_and_native_cleanup_owner(tmp_path):
    import threading
    from types import SimpleNamespace

    from local_ai_hub.scheduler import AffinityScheduler

    store = ExternalGpuReservationStore(tmp_path / "gpu")
    created_at = time.time() - 1
    store._clock = lambda: created_at
    lease = store.acquire_capacity_lease(
        owner="scheduler-job:7", requested_bytes=2 * 1024**3,
        total_bytes=16 * 1024**3, available_bytes=16 * 1024**3,
    )
    assert lease is not None
    scheduler = object.__new__(AffinityScheduler)
    scheduler._external_gpu_store = store
    scheduler._cond = threading.Condition()
    scheduler._pending = []
    scheduler._inflight_jobs = {}
    scheduler._started_at = created_at - 1
    job = SimpleNamespace(id=7, gpu_capacity_lease=lease, magnitude_cleanup_pending=False)
    scheduler._preparing_gpu_job = job
    scheduler._magnitude_native_owner = None
    probes = []

    def release():
        return scheduler.gpu_reservation_operation(
            action="release_scheduler_capacity_lease", lease_id=lease["lease_id"],
            owner=lease["owner"], generation=lease["generation"], consent=True,
            audit_reason="operator approved exact orphaned scheduler lease",
            ollama_runner_probe=lambda: probes.append(True) or False,
        )

    # The caller removed the pending job, but normal cleanup deliberately
    # retains the lease while preparation remains its live owner.
    with scheduler._cond:
        scheduler._release_unstarted_gpu_capacity_locked(job)
    assert job.gpu_capacity_lease == lease
    result = release()
    assert not result["success"] and result["operation_not_started"]
    assert store.capacity_snapshot()["leases"] == [lease]
    assert probes == []

    # An abandoned native job can hold the same lease while its own cleanup
    # worker runs outside the condition, even though no queue/inflight row remains.
    scheduler._preparing_gpu_job = None
    scheduler._magnitude_native_owner = job
    job.magnitude_cleanup_pending = True
    with scheduler._cond:
        scheduler._release_unstarted_gpu_capacity_locked(job)
    assert job.gpu_capacity_lease == lease
    result = release()
    assert not result["success"] and result["operation_not_started"]
    assert store.capacity_snapshot()["leases"] == [lease]
    assert probes == []

    # The same exact lease can still be recovered if neither live owner remains.
    scheduler._magnitude_native_owner = None
    job.magnitude_cleanup_pending = False
    result = release()
    assert result["success"] and result["mutation_applied"]
    assert store.capacity_snapshot()["leases"] == []
    assert probes == [True]


def test_scheduler_capacity_release_wrong_generation_has_conflict_status(tmp_path):
    import threading

    from local_ai_hub.scheduler import AffinityScheduler

    store = ExternalGpuReservationStore(tmp_path / "gpu")
    created_at = time.time()
    store._clock = lambda: created_at
    lease = store.acquire_capacity_lease(
        owner="scheduler-job:8", requested_bytes=2 * 1024**3,
        total_bytes=16 * 1024**3, available_bytes=16 * 1024**3,
    )
    assert lease is not None
    scheduler = object.__new__(AffinityScheduler)
    scheduler._external_gpu_store = store
    scheduler._cond = threading.Condition()
    scheduler._pending = []
    scheduler._inflight_jobs = {}
    scheduler._started_at = created_at - 1

    result = scheduler.gpu_reservation_operation(
        action="release_scheduler_capacity_lease", lease_id=lease["lease_id"],
        owner=lease["owner"], generation="wrong-generation", consent=True,
        audit_reason="operator approved exact stale scheduler lease",
        ollama_runner_probe=lambda: False,
    )

    assert result["success"] is False
    assert result["error_code"] == "gpu_lease_conflict"
    assert result["status_code"] == 409
    assert result["terminal"] is True
    assert result["retryable"] is False
    assert store.capacity_snapshot()["leases"] == [lease]


def test_ollama_runner_probe_requires_a_valid_bounded_api_ps_response(monkeypatch):
    from local_ai_hub import http_server

    class Response:
        def __init__(self, value):
            self.body = json.dumps(value).encode("utf-8")

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def read(self, size):
            assert size == 262145
            return self.body[:size]

    seen = {}

    def open_url(request, timeout):
        seen.update(url=request.full_url, timeout=timeout)
        return Response({"models": []})

    monkeypatch.setattr(http_server.urllib.request, "urlopen", open_url)
    assert http_server._ollama_runner_present({"ollama": {"url": "http://ollama:11434/"}}) is False
    assert seen == {"url": "http://ollama:11434/api/ps", "timeout": 2}

    monkeypatch.setattr(http_server.urllib.request, "urlopen", lambda *_args, **_kwargs: Response({"models": [{"name": "model"}]}))
    assert http_server._ollama_runner_present({}) is True

    monkeypatch.setattr(http_server.urllib.request, "urlopen", lambda *_args, **_kwargs: Response({"unexpected": []}))
    try:
        http_server._ollama_runner_present({})
    except ValueError:
        pass
    else:
        raise AssertionError("malformed Ollama runner state must fail closed")


def test_authorized_orphaned_laya_capacity_lease_release_rejects_reservation_bound_lease(
    tmp_path, monkeypatch,
):
    from local_ai_hub import process_utils

    store = ExternalGpuReservationStore(tmp_path / "gpu")
    reservation = store.reserve(_digest("owner"), owner="external-owner", owner_vram_budget_bytes=8 * 1024**3)
    lease = store.acquire_capacity_lease(
        owner="laya-runtime:12345:deadbeef", requested_bytes=2 * 1024**3,
        total_bytes=16 * 1024**3, available_bytes=8 * 1024**3,
    )
    assert reservation is not None and lease is not None
    monkeypatch.setattr(process_utils, "process_is_alive", lambda pid: False)

    assert not store.release_orphaned_laya_capacity_lease(
        lease["lease_id"], lease["owner"], lease["generation"],
        consent=True, audit_reason="operator approved exact stale lease",
    )
    assert store.capacity_snapshot()["leases"] == [lease]


def test_capacity_lease_aggregates_multiple_owners(tmp_path):
    store = ExternalGpuReservationStore(tmp_path / "gpu")
    store.reserve(_digest("owner"), owner="external-owner", owner_vram_budget_bytes=4 * 1024**3)

    first = store.acquire_capacity_lease(
        owner="laya:resident", requested_bytes=4 * 1024**3,
        total_bytes=16 * 1024**3, available_bytes=8 * 1024**3,
    )
    second = store.acquire_capacity_lease(
        owner="hub:request", requested_bytes=4 * 1024**3,
        total_bytes=16 * 1024**3, available_bytes=8 * 1024**3,
    )

    assert first is not None and second is not None
    assert store.capacity_snapshot()["leases"] == [first, second]
    assert store.acquire_capacity_lease(
        owner="overflow", requested_bytes=5 * 1024**3,
        total_bytes=12 * 1024**3, available_bytes=8 * 1024**3,
    ) is None


def test_internal_digest_fence_allows_generation_bound_capacity_lease(tmp_path):
    store = ExternalGpuReservationStore(tmp_path / "gpu")
    digest = _digest("scheduler-internal")
    assert store.claim_internal(digest)

    assert store.capacity_snapshot(expected_internal_digest=digest) == {
        "reservation": None, "leases": [], "internal_fence_digest": digest,
    }
    assert store.acquire_capacity_lease(
        owner="laya:resident", requested_bytes=4 * 1024**3,
        total_bytes=16 * 1024**3, available_bytes=8 * 1024**3,
        expected_internal_digest=_digest("wrong-owner"),
    ) is None
    lease = store.acquire_capacity_lease(
        owner="laya:resident", requested_bytes=4 * 1024**3,
        total_bytes=16 * 1024**3, available_bytes=8 * 1024**3,
        expected_internal_digest=digest,
    )

    assert lease is not None
    assert lease["reservation_generation"] == f"internal:{digest}"
    assert store.capacity_snapshot(expected_internal_digest=digest)["leases"] == [lease]
    assert store.capacity_snapshot() is None
    assert not store.release_internal(digest)
    assert store.path.read_text(encoding="ascii") == digest
    assert store.release_capacity_lease(lease["lease_id"], lease["owner"], lease["generation"])
    assert store.release_internal(digest)


def test_internal_digest_capacity_admission_fails_closed_for_foreign_or_malformed_fence(tmp_path):
    store = ExternalGpuReservationStore(tmp_path / "gpu")
    foreign_digest = _digest("foreign-internal")
    store.path.write_text(foreign_digest, encoding="ascii")

    assert store.acquire_capacity_lease(
        owner="laya:resident", requested_bytes=4 * 1024**3,
        total_bytes=16 * 1024**3, available_bytes=8 * 1024**3,
        expected_internal_digest=_digest("scheduler-internal"),
    ) is None
    assert store.capacity_snapshot(expected_internal_digest=_digest("scheduler-internal")) is None
    store.path.write_text("malformed", encoding="ascii")
    assert store.acquire_capacity_lease(
        owner="laya:resident", requested_bytes=4 * 1024**3,
        total_bytes=16 * 1024**3, available_bytes=8 * 1024**3,
        expected_internal_digest=_digest("scheduler-internal"),
    ) is None


def test_gpu_reservation_status_does_not_reap_expired_external_reservation(tmp_path):
    import threading

    from local_ai_hub.scheduler import AffinityScheduler

    now = [time.time() - 10]
    store = ExternalGpuReservationStore(tmp_path / "gpu", ttl_seconds=1, clock=lambda: now[0])
    reservation = store.reserve(
        _digest("expired-status-reservation"), owner="external-session",
        owner_vram_budget_bytes=1024,
    )
    assert reservation is not None
    now[0] = time.time()

    scheduler = object.__new__(AffinityScheduler)
    scheduler._external_gpu_store = store
    scheduler._cond = threading.Condition()
    scheduler._internal_gpu_digest = None
    scheduler._internal_gpu_uncertain = False

    result = scheduler.gpu_reservation_operation(action="status")

    assert result["success"] and result["expired"]
    assert result["reaped"] is False
    assert store.status_snapshot()[0]["generation"] == reservation["generation"]


def test_gpu_reservation_status_explains_expired_internal_fence_without_releasing_it(tmp_path):
    import threading

    from local_ai_hub.scheduler import AffinityScheduler

    now = [time.time() - 10]
    store = ExternalGpuReservationStore(tmp_path / "gpu", ttl_seconds=1, clock=lambda: now[0])
    digest = _digest("expired-internal-status")
    assert store.claim_internal(digest)
    record = store.read()
    assert record is not None
    now[0] = time.time()

    scheduler = object.__new__(AffinityScheduler)
    scheduler._external_gpu_store = store
    scheduler._cond = threading.Condition()
    scheduler._internal_gpu_digest = digest
    scheduler._internal_gpu_uncertain = False

    result = scheduler.gpu_reservation_operation(action="status")

    assert result["success"] and result["expired"]
    assert result["manual_intervention_required"] is True
    assert result["reason_code"] == "expired_internal_fence_requires_operator_resolution"
    assert result["reaped"] is False
    assert store.status_snapshot()[0]["generation"] == record["generation"]


def test_observed_preprocessing_capacity_reconciles_exact_generation_and_two_bounds(tmp_path, monkeypatch):
    import local_ai_hub.gpu_monitor as monitor
    from local_ai_hub.gpu_sharing import claim_shared_capacity, release_shared_capacity
    mib = 1024**2
    total, cold, allocated = 15996*mib, 13453790896, 4073255168
    stamp = time.time() - .5
    clock = [stamp - .1]
    store = ExternalGpuReservationStore(tmp_path / "gpu", clock=lambda: clock[0])
    device_identity = "a" * 64
    old = store.acquire_capacity_lease(owner="preprocess-runtime:123:test", requested_bytes=cold,
                                       total_bytes=total, available_bytes=14500*mib,
                                       capacity_gpu_identity=device_identity)
    assert old is not None
    clock[0] = stamp + .2
    telemetry = {"available": True, "sample_age_seconds": 0.1, "vram_total_mb": 15996,
                 "vram_available_mb": 10048, "timestamp": stamp + .01,
                 "capacity_gpu_identity": device_identity}
    monkeypatch.setattr(monitor, "get_gpu_telemetry", lambda **kw: telemetry)
    assert claim_shared_capacity(store, 7010*mib, {}, "reranker", ordinary_cuda=True) is False
    assert store.reconcile_preprocessing_capacity_lease({**old, "generation": "wrong"}, allocated, stamp) is None
    exact = store.reconcile_preprocessing_capacity_lease(
        old, allocated, stamp, capacity_gpu_identity=device_identity)
    assert exact is not None and exact["requested_bytes"] == allocated + 1024**3
    assert exact["resident_bytes"] == allocated and exact["generation"] == old["generation"]
    telemetry["timestamp"] = stamp - .01   # stale relative to allocation, cannot credit
    assert claim_shared_capacity(store, 7010*mib, {}, "reranker", ordinary_cuda=True) is False
    telemetry["timestamp"] = stamp + .01
    telemetry["capacity_gpu_identity"] = "b" * 64
    assert claim_shared_capacity(store, 7010*mib, {}, "reranker", ordinary_cuda=True) is False
    telemetry["capacity_gpu_identity"] = device_identity
    telemetry["vram_available_mb"] = 13000  # physically insufficient occupied memory to prove that credit
    assert claim_shared_capacity(store, 8500*mib, {}, "reranker", ordinary_cuda=True) is False
    telemetry["vram_available_mb"] = 10048
    accepted = claim_shared_capacity(store, 7010*mib, {}, "reranker", ordinary_cuda=True)
    assert isinstance(accepted, tuple)
    assert claim_shared_capacity(store, 2500*mib, {}, "embedding", ordinary_cuda=True) is False
    assert release_shared_capacity(store, *accepted)
    assert store.release_capacity_lease(old["lease_id"], old["owner"], old["generation"])
    assert store.capacity_snapshot()["leases"] == []


def test_auxiliary_capacity_lease_records_current_process_identity(tmp_path, monkeypatch):
    import os
    import local_ai_hub.process_utils as process_utils

    identity = {
        "pid": os.getpid(), "executable": "C:/python.exe", "creation_identity": 12345,
        "creation_identity_type": "test-process-start",
    }
    monkeypatch.setattr(process_utils, "process_identity", lambda pid: identity if pid == os.getpid() else None)
    store = ExternalGpuReservationStore(tmp_path / "gpu")

    lease = store.acquire_capacity_lease(
        owner="auxiliary-share:embedding:test", requested_bytes=200,
        total_bytes=1000, available_bytes=800, require_unreserved=True,
    )

    assert lease is not None
    assert lease["owner_process_identity"] == identity
    assert store.capacity_snapshot()["leases"] == [lease]


def test_auxiliary_capacity_reaps_only_proven_dead_process_lease(tmp_path, monkeypatch):
    import os
    import local_ai_hub.process_utils as process_utils

    identity = {
        "pid": os.getpid(), "executable": "C:/python.exe", "creation_identity": 12345,
        "creation_identity_type": "test-process-start",
    }
    monkeypatch.setattr(process_utils, "process_identity", lambda pid: identity if pid == os.getpid() else None)
    store = ExternalGpuReservationStore(tmp_path / "gpu")
    stale = store.acquire_capacity_lease(
        owner="auxiliary-share:embedding:stale", requested_bytes=400,
        total_bytes=1000, available_bytes=800, require_unreserved=True,
    )
    assert stale is not None
    events = []
    monkeypatch.setattr(store, "_append_audit", events.append)
    monkeypatch.setattr(process_utils, "process_identity", lambda _pid: None)
    monkeypatch.setattr(process_utils, "process_is_alive", lambda _pid: False)

    admitted = store.acquire_capacity_lease(
        owner="auxiliary-share:reranker:new", requested_bytes=700,
        total_bytes=1000, available_bytes=800, require_unreserved=True,
    )

    assert admitted is not None
    assert store.capacity_snapshot()["leases"] == [admitted]
    assert len(events) == 1
    assert events[0]["action"] == "reaped_dead_auxiliary_capacity_leases"
    assert events[0]["lease_ids"] == [stale["lease_id"]]
    assert isinstance(events[0]["released_at"], (int, float))


def test_auxiliary_capacity_preserves_legacy_unknown_and_live_owner_leases(tmp_path, monkeypatch):
    import os
    import local_ai_hub.process_utils as process_utils

    identity = {
        "pid": os.getpid(), "executable": "C:/python.exe", "creation_identity": 54321,
        "creation_identity_type": "test-process-start",
    }
    monkeypatch.setattr(process_utils, "process_identity", lambda _pid: None)
    store = ExternalGpuReservationStore(tmp_path / "gpu")
    unknown = store.acquire_capacity_lease(
        owner="auxiliary-share:embedding:legacy", requested_bytes=100,
        total_bytes=1000, available_bytes=900, require_unreserved=True,
    )
    assert unknown is not None and "owner_process_identity" not in unknown
    monkeypatch.setattr(process_utils, "process_identity", lambda pid: identity if pid == os.getpid() else None)
    live = store.acquire_capacity_lease(
        owner="auxiliary-share:reranker:live", requested_bytes=100,
        total_bytes=1000, available_bytes=900, require_unreserved=True,
    )
    assert live is not None
    monkeypatch.setattr(process_utils, "process_identity", lambda pid: identity if pid == os.getpid() else None)
    monkeypatch.setattr(process_utils, "process_is_alive", lambda _pid: True)

    admitted = store.acquire_capacity_lease(
        owner="hub:other", requested_bytes=100,
        total_bytes=1000, available_bytes=900,
    )

    assert admitted is not None
    assert store.capacity_snapshot()["leases"] == [unknown, live, admitted]


def test_auxiliary_capacity_reaps_reused_pid_but_preserves_new_process(tmp_path, monkeypatch):
    import os
    import local_ai_hub.process_utils as process_utils

    original = {
        "pid": os.getpid(), "executable": "C:/python.exe", "creation_identity": 111,
        "creation_identity_type": "test-process-start",
    }
    replacement = {**original, "creation_identity": 222}
    monkeypatch.setattr(process_utils, "process_identity", lambda _pid: original)
    store = ExternalGpuReservationStore(tmp_path / "gpu")
    stale = store.acquire_capacity_lease(
        owner="auxiliary-share:embedding:old-pid", requested_bytes=400,
        total_bytes=1000, available_bytes=800, require_unreserved=True,
    )
    assert stale is not None
    monkeypatch.setattr(process_utils, "process_identity", lambda _pid: replacement)
    monkeypatch.setattr(process_utils, "process_is_alive", lambda _pid: True)

    admitted = store.acquire_capacity_lease(
        owner="auxiliary-share:embedding:new-pid", requested_bytes=700,
        total_bytes=1000, available_bytes=800, require_unreserved=True,
    )

    assert admitted is not None
    assert admitted["owner_process_identity"] == replacement
    assert store.capacity_snapshot()["leases"] == [admitted]


def test_scheduler_preparation_terminal_diagnostic_preserves_lease_and_owner(tmp_path, monkeypatch):
    from local_ai_hub.scheduler import AffinityScheduler, Job

    store = ExternalGpuReservationStore(tmp_path / "gpu")
    now = time.time()
    store._clock = lambda: now
    lease = store.acquire_capacity_lease(
        owner="scheduler-job:7", requested_bytes=2 * 1024**3,
        total_bytes=16 * 1024**3, available_bytes=16 * 1024**3,
    )
    assert lease is not None
    scheduler = object.__new__(AffinityScheduler)
    scheduler._external_gpu_store = store
    scheduler._started_at = now - 1
    job = Job(id=7, model="fixture", source="test", priority=1, execute=lambda: {},
              gpu_capacity_lease=lease, preparation_failure={
                  "stage": "native_readiness", "reason": "system_commit_reserve_low",
                  "generation_dispatched": False,
              })
    before = store.capacity_leases_path.read_bytes()
    scheduler._record_preparation_terminal_locked(job, switch_outcome_known=False)
    event = json.loads(store.audit_path.read_text(encoding="utf-8").splitlines()[-1])
    assert event["diagnostic_only"] is True
    assert (event["job_id"], event["lease_id"], event["owner"], event["generation"]) == (
        7, lease["lease_id"], lease["owner"], lease["generation"],
    )
    assert event["reason"] == "system_commit_reserve_low"
    assert event["generation_dispatched"] is False
    assert event["operation_not_started"] is None
    assert event["native_cleanup_confirmed"] is None and event["outcome_unknown"] is True
    assert event["scheduler_started_at"] == scheduler._started_at
    assert store.capacity_leases_path.read_bytes() == before

    job.preparation_failure = {"stage": "native_plan", "reason": "native_plan_ram_reserve_low",
                               "operation_not_started": True}
    scheduler._record_preparation_terminal_locked(job, switch_outcome_known=True)
    event = json.loads(store.audit_path.read_text(encoding="utf-8").splitlines()[-1])
    assert event["operation_not_started"] is True and event["outcome_unknown"] is False
    assert event["native_cleanup_confirmed"] is None
    assert store.capacity_leases_path.read_bytes() == before

    # Stale lease, nonmatching scheduler job, already dispatched and bounded
    # audit refusal must not append a misleading record or alter the lease.
    prior = store.audit_path.read_bytes()
    job.gpu_capacity_lease = {**lease, "generation": "other"}
    scheduler._record_preparation_terminal_locked(job, switch_outcome_known=True)
    job.gpu_capacity_lease = lease
    job.id = 8
    scheduler._record_preparation_terminal_locked(job, switch_outcome_known=True)
    job.id = 7
    job.started_at = 1.0
    scheduler._record_preparation_terminal_locked(job, switch_outcome_known=True)
    assert store.audit_path.read_bytes() == prior
    job.started_at = 0.0
    store.audit_path.write_bytes(b"x" * (1024 * 1024))
    scheduler._record_preparation_terminal_locked(job, switch_outcome_known=True)
    assert store.audit_path.stat().st_size == 1024 * 1024
    monkeypatch.setattr(store, "_append_audit", lambda _event: (_ for _ in ()).throw(OSError("audit unavailable")))
    store.audit_path.write_bytes(prior)
    scheduler._record_preparation_terminal_locked(job, switch_outcome_known=True)
    assert store.audit_path.read_bytes() == prior
    assert store.capacity_leases_path.read_bytes() == before


def test_abandoned_native_preparation_terminal_diagnostic_does_not_change_release(tmp_path):
    import threading

    from local_ai_hub.scheduler import AffinityScheduler, Job

    for closed in (False, True):
        root = tmp_path / str(closed)
        root.mkdir()
        store = ExternalGpuReservationStore(root / "gpu")
        now = time.time()
        store._clock = lambda: now
        lease = store.acquire_capacity_lease(
            owner="scheduler-job:7", requested_bytes=2 * 1024**3,
            total_bytes=16 * 1024**3, available_bytes=16 * 1024**3,
        )
        assert lease is not None
        scheduler = object.__new__(AffinityScheduler)
        scheduler._external_gpu_store = store
        scheduler._started_at = now - 1
        scheduler._cond = threading.Condition()
        scheduler._close_magnitude_job = lambda _job: (closed, not closed)
        scheduler._magnitude_binding_current = lambda _job, **kwargs: closed
        scheduler._forget_magnitude_owner_locked = lambda _job, **kwargs: None
        scheduler._magnitude_cleanup_failed_locked = lambda _job: None
        job = Job(id=7, model="fixture", source="test", priority=1, execute=lambda: {},
                  gpu_capacity_lease=lease, magnitude_cleanup_pending=True)

        scheduler._finish_abandoned_magnitude_job(job, lease)
        event = json.loads(store.audit_path.read_text(encoding="utf-8").splitlines()[-1])
        assert event["diagnostic_only"] is True
        assert event["native_cleanup_confirmed"] is closed
        assert event["outcome_unknown"] is not closed
        assert event["generation"] == lease["generation"]
        assert store.capacity_snapshot()["leases"] == ([] if closed else [lease])
        assert (job.gpu_capacity_lease is None if closed else job.gpu_capacity_lease == lease)
        assert job.magnitude_cleanup_pending is False
