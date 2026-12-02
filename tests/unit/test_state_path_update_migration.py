from __future__ import annotations

from contextlib import closing
import json
from pathlib import Path
import sqlite3

import pytest

from local_ai_hub.agent_events import AgentEvent, AgentStateStore
from local_ai_hub.agent_state_inventory import inspect_agent_state_inventory
from local_ai_hub.agent_verification import VerificationStore
from local_ai_hub.leases import ScopeLeaseStore
from local_ai_hub.repo_agent_state import _ensure_projection_schema
from local_ai_hub.sqlite_support import DurableSchemaMismatchError
from local_ai_hub.state_lifecycle import CURRENT_STATE_VERSION, ensure_state_version, read_state_version
from tools.state_migrations import StateMigrationError, run_state_migrations


def _legacy_agent_db(path, event_id: str) -> None:
    store = AgentStateStore(path)
    store._ensure_schema()
    result = store.append(AgentEvent.create(
        f"history:{event_id}", "migration.marker", {"record_id": event_id}, f"marker-{event_id}",
    ))
    assert result.succeeded()


def test_update_migrates_legacy_durable_paths_to_one_canonical_database(tmp_path):
    state = tmp_path / "state"
    state.mkdir()
    ensure_state_version(state, target_version=14)
    _legacy_agent_db(state / "agent_state.sqlite3", "task-legacy")
    with closing(sqlite3.connect(state / "agent_blackboard.sqlite3")) as con, con:
        con.execute("""CREATE TABLE agent_blackboard (
            board_id TEXT NOT NULL, section TEXT NOT NULL, content TEXT NOT NULL,
            author TEXT NOT NULL, vector_clock TEXT NOT NULL, timestamp REAL NOT NULL,
            version INTEGER NOT NULL, PRIMARY KEY(board_id, section))""")
        con.execute("INSERT INTO agent_blackboard VALUES ('team', 'plan', 'keep', 'agent-a', '{}', 12.0, 3)")
    with closing(sqlite3.connect(state / "leases.sqlite3")) as con, con:
        con.execute("""CREATE TABLE leases (
            lease_id TEXT NOT NULL, tenant TEXT NOT NULL, root_id TEXT NOT NULL,
            root_path TEXT NOT NULL, path TEXT NOT NULL, purpose TEXT NOT NULL,
            created_at REAL NOT NULL, expires_at REAL NOT NULL, PRIMARY KEY(lease_id, path))""")
        con.execute("""CREATE TABLE lease_waits (
            tenant TEXT NOT NULL, blocked_by TEXT NOT NULL, root_id TEXT NOT NULL,
            requested_path TEXT NOT NULL, updated_at REAL NOT NULL,
            PRIMARY KEY(tenant, blocked_by, requested_path))""")
        con.execute("INSERT INTO leases VALUES ('lease-1', 'agent-a', 'root-1', 'C:/repo', 'src/a.py', 'edit', 11, 99)")
        con.execute("INSERT INTO lease_waits VALUES ('agent-a', 'agent-b', 'root-1', 'src/b.py', 12)")

    result = run_state_migrations(state)

    assert result["status"] == "migrated"
    assert result["version"] == CURRENT_STATE_VERSION
    assert len(result["backups"]) == 1
    assert read_state_version(state) == CURRENT_STATE_VERSION
    assert not any((state / name).exists() for name in (
        "leases.sqlite3", "agent_blackboard.sqlite3",
    ))
    assert not (state / "agent_state.sqlite3").exists()
    assert (state / "archives/agent-state-filename-v1/agent_state.sqlite3").is_file()
    assert ScopeLeaseStore(state).path == state / "agent_state.sqlite"
    events = AgentStateStore(state / "agent_state.sqlite").events("history:task-legacy")
    assert [event.payload for event in events] == [{"record_id": "task-legacy"}]
    with closing(sqlite3.connect(state / "agent_state.sqlite")) as con:
        assert con.execute("SELECT payload FROM agent_events WHERE stream_id='history:task-legacy'").fetchone()
        # State 23 archives boards without a provable task/swarm scope. Keep the
        # complete record recoverable without exposing it in the live projection.
        assert con.execute("SELECT COUNT(*) FROM agent_blackboard").fetchone() == (0,)
        assert con.execute("SELECT * FROM agent_blackboard").fetchall() == []
        assert con.execute("SELECT * FROM agent_blackboard_unscoped_archive").fetchall() == [(
            "team", "plan", '"keep"', "agent-a", "{}", 12.0, 3,
        )]
        assert con.execute("SELECT lease_id, owner, path FROM leases").fetchone() == (
            "lease-1", "agent-a", "src/a.py",
        )
        assert con.execute("SELECT owner, blocked_by, root_id, requested_path FROM lease_waits").fetchone() == (
            "agent-a", "agent-b", "root-1", "src/b.py",
        )
        assert con.execute("PRAGMA quick_check").fetchone() == ("ok",)
    with closing(sqlite3.connect(Path(result["backups"][0]) / "agent_blackboard.sqlite3")) as con:
        assert con.execute("SELECT * FROM agent_blackboard").fetchall() == [
            ("team", "plan", "keep", "agent-a", "{}", 12.0, 3),
        ]
    assert run_state_migrations(state)["status"] == "current"
    archive = next(
        row for row in inspect_agent_state_inventory(state)["tables"]
        if row["table"] == "agent_blackboard_unscoped_archive"
    )
    assert archive["state"] == "classified"
    assert {field["classification"] for field in archive["fields"]} == {"L"}


