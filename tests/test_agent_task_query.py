from __future__ import annotations

from contextlib import closing
import json
from pathlib import Path
import threading
import uuid

import pytest

import local_ai_hub.agent_tasks as agent_tasks
from local_ai_hub.agent_events import AgentStateStore
from local_ai_hub.agent_identity import ScopeContext
from local_ai_hub.agent_tasks import ConcurrentTaskUpdateError, GoalContract, TaskCheckpoint, TaskPage, TaskStore
from local_ai_hub.client import HubClient
from local_ai_hub import mcp_server


@pytest.fixture
def store(tmp_path: Path) -> TaskStore:
    return TaskStore(AgentStateStore(tmp_path / "agent_state.sqlite3"))


def _contract(goal: str, criterion: str = "query") -> GoalContract:
    return GoalContract(
        goal=goal,
        acceptance_criteria=(criterion,),
        slo_profile={"verified_execution": {"version": 1, "units": {
            criterion: {"evidence_type": "test"},
        }}},
    )


def _create(store: TaskStore, task_id: str, goal: str) -> None:
    store.create(
        _contract(goal),
        ScopeContext(repository_id="repo-1", branch="main", task_id=task_id),
        task_id=task_id,
    )


def test_task_checkpoint_rejects_stale_revision_from_independent_store_instances(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    import local_ai_hub.agent_task_mutation as task_mutation

    # Exercise the timestamp-collision edge without relying on system clock precision.
    monkeypatch.setattr(task_mutation.time, "time", lambda: 1_800_000_000.0)
    database = tmp_path / "shared-agent-state.sqlite3"
    first = TaskStore(AgentStateStore(database))
    second = TaskStore(AgentStateStore(database))
    _create(first, "stale-checkpoint-task", "Protect checkpoint revisions")
    stale = first.get("stale-checkpoint-task")
    assert stale is not None

    second.checkpoint(
        stale.task_id,
        TaskCheckpoint(phase="newer", next_action="keep this checkpoint"),
        actor="agent",
        idempotency_key="newer-checkpoint",
    )

    with pytest.raises(ConcurrentTaskUpdateError):
        first.checkpoint(
            stale.task_id,
            TaskCheckpoint(phase="stale", next_action="must not overwrite"),
            actor="agent",
            idempotency_key="stale-checkpoint",
            expected_revision=stale.updated_at,
        )

    current = first.get(stale.task_id)
    assert current is not None
    assert current.checkpoint.phase == "newer"


def test_task_query_matches_goal_and_checkpoint_fields(store: TaskStore) -> None:
    _create(store, "header-task", "Improve dashboard header")
    _create(store, "search-task", "Improve repository search")
    store.checkpoint(
        "search-task",
        TaskCheckpoint(phase="implementation", next_action="verify header"),
        actor="agent",
        idempotency_key="search-checkpoint",
    )

    matches = store.list_tasks(query="HEADER")

    assert {task.task_id for task in matches.tasks} == {"header-task", "search-task"}


def test_task_query_reports_bounded_scan_truncation(
    store: TaskStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(agent_tasks, "MAX_TASK_QUERY_SCAN_ROWS", 2, raising=False)
    for index in range(3):
        _create(store, f"task-{index}", f"Unrelated task {index}")

    matches = store.list_tasks(query="not-present")

    assert matches.tasks == ()
    assert matches.query_truncated is True
    assert not isinstance(matches, list)


def test_client_list_tasks_sends_query_to_agent_state_route() -> None:
    client = object.__new__(HubClient)
    captured: dict[str, object] = {}

    def post(path: str, payload: dict[str, object]) -> dict[str, object]:
        captured.update(path=path, payload=payload)
        return {"success": True, "tasks": []}

    client.post = post  # type: ignore[method-assign]

    client.list_tasks(query="find header")

    assert captured == {
        "path": "/api/agent-state/tasks",
        "payload": {"action": "list", "limit": 100, "query": "find header"},
    }


def test_coord_task_list_forwards_query_to_client(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, object] = {}

    class Client:
        def coord(self, **kwargs: object) -> dict[str, object]:
            captured.update(kwargs)
            return {"success": True, "tasks": []}

    monkeypatch.setattr(mcp_server, "CLIENT", Client())

    mcp_server.local_ai_coord(action="task_list", query="find header")

    assert captured["action"] == "task_list"
    assert captured["query"] == "find header"


@pytest.fixture
def live_api(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    from local_ai_hub import http_server
    from local_ai_hub.app import LocalAIApp
    import json
    import subprocess

    server = http_server.LocalAIHTTPServer(("127.0.0.1", 0), http_server.Handler)
    config = tmp_path / "config.toml"
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
    project_root = Path(__file__).resolve().parents[1]
    allowed_roots = json.dumps([project_root.as_posix(), tmp_path.as_posix()])
=======
    project_root = tmp_path
>>>>>>> origin/feat/native-desktop-hub
=======
=======
>>>>>>> codex/pr9-v4-clean-publish
=======
>>>>>>> codex/pr9-v4-completion
=======
>>>>>>> codex/pr9-v4-final-publish-20261130
    project_root = tmp_path / "project"
    control = project_root / ".local-ai-hub"
    control.mkdir(parents=True)
    (control / "project.json").write_text(json.dumps({
        "schema_version": 1, "project_id": "3b3fb779-3cf6-4d36-89ec-f4c647c826dd", "mode": "shared",
    }), encoding="utf-8")
    (control / ".gitignore").write_text("local/\n", encoding="utf-8")
    (project_root / "README.md").write_text("task query fixture\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(project_root), "init", "--quiet"], check=True, timeout=15)
    subprocess.run(["git", "-C", str(project_root), "-c", "user.name=Fixture", "-c",
                    "user.email=fixture@example.invalid", "add", "."], check=True, timeout=15)
    subprocess.run(["git", "-C", str(project_root), "-c", "user.name=Fixture", "-c",
                    "user.email=fixture@example.invalid", "commit", "--quiet", "-m", "bootstrap"],
                   check=True, timeout=15)
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
>>>>>>> codex/pr9-v4-snapshot
=======
>>>>>>> codex/pr9-v4-clean-publish
=======
>>>>>>> codex/pr9-v4-completion
=======
>>>>>>> codex/pr9-v4-final-publish-20261130
    config.write_text(
        f'[local_ai_hub]\nconfig_schema_version = 1\n\n[server]\nbind = "127.0.0.1"\nport = {server.server_address[1]}\n'
        f'state_dir = "{(tmp_path / "state").as_posix()}"\n'
        "\n[agent_state]\nenabled = true\n"
        f"\n[security]\nallowed_roots = {allowed_roots}\n",
        encoding="utf-8",
    )
    app = LocalAIApp(str(config))
    monkeypatch.setattr(http_server, "APP", app)
    client = HubClient(config_path=str(config), auto_start=False)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield app, client
    finally:
        client.close()
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)
        app.close()


def test_http_task_query_searches_contract_checkpoint_and_owner_before_limit(live_api, tmp_path: Path) -> None:
    from local_ai_hub.agent_identity import ScopeContext
    from urllib.parse import urlencode

    app, client = live_api
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
    project_root = tmp_path / "query-project"
    project_root.mkdir()
    root = str(project_root.resolve())
=======
    root = str(tmp_path)
>>>>>>> origin/feat/native-desktop-hub
=======
    root = str(tmp_path / "project")
>>>>>>> codex/pr9-v4-snapshot
=======
    root = str(tmp_path / "project")
>>>>>>> codex/pr9-v4-clean-publish
=======
    root = str(tmp_path / "project")
>>>>>>> codex/pr9-v4-completion
=======
    root = str(tmp_path / "project")
>>>>>>> codex/pr9-v4-final-publish-20261130
    rootless = client.create_task({"goal": "Root is required"}, task_id="query-rootless")
    assert rootless["success"] is False
    assert rootless["error_code"] == "root_required"
    split_root = client.post("/api/agent-state/tasks", {
        "action": "create", "root": root, "repo_root": str(tmp_path),
        "task_id": "query-split-root", "contract": {"goal": "Root identity stays consistent"},
    })
    assert split_root["success"] is False
    assert "root" in split_root["error"].lower()
    assert not (Path(root) / ".local-ai-hub/agent-os/tasks/query-split-root.json").exists()
    created = client.create_task(
        {
            "goal": "goal-needle",
            "acceptance_criteria": ["criterion-needle"],
            "slo_profile": {"verified_execution": {"version": 1, "units": {
                "criterion-needle": {"evidence_type": "test"},
            }}},
        },
        task_id="query-match",
        root=root,
    )
    assert created["success"], created
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
    checkpoint = client.post("/api/agent-state/tasks", {
=======
    checkpointed = client.post("/api/agent-state/tasks", {
>>>>>>> codex/pr9-v4-snapshot
=======
    checkpointed = client.post("/api/agent-state/tasks", {
>>>>>>> codex/pr9-v4-clean-publish
=======
    checkpointed = client.post("/api/agent-state/tasks", {
>>>>>>> codex/pr9-v4-completion
=======
    checkpointed = client.post("/api/agent-state/tasks", {
>>>>>>> codex/pr9-v4-final-publish-20261130
        "action": "checkpoint",
        "task_id": "query-match",
        "root": root,
        "expected_revision": created["task"]["updated_at"],
        "checkpoint": {
            "phase": "phase-needle",
            "next_action": "action-needle",
            "affected_paths": ["path-needle"],
            "blockers": ["blocker-needle"],
        },
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
    })
    assert checkpoint["success"], checkpoint
    stale_checkpoint = client.post("/api/agent-state/tasks", {
        "action": "checkpoint",
        "task_id": "query-match",
        "root": root,
        "expected_revision": created["task"]["updated_at"],
        "checkpoint": {
            "phase": "stale-phase",
            "next_action": "must not overwrite newer checkpoint",
            "affected_paths": [],
            "blockers": [],
        },
    })
    assert stale_checkpoint["success"] is False
    assert stale_checkpoint["status_code"] == 409
    assert client.create_task({"goal": "Newest unrelated task"}, task_id="query-other", root=root)["success"]
=======
    })["success"]
    other = client.create_task({"goal": "Newest unrelated task"}, task_id="query-other", root=root)
    assert other["success"], other
=======
    })["success"]
    assert client.create_task({
        "goal": "Newest unrelated task",
        "acceptance_criteria": ["task list"],
        "slo_profile": {"verified_execution": {"version": 1, "units": {
            "task list": {"evidence_type": "test"},
        }}},
    }, task_id="query-other", root=root)["success"]
>>>>>>> origin/feat/verified-execution-engine
    repository_id = resolve_project_context(
        root, configured_state_dir(app.config)
    ).coordination_id
>>>>>>> origin/feat/native-desktop-hub
    app.agent_tasks.create(
<<<<<<< HEAD
        GoalContract(goal="Owner-only task"),
        ScopeContext(repository_id=created["task"]["context"]["repository_id"], session_id="session-query-owner"),
=======
        _contract("Owner-only task", "owner"),
        ScopeContext(repository_id=repository_id, session_id="session-query-owner"),
>>>>>>> origin/feat/verified-execution-engine
        task_id="query-owner",
=======
    })
    assert checkpointed["success"], checkpointed
    assert client.create_task(
        {"goal": "Newest unrelated task", "acceptance_criteria": ["Task remains searchable"]},
        task_id="query-other", root=root,
    )["success"]
    owner_task_id = f"query-owner-{uuid.uuid4().hex}"
    app.agent_tasks.create(
        GoalContract(goal="Owner-only task", acceptance_criteria=("Owner identity stays scoped",)),
        ScopeContext(session_id="session-query-owner"),
        task_id=owner_task_id,
>>>>>>> codex/pr9-v4-snapshot
=======
    })
    assert checkpointed["success"], checkpointed
    assert client.create_task(
        {"goal": "Newest unrelated task", "acceptance_criteria": ["Task remains searchable"]},
        task_id="query-other", root=root,
    )["success"]
    owner_task_id = f"query-owner-{uuid.uuid4().hex}"
    app.agent_tasks.create(
        GoalContract(goal="Owner-only task", acceptance_criteria=("Owner identity stays scoped",)),
        ScopeContext(session_id="session-query-owner"),
        task_id=owner_task_id,
>>>>>>> codex/pr9-v4-clean-publish
=======
    })
    assert checkpointed["success"], checkpointed
    assert client.create_task(
        {"goal": "Newest unrelated task", "acceptance_criteria": ["Task remains searchable"]},
        task_id="query-other", root=root,
    )["success"]
    owner_task_id = f"query-owner-{uuid.uuid4().hex}"
    app.agent_tasks.create(
        GoalContract(goal="Owner-only task", acceptance_criteria=("Owner identity stays scoped",)),
        ScopeContext(session_id="session-query-owner"),
        task_id=owner_task_id,
>>>>>>> codex/pr9-v4-completion
=======
    })
    assert checkpointed["success"], checkpointed
    assert client.create_task(
        {"goal": "Newest unrelated task", "acceptance_criteria": ["Task remains searchable"]},
        task_id="query-other", root=root,
    )["success"]
    owner_task_id = f"query-owner-{uuid.uuid4().hex}"
    app.agent_tasks.create(
        GoalContract(goal="Owner-only task", acceptance_criteria=("Owner identity stays scoped",)),
        ScopeContext(session_id="session-query-owner"),
        task_id=owner_task_id,
>>>>>>> codex/pr9-v4-final-publish-20261130
        actor="distinct-owner",
    )

    for term in (
        "query-match", "goal-needle", "criterion-needle", "phase-needle", "action-needle",
        "path-needle", "blocker-needle",
    ):
        result = client.list_tasks(query=term.upper(), limit=1, root=root)
        assert [task["task_id"] for task in result["tasks"]] == ["query-match"], term
    assert [task.task_id for task in app.agent_tasks.list_tasks(query="DISTINCT-OWNER", limit=1).tasks] == [owner_task_id]
    query = urlencode({"root": root, "query": "BLOCKER-NEEDLE", "limit": 1})
    assert [task["task_id"] for task in client.get(f"/api/agent-state/tasks?{query}")["tasks"]] == ["query-match"]
    assert {task["task_id"] for task in client.list_tasks(query="  ", limit=10, root=root)["tasks"]} == {
        "query-match", "query-other"
    }


@pytest.mark.parametrize(("query", "error_code"), [
    ("", "root_required"), ("?root=all", "invalid_root"),
    ("?root=__all__", "invalid_root"),
])
def test_http_task_get_requires_root_and_rejects_global_aliases(
    live_api, query: str, error_code: str,
) -> None:
    _app, client = live_api

    result = client.get(f"/api/agent-state/tasks{query}")

    assert result.get("success") is False
    assert result.get("error_code") == error_code
    assert "tasks" not in result


def test_rootless_task_get_never_reads_global_inventory(live_api, monkeypatch) -> None:
    from local_ai_hub import http_server

    app, client = live_api
    calls = []
    original_list_tasks = app.agent_tasks.list_tasks
    monkeypatch.setattr(client, "_request_scope", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(http_server.Handler, "_require_authorized", lambda *_args, **_kwargs: True)
    monkeypatch.setattr(
        app.agent_tasks,
        "list_tasks",
        lambda **kwargs: calls.append(kwargs) or original_list_tasks(**kwargs),
    )

    result = client.get("/api/agent-state/tasks")

    assert result.get("error_code") == "root_required"
    assert calls == []


def test_http_task_query_skips_stale_matches_before_page_limit(live_api) -> None:
    from local_ai_hub.sqlite_support import connect_sqlite

    app, _client = live_api
    stale = app.agent_tasks.create(_contract("page-needle stale"), ScopeContext(), task_id="stale-match")
    fresh = app.agent_tasks.create(_contract("page-needle fresh"), ScopeContext(), task_id="fresh-match")
    with closing(connect_sqlite(app.agent_state.db_path)) as con:
        con.execute(
            "UPDATE agent_tasks_projection SET heartbeat_expires_at=?, updated_at=? WHERE task_id=?",
            (1.0, 2.0, stale.task_id),
        )
        con.execute(
            "UPDATE agent_tasks_projection SET heartbeat_expires_at=?, updated_at=? WHERE task_id=?",
            (0.0, 1.0, fresh.task_id),
        )
        con.commit()

    matches = app.agent_tasks.list_tasks(query="page-needle", limit=1)

    assert [task.task_id for task in matches.tasks] == ["fresh-match"]


def test_http_task_query_rejects_non_string_payload(live_api, tmp_path: Path) -> None:
    _app, client = live_api

    result = client.post("/api/agent-state/tasks", {
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
        "action": "list", "query": ["needle"], "root": str(tmp_path),
=======
        "action": "list", "query": ["needle"], "root": str(tmp_path / "project"),
>>>>>>> codex/pr9-v4-snapshot
=======
        "action": "list", "query": ["needle"], "root": str(tmp_path / "project"),
>>>>>>> codex/pr9-v4-clean-publish
=======
        "action": "list", "query": ["needle"], "root": str(tmp_path / "project"),
>>>>>>> codex/pr9-v4-completion
=======
        "action": "list", "query": ["needle"], "root": str(tmp_path / "project"),
>>>>>>> codex/pr9-v4-final-publish-20261130
    })

    assert result["success"] is False
    assert result["terminal"] is True
    assert result["retryable"] is False
    assert "query" in result["error"].lower()


def test_http_task_query_surfaces_scan_truncation(live_api, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    app, client = live_api
    monkeypatch.setattr(
        app.agent_tasks,
        "list_tasks",
        lambda **_kwargs: TaskPage(query_truncated=True),
    )

<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
    result = client.list_tasks(query="needle", root=str(tmp_path))
=======
    result = client.list_tasks(query="needle", root=str(tmp_path / "project"))
>>>>>>> codex/pr9-v4-snapshot
=======
    result = client.list_tasks(query="needle", root=str(tmp_path / "project"))
>>>>>>> codex/pr9-v4-clean-publish
=======
    result = client.list_tasks(query="needle", root=str(tmp_path / "project"))
>>>>>>> codex/pr9-v4-completion
=======
    result = client.list_tasks(query="needle", root=str(tmp_path / "project"))
>>>>>>> codex/pr9-v4-final-publish-20261130

    assert result["success"] is True
    assert result["tasks"] == []
    assert result["query_truncated"] is True


def test_count_matches_task_list_status_and_staleness_filters(store: TaskStore) -> None:
    from local_ai_hub.agent_tasks import TaskStatus

    _create(store, "active-count", "Active task")
    _create(store, "planned-count", "Planned task")
    store.transition(
        "active-count",
        TaskStatus.ACTIVE,
        reason="count test",
        actor="test",
        idempotency_key="active-count-transition",
    )

    assert store.count(include_stale=False) == len(store.list_tasks(include_stale=False).tasks)
    assert store.count(TaskStatus.ACTIVE, include_stale=False) == len(
        store.list_tasks(status=TaskStatus.ACTIVE, include_stale=False).tasks
    )
    summary = store.list_tasks(include_counts=True)
    assert summary.total_count == 2
    assert summary.active_count == 1
