"""Restart and exact-owner fencing for isolated scheduler capacity state."""

import json
import subprocess
import sys
import time

from local_ai_hub.external_gpu_reservation import ExternalGpuReservationStore


def test_scheduler_capacity_survives_crash_and_requires_exact_recovery(tmp_path):
    path = tmp_path / "gpu"
    script = """
import json, os, sys
from local_ai_hub.external_gpu_reservation import ExternalGpuReservationStore
store = ExternalGpuReservationStore(sys.argv[1])
lease = store.acquire_capacity_lease(
    owner="scheduler-job:1", requested_bytes=600, total_bytes=1000, available_bytes=1000,
    require_unreserved=True,
)
assert lease is not None
print(json.dumps(lease), flush=True)
os._exit(17)
"""
    child = subprocess.run(
        [sys.executable, "-c", script, str(path)], capture_output=True, text=True, timeout=15,
    )
    assert child.returncode == 17, child.stderr
    old = json.loads(child.stdout)
    restarted = ExternalGpuReservationStore(path)
    assert restarted.acquire_capacity_lease(
        owner="scheduler-job:1", requested_bytes=600, total_bytes=1000,
        available_bytes=1000, require_unreserved=True,
    ) is None
    assert not restarted.release_capacity_lease(old["lease_id"], old["owner"], "wrong-generation")
    cutoff = time.time() + 1
    assert not restarted.release_orphaned_scheduler_capacity_lease(
        old["lease_id"], old["owner"], old["generation"], created_before=cutoff,
        consent=False, audit_reason="Synthetic crash recovery",
    )
    assert not restarted.release_orphaned_scheduler_capacity_lease(
        old["lease_id"], old["owner"], old["generation"], created_before=old["created_at"],
        consent=True, audit_reason="Synthetic crash recovery",
    )
    assert restarted.release_orphaned_scheduler_capacity_lease(
        old["lease_id"], old["owner"], old["generation"], created_before=cutoff,
        consent=True, audit_reason="Synthetic child exited; no runner was started",
    )
    new = restarted.acquire_capacity_lease(
        owner="scheduler-job:1", requested_bytes=600, total_bytes=1000,
        available_bytes=1000, require_unreserved=True,
    )
    assert new is not None
    assert new["generation"] != old["generation"]
    assert not restarted.release_capacity_lease(old["lease_id"], old["owner"], old["generation"])
    assert restarted.release_capacity_lease(new["lease_id"], new["owner"], new["generation"])
