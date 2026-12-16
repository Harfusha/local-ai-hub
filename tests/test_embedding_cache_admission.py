from test_embedding_cache import _Cache, _embedding_model


def test_cached_embedding_does_not_request_physical_admission(monkeypatch):
    import local_ai_hub.embeddings as embeddings

    model = _embedding_model(_Cache(), provider="sentence-transformers")
    first = model.encode(["cached text"])
    assert first["success"]

    model._model = object()
    monkeypatch.setattr(embeddings, "current_execution_budget", lambda: object())
    monkeypatch.setattr(embeddings, "auxiliary_preflight", lambda *a, **kw: None)
    monkeypatch.setattr(embeddings, "installed_policy", lambda config: True)

    def unexpected_admission(*args, **kwargs):
        raise AssertionError("a cache hit must not request physical admission")

    monkeypatch.setattr(model, "_admit_embedding_batch", unexpected_admission)
    repeated = model.encode(["cached text"])
    assert repeated["embeddings"] == first["embeddings"]
    assert repeated["cache_hits"] == 1
    assert model.calls == 1
