from __future__ import annotations

import hashlib
import json
import math
import os
import sqlite3
import threading
import time
import tracemalloc
from contextlib import closing
from pathlib import Path

import numpy as np
import pytest

from local_ai_hub.embeddings import EmbeddingModel
from local_ai_hub.rag import RAGStore
from local_ai_hub.scheduler import QueueFullError


def test_search_preserves_raised_query_embedding_uncertainty(tmp_path):
    from local_ai_hub.auxiliary_execution import AuxiliaryAdmissionError

    store = _store(tmp_path)
    workspace = "uncertain-embedding"
    _insert_vectors(store, workspace, np.asarray([[1.0, 0.0]], dtype=np.float32))

    def fail_embed(*_args, **_kwargs):
        raise AuxiliaryAdmissionError({
            "success": False, "outcome_unknown": True, "cleanup_unconfirmed": True,
            "retryable": False,
        })

    store.services.embed = fail_embed
    result = store.search("fixture", workspace=workspace, top_k=1)
    assert result["success"] is False
    assert result["outcome_unknown"] is True
    assert result["cleanup_unconfirmed"] is True
    assert result["results"] == []
    assert result["retryable"] is False


class _QueryServices:
    route = {
        "model": "quality-test-model",
        "backend": "sentence-transformers",
        "device": "cpu",
        "model_digest": "a" * 64,
        "receipt_id": "quality-test-receipt",
        "host_fingerprint": "quality-test-host",
        "runtime_fingerprint": "quality-test-runtime",
        "artifact_attestation": {
            "artifact_digest": "a" * 64,
            "pin_mode": "immutable_digest",
            "attestation_id": "quality-test-attestation",
        },
    }

    def __init__(self, dimension: int):
        self.dimension = dimension

    def embed(self, texts, *, query=False, **_kwargs):
        vector = np.zeros(self.dimension, dtype=np.float32)
        vector[0] = 1.0
        return {
            "success": True,
            "embedding_space_id": "quality-space",
            "embeddings": [vector.tolist() for _ in texts],
            **self.route,
        }


def _store(tmp_path, dimension: int = 2) -> RAGStore:
    store = RAGStore(
        {
            "server": {"state_dir": str(tmp_path / "state")},
            "models": {},
            "cpu_retrieval": {},
            "workspace_cache": {},
            "rag": {
                "extensions": [".py"], "ignore_dirs": [], "chunk_chars": 4096,
                "chunk_overlap_chars": 0, "rerank_candidates": 8,
            },
            "features": {"reranker": False},
        },
        _QueryServices(dimension),
        None,
    )
    # Synthetic route evidence is local to these retrieval algorithm fixtures.
    store._embedding_retrieval_route = lambda operation, language=None: {
        **_QueryServices.route,
        "purpose": f"embedding_retrieval.{operation}.v1",
        "language": language or "python",
    }
    return store


def test_missing_capability_evidence_uses_configured_embedding_route(tmp_path):
    store = RAGStore(
        {"server": {"state_dir": str(tmp_path / "state")}, "models": {}},
        _QueryServices(2),
        None,
    )
    route = store._embedding_retrieval_route("query", language="python")
    assert route is not None
    assert route["model"] == "qwen3-embedding:0.6b"
    assert route["language"] == "python"


def _insert_vectors(store: RAGStore, workspace: str, vectors: np.ndarray) -> None:
    paths = sorted({f"src/{i // 32:04d}.py" for i in range(len(vectors))})
    with closing(store._connect()) as con:
        con.executemany(
            "INSERT INTO chunks(workspace,path,chunk_no,content_hash,text,embedding,embedding_space) "
            "VALUES(?,?,?,?,?,?,?)",
            [
                (
                    workspace, f"src/{i // 32:04d}.py", i % 32,
                    f"hash-{i}", f"fixture row {i}", sqlite3.Binary(vector.tobytes()), "quality-space",
                )
                for i, vector in enumerate(vectors)
            ],
        )
        con.commit()
    _register_files(store, workspace, paths)


def _register_files(store: RAGStore, workspace: str, paths) -> None:
    route = store._embedding_retrieval_route("document", language="python")
    route_id = store._document_route_id(route)
    with closing(store._connect()) as con:
        con.executemany(
            "INSERT OR REPLACE INTO files(workspace,path,mtime_ns,size,content_hash,source_hash,language,route_id,chunk_count) "
            "VALUES(?,?,?,?,?,?,?,?,?)",
            ((workspace, path, 0, 0, f"file-{path}", f"file-{path}", "python", route_id, 32) for path in paths),
        )
        con.commit()


def test_vector_search_streams_rows_and_keeps_golden_relevance(tmp_path, monkeypatch):
    store = _store(tmp_path)
    workspace = "golden-workspace"
    vectors = np.asarray([[0.0, 1.0], [0.7, 0.714], [1.0, 0.0], [0.9, 0.436]], dtype=np.float32)
    _insert_vectors(store, workspace,  vectors)

    class _Cursor:
        def __init__(self, cursor):
            self._cursor = cursor

        def fetchall(self):
            raise AssertionError("vector retrieval must stream rows, not fetchall")

        def fetchmany(self, size):
            return self._cursor.fetchmany(size)

        def __getattr__(self, name):
            return getattr(self._cursor, name)

    class _Connection:
        def __init__(self, connection):
            self._connection = connection

        def execute(self, sql, *args):
            cursor = self._connection.execute(sql, *args)
            if "SELECT chunks.path, chunks.chunk_no, chunks.embedding, chunks.content_hash FROM chunks AS chunks" in sql:
                return _Cursor(cursor)
            return cursor

        def close(self):
            self._connection.close()

        def commit(self):
            self._connection.commit()

        def __getattr__(self, name):
            return getattr(self._connection, name)

    connect = store._connect
    monkeypatch.setattr(store, "_connect", lambda: _Connection(connect()))
    result = store._search_uncached("golden target", workspace,  top_k=3, use_reranker=False)

    assert result["success"] is True, result
    assert [row["chunk_no"] for row in result["results"][:3]] == [2, 3, 1]


