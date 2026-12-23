from __future__ import annotations

import json
import hashlib
import re
import sqlite3
import shutil
import subprocess
import sys
import uuid
from types import SimpleNamespace
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from dataclasses import replace
from contextlib import closing
from pathlib import Path

import pytest

from local_ai_hub.repo_knowledge import RepoKnowledgeStore
from local_ai_hub.repo_project_tasks import build_project_task_record
from local_ai_hub.repo_project_memory import build_project_memory_record
from local_ai_hub.repo_project_incidents import build_project_incident_record
from local_ai_hub.repo_agent_state import (
    rebuild_agent_state_projection, ensure_agent_os_layout,
    ensure_agent_state_projection_current,
)
from tools.agent_state_migration import migrate_project_projection_ownership_on_update
from local_ai_hub.repo_plan.schema_validation import RepoPlanValidationError
from local_ai_hub.agent_incidents import _incident_scope_key
from local_ai_hub.agent_events import AgentEvent, AgentStateStore
from local_ai_hub.agent_identity import ScopeContext
from local_ai_hub.agent_task_models import (
    ConcurrentTaskUpdateError, TaskCheckpoint, TaskPlanCheckpointSyncError, TaskStatus,
)
from local_ai_hub.agent_tasks import GoalContract, TaskStore


def _verified_contract(**fields) -> GoalContract:
    criteria = fields["acceptance_criteria"]
    return GoalContract(**fields, slo_profile={"verified_execution": {
        "version": 1, "units": {criterion: {"evidence_type": "test"} for criterion in criteria},
    }})


def test_task_projection_uses_one_source_snapshot_for_the_whole_page(tmp_path, monkeypatch):
    from local_ai_hub import repo_agent_state

    root = tmp_path / "repo"
    ensure_agent_os_layout(root)
    (root / ".local-ai-hub/project.json").write_text(json.dumps({
        "schema_version": 1,
        "project_id": "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb",
        "mode": "shared",
    }), encoding="utf-8")
    store = RepoKnowledgeStore(root)
    for index in range(3):
        task_id = f"task-projection-page-{index}"
        record = build_project_task_record(store, {
            "task_id": task_id,
            "status": "planned",
            "contract": _verified_contract(goal="Load tasks", acceptance_criteria=("Check the task page",)).to_dict(),
            "checkpoint": {"phase": "", "next_action": "", "blockers": [], "affected_paths": []},
        })
        (root / f".local-ai-hub/agent-os/tasks/{task_id}.json").write_text(
            json.dumps(record), encoding="utf-8",
        )
    snapshots = []

    def observe_snapshot(path):
        snapshots.append(path)
        return "a" * 64

    monkeypatch.setattr(repo_agent_state, "repository_snapshot_id", observe_snapshot)
    state = tmp_path / "state"
    result = rebuild_agent_state_projection(root, state)
    assert result["success"], result
    assert result["rebuilt"]["tasks"] == 3
    assert snapshots == [root.resolve()]
    with closing(sqlite3.connect(state / "agent_state.sqlite")) as con:
        assert con.execute(
            "SELECT DISTINCT json_extract(checkpoint, '$.state_data._agent_task_scope.snapshot_id') "
            "FROM agent_tasks_projection"
        ).fetchall() == [("a" * 64,)]
    # A rewritten record invalidates the inventory, not the original
    # source pin. A changed contract must still bind to current content.
    path = root / ".local-ai-hub/agent-os/tasks/task-projection-page-2.json"
    path.write_text(json.dumps(record, indent=2), encoding="utf-8")
    refreshed = repo_agent_state.ensure_agent_state_projection_current(root, state)
    assert refreshed["success"] and refreshed["rebuilt"]["tasks"] == 3
    assert snapshots == [root.resolve()]
    updated = build_project_task_record(store, {
        "task_id": task_id, "status": "planned",
        "contract": _verified_contract(goal="New goal", acceptance_criteria=("Check the task page",)).to_dict(),
        "checkpoint": {"phase": "", "next_action": "", "blockers": [], "affected_paths": []},
    })
    path.write_text(json.dumps(updated), encoding="utf-8")
    assert repo_agent_state.ensure_agent_state_projection_current(root, state)["success"]
    assert snapshots == [root.resolve(), root.resolve()]


