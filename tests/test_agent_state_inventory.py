from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path

from local_ai_hub.agent_state_inventory import inspect_agent_state_inventory


def test_inventory_classifies_retrieval_review_storage_as_local(tmp_path: Path):
    from local_ai_hub.retrieval_candidates import CANDIDATE_SCHEMA

    with closing(sqlite3.connect(tmp_path / "agent_state.sqlite")) as con:
        for statement in CANDIDATE_SCHEMA.values():
            con.execute(statement)
        con.commit()
    result = inspect_agent_state_inventory(tmp_path)
    assert result["success"] and result["complete"]
    assert result["row_values_read"] is False
    assert result["classification_is_export_authority"] is False
    assert result["mixed_json_fields_require_projection_review"] is True
    for table in result["tables"]:
        assert table["state"] == "classified"
        assert {field["classification"] for field in table["fields"]} == {"L"}


def test_inventory_rejects_missing_or_symlinked_db(tmp_path: Path):
    res = inspect_agent_state_inventory(tmp_path)
    assert not res["success"]
    assert res["reason"] == "database_unavailable"


def test_inventory_rejects_sidecars_present(tmp_path: Path):
    db = tmp_path / "agent_state.sqlite"
    db.write_bytes(b"SQLite format 3\x00")
    wal = tmp_path / "agent_state.sqlite-wal"
    wal.write_bytes(b"wal content")
    res = inspect_agent_state_inventory(tmp_path)
    assert not res["success"]
    assert res["reason"] == "offline_snapshot_required"


def test_inventory_classifies_tables(tmp_path: Path):
    db = tmp_path / "agent_state.sqlite"
    with closing(sqlite3.connect(db)) as con:
        con.execute("CREATE TABLE agent_tasks_projection (task_id TEXT, status TEXT, contract TEXT, checkpoint TEXT, context TEXT, owner TEXT, created_at REAL, updated_at REAL, lease_id TEXT, receipts TEXT, heartbeat_expires_at REAL)")
        con.execute("CREATE TABLE agent_project_projection_records (repo_root TEXT, record_kind TEXT, record_id TEXT)")
        con.execute("CREATE TABLE agent_project_projection_snapshots (repo_root TEXT, generation TEXT)")
        con.execute("CREATE TABLE _hub_agent_state_filename_migration (migration_id TEXT, source_sha256 TEXT)")
        con.execute("CREATE TABLE agent_questions (question_id TEXT, root TEXT, session_id TEXT, task_id TEXT, question TEXT, answer TEXT, status TEXT, asked_by TEXT, answered_by TEXT, created_at REAL, answered_at REAL)")
        con.execute("CREATE TABLE agent_knowledge_links (link_id TEXT, source_id TEXT, target_id TEXT, relationship TEXT, path TEXT, revision TEXT, valid INTEGER, created_at REAL)")
        con.execute("CREATE TABLE laya_candidates (candidate_id TEXT, repository_scope TEXT, task_id TEXT, session_id TEXT, group_id TEXT, content_hash TEXT, status TEXT, candidate_json TEXT, created_at REAL, updated_at REAL)")
        con.execute("CREATE TABLE laya_candidate_events (event_id TEXT, candidate_id TEXT, repository_scope TEXT, task_id TEXT, action TEXT, metadata_json TEXT, created_at REAL)")
        con.execute("CREATE TABLE laya_dataset_snapshots (snapshot_id TEXT, repository_scope TEXT, snapshot_hash TEXT, status TEXT, manifest_json TEXT, created_at REAL)")
        con.execute("CREATE TABLE laya_dataset_assignments (snapshot_id TEXT, candidate_id TEXT, group_id TEXT, split_name TEXT, content_hash TEXT)")
        con.execute("CREATE TABLE leases (lease_id TEXT, owner TEXT, root_id TEXT, root_path TEXT, path TEXT, purpose TEXT, created_at REAL, expires_at REAL)")
        con.execute("CREATE TABLE lease_waits (owner TEXT, blocked_by TEXT, root_id TEXT, requested_path TEXT, updated_at REAL)")
        con.execute("CREATE VIRTUAL TABLE agent_incidents_fts USING fts5(operation_class, error_class, redacted_message, root_cause, verified_fix, affected_paths)")
        con.execute("CREATE TABLE inventory_fixture (value TEXT)")
        con.execute("CREATE INDEX inventory_fixture_value ON inventory_fixture(value)")
        con.execute("ANALYZE inventory_fixture")
        con.execute("DROP TABLE inventory_fixture")
        con.commit()
    res = inspect_agent_state_inventory(tmp_path)
    assert res["success"]
    assert res["complete"]
    assert all(table["state"] == "classified" for table in res["tables"])
    assert any(t["table"] == "agent_tasks_projection" and t["state"] == "classified" for t in res["tables"])
    assert any(t["table"] == "agent_project_projection_records" and t["state"] == "classified" for t in res["tables"])
    assert any(t["table"] == "agent_project_projection_snapshots" and t["state"] == "classified" for t in res["tables"])
    assert any(t["table"] == "_hub_agent_state_filename_migration" and t["state"] == "classified" for t in res["tables"])


def test_inventory_classifies_every_table_created_by_agent_state_store(tmp_path: Path):
    from local_ai_hub.agent_events import AgentStateStore
    from local_ai_hub.agent_state_inventory import _SCHEMA

    store = AgentStateStore(tmp_path / "agent_state.sqlite")
    store._ensure_schema()

    res = inspect_agent_state_inventory(tmp_path)

    assert res["success"] is True
    assert res["complete"] is True
    assert res["canonical_cutover_supported"] is False
    assert res["row_values_read"] is False
    assert res["tables"]
    assert all(table["state"] == "classified" for table in res["tables"])
    assert all(
        owner.strip() and consumers.strip() and fields
        for owner, consumers, fields in _SCHEMA.values()
    )
