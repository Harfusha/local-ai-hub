from __future__ import annotations

import logging
import math
import random
import re
import shutil
import sqlite3
import stat
import time
import threading
import weakref
from contextlib import closing, contextmanager
from pathlib import Path
from typing import Any, Callable, Iterator, Literal, Mapping, Sequence, TypeVar, overload

from .monotonic_deadline import current_deadline


_LOGGER = logging.getLogger(__name__)
_MAX_DURABLE_SCHEMA_SQL_BYTES = 8192

T = TypeVar("T")


def sqlite_batches(items: Sequence[T]) -> Iterator[Sequence[T]]:
    """Bound dynamic SQL lists, including pairs, below legacy SQLite limits."""
    for offset in range(0, len(items), 250):
        yield items[offset:offset + 250]


class SQLiteChangeObserver:
    """Observe commits on one persistent, bounded, read-only SQLite connection."""

    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)
        self._lock = threading.Lock()
        self._connection: sqlite3.Connection | None = None
        self._finalizer: Any = None
        self._identity: tuple[int, int, int] | None = None
        self._data_version: int | None = None
        self._epoch = 0
        self._closed = False

    def _disconnect_locked(self) -> None:
        if self._finalizer is not None:
            try:
                self._finalizer()
            except sqlite3.Error:
                pass
        self._finalizer = None
        self._connection = None
        self._data_version = None

    def version(self) -> int | None:
        """Return a local monotonic epoch, or None when cache reuse is unsafe."""
        with self._lock:
            if self._closed:
                return None
            try:
                metadata = self.path.stat()
                identity = (metadata.st_dev, metadata.st_ino, metadata.st_ctime_ns)
                if identity != self._identity or self._connection is None:
                    self._disconnect_locked()
                    connection = connect_sqlite(
                        self.path,
                        timeout_seconds=0.05,
                        check_same_thread=False,
                        read_only=True,
                    )
                    self._connection = connection
                    self._finalizer = weakref.finalize(self, sqlite3.Connection.close, connection)
                    self._identity = identity
                    self._epoch += 1
                value = int(self._connection.execute("PRAGMA data_version").fetchone()[0])
                if self._data_version is not None and value != self._data_version:
                    self._epoch += 1
                self._data_version = value
                return self._epoch
            except (OSError, sqlite3.Error, ValueError, TypeError, IndexError):
                self._disconnect_locked()
                return None

    def close(self) -> None:
        with self._lock:
            self._closed = True
            self._disconnect_locked()


def is_busy_error(exc: BaseException) -> bool:
    """Return True only for transient SQLite lock/busy failures.

    Busy databases are healthy databases. Callers must not route these errors through
    corruption recovery/quarantine code because another process may simply own the WAL
    writer for a few milliseconds.
    """
    if not isinstance(exc, sqlite3.OperationalError):
        return False
    code = getattr(exc, "sqlite_errorcode", None)
    if code is not None:
        return type(code) is int and code > 0 and (code & 0xFF) in (
            sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED,
        )
    text = str(exc).lower()
    return "locked" in text or "busy" in text


def is_corruption_error(exc: BaseException) -> bool:
    """Only SQLite's corruption codes justify quarantining a database."""
    code = getattr(exc, "sqlite_errorcode", None)
    return isinstance(code, int) and (code & 0xFF) in (sqlite3.SQLITE_CORRUPT, sqlite3.SQLITE_NOTADB)


def connect_sqlite(
    path: Path | str,
    *,
    timeout_seconds: float = 5.0,
    isolation_level: str | None = "DEFERRED",
    row_factory: Any | None = None,
    read_only: bool = False,
    uri: bool = False,
    wal: bool = True,
    foreign_keys: bool = True,
    check_same_thread: bool = True,
) -> sqlite3.Connection:
    """Open a short-lived or long-lived SQLite connection with bounded lock waits and standard pragmas."""
    target: str | Path
    is_uri = bool(uri)
    if path == ":memory:":
        target = ":memory:"
        is_uri = False
    elif isinstance(path, str) and (path.startswith("file:") or is_uri):
        is_uri = True
        target = path
        if read_only and "mode=ro" not in target:
            sep = "&" if "?" in target else "?"
            target = f"{target}{sep}mode=ro"
    else:
        if isinstance(path, str) and "\0" in path:
            raise ValueError("database path contains embedded null byte")
        p = Path(path)
        if read_only:
            is_uri = True
            target = f"{p.resolve().as_uri()}?mode=ro"
        else:
            target = p

    try:
        val_timeout = float(timeout_seconds)
        if isinstance(timeout_seconds, bool) or not math.isfinite(val_timeout):
            timeout = 5.0
        else:
            timeout = max(0.001, val_timeout)
    except (TypeError, ValueError, OverflowError):
        timeout = 5.0

    deadline = current_deadline()
    if deadline is not None:
        deadline.check("SQLite connection")
        timeout = min(timeout, max(0.001, deadline.remaining_seconds))

    kwargs: dict[str, Any] = {
        "timeout": timeout,
        "isolation_level": isolation_level,
        "check_same_thread": check_same_thread,
    }
    if is_uri:
        kwargs["uri"] = True

    con: sqlite3.Connection = sqlite3.connect(target, **kwargs)

    try:
        if row_factory is not None:
            con.row_factory = row_factory
        con.execute(f"PRAGMA busy_timeout={max(1, int(timeout * 1000))}")
        if read_only:
            try:
                con.execute("PRAGMA query_only=ON")
            except sqlite3.OperationalError:
                pass
        if foreign_keys:
            try:
                con.execute("PRAGMA foreign_keys=ON")
            except sqlite3.OperationalError:
                pass
        try:
            con.execute("PRAGMA synchronous=NORMAL")
            con.execute("PRAGMA temp_store=MEMORY")
            con.execute("PRAGMA mmap_size=268435456")
            con.execute("PRAGMA cache_size=-64000")
        except sqlite3.OperationalError as exc:
            if not is_busy_error(exc):
                raise
        if wal and not read_only and target != ":memory:":
            try:
                initialize_wal(con)
            except sqlite3.OperationalError as exc:
                if not is_busy_error(exc):
                    raise
        return con
    except Exception:
        con.close()
        raise


