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


def test_embedding_admission_occurs_once_after_slot_acquisition(monkeypatch):
    import threading
    from contextlib import contextmanager, nullcontext
    from types import SimpleNamespace

    import local_ai_hub.embeddings as embeddings

    model = _embedding_model(_Cache(), provider="sentence-transformers")
    model._encoder_lock = threading.RLock()
    model._execution_local = threading.local()
    model._model = SimpleNamespace(prompts={}, encode=lambda *a, **kw: [[1.0, 2.0]])
    events = []

    @contextmanager
    def slot(*args, **kwargs):
        events.append("slot")
        yield

    model._cpu_gate = SimpleNamespace(slot=slot)
    monkeypatch.setattr(model, "_admit_embedding_batch", lambda *a, **kw: events.append("admit"))
    monkeypatch.setattr(model, "_embedding_input_tokens", lambda *a, **kw: 1)
    monkeypatch.setattr(embeddings, "auxiliary_call", lambda **kw: nullcontext())
    vectors, _ = embeddings.EmbeddingModel._encode_st_batch(model, ["text"], query=False, priority=1)
    assert vectors == [[1.0, 2.0]]
    assert events == ["slot", "admit"]


def test_missing_optional_embedding_prompt_does_not_block_configured_model():
    from types import SimpleNamespace

    model = _embedding_model(_Cache(), provider="sentence-transformers")
    model._model = SimpleNamespace(prompts={"query": "Search: "}, default_prompt_name="missing")
    assert model._embedding_prompt(False) == ""
    assert model._embedding_prompt(True) == "Search: "
