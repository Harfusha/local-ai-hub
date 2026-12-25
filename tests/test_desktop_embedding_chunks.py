from types import SimpleNamespace

from local_ai_hub.rag_index import RAGIndexMixin


class _ByteTokenizer:
    def __init__(self):
        self.batch_calls = 0

    def encode(self, text, *, text_pair=None, add_special_tokens=True, truncation=False):
        assert text_pair is None
        assert add_special_tokens is True
        assert truncation is False
        return list(range(len(text.encode("utf-8")) + 2))

    def __call__(self, texts, *, add_special_tokens=True, truncation=False, padding=False):
        assert add_special_tokens is True
        assert truncation is False
        assert padding is False
        self.batch_calls += 1
        return {"input_ids": [self.encode(text) for text in texts]}


class _Owner(RAGIndexMixin):
    def __init__(self, embeddings):
        self.services = SimpleNamespace(embeddings=embeddings)


def _owner(*, model=None, model_name=None, prompt="passage: "):
    embeddings = SimpleNamespace(
        _model=model,
        _loaded_model_name=model_name,
        _embedding_prompt=lambda query: prompt,
    )
    return _Owner(embeddings)


def test_loaded_tokenizer_splits_dense_unicode_and_code_without_loss():
    model = SimpleNamespace(tokenizer=_ByteTokenizer(), max_seq_length=96)
    route = {"model": "Harfusha/local-ai-hub-bge-small-en-v1-5-code"}
    source = "def café(路径):\n    return 'λ🙂'\n" * 25
    original = [source]

    chunks = RAGIndexMixin._embedding_safe_chunks(
        _owner(model=model, model_name=route["model"]), original, route,
    )

    assert len(chunks) > 1
    assert "".join(chunks) == source
    assert all(len(("passage: " + chunk).encode("utf-8")) + 2 <= model.max_seq_length for chunk in chunks)
    assert chunks == RAGIndexMixin._embedding_safe_chunks(
        _owner(model=model, model_name=route["model"]), original, route,
    )


def test_short_loaded_input_remains_unchanged():
    model = SimpleNamespace(tokenizer=_ByteTokenizer(), max_seq_length=96)
    route = {"model": "Harfusha/local-ai-hub-bge-small-en-v1-5-code"}
    short = "def answer(): return 42"
    chunks = RAGIndexMixin._embedding_safe_chunks(
        _owner(model=model, model_name=route["model"]), [short], route,
    )

    assert chunks == [short]


def test_loaded_tokenizer_batch_validates_normal_chunks_once():
    tokenizer = _ByteTokenizer()
    model = SimpleNamespace(tokenizer=tokenizer, max_seq_length=96)
    route = {"model": "Harfusha/local-ai-hub-bge-small-en-v1-5-code"}
    chunks = ["short first chunk", "short second chunk"]

    result = RAGIndexMixin._embedding_safe_chunks(
        _owner(model=model, model_name=route["model"]), chunks, route,
    )

    assert result == chunks
    assert tokenizer.batch_calls == 1


def test_cold_bge_small_uses_utf8_headroom_and_preserves_code():
    route = {"model": "Harfusha/local-ai-hub-bge-small-en-v1-5-code"}
    source = "const 路径 = '🙂';\n" * 100
    chunks = RAGIndexMixin._embedding_safe_chunks(_owner(), [source], route)

    assert len(chunks) > 1
    assert "".join(chunks) == source
    assert all(len(chunk.encode("utf-8")) <= 480 for chunk in chunks)


def test_loaded_different_model_uses_cold_bound_for_bge_route():
    route = {"model": "Harfusha/local-ai-hub-bge-small-en-v1-5-code"}
    source = "x" * 1200
    other_model = SimpleNamespace(tokenizer=_ByteTokenizer(), max_seq_length=4096)
    chunks = RAGIndexMixin._embedding_safe_chunks(
        _owner(model=other_model, model_name="some/other-model"), [source], route,
    )

    assert len(chunks) > 1
    assert "".join(chunks) == source
    assert all(len(chunk.encode("utf-8")) <= 480 for chunk in chunks)


def test_configured_route_drops_standalone_ast_blank_chunks_only():
    route = {"model": "Harfusha/local-ai-hub-bge-small-en-v1-5-code"}
    first = "def first():\n    return 1\n"
    second = "def second():\n    return 2\n"

    chunks = RAGIndexMixin._embedding_safe_chunks(
        _owner(), [first, " \t\n\n", second], route,
    )

    assert chunks == [first, second]


