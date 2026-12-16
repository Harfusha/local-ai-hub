import asyncio
from unittest.mock import patch

from local_ai_hub import mcp_server
from local_ai_hub.agent_surface import diagnostic_http_operation, diagnostic_mcp_operation


def test_routing_is_work_even_when_detailed_diagnostics_are_off(tmp_path, monkeypatch):
    (tmp_path / "module.py").write_text("value = 1\n", encoding="utf-8")
    monkeypatch.setattr(mcp_server, "detailed_diagnostics_enabled", lambda *_a, **_kw: False)
    assert not diagnostic_http_operation("POST", "/api/route")
    assert not diagnostic_mcp_operation("local_ai_task", {"action": "route"})
    assert not diagnostic_mcp_operation("local_ai_repo", {"action": "route"})
    with patch.object(mcp_server.CLIENT, "post", return_value={"success": True, "route": "local"}) as post:
        result = asyncio.run(mcp_server.mcp.call_tool(
            "local_ai_repo", {"action": "route", "root": str(tmp_path), "path": "module.py", "query": "inspect source"},
        ))
    assert result[1]["success"] is True, result[1].get("error")
    assert any(call.args[0] == "/api/route" for call in post.call_args_list)
