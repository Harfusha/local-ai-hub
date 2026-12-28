from __future__ import annotations

from contextlib import closing
import json
import sqlite3
import time
from types import SimpleNamespace

import pytest

from local_ai_hub import semantic_cache as sem
from local_ai_hub.cache import stable_hash
from local_ai_hub.normalizer import normalize_query

np = pytest.importorskip("numpy")


class _FakeEmbedding:
    def __init__(self):
        self.space = "fixture-space"
        self.observed_space = None
        self.vector = [1.0, 0.0, 0.0]
        self.calls = []

    def embedding_space_id(self):
        return self.space

    def encode(self, texts, *, query):
        assert query
        self.calls.append(tuple(texts))
        return {
            "success": True,
            "embedding_space_id": self.observed_space or self.space,
            "embeddings": [list(self.vector) for _ in texts],
        }


def _cache(tmp_path, **settings):
    embedding = _FakeEmbedding()
    cache = sem.SemanticGenerationCache(
        {"server": {"state_dir": str(tmp_path)},
         "semantic_cache": {"threshold": 0.89, **settings}},
        embedding,
    )
    return cache, embedding


def _seed(cache, scope, query, vector, value, *, space="fixture-space", created=None, accessed=None):
    if created is None:
        created = time.time()
    if accessed is None:
        accessed = created
    blob = (
        sqlite3.Binary(np.asarray(vector, dtype=np.float32).tobytes())
        if not isinstance(vector, (bytes, str)) else vector
    )
    serialized = value if isinstance(value, str) else json.dumps(value, separators=(",", ":"))
    normalized = normalize_query(query)
    with closing(cache._connect()) as con, con:
        cursor = con.execute(
            "INSERT INTO semantic_entries(scope_key,query_hash,query_text,vector_blob,value_json,"
            "created_at,accessed_at,hits) VALUES(?,?,?,?,?,?,?,0)",
            (cache._scoped_key(scope, space), stable_hash(normalized), normalized, blob,
             serialized, created, accessed),
        )
        return cursor.lastrowid


def _measure(cache, monkeypatch):
    queries = []
    payloads = []
    touches = []
    original = cache._connect
    original_touch = cache._touch

    def connect(**kwargs):
        con = original(**kwargs)
        con.set_trace_callback(queries.append)
        def row_factory(cur, row):
            for i, d in enumerate(cur.description):
                if d[0] == "value_json":
                    payloads.append(row[i])
            return row
        con.row_factory = row_factory
        return con

    def touch(con, entry_id):
        # The optional write must not attempt to upgrade the read snapshot.
        assert not con.in_transaction
        touches.append(entry_id)
        return original_touch(con, entry_id)

    monkeypatch.setattr(cache, "_connect", connect)
    monkeypatch.setattr(cache, "_touch", touch)
    return queries, payloads, touches


def _selects(queries):
    return [q for q in queries if q.lstrip().upper().startswith("SELECT")]


def test_semantic_similarity_reads_one_winner_payload_and_none_on_below_threshold(tmp_path, monkeypatch):
    cache, embedding = _cache(tmp_path, max_candidates=128)
    expected = {"success": True, "text": "winner " + "x" * 2048}
    for i in range(12):
        _seed(
            cache, "scope", f"stored original question {i}",
            [1.0, 0.0, 0.0] if i == 3 else [0.0, 0.0, 1.0],
            expected if i == 3 else {"success": True, "text": "loser " + "y" * 2048},
        )
    queries, payloads, touches = _measure(cache, monkeypatch)
    assert cache.get_with_reason("scope", "different matching question") == (expected, 1.0, "semantic_hit")
    assert len(payloads) == 1 and json.loads(payloads[0]) == expected
    assert len(_selects(queries)) == 4  # original three reads + exactly one winner payload
    assert len(touches) == 1
    assert cache.comparisons == 12 and embedding.calls == [("different matching question",)]
    assert cache._recent.get(f"{cache._scoped_key('scope')}:{stable_hash(normalize_query('different matching question'))}") is None

    queries.clear(); payloads.clear(); touches.clear()
    embedding.vector = [0.0, 1.0, 0.0]
    assert cache.get_with_reason("scope", "different unrelated question") == (None, 0.0, "below_threshold")
    assert payloads == [] and len(_selects(queries)) == 3
    assert touches == [] and cache.comparisons == 24
    assert embedding.calls[-1] == ("different unrelated question",)


