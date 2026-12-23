from types import SimpleNamespace

from local_ai_hub import http_server
from local_ai_hub.agent_identity import ScopeContext
from local_ai_hub.agent_tasks import AgentStateStore, GoalContract, TaskStatus, TaskStore
from local_ai_hub.http_post_tasks import _handle_agent_state_tasks_impl


class Response:
    def __init__(self, actor):
        self.actor = actor
        self.result = None

    def _agent(self):
        return self.actor

    def _send(self, status, payload):
        self.result = status, payload

    def _request_task(self, task_id, root):
        return http_server.APP.agent_tasks.get(task_id)


def test_routine_completion_needs_no_repository_or_receipts(tmp_path, monkeypatch):
    store = TaskStore(AgentStateStore(tmp_path / "state.sqlite3"))
    task = store.create(GoalContract(goal="Answer a question"), ScopeContext(task_id="routine"),
                        task_id="routine", actor="owner")
    monkeypatch.setattr(http_server, "APP", SimpleNamespace(agent_tasks=store))
    denied = Response("other")
    _handle_agent_state_tasks_impl(denied, {"action": "complete", "task_id": task.task_id})
    assert denied.result[0] == 403
    response = Response("owner")
    _handle_agent_state_tasks_impl(response, {"action": "complete", "task_id": task.task_id,
                                            "idempotency_key": "finish"})
    assert response.result[0] == 200, response.result
    assert store.get(task.task_id).status is TaskStatus.COMPLETED
    assert store.get(task.task_id).verification_receipts == {}


def test_routine_completion_rejects_stale_binding(tmp_path, monkeypatch):
    store = TaskStore(AgentStateStore(tmp_path / "state.sqlite3"))
    task = store.create(GoalContract(goal="Routine task"), ScopeContext(task_id="routine"),
                        task_id="routine", actor="owner")
    monkeypatch.setattr(http_server, "APP", SimpleNamespace(agent_tasks=store))
    response = Response("owner")
    _handle_agent_state_tasks_impl(response, {"action": "complete", "task_id": task.task_id,
                                            "expected_binding_revision": "0" * 64})
    assert response.result[0] == 409
    assert store.get(task.task_id).status is not TaskStatus.COMPLETED

def test_formal_completion_still_requires_repository_evidence(tmp_path, monkeypatch):
    store = TaskStore(AgentStateStore(tmp_path / "state.sqlite3"))
    contract = GoalContract(goal="Verified task", acceptance_criteria=("test",),
                            slo_profile={"verified_execution": {
                                "version": 1, "units": {"test": {"evidence_type": "test"}},
                            }})
    task = store.create(contract, ScopeContext(task_id="formal"), task_id="formal", actor="owner")
    monkeypatch.setattr(http_server, "APP", SimpleNamespace(agent_tasks=store, agent_verification=object()))
    response = Response("owner")
    _handle_agent_state_tasks_impl(response, {"action": "complete", "task_id": task.task_id})
    assert response.result[0] == 400
    assert store.get(task.task_id).status is not TaskStatus.COMPLETED

def test_only_formal_completion_uses_cross_process_fence(tmp_path, monkeypatch):
    from local_ai_hub import agent_task_lifecycle
    from local_ai_hub.agent_tasks import CompletionGateError

    store = TaskStore(AgentStateStore(tmp_path / "state.sqlite3"))
    routine = store.create(GoalContract(goal="Routine"), ScopeContext(task_id="routine"),
                           task_id="routine", actor="owner")
    formal = store.create(GoalContract(goal="Formal", acceptance_criteria=("test",),
                                       slo_profile={"verified_execution": {
                                           "version": 1, "units": {"test": {"evidence_type": "test"}},
                                       }}),
                          ScopeContext(task_id="formal"), task_id="formal", actor="owner")
    calls = []

    def fence(*args, **kwargs):
        calls.append(args)
        raise RuntimeError("formal fence")

    monkeypatch.setattr(agent_task_lifecycle, "FencingLeaseStore", fence)
    assert store.complete(routine.task_id, actor="owner").status is TaskStatus.COMPLETED
    assert not calls
    import pytest
    with pytest.raises(RuntimeError, match="formal fence"):
        store.complete(formal.task_id, actor="owner")
    assert len(calls) == 1

