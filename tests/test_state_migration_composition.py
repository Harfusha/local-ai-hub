"""Exercise the complete upgrade chain shared by independently merged features."""

from __future__ import annotations

from contextlib import closing
import json
from pathlib import Path
import sqlite3

import pytest

from local_ai_hub.change_snapshot_sessions import (
    DATABASE_NAME,
    create_schema,
    verify_schema,
    verify_schema_v2,
    verify_schema_v3,
)
from local_ai_hub.preprocess_lexical import initialize_fts_rows
from local_ai_hub.state_lifecycle import CURRENT_STATE_VERSION, ensure_state_version, read_state_version, write_state_version
from tests.test_state_migration_registry import _state_with_v6_agent_schema
from tools.state_migrations import StateMigrationError, inspect_state_migration_path, run_state_migrations


def _contents(root: Path) -> dict[str, bytes]:
    return {str(path.relative_to(root)): path.read_bytes() for path in root.rglob("*") if path.is_file()}


def test_fresh_state_provisions_the_schema_it_declares(tmp_path: Path):
    state = tmp_path / "state"

    assert ensure_state_version(state)["status"] == "initialized"

    assert verify_schema(state / DATABASE_NAME)
    assert inspect_state_migration_path(state)["status"] == "current"
    assert run_state_migrations(state)["status"] == "current"


def test_failed_filename_conversion_keeps_original_tree_and_original_backup(tmp_path: Path):
    state = tmp_path / "state"
    database = _state_with_v6_agent_schema(state)
    legacy = state / "agent_state.sqlite3"
    database.rename(legacy)
    before = _contents(state)

    def fail_project_cutover(staged_state: Path) -> None:
        assert (staged_state / "agent_state.sqlite").is_file()
        (staged_state / "partial-project-migration.json").write_text("{}", encoding="utf-8")
        raise RuntimeError("project migration interrupted")

    with pytest.raises(StateMigrationError, match="project migration interrupted") as error:
        run_state_migrations(state, before_migrate=fail_project_cutover)

    assert _contents(state) == before
    assert (error.value.backup_path / "agent_state.sqlite3").is_file()
    assert not (error.value.backup_path / "agent_state.sqlite").exists()


@pytest.mark.parametrize("version", range(12, CURRENT_STATE_VERSION + 1))
def test_each_composed_version_preserves_records_and_can_upgrade_again(tmp_path: Path, version: int):
    state = tmp_path / "state"
    database = _state_with_v6_agent_schema(state, old_embeddings=True)

    result = run_state_migrations(state, target_version=version)

    assert result["version"] == version
    checks = (verify_schema_v2, verify_schema_v3, verify_schema)
    expected_schema = 2 if version == 12 else 3 if version < 15 else 4
    assert [check(state / DATABASE_NAME) for check in checks] == [
        candidate == expected_schema for candidate in (2, 3, 4)
    ]
    before = _contents(state)
    assert inspect_state_migration_path(state, target_version=version)["status"] == "current"
    assert _contents(state) == before

    run_state_migrations(state)

    assert read_state_version(state) == CURRENT_STATE_VERSION
    assert verify_schema(state / DATABASE_NAME)
    with closing(sqlite3.connect(database)) as con:
        assert con.execute("SELECT relation_id,weight FROM agent_entity_relations").fetchall() == [
            ("relation-1", 0.75),
        ]
        assert con.execute("SELECT record_id,embedding FROM agent_memory_embeddings").fetchall() == [
            ("memory-1", "[0.1,0.2]"),
        ]


def _state_with_incomplete_last_step(state: Path) -> None:
    _state_with_v6_agent_schema(state)
    run_state_migrations(state, target_version=19)
    with closing(sqlite3.connect(state / "preprocess.sqlite3")) as con:
        con.execute(
            "CREATE TABLE projects(root TEXT PRIMARY KEY, status TEXT, phase TEXT, last_error TEXT, paused INTEGER)"
        )
        initialize_fts_rows(con, allow_create=True)
        con.execute("INSERT INTO projects VALUES('repo','queued','serena','preserve detail',1)")
        con.commit()
    write_state_version(state, version=20)