def initialize_wal(con: sqlite3.Connection) -> None:
    """Enable WAL during cold initialization, never on every hot-path connection."""
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("PRAGMA synchronous=NORMAL")


def initialize_index_database(con: sqlite3.Connection) -> None:
    """Configure a new index before WAL creates its first page."""
    if con.execute("PRAGMA page_count").fetchone()[0] == 0:
        con.execute("PRAGMA auto_vacuum=INCREMENTAL")
    initialize_wal(con)


def quick_sanity_check(con: sqlite3.Connection) -> bool:
    """Fast integrity check (<1ms) testing that SQLite can read headers and schema version.

    Avoids full-table B-tree scans on multi-gigabyte files during cold process startup.
    """
    try:
        row = con.execute("PRAGMA schema_version").fetchone()
        return bool(row is not None)
    except Exception:
        return False


class DurableSchemaMismatchError(RuntimeError):
    """Durable database schema differs from this release; data stays preserved."""

    def __init__(
        self,
        database_path: Path | str,
        mismatches: list[str],
        backup_path: Path | None,
        backup_error: str = "",
    ) -> None:
        self.database_path = Path(database_path)
        self.mismatches = tuple(mismatches)
        self.backup_path = backup_path
        self.backup_error = backup_error
        self.recovery_required = True
        backup_detail = f"; backup={backup_path}" if backup_path else "; original database retained"
        if backup_error:
            backup_detail += f"; backup error={backup_error}"
        super().__init__(
            "durable database schema mismatch at "
            f"{self.database_path}; explicit recovery required; no migration applied"
            f"{backup_detail}: {'; '.join(mismatches)}"
        )


_BACKUP_PATTERNS = (
    re.compile(
        r"^(?P<base>.+?\.(?:sqlite3|sqlite|db))\.(?:schema-mismatch|path-migration(?:-target)?)-\d{19}\.sqlite3$",
        re.IGNORECASE,
    ),
    re.compile(
        r"^(?P<base>.+?\.(?:sqlite3|sqlite|db))\.migration-v0-v1-(?:\d{19}|[0-9a-f]{32})\.bak$",
        re.IGNORECASE,
    ),
)


def rotate_database_backups(
    directory: Path | str,
    *,
    prefix: str | None = None,
    max_copies: int = 3,
    max_age_seconds: float = 7 * 86400,
) -> list[Path]:
    """Prune excess or stale database backup files to prevent disk accumulation.

    Keeps at most ``max_copies`` newest snapshots per database series and removes
    snapshots older than ``max_age_seconds`` (default 7 days).
    """
    root = Path(directory)
    if not root.is_dir():
        return []

    error_counts: dict[tuple[str, str, int | None], int] = {}

    def record_error(operation: str, exc: OSError) -> None:
        key = (operation, type(exc).__name__, exc.errno)
        error_counts[key] = error_counts.get(key, 0) + 1

    def report_errors() -> None:
        if not error_counts:
            return
        total = sum(error_counts.values())
        details = "; ".join(
            f"operation={operation},count={count},exception_type={error_type},errno={error_number}"
            for (operation, error_type, error_number), count in sorted(error_counts.items())
        )
        _LOGGER.warning(
            "Database backup rotation encountered filesystem errors: "
            "operation=rotate_database_backups,error_count=%d,%s",
            total,
            details,
        )

    groups: dict[str, list[Path]] = {}
    now = time.time()

    try:
        entries = list(root.iterdir())
    except OSError as exc:
        record_error("scan", exc)
        report_errors()
        return []

    for entry in entries:
        name = entry.name
        # SQLite may be actively using any of these files beside its database.
        if name.endswith(("-wal", "-shm", "-journal")) or "-mj" in name:
            continue

        group_key: str | None = None
        for pat in _BACKUP_PATTERNS:
            m = pat.match(name)
            if m:
                candidate_key = m.group("base")
                if prefix is None or candidate_key == prefix:
                    group_key = candidate_key
                break

        if group_key is not None:
            try:
                metadata = entry.lstat()
            except OSError as exc:
                record_error("lstat", exc)
                continue
            if not stat.S_ISREG(metadata.st_mode):
                continue
            if getattr(metadata, "st_file_attributes", 0) & 0x400:
                continue
            groups.setdefault(group_key, []).append(entry)

    pruned: list[Path] = []
    for key, candidates in groups.items():
        try:
            candidates.sort(key=lambda p: (p.stat().st_mtime, p.name))
        except OSError as exc:
            record_error("sort_stat", exc)
            continue

        to_prune: set[Path] = set()

        if max_copies is not None and max_copies >= 0 and len(candidates) > max_copies:
            excess_count = len(candidates) - max_copies
            for p in candidates[:excess_count]:
                to_prune.add(p)

        if max_age_seconds is not None and max_age_seconds > 0:
            for p in candidates:
                try:
                    if (now - p.stat().st_mtime) > max_age_seconds:
                        to_prune.add(p)
                except OSError as exc:
                    record_error("age_stat", exc)

        for p in sorted(to_prune, key=lambda x: x.name):
            try:
                p.unlink(missing_ok=True)
                for ext in ("-wal", "-shm"):
                    sidecar = p.with_name(f"{p.name}{ext}")
                    if sidecar.exists():
                        try:
                            sidecar.unlink(missing_ok=True)
                        except OSError as exc:
                            record_error("unlink_sidecar", exc)
                pruned.append(p)
            except OSError as exc:
                record_error("unlink_snapshot", exc)

    report_errors()
    return pruned


