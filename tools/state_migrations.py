"""Backup-protected, consecutive offline state migrations for setup/update."""

from __future__ import annotations

import hashlib
import json
import math
import os
import sqlite3
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from contextlib import closing, contextmanager
from pathlib import Path, PurePosixPath
from typing import Any, Callable, Mapping

from local_ai_hub.state_lifecycle import (
    AGENT_STATE_FILENAME_MIGRATION_ID as _AGENT_STATE_FILENAME_MIGRATION_ID,
    AGENT_STATE_FILENAME_RECEIPT as _AGENT_STATE_FILENAME_RECEIPT,
    AGENT_STATE_FILENAME_RECEIPT_SQL,
    BOOTSTRAP_STATE_ENTRIES,
    CURRENT_STATE_VERSION,
    ensure_state_version,
    read_state_version,
    state_activation_lock,
    write_state_version,
)
from local_ai_hub.project_identity import project_scope_id, worktree_scope_id
from local_ai_hub.install_identity import STATE_GUARD_NAME, StateDirectoryLease
from tools.legacy_board_archive import migrate_legacy_board_database, read_legacy_board_archive
from local_ai_hub.endpoint_stats import ENDPOINT_CALL_IDS_TABLE_SIGNATURE, ENDPOINT_STATS_TABLE_SIGNATURE
from local_ai_hub.telemetry_contracts import (
    _LAYA_DECISION_FIELDS,
    _LAYA_DECISION_PRE_RUNTIME_FIELDS,
    load_telemetry_json,
    normalize_laya_decision_metadata,
)

_REPARSE_POINT = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)

_EMBEDDING_SPACE_RECOVERY_MESSAGE = (
    "Embedding space metadata is missing. Run an explicit workspace reindex after verifying "
    "the configured embedding model."
)


def _read_only_uri(database: Path) -> str:
    """Avoid creating SQLite sidecars while inspecting a checkpointed database."""
    uri = database.resolve().as_uri() + "?mode=ro"
    for suffix in ("-wal", "-journal"):
        sidecar = database.with_name(database.name + suffix)
        if sidecar.exists() and sidecar.stat().st_size:
            # Pending transactions must be read through SQLite's journal rules.
            return uri
    return uri + "&immutable=1"


class StateMigration:
    """Callbacks must close state handles before returning so Windows can swap the staged directory."""

    def __init__(
        self,
        source_version: int,
        target_version: int,
        migrate: Callable[[Path], None],
        verify: Callable[[Path], bool],
    ) -> None:
        self.source_version = source_version
        self.target_version = target_version
        self.migrate = migrate
        self.verify = verify


class StateMigrationPreflightError(ValueError):
    """Known non-mutating setup refusal before any service or payload change."""

    def __init__(self, reason_code: str, message: str, *, state_owner_status: str | None = None) -> None:
        self.reason_code = reason_code
        self.state_owner_status = state_owner_status
        super().__init__(message)


class StateMigrationError(RuntimeError):
    """A migration failed after creating a verified backup."""

    def __init__(self, backup_path: Path, cause: Exception) -> None:
        self.backup_path = backup_path
        # A schema marker alone cannot prove restoration. Callers must not
        # replay this backup over an original tree preserved after a race.
        self.original_state_restored: bool | None = None
        super().__init__(f"state migration failed. Verified original backup retained at {backup_path}. {cause}")


_RELATION_V6 = (
    ("relation_id", "TEXT", 0, None, 1), ("source_entity", "TEXT", 1, None, 0),
    ("relation", "TEXT", 1, None, 0), ("target_entity", "TEXT", 1, None, 0),
    ("weight", "REAL", 1, "1.0", 0), ("metadata", "TEXT", 1, "'{}'", 0),
    ("created_at", "REAL", 1, None, 0), ("updated_at", "REAL", 1, None, 0),
)
_RELATION_V7 = (*_RELATION_V6, ("repository_id", "TEXT", 1, "''", 0))
_EMBEDDINGS_V5 = (
    ("record_id", "TEXT", 0, None, 1), ("embedding", "TEXT", 1, None, 0),
    ("created_at", "REAL", 1, None, 0),
)
_EMBEDDINGS_V7 = (
    *_EMBEDDINGS_V5,
    ("embedding_space_id", "TEXT", 1, "''", 0), ("model_name", "TEXT", 1, "''", 0),
    ("dimension", "INTEGER", 1, "0", 0),
)


def _table_signature(con: sqlite3.Connection, table: str) -> tuple[tuple[str, str, int, str | None, int], ...] | None:
    rows = con.execute(f'PRAGMA table_info("{table}")').fetchall()
    if not rows:
        return None
    return tuple(
        (str(row[1]), str(row[2]).upper(), int(row[3]), None if row[4] is None else str(row[4]), int(row[5]))
        for row in rows
    )


_ENDPOINT_STATS_ALLOWED_TABLES = {
    "endpoint_stats", "endpoint_stats_basename_archive", "endpoint_stats_exact", "endpoint_call_ids",
}


def _endpoint_stats_row_digest(con: sqlite3.Connection, table: str) -> str:
    rows = con.execute(
        f'SELECT * FROM "{table}" ORDER BY scope_root, item_type, item_name'
    ).fetchall()
    return hashlib.sha256(repr(rows).encode("utf-8")).hexdigest()


_SOURCE_INDEX_V6 = ("root", "path", "content_hash", "text", "updated_at")
_SOURCE_INDEX_V7 = (*_SOURCE_INDEX_V6, "text_origin")
_FILE_CARD_V6 = (
    "content_hash", "model", "pipeline_version", "status", "attempts", "retry_after",
    "lease_until", "last_error", "updated_at",
)
_FILE_CARD_V7 = (*_FILE_CARD_V6[:7], "claim_id", *_FILE_CARD_V6[7:])
_FILE_CARD_V7_APPENDED = (*_FILE_CARD_V6, "claim_id")
_FILE_REFS_V6 = (
    "root", "path", "content_hash", "size", "mtime_ns", "needs_hash", "rag_hash",
    "last_accessed_at", "generation", "card_key", "updated_at",
)
_FILE_REFS_V7 = (*_FILE_REFS_V6, "centrality_score")
_FILE_REFS_V7_CENTRALITY_BEFORE_UPDATED = (
    *_FILE_REFS_V6[:-1], "centrality_score", _FILE_REFS_V6[-1],
)
_EXTERNAL_INDEX_V6 = ("root", "backend", "revision_hash", "status", "updated_at", "error")
_EXTERNAL_INDEX_V7 = (*_EXTERNAL_INDEX_V6, "retry_count")


def _table_columns(con: sqlite3.Connection, table: str) -> tuple[str, ...] | None:
    rows = con.execute(f'PRAGMA table_info("{table}")').fetchall()
    return tuple(str(row[1]) for row in rows) if rows else None


def _is_supported_unversioned_v5_state(root: Path) -> bool:
    """Recognize the last unversioned v5 layout by exact durable schema, never by filename alone."""
    canonical_db = root / "agent_state.sqlite"
    legacy_db = root / "agent_state.sqlite3"
    if canonical_db.exists() and legacy_db.exists() and not _retained_agent_state_is_verified(root):
        raise RuntimeError("unversioned state contains both Agent State database paths; state is unchanged")
    agent_db = canonical_db if canonical_db.exists() else legacy_db
    board_db = root / "agent_board.sqlite"
    if not agent_db.is_file() or agent_db.is_symlink() or not board_db.is_file() or board_db.is_symlink():
        return False
    uri = _read_only_uri(agent_db)
    try:
        with closing(sqlite3.connect(uri, uri=True, timeout=2.0)) as con:
            if con.execute("PRAGMA quick_check").fetchone() != ("ok",):
                raise RuntimeError("unversioned v5 agent state failed integrity check; state is unchanged")
            if con.execute("PRAGMA user_version").fetchone() != (1,):
                return False
            if (_table_signature(con, "agent_entity_relations") != _RELATION_V6
                    or _table_signature(con, "agent_memory_embeddings") != _EMBEDDINGS_V5):
                return False
            if con.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='agent_memory_records'"
            ).fetchone():
                invalid = con.execute(
                    "SELECT 1 FROM agent_memory_records WHERE provenance IS NOT NULL AND ("
                    "json_valid(provenance) = 0 OR "
                    "json_type(CASE WHEN json_valid(provenance) THEN provenance ELSE '{}' END) != 'object') "
                    "LIMIT 1"
                ).fetchone()
                if invalid:
                    raise RuntimeError("unversioned v5 state contains invalid memory provenance; state is unchanged")
                tenant = con.execute(
                    "SELECT 1 FROM agent_memory_records WHERE "
                    "json_type(CASE WHEN json_valid(provenance) THEN provenance ELSE '{}' END, '$.tenant') IS NOT NULL "
                    "OR json_type(CASE WHEN json_valid(provenance) THEN provenance ELSE '{}' END, '$.tenant_id') IS NOT NULL "
                    "OR json_type(CASE WHEN json_valid(provenance) THEN provenance ELSE '{}' END, '$.tenant_key') IS NOT NULL "
                    "OR json_type(CASE WHEN json_valid(provenance) THEN provenance ELSE '{}' END, '$.tenant_scope') IS NOT NULL "
                    "LIMIT 1"
                ).fetchone()
                if tenant:
                    raise RuntimeError(
                        "unversioned v5 state contains retired tenant identity; state is unchanged"
                    )
    except sqlite3.Error as exc:
        raise RuntimeError(f"unversioned v5 agent state is unreadable; state is unchanged: {exc}") from exc
    return True


def _reject_retired_memory_tenant_state(root: Path) -> None:
    database = root / "agent_state.sqlite"
    if not database.exists():
        return
    if not database.is_file() or database.is_symlink():
        raise RuntimeError("agent state path is not a regular database file; state is unchanged")
    uri = _read_only_uri(database)
    try:
        with closing(sqlite3.connect(uri, uri=True, timeout=2.0)) as con:
            if con.execute("PRAGMA quick_check").fetchone() != ("ok",):
                raise RuntimeError("agent state failed integrity check; state is unchanged")
            if con.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='agent_memory_records'"
            ).fetchone() is None:
                return
            columns = {str(row[1]) for row in con.execute("PRAGMA table_info(agent_memory_records)")}
            if "provenance" not in columns:
                return
            invalid = con.execute(
                "SELECT 1 FROM agent_memory_records WHERE provenance IS NOT NULL AND ("
                "json_valid(provenance) = 0 OR "
                "json_type(CASE WHEN json_valid(provenance) THEN provenance ELSE '{}' END) != 'object') "
                "LIMIT 1"
            ).fetchone()
            if invalid:
                raise RuntimeError("state contains invalid memory provenance; state is unchanged")
            retired = con.execute(
                "SELECT 1 FROM agent_memory_records WHERE "
                "json_type(CASE WHEN json_valid(provenance) THEN provenance ELSE '{}' END, '$.tenant') IS NOT NULL "
                "OR json_type(CASE WHEN json_valid(provenance) THEN provenance ELSE '{}' END, '$.tenant_id') IS NOT NULL "
                "OR json_type(CASE WHEN json_valid(provenance) THEN provenance ELSE '{}' END, '$.tenant_key') IS NOT NULL "
                "OR json_type(CASE WHEN json_valid(provenance) THEN provenance ELSE '{}' END, '$.tenant_scope') IS NOT NULL "
                "LIMIT 1"
            ).fetchone()
            if retired:
                raise RuntimeError(
                    "state contains retired tenant identity in agent_memory_records.provenance; "
                    "state is unchanged. No update migration supports this retired format; "
                    "preserve the original state and backups for data recovery."
                )
    except sqlite3.Error as exc:
        raise RuntimeError(f"agent state preflight failed; state is unchanged: {exc}") from exc


def _create_file_card_enrichment_v7(con: sqlite3.Connection, *, appended_claim_id: bool) -> None:
    con.execute("ALTER TABLE file_card_enrichment RENAME TO file_card_enrichment_migration_v6")
    con.execute("""CREATE TABLE file_card_enrichment (
        content_hash TEXT NOT NULL,
        model TEXT NOT NULL,
        pipeline_version TEXT NOT NULL,
        status TEXT NOT NULL,
        attempts INTEGER NOT NULL DEFAULT 0,
        retry_after REAL NOT NULL DEFAULT 0,
        lease_until REAL NOT NULL DEFAULT 0,
        claim_id TEXT,
        last_error TEXT,
        updated_at REAL NOT NULL,
        PRIMARY KEY(content_hash,model,pipeline_version)
    )""")
    if appended_claim_id:
        source = "content_hash,model,pipeline_version,status,attempts,retry_after,lease_until,claim_id,last_error,updated_at"
        target = source
    else:
        source = "content_hash,model,pipeline_version,status,attempts,retry_after,lease_until,last_error,updated_at"
        target = "content_hash,model,pipeline_version,status,attempts,retry_after,lease_until,last_error,updated_at"
        con.execute(f"INSERT INTO file_card_enrichment({target}) SELECT {source} FROM file_card_enrichment_migration_v6")
        con.execute("DROP TABLE file_card_enrichment_migration_v6")
        return
    con.execute(f"INSERT INTO file_card_enrichment({target}) SELECT {source} FROM file_card_enrichment_migration_v6")
    con.execute("DROP TABLE file_card_enrichment_migration_v6")


