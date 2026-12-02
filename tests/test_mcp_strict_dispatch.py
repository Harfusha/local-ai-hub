"""The MCP boundary preserves requests and never replays an unknown outcome."""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from local_ai_hub import mcp_server
from local_ai_hub.mcp_wire import _compact_mcp_call_tool


@pytest.fixture
def dispatch(monkeypatch):
    calls = []
    behavior = SimpleNamespace(result={"success": True, "text": "review complete"}, error=None)

    async def run(arguments, *, convert_result):
        calls.append(dict(arguments))
        assert convert_result is False
        if behavior.error is not None:
            raise behavior.error
        return behavior.result

    monkeypatch.setattr(mcp_server.FEATURES, "coord", True)
    monkeypatch.setattr(mcp_server.FEATURES, "agent_os", True)
    monkeypatch.setattr(mcp_server.FEATURES, "tasks", True)
    monkeypatch.setattr(mcp_server.FEATURES, "hardware_profile", "balanced")
    monkeypatch.setattr(mcp_server.FEATURES, "local_semantic_analysis", True)
    monkeypatch.setattr(mcp_server.FEATURES, "has_any_model", lambda: True)
    monkeypatch.setattr(mcp_server.mcp._tool_manager, "get_tool", lambda _name: SimpleNamespace(run=run))
    monkeypatch.setattr(mcp_server, "_record_tool_accounting", lambda **_kwargs: None)
    monkeypatch.setattr(mcp_server, "_record_adoption", lambda *_args, **_kwargs: None)
    return calls, behavior


@pytest.mark.parametrize("action", [
    "task_view", "task_status", "task_info", "task_show", "view", "plan_view",
    "board_view", "tasks", "task_all", "TASK_GET", " task_get ",
])
def test_retired_actions_are_rejected_without_dispatch(dispatch, tmp_path, action):
    calls, _ = dispatch
    _, result = asyncio.run(_compact_mcp_call_tool("local_ai_coord", {
        "action": action, "root": str(tmp_path), "task_id": "task-one",
    }))
    assert result["success"] is False
    assert result["status_code"] == 400
    assert calls == []


@pytest.mark.parametrize("extra", [{}, {"root": ""}, {"root": "."}, {"root": "relative/repo"}])
def test_plan_root_is_never_inferred_from_process_cwd(dispatch, extra):
    calls, _ = dispatch
    _, result = asyncio.run(_compact_mcp_call_tool("local_ai_coord", {"action": "plan_list", **extra}))
    assert result["success"] is False
    assert result["status_code"] == 400
    assert calls == []


def test_forbidden_plan_fields_are_not_silently_removed(dispatch, tmp_path):
    calls, _ = dispatch
    _, result = asyncio.run(_compact_mcp_call_tool("local_ai_coord", {
        "action": "plan_list", "root": str(tmp_path), "acceptance_criteria": ["unexpected"],
    }))
    assert result["success"] is False
    assert result["status_code"] == 400
    assert calls == []


def test_source_text_reaches_tool_byte_for_byte(dispatch, monkeypatch):
    calls, _ = dispatch
    from capability_evidence_support import execution_manifest_for_task_actions
    monkeypatch.setattr(
        mcp_server.FEATURES, "execution_manifest",
        execution_manifest_for_task_actions(["review"]),
    )
    source = "\n    return 'indentation and trailing space matter'  \r\n"
    _, result = asyncio.run(_compact_mcp_call_tool("local_ai_task", {
        "action": "review", "code": source,
    }))
    assert result["success"] is True
    assert calls == [{"action": "review", "code": source}]


@pytest.mark.parametrize("exception", [TimeoutError, ConnectionResetError, RuntimeError])
def test_mutation_exception_is_never_replayed_or_exposed(dispatch, tmp_path, exception):
    calls, behavior = dispatch
    behavior.error = exception("busy database with private token=do-not-expose")
    _, result = asyncio.run(_compact_mcp_call_tool("local_ai_coord", {
        "action": "plan_create", "root": str(tmp_path), "title": "one plan",
        "max_response_tokens": 4096,
    }))
    assert len(calls) == 1
    assert result["success"] is False
    assert result["outcome_unknown"] is True
    assert result["retryable"] is False
    assert result["terminal"] is True
    assert result["do_not_retry"] is True
    assert result["next_action"] == "inspect_operation_state_before_retry"
    assert "do-not-expose" not in repr(result)


def test_read_timeout_can_be_retried_by_caller_without_automatic_replay(dispatch, tmp_path):
    calls, behavior = dispatch
    behavior.error = TimeoutError("private backend response")
    _, result = asyncio.run(_compact_mcp_call_tool("local_ai_coord", {
        "action": "plan_list", "root": str(tmp_path),
    }))
    assert len(calls) == 1
    assert result["success"] is False
    assert result["retryable"] is True
    assert result["terminal"] is False
    assert not result.get("outcome_unknown")
    assert "private backend response" not in repr(result)


def test_default_status_selector_retains_read_only_failure_contract(dispatch):
    calls, behavior = dispatch
    behavior.error = TimeoutError("private backend response")
    _, result = asyncio.run(_compact_mcp_call_tool("local_ai_status", {}))
    assert calls == [{}]
    assert result["success"] is False
    assert result["retryable"] is True
    assert result["terminal"] is False
    assert not result.get("outcome_unknown")
    assert not result.get("do_not_retry")


def test_real_fastmcp_wrapper_preserves_typed_read_timeout(dispatch, monkeypatch, tmp_path):
    from mcp.server.fastmcp.tools import Tool

    calls = []

    async def read(action: str, root: str):
        calls.append((action, root))
        raise TimeoutError("private backend credential")

    tool = Tool.from_function(read, name="local_ai_coord")
    monkeypatch.setattr(mcp_server.mcp._tool_manager, "get_tool", lambda _name: tool)
    _, result = asyncio.run(_compact_mcp_call_tool("local_ai_coord", {
        "action": "plan_list", "root": str(tmp_path),
    }))
    assert calls == [("plan_list", str(tmp_path))]
    assert result["success"] is False
    assert result["retryable"] is True
    assert result["terminal"] is False
    assert "private backend credential" not in repr(result)
