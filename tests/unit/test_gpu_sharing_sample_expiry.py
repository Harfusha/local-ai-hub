"""GPU sharing must recheck sample age while acquiring the capacity lease."""

import time

import pytest

from local_ai_hub import gpu_monitor
from local_ai_hub.external_gpu_reservation import ExternalGpuReservationStore
from local_ai_hub.gpu_sharing import claim_shared_capacity


@pytest.mark.parametrize(("lock_time", "admitted"), [(1000.0, True), (1005.0, True), (1005.1, False)])
def test_shared_claim_rechecks_sample_after_lock_wait(tmp_path, monkeypatch, lock_time, admitted):
    monkeypatch.setattr(time, "time", lambda: 1000.0)
    monkeypatch.setattr(gpu_monitor, "get_gpu_telemetry", lambda: {
        "available": True,
        "timestamp": 1000.0,
        "vram_total_mb": 8192,
        "vram_available_mb": 8192,
    })
    store = ExternalGpuReservationStore(tmp_path / "gpu", clock=lambda: lock_time)
    claim = claim_shared_capacity(store, 1024**3, {}, "embedding")
    assert (claim is not False) is admitted


def test_shared_claim_rejects_missing_timestamp_even_with_sample_age(tmp_path, monkeypatch):
    monkeypatch.setattr(gpu_monitor, "get_gpu_telemetry", lambda: {
        "available": True,
        "sample_age_seconds": 0.0,
        "vram_total_mb": 8192,
        "vram_available_mb": 8192,
    })
    store = ExternalGpuReservationStore(tmp_path / "gpu")
    assert claim_shared_capacity(store, 1024**3, {}, "embedding") is False