def backup_durable_database(path: Path | str, *, purpose: str = "schema-mismatch") -> Path:
    """Create a consistent SQLite backup without changing the durable source."""
    source_path = Path(path)
    backup_path = source_path.with_name(
        f"{source_path.name}.{purpose}-{time.time_ns()}.sqlite3"
    )
    source = connect_sqlite(source_path, timeout_seconds=5.0, read_only=True)
    destination = connect_sqlite(backup_path, timeout_seconds=5.0, wal=True)
    try:
        source.backup(destination)
        check = destination.execute("PRAGMA quick_check").fetchone()
        if not check or str(check[0]).lower() != "ok":
            raise sqlite3.DatabaseError("schema recovery backup failed quick_check")
        destination.commit()
    except Exception:
        destination.close()
        source.close()
        backup_path.unlink(missing_ok=True)
        raise
    destination.close()
    source.close()
    try:
        rotate_database_backups(source_path.parent, prefix=source_path.name, max_copies=3)
    except Exception as exc:
        _LOGGER.warning(
            "Database backup rotation raised after snapshot creation: "
            "operation=rotate_database_backups,error_count=1,exception_type=%s,errno=%s",
            type(exc).__name__,
            getattr(exc, "errno", None),
        )
    return backup_path


class UnsupportedLegacyStateDatabase(sqlite3.DatabaseError):
    """Raised when an unmigrated legacy durable state file remains."""


def require_canonical_agent_state_database(state_dir: Path | str) -> Path:
    """Return canonical state path only when no unmigrated legacy state remains."""
    root = Path(state_dir)
    canonical = root / "agent_state.sqlite"
    legacy_paths = [
        root / name
        for name in ("agent_state.sqlite3", "leases.sqlite3", "agent_blackboard.sqlite3")
        if (root / name).exists()
    ]
    if legacy_paths:
        legacy = legacy_paths[0]
        raise UnsupportedLegacyStateDatabase(
            f"unsupported legacy durable state database: {legacy}; "
            f"recover or convert its contents offline before removing it; startup does not import legacy files; "
            f"canonical database: {canonical}"
        )
    if canonical.exists() and _is_readable_sqlite_database(canonical):
        return canonical
    return canonical


def _is_readable_sqlite_database(path: Path) -> bool:
    """Check SQLite's header and schema with a bounded, read-only probe."""
    try:
        with readonly_sqlite_connection(path) as con:
            con.execute("SELECT name FROM sqlite_master LIMIT 1").fetchone()
        return True
    except (OSError, sqlite3.Error, ValueError):
        return False


@contextmanager
def readonly_sqlite_connection(
    path: Path | str,
    *,
    timeout_seconds: float = 0.5,
    max_vm_steps: int | None = 250_000,
) -> Iterator[sqlite3.Connection]:
    """Inspect SQLite without creating WAL sidecars.

    The default VM-step budget bounds lightweight probes. Full database integrity
    checks can explicitly pass ``None`` to inspect every page.
    """
    database = Path(path)
    if not database.is_file():
        raise sqlite3.DatabaseError(f"not a regular SQLite file: {database}")
    with database.open("rb") as source:
        header = source.read(20)
    if len(header) != 20 or header[:16] != b"SQLite format 3\x00":
        raise sqlite3.DatabaseError(f"invalid SQLite database header: {database}")

    wal_path = Path(f"{database}-wal")
    shm_path = Path(f"{database}-shm")
    wal_exists = wal_path.exists()
    shm_exists = shm_path.exists()
    wal_mode = header[18] == 2 or header[19] == 2
    immutable = False
    if wal_mode:
        if wal_exists != shm_exists:
            raise sqlite3.DatabaseError(f"incomplete SQLite WAL sidecars: {database}")
        immutable = not wal_exists

    uri = f"{database.resolve().as_uri()}?mode=ro"
    if immutable:
        uri += "&immutable=1"
    connection = connect_sqlite(
        uri,
        uri=True,
        timeout_seconds=max(0.01, float(timeout_seconds)),
        read_only=True,
    )
    if max_vm_steps is not None:
        remaining_steps = [max(1, int(max_vm_steps))]

        def _limit_vm_steps() -> int:
            remaining_steps[0] -= 1000
            return int(remaining_steps[0] < 0)

        connection.set_progress_handler(_limit_vm_steps, 1000)
    try:
        yield connection
    finally:
        try:
            connection.set_progress_handler(None, 0)
        except sqlite3.Error:
            pass
        connection.close()


