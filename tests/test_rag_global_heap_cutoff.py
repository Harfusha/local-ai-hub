from __future__ import annotations

import builtins
from collections import Counter
from contextlib import closing
import hashlib
import random
import sqlite3
import threading
import time

import numpy as np
import pytest

from local_ai_hub import rag_retrieval
from local_ai_hub.rag import RAGStore


class _FixtureEmbedding:
    def __init__(self, dimension):
        self.dimension = dimension
        self.calls = 0

    def embed(self, texts, **_kwargs):
        self.calls += 1
        return {
            "success": True, "embedding_space_id": "fixture-space",
            "space_id": "fixture-space", "model": "fixture-model",
            "backend": "fixture-backend", "device": "cpu", "model_digest": "a" * 64,
            "embeddings": [[1.0] + [0.0] * (self.dimension - 1) for _ in texts],
        }


def _unit(score, dimension=3):
    vector = np.zeros(dimension, dtype=np.float32)
    if score:
        vector[0] = score
    else:
        vector[1] = 1.0
    return vector


def _setup(tmp_path, monkeypatch, vectors, *, batch_size=32, dimension=3):
    monkeypatch.setattr(
        "local_ai_hub.model_capability_matrix.current_embedding_retrieval_route",
        lambda _cfg, *, operation, language=None, **_kwargs: {
            "operation": operation, "language": language, "model": "fixture-model",
            "backend": "fixture-backend", "device": "cpu", "model_digest": "a" * 64,
        },
    )
    embedding = _FixtureEmbedding(dimension)
    store = RAGStore(
        {"server": {"state_dir": str(tmp_path / "state")},
         "models": {"embedding": "fixture-model", "embedding_dimension": dimension},
         "rag": {"hybrid_candidates": 16, "search_batch_size": batch_size,
                 "dedup_near_duplicates": False}},
        services=embedding,
    )
    workspace = "fixture-workspace"
    route_id = store._document_route_id(store._embedding_retrieval_route("document", language="en"))
    paths = []
    chunks = []
    files = []
    for index, vector in enumerate(vectors):
        # Both path and numeric chunk order matter across keyset boundaries.
        path = f"synthetic/module_{index // 7:05}.py"
        paths.append(path)
        digest = hashlib.sha1(f"{path}:{index % 7}".encode(), usedforsecurity=False).hexdigest()
        if isinstance(vector, np.ndarray):
            vector = sqlite3.Binary(vector.tobytes())
        chunks.append((workspace, path, index % 7, digest, f"fixture row {index}", vector, "fixture-space"))
        if index % 7 == 0:
            files.append((workspace, path, 1, 1, digest, digest, "en", route_id,
                          min(7, len(vectors) - index)))
    with closing(store._connect()) as con, con:
        con.executemany("INSERT INTO files(workspace,path,mtime_ns,size,content_hash,source_hash,language,route_id,chunk_count) VALUES(?,?,?,?,?,?,?,?,?)", files)
        # Reverse insertion proves traversal uses index order, not insertion.
        con.executemany("INSERT INTO chunks(workspace,path,chunk_no,content_hash,text,embedding,embedding_space) VALUES(?,?,?,?,?,?,?)", reversed(chunks))
        store._store_workspace_embedding_space(con, workspace, "fixture-space")
    return store, workspace, embedding, chunks


