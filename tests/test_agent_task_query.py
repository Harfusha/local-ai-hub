from __future__ import annotations

from contextlib import closing
from pathlib import Path
import threading

import pytest

import local_ai_hub.agent_tasks as agent_tasks
from local_ai_hub.agent_events import AgentStateStore
from local_ai_hub.agent_identity import ScopeContext
from local_ai_hub.agent_tasks import GoalContract, TaskCheckpoint, TaskPage, TaskStore
from local_ai_hub.client import HubClient
from local_ai_hub import mcp_server


@pytest.fixture
def store(tmp_path: Path) -> TaskStore:
    return TaskStore(AgentStateStore(tmp_path / "agent_state.sqlite3"))


def _create(store: TaskStore, task_id: str, goal: str) -> None:
    store.create(
        GoalContract(goal=goal),
        ScopeContext(repository_id="repo-1", branch="main", task_id=task_id),
        task_id=task_id,
    )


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

    server = http_server.LocalAIHTTPServer(("127.0.0.1", 0), http_server.Handler)
    config = tmp_path / "config.toml"
    project_root = Path(__file__).resolve().parents[1]
    config.write_text(
        f'[local_ai_hub]\nconfig_schema_version = 1\n\n[server]\nbind = "127.0.0.1"\nport = {server.server_address[1]}\n'
        f'state_dir = "{(tmp_path / "state").as_posix()}"\n'
        "\n[agent_state]\nenabled = true\n"
        f'\n[security]\nallowed_roots = ["{project_root.as_posix()}"]\n',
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


def test_http_task_query_searches_contract_checkpoint_and_owner_before_limit(live_api) -> None:
    from local_ai_hub.agent_identity import ScopeContext
    from local_ai_hub.project_config import resolve_project_context
    from local_ai_hub.state_paths import configured_state_dir
    from urllib.parse import urlencode

    app, client = live_api
    root = str(Path(__file__).resolve().parents[1])
    rootless = client.create_task({"goal": "Root is required"}, task_id="query-rootless")
    assert rootless["success"] is False
    assert rootless["error_code"] == "root_required"
    created = client.create_task(
        {"goal": "goal-needle", "acceptance_criteria": ["criterion-needle"]}, task_id="query-match", root=root
    )
    assert created["success"], created
    assert client.post("/api/agent-state/tasks", {
        "action": "checkpoint",
        "task_id": "query-match",
        "root": root,
        "checkpoint": {
            "phase": "phase-needle",
            "next_action": "action-needle",
            "affected_paths": ["path-needle"],
            "blockers": ["blocker-needle"],
        },
    })["success"]
    assert client.create_task({"goal": "Newest unrelated task"}, task_id="query-other", root=root)["success"]
    repository_id = resolve_project_context(
        root, configured_state_dir(app.config)
    ).coordination_id
    app.agent_tasks.create(
        GoalContract(goal="Owner-only task"),
        ScopeContext(repository_id=repository_id, session_id="session-query-owner"),
        task_id="query-owner",
        actor="distinct-owner",
        repo_root=root,
    )

    for term in (
        "query-match", "goal-needle", "criterion-needle", "phase-needle", "action-needle",
        "path-needle", "blocker-needle",
    ):
        result = client.list_tasks(query=term.upper(), limit=1, root=root)
        assert [task["task_id"] for task in result["tasks"]] == ["query-match"], term
    assert [task["task_id"] for task in client.list_tasks(query="DISTINCT-OWNER", limit=1, root=root)["tasks"]] == ["query-owner"]
    query = urlencode({"root": root, "query": "BLOCKER-NEEDLE", "limit": 1})
    assert [task["task_id"] for task in client.get(f"/api/agent-state/tasks?{query}")["tasks"]] == ["query-match"]
    assert {task["task_id"] for task in client.list_tasks(query="  ", limit=10, root=root)["tasks"]} == {
        "query-match", "query-other", "query-owner"
    }


def test_http_task_query_skips_stale_matches_before_page_limit(live_api) -> None:
    from local_ai_hub.agent_tasks import GoalContract
    from local_ai_hub.sqlite_support import connect_sqlite

    app, _client = live_api
    stale = app.agent_tasks.create(GoalContract(goal="page-needle stale"), ScopeContext(), task_id="stale-match")
    fresh = app.agent_tasks.create(GoalContract(goal="page-needle fresh"), ScopeContext(), task_id="fresh-match")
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


def test_opencode_task_claim_returns_task_and_session_scoped_attempt_fence(live_api, monkeypatch) -> None:
    from local_ai_hub.agent_identity import ScopeContext

    app, client = live_api
    root = str(Path(__file__).resolve().parents[1])
    session_id = "opencode-fence-session"
    now = [1_000.0]
    fencing = app.agent_tasks.fencing_store
    assert fencing is app.work_orchestrator.fencing_store
    fencing._clock = lambda: now[0]
    memory_context = {
        "schema_version": 2,
        "context": {
            "root": root, "coordination_id": "test-coordination", "task_id": "fenced-task",
            "session_id": session_id, "clone_id": "", "worktree_id": "", "branch": "",
        },
        "items": [], "warnings": [{"code": "memory_context_unavailable"}],
        "estimated_tokens": 0,
    }
    monkeypatch.setattr(app.agent_tasks, "_task_memory_context", lambda *_args, **_kwargs: memory_context)
    client.agent = "opencode-local"
    app.agent_tasks.create(
        GoalContract(goal="Fenced OpenCode task"),
        ScopeContext(repository_id=root, session_id=session_id, task_id="fenced-task"),
        task_id="fenced-task",
        actor="opencode-local",
        repo_root=root,
    )
    initial_state_data = app.agent_tasks.get("fenced-task").checkpoint.state_data
    assert initial_state_data["memory_context"] == memory_context
    initial_audit = initial_state_data.get("memory_audit")
    assert initial_audit and initial_audit["used_ids"] == [] and initial_audit["not_used_reason"]

    claimed = client.post("/api/agent-state/tasks", {
        "action": "claim",
        "task_id": "fenced-task",
        "root": root,
        "owner": "opencode-local",
        "session_id": session_id,
        "client_instance_id": "opencode-instance-1",
    })

    fence = claimed.get("attempt_fence")
    assert claimed.get("success") is True, claimed
    assert isinstance(fence, dict)
    assert fence.get("work_id") == "fenced-task"
    assert fence.get("scope_id", "").endswith(session_id)
    assert isinstance(fence.get("attempt_id"), str) and fence["attempt_id"]
    assert isinstance(fence.get("fencing_token"), int) and fence["fencing_token"] > 0
    current_task = client.post("/api/agent-state/tasks", {
        "action": "get", "task_id": "fenced-task", "root": root,
    })
    assert current_task.get("success") is True, current_task
    checkpoint_revision = current_task["task"]["checkpoint_revision"]

    competing = client.post("/api/agent-state/tasks", {
        "action": "claim", "task_id": "fenced-task", "root": root,
        "owner": "opencode-local", "session_id": session_id,
        "client_instance_id": "opencode-instance-2",
    })
    assert competing.get("success") is False
    assert competing.get("error_code") == "task_attempt_already_active"

    app.agent_tasks.create(
        GoalContract(goal="Second task in same session"),
        ScopeContext(repository_id=root, session_id=session_id, task_id="fenced-task-2"),
        task_id="fenced-task-2",
        actor="opencode-local",
        repo_root=root,
    )
    parallel = client.post("/api/agent-state/tasks", {
        "action": "claim", "task_id": "fenced-task-2", "root": root,
        "owner": "opencode-local", "session_id": session_id,
        "client_instance_id": "opencode-instance-2",
    })
    assert parallel.get("success") is True, parallel
    assert parallel["attempt_fence"]["work_id"] == "fenced-task-2"

    now[0] += 299
    renewed = client.post("/api/agent-state/tasks", {
        "action": "checkpoint", "task_id": "fenced-task", "root": root,
        "session_id": session_id, "attempt_fence": fence,
        "expected_revision": checkpoint_revision,
        "checkpoint": {"phase": "renewed", "next_action": "retain the live lease"},
    })
    assert renewed.get("success") is True, renewed
    renewed_fence = renewed.get("attempt_fence")
    assert isinstance(renewed_fence, dict)
    assert renewed_fence["expires_at"] > fence["expires_at"]
    checkpoint_revision = client.post("/api/agent-state/tasks", {
        "action": "get", "task_id": "fenced-task", "root": root,
    })["task"]["checkpoint_revision"]

    now[0] += 2
    resumed = client.post("/api/agent-state/tasks", {
        "action": "checkpoint", "task_id": "fenced-task", "root": root,
        "session_id": session_id, "attempt_fence": renewed_fence,
        "expected_revision": checkpoint_revision,
        "checkpoint": {"phase": "after-original-expiry", "next_action": "continue safely"},
    })
    assert resumed.get("success") is True, resumed
    checkpoint_revision = client.post("/api/agent-state/tasks", {
        "action": "get", "task_id": "fenced-task", "root": root,
    })["task"]["checkpoint_revision"]

    now[0] += 301
    successor = client.post("/api/agent-state/tasks", {
        "action": "claim", "task_id": "fenced-task", "root": root,
        "owner": "opencode-local", "session_id": session_id,
        "client_instance_id": "opencode-instance-2",
    })
    current_fence = successor.get("attempt_fence")
    assert successor.get("success") is True, successor
    assert current_fence["fencing_token"] > fence["fencing_token"]

    stale = client.post("/api/agent-state/tasks", {
        "action": "checkpoint", "task_id": "fenced-task", "root": root,
        "session_id": session_id, "attempt_fence": fence,
        "expected_revision": checkpoint_revision,
        "checkpoint": {"phase": "stale", "next_action": "must be rejected"},
    })
    assert stale.get("success") is False
    assert stale.get("error_code") == "task_fence_lost"
    assert stale.get("mutation_applied") is False
    assert app.agent_tasks.get("fenced-task").checkpoint.phase == "after-original-expiry"

    accepted = client.post("/api/agent-state/tasks", {
        "action": "checkpoint", "task_id": "fenced-task", "root": root,
        "session_id": session_id, "attempt_fence": current_fence,
        "expected_revision": checkpoint_revision,
        "checkpoint": {"phase": "current", "next_action": "accepted"},
    })
    assert accepted.get("success") is True, accepted
    assert app.agent_tasks.get("fenced-task").checkpoint.phase == "current"


def test_opencode_mcp_resume_round_trips_through_hub_with_session_fence(
    live_api, monkeypatch: pytest.MonkeyPatch,
) -> None:
    import asyncio
    import json
    from types import SimpleNamespace

    from mcp.server.lowlevel.server import request_ctx

    app, client = live_api
    root = str(Path(__file__).resolve().parents[1])
    session_id = "opencode-mcp-resume-session"
    task_id = "mcp-resume-fenced-task"
    criteria = ["resume only the exact session-bound task"]
    client.agent = "opencode-local"
    app.agent_tasks.create(
        GoalContract(goal="MCP fenced OpenCode resume", acceptance_criteria=tuple(criteria)),
        ScopeContext(repository_id=root, session_id=session_id, task_id=task_id),
        task_id=task_id,
        actor="opencode-local",
        repo_root=root,
    )
    current = app.agent_tasks.get(task_id)
    from local_ai_hub.agent_task_models import ConcurrentTaskUpdateError
    with pytest.raises(ConcurrentTaskUpdateError, match="owner or session binding"):
        app.agent_tasks.resume(
            task_id,
            actor="different-agent",
            idempotency_key="resume-mcp-session-wrong-owner",
            expected_binding={"goal": current.contract.goal, "session_id": session_id},
            expected_root=root,
            expected_criteria=criteria,
        )
    monkeypatch.setattr(mcp_server, "CLIENT", client)
    monkeypatch.setattr(mcp_server.FEATURES, "coord", True)
    monkeypatch.delitem(mcp_server._OPENCODE_TASK_ATTEMPT_FENCES, (session_id, task_id), raising=False)
    request_token = request_ctx.set(SimpleNamespace(meta={
        "ai.opencode/sessionID": session_id,
    }))
    try:
        claimed_raw = asyncio.run(mcp_server.mcp.call_tool("local_ai_coord", {
            "action": "task_claim", "root": root, "task_id": task_id,
            "owner": "opencode-local",
        }))
        missing_binding_raw = asyncio.run(mcp_server.mcp.call_tool("local_ai_coord", {
            "action": "task_resume", "root": root, "task_id": task_id,
        }))
        stale_root_raw = asyncio.run(mcp_server.mcp.call_tool("local_ai_coord", {
            "action": "task_resume", "root": root, "task_id": task_id,
            "expected_binding": {"goal": current.contract.goal, "session_id": session_id},
            "expected_root": str(Path(root).parent),
            "expected_criteria": criteria,
            "idempotency_key": "resume-mcp-session-stale-root",
        }))
        resumed_raw = asyncio.run(mcp_server.mcp.call_tool("local_ai_coord", {
            "action": "task_resume", "root": root, "task_id": task_id,
            "expected_binding": {"goal": current.contract.goal, "session_id": session_id},
            "expected_root": root,
            "expected_criteria": list(current.contract.acceptance_criteria),
            "idempotency_key": "resume-mcp-session-1",
        }))
    finally:
        request_ctx.reset(request_token)

    def decode_tool_result(raw):
        content = raw[0][0] if isinstance(raw, tuple) else raw[0]
        return json.loads(content.text)

    claimed = decode_tool_result(claimed_raw)
    missing_binding = decode_tool_result(missing_binding_raw)
    stale_root = decode_tool_result(stale_root_raw)
    resumed = decode_tool_result(resumed_raw)

    assert claimed.get("success") is True, claimed
    assert missing_binding.get("success") is False, missing_binding
    assert missing_binding.get("status_code") == 409, missing_binding
    assert missing_binding.get("error_code") == "task_binding_required", missing_binding
    assert stale_root.get("success") is False, stale_root
    assert stale_root.get("error") == "task root binding does not match", stale_root.get("error")
    assert stale_root.get("status_code") == 409, stale_root.get("status_code")
    assert resumed.get("success") is True, resumed
    assert resumed["task"]["status"] == "active"
    assert app.agent_tasks.get(task_id).status.value == "active"


def test_http_task_resume_reports_persisted_update_when_plan_sync_fails(live_api, monkeypatch):
    from local_ai_hub.agent_identity import ScopeContext

    app, client = live_api
    root = str(Path(__file__).resolve().parents[1])
    task_id = "resume-plan-sync-failure"
    app.agent_tasks.create(
        GoalContract(goal="Resume task with plan sync failure"),
        ScopeContext(repository_id=root, task_id=task_id),
        task_id=task_id,
        repo_root=root,
    )
    before = app.agent_tasks.get(task_id)

    def fail_plan_sync(_task):
        raise RuntimeError("injected plan projection failure")

    monkeypatch.setattr(app.agent_tasks, "_sync_project_plan_checkpoint", fail_plan_sync)
    result = client.post("/api/agent-state/tasks", {
        "action": "resume", "root": root, "task_id": task_id,
    })

    assert result.get("error_code") == "task_plan_checkpoint_sync_failed", result
    assert result.get("task_id") == task_id, result
    assert result.get("terminal") is True, result
    assert result.get("mutation_applied") is True, result
    assert result.get("retryable") is False, result
    assert result.get("plan_sync_pending") is True, result
    assert result.get("reconciliation_required") is True, result
    assert app.agent_tasks.get(task_id).updated_at > before.updated_at


def test_http_task_query_rejects_non_string_payload(live_api) -> None:
    _app, client = live_api

    result = client.post("/api/agent-state/tasks", {
        "action": "list", "query": ["needle"], "root": str(Path(__file__).resolve().parents[1]),
    })

    assert result["success"] is False
    assert result["terminal"] is True
    assert result["retryable"] is False
    assert "query" in result["error"].lower()


def test_http_task_query_surfaces_scan_truncation(live_api, monkeypatch: pytest.MonkeyPatch) -> None:
    app, client = live_api
    monkeypatch.setattr(
        app.agent_tasks,
        "list_tasks",
        lambda **_kwargs: TaskPage(query_truncated=True),
    )

    result = client.list_tasks(query="needle", root=str(Path(__file__).resolve().parents[1]))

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
