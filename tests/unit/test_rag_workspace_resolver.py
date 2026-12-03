from __future__ import annotations

import asyncio
import json
import re
import sys
from pathlib import Path

import pytest

from local_ai_hub import mcp_server
from local_ai_hub.process_utils import canonical_workspace_id


class CaptureClient:
    def __init__(self):
        self.posts = []

    def post(self, path, payload, **kwargs):
        self.posts.append((path, dict(payload)))
        return {"success": True, "results": []}


def _call_rag(arguments):
    result = asyncio.run(mcp_server.mcp.call_tool("local_ai_rag", arguments))
    contents = result[0] if isinstance(result, tuple) else result
    return json.loads(next(item.text for item in contents if item.type == "text"))


def _enable_rag(monkeypatch):
    monkeypatch.setattr(mcp_server, "FEATURES", type("Features", (), {"rag": True})())
    monkeypatch.setattr(mcp_server, "_record_tool_accounting", lambda **_: None)
    client = CaptureClient()
    monkeypatch.setattr(mcp_server, "CLIENT", client)
    return client


def test_mcp_dispatch_uses_assigned_checkout_source():
    checkout = Path(__file__).resolve().parents[2]
    assert Path(mcp_server.__file__).resolve().is_relative_to(checkout / "src")


def test_workspace_id_uses_canonical_existing_format(tmp_path):
    from local_ai_hub.rag import RAGStore

    workspace_id = RAGStore.workspace_id(str(tmp_path))

    assert re.fullmatch(rf"{re.escape(tmp_path.name)}-[0-9a-f]{{12}}", workspace_id)
    assert workspace_id == canonical_workspace_id(tmp_path)


@pytest.mark.parametrize("workspace_kind", ["empty", "path"])
def test_public_rag_search_resolves_workspace_from_explicit_root(
    monkeypatch, tmp_path, workspace_kind
):
    monkeypatch.setitem(sys.modules, "local_ai_hub.rag", None)
    client = _enable_rag(monkeypatch)
    workspace = "" if workspace_kind == "empty" else str(tmp_path)

    response = _call_rag({
        "action": "search",
        "root": str(tmp_path),
        "workspace": workspace,
        "query": "needle",
    })

    assert len(client.posts) == 1
    endpoint, payload = client.posts[0]
    assert endpoint == "/api/rag/search"
    assert payload["root"] == mcp_server._client_root(str(tmp_path))
    assert payload["workspace"] == canonical_workspace_id(tmp_path)
    assert payload["query"] == "needle"
    assert response["success"] is True


def test_public_rag_search_preserves_explicit_workspace_id(monkeypatch, tmp_path):
    monkeypatch.setitem(sys.modules, "local_ai_hub.rag", None)
    client = _enable_rag(monkeypatch)
    workspace_id = canonical_workspace_id(tmp_path)

    _call_rag({
        "action": "search",
        "root": str(tmp_path),
        "workspace": workspace_id,
        "query": "needle",
    })

    assert client.posts == [(
        "/api/rag/search",
        {
            "root": mcp_server._client_root(str(tmp_path)),
            "query": "needle",
            "workspace": workspace_id,
            "top_k": 6,
            "use_reranker": False,
        },
    )]


def test_public_rag_search_preserves_explicit_opaque_workspace_id(monkeypatch, tmp_path):
    monkeypatch.setitem(sys.modules, "local_ai_hub.rag", None)
    client = _enable_rag(monkeypatch)
    workspace_id = "curated:handbook/v1"

    _call_rag({
        "action": "search",
        "root": str(tmp_path),
        "workspace": workspace_id,
        "query": "needle",
    })

    assert client.posts == [(
        "/api/rag/search",
        {
            "root": mcp_server._client_root(str(tmp_path)),
            "query": "needle",
            "workspace": workspace_id,
            "top_k": 6,
            "use_reranker": False,
        },
    )]


def test_public_rag_search_rejects_missing_root_before_transport(monkeypatch):
    client = _enable_rag(monkeypatch)

    response = _call_rag({"action": "search", "query": "needle"})

    assert response["success"] is False
    assert "explicit absolute project root" in response["error"]
    assert client.posts == []


@pytest.mark.parametrize("workspace_kind", ["empty", "root_path"])
def test_public_rag_index_then_search_share_workspace_for_root_aliases(
    monkeypatch, tmp_path, workspace_kind
):
    monkeypatch.setitem(sys.modules, "local_ai_hub.rag", None)
    client = _enable_rag(monkeypatch)
    workspace = "" if workspace_kind == "empty" else str(tmp_path)
    root = mcp_server._client_root(str(tmp_path))
    expected_workspace = canonical_workspace_id(root)

    for action in ("index", "search"):
        arguments = {
            "action": action,
            "root": str(tmp_path),
            "workspace": workspace,
        }
        if action == "search":
            arguments["query"] = "needle"
        _call_rag(arguments)

    assert [path for path, _payload in client.posts] == [
        "/api/rag/index",
        "/api/rag/search",
    ]
    index_payload, search_payload = [payload for _path, payload in client.posts]
    assert index_payload["root"] == root
    assert index_payload["workspace"] == expected_workspace
    assert search_payload["root"] == root
    assert search_payload["workspace"] == expected_workspace


def test_public_rag_index_dispatches_explicit_document_languages(monkeypatch, tmp_path):
    from local_ai_hub.operation_contracts import operation_parameters_schema

    schema = operation_parameters_schema("local_ai_rag", None)
    assert schema["properties"]["document_languages"]["maxProperties"] == 4096
    monkeypatch.setitem(sys.modules, "local_ai_hub.rag", None)
    client = _enable_rag(monkeypatch)
    mapping = {"src/guide.md": "en", "src/legacy.md": None}
    result = _call_rag({
        "action": "index", "root": str(tmp_path), "document_languages": mapping,
    })
    assert result["success"] is True
    assert client.posts[0][0] == "/api/rag/index"
    assert client.posts[0][1]["document_languages"] == mapping


def test_public_rag_index_rejects_oversized_language_map_before_dispatch(monkeypatch, tmp_path):
    monkeypatch.setitem(sys.modules, "local_ai_hub.rag", None)
    client = _enable_rag(monkeypatch)
    mapping = {f"src/{index}.md": "en" for index in range(4097)}
    result = _call_rag({
        "action": "index", "root": str(tmp_path), "document_languages": mapping,
    })
    assert result["success"] is False
    assert "at most 4096" in result["error"]
    assert client.posts == []


def test_public_rag_index_then_search_preserve_opaque_workspace_id(
    monkeypatch, tmp_path
):
    monkeypatch.setitem(sys.modules, "local_ai_hub.rag", None)
    client = _enable_rag(monkeypatch)
    workspace = "curated:handbook/v1"

    for action in ("index", "search"):
        arguments = {
            "action": action,
            "root": str(tmp_path),
            "workspace": workspace,
        }
        if action == "search":
            arguments["query"] = "needle"
        _call_rag(arguments)

    assert [payload["workspace"] for _path, payload in client.posts] == [
        workspace,
        workspace,
    ]