def validate_durable_schema(
    con: sqlite3.Connection,
    db_path: Path | str,
    expected_tables: Mapping[str, Sequence[str | tuple[Any, ...]]],
    *,
    complete_groups: tuple[tuple[str, ...], ...] = (),
    required_unique: Mapping[str, tuple[tuple[str, ...], ...]] | None = None,
    required_if_event_kinds: dict[str, tuple[str, ...]] | None = None,
    backup_on_mismatch: bool = True,
) -> None:
    """Fail closed on existing durable table drift, preserving a verified backup."""
    objects = {
        str(row[0]): (str(row[1]), "")
        for row in con.execute("SELECT name, type FROM sqlite_master")
        if not str(row[0]).startswith("sqlite_")
    }
    oversized_definitions: set[str] = set()
    expected_names = tuple(expected_tables)
    for batch in sqlite_batches(expected_names):
        placeholders = ",".join("?" for _ in batch)
        rows = con.execute(
            "SELECT name, type, CASE WHEN length(CAST(sql AS BLOB)) <= ? THEN sql END, "
            "length(CAST(sql AS BLOB)) FROM sqlite_master "
            f"WHERE name IN ({placeholders})",
            (_MAX_DURABLE_SCHEMA_SQL_BYTES, *batch),
        )
        for row in rows:
            name = str(row[0])
            object_type = str(row[1] or "")
            if row[3] is not None and int(row[3]) > _MAX_DURABLE_SCHEMA_SQL_BYTES:
                oversized_definitions.add(name)
            else:
                objects[name] = (object_type, str(row[2] or ""))
    existing = {name for name, (object_type, _sql) in objects.items() if object_type == "table"}
    mismatches: list[str] = []
    for group in complete_groups:
        present = set(group) & existing
        if present and present != set(group):
            missing = sorted(set(group) - existing)
            mismatches.append(f"incomplete durable table group; missing={','.join(missing)}")
    for table, expected_columns in expected_tables.items():
        object_info = objects.get(table)
        if table in oversized_definitions:
            mismatches.append(
                f"durable table definition exceeds {_MAX_DURABLE_SCHEMA_SQL_BYTES} bytes: {table}"
            )
            continue
        if object_info is not None and object_info[0] != "table":
            mismatches.append(
                f"unsupported durable schema object type for {table}: {object_info[0]}"
            )
            continue
        if (
            object_info is not None
            and object_info[1].lstrip().lower().startswith("create virtual table")
            and any(not isinstance(item, str) for item in expected_columns)
        ):
            mismatches.append(f"unsupported virtual durable table: {table}")
            continue
        if table not in existing:
            event_kinds = (required_if_event_kinds or {}).get(table, ())
            if event_kinds and "agent_events" in existing:
                predicate = " OR ".join("kind LIKE ?" for _ in event_kinds)
                found = con.execute(
                    f"SELECT 1 FROM agent_events WHERE {predicate} LIMIT 1",
                    tuple(event_kinds),
                ).fetchone()
                if found:
                    mismatches.append(
                        f"durable projection {table} is missing while related events remain"
                    )
            continue
        actual_info = list(con.execute(f"PRAGMA table_info({table})"))
        actual_names = [str(row[1]) for row in actual_info]
        expected_column_names = [str(item[0]) if not isinstance(item, str) else item for item in expected_columns]
        if actual_names != expected_column_names:
            mismatches.append(
                f"{table} columns differ; expected={expected_column_names}; actual={actual_names}"
            )
            continue
        for expected, actual in zip(expected_columns, actual_info):
            if isinstance(expected, str):
                continue
            name = str(expected[0])
            declared_type = str(expected[1]).upper() if len(expected) > 1 and expected[1] is not None else None
            not_null = expected[2] if len(expected) > 2 else None
            primary_key_order = expected[3] if len(expected) > 3 else None
            default_value = expected[4] if len(expected) > 4 else None
            differences: list[str] = []
            if declared_type is not None and str(actual[2]).upper() != declared_type:
                differences.append(f"type={actual[2]!r}, expected={declared_type!r}")
            if not_null is not None and int(actual[3]) != int(not_null):
                differences.append(f"notnull={actual[3]}, expected={not_null}")
            if primary_key_order is not None and int(actual[5]) != int(primary_key_order):
                differences.append(f"pk={actual[5]}, expected={primary_key_order}")
            if len(expected) > 4 and actual[4] != default_value:
                differences.append(f"default={actual[4]!r}, expected={default_value!r}")
            if differences:
                mismatches.append(f"{table}.{name} differs; " + "; ".join(differences))

    for table, unique_sets in (required_unique or {}).items():
        if table not in existing:
            continue
        actual_unique: set[tuple[str, ...]] = set()
        for index in con.execute(f"PRAGMA index_list({table})"):
            if not int(index[2]) or (len(index) > 4 and int(index[4])):
                continue
            columns = tuple(
                str(row[2])
                for row in con.execute(f"PRAGMA index_info({index[1]})")
            )
            actual_unique.add(columns)
        for columns in unique_sets:
            if tuple(columns) not in actual_unique:
                mismatches.append(f"{table} missing required unique constraint on {tuple(columns)}")
    if not mismatches:
        return

    con.close()
    backup_path: Path | None = None
    backup_error = ""
    if backup_on_mismatch:
        try:
            backup_path = backup_durable_database(db_path)
        except Exception as exc:
            backup_error = str(exc)
    raise DurableSchemaMismatchError(db_path, mismatches, backup_path, backup_error)


@overload
def retry_busy(
    operation: Callable[[], T], *, retries: int = 5, base_delay_seconds: float = 0.015,
    max_delay_seconds: float = 2.0, jitter: bool = True,
    fallback_degraded: Literal[False] = False, degraded_value: T | None = None,
) -> T: ...


@overload
def retry_busy(
    operation: Callable[[], T], *, retries: int = 5, base_delay_seconds: float = 0.015,
    max_delay_seconds: float = 2.0, jitter: bool = True,
    fallback_degraded: bool, degraded_value: T | None = None,
) -> T | dict[str, Any]: ...


