from __future__ import annotations

import hashlib
import json
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from local_ai_hub.state_lifecycle import CURRENT_STATE_VERSION, read_state_version, write_state_version
from tools import state_migrations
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

    result = run_state_migrations(state)

    assert result["status"] == "migrated"
<<<<<<< HEAD
    assert read_state_version(state) == 13
=======
    assert read_state_version(state) == CURRENT_STATE_VERSION
>>>>>>> origin/feat/git-change-intelligence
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
    database = state / "telemetry.sqlite3"
    with closing(sqlite3.connect(database)) as con:
        if bad_schema:
            con.execute("CREATE TABLE snapshots (id INTEGER PRIMARY KEY, metrics_json TEXT NOT NULL)")
            return database
        con.execute(
            "CREATE TABLE snapshots (id INTEGER PRIMARY KEY AUTOINCREMENT, created_at REAL NOT NULL, "
            "name TEXT NOT NULL, metrics_json TEXT NOT NULL)"
        )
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
<<<<<<< HEAD
    assert read_state_version(state) == 13
=======
    assert read_state_version(state) == CURRENT_STATE_VERSION
>>>>>>> origin/feat/git-change-intelligence
    with closing(sqlite3.connect(database)) as con:
        stored = json.loads(con.execute("SELECT metrics_json FROM snapshots WHERE name='laya_decision'").fetchone()[0])
    assert stored == {
        **_laya_pre_runtime_metadata(), "baseline_available": False, "baseline_match": None,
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

<<<<<<< HEAD
    assert CURRENT_STATE_VERSION == 13
    assert result["status"] == "migrated"
    assert read_state_version(tmp_path / "state") == 13
=======
    assert CURRENT_STATE_VERSION == 16
    assert result["status"] == "migrated"
    assert read_state_version(tmp_path / "state") == CURRENT_STATE_VERSION
>>>>>>> origin/feat/git-change-intelligence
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

    assert CURRENT_STATE_VERSION == 16
    assert result["status"] == "migrated"
    assert read_state_version(state) == 16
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


@pytest.mark.parametrize("suffix", ["-wal", "-shm"])
def test_update_rejects_orphaned_commit_journal_sidecars(tmp_path: Path, suffix: str):
    state = tmp_path / "state"
    _state_with_v6_agent_schema(state)
    run_state_migrations(state)
    write_state_version(state, version=15)
    orphan = state / f"git-commit-journal.sqlite{suffix}"
    orphan.write_bytes(b"orphaned journal data")

    with pytest.raises(StateMigrationError):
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
<<<<<<< HEAD
    assert read_state_version(tmp_path / "state") == 13
=======
    assert read_state_version(tmp_path / "state") == CURRENT_STATE_VERSION
>>>>>>> origin/feat/git-change-intelligence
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
    from local_ai_hub.legacy_board_archive import ARCHIVE_NAME, read_legacy_board_archive
    from tools.state_migrations import inspect_state_migration_path

    state = tmp_path / "state"
    database = _state_with_v6_agent_schema(state, old_embeddings=True, version=None)
    _create_v5_board_database(state)

    plan = inspect_state_migration_path(state)
    result = run_state_migrations(state)

<<<<<<< HEAD
    assert plan == {"status": "migratable", "version": 6, "backups": [], "migration_count": 7}
    assert result["status"] == "migrated"
    assert read_state_version(state) == 13
=======
    assert plan == {"status": "migratable", "version": 6, "backups": [], "migration_count": 10}
    assert result["status"] == "migrated"
    assert read_state_version(state) == CURRENT_STATE_VERSION
>>>>>>> origin/feat/git-change-intelligence
    assert not (state / "agent_board.sqlite").exists()
    assert read_legacy_board_archive(state) == [{
        "item_id": "item-1", "title": "Ship cleanup", "status": "active", "priority": "medium",
        "assignee": "", "milestone": "", "linked_task_id": "", "created_at": 1.0,
        "updated_at": 2.0, "labels": [], "details": {},
    }]
    assert (state / ARCHIVE_NAME).is_file()
    with closing(sqlite3.connect(database)) as con:
        assert con.execute("SELECT repository_id FROM agent_entity_relations WHERE relation_id='relation-1'").fetchone() == ("",)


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


def test_unversioned_state_with_retired_memory_tenant_fails_before_migration(tmp_path: Path):
    from tools.state_migrations import inspect_state_migration_path

    state = tmp_path / "state"
    database = _state_with_v6_agent_schema(state, old_embeddings=True, version=None)
    with closing(sqlite3.connect(database)) as con:
        con.execute("CREATE TABLE agent_memory_records (record_id TEXT, provenance TEXT)")
        con.execute("INSERT INTO agent_memory_records VALUES ('memory-1', '{\"tenant_key\":\"old\"}')")
        con.commit()
    _create_v5_board_database(state)
    original = database.read_bytes()

    with pytest.raises(RuntimeError, match="retired tenant identity"):
        inspect_state_migration_path(state)

    assert database.read_bytes() == original
    assert not (state / "state_version.json").exists()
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
    from local_ai_hub.preprocess_lexical import SHARED_FTS_ROWS, fts_layout, has_retired_fts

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
<<<<<<< HEAD
    assert read_state_version(state) == 13
=======
    assert read_state_version(state) == CURRENT_STATE_VERSION
>>>>>>> origin/feat/git-change-intelligence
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
        assert fts_layout(con) == SHARED_FTS_ROWS
        assert not has_retired_fts(con)
        assert con.execute("SELECT COUNT(*) FROM source_fts_bindings").fetchone() == (2,)
        assert con.execute("SELECT COUNT(*) FROM source_fts_documents").fetchone() == (1,)
        assert con.execute("SELECT path FROM source_fts WHERE source_fts MATCH 'duplicate' ORDER BY path").fetchall() == [
            ("a.py",), ("b.py",),
        ]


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


def test_unbacked_migration_discards_only_its_stale_generated_artifacts(tmp_path: Path):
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
    from local_ai_hub.legacy_board_archive import ARCHIVE_NAME, read_legacy_board_archive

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
<<<<<<< HEAD
    assert read_state_version(state) == 13
=======
    assert read_state_version(state) == CURRENT_STATE_VERSION
>>>>>>> origin/feat/git-change-intelligence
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

    with pytest.raises(StateMigrationError, match="sidecar exists without its database"):
        run_state_migrations(state)

    assert sidecar.read_bytes() == b"unmatched WAL data"
    assert read_state_version(state) == 7


def test_runtime_fts_initialization_rejects_legacy_layout(tmp_path: Path):
    from local_ai_hub.preprocess_lexical import LEGACY_FTS, fts_layout, initialize_fts_rows

    database = tmp_path / "preprocess.sqlite3"
    with closing(sqlite3.connect(database)) as con:
        con.execute("CREATE VIRTUAL TABLE source_fts USING fts5(root UNINDEXED,path UNINDEXED,content)")
        with pytest.raises(sqlite3.DatabaseError, match="update-time lexical-index migration"):
            initialize_fts_rows(con)
        assert fts_layout(con) == LEGACY_FTS
        assert con.execute("SELECT name FROM sqlite_master WHERE name='source_fts_migration'").fetchone() is None


@pytest.mark.parametrize("scope_version", [2, 3])
def test_missing_task_checkout_is_quarantined_and_does_not_block_scope_migration(
    tmp_path: Path, scope_version: int,
):
    from tools.state_migrations import _task_scopes_v12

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

    assert _task_scopes_v12(state, migrate=True) is True

    with closing(sqlite3.connect(database)) as con:
        status, lease_id, heartbeat, raw = con.execute(
            "SELECT status, lease_id, heartbeat_expires_at, checkpoint "
            "FROM agent_tasks_projection WHERE task_id=?",
            ("task-unavailable-root",),
        ).fetchone()
    migrated = json.loads(raw)
    scope = migrated["state_data"]["_agent_task_scope"]
    assert status == "blocked"
    assert lease_id == ""
    assert heartbeat == 0
    assert scope["version"] == 4
    assert scope["repo_root"] == str(missing_root)
    assert scope["project_id"].startswith("unavailable:")
    assert scope["worktree_id"].startswith("unavailable:")
    assert scope["snapshot_id"].startswith("unavailable:")
    assert migrated["blockers"] == ["Historical checkout unavailable; task quarantined and cannot resume."]
    assert _task_scopes_v12(state, migrate=False) is True
