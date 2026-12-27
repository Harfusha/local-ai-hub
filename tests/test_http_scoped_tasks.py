"""Repository-scoped task pagination must filter before counting the page."""
from __future__ import annotations

from dataclasses import dataclass

import pytest

from local_ai_hub.agent_tasks import TaskPage
from local_ai_hub.agent_diagnostics import project_agent_response
from local_ai_hub.http_scoped_tasks import page_scoped_tasks


@dataclass
class Task:
    root: str
    name: str


class Store:
    def __init__(self, tasks):
        self.tasks = tasks

    def list_tasks(self, *, status, limit, offset, include_stale, query, repo_root):
        scoped = [task for task in self.tasks if task.root == repo_root]
        return TaskPage(tuple(scoped[offset:offset + limit]), total_count=len(scoped), active_count=0)


def page(store, root, limit, offset, **kwargs):
    return page_scoped_tasks(
        store.list_tasks, lambda task: task.root == root, status=None,
        limit=limit, offset=offset, include_stale=False, query="",
        repo_root=root,
        **kwargs,
    )


def test_root_is_filtered_before_pagination_and_offset():
    tasks = [Task("other", str(i)) for i in range(30)] + [
        Task("target", str(i)) for i in range(13)
    ]
    store = Store(tasks)
    a = page(store, "target", 5, 0)
    b = page(store, "target", 5, a["next_offset"])
    c = page(store, "target", 5, b["next_offset"])
    assert [item.name for item in a["tasks"]] == [str(i) for i in range(5)]
    assert [item.name for item in b["tasks"]] == [str(i) for i in range(5, 10)]
    assert [item.name for item in c["tasks"]] == [str(i) for i in range(10, 13)]
    assert a["has_more"] and b["has_more"]
    assert c["has_more"] is False
    assert c["incomplete"] is False
    assert a["total_count"] == 13 and a["active_count"] == 0


def test_scope_filter_advances_cursor_by_scanned_rows_not_visible_rows():
    tasks = [Task("other", str(i)) for i in range(6)] + [
        Task("target", str(i)) for i in range(4)
    ]

    def list_unscoped(*, status, limit, offset, include_stale, query, repo_root):
        # Model rows admitted by SQL identity filters but rejected by root revalidation.
        return TaskPage(tuple(tasks[offset:offset + limit]), total_count=len(tasks), active_count=0)

    first = page_scoped_tasks(
        list_unscoped, lambda task: task.root == "target", status=None,
        limit=5, offset=0, include_stale=False, query="", repo_root="target",
    )
    second = page_scoped_tasks(
        list_unscoped, lambda task: task.root == "target", status=None,
        limit=5, offset=first["next_offset"], include_stale=False, query="", repo_root="target",
    )

    assert first["tasks"] == []
    assert first["has_more"] is True
    assert first["next_offset"] == 5
    assert [task.name for task in second["tasks"]] == ["0", "1", "2", "3"]
    assert second["has_more"] is False
    assert second["next_offset"] == 10


def test_unavailable_root_can_finish_with_complete_empty_page():
    store = Store([Task("other", "one")])
    result = page(store, "target", 5, 0)
    assert result["tasks"] == []
    assert result["has_more"] is False
    assert result["incomplete"] is False
    assert result["total_count"] == 0


def test_repository_scope_does_not_fall_back_to_global_task_listing():
    def list_unscoped(*, status, limit, offset, include_stale, query):
        return TaskPage((Task("target", "private"),))

    with pytest.raises(TypeError, match="repo_root"):
        page_scoped_tasks(
            list_unscoped, lambda task: task.root == "target", status=None,
            limit=5, offset=0, include_stale=False, query="", repo_root="target",
        )


