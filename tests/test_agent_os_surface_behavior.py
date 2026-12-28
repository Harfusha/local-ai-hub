"""In-process HTTP behavior for Agent OS public routes."""
import json
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from local_ai_hub.agent_identity import AgentScope, MemoryKind
from local_ai_hub.agent_memory import MemoryRecord
from tests.test_http_route_operation_acceptance import running_http_hub


def _request(base, path, *, data=None, query=None):
    if query:
        path += "?" + urlencode(query)
    body = json.dumps(data).encode("utf-8") if data is not None else None
    request = Request(base + path, data=body, headers={"Content-Type": "application/json"})
    with urlopen(request, timeout=15) as response:
        assert response.status == 200
        return json.load(response)


def test_task_listing_returns_scoped_persisted_task(running_http_hub, tmp_path):
    base, _app = running_http_hub
    result = _request(base, "/api/agent-state/tasks", query={"root": str(tmp_path), "limit": 10})
    assert result["success"] is True
    assert [task["task_id"] for task in result["tasks"]] == ["task-31"]
    assert result["tasks"][0]["contract"]["goal"] == "HTTP route acceptance"


def test_memory_lookup_returns_only_requested_session(running_http_hub, tmp_path):
    base, app = running_http_hub
    for session, value in (("session-a", "selected"), ("session-b", "private")):
        app.agent_memory.record(MemoryRecord.create(
            kind=MemoryKind.FACT, scope=AgentScope.SESSION, scope_id=session,
            key="surface-test", value=value, provenance={},
        ), actor="user")
    result = _request(base, "/api/agent-state/memory", query={
        "scope": "session", "session_id": "session-a", "key": "surface-test",
    })
    assert result["success"] is True
    assert [record["value"] for record in result["records"]] == ["selected"]
    assert all(record["scope_id"] == "session-a" for record in result["records"])


def test_plan_edit_persists_revision_and_board(running_http_hub, tmp_path):
    base, _app = running_http_hub
    root = str(tmp_path)
    created = _request(base, "/api/coord/plan_create", data={
        "root": root, "plan_id": "plan_surface", "title": "Surface plan",
        "tasks": {"task_one": {"title": "Original", "work_status": "planned"}},
    })
    assert created["success"] is True
    edited = _request(base, "/api/coord/plan_task_edit", data={
        "root": root, "plan_id": "plan_surface", "task_id": "task_one",
        "expected_revision": created["file_revision"],
        "task_data": {"title": "Updated", "work_status": "in_progress"},
    })
    assert edited["success"] is True
    assert edited["file_revision"] != created["file_revision"]
    board = _request(base, "/api/coord/plan_board_view", data={
        "root": root, "plan_id": "plan_surface", "query": "task_one",
    })
    assert board["success"] is True
    assert "Updated" in json.dumps(board)
