import pytest

from local_ai_hub.rag_outcomes import unconfirmed_embedding_result


@pytest.mark.parametrize("result", [
    None,
    {},
    {"success": True, "outcome_unknown": True},
    {"success": False, "cleanup_unconfirmed": True, "retryable": True},
    {"success": True, "state": "running"},
    {"success": False, "in_progress": True},
    {"success": False, "_lah_partial_response": True},
    {"success": False, "timed_out": True, "retryable": True},
    {"success": False, "cancelled": True, "retryable": True},
])
def test_unconfirmed_embedding_cannot_be_published_or_retried(result):
    outcome = unconfirmed_embedding_result(result)
    assert outcome["success"] is False
    assert outcome["outcome_unknown"] is True
    assert outcome["terminal"] is True
    assert outcome["retryable"] is False


@pytest.mark.parametrize("result", [
    {"success": True, "embeddings": [[1.0]]},
    {"success": False, "operation_not_started": True, "retryable": True},
    {"success": False, "terminal": True, "retryable": False},
    {"success": False, "timed_out": True, "operation_not_started": True, "retryable": True},
])
def test_confirmed_results_keep_their_own_contract(result):
    assert unconfirmed_embedding_result(result) is None


@pytest.mark.parametrize("failure", ["timeout", "exception", "unknown", "none", "partial", "incomplete"])
def test_background_index_does_not_publish_or_retry_ambiguous_embeddings(tmp_path, monkeypatch, failure):
    from local_ai_hub.rag import RAGStore

    root = tmp_path / "project"
    root.mkdir()
    (root / "sample.py").write_text("def example(): return 42\\n", encoding="utf-8")
    calls = []

    class Backend:
        def embed(self, *args, **kwargs):
            calls.append(True)
            if failure == "timeout":
                raise TimeoutError()
            if failure == "exception":
                raise RuntimeError("private")
            if failure == "none":
                return None
            if failure == "partial":
                return {"success": True, "partial": True, "embeddings": [[1.0]]}
            if failure == "incomplete":
                return {"success": True, "complete": False, "embeddings": [[1.0]]}
            return {"success": True, "outcome_unknown": True, "retryable": True}

    store = RAGStore({"server": {"state_dir": str(tmp_path / "state")}}, Backend())
    monkeypatch.setattr(store, "_embedding_document_route", lambda language: ("und", {"model": "fixture"}))
    monkeypatch.setattr(store, "_document_vector_identity", lambda route: ("fixture",))
    monkeypatch.setattr(store, "_document_route_id", lambda route: "fixture")
    monkeypatch.setattr(store, "_embedding_safe_chunks", lambda chunks, route: chunks)
    monkeypatch.setattr(store, "_embedding_space_id", lambda *args: "fixture")
    result = store.index_paths_step(str(root), workspace="fixture", paths=["sample.py"])
    assert calls == [True]
    assert result["success"] is False
    if failure in ("partial", "incomplete"):
        assert result["error_code"] == "document_embedding_incomplete"
    else:
        assert result["outcome_unknown"] is True
    assert result["retryable"] is False
    assert not result.get("processed_paths")


