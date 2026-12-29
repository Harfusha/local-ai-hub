"""Operation-specific behavior coverage for unlinked local_ai_coord actions."""

import asyncio
import json
from types import SimpleNamespace
from pathlib import Path
from urllib.parse import quote

import mcp.types as mcp_types
import pytest

from local_ai_hub import mcp_server
from local_ai_hub import http_server
from local_ai_hub.agent_events import AgentStateStore
from local_ai_hub.agent_identity import ScopeContext
from local_ai_hub.agent_tasks import GoalContract, TaskCheckpoint, TaskStore
from local_ai_hub.project_config import resolve_project_context
from local_ai_hub.state_paths import configured_state_dir
from tests.agent_fixture_support import bootstrap_project, task_contract



def _repository_coordination_id(root: str) -> str:
    return resolve_project_context(
        root, configured_state_dir(mcp_server.load_config())
    ).coordination_id


class CoordBackend:
    def __init__(self, response):
        self.response = response
        self.calls = []

    def coord(self, **payload):
        self.calls.append(payload)
        return self.response


@pytest.mark.parametrize("damage", ["missing_plan", "missing_revision", "partial_plan"])
def test_plan_get_returns_revision_bound_summary_when_projection_is_partial(monkeypatch, tmp_path, damage):
    backend = CoordBackend({
        "success": True,
        "plan": {
            "id": "plan_x",
            "title": "Complete",
            "tasks": {f"task_{i}": {"title": f"Task {i}"} for i in range(100)},
        },
        "file_revision": "f" * 64,
        "rel_path": ".local-ai-hub/plans/plan_x.plan.json",
    })
    monkeypatch.setattr(mcp_server.FEATURES, "coord", True)
    monkeypatch.setattr(mcp_server, "CLIENT", backend)
    original = mcp_server.compact_result
    damage_applied = False

    def damaged_projection(value, **kwargs):
        nonlocal damage_applied
        result = original(value, **kwargs)
        if isinstance(result, dict) and "plan" in result:
            damage_applied = True
            result = dict(result)
            if damage == "missing_plan":
                result.pop("plan")
            elif damage == "missing_revision":
                result.pop("file_revision", None)
            else:
                result["plan"] = {"id": "plan_x"}
        return result

    monkeypatch.setattr(mcp_server, "compact_result", damaged_projection)
    result = mcp_server.local_ai_coord(
        action="plan_get", root=str(tmp_path), plan_id="plan_x", max_response_tokens=1024,
    )
    assert damage_applied
    assert result["success"] is True, result
    assert result["partial"] is True
    assert result["complete"] is False
    assert result["plan_summary"]["task_count"] == 100
    assert result["plan_id"] == "plan_x"
    assert result["file_revision"] == "f" * 64
    assert result["rel_path"] == ".local-ai-hub/plans/plan_x.plan.json"


@pytest.mark.parametrize("budget", [128, 256, 1000, 3000])
def test_plan_get_wire_complete_result_preserves_plan_and_revision(monkeypatch, tmp_path, budget):
    plan = {"id": "plan_x", "description": "abcdefghij" * 400,
            "tasks": {f"task_{i}": {"title": f"Task {i}"} for i in range(40)}}
    revision = "f" * 64
    monkeypatch.setattr(mcp_server.FEATURES, "coord", True)
    monkeypatch.setattr(mcp_server, "CLIENT", CoordBackend({
        "success": True, "plan": plan, "file_revision": revision,
        "rel_path": ".local-ai-hub/plans/plan_x.plan.json",
    }))
    raw = asyncio.run(mcp_server.mcp.call_tool("local_ai_coord", {
        "action": "plan_get", "root": str(tmp_path), "plan_id": "plan_x",
        "max_response_tokens": budget, "response_profile": "compact",
    }))
    content = raw[0][0] if isinstance(raw, tuple) else raw[0]
    visible = json.loads(content.text)
    response = raw[1] if isinstance(raw, tuple) else visible
    if response.get("success") is True and response.get("complete") is True:
        assert response.get("plan") == plan
        assert response.get("file_revision") == revision
        assert visible["plan_id"] == plan["id"]
        assert visible["file_revision"] == revision
    elif response.get("success") is True:
        assert response["partial"] is True
        assert response["complete"] is False


@pytest.mark.parametrize("budget", [1000, 3000])
def test_large_plan_partial_summary_preserves_recovery_identity(monkeypatch, tmp_path, budget):
    plan = {"id": "plan_x", "description": "abcdefghij" * 10000, "tasks": {}}
    revision = "f" * 64
    rel_path = ".local-ai-hub/plans/plan_x.plan.json"
    monkeypatch.setattr(mcp_server.FEATURES, "coord", True)
    monkeypatch.setattr(mcp_server, "CLIENT", CoordBackend({
        "success": True, "plan": plan, "file_revision": revision, "rel_path": rel_path,
    }))

    raw = asyncio.run(mcp_server.mcp.call_tool("local_ai_coord", {
        "action": "plan_get", "root": str(tmp_path), "plan_id": "plan_x",
        "max_response_tokens": budget, "response_profile": "compact",
    }))
    content = raw[0][0] if isinstance(raw, tuple) else raw[0]
    response = json.loads(content.text)
    assert response["success"] is True
    assert response["partial"] is True
    assert response["complete"] is False
    assert response.get("plan_summary", {}).get("task_count") == 0, response
    assert response["plan_id"] == "plan_x"
    assert response["file_revision"] == revision
    assert response["rel_path"] == rel_path
    assert isinstance(raw, tuple)
    assert raw[1]["plan_id"] == response["plan_id"]
    assert raw[1]["file_revision"] == response["file_revision"]
    assert raw[1]["rel_path"] == response["rel_path"]


def test_plan_get_incomplete_identity_without_a_plan(monkeypatch, tmp_path):
    revision = "f" * 64
    rel_path = ".local-ai-hub/plans/plan_x.plan.json"
    monkeypatch.setattr(mcp_server.FEATURES, "coord", True)
    monkeypatch.setattr(mcp_server, "CLIENT", CoordBackend({
        "success": True,
        "file_revision": revision,
        "rel_path": rel_path,
    }))

    result = mcp_server.local_ai_coord(action="plan_get", root=str(tmp_path), plan_id="plan_x")

    assert result["success"] is False
    assert "incomplete" in result["error"].lower()
    assert result["plan_id"] == "plan_x"
    assert result["file_revision"] == revision
    assert result["rel_path"] == rel_path


def test_large_plan_recovery_detects_revision_change_between_source_slices(monkeypatch, tmp_path):
    from local_ai_hub.repo_plan.workspace import RepoPlanWorkspace

    workspace = RepoPlanWorkspace(tmp_path)
    workspace.init_workspace()
    created = workspace.create_plan(plan_id="plan_large", title="Large", description="abcdefghij" * 800)
    monkeypatch.setattr(mcp_server.FEATURES, "coord", True)
    monkeypatch.setattr(mcp_server, "CLIENT", CoordBackend(workspace.get_plan("plan_large")))
    monkeypatch.setattr(mcp_server, "_workspace", str(tmp_path))
    raw = asyncio.run(mcp_server.mcp.call_tool("local_ai_coord", {
        "action": "plan_get", "root": str(tmp_path), "plan_id": "plan_large",
        "max_response_tokens": 1000, "response_profile": "compact",
    }))
    content = raw[0][0] if isinstance(raw, tuple) else raw[0]
    response = json.loads(content.text)
    assert response["success"] is True
    assert response["partial"] is True
    assert response["complete"] is False
    assert response["file_revision"] == created["file_revision"]
    first = mcp_server.local_ai_artifact(action="source", root=str(tmp_path), path=response["rel_path"], line_start=1, line_end=2)
    assert first["file_sha256"] == response["file_revision"]
    workspace.update_plan("plan_large", title="Updated", expected_revision=created["file_revision"])
    second = mcp_server.local_ai_artifact(action="source", root=str(tmp_path), path=response["rel_path"], line_start=3, line_end=4)
    assert second["file_sha256"] != response["file_revision"]


@pytest.mark.parametrize("action", ["plan_update", "plan_task_edit"])
def test_plan_mutation_budget_reports_actual_write(monkeypatch, tmp_path, action):
    from local_ai_hub.repo_plan.workspace import RepoPlanWorkspace

    workspace = RepoPlanWorkspace(tmp_path)
    workspace.init_workspace()
    created = workspace.create_plan(plan_id="plan_budget", title="Original", description="x" * 8000)
    if action == "plan_task_edit":
        created = workspace.edit_task("plan_budget", "task_one", title="Original", expected_revision=created["file_revision"])

    class WorkspaceBackend:
        def coord(self, action, **payload):
            payload.pop("root", None)
            if action == "plan_update":
                return workspace.update_plan(**payload)
            task_data = payload.pop("task_data")
            return workspace.edit_task(**payload, **task_data)

    monkeypatch.setattr(mcp_server.FEATURES, "coord", True)
    monkeypatch.setattr(mcp_server, "CLIENT", WorkspaceBackend())
    token = mcp_server._CURRENT_RESPONSE_OPTIONS.set({"tool": "local_ai_coord", "max_response_tokens": 180, "response_profile": "compact"})
    try:
        kwargs = {"action": action, "root": str(tmp_path), "plan_id": "plan_budget", "expected_revision": created["file_revision"]}
        if action == "plan_update":
            kwargs["title"] = "Updated"
        else:
            kwargs.update(task_id="task_one", task_data={"title": "Updated"})
        changed = mcp_server.local_ai_coord(**kwargs)
        assert changed["mutation_applied"] is True
        persisted = workspace.get_plan("plan_budget")
        assert (persisted["plan"]["title"] if action == "plan_update" else persisted["plan"]["tasks"]["task_one"]["title"]) == "Updated"
        kwargs["expected_revision"] = persisted["file_revision"]
        unchanged = mcp_server.local_ai_coord(**kwargs)
        assert unchanged["mutation_applied"] is False
    finally:
        mcp_server._CURRENT_RESPONSE_OPTIONS.reset(token)


class ApiBackend:
    def __init__(self, response):
        self.response = response
        self.calls = []

    def post(self, path, payload, **kwargs):
        if path != "/api/telemetry/tool-accounting":
            self.calls.append((path, payload, kwargs))
        return self.response

    def get(self, path, **kwargs):
        self.calls.append((path, None, kwargs))
        return self.response


def test_local_ai_coord_task_get_forwards_task_and_root_identity(monkeypatch, tmp_path):
    root = str(tmp_path.resolve())
    backend = CoordBackend(
        {"success": True, "summary": "task t-get-1 is active", "task": {
            "task_id": "t-get-1", "status": "active", "checkpoint_revision": "a" * 64,
            "checkpoint": {
                "phase": "verify", "next_action": "verify", "affected_paths": [],
                "evidence_ids": [], "blockers": [], "state_data": {},
            },
        }}
    )
    monkeypatch.setattr(mcp_server.FEATURES, "coord", True)
    monkeypatch.setattr(mcp_server, "CLIENT", backend)

    result = mcp_server.local_ai_coord(
        action="task_get", task_id="t-get-1", root=root, include_stale=True
    )

    assert backend.calls == [{
        "action": "task_get", "task_id": "t-get-1", "contract": None,
        "checkpoint": None, "status": "", "reason": "", "root": root,
        "include_stale": True,
    }]
    assert result["success"] is True
    assert result["summary"] == "task t-get-1 is active"
    assert result["task"]["checkpoint_revision"] == "a" * 64


