from local_ai_hub.rag import RAGStore


def test_search_cache_tracks_verified_reranker_identity(tmp_path, monkeypatch):
    from types import SimpleNamespace

    root = tmp_path / "workspace"
    root.mkdir()
    store = RAGStore({"server": {"state_dir": str(tmp_path / "state")},
                      "rag": {"db_path": str(tmp_path / "rag.sqlite3")}})
    store._init_db()
    store.ingest_document(root=str(root), workspace="alpha", title="fixture", content="violet orchard")
    identity = [None]
    store.reranker = SimpleNamespace(enabled=True, _cache_identity=lambda **kw: identity[0])
    original = store._search_uncached
    calls = []

    def search_uncached(*args, **kwargs):
        calls.append(True)
        args = list(args)
        args[3] = False  # Exercise real lexical retrieval without loading a model.
        return original(*args, **kwargs)

    monkeypatch.setattr(store, "_search_uncached", search_uncached)
    def search():
        result = store.search("violet orchard", workspace="alpha", lexical_only=True)
        assert result["success"] and result["results"]
        return result

    search()
    search()
    assert len(calls) == 2  # Unknown runtime identity cannot be cached.
    identity[0] = "verified-a"
    search()
    search()
    assert len(calls) == 3
    identity[0] = "verified-b"
    search()
    assert len(calls) == 4
    # A model becoming available during computation must not trigger a second
    # inference for the same request or cache under the previous identity.
    def transition(*args, **kwargs):
        identity[0] = "verified-d"
        return search_uncached(*args, **kwargs)

    monkeypatch.setattr(store, "_search_uncached", transition)
    identity[0] = "verified-c"
    search()
    assert len(calls) == 5
    identity[0] = "verified-c"
    search()
    assert len(calls) == 6
    store.reranker = SimpleNamespace(enabled=True, _cache_identity=lambda **kw: "verified-e")
    search()
    assert len(calls) == 7
    search()
    assert len(calls) == 7



def test_lexical_document_lifecycle_is_workspace_bound(tmp_path):
    alpha, beta = tmp_path / "alpha", tmp_path / "beta"
    alpha.mkdir()
    beta.mkdir()
    store = RAGStore({
        "server": {"state_dir": str(tmp_path / "state")},
        "rag": {"db_path": str(tmp_path / "rag.sqlite3")},
    })
    store._init_db()

    def ingest(root, workspace, content):
        return store.ingest_document(root=str(root), workspace=workspace,
                                     title="fixture", content=content)

    def search(workspace, query):
        result = store.search(query, workspace=workspace, lexical_only=True, use_reranker=False)
        assert result["success"] is True
        return result["results"]

    assert ingest(alpha, "alpha", "violet orchard")['success'] is True
    assert ingest(beta, "beta", "copper glacier")['success'] is True
    assert search("alpha", "violet orchard")
    assert search("beta", "copper glacier")
    assert not search("beta", "violet orchard")

    conflict = ingest(beta, "alpha", "unauthorized binding")
    assert conflict["error_code"] == "rag_workspace_binding_conflict"
    assert ingest(alpha, "alpha", "silver meadow")["success"] is True
    assert not search("alpha", "violet orchard")
    assert search("alpha", "silver meadow")
    assert not search("alpha", "copper glacier")

    fallback = store.search("silver meadow", workspace="alpha", use_reranker=False)
    assert fallback["success"] is True and fallback["results"]
    assert fallback["degraded"] is True
    assert fallback["embedding_error_code"] == "embedding_backend_unavailable"
    semantic = store.search("silver meadow", workspace="alpha", semantic_only=True, use_reranker=False)
    assert semantic["success"] is False and not semantic["results"]

