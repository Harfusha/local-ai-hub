from __future__ import annotations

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
    ("operator_opt_in", "stale_qualified", "expected"),
    [(False, True, False), (True, False, True), (True, True, True)],
)
def test_rag_search_forwards_operator_opt_in_for_live_capability_check(
    monkeypatch, tmp_path, operator_opt_in, stale_qualified, expected
):
    client = _CapturingClient()
    monkeypatch.setattr(mcp_server, "CLIENT", client)
    monkeypatch.setattr(mcp_server.FEATURES, "rag", True)
    monkeypatch.setattr(mcp_server.FEATURES, "local_reranking_opt_in", operator_opt_in, raising=False)
    monkeypatch.setattr(mcp_server.FEATURES, "local_reranking_qualified", stale_qualified, raising=False)

    result = mcp_server.local_ai_rag(action="search", root=str(tmp_path.resolve()), query="needle")

    assert result["success"] is True
    assert client.calls[0][0] == "/api/rag/search"
    assert client.calls[0][1]["use_reranker"] is expected


def test_rag_index_and_search_forward_explicit_language_provenance(monkeypatch, tmp_path):
    client = _CapturingClient()
    monkeypatch.setattr(mcp_server, "CLIENT", client)
    monkeypatch.setattr(mcp_server.FEATURES, "rag", True)
    root = str(tmp_path.resolve())
    languages = {"docs/guide.md": "cs"}

    indexed = mcp_server.local_ai_rag(
        action="index", root=root, document_languages=languages,
    )
    searched = mcp_server.local_ai_rag(
        action="search", root=root, query="setup", language="cs",
    )

    assert indexed["success"] is True and searched["success"] is True
    index_call = next(payload for path, payload, _ in client.calls if path == "/api/rag/index")
    search_call = next(payload for path, payload, _ in client.calls if path == "/api/rag/search")
    assert index_call["document_languages"] == languages
    assert search_call["language"] == "cs"


def test_rag_language_contract_is_action_scoped_and_rejects_unqualified_values():
    from local_ai_hub.operation_contracts import validate_operation_arguments

    assert validate_operation_arguments("local_ai_rag", "index", {
        "action": "index", "root": "C:/repo", "document_languages": {"a.txt": "en"},
    }) is None
    assert validate_operation_arguments("local_ai_rag", "search", {
        "action": "search", "root": "C:/repo", "query": "text", "language": "auto",
    }) is not None
    assert validate_operation_arguments("local_ai_rag", "list", {
        "action": "list", "language": "en",
    }) is not None


def test_http_rejects_public_embedding_qualification_and_invalid_language_maps():
    from local_ai_hub.http_api_auth import HttpAuthorizationMixin
    from local_ai_hub.http_server_proxy import services_module

    with pytest.raises(services_module.RequestBodyError):
        HttpAuthorizationMixin._validate_payload("/api/embed", {
            "texts": ["body"], "_embedding_operation": "document",
        })
    with pytest.raises(services_module.RequestBodyError):
        HttpAuthorizationMixin._validate_payload("/api/rag/index", {
            "root": "C:/repo", "document_languages": {"a.txt": "unknown"},
        })