def retry_busy(
    operation: Callable[[], T],
    *,
    retries: int = 5,
    base_delay_seconds: float = 0.015,
    max_delay_seconds: float = 2.0,
    jitter: bool = True,
    fallback_degraded: bool = False,
    degraded_value: T | None = None,
) -> T | dict[str, Any]:
    """Retry only transient lock/busy errors with an exponential backoff and jitter.

    If fallback_degraded is True and retries are exhausted due to lock/busy error,
    returns degraded_value if provided, or {"success": False, "degraded": True, "error": "database_locked"}.
    """
    attempts = max(1, int(retries))
    delay = max(0.0, float(base_delay_seconds))
    deadline = current_deadline()
    for attempt in range(attempts):
        if deadline is not None:
            deadline.check("SQLite retry")
        try:
            return operation()
        except Exception as exc:
            if not is_busy_error(exc):
                raise
            if attempt + 1 >= attempts:
                if fallback_degraded:
                    if degraded_value is not None:
                        return degraded_value
                    return {"success": False, "degraded": True, "error": "database_locked", "error_code": "database_locked"}
                raise
            if delay:
                backoff = min(max_delay_seconds, delay * (2 ** attempt))
                sleep_time = random.uniform(0.5 * backoff, backoff) if jitter else backoff
                if deadline is not None:
                    deadline.check("SQLite retry")
                    sleep_time = min(sleep_time, deadline.remaining_seconds)
                time.sleep(sleep_time)
    raise AssertionError("unreachable")


class BoundedWriteTransaction:
    """Control a bounded write transaction when callers need an early commit."""

    def __init__(
        self,
        con: sqlite3.Connection,
        *,
        max_duration_seconds: float | None,
        rollback_label: str,
        on_rollback_failure: Callable[[Exception], None] | None,
    ) -> None:
        self.con = con
        self.max_duration_seconds = max_duration_seconds
        self.rollback_label = rollback_label
        self.on_rollback_failure = on_rollback_failure
        self.started = time.monotonic()
        self.active = True

    def _rollback(self) -> None:
        if not self.active:
            return
        if bool(getattr(self.con, "in_transaction", True)):
            try:
                self.con.execute("ROLLBACK")
            except Exception as rollback_error:
                if self.on_rollback_failure is not None:
                    try:
                        self.on_rollback_failure(rollback_error)
                    except Exception:
                        _LOGGER.warning("%s rollback error handler failed", self.rollback_label)
                else:
                    _LOGGER.warning(
                        "%s rollback failed (%s)", self.rollback_label,
                        type(rollback_error).__name__,
                    )
        self.active = False

    def commit(self) -> None:
        if not self.active:
            raise RuntimeError("write transaction is no longer active")
        elapsed_seconds = time.monotonic() - self.started
        if self.max_duration_seconds is not None and elapsed_seconds > self.max_duration_seconds:
            self._rollback()
            raise TimeoutError(
                "SQLite write transaction exceeded its duration budget "
                f"({self.rollback_label}; elapsed_ms={round(elapsed_seconds * 1000)}; "
                f"budget_ms={round(self.max_duration_seconds * 1000)})"
            )
        try:
            self.con.execute("COMMIT")
        except BaseException:
            self._rollback()
            raise
        self.active = False

    def rollback(self) -> None:
        self._rollback()


def begin_write_transaction(
    con: sqlite3.Connection,
    *,
    max_duration_seconds: float | None = 5.0,
    rollback_label: str = "SQLite",
    on_rollback_failure: Callable[[Exception], None] | None = None,
) -> BoundedWriteTransaction:
    """Begin a write transaction. None skips the pre-commit elapsed-time check."""
    if bool(getattr(con, "in_transaction", False)):
        raise RuntimeError("begin_write_transaction requires an idle connection")
    budget = None
    if max_duration_seconds is not None:
        if isinstance(max_duration_seconds, bool):
            raise ValueError("max_duration_seconds must be finite and positive")
        try:
            budget = float(max_duration_seconds)
        except (TypeError, ValueError, OverflowError) as exc:
            raise ValueError("max_duration_seconds must be finite and positive") from exc
        if not math.isfinite(budget) or budget <= 0:
            raise ValueError("max_duration_seconds must be finite and positive")

    con.execute("BEGIN IMMEDIATE")
    return BoundedWriteTransaction(
        con,
        max_duration_seconds=budget,
        rollback_label=rollback_label,
        on_rollback_failure=on_rollback_failure,
    )


class SQLiteStatementTimeout(TimeoutError):
    """A statement was interrupted by the local SQL deadline."""


@contextmanager
def sqlite_statement_deadline(
    con: sqlite3.Connection, *, seconds: float,
) -> Iterator[None]:
    """Interrupt long SQLite statements; does not cancel a completed commit."""
    if isinstance(seconds, bool) or not math.isfinite(seconds) or seconds <= 0:
        raise ValueError("statement deadline must be finite and positive")
    deadline = time.monotonic() + seconds
    con.set_progress_handler(lambda: int(time.monotonic() >= deadline), 1000)
    try:
        yield
    except sqlite3.Error as exc:
        if getattr(exc, "sqlite_errorcode", None) == sqlite3.SQLITE_INTERRUPT and time.monotonic() >= deadline:
            raise SQLiteStatementTimeout("SQLite statement deadline exceeded") from exc
        raise
    finally:
        con.set_progress_handler(None, 0)


@contextmanager
def write_transaction(
    con: sqlite3.Connection,
    *,
    max_duration_seconds: float | None = 5.0,
    rollback_label: str = "SQLite",
    on_rollback_failure: Callable[[Exception], None] | None = None,
) -> Iterator[sqlite3.Connection]:
    """Run one write transaction, optionally checking elapsed time before commit."""
    transaction = begin_write_transaction(
        con,
        max_duration_seconds=max_duration_seconds,
        rollback_label=rollback_label,
        on_rollback_failure=on_rollback_failure,
    )
    try:
        yield con
        transaction.commit()
    except BaseException:
        transaction.rollback()
        raise


