import threading
from types import SimpleNamespace

from local_ai_hub.background_gpu import IdleGPUWorker


def _worker(monkeypatch, estimates):
    worker = IdleGPUWorker.__new__(IdleGPUWorker)
    worker._lock = threading.RLock()
    worker._setup_lock = threading.RLock()
    worker._closed = False
    worker.cpu_fallback_enabled = True
    worker.model = "test-model"
    worker.config = {}
    worker._cpu_retry_after = 0
    worker._cpu_retry_interval = 1
    worker._cpu_stop_unconfirmed = False
    worker._cpu_capacity_lease = None
    worker._cpu_capacity_required_memory = None
    worker._cpu_capacity_owner = "test-owner"
    worker._cpu_threads = 1
    worker._cpu_lease = False
    worker.cpu_runtime = SimpleNamespace(
        is_online=lambda: True, managed_profile_status=lambda: {"managed": True},
        prepare_model=lambda *args, **kwargs: None,
        loaded_model_details=lambda: [{"name": "test-model", "vram_bytes": 0}],
        stop_managed_server=lambda: True,
    )
    requests, released = [], []

    def acquire(owner, memory, **kwargs):
        requests.append(memory)
        if len(requests) > 1 and memory != requests[0]:
            return {"state": "rejected", "reason": "cpu_lease_conflict"}
        return {"state": "accepted", "lease_id": "lease"}

    def release(lease, owner):
        released.append((lease, owner))
        return True

    worker.scheduler = SimpleNamespace(acquire_background_cpu=acquire, release_background_cpu=release)
    values = iter(estimates)
    monkeypatch.setattr(worker, "_cpu_memory_requirement", lambda: (next(values), None))
    return worker, requests, released


def test_cpu_lease_keeps_original_reservation_after_model_becomes_resident(monkeypatch):
    worker, requests, released = _worker(monkeypatch, [4000, 256])
    assert worker._acquire_cpu_session()
    assert worker._acquire_cpu_session()
    assert requests == [4000, 4000]
    assert not released
    assert worker._stop_and_release_cpu()
    assert released == [("lease", "test-owner")]
    assert worker._cpu_capacity_required_memory is None


def test_cpu_lease_growth_requires_confirmed_stop_before_retry(monkeypatch):
    worker, requests, released = _worker(monkeypatch, [256, 4000])
    assert worker._acquire_cpu_session()
    assert not worker._acquire_cpu_session()
    assert requests == [256]
    assert released == [("lease", "test-owner")]
    assert worker._cpu_capacity_lease is None
