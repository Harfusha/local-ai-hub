from __future__ import annotations

import json
import sqlite3
import subprocess
from contextlib import closing
from pathlib import Path
import pytest

from local_ai_hub.agent_events import AgentStateStore
from local_ai_hub.agent_identity import ScopeContext
from local_ai_hub.agent_state_migration import migrate_runtime_task_scopes_on_update
from local_ai_hub.agent_tasks import TaskCheckpoint, TaskStore
from local_ai_hub.state_lifecycle import (
    CURRENT_STATE_VERSION, ensure_state_version, read_state_version, write_state_version,
)
from local_ai_hub.project_identity import repository_snapshot_id, worktree_scope_id
from tools.state_migrations import StateMigrationError, run_state_migrations
from tests.agent_fixture_support import task_contract


def _seed_old_scope(state: Path, task_id: str, checkpoint: dict) -> Path:
    """Preserve real SQLite/event schemas while seeding the historical scope payload."""
    normalized = TaskCheckpoint.from_dict(checkpoint).to_dict()
    checkpoint.clear()
    checkpoint.update(normalized)
    db = state / "agent_state.sqlite"
    tasks = TaskStore(AgentStateStore(db))
    tasks.create(
        task_contract("Preserve task across update", evidence_type="source_review"),
        ScopeContext(task_id=task_id), task_id=task_id,
    )
    with closing(sqlite3.connect(db)) as con:
        con.execute(
            "UPDATE agent_tasks_projection SET status='active',checkpoint=?,lease_id='old-lease',"
            "heartbeat_expires_at=9999999999 WHERE task_id=?",
            (json.dumps(checkpoint), task_id),
        )
        con.commit()
    return db


def test_update_migrates_path_scoped_runtime_task_once(tmp_path: Path):
    state = tmp_path / "state"
    state.mkdir()
    write_state_version(state, version=11)
    repo = tmp_path / "old-checkout"
    local = repo / ".local-ai-hub"
    local.mkdir(parents=True)
    project_id = "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb"
    (local / "project.json").write_text(json.dumps({
        "schema_version": 1, "project_id": project_id, "mode": "shared",
    }), encoding="utf-8")
    subprocess.run(["git", "init", str(repo)], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.email", "test@example.invalid"], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.name", "Test"], check=True)
    subprocess.run(["git", "-C", str(repo), "add", ".local-ai-hub/project.json"], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-m", "project identity"], check=True, capture_output=True)
    checkpoint = {"phase": "working", "blockers": [], "state_data": {"_agent_task_scope": {
        "version": 2, "repo_root": str(repo),
    }}}
    db = _seed_old_scope(state, "legacy-task", checkpoint)

    first = run_state_migrations(state, create_backup=False)
    second = run_state_migrations(state, create_backup=False)

    assert first["version"] == CURRENT_STATE_VERSION
    assert second["status"] == "current"
    assert read_state_version(state) == CURRENT_STATE_VERSION
    with closing(sqlite3.connect(db)) as con:
        status, lease_id, heartbeat, raw = con.execute(
            "SELECT status,lease_id,heartbeat_expires_at,checkpoint FROM agent_tasks_projection WHERE task_id='legacy-task'"
        ).fetchone()
    checkpoint = json.loads(raw)
    migrated = checkpoint["state_data"]["_agent_task_scope"]
    assert status == "blocked"
    assert not lease_id and heartbeat == 0
    assert migrated == {
        "version": 4,
        "project_id": project_id,
        "worktree_id": worktree_scope_id(repo),
        "repo_root": str(repo.resolve()),
        "snapshot_id": repository_snapshot_id(repo),
    }
    assert "re-review" in checkpoint["blockers"][-1]


def test_scope_cutover_failure_keeps_state_and_verified_backup(tmp_path: Path):
    state = tmp_path / "state"
    state.mkdir()
    write_state_version(state, version=11)
    checkpoint = {"state_data": {"_agent_task_scope": {"version": 99, "repo_root": "unknown"}}}
    db = _seed_old_scope(state, "unsupported", checkpoint)
    original = db.read_bytes()

    with pytest.raises(StateMigrationError) as error:
        run_state_migrations(state)

    assert error.value.backup_path.is_dir()
    assert read_state_version(state) == 11
    assert db.read_bytes() == original
    with closing(sqlite3.connect(error.value.backup_path / "agent_state.sqlite")) as con:
        assert json.loads(con.execute("SELECT checkpoint FROM agent_tasks_projection").fetchone()[0]) == checkpoint


def test_missing_task_checkout_blocks_cutover_without_replacing_its_identity(tmp_path: Path):
    state = tmp_path / "state"
    ensure_state_version(state, target_version=12)
    missing_root = tmp_path / "unresolved-owner-checkout"
    checkpoint = {"state_data": {"_agent_task_scope": {
        "version": 3,
        "project_id": "existing-project-identity",
        "worktree_id": "existing-worktree-identity",
        "repo_root": str(missing_root),
    }}}
    db = _seed_old_scope(state, "task-owner-unknown", checkpoint)
    original = db.read_bytes()
    result = migrate_runtime_task_scopes_on_update(state)

    assert result["status"] == "blocked"
    assert result["blocked_task_ids"] == ["task-owner-unknown"]
    assert db.read_bytes() == original
    with pytest.raises(FileNotFoundError, match="unresolved-owner-checkout"):
        run_state_migrations(state)
    assert read_state_version(state) == 12
    assert db.read_bytes() == original
    assert not (state / "agent_task_scope_v4_migration.json").exists()
    with closing(sqlite3.connect(db)) as con:
        status, lease, heartbeat, raw = con.execute(
            "SELECT status,lease_id,heartbeat_expires_at,checkpoint FROM agent_tasks_projection WHERE task_id='task-owner-unknown'"
        ).fetchone()
    migrated = json.loads(raw)
    assert status == "active"
    assert lease == "old-lease" and heartbeat == 9999999999
    assert migrated == checkpoint