def test_rebuild_projection_from_canonical_git(tmp_path: Path, monkeypatch):
    root = tmp_path / "repo"
    root.mkdir()
    (root / ".local-ai-hub").mkdir()
    project = "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb"
    (root / ".local-ai-hub/project.json").write_text(json.dumps({
        "schema_version": 1, "project_id": project, "mode": "shared",
    }), encoding="utf-8")
    ensure_agent_os_layout(root)
    store = RepoKnowledgeStore(root)

    # 1. Create canonical task
    t_rec = build_project_task_record(store, {
        "task_id": "task-rebuild-1",
        "status": "active",
        "contract": {"goal": "Test rebuild", "description": "", "acceptance_criteria": ["rebuild ok"], "non_goals": [], "constraints": [], "risk_profile": "normal"},
        "checkpoint": {"phase": "testing", "next_action": "verify", "blockers": [], "affected_paths": []},
    })
    (root / ".local-ai-hub/agent-os/tasks/task-rebuild-1.json").write_text(json.dumps(t_rec, indent=2), encoding="utf-8")

    # 2. Create canonical memory
    m_rec = build_project_memory_record(store, {
        "record_id": "mem-rebuild-1",
        "kind": "fact",
        "scope": "project",
        "key": "git_first_principle",
        "value": "Git is the canonical durable owner",
    })
    (root / ".local-ai-hub/agent-os/memory/mem-rebuild-1.json").write_text(json.dumps(m_rec, indent=2), encoding="utf-8")

    # 3. Create canonical incident
    i_rec = build_project_incident_record(store, {
        "incident_id": "inc-rebuild-1",
        "operation_class": "agent",
        "error_class": "ValueError",
        "signature_hash": "deadbeef12345678",
        "state_revision": "release-8.2.0",
        "resolved": True,
        "ignored": True,
        "created_at": 100,
        "updated_at": 200,
        "expires_at": 4_000_000_000,
        "verified_fix": "Applied input sanitization before processing",
    })
    (root / ".local-ai-hub/agent-os/incidents/inc-rebuild-1.json").write_text(json.dumps(i_rec, indent=2), encoding="utf-8")

    # A clean clone has no SQLite database or tables.
    state_dir = tmp_path / "server_state"
    db = state_dir / "agent_state.sqlite"

    res = rebuild_agent_state_projection(root, state_dir)
    assert res["success"]
    assert res["rebuilt"]["tasks"] == 1
    assert res["rebuilt"]["memory"] == 1
    assert res["rebuilt"]["incidents"] == 1

    # Verify queryable from SQLite
    with closing(sqlite3.connect(db)) as con:
        assert con.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='agent_project_projection_records'"
        ).fetchone() is not None
        assert con.execute(
            "SELECT COUNT(*) FROM agent_project_projection_records"
        ).fetchone()[0] == 3
        assert con.execute(
            "SELECT ignored FROM agent_incidents WHERE incident_id='inc-rebuild-1'"
        ).fetchone()[0] == 1
        assert con.execute(
            "SELECT expires_at FROM agent_incidents WHERE incident_id='inc-rebuild-1'"
        ).fetchone()[0] == 4_000_000_000
        assert con.execute(
            "SELECT created_at, updated_at FROM agent_incidents WHERE incident_id='inc-rebuild-1'"
        ).fetchone() == (100, 200)
        assert con.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='agent_project_projection_snapshots'"
        ).fetchone() is not None
        t_row = con.execute("SELECT status, contract FROM agent_tasks_projection WHERE task_id='task-rebuild-1'").fetchone()
        assert t_row is not None
        assert t_row[0] == "active"
        assert json.loads(t_row[1])["goal"] == "Test rebuild"
        assert con.execute(
            "SELECT 1 FROM agent_task_search_grams WHERE task_id='task-rebuild-1' AND gram='reb'"
        ).fetchone() is not None

        m_row = con.execute("SELECT key, value FROM agent_memory_records WHERE record_id='mem-rebuild-1'").fetchone()
        assert m_row is not None
        assert m_row[0] == "git_first_principle"

        i_row = con.execute("SELECT resolved, verified_fix, state_revision FROM agent_incidents WHERE incident_id='inc-rebuild-1'").fetchone()
        assert i_row is not None
        assert i_row == (1, "Applied input sanitization before processing", "release-8.2.0")
        assert i_row[0] == 1
        assert i_row[1] == "Applied input sanitization before processing"
        assert con.execute(
            "SELECT repository_key FROM agent_incidents WHERE incident_id='inc-rebuild-1'"
        ).fetchone()[0] == _incident_scope_key("repository", project)
    assert not (state_dir / "agent_project_projection.sqlite").exists()
    AgentStateStore(db)._preflight_schema_read_only()
    with closing(sqlite3.connect(db)) as con:
        original_generation = con.execute(
            "SELECT generation FROM agent_project_projection_snapshots WHERE repo_root=?",
            (str(root),),
        ).fetchone()[0]

    t_rec["payload"]["status"] = "completed"
    (root / ".local-ai-hub/agent-os/tasks/task-rebuild-1.json").write_text(
        json.dumps(t_rec, indent=2), encoding="utf-8"
    )
    def interrupt_rebuild(_cls, _con, *, task_ids=None):
        raise RuntimeError("simulated projection interruption")

    with monkeypatch.context() as failure:
        failure.setattr(TaskStore, "_backfill_task_search_index", classmethod(interrupt_rebuild))
        with pytest.raises(RuntimeError, match="simulated projection interruption"):
            rebuild_agent_state_projection(root, state_dir)
    with closing(sqlite3.connect(db)) as con:
        assert con.execute(
            "SELECT status FROM agent_tasks_projection WHERE task_id='task-rebuild-1'"
        ).fetchone() == ("active",)
        assert con.execute(
            "SELECT generation FROM agent_project_projection_snapshots WHERE repo_root=?",
            (str(root),),
        ).fetchone() is None  # failed rebuild must not retain a success marker
    updated = ensure_agent_state_projection_current(root, state_dir)
    assert updated["success"] and updated["rebuilt"]["tasks"] == 1
    m_rec["payload"]["key"] = "git_first_principle_updated"
    m_rec["payload"]["value"] = "Git canonical data was reconciled"
    (root / ".local-ai-hub/agent-os/memory/mem-rebuild-1.json").write_text(
        json.dumps(m_rec, indent=2), encoding="utf-8"
    )
    i_rec["payload"]["error_class"] = "OSError"
    i_rec["payload"]["verified_fix"] = "Applied input sanitization before processing and retried once"
    (root / ".local-ai-hub/agent-os/incidents/inc-rebuild-1.json").write_text(
        json.dumps(i_rec, indent=2), encoding="utf-8"
    )
    updated = rebuild_agent_state_projection(root, state_dir)
    assert updated["success"]
    with closing(sqlite3.connect(db)) as con:
        assert con.execute(
            "SELECT status FROM agent_tasks_projection WHERE task_id='task-rebuild-1'"
        ).fetchone() == ("completed",)
        assert con.execute(
            "SELECT key, value, scope_id FROM agent_memory_records WHERE record_id='mem-rebuild-1'"
        ).fetchone() == (
            "git_first_principle_updated",
            json.dumps("Git canonical data was reconciled"),
            project,
        )
        assert con.execute(
            "SELECT error_class, verified_fix FROM agent_incidents WHERE incident_id='inc-rebuild-1'"
        ).fetchone() == (
            "OSError",
            "Applied input sanitization before processing and retried once",
        )


def test_update_migrates_old_projection_ownership_before_runtime_rebuild(tmp_path: Path):
    root = tmp_path / "repo"
    root.mkdir()
    (root / ".local-ai-hub").mkdir()
    project_id = "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb"
    (root / ".local-ai-hub/project.json").write_text(json.dumps({
        "schema_version": 1, "project_id": project_id, "mode": "shared",
    }), encoding="utf-8")
    ensure_agent_os_layout(root)
    task_id = "task-update-projection-cutover"
    contract = _verified_contract(
        goal="Resume old project task",
        acceptance_criteria=["Legacy ownership metadata is imported once during update"],
    )
    state_dir = tmp_path / "state"
    state = AgentStateStore(state_dir / "agent_state.sqlite")
    runtime = TaskStore(state)
    runtime.create(contract, ScopeContext(task_id=task_id), task_id=task_id)

    canonical = build_project_task_record(RepoKnowledgeStore(root), {
        "task_id": task_id,
        "status": "active",
        "contract": contract.to_dict(),
        "checkpoint": {"phase": "work", "next_action": "continue", "blockers": [], "affected_paths": []},
    })
    (root / f".local-ai-hub/agent-os/tasks/{task_id}.json").write_text(
        json.dumps(canonical, indent=2), encoding="utf-8"
    )
    old_projection = state_dir / "agent_project_projection.sqlite"
    with closing(sqlite3.connect(old_projection)) as con:
        con.execute("CREATE TABLE records (repo_root TEXT NOT NULL, record_kind TEXT NOT NULL, record_id TEXT NOT NULL, PRIMARY KEY (repo_root, record_kind, record_id))")
        con.execute("CREATE TABLE snapshots (repo_root TEXT PRIMARY KEY, generation TEXT NOT NULL)")
        con.execute("INSERT INTO records VALUES (?, 'task', ?)", (str(root), task_id))
        con.execute("INSERT INTO snapshots VALUES (?, 'old-generation')", (str(root),))
        con.commit()
    with closing(sqlite3.connect(state.db_path)) as con:
        con.execute("DROP TABLE agent_project_projection_records")
        con.execute("DROP TABLE agent_project_projection_snapshots")
        con.commit()

    migrated = migrate_project_projection_ownership_on_update(state_dir)
    assert migrated["status"] == "migrated"
    with closing(sqlite3.connect(state.db_path)) as con:
        assert con.execute(
            "SELECT 1 FROM agent_project_projection_records WHERE repo_root=? AND record_kind='task' AND record_id=?",
            (str(root), task_id),
        ).fetchone() is not None
        assert con.execute(
            "SELECT 1 FROM agent_project_projection_snapshots WHERE repo_root=?", (str(root),)
        ).fetchone() is None

    rebuilt = rebuild_agent_state_projection(root, state_dir)
    assert rebuilt["success"] is True
    assert runtime.get(task_id, repo_root=str(root)).contract.goal == contract.goal
    old_projection.write_text("corrupt after migration", encoding="utf-8")
    assert migrate_project_projection_ownership_on_update(state_dir)["status"] == "already_migrated"


def test_update_rejects_unrecognized_old_projection_schema_without_marker(tmp_path: Path):
    state_dir = tmp_path / "state"
    state_dir.mkdir()
    old_projection = state_dir / "agent_project_projection.sqlite"
    with closing(sqlite3.connect(old_projection)) as con:
        con.execute("CREATE TABLE records (repo_root TEXT)")
        con.commit()

    with pytest.raises(RepoPlanValidationError, match="schema"):
        migrate_project_projection_ownership_on_update(state_dir)
    assert not (state_dir / "project_projection_ownership_migration_v1.json").exists()


