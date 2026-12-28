import threading
from types import SimpleNamespace

from local_ai_hub.scheduler import AffinityScheduler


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
