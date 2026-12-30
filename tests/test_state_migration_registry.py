from __future__ import annotations

import hashlib
import json
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from local_ai_hub.state_lifecycle import CURRENT_STATE_VERSION, read_state_version, write_state_version
from local_ai_hub.laya_candidates import _candidate_hash_matches, _captured_candidate_hash, _canonical_json
from tools import state_migrations as state_migrations_module
from tools import state_migrations
from tools.state_migrations import prepare_canonical_agent_state_database
from tools.state_migrations import StateMigrationError, discard_stale_migration_artifacts, run_state_migrations


def _state_with_v6_agent_schema(root: Path, *, old_embeddings: bool = False, version: int | None = 6) -> Path:
    root.mkdir()
    if version is not None:
        write_state_version(root, version=version)
    database = root / "agent_state.sqlite"
    with closing(sqlite3.connect(database)) as con:
        con.execute("PRAGMA user_version=1")
        con.execute(
            """CREATE TABLE agent_entity_relations (
                relation_id TEXT PRIMARY KEY,
                source_entity TEXT NOT NULL,
                relation TEXT NOT NULL,
                target_entity TEXT NOT NULL,
                weight REAL NOT NULL DEFAULT 1.0,
                metadata TEXT NOT NULL DEFAULT '{}',
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL
            )"""
        )
        con.execute("CREATE INDEX idx_entity_rel_source ON agent_entity_relations(source_entity)")
        con.execute("CREATE INDEX idx_entity_rel_target ON agent_entity_relations(target_entity)")
        con.execute("CREATE INDEX idx_entity_rel_type ON agent_entity_relations(relation)")
        con.execute(
            "INSERT INTO agent_entity_relations VALUES(?,?,?,?,?,?,?,?)",
            (
                "relation-1", "source", "links", "target", 0.75,
                json.dumps({"root": "C:/repo", "provenance": {"repository_id": "repo-1"}}),
                1.0, 2.0,
            ),
        )
        if old_embeddings:
            con.execute(
                """CREATE TABLE agent_memory_embeddings (
                    record_id TEXT PRIMARY KEY, embedding TEXT NOT NULL, created_at REAL NOT NULL
                )"""
            )
            con.execute("INSERT INTO agent_memory_embeddings VALUES('memory-1','[0.1,0.2]',3.0)")
        else:
            con.execute(
                """CREATE TABLE agent_memory_embeddings (
                    record_id TEXT PRIMARY KEY,
                    embedding TEXT NOT NULL,
                    created_at REAL NOT NULL,
                    embedding_space_id TEXT NOT NULL DEFAULT '',
                    model_name TEXT NOT NULL DEFAULT '',
                    dimension INTEGER NOT NULL DEFAULT 0
                )"""
            )
        con.commit()
    return database


def _create_v5_board_database(state: Path) -> Path:
    database = state / "agent_board.sqlite"
    with closing(sqlite3.connect(database)) as con:
        con.executescript("""
            CREATE TABLE agent_board_items (
                item_id TEXT PRIMARY KEY, title TEXT NOT NULL, status TEXT NOT NULL,
                priority TEXT NOT NULL DEFAULT 'medium', labels_json TEXT NOT NULL DEFAULT '[]',
                assignee TEXT NOT NULL DEFAULT '', milestone TEXT NOT NULL DEFAULT '',
                linked_task_id TEXT NOT NULL DEFAULT '', details_json TEXT NOT NULL DEFAULT '{}',
                created_at REAL NOT NULL, updated_at REAL NOT NULL
            );
            CREATE TABLE agent_milestones (
                name TEXT PRIMARY KEY, target_date TEXT NOT NULL DEFAULT '',
                description TEXT NOT NULL DEFAULT '', created_at REAL NOT NULL
            );
            INSERT INTO agent_board_items VALUES
                ('item-1','Ship cleanup','active','medium','[]','','','','{}',1.0,2.0);
        """)
    return database


def _create_v8_endpoint_stats_database(state: Path, *, unknown_legacy_schema: bool = False) -> Path:
    database = state / "endpoint_stats.sqlite3"
    columns = [
        "scope_root TEXT NOT NULL DEFAULT ''",
        "item_type TEXT NOT NULL",
        "item_name TEXT NOT NULL",
        "calls INTEGER NOT NULL DEFAULT 0",
        "success_calls INTEGER NOT NULL DEFAULT 0",
        "fail_calls INTEGER NOT NULL DEFAULT 0",
        *(f"b{i} INTEGER NOT NULL DEFAULT 0" for i in range(14)),
        "last_used REAL NOT NULL DEFAULT 0",
        "PRIMARY KEY(scope_root, item_type, item_name)",
    ]
    with closing(sqlite3.connect(database)) as con:
        con.execute("PRAGMA journal_mode=WAL")
        con.execute("CREATE TABLE endpoint_stats (" + ", ".join(columns) + ")")
        if not unknown_legacy_schema:
            con.execute("CREATE TABLE endpoint_stats_exact (" + ", ".join(columns) + ")")
            con.execute(
                "INSERT INTO endpoint_stats(scope_root,item_type,item_name,calls,success_calls,fail_calls,b0,b1,last_used) "
                "VALUES('shared','mcp','legacy-tool',3,2,1,2,1,123.0)"
            )
            con.execute(
                "INSERT INTO endpoint_stats_exact(scope_root,item_type,item_name,calls,success_calls,b0,last_used) "
                "VALUES('root:exact','mcp','current-tool',1,1,1,456.0)"
            )
            con.execute("CREATE INDEX idx_ep_stats_root ON endpoint_stats(scope_root)")
            con.execute("CREATE INDEX idx_ep_stats_item ON endpoint_stats(item_type, item_name)")
        else:
            con.execute("DROP TABLE endpoint_stats")
            con.execute("CREATE TABLE endpoint_stats(scope_root TEXT, item_type TEXT, item_name TEXT)")
            con.execute("INSERT INTO endpoint_stats VALUES('shared','mcp','legacy-tool')")
        con.commit()
    return database


def _create_incidents_table(con: sqlite3.Connection) -> None:
    con.execute("""CREATE TABLE agent_incidents (
        incident_id TEXT PRIMARY KEY, operation_class TEXT NOT NULL, error_class TEXT NOT NULL,
        signature_hash TEXT NOT NULL, redacted_message TEXT NOT NULL, state_revision TEXT NOT NULL,
        attempts INTEGER NOT NULL, evidence_ids TEXT NOT NULL, root_cause TEXT, verified_fix TEXT,
        confidence REAL NOT NULL, resolved INTEGER NOT NULL, created_at REAL NOT NULL,
        updated_at REAL NOT NULL, expires_at REAL, affected_paths TEXT NOT NULL DEFAULT '[]',
        ignored INTEGER NOT NULL DEFAULT 0, repository_key TEXT NOT NULL DEFAULT ''
    )""")


def test_v10_to_v11_normalizes_incident_placeholder(tmp_path: Path):
    state = tmp_path / "state"
    database = _state_with_v6_agent_schema(state)
    run_state_migrations(state, target_version=10)
    with closing(sqlite3.connect(database)) as con:
        _create_incidents_table(con)
        con.executemany(
            "INSERT INTO agent_incidents (incident_id,operation_class,error_class,signature_hash,"
            "redacted_message,state_revision,attempts,evidence_ids,root_cause,verified_fix,confidence,"
            "resolved,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            [
                ("old", "command", "failure", "hash1", "message", "rev", 2, "[]", "cause", " ReSoLvEd ", 1.0, 1, 1.0, 2.0),
                ("open", "command", "failure", "hash2", "message", "rev", 1, "[]", None, None, 0.0, 0, 1.0, 2.0),
            ],
        )
        con.commit()

    result = run_state_migrations(state, target_version=11)

    assert result["status"] == "migrated"
    assert read_state_version(state) == 11
    with closing(sqlite3.connect(database)) as con:
        assert con.execute(
            "SELECT incident_id,verified_fix,resolved,root_cause FROM agent_incidents ORDER BY incident_id"
        ).fetchall() == [("old", None, 0, "cause"), ("open", None, 0, None)]


def test_v10_to_v11_rejects_unknown_incident_schema_with_backup(tmp_path: Path):
    state = tmp_path / "state"
    database = _state_with_v6_agent_schema(state)
    run_state_migrations(state, target_version=10)
    with closing(sqlite3.connect(database)) as con:
        con.execute("CREATE TABLE agent_incidents (incident_id TEXT, verified_fix TEXT)")
        con.execute("INSERT INTO agent_incidents VALUES ('old','resolved')")
        con.commit()
    before = database.read_bytes()

    with pytest.raises(StateMigrationError) as failure:
        run_state_migrations(state)

    assert failure.value.backup_path.is_dir()
    assert read_state_version(state) == 10
    assert database.read_bytes() == before


def test_v11_to_v12_invalidates_only_noncanonical_work_order_receipts(tmp_path: Path):
    state = tmp_path / "state"
    state.mkdir()
    write_state_version(state, version=11)
    database = state / "work_orders.sqlite3"
    with closing(sqlite3.connect(database)) as con:
        con.execute(
            """CREATE TABLE work_orders(
                work_id TEXT PRIMARY KEY, root TEXT NOT NULL, task TEXT NOT NULL,
                state TEXT NOT NULL, payload_json TEXT NOT NULL, result_json TEXT NOT NULL DEFAULT '{}',
                cancel_requested INTEGER NOT NULL DEFAULT 0, created_at REAL NOT NULL, updated_at REAL NOT NULL
            )"""
        )
        legacy = {"receipt_id": "old", "task_id": "task-1", "criterion": "tests", "passed": True}
        canonical = {
            "receipt_id": "new", "task_id": "task-2", "criterion": "review", "owner": "agent",
            "change_intent_id": "", "evidence_id": "ev-1", "command_id": "",
            "repository_revision": "rev-1", "mutation_generation": 0,
            "evidence_type": "source_review", "observed_at": 1.0, "expires_at": None,
            "passed": True, "details": {},
        }
        con.executemany(
            "INSERT INTO work_orders(work_id,root,task,state,payload_json,result_json,created_at,updated_at) "
            "VALUES(?,?,?,?,?,?,?,?)",
            [
                ("old-work", "C:/repo", "old", "complete", "{}", json.dumps({
                    "summary": "preserve report", "verification_receipts": [legacy],
                    "verification": {"receipt_gate": {"complete": True, "unsatisfied_criteria": []}},
                }), 1.0, 2.0),
                ("new-work", "C:/repo", "new", "complete", "{}", json.dumps({
                    "summary": "current", "verification_receipts": [canonical],
                }), 1.0, 2.0),
            ],
        )
        con.commit()

    result = run_state_migrations(state)

    assert result["status"] == "migrated"
    assert result["version"] == CURRENT_STATE_VERSION
    assert read_state_version(state) == CURRENT_STATE_VERSION
    assert result["backups"]
    with closing(sqlite3.connect(database)) as con:
        rows = {
            work_id: (status, json.loads(raw))
            for work_id, status, raw in con.execute(
                "SELECT work_id,state,result_json FROM work_orders ORDER BY work_id"
            )
        }
    status, old_result = rows["old-work"]
    assert status == "needs_agent"
    assert old_result["summary"] == "preserve report"
    assert old_result["verification_receipts"] == []
    assert old_result["verification"]["receipt_gate"]["complete"] is False
    assert old_result["verification"]["receipt_gate"]["unsatisfied_criteria"] == ["tests"]
    assert rows["new-work"][0] == "complete"
    assert rows["new-work"][1]["verification_receipts"] == [canonical]


