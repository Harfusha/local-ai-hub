from local_ai_hub import mcp_server


def test_docset_search_preserves_http_retrieval_receipt(monkeypatch, tmp_path):
    receipt = {"scope": "uncached_retrieval", "computations": 1,
               "retry_count": 0, "retry_count_measured": True}
    calls = []

    class Client:
        def post(self, path, payload, **_kwargs):
            calls.append((path, payload))
            return {"success": True, "results": [{"text": "match"}],
                    "retrieval_execution": receipt}

    monkeypatch.setattr(mcp_server, "CLIENT", Client())
    monkeypatch.setattr(mcp_server.FEATURES, "rag", True)
    result = mcp_server.local_ai_rag(action="docset_search", root=str(tmp_path.resolve()),
                                    workspace="manual", query="match")

    assert calls == [("/api/rag/docset/search", {"name": "manual", "query": "match", "top_k": 6})]
    assert result["retrieval_execution"] == receipt
