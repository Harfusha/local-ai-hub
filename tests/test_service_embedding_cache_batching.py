from __future__ import annotations

import hashlib
from contextlib import closing
from pathlib import Path
from time import time
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest

from local_ai_hub.cache import SQLiteCache, TieredCache
from local_ai_hub.embeddings import EmbeddingModel
from local_ai_hub.services import LocalAIServices


_ROUTE_DIGEST = "a" * 64


@pytest.fixture(autouse=True)
def _qualified_embedding_route_for_cache_tests(monkeypatch):
    def route(config, *, operation, language=None):
        models = config.get("models", {})
        if (
            operation not in {"query", "document"}
            or language != "en"
            or models.get("embedding_backend") != "sentence-transformers"
            or models.get("embedding_digest") != _ROUTE_DIGEST
        ):
            return None
        return {
            "operation": operation,
            "language": language,
            "model": models["embedding"],
            "backend": models["embedding_backend"],
            "device": models["embedding_device"],
            "model_digest": models["embedding_digest"],
        }

    monkeypatch.setattr(
        "local_ai_hub.model_capability_matrix.current_embedding_retrieval_route", route
    )


class DummyRuntime:
    def request(self, path: str, payload: dict[str, Any]) -> dict[str, Any]:
        inputs = payload.get("input", [])
        return {
            "success": True,
            "embeddings": [
                [byte / 255.0 for byte in hashlib.blake2s(t.encode(), digest_size=16).digest() * 8]
                for t in inputs
            ],
        }


class DummyScheduler:
    def submit(self, model: str, *, source: str, execute: Any, priority: int = 3, background: bool = False, wait_timeout: float | None = None) -> Any:
        return execute()


@pytest.fixture
def test_services(tmp_path: Path) -> LocalAIServices:
    db_path = tmp_path / "embedding_cache_test.sqlite3"
    l2 = SQLiteCache(db_path, namespace="test_embeddings")
    tiered_cache = TieredCache(l2, l1_entries=256)

    config = {
        "models": {
            "embedding_backend": "ollama",
            "embedding": "qwen3-embedding:0.6b",
        },
        "rag": {
            "embedding_batch_size": 32,
        },
        "cache": {
            "embeddings": True,
        },
    }

    services = LocalAIServices.__new__(LocalAIServices)
    services.config = config
    services.embedding_cache = tiered_cache
    services.embedding_cache_enabled = True
    services.scheduler = DummyScheduler()
    services.runtime = DummyRuntime()
    return services


def _activate_model(
    service: LocalAIServices, state_dir: Path, model_name: str, *, value: float = 1.0,
) -> EmbeddingModel:
    service.config = {
        **service.config,
        "server": {"state_dir": str(state_dir)},
        "models": {
            "embedding_backend": "sentence-transformers",
            "embedding": model_name,
            "embedding_dimension": 2,
            "embedding_device": "cpu",
            "embedding_digest": _ROUTE_DIGEST,
        },
    }
    model = EmbeddingModel(service.config)
    model._model = object()
    model.active_backend = "sentence-transformers"
    model.active_device = "cpu"
    model._snapshot_pin = SimpleNamespace(digest=_ROUTE_DIGEST)
    identity = f"sentence-transformers:cpu:{model_name}"
    model._active_cache_identity = identity
    model._record_model_provenance(
        identity, model=model._model, revision="a" * 40, digest=_ROUTE_DIGEST
    )

    def encode(texts, *, query, priority):
        vector = [0.0, value] if query else [value, 0.0]
        return [vector for _ in texts], "sentence-transformers"

    model._encode_st_batch = encode
    service.embeddings = model
    return model


def _qualified_embed(service: LocalAIServices, texts, *, query=False):
    return service.embed(
        texts, query=query, language="en",
        _embedding_operation="query" if query else "document",
    )


def test_batch_embed_64_items_reuses_qualified_embedding_cache(
    test_services: LocalAIServices, tmp_path: Path,
):
    model = _activate_model(test_services, tmp_path, "qualified-batch-model")
    encode_spy = MagicMock(side_effect=model._encode_st_batch)
    model._encode_st_batch = encode_spy

    texts = [f"Text item number {i} for embedding batch" for i in range(64)]

    res1 = _qualified_embed(test_services, texts)
    assert res1["success"] is True
    assert len(res1["embeddings"]) == 64
    assert all(len(vector) == 2 for vector in res1["embeddings"])
    assert res1["cache_hits"] == 0
    assert [len(call.args[0]) for call in encode_spy.call_args_list] == [32, 32]

    res2 = _qualified_embed(test_services, texts)
    assert res2["success"] is True
    assert len(res2["embeddings"]) == 64
    assert res2["embeddings"] == res1["embeddings"]
    assert res2["cache_hits"] == 64
    assert encode_spy.call_count == 2


