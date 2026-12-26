"""Public planner regressions against real file-backed workspace operations."""

from types import SimpleNamespace

import pytest

from local_ai_hub.client import HubClient
from local_ai_hub.operation_contracts import operation_input_schema, validate_operation_arguments
from local_ai_hub.repo_plan.schema_validation import (
    RepoPlanConflictError,
)
from local_ai_hub.repo_plan.workspace import RepoPlanWorkspace
from local_ai_hub.services import LocalAIServices


@pytest.mark.parametrize("action,maximum,default,extra", [
    ("plan_catalog", 32, 32, {}),
    ("operations_inventory", 100, 50, {"kind": "work_orders"}),
])
def test_registered_inventory_schema_limits_match_validation(action, maximum, default, extra):
    from local_ai_hub.operation_contracts import operation_tool_input_schema

    schema = operation_input_schema("local_ai_coord", action)["properties"]["limit"]
    assert schema == {"type": "integer", "minimum": 1, "maximum": maximum, "default": default}
    for compact in (False, True):
        combined = operation_tool_input_schema("local_ai_coord", compact=compact)
        branch = next(item["then"] for item in combined["then"]["allOf"]
                      if item.get("if", {}).get("properties", {}).get("action", {}).get("const") == action)
        assert branch["properties"]["limit"] == schema
    arguments = {"action": action, **extra}
    assert validate_operation_arguments("local_ai_coord", action, {**arguments, "limit": maximum}) is None
    assert validate_operation_arguments("local_ai_coord", action, {**arguments, "limit": maximum + 1})


def test_plan_list_does_not_count_file_removed_after_read(tmp_path, monkeypatch):
    workspace = RepoPlanWorkspace(tmp_path)
    workspace.plans_dir.mkdir(parents=True, exist_ok=True)
    for name in ("a", "b", "c"):
        (workspace.plans_dir / f"plan_{name}.plan.json").write_text("{}", encoding="utf-8")

    def read_plan(rel_path):
        if rel_path.endswith("plan_a.plan.json"):
            (tmp_path / rel_path).unlink()
        name = rel_path.rsplit("/", 1)[-1].split(".")[0]
        return {"id": name, "title": name, "tasks": {}}, "revision"

    monkeypatch.setattr(workspace.storage, "read_plan_file", read_plan)
    assert [plan["id"] for plan in workspace.list_plans(offset=1, limit=1)] == ["plan_c"]


def test_plan_list_skips_file_missing_before_read(tmp_path, monkeypatch):
    workspace = RepoPlanWorkspace(tmp_path)
    workspace.plans_dir.mkdir(parents=True, exist_ok=True)
    for name in ("a", "b"):
        (workspace.plans_dir / f"plan_{name}.plan.json").write_text("{}", encoding="utf-8")

    def read_plan(rel_path):
        if rel_path.endswith("plan_a.plan.json"):
            raise FileNotFoundError(rel_path)
        return {"id": "plan_b"}, "revision"

    monkeypatch.setattr(workspace.storage, "read_plan_file", read_plan)
    assert [row["id"] for row in workspace.list_plans(limit=1)] == ["plan_b"]


def test_plan_list_reports_stat_failure_without_aborting(tmp_path, monkeypatch):
    from pathlib import Path

    workspace = RepoPlanWorkspace(tmp_path)
    workspace.plans_dir.mkdir(parents=True, exist_ok=True)
    bad = workspace.plans_dir / "plan_a.plan.json"
    good = workspace.plans_dir / "plan_b.plan.json"
    bad.write_text("{}", encoding="utf-8")
    good.write_text("{}", encoding="utf-8")
    original_stat = Path.stat

    def stat(path, *args, **kwargs):
        if path == bad:
            raise PermissionError("stat denied")
        return original_stat(path, *args, **kwargs)

    monkeypatch.setattr(workspace.storage, "read_plan_file", lambda rel: ({"id": rel}, "revision"))
    monkeypatch.setattr(Path, "stat", stat)
    rows = workspace.list_plans(limit=2)
    assert rows[0]["invalid"] is True and "stat denied" in rows[0]["error"]
    assert rows[1]["id"].endswith("plan_b.plan.json")


