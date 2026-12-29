from unittest.mock import Mock

from local_ai_hub import mcp_server
from local_ai_hub.agent_diagnostics import project_agent_response


def test_compact_rag_search_keeps_multiline_chunk(monkeypatch, tmp_path):
    snippet = 'failed"\n                    if recovery.get("journal_unavailable_code"):\n' + " " * 8 + "return False\n" * 16
    client = Mock()
    client.post.return_value = {
        "success": True,
        "workspace": str(tmp_path),
        "results": [
            {"chunk_no": 100, "path": "app_status.py", "text": snippet.rstrip(), "rerank_score": 0.4},
        ],
    }
    monkeypatch.setattr(mcp_server, "CLIENT", client)
    monkeypatch.setattr(mcp_server.FEATURES, "rag", True)
    result = mcp_server.local_ai_rag(
        action="search", root=str(tmp_path), query="recovery", top_k=3, response_profile="compact",
    )
    assert result["results"][0]["text"] == snippet.rstrip()


def test_diagnostics_filter_preserves_search_text_and_still_removes_internal_fields():
    snippet = 'failed"\n' + "    return recovery\n" * 14
    entry = {"path": "app_status.py", "chunk_no": 100, "text": snippet}
    payload = {"results": [{**entry, "score": 0.8, "sources": ["rag"], "result_source": "rag"}]}
    projected = project_agent_response(payload, enabled=False)
    assert projected["results"] == [entry]
    assert project_agent_response(projected, enabled=False) == projected
