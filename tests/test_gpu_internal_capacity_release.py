import os

from local_ai_hub.external_gpu_reservation import ExternalGpuReservationStore


def test_authorized_release_removes_internal_generation_capacity(tmp_path):
    store = ExternalGpuReservationStore(tmp_path / "reservation")
    digest = "a" * 64
    record = store.reserve(digest, owner=f"hub-scheduler:{os.getpid()}", owner_vram_budget_bytes=4096)
    assert record is not None
    assert store.renew(digest, record["generation"], state="active")
    lease = store.acquire_capacity_lease(
        owner="scheduler-job:1", requested_bytes=1024, total_bytes=4096,
        available_bytes=4096, expected_reservation_generation=f"internal:{digest}",
        expected_internal_digest=digest,
    )
    assert lease is not None
    assert store.release_current_with_consent(consent=True, audit_reason="isolated test")
    assert store.status_snapshot()[3] == []