def incremental_vacuum(
    path: Path | str,
    *,
    pages: int = 100,
    freelist_threshold: int = 50,
    timeout_seconds: float = 5.0,
) -> dict[str, Any]:
    """Perform bounded incremental vacuum and freelist reclamation if freelist pages exceed threshold."""
    p = Path(path)
    if not p.exists():
        return {"success": False, "error": "file_not_found", "path": str(p)}
    timeout = max(0.1, float(timeout_seconds))
    deadline = time.monotonic() + timeout
    try:
        con = connect_sqlite(p, timeout_seconds=timeout)
        try:
            def set_remaining_busy_timeout() -> None:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise sqlite3.OperationalError("interrupted")
                con.execute(f"PRAGMA busy_timeout={max(1, int(remaining * 1000))}")

            set_remaining_busy_timeout()
            freelist_row = con.execute("PRAGMA freelist_count").fetchone()
            freelist_count = int(freelist_row[0]) if freelist_row else 0
            auto_vac_row = con.execute("PRAGMA auto_vacuum").fetchone()
            auto_vac = int(auto_vac_row[0]) if auto_vac_row else 0
            pages_freed = 0
            freelist_count_after = freelist_count
            if freelist_count >= freelist_threshold:
                set_remaining_busy_timeout()
                con.execute("BEGIN IMMEDIATE")
                try:
                    set_remaining_busy_timeout()
                    freelist_row = con.execute("PRAGMA freelist_count").fetchone()
                    freelist_count = int(freelist_row[0]) if freelist_row else 0
                    freelist_count_after = freelist_count
                    auto_vac_row = con.execute("PRAGMA auto_vacuum").fetchone()
                    auto_vac = int(auto_vac_row[0]) if auto_vac_row else 0
                    if freelist_count >= freelist_threshold and auto_vac == 2:
                        page_budget = max(1, int(pages))
                        con.set_progress_handler(lambda: int(time.monotonic() >= deadline), 1000)
                        try:
                            while pages_freed < page_budget:
                                set_remaining_busy_timeout()
                                con.execute(f"PRAGMA incremental_vacuum({page_budget - pages_freed})").fetchall()
                                set_remaining_busy_timeout()
                                after_row = con.execute("PRAGMA freelist_count").fetchone()
                                freelist_count_after = int(after_row[0]) if after_row else 0
                                reclaimed = max(0, freelist_count - freelist_count_after)
                                if reclaimed <= pages_freed:
                                    break
                                pages_freed = reclaimed
                                if pages_freed > page_budget:
                                    raise sqlite3.DatabaseError("incremental vacuum exceeded page budget")
                        finally:
                            con.set_progress_handler(None, 0)
                    elif freelist_count >= freelist_threshold:
                        set_remaining_busy_timeout()
                        con.execute("PRAGMA optimize")
                        set_remaining_busy_timeout()
                        after_row = con.execute("PRAGMA freelist_count").fetchone()
                        freelist_count_after = int(after_row[0]) if after_row else 0
                    con.commit()
                except BaseException:
                    con.rollback()
                    raise
            return {
                "success": True,
                "path": str(p),
                "freelist_count": freelist_count,
                "freelist_count_after": freelist_count_after,
                "auto_vacuum": auto_vac,
                "pages_freed": pages_freed,
                "vacuumed": pages_freed > 0,
            }
        finally:
            con.close()
    except Exception as exc:
        return {"success": False, "error": str(exc), "path": str(p)}


