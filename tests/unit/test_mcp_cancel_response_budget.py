import asyncio
from unittest.mock import patch

from local_ai_hub import mcp_server
from local_ai_hub.mcp_response_budget import _explicit_budget_rejection


def test_cancel_is_not_blocked_by_generic_write_budget():
    for tool in ("local_ai_task", "local_ai_work"):
        assert _explicit_budget_rejection({"action": "cancel", "max_response_tokens": 128}, tool) is None
        assert _explicit_budget_rejection({"action": "cancel", "max_response_tokens": 127}, tool)["status_code"] == 400


def test_cancel_dispatch_with_small_response_budget(mcp_diagnostics_enabled):
    response = {"success": True, "job_id": "123456789abcdef0123456789abcdef0", "state": "cancelled",
                "cancel_requested": True, "terminal": True, "retryable": False}
    with patch("local_ai_hub.mcp_server.CLIENT.post", return_value=response) as post:
        result = asyncio.run(mcp_server.mcp.call_tool("local_ai_task", {
            "action": "cancel", "job_id": "123456789abcdef0123456789abcdef0", "max_response_tokens": 128,
        }))
    assert len(post.call_args_list) >= 1
    assert result[1]["success"] is True, (result[1], [c.args[0] for c in post.call_args_list])
    assert result[1]["job_id"] == "123456789abcdef0123456789abcdef0"
    assert result[1]["state"] == "cancelled"


def test_cancel_keeps_running_and_unknown_outcomes(mcp_diagnostics_enabled):
    for response in (
        {"success": True, "job_id": "123456789abcdef0123456789abcdef0", "state": "running",
         "cancel_requested": True, "terminal": False, "retryable": True},
        {"success": False, "job_id": "123456789abcdef0123456789abcdef0", "state": "outcome_unknown",
         "cancel_requested": True, "outcome_unknown": True, "error": "cleanup unconfirmed",
         "terminal": True, "retryable": False},
    ):
        with patch("local_ai_hub.mcp_server.CLIENT.post", return_value=response) as post:
            result = asyncio.run(mcp_server.mcp.call_tool("local_ai_task", {
                "action": "cancel", "job_id": "123456789abcdef0123456789abcdef0", "max_response_tokens": 128,
            }))[1]
        assert all(result[key] == response[key] for key in ("success", "job_id", "state", "cancel_requested", "terminal", "retryable"))
        if response.get("outcome_unknown"):
            assert result["outcome_unknown"] is True
        assert sum(call.args[0] == "/api/async-jobs" for call in post.call_args_list) == 1


def test_cancel_small_budget_over_mcp_protocol(mcp_diagnostics_enabled):
    from mcp.shared.memory import create_connected_server_and_client_session

    async def exercise():
        async with create_connected_server_and_client_session(mcp_server.mcp) as session:
            result = await session.call_tool("local_ai_task", {
                "action": "cancel", "job_id": "123456789abcdef0123456789abcdef0", "max_response_tokens": 128,
            })
            assert result.structuredContent["state"] == "running"
            assert result.structuredContent["cancel_requested"] is True
            assert result.structuredContent["terminal"] is False

    response = {"success": True, "job_id": "123456789abcdef0123456789abcdef0", "state": "running",
                "cancel_requested": True, "terminal": False, "retryable": True}
    with patch("local_ai_hub.mcp_server.CLIENT.post", return_value=response) as post:
        asyncio.run(exercise())
    assert sum(call.args[0] == "/api/async-jobs" for call in post.call_args_list) == 1


def test_work_cancel_preserves_workspace_outcome(mcp_diagnostics_enabled):
    from mcp.shared.memory import create_connected_server_and_client_session

    response = {"success": True, "status": "cancelled", "work_id": "work_123456789abc",
                "cancellation": {"workspace_changes": "retained"}}

    async def exercise():
        async with create_connected_server_and_client_session(mcp_server.mcp) as session:
            result = await session.call_tool("local_ai_work", {
                "action": "cancel", "work_id": "work_123456789abc", "max_response_tokens": 128,
            })
            assert result.structuredContent["status"] == "cancelled"
            assert result.structuredContent["cancellation"] == {"workspace_changes": "retained"}

    with patch("local_ai_hub.mcp_server.CLIENT.post", return_value=response) as post:
        asyncio.run(exercise())
    assert sum(call.args[0] == "/api/work-orders" for call in post.call_args_list) == 1


def test_cancel_small_budget_without_diagnostics(tmp_path, monkeypatch):
    config = tmp_path / "quiet.toml"
    config.write_text('[local_ai_hub]\nconfig_schema_version=1\n[telemetry]\nmode="off"\n', encoding="utf-8")
    monkeypatch.setattr(mcp_server, "CFG", {**mcp_server.CFG, "_config_path": str(config),
                                           "_defaults_path": None, "_runtime_override_path": None})
    response = {"success": True, "job_id": "123456789abcdef0123456789abcdef0",
                "state": "cancelled", "cancel_requested": True, "terminal": True, "retryable": False}

    async def exercise():
        from mcp.shared.memory import create_connected_server_and_client_session
        async with create_connected_server_and_client_session(mcp_server.mcp) as session:
            result = await session.call_tool("local_ai_task", {
                "action": "cancel", "job_id": response["job_id"], "max_response_tokens": 128,
            })
            assert result.structuredContent["success"] is True
            assert result.structuredContent["state"] == "cancelled"
            assert "response_budget" not in result.structuredContent

    with patch("local_ai_hub.mcp_server.CLIENT.post", return_value=response):
        asyncio.run(exercise())