def test_update_invalidates_old_projection_snapshot_without_owned_records(tmp_path: Path):
    state_dir = tmp_path / "state"
    state_dir.mkdir()
    state = AgentStateStore(state_dir / "agent_state.sqlite")
    TaskStore(state)
    root = str((tmp_path / "old-checkout").resolve())
    with closing(sqlite3.connect(state.db_path)) as con:
        con.execute(
            "INSERT INTO agent_project_projection_snapshots VALUES (?, 'stale-generation')", (root,)
        )
        con.commit()
    old_projection = state_dir / "agent_project_projection.sqlite"
    with closing(sqlite3.connect(old_projection)) as con:
        con.execute("CREATE TABLE records (repo_root TEXT NOT NULL, record_kind TEXT NOT NULL, record_id TEXT NOT NULL, PRIMARY KEY (repo_root, record_kind, record_id))")
        con.execute("CREATE TABLE snapshots (repo_root TEXT PRIMARY KEY, generation TEXT NOT NULL)")
        con.execute("INSERT INTO snapshots VALUES (?, 'old-generation')", (root,))
        con.commit()

    migrate_project_projection_ownership_on_update(state_dir)
    with closing(sqlite3.connect(state.db_path)) as con:
        assert con.execute(
            "SELECT 1 FROM agent_project_projection_snapshots WHERE repo_root=?", (root,)
        ).fetchone() is None


def test_update_recreates_local_projection_when_only_old_sidecar_survives(tmp_path: Path):
    state_dir = tmp_path / "state"
    state_dir.mkdir()
    root = str((tmp_path / "repo").resolve())
    old_projection = state_dir / "agent_project_projection.sqlite"
    with closing(sqlite3.connect(old_projection)) as con:
        con.execute("CREATE TABLE records (repo_root TEXT NOT NULL, record_kind TEXT NOT NULL, record_id TEXT NOT NULL, PRIMARY KEY (repo_root, record_kind, record_id))")
        con.execute("CREATE TABLE snapshots (repo_root TEXT PRIMARY KEY, generation TEXT NOT NULL)")
        con.execute("INSERT INTO records VALUES (?, 'task', 'task-old')", (root,))
        con.commit()

    result = migrate_project_projection_ownership_on_update(state_dir)
    assert result["status"] == "migrated"
    with closing(sqlite3.connect(state_dir / "agent_state.sqlite")) as con:
        assert con.execute(
            "SELECT record_id FROM agent_project_projection_records WHERE repo_root=?", (root,)
        ).fetchone() == ("task-old",)


@pytest.mark.parametrize("record_dir,record_name", [
    ("tasks", "task-broken.json"),
    ("memory", "mem-broken.json"),
    ("incidents", "inc-broken.json"),
])
def test_projection_rebuild_rejects_incomplete_canonical_inventory(
    tmp_path: Path, record_dir: str, record_name: str,
):
    root = tmp_path / "repo"
    (root / ".local-ai-hub").mkdir(parents=True)
    (root / ".local-ai-hub/project.json").write_text(json.dumps({
        "schema_version": 1,
        "project_id": "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb",
        "mode": "shared",
    }), encoding="utf-8")
    ensure_agent_os_layout(root)
    (root / ".local-ai-hub/agent-os" / record_dir / record_name).write_text("{broken", encoding="utf-8")
    state_dir = tmp_path / "state"

    result = rebuild_agent_state_projection(root, state_dir)

    assert result["success"] is False
    assert "inventory" in result["error"].lower()
    assert not (state_dir / "agent_state.sqlite").exists()