def test_oversized_whitespace_splits_never_emit_blank_chunks():
    route = {"model": "Harfusha/local-ai-hub-bge-small-en-v1-5-code"}
    source = "A" * 450 + " " * 900 + "B" * 450

    chunks = RAGIndexMixin._embedding_safe_chunks(_owner(), [source], route)

    assert len(chunks) > 1
    assert all(chunk.strip() for chunk in chunks)
    assert "".join(chunks).replace(" ", "") == "A" * 450 + "B" * 450


def test_cold_unrelated_model_is_not_resplit():
    route = {"model": "some/other-model"}
    source = "x" * 2000

    assert RAGIndexMixin._embedding_safe_chunks(_owner(), [source], route) == [source]


def test_short_oversized_newline_chunk_splits_with_strict_progress():
    assert RAGIndexMixin._split_chunks_by_fit(["x\n"], lambda _part: False) == ["x", "\n"]


def test_exact_cold_e5_uses_tokenizer_only_same_passage_boundary_as_warm(monkeypatch):
    import local_ai_hub.rag_index as module
    tokenizer = _ByteTokenizer()
    route = {"model": "intfloat/multilingual-e5-small", "model_revision": "614241f622f53c4eeff9890bdc4f31cfecc418b3",
             "backend": "openvino", "device": "NPU"}
    source = "def configure_dispatch():\n" + "    # telemetry route marker status ...\n" * 90 + "    return 17 if current_revision == 3 else 0\n"
    monkeypatch.setattr(module, "_local_e5_tokenizer", lambda: tokenizer, raising=False)
    cold = RAGIndexMixin._embedding_safe_chunks(_owner(), [source], route)
    warm = RAGIndexMixin._embedding_safe_chunks(
        _owner(model=SimpleNamespace(tokenizer=tokenizer, max_seq_length=512), model_name=route["model"]),
        [source], route,
    )
    assert len(cold) > 1 and cold == warm
    assert "".join(cold) == source and "return 17 if current_revision == 3 else 0" in cold[-1]
    assert all(len(tokenizer.encode("passage: " + part)) <= 512 for part in cold)


def test_unpinned_e5_route_does_not_claim_verified_tokenizer_contract(monkeypatch):
    import local_ai_hub.rag_index as module
    def no_tokenizer():
        raise AssertionError("unpinned model must not use exact E5 contract")
    monkeypatch.setattr(module, "_local_e5_tokenizer", no_tokenizer, raising=False)
    route = {"model": "intfloat/multilingual-e5-small", "model_revision": "0" * 40, "backend": "openvino"}
    source = "x" * 2000
    assert RAGIndexMixin._embedding_safe_chunks(_owner(), [source], route) == [source]


def test_exact_cold_e5_missing_tokenizer_reports_not_ready_without_guessing(monkeypatch):
    import pytest
    import local_ai_hub.rag_index as module
    from local_ai_hub.rag_constants import EmbeddingChunkContractUnavailable

    def missing():
        raise FileNotFoundError("missing synthetic cache")

    monkeypatch.setattr(module, "_local_e5_tokenizer", missing)
    route = {"model": "intfloat/multilingual-e5-small", "model_revision": "614241f622f53c4eeff9890bdc4f31cfecc418b3",
             "backend": "openvino", "device": "NPU"}
    with pytest.raises(EmbeddingChunkContractUnavailable) as failure:
        RAGIndexMixin._embedding_safe_chunks(_owner(), ["x" * 2000], route)
    assert failure.value.result("synthetic")["error_code"] == "embedding_chunk_limit_unavailable"
    assert failure.value.result("synthetic")["request_not_sent"] is True


def test_exact_cold_e5_respects_operator_lower_limit(monkeypatch):
    import local_ai_hub.rag_index as module
    tokenizer = _ByteTokenizer()
    route = {"model": "intfloat/multilingual-e5-small", "model_revision": "614241f622f53c4eeff9890bdc4f31cfecc418b3",
             "backend": "openvino", "device": "NPU"}
    monkeypatch.setattr(module, "_local_e5_tokenizer", lambda: tokenizer)
    owner = _owner()
    owner.services.embeddings.max_seq_length = 128
    source = "code " * 100 + "answer = 17"
    chunks = RAGIndexMixin._embedding_safe_chunks(owner, [source], route)
    assert "".join(chunks) == source
    assert all(len(tokenizer.encode("passage: " + part)) <= 128 for part in chunks)