def test_opencode_goal_binding_only_survives_authorized_scoped_task_response():
    root = "C:/repo"
    task_id = "task-123"
    session_id = "session-456"
    actor = "codex"
    contract = {
        "goal": "Fix scoped task projection",
        "acceptance_criteria": ["Keep the session-bound goal state"],
    }
    record = {
        "version": 1,
        "revision": 7,
        "state": {
            "taskId": task_id,
            "root": root,
            "goal": contract["goal"],
            "criteria": contract["acceptance_criteria"],
        },
    }
    task = {
        "task_id": task_id,
        "repo_root": root,
        "owner": actor,
        "context": {"session_id": session_id},
        "contract": contract,
        "checkpoint": {
            "state_data": {"_opencode_goal": record, "_private": "drop"},
        },
        "unrelated": {"state_data": {"_opencode_goal": record}},
    }
    response = {"success": True, "task": task}

    for action in ("get", "checkpoint"):
        authorized = project_agent_response(
            response, enabled=False,
            authorized_opencode_goal_binding=(action, root, task_id, session_id, actor),
        )
        assert authorized["task"]["checkpoint"]["state_data"] == {"_opencode_goal": record}
        assert "_opencode_goal" not in authorized["task"]["unrelated"]["state_data"]
        twice = project_agent_response(
            authorized, enabled=False,
            authorized_opencode_goal_binding=(action, root, task_id, session_id, actor),
        )
        assert twice["task"]["checkpoint"]["state_data"] == {"_opencode_goal": record}
        assert "_opencode_goal" not in twice["task"]["unrelated"]["state_data"]

    without_goal_state = {
        **response,
        "task": {
            **task,
            "checkpoint": {"state_data": {"_private": "drop"}},
        },
    }
    projected_without_goal_state = project_agent_response(
        without_goal_state, enabled=False,
        authorized_opencode_goal_binding=("checkpoint", root, task_id, session_id, actor),
    )
    assert projected_without_goal_state["success"] is True
    assert "_opencode_goal" not in projected_without_goal_state["task"]["checkpoint"]["state_data"]

    without_binding = project_agent_response(response, enabled=False)
    assert "_opencode_goal" not in without_binding["task"]["checkpoint"]["state_data"]

    wrong_session = project_agent_response(
        response, enabled=False,
        authorized_opencode_goal_binding=("get", root, task_id, "other-session", actor),
    )
    assert "_opencode_goal" not in wrong_session["task"]["checkpoint"]["state_data"]

    malformed_binding = project_agent_response(
        response, enabled=False,
        authorized_opencode_goal_binding=("get", root, task_id, session_id),
    )
    assert malformed_binding["success"] is True
    assert "_opencode_goal" not in malformed_binding["task"]["checkpoint"]["state_data"]

    task_list = project_agent_response(
        {"success": True, "tasks": [task]}, enabled=False,
        authorized_opencode_goal_binding=("get", root, task_id, session_id, actor),
    )
    assert "_opencode_goal" not in task_list["tasks"][0]["checkpoint"]["state_data"]

    aggregate = project_agent_response(
        {"success": True, "task": task}, enabled=False, _aggregate=True,
        authorized_opencode_goal_binding=("get", root, task_id, session_id, actor),
    )
    assert "_opencode_goal" not in aggregate["task"]["checkpoint"]["state_data"]