def test_ties_and_max_candidate_cutoff_keep_existing_order(tmp_path, monkeypatch):
    cache, _embedding = _cache(tmp_path, max_candidates=2)
    now = time.time()
    # Highest score outside the recency limit is not considered. The two
    # admitted rows have equal scores and equal timestamps; the legacy
    # SQLite index traversal chooses the first row, not a new tie rule.
    _seed(cache, "scope", "older strongest question", [1., 0., 0.], {"answer": "older"}, accessed=now-1)
    _seed(cache, "scope", "recent first question", [0.95, 0.1, 0.], {"answer": "first"}, accessed=now)
    _seed(cache, "scope", "recent second question", [0.95, 0.1, 0.], {"answer": "second"}, accessed=now)
    with closing(cache._connect()) as con:
        rows = con.execute(
            "SELECT id,vector_blob,value_json,created_at FROM semantic_entries "
            "WHERE scope_key=? AND created_at>? ORDER BY accessed_at DESC LIMIT ?",
            (cache._scoped_key("scope"), now-cache.ttl_seconds, 2),
        ).fetchall()
    expected = json.loads(rows[0][2])
    expected_score = float(np.dot(np.array([0.95, 0.1, 0.], dtype=np.float32) /
                                  np.linalg.norm(np.array([0.95, 0.1, 0.], dtype=np.float32)),
                                  np.array([1., 0., 0.], dtype=np.float32)))
    queries, payloads, touches = _measure(cache, monkeypatch)
    value, score, reason = cache.get_with_reason("scope", "another matching query")
    assert (value, reason) == (expected, "semantic_hit")
    assert score == expected_score
    assert len(payloads) == 1 and touches == [rows[0][0]]
    assert len(_selects(queries)) == 4 and cache.comparisons == 2


@pytest.mark.parametrize("value,reason", [("[]", "invalid_candidate_value"), ("{malformed", "cache_unavailable")])
def test_invalid_winner_value_keeps_existing_reason_and_does_not_fall_back(tmp_path, monkeypatch, value, reason):
    cache, _embedding = _cache(tmp_path)
    _seed(cache, "scope", "valid lesser candidate", [0.95, 0.1, 0.], {"answer": "not chosen"})
    _seed(cache, "scope", "invalid strongest candidate", [1.0, 0.0, 0.0], value)
    queries, payloads, touches = _measure(cache, monkeypatch)
    observed = cache.get_with_reason("scope", "different matching query")
    assert observed == (None, 1.0 if reason == "invalid_candidate_value" else 0.0, reason)
    assert payloads == [value] and touches == [] and len(_selects(queries)) == 4


def test_invalid_vectors_never_materialize_cached_answers(tmp_path, monkeypatch):
    cache, _embedding = _cache(tmp_path, threshold=0.0)
    invalid = [[], [float("nan")]*3, [float("inf")]*3, [0.0]*3, [1.0], b"bad", "non-blob"]
    for i, vector in enumerate(invalid):
        _seed(cache, "scope", f"invalid vector question {i}", vector, {"answer": "must not read"})
    queries, payloads, touches = _measure(cache, monkeypatch)
    assert cache.get_with_reason("scope", "different matching query") == (None, 0.0, "invalid_candidates")
    assert cache.comparisons == len(invalid)
    assert len(_selects(queries)) == 3 and payloads == [] and touches == []


