import asyncio
from unittest.mock import patch

import pytest

from local_ai_hub import mcp_server
from local_ai_hub.mcp_response_budget import _explicit_budget_rejection


@pytest.mark.parametrize("limit", [0, -1, 1, 127])
def test_explicit_small_budget_never_dispatches(limit, mcp_diagnostics_enabled):
    with patch("local_ai_hub.mcp_server.CLIENT.post") as post:
        _, response = asyncio.run(mcp_server.mcp.call_tool(
            "local_ai_task", {"action": "benchmark", "max_response_tokens": limit},
        ))
    assert response["status_code"] == 400
    assert response["operation_not_started"] is True
    assert not any(call.args[0] == "/api/benchmark" for call in post.call_args_list)


def test_omitted_and_minimum_budget_are_valid():
    assert _explicit_budget_rejection({}) is None
    assert _explicit_budget_rejection({"max_response_tokens": None}) is None
    assert _explicit_budget_rejection({"max_response_tokens": 128}) is None
