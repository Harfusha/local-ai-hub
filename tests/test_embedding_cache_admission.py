from test_embedding_cache import _Cache, _embedding_model


def test_cached_embedding_does_not_request_physical_admission(monkeypatch):
    import local_ai_hub.embeddings as embeddings
    from local_ai_hub.request_budget import ExecutionBudget

    model = _embedding_model(_Cache(), provider="sentence-transformers")
    model._admit_embedding_batch = lambda *_args, **_kwargs: {}
    first = model.encode(["cached text"])
    assert first["success"]

    model._model = object()
    monkeypatch.setattr(embeddings, "current_execution_budget", lambda: ExecutionBudget.from_request({}))
    monkeypatch.setattr(embeddings, "auxiliary_preflight", lambda *a, **kw: None)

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
    def count_tokens(*args, **kwargs):
        events.append("tokenize")
        return 17

    def admit(*args, **kwargs):
        events.append(("admit", kwargs["input_tokens"]))

    def charge(**kwargs):
        events.append(("charge", kwargs["input_tokens"]))
        return nullcontext()

    monkeypatch.setattr(model, "_admit_embedding_batch", admit)
    monkeypatch.setattr(model, "_embedding_input_tokens", count_tokens)
    monkeypatch.setattr(embeddings, "auxiliary_call", charge)
    vectors, _ = embeddings.EmbeddingModel._encode_st_batch(model, ["text"], query=False, priority=1)
    assert vectors == [[1.0, 2.0]]
    assert events == ["slot", "tokenize", ("admit", 17), ("charge", 17)]


def test_missing_optional_embedding_prompt_does_not_block_configured_model():
    from types import SimpleNamespace

    model = _embedding_model(_Cache(), provider="sentence-transformers")
    model._model = SimpleNamespace(prompts={"query": "Search: "}, default_prompt_name="missing")
    assert model._embedding_prompt(False) == ""
    assert model._embedding_prompt(True) == "Search: "

def test_embedding_admission_reuses_precomputed_token_count(monkeypatch):
    from types import SimpleNamespace
    import local_ai_hub.embeddings as embeddings

    model = _embedding_model(_Cache(), provider="sentence-transformers")
    model.active_backend = "sentence-transformers"
    model.active_device = "cpu"
    model._model = SimpleNamespace(max_seq_length=512)
    model.max_seq_length = 512
    monkeypatch.setattr(model, "_model_provenance", lambda identity: {"digest": "a" * 64})
    monkeypatch.setattr(model, "_embedding_input_tokens", lambda *a: (_ for _ in ()).throw(
        AssertionError("the handoff already counted these tokens")))
    calls = []

    def admit(*args, **kwargs):
        calls.append(kwargs["input_tokens"])
        return {"success": True, "qualification": {}}

    monkeypatch.setattr(embeddings, "admit_auxiliary", admit)
    model._admit_embedding_batch(["text"], query=False, input_tokens=17)
    assert calls == [17]
