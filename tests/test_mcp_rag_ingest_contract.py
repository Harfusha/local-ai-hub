from __future__ import annotations

import asyncio
import json

import pytest

from local_ai_hub import mcp_server


class _CapturingClient:
    def __init__(self):
        self.calls = []

    def post(self, path, payload, timeout=None):
        self.calls.append((path, payload, timeout))
        return {"success": True, "workspace": payload.get("workspace")}


def test_registered_rag_description_states_explicit_content_requirement(monkeypatch):
    monkeypatch.setattr(mcp_server.FEATURES, "rag", True)

    description = mcp_server._all_desc_map["local_ai_rag"]()

    assert "Document ingestion requires non-empty content" in description


def test_rag_index_requests_auto_delivery(monkeypatch, tmp_path):
    client = _CapturingClient()
    monkeypatch.setattr(mcp_server, "CLIENT", client)
    monkeypatch.setattr(mcp_server.FEATURES, "rag", True)

    result = mcp_server.local_ai_rag(action="index", root=str(tmp_path.resolve()))

    assert result["success"] is True
    path, payload, _timeout = client.calls[0]
    assert path == "/api/rag/index"
    assert payload["delivery"] == "auto"
    assert payload["latency_budget_ms"] == 30_000


@pytest.mark.parametrize("language", [None, "cs", "en"])
def test_registered_rag_search_forwards_only_explicit_language(monkeypatch, tmp_path, language):
    client = _CapturingClient()
    monkeypatch.setattr(mcp_server, "CLIENT", client)
    monkeypatch.setattr(mcp_server, "FEATURES", type("Features", (), {"rag": True})())
    monkeypatch.setattr(mcp_server, "_record_tool_accounting", lambda **_kwargs: None)
    monkeypatch.setattr(mcp_server, "_refresh_assist_capability_projection", lambda: False)

    arguments = {"action": "search", "root": str(tmp_path.resolve()), "query": "needle"}
    if language is not None:
        arguments["language"] = language
    result = asyncio.run(mcp_server.mcp.call_tool("local_ai_rag", arguments))
    contents = result[0] if isinstance(result, tuple) else result
    response = json.loads(next(item.text for item in contents if item.type == "text"))

    assert response["success"] is True
    payload = client.calls[0][1]
    if language is None:
        assert "language" not in payload
    else:
        assert payload["language"] == language


def test_registered_rag_language_is_rejected_outside_search(monkeypatch, tmp_path):
    client = _CapturingClient()
    monkeypatch.setattr(mcp_server, "CLIENT", client)
    monkeypatch.setattr(mcp_server, "FEATURES", type("Features", (), {"rag": True})())
    monkeypatch.setattr(mcp_server, "_record_tool_accounting", lambda **_kwargs: None)
    monkeypatch.setattr(mcp_server, "_refresh_assist_capability_projection", lambda: False)

    result = asyncio.run(mcp_server.mcp.call_tool("local_ai_rag", {
        "action": "index", "root": str(tmp_path.resolve()), "language": "cs",
    }))
    contents = result[0] if isinstance(result, tuple) else result
    response = json.loads(next(item.text for item in contents if item.type == "text"))

    assert response["success"] is False
    assert not client.calls


def test_document_ingest_requires_explicit_content_and_does_not_use_query_or_root(monkeypatch):
    client = _CapturingClient()
    monkeypatch.setattr(mcp_server, "CLIENT", client)
    monkeypatch.setattr(mcp_server.FEATURES, "rag", True)

    result = mcp_server.local_ai_rag(
        action="ingest_document",
        root="C:/source",
        query="query text must not become document content",
    )

    expected = {
        "success": False,
        "retryable": False,
        "terminal": True,
        "error": "content is required for ingest_document",
    }
    assert {key: result[key] for key in expected} == expected
    # Rejected tool calls still emit telemetry; only forbid RAG ingestion.
    assert all(path != "/api/rag/ingest_document" for path, _, _ in client.calls)


def test_document_ingest_maps_explicit_content_on_first_call(monkeypatch, tmp_path):
    client = _CapturingClient()
    monkeypatch.setattr(mcp_server, "CLIENT", client)
    monkeypatch.setattr(mcp_server.FEATURES, "rag", True)

    result = mcp_server.local_ai_rag(
        action="ingest_document",
        root=str(tmp_path.resolve()),
        content="specific document text",
        query="different query text",
        title="SDK guide",
    )

    assert result["success"] is True
    ingest_calls = [call for call in client.calls if call[0] == "/api/rag/ingest_document"]
    assert len(ingest_calls) == 1
    path, payload, _timeout = ingest_calls[0]
    assert path == "/api/rag/ingest_document"
    assert payload == {
        "root": str(tmp_path.resolve()),
        "workspace": mcp_server.canonical_workspace_id(str(tmp_path.resolve())),
        "content": "specific document text",
        "title": "SDK guide",
        "metadata": None,
    }


@pytest.mark.parametrize(
    ("profile", "opted_in", "qualified"),
    [
        ("low", True, True),
        ("balanced", True, False),
        ("balanced", True, True),
        ("high", True, True),
        ("high", False, True),
    ],
)
def test_rag_search_forwards_opt_in_for_api_qualification_gate(
    monkeypatch, tmp_path, profile, opted_in, qualified
):
    client = _CapturingClient()
    monkeypatch.setattr(mcp_server, "CLIENT", client)
    monkeypatch.setattr(mcp_server.FEATURES, "rag", True)
    monkeypatch.setattr(mcp_server.FEATURES, "hardware_profile", profile)
    monkeypatch.setattr(mcp_server.FEATURES, "local_reranking_opt_in", opted_in)
    monkeypatch.setattr(mcp_server.FEATURES, "local_reranking_qualified", qualified, raising=False)

    result = mcp_server.local_ai_rag(action="search", root=str(tmp_path.resolve()), query="needle")

    assert result["success"] is True
    assert client.calls[0][0] == "/api/rag/search"
    # MCP forwards operator opt-in; the Hub API revalidates current evidence.
    assert client.calls[0][1]["use_reranker"] is opted_in
