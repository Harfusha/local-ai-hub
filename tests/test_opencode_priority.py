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


def test_idle_opencode_process_never_reserves_managed_capacity(monkeypatch):
    import psutil
    process = SimpleNamespace(info={"name": "opencode.exe"})
    scans = []
    monkeypatch.setattr(priority, "_checked_at", 0.0, raising=False)
    monkeypatch.setattr(psutil, "process_iter", lambda _: scans.append(True) or iter([process]))
    assert not priority.opencode_has_priority()
    assert not scans
    assert not priority.is_opencode_proxy("review")
    assert priority.is_opencode_proxy("proxy:opencode:fallback")


def test_unknown_external_process_state_is_not_permanent_managed_demand(monkeypatch):
    import psutil
    def fail(_):
        raise OSError("process enumeration unavailable")
    monkeypatch.setattr(priority, "_checked_at", 0.0, raising=False)
    monkeypatch.setattr(psutil, "process_iter", fail)
    assert not priority.opencode_has_priority()


def test_real_proxy_service_scope_releases_on_return_and_error(monkeypatch):
    from local_ai_hub import service_commands
    import psutil
    monkeypatch.setattr(priority, "_checked_at", 0.0, raising=False)
    monkeypatch.setattr(psutil, "process_iter", lambda _: iter([]))
    service = service_commands.ServiceCommandMixin()
    service.config = {}
    observed = []
    monkeypatch.setattr(service_commands, "reject_retired_tenancy_fields", lambda _: observed.append(priority.opencode_has_priority()))
    assert service.proxy_request("/api/chat", {"stream": True}, source="proxy:opencode")["success"] is False
    assert observed == [True] and not priority.opencode_has_priority()
    service.proxy_request("/api/chat", {"stream": True}, source="proxy:/api/chat")
    assert observed == [True, False] and not priority.opencode_has_priority()
    def fail(_):
        assert priority.opencode_has_priority()
        raise RuntimeError("synthetic proxy failure")
    monkeypatch.setattr(service_commands, "reject_retired_tenancy_fields", fail)
    with pytest.raises(RuntimeError, match="synthetic proxy failure"):
        service.proxy_request("/api/chat", {"stream": True}, source="proxy:opencode:fallback")
    assert not priority.opencode_has_priority()


def test_managed_queue_and_actual_completion_are_authoritative(tmp_path, monkeypatch):
    from tests.test_scheduler_execution_timing import _scheduler
    import psutil
    monkeypatch.setattr(priority, "_checked_at", 0.0, raising=False)
    monkeypatch.setattr(psutil, "process_iter", lambda _: iter([]))
    scheduler, _ = _scheduler(tmp_path, loaded=True)
    try:
        with scheduler._cond:
            job = scheduler.enqueue("model", source="proxy:opencode", execute=lambda: {"success": True}, background=False)
            assert not job.done.is_set() and priority.opencode_has_priority()
        assert job.done.wait(3) and not priority.opencode_has_priority()
    finally:
        scheduler.close()


def test_caller_timeout_does_not_clear_still_running_opencode_demand(tmp_path, monkeypatch):
    import threading
    from concurrent.futures import ThreadPoolExecutor
    from tests.test_scheduler_execution_timing import _scheduler
    from local_ai_hub.scheduler import SchedulerTimeoutError
    import psutil
    monkeypatch.setattr(priority, "_checked_at", 0.0, raising=False)
    monkeypatch.setattr(psutil, "process_iter", lambda _: iter([]))
    scheduler, _ = _scheduler(tmp_path, loaded=True)
    entered, release = threading.Event(), threading.Event()
    def execute():
        entered.set()
        assert release.wait(5)
        return {"success": True}
    try:
        with ThreadPoolExecutor(max_workers=1) as pool:
            result = pool.submit(scheduler.submit, "model", source="proxy:opencode", execute=execute, wait_timeout=0.8)
            try:
                assert entered.wait(2), (type(result.exception()).__name__, str(result.exception())) if result.done() else "not dispatched"
                with pytest.raises(SchedulerTimeoutError) as caught:
                    result.result(timeout=3)
                assert not caught.value.job.done.is_set()
                assert priority.opencode_has_priority()
            finally:
                release.set()
            assert caught.value.job.done.wait(3)
            assert not priority.opencode_has_priority()
    finally:
        release.set()
        scheduler.close()


