from __future__ import annotations

from contextlib import closing
import json
import sqlite3
import subprocess
from pathlib import Path

import pytest

from local_ai_hub.agent_events import AgentEvent, AgentStateStore
from local_ai_hub.agent_identity import AgentScope, ScopeContext
from local_ai_hub.agent_memory import MemoryKind, MemoryRecord, MemoryStore
from local_ai_hub.agent_tasks import GoalContract, TaskStore
from local_ai_hub.agent_verification import VerificationReceipt, VerificationStore
from local_ai_hub.artifacts import ArtifactStore
from local_ai_hub.sqlite_support import DurableSchemaMismatchError


def test_one_time_memory_migration_maps_repository_and_task_scopes(tmp_path: Path):
    from local_ai_hub.agent_state_migration import preview_legacy_memory_batch
    from local_ai_hub.repo_knowledge import RepoKnowledgeStore
    from local_ai_hub.repo_project_tasks import build_project_task_record

    root = tmp_path / "repo"
    control = root / ".local-ai-hub"
    (control / "agent-os/tasks").mkdir(parents=True)
    (control / "agent-os/memory").mkdir(parents=True)
    (control / ".gitignore").write_text("local/\n", encoding="utf-8")
    project_id = "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb"
    (control / "project.json").write_text(json.dumps({
        "schema_version": 1, "project_id": project_id, "mode": "shared",
    }), encoding="utf-8")
    subprocess.run(["git", "-C", str(root), "init", "--quiet"], check=True, timeout=15)
    subprocess.run(["git", "-C", str(root), "add", ".local-ai-hub"], check=True, timeout=15)
    subprocess.run(["git", "-C", str(root), "-c", "user.name=Fixture", "-c",
                    "user.email=fixture@example.invalid", "commit", "--quiet", "-m", "bootstrap"],
                   check=True, timeout=15)
    repo = RepoKnowledgeStore(root)
    task = build_project_task_record(repo, {
        "task_id": "task-migrated", "status": "active",
        "contract": {"goal": "Migrate memory", "description": "", "acceptance_criteria": ["review"],
                     "non_goals": [], "constraints": [], "risk_profile": "normal"},
        "checkpoint": {"phase": "planning", "next_action": "review", "blockers": [], "affected_paths": []},
    })
    repo.save(task, expected_revision="", owner="fixture", idempotency_key="task-migrated",
              authorize_write=lambda: True)
    state = tmp_path / "state"
    state.mkdir()
    with closing(sqlite3.connect(state / "agent_state.sqlite")) as con:
        con.execute("""CREATE TABLE agent_memory_records (
            record_id TEXT, kind TEXT, scope TEXT, scope_id TEXT, key TEXT, value TEXT,
            confidence REAL, source TEXT, sensitivity TEXT, status TEXT, quarantine_reason TEXT,
            provenance TEXT, created_at REAL NOT NULL DEFAULT 1, updated_at REAL NOT NULL DEFAULT 1,
            expires_at REAL, contradicts_record_id TEXT, supersedes_record_id TEXT)""")
        provenance = json.dumps({"root": str(root), "repository_id": project_id})
        con.executemany("""INSERT INTO agent_memory_records
            (record_id,kind,scope,scope_id,key,value,confidence,source,sensitivity,status,quarantine_reason,provenance)
            VALUES (?, 'fact', ?, ?, ?, ?, 0.9, 'human', 'normal', 'active', '', ?)""", [
            ("legacy-repository-memory", "repository", project_id, "project_rule", json.dumps("Shared project rule"), provenance),
            ("legacy-task-memory", "task", "task-migrated", "task_rule", json.dumps("Task-only rule"), provenance),
            ("legacy-global-memory", "global", "", "personal_rule", json.dumps("Private rule"), provenance),
        ])
        con.commit()

    result = preview_legacy_memory_batch(state, repo)
    states = {item.get("record_id"): item["state"] for item in result["states"]}
    records = {item["record"]["id"]: item["record"] for item in result["batch"]["records"]}
    assert states["legacy-repository-memory"] == "review_required"
    assert states["legacy-task-memory"] == "review_required"
    assert states["legacy-global-memory"] == "blocked_local_scope"
    assert records["legacy-repository-memory"]["payload"]["scope"] == "project"
    assert records["legacy-task-memory"]["payload"]["scope"] == "task"