def _exercise_mcp_http_sqlite_document_lifecycle(tmp_path, monkeypatch, *, network=False):
    import asyncio
    import logging
    import threading
    from contextlib import nullcontext
    from types import SimpleNamespace

    from mcp.shared.memory import create_connected_server_and_client_session
    from local_ai_hub import client as client_module, http_server, mcp_server

    roots = [tmp_path / "alpha", tmp_path / "beta"]
    for root in roots:
        root.mkdir()
    config = {
        "server": {"state_dir": str(tmp_path / "state")},
        "security": {"allowed_roots": [str(root) for root in roots]},
        "rag": {"db_path": str(tmp_path / "rag.sqlite3")},
    }
    store = RAGStore(config)
    store._init_db()
    scheduler = SimpleNamespace(auxiliary_foreground=lambda _deadline: nullcontext(True))
    services = SimpleNamespace(_touch_project=lambda _root: None, scheduler=scheduler)
    app = SimpleNamespace(config=config, logger=logging.getLogger(__name__), rag=store,
                          telemetry=None, services=services)
    monkeypatch.setattr(http_server, "APP", app)
    server = http_server.LocalAIHTTPServer(("127.0.0.1", 0), http_server.Handler)
    server.daemon_threads = True
    monkeypatch.setattr(client_module, "load_config", lambda *a, **k: {
        "server": {"port": server.server_address[1]}})
    client = client_module.HubClient(auto_start=False)
    monkeypatch.setattr(mcp_server, "CLIENT", client)
    monkeypatch.setattr(mcp_server.FEATURES, "rag", True)
    monkeypatch.setattr(mcp_server.FEATURES, "reranking_enabled", False)
    monkeypatch.setattr(mcp_server._ACCOUNTING_REPORTER, "record", lambda _event: None)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    from contextlib import asynccontextmanager

    service = None
    if network:
        from local_ai_hub.mcp_http import HTTPMCPService
        service = HTTPMCPService(port=0)
        service.start()

    @asynccontextmanager
    async def connected_session():
        if not network:
            async with create_connected_server_and_client_session(mcp_server.mcp) as session:
                yield session
            return
        import httpx

        async with httpx.AsyncClient(timeout=15, trust_env=False) as transport:
            url = f"http://127.0.0.1:{service.port}/mcp"
            headers = {"Accept": "application/json, text/event-stream"}

            async def post(message):
                response = await transport.post(url, headers=headers, json=message)
                response.raise_for_status()
                return response

            response = await post({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                                   "params": {"protocolVersion": "2025-03-26", "capabilities": {},
                                              "clientInfo": {"name": "rag-test", "version": "1"}}})
            headers["Mcp-Session-Id"] = response.headers["mcp-session-id"]
            await post({"jsonrpc": "2.0", "method": "notifications/initialized"})

            class Session:
                async def call_tool(self, name, arguments):
                    response = await post({"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                                           "params": {"name": name, "arguments": arguments}})
                    result = response.json()["result"]
                    return SimpleNamespace(isError=result.get("isError", False),
                                           structuredContent=result.get("structuredContent"))

            try:
                yield Session()
            finally:
                await transport.delete(url, headers=headers)

    async def exercise():
        async with connected_session() as session:
            async def call(action, root, **kwargs):
                result = await session.call_tool("local_ai_rag", {
                    "action": action, "root": str(root), **kwargs})
                assert not result.isError, result
                return result.structuredContent

            for root, content in zip(roots, ["violet orchard", "copper glacier"]):
                result = await call("ingest_document", root, title="fixture", content=content)
                assert result["success"], result
            result = await call("search", roots[0], query="violet orchard")
            assert result["success"] and result["results"], result
            result = await call("search", roots[1], query="violet orchard")
            assert result["success"] and not result["results"], result
            result = await call("ingest_document", roots[0], title="fixture", content="silver meadow")
            assert result["success"], result
            result = await call("search", roots[0], query="silver meadow")
            assert result["success"] and result["results"], result

            diagram = roots[0] / "diagram.svg"
            diagram.write_text(
                '<svg xmlns="http://www.w3.org/2000/svg"><text>ultraviolet manifold</text></svg>',
                encoding="utf-8",
            )
            result = await call("ingest_diagram", roots[0], image_path=str(diagram), caption="fixture")
            assert result["success"] and result["diagram_content_mode"] == "svg_text_nodes", result
            result = await call("search", roots[0], query="ultraviolet manifold")
            assert result["success"] and any("diagram_" in row["path"] for row in result["results"]), result
            result = await call("search", roots[1], query="ultraviolet manifold")
            assert result["success"] and not result["results"], result

    try:
        asyncio.run(exercise())
    finally:
        if service is not None:
            service.stop()
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
        client.close()


def test_mcp_http_sqlite_document_lifecycle(tmp_path, monkeypatch):
    _exercise_mcp_http_sqlite_document_lifecycle(tmp_path, monkeypatch)


def test_network_mcp_http_sqlite_document_lifecycle(tmp_path):
    import os
    from pathlib import Path
    import subprocess
    import sys

    # The HTTP MCP server has a single lifespan per process.
    root = Path(__file__).resolve().parents[1]
    code = (
        "from pathlib import Path; import pytest, sys; "
        "from tests.test_rag_lexical_lifecycle import _exercise_mcp_http_sqlite_document_lifecycle; "
        "patch = pytest.MonkeyPatch(); "
        "_exercise_mcp_http_sqlite_document_lifecycle(Path(sys.argv[1]), patch, network=True)"
    )
    env = {**os.environ, "PYTHONPATH": os.pathsep.join([str(root / "src"), str(root)]),
           "PYTHONDONTWRITEBYTECODE": "1"}
    result = subprocess.run([sys.executable, "-B", "-c", code, str(tmp_path)], cwd=root,
                            env=env, capture_output=True, text=True, timeout=45)
    assert result.returncode == 0, (result.stdout[-2000:], result.stderr[-4000:])

