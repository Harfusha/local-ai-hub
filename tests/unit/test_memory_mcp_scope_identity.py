"""Public memory actions retain and validate their declared owner identity."""
from __future__ import annotations

import asyncio

import pytest
from jsonschema import Draft202012Validator

from local_ai_hub import mcp_server
from local_ai_hub.client import HubClient
from local_ai_hub.operation_contracts import operation_tool_input_schema, validate_operation_arguments
from local_ai_hub.operational_mode import OperationalModeSnapshot


SCOPES = {
    "task": ("task_id", "task-one"),
    "session": ("session_id", "session-one"),
    "clone": ("clone_id", "clone-one"),
    "worktree": ("worktree_id", "worktree-one"),
    "branch": ("branch", "feature/scoped-memory"),
}
ACTIONS = ("memory_record", "memory_find", "memory_get", "memory_delete", "memory_promote")


def _request(action, root, scope):
    field, value = SCOPES[scope]
    request = {"action": action, "root": str(root), "scope": scope, field: value}
    if action == "memory_record":
        request.update(kind="finding", key="observed", value="Actual observation")
    elif action in {"memory_get", "memory_delete", "memory_promote"}:
        request["record_id"] = "memory-one"
    if action == "memory_promote":
        request["target_scope"] = scope
    return request


@pytest.fixture
def memory_transport(monkeypatch):
    calls = []
    client = HubClient.__new__(HubClient)

    def post(path, payload, **kwargs):
        calls.append((path, payload))
        return {"success": True, "records": []}

    monkeypatch.setattr(client, "post", post)
    monkeypatch.setattr(mcp_server, "CLIENT", client)
    monkeypatch.setattr(mcp_server.FEATURES, "coord", True)
    monkeypatch.setattr(mcp_server.FEATURES, "agent_os", True)
    monkeypatch.setattr(mcp_server, "load_operational_mode", lambda _: OperationalModeSnapshot("active", 1, None))
    monkeypatch.setattr(mcp_server, "_record_tool_accounting", lambda **_: None)
    monkeypatch.setattr(mcp_server, "_record_adoption", lambda *_, **__: None)
    return client, calls


@pytest.mark.parametrize("action", ACTIONS)
@pytest.mark.parametrize("scope", SCOPES)
def test_registered_memory_action_forwards_named_scope_identity(memory_transport, tmp_path, action, scope):
    _, calls = memory_transport
    request = _request(action, tmp_path, scope)

    _, result = asyncio.run(mcp_server.mcp.call_tool("local_ai_coord", request))

    assert result["success"] is True, result
    assert len(calls) == 1
    path, payload = calls[0]
    assert path == "/api/agent-state/memory"
    assert payload["action"] == action.removeprefix("memory_")
    assert payload["root"] == str(tmp_path)
    assert payload["scope"] == scope
    field, value = SCOPES[scope]
    assert payload[field] == value
    assert set(SCOPES[name][0] for name in SCOPES if name != scope).isdisjoint(payload)
    assert "scope_id" not in payload


@pytest.mark.parametrize("action", ACTIONS)
@pytest.mark.parametrize("change", ("missing", "mismatch", "foreign", "blank", "padded", "nul"))
def test_mcp_and_sdk_reject_missing_or_mismatched_memory_identity_before_transport(
    memory_transport, tmp_path, action, change,
):
    client, calls = memory_transport
    request = _request(action, tmp_path, "task")
    if change == "missing":
        request.pop("task_id")
    elif change == "mismatch":
        request["scope"] = "session"
    elif change == "foreign":
        request["session_id"] = "foreign-session"
    else:
        request["task_id"] = {"blank": "", "padded": " task-one", "nul": "task\x00one"}[change]

    _, mcp_result = asyncio.run(mcp_server.mcp.call_tool("local_ai_coord", request))
    sdk_result = client.coord(**request)

    for result in (mcp_result, sdk_result):
        assert result["success"] is False, result
        assert result["status_code"] == 400
    assert calls == []


@pytest.mark.parametrize("action", ACTIONS)
def test_global_memory_rejects_task_selector_even_when_empty(memory_transport, tmp_path, action):
    client, calls = memory_transport
    request = _request(action, tmp_path, "task")
    request.update(scope="global", task_id="")

    assert client.coord(**request)["success"] is False
    assert calls == []


