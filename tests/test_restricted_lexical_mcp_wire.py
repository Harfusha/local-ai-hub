"""Exercise the MCP dispatch boundary for cheap repository reads."""
import asyncio

import pytest

from local_ai_hub import mcp_server
from local_ai_hub.operational_mode import load_operational_mode, set_operational_mode


@pytest.mark.parametrize("mode", ["gaming", "preprocessing"])
def test_lexical_search_dispatches_without_admitting_inference(tmp_path, monkeypatch, mode):
    state = tmp_path / "state"
    set_operational_mode(state, mode)
    monkeypatch.setattr(mcp_server, "load_operational_mode", lambda *_: load_operational_mode(state))
    calls = []

    def post(path, payload, **kwargs):
        calls.append((path, payload))
        return {"success": True, "results": [{"path": "src/router.py"}]}

    monkeypatch.setattr(mcp_server.CLIENT, "post", post)
    args = {"action": "search", "root": str(tmp_path), "query": "ModelRouter", "search_mode": "lexical"}
    result = asyncio.run(mcp_server._compact_mcp_call_tool("local_ai_repo", args))[1]
    assert result["success"] is True
    assert len(calls) == 1 and calls[0][0] == "/api/search"
    assert calls[0][1]["search_mode"] == "lexical"
    for extra in ({"search_mode": "rag"}, {"summarize_results": True}):
        rejected = asyncio.run(mcp_server._compact_mcp_call_tool("local_ai_repo", {**args, **extra}))[1]
        assert rejected["success"] is False
        assert rejected["operational_mode"] == mode
    assert len(calls) == 1