def test_vector_search_skips_redundant_local_sort_for_unique_scores(tmp_path, monkeypatch):
    store = _store(tmp_path)
    store.config["rag"]["search_batch_size"] = 32
    workspace = "unique-score-workspace"
    vectors = np.asarray([[1.0, float(i + 1)] for i in range(96)], dtype=np.float32)
    _insert_vectors(store, workspace,  vectors)

    def unexpected_lexsort(*_args, **_kwargs):
        raise AssertionError("unique-score batch should not need local candidate ordering")

    monkeypatch.setattr(np, "lexsort", unexpected_lexsort)
    result = store._search_uncached("unique score query", workspace,  top_k=4, use_reranker=False)

    assert result["success"] is True
    assert [row["chunk_no"] for row in result["results"]] == [0, 1, 2, 3]


def test_vector_search_reuses_norm_buffer_for_scores(tmp_path, monkeypatch):
    store = _store(tmp_path)
    store.config["rag"]["search_batch_size"] = 32
    workspace = "score-buffer-workspace"
    vectors = np.asarray([[1.0, 0.0]] * 31 + [[0.0, 0.0]], dtype=np.float32)
    _insert_vectors(store, workspace,  vectors)

    zeros = np.zeros

    def reject_batch_score_buffer(shape, *args, **kwargs):
        if shape == 32:
            raise AssertionError("vector scoring should reuse an existing batch array")
        return zeros(shape, *args, **kwargs)

    monkeypatch.setattr(np, "zeros", reject_batch_score_buffer)
    result = store._search_uncached("score buffer query", workspace,  top_k=4, use_reranker=False)

    assert result["success"] is True
    assert [row["chunk_no"] for row in result["results"]] == [0, 1, 2, 3]
    assert all(np.isfinite(row["embedding_score"]) for row in result["results"])


def test_vector_search_keeps_deterministic_ties_at_candidate_cutoff(tmp_path):
    store = _store(tmp_path)
    vectors = np.asarray([[1.0, 0.0]] * 32, dtype=np.float32)
    _insert_vectors(store, "tie-workspace", vectors)

    result = store._search_uncached(
        "tie query", workspace="tie-workspace", top_k=16, use_reranker=False
    )

    assert result["success"] is True
    assert [row["chunk_no"] for row in result["results"]] == list(range(16))