def test_http_session_bound_task_get_and_checkpoint_preserve_goal_state(tmp_path):
    import json
    import threading
    from urllib.error import HTTPError
    from urllib.request import Request, urlopen

    from local_ai_hub import http_server
    from local_ai_hub.agent_identity import ScopeContext
    from local_ai_hub.agent_tasks import TaskCheckpoint
    from local_ai_hub.agent_diagnostics import detailed_diagnostics_enabled
    from local_ai_hub.app import LocalAIApp
    from local_ai_hub.project_config import resolve_project_context
    from local_ai_hub.state_paths import configured_state_dir
    from tests.agent_fixture_support import bootstrap_project, task_contract

    root = tmp_path.resolve()
    bootstrap_project(root)
    config_path = tmp_path / "config.toml"
    config_path.write_text(
        "\n".join((
            "[local_ai_hub]", "config_schema_version = 1", "",
            "[server]", 'bind = "127.0.0.1"', "port = 11435",
            f"state_dir = {json.dumps((tmp_path / 'state').as_posix())}", "",
            "[security]", f"allowed_roots = [{json.dumps(root.as_posix())}]", "",
            "[agent_state]", "enabled = true", "",
            "[telemetry]", 'mode = "minimal"', "",
            "[agent_output]", "detailed_diagnostics = false", "",
            "[prewarm]", "enabled = false", "",
            "[code_intelligence]", "enabled = false", "serena_enabled = false",
            "preprocess_serena = false", "",
            "[setup]", "install_optional_tools = false",
            f"install_dir = {json.dumps(str(tmp_path / 'installation'))}", "",
            "[models]", "allow_hf_downloads = false", "",
            "[hardware]", 'profile = "cpu"',
        )),
        encoding="utf-8",
    )
    app = LocalAIApp(str(config_path))
    previous_app = http_server.APP
    http_server.APP = app
    server = http_server.LocalAIHTTPServer(("127.0.0.1", 0), http_server.Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    actor = "opencode-local"
    task_id = "opencode-goal-http"
    session_id = "ses_opencode_goal_http"
    goal = "Keep session-bound OpenCode recovery state"
    criteria = ["get and checkpoint preserve the record"]
    state = {
        "taskId": task_id, "root": str(root), "goal": goal,
        "criteria": criteria, "status": "RUNNING", "turns": 0,
    }
    record = {"version": 1, "revision": 1, "state": state}

    def post(payload):
        request = Request(
            f"http://127.0.0.1:{server.server_address[1]}/api/agent-state/tasks",
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Content-Type": "application/json", "Connection": "close",
                "X-LocalAI-Agent": actor,
            },
            method="POST",
        )
        try:
            with urlopen(request, timeout=15) as response:
                return response.status, json.loads(response.read().decode("utf-8"))
        except HTTPError as exc:
            return exc.code, json.loads(exc.read().decode("utf-8"))

    try:
        assert app.config["telemetry"]["mode"] == "minimal"
        assert detailed_diagnostics_enabled(app.config, store=app.debug_traces) is False
        repository_id = resolve_project_context(root, configured_state_dir(app.config)).coordination_id
        app.agent_tasks.create(
            task_contract(goal, acceptance_criteria=tuple(criteria)),
            ScopeContext(task_id=task_id, repository_id=repository_id, session_id=session_id),
            task_id=task_id, repo_root=str(root), actor=actor,
        )

        status, claimed = post({
            "action": "claim", "root": str(root), "task_id": task_id,
            "session_id": session_id, "client_instance_id": "http-goal-test",
            "owner": actor,
        })
        assert status == 200 and claimed["success"] is True, claimed
        status, loaded = post({
            "action": "get", "root": str(root), "task_id": task_id,
            "session_id": session_id,
        })
        assert status == 200 and loaded["success"] is True, loaded
        assert "_opencode_goal" not in loaded["task"]["checkpoint"]["state_data"]

        checkpoint = TaskCheckpoint.from_dict(loaded["task"]["checkpoint"]).to_dict()
        checkpoint["state_data"].update(_opencode_goal=record, _private="drop")
        status, saved = post({
            "action": "checkpoint", "root": str(root), "task_id": task_id,
            "session_id": session_id, "checkpoint": checkpoint,
            "attempt_fence": claimed["attempt_fence"],
            "expected_binding": {"goal": goal, "session_id": session_id},
            "expected_root": str(root), "expected_criteria": criteria,
            "expected_revision": loaded["task"]["checkpoint_revision"],
            "idempotency_key": "opencode-goal-http-test",
        })
        assert status == 200 and saved["success"] is True, saved
        # A lost response must permit the same fenced request to replay with
        # its original checkpoint digest and idempotency key.
        status, replayed = post({
            "action": "checkpoint", "root": str(root), "task_id": task_id,
            "session_id": session_id, "checkpoint": checkpoint,
            "attempt_fence": claimed["attempt_fence"],
            "expected_binding": {"goal": goal, "session_id": session_id},
            "expected_root": str(root), "expected_criteria": criteria,
            "expected_revision": loaded["task"]["checkpoint_revision"],
            "idempotency_key": "opencode-goal-http-test",
        })
        assert status == 200 and replayed["success"] is True, replayed
        assert replayed["task"]["checkpoint"] == saved["task"]["checkpoint"]
        saved_state_data = saved["task"]["checkpoint"]["state_data"]
        loaded_state_data = loaded["task"]["checkpoint"]["state_data"]
        assert saved_state_data["_opencode_goal"] == record
        assert "_private" not in saved_state_data
        assert set(saved_state_data) == set(loaded_state_data) | {"_opencode_goal"}
        assert all(saved_state_data[key] == value for key, value in loaded_state_data.items())

        status, reread = post({
            "action": "get", "root": str(root), "task_id": task_id,
            "session_id": session_id,
        })
        assert status == 200 and reread["success"] is True, reread
        assert reread["task"]["checkpoint"]["state_data"] == saved_state_data

        status, foreign = post({
            "action": "get", "root": str(root), "task_id": task_id,
            "session_id": "ses_foreign_http_client",
        })
        assert status == 200 and foreign["success"] is True
        assert "_opencode_goal" not in foreign["task"]["checkpoint"]["state_data"]

        status, sdk_get = post({"action": "get", "root": str(root), "task_id": task_id})
        assert status == 200 and sdk_get["success"] is True
        assert "_opencode_goal" not in sdk_get["task"]["checkpoint"]["state_data"]

        unbound_id = "unbound-http-task"
        app.agent_tasks.create(
            task_contract("Unbound task", acceptance_criteria=("read task",)),
            ScopeContext(task_id=unbound_id, repository_id=repository_id),
            task_id=unbound_id, repo_root=str(root), actor=actor,
        )
        status, unbound = post({
            "action": "get", "root": str(root), "task_id": unbound_id,
            "session_id": session_id,
        })
        assert status == 200 and unbound["success"] is True
        assert "_opencode_goal" not in unbound["task"]["checkpoint"]["state_data"]
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
        http_server.APP = previous_app
        app.close()
