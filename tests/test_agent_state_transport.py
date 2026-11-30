from __future__ import annotations

from pathlib import Path
import gc
import time
import pytest

from local_ai_hub.app import LocalAIApp
from local_ai_hub.client import HubClient
from local_ai_hub.agent_identity import AgentScope, ScopeContext
from local_ai_hub.agent_memory import MemoryRecord
from local_ai_hub.agent_tasks import GoalContract, TaskStatus


<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
def _init_git_project(root: Path, project_id: str) -> None:
    import subprocess
    from local_ai_hub.repo_agent_state import ensure_agent_os_layout
    from local_ai_hub.repo_knowledge import RepoKnowledgeStore

    control = root / ".local-ai-hub"
    control.mkdir()
    (control / ".gitignore").write_text("local/\n", encoding="utf-8")
    (root / ".gitignore").write_text("state/\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(root), "init", "--quiet"], check=True, timeout=15)
<<<<<<< HEAD
<<<<<<< HEAD
=======
def _transport_contract(goal: str) -> GoalContract:
    return GoalContract(
        goal=goal, acceptance_criteria=("transport remains scoped",),
        slo_profile={"verified_execution": {"version": 1, "units": {
            "transport remains scoped": {"evidence_type": "test"},
        }}},
    )
>>>>>>> origin/feat/verified-execution-engine
=======
=======
>>>>>>> codex/pr9-v4-clean-publish
def _init_git_project(root: Path, project_id: str) -> None:
    import subprocess
    from local_ai_hub.repo_agent_state import ensure_agent_os_layout
    from local_ai_hub.repo_knowledge import RepoKnowledgeStore

    control = root / ".local-ai-hub"
    control.mkdir()
    (control / ".gitignore").write_text("local/\n", encoding="utf-8")
<<<<<<< HEAD
    (root / ".gitignore").write_text("state/\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(root), "init", "--quiet"], check=True, timeout=15)
    (root / "README.md").write_text("test repository\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(root), "add", "README.md", ".gitignore"], check=True, timeout=15)
=======
    subprocess.run(["git", "-C", str(root), "init", "--quiet"], check=True, timeout=15)
    (root / "README.md").write_text("test repository\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(root), "add", "README.md"], check=True, timeout=15)
>>>>>>> codex/pr9-v4-clean-publish
=======
    (root / "README.md").write_text("test repository\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(root), "add", "README.md", ".gitignore"], check=True, timeout=15)
>>>>>>> codex/pr9-v4-completion
=======
    (root / "README.md").write_text("test repository\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(root), "add", "README.md", ".gitignore"], check=True, timeout=15)
>>>>>>> codex/pr9-v4-final-publish-20261130
    subprocess.run(["git", "-C", str(root), "-c", "user.name=Fixture", "-c",
                    "user.email=fixture@example.invalid", "commit", "--quiet", "-m", "initialize"],
                   check=True, timeout=15)
    ensure_agent_os_layout(root)
    RepoKnowledgeStore(root).bootstrap(
        project_id, mode="shared", owner="transport-test",
        idempotency_key=f"bootstrap-{project_id}", authorize_write=lambda: True,
    )
    subprocess.run(["git", "-C", str(root), "add", ".local-ai-hub"], check=True, timeout=15)
    subprocess.run(["git", "-C", str(root), "-c", "user.name=Fixture", "-c",
                    "user.email=fixture@example.invalid", "commit", "--quiet", "-m", "bootstrap project"],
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


@pytest.fixture
def running_app_client(tmp_path: Path):
    # Setup app with agent_state enabled and start it
    cfg_path = tmp_path / "config.toml"
    cfg_path.write_text(f"""
[local_ai_hub]
config_schema_version = 1

[server]
bind = "127.0.0.1"
port = 11489
state_dir = "{tmp_path.as_posix()}/state"

[agent_state]
enabled = true
""", encoding="utf-8")

    app = LocalAIApp(str(cfg_path))
    client = HubClient(config_path=str(cfg_path), auto_start=False)

    # Pre-populate a task
    _init_git_project(tmp_path, "2a5b3665-75c1-4c2d-b5de-7ee837263b91")
    from local_ai_hub.project_config import resolve_project_context
    from local_ai_hub.state_paths import configured_state_dir
    repository_id = resolve_project_context(tmp_path, configured_state_dir(app.config)).coordination_id
    app.agent_tasks.create(
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
        GoalContract(
            goal="Test Task", acceptance_criteria=("transport request succeeds",),
            slo_profile={"verified_execution": {"version": 1, "units": {
                "transport request succeeds": {"evidence_type": "test"},
            }}},
        ),
=======
        GoalContract(goal="Test Task", acceptance_criteria=("Task persists to its canonical project",)),
>>>>>>> codex/pr9-v4-snapshot
=======
        GoalContract(goal="Test Task", acceptance_criteria=("Task persists to its canonical project",)),
>>>>>>> codex/pr9-v4-clean-publish
=======
        GoalContract(goal="Test Task", acceptance_criteria=("Task persists to its canonical project",)),
>>>>>>> codex/pr9-v4-completion
=======
        GoalContract(goal="Test Task", acceptance_criteria=("Task persists to its canonical project",)),
>>>>>>> codex/pr9-v4-final-publish-20261130
        ScopeContext(task_id="task-1", repository_id=repository_id),
        task_id="task-1",
        repo_root=str(tmp_path),
    )
    # Save a memo
    app.memory.put(
        str(tmp_path), "known", "memo_value", ttl_seconds=3600,
        metadata={"source": "test"},
    )

    # We mock or run directly via app or client
    # For transport test without network server, we can mock client request/get/post through app handlers or test client directly
    client._app_direct = app
    try:
        yield client, app
    finally:
        client.close()
        app.close()


def test_http_coord_pubsub_poll_honors_sequence_cursor(tmp_path: Path, monkeypatch):
    import json
    import threading
    import urllib.request

    from local_ai_hub import http_server
    from local_ai_hub.agent_events import SwarmPubSub

    config_path = tmp_path / "config.toml"
    config_path.write_text(
        f'[local_ai_hub]\nconfig_schema_version = 1\n\n[server]\nbind = "127.0.0.1"\nport = 11489\nstate_dir = "{(tmp_path / "state").as_posix()}"\n'
        "\n[agent_state]\nenabled = true\n",
        encoding="utf-8",
    )
    app = LocalAIApp(str(config_path))
    monkeypatch.setattr(SwarmPubSub, "_instance", None)
    app.services.pubsub_publish("cursor-test", {"n": 1})
    app.services.pubsub_publish("cursor-test", {"n": 2})

    previous_app = http_server.APP
    http_server.APP = app
    server = http_server.LocalAIHTTPServer(("127.0.0.1", 0), http_server.Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        payload = json.dumps({"topic": "cursor-test", "after_seq": 1}).encode("utf-8")
        request = urllib.request.Request(
            f"http://127.0.0.1:{server.server_address[1]}/api/coord/pubsub_poll",
            data=payload,
            headers={"Content-Type": "application/json", "Connection": "close"},
            method="POST",
        )
        with urllib.request.urlopen(request) as response:
            result = json.loads(response.read().decode("utf-8"))
    finally:
        server.shutdown()
        thread.join(timeout=5)
        server.server_close()
        http_server.APP = previous_app
        app.close()

    assert [item["sequence"] for item in result["messages"]] == [2]
    assert result["after_seq"] == 1


def test_coord_task_checkpoint_and_safe_memory_find_use_agent_state(running_app_client):
    client, app = running_app_client
    # Directly test client coord dispatch logic
    # Set up client mock to dispatch to app methods directly
    def mock_post(path, payload, **kwargs):
        if path == "/api/agent-state/tasks":
            act = payload.get("action")
            if act == "checkpoint":
                from local_ai_hub.agent_tasks import TaskCheckpoint
                chk = TaskCheckpoint.from_dict(payload.get("checkpoint", {}))
                t = app.agent_tasks.checkpoint(payload.get("task_id"), chk)
                return {"success": True, "task": t.to_dict()}
        if path == "/api/agent-state/memory":
            assert payload.get("action") == "find"
            return {"success": True, "records": []}
        return {"success": False}

    client.post = mock_post
    response = client.coord(action="task_checkpoint", task_id="task-1", checkpoint={"next_action": "test"})
    assert response["success"] is True
    assert response["task"]["checkpoint"]["next_action"] == "test"

    memory_res = client.coord(action="memory_find", query="known")
    assert memory_res["success"] is True


def test_sdk_task_checkpoint_omits_unsupplied_response_budget(running_app_client):
    client, app = running_app_client
    sent = {}

    def capture(path, payload, **kwargs):
        sent.update(path=path, payload=payload)
        return {"success": True}

    client.post = capture
    result = client.coord(action="task_checkpoint", task_id="task-1", checkpoint={"phase": "edit"})
    assert result["success"] is True
    assert sent["path"] == "/api/agent-state/tasks"
    assert "response_budget_tokens" not in sent["payload"]


def test_agent_state_response_never_returns_raw_prompt_or_absolute_path(running_app_client):
    client, app = running_app_client
    def mock_get(path, **kwargs):
        if "detail=agent_state" in path:
            return {
                "success": True,
                "enabled": app.agent_state.enabled,
                "active_tasks": [t.task_id for t in app.agent_tasks.list_tasks(status=TaskStatus.ACTIVE).tasks],
                "tasks_count": len(app.agent_tasks.list_tasks().tasks),
                "status": "healthy",
            }
        return {"success": False}

    client.get = mock_get
    response = client.status(detail="agent_state")
    assert "prompt" not in repr(response).lower()
    assert "C:\\" not in repr(response)
    assert "/Users" not in repr(response)
    assert response["success"] is True


def test_mcp_actions_dispatch_and_compact(monkeypatch, tmp_path, mcp_diagnostics_enabled):
    import local_ai_hub.mcp_server as mcp_mod

    calls = []
    monkeypatch.setattr(mcp_mod.FEATURES, "status", True)
    monkeypatch.setattr(mcp_mod.FEATURES, "agent_os", True)
    monkeypatch.setattr(mcp_mod.FEATURES, "repo", True)
    monkeypatch.setattr(mcp_mod.FEATURES, "coord", True)

    class DummyClient:
        def post(self, path, payload, **kwargs):
            calls.append(("POST", path, payload))
            if path == "/api/agent-state/context":
                return {"success": True, "complete": True,
                        "task_context": {"success": True, "complete": True, "text": "fixture task context"}}
            return {"success": True, "path": path, "payload": payload}

        def get(self, path, **kwargs):
            calls.append(("GET", path))
            return {"success": True, "hub_online": True, "path": path}

        def coord(self, action, **kwargs):
            calls.append(("COORD", action, kwargs))
            return {"success": True, "action": action, "kwargs": kwargs}

        def status(self, detail="brief", **kwargs):
            calls.append(("STATUS", detail))
            return {"success": True, "detail": detail, "enabled": True, "status": "ok",
                    "active_tasks": [], "tasks_count": 0, "incidents_count": 0, "candidates_count": 0}

    monkeypatch.setattr(mcp_mod, "CLIENT", DummyClient())

    # Compact readiness uses the lightweight transport.
    st_res = mcp_mod.local_ai_status(detail="brief")
    assert st_res["success"] is True, st_res.get("error")
    assert ("GET", "/api/live/status?light=1") in calls
    assert not any(call[0] == "STATUS" for call in calls)

    # local_ai_coord actions
    c_res1 = mcp_mod.local_ai_coord(
        action="task_create", task_id="t1",
        contract={"goal": "g", "acceptance_criteria": ["task creation is valid"]},
    )
    assert c_res1["success"] is True
    c_res_contract = mcp_mod.local_ai_coord(
        action="task_create",
        task_id="t-goal-fallback",
        contract={"goal": "canonical task goal", "acceptance_criteria": ["criterion"]},
    )
    assert c_res_contract["success"] is True
    contract_payload = next(
        call[2] for call in calls
        if call[0] == "COORD" and call[1] == "task_create" and call[2].get("task_id") == "t-goal-fallback"
    )
    assert contract_payload["contract"] == {"goal": "canonical task goal", "acceptance_criteria": ["criterion"]}
    assert "task" not in contract_payload

    c_res2 = mcp_mod.local_ai_coord(
        action="memory_record",
        root=str(tmp_path), scope="task", task_id="t1",
        key="k",
        value="v",
        ttl_seconds=3600,
    )
    assert c_res2["success"] is True
    memory_payload = next(
        call[2] for call in calls
        if call[0] == "COORD" and call[1] == "memory_record"
    )
    assert memory_payload["root"] == str(tmp_path)
    assert memory_payload["scope"] == "task"
    assert memory_payload["key"] == "k"

    rejected_project_memory = mcp_mod.local_ai_coord(
        action="memory_record", root=str(tmp_path), scope="repository",
        key="project-fact", value="must use Git publication",
    )
    assert rejected_project_memory["success"] is False
    assert rejected_project_memory["error"] == (
        "repository memory must be published through /api/repo/knowledge/manage"
    )
    from local_ai_hub.operation_contracts import operation_parameters_schema
    memory_record_rule = next(
        rule for rule in operation_parameters_schema("local_ai_coord", mcp_mod.FEATURES)["allOf"]
        if rule.get("if", {}).get("properties", {}).get("action", {}).get("const") == "memory_record"
    )
    assert "repository" not in memory_record_rule["then"]["properties"]["scope"]["enum"]
    assert memory_payload["value"] == "v"
    assert memory_payload["ttl_seconds"] == 3600

    assert "memory_reap" not in mcp_mod.FEATURES.supported_coord_actions()

    c_res2_default = mcp_mod.local_ai_coord(
        action="memory_record",
        root=str(tmp_path), scope="task", task_id="t1",
        key="no-expiry-by-default",
        value="v",
    )
    assert c_res2_default["success"] is True
    default_memory_payload = next(
        call[2] for call in calls
        if call[0] == "COORD"
        and call[1] == "memory_record"
        and call[2]["key"] == "no-expiry-by-default"
    )
    assert "ttl_seconds" not in default_memory_payload

    c_res2_get = mcp_mod.local_ai_coord(
        action="memory_get",
        record_id="mem-task-1",
        scope="task",
        scope_id="task-1",
        task_id="task-1",
        root=str(tmp_path), clone_id="clone-1",
        worktree_id="worktree-1",
        branch="branch-1",
    )
    assert c_res2_get["success"] is True
    memory_get_payload = next(
        call[2] for call in calls
        if call[0] == "COORD" and call[1] == "memory_get"
    )
    assert {key: memory_get_payload[key] for key in (
        "record_id", "scope", "scope_id", "task_id",
        "clone_id", "worktree_id", "branch",
    )} == {
        "record_id": "mem-task-1",
        "scope": "task",
        "scope_id": "task-1",
        "task_id": "task-1",
        "clone_id": "clone-1",
        "worktree_id": "worktree-1",
        "branch": "branch-1",
    }
    assert "repository_id" not in memory_get_payload

    c_res3 = mcp_mod.local_ai_coord(
        action="incident_decision", root=str(tmp_path), fingerprint={"error_class": "e", "operation_class": "test", "signature_hash": "fixture"},
    )
    assert c_res3["success"] is True

    c_res4 = mcp_mod.local_ai_coord(
        action="context_compile",
        task_id="t1",
        root=str(tmp_path), clone_id="clone-1",
        worktree_id="worktree-1",
        branch="branch-1",
        repository_id="repository-1",
        session_id="session-1",
        repository_revision="revision-1",
        include_diagnostics=True,
    )
    assert c_res4["success"] is True
    coord_context_payload = next(
        call[2] for call in calls
        if call[0] == "POST" and call[1] == "/api/agent-state/context" and call[2].get("task_id") == "t1"
    )
    assert coord_context_payload["include_diagnostics"] is True
    assert {key: coord_context_payload[key] for key in (
        "clone_id", "worktree_id", "branch", "repository_id", "session_id", "repository_revision"
    )} == {
        "clone_id": "clone-1",
        "worktree_id": "worktree-1",
        "branch": "branch-1",
        "repository_id": "repository-1",
        "session_id": "session-1",
        "repository_revision": "revision-1",
    }

    # Task context and verification belong to the coordinator.
    r_res1 = mcp_mod.local_ai_coord(
        action="context_compile",
        task_id="t2",
        root=str(tmp_path), clone_id="clone-2",
        worktree_id="worktree-2",
        branch="branch-2",
        repository_id="repository-2",
        session_id="session-2",
        repository_revision="revision-2",
        include_diagnostics=True,
    )
    assert r_res1["success"] is True, r_res1
    assert any(c[0] == "POST" and c[1] == "/api/agent-state/context" for c in calls)
    repo_context_payload = next(
        call[2] for call in calls
        if call[0] == "POST" and call[1] == "/api/agent-state/context" and call[2].get("task_id") == "t2"
    )
    assert repo_context_payload["include_diagnostics"] is True
    assert {key: repo_context_payload[key] for key in (
        "clone_id", "worktree_id", "branch", "repository_id", "session_id", "repository_revision"
    )} == {
        "clone_id": "clone-2",
        "worktree_id": "worktree-2",
        "branch": "branch-2",
        "repository_id": "repository-2",
        "session_id": "session-2",
        "repository_revision": "revision-2",
    }

    r_res2 = mcp_mod.local_ai_coord(
        action="verify_receipt",
        root=str(tmp_path), receipt={"task_id": "t1", "criterion": "c1", "passed": False},
    )
    assert r_res2["success"] is True, r_res2.get("error")
    assert any(c[0] == "POST" and c[1] == "/api/agent-state/verification" for c in calls)

    r_res3 = mcp_mod.local_ai_coord(action="verify_completion", root=str(tmp_path), task_id="t1")
    assert r_res3["success"] is True

    # local_ai_task actions
    t_res1 = mcp_mod.local_ai_task(action="candidate_create", candidate_data={"name": "improve_eval"})
    assert t_res1["success"] is True, t_res1.get("error")
    assert any(c[0] == "POST" and c[1] == "/api/agent-state/learning" for c in calls)

    t_res2 = mcp_mod.local_ai_task(action="candidate_promote", candidate="c1", approver="user")
    assert t_res2["success"] is True


def test_http_agent_state_routes(running_app_client):
    from local_ai_hub import http_server
    client, app = running_app_client
    previous_app = http_server.APP
    http_server.APP = app
    try:
        assert app.agent_incidents.state_store.enabled is True
        assert app.agent_verification.state_store.enabled is True
        assert app.agent_context.state_store.enabled is True
        assert app.agent_learning.state_store.enabled is True
    finally:
        http_server.APP = previous_app


@pytest.mark.parametrize("repetitions", [1, 1200], ids=["inline", "artifact-required"])
def test_mcp_context_compile_keeps_task_context_contract_when_budgeting(monkeypatch, tmp_path, repetitions):
    import json
    import local_ai_hub.mcp_server as mcp_mod
    from local_ai_hub.artifacts import ArtifactStore
    from local_ai_hub.context_delivery import attach_compiled_context_artifact

    captured = {}
    artifacts = ArtifactStore(tmp_path / "artifacts")
    full_text = "authoritative task facts\n" * repetitions

    class ContextClient:
        def post(self, path, payload, **kwargs):
            assert path == "/api/agent-state/context"
            captured.update(payload)
            task_context = {
                "success": True,
                "complete": True,
                "partial": False,
                "task_id": payload["task_id"],
                "context_id": "taskctx-1",
                "etag": "etag-1",
                "text": full_text,
                "estimated_tokens": 3600,
                "token_budget": payload["token_budget"],
                "truncated": False,
                "source_layers": ["agent_state", "repository"],
                "repo_revision": "rev-1",
                "evidence_ids": ["E1", "E2"],
                "stale": False,
                "warnings": [],
                "repository_required": True,
                "omitted_sections": [],
                "next_action": "use_compiled_context",
            }
            response = {
                "success": True,
                "complete": True,
                "partial": False,
                "etag": "etag-1",
                "context_id": "taskctx-1",
                "task_context": task_context,
                "text": task_context["text"],
                "evidence_ids": ["E1", "E2"],
                "repo_revision": "rev-1",
                "warnings": [],
            }
            return attach_compiled_context_artifact(
                response, artifacts, root=payload["root"],
                coordination_id="project-1", session_id="session-1",
            )

    monkeypatch.setattr(mcp_mod, "CLIENT", ContextClient())
    result = mcp_mod.local_ai_coord(
        action="context_compile",
        task_id="task-1",
        root=str(tmp_path), max_response_tokens=3200,
        response_profile="compact",
    )

    inline = repetitions == 1
    assert result["success"] is inline
    assert result["complete"] is inline
    assert result["partial"] is (not inline)
    assert result["context_id"] == "taskctx-1"
    assert result["etag"] == "etag-1"
    assert result["evidence_ids"] == ["E1", "E2"]
    assert result["task_context"]["context_id"] == "taskctx-1"
    context = result["task_context"]
    assert context["success"] is inline
    assert context["complete"] is inline
    assert context["next_action"] == (
        "use_compiled_context" if inline else "read_task_context_artifact"
    )
    if inline:
        assert context["text"] == full_text
    else:
        assert context["truncated"] is True
        assert len(context["text"]) < len(full_text)
        assert result["next_action"] == "read_task_context_artifact"
    artifact_id = result["task_context_artifact_id"]
    assert context["artifact_id"] == artifact_id
    stored = artifacts.get(artifact_id, max_chars=50_000)
    assert stored["success"] is True
    record = json.loads(stored["text"])
    assert record["text"].encode("utf-8") == full_text.encode("utf-8")
    assert record["success"] is True
    assert record["complete"] is True
    assert record["partial"] is False
    assert record["truncated"] is False
    assert record["root"] == str(tmp_path)
    assert record["coordination_id"] == "project-1"
    assert record["task_id"] == "task-1"
    assert record["session_id"] == "session-1"
    assert record["context_id"] == "taskctx-1"
    assert record["etag"] == "etag-1"
    assert record["evidence_ids"] == ["E1", "E2"]
    assert captured["include_diagnostics"] is False


def test_http_memory_get_is_scope_and_root_isolated(tmp_path: Path, monkeypatch):
    import json
    import threading
    import urllib.parse
    import urllib.request
    import urllib.error

    from local_ai_hub import http_server
    cfg_path = tmp_path / "config.toml"
    cfg_path.write_text(
        f'[local_ai_hub]\nconfig_schema_version = 1\n\n[server]\nbind = "127.0.0.1"\nport = 11497\nstate_dir = "{(tmp_path / "state").as_posix()}"\n'
        "\n[agent_state]\nenabled = true\n"
        f'\n[security]\nallowed_roots = ["{tmp_path.as_posix()}"]\n',
        encoding="utf-8",
    )
    repo_one = tmp_path / "repo-one"
    repo_two = tmp_path / "repo-two"
    repo_one.mkdir()
    repo_two.mkdir()
    import subprocess

    from local_ai_hub.repo_knowledge import RepoKnowledgeStore
    from local_ai_hub.repo_project_memory import build_project_memory_record
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
=======
    from local_ai_hub.repo_project_tasks import build_project_task_record
>>>>>>> codex/pr9-v4-snapshot
=======
>>>>>>> codex/pr9-v4-clean-publish
=======
    from local_ai_hub.repo_project_tasks import build_project_task_record
>>>>>>> codex/pr9-v4-completion
=======
    from local_ai_hub.repo_project_tasks import build_project_task_record
>>>>>>> codex/pr9-v4-final-publish-20261130

    project_ids = {
        repo_one: "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb",
        repo_two: "53e9f982-49f9-4a49-98fb-59491a38f140",
    }
    for root, project_id in project_ids.items():
        _init_git_project(root, project_id)
        canonical = build_project_memory_record(RepoKnowledgeStore(root), {
            "record_id": f"mem-{project_id[:8]}", "kind": "fact", "scope": "project",
            "key": "shared", "value": "repo-one" if root == repo_one else "repo-two",
        })
        memory_path = root / ".local-ai-hub" / "agent-os" / "memory"
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
        memory_path.mkdir(parents=True)
=======
        memory_path.mkdir(parents=True, exist_ok=True)
>>>>>>> codex/pr9-v4-snapshot
=======
        memory_path.mkdir(parents=True, exist_ok=True)
>>>>>>> codex/pr9-v4-clean-publish
=======
        memory_path.mkdir(parents=True, exist_ok=True)
>>>>>>> codex/pr9-v4-completion
=======
        memory_path.mkdir(parents=True, exist_ok=True)
>>>>>>> codex/pr9-v4-final-publish-20261130
        (memory_path / f"{canonical['id']}.json").write_text(json.dumps(canonical), encoding="utf-8")
        subprocess.run(["git", "-C", str(root), "-c", "user.name=Fixture", "-c",
                        "user.email=fixture@example.invalid", "add", "."], check=True, timeout=15)
        subprocess.run(["git", "-C", str(root), "-c", "user.name=Fixture", "-c",
                        "user.email=fixture@example.invalid", "commit", "--quiet", "-m", "bootstrap"],
                       check=True, timeout=15)
    app = LocalAIApp(str(cfg_path))
    repo_one_id = project_ids[repo_one]
    repo_two_id = project_ids[repo_two]
    assert repo_one_id
    assert repo_two_id
    for task_id, root, session_id in (
        ("task-one", repo_one, "session-one"),
        ("task-two", repo_two, "session-two"),
        ("task-rich", repo_one, "session-rich"),
    ):
        created = app.agent_tasks.create(
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
            GoalContract(goal="Memory scope fixture", acceptance_criteria=["Isolate records by task and project"]),
=======
            _transport_contract("Memory scope fixture"),
>>>>>>> origin/feat/verified-execution-engine
=======
            GoalContract(goal="Memory scope fixture", acceptance_criteria=["Isolate records by task and project"]),
>>>>>>> codex/pr9-v4-snapshot
=======
            GoalContract(goal="Memory scope fixture", acceptance_criteria=["Isolate records by task and project"]),
>>>>>>> codex/pr9-v4-clean-publish
            ScopeContext(
                task_id=task_id,
                repository_id=repo_one_id if root == repo_one else repo_two_id,
                session_id=session_id,
            ),
            task_id=task_id,
            repo_root=str(root),
    )
        assert created.context.repository_id == (repo_one_id if root == repo_one else repo_two_id)
        assert created.context.session_id == session_id
        assert app.agent_tasks.get(task_id) is not None
    task_memory = build_project_memory_record(RepoKnowledgeStore(repo_one), {
        "record_id": "mem-task-one-policy", "kind": "fact", "scope": "task",
        "scope_id": "task-one", "key": "task-policy", "value": "canonical-task-value",
    })
    task_memory_path = repo_one / ".local-ai-hub" / "agent-os" / "memory" / f"{task_memory['id']}.json"
    task_memory_path.write_text(json.dumps(task_memory), encoding="utf-8")
    store_one = RepoKnowledgeStore(repo_one)
    unrelated_task = build_project_task_record(store_one, {
        "task_id": "task-unrelated", "status": "active",
        "contract": {"goal": "unrelated", "acceptance_criteria": ["done"]}, "checkpoint": {},
    })
    store_one.save(
        unrelated_task, expected_revision="", owner="fixture",
        idempotency_key="task-unrelated-fixture", authorize_write=lambda: True,
    )
    unrelated_memory = build_project_memory_record(store_one, {
        "record_id": "mem-unrelated-task-policy", "kind": "fact", "scope": "task",
        "scope_id": "task-unrelated", "key": "shared", "value": "other-task-private",
    })
    branch_memory = build_project_memory_record(store_one, {
        "record_id": "mem-main-branch-policy", "kind": "fact", "scope": "branch",
        "scope_id": "main", "key": "branch-policy", "value": "canonical-branch-value",
    })
    for record in (unrelated_memory, branch_memory):
        (repo_one / ".local-ai-hub" / "agent-os" / "memory" / f"{record['id']}.json").write_text(
            json.dumps(record), encoding="utf-8",
        )
    rich_record = MemoryRecord.create(
        kind="finding",
        scope=AgentScope.TASK,
        scope_id="task-rich",
        key="rich",
        value="rich-task",
        provenance={
            "root": str(repo_one),
            "repository_id": repo_one_id,
            "clone_id": "clone-rich",
            "worktree_id": "worktree-rich",
            "branch": "branch-rich",
        },
    )
    records = (
        MemoryRecord.create(kind="finding", scope=AgentScope.TASK, scope_id="task-one", key="shared", value="task-one", provenance={"root": str(repo_one), "repository_id": repo_one_id}),
        MemoryRecord.create(kind="finding", scope=AgentScope.TASK, scope_id="task-two", key="shared", value="task-two", provenance={"root": str(repo_two), "repository_id": repo_two_id}),
        MemoryRecord.create(kind="finding", scope=AgentScope.TASK, key="shared", value="legacy-task", provenance={"root": str(repo_one), "repository_id": repo_one_id}),
        MemoryRecord.create(kind="finding", scope=AgentScope.SESSION, scope_id="session-one", key="shared", value="session-one"),
        MemoryRecord.create(kind="finding", scope=AgentScope.SESSION, scope_id="session-two", key="shared", value="session-two"),
        MemoryRecord.create(kind="finding", scope=AgentScope.SESSION, key="shared", value="legacy-session"),
        MemoryRecord.create(
            kind="finding",
            scope=AgentScope.SESSION,
            scope_id="session-rich",
            key="session-rich",
            value="session-rich-value",
            provenance={
                "root": str(repo_one),
                "repository_id": repo_one_id,
                "clone_id": "clone-session",
                "worktree_id": "worktree-session",
                "branch": "branch-session",
            },
        ),
        rich_record,
        MemoryRecord.create(kind="finding", scope=AgentScope.REPOSITORY, scope_id=repo_one_id, key="shared", value="sqlite-only-repo-one", provenance={"root": str(repo_one), "repository_id": repo_one_id}),
        MemoryRecord.create(kind="finding", scope=AgentScope.REPOSITORY, scope_id=repo_one_id, key="shared", value="sqlite-only-repo-one-missing-id", provenance={"root": str(repo_one)}),
        MemoryRecord.create(kind="finding", scope=AgentScope.REPOSITORY, scope_id=repo_two_id, key="shared", value="sqlite-only-repo-two", provenance={"root": str(repo_two), "repository_id": repo_two_id}),
        MemoryRecord.create(kind="finding", scope=AgentScope.GLOBAL, key="global-owner-scope", value="global-value", provenance={"root": str(repo_one), "repository_id": repo_one_id}),
    )
    for record in records:
        app.agent_memory.record(record, actor="user")
    previous = http_server.APP
    http_server.APP = app
    server = http_server.LocalAIHTTPServer(("127.0.0.1", 0), http_server.Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    def get(**params):
        query = urllib.parse.urlencode(params)
        request = urllib.request.Request(
            f"http://127.0.0.1:{server.server_address[1]}/api/agent-state/memory?{query}",
            headers={"Connection": "close"},
            method="GET",
        )
        with urllib.request.urlopen(request) as response:
            return json.loads(response.read().decode("utf-8"))

    def post(payload):
        request = urllib.request.Request(
            f"http://127.0.0.1:{server.server_address[1]}/api/agent-state/memory",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json", "Connection": "close"},
            method="POST",
        )
        with urllib.request.urlopen(request) as response:
            return json.loads(response.read().decode("utf-8"))

    try:
        scoped_task_records = app.agent_memory.find(
            scope=AgentScope.TASK, scope_id="task-one", task_id="task-one",
            root=str(repo_one), repository_id=repo_one_id, key="shared", semantic=False,
        )
        assert [record.value for record in scoped_task_records] == ["task-one"]
        task_result = get(scope="task", scope_id="task-one", key="shared", root=str(repo_one), )
        assert [item["value"] for item in task_result["records"]] == ["task-one", "repo-one"]
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
=======
=======
>>>>>>> codex/pr9-v4-completion
=======
>>>>>>> codex/pr9-v4-final-publish-20261130
        assert all(item["value"] != "other-task-private" for item in task_result["records"])
        task_direct = get(
            record_id="mem-task-one-policy", scope="task", scope_id="task-one",
            task_id="task-one", root=str(repo_one),
        )
        assert task_direct["record"]["value"] == "canonical-task-value"
        task_post_get = post({
            "action": "get", "record_id": "mem-task-one-policy", "scope": "task",
            "scope_id": "task-one", "task_id": "task-one", "root": str(repo_one),
        })
        assert task_post_get["record"]["value"] == "canonical-task-value"
        branch_direct = get(
            record_id="mem-main-branch-policy", scope="branch", scope_id="main",
            branch="main", root=str(repo_one),
        )
        assert branch_direct["record"]["value"] == "canonical-branch-value"
<<<<<<< HEAD
<<<<<<< HEAD
>>>>>>> codex/pr9-v4-snapshot
=======
>>>>>>> codex/pr9-v4-clean-publish
=======
>>>>>>> codex/pr9-v4-completion
=======
>>>>>>> codex/pr9-v4-final-publish-20261130
        for scope_arguments in ({}, {"scope": "session"}, {"scope": "session", "root": str(repo_one)}):
            with pytest.raises(urllib.error.HTTPError) as conflicting_session:
                get(scope_id="session-one", session_id="session-two", **scope_arguments)
            assert conflicting_session.value.code == 400
        session_result = get(scope="session", scope_id="session-one", key="shared", )
        assert [item["value"] for item in session_result["records"]] == ["session-one"]
        task_without_scope = get(task_id="task-one", key="shared", root=str(repo_one), )
        assert [item["value"] for item in task_without_scope["records"]] == ["task-one", "repo-one"]
        session_without_scope = get(session_id="session-one", key="shared", )
        assert [item["value"] for item in session_without_scope["records"]] == ["session-one"]
        repo_without_scope = get(root=str(repo_one), key="shared")
        assert [item["value"] for item in repo_without_scope["records"]] == ["repo-one"]
        other_repo_without_scope = get(root=str(repo_two), key="shared")
        assert [item["value"] for item in other_repo_without_scope["records"]] == ["repo-two"]
        assert all(not item["value"].startswith("sqlite-only-") for item in repo_without_scope["records"])
        repository_id_without_scope = get(repository_id=repo_one_id, key="shared", root=str(repo_one))
        assert [item["value"] for item in repository_id_without_scope["records"]] == ["repo-one"]
        other_session = get(session_id="session-two", key="shared")
        assert [item["value"] for item in other_session["records"]] == ["session-two"]
        global_record = next(record for record in records if record.scope is AgentScope.GLOBAL)
        global_for_principal = post({
            "action": "get",
            "record_id": global_record.record_id,
            "scope": "global",
            "root": str(repo_one),
            "repository_id": repo_one_id,
        })
        assert global_for_principal["record"]["value"] == "global-value"
        global_deleted = post({
            "action": "delete",
            "record_id": global_record.record_id,
            "scope": "global",
            "root": str(repo_one),
            "repository_id": repo_one_id,
        })
        assert global_deleted["success"] is True and global_deleted["deleted"] is True
        rich_direct = post({
            "action": "get",
            "record_id": rich_record.record_id,
            "scope": "task",
            "scope_id": "task-rich",
            "task_id": "task-rich",
            "root": str(repo_one),
            "repository_id": repo_one_id,
            "clone_id": "clone-rich",
            "worktree_id": "worktree-rich",
            "branch": "branch-rich",
        })
        assert rich_direct["record"]["value"] == "rich-task"
        with pytest.raises(urllib.error.HTTPError) as ambiguous:
            post({
                "action": "get",
                "record_id": rich_record.record_id,
                "task_id": "task-rich",
                "session_id": "session-one",
            })
        assert ambiguous.value.code == 400
        with pytest.raises(urllib.error.HTTPError) as retired_selector:
            post({
                "action": "find",
                "scope": "session",
                "tenant": None,
            })
        assert retired_selector.value.code == 400
        with pytest.raises(urllib.error.HTTPError) as invalid_scope:
            get(scope="not-a-scope", key="shared")
        assert invalid_scope.value.code == 400
        with pytest.raises(urllib.error.HTTPError) as task_missing_id:
            post({
                "action": "find",
                "scope": "task",
                "session_id": "session-one",
                "key": "shared",
            })
        assert task_missing_id.value.code == 400
        with pytest.raises(urllib.error.HTTPError) as session_missing_id:
            post({
                "action": "find",
                "scope": "session",
                "task_id": "task-one",
                "key": "shared",
            })
        assert session_missing_id.value.code == 400
        session_rich = post({
            "action": "find",
            "scope": "session",
            "scope_id": "session-rich",
            "session_id": "session-rich",
            "root": str(repo_one),
            "clone_id": "clone-session",
            "worktree_id": "worktree-session",
            "branch": "branch-session",
            "key": "session-rich",
        })
        assert [item["value"] for item in session_rich["records"]] == ["session-rich-value"]
        repo_result = get(scope="repository", root=str(repo_one), repository_id=repo_one_id, key="shared")
        assert [item["value"] for item in repo_result["records"]] == ["repo-one"]
        direct = post({
            "action": "get",
            "record_id": records[0].record_id,
            "scope": "task",
            "scope_id": "task-one",
            "root": str(repo_one),
        })
        assert direct["record"]["value"] == "task-one"
        direct_without_scope = post({
            "action": "get",
            "record_id": records[0].record_id,
            "task_id": "task-one",
            "root": str(repo_one),
        })
        assert direct_without_scope["record"]["value"] == "task-one"
        with pytest.raises(urllib.error.HTTPError) as mismatch:
            post({
                "action": "get",
                "record_id": records[0].record_id,
                "scope": "task",
                "scope_id": "task-two",
                "root": str(repo_one),
            })
        assert mismatch.value.code == 404
        with pytest.raises(urllib.error.HTTPError) as task_mismatch_without_scope:
            post({
                "action": "get",
                "record_id": records[0].record_id,
                "task_id": "task-two",
                "root": str(repo_one),
            })
        assert task_mismatch_without_scope.value.code == 404

        from local_ai_hub import mcp_server
        monkeypatch.setattr(mcp_server.FEATURES, "agent_os", True)
        monkeypatch.setattr(mcp_server.FEATURES, "coord", True)
        previous_mcp_client = mcp_server.CLIENT
        mcp_client = HubClient(config_path=str(cfg_path), auto_start=False)
        mcp_client._http_host = "127.0.0.1"
        mcp_client._http_port = server.server_address[1]
        mcp_server.CLIENT = mcp_client
        try:
            mcp_result = mcp_server.local_ai_coord(
                action="memory_get",
                record_id=rich_record.record_id,
                scope="task",
                scope_id="task-rich",
                task_id="task-rich",
                root=str(repo_one),
                repository_id=repo_one_id,
                clone_id="clone-rich",
                worktree_id="worktree-rich",
                branch="branch-rich",
            )
            assert mcp_result["success"] is True
            assert mcp_result["record"]["value"] == "rich-task"
            mcp_ambiguous = mcp_server.local_ai_coord(
                action="memory_get",
                record_id=rich_record.record_id,
                task_id="task-rich",
                session_id="session-one",
            )
            assert mcp_ambiguous["success"] is False
            # Mixed identities without a root reject before record lookup.
            assert "root" in mcp_ambiguous["error"].lower()
        finally:
            mcp_server.CLIENT = previous_mcp_client
            mcp_client.close()
        quarantined = post({
            "action": "quarantine", "record_id": rich_record.record_id,
            "scope": "task", "scope_id": "task-rich", "task_id": "task-rich",
            "root": str(repo_one),
            "repository_id": repo_one_id, "reason": "fixture quarantine",
        })
        assert quarantined["success"] is True
        assert quarantined["record"]["status"] == "quarantined"
        with pytest.raises(urllib.error.HTTPError) as delete_mismatch:
            post({
                "action": "delete",
                "record_id": rich_record.record_id,
                "scope": "task",
                "scope_id": "another-task",
                "root": str(repo_one),
            })
        assert delete_mismatch.value.code == 404
        deleted = post({
            "action": "delete",
            "record_id": records[0].record_id,
            "scope": "task",
            "scope_id": "task-one",
            "task_id": "task-one",
            "root": str(repo_one),
        })
        assert deleted["success"] is True
        assert deleted["deleted"] is True
        repository_record = next(record for record in records if record.value == "sqlite-only-repo-one")
        missing_id_record = next(record for record in records if record.value == "sqlite-only-repo-one-missing-id")
        with pytest.raises(urllib.error.HTTPError) as missing_identity_delete:
            post({"action": "delete", "record_id": missing_id_record.record_id,
                  "scope": "repository", "root": str(repo_one)})
        assert missing_identity_delete.value.code == 404
        with pytest.raises(urllib.error.HTTPError) as delete_without_scope:
            post({"action": "delete", "record_id": repository_record.record_id})
        assert delete_without_scope.value.code == 400
        with pytest.raises(urllib.error.HTTPError) as delete_repository_mismatch:
            post({
                "action": "delete",
                "record_id": repository_record.record_id,
                "scope": "repository",
                "root": str(repo_two),
            })
        assert delete_repository_mismatch.value.code == 404
        with pytest.raises(urllib.error.HTTPError) as legacy_repository_delete:
            post({
                "action": "delete",
                "record_id": repository_record.record_id,
                "scope": "repository",
                "root": str(repo_one),
            })
        assert legacy_repository_delete.value.code == 409
        with pytest.raises(urllib.error.HTTPError) as repository_delete_without_root:
            post({
                "action": "delete",
                "record_id": records[-2].record_id,
                "scope": "repository",
                "repository_id": repo_two_id,
            })
        assert repository_delete_without_root.value.code == 400
    finally:
        server.shutdown()
        thread.join(timeout=5)
        server.server_close()
        gc.collect()
        http_server.APP = previous
        app.close()


def test_http_verification_route_rejects_passed_receipt_without_evidence(tmp_path: Path):
    import gc
    import json
    import threading
    import urllib.error
    import urllib.request

    from local_ai_hub import http_server

    cfg_path = tmp_path / "config.toml"
    cfg_path.write_text(
        f'[local_ai_hub]\nconfig_schema_version = 1\n\n[server]\nbind = "127.0.0.1"\nport = 11502\nstate_dir = "{(tmp_path / "state").as_posix()}"\n'
        "\n[agent_state]\nenabled = true\n"
        f'\n[security]\nallowed_roots = ["{tmp_path.as_posix()}"]\n',
        encoding="utf-8",
    )
    app = LocalAIApp(str(cfg_path))
    repo_root = tmp_path / "verification-repo"
    repo_root.mkdir()
    _init_git_project(repo_root, "f068af0a-f18b-4a89-8226-92c083378710")
    from local_ai_hub.project_config import resolve_project_context
    from local_ai_hub.state_paths import configured_state_dir
    repository_id = resolve_project_context(
        repo_root, configured_state_dir(app.config)
    ).coordination_id
    app.agent_tasks.create(
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
        _transport_contract("Verification receipt fixture"),
=======
        GoalContract(goal="Verification receipt fixture", acceptance_criteria=("Receipt without proof is rejected",)),
>>>>>>> codex/pr9-v4-snapshot
=======
        GoalContract(goal="Verification receipt fixture", acceptance_criteria=("Receipt without proof is rejected",)),
>>>>>>> codex/pr9-v4-clean-publish
=======
        GoalContract(goal="Verification receipt fixture", acceptance_criteria=("Receipt without proof is rejected",)),
>>>>>>> codex/pr9-v4-completion
=======
        GoalContract(goal="Verification receipt fixture", acceptance_criteria=("Receipt without proof is rejected",)),
>>>>>>> codex/pr9-v4-final-publish-20261130
        ScopeContext(task_id="route-task", repository_id=repository_id, session_id="session-route"),
        task_id="route-task",
        repo_root=str(repo_root),
    )
    previous = http_server.APP
    http_server.APP = app
    server = http_server.LocalAIHTTPServer(("127.0.0.1", 0), http_server.Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        payload = json.dumps({
            "action": "receipt",
            "task_id": "route-task",
            "root": str(repo_root),
            "receipt": {
                "receipt_id": "route-receipt-no-evidence",
                "task_id": "route-task",
                "criterion": "focused test",
                "owner": "",
                "change_intent_id": "",
                "evidence_id": "",
                "command_id": "",
                "repository_revision": "",
                "mutation_generation": 0,
                "evidence_type": "test",
                "observed_at": 1.0,
                "expires_at": None,
                "passed": True,
                "details": {},
            },
        }).encode("utf-8")
        request = urllib.request.Request(
            f"http://127.0.0.1:{server.server_address[1]}/api/agent-state/verification",
            data=payload,
            headers={"Content-Type": "application/json", "Connection": "close"},
            method="POST",
        )
        with pytest.raises(urllib.error.HTTPError) as error:
            urllib.request.urlopen(request)
        result = json.loads(error.value.read().decode("utf-8"))
        assert error.value.code == 400
        assert result["error"] == "passed verification receipt requires evidence_id"
        assert result["terminal"] is True
        assert result["retryable"] is False
    finally:
        server.shutdown()
        thread.join(timeout=5)
        server.server_close()
        gc.collect()
        http_server.APP = previous
        app.close()


def test_http_verification_history_is_scoped_and_paged(tmp_path: Path):
    import gc
    import json
    import threading
    import urllib.request
    from dataclasses import replace

    from local_ai_hub import http_server
    from local_ai_hub.agent_verification import VerificationReceipt

    cfg_path = tmp_path / "config.toml"
    repo_root = tmp_path / "verification-repo"
    repo_root.mkdir()
    state_dir = tmp_path / "state"
    cfg_path.write_text(
        f'[local_ai_hub]\nconfig_schema_version = 1\n\n[server]\nbind = "127.0.0.1"\nport = 11502\nstate_dir = "{state_dir.as_posix()}"\n'
        "\n[agent_state]\nenabled = true\n"
        f'\n[security]\nallowed_roots = ["{tmp_path.as_posix()}"]\n',
        encoding="utf-8",
    )
    app = LocalAIApp(str(cfg_path))
    from local_ai_hub.project_config import resolve_project_context
    from local_ai_hub.state_paths import configured_state_dir
    repository_id = resolve_project_context(repo_root, configured_state_dir(app.config)).coordination_id
    app.agent_tasks.create(
        _transport_contract("Verification history fixture"),
        ScopeContext(task_id="history-task", repository_id=repository_id, session_id="session-history"),
        task_id="history-task",
        repo_root=str(repo_root),
    )
    for observed_at in (1.0, 2.0):
        app.agent_verification.record(replace(VerificationReceipt.create(
            task_id="history-task", criterion="focused test", passed=False, evidence_type="source_review",
        ), observed_at=observed_at))
    previous = http_server.APP
    http_server.APP = app
    server = http_server.LocalAIHTTPServer(("127.0.0.1", 0), http_server.Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        request = urllib.request.Request(
            f"http://127.0.0.1:{server.server_address[1]}/api/agent-state/verification",
            data=json.dumps({"action": "history", "task_id": "history-task", "root": str(repo_root),
                             "offset": 1, "limit": 1}).encode("utf-8"),
            headers={"Content-Type": "application/json", "Connection": "close"}, method="POST",
        )
        with urllib.request.urlopen(request) as response:
            result = json.loads(response.read().decode("utf-8"))
        assert result["success"] is True
        assert result["total"] == 2
        assert result["offset"] == 1
        assert result["limit"] == 1
        assert result["has_more"] is False
        assert result["receipts"][0]["observed_at"] == 1.0
    finally:
        server.shutdown()
        thread.join(timeout=5)
        server.server_close()
        gc.collect()
        http_server.APP = previous
        app.close()


def test_http_memory_delete_requires_verified_worktree_scope(tmp_path: Path):
    import gc
    import json
    import threading
    import urllib.error
    import urllib.request

    from local_ai_hub import http_server

    cfg_path = tmp_path / "config.toml"
    cfg_path.write_text(
        f'[local_ai_hub]\nconfig_schema_version = 1\n\n[server]\nbind = "127.0.0.1"\nport = 11497\nstate_dir = "{(tmp_path / "state").as_posix()}"\n'
        "\n[agent_state]\nenabled = true\n"
        f'\n[security]\nallowed_roots = ["{tmp_path.as_posix()}"]\n',
        encoding="utf-8",
    )
    app = LocalAIApp(str(cfg_path))
    repo_root = tmp_path / "repo"
    repo_root.mkdir()
    from local_ai_hub.project_config import resolve_project_context
    from local_ai_hub.state_paths import configured_state_dir
    repository_id = resolve_project_context(
        repo_root, configured_state_dir(app.config)
    ).coordination_id
    scoped_record = MemoryRecord.create(
        kind="finding",
        scope=AgentScope.WORKTREE,
        scope_id="worktree-one",
        key="private-delete",
        value="preserve me",
        provenance={"root": str(repo_root), "repository_id": repository_id, "worktree_id": "worktree-one"},
    )
    global_record = MemoryRecord.create(
        kind="finding",
        scope=AgentScope.GLOBAL,
        key="global-delete",
        value="delete me",
    )
    app.agent_memory.record(scoped_record, actor="user")
    app.agent_memory.record(global_record, actor="user")
    previous = http_server.APP
    http_server.APP = app
    server = http_server.LocalAIHTTPServer(("127.0.0.1", 0), http_server.Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    def post(payload):
        request = urllib.request.Request(
            f"http://127.0.0.1:{server.server_address[1]}/api/agent-state/memory",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json", "Connection": "close"},
            method="POST",
        )
        with urllib.request.urlopen(request) as response:
            return json.loads(response.read().decode("utf-8"))

    try:
        with pytest.raises(urllib.error.HTTPError) as denied:
            post({
                "action": "delete",
                "record_id": scoped_record.record_id,
                "scope": "worktree",
                "scope_id": "worktree-one",
                "root": str(repo_root),
                "worktree_id": "worktree-one",
            })
        assert denied.value.code == 403
        assert app.agent_memory.get(
            scoped_record.record_id,
            scope=AgentScope.WORKTREE,
            scope_id="worktree-one",
            root=str(repo_root),
            repository_id=repository_id,
            worktree_id="worktree-one",
        ).value == "preserve me"
        deleted = post({"action": "delete", "record_id": global_record.record_id, "scope": "global"})
        assert deleted["deleted"] is True
    finally:
        server.shutdown()
        thread.join(timeout=5)
        server.server_close()
        gc.collect()
        http_server.APP = previous
        app.close()


def test_http_context_transport_preserves_diagnostics_flag(tmp_path: Path):
    import json
    import threading
    import urllib.request
    import urllib.error

    from local_ai_hub import http_server

    cfg_path = tmp_path / "config.toml"
    cfg_path.write_text(
        f'[local_ai_hub]\nconfig_schema_version = 1\n\n[server]\nbind = "127.0.0.1"\nport = 11498\nstate_dir = "{(tmp_path / "state").as_posix()}"\n'
        "\n[agent_state]\nenabled = true\n"
        "\n[telemetry]\nmode = \"off\"\n"
        f'\n[security]\nallowed_roots = ["{tmp_path.as_posix()}"]\n',
        encoding="utf-8",
    )
    app = LocalAIApp(str(cfg_path))
    repo_root = tmp_path / "context-repo"
    repo_root.mkdir()
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
    _init_git_project(repo_root, "608c48ba-c68d-4551-8643-4a53b57b6510")
<<<<<<< HEAD
<<<<<<< HEAD
    subprocess.run(["git", "-C", str(repo_root), "-c", "user.name=Fixture", "-c",
                    "user.email=fixture@example.invalid", "add", "."], check=True, timeout=15)
    subprocess.run(["git", "-C", str(repo_root), "-c", "user.name=Fixture", "-c",
                    "user.email=fixture@example.invalid", "commit", "--quiet", "-m", "bootstrap"],
                   check=True, timeout=15)
=======
    import subprocess

    (repo_root / ".gitignore").write_text("", encoding="utf-8")
    subprocess.run(["git", "init", "--quiet"], cwd=repo_root, check=True)
    subprocess.run(["git", "config", "user.name", "Context Test"], cwd=repo_root, check=True)
    subprocess.run(["git", "config", "user.email", "context-test@example.invalid"], cwd=repo_root, check=True)
    subprocess.run(["git", "add", ".gitignore"], cwd=repo_root, check=True)
    subprocess.run(["git", "commit", "--quiet", "-m", "initialize context repository"], cwd=repo_root, check=True)
>>>>>>> origin/feat/verified-execution-engine
=======
    _init_git_project(repo_root, "608c48ba-c68d-4551-8643-4a53b57b6510")
>>>>>>> codex/pr9-v4-snapshot
=======
    _init_git_project(repo_root, "608c48ba-c68d-4551-8643-4a53b57b6510")
>>>>>>> codex/pr9-v4-clean-publish
=======
>>>>>>> codex/pr9-v4-completion
=======
>>>>>>> codex/pr9-v4-final-publish-20261130
    from local_ai_hub.project_config import resolve_project_context
    from local_ai_hub.state_paths import configured_state_dir
    repository_id = resolve_project_context(
        repo_root, configured_state_dir(app.config)
    ).coordination_id
    app.agent_tasks.create(
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
        GoalContract(goal="Context diagnostics transport", acceptance_criteria=["Block caller-controlled diagnostics"]),
=======
        _transport_contract("Context diagnostics transport"),
>>>>>>> origin/feat/verified-execution-engine
=======
        GoalContract(goal="Context diagnostics transport", acceptance_criteria=["Block caller-controlled diagnostics"]),
>>>>>>> codex/pr9-v4-snapshot
=======
        GoalContract(goal="Context diagnostics transport", acceptance_criteria=["Block caller-controlled diagnostics"]),
>>>>>>> codex/pr9-v4-clean-publish
        ScopeContext(repository_id=repository_id, task_id="transport-task", session_id="session-context"),
        task_id="transport-task",
        repo_root=str(repo_root),
    )
    previous = http_server.APP
    http_server.APP = app
    server = http_server.LocalAIHTTPServer(("127.0.0.1", 0), http_server.Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        payload = json.dumps({
            "action": "compile",
            "task_id": "transport-task",
            "root": str(repo_root),
            "session_id": "session-context",
            "token_budget": 120,
            "include_diagnostics": True,
        }).encode("utf-8")
        request = urllib.request.Request(
            f"http://127.0.0.1:{server.server_address[1]}/api/agent-state/context",
            data=payload,
            headers={"Content-Type": "application/json", "Connection": "close"},
            method="POST",
        )
        with pytest.raises(urllib.error.HTTPError) as disabled:
            urllib.request.urlopen(request)
        assert disabled.value.code == 409
        assert json.loads(disabled.value.read().decode("utf-8"))["error_code"] == "detailed_diagnostics_disabled"
    finally:
        server.shutdown()
        thread.join(timeout=5)
        server.server_close()
        gc.collect()
        http_server.APP = previous
        app.close()


def test_http_context_transport_forwards_scope_context(tmp_path: Path, monkeypatch):
    import json
    import threading
    import urllib.error
    import urllib.request
    import urllib.error

    from local_ai_hub import http_server
    from local_ai_hub.agent_context import CompiledContext

    cfg_path = tmp_path / "config.toml"
    cfg_path.write_text(
        f'[local_ai_hub]\nconfig_schema_version = 1\n\n[server]\nbind = "127.0.0.1"\nport = 11499\nstate_dir = "{(tmp_path / "state").as_posix()}"\n'
        "\n[agent_state]\nenabled = true\n"
        f'\n[security]\nallowed_roots = ["{tmp_path.as_posix()}"]\n',
        encoding="utf-8",
    )
    app = LocalAIApp(str(cfg_path))
    repo_root = tmp_path / "context-repo"
    repo_root.mkdir()
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
    _init_git_project(repo_root, "fbe2826c-e323-4ea4-8227-265d51ed9df2")
<<<<<<< HEAD
<<<<<<< HEAD
    subprocess.run(["git", "-C", str(repo_root), "-c", "user.name=Fixture", "-c",
                    "user.email=fixture@example.invalid", "add", "."], check=True, timeout=15)
    subprocess.run(["git", "-C", str(repo_root), "-c", "user.name=Fixture", "-c",
                    "user.email=fixture@example.invalid", "commit", "--quiet", "-m", "bootstrap"],
                   check=True, timeout=15)
=======
    import subprocess

    (repo_root / ".gitignore").write_text("", encoding="utf-8")
    subprocess.run(["git", "init", "--quiet"], cwd=repo_root, check=True)
    subprocess.run(["git", "config", "user.name", "Context Test"], cwd=repo_root, check=True)
    subprocess.run(["git", "config", "user.email", "context-test@example.invalid"], cwd=repo_root, check=True)
    subprocess.run(["git", "add", ".gitignore"], cwd=repo_root, check=True)
    subprocess.run(["git", "commit", "--quiet", "-m", "initialize context repository"], cwd=repo_root, check=True)
    repository_revision = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=repo_root, check=True, text=True, capture_output=True
    ).stdout.strip()
>>>>>>> origin/feat/verified-execution-engine
=======
    _init_git_project(repo_root, "fbe2826c-e323-4ea4-8227-265d51ed9df2")
>>>>>>> codex/pr9-v4-snapshot
=======
    _init_git_project(repo_root, "fbe2826c-e323-4ea4-8227-265d51ed9df2")
>>>>>>> codex/pr9-v4-clean-publish
=======
>>>>>>> codex/pr9-v4-completion
=======
>>>>>>> codex/pr9-v4-final-publish-20261130
    from local_ai_hub.project_config import resolve_project_context
    from local_ai_hub.state_paths import configured_state_dir
    repository_id = resolve_project_context(
        repo_root, configured_state_dir(app.config)
    ).coordination_id
    app.agent_tasks.create(
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
        GoalContract(goal="Context scope transport", acceptance_criteria=["Preserve verified checkout scope"]),
=======
        _transport_contract("Context scope transport"),
>>>>>>> origin/feat/verified-execution-engine
=======
        GoalContract(goal="Context scope transport", acceptance_criteria=["Preserve verified checkout scope"]),
>>>>>>> codex/pr9-v4-snapshot
=======
        GoalContract(goal="Context scope transport", acceptance_criteria=["Preserve verified checkout scope"]),
>>>>>>> codex/pr9-v4-clean-publish
        ScopeContext(
            repository_id=repository_id, clone_id="clone-http",
            worktree_id="worktree-http", branch="branch-http",
            task_id="transport-task", session_id="session-http",
        ),
        task_id="transport-task",
        repo_root=str(repo_root),
        repository_revision=repository_revision,
    )
    previous = http_server.APP
    http_server.APP = app
    seen = {}

    def capture(request):
        seen.update({
            "clone_id": request.clone_id,
            "worktree_id": request.worktree_id,
            "branch": request.branch,
            "repository_id": request.repository_id,
            "session_id": request.session_id,
            "repository_revision": request.repository_revision,
        })
        return CompiledContext(elements=[], estimated_tokens=0, token_budget=request.token_budget)

    monkeypatch.setattr(app.agent_context, "compile", capture)
    server = http_server.LocalAIHTTPServer(("127.0.0.1", 0), http_server.Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        retired_mode_payload = json.dumps({
            "action": "compile",
            "task_id": "transport-task",
            "root": str(repo_root),
            "mode": "full",
        }).encode("utf-8")
        retired_mode_request = urllib.request.Request(
            f"http://127.0.0.1:{server.server_address[1]}/api/agent-state/context",
            data=retired_mode_payload,
            headers={"Content-Type": "application/json", "Connection": "close"},
            method="POST",
        )
        with pytest.raises(urllib.error.HTTPError) as rejected_mode:
            urllib.request.urlopen(retired_mode_request)
        assert rejected_mode.value.code == 400
        assert json.loads(rejected_mode.value.read().decode("utf-8"))["error"] == (
            "context mode must be adaptive or fast"
        )
        assert seen == {}

        payload = json.dumps({
            "action": "compile",
            "task_id": "transport-task",
            "root": str(repo_root),
            "clone_id": "clone-http",
            "worktree_id": "worktree-http",
            "branch": "branch-http",
            "repository_id": repository_id,
            "session_id": "session-http",
            "repository_revision": repository_revision,
        }).encode("utf-8")
        request = urllib.request.Request(
            f"http://127.0.0.1:{server.server_address[1]}/api/agent-state/context",
            data=payload,
            headers={"Content-Type": "application/json", "Connection": "close"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(request) as response:
                result = json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            pytest.fail(f"HTTP {exc.code}: {exc.read().decode('utf-8', errors='replace')}")
        assert result["success"] is True
        assert seen == {
            "clone_id": "clone-http",
            "worktree_id": "worktree-http",
            "branch": "branch-http",
            "repository_id": repository_id,
            "session_id": "session-http",
            "repository_revision": repository_revision,
        }
    finally:
        server.shutdown()
        thread.join(timeout=5)
        server.server_close()
        gc.collect()
        http_server.APP = previous
        app.close()


def test_http_memory_transport_preserves_expiry_and_ttl(tmp_path: Path):
    import json
    import threading
    import urllib.request

    from local_ai_hub import http_server

    cfg_path = tmp_path / "config.toml"
    cfg_path.write_text(
        f'[local_ai_hub]\nconfig_schema_version = 1\n\n[server]\nbind = "127.0.0.1"\nport = 11500\nstate_dir = "{(tmp_path / "state").as_posix()}"\n'
        "\n[agent_state]\nenabled = true\n",
        encoding="utf-8",
    )
    app = LocalAIApp(str(cfg_path))
    previous = http_server.APP
    http_server.APP = app
    server = http_server.LocalAIHTTPServer(("127.0.0.1", 0), http_server.Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    def post(payload):
        request = urllib.request.Request(
            f"http://127.0.0.1:{server.server_address[1]}/api/agent-state/memory",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json", "Connection": "close"},
            method="POST",
        )
        with urllib.request.urlopen(request) as response:
            return json.loads(response.read().decode("utf-8"))

    try:
        expires_at = time.time() + 600
        explicit = post({
            "action": "record",
            "root": str(tmp_path),
            "idempotency_key": "expiry-explicit",
            "record": {
                "kind": "finding",
                "scope": "global",
                "key": "explicit-expiry",
                "value": "v",
                "expires_at": expires_at,
            },
        })
        assert explicit["success"] is True
        assert explicit["record"]["expires_at"] == expires_at

        before = time.time()
        ttl_result = post({
            "action": "record",
            "root": str(tmp_path),
            "idempotency_key": "expiry-ttl",
            "ttl_seconds": 120,
            "record": {
                "kind": "finding",
                "scope": "global",
                "key": "ttl-expiry",
                "value": "v",
            },
        })
        assert ttl_result["success"] is True
        assert before + 100 <= ttl_result["record"]["expires_at"] <= time.time() + 120

        no_ttl = post({
            "action": "record",
            "root": str(tmp_path),
            "idempotency_key": "expiry-unspecified",
            "record": {
                "kind": "finding",
                "scope": "global",
                "key": "no-expiry",
                "value": "v",
            },
        })
        assert no_ttl["success"] is True
        assert no_ttl["record"]["expires_at"] is None
    finally:
        server.shutdown()
        thread.join(timeout=5)
        server.server_close()
        gc.collect()
        http_server.APP = previous
        app.close()


def test_client_convenience_methods(running_app_client):
    client, app = running_app_client
    calls = []

    def mock_post(path, payload, **kwargs):
        calls.append((path, payload))
        if path == "/api/agent-state/tasks":
            return {"success": True, "action": payload.get("action")}
        if path == "/api/agent-state/memory":
            return {"success": True, "action": payload.get("action")}
        if path == "/api/conversations/continue":
            return {"success": True, "conversation_id": payload.get("conversation_id")}
        return {"success": False}

    client.post = mock_post

    res1 = client.create_task({"goal": "Fix bug", "acceptance_criteria": ["test_passes"]}, task_id="t10")
    assert res1["success"] is True and res1["action"] == "create"

    res2 = client.get_task("t10")
    assert res2["success"] is True and res2["action"] == "get"

    res3 = client.list_tasks(status="active")
    assert res3["success"] is True and res3["action"] == "list"

    res4 = client.complete_task("t10", reason="done")
    assert res4["success"] is True and res4["action"] == "complete"

    res5 = client.fail_task("t10", reason="failed")
    assert res5["success"] is True and res5["action"] == "fail"

    res6 = client.checkpoint_task("t10", phase="dev", next_action="run_tests")
    assert res6["success"] is True and res6["action"] == "checkpoint"

    res7 = client.record_memory("key1", "val1", scope="project")
    assert res7["success"] is True and res7["action"] == "record"

    res8 = client.find_memory(query="val")
    assert res8["success"] is True and res8["action"] == "find"

    res9 = client.continue_conversation("conv-123", "Next prompt")
    assert res9["success"] is True and res9["conversation_id"] == "conv-123"

    def mock_get(path, **kwargs):
        if path == "/api/doctor":
            return {"success": True, "doctor": True}
        if "/api/logs/tail" in path:
            return {"success": True, "lines": ["log line 1", "log line 2"]}
        return {"success": False}

    client.get = mock_get
    res10 = client.doctor()
    assert res10["success"] is True and res10["doctor"] is True

    res11 = client.logs(lines=10)
    assert res11["success"] is True and len(res11["lines"]) == 2


def test_remediation_contract_creates_canonical_project_task(running_app_client, tmp_path):
    from local_ai_hub.repo_knowledge import RepoKnowledgeStore
    from local_ai_hub.repo_knowledge_management import manage_repository_knowledge

    _client, app = running_app_client
    store = RepoKnowledgeStore(tmp_path)
    record = {
        "schema_version": 1, "project_id": "2a5b3665-75c1-4c2d-b5de-7ee837263b91",
        "kind": "business_rule", "id": "remediation-rule",
        "payload": {"title": "Order intent", "statement": "Paid orders must remain paid", "layer": "intended"},
        "provenance": {"origin_kind": "manual"}, "evidence": [], "relations": [],
    }
    store.save(record, expected_revision="", owner="fixture", idempotency_key="remediation-rule",
               authorize_write=lambda: True)
    report = manage_repository_knowledge({}, {"root": str(tmp_path), "action": "audit"},
                                         authorize_operator_write=lambda: False)
    finding = next(item for item in report["findings"] if item["record_id"] == "remediation-rule")
    preview = manage_repository_knowledge({}, {
        "root": str(tmp_path), "action": "preview_remediation",
        "finding_id": finding["id"], "subject_digest": finding["subject_digest"],
    }, authorize_operator_write=lambda: False)

    created = app.agent_tasks.create(
        GoalContract.from_dict(preview["contract"]),
        ScopeContext(task_id="task-remediation", repository_id=record["project_id"]),
        task_id="task-remediation", repo_root=str(tmp_path),
    )

    assert created.task_id == "task-remediation"
    task = store.get("task", "task-remediation")["record"]["payload"]
    assert finding["id"] in task["contract"]["description"]
    assert finding["subject_digest"] in task["contract"]["description"]

def test_agent_state_cleanup(running_app_client):
    client, app = running_app_client
    cleanup_res = app.agent_state.cleanup(retention_days=30)
    assert cleanup_res["success"] is True
    assert "deleted_events" in cleanup_res
    assert "deleted_snapshots" in cleanup_res


def test_hubctl_tasks_and_memory(monkeypatch, capsys):
    from tools import hubctl

    class DummyClient:
        def get_task(self, tid):
            return {"success": True, "task": {"task_id": tid, "status": "active", "contract": {"goal": "Test Goal"}}}

        def list_tasks(self, status=None, limit=50):
            return {"success": True, "tasks": [{"task_id": "t-1", "status": "active", "contract": {"goal": "Test Task 1"}}]}

        def find_memory(self, scope=None, key=None, query=None, limit=50):
            return {"success": True, "records": [{"scope": "task", "kind": "fact", "key": "k1", "value": "first"}]}

    monkeypatch.setattr(hubctl, "client", lambda: DummyClient())

    # Test hubctl tasks
    monkeypatch.setattr("sys.argv", ["hubctl.py", "tasks"])
    ret = hubctl.main()
    assert ret == 0
    out = capsys.readouterr().out
    assert "Test Task 1" in out

    # Test hubctl tasks with task-id
    monkeypatch.setattr("sys.argv", ["hubctl.py", "tasks", "--task-id", "t-1"])
    ret = hubctl.main()
    assert ret == 0
    out = capsys.readouterr().out
    assert "Test Goal" in out

    # Test hubctl memory
    monkeypatch.setattr("sys.argv", ["hubctl.py", "memory"])
    ret = hubctl.main()
    assert ret == 0
    out = capsys.readouterr().out
    assert "k1" in out


def test_hubctl_doctor_and_logs(monkeypatch, capsys):
    from tools import hubctl

    class DummyClient:
        def doctor(self):
            return {"success": True, "checks": [{"component": "TestComp", "status": "OK"}]}

        def logs(self, lines=200):
            return {"success": True, "lines": ["2026-09-04 INFO test log message"]}

    monkeypatch.setattr(hubctl, "client", lambda: DummyClient())

    # Test hubctl doctor
    monkeypatch.setattr("sys.argv", ["hubctl.py", "doctor"])
    ret1 = hubctl.main()
    assert ret1 == 0
    out1 = capsys.readouterr().out
    assert "TestComp" in out1

    # Test hubctl logs
    monkeypatch.setattr("sys.argv", ["hubctl.py", "logs", "--limit", "10"])
    ret2 = hubctl.main()
    assert ret2 == 0
    out2 = capsys.readouterr().out
    assert "test log message" in out2

    class DisabledLogsClient:
        def logs(self, lines=200):
            return {
                "success": False,
                "status_code": 409,
                "error_code": "detailed_diagnostics_disabled",
<<<<<<< HEAD
<<<<<<< HEAD
                "error": "Enable detailed diagnostics in desktop settings to use this operator diagnostic.",
=======
                "error": "Enable detailed diagnostics in the desktop app settings to use this operator diagnostic.",
>>>>>>> origin/feat/git-change-intelligence
=======
                "error": "Enable full telemetry mode to use this operator diagnostic.",
>>>>>>> origin/feat/verified-execution-engine
            }

    monkeypatch.setattr(hubctl, "client", lambda: DisabledLogsClient())
    monkeypatch.setattr("sys.argv", ["hubctl.py", "logs", "--follow"])
    ret3 = hubctl.main()
    captured = capsys.readouterr()
    assert ret3 == 1
    assert "HTTP 409" in captured.err
    assert "Enable full telemetry mode" in captured.err

    monkeypatch.setattr(hubctl, "status", lambda config=None: {"running": False})
    monkeypatch.setattr(hubctl, "load_config", lambda config=None: {})
    monkeypatch.setattr(hubctl, "_activity_mode_request", lambda config_path=None: {"success": True, "mode": "active"})
    monkeypatch.setattr("sys.argv", ["hubctl.py", "status"])
    assert hubctl.main() == 0
    assert "Local AI Hub: Offline (stopped)" in capsys.readouterr().out


def test_http_verification_route_requires_boolean_passed(tmp_path: Path):
    import json
    import threading
    import urllib.error
    import urllib.request

    from local_ai_hub import http_server

    cfg_path = tmp_path / "config.toml"
    cfg_path.write_text(
        f'[local_ai_hub]\nconfig_schema_version = 1\n\n[server]\nbind = "127.0.0.1"\nport = 11501\nstate_dir = "{(tmp_path / "state").as_posix()}"\n'
        "\n[agent_state]\nenabled = true\n",
        encoding="utf-8",
    )
    app = LocalAIApp(str(cfg_path))
    repo = tmp_path / "repo"
    repo.mkdir()
    _init_git_project(repo, "2c5c9952-4a8f-4a32-9010-8dc321e0df47")
    from local_ai_hub.project_config import resolve_project_context
    from local_ai_hub.state_paths import configured_state_dir
    repository_id = resolve_project_context(repo, configured_state_dir(app.config)).coordination_id
    app.agent_tasks.create(
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
        GoalContract(
            goal="Receipt schema fixture",
            acceptance_criteria=("focused test",),
            slo_profile={"verified_execution": {"version": 1, "units": {"focused test": {"evidence_type": "test"}}}},
        ),
=======
        GoalContract(goal="Receipt schema fixture", acceptance_criteria=("Receipt booleans are strict",)),
>>>>>>> codex/pr9-v4-snapshot
=======
        GoalContract(goal="Receipt schema fixture", acceptance_criteria=("Receipt booleans are strict",)),
>>>>>>> codex/pr9-v4-clean-publish
=======
        GoalContract(goal="Receipt schema fixture", acceptance_criteria=("Receipt booleans are strict",)),
>>>>>>> codex/pr9-v4-completion
=======
        GoalContract(goal="Receipt schema fixture", acceptance_criteria=("Receipt booleans are strict",)),
>>>>>>> codex/pr9-v4-final-publish-20261130
        ScopeContext(task_id="route-task", repository_id=repository_id, session_id="api-token-default"),
        task_id="route-task",
        repo_root=str(repo),
    )
    previous = http_server.APP
    http_server.APP = app
    server = http_server.LocalAIHTTPServer(("127.0.0.1", 0), http_server.Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    def post(receipt):
        payload = json.dumps({"action": "receipt", "root": str(repo), "receipt": receipt}).encode("utf-8")
        request = urllib.request.Request(
            f"http://127.0.0.1:{server.server_address[1]}/api/agent-state/verification",
            data=payload,
            headers={"Content-Type": "application/json", "Connection": "close"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(request) as response:
                return response.status, json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read().decode("utf-8"))

    try:
        invalid_receipts = (
            {"task_id": "route-task", "criterion": "focused test"},
            {"task_id": "route-task", "criterion": "focused test", "passed": "false"},
            {"receipt_id": "route-receipt-text", "task_id": "route-task", "criterion": "focused test", "passed": "false"},
            {"receipt_id": "route-receipt-int", "task_id": "route-task", "criterion": "focused test", "passed": 1},
        )
        for receipt in invalid_receipts:
            status, result = post(receipt)
            assert status == 400
            assert result["success"] is False
            assert result["terminal"] is True
            assert result["retryable"] is False

        status, result = post({
            "task_id": "route-task", "criterion": "focused test", "passed": False,
            "evidence_id": "rejected-test-evidence",
        })
        assert status == 400
        assert "evidence_type" in result["error"]

        status, result = post({
            "task_id": "route-task", "criterion": "focused test", "passed": False,
            "evidence_type": "test",
        })
        assert status == 200
        assert result["receipt"]["passed"] is False
    finally:
        server.shutdown()
        thread.join(timeout=5)
        server.server_close()
        gc.collect()
        http_server.APP = previous
        app.close()
