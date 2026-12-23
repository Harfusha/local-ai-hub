from types import SimpleNamespace

import pytest

from local_ai_hub import opencode_priority as priority
from local_ai_hub.laya_lifecycle import LayaSessionLifecycle
from local_ai_hub.scheduler import AffinityScheduler
from local_ai_hub.external_gpu_reservation import ExternalGpuReservationStore
from local_ai_hub.embeddings import EmbeddingModel
from local_ai_hub.reranker import Reranker
from local_ai_hub.gpu_sharing import (capacity_guard, claim_shared_capacity, estimate_weight_budget,
                                      release_shared_capacity, sharing_budget)
from tests.test_laya_runtime import FakeAgent, adapter, candidate


@pytest.mark.parametrize(("name", "command", "expected"), [
    ("opencode.exe", [], True),
    ("opencode", [], True),
    ("node.exe", ["node.exe", r"C:\\tools\\opencode.js"], True),
    ("node.exe", ["node.exe", "server.js", "opencode"], False),
    ("node.exe", ["node.exe", "server.js", "--opencode"], False),
    ("python.exe", ["python.exe", "opencode"], False),
])
def test_process_identification(name, command, expected):
    assert priority._is_opencode_process(name, command) is expected


def test_detection_and_recovery(monkeypatch):
    process = SimpleNamespace(info={"name": "opencode.exe"})
    monkeypatch.setattr(priority, "_checked_at", 0.0)
    monkeypatch.setattr(priority.psutil, "process_iter", lambda _: iter([process]))
    assert priority.opencode_has_priority()
    assert not priority.is_opencode_proxy("review")
    assert priority.is_opencode_proxy("proxy:opencode:fallback")
    monkeypatch.setattr(priority, "_checked_at", 0.0)
    monkeypatch.setattr(priority.psutil, "process_iter", lambda _: iter([]))
    assert not priority.opencode_has_priority()


def test_enumeration_failure_is_conservative(monkeypatch):
    def fail(_):
        raise OSError("unavailable")

    monkeypatch.setattr(priority, "_checked_at", 0.0)
    monkeypatch.setattr(priority.psutil, "process_iter", fail)
    assert priority.opencode_has_priority()


def test_idle_opencode_does_not_reject_hub_work(monkeypatch):
    monkeypatch.setattr(priority, "opencode_has_priority", lambda: True)
    scheduler = AffinityScheduler(SimpleNamespace(), {})
    monkeypatch.setattr(scheduler, "_external_gpu_reserved", lambda: False)
    monkeypatch.setattr(scheduler, "_admission", lambda **kwargs: {"state": "accepted"})
    try:
        with scheduler._cond:
            job = scheduler._queue_job_locked(
                "model", source="review", execute=lambda: {}, priority=1, background=False,
            )
            assert job in scheduler._pending
            scheduler._pending.remove(job)
    finally:
        scheduler.close()


def test_actual_proxy_request_gets_bounded_queue_priority(monkeypatch):
    scheduler = AffinityScheduler.__new__(AffinityScheduler)
    scheduler._stats = {}
    regular = SimpleNamespace(model="regular", source="review", background=False, priority=3, created_at=10)
    proxy = SimpleNamespace(model="proxy", source="proxy:opencode", background=False, priority=3, created_at=10)
    assert scheduler._choose_initial_model([regular, proxy], 10, loaded_models=set()) == "proxy"
    scheduler._active_model = "shared"
    regular.model = proxy.model = "shared"
    regular.id, proxy.id = 1, 2
    regular.fairness_checked_at = proxy.fairness_checked_at = None
    assert scheduler._choose_job_for_active_model(10, [regular, proxy]) is proxy


def test_idle_opencode_allows_real_scheduler_dispatch(tmp_path, monkeypatch):
    from tests.test_scheduler_execution_timing import _scheduler

    monkeypatch.setattr(priority, "opencode_has_priority", lambda: True)
    scheduler, _ = _scheduler(tmp_path, loaded=True)
    try:
        calls = []
        result = scheduler.submit(
            "model", source="review",
            execute=lambda: calls.append("executed") or {"success": True, "answer": "ok"},
            wait_timeout=3,
        )
        assert result["success"] is True and result["answer"] == "ok"
        assert calls == ["executed"]
    finally:
        scheduler.close()