def test_rebuild_removes_deleted_canonical_records_without_touching_other_projects(tmp_path: Path):
    def make_project(
        name: str, project_id: str, task_id: str,
        memory_id: str | None = None, incident_id: str | None = None,
    ) -> Path:
        root = tmp_path / name
        (root / ".local-ai-hub").mkdir(parents=True)
        (root / ".local-ai-hub/project.json").write_text(
            json.dumps({"schema_version": 1, "project_id": project_id, "mode": "shared"}),
            encoding="utf-8",
        )
        ensure_agent_os_layout(root)
        store = RepoKnowledgeStore(root)
        task = build_project_task_record(store, {
            "task_id": task_id, "status": "planned",
            "contract": {"goal": name, "description": "", "acceptance_criteria": ["works"], "non_goals": [], "constraints": [], "risk_profile": "normal"},
            "checkpoint": {"phase": "planned", "next_action": "run", "blockers": [], "affected_paths": []},
        })
        (root / f".local-ai-hub/agent-os/tasks/{task_id}.json").write_text(json.dumps(task), encoding="utf-8")
        memory_id = memory_id or f"mem-{name}"
        memory = build_project_memory_record(store, {
            "record_id": memory_id, "kind": "fact", "scope": "project", "key": "refund_rule", "value": name,
        })
        (root / f".local-ai-hub/agent-os/memory/{memory_id}.json").write_text(json.dumps(memory), encoding="utf-8")
        incident_id = incident_id or f"inc-{name}"
        incident = build_project_incident_record(store, {
            "incident_id": incident_id, "operation_class": "agent", "error_class": "TimeoutError",
            "signature_hash": "0123456789abcdef", "resolved": False,
        })
        (root / f".local-ai-hub/agent-os/incidents/{incident_id}.json").write_text(json.dumps(incident), encoding="utf-8")
        return root

    project_a = make_project("shop-a", "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb", "task-shop-a")
    project_b = make_project("shop-b", "62a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb", "task-shop-b")
    project_c = make_project("shop-c", "92a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb", "task-shop-a")
    project_d = make_project(
        "shop-d", "82a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb", "task-shop-d", memory_id="mem-shop-a"
    )
    project_e = make_project(
        "shop-e", "72a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb", "task-shop-e", incident_id="inc-shop-a"
    )
    state_dir = tmp_path / "server_state"

    assert rebuild_agent_state_projection(project_a, state_dir)["success"]
    assert rebuild_agent_state_projection(project_b, state_dir)["success"]
    task_db = state_dir / "agent_state.sqlite"
    runtime_checkpoint = {
        "phase": "working",
        "next_action": "continue active runtime task",
        "blockers": [],
        "affected_paths": [],
        "state_data": {"_agent_task_scope": {"version": 2, "repo_root": str(project_a)}},
    }
    with closing(sqlite3.connect(task_db)) as con:
        con.execute(
            """INSERT INTO agent_tasks_projection (
                task_id, status, owner, lease_id, contract, context, checkpoint, receipts,
                heartbeat_expires_at, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                "runtime-task-shop-a", "active", "codex", "lease-active",
                json.dumps({"goal": "runtime task"}), "{}", json.dumps(runtime_checkpoint),
                "[]", 0, 10, 10,
            ),
        )
        con.commit()
    collision = rebuild_agent_state_projection(project_c, state_dir)
    assert collision["success"] is False
    assert "another repository" in collision["error"]
    assert rebuild_agent_state_projection(project_d, state_dir)["success"] is False
    assert rebuild_agent_state_projection(project_e, state_dir)["success"] is False

    with closing(sqlite3.connect(state_dir / "agent_state.sqlite")) as con:
        assert con.execute(
            "SELECT contract FROM agent_tasks_projection WHERE task_id='task-shop-a'"
        ).fetchone()[0].find("shop-a") >= 0

    for path in (project_a / ".local-ai-hub/agent-os").rglob("*.json"):
        path.unlink()
    rebuilt = rebuild_agent_state_projection(project_a, state_dir)
    assert rebuilt["success"]
    assert rebuilt["rebuilt"] == {"tasks": 0, "memory": 0, "incidents": 0}

    with closing(sqlite3.connect(state_dir / "agent_state.sqlite")) as con:
        assert con.execute("SELECT task_id FROM agent_tasks_projection ORDER BY task_id").fetchall() == [
            ("runtime-task-shop-a",), ("task-shop-b",)
        ]
        assert con.execute("SELECT record_id FROM agent_memory_records ORDER BY record_id").fetchall() == [("mem-shop-b",)]
        assert con.execute("SELECT incident_id FROM agent_incidents ORDER BY incident_id").fetchall() == [("inc-shop-b",)]


def test_projection_keeps_a_same_project_runtime_task_without_blocking_the_page(tmp_path: Path):
    root = tmp_path / "master"
    ensure_agent_os_layout(root)
    project_id = str(uuid.uuid4())
    (root / ".local-ai-hub/project.json").write_text(json.dumps({
        "schema_version": 1, "project_id": project_id, "mode": "shared",
    }), encoding="utf-8")
    store = RepoKnowledgeStore(root)
    for task_id in ("retained-runtime", "new-git-task"):
        row = build_project_task_record(store, {
            "task_id": task_id, "status": "planned",
            "contract": _verified_contract(goal="Repository task", acceptance_criteria=("Load task",)).to_dict(),
            "checkpoint": {"phase": "", "next_action": "", "blockers": [], "affected_paths": []},
        })
        (root / f".local-ai-hub/agent-os/tasks/{task_id}.json").write_text(json.dumps(row), encoding="utf-8")

    state = tmp_path / "state"
    state.mkdir()
    db = state / "agent_state.sqlite"
    TaskStore(AgentStateStore(db))
    scope = {
        "version": 4, "project_id": project_id, "repo_root": str((tmp_path / "other-checkout").resolve()),
        "worktree_id": "existing-worktree", "snapshot_id": "f" * 64,
    }
    checkpoint = json.dumps({"state_data": {"_agent_task_scope": scope}, "next_action": "keep local draft"})
    contract = json.dumps({"goal": "Keep the local task"})
    context = json.dumps({"session_id": "keep-local-session"})
    with closing(sqlite3.connect(db)) as con:
        con.execute(
            """INSERT INTO agent_tasks_projection
            (task_id, status, owner, lease_id, contract, context, checkpoint, receipts,
             heartbeat_expires_at, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            ("retained-runtime", "active", "codex", "local-lease", contract, context, checkpoint, "[]", 0, 10, 10),
        )
        con.commit()

    result = ensure_agent_state_projection_current(root, state)
    assert result["success"], result
    assert result["rebuilt"]["tasks"] == 1
    assert result["retained_runtime_tasks"] == 1
    with closing(sqlite3.connect(db)) as con:
        assert con.execute(
            "SELECT status, lease_id, contract, context, checkpoint FROM agent_tasks_projection WHERE task_id='retained-runtime'"
        ).fetchone() == ("active", "local-lease", contract, context, checkpoint)
        assert con.execute(
            "SELECT record_id FROM agent_project_projection_records WHERE record_kind='task'"
        ).fetchall() == [("new-git-task",)]


def test_projection_rebuild_fails_closed_on_unmarked_memory_and_incident_collisions(tmp_path: Path):
    def make_project(name: str, *, memory_id: str | None = None, incident_id: str | None = None) -> Path:
        root = tmp_path / name
        local = root / ".local-ai-hub"
        local.mkdir(parents=True)
        project_id = str(uuid.uuid5(uuid.NAMESPACE_URL, name))
        local.joinpath("project.json").write_text(
            json.dumps({"schema_version": 1, "project_id": project_id, "mode": "shared"}),
            encoding="utf-8",
        )
        ensure_agent_os_layout(root)
        store = RepoKnowledgeStore(root)
        if memory_id:
            memory = build_project_memory_record(store, {
                "record_id": memory_id, "kind": "fact", "scope": "project",
                "key": "business_rule", "value": "canonical value",
            })
            (root / f".local-ai-hub/agent-os/memory/{memory_id}.json").write_text(
                json.dumps(memory), encoding="utf-8"
            )
        if incident_id:
            incident = build_project_incident_record(store, {
                "incident_id": incident_id, "operation_class": "agent",
                "error_class": "TimeoutError", "signature_hash": "0123456789abcdef",
                "redacted_message": "canonical timeout", "resolved": False,
            })
            (root / f".local-ai-hub/agent-os/incidents/{incident_id}.json").write_text(
                json.dumps(incident), encoding="utf-8"
            )
        return root

    memory_root = make_project("memory-collision", memory_id="shared-memory-id")
    memory_state = tmp_path / "memory-state"
    assert rebuild_agent_state_projection(memory_root, memory_state)["success"]
    memory_project_id = str(uuid.uuid5(uuid.NAMESPACE_URL, "memory-collision"))
    memory_provenance = json.dumps({"_agent_project_scope": {
        "repo_root": str(memory_root), "project_id": memory_project_id
    }})
    with closing(sqlite3.connect(memory_state / "agent_state.sqlite")) as con:
        con.execute("DELETE FROM agent_project_projection_records WHERE record_kind='memory' AND record_id='shared-memory-id'")
        con.commit()
        con.execute(
            """INSERT OR REPLACE INTO agent_memory_records (
                record_id, kind, scope, scope_id, key, value, status, confidence,
                source, evidence_ids, sensitivity, contradicts_record_id,
                supersedes_record_id, quarantine_reason, provenance, created_at,
                updated_at, expires_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            ("shared-memory-id", "fact", "project", memory_project_id, "business_rule",
             "runtime value", "active", 1.0, "codex", "[]", "internal", "", "", "",
             memory_provenance, 1.0, 1.0, None),
        )
        con.commit()

    memory_result = rebuild_agent_state_projection(memory_root, memory_state)
    assert memory_result["success"] is False
    assert "unmarked runtime state" in memory_result["error"]
    with closing(sqlite3.connect(memory_state / "agent_state.sqlite")) as con:
        assert con.execute(
            "SELECT value FROM agent_memory_records WHERE record_id='shared-memory-id'"
        ).fetchone() == ("runtime value",)

    incident_id = str(uuid.uuid5(uuid.NAMESPACE_URL, "shared-incident-id"))
    incident_root = make_project("incident-collision", incident_id=incident_id)
    incident_state = tmp_path / "incident-state"
    assert rebuild_agent_state_projection(incident_root, incident_state)["success"]
    incident_key = _incident_scope_key("repository", str(incident_root.resolve()))
    with closing(sqlite3.connect(incident_state / "agent_state.sqlite")) as con:
        con.execute("DELETE FROM agent_project_projection_records WHERE record_kind='incident' AND record_id=?", (incident_id,))
        con.commit()
        con.execute(
            """INSERT OR REPLACE INTO agent_incidents (
                incident_id, operation_class, error_class, signature_hash, resolved,
                redacted_message, root_cause, verified_fix, confidence,
                affected_paths, created_at, updated_at, state_revision, attempts,
                evidence_ids, repository_key, ignored, expires_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (incident_id, "agent", "TimeoutError", "fedcba9876543210", 0,
             "runtime incident", "", "", 0.5, "[]", 1.0, 1.0, "1", 1, "[]",
             incident_key, 0, None),
        )
        con.commit()

    incident_result = rebuild_agent_state_projection(incident_root, incident_state)
    assert incident_result["success"] is False
    assert "unmarked runtime state" in incident_result["error"]
    with closing(sqlite3.connect(incident_state / "agent_state.sqlite")) as con:
        assert con.execute(
            "SELECT signature_hash, redacted_message FROM agent_incidents WHERE incident_id=?",
            (incident_id,),
        ).fetchone() == ("fedcba9876543210", "runtime incident")


def test_projection_rebuild_cli_works_for_a_clean_project(tmp_path: Path):
    root = tmp_path / "clean-repo"
    local = root / ".local-ai-hub"
    local.mkdir(parents=True)
    (local / "project.json").write_text(
        json.dumps({"schema_version": 1, "project_id": "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb", "mode": "shared"}),
        encoding="utf-8",
    )
    ensure_agent_os_layout(root)
    state_dir = tmp_path / "hub-state"
    config = tmp_path / "config.toml"
    # load_config prefers defaults beside the test's source-checkout root
    # before falling back to package data.
    repo_config = Path(__file__).resolve().parents[1] / "defaults.toml"
    config_text = repo_config.read_text(encoding="utf-8")
    config_text, replacements = re.subn(
        r'(?m)^state_dir\s*=.*$',
        f'state_dir = "{state_dir.as_posix()}"',
        config_text,
        count=1,
    )
    assert replacements == 1
    config.write_text(config_text, encoding="utf-8")
    command = [
        sys.executable, str(Path(__file__).parents[1] / "tools" / "hubctl.py"),
        "knowledge", "projection-rebuild", "--root", str(root), "--config", str(config),
    ]
    result = subprocess.run(command, capture_output=True, text=True, check=False, timeout=20)
    assert result.returncode == 0, result.stderr
    payload = json.loads(result.stdout)
    assert payload["success"] is True
    assert payload["rebuilt"] == {"tasks": 0, "memory": 0, "incidents": 0}


def test_same_project_projection_survives_checkout_relocation(tmp_path: Path):
    project_id = "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb"
    original = tmp_path / "old-checkout"
    local = original / ".local-ai-hub"
    local.mkdir(parents=True)
    (local / "project.json").write_text(
        json.dumps({"schema_version": 1, "project_id": project_id, "mode": "shared"}),
        encoding="utf-8",
    )
    ensure_agent_os_layout(original)
    store = RepoKnowledgeStore(original)
    task = build_project_task_record(store, {
        "task_id": "task-relocated-project",
        "status": "planned",
        "contract": {
            "goal": "Survive checkout relocation",
            "description": "",
            "acceptance_criteria": ["same project loads at a new path"],
            "non_goals": [],
            "constraints": [],
            "risk_profile": "normal",
        },
        "checkpoint": {"phase": "planned", "next_action": "run", "blockers": [], "affected_paths": []},
    })
    (local / "agent-os/tasks/task-relocated-project.json").write_text(
        json.dumps(task), encoding="utf-8"
    )
    memory = build_project_memory_record(store, {
        "record_id": "memory-relocated-project",
        "kind": "fact",
        "scope": "project",
        "key": "checkout_rule",
        "value": "Canonical project records follow project_id across checkout paths",
    })
    (local / "agent-os/memory/memory-relocated-project.json").write_text(
        json.dumps(memory), encoding="utf-8"
    )
    incident = build_project_incident_record(store, {
        "incident_id": "incident-relocated-project",
        "operation_class": "agent",
        "error_class": "TimeoutError",
        "signature_hash": "0123456789abcdef",
        "resolved": False,
    })
    (local / "agent-os/incidents/incident-relocated-project.json").write_text(
        json.dumps(incident), encoding="utf-8"
    )
    relocated = tmp_path / "new-checkout"
    shutil.copytree(original, relocated)
    state_dir = tmp_path / "shared-hub-state"

    first = rebuild_agent_state_projection(original, state_dir)
    second = rebuild_agent_state_projection(relocated, state_dir)

    assert first["success"] is True
    assert second["success"] is True, second
    relocated_again = tmp_path / "second-relocation"
    shutil.copytree(relocated, relocated_again)
    third = rebuild_agent_state_projection(relocated_again, state_dir)
    assert third["success"] is True, third
    divergent = tmp_path / "divergent-checkout"
    shutil.copytree(original, divergent)
    divergent_task_path = divergent / ".local-ai-hub/agent-os/tasks/task-relocated-project.json"
    divergent_task = json.loads(divergent_task_path.read_text(encoding="utf-8"))
    divergent_task["payload"]["contract"]["goal"] = "Conflicting branch edit"
    divergent_task_path.write_text(json.dumps(divergent_task), encoding="utf-8")
    conflict = rebuild_agent_state_projection(divergent, state_dir)
    assert conflict["success"] is False
    assert "Conflicting task revision across checkouts" in conflict["error"]
    with closing(sqlite3.connect(state_dir / "agent_state.sqlite")) as con:
        row = con.execute(
            "SELECT checkpoint FROM agent_tasks_projection WHERE task_id=?",
            ("task-relocated-project",),
        ).fetchone()
    assert row is not None
    scope = json.loads(row[0])["state_data"]["_agent_task_scope"]
    assert scope["project_id"] == project_id
    assert scope["repo_root"] == str(relocated_again.resolve())
    with closing(sqlite3.connect(state_dir / "agent_state.sqlite")) as con:
        assert con.execute(
            "SELECT COUNT(*) FROM agent_memory_records WHERE record_id=?",
            ("memory-relocated-project",),
        ).fetchone()[0] == 1
        assert con.execute(
            "SELECT repository_key FROM agent_incidents WHERE incident_id=?",
            ("incident-relocated-project",),
        ).fetchone()[0] == _incident_scope_key("repository", project_id)

    # A stale checkout cannot delete a record still owned by the relocated root.
    (local / "agent-os/tasks/task-relocated-project.json").unlink()
    (local / "agent-os/memory/memory-relocated-project.json").unlink()
    (local / "agent-os/incidents/incident-relocated-project.json").unlink()
    assert rebuild_agent_state_projection(original, state_dir)["success"] is True
    with closing(sqlite3.connect(state_dir / "agent_state.sqlite")) as con:
        assert con.execute(
            "SELECT COUNT(*) FROM agent_tasks_projection WHERE task_id=?",
            ("task-relocated-project",),
        ).fetchone()[0] == 1
        assert con.execute(
            "SELECT COUNT(*) FROM agent_memory_records WHERE record_id=?",
            ("memory-relocated-project",),
        ).fetchone()[0] == 1
        assert con.execute(
            "SELECT COUNT(*) FROM agent_incidents WHERE incident_id=?",
            ("incident-relocated-project",),
        ).fetchone()[0] == 1


def test_linked_worktree_reads_same_canonical_project_task(tmp_path: Path):
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-b", "main", str(repo)], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.name", "Test"], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.email", "test@example.invalid"], check=True)
    local = repo / ".local-ai-hub"
    local.mkdir()
    project_id = "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb"
    (local / "project.json").write_text(json.dumps({
        "schema_version": 1, "project_id": project_id, "mode": "shared",
    }), encoding="utf-8")
    ensure_agent_os_layout(repo)
    task = build_project_task_record(RepoKnowledgeStore(repo), {
        "task_id": "task-linked-worktree",
        "status": "planned",
        "contract": {
            "goal": "Use canonical project task from linked worktree",
            "description": "",
            "acceptance_criteria": ["both roots can read the project task"],
            "non_goals": [],
            "constraints": [],
            "risk_profile": "normal",
        },
        "checkpoint": {"phase": "planned", "next_action": "run", "blockers": [], "affected_paths": []},
    })
    (local / "agent-os/tasks/task-linked-worktree.json").write_text(json.dumps(task), encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", ".local-ai-hub"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-m", "add canonical task"], check=True, capture_output=True)
    linked = tmp_path / "linked-worktree"
    subprocess.run(
        ["git", "-C", str(repo), "worktree", "add", "-b", "agent-two", str(linked), "main"],
        check=True,
        capture_output=True,
    )
    state_dir = tmp_path / "hub-state"

    assert rebuild_agent_state_projection(repo, state_dir)["success"] is True
    assert rebuild_agent_state_projection(linked, state_dir)["success"] is True
    store = TaskStore(AgentStateStore(state_dir / "agent_state.sqlite"))
    assert [item.task_id for item in store.list_tasks(repo_root=str(repo)).tasks] == ["task-linked-worktree"]
    assert [item.task_id for item in store.list_tasks(repo_root=str(linked)).tasks] == ["task-linked-worktree"]


