from contextlib import closing
import time
import sqlite3
import threading

import numpy as np
import pytest

from local_ai_hub import rag_retrieval
from local_ai_hub.rag import RAGStore


class FixtureEmbedding:
    def embed(self, texts, **_kwargs):
        return {
            "success": True, "embedding_space_id": "fixture-space",
            "space_id": "fixture-space", "model": "fixture-model",
            "backend": "fixture-backend", "device": "cpu",
            "model_digest": "a" * 64, "embeddings": [[1.0, 0.0, 0.0] for _ in texts],
        }


def make_store(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "local_ai_hub.model_capability_matrix.current_embedding_retrieval_route",
        lambda _cfg, *, operation, language=None, **_kwargs: {
            "operation": operation, "language": language, "model": "fixture-model",
            "backend": "fixture-backend", "device": "cpu", "model_digest": "a" * 64,
        },
    )
    store = RAGStore(
        {"server": {"state_dir": str(tmp_path / "state")},
         "models": {"embedding": "fixture-model", "embedding_dimension": 3},
         "rag": {"hybrid_candidates": 16, "search_batch_size": 32,
                 "dedup_near_duplicates": False}},
        services=FixtureEmbedding(),
    )
    workspace = "fixture-workspace"
    route = store._document_route_id(store._embedding_retrieval_route("document", language="en"))
    vector = sqlite3.Binary(np.array([1.0, 0.0, 0.0], dtype=np.float32).tobytes())
    with closing(store._connect()) as con, con:
        con.executemany(
            "INSERT INTO files(workspace,path,mtime_ns,size,content_hash,source_hash,language,route_id,chunk_count) VALUES(?,?,?,?,?,?,?,?,?)",
            [(workspace, f"file_{i:03}.py", 1, 1, str(i), str(i), "en", route, 1) for i in range(65)],
        )
        con.executemany(
            "INSERT INTO chunks(workspace,path,chunk_no,content_hash,text,embedding,embedding_space) VALUES(?,?,?,?,?,?,?)",
            [(workspace, f"file_{i:03}.py", 0, str(i), "fixture", vector, "fixture-space") for i in range(65)],
        )
    return store, workspace


def test_vector_scan_reports_batch_timings(tmp_path, monkeypatch):
    store, workspace = make_store(tmp_path, monkeypatch)
    result = store._search_uncached("synthetic query", workspace, top_k=16,
                                    semantic_only=True, embedding_language="en")
    assert result["success"], result
    timing = result["vector_scan_timing"]
    assert timing["rows_fetched"] == 65
    assert timing["fetch_batches"] == 4  # Includes the final empty fetch.
    assert timing["sql_fetch_seconds"] >= 0
    assert timing["decode_score_seconds"] >= 0


@pytest.mark.parametrize("cancelled", [False, True])
@pytest.mark.parametrize("file_scan", [False, True])
def test_stopped_scan_keeps_partial_timing_without_partial_results(tmp_path, monkeypatch, cancelled, file_scan):
    monkeypatch.setattr(rag_retrieval, "_FILE_DRIVEN_SCAN_MIN_CHUNKS", 1 if file_scan else 8192)
    store, workspace = make_store(tmp_path, monkeypatch)
    stop = threading.Event()
    score = rag_retrieval._fine_cosine_scores
    limit_reached = rag_retrieval._search_limit_reached

    def stop_after_batch(*args, **kwargs):
        result = score(*args, **kwargs)
        stop.set()
        return result

    def simulated_deadline(deadline, cancel_event):
        return (not cancelled and stop.is_set()) or limit_reached(deadline, cancel_event)

    monkeypatch.setattr(rag_retrieval, "_fine_cosine_scores", stop_after_batch)
    monkeypatch.setattr(rag_retrieval, "_search_limit_reached", simulated_deadline)
    result = store._search_uncached("synthetic query", workspace, top_k=16,
                                    semantic_only=True, embedding_language="en",
                                    deadline=time.perf_counter() + 60,
                                    cancel_event=stop if cancelled else None)
    assert result["cancelled"] is cancelled and result["timed_out"] is not cancelled
    assert result["results"] == []
    assert result["component_status"]["stopped_at"] == "vector_scan"
    timing = result["vector_scan_timing"]
    assert timing["rows_fetched"] == 32
    assert timing["fetch_batches"] == 1
    assert timing["decode_score_seconds"] >= 0


def test_file_driven_scan_matches_rowid_scan_and_uses_indexed_seeks(tmp_path, monkeypatch):
    store, workspace = make_store(tmp_path, monkeypatch)
    with closing(store._connect()) as con, con:
        con.execute("UPDATE files SET route_id='unqualified' WHERE path='file_003.py'")
        con.execute("UPDATE chunks SET embedding_space='other' WHERE path='file_004.py'")
    monkeypatch.setattr(rag_retrieval, "_FILE_DRIVEN_SCAN_MIN_CHUNKS", 8192)
    baseline = store._search_uncached("synthetic query", workspace, top_k=16,
                                     semantic_only=True, embedding_language="en")
    queries = []
    connect = store._connect

    def traced_connect(*args, **kwargs):
        con = connect(*args, **kwargs)
        con.set_trace_callback(queries.append)
        return con

    monkeypatch.setattr(store, "_connect", traced_connect)
    monkeypatch.setattr(rag_retrieval, "_FILE_DRIVEN_SCAN_MIN_CHUNKS", 1)
    result = store._search_uncached("synthetic query", workspace, top_k=16,
                                   semantic_only=True, embedding_language="en")
    assert result["success"] and baseline["success"]
    assert result["results"] == baseline["results"]
    assert result["vector_scan_timing"]["rows_fetched"] == 63
    scans = [sql for sql in queries if "CROSS JOIN chunks AS chunks" in sql]
    assert len(scans) == 1  # One statement streams all batches.
    assert result["vector_scan_timing"]["fetch_batches"] == 3
    assert "ORDER BY f.path, chunks.chunk_no" in scans[0]
    with closing(connect()) as con:
        con.execute("CREATE TEMP TABLE rag_qualified_document_routes "
                    "(language TEXT, route_id TEXT, PRIMARY KEY(language,route_id)) WITHOUT ROWID")
        plan = list(con.execute("EXPLAIN QUERY PLAN " + scans[0]))
    assert any("idx_chunks_embedding_space" in row[3] for row in plan)
    assert not any("TEMP B-TREE FOR ORDER BY" in row[3] for row in plan)
