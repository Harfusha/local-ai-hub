from __future__ import annotations

from contextlib import closing
from pathlib import Path
import threading
import uuid

import pytest

import local_ai_hub.agent_tasks as agent_tasks
from local_ai_hub.agent_events import AgentStateStore
from local_ai_hub.agent_identity import ScopeContext
from local_ai_hub.agent_tasks import (
    ConcurrentTaskUpdateError, GoalContract, TaskCheckpoint, TaskPage, TaskStore,
)
from local_ai_hub.client import HubClient
from local_ai_hub import mcp_server
from local_ai_hub.project_identity import project_scope_id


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

    def post(path: str, payload: dict[str, object], **kwargs) -> dict[str, object]:
        assert kwargs == {"timeout": 15.0}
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
    config.write_text(
        f'[local_ai_hub]\nconfig_schema_version = 1\n\n[server]\nbind = "127.0.0.1"\nport = {server.server_address[1]}\n'
        f'state_dir = "{(tmp_path / "state").as_posix()}"\n'
        "\n[agent_state]\nenabled = true\n"
        "\n[code_intelligence]\nenabled = false\n"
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


def _activate_stop_task(app, client, root, task_id, session_id, *, opt_in=True):
    contract = _contract(task_id, "Run a scoped test")
    if opt_in:
        contract.slo_profile["verified_execution"]["host_continuation"] = True
    task = app.agent_tasks.create(
        contract, ScopeContext(repository_id=project_scope_id(root), task_id=task_id, session_id=session_id),
        task_id=task_id, actor=client.agent, root=root,
    )
    if not task.is_active():
        task = app.agent_tasks.transition(
            task_id, agent_tasks.TaskStatus.ACTIVE, actor=client.agent,
            reason="Start the isolated Stop contract", idempotency_key=f"{task_id}-start",
            expected_binding={"goal": task_id, "session_id": session_id},
            expected_root=root, expected_criteria=contract.acceptance_criteria,
        )
    return task


def test_http_host_stop_filters_exact_session_before_limit_and_requires_unique_match(live_api, tmp_path):
    from urllib.error import HTTPError
    from urllib.parse import urlencode
    from urllib.request import urlopen

    app, client = live_api
    root = str(tmp_path / "project")
    _activate_stop_task(app, client, root, "bound-task", "current-session")
    _activate_stop_task(app, client, root, "unrelated-1", "other-session")
    _activate_stop_task(app, client, root, "unrelated-2", "other-session")
    _activate_stop_task(app, client, root, "not-opted-in", "opt-out-session", opt_in=False)

    def request(session):
        query = urlencode({"root": root, "stop_session_id": session})
        return client.get(f"/api/agent-state/tasks?{query}")

    decision = request("current-session")
    assert decision.get("success") is True
    assert decision.get("continuation") == "remaining_work"
    assert "tasks" not in decision and "completion" not in decision
    assert request("unbound-session")["continuation"] is None
    assert request("opt-out-session")["continuation"] is None
    assert request("")["status_code"] == 400
    unauthorized_root = tmp_path / "outside-policy"
    unauthorized_root.mkdir()
    query = urlencode({"root": str(unauthorized_root), "stop_session_id": "current-session"})
    with pytest.raises(HTTPError) as forbidden:
        urlopen(f"{client.base_url}/api/agent-state/tasks?{query}", timeout=5)
    with forbidden.value as response:
        assert response.code == 403
    _activate_stop_task(app, client, root, "second-bound-task", "current-session")
    assert request("current-session")["continuation"] is None


def test_http_host_stop_rejects_task_cancelled_after_completion_evaluation(live_api, monkeypatch, tmp_path):
    from urllib.parse import urlencode
    from local_ai_hub import verification_rules

    app, client = live_api
    root = str(tmp_path / "project")
    task = _activate_stop_task(app, client, root, "cancel-during-stop", "race-session")
    original = verification_rules.evaluate_project_completion

    def evaluate_then_cancel(verifier, settings_or_task_id, **kwargs):
        result = original(verifier, settings_or_task_id, **kwargs)
        if not isinstance(settings_or_task_id, str):
            return result
        assert result.to_dict()["execution"]["next_obligation"] is not None
        cancelled = app.agent_tasks.transition(
            settings_or_task_id, agent_tasks.TaskStatus.CANCELLED, actor=client.agent,
            reason="Cancel after evaluation and before the Stop decision",
            idempotency_key="cancel-during-stop-after-evaluation",
            expected_binding={"goal": task.contract.goal, "session_id": "race-session"},
            expected_root=root, expected_criteria=task.contract.acceptance_criteria,
        )
        assert cancelled.status is agent_tasks.TaskStatus.CANCELLED
        return result

    monkeypatch.setattr(verification_rules, "evaluate_project_completion", evaluate_then_cancel)
    query = urlencode({"root": root, "stop_session_id": "race-session"})
    decision = client.get(f"/api/agent-state/tasks?{query}")
    assert decision.get("success") is True, decision
    assert app.agent_tasks.get(task.task_id).status is agent_tasks.TaskStatus.CANCELLED, decision
    assert decision["continuation"] is None


def test_http_task_query_searches_contract_checkpoint_and_owner_before_limit(live_api, tmp_path: Path) -> None:
    from local_ai_hub.agent_identity import ScopeContext
    from urllib.parse import urlencode

    app, client = live_api
    root = str(tmp_path / "project")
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
        _contract("goal-needle", "criterion-needle").to_dict(), task_id="query-match", root=root
    )
    assert created["success"], created
    checkpointed = client.post("/api/agent-state/tasks", {
        "action": "checkpoint",
        "task_id": "query-match",
        "root": root,
        "checkpoint": {
            "phase": "phase-needle",
            "next_action": "action-needle",
            "affected_paths": ["path-needle"],
            "blockers": ["blocker-needle"],
        },
    })
    assert checkpointed["success"], checkpointed
    assert client.create_task(
        _contract("Newest unrelated task", "Task remains searchable").to_dict(),
        task_id="query-other", root=root,
    )["success"]
    owner_task_id = f"query-owner-{uuid.uuid4().hex}"
    app.agent_tasks.create(
        _contract("Owner-only task", "Owner identity stays scoped"),
        ScopeContext(session_id="session-query-owner"),
        task_id=owner_task_id,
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


def test_http_task_history_skips_projection_refresh_and_current_snapshot(
    live_api, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from urllib.parse import urlencode

    app, client = live_api
    root = str(tmp_path / "project")
    created = client.create_task(
        _contract("Keep recorded task history").to_dict(), task_id="history-task", root=root
    )
    assert created["success"], created

    calls = []
    original_list_tasks = app.agent_tasks.list_tasks

    def capture_list_tasks(**kwargs):
        calls.append(kwargs.copy())
        return original_list_tasks(**kwargs)

    monkeypatch.setattr(app.agent_tasks, "list_tasks", capture_list_tasks)

    query = urlencode({"root": root, "history": "true"})
    result = client.get(f"/api/agent-state/tasks?{query}")

    assert result.get("success") is True, result
    assert [task["task_id"] for task in result["tasks"]] == ["history-task"]
    assert len(calls) == 1
    assert calls[0]["repo_root"] == root
    assert calls[0]["refresh_projection"] is False
    assert calls[0]["require_current_snapshot"] is False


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


def test_opencode_task_claim_returns_task_and_session_scoped_attempt_fence(live_api, monkeypatch) -> None:
    from local_ai_hub.agent_identity import ScopeContext

    app, client = live_api
    root = str(app.config["security"]["allowed_roots"][0])
    session_id = "opencode-fence-session"
    now = [1_000.0]
    fencing = app.agent_tasks.fencing_store
    assert fencing is app.work_orchestrator.fencing_store
    fencing._clock = lambda: now[0]
    memory_context = {
        "schema_version": 2,
        "context": {
            "root": root, "coordination_id": project_scope_id(root), "task_id": "fenced-task",
            "session_id": session_id, "clone_id": "", "worktree_id": "", "branch": "",
        },
        "items": [], "warnings": [{"code": "memory_context_unavailable"}],
        "estimated_tokens": 0,
    }
    monkeypatch.setattr(app.agent_tasks, "_task_memory_context", lambda *_args, **_kwargs: memory_context)
    client.agent = "opencode-local"
    app.agent_tasks.create(
        _contract("Fenced OpenCode task"),
        ScopeContext(repository_id=project_scope_id(root), session_id=session_id, task_id="fenced-task"),
        task_id="fenced-task",
        actor="opencode-local",
        repo_root=root,
    )
    initial_state_data = app.agent_tasks.get("fenced-task").checkpoint.state_data
    assert initial_state_data["memory_context"] == memory_context
    initial_audit = initial_state_data.get("memory_audit")
    assert initial_audit is None
    assert initial_state_data["memory_audit_pending"] is True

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
    binding = {
        "expected_binding": {"goal": "Fenced OpenCode task", "session_id": session_id},
        "expected_root": root,
        "expected_criteria": ["query"],
    }

    competing = client.post("/api/agent-state/tasks", {
        "action": "claim", "task_id": "fenced-task", "root": root,
        "owner": "opencode-local", "session_id": session_id,
        "client_instance_id": "opencode-instance-2",
    })
    assert competing.get("success") is False
    assert competing.get("error_code") == "task_attempt_already_active"

    app.agent_tasks.create(
        _contract("Second task in same session"),
        ScopeContext(repository_id=project_scope_id(root), session_id=session_id, task_id="fenced-task-2"),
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
        **binding, "idempotency_key": "fence-renewed",
        "checkpoint": {
            "phase": "renewed", "next_action": "retain the live lease",
            "state_data": {"memory_audit": {
                "used_ids": [], "not_used_reason": "The memory snapshot is unavailable in this fixture.",
            }},
        },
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
        **binding, "idempotency_key": "fence-after-original-expiry",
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
        **binding, "idempotency_key": "fence-stale",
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
        **binding, "idempotency_key": "fence-current",
    })
    assert accepted.get("success") is True, accepted
    assert app.agent_tasks.get("fenced-task").checkpoint.phase == "current"


@pytest.mark.parametrize("expiry", [None, True, "101", float("nan"), float("inf"), 10**400, 99, 100, 101])
def test_opencode_cached_fence_expiry(monkeypatch, expiry):
    from types import SimpleNamespace
    from local_ai_hub import mcp_tools_coord

    key = ("session", "task")
    cache = {key: {"expires_at": expiry}, ("other", "task"): {"expires_at": 200}}
    monkeypatch.setattr(mcp_server, "_OPENCODE_TASK_ATTEMPT_FENCES", cache)
    monkeypatch.setattr(mcp_tools_coord, "time", SimpleNamespace(time=lambda: 100))

    live = mcp_tools_coord._has_live_opencode_task_fence(mcp_server, *key)
    assert live is (expiry == 101)
    assert (key in cache) is live
    assert ("other", "task") in cache


def test_opencode_mcp_reclaims_expired_cached_attempt_fence(
    live_api, monkeypatch: pytest.MonkeyPatch,
) -> None:
    import asyncio
    import json
    import time
    from types import SimpleNamespace

    from mcp.server.lowlevel.server import request_ctx
    import local_ai_hub.mcp_tools_coord as coord_tools

    app, client = live_api
    root = str(app.config["security"]["allowed_roots"][0])
    session_id = "opencode-reclaim-expired-session"
    task_id = "opencode-reclaim-expired-task"
    client.agent = "opencode-local"
    now = [time.time()]
    app.agent_tasks.fencing_store._clock = lambda: now[0]
    monkeypatch.setattr(coord_tools, "time", SimpleNamespace(time=lambda: now[0]))
    app.agent_tasks.create(
        _contract("Recover an expired OpenCode task claim"),
        ScopeContext(repository_id=project_scope_id(root), session_id=session_id, task_id=task_id),
        task_id=task_id,
        actor="opencode-local",
        repo_root=root,
    )
    monkeypatch.setattr(mcp_server, "CLIENT", client)
    monkeypatch.setattr(mcp_server.FEATURES, "coord", True)
    monkeypatch.setattr(mcp_server, "_OPENCODE_TASK_ATTEMPT_FENCES", {})
    request_token = request_ctx.set(SimpleNamespace(meta={
        "ai.opencode/sessionID": session_id,
    }))

    def call(arguments):
        raw = asyncio.run(mcp_server.mcp.call_tool("local_ai_coord", arguments))
        content = raw[0][0] if isinstance(raw, tuple) else raw[0]
        return json.loads(content.text)

    try:
        first = call({"action": "task_claim", "root": root, "task_id": task_id, "owner": "opencode-local"})
        old_fence = mcp_server._OPENCODE_TASK_ATTEMPT_FENCES[(session_id, task_id)]
        assert first.get("success") is True, first
        live_repeat = call({"action": "task_claim", "root": root, "task_id": task_id, "owner": "opencode-local"})
        live_fence = mcp_server._OPENCODE_TASK_ATTEMPT_FENCES[(session_id, task_id)]
        assert live_repeat.get("success") is True, live_repeat
        assert live_fence["attempt_id"] == old_fence["attempt_id"]

        now[0] += 301
        recovered = call({"action": "task_claim", "root": root, "task_id": task_id, "owner": "opencode-local"})
        new_fence = mcp_server._OPENCODE_TASK_ATTEMPT_FENCES[(session_id, task_id)]
        assert recovered.get("success") is True, recovered
        assert new_fence["fencing_token"] > old_fence["fencing_token"]
        assert new_fence["attempt_id"] != old_fence["attempt_id"]

        current = call({"action": "task_get", "root": root, "task_id": task_id})
        task = current.get("task", {})
        assert current.get("success") is True, current
        now[0] += 1
        checkpointed = call({
            "action": "task_checkpoint",
            "root": root,
            "task_id": task_id,
            "expected_revision": task["checkpoint_revision"],
            "expected_binding_revision": task["binding_revision"],
            "idempotency_key": "expired-opencode-fence-recovered",
            "checkpoint": {
                "phase": "execution",
                "next_action": "continue with refreshed fence",
                "affected_paths": [],
                "evidence_ids": [],
                "blockers": [],
                "state_data": {},
            },
        })
        assert checkpointed.get("success") is True, checkpointed
        assert checkpointed["task"]["checkpoint"]["phase"] == "execution"
        persisted = app.agent_tasks.get(task_id)
        assert persisted.checkpoint.phase == "execution"
    finally:
        request_ctx.reset(request_token)


def test_opencode_mcp_resume_round_trips_through_hub_with_session_fence(
    live_api, monkeypatch: pytest.MonkeyPatch,
) -> None:
    import asyncio
    import json
    from types import SimpleNamespace

    from mcp.server.lowlevel.server import request_ctx

    app, client = live_api
    root = str(app.config["security"]["allowed_roots"][0])
    session_id = "opencode-mcp-resume-session"
    task_id = "mcp-resume-fenced-task"
    criteria = ["resume only the exact session-bound task"]
    client.agent = "opencode-local"
    app.agent_tasks.create(
        _contract("MCP fenced OpenCode resume", criteria[0]),
        ScopeContext(repository_id=project_scope_id(root), session_id=session_id, task_id=task_id),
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
        replay_raw = asyncio.run(mcp_server.mcp.call_tool("local_ai_coord", {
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
    replayed = decode_tool_result(replay_raw)

    assert replayed.get("success") is True, replayed
    assert replayed["task"]["status"] == "active"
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
    root = str(app.config["security"]["allowed_roots"][0])
    task_id = "resume-plan-sync-failure"
    app.agent_tasks.create(
        _contract("Resume task with plan sync failure"),
        ScopeContext(repository_id=project_scope_id(root), task_id=task_id),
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


def test_http_task_query_rejects_non_string_payload(live_api, tmp_path: Path) -> None:
    _app, client = live_api

    result = client.post("/api/agent-state/tasks", {
        "action": "list", "query": ["needle"], "root": str(tmp_path / "project"),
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

    result = client.list_tasks(query="needle", root=str(tmp_path / "project"))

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
    assert store.count_summary() == (
        store.count(),
        store.count(TaskStatus.ACTIVE),
    )
