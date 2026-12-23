from contextlib import closing
import sqlite3
import numpy as np
import pytest
from pathlib import Path
import local_ai_hub.semantic_cache as semantic_cache
from local_ai_hub.semantic_cache import SemanticGenerationCache

class _StubEmbeddings:
    def __init__(self, dim: int = 4):
        self.dim = dim
    def encode(self, texts, **kwargs):
        # Deterministic mock vectors
        return {
            "success": True,
            "embeddings": [[float(i + 1) for i in range(self.dim)] for _ in texts],
        }


def test_unavailable_optional_cache_does_not_block_requests(tmp_path, monkeypatch):
    def unavailable(self):
        raise sqlite3.OperationalError("disk full")

    monkeypatch.setattr(SemanticGenerationCache, "_init_db", unavailable)
    cache = SemanticGenerationCache({"server": {"state_dir": str(tmp_path)}}, _StubEmbeddings())
    assert not cache.is_enabled()
    assert cache.get_with_reason("project", "stored question")[2] == "semantic_cache_disabled"
    cache.set("project", "stored question", {"answer": "unused"})
    assert cache.stats()["storage_available"] is False
    assert cache.stats()["entries"] is None
    assert cache.stats()["storage_error"] == "OperationalError"
    with pytest.raises(RuntimeError, match="unavailable or disabled"):
        cache.clear()


def test_disabled_cache_does_not_open_storage(tmp_path):
    state = tmp_path / "absent"
    cache = SemanticGenerationCache(
        {"server": {"state_dir": str(state)}, "semantic_cache": {"enabled": False}}, _StubEmbeddings()
    )
    assert not state.exists()
    assert cache.stats()["entries"] is None


@pytest.mark.parametrize("vector", [[], [float("nan")] * 4, [float("inf")] * 4, [0.0] * 4, [1.0]])
def test_corrupt_blob_never_reuses_value_at_zero_threshold(tmp_path: Path, vector):
    cache = SemanticGenerationCache(
        {"server": {"state_dir": str(tmp_path)}, "semantic_cache": {"threshold": 0.0}},
        _StubEmbeddings(),
    )
    cache.set("scope", "stored original query", {"answer": "must not reuse"})
    with closing(sqlite3.connect(cache.path)) as con:
        con.execute("UPDATE semantic_entries SET vector_blob=?", (np.asarray(vector, dtype=np.float32).tobytes(),))
        con.commit()
    assert cache.get("scope", "different query text") == (None, 0.0)

def test_semantic_cache_exposes_only_canonical_class():
    assert not hasattr(semantic_cache, "SemanticCache")

def test_semantic_cache_stores_vector_as_blob(tmp_path: Path):
    db_path = tmp_path / "semantic.sqlite3"
    embeddings = _StubEmbeddings(dim=4)
    cache = SemanticGenerationCache({"server": {"state_dir": str(tmp_path)}}, embeddings)
    
    cache.set("test_scope", "sample search query", {"answer": 42})
    
    with closing(sqlite3.connect(cache.path)) as con:
        row = con.execute(
            "SELECT vector_blob FROM semantic_entries WHERE scope_key=?",
            (cache._scoped_key("test_scope"),),
        ).fetchone()
        assert row is not None
        blob = row[0]
        assert isinstance(blob, (bytes, memoryview))
        # 4 floats * 4 bytes = 16 bytes
        arr = np.frombuffer(blob, dtype=np.float32)
        assert len(arr) == 4
        assert np.allclose(arr, [1.0, 2.0, 3.0, 4.0])

def test_semantic_cache_get_reads_blob(tmp_path: Path):
    db_path = tmp_path / "semantic.sqlite3"
    embeddings = _StubEmbeddings(dim=4)
    cache = SemanticGenerationCache({"server": {"state_dir": str(tmp_path)}}, embeddings)
    
    cache.set("test_scope", "sample search query", {"answer": 42})
    value, score = cache.get("test_scope", "different search phrase")

    assert value == {"answer": 42}
    assert score > 0.99
    val, sim = cache.get("test_scope", "sample search query")
    assert val == {"answer": 42}
    assert sim >= 0.99