def test_composed_step_replay_preserves_modern_snapshot_database_and_backup(tmp_path: Path):
    state = tmp_path / "state"
    _state_with_incomplete_last_step(state)
    before = _contents(state)

    plan = inspect_state_migration_path(state)

    assert plan["replay_from_version"] == 19
    assert plan["migration_count"] == CURRENT_STATE_VERSION - 19
    assert _contents(state) == before
    with pytest.raises(RuntimeError, match="safe replay requires a verified backup"):
        run_state_migrations(state, create_backup=False)
    assert _contents(state) == before

    result = run_state_migrations(state)

    assert result["status"] == "migrated"
    assert verify_schema(state / DATABASE_NAME)
    with closing(sqlite3.connect(state / "preprocess.sqlite3")) as con:
        assert con.execute("SELECT * FROM projects").fetchall() == [
            ("repo", "queued", "lexical", "preserve detail", 1),
        ]
    with closing(sqlite3.connect(Path(result["backups"][0]) / "preprocess.sqlite3")) as con:
        assert con.execute("SELECT phase FROM projects").fetchone() == ("serena",)
    assert inspect_state_migration_path(state)["status"] == "current"


@pytest.mark.parametrize("damaged_component", ["snapshot", "task_scope"])
def test_composed_replay_rejects_earlier_schema_damage_without_mutation(tmp_path: Path, damaged_component: str):
    state = tmp_path / "state"
    _state_with_incomplete_last_step(state)
    if damaged_component == "snapshot":
        with closing(sqlite3.connect(state / DATABASE_NAME)) as con:
            con.execute("DROP TABLE change_snapshot_finalization")
            con.commit()
    else:
        with closing(sqlite3.connect(state / "agent_state.sqlite")) as con:
            con.execute("CREATE TABLE agent_tasks_projection(task_id TEXT PRIMARY KEY, checkpoint TEXT)")
            con.execute("INSERT INTO agent_tasks_projection VALUES('task',?)", (
                json.dumps({"state_data": {"_agent_task_scope": {"version": 4, "repo_root": "repo"}}}),
            ))
            con.commit()
    before = _contents(state)
    backups = set(tmp_path.glob("state.backup-*"))

    with pytest.raises(RuntimeError, match="earlier state schema v19 also fails"):
        run_state_migrations(state)

    assert _contents(state) == before
    assert set(tmp_path.glob("state.backup-*")) == backups


def test_snapshot_verifier_observes_committed_schema_changes_still_in_wal(tmp_path: Path):
    database = tmp_path / DATABASE_NAME
    create_schema(database)
    with closing(sqlite3.connect(database)) as writer:
        writer.execute("CREATE TABLE unsupported_extension(value TEXT)")
        writer.commit()
        assert Path(f"{database}-wal").is_file()
        assert verify_schema(database) is False


@pytest.mark.parametrize("corruption", ["unknown_id", "invalid_digest", "extra_row", "changed_schema"])
def test_runtime_rejects_malformed_filename_receipt_without_mutation(tmp_path: Path, corruption: str):
    from local_ai_hub.agent_events import AgentStateStore
    from local_ai_hub.sqlite_support import readonly_sqlite_connection
    from local_ai_hub.state_lifecycle import AGENT_STATE_FILENAME_RECEIPT

    state = tmp_path / "state"
    database = _state_with_v6_agent_schema(state)
    database.rename(state / "agent_state.sqlite3")
    run_state_migrations(state)
    with readonly_sqlite_connection(database) as con:
        AgentStateStore._classify_schema(con)
    with closing(sqlite3.connect(database)) as con:
        if corruption == "unknown_id":
            con.execute(f'UPDATE "{AGENT_STATE_FILENAME_RECEIPT}" SET migration_id=?', ("unknown",))
        elif corruption == "invalid_digest":
            con.execute(f'UPDATE "{AGENT_STATE_FILENAME_RECEIPT}" SET source_sha256=?', ("z" * 64,))
        elif corruption == "extra_row":
            con.execute(f'INSERT INTO "{AGENT_STATE_FILENAME_RECEIPT}" VALUES(?,?)', ("extra", "0" * 64))
        else:
            con.execute(f'ALTER TABLE "{AGENT_STATE_FILENAME_RECEIPT}" ADD COLUMN unknown_data TEXT')
        con.commit()
    before = _contents(state)

    with readonly_sqlite_connection(database) as con, pytest.raises(RuntimeError, match="unsupported agent_state"):
        AgentStateStore._classify_schema(con)

    assert _contents(state) == before
