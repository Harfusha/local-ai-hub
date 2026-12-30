from contextlib import closing

from test_rag_vector_scan_timing import make_store


def test_unscoped_rowid_scan_keeps_ties_and_filters(tmp_path, monkeypatch):
    store, workspace = make_store(tmp_path, monkeypatch)
    with closing(store._connect()) as con, con:
        # Descending rowids reverse path order across batches.
        con.execute("UPDATE chunks SET embedding_space='other' WHERE path='file_000.py'")
        con.execute("DELETE FROM files WHERE path='file_001.py'")
        con.execute("INSERT INTO chunks(workspace,path,chunk_no,content_hash,text,embedding,embedding_space) "
                    "SELECT 'other-workspace',path,chunk_no,content_hash,text,embedding,embedding_space "
                    "FROM chunks WHERE path='file_002.py'")

    queries = []
    connect = store._connect

    def traced_connect():
        con = connect()
        con.set_trace_callback(queries.append)
        return con

    monkeypatch.setattr(store, "_connect", traced_connect)
    result = store._search_uncached("synthetic query", workspace, top_k=16,
                                    semantic_only=True, embedding_language="en")
    assert result["success"], result
    assert [row["path"] for row in result["results"]] == [f"file_{i:03}.py" for i in range(2, 18)]
    assert result["vector_scan_timing"]["rows_fetched"] == 63
    assert any("INDEXED BY idx_chunks_workspace" in sql and "chunks.rowid <" in sql for sql in queries)


def test_scoped_scan_keeps_path_keyset(tmp_path, monkeypatch):
    store, workspace = make_store(tmp_path, monkeypatch)
    queries = []
    connect = store._connect

    def traced_connect():
        con = connect()
        con.set_trace_callback(queries.append)
        return con

    monkeypatch.setattr(store, "_connect", traced_connect)
    result = store._search_uncached("synthetic query", workspace, top_k=16,
                                    scope_path="file_003.py", semantic_only=True, embedding_language="en")
    assert result["success"], result
    assert [row["path"] for row in result["results"]] == ["file_003.py"]
    assert not any("INDEXED BY idx_chunks_workspace" in sql for sql in queries)
