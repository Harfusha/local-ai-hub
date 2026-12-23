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
from local_ai_hub.repo_plan.schema_validation import RepoPlanConflictError, RepoPlanValidationError
from local_ai_hub.sqlite_support import DurableSchemaMismatchError


def _seed_durable_rows(db_path: Path, artifact_dir: Path):
    state = AgentStateStore(db_path)
    tasks = TaskStore(state)
    task = tasks.create(
        GoalContract(
            goal="preserve migration state",
            acceptance_criteria=("tests",),
            slo_profile={"verified_execution": {"version": 1, "units": {
                "tests": {"evidence_type": "source_review"},
            }}},
        ),
        ScopeContext(task_id="migration-task"),
        task_id="migration-task",
        actor="test-owner",
    )
    event = AgentEvent.create(task.task_id, "migration.marker", {"value": "keep"}, "migration-event")
    state.append(event)

    memories = MemoryStore(state)
    memory = memories.record(MemoryRecord.create(
        kind=MemoryKind.FACT,
        scope=AgentScope.SESSION,
        scope_id="migration-session",
        key="migration-marker",
        value="keep durable memory",
        source="test",
        provenance={},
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

    reopened_state = AgentStateStore(db_path)
    reopened_tasks = TaskStore(reopened_state)
    reopened_memory = MemoryStore(reopened_state)
    reopened_verifications = VerificationStore(reopened_state, task_store=reopened_tasks)
    assert reopened_tasks.get(task.task_id).contract.goal == task.contract.goal
    assert reopened_state.events(task.task_id) == [event.with_seq(1), *reopened_state.events(task.task_id)[1:]]
    restored_memory = reopened_memory.get(
        memory.record_id,
        scope=memory.scope,
        session_id="migration-session",
    )
    assert restored_memory is not None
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


def test_update_migration_bootstraps_premanifest_project_once_from_origin(tmp_path: Path):
    from tools.agent_state_migration import migrate_project_state_on_update

    root = tmp_path / "repo"
    state = tmp_path / "state"
    root.mkdir()
    state.mkdir()
    control = root / ".local-ai-hub"
    control.mkdir()
    (control / ".gitignore").write_text("local/\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(root), "init", "--quiet"], check=True, timeout=15)
    subprocess.run(
        ["git", "-C", str(root), "remote", "add", "origin", "https://example.invalid/team/project.git"],
        check=True,
        timeout=15,
    )

    first = migrate_project_state_on_update(state, root, allow_partial=True)
    manifest_path = root / ".local-ai-hub" / "project.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    second = migrate_project_state_on_update(state, root, allow_partial=True)

    assert first["status"] == "no_legacy_state"
    assert manifest["mode"] == "shared"
    assert second["status"] == "no_legacy_state"
    assert second["project_id"] == manifest["project_id"]


def test_update_migration_marks_existing_database_and_is_idempotent(tmp_path: Path):
    from tools.agent_state_migration import migrate_project_state_on_update

    root = tmp_path / "repo"
    state = tmp_path / "state"
    root.mkdir()
    state.mkdir()
    control = root / ".local-ai-hub"
    control.mkdir()
    (control / ".gitignore").write_text("local/\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(root), "init", "--quiet"], check=True, timeout=15)
    subprocess.run(
        ["git", "-C", str(root), "remote", "add", "origin", "https://example.invalid/team/project.git"],
        check=True,
        timeout=15,
    )
    with closing(sqlite3.connect(state / "agent_state.sqlite")) as connection:
        connection.execute("CREATE TABLE fixture_meta (value TEXT NOT NULL)")
        connection.execute("INSERT INTO fixture_meta(value) VALUES ('legacy-state-present')")

    first = migrate_project_state_on_update(state, root, allow_partial=True)
    second = migrate_project_state_on_update(state, root, allow_partial=True)

    assert first["status"] == "migrated"
    assert first["records"] == {"task": 0, "memory": 0, "incident": 0}
    assert second["status"] == "already_migrated"
    assert second["project_id"] == first["project_id"]


@pytest.mark.parametrize("crash_point,change_snapshot,foreign_edit", [
    ("record", False, False), ("acknowledgement", False, False),
    ("record", True, False), ("acknowledgement", True, False), ("record", True, True),
])
def test_update_migration_resumes_after_process_exit(
    tmp_path: Path, crash_point: str, change_snapshot: bool, foreign_edit: bool,
):
    import os
    import sys
    import uuid

    from tools.agent_state_migration import migrate_project_state_on_update
    from local_ai_hub.repo_plan.schema_validation import RepoPlanConflictError

    root, state = tmp_path / "repo", tmp_path / "state"
    root.mkdir()
    state.mkdir()
    subprocess.run(["git", "-C", str(root), "init", "--quiet"], check=True, timeout=15)
    subprocess.run(["git", "-C", str(root), "remote", "add", "origin",
                    "https://example.invalid/team/project.git"], check=True, timeout=15)
    project_id = str(uuid.uuid5(uuid.NAMESPACE_URL, "local-ai-hub-project:example.invalid:team/project"))
    control = root / ".local-ai-hub"
    control.mkdir()
    (control / ".gitignore").write_text("local/\n", encoding="utf-8")
    (control / "project.json").write_text(json.dumps({
        "schema_version": 1, "project_id": project_id, "mode": "shared",
    }), encoding="utf-8")
    with closing(sqlite3.connect(state / "agent_state.sqlite")) as con:
        con.execute("""CREATE TABLE agent_memory_records (
            record_id TEXT, kind TEXT, scope TEXT, scope_id TEXT, key TEXT, value TEXT,
            confidence REAL, source TEXT, sensitivity TEXT, status TEXT, quarantine_reason TEXT,
            provenance TEXT, created_at REAL NOT NULL DEFAULT 1, updated_at REAL NOT NULL DEFAULT 1,
            expires_at REAL, contradicts_record_id TEXT, supersedes_record_id TEXT)""")
        for index in range(2):
            con.execute("""INSERT INTO agent_memory_records
                (record_id,kind,scope,scope_id,key,value,confidence,source,sensitivity,status,quarantine_reason,provenance)
                VALUES (?, 'fact', 'repository', ?, ?, ?, 0.9, 'human', 'normal', 'active', '', ?)""",
                        (f"legacy-{index}", project_id, f"rule_{index}", json.dumps(f"Rule {index}"),
                         json.dumps({"root": str(root), "repository_id": project_id})))
        con.commit()
    worker = """
import os, sys
from pathlib import Path
from tools.agent_state_migration import migrate_project_state_on_update
from local_ai_hub.repo_plan.storage import RepoPlanStorage
original_write = RepoPlanStorage._atomic_write_bytes
original_complete = RepoPlanStorage._complete_intent
original_rename = os.rename
def write(self, path, data):
    result = original_write(self, path, data)
    if sys.argv[3] == "record" and path.parent.name == "memory":
        os._exit(73)
    return result
def complete(self, intent):
    result = original_complete(self, intent)
    if sys.argv[3] == "acknowledgement" and intent.operation == "save_knowledge_batch":
        os._exit(74)
    return result
def rename(source, destination, *args, **kwargs):
    result = original_rename(source, destination, *args, **kwargs)
    if sys.argv[3] == "withdraw" and Path(destination).name.startswith("withdrawn_"):
        os._exit(75)
    return result
RepoPlanStorage._atomic_write_bytes = write
RepoPlanStorage._complete_intent = complete
os.rename = rename
migrate_project_state_on_update(Path(sys.argv[1]), Path(sys.argv[2]))
"""
    env = dict(os.environ)
    repo = Path(__file__).resolve().parents[1]
    env["PYTHONPATH"] = os.pathsep.join((str(repo), str(repo / "src"), env.get("PYTHONPATH", "")))
    crashed = subprocess.run([sys.executable, "-c", worker, str(state), str(root), crash_point],
                             env=env, capture_output=True, text=True, timeout=60)
    assert crashed.returncode == (73 if crash_point == "record" else 74), crashed.stderr
    assert not (state / "project_state_migration_v1.json").exists()
    pending = state / f"project_state_migration_pending_v1_{project_id}.json"
    assert pending.is_file()
    if change_snapshot:
        with closing(sqlite3.connect(state / "agent_state.sqlite")) as con:
            con.execute("UPDATE agent_memory_records SET value=? WHERE record_id=?",
                        (json.dumps("Changed"), "legacy-0"))
            con.commit()
        if foreign_edit:
            published = next((control / "agent-os" / "memory").glob("*.json"))
            edited = published.read_bytes() + b" "
            published.write_bytes(edited)
            with pytest.raises(RepoPlanConflictError, match="changed before withdrawal"):
                migrate_project_state_on_update(state, root)
            assert published.read_bytes() == edited
            assert pending.is_file()
            assert not (state / "project_state_migration_v1.json").exists()
            return
        if crash_point == "record":
            interrupted = subprocess.run([sys.executable, "-c", worker, str(state), str(root), "withdraw"],
                                         env=env, capture_output=True, text=True, timeout=60)
            assert interrupted.returncode == 75, interrupted.stderr
    result = migrate_project_state_on_update(state, root)
    assert result["status"] == "migrated"
    assert migrate_project_state_on_update(state, root)["status"] == "already_migrated"
    records = [json.loads(path.read_text(encoding="utf-8"))
               for path in (control / "agent-os" / "memory").glob("*.json")]
    assert {item["payload"]["value"] for item in records} == ({"Changed", "Rule 1"} if change_snapshot else {"Rule 0", "Rule 1"})
    assert not (state / f"project_state_migration_pending_v1_{project_id}.json").exists()
    if change_snapshot:
        journal = control / "local" / "intents"
        assert list(journal.glob("withdrawal_*.json"))
        assert list(journal.glob("withdrawn_*.json"))


@pytest.mark.parametrize("failure", ["interruption", "source_snapshot_change", "source_delete", "source_modify"])
def test_update_migration_restarts_after_interruption_or_source_change(tmp_path: Path, monkeypatch, failure: str):
    import uuid

    from tools.agent_state_migration import migrate_project_state_on_update
    from local_ai_hub.agent_incidents import _incident_scope_key
    from local_ai_hub import repo_knowledge_batch

    root = tmp_path / "repo"
    state = tmp_path / "state"
    root.mkdir()
    state.mkdir()
    control = root / ".local-ai-hub"
    control.mkdir()
    (control / ".gitignore").write_text("local/\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(root), "init", "--quiet"], check=True, timeout=15)
    subprocess.run(
        ["git", "-C", str(root), "remote", "add", "origin", "https://example.invalid/team/project.git"],
        check=True,
        timeout=15,
    )
    project_id = str(uuid.uuid5(uuid.NAMESPACE_URL, "local-ai-hub-project:example.invalid:team/project"))
    with closing(sqlite3.connect(state / "agent_state.sqlite")) as connection:
        connection.execute("""CREATE TABLE agent_memory_records (
            record_id TEXT, kind TEXT, scope TEXT, scope_id TEXT, key TEXT, value TEXT,
            confidence REAL, source TEXT, sensitivity TEXT, status TEXT, quarantine_reason TEXT,
            provenance TEXT, created_at REAL NOT NULL DEFAULT 1, updated_at REAL NOT NULL DEFAULT 1,
            expires_at REAL, contradicts_record_id TEXT, supersedes_record_id TEXT)""")
        connection.execute("""INSERT INTO agent_memory_records
            (record_id,kind,scope,scope_id,key,value,confidence,source,sensitivity,status,quarantine_reason,provenance)
            VALUES (?, 'fact', 'repository', ?, ?, ?, 0.9, 'human', 'normal', 'active', '', ?)""", (
                "legacy-repository-memory", project_id, "project_rule", json.dumps("Shared project rule"),
                json.dumps({"root": str(root), "repository_id": project_id}),
            ))
        connection.execute("""CREATE TABLE agent_incidents (
            incident_id TEXT, operation_class TEXT, error_class TEXT, signature_hash TEXT,
            resolved INTEGER, redacted_message TEXT, root_cause TEXT, verified_fix TEXT,
            confidence REAL, affected_paths TEXT, ignored INTEGER, updated_at REAL,
            expires_at REAL, created_at REAL, repository_key TEXT)""")
        connection.execute("""INSERT INTO agent_incidents
            (incident_id,operation_class,error_class,signature_hash,resolved,redacted_message,
             root_cause,verified_fix,confidence,affected_paths,ignored,updated_at,expires_at,created_at,repository_key)
            VALUES (?, 'read', 'timeout', ?, 1, 'operation timed out', 'service exceeded request budget',
                    'Bounded migration retry now succeeds', 0.9, ?, 0, 2, NULL, 1, ?)""", (
                "legacy-resolved-incident", "a" * 64, json.dumps(["src/service.py"]),
                _incident_scope_key("repository", project_id),
            ))
        connection.commit()

    original_apply = repo_knowledge_batch.apply_knowledge_batch
    calls = 0
    updated_fix = "Verified after snapshot refresh"

    def interrupt_before_incident(store, records, **kwargs):
        nonlocal calls
        calls += 1
        if failure in {"interruption", "source_delete", "source_modify"} and calls == 2:
            raise RepoPlanValidationError("injected interruption after memory publication")
        result = original_apply(store, records, **kwargs)
        if failure == "source_snapshot_change" and calls == 1:
            with closing(sqlite3.connect(state / "agent_state.sqlite")) as connection:
                connection.execute(
                    "UPDATE agent_incidents SET verified_fix=? WHERE incident_id=?",
                    (updated_fix, "legacy-resolved-incident"),
                )
                connection.commit()
        return result

    monkeypatch.setattr(repo_knowledge_batch, "apply_knowledge_batch", interrupt_before_incident)
    failure_message = (
        "injected interruption" if failure in {"interruption", "source_delete", "source_modify"} else "snapshot changed"
    )
    with pytest.raises(RepoPlanValidationError, match=failure_message):
        migrate_project_state_on_update(state, root, allow_partial=True)
    assert calls == (2 if failure in {"interruption", "source_delete", "source_modify"} else 1)
    assert not (state / "project_state_migration_v1.json").exists()
    assert len(list((control / "agent-os" / "memory").glob("*.json"))) == 1
    assert not list((control / "agent-os" / "incidents").glob("*.json"))

    monkeypatch.setattr(repo_knowledge_batch, "apply_knowledge_batch", original_apply)
    if failure in {"source_delete", "source_modify"}:
        with closing(sqlite3.connect(state / "agent_state.sqlite")) as connection:
            if failure == "source_delete":
                connection.execute("DELETE FROM agent_memory_records WHERE record_id=?", ("legacy-repository-memory",))
            else:
                connection.execute("UPDATE agent_memory_records SET value=? WHERE record_id=?",
                                   (json.dumps("Changed project rule"), "legacy-repository-memory"))
            connection.commit()
        published_id = json.loads(next((control / "agent-os" / "memory").glob("*.json")).read_text(encoding="utf-8"))["id"]
        with pytest.raises(RepoPlanConflictError, match="Previously published migration records") as error:
            migrate_project_state_on_update(state, root, allow_partial=True)
        assert published_id in str(error.value)
        assert "Shared project rule" not in str(error.value)
        assert not (state / "project_state_migration_v1.json").exists()
        memory_files = list((control / "agent-os" / "memory").glob("*.json"))
        assert len(memory_files) == 1
        assert json.loads(memory_files[0].read_text(encoding="utf-8"))["payload"]["value"] == "Shared project rule"
        return
    first = migrate_project_state_on_update(state, root, allow_partial=True)
    second = migrate_project_state_on_update(state, root, allow_partial=True)
    published_memory = [json.loads(path.read_text(encoding="utf-8"))
                        for path in (control / "agent-os" / "memory").glob("*.json")]
    published_incidents = [json.loads(path.read_text(encoding="utf-8"))
                           for path in (control / "agent-os" / "incidents").glob("*.json")]

    assert first["status"] == "migrated"
    assert first["records"] == {"task": 0, "memory": 0, "incident": 1}
    assert second["status"] == "already_migrated"
    assert len(published_memory) == 1
    assert published_memory[0]["payload"]["value"] == "Shared project rule"
    assert len(published_incidents) == 1
    expected_fix = updated_fix if failure == "source_snapshot_change" else "Bounded migration retry now succeeds"
    assert published_incidents[0]["payload"]["verified_fix"] == expected_fix


@pytest.mark.parametrize("corruption", ["oversized", "snapshot", "extra_field"])
def test_migration_ledger_rejects_invalid_entries(tmp_path: Path, corruption: str):
    from tools.agent_state_migration import _migration_batch_ledger, _published_migration_records

    root = tmp_path / "repo"
    directory = _migration_batch_ledger(tmp_path, "project")
    directory.mkdir()
    operation = "a" * 64
    entry = {"schema_version": 1, "project_id": "project", "root": str(root),
             "operation_id": operation, "source_snapshot": "b" * 64, "records": [["memory", "record"]]}
    if corruption == "snapshot":
        entry["source_snapshot"] = "invalid"
    if corruption == "extra_field":
        entry["unexpected"] = True
    data = json.dumps(entry) if corruption != "oversized" else " " * 65537
    (directory / (operation + ".json")).write_text(data, encoding="utf-8")
    with pytest.raises(RepoPlanValidationError, match="ledger"):
        _published_migration_records(tmp_path, root, "project")


def test_update_migration_revalidates_safe_history_and_excludes_live_or_unscoped_tasks(tmp_path: Path):
    import uuid

    from tools.agent_state_migration import migrate_project_state_on_update

    root = tmp_path / "repo"
    state = tmp_path / "state"
    root.mkdir()
    state.mkdir()
    control = root / ".local-ai-hub"
    control.mkdir()
    (control / ".gitignore").write_text("local/\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(root), "init", "--quiet"], check=True, timeout=15)
    subprocess.run(
        ["git", "-C", str(root), "remote", "add", "origin", "https://example.invalid/team/project.git"],
        check=True,
        timeout=15,
    )
    project_id = str(uuid.uuid5(uuid.NAMESPACE_URL, "local-ai-hub-project:example.invalid:team/project"))
    contract = json.dumps({
        "goal": "Historical task", "description": "", "acceptance_criteria": ["review"],
        "non_goals": [], "constraints": [], "risk_profile": "normal",
    })
    checkpoint = json.dumps({
        "phase": "done", "next_action": "revalidate", "blockers": [], "affected_paths": [],
        "state_data": {"_agent_task_scope": {"version": 2, "repo_root": str(root)}},
    })
    unscoped_checkpoint = json.dumps({
        "phase": "done", "next_action": "keep local", "blockers": [], "affected_paths": [],
    })
    with closing(sqlite3.connect(state / "agent_state.sqlite")) as connection:
        connection.execute("""CREATE TABLE agent_tasks_projection (
            task_id TEXT, status TEXT, lease_id TEXT, contract TEXT, checkpoint TEXT)""")
        connection.executemany(
            "INSERT INTO agent_tasks_projection(task_id,status,lease_id,contract,checkpoint) VALUES (?,?,?,?,?)",
            [
                ("legacy-safe-task", "failed", "", contract, checkpoint),
                ("legacy-live-task", "active", "lease-1", contract, checkpoint),
                ("legacy-unscoped-task", "failed", "", contract, unscoped_checkpoint),
            ],
        )
        connection.commit()

    result = migrate_project_state_on_update(state, root, allow_partial=True)
    published = [json.loads(path.read_text(encoding="utf-8"))
                 for path in (control / "agent-os" / "tasks").glob("*.json")]

    assert result["status"] == "migrated", result
    assert result["records"]["task"] == 1
    assert [record["id"] for record in published] == ["legacy-safe-task"]
    assert published[0]["payload"]["status"] == "needs_revalidation"
    assert "previous_attempt" not in published[0]["payload"]
    assert "historical_verification" not in published[0]["payload"]
    assert "state_data" not in published[0]["payload"]["checkpoint"]


def test_corrupt_agent_state_fails_closed_without_replacing_bytes(tmp_path: Path):
    db_path = tmp_path / "agent_state.sqlite3"
    original = b"not a sqlite database; preserve exact recovery input"
    db_path.write_bytes(original)

    with pytest.raises(sqlite3.DatabaseError):
        AgentStateStore(db_path)._ensure_schema()

    assert db_path.read_bytes() == original
