"""Domain assertions for isolated Agent OS planner and coordination operations."""
import asyncio
import json
from urllib.parse import urlsplit

import pytest

from local_ai_hub import mcp_server
from local_ai_hub.client import HubClient
from local_ai_hub.operational_mode import OperationalModeSnapshot
from tests.test_agent_os_surface_behavior import _request
from tests.test_http_route_operation_acceptance import running_http_hub


@pytest.fixture
def coord_call(running_http_hub, monkeypatch, tmp_path):
    base, _ = running_http_hub
    client = HubClient(auto_start=False)
    parsed = urlsplit(base)
    client._http_host, client._http_port = parsed.hostname, parsed.port
    client.base_url = base
    monkeypatch.setattr(mcp_server, "CLIENT", client)
    monkeypatch.setattr(mcp_server.FEATURES, "coord", True)
    monkeypatch.setattr(mcp_server.FEATURES, "agent_os", True)
    monkeypatch.setattr(mcp_server, "load_operational_mode", lambda _: OperationalModeSnapshot("active", 1, None))
    monkeypatch.setattr(mcp_server, "_record_tool_accounting", lambda **_: None)

    def call(action, **arguments):
        response = asyncio.run(mcp_server.mcp.call_tool(
            "local_ai_coord", {"action": action, "root": str(tmp_path), **arguments}
        ))
        contents = response[0] if isinstance(response, tuple) else response
        return json.loads(next(item.text for item in contents if item.type == "text"))

    return call


def _create(call):
    result = call("plan_create", plan_id="plan_binding", title="Binding plan",
                  tasks={"task_first": {"title": "First task", "work_status": "planned"}})
    assert result["success"] is True, result
    return result


def test_mcp_plan_create_persists_task(coord_call):
    result = coord_call("plan_create", plan_id="plan_binding", title="Binding plan",
                        tasks={"task_first": {"title": "First task", "work_status": "planned"}})
    assert result["success"] is True, result
    loaded = coord_call("plan_get", plan_id="plan_binding")
    assert loaded["plan"]["tasks"]["task_first"]["title"] == "First task"


def test_mcp_plan_get_returns_created_task(coord_call):
    _create(coord_call)
    result = coord_call("plan_get", plan_id="plan_binding")
    assert result["success"] is True, result
    assert result["plan"]["tasks"]["task_first"]["title"] == "First task"


def test_mcp_plan_list_filters_created_plan(coord_call):
    _create(coord_call)
    result = coord_call("plan_list", query="Binding plan")
    assert result["success"] is True, result
    assert [plan["id"] for plan in result["plans"]] == ["plan_binding"]


def test_mcp_plan_board_view_returns_task(coord_call):
    _create(coord_call)
    result = coord_call("plan_board_view", plan_id="plan_binding", query="task_first")
    assert result["success"] is True, result
    assert "First task" in json.dumps(result)


def test_mcp_plan_task_edit_advances_revision(coord_call):
    created = _create(coord_call)
    result = coord_call("plan_task_edit", plan_id="plan_binding", task_id="task_first",
                        expected_revision=created["file_revision"], task_data={"title": "Edited task"})
    assert result["success"] is True, result
    assert result["file_revision"] != created["file_revision"]
    loaded = coord_call("plan_get", plan_id="plan_binding")
    assert loaded["plan"]["tasks"]["task_first"]["title"] == "Edited task"


def test_mcp_plan_update_persists_title(coord_call):
    created = _create(coord_call)
    result = coord_call("plan_update", plan_id="plan_binding",
                        expected_revision=created["file_revision"], title="Updated plan")
    assert result["success"] is True, result
    loaded = coord_call("plan_get", plan_id="plan_binding")
    assert loaded["plan"]["title"] == "Updated plan"


def test_mcp_pubsub_publish_persists_message(coord_call):
    result = coord_call("pubsub_publish", topic="binding", message={"status": "ready"})
    assert result["success"] is True, result
    received = coord_call("pubsub_poll", topic="binding", after_seq=0)
    assert received["messages"][0]["payload"] == {"status": "ready"}


def test_mcp_pubsub_poll_returns_published_message(coord_call):
    assert coord_call("pubsub_publish", topic="binding", message="ready")["success"] is True
    result = coord_call("pubsub_poll", topic="binding", after_seq=0)
    assert result["success"] is True, result
    assert result["messages"][0]["payload"] == "ready"


def test_http_plan_create_persists_task(running_http_hub, tmp_path):
    base, _ = running_http_hub
    result = _request(base, "/api/coord/plan_create", data={
        "root": str(tmp_path), "plan_id": "plan_binding", "title": "Binding plan",
        "tasks": {"task_first": {"title": "First task", "work_status": "planned"}},
    })
    assert result["success"] is True, result
    assert result["plan"]["tasks"]["task_first"]["title"] == "First task"