def test_semantic_cache_eviction_uses_embedding_scoped_namespace(tmp_path: Path):
    cache = SemanticGenerationCache(
        {"server": {"state_dir": str(tmp_path)}, "semantic_cache": {"max_entries": 1}},
        _StubEmbeddings(),
    )

    cache.set("scope", "first distinct query", {"answer": 1})
    cache.set("scope", "second distinct query", {"answer": 2})

    with closing(sqlite3.connect(cache.path)) as con:
        count = con.execute(
            "SELECT COUNT(*) FROM semantic_entries WHERE scope_key=?",
            (cache._scoped_key("scope"),),
        ).fetchone()[0]
    assert count == 1
    assert cache.get_with_reason("scope", "first distinct query")[2] == "semantic_hit"
    cache._recent.clear()
    assert cache.get("scope", "second distinct query") == ({"answer": 2}, 1.0)


def test_clear_matches_only_current_scope_and_embedding_space(tmp_path):
    encoder = _StubEmbeddings()
    cache = SemanticGenerationCache({"server": {"state_dir": str(tmp_path)}}, encoder)
    query = "same question"
    for model, scope in [("a", "project"), ("a", "project:child"), ("b", "project")]:
        encoder.model_name = model
        cache.set(scope, query, {"answer": model + scope})
    assert cache.clear("project") == 1
    assert cache.get("project", query) == (None, 0.0)
    encoder.model_name = "a"
    for scope in ("project", "project:child"):
        assert cache.get(scope, query) == ({"answer": "a" + scope}, 1.0)
    assert cache.clear() == 2
    assert cache.get("project", query) == (None, 0.0)


def test_approximate_match_cannot_seed_another_scopes_exact_hit(tmp_path):
    cache = SemanticGenerationCache({"server": {"state_dir": str(tmp_path)}}, _StubEmbeddings())
    cache.set("project:default", "stored question", {"answer": "private"})
    assert cache.get_with_reason("project:default", "another question")[2] == "semantic_hit"
    assert cache.get("project", "another question") == (None, 0.0)


@pytest.mark.parametrize("promote", [False, True])
def test_recent_hit_respects_original_persistent_expiry(tmp_path, monkeypatch, promote):
    from types import SimpleNamespace
    from local_ai_hub import cache as cache_module

    cache = SemanticGenerationCache(
        {"server": {"state_dir": str(tmp_path)}, "semantic_cache": {"ttl_seconds": 10}},
        _StubEmbeddings(),
    )
    now = 100
    clock = SimpleNamespace(time=lambda: now, monotonic=lambda: now)
    monkeypatch.setattr(semantic_cache, "time", clock)
    monkeypatch.setattr(cache_module, "time", clock)
    cache.set("project", "same question", {"answer": 1})
    now = 109
    if promote:
        cache._recent.clear()
    assert cache.get_with_reason("project", "same question")[2] == ("exact_l2_hit" if promote else "exact_l1_hit")
    now = 110
    assert cache.get("project", "same question") == (None, 0.0)


def test_vector_retains_encoder_space_when_active_model_changes(tmp_path):
    class SwitchingEncoder(_StubEmbeddings):
        model_name = "first"

        def encode(self, texts, **kwargs):
            result = super().encode(texts, **kwargs)
            result["embedding_space_id"] = "first"
            self.model_name = "second"
            return result

    encoder = SwitchingEncoder()
    cache = SemanticGenerationCache({"server": {"state_dir": str(tmp_path)}}, encoder)
    cache.set("project", "stored question", {"answer": "first"})
    assert cache.get("project", "stored question") == (None, 0.0)
    encoder.model_name = "first"
    assert cache.get("project", "stored question") == ({"answer": "first"}, 1.0)


def test_recent_value_is_isolated_from_writer_and_reader_mutation(tmp_path):
    cache = SemanticGenerationCache({"server": {"state_dir": str(tmp_path)}}, _StubEmbeddings())
    value = {"items": [1]}
    cache.set("project", "stored question", value)
    value["items"].append(2)
    first, _ = cache.get("project", "stored question")
    assert first == {"items": [1]}
    first["items"].clear()
    assert cache.get("project", "stored question") == ({"items": [1]}, 1.0)


