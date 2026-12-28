"""Preserve repeated-term weight while scoring each unique substring once."""
from __future__ import annotations

from collections import Counter
from contextlib import closing
import random
import re
import threading
import time

import pytest

from local_ai_hub import rag_search
from local_ai_hub.rag import RAGStore


def _setup(tmp_path, rows):
    store = RAGStore({"server": {"state_dir": str(tmp_path / "state")}, "models": {}, "rag": {}})
    workspace = "fixture-workspace"
    with closing(store._connect()) as con, con:
        con.executemany(
            "INSERT INTO chunks(workspace,path,chunk_no,text,content_hash,embedding_space,embedding) VALUES(?,?,?,?,?,?,?)",
            [(ws, path, number, text, digest, space, "[]") for ws, path, number, text, digest, space in rows],
        )
    return store, workspace


def _rows(texts, *, scope="scope", workspace="fixture-workspace", space="fixture-space"):
    return [(workspace, f"{scope}/{i // 5:05}.py", i % 5, text, f"hash-{i}", space)
            for i, text in enumerate(texts)]


def _old_oracle(rows, query, limit, *, workspace="fixture-workspace", scope=None, space=None, exclude=()):
    # Previous exact scorer: each normalized term occurrence independently
    # contributes one. Sorting by original path/chunk order represents our
    # fixtures' intentionally aligned index/insertion scan order.
    terms = [term.lower() for term in re.findall(r"\w+", query) if len(term) > 1]
    result = []
    for ws, path, chunk, text, digest, row_space in rows:
        if ws != workspace or (space is not None and row_space != space):
            continue
        if scope is not None and not (path == scope or path.startswith(scope + "/")):
            continue
        if path in exclude:
            continue
        hits = sum(term in text.lower() for term in terms)
        if hits:
            result.append({"path": path, "chunk_no": chunk, "text": text,
                           "content_hash": digest, "fts_score": hits / len(terms)})
    return sorted(result, key=lambda row: -row["fts_score"])[:limit]


def _count_substrings(monkeypatch, *, cancel=None, after_rows=None):
    observed = Counter()
    builtin_str = str

    class Lowered:
        def __init__(self, value):
            self.value = value

        def __contains__(self, term):
            observed["contains"] += 1
            return term in self.value

    class CountedText:
        def __init__(self, text):
            self.value = builtin_str(text)

        def lower(self):
            observed["rows"] += 1
            if cancel is not None and observed["rows"] == after_rows:
                cancel.set()
            return Lowered(self.value.lower())

    # Only the actual SQL UDF's str(text).lower() seam is observed. No fake
    # hit scores or ranking; __contains__ delegates to literal text matching.
    monkeypatch.setattr(rag_search, "str", CountedText, raising=False)
    return observed


@pytest.mark.parametrize("repeat", [1, 3])
def test_actual_sql_scans_same_rows_and_only_unique_substrings(tmp_path, monkeypatch, repeat):
    vocabulary = ["cache", "identity", "route", "guard"]
    texts = [("unrelated witness " * 20) + vocabulary[i % 4] for i in range(128)]
    rows = _rows(texts)
    store, workspace = _setup(tmp_path, rows)
    # No row matches every term, so the exact fallback must score every row.
    query = " ".join(vocabulary * repeat)
    expected = _old_oracle(rows, query, 16)
    counts = _count_substrings(monkeypatch)
    actual = store._search_token_overlap(query, workspace, limit=16)
    assert actual == expected
    assert counts == {"rows": 128, "contains": 128 * 4}
    assert [row["fts_score"] for row in actual] == [.25] * 16


