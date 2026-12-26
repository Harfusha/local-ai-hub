from __future__ import annotations

from .json_utils import dumps as json_dumps

import json
import hashlib
import math
import shutil
import sqlite3
import sys
import threading
import tempfile
import time
from collections import deque
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .sqlite_support import (
    connect_sqlite, initialize_wal, is_busy_error, is_corruption_error,
    retry_busy, quick_sanity_check, SQLiteStatementTimeout, sqlite_statement_deadline, write_transaction,
)


@dataclass
class BreakerState:
    failures: int = 0
    opened_at: float = 0.0
    half_open_probe: bool = False
    half_open_probe_since: float = 0.0
    probe_generation: int = 0
    recovery_successes: int = 0
    epoch: int = 0


@dataclass(frozen=True)
class CircuitBreakerAdmission:
    allowed: bool
    probe_generation: int | None = None
    epoch: int = 0

    def __bool__(self) -> bool:
        return self.allowed


def _safe_float(val: Any, default: float, min_val: float = 0.0) -> float:
    if val is None or isinstance(val, bool):
        return default
    try:
        f = float(val)
        if not math.isfinite(f):
            return default
        return max(min_val, f)
    except (ValueError, TypeError):
        return default


def _safe_int(val: Any, default: int, min_val: int = 0) -> int:
    if val is None or isinstance(val, bool):
        return default
    try:
        if isinstance(val, float) and not math.isfinite(val):
            return default
        i = int(val)
        return max(min_val, i)
    except (ValueError, TypeError, OverflowError):
        return default


class CircuitBreakerRegistry:
    """Small per-resource circuit breaker used around fragile local runtimes.

    It fails fast while a model/runtime is repeatedly unhealthy, then permits one
    half-open probe after cooldown. State is process-local by design: restart is a
    clean recovery boundary and persistent health history remains in telemetry.
    """

    def __init__(self, failure_threshold: int = 3, cooldown_seconds: float = 20.0, probe_timeout_seconds: float = 30.0, max_breakers: int = 256):
        if isinstance(failure_threshold, bool) or not isinstance(failure_threshold, int) or failure_threshold < 1:
            raise ValueError("failure_threshold must be a positive integer")
        if isinstance(max_breakers, bool) or not isinstance(max_breakers, int) or not 1 <= max_breakers <= 4096:
            raise ValueError("max_breakers must be an integer between 1 and 4096")
        for name, value in (("cooldown_seconds", cooldown_seconds), ("probe_timeout_seconds", probe_timeout_seconds)):
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ValueError(f"{name} must be finite and non-negative")
            try:
                finite_value = float(value)
            except OverflowError as exc:
                raise ValueError(f"{name} must be finite and non-negative") from exc
            if not math.isfinite(finite_value) or finite_value < 0:
                raise ValueError(f"{name} must be finite and non-negative")
        self.failure_threshold = max(1, int(failure_threshold))
        self.cooldown_seconds = max(0.01, float(cooldown_seconds))
        self.probe_timeout_seconds = max(0.01, float(probe_timeout_seconds))
        self.max_breakers = max(1, min(4096, int(max_breakers)))
        self._lock = threading.RLock()
        self._states: dict[str, BreakerState] = {}
        self._generation = 0

    @staticmethod
    def _clean_key(key: str) -> str:
        if not isinstance(key, str) or not key.strip() or len(key) > 512 or "\x00" in key:
            raise ValueError("circuit breaker key must be a non-empty string of at most 512 characters")
        return key.strip()

    def _next_generation_locked(self) -> int:
        self._generation += 1
        return self._generation

    def _get_or_create_locked(self, key: str, *, reclaim_healthy: bool = False) -> BreakerState | None:
        state = self._states.get(key)
        if state is None and reclaim_healthy and len(self._states) >= self.max_breakers:
            # Keep failures, open circuits and probes until they recover. Healthy
            # entries can be replaced because their admissions carry an epoch.
            victim = next((name for name, item in self._states.items()
                           if not item.failures and not item.opened_at and not item.half_open_probe), None)
            if victim is not None:
                del self._states[victim]
        if state is None and len(self._states) < self.max_breakers:
            state = BreakerState(epoch=self._next_generation_locked())
            self._states[key] = state
        return state

    def allow(self, key: str) -> CircuitBreakerAdmission:
        key = self._clean_key(key)
        now = time.monotonic()
        with self._lock:
            state = self._get_or_create_locked(key, reclaim_healthy=True)
            if state is None:
                # Unknown resources fail closed at capacity. Never evict an
                # open circuit or a live probe to admit a fresh resource name.
                return CircuitBreakerAdmission(False)
            if not state.opened_at:
                return CircuitBreakerAdmission(True, epoch=state.epoch)
            if now - state.opened_at < self.cooldown_seconds:
                return CircuitBreakerAdmission(False)
            if state.half_open_probe:
                # Auto-expire stale probe after timeout (prevents permanent lockdown)
                if now - state.half_open_probe_since > self.probe_timeout_seconds:
                    state.half_open_probe = False
                    state.recovery_successes = 0
                else:
                    return CircuitBreakerAdmission(False)
            state.half_open_probe = True
            state.half_open_probe_since = now
            state.probe_generation = self._next_generation_locked()
            return CircuitBreakerAdmission(True, state.probe_generation, state.epoch)

    def probe_generation(self, key: str) -> int:
        key = self._clean_key(key)
        with self._lock:
            state = self._states.get(key)
            return state.probe_generation if state is not None else 0

    def abandon_probe(self, key: str, *, probe_generation: int) -> None:
        """Release the admitted probe without recording a backend result."""
        key = self._clean_key(key)
        with self._lock:
            state = self._states.get(key)
            if state is not None and state.half_open_probe and state.probe_generation == probe_generation:
                state.half_open_probe = False
                state.half_open_probe_since = 0.0

    def success(self, key: str, *, probe_generation: int | None = None, required_successes: int = 1,
                admission_epoch: int | None = None) -> None:
        key = self._clean_key(key)
        if type(required_successes) is not int or not 1 <= required_successes <= 32:
            raise ValueError("required_successes must be an integer between 1 and 32")
        with self._lock:
            state = (self._states.get(key) if admission_epoch is not None or probe_generation is not None
                     else self._get_or_create_locked(key))
            if state is not None:
                if admission_epoch is not None and admission_epoch != state.epoch:
                    return
                if probe_generation is None and state.half_open_probe:
                    return
                if probe_generation is not None and (
                    state.probe_generation != probe_generation
                    or not state.half_open_probe
                    or time.monotonic() - state.half_open_probe_since > self.probe_timeout_seconds
                ):
                    return
                if probe_generation is not None:
                    state.recovery_successes += 1
                    if state.recovery_successes < required_successes:
                        state.half_open_probe = False
                        state.half_open_probe_since = 0.0
                        # The next bounded exclusive probe may run immediately;
                        # ordinary requests still cannot form a recovery wave.
                        state.opened_at = time.monotonic() - self.cooldown_seconds
                        if state.opened_at == 0:
                            state.opened_at = -1e-9
                        return
                # An expired probe may still report after this circuit recovers.
                self._states[key] = BreakerState(probe_generation=state.probe_generation, epoch=state.epoch)

    def failure(self, key: str, *, probe_generation: int | None = None, immediate: bool = False,
                admission_epoch: int | None = None) -> None:
        key = self._clean_key(key)
        if type(immediate) is not bool:
            raise ValueError("immediate must be a boolean")
        with self._lock:
            state = (self._states.get(key) if admission_epoch is not None or probe_generation is not None
                     else self._get_or_create_locked(key))
            if state is None:
                return
            if admission_epoch is not None and admission_epoch != state.epoch:
                return
            if probe_generation is None and state.half_open_probe:
                return
            if probe_generation is not None and (
                state.probe_generation != probe_generation
                or not state.half_open_probe
                or time.monotonic() - state.half_open_probe_since > self.probe_timeout_seconds
            ):
                return
            state.failures += 1
            state.epoch = self._next_generation_locked()
            if immediate:
                state.failures = max(state.failures, self.failure_threshold)
            state.recovery_successes = 0
            state.half_open_probe = False
            if state.failures >= self.failure_threshold:
                state.opened_at = time.monotonic()

    def status(self) -> dict[str, Any]:
        now = time.monotonic()
        with self._lock:
            return {
                key: {
                    "failures": state.failures,
                    "open": bool(state.opened_at and now - state.opened_at < self.cooldown_seconds),
                    "cooldown_remaining_seconds": round(max(0.0, self.cooldown_seconds - (now - state.opened_at)), 2) if state.opened_at else 0.0,
                    "half_open_probe": bool(state.half_open_probe and now - state.half_open_probe_since <= self.probe_timeout_seconds),
                    "recovery_successes": state.recovery_successes,
                }
                for key, state in self._states.items()
            }