def test_task_reads_rebuild_projection_after_branch_switch(tmp_path: Path):
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-b", "main", str(repo)], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.name", "Test"], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.email", "test@example.invalid"], check=True)
    hub = repo / ".local-ai-hub"
    hub.mkdir()
    (hub / ".gitignore").write_text("local/\n", encoding="utf-8")
    project_id = "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb"
    (hub / "project.json").write_text(json.dumps({
        "schema_version": 1, "project_id": project_id, "mode": "shared",
    }), encoding="utf-8")
    ensure_agent_os_layout(repo)
    subprocess.run(["git", "add", ".local-ai-hub"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "project identity"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "branch", "without-task"], cwd=repo, check=True, capture_output=True)

    task = build_project_task_record(RepoKnowledgeStore(repo), {
        "task_id": "task-branch-snapshot",
        "status": "planned",
        "contract": {
            "goal": "Stay scoped to the selected branch",
            "description": "",
            "acceptance_criteria": ["stale branch tasks disappear after checkout"],
            "non_goals": [], "constraints": [], "risk_profile": "normal",
        },
        "checkpoint": {"phase": "planned", "next_action": "run", "blockers": [], "affected_paths": []},
    })
    task_path = hub / "agent-os/tasks/task-branch-snapshot.json"
    task_path.write_text(json.dumps(task) + "\n", encoding="utf-8")
    subprocess.run(["git", "add", ".local-ai-hub/agent-os/tasks"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "publish project task"], cwd=repo, check=True, capture_output=True)

    store = TaskStore(AgentStateStore(tmp_path / "state" / "agent_state.sqlite"))
    runtime_task = store.create(
        _verified_contract(goal="Branch-bound runtime work", acceptance_criteria=["Work remains scoped to the selected branch"]),
        ScopeContext(task_id="task-runtime-branch-snapshot"),
        task_id="task-runtime-branch-snapshot",
        repo_root=str(repo),
    )
    assert not (tmp_path / "state" / "agent_project_projection.sqlite").exists()
    with closing(sqlite3.connect(tmp_path / "state" / "agent_state.sqlite")) as con:
        assert con.execute(
            "SELECT 1 FROM agent_project_projection_records WHERE repo_root=? AND record_kind='task' AND record_id=?",
            (str(repo), runtime_task.task_id),
        ).fetchone() is not None
    assert {item.task_id for item in store.list_tasks(repo_root=str(repo)).tasks} == {
        "task-branch-snapshot", runtime_task.task_id,
    }

    subprocess.run(["git", "switch", "without-task"], cwd=repo, check=True, capture_output=True)
    assert store.get("task-branch-snapshot", repo_root=str(repo)) is None
    assert store.get(runtime_task.task_id, repo_root=str(repo)) is not None
    subprocess.run(["git", "switch", "main"], cwd=repo, check=True, capture_output=True)
    assert store.get(runtime_task.task_id, repo_root=str(repo)) is not None

    # Reuse one live TaskStore across rapid checkout churn. Branch-owned records
    # must follow the selected snapshot; the uncommitted local task stays visible.
    for _ in range(12):
        subprocess.run(["git", "switch", "without-task"], cwd=repo, check=True, capture_output=True)
        assert store.get("task-branch-snapshot", repo_root=str(repo)) is None
        assert store.get(runtime_task.task_id, repo_root=str(repo)) is not None
        subprocess.run(["git", "switch", "main"], cwd=repo, check=True, capture_output=True)
        assert store.get("task-branch-snapshot", repo_root=str(repo)) is not None
        assert store.get(runtime_task.task_id, repo_root=str(repo)) is not None