def test_injected_memory_does_not_require_routine_audit(tmp_path, monkeypatch):
    from dataclasses import replace
    import pytest
    from local_ai_hub.agent_tasks import CompletionGateError

    store = TaskStore(AgentStateStore(tmp_path / "state.sqlite3"))
    task = store.create(GoalContract(goal="Routine"), ScopeContext(task_id="routine"),
                        task_id="routine", actor="owner")
    context = {key: "" for key in ("root", "coordination_id", "task_id", "session_id",
                                  "clone_id", "worktree_id", "branch")}
    context["task_id"] = task.task_id
    memory = {"schema_version": 2, "context": context, "items": [{"id": "mem-1"}], "warnings": []}
    checkpoint = replace(task.checkpoint, state_data={**task.checkpoint.state_data, "memory_context": memory})
    injected = replace(task, checkpoint=checkpoint)
    store._verify_completion(injected)
    formal = replace(injected, contract=GoalContract(
        goal="Formal", acceptance_criteria=("test",),
        slo_profile={"verified_execution": {"version": 1, "units": {"test": {"evidence_type": "test"}}}},
    ))
    with pytest.raises(CompletionGateError, match="memory audit"):
        store._verify_completion(formal)

def test_routine_tasks_do_not_search_memory_on_create_or_resume(tmp_path, monkeypatch):
    store = TaskStore(AgentStateStore(tmp_path / "state.sqlite3"))
    monkeypatch.setattr(store, "memory_context_compiler", object())
    monkeypatch.setattr(store, "memory_store", object())
    calls = []

    def collect(*args, **kwargs):
        calls.append(args)
        return None

    monkeypatch.setattr(store, "_collect_task_memory_context", collect)
    context = ScopeContext(task_id="routine")
    routine = GoalContract(goal="Routine")
    created = store.create(routine, context, task_id="routine", actor="owner")
    assert "memory_context" not in created.checkpoint.state_data
    assert store._task_memory_context("routine", routine, context) is None
    previous = {"schema_version": 2, "context": {}, "items": [], "warnings": []}
    assert store._task_memory_context("routine", routine, context, previous=previous) == previous
    assert not calls
    formal = GoalContract(goal="Formal", acceptance_criteria=("test",),
                          slo_profile={"verified_execution": {
                              "version": 1, "units": {"test": {"evidence_type": "test"}},
                          }})
    assert store._task_memory_context("routine", formal, context) is None
    assert len(calls) == 1

def test_scoped_routine_task_remains_visible_after_source_edit(tmp_path, monkeypatch):
    from tests.test_agent_task_scope import _create_task

    root = tmp_path / "repo"
    root.mkdir()
    store = TaskStore(AgentStateStore(tmp_path / "state.sqlite3"))
    import json
    _create_task(store, root, "bootstrap-formal")
    project_id = json.loads((root / ".local-ai-hub/project.json").read_text())["project_id"]
    task = store.create(GoalContract(goal="Routine scoped work"),
                        ScopeContext(repository_id=project_id, task_id="routine-scoped"),
                        task_id="routine-scoped", actor="agent", repo_root=str(root))
    (root / "changed.py").write_text("value = 1\n", encoding="utf8")
    assert store.get(task.task_id, repo_root=str(root)) is not None
    page = store.list_tasks(repo_root=str(root))
    assert task.task_id in {item.task_id for item in page.tasks}
    strict = store.list_tasks(repo_root=str(root), require_current_snapshot=True)
    assert task.task_id not in {item.task_id for item in strict.tasks}
    from local_ai_hub import project_identity

    def unexpected_snapshot(*args, **kwargs):
        raise AssertionError("routine task updates must not hash the repository")

    monkeypatch.setattr(project_identity, "repository_snapshot_id", unexpected_snapshot)
    completed = store.complete(task.task_id, actor="agent", idempotency_key="complete-routine-scoped")
    assert completed.status is TaskStatus.COMPLETED