def _preprocess_schema_v7(state: Path) -> bool:
    database = state / "preprocess.sqlite3"
    if not database.exists():
        return True
    from local_ai_hub.preprocess_lexical import has_canonical_shared_fts

    with closing(sqlite3.connect(_read_only_uri(database), uri=True)) as con:
        tables = {str(row[0]) for row in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if "source_index" in tables and _table_columns(con, "source_index") != _SOURCE_INDEX_V7:
            return False
        if "file_card_enrichment" in tables and _table_columns(con, "file_card_enrichment") != _FILE_CARD_V7:
            return False
        if "file_refs" in tables and _table_columns(con, "file_refs") not in {
            _FILE_REFS_V7, _FILE_REFS_V7_CENTRALITY_BEFORE_UPDATED,
        }:
            return False
        if "external_index_state" in tables and _table_columns(con, "external_index_state") != _EXTERNAL_INDEX_V7:
            return False
        return has_canonical_shared_fts(con)


def _migrate_preprocess_schema_6_to_7(state: Path) -> None:
    database = state / "preprocess.sqlite3"
    if not database.exists():
        return
    if not database.is_file() or database.is_symlink():
        raise RuntimeError(f"preprocess state path is not a regular database file: {database}")
    from local_ai_hub.preprocess_lexical import SHARED_FTS_ROWS, has_canonical_shared_fts, initialize_fts_rows
    from tools.preprocess_fts_migration import advance_fts_migration, fts_layout

    with closing(sqlite3.connect(database, timeout=15.0)) as con:
        con.execute("PRAGMA busy_timeout=15000")
        tables = {str(row[0]) for row in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        con.execute("BEGIN IMMEDIATE")
        if "source_index" in tables:
            columns = _table_columns(con, "source_index")
            if columns == _SOURCE_INDEX_V6:
                con.execute("ALTER TABLE source_index ADD COLUMN text_origin TEXT NOT NULL DEFAULT 'unknown'")
            elif columns != _SOURCE_INDEX_V7:
                raise RuntimeError("unsupported source_index schema for state 6->7 migration")

        if "file_card_enrichment" in tables:
            columns = _table_columns(con, "file_card_enrichment")
            if columns == _FILE_CARD_V6:
                _create_file_card_enrichment_v7(con, appended_claim_id=False)
            elif columns == _FILE_CARD_V7_APPENDED:
                _create_file_card_enrichment_v7(con, appended_claim_id=True)
            elif columns != _FILE_CARD_V7:
                raise RuntimeError("unsupported file_card_enrichment schema for state 6->7 migration")

        if "file_refs" in tables:
            columns = _table_columns(con, "file_refs")
            if columns == _FILE_REFS_V6:
                con.execute("ALTER TABLE file_refs ADD COLUMN centrality_score REAL NOT NULL DEFAULT 0.0")
            elif columns not in {_FILE_REFS_V7, _FILE_REFS_V7_CENTRALITY_BEFORE_UPDATED}:
                raise RuntimeError("unsupported file_refs schema for state 6->7 migration")

        if "external_index_state" in tables:
            columns = _table_columns(con, "external_index_state")
            if columns == _EXTERNAL_INDEX_V6:
                con.execute("ALTER TABLE external_index_state ADD COLUMN retry_count INTEGER NOT NULL DEFAULT 0")
            elif columns != _EXTERNAL_INDEX_V7:
                raise RuntimeError("unsupported external_index_state schema for state 6->7 migration")
        con.commit()

        # FTS copy is resumable in batches, but runs only against the staged copy
        # while the update owns the state. Startup refuses to perform this work.
        if con.execute("SELECT 1 FROM sqlite_master WHERE name='source_fts'").fetchone() is None:
            initialize_fts_rows(con, allow_create=True)
        while advance_fts_migration(con, write_timeout_seconds=30.0):
            pass
        if fts_layout(con) != SHARED_FTS_ROWS or not has_canonical_shared_fts(con):
            raise RuntimeError("preprocess FTS migration did not reach the canonical schema")
        if con.execute("PRAGMA quick_check").fetchone() != ("ok",):
            raise RuntimeError("preprocess database failed integrity check after 6->7 migration")


def _state_schema_v7(state: Path) -> bool:
    database = state / "agent_state.sqlite"
    if database.exists():
        with closing(sqlite3.connect(_read_only_uri(database), uri=True)) as con:
            tables = {str(row[0]) for row in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            expected = {
                "agent_entity_relations": _RELATION_V7,
                "agent_memory_embeddings": _EMBEDDINGS_V7,
            }
            if not all(table not in tables or _table_signature(con, table) == signature for table, signature in expected.items()):
                return False
    return _preprocess_schema_v7(state)


def _state_schema_v8(state: Path) -> bool:
    database = state / "agent_board.sqlite"
    sidecars = (state / "agent_board.sqlite-wal", state / "agent_board.sqlite-shm")
    if not _state_schema_v7(state) or database.exists() or any(path.exists() for path in sidecars):
        return False
    try:
        read_legacy_board_archive(state)
    except (OSError, ValueError):
        return False
    return True


def _endpoint_stats_schema_v9(state: Path) -> bool:
    database = state / "endpoint_stats.sqlite3"
    if not database.exists():
        return not any((state / f"{database.name}{suffix}").exists() for suffix in ("-wal", "-shm"))
    if not database.is_file() or database.is_symlink():
        return False
    try:
        uri = _read_only_uri(database)
        with closing(sqlite3.connect(uri, uri=True, timeout=3.0)) as con:
            if con.execute("PRAGMA quick_check").fetchone() != ("ok",):
                return False
            tables = {
                str(row[0]) for row in con.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
                )
            }
            if tables - _ENDPOINT_STATS_ALLOWED_TABLES or "endpoint_stats" in tables:
                return False
            for table in ("endpoint_stats_basename_archive", "endpoint_stats_exact"):
                if table in tables and _table_signature(con, table) != ENDPOINT_STATS_TABLE_SIGNATURE:
                    return False
            if "endpoint_call_ids" in tables and _table_signature(con, "endpoint_call_ids") != ENDPOINT_CALL_IDS_TABLE_SIGNATURE:
                return False
        return True
    except (OSError, sqlite3.Error, ValueError):
        return False


def _state_schema_v9(state: Path) -> bool:
    return _state_schema_v8(state) and _endpoint_stats_schema_v9(state)


_TELEMETRY_SNAPSHOT_SIGNATURE = (
    ("id", "INTEGER", 0, None, 1),
    ("created_at", "REAL", 1, None, 0),
    ("name", "TEXT", 1, None, 0),
    ("metrics_json", "TEXT", 1, None, 0),
)


def _telemetry_snapshots_are_v10(con: sqlite3.Connection) -> bool:
    tables = {
        str(row[0]) for row in con.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
        )
    }
    if "snapshots" not in tables:
        return True
    if _table_signature(con, "snapshots") != _TELEMETRY_SNAPSHOT_SIGNATURE:
        return False
    for (raw,) in con.execute("SELECT metrics_json FROM snapshots WHERE name='laya_decision'"):
        try:
            metadata = normalize_laya_decision_metadata(load_telemetry_json(raw))
        except (TypeError, ValueError, json.JSONDecodeError):
            continue
        if isinstance(metadata, dict) and frozenset(metadata) == _LAYA_DECISION_PRE_RUNTIME_FIELDS:
            return False
    return True


def _telemetry_laya_schema_v10(state: Path) -> bool:
    database = state / "telemetry.sqlite3"
    if not database.exists():
        return not any((state / f"{database.name}{suffix}").exists() for suffix in ("-wal", "-shm"))
    if not database.is_file() or database.is_symlink():
        return False
    try:
        uri = _read_only_uri(database)
        with closing(sqlite3.connect(uri, uri=True, timeout=3.0)) as con:
            if con.execute("PRAGMA quick_check").fetchone() != ("ok",):
                return False
            return _telemetry_snapshots_are_v10(con)
    except (OSError, sqlite3.Error, ValueError):
        return False


def _state_schema_v10(state: Path) -> bool:
    return _state_schema_v9(state) and _telemetry_laya_schema_v10(state)


_AGENT_INCIDENTS_SIGNATURE = (
    ("incident_id", "TEXT", 0, None, 1),
    ("operation_class", "TEXT", 1, None, 0),
    ("error_class", "TEXT", 1, None, 0),
    ("signature_hash", "TEXT", 1, None, 0),
    ("redacted_message", "TEXT", 1, None, 0),
    ("state_revision", "TEXT", 1, None, 0),
    ("attempts", "INTEGER", 1, None, 0),
    ("evidence_ids", "TEXT", 1, None, 0),
    ("root_cause", "TEXT", 0, None, 0),
    ("verified_fix", "TEXT", 0, None, 0),
    ("confidence", "REAL", 1, None, 0),
    ("resolved", "INTEGER", 1, None, 0),
    ("created_at", "REAL", 1, None, 0),
    ("updated_at", "REAL", 1, None, 0),
    ("expires_at", "REAL", 0, None, 0),
    ("affected_paths", "TEXT", 1, "'[]'", 0),
    ("ignored", "INTEGER", 1, "0", 0),
    ("repository_key", "TEXT", 1, "''", 0),
)


def _agent_incidents_v11(state: Path, *, migrate: bool) -> bool:
    database = state / "agent_state.sqlite"
    if not database.exists():
        if any((state / f"{database.name}{suffix}").exists() for suffix in ("-wal", "-shm")):
            if migrate:
                raise RuntimeError("agent incident sidecar exists without its database")
            return False
        return True
    if not database.is_file() or database.is_symlink():
        if migrate:
            raise RuntimeError("agent state path is not a regular database file")
        return False
    try:
        uri = database.resolve().as_uri() + "?mode=rw" if migrate else _read_only_uri(database)
        with closing(sqlite3.connect(uri, uri=True, timeout=15.0 if migrate else 3.0)) as con:
            if con.execute("PRAGMA quick_check").fetchone() != ("ok",):
                if migrate:
                    raise RuntimeError("agent state database failed integrity check")
                return False
            tables = {str(row[0]) for row in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if "agent_incidents" not in tables:
                return True
            if _table_signature(con, "agent_incidents") != _AGENT_INCIDENTS_SIGNATURE:
                if migrate:
                    raise RuntimeError("unsupported agent_incidents schema for state 10->11 migration")
                return False
            if migrate:
                con.execute("PRAGMA busy_timeout=15000")
                con.execute("BEGIN IMMEDIATE")
                before = int(con.execute(
                    "SELECT COUNT(*) FROM agent_incidents "
                    "WHERE lower(trim(coalesce(verified_fix, ''))) = 'resolved'"
                ).fetchone()[0])
                updated = 0
                if before:
                    updated = con.execute(
                        "UPDATE agent_incidents SET verified_fix=NULL, resolved=0 "
                        "WHERE lower(trim(coalesce(verified_fix, ''))) = 'resolved'"
                    ).rowcount
                remaining = int(con.execute(
                    "SELECT COUNT(*) FROM agent_incidents "
                    "WHERE lower(trim(coalesce(verified_fix, ''))) = 'resolved'"
                ).fetchone()[0])
                if remaining or updated != before:
                    raise RuntimeError("agent incident placeholder migration failed row verification")
                con.commit()
            else:
                if con.execute(
                    "SELECT 1 FROM agent_incidents "
                    "WHERE lower(trim(coalesce(verified_fix, ''))) = 'resolved' LIMIT 1"
                ).fetchone():
                    return False
            return con.execute("PRAGMA quick_check").fetchone() == ("ok",)
    except (OSError, sqlite3.Error, ValueError):
        if migrate:
            raise
        return False


def _state_schema_v11(state: Path) -> bool:
    return _state_schema_v10(state) and _agent_incidents_v11(state, migrate=False)


def _migrate_incident_placeholder_10_to_11(state: Path) -> None:
    if not _agent_incidents_v11(state, migrate=True):
        raise RuntimeError("agent incident state failed verification after 10->11 migration")


_WORK_ORDER_COLUMNS_V12 = {
    "work_id", "root", "task", "state", "payload_json", "result_json",
    "cancel_requested", "created_at", "updated_at",
}
_VERIFICATION_RECEIPT_FIELDS_V12 = {
    "receipt_id", "task_id", "criterion", "owner", "change_intent_id", "evidence_id",
    "command_id", "repository_revision", "mutation_generation", "evidence_type",
    "observed_at", "expires_at", "passed", "details",
}


def _canonical_work_receipt_v12(receipt: object) -> bool:
    if not isinstance(receipt, dict) or set(receipt) != _VERIFICATION_RECEIPT_FIELDS_V12:
        return False
    text_fields = (
        "receipt_id", "task_id", "criterion", "owner", "change_intent_id",
        "evidence_id", "command_id", "repository_revision", "evidence_type",
    )
    if any(
        type(receipt.get(name)) is not str
        or "\x00" in receipt[name]
        or receipt[name].strip() != receipt[name]
        for name in text_fields
    ):
        return False
    if not all(receipt.get(name) for name in ("receipt_id", "task_id", "criterion")):
        return False
    if receipt.get("evidence_type") not in {"test", "benchmark", "source_review"}:
        return False
    if type(receipt.get("passed")) is not bool:
        return False
    generation = receipt.get("mutation_generation")
    observed_at = receipt.get("observed_at")
    expires_at = receipt.get("expires_at")
    details = receipt.get("details")
    if type(generation) is not int or generation < 0:
        return False
    if type(observed_at) not in (int, float) or not math.isfinite(observed_at) or observed_at < 0:
        return False
    if expires_at is not None and (
        type(expires_at) not in (int, float) or not math.isfinite(expires_at) or expires_at < 0
    ):
        return False
    if not isinstance(details, dict):
        return False
    if receipt["passed"] and not receipt["evidence_id"]:
        return False
    return not (
        receipt["passed"]
        and receipt["evidence_type"] in {"test", "benchmark"}
        and not receipt["command_id"]
    )


def _work_order_receipts_v12(state: Path, *, migrate: bool) -> bool:
    database = state / "work_orders.sqlite3"
    if not database.exists():
        return True
    if not database.is_file() or database.is_symlink():
        raise RuntimeError(f"work order state path is not a regular database file: {database}")
    try:
        with closing(sqlite3.connect(database if migrate else _read_only_uri(database), uri=not migrate, timeout=15.0)) as con:
            con.execute("PRAGMA busy_timeout=15000")
            con.execute("BEGIN IMMEDIATE" if migrate else "BEGIN")
            tables = {
                str(row[0]) for row in con.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                )
            }
            if "work_orders" not in tables:
                con.rollback()
                return True
            columns = {
                str(row[1]) for row in con.execute("PRAGMA table_info(work_orders)").fetchall()
            }
            if columns != _WORK_ORDER_COLUMNS_V12:
                raise RuntimeError("unsupported work_orders schema for state 11->12 migration")
            rows = con.execute(
                "SELECT work_id,state,result_json FROM work_orders ORDER BY work_id"
            ).fetchall()
            for work_id, work_state, raw_result in rows:
                try:
                    result = json.loads(str(raw_result or "{}"))
                except (TypeError, ValueError) as exc:
                    raise RuntimeError("invalid work order result during state 11->12 migration") from exc
                if not isinstance(result, dict):
                    raise RuntimeError("work order result must be an object during state 11->12 migration")
                receipts = result.get("verification_receipts")
                if receipts is None:
                    continue
                if not isinstance(receipts, list):
                    raise RuntimeError("work order verification_receipts must be a list during state 11->12 migration")
                canonical = all(_canonical_work_receipt_v12(receipt) for receipt in receipts)
                if canonical:
                    continue
                if not migrate:
                    con.rollback()
                    return False
                invalid_criteria = sorted({
                    str(receipt.get("criterion", "")).strip()
                    for receipt in receipts
                    if isinstance(receipt, dict) and str(receipt.get("criterion", "")).strip()
                })
                result["verification_receipts"] = []
                verification = result.get("verification")
                if isinstance(verification, dict):
                    gate = verification.get("receipt_gate")
                    if isinstance(gate, dict):
                        gate["complete"] = False
                        gate["unsatisfied_criteria"] = invalid_criteria or [
                            "verification receipts need fresh evidence"
                        ]
                next_state = str(work_state)
                if next_state == "complete":
                    next_state = "needs_agent"
                    result["status"] = "needs_agent"
                    result["error"] = (
                        "Update migration invalidated noncanonical verification receipts; "
                        "run verification again."
                    )
                updated = con.execute(
                    "UPDATE work_orders SET state=?,result_json=? WHERE work_id=? AND state=? AND result_json=?",
                    (
                        next_state,
                        json.dumps(result, ensure_ascii=False, separators=(",", ":")),
                        work_id,
                        work_state,
                        raw_result,
                    ),
                )
                if updated.rowcount != 1:
                    raise RuntimeError("work order changed during state 11->12 migration")
            if migrate:
                con.commit()
            else:
                con.rollback()
            return True
    except (OSError, sqlite3.Error, ValueError, TypeError):
        if migrate:
            raise
        return False


def _state_schema_v12_vee(state: Path) -> bool:
    return _state_schema_v11(state) and _work_order_receipts_v12(state, migrate=False)


def _migrate_work_order_receipts_11_to_12(state: Path) -> None:
    if not _work_order_receipts_v12(state, migrate=True):
        raise RuntimeError("work order receipts failed verification after 11->12 migration")


def _archive_unsigned_problem_dispositions(value: Any) -> tuple[Any, bool]:
    changed = False
    if isinstance(value, list):
        result = []
        for item in value:
            converted, item_changed = _archive_unsigned_problem_dispositions(item)
            result.append(converted)
            changed |= item_changed
        return result, changed
    if not isinstance(value, dict):
        return value, False
    result = {}
    for key, item in value.items():
        converted, item_changed = _archive_unsigned_problem_dispositions(item)
        result[key] = converted
        changed |= item_changed
    registry = result.get("_verified_execution_problems")
    if isinstance(registry, dict):
        for record in registry.values():
            if not isinstance(record, dict):
                continue
            active = record.get("dispositions", [])
            if not isinstance(active, list):
                raise ValueError("invalid execution problem history during 12->13 migration")
            unsigned = [entry for entry in active if not (
                isinstance(entry, dict) and isinstance(entry.get("authentication"), dict)
                and entry["authentication"].get("scheme") == "ed25519"
                and set(entry["authentication"]) >= {
                    "reviewer_id", "task_id", "repository_id", "public_key",
                    "public_key_sha256", "payload_sha256", "signature_sha256", "signature",
                }
            )]
            if unsigned:
                if len(unsigned) + len(record.get("historical_dispositions", [])) > 16:
                    raise ValueError("execution problem history exceeds migration bound")
                archived = list(record.get("historical_dispositions", []))
                archived.extend({"status": "unverified", "entry": entry} for entry in unsigned)
                record["historical_dispositions"] = archived
                record["dispositions"] = [entry for entry in active if entry not in unsigned]
                changed = True
    return result, changed


def _migrate_problem_dispositions_12_to_13(state: Path) -> None:
    database = state / "agent_state.sqlite"
    if not database.exists():
        return
    if not database.is_file() or database.is_symlink():
        raise RuntimeError("agent state path is not a regular database file")
    with closing(sqlite3.connect(database, timeout=15.0)) as con:
        con.execute("PRAGMA busy_timeout=15000")
        if con.execute("PRAGMA quick_check").fetchone() != ("ok",):
            raise RuntimeError("agent state database failed integrity check")
        tables = {str(row[0]) for row in con.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        )}
        targets = {
            "agent_tasks_projection": ("checkpoint",),
            "agent_events": ("payload",),
            "agent_snapshots": ("state",),
        }
        updates: list[tuple[str, str, str, Any, Any]] = []
        for table, columns in targets.items():
            if table not in tables:
                continue
            available = {str(row[1]) for row in con.execute(f'PRAGMA table_info("{table}")')}
            for column in columns:
                if column not in available:
                    raise RuntimeError(f"unsupported {table} layout for 12->13 migration")
                key = "task_id" if table == "agent_tasks_projection" else (
                    "event_id" if table == "agent_events" else "snapshot_id"
                )
                if key not in available:
                    raise RuntimeError(f"unsupported {table} identity for 12->13 migration")
                for row_id, raw in con.execute(f'SELECT "{key}", "{column}" FROM "{table}"'):
                    try:
                        parsed = json.loads(raw or "{}")
                    except (TypeError, json.JSONDecodeError) as exc:
                        raise RuntimeError(f"invalid JSON in {table}.{column}") from exc
                    converted, changed = _archive_unsigned_problem_dispositions(parsed)
                    if changed:
                        updates.append((table, column, key, row_id, json.dumps(
                            converted, ensure_ascii=False, separators=(",", ":"),
                        )))
        con.execute("BEGIN IMMEDIATE")
        try:
            for table, column, key, row_id, value in updates:
                result = con.execute(
                    f'UPDATE "{table}" SET "{column}"=? WHERE "{key}"=?', (value, row_id),
                )
                if result.rowcount != 1:
                    raise RuntimeError(f"{table} row changed during 12->13 migration")
            con.commit()
        except Exception:
            con.rollback()
            raise
        if con.execute("PRAGMA quick_check").fetchone() != ("ok",):
            raise RuntimeError("agent state database failed integrity check after 12->13 migration")


def _state_schema_v13_vee(state: Path) -> bool:
    database = state / "agent_state.sqlite"
    if not database.exists():
        return _state_schema_v12_vee(state)
    try:
        with closing(sqlite3.connect(_read_only_uri(database), uri=True, timeout=5.0)) as con:
            if con.execute("PRAGMA quick_check").fetchone() != ("ok",):
                return False
            tables = {str(row[0]) for row in con.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )}
            for table, column in (("agent_tasks_projection", "checkpoint"),
                                  ("agent_events", "payload"), ("agent_snapshots", "state")):
                if table not in tables:
                    continue
                for (raw,) in con.execute(f'SELECT "{column}" FROM "{table}"'):
                    value = json.loads(raw or "{}")
                    converted, changed = _archive_unsigned_problem_dispositions(value)
                    if changed or converted != value:
                        return False
            return _state_schema_v12_vee(state)
    except (OSError, sqlite3.Error, ValueError, TypeError, json.JSONDecodeError):
        return False


def _state_schema_v14_vee(state: Path) -> bool:
    if not _state_schema_v13_vee(state):
        return False
    database = state / "preprocess.sqlite3"
    if not database.exists():
        return not any((state / f"{database.name}{suffix}").exists() for suffix in ("-wal", "-shm"))
    if not database.is_file() or database.is_symlink():
        return False
    try:
        with closing(sqlite3.connect(_read_only_uri(database), uri=True, timeout=5.0)) as con:
            if con.execute("PRAGMA quick_check").fetchone() != ("ok",):
                return False
            tables = {str(row[0]) for row in con.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )}
            if "projects" in tables:
                columns = {str(row[1]) for row in con.execute('PRAGMA table_info("projects")')}
                if "last_error" not in columns or con.execute(
                    "SELECT 1 FROM projects WHERE last_error='embedding_space_rebuild_required' LIMIT 1"
                ).fetchone() is not None:
                    return False
            if "file_refs" in tables:
                from local_ai_hub.preprocess import _ensure_file_refs_revision_tracking

                _ensure_file_refs_revision_tracking(con, allow_create=False)
            return True
    except (OSError, RuntimeError, sqlite3.Error):
        return False


_LEGACY_DURABLE_PATHS = ("leases.sqlite3", "agent_blackboard.sqlite3")
_AGENT_STATE_FILENAME_ARCHIVE = Path("archives") / "agent-state-filename-v1" / "agent_state.sqlite3"


def _sqlite_ok(path: Path) -> None:
    if path.is_symlink() or not path.is_file():
        raise RuntimeError(f"legacy durable database is not a regular file: {path.name}")
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro&immutable=1", uri=True, timeout=5.0)) as con:
        if con.execute("PRAGMA quick_check").fetchone() != ("ok",):
            raise RuntimeError(f"legacy durable database failed integrity check: {path.name}")


def _retained_agent_state_is_verified(state: Path) -> bool:
    """A retired source is archival only; its receipt must prove the original copy."""
    legacy = state / "agent_state.sqlite3"
    if not legacy.exists():
        return not any((state / f"{legacy.name}{suffix}").exists() for suffix in ("-wal", "-shm", "-journal"))
    canonical = state / "agent_state.sqlite"
    if any(_is_link(path) or not path.is_file() for path in (canonical, legacy)):
        return False
    try:
        return not _sqlite_has_user_rows(legacy) or _verified_filename_migration(canonical, legacy)
    except (OSError, sqlite3.Error, RuntimeError):
        return False


def _sqlite_table_shape(con: sqlite3.Connection, schema: str, table: str) -> tuple[tuple[str, str, int, int], ...]:
    return tuple(
        (str(row[1]), str(row[2]).upper(), int(row[3]), int(row[5]))
        for row in con.execute(f'PRAGMA {schema}.table_info("{table}")')
    )


_BOARD_SHAPE = (
    ("board_id", "TEXT", 1, 1), ("section", "TEXT", 1, 2),
    ("content", "TEXT", 1, 0), ("author", "TEXT", 1, 0),
    ("vector_clock", "TEXT", 1, 0), ("timestamp", "REAL", 1, 0),
    ("version", "INTEGER", 1, 0),
)
_LEASE_SHAPES = {
    "leases": (
        ("lease_id", "TEXT", 1, 1), ("owner", "TEXT", 1, 0),
        ("root_id", "TEXT", 1, 0), ("root_path", "TEXT", 1, 0),
        ("path", "TEXT", 1, 2), ("purpose", "TEXT", 1, 0),
        ("created_at", "REAL", 1, 0), ("expires_at", "REAL", 1, 0),
    ),
    "lease_waits": (
        ("owner", "TEXT", 1, 2), ("blocked_by", "TEXT", 1, 3),
        ("root_id", "TEXT", 1, 1), ("requested_path", "TEXT", 1, 4),
        ("updated_at", "REAL", 1, 0),
    ),
}
_LEGACY_LEASE_SHAPES = {
    "leases": (
        ("lease_id", "TEXT", 1, 1), ("tenant", "TEXT", 1, 0),
        ("root_id", "TEXT", 1, 0), ("root_path", "TEXT", 1, 0),
        ("path", "TEXT", 1, 2), ("purpose", "TEXT", 1, 0),
        ("created_at", "REAL", 1, 0), ("expires_at", "REAL", 1, 0),
    ),
    "lease_waits": (
        ("tenant", "TEXT", 1, 1), ("blocked_by", "TEXT", 1, 2),
        ("root_id", "TEXT", 1, 0), ("requested_path", "TEXT", 1, 3),
        ("updated_at", "REAL", 1, 0),
    ),
}


def _merge_legacy_tables(
    state: Path, source: Path, *,
    expected: Mapping[str, tuple[tuple[str, str, int, int], ...]],
    target_shapes: Mapping[str, tuple[tuple[str, str, int, int], ...]] | None = None,
    column_mapping: Mapping[str, str] | None = None,
) -> bool:
    if not source.exists():
        return False
    _sqlite_ok(source)
    with closing(sqlite3.connect(_read_only_uri(source), uri=True, timeout=5.0)) as source_con:
        tables = {str(row[0]) for row in source_con.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
        )}
        if tables - set(expected):
            raise RuntimeError(f"unsupported tables in legacy {source.name}: {sorted(tables - set(expected))}")
        for table in tables:
            if _sqlite_table_shape(source_con, "main", table) != expected[table]:
                raise RuntimeError(f"unsupported schema in legacy {source.name}: {table}")
    target_shapes = target_shapes or expected
    column_mapping = column_mapping or {}
    target = state / "agent_state.sqlite"
    from local_ai_hub.agent_events import AgentStateStore
    state_store = AgentStateStore(target)
    state_store._ensure_schema()
    if target_shapes == _LEASE_SHAPES:
        from local_ai_hub.leases import ScopeLeaseStore

        ScopeLeaseStore(state)
    else:
        from local_ai_hub.agent_blackboard import BlackboardStore

        BlackboardStore(target, state_store=state_store)
    with closing(sqlite3.connect(target, timeout=15.0, isolation_level=None, uri=True)) as con:
        for table, shape in target_shapes.items():
            if table not in tables:
                continue
            columns = tuple(row[0] for row in shape)
            if _sqlite_table_shape(con, "main", table) != shape:
                raise RuntimeError(f"canonical Agent State schema conflict: {table}")
        source_uri = source.resolve().as_uri() + "?mode=ro&immutable=1"
        con.execute("ATTACH DATABASE ? AS legacy", (source_uri,))
        try:
            con.execute("BEGIN IMMEDIATE")
            for table in sorted(tables):
                source_shape = expected[table]
                target_shape = target_shapes[table]
                columns = tuple(row[0] for row in target_shape)
                source_columns = {row[0] for row in source_shape}
                source_name = {
                    column: column if column in source_columns else column_mapping[column]
                    for column in columns
                }
                keys = tuple(column for column, _kind, _required, pk in target_shape if pk)
                join = " AND ".join(
                    f'legacy."{source_name[key]}"=current."{key}"' for key in keys
                )
                different = " OR ".join(
                    f'legacy."{source_name[column]}" IS NOT current."{column}"'
                    for column in columns if column not in keys
                ) or "0"
                conflicts = con.execute(
                    f'SELECT 1 FROM legacy."{table}" AS legacy JOIN main."{table}" AS current '
                    f'ON {join} WHERE {different} LIMIT 1'
                ).fetchone()
                if conflicts:
                    raise RuntimeError(f"legacy {source.name} conflicts with canonical Agent State: {table}")
                column_list = ", ".join(f'"{column}"' for column in columns)
                select_list = ", ".join(f'"{source_name[column]}"' for column in columns)
                con.execute(
                    f'INSERT OR IGNORE INTO main."{table}" ({column_list}) '
                    f'SELECT {select_list} FROM legacy."{table}"'
                )
                missing = con.execute(
                    f'SELECT 1 FROM legacy."{table}" AS legacy LEFT JOIN main."{table}" AS current '
                    f'ON {join} WHERE current."{keys[0]}" IS NULL LIMIT 1'
                ).fetchone()
                if missing:
                    raise RuntimeError(f"legacy {source.name} migration verification failed: {table}")
            con.commit()
        except Exception:
            if con.in_transaction:
                con.rollback()
            raise
        finally:
            con.execute("DETACH DATABASE legacy")
        if con.execute("PRAGMA quick_check").fetchone() != ("ok",):
            raise RuntimeError(f"canonical Agent State failed integrity check after {source.name} migration")
    for suffix in ("", "-wal", "-shm", "-journal"):
        (state / f"{source.name}{suffix}").unlink(missing_ok=True)
    return True


def _migrate_legacy_durable_paths_14_to_15(state: Path) -> None:
    prepare_canonical_agent_state_database(state)
    _archive_legacy_agent_state_database(state)
    staged_sources = []
    for name in ("agent_blackboard.sqlite3", "leases.sqlite3"):
        source = state / name
        if not source.exists():
            continue
        _sqlite_ok(source)
        for suffix in ("-wal", "-shm", "-journal"):
            if (state / f"{name}{suffix}").exists():
                raise RuntimeError(f"legacy durable database has an uncheckpointed sidecar: {name}{suffix}")
        staged = state / f".update-migration-{name}"
        if staged.exists():
            raise RuntimeError(f"legacy durable database migration staging path already exists: {staged.name}")
        os.replace(source, staged)
        staged_sources.append((staged, name))
    for source, original_name in staged_sources:
        if original_name == "leases.sqlite3":
            uri = source.resolve().as_uri() + "?mode=ro&immutable=1"
            with closing(sqlite3.connect(uri, uri=True, timeout=5.0)) as con:
                legacy_columns = {
                    table: _sqlite_table_shape(con, "main", table)
                    for table in _LEGACY_LEASE_SHAPES
                    if con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone()
                }
            legacy_schema = bool(legacy_columns) and all(
                _LEGACY_LEASE_SHAPES[table] == shape for table, shape in legacy_columns.items()
            )
            owner_schema = bool(legacy_columns) and all(
                _LEASE_SHAPES[table] == shape for table, shape in legacy_columns.items()
            )
            if not (legacy_schema or owner_schema):
                raise RuntimeError("unsupported schema in legacy leases.sqlite3")
            _merge_legacy_tables(
                state, source,
                expected=_LEGACY_LEASE_SHAPES if legacy_schema else _LEASE_SHAPES,
                target_shapes=_LEASE_SHAPES,
                column_mapping={"owner": "tenant"} if legacy_schema else {},
            )
            continue
        _merge_legacy_tables(
            state, source,
            expected={"agent_blackboard": _BOARD_SHAPE},
        )