def test_golden_corpus_keeps_relevant_credentials_above_realistic_distractors(tmp_path):
    store = _store(tmp_path, dimension=3)
    baseline_workspace = "credential-golden-baseline"
    candidate_workspace = "credential-golden-candidate"
    relevant = [
        (
            "runbooks/credential-rotation.md",
            "Credential rotation runbook: rotate service credentials every 30 days.",
            [1.0, 0.0, 0.0],
        ),
        (
            "security/api-key-rollover.md",
            "API key rollover procedure deploys replacement credentials before revoking old keys.",
            [0.99, 0.12, 0.0],
        ),
        (
            "operations/token-expiry.md",
            "Rotate authentication tokens before expiry and verify each service account.",
            [0.97, 0.22, 0.0],
        ),
        (
            "database/secret-renewal.md",
            "Database secret renewal schedule includes rotation, validation, and rollback.",
            [0.95, 0.31, 0.0],
        ),
        (
            "audit/credential-review.md",
            "Credential rotation audit records owner, interval, and successful rollout.",
            [0.92, 0.39, 0.0],
        ),
        (
            "identity/service-token-guide.md",
            "Service token guide explains staged credential replacement and rotation.",
            [0.89, 0.46, 0.0],
        ),
    ]
    corpus = list(relevant)
    corpus.extend(
        (
            f"reference/topic-{index:02d}.md",
            f"Reference notes for unrelated topic {index}: geography, cooking, music, and weather.",
            [0.02, 1.0, 0.0],
        )
        for index in range(58)
    )
    dataset_revision = hashlib.sha256(
        json.dumps(corpus, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    vectors = np.asarray([row[2] for row in corpus], dtype=np.float32)
    revision_hashes = {f"{dataset_revision}:{index}" for index in range(len(corpus))}
    for workspace in (baseline_workspace, candidate_workspace):
        _insert_vectors(store, workspace,  vectors)
        with closing(store._connect()) as con:
            for index, (path, content, _vector) in enumerate(corpus):
                con.execute(
                    "UPDATE chunks SET path=?,chunk_no=0,content_hash=?,text=? "
                    "WHERE workspace=? AND content_hash=?",
                    (
                        path,
                        f"{dataset_revision}:{index}",
                        content,
                        workspace,
                        f"hash-{index}",
                    ),
                )
            con.commit()
        _register_files(store, workspace, [row[0] for row in corpus])

    with closing(store._connect()) as con:
        for workspace in (baseline_workspace, candidate_workspace):
            rows = con.execute(
                "SELECT content_hash,embedding_space FROM chunks WHERE workspace=?",
                (workspace,),
            ).fetchall()
            assert {str(row[0]) for row in rows} == revision_hashes
            assert {str(row[1]) for row in rows} == {"quality-space"}

    store.config["rag"]["rerank_candidates"] = 16
    relevant_paths = {row[0] for row in relevant}

    def paired_metrics(workspace: str) -> tuple[list[str], float, float]:
        result = store._search_uncached(
            "weekly credential rotation", workspace,  top_k=10, use_reranker=False
        )
        assert result["success"] is True
        result_paths = [row["path"] for row in result["results"]]
        assert len(result_paths) == 10
        relevance = [int(path in relevant_paths) for path in result_paths]
        recall_at_10 = sum(relevance) / len(relevant_paths)
        dcg_at_10 = sum(score / math.log2(rank + 2) for rank, score in enumerate(relevance))
        ideal_dcg_at_10 = sum(
            1.0 / math.log2(rank + 2) for rank in range(len(relevant_paths))
        )
        return result_paths, recall_at_10, dcg_at_10 / ideal_dcg_at_10

    baseline = paired_metrics(baseline_workspace)
    candidate = paired_metrics(candidate_workspace)

    assert baseline[0] == candidate[0]
    assert baseline[0][0] == relevant[0][0]
    assert candidate[1:] == baseline[1:]
    assert baseline[1] == candidate[1] == 1.0
    assert baseline[2] == candidate[2] == 1.0


def test_python_cosine_fallback_rejects_non_finite_vectors():
    assert RAGStore._cosine([float("nan"), 1.0], [1.0, 0.0]) == 0.0
    assert RAGStore._cosine([float("inf"), 1.0], [1.0, 0.0]) == 0.0


def test_document_ingest_does_not_report_zero_vector_as_embedded(tmp_path):
    store = _store(tmp_path)

    class _ZeroVectorServices:
        def embed(self, texts, **_kwargs):
            return {
                "success": True, "model": _QueryServices.route["model"],
                "backend": _QueryServices.route["backend"], "device": _QueryServices.route["device"],
                "model_digest": _QueryServices.route["model_digest"],
                "embeddings": [[1.0, 0.0], *[[0.0, 0.0] for _ in texts[1:]]],
            }

    store.services = _ZeroVectorServices()
    result = store.ingest_document(
        root=str(tmp_path), title="Zero vector", workspace="zero-vector-workspace", content="a" * 5000,
    )

    assert result["success"] is True, result
    assert result["embedded"] is False
    assert result["retrieval_mode"] == "lexical_only"
    assert result["fallback"] == "invalid_embedding_vector"
    with closing(store._connect()) as con:
        rows = con.execute(
            "SELECT embedding,embedding_space FROM chunks WHERE workspace=? ORDER BY chunk_no",
            ("zero-vector-workspace",),
        ).fetchall()
    assert len(rows) > 1
    assert all(not embedding and not embedding_space for embedding, embedding_space in rows)


@pytest.mark.parametrize(
    ("failure", "fallback", "failure_kind", "retryable"),
    [
        (lambda: QueueFullError("queue full", reason="gpu_reserved"),
         "embedding_admission_rejected", "QueueFullError", True),
        (lambda: TimeoutError("provider deadline"),
         "document_embedding_timeout", "TimeoutError", True),
        (lambda: RuntimeError("private provider detail"),
         "document_embedding_failed", "RuntimeError", True),
    ],
)
def test_document_ingest_publishes_lexically_when_embedding_fails(
    tmp_path, failure, fallback, failure_kind, retryable,
):
    store = _store(tmp_path)

    class _FailingServices:
        calls = 0

        def embed(self, *_args, **_kwargs):
            self.calls += 1
            raise failure()

    services = _FailingServices()
    store.services = services
    result = store.ingest_document(
        root=str(tmp_path), title="Transient embedding", workspace="transient-embedding-workspace",
        content="RAGLEXICAL724 source remains searchable when embedding is deferred.",
    )

    assert result["success"] is True, result
    assert result["embedded"] is False
    assert result["degraded"] is True
    assert result["retrieval_mode"] == "lexical_only"
    assert result["fallback"] == fallback
    assert result["embedding_failure_kind"] == failure_kind
    assert result["embedding_retryable"] is retryable
    assert services.calls == 1
    assert "private provider detail" not in repr(result)
    with closing(store._connect()) as con:
        rows = con.execute(
            "SELECT text,embedding,embedding_space FROM chunks WHERE workspace=? AND path=? ORDER BY chunk_no",
            ("transient-embedding-workspace", "doc:Transient embedding"),
        ).fetchall()
        document = con.execute(
            "SELECT content_hash FROM rag_documents WHERE workspace=? AND path=?",
            ("transient-embedding-workspace", "doc:Transient embedding"),
        ).fetchone()
    assert rows and document is not None
    assert any("RAGLEXICAL724" in text for text, _, _ in rows)
    assert all(not embedding and not embedding_space for _, embedding, embedding_space in rows)


def test_subthreshold_query_uses_degraded_lexical_fallback_instead_of_vector_ties(tmp_path):
    store = _store(tmp_path)
    workspace = "zero-query-workspace"
    _insert_vectors(store, workspace,  np.asarray([[1.0, 0.0], [0.0, 1.0]], dtype=np.float32))

    class _ZeroQueryServices(_QueryServices):
        def embed(self, texts, *, query=False, **_kwargs):
            vectors = [[1e-10, 0.0] for _ in texts] if query else [[1.0, 0.0] for _ in texts]
            return {**super().embed(texts, query=query), "embeddings": vectors}

    store.services = _ZeroQueryServices(2)
    result = store._search_uncached("no lexical match", workspace,  top_k=2, use_reranker=False)

    assert result["success"] is True
    assert result["degraded"] is True
    assert result["fallback"] == "bm25_fts"
    assert result["reason"] == "invalid_query_embedding"
    assert result["results"] == []


def test_query_embedding_admission_failure_preserves_retryability_without_provider_text(tmp_path):
    store = _store(tmp_path)
    workspace = "transient-query-workspace"
    _insert_vectors(store, workspace, np.asarray([[1.0, 0.0], [0.0, 1.0]], dtype=np.float32))

    class _BusyQueryServices:
        def embed(self, *_args, **_kwargs):
            raise QueueFullError(
                "private provider token=do-not-return", reason="gpu_capacity_deferred", retryable=True,
            )

    store.services = _BusyQueryServices()
    result = store._search_uncached("fixture row", workspace, top_k=2, use_reranker=False)

    assert result["success"] is True
    assert result["degraded"] is True
    assert result["fallback"] == "bm25_fts"
    assert result["embedding_error_code"] == "gpu_capacity_deferred"
    assert result["embedding_retryable"] is True
    assert result["embedding_failure_kind"] == "QueueFullError"
    assert result["reason"] == "gpu_capacity_deferred"
    assert result["results"]
    assert "do-not-return" not in repr(result)


def test_mcp_rag_search_preserves_bounded_embedding_failure_metadata(tmp_path, monkeypatch):
    import asyncio
    from types import SimpleNamespace

    from local_ai_hub import mcp_server

    response = {
        "success": True,
        "workspace": "retry-metadata-workspace",
        "results": [],
        "degraded": True,
        "fallback": "bm25_fts",
        "retrieval_mode": "lexical_fallback",
        "lexical_backend": "fts5",
        "reason": "gpu_capacity_deferred",
        "embedding_error_code": "gpu_capacity_deferred",
        "embedding_retryable": True,
        "embedding_failure_kind": "QueueFullError",
    }
    monkeypatch.setattr(mcp_server, "FEATURES", SimpleNamespace(rag=True, reranking_enabled=False))
    monkeypatch.setattr(mcp_server.CLIENT, "post", lambda *_args, **_kwargs: response)
    monkeypatch.setattr(mcp_server, "_record_tool_accounting", lambda **_kwargs: None)

    content, structured = asyncio.run(mcp_server.mcp.call_tool("local_ai_rag", {
        "action": "search", "root": str(tmp_path), "workspace": "retry-metadata-workspace",
        "query": "fixture query", "max_response_tokens": 1024,
    }))

    assert content[0].text
    assert structured["success"] is True
    assert structured["embedding_error_code"] == "gpu_capacity_deferred"
    assert structured["embedding_retryable"] is True
    assert structured["embedding_failure_kind"] == "QueueFullError"


@pytest.mark.parametrize("error_code", [None, "reranker_load_timeout", "reranker_load_backoff"])
def test_cuda_reranker_failure_is_reported_with_deterministic_fallback(tmp_path, error_code):
    store = _store(tmp_path)
    workspace = "gpu-reranker-fallback-workspace"
    _insert_vectors(store, workspace, np.asarray([[1.0, 0.0], [0.8, 0.6]], dtype=np.float32))
    store.config["features"]["reranker"] = True

    class _UnavailableCudaReranker:
        active_device = "cuda"
        device = "cuda"

        def rerank(self, *_args, **_kwargs):
            return {"success": False, "error": "GPU admission unavailable", "results": [],
                    **({"error_code": error_code} if error_code else {})}

    store.reranker = _UnavailableCudaReranker()
    result = store._search_uncached("fixture", workspace, top_k=2, use_reranker=True)

    assert result["success"] is True
    assert result["results"]
    assert result["fallback"] == "heuristic_rerank"
    assert "reranker" in result["fallbacks"]
    assert "heuristic_rerank" in result["fallbacks"]
    assert result["reranked"] is False and result["degraded"] is True
    assert result["component_status"]["reranker"] == (error_code or "BACKEND_UNAVAILABLE")


@pytest.mark.parametrize("overrun", [False, True])
def test_optional_rerank_leaves_time_to_deliver_complete_search(tmp_path, monkeypatch, overrun):
    store = _store(tmp_path)
    workspace = "rerank-budget"
    _insert_vectors(store, workspace, np.asarray([[1.0, 0.0], [0.8, 0.6]], dtype=np.float32))
    store.config["features"]["reranker"] = True
    clock = [10.0]
    monkeypatch.setattr(time, "perf_counter", lambda: clock[0])
    cutoff = 15.0
    observed = []

    class SlowReranker:
        device = "cuda"

        def rerank(self, query, documents, *, deadline, **kwargs):
            observed.append(deadline)
            clock[0] = cutoff if overrun else deadline
            return {"success": False, "error_code": "deadline_exceeded", "timed_out": True}

    store.reranker = SlowReranker()
    result = store._search_uncached("fixture", workspace, top_k=2, semantic_only=True, deadline=cutoff)
    if overrun:
        assert not result["success"] and result["timed_out"] and not result["results"]
        assert result["component_status"]["stopped_at"] == "reranker"
    else:
        assert result["success"] and result["degraded"] and not result["reranked"]
        assert len(result["results"]) == 2
        assert result["component_status"]["reranker"] == "deadline_exceeded"
        assert "reranker" in result["fallbacks"]
    assert 10.0 < observed[0] < cutoff


def test_search_reports_unsettled_reranker_after_wait_expires(tmp_path, monkeypatch):
    from local_ai_hub.reranker import Reranker

    store = _store(tmp_path)
    workspace = "rerank-unsettled"
    _insert_vectors(store, workspace, np.asarray([[1.0, 0.0], [0.8, 0.6]], dtype=np.float32))
    store.config["features"]["reranker"] = True
    store.reranker = Reranker({"server": {"state_dir": str(tmp_path)}, "models": {"reranker_device": "cpu"}})
    started, release, finished = threading.Event(), threading.Event(), threading.Event()

    def slow_load(**kwargs):
        started.set()
        try:
            release.wait(5)
            return False
        finally:
            finished.set()

    monkeypatch.setattr(store.reranker, "_ensure_model", slow_load)
    try:
        result = store.search("fixture", workspace=workspace, top_k=2, semantic_only=True,
                              deadline=time.perf_counter() + 1.0)
        assert started.is_set() and not finished.is_set()
        assert not result["success"] and not result["results"]
        assert result["outcome_unknown"] and result["cleanup_unconfirmed"]
        assert result["terminal"] is False and result["retryable"] is False
    finally:
        release.set()
        assert finished.wait(5)


def test_search_retries_failed_reranker_then_caches_recovered_ranking(tmp_path, monkeypatch):
    store = _store(tmp_path)
    workspace = "rerank-recovery"
    _insert_vectors(store, workspace, np.asarray([[1.0, 0.0], [0.8, 0.6]], dtype=np.float32))
    store.config["features"]["reranker"] = True
    monkeypatch.setattr(store, "_embedding_space_cache_identity_known", lambda: True)
    monkeypatch.setattr(store, "_embedding_space_id", lambda result=None: "quality-space")

    class RecoveringReranker:
        device = "cpu"
        calls = 0

        def _cache_identity(self, **_kwargs):
            return "quality-reranker-v1"

        def rerank(self, *_args, **_kwargs):
            self.calls += 1
            if self.calls == 1:
                return {"success": False, "error": "model load failed"}
            return {"success": True, "results": [{"index": 1, "score": 0.99}]}

    store.reranker = RecoveringReranker()
    first, second, third = [
        store.search("fixture", workspace=workspace, top_k=1, semantic_only=True)
        for _ in range(3)
    ]
    assert first["fallback"] == "heuristic_rerank"
    assert second["reranked"] and second["results"][0]["chunk_no"] == 1
    assert third["search_cache"]["hit"] and third["results"] == second["results"]
    assert store.reranker.calls == 2


def test_fallback_embedding_reports_identity_of_backend_that_produced_vectors():
    class _Cache:
        def __init__(self):
            self.values = {}

        def get(self, key):
            return self.values.get(key)

        def get_many(self, keys):
            return {k: self.values[k] for k in keys if k in self.values}

        def set(self, key, value):
            self.values[key] = value

        def set_many(self, values):
            self.values.update(values)

    model = EmbeddingModel.__new__(EmbeddingModel)
    model.config = {
        "models": {
            "embedding": "primary-model",
            "embedding_dimension": 2,
            "embedding_revision": "test-revision",
        },
        "cache": {"embeddings": True},
    }
    model.model_name = "primary-model"
    model.backend = "auto"
    model.device = "cpu"
    model.active_backend = None
    model.active_device = "cpu"
    model._active_cache_identity = "ollama:primary-model"
    model._active_embedding_dimension = 2
    model._ollama_model_name = "primary-model"
    model._loaded_model_name = "fallback-model"
    model._loaded_model_revision = "test-revision"
    model._encoder_lock = threading.RLock()
    model._identity_dimension_lock = threading.Lock()
    model._dimensions_by_identity = {}
    model._model_provenance_lock = threading.Lock()
    model._model_provenance_by_identity = {}
    model._model_instance_epochs = {}
    model.cache = _Cache()
    model.cache_enabled = True
    model.batch_size = 32
    model._memory_hits = 0
    model._computed = 0
    model._batch_deduplicated = 0
    model._load_error = None
    model._execution_local = threading.local()
    model._encode_ollama = lambda _texts, **_kwargs: None
    model._auxiliary_ollama_runtime = type("Runtime", (), {"model_digest": lambda *_a, **_k: "a" * 64})()
    model._candidate_specs = lambda: [("sentence-transformers", "cpu")]

    def _encode_fallback(texts, **_kwargs):
        return [[1.0, 0.0] for _ in texts], "sentence-transformers"

    model._encode_st_batch = _encode_fallback
    result = model._encode_uncached(["fallback text"])

    fallback_identity = "sentence-transformers:cpu:fallback-model"
    assert result["backend"] == "sentence-transformers"
    assert result["embedding_space_id"] == model.embedding_space_id(fallback_identity)
    vector_entries = [
        entry
        for entry in model.cache.values.values()
        if isinstance(entry, dict) and "vector" in entry
    ]
    assert len(vector_entries) == 1
    assert vector_entries[0]["identity"] == fallback_identity


def test_subthreshold_query_embedding_returns_degraded_empty_results(tmp_path):
    store = _store(tmp_path)
    workspace = "zero-query-workspace"
    _insert_vectors(
        store,
        workspace,
        np.asarray([[1.0, 0.0], [0.0, 1.0]], dtype=np.float32),
    )

    class _ZeroQueryServices(_QueryServices):
        def embed(self, texts, *, query=False, **kwargs):
            if query:
                return {
                    **super().embed(texts, query=query, **kwargs),
                    "embeddings": [[1e-10, 0.0] for _ in texts],
                }
            return super().embed(texts, query=query, **kwargs)

    store.services = _ZeroQueryServices(2)
    result = store._search_uncached("zero query", workspace,  top_k=2, use_reranker=False)

    assert result["success"] is True
    assert result["results"] == []
    assert result["degraded"] is True
    assert result["fallback"] == "bm25_fts"
    assert result["reason"] == "invalid_query_embedding"


def test_public_search_does_not_cache_empty_lexical_fallback(tmp_path):
    store = _store(tmp_path)

    class _ZeroQueryServices(_QueryServices):
        space_id = "quality-space"

        def __init__(self, dimension: int):
            super().__init__(dimension)
            self.query_calls = 0

        def embed(self, texts, *, query=False, **kwargs):
            if query:
                self.query_calls += 1
                return {
                    **super().embed(texts, query=query, **kwargs),
                    "embeddings": [[1e-10, 0.0] for _ in texts],
                }
            return super().embed(texts, query=query, **kwargs)

    services = _ZeroQueryServices(2)
    store.services = services

    first = store.search("zero query", use_reranker=False, workspace="zero-query-cache")
    second = store.search("zero query", use_reranker=False, workspace="zero-query-cache")

    assert first["success"] is True
    assert first["results"] == second["results"] == []
    assert first["degraded"] is second["degraded"] is True
    assert first["reason"] == second["reason"] == "invalid_query_embedding"
    assert first["search_cache"]["hit"] is False
    assert second["search_cache"]["hit"] is False
    assert services.query_calls == 2



def test_numpy_vector_parse_skips_integer_overflow(tmp_path):
    store = _store(tmp_path)
    workspace = "overflow-workspace"
    with closing(store._connect()) as con:
        con.execute(
            "INSERT INTO chunks(workspace,path,chunk_no,content_hash,text,embedding,embedding_space) VALUES(?,?,?,?,?,?,?)",
            (workspace, "src/overflow.py", 0, "overflow", "oversized vector", json.dumps([10 ** 1000, 0]), "quality-space"),
        )
        con.commit()
    _register_files(store, workspace, ["src/overflow.py"])

    result = store._search_uncached("overflow query", workspace,  top_k=1, use_reranker=False)
    assert result["success"] is True
    assert result["results"]
    assert np.isfinite(result["results"][0]["embedding_score"])


def test_equal_scores_use_semantic_path_order_not_row_order(tmp_path):
    store = _store(tmp_path)
    workspace = "tie-workspace"
    with closing(store._connect()) as con:
        con.executemany(
            "INSERT INTO chunks(workspace,path,chunk_no,content_hash,text,embedding,embedding_space) VALUES(?,?,?,?,?,?,?)",
            [
                (workspace, path, 0, f"hash-{path}", "same content", sqlite3.Binary(np.asarray([1.0, 0.0], dtype=np.float32).tobytes()), "quality-space")
                for path in ("z-last.py", "m-middle.py", "a-first.py")
            ],
        )
        con.commit()
    _register_files(store, workspace, ["z-last.py", "m-middle.py", "a-first.py"])

    result = store._search_uncached("no-match-query", workspace,  top_k=3, use_reranker=False)
    assert [row["path"] for row in result["results"]] == ["a-first.py", "m-middle.py", "z-last.py"]


def test_configured_candidate_count_has_hard_upper_bound(tmp_path):
    store = _store(tmp_path)
    store.config["rag"]["rerank_candidates"] = 100_000
    workspace = "bounded-workspace"
    vectors = np.zeros((600, 2), dtype=np.float32)
    vectors[:, 0] = 1.0
    _insert_vectors(store, workspace,  vectors)

    result = store._search_uncached("no-match-query", workspace,  top_k=600, use_reranker=False)
    assert len(result["results"]) <= 512


@pytest.mark.parametrize(
    ("dimension", "configured_batch_size", "expected_batch_size"),
    [(2, None, 512), (2, 8192, 8192), (384, 8192, 2730)],
)
def test_search_uses_larger_bounded_vector_batches_when_configured(
    tmp_path, monkeypatch, dimension, configured_batch_size, expected_batch_size
):
    store = _store(tmp_path, dimension)
    workspace = "larger-batch-workspace"
    vector = np.zeros(dimension, dtype=np.float32)
    vector[0] = 1.0
    _insert_vectors(store, workspace,  vector.reshape(1, -1))
    if configured_batch_size is not None:
        store.config["rag"]["search_batch_size"] = configured_batch_size
    fetch_sizes = []
    connect = store._connect

    class _Cursor:
        def __init__(self, cursor):
            self._cursor = cursor

        def fetchmany(self, size):
            fetch_sizes.append(size)
            return self._cursor.fetchmany(size)

        def close(self):
            self._cursor.close()

        def __getattr__(self, name):
            return getattr(self._cursor, name)

    class _Connection:
        def __init__(self, connection):
            self._connection = connection

        def execute(self, sql, *args):
            cursor = self._connection.execute(sql, *args)
            if "SELECT chunks.path, chunks.chunk_no, chunks.embedding, chunks.content_hash FROM chunks AS chunks" in sql:
                return _Cursor(cursor)
            return cursor

        def close(self):
            self._connection.close()

        def commit(self):
            self._connection.commit()

        def __getattr__(self, name):
            return getattr(self._connection, name)

    monkeypatch.setattr(store, "_connect", lambda: _Connection(connect()))

    result = store._search_uncached("larger batch", workspace,  top_k=1, use_reranker=False)

    assert result["success"] is True
    assert fetch_sizes and max(fetch_sizes) == expected_batch_size


@pytest.mark.parametrize("cancelled", [False, True])
def test_stopped_vector_scan_skips_metadata_and_partial_ranking(tmp_path, monkeypatch, cancelled):
    from local_ai_hub import rag_retrieval

    store = _store(tmp_path)
    workspace = "interrupted-vector-scan"
    store.config["rag"]["search_batch_size"] = 32
    _insert_vectors(store, workspace, np.ones((64, 2), dtype=np.float32))
    stop = threading.Event()
    score = rag_retrieval._fine_cosine_scores
    limit_reached = rag_retrieval._search_limit_reached

    def score_one_page(matrix, vector):
        assert not stop.is_set()
        stop.set()
        return score(matrix, vector)

    monkeypatch.setattr(rag_retrieval, "_fine_cosine_scores", score_one_page)
    monkeypatch.setattr(rag_retrieval, "_search_limit_reached",
                        lambda deadline, event: stop.is_set() or limit_reached(deadline, event))
    monkeypatch.setattr(store, "_workspace_has_stale_vectors",
                        lambda *_: pytest.fail("metadata scan after stop"))
    result = store._search_uncached("query", workspace, semantic_only=True,
                                    deadline=time.perf_counter() + 5,
                                    cancel_event=stop if cancelled else None)
    assert result["success"] is False and result["results"] == []
    assert result["cancelled"] is cancelled
    assert result["timed_out"] is not cancelled
    assert result["fallback"] == ("cancelled" if cancelled else "deadline_exceeded")
    assert result["component_status"]["stopped_at"] == "vector_scan"


def test_vector_pages_seek_without_rescanning_earlier_chunks(tmp_path, monkeypatch):
    store = _store(tmp_path)
    store.config["rag"]["search_batch_size"] = 33
    connect = store._connect
    steps = 0

    def count_steps():
        nonlocal steps
        steps += 1
        return 0

    def instrumented_connect():
        con = connect()
        con.set_progress_handler(count_steps, 100)
        return con

    monkeypatch.setattr(store, "_connect", instrumented_connect)
    costs = []
    for size in (1024, 4096):
        workspace = f"seek-{size}"
        vectors = np.tile(np.array([0.0, 1.0], dtype=np.float32), (size, 1))
        vectors[-1] = [1.0, 0.0]
        _insert_vectors(store, workspace, vectors)
        steps = 0
        result = store._search_uncached("seek", workspace, top_k=1, use_reranker=False)
        assert result["success"] is True
        assert result["results"][0]["content_hash"] == f"hash-{size - 1}"
        costs.append(steps)
    # Four times the data should need roughly four times the SQLite
    # instructions. A prefix rescan per page approaches sixteen times.
    assert 0 < costs[1] < 7 * costs[0]


def test_vector_cursor_closes_before_scoring_and_after_search(tmp_path, monkeypatch):
    import local_ai_hub.rag as rag_module

    store = _store(tmp_path)
    _insert_vectors(store, "cursor-workspace", np.asarray([[1.0, 0.0]], dtype=np.float32))
    state = {"cursor": None, "cursor_open_during_dot": False, "fetches": 0}
    real_dot = np.dot

    class _Cursor:
        def __init__(self, cursor):
            self._cursor = cursor
            self.closed = False
            state["cursor"] = self

        def fetchmany(self, size):
            state["fetches"] += 1
            return self._cursor.fetchmany(size)

        def close(self):
            self.closed = True
            self._cursor.close()

        def __getattr__(self, name):
            return getattr(self._cursor, name)

    class _Connection:
        def __init__(self, connection):
            self._connection = connection

        def execute(self, sql, *args):
            cursor = self._connection.execute(sql, *args)
            if "SELECT chunks.path, chunks.chunk_no, chunks.embedding, chunks.content_hash FROM chunks AS chunks" in sql:
                return _Cursor(cursor)
            return cursor

        def close(self):
            self._connection.close()

        def commit(self):
            self._connection.commit()

        def __getattr__(self, name):
            return getattr(self._connection, name)

    connect = store._connect
    monkeypatch.setattr(store, "_connect", lambda: _Connection(connect()))

    def checked_dot(*args, **kwargs):
        state["cursor_open_during_dot"] = bool(state["cursor"] and not state["cursor"].closed)
        return real_dot(*args, **kwargs)

    monkeypatch.setattr(np, "dot", checked_dot)
    result = store._search_uncached("cursor query", "cursor-workspace", top_k=1, use_reranker=False)
    assert result["success"] is True
    assert state["cursor_open_during_dot"] is False
    assert state["fetches"] >= 2
    assert state["cursor"].closed is True


def test_retrieval_latency_and_peak_memory_baseline(tmp_path, monkeypatch):
    if os.environ.get("RAG_BENCHMARK") != "1":
        import pytest
        pytest.skip("set RAG_BENCHMARK=1 to run bounded retrieval latency and memory measurements")

    dimension = 384
    workspace = "benchmark-workspace"
    metrics = []
    corpus_counts = (1024, 8192, 16384)
    for count in corpus_counts:
        store = _store(tmp_path / str(count), dimension)
        rng = np.random.default_rng(41)
        vectors = rng.standard_normal((count, dimension), dtype=np.float32)
        vectors[0] = 0.0
        vectors[0, 0] = 1.0
        store = _store(tmp_path / str(count), dimension)
        _insert_vectors(store, workspace,  vectors)

        configured_batch_size = max(32, int(store.config.get("rag", {}).get("search_batch_size", 512)))
        batch_sizes = (configured_batch_size,)
        for batch_size in batch_sizes:
            store.config["rag"]["search_batch_size"] = batch_size
            samples_ms = []
            peak_bytes = 0
            sample_count = 3
            for _ in range(2):
                warmup = store._search_uncached("benchmark query", workspace,  top_k=8, use_reranker=False)
                assert warmup["success"] is True
                assert warmup["results"][0]["chunk_no"] == 0
            for _ in range(sample_count):
                started = time.perf_counter()
                result = store._search_uncached("benchmark query", workspace,  top_k=8, use_reranker=False)
                samples_ms.append((time.perf_counter() - started) * 1000.0)
                assert result["success"] is True
                assert result["results"][0]["chunk_no"] == 0
            for _ in range(sample_count):
                tracemalloc.start()
                memory_result = store._search_uncached("benchmark query", workspace,  top_k=8, use_reranker=False)
                _, sample_peak = tracemalloc.get_traced_memory()
                tracemalloc.stop()
                peak_bytes = max(peak_bytes, sample_peak)
                assert memory_result["success"] is True
                assert memory_result["results"][0]["chunk_no"] == 0
        configured_batch_size = max(32, int(store.config.get("rag", {}).get("search_batch_size", 512)))
        real_dot = np.dot
        scoring_batch_rows = []

        def observe_dot(matrix, query):
            if (
                getattr(matrix, "ndim", None) == 2
                and matrix.shape[1] == dimension
                and tuple(getattr(query, "shape", ())) == (dimension,)
            ):
                scoring_batch_rows.append(int(matrix.shape[0]))
            return real_dot(matrix, query)

        monkeypatch.setattr(np, "dot", observe_dot)
        probe = store._search_uncached("benchmark query", workspace,  top_k=8, use_reranker=False)
        monkeypatch.setattr(np, "dot", real_dot)
        assert probe["success"] is True
        assert probe["results"][0]["chunk_no"] == 0
        assert scoring_batch_rows
        assert sum(scoring_batch_rows) == count
        assert max(scoring_batch_rows) <= configured_batch_size

        ordered_samples = sorted(samples_ms)
        p95_sample = ordered_samples[max(0, math.ceil(0.95 * len(ordered_samples)) - 1)]
        metrics.append({
            "chunks": count,
            "search_batch_size": configured_batch_size,
            "median_ms": round(float(np.median(samples_ms)), 3),
            "p95_ms": round(float(p95_sample), 3),
            "peak_traced_mib": round(peak_bytes / (1024 * 1024), 3),
            "measured_samples": len(samples_ms),
            "peak_memory_samples": len(samples_ms),
            "scoring_batches": len(scoring_batch_rows),
            "max_scoring_batch_rows": max(scoring_batch_rows),
            "scored_chunks": sum(scoring_batch_rows),
        })

    assert len(metrics) == len(corpus_counts)
    assert [int(row["chunks"]) for row in metrics] == list(corpus_counts)
    for row in metrics:
        assert row["measured_samples"] == 3
        assert row["peak_memory_samples"] == 3
        assert row["scored_chunks"] == row["chunks"]
        assert row["max_scoring_batch_rows"] <= row["search_batch_size"]
        assert math.isfinite(float(row["median_ms"])) and float(row["median_ms"]) >= 0.0
        assert math.isfinite(float(row["p95_ms"])) and float(row["p95_ms"]) >= float(row["median_ms"])
        assert math.isfinite(float(row["peak_traced_mib"])) and float(row["peak_traced_mib"]) >= 0.0

    receipt = {
        "schema_version": 1,
        "benchmark": "rag_retrieval_latency_and_peak_memory",
        "corpus_counts": list(corpus_counts),
        "dimension": dimension,
        "dtype": "float32",
        "search_batch_sizes": sorted({int(row["search_batch_size"]) for row in metrics}),
        "measured_samples_per_corpus": 3,
        "peak_memory_samples_per_corpus": 3,
        "complexity_guard": "each corpus row is scored once in dot-product batches bounded by search_batch_size",
        "metrics": metrics,
    }
    receipt_path = Path(os.environ.get(
        "RAG_BENCHMARK_RECEIPT", str(tmp_path / "rag-benchmark-receipt.json")
    ))
    receipt_path.parent.mkdir(parents=True, exist_ok=True)
    receipt_path.write_text(json.dumps(receipt, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print("RAG_BENCHMARK_RECEIPT=" + str(receipt_path))
    print("RAG_BENCHMARK=" + json.dumps(metrics, sort_keys=True))


def test_hybrid_fts_uses_same_bounded_candidate_budget(tmp_path, monkeypatch):
    store = _store(tmp_path)
    workspace = "hybrid-budget"
    # Forty real FTS5 matches with unique lexical scores; rank 20 is absent
    # at budget 16 but must be eligible at 32. Semantic vectors are synthetic.
    paths = [f"src/{i:02d}.py" for i in range(40)]
    with closing(store._connect()) as con:
        for i, path in enumerate(paths):
            text = "needle " + "padding " * i
            vector = np.asarray([1.0, 0.0], dtype=np.float32)
            con.execute(
                "INSERT INTO chunks(workspace,path,chunk_no,content_hash,text,embedding,embedding_space) "
                "VALUES(?,?,?,?,?,?,?)",
                (workspace, path, 0, f"hash-{i}", text, sqlite3.Binary(vector.tobytes()), "quality-space"),
            )
            con.execute("INSERT INTO chunk_fts(workspace,path,chunk_no,text) VALUES(?,?,?,?)",
                        (workspace, path, 0, text))
        con.commit()
    _register_files(store, workspace, paths)
    actual_fts = store._search_fts_candidates
    full = actual_fts("needle", workspace, 40, embedding_space="quality-space")
    assert full["status"] == "MATCHES_FOUND"
    assert len(full["candidates"]) == 40
    twentieth = full["candidates"][19]["path"]
    observed = []

    def capture(query, workspace, limit, *args, **kwargs):
        result = actual_fts(query, workspace, limit, *args, **kwargs)
        observed.append((limit, [candidate["path"] for candidate in result["candidates"]]))
        return result

    monkeypatch.setattr(store, "_search_fts_candidates", capture)
    for configured, expected in [(16, 16), (32, 32), (100_000, 512)]:
        store.config["rag"]["rerank_candidates"] = configured
        result = store._search_uncached("needle", workspace, top_k=expected, use_reranker=False)
        assert result["success"] is True and result["hybrid"] is True
        assert observed[-1] == (expected, [c["path"] for c in full["candidates"][:expected]])
        assert len(result["results"]) <= expected
        assert (twentieth in observed[-1][1]) is (expected >= 20)


def test_opt_in_rag_reranks_full_candidate_windows_without_replacing_evidence(tmp_path):
    from local_ai_hub.reranker_contracts import WINDOW_PROTOCOL

    store = _store(tmp_path)
    store.config["features"]["reranker"] = True
    workspace = "window-provenance"
    text = "x" * 180 + " answer"
    path = "src/long.py"
    with closing(store._connect()) as con:
        con.execute("INSERT INTO chunks(workspace,path,chunk_no,content_hash,text,embedding,embedding_space) VALUES(?,?,?,?,?,?,?)",
                    (workspace, path, 0, "raw-hash", text, sqlite3.Binary(np.asarray([1.0, 0.0], dtype=np.float32).tobytes()), "quality-space"))
        con.commit()
    _register_files(store, workspace, [path])

    class Rerank:
        active_device = "cpu"
        max_length = 128
        calls = []
        def rag_window_tokenizer(self):
            return self
        def rag_window_identity_matches(self):
            return True
        def encode(self, query, text_pair=None, add_special_tokens=True, truncation=False):
            return list(range(len(query) + len(text_pair or "") + 4))
        def __call__(self, value, **kwargs):
            return {"offset_mapping": [(i, i+1) for i in range(len(value))]}
        def rerank(self, query, documents, *, top_k, **kwargs):
            self.calls.append((documents, top_k))
            return {"success": True, "results": [{"index": i, "score": 1.0 if "answer" in d else 0.1} for i, d in enumerate(documents)]}

    rr = Rerank()
    store.reranker = rr
    before = store._search_uncached("query", workspace, top_k=1, use_reranker=True)
    assert before["reranked"] and rr.calls == [([text], 1)]
    assert "rerank_window" not in before["results"][0]
    store.config["rag"]["reranker_windowing"] = True
    after = store._search_uncached("query", workspace, top_k=1, use_reranker=True)
    assert after["reranked"] and len(rr.calls) == 2 and rr.calls[-1][1] is None
    assert len(rr.calls[-1][0]) > 1
    result = after["results"][0]
    assert result["text"] == text and result["content_hash"] == "raw-hash" and result["path"] == path
    winning = result["rerank_window"]
    assert winning["protocol"] == WINDOW_PROTOCOL and "answer" in text[winning["start_char"]:winning["end_char"]]