def test_local_ai_coord_task_checkpoint_preserves_checkpoint_payload(monkeypatch, tmp_path):
    root = str(tmp_path.resolve())
    checkpoint = {
        "phase": "verify", "next_action": "run focused suite", "affected_paths": [],
        "evidence_ids": [], "blockers": [], "state_data": {"revision": "r17"},
    }
    backend = CoordBackend({"success": True, "summary": "checkpoint recorded for t-check-1"})
    monkeypatch.setattr(mcp_server.FEATURES, "coord", True)
    monkeypatch.setattr(mcp_server, "CLIENT", backend)

    result = mcp_server.local_ai_coord(
        action="task_checkpoint", task_id="t-check-1", checkpoint=checkpoint, root=root,
        max_response_tokens=768,
    )

    assert backend.calls == [{
        "action": "task_checkpoint", "task_id": "t-check-1", "contract": None,
        "checkpoint": checkpoint, "status": "", "reason": "", "root": root,
        "include_stale": False, "response_budget_tokens": 768,
    }]
    assert result["success"] is True
    assert result["summary"] == "checkpoint recorded for t-check-1"


def test_local_ai_coord_task_checkpoint_requires_canonical_nested_payload(monkeypatch, tmp_path):
    root = str(tmp_path.resolve())
    backend = CoordBackend({"success": True})
    monkeypatch.setattr(mcp_server.FEATURES, "coord", True)
    monkeypatch.setattr(mcp_server, "CLIENT", backend)

    with pytest.raises(TypeError, match="unexpected keyword argument 'state_data'"):
        mcp_server.local_ai_coord(
            action="task_checkpoint", task_id="t-check-2", root=root,
            phase="verify", next_action="run focused checks", paths=[],
            evidence_ids=[], blockers=[], state_data={},
        )
    empty = mcp_server.local_ai_coord(
        action="task_checkpoint", task_id="t-check-2", root=root, checkpoint={},
    )

    assert empty["success"] is False
    assert empty["status_code"] == 400
    assert backend.calls == []


@pytest.mark.parametrize("extra", ["state_data_omitted", "revision", "unknown"])
def test_task_checkpoint_rejects_noncanonical_fields_before_transport(monkeypatch, tmp_path, extra):
    backend = CoordBackend({"success": True})
    monkeypatch.setattr(mcp_server.FEATURES, "coord", True)
    monkeypatch.setattr(mcp_server, "CLIENT", backend)
    result = mcp_server.local_ai_coord(
        action="task_checkpoint", task_id="fixture", root=str(tmp_path.resolve()),
        checkpoint={"phase": "tests", "next_action": "verify", "affected_paths": [],
                    "evidence_ids": [], "blockers": [], "state_data": {}, extra: ["private-value"]},
    )
    assert backend.calls == []
    assert result["status_code"] == 400
    assert "private-value" not in str(result)


def test_local_ai_coord_task_transition_forwards_target_state_and_reason(monkeypatch, tmp_path):
    root = str(tmp_path.resolve())
    backend = CoordBackend({"success": True, "summary": "task t-transition-1 moved to verifying"})
    monkeypatch.setattr(mcp_server.FEATURES, "coord", True)
    monkeypatch.setattr(mcp_server, "CLIENT", backend)

    result = mcp_server.local_ai_coord(
        action="task_transition", task_id="t-transition-1", status="verifying",
        reason="focused checks are ready", root=root, max_response_tokens=768,
    )

    assert backend.calls == [{
        "action": "task_transition", "task_id": "t-transition-1", "contract": None,
        "checkpoint": None, "status": "verifying", "reason": "focused checks are ready",
        "root": root, "include_stale": False, "response_budget_tokens": 768,
    }]
    assert result["success"] is True
    assert result["summary"] == "task t-transition-1 moved to verifying"


def test_local_ai_coord_task_list_forwards_pagination_and_filters(monkeypatch, tmp_path):
    root = str(tmp_path.resolve())
    backend = CoordBackend({"success": True, "summary": "one active task", "tasks": [{"task_id": "t-list-1"}]})
    monkeypatch.setattr(mcp_server.FEATURES, "coord", True)
    monkeypatch.setattr(mcp_server, "CLIENT", backend)

    result = mcp_server.local_ai_coord(
        action="task_list", status="active", root=root, include_stale=True,
        limit=25, offset=50, query="pagination", owner="agent-1",
    )

    assert backend.calls == [{
        "action": "task_list", "task_id": "", "contract": None,
        "checkpoint": None, "status": "active", "reason": "", "root": root,
        "include_stale": True,
        "query": "pagination", "limit": 25, "offset": 50, "owner": "agent-1",
    }]
    assert result["success"] is True
    assert result["summary"] == "one active task"


def test_local_ai_coord_task_list_uses_bounded_default_page(monkeypatch, tmp_path):
    root = str(tmp_path.resolve())
    backend = CoordBackend({"success": True, "tasks": []})
    monkeypatch.setattr(mcp_server.FEATURES, "coord", True)
    monkeypatch.setattr(mcp_server, "CLIENT", backend)

    mcp_server.local_ai_coord(action="task_list", root=root)

    assert backend.calls[0]["limit"] == 20


def test_local_ai_coord_task_complete_forwards_reason_and_identity(monkeypatch, tmp_path):
    root = str(tmp_path.resolve())
    backend = CoordBackend({"success": True, "summary": "task t-done-1 completed"})
    monkeypatch.setattr(mcp_server.FEATURES, "coord", True)
    monkeypatch.setattr(mcp_server, "CLIENT", backend)

    result = mcp_server.local_ai_coord(
        action="task_complete", task_id="t-done-1", reason="acceptance receipts attached", root=root,
        max_response_tokens=768,
    )

    assert backend.calls == [{
        "action": "task_complete", "task_id": "t-done-1", "contract": None,
        "checkpoint": None, "status": "", "reason": "acceptance receipts attached",
        "root": root, "include_stale": False, "response_budget_tokens": 768,
    }]
    assert result["success"] is True
    assert result["summary"] == "task t-done-1 completed"


def test_local_ai_coord_memo_put_is_private_and_never_dispatches(monkeypatch, tmp_path):
    root = str(tmp_path.resolve())
    backend = ApiBackend({"success": True, "summary": "memo stored", "key": "handoff:cli"})
    monkeypatch.setattr(mcp_server.FEATURES, "coord", True)
    monkeypatch.setattr(mcp_server, "CLIENT", backend)

    result = mcp_server.local_ai_coord(
        action="memo_put", root=root, key="handoff:cli", value="CLI audit complete",
        ttl_seconds=3600,
    )

    assert result["success"] is False
    assert "Unknown local_ai_coord action 'memo_put'" in result["error"]
    assert backend.calls == []


def test_local_ai_coord_memo_search_is_private_and_never_dispatches(monkeypatch, tmp_path):
    root = str(tmp_path.resolve())
    backend = ApiBackend({"success": True, "summary": "one matching memo", "records": [{"key": "handoff:cli"}]})
    monkeypatch.setattr(mcp_server.FEATURES, "coord", True)
    monkeypatch.setattr(mcp_server, "CLIENT", backend)

    result = mcp_server.local_ai_coord(
        action="memo_search", root=root, query="CLI audit"
    )

    assert result["success"] is False
    assert "Unknown local_ai_coord action 'memo_search'" in result["error"]
    assert backend.calls == []


def test_local_ai_coord_memo_delete_is_private_and_never_dispatches(monkeypatch, tmp_path):
    root = str(tmp_path.resolve())
    backend = ApiBackend({"success": True, "summary": "memo deleted", "key": "handoff:old"})
    monkeypatch.setattr(mcp_server.FEATURES, "coord", True)
    monkeypatch.setattr(mcp_server, "CLIENT", backend)

    result = mcp_server.local_ai_coord(
        action="memo_delete", root=root, key="handoff:old"
    )

    assert result["success"] is False
    assert "Unknown local_ai_coord action 'memo_delete'" in result["error"]
    assert backend.calls == []


def test_local_ai_coord_claim_forwards_owned_paths_and_lease_identity(monkeypatch, tmp_path):
    root = str(tmp_path.resolve())
    paths = ["tools/surface_inventory.py", "tests/test_surface_inventory.py"]
    backend = ApiBackend({"success": True, "lease_id": "lease_0123456789abcdef0123"})
    monkeypatch.setattr(mcp_server.FEATURES, "coord", True)
    monkeypatch.setattr(mcp_server, "CLIENT", backend)

    result = mcp_server.local_ai_coord(
        action="claim", root=root, owner="execution-lease-t01", paths=paths,
        ttl_seconds=1200, purpose="T01 matcher tests"
    )

    assert backend.calls == [(
        "/api/leases/claim_batch",
        {"owner": "execution-lease-t01", "root": root, "paths": paths, "ttl_seconds": 1200, "purpose": "T01 matcher tests"},
        {},
    )]
    assert result["success"] is True
    assert result["lease_id"] == "lease_0123456789abcdef0123"
    assert result["mutation_applied"] is True


@pytest.mark.parametrize("action", ["claim", "release", "renew", "leases"])
def test_registered_local_ai_coord_lease_actions_have_no_tenant_selector(monkeypatch, tmp_path, action):
    from local_ai_hub.features import FeatureSet

    root = str(tmp_path.resolve())
    backend = ApiBackend({"success": True, "summary": "lease accepted",
                          "lease_id": "lease_0123456789abcdef0123", "released_rows": 1})
    monkeypatch.setattr(mcp_server, "FEATURES", FeatureSet({"coord": True}))
    monkeypatch.setattr(mcp_server, "CLIENT", backend)
    monkeypatch.setattr(mcp_server._ACCOUNTING_REPORTER, "record", lambda *args, **kwargs: None)
    monkeypatch.setattr(mcp_server.CONTEXT_LEDGER, "record", lambda **kwargs: None)
    monkeypatch.setattr(
        mcp_server,
        "load_operational_mode",
        lambda *args, **kwargs: mcp_server.OperationalModeSnapshot("active", 0, None),
    )
    arguments = {"action": action, "root": root}
    if action == "claim":
        arguments["paths"] = ["src/example.py"]
    elif action in {"release", "renew"}:
        arguments["lease_id"] = "lease-42"

    tool_result = asyncio.run(mcp_server.mcp.call_tool("local_ai_coord", arguments))
    contents, _structured = tool_result if isinstance(tool_result, tuple) else (tool_result, None)
    result = json.loads(contents[0].text)

    assert backend.calls[0][2] == {}
    assert result["success"] is True