def test_old_task_attempt_cannot_write_after_head_changes(tmp_path: Path, monkeypatch):
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-b", "main", str(repo)], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.name", "Test"], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.email", "test@example.invalid"], check=True)
    hub = repo / ".local-ai-hub"
    hub.mkdir()
    (hub / ".gitignore").write_text("local/\n", encoding="utf-8")
    (repo / "service.py").write_text("VALUE = 1\n", encoding="utf-8")
    (hub / "project.json").write_text(json.dumps({
        "schema_version": 1, "project_id": "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb", "mode": "shared",
    }), encoding="utf-8")
    ensure_agent_os_layout(repo)
    subprocess.run(["git", "-C", str(repo), "add", ".local-ai-hub", "service.py"], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "--quiet", "-m", "project identity"], check=True)

    store = TaskStore(AgentStateStore(tmp_path / "state" / "agent_state.sqlite"))
    task = store.create(
        _verified_contract(goal="Change branch safely", acceptance_criteria=["old work cannot write to new HEAD"]),
        ScopeContext(task_id="task-head-fence"), task_id="task-head-fence", repo_root=str(repo),
    )
    subprocess.run(["git", "-C", str(repo), "add", ".local-ai-hub/agent-os/tasks"], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "--quiet", "-m", "publish task"], check=True)
    assert store.get(task.task_id, repo_root=str(repo)) is not None
    task = store.transition(
        task.task_id, TaskStatus.ACTIVE, reason="start work", actor="agent-a",
        idempotency_key="start-before-checkout",
    )
    source = repo / "service.py"
    source.write_text("VALUE = 2\n", encoding="utf-8")
    with pytest.raises(ConcurrentTaskUpdateError, match="repository snapshot changed"):
        store.transition(
            task.task_id, TaskStatus.VERIFYING, reason="late worker after IDE edit", actor="agent-a",
            idempotency_key="late-worker-after-dirty-source",
        )
    source.write_text("VALUE = 1\n", encoding="utf-8")

    subprocess.run(["git", "-C", str(repo), "switch", "-c", "new-head"], check=True, capture_output=True)
    (repo / "unrelated.txt").write_text("new snapshot\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "unrelated.txt"], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "--quiet", "-m", "advance snapshot"], check=True)

    from local_ai_hub import http_api_identity, http_server
    from local_ai_hub.project_identity import repository_snapshot_id

    local_task = store.get(task.task_id)
    assert local_task is not None
    local_scope = local_task.checkpoint.state_data["_agent_task_scope"]
    assert local_scope["repo_root"] == str(repo)
    assert local_scope["snapshot_id"] != repository_snapshot_id(repo)

    monkeypatch.setattr(http_server, "APP", SimpleNamespace(
        agent_tasks=store, _strict_root_path=lambda value: str(Path(value).resolve()),
    ))
    assert str(http_api_identity.services_module._strict_root_path(str(repo))) == local_scope["repo_root"]

    class Handler(http_api_identity.HttpIdentityMixin):
        response = None

        def _send(self, status, body):
            self.response = (status, body)

    handler = Handler()
    handler.command = "POST"
    assert handler._request_task(task.task_id, str(repo)) is None
    assert handler.response[0] == 409
    assert handler.response[1]["error_code"] == "task_snapshot_conflict"
    with pytest.raises(ConcurrentTaskUpdateError, match="repository snapshot changed"):
        store.transition(
            task.task_id, TaskStatus.VERIFYING, reason="late worker update", actor="agent-a",
            idempotency_key="late-worker-after-checkout",
        )
    subprocess.run(["git", "-C", str(repo), "switch", "main"], check=True, capture_output=True)
    refreshed = store.get(task.task_id, repo_root=str(repo))
    assert refreshed is not None and refreshed.status is TaskStatus.ACTIVE
    canonical_task = repo / ".local-ai-hub" / "agent-os" / "tasks" / f"{task.task_id}.json"
    canonical_record = json.loads(canonical_task.read_text(encoding="utf-8"))
    canonical_record["payload"]["contract"]["goal"] = "Human corrected task goal"
    canonical_task.write_text(json.dumps(canonical_record, sort_keys=True) + "\n", encoding="utf-8")
    with pytest.raises(ConcurrentTaskUpdateError, match="changed in Git; reload"):
        store.transition(
            task.task_id, TaskStatus.VERIFYING, reason="stale worker after direct JSON edit", actor="agent-a",
            idempotency_key="late-worker-after-direct-json-edit",
        )
    refreshed = store.get(task.task_id, repo_root=str(repo))
    assert refreshed is not None and refreshed.contract.goal == "Human corrected task goal"
    updated = store.transition(
        task.task_id, TaskStatus.VERIFYING, reason="revalidated on current HEAD", actor="agent-a",
        idempotency_key="revalidated-worker-update",
    )
    assert updated.status is TaskStatus.VERIFYING


def test_repository_snapshot_tracks_dirty_sources_but_not_agent_state(tmp_path: Path):
    from local_ai_hub.project_identity import repository_snapshot_id

    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-b", "main", str(repo)], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.name", "Test"], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.email", "test@example.invalid"], check=True)
    source = repo / "service.py"
    source.write_text("VALUE = 1\n", encoding="utf-8")
    agent_state = repo / ".local-ai-hub" / "agent-os" / "tasks" / "task.json"
    agent_state.parent.mkdir(parents=True)
    agent_state.write_text("{}\n", encoding="utf-8")
    plan_state = repo / ".local-ai-hub" / "plans" / "plan.json"
    plan_state.parent.mkdir(parents=True)
    plan_state.write_text("{}\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "."], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "--quiet", "-m", "initial"], check=True)

    baseline = repository_snapshot_id(repo)
    agent_state.write_text('{"status":"active"}\n', encoding="utf-8")
    assert repository_snapshot_id(repo) == baseline
    plan_state.write_text('{"status":"in_progress"}\n', encoding="utf-8")
    assert repository_snapshot_id(repo) == baseline
    serena_metadata = repo / ".serena" / "project.yml"
    serena_metadata.parent.mkdir()
    serena_metadata.write_text("language_servers: []\n", encoding="utf-8")
    assert repository_snapshot_id(repo) == baseline
    (repo / "agent_project_projection.sqlite").write_bytes(b"local projection")
    assert repository_snapshot_id(repo) == baseline
    source.write_text("VALUE = 2\n", encoding="utf-8")
    assert repository_snapshot_id(repo) != baseline

    source.write_text("VALUE = 1\n", encoding="utf-8")
    assert repository_snapshot_id(repo) == baseline
    untracked_source = repo / "new_module.py"
    untracked_source.write_text("VALUE = 3\n", encoding="utf-8")
    untracked_snapshot = repository_snapshot_id(repo)
    assert untracked_snapshot != baseline
    untracked_source.write_text("VALUE = 4\n", encoding="utf-8")
    assert repository_snapshot_id(repo) != untracked_snapshot
    subprocess.run(["git", "-C", str(repo), "add", ".serena/project.yml"], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "--quiet", "-m", "track Serena config"], check=True)
    tracked_serena_snapshot = repository_snapshot_id(repo)
    serena_metadata.write_text("language_servers: [python]\n", encoding="utf-8")
    assert repository_snapshot_id(repo) != tracked_serena_snapshot