def test_laya_yields_idle_session_even_when_idle_unload_disabled():
    closed = []
    lifecycle = LayaSessionLifecycle(idle_unload_seconds=0, close_session=lambda session: closed.append(session) or True)
    session = object()
    with lifecycle.inference_session(lambda: session):
        assert lifecycle.poll_idle_unload(force=True) == "busy"
    assert lifecycle.poll_idle_unload() == "disabled"
    assert lifecycle.poll_idle_unload(force=True) == "unloaded"
    assert closed == [session]


def test_headroom_rejects_stale_unknown_or_insufficient_capacity():
    resource = {"available": True, "sample_age_seconds": 1, "vram_total_mb": 16384,
                "vram_available_mb": 8192}
    assert sharing_budget(resource, {}) == (int(16 * 1024**3 * 0.8), int(8 * 1024**3 - 16 * 1024**3 * 0.2))
    assert sharing_budget({**resource, "sample_age_seconds": 10}, {}) is None
    assert sharing_budget({**resource, "vram_available_mb": None}, {}) is None
    assert sharing_budget({**resource, "live_metrics": False}, {}) is None
    assert sharing_budget({**resource, "vram_available_mb": 1024}, {})[1] == 0


def test_shared_leases_account_for_concurrent_claims_and_release(tmp_path, monkeypatch):
    import local_ai_hub.gpu_monitor as monitor

    resource = {"available": True, "sample_age_seconds": 1, "vram_total_mb": 16384,
                "vram_available_mb": 8192}
    monkeypatch.setattr(monitor, "get_gpu_telemetry", lambda: resource)
    store = ExternalGpuReservationStore(tmp_path / "external-gpu-reservation")
    first = claim_shared_capacity(store, 4 * 1024**3, {}, "embedding")
    assert isinstance(first, tuple)
    assert claim_shared_capacity(store, 2 * 1024**3, {}, "reranker") is False
    with capacity_guard(store, *first) as lost:
        assert not lost.is_set()
    assert release_shared_capacity(store, *first) is True
    assert isinstance(claim_shared_capacity(store, 2 * 1024**3, {}, "reranker"), tuple)


def test_unknown_weight_estimate_cannot_claim():
    assert estimate_weight_budget(None) is None
    assert claim_shared_capacity(None, None, {}, "embedding") is False


@pytest.mark.parametrize("valid", [True, False])
def test_embedding_capacity_uses_configured_trained_snapshot(tmp_path, monkeypatch, valid):
    from local_ai_hub import trained_models, gpu_sharing

    model = "Harfusha/local-ai-hub-bge-small-en-v1-5-code"
    revision, digest = "a" * 40, "b" * 64
    (tmp_path / "model.safetensors").write_bytes(b"weights")
    calls = []

    def resolve(name, rev, sha, *, allow_download):
        calls.append((name, rev, sha, allow_download))
        if not valid:
            raise ValueError("unverified snapshot")
        return tmp_path

    monkeypatch.setattr(priority, "opencode_has_priority", lambda: True)
    monkeypatch.setattr(trained_models, "resolve_runtime_trained_model", resolve)
    monkeypatch.setattr(gpu_sharing, "cached_snapshot", lambda name: None)
    estimates = []
    monkeypatch.setattr(gpu_sharing, "claim_shared_capacity",
                        lambda store, size, cfg, kind: estimates.append(size) or False)
    encoder = EmbeddingModel.__new__(EmbeddingModel)
    encoder.backend, encoder.model_name = "auto", model
    encoder.config = {"models": {"embedding_revision": revision, "embedding_sha256": digest}}
    assert encoder._claim_embedding_gpu() is False
    assert calls == [(model, revision, digest, False)]
    assert estimates == ([estimate_weight_budget(7)] if valid else [])