def test_exact_cold_e5_missing_tokenizer_stops_full_and_incremental_index(tmp_path, monkeypatch):
    import local_ai_hub.rag_index as module
    from local_ai_hub.rag import RAGStore

    def missing():
        raise FileNotFoundError("missing synthetic cache")
    def no_embed(*_args, **_kwargs):
        raise AssertionError("must not dispatch when tokenizer unavailable")

    monkeypatch.setattr(module, "_local_e5_tokenizer", missing)
    root = tmp_path / "repo"
    root.mkdir()
    (root / "example.py").write_text("def answer():\n    return 17\n", encoding="utf-8")
    config = {"server": {"state_dir": str(tmp_path / "state")},
              "models": {"embedding": "intfloat/multilingual-e5-small", "embedding_revision": "614241f622f53c4eeff9890bdc4f31cfecc418b3",
                         "embedding_backend": "openvino", "embedding_device": "NPU"}, "rag": {"extensions": [".py"]}}
    services = SimpleNamespace(embeddings=SimpleNamespace(_model=None), embed=no_embed)
    store = RAGStore(config, services=services)
    workspace = store.workspace_id(str(root))
    for result in (store.index(str(root), workspace=workspace, document_languages={"example.py": "en"}),
                   store.index_paths_step(str(root), workspace=workspace, paths=["example.py"], document_languages={"example.py": "en"})):
        assert result["success"] is False
        assert result["error_code"] == "embedding_chunk_limit_unavailable"
        assert result["request_not_sent"] is True
    assert not store.has_workspace_chunks(workspace=workspace)


def test_exact_e5_loaded_owned_worker_preserves_cold_tokenizer_chunks(monkeypatch):
    import local_ai_hub.rag_index as module
    from local_ai_hub.owned_model import OwnedNLPModel

    class WordTokenizer:
        def encode(self, text, **_kwargs):
            return list(range(len(text.split()) + 2))

    monkeypatch.setattr(module, "_local_e5_tokenizer", lambda: WordTokenizer())
    route = {"model": "intfloat/multilingual-e5-small", "model_revision": "614241f622f53c4eeff9890bdc4f31cfecc418b3",
             "backend": "sentence-transformers", "device": "cuda:0"}
    source = "word " * 750 + "answer = 17"
    cold = RAGIndexMixin._embedding_safe_chunks(_owner(), [source], route)
    owned = OwnedNLPModel.__new__(OwnedNLPModel)
    owned.max_seq_length = 512
    warm = RAGIndexMixin._embedding_safe_chunks(_owner(model=owned, model_name=route["model"]), [source], route)
    assert cold == warm and "".join(warm) == source and "answer = 17" in warm[-1]

def test_exact_cold_e5_direct_chunks_encode_once_and_keep_passage_prefix(monkeypatch):
    import local_ai_hub.rag_index as module
    class Counting(_ByteTokenizer):
        def __init__(self):
            super().__init__()
            self.calls = []
        def encode(self, text, **kwargs):
            self.calls.append(text)
            return super().encode(text, **kwargs)
    tokenizer = Counting()
    monkeypatch.setattr(module, "_local_e5_tokenizer", lambda: tokenizer)
    route = {"model": "intfloat/multilingual-e5-small", "model_revision": "614241f622f53c4eeff9890bdc4f31cfecc418b3",
             "backend": "openvino", "device": "NPU"}
    chunks = [f"source chunk {i}" for i in range(16)]
    assert RAGIndexMixin._embedding_safe_chunks(_owner(), chunks, route) == chunks
    assert tokenizer.calls == ["passage: " + chunk for chunk in chunks]
    assert tokenizer.batch_calls == 0


def test_exact_cold_e5_oversized_leaf_still_fails_and_blank_filter_unchanged(monkeypatch):
    import pytest
    import local_ai_hub.rag_index as module
    from local_ai_hub.rag_constants import EmbeddingChunkContractUnavailable
    tokenizer = _ByteTokenizer()
    monkeypatch.setattr(module, "_local_e5_tokenizer", lambda: tokenizer)
    route = {"model": "intfloat/multilingual-e5-small", "model_revision": "614241f622f53c4eeff9890bdc4f31cfecc418b3",
             "backend": "openvino", "device": "NPU"}
    owner = _owner()
    owner.services.embeddings.max_seq_length = 10
    assert RAGIndexMixin._embedding_safe_chunks(owner, ["  ", "\n"], route) == []
    with pytest.raises(EmbeddingChunkContractUnavailable) as failure:
        RAGIndexMixin._embedding_safe_chunks(owner, ["x"], route)
    assert failure.value.result("synthetic")["error_code"] == "embedding_chunk_limit_unavailable"
    assert failure.value.result("synthetic")["request_not_sent"] is True
    # The generic/BGE/loaded path retains its historical fallback.
    assert RAGIndexMixin._split_chunks_by_fit(["x\n"], lambda _part: False) == ["x", "\n"]
    assert RAGIndexMixin._split_chunks_by_fit(["x", "\n"], lambda part: part == "x", require_fit=True) == ["x", "\n"]