def _state_schema_v15_vee(state: Path) -> bool:
    if (not _state_schema_v14_vee(state)
            or not _retained_agent_state_is_verified(state)
            or any((state / name).exists() for name in _LEGACY_DURABLE_PATHS)
            or any(state.glob(".update-migration-*.sqlite3"))
            or (state / ".update-migration-validate-agent-state").exists()):
        return False
    return True


def _migrate_laya_candidate_hashes_15_to_16(state: Path) -> None:
    database = state / "agent_state.sqlite"
    if not database.exists():
        if any((state / f"{database.name}{suffix}").exists() for suffix in ("-wal", "-shm", "-journal")):
            raise RuntimeError("Agent State sidecar exists without its database")
        return
    if not database.is_file() or database.is_symlink():
        raise RuntimeError("Agent State path is not a regular database file")
    from local_ai_hub.laya_candidates import _candidate_content_hash, _captured_candidate_hash

    uri = database.resolve().as_uri() + "?mode=rw"
    with closing(sqlite3.connect(uri, uri=True, timeout=15.0)) as con:
        con.execute("PRAGMA busy_timeout=15000")
        if con.execute("PRAGMA quick_check").fetchone() != ("ok",):
            raise RuntimeError("Agent State failed integrity check before candidate hash migration")
        if con.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='laya_candidates'"
        ).fetchone() is None:
            return
        expected_columns = (
            "candidate_id", "repository_scope", "task_id", "session_id", "group_id",
            "content_hash", "status", "candidate_json", "created_at", "updated_at",
        )
        if _table_columns(con, "laya_candidates") != expected_columns:
            raise RuntimeError("unsupported Laya candidate schema for state 15->16 migration")
        con.execute("BEGIN IMMEDIATE")
        try:
            rows = con.execute(
                "SELECT candidate_id,repository_scope,task_id,session_id,content_hash,candidate_json "
                "FROM laya_candidates ORDER BY candidate_id"
            ).fetchall()
            for candidate_id, scope, task_id, session_id, stored_hash, candidate_json in rows:
                if any(type(value) is not str or not value for value in (
                    candidate_id, scope, task_id, session_id, stored_hash, candidate_json,
                )):
                    raise RuntimeError("Laya candidate identity or hash is invalid")
                current_hash = _candidate_content_hash(scope, task_id, session_id, candidate_json)
                if stored_hash == current_hash:
                    continue
                if stored_hash != _captured_candidate_hash(candidate_json):
                    raise RuntimeError(f"Laya candidate {candidate_id} has an unsupported content hash")
                result = con.execute(
                    "UPDATE laya_candidates SET content_hash=? WHERE candidate_id=? AND content_hash=?",
                    (current_hash, candidate_id, stored_hash),
                )
                if result.rowcount != 1:
                    raise RuntimeError(f"Laya candidate {candidate_id} changed during migration")
            if con.execute("PRAGMA quick_check").fetchone() != ("ok",):
                raise RuntimeError("Agent State failed integrity check during candidate hash migration")
            con.commit()
        except Exception:
            if con.in_transaction:
                con.rollback()
            raise


def _state_schema_v16_vee(state: Path) -> bool:
    if not _state_schema_v15_vee(state):
        return False
    database = state / "agent_state.sqlite"
    if not database.exists():
        return not any((state / f"{database.name}{suffix}").exists() for suffix in ("-wal", "-shm", "-journal"))
    try:
        from local_ai_hub.laya_candidates import _candidate_content_hash

        uri = _read_only_uri(database)
        with closing(sqlite3.connect(uri, uri=True, timeout=5.0)) as con:
            if con.execute("PRAGMA quick_check").fetchone() != ("ok",):
                return False
            if con.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='laya_candidates'"
            ).fetchone() is None:
                return True
            rows = con.execute(
                "SELECT repository_scope,task_id,session_id,content_hash,candidate_json FROM laya_candidates"
            )
            return all(
                type(scope) is str and type(task_id) is str and type(session_id) is str
                and type(stored_hash) is str and type(candidate_json) is str
                and bool(scope) and bool(task_id) and bool(session_id) and bool(stored_hash) and bool(candidate_json)
                and stored_hash == _candidate_content_hash(scope, task_id, session_id, candidate_json)
                for scope, task_id, session_id, stored_hash, candidate_json in rows
            )
    except (OSError, sqlite3.Error, TypeError, ValueError, json.JSONDecodeError):
        return False


_VERIFICATION_RECEIPT_COLUMNS_V17 = (
    "receipt_id", "task_id", "criterion", "change_intent_id", "evidence_id", "command_id",
    "repository_revision", "observed_at", "expires_at", "passed", "details",
)


def _verified_execution_receipts_17(state: Path, *, migrate: bool) -> bool:
    database = state / "agent_state.sqlite"
    if not database.exists():
        if any((state / f"{database.name}{suffix}").exists() for suffix in ("-wal", "-shm", "-journal")):
            raise RuntimeError("Agent State sidecar exists without its database")
        return True
    if not database.is_file() or database.is_symlink():
        raise RuntimeError("Agent State path is not a regular database file")

    from local_ai_hub.agent_verification import _stored_receipt

    with closing(sqlite3.connect(database if migrate else _read_only_uri(database), uri=not migrate, timeout=15.0)) as con:
        con.execute("PRAGMA busy_timeout=15000")
        if con.execute("PRAGMA quick_check").fetchone() != ("ok",):
            raise RuntimeError("Agent State failed integrity check before receipt migration")
        tables = {str(row[0]) for row in con.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        )}
        if "agent_verification_receipts" not in tables:
            return True
        if tuple(_table_columns(con, "agent_verification_receipts")) != _VERIFICATION_RECEIPT_COLUMNS_V17:
            raise RuntimeError("unsupported verification receipt schema for state 16->17 migration")
        rows = con.execute(
            "SELECT receipt_id,task_id,criterion,change_intent_id,evidence_id,command_id,"
            "repository_revision,observed_at,expires_at,passed,details "
            "FROM agent_verification_receipts ORDER BY receipt_id"
        ).fetchall()
        invalid: list[tuple[Any, ...]] = []
        for row in rows:
            try:
                _stored_receipt(row)
            except (KeyError, TypeError, ValueError, OverflowError, json.JSONDecodeError):
                invalid.append(tuple(row))
        if not invalid:
            return True
        if not migrate:
            return False
        if "agent_events" not in tables:
            raise RuntimeError("noncanonical verification receipts lack preserved event history")

        invalid_ids = {str(row[0]) for row in invalid}
        for row in invalid:
            receipt_id, task_id, criterion = (str(row[0]), str(row[1]), str(row[2]))
            event_row = con.execute(
                "SELECT payload FROM agent_events WHERE stream_id=? AND kind=? AND idempotency_key=?",
                (f"verification:{task_id}", "verification.receipt_recorded", f"rcpt_{receipt_id}"),
            ).fetchone()
            if event_row is None:
                raise RuntimeError(f"noncanonical verification receipt {receipt_id} has no preserved event")
            try:
                payload = json.loads(event_row[0])
            except (TypeError, ValueError, json.JSONDecodeError) as exc:
                raise RuntimeError(f"verification receipt history is malformed for {receipt_id}") from exc
            if (not isinstance(payload, dict) or payload.get("receipt_id") != receipt_id
                    or payload.get("task_id") != task_id or payload.get("criterion") != criterion):
                raise RuntimeError(f"verification receipt history does not match {receipt_id}")
        state_store = None
        projection_columns: set[str] = set()
        if "agent_tasks_projection" in tables:
            from local_ai_hub.agent_events import AgentEvent, AgentStateStore

            state_store = AgentStateStore(database)
            state_store._ensure_schema()
            projection_columns = set(_table_columns(con, "agent_tasks_projection"))
            if not {"task_id", "status", "owner", "lease_id", "receipts", "heartbeat_expires_at", "updated_at"}.issubset(projection_columns):
                raise RuntimeError("unsupported task projection for verification receipt migration")
        con.execute("BEGIN IMMEDIATE")
        try:
            if state_store is not None:
                task_rows = con.execute(
                    "SELECT task_id,status,owner,lease_id,receipts,heartbeat_expires_at,updated_at "
                    "FROM agent_tasks_projection ORDER BY task_id"
                ).fetchall()
                for task_id, status, owner, lease_id, raw_receipts, heartbeat, updated_at in task_rows:
                    try:
                        receipts = json.loads(raw_receipts)
                    except (TypeError, ValueError, json.JSONDecodeError) as exc:
                        raise RuntimeError(f"task receipt mapping is malformed for {task_id}") from exc
                    if not isinstance(receipts, dict) or any(
                        not isinstance(criterion, str) or not isinstance(receipt_id, str)
                        for criterion, receipt_id in receipts.items()
                    ):
                        raise RuntimeError(f"task receipt mapping is malformed for {task_id}")
                    cleaned = {criterion: receipt_id for criterion, receipt_id in receipts.items()
                               if receipt_id not in invalid_ids}
                    if cleaned == receipts:
                        continue
                    reopened = status == "completed"
                    now = time.time()
                    result = con.execute(
                        "UPDATE agent_tasks_projection SET status=?,owner=?,lease_id=?,receipts=?,"
                        "heartbeat_expires_at=?,updated_at=? WHERE task_id=? AND status=? AND receipts=?",
                        ("active" if reopened else status, "" if reopened else owner,
                         "" if reopened else lease_id,
                         json.dumps(cleaned, ensure_ascii=False, sort_keys=True, separators=(",", ":")),
                         0.0 if reopened else heartbeat, max(now, float(updated_at)), task_id,
                         status, raw_receipts),
                    )
                    if result.rowcount != 1:
                        raise RuntimeError(f"task {task_id} changed during receipt invalidation migration")
                    ids = sorted(receipt_id for receipt_id in receipts.values() if receipt_id in invalid_ids)
                    digest = hashlib.sha256(json.dumps(ids, separators=(",", ":")).encode("utf-8")).hexdigest()
                    event = AgentEvent.create(
                        stream_id=f"task:{task_id}", kind="task.receipts_invalidated",
                        payload={"reason": "update_invalidated_noncanonical_receipts",
                                 "invalidated_count": len(ids), "invalidated_receipts_sha256": digest,
                                 "invalidated_receipt_ids_preview": ids[:16],
                                 "from_status": status, "to_status": "active" if reopened else status},
                        idempotency_key=f"state_v16_17_receipts_{hashlib.sha256(str(task_id).encode('utf-8')).hexdigest()}",
                        actor="local-ai-hub-updater",
                    )
                    appended = state_store.append_in_transaction(con, event, strict_idempotency=True)
                    if appended.error or appended.event is None:
                        raise RuntimeError(appended.error or f"task receipt invalidation audit failed for {task_id}")
            for row in invalid:
                result = con.execute(
                    "DELETE FROM agent_verification_receipts WHERE receipt_id=? AND task_id=? AND criterion=? AND details IS ?",
                    (row[0], row[1], row[2], row[10]),
                )
                if result.rowcount != 1:
                    raise RuntimeError(f"verification receipt changed during migration: {row[0]}")
            if con.execute("PRAGMA quick_check").fetchone() != ("ok",):
                raise RuntimeError("Agent State failed integrity check during receipt migration")
            con.commit()
        except Exception:
            if con.in_transaction:
                con.rollback()
            raise
    return True


def _migrate_verified_execution_receipts_16_to_17(state: Path) -> None:
    if not _verified_execution_receipts_17(state, migrate=True):
        raise RuntimeError("verified execution receipt migration failed verification")


def _migrate_vee_contracts_17_to_18(state: Path) -> None:
    """Move task contracts to typed VEE and invalidate every pre-cutover receipt."""
    database = state / "agent_state.sqlite"
    if not database.exists():
        if any((state / f"{database.name}{suffix}").exists() for suffix in ("-wal", "-shm", "-journal")):
            raise RuntimeError("Agent State sidecar exists without its database")
        return
    if not database.is_file() or database.is_symlink():
        raise RuntimeError("Agent State path is not a regular database file")

    from local_ai_hub.agent_events import AgentEvent, AgentStateStore
    from local_ai_hub.agent_task_models import GoalContract, TaskState
    from local_ai_hub.json_utils import dumps as json_dumps
    from local_ai_hub.verified_execution import EXECUTION_KEY, EVIDENCE_TYPES, expand_declared_inventory, normalize_execution

    state_store = AgentStateStore(database)
    state_store._ensure_schema()
    with closing(sqlite3.connect(database, timeout=15.0)) as con:
        con.execute("PRAGMA busy_timeout=15000")
        if con.execute("PRAGMA quick_check").fetchone() != ("ok",):
            raise RuntimeError("Agent State failed integrity check before VEE contract migration")
        con.row_factory = sqlite3.Row
        tables = {str(row[0]) for row in con.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        )}
        if "agent_tasks_projection" not in tables:
            if con.execute("SELECT 1 FROM agent_events WHERE kind LIKE 'task.%' LIMIT 1").fetchone():
                raise RuntimeError("task event history lacks its projection during VEE migration")
            return
        required = {"task_id", "status", "owner", "lease_id", "contract", "context", "checkpoint",
                    "receipts", "heartbeat_expires_at", "created_at", "updated_at"}
        if not required.issubset(set(_table_columns(con, "agent_tasks_projection"))):
            raise RuntimeError("unsupported task projection for VEE contract migration")
        task_rows = list(con.execute(
            "SELECT task_id,status,owner,lease_id,contract,context,checkpoint,receipts,heartbeat_expires_at,created_at,updated_at "
            "FROM agent_tasks_projection ORDER BY task_id"
        ).fetchall())
        projected_ids = {str(row["task_id"]) for row in task_rows}
        creation_events = con.execute(
            "SELECT stream_id,seq,event_id,payload FROM agent_events WHERE kind='task.created' ORDER BY stream_id"
        ).fetchall() if "agent_events" in tables else []
        restored_ids: set[str] = set()
        retained_history_ids: set[str] = set()
        for event in creation_events:
            stream_id = str(event["stream_id"])
            if not stream_id.startswith("task:"):
                raise RuntimeError("task creation event has an invalid stream identity")
            task_id = stream_id[5:]
            if task_id in projected_ids:
                continue
            event_count, first_seq, last_seq, creations = con.execute(
                "SELECT COUNT(*), MIN(seq), MAX(seq), SUM(kind='task.created') FROM agent_events WHERE stream_id=?",
                (stream_id,),
            ).fetchone()
            if event["seq"] != 1 or first_seq != 1 or last_seq != event_count or creations != 1:
                raise RuntimeError(f"task {task_id} has an incomplete creation or event history")
            try:
                event_state = TaskState.from_dict(json.loads(event["payload"]))
            except (KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
                raise RuntimeError(f"creation-only task state is malformed for {task_id}") from exc
            if (event_state.task_id != task_id or event_state.status.value != "planned" or event_state.lease_id
                    or event_state.verification_receipts or event_state.heartbeat_expires_at != 0
                    or event_state.checkpoint.state_data.get("worktree") is not None):
                raise RuntimeError(f"creation-only task state cannot be safely restored for {task_id}")
            if event_count > 1:
                # The event ledger retains these runs. Recreating a writable projection
                # from only the initial event would silently reset later task state.
                retained_history_ids.add(task_id)
                continue
            context = event_state.context
            task_rows.append({
                "task_id": task_id, "status": event_state.status.value, "owner": event_state.owner,
                "lease_id": event_state.lease_id, "contract": json_dumps(event_state.contract.to_dict()),
                "context": json_dumps({"repository_id": context.repository_id, "clone_id": context.clone_id,
                    "worktree_id": context.worktree_id, "branch": context.branch, "task_id": context.task_id,
                    "session_id": context.session_id}),
                "checkpoint": json_dumps(event_state.checkpoint.to_dict()), "receipts": "{}",
                "heartbeat_expires_at": event_state.heartbeat_expires_at,
                "created_at": event_state.created_at, "updated_at": event_state.updated_at,
                "_restore_projection": True,
            })
            restored_ids.add(task_id)
        if "agent_events" in tables:
            event_task_ids = {str(row[0])[5:] for row in con.execute(
                "SELECT DISTINCT stream_id FROM agent_events WHERE substr(stream_id,1,5)='task:'"
            )}
            unrecognized = event_task_ids - projected_ids - restored_ids - retained_history_ids
            if unrecognized:
                task_id = sorted(unrecognized)[0]
                raise RuntimeError(f"task {task_id} has event history without a verified creation event")
        prepared: list[dict[str, Any]] = []
        for row in task_rows:
            try:
                contract = json.loads(row["contract"])
                checkpoint = json.loads(row["checkpoint"])
                receipt_map = json.loads(row["receipts"])
            except (TypeError, ValueError, json.JSONDecodeError) as exc:
                raise RuntimeError(f"task data is malformed for {row['task_id']}") from exc
            if (not isinstance(contract, dict) or not isinstance(checkpoint, dict)
                    or not isinstance(receipt_map, dict) or any(
                        type(key) is not str or type(value) is not str for key, value in receipt_map.items()
                    )):
                raise RuntimeError(f"task data is noncanonical for {row['task_id']}")
            original_contract = contract
            if "title" in contract:
                if "goal" in contract:
                    raise RuntimeError(f"task contract has conflicting title and goal for {row['task_id']}")
                contract = {**contract, "goal": contract["title"]}
                del contract["title"]
            requires_recontract = False
            try:
                contract = GoalContract.from_dict(contract).to_dict()
            except (TypeError, ValueError, KeyError) as exc:
                legacy_profile = contract.get("slo_profile")
                if not isinstance(legacy_profile, dict) or EXECUTION_KEY not in legacy_profile:
                    raise RuntimeError(f"task contract cannot be canonicalized for {row['task_id']}: {exc}") from exc
                # Preserve the original mapping in contract history. A stale
                # mapping cannot supply evidence for the revised criteria.
                profile_without_execution = {key: value for key, value in legacy_profile.items() if key != EXECUTION_KEY}
                try:
                    contract = GoalContract.from_dict({**contract, "slo_profile": profile_without_execution}).to_dict()
                except (TypeError, ValueError, KeyError) as invalid:
                    raise RuntimeError(f"task contract cannot be canonicalized for {row['task_id']}: {invalid}") from invalid
                requires_recontract = True
            changed_contract = contract != original_contract
            if set(checkpoint) != {"phase", "next_action", "affected_paths", "evidence_ids", "blockers", "state_data"}:
                raise RuntimeError(f"task checkpoint is noncanonical for {row['task_id']}")
            state_data = checkpoint["state_data"]
            if not isinstance(state_data, dict) or type(checkpoint["blockers"]) is not list:
                raise RuntimeError(f"task checkpoint is malformed for {row['task_id']}")

            criteria = contract.get("acceptance_criteria", [])
            if type(criteria) is not list or any(type(item) is not str or not item.strip() for item in criteria):
                raise RuntimeError(f"task criteria are malformed for {row['task_id']}")
            profile = contract.get("slo_profile", {})
            if type(profile) is not dict:
                raise RuntimeError(f"task contract profile is malformed for {row['task_id']}")
            if criteria:
                original_profile = dict(profile)
                raw_config = profile.get(EXECUTION_KEY, {})
                if type(raw_config) is not dict:
                    raise RuntimeError(f"task VEE contract is malformed for {row['task_id']}")
                try:
                    expanded_criteria, expanded_config = expand_declared_inventory(tuple(criteria), raw_config)
                except (TypeError, ValueError) as exc:
                    raise RuntimeError(f"task VEE inventory cannot be migrated for {row['task_id']}: {exc}") from exc
                units = expanded_config.get("units", {})
                if type(units) is not dict:
                    raise RuntimeError(f"task VEE units are malformed for {row['task_id']}")
                inventory = expanded_config.get("inventory")
                if isinstance(inventory, dict):
                    checks = inventory.get("checks")
                    if type(checks) is not list:
                        raise RuntimeError(f"task VEE inventory checks are malformed for {row['task_id']}")
                    for check in checks:
                        if type(check) is not dict:
                            raise RuntimeError(f"task VEE inventory check is malformed for {row['task_id']}")
                        if check.get("evidence_type") not in EVIDENCE_TYPES:
                            check["evidence_type"] = "source_review"
                            requires_recontract = True
                for criterion in expanded_criteria:
                    metadata = units.setdefault(criterion, {})
                    if type(metadata) is not dict:
                        raise RuntimeError(f"task VEE unit is malformed for {row['task_id']}: {criterion}")
                    if metadata.get("evidence_type") not in EVIDENCE_TYPES:
                        # Placeholder cannot pass completion: the migration marker requires an explicit recontract.
                        metadata["evidence_type"] = "source_review"
                        requires_recontract = True
                expanded_config["units"] = units
                expanded_config["version"] = 1
                try:
                    normalized = normalize_execution(expanded_criteria, expanded_config)
                    updated_contract = GoalContract.from_dict({
                        **contract,
                        "acceptance_criteria": list(expanded_criteria),
                        "slo_profile": {**original_profile, EXECUTION_KEY: normalized},
                    }).to_dict()
                except (TypeError, ValueError, KeyError) as exc:
                    raise RuntimeError(f"task contract cannot be migrated for {row['task_id']}: {exc}") from exc
                changed_contract = changed_contract or updated_contract != contract
                contract = updated_contract
            else:
                # Empty legacy goals remain visible but cannot satisfy the VEE completion gate.
                requires_recontract = True

            if changed_contract or requires_recontract:
                revision = state_data.get("contract_revision", 1)
                history = state_data.get("contract_history", [])
                if type(revision) is not int or revision < 1 or type(history) is not list or len(history) >= 100:
                    raise RuntimeError(f"task contract history is malformed or full for {row['task_id']}")
                if not state_data.get("vee_migration", {}).get("requires_recontract", False):
                    history = [*history, {
                        "revision": revision, "contract": json.loads(row["contract"]),
                        "receipt_ids": dict(receipt_map), "recorded_at": time.time(),
                        "reason": "VEE update migration canonicalized the task contract",
                    }]
                    state_data["contract_history"] = history
                    state_data["contract_revision"] = revision + 1
                    if requires_recontract:
                        state_data["vee_migration"] = {"version": 1, "requires_recontract": True}
                        checkpoint["blockers"] = list(dict.fromkeys((*checkpoint["blockers"], "vee_migration_review_required")))
                    changed_contract = True
            checkpoint["state_data"] = state_data
            prepared.append({
                "task_id": str(row["task_id"]), "status": str(row["status"]),
                "owner": str(row["owner"]), "lease_id": str(row["lease_id"]),
                "contract": contract, "checkpoint": checkpoint, "receipts": receipt_map,
                "context": row["context"], "created_at": float(row["created_at"]),
                "heartbeat": float(row["heartbeat_expires_at"]), "updated_at": float(row["updated_at"]),
                "changed_contract": changed_contract,
                "_restore_projection": bool(row["_restore_projection"]) if isinstance(row, dict) else False,
            })

        con.execute("BEGIN IMMEDIATE")
        try:
            for task in prepared:
                task_id = task["task_id"]
                if task.get("_restore_projection"):
                    con.execute(
                        "INSERT INTO agent_tasks_projection (task_id,status,owner,lease_id,contract,context,checkpoint,"
                        "receipts,heartbeat_expires_at,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                        (task_id, task["status"], task["owner"], task["lease_id"], json_dumps(task["contract"]),
                         task["context"], json_dumps(task["checkpoint"]), "{}", task["heartbeat"],
                         task["created_at"], task["updated_at"]),
                    )
                receipt_rows = con.execute(
                    "SELECT receipt_id FROM agent_verification_receipts WHERE task_id=? ORDER BY receipt_id"
                    if "agent_verification_receipts" in tables else "SELECT '' WHERE 0",
                    (task_id,) if "agent_verification_receipts" in tables else (),
                ).fetchall()
                receipt_ids = [str(item[0]) for item in receipt_rows]
                was_completed = task["status"] == "completed"
                status = "active" if was_completed else task["status"]
                owner = "" if was_completed else task["owner"]
                lease_id = "" if was_completed else task["lease_id"]
                heartbeat = 0.0 if was_completed else task["heartbeat"]
                now = max(time.time(), task["updated_at"])
                con.execute(
                    "UPDATE agent_tasks_projection SET status=?,owner=?,lease_id=?,contract=?,checkpoint=?,"
                    "receipts='{}',heartbeat_expires_at=?,updated_at=? WHERE task_id=?",
                    (status, owner, lease_id, json_dumps(task["contract"]), json_dumps(task["checkpoint"]),
                     heartbeat, now, task_id),
                )
                if "agent_verification_receipts" in tables:
                    con.execute("DELETE FROM agent_verification_receipts WHERE task_id=?", (task_id,))
                creation_events = con.execute(
                    "SELECT seq,event_id,kind,payload FROM agent_events WHERE stream_id=? ORDER BY seq LIMIT 2",
                    (f"task:{task_id}",),
                ).fetchall() if "agent_events" in tables else []
                if (len(creation_events) == 1 and creation_events[0][0] == 1
                        and creation_events[0][2] == "task.created"):
                    try:
                        creation_payload = json.loads(creation_events[0][3])
                    except (TypeError, ValueError, json.JSONDecodeError) as exc:
                        raise RuntimeError(f"creation event is malformed for {task_id}") from exc
                    if not isinstance(creation_payload, dict) or creation_payload.get("task_id") != task_id:
                        raise RuntimeError(f"creation event identity is malformed for {task_id}")
                    creation_payload.update({
                        "status": status, "owner": owner, "lease_id": lease_id,
                        "contract": task["contract"], "checkpoint": task["checkpoint"],
                        "verification_receipts": {}, "updated_at": now,
                        "heartbeat_expires_at": heartbeat,
                    })
                    TaskState.from_dict(creation_payload)
                    changed = con.execute(
                        "UPDATE agent_events SET payload=? WHERE stream_id=? AND seq=1 AND event_id=? AND payload=?",
                        (json_dumps(creation_payload), f"task:{task_id}", creation_events[0][1], creation_events[0][3]),
                    )
                    if changed.rowcount != 1:
                        raise RuntimeError(f"creation event changed during VEE migration for {task_id}")
                if task["changed_contract"]:
                    event = AgentEvent.create(
                        stream_id=f"task:{task_id}", kind="task.contract_revised",
                        payload={"task_id": task_id,
                                 "contract_revision": task["checkpoint"]["state_data"].get("contract_revision", 1),
                                 "acceptance_criteria": task["contract"].get("acceptance_criteria", []),
                                 "contract": task["contract"], "reason": "VEE update migration",
                                 "migration_review_required": task["checkpoint"]["state_data"].get("vee_migration", {}).get("requires_recontract", False)},
                        idempotency_key=f"vee_migration_18_contract_{hashlib.sha256(task_id.encode()).hexdigest()}",
                        actor="local-ai-hub-updater",
                    )
                    appended = state_store.append_in_transaction(con, event, strict_idempotency=True)
                    if appended.error or appended.event is None:
                        raise RuntimeError(appended.error or f"task contract migration event failed for {task_id}")
                if receipt_ids or task["receipts"] or was_completed:
                    digest = hashlib.sha256(json.dumps(sorted(set(receipt_ids) | set(task["receipts"].values())),
                                                    separators=(",", ":")).encode()).hexdigest()
                    event = AgentEvent.create(
                        stream_id=f"task:{task_id}", kind="task.receipts_invalidated",
                        payload={"reason": "vee_update_invalidated_historical_receipts",
                                 "invalidated_count": len(set(receipt_ids) | set(task["receipts"].values())),
                                 "invalidated_receipts_sha256": digest, "from_status": task["status"],
                                 "to_status": status},
                        idempotency_key=f"vee_migration_18_receipts_{hashlib.sha256(task_id.encode()).hexdigest()}",
                        actor="local-ai-hub-updater",
                    )
                    appended = state_store.append_in_transaction(con, event, strict_idempotency=True)
                    if appended.error or appended.event is None:
                        raise RuntimeError(appended.error or f"task receipt invalidation event failed for {task_id}")
            if "agent_verification_receipts" in tables and con.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                raise RuntimeError("Agent State failed integrity check during VEE contract migration")
            con.commit()
        except Exception:
            if con.in_transaction:
                con.rollback()
            raise