def _direct_post(app, path, payload):
    handler = object.__new__(http_server.Handler)
    handler.path = path
    handler.headers = {"Content-Type": "application/json", "X-LocalAI-Agent": "T08-test"}
    replies = []
    handler._begin_trace = lambda _path: None
    handler._require_authorized = lambda: True
    handler._read_json = lambda: payload
    handler._send = lambda status, body: replies.append((status, body))
    previous_app = http_server.APP
    http_server.APP = app
    try:
        http_server.Handler.do_POST(handler)
    finally:
        http_server.APP = previous_app
    assert len(replies) == 1
    return replies[0]


def _assert_candidate_import_origin():
    candidate_root = Path(__file__).resolve().parents[1]
    assert Path(mcp_server.__file__).resolve() == (
        candidate_root / "src" / "local_ai_hub" / "mcp_server.py"
    )
    assert Path(http_server.__file__).resolve() == (
        candidate_root / "src" / "local_ai_hub" / "http_server.py"
    )


def test_http_agent_task_rejects_unknown_action_without_store_mutation(tmp_path, monkeypatch):
    _assert_candidate_import_origin()
    monkeypatch.setattr(http_server, "_http_mode_gate_error", lambda *_args, **_kwargs: None)
    state_store = AgentStateStore(tmp_path / "agent-state.sqlite3")
    tasks = TaskStore(state_store)
    app = SimpleNamespace(agent_state=state_store, agent_tasks=tasks, config={"security": {}})

    status, result = _direct_post(
        app, "/api/agent-state/tasks",
        {"action": "delete_all", "task_id": "task-1", "root": str(tmp_path.resolve())},
    )

    assert status == 400
    assert result["success"] is False
    assert result["error"] == "unknown task action"
    assert tasks.list_tasks().tasks == ()
    assert state_store.events("task:task-1") == []