def test_embedding_and_reranker_use_releasable_shared_leases(tmp_path, monkeypatch):
    import local_ai_hub.gpu_monitor as monitor
    import local_ai_hub.gpu_sharing as sharing

    monkeypatch.setattr(priority, "opencode_has_priority", lambda: True)
    monkeypatch.setattr(monitor, "get_gpu_telemetry", lambda: {
        "available": True, "sample_age_seconds": 1, "vram_total_mb": 16384, "vram_available_mb": 8192})
    monkeypatch.setattr(sharing, "ollama_weight_bytes", lambda *_: 128 * 1024**2)
    store = ExternalGpuReservationStore(tmp_path / "external-gpu-reservation")
    embedding = EmbeddingModel.__new__(EmbeddingModel)
    embedding._gpu_reservation_store = store
    embedding._execution_local = __import__("threading").local()
    embedding.backend, embedding.model_name = "ollama", "example:latest"
    embedding._ollama_model_name, embedding.ollama_url, embedding.config = "example:latest", "http://localhost:11434", {}
    reranker = Reranker.__new__(Reranker)
    reranker._gpu_reservation_store, reranker.config = store, {}
    reranker.active_backend, reranker._model = None, None
    (tmp_path / "model.safetensors").write_bytes(b"weights")
    reranker._local_snapshot_for_model = lambda: tmp_path
    first, second = embedding._claim_embedding_gpu(), reranker._claim_gpu_reservation()
    assert isinstance(first, tuple) and isinstance(second, tuple)
    assert embedding._release_embedding_gpu(first)
    assert reranker._release_gpu_reservation(second)
    assert store.capacity_snapshot()["leases"] == []


def test_laya_capacity_keeps_opencode_headroom(tmp_path, monkeypatch):
    import local_ai_hub.scheduler as scheduler_module

    scheduler = AffinityScheduler.__new__(AffinityScheduler)
    scheduler.config = {}
    scheduler._external_gpu_store = ExternalGpuReservationStore(tmp_path / "external-gpu-reservation")
    scheduler._owned_internal_gpu_digest = lambda: None
    scheduler._resource_status = lambda: {"available": True, "sample_age_seconds": 1,
        "vram_total_mb": 16384, "vram_available_mb": 8192}
    monkeypatch.setattr(scheduler_module, "opencode_has_priority", lambda: True)
    denied = scheduler.acquire_gpu_capacity_lease("laya-runtime:test", 6 * 1024**3)
    assert denied["reason"] == "opencode_gpu_headroom"
    admitted = scheduler.acquire_gpu_capacity_lease("laya-runtime:test", 2 * 1024**3)
    assert admitted["state"] == "admitted" and admitted["opencode_shared"]
    assert scheduler.release_gpu_capacity_lease(admitted["lease_id"], admitted["owner"], admitted["generation"])


def test_laya_uses_cpu_while_opencode_has_priority(tmp_path, monkeypatch):
    import local_ai_hub.laya_runtime as runtime

    monkeypatch.setattr(runtime, "opencode_has_priority", lambda: True)
    devices = [candidate("cuda:0"), candidate("cpu", "cpu")]
    model = adapter(tmp_path, lambda path, *, device, expected_sha256: FakeAgent(device), devices=devices)
    model._load()
    assert model._selected_device.device == "cpu"


def test_laya_integrated_gpu_is_not_evicted_for_idle_opencode(tmp_path, monkeypatch):
    import local_ai_hub.laya_runtime as runtime

    monkeypatch.setattr(runtime, "opencode_has_priority", lambda: True)
    devices = [candidate("xpu:0", "igpu"), candidate("cpu", "cpu")]
    model = adapter(tmp_path, lambda path, *, device, expected_sha256: FakeAgent(device), devices=devices)
    session = model._load()
    try:
        assert model._selected_device.device == "xpu:0"
        assert model.gpu_session_should_yield() is False
    finally:
        assert model._close_with_capacity(session)
