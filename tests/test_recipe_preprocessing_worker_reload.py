import threading

from local_ai_hub.background_gpu import IdleGPUWorker
from local_ai_hub.qualified_preprocessing_runtime import QualifiedPreprocessingRuntime


def worker_for_reload():
    worker = IdleGPUWorker.__new__(IdleGPUWorker)
    worker._setup_lock = threading.RLock()
    worker._cpu_slot = threading.Lock()
    worker._closed = False
    worker._cpu_lease = False
    worker._cpu_stop_unconfirmed = False
    worker._unqualified_cpu_route_unavailable = True
    worker._unqualified_cpu_config = {"preprocessing": {"model": "chosen"}}
    worker.config = {"_config_path": "unused", "preprocessing": {"model": "chosen"}}
    worker.model = "chosen"
    worker.scheduler = object()
    worker.cpu_runtime = object()
    worker.request_qualified_cpu_reload()
    return worker


def test_reload_waits_for_cpu_slot_and_uses_persisted_marker(monkeypatch):
    marker = {"enabled": True, "plan_sha256": "a" * 64,
              "install_receipt_sha256": "b" * 64, "memory_limit_mib": 1024}
    monkeypatch.setattr("local_ai_hub.config.load_config",
                        lambda *a, **k: {"preprocessing": {"model": "chosen", "qualified_cpu_recipe": marker}})
    worker = worker_for_reload()
    worker._cpu_slot.acquire()
    try:
        assert not worker._reload_qualified_cpu_at_batch_boundary()
        assert worker._qualified_cpu_reload_pending
    finally:
        worker._cpu_slot.release()
    assert worker._reload_qualified_cpu_at_batch_boundary()
    assert isinstance(worker.cpu_runtime, QualifiedPreprocessingRuntime)
    assert worker.config["preprocessing"]["qualified_cpu_recipe"] == marker
    assert not worker._qualified_cpu_reload_pending


def test_reload_preserves_old_owner_on_unconfirmed_stop(monkeypatch):
    marker = {"enabled": True, "plan_sha256": "a" * 64,
              "install_receipt_sha256": "b" * 64, "memory_limit_mib": 1024}
    monkeypatch.setattr("local_ai_hub.config.load_config",
                        lambda *a, **k: {"preprocessing": {"model": "chosen", "qualified_cpu_recipe": marker}})
    worker = worker_for_reload()
    old = worker.cpu_runtime
    worker._cpu_lease = True
    worker._stop_and_release_cpu = lambda: False
    assert not worker._reload_qualified_cpu_at_batch_boundary()
    assert worker.cpu_runtime is old
    assert worker._qualified_cpu_reload_pending
    assert "qualified_cpu_recipe" not in worker.config["preprocessing"]


def test_reload_rejects_changed_model(monkeypatch):
    monkeypatch.setattr("local_ai_hub.config.load_config",
                        lambda *a, **k: {"preprocessing": {"model": "other"}})
    worker = worker_for_reload()
    old = worker.cpu_runtime
    assert not worker._reload_qualified_cpu_at_batch_boundary()
    assert worker.cpu_runtime is old
    assert worker._qualified_cpu_reload_pending


def test_reload_restores_unqualified_route_after_rollback(monkeypatch):
    worker = worker_for_reload()
    worker.config["preprocessing"]["qualified_cpu_recipe"] = {"enabled": True}
    worker._cpu_lease = True
    stopped = []
    worker._stop_and_release_cpu = lambda: stopped.append(True) or True
    monkeypatch.setattr("local_ai_hub.config.load_config",
                        lambda *a, **k: {"preprocessing": {"model": "chosen"}})
    monkeypatch.setattr("local_ai_hub.background_gpu.OllamaRuntime", lambda *a, **k: object())
    assert worker._reload_qualified_cpu_at_batch_boundary()
    assert stopped == [True]
    assert worker._cpu_route_unavailable
    assert "qualified_cpu_recipe" not in worker.config["preprocessing"]
