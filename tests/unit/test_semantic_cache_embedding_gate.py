from __future__ import annotations

from contextlib import closing
import sqlite3

from local_ai_hub.semantic_cache import SemanticGenerationCache


class _ForbiddenEmbedder:
    model_name = "semantic-test-model"

    def __init__(self) -> None:
        self.calls = []

    def encode(self, *args, **kwargs):
        self.calls.append((args, kwargs))
        raise AssertionError("semantic-cache purpose has no qualified embedding route")


def test_semantic_cache_exact_l1_l2_and_paraphrase_miss_never_encode(tmp_path):
    config = {"server": {"state_dir": str(tmp_path)}, "semantic_cache": {"min_query_chars": 4}}
    embedder = _ForbiddenEmbedder()
    first = SemanticGenerationCache(config, embedder)
    first.set("scope", "exact reusable request", {"answer": "saved"})
    assert first.get_with_reason("scope", "exact reusable request") == (
        {"answer": "saved"}, 1.0, "exact_l1_hit",
    )

    reopened = SemanticGenerationCache(config, embedder)
    assert reopened.get_with_reason("scope", "exact reusable request") == (
        {"answer": "saved"}, 1.0, "exact_l2_hit",
    )
    assert reopened.get_with_reason("scope", "rephrased reusable request") == (
        None, 0.0, "semantic_embedding_qualification_unavailable",
    )
    assert embedder.calls == []


def test_exact_update_preserves_preexisting_semantic_vector_blob(tmp_path):
    config = {"server": {"state_dir": str(tmp_path)}}
    cache = SemanticGenerationCache(config, _ForbiddenEmbedder())
    cache.set("scope", "durable exact request", {"answer": "old"})
    with closing(sqlite3.connect(cache.path)) as con:
        con.execute(
            "UPDATE semantic_entries SET vector_blob=? WHERE scope_key=?",
            (sqlite3.Binary(b"prior-vector"), cache._scoped_key("scope")),
        )
        con.commit()

    cache.set("scope", "durable exact request", {"answer": "new"})

    with closing(sqlite3.connect(cache.path)) as con:
        blob, value = con.execute(
            "SELECT vector_blob,value_json FROM semantic_entries WHERE scope_key=?",
            (cache._scoped_key("scope"),),
        ).fetchone()
    assert blob == b"prior-vector"
    assert '"answer":"new"' in value