def compact_sqlite_database(
    path: Path | str,
    *,
    dry_run: bool = True,
    timeout_seconds: float = 300.0,
    offline_confirmed: bool = False,
) -> dict[str, Any]:
    """Safely compact an offline SQLite database and verify logical row counts.

    The caller must independently confirm that the owning service is offline.
    Dry-run mode is read-only and reports the freelist size as an upper bound.
    """
    if type(dry_run) is not bool or type(offline_confirmed) is not bool:
        return {"success": False, "error": "dry_run and offline_confirmed must be booleans"}
    if (isinstance(timeout_seconds, bool) or not isinstance(timeout_seconds, (int, float))
            or not math.isfinite(timeout_seconds) or not 1 <= timeout_seconds <= 3600):
        return {"success": False, "error": "timeout_seconds must be between 1 and 3600"}
    database = Path(path)
    if database.is_symlink() or not database.is_file():
        return {"success": False, "error": "database must be an existing regular file"}
    if not dry_run and not offline_confirmed:
        return {"success": False, "error": "offline_confirmation_required"}

    def physical_bytes() -> int:
        return sum(
            candidate.stat().st_size for candidate in (
                database, Path(str(database) + "-wal"), Path(str(database) + "-shm"),
            ) if candidate.exists() and not candidate.is_symlink()
        )

    def open_read_only() -> sqlite3.Connection:
        return connect_sqlite(database, timeout_seconds=5.0, read_only=True)

    def measure() -> dict[str, int]:
        with closing(open_read_only()) as connection:
            page_count = int(connection.execute("PRAGMA page_count").fetchone()[0])
            page_size = int(connection.execute("PRAGMA page_size").fetchone()[0])
            freelist_pages = int(connection.execute("PRAGMA freelist_count").fetchone()[0])
        return {
            "page_count": page_count,
            "page_size": page_size,
            "freelist_pages": freelist_pages,
            "physical_bytes": physical_bytes(),
        }

    try:
        before = measure()
    except sqlite3.DatabaseError as exc:
        return {"success": False, "error": type(exc).__name__, "path": str(database)}
    estimated_reclaimable = before["freelist_pages"] * before["page_size"]
    estimated_compacted = max(0, before["page_count"] - before["freelist_pages"]) * before["page_size"]
    free_disk_bytes = shutil.disk_usage(database.parent).free
    result: dict[str, Any] = {
        "success": True,
        "dry_run": dry_run,
        "path": str(database),
        "before": before,
        "estimated_reclaimable_bytes": estimated_reclaimable,
        "estimated_compacted_bytes": estimated_compacted,
        "free_disk_bytes": free_disk_bytes,
    }
    if dry_run:
        return result

    required_free_bytes = estimated_compacted * 2 + 64 * 1024 * 1024
    if free_disk_bytes < required_free_bytes:
        return {
            **result, "success": False, "error": "insufficient_disk_space",
            "required_free_bytes": required_free_bytes,
        }

    row_counts_before: dict[str, int] = {}
    connection: sqlite3.Connection | None = None
    deadline = time.monotonic() + float(timeout_seconds)
    try:
        connection = connect_sqlite(database, timeout_seconds=5.0)
        connection.execute("PRAGMA busy_timeout=5000")
        checkpoint = connection.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
        if checkpoint and int(checkpoint[0]) != 0:
            return {**result, "success": False, "error": "database_busy", "checkpoint": list(checkpoint)}
        table_names = [str(row[0]) for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
        )]
        for name in table_names:
            quoted = '"' + name.replace('"', '""') + '"'
            row_counts_before[name] = int(connection.execute(f"SELECT COUNT(*) FROM {quoted}").fetchone()[0])
        convert = int(connection.execute("PRAGMA auto_vacuum").fetchone()[0]) != 2
        if convert:
            if connection.execute("PRAGMA journal_mode=DELETE").fetchone()[0] != "delete":
                return {**result, "success": False, "error": "could_not_leave_wal_for_compaction"}
        try:
            if convert:
                connection.execute("PRAGMA auto_vacuum=INCREMENTAL")
            connection.set_progress_handler(lambda: int(time.monotonic() >= deadline), 1000)
            connection.execute("VACUUM")
        finally:
            connection.set_progress_handler(None, 0)
            if convert:
                initialize_wal(connection)
        checkpoint_after = connection.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
        if checkpoint_after and int(checkpoint_after[0]) != 0:
            return {
                **result, "success": False, "error": "post_vacuum_checkpoint_busy",
                "checkpoint": list(checkpoint_after), "row_counts_before": row_counts_before,
            }
    except (sqlite3.DatabaseError, OSError, RuntimeError) as exc:
        return {
            **result, "success": False, "error": type(exc).__name__,
            "row_counts_before": row_counts_before,
            "after": measure() if database.exists() else None,
        }
    finally:
        if connection is not None:
            connection.close()

    try:
        with closing(open_read_only()) as verify:
            integrity = str(verify.execute("PRAGMA integrity_check").fetchone()[0])
            auto_vacuum = int(verify.execute("PRAGMA auto_vacuum").fetchone()[0])
            journal_mode = str(verify.execute("PRAGMA journal_mode").fetchone()[0])
            row_counts_after = {
                name: int(verify.execute('SELECT COUNT(*) FROM "' + name.replace('"', '""') + '"').fetchone()[0])
                for name in table_names
            }
        after = measure()
    except sqlite3.DatabaseError as exc:
        return {
            **result, "success": False, "error": type(exc).__name__,
            "row_counts_before": row_counts_before,
            "after": measure() if database.exists() else None,
        }
    verified = integrity == "ok" and auto_vacuum == 2 and journal_mode == "wal" and row_counts_before == row_counts_after
    return {
        **result,
        "success": verified,
        "integrity_check": integrity,
        "row_counts_before": row_counts_before,
        "row_counts_after": row_counts_after,
        "after": after,
        "physical_bytes_released": max(0, before["physical_bytes"] - after["physical_bytes"]),
    }


def quick_check_io_error(status: str) -> bool:
    """SQLite may report an I/O failure in quick_check's result text."""
    match = re.search(r"\berror code\s*=\s*(\d+)\b", status, re.IGNORECASE)
    return bool(match and (int(match.group(1)) & 255) == sqlite3.SQLITE_IOERR)


def optimize_db(
    path: Path | str,
    *,
    wal_checkpoint: bool = True,
    vacuum: bool = False,
    quick_check: bool = True,
    incremental_vacuum_pages: int = 100,
    freelist_maintenance: bool = True,
    timeout_seconds: float = 5.0,
) -> dict[str, Any]:
    """Perform bounded maintenance on an SQLite database (WAL checkpoint truncate, pragma optimize, vacuum, freelist)."""
    p = Path(path)
    if not p.exists():
        return {"success": False, "error": "file_not_found", "path": str(p)}

    timeout = max(0.1, float(timeout_seconds))
    deadline = time.monotonic() + timeout
    result: dict[str, Any] = {
        "success": True,
        "path": str(p),
        "initial_size": p.stat().st_size if p.exists() else 0,
    }

    try:
        con = connect_sqlite(p, timeout_seconds=timeout)
        try:
            con.set_progress_handler(lambda: int(time.monotonic() >= deadline), 1000)
            con.execute(f"PRAGMA busy_timeout={int(timeout * 1000)}")
            if quick_check:
                check_row = con.execute("PRAGMA quick_check(1)").fetchone()
                status = str(check_row[0]) if check_row else "unknown"
                result["quick_check"] = status
                if status != "ok":
                    result["success"] = False
                    if quick_check_io_error(status):
                        result["quick_check_unavailable"] = True
                        result["error"] = f"sqlite_io_error: {status}"
                        _LOGGER.warning("SQLite quick_check unavailable for %s: %s", p.name, status)
                        return result
                    result["error"] = f"sqlite_corrupt: {status}"
                    _LOGGER.error("SQLite corruption detected in %s: %s", p.name, status)
            if wal_checkpoint:
                row = con.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
                if row:
                    result["wal_checkpoint"] = {
                        "busy": row[0],
                        "log_pages": row[1],
                        "checkpointed_pages": row[2],
                    }
            if freelist_maintenance:
                freelist_row = con.execute("PRAGMA freelist_count").fetchone()
                freelist_before = int(freelist_row[0]) if freelist_row else 0
                auto_vac_row = con.execute("PRAGMA auto_vacuum").fetchone()
                if auto_vac_row and int(auto_vac_row[0]) == 2 and freelist_before > 0:
                    con.executescript(f"PRAGMA incremental_vacuum({max(1, int(incremental_vacuum_pages))})")
                result["freelist_pages"] = freelist_before
            con.execute("PRAGMA optimize")
            if vacuum:
                con.execute("VACUUM")
        finally:
            con.close()
        result["final_size"] = p.stat().st_size if p.exists() else 0
        result["freed_bytes"] = max(0, result["initial_size"] - result["final_size"])
        return result
    except Exception as exc:
        if isinstance(exc, sqlite3.Error) and getattr(exc, "sqlite_errorcode", None) == sqlite3.SQLITE_INTERRUPT:
            return {"success": False, "timed_out": True, "error": "sqlite_maintenance_timeout", "path": str(p)}
        return {"success": False, "error": str(exc), "path": str(p)}