def _vee_contracts_18(state: Path) -> bool:
    database = state / "agent_state.sqlite"
    if not database.exists():
        return not any((state / f"{database.name}{suffix}").exists() for suffix in ("-wal", "-shm", "-journal"))
    try:
        from local_ai_hub.agent_task_models import GoalContract

        with closing(sqlite3.connect(_read_only_uri(database), uri=True, timeout=5.0)) as con:
            if con.execute("PRAGMA quick_check").fetchone() != ("ok",):
                return False
            tables = {str(row[0]) for row in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if "agent_tasks_projection" not in tables:
                return True
            columns = {r[1] for r in con.execute("PRAGMA table_info(agent_tasks_projection)")}
            evidence = "status, receipts" if {"status", "receipts"} <= columns else "NULL, NULL"
            rows = con.execute(f"SELECT contract, checkpoint, {evidence} FROM agent_tasks_projection")
            for contract_raw, checkpoint_raw, status, receipts in rows:
                contract, checkpoint = json.loads(contract_raw), json.loads(checkpoint_raw)
                if not isinstance(checkpoint, dict) or not isinstance(checkpoint.get("state_data"), dict):
                    return False
                GoalContract.from_dict(contract)
                if contract.get("acceptance_criteria") and "verified_execution" not in contract.get("slo_profile", {}):
                    # Modern non-VEE tasks can have ordinary acceptance criteria.
                    # No completion or verification evidence may be inferred.
                    if status in {"planned", "active", "failed"} and receipts and json.loads(receipts) == {}:
                        continue
                    if not checkpoint["state_data"].get("vee_migration", {}).get("requires_recontract"):
                        return False
            return True
    except (OSError, sqlite3.Error, TypeError, ValueError, KeyError, json.JSONDecodeError):
        return False


def _migrate_vee_contract_state_17_to_18(state: Path) -> None:
    _migrate_vee_contracts_17_to_18(state)
    if not _vee_contracts_18(state):
        raise RuntimeError("VEE contract migration failed verification")


def _state_schema_v17(state: Path) -> bool:
    return _state_schema_v16(state) and _verified_execution_receipts_17(state, migrate=False)


def _state_schema_v18(state: Path) -> bool:
    return _state_schema_v17(state) and _vee_contracts_18(state)


def _blackboard_json_state_v19(state: Path) -> bool:
    database = state / "agent_state.sqlite"
    if not database.exists():
        return not any((state / f"{database.name}{suffix}").exists() for suffix in ("-wal", "-shm"))
    if not database.is_file() or database.is_symlink():
        return False
    uri = _read_only_uri(database)
    with closing(sqlite3.connect(uri, uri=True, timeout=15.0)) as con:
        if con.execute("PRAGMA quick_check").fetchone() != ("ok",):
            return False
        tables = {str(row[0]) for row in con.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
        )}
        if "agent_blackboard" not in tables:
            return True
        if _sqlite_table_shape(con, "main", "agent_blackboard") != _BOARD_SHAPE:
            return False
        for content, vector_clock in con.execute(
            "SELECT content, vector_clock FROM agent_blackboard"
        ):
            if type(content) is not str or type(vector_clock) is not str:
                return False
            try:
                json.loads(content)
                clock = json.loads(vector_clock)
            except (TypeError, ValueError, json.JSONDecodeError):
                return False
            if (not isinstance(clock, dict)
                    or any(type(key) is not str or type(value) is not int or value < 0
                           for key, value in clock.items())):
                return False
        return True


def _migrate_blackboard_json_18_to_19(state: Path) -> None:
    database = state / "agent_state.sqlite"
    if not database.exists():
        if any((state / f"{database.name}{suffix}").exists() for suffix in ("-wal", "-shm")):
            raise RuntimeError("blackboard database sidecar exists without its database; restore the updater backup")
        return
    if not database.is_file() or database.is_symlink():
        raise RuntimeError("blackboard database path is invalid; restore the updater backup")
    uri = database.resolve().as_uri() + "?mode=rw"
    with closing(sqlite3.connect(uri, uri=True, timeout=15.0)) as con:
        if con.execute("PRAGMA quick_check").fetchone() != ("ok",):
            raise RuntimeError("agent state database failed integrity check before blackboard migration")
        tables = {str(row[0]) for row in con.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
        )}
        if "agent_blackboard" not in tables:
            return
        if _sqlite_table_shape(con, "main", "agent_blackboard") != _BOARD_SHAPE:
            raise RuntimeError("unsupported blackboard schema for state 18->19 migration; restore the updater backup")
        rows = con.execute(
            "SELECT board_id, section, content, vector_clock FROM agent_blackboard"
        ).fetchall()
        updates: list[tuple[str, str, str, str]] = []
        for board_id, section, content, vector_clock in rows:
            if type(content) is not str or type(vector_clock) is not str:
                raise RuntimeError(
                    "blackboard content or vector clock is not text; restore the updater backup and repair the row offline"
                )
            original_content = content
            try:
                json.loads(content)
            except (TypeError, ValueError, json.JSONDecodeError):
                content = json.dumps(content, ensure_ascii=False, separators=(",", ":"))
            try:
                clock = json.loads(vector_clock)
            except (TypeError, ValueError, json.JSONDecodeError) as exc:
                raise RuntimeError(
                    "blackboard vector clock has invalid JSON; restore the updater backup and repair the row offline"
                ) from exc
            if (not isinstance(clock, dict)
                    or any(type(key) is not str or type(value) is not int or value < 0
                           for key, value in clock.items())):
                raise RuntimeError(
                    "blackboard vector clock has an unsupported shape; restore the updater backup and repair the row offline"
                )
            if content != original_content:
                updates.append((str(board_id), str(section), str(original_content), str(content)))

        if updates:
            con.execute("BEGIN IMMEDIATE")
            try:
                for board_id, section, before, after in updates:
                    result = con.execute(
                        "UPDATE agent_blackboard SET content=? WHERE board_id=? AND section=? AND content=?",
                        (after, board_id, section, before),
                    )
                    if result.rowcount != 1:
                        raise RuntimeError("blackboard content changed during state 18->19 migration")
                for content, vector_clock in con.execute(
                    "SELECT content, vector_clock FROM agent_blackboard"
                ):
                    try:
                        json.loads(content)
                        json.loads(vector_clock)
                    except (TypeError, ValueError, json.JSONDecodeError) as exc:
                        raise RuntimeError("blackboard JSON migration failed verification") from exc
                if con.execute("PRAGMA quick_check").fetchone() != ("ok",):
                    raise RuntimeError("blackboard JSON migration failed verification")
                con.commit()
            except Exception:
                con.rollback()
                raise


def _state_schema_v19(state: Path) -> bool:
    return _state_schema_v18(state) and _blackboard_json_state_v19(state)


def _preprocess_phase_state_v20(state: Path) -> bool:
    database = state / "preprocess.sqlite3"
    if _is_link(database):
        return False
    if not database.exists():
        return not any(
            _is_link(state / f"{database.name}{suffix}")
            or (state / f"{database.name}{suffix}").exists()
            for suffix in ("-wal", "-shm")
        )
    if not database.is_file():
        return False
    uri = _read_only_uri(database)
    try:
        with closing(sqlite3.connect(uri, uri=True, timeout=15.0)) as con:
            if con.execute("PRAGMA quick_check").fetchone() != ("ok",):
                return False
            tables = {str(row[0]) for row in con.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )}
            if "projects" not in tables:
                return True
            columns = {str(row[1]) for row in con.execute('PRAGMA table_info("projects")')}
            if not {"root", "phase"}.issubset(columns):
                return False
            return con.execute("SELECT 1 FROM projects WHERE phase='serena' LIMIT 1").fetchone() is None
    except (OSError, sqlite3.Error):
        return False


def _state_schema_v20(state: Path) -> bool:
    return _state_schema_v19(state) and _preprocess_phase_state_v20(state)


def _preprocess_migration_database(state: Path) -> Path | None:
    database = state / "preprocess.sqlite3"
    sidecars = [state / f"{database.name}{suffix}" for suffix in ("-wal", "-shm", "-journal")]
    if _is_link(database) or (database.exists() and not database.is_file()):
        raise RuntimeError("preprocessing database path is not a regular database file")
    if any(_is_link(path) for path in sidecars):
        raise RuntimeError("preprocessing database sidecar must not be a link")
    if not database.exists():
        if any(path.exists() for path in sidecars):
            raise RuntimeError("preprocessing database sidecar exists without its database")
        return None
    return database


def _migrate_preprocess_phase_19_to_20(state: Path) -> None:
    database = _preprocess_migration_database(state)
    if database is None:
        return
    uri = database.resolve().as_uri() + "?mode=rw"
    with closing(sqlite3.connect(uri, uri=True, timeout=15.0)) as con:
        con.execute("PRAGMA busy_timeout=15000")
        if con.execute("PRAGMA quick_check").fetchone() != ("ok",):
            raise RuntimeError("preprocessing database failed integrity check before phase migration")
        tables = {str(row[0]) for row in con.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        )}
        if "projects" not in tables:
            return
        columns = {str(row[1]) for row in con.execute('PRAGMA table_info("projects")')}
        if not {"root", "phase"}.issubset(columns):
            raise RuntimeError("unsupported projects schema for state 19->20 migration")
        con.execute("BEGIN IMMEDIATE")
        try:
            con.execute("UPDATE projects SET phase='lexical' WHERE phase='serena'")
            if con.execute("SELECT 1 FROM projects WHERE phase='serena' LIMIT 1").fetchone() is not None:
                raise RuntimeError("retired preprocessing phase remains after state 19->20 migration")
            if con.execute("PRAGMA quick_check").fetchone() != ("ok",):
                raise RuntimeError("preprocessing phase migration failed database integrity check")
            con.commit()
        except Exception:
            con.rollback()
            raise


def _migrate_preprocess_phase_19_to_20_checked(state: Path) -> None:
    _migrate_preprocess_phase_19_to_20(state)
    if not _state_schema_v20(state):
        raise RuntimeError("preprocessing phase migration failed verification")


def _has_external_index_state(con: sqlite3.Connection) -> bool:
    return con.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='external_index_state'"
    ).fetchone() is not None


def _migrate_preprocess_external_status_20_to_21(state: Path) -> None:
    database = _preprocess_migration_database(state)
    if database is None:
        return
    uri = database.resolve().as_uri() + "?mode=rw"
    with closing(sqlite3.connect(uri, uri=True, timeout=15.0)) as con, con:
        if _has_external_index_state(con):
            con.execute("UPDATE external_index_state SET status='unavailable' WHERE status='skipped'")


def _state_schema_v21(state: Path) -> bool:
    try:
        database = _preprocess_migration_database(state)
        if not _state_schema_v20(state):
            return False
        if database is None:
            return True
        with closing(sqlite3.connect(_read_only_uri(database), uri=True, timeout=15.0)) as con:
            return (
                not _has_external_index_state(con)
                or con.execute("SELECT 1 FROM external_index_state WHERE status='skipped' LIMIT 1").fetchone() is None
            )
    except (OSError, RuntimeError, sqlite3.Error):
        return False


_TELEMETRY_TIMING_COLUMNS = (
    ("queue_wait_ms", "queue_wait_measured"),
    ("service_ms", "service_measured"),
)


def _telemetry_timing_database(state: Path) -> Path | None:
    database = state / "telemetry.sqlite3"
    if _is_link(database) or (database.exists() and not database.is_file()):
        raise RuntimeError("telemetry path is not a regular database file")
    if database.exists():
        return database
    if any((state / f"{database.name}{suffix}").exists() for suffix in ("-wal", "-shm")):
        raise RuntimeError("telemetry sidecar exists without its database")
    return None


def _telemetry_timing_columns(con: sqlite3.Connection) -> dict[str, tuple[str, int, str | None]]:
    return {str(row[1]): (str(row[2]), int(row[3]), row[4]) for row in con.execute("PRAGMA table_info(events)")}


def _migrate_telemetry_timing_21_to_22(state: Path) -> None:
    database = _telemetry_timing_database(state)
    if database is None:
        return
    uri = database.resolve().as_uri() + "?mode=rw"
    with closing(sqlite3.connect(uri, uri=True, timeout=15.0)) as con, con:
        con.execute("BEGIN IMMEDIATE")
        columns = _telemetry_timing_columns(con)
        if any(columns.get(value) != ("REAL", 1, "0") for value, _ in _TELEMETRY_TIMING_COLUMNS):
            raise RuntimeError("unsupported telemetry timing schema for state 21->22 migration")
        if any(flag in columns for _, flag in _TELEMETRY_TIMING_COLUMNS):
            if all(columns.get(flag) == ("INTEGER", 1, "0") for _, flag in _TELEMETRY_TIMING_COLUMNS):
                return
            raise RuntimeError("incomplete telemetry timing coverage columns")
        for value, flag in _TELEMETRY_TIMING_COLUMNS:
            con.execute(f"ALTER TABLE events ADD COLUMN {flag} INTEGER NOT NULL DEFAULT 0 CHECK({flag} IN (0,1))")
            # A positive old value establishes a measurement. A zero is ambiguous.
            con.execute(
                f"UPDATE events SET {flag}=1 "
                f"WHERE typeof({value}) IN ('integer','real') AND {value}>0 AND {value}<1e999"
            )
        if con.execute("PRAGMA quick_check").fetchone() != ("ok",):
            raise RuntimeError("telemetry timing migration failed database integrity check")


def _state_schema_v22(state: Path) -> bool:
    try:
        if not _state_schema_v21(state):
            return False
        database = _telemetry_timing_database(state)
        if database is None:
            return True
        with closing(sqlite3.connect(_read_only_uri(database), uri=True, timeout=15.0)) as con:
            columns = _telemetry_timing_columns(con)
            return all(columns.get(value) == ("REAL", 1, "0") and columns.get(flag) == ("INTEGER", 1, "0")
                       for value, flag in _TELEMETRY_TIMING_COLUMNS)
    except (OSError, RuntimeError, sqlite3.Error):
        return False


_UNSCOPED_BOARD_ARCHIVE = "agent_blackboard_unscoped_archive"


def _verified_legacy_swarm_board(con: sqlite3.Connection, row: tuple[Any, ...]) -> str | None:
    from local_ai_hub.agent_blackboard import scoped_board_id

    board_id, section, content, author, clock, timestamp, version = row
    swarm_id = board_id.removeprefix("swarm:")
    if swarm_id == board_id or section not in {"code", "test", "review"}:
        return None
    swarm = con.execute("SELECT root FROM agent_swarms WHERE swarm_id=?", (swarm_id,)).fetchone()
    if swarm is None or not isinstance(swarm[0], str) or not Path(swarm[0]).is_absolute():
        return None
    # HTTP task boards did not accept a caller-supplied idempotency key.
    prefix = f"swarm-step:{swarm_id}:"
    event = con.execute(
        "SELECT idempotency_key, payload FROM agent_events "
        "WHERE stream_id=? AND kind='blackboard.updated' AND substr(idempotency_key, 1, ?)=? "
        "ORDER BY seq DESC LIMIT 1",
        (f"blackboard:{board_id}:{section}", len(prefix), prefix),
    ).fetchone()
    if event is None:
        return None
    step_version, _, event_section = event[0][len(prefix):].partition(":")
    if not step_version.isascii() or not step_version.isdecimal() or event_section != section:
        return None
    try:
        snapshot = {
            "board_id": board_id,
            "section": {
                "section": section, "content": json.loads(content), "author": author,
                "clock": json.loads(clock), "timestamp": timestamp, "version": version, "etag": f"v{version}",
            },
            "expected_version": 0,
        }
        if json.dumps(json.loads(event[1]), sort_keys=True, allow_nan=False) != json.dumps(
            snapshot, sort_keys=True, allow_nan=False
        ):
            return None
    except (TypeError, ValueError):
        return None
    return scoped_board_id("swarm", swarm[0], swarm_id)