def _observe(monkeypatch, store, *, python_fallback=False):
    counts = Counter()

    def wrap(obj, name, key, *, rows=False):
        original = getattr(obj, name)

        def measured(*args, **kwargs):
            counts[key] += len(args[0]) if rows else 1
            return original(*args, **kwargs)

        monkeypatch.setattr(obj, name, measured)

    original_norm = np.linalg.norm

    def observed_norm(value, *args, **kwargs):
        if getattr(value, "ndim", None) == 2 and kwargs.get("axis") == 1:
            counts["matrix_norms"] += 1
        return original_norm(value, *args, **kwargs)

    monkeypatch.setattr(np.linalg, "norm", observed_norm)
    wrap(np, "argpartition", "partition")
    wrap(np, "lexsort", "lexsort")
    wrap(rag_retrieval, "_reverse_text_order", "reverse")
    wrap(rag_retrieval, "_fine_cosine_scores", "numpy_rows", rows=True)
    wrap(store, "_cosine", "python_rows")
    if python_fallback:
        original_import = builtins.__import__

        def no_numpy_in_vector_scan(name, globals=None, locals=None, fromlist=(), level=0):
            if name == "numpy" and globals and globals.get("__name__") == rag_retrieval.__name__:
                raise ImportError("synthetic NumPy-unavailable vector scan")
            return original_import(name, globals, locals, fromlist, level)

        monkeypatch.setattr(builtins, "__import__", no_numpy_in_vector_scan)
    return counts


def _search(store, workspace, **kwargs):
    return store._search_uncached(
        "synthetic semantic query", workspace, top_k=16,
        semantic_only=True, embedding_language="en", **kwargs,
    )


def _rank(result):
    assert result["success"], result
    return [(row["path"], row["chunk_no"], row["content_hash"], row["embedding_score"])
            for row in result["results"]]


def _oracle(chunks, scores, top=16):
    scored = [(row[1], row[2], row[3], score) for row, score in zip(chunks, scores)]
    return sorted(scored, key=lambda row: (-row[3], row[0], row[1], row[2]))[:top]


def test_file_driven_scan_streams_one_statement_across_batches(tmp_path, monkeypatch):
    scores = [1] * 16 + [0] * 112
    store, workspace, _, chunks = _setup(tmp_path, monkeypatch, [_unit(s) for s in scores])
    monkeypatch.setattr(rag_retrieval, "_FILE_DRIVEN_SCAN_MIN_CHUNKS", 1)
    statements = []
    connect = store._connect

    def traced_connect():
        con = connect()
        con.set_trace_callback(lambda sql: statements.append(sql) if "FROM files AS f CROSS JOIN chunks AS chunks" in sql else None)
        return con

    monkeypatch.setattr(store, "_connect", traced_connect)
    result = _search(store, workspace)
    assert _rank(result) == _oracle(chunks, scores)
    assert result["vector_scan_timing"]["fetch_batches"] > 1
    assert len(statements) == 1


@pytest.mark.parametrize("python_fallback", [False, True])
def test_lower_pages_skip_candidate_work_but_score_every_row(tmp_path, monkeypatch, python_fallback):
    scores = [1] * 16 + [0] * 112
    store, workspace, embedding, chunks = _setup(tmp_path, monkeypatch, [_unit(s) for s in scores])
    counts = _observe(monkeypatch, store, python_fallback=python_fallback)
    assert _rank(_search(store, workspace)) == _oracle(chunks, scores)
    assert embedding.calls == 1
    assert counts["numpy_rows"] + counts["python_rows"] == len(scores)
    assert counts["matrix_norms"] == (0 if python_fallback else 4)
    assert counts["partition"] == (0 if python_fallback else 1)
    assert counts["lexsort"] == 0
    assert counts["reverse"] == 32


@pytest.mark.parametrize("python_fallback", [False, True])
def test_equal_cutoff_keeps_tie_order_and_late_higher_page_wins(tmp_path, monkeypatch, python_fallback):
    # First two pages tie at zero, third is strictly worse, fourth has
    # later winners. Equal scores must take the original tie path.
    scores = [0] * 64 + [-1] * 32 + [1] * 8 + [0] * 24
    store, workspace, embedding, chunks = _setup(tmp_path, monkeypatch, [_unit(s) for s in scores])
    counts = _observe(monkeypatch, store, python_fallback=python_fallback)
    assert _rank(_search(store, workspace)) == _oracle(chunks, scores)
    assert counts["numpy_rows"] + counts["python_rows"] == len(scores)
    assert counts["partition"] == (0 if python_fallback else 3)
    assert counts["lexsort"] == (0 if python_fallback else 3)
    assert embedding.calls == 1


