from types import SimpleNamespace
import threading

import pytest

from local_ai_hub.background_gpu import IdleGPUWorker


@pytest.mark.parametrize(("devices", "observed", "expected"), [
    ([{"kind": "device", "name": "SYCL1", "model_bytes": 100}], True, True),
    ([{"kind": "host", "name": "CPU", "model_bytes": 100}], True, False),
    ([{"kind": "device", "name": "SYCL0", "model_bytes": 100}], True, False),
    ([{"kind": "device", "name": "SYCL1", "model_bytes": 0}], True, False),
    ([{"kind": "device", "name": "SYCL1", "model_bytes": 100}], False, False),
    ([{"kind": "device", "name": "SYCL1", "model_bytes": 100},
      {"kind": "device", "name": "SYCL0", "model_bytes": 100}], True, False),
])
def test_sycl_file_card_requires_exact_measured_device(devices, observed, expected):
    worker = IdleGPUWorker.__new__(IdleGPUWorker)
    worker._bg_config = {"_preprocessing_igpu": {"name": "fixture"}}
    runtime = SimpleNamespace(qualified_preprocessing_device=lambda: "SYCL1")
    worker.runtime = runtime
    worker._verified_background_model_details = lambda _: [{
        "runner_memory_effective_state": "observed", "placement_observed": observed,
        "context_length": 8192,
        "runner_memory_effective": {"context_length": 8192, "devices": devices},
    }]
    valid, context = worker._native_file_card_context("fixture", runtime, worker._bg_config)
    assert valid is expected
    assert context == (8192 if expected else None)


@pytest.mark.parametrize("active", [0, 1])
def test_sycl_rejection_cools_down_without_stopping_active_requests(active):
    worker = IdleGPUWorker.__new__(IdleGPUWorker)
    worker._lock = threading.RLock()
    worker._active = active
    worker.profile_retry_cooldown = 30
    worker._retry_after = 0
    stopped = []
    worker._stop_and_release_gpu = lambda: stopped.append(True)
    worker._reject_igpu_placement()
    assert worker._retry_after > 0
    assert "unverified" in worker._last_error
    assert bool(stopped) is (active == 0)