def _seed_durable_rows(db_path: Path, artifact_dir: Path):
    state = AgentStateStore(db_path)
    tasks = TaskStore(state)
    task = tasks.create(
        GoalContract(
            goal="preserve migration state",
            acceptance_criteria=("tests",),
            slo_profile={"verified_execution": {
                "version": 1,
                "units": {"tests": {"evidence_type": "source_review"}},
            }},
        ),
        ScopeContext(task_id="migration-task"),
        task_id="migration-task",
        actor="test-owner",
    )
    event = AgentEvent.create(task.task_id, "migration.marker", {"value": "keep"}, "migration-event")
    state.append(event)

    memories = MemoryStore(state)
    memory = memories.record(MemoryRecord.create(
        kind=MemoryKind.FINDING,
        scope=AgentScope.TASK,
        scope_id=task.task_id,
        key="migration-marker",
        value="keep durable memory",
        source="test",
        provenance={
            "root": str(db_path.parent.resolve()),
            "task_id": task.task_id,
        },
    ), actor="test")

    artifacts = ArtifactStore(artifact_dir)
    proof_id = artifacts.put_json({
        "kind": "work_source_review",
        "passed": True,
        "task_id": task.task_id,
        "owner": "test-owner",
        "repository_revision": "rev-migration",
        "mutation_generation": 0,
        "criteria": ["tests"],
    }, kind="source_review")
    receipt = VerificationReceipt.create(
        task_id=task.task_id,
        criterion="tests",
        passed=True,
        evidence_id=proof_id,
        owner="test-owner",
        repository_revision="rev-migration",
        mutation_generation=0,
        evidence_type="source_review",
    )
    verifications = VerificationStore(state, task_store=tasks, artifact_store=artifacts)
    verifications.record(receipt)
    return task, event, memory, receipt


def test_current_agent_state_reopens_without_changing_durable_rows(tmp_path: Path):
    db_path = tmp_path / "agent_state.sqlite3"
    task, event, memory, receipt = _seed_durable_rows(db_path, tmp_path / "artifacts")
    with closing(sqlite3.connect(db_path)) as connection:
        assert connection.execute("PRAGMA user_version").fetchone() == (1,)
        assert connection.execute("SELECT event_id FROM agent_events WHERE event_id=?", (event.event_id,)).fetchone() == (event.event_id,)

    reopened_state = AgentStateStore(db_path)
    reopened_tasks = TaskStore(reopened_state)
    reopened_memory = MemoryStore(reopened_state)
    reopened_verifications = VerificationStore(reopened_state, task_store=reopened_tasks)
    with closing(sqlite3.connect(db_path)) as connection:
        restored_memory_row = connection.execute(
            "SELECT record_id, scope, scope_id, sensitivity, value, provenance "
            "FROM agent_memory_records WHERE record_id=?",
            (memory.record_id,),
        ).fetchone()
    assert restored_memory_row is not None
    assert reopened_tasks.get(task.task_id).contract.goal == task.contract.goal
    assert reopened_state.events(task.task_id) == [event.with_seq(1), *reopened_state.events(task.task_id)[1:]]
    restored_memory = reopened_memory.get(
        memory.record_id,
        scope=memory.scope,
        task_id=task.task_id,
        root=str(db_path.parent.resolve()),
    )
    assert restored_memory is not None, restored_memory_row
    assert restored_memory.value == memory.value
    assert any(row.receipt_id == receipt.receipt_id for row in reopened_verifications.completion(task.task_id).receipts)
    with closing(sqlite3.connect(db_path)) as connection:
        tables = {str(row[0]) for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        assert "agent_event_schema_versions" not in tables


def test_unsupported_future_schema_version_fails_closed_without_mutation(tmp_path: Path):
    db_path = tmp_path / "agent_state.sqlite3"
    _, event, _, _ = _seed_durable_rows(db_path, tmp_path / "artifacts")
    with closing(sqlite3.connect(db_path)) as connection:
        connection.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        connection.execute("PRAGMA user_version=2")
        connection.commit()
    original = db_path.read_bytes()

    with pytest.raises(DurableSchemaMismatchError):
        AgentStateStore(db_path)._ensure_schema()

    assert db_path.read_bytes() == original
    with closing(sqlite3.connect(db_path)) as connection:
        assert connection.execute("PRAGMA user_version").fetchone() == (2,)
        assert connection.execute("SELECT event_id FROM agent_events WHERE event_id=?", (event.event_id,)).fetchone() == (event.event_id,)
def test_unversioned_durable_state_rejects_without_writing_or_backup(tmp_path: Path):
    db_path = tmp_path / "agent_state.sqlite3"
    _, event, _, _ = _seed_durable_rows(db_path, tmp_path / "artifacts")
    with closing(sqlite3.connect(db_path)) as connection:
        connection.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        connection.execute("PRAGMA user_version=0")
        connection.commit()
    original = db_path.read_bytes()

    with pytest.raises(DurableSchemaMismatchError):
        AgentStateStore(db_path)._ensure_schema()

    assert db_path.read_bytes() == original
    with closing(sqlite3.connect(db_path)) as connection:
        assert connection.execute("PRAGMA user_version").fetchone() == (0,)
        assert connection.execute("SELECT event_id FROM agent_events WHERE event_id=?", (event.event_id,)).fetchone() == (event.event_id,)
    assert not list(tmp_path.glob("*.bak"))


def test_corrupt_agent_state_fails_closed_without_replacing_bytes(tmp_path: Path):
    db_path = tmp_path / "agent_state.sqlite3"
    original = b"not a sqlite database; preserve exact recovery input"
    db_path.write_bytes(original)

    with pytest.raises(sqlite3.DatabaseError):
        AgentStateStore(db_path)._ensure_schema()

    assert db_path.read_bytes() == original
