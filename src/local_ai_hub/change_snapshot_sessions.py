"""Durable cursor state for bounded Git change snapshot analysis.

Session payloads contain metadata-only Git observations. They never contain raw
patches or source text. Clean installs provision the current schema directly; updates migrate old schemas once.
Runtime code refuses to guess or repair a missing schema.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import sqlite3
import tempfile
import time
import uuid
from contextlib import closing, contextmanager
from pathlib import Path
from typing import Any, Iterable, Iterator

from .file_locks import exclusive_file_update
from .sqlite_support import readonly_sqlite_connection

DATABASE_NAME = "change_snapshot_sessions.sqlite3"
SCHEMA_VERSION = 4
_UPDATE_SCHEMA_VERSION = 3
MAX_SESSION_BYTES = 32 * 1024 * 1024
MAX_PATH_RECORD_BYTES = 1024 * 1024
MAX_SESSION_PATH_BYTES = 256 * 1024 * 1024
MAX_TOTAL_PATH_BYTES = 1024 * 1024 * 1024
MAX_TOTAL_SESSION_BYTES = 128 * 1024 * 1024
MAX_SESSIONS_PER_ROOT = 8
SESSION_TTL_SECONDS = 6 * 60 * 60
MAX_PAGE_PATHS = 8
MAX_REVALIDATION_PAGE_PATHS = 128
INITIAL_SNAPSHOT_WORK_PAGE_PATHS = 32
MAX_SNAPSHOT_WORK_PAGE_PATHS = 128
MAX_GRAPH_INDEX_PAGE_PATHS = 32
MAX_DEPENDENCY_GRAPH_PAGE_RECORDS = 128
MAX_PAGE_BYTES = 1024 * 1024
MAX_GRAPH_STATE_BYTES = 256 * 1024 * 1024
MAX_TOTAL_GRAPH_STATE_BYTES = 512 * 1024 * 1024
MAX_GRAPH_BATCH_RECORDS = 512


def _create_schema_v2(database: Path | str) -> None:
    """Create the intermediate v2 schema only for the ordered state migration."""
    path = Path(database)
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path, timeout=15.0)) as con:
        con.execute("PRAGMA busy_timeout=15000")
        con.execute("PRAGMA journal_mode=WAL")
        con.executescript(
            """
            CREATE TABLE IF NOT EXISTS change_snapshot_schema (
                schema_version INTEGER NOT NULL CHECK(schema_version = 2)
            );
            CREATE TABLE IF NOT EXISTS change_snapshot_sessions (
                session_id TEXT PRIMARY KEY,
                canonical_root TEXT NOT NULL,
                worktree_id TEXT NOT NULL,
                snapshot_fingerprint TEXT NOT NULL,
                observation_id TEXT NOT NULL DEFAULT '',
                state TEXT NOT NULL CHECK(state IN ('capturing','revalidating','finalized','stale','expired')),
                sequence INTEGER NOT NULL CHECK(sequence >= 0),
                cursor_digest TEXT NOT NULL,
                payload_json TEXT NOT NULL,
                payload_bytes INTEGER NOT NULL CHECK(payload_bytes >= 0),
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL,
                expires_at REAL NOT NULL
            );
            CREATE TABLE IF NOT EXISTS change_snapshot_paths (
                session_id TEXT NOT NULL REFERENCES change_snapshot_sessions(session_id) ON DELETE CASCADE,
                path TEXT NOT NULL,
                record_json TEXT NOT NULL,
                record_bytes INTEGER NOT NULL CHECK(record_bytes >= 0),
                capture_pending INTEGER NOT NULL DEFAULT 0 CHECK(capture_pending IN (0,1)),
                revalidation_pending INTEGER NOT NULL DEFAULT 0 CHECK(revalidation_pending IN (0,1)),
                capture_attempts INTEGER NOT NULL DEFAULT 0 CHECK(capture_attempts >= 0),
                revalidation_attempts INTEGER NOT NULL DEFAULT 0 CHECK(revalidation_attempts >= 0),
                PRIMARY KEY(session_id, path)
            ) WITHOUT ROWID;
            CREATE INDEX IF NOT EXISTS idx_change_snapshot_paths_page
                ON change_snapshot_paths(session_id, path);
            CREATE INDEX IF NOT EXISTS idx_change_snapshot_sessions_root_expiry
                ON change_snapshot_sessions(canonical_root, expires_at);
            CREATE UNIQUE INDEX IF NOT EXISTS idx_change_snapshot_sessions_cursor
                ON change_snapshot_sessions(cursor_digest) WHERE cursor_digest <> '';
            CREATE UNIQUE INDEX IF NOT EXISTS idx_change_snapshot_sessions_observation
                ON change_snapshot_sessions(observation_id) WHERE observation_id <> '';
            """
        )
        rows = con.execute("SELECT schema_version FROM change_snapshot_schema").fetchall()
        if rows and rows != [(2,)]:
            raise RuntimeError("unsupported Git snapshot session schema")
        if not rows:
            con.execute("INSERT INTO change_snapshot_schema(schema_version) VALUES (2)")
        con.commit()
        if con.execute("PRAGMA quick_check").fetchone() != ("ok",):
            raise RuntimeError("Git snapshot session database failed integrity check")


def _install_graph_usage(con: sqlite3.Connection, *, seed_existing: bool) -> None:
    con.execute("CREATE TABLE change_snapshot_graph_usage (session_id TEXT PRIMARY KEY REFERENCES change_snapshot_sessions(session_id) ON DELETE CASCADE, graph_bytes INTEGER NOT NULL CHECK(graph_bytes >= 0)) WITHOUT ROWID")
    con.execute("CREATE TABLE change_snapshot_graph_total (singleton INTEGER PRIMARY KEY CHECK(singleton = 1), graph_bytes INTEGER NOT NULL CHECK(graph_bytes >= 0))")
    if seed_existing:
        con.execute("INSERT INTO change_snapshot_graph_usage(session_id,graph_bytes) SELECT s.session_id,COALESCE(SUM(length(g.record_json)),0) FROM change_snapshot_sessions s LEFT JOIN change_snapshot_graph_records g USING(session_id) GROUP BY s.session_id")
        con.execute("INSERT INTO change_snapshot_graph_total(singleton,graph_bytes) SELECT 1,COALESCE(SUM(length(record_json)),0) FROM change_snapshot_graph_records")
    else:
        con.execute("INSERT INTO change_snapshot_graph_total(singleton,graph_bytes) VALUES (1,0)")
    con.execute("""CREATE TRIGGER change_snapshot_graph_insert AFTER INSERT ON change_snapshot_graph_records BEGIN
        UPDATE change_snapshot_graph_usage SET graph_bytes=graph_bytes+length(NEW.record_json) WHERE session_id=NEW.session_id;
        UPDATE change_snapshot_graph_total SET graph_bytes=graph_bytes+length(NEW.record_json) WHERE singleton=1;
    END""")
    con.execute("""CREATE TRIGGER change_snapshot_graph_update AFTER UPDATE OF record_json ON change_snapshot_graph_records BEGIN
        UPDATE change_snapshot_graph_usage SET graph_bytes=graph_bytes+length(NEW.record_json)-length(OLD.record_json) WHERE session_id=NEW.session_id;
        UPDATE change_snapshot_graph_total SET graph_bytes=graph_bytes+length(NEW.record_json)-length(OLD.record_json) WHERE singleton=1;
    END""")
    con.execute("""CREATE TRIGGER change_snapshot_graph_delete AFTER DELETE ON change_snapshot_graph_records BEGIN
        UPDATE change_snapshot_graph_usage SET graph_bytes=graph_bytes-length(OLD.record_json) WHERE session_id=OLD.session_id;
        UPDATE change_snapshot_graph_total SET graph_bytes=graph_bytes-length(OLD.record_json) WHERE singleton=1;
    END""")


def _create_schema_v4(database: Path | str) -> None:
    path = Path(database)
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path, timeout=15.0)) as con:
        con.execute("PRAGMA busy_timeout=15000")
        con.execute("PRAGMA journal_mode=WAL")
        con.executescript(
            """
            CREATE TABLE change_snapshot_schema (schema_version INTEGER NOT NULL CHECK(schema_version = 4));
            INSERT INTO change_snapshot_schema VALUES (4);
            CREATE TABLE change_snapshot_sessions (
                session_id TEXT PRIMARY KEY, canonical_root TEXT NOT NULL, worktree_id TEXT NOT NULL,
                snapshot_fingerprint TEXT NOT NULL, observation_id TEXT NOT NULL DEFAULT '',
                state TEXT NOT NULL CHECK(state IN ('capturing','revalidating','finalized','stale','expired')),
                sequence INTEGER NOT NULL CHECK(sequence >= 0), cursor_digest TEXT NOT NULL,
                payload_json TEXT NOT NULL, payload_bytes INTEGER NOT NULL CHECK(payload_bytes >= 0),
                created_at REAL NOT NULL, updated_at REAL NOT NULL, expires_at REAL NOT NULL
            );
            CREATE TABLE change_snapshot_paths (
                session_id TEXT NOT NULL REFERENCES change_snapshot_sessions(session_id) ON DELETE CASCADE,
                path TEXT NOT NULL, record_json TEXT NOT NULL, record_bytes INTEGER NOT NULL CHECK(record_bytes >= 0),
                capture_pending INTEGER NOT NULL DEFAULT 0 CHECK(capture_pending IN (0,1)),
                revalidation_pending INTEGER NOT NULL DEFAULT 0 CHECK(revalidation_pending IN (0,1)),
                capture_attempts INTEGER NOT NULL DEFAULT 0 CHECK(capture_attempts >= 0),
                revalidation_attempts INTEGER NOT NULL DEFAULT 0 CHECK(revalidation_attempts >= 0),
                PRIMARY KEY(session_id, path)
            ) WITHOUT ROWID;
            CREATE INDEX idx_change_snapshot_paths_page ON change_snapshot_paths(session_id, path);
            CREATE INDEX idx_change_snapshot_sessions_root_expiry ON change_snapshot_sessions(canonical_root, expires_at);
            CREATE UNIQUE INDEX idx_change_snapshot_sessions_cursor ON change_snapshot_sessions(cursor_digest) WHERE cursor_digest <> '';
            CREATE UNIQUE INDEX idx_change_snapshot_sessions_observation ON change_snapshot_sessions(observation_id) WHERE observation_id <> '';
            CREATE TABLE change_snapshot_finalization (
                session_id TEXT PRIMARY KEY REFERENCES change_snapshot_sessions(session_id) ON DELETE CASCADE,
                phase TEXT NOT NULL, cursor TEXT NOT NULL DEFAULT '', state_json TEXT NOT NULL, updated_at REAL NOT NULL
            ) WITHOUT ROWID;
            CREATE TABLE change_snapshot_graph_records (
                session_id TEXT NOT NULL REFERENCES change_snapshot_sessions(session_id) ON DELETE CASCADE,
                record_type TEXT NOT NULL, record_key TEXT NOT NULL, record_json TEXT NOT NULL,
                PRIMARY KEY(session_id,record_type,record_key)
            ) WITHOUT ROWID;
            CREATE INDEX idx_change_snapshot_graph_records_order ON change_snapshot_graph_records(session_id,record_type,record_key);
            CREATE TABLE change_snapshot_cursor_replays (
                session_id TEXT PRIMARY KEY REFERENCES change_snapshot_sessions(session_id) ON DELETE CASCADE,
                consumed_cursor_digest TEXT NOT NULL UNIQUE, recovery_cursor TEXT NOT NULL
            ) WITHOUT ROWID;
            """
        )
        _install_graph_usage(con, seed_existing=False)
        con.commit()
        if con.execute("PRAGMA quick_check").fetchone() != ("ok",):
            raise RuntimeError("Git snapshot session database failed integrity check")


def verify_schema_v2(database: Path | str) -> bool:
    path = Path(database)
    if not path.is_file() or path.is_symlink():
        return False
    try:
        with readonly_sqlite_connection(path, timeout_seconds=2.0, max_vm_steps=None) as con:
            version = con.execute("SELECT schema_version FROM change_snapshot_schema").fetchall()
            tables = {row[0] for row in con.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")}
            columns = tuple(row[1] for row in con.execute("PRAGMA table_info(change_snapshot_sessions)"))
            path_columns = tuple(row[1] for row in con.execute("PRAGMA table_info(change_snapshot_paths)"))
            return version == [(2,)] and tables == {
                "change_snapshot_schema", "change_snapshot_sessions", "change_snapshot_paths",
            } and columns == (
                "session_id", "canonical_root", "worktree_id", "snapshot_fingerprint", "observation_id", "state",
                "sequence", "cursor_digest", "payload_json", "payload_bytes", "created_at",
                "updated_at", "expires_at",
            ) and path_columns == (
                "session_id", "path", "record_json", "record_bytes", "capture_pending",
                "revalidation_pending", "capture_attempts", "revalidation_attempts",
            ) and con.execute("PRAGMA quick_check").fetchone() == ("ok",)
    except (OSError, sqlite3.Error):
        return False


def migrate_v2_sessions_for_update(database: Path | str) -> None:
    """Add durable finalization state during the one-time state update."""
    path = Path(database)
    if verify_schema_v3(path):
        return
    if not verify_schema_v2(path):
        raise RuntimeError("unsupported Git snapshot session database during one-time update")
    with closing(sqlite3.connect(path, timeout=15.0)) as con:
        con.execute("PRAGMA busy_timeout=15000")
        con.execute("BEGIN IMMEDIATE")
        try:
            version = con.execute("SELECT schema_version FROM change_snapshot_schema").fetchall()
            if version == [(_UPDATE_SCHEMA_VERSION,)]:
                con.commit()
                if not verify_schema_v3(path):
                    raise RuntimeError("Git snapshot session database failed integrity check after state 12->13 migration")
                return
            if version != [(2,)]:
                raise RuntimeError("unsupported Git snapshot session database during one-time update")
            con.execute("ALTER TABLE change_snapshot_schema RENAME TO change_snapshot_schema_v2")
            con.execute("CREATE TABLE change_snapshot_schema (schema_version INTEGER NOT NULL CHECK(schema_version = 3))")
            con.execute("INSERT INTO change_snapshot_schema VALUES (3)")
            con.execute("DROP TABLE change_snapshot_schema_v2")
            con.execute("""CREATE TABLE change_snapshot_finalization (
                session_id TEXT PRIMARY KEY REFERENCES change_snapshot_sessions(session_id) ON DELETE CASCADE,
                phase TEXT NOT NULL,
                cursor TEXT NOT NULL DEFAULT '',
                state_json TEXT NOT NULL,
                updated_at REAL NOT NULL
            ) WITHOUT ROWID""")
            con.execute("""CREATE TABLE change_snapshot_graph_records (
                session_id TEXT NOT NULL REFERENCES change_snapshot_sessions(session_id) ON DELETE CASCADE,
                record_type TEXT NOT NULL,
                record_key TEXT NOT NULL,
                record_json TEXT NOT NULL,
                PRIMARY KEY(session_id,record_type,record_key)
            ) WITHOUT ROWID""")
            con.execute("CREATE INDEX idx_change_snapshot_graph_records_order ON change_snapshot_graph_records(session_id,record_type,record_key)")
            con.execute(
                "UPDATE change_snapshot_sessions SET state='expired',cursor_digest='' "
                "WHERE state IN ('capturing','revalidating')"
            )
            con.execute(
                "DELETE FROM change_snapshot_paths WHERE session_id IN "
                "(SELECT session_id FROM change_snapshot_sessions WHERE state='expired')"
            )
            con.commit()
        except Exception:
            con.rollback()
            raise
        if con.execute("PRAGMA quick_check").fetchone() != ("ok",):
            raise RuntimeError("Git snapshot session database failed integrity check after state 12->13 migration")


def create_schema(database: Path | str) -> None:
    """Provision the current canonical schema for a fresh state directory."""
    path = Path(database)
    if path.exists():
        if verify_schema(path):
            return
        raise RuntimeError("Git snapshot session database already exists with an unsupported schema")
    _create_schema_v4(path)


def verify_schema(database: Path | str) -> bool:
    return _verify_schema(database, SCHEMA_VERSION)


def verify_runtime_schema(database: Path | str) -> bool:
    """Check canonical tables and triggers without rescanning persisted rows."""
    try:
        with closing(_connect(database)):
            return True
    except RuntimeError:
        return False


def verify_schema_v3(database: Path | str) -> bool:
    """Recognize the update-only intermediate schema; runtime never accepts it."""
    return _verify_schema(database, _UPDATE_SCHEMA_VERSION)


def _verify_schema(database: Path | str, version_number: int) -> bool:
    path = Path(database)
    if not path.is_file() or path.is_symlink():
        return False
    try:
        # A complete integrity check must cover the whole bounded session store,
        # rather than stop at the lightweight probe's default VM-step budget.
        with readonly_sqlite_connection(path, timeout_seconds=2.0, max_vm_steps=None) as con:
            return _schema_matches(con, version_number) and con.execute("PRAGMA quick_check").fetchone() == ("ok",)
    except (OSError, sqlite3.Error):
        return False


def _schema_matches(con: sqlite3.Connection, version_number: int) -> bool:
    version = con.execute("SELECT schema_version FROM change_snapshot_schema").fetchall()
    tables = {row[0] for row in con.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")}
    columns = tuple(row[1] for row in con.execute("PRAGMA table_info(change_snapshot_sessions)"))
    path_columns = tuple(row[1] for row in con.execute("PRAGMA table_info(change_snapshot_paths)"))
    finalization_columns = tuple(row[1] for row in con.execute("PRAGMA table_info(change_snapshot_finalization)"))
    graph_record_columns = tuple(row[1] for row in con.execute("PRAGMA table_info(change_snapshot_graph_records)"))
    expected_tables = {
        "change_snapshot_schema", "change_snapshot_sessions", "change_snapshot_paths",
        "change_snapshot_finalization", "change_snapshot_graph_records",
    }
    if version_number == SCHEMA_VERSION:
        expected_tables.update({"change_snapshot_cursor_replays", "change_snapshot_graph_usage", "change_snapshot_graph_total"})
    replay_columns = tuple(row[1] for row in con.execute("PRAGMA table_info(change_snapshot_cursor_replays)")) \
        if version_number == SCHEMA_VERSION else ()
    usage_columns = tuple(row[1] for row in con.execute("PRAGMA table_info(change_snapshot_graph_usage)")) \
        if version_number == SCHEMA_VERSION else ()
    total_columns = tuple(row[1] for row in con.execute("PRAGMA table_info(change_snapshot_graph_total)")) \
        if version_number == SCHEMA_VERSION else ()
    triggers = {row[0] for row in con.execute("SELECT name FROM sqlite_master WHERE type='trigger'")} \
        if version_number == SCHEMA_VERSION else set()
    return version == [(version_number,)] and tables == expected_tables and columns == (
        "session_id", "canonical_root", "worktree_id", "snapshot_fingerprint", "observation_id", "state",
        "sequence", "cursor_digest", "payload_json", "payload_bytes", "created_at",
        "updated_at", "expires_at",
    ) and path_columns == (
        "session_id", "path", "record_json", "record_bytes", "capture_pending",
        "revalidation_pending", "capture_attempts", "revalidation_attempts",
    ) and finalization_columns == (
        "session_id", "phase", "cursor", "state_json", "updated_at",
    ) and graph_record_columns == (
        "session_id", "record_type", "record_key", "record_json",
    ) and (version_number != SCHEMA_VERSION or replay_columns == (
        "session_id", "consumed_cursor_digest", "recovery_cursor",
    )) and (version_number != SCHEMA_VERSION or usage_columns == ("session_id", "graph_bytes")) \
        and (version_number != SCHEMA_VERSION or total_columns == ("singleton", "graph_bytes")) \
        and (version_number != SCHEMA_VERSION or triggers == {
            "change_snapshot_graph_insert", "change_snapshot_graph_update", "change_snapshot_graph_delete",
        })


def migrate_v3_sessions_for_update(database: Path | str) -> None:
    """Add cursor replay recovery during the one-time state update."""
    path = Path(database)
    if verify_schema(path):
        return
    if not verify_schema_v3(path):
        raise RuntimeError("unsupported Git snapshot session database during one-time update")
    with closing(sqlite3.connect(path, timeout=15.0)) as con:
        con.execute("PRAGMA busy_timeout=15000")
        con.execute("BEGIN IMMEDIATE")
        try:
            version = con.execute("SELECT schema_version FROM change_snapshot_schema").fetchall()
            if version == [(SCHEMA_VERSION,)]:
                con.commit()
                if verify_schema(path):
                    return
                raise RuntimeError("Git snapshot session database failed integrity check after state 14->15 migration")
            if version != [(_UPDATE_SCHEMA_VERSION,)]:
                raise RuntimeError("unsupported Git snapshot session database during one-time update")
            con.execute("ALTER TABLE change_snapshot_schema RENAME TO change_snapshot_schema_v3")
            con.execute("CREATE TABLE change_snapshot_schema (schema_version INTEGER NOT NULL CHECK(schema_version = 4))")
            con.execute("INSERT INTO change_snapshot_schema VALUES (4)")
            con.execute("DROP TABLE change_snapshot_schema_v3")
            con.execute("""CREATE TABLE change_snapshot_cursor_replays (
                session_id TEXT PRIMARY KEY REFERENCES change_snapshot_sessions(session_id) ON DELETE CASCADE,
                consumed_cursor_digest TEXT NOT NULL UNIQUE, recovery_cursor TEXT NOT NULL
            ) WITHOUT ROWID""")
            _install_graph_usage(con, seed_existing=True)
            con.execute("UPDATE change_snapshot_sessions SET state='expired',cursor_digest='' WHERE state IN ('capturing','revalidating')")
            con.execute("DELETE FROM change_snapshot_paths WHERE session_id IN (SELECT session_id FROM change_snapshot_sessions WHERE state='expired')")
            con.execute("DELETE FROM change_snapshot_finalization WHERE session_id IN (SELECT session_id FROM change_snapshot_sessions WHERE state='expired')")
            con.execute("DELETE FROM change_snapshot_graph_records WHERE session_id IN (SELECT session_id FROM change_snapshot_sessions WHERE state='expired')")
            con.commit()
        except Exception:
            con.rollback()
            raise
    if not verify_schema(path):
        raise RuntimeError("Git snapshot session schema failed verification after state 14->15 migration")


def ensure_fresh_install_schema(state_dir: Path | str, initialization: dict[str, Any]) -> None:
    """Provision a fresh state directory, while refusing runtime repair of existing state."""
    state_path = Path(state_dir)
    database = state_path / DATABASE_NAME
    with exclusive_file_update(state_path / f"{DATABASE_NAME}.init.lock", timeout=30.0):
        if database.exists():
            if not verify_schema(database):
                raise RuntimeError("Git snapshot session database is corrupt or has an unsupported schema")
            return
        if initialization.get("status") != "initialized":
            raise RuntimeError("Git snapshot session database is missing; run the one-time state update migration")
        create_schema(database)


def migrate_v1_sessions_for_update(database: Path | str) -> None:
    """Replace pre-release v1 cursors during the one-time state update."""
    path = Path(database)
    if verify_schema(path):
        return
    if not path.is_file() or path.is_symlink():
        raise RuntimeError("Git snapshot session database is unavailable for update")
    with closing(sqlite3.connect(path, timeout=15.0)) as con:
        version = con.execute("SELECT schema_version FROM change_snapshot_schema").fetchall()
        columns = tuple(row[1] for row in con.execute("PRAGMA table_info(change_snapshot_sessions)"))
        tables = {row[0] for row in con.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")}
        if (version != [(1,)] or tables != {"change_snapshot_schema", "change_snapshot_sessions"}
                or columns != (
                    "session_id", "canonical_root", "worktree_id", "snapshot_fingerprint", "observation_id", "state",
                    "sequence", "cursor_digest", "payload_json", "payload_bytes", "created_at", "updated_at", "expires_at",
                ) or con.execute("PRAGMA quick_check").fetchone() != ("ok",)):
            raise RuntimeError("unsupported Git snapshot session database during one-time update")
        con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    temp_path = None
    try:
        handle = tempfile.NamedTemporaryFile(prefix="gci-session-v2-", suffix=".sqlite3", dir=path.parent, delete=False)
        temp_path = Path(handle.name)
        handle.close()
        temp_path.unlink()
        _create_schema_v2(temp_path)
        os.replace(temp_path, path)
        temp_path = None
        for suffix in ("-wal", "-shm"):
            Path(str(path) + suffix).unlink(missing_ok=True)
    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)


def _connect(database: Path | str) -> sqlite3.Connection:
    path = Path(database)
    error = "Git snapshot session database is unavailable or corrupt"
    try:
        if not path.is_file() or path.is_symlink():
            raise RuntimeError(error)
        # Use the runtime connection for validation so SQLite coordinates WAL access.
        con = sqlite3.connect(
            f"{path.resolve().as_uri()}?mode=rw", uri=True, timeout=5.0, isolation_level=None,
        )
        try:
            if not _schema_matches(con, SCHEMA_VERSION):
                raise RuntimeError(error)
            con.execute("PRAGMA foreign_keys=ON")
        except BaseException:
            con.close()
            raise
    except (OSError, sqlite3.Error) as exc:
        raise RuntimeError(error) from exc
    return con


@contextmanager
def _connection(database: Path | str, reuse: sqlite3.Connection | None = None) -> Iterator[sqlite3.Connection]:
    if reuse is None:
        with closing(_connect(database)) as con:
            yield con
    else:
        yield reuse


def _encode(payload: dict[str, Any]) -> tuple[str, int]:
    encoded = json.dumps(payload, ensure_ascii=True, sort_keys=True, separators=(",", ":"))
    size = len(encoded.encode("utf-8"))
    if size > MAX_SESSION_BYTES:
        raise ValueError("Git snapshot session exceeds its storage budget")
    return encoded, size


def _decode(row: tuple[Any, ...]) -> dict[str, Any]:
    (session_id, canonical_root, worktree_id, fingerprint, state, sequence,
     payload_json, created_at, updated_at, expires_at) = row
    payload = json.loads(payload_json)
    if not isinstance(payload, dict):
        raise RuntimeError("Git snapshot session payload is corrupt")
    return {
        "session_id": session_id, "canonical_root": canonical_root, "worktree_id": worktree_id,
        "snapshot_fingerprint": fingerprint, "state": state, "sequence": sequence,
        "payload": payload, "created_at": created_at, "updated_at": updated_at,
        "expires_at": expires_at,
    }


def _new_cursor() -> tuple[str, str]:
    token = secrets.token_urlsafe(32)
    return token, hashlib.sha256(token.encode("ascii")).hexdigest()


def _cursor_digest(cursor: str) -> str:
    if not isinstance(cursor, str) or not 32 <= len(cursor) <= 128 or re.fullmatch(r"[A-Za-z0-9_-]+", cursor) is None:
        raise ValueError("invalid Git snapshot continuation cursor")
    return hashlib.sha256(cursor.encode("ascii")).hexdigest()


def read_session(database: Path | str, *, cursor: str, canonical_root: str, worktree_id: str | None = None,
                 snapshot_fingerprint: str | None = None) -> dict[str, Any]:
    digest = _cursor_digest(cursor)
    with closing(_connect(database)) as con:
        row = con.execute(
            """SELECT session_id,canonical_root,worktree_id,snapshot_fingerprint,state,sequence,
               cursor_digest,payload_json,payload_bytes,created_at,updated_at,expires_at
               FROM change_snapshot_sessions WHERE cursor_digest=?""", (digest,),
        ).fetchone()
        replay = False
        recovery_cursor = None
        if row is None:
            row = con.execute(
                """SELECT s.session_id,s.canonical_root,s.worktree_id,s.snapshot_fingerprint,s.state,s.sequence,
                   s.cursor_digest,s.payload_json,s.payload_bytes,s.created_at,s.updated_at,s.expires_at,
                   r.recovery_cursor
                   FROM change_snapshot_cursor_replays r JOIN change_snapshot_sessions s USING(session_id)
                   WHERE r.consumed_cursor_digest=? AND s.canonical_root=? AND s.expires_at>?""",
                (digest, canonical_root, time.time()),
            ).fetchone()
            if row is not None:
                recovery_cursor = row[-1]
                row = row[:-1]
                replay = True
    if row is None:
        raise ValueError("Git snapshot cursor is stale or already consumed")
    (session_id, stored_root, stored_worktree, fingerprint, state, sequence,
     current_digest, payload_json, payload_bytes, created, updated, expires) = row
    if expires <= time.time():
        with closing(_connect(database)) as con:
            con.execute("BEGIN IMMEDIATE")
            con.execute("UPDATE change_snapshot_sessions SET state='expired',cursor_digest='' WHERE session_id=?", (session_id,))
            con.execute("DELETE FROM change_snapshot_finalization WHERE session_id=?", (session_id,))
            con.execute("DELETE FROM change_snapshot_graph_records WHERE session_id=?", (session_id,))
            con.commit()
        raise ValueError("Git snapshot session expired; start a fresh observation")
    if (stored_root != canonical_root or (worktree_id is not None and stored_worktree != worktree_id)
            or (snapshot_fingerprint is not None and fingerprint != snapshot_fingerprint)
            or state not in ({"capturing", "revalidating", "finalized"} if replay else {"capturing", "revalidating"})):
        raise ValueError("Git snapshot cursor does not match this repository snapshot")
    result = _decode((session_id, stored_root, stored_worktree, fingerprint, state, sequence,
                      payload_json, created, updated, expires))
    if replay:
        result.update(replayed=True, recovery_cursor=recovery_cursor)
    return result


def read_finalized_observation(database: Path | str, *, observation_id: str, canonical_root: str,
                              offset: int = 0, limit: int = MAX_PAGE_PATHS) -> dict[str, Any] | None:
    if not isinstance(observation_id, str) or re.fullmatch(r"[0-9a-f]{64}", observation_id) is None:
        return None
    if type(offset) is not int or not 0 <= offset <= 100000 or type(limit) is not int or not 1 <= limit <= MAX_PAGE_PATHS:
        raise ValueError("invalid finalized Git snapshot page")
    with closing(_connect(database)) as con:
        row = con.execute(
            """SELECT session_id,payload_json FROM change_snapshot_sessions
               WHERE observation_id=? AND canonical_root=? AND state='finalized' AND expires_at>?""",
            (observation_id, canonical_root, time.time()),
        ).fetchone()
    if row is None:
        return None
    session_id, payload_json = row
    payload = json.loads(payload_json)
    result = payload.get("result") if isinstance(payload, dict) else None
    if not isinstance(result, dict) or result.get("observed_change_set_id") != observation_id:
        return None
    records = read_path_page(database, session_id=session_id, offset=offset, limit=limit)
    result["clusters"] = [record["cluster"] for record in records if isinstance(record.get("cluster"), dict)]
    result["unavailable_patch_scopes"] = [scope for record in records for scope in record.get("unavailable_patch_scopes", [])]
    result["total_files"] = int(result.get("inventory_file_count", count_path_records(database, session_id=session_id)))
    result["cluster_count"] = count_path_records(database, session_id=session_id)
    return result


def create_session(
    database: Path | str, *, canonical_root: str, worktree_id: str,
    snapshot_fingerprint: str, payload: dict[str, Any], state: str = "capturing",
    path_records: Iterable[dict[str, Any]] | None = None,
) -> tuple[dict[str, Any], str]:
    if state not in {"capturing", "revalidating"}:
        raise ValueError("invalid initial Git snapshot session state")
    encoded, size = _encode(payload)
    now = time.time()
    cleanup_expired(database, now=now, limit=32)
    session_id = uuid.uuid4().hex
    cursor, digest = _new_cursor()
    with closing(_connect(database)) as con:
        con.execute("BEGIN IMMEDIATE")
        try:
            active = con.execute(
                "SELECT COUNT(*) FROM change_snapshot_sessions WHERE canonical_root=? AND state IN ('capturing','revalidating')",
                (canonical_root,),
            ).fetchone()[0]
            if active >= MAX_SESSIONS_PER_ROOT:
                stale_ids = [row[0] for row in con.execute(
                    """SELECT session_id FROM change_snapshot_sessions WHERE canonical_root=?
                       AND state IN ('capturing','revalidating')
                       AND (snapshot_fingerprint<>? OR worktree_id<>?)""",
                    (canonical_root, snapshot_fingerprint, worktree_id),
                ).fetchall()]
            else:
                stale_ids = []
            if stale_ids:
                placeholders = ",".join("?" for _ in stale_ids)
                con.execute(
                    f"UPDATE change_snapshot_sessions SET state='stale',cursor_digest='',updated_at=? "
                    f"WHERE session_id IN ({placeholders})",
                    (now, *stale_ids),
                )
                con.execute(
                    f"DELETE FROM change_snapshot_finalization WHERE session_id IN ({placeholders})",
                    stale_ids,
                )
                con.execute(
                    f"DELETE FROM change_snapshot_graph_records WHERE session_id IN ({placeholders})",
                    stale_ids,
                )
                active -= len(stale_ids)
            if active >= MAX_SESSIONS_PER_ROOT:
                raise ValueError("Git snapshot session limit reached for this repository")
            total = con.execute("SELECT COALESCE(SUM(payload_bytes),0) FROM change_snapshot_sessions").fetchone()[0]
            if total + size > MAX_TOTAL_SESSION_BYTES:
                raise ValueError("Git snapshot session storage budget is exhausted")
            total_paths = con.execute("SELECT COALESCE(SUM(record_bytes),0) FROM change_snapshot_paths").fetchone()[0]
            con.execute(
                """INSERT INTO change_snapshot_sessions
                (session_id,canonical_root,worktree_id,snapshot_fingerprint,observation_id,state,sequence,cursor_digest,
                 payload_json,payload_bytes,created_at,updated_at,expires_at)
                VALUES (?,?,?,?,?,?,0,?,?,?,?,?,?)""",
                (session_id, canonical_root, worktree_id, snapshot_fingerprint, "", state, digest,
                 encoded, size, now, now, now + SESSION_TTL_SECONDS),
            )
            con.execute("INSERT INTO change_snapshot_graph_usage(session_id,graph_bytes) VALUES (?,0)", (session_id,))
            batch: list[tuple[str, str, int, int, int, int, int]] = []
            batch_bytes = 0
            path_size = 0
            for row in _iter_encoded_path_records(path_records or ()):
                if path_size + row[2] > MAX_SESSION_PATH_BYTES:
                    raise ValueError("Git snapshot path inventory exceeds its storage budget")
                if total_paths + path_size + row[2] > MAX_TOTAL_PATH_BYTES:
                    raise ValueError("Git snapshot path storage budget is exhausted")
                if batch and batch_bytes + row[2] > MAX_PAGE_BYTES:
                    con.executemany(
                        """INSERT INTO change_snapshot_paths
                           (session_id,path,record_json,record_bytes,capture_pending,revalidation_pending,capture_attempts,revalidation_attempts)
                           VALUES(?,?,?,?,?,?,?,?)""",
                        [(session_id, *item) for item in batch],
                    )
                    batch.clear()
                    batch_bytes = 0
                batch.append(row)
                batch_bytes += row[2]
                path_size += row[2]
            if batch:
                con.executemany(
                    """INSERT INTO change_snapshot_paths
                       (session_id,path,record_json,record_bytes,capture_pending,revalidation_pending,capture_attempts,revalidation_attempts)
                       VALUES(?,?,?,?,?,?,?,?)""",
                    [(session_id, *row) for row in batch],
                )
            con.commit()
        except Exception:
            con.rollback()
            raise
    return {"session_id": session_id, "sequence": 0, "payload": payload,
            "snapshot_fingerprint": snapshot_fingerprint, "state": state}, cursor


def store_path_records(database: Path | str, *, session_id: str, records: list[dict[str, Any]]) -> None:
    """Persist bounded path-scoped inventory and observations for one snapshot."""
    encoded = _encode_path_records(records)
    with closing(_connect(database)) as con:
        con.execute("BEGIN IMMEDIATE")
        try:
            exists = con.execute(
                "SELECT 1 FROM change_snapshot_sessions WHERE session_id=?", (session_id,),
            ).fetchone()
            if exists is None:
                raise ValueError("Git snapshot session does not exist")
            paths = [row[0] for row in encoded]
            old_bytes = 0
            if paths:
                placeholders = ",".join("?" for _ in paths)
                old_bytes = int(con.execute(
                    f"SELECT COALESCE(SUM(record_bytes),0) FROM change_snapshot_paths WHERE session_id=? AND path IN ({placeholders})",
                    (session_id, *paths),
                ).fetchone()[0])
            session_bytes = int(con.execute(
                "SELECT COALESCE(SUM(record_bytes),0) FROM change_snapshot_paths WHERE session_id=?", (session_id,),
            ).fetchone()[0])
            total_bytes = int(con.execute(
                "SELECT COALESCE(SUM(record_bytes),0) FROM change_snapshot_paths",
            ).fetchone()[0])
            new_bytes = sum(row[2] for row in encoded)
            if (session_bytes - old_bytes + new_bytes > MAX_SESSION_PATH_BYTES
                    or total_bytes - old_bytes + new_bytes > MAX_TOTAL_PATH_BYTES):
                raise ValueError("Git snapshot path storage budget is exhausted")
            con.executemany(
                """INSERT INTO change_snapshot_paths
                   (session_id,path,record_json,record_bytes,capture_pending,revalidation_pending,capture_attempts,revalidation_attempts)
                   VALUES(?,?,?,?,?,?,?,?) ON CONFLICT(session_id,path) DO UPDATE SET
                   record_json=excluded.record_json,record_bytes=excluded.record_bytes,
                   capture_pending=excluded.capture_pending,revalidation_pending=excluded.revalidation_pending,
                   capture_attempts=excluded.capture_attempts,revalidation_attempts=excluded.revalidation_attempts""",
                [(session_id, *row) for row in encoded],
            )
            con.commit()
        except Exception:
            con.rollback()
            raise


def _encode_path_record(record: dict[str, Any]) -> tuple[str, str, int, int, int, int, int]:
    path = record.get("path") if isinstance(record, dict) else None
    if not isinstance(path, str) or not path or "\x00" in path:
        raise ValueError("Git snapshot path record has an invalid path")
    value = json.dumps(record, ensure_ascii=True, sort_keys=True, separators=(",", ":"))
    size = len(value.encode("utf-8"))
    if size > MAX_PATH_RECORD_BYTES:
        raise ValueError("Git snapshot path record exceeds its storage budget")
    return (path, value, size, int(record.get("capture_pending", False)),
            int(record.get("revalidation_pending", False)), int(record.get("capture_attempts", 0)),
            int(record.get("revalidation_attempts", 0)))


def _iter_encoded_path_records(records: Iterable[dict[str, Any]]) -> Iterator[tuple[str, str, int, int, int, int, int]]:
    for record in records:
        yield _encode_path_record(record)


def _encode_path_records(records: list[dict[str, Any]]) -> list[tuple[str, str, int, int, int, int, int]]:
    encoded = list(_iter_encoded_path_records(records))
    if len({row[0] for row in encoded}) != len(encoded):
        raise ValueError("Git snapshot page contains duplicate paths")
    return encoded


def read_path_record(database: Path | str, *, session_id: str, path: str,
                     connection: sqlite3.Connection | None = None) -> dict[str, Any] | None:
    if not isinstance(path, str) or not path or "\x00" in path:
        raise ValueError("invalid Git snapshot path key")
    with _connection(database, connection) as con:
        row = con.execute(
            "SELECT record_json,capture_pending,revalidation_pending,capture_attempts,revalidation_attempts "
            "FROM change_snapshot_paths WHERE session_id=? AND path=?",
            (session_id, path),
        ).fetchone()
    if row is None:
        return None
    record = json.loads(row[0])
    if not isinstance(record, dict):
        raise RuntimeError("Git snapshot path record is corrupt")
    record.update(
        capture_pending=bool(row[1]), revalidation_pending=bool(row[2]),
        capture_attempts=int(row[3]), revalidation_attempts=int(row[4]),
    )
    return record


def read_path_page(database: Path | str, *, session_id: str, after_path: str = "", limit: int = MAX_PAGE_PATHS,
                   pending: str | None = None, offset: int = 0) -> list[dict[str, Any]]:
    maximum = MAX_REVALIDATION_PAGE_PATHS
    if type(limit) is not int or not 1 <= limit <= maximum:
        raise ValueError(f"Git snapshot path page limit must be 1 through {maximum}")
    if pending not in {None, "capture", "revalidation"} or type(offset) is not int or not 0 <= offset <= 100000:
        raise ValueError("invalid Git snapshot pending page")
    pending_filter = " AND capture_pending=1" if pending == "capture" else " AND revalidation_pending=1" if pending == "revalidation" else ""
    offset_clause = " OFFSET ?" if pending is None and not after_path else ""
    with closing(_connect(database)) as con:
        rows = con.execute(
            f"SELECT record_json,record_bytes,capture_pending,revalidation_pending,capture_attempts,revalidation_attempts "
            f"FROM change_snapshot_paths WHERE session_id=? AND path>?{pending_filter} ORDER BY path LIMIT ?{offset_clause}",
            (session_id, after_path, limit, offset) if offset_clause else (session_id, after_path, limit),
        ).fetchall()
    records: list[dict[str, Any]] = []
    page_bytes = 0
    for row in rows:
        if records and page_bytes + int(row[1]) > MAX_PAGE_BYTES:
            break
        record = json.loads(row[0])
        if not isinstance(record, dict):
            raise RuntimeError("Git snapshot path record is corrupt")
        record.update(capture_pending=bool(row[2]), revalidation_pending=bool(row[3]),
                      capture_attempts=int(row[4]), revalidation_attempts=int(row[5]))
        records.append(record)
        page_bytes += int(row[1])
    return records


def count_path_records(database: Path | str, *, session_id: str) -> int:
    with closing(_connect(database)) as con:
        row = con.execute(
            "SELECT COUNT(*) FROM change_snapshot_paths WHERE session_id=?", (session_id,),
        ).fetchone()
    return int(row[0])


def count_pending_path_records(database: Path | str, *, session_id: str, pending: str) -> int:
    column = {"capture": "capture_pending", "revalidation": "revalidation_pending"}.get(pending)
    if column is None:
        raise ValueError("invalid Git snapshot pending state")
    with closing(_connect(database)) as con:
        row = con.execute(f"SELECT COUNT(*) FROM change_snapshot_paths WHERE session_id=? AND {column}=1", (session_id,)).fetchone()
    return int(row[0])


def read_finalization_state(database: Path | str, *, session_id: str) -> dict[str, Any] | None:
    with closing(_connect(database)) as con:
        row = con.execute(
            "SELECT phase,cursor,state_json FROM change_snapshot_finalization WHERE session_id=?",
            (session_id,),
        ).fetchone()
    if row is None:
        return None
    state = json.loads(row[2])
    if not isinstance(state, dict):
        raise RuntimeError("Git snapshot finalization state is corrupt")
    return {"phase": row[0], "cursor": row[1], "state": state}


def read_graph_records(database: Path | str, *, session_id: str, record_type: str,
                       after_key: str = "", limit: int = MAX_REVALIDATION_PAGE_PATHS,
                       connection: sqlite3.Connection | None = None) -> list[dict[str, Any]]:
    if not isinstance(record_type, str) or not record_type or type(limit) is not int or not 1 <= limit <= MAX_REVALIDATION_PAGE_PATHS:
        raise ValueError("invalid Git snapshot graph page")
    with _connection(database, connection) as con:
        rows = con.execute(
            "SELECT record_key,record_json FROM change_snapshot_graph_records "
            "WHERE session_id=? AND record_type=? AND record_key>? ORDER BY record_key LIMIT ?",
            (session_id, record_type, after_key, limit),
        ).fetchall()
    records = []
    for key, encoded in rows:
        value = json.loads(encoded)
        if not isinstance(value, dict):
            raise RuntimeError("Git snapshot graph record is corrupt")
        records.append({**value, "key": key})
    return records


def count_graph_records(database: Path | str, *, session_id: str, record_type: str,
                        connection: sqlite3.Connection | None = None) -> int:
    if not isinstance(record_type, str) or not record_type:
        raise ValueError("invalid Git snapshot graph record type")
    with _connection(database, connection) as con:
        row = con.execute(
            "SELECT COUNT(*) FROM change_snapshot_graph_records WHERE session_id=? AND record_type=?",
            (session_id, record_type),
        ).fetchone()
    return int(row[0])


def query_graph_keys(database: Path | str, *, session_id: str, record_types: Iterable[str],
                     after_key: str = "", limit: int = MAX_REVALIDATION_PAGE_PATHS) -> dict[str, Any]:
    if (isinstance(record_types, (str, bytes)) or not isinstance(record_types, Iterable)
            or not isinstance(after_key, str) or type(limit) is not int
            or not 1 <= limit <= MAX_REVALIDATION_PAGE_PATHS):
        raise ValueError("invalid Git snapshot graph key query")
    types: list[str] = []
    for kind in record_types:
        if not isinstance(kind, str) or not kind or len(types) >= MAX_REVALIDATION_PAGE_PATHS:
            raise ValueError("invalid Git snapshot graph record types")
        types.append(kind)
    types = sorted(set(types))
    if not types:
        raise ValueError("invalid Git snapshot graph record types")
    placeholders = ",".join("?" for _ in types)
    with closing(_connect(database)) as con:
        params = (session_id, *types)
        total = con.execute(
            f"SELECT COUNT(DISTINCT record_key) FROM change_snapshot_graph_records "
            f"WHERE session_id=? AND record_type IN ({placeholders})", params,
        ).fetchone()[0]
        rows = con.execute(
            f"SELECT DISTINCT record_key FROM change_snapshot_graph_records "
            f"WHERE session_id=? AND record_type IN ({placeholders}) AND record_key>? "
            "ORDER BY record_key LIMIT ?",
            (*params, after_key, limit),
        ).fetchall()
    return {"keys": [row[0] for row in rows], "total": int(total)}


def read_graph_record(database: Path | str, *, session_id: str, record_type: str,
                      record_key: str, connection: sqlite3.Connection | None = None) -> dict[str, Any] | None:
    if not isinstance(record_type, str) or not record_type or not isinstance(record_key, str) or not record_key:
        raise ValueError("invalid Git snapshot graph record key")
    with _connection(database, connection) as con:
        row = con.execute(
            "SELECT record_json FROM change_snapshot_graph_records "
            "WHERE session_id=? AND record_type=? AND record_key=?",
            (session_id, record_type, record_key),
        ).fetchone()
    if row is None:
        return None
    value = json.loads(row[0])
    if not isinstance(value, dict):
        raise RuntimeError("Git snapshot graph record is corrupt")
    return value


def advance_session(
    database: Path | str, *, cursor: str, canonical_root: str, worktree_id: str,
    snapshot_fingerprint: str, payload: dict[str, Any],
    state: str, finalization_state: dict[str, Any] | None = None,
    graph_records: list[tuple[str, str, dict[str, Any]]] | None = None,
) -> tuple[dict[str, Any], str | None]:
    digest = _cursor_digest(cursor)
    if state not in {"capturing", "revalidating", "finalized", "stale", "expired"}:
        raise ValueError("invalid Git snapshot session state")
    encoded, size = _encode(payload)
    finalization = None
    if finalization_state is not None:
        phase, graph_cursor, value = (
            finalization_state.get("phase"), finalization_state.get("cursor", ""),
            finalization_state.get("state", {}),
        )
        if not isinstance(phase, str) or not phase or not isinstance(graph_cursor, str) or not isinstance(value, dict):
            raise ValueError("invalid Git snapshot finalization state")
        state_json = json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":"))
        if len(state_json.encode("utf-8")) > MAX_PAGE_BYTES:
            raise ValueError("Git snapshot finalization state exceeds its storage budget")
        finalization = (phase, graph_cursor, state_json)
    graph_batch = []
    graph_batch_bytes = 0
    for record_type, record_key, value in graph_records or ():
        if not isinstance(record_type, str) or not record_type or not isinstance(record_key, str) or not record_key or not isinstance(value, dict):
            raise ValueError("invalid Git snapshot graph record")
        record_json = json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":"))
        record_bytes = len(record_json.encode("utf-8"))
        if record_bytes > MAX_PATH_RECORD_BYTES:
            raise ValueError("Git snapshot graph record exceeds its storage budget")
        graph_batch.append((record_type, record_key, record_json))
        graph_batch_bytes += record_bytes
    if (len(graph_batch) > MAX_GRAPH_BATCH_RECORDS or graph_batch_bytes > MAX_PAGE_BYTES
            or len({(kind, key) for kind, key, _ in graph_batch}) != len(graph_batch)):
        raise ValueError("Git snapshot graph batch exceeds its storage budget")
    next_cursor, next_digest = _new_cursor() if state in {"capturing", "revalidating"} else (None, "")
    now = time.time()
    with closing(_connect(database)) as con:
        con.execute("BEGIN IMMEDIATE")
        try:
            row = con.execute(
                """SELECT session_id,canonical_root,worktree_id,snapshot_fingerprint,state,sequence,
                   cursor_digest,payload_json,payload_bytes,created_at,updated_at,expires_at
                   FROM change_snapshot_sessions WHERE cursor_digest=?""", (digest,),
            ).fetchone()
            if row is None:
                replay = con.execute(
                    """SELECT s.session_id,s.canonical_root,s.worktree_id,s.snapshot_fingerprint,s.state,s.sequence,
                       s.payload_json,s.created_at,s.updated_at,s.expires_at,r.recovery_cursor
                       FROM change_snapshot_cursor_replays r JOIN change_snapshot_sessions s USING(session_id)
                       WHERE r.consumed_cursor_digest=? AND s.canonical_root=? AND s.worktree_id=?
                       AND s.snapshot_fingerprint=? AND s.expires_at>?""",
                    (digest, canonical_root, worktree_id, snapshot_fingerprint, now),
                ).fetchone()
                if replay is None or replay[4] not in {"capturing", "revalidating", "finalized"}:
                    raise ValueError("Git snapshot cursor is stale or already consumed")
                result = _decode(replay[:10])
                result.update(replayed=True, recovery_cursor=replay[10])
                con.commit()
                return result, replay[10] or None
            (session_id, stored_root, stored_worktree, stored_fingerprint, stored_state,
             sequence, current_digest, old_payload, old_bytes, created, updated, expires) = row
            if expires <= now:
                con.execute("UPDATE change_snapshot_sessions SET state='expired' WHERE session_id=?", (session_id,))
                con.commit()
                raise ValueError("Git snapshot session expired; start a fresh observation")
            if (stored_root != canonical_root or stored_worktree != worktree_id
                    or stored_fingerprint != snapshot_fingerprint
                    or stored_state not in {"capturing", "revalidating"}):
                raise ValueError("Git snapshot cursor does not match this repository snapshot")
            total = con.execute(
                "SELECT COALESCE(SUM(payload_bytes),0) FROM change_snapshot_sessions WHERE canonical_root=?",
                (canonical_root,),
            ).fetchone()[0]
            total_all = con.execute("SELECT COALESCE(SUM(payload_bytes),0) FROM change_snapshot_sessions").fetchone()[0]
            if (total - int(old_bytes) + size > MAX_SESSION_BYTES
                    or total_all - int(old_bytes) + size > MAX_TOTAL_SESSION_BYTES):
                raise ValueError("Git snapshot session exceeds its storage budget")
            con.execute(
                """UPDATE change_snapshot_sessions SET state=?,sequence=sequence+1,cursor_digest=?,observation_id=?,
                   payload_json=?,payload_bytes=?,updated_at=?,expires_at=? WHERE session_id=? AND cursor_digest=?""",
                (state, next_digest,
                 payload.get("result", {}).get("observed_change_set_id", "") if state == "finalized" else "",
                 encoded, size, now, now + SESSION_TTL_SECONDS, session_id, current_digest),
            )
            if con.total_changes != 1:
                raise ValueError("Git snapshot cursor was consumed concurrently")
            if finalization is not None:
                con.execute(
                    """INSERT INTO change_snapshot_finalization(session_id,phase,cursor,state_json,updated_at)
                       VALUES(?,?,?,?,?) ON CONFLICT(session_id) DO UPDATE SET phase=excluded.phase,
                       cursor=excluded.cursor,state_json=excluded.state_json,updated_at=excluded.updated_at""",
                    (session_id, *finalization, now),
                )
            if graph_batch:
                old_size = int(con.execute(
                    """SELECT COALESCE(SUM(length(record_json)),0) FROM change_snapshot_graph_records
                       WHERE session_id=? AND (record_type,record_key) IN (%s)""" % ",".join("(?,?)" for _ in graph_batch),
                    (session_id, *(part for kind, key, _ in graph_batch for part in (kind, key))),
                ).fetchone()[0])
                session_usage = con.execute(
                    "SELECT graph_bytes FROM change_snapshot_graph_usage WHERE session_id=?", (session_id,),
                ).fetchone()
                total_usage = con.execute(
                    "SELECT graph_bytes FROM change_snapshot_graph_total WHERE singleton=1",
                ).fetchone()
                if session_usage is None or total_usage is None:
                    raise RuntimeError("Git snapshot graph storage accounting is unavailable")
                session_size, total_graph_size = int(session_usage[0]), int(total_usage[0])
                new_session_size = session_size - old_size + graph_batch_bytes
                new_total_size = total_graph_size - old_size + graph_batch_bytes
                if new_session_size > MAX_GRAPH_STATE_BYTES:
                    raise ValueError("Git snapshot dependency graph storage budget exhausted")
                if new_total_size > MAX_TOTAL_GRAPH_STATE_BYTES:
                    raise ValueError("Git snapshot total dependency graph storage budget exhausted")
                con.executemany(
                    """INSERT INTO change_snapshot_graph_records(session_id,record_type,record_key,record_json)
                       VALUES(?,?,?,?) ON CONFLICT(session_id,record_type,record_key)
                       DO UPDATE SET record_json=excluded.record_json""",
                    [(session_id, *record) for record in graph_batch],
                )
            if state == "finalized":
                con.execute("DELETE FROM change_snapshot_finalization WHERE session_id=?", (session_id,))
                con.execute("DELETE FROM change_snapshot_graph_records WHERE session_id=?", (session_id,))
            con.execute(
                """INSERT INTO change_snapshot_cursor_replays(session_id,consumed_cursor_digest,recovery_cursor)
                   VALUES(?,?,?) ON CONFLICT(session_id) DO UPDATE SET
                   consumed_cursor_digest=excluded.consumed_cursor_digest,recovery_cursor=excluded.recovery_cursor""",
                (session_id, digest, next_cursor or ""),
            )
            con.commit()
        except Exception:
            if con.in_transaction:
                con.rollback()
            raise
    session = {"session_id": session_id, "canonical_root": stored_root, "worktree_id": stored_worktree,
               "snapshot_fingerprint": stored_fingerprint, "state": state,
               "sequence": sequence + 1, "payload": payload, "created_at": created,
               "updated_at": now, "expires_at": now + SESSION_TTL_SECONDS}
    session.update(replayed=False, recovery_cursor=next_cursor)
    return session, next_cursor


def mark_stale(database: Path | str, *, session_id: str, canonical_root: str) -> None:
    with closing(_connect(database)) as con:
        con.execute("BEGIN IMMEDIATE")
        con.execute(
            "UPDATE change_snapshot_sessions SET state='stale',cursor_digest='',updated_at=? "
            "WHERE session_id=? AND canonical_root=? AND state IN ('capturing','revalidating')",
            (time.time(), session_id, canonical_root),
        )
        con.execute("DELETE FROM change_snapshot_finalization WHERE session_id=?", (session_id,))
        con.execute("DELETE FROM change_snapshot_graph_records WHERE session_id=?", (session_id,))
        con.commit()


def cleanup_expired(database: Path | str, *, now: float | None = None, limit: int = 32) -> int:
    if type(limit) is not int or not 1 <= limit <= 256:
        raise ValueError("cleanup limit must be 1 through 256")
    with closing(_connect(database)) as con:
        cur = con.execute(
            "DELETE FROM change_snapshot_sessions WHERE session_id IN "
            "(SELECT session_id FROM change_snapshot_sessions WHERE expires_at<=? ORDER BY expires_at LIMIT ?)",
            (time.time() if now is None else now, limit),
        )
        return int(cur.rowcount)
