from contextlib import contextmanager
import threading
from types import SimpleNamespace

import pytest

from local_ai_hub import embeddings, model_lifecycle, owned_model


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
