from local_ai_hub.external_gpu_reservation import ExternalGpuReservationStore
from local_ai_hub.scheduler import admission_rejection_message


def test_internal_fence_reports_expiry_without_auto_release(tmp_path):
    now = 100.0
    store = ExternalGpuReservationStore(tmp_path / "reservation", clock=lambda: now)
    digest = "a" * 64
    assert store.claim_internal(digest)
    record = store.status_snapshot()[0]
    assert store.capacity_snapshot_with_reason() == (None, "internal_reservation_in_use")
    assert store.capacity_snapshot_with_reason(expected_internal_digest=digest)[0]
    now = record["expires_at"] + 1
    snapshot, detail = store.capacity_snapshot_with_reason()
    assert snapshot is None and detail == "expired_internal_reservation"
    message = admission_rejection_message("gpu_capacity_unknown", background=False, detail=detail)
    assert "gpu_reservation_status" in message and digest not in message
    assert not store.reap_expired()
    assert store.status_snapshot()[0]["generation"] == record["generation"]
    assert not store.release_with_consent(record["generation"], consent=False, audit_reason="fixture")
    assert store.release_with_consent(record["generation"], consent=True, audit_reason="fixture")
    assert store.capacity_snapshot_with_reason() == ({"reservation": None, "leases": []}, None)


def test_expired_internal_fence_still_protects_capacity_leases(tmp_path):
    now = 100.0
    store = ExternalGpuReservationStore(tmp_path / "reservation", clock=lambda: now)
    digest = "b" * 64
    assert store.claim_internal(digest)
    record = store.status_snapshot()[0]
    lease = store.acquire_capacity_lease(
        owner="fixture", requested_bytes=1, total_bytes=2, available_bytes=2,
        expected_internal_digest=digest,
    )
    assert lease
    now = record["expires_at"] + 1
    assert not store.release_with_consent(record["generation"], consent=True, audit_reason="fixture")
    assert store.release_capacity_lease(lease["lease_id"], "fixture", lease["generation"])
    assert store.release_with_consent(record["generation"], consent=True, audit_reason="fixture")