def test_agent_state_rejects_an_unrecognized_board_archive_schema(tmp_path):
    database = tmp_path / "agent_state.sqlite"
    _legacy_agent_db(database, "task-legacy")
    with closing(sqlite3.connect(database)) as con, con:
        con.execute("CREATE TABLE agent_blackboard_unscoped_archive (board_id TEXT)")
    with pytest.raises(DurableSchemaMismatchError, match="unsupported agent_state schema object definition"):
        AgentStateStore(database).events("history:task-legacy")


def test_update_migration_invalidates_untyped_verification_receipts_and_preserves_history(tmp_path):
    state = tmp_path / "state"
    state.mkdir()
    ensure_state_version(state, target_version=16)
    database = state / "agent_state.sqlite"
    store = AgentStateStore(database)
    store._ensure_schema()
    VerificationStore(store)
    legacy = {
        "receipt_id": "receipt-legacy", "task_id": "task-legacy", "criterion": "review",
        "evidence_id": "old-evidence", "passed": True,
    }
    current = {
        "receipt_id": "receipt-current", "task_id": "task-current", "criterion": "review",
        "owner": "agent", "change_intent_id": "", "evidence_id": "evidence-current",
        "command_id": "", "repository_revision": "", "mutation_generation": 0,
        "evidence_type": "source_review", "observed_at": 10.0, "expires_at": None,
        "passed": True, "details": {},
    }
    for receipt in (legacy, current):
        result = store.append(AgentEvent.create(
            f"verification:{receipt['task_id']}", "verification.receipt_recorded", receipt,
            idempotency_key=f"rcpt_{receipt['receipt_id']}", actor="agent",
        ))
        assert result.succeeded()
    with closing(sqlite3.connect(database)) as con, con:
        con.execute("INSERT INTO agent_verification_receipts VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", (
            "receipt-legacy", "task-legacy", "review", "", "old-evidence", "", "", 1.0,
            None, 1, "{}",
        ))
        con.execute("INSERT INTO agent_verification_receipts VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", (
            "receipt-current", "task-current", "review", "", "evidence-current", "", "", 10.0,
            None, 1, json.dumps({"_verification_receipt": {
                "schema": "verification_receipt_metadata.v1", "owner": "agent",
                "mutation_generation": 0, "evidence_type": "source_review",
            }}),
        ))
        _ensure_projection_schema(con)
        con.execute("INSERT INTO agent_tasks_projection VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", (
            "task-legacy", "completed", "agent", "lease-1", json.dumps({
                "title": "Review legacy task", "description": "",
                "acceptance_criteria": ["review"], "scope": "task",
                "non_goals": [], "constraints": [], "risk_profile": "normal",
                "slo_profile": {},
            }), "{}",
            json.dumps({"phase": "", "next_action": "", "affected_paths": [],
                        "evidence_ids": [], "blockers": [], "state_data": {}}),
            json.dumps({"review": "receipt-legacy"}), 0.0, 1.0, 2.0,
        ))

    result = run_state_migrations(state)

    assert result["version"] == CURRENT_STATE_VERSION
    assert len(result["backups"]) == 1
    with closing(sqlite3.connect(database)) as con:
        assert con.execute(
            "SELECT receipt_id FROM agent_verification_receipts ORDER BY receipt_id"
        ).fetchall() == [("receipt-current",)]
        assert con.execute(
            "SELECT payload FROM agent_events WHERE idempotency_key='rcpt_receipt-legacy'"
        ).fetchone() is not None
        assert con.execute(
            "SELECT status, owner, lease_id, receipts FROM agent_tasks_projection WHERE task_id='task-legacy'"
        ).fetchone() == ("active", "", "", "{}")
        task_event_kinds = [row[0] for row in con.execute(
            "SELECT kind FROM agent_events WHERE stream_id='task:task-legacy' ORDER BY seq"
        )]
        assert "task.receipts_invalidated" in task_event_kinds
        assert task_event_kinds[-1] == "task.contract_revised"
        assert con.execute("PRAGMA quick_check").fetchone() == ("ok",)