def test_repeated_unicode_terms_keep_literal_scope_space_and_exclusions(tmp_path):
    rows = [
        ("fixture-workspace", "literal_%/a.py", 0, "İSTANBUL TOKEN Straße", "a", "fixture-space"),
        ("fixture-workspace", "literal_%/b.py", 0, "TOKEN Straße", "b", "fixture-space"),
        ("fixture-workspace", "literal_%/c.py", 0, "ISTANBUL Straße", "c", "fixture-space"),
        ("fixture-workspace", "literal_%/d.py", 0, "İSTANBUL TOKEN Straße", "d", "fixture-space"),
        ("fixture-workspace", "literal_%/e.py", 0, "İSTANBUL TOKEN Straße", "e", "foreign-space"),
        ("fixture-workspace", "literal_xy/f.py", 0, "İSTANBUL TOKEN Straße", "f", "fixture-space"),
        ("foreign-workspace", "literal_%/g.py", 0, "İSTANBUL TOKEN Straße", "g", "fixture-space"),
    ]
    store, workspace = _setup(tmp_path, rows)
    query = "İstanbul token TOKEN Straße"
    actual = store._search_token_overlap(query, workspace, scope_path="literal_%",
                                         embedding_space="fixture-space", excluded_paths={"literal_%/d.py"})
    assert actual == _old_oracle(rows, query, 16, scope="literal_%", space="fixture-space",
                                 exclude={"literal_%/d.py"})
    assert [(row["path"], row["fts_score"]) for row in actual] == [
        ("literal_%/a.py", 1.), ("literal_%/b.py", .75), ("literal_%/c.py", .25)
    ]


def test_perfect_duplicate_weight_preserves_early_exit_and_first_ties(tmp_path, monkeypatch):
    rows = _rows(["FOO bar witness"] * 500)
    store, workspace = _setup(tmp_path, rows)
    counts = _count_substrings(monkeypatch)
    actual = store._search_token_overlap("foo foo BAR foo", workspace, limit=5)
    assert actual == _old_oracle(rows, "foo foo BAR foo", 5)
    assert [row["fts_score"] for row in actual] == [1.] * 5
    # SQLite may prefetch the next row, but must not scan the remaining
    # hundreds of equal perfect matches.
    assert 5 <= counts["rows"] <= 7
    assert counts["contains"] == 2 * counts["rows"]


def test_weighted_cancellation_during_sql_does_not_return_partial_rank(tmp_path, monkeypatch):
    rows = _rows([f"cache witness {i}" for i in range(500)])
    store, workspace = _setup(tmp_path, rows)
    cancelled = threading.Event()
    counts = _count_substrings(monkeypatch, cancel=cancelled, after_rows=20)
    with pytest.raises(TimeoutError, match="token overlap search exceeded its budget"):
        store._search_token_overlap("cache cache missing", workspace, limit=16, cancel_event=cancelled,
                                    deadline=time.perf_counter() + 10)
    assert cancelled.is_set()
    assert 20 <= counts["rows"] < len(rows)
    assert counts["contains"] == 2 * counts["rows"]


@pytest.mark.parametrize("seed", range(6))
def test_weighted_randomized_exact_score_order_and_limit(tmp_path, seed):
    rng = random.Random(seed)
    vocabulary = ["foo", "BAR", "Straße", "čtyři", "async", "syn", "token", "other"]
    texts = [" ".join(rng.choices(vocabulary, k=rng.randrange(1, 9))) for _ in range(96)]
    rows = _rows(texts)
    store, workspace = _setup(tmp_path, rows)
    for _ in range(8):
        terms = rng.choices(vocabulary, k=rng.randrange(4, 16))
        # Deliberately keep mixed case, substrings and repeated weights.
        query = " ".join(terms + [terms[0].swapcase()])
        limit = rng.choice([1, 4, 16, 40])
        actual = store._search_token_overlap(query, workspace, limit=limit)
        assert actual == _old_oracle(rows, query, limit)


def test_real_lexical_fallback_keeps_weighted_rank_when_fts_empty(tmp_path):
    rows = _rows(["cache token", "cache", "token", "no overlap"])
    store, workspace = _setup(tmp_path, rows)
    # The fixture has no FTS rows or serving model. Reach the actual lexical
    # fallback caller; no forced fake result or model invocation.
    query = "cache cache token"
    result = store._search_uncached(query, workspace, top_k=3, lexical_only=True)
    assert result["success"] and result["lexical_backend"] == "token_overlap"
    expected = _old_oracle(rows, query, 3)
    assert [(row["path"], row["chunk_no"], row["score"]) for row in result["results"]] == [
        (row["path"], row["chunk_no"], row["fts_score"]) for row in expected
    ]