@pytest.mark.parametrize("python_fallback", [False, True])
def test_invalid_scores_normalize_before_cutoff_and_negative_heap(tmp_path, monkeypatch, python_fallback):
    # Invalid vectors are normalized to zero on the ordinary route. Zero
    # must beat a negative heap; do not compare unnormalized NaN.
    bad = [np.asarray([float("nan"), 0, 0], dtype=np.float32),
           np.asarray([float("inf"), 0, 0], dtype=np.float32),
           "not-json", "[1,2]", bytes(5)]
    vectors = [_unit(-1)] * 64 + bad + [_unit(-1)] * 27
    scores = [-1] * 64 + [0] * len(bad) + [-1] * 27
    store, workspace, _, chunks = _setup(tmp_path, monkeypatch, vectors)
    _observe(monkeypatch, store, python_fallback=python_fallback)
    assert _rank(_search(store, workspace)) == _oracle(chunks, scores)


@pytest.mark.parametrize("python_fallback", [False, True])
@pytest.mark.parametrize("seed", range(6))
def test_exact_rank_parity_across_random_mixed_batches(tmp_path, monkeypatch, seed, python_fallback):
    rng = random.Random(seed)
    scores = [rng.choice((-1, 0, 1)) for _ in range(193)]
    store, workspace, _, chunks = _setup(tmp_path, monkeypatch, [_unit(s) for s in scores],
                                         batch_size=33 + seed * 9)
    counts = _observe(monkeypatch, store, python_fallback=python_fallback)
    assert _rank(_search(store, workspace)) == _oracle(chunks, scores)
    assert counts["numpy_rows"] + counts["python_rows"] == len(scores)


def test_cancel_after_dominated_page_never_publishes_partial_rank(tmp_path, monkeypatch):
    scores = [1] * 32 + [0] * 96
    store, workspace, _, _ = _setup(tmp_path, monkeypatch, [_unit(s) for s in scores])
    stop = threading.Event()
    scored = 0
    original = rag_retrieval._fine_cosine_scores

    def cancel_during_second_page(matrix, query):
        nonlocal scored
        scored += len(matrix)
        result = original(matrix, query)
        if scored == 64:
            stop.set()
        return result

    monkeypatch.setattr(rag_retrieval, "_fine_cosine_scores", cancel_during_second_page)
    monkeypatch.setattr(store, "_workspace_has_stale_vectors",
                        lambda *_: pytest.fail("metadata read after cancellation"))
    result = _search(store, workspace, cancel_event=stop, deadline=time.perf_counter() + 8)
    assert scored == 64
    assert result["success"] is False and result["cancelled"] is True
    assert result["results"] == [] and result["component_status"]["stopped_at"] == "vector_scan"


def test_managed_invalid_late_page_cannot_be_hidden_by_rank_cutoff(tmp_path, monkeypatch):
    vectors = [_unit(1)] * 32 + [_unit(0)] * 31 + [np.zeros(3, dtype=np.float32)]
    store, workspace, _, _ = _setup(tmp_path, monkeypatch, vectors)
    # This fixture enters the actual managed preflight and vector validity
    # branch; no serving model or real structural index is involved.
    store._managed_structural_identity = {"dimension": 3}
    result = _search(store, workspace)
    assert result["success"] is False
    assert result["error_code"] == "structural_vector_invalid" and result["results"] == []