def test_update_migration_refuses_contract_without_a_recoverable_goal(tmp_path):
    state = tmp_path / "state"
    state.mkdir()
    ensure_state_version(state, target_version=16)
    database = state / "agent_state.sqlite"
    store = AgentStateStore(database)
    store._ensure_schema()
    with closing(sqlite3.connect(database)) as con, con:
        _ensure_projection_schema(con)
        con.execute("INSERT INTO agent_tasks_projection VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", (
            "task-no-goal", "active", "agent", "", "{}", "{}",
            json.dumps({"phase": "", "next_action": "", "affected_paths": [],
                        "evidence_ids": [], "blockers": [], "state_data": {}}),
            "{}", 0.0, 1.0, 2.0,
        ))
    original = database.read_bytes()

    with pytest.raises(StateMigrationError, match="contract cannot be canonicalized") as error:
        run_state_migrations(state)

    assert read_state_version(state) == 16
    assert database.read_bytes() == original
    assert (error.value.backup_path / "manifest.json").is_file()


def test_update_migration_refuses_receipt_invalidation_without_history(tmp_path):
    state = tmp_path / "state"
    state.mkdir()
    ensure_state_version(state, target_version=16)
    database = state / "agent_state.sqlite"
    store = AgentStateStore(database)
    store._ensure_schema()
    VerificationStore(store)
    with closing(sqlite3.connect(database)) as con, con:
        con.execute("INSERT INTO agent_verification_receipts VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", (
            "receipt-unbacked", "task-legacy", "review", "", "old-evidence", "", "", 1.0,
            None, 1, "{}",
        ))
    original = database.read_bytes()

    with pytest.raises(StateMigrationError, match="noncanonical verification receipt") as error:
        run_state_migrations(state)

    assert read_state_version(state) == 16
    assert database.read_bytes() == original
    assert (error.value.backup_path / "manifest.json").is_file()
    with closing(sqlite3.connect(database)) as con:
        assert con.execute("SELECT receipt_id FROM agent_verification_receipts").fetchone() == (
            "receipt-unbacked",
        )


def test_update_migration_conflict_preserves_both_histories_without_mutation(tmp_path):
    state = tmp_path / "state"
    state.mkdir()
    ensure_state_version(state, target_version=14)
    _legacy_agent_db(state / "agent_state.sqlite3", "task-legacy")
    _legacy_agent_db(state / "agent_state.sqlite", "task-current")
    original_files = {
        name: (state / name).read_bytes()
        for name in ("agent_state.sqlite3", "agent_state.sqlite")
    }

    with pytest.raises(StateMigrationError, match="canonical Agent State database exists beside a non-empty legacy database") as error:
        run_state_migrations(state)

    assert read_state_version(state) == 14
    assert {name: (state / name).read_bytes() for name in original_files} == original_files
    assert (error.value.backup_path / "manifest.json").is_file()


def test_legacy_path_conversion_uses_verified_backup(tmp_path):
    state = tmp_path / "state"
    state.mkdir()
    ensure_state_version(state, target_version=14)
    _legacy_agent_db(state / "agent_state.sqlite3", "task-legacy")

    result = run_state_migrations(state)

    assert result["status"] == "migrated"
    assert len(result["backups"]) == 1
    backup = Path(result["backups"][0])
    assert read_state_version(backup) == 14
    with closing(sqlite3.connect(backup / "agent_state.sqlite3")) as con:
        assert con.execute(
            "SELECT payload FROM agent_events WHERE stream_id='history:task-legacy'"
        ).fetchone()
    assert read_state_version(state) == CURRENT_STATE_VERSION
    assert not (state / "agent_state.sqlite3").exists()
    assert (state / "archives/agent-state-filename-v1/agent_state.sqlite3").is_file()
    assert (state / "agent_state.sqlite").exists()
    assert not (backup / "agent_state.sqlite").exists()