def test_existing_qualified_cache_is_reused_and_order_preserved(
    test_services: LocalAIServices, tmp_path: Path,
):
    model = _activate_model(test_services, tmp_path, "qualified-order-model")
    cache = model.cache
    encode_spy = MagicMock(side_effect=model._encode_st_batch)
    model._encode_st_batch = encode_spy

    known_vectors = {
        model._embedding_cache_key(model._active_cache_identity, False, f"item_{i}"): {
            "identity": model._active_cache_identity,
            "dimension": 2,
            "vector": [float(i + 2), 0.0],
        }
        for i in range(10)
    }
    cache.set_many(known_vectors)

    texts: list[str] = []
    for i in range(10):
        texts.append(f"item_{i}")
        texts.append(f"item_{i + 10}")

    res = _qualified_embed(test_services, texts)
    assert res["success"] is True
    expected = [
        [float(i // 2 + 2), 0.0] if i % 2 == 0 else [1.0, 0.0]
        for i in range(20)
    ]
    assert res["embeddings"] == expected
    assert res["cache_hits"] == 10
    assert encode_spy.call_count == 1
    assert len(encode_spy.call_args.args[0]) == 10


def test_duplicate_inputs_in_batch(test_services: LocalAIServices, tmp_path: Path):
    model = _activate_model(test_services, tmp_path, "duplicate-model")

    def encode_distinct(texts, *, query, priority):
        vectors = [
            [float(hashlib.sha256(text.encode()).digest()[0] + 1), 0.0]
            if not query else [0.0, float(hashlib.sha256(text.encode()).digest()[0] + 1)]
            for text in texts
        ]
        return vectors, "sentence-transformers"

    model._encode_st_batch = encode_distinct
    texts = ["apple", "banana", "apple", "cherry", "banana", "apple", "date"]

    res = _qualified_embed(test_services, texts)
    assert res["success"] is True
    assert len(res["embeddings"]) == 7

    assert res["embeddings"][0] == res["embeddings"][2] == res["embeddings"][5]
    assert res["embeddings"][1] == res["embeddings"][4]
    assert res["embeddings"][0] != res["embeddings"][1]
    assert res["embeddings"][3] != res["embeddings"][6]


def test_query_and_document_requests_reach_the_provenance_aware_embedding_model(test_services: LocalAIServices):
    test_services.config["models"]["embedding_backend"] = "sentence-transformers"
    test_services.embeddings = MagicMock()
    test_services.embeddings.encode.return_value = {"success": True, "embeddings": [[1.0]]}
    test_services.embedding_cache.get_many = MagicMock()
    test_services.embedding_cache.set_many = MagicMock()

    for query in (False, True):
        test_services.embed(["test"], query=query)
    assert [call.kwargs["query"] for call in test_services.embeddings.encode.call_args_list] == [False, True]
    test_services.embedding_cache.get_many.assert_not_called()
    test_services.embedding_cache.set_many.assert_not_called()


def test_query_flag_and_model_separation(test_services: LocalAIServices, tmp_path: Path):
    text = "Machine learning representations"
    _activate_model(test_services, tmp_path, "first-model")
    for query, vector in [(False, [1.0, 0.0]), (True, [0.0, 1.0])]:
        first = _qualified_embed(test_services, [text], query=query)
        assert first["embeddings"] == [vector] and first["cache_hits"] == 0
        repeated = _qualified_embed(test_services, [text], query=query)
        assert repeated["embeddings"] == [vector] and repeated["cache_hits"] == 1

    _activate_model(test_services, tmp_path, "other-model", value=2.0)
    other = _qualified_embed(test_services, [text])
    assert other["embeddings"] == [[2.0, 0.0]] and other["cache_hits"] == 0


def test_corrupted_l2_entry_self_heals_as_miss(test_services: LocalAIServices, tmp_path: Path):
    model = _activate_model(test_services, tmp_path, "test-model")
    cache = model.cache.l2
    text = "Corrupt entry test text"
    identity = model._active_cache_identity
    key = model._embedding_cache_key(identity, False, text)
    now = time()

    with cache._lock, closing(cache._connect()) as con:
        con.execute(
            "INSERT INTO cache_entries(namespace, cache_key, value_json, created_at, accessed_at, hits) VALUES(?,?,?,?,?,0)",
            (cache.namespace, key, "MALFORMED_NON_JSON_DATA", now, now),
        )
        con.commit()

    res = _qualified_embed(test_services, [text])
    assert res["success"] is True
    assert res["embeddings"] == [[1.0, 0.0]] and res["cache_hits"] == 0
    assert cache.get(key) == {"identity": identity, "dimension": 2, "vector": [1.0, 0.0]}


def test_unqualified_ollama_embedding_is_rejected_without_runtime_or_cache_use(
    test_services: LocalAIServices,
):
    cache = test_services.embedding_cache
    assert isinstance(cache, TieredCache)
    get_many_spy = MagicMock(side_effect=cache.get_many)
    set_many_spy = MagicMock(side_effect=cache.set_many)
    cache.get_many = get_many_spy
    cache.set_many = set_many_spy
    runtime_request = MagicMock(wraps=test_services.runtime.request)
    test_services.runtime.request = runtime_request

    result = test_services.embed(
        ["unqualified Ollama input"], language="en", _embedding_operation="document"
    )

    assert result["success"] is False
    assert result["error_code"] == "embedding_qualification_unavailable"
    assert result["request_not_sent"] is True
    assert runtime_request.call_count == 0
    assert get_many_spy.call_count == 0
    assert set_many_spy.call_count == 0