def wal_checkpoint_truncate(
    path: Path | str,
    *,
    timeout_seconds: float = 5.0,
) -> dict[str, Any]:
    """Explicitly checkpoint and truncate the WAL file for an SQLite database."""
    p = Path(path)
    if not p.exists():
        return {"success": False, "error": "file_not_found", "path": str(p)}
    wal_path = p.parent / f"{p.name}-wal"
    wal_size_before = wal_path.stat().st_size if wal_path.exists() else 0
    timeout = max(0.1, float(timeout_seconds))
    try:
        con = connect_sqlite(p, timeout_seconds=timeout)
        try:
            con.execute(f"PRAGMA busy_timeout={int(timeout * 1000)}")
            row = con.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
            busy = int(row[0]) if row else 0
            log_pages = int(row[1]) if row else 0
            checkpointed_pages = int(row[2]) if row else 0
        finally:
            con.close()
        wal_size_after = wal_path.stat().st_size if wal_path.exists() else 0
        return {
            "success": True,
            "path": str(p),
            "busy": busy,
            "log_pages": log_pages,
            "checkpointed_pages": checkpointed_pages,
            "wal_size_before": wal_size_before,
            "wal_size_after": wal_size_after,
            "bytes_reclaimed": max(0, wal_size_before - wal_size_after),
            "truncated": bool(wal_size_before > 0 and (wal_size_after < wal_size_before or wal_size_after == 0)),
        }
    except Exception as exc:
        return {"success": False, "error": str(exc), "path": str(p)}


def auto_checkpoint_wal(
    path: Path | str,
    *,
    max_wal_bytes: int = 10 * 1024 * 1024,
    timeout_seconds: float = 3.0,
) -> dict[str, Any]:
    """Conditionally checkpoint and truncate WAL only if WAL file size exceeds max_wal_bytes."""
    p = Path(path)
    if not p.exists():
        return {"success": False, "error": "file_not_found", "path": str(p)}
    wal_path = p.parent / f"{p.name}-wal"
    if not wal_path.exists():
        return {"success": True, "path": str(p), "triggered": False, "wal_size": 0}
    try:
        sz = wal_path.stat().st_size
        if sz >= max_wal_bytes:
            res = wal_checkpoint_truncate(p, timeout_seconds=timeout_seconds)
            res["triggered"] = True
            return res
        return {"success": True, "path": str(p), "triggered": False, "wal_size": sz}
    except Exception as exc:
        return {"success": False, "error": str(exc), "path": str(p)}


def clean_quarantined_files(
    state_dir: Path | str,
    *,
    max_age_seconds: float = 86400 * 7,
    remove_empty: bool = True,
) -> dict[str, Any]:
    """Prune abandoned .corrupt-* SQLite quarantine files in state_dir."""
    p_state = Path(state_dir)
    if not p_state.is_dir():
        return {"success": True, "pruned_count": 0, "pruned_bytes": 0, "files": []}

    now = time.time()
    pruned_count = 0
    pruned_bytes = 0
    pruned_files = []

    try:
        patterns = ("*.corrupt-*", "*.path-migration-*", "*.premerge-*", "*.schema-mismatch-*")
        seen: set[Path] = set()
        for pat in patterns:
            for p in p_state.glob(pat):
                if p in seen or not p.is_file():
                    continue
                seen.add(p)
                try:
                    st = p.stat()
                    age = now - st.st_mtime
                    is_empty = st.st_size == 0
                    if (remove_empty and is_empty) or age >= max_age_seconds:
                        size = st.st_size
                        p.unlink(missing_ok=True)
                        # Also unlink any associated WAL and SHM sidecars
                        for ext in ("-wal", "-shm"):
                            p.with_name(f"{p.name}{ext}").unlink(missing_ok=True)
                        pruned_count += 1
                        pruned_bytes += size
                        pruned_files.append(p.name)
                except Exception:
                    continue
    except Exception as exc:
        return {"success": False, "error": str(exc), "pruned_count": pruned_count, "pruned_bytes": pruned_bytes}

    return {
        "success": True,
        "pruned_count": pruned_count,
        "pruned_bytes": pruned_bytes,
        "files": pruned_files,
    }