def test_routine_project_creation_and_projection_need_no_source_hash(tmp_path, monkeypatch):
    import subprocess
    import uuid
    from local_ai_hub import agent_task_core, project_identity, repo_agent_state
    from local_ai_hub.repo_knowledge import RepoKnowledgeStore

    root = tmp_path / "repo"
    root.mkdir()
    (root / ".gitignore").write_text(".local-ai-hub/local/\n", encoding="utf8")
    subprocess.run(["git", "init", "--quiet", str(root)], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(root), "-c", "user.name=Fixture",
                    "-c", "user.email=fixture@example.invalid", "commit", "--allow-empty",
                    "--quiet", "-m", "fixture"], check=True, capture_output=True)
    project_id = str(uuid.uuid4())
    RepoKnowledgeStore(root).bootstrap(project_id, mode="shared", owner="fixture",
                                       idempotency_key="bootstrap", authorize_write=lambda: True)

    def unexpected_snapshot(*args, **kwargs):
        raise AssertionError("ordinary project tasks must not hash the repository")

    monkeypatch.setattr(agent_task_core, "repository_snapshot_id", unexpected_snapshot)
    monkeypatch.setattr(project_identity, "repository_snapshot_id", unexpected_snapshot)
    monkeypatch.setattr(repo_agent_state, "repository_snapshot_id", unexpected_snapshot)
    store = TaskStore(AgentStateStore(tmp_path / "state.sqlite3"))
    task = store.create(GoalContract(goal="Routine"), ScopeContext(repository_id=project_id, task_id="routine"),
                        task_id="routine", actor="owner", repo_root=str(root))
    from local_ai_hub.agent_task_models import _task_matches_scope
    assert _task_matches_scope(task, str(root))
    assert not _task_matches_scope(task, str(root), require_current_snapshot=True)
    assert task.checkpoint.state_data["_agent_task_scope"]["snapshot_id"] is None
    from local_ai_hub.agent_task_plan import _project_task_write_scope_current
    from local_ai_hub import repo_knowledge
    from local_ai_hub.project_identity import worktree_scope_id
    with monkeypatch.context() as scoped:
        def unexpected_checkout_probe(*_args):
            raise AssertionError("read-only scope checks must not probe Git checkout")
        scoped.setattr(repo_knowledge, "_git_checkout_generation", unexpected_checkout_probe)
        assert _project_task_write_scope_current(str(root), project_id, worktree_scope_id(root), None)
    assert store.get(task.task_id, repo_root=str(root)) is not None
    assert task.task_id in {t.task_id for t in store.list_tasks(repo_root=str(root)).tasks}
    save_calls = []
    original_save = RepoKnowledgeStore.save
    def counted_save(self, *args, **kwargs):
        save_calls.append(kwargs.get("validate_only", False))
        return original_save(self, *args, **kwargs)
    monkeypatch.setattr(RepoKnowledgeStore, "save", counted_save)
    assert store.complete(task.task_id, actor="owner", idempotency_key="finish").status is TaskStatus.COMPLETED
    assert save_calls == [True, False]