def test_local_ai_coord_task_rollback_restores_and_persists_previous_checkpoint(
    monkeypatch, tmp_path
):
    _assert_candidate_import_origin()
    monkeypatch.setattr(http_server, "_http_mode_gate_error", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(
        mcp_server, "load_operational_mode",
        lambda *_args, **_kwargs: SimpleNamespace(mode="active", revision=1, degraded=False),
    )
    project_id = bootstrap_project(tmp_path)
    db_path = tmp_path / "state" / "agent_state.sqlite"
    state_store = AgentStateStore(db_path)
    tasks = TaskStore(state_store)
    from local_ai_hub.work_fencing import FencingLeaseStore
    tasks.fencing_store = FencingLeaseStore(tmp_path / "task-fences.sqlite3")
    task_id = "task-rollback-acceptance"
    target = tmp_path / "rollback-target.txt"
    target.write_text("baseline", encoding="utf-8")
    tasks.create(
        task_contract("exercise rollback"),
        ScopeContext(
            repository_id=project_id,
            task_id=task_id,
            session_id="api-token-default",
        ),
        task_id=task_id,
        repo_root=str(tmp_path.resolve()),
    )
    tasks.checkpoint(
        task_id,
        TaskCheckpoint(
            phase="baseline",
            state_data={
                "file_snapshots": {str(target): "baseline"},
            },
        ),
    )
    target.write_text("changed", encoding="utf-8")
    tasks.checkpoint(
        task_id,
        TaskCheckpoint(
            phase="changed",
            state_data={
                "file_snapshots": {str(target): "changed"},
            },
        ),
    )
    app = SimpleNamespace(agent_state=state_store, agent_tasks=tasks, config={"security": {}})
    monkeypatch.setattr(http_server, "APP", app)
    monkeypatch.setattr(mcp_server.FEATURES, "coord", True)
    claim_status, claim = _direct_post(app, "/api/agent-state/tasks", {
        "action": "claim", "root": str(tmp_path.resolve()), "task_id": task_id,
        "owner": "T08-test", "session_id": "api-token-default",
        "client_instance_id": "rollback-test",
    })
    assert claim_status == 200, claim
    monkeypatch.setitem(
        mcp_server._OPENCODE_TASK_ATTEMPT_FENCES,
        ("api-token-default", task_id), claim["attempt_fence"],
    )
    dispatched = []

    def post_without_socket(path, payload, **_kwargs):
        assert path == "/api/agent-state/tasks"
        assert payload["action"] == "rollback"
        assert payload["task_id"] == task_id
        status, response = _direct_post(app, path, payload)
        dispatched.append((status, response))
        assert status == 200, response
        return response

    monkeypatch.setattr(mcp_server.CLIENT, "post", post_without_socket)
    from mcp.server.lowlevel.server import request_ctx

    session_token = request_ctx.set(
        SimpleNamespace(meta={"ai.opencode/sessionID": "api-token-default"})
    )
    try:
        before_rejections = tasks.get(task_id)
        before_events = state_store.events(f"task:{task_id}")
        for malformed_reason in ("", " \t", None, 42):
            rejected_wire = asyncio.run(mcp_server.mcp.call_tool(
                "local_ai_coord", {
                    "action": "task_rollback", "task_id": task_id,
                    "root": str(tmp_path.resolve()), "reason": malformed_reason,
                },
            ))
            rejected_content = rejected_wire[0][0] if isinstance(rejected_wire, tuple) else rejected_wire[0]
            rejected = json.loads(rejected_content.text)
            assert rejected["success"] is False, rejected
            assert dispatched == []
            assert target.read_text(encoding="utf-8") == "changed"
            assert tasks.get(task_id) == before_rejections
            assert state_store.events(f"task:{task_id}") == before_events
        tool_result = asyncio.run(
            mcp_server.mcp.call_tool(
                "local_ai_coord", {
                    "action": "task_rollback", "task_id": task_id,
                    "root": str(tmp_path.resolve()),
                }
            )
        )
    finally:
        request_ctx.reset(session_token)
    if isinstance(tool_result, tuple):
        content = tool_result[0][0]
    else:
        assert isinstance(tool_result, list)
        content = tool_result[0]
    assert isinstance(content, mcp_types.TextContent)
    result = json.loads(content.text)

    assert result["success"] is True, json.dumps({"result": result, "dispatched": dispatched})
    assert target.read_text(encoding="utf-8") == "baseline"
    reopened = TaskStore(AgentStateStore(db_path))
    persisted = reopened.get(task_id)
    assert persisted is not None
    assert persisted.checkpoint.phase == "baseline"
    assert reopened.state_store.events(f"task:{task_id}")[-1].kind == "task.rolled_back"


def test_local_ai_coord_feature_disabled_rejects_valid_action_before_backend_dispatch(monkeypatch):
    _assert_candidate_import_origin()

    class NeverDispatch:
        def __getattr__(self, name):
            raise AssertionError(f"disabled local_ai_coord reached CLIENT.{name}")

    monkeypatch.setattr(
        mcp_server, "load_operational_mode",
        lambda *_args, **_kwargs: SimpleNamespace(mode="active", revision=1, degraded=False),
    )
    monkeypatch.setattr(mcp_server.FEATURES, "coord", False)
    monkeypatch.setattr(mcp_server, "CLIENT", NeverDispatch())
    result = mcp_server.local_ai_coord(action="task_rollback", task_id="disabled-task")

    assert result["success"] is False
    assert result.get("unsupported") is True, result
    assert result["error"] == "local_ai_coord is disabled in configuration"


def _prepare_coord_api(monkeypatch):
    backend = ApiBackend({"success": True, "summary": "forwarded"})
    # Forwarding fixtures own their mode; operator/background state is unrelated.
    monkeypatch.setattr(
        mcp_server, "load_operational_mode",
        lambda *_args, **_kwargs: SimpleNamespace(mode="active", revision=1, degraded=False),
    )
    monkeypatch.setattr(mcp_server.FEATURES, "coord", True)
    monkeypatch.setattr(mcp_server, "CLIENT", backend)
    return backend


def _prepare_coord_rpc(monkeypatch):
    backend = CoordBackend({"success": True, "summary": "forwarded"})
    monkeypatch.setattr(
        mcp_server, "load_operational_mode",
        lambda *_args, **_kwargs: SimpleNamespace(mode="active", revision=1, degraded=False),
    )
    monkeypatch.setattr(mcp_server.FEATURES, "coord", True)
    monkeypatch.setattr(mcp_server, "CLIENT", backend)
    return backend


def test_local_ai_coord_plan_list_rejects_host_injected_acceptance_criteria(monkeypatch, tmp_path):
    root = str(tmp_path.resolve())
    backend = _prepare_coord_rpc(monkeypatch)

    tool_result = asyncio.run(
        mcp_server.mcp.call_tool(
            "local_ai_coord",
            {
                "action": "plan_list",
                "root": root,
                "acceptance_criteria": ["criteria from the active host task"],
            },
        )
    )
    content = tool_result[0][0] if isinstance(tool_result, tuple) else tool_result[0]
    result = json.loads(content.text)

    assert result["success"] is False, result
    assert result["status_code"] == 400
    assert backend.calls == []


def test_local_ai_coord_plan_actions_still_reject_other_cross_action_fields(monkeypatch, tmp_path):
    root = str(tmp_path.resolve())
    backend = _prepare_coord_rpc(monkeypatch)

    tool_result = asyncio.run(
        mcp_server.mcp.call_tool(
            "local_ai_coord",
            {"action": "plan_list", "root": root, "criteria": ["must reject"]},
        )
    )
    content = tool_result[0][0] if isinstance(tool_result, tuple) else tool_result[0]
    result = json.loads(content.text)

    assert result["success"] is False
    assert "criteria" in result["error"]
    assert backend.calls == []


def test_local_ai_coord_direct_plan_call_rejects_acceptance_criteria(monkeypatch, tmp_path):
    root = str(tmp_path.resolve())
    backend = _prepare_coord_rpc(monkeypatch)

    call_token = mcp_server._CURRENT_MCP_CALL_ARGUMENTS.set(None)
    try:
        result = mcp_server.local_ai_coord(
            action="plan_list", root=root, acceptance_criteria=["must reject as an explicit plan argument"]
        )
    finally:
        mcp_server._CURRENT_MCP_CALL_ARGUMENTS.reset(call_token)

    assert result["success"] is False
    assert "acceptance_criteria" in result["error"]
    assert backend.calls == []


def test_local_ai_coord_blackboard_get_forwards_board_and_section(monkeypatch, tmp_path):
    root = str(tmp_path.resolve())
    backend = _prepare_coord_api(monkeypatch)
    result = mcp_server.local_ai_coord(action='blackboard_get', root=root, board_id="board-17", section="planning")
    assert result["success"] is True
    calls = backend.calls
    assert calls == [(
        "/api/agent-state/blackboard",
        {"action": "get", "root": root, "board_id": "board-17", "section": "planning"},
        {"timeout": mcp_server._timeout("quick")},
    )]


def test_local_ai_coord_rejects_retired_global_blackboard_list(monkeypatch, tmp_path):
    backend = _prepare_coord_api(monkeypatch)

    result = mcp_server.local_ai_coord(action="blackboard_list", root=str(tmp_path))

    assert result["success"] is False
    assert backend.calls == []


def test_local_ai_coord_blackboard_merge_forwards_remote_sections(monkeypatch, tmp_path):
    root = str(tmp_path.resolve())
    remote = {"remote": {"summary": "preserve"}}
    backend = _prepare_coord_api(monkeypatch)
    result = mcp_server.local_ai_coord(action='blackboard_merge', root=root, board_id="board-19", remote_sections=remote)
    assert result["success"] is True
    calls = backend.calls
    assert calls[0][0] == "/api/agent-state/blackboard"
    assert calls[0][1] == {
        "action": "merge", "root": root, "board_id": "board-19",
        "remote_sections": remote,
    }
    assert calls[0][2] == {"timeout": mcp_server._timeout("quick")}


def test_local_ai_coord_blackboard_delete_forwards_board_and_section(monkeypatch, tmp_path):
    root = str(tmp_path.resolve())
    backend = _prepare_coord_api(monkeypatch)
    result = mcp_server.local_ai_coord(action='blackboard_delete', root=root, board_id="board-20", section="archive")
    assert result["success"] is True
    calls = backend.calls
    assert calls[0][0] == "/api/agent-state/blackboard"
    assert calls[0][1] == {
        "action": "delete", "root": root, "board_id": "board-20", "section": "archive",
    }
    assert calls[0][2] == {"timeout": mcp_server._timeout("quick")}


def test_local_ai_coord_leases_forwards_root_filter(monkeypatch, tmp_path):
    root = str(tmp_path.resolve())
    backend = _prepare_coord_api(monkeypatch)
    result = mcp_server.local_ai_coord(action='leases', root=root)
    assert result["success"] is True
    calls = backend.calls
    assert calls == [(f"/api/leases?root={mcp_server.quote(root)}", None, {})]


def test_local_ai_coord_memo_get_is_private_and_never_dispatches(monkeypatch, tmp_path):
    root = str(tmp_path.resolve())
    backend = _prepare_coord_api(monkeypatch)
    result = mcp_server.local_ai_coord(action='memo_get', root=root, key="handoff:active")
    assert result["success"] is False
    assert "Unknown local_ai_coord action 'memo_get'" in result["error"]
    assert backend.calls == []


def test_local_ai_coord_memory_promote_forwards_record_identity(monkeypatch, tmp_path):
    root = str(tmp_path.resolve())
    backend = _prepare_coord_rpc(monkeypatch)
    result = mcp_server.local_ai_coord(action='memory_promote', root=root, record_id="memory-42", target_scope="session", target_scope_id="session-42", scope="task", task_id="task-42")
    assert result["success"] is True
    calls = backend.calls
    assert calls == [{
        "action": "memory_promote", "root": root, "scope": "task",
        "task_id": "task-42", "record_id": "memory-42",
        "target_scope": "session", "target_scope_id": "session-42",
    }]


def test_local_ai_coord_memory_reap_is_private(monkeypatch, tmp_path):
    root = str(tmp_path.resolve())
    backend = _prepare_coord_rpc(monkeypatch)
    result = mcp_server.local_ai_coord(action='memory_reap', root=root)
    assert result["success"] is False
    assert result["terminal"] is True
    assert "Unknown local_ai_coord action 'memory_reap'" in result["error"]
    assert backend.calls == []


def test_local_ai_coord_negative_knowledge_find_forwards_query_and_limit(monkeypatch, tmp_path):
    root = str(tmp_path.resolve())
    backend = _prepare_coord_api(monkeypatch)
    result = mcp_server.local_ai_coord(
        action='negative_knowledge_find', root=root,
        query="retry exhausted", limit=12,
    )
    assert result["success"] is True, result
    calls = backend.calls
    assert calls == [(
        "/api/agent-state/incidents",
        {"action": "find", "root": root,
         "query": "retry exhausted", "limit": 12},
        {"timeout": 15.0},
    )]


def test_local_ai_coord_negative_knowledge_record_forwards_verified_fix(monkeypatch, tmp_path):
    root = str(tmp_path.resolve())
    backend = _prepare_coord_api(monkeypatch)
    record = {
        "operation_class": "ValueError", "message": "invalid payload",
        "root_cause": "caller omitted field", "verified_fix": "validate before retry",
    }
    result = mcp_server.local_ai_coord(action='negative_knowledge_record', root=root, record=record)
    assert result["success"] is True
    calls = backend.calls
    assert calls == [(
        "/api/agent-state/incidents",
        {**record, "action": "record", "root": root},
        {"timeout": mcp_server._timeout("quick")},
    )]


def test_local_ai_coord_pubsub_poll_forwards_topic_and_cursor(monkeypatch, tmp_path):
    root = str(tmp_path.resolve())
    backend = _prepare_coord_rpc(monkeypatch)
    result = mcp_server.local_ai_coord(action='pubsub_poll', root=root, topic="build-status", limit=9, after_ts=173.5)
    assert result["success"] is True
    calls = backend.calls
    assert calls == [{
        "action": "pubsub_poll", "topic": "build-status", "after_seq": None,
        "limit": 9, "after_ts": 173.5, "root": root,
    }]


def test_local_ai_coord_pubsub_publish_forwards_topic_message_and_publisher(monkeypatch, tmp_path):
    root = str(tmp_path.resolve())
    message = {"state": "ready", "revision": "r8"}
    backend = _prepare_coord_rpc(monkeypatch)
    result = mcp_server.local_ai_coord(action='pubsub_publish', root=root, topic="build-status", message=message, publisher="worker-2")
    assert result["success"] is True
    calls = backend.calls
    assert calls == [{
        "action": "pubsub_publish", "topic": "build-status", "message": message,
        "publisher": "worker-2", "root": root,
    }]


def test_local_ai_coord_relation_actions_are_private(monkeypatch):
    backend = _prepare_coord_rpc(monkeypatch)
    for action in ("relation_record", "relation_find", "relation_traverse"):
        result = mcp_server.local_ai_coord(action=action)
        assert result["success"] is False
        assert result["terminal"] is True
        assert f"Unknown local_ai_coord action '{action}'" in result["error"]
    assert backend.calls == []


def test_local_ai_coord_release_forwards_lease_identity(monkeypatch):
    backend = _prepare_coord_api(monkeypatch)
    backend.response = {"success": True, "released_rows": 1}
    result = mcp_server.local_ai_coord(action='release', owner="task-release", lease_id="lease-41")
    assert result["success"] is True
    assert result["released_rows"] == 1
    assert result["mutation_applied"] is True
    calls = backend.calls
    assert calls == [(
        "/api/leases/release", {"owner": "task-release", "lease_id": "lease-41"}, {}
    )]


def test_local_ai_coord_renew_forwards_lease_identity_and_ttl(monkeypatch):
    backend = _prepare_coord_api(monkeypatch)
    result = mcp_server.local_ai_coord(action='renew', owner="task-renew", lease_id="lease-42", ttl_seconds=240)
    assert result["success"] is True
    calls = backend.calls
    assert calls == [(
        "/api/leases/renew", {"owner": "task-renew", "lease_id": "lease-42", "ttl_seconds": 240}, {}
    )]


def test_local_ai_coord_swarm_cancel_forwards_reason(monkeypatch, tmp_path):
    backend = _prepare_coord_api(monkeypatch)
    root = str(tmp_path.resolve())
    result = mcp_server.local_ai_coord(action='swarm_cancel', root=root, swarm_id="swarm-52", reason="scope closed")
    assert result["success"] is True
    calls = backend.calls
    assert calls == [(
        "/api/agent-state/swarm/cancel",
        {"swarm_id": "swarm-52", "reason": "scope closed", "root": root},
        {"timeout": mcp_server._timeout("quick")},
    )]


def test_local_ai_coord_swarm_dispatch_forwards_goal_paths_and_test_command(monkeypatch, tmp_path):
    root = str(tmp_path.resolve())
    paths = ["src/worker.py", "tests/test_worker.py"]
    backend = _prepare_coord_api(monkeypatch)
    result = mcp_server.local_ai_coord(action='swarm_dispatch', root=root, goal="review worker", target_paths=paths, test_command="pytest -q tests/test_worker.py", author="reviewer")
    assert result["success"] is True
    calls = backend.calls
    assert calls == [(
        "/api/agent-state/swarm/dispatch",
        {"goal": "review worker", "target_paths": paths,
         "test_command": "pytest -q tests/test_worker.py", "author": "reviewer",
         "root": root},
        {"timeout": mcp_server._timeout("quick")},
    )]


def test_local_ai_coord_swarm_list_forwards_state_filter(monkeypatch, tmp_path):
    backend = _prepare_coord_api(monkeypatch)
    root = str(tmp_path.resolve())
    result = mcp_server.local_ai_coord(action='swarm_list', root=root, state="active")
    assert result["success"] is True
    calls = backend.calls
    assert calls == [(
        f"/api/agent-state/swarm?root={quote(root)}&state=active", None,
        {"timeout": mcp_server._timeout("quick")},
    )]


def test_local_ai_coord_swarm_status_forwards_swarm_identity(monkeypatch, tmp_path):
    backend = _prepare_coord_api(monkeypatch)
    root = str(tmp_path.resolve())
    result = mcp_server.local_ai_coord(action='swarm_status', root=root, swarm_id="swarm-53")
    assert result["success"] is True
    calls = backend.calls
    assert calls == [(
        f"/api/agent-state/swarm/swarm-53?root={quote(root)}", None,
        {"timeout": mcp_server._timeout("quick")},
    )]


def test_local_ai_coord_swarm_step_forwards_role_action_and_payload(monkeypatch, tmp_path):
    payload = {"patch": "diff --git a/a b/a"}
    backend = _prepare_coord_api(monkeypatch)
    root = str(tmp_path.resolve())
    result = mcp_server.local_ai_coord(action='swarm_step', root=root, swarm_id="swarm-54", role="Reviewer", swarm_action="approve_patch", payload=payload)
    assert result["success"] is True
    calls = backend.calls
    assert calls == [(
        "/api/agent-state/swarm/step",
        {"swarm_id": "swarm-54", "role": "Reviewer",
         "action": "approve_patch", "payload": payload, "root": root},
        {"timeout": mcp_server._timeout("quick")},
    )]


def test_local_ai_coord_task_cleanup_worktree_forwards_task_identity(monkeypatch):
    backend = _prepare_coord_api(monkeypatch)
    root = str(Path.cwd().resolve())
    result = mcp_server.local_ai_coord(action='task_cleanup_worktree', task_id="task-55", root=root)
    assert result["success"] is True
    calls = backend.calls
    assert calls == [(
        "/api/agent-state/tasks",
        {"action": "cleanup_worktree", "task_id": "task-55", "root": root, "response_budget_tokens": 8192},
        {"timeout": mcp_server._timeout("quick")},
    )]


def test_local_ai_coord_task_fail_forwards_failure_reason(monkeypatch, tmp_path):
    root = str(tmp_path.resolve())
    backend = _prepare_coord_rpc(monkeypatch)
    result = mcp_server.local_ai_coord(action='task_fail', root=root, task_id="task-56", reason="acceptance failed", status="failed", max_response_tokens=768)
    assert result["success"] is True
    calls = backend.calls
    assert calls == [{
        "action": "task_fail", "task_id": "task-56", "contract": None,
        "checkpoint": None, "status": "failed", "reason": "acceptance failed",
        "root": root, "include_stale": False, "response_budget_tokens": 768,
    }]


def test_local_ai_coord_task_heartbeat_forwards_task_identity_and_ttl(monkeypatch, tmp_path):
    root = str(tmp_path.resolve())
    backend = _prepare_coord_rpc(monkeypatch)
    result = mcp_server.local_ai_coord(action='task_heartbeat', root=root, task_id="task-57", ttl_seconds=180)
    assert result["success"] is True
    calls = backend.calls
    assert calls == [{
        "action": "task_heartbeat", "task_id": "task-57", "contract": None,
        "checkpoint": None, "status": "", "reason": "", "root": root,
        "ttl_seconds": 180, "include_stale": False, "response_budget_tokens": 8192,
    }]


def test_local_ai_coord_task_resume_forwards_task_identity_and_reason(monkeypatch, tmp_path):
    root = str(tmp_path.resolve())
    backend = _prepare_coord_rpc(monkeypatch)
    result = mcp_server.local_ai_coord(action='task_resume', root=root, task_id="task-58", reason="operator resumed")
    assert result["success"] is True
    calls = backend.calls
    assert calls == [{
        "action": "task_resume", "task_id": "task-58", "contract": None,
        "checkpoint": None, "status": "", "reason": "operator resumed",
        "root": root, "include_stale": False, "response_budget_tokens": 8192,
    }]


def test_local_ai_coord_task_sync_forwards_export_and_import_payloads(monkeypatch, tmp_path):
    backend = ApiBackend({"success": True, "summary": "forwarded"})
    monkeypatch.setattr(mcp_server.FEATURES, "coord", True)
    monkeypatch.setattr(mcp_server, "CLIENT", backend)
    exported = mcp_server.local_ai_coord(
        action="task_sync", root=str(tmp_path), sync_action="export", stream_id="stream-59",
        after_seq=3, limit=12,
    )
    events = [{"seq": 4, "kind": "task.updated"}]
    imported = mcp_server.local_ai_coord(
        action="task_sync", root=str(tmp_path), sync_action="import", events=events
    )
    assert exported["success"] is True
    assert imported["success"] is True
    assert backend.calls == [
        ("/api/agent-state/events/delta",
         {"action": "export", "root": str(tmp_path), "stream_id": "stream-59", "after_seq": 3,
          "limit": 12}, {"timeout": mcp_server._timeout("quick")}),
        ("/api/agent-state/events/delta",
         {"action": "import", "root": str(tmp_path), "events": events},
         {"timeout": mcp_server._timeout("quick")}),
    ]


def test_local_ai_coord_task_sync_forwards_canonical_cursor_and_limit(monkeypatch):
    backend = ApiBackend({"success": True, "summary": "forwarded"})
    monkeypatch.setattr(mcp_server.FEATURES, "coord", True)
    monkeypatch.setattr(mcp_server, "CLIENT", backend)

    result = mcp_server.local_ai_coord(
        action="task_sync", sync_action="export", stream_id="stream-60",
        after_seq=7, limit=12,
    )

    assert result["success"] is True
    assert backend.calls[0][1]["after_seq"] == 7


def test_local_ai_coord_task_sync_preserves_explicit_zero_cursor(monkeypatch):
    backend = ApiBackend({"success": True, "summary": "forwarded"})
    monkeypatch.setattr(mcp_server.FEATURES, "coord", True)
    monkeypatch.setattr(mcp_server, "CLIENT", backend)

    result = mcp_server.local_ai_coord(
        action="task_sync", sync_action="export", stream_id="stream-61",
        after_seq=0, limit=12,
    )

    assert result["success"] is True
    assert backend.calls[0][1]["after_seq"] == 0


def test_local_ai_coord_task_sync_rejects_retired_fields_before_network(
    monkeypatch, tmp_path
):
    backend = _prepare_coord_api(monkeypatch)
    root = str(tmp_path.resolve())

    tool_result = asyncio.run(mcp_server.mcp.call_tool(
        "local_ai_coord", {
            "action": "task_sync", "root": root, "sync_action": "import",
            "events": [{"seq": 8}], "status": "import", "record": [{"seq": 8}],
        }
    ))

    result = _mcp_coord_json(tool_result)
    assert result["success"] is False
    assert backend.calls == []


def test_local_ai_coord_task_zombie_reap_forwards_recovery_flag(monkeypatch, tmp_path):
    backend = _prepare_coord_api(monkeypatch)
    root = str(tmp_path.resolve())
    result = mcp_server.local_ai_coord(action='task_zombie_reap', root=root, task_id="expired-task")
    assert result["success"] is True
    calls = backend.calls
    assert calls == [(
        "/api/agent-state/tasks",
        {"action": "reap_expired", "auto_recover": True, "root": root, "task_id": "expired-task", "response_budget_tokens": 8192},
        {"timeout": mcp_server._timeout("quick")},
    )]


@pytest.mark.parametrize("task_id", ["", None, True, 3])
def test_local_ai_coord_task_zombie_reap_rejects_missing_or_nonstring_identity(monkeypatch, task_id):
    backend = _prepare_coord_api(monkeypatch)
    result = mcp_server.local_ai_coord(action="task_zombie_reap", task_id=task_id)
    assert result["success"] is False
    assert result["terminal"] is True
    assert backend.calls == []


def test_local_ai_coord_verify_completion_forwards_task_revision(monkeypatch, tmp_path):
    root = str(tmp_path.resolve())
    backend = _prepare_coord_api(monkeypatch)
    result = mcp_server.local_ai_coord(action='verify_completion', root=root, task_id="task-60", repository_revision="rev-60")
    assert result["success"] is True
    calls = backend.calls
    assert calls == [(
        "/api/agent-state/verification",
        {"action": "completion", "task_id": "task-60", "root": root,
         "repository_revision": "rev-60"},
        {"timeout": mcp_server._timeout("quick")},
    )]


def test_local_ai_coord_worktree_lease_forwards_root_and_branch(monkeypatch, tmp_path):
    root = str(tmp_path.resolve())
    backend = _prepare_coord_rpc(monkeypatch)
    result = mcp_server.local_ai_coord(action='worktree_lease', root=root, branch="feature/coord")
    assert result["success"] is True
    calls = backend.calls
    assert calls == [{
        "action": "worktree_lease", "root": root, "branch": "feature/coord",
    }]


def test_local_ai_coord_worktree_release_forwards_path_and_branch_policy(monkeypatch, tmp_path):
    root = str(tmp_path.resolve())
    backend = _prepare_coord_rpc(monkeypatch)
    result = mcp_server.local_ai_coord(action='worktree_release', root=root, worktree_path="C:/worktrees/coord", branch="feature/coord", delete_branch=False)
    assert result["success"] is True
    calls = backend.calls
    assert calls == [{
        "action": "worktree_release", "root": root,
        "worktree_path": "C:/worktrees/coord", "delete_branch": False,
        "worktree_id": "",
        "branch": "feature/coord",
    }]


def test_local_ai_coord_curate_dataset_forwards_output_policy(monkeypatch, tmp_path, mcp_diagnostics_enabled):
    backend = _prepare_coord_api(monkeypatch)
    result = mcp_server.local_ai_coord(action='curate_dataset', root=str(tmp_path), output_path="dataset.jsonl", min_receipts=3, format="jsonl")
    assert result["success"] is True
    calls = backend.calls
    assert calls == [(
        "/api/agent-state/tasks",
        {"action": "curate_dataset", "root": str(tmp_path), "output_path": "dataset.jsonl",
         "min_receipts": 3, "format": "jsonl"},
        {"timeout": mcp_server._timeout("quick")},
    )]


def _mcp_coord_json(tool_result):
    if isinstance(tool_result, dict):
        return tool_result
    if isinstance(tool_result, tuple):
        content = tool_result[0][0]
    else:
        assert isinstance(tool_result, list)
        content = tool_result[0]
    assert isinstance(content, mcp_types.TextContent)
    return json.loads(content.text)


def test_local_ai_coord_blackboard_update_posts_content_and_version(monkeypatch, tmp_path):
    root = str(tmp_path.resolve())
    backend = _prepare_coord_api(monkeypatch)
    tool_result = asyncio.run(mcp_server.mcp.call_tool(
        "local_ai_coord", {"action": "blackboard_update", "root": root,
         "board_id": "board-61", "section": "release", "content": "ready",
         "author": "reviewer", "expected_version": 5}
    ))
    result = _mcp_coord_json(tool_result)
    assert result["success"] is True
    assert backend.calls == [(
        "/api/agent-state/blackboard",
        {"action": "update", "board_id": "board-61", "section": "release",
         "root": root, "content": "ready", "author": "reviewer",
         "expected_version": 5},
        {"timeout": mcp_server._timeout("quick")},
    )]


def test_local_ai_coord_context_compile_posts_scope_and_budget(monkeypatch, tmp_path, mcp_diagnostics_enabled):
    root = str(tmp_path.resolve())
    backend = _prepare_coord_api(monkeypatch)
    tool_result = asyncio.run(mcp_server.mcp.call_tool(
        "local_ai_coord", {"action": "context_compile", "root": root,
         "task_id": "task-62", "max_tokens": 512, "paths": ["src/a.py"],
         "since_hash": "base-62", "include_diagnostics": True,
         "focus": ["route", "test"], "preload_profile": "fast"}
    ))
    result = _mcp_coord_json(tool_result)
    assert result["success"] is True
    assert backend.calls == [(
        "/api/agent-state/context",
        {"action": "compile", "task_id": "task-62", "token_budget": 512,
         "root": root, "changed_paths": ["src/a.py"], "since_hash": "base-62",
         "compact": True, "include_diagnostics": True, "clone_id": "",
         "worktree_id": "", "branch": "", "repository_id": "", "session_id": "",
         "repository_revision": "", "phase": "", "focus": ["route", "test"],
         "preload_profile": "fast"},
        {"timeout": mcp_server._timeout("context")},
    )]


def test_local_ai_coord_incident_decision_forwards_fingerprint_and_revision(monkeypatch, tmp_path):
    root = str(tmp_path.resolve())
    fingerprint = {
        "error_class": "TimeoutError", "operation_class": "artifact_read",
        "signature_hash": "timeout-fingerprint-1",
    }
    state_revision = "revision-17"
    backend = _prepare_coord_rpc(monkeypatch)
    tool_result = asyncio.run(mcp_server.mcp.call_tool(
        "local_ai_coord", {"action": "incident_decision", "root": root,
         "fingerprint": fingerprint, "state_revision": state_revision}
    ))
    result = _mcp_coord_json(tool_result)
    assert result["success"] is True
    assert backend.calls == [{
        "action": "incident_decision", "fingerprint": fingerprint,
        "state_revision": state_revision, "root": root,
    }]


def test_local_ai_coord_memory_find_forwards_query_and_scope(monkeypatch, tmp_path):
    root = str(tmp_path.resolve())
    backend = _prepare_coord_rpc(monkeypatch)
    tool_result = asyncio.run(mcp_server.mcp.call_tool(
        "local_ai_coord", {"action": "memory_find", "root": root,
         "query": "lease timeout", "scope": "repository"}
    ))
    result = _mcp_coord_json(tool_result)
    assert result["success"] is True
    assert backend.calls == [{
        "action": "memory_find", "root": root, "scope": "repository",
        "query": "lease timeout",
    }]


def test_local_ai_coord_memory_get_forwards_record_identity(monkeypatch, tmp_path):
    root = str(tmp_path.resolve())
    backend = _prepare_coord_rpc(monkeypatch)
    tool_result = asyncio.run(mcp_server.mcp.call_tool(
        "local_ai_coord", {"action": "memory_get", "root": root,
        "record_id": "memory-64", "scope": "repository"}
    ))
    result = _mcp_coord_json(tool_result)
    assert result["success"] is True
    assert backend.calls == [{
        "action": "memory_get", "record_id": "memory-64",
        "root": root, "scope": "repository",
    }]


def test_local_ai_coord_memory_record_forwards_record_and_ttl(monkeypatch, tmp_path):
    root = str(tmp_path.resolve())
    backend = _prepare_coord_rpc(monkeypatch)
    tool_result = asyncio.run(mcp_server.mcp.call_tool(
        "local_ai_coord", {"action": "memory_record", "root": root,
         "key": "bounded-retry", "value": "verified", "kind": "fact",
         "ttl_seconds": 3600, "scope": "session", "session_id": "session-64"}
    ))
    result = _mcp_coord_json(tool_result)
    assert result["success"] is True
    assert backend.calls == [{
        "action": "memory_record", "root": root, "scope": "session", "session_id": "session-64",
        "key": "bounded-retry", "value": "verified", "kind": "fact",
        "ttl_seconds": 3600,
    }]


def test_local_ai_coord_simulate_merge_forwards_branch_pair(monkeypatch, tmp_path):
    root = str(tmp_path.resolve())
    backend = _prepare_coord_rpc(monkeypatch)
    tool_result = asyncio.run(mcp_server.mcp.call_tool(
        "local_ai_coord", {"action": "simulate_merge", "root": root,
         "source_branch": "feature/source", "target_branch": "main"}
    ))
    result = _mcp_coord_json(tool_result)
    assert result["success"] is True
    assert backend.calls == [{
        "action": "simulate_merge", "root": root,
        "source_branch": "feature/source", "target_branch": "main",
    }]


def test_local_ai_coord_task_create_forwards_goal_and_contract(monkeypatch, tmp_path):
    root = str(tmp_path.resolve())
    contract = task_contract("verify scoped dispatch", acceptance_criteria=("receipt",)).to_dict()
    backend = _prepare_coord_rpc(monkeypatch)
    tool_result = asyncio.run(mcp_server.mcp.call_tool(
        "local_ai_coord", {"action": "task_create", "root": root,
         "task_id": "task-66", "contract": contract,
         "max_response_tokens": 768}
    ))
    result = _mcp_coord_json(tool_result)
    assert result["success"] is True
    assert backend.calls == [{
        "action": "task_create", "task_id": "task-66", "contract": contract,
        "checkpoint": None, "status": "", "reason": "", "root": root,
        "include_stale": False, "response_budget_tokens": 768,
    }]


@pytest.mark.parametrize("session_id", ["session-build-42", " session-build-42", "session\x00id"])
def test_local_ai_coord_task_create_rejects_session_id_alias(monkeypatch, tmp_path, session_id):
    backend = _prepare_coord_rpc(monkeypatch)
    tool_result = asyncio.run(mcp_server.mcp.call_tool(
        "local_ai_coord", {"action": "task_create", "root": str(tmp_path.resolve()),
                           "contract": {"goal": "Bind an execution"}, "session_id": session_id},
    ))
    result = _mcp_coord_json(tool_result)
    assert result["success"] is False, result
    assert backend.calls == []


@pytest.mark.parametrize("field", ["acceptance_criteria", "non_goals", "constraints"])
@pytest.mark.parametrize("bad_value", ["", "one item", False, 0, None])
def test_task_contract_invalid_collections_are_not_coerced(monkeypatch, tmp_path, field, bad_value):
    backend = _prepare_coord_rpc(monkeypatch)
    contract = {**task_contract("test").to_dict(), field: bad_value}
    result = _mcp_coord_json(asyncio.run(mcp_server.mcp.call_tool(
        "local_ai_coord", {"action": "task_create", "root": str(tmp_path.resolve()),
                           "task_id": "bad-collection", "contract": contract}
    )))
    assert result["success"] is False
    assert result["status_code"] == 400
    assert backend.calls == []
    with pytest.raises(ValueError):
        GoalContract.from_dict(contract)


def test_task_create_explicit_empty_criteria_is_not_replaced(monkeypatch, tmp_path):
    backend = _prepare_coord_rpc(monkeypatch)
    result = _mcp_coord_json(asyncio.run(mcp_server.mcp.call_tool(
        "local_ai_coord", {"action": "task_create", "root": str(tmp_path.resolve()),
                           "task_id": "empty-criteria",
                           "contract": {"goal": "test", "acceptance_criteria": []}}
    )))
    assert result["success"] is True
    assert backend.calls[0]["contract"]["acceptance_criteria"] == []


def test_local_ai_coord_verify_receipt_forwards_criterion_and_pass_state(monkeypatch, tmp_path):
    root = str(tmp_path.resolve())
    backend = _prepare_coord_api(monkeypatch)
    tool_result = asyncio.run(mcp_server.mcp.call_tool(
        "local_ai_coord", {"action": "verify_receipt", "root": root,
         "receipt": {"task_id": "task-67", "criterion": "selector passed",
                     "passed": True, "evidence_id": "mock-command-evidence-67"}}
    ))
    result = _mcp_coord_json(tool_result)
    assert result["success"] is True
    assert backend.calls == [(
        "/api/agent-state/verification",
        {"action": "receipt", "receipt": {"task_id": "task-67",
         "criterion": "selector passed", "passed": True,
         "evidence_id": "mock-command-evidence-67"}, "root": root},
        {"timeout": mcp_server._timeout("quick")},
    )]


def test_local_ai_coord_context_compile_dispatch(monkeypatch, tmp_path):
    root = str(tmp_path.resolve())
    backend = _prepare_coord_api(monkeypatch)
    tool_result = mcp_server.local_ai_coord(
        action="context_compile", root=root, task_id="task-68"
    )
    result = _mcp_coord_json(tool_result)
    assert result["success"] is True
    assert backend.calls[0][0] == "/api/agent-state/context"
    assert backend.calls[0][1]["action"] == "compile"
    assert backend.calls[0][1]["task_id"] == "task-68"


def test_local_ai_coord_context_compile_dispatch_with_task_id(monkeypatch, tmp_path):
    root = str(tmp_path.resolve())
    backend = _prepare_coord_api(monkeypatch)
    tool_result = mcp_server.local_ai_coord(
        action="context_compile", root=root, task_id="task-69"
    )
    result = _mcp_coord_json(tool_result)
    assert result["success"] is True
    assert backend.calls[0][0] == "/api/agent-state/context"
    assert backend.calls[0][1]["action"] == "compile"
    assert backend.calls[0][1]["task_id"] == "task-69"


def test_local_ai_coord_negative_knowledge_record_dispatch(monkeypatch, tmp_path):
    root = str(tmp_path.resolve())
    backend = _prepare_coord_api(monkeypatch)
    record = {
        "operation_class": "ValueError", "message": "bad input",
        "root_cause": "missing field",
    }
    tool_result = mcp_server.local_ai_coord(
        action="negative_knowledge_record", root=root, record=record,
    )
    result = _mcp_coord_json(tool_result)
    assert result["success"] is True
    assert backend.calls[0][0] == "/api/agent-state/incidents"
    assert backend.calls[0][1]["action"] == "record"
    assert backend.calls[0][1]["operation_class"] == "ValueError"
    assert backend.calls[0][1]["root_cause"] == "missing field"


def test_local_ai_coord_negative_knowledge_find_dispatch(monkeypatch, tmp_path):
    root = str(tmp_path.resolve())
    backend = _prepare_coord_api(monkeypatch)
    tool_result = mcp_server.local_ai_coord(
        action="negative_knowledge_find", root=root, query="bad input"
    )
    result = _mcp_coord_json(tool_result)
    assert result["success"] is True
    assert backend.calls[0][0] == "/api/agent-state/incidents"
    assert backend.calls[0][1]["action"] == "find"
    assert backend.calls[0][1]["query"] == "bad input"
    assert "tenant" not in backend.calls[0][1]


def test_local_ai_coord_memory_record_dispatch(monkeypatch, tmp_path):
    root = str(tmp_path.resolve())
    backend = _prepare_coord_rpc(monkeypatch)
    tool_result = mcp_server.local_ai_coord(
        action="memory_record", root=root, scope="session", session_id="session-accepted", key="accepted", value="v"
    )
    result = _mcp_coord_json(tool_result)
    assert result["success"] is True
    assert backend.calls[0]["action"] == "memory_record"
    assert backend.calls[0]["root"] == root
    assert backend.calls[0]["scope"] == "session"
    assert backend.calls[0]["session_id"] == "session-accepted"
    assert backend.calls[0]["key"] == "accepted"
    assert backend.calls[0]["value"] == "v"


def test_local_ai_coord_memory_record_dispatch_from_record_payload(monkeypatch, tmp_path):
    root = str(tmp_path.resolve())
    backend = _prepare_coord_rpc(monkeypatch)
    tool_result = mcp_server.local_ai_coord(
        action="memory_record", root=root, record={"key": "recorded", "value": "v"}
    )
    result = _mcp_coord_json(tool_result)
    assert result["success"] is False
    assert result["status_code"] == 400
    assert backend.calls == []


def test_local_ai_coord_memory_get_dispatch(monkeypatch, tmp_path):
    root = str(tmp_path.resolve())
    backend = _prepare_coord_rpc(monkeypatch)
    tool_result = mcp_server.local_ai_coord(
        action="memory_get", root=root, record_id="memory-70"
    )
    result = _mcp_coord_json(tool_result)
    assert result["success"] is True
    assert backend.calls[0]["action"] == "memory_get"
    assert backend.calls[0]["record_id"] == "memory-70"


def test_local_ai_coord_memory_find_dispatch(monkeypatch, tmp_path):
    root = str(tmp_path.resolve())
    backend = _prepare_coord_rpc(monkeypatch)
    tool_result = mcp_server.local_ai_coord(
        action="memory_find", root=root, query="deadline"
    )
    result = _mcp_coord_json(tool_result)
    assert result["success"] is True
    assert backend.calls[0]["action"] == "memory_find"
    assert backend.calls[0]["query"] == "deadline"


def test_local_ai_coord_memory_find_dispatch_with_query(monkeypatch, tmp_path):
    root = str(tmp_path.resolve())
    backend = _prepare_coord_rpc(monkeypatch)
    tool_result = mcp_server.local_ai_coord(
        action="memory_find", root=root, query="status receipt"
    )
    result = _mcp_coord_json(tool_result)
    assert result["success"] is True
    assert backend.calls[0]["action"] == "memory_find"
    assert backend.calls[0]["query"] == "status receipt"


def test_local_ai_coord_task_create_dispatch(monkeypatch, tmp_path):
    root = str(tmp_path.resolve())
    backend = _prepare_coord_rpc(monkeypatch)
    fence = {
        "resource": "agent-state.sqlite3", "work_id": "canonical-task-71",
        "attempt_id": "a" * 32, "owner_id": "opencode-local:" + "b" * 32,
        "fencing_token": 1, "expires_at": 10_000.0, "scope_id": "project:ses_71",
    }
    backend.coord = lambda **payload: backend.calls.append(payload) or (
        {"success": True, "task": {"task_id": "canonical-task-71"}}
        if payload["action"] == "task_create"
        else {"success": True, "attempt_fence": fence}
    )
    monkeypatch.delitem(mcp_server._OPENCODE_TASK_ATTEMPT_FENCES, ("ses_71", "canonical-task-71"), raising=False)
    token = mcp_server._CURRENT_OPENCODE_SESSION_ID.set("ses_71")
    instance_token = mcp_server._CURRENT_OPENCODE_CLIENT_INSTANCE_ID.set("b" * 32)
    try:
        tool_result = mcp_server.local_ai_coord(
            action="task_create", root=root, contract=task_contract("canonical task").to_dict(),
            task_id="canonical-task-71", max_response_tokens=8192,
        )
    finally:
        mcp_server._CURRENT_OPENCODE_CLIENT_INSTANCE_ID.reset(instance_token)
        mcp_server._CURRENT_OPENCODE_SESSION_ID.reset(token)
    result = _mcp_coord_json(tool_result)
    assert result["success"] is True
    assert backend.calls[0]["action"] == "task_create"
    assert backend.calls[0]["contract"] == task_contract("canonical task").to_dict()
    assert backend.calls[0]["task_id"] == "canonical-task-71"
    assert backend.calls[0]["context"] == {"session_id": "ses_71"}
    assert backend.calls[1] == {
        "action": "task_claim", "task_id": "canonical-task-71",
        "owner": "opencode-local", "root": root,
        "session_id": "ses_71", "client_instance_id": "b" * 32,
        "response_budget_tokens": 8192,
    }
    assert mcp_server._OPENCODE_TASK_ATTEMPT_FENCES[("ses_71", "canonical-task-71")] == fence
    assert "attempt_fence" not in result


def test_local_ai_coord_task_checkpoint_dispatch(monkeypatch, tmp_path):
    root = str(tmp_path.resolve())
    checkpoint = {
        "phase": "verify",
        "next_action": "verify task",
        "affected_paths": ["tests/test_a.py"],
        "evidence_ids": [],
        "blockers": [],
        "state_data": {"revision": "r72"},
    }
    backend = _prepare_coord_rpc(monkeypatch)
    fence = {
        "resource": "agent-state.sqlite3", "work_id": "task-72",
        "attempt_id": "c" * 32, "owner_id": "opencode-local:" + "b" * 32,
        "fencing_token": 2, "expires_at": 10_000.0, "scope_id": "project:ses_72",
    }
    renewed_fence = {**fence, "expires_at": 20_000.0}
    backend.coord = lambda **payload: backend.calls.append(payload) or {
        "success": True, "task": {"task_id": "task-72"}, "attempt_fence": renewed_fence,
    }
    monkeypatch.setitem(mcp_server._OPENCODE_TASK_ATTEMPT_FENCES, ("ses_72", "task-72"), fence)
    token = mcp_server._CURRENT_OPENCODE_SESSION_ID.set("ses_72")
    try:
        tool_result = mcp_server.local_ai_coord(
            action="task_checkpoint", root=root, task_id="task-72", checkpoint=checkpoint,
            expected_revision="e" * 64,
        )
    finally:
        mcp_server._CURRENT_OPENCODE_SESSION_ID.reset(token)
    result = _mcp_coord_json(tool_result)
    assert result["success"] is True
    assert backend.calls[0]["action"] == "task_checkpoint"
    assert backend.calls[0]["checkpoint"] == checkpoint
    assert backend.calls[0]["task_id"] == "task-72"
    assert backend.calls[0]["session_id"] == "ses_72"
    assert backend.calls[0]["expected_revision"] == "e" * 64
    assert backend.calls[0]["attempt_fence"] == fence
    assert mcp_server._OPENCODE_TASK_ATTEMPT_FENCES[("ses_72", "task-72")] == renewed_fence
    assert "attempt_fence" not in result


def test_local_ai_coord_task_complete_dispatch(monkeypatch, tmp_path):
    root = str(tmp_path.resolve())
    backend = _prepare_coord_rpc(monkeypatch)
    fence = {
        "resource": "agent-state.sqlite3", "work_id": "task-73",
        "attempt_id": "d" * 32, "owner_id": "opencode-local:" + "b" * 32,
        "fencing_token": 3, "expires_at": 10_000.0, "scope_id": "project:ses_73",
    }
    monkeypatch.setitem(mcp_server._OPENCODE_TASK_ATTEMPT_FENCES, ("ses_73", "task-73"), fence)
    token = mcp_server._CURRENT_OPENCODE_SESSION_ID.set("ses_73")
    try:
        tool_result = mcp_server.local_ai_coord(
            action="task_complete", root=root, task_id="task-73", reason="verified"
        )
    finally:
        mcp_server._CURRENT_OPENCODE_SESSION_ID.reset(token)
    result = _mcp_coord_json(tool_result)
    assert result["success"] is True
    assert backend.calls[0]["action"] == "task_complete"
    assert backend.calls[0]["task_id"] == "task-73"
    assert backend.calls[0]["reason"] == "verified"
    assert backend.calls[0]["session_id"] == "ses_73"
    assert backend.calls[0]["attempt_fence"] == fence


def test_local_ai_coord_task_mutations_bind_opencode_session(monkeypatch, tmp_path):
    root = str(tmp_path.resolve())
    backend = _prepare_coord_rpc(monkeypatch)
    for task_id in ("task-74", "task-75", "task-76", "task-77", "task-78"):
        monkeypatch.setitem(mcp_server._OPENCODE_TASK_ATTEMPT_FENCES, ("ses_74", task_id), {
            "resource": "agent-state.sqlite3", "work_id": task_id,
            "attempt_id": "e" * 32, "owner_id": "opencode-local:" + "b" * 32,
            "fencing_token": 4, "expires_at": 10_000.0, "scope_id": "project:ses_74",
        })
    token = mcp_server._CURRENT_OPENCODE_SESSION_ID.set("ses_74")
    try:
        failed = mcp_server.local_ai_coord(
            action="task_fail", root=root, task_id="task-74", reason="stop"
        )
        transitioned = mcp_server.local_ai_coord(
            action="task_transition", root=root, task_id="task-75", status="active"
        )
        rolled_back = mcp_server.local_ai_coord(
            action="task_rollback", root=root, task_id="task-76"
        )
        resumed = mcp_server.local_ai_coord(
            action="task_resume", root=root, task_id="task-77"
        )
        heartbeat = mcp_server.local_ai_coord(
            action="task_heartbeat", root=root, task_id="task-78"
        )
    finally:
        mcp_server._CURRENT_OPENCODE_SESSION_ID.reset(token)
    for result in (failed, transitioned, rolled_back, resumed, heartbeat):
        assert _mcp_coord_json(result)["success"] is True
    assert [call["session_id"] for call in backend.calls] == ["ses_74"] * 5
    assert all("attempt_fence" in call for call in backend.calls)


def test_local_ai_coord_task_cleanup_worktree_binds_opencode_session(monkeypatch):
    backend = _prepare_coord_api(monkeypatch)
    fence = {
        "resource": "agent-state.sqlite3", "work_id": "task-79",
        "attempt_id": "f" * 32, "owner_id": "opencode-local:" + "b" * 32,
        "fencing_token": 5, "expires_at": 10_000.0, "scope_id": "project:ses_79",
    }
    monkeypatch.setitem(mcp_server._OPENCODE_TASK_ATTEMPT_FENCES, ("ses_79", "task-79"), fence)
    token = mcp_server._CURRENT_OPENCODE_SESSION_ID.set("ses_79")
    try:
        root = str(Path.cwd().resolve())
        result = mcp_server.local_ai_coord(action="task_cleanup_worktree", task_id="task-79", root=root)
    finally:
        mcp_server._CURRENT_OPENCODE_SESSION_ID.reset(token)
    assert result["success"] is True
    assert backend.calls[0][1]["session_id"] == "ses_79"
    assert backend.calls[0][1]["root"] == root
    assert backend.calls[0][1]["attempt_fence"] == fence


def test_local_ai_coord_claim_forwards_owned_paths(monkeypatch, tmp_path):
    root = str(tmp_path.resolve())
    paths = ["src/worker.py", "tests/test_worker.py"]
    backend = _prepare_coord_api(monkeypatch)
    backend.response = {"success": True, "lease_id": "lease_0123456789abcdef0123"}
    result = mcp_server.local_ai_coord(
        action="claim", root=root, owner="execution-lease-worker", paths=paths,
        ttl_seconds=300, purpose="bounded worker edit",
    )
    assert result["success"] is True
    assert result["lease_id"] == "lease_0123456789abcdef0123"
    assert result["mutation_applied"] is True
    assert backend.calls == [(
        "/api/leases/claim_batch",
        {"owner": "execution-lease-worker", "root": root, "paths": paths, "ttl_seconds": 300,
         "purpose": "bounded worker edit"},
        {},
    )]


def test_local_ai_coord_curate_dataset_forwards_policy(monkeypatch, tmp_path, mcp_diagnostics_enabled):
    backend = _prepare_coord_api(monkeypatch)
    result = mcp_server.local_ai_coord(
        action="curate_dataset", root=str(tmp_path), output_path="accepted.jsonl", min_receipts=4,
        format="jsonl",
    )
    assert result["success"] is True
    assert backend.calls == [(
        "/api/agent-state/tasks",
        {"action": "curate_dataset", "root": str(tmp_path), "output_path": "accepted.jsonl",
         "min_receipts": 4, "format": "jsonl"},
        {"timeout": mcp_server._timeout("quick")},
    )]


def test_local_ai_coord_curate_dataset_forwards_laya_operation(monkeypatch, tmp_path, mcp_diagnostics_enabled):
    backend = _prepare_coord_api(monkeypatch)
    operation = {"action": "list", "status": "pending"}
    result = mcp_server.local_ai_coord(
        action="curate_dataset", root=str(tmp_path), laya_operation=operation,
    )
    assert result["success"] is True
    assert backend.calls == [(
        "/api/agent-state/tasks",
        {"action": "curate_dataset", "root": str(tmp_path), "output_path": "training_dataset.jsonl",
         "min_receipts": 1, "format": "jsonl", "laya_operation": operation},
        {"timeout": mcp_server._timeout("quick")},
    )]


def test_local_ai_coord_renew_forwards_lease_and_ttl(monkeypatch):
    backend = _prepare_coord_api(monkeypatch)
    result = mcp_server.local_ai_coord(
        action="renew", owner="task-renew", lease_id="lease-74", ttl_seconds=210,
    )
    assert result["success"] is True
    assert backend.calls == [(
        "/api/leases/renew", {"owner": "task-renew", "lease_id": "lease-74", "ttl_seconds": 210}, {}
    )]


@pytest.mark.parametrize("action", [
    "claim_batch", "lease_renew", "curate_training_dataset", "board_item_create",
    "board_item_update", "board_item_delete", "board_item_get", "board_item_list",
    "board_summary", "milestone_create", "milestone_status",
])
def test_retired_coord_action_aliases_reject_without_dispatch(monkeypatch, action):
    backend = _prepare_coord_api(monkeypatch)
    result = mcp_server.local_ai_coord(action=action)
    assert result["success"] is False
    assert result["error"].startswith(f"Unknown local_ai_coord action '{action}'.")
    assert backend.calls == []


def test_local_ai_coord_schema_gap_delete_is_rejected_without_dispatch(monkeypatch):
    backend = ApiBackend({"success": True, "summary": "unexpected dispatch"})
    monkeypatch.setattr(mcp_server.FEATURES, "coord", True)
    monkeypatch.setattr(mcp_server, "CLIENT", backend)
    result = mcp_server.local_ai_coord(action="delete")
    assert result["success"] is False
    assert result["error"].startswith("Unknown local_ai_coord action 'delete'.")
    assert backend.calls == []


def test_local_ai_coord_schema_gap_get_is_rejected_without_dispatch(monkeypatch):
    backend = ApiBackend({"success": True, "summary": "unexpected dispatch"})
    monkeypatch.setattr(mcp_server.FEATURES, "coord", True)
    monkeypatch.setattr(mcp_server, "CLIENT", backend)
    result = mcp_server.local_ai_coord(action="get")
    assert result["success"] is False
    assert result["error"].startswith("Unknown local_ai_coord action 'get'.")
    assert backend.calls == []


def test_local_ai_coord_schema_gap_list_is_rejected_without_dispatch(monkeypatch):
    backend = ApiBackend({"success": True, "summary": "unexpected dispatch"})
    monkeypatch.setattr(mcp_server.FEATURES, "coord", True)
    monkeypatch.setattr(mcp_server, "CLIENT", backend)
    result = mcp_server.local_ai_coord(action="list")
    assert result["success"] is False
    assert result["error"].startswith("Unknown local_ai_coord action 'list'.")
    assert backend.calls == []


def test_local_ai_coord_schema_gap_merge_is_rejected_without_dispatch(monkeypatch):
    backend = ApiBackend({"success": True, "summary": "unexpected dispatch"})
    monkeypatch.setattr(mcp_server.FEATURES, "coord", True)
    monkeypatch.setattr(mcp_server, "CLIENT", backend)
    result = mcp_server.local_ai_coord(action="merge")
    assert result["success"] is False
    assert result["error"].startswith("Unknown local_ai_coord action 'merge'.")
    assert backend.calls == []


def test_task_rollback_rejects_file_snapshots_without_repository_scope(tmp_path):
    state_store = AgentStateStore(tmp_path / "agent-state.sqlite3")
    tasks = TaskStore(state_store)
    task_id = "task-unscoped-rollback"
    external = tmp_path / "outside.txt"
    external.write_text("private", encoding="utf-8")
    tasks.create(
        task_contract("reject unscoped restore", acceptance_criteria=("keep external file",)),
        ScopeContext(task_id=task_id), task_id=task_id,
    )
    tasks.checkpoint(task_id, TaskCheckpoint(
        phase="baseline", state_data={"file_snapshots": {str(external): "overwritten"}},
    ))
    tasks.checkpoint(task_id, TaskCheckpoint(phase="changed"))

    with pytest.raises(ValueError, match="repository-scoped task"):
        tasks.rollback(task_id)

    assert external.read_text(encoding="utf-8") == "private"
    assert state_store.events(f"task:{task_id}")[-1].kind == "task.checkpointed"


def test_local_ai_coord_task_checkpoint_forwards_session_cas(monkeypatch, tmp_path):
    root = str(tmp_path.resolve())
    binding = {"goal": "OpenCode Max", "session_id": "session-checkpoint"}
    criteria = ["retain exact checkpoint fence"]
    backend = CoordBackend({"success": True})
    monkeypatch.setattr(mcp_server.FEATURES, "coord", True)
    monkeypatch.setattr(mcp_server, "CLIENT", backend)

    result = mcp_server.local_ai_coord(
        action="task_checkpoint", task_id="t-check-bound", root=root,
        checkpoint={
            "phase": "work", "next_action": "continue", "affected_paths": [],
            "evidence_ids": [], "blockers": [], "state_data": {},
        }, expected_binding=binding,
        expected_root=root, expected_criteria=criteria,
        expected_task_revision=42.5, idempotency_key="checkpoint-session-42",
    )

    assert result["success"] is True
    assert backend.calls == [{
        "action": "task_checkpoint", "task_id": "t-check-bound", "contract": None,
        "checkpoint": {
            "phase": "work", "next_action": "continue", "affected_paths": [],
            "evidence_ids": [], "blockers": [], "state_data": {},
        }, "status": "", "reason": "", "root": root,
        "include_stale": False, "expected_binding": binding,
        "expected_root": root, "expected_criteria": criteria,
        "expected_revision": 42.5, "idempotency_key": "checkpoint-session-42",
        "response_budget_tokens": 8192,
    }]


def test_local_ai_coord_task_resume_forwards_session_binding(monkeypatch, tmp_path):
    root = str(tmp_path.resolve())
    binding = {"goal": "OpenCode Max", "session_id": "session-58"}
    criteria = ["resume only the bound task"]
    backend = _prepare_coord_rpc(monkeypatch)

    result = mcp_server.local_ai_coord(
        action="task_resume", root=root, task_id="task-58",
        expected_binding=binding, expected_root=root, expected_criteria=criteria,
        idempotency_key="resume-session-58",
    )

    assert result["success"] is True
    assert backend.calls == [{
        "action": "task_resume", "task_id": "task-58", "contract": None,
        "checkpoint": None, "status": "", "reason": "", "root": root,
        "include_stale": False, "expected_binding": binding,
        "expected_root": root, "expected_criteria": criteria,
        "idempotency_key": "resume-session-58",
        "response_budget_tokens": 8192,
    }]


def test_local_ai_coord_task_revision_is_checkpoint_only(monkeypatch, tmp_path):
    backend = CoordBackend({"success": True})
    monkeypatch.setattr(mcp_server.FEATURES, "coord", True)
    monkeypatch.setattr(mcp_server, "CLIENT", backend)

    result = mcp_server.local_ai_coord(
        action="task_resume", root=str(tmp_path.resolve()), task_id="t-resume-1",
        expected_task_revision=42.5,
    )

    assert result["success"] is False
    assert result["status_code"] == 400
    assert backend.calls == []


def test_local_ai_coord_task_transition_forwards_cancel_binding(monkeypatch, tmp_path):
    root = str(tmp_path.resolve())
    binding = {"goal": "OpenCode Max", "session_id": "session-cancel"}
    criteria = ["cancel only this bound task"]
    backend = CoordBackend({"success": True})
    monkeypatch.setattr(mcp_server.FEATURES, "coord", True)
    monkeypatch.setattr(mcp_server, "CLIENT", backend)

    result = mcp_server.local_ai_coord(
        action="task_transition", task_id="t-cancel-bound", status="cancelled",
        reason="operator cancelled", root=root, expected_binding=binding,
        expected_root=root, expected_criteria=criteria,
        idempotency_key="cancel-session-58",
    )

    assert result["success"] is True
    assert backend.calls == [{
        "action": "task_transition", "task_id": "t-cancel-bound", "contract": None,
        "checkpoint": None, "status": "cancelled", "reason": "operator cancelled",
        "root": root, "include_stale": False, "expected_binding": binding,
        "expected_root": root, "expected_criteria": criteria,
        "idempotency_key": "cancel-session-58", "response_budget_tokens": 8192,
    }]


def test_local_ai_coord_negative_knowledge_preview_dispatch(monkeypatch, tmp_path):
    root = str(tmp_path.resolve())
    backend = _prepare_coord_api(monkeypatch)
    record = {
        "operation_class": "tool", "error_class": "ValueError",
        "signature_hash": "b" * 16, "resolved": False,
        "redacted_message": "bad input", "root_cause": "missing field",
    }
    class Store:
        def __init__(self, _root): pass
        def manifest(self): return ({"project_id": "5dfda9b4-7441-4d15-9145-04d26d1ed5e4"}, "")
    monkeypatch.setattr("local_ai_hub.repo_knowledge.RepoKnowledgeStore", Store)
    tool_result = mcp_server.local_ai_coord(
        action="negative_knowledge_preview", root=root, record=record,
    )
    result = _mcp_coord_json(tool_result)
    assert result["success"] is True
    assert backend.calls[0][0] == "/api/repo/knowledge/manage"
    assert backend.calls[0][1]["action"] == "preview_batch"
    record = backend.calls[0][1]["records"][0]["record"]
    assert record["payload"]["operation_class"] == "tool"
    assert record["payload"]["root_cause"] == "missing field"


def test_local_ai_coord_negative_knowledge_preview_forwards_verified_fix(monkeypatch, tmp_path):
    root = str(tmp_path.resolve())
    backend = _prepare_coord_api(monkeypatch)
    class Store:
        def __init__(self, _root): pass
        def manifest(self): return ({"project_id": "5dfda9b4-7441-4d15-9145-04d26d1ed5e4"}, "")
    monkeypatch.setattr("local_ai_hub.repo_knowledge.RepoKnowledgeStore", Store)
    record = {
        "operation_class": "tool", "error_class": "ValueError",
        "signature_hash": "a" * 16, "resolved": True,
        "redacted_message": "invalid payload", "root_cause": "caller omitted field",
        "verified_fix": "validate before retry",
    }
    result = mcp_server.local_ai_coord(action='negative_knowledge_preview', root=root, record=record)
    assert result["success"] is True
    calls = backend.calls
    assert calls[0][0] == "/api/repo/knowledge/manage"
    assert calls[0][1]["action"] == "preview_batch"
    canonical = calls[0][1]["records"][0]["record"]
    assert canonical["kind"] == "incident" and canonical["payload"]["verified_fix"] == "validate before retry"


def test_local_ai_coord_session_briefing_forwards_scope_and_selection(monkeypatch, tmp_path):
    root = str(tmp_path.resolve())
    backend = CoordBackend({
        "success": True,
        "root": root,
        "active_tasks": [],
        "active_tasks_preview": {"complete": True, "count": 0},
    })
    monkeypatch.setattr(mcp_server.FEATURES, "coord", True)
    monkeypatch.setattr(mcp_server, "CLIENT", backend)

    result = mcp_server.local_ai_coord(
        action="session_briefing", root=root, include=["active_tasks"]
    )

    assert result["success"] is True
    assert backend.calls[0]["action"] == "session_briefing"
    assert backend.calls[0]["root"] == root
    assert backend.calls[0]["include"] == ["active_tasks"]
    assert result["active_tasks"] == []