def _migrate_blackboard_scope_22_to_23(state: Path) -> None:
    database = state / "agent_state.sqlite"
    if not database.exists():
        return
    if _is_link(database) or not database.is_file():
        raise RuntimeError("blackboard database path is invalid")
    with closing(sqlite3.connect(database.resolve().as_uri() + "?mode=rw", uri=True, timeout=15.0)) as con, con:
        con.execute("BEGIN IMMEDIATE")
        tables = {row[0] for row in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if "agent_blackboard" not in tables:
            return
        if _sqlite_table_shape(con, "main", "agent_blackboard") != _BOARD_SHAPE:
            raise RuntimeError("unsupported blackboard schema for state 22->23 migration")
        original_count = con.execute("SELECT COUNT(*) FROM agent_blackboard").fetchone()[0]
        if not original_count:
            return
        con.execute(
            "CREATE TEMP TABLE restored_boards("
            "board_id TEXT NOT NULL, section TEXT NOT NULL, scoped_id TEXT NOT NULL, PRIMARY KEY(board_id, section))"
        )
        if {"agent_swarms", "agent_events"} <= tables:
            for row in con.execute(
                "SELECT board_id, section, content, author, vector_clock, timestamp, version "
                "FROM agent_blackboard WHERE board_id GLOB 'swarm:*'"
            ):
                if key := _verified_legacy_swarm_board(con, row):
                    con.execute("INSERT INTO restored_boards VALUES(?,?,?)", (row[0], row[1], key))
        con.execute(
            f"CREATE TABLE {_UNSCOPED_BOARD_ARCHIVE} ("
            "board_id TEXT NOT NULL, section TEXT NOT NULL, content TEXT NOT NULL, author TEXT NOT NULL, "
            "vector_clock TEXT NOT NULL, timestamp REAL NOT NULL, version INTEGER NOT NULL, "
            "PRIMARY KEY(board_id, section))"
        )
        lookup = (
            "SELECT scoped_id FROM restored_boards "
            "WHERE board_id=agent_blackboard.board_id AND section=agent_blackboard.section"
        )
        archived = con.execute(
            f"INSERT INTO {_UNSCOPED_BOARD_ARCHIVE} SELECT * FROM agent_blackboard WHERE NOT EXISTS ({lookup})"
        ).rowcount
        con.execute(f"DELETE FROM agent_blackboard WHERE NOT EXISTS ({lookup})")
        restored = con.execute(f"UPDATE agent_blackboard SET board_id=({lookup})").rowcount
        if archived + restored != original_count or con.execute("PRAGMA quick_check").fetchone() != ("ok",):
            raise RuntimeError("blackboard scope migration failed verification")


def _state_schema_v23(state: Path) -> bool:
    try:
        if not _state_schema_v22(state):
            return False
        database = state / "agent_state.sqlite"
        if not database.exists():
            return True
        with closing(sqlite3.connect(_read_only_uri(database), uri=True, timeout=15.0)) as con:
            tables = {row[0] for row in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if _UNSCOPED_BOARD_ARCHIVE in tables and _sqlite_table_shape(con, "main", _UNSCOPED_BOARD_ARCHIVE) != _BOARD_SHAPE:
                return False
            if "agent_blackboard" not in tables:
                return True
            for (board_id,) in con.execute("SELECT DISTINCT board_id FROM agent_blackboard"):
                scope, _, digest = board_id.rpartition(":")
                if scope not in {"board:task", "board:swarm"} or len(digest) != 64 or set(digest) - set("0123456789abcdef"):
                    return False
            return True
    except (OSError, RuntimeError, sqlite3.Error):
        return False


def _migrate_preprocess_schema_13_to_14(state: Path) -> None:
    database = state / "preprocess.sqlite3"
    if not database.exists():
        if any((state / f"{database.name}{suffix}").exists() for suffix in ("-wal", "-shm")):
            raise RuntimeError("preprocessing database sidecar exists without its database")
        return
    if not database.is_file() or database.is_symlink():
        raise RuntimeError("preprocessing database path is not a regular database file")
    uri = database.resolve().as_uri() + "?mode=rw"
    with closing(sqlite3.connect(uri, uri=True, timeout=15.0)) as con:
        con.execute("PRAGMA busy_timeout=15000")
        if con.execute("PRAGMA quick_check").fetchone() != ("ok",):
            raise RuntimeError("preprocessing database failed integrity check")
        tables = {str(row[0]) for row in con.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        )}
        if "projects" in tables:
            columns = {str(row[1]) for row in con.execute('PRAGMA table_info("projects")')}
            if "last_error" not in columns:
                raise RuntimeError("unsupported projects schema for state 13->14 migration")
            con.execute("BEGIN IMMEDIATE")
            try:
                con.execute(
                    "UPDATE projects SET last_error=? WHERE last_error='embedding_space_rebuild_required'",
                    (_EMBEDDING_SPACE_RECOVERY_MESSAGE,),
                )
                con.commit()
            except Exception:
                con.rollback()
                raise
        if "file_refs" in tables:
            from local_ai_hub.preprocess import _ensure_file_refs_revision_tracking

            _ensure_file_refs_revision_tracking(con, allow_create=True)
        if con.execute("PRAGMA quick_check").fetchone() != ("ok",):
            raise RuntimeError("preprocessing database failed integrity check after 13->14 migration")


def _migrate_agent_schema_6_to_7(state: Path) -> None:
    database = state / "agent_state.sqlite"
    if database.exists():
        if not database.is_file() or database.is_symlink():
            raise RuntimeError(f"agent state path is not a regular database file: {database}")
        with closing(sqlite3.connect(database, timeout=15.0)) as con:
            con.execute("PRAGMA busy_timeout=15000")
            con.execute("BEGIN IMMEDIATE")
            tables = {str(row[0]) for row in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            relation = _table_signature(con, "agent_entity_relations") if "agent_entity_relations" in tables else None
            if relation == _RELATION_V6:
                con.execute(
                    "ALTER TABLE agent_entity_relations ADD COLUMN repository_id TEXT NOT NULL DEFAULT ''"
                )
            elif relation is not None and relation != _RELATION_V7:
                raise RuntimeError("unsupported agent_entity_relations schema for state 6->7 migration")

            embeddings = _table_signature(con, "agent_memory_embeddings") if "agent_memory_embeddings" in tables else None
            if embeddings == _EMBEDDINGS_V5:
                extra_objects = con.execute(
                    "SELECT type,name FROM sqlite_master WHERE tbl_name='agent_memory_embeddings' "
                    "AND name NOT LIKE 'sqlite_%' AND type!='table'"
                ).fetchall()
                if extra_objects:
                    raise RuntimeError("unsupported agent_memory_embeddings indexes or triggers for state 6->7 migration")
                con.execute("""CREATE TABLE agent_memory_embeddings__state_v7 (
                    record_id TEXT PRIMARY KEY,
                    embedding TEXT NOT NULL,
                    created_at REAL NOT NULL,
                    embedding_space_id TEXT NOT NULL DEFAULT '',
                    model_name TEXT NOT NULL DEFAULT '',
                    dimension INTEGER NOT NULL DEFAULT 0
                );""")
                con.execute("""INSERT INTO agent_memory_embeddings__state_v7
                    (record_id, embedding, created_at)
                    SELECT record_id, embedding, created_at FROM agent_memory_embeddings""")
                before_rows = int(con.execute("SELECT COUNT(*) FROM agent_memory_embeddings").fetchone()[0])
                after_rows = int(con.execute(
                    "SELECT COUNT(*) FROM agent_memory_embeddings__state_v7"
                ).fetchone()[0])
                if before_rows != after_rows:
                    raise RuntimeError("agent memory embeddings changed during state 6->7 migration")
                con.execute("DROP TABLE agent_memory_embeddings")
                con.execute("""CREATE TABLE agent_memory_embeddings (
                                record_id TEXT PRIMARY KEY,
                                embedding TEXT NOT NULL,
                                created_at REAL NOT NULL,
                                embedding_space_id TEXT NOT NULL DEFAULT '',
                                model_name TEXT NOT NULL DEFAULT '',
                                dimension INTEGER NOT NULL DEFAULT 0
                            )""")
                con.execute("""INSERT INTO agent_memory_embeddings
                    (record_id, embedding, created_at, embedding_space_id, model_name, dimension)
                    SELECT record_id, embedding, created_at, embedding_space_id, model_name, dimension
                    FROM agent_memory_embeddings__state_v7""")
                con.execute("DROP TABLE agent_memory_embeddings__state_v7")
            elif embeddings is not None and embeddings != _EMBEDDINGS_V7:
                raise RuntimeError("unsupported agent_memory_embeddings schema for state 6->7 migration")
            con.commit()
            if con.execute("PRAGMA quick_check").fetchone() != ("ok",):
                raise RuntimeError("agent state database failed integrity check after 6->7 migration")
    _migrate_preprocess_schema_6_to_7(state)


def _migrate_legacy_board_7_to_8(state: Path) -> None:
    migrate_legacy_board_database(state)


def _migrate_endpoint_stats_8_to_9(state: Path) -> None:
    database = state / "endpoint_stats.sqlite3"
    if not database.exists():
        if any((state / f"{database.name}{suffix}").exists() for suffix in ("-wal", "-shm")):
            raise RuntimeError("endpoint statistics sidecar exists without its database")
        return
    if not database.is_file() or database.is_symlink():
        raise RuntimeError("endpoint statistics path is not a regular database file")
    uri = database.resolve().as_uri() + "?mode=rw"
    with closing(sqlite3.connect(uri, uri=True, timeout=15.0)) as con:
        con.execute("PRAGMA busy_timeout=15000")
        if con.execute("PRAGMA quick_check").fetchone() != ("ok",):
            raise RuntimeError("endpoint statistics database failed integrity check")
        tables = {
            str(row[0]) for row in con.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
            )
        }
        if tables - _ENDPOINT_STATS_ALLOWED_TABLES:
            raise RuntimeError("endpoint statistics database has unsupported tables")
        if "endpoint_stats_exact" in tables and _table_signature(con, "endpoint_stats_exact") != ENDPOINT_STATS_TABLE_SIGNATURE:
            raise RuntimeError("unsupported exact endpoint statistics schema for state 8->9 migration")
        if "endpoint_call_ids" in tables and _table_signature(con, "endpoint_call_ids") != ENDPOINT_CALL_IDS_TABLE_SIGNATURE:
            raise RuntimeError("unsupported endpoint call-id schema for state 8->9 migration")

        legacy = "endpoint_stats" in tables
        archived = "endpoint_stats_basename_archive" in tables
        if legacy and archived:
            raise RuntimeError("endpoint statistics legacy table and archive both exist")
        if legacy and _table_signature(con, "endpoint_stats") != ENDPOINT_STATS_TABLE_SIGNATURE:
            raise RuntimeError("unsupported basename endpoint statistics schema for state 8->9 migration")
        if archived and _table_signature(con, "endpoint_stats_basename_archive") != ENDPOINT_STATS_TABLE_SIGNATURE:
            raise RuntimeError("unsupported endpoint statistics archive schema for state 8->9 migration")

        if legacy:
            con.execute("BEGIN IMMEDIATE")
            try:
                before = _endpoint_stats_row_digest(con, "endpoint_stats")
                before_count = con.execute("SELECT COUNT(*) FROM endpoint_stats").fetchone()[0]
                for index in ("idx_ep_stats_root", "idx_ep_stats_item"):
                    row = con.execute(
                        "SELECT tbl_name FROM sqlite_master WHERE type='index' AND name=?", (index,)
                    ).fetchone()
                    if row is not None:
                        if row[0] != "endpoint_stats":
                            raise RuntimeError(f"unexpected endpoint statistics index owner: {index}")
                        con.execute(f'DROP INDEX "{index}"')
                con.execute("ALTER TABLE endpoint_stats RENAME TO endpoint_stats_basename_archive")
                after = _endpoint_stats_row_digest(con, "endpoint_stats_basename_archive")
                after_count = con.execute("SELECT COUNT(*) FROM endpoint_stats_basename_archive").fetchone()[0]
                if before != after or before_count != after_count:
                    raise RuntimeError("endpoint statistics archive verification failed")
                con.commit()
            except Exception:
                con.rollback()
                raise
        if con.execute("PRAGMA quick_check").fetchone() != ("ok",):
            raise RuntimeError("endpoint statistics database failed integrity check after 8->9 migration")


def _migrate_laya_telemetry_9_to_10(state: Path) -> None:
    database = state / "telemetry.sqlite3"
    if not database.exists():
        if any((state / f"{database.name}{suffix}").exists() for suffix in ("-wal", "-shm")):
            raise RuntimeError("telemetry sidecar exists without its database")
        return
    if not database.is_file() or database.is_symlink():
        raise RuntimeError("telemetry path is not a regular database file")
    uri = database.resolve().as_uri() + "?mode=rw"
    with closing(sqlite3.connect(uri, uri=True, timeout=15.0)) as con:
        con.execute("PRAGMA busy_timeout=15000")
        if con.execute("PRAGMA quick_check").fetchone() != ("ok",):
            raise RuntimeError("telemetry database failed integrity check")
        tables = {
            str(row[0]) for row in con.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
            )
        }
        if "snapshots" not in tables:
            return
        if _table_signature(con, "snapshots") != _TELEMETRY_SNAPSHOT_SIGNATURE:
            raise RuntimeError("unsupported snapshots table schema for state 9->10 migration")

        rows = con.execute(
            "SELECT id, metrics_json FROM snapshots WHERE name='laya_decision'"
        ).fetchall()
        converted: list[tuple[int, str, str]] = []
        for row_id, raw in rows:
            try:
                metadata = normalize_laya_decision_metadata(load_telemetry_json(raw))
            except (TypeError, ValueError, json.JSONDecodeError):
                continue
            if not isinstance(metadata, dict) or frozenset(metadata) != _LAYA_DECISION_PRE_RUNTIME_FIELDS:
                continue
            upgraded = {**metadata, **{field: None for field in _LAYA_DECISION_FIELDS - _LAYA_DECISION_PRE_RUNTIME_FIELDS}}
            encoded = json.dumps(upgraded, ensure_ascii=False, separators=(",", ":"))
            converted.append((int(row_id), str(raw), encoded))

        if converted:
            con.execute("BEGIN IMMEDIATE")
            try:
                for row_id, before, after in converted:
                    result = con.execute(
                        "UPDATE snapshots SET metrics_json=? WHERE id=? AND name='laya_decision' AND metrics_json=?",
                        (after, row_id, before),
                    )
                    if result.rowcount != 1:
                        raise RuntimeError("Laya telemetry row changed during state 9->10 migration")
                if not _telemetry_snapshots_are_v10(con):
                    raise RuntimeError("Laya telemetry migration output failed verification")
                con.commit()
            except Exception:
                con.rollback()
                raise
        if con.execute("PRAGMA quick_check").fetchone() != ("ok",):
            raise RuntimeError("telemetry database failed integrity check after 9->10 migration")


