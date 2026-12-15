import asyncio
from unittest.mock import patch

from local_ai_hub import mcp_server


def test_benchmark_dispatch_omits_injected_budget_and_rejects_unsupported_controls(mcp_diagnostics_enabled):
    with patch("local_ai_hub.mcp_server.CLIENT.post", return_value={"success": True}) as post:
        for controls in ({}, {"response_profile": "compact"}):
            result = asyncio.run(mcp_server.mcp.call_tool("local_ai_task", {"action": "benchmark", **controls}))
            assert result[1].get("success") is True
        benchmark_calls = [call for call in post.call_args_list if call.args[0] == "/api/benchmark"]
        assert len(benchmark_calls) == 2
        assert all(call.args[1] == {} for call in benchmark_calls)

        post.reset_mock()
        for extra in ({"execution_budget": {"max_model_calls": 1}}, {"model": "fixture"}):
            result = asyncio.run(mcp_server.mcp.call_tool("local_ai_task", {"action": "benchmark", **extra}))
            assert result[1].get("success") is False
        assert not any(call.args[0] == "/api/benchmark" for call in post.call_args_list)