def test_v8_to_v9_migration_archives_basename_stats_and_runtime_uses_exact_table_only(tmp_path: Path):
    from local_ai_hub.endpoint_stats import EndpointStatsStore

    state = tmp_path / "state"
    state.mkdir()
    write_state_version(state, version=8)
    database = _create_v8_endpoint_stats_database(state)

    result = run_state_migrations(state, target_version=9)

    assert result["status"] == "migrated"
    assert read_state_version(state) == 9
    with closing(sqlite3.connect(database)) as con:
        tables = {row[0] for row in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        assert "endpoint_stats" not in tables
        assert "endpoint_stats_basename_archive" in tables
        assert con.execute(
            "SELECT scope_root,item_type,item_name,calls,success_calls,fail_calls,b0,b1,last_used "
            "FROM endpoint_stats_basename_archive"
        ).fetchone() == ("shared", "mcp", "legacy-tool", 3, 2, 1, 2, 1, 123.0)
        assert con.execute(
            "SELECT scope_root,item_type,item_name,calls,success_calls,b0,last_used FROM endpoint_stats_exact"
        ).fetchone() == ("root:exact", "mcp", "current-tool", 1, 1, 1, 456.0)
        assert con.execute("PRAGMA integrity_check").fetchone() == ("ok",)

    store = EndpointStatsStore(state)
    store.close()
    with closing(sqlite3.connect(database)) as con:
        tables = {row[0] for row in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert "endpoint_stats" not in tables


def test_v8_to_v9_unknown_endpoint_stats_schema_preserves_live_state_and_backup(tmp_path: Path):
    state = tmp_path / "state"
    state.mkdir()
    write_state_version(state, version=8)
    database = _create_v8_endpoint_stats_database(state, unknown_legacy_schema=True)
    before = database.read_bytes()

    with pytest.raises(StateMigrationError) as failure:
        run_state_migrations(state)

    assert failure.value.backup_path.is_dir()
    assert database.read_bytes() == before
    with closing(sqlite3.connect(database)) as con:
        tables = {row[0] for row in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert "endpoint_stats" in tables
    assert "endpoint_stats_basename_archive" not in tables


def _laya_pre_runtime_metadata() -> dict[str, object]:
    return {
        "decision_id": "decision-1", "success": True, "mode": "advisory", "status": "success",
        "category": "retrieval_strategy", "repository_id": "repo-1", "task_id": "task-1",
        "session_id": "session-1", "provider_label": "generic_mcp", "suggestion": "local",
        "reason_codes": [], "evidence_ids": [], "model_estimate": None, "uncertainty": None,
        "execution_verification": None,
    }


def _create_telemetry_database(state: Path, *, legacy: bool = True, bad_schema: bool = False) -> Path:
    from local_ai_hub.telemetry import TelemetryStore

    database = state / "telemetry.sqlite3"
    if bad_schema:
        with closing(sqlite3.connect(database)) as con:
            con.execute("CREATE TABLE snapshots (id INTEGER PRIMARY KEY, metrics_json TEXT NOT NULL)")
        return database
    TelemetryStore(state).close()
    with closing(sqlite3.connect(database)) as con:
        con.execute("ALTER TABLE events DROP COLUMN queue_wait_measured")
        con.execute("ALTER TABLE events DROP COLUMN service_measured")
        metadata = _laya_pre_runtime_metadata()
        if not legacy:
            metadata.update({
                "runtime_latency_ms": 12.0, "inference_latency_ms": 8.0, "queue_wait_ms": 1.0,
                "backend": "onnx", "fallback_used": False, "fallback_reason": None,
            })
        con.execute(
            "INSERT INTO snapshots(created_at,name,metrics_json) VALUES(1.0,'laya_decision',?)",
            (json.dumps(metadata),),
        )
        con.commit()
    return database


def test_v9_to_v10_migrates_exact_legacy_laya_snapshot_and_preserves_values(tmp_path: Path):
    state = tmp_path / "state"
    _state_with_v6_agent_schema(state)
    # Bring the fixture to v9 first, then add an old-format telemetry record.
    run_state_migrations(state, target_version=9)
    database = _create_telemetry_database(state)

    result = run_state_migrations(state)

    assert result["status"] == "migrated"
    assert read_state_version(state) == CURRENT_STATE_VERSION
    with closing(sqlite3.connect(database)) as con:
        stored = json.loads(con.execute("SELECT metrics_json FROM snapshots WHERE name='laya_decision'").fetchone()[0])
    assert stored == {
        **_laya_pre_runtime_metadata(), "execution_receipt": None,
        "baseline_available": False, "baseline_match": None,
        "runtime_latency_ms": None, "inference_latency_ms": None,
        "queue_wait_ms": None, "backend": None, "fallback_used": None, "fallback_reason": None,
    }


def test_v9_to_v10_unsupported_snapshot_schema_preserves_state_and_backup(tmp_path: Path):
    state = tmp_path / "state"
    _state_with_v6_agent_schema(state)
    run_state_migrations(state, target_version=9)
    database = _create_telemetry_database(state, bad_schema=True)
    before = database.read_bytes()

    with pytest.raises(StateMigrationError) as failure:
        run_state_migrations(state)

    assert failure.value.backup_path.is_dir()
    assert read_state_version(state) == 9
    assert database.read_bytes() == before


def test_v9_to_v10_preserves_ambiguous_duplicate_key_record(tmp_path: Path):
    state = tmp_path / "state"
    _state_with_v6_agent_schema(state)
    run_state_migrations(state, target_version=9)
    database = _create_telemetry_database(state)
    with closing(sqlite3.connect(database)) as con:
        raw = con.execute("SELECT metrics_json FROM snapshots WHERE name='laya_decision'").fetchone()[0]
        ambiguous = raw.replace('"decision_id": "decision-1"', '"decision_id": "shadowed", "decision_id": "decision-1"')
        con.execute("UPDATE snapshots SET metrics_json=? WHERE name='laya_decision'", (ambiguous,))
        con.commit()

    run_state_migrations(state)

    with closing(sqlite3.connect(database)) as con:
        stored = con.execute("SELECT metrics_json FROM snapshots WHERE name='laya_decision'").fetchone()[0]
    assert stored == ambiguous


def test_v6_to_v7_migration_converts_exact_agent_schema_and_preserves_rows(tmp_path: Path):
    database = _state_with_v6_agent_schema(tmp_path / "state")

    result = run_state_migrations(tmp_path / "state")

    assert CURRENT_STATE_VERSION == 24
    assert result["status"] == "migrated"
    assert read_state_version(tmp_path / "state") == CURRENT_STATE_VERSION
    with closing(sqlite3.connect(database)) as con:
        relation = con.execute(
            "SELECT relation_id,source_entity,relation,target_entity,weight,metadata,created_at,updated_at,repository_id "
            "FROM agent_entity_relations"
        ).fetchone()
        assert relation == (
            "relation-1", "source", "links", "target", 0.75,
            json.dumps({"root": "C:/repo", "provenance": {"repository_id": "repo-1"}}),
            1.0, 2.0, "",
        )
        assert con.execute("SELECT name FROM sqlite_master WHERE type='index' AND name LIKE 'idx_entity_rel_%' ORDER BY name").fetchall() == [
            ("idx_entity_rel_source",), ("idx_entity_rel_target",), ("idx_entity_rel_type",),
        ]
        assert [row[1] for row in con.execute("PRAGMA table_info(agent_memory_embeddings)")] == [
            "record_id", "embedding", "created_at", "embedding_space_id", "model_name", "dimension",
        ]


def test_v15_to_v16_migration_binds_laya_candidate_hash_to_task_identity(tmp_path: Path):
    from local_ai_hub.laya_candidates import _candidate_content_hash, _captured_candidate_hash
    from tools.state_migrations import _migrate_laya_candidate_hashes_15_to_16

    state = tmp_path / "state"
    state.mkdir()
    database = state / "agent_state.sqlite"
    candidate_json = json.dumps({"state": "captured", "targets": {}, "label_status": "pending",
                                 "label_provenance": {"events": []}})
    legacy_hash = _captured_candidate_hash(candidate_json)
    with closing(sqlite3.connect(database)) as con:
        con.execute("""CREATE TABLE laya_candidates (
            candidate_id TEXT PRIMARY KEY, repository_scope TEXT NOT NULL, task_id TEXT NOT NULL,
            session_id TEXT NOT NULL, group_id TEXT NOT NULL, content_hash TEXT NOT NULL,
            status TEXT NOT NULL, candidate_json TEXT NOT NULL, created_at REAL NOT NULL,
            updated_at REAL NOT NULL, UNIQUE(repository_scope, content_hash))""")
        con.execute("INSERT INTO laya_candidates VALUES(?,?,?,?,?,?,?,?,?,?)", (
            "candidate-1", "repo-scope", "task-1", "session-1", "group-1", legacy_hash,
            "pending", candidate_json, 1.0, 1.0,
        ))
        con.commit()

    _migrate_laya_candidate_hashes_15_to_16(state)

    with closing(sqlite3.connect(database)) as con:
        row = con.execute(
            "SELECT candidate_id,content_hash,candidate_json FROM laya_candidates"
        ).fetchone()
    assert row == (
        "candidate-1",
        _candidate_content_hash("repo-scope", "task-1", "session-1", candidate_json),
        candidate_json,
    )


def test_v15_to_v16_migration_preserves_unknown_candidate_hash_on_failure(tmp_path: Path):
    from tools.state_migrations import _migrate_laya_candidate_hashes_15_to_16

    state = tmp_path / "state"
    state.mkdir()
    database = state / "agent_state.sqlite"
    candidate_json = json.dumps({"state": "captured"})
    with closing(sqlite3.connect(database)) as con:
        con.execute("""CREATE TABLE laya_candidates (
            candidate_id TEXT PRIMARY KEY, repository_scope TEXT NOT NULL, task_id TEXT NOT NULL,
            session_id TEXT NOT NULL, group_id TEXT NOT NULL, content_hash TEXT NOT NULL,
            status TEXT NOT NULL, candidate_json TEXT NOT NULL, created_at REAL NOT NULL,
            updated_at REAL NOT NULL, UNIQUE(repository_scope, content_hash))""")
        con.execute("INSERT INTO laya_candidates VALUES(?,?,?,?,?,?,?,?,?,?)", (
            "candidate-1", "repo-scope", "task-1", "session-1", "group-1", "unknown-hash",
            "pending", candidate_json, 1.0, 1.0,
        ))
        con.commit()

    with pytest.raises(RuntimeError, match="unsupported content hash"):
        _migrate_laya_candidate_hashes_15_to_16(state)

    with closing(sqlite3.connect(database)) as con:
        assert con.execute("SELECT content_hash FROM laya_candidates").fetchone() == ("unknown-hash",)


def test_v12_to_v13_archives_unsigned_problem_decisions_in_projection_and_event_log(tmp_path: Path):
    state = tmp_path / "state"
    state.mkdir()
    write_state_version(state, version=12)
    database = state / "agent_state.sqlite"
    report = {"id": "issue-1", "title": "finding", "criterion": "verify"}
    legacy = {"decision_id": "decision-1", "action": "defer", "reason": "needs review",
              "actor": "owner", "observed_at": 4.0}
    registry = {"_verified_execution_problems": {"issue-1": {
        "report": report, "reported_at": 1.0, "reporter": "owner", "baseline_receipt_id": "",
        "dispositions": [legacy],
    }}}
    checkpoint = json.dumps({"state_data": registry})
    with closing(sqlite3.connect(database)) as con:
        con.execute("""CREATE TABLE agent_tasks_projection(
            task_id TEXT PRIMARY KEY, checkpoint TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'planned', lease_id TEXT NOT NULL DEFAULT '',
            heartbeat_expires_at REAL NOT NULL DEFAULT 0, updated_at REAL NOT NULL DEFAULT 0
        )""")
        con.execute("INSERT INTO agent_tasks_projection(task_id,checkpoint) VALUES('task-1',?)", (checkpoint,))
        con.execute("CREATE TABLE agent_events(event_id TEXT PRIMARY KEY, payload TEXT NOT NULL)")
        con.execute("INSERT INTO agent_events VALUES('event-1',?)", (json.dumps(registry),))
        con.execute("CREATE TABLE agent_snapshots(snapshot_id INTEGER PRIMARY KEY, state TEXT NOT NULL)")
        con.execute("INSERT INTO agent_snapshots VALUES(1,?)", (json.dumps(registry),))
        con.commit()

    result = run_state_migrations(state, target_version=13)

    assert result["version"] == 13
    with closing(sqlite3.connect(database)) as con:
        migrated_checkpoint = json.loads(con.execute(
            "SELECT checkpoint FROM agent_tasks_projection WHERE task_id='task-1'"
        ).fetchone()[0])
        migrated_event = json.loads(con.execute(
            "SELECT payload FROM agent_events WHERE event_id='event-1'"
        ).fetchone()[0])
        migrated_snapshot = json.loads(con.execute(
            "SELECT state FROM agent_snapshots WHERE snapshot_id=1"
        ).fetchone()[0])
    for payload in (migrated_checkpoint["state_data"], migrated_event, migrated_snapshot):
        record = payload["_verified_execution_problems"]["issue-1"]
        assert record["dispositions"] == []
        assert record["historical_dispositions"] == [{"status": "unverified", "entry": legacy}]


def test_v13_to_v14_rewrites_only_obsolete_preprocessing_error_and_preserves_pause(tmp_path: Path):
    from local_ai_hub.preprocess_lexical import initialize_fts_rows

    database = _state_with_v6_agent_schema(tmp_path / "state")
    state = database.parent
    run_state_migrations(state, target_version=13)
    database = state / "preprocess.sqlite3"
    with closing(sqlite3.connect(database)) as con:
        con.execute(
            "CREATE TABLE projects(root TEXT PRIMARY KEY, status TEXT, paused INTEGER, last_error TEXT, phase TEXT)"
        )
        con.execute("""CREATE TABLE file_refs (
            root TEXT NOT NULL, path TEXT NOT NULL, content_hash TEXT NOT NULL,
            size INTEGER NOT NULL, mtime_ns INTEGER NOT NULL DEFAULT 0,
            needs_hash INTEGER NOT NULL DEFAULT 0, rag_hash TEXT,
            last_accessed_at REAL NOT NULL DEFAULT 0, generation INTEGER NOT NULL,
            card_key TEXT, updated_at REAL NOT NULL, centrality_score REAL NOT NULL DEFAULT 0.0,
            PRIMARY KEY(root,path)
        )""")
        initialize_fts_rows(con, allow_create=True)
        con.execute(
            "INSERT INTO file_refs(root,path,content_hash,size,generation,updated_at) VALUES(?,?,?,?,?,?)",
            ("C:/old", "module.py", "old-hash", 10, 1, 1.0),
        )
        con.executemany(
            "INSERT INTO projects VALUES(?,?,?,?,?)",
            [
                ("C:/old", "error", 1, "embedding_space_rebuild_required", "serena"),
                ("C:/other", "error", 0, "unrelated failure", "inventory"),
            ],
        )
        con.commit()

    result = run_state_migrations(state)

    assert result["version"] == CURRENT_STATE_VERSION
    assert read_state_version(state) == CURRENT_STATE_VERSION
    with closing(sqlite3.connect(database)) as con:
        assert con.execute(
            "SELECT root,status,paused,last_error,phase FROM projects ORDER BY root"
        ).fetchall() == [
            ("C:/old", "error", 1,
             "Embedding space metadata is missing. Run an explicit workspace reindex after verifying the configured embedding model.", "lexical"),
            ("C:/other", "error", 0, "unrelated failure", "inventory"),
        ]
        con.execute(
            "UPDATE file_refs SET content_hash='new-hash' WHERE root='C:/old' AND path='module.py'"
        )
        assert con.execute(
            "SELECT revision FROM file_refs_revision WHERE root='C:/old'"
        ).fetchone()[0] == 1


def test_v6_to_v7_migration_upgrades_exact_older_embedding_table(tmp_path: Path):
    database = _state_with_v6_agent_schema(tmp_path / "state", old_embeddings=True)

    run_state_migrations(tmp_path / "state")

    with closing(sqlite3.connect(database)) as con:
        assert con.execute(
            "SELECT record_id,embedding,created_at,embedding_space_id,model_name,dimension "
            "FROM agent_memory_embeddings"
        ).fetchone() == ("memory-1", "[0.1,0.2]", 3.0, "", "", 0)


def test_v6_to_v7_migration_is_idempotent_for_canonical_agent_schema(tmp_path: Path):
    database = _state_with_v6_agent_schema(tmp_path / "state")
    with closing(sqlite3.connect(database)) as con:
        con.execute("ALTER TABLE agent_entity_relations ADD COLUMN repository_id TEXT NOT NULL DEFAULT ''")
        con.commit()

    result = run_state_migrations(tmp_path / "state")

    assert result["status"] == "migrated"
    assert read_state_version(tmp_path / "state") == CURRENT_STATE_VERSION
    with closing(sqlite3.connect(database)) as con:
        assert con.execute("SELECT repository_id FROM agent_entity_relations WHERE relation_id='relation-1'").fetchone() == ("",)


def test_v6_to_v7_migration_rejects_unknown_agent_schema_without_mutating_source(tmp_path: Path):
    database = _state_with_v6_agent_schema(tmp_path / "state")
    with closing(sqlite3.connect(database)) as con:
        con.execute("ALTER TABLE agent_entity_relations ADD COLUMN retired_tenant TEXT")
        con.commit()
    original = database.read_bytes()

    with pytest.raises(StateMigrationError, match="unsupported agent_entity_relations schema"):
        run_state_migrations(tmp_path / "state")

    assert database.read_bytes() == original
    assert read_state_version(tmp_path / "state") == 6


def test_unversioned_v5_state_is_recognized_and_migrated_through_registered_chain(tmp_path: Path):
    from tools.legacy_board_archive import ARCHIVE_NAME, read_legacy_board_archive
    from tools.state_migrations import inspect_state_migration_path

    state = tmp_path / "state"
    database = _state_with_v6_agent_schema(state, old_embeddings=True, version=None)
    database.rename(state / "agent_state.sqlite3")
    database = state / "agent_state.sqlite3"
    _create_v5_board_database(state)

    plan = inspect_state_migration_path(state)
    result = run_state_migrations(state)

    assert plan == {
        "status": "migratable", "version": 6, "backups": [], "migration_count": CURRENT_STATE_VERSION - 6,
    }
    assert result["status"] == "migrated"
    assert read_state_version(state) == CURRENT_STATE_VERSION
    archive = state / state_migrations_module._AGENT_STATE_FILENAME_ARCHIVE
    assert not database.exists() and archive.is_file()
    assert state_migrations_module._verified_filename_migration(state / "agent_state.sqlite", archive)
    assert not (state / "agent_board.sqlite").exists()
    assert read_legacy_board_archive(state) == [{
        "item_id": "item-1", "title": "Ship cleanup", "status": "active", "priority": "medium",
        "assignee": "", "milestone": "", "linked_task_id": "", "created_at": 1.0,
        "updated_at": 2.0, "labels": [], "details": {},
    }]
    assert (state / ARCHIVE_NAME).is_file()
    with closing(sqlite3.connect(state / "agent_state.sqlite")) as con:
        assert con.execute("SELECT repository_id FROM agent_entity_relations WHERE relation_id='relation-1'").fetchone() == ("",)
        assert con.execute(
            "SELECT record_id, embedding, created_at, embedding_space_id, model_name, dimension "
            "FROM agent_memory_embeddings WHERE record_id='memory-1'"
        ).fetchone() == ("memory-1", "[0.1,0.2]", 3.0, "", "", 0)


@pytest.mark.parametrize("field", ["tenant", "tenant_id", "tenant_key", "tenant_scope"])
def test_unversioned_state_with_retired_memory_tenant_fails_before_migration(tmp_path: Path, field: str):
    from tools.state_migrations import inspect_state_migration_path

    state = tmp_path / "state"
    database = _state_with_v6_agent_schema(state, old_embeddings=True, version=None)
    with closing(sqlite3.connect(database)) as con:
        con.execute("CREATE TABLE agent_memory_records (record_id TEXT, provenance TEXT)")
        con.execute("INSERT INTO agent_memory_records VALUES (?, ?)", ("memory-1", json.dumps({field: "old"})))
        con.commit()
    _create_v5_board_database(state)
    original = database.read_bytes()

    with pytest.raises(RuntimeError, match="retired tenant identity"):
        inspect_state_migration_path(state)

    assert database.read_bytes() == original
    assert not (state / "state_version.json").exists()
    assert not list(tmp_path.glob("state.backup-v*"))


@pytest.mark.parametrize("field", ["tenant", "tenant_id", "tenant_key", "tenant_scope"])
def test_versioned_state_with_retired_memory_tenant_fails_update_preflight(tmp_path: Path, field: str):
    from local_ai_hub.state_lifecycle import write_state_version
    from tools.state_migrations import inspect_state_migration_path

    state = tmp_path / "state"
    database = _state_with_v6_agent_schema(state)
    write_state_version(state, version=13)
    with closing(sqlite3.connect(database)) as con:
        con.execute("CREATE TABLE agent_memory_records (record_id TEXT, provenance TEXT)")
        con.execute("INSERT INTO agent_memory_records VALUES (?, ?)", ("memory-1", json.dumps({field: "old"})))
        con.commit()
    original = database.read_bytes()

    with pytest.raises(RuntimeError, match="retired tenant identity"):
        inspect_state_migration_path(state)

    assert database.read_bytes() == original
    assert read_state_version(state) == 13
    assert not list(tmp_path.glob("state.backup-v*"))


@pytest.mark.parametrize("version", [None, 13])
def test_update_preflight_rejects_malformed_memory_provenance_without_mutation(tmp_path: Path, version: int | None):
    from local_ai_hub.state_lifecycle import write_state_version
    from tools.state_migrations import inspect_state_migration_path

    state = tmp_path / "state"
    database = _state_with_v6_agent_schema(state, old_embeddings=version is None, version=version)
    if version is None:
        _create_v5_board_database(state)
    else:
        write_state_version(state, version=version)
    with closing(sqlite3.connect(database)) as con:
        con.execute("CREATE TABLE agent_memory_records (record_id TEXT, provenance TEXT)")
        con.execute("INSERT INTO agent_memory_records VALUES ('memory-1', '{broken')")
        con.commit()
    original = database.read_bytes()

    with pytest.raises(RuntimeError, match="invalid memory provenance"):
        inspect_state_migration_path(state)

    assert database.read_bytes() == original
    if version is not None:
        assert read_state_version(state) == version
    assert not list(tmp_path.glob("state.backup-v*"))


def test_unversioned_state_with_unrecognized_core_schema_is_not_guessed(tmp_path: Path):
    from tools.state_migrations import inspect_state_migration_path

    state = tmp_path / "state"
    database = _state_with_v6_agent_schema(state, version=None)
    _create_v5_board_database(state)
    original = database.read_bytes()

    with pytest.raises(RuntimeError, match="unsupported data"):
        inspect_state_migration_path(state)

    assert database.read_bytes() == original
    assert not (state / "state_version.json").exists()
    assert not list(tmp_path.glob("state.backup-v*"))


def test_unversioned_v5_with_unknown_board_layout_preserves_live_state_and_backup(tmp_path: Path):
    state = tmp_path / "state"
    database = _state_with_v6_agent_schema(state, old_embeddings=True, version=None)
    board = state / "agent_board.sqlite"
    with closing(sqlite3.connect(board)) as con:
        con.execute("CREATE TABLE unknown_board_rows (value TEXT)")
        con.commit()
    original_agent = database.read_bytes()
    original_board = board.read_bytes()

    with pytest.raises(StateMigrationError, match="unsupported table set") as error:
        run_state_migrations(state)

    assert database.read_bytes() == original_agent
    assert board.read_bytes() == original_board
    assert not (state / "state_version.json").exists()
    assert error.value.backup_path.is_dir()


@pytest.mark.parametrize("centrality_order", ["added", "before_updated_at"])
def test_v6_to_v7_migration_converts_preprocess_schema_and_legacy_fts(tmp_path: Path, centrality_order: str):
    from local_ai_hub.preprocess_lexical import has_canonical_shared_fts
    from tools.preprocess_fts_migration import has_retired_fts

    state = tmp_path / "state"
    state.mkdir()
    write_state_version(state, version=6)
    database = state / "preprocess.sqlite3"
    with closing(sqlite3.connect(database)) as con:
        con.executescript("""
            CREATE TABLE source_index (
                root TEXT NOT NULL, path TEXT NOT NULL, content_hash TEXT NOT NULL,
                text TEXT NOT NULL, updated_at REAL NOT NULL, PRIMARY KEY(root,path)
            );
            CREATE INDEX idx_source_index_hash ON source_index(content_hash);
            CREATE TABLE file_refs (
                root TEXT NOT NULL, path TEXT NOT NULL, content_hash TEXT NOT NULL,
                size INTEGER NOT NULL, mtime_ns INTEGER NOT NULL DEFAULT 0,
                needs_hash INTEGER NOT NULL DEFAULT 0, rag_hash TEXT,
                last_accessed_at REAL NOT NULL DEFAULT 0, generation INTEGER NOT NULL,
                card_key TEXT,
                {centrality_column}
                updated_at REAL NOT NULL, PRIMARY KEY(root,path)
            );
            CREATE TABLE external_index_state (
                root TEXT NOT NULL, backend TEXT NOT NULL, revision_hash TEXT NOT NULL,
                status TEXT NOT NULL, updated_at REAL NOT NULL, error TEXT,
                PRIMARY KEY(root,backend)
            );
            CREATE TABLE file_card_enrichment (
                content_hash TEXT NOT NULL, model TEXT NOT NULL, pipeline_version TEXT NOT NULL,
                status TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0,
                retry_after REAL NOT NULL DEFAULT 0, lease_until REAL NOT NULL DEFAULT 0,
                last_error TEXT, updated_at REAL NOT NULL,
                PRIMARY KEY(content_hash,model,pipeline_version)
            );
            CREATE VIRTUAL TABLE source_fts USING fts5(root UNINDEXED,path UNINDEXED,content);
            INSERT INTO source_index VALUES('w','a.py','h1','source A',1.0);
            INSERT INTO source_index VALUES('w','b.py','h2','source B',2.0);
            INSERT INTO file_refs VALUES({file_refs_values});
            INSERT INTO external_index_state VALUES('w','faiss','rev','error',14,'retry me');
            INSERT INTO file_card_enrichment VALUES('h1','model','v1','ready',2,0,0,NULL,3.0);
            INSERT INTO source_fts(root,path,content) VALUES('w','a.py','duplicate shared text');
            INSERT INTO source_fts(root,path,content) VALUES('w','b.py','duplicate shared text');
        """.format(
            centrality_column="centrality_score REAL NOT NULL DEFAULT 0.0, " if centrality_order == "before_updated_at" else "",
            file_refs_values=(
                "'w','a.py','h1',10,11,0,NULL,12,1,NULL,0.25,13"
                if centrality_order == "before_updated_at"
                else "'w','a.py','h1',10,11,0,NULL,12,1,NULL,13"
            ),
        ))

    result = run_state_migrations(state)

    assert result["status"] == "migrated"
    assert read_state_version(state) == CURRENT_STATE_VERSION
    with closing(sqlite3.connect(database)) as con:
        assert [row[1] for row in con.execute("PRAGMA table_info(source_index)")] == [
            "root", "path", "content_hash", "text", "updated_at", "text_origin",
        ]
        assert con.execute("SELECT path,text_origin FROM source_index ORDER BY path").fetchall() == [
            ("a.py", "unknown"), ("b.py", "unknown"),
        ]
        columns = [row[1] for row in con.execute("PRAGMA table_info(file_refs)")]
        expected_columns = [
            "root", "path", "content_hash", "size", "mtime_ns", "needs_hash", "rag_hash",
            "last_accessed_at", "generation", "card_key",
        ]
        expected_columns += (["centrality_score", "updated_at"] if centrality_order == "before_updated_at" else ["updated_at", "centrality_score"])
        assert columns == expected_columns
        assert con.execute("SELECT root,path,centrality_score FROM file_refs").fetchone() == (
            "w", "a.py", 0.25 if centrality_order == "before_updated_at" else 0.0,
        )
        assert [row[1] for row in con.execute("PRAGMA table_info(external_index_state)")][-1] == "retry_count"
        assert con.execute("SELECT root,backend,revision_hash,status,updated_at,error,retry_count FROM external_index_state").fetchone() == (
            "w", "faiss", "rev", "error", 14.0, "retry me", 0,
        )
        assert [row[1] for row in con.execute("PRAGMA table_info(file_card_enrichment)")] == [
            "content_hash", "model", "pipeline_version", "status", "attempts",
            "retry_after", "lease_until", "claim_id", "last_error", "updated_at",
        ]
        assert con.execute(
            "SELECT content_hash,model,pipeline_version,status,attempts,claim_id,last_error,updated_at "
            "FROM file_card_enrichment"
        ).fetchone() == ("h1", "model", "v1", "ready", 2, None, None, 3.0)
        assert has_canonical_shared_fts(con)
        assert not has_retired_fts(con)
        assert con.execute("SELECT COUNT(*) FROM source_fts_bindings").fetchone() == (2,)
        assert con.execute("SELECT COUNT(*) FROM source_fts_documents").fetchone() == (1,)
        assert con.execute("SELECT path FROM source_fts WHERE source_fts MATCH 'duplicate' ORDER BY path").fetchall() == [
            ("a.py",), ("b.py",),
        ]


def test_operator_migration_creates_verified_backup(tmp_path: Path):
    state = tmp_path / "state"
    database = _state_with_v6_agent_schema(state)

    result = run_state_migrations(state, target_version=7)

    assert result["status"] == "migrated"
    assert len(result["backups"]) == 1
    assert Path(result["backups"][0]).is_dir()
    assert read_state_version(state) == 7
    with closing(sqlite3.connect(database)) as con:
        assert [row[1] for row in con.execute("PRAGMA table_info(agent_entity_relations)")][-1] == "repository_id"


def test_migration_discards_only_its_stale_generated_artifacts(tmp_path: Path):
    state = tmp_path / "state"
    state.mkdir()
    write_state_version(state, version=6)

    def _write_verified_backup(p: Path, v: int, ts: int):
        p.mkdir()
        write_state_version(p, version=v)
        ver_file = p / "state_version.json"
        hasher = hashlib.sha256(ver_file.read_bytes()).hexdigest()
        manifest = {
            "format": 1,
            "kind": "state_migration_backup",
            "source_version": v,
            "timestamp_ns": ts,
            "files": {
                "state_version.json": {"sha256": hasher, "size_bytes": ver_file.stat().st_size}
            }
        }
        (p / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")

    backup_old = tmp_path / "state.backup-v6-1795512446287817100"
    _write_verified_backup(backup_old, 6, 1795512446287817100)

    backup_new = tmp_path / "state.backup-v6-1795512446287817200"
    _write_verified_backup(backup_new, 6, 1795512446287817200)

    stage = tmp_path / ".state.migration-stale"
    stage.mkdir()
    (stage / ".migration_lock.json").write_text(json.dumps({"pid": 99999999}), encoding="utf-8")
    (stage / "partial").write_text("incomplete staging copy", encoding="utf-8")

    unrelated = tmp_path / "state.backup-v6-operator"
    unrelated.mkdir()

    removed = discard_stale_migration_artifacts(state)

    # backup_old (older verified backup) and stale stage are removed
    assert set(removed) == {str(backup_old), str(stage)}
    assert not backup_old.exists() and not stage.exists()
    # backup_new (most recent recovery snapshot) and unrelated are preserved
    assert backup_new.is_dir()
    assert unrelated.is_dir()


def test_stale_artifact_cleanup_is_empty_for_new_state_path(tmp_path: Path):
    state = tmp_path / "state"

    assert discard_stale_migration_artifacts(state) == []
    assert not state.exists()


def test_v7_to_v8_archives_global_board_and_removes_active_database(tmp_path: Path):
    from tools.legacy_board_archive import ARCHIVE_NAME, read_legacy_board_archive

    state = tmp_path / "state"
    state.mkdir()
    write_state_version(state, version=7)
    database = state / "agent_board.sqlite"
    with closing(sqlite3.connect(database)) as con:
        con.executescript("""
            CREATE TABLE agent_board_items (
                item_id TEXT PRIMARY KEY, title TEXT NOT NULL, status TEXT NOT NULL,
                priority TEXT NOT NULL DEFAULT 'medium', labels_json TEXT NOT NULL DEFAULT '[]',
                assignee TEXT NOT NULL DEFAULT '', milestone TEXT NOT NULL DEFAULT '',
                linked_task_id TEXT NOT NULL DEFAULT '', details_json TEXT NOT NULL DEFAULT '{}',
                created_at REAL NOT NULL, updated_at REAL NOT NULL
            );
            CREATE TABLE agent_milestones (
                name TEXT PRIMARY KEY, target_date TEXT NOT NULL DEFAULT '',
                description TEXT NOT NULL DEFAULT '', created_at REAL NOT NULL
            );
            INSERT INTO agent_board_items VALUES
                ('item-1','Ship cleanup','blocked','high','["hub"]','adam','v1','task_old','{"reason":"review"}',1.0,2.0);
            INSERT INTO agent_milestones VALUES ('v1','2026-12-01','First release',1.0);
        """)

    result = run_state_migrations(state)

    assert result["status"] == "migrated"
    assert read_state_version(state) == CURRENT_STATE_VERSION
    assert not database.exists()
    assert (state / ARCHIVE_NAME).is_file()
    assert read_legacy_board_archive(state) == [{
        "item_id": "item-1", "title": "Ship cleanup", "status": "blocked", "priority": "high",
        "assignee": "adam", "milestone": "v1", "linked_task_id": "task_old",
        "created_at": 1.0, "updated_at": 2.0, "labels": ["hub"], "details": {"reason": "review"},
    }]
    document = json.loads((state / ARCHIVE_NAME).read_text(encoding="utf-8"))
    assert document["milestones"] == [{
        "name": "v1", "target_date": "2026-12-01", "description": "First release", "created_at": 1.0,
    }]


def test_v7_to_v8_rejects_unknown_global_board_schema_and_preserves_source(tmp_path: Path):
    state = tmp_path / "state"
    state.mkdir()
    write_state_version(state, version=7)
    database = state / "agent_board.sqlite"
    with closing(sqlite3.connect(database)) as con:
        con.execute("CREATE TABLE unknown_legacy_data (value TEXT)")
        con.execute("INSERT INTO unknown_legacy_data VALUES ('keep')")
    original = database.read_bytes()

    with pytest.raises(StateMigrationError, match="unsupported table set"):
        run_state_migrations(state)

    assert database.read_bytes() == original
    assert read_state_version(state) == 7


def test_v7_to_v8_rejects_orphaned_board_wal_sidecar(tmp_path: Path):
    state = tmp_path / "state"
    state.mkdir()
    write_state_version(state, version=7)
    sidecar = state / "agent_board.sqlite-wal"
    sidecar.write_bytes(b"unmatched WAL data")

    # Sidecar validation precedes creation of any verified backup.
    with pytest.raises(OSError, match="orphan SQLite sidecar"):
        run_state_migrations(state)

    assert sidecar.read_bytes() == b"unmatched WAL data"
    assert read_state_version(state) == 7


def test_runtime_fts_initialization_rejects_legacy_layout(tmp_path: Path):
    from local_ai_hub.preprocess_lexical import initialize_fts_rows

    database = tmp_path / "preprocess.sqlite3"
    with closing(sqlite3.connect(database)) as con:
        con.execute("CREATE VIRTUAL TABLE source_fts USING fts5(root UNINDEXED,path UNINDEXED,content)")
        with pytest.raises(sqlite3.DatabaseError, match="update-time lexical-index migration"):
            initialize_fts_rows(con)
        assert con.execute("SELECT name FROM sqlite_master WHERE name='source_fts_migration'").fetchone() is None


def test_vee_update_migration_blocks_untyped_legacy_task_until_recontracted(tmp_path: Path):
    from local_ai_hub.agent_events import AgentEvent, AgentStateStore
    from local_ai_hub.agent_tasks import CompletionGateError, GoalContract, ScopeContext, TaskStore
    from local_ai_hub.agent_verification import VerificationStore
    from tools.state_migrations import run_state_migrations

    state = tmp_path / "state"
    run_state_migrations(state, target_version=17)
    tasks = TaskStore(AgentStateStore(state / "agent_state.sqlite"))
    canonical = GoalContract("old task", acceptance_criteria=("review source",), slo_profile={
        "verified_execution": {"version": 1, "units": {"review source": {"evidence_type": "source_review"}}},
    })
    tasks.create(canonical,
                 ScopeContext(task_id="legacy-task"), task_id="legacy-task")
    original_creation = tasks.state_store.event_page("task:legacy-task")["events"][0]["payload"]
    VerificationStore(tasks.state_store, task_store=tasks)
    receipt_payload = {
        "receipt_id": "legacy-receipt", "task_id": "legacy-task", "criterion": "review source",
        "change_intent_id": "", "evidence_id": "old-evidence", "command_id": "",
        "repository_revision": "old-revision", "observed_at": 1.0, "expires_at": 0.0,
        "passed": True, "details": {},
    }
    tasks.state_store.append(AgentEvent.create(
        stream_id="verification:legacy-task", kind="verification.receipt_recorded",
        idempotency_key="rcpt_legacy-receipt", payload=receipt_payload,
    ))
    legacy = GoalContract("old task", acceptance_criteria=("review source",)).to_dict()
    legacy.pop("description")
    legacy["title"] = legacy.pop("goal")
    with closing(sqlite3.connect(state / "agent_state.sqlite")) as con:
        con.execute("UPDATE agent_tasks_projection SET contract=? WHERE task_id=?",
                    (json.dumps(legacy), "legacy-task"))
        con.execute("UPDATE agent_tasks_projection SET status='completed',owner='',receipts=? WHERE task_id=?",
                    (json.dumps({"review source": "legacy-receipt"}), "legacy-task"))
        con.execute(
            "INSERT INTO agent_verification_receipts VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            ("legacy-receipt", "legacy-task", "review source", "", "old-evidence", "", "old-revision",
             1.0, 0.0, 1, "{}"),
        )
        con.commit()
    write_state_version(state, version=17)

    database = state / "agent_state.sqlite"
    with closing(sqlite3.connect(database)) as con:
        con.execute(
            "CREATE TRIGGER fail_vee_migration BEFORE UPDATE ON agent_tasks_projection "
            "BEGIN SELECT RAISE(ABORT, 'injected VEE migration failure'); END"
        )
        con.commit()
    original_database = database.read_bytes()
    with pytest.raises(StateMigrationError) as failure:
        run_state_migrations(state)
    backup = failure.value.backup_path
    assert backup.is_dir()
    manifest = json.loads((backup / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["kind"] == "state_migration_backup"
    assert manifest["source_version"] == 17
    for relative_path, metadata in manifest["files"].items():
        payload = (backup / relative_path).read_bytes()
        assert metadata["size_bytes"] == len(payload)
        assert metadata["sha256"] == hashlib.sha256(payload).hexdigest()
    assert read_state_version(state) == 17
    assert database.read_bytes() == original_database

    with closing(sqlite3.connect(database)) as con:
        con.execute("DROP TRIGGER fail_vee_migration")
        con.commit()
    migration = run_state_migrations(state)
    assert migration["status"] == "migrated" and migration["version"] == CURRENT_STATE_VERSION
    assert migration["backups"]
    assert tasks.get("legacy-task").status.value == "active"
    assert tasks.get("legacy-task").verification_receipts == {}
    with closing(sqlite3.connect(state / "agent_state.sqlite")) as con:
        assert con.execute("SELECT COUNT(*) FROM agent_verification_receipts").fetchone() == (0,)
        preserved = con.execute(
            "SELECT payload FROM agent_events WHERE stream_id=? AND idempotency_key=?",
            ("verification:legacy-task", "rcpt_legacy-receipt"),
        ).fetchone()
        assert json.loads(preserved[0]) == receipt_payload

    migrated = tasks.get("legacy-task")
    assert migrated is not None
    assert migrated.contract.goal == "old task"
    assert set(migrated.contract.to_dict()) == set(GoalContract.__dataclass_fields__)
    assert migrated.checkpoint.state_data["contract_history"][0]["contract"]["title"] == "old task"
    config = migrated.contract.slo_profile["verified_execution"]
    assert config["version"] == 1
    assert config["units"]["review source"]["evidence_type"] == "source_review"
    assert migrated.checkpoint.state_data["vee_migration"]["requires_recontract"] is True
    assert "vee_migration_review_required" in migrated.checkpoint.blockers
    event_page = tasks.state_store.event_page("task:legacy-task", after_seq=0, limit=10)
    creation = next(event for event in event_page["events"] if event["kind"] == "task.created")
    assert creation["payload"] == original_creation
    migration_event = next(event for event in event_page["events"] if event["kind"] == "task.contract_revised")
    assert migration_event["payload"]["contract"]["slo_profile"]["verified_execution"] == config
    assert migration_event["payload"]["migration_review_required"] is True
    with pytest.raises(CompletionGateError, match="requires explicit evidence-type recontracting"):
        tasks.validate_completion("legacy-task")
    completion = VerificationStore(tasks.state_store, task_store=tasks).completion("legacy-task")
    recovery = completion.execution["migration_recovery"]
    assert recovery["required"] is True
    assert "task owner" in recovery["action"]
    assert "placeholder source_review value is not proof" in recovery["action"]

    migrated = tasks.claim("legacy-task", "reviewer", actor="reviewer")
    revised = tasks.revise_contract(
        "legacy-task", ["review source"], actor=migrated.owner, reason="review evidence policy",
        expected_revision=2, execution_patch={"units": {"review source": {"evidence_type": "test"}}},
    )
    assert revised.contract.slo_profile["verified_execution"]["units"]["review source"]["evidence_type"] == "test"
    assert "vee_migration" not in revised.checkpoint.state_data
    assert "vee_migration_review_required" not in revised.checkpoint.blockers


def test_vee_update_migration_keeps_empty_goal_uncompletable_until_recontracted(tmp_path: Path):
    from local_ai_hub.agent_events import AgentStateStore
    from local_ai_hub.agent_tasks import CompletionGateError, GoalContract, ScopeContext, TaskStore
    from local_ai_hub.agent_verification import VerificationStore
    from local_ai_hub.verification_rules import complete_task_with_project_rules
    from tools.state_migrations import run_state_migrations

    state = tmp_path / "state"
    run_state_migrations(state, target_version=17)
    repository = tmp_path / "repository"
    repository.mkdir()
    from tests.test_agent_tasks import bootstrap_shared_task_project

    bootstrap_shared_task_project(repository)
    tasks = TaskStore(AgentStateStore(state / "agent_state.sqlite"))
    created = tasks.create(
        GoalContract(
            "obsolete empty goal",
            acceptance_criteria=("review source",),
            slo_profile={"verified_execution": {
                "version": 1, "units": {"review source": {"evidence_type": "test"}},
            }},
        ),
        ScopeContext(task_id="legacy-empty-goal"),
        task_id="legacy-empty-goal",
        repo_root=str(repository),
    )
    with closing(sqlite3.connect(state / "agent_state.sqlite")) as con:
        con.execute(
            "UPDATE agent_tasks_projection SET contract=? WHERE task_id=?",
            (json.dumps(GoalContract("obsolete empty goal").to_dict()), created.task_id),
        )
        con.commit()
    write_state_version(state, version=17)

    migration = run_state_migrations(state)
    assert migration["status"] == "migrated" and migration["version"] == CURRENT_STATE_VERSION
    migrated = tasks.get(created.task_id)
    assert migrated is not None
    assert migrated.contract.acceptance_criteria == ()
    assert migrated.checkpoint.state_data["vee_migration"]["requires_recontract"] is True

    verification = VerificationStore(tasks.state_store, task_store=tasks)
    tasks.set_verification_store(verification)
    with pytest.raises(CompletionGateError, match="canonical verified_execution contract"):
        complete_task_with_project_rules(
            tasks,
            verification,
            created.task_id,
            root=repository,
            state_dir=state,
            current_revision="repo-revision",
            actor=migrated.owner,
        )
    after = tasks.get(created.task_id)
    assert after is not None
    assert after.status is migrated.status
    assert after.checkpoint == migrated.checkpoint


def test_vee_update_migration_restores_creation_only_task_projection(tmp_path: Path):
    from local_ai_hub.agent_events import AgentStateStore
    from local_ai_hub.agent_tasks import GoalContract, ScopeContext, TaskStore

    state = tmp_path / "state"
    run_state_migrations(state, target_version=17)
    tasks = TaskStore(AgentStateStore(state / "agent_state.sqlite"))
    contract = GoalContract("creation only", acceptance_criteria=("review source",), slo_profile={
        "verified_execution": {"version": 1, "units": {"review source": {"evidence_type": "source_review"}}},
    })
    tasks.create(contract, ScopeContext(task_id="lost-projection"), task_id="lost-projection")
    with closing(sqlite3.connect(state / "agent_state.sqlite")) as con:
        con.execute("DELETE FROM agent_tasks_projection WHERE task_id=?", ("lost-projection",))
        con.commit()
    write_state_version(state, version=17)

    result = run_state_migrations(state)

    assert result["status"] == "migrated"
    restored = tasks.get("lost-projection")
    assert restored is not None
    assert restored.contract == contract


def test_vee_update_retains_event_only_task_history_without_reviving_the_task(tmp_path: Path):
    from local_ai_hub.agent_events import AgentEvent, AgentStateStore
    from local_ai_hub.agent_tasks import GoalContract, ScopeContext, TaskStore
    from tools.state_migrations import _migrate_vee_contract_state_17_to_18

    store = AgentStateStore(tmp_path / "agent_state.sqlite")
    tasks = TaskStore(store)
    task_id = "event-only-history"
    contract = GoalContract("Historical task", acceptance_criteria=("review source",), slo_profile={
        "verified_execution": {"version": 1, "units": {"review source": {"evidence_type": "source_review"}}},
    })
    tasks.create(contract, ScopeContext(task_id=task_id), task_id=task_id)
    event = AgentEvent.create(stream_id=f"task:{task_id}", kind="task.checkpointed",
                              idempotency_key="history-checkpoint", payload={"task_id": task_id})
    assert store.append(event).error is None
    with closing(sqlite3.connect(store.db_path)) as con:
        con.execute("DELETE FROM agent_tasks_projection WHERE task_id=?", (task_id,))
        before = con.execute("SELECT * FROM agent_events ORDER BY stream_id, seq").fetchall()
        con.commit()

    _migrate_vee_contract_state_17_to_18(tmp_path)

    with closing(sqlite3.connect(store.db_path)) as con:
        assert con.execute("SELECT * FROM agent_events ORDER BY stream_id, seq").fetchall() == before
        assert con.execute("SELECT 1 FROM agent_tasks_projection WHERE task_id=?", (task_id,)).fetchone() is None


@pytest.mark.parametrize("legacy_units", [
    {"old criterion": {"evidence_type": "source_review"}},
    {"current criterion": {}},
])
def test_vee_update_retains_invalid_execution_units_for_explicit_review(tmp_path: Path, legacy_units):
    from local_ai_hub.agent_events import AgentStateStore
    from local_ai_hub.agent_tasks import GoalContract, ScopeContext, TaskStore
    from tools.state_migrations import _migrate_vee_contract_state_17_to_18

    store = AgentStateStore(tmp_path / "agent_state.sqlite")
    tasks = TaskStore(store)
    task_id = "legacy-stale-execution-units"
    contract = GoalContract("Review", acceptance_criteria=("old criterion",), slo_profile={
        "verified_execution": {"version": 1, "units": {"old criterion": {"evidence_type": "source_review"}}},
    })
    tasks.create(contract, ScopeContext(task_id=task_id), task_id=task_id)
    legacy = {**contract.to_dict(), "acceptance_criteria": ["current criterion"],
              "slo_profile": {"verified_execution": {"version": 1, "units": legacy_units}}}
    with closing(sqlite3.connect(store.db_path)) as con:
        con.execute("UPDATE agent_tasks_projection SET contract=? WHERE task_id=?", (json.dumps(legacy), task_id))
        con.commit()

    _migrate_vee_contract_state_17_to_18(tmp_path)

    migrated = tasks.get(task_id)
    assert migrated.contract.acceptance_criteria == ("current criterion",)
    assert migrated.checkpoint.state_data["vee_migration"]["requires_recontract"] is True
    assert migrated.checkpoint.state_data["contract_history"][-1]["contract"] == legacy


def test_blackboard_json_update_migration_converts_plain_content_once(tmp_path: Path):
    from local_ai_hub.agent_blackboard import BlackboardStore
    from tools.state_migrations import StateMigration, _blackboard_json_state_v19, _migrate_blackboard_json_18_to_19

    state = tmp_path / "state"
    state.mkdir()
    database = state / "agent_state.sqlite"
    board = BlackboardStore(database)
    board.update("board", "section", "plain legacy content", "agent")
    with closing(sqlite3.connect(database)) as con:
        con.execute("UPDATE agent_blackboard SET content=?", ("plain legacy content",))
        con.commit()
    write_state_version(state, version=18)

    migration = StateMigration(18, 19, _migrate_blackboard_json_18_to_19, _blackboard_json_state_v19)
    migrated = run_state_migrations(state, migrations=(migration,), target_version=19)

    assert migrated["status"] == "migrated"
    assert migrated["version"] == 19
    assert migrated["backups"]
    assert read_state_version(state) == 19
    assert board.get("board", "section")["section"]["content"] == "plain legacy content"


def test_blackboard_json_update_migration_rejects_invalid_vector_clock(tmp_path: Path):
    from local_ai_hub.agent_blackboard import BlackboardStore
    from tools.state_migrations import StateMigration, _blackboard_json_state_v19, _migrate_blackboard_json_18_to_19

    state = tmp_path / "state"
    state.mkdir()
    database = state / "agent_state.sqlite"
    board = BlackboardStore(database)
    board.update("board", "section", {"safe": True}, "agent")
    with closing(sqlite3.connect(database)) as con:
        con.execute("UPDATE agent_blackboard SET vector_clock=?", ("{broken",))
        con.commit()
    write_state_version(state, version=18)

    migration = StateMigration(18, 19, _migrate_blackboard_json_18_to_19, _blackboard_json_state_v19)
    with pytest.raises(RuntimeError, match="Verified original backup retained.*vector clock.*repair") as error:
        run_state_migrations(state, migrations=(migration,), target_version=19)

    assert error.value.backup_path.is_dir()
    assert read_state_version(state) == 18
    with closing(sqlite3.connect(database)) as con:
        assert con.execute("SELECT vector_clock FROM agent_blackboard").fetchone() == ("{broken",)


def test_preprocess_retired_phase_is_migrated_once_with_verified_backup(tmp_path: Path):
    from tools.state_migrations import StateMigration, _migrate_preprocess_phase_19_to_20, _preprocess_phase_state_v20

    state = tmp_path / "state"
    state.mkdir()
    database = state / "preprocess.sqlite3"
    with closing(sqlite3.connect(database)) as con:
        con.execute("CREATE TABLE projects(root TEXT PRIMARY KEY, workspace TEXT NOT NULL, status TEXT NOT NULL, phase TEXT NOT NULL, updated_at REAL NOT NULL)")
        con.execute("INSERT INTO projects VALUES('repo', 'repo', 'queued', 'serena', 42.0)")
        con.commit()
    write_state_version(state, version=19)

    migration = StateMigration(19, 20, _migrate_preprocess_phase_19_to_20, _preprocess_phase_state_v20)
    result = run_state_migrations(state, migrations=(migration,), target_version=20)
    _migrate_preprocess_phase_19_to_20(state)

    assert result["status"] == "migrated"
    assert result["version"] == 20
    assert result["backups"]
    assert read_state_version(state) == 20
    with closing(sqlite3.connect(database)) as con:
        assert con.execute("SELECT root, status, phase, updated_at FROM projects").fetchone() == (
            "repo", "queued", "lexical", 42.0,
        )
    with closing(sqlite3.connect(Path(result["backups"][0]) / "preprocess.sqlite3")) as con:
        assert con.execute("SELECT phase FROM projects WHERE root='repo'").fetchone() == ("serena",)


def test_preprocess_retired_phase_migration_rejects_malformed_schema(tmp_path: Path):
    from tools.state_migrations import StateMigration, _migrate_preprocess_phase_19_to_20, _preprocess_phase_state_v20

    state = tmp_path / "state"
    state.mkdir()
    database = state / "preprocess.sqlite3"
    with closing(sqlite3.connect(database)) as con:
        con.execute("CREATE TABLE projects(root TEXT PRIMARY KEY)")
        con.commit()
    write_state_version(state, version=19)

    migration = StateMigration(19, 20, _migrate_preprocess_phase_19_to_20, _preprocess_phase_state_v20)
    with pytest.raises(RuntimeError, match="Verified original backup retained.*unsupported projects schema") as error:
        run_state_migrations(state, migrations=(migration,), target_version=20)

    assert error.value.backup_path.is_dir()
    assert read_state_version(state) == 19
    with closing(sqlite3.connect(database)) as con:
        assert [row[1] for row in con.execute('PRAGMA table_info("projects")')] == ["root"]


def test_update_normalizes_legacy_external_index_status_once(tmp_path: Path):
    from local_ai_hub.preprocess_lexical import initialize_fts_rows

    state = tmp_path / "state"
    _state_with_v6_agent_schema(state)
    run_state_migrations(state, target_version=20)
    database = state / "preprocess.sqlite3"
    with closing(sqlite3.connect(database)) as con:
        initialize_fts_rows(con, allow_create=True)
        con.execute(
            "CREATE TABLE external_index_state(root TEXT NOT NULL, backend TEXT NOT NULL, revision_hash TEXT NOT NULL, "
            "status TEXT NOT NULL, updated_at REAL NOT NULL, error TEXT, retry_count INTEGER NOT NULL DEFAULT 0, "
            "PRIMARY KEY(root, backend))"
        )
        con.executemany("INSERT INTO external_index_state VALUES(?, 'serena', 'revision', ?, 42, ?, 1)", [
            ("old", "skipped", "index unavailable"),
            ("current", "ready", ""),
        ])
        con.commit()
    write_state_version(state, version=20)

    result = run_state_migrations(state, target_version=21)
    assert result["status"] == "migrated"
    assert result["version"] == 21
    assert run_state_migrations(state, target_version=21)["status"] == "current"
    with closing(sqlite3.connect(database)) as con:
        rows = con.execute(
            "SELECT root, status, revision_hash, updated_at, error, retry_count FROM external_index_state ORDER BY root"
        ).fetchall()
    assert rows == [
        ("current", "ready", "revision", 42, "", 1),
        ("old", "unavailable", "revision", 42, "index unavailable", 1),
    ]
    with closing(sqlite3.connect(Path(result["backups"][0]) / database.name)) as con:
        assert con.execute("SELECT status FROM external_index_state WHERE root='old'").fetchone() == ("skipped",)


def test_update_preserves_telemetry_timing_measurement_coverage(tmp_path: Path):
    from local_ai_hub.telemetry import TelemetryStore

    state = tmp_path / "state"
    _state_with_v6_agent_schema(state)
    run_state_migrations(state, target_version=21)
    store = TelemetryStore(state)
    store.record_http(action="/api/search", queue_wait_ms=0, service_ms=9)
    store.record_http(action="/api/rag/search", queue_wait_ms=4, service_ms=0)
    assert store.flush(5)
    store.close()

    database = state / "telemetry.sqlite3"
    with closing(sqlite3.connect(database)) as con, con:
        con.execute("ALTER TABLE events DROP COLUMN queue_wait_measured")
        con.execute("ALTER TABLE events DROP COLUMN service_measured")
    with pytest.raises(RuntimeError, match="telemetry schema is unsupported"):
        TelemetryStore(state)

    result = run_state_migrations(state, target_version=22)
    assert read_state_version(state) == 22
    assert run_state_migrations(state, target_version=22)["status"] == "current"
    with closing(sqlite3.connect(database)) as con:
        assert con.execute(
            "SELECT queue_wait_ms, service_ms, queue_wait_measured, service_measured "
            "FROM events WHERE event_type='http' ORDER BY id"
        ).fetchall() == [(0.0, 9.0, 0, 1), (4.0, 0.0, 1, 0)]
    with closing(sqlite3.connect(Path(result["backups"][0]) / database.name)) as con:
        assert con.execute(
            "SELECT queue_wait_ms, service_ms FROM events WHERE event_type='http' ORDER BY id"
        ).fetchall() == [(0.0, 9.0), (4.0, 0.0)]
        assert {row[1] for row in con.execute("PRAGMA table_info(events)")}.isdisjoint({
            "queue_wait_measured", "service_measured",
        })


def test_update_restores_only_proven_scoped_blackboard_rows(tmp_path: Path, monkeypatch):
    from local_ai_hub import swarm
    from local_ai_hub.agent_blackboard import BlackboardStore, scoped_board_id

    state = tmp_path / "state"
    database = _state_with_v6_agent_schema(state)
    run_state_migrations(state, target_version=22)
    root = tmp_path / "project"
    root.mkdir()
    store = BlackboardStore(database)
    coordinator = swarm.SwarmCoordinator(database, blackboard=store)
    swarm_id = coordinator.dispatch("fixture", root=str(root))["swarm_id"]
    with monkeypatch.context() as legacy:
        legacy.setattr(swarm, "scoped_board_id", lambda kind, _root, owner: f"{kind}:{owner}")
        assert coordinator.step(swarm_id, "Coder", "submit_patch", {"patch": "verified note"})["success"]
        assert coordinator.step(swarm_id, "Tester", "report_test_results", {"passed": True})["success"]
    with closing(sqlite3.connect(database)) as con, con:
        con.execute(
            "UPDATE agent_blackboard SET content=? WHERE board_id=? AND section='test'",
            (json.dumps({"passed": False}), f"swarm:{swarm_id}"),
        )
    assert store.update("task-a", "plan", {"idea": "first"}, "agent")["success"]
    assert store.update("task:task-a", "plan", {"idea": "second"}, "agent")["success"]
    assert store.update("global", "plan", {"idea": "global"}, "agent")["success"]

    result = run_state_migrations(state, target_version=23)
    assert read_state_version(state) == 23
    assert run_state_migrations(state, target_version=23)["status"] == "current"
    scoped = scoped_board_id("swarm", root, swarm_id)
    assert store.get(scoped, "code")["section"]["content"] == {"patch": "verified note"}
    assert store.get(scoped, "test")["success"] is False
    with closing(sqlite3.connect(database)) as con:
        assert con.execute("SELECT board_id FROM agent_blackboard").fetchall() == [(scoped,)]
        archived = con.execute(
            "SELECT board_id, content FROM agent_blackboard_unscoped_archive ORDER BY board_id"
        ).fetchall()
        assert {board: json.loads(content) for board, content in archived} == {
            "global": {"idea": "global"},
            f"swarm:{swarm_id}": {"passed": False},
            "task-a": {"idea": "first"},
            "task:task-a": {"idea": "second"},
        }
        assert con.execute(
            "SELECT 1 FROM agent_events WHERE stream_id=? AND kind='blackboard.updated'",
            (f"blackboard:swarm:{swarm_id}:code",),
        ).fetchone()
    with closing(sqlite3.connect(Path(result["backups"][0]) / database.name)) as con:
        assert con.execute("SELECT count(*) FROM agent_blackboard").fetchone() == (5,)


def test_v20_to_v23_migration_can_run_without_backups(tmp_path: Path):
    state = tmp_path / "state"
    _state_with_v6_agent_schema(state)

    initial = run_state_migrations(state, target_version=20, create_backup=False)
    assert initial["status"] == "migrated"
    assert initial["backups"] == []

    result = run_state_migrations(
        state, target_version=23, create_backup=False, backup_current=False,
    )

    assert result["status"] == "migrated"
    assert result["version"] == 23
    assert result["backups"] == []
    assert read_state_version(state) == 23
    assert not list(tmp_path.glob("state.backup-v*"))
    assert not list(tmp_path.glob(".state.migration-*"))
    assert not list(tmp_path.glob(".state.pre-migration-*"))


def test_update_migrates_only_legacy_agent_state_filename_to_canonical_path(tmp_path: Path):
    database = _state_with_v6_agent_schema(tmp_path / "state")
    state = database.parent
    legacy = state / "agent_state.sqlite3"
    database.replace(legacy)

    result = run_state_migrations(state)

    assert result["status"] == "migrated"
    assert result["version"] == CURRENT_STATE_VERSION
    assert (state / "agent_state.sqlite").is_file()
    assert not legacy.exists()
    assert (state / state_migrations_module._AGENT_STATE_FILENAME_ARCHIVE).is_file()
    with closing(sqlite3.connect(state / "agent_state.sqlite")) as con:
        assert con.execute("SELECT relation_id FROM agent_entity_relations").fetchall() == [("relation-1",)]


def test_update_filename_copy_includes_wal_without_changing_legacy_database(tmp_path: Path):
    state = tmp_path / "state"
    state.mkdir()
    legacy = state / "agent_state.sqlite3"
    writer = sqlite3.connect(legacy)
    writer.execute("PRAGMA journal_mode=WAL")
    writer.execute("CREATE TABLE records (value TEXT NOT NULL)")
    writer.execute("INSERT INTO records VALUES ('before')")
    writer.commit()
    reader = sqlite3.connect(legacy)
    reader.execute("BEGIN")
    reader.execute("SELECT value FROM records").fetchall()
    writer.execute("INSERT INTO records VALUES ('in-wal')")
    writer.commit()
    writer.close()
    wal = state / "agent_state.sqlite3-wal"
    assert wal.is_file()

    assert prepare_canonical_agent_state_database(state) is True

    with closing(sqlite3.connect(state / "agent_state.sqlite")) as migrated:
        assert migrated.execute("SELECT value FROM records ORDER BY rowid").fetchall() == [
            ("before",), ("in-wal",),
        ]
    assert prepare_canonical_agent_state_database(state) is False
    assert legacy.is_file()
    assert wal.is_file()
    reader.close()


def test_update_does_not_overwrite_existing_canonical_database_with_legacy_filename(tmp_path: Path):
    canonical = _state_with_v6_agent_schema(tmp_path / "state")
    state = canonical.parent
    run_state_migrations(state)
    legacy = state / "agent_state.sqlite3"
    with closing(sqlite3.connect(canonical)) as source, closing(sqlite3.connect(legacy)) as destination:
        source.backup(destination)
    with closing(sqlite3.connect(legacy)) as con:
        con.execute("UPDATE agent_entity_relations SET weight=0.5 WHERE relation_id='relation-1'")
        con.commit()

    with pytest.raises(RuntimeError, match="canonical Agent State database exists beside a non-empty legacy database"):
        prepare_canonical_agent_state_database(state)
    with pytest.raises(RuntimeError, match="canonical Agent State database exists beside a non-empty legacy database"):
        run_state_migrations(state)

    with closing(sqlite3.connect(canonical)) as con:
        assert con.execute("SELECT weight FROM agent_entity_relations WHERE relation_id='relation-1'").fetchone() == (0.75,)
    assert legacy.is_file()


def test_update_allows_an_empty_legacy_database_beside_canonical(tmp_path: Path):
    canonical = _state_with_v6_agent_schema(tmp_path / "state")
    state = canonical.parent
    run_state_migrations(state)
    legacy = state / "agent_state.sqlite3"
    with closing(sqlite3.connect(legacy)) as con:
        con.execute("CREATE TABLE empty_legacy_state (value TEXT)")
        con.execute("CREATE VIRTUAL TABLE empty_legacy_fts USING fts5(value)")

    assert prepare_canonical_agent_state_database(state) is False
    result = run_state_migrations(state)
    assert result["database_filename_migration"] == "canonical_preferred_legacy_archived"
    assert not legacy.exists()
    assert (state / state_migrations_module._AGENT_STATE_FILENAME_ARCHIVE).is_file()
    with closing(sqlite3.connect(canonical)) as con:
        assert con.execute("SELECT weight FROM agent_entity_relations WHERE relation_id='relation-1'").fetchone() == (0.75,)


def test_update_reuses_proven_one_time_filename_migration_on_later_updates(tmp_path: Path):
    state = tmp_path / "state"
    source = _state_with_v6_agent_schema(state)
    legacy = state / "agent_state.sqlite3"
    source.replace(legacy)
    canonical = state / "agent_state.sqlite"

    first = run_state_migrations(state)
    second = run_state_migrations(state)

    assert first["database_filename_migration"] == "legacy_filename_copied_to_canonical"
    assert second["status"] == "current"
    assert "database_filename_migration" not in second
    assert not legacy.exists()
    assert (state / state_migrations_module._AGENT_STATE_FILENAME_ARCHIVE).is_file()
    with closing(sqlite3.connect(canonical)) as con:
        assert con.execute("SELECT relation_id FROM agent_entity_relations").fetchall() == [("relation-1",)]


def test_update_rejects_changed_legacy_source_after_filename_migration(tmp_path: Path):
    state = tmp_path / "state"
    source = _state_with_v6_agent_schema(state)
    legacy = state / "agent_state.sqlite3"
    source.replace(legacy)
    assert prepare_canonical_agent_state_database(state) is True
    with closing(sqlite3.connect(legacy)) as con:
        con.execute("UPDATE agent_entity_relations SET weight=0.5 WHERE relation_id='relation-1'")
        con.commit()

    with pytest.raises(RuntimeError, match="legacy source differs from the verified one-time migration"):
        prepare_canonical_agent_state_database(state)


def test_update_rejects_legacy_database_changed_during_receipt_verification(tmp_path: Path, monkeypatch):
    state = tmp_path / "state"
    source = _state_with_v6_agent_schema(state)
    legacy = state / "agent_state.sqlite3"
    source.replace(legacy)
    assert prepare_canonical_agent_state_database(state) is True

    def mutate_legacy(canonical: Path, source_path: Path) -> bool:
        with closing(sqlite3.connect(source_path)) as con:
            con.execute("UPDATE agent_entity_relations SET weight=0.5 WHERE relation_id='relation-1'")
            con.commit()
        return True

    monkeypatch.setattr(state_migrations_module, "_verified_filename_migration", mutate_legacy)
    with pytest.raises(RuntimeError, match="legacy database changed during migration receipt check"):
        prepare_canonical_agent_state_database(state)


def test_update_rejects_non_file_canonical_agent_state_path(tmp_path: Path):
    state = tmp_path / "state"
    state.mkdir()
    (state / "agent_state.sqlite").mkdir()
    with closing(sqlite3.connect(state / "agent_state.sqlite3")) as con:
        con.execute("CREATE TABLE empty_legacy_state (value TEXT)")

    with pytest.raises(RuntimeError, match="canonical database must be a regular file"):
        prepare_canonical_agent_state_database(state)


def test_operator_migration_can_run_in_place_without_creating_backup(tmp_path: Path):
    state = tmp_path / "state"
    database = _state_with_v6_agent_schema(state)

    result = run_state_migrations(state, target_version=7, create_backup=False)

    assert result["status"] == "migrated"
    assert result["backups"] == []
    assert read_state_version(state) == 7
    assert not list(tmp_path.glob("state.backup-v*"))
    with closing(sqlite3.connect(database)) as con:
        assert [row[1] for row in con.execute("PRAGMA table_info(agent_entity_relations)")][-1] == "repository_id"


def test_candidate_runtime_hash_validation_rejects_unscoped_hash():
    candidate_json = _canonical_json({"targets": {}, "label_status": "pending", "label_provenance": {"events": []}})
    old_hash = _captured_candidate_hash(candidate_json)
    assert not _candidate_hash_matches(old_hash, "repo:one", "task-1", "session-1", candidate_json)


def test_state_13_to_14_drops_unprovable_broker_postimage_cache(tmp_path):
    state = tmp_path / "state"
    state.mkdir()
    database = state / "git-change-ledger.sqlite"
    with closing(sqlite3.connect(database)) as con:
        con.executescript("""
            CREATE TABLE change_atoms_v1 (root TEXT, atom TEXT);
            CREATE TABLE change_annotations_v1 (root TEXT, atom TEXT);
            CREATE TABLE change_broker_postimages_v1 (root TEXT, path TEXT, digest TEXT);
            INSERT INTO change_atoms_v1 VALUES ('/repo','atom');
            INSERT INTO change_annotations_v1 VALUES ('/repo','atom');
            INSERT INTO change_broker_postimages_v1 VALUES ('/repo','a.py','digest');
        """)

    state_migrations._migrate_git_change_ledger_13_to_14(state)

    with closing(sqlite3.connect(database)) as con:
        tables = {row[0] for row in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        assert "change_broker_postimages_v1" not in tables
        assert con.execute("SELECT * FROM change_atoms_v1").fetchall() == [("/repo", "atom")]
        assert con.execute("SELECT * FROM change_annotations_v1").fetchall() == [("/repo", "atom")]
    assert state_migrations._git_change_ledger_schema_v14(state)
    assert any((migration.source_version, migration.target_version) == (13, 14)
               for migration in state_migrations.MIGRATIONS)


def test_update_migrates_old_commit_journal_once_and_preserves_intents(tmp_path: Path):
    import time

    from local_ai_hub.change_commit_journal import CommitJournal

    state = tmp_path / "state"
    _state_with_v6_agent_schema(state)
    run_state_migrations(state)
    write_state_version(state, version=15)
    journal_path = state / "git-commit-journal.sqlite"
    now = time.time()
    with closing(sqlite3.connect(journal_path)) as con, con:
        con.execute("""CREATE TABLE git_tree_checks_v1 (
            id TEXT PRIMARY KEY, root TEXT NOT NULL, tree TEXT NOT NULL,
            command_id TEXT NOT NULL, environment_id TEXT NOT NULL,
            checks TEXT NOT NULL, digest TEXT NOT NULL, observed REAL NOT NULL, expires REAL NOT NULL
        )""")
        con.execute("INSERT INTO git_tree_checks_v1 VALUES ('old-receipt','/repo',?,?,?,'[]',?,?,?)",
                    ("a" * 40, "b" * 64, "c" * 64, "d" * 64, now, now + 60))
        con.execute("""CREATE TABLE git_commit_intents_v1 (
            id TEXT PRIMARY KEY, root TEXT NOT NULL, branch TEXT NOT NULL,
            parent TEXT NOT NULL, tree TEXT NOT NULL, candidate TEXT NOT NULL,
            state TEXT NOT NULL, created REAL NOT NULL, updated REAL NOT NULL
        )""")
        con.execute("INSERT INTO git_commit_intents_v1 VALUES ('intent','/repo','main','parent','tree','candidate','prepared',?,?)",
                    (now, now))

    result = run_state_migrations(state)

    assert result["status"] == "migrated"
    assert read_state_version(state) == CURRENT_STATE_VERSION
    assert CommitJournal(state).current_tree_checks(
        root="/repo", tree="a" * 40, command_id="b" * 64, environment_id="c" * 64
    ) is None
    with closing(sqlite3.connect(journal_path)) as con:
        assert con.execute("SELECT id FROM git_commit_intents_v1").fetchall() == [("intent",)]
        columns = {row[1] for row in con.execute("PRAGMA table_info(git_tree_checks_v1)")}
        assert "attempt" in columns
        assert con.execute("SELECT COUNT(*) FROM git_tree_checks_v1").fetchone() == (0,)


def test_update_rejects_unknown_commit_journal_schema_without_mutation(tmp_path: Path):
    state = tmp_path / "state"
    _state_with_v6_agent_schema(state)
    run_state_migrations(state)
    write_state_version(state, version=15)
    journal = state / "git-commit-journal.sqlite"
    with closing(sqlite3.connect(journal)) as con, con:
        con.execute("CREATE TABLE git_tree_checks_v1 (id TEXT PRIMARY KEY, unknown_data TEXT)")
        con.execute("INSERT INTO git_tree_checks_v1 VALUES ('receipt', 'preserve')")
    original = journal.read_bytes()

    with pytest.raises(StateMigrationError, match="unsupported commit journal schema"):
        run_state_migrations(state)

    assert journal.read_bytes() == original
    assert read_state_version(state) == 15


def test_composed_schema_accepts_an_unused_snapshot_store(tmp_path: Path):
    from local_ai_hub.change_snapshot_sessions import DATABASE_NAME
    from tools.state_migrations import _verify_change_snapshot

    assert _verify_change_snapshot(tmp_path, 3)
    assert not _verify_change_snapshot(tmp_path, 4)
    (tmp_path / f"{DATABASE_NAME}-wal").write_bytes(b"orphaned snapshot data")
    assert not _verify_change_snapshot(tmp_path, 3)


def test_update_initializes_a_previously_unused_snapshot_store(tmp_path: Path):
    from tools.state_migrations import _migrate_change_snapshot_sessions_14_to_15, _verify_change_snapshot

    _migrate_change_snapshot_sessions_14_to_15(tmp_path)

    assert _verify_change_snapshot(tmp_path, 4)


@pytest.mark.parametrize("suffix", ["-wal", "-shm"])
def test_update_rejects_orphaned_commit_journal_sidecars(tmp_path: Path, suffix: str):
    state = tmp_path / "state"
    _state_with_v6_agent_schema(state)
    run_state_migrations(state)
    write_state_version(state, version=15)
    orphan = state / f"git-commit-journal.sqlite{suffix}"
    orphan.write_bytes(b"orphaned journal data")

    # No verified backup can be created while an orphan sidecar exists.
    with pytest.raises(OSError, match="orphan SQLite sidecar"):
        run_state_migrations(state)

    assert orphan.read_bytes() == b"orphaned journal data"
    assert read_state_version(state) == 15


def test_update_rejects_commit_journal_with_changed_column_contract(tmp_path: Path):
    state = tmp_path / "state"
    _state_with_v6_agent_schema(state)
    run_state_migrations(state)
    write_state_version(state, version=15)
    journal = state / "git-commit-journal.sqlite"
    with closing(sqlite3.connect(journal)) as db, db:
        db.execute("""CREATE TABLE git_tree_checks_v1 (
            id TEXT PRIMARY KEY, root TEXT NOT NULL, tree TEXT NOT NULL,
            command_id TEXT NOT NULL, environment_id TEXT NOT NULL, checks INTEGER NOT NULL,
            digest TEXT NOT NULL, observed REAL NOT NULL, expires REAL NOT NULL
        )""")
        db.execute("INSERT INTO git_tree_checks_v1 VALUES ('old','/repo','tree','cmd','env',42,'digest',1,2)")
    original = journal.read_bytes()

    with pytest.raises(StateMigrationError, match="unsupported commit journal schema"):
        run_state_migrations(state)

    assert journal.read_bytes() == original
    assert read_state_version(state) == 15


def test_v11_to_v12_provisions_intermediate_git_snapshot_session_schema(tmp_path: Path):
    from local_ai_hub.change_snapshot_sessions import DATABASE_NAME, verify_schema_v2

    state = tmp_path / "state"
    state.mkdir()
    write_state_version(state, version=11)

    result = run_state_migrations(state, target_version=12, create_backup=False)

    assert result["status"] == "migrated"
    assert read_state_version(state) == 12
    assert verify_schema_v2(state / DATABASE_NAME)
    with closing(sqlite3.connect(state / DATABASE_NAME)) as con:
        assert {row[0] for row in con.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
        )} == {"change_snapshot_schema", "change_snapshot_sessions", "change_snapshot_paths"}


def test_v11_update_replaces_pre_release_v1_snapshot_cursors_once(tmp_path: Path):
    from local_ai_hub.change_snapshot_sessions import DATABASE_NAME, verify_schema

    state = tmp_path / "state-v1-sessions"
    state.mkdir()
    write_state_version(state, version=11)
    database = state / DATABASE_NAME
    with closing(sqlite3.connect(database)) as con:
        con.executescript("""
            CREATE TABLE change_snapshot_schema (schema_version INTEGER NOT NULL CHECK(schema_version = 1));
            INSERT INTO change_snapshot_schema VALUES (1);
            CREATE TABLE change_snapshot_sessions (
                session_id TEXT PRIMARY KEY, canonical_root TEXT NOT NULL, worktree_id TEXT NOT NULL,
                snapshot_fingerprint TEXT NOT NULL, observation_id TEXT NOT NULL DEFAULT '',
                state TEXT NOT NULL CHECK(state IN ('capturing','revalidating','finalized','stale','expired')),
                sequence INTEGER NOT NULL CHECK(sequence >= 0), cursor_digest TEXT NOT NULL,
                payload_json TEXT NOT NULL, payload_bytes INTEGER NOT NULL CHECK(payload_bytes >= 0),
                created_at REAL NOT NULL, updated_at REAL NOT NULL, expires_at REAL NOT NULL
            );
            CREATE INDEX idx_change_snapshot_sessions_root_expiry ON change_snapshot_sessions(canonical_root, expires_at);
            CREATE UNIQUE INDEX idx_change_snapshot_sessions_cursor ON change_snapshot_sessions(cursor_digest) WHERE cursor_digest <> '';
            CREATE UNIQUE INDEX idx_change_snapshot_sessions_observation ON change_snapshot_sessions(observation_id) WHERE observation_id <> '';
            INSERT INTO change_snapshot_sessions VALUES
                ('old','C:/repo','gitdir','aaaaaaaa','', 'capturing',0,'oldcursor','{}',2,1,1,9999999999);
        """)

    result = run_state_migrations(state, create_backup=False)

    assert result["status"] == "migrated"
    assert verify_schema(database)
    with closing(sqlite3.connect(database)) as con:
        assert con.execute("SELECT COUNT(*) FROM change_snapshot_sessions").fetchone() == (0,)
        assert con.execute("SELECT COUNT(*) FROM change_snapshot_paths").fetchone() == (0,)


def test_fresh_state_initialization_provisions_git_snapshot_session_schema(tmp_path: Path, monkeypatch):
    import local_ai_hub.change_snapshot_sessions as sessions

    monkeypatch.setattr(sessions, "_create_schema_v2", lambda *_: pytest.fail("fresh install must not create legacy schema"))
    state = tmp_path / "fresh-state"
    result = run_state_migrations(state)

    assert result["status"] == "initialized"
    assert read_state_version(state) == CURRENT_STATE_VERSION
    assert sessions.verify_schema(state / sessions.DATABASE_NAME)


def test_v12_snapshot_session_schema_migrates_once_for_resumable_graph_state(tmp_path: Path):
    from local_ai_hub.change_snapshot_sessions import DATABASE_NAME, verify_schema

    state = tmp_path / "state-v12-sessions"
    state.mkdir()
    write_state_version(state, version=11)
    run_state_migrations(state, target_version=12, create_backup=False)
    database = state / DATABASE_NAME
    with closing(sqlite3.connect(database)) as con:
        con.execute(
            """INSERT INTO change_snapshot_sessions
               (session_id,canonical_root,worktree_id,snapshot_fingerprint,observation_id,state,sequence,cursor_digest,
                payload_json,payload_bytes,created_at,updated_at,expires_at)
               VALUES('active','C:/repo','gitdir',?,'','revalidating',0,?,'{}',2,1,1,9999999999)""",
            ("f" * 64, "c" * 64),
        )
        con.execute(
            """INSERT INTO change_snapshot_paths(session_id,path,record_json,record_bytes)
               VALUES('active','a.py','{}',2)"""
        )
        con.commit()

    result = run_state_migrations(state, create_backup=False)

    assert result["status"] == "migrated"
    assert read_state_version(state) == CURRENT_STATE_VERSION
    assert verify_schema(database)
    with closing(sqlite3.connect(database)) as con:
        assert {row[0] for row in con.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
        )} == {
            "change_snapshot_schema", "change_snapshot_sessions", "change_snapshot_paths",
            "change_snapshot_finalization", "change_snapshot_graph_records", "change_snapshot_cursor_replays",
            "change_snapshot_graph_usage", "change_snapshot_graph_total",
        }
        assert con.execute("SELECT state,cursor_digest FROM change_snapshot_sessions WHERE session_id='active'").fetchone() == ("expired", "")
        assert con.execute("SELECT COUNT(*) FROM change_snapshot_paths WHERE session_id='active'").fetchone() == (0,)
        assert con.execute("SELECT graph_bytes FROM change_snapshot_graph_total WHERE singleton=1").fetchone() == (0,)


def test_v12_snapshot_session_migration_serializes_concurrent_updaters(tmp_path: Path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    import local_ai_hub.change_snapshot_sessions as sessions

    database = tmp_path / sessions.DATABASE_NAME
    sessions._create_schema_v2(database)
    verified = sessions.verify_schema_v2
    gate = Barrier(2)

    def both_updaters_verified_v2(path):
        assert verified(path)
        gate.wait(timeout=10)
        return True

    monkeypatch.setattr(sessions, "verify_schema_v2", both_updaters_verified_v2)
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(sessions.migrate_v2_sessions_for_update, database) for _ in range(2)]
        for future in futures:
            future.result(timeout=15)

    assert sessions.verify_schema_v3(database)


@pytest.mark.parametrize("scope_version", [2, 3])
def test_missing_task_checkout_blocks_scope_migration_without_mutation(
    tmp_path: Path, scope_version: int,
):
    from tools.agent_state_migration import migrate_runtime_task_scopes_on_update
    from tools.state_migrations import _task_scopes_v12, _task_scopes_v13

    state = tmp_path / "state"
    state.mkdir()
    missing_root = tmp_path / "deleted-worktree"
    scope = {"version": scope_version, "repo_root": str(missing_root)}
    if scope_version == 3:
        scope.update(project_id="stale-project", worktree_id="stale-worktree")
    checkpoint = {"blockers": [], "state_data": {"_agent_task_scope": scope}}
    database = state / "agent_state.sqlite"
    with closing(sqlite3.connect(database)) as con:
        con.execute(
            "CREATE TABLE agent_tasks_projection (task_id TEXT PRIMARY KEY, status TEXT NOT NULL, "
            "lease_id TEXT NOT NULL, heartbeat_expires_at REAL NOT NULL, checkpoint TEXT NOT NULL, "
            "updated_at REAL NOT NULL)"
        )
        con.execute(
            "INSERT INTO agent_tasks_projection VALUES (?, ?, ?, ?, ?, ?)",
            ("task-unavailable-root", "active", "attempt-1", 123.0, json.dumps(checkpoint), 10.0),
        )
        con.commit()
    before = ("active", "attempt-1", 123.0, json.dumps(checkpoint))

    with pytest.raises(
        FileNotFoundError,
        match=r"11->12 migration.*task-unavailable-root.*Restore the original checkout",
    ) as exc:
        _task_scopes_v12(state, migrate=False)
    assert exc.value.filename == str(missing_root)

    result = migrate_runtime_task_scopes_on_update(state)

    assert result["status"] == "blocked"
    assert result["blocked_task_count"] == 1
    assert _task_scopes_v13(state, migrate=False) is False
    with closing(sqlite3.connect(database)) as con:
        row = con.execute(
            "SELECT status, lease_id, heartbeat_expires_at, checkpoint "
            "FROM agent_tasks_projection WHERE task_id=?",
            ("task-unavailable-root",),
        ).fetchone()
    assert row == before
    assert not (state / "agent_task_scope_v4_migration.json").exists()


def test_v23_to_v24_installs_business_search_revisions_without_losing_drafts(tmp_path: Path):
    from local_ai_hub.business_search_revision import business_search_revisions_valid, ensure_business_search_revisions
    from local_ai_hub.preprocess_storage import _business_search_revision
    from tools.state_migrations import _migrate_business_search_23_to_24

    state = tmp_path / "state"
    state.mkdir()
    database = state / "preprocess.sqlite3"
    with closing(sqlite3.connect(database)) as con:
        con.executescript("""
            CREATE TABLE file_refs(root,path,content_hash,card_key);
            CREATE TABLE project_business_logic_pages(root,path,input_digest,draft_json,updated_at);
            INSERT INTO file_refs VALUES('root','a.py','hash','card');
            INSERT INTO project_business_logic_pages VALUES('root','a.py','digest','draft',1);
        """)
        with pytest.raises(RuntimeError, match="migration required"):
            ensure_business_search_revisions(con)
    _migrate_business_search_23_to_24(state)
    with closing(sqlite3.connect(database)) as con:
        assert business_search_revisions_valid(con)
        assert con.execute("SELECT draft_json FROM project_business_logic_pages").fetchone() == ("draft",)
        before = _business_search_revision(con, "root", {"orders"})
        con.execute("UPDATE project_business_logic_pages SET draft_json='changed'")
        assert _business_search_revision(con, "root", {"orders"}) != before
    _migrate_business_search_23_to_24(state)