@pytest.mark.parametrize("operation", ["clear", "replace", "evict"])
def test_other_writer_invalidates_warm_answer(tmp_path, operation, monkeypatch):
    from types import SimpleNamespace

    config = {"server": {"state_dir": str(tmp_path)}, "semantic_cache": {"max_entries": 1}}
    reader = SemanticGenerationCache(config, _StubEmbeddings())
    writer = SemanticGenerationCache(config, _StubEmbeddings())
    # Avoid accidental success from using timestamps as a change counter.
    monkeypatch.setattr(semantic_cache, "time", SimpleNamespace(time=lambda: 100, monotonic=lambda: 100))
    query = "same question"
    reader.set("project", query, {"answer": "old"})
    assert reader.get_with_reason("project", query)[2] == "exact_l1_hit"
    if operation == "clear":
        assert writer.clear("project") == 1
        assert reader.get("project", query) == (None, 0.0)
    elif operation == "replace":
        writer.set("project", query, {"answer": "new"})
        assert reader.get("project", query) == ({"answer": "new"}, 1.0)
    else:
        writer.set("project", "different question", {"answer": "other"})
        value, _, reason = reader.get_with_reason("project", query)
        assert reason == "semantic_hit"
        assert value == {"answer": "other"}


def test_active_writer_does_not_hold_up_cache_hits_or_publish_uncommitted_answers(tmp_path):
    import time

    cache = SemanticGenerationCache({"server": {"state_dir": str(tmp_path)}}, _StubEmbeddings())
    cache.set("project", "stored question", {"answer": "committed"})
    cache._recent.clear()
    with closing(sqlite3.connect(cache.path)) as writer:
        writer.execute("BEGIN IMMEDIATE")
        started = time.monotonic()
        assert cache.get_with_reason("project", "stored question")[2] == "exact_l2_hit"
        assert cache.get_with_reason("project", "other question")[2] == "semantic_hit"
        cache.set("project", "stored question", {"answer": "not written"})
        assert time.monotonic() - started < 2
        assert cache.busy_fallbacks == 3
        writer.rollback()
    assert cache.get("project", "stored question") == ({"answer": "committed"}, 1.0)
    cache.set("project", "stored question", {"answer": "new"})
    assert cache.get("project", "stored question") == ({"answer": "new"}, 1.0)


def test_semantic_cache_rebuilds_stale_vector_schema_only(tmp_path: Path):
    db_path = tmp_path / "semantic-cache.sqlite3"
    with closing(sqlite3.connect(db_path)) as con:
        con.execute(
            """CREATE TABLE semantic_entries (
                id INTEGER PRIMARY KEY,
                scope_key TEXT NOT NULL,
                query_hash TEXT NOT NULL,
                query_text TEXT NOT NULL,
                vector_json TEXT NOT NULL,
                value_json TEXT NOT NULL,
                created_at REAL NOT NULL,
                accessed_at REAL NOT NULL,
                hits INTEGER NOT NULL DEFAULT 0
            )"""
        )
        con.execute("INSERT INTO semantic_entries VALUES(1, 's', 'q', 'query', '[]', '{}', 1, 1, 0)")
        con.execute("CREATE TABLE unrelated_state (value TEXT NOT NULL)")
        con.execute("INSERT INTO unrelated_state VALUES('preserved')")
        con.commit()

    SemanticGenerationCache({"server": {"state_dir": str(tmp_path)}}, _StubEmbeddings())

    with closing(sqlite3.connect(db_path)) as con:
        columns = {row[1] for row in con.execute("PRAGMA table_info(semantic_entries)")}
        assert "vector_blob" in columns
        assert "vector_json" not in columns
        assert con.execute("SELECT COUNT(*) FROM semantic_entries").fetchone()[0] == 0
        assert con.execute("SELECT value FROM unrelated_state").fetchone()[0] == "preserved"