class _IncompatibleRecoveryJournalSchema(sqlite3.DatabaseError):
    """Existing request journal cannot safely serve the current release schema."""


class RecoveryJournal:
    """Crash-safe metadata journal for in-progress high-level requests.

    Arbitrary Python callables cannot be replayed safely after a crash, so the
    journal intentionally does not pretend to resume them. Instead it makes
    abandoned requests explicit, lets watchdog/status diagnose them, and records
    clean completion/failure. Cached deterministic stages can be reused on retry.
    """

    @staticmethod
    def validate_request_id(request_id: Any) -> str:
        """Return a bounded visible-ASCII request ID or reject it before dispatch."""
        if (
            not isinstance(request_id, str)
            or not 1 <= len(request_id) <= 128
            or not request_id.isascii()
            or any(ord(char) < 0x21 or ord(char) > 0x7E for char in request_id)
        ):
            raise ValueError("request_id must be 1-128 visible ASCII characters without whitespace")
        return request_id

    def __init__(self, state_dir: Path, stale_seconds: int = 900):
        self.path = state_dir / "recovery.sqlite3"
        self.stale_seconds = max(30, int(stale_seconds))
        self._lock = threading.RLock()
        self._changed = threading.Condition(self._lock)
        self._active_requests: dict[str, threading.Thread] = {}
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._journal_unavailable_marker = self.path.with_suffix(".unavailable")
        self._journal_initialized_marker = self.path.with_suffix(".initialized")
        previously_initialized = self._journal_initialized_marker.is_file()
        database_missing = previously_initialized and not self.path.is_file()
        corruption_backup = any(self.path.parent.glob("recovery.corrupt-*.sqlite3"))
        unavailable_marker = self._journal_unavailable_marker.exists()
        self._journal_unavailable = (
            unavailable_marker
            or corruption_backup
            or database_missing
        )
        self._journal_unavailable_code = (
            "database_missing" if database_missing else
            "corruption_backup_present" if corruption_backup else
            "unavailable_marker_present" if unavailable_marker else None
        )
        self._journal_unavailable_reason: str | None = (
            "request journal database is missing" if database_missing else None
        )
        self._init_db()
        # A newly constructed journal belongs to a fresh hub process. No request can
        # legitimately still be executing at this point, so any prior "running" row
        # is an interrupted request rather than work to wait for.
        if not self._journal_unavailable:
            self.mark_interrupted_on_startup()
        self._pending_writes: deque[tuple[str, str, float, str, int, str, int]] = deque()
        self._pending_completions: dict[str, tuple[str, str, float, str, int, str, int]] = {}
        self._write_sequence = 0
        self._writer_running = False
        self._writer_closing = False
        self._writer_error: Exception | None = None
        self._writer_overflowed = False
        self._writer_thread: threading.Thread | None = None
        self._write_queue_capacity = 1024
        self._max_retained_completion_bytes = 8 * 1024 * 1024
        self._retained_completion_bytes = 0
        self._completion_reservations: dict[int, int] = {}
        self._in_flight_writes: dict[int, tuple[str, str, float, str, int, str, int]] = {}
        self._write_batch_interval = 0.1

    def _connect(self, *, timeout_seconds: float = 5.0) -> sqlite3.Connection:
        # All post-initialization access must fail instead of recreating an empty
        # journal if its durable file disappears. Schema creation uses the normal
        # create-capable path explicitly in _create_schema.
        uri = f"{self.path.resolve().as_uri()}?mode=rw"
        return connect_sqlite(uri, uri=True, timeout_seconds=timeout_seconds)

    def _connect_status(self) -> sqlite3.Connection:
        # Status must never create or change the journal.
        return connect_sqlite(self.path, read_only=True, timeout_seconds=0.05, wal=False)

    @property
    def available(self) -> bool:
        """Return journal write-path readiness without reading request rows."""
        with self._changed:
            try:
                journal_exists = self.path.is_file()
            except OSError:
                # Windows can reject stat under resource pressure. Fail closed
                # while keeping the health endpoint responsive.
                journal_exists = False
            return not (
                self._journal_unavailable
                or not journal_exists
                or self._writer_error is not None
                or self._writer_overflowed
                or self._writer_closing
            )

    _REQUIRED_REQUEST_COLUMNS = frozenset({
        "request_id", "action", "payload_fingerprint", "state",
        "created_at", "updated_at", "detail", "status_code", "response_json",
    })

    def _verify_existing_schema(self) -> None:
        if not self.path.exists():
            return
        def read_columns(path: Path, *, immutable: bool) -> set[str]:
            options = "mode=ro&immutable=1" if immutable else "mode=ro"
            uri = f"{path.resolve().as_uri()}?{options}"
            with closing(connect_sqlite(uri, uri=True, timeout_seconds=5.0, isolation_level=None, read_only=True)) as con:
                return {str(row[1]) for row in con.execute("PRAGMA table_info(requests)")}

        # immutable avoids SQLite updating original WAL shared-memory metadata.
        columns = read_columns(self.path, immutable=True)
        wal_path = Path(f"{self.path}-wal")
        try:
            has_wal = wal_path.is_file() and wal_path.stat().st_size > 0
        except OSError as exc:
            raise _IncompatibleRecoveryJournalSchema(
                "unable to safely inspect recovery journal WAL"
            ) from exc
        if columns != self._REQUIRED_REQUEST_COLUMNS and has_wal:
            # Schema creation or an upgrade may be committed only in WAL. Inspect a
            # private snapshot so SQLite can replay WAL without touching the durable
            # journal or its sidecars. Keep the temporary database under state_dir.
            try:
                with tempfile.TemporaryDirectory(
                    prefix=".recovery-schema-", dir=self.path.parent
                ) as temporary_dir:
                    snapshot = Path(temporary_dir) / self.path.name
                    shutil.copyfile(self.path, snapshot)
                    shutil.copyfile(wal_path, Path(f"{snapshot}-wal"))
                    columns = read_columns(snapshot, immutable=False)
            except (OSError, sqlite3.DatabaseError) as exc:
                raise _IncompatibleRecoveryJournalSchema(
                    "unable to safely verify recovery journal schema from WAL"
                ) from exc
        if columns != self._REQUIRED_REQUEST_COLUMNS:
            missing = self._REQUIRED_REQUEST_COLUMNS - columns
            extra = columns - self._REQUIRED_REQUEST_COLUMNS
            names = ", ".join(
                ([f"missing: {', '.join(sorted(missing))}"] if missing else [])
                + ([f"retired or unsupported: {', '.join(sorted(extra))}"] if extra else [])
            )
            raise _IncompatibleRecoveryJournalSchema(
                f"incompatible recovery journal schema; application updates do not migrate this journal, "
                f"and the original database is preserved ({names})"
            )

    def _create_schema(self) -> bool:
        # Inspect existing durable journal read-only before WAL setup or any DDL.
        self._verify_existing_schema()
        with closing(connect_sqlite(self.path, timeout_seconds=5.0)) as con:
            initialize_wal(con)
            con.execute("""CREATE TABLE IF NOT EXISTS requests (
                request_id TEXT PRIMARY KEY, action TEXT NOT NULL,
                payload_fingerprint TEXT NOT NULL DEFAULT '', state TEXT NOT NULL,
                created_at REAL NOT NULL, updated_at REAL NOT NULL, detail TEXT NOT NULL DEFAULT '',
                status_code INTEGER NOT NULL DEFAULT 0, response_json TEXT NOT NULL DEFAULT ''
            )""")
            con.execute("CREATE INDEX IF NOT EXISTS idx_recovery_state ON requests(state, updated_at)")
            con.execute("CREATE INDEX IF NOT EXISTS idx_recovery_updated ON requests(updated_at DESC)")
            con.commit()
        return True

    def _init_db(self) -> None:
        if self._journal_unavailable:
            return
        try:
            if not self._create_schema():
                # Never reinterpret or rewrite outcomes from an unsupported journal schema.
                self._journal_unavailable = True
                self._journal_unavailable_code = "schema_incompatible"
                try:
                    self._journal_unavailable_marker.touch(exist_ok=True)
                except OSError:
                    pass
                return
            with closing(self._connect()) as con:
                if not quick_sanity_check(con):
                    raise sqlite3.DatabaseError("recovery sanity check failed")
            if not self._journal_initialized_marker.is_file():
                try:
                    self._journal_initialized_marker.touch(exist_ok=True)
                except OSError:
                    self._journal_unavailable = True
                    self._journal_unavailable_code = "initialization_marker_failed"
                    self._journal_unavailable_reason = (
                        "request journal initialization marker could not be persisted"
                    )
        except _IncompatibleRecoveryJournalSchema as exc:
            self._journal_unavailable = True
            self._journal_unavailable_code = "schema_incompatible"
            self._journal_unavailable_reason = str(exc)
            try:
                self._journal_unavailable_marker.touch(exist_ok=True)
            except OSError:
                pass
        except sqlite3.DatabaseError as exc:
            # Lock contention is not corruption. Do not rename a valid journal just because
            # another process is finishing its final transaction during startup.
            if is_busy_error(exc):
                return
            if not is_corruption_error(exc):
                # Disk-full, I/O and permission errors do not establish corruption.
                # Preserve the journal and allow a fresh process to reopen it once
                # storage is healthy. Until then, refuse mutation dispatch.
                self._journal_unavailable = True
                self._journal_unavailable_code = "storage_unavailable"
                self._journal_unavailable_reason = "request journal storage is unavailable"
                return
            # Keep Hub startup available, but never claim a request after journal loss.
            self._journal_unavailable = True
            self._journal_unavailable_code = "database_corrupt"
            self._journal_unavailable_reason = "request journal is unavailable after corruption"
            try:
                self._journal_unavailable_marker.touch(exist_ok=True)
            except OSError:
                pass
            try: self.path.replace(self.path.with_suffix(f".corrupt-{int(time.time())}.sqlite3"))
            except OSError: pass

    @staticmethod
    def fingerprint_payload(payload: Any) -> str:
        encoded = json_dumps(payload, ensure_ascii=False, separators=(",", ":"), sort_keys=True, default=str)
        return hashlib.sha256(encoded.encode("utf-8")).hexdigest()

    @staticmethod
    def _decode_response(encoded: str) -> Any:
        if not encoded:
            return None
        try:
            return json.loads(encoded)
        except Exception:
            return None

    def begin(
        self,
        request_id: str,
        *,
        action: str,
        payload: Any,
    ) -> dict[str, Any]:
        """Atomically claim a request ID or return its recorded outcome."""
        request_id = self.validate_request_id(request_id)
        if not self.available:
            reason = getattr(self, "_journal_unavailable_reason", None) or "request journal is unavailable"
            raise sqlite3.DatabaseError(f"{reason}; refusing mutation dispatch")
        now = time.time()
        fingerprint = self.fingerprint_payload(payload)
        result: dict[str, Any] = {}
        with self._lock:
            def write() -> None:
                result.clear()
                with closing(self._connect()) as con:
                    with (
                        write_transaction(con, max_duration_seconds=None, rollback_label="recovery journal claim"),
                        sqlite_statement_deadline(con, seconds=5.0),
                    ):
                        row = con.execute(
                            "SELECT action,payload_fingerprint,state,status_code,response_json,updated_at "
                            "FROM requests WHERE request_id=?",
                            (request_id,),
                        ).fetchone()
                        if row is None:
                            con.execute(
                                "INSERT INTO requests(request_id,action,payload_fingerprint,state,created_at,updated_at,detail,status_code,response_json) "
                                "VALUES(?,?,?,'running',?,?,?,0,'')",
                                (request_id, action, fingerprint, now, now, ""),
                            )
                            result.update({
                                "claimed": True,
                                "state": "running",
                                "response": None,
                                "status_code": 0,
                                "payload_fingerprint": fingerprint,
                            })
                        elif row[0] != action or row[1] != fingerprint:
                            result.update({
                                "claimed": False,
                                "state": "conflict",
                                "error": "request id already belongs to a different operation or payload",
                            })
                        else:
                            response = self._decode_response(str(row[4] or ""))
                            state = str(row[2])
                            result.update({
                                "claimed": False,
                                "state": state,
                                "status_code": int(row[3] or 0),
                                "response": response,
                                "updated_at": float(row[5]),
                                "payload_fingerprint": str(row[1]),
                            })
                            if state == "abandoned" or (state in {"done", "failed"} and response is None):
                                result["outcome_unknown"] = True
            retry_busy(write, retries=2)
            if result.get("claimed") is True:
                self._active_requests[request_id] = threading.current_thread()
        pending = self._pending_completions.get(request_id)
        if pending is not None and result.get("state") == "running":
            result.update(self._completion_result(pending))
        return result

    @staticmethod
    def _completion_result(
        completion: tuple[str, str, float, str, int, str, int],
    ) -> dict[str, Any]:
        _request_id, state, updated_at, _detail, status_code, response_json, _sequence = completion
        response = RecoveryJournal._decode_response(response_json)
        result: dict[str, Any] = {
            "state": state,
            "status_code": status_code,
            "response": response,
            "updated_at": updated_at,
        }
        if state in {"done", "failed"} and response is None:
            result["outcome_unknown"] = True
        return result

    @staticmethod
    def _completion_retained_size(
        completion: tuple[str, str, float, str, int, str, int],
    ) -> int:
        request_id, state, _updated_at, detail, _status_code, response_json, _sequence = completion
        # Count Python string storage plus conservative tuple, queue and mapping
        # overhead. The queue, overlay and in-flight index share these string objects.
        return (
            sys.getsizeof(request_id)
            + sys.getsizeof(state)
            + sys.getsizeof(detail)
            + sys.getsizeof(response_json)
            + 512
        )

    @staticmethod
    def _same_completion(
        existing: tuple[Any, Any, Any, Any], state: str, detail: str, status_code: int, response_json: str,
    ) -> bool:
        old_state, old_detail, old_status, old_response = existing
        if str(old_state) != state or str(old_detail or "") != detail or int(old_status or 0) != status_code:
            return False
        if not old_response or not response_json:
            return not old_response and not response_json
        try:
            return json_dumps(json.loads(str(old_response)), sort_keys=True, separators=(",", ":")) == json_dumps(
                json.loads(response_json), sort_keys=True, separators=(",", ":"),
            )
        except (TypeError, ValueError):
            return False

    def finish(self, request_id: str, success: bool, detail: str = "", *, status_code: int = 200, response: Any = None) -> None:
        request_id = self.validate_request_id(request_id)
        response_json = ""
        if response is not None:
            try:
                encoded = json_dumps(response, ensure_ascii=False, separators=(",", ":"))
                # Responses should already be compact/artifact-backed. Avoid turning the
                # recovery journal into a second unbounded artifact store.
                if len(encoded.encode("utf-8")) <= 2_000_000:
                    response_json = encoded
            except Exception:
                response_json = ""
        detail = detail[:500]
        with self._changed:
            if self._writer_closing or self._writer_error is not None or self._writer_overflowed:
                self._journal_unavailable = True
                self._journal_unavailable_code = self._journal_unavailable_code or "writer_unavailable"
                self._journal_unavailable_reason = self._journal_unavailable_reason or (
                    "request journal writer is unavailable; refusing mutation dispatch"
                )
                self._changed.notify_all()
                return
            pending = self._pending_completions.get(request_id)
            if pending is not None:
                if self._same_completion(
                    (pending[1], pending[3], pending[4], pending[5]),
                    "done" if success else "failed", detail, int(status_code), response_json,
                ):
                    return
                raise ValueError("conflicting completion for request id")
            if request_id not in self._active_requests:
                # The writer may already have committed and removed the pending
                # entry. Never enqueue a second completion for a finished ID:
                # a conflict in the shared writer would disable unrelated work.
                with closing(self._connect_status()) as con:
                    row = con.execute(
                        "SELECT state,detail,status_code,response_json FROM requests WHERE request_id=?",
                        (request_id,),
                    ).fetchone()
                if row is not None and self._same_completion(
                    tuple(row), "done" if success else "failed", detail, int(status_code), response_json,
                ):
                    return
                raise ValueError("conflicting or unowned completion for request id")
            if len(self._pending_writes) >= self._write_queue_capacity:
                self._writer_overflowed = True
                self._journal_unavailable = True
                self._journal_unavailable_code = "completion_queue_full"
                self._journal_unavailable_reason = "request journal completion queue is full; refusing mutation dispatch"
                self._changed.notify_all()
                return
            self._write_sequence += 1
            completion = (
                request_id,
                "done" if success else "failed",
                time.time(),
                detail,
                int(status_code),
                response_json,
                self._write_sequence + 1,
            )
            retained_size = self._completion_retained_size(completion)
            if self._retained_completion_bytes + retained_size > self._max_retained_completion_bytes:
                self._writer_overflowed = True
                self._journal_unavailable = True
                self._journal_unavailable_code = "completion_budget_exceeded"
                self._journal_unavailable_reason = "request journal completion byte budget exceeded; refusing mutation dispatch"
                self._changed.notify_all()
                return
            self._write_sequence += 1
            self._completion_reservations[completion[6]] = retained_size
            self._retained_completion_bytes += retained_size
            self._pending_completions[request_id] = completion
            self._active_requests.pop(request_id, None)
            self._changed.notify_all()
            self._pending_writes.append(completion)
            if not self._writer_running:
                self._writer_running = True
                self._writer_thread = threading.Thread(
                    target=self._write_behind_loop,
                    name="recovery-journal-writer",
                    daemon=True,
                )
                self._writer_thread.start()

    def _write_completion_batch(
        self,
        batch: list[tuple[str, str, float, str, int, str, int]],
    ) -> None:
        # Deduplicate before splitting so the first completion wins across all
        # chunks, not just within a single transaction.
        first_by_request: dict[str, tuple[str, str, float, str, int, str, int]] = {}
        for completion in batch:
            first_by_request.setdefault(completion[0], completion)
        label = "recovery journal completion"

        def write(completions: list[tuple[str, str, float, str, int, str, int]]) -> None:
            with closing(self._connect(timeout_seconds=1.0)) as con:
                # Bound lock acquisition separately from SQL execution. This
                # timeout applies during connection/WAL initialization too.
                # A single durable completion must survive scheduler pauses.
                # SQLite lock acquisition remains bounded by _connect's timeout.
                # Larger batches retain the rollback-and-split budget.
                budget = None if len(completions) == 1 else 5.0
                with (
                    write_transaction(con, max_duration_seconds=budget, rollback_label=label),
                    sqlite_statement_deadline(con, seconds=3.0),
                ):
                    for request_id, state, updated_at, detail, status_code, response_json, _sequence in completions:
                        cursor = con.execute(
                            "UPDATE requests SET state=?, updated_at=?, detail=?, status_code=?, response_json=? "
                            "WHERE request_id=? AND state='running'",
                            (state, updated_at, detail, status_code, response_json, request_id),
                        )
                        if cursor.rowcount == 1:
                            continue
                        existing = con.execute(
                            "SELECT state,detail,status_code,response_json FROM requests WHERE request_id=?",
                            (request_id,),
                        ).fetchone()
                        if existing is None:
                            raise ValueError("request row missing during completion")
                        if str(existing[0]) == "running":
                            # Preserve the old fallback if a driver reports zero for
                            # the conditional update despite the row still being live.
                            cursor = con.execute(
                                "UPDATE requests SET state=?, updated_at=?, detail=?, status_code=?, response_json=? "
                                "WHERE request_id=? AND state='running'",
                                (state, updated_at, detail, status_code, response_json, request_id),
                            )
                            if cursor.rowcount != 1:
                                raise ValueError("conflicting completion for request id")
                            continue
                        try:
                            existing_response = (
                                json_dumps(
                                    json.loads(str(existing[3])),
                                    ensure_ascii=False,
                                    separators=(",", ":"),
                                    sort_keys=True,
                                )
                                if existing[3]
                                else ""
                            )
                            candidate_response = (
                                json_dumps(
                                    json.loads(response_json),
                                    ensure_ascii=False,
                                    separators=(",", ":"),
                                    sort_keys=True,
                                )
                                if response_json
                                else ""
                            )
                            same_response = existing_response == candidate_response
                        except (TypeError, ValueError):
                            same_response = False
                        if (
                            str(existing[0]) != state
                            or str(existing[1] or "") != detail
                            or int(existing[2] or 0) != status_code
                            or not same_response
                        ):
                            raise ValueError("conflicting completion for request id")

        def persist(completions: list[tuple[str, str, float, str, int, str, int]]) -> None:
            try:
                retry_busy(lambda: write(completions), retries=2)
            except TimeoutError as exc:
                # The bounded writer has already rolled this transaction back.
                # A single slow completion or any other failure still stops dispatch.
                timeout_prefix = f"SQLite write transaction exceeded its duration budget ({label};"
                if not isinstance(exc, SQLiteStatementTimeout) and not str(exc).startswith(timeout_prefix):
                    raise
                if len(completions) < 2:
                    raise
                middle = len(completions) // 2
                persist(completions[:middle])
                persist(completions[middle:])

        persist(list(first_by_request.values()))

    def _write_behind_loop(self) -> None:
        while True:
            with self._changed:
                if not self._pending_writes:
                    self._writer_running = False
                    self._writer_thread = None
                    self._changed.notify_all()
                    return
                deadline = time.monotonic() + self._write_batch_interval
                while not self._writer_closing and len(self._pending_writes) < self._write_queue_capacity:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        break
                    self._changed.wait(remaining)
                batch = [self._pending_writes.popleft() for _ in range(min(len(self._pending_writes), self._write_queue_capacity))]
                self._in_flight_writes.update({completion[6]: completion for completion in batch})
                self._changed.notify_all()
            try:
                self._write_completion_batch(batch)
            except Exception as exc:
                with self._changed:
                    self._writer_error = exc
                    self._journal_unavailable = True
                    self._journal_unavailable_code = "completion_write_failed"
                    self._journal_unavailable_reason = f"request journal completion write failed: {str(exc)[:160]}"
                    self._pending_writes.clear()
                    self._pending_completions.clear()
                    self._in_flight_writes.clear()
                    self._completion_reservations.clear()
                    self._retained_completion_bytes = 0
                    self._writer_running = False
                    self._writer_thread = None
                    self._changed.notify_all()
                batch.clear()
                return
            with self._changed:
                for completion in batch:
                    request_id = completion[0]
                    sequence = completion[6]
                    self._retained_completion_bytes -= self._completion_reservations.pop(sequence, 0)
                    self._in_flight_writes.pop(sequence, None)
                    pending = self._pending_completions.get(request_id)
                    if pending is not None and pending[6] == sequence:
                        self._pending_completions.pop(request_id, None)
                self._retained_completion_bytes = max(0, self._retained_completion_bytes)
                self._changed.notify_all()
            batch.clear()

    def close(self, timeout_seconds: float = 8.0) -> None:
        with self._changed:
            self._writer_closing = True
            thread = self._writer_thread
            if self._pending_writes and not self._writer_running and self._writer_error is None:
                self._writer_running = True
                thread = threading.Thread(
                    target=self._write_behind_loop,
                    name="recovery-journal-writer",
                    daemon=True,
                )
                self._writer_thread = thread
                thread.start()
            self._changed.notify_all()
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=max(0.0, float(timeout_seconds)))

    def lookup(
        self,
        request_id: str,
        *,
        action: str,
        payload_fingerprint: str,
    ) -> dict[str, Any] | None:
        request_id = self.validate_request_id(request_id)
        with self._lock, closing(self._connect()) as con:
            row = con.execute(
                "SELECT action,payload_fingerprint,state,status_code,response_json,updated_at FROM requests WHERE request_id=?",
                (request_id,),
            ).fetchone()
        if not row:
            return None
        if row[0] != action or row[1] != payload_fingerprint:
            return {"state": "conflict", "error": "request id already belongs to a different operation or payload"}
        response = self._decode_response(str(row[4] or ""))
        result = {"state": row[2], "status_code": int(row[3] or 0), "response": response, "updated_at": float(row[5])}
        pending = self._pending_completions.get(request_id) if row[2] == "running" else None
        if pending is not None:
            result.update(self._completion_result(pending))
        if row[2] == "abandoned" or (row[2] in {"done", "failed"} and response is None):
            if pending is None:
                result["outcome_unknown"] = True
        return result

    def lookup_metadata(
        self,
        request_id: str,
        *,
        action: str,
    ) -> dict[str, Any] | None:
        """Return journal state without response data for trusted trace reconciliation."""
        request_id = self.validate_request_id(request_id)
        with self._lock, closing(self._connect()) as con:
            row = con.execute(
                "SELECT action,state,status_code,response_json,updated_at FROM requests WHERE request_id=?",
                (request_id,),
            ).fetchone()
        if not row:
            return None
        if row[0] != action:
            return {"state": "conflict", "error": "request id already belongs to a different operation"}
        state = str(row[1])
        result = {"state": state, "status_code": int(row[2] or 0), "updated_at": float(row[4])}
        pending = self._pending_completions.get(request_id) if state == "running" else None
        if pending is not None:
            completion = self._completion_result(pending)
            result.update({key: completion[key] for key in ("state", "status_code", "updated_at")})
            result.pop("outcome_unknown", None)
            if completion.get("outcome_unknown"):
                result["outcome_unknown"] = True
        elif state == "abandoned" or (state in {"done", "failed"} and not row[3]):
            result["outcome_unknown"] = True
        return result

    def wait_for(
        self,
        request_id: str,
        *,
        action: str,
        timeout_seconds: float,
        payload_fingerprint: str,
    ) -> dict[str, Any] | None:
        """Wait briefly for active duplicate work, never re-executing it."""
        request_id = self.validate_request_id(request_id)
        deadline = time.monotonic() + max(0.0, float(timeout_seconds))
        with self._changed:
            while True:
                current = self.lookup(
                    request_id, action=action, payload_fingerprint=payload_fingerprint,
                )
                if current is None or current.get("state") != "running":
                    if current is None:
                        return None
                    return {
                        key: current[key]
                        for key in ("state", "status_code", "response", "outcome_unknown", "error")
                        if key in current
                    }
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return {key: current[key] for key in ("state", "status_code", "response", "outcome_unknown") if key in current}
                self._changed.wait(min(remaining, 0.05))

    def mark_interrupted_on_startup(self) -> int:
        with self._lock:
            changed = 0
            def write() -> None:
                nonlocal changed
                with closing(self._connect()) as con:
                    cur = con.execute(
                        "UPDATE requests SET state='abandoned', updated_at=?, detail='hub restarted before response completed' WHERE state='running'",
                        (time.time(),),
                    )
                    changed = int(cur.rowcount or 0)
                    con.commit()
            retry_busy(write, retries=2)
            return changed

    def mark_abandoned(self) -> int:
        cutoff = time.time() - self.stale_seconds
        with self._lock:
            # A long-running request may outlive the stale interval. Its
            # handler or queued completion still owns the durable claim.
            self._active_requests = {
                request_id: owner for request_id, owner in self._active_requests.items()
                if owner.is_alive()
            }
            protected = set(self._active_requests) | set(self._pending_completions)
            changed = 0
            def write() -> None:
                nonlocal changed
                with closing(self._connect()) as con:
                    con.execute("CREATE TEMP TABLE active_recovery_requests (request_id TEXT PRIMARY KEY)")
                    con.executemany("INSERT INTO active_recovery_requests VALUES (?)", ((key,) for key in protected))
                    cur = con.execute(
                        "UPDATE requests SET state='abandoned', updated_at=? WHERE state='running' AND updated_at<? "
                        "AND NOT EXISTS (SELECT 1 FROM active_recovery_requests active "
                        "WHERE active.request_id=requests.request_id)",
                        (time.time(), cutoff),
                    )
                    changed = int(cur.rowcount or 0)
                    con.commit()
            retry_busy(write, retries=2)
            return changed

    def status(self, limit: int = 20) -> dict[str, Any]:
        metadata = self._status_metadata()
        if not metadata["journal_available"]:
            return {"counts": {}, "recent": [], **metadata, "status_available": False}

        try:
            with closing(self._connect_status()) as con:
                counts = {row[0]: int(row[1]) for row in con.execute("SELECT state,COUNT(*) FROM requests GROUP BY state")}
                recent = [
                    {"request_id": r[0], "action": r[1], "state": r[2], "updated_at": r[3], "detail": r[4]}
                    for r in con.execute(
                        "SELECT request_id,action,state,updated_at,detail FROM requests ORDER BY updated_at DESC LIMIT ?",
                        (max(1, min(int(limit), 100)),),
                    )
                ]
        except sqlite3.DatabaseError as exc:
            # Status is observational. Never create or repair a journal here.
            try:
                missing = not self.path.is_file()
            except OSError:
                missing = True
            invalid_schema = any(label in str(exc).casefold() for label in (
                "no such table", "no such column",
            ))
            if missing or invalid_schema or is_corruption_error(exc):
                with self._changed:
                    self._journal_unavailable = True
                    self._journal_unavailable_code = "database_missing" if missing else "schema_or_storage_unavailable"
                    self._journal_unavailable_reason = (
                        "request journal is unavailable" if missing
                        else "request journal schema or storage is unavailable"
                    )
            return {
                "counts": {}, "recent": [], **self._status_metadata(),
                "status_available": False,
            }
        metadata = self._status_metadata()
        if not metadata["journal_available"]:
            counts = {}
            recent = []
        return {"counts": counts, "recent": recent, **metadata,
                "status_available": bool(metadata["journal_available"])}

    def _status_metadata(self) -> dict[str, Any]:
        with self._changed:
            available = self.available
            reason = self._journal_unavailable_reason
            if not available and not reason:
                reason = "request journal is unavailable"
            writer_error_type = type(self._writer_error).__name__ if self._writer_error is not None else None
            writer_pending = len(self._pending_writes)
            writer_in_flight = len(self._in_flight_writes)
        return {
            "journal_available": available,
            "journal_unavailable_reason": reason if not available else None,
            "journal_unavailable_code": getattr(self, "_journal_unavailable_code", None) if not available else None,
            "writer_error_type": writer_error_type,
            "writer_pending": writer_pending,
            "writer_in_flight": writer_in_flight,
        }

    def inventory(self, *, state: str = "", action: str = "", since_seconds: int = 0,
                  limit: int = 50, offset: int = 0, sort: str = "updated_at", descending: bool = True) -> dict[str, Any]:
        if not isinstance(state, str) or state not in {"", "running", "done", "failed", "abandoned"}:
            raise ValueError("invalid recovery journal state")
        if not isinstance(action, str) or len(action) > 128 or action != action.strip() or "\x00" in action:
            raise ValueError("invalid recovery journal action")
        if type(since_seconds) is not int or since_seconds not in (0, 3600, 86400, 604800, 2592000):
            raise ValueError("invalid recovery journal time filter")
        if type(limit) is not int or not 1 <= limit <= 100:
            raise ValueError("limit must be between 1 and 100")
        if type(offset) is not int or not 0 <= offset <= (1 << 31) - 1:
            raise ValueError("offset must be a non-negative 32-bit integer")
        if not isinstance(sort, str) or sort not in {"created_at", "updated_at", "state", "action"} or type(descending) is not bool:
            raise ValueError("invalid recovery journal sort")
        order = "DESC" if descending else "ASC"
        clauses: list[str] = []
        parameters: list[Any] = []
        if state:
            clauses.append("state=?")
            parameters.append(state)
        if action:
            clauses.append("action=?")
            parameters.append(action)
        if since_seconds:
            clauses.append("created_at>=?")
            parameters.append(time.time() - since_seconds)
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        with closing(self._connect()) as con:
            total = int(con.execute("SELECT COUNT(*) FROM requests" + where, parameters).fetchone()[0])
            rows = con.execute(
                f"SELECT request_id,action,state,created_at,updated_at,status_code,detail FROM requests{where} ORDER BY {sort} {order}, request_id {order} LIMIT ? OFFSET ?",
                (*parameters, limit, offset),
            ).fetchall()
        requests = [
            {"request_id": r[0], "action": r[1], "state": r[2], "created_at": r[3], "updated_at": r[4],
             "status_code": int(r[5]), "detail": r[6]}
            for r in rows
        ]
        next_offset = offset + len(requests) if offset + len(requests) < total else None
        return {"success": True, "requests": requests, "total": total, "offset": offset, "limit": limit,
                "has_more": next_offset is not None, "next_offset": next_offset}


class LatencyWindow:
    """Bounded rolling latency/failure window for adaptive decisions."""

    def __init__(self, size: int = 64):
        self._values: deque[tuple[float, bool]] = deque(maxlen=max(8, int(size)))
        self._lock = threading.Lock()

    def add(self, duration_ms: float, success: bool) -> None:
        with self._lock:
            self._values.append((float(duration_ms), bool(success)))

    def stats(self) -> dict[str, Any]:
        with self._lock:
            values = list(self._values)
        if not values:
            return {"count": 0, "avg_ms": 0.0, "failure_rate": 0.0}
        return {
            "count": len(values),
            "avg_ms": round(sum(x[0] for x in values) / len(values), 1),
            "failure_rate": round(sum(1 for x in values if not x[1]) / len(values), 4),
        }