@pytest.mark.parametrize("python_fallback", [False, True])
def test_managed_two_variant_cutoff_uses_combined_max_for_late_winners(tmp_path, monkeypatch, python_fallback):
    from local_ai_hub.rag_structural_retrieval import SEMANTIC_VARIANT_PROTOCOL

    # Page 1 fills the heap at 0.6 from the raw query. Page 2 is lower
    # for BOTH queries. Page 3 has four alternate-only 1.0 winners even
    # though its raw-query maximum is zero. A cutoff before combination
    # would silently lose the late winners.
    vectors = ([np.asarray([.6, 0, .8], dtype=np.float32)] * 32
               + [np.asarray([0, 0, 1], dtype=np.float32)] * 32
               + [np.asarray([0, 1, 0], dtype=np.float32)] * 4
               + [np.asarray([0, 0, 1], dtype=np.float32)] * 28)
    store, workspace, embedding, chunks = _setup(tmp_path, monkeypatch, vectors)
    store._managed_structural_identity = {"dimension": 3}
    question = "What does this source do?"
    original_embed = embedding.embed
    dispatched = []

    def embed_variants(texts, **kwargs):
        dispatched.append(list(texts))
        result = original_embed(texts, **kwargs)
        assert texts == [question, question[:-1]]
        result["embeddings"] = [[1., 0., 0.], [0., 1., 0.]]
        return result

    monkeypatch.setattr(embedding, "embed", embed_variants)
    counts = _observe(monkeypatch, store, python_fallback=python_fallback)
    result = store._search_uncached(
        question, workspace, top_k=16, semantic_only=True,
        embedding_language="en", embedding_query_variants=(question, question[:-1]),
    )

    ranked = _rank(result)
    expected = [chunks[i] for i in [*range(64, 68), *range(12)]]
    assert [row[:3] for row in ranked] == [(row[1], row[2], row[3]) for row in expected]
    assert [row[3] for row in ranked] == pytest.approx([1.] * 4 + [.6] * 12)
    assert result["semantic_variant_protocol"] == SEMANTIC_VARIANT_PROTOCOL
    assert result["semantic_query_variant_count"] == 2
    assert result["vector_rows_scored"] == 96 and result["vector_scan_complete"] is True
    assert counts["numpy_rows"] + counts["python_rows"] == 192
    assert counts["matrix_norms"] == (0 if python_fallback else 3)
    assert counts["partition"] == (0 if python_fallback else 2)
    assert counts["lexsort"] == (0 if python_fallback else 2)
    assert dispatched == [[question, question[:-1]]] and embedding.calls == 1

@pytest.mark.parametrize("dimension", [3, 384, 1024])
@pytest.mark.parametrize("unusual_rows", [False, True])
def test_shared_row_norms_keep_two_exact_cosine_scores_bitwise(dimension, unusual_rows):
    from local_ai_hub.rag_centroids import _fine_cosine_scores

    rng = np.random.default_rng(864 + dimension)
    matrix = rng.standard_normal((64, dimension), dtype=np.float32)
    matrix /= np.linalg.norm(matrix, axis=1, keepdims=True)
    q = rng.standard_normal(dimension, dtype=np.float32)
    q /= np.linalg.norm(q)
    alternate = rng.standard_normal(dimension, dtype=np.float32)
    alternate /= np.linalg.norm(alternate)
    if unusual_rows:
        matrix[0] = 0.0
        matrix[1, 0] = np.inf
        matrix[2, 0] = np.nan
        matrix[3] *= 1e-14
        matrix[4] = -0.0
        matrix[5] = np.finfo(np.float32).max
    before = matrix.tobytes()
    with np.errstate(invalid="ignore", over="ignore"):
        expected_raw = _fine_cosine_scores(matrix, q)
        expected_alternate = _fine_cosine_scores(matrix, alternate)
        row_norms = np.linalg.norm(matrix, axis=1)
        raw = _fine_cosine_scores(matrix, q, row_norms.copy())
        alternate_scores = _fine_cosine_scores(matrix, alternate, row_norms)

    assert raw.tobytes() == expected_raw.tobytes()
    assert alternate_scores.tobytes() == expected_alternate.tobytes()
    assert np.maximum(raw, alternate_scores).tobytes() == np.maximum(expected_raw, expected_alternate).tobytes()
    assert matrix.tobytes() == before
