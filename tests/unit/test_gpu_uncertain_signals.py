from contextlib import contextmanager
import threading
from types import SimpleNamespace

import pytest

from local_ai_hub.embeddings import EmbeddingModel
from local_ai_hub.reranker import Reranker


@pytest.mark.parametrize("kind", ["embedding", "reranking"])
@pytest.mark.parametrize("during", [False, True])
def test_gpu_lease_loss_distinguishes_unstarted_from_unknown(monkeypatch, kind, during):
    lost = threading.Event()
    if not during:
        lost.set()

    @contextmanager
    def guard(*_args):
        yield lost

    monkeypatch.setattr("local_ai_hub.gpu_sharing.capacity_guard", guard)
    calls = []

    def infer(*_args, **_kwargs):
        calls.append(True)
        lost.set()
        return {"success": True, **({"embeddings": [[1.0]]} if kind == "embedding" else {"results": [1.0]})}

    if kind == "embedding":
        monkeypatch.setattr("local_ai_hub.embeddings.uses_torch_cuda", lambda *_args: True)
        model = EmbeddingModel.__new__(EmbeddingModel)
        model.backend = "sentence-transformers"
        model.device = "cuda"
        model.active_backend = None
        model.active_device = "cuda"
        model.cache_enabled = False
        model._execution_local = threading.local()
        model._candidate_specs = lambda: [("sentence-transformers", "cuda")]
        model._claim_embedding_gpu = lambda: ("digest", "owner")
        model._gpu_reservation_store = object()
        model._release_embedding_gpu = lambda *_args: None
        model._encode_request_key = lambda *_args: "key"
        model.flight_group = SimpleNamespace(do=lambda _key, fn, **_kw: (fn(), False))
        model._encode_uncached = infer
        result = model._encode_owned_impl(["query"])
    else:
        model = Reranker.__new__(Reranker)
        model._execution_local = threading.local()
        model.enabled = True
        model.backend = "sentence-transformers"
        model._candidate_specs = lambda: [("sentence-transformers", "cuda")]
        model._model = None
        model._needs_gpu_admission = lambda: True
        model._claim_gpu_reservation = lambda: ("digest", "owner")
        model._gpu_reservation_store = object()
        model._release_gpu_reservation = lambda *_args: None
        model._rerank_without_admission = infer
        result = model._rerank_owned("query", ["doc"], allow_cpu_fallback=False)

    assert result["success"] is False
    assert result["error_code"] == "gpu_reservation_lost"
    assert calls == ([True] if during else [])
    if during:
        assert result["outcome_unknown"] is True
        assert result["retryable"] is False
        assert "embeddings" not in result
        assert not result.get("results")
    else:
        assert result["operation_not_started"] is True
        assert result["retryable"] is True
