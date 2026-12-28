"""Owned CUDA load deadlines must not strand verified drained workers."""
import threading
from contextlib import nullcontext
from types import SimpleNamespace

import pytest

from local_ai_hub import gpu_sharing, owned_model, reranker


@pytest.mark.parametrize("confirmed", [True, False])
def test_load_timeout_requires_verified_exit(monkeypatch, confirmed):
    closed = threading.Event()

    def request(*args, **kwargs):
        raise TimeoutError("load timed out")

    worker = SimpleNamespace(closed_event=closed, request=request,
                             close=closed.set if confirmed else lambda: None)
    monkeypatch.setattr(owned_model, "_ModelProcess", lambda *a, **kw: worker)
    model = owned_model.OwnedNLPModel.__new__(owned_model.OwnedNLPModel)
    model._spec, model._argv, model._env = {}, [], {}
    with pytest.raises(TimeoutError) as error:
        owned_model.OwnedNLPModel._start_worker(model)
    assert isinstance(error.value, owned_model.DrainedModelLoadTimeout) is confirmed


@pytest.mark.parametrize("confirmed", [True, False])
def test_rerank_timeout_preserves_result_and_releases_only_drained_load(monkeypatch, confirmed):
    r = reranker.Reranker({})
    r.enabled = True
    released = []
    monkeypatch.setattr(r, "_candidate_specs", lambda: [("torch", "cuda")])
    monkeypatch.setattr(r, "_needs_gpu_admission", lambda: True)
    monkeypatch.setattr(r, "_claim_gpu_reservation", lambda: ("token", "generation"))
    monkeypatch.setattr(r, "_release_gpu_reservation", released.append)
    monkeypatch.setattr(r, "_gpu_reservation_store", object(), raising=False)
    monkeypatch.setattr(gpu_sharing, "capacity_guard", lambda *a: nullcontext(threading.Event()))

    def timed_out(*args, **kwargs):
        r._execution_local.load_drained = confirmed
        return reranker._deadline_failure()

    monkeypatch.setattr(r, "_rerank_admitted", timed_out)
    assert r._rerank_owned("query", ["doc"]) == reranker._deadline_failure()
    assert released == ([("token", "generation")] if confirmed else [])
    assert not r._execution_local.load_drained