# Parallel feature migrations share the global state-version sequence.
def _laya_candidate_hashes_v14(state: Path) -> bool:
    database = state / "agent_state.sqlite"
    if not database.exists():
        return not any((state / f"{database.name}{suffix}").exists() for suffix in ("-wal", "-shm"))
    if not database.is_file() or database.is_symlink():
        return False
    try:
        with closing(sqlite3.connect(_read_only_uri(database), uri=True, timeout=2.0)) as con:
            con.row_factory = sqlite3.Row
            tables = {str(row[0]) for row in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if "laya_candidates" not in tables:
                return True
            columns = {str(row[1]) for row in con.execute("PRAGMA table_info(laya_candidates)")}
            if not {"candidate_id", "repository_scope", "task_id", "session_id", "content_hash", "candidate_json"} <= columns:
                return False
            from local_ai_hub.laya_candidates import _candidate_content_hash

            return all(
                row["content_hash"] == _candidate_content_hash(
                    row["repository_scope"], row["task_id"], row["session_id"], row["candidate_json"]
                )
                for row in con.execute(
                    "SELECT repository_scope,task_id,session_id,content_hash,candidate_json FROM laya_candidates"
                )
            )
    except (OSError, sqlite3.Error, TypeError, ValueError):
        return False

def _migrate_laya_candidate_hashes_13_to_14(state: Path) -> None:
    database = state / "agent_state.sqlite"
    if not database.exists():
        if any((state / f"{database.name}{suffix}").exists() for suffix in ("-wal", "-shm")):
            raise RuntimeError("agent state sidecar exists without database during 13->14 migration")
        return
    if not database.is_file() or database.is_symlink():
        raise RuntimeError("agent state path is not a regular database file during 13->14 migration")
    from local_ai_hub.laya_candidates import (
        _candidate_content_hash,
        _captured_candidate_hash,
    )

    with closing(sqlite3.connect(database, timeout=15.0)) as con:
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA busy_timeout=15000")
        tables = {str(row[0]) for row in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if "laya_candidates" not in tables:
            return
        columns = {str(row[1]) for row in con.execute("PRAGMA table_info(laya_candidates)")}
        if not {"candidate_id", "repository_scope", "task_id", "session_id", "content_hash", "candidate_json"} <= columns:
            raise RuntimeError("unsupported laya_candidates schema for state 13->14 migration")
        con.execute("BEGIN IMMEDIATE")
        try:
            rows = con.execute(
                "SELECT candidate_id,repository_scope,task_id,session_id,content_hash,candidate_json "
                "FROM laya_candidates"
            ).fetchall()
            for row in rows:
                content_hash = _candidate_content_hash(
                    row["repository_scope"], row["task_id"], row["session_id"], row["candidate_json"]
                )
                legacy_hash = _captured_candidate_hash(row["candidate_json"])
                if row["content_hash"] == content_hash:
                    continue
                if row["content_hash"] != legacy_hash:
                    raise RuntimeError("unrecognized laya candidate hash during state 13->14 migration")
                updated = con.execute(
                    "UPDATE laya_candidates SET content_hash=? WHERE candidate_id=? AND content_hash=?",
                    (content_hash, row["candidate_id"], row["content_hash"]),
                )
                if updated.rowcount != 1:
                    raise RuntimeError("Laya candidate changed during state 13->14 migration")
            con.commit()
        except Exception:
            con.rollback()
            raise
        if con.execute("PRAGMA quick_check").fetchone()[0] != "ok":
            raise RuntimeError("agent state database failed integrity check after 13->14 migration")
    if not _laya_candidate_hashes_v14(state):
        raise RuntimeError("Laya candidate hash migration failed verification after 13->14 conversion")

def _migrate_task_scopes_11_to_12(state: Path) -> None:
    if not _task_scopes_v12(state, migrate=True):
        raise RuntimeError("task scope migration failed verification after 11->12 conversion")

def _migrate_task_scopes_12_to_13(state: Path) -> None:
    if not _task_scopes_v13(state, migrate=True):
        raise RuntimeError("task scope migration failed verification after 12->13 conversion")

def _resolve_task_scope_checkout(repo_root: str, task_id: str) -> Path:
    try:
        return Path(repo_root).expanduser().resolve(strict=True)
    except FileNotFoundError as exc:
        raise FileNotFoundError(
            exc.errno,
            f"Task checkout unavailable during 11->12 migration for {task_id}. "
            "Restore the original checkout before retrying",
            exc.filename,
            getattr(exc, "winerror", None),
        ) from exc


def _task_scopes_v12(state: Path, *, migrate: bool) -> bool:
    database = state / "agent_state.sqlite"
    if not database.exists():
        return True
    if not database.is_file() or database.is_symlink():
        raise RuntimeError(f"agent state path is not a regular database file: {database}")
    with closing(sqlite3.connect(database if migrate else _read_only_uri(database), uri=not migrate, timeout=15.0)) as con:
        con.execute("PRAGMA busy_timeout=15000")
        tables = {str(row[0]) for row in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if "agent_tasks_projection" not in tables:
            return True
        rows = con.execute("SELECT task_id, checkpoint FROM agent_tasks_projection").fetchall()
        converted: list[tuple[str, str]] = []
        for task_id, raw in rows:
            try:
                checkpoint = json.loads(raw or "{}")
            except (TypeError, ValueError, json.JSONDecodeError) as exc:
                raise RuntimeError(f"task checkpoint is invalid during 11->12 migration: {task_id}") from exc
            if not isinstance(checkpoint, dict):
                raise RuntimeError(f"task checkpoint is invalid during 11->12 migration: {task_id}")
            state_data = checkpoint.get("state_data", {})
            if not isinstance(state_data, dict) or "_agent_task_scope" not in state_data:
                continue
            scope = state_data["_agent_task_scope"]
            if not isinstance(scope, dict):
                raise RuntimeError(f"task scope is invalid during 11->12 migration: {task_id}")
            if scope.get("version") == 2 and set(scope) == {"version", "repo_root"}:
                root = _resolve_task_scope_checkout(scope["repo_root"], task_id)
                if not root.is_dir():
                    raise RuntimeError(f"task checkout is unavailable during 11->12 migration: {task_id}")
                next_scope = {
                    "version": 3,
                    "project_id": project_scope_id(root),
                    "worktree_id": worktree_scope_id(root),
                    "repo_root": str(root),
                }
                state_data["_agent_task_scope"] = next_scope
                converted.append((json.dumps(checkpoint, ensure_ascii=False), str(task_id)))
            elif (
                scope.get("version") == 3
                and set(scope) == {"version", "project_id", "worktree_id", "repo_root"}
            ):
                root = _resolve_task_scope_checkout(scope["repo_root"], task_id)
                if (
                    scope["project_id"] != project_scope_id(root)
                    or scope["worktree_id"] != worktree_scope_id(root)
                ):
                    raise RuntimeError(f"task scope identity mismatch during 11->12 migration: {task_id}")
            elif (
                scope.get("version") == 4
                and set(scope) == {
                    "version", "project_id", "worktree_id", "repo_root", "snapshot_id",
                }
            ):
                # Version 4 is a later scope shape. Accept it unchanged when
                # replaying an earlier composite migration over newer state.
                root = _resolve_task_scope_checkout(scope["repo_root"], task_id)
                if (
                    not root.is_dir()
                    or scope["project_id"] != project_scope_id(root)
                    or scope["worktree_id"] != worktree_scope_id(root)
                    or not isinstance(scope["snapshot_id"], str)
                    or not scope["snapshot_id"]
                ):
                    raise RuntimeError(f"task scope identity mismatch during 11->12 migration: {task_id}")
            else:
                raise RuntimeError(f"unsupported task scope during 11->12 migration: {task_id}")
        if migrate:
            con.execute("BEGIN IMMEDIATE")
            try:
                for checkpoint_json, task_id in converted:
                    changed = con.execute(
                        "UPDATE agent_tasks_projection SET checkpoint=? WHERE task_id=?",
                        (checkpoint_json, task_id),
                    ).rowcount
                    if changed != 1:
                        raise RuntimeError(f"task changed during 11->12 migration: {task_id}")
                con.commit()
            except Exception:
                con.rollback()
                raise
        elif converted:
            return False
        return con.execute("PRAGMA quick_check").fetchone() == ("ok",)

def _task_scopes_v13(state: Path, *, migrate: bool) -> bool:
    database = state / "agent_state.sqlite"
    if migrate:
        from tools.agent_state_migration import migrate_runtime_task_scopes_on_update

        migrate_runtime_task_scopes_on_update(state)
    if not database.is_file():
        return True
    if database.is_symlink():
        return False
    try:
        with closing(sqlite3.connect(_read_only_uri(database), uri=True, timeout=2.0)) as con:
            if con.execute("PRAGMA quick_check").fetchone() != ("ok",):
                return False
            tables = {str(row[0]) for row in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if "agent_tasks_projection" not in tables:
                return True
            columns = {r[1] for r in con.execute("PRAGMA table_info(agent_tasks_projection)")}
            contract_column = "contract" if "contract" in columns else "NULL"
            for raw, contract in con.execute(
                f"SELECT checkpoint, {contract_column} FROM agent_tasks_projection"
            ):
                try:
                    checkpoint = json.loads(raw or "{}")
                except (TypeError, ValueError):
                    return False
                if not isinstance(checkpoint, dict):
                    return False
                state_data = checkpoint.get("state_data", {})
                if not isinstance(state_data, dict):
                    return False
                scope = state_data.get("_agent_task_scope")
                if scope is None:
                    continue
                if not isinstance(scope, dict):
                    return False
                if set(scope) != {"version", "project_id", "worktree_id", "repo_root", "snapshot_id"}:
                    return False
                # AgentTaskCore binds a snapshot only for verified execution.
                # Preserve unbound ordinary tasks without manufacturing a
                # snapshot for them or relaxing verified-task requirements.
                snapshot = scope["snapshot_id"]
                if snapshot is None:
                    try:
                        task_contract = json.loads(contract)
                    except (TypeError, ValueError):
                        return False
                    profile = task_contract.get("slo_profile") if isinstance(task_contract, dict) else None
                    if not isinstance(profile, dict) or "verified_execution" in profile:
                        return False
                elif not isinstance(snapshot, str) or not snapshot:
                    return False
                if scope.get("version") != 4 or any(
                    not isinstance(scope.get(key), str) or not scope[key]
                    for key in ("project_id", "worktree_id", "repo_root")
                ):
                    return False
    except (OSError, sqlite3.Error):
        return False
    return True

def _git_change_ledger_schema_v14(state: Path) -> bool:
    database = state / "git-change-ledger.sqlite"
    if not database.exists():
        return not any((state / f"{database.name}{suffix}").exists() for suffix in ("-wal", "-shm"))
    if not database.is_file() or database.is_symlink():
        return False
    try:
        with closing(sqlite3.connect(_read_only_uri(database), uri=True, timeout=5.0)) as con:
            tables = {str(row[0]) for row in con.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
            )}
            return con.execute("PRAGMA quick_check").fetchone() == ("ok",) and \
                "change_broker_postimages_v1" not in tables
    except sqlite3.DatabaseError:
        return False

def _migrate_change_snapshot_sessions_11_to_12(state: Path) -> None:
    from local_ai_hub.change_snapshot_sessions import (
        DATABASE_NAME, _create_schema_v2, migrate_v1_sessions_for_update, verify_schema_v2,
    )

    database = state / DATABASE_NAME
    if not database.exists():
        _create_schema_v2(database)
    elif not verify_schema_v2(database):
        migrate_v1_sessions_for_update(database)
    if not verify_schema_v2(database):
        raise RuntimeError("Git snapshot session schema failed verification after state 11->12 migration")

def _migrate_change_snapshot_sessions_12_to_13(state: Path) -> None:
    from local_ai_hub.change_snapshot_sessions import DATABASE_NAME, migrate_v2_sessions_for_update, verify_schema_v3

    database = state / DATABASE_NAME
    migrate_v2_sessions_for_update(database)
    if not verify_schema_v3(database):
        raise RuntimeError("Git snapshot session schema failed verification after state 12->13 migration")

def _migrate_change_snapshot_sessions_14_to_15(state: Path) -> None:
    from local_ai_hub.change_snapshot_sessions import (
        DATABASE_NAME, create_schema, migrate_v3_sessions_for_update, verify_schema,
    )

    database = state / DATABASE_NAME
    if not database.exists() and _verify_change_snapshot(state, 3):
        create_schema(database)
    else:
        migrate_v3_sessions_for_update(database)
    if not verify_schema(database):
        raise RuntimeError("Git snapshot session schema failed verification after state 14->15 migration")

def _migrate_git_change_ledger_13_to_14(state: Path) -> None:
    database = state / "git-change-ledger.sqlite"
    if not database.exists():
        if any((state / f"{database.name}{suffix}").exists() for suffix in ("-wal", "-shm")):
            raise RuntimeError("Git change ledger sidecar exists without its database")
        return
    if not database.is_file() or database.is_symlink():
        raise RuntimeError("Git change ledger path is not a regular database file")
    with closing(sqlite3.connect(database, timeout=15.0)) as con:
        con.execute("PRAGMA busy_timeout=15000")
        if con.execute("PRAGMA quick_check").fetchone() != ("ok",):
            raise RuntimeError("Git change ledger database failed integrity check")
        tables = {str(row[0]) for row in con.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
        )}
        if "change_broker_postimages_v1" in tables:
            con.execute("BEGIN IMMEDIATE")
            try:
                con.execute("DROP TABLE change_broker_postimages_v1")
                con.commit()
            except Exception:
                con.rollback()
                raise
        if con.execute("PRAGMA quick_check").fetchone() != ("ok",):
            raise RuntimeError("Git change ledger database failed integrity check after state 13->14 migration")
    if not _git_change_ledger_schema_v14(state):
        raise RuntimeError("Git change ledger schema failed verification after state 13->14 migration")

def _migrate_git_commit_journal_15_to_16(state: Path) -> None:
    from local_ai_hub.change_commit_journal import migrate_commit_journal_for_update, verify_commit_journal_for_update

    database = state / "git-commit-journal.sqlite"
    migrate_commit_journal_for_update(database)
    if not verify_commit_journal_for_update(database):
        raise RuntimeError("Git commit journal schema failed verification after state 15->16 migration")

def _verify_change_snapshot(state: Path, version: int) -> bool:
    from local_ai_hub.change_snapshot_sessions import DATABASE_NAME, verify_schema, verify_schema_v2, verify_schema_v3

    check = {2: verify_schema_v2, 3: verify_schema_v3, 4: verify_schema}[version]
    database = state / DATABASE_NAME
    if version == 3 and not database.exists() and not _is_link(database):
        # Older installations could run without ever creating this optional store.
        return not any(os.path.lexists(f"{database}{suffix}") for suffix in ("-wal", "-shm", "-journal"))
    return check(database)


def _migrate_state_11_to_12(state: Path) -> None:
    _migrate_task_scopes_11_to_12(state)
    _migrate_change_snapshot_sessions_11_to_12(state)
    _migrate_work_order_receipts_11_to_12(state)


def _state_schema_v12(state: Path) -> bool:
    return (_state_schema_v12_vee(state) and _task_scopes_v12(state, migrate=False)
            and _verify_change_snapshot(state, 2))


def _migrate_state_12_to_13(state: Path) -> None:
    _migrate_task_scopes_12_to_13(state)
    _migrate_change_snapshot_sessions_12_to_13(state)
    _migrate_problem_dispositions_12_to_13(state)


def _state_schema_v13(state: Path) -> bool:
    return (_state_schema_v13_vee(state) and _task_scopes_v13(state, migrate=False)
            and _verify_change_snapshot(state, 3))


def _migrate_state_13_to_14(state: Path) -> None:
    _migrate_laya_candidate_hashes_13_to_14(state)
    _migrate_git_change_ledger_13_to_14(state)
    _migrate_preprocess_schema_13_to_14(state)


def _state_schema_v14(state: Path) -> bool:
    return (_state_schema_v14_vee(state) and _task_scopes_v13(state, migrate=False)
            and _verify_change_snapshot(state, 3) and _git_change_ledger_schema_v14(state)
            and _laya_candidate_hashes_v14(state))


def _migrate_state_14_to_15(state: Path) -> None:
    _migrate_change_snapshot_sessions_14_to_15(state)
    _migrate_legacy_durable_paths_14_to_15(state)


def _state_schema_v15(state: Path) -> bool:
    return (_state_schema_v15_vee(state) and _task_scopes_v13(state, migrate=False)
            and _verify_change_snapshot(state, 4) and _git_change_ledger_schema_v14(state)
            and _laya_candidate_hashes_v14(state))


def _migrate_state_15_to_16(state: Path) -> None:
    _migrate_laya_candidate_hashes_15_to_16(state)
    _migrate_git_commit_journal_15_to_16(state)


def _state_schema_v16(state: Path) -> bool:
    from local_ai_hub.change_commit_journal import verify_commit_journal_for_update

    return (_state_schema_v16_vee(state) and _task_scopes_v13(state, migrate=False)
            and _verify_change_snapshot(state, 4) and _git_change_ledger_schema_v14(state)
            and _laya_candidate_hashes_v14(state)
            and verify_commit_journal_for_update(state / "git-commit-journal.sqlite"))


def _migrate_business_search_23_to_24(state: Path) -> None:
    database = _preprocess_migration_database(state)
    if database is None:
        return
    from local_ai_hub.business_search_revision import ensure_business_search_revisions

    with closing(sqlite3.connect(database.resolve().as_uri() + "?mode=rw", uri=True, timeout=15.0)) as con:
        con.executescript("""
            CREATE TABLE IF NOT EXISTS file_refs (
                root TEXT NOT NULL, path TEXT NOT NULL, content_hash TEXT NOT NULL, size INTEGER NOT NULL,
                mtime_ns INTEGER NOT NULL DEFAULT 0, needs_hash INTEGER NOT NULL DEFAULT 0, rag_hash TEXT,
                last_accessed_at REAL NOT NULL DEFAULT 0, generation INTEGER NOT NULL, card_key TEXT,
                updated_at REAL NOT NULL, centrality_score REAL NOT NULL DEFAULT 0.0, PRIMARY KEY(root,path)
            );
            CREATE TABLE IF NOT EXISTS content_cards (
                card_key TEXT PRIMARY KEY, content_hash TEXT NOT NULL, model TEXT NOT NULL,
                analyzer_version TEXT NOT NULL, card_json TEXT NOT NULL, created_at REAL NOT NULL,
                accessed_at REAL NOT NULL, hits INTEGER NOT NULL DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS project_business_logic_pages (
                root TEXT NOT NULL, path TEXT NOT NULL, input_digest TEXT NOT NULL,
                draft_json TEXT NOT NULL, updated_at REAL NOT NULL, PRIMARY KEY(root,path,input_digest)
            );
            CREATE TABLE IF NOT EXISTS project_business_logic_terms (
                root TEXT NOT NULL, term TEXT NOT NULL, path TEXT NOT NULL,
                input_digest TEXT NOT NULL, PRIMARY KEY(root,term,path,input_digest)
            );
        """)
        from local_ai_hub.preprocess import _ensure_file_refs_revision_tracking

        _ensure_file_refs_revision_tracking(con, allow_create=True)
        ensure_business_search_revisions(con, allow_create=True)
        if con.execute("PRAGMA quick_check").fetchone() != ("ok",):
            raise RuntimeError("business search migration failed integrity check")


def _state_schema_v24(state: Path) -> bool:
    try:
        if not _state_schema_v23(state):
            return False
        database = _preprocess_migration_database(state)
        if database is None:
            return True
        from local_ai_hub.business_search_revision import business_search_revisions_valid

        with closing(sqlite3.connect(_read_only_uri(database), uri=True, timeout=15.0)) as con:
            return business_search_revisions_valid(con)
    except (OSError, RuntimeError, sqlite3.Error):
        return False


# These transformations exercise the release/update harness fixture only. Keep them
# separate from the production registry: the fixture database and columns do not
# describe the Hub's version 6 state schema.
def _qa_sql(root: Path, statement: str) -> None:
    with closing(sqlite3.connect(root / "updates-fixture.sqlite3")) as database, database:
        database.execute(statement)


def _qa_note_is(root: Path, expected: str) -> bool:
    with closing(sqlite3.connect(root / "updates-fixture.sqlite3")) as database:
        records = database.execute("SELECT id, label, note FROM records ORDER BY id").fetchall()
    return records == [(42, "preserved", expected)]


QA_FIXTURE_MIGRATIONS: tuple[StateMigration, ...] = (
    StateMigration(6, 7, lambda root: _qa_sql(root, "ALTER TABLE records ADD COLUMN note TEXT DEFAULT 'first'"),
                   lambda root: _qa_note_is(root, "first")),
    StateMigration(7, 8, lambda root: _qa_sql(root, "UPDATE records SET note = 'second'"),
                   lambda root: _qa_note_is(root, "second")),
)


MIGRATIONS: tuple[StateMigration, ...] = (
    StateMigration(6, 7, _migrate_agent_schema_6_to_7, _state_schema_v7),
    StateMigration(7, 8, _migrate_legacy_board_7_to_8, _state_schema_v8),
    StateMigration(8, 9, _migrate_endpoint_stats_8_to_9, _state_schema_v9),
    StateMigration(9, 10, _migrate_laya_telemetry_9_to_10, _state_schema_v10),
    StateMigration(10, 11, _migrate_incident_placeholder_10_to_11, _state_schema_v11),
    StateMigration(11, 12, _migrate_state_11_to_12, _state_schema_v12),
    StateMigration(12, 13, _migrate_state_12_to_13, _state_schema_v13),
    StateMigration(13, 14, _migrate_state_13_to_14, _state_schema_v14),
    StateMigration(14, 15, _migrate_state_14_to_15, _state_schema_v15),
    StateMigration(15, 16, _migrate_state_15_to_16, _state_schema_v16),
    StateMigration(16, 17, _migrate_verified_execution_receipts_16_to_17, _state_schema_v17),
    StateMigration(17, 18, _migrate_vee_contract_state_17_to_18, _state_schema_v18),
    StateMigration(18, 19, _migrate_blackboard_json_18_to_19, _state_schema_v19),
    StateMigration(19, 20, _migrate_preprocess_phase_19_to_20_checked, _state_schema_v20),
    StateMigration(20, 21, _migrate_preprocess_external_status_20_to_21, _state_schema_v21),
    StateMigration(21, 22, _migrate_telemetry_timing_21_to_22, _state_schema_v22),
    StateMigration(22, 23, _migrate_blackboard_scope_22_to_23, _state_schema_v23),
    StateMigration(23, 24, _migrate_business_search_23_to_24, _state_schema_v24),
)


def _is_link(path: Path) -> bool:
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    return stat.S_ISLNK(info.st_mode) or bool(getattr(info, "st_file_attributes", 0) & _REPARSE_POINT)


def _state_entries(root: Path, *, external_models: bool = False):
    """Walk local state only. Approved external model directories are opaque."""
    if _is_link(root):
        raise ValueError(f"state migration path is a symlink or junction: {root}")
    model_link = root / "models"
    model_parent = (model_link.resolve(strict=True).parent
                    if external_models and _is_link(model_link) else None)
    for base, dirs, files in os.walk(root, followlinks=False):
        parent = Path(base)
        for name in (*dirs, *files):
            item = parent / name
            if _is_link(item):
                is_model_store = parent == root and name == "models"
                is_experiment = (parent == root / "experiments" / "embedding-retrieval"
                                 and model_parent is not None)
                if external_models and name in dirs and (is_model_store or is_experiment):
                    target = item.resolve(strict=True)
                    if (target.is_dir() and not target.is_relative_to(root.resolve())
                            and not root.resolve().is_relative_to(target)
                            and (is_model_store or target.is_relative_to(model_parent))):
                        dirs.remove(name)
                        yield item, target
                        continue
                raise ValueError(f"state migration refuses symlink or junction: {item}")
            yield item, None


def _reject_links(root: Path, *, inspect_external_models: bool = False) -> bool:
    opaque = False
    for _, target in _state_entries(root, external_models=inspect_external_models):
        opaque |= target is not None
    return opaque


def _external_model_links(root: Path) -> dict[str, str]:
    return {item.relative_to(root).as_posix(): str(target)
            for item, target in _state_entries(root, external_models=True) if target is not None}


def _external_model_links_digest(links: Mapping[str, str]) -> str:
    payload = json.dumps(links, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _validate_external_model_links(root: Path, links: Any) -> dict[str, Path]:
    """Validate descriptors without walking external model directories."""
    if not isinstance(links, dict):
        raise ValueError("invalid external model link inventory")
    targets: dict[str, Path] = {}
    seen: set[str] = set()
    for relative, value in links.items():
        if not isinstance(relative, str) or not isinstance(value, str):
            raise ValueError("invalid external model link descriptor")
        path = PurePosixPath(relative)
        if (path.as_posix() != relative or path.is_absolute() or "\\" in relative or ":" in relative
                or any(part in (".", "..") for part in path.parts)
                or not (relative == "models" or
                        (len(path.parts) == 3 and path.parts[:2] == ("experiments", "embedding-retrieval")))):
            raise ValueError("invalid external model link path")
        if relative.casefold() in seen:
            raise ValueError("duplicate external model link path")
        seen.add(relative.casefold())
        target = Path(value)
        if target.is_absolute():
            _reject_link_components(target)
        if (not target.is_absolute() or str(target.resolve(strict=True)) != value
                or not target.is_dir() or target.is_relative_to(root.resolve())
                or root.resolve().is_relative_to(target)):
            raise ValueError("invalid external model link target")
        targets[relative] = target
    if targets:
        model = targets.get("models")
        if model is None or any(not target.is_relative_to(model.parent)
                                for target in targets.values()):
            raise ValueError("external model link targets must share the model store parent")
    return targets


def _restore_external_model_links(root: Path, links: Mapping[str, str]) -> None:
    targets = _validate_external_model_links(root, links)
    _reject_links(root)
    for relative, target in targets.items():
        link = root / relative
        if not link.parent.is_dir() or link.exists() or _is_link(link):
            raise ValueError(f"external model link destination is unavailable: {link}")
        if os.name == "nt":
            import _winapi
            _winapi.CreateJunction(str(target), str(link))
        else:
            link.symlink_to(target, target_is_directory=True)
    if _external_model_links(root) != dict(links):
        raise ValueError("restored external model links differ from inventory")


def _reject_link_components(path: Path) -> None:
    absolute = Path(os.path.abspath(os.fspath(path)))
    if any(_is_link(component) for component in (absolute, *absolute.parents)):
        raise ValueError(f"state migration path contains a symlink or junction: {absolute}")



def _sqlite_has_user_rows(path: Path) -> bool:
    uri = _read_only_uri(path)
    try:
        with closing(sqlite3.connect(uri, uri=True, timeout=15.0)) as con:
            con.execute("PRAGMA query_only=ON")
            con.execute("PRAGMA trusted_schema=OFF")
            if con.execute("PRAGMA quick_check").fetchone() != ("ok",):
                raise RuntimeError("Agent State legacy database failed integrity check")
            tables = [row[1] for row in con.execute("PRAGMA table_list")
                      if row[2] in {"table", "virtual"} and not row[1].startswith("sqlite_")]
            return any(
                con.execute('SELECT 1 FROM "' + table.replace('"', '""') + '" LIMIT 1').fetchone()
                for table in tables
            )
    except sqlite3.DatabaseError as exc:
        raise RuntimeError("Agent State legacy database could not be verified") from exc

def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()

def _snapshot_agent_state_database(source_path: Path, snapshot_path: Path) -> str:
    source_uri = _read_only_uri(source_path)
    with closing(sqlite3.connect(source_uri, uri=True, timeout=15.0)) as source:
        with closing(sqlite3.connect(snapshot_path)) as target:
            source.backup(target, pages=256, sleep=0.05)
            if target.execute("PRAGMA quick_check").fetchone() != ("ok",):
                raise RuntimeError("Agent State filename migration backup failed integrity check")
            if target.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
                (_AGENT_STATE_FILENAME_RECEIPT,),
            ).fetchone():
                raise RuntimeError("Agent State source already contains a reserved migration receipt table")
    return _sha256_file(snapshot_path)

def _verified_filename_migration(canonical: Path, legacy: Path) -> bool:
    """Accept only the exact legacy snapshot previously copied by this updater."""
    with tempfile.TemporaryDirectory(prefix=".agent_state.sqlite-verify-", dir=legacy.parent) as temp_dir:
        snapshot = Path(temp_dir) / "legacy.sqlite"
        source_digest = _snapshot_agent_state_database(legacy, snapshot)
    uri = _read_only_uri(canonical)
    try:
        with closing(sqlite3.connect(uri, uri=True, timeout=5.0)) as con:
            con.execute("PRAGMA query_only=ON")
            con.execute("PRAGMA trusted_schema=OFF")
            columns = con.execute(f'PRAGMA table_info("{_AGENT_STATE_FILENAME_RECEIPT}")').fetchall()
            if [row[1] for row in columns] != ["migration_id", "source_sha256"]:
                return False
            row = con.execute(
                f'SELECT source_sha256 FROM "{_AGENT_STATE_FILENAME_RECEIPT}" WHERE migration_id=?',
                (_AGENT_STATE_FILENAME_MIGRATION_ID,),
            ).fetchone()
            return row == (source_digest,)
    except sqlite3.DatabaseError:
        return False

def prepare_canonical_agent_state_database(state_dir: Path | str) -> bool:
    """Copy the retired Agent State filename to the canonical path during update only."""
    state = Path(state_dir)
    _reject_link_components(state)
    canonical = state / "agent_state.sqlite"
    legacy = state / "agent_state.sqlite3"
    sidecars = [legacy.with_name(legacy.name + suffix) for suffix in ("-wal", "-shm", "-journal")]
    if _is_link(canonical) or (canonical.exists() and not canonical.is_file()):
        raise RuntimeError("Agent State canonical database must be a regular file")
    if not legacy.exists():
        if any(path.exists() or _is_link(path) for path in sidecars):
            raise RuntimeError("Agent State legacy sidecar exists without its database")
        return False
    if _is_link(legacy) or not legacy.is_file():
        raise RuntimeError("Agent State legacy database must be a regular file")
    for path in sidecars:
        if _is_link(path):
            raise RuntimeError("Agent State legacy sidecar must not be a link")
    if canonical.exists():
        before = tuple(
            (path.stat().st_size, path.stat().st_mtime_ns, path.stat().st_ino)
            if path.exists() else None
            for path in (legacy, *sidecars)
        )
        has_rows = _sqlite_has_user_rows(legacy)
        after = tuple(
            (path.stat().st_size, path.stat().st_mtime_ns, path.stat().st_ino)
            if path.exists() else None
            for path in (legacy, *sidecars)
        )
        if before != after:
            raise RuntimeError("Agent State legacy database changed during collision check")
        if has_rows:
            verification_before = tuple(
                (path.stat().st_size, path.stat().st_mtime_ns, path.stat().st_ino)
                if path.exists() else None
                for path in (legacy, *sidecars)
            )
            verified = _verified_filename_migration(canonical, legacy)
            verification_after = tuple(
                (path.stat().st_size, path.stat().st_mtime_ns, path.stat().st_ino)
                if path.exists() else None
                for path in (legacy, *sidecars)
            )
            if verification_before != verification_after:
                raise RuntimeError("Agent State legacy database changed during migration receipt check")
            if verified:
                return False
            raise RuntimeError(
                "canonical Agent State database exists beside a non-empty legacy database; "
                "legacy source differs from the verified one-time migration or has no migration receipt; "
                "update refused to prevent silent data loss"
            )
        return False
    if not state.is_dir():
        raise RuntimeError("Agent State migration requires an existing state directory")

    before = tuple(
        (path.stat().st_size, path.stat().st_mtime_ns, path.stat().st_ino)
        if path.exists() else None
        for path in (legacy, *sidecars)
    )
    _check_disk_space(state, legacy.stat().st_size * 2)
    fd, staging_name = tempfile.mkstemp(prefix=".agent_state.sqlite-migration-", dir=state)
    os.close(fd)
    staging = Path(staging_name)
    try:
        source_digest = _snapshot_agent_state_database(legacy, staging)
        with closing(sqlite3.connect(staging)) as target:
            target.execute(AGENT_STATE_FILENAME_RECEIPT_SQL)
            target.execute(
                f'INSERT INTO "{_AGENT_STATE_FILENAME_RECEIPT}" (migration_id, source_sha256) VALUES (?, ?)',
                (_AGENT_STATE_FILENAME_MIGRATION_ID, source_digest),
            )
            target.commit()
            if target.execute("PRAGMA quick_check").fetchone() != ("ok",):
                raise RuntimeError("Agent State filename migration receipt failed integrity check")
        after = tuple(
            (path.stat().st_size, path.stat().st_mtime_ns, path.stat().st_ino)
            if path.exists() else None
            for path in (legacy, *sidecars)
        )
        if before != after or canonical.exists():
            raise RuntimeError("Agent State source changed during filename migration")
        os.replace(staging, canonical)
        return True
    finally:
        staging.unlink(missing_ok=True)


def _archive_legacy_agent_state_database(state: Path) -> bool:
    """Retire only a proven source; the runtime sees one canonical database."""
    legacy = state / "agent_state.sqlite3"
    if not legacy.exists():
        return False
    if not _retained_agent_state_is_verified(state):
        raise RuntimeError("legacy Agent State source has no verified filename migration receipt")
    destination = state / _AGENT_STATE_FILENAME_ARCHIVE
    if destination.exists() or _is_link(destination):
        raise RuntimeError("legacy Agent State archive already exists; preserve both sources for offline recovery")
    for suffix in ("-wal", "-shm", "-journal"):
        if (state / f"agent_state.sqlite3{suffix}").exists():
            raise RuntimeError("legacy Agent State archival requires a checkpointed offline source")
    destination.parent.mkdir(parents=True, exist_ok=True)
    _reject_link_components(destination.parent)
    os.replace(legacy, destination)
    return True

def _is_process_alive(pid: int) -> bool:
    """Preserve migration work whenever process liveness cannot be disproved."""
    if pid <= 0:
        return False
    if sys.platform == "win32":
        try:
            import ctypes
            from ctypes import wintypes

            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
            kernel32.OpenProcess.restype = wintypes.HANDLE
            kernel32.GetExitCodeProcess.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD))
            kernel32.GetExitCodeProcess.restype = wintypes.BOOL
            kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
            kernel32.CloseHandle.restype = wintypes.BOOL
            handle = kernel32.OpenProcess(0x1000, False, pid)
            if handle:
                try:
                    exit_code = wintypes.DWORD()
                    if kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
                        return exit_code.value == 259  # STILL_ACTIVE
                    return True
                finally:
                    kernel32.CloseHandle(handle)
            return ctypes.get_last_error() != 87  # ERROR_INVALID_PARAMETER: no such PID
        except Exception:
            return True
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except OSError:
        return True