def test_pending_cancellation_does_not_leave_opencode_priority(tmp_path, monkeypatch):
    import threading
    from concurrent.futures import ThreadPoolExecutor
    from tests.test_scheduler_execution_timing import _scheduler
    from local_ai_hub.scheduler import SchedulerCancelledError
    scheduler, _ = _scheduler(tmp_path, loaded=True)
    entered, release, cancelled = [threading.Event() for _ in range(3)]
    calls = []
    def occupied():
        entered.set()
        assert release.wait(5)
        return {"success": True}
    try:
        blocker = scheduler.enqueue("model", source="review", execute=occupied, background=False)
        assert entered.wait(2)
        with ThreadPoolExecutor(max_workers=1) as pool:
            result = pool.submit(scheduler.submit, "model", source="proxy:opencode", execute=lambda: calls.append(1) or {}, wait_timeout=3, cancel_event=cancelled)
            with scheduler._cond:
                assert scheduler._cond.wait_for(lambda: any(job.source == "proxy:opencode" for job in scheduler._pending), timeout=2)
                assert priority.opencode_has_priority()
            cancelled.set()
            with pytest.raises(SchedulerCancelledError) as caught:
                result.result(3)
            assert caught.value.job.done.is_set() and not calls
            assert not priority.opencode_has_priority() and not blocker.done.is_set()
    finally:
        cancelled.set()
        release.set()
        scheduler.close()


def test_overlapping_managed_demands_end_independently():
    import threading
    import weakref
    first, second = threading.Event(), threading.Event()
    priority.track_opencode_demand("proxy:opencode", first)
    priority.track_opencode_demand("proxy:opencode:fallback", second)
    assert priority.opencode_has_priority()
    first.set()
    assert priority.opencode_has_priority()
    reference = weakref.ref(second)
    del second
    assert reference() is None and not priority.opencode_has_priority()


def test_idle_ui_does_not_withhold_preprocessing_capacity(tmp_path, monkeypatch):
    import psutil
    process = SimpleNamespace(info={"name": "opencode.exe"})
    monkeypatch.setattr(priority, "_checked_at", 0.0, raising=False)
    monkeypatch.setattr(psutil, "process_iter", lambda _: iter([process]))
    scheduler = AffinityScheduler.__new__(AffinityScheduler)
    scheduler.config = {}
    scheduler._external_gpu_store = ExternalGpuReservationStore(tmp_path / "external-gpu-reservation")
    scheduler._owned_internal_gpu_digest = lambda: None
    scheduler._resource_status = lambda: {"available": True,"sample_age_seconds":1,
        "vram_total_mb": 16303, "vram_available_mb": 4459}
    requested = 3 * 1024**3
    admitted = scheduler.acquire_gpu_capacity_lease("preprocess-runtime:test", requested)
    assert admitted["state"] == "admitted" and not admitted["opencode_shared"]
    assert scheduler.release_gpu_capacity_lease(admitted["lease_id"], admitted["owner"], admitted["generation"])
    # The same fit must preserve real OpenCode request headroom.
    from local_ai_hub import service_commands
    service = service_commands.ServiceCommandMixin()
    service.config = {}
    observed = []
    monkeypatch.setattr(service_commands, "reject_retired_tenancy_fields", lambda _: observed.append(
        scheduler.acquire_gpu_capacity_lease("preprocess-runtime:test", requested)))
    service.proxy_request("/api/chat", {"stream": True}, source="proxy:opencode")
    assert observed[0]["state"] == "rejected" and observed[0]["reason"] == "opencode_gpu_headroom"
    assert observed[0]["fit_budget_bytes"] < requested
    assert scheduler._external_gpu_store.capacity_snapshot()["leases"] == []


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
    from local_ai_hub.scheduler import Job
    regular = Job(id=1, model="regular", source="review", background=False, priority=3, created_at=10, execute=lambda: {})
    proxy = Job(id=2, model="proxy", source="proxy:opencode", background=False, priority=3, created_at=10, execute=lambda: {})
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


