"""Bounded project registration, RAG indexing and HTTP/MCP retrieval journey."""

import json
import threading
from types import SimpleNamespace
from urllib.request import Request, urlopen

from local_ai_hub import mcp_server
from local_ai_hub.rag import RAGStore
from local_ai_hub.rag_workspace_router import RAGWorkspaceRouter
from tests.test_http_route_operation_acceptance import running_http_hub
from tests.test_preprocess_behavioral_bindings import indexed_project


def test_registered_project_rag_is_visible_over_http_and_mcp(indexed_project, monkeypatch, tmp_path):
    root, base, pre, _index = indexed_project
    route = dict(model="fixture", backend="sentence-transformers", device="cpu", language="und")

    def embed(texts, **_options):
        return dict(success=True, embeddings=[[1.0, 0.0] for _ in texts], **route)

    store = RAGStore(
        {"server": {"state_dir": str(tmp_path / "rag-state")}, "rag": {}, "models": {"embedding": "fixture"}},
        SimpleNamespace(space_id="fixture-space", embed=embed),
    )
    monkeypatch.setattr(store, "_embedding_retrieval_route", lambda *a, **k: route)
    router = RAGWorkspaceRouter(store)
    router.bind_registry(pre)
    monkeypatch.setattr(pre, "rag", router)
    from local_ai_hub import http_server
    monkeypatch.setattr(http_server.APP, "rag", router)
    http_server.APP.services.set_rag(router)

    monkeypatch.setattr(pre, "_yield", lambda: False)
    registered = mcp_server.local_ai_repo(action="preprocess", root=str(root))
    assert registered["success"] is True
    assert pre._step_inventory(dict(pre._project_row(str(root)))) is True
    assert pre._step_hash(dict(pre._project_row(str(root)))) is True
    assert pre._step_lexical({"root": str(root)}) is True
    workspace = router.workspace_id(str(root))

    def post(path, payload):
        request = Request(base + path, data=json.dumps(payload).encode(),
                          headers={"Content-Type": "application/json"}, method="POST")
        with urlopen(request, timeout=15) as response:
            return json.load(response)

    # Hold the isolated worker at the index boundary until its state is observed.
    started, release = threading.Event(), threading.Event()
    real_index = router.index

    def gated_index(*args, **kwargs):
        started.set()
        if not release.wait(15):
            raise TimeoutError("test did not release the indexing worker")
        return real_index(*args, **kwargs)

    monkeypatch.setattr(router, "index", gated_index)
    submitted = mcp_server.local_ai_rag(action="index", root=str(root), workspace=workspace)
    assert submitted["success"] is True and submitted["state"] == "queued", submitted
    job_id = submitted["job_id"]
    try:
        assert started.wait(15), submitted
        running = mcp_server.local_ai_task(action="status", job_id=job_id)
        assert running["state"] == "running", running
    finally:
        release.set()
    completed = mcp_server.local_ai_task(action="wait", job_id=job_id, timeout_seconds=15)
    assert completed["state"] == "done", completed
    indexed = mcp_server.local_ai_task(action="result", job_id=job_id)
    assert indexed["success"] is True, indexed
    http = post("/api/rag/search", {"root": str(root), "workspace": workspace,
                                    "query": "settle_order", "use_reranker": False})
    assert http["success"] is True, http
    assert any(hit["path"] == "orders.py" for hit in http["results"]), json.dumps(http, default=str)
    mcp = mcp_server.local_ai_rag(action="search", root=str(root), workspace=workspace, query="settle_order")
    assert mcp["success"] is True, mcp
    assert any(hit["path"] == "orders.py" for hit in mcp["results"]), mcp
