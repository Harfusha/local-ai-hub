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
