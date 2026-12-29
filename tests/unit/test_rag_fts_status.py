from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path

from local_ai_hub.rag import RAGStore


def test_unavailable_fts_keeps_source_evidence_with_degraded_status(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    root.mkdir()
    (root / "bridge.py").write_text("def calibrate_telescope(): return 'saffron'\n", encoding="utf-8")
    store = RAGStore({"server": {"state_dir": str(tmp_path / "state")},
                      "features": {"rag": True, "local_models": False}})
    workspace = store.workspace_id(str(root))
    indexed = store.index_paths_step(str(root), workspace=workspace, paths=["bridge.py"])
    assert indexed["success"], indexed
    with closing(store._connect()) as con, con:
        con.execute("DROP TABLE chunk_fts")

    result = store.search("saffron", workspace=workspace, lexical_only=True, use_reranker=False)
    assert result["success"] and result["results"][0]["path"] == "bridge.py"
    assert result["component_status"]["fts"] == "FTS_UNAVAILABLE"
    assert result["lexical_backend"] == "token_overlap"
    assert result["fallback_used"] and result["degraded"]
    assert result["fully_indexed"] is False


def _store(db_path: Path, *, with_fts: bool) -> RAGStore:
    connection = sqlite3.connect(db_path)
    connection.execute(
        "CREATE TABLE chunks(workspace TEXT, path TEXT, chunk_no INTEGER, text TEXT, content_hash TEXT, embedding_space TEXT)"
    )
    if with_fts:
        connection.execute(
            "CREATE VIRTUAL TABLE chunk_fts USING fts5(workspace UNINDEXED, path UNINDEXED, chunk_no UNINDEXED, text)"
        )
    connection.commit()
    connection.close()
    store = RAGStore.__new__(RAGStore)
    store._connect = lambda: sqlite3.connect(db_path)
    return store


def test_valid_empty_fts_index_is_distinct_from_unavailable_index(tmp_path: Path) -> None:
    empty = _store(tmp_path / "empty.sqlite", with_fts=True)
    unavailable = _store(tmp_path / "missing.sqlite", with_fts=False)

    assert empty._search_fts_candidates("alpha beta", "workspace")["status"] == "MATCHES_EMPTY"
    assert unavailable._search_fts_candidates("alpha beta", "workspace")["status"] == "FTS_UNAVAILABLE"


def test_fts_search_returns_typed_matches(tmp_path: Path) -> None:
    store = _store(tmp_path / "matches.sqlite", with_fts=True)
    connection = sqlite3.connect(tmp_path / "matches.sqlite")
    try:
        connection.execute(
            "INSERT INTO chunks VALUES(?, ?, ?, ?, ?, ?)",
            ("workspace", "src/example.py", 0, "alpha beta content", "hash", "space"),
        )
        connection.execute(
            "INSERT INTO chunk_fts VALUES(?, ?, ?, ?)",
            ("workspace", "src/example.py", 0, "alpha beta content"),
        )
        connection.commit()
    finally:
        connection.close()

    result = store._search_fts_candidates("alpha beta", "workspace")

    assert result["status"] == "MATCHES_FOUND"
    assert result["candidates"][0]["path"] == "src/example.py"
    assert result["candidates"][0]["content_hash"] == "hash"


def test_fts_failure_classifier_preserves_failure_category() -> None:
    assert RAGStore._fts_error_status(sqlite3.OperationalError("database is locked")) == "FTS_TIMEOUT/LOCKED"
    assert RAGStore._fts_error_status(sqlite3.DatabaseError("database disk image is malformed")) == "FTS_INDEX_CORRUPT"
    assert RAGStore._fts_error_status(sqlite3.OperationalError("fts5 syntax error")) == "FTS_QUERY_INVALID"


def test_fts_candidates_use_rank_order_without_temporary_sort(tmp_path: Path) -> None:
    db = tmp_path / "rank.sqlite"
    store = _store(db, with_fts=True)
    statements = []

    def connect():
        connection = sqlite3.connect(db)
        connection.set_trace_callback(statements.append)
        return connection

    store._connect = connect
    store._search_fts_candidates("alpha beta", "workspace", limit=3)
    query = next(sql for sql in statements if sql.lstrip().startswith("SELECT c.path"))
    with closing(sqlite3.connect(db)) as connection:
        plan = list(connection.execute("EXPLAIN QUERY PLAN " + query))
    assert "ORDER BY chunk_fts.rank" in query
    assert not any("TEMP B-TREE FOR ORDER BY" in row[3] for row in plan)