def _verify_backup_manifest(backup: Path) -> dict[str, Any]:
    """Verify every backed-up byte before restoration or retention decisions."""
    _reject_links(backup)
    manifest_path = backup / "manifest.json"
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise OSError(f"state backup verification failed: unreadable manifest in {backup}") from exc
    if (not isinstance(manifest, dict) or manifest.get("format") not in (1, 2)
            or manifest.get("kind") != "state_migration_backup"):
        raise OSError(f"state backup verification failed: unsupported manifest in {backup}")
    try:
        links = manifest.get("external_model_links", {})
        _validate_external_model_links(backup, links)
        if manifest.get("format") == 2 and (
            "external_model_links" not in manifest or
            manifest.get("external_model_links_sha256") != _external_model_links_digest(links)
        ):
            raise ValueError("external model link inventory digest differs")
    except (OSError, ValueError, RuntimeError) as exc:
        raise OSError(f"state backup verification failed: invalid external model links in {backup}") from exc
    files = manifest.get("files")
    if not isinstance(files, dict) or not files:
        raise OSError(f"state backup verification failed: empty file inventory in {backup}")
    actual_files = {
        path.relative_to(backup).as_posix()
        for path in backup.rglob("*") if path.is_file() and path != manifest_path
    }
    if set(files) != actual_files:
        raise OSError(f"state backup verification failed: file inventory differs in {backup}")
    for relative, metadata in files.items():
        path = PurePosixPath(relative)
        if (not relative or path.is_absolute() or ".." in path.parts
                or path.as_posix() != relative or "\\" in relative or ":" in relative
                or not isinstance(metadata, dict)):
            raise OSError(f"state backup verification failed: invalid file entry in {backup}")
        size = metadata.get("size_bytes")
        digest = metadata.get("sha256")
        target = backup / relative
        if (type(size) is not int or size < 0 or type(digest) is not str
                or len(digest) != 64 or any(char not in "0123456789abcdef" for char in digest)
                or target.stat().st_size != size or _sha256_file(target) != digest):
            raise OSError(f"state backup verification failed for {relative}: corrupt or missing file")
    return manifest


def _estimate_required_space(source: Path) -> int:
    total = 0
    if source.is_dir():
        for item, target in _state_entries(source, external_models=True):
            if target is None and item.is_file():
                try:
                    total += item.stat().st_size
                except OSError as exc:
                    raise OSError(f"cannot estimate state size for {item}") from exc
    return max(10 * 1024 * 1024, int(total * 2.5))

def _check_disk_space(path: Path, required_bytes: int, *, strict: bool = False) -> None:
    usage = None
    try:
        usage = shutil.disk_usage(path)
    except Exception as exc:
        if strict:
            raise OSError(f"cannot verify available disk space at {path}") from exc
    if usage is not None and usage.free < required_bytes:
        raise OSError(
            f"insufficient disk space at {path}: {usage.free} bytes free, "
            f"{required_bytes} bytes required"
        )


def _is_sqlite_database(path: Path) -> bool:
    if path.suffix in {".sqlite", ".sqlite3", ".db"}:
        return True
    try:
        if path.is_file() and path.stat().st_size >= 16:
            with path.open("rb") as f:
                return f.read(16) == b"SQLite format 3\x00"
    except OSError:
        pass
    return False


def discard_stale_migration_artifacts(
    state_dir: Path | str,
    *,
    retention_count: int = 1,
) -> list[str]:
    """Delete stale staging dirs and verified migration backups exceeding retention.

    Never deletes:
    - The last functional recovery snapshot (keeps at least 1 verified backup).
    - Unverified or unknown directories (spoofed prefix, missing or invalid manifest).
    - Active migration staging directories with running processes.
    - Symlinks or junctions (raises ValueError).
    """
    state = Path(state_dir).absolute()
    _reject_link_components(state)
    if not state.exists():
        return []
    if not state.is_dir():
        raise ValueError(f"state migration cleanup requires an existing directory: {state}")

    _ = read_state_version(state)
    removed: list[str] = []

    # 1. Clean up stale staging directories (.{state.name}.migration-*)
    for candidate in sorted(state.parent.iterdir()):
        if candidate.name.startswith(f".{state.name}.migration-") and candidate.is_dir():
            _reject_links(candidate)
            lock_file = candidate / ".migration_lock.json"
            if lock_file.is_file():
                try:
                    lock_data = json.loads(lock_file.read_text(encoding="utf-8"))
                    pid = lock_data.get("pid")
                    if type(pid) is not int or pid <= 0 or _is_process_alive(pid):
                        # Migration process is actively running, do not touch
                        continue
                    # Process is confirmed dead, lock is stale -> delete
                    shutil.rmtree(candidate, ignore_errors=True)
                    removed.append(str(candidate))
                    continue
                except Exception:
                    pass
            # A name or mtime does not establish ownership. Preserve unknown
            # directories and malformed locks rather than guessing they are ours.

    # 2. Inspect candidate backups ({state.name}.backup-v*)
    verified_backups: list[tuple[int, int, Path]] = []  # (version, timestamp_ns, path)
    for candidate in sorted(state.parent.iterdir()):
        if candidate.name.startswith(f"{state.name}.backup-v") and candidate.is_dir():
            _reject_links(candidate)
            suffix = candidate.name.removeprefix(f"{state.name}.backup-v")
            version_text, separator, timestamp_text = suffix.partition("-")
            if not separator or not version_text.isdigit() or not timestamp_text.isdigit():
                continue
            manifest_file = candidate / "manifest.json"
            if not manifest_file.is_file():
                continue
            try:
                manifest = _verify_backup_manifest(candidate)
                if (manifest.get("source_version") != int(version_text)
                        or manifest.get("timestamp_ns") != int(timestamp_text)):
                    continue
                verified_backups.append((int(version_text), int(timestamp_text), candidate))
            except Exception:
                continue

    # 3. Apply retention policy:
    # Always keep at least 1 functional recovery snapshot
    keep_count = max(1, retention_count)
    verified_backups.sort(key=lambda item: item[1])  # sort by timestamp_ns ascending

    if len(verified_backups) > keep_count:
        to_prune = verified_backups[:-keep_count]
        for _, _, backup_path in to_prune:
            _reject_links(backup_path)
            shutil.rmtree(backup_path, ignore_errors=True)
            removed.append(str(backup_path))

    return removed


def _tree_digest(root: Path, *, exclude_names: set[str] | None = None,
                 external_models: bool = False) -> str:
    digest = hashlib.sha256()
    exclude = (exclude_names or set()) | {STATE_GUARD_NAME}
    entries = sorted(_state_entries(root, external_models=external_models),
                     key=lambda entry: entry[0].relative_to(root).as_posix())
    for item, target in entries:
        if item.name in exclude or item.name.endswith("-shm"):
            continue
        relative = item.relative_to(root).as_posix().encode("utf-8")
        if target is not None:
            digest.update(b"L\0" + relative + b"\0" + str(target).encode("utf-8") + b"\0")
        elif item.is_dir():
            digest.update(b"D\0" + relative + b"\0")
        elif item.is_file():
            digest.update(b"F\0" + relative + b"\0")
            with item.open("rb") as stream:
                for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                    digest.update(chunk)
            digest.update(b"\0")
        else:
            raise ValueError(f"unsupported state entry: {item}")
    return digest.hexdigest()

def _offline_sqlite_sidecars(root: Path) -> dict[Path, tuple[Path, ...]]:
    """Validate SQLite WAL sidecars without following links or changing live files."""
    groups: dict[Path, list[Path]] = {}
    if not root.is_dir():
        return {}
    for item, target in _state_entries(root, external_models=True):
        if target is not None or not item.name.endswith(("-wal", "-shm", "-journal")):
            continue
        relative = item.relative_to(root)
        if item.name.endswith("-journal") or not stat.S_ISREG(item.lstat().st_mode):
            raise OSError(f"unsupported SQLite sidecar: {relative}")
        database = item.with_name(item.name[:-4])
        _reject_link_components(database)
        if not database.is_file() or not stat.S_ISREG(database.lstat().st_mode):
            raise OSError(f"orphan SQLite sidecar: {relative}")
        with database.open("rb") as stream:
            header = stream.read(20)
        if header[:16] != b"SQLite format 3\x00" or header[18:20] != b"\x02\x02":
            raise OSError(f"sidecar requires a WAL-mode SQLite database: {relative}")
        size = item.stat().st_size
        if item.name.endswith("-shm"):
            if size < 32768 or size % 32768:
                raise OSError(f"invalid SQLite shared-memory sidecar: {relative}")
        elif size:
            with item.open("rb") as stream:
                wal_header = stream.read(32)
            page_size = int.from_bytes(wal_header[8:12], "big")
            if (len(wal_header) != 32 or wal_header[:4] not in (b"\x37\x7f\x06\x82", b"\x37\x7f\x06\x83")
                    or page_size < 512 or page_size > 65536 or page_size & (page_size - 1)
                    or (size - 32) % (page_size + 24)):
                raise OSError(f"invalid SQLite WAL sidecar: {relative}")
        groups.setdefault(database.relative_to(root), []).append(relative)
    for database, sidecars in groups.items():
        wal = root / (str(database) + "-wal")
        shm = root / (str(database) + "-shm")
        if wal.exists() and not shm.exists():
            raise OSError(f"SQLite WAL has no shared-memory sidecar: {database}")
    return {database: tuple(sorted(sidecars)) for database, sidecars in groups.items()}


