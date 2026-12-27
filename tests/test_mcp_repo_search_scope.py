"""Check that MCP search forwards its path as an advisory hint."""
from local_ai_hub import mcp_server
from local_ai_hub.mcp_tools_repo import local_ai_repo


def test_search_forwards_path_hint_to_http_client(tmp_path, monkeypatch):
    calls = []

    def post(path, payload, **kwargs):
        calls.append((path, payload, kwargs))
        return {"success": True, "results": [{"path": "src/only.py", "text": "fixture"}]}

    monkeypatch.setattr(mcp_server.CLIENT, "post", post)
    result = local_ai_repo(action="search", root=str(tmp_path),
                           query="fixture_symbol", path="src/only.py")
    assert result["success"] is True
    assert len(calls) == 1
    endpoint, payload, options = calls[0]
    assert endpoint == "/api/search"
    assert payload["query"] == "fixture_symbol"
    assert options["path_hints"] == [{
        "path": "src/only.py", "purpose": "repository_search", "scope": "repo_search",
    }]
