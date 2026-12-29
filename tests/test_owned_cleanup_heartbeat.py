from contextlib import contextmanager
import threading
from types import SimpleNamespace

import pytest

from local_ai_hub import embeddings, gpu_sharing, model_lifecycle, owned_model, reranker


def test_reranker_keeps_guard_until_exact_worker_drains(monkeypatch):
    entered, exited, drained, released = (threading.Event() for _ in range(4))
    calls = []

    @contextmanager
    def guard(store, token, generation):
        calls.append((store, token, generation))
        entered.set()
        try:
            yield threading.Event()
        finally:
            exited.set()

    instance = reranker.Reranker.__new__(reranker.Reranker)
    instance._gpu_reservation_store = object()
    monkeypatch.setattr(gpu_sharing, "capacity_guard", guard)
    monkeypatch.setattr(instance, "_release_gpu_reservation", lambda reservation: released.set())
    instance._retain_gpu_until_drained(("token", "generation"), drained)
    assert entered.wait(2)
    assert not released.is_set() and not exited.is_set()
    drained.set()
    assert released.wait(2) and exited.wait(2)
    assert calls == [(instance._gpu_reservation_store, "token", "generation")]


def test_reranker_drain_releases_exclusive_reservation(tmp_path, monkeypatch):
    from local_ai_hub.external_gpu_reservation import ExternalGpuReservationStore

    store = ExternalGpuReservationStore(tmp_path / "reservation", ttl_seconds=30)
    instance = reranker.Reranker.__new__(reranker.Reranker)
    instance._gpu_reservation_store = store
    digest = "a" * 64
    generation = store.reserve(digest, owner="reranker:fixture", owner_vram_budget_bytes=2 * 1024**3)["generation"]
    assert store.renew(digest, generation, state="active")
    drained, finished = threading.Event(), threading.Event()
    release = instance._release_gpu_reservation
    outcomes = []

    def observe_release(reservation):
        outcomes.append((reservation, release(reservation)))
        finished.set()
        return outcomes[-1][1]

    monkeypatch.setattr(instance, "_release_gpu_reservation", observe_release)
    instance._retain_gpu_until_drained((digest, generation), drained)
    try:
        assert store.read()["state"] == "active"
        assert not finished.is_set()
    finally:
        drained.set()
    assert finished.wait(4)
    assert outcomes == [((digest, generation), True)]
    assert store.read() is None


def test_unconfirmed_process_tree_keeps_cleanup_event_unset(monkeypatch):
    process = owned_model._ModelProcess.__new__(owned_model._ModelProcess)
    process._close_lock = threading.Lock()
    process._closed = False
    process.process = SimpleNamespace(pid=123, wait=lambda **kw: 0)
    process.closed_event = threading.Event()
    monkeypatch.setattr(owned_model, "terminate_tree", lambda *a, **kw: False)
    with pytest.raises(RuntimeError, match="tree cleanup unconfirmed"):
        process.close()
    assert not process.closed_event.is_set()
    assert not getattr(process, "_tree_drained", False)


def test_failed_cuda_factory_retains_registered_owner_until_release():
    class Owner:
        pass

    class Worker:
        closed = False

        def close(self):
            self.closed = True

    owner, worker = Owner(), Worker()

    def factory():
        raise owned_model.ModelLoadCleanupUnconfirmed(worker)

    with pytest.raises(owned_model.ModelLoadCleanupUnconfirmed):
        model_lifecycle.load_model(owner, uses_cuda=True, factory=factory)
    assert model_lifecycle.is_cuda_model_registered(owner)
    assert model_lifecycle.release_model(owner, used_cuda=True)
    assert worker.closed
    assert not model_lifecycle.is_cuda_model_registered(owner)


def test_e5_mismatch_preserves_worker_when_close_fails():
    class Worker:
        cuda_precision_contract = "wrong"
        cuda_device = "cuda:0"

        def close(self):
            raise RuntimeError("tree still alive")

    owner = embeddings.EmbeddingModel.__new__(embeddings.EmbeddingModel)
    worker = Worker()
    with pytest.raises(owned_model.ModelLoadCleanupUnconfirmed) as error:
        owner._finish_owned_embedding(worker, "expected", "cuda:0", object(), None)
    assert error.value.owner is worker


@pytest.mark.parametrize("already_cancelled", [False, True])
def test_rerank_cancel_preserves_completed_uncertainty(monkeypatch, already_cancelled):
    cancel = threading.Event()
    class Future:
        def add_done_callback(self, callback):
            callback(self)

        def result(self, timeout=None):
            cancel.set()
            return {"success": False, "outcome_unknown": True, "cleanup_unconfirmed": True}

        def cancel(self):
            return False

        def done(self):
            return True

    def submit(*args):
        if already_cancelled:
            cancel.set()
        return Future()

    monkeypatch.setattr(reranker, "_RERANKER_DEADLINE_EXECUTOR", SimpleNamespace(submit=submit))
    result = reranker._bounded_rerank(None, "query", ["doc"], {}, None, cancel)
    assert result["cancelled"]
    assert result["outcome_unknown"] and result["cleanup_unconfirmed"]
    assert not result["terminal"]