def _require_idle_sqlite_sidecars(root: Path) -> dict[Path, tuple[Path, ...]]:
    """Probe the standard SQLite WAL writer/checkpoint/recovery locks in a separate process.

    POSIX file locks are process-wide. A separate process avoids releasing locks
    belonging to any SQLite connections in the installer process when closing a
    probe descriptor. The probe never writes, truncates or deletes a sidecar.
    """
    groups = _offline_sqlite_sidecars(root)
    shared = [str(root / path) for paths in groups.values() for path in paths if path.name.endswith("-shm")]
    if not shared:
        return groups
    probe = """
import os, sys, json
for path in json.load(sys.stdin):
    with open(path, "r+b", buffering=0) as stream:
        stream.seek(120)
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 3)
            stream.seek(120)
            msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 3)
        else:
            import fcntl
            fcntl.lockf(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB, 3, 120)
            fcntl.lockf(stream.fileno(), fcntl.LOCK_UN, 3, 120)
"""
    try:
        result = subprocess.run(
            [sys.executable, "-I", "-B", "-c", probe], input=json.dumps(shared),
            capture_output=True, text=True, timeout=15, check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise OSError("could not verify SQLite WAL writer locks") from exc
    if result.returncode:
        raise OSError("SQLite WAL writer/checkpoint lock is active or could not be verified; stop all state writers")
    return groups


def _backup_sqlite_file(source: Path, destination: Path) -> None:
    def check_progress(status: int, remaining: int, total: int) -> None:
        # sqlite3_backup_step otherwise retries BUSY/LOCKED indefinitely.
        if status in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
            raise OSError(f"SQLite backup locked: {source}; stop all state writers before retrying")

    # A rollback-mode database must honor exclusive locks even before the
    # first journal write. For checkpointed WAL, avoid creating new sidecars.
    with source.open("rb") as stream:
        wal_mode = stream.read(20)[18:20] == b"\x02\x02"
    uri = _read_only_uri(source) if wal_mode else source.resolve().as_uri() + "?mode=ro"
    try:
        with closing(sqlite3.connect(uri, uri=True, timeout=1.0)) as src_con, \
             closing(sqlite3.connect(destination)) as dst_con:
            src_con.backup(dst_con, progress=check_progress)
            row = dst_con.execute("PRAGMA quick_check").fetchone()
            if row != ("ok",):
                raise OSError(f"SQLite backup failed quick check: {source} ({row})")
    except sqlite3.Error as exc:
        raise OSError(f"SQLite backup failed: {source} ({exc})") from exc


def _validate_backup_parent(source: Path, backup_parent: Path) -> Path:
    """Require an existing absolute, unlinked directory outside the live state."""
    parent = Path(backup_parent)
    if not parent.is_absolute() or ".." in parent.parts:
        raise OSError("state backup parent must be an absolute path without '..'")
    _reject_link_components(parent)
    if not parent.is_dir():
        raise OSError("state backup parent must be an existing directory")
    resolved = parent.resolve(strict=True)
    state = source.resolve()
    if resolved == state or state in resolved.parents:
        raise OSError("state backup parent must be outside the live state directory")
    return resolved


def _make_backup(source: Path, version: int, *, backup_parent: Path | None = None) -> Path:
    _reject_link_components(source)
    links = _external_model_links(source)
    _validate_external_model_links(source, links)
    sidecars = _require_idle_sqlite_sidecars(source)
    sidecar_paths = {path for paths in sidecars.values() for path in paths}
    if (source / "manifest.json").exists():
        raise OSError("state root contains reserved backup manifest.json; original state is unchanged")
    parent = source.parent if backup_parent is None else _validate_backup_parent(source, backup_parent)
    _check_disk_space(parent, _estimate_required_space(source), **({"strict": True} if backup_parent is not None else {}))
    source_digest = _tree_digest(source, external_models=True)

    timestamp_ns = time.time_ns()
    backup = parent / f"{source.name}.backup-v{version}-{timestamp_ns}"
    backup.mkdir(parents=False, exist_ok=False)

    try:
        # Copy only entries enumerated by the no-follow state walker.
        for src_file, target in _state_entries(source, external_models=True):
            if target is not None:
                continue
            dst_file = backup / src_file.relative_to(source)
            if src_file.is_dir():
                dst_file.mkdir(parents=True, exist_ok=True)
                continue
            fn = src_file.name
            if fn == STATE_GUARD_NAME or src_file.relative_to(source) in sidecar_paths:
                continue
            if ".corrupt-" in fn.casefold():
                shutil.copy2(src_file, dst_file)
                continue
            if _is_sqlite_database(src_file):
                _backup_sqlite_file(src_file, dst_file)
            else:
                shutil.copy2(src_file, dst_file)

        if _tree_digest(source, external_models=True) != source_digest:
            raise OSError("state changed while creating backup; stop all state writers before retrying")

        # Record verified file manifest
        manifest_files: dict[str, dict[str, Any]] = {}
        for item in sorted(backup.rglob("*"), key=lambda p: p.relative_to(backup).as_posix()):
            if item.is_file():
                rel = item.relative_to(backup).as_posix()
                hasher = hashlib.sha256()
                with item.open("rb") as f:
                    for chunk in iter(lambda: f.read(1024 * 1024), b""):
                        hasher.update(chunk)
                manifest_files[rel] = {
                    "sha256": hasher.hexdigest(),
                    "size_bytes": item.stat().st_size,
                }

        import datetime as dt
        manifest = {
            "format": 2,
            "kind": "state_migration_backup",
            "source_version": version,
            "timestamp_ns": timestamp_ns,
            "created_at_iso": dt.datetime.now(dt.timezone.utc).isoformat(),
            "files": manifest_files,
            "external_model_links": links,
            "external_model_links_sha256": _external_model_links_digest(links),
        }
        (backup / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
        _verify_backup_manifest(backup)
        return backup
    except Exception:
        shutil.rmtree(backup, ignore_errors=True)
        raise


def _apply_chain(
    state_dir: Path,
    migrations: tuple[StateMigration, ...],
    current: int,
    *,
    lease: StateDirectoryLease | None = None,
    backup_parent: Path | None = None,
) -> tuple[Path, list[str]]:
    def apply(stage_work: Path) -> None:
        prepare_canonical_agent_state_database(stage_work)
        _archive_legacy_agent_state_database(stage_work)
        step_version = current
        for migration in migrations:
            if migration.source_version != step_version or migration.target_version != step_version + 1:
                raise ValueError("state migrations must be consecutive N-to-N+1 steps")
            migration.migrate(stage_work)
            if migration.verify(stage_work) is not True:
                raise ValueError(f"state migration verification failed for {step_version}->{step_version + 1}")
            write_state_version(stage_work, version=step_version + 1, migrated_from=step_version)
            _reject_links(stage_work)
            if migration.verify(stage_work) is not True:
                raise ValueError(f"state migration post-marker verification failed for {step_version}->{step_version + 1}")
            step_version += 1

    backup, warnings, _ = _apply_staged_state_change(
        state_dir, current, apply, lease=lease, backup_parent=backup_parent,
    )
    return backup, warnings


def _copy_offline_state_for_external_stage(
    state: Path, destination: Path, *, backup: Path, lease: StateDirectoryLease, expected_digest: str,
) -> None:
    """Copy stopped state independently, using verified SQLite snapshots for WAL databases."""
    from tools.state_file_transaction import state_inventory_digest

    lease.require_active(state)
    sidecars = _require_idle_sqlite_sidecars(state)
    sidecar_paths = {path for paths in sidecars.values() for path in paths}
    manifest = _verify_backup_manifest(backup)
    if state_inventory_digest(state) != expected_digest:
        raise OSError("live state changed before external staging")
    destination.mkdir()
    for item, target in _state_entries(state, external_models=True):
        relative = item.relative_to(state)
        if target is not None or item.name == STATE_GUARD_NAME or relative in sidecar_paths:
            continue
        output = destination / relative
        if item.is_dir():
            output.mkdir(parents=True, exist_ok=True)
        elif item.is_file():
            source_path = item
            expected_hash: str | None = None
            if relative in sidecars:
                # The verified SQLite backup includes committed WAL frames.
                # Never copy a live DB file without its WAL or copy sidecars.
                metadata = manifest["files"].get(relative.as_posix())
                if metadata is None:
                    raise OSError(f"verified SQLite snapshot missing: {relative}")
                source_path = backup / relative
                _reject_link_components(source_path)
                expected_hash = metadata["sha256"]
            output.parent.mkdir(parents=True, exist_ok=True)
            with source_path.open("rb") as source, output.open("xb") as target_file:
                shutil.copyfileobj(source, target_file, 1024 * 1024)
                target_file.flush()
                os.fsync(target_file.fileno())
            shutil.copystat(source_path, output, follow_symlinks=False)
            if _sha256_file(output) != (expected_hash or _sha256_file(item)):
                raise OSError(f"external state stage verification failed: {relative}")
        else:
            raise OSError(f"unsupported state entry: {relative}")
    lease.require_active(state)
    if state_inventory_digest(state) != expected_digest:
        raise OSError("live state changed during external staging")


def _apply_staged_state_change(
    state_dir: Path, current: int, apply: Callable[[Path], Any], *,
    lease: StateDirectoryLease | None = None,
    backup_parent: Path | None = None,
) -> tuple[Path, list[str], Any]:
    """Keep all offline conversion writes behind a verified original backup."""
    # A safe replay can start one step before the stored marker. The backup
    # describes the actual original marker, not the step about to be retried.
    source_digest = _tree_digest(state_dir, external_models=True)
    external_stage = (
        backup_parent is not None
        and backup_parent.stat().st_dev != state_dir.parent.stat().st_dev
    )
    live_digest: str | None = None
    if external_stage:
        if lease is None:
            raise ValueError("alternate-volume staging requires an active state lease")
        from tools.state_file_transaction import state_inventory_digest
        lease.require_active(state_dir)
        live_digest = state_inventory_digest(state_dir)
    elif backup_parent is not None:
        _check_disk_space(state_dir.parent, _estimate_required_space(state_dir), strict=True)
    backup = _make_backup(
        state_dir, read_state_version(state_dir) or current,
        **({"backup_parent": backup_parent} if backup_parent is not None else {}),
    )
    stage: Path | None = None
    atomic_stage: Path | None = None
    retain_stage = False
    state_published = False

    def restore_published_on_interrupt(interruption: KeyboardInterrupt) -> None:
        nonlocal retain_stage, state_published
        if not state_published:
            return
        # Cleanup may already have removed part or all of the old swap.
        # Restore from the verified copy before the caller rolls back code.
        try:
            restore_state_backup(state_dir, backup, lease=lease)
            state_published = False
        except (Exception, KeyboardInterrupt) as restore_error:
            retain_stage = True
            cause = RuntimeError(
                f"state migration was interrupted after publication and original could not be restored; "
                f"verified backup at {backup}, staging at {stage}: "
                f"{str(restore_error) or type(restore_error).__name__}"
            )
            failure = StateMigrationError(backup, cause)
            failure.original_state_restored = False
            raise failure from interruption

    try:
        stage_parent = backup.parent if external_stage else state_dir.parent
        stage = Path(tempfile.mkdtemp(prefix=f".{state_dir.name}.migration-", dir=stage_parent))
        (stage / ".migration_lock.json").write_text(
            json.dumps({"pid": os.getpid(), "timestamp_ns": time.time_ns(), "state": str(state_dir)}),
            encoding="utf-8",
        )
        stage_work = stage / "work"
        if external_stage:
            if lease is None or live_digest is None:
                raise ValueError("alternate-volume staging requires an active state lease")
            _check_disk_space(stage_parent, _estimate_required_space(state_dir), strict=True)
            manifest = _verify_backup_manifest(backup)
            _copy_offline_state_for_external_stage(
                state_dir, stage_work, backup=backup, lease=lease, expected_digest=live_digest,
            )
        else:
            shutil.copytree(backup, stage_work, symlinks=False)
            manifest = _verify_backup_manifest(stage_work)
            (stage_work / "manifest.json").unlink(missing_ok=True)
        result = apply(stage_work)
        if external_stage:
            from tools.state_file_transaction import build_linked_state_stage
            atomic_stage = Path(tempfile.mkdtemp(prefix=f".{state_dir.name}.migration-", dir=state_dir.parent))
            (atomic_stage / ".migration_lock.json").write_text(
                json.dumps({"pid": os.getpid(), "timestamp_ns": time.time_ns(), "state": str(state_dir)}),
                encoding="utf-8",
            )
            atomic_work = atomic_stage / "work"
            build_linked_state_stage(
                state_dir, stage_work, atomic_work, backup, lease=lease, expected_live_digest=live_digest,
            )
            stage_work = atomic_work

        _require_idle_sqlite_sidecars(state_dir)
        if _tree_digest(state_dir, external_models=True) != source_digest:
            raise OSError(
                f"state changed after verified backup {backup}; "
                "refusing to replace the original state"
            )
        with state_activation_lock(state_dir):
            with _state_directory_lease_suspended_for_swap(state_dir, lease):
                swap = state_dir.with_name(f".{state_dir.name}.pre-migration-{time.time_ns()}")
                try:
                    os.replace(state_dir, swap)
                    _require_idle_sqlite_sidecars(swap)
                    # Close the final-check-to-rename race before installing the new
                    # tree. Installer ownership must still keep all writers stopped.
                    if _tree_digest(swap, external_models=True) != source_digest:
                        raise OSError("state changed during activation; retaining the newer original state")
                    os.replace(stage_work, state_dir)
                    state_published = True
                    if os.name == "nt":
                        from tools.windows_state_acl import restore_tree as restore_windows_state_acl

                        # The original remains at swap until ACL verification succeeds.
                        # Any failure follows the rollback path below.
                        restore_windows_state_acl(swap, state_dir)
                    # ACL verification must see a link-free destination. Recreate
                    # opaque junctions only after it has finished.
                    _restore_external_model_links(state_dir, manifest.get("external_model_links", {}))
                except (Exception, KeyboardInterrupt) as install_error:
                    try:
                        if swap.exists():
                            # Ctrl-C can arrive just after either rename succeeds.
                            # Preserve a published candidate before restoring the old
                            # tree; never replace an unexpected occupied destination.
                            if state_dir.exists():
                                if stage_work.exists():
                                    raise OSError(f"state destination unexpectedly reappeared: {state_dir}")
                                os.replace(state_dir, stage_work)
                            os.replace(swap, state_dir)
                            state_published = False
                        elif not state_dir.exists():
                            raise OSError(f"original state swap is missing: {swap}")
                    except (Exception, KeyboardInterrupt) as restore_error:
                        retain_stage = True
                        raise RuntimeError(
                            f"staged state install failed and original could not be restored; "
                            f"original is at {swap}, verified backup at {backup}, staging at {stage}: "
                            f"{str(restore_error) or type(restore_error).__name__}"
                        ) from install_error
                    raise
        cleanup_warnings: list[str] = []
        try:
            shutil.rmtree(swap)
        except OSError as exc:
            cleanup_warnings.append(f"old-state swap retained at {swap}: {exc}")
        return backup, cleanup_warnings, result
    except KeyboardInterrupt as exc:
        restore_published_on_interrupt(exc)
        raise
    except Exception as exc:
        failure = StateMigrationError(backup, exc)
        failure.original_state_restored = not retain_stage and not state_published
        if not failure.original_state_restored:
            retain_stage = True
        raise failure from exc
    finally:
        if not retain_stage:
            try:
                for temporary_stage in (atomic_stage, stage):
                    if temporary_stage is not None and temporary_stage.exists():
                        # Unlink only. Never chmod or truncate files shared with live state.
                        shutil.rmtree(temporary_stage, ignore_errors=True)
            except KeyboardInterrupt as exc:
                restore_published_on_interrupt(exc)
                raise




def _apply_chain_in_place(
    state_dir: Path,
    migrations: tuple[StateMigration, ...],
    current: int,
) -> list[str]:
    """Apply an explicitly unbacked operator migration without copying the state tree."""
    for migration in migrations:
        if migration.source_version != current or migration.target_version != current + 1:
            raise ValueError("state migrations must be consecutive N-to-N+1 steps")
        migration.migrate(state_dir)
        if migration.verify(state_dir) is not True:
            raise ValueError(f"state migration verification failed for {current}->{current + 1}")
        write_state_version(state_dir, version=current + 1, migrated_from=current)
        _reject_links(state_dir)
        if migration.verify(state_dir) is not True:
            raise ValueError(f"state migration post-marker verification failed for {current}->{current + 1}")
        current += 1
    return []

def _reject_interrupted_state_activation(root: Path) -> None:
    # A crash between the two directory renames can leave the original in a
    # sibling swap. A lease may already have recreated an empty root.
    root = root.absolute()
    if read_state_version(root) is not None or not root.parent.is_dir():
        return
    prefixes = (f".{root.name}.pre-migration-", f".{root.name}.failed-update-")
    swaps = sorted(str(path) for path in root.parent.iterdir() if path.name.startswith(prefixes))
    if swaps:
        raise RuntimeError(
            "Interrupted state activation detected; refusing initialization or migration. "
            f"Preserve the original swap and use offline recovery: {swaps[:8]}. "
            "See docs/INSTALLER_RECOVERY.md."
        )


def inspect_state_migration_path(
    state_dir: Path | str,
    *,
    migrations: tuple[StateMigration, ...] = MIGRATIONS,
    target_version: int = CURRENT_STATE_VERSION,
) -> dict[str, object]:
    """Validate state and the full migration chain without changing state."""
    if type(target_version) is not int or target_version < 1:
        raise ValueError("target_version must be a positive integer")
    root = Path(state_dir)
    _reject_link_components(root)
    _reject_interrupted_state_activation(root)
    if not root.exists():
        return {"status": "initialize", "version": target_version, "backups": []}
    current = read_state_version(root)
    opaque_models = _reject_links(root, inspect_external_models=current == target_version)
    if not root.is_dir():
        raise RuntimeError(f"state path is not a directory; state unchanged: {root}")
    if current is None:
        if (root / "state_version.json").exists():
            raise RuntimeError("state version marker is corrupt; state is unchanged. See docs/INSTALLER_RECOVERY.md.")
        unexpected = sorted(item.name for item in root.iterdir() if item.name not in BOOTSTRAP_STATE_ENTRIES)
        if unexpected:
            if not _is_supported_unversioned_v5_state(root):
                raise RuntimeError(
                    f"unversioned state contains unsupported data {unexpected}; state is unchanged. "
                    "See docs/INSTALLER_RECOVERY.md."
                )
            current = 6
        else:
            return {"status": "initialize", "version": target_version, "backups": []}
    _reject_retired_memory_tenant_state(root)
    if current > target_version:
        raise RuntimeError(f"state version {current} is newer than supported version {target_version}; state unchanged")
    by_source: dict[int, StateMigration] = {}
    for migration in migrations:
        if migration.source_version in by_source or migration.target_version != migration.source_version + 1:
            raise ValueError("migration registry has duplicate or non-consecutive versions")
        by_source[migration.source_version] = migration
    # A competing release may have written the version marker after applying
    # only one branch's subset of a shared migration. Verify the composed
    # schema at that marker. Replay requires the immediately preceding composed
    # schema, which already includes its predecessors' surviving invariants.
    # Older exact schemas need not accept later versions of the same database.
    replay_from = current
    if by_source and current > min(by_source) and current - 1 in by_source:
        prior_step = by_source[current - 1]
        if prior_step.verify(root) is not True:
            previous_version = current - 1
            previous_step = by_source.get(previous_version - 1)
            if previous_version > min(by_source) and (
                previous_step is None or previous_step.verify(root) is not True
            ):
                raise RuntimeError(
                    f"state marker {current} fails its composed verifier, and an earlier "
                    f"state schema v{previous_version} also fails; refusing automatic replay "
                    "because newer data may not be accepted by that older migration. "
                    "State is unchanged. See docs/INSTALLER_RECOVERY.md."
                )
            replay_from = current - 1
    if current == target_version and replay_from == current:
        remaining = sorted(name for name in _LEGACY_DURABLE_PATHS if (root / name).exists())
        if remaining:
            raise RuntimeError(
                f"state version {current} still contains unmigrated durable databases {remaining}; "
                "run the supported offline update migration or follow docs/INSTALLER_RECOVERY.md"
            )
        # Read-only inspection may accept verified opaque external model links.
        # The current backup format cannot represent them without traversal or
        # omission. Preserve that distinction for an installing caller.
        return {"status": "current", "version": current, "backups": [],
                **({"opaque_external_model_links": True} if opaque_models else {})}
    if opaque_models:
        raise ValueError("state migration refuses external models junction; state unchanged")
    missing = [version for version in range(replay_from, target_version) if version not in by_source]
    if missing:
        version = missing[0]
        raise RuntimeError(
            f"no verified state migration registered for {version}->{version + 1}; "
            "state is unchanged. See docs/INSTALLER_RECOVERY.md."
        )
    return {
        "status": "migratable", "version": current, "backups": [],
        "migration_count": target_version - replay_from,
        **({"replay_from_version": replay_from} if replay_from < current else {}),
    }


def require_state_backup_compatible_plan(
    state_dir: Path | str, plan: dict[str, object], *, state_owner_status: str | None = None,
) -> None:
    """Refuse known backup-incompatible state before an update stops its service.

    The caller must reuse the read-only migration plan for this exact state root.
    External model directories are recorded as opaque link descriptors.
    Revalidate their current locations before stopping the service. Backup
    verification and lease checks remain mandatory during migration.
    """
    if plan.get("opaque_external_model_links") is True:
        try:
            root = Path(state_dir)
            _reject_link_components(root)
            links = _external_model_links(root)
            if not links:
                raise ValueError("external model links changed since inspection")
            _validate_external_model_links(root, links)
        except (OSError, ValueError, RuntimeError) as exc:
            raise StateMigrationPreflightError(
                "state_backup_opaque_links_invalid",
                "External model links cannot be safely preserved; state is unchanged.",
                state_owner_status=state_owner_status,
            ) from exc
        raise StateMigrationPreflightError(
            "state_backup_opaque_links_unsupported",
            "External model links cannot be represented in a verified state backup; state is unchanged.",
            state_owner_status=state_owner_status,
        )
    if (Path(state_dir) / "manifest.json").exists():
        raise StateMigrationPreflightError(
            "state_backup_reserved_manifest_present",
            "State root contains reserved backup manifest.json; state is unchanged.",
            state_owner_status=state_owner_status,
        )


def run_state_migrations(
    state_dir: Path | str,
    *,
    migrations: tuple[StateMigration, ...] = MIGRATIONS,
    target_version: int = CURRENT_STATE_VERSION,
    backup_current: bool = False,
    create_backup: bool = True,
    before_migrate: Callable[[Path], None] | None = None,
    lease: StateDirectoryLease | None = None,
    backup_parent: Path | None = None,
) -> dict[str, object]:
    root = Path(state_dir)
    _validate_state_directory_lease(root, lease)
    _reject_link_components(root)
    _reject_interrupted_state_activation(root)
    # Filename normalization and project cutover are conversion steps too.
    # Run them inside the same protected staging transaction as schema changes.
    # In particular, a failed preflight must not leave a new canonical database
    # in an otherwise untouched installation.
    needs_preparation = (root / "agent_state.sqlite3").exists() or before_migrate is not None
    if create_backup and needs_preparation and root.is_dir():
        unexpected = [item for item in root.iterdir() if item.name not in BOOTSTRAP_STATE_ENTRIES]
        if unexpected or read_state_version(root) is not None:
            def apply(stage: Path) -> dict[str, object]:
                return run_state_migrations(
                    stage, migrations=migrations, target_version=target_version,
                    create_backup=False, before_migrate=before_migrate,
                )

            backup, warnings, result = _apply_staged_state_change(
                root, read_state_version(root) or 6, apply, lease=lease, backup_parent=backup_parent,
            )
            return {**result, "backups": [str(backup)], "warnings": warnings}
    filename_migrated = prepare_canonical_agent_state_database(root)
    filename_archived = _archive_legacy_agent_state_database(root)
    filename_status = (
        "legacy_filename_copied_to_canonical" if filename_migrated else
        "canonical_preferred_legacy_archived" if filename_archived
        else None
    )
    if before_migrate is not None:
        root.mkdir(parents=True, exist_ok=True)
        before_migrate(root)
    plan = inspect_state_migration_path(root, migrations=migrations, target_version=target_version)
    if plan["status"] == "initialize":
        result = ensure_state_version(root, target_version)
        return {
            **result, "backups": [],
            **({"database_filename_migration": filename_status} if filename_status else {}),
        }
    current = int(plan.get("replay_from_version", plan["version"]))
    if plan["status"] == "current":
        backups = [str(_make_backup(
            root, current, **({"backup_parent": backup_parent} if backup_parent is not None else {}),
        ))] if backup_current and create_backup else []
        return {
            "status": "current", "version": current, "backups": backups,
            **({"database_filename_migration": filename_status} if filename_status else {}),
        }
    by_source: dict[int, StateMigration] = {}
    for migration in migrations:
        by_source[migration.source_version] = migration
    steps = tuple(by_source[version] for version in range(current, target_version))
    if create_backup:
        backup, cleanup_warnings = _apply_chain(
            root, steps, current, lease=lease, backup_parent=backup_parent,
        )
        backups = [str(backup)]
    else:
        if "replay_from_version" in plan:
            raise RuntimeError(
                "state marker does not verify its composed schema; safe replay requires a verified backup, "
                "so state is unchanged"
            )
        cleanup_warnings = _apply_chain_in_place(root, steps, current)
        backups = []
    return {
        "status": "migrated",
        "version": target_version,
        "backups": backups,
        "warnings": cleanup_warnings,
        **({"database_filename_migration": filename_status} if filename_status else {}),
    }

def _validate_state_directory_lease(
    state_dir: Path, lease: StateDirectoryLease | None,
) -> None:
    if lease is None:
        return
    if not isinstance(lease, StateDirectoryLease):
        raise TypeError("lease must be a StateDirectoryLease")
    lease.require_active(state_dir)


@contextmanager
def _state_directory_lease_suspended_for_swap(
    state_dir: Path, lease: StateDirectoryLease | None,
):
    """Suspend the state lease only while an activation-locked directory is replaced."""
    _validate_state_directory_lease(state_dir, lease)
    if lease is None:
        yield
        return

    lease.__exit__(None, None, None)
    try:
        yield
    finally:
        if not state_dir.is_dir() or state_dir.is_symlink():
            raise OSError(f"state directory was not restored; refusing to recreate it: {state_dir}")
        try:
            lease.__enter__()
            lease.require_active(state_dir)
        except BaseException:
            if lease.active:
                lease.__exit__(None, None, None)
            raise


@contextmanager
def _unlink_only_temporary_directory(*, prefix: str, dir: Path):
    """Clean up without chmod, which could affect a hard-linked live file."""
    temporary = Path(tempfile.mkdtemp(prefix=prefix, dir=dir))
    try:
        yield str(temporary)
    finally:
        shutil.rmtree(temporary, ignore_errors=True)


def restore_state_backup(
    state_dir: Path, backup: Path, *, lease: StateDirectoryLease | None = None, require_empty_target: bool = False,
) -> Path | None:
    """Restore a copy of the verified backup, retaining failed candidate state."""
    _reject_link_components(state_dir)
    _reject_link_components(backup)
    manifest = _verify_backup_manifest(backup)
    _validate_state_directory_lease(state_dir, lease)
    if require_empty_target and lease is None:
        raise ValueError("empty-target recovery requires an active state lease")

    external_restore = (
        state_dir.is_dir() and not require_empty_target
        and backup.stat().st_dev != state_dir.parent.stat().st_dev
    )
    failed_snapshot: Path | None = None
    live_digest: str | None = None
    if external_restore:
        if lease is None:
            raise ValueError("alternate-volume restoration requires an active state lease")
        from tools.state_file_transaction import state_inventory_digest
        lease.require_active(state_dir)
        live_digest = state_inventory_digest(state_dir)
        # Preserve the failed candidate independently before sharing any inodes
        # with the restored tree. Never discard the only copy of a candidate.
        failed_snapshot = _make_backup(
            state_dir, read_state_version(state_dir) or 0, backup_parent=backup.parent,
        )
        if state_inventory_digest(state_dir) != live_digest:
            raise OSError(f"live state changed while preserving failed candidate at {failed_snapshot}")

    temporary_directory = _unlink_only_temporary_directory if external_restore else tempfile.TemporaryDirectory
    with temporary_directory(prefix=f".{state_dir.name}.restore-", dir=state_dir.parent) as temporary:
        restored = Path(temporary) / "state"
        if external_restore:
            from tools.state_file_transaction import build_linked_state_stage
            build_linked_state_stage(
                state_dir, backup, restored, backup, lease=lease,
                expected_live_digest=live_digest, restore_from_backup=True,
            )
        else:
            shutil.copytree(backup, restored, symlinks=False)
            _verify_backup_manifest(restored)
            (restored / STATE_GUARD_NAME).unlink(missing_ok=True)
            (restored / "manifest.json").unlink(missing_ok=True)
        if _tree_digest(backup, exclude_names={"manifest.json"}) != _tree_digest(restored, exclude_names={"manifest.json"}):
            raise OSError(f"state restore staging failed verification: {backup}")
        if not external_restore:
            _restore_external_model_links(restored, manifest.get("external_model_links", {}))
        candidate_identity = restored.stat()
        with state_activation_lock(state_dir):
            if require_empty_target:
                _validate_state_directory_lease(state_dir, lease)
                if any(item.name != STATE_GUARD_NAME for item in state_dir.iterdir()):
                    raise OSError("recovery target contains state; refusing to replace it")
            with _state_directory_lease_suspended_for_swap(state_dir, lease):
                original_identity = state_dir.stat() if state_dir.exists() else None
                failed = (state_dir.with_name(f".{state_dir.name}.failed-update-{time.time_ns()}")
                          if original_identity is not None else None)
                try:
                    if failed is not None:
                        if failed.exists() or _is_link(failed):
                            raise OSError(f"state recovery destination already exists: {failed}")
                        os.replace(state_dir, failed)
                        if external_restore:
                            from tools.state_file_transaction import state_inventory_digest
                            if state_inventory_digest(failed) != live_digest:
                                raise OSError("live state changed during restoration; retaining the candidate")
                    os.replace(restored, state_dir)
                    if external_restore:
                        # Restore existing ACLs before exposing model junctions.
                        # Linked files already have the original ACL and need no change.
                        if os.name == "nt":
                            from tools.windows_state_acl import restore_tree as restore_windows_state_acl
                            restore_windows_state_acl(failed, state_dir)
                        _restore_external_model_links(state_dir, manifest.get("external_model_links", {}))
                except (Exception, KeyboardInterrupt) as install_error:
                    try:
                        _reject_link_components(state_dir)
                        if failed is not None and failed.exists():
                            _reject_link_components(failed)
                            if original_identity is None or not os.path.samestat(failed.stat(), original_identity):
                                raise OSError(f"original state recovery directory changed: {failed}")
                            if state_dir.exists():
                                if restored.exists() or not os.path.samestat(state_dir.stat(), candidate_identity):
                                    raise OSError(f"unexpected state destination during recovery: {state_dir}")
                                os.replace(state_dir, restored)
                            os.replace(failed, state_dir)
                        elif original_identity is not None:
                            if not state_dir.exists() or not os.path.samestat(state_dir.stat(), original_identity):
                                raise OSError(f"original state directory is missing: {state_dir}")
                        elif state_dir.exists():
                            if restored.exists() or not os.path.samestat(state_dir.stat(), candidate_identity):
                                raise OSError(f"unexpected state destination during recovery: {state_dir}")
                            os.replace(state_dir, restored)
                    except (Exception, KeyboardInterrupt) as recovery_error:
                        raise OSError(f"state restore recovery incomplete; preserve {failed or state_dir} and backup {backup}: "
                                      f"{recovery_error}") from install_error
                    raise
    if external_restore and failed is not None and failed_snapshot is not None:
        # The verified independent snapshot is retained on the backup volume.
        # Remove only directory entries; never change metadata on shared files.
        try:
            from tools.state_file_transaction import state_inventory_digest
            if state_inventory_digest(failed) != live_digest:
                raise OSError("failed candidate changed after snapshot")
            shutil.rmtree(failed)
        except (OSError, ValueError, RuntimeError) as exc:
            import warnings
            warnings.warn(f"failed candidate retained at {failed}: {exc}", RuntimeWarning)
        return failed_snapshot
    return failed
