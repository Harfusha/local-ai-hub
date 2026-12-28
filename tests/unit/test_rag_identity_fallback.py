from contextlib import closing

import pytest

from local_ai_hub.rag import RAGStore


class _Embedding:
    def embed(self, *_args, **_kwargs):
        return {"success": True, "embeddings": [[1.0, 0.0]]}


@pytest.mark.parametrize("semantic_only", [False, True])
@pytest.mark.parametrize("public", [False, True])
def test_incompatible_document_space_keeps_lexical_search(tmp_path, monkeypatch, semantic_only, public):
    store = RAGStore({
        "server": {"state_dir": str(tmp_path / "state")},
        "models": {}, "cpu_retrieval": {}, "workspace_cache": {},
        "rag": {"extensions": [".py"], "ignore_dirs": []},
        "features": {"reranker": False},
    }, _Embedding(), None)
    with closing(store._connect()) as con:
        con.execute(
            "INSERT INTO chunks(workspace,path,chunk_no,content_hash,text,embedding,embedding_space) "
            "VALUES(?,?,?,?,?,?,?)",
            ("work", "a.py", 0, "hash", "needle example", "[1,0]", "old-space"),
        )
        con.execute(
            "INSERT INTO chunk_fts(workspace,path,chunk_no,text) VALUES(?,?,?,?)",
            ("work", "a.py", 0, "needle example"),
        )
        con.commit()
    monkeypatch.setattr(store, "_embedding_retrieval_route", lambda *_a, **_k: {"model": "new"})
    monkeypatch.setattr(store, "_embedding_route_matches", lambda *_a: True)
    monkeypatch.setattr(store, "_qualified_document_routes_for_query", lambda *_a, **_k: ((), None, True))
    if public:
        result = store.search("needle", workspace="work", use_reranker=False, semantic_only=semantic_only)
    else:
        result = store._search_uncached("needle", "work", use_reranker=False, semantic_only=semantic_only)
    assert result["degraded"] is True
    assert result["reindex_required"] is True
    assert result["embedding_error_code"] == "document_embedding_identity_mismatch"
    if semantic_only:
        assert result["results"] == []
    else:
        assert result["retrieval_mode"] == "lexical_fallback"
        assert [row["path"] for row in result["results"]] == ["a.py"]


def test_http_search_falls_back_to_real_lexical_index(tmp_path, monkeypatch):
    import json
    import threading
    from urllib.error import HTTPError
    from urllib.request import Request, urlopen

    from local_ai_hub.app import LocalAIApp
    from local_ai_hub import http_server

    root = tmp_path / "project"
    root.mkdir()
    config = tmp_path / "config.toml"
    config.write_text(
        '[local_ai_hub]\nconfig_schema_version = 1\n'
        + '[server]\nbind = "127.0.0.1"\nport = 39131\nstate_dir = '
        + json.dumps(str(tmp_path / "state"))
        + '\n[ollama]\nenabled = false\n[smart_ollama]\nenabled = false\n'
        + '[observability]\nenabled = false\n[background_gpu]\nenabled = false\n'
        + '[preprocessing]\nenabled = false\n[prewarm]\nenabled = false\n'
        + '[security]\nallowed_roots = [' + json.dumps(str(root)) + ']\n',
        encoding="utf-8",
    )
    app = LocalAIApp(str(config))
    server = None
    thread = None
    try:
        store = app.rag.legacy_store
        store._sync_workspace_project_policy_identity(root, "work", None)
        store.require_workspace_root(workspace="work", root=str(root))
        with closing(store._connect()) as con:
            con.execute(
                "INSERT INTO chunks(workspace,path,chunk_no,content_hash,text,embedding,embedding_space) "
                "VALUES(?,?,?,?,?,?,?)",
                ("work", "a.py", 0, "hash", "needle example", "[1,0]", "old-space"),
            )
            con.execute(
                "INSERT INTO chunk_fts(workspace,path,chunk_no,text) VALUES(?,?,?,?)",
                ("work", "a.py", 0, "needle example"),
            )
            con.commit()
        monkeypatch.setattr(store.services, "embed", _Embedding().embed)
        monkeypatch.setattr(store, "_embedding_retrieval_route", lambda *_a, **_k: {"model": "new"})
        monkeypatch.setattr(store, "_embedding_route_matches", lambda *_a: True)
        monkeypatch.setattr(store, "_qualified_document_routes_for_query", lambda *_a, **_k: ((), None, True))
        monkeypatch.setattr(http_server, "APP", app)
        server = http_server.LocalAIHTTPServer(("127.0.0.1", 0), http_server.Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        request = Request(
            "http://127.0.0.1:%s/api/rag/search" % server.server_address[1],
            data=json.dumps({"root": str(root), "workspace": "work", "query": "needle"}).encode(),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urlopen(request, timeout=10) as response:
                result = json.load(response)
        except HTTPError as exc:
            pytest.fail(exc.read().decode("utf-8", "replace"))
        assert result["success"] is True, result
        assert result["semantic_fallback_used"] is True, result
        assert result["reindex_required"] is True
        assert [row["path"] for row in result["results"]] == ["a.py"]
    finally:
        if server is not None:
            server.shutdown()
            server.server_close()
        if thread is not None:
            thread.join(timeout=5)
        app.close()