@pytest.fixture
def public_planner(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    services = LocalAIServices.__new__(LocalAIServices)
    services.config = {"server": {"state_dir": str(tmp_path / "state")},
                       "security": {"allowed_roots": [str(root)]}}
    return services, str(root)


def test_legacy_board_import_is_not_a_runtime_operation(public_planner):
    services, _root = public_planner
    assert not hasattr(services, "plan_adopt_legacy_board")
    assert not hasattr(RepoPlanWorkspace, "adopt_legacy_board_items")
    assert validate_operation_arguments("local_ai_coord", "plan_adopt_legacy_board", {})
def test_handoff_preflight_reports_unavailable_scoped_inventory(monkeypatch, tmp_path, capsys):
    import sys
    from tools import hubctl

    captured = []
    monkeypatch.setattr(hubctl, "HubClient", lambda **_kwargs: SimpleNamespace(
        post=lambda path, body: captured.append((path, body)) or {"success": False},
    ))
    monkeypatch.setattr(sys, "argv", [
        "hubctl.py", "knowledge", "handoff-preflight", "--root", str(tmp_path),
    ])
    assert hubctl.main() == 1
    assert captured[0][0] == "/api/agent-state/tasks"
    assert captured[0][1]["root"] == str(tmp_path)
    assert "Scoped task inventory unavailable" in capsys.readouterr().out
    assert not (tmp_path / ".local-ai-hub").exists()
def test_real_public_plan_lifecycle(public_planner):
    services, root = public_planner
    assert services.plan_init(root=root)["success"]
    created = services.plan_create(root=root, plan_id="plan_release", title="Release")
    assert created["success"]
    listed = services.plan_list(root=root)
    assert [p["id"] for p in listed["plans"]] == ["plan_release"]
    updated = services.plan_update(root=root, plan_id="plan_release", title="Ready",
                                   expected_revision=created["file_revision"])
    assert updated["plan"]["title"] == "Ready"
    edited = services.plan_task_edit(root=root, plan_id="plan_release", task_id="task_parser",
                                    task_data={"title": "Parser", "work_status": "in_progress"},
                                    expected_revision=updated["file_revision"])
    assert edited["success"]
    board = services.plan_board_view(root=root)
    assert board["columns"]["in_progress"][0]["task_id"] == "task_parser"
    with pytest.raises(RepoPlanConflictError, match="active or unintegrated"):
        services.plan_task_delete(root=root, plan_id="plan_release", task_id="task_parser",
                                  expected_revision=edited["file_revision"])
    reset = services.plan_task_edit(root=root, plan_id="plan_release", task_id="task_parser",
                                    task_data={"work_status": "planned"},
                                    expected_revision=edited["file_revision"])
    deleted = services.plan_task_delete(root=root, plan_id="plan_release", task_id="task_parser",
                                        expected_revision=reset["file_revision"])
    assert deleted["success"]
    assert services.plan_validate(root=root, plan_id="plan_release")["valid"]
    archived = services.plan_archive(root=root, plan_id="plan_release",
                                     expected_revision=deleted["file_revision"])
    assert archived["plan"]["lifecycle"] == "archived"


def test_public_plan_list_returns_truthful_pages(public_planner):
    services, root = public_planner
    assert services.plan_init(root=root)["success"]
    for index in range(4):
        assert services.plan_create(root=root, plan_id=f"plan_{index}", title=f"Plan {index}")["success"]

    first = services.plan_list(root=root, limit=2, offset=0)
    second = services.plan_list(root=root, limit=2, offset=first["next_offset"])

    assert [plan["id"] for plan in first["plans"]] == ["plan_0", "plan_1"]
    assert first["offset"] == 0 and first["next_offset"] == 2
    assert first["partial"] is True and first["complete"] is False
    assert [plan["id"] for plan in second["plans"]] == ["plan_2", "plan_3"]
    assert second["offset"] == 2 and second["next_offset"] is None
    assert second["partial"] is False and second["complete"] is True


def test_plan_list_reports_unverifiable_window_end(public_planner, monkeypatch):
    from local_ai_hub import service_coordination

    services, root = public_planner
    monkeypatch.setattr(service_coordination, "MAX_PAGE_WINDOW", 3)
    assert services.plan_init(root=root)["success"]
    for index in range(5):
        assert services.plan_create(root=root, plan_id=f"plan_{index}", title=f"Plan {index}")["success"]

    page = services.plan_list(root=root, offset=2, limit=2)
    assert [plan["id"] for plan in page["plans"]] == ["plan_2", "plan_3"]
    assert page["window_exhausted"] and page["partial"] and not page["complete"]
    assert page["has_more"] and page["next_offset"] is None

    before_end = services.plan_list(root=root, offset=1, limit=2)
    assert [plan["id"] for plan in before_end["plans"]] == ["plan_1", "plan_2"]
    assert before_end["window_exhausted"] and before_end["next_offset"] is None

    short = services.plan_list(root=root, offset=2, limit=2, query="Plan 2")
    assert len(short["plans"]) == 0
    assert short["complete"] and not short["window_exhausted"]


def test_public_task_edit_persists_typed_graph_without_dropping_obligations(public_planner):
    services, root = public_planner
    assert services.plan_init(root=root)["success"]
    created = services.plan_create(root=root, plan_id="plan_graph", title="Verified work")
    graph = {"version": 1, "units": {"test behavior": {"evidence_type": "test"}}}
    edited = services.plan_task_edit(
        root=root, plan_id="plan_graph", task_id="task_tests",
        task_data={"title": "Test behavior", "acceptance_criteria": ["test behavior"],
                   "verified_execution": graph},
        expected_revision=created["file_revision"], idempotency_key="create-typed-task",
    )
    stored = services.plan_get(root=root, plan_id="plan_graph")
    assert stored["plan"]["tasks"]["task_tests"]["verified_execution"] == graph

    for changes in (
        {"verified_execution": None},
        {"acceptance_criteria": ["different test"], "verified_execution": {
            "version": 1, "units": {"different test": {"evidence_type": "test"}},
        }},
        {"work_status": "completed", "verified_execution": graph},
    ):
        with pytest.raises(RepoPlanConflictError, match="verified execution"):
            services.plan_task_edit(
                root=root, plan_id="plan_graph", task_id="task_tests", task_data=changes,
                expected_revision=edited["file_revision"],
            )
    assert services.plan_get(root=root, plan_id="plan_graph")["file_revision"] == edited["file_revision"]


def test_public_task_edit_rejects_import_of_completed_typed_task(public_planner):
    services, root = public_planner
    assert services.plan_init(root=root)["success"]
    created = services.plan_create(root=root, plan_id="plan_completed", title="Verified work")
    with pytest.raises(RepoPlanConflictError, match="verified execution completion"):
        services.plan_task_edit(
            root=root, plan_id="plan_completed", task_id="task_import",
            task_data={"title": "Claimed complete", "work_status": "completed",
                       "acceptance_criteria": ["test behavior"], "verified_execution": {
                           "version": 1, "units": {"test behavior": {"evidence_type": "test"}},
                       }},
            expected_revision=created["file_revision"],
        )
    assert services.plan_get(root=root, plan_id="plan_completed")["plan"]["tasks"] == {}


def test_plan_list_schema_publishes_bounded_default_and_cursor():
    schema = operation_input_schema("local_ai_coord", "plan_list")
    assert schema["properties"]["limit"]["default"] == 50
    assert schema["properties"]["offset"]["default"] == 0
    assert schema["properties"]["offset"]["minimum"] == 0


def test_hub_client_list_plans_forwards_cursor(monkeypatch):
    client = HubClient.__new__(HubClient)
    forwarded = {}
    monkeypatch.setattr(client, "coord", lambda **kwargs: forwarded.update(kwargs) or {"success": True})

    assert client.list_plans("C:/repo", limit=20, offset=40)["success"] is True
    assert forwarded == {"action": "plan_list", "root": "C:/repo", "query": "",
                         "limit": 20, "offset": 40}


@pytest.mark.parametrize("revision", [0, False, "", [], {}])
def test_public_revision_rejects_coercion(public_planner, revision):
    services, root = public_planner
    created = services.plan_create(root=root, plan_id="plan_release", title="Release")
    with pytest.raises(ValueError, match="expected_revision"):
        services.plan_update(root=root, plan_id="plan_release", expected_revision=revision, title="Bad")
    assert RepoPlanWorkspace(root).get_plan("plan_release")["file_revision"] == created["file_revision"]


@pytest.mark.parametrize("root", ["", ".", 7, False])
def test_public_root_requires_explicit_absolute_directory(public_planner, root):
    services, _ = public_planner
    with pytest.raises(ValueError, match="root"):
        services.plan_list(root=root)


def test_public_root_authorization_applies_before_workspace_creation(public_planner, tmp_path):
    services, _ = public_planner
    foreign = tmp_path / "foreign"
    foreign.mkdir()
    with pytest.raises(ValueError, match="allowed_roots"):
        services.plan_init(root=str(foreign))
    assert not (foreign / ".local-ai-hub").exists()


def test_explicit_root_never_uses_legacy_global_board(public_planner):
    services, root = public_planner
    board = services.plan_board_view(root=root)
    assert all(not items for items in board["columns"].values())
    briefing = services.session_briefing(root=root, include=["board", "plans"])
    assert briefing["board"]["recent_items"] == []
    assert briefing["plans"] == []


def test_session_briefing_rejects_missing_repository_root(public_planner):
    services, _ = public_planner
    with pytest.raises(TypeError, match="root"):
        services.session_briefing(include=["board"])


def test_session_briefing_keeps_plan_inventory_when_board_has_invalid_plan(public_planner):
    services, root = public_planner
    workspace = RepoPlanWorkspace(root)
    workspace.create_plan("plan_good", "Healthy plan")
    workspace.edit_task("plan_good", "task_ready", title="Keep visible")
    (workspace.plans_dir / "plan_bad.plan.json").write_text("{invalid", encoding="utf-8")

    briefing = services.session_briefing(root=root, include=["board", "plans"])

    assert briefing["success"] is True
    assert briefing["partial"] is True
    assert "board" not in briefing
    assert "plan_bad" in briefing["warnings"][0]
    assert any(plan.get("id") == "plan_good" for plan in briefing["plans"])
    assert any(plan.get("invalid") is True for plan in briefing["plans"])


def test_source_ready_is_not_delivered_done(public_planner):
    services, root = public_planner
    RepoPlanWorkspace(root).create_plan("plan_release", "Release", tasks={
        "task_parser": {"title": "Parser", "work_status": "source_ready"}})
    board = services.plan_board_view(root=root)
    assert len(board["columns"]["source_ready"]) == 1
    assert len(board["columns"]["done"]) == 0


@pytest.mark.parametrize("action,field", [
    ("plan_list", "include_archived"), ("plan_create", "goal"),
    ("plan_create", "target_branch"), ("plan_create", "specs"),
    ("plan_update", "status"), ("plan_update", "decisions"),
    ("plan_archive", "archive_reason"), ("plan_board_view", "owner"),
])
def test_planner_contract_rejects_retired_aliases(action, field):
    assert validate_operation_arguments("local_ai_coord", action, {field: "legacy"})


def test_revision_schema_is_content_revision_string():
    schema = operation_input_schema("local_ai_coord", "plan_update")
    assert schema["properties"]["expected_revision"]["type"] == "string"
    assert "root" in schema["required"]
    assert "expected_revision" in schema["required"]


def test_http_plan_endpoint_ignores_shared_changed_paths_transport_metadata(public_planner):
    from local_ai_hub.http_post_repository_analysis import handle_post_plan

    services, root = public_planner
    assert services.plan_init(root=root)["success"]
    for index in range(3):
        assert services.plan_create(root=root, plan_id=f"plan_{index}", title=f"Plan {index}")["success"]
    responses = []
    handler = SimpleNamespace(_send=lambda code, body: responses.append((code, body)))

    assert handle_post_plan(
        handler,
        {"root": root, "limit": 1, "offset": 1, "changed_paths": ["src/changed.py"]},
        "/api/coord/plan_list",
        SimpleNamespace(services=services),
    )
    code, body = responses[0]
    assert code == 200
    assert body["success"] is True
    assert [plan["id"] for plan in body["plans"]] == ["plan_1"]
    assert body["offset"] == 1 and body["next_offset"] == 2
    assert body["has_more"] is True


def test_real_http_client_mcp_plan_roundtrip(public_planner, monkeypatch):
    from local_ai_hub import mcp_server
    from local_ai_hub.http_post_repository_analysis import handle_post_plan

    services, root = public_planner
    responses = []
    handler = SimpleNamespace(_send=lambda code, body: responses.append((code, body)))
    client = HubClient.__new__(HubClient)

    def post(path, payload, **kwargs):
        assert handle_post_plan(handler, payload, path, SimpleNamespace(services=services))
        code, body = responses.pop()
        assert code < 500
        return body

    client.post = post
    monkeypatch.setattr(mcp_server, "CLIENT", client)
    monkeypatch.setattr(mcp_server, "_compact", lambda result, *args, **kwargs: result)
    call = getattr(mcp_server.local_ai_coord, "__wrapped__", mcp_server.local_ai_coord)
    created = call(action="plan_create", root=root, plan_id="plan_release", title="Release")
    assert created["success"], created
    updated = call(action="plan_update", root=root, plan_id="plan_release", title="Ready",
                   expected_revision=created["file_revision"])
    assert updated["plan"]["title"] == "Ready"
    assert call(action="plan_list", root=root)["plans"][0]["title"] == "Ready"


def test_mcp_task_claim_keeps_task_action(monkeypatch):
    from local_ai_hub import mcp_server
    calls = []
    client = HubClient.__new__(HubClient)
    client.post = lambda path, payload, **kwargs: calls.append((path, payload)) or {"success": True}
    monkeypatch.setattr(mcp_server, "CLIENT", client)
    monkeypatch.setattr(mcp_server, "_compact", lambda result, *args, **kwargs: result)
    call = getattr(mcp_server.local_ai_coord, "__wrapped__", mcp_server.local_ai_coord)
    assert call(action="task_claim", root="C:/repo", task_id="task_123", owner="codex")["success"]
    assert calls[0][0] == "/api/agent-state/tasks"
    assert calls[0][1]["action"] == "claim"
    assert calls[0][1]["owner"] == "codex"
