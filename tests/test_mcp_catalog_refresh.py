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


def test_tools_list_does_not_reload_historical_evaluations():
    from mcp.shared.memory import create_connected_server_and_client_session

    async def list_catalog_twice():
        async with create_connected_server_and_client_session(mcp_server.mcp) as session:
            first = await session.list_tools()
            second = await session.list_tools()
            return first, second

    with (
        patch("local_ai_hub.model_capability_matrix.load_capability_projections") as load,
        patch("local_ai_hub.model_capability_matrix.load_assist_manifest") as assist,
        patch("local_ai_hub.model_capability_matrix.load_execution_manifest") as execution,
        patch.object(mcp_server.FeatureSet, "from_config", side_effect=AssertionError("unexpected evidence refresh")),
    ):
        first, second = asyncio.run(list_catalog_twice())
    assert [tool.name for tool in first.tools] == [tool.name for tool in second.tools]
    assert "local_ai_task" in [tool.name for tool in first.tools]
    load.assert_not_called()
    assist.assert_not_called()
    execution.assert_not_called()


def test_brief_status_does_not_load_evaluation_evidence():
    with patch.object(mcp_server, "_refresh_assist_capability_projection") as refresh:
        asyncio.run(mcp_server._compact_mcp_call_tool("local_ai_status", {"detail": "invalid"}))
    refresh.assert_not_called()