def test_routine_task_round_trip_through_mcp_and_http(tmp_path, monkeypatch):
    import asyncio
    import json
    import subprocess
    import threading
    import uuid
    from local_ai_hub.app import LocalAIApp
    from local_ai_hub.client import HubClient
    from local_ai_hub import mcp_server
    from local_ai_hub.repo_knowledge import RepoKnowledgeStore

    root = tmp_path / "project"
    root.mkdir()
    (root / ".gitignore").write_text(".local-ai-hub/local/\n", encoding="utf8")
    subprocess.run(["git", "init", "--quiet", str(root)], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(root), "-c", "user.name=Fixture",
                    "-c", "user.email=fixture@example.invalid", "commit", "--allow-empty",
                    "--quiet", "-m", "fixture"], check=True, capture_output=True)
    project_id = str(uuid.uuid4())
    RepoKnowledgeStore(root).bootstrap(project_id, mode="shared", owner="fixture",
                                       idempotency_key="bootstrap", authorize_write=lambda: True)
    config = tmp_path / "config.toml"
    def write_config(port):
        config.write_text(
            '[local_ai_hub]\nconfig_schema_version = 1\n'
            + f'[server]\nbind = "127.0.0.1"\nport = {port}\nstate_dir = {json.dumps(str(tmp_path / "state"))}\n'
            + '[agent_state]\nenabled = true\n[ollama]\nenabled = false\n'
            + '[smart_ollama]\nenabled = false\n[observability]\nenabled = false\n'
            + '[background_gpu]\nenabled = false\n[preprocessing]\nenabled = false\n'
            + '[prewarm]\nenabled = false\n[security]\nallowed_roots = [' + json.dumps(str(root)) + ']\n',
            encoding="utf8",
        )
    write_config(39131)
    app = LocalAIApp(str(config))
    monkeypatch.setattr(http_server, "APP", app)
    server = http_server.LocalAIHTTPServer(("127.0.0.1", 0), http_server.Handler)
    write_config(server.server_address[1])
    client = HubClient(config_path=str(config), auto_start=False)
    client.agent = "fixture"
    monkeypatch.setattr(mcp_server, "CLIENT", client)
    monkeypatch.setattr(mcp_server.FEATURES, "coord", True)
    monkeypatch.setattr(mcp_server, "load_operational_mode",
                        lambda *_a, **_kw: SimpleNamespace(mode="active", revision=1, degraded=False))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    def call(arguments):
        raw = asyncio.run(mcp_server.mcp.call_tool("local_ai_coord", arguments))
        return raw[1] if isinstance(raw, tuple) else json.loads(raw[0].text)
    try:
        created = call({"action": "task_create", "root": str(root), "task_id": "routine",
                        "contract": {"goal": "Routine work"}})
        assert created.get("success") is True, created
        rejected = call({"action": "task_create", "root": str(root), "task_id": "formal",
                         "contract": {"goal": "Formal work", "slo_profile": {
                             "verified_execution": {"version": 1, "units": {}},
                         }}})
        assert rejected.get("success") is not True, rejected
        assert app.agent_tasks.get("formal") is None
        completed = call({"action": "task_complete", "root": str(root), "task_id": "routine"})
        assert completed.get("success") is True, completed
        assert app.agent_tasks.get("routine").status is TaskStatus.COMPLETED
        assert not app.agent_tasks.get("routine").verification_receipts
    finally:
        server.shutdown()
        thread.join(timeout=5)
        server.server_close()
        app.close()


def test_routine_completion_publishes_one_transition_and_replays(tmp_path):
    import json
    import sqlite3
    from contextlib import closing

    for active in (False, True):
        db = tmp_path / ("active.sqlite3" if active else "planned.sqlite3")
        store = TaskStore(AgentStateStore(db))
        task = store.create(GoalContract(goal="Routine"), ScopeContext(task_id="routine"),
                            task_id="routine", actor="owner")
        if active:
            store.transition(task.task_id, TaskStatus.ACTIVE, actor="owner", reason="start", idempotency_key="start")
        result = store.complete(task.task_id, actor="owner", idempotency_key="finish")
        assert result.status is TaskStatus.COMPLETED
        assert store.complete(task.task_id, actor="owner", idempotency_key="finish").status is TaskStatus.COMPLETED
        with closing(sqlite3.connect(db)) as con:
            rows = con.execute("SELECT payload FROM agent_events WHERE stream_id = ? AND kind = ?",
                               ("task:routine", "task.transitioned")).fetchall()
        transitions = [json.loads(row[0]) for row in rows]
        assert [item["to_status"] for item in transitions] == (
            ["active", "completed"] if active else ["completed"]
        )
