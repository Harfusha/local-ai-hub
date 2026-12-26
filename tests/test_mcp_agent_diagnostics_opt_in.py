import asyncio
from unittest.mock import patch

import pytest

from local_ai_hub import mcp_server


@pytest.mark.parametrize("enabled", [False, True])
def test_agent_diagnostics_follow_dashboard_toggle(enabled):
    from mcp.shared.memory import create_connected_server_and_client_session

    async def exercise():
        async with create_connected_server_and_client_session(mcp_server.mcp) as session:
            result = await session.call_tool("local_ai_task", {"action": "route", "task": "inspect source"})
            assert result.structuredContent["success"] is True, result.structuredContent.get("error")

    with (
        patch.object(mcp_server, "detailed_diagnostics_enabled", return_value=enabled),
        patch.object(mcp_server, "diagnostic_mcp_operation", return_value=False),
        patch.object(mcp_server.CLIENT, "post", return_value={"success": True}),
        patch.object(mcp_server._ACCOUNTING_REPORTER, "record") as accounting,
        patch("local_ai_hub.agent_telemetry.record_agent_event") as agent_event,
    ):
        asyncio.run(exercise())
        assert accounting.called
        assert agent_event.call_count == int(enabled)