@pytest.mark.parametrize("field", ("repository_id", "coordination_id", "scope_id"))
def test_sdk_rejects_retired_repository_memory_selectors(memory_transport, tmp_path, field):
    client, calls = memory_transport
    result = client.coord(
        "memory_find", root=str(tmp_path), scope="repository", key="finding",
        **{field: "old-selector"},
    )

    assert result["success"] is False
    assert field in result["error"]
    assert calls == []


@pytest.mark.parametrize("action", ("memory_delete", "memory_promote"))
def test_scope_id_never_replaces_or_conflicts_with_named_identity(memory_transport, tmp_path, action):
    client, calls = memory_transport
    request = _request(action, tmp_path, "task")
    request["scope_id"] = "different-task"
    assert client.coord(**request)["success"] is False
    request["scope_id"] = request["task_id"]
    assert client.coord(**request)["success"] is False
    request["scope_id"] = request.pop("task_id")
    assert client.coord(**request)["success"] is False
    assert calls == []


def test_memory_action_schema_declares_per_scope_identity_requirements(tmp_path):
    validator = Draft202012Validator(operation_tool_input_schema("local_ai_coord"))
    for action in ACTIONS:
        for scope, (identity_field, _) in SCOPES.items():
            request = _request(action, tmp_path, scope)
            assert validate_operation_arguments("local_ai_coord", action, request) is None
            validator.validate(request)
            request.pop(identity_field)
            assert not validator.is_valid(request)


@pytest.mark.parametrize("destination", SCOPES)
def test_promotion_forwards_separate_explicit_destination(memory_transport, tmp_path, destination):
    _, calls = memory_transport
    request = _request("memory_promote", tmp_path, "task")
    request.update(target_scope=destination, target_scope_id=SCOPES[destination][1])

    _, result = asyncio.run(mcp_server.mcp.call_tool("local_ai_coord", request))

    assert result["success"] is True, result
    assert len(calls) == 1
    payload = calls[0][1]
    assert payload["task_id"] == "task-one"
    assert payload["target_scope"] == destination
    assert payload["target_scope_id"] == SCOPES[destination][1]
    assert "session_id" not in payload


@pytest.mark.parametrize("destination", ("session", "clone", "worktree", "branch"))
def test_changed_named_scope_requires_destination_before_dispatch(memory_transport, tmp_path, destination):
    client, calls = memory_transport
    request = _request("memory_promote", tmp_path, "task")
    request["target_scope"] = destination
    validator = Draft202012Validator(operation_tool_input_schema("local_ai_coord"))

    _, result = asyncio.run(mcp_server.mcp.call_tool("local_ai_coord", request))

    assert result["success"] is False
    assert client.coord(**request)["success"] is False
    assert not validator.is_valid(request)
    assert calls == []


@pytest.mark.parametrize(("target_scope", "target_scope_id"), (
    ("session", ""), ("session", None), ("session", 7), ("session", " session"),
    ("session", "session\x00foreign"), ("global", "session"),
    ("task", "different-task"), ("task", ""),
))
def test_promotion_rejects_invalid_or_reassigned_destination(
    memory_transport, tmp_path, target_scope, target_scope_id,
):
    client, calls = memory_transport
    request = _request("memory_promote", tmp_path, "task")
    request.update(target_scope=target_scope, target_scope_id=target_scope_id)

    _, result = asyncio.run(mcp_server.mcp.call_tool("local_ai_coord", request))

    assert result["success"] is False
    assert client.coord(**request)["success"] is False
    assert calls == []


@pytest.mark.parametrize("action", ("memory_record", "memory_find", "memory_get", "memory_delete"))
def test_destination_identity_is_only_valid_for_promotion(memory_transport, tmp_path, action):
    client, calls = memory_transport
    request = _request(action, tmp_path, "task")
    request["target_scope_id"] = "unexpected"

    _, result = asyncio.run(mcp_server.mcp.call_tool("local_ai_coord", request))

    assert result["success"] is False
    assert client.coord(**request)["success"] is False
    assert calls == []
