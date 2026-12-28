import asyncio

from local_ai_hub import mcp_server
from local_ai_hub.client import HubClient
from local_ai_hub.features import FeatureSet
from tests.agent_fixture_support import bootstrap_project
from tests.test_http_route_operation_acceptance import running_http_hub


def test_plan_lifecycle_direct_http(running_http_hub, tmp_path):
    from tests.test_agent_os_surface_behavior import _request

    base, _app = running_http_hub
    root = tmp_path / "direct-plan-project"
    bootstrap_project(root)

    def post(path, **payload):
        return _request(base, path, data={"root": str(root), **payload})

    initialized = post("/api/coord/plan_init")
    assert initialized["success"], initialized
    created = post("/api/coord/plan_create", plan_id="plan_direct", title="Direct HTTP")
    assert created["success"], created
    valid = post("/api/coord/plan_validate", plan_id="plan_direct")
    assert valid["valid"], valid
    archived = post("/api/coord/plan_archive", plan_id="plan_direct", expected_revision=created["file_revision"])
    assert archived["success"], archived
    detail = post("/api/coord/plan_get", plan_id="plan_direct")
    assert detail["plan"]["lifecycle"] == "archived", detail


def test_plan_lifecycle_through_mcp_http(running_http_hub, tmp_path, monkeypatch):
    base_url, app = running_http_hub
    root = tmp_path / "plan-project"
    bootstrap_project(root)
    client = HubClient(auto_start=False)
    client.base_url = base_url
    client._http_port = int(base_url.rsplit(":", 1)[1])
    monkeypatch.setattr(mcp_server, "CLIENT", client)
    monkeypatch.setattr(mcp_server, "CFG", app.config)
    monkeypatch.setattr(mcp_server, "FEATURES", FeatureSet({"features": {"coord": True}}))
    monkeypatch.setattr(mcp_server, "ADOPTION_METRICS", None)
    monkeypatch.setattr(mcp_server._ACCOUNTING_REPORTER, "record", lambda *a, **k: None)

    def call(action, **arguments):
        _, result = asyncio.run(mcp_server.mcp.call_tool(
            "local_ai_coord", {"action": action, "root": str(root), **arguments}
        ))
        return result

    assert call("plan_init")["success"]
    created = call("plan_create", plan_id="plan_fixture", title="Fixture")
    assert created["success"], created
    edited = call("plan_task_edit", plan_id="plan_fixture", task_id="task_fixture",
                  task_data={"title": "Check", "work_status": "planned"},
                  expected_revision=created["file_revision"])
    assert edited["success"], edited
    deleted = call("plan_task_delete", plan_id="plan_fixture", task_id="task_fixture",
                   expected_revision=edited["file_revision"])
    assert deleted["success"], deleted
    valid = call("plan_validate", plan_id="plan_fixture")
    assert valid["valid"], valid
    archived = call("plan_archive", plan_id="plan_fixture", expected_revision=deleted["file_revision"])
    assert archived["success"], archived
    detail = call("plan_get", plan_id="plan_fixture")
    assert detail["plan"]["lifecycle"] == "archived", detail
    pending = call("ask", session_id="fixture-session", question="Which option?")
    assert "question" in pending, pending
    assert pending["question"]["status"] == "pending", pending
    answered = call("answer", question_id=pending["question"]["question_id"], answer="Option A")
    assert answered["question"]["answer"] == "Option A", answered