@pytest.mark.parametrize("route_mode", ["loaded", "cold_bge", "cold_model", "cold_model_no_limit"])
@pytest.mark.parametrize("entrypoint", ["background", "synchronous"])
def test_index_splits_chunks_before_embedding(tmp_path, monkeypatch, route_mode, entrypoint):
    from local_ai_hub.auxiliary_execution import auxiliary_model_tokens
    from local_ai_hub.rag import RAGStore

    loaded_route_model = route_mode == "loaded"
    max_length = 96 if loaded_route_model else (None if route_mode == "cold_model_no_limit" else 512)
    route_model = {
        "loaded": "fixture-embedding-model",
        "cold_bge": "Harfusha/local-ai-hub-bge-small-en-v1-5-code",
        "cold_model": "fixture-cold-embedding-model",
        "cold_model_no_limit": "fixture-cold-model-without-limit",
    }[route_mode]

    class Tokenizer:
        def encode(self, text, *, text_pair=None, add_special_tokens=True, truncation=False):
            assert text_pair is None
            assert add_special_tokens is True
            assert truncation is False
            return list(range(len(text.encode("utf-8")) + 2))

        def __call__(self, texts, *, add_special_tokens=True, truncation=False, padding=False):
            assert add_special_tokens is True
            assert truncation is False
            assert padding is False
            return {"input_ids": [self.encode(text) for text in texts]}

    model_attributes = {"tokenizer": Tokenizer()}
    if max_length is not None:
        model_attributes["max_seq_length"] = max_length
    model = type("Model", (), model_attributes)()

    class EmbeddingRuntime:
        def __init__(self):
            self._model = model if loaded_route_model else None
            self._loaded_model_name = route_model if loaded_route_model else None
            self.model_name = route_model
            self.backend = "sentence-transformers"
            self.prepare_calls = 0

        def prepare_document_chunking(self):
            self.prepare_calls += 1
            self._model = model
            self._loaded_model_name = route_model
            return {"success": True, "loaded": True, "model": route_model,
                    "max_seq_length": max_length}

        @staticmethod
        def _embedding_prompt(query):
            assert query is False
            return "passage: "

    class Backend:
        def __init__(self):
            self.embeddings = EmbeddingRuntime()
            self.batches = []

        def embed(self, texts, **_kwargs):
            batch = list(texts)
            self.batches.append(batch)
            # A real cold embedding call loads its selected model before final
            # tokenizer admission. Mirror that lifecycle after pre-chunking.
            if route_mode == "cold_model":
                assert self.embeddings._model is model
            else:
                self.embeddings._model = model
                self.embeddings._loaded_model_name = route_model
            auxiliary_model_tokens(model, ["passage: " + text for text in batch], max_length=max_length)
            return {
                "success": True,
                "embedding_space_id": "fixture:space",
                "model": route_model,
                "backend": "fixture",
                "device": "cpu",
                "model_digest": "verified-fixture-v1",
                "embeddings": [[0.1, 0.2] for _ in batch],
            }

    root = tmp_path / "project"
    root.mkdir()
    source_text = " ".join(f"section-{index}-λ🙂" for index in range(240))
    (root / "long.txt").write_text(source_text, encoding="utf-8")
    backend = Backend()
    store = RAGStore(
        {
            "server": {"state_dir": str(tmp_path / "state")},
            "rag": {"extensions": [".txt"], "ignore_dirs": [], "chunk_chars": 4096,
                    "chunk_overlap_chars": 0, "dedup_near_duplicates": False},
        },
        backend,
    )
    route = {
        "language": "en", "model": route_model, "backend": "fixture",
        "device": "cpu", "model_digest": "verified-fixture-v1",
    }
    monkeypatch.setattr(store, "_embedding_retrieval_route", lambda *_a, **_kw: route)
    monkeypatch.setattr(store, "_embedding_space_id", lambda *_a, **_kw: "fixture:space")

    if entrypoint == "background":
        result = store.index_paths_step(
            str(root), workspace="chunk-boundary", paths=["long.txt"],
            document_languages={"long.txt": "en"},
        )
    else:
        result = store.index(
            str(root), workspace="chunk-boundary", document_languages={"long.txt": "en"},
        )

    if route_mode == "cold_model_no_limit":
        assert result["success"] is False, result
        assert result["error_code"] == "embedding_chunk_limit_unavailable"
        assert backend.batches == []
        return
    if route_mode == "cold_model":
        assert backend.embeddings.prepare_calls == 1, (result, backend.embeddings.prepare_calls)
    assert result["success"] is True, result
    embedded = [text for batch in backend.batches for text in batch]
    assert len(embedded) > 1
    assert "".join(embedded) == source_text
    assert all(
        len(model.tokenizer.encode("passage: " + text, truncation=False)) <= max_length
        for text in embedded
    )
    assert backend.embeddings.prepare_calls == (1 if route_mode == "cold_model" else 0)
