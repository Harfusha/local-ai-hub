import asyncio
from unittest.mock import patch

from local_ai_hub import mcp_server


def test_normal_mcp_call_uses_published_catalog(mcp_diagnostics_enabled):
    with (
        patch.object(mcp_server, "_refresh_assist_capability_projection") as refresh,
        patch.object(mcp_server.CLIENT, "post", return_value={"success": True}) as post,
    ):
        result = asyncio.run(mcp_server.mcp.call_tool("local_ai_task", {"action": "benchmark"}))
    assert result[1]["success"] is True
    assert any(call.args[0] == "/api/benchmark" for call in post.call_args_list)
    refresh.assert_not_called()
