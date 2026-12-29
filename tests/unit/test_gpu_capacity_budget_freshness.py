"""Synthetic GPU capacity admission and reservation regressions."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
import time

import pytest

from local_ai_hub import gpu_monitor
from local_ai_hub.external_gpu_reservation import (
    ExternalGpuReservationStore,
    conservative_gpu_capacity_budget_bytes,
)


@pytest.mark.parametrize(
    ("timestamp", "stale", "expected"),
    [
        (1000.0, False, 8 * 1024**3),
        (995.0, False, 8 * 1024**3),
        (994.9, False, None),
        (1000.1, False, None),
        (None, False, None),
        (float("nan"), False, None),
        (True, False, None),
        (1000.0, True, None),
        (1000.0, "false", None),
    ],
)
def test_capacity_budget_requires_fresh_measured_sample(monkeypatch, timestamp, stale, expected):
    monkeypatch.setattr(time, "time", lambda: 1000.0)
    monkeypatch.setattr(gpu_monitor, "get_gpu_telemetry", lambda: {
        "available": True,
        "vram_total_mb": 8192,
        "timestamp": timestamp,
        "telemetry_stale": stale,
    })
    assert conservative_gpu_capacity_budget_bytes() == expected


def test_concurrent_capacity_claims_do_not_overbook(tmp_path):
    store = ExternalGpuReservationStore(tmp_path / "reservation")
    barrier = Barrier(8)

    def claim(index):
        barrier.wait(timeout=10)
        return store.acquire_capacity_lease(
            owner=f"synthetic:{index}", requested_bytes=600,
            total_bytes=1000, available_bytes=1000, require_unreserved=True,
            free_sample_timestamp=time.time(), capacity_gpu_identity="a" * 64,
        )

    with ThreadPoolExecutor(max_workers=8) as executor:
        claims = list(executor.map(claim, range(8)))
    assert sum(claim is not None for claim in claims) == 1
