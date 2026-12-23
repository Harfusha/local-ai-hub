from pathlib import Path

from local_ai_hub.external_gpu_reservation import ExternalGpuReservationStore


DIGEST = "a" * 64


def test_release_recovers_after_fence_unlink_but_before_metadata_unlink(tmp_path, monkeypatch):
    store = ExternalGpuReservationStore(tmp_path / "gpu")
    assert store.claim_internal(DIGEST)
    unlink = Path.unlink

    def fail_metadata(path, *args, **kwargs):
        if path == store.metadata_path:
            raise OSError("simulated interruption")
        return unlink(path, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "unlink", fail_metadata)
        assert not store.release_internal(DIGEST)
    assert not store.path.exists()
    assert store._read_metadata_unlocked()["state"] == "releasing"
    reaped, record, _ = store.scheduler_snapshot()
    assert reaped and record is None
    assert not store.metadata_path.exists()
    assert store.claim_internal("b" * 64)
    assert store.release_internal("b" * 64)


def test_release_recovers_before_fence_unlink_only_with_matching_digest(tmp_path, monkeypatch):
    store = ExternalGpuReservationStore(tmp_path / "gpu")
    assert store.claim_internal(DIGEST)
    with monkeypatch.context() as patch:
        patch.setattr(store, "_finish_releasing_unlocked", lambda _record: False)
        assert not store.release_internal(DIGEST)
    store.path.write_text("b" * 64, encoding="ascii")
    assert not store.scheduler_snapshot()[0]
    assert store.path.read_text(encoding="ascii") == "b" * 64
    assert store.metadata_path.exists()
    store.path.write_text(DIGEST, encoding="ascii")
    assert store.scheduler_snapshot()[0]
    assert not store.path.exists() and not store.metadata_path.exists()


def test_unknown_or_active_fence_is_never_recovered_as_release(tmp_path):
    store = ExternalGpuReservationStore(tmp_path / "gpu")
    store.path.write_text(DIGEST, encoding="ascii")
    assert not store.scheduler_snapshot()[0]
    assert store.path.exists()
    store.path.unlink()
    assert store.claim_internal(DIGEST)
    store.path.unlink()
    assert not store.scheduler_snapshot()[0]
    assert store.metadata_path.exists()


def test_owner_can_retry_interrupted_release_without_replaying_gpu_work(tmp_path, monkeypatch):
    store = ExternalGpuReservationStore(tmp_path / "gpu")
    assert store.claim_internal(DIGEST)
    with monkeypatch.context() as patch:
        patch.setattr(store, "_finish_releasing_unlocked", lambda _record: False)
        assert not store.release_internal(DIGEST)
    assert not store.release_internal("b" * 64)
    assert store.path.exists()
    assert store.release_internal(DIGEST)
    assert not store.path.exists() and not store.metadata_path.exists()


def test_pending_release_does_not_remove_a_live_capacity_lease(tmp_path):
    store = ExternalGpuReservationStore(tmp_path / "gpu")
    assert store.claim_internal(DIGEST)
    lease = store.acquire_capacity_lease(
        owner="scheduler-job:1", requested_bytes=1024, total_bytes=4096,
        available_bytes=4096, expected_internal_digest=DIGEST,
    )
    assert lease is not None
    record = store._read_metadata_unlocked()
    assert store._write_metadata({**record, "state": "releasing"})
    assert not store.scheduler_snapshot()[0]
    assert store.path.exists()
    assert store._read_capacity_leases_unlocked()["leases"] == [lease]
    assert store._write_capacity_leases({"schema_version": 1, "leases": []})
    assert store.scheduler_snapshot()[0]