def test_repository_snapshot_tracks_unborn_checkout_sources(tmp_path: Path):
    from local_ai_hub.project_identity import repository_snapshot_id

    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-b", "main", str(repo)], check=True, capture_output=True)
    source = repo / "service.py"
    source.write_text("VALUE = 1\n", encoding="utf-8")
    before = repository_snapshot_id(repo)
    source.write_text("VALUE = 2\n", encoding="utf-8")
    assert repository_snapshot_id(repo) != before


def test_shared_task_checkpoint_is_git_canonical_across_state_dirs_without_head_change(tmp_path: Path):
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-b", "main", str(repo)], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.name", "Test"], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.email", "test@example.invalid"], check=True)
    control = repo / ".local-ai-hub"
    control.mkdir()
    (control / ".gitignore").write_text("local/\n", encoding="utf-8")
    project_id = "f008c4d5-3391-4dcf-9630-20ed06f86c04"
    (control / "project.json").write_text(json.dumps({
        "schema_version": 1, "project_id": project_id, "mode": "shared",
    }), encoding="utf-8")
    ensure_agent_os_layout(repo)
    subprocess.run(["git", "-C", str(repo), "add", ".local-ai-hub"], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "--quiet", "-m", "project identity"], check=True)
    initial_head = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "HEAD"], check=True, capture_output=True,
        text=True,
    ).stdout.strip()

    agent_a = TaskStore(AgentStateStore(tmp_path / "agent-a" / "agent_state.sqlite"))
    agent_b = TaskStore(AgentStateStore(tmp_path / "agent-b" / "agent_state.sqlite"))
    task_id = "task-shared-checkpoint"
    contract = _verified_contract(
        goal="Reconcile billing retries",
        acceptance_criteria=["One charge per request key"],
    )
    created = agent_a.create(
        contract, ScopeContext(task_id=task_id), task_id=task_id, repo_root=str(repo),
    )
    assert created.task_id == task_id
    stale_agent_b = agent_b.get(task_id, repo_root=str(repo))
    assert stale_agent_b.checkpoint.next_action == ""

    updated_checkpoint = TaskCheckpoint(
        phase="verification", next_action="run duplicate-charge scenario",
        affected_paths=("src/billing.py",),
    )
    agent_a.checkpoint(task_id, updated_checkpoint)

    stale_updated = replace(
        stale_agent_b,
        checkpoint=replace(
            stale_agent_b.checkpoint, phase="planning", next_action="overwrite stale progress",
        ),
    )
    with pytest.raises(ConcurrentTaskUpdateError):
        agent_b._commit_update(
            stale_agent_b, stale_updated,
            AgentEvent.create(
                f"task:{task_id}", "task.checkpoint",
                {"phase": "planning", "next_action": "overwrite stale progress"},
                actor="agent-b",
            ),
        )

    canonical = RepoKnowledgeStore(repo).get("task", task_id, verify_sources=False)["record"]
    assert canonical["payload"]["checkpoint"]["phase"] == "verification"
    assert canonical["payload"]["checkpoint"]["next_action"] == "run duplicate-charge scenario"
    assert "repo_root" not in json.dumps(canonical)
    assert agent_b.get(task_id, repo_root=str(repo)).checkpoint.next_action == "run duplicate-charge scenario"
    assert subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "HEAD"], check=True, capture_output=True,
        text=True,
    ).stdout.strip() == initial_head
    assert subprocess.run(["git", "-C", str(repo), "diff", "--cached", "--quiet"]).returncode == 0


def test_completed_canonical_task_publishes_only_redacted_verification(tmp_path: Path):
    from local_ai_hub.agent_verification import VerificationReceipt, VerificationStore
    from local_ai_hub.project_identity import repository_snapshot_id

    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-b", "main", str(repo)], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.name", "Test"], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.email", "test@example.invalid"], check=True)
    control = repo / ".local-ai-hub"
    control.mkdir()
    (control / ".gitignore").write_text("local/\n", encoding="utf-8")
    (control / "project.json").write_text(json.dumps({
        "schema_version": 1, "project_id": "5898d745-351f-4092-97e0-2edbfe70db28", "mode": "shared",
    }), encoding="utf-8")
    ensure_agent_os_layout(repo)
    subprocess.run(["git", "-C", str(repo), "add", ".local-ai-hub"], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "--quiet", "-m", "project identity"], check=True)

    state = AgentStateStore(tmp_path / "state" / "agent_state.sqlite3")
    tasks = TaskStore(state)
    task = tasks.create(
        _verified_contract(goal="Resolve finding f-123456789012345678901234", acceptance_criteria=["Recheck current source"]),
        ScopeContext(task_id="task-remediation-proof"), task_id="task-remediation-proof", repo_root=str(repo),
    )
    verifier = VerificationStore(state, task_store=tasks)
    revision = "a" * 40
    receipt = VerificationReceipt.create(
        task.task_id, "Recheck current source", evidence_id="private-evidence",
        command_id="private-command", owner="agent", repository_revision=revision, evidence_type="test",
    )
    verifier.record(receipt)
    current = tasks.get(task.task_id, repo_root=str(repo))
    assert current is not None
    updated = replace(current, status=TaskStatus.COMPLETED)
    tasks.verification_store = verifier
    source_snapshot = repository_snapshot_id(repo)
    tasks._publish_project_task_update(
        current, updated,
        AgentEvent.create(f"task:{task.task_id}", "task.transitioned", {"to_status": "completed"}, actor="agent"),
        str(repo),
    )

    canonical = RepoKnowledgeStore(repo).get("task", task.task_id, verify_sources=False)["record"]
    summary = canonical["payload"]["historical_verification"]
    assert summary == [{
        "criterion_digest": hashlib.sha256(b"Recheck current source").hexdigest(),
        "revision_digest": hashlib.sha256(revision.encode()).hexdigest(),
        "source_snapshot_digest": source_snapshot,
        "evidence_type": "test", "reported_pass": True,
    }]
    serialized = json.dumps(canonical)
    assert receipt.receipt_id not in serialized
    assert "private-evidence" not in serialized and "private-command" not in serialized
    assert canonical["payload"]["historical_verification"][0]["source_snapshot_digest"] == source_snapshot

    waived = tasks.create(
        _verified_contract(goal="Waived task", acceptance_criteria=["Waived criterion"]),
        ScopeContext(task_id="task-waived-proof"), task_id="task-waived-proof", repo_root=str(repo),
    )
    waived_current = tasks.get(waived.task_id, repo_root=str(repo))
    assert waived_current is not None
    waived_checkpoint = replace(
        waived_current.checkpoint,
        state_data={**waived_current.checkpoint.state_data, "completion_waiver": {"consent": True}},
    )
    waived_updated = replace(waived_current, status=TaskStatus.COMPLETED, checkpoint=waived_checkpoint)
    tasks._publish_project_task_update(
        waived_current, waived_updated,
        AgentEvent.create(f"task:{waived.task_id}", "task.transitioned", {"to_status": "completed"}, actor="agent"),
        str(repo),
    )
    waived_record = RepoKnowledgeStore(repo).get("task", waived.task_id, verify_sources=False)["record"]
    assert "historical_verification" not in waived_record["payload"]


