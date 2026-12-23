from __future__ import annotations

import hashlib
import json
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
    def model_digest(self, model: str, *, force_refresh: bool = False) -> str:
        return "a" * 64

    def request(self, path: str, payload: dict[str, Any]) -> dict[str, Any]:
        inputs = payload.get("input", [])
        return {
            "success": True,
            "_lah_embedding_model_digest": "a" * 64,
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


@pytest.fixture
def local_services(tmp_path: Path) -> LocalAIServices:
    config = {
        "server": {"state_dir": str(tmp_path)},
        "models": {
            "embedding_backend": "sentence-transformers",
            "embedding": "test-model",
            "embedding_dimension": 128,
        },
        "cache": {"embeddings": True},
    }
    model = EmbeddingModel(config)
    model._model = type("LocalBackend", (), {"prompts": {}})()
    model.active_backend = "sentence-transformers"
    model.active_device = "cpu"
    model._active_cache_identity = "sentence-transformers:cpu:test-model"
    model._record_model_provenance(model._active_cache_identity, revision="a" * 40)
    model._active_embedding_dimension = 128

    def encode(texts, *, query=False, **_kwargs):
        value = 0.2 if query else 0.1
        if model._loaded_model_name != "test-model":
            value += 0.4
        return [[value] * 128 for _ in texts], "sentence-transformers"

    model._encode_st_batch = MagicMock(side_effect=encode)
    services = LocalAIServices.__new__(LocalAIServices)
    services.config = config
    services.embeddings = model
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
        "success": True, "_lah_embedding_model_digest": "a" * 64,
        "embeddings": [[0.123] * 128 for _ in payload["input"]],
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


def test_existing_mutable_tag_cache_is_ignored_and_order_preserved(test_services: LocalAIServices):
    cache = test_services.embedding_cache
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
    # Any outer cache hit lacks execution-bound identity for mutable Ollama tag.
    cache_get_many = MagicMock(side_effect=AssertionError("mutable tag cache was consulted"))
    cache_set_many = MagicMock(side_effect=AssertionError("mutable tag cache was published"))
    cache.get_many = cache_get_many
    cache.set_many = cache_set_many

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
        assert res["embeddings"][idx_known] != [float(i)] * 128
        assert len(res["embeddings"][idx_new]) == 128
        assert res["embeddings"][idx_new] != [float(i)] * 128
    cache_get_many.assert_not_called()
    cache_set_many.assert_not_called()


def test_duplicate_inputs_in_batch(test_services: LocalAIServices):
    texts = ["apple", "banana", "apple", "cherry", "banana", "apple", "date"]

    res = test_services.embed(texts)
    assert res["success"] is True
    assert len(res["embeddings"]) == 7

    assert res["embeddings"][0] == res["embeddings"][2] == res["embeddings"][5]
    assert res["embeddings"][1] == res["embeddings"][4]
    assert res["embeddings"][0] != res["embeddings"][1]
    assert res["embeddings"][3] != res["embeddings"][6]


def test_query_flag_and_model_separation(local_services: LocalAIServices):
    text = "Machine learning representations"
    model = local_services.embeddings
    doc = local_services.embed([text], query=False)
    query = local_services.embed([text], query=True)
    repeated = local_services.embed([text], query=False)
    assert doc["embeddings"] != query["embeddings"]
    assert repeated["embeddings"] == doc["embeddings"]
    assert repeated["computed"] == 0 and repeated["cache_hits"] == 1

    model.model_name = model._loaded_model_name = "other-model"
    model._active_cache_identity = "sentence-transformers:cpu:other-model"
    local_services.config["models"]["embedding"] = "other-model"
    other_model = local_services.embed([text], query=False)
    assert other_model["embeddings"] != doc["embeddings"]
    assert other_model["computed"] == 1 and other_model["cache_hits"] == 0
    assert model._encode_st_batch.call_count == 3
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


def test_corrupt_l2_entry_is_repaired_per_record(test_services: LocalAIServices):
    cache = test_services.embedding_cache
    good_key, corrupt_key = "good-cache-entry", "corrupt-cache-entry"
    cache.set_many({good_key: {"vector": [1.0, 2.0]}})

    with cache.l2._lock, closing(cache.l2._connect()) as con:
        con.execute(
            "INSERT INTO cache_entries(namespace, cache_key, value_json, created_at, accessed_at, hits) "
            "VALUES(?,?,?,?,?,0)",
            (cache.l2.namespace, corrupt_key, "MALFORMED_NON_JSON_DATA", 1234567.0, 1234567.0),
        )
        con.commit()

    cache.l1.clear()
    result = cache.get_many([corrupt_key, good_key])
    assert result == {good_key: {"vector": [1.0, 2.0]}}
    with cache.l2._lock, closing(cache.l2._connect()) as con:
        assert con.execute(
            "SELECT 1 FROM cache_entries WHERE namespace=? AND cache_key=?",
            (cache.l2.namespace, corrupt_key),
        ).fetchone() is None
        assert con.execute(
            "SELECT 1 FROM cache_entries WHERE namespace=? AND cache_key=?",
            (cache.l2.namespace, good_key),
        ).fetchone() is not None


def test_provenance_identity_prevents_reuse_across_models(test_services: LocalAIServices, tmp_path: Path):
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


def test_corrupted_embedding_vector_self_heals_as_miss(local_services: LocalAIServices):
    model = local_services.embeddings
    cache = model.cache
    text = "Corrupt entry test text"
    original = local_services.embed([text])
    assert original["success"] is True
    key = model._embedding_cache_key(model._active_cache_identity, False, text)
    cache.l1.clear()
    with cache.l2._lock, closing(cache.l2._connect()) as con:
        changed = con.execute(
            "UPDATE cache_entries SET value_json='MALFORMED_NON_JSON_DATA' WHERE namespace=? AND cache_key=?",
            (cache.l2.namespace, key),
        ).rowcount
        con.commit()
    assert changed == 1

    res = local_services.embed([text])
    assert res["success"] is True
    assert res["embeddings"] == original["embeddings"]
    assert res["computed"] == 1 and res["cache_hits"] == 0
    assert local_services.embed([text])["cache_hits"] == 1
    assert model._encode_st_batch.call_count == 2
    with closing(cache.l2._connect()) as con:
        repaired = con.execute(
            "SELECT value_json FROM cache_entries WHERE namespace=? AND cache_key=?",
            (cache.l2.namespace, key),
        ).fetchone()
    assert json.loads(repaired[0])["vector"] == res["embeddings"][0]
    assert cache.get(key) == {
        "identity": model._active_cache_identity,
        "dimension": len(res["embeddings"][0]),
        "vector": res["embeddings"][0],
    }
