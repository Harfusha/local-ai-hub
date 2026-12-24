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


def test_exact_e5_contract_uses_query_passage_prefix_and_separates_old_space(monkeypatch):
    from types import SimpleNamespace

    name = "intfloat/multilingual-e5-small"
    revision = "614241f622f53c4eeff9890bdc4f31cfecc418b3"
    for backend in ("sentence-transformers", "openvino"):
        model = _embedding_model(_Cache(), provider=backend, model_name=name, dimension=384)
        model.config["models"]["embedding_revision"] = revision
        model._record_model_provenance(model._active_cache_identity, revision=revision)
        model._model = SimpleNamespace(prompts={"query": "query: ", "passage": "passage: "},
                                       default_prompt_name="query")
        assert model._embedding_prompt(True) == "query: "
        assert model._embedding_prompt(False) == "passage: "
        space = model.embedding_space_id(dimension=384)
        key = model._embedding_cache_key(model._active_cache_identity, True, "text", dimension=384)
        with monkeypatch.context() as legacy:
            legacy.setattr(model, "_embedding_input_protocol", lambda _identity: None)
            assert model.embedding_space_id(dimension=384) != space
            assert model._embedding_cache_key(model._active_cache_identity, True, "text", dimension=384) != key
        # An unknown revision retains legacy metadata semantics; never silently
        # treat any similarly named or unpinned model as this exact contract.
        model.config["models"]["embedding_revision"] = "0" * 40
        assert model._embedding_prompt(False) == "query: "


def test_e5_static_npu_uses_only_one_prompt_and_raw_input():
    from types import SimpleNamespace
    import pytest
    import torch

    name = "intfloat/multilingual-e5-small"
    revision = "614241f622f53c4eeff9890bdc4f31cfecc418b3"
    model = _embedding_model(_Cache(), provider="openvino", model_name=name, dimension=384)
    model.config["models"]["embedding_revision"] = revision
    model._record_model_provenance(model._active_cache_identity, revision=revision)
    seen = []

    class Static:
        max_seq_length = 4
        prompts = {"query": "query: "}
        default_prompt_name = "query"

        def __getitem__(self, _):
            return SimpleNamespace(tokenizer=SimpleNamespace(pad_token_id=0))

        def preprocess(self, texts, prompt):
            seen.append((texts, prompt))
            return {"input_ids": torch.tensor([[1, 2]]), "attention_mask": torch.tensor([[1, 1]])}

        def __call__(self, features):
            assert features["attention_mask"].tolist() == [[1, 1, 0, 0]]
            return {"sentence_embedding": torch.tensor([[3., 4.]])}

    model._model = Static()
    for query in (True, False):
        result = model._encode_static_npu_batch(model._model, ["text"], prompts=model._model.prompts,
                                               query=query, prompt_override=model._embedding_prompt(query))
        assert result.tolist()[0] == pytest.approx([0.6, 0.8])
    assert seen == [(["text"], "query: "), (["text"], "passage: ")]


def test_e5_torch_dispatch_passes_raw_text_and_explicit_prompt(monkeypatch):
    import threading
    from contextlib import nullcontext
    from types import SimpleNamespace
    import local_ai_hub.embeddings as embeddings

    name = "intfloat/multilingual-e5-small"
    revision = "614241f622f53c4eeff9890bdc4f31cfecc418b3"
    model = _embedding_model(_Cache(), provider="sentence-transformers", model_name=name, dimension=384)
    model.config["models"]["embedding_revision"] = revision
    model._record_model_provenance(model._active_cache_identity, revision=revision)
    model._encoder_lock = threading.RLock()
    model._execution_local = threading.local()
    seen = []

    def encode(texts, **kwargs):
        seen.append((texts, kwargs["prompt"], kwargs["normalize_embeddings"]))
        return [[1.0, 0.0]]

    model._model = SimpleNamespace(prompts={"query": "query: "}, default_prompt_name="query", encode=encode)
    model._cpu_gate = SimpleNamespace(slot=lambda *_a, **_kw: nullcontext())
    monkeypatch.setattr(model, "_admit_embedding_batch", lambda *_a, **_kw: {})
    monkeypatch.setattr(model, "_embedding_input_tokens", lambda *_a, **_kw: 8)
    monkeypatch.setattr(embeddings, "auxiliary_call", lambda **_kw: nullcontext())
    for query in (True, False):
        vectors, _ = embeddings.EmbeddingModel._encode_st_batch(model, ["text"], query=query, priority=1)
        assert vectors == [[1.0, 0.0]]
    assert seen == [(["text"], "query: ", True), (["text"], "passage: ", True)]


def test_exact_e5_contract_rejects_observed_wrong_revision():
    import pytest

    name = "intfloat/multilingual-e5-small"
    model = _embedding_model(_Cache(), provider="openvino", model_name=name, dimension=384)
    model.config["models"]["embedding_revision"] = "614241f622f53c4eeff9890bdc4f31cfecc418b3"
    model._record_model_provenance(model._active_cache_identity, revision="0" * 40)
    with pytest.raises(RuntimeError, match="checkpoint revision mismatch"):
        model._embedding_prompt(True)
    with pytest.raises(RuntimeError, match="checkpoint revision mismatch"):
        model.embedding_space_id(dimension=384)


def test_owned_e5_exact_tokenizer_admits_valid_inputs_and_rejects_overlength(monkeypatch):
    import pytest
    import local_ai_hub.embeddings as module
    from local_ai_hub.auxiliary_execution import AuxiliaryAdmissionError
    from local_ai_hub.owned_model import OwnedNLPModel

    name = "intfloat/multilingual-e5-small"
    revision = "614241f622f53c4eeff9890bdc4f31cfecc418b3"
    model = _embedding_model(_Cache(), provider="sentence-transformers", model_name=name, dimension=384)
    model.config["models"]["embedding_revision"] = revision
    model._record_model_provenance(model._active_cache_identity, revision=revision)
    model._model = OwnedNLPModel.__new__(OwnedNLPModel)
    model._model.max_seq_length = 512
    model.max_seq_length = 512
    observed = []

    class Tokenizer:
        def encode(self, text, *, text_pair=None, add_special_tokens=True, truncation=False):
            assert truncation is False and text_pair is None
            observed.append(text)
            return list(range(len(text.split()) + 2))

    monkeypatch.setattr(module, "_local_e5_tokenizer", lambda: Tokenizer(), raising=False)
    valid = "word " * 375
    assert model._embedding_input_tokens([valid], False) == 378
    assert model._embedding_input_tokens([valid], True) == 378
    assert observed == ["passage: " + valid, "query: " + valid]
    with pytest.raises(AuxiliaryAdmissionError):
        model._embedding_input_tokens(["word " * 512], False)
    # Missing exact local tokenizer reverts to the conservative byte guard, not
    # an optimistic count or permission bypass.
    def missing():
        raise FileNotFoundError("missing synthetic tokenizer")
    monkeypatch.setattr(module, "_local_e5_tokenizer", missing)
    with pytest.raises(AuxiliaryAdmissionError):
        model._embedding_input_tokens([valid], True)