def test_concurrent_same_checkout_agents_cannot_overwrite_shared_checkpoint(tmp_path: Path):
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-b", "main", str(repo)], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.name", "Test"], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.email", "test@example.invalid"], check=True)
    control = repo / ".local-ai-hub"
    control.mkdir()
    (control / ".gitignore").write_text("local/\n", encoding="utf-8")
    (control / "project.json").write_text(json.dumps({
        "schema_version": 1,
        "project_id": "9caf2080-c985-4a4b-9acd-b1ce9e18bc4c",
        "mode": "shared",
    }), encoding="utf-8")
    ensure_agent_os_layout(repo)
    subprocess.run(["git", "-C", str(repo), "add", ".local-ai-hub"], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "--quiet", "-m", "project identity"], check=True)

    task_id = "task-concurrent-checkpoint"
    agent_a = TaskStore(AgentStateStore(tmp_path / "agent-a" / "agent_state.sqlite"))
    agent_b = TaskStore(AgentStateStore(tmp_path / "agent-b" / "agent_state.sqlite"))
    agent_a.create(
        _verified_contract(goal="Coordinate offline work", acceptance_criteria=["Conflicts remain visible"]),
        ScopeContext(task_id=task_id), task_id=task_id, repo_root=str(repo),
    )
    current_a = agent_a.get(task_id, repo_root=str(repo))
    current_b = agent_b.get(task_id, repo_root=str(repo))
    assert current_a is not None and current_b is not None
    start = Barrier(2)

    def update(store: TaskStore, current, phase: str, actor: str) -> str:
        updated = replace(
            current,
            checkpoint=replace(current.checkpoint, phase=phase, next_action=f"{actor} progress"),
        )
        event = AgentEvent.create(
            f"task:{task_id}", "task.checkpoint",
            {"phase": phase, "next_action": f"{actor} progress"}, actor=actor,
        )
        start.wait(timeout=5)
        try:
            store._commit_update(current, updated, event)
            return "committed"
        except ConcurrentTaskUpdateError:
            return "conflict"
        except TaskPlanCheckpointSyncError as exc:
            # Separate local projections may both commit before the canonical CAS.
            assert exc.mutation_applied
            assert isinstance(exc.__cause__, ConcurrentTaskUpdateError)
            return "conflict"

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = [
            pool.submit(update, agent_a, current_a, "agent_a", "agent-a"),
            pool.submit(update, agent_b, current_b, "agent_b", "agent-b"),
        ]
        outcomes = [future.result(timeout=10) for future in results]

    assert sorted(outcomes) == ["committed", "conflict"]
    canonical = RepoKnowledgeStore(repo).get("task", task_id, verify_sources=False)["record"]
    checkpoint = canonical["payload"]["checkpoint"]
    assert checkpoint["phase"] in {"agent_a", "agent_b"}
    assert checkpoint["next_action"] in {"agent-a progress", "agent-b progress"}
    assert (checkpoint["phase"] == "agent_a") == (checkpoint["next_action"] == "agent-a progress")


def test_local_checkpoint_recovers_after_git_projection_write_fails(tmp_path: Path, monkeypatch):
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-b", "main", str(repo)], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.name", "Test"], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.email", "test@example.invalid"], check=True)
    control = repo / ".local-ai-hub"
    control.mkdir()
    (control / ".gitignore").write_text("local/\n", encoding="utf-8")
    (control / "project.json").write_text(json.dumps({
        "schema_version": 1,
        "project_id": "f559aee2-fb2d-43da-ad7d-2df8a5a02935",
        "mode": "shared",
    }), encoding="utf-8")
    ensure_agent_os_layout(repo)
    subprocess.run(["git", "-C", str(repo), "add", ".local-ai-hub"], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "--quiet", "-m", "project identity"], check=True)

    state_dir = tmp_path / "state"
    store = TaskStore(AgentStateStore(state_dir / "agent_state.sqlite"))
    task = store.create(
        _verified_contract(goal="Recover a published checkpoint", acceptance_criteria=["Git remains authoritative"]),
        ScopeContext(task_id="task-projection-crash"), task_id="task-projection-crash", repo_root=str(repo),
    )
    current = store.get(task.task_id, repo_root=str(repo))
    assert current is not None
    updated = replace(current, checkpoint=replace(
        current.checkpoint, phase="recovered", next_action="rebuild local projection",
    ))
    event = AgentEvent.create(
        f"task:{task.task_id}", "task.checkpoint",
        {"phase": "recovered", "next_action": "rebuild local projection"}, actor="agent-a",
    )

    def fail_project_projection(*args, **kwargs):
        raise OSError("simulated project projection outage")

    with monkeypatch.context() as patch:
        patch.setattr(store, "_apply_project_task_update", fail_project_projection)
        with pytest.raises(TaskPlanCheckpointSyncError) as failure:
            store._commit_update(current, updated, event)
        assert failure.value.mutation_applied
        assert isinstance(failure.value.__cause__, OSError)

    canonical = RepoKnowledgeStore(repo).get("task", task.task_id, verify_sources=False)["record"]
    assert canonical["payload"]["checkpoint"]["phase"] != "recovered"
    restored = TaskStore(AgentStateStore(state_dir / "agent_state.sqlite")).get(
        task.task_id, repo_root=str(repo),
    )
    assert restored is not None
    assert restored.checkpoint.phase == "recovered"
    assert restored.checkpoint.next_action == "rebuild local projection"
    assert store._sync_project_plan_checkpoint(restored, only_if_pending=True) == "reconciled"
    canonical = RepoKnowledgeStore(repo).get("task", task.task_id, verify_sources=False)["record"]
    assert canonical["payload"]["checkpoint"]["phase"] == "recovered"


def test_projection_rebuild_retries_transient_database_lock(tmp_path, monkeypatch):
    import sqlite3
    from local_ai_hub import repo_agent_state

    calls = []

    def rebuild(*args, **kwargs):
        calls.append(kwargs["preflight"])
        if len(calls) == 1:
            raise sqlite3.OperationalError("database is locked")
        return {"success": True}

    monkeypatch.setattr(repo_agent_state, "RepoKnowledgeStore", lambda root: object())
    monkeypatch.setattr(repo_agent_state, "_rebuild_agent_state_projection", rebuild)
    result = repo_agent_state._rebuild_after_projection_miss(tmp_path, tmp_path, (), "epoch")
    assert result["success"] is True
    assert len(calls) == 2