def test_http_plan_board_view_returns_task(running_http_hub, tmp_path):
    base, _ = running_http_hub
    root = str(tmp_path)
    assert _request(base, "/api/coord/plan_create", data={
        "root": root, "plan_id": "plan_binding", "title": "Binding plan",
        "tasks": {"task_first": {"title": "First task", "work_status": "planned"}},
    })["success"] is True
    result = _request(base, "/api/coord/plan_board_view", data={"root": root, "plan_id": "plan_binding"})
    assert result["success"] is True, result
    assert "First task" in json.dumps(result)


def test_http_pubsub_publish_persists_message(running_http_hub):
    base, _ = running_http_hub
    result = _request(base, "/api/coord/pubsub_publish", data={"topic": "binding", "message": "ready"})
    assert result["success"] is True, result
    received = _request(base, "/api/coord/pubsub_poll", data={"topic": "binding", "after_seq": 0})
    assert received["messages"][0]["payload"] == "ready"


def test_http_pubsub_poll_returns_published_message(running_http_hub):
    base, _ = running_http_hub
    assert _request(base, "/api/coord/pubsub_publish", data={"topic": "binding", "message": "ready"})["success"] is True
    result = _request(base, "/api/coord/pubsub_poll", data={"topic": "binding", "after_seq": 0})
    assert result["success"] is True, result
    assert result["messages"][0]["payload"] == "ready"


def test_mcp_worktree_lease_rejects_non_repository(coord_call):
    result = coord_call("worktree_lease", branch="fixture-branch")
    assert result["success"] is False
    assert result["mutation_applied"] is False
    assert result["operation_not_started"] is True


def test_mcp_worktree_release_rejects_unavailable_checkout(coord_call, tmp_path):
    result = coord_call("worktree_release", worktree_id="worktree_missing",
                        worktree_path=str(tmp_path / "missing"), delete_branch=False)
    assert result["success"] is False
    assert "unavailable" in result["error"]
    assert not (tmp_path / "missing").exists()


def test_mcp_task_cleanup_rejects_unbound_session(coord_call):
    result = coord_call("task_cleanup_worktree", task_id="task-31")
    assert result["success"] is False, result
    assert result["error_code"] == "task_session_binding_mismatch"
    assert result["mutation_applied"] is False


def test_http_incident_record_and_find_are_scoped(running_http_hub, tmp_path):
    base, _ = running_http_hub
    path = "/api/agent-state/incidents"
    record = {"action": "record", "root": str(tmp_path), "operation_class": "test",
              "message": "Fixture reader timeout", "state_revision": "fixture",
              "root_cause": "Fixture reader exceeded its deadline", "exit_code": 1}
    saved = _request(base, path, data=record)
    assert saved["success"] is True, saved
    found = _request(base, path, data={"action": "find", "root": str(tmp_path),
                                     "query": "Fixture reader timeout"})
    assert found["success"] is True, found
    assert any(row["incident_id"] == saved["incident"]["incident_id"] for row in found["incidents"])


def test_http_blackboard_rejects_stale_version(running_http_hub, tmp_path):
    from urllib.error import HTTPError
    from urllib.request import Request, urlopen

    base, _ = running_http_hub
    path = "/api/agent-state/blackboard"
    update = {"root": str(tmp_path), "task_id": "task-31", "board_id": "task-31",
              "action": "update", "section": "plan", "content": "First", "author": "fixture",
              "expected_version": 0}
    saved = _request(base, path, data=update)
    assert saved["success"] is True and saved["version"] == 1
    request = Request(base + path, data=json.dumps({**update, "content": "Stale"}).encode(),
                      headers={"Content-Type": "application/json"})
    try:
        response = urlopen(request, timeout=15)
    except HTTPError as exc:
        response = exc
    with response:
        assert response.status == 409
        conflict = json.load(response)
    assert conflict["version_conflict"] is True and conflict["current_version"] == 1


def test_http_event_page_returns_task_events(running_http_hub, tmp_path):
    from local_ai_hub.agent_events import AgentEvent

    base, app = running_http_hub
    stream = "task:task-31"
    for step in (1, 2):
        result = app.agent_state.append(AgentEvent.create(stream, "task.updated", {"step": step}, f"fixture-{step}"))
        assert result.error is None
    result = _request(base, "/api/agent-state/events", query={
        "root": str(tmp_path), "stream_id": stream, "after_seq": result.seq - 1, "limit": 1,
    })
    assert result["success"] is True
    assert result["events"][0]["payload"] == {"step": 2}


def test_mcp_task_get_returns_persisted_state(coord_call):
    result = coord_call("task_get", task_id="task-31")
    assert result["success"] is True, result
    assert result["task"]["task_id"] == "task-31"
    assert result["task"]["status"] == "planned"
    assert result["task"]["binding_revision"]


def test_mcp_task_list_filters_persisted_contract(coord_call):
    result = coord_call("task_list", query="HTTP route acceptance")
    assert result["success"] is True, result
    assert [task["task_id"] for task in result["tasks"]] == ["task-31"]
