"""Task repository scope replaces tenancy without weakening lifecycle guards."""

from contextlib import closing
import json
from types import SimpleNamespace
import sqlite3
import subprocess
import uuid

import pytest

from local_ai_hub.agent_events import AgentStateStore
from local_ai_hub.agent_identity import ScopeContext
from local_ai_hub.agent_tasks import GoalContract, TaskStore, _task_scope_root
from local_ai_hub import http_server
from local_ai_hub.project_identity import repository_snapshot_id, worktree_scope_id
from local_ai_hub.repo_agent_state import ensure_agent_os_layout
from local_ai_hub.repo_knowledge import RepoKnowledgeStore


def _init_project(root):
    control = root / ".local-ai-hub"
    control.mkdir()
    (control / ".gitignore").write_text("local/\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(root), "init", "--quiet"], check=True, timeout=15)
    (root / "README.md").write_text("test repository\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(root), "add", "."], check=True, timeout=15)
    subprocess.run(["git", "-C", str(root), "-c", "user.name=Fixture", "-c",
                    "user.email=fixture@example.invalid", "commit", "--quiet", "-m", "initialize"],
                   check=True, timeout=15)
    ensure_agent_os_layout(root)
    project_id = str(uuid.uuid4())
    RepoKnowledgeStore(root).bootstrap(
        project_id, mode="shared", owner="scope-test",
        idempotency_key=f"bootstrap-{project_id}", authorize_write=lambda: True,
    )
    subprocess.run(["git", "-C", str(root), "add", ".local-ai-hub"], check=True, timeout=15)
    subprocess.run(["git", "-C", str(root), "-c", "user.name=Fixture", "-c",
                    "user.email=fixture@example.invalid", "commit", "--quiet", "-m", "bootstrap project"],
                   check=True, timeout=15)
    return project_id
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD


def _contract(goal: str) -> GoalContract:
    return GoalContract(
        goal=goal,
        acceptance_criteria=("scope",),
        slo_profile={"verified_execution": {"version": 1, "units": {
            "scope": {"evidence_type": "test"},
        }}},
    )
=======
>>>>>>> codex/pr9-v4-clean-publish
=======
>>>>>>> codex/pr9-v4-completion
=======
>>>>>>> codex/pr9-v4-final-publish-20261130


@pytest.mark.parametrize("method,arguments", [
    ("get_active_task", {}),
    ("reap_expired_heartbeats", {}),
    ("recover_zombie_tasks", {}),
    ("curate_training_dataset", {"output_path": "dataset.jsonl"}),
])
@pytest.mark.parametrize("value", [None, "", False, "former-owner"])
def test_retired_scope_arguments_reject_before_state_access(method, arguments, value):
    store = TaskStore.__new__(TaskStore)
    with pytest.raises(TypeError, match="tenant"):
        getattr(store, method)(**arguments, tenant=value)


def test_create_pins_root_without_transport_identity(tmp_path):
    project_id = _init_project(tmp_path)
    store = TaskStore(AgentStateStore(tmp_path / "state.sqlite3"))
    task = store.create(
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
        _contract("Preserve root scope"), ScopeContext(repository_id="logical-repository", session_id="chat-one"),
=======
        GoalContract(goal="Preserve root scope", acceptance_criteria=("Root identity is pinned",)),
        ScopeContext(repository_id=project_id, session_id="chat-one"),
>>>>>>> codex/pr9-v4-snapshot
=======
        GoalContract(goal="Preserve root scope", acceptance_criteria=("Root identity is pinned",)),
        ScopeContext(repository_id=project_id, session_id="chat-one"),
>>>>>>> codex/pr9-v4-clean-publish
=======
        GoalContract(goal="Preserve root scope", acceptance_criteria=("Root identity is pinned",)),
        ScopeContext(repository_id=project_id, session_id="chat-one"),
>>>>>>> codex/pr9-v4-completion
=======
        GoalContract(goal="Preserve root scope", acceptance_criteria=("Root identity is pinned",)),
        ScopeContext(repository_id=project_id, session_id="chat-one"),
>>>>>>> codex/pr9-v4-final-publish-20261130
        task_id="task-one", repo_root=str(tmp_path),
    )
    assert task.checkpoint.state_data["_agent_task_scope"] == {
        "version": 4,
        "project_id": project_id,
        "worktree_id": worktree_scope_id(tmp_path),
        "repo_root": str(tmp_path.resolve()),
        "snapshot_id": repository_snapshot_id(tmp_path),
    }
    assert _task_scope_root(task) == str(tmp_path.resolve())
    assert task.context.session_id == "chat-one"
    assert http_server.Handler._task_matches_request(task, str(tmp_path))


@pytest.mark.parametrize("value", [None, False, "former-owner"])
def test_retired_metadata_never_becomes_an_owner_constant(tmp_path, value):
    task = SimpleNamespace(checkpoint=SimpleNamespace(state_data={"_agent_task_scope": {
        "version": 2, "repo_root": str(tmp_path), "tenant_key": value,
    }}))
    with pytest.raises(RuntimeError, match="offline conversion"):
        _task_scope_root(task)


def test_retired_checkpoint_blocks_startup_without_rewriting_projection(tmp_path):
    project_id = _init_project(tmp_path)
    db_path = tmp_path / "state.sqlite3"
    store = TaskStore(AgentStateStore(db_path))
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
    task = store.create(_contract("Preserve saved scope"), ScopeContext(), task_id="task-one", repo_root=str(tmp_path))
=======
=======
>>>>>>> codex/pr9-v4-clean-publish
=======
>>>>>>> codex/pr9-v4-completion
=======
>>>>>>> codex/pr9-v4-final-publish-20261130
    task = store.create(
        GoalContract(goal="Preserve saved scope", acceptance_criteria=("Retired scope is rejected",)),
        ScopeContext(repository_id=project_id), task_id="task-one", repo_root=str(tmp_path),
    )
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
    with closing(sqlite3.connect(db_path)) as con:
        checkpoint = json.loads(con.execute("SELECT checkpoint FROM agent_tasks_projection WHERE task_id = ?", (task.task_id,)).fetchone()[0])
        checkpoint["state_data"]["_agent_task_scope"] = {"version": 3, "repo_root": str(tmp_path), "tenant_key": "preserve-old-key"}
        original = json.dumps(checkpoint)
        con.execute("UPDATE agent_tasks_projection SET checkpoint = ? WHERE task_id = ?", (original, task.task_id))
        con.commit()
    with pytest.raises(RuntimeError, match="offline conversion"):
        TaskStore(AgentStateStore(db_path))
    with closing(sqlite3.connect(db_path)) as con:
        assert con.execute("SELECT checkpoint FROM agent_tasks_projection WHERE task_id = ?", (task.task_id,)).fetchone()[0] == original


@pytest.mark.parametrize("timestamp", [True, "123", float("nan"), float("inf")])
def test_reaper_rejects_invalid_time_before_state_access(timestamp):
    with pytest.raises(ValueError, match="finite timestamp"):
        TaskStore.__new__(TaskStore).reap_expired_heartbeats(now=timestamp)


@pytest.mark.parametrize("format", ["JSON", "xml", None, False])
def test_dataset_format_has_no_implicit_fallback(format):
    with pytest.raises(ValueError, match="format"):
        TaskStore.__new__(TaskStore).curate_training_dataset("data", format=format)


def test_watchdog_root_inventory_is_expired_only_and_cursor_bounded(tmp_path):
    db_path = tmp_path / "state.sqlite3"
    store = TaskStore(AgentStateStore(db_path))
    roots = []
    for name in ("a", "b", "c"):
        root = tmp_path / name
        root.mkdir()
        project_id = _init_project(root)
        roots.append(str(root.resolve()))
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
        store.create(_contract("Scoped watchdog"), ScopeContext(), task_id=name, repo_root=str(root))
=======
=======
>>>>>>> codex/pr9-v4-clean-publish
=======
>>>>>>> codex/pr9-v4-completion
=======
>>>>>>> codex/pr9-v4-final-publish-20261130
        store.create(
            GoalContract(goal="Scoped watchdog", acceptance_criteria=("Scope is isolated",)),
            ScopeContext(repository_id=project_id), task_id=name, repo_root=str(root),
        )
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
    with closing(sqlite3.connect(db_path)) as con:
        con.execute("UPDATE agent_tasks_projection SET heartbeat_expires_at = 10")
        con.execute("UPDATE agent_tasks_projection SET heartbeat_expires_at = 30 WHERE task_id = 'c'")
        con.commit()
    assert store._expired_repository_roots(now=20, limit=1) == roots[:1]
    assert store._expired_repository_roots(now=20, limit=1, after_root=roots[0]) == roots[1:2]
    assert store._expired_repository_roots(now=20, after_root=roots[1]) == []
    with closing(sqlite3.connect(db_path)) as con:
        con.execute("UPDATE agent_tasks_projection SET status = 'completed' WHERE task_id = 'b'")
        con.commit()
    assert store._expired_repository_roots(now=20) == roots[:1]


@pytest.mark.parametrize("arguments", [
    {"now": True}, {"now": float("nan")}, {"now": 1, "limit": True},
    {"now": 1, "limit": 0}, {"now": 1, "limit": 65},
    {"now": 1, "after_root": None}, {"now": 1, "after_root": " bad "},
])
def test_watchdog_inventory_rejects_invalid_bounds_before_state_access(arguments):
    with pytest.raises(ValueError):
        TaskStore.__new__(TaskStore)._expired_repository_roots(**arguments)


@pytest.mark.parametrize("deadline", [True, "123", float("nan"), float("inf")])
def test_reaper_rejects_invalid_deadline_before_state_access(deadline):
    with pytest.raises(ValueError, match="deadline"):
        TaskStore.__new__(TaskStore).reap_expired_heartbeats(_deadline_monotonic=deadline)