@pytest.mark.parametrize("free_mib, both_fit", [(8192, True), (7500, False)])
def test_ordinary_pinned_cuda_auxiliaries_share_actual_measured_fit(tmp_path, monkeypatch, free_mib, both_fit):
    import time

    from local_ai_hub import trained_models, reranker_contracts, gpu_monitor

    monkeypatch.setattr(priority, "opencode_has_priority", lambda: False)
    monkeypatch.setattr(gpu_monitor, "get_gpu_telemetry", lambda **_kwargs: {
        "available": True, "timestamp": time.time(), "vram_total_mb": 16384, "vram_available_mb": free_mib})
    monkeypatch.setattr(trained_models, "local_trained_bge_weight_bytes", lambda: 133_462_128)
    monkeypatch.setattr(reranker_contracts, "local_bge_weight_bytes", lambda: 2_271_071_852)
    store = ExternalGpuReservationStore(tmp_path / "external-gpu-reservation")
    embedding = EmbeddingModel.__new__(EmbeddingModel)
    embedding._gpu_reservation_store = store
    embedding.backend, embedding.device = "auto", "cuda"
    embedding.model_name = "Harfusha/local-ai-hub-bge-small-en-v1-5-code"
    embedding.config = {"models": {"embedding_revision": trained_models.TRAINED_BGE_REVISION,
                                   "embedding_sha256": trained_models.TRAINED_BGE_WEIGHT_SHA256}}
    reranker = Reranker.__new__(Reranker)
    reranker._gpu_reservation_store = store
    reranker.backend, reranker.device = "auto", "cuda"
    reranker.model_name = reranker_contracts.BGE_RERANKER
    reranker.config = {"models": {"reranker": reranker_contracts.BGE_RERANKER,
                                  "reranker_revision": reranker_contracts.BGE_REVISION,
                                  "reranker_sha256": reranker_contracts.BGE_WEIGHT_SHA256}}
    monkeypatch.setattr(reranker, "_resident_cuda_storage", lambda: (0, None))

    first = embedding._claim_embedding_gpu()
    second = reranker._claim_gpu_reservation()
    assert isinstance(first, tuple) and first[0].startswith("capacity:")
    assert (isinstance(second, tuple) and second[0].startswith("capacity:")) if both_fit else second is False
    snapshot = store.capacity_snapshot()
    assert snapshot["reservation"] is None and len(snapshot["leases"]) == (2 if both_fit else 1)
    assert sum(lease["requested_bytes"] for lease in snapshot["leases"]) <= free_mib * 1024**2
    assert embedding._release_embedding_gpu(first)
    if both_fit:
        assert reranker._release_gpu_reservation(second)
    assert store.capacity_snapshot()["leases"] == []


def test_ordinary_shared_claim_cannot_join_foreign_exclusive_reservation(tmp_path, monkeypatch):
    import local_ai_hub.gpu_monitor as monitor
    import local_ai_hub.opencode_priority as opencode

    monkeypatch.setattr(opencode, "opencode_has_priority", lambda: False)
    monkeypatch.setattr(monitor, "get_gpu_telemetry", lambda **_kwargs: {
        "available": True, "sample_age_seconds": 0.1, "vram_total_mb": 16384, "vram_available_mb": 8192})
    store = ExternalGpuReservationStore(tmp_path / "external-gpu-reservation")
    record = store.reserve("a" * 64, owner="foreign:123:task", owner_vram_budget_bytes=16 * 1024**3)
    assert record is not None
    assert claim_shared_capacity(store, 1024**3, {}, "reranker", ordinary_cuda=True) is False
    assert store.read()["generation"] == record["generation"]
    assert store.capacity_snapshot()["leases"] == []