def test_winner_uses_observed_model_namespace_and_original_strict_expiry(tmp_path, monkeypatch):
    cache, embedding = _cache(tmp_path, ttl_seconds=10)
    now = [100.0]
    monkeypatch.setattr(sem, "time", SimpleNamespace(time=lambda: now[0], monotonic=lambda: now[0]))
    embedding.space = "configured-space"
    embedding.observed_space = "actual-space"
    # The initial existence check uses the configured space, while scoring
    # and winner payload use the space actually returned by the encoder.
    _seed(cache, "scope", "configured old query", [1., 0., 0.], {"answer": "wrong model"},
          space="configured-space", created=99., accessed=99.)
    _seed(cache, "other-scope", "foreign old query", [1., 0., 0.], {"answer": "foreign"},
          space="actual-space", created=99., accessed=99.)
    _seed(cache, "scope", "expired old query", [1., 0., 0.], {"answer": "expired"},
          space="actual-space", created=90., accessed=100.)
    _seed(cache, "scope", "current old query", [1., 0., 0.], {"answer": "actual"},
          space="actual-space", created=91., accessed=91.)
    queries, payloads, touches = _measure(cache, monkeypatch)
    assert cache.get_with_reason("scope", "matching new query") == ({"answer": "actual"}, 1.0, "semantic_hit")
    assert len(payloads) == 1 and json.loads(payloads[0]) == {"answer": "actual"}
    assert "'scope:actual-space'" in _selects(queries)[-1]
    assert cache.comparisons == 1 and len(touches) == 1
    queries.clear(); payloads.clear(); touches.clear()
    now[0] = 101.0  # exact cutoff excludes the old winner; no rebased TTL
    assert cache.get_with_reason("scope", "matching new query") == (None, 0.0, "no_candidates")
    assert len(_selects(queries)) == 3 and payloads == [] and touches == []


@pytest.mark.parametrize("operation", ["replace", "clear"])
def test_winning_payload_is_from_same_snapshot_if_another_writer_changes_row_during_scoring(
    tmp_path, monkeypatch, operation,
):
    cache, embedding = _cache(tmp_path)
    entry_id = _seed(cache, "scope", "stored original question", [1., 0., 0.], {"answer": "old"})
    queries, payloads, touches = _measure(cache, monkeypatch)
    original_argmax = np.argmax
    writes = []

    def interleave(scores, *args, **kwargs):
        winner = original_argmax(scores, *args, **kwargs)
        if not writes:
            # WAL writer really commits after the candidate vector scan and
            # before the new winner SELECT. A new snapshot could combine the
            # old score with a replaced response unless read ownership holds.
            with closing(sqlite3.connect(cache.path, timeout=0.2)) as writer, writer:
                if operation == "clear":
                    writer.execute("DELETE FROM semantic_entries WHERE id=?", (entry_id,))
                else:
                    writer.execute(
                        "UPDATE semantic_entries SET vector_blob=?, value_json=? WHERE id=?",
                        (sqlite3.Binary(np.asarray([0., 0., 1.], dtype=np.float32).tobytes()),
                         '{"answer":"replacement with unrelated vector"}', entry_id),
                    )
            writes.append(operation)
        return winner

    monkeypatch.setattr(np, "argmax", interleave)
    assert cache.get_with_reason("scope", "different matching query") == ({"answer": "old"}, 1.0, "semantic_hit")
    assert writes == [operation]
    assert len(payloads) == 1 and json.loads(payloads[0]) == {"answer": "old"}
    assert touches == [entry_id]  # actual write attempted only after COMMIT
    queries.clear(); payloads.clear(); touches.clear()
    assert cache.get_with_reason("scope", "different matching query") == (
        None, 0.0, "no_candidates" if operation == "clear" else "below_threshold",
    )
    assert payloads == [] and touches == []
    assert len(embedding.calls) == (1 if operation == "clear" else 2)


def test_exact_l1_and_l2_paths_keep_original_payload_and_skip_encoder(tmp_path, monkeypatch):
    cache, embedding = _cache(tmp_path)
    cache.set("scope", "stored exact question", {"answer": 42})
    embedding.calls.clear()
    queries, payloads, touches = _measure(cache, monkeypatch)
    assert cache.get_with_reason("scope", "stored exact question") == ({"answer": 42}, 1.0, "exact_l1_hit")
    assert len(_selects(queries)) == 1 and len(payloads) == 1 and touches == []
    cache._recent.clear()
    queries.clear();payloads.clear();touches.clear()
    assert cache.get_with_reason("scope", "stored exact question") == ({"answer": 42}, 1.0, "exact_l2_hit")
    assert len(_selects(queries)) == 1 and len(payloads) == 1 and len(touches) == 1
    assert embedding.calls == []
