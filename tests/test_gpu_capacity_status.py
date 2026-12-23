import threading
from types import SimpleNamespace

from local_ai_hub.scheduler import AffinityScheduler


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
