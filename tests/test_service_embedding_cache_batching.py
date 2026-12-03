from __future__ import annotations

import hashlib
from contextlib import closing
from pathlib import Path
from time import time
from typing import Any
from unittest.mock import MagicMock

import pytest

from local_ai_hub import __version__
from local_ai_hub.cache import SQLiteCache, TieredCache, stable_hash
from local_ai_hub.embeddings import EmbeddingModel
from local_ai_hub.services import LocalAIServices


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
        },
    }
    model = EmbeddingModel(service.config)
    model._model = object()
    model.active_backend = "sentence-transformers"
    model.active_device = "cpu"
    identity = f"sentence-transformers:cpu:{model_name}"
    model._active_cache_identity = identity
    model._record_model_provenance(identity, revision="a" * 40)

    def encode(texts, *, query, priority):
        vector = [0.0, value] if query else [value, 0.0]
        return [vector for _ in texts], "sentence-transformers"

    model._encode_st_batch = encode
    service.embeddings = model
    return model


def test_batch_embed_64_items_does_not_reuse_mutable_ollama_tag_cache(test_services: LocalAIServices):
    cache = test_services.embedding_cache
    assert isinstance(cache, TieredCache)

    original_get_many = cache.get_many
    original_set_many = cache.set_many
    get_many_spy = MagicMock(side_effect=original_get_many)
    set_many_spy = MagicMock(side_effect=original_set_many)
    cache.get_many = get_many_spy
    cache.set_many = set_many_spy
    first_runtime = MagicMock(wraps=test_services.runtime.request)
    test_services.runtime.request = first_runtime

    texts = [f"Text item number {i} for embedding batch" for i in range(64)]

    res1 = test_services.embed(texts)
    assert res1["success"] is True
    assert len(res1["embeddings"]) == 64
    assert all(len(v) == 128 for v in res1["embeddings"])

    retargeted_runtime = MagicMock(side_effect=lambda _path, payload: {
        "success": True, "embeddings": [[0.123] * 128 for _ in payload["input"]],
    })
    test_services.runtime.request = retargeted_runtime
    res2 = test_services.embed(texts)
    assert res2["success"] is True
    assert len(res2["embeddings"]) == 64
    assert res2["embeddings"] != res1["embeddings"]
    assert all(vector == [0.123] * 128 for vector in res2["embeddings"])

    # A tag can be retargeted between requests; no stale cross-request vectors
    # may be read or published without execution-bound model identity.
    assert get_many_spy.call_count == 0
    assert set_many_spy.call_count == 0
    assert first_runtime.call_count == retargeted_runtime.call_count == 2
    assert all(len(call.args[1]["input"]) == 32 for call in first_runtime.call_args_list + retargeted_runtime.call_args_list)


def test_mutable_tag_cache_is_not_used_and_order_is_preserved(test_services: LocalAIServices):
    cache = test_services.embedding_cache
    get_many = MagicMock(wraps=cache.get_many)
    set_many = MagicMock(wraps=cache.set_many)
    cache.get_many = get_many
    cache.set_many = set_many
    backend = test_services.config["models"]["embedding_backend"]
    model = test_services.config["models"]["embedding"]

    known_vectors = {
        stable_hash({
            "kind": "embedding", "backend": backend, "model": model, "query": False,
            "text": f"item_{i}", "app_version": __version__,
        }): [float(i)] * 128
        for i in range(10)
    }
    cache.set_many(known_vectors)
    set_many.reset_mock()

    texts: list[str] = []
    for i in range(10):
        texts.append(f"item_{i}")
        texts.append(f"item_{i + 10}")

    res = test_services.embed(texts)
    assert res["success"] is True
    assert len(res["embeddings"]) == 20

    for i in range(10):
        idx_known = i * 2
        idx_new = i * 2 + 1
        expected = test_services.runtime.request("/api/embed", {"input": [f"item_{i}"]})["embeddings"][0]
        assert res["embeddings"][idx_known] == expected
        assert len(res["embeddings"][idx_new]) == 128
    # Ollama tags do not establish an immutable model identity, so the
    # cross-request embedding cache must not be consulted or populated.
    assert get_many.call_count == 0
    assert set_many.call_count == 0


def test_duplicate_inputs_in_batch(test_services: LocalAIServices):
    texts = ["apple", "banana", "apple", "cherry", "banana", "apple", "date"]

    res = test_services.embed(texts)
    assert res["success"] is True
    assert len(res["embeddings"]) == 7

    assert res["embeddings"][0] == res["embeddings"][2] == res["embeddings"][5]
    assert res["embeddings"][1] == res["embeddings"][4]
    assert res["embeddings"][0] != res["embeddings"][1]
    assert res["embeddings"][3] != res["embeddings"][6]


def test_mutable_tag_requests_recompute_without_cache(test_services: LocalAIServices):
    text = "Machine learning representations"
    backend = test_services.config["models"]["embedding_backend"]
    model = test_services.config["models"]["embedding"]

    cache = test_services.embedding_cache
    get_many = MagicMock(wraps=cache.get_many)
    set_many = MagicMock(wraps=cache.set_many)
    cache.get_many = get_many
    cache.set_many = set_many

    document = test_services.embed([text], query=False)
    query = test_services.embed([text], query=True)

    assert document["success"] is query["success"] is True
    assert document["embeddings"] == query["embeddings"]
    assert get_many.call_count == set_many.call_count == 0
    assert backend == "ollama" and model == "qwen3-embedding:0.6b"


def test_mutable_tag_does_not_read_or_repair_embedding_cache(test_services: LocalAIServices):
    cache = test_services.embedding_cache
    text = "Corrupt entry test text"
    get_many = MagicMock(wraps=cache.get_many)
    set_many = MagicMock(wraps=cache.set_many)
    cache.get_many = get_many
    cache.set_many = set_many

    res = test_services.embed([text])
    assert res["success"] is True
    assert len(res["embeddings"]) == 1
    assert len(res["embeddings"][0]) == 128
    assert get_many.call_count == set_many.call_count == 0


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
        first = test_services.embed([text], query=query)
        assert first["embeddings"] == [vector] and first["cache_hits"] == 0
        repeated = test_services.embed([text], query=query)
        assert repeated["embeddings"] == [vector] and repeated["cache_hits"] == 1

    _activate_model(test_services, tmp_path, "other-model", value=2.0)
    other = test_services.embed([text])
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

    res = test_services.embed([text])
    assert res["success"] is True
    assert res["embeddings"] == [[1.0, 0.0]] and res["cache_hits"] == 0
    assert cache.get(key) == {"identity": identity, "dimension": 2, "vector": [1.0, 0.0]}
