from __future__ import annotations

from .json_utils import dumps as json_dumps

import json
import math
import os
import re
import sqlite3
import threading
import time
import uuid
from concurrent.futures import Future
from contextvars import ContextVar
from .request_budget import (
    BudgetExceededError, ExecutionBudget, current_execution_budget, execution_budget_scope,
)
from contextlib import closing, contextmanager, nullcontext
from pathlib import Path
from typing import Any, Callable, Iterator

from .cache import stable_hash
from .job_progress import job_progress
from .sqlite_support import connect_sqlite, initialize_wal, retry_busy, write_transaction
from .process_utils import terminate_tree
from .scheduler import QueueFullError
from .request_budget import (
    RequestBudget, bind_request_budget, current_request_budget,
    reserve_child_request_budget, synchronize_request_budget,
)


_JOB_PROGRESS: ContextVar[Callable[[float, str], bool] | None] = ContextVar("async_job_progress", default=None)
_JOB_CANCELLED: ContextVar[Callable[[], bool] | None] = ContextVar("async_job_cancelled", default=None)
_JOB_ATTEMPT: ContextVar[tuple[str, int] | None] = ContextVar("async_job_attempt", default=None)
_ASYNC_JOB_MIGRATION_NOTE = "setup/update migrations do not convert async job data; database preserved"
_CANCEL_RECOVERY_GRACE_SECONDS = 120.0


def current_job_should_stop() -> bool:
    callback = _JOB_CANCELLED.get()
    return callback() if callback is not None else False


def capture_job_cancellation() -> Callable[[], bool] | None:
    """Capture the current job's stop callback for use in worker threads."""
    return _JOB_CANCELLED.get()


def report_job_progress(progress_percent: float, current_stage: str) -> bool:
    """Report from the executing job context; outside it this is a harmless no-op."""
    callback = _JOB_PROGRESS.get()
    return callback(progress_percent, current_stage) if callback is not None else False


class _NestedRequestBudgetRejected(RuntimeError):
    """Reject admission while rolling back both budget reservations."""


class _ResourceReleaseDeferred(Exception):
    def __init__(self, result: dict[str, Any]):
        super().__init__("resource release in progress")
        self.result = result


class AsyncJobManager:
    """Durable single-owner orchestration whose model calls use the scheduler."""

    ACTIONS = {"delegate", "reason", "review", "review_diff", "second_opinion", "compress", "route", "batch", "speculative_lint", "rag_index"}
    INFERENCE_ACTIONS = frozenset(ACTIONS - {"speculative_lint"})
    OPTIONAL_INFERENCE_ACTIONS = frozenset({"route", "compress"})
    DIRECT_INFERENCE_ACTIONS = frozenset({
        "embed", "rerank", "transcribe", "vision", "benchmark", "complete_code",
        "scaffold", "speculative_draft", "generate_tests", "solve", "eval_suite",
        "eval_drift", "rag_index", "preprocess_generation",
    })
    INFERENCE_ADMISSION_ACTIONS = INFERENCE_ACTIONS | DIRECT_INFERENCE_ACTIONS
    TERMINAL_STATES = frozenset({"done", "failed", "cancelled", "expired", "outcome_unknown"})
    REQUEST_ID_SUPPLIED_MARKER = "_async_request_id_supplied"
    EXECUTION_BUDGET_STATE = "_execution_budget_state"
    PARENT_BUDGET_ID = "_parent_execution_budget_id"
    REQUEST_BUDGET_FIELD = "_async_request_budget"
    RETIRED_TENANT_FIELDS = frozenset({"tenant", "tenant_id", "tenant_key", "tenant_scope"})
    TASK_VALIDATION_MAX_DEPTH = 16
    TASK_VALIDATION_MAX_ITEMS = 4096

    def __init__(
        self,
        config: dict[str, Any],
        scheduler: Any,
        artifacts: Any,
        executor: Callable[[str, dict[str, Any]], dict[str, Any]],
        debug_traces: Any | None = None,
        task_store: Any | None = None,
        telemetry: Any | None = None,
        execution_pool: Any | None = None,
    ):
        self.config = config
        cfg = config.get("async_jobs", {})
        self.enabled = bool(cfg.get("enabled", True))
        self.max_pending = max(1, int(cfg.get("max_pending", 64)))
        self.wait_max_seconds = max(1.0, min(3600.0, float(cfg.get("wait_max_seconds", 600))))
        self.lease_seconds = max(30.0, float(cfg.get("lease_seconds", 900)))
        self.result_ttl_seconds = max(60.0, float(cfg.get("result_ttl_seconds", 259200)))
        self.max_attempts = max(1, int(cfg.get("max_attempts", 2)))
        self.stats_max_items = max(1, min(256, int(cfg.get("stats_max_items", 32))))
        self.max_workers = max(1, int(cfg.get("max_workers", 16)))
        if execution_pool is not None:
            limits = getattr(execution_pool, "category_limits", {})
            io_limit = limits.get("io") if isinstance(limits, dict) else None
            if type(io_limit) is int and io_limit > 0:
                self.max_workers = min(self.max_workers, io_limit)
        self.max_dispatch_workers = max(1, int(cfg.get("max_dispatch_workers", 4)))
        self.scheduler, self.artifacts, self.executor, self.debug_traces = scheduler, artifacts, executor, debug_traces
        self.execution_pool = execution_pool
        self.task_store = task_store
        self.telemetry = telemetry
        self.path = Path(config["server"]["state_dir"]) / "async_jobs.sqlite3"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._progress_orphans_checked = False
        self._mode_transition_lock = threading.RLock()
        self._inference_admissions: set[str] = set()
        self._inference_admission_actions: dict[str, str] = {}
        self._inference_admission_job_ids: dict[str, str | None] = {}
        self._inference_condition = threading.Condition(self._lock)
        self._inference_drain_waiters: list[tuple[frozenset[str], Callable[[], Any]]] = []
        self._resource_release_tokens: set[str] = set()
        self._resource_release_workers: dict[str, threading.Thread] = {}
        self._resource_release_waiters: set[str] = set()
        self._inference_admission_actions_context: ContextVar[tuple[str, ...]] = ContextVar(
            f"async_job_inference_admission_actions_{id(self)}", default=()
        )
        self._events: dict[str, threading.Event] = {}
        self._delayed_dispatch: dict[str, threading.Timer] = {}
        self._dispatchers: set[Future[Any] | threading.Thread] = set()
        self._workers: set[Future[Any] | threading.Thread] = set()
        self._processes: dict[str, list[Any]] = {}
        self._shutdown = threading.Event()
        self._stats = {"submitted": 0, "coalesced": 0, "completed": 0, "failed": 0, "cancelled": 0, "recovered": 0, "expired": 0}
        self._initialized = False
        self._init_db()























    def _connect(self) -> sqlite3.Connection:
        # `_init_db` validates an existing schema before enabling WAL. Changing
        # journal mode on connect would mutate an unsupported database before
        # the fail-closed compatibility check can preserve it.
        return connect_sqlite(self.path, timeout_seconds=0.75, wal=False)

    def _connect_for_progress(self) -> sqlite3.Connection:
        # Progress is best-effort; it must not stall RAG work behind a busy writer.
        return connect_sqlite(self.path, timeout_seconds=0.05)

    def _connect_for_finalization(self) -> sqlite3.Connection:
        # Match the bounded writer-lock wait to the finalization transaction budget.
        return connect_sqlite(self.path, timeout_seconds=2.0)

    def _init_db(self) -> None:
        if self._initialized:
            return
        with self._lock:
            if self._initialized:
                return
            def _setup() -> None:
                with closing(self._connect()) as con:
                    expected_columns = [
                        "job_id", "action", "request_hash", "payload_json", "state", "result_json",
                        "artifact_id", "error", "lease_until", "attempts", "cancel_requested", "created_at",
                        "updated_at", "expires_at", "trace_id", "task_id", "dispatch_not_before",
                    ]
                    expected_progress_columns = [
                        "job_id", "attempt", "progress_percent", "current_stage", "updated_at",
                    ]
                    existing = {str(row[0]) for row in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                    if "async_jobs" in existing:
                        actual_columns = [str(row[1]) for row in con.execute("PRAGMA table_info(async_jobs)")]
                        if actual_columns != expected_columns:
                            raise RuntimeError(f"unsupported async_jobs schema; {_ASYNC_JOB_MIGRATION_NOTE}")
                        self._validate_persisted_contracts(con)
                    if "async_job_progress" in existing:
                        actual_progress_columns = [str(row[1]) for row in con.execute("PRAGMA table_info(async_job_progress)")]
                        if actual_progress_columns != expected_progress_columns:
                            raise RuntimeError(f"unsupported async_job_progress schema; {_ASYNC_JOB_MIGRATION_NOTE}")
                    initialize_wal(con)
                    with write_transaction(
                        con,
                        max_duration_seconds=5.0,
                        rollback_label="async job schema initialization",
                    ):
                        existing = {str(row[0]) for row in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                        if "async_jobs" in existing:
                            actual_columns = [str(row[1]) for row in con.execute("PRAGMA table_info(async_jobs)")]
                            if actual_columns != expected_columns:
                                raise RuntimeError(f"unsupported async_jobs schema; {_ASYNC_JOB_MIGRATION_NOTE}")
                        if "async_job_progress" in existing:
                            actual_progress_columns = [str(row[1]) for row in con.execute("PRAGMA table_info(async_job_progress)")]
                            if actual_progress_columns != expected_progress_columns:
                                raise RuntimeError(f"unsupported async_job_progress schema; {_ASYNC_JOB_MIGRATION_NOTE}")
                        con.execute("""CREATE TABLE IF NOT EXISTS async_jobs (
                            job_id TEXT PRIMARY KEY, action TEXT NOT NULL, request_hash TEXT NOT NULL,
                            payload_json TEXT NOT NULL, state TEXT NOT NULL, result_json TEXT NOT NULL DEFAULT '',
                            artifact_id TEXT NOT NULL DEFAULT '', error TEXT NOT NULL DEFAULT '', lease_until REAL NOT NULL DEFAULT 0,
                            attempts INTEGER NOT NULL DEFAULT 0, cancel_requested INTEGER NOT NULL DEFAULT 0,
                            created_at REAL NOT NULL, updated_at REAL NOT NULL, expires_at REAL NOT NULL,
                            trace_id TEXT NOT NULL DEFAULT '', task_id TEXT NOT NULL DEFAULT '',
                            dispatch_not_before REAL NOT NULL DEFAULT 0
                        )""")
                        con.execute("CREATE INDEX IF NOT EXISTS idx_async_jobs_state ON async_jobs(state, lease_until, expires_at)")
                        con.execute("CREATE INDEX IF NOT EXISTS idx_async_jobs_dispatch ON async_jobs(state, dispatch_not_before, expires_at)")
                        con.execute("""CREATE INDEX IF NOT EXISTS idx_async_jobs_terminal_expiry
                            ON async_jobs(state, expires_at)
                            WHERE state IN ('done','failed','cancelled','outcome_unknown')""")
                        con.execute("""CREATE INDEX IF NOT EXISTS idx_async_jobs_tombstone_purge
                            ON async_jobs(state, updated_at) WHERE state='expired'""")
                        # Additive metadata table preserves the exact durable job schema.
                        con.execute("""CREATE TABLE IF NOT EXISTS async_job_progress (
                            job_id TEXT PRIMARY KEY, attempt INTEGER NOT NULL,
                            progress_percent REAL NOT NULL DEFAULT 0, current_stage TEXT NOT NULL DEFAULT '',
                            updated_at REAL NOT NULL
                        )""")
                        con.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_async_jobs_active_dedupe ON async_jobs(request_hash) WHERE state IN ('queued','running')")
                        con.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_async_jobs_request_id ON async_jobs(json_extract(payload_json, '$.request_id')) WHERE json_valid(payload_json) AND json_type(payload_json, '$.request_id')='text' AND json_extract(payload_json, '$.request_id')<>''")
                        con.execute("CREATE INDEX IF NOT EXISTS idx_async_jobs_root_created ON async_jobs(json_extract(payload_json, '$.root'), created_at DESC, job_id DESC) WHERE json_valid(payload_json)")
            retry_busy(_setup, retries=5, base_delay_seconds=0.02)
            self._initialized = True

    @staticmethod
    def _reject_retired_fields(fields: dict[str, Any]) -> None:
        present = AsyncJobManager.RETIRED_TENANT_FIELDS.intersection(fields)
        if present:
            raise TypeError(f"retired async job field: {sorted(present)[0]}")
        if fields:
            raise TypeError(f"unexpected async job fields: {', '.join(sorted(fields))}")

    @staticmethod
    def _safe_payload(payload: dict[str, Any]) -> dict[str, Any]:
        present = AsyncJobManager.RETIRED_TENANT_FIELDS.intersection(payload)
        if present:
            raise ValueError(f"retired async job field: {sorted(present)[0]}")
        AsyncJobManager._validate_task_lists(payload)
        allowed = {
            "task", "context", "candidate", "complexity", "max_tokens", "tasks", "task_id", "root", "cwd", "path", "paths", "command", "model", "model_role", "profile",
            "repository_id", "session_id", "clone_id", "worktree_id", "branch",
            "instructions", "base", "staged", "mode", "diff", "diff_tokens", "consensus", "_async_job", "request_id",
            "workspace", "execution_budget", "phase", "focus", "preload_profile", "changed_paths", "repository_revision", "document_languages",
        }
        return {key: payload[key] for key in allowed if key in payload}

    @classmethod
    def _validate_task_lists(cls, payload: dict[str, Any]) -> None:
        pending = [(payload.get("tasks"), 0, frozenset())] if "tasks" in payload else []
        inspected = 0
        while pending:
            value, depth, ancestors = pending.pop()
            if depth > cls.TASK_VALIDATION_MAX_DEPTH:
                raise ValueError("async task list nesting exceeds supported limit")
            if not isinstance(value, (list, tuple)):
                continue
            identity = id(value)
            if identity in ancestors:
                raise ValueError("cyclic async task list is not supported")
            next_ancestors = ancestors | {identity}
            inspected += len(value)
            if inspected > cls.TASK_VALIDATION_MAX_ITEMS:
                raise ValueError("async task list exceeds supported item limit")
            for item in value:
                if isinstance(item, dict):
                    present = cls.RETIRED_TENANT_FIELDS.intersection(item)
                    if present:
                        raise ValueError(f"retired async job field: {sorted(present)[0]}")
                    if "tasks" in item:
                        pending.append((item["tasks"], depth + 1, next_ancestors))
                elif isinstance(item, (list, tuple)):
                    pending.append((item, depth + 1, next_ancestors))

    @classmethod
    def _validate_persisted_contracts(cls, con: sqlite3.Connection) -> None:
        for _job_id, payload_json, result_json in con.execute("SELECT job_id,payload_json,result_json FROM async_jobs"):
            for raw_value, validator in (
                (payload_json, cls._validate_persisted_payload_fields),
                (result_json, cls._validate_persisted_result_fields),
            ):
                raw = str(raw_value or "")
                if not raw:
                    continue
                try:
                    value = json.loads(raw)
                except (TypeError, ValueError):
                    continue
                validator(value)

    @classmethod
    def _validate_persisted_payload_fields(cls, value: Any) -> None:
        """Check only persisted API controls and declared nested batch tasks."""
        if not isinstance(value, dict):
            return
        present = cls.RETIRED_TENANT_FIELDS.intersection(value)
        if present:
            raise RuntimeError(f"retired tenant field in async job payload; {_ASYNC_JOB_MIGRATION_NOTE}")
        cls._validate_task_lists(value)

    @classmethod
    def _validate_persisted_result_fields(cls, value: Any) -> None:
        """Check result envelope fields; model and captured domain output stays opaque."""
        if not isinstance(value, dict):
            return
        if len(value) > cls.TASK_VALIDATION_MAX_ITEMS:
            raise RuntimeError("async result envelope exceeds supported field limit")
        pending = [value]
        inspected = 0
        while pending:
            envelope = pending.pop()
            present = cls.RETIRED_TENANT_FIELDS.intersection(envelope)
            if present:
                raise RuntimeError(f"retired tenant field in async result envelope; {_ASYNC_JOB_MIGRATION_NOTE}")
            if any(not isinstance(name, str) or len(name) > 4096 for name in envelope):
                raise RuntimeError("async result envelope contains unsupported field key")
            inspected += len(envelope)
            if inspected > cls.TASK_VALIDATION_MAX_ITEMS:
                raise RuntimeError("async result envelope exceeds supported field limit")
            for name in ("control", "metadata", "provenance"):
                nested = envelope.get(name)
                if isinstance(nested, dict):
                    pending.append(nested)

    @staticmethod
    def _request_id(payload: Any) -> str:
        try:
            value = json.loads(payload).get("request_id", "") if isinstance(payload, str) else payload.get("request_id", "")
        except Exception:
            return ""
        return value.strip() if isinstance(value, str) else ""

    @classmethod
    def _replay_request_id(cls, payload: Any) -> str:
        try:
            decoded = json.loads(payload) if isinstance(payload, str) else payload
        except Exception:
            return ""
        if not isinstance(decoded, dict) or decoded.get(cls.REQUEST_ID_SUPPLIED_MARKER) is not True:
            return ""
        return cls._request_id(decoded)

    def _can_replay_after_interruption(self, action: Any, payload: Any, attempts: int) -> bool:
        normalized_action = str(action or "").strip().lower()
        attempt_count = int(attempts or 0)
        if normalized_action == "rag_index":
            try:
                decoded = json.loads(payload) if isinstance(payload, str) else payload
            except Exception:
                return False
            if not isinstance(decoded, dict):
                return False
            root = decoded.get("root")
            workspace = decoded.get("workspace")
            try:
                previous_budget = ExecutionBudget.from_snapshot(
                    decoded.get(AsyncJobManager.EXECUTION_BUDGET_STATE),
                )
                no_provider_usage = previous_budget is not None and not any(
                    previous_budget.snapshot()["usage"].values()
                )
            except (TypeError, ValueError, OverflowError):
                no_provider_usage = False
            return (
                isinstance(root, str)
                and bool(root.strip())
                and os.path.isabs(root)
                and isinstance(workspace, str)
                and bool(workspace.strip())
                and no_provider_usage
                and 0 < attempt_count < self.max_attempts
            )
        return (
            normalized_action in {"delegate", "reason", "review", "review_diff", "second_opinion", "compress", "route", "batch"}
            and bool(self._replay_request_id(payload))
            and 0 < attempt_count < self.max_attempts
        )

    def _result_artifact_available(self, artifact_id: str) -> bool:
        artifact_id = str(artifact_id or "").strip()
        if not artifact_id:
            return False
        getter = getattr(self.artifacts, "get", None)
        if not callable(getter):
            return True
        try:
            artifact = getter(artifact_id, offset=0, max_chars=256)
        except Exception:
            return False
        return isinstance(artifact, dict) and bool(artifact.get("success"))

    def _read_done_result(self, artifact_id: str, result_json: str) -> tuple[dict[str, Any] | None, str]:
        """Use the same publication contract for result, status and submit replay."""
        try:
            value = json.loads(result_json)
        except (ValueError, TypeError, RecursionError):
            value = None
        if not isinstance(value, dict) or value.get("success") is not True:
            return None, "async job result payload unavailable"
        return value, ""

    def _event(self, job_id: str) -> threading.Event:
        with self._lock:
            return self._events.setdefault(job_id, threading.Event())

    @staticmethod
    def _admission(state: str, reason: str, *, retryable: bool, queue_age_ms: float | None = None) -> dict[str, Any]:
        data = {"state": state, "reason": reason, "retryable": bool(retryable)}
        if queue_age_ms is not None:
            data["queue_age_ms"] = max(0.0, round(queue_age_ms, 1))
        return data

    @staticmethod
    def _queue_age_ms(state: str, attempts: int, age_ms: float) -> float | None:
        # created_at identifies the first enqueue only. Retries reuse the row.
        return age_ms if state == "queued" and attempts == 0 else None

    def _resource_admission(self) -> dict[str, Any]:
        provider = getattr(self.scheduler, "resource_status", None) or getattr(self.scheduler, "_resource_status", None)
        resource: dict[str, Any] = {}
        telemetry_error = "sample_unavailable" if not callable(provider) else None
        if callable(provider):
            try:
                value = provider()
                if isinstance(value, dict):
                    resource = value
                else:
                    telemetry_error = "sample_invalid"
            except Exception:
                telemetry_error = "sample_failed"
        pressure_value = resource.get("pressure_level")
        pressure = pressure_value.strip().lower() if isinstance(pressure_value, str) else "unknown"
        factor_value = resource.get("context_budget_factor", 1.0)
        factor: float | None = None
        factor_valid = False
        if isinstance(factor_value, (int, float)) and not isinstance(factor_value, bool):
            try:
                candidate_factor = float(factor_value)
                factor_valid = math.isfinite(candidate_factor) and 0.0 <= candidate_factor <= 1.0
                if factor_valid:
                    factor = candidate_factor
            except (OverflowError, ValueError):
                pass
        def measured_number(key: str) -> float | None:
            if key not in {"sample_timestamp", "sample_age_seconds"} and resource.get("available") is not True:
                return None
            value = resource.get(key)
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                try:
                    return float(value) if math.isfinite(value) else None
                except OverflowError:
                    return None
            return None

        throttle_background = resource.get("throttle_background", False)
        # Capture the exact provider response used above, never a second sample.
        sample = {
            "provider": (getattr(provider, "__qualname__", type(provider).__name__)[:256]
                         if callable(provider) else None),
            "observed_at": time.time(),
            "available": resource.get("available") if type(resource.get("available")) is bool else None,
            "telemetry_error": resource.get("telemetry_error") if isinstance(resource.get("telemetry_error"), str) and resource.get("telemetry_error") in {
                "sample_failed", "sample_wait_timeout", "sample_pending", "sample_start_failed",
                "sample_invalid", "sample_unavailable",
            } else telemetry_error,
            "measurement_basis": resource.get("policy_measurement_basis") if isinstance(resource.get("policy_measurement_basis"), str) and resource.get("policy_measurement_basis") in {
                "dedicated_observed", "shared_unified_observed", "unmeasured",
            } else None,
            "sample_timestamp": measured_number("sample_timestamp"),
            "sample_age_seconds": measured_number("sample_age_seconds"),
            "pressure_level": pressure if pressure in {"nominal", "moderate", "high", "critical", "unknown"} else "other",
            "throttle_background": throttle_background if type(throttle_background) is bool else None,
            "context_budget_factor": factor,
            "measured_basis": {key: measured_number(key) for key in (
                "vram_total_mb", "vram_used_mb", "vram_available_mb", "vram_used_pct",
                "unified_memory_mb", "unified_memory_used_mb", "unified_memory_available_mb",
                "policy_pressure_pct", "policy_headroom_mb",
            )},
        }
        if resource.get("available") is not True or telemetry_error is not None or bool(resource.get("telemetry_error")):
            return {**self._admission("degraded", "resource_telemetry_unavailable", retryable=False), "pressure_level": pressure, "context_budget_factor": factor, "resource_sample": sample}
        if (
            pressure not in {"nominal", "moderate", "high", "critical"}
            or not factor_valid
            or ("throttle_background" in resource and type(resource.get("throttle_background")) is not bool)
        ):
            return {**self._admission("rejected", "resource_telemetry_invalid", retryable=True), "pressure_level": pressure, "context_budget_factor": factor, "resource_sample": sample}
        if pressure == "critical" or (pressure == "high" and resource.get("throttle_background") is True):
            return {**self._admission("rejected", "resource_pressure", retryable=True), "pressure_level": pressure, "context_budget_factor": factor, "resource_sample": sample}
        if pressure in {"moderate", "high"} or (factor is not None and factor < 1.0):
            return {**self._admission("degraded", "resource_pressure", retryable=False), "pressure_level": pressure, "context_budget_factor": factor, "resource_sample": sample}
        return {**self._admission("accepted", "capacity_available", retryable=False), "resource_sample": sample}

    @staticmethod
    def _operational_mode_api() -> tuple[Callable[..., Any] | None, Callable[..., Any] | None]:
        loader = globals().get("load_operational_mode")
        gate_error = globals().get("operational_mode_gate_error")
        if callable(loader):
            return loader, gate_error if callable(gate_error) else None
        try:
            from importlib import import_module

            module = import_module(".operational_mode", package=__package__)
        except Exception:
            return None, None
        loader = getattr(module, "load_operational_mode", None)
        gate_error = getattr(module, "operational_mode_gate_error", None)
        return (
            loader if callable(loader) else None,
            gate_error if callable(gate_error) else None,
        )

    def _operational_mode_snapshot(self) -> dict[str, Any]:
        loader, gate_error = self._operational_mode_api()
        try:
            if not callable(loader):
                raise RuntimeError("operational mode loader is not available")
            snapshot = loader(self.path.parent)
        except Exception as exc:
            return self._normalize_operational_mode_snapshot(None, gate_error, error=str(exc))
        return self._normalize_operational_mode_snapshot(snapshot, gate_error)

    @staticmethod
    def _normalize_operational_mode_snapshot(
        snapshot: Any,
        gate_error: Callable[..., Any] | None,
        *,
        error: str = "",
    ) -> dict[str, Any]:
        try:
            mode = str(getattr(snapshot, "mode", "") or "").strip().lower()
            revision = max(0, int(getattr(snapshot, "revision", 0) or 0))
            degraded = bool(getattr(snapshot, "degraded", False))
            error = error or str(getattr(snapshot, "error", "") or "")[:240]
        except Exception as exc:
            mode, revision, degraded = "maintenance", -1, True
            error = str(exc)[:240]
        if mode not in {"active", "gaming", "maintenance", "preprocessing"}:
            mode, degraded = "maintenance", True
        if degraded:
            mode = "maintenance"
        return {
            "mode": mode,
            "revision": revision,
            "degraded": degraded,
            "error": error,
            "snapshot": snapshot,
            "gate_error": gate_error,
        }

    def on_operational_mode_changed(self, snapshot: Any) -> dict[str, Any]:
        """Cancel blocked jobs and report whether inference is still in flight.

        A cancellation request is not a completion receipt. Callers must defer model
        unload while ``inference_active`` is true and must not claim models unloaded
        from this callback alone.
        """
        _, gate_error = self._operational_mode_api()
        normalized = self._normalize_operational_mode_snapshot(snapshot, gate_error)
        with self._mode_transition_lock:
            return self._cancel_jobs_blocked_by_mode(normalized)

    @contextmanager
    def operational_mode_change_guard(self):
        """Serialize mode persistence and cancellation against executor admission."""
        with self._mode_transition_lock:
            yield

    def begin_resource_release(self) -> str:
        """Reserve accelerator ownership until every bounded release worker exits."""
        token = uuid.uuid4().hex
        with self._mode_transition_lock, self._lock:
            if self._shutdown.is_set():
                raise RuntimeError("async job manager is closing")
            self._resource_release_tokens.add(token)
        return token

    def register_resource_release_worker(
        self, token: str, worker: threading.Thread
    ) -> bool:
        with self._lock:
            if self._shutdown.is_set() or str(token) not in self._resource_release_tokens:
                return False
            self._resource_release_workers[str(token)] = worker
            return True

    def end_resource_release(self, token: str) -> None:
        """Release ownership and wake queued jobs only after the final cleanup exits."""
        with self._mode_transition_lock, self._lock:
            token = str(token)
            if token not in self._resource_release_tokens:
                return
            self._resource_release_tokens.remove(token)
            self._resource_release_workers.pop(token, None)
            if self._resource_release_tokens:
                return
            waiters = sorted(self._resource_release_waiters)
            self._resource_release_waiters.clear()
        if not waiters:
            self._dispatch_next_queued()
            return
        for job_id in waiters:
            self._reset_event_for_resume(job_id)
            self._dispatch_background(job_id)

    def resource_release_active(self) -> bool:
        with self._lock:
            return bool(self._resource_release_tokens)

    def wait_for_inference_actions(self, actions: set[str] | frozenset[str], timeout_seconds: float) -> bool:
        """Wait until direct HTTP admissions for the named actions have exited."""
        wanted = frozenset(str(action) for action in actions)
        deadline = time.monotonic() + max(0.0, float(timeout_seconds))
        with self._inference_condition:
            while any(
                token in self._inference_admissions and action in wanted
                for token, action in self._inference_admission_actions.items()
            ):
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return False
                self._inference_condition.wait(remaining)
            return True

    def when_inference_actions_drained(
        self, actions: set[str] | frozenset[str], callback: Callable[[], Any]
    ) -> None:
        """Run callback after direct HTTP admissions for the named actions exit."""
        wanted = frozenset(str(action) for action in actions)
        with self._inference_condition:
            if any(
                token in self._inference_admissions and action in wanted
                for token, action in self._inference_admission_actions.items()
            ):
                self._inference_drain_waiters.append((wanted, callback))
                return
        callback()

    def inference_actions_active(self, *, exclude_actions: set[str] | frozenset[str] = frozenset()) -> bool:
        """Return active inference ownership, optionally excluding a completed direct action."""
        excluded = {str(action) for action in exclude_actions}
        with self._lock:
            if any(
                action not in excluded
                for token, action in self._inference_admission_actions.items()
                if token in self._inference_admissions
            ):
                return True
        inference_actions = sorted(set(self.INFERENCE_ACTIONS) - excluded)
        if not inference_actions:
            return False
        placeholders = ",".join("?" for _ in inference_actions)
        with closing(self._connect()) as con:
            active_jobs = int(
                con.execute(
                    f"SELECT COUNT(*) FROM async_jobs WHERE state='running' AND action IN ({placeholders})",
                    inference_actions,
                ).fetchone()[0]
            )
        return active_jobs > 0

    def active_task_operation_count(self, task_id: str) -> int | None:
        """Count queued or running jobs explicitly bound to a task."""
        if type(task_id) is not str or not task_id.strip():
            return 0
        try:
            with closing(self._connect()) as con:
                row = con.execute(
                    "SELECT COUNT(*) FROM async_jobs WHERE task_id=? AND state IN ('queued','running')",
                    (task_id,),
                ).fetchone()
        except sqlite3.Error:
            return None
        return max(0, int(row[0] or 0))

    def _reset_event_for_resume(self, job_id: str) -> None:
        event = self._event(str(job_id))
        event.clear()
        with closing(self._connect()) as con:
            row = con.execute(
                "SELECT state FROM async_jobs WHERE job_id=?", (str(job_id),)
            ).fetchone()
        if row and str(row[0]) in self.TERMINAL_STATES:
            event.set()

    def _defer_until_resource_release_finishes(self, job_id: str) -> None:
        should_dispatch = False
        with self._mode_transition_lock, self._lock:
            if self._shutdown.is_set():
                return
            if self._resource_release_tokens:
                self._resource_release_waiters.add(str(job_id))
            else:
                should_dispatch = True
        if should_dispatch:
            self._reset_event_for_resume(str(job_id))
            self._dispatch_background(str(job_id))

    @contextmanager
    def inference_admission(
        self, action: str, *, job_id: str | None = None
    ) -> Iterator[dict[str, Any] | None]:
        """Admit work under the mode lock, then track it without holding that lock."""
        action = str(action).strip().lower()
        active_token: str | None = None
        context_token = None
        rejection: dict[str, Any] | None = None
        with self._mode_transition_lock:
            snapshot = self._operational_mode_snapshot()
            with self._lock:
                release_in_progress = bool(self._resource_release_tokens)
            if release_in_progress and action in self.INFERENCE_ADMISSION_ACTIONS - self.OPTIONAL_INFERENCE_ACTIONS:
                rejection = {
                    "success": False,
                    "error": "in-process accelerator release is still in progress",
                    "error_code": "resource_release_in_progress",
                    "status_code": 423,
                    "operational_mode": snapshot["mode"],
                    "operation_not_started": True,
                    "terminal": False,
                    "retryable": True,
                    "retry_after_seconds": 5,
                }
            else:
                rejection = self._mode_blocked_result(action, snapshot)
                if action == "preprocess_generation" and rejection is not None:
                    from .operational_mode import preprocessing_generation_gate_error
                    if preprocessing_generation_gate_error(self.path.parent, snapshot.get("snapshot")) is None:
                        rejection = None
            if rejection is not None:
                self._cancel_jobs_blocked_by_mode(snapshot)
            elif job_id is not None:
                with self._lock, closing(self._connect()) as con:
                    row = con.execute(
                        "SELECT state,cancel_requested FROM async_jobs WHERE job_id=?",
                        (job_id,),
                    ).fetchone()
                    if not row or str(row[0]) != "running" or bool(row[1]):
                        rejection = {
                            "success": False,
                            "error": "async job cancelled before executor start",
                            "terminal": True,
                            "retryable": False,
                        }
                    else:
                        admitted_at = time.time()
                        updated = con.execute(
                            "UPDATE async_jobs SET lease_until=?,updated_at=? WHERE job_id=? AND state='running' AND cancel_requested=0",
                            (admitted_at + self.lease_seconds, admitted_at, job_id),
                        )
                        if updated.rowcount != 1:
                            rejection = {
                                "success": False,
                                "error": "async job cancelled before executor start",
                                "terminal": True,
                                "retryable": False,
                            }
                        else:
                            con.commit()
            if rejection is None and action in self.INFERENCE_ADMISSION_ACTIONS:
                active_actions = self._inference_admission_actions_context.get()
                if action not in active_actions:
                    active_token = uuid.uuid4().hex
                    with self._inference_condition:
                        self._inference_admissions.add(active_token)
                        self._inference_admission_actions[active_token] = str(action)
                        self._inference_admission_job_ids[active_token] = (
                            str(job_id) if job_id is not None else None
                        )
                        self._inference_condition.notify_all()
                context_token = self._inference_admission_actions_context.set(
                    (*active_actions, action)
                )

        if rejection is not None:
            yield rejection
            return
        try:
            yield None
        finally:
            if context_token is not None:
                self._inference_admission_actions_context.reset(context_token)
            if active_token is not None:
                callbacks: list[Callable[[], Any]] = []
                with self._inference_condition:
                    self._inference_admissions.discard(active_token)
                    self._inference_admission_actions.pop(active_token, None)
                    self._inference_admission_job_ids.pop(active_token, None)
                    remaining_waiters: list[tuple[frozenset[str], Callable[[], Any]]] = []
                    for actions, callback in self._inference_drain_waiters:
                        if any(
                            token in self._inference_admissions and action in actions
                            for token, action in self._inference_admission_actions.items()
                        ):
                            remaining_waiters.append((actions, callback))
                        else:
                            callbacks.append(callback)
                    self._inference_drain_waiters = remaining_waiters
                    self._inference_condition.notify_all()
                for callback in callbacks:
                    try:
                        callback()
                    except Exception:
                        pass

    def foreground_busy(self) -> bool:
        """Return whether admitted inference still owns the runtime."""
        with self._lock:
            if self._inference_admissions or self._resource_release_tokens:
                return True
        inference_actions = sorted(self.INFERENCE_ACTIONS)
        placeholders = ",".join("?" for _ in inference_actions)
        with closing(self._connect()) as con:
            active_jobs = int(
                con.execute(
                    f"SELECT COUNT(*) FROM async_jobs WHERE state='running' AND action IN ({placeholders})",
                    inference_actions,
                ).fetchone()[0]
            ) if inference_actions else 0
        return active_jobs > 0

    @classmethod
    def _mode_blocked_actions(cls, snapshot: dict[str, Any]) -> frozenset[str]:
        mode = str(snapshot.get("mode", "maintenance"))
        if snapshot.get("degraded") or mode == "maintenance":
            return frozenset(cls.ACTIONS | cls.DIRECT_INFERENCE_ACTIONS)
        if mode == "preprocessing":
            return frozenset((cls.ACTIONS | cls.DIRECT_INFERENCE_ACTIONS) - cls.OPTIONAL_INFERENCE_ACTIONS)
        if mode == "gaming":
            # Routing has a deterministic fallback. Its optional selector still
            # passes the normal inference admission boundary.
            return cls.INFERENCE_ADMISSION_ACTIONS - cls.OPTIONAL_INFERENCE_ACTIONS
        return frozenset()

    def _mode_blocked_result(self, action: str, snapshot: dict[str, Any]) -> dict[str, Any] | None:
        if action not in self._mode_blocked_actions(snapshot):
            return None
        gate_error = snapshot.get("gate_error")
        raw_snapshot = snapshot.get("snapshot")
        response = (
            gate_error(raw_snapshot, action)
            if callable(gate_error) and raw_snapshot is not None
            else None
        )
        if not isinstance(response, dict):
            response = {
                "success": False,
                "error": f"async job blocked by operational mode: {snapshot['mode']}",
                "error_code": "operational_mode_blocked",
            }
        retry_after = max(1, int(response.get("retry_after_seconds", 5)))
        admission = self._admission("rejected", "operational_mode_blocked", retryable=True)
        return {
            **response,
            "success": False,
            "state": "rejected",
            "code": str(response.get("error_code") or "operational_mode_blocked"),
            "status_code": 423,
            "operational_mode": snapshot["mode"],
            "operational_mode_revision": snapshot["revision"],
            "operational_mode_degraded": snapshot["degraded"],
            "admission": admission,
            "admission_state": admission["state"],
            "terminal": False,
            "retryable": True,
            "retry_after_seconds": retry_after,
            "coalesced": False,
        }

    def _cancel_jobs_blocked_by_mode(self, snapshot: dict[str, Any]) -> dict[str, Any]:
        blocked = self._mode_blocked_actions(snapshot)
        rows = []
        if blocked and not self._shutdown.is_set():
            with self._lock, closing(self._connect()) as con:
                rows = con.execute(
                    "SELECT job_id,action FROM async_jobs "
                    "WHERE state IN ('queued','running') AND cancel_requested=0"
                ).fetchall()
        requested = 0
        for job_id, action in rows:
            if str(action) in blocked:
                # Reuse the regular cancellation path, including bounded process cleanup.
                receipt = self.cancel(str(job_id))
                requested += int(bool(receipt.get("cancel_requested")))
        inference_actions = sorted(self.INFERENCE_ACTIONS)
        placeholders = ",".join("?" for _ in inference_actions)
        with self._lock, closing(self._connect()) as con:
            active_job_ids = {
                str(row[0])
                for row in con.execute(
                    f"SELECT job_id FROM async_jobs WHERE state='running' AND action IN ({placeholders})",
                    inference_actions,
                ).fetchall()
            } if inference_actions else set()
            tracked_job_ids = {
                job_id
                for token, job_id in self._inference_admission_job_ids.items()
                if token in self._inference_admissions and job_id is not None
            }
            active_direct_admissions = sum(
                1
                for token, job_id in self._inference_admission_job_ids.items()
                if token in self._inference_admissions and job_id is None
            )
            active_inference_jobs = len(active_job_ids | tracked_job_ids) + active_direct_admissions
        mode = str(snapshot.get("mode", "maintenance"))
        inference_active = active_inference_jobs > 0
        with self._lock:
            active_resource_releases = len(self._resource_release_tokens)
        inference_active = inference_active or active_resource_releases > 0
        return {
            "success": True,
            "operational_mode": mode,
            "operational_mode_revision": int(snapshot.get("revision", 0)),
            "cancel_requests_issued": requested,
            "active_inference_jobs": active_inference_jobs,
            "active_resource_releases": active_resource_releases,
            "inference_active": inference_active,
            "models_unloaded": False,
            "model_unload_state": (
                "deferred" if inference_active else "ready"
            ) if mode == "gaming" else "not_requested",
        }

    def register_process(self, job_id: str, process_or_pid: Any) -> None:
        """Register child process so cancellation/close can terminate its process tree."""
        scope = _JOB_ATTEMPT.get()
        key = scope if scope is not None and scope[0] == str(job_id) else str(job_id)
        with self._lock:
            processes = self._processes.setdefault(key, [])
            if not any(existing is process_or_pid for existing in processes):
                processes.append(process_or_pid)

    def _cleanup_processes(self, job_id: str, *, attempt: int | None = None) -> bool:
        cleanup_confirmed = True
        if attempt is None:
            with self._lock:
                attempts = [key[1] for key in self._processes if isinstance(key, tuple) and key[0] == str(job_id)]
            for owned_attempt in attempts:
                cleaned = self._cleanup_processes(job_id, attempt=owned_attempt)
                cleanup_confirmed = cleaned and cleanup_confirmed
        key = (str(job_id), attempt) if attempt is not None else str(job_id)
        with self._lock:
            processes = list(self._processes.pop(key, []))
        retry: list[Any] = []
        for process in processes:
            if hasattr(process, "poll") and hasattr(process, "terminate"):
                has_tree_owner = bool(getattr(process, "_local_ai_job_handle", None)) or (
                    getattr(process, "_local_ai_process_group", None) is not None
                    and getattr(process, "_local_ai_process_identity", None) is not None
                )
                if has_tree_owner:
                    try:
                        stopped = terminate_tree(
                            int(process.pid), grace_seconds=1.0, process_handle=process
                        )
                        if not stopped:
                            cleanup_confirmed = False
                            retry.append(process)
                            continue
                        if process.poll() is None:
                            process.wait(timeout=1.0)
                        if process.poll() is None:
                            cleanup_confirmed = False
                            retry.append(process)
                    except Exception:
                        cleanup_confirmed = False
                        try:
                            if process.poll() is None:
                                retry.append(process)
                        except Exception:
                            retry.append(process)
                    # A managed tree must fail closed when its ownership proof
                    # cannot be used; never fall back to a bare PID.
                    continue
                try:
                    if process.poll() is None:
                        process.terminate()
                        process.wait(timeout=1.0)
                    continue
                except Exception:
                    try:
                        process.kill()
                        process.wait(timeout=1.0)
                    except Exception:
                        cleanup_confirmed = False
                    try:
                        if process.poll() is None:
                            cleanup_confirmed = False
                            retry.append(process)
                    except Exception:
                        cleanup_confirmed = False
                        retry.append(process)
                    continue
            try:
                pid = int(getattr(process, "pid", process))
            except (TypeError, ValueError):
                continue
            if pid > 0 and pid != os.getpid():
                try:
                    if not terminate_tree(pid, grace_seconds=1.0):
                        cleanup_confirmed = False
                except Exception:
                    cleanup_confirmed = False
        if retry:
            with self._lock:
                remaining = self._processes.setdefault(key, [])
                for process in retry:
                    if not any(existing is process for existing in remaining):
                        remaining.append(process)
        return cleanup_confirmed

    def _dispatch_next_queued(self) -> None:
        if self._shutdown.is_set():
            return
        with self._lock:
            if self._resource_release_tokens or len(self._workers) >= self.max_workers:
                return
            try:
                with closing(self._connect()) as con:
                    now = time.time()
                    row = con.execute(
                        """SELECT job_id FROM async_jobs
                           WHERE state='queued' AND cancel_requested=0 AND lease_until<=? AND dispatch_not_before<=?
                           ORDER BY (
                               COALESCE(CAST(json_extract(payload_json, '$.priority') AS INTEGER), 0) +
                               MIN(9, MAX(0, CAST((? - created_at) / 30.0 AS INTEGER)))
                           ) DESC, created_at ASC LIMIT 1""",
                        (now, now, now),
                    ).fetchone()
                    if row:
                        self._dispatch_background(str(row[0]))
            except Exception:
                pass

    def _dispatch_background(self, job_id: str) -> None:
        """Start scheduler admission off the request thread."""
        def run() -> None:
            try:
                self._dispatch(job_id)
            finally:
                if self.execution_pool is None:
                    with self._lock:
                        self._dispatchers.discard(threading.current_thread())
                    self._dispatch_next_queued()

        with self._lock:
            if self._shutdown.is_set():
                return
            if self._resource_release_tokens:
                self._resource_release_waiters.add(job_id)
                return
            if len(self._dispatchers) >= self.max_dispatch_workers:
                return
            if self.execution_pool is None:
                worker: Future[Any] | threading.Thread = threading.Thread(
                    target=run, name=f"async-dispatch-{job_id[:8]}", daemon=True,
                )
            else:
                try:
                    worker = self.execution_pool.submit("io", run)
                except Exception:
                    return
            self._dispatchers.add(worker)
        if isinstance(worker, threading.Thread):
            worker.start()
        else:
            def dispatch_done(completed: Future[Any]) -> None:
                with self._lock:
                    self._dispatchers.discard(completed)
                self._dispatch_next_queued()

            worker.add_done_callback(dispatch_done)

    def _schedule_dispatch_retry(self, job_id: str, delay_seconds: float) -> None:
        """Schedule a durable retry without spinning the async worker pool."""
        delay = max(0.0, float(delay_seconds))
        timer = threading.Timer(delay, self._dispatch, args=(str(job_id),))
        timer.daemon = True
        with self._lock:
            if self._shutdown.is_set():
                return
            previous = self._delayed_dispatch.pop(str(job_id), None)
            if previous is not None:
                previous.cancel()
            self._delayed_dispatch[str(job_id)] = timer
        timer.start()

    @staticmethod
    def _expired_job_response(
        job_id: str,
        previous_state: str,
        previous_error: str,
        result_json: str = "",
    ) -> dict[str, Any]:
        if previous_state == "expired" and result_json:
            try:
                result_value = json.loads(result_json)
                expiry = result_value.get("_async_expiry") if isinstance(result_value, dict) else None
                if isinstance(expiry, dict):
                    previous_state = str(expiry.get("state") or previous_state)
                    previous_error = str(expiry.get("error") or previous_error)
            except (TypeError, ValueError):
                pass
        response = {
            "success": False,
            "job_id": job_id,
            "state": "expired",
            "expired_state": previous_state,
            "expired_error": previous_error,
            "outcome_unknown": previous_state == "outcome_unknown",
            "error": "async job result expired",
            "terminal": True,
            "retryable": False,
        }
        if previous_state == "failed":
            detail = AsyncJobManager._safe_failure_detail(result_json)
            if detail is not None:
                response["error_detail"] = detail
        return response

    @staticmethod
    def _safe_failure_detail(result_json: str) -> str | None:
        try:
            result_value = json.loads(result_json or "{}")
        except (TypeError, ValueError):
            return None
        if not isinstance(result_value, dict):
            return None
        detail = result_value.get("error_detail")
        prefix = "SQLite write transaction exceeded its duration budget (RAG "
        if isinstance(detail, str) and detail.startswith(prefix):
            return detail[:500]
        return None

    @staticmethod
    def _safe_failure_metadata(result_json: str) -> dict[str, Any]:
        """Keep bounded machine-readable failure fields when exposing a failed job."""
        try:
            result_value = json.loads(result_json or "{}")
        except (TypeError, ValueError, RecursionError):
            return {}
        return AsyncJobManager._failure_metadata(result_value)

    @staticmethod
    def _failure_metadata(result_value: Any) -> dict[str, Any]:
        if not isinstance(result_value, dict):
            return {}
        metadata: dict[str, Any] = {}
        error_code = result_value.get("error_code")
        if isinstance(error_code, str) and re.fullmatch(r"[a-z][a-z0-9_]{0,63}", error_code):
            metadata["error_code"] = error_code
        status_code = result_value.get("status_code")
        if type(status_code) is int and 400 <= status_code <= 599:
            metadata["status_code"] = status_code
        for field in (
            "partial", "recovery_required", "cleanup_unconfirmed", "cancelled",
            "operation_not_started",
            "receipt_serialization_failed",
        ):
            value = result_value.get(field)
            if type(value) is bool:
                metadata[field] = value

        def valid_identifier(value: Any) -> bool:
            return isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,159}", value) is not None

        for field in (
            "request_id", "operation_id", "recovery_id", "receipt_id", "evidence_id",
            "artifact_id", "partial_artifact_id", "recovery_artifact_id",
        ):
            value = result_value.get(field)
            if valid_identifier(value):
                metadata[field] = value
        for field in ("evidence_ids", "artifact_ids"):
            values = result_value.get(field)
            if isinstance(values, (list, tuple)):
                metadata[field] = [value for value in values[:32] if valid_identifier(value)]
                if len(values) > 32 or result_value.get(f"{field}_truncated") is True:
                    metadata[f"{field}_truncated"] = True
        return metadata

    @staticmethod
    def _terminal_failure(
        result: dict[str, Any], *, state: str, cleanup_unconfirmed: bool,
        error: str | None = None,
    ) -> dict[str, Any]:
        """Retain the executor receipt while making the manager's disposition authoritative."""
        cause = error if error is not None else result.get("error")
        if not isinstance(cause, str) or not cause.strip():
            cause = (
                "async process cleanup unconfirmed" if cleanup_unconfirmed
                else "async job cancelled" if state == "cancelled"
                else "async job outcome unknown"
            )
        final = {
            **result,
            "success": False,
            "state": state,
            "outcome_unknown": state == "outcome_unknown",
            "error": cause,
            "terminal": True,
            "retryable": False,
            "in_progress": False,
            "cleanup_unconfirmed": cleanup_unconfirmed,
        }
        if state == "cancelled":
            final["cancelled"] = True
        if "cleanup_confirmed" in final:
            final["cleanup_confirmed"] = not cleanup_unconfirmed
        return final

    @classmethod
    def _prepare_terminal_failure(
        cls, result: dict[str, Any], *, state: str, cleanup_unconfirmed: bool,
        error: str | None = None,
    ) -> tuple[dict[str, Any], str]:
        final = cls._terminal_failure(
            result, state=state, cleanup_unconfirmed=cleanup_unconfirmed, error=error,
        )
        try:
            encoded = json_dumps(final, ensure_ascii=False, separators=(",", ":"))
        except (TypeError, ValueError, RecursionError):
            # Invalid executor fields cannot be retained as JSON. Keep the
            # bounded reconciliation identifiers without representing them as
            # a complete receipt or replaying already performed work.
            final = cls._terminal_failure(
                cls._failure_metadata(result), state=state,
                cleanup_unconfirmed=cleanup_unconfirmed, error=final["error"],
            )
            final["receipt_serialization_failed"] = True
            encoded = json_dumps(final, ensure_ascii=False, separators=(",", ":"))
        return final, encoded

    @staticmethod
    def _budget_unused(budget: Any) -> bool:
        usage = budget.snapshot().get("usage", {}) if budget is not None else {}
        return bool(usage and all(usage.get(key) == 0 for key in (
            "model_calls", "auxiliary_calls", "physical_calls", "shared_logical_calls",
        )))

    @staticmethod
    def _safe_retry_allowed(action: str, state: str, failure: dict[str, Any]) -> bool:
        return (
            state == "failed"
            and action in {"review", "review_diff"}
            and failure.get("error_code") == "scheduler_queue_full"
            and failure.get("safe_to_retry") is True
            and failure.get("outcome_unknown") is not True
        )

    def _new_request_budget(self, action: str, payload: dict[str, Any]) -> RequestBudget:
        resilience = self.config.get("resilience", {})
        resilience = resilience if isinstance(resilience, dict) else {}
        review = self.config.get("review", {})
        review = review if isinstance(review, dict) else {}
        fallbacks = resilience.get("max_model_fallbacks", 2)
        segments = review.get("max_async_chunks", 32)
        return RequestBudget.create(
            action, payload, max_attempts=self.max_attempts,
            deadline_seconds=self.wait_max_seconds,
            completion_reserve_seconds=min(5.0, self.wait_max_seconds * 0.1),
            fallback_calls=1 + (min(15, max(0, fallbacks)) if type(fallbacks) is int else 2),
            review_segments=min(64, max(1, segments)) if type(segments) is int else 32,
        )

    def _action_capability_rejection(self, action: str) -> dict[str, Any] | None:
        from .features import FeatureSet

        if FeatureSet(self.config).async_job_action_enabled(action):
            return None
        return {
            "success": False, "error": "async job capability is disabled in configuration",
            "error_code": "capability_feature_disabled", "status_code": 403,
            "operation_not_started": True, "terminal": True, "retryable": False,
        }

    def submit(
        self, action: str, payload: dict[str, Any], *, dispatch_delay_seconds: float = 0.0,
        _budget_snapshot: dict[str, Any] | None = None, **fields: Any,
    ) -> dict[str, Any]:
        self._reject_retired_fields(fields)
        return self._submit(action, payload, dispatch_delay_seconds=dispatch_delay_seconds,
                            preserved_request_budget=_budget_snapshot)

    def _submit(self, action: str, payload: dict[str, Any], *, dispatch_delay_seconds: float = 0.0,
                preserved_budget: dict[str, Any] | None = None,
                preserved_request_budget: dict[str, Any] | None = None,
                _parent_budget_id: str = "") -> dict[str, Any]:
        """Only a server-owned retry may carry previously consumed allowance."""
        if self._shutdown.is_set():
            return {"success": False, "error": "async job manager is closed", "terminal": True, "retryable": False}
        if not self.enabled:
            return {"success": False, "error": "async jobs disabled", "terminal": True, "retryable": False}
        action = str(action).strip().lower()
        if action not in self.ACTIONS:
            return {"success": False, "error": f"unsupported async task action: {action}", "terminal": True, "retryable": False}
        rejection = self._action_capability_rejection(action)
        if rejection is not None:
            return rejection
        clean = self._safe_payload(payload)
        clean.pop(self.REQUEST_ID_SUPPLIED_MARKER, None)
        clean.pop(self.PARENT_BUDGET_ID, None)
        parent = current_execution_budget() if preserved_budget is None else None
        caller_request_id = self._request_id(clean)
        if caller_request_id:
            clean["request_id"] = caller_request_id
            request_hash_payload = dict(clean)
        else:
            clean.pop("request_id", None)
            # Hash caller content without the private replay key so identical
            # submissions still coalesce onto one active job.
            request_hash_payload = dict(clean)
            clean["request_id"] = uuid.uuid4().hex
        parent_snapshot = current_request_budget() if preserved_budget is None else None
        inherited_budget = parent_snapshot is not None
        request_parent_budget_id = ""
        request_budget: RequestBudget | None
        if inherited_budget:
            parent_budget = RequestBudget.from_snapshot(parent_snapshot)
            if parent_budget is None:
                return {"success": False, "error": "bound async request budget is invalid", "terminal": True, "retryable": False}
            request_parent_budget_id = parent_budget.budget_id
            request_budget = self._new_request_budget(action, clean)
            request_budget.deadline_at = parent_budget.deadline_at
            request_budget.completion_reserve_seconds = parent_budget.completion_reserve_seconds
        elif preserved_request_budget is None:
            request_budget = self._new_request_budget(action, clean)
        else:
            request_budget = RequestBudget.from_snapshot(preserved_request_budget)
            if request_budget is None:
                return {"success": False, "error": "stored async request budget is invalid", "terminal": True, "retryable": False}
        parent_budget_id = parent.budget_id if parent is not None else (
            _parent_budget_id or request_parent_budget_id
        )
        stored_payload = dict(clean)
        if parent_budget_id:
            stored_payload[self.PARENT_BUDGET_ID] = parent_budget_id
        stored_payload[self.REQUEST_BUDGET_FIELD] = request_budget.snapshot()
        stored_payload[self.REQUEST_ID_SUPPLIED_MARKER] = bool(caller_request_id)
        try:
            budget_payload = {**clean, "_async_job": True} if action == "review_diff" else clean
            requested_budget = ExecutionBudget.from_request(self.config, budget_payload, action=action, durable=True)
            budget = ExecutionBudget.from_snapshot(preserved_budget) if preserved_budget is not None else requested_budget
            if preserved_budget is not None:
                # Preserve the admitted allowance while respecting any current
                # operator reduction.  Restoring never adds time or tokens.
                budget.narrow(requested_budget.limits)
            budget.check("async submission")
        except BudgetExceededError as exc:
            return exc.result()
        except (TypeError, ValueError) as exc:
            return {"success": False, "error": str(exc), "error_code": "invalid_execution_budget",
                    "terminal": True, "retryable": False}
        stored_payload[self.EXECUTION_BUDGET_STATE] = budget.snapshot()
        encoded = json_dumps(stored_payload, ensure_ascii=False, separators=(",", ":"))
        if len(encoded.encode("utf-8")) > 2_000_000:
            return {"success": False, "error": "async task payload exceeds 2MB", "terminal": True, "retryable": False}
        request_hash_identity = {"action": action, "payload": request_hash_payload}
        if parent_budget_id:
            request_hash_identity["parent_budget_id"] = parent_budget_id
        request_hash = stable_hash(request_hash_identity)
        task_id = str(clean.get("task_id") or "")
        delay = max(0.0, min(30.0, float(dispatch_delay_seconds or 0.0)))
        now = time.time()
        dispatch_not_before = now + delay if delay else 0.0
        # Provider reservations take the budget lock before persisting through the manager.
        submission_lock = parent._lock if parent is not None else nullcontext()
        with submission_lock, self._mode_transition_lock, self._lock:
            if self._shutdown.is_set():
                return {"success": False, "error": "async job manager is closed", "terminal": True, "retryable": False}
            # Replay and content coalescing read persisted agent work too. Check
            # the mode before opening SQLite, holding the transition lock until
            # admission commits. Rejection must not trigger database cleanup;
            # the mode-change handler owns cancellation of existing jobs.
            mode_rejection = self._mode_blocked_result(action, self._operational_mode_snapshot())
            if mode_rejection is not None:
                return mode_rejection
            with closing(self._connect()) as con:
                if caller_request_id:
                    identified = con.execute(
                        "SELECT job_id,action,request_hash,state,trace_id,task_id,expires_at,created_at,error,artifact_id,result_json,attempts FROM async_jobs WHERE json_valid(payload_json) AND json_type(payload_json,'$.request_id')='text' AND json_extract(payload_json,'$.request_id')<>'' AND json_extract(payload_json,'$.request_id')=? ORDER BY created_at LIMIT 1",
                        (caller_request_id,),
                    ).fetchone()
                    if identified:
                        (job_id, old_action, old_hash, old_state, trace_id, old_task_id, expires_at,
                         created_at, old_error, artifact_id, old_result_json, attempts) = identified
                        if str(old_action) != action or str(old_hash) != request_hash:
                            return {"success": False, "job_id": str(job_id), "state": "conflict", "error": "request_id already used with different operation or payload", "conflict": True, "terminal": True, "retryable": False}
                        state = str(old_state)
                        if state in self.TERMINAL_STATES and float(expires_at) <= now:
                            state = "expired"
                        if state == "done":
                            _, old_error = self._read_done_result(artifact_id, old_result_json)
                            if old_error:
                                state = "outcome_unknown"
                        active = state in {"queued", "running"}
                        if active:
                            self._stats["coalesced"] += 1
                            admission = self._admission(
                                "coalesced", "idempotent_request_replay", retryable=False,
                                queue_age_ms=self._queue_age_ms(state, attempts, (now - float(created_at)) * 1000.0),
                            )
                        else:
                            admission = self._admission("replayed", "idempotent_request_replay", retryable=False)
                        replay = {
                            "success": active or state == "done", "job_id": str(job_id), "state": state,
                            "coalesced": active, "idempotent_replay": True, "durability": "sqlite_committed",
                            "admission": admission, "admission_state": admission["state"],
                        }
                        if not active:
                            replay.update(terminal=True, retryable=False)
                        if state == "expired":
                            replay.update(self._expired_job_response(
                                str(job_id), str(old_state), str(old_error or ""), str(old_result_json or ""),
                            ))
                            return replay
                        if state == "outcome_unknown":
                            replay.update(self._safe_failure_metadata(str(old_result_json or "")))
                            replay.update(error=str(old_error or "async job outcome unknown"), outcome_unknown=True)
                            return replay
                        replay.update(trace_id=str(trace_id or ""), task_id=str(old_task_id or ""))
                        if state in {"failed", "cancelled"}:
                            replay.update(self._safe_failure_metadata(str(old_result_json or "")))
                            replay["error"] = str(old_error) if state == "cancelled" and old_error else f"async job {state}"
                            error_detail = self._safe_failure_detail(str(old_result_json or ""))
                            if error_detail:
                                replay["error_detail"] = error_detail
                        return replay
                existing = con.execute(
                    "SELECT job_id,state,trace_id,task_id,created_at,attempts FROM async_jobs "
                    "WHERE request_hash=? AND state IN ('queued','running')", (request_hash,),
                ).fetchone()
                if existing:
                    self._stats["coalesced"] += 1
                    age_ms = self._queue_age_ms(existing[1], existing[5], (now - float(existing[4])) * 1000.0)
                    admission = self._admission("coalesced", "duplicate_active_job", retryable=False, queue_age_ms=age_ms)
                    return {"success": True, "job_id": existing[0], "trace_id": str(existing[2] or ""), "task_id": str(existing[3] or ""), "state": existing[1], "coalesced": True, "durability": "sqlite_committed", "admission": admission, "admission_state": admission["state"]}
                # Lint runs the separately authorized command runner. GPU model
                # pressure cannot establish whether that command can run.
                admission = (self._admission("accepted", "optional_model_resources", retryable=False)
                             if action in self.OPTIONAL_INFERENCE_ACTIONS else
                             self._admission("accepted", "model_resources_not_required", retryable=False)
                             if action == "speculative_lint" else self._resource_admission())
                if admission["state"] == "rejected":
                    return {"success": False, "state": "rejected", "error": "async job admission rejected by resource pressure", "admission": admission, "admission_state": admission["state"], "terminal": False, "retryable": True, "coalesced": False}
                pending = int(con.execute(
                    "SELECT COUNT(*) FROM (SELECT 1 FROM async_jobs WHERE state IN ('queued','running') LIMIT ?)",
                    (self.max_pending,),
                ).fetchone()[0])
                if pending >= self.max_pending:
                    admission = self._admission("rejected", "queue_limit", retryable=True)
                    return {"success": False, "state": "rejected", "error": "async job queue limit reached", "admission": admission, "admission_state": admission["state"], "terminal": False, "retryable": True, "coalesced": False}
                job_id = uuid.uuid4().hex
                reservation = None
                child_scope = parent.reserve_child(requested_budget.limits) if parent is not None else nullcontext()
                try:
                    with child_scope as child_budget:
                        if child_budget is not None:
                            if action in self.INFERENCE_ACTIONS - {"rag_index"} - self.OPTIONAL_INFERENCE_ACTIONS and (
                                child_budget.limits["max_model_calls"] < 1
                                or child_budget.limits["max_input_tokens_per_call"] < 1
                                or child_budget.limits["max_output_tokens"] < 1
                            ):
                                raise BudgetExceededError("model_calls", parent)
                            stored_payload[self.EXECUTION_BUDGET_STATE] = child_budget.snapshot()
                            encoded = json_dumps(stored_payload, ensure_ascii=False, separators=(",", ":"))
                            if len(encoded.encode("utf-8")) > 2_000_000:
                                raise BudgetExceededError("async_payload_size", parent)
                        with write_transaction(con, max_duration_seconds=1.0, rollback_label="async job admission"):
                            if inherited_budget:
                                reservation = reserve_child_request_budget(
                                    request_budget.input_tokens_limit,
                                    request_budget.output_tokens_limit,
                                    request_budget.calls_limit,
                                    con,
                                )
                                if reservation is None or reservation.get("accepted") is not True:
                                    raise _NestedRequestBudgetRejected(
                                        str((reservation or {}).get("reason") or "nested_job_budget_unavailable")
                                    )
                            if parent is not None:
                                parent.persist(con)
                            con.execute("INSERT INTO async_jobs(job_id,action,request_hash,payload_json,state,created_at,updated_at,expires_at,task_id,dispatch_not_before) VALUES(?,?,?,?,'queued',?,?,?,?,?)", (job_id, action, request_hash, encoded, now, now, now + self.result_ttl_seconds, task_id, dispatch_not_before))
                except _NestedRequestBudgetRejected as exc:
                    return {"success": False, "state": "rejected", "error": "async child request budget rejected", "error_code": str(exc), "terminal": True, "retryable": False, "coalesced": False}
                except BudgetExceededError as exc:
                    return exc.result()
                if reservation is not None:
                    synchronize_request_budget(reservation.get("snapshot"))
                self._stats["submitted"] += 1
        trace_id = ""
        if self.debug_traces is not None:
            try:
                trace_id = self.debug_traces.start(kind="async_job", action=action, source="async-job")
                self.debug_traces.update(
                    trace_id,
                    request=request_hash_payload,
                )
                self.debug_traces.link(trace_id, async_job_id=job_id)
                with self._lock, closing(self._connect()) as con:
                    con.execute("UPDATE async_jobs SET trace_id=? WHERE job_id=?", (trace_id, job_id)); con.commit()
            except Exception:
                trace_id = ""
        self._event(job_id)
        if delay:
            with self._lock:
                if not self._shutdown.is_set():
                    timer = threading.Timer(delay, self._dispatch, args=(job_id,))
                    timer.daemon = True
                    self._delayed_dispatch[job_id] = timer
                    timer.start()
        else:
            self._dispatch_background(job_id)
        return {"success": True, "job_id": job_id, "trace_id": trace_id, "task_id": task_id, "state": "queued", "coalesced": False, "durability": "sqlite_committed", "admission": admission, "admission_state": admission["state"]}

    def authorize_job_repository_access(self, job_id: str) -> None:
        """Check the stored scope without loading the job result."""
        from .repository_scope import RepositoryScopeError, authorize_async_repository_payload

        def read():
            with closing(self._connect()) as con:
                return con.execute(
                    "SELECT action,payload_json FROM async_jobs WHERE job_id=?", (job_id,)
                ).fetchone()

        row = retry_busy(read, retries=3)
        if row is None:
            return  # The operation reports the ordinary not-found result.
        try:
            payload = json.loads(row[1])
            if not isinstance(payload, dict):
                raise ValueError("invalid stored payload")
        except (TypeError, ValueError) as exc:
            raise RepositoryScopeError("stored job scope is unavailable", "job_scope_unknown", 403) from exc
        authorize_async_repository_payload(self.config, str(row[0]), payload)

    def _row(self, job_id: str) -> sqlite3.Row | None:
        def read() -> sqlite3.Row | None:
            with closing(self._connect()) as con:
                con.row_factory = sqlite3.Row
                return con.execute("SELECT * FROM async_jobs WHERE job_id=?", (job_id,)).fetchone()
        return retry_busy(read, retries=3)

    def _status_row(self, job_id: str) -> sqlite3.Row | None:
        """Read status metadata without materializing the request or completed output."""
        def read() -> sqlite3.Row | None:
            with closing(self._connect()) as con:
                con.row_factory = sqlite3.Row
                return con.execute(
                    "SELECT state,attempts,cancel_requested,created_at,updated_at,expires_at,"
                    "trace_id,error,artifact_id,CASE WHEN state='done' THEN "
                    "CASE WHEN json_valid(result_json) THEN CASE WHEN json_type(result_json,'$.success')='true' "
                    "THEN '{\"success\":true}' ELSE '' END ELSE '' END ELSE result_json END AS result_json "
                    "FROM async_jobs WHERE job_id=?", (job_id,),
                ).fetchone()
        return retry_busy(read, retries=3)
    def _dispatch(self, job_id: str) -> None:
        if not self.enabled or self._shutdown.is_set():
            return
        with self._lock:
            if len(self._workers) >= self.max_workers:
                return
        with self._mode_transition_lock:
            # Mode-change handling cancels queued work globally; executor
            # admission checks this job again immediately before execution.
            with self._lock, closing(self._connect()) as con:
                # The fast-path check above can become stale while several
                # dispatchers wait for the mode-transition lock. Recheck while
                # holding the lock that guards worker admission.
                if len(self._workers) >= self.max_workers:
                    return
                self._delayed_dispatch.pop(job_id, None)
                con.row_factory = sqlite3.Row
                row = con.execute("SELECT * FROM async_jobs WHERE job_id=?", (job_id,)).fetchone()
                now = time.time()
                if (
                    not row
                    or row["state"] != "queued"
                    or row["cancel_requested"]
                    or float(row["lease_until"] or 0) > now
                ):
                    return
                # Mode can change after submit but before this job's delayed
                # dispatch. Recheck only this row here; a full queue scan for
                # every dispatcher starves large backlogs.
                mode_snapshot = self._operational_mode_snapshot()
                if str(row["action"]) in self._mode_blocked_actions(mode_snapshot):
                    self.cancel(job_id)
                    return
                dispatch_not_before = float(row["dispatch_not_before"] or 0)
                if dispatch_not_before > now:
                    timer = threading.Timer(dispatch_not_before - now, self._dispatch, args=(job_id,))
                    timer.daemon = True
                    self._delayed_dispatch[job_id] = timer
                    timer.start()
                    return
                if self._resource_release_tokens:
                    self._resource_release_waiters.add(str(job_id))
                    return
                claimed = con.execute(
                    "UPDATE async_jobs SET lease_until=?,dispatch_not_before=0,updated_at=? WHERE job_id=? AND state='queued' AND cancel_requested=0 AND lease_until<=? AND dispatch_not_before<=?",
                    (now + self.lease_seconds, now, job_id, now, now),
                ).rowcount
                con.commit()
                if not claimed:
                    return

            def run() -> None:
                try:
                    self._execute(job_id)
                except Exception as exc:
                    self._release_for_retry(job_id, str(exc))
                finally:
                    if self.execution_pool is None:
                        with self._lock:
                            self._workers.discard(threading.current_thread())
                        self._dispatch_next_queued()

            with self._lock:
                if self._shutdown.is_set():
                    return
                if self.execution_pool is None:
                    worker = threading.Thread(target=run, name=f"async-job-{job_id[:8]}", daemon=True)
                    self._workers.add(worker)
                    worker.start()
                    return
                try:
                    future = self.execution_pool.submit("io", run)
                except Exception as exc:
                    with closing(self._connect()) as con:
                        con.execute(
                            "UPDATE async_jobs SET lease_until=0,updated_at=? WHERE job_id=? AND state='queued'",
                            (time.time(), job_id),
                        )
                        con.commit()
                    self._release_for_retry(job_id, str(exc))
                    return
                self._workers.add(future)

            def worker_done(completed: Future[Any]) -> None:
                with self._lock:
                    self._workers.discard(completed)
                self._dispatch_next_queued()

            future.add_done_callback(worker_done)


    def _release_for_retry(self, job_id: str, error: str) -> None:
        trace_id = ""
        already_terminal = False
        transitioned = False
        with self._lock:
            if self._shutdown.is_set():
                return
            with closing(self._connect()) as con:
                row = con.execute(
                    "SELECT state,attempts,cancel_requested,trace_id,payload_json,action FROM async_jobs WHERE job_id=?",
                    (job_id,),
                ).fetchone()
                if not row:
                    return
                current_state, attempts, cancelled = str(row[0] or ""), int(row[1] or 0), bool(row[2])
                trace_id = str(row[3] or "")
                already_terminal = current_state in self.TERMINAL_STATES
                if already_terminal:
                    state, detail = current_state, ""
                elif cancelled:
                    if current_state == "running" or attempts > 0:
                        state, detail = "outcome_unknown", f"async job outcome unknown after cancelled attempt: {error}"[:500]
                    else:
                        state, detail = "cancelled", error[:500]
                elif current_state == "queued" and attempts == 0:
                    state, detail = "queued", error[:500]
                elif self._can_replay_after_interruption(row[5], row[4], attempts):
                    state, detail = "queued", error[:500]
                else:
                    state = "outcome_unknown"
                    detail = f"async job outcome unknown after interrupted attempt: {error}"[:500]
                if not already_terminal:
                    updated = con.execute(
                        "UPDATE async_jobs SET state=?,attempts=?,lease_until=0,error=?,updated_at=? "
                        "WHERE job_id=? AND state=? AND attempts=? AND cancel_requested=?",
                        (state, attempts, detail, time.time(), job_id, current_state, attempts, int(cancelled)),
                    )
                    con.commit()
                    transitioned = updated.rowcount == 1
                    if transitioned and state == "cancelled":
                        self._stats["cancelled"] += 1
        if transitioned and self.debug_traces is not None and trace_id:
            try:
                if state == "queued":
                    self.debug_traces.update(trace_id, state="queued", error="")
                self.debug_traces.event(trace_id, "retry" if state == "queued" else state, {"attempts": attempts})
                if state in {"cancelled", "outcome_unknown"}:
                    self.debug_traces.finish(trace_id, state=state, error="async job did not complete")
            except Exception:
                pass
        # A running job is only cancellation-requested, not terminal yet. Wake
        # waiters only for the queued->cancelled transition; the worker signals
        # its event after it records the final cancelled state.
        if transitioned and state in self.TERMINAL_STATES:
            self._event(job_id).set()


    def _cancellation_callback(self, job_id: str, attempt: int) -> Callable[[], bool]:
        last_check, cancelled = float("-inf"), False

        def check() -> bool:
            nonlocal last_check, cancelled
            if cancelled or self._shutdown.is_set():
                return True
            tick = time.monotonic()
            if tick - last_check < 0.2:
                return False
            last_check = tick
            try:
                with self._lock, closing(self._connect()) as con:
                    row = con.execute(
                        "SELECT state,cancel_requested,attempts,lease_until FROM async_jobs WHERE job_id=?",
                        (job_id,),
                    ).fetchone()
                cancelled = (row is None or row[0] != "running" or bool(row[1])
                             or int(row[2]) != attempt or float(row[3]) <= time.time())
            except sqlite3.DatabaseError:
                cancelled = True
            return cancelled
        return check

    def _progress_callback(self, job_id: str, attempt: int) -> Callable[[float, str], bool]:
        guard = threading.Lock()
        last_attempt = float("-inf")

        def update(percent: float, stage: str) -> bool:
            nonlocal last_attempt
            if isinstance(percent, bool) or not isinstance(percent, (int, float)):
                return False
            try:
                if not math.isfinite(percent):
                    return False
            except OverflowError:
                return False
            if not 0 <= percent <= 100 or not isinstance(stage, str) or not stage.strip() or len(stage) > 160:
                return False
            stage = " ".join(stage.split())
            with guard:
                tick = time.monotonic()
                if tick - last_attempt < 0.25:
                    return False
                last_attempt = tick
                try:
                    with self._lock, closing(self._connect_for_progress()) as con:
                        changed = con.execute(
                            "INSERT INTO async_job_progress(job_id,attempt,progress_percent,current_stage,updated_at) "
                            "SELECT job_id,attempts,?,?,? FROM async_jobs WHERE job_id=? "
                            "AND attempts=? AND state='running' AND cancel_requested=0 AND lease_until>? AND expires_at>? "
                            "ON CONFLICT(job_id) DO UPDATE SET attempt=excluded.attempt, "
                            "progress_percent=MAX(CASE WHEN async_job_progress.attempt=excluded.attempt "
                            "THEN async_job_progress.progress_percent ELSE 0 END,excluded.progress_percent), "
                            "current_stage=excluded.current_stage,updated_at=excluded.updated_at",
                            (min(99.0, float(percent)), stage, time.time(), job_id, attempt, time.time(), time.time()),
                        ).rowcount
                        con.commit()
                    return changed == 1
                except sqlite3.DatabaseError:
                    return False
        return update

    def _renew_job_lease(self, job_id: str, attempt: int) -> bool | None:
        """Extend a live job's lease; return None only for a transient DB failure."""
        now = time.time()
        try:
            with self._lock, closing(self._connect_for_progress()) as con:
                changed = con.execute(
                    "UPDATE async_jobs SET lease_until=MIN(?,expires_at),updated_at=? "
                    "WHERE job_id=? AND state='running' AND attempts=? AND cancel_requested=0 "
                    "AND lease_until>? AND expires_at>?",
                    (now + self.lease_seconds, now, job_id, attempt, now, now),
                ).rowcount
                con.commit()
            return changed == 1
        except sqlite3.DatabaseError:
            return None

    def _lease_heartbeat(self, job_id: str, attempt: int, stop: threading.Event) -> None:
        interval = max(0.05, min(60.0, self.lease_seconds / 3.0))
        while not stop.wait(interval):
            renewed = self._renew_job_lease(job_id, attempt)
            if renewed is False:
                return

    def _reserve_provider_call(
        self, job_id: str, attempt: int, input_tokens: int, output_tokens: int,
    ) -> dict[str, Any]:
        with self._lock, closing(self._connect()) as con:
            con.row_factory = sqlite3.Row
            with write_transaction(
                con, max_duration_seconds=1.0, rollback_label="async request provider budget",
            ):
                row = con.execute(
                    "SELECT payload_json FROM async_jobs WHERE job_id=? AND state='running' "
                    "AND attempts=? AND cancel_requested=0",
                    (job_id, attempt),
                ).fetchone()
                if row is None:
                    return {"accepted": False, "reason": "async_attempt_no_longer_active"}
                payload = json.loads(str(row["payload_json"] or "{}"))
                budget = RequestBudget.from_snapshot(payload.get(self.REQUEST_BUDGET_FIELD))
                if budget is None:
                    return {"accepted": False, "reason": "stored_budget_invalid"}
                admission = budget.reserve_provider_call(input_tokens, output_tokens)
                if admission.get("accepted") is not True:
                    return admission
                snapshot = budget.snapshot()
                payload[self.REQUEST_BUDGET_FIELD] = snapshot
                changed = con.execute(
                    "UPDATE async_jobs SET payload_json=?,updated_at=? WHERE job_id=? "
                    "AND state='running' AND attempts=? AND cancel_requested=0",
                    (json_dumps(payload, ensure_ascii=False, separators=(",", ":")), time.time(), job_id, attempt),
                ).rowcount
                if changed != 1:
                    return {"accepted": False, "reason": "async_attempt_no_longer_active"}
                return {"accepted": True, "budget_id": budget.budget_id, "snapshot": snapshot}

    def _reserve_child_budget(
        self, job_id: str, attempt: int, input_tokens: int, output_tokens: int, calls: int,
        con: sqlite3.Connection,
    ) -> dict[str, Any]:
        with self._lock:
            if not con.in_transaction:
                return {"accepted": False, "reason": "nested_job_transaction_unavailable"}
            con.row_factory = sqlite3.Row
            row = con.execute(
                "SELECT payload_json FROM async_jobs WHERE job_id=? AND state='running' "
                "AND attempts=? AND cancel_requested=0",
                (job_id, attempt),
            ).fetchone()
            if row is None:
                return {"accepted": False, "reason": "async_attempt_no_longer_active"}
            payload = json.loads(str(row["payload_json"] or "{}"))
            budget = RequestBudget.from_snapshot(payload.get(self.REQUEST_BUDGET_FIELD))
            if budget is None:
                return {"accepted": False, "reason": "stored_budget_invalid"}
            admission = budget.reserve_child(input_tokens, output_tokens, calls)
            if admission.get("accepted") is not True:
                return admission
            snapshot = budget.snapshot()
            payload[self.REQUEST_BUDGET_FIELD] = snapshot
            changed = con.execute(
                "UPDATE async_jobs SET payload_json=?,updated_at=? WHERE job_id=? "
                "AND state='running' AND attempts=? AND cancel_requested=0",
                (json_dumps(payload, ensure_ascii=False, separators=(",", ":")), time.time(), job_id, attempt),
            ).rowcount
            if changed != 1:
                return {"accepted": False, "reason": "async_attempt_no_longer_active"}
            return {"accepted": True, "budget_id": budget.budget_id, "snapshot": snapshot}

    def _execute(self, job_id: str) -> dict[str, Any]:
        # The mode-change hook cancels affected queued/running jobs, and executor
        # admission is authoritative. Do not rescan the entire queue per job.
        with self._lock, closing(self._connect()) as con:
            con.row_factory = sqlite3.Row
            row = con.execute("SELECT * FROM async_jobs WHERE job_id=?", (job_id,)).fetchone()
            if not row:
                return {"success": False, "error": "async job cancelled before execution (job not found)", "terminal": True, "retryable": False}
            current_state = str(row["state"])
            if current_state != "queued" or row["cancel_requested"]:
                cancelled = bool(row["cancel_requested"]) or current_state == "cancelled"
                state = "cancelled" if cancelled else current_state
                return {"success": False, "job_id": job_id, "state": state, "error": "async job cancelled before execution" if cancelled else "async job is not queued", "outcome_unknown": state == "outcome_unknown", "terminal": state in self.TERMINAL_STATES, "retryable": state in {"queued", "running"}}
            action, stored_payload, trace_id = str(row["action"]), json.loads(str(row["payload_json"])), str(row["trace_id"] or "")
            if not isinstance(stored_payload, dict):
                stored_payload = {}
            budget_snapshot = stored_payload.get(self.REQUEST_BUDGET_FIELD)
            request_budget = RequestBudget.from_snapshot(budget_snapshot)
            now = time.time()
            if budget_snapshot is None:
                attempt_count = int(row["attempts"])
                recover_unused_rag_budget = action == "rag_index" and self._can_replay_after_interruption(
                    action, stored_payload, attempt_count,
                )
                if attempt_count == 0 or recover_unused_rag_budget:
                    request_budget = self._new_request_budget(action, stored_payload)
            request_budget_before_attempt = request_budget.snapshot() if request_budget is not None else None
            budget_admission = request_budget.reserve_attempt(now=now) if request_budget is not None else {
                "accepted": False, "reason": "stored_budget_invalid",
            }
            if request_budget is not None:
                stored_payload[self.REQUEST_BUDGET_FIELD] = request_budget.snapshot()
            updated_payload = json_dumps(stored_payload, ensure_ascii=False, separators=(",", ":"))
            claimed = con.execute(
                "UPDATE async_jobs SET state='running',attempts=attempts+1,lease_until=?,updated_at=?,payload_json=? "
                "WHERE job_id=? AND state='queued' AND cancel_requested=0 AND attempts=?",
                (now + self.lease_seconds, now, updated_payload, job_id, int(row["attempts"])),
            ).rowcount
            con.commit()
            if claimed != 1:
                return {"success": False, "job_id": job_id, "error": "async job claim lost", "retryable": False}
            request_id = self._replay_request_id(stored_payload)
            payload = {
                key: value
                for key, value in stored_payload.items()
                if key not in {self.REQUEST_ID_SUPPLIED_MARKER, self.EXECUTION_BUDGET_STATE, self.REQUEST_BUDGET_FIELD, self.PARENT_BUDGET_ID}
                and (key != "request_id" or bool(request_id))
            }
            task_id = str(row["task_id"] or "") if "task_id" in row.keys() else ""
        if task_id and self.task_store is not None:
            try:
                from .agent_tasks import TaskCheckpoint
                self.task_store.checkpoint(task_id, TaskCheckpoint(phase=f"async_job:{action}", next_action="running"))
            except Exception:
                pass
        if self.debug_traces is not None and trace_id:
            try:
                self.debug_traces.update(trace_id, state="running")
                self.debug_traces.event(trace_id, "running", {"action": action})
            except Exception:
                pass
        attempt_number = int(row["attempts"]) + 1
        progress_token = _JOB_PROGRESS.set(self._progress_callback(job_id, attempt_number))
        cancel_token = _JOB_CANCELLED.set(self._cancellation_callback(job_id, attempt_number))
        attempt_token = _JOB_ATTEMPT.set((job_id, attempt_number))
        heartbeat_stop = threading.Event()
        heartbeat_thread = threading.Thread(
            target=self._lease_heartbeat,
            args=(job_id, attempt_number, heartbeat_stop),
            name=f"async-job-lease-{job_id[:8]}",
            daemon=True,
        )
        budget = None
        release_deferred = False
        try:
            heartbeat_thread.start()
            snapshot = stored_payload.get(self.EXECUTION_BUDGET_STATE)
            if snapshot is None:
                # A queued job from before request-budget persistence can keep
                # its original creation deadline.  A previously attempted job
                # has unknown spent allowance and cannot be safely replayed.
                if int(row["attempts"]) != 0:
                    raise BudgetExceededError("persisted_allowance_unknown")
                budget_payload = {**payload, "_async_job": True} if action == "review_diff" else payload
                snapshot = ExecutionBudget.from_request(
                    self.config, budget_payload, started_at=float(row["created_at"]), action=action, durable=True,
                ).snapshot()
            budget = ExecutionBudget.from_snapshot(
                snapshot, persist=self._budget_persistence_callback(job_id, int(row["attempts"]) + 1),
            )
            budget_payload = {**payload, "_async_job": True} if action == "review_diff" else payload
            current_limits = ExecutionBudget.from_request(self.config, budget_payload, action=action, durable=True).limits
            budget.narrow(current_limits)
            with execution_budget_scope(budget, independent=True):
                if budget_admission.get("accepted") is not True or request_budget is None:
                    result = {
                        "success": False,
                        "error": "async request execution budget exhausted",
                        "error_code": str(budget_admission.get("reason") or "stored_budget_invalid"),
                        "terminal": True,
                        "retryable": False,
                        "operation_not_started": True,
                    }
                else:
                    attempt_number = int(row["attempts"]) + 1
                    with bind_request_budget(
                        request_budget.snapshot(),
                        reserve=lambda input_tokens, output_tokens: self._reserve_provider_call(
                            job_id, attempt_number, input_tokens, output_tokens,
                        ),
                        reserve_child=lambda input_tokens, output_tokens, calls, transaction: self._reserve_child_budget(
                            job_id, attempt_number, input_tokens, output_tokens, calls, transaction,
                        ),
                    ):
                        result = self._invoke_executor_if_allowed(job_id, action, payload)
            if isinstance(result, dict):
                result = {**result, "execution_budget": budget.snapshot()}
            if isinstance(result, dict) and result.get("success") is True:
                report_job_progress(99.0, "finalizing")
            if not isinstance(result, dict):
                result = {
                    "success": False,
                    "error": "async executor returned a non-object result",
                    "outcome_unknown": True,
                    "retryable": False,
                }
        except _ResourceReleaseDeferred as exc:
            release_deferred = True
            result = exc.result
        except BudgetExceededError as exc:
            result = exc.result()
        except QueueFullError as exc:
            # Admission for one model call does not prove that earlier review
            # chunks were never dispatched. Only replay an untouched review.
            untouched = self._budget_unused(budget)
            safe = (action in {"review", "review_diff"} and exc.reason == "queue_limit"
                    and exc.retryable and untouched)
            result = {
                "success": False, "error": str(exc), "retryable": safe,
                "terminal": not safe,
                "error_code": "scheduler_queue_full" if safe else exc.reason,
                **({"safe_to_retry": True} if safe else {}),
                **({"operation_not_started": True} if untouched else {"incomplete": True}),
            }
        except Exception as exc:
            # The executor may have dispatched before raising. Reconcile the
            # outcome instead of silently repeating the operation.
            result = {"success": False, "error": f"async executor raised {type(exc).__name__}",
                      "outcome_unknown": True, "retryable": False}
        finally:
            heartbeat_stop.set()
            if heartbeat_thread.ident is not None:
                heartbeat_thread.join(timeout=2.0)
            _JOB_PROGRESS.reset(progress_token)
            _JOB_CANCELLED.reset(cancel_token)
            _JOB_ATTEMPT.reset(attempt_token)
            cleanup_confirmed = self._cleanup_processes(job_id, attempt=int(row["attempts"]) + 1)
        if (action in {"review", "review_diff"} and result.get("success") is False
                and result.get("error_code") == "queue_limit"
                and result.get("operation_not_started") is True
                and not any(result.get(key) for key in ("outcome_unknown", "cleanup_unconfirmed", "in_progress"))):
            # The service reports admission for the current model call.
            # Replay the whole review only if no earlier call was reserved.
            result = dict(result)
            if self._budget_unused(budget) and result.get("retryable") is True:
                result.update(error_code="scheduler_queue_full", safe_to_retry=True)
            elif not self._budget_unused(budget):
                result.pop("operation_not_started", None)
                result.pop("request_not_sent", None)
                result.update(incomplete=True, terminal=True, retryable=False)

        deferred_for_resource_release = False
        deferred_for_queue_retry_seconds: int | None = None
        artifact_id = ""
        pre_artifact_available = False
        final = {}
        if type(result.get("success")) is not bool:
            result = {"success": False, "error": "async executor success must be an explicit boolean",
                      "outcome_unknown": True, "retryable": False}
        if (result.get("in_progress") is True or result.get("waiting") is True
                or str(result.get("state", "")) in {"queued", "running"}):
            # A downstream operation may still be running. Never dispatch it again.
            result = {"success": False, "error": "async executor returned non-terminal state",
                      "outcome_unknown": True, "retryable": False}

        # Serialize the authoritative result independently of the optional artifact copy.
        pre_artifact_id = ""
        pre_result_json = ""
        if result.get("success") is True:
            is_valid_attempt = False
            with self._lock, closing(self._connect()) as chk_con:
                chk_owner = chk_con.execute(
                    "SELECT state,attempts,lease_until,expires_at FROM async_jobs WHERE job_id=?",
                    (job_id,),
                ).fetchone()
                chk_cancel = chk_con.execute("SELECT cancel_requested FROM async_jobs WHERE job_id=?", (job_id,)).fetchone()
                now_chk = time.time()
                if (
                    chk_owner is not None
                    and chk_owner[0] == "running"
                    and int(chk_owner[1]) == int(row["attempts"]) + 1
                    and float(chk_owner[2]) > now_chk
                    and float(chk_owner[3]) > now_chk
                    and not (chk_cancel and chk_cancel[0])
                    and cleanup_confirmed
                    and not result.get("cleanup_unconfirmed")
                    and not result.get("outcome_unknown")
                ):
                    is_valid_attempt = True
            if is_valid_attempt:
                try:
                    pre_result_json = json_dumps(result, ensure_ascii=False, separators=(",", ":"))
                except (TypeError, ValueError, RecursionError):
                    pre_result_json = ""
                try:
                    if not pre_result_json:
                        raise ValueError("result cannot be serialized")
                    stored_id = self.artifacts.put(
                        pre_result_json,
                        kind="async-job",
                    )
                    pre_artifact_id = str(stored_id or "").strip()
                    pre_artifact_available = self._result_artifact_available(pre_artifact_id)
                except Exception:
                    pass
                if not pre_artifact_available:
                    pre_artifact_id = ""

        # A cancelled or uncertain operation can still have partial output and
        # reconciliation evidence. Prepare its retained receipt before taking
        # the writer fence, just as for successful result publication above.
        cleanup_unconfirmed = not cleanup_confirmed or bool(result.get("cleanup_unconfirmed"))
        outcome_uncertain = (
            cleanup_unconfirmed or bool(result.get("outcome_unknown")) or bool(result.get("in_progress"))
        )
        unknown_final: dict[str, Any] = {}
        unknown_result_json = ""
        if (
            outcome_uncertain
            or (result.get("success") is True and not pre_result_json)
            or (result.get("success") is False and result.get("retryable") is True)
        ):
            unknown_final, unknown_result_json = self._prepare_terminal_failure(
                result, state="outcome_unknown", cleanup_unconfirmed=cleanup_unconfirmed,
                error=(
                    "async job result payload unavailable"
                    if result.get("success") is True and not outcome_uncertain
                    else None
                ),
            )
        cancelled_final: dict[str, Any] | None = None
        cancelled_result_json = ""
        cancelled = False

        # N06 Phase 2: Short atomic SQLite update transaction
        task_failure_reason: str | None = None
        stats_counter: str | None = None
        notify_expiration_after_commit = False

        @contextmanager
        def _finalization_transaction(con: sqlite3.Connection) -> Iterator[None]:
            nonlocal cancelled, cancelled_final, cancelled_result_json
            # Cancellation may arrive after artifact publication. Prepare its
            # receipt only when needed, outside the writer fence, then recheck
            # the owned attempt under a fresh transaction. Preparation can
            # happen at most once; healthy completion takes the first path.
            for _ in range(2):
                needs_cancelled_receipt = False
                with write_transaction(
                    con,
                    max_duration_seconds=2.0,
                    rollback_label="async job finalization",
                ):
                    cur_cancel = con.execute(
                        "SELECT cancel_requested FROM async_jobs WHERE job_id=?", (job_id,),
                    ).fetchone()
                    cancelled = bool(cur_cancel[0]) if cur_cancel else False
                    needs_cancelled_receipt = cancelled and not outcome_uncertain and cancelled_final is None
                    if not needs_cancelled_receipt:
                        yield
                if not needs_cancelled_receipt:
                    if notify_expiration_after_commit:
                        self._event(job_id).set()
                    return
                cancelled_final, cancelled_result_json = self._prepare_terminal_failure(
                    result, state="cancelled", cleanup_unconfirmed=False,
                )

        with self._lock, closing(self._connect_for_finalization()) as con, _finalization_transaction(con):
            # Hold the SQLite writer fence through validation and final persistence.
            # A process-local lock alone cannot exclude another manager instance.
            owner = con.execute(
                "SELECT state,attempts,lease_until,expires_at FROM async_jobs WHERE job_id=?",
                (job_id,),
            ).fetchone()
            now = time.time()
            if (owner is not None and owner[0] == "running"
                    and int(owner[1]) == int(row["attempts"]) + 1
                    and float(owner[3]) <= now):
                # TTL expiry is terminal for this owned attempt. Rejecting its
                # result alone would leave a completed worker reported running.
                notify_expiration_after_commit = True
                return self._expire_owned_attempt(
                    con, job_id=job_id, attempt=int(row["attempts"]) + 1,
                    now=now,
                    uncertain_outcome=(unknown_final, unknown_result_json) if outcome_uncertain else None,
                )
            if (owner is None or owner[0] != "running"
                    or int(owner[1]) != int(row["attempts"]) + 1
                    or float(owner[2]) <= now or float(owner[3]) <= now):
                return {"success": False, "job_id": job_id, "error": "async job attempt ownership lost", "error_code": "stale_attempt", "terminal": True, "retryable": False}
            if outcome_uncertain:
                final = unknown_final
                con.execute(
                    "UPDATE async_jobs SET state='outcome_unknown',result_json=?,error=?,lease_until=0,updated_at=? WHERE job_id=?",
                    (unknown_result_json, final["error"][:500], time.time(), job_id),
                )
                if task_id and self.task_store is not None:
                    task_failure_reason = str(final.get("error", "async job outcome unknown"))
            elif cancelled:
                assert cancelled_final is not None
                final = cancelled_final
                con.execute(
                    "UPDATE async_jobs SET state='cancelled',result_json=?,error=?,lease_until=0,updated_at=? WHERE job_id=?",
                    (cancelled_result_json, final["error"][:500], time.time(), job_id),
                )
                stats_counter = "cancelled"
                if task_id and self.task_store is not None:
                    task_failure_reason = final["error"][:500]
            elif release_deferred:
                final = {
                    **result,
                    "state": "queued",
                    "terminal": False,
                    "retryable": True,
                }
                # Admission prevented executor entry. Undo only this attempt's
                # reservation, preserving the original deadline and prior use.
                current = con.execute("SELECT payload_json FROM async_jobs WHERE job_id=?", (job_id,)).fetchone()
                resumed_payload = json.loads(current[0])
                resumed_payload[self.REQUEST_BUDGET_FIELD] = request_budget_before_attempt
                con.execute(
                    "UPDATE async_jobs SET state='queued',attempts=CASE WHEN attempts>0 THEN attempts-1 ELSE 0 END,payload_json=?,result_json=?,error=?,lease_until=0,dispatch_not_before=0,updated_at=? WHERE job_id=?",
                    (json_dumps(resumed_payload, ensure_ascii=False, separators=(",", ":")),
                     json_dumps(final, ensure_ascii=False, separators=(",", ":")), str(final.get("error", "resource release in progress"))[:500], time.time(), job_id),
                )
                deferred_for_resource_release = True
            elif (
                action in {"review", "review_diff"}
                and result.get("error_code") == "scheduler_queue_full"
                and result.get("safe_to_retry") is True
                and result.get("retryable") is True
            ):
                attempts = int(row["attempts"]) + 1
                if attempts < self.max_attempts:
                    delay_seconds = min(60, 5 * (2 ** max(0, attempts - 1)))
                    final = {
                        **result,
                        "state": "queued",
                        "terminal": False,
                        "retryable": True,
                        "retry_after_seconds": delay_seconds,
                    }
                    con.execute(
                        "UPDATE async_jobs SET state='queued',result_json=?,error=?,lease_until=0,dispatch_not_before=?,updated_at=? WHERE job_id=?",
                        (
                            json_dumps(final, ensure_ascii=False, separators=(",", ":")),
                            str(final.get("error", "scheduler queue is full"))[:500],
                            time.time() + delay_seconds,
                            time.time(),
                            job_id,
                        ),
                    )
                    deferred_for_queue_retry_seconds = delay_seconds
                else:
                    final = {
                        **result,
                        "state": "failed",
                        "terminal": True,
                        "retryable": False,
                        "error": f"scheduler queue remained full after {attempts} safe admission attempts",
                    }
                    con.execute(
                        "UPDATE async_jobs SET state='failed',result_json=?,error=?,lease_until=0,updated_at=? WHERE job_id=?",
                        (
                            json_dumps(final, ensure_ascii=False, separators=(",", ":")),
                            final["error"][:500],
                            time.time(),
                            job_id,
                        ),
                    )
                    stats_counter = "failed"
            elif action == "rag_index" and result.get("error_code") == "gpu_reserved":
                # RAG publishes file and chunk changes only after every embedding
                # succeeds. A denied GPU admission therefore has a known no-write
                # outcome; retrying it can exhaust attempts and mislabel it unknown.
                final = {
                    **result,
                    "success": False,
                    "state": "failed",
                    "terminal": True,
                    "retryable": False,
                }
                con.execute(
                    "UPDATE async_jobs SET state='failed',result_json=?,error=?,lease_until=0,updated_at=? WHERE job_id=?",
                    (
                        json_dumps(final, ensure_ascii=False, separators=(",", ":")),
                        str(final.get("error", "GPU admission unavailable"))[:500],
                        time.time(),
                        job_id,
                    ),
                )
                stats_counter = "failed"
                if task_id and self.task_store is not None:
                    task_failure_reason = str(final.get("error", "GPU admission unavailable"))
            elif result.get("success") is True:
                artifact_id = pre_artifact_id
                now = time.time()
                if now >= float(owner[3]):
                    notify_expiration_after_commit = True
                    return self._expire_owned_attempt(
                        con, job_id=job_id, attempt=int(row["attempts"]) + 1, now=now,
                    )
                if now >= float(owner[2]):
                    return {"success": False, "job_id": job_id, "error": "async job attempt expired during finalization", "error_code": "stale_attempt", "terminal": True, "retryable": False}
                if not pre_result_json:
                    final = unknown_final
                    con.execute("UPDATE async_jobs SET state='outcome_unknown',result_json=?,artifact_id='',error=?,lease_until=0,updated_at=? WHERE job_id=?", (unknown_result_json, final["error"][:500], time.time(), job_id))
                    if task_id and self.task_store is not None:
                        task_failure_reason = "async job result artifact unavailable"
                else:
                    con.execute("UPDATE async_jobs SET state='done',result_json=?,artifact_id=?,lease_until=0,updated_at=? WHERE job_id=?", (pre_result_json, artifact_id, time.time(), job_id))
                    stats_counter = "completed"
                    final = result
            else:
                con.row_factory = sqlite3.Row
                cur_row = con.execute("SELECT attempts FROM async_jobs WHERE job_id=?", (job_id,)).fetchone()
                attempts = int(cur_row["attempts"] if cur_row else 1)
                retryable = result.get("retryable") is True
                safe_replay = (result.get("safe_to_retry") is True
                               and result.get("operation_not_started") is True)
                if retryable and safe_replay and (
                    self._can_replay_after_interruption(action, stored_payload, attempts)
                    or (
                        action == "reason"
                        and self.REQUEST_ID_SUPPLIED_MARKER in stored_payload
                        and attempts < self.max_attempts
                    )
                ):
                    unstarted = (
                        result.get("operation_not_started") is True
                        or (
                            result.get("error_code") == "scheduler_queue_full"
                            and result.get("safe_to_retry") is True
                        )
                    )
                    con.execute(
                        "UPDATE async_jobs SET state='queued',attempts=CASE WHEN ? THEN MAX(0,attempts-1) ELSE attempts END,"
                        "result_json=?,error=?,lease_until=0,dispatch_not_before=0,updated_at=? WHERE job_id=?",
                        (int(unstarted), json_dumps(result, ensure_ascii=False, separators=(",", ":")),
                         str(result.get("error", "async job failed"))[:500], time.time(), job_id),
                    )
                    final = result
                elif retryable:
                    final = unknown_final
                    con.execute("UPDATE async_jobs SET state='outcome_unknown',result_json=?,error=?,lease_until=0,updated_at=? WHERE job_id=?", (unknown_result_json, final["error"][:500], time.time(), job_id))
                    if task_id and self.task_store is not None:
                        task_failure_reason = final["error"][:500]
                else:
                    con.execute("UPDATE async_jobs SET state='failed',result_json=?,error=?,lease_until=0,updated_at=? WHERE job_id=?", (json_dumps(result, ensure_ascii=False, separators=(",", ":")), str(result.get("error", "async job failed"))[:500], time.time(), job_id))
                    stats_counter = "failed"
                    final = result
                    if task_id and self.task_store is not None:
                        task_failure_reason = str(result.get("error", "async job failed"))
        if stats_counter is not None:
            with self._lock:
                self._stats[stats_counter] += 1

        # N06 Phase 3: External task and verification callbacks outside SQLite transaction
        if task_failure_reason is not None and task_id and self.task_store is not None:
            try:
                self.task_store.fail(task_id, reason=task_failure_reason)
            except Exception:
                pass
        if stats_counter == "completed":
            if task_id and self.task_store is not None:
                try:
                    from .agent_tasks import TaskCheckpoint
                    self.task_store.checkpoint(
                        task_id,
                        TaskCheckpoint(
                            phase=f"async_job:{action}:done",
                            next_action="complete",
                            evidence_ids=(artifact_id,) if artifact_id else (),
                        ),
                    )
                except Exception:
                    pass
        if self.debug_traces is not None and trace_id:
            try:
                trace_state = {"completed": "done", "failed": "failed", "cancelled": "cancelled"}.get(
                    stats_counter, "outcome_unknown" if final.get("outcome_unknown") else "queued",
                )
                if deferred_for_resource_release or deferred_for_queue_retry_seconds is not None:
                    self.debug_traces.update(trace_id, state="queued", error="")
                    self.debug_traces.event(trace_id, "deferred", {
                        "state": "queued", "attempts": int(row["attempts"]) + 1,
                    })
                else:
                    self.debug_traces.update(trace_id, output=final)
                    self.debug_traces.finish(
                        trace_id,
                        state=trace_state,
                        response=None,
                        error="" if trace_state == "done" else str(final.get("error") or f"async job {trace_state}"),
                    )
            except Exception:
                pass
        # A deferred attempt is still queued. Keep completion waiters
        # asleep until the job reaches a terminal state or their deadline.
        if not deferred_for_resource_release and deferred_for_queue_retry_seconds is None:
            self._event(job_id).set()
        if deferred_for_resource_release:
            self._defer_until_resource_release_finishes(job_id)
        if deferred_for_queue_retry_seconds is not None:
            self._schedule_dispatch_retry(job_id, deferred_for_queue_retry_seconds)
        return final

    def _expire_owned_attempt(
        self, con: sqlite3.Connection, *, job_id: str, attempt: int,
        now: float, uncertain_outcome: tuple[dict[str, Any], str] | None = None,
    ) -> dict[str, Any]:
        """Persist TTL expiry only while the caller holds this attempt's writer fence."""
        if uncertain_outcome is not None:
            state = "outcome_unknown"
            final, result_json = uncertain_outcome
        else:
            state = "expired"
            final = {
                "success": False, "state": state,
                "error": "async job expired before finalization",
                "error_code": "stale_attempt", "terminal": True, "retryable": False,
            }
            result_json = json_dumps(final, ensure_ascii=False, separators=(",", ":"))
        changed = con.execute(
            "UPDATE async_jobs SET state=?,result_json=?,artifact_id='',error=?,lease_until=0,dispatch_not_before=0,updated_at=? "
            "WHERE job_id=? AND state='running' AND attempts=? AND expires_at<=?",
            (state, result_json, final["error"][:500],
             now, job_id, attempt, now),
        ).rowcount
        if changed != 1:
            return {"success": False, "job_id": job_id, "error": "async job attempt ownership lost",
                    "error_code": "stale_attempt", "terminal": True, "retryable": False}
        return final

    def _invoke_executor_if_allowed(
        self, job_id: str, action: str, payload: dict[str, Any]
    ) -> dict[str, Any]:
        """Admit atomically, then run executor while reservation keeps unload deferred."""
        # Configuration may change while this job waits in the queue.
        rejection = self._action_capability_rejection(action)
        if rejection is not None:
            return rejection
        with self.inference_admission(action, job_id=job_id) as rejection:
            if rejection is not None:
                if rejection.get("error_code") == "resource_release_in_progress":
                    raise _ResourceReleaseDeferred(rejection)
                return {
                    "success": False,
                    "error": "async job cancelled before executor start",
                    "terminal": True,
                    "retryable": False,
                }
            return self.executor(action, payload)

    def _budget_persistence_callback(self, job_id: str, attempt: int) -> Callable[..., None]:
        def persist(snapshot: dict[str, Any], transaction: sqlite3.Connection | None = None) -> None:
            def update(con: sqlite3.Connection) -> None:
                row = con.execute(
                    "SELECT payload_json FROM async_jobs WHERE job_id=? AND state='running' AND attempts=? AND cancel_requested=0",
                    (job_id, attempt),
                ).fetchone()
                if row is None:
                    raise BudgetExceededError("async_attempt_lost_or_cancelled")
                payload = json.loads(str(row[0]))
                payload[self.EXECUTION_BUDGET_STATE] = snapshot
                changed = con.execute(
                    "UPDATE async_jobs SET payload_json=? WHERE job_id=? AND state='running' AND attempts=? AND cancel_requested=0",
                    (json_dumps(payload, ensure_ascii=False, separators=(",", ":")), job_id, attempt),
                ).rowcount
                if changed != 1:
                    raise BudgetExceededError("async_attempt_lost_or_cancelled")

            if transaction is not None:
                update(transaction)
            else:
                with self._lock, closing(self._connect()) as con:
                    with write_transaction(con, rollback_label="async execution budget", max_duration_seconds=2.0):
                        update(con)
        return persist

    def retry(self, job_id: str, root: str, **fields: Any) -> dict[str, Any]:
        self._reject_retired_fields(fields)
        if not isinstance(job_id, str) or not job_id.strip() or len(job_id) > 200:
            return {"success": False, "error": "invalid async job id", "terminal": True, "retryable": False}
        if not isinstance(root, str) or not root.strip() or not Path(root).is_absolute():
            return {"success": False, "error": "retry requires an absolute repository root", "terminal": True, "retryable": False}
        try:
            root_path = Path(root).expanduser().resolve(strict=True)
        except (OSError, RuntimeError):
            return {"success": False, "error": "retry repository root is unavailable", "terminal": True, "retryable": False}
        if not root_path.is_dir():
            return {"success": False, "error": "retry repository root is unavailable", "terminal": True, "retryable": False}
        row = self._row(job_id)
        if row is None:
            return {"success": False, "error": "async job not found", "terminal": True, "retryable": False}
        if float(row["expires_at"]) <= time.time():
            return self._expired_job_response(job_id, str(row["state"]), str(row["error"] or ""), str(row["result_json"] or ""))
        try:
            payload = json.loads(str(row["payload_json"] or "{}"))
            failure = json.loads(str(row["result_json"] or "{}"))
        except (TypeError, ValueError):
            payload, failure = None, None
        if not isinstance(payload, dict) or not isinstance(failure, dict):
            return {"success": False, "error": "stored retry record is invalid", "terminal": True, "retryable": False}
        try:
            job_root = Path(str(payload.get("root") or "")).expanduser().resolve(strict=True)
        except (OSError, RuntimeError):
            job_root = None
        if job_root != root_path:
            return {"success": False, "error": "async job not found in selected repository", "terminal": True, "retryable": False}
        if str(row["state"]) == "outcome_unknown" or failure.get("outcome_unknown") is True:
            return {"success": False, "job_id": job_id, "state": "outcome_unknown", "outcome_unknown": True, "error": "inspect and reconcile unknown outcome before retrying", "terminal": True, "retryable": False}
        action = str(row["action"])
        if not self._safe_retry_allowed(action, str(row["state"]), failure):
            return {"success": False, "job_id": job_id, "error": "async job is not eligible for safe retry", "terminal": True, "retryable": False}
        payload.pop("request_id", None)
        payload.pop(self.REQUEST_ID_SUPPLIED_MARKER, None)
        payload["request_id"] = uuid.uuid5(uuid.NAMESPACE_URL, f"local-ai-hub:async-retry:{job_id}").hex
        snapshot = payload.pop(self.EXECUTION_BUDGET_STATE, None)
        if not isinstance(snapshot, dict):
            return BudgetExceededError("persisted_allowance_unknown").result()
        budget_snapshot = payload.get(self.REQUEST_BUDGET_FIELD)
        if not isinstance(budget_snapshot, dict):
            return {"success": False, "error": "persisted request allowance is unknown", "terminal": True, "retryable": False}
        result = self._submit(
            action, payload, preserved_budget=snapshot,
            preserved_request_budget=budget_snapshot,
            _parent_budget_id=str(payload.get(self.PARENT_BUDGET_ID) or ""),
        )
        if result.get("success") is True:
            return {**result, "retried_from_job_id": job_id}
        return result

    def status(self, job_id: str, **fields: Any) -> dict[str, Any]:
        self._reject_retired_fields(fields)
        row = self._status_row(job_id)
        if not row: return {"success": False, "error": "async job not found", "terminal": True, "retryable": False}
        if float(row["expires_at"]) <= time.time() and row["state"] in self.TERMINAL_STATES:
            return self._expired_job_response(
                job_id, str(row["state"]), str(row["error"] or ""), str(row["result_json"] or ""),
            )
        state = str(row["state"])
        result_error = ""
        if state == "done":
            _, result_error = self._read_done_result(row["artifact_id"], row["result_json"])
        if result_error:
            state = "outcome_unknown"
        job_age_ms = max(0.0, (time.time() - float(row["created_at"])) * 1000.0)
        queue_age_ms = self._queue_age_ms(state, row["attempts"], job_age_ms)
        result = {
            "success": True,
            "job_id": job_id,
            "state": state,
            "outcome_unknown": state == "outcome_unknown",
            "attempts": int(row["attempts"]),
            "cancel_requested": bool(row["cancel_requested"]),
            "updated_at": float(row["updated_at"]),
            "job_age_ms": job_age_ms,
            "in_progress": state in {"queued", "running"},
            "terminal": state in self.TERMINAL_STATES,
            "retryable": state in {"queued", "running"},
            "next_action": "wait" if state in {"queued", "running"} else "inspect_result",
            "admission": self._admission("accepted", "job_persisted", retryable=False, queue_age_ms=queue_age_ms),
        }
        if queue_age_ms is not None:
            result["queue_age_ms"] = result["admission"]["queue_age_ms"]
        if state in {"outcome_unknown", "cancelled"}:
            result.update(self._safe_failure_metadata(str(row["result_json"] or "")))
        current_stage = state
        progress = None
        try:
            with self._lock, closing(self._connect()) as con:
                progress = con.execute(
                    "SELECT progress_percent,current_stage FROM async_job_progress WHERE job_id=? AND attempt=?",
                    (job_id, int(row["attempts"])),
                ).fetchone()
        except sqlite3.DatabaseError:
            progress = None
        if progress is not None and state != "queued":
            if state == "running":
                current_stage = str(progress[1])
        progress_percent, progress_available = job_progress(state, progress[0] if progress is not None else None)
        result.update(progress_percent=progress_percent, current_stage=current_stage, progress_available=progress_available)
        if result_error:
            result["error"] = result_error
        elif state == "outcome_unknown":
            result["error"] = str(row["error"] or "async job outcome unknown")
        elif state == "cancelled" and row["error"]:
            result["error"] = str(row["error"])
        elif state == "failed":
            result.update(self._safe_failure_metadata(str(row["result_json"] or "")))
            error_detail = self._safe_failure_detail(str(row["result_json"] or ""))
            if error_detail:
                result["error_detail"] = error_detail
        result["admission_state"] = result["admission"]["state"]
        if "trace_id" in row.keys(): result["trace_id"] = str(row["trace_id"] or "")
        return result

    def inventory(
        self, root: str, *, state: str = "", action: str = "", since_seconds: int = 0,
        limit: int = 50, offset: int = 0, sort: str = "created_at", descending: bool = True,
    ) -> dict[str, Any]:
        # Existing jobs remain inspectable when new submissions are disabled.
        if not isinstance(root, str) or not root.strip() or not Path(root).is_absolute():
            raise ValueError("async-job inventory requires an absolute repository root")
        root_path = Path(root).expanduser().resolve(strict=True)
        if not root_path.is_dir():
            raise ValueError("async-job inventory root must be a directory")
        if (not isinstance(state, str) or len(state) > 32 or state != state.strip()
                or "\x00" in state or (state and state not in self.TERMINAL_STATES | {"queued", "running"})):
            raise ValueError("invalid async-job state filter")
        if not isinstance(action, str) or len(action) > 32 or action != action.strip() or "\x00" in action:
            raise ValueError("invalid async-job action filter")
        if action and action not in self.ACTIONS:
            raise ValueError("invalid async-job action filter")
        if type(since_seconds) is not int or since_seconds not in {0, 3600, 86400, 604800, 2592000}:
            raise ValueError("invalid async-job time filter")
        if type(limit) is not int or not 1 <= limit <= 100:
            raise ValueError("async-job inventory limit must be between 1 and 100")
        if type(offset) is not int or not 0 <= offset <= (1 << 31) - 1:
            raise ValueError("invalid async-job inventory offset")
        sort_column = ({
            "created_at": "j.created_at", "updated_at": "j.updated_at",
            "state": "j.state", "action": "j.action",
        }.get(sort) if isinstance(sort, str) else None)
        if sort_column is None or type(descending) is not bool:
            raise ValueError("invalid async-job inventory sort")
        now = time.time()
        filters = [
            "json_valid(j.payload_json)",
            "json_type(j.payload_json,'$.root')='text'",
            "json_extract(j.payload_json,'$.root')=?",
        ]
        values: list[Any] = [str(root_path)]
        if state:
            filters.append("j.state=?")
            values.append(state)
        if action:
            filters.append("j.action=?")
            values.append(action)
        if since_seconds:
            filters.append("j.created_at>=?")
            values.append(now - since_seconds)
        where = " AND ".join(filters)
        direction = "DESC" if descending else "ASC"
        with closing(self._connect()) as con:
            con.row_factory = sqlite3.Row
            # Keep the count and page in the same SQLite read snapshot.
            con.execute("BEGIN")
            total = int(con.execute(f"SELECT COUNT(*) FROM async_jobs AS j WHERE {where}", values).fetchone()[0])
            rows = con.execute(
                "SELECT j.job_id,j.action,j.state,j.created_at,j.updated_at,j.attempts,"
                "j.cancel_requested,j.task_id,j.error,j.result_json,p.progress_percent "
                "FROM async_jobs AS j LEFT JOIN async_job_progress AS p "
                "ON p.job_id=j.job_id AND p.attempt=j.attempts "
                f"WHERE {where} ORDER BY {sort_column} {direction},j.job_id DESC LIMIT ? OFFSET ?",
                (*values, limit + 1, offset),
            ).fetchall()
        has_more = len(rows) > limit
        jobs = []
        for row in rows[:limit]:
            state_value = str(row["state"])
            progress_value, progress_valid = job_progress(state_value, row["progress_percent"])
            item = {
                "job_id": str(row["job_id"]), "action": str(row["action"]), "state": state_value,
                "created_at": float(row["created_at"]), "updated_at": float(row["updated_at"]),
                "attempts": int(row["attempts"]), "cancel_requested": bool(row["cancel_requested"]),
                "progress_percent": progress_value, "progress_available": progress_valid,
                "error_available": state_value in {"failed", "outcome_unknown"} and bool(row["error"]),
            }
            if state_value == "failed":
                try:
                    failure = json.loads(str(row["result_json"] or "{}"))
                except (TypeError, ValueError):
                    failure = {}
                if isinstance(failure, dict) and self._safe_retry_allowed(
                    str(row["action"]), state_value, failure,
                ):
                    item["safe_to_retry"] = True
            task_id = str(row["task_id"] or "")
            if task_id:
                item["task_id"] = task_id
            if state_value == "failed":
                item.update(self._safe_failure_metadata(str(row["result_json"] or "")))
            jobs.append(item)
        return {
            "success": True, "async_jobs": jobs, "has_more": has_more,
            "next_offset": offset + limit if has_more else None, "total": total,
        }

    def wait(self, job_id: str, timeout_seconds: float, **fields: Any) -> dict[str, Any]:
        self._reject_retired_fields(fields)
        try:
            valid_timeout = (type(timeout_seconds) in (int, float)
                             and math.isfinite(timeout_seconds) and timeout_seconds >= 0)
        except OverflowError:
            valid_timeout = False
        if not valid_timeout:
            return {"success": False, "error": "timeout_seconds must be a finite nonnegative number",
                    "operation_not_started": True, "terminal": True, "retryable": False}
        started = time.perf_counter()
        # A zero-duration wait is a status snapshot, never a request to wait
        # for the configured maximum. Honor short caller deadlines as well.
        timeout = max(0.0, min(self.wait_max_seconds, float(timeout_seconds)))
        from .monotonic_deadline import current_deadline

        deadline = current_deadline()
        if deadline is not None:
            timeout = min(timeout, deadline.remaining_seconds)
        status = self.status(job_id)
        if timeout > 0 and status.get("success") and status.get("state") in {"queued", "running"}:
            with self._lock:
                event = self._events.setdefault(job_id, threading.Event())
            status = self.status(job_id)
            if not (status.get("success") and status.get("state") in {"queued", "running"}):
                with self._lock:
                    event.set()
                    if self._events.get(job_id) is event:
                        self._events.pop(job_id, None)
            else:
                if deadline is not None:
                    timeout = min(timeout, deadline.remaining_seconds)
                event.wait(timeout)
        result = self.status(job_id) if timeout > 0 else status
        result["wait_timeout_seconds"] = timeout
        if self.telemetry is not None:
            try:
                elapsed_ms = max(0.0, (time.perf_counter() - started) * 1000.0)
                self.telemetry.record(
                    event_type="coordination", action="async_wait",
                    success=bool(result.get("success")), duration_ms=elapsed_ms,
                    wait_count=1, wait_duration_ms=elapsed_ms,
                )
            except Exception:
                pass
        return result

    def diagnostic_result(self, *, job_id: str = "", artifact_id: str = "") -> bool | None:
        """Classify retained output using request metadata, never result_json."""
        from .agent_surface import DIAGNOSTIC_MCP_ACTIONS

        if not job_id and not artifact_id:
            return None
        selector, identifier = ("job_id", job_id) if job_id else ("artifact_id", artifact_id)

        def read() -> Any:
            with closing(self._connect()) as con:
                return con.execute(
                    f"SELECT action,payload_json FROM async_jobs WHERE {selector}=? LIMIT 1",
                    (identifier,),
                ).fetchone()

        row = retry_busy(read, retries=3)
        if row is None:
            return None
        if any(row[0] in actions for actions in DIAGNOSTIC_MCP_ACTIONS.values()):
            return True
        try:
            payload = json.loads(row[1])
        except (ValueError, TypeError):
            return True  # Unclassifiable retained detail stays operator-only.
        return isinstance(payload, dict) and payload.get("include_diagnostics") is True

    def result(self, job_id: str, **fields: Any) -> dict[str, Any]:
        self._reject_retired_fields(fields)
        row = self._row(job_id)
        if not row: return {"success": False, "error": "async job not found", "terminal": True, "retryable": False}
        state = str(row["state"])
        if state == "expired" or (float(row["expires_at"]) <= time.time() and state in self.TERMINAL_STATES):
            return self._expired_job_response(
                job_id, state, str(row["error"] or ""), str(row["result_json"] or ""),
            )
        if state == "cancelled":
            result = {
                **self._safe_failure_metadata(str(row["result_json"] or "")),
                "success": True, "job_id": job_id, "state": state, "cancel_requested": True,
                "terminal": True, "retryable": False,
            }
            if row["error"]:
                result["error"] = str(row["error"])
            return result
        if row["state"] != "done":
            result = {"success": False, "job_id": job_id, "state": state, "error": str(row["error"] or "async job is not complete"), "outcome_unknown": state == "outcome_unknown", "in_progress": state in {"queued", "running"}, "terminal": state in self.TERMINAL_STATES, "retryable": False}
            if state in {"queued", "running"}:
                result.update(waiting=True, next_action="wait")
            if state in {"outcome_unknown", "failed"}:
                result.update(self._safe_failure_metadata(str(row["result_json"] or "")))
            if state == "failed":
                error_detail = self._safe_failure_detail(str(row["result_json"] or ""))
                if error_detail:
                    result["error_detail"] = error_detail
            return result
        artifact_id = str(row["artifact_id"] or "").strip()
        value, result_error = self._read_done_result(artifact_id, row["result_json"])
        if result_error:
            return {
                **self._safe_failure_metadata(str(row["result_json"] or "")),
                "success": False, "job_id": job_id, "state": "outcome_unknown",
                "error": result_error, "outcome_unknown": True, "terminal": True, "retryable": False,
            }
        return {"success": True, "job_id": job_id, "state": "done", "artifact_id": artifact_id, "result": value, "terminal": True, "retryable": False}

    def cancel(self, job_id: str, **fields: Any) -> dict[str, Any]:
        self._reject_retired_fields(fields)
        with self._lock, closing(self._connect()) as con, write_transaction(
            con, max_duration_seconds=5.0, rollback_label="async job cancellation"
        ):
            row = con.execute(
                "SELECT state,trace_id,attempts,result_json FROM async_jobs WHERE job_id=?", (job_id,)
            ).fetchone()
            if not row: return {"success": False, "error": "async job not found", "terminal": True, "retryable": False}
            state = str(row[0])
            trace_id = str(row[1] or "")
            try:
                previous_result = json.loads(row[3] or "{}")
            except (TypeError, ValueError, RecursionError):
                previous_result = {}
            confirmed_unstarted = (
                isinstance(previous_result, dict)
                and (
                    previous_result.get("operation_not_started") is True
                    or (
                        previous_result.get("error_code") == "scheduler_queue_full"
                        and previous_result.get("safe_to_retry") is True
                    )
                )
            )
            queued_uncertain = state == "queued" and int(row[2] or 0) > 0 and not confirmed_unstarted
            if state == "cancelled":
                admission = self._admission("accepted", "capacity_available", retryable=False)
                return {"success": True, "job_id": job_id, "state": "cancelled", "cancel_requested": True, "terminal": True, "retryable": False, "admission": admission, "admission_state": admission["state"]}
            if state in {"done", "failed", "expired", "outcome_unknown"}:
                return {"success": False, "job_id": job_id, "state": state,
                        "error": "async job is already terminal", "terminal": True, "retryable": False,
                        **({"outcome_unknown": True} if state == "outcome_unknown" else {})}
            delayed = self._delayed_dispatch.pop(job_id, None)
            if delayed is not None:
                delayed.cancel()
            now = time.time()
            changed = con.execute(
                "UPDATE async_jobs SET cancel_requested=1,"
                "state=CASE WHEN state='queued' AND ? THEN 'outcome_unknown' "
                "WHEN state='queued' THEN 'cancelled' ELSE state END,"
                "error=CASE WHEN state='queued' AND ? "
                "THEN 'async job outcome unknown after cancelled attempt' ELSE error END,"
                "lease_until=MIN(lease_until,?),dispatch_not_before=0,updated_at=? WHERE job_id=? AND cancel_requested=0",
                (int(queued_uncertain), int(queued_uncertain),
                 now + _CANCEL_RECOVERY_GRACE_SECONDS, now, job_id),
            ).rowcount
        cleanup_confirmed = self._cleanup_processes(job_id)
        if state == "queued" and not cleanup_confirmed:
            error = "async process cleanup unconfirmed"
            with self._lock, closing(self._connect()) as con, write_transaction(
                con, max_duration_seconds=5.0, rollback_label="async job cancellation recovery"
            ):
                previous = con.execute(
                    "SELECT result_json FROM async_jobs WHERE job_id=?", (job_id,)
                ).fetchone()
                try:
                    receipt = json.loads(previous[0] or "{}") if previous else {}
                except (TypeError, ValueError, RecursionError):
                    receipt = {}
                if not isinstance(receipt, dict):
                    receipt = {}
                receipt.update(outcome_unknown=True, cleanup_unconfirmed=True)
                con.execute(
                    "UPDATE async_jobs SET state='outcome_unknown',result_json=?,error=?,lease_until=0,updated_at=? WHERE job_id=?",
                    (json_dumps(receipt, ensure_ascii=False, separators=(",", ":")), error, time.time(), job_id),
                )
        if changed and cleanup_confirmed and not queued_uncertain:
            self._stats["cancelled"] += 1
        # Running cancellation is only a request until the worker records its
        # terminal outcome. Do not wake waiters with a stale `running` state.
        if state == "queued":
            self._event(job_id).set()
        if self.debug_traces is not None and trace_id and state == "queued":
            try:
                self.debug_traces.finish(
                    trace_id,
                    state="cancelled" if cleanup_confirmed and not queued_uncertain else "outcome_unknown",
                    error=("async process cleanup unconfirmed" if not cleanup_confirmed else
                           "async job outcome unknown after cancelled attempt" if queued_uncertain else
                           "async job cancelled before execution"),
                )
            except Exception: pass
        admission = self._admission("accepted", "capacity_available", retryable=False)
        if queued_uncertain and cleanup_confirmed:
            return {
                "success": False, "job_id": job_id, "state": "outcome_unknown",
                "error": "async job outcome unknown after cancelled attempt",
                "outcome_unknown": True, "cancel_requested": True,
                "terminal": True, "retryable": False,
                "admission": admission, "admission_state": admission["state"],
            }
        if state == "queued" and not cleanup_confirmed:
            return {
                "success": False,
                "job_id": job_id,
                "state": "outcome_unknown",
                "error": "async process cleanup unconfirmed",
                "outcome_unknown": True,
                "cleanup_unconfirmed": True,
                "cancel_requested": True,
                "terminal": True,
                "retryable": False,
                "admission": admission,
                "admission_state": admission["state"],
            }
        final_state = "cancelled" if state == "queued" else "running"
        return {
            "success": True,
            "job_id": job_id,
            "state": final_state,
            "cancel_requested": True,
            "cleanup_unconfirmed": not cleanup_confirmed,
            "in_progress": final_state == "running",
            "terminal": final_state == "cancelled",
            "retryable": False,
            "admission": admission,
            "admission_state": admission["state"],
        }

    def recover(self) -> int:
        if self._shutdown.is_set():
            return 0
        cancelled_ids: list[tuple[str, str]] = []
        unknown_ids: list[tuple[str, str]] = []
        now = time.time()
        with self._lock, closing(self._connect()) as con:
            rows = con.execute("SELECT job_id,state,action,attempts,cancel_requested,trace_id,payload_json,lease_until,dispatch_not_before,updated_at FROM async_jobs WHERE state IN ('queued','running')").fetchall(); ids: list[tuple[str, str]] = []
            for job_id, state, action, attempts, cancelled, trace_id, payload_json, lease_until, dispatch_not_before, updated_at in rows:
                # A live worker may still own this attempt or be confirming cancellation.
                if state == "running" and float(lease_until or 0) > now:
                    continue
                # Recovery may race a live manager. Change the row only if every
                # field used for this decision still matches the selected snapshot.
                cas = "job_id=? AND state IS ? AND attempts IS ? AND cancel_requested IS ? AND lease_until IS ? AND dispatch_not_before IS ? AND updated_at IS ?"
                expected = (job_id, state, attempts, cancelled, lease_until, dispatch_not_before, updated_at)
                if cancelled:
                    uncertain = state == "running" or int(attempts or 0) > 0
                    recovered_state = "outcome_unknown" if uncertain else "cancelled"
                    error = "async job outcome unknown after cancellation and restart" if uncertain else ""
                    cursor = con.execute(
                        f"UPDATE async_jobs SET state=?,error=?,lease_until=0,dispatch_not_before=0,updated_at=? WHERE {cas}",
                        (recovered_state, error, time.time(), *expected),
                    )
                    if cursor.rowcount == 1:
                        (unknown_ids if uncertain else cancelled_ids).append((str(job_id), str(trace_id or "")))
                elif (state == "running" or int(attempts or 0) > 0) and int(attempts or 0) > 0 and not self._can_replay_after_interruption(action, payload_json, int(attempts or 0)):
                    error = "async job outcome unknown after restart; safe replay unavailable"
                    cursor = con.execute(
                        f"UPDATE async_jobs SET state='outcome_unknown',lease_until=0,dispatch_not_before=0,error=?,updated_at=? WHERE {cas}",
                        (error, time.time(), *expected),
                    )
                    if cursor.rowcount == 1:
                        unknown_ids.append((str(job_id), str(trace_id or "")))
                elif state == "queued" and (
                    float(lease_until or 0) > now or float(dispatch_not_before or 0) > now
                ):
                    # Preserve active leases and delayed dispatches across restart.
                    # tick will dispatch a queued job once its persisted deadline is due.
                    continue
                else:
                    cursor = con.execute(
                        f"UPDATE async_jobs SET state='queued',lease_until=0,updated_at=? WHERE {cas}",
                        (time.time(), *expected),
                    )
                    if cursor.rowcount == 1:
                        ids.append((str(job_id), str(trace_id or "")))
            con.commit()
        for job_id, trace_id in cancelled_ids:
            self._event(job_id).set()
            self._stats["cancelled"] += 1
            if self.debug_traces is not None and trace_id:
                try: self.debug_traces.finish(trace_id, state="cancelled", error="async job cancelled during recovery")
                except Exception: pass
        for job_id, trace_id in unknown_ids:
            self._event(job_id).set()
            if self.debug_traces is not None and trace_id:
                try: self.debug_traces.finish(trace_id, state="outcome_unknown", error="async job outcome unknown after restart; safe replay unavailable")
                except Exception: pass
        for job_id, trace_id in ids:
            if self.debug_traces is not None and trace_id:
                try:
                    self.debug_traces.update(trace_id, state="queued")
                    self.debug_traces.event(trace_id, "recovered", {"job_id": job_id})
                except Exception:
                    pass
            self._event(job_id); self._dispatch(job_id)
        self._stats["recovered"] += len(ids); return len(ids)

    def tick(self) -> None:
        if self._shutdown.is_set():
            return
        now = time.time()
        unknown_traces: list[tuple[str, str]] = []
        interrupted_jobs: list[str] = []
        with self._lock, closing(self._connect()) as con:
            expiring = con.execute(
                "SELECT job_id,state,error,result_json FROM async_jobs WHERE state IN ('done','failed','cancelled','outcome_unknown') AND expires_at<?",
                (now,),
            ).fetchall()
            expired = 0
            for job_id, previous_state, previous_error, result_json in expiring:
                try:
                    result_value = json.loads(str(result_json or "{}"))
                except (TypeError, ValueError):
                    result_value = {"_async_original_result_json": str(result_json or "")}
                if not isinstance(result_value, dict):
                    result_value = {"_async_original_result": result_value}
                result_value["_async_expiry"] = {
                    "state": str(previous_state),
                    "error": str(previous_error or ""),
                }
                cursor = con.execute(
                    "UPDATE async_jobs SET state='expired',result_json=?,dispatch_not_before=0,updated_at=? WHERE job_id=? AND state=? AND expires_at<?",
                    (json_dumps(result_value, ensure_ascii=False, separators=(",", ":")), now, job_id, previous_state, now),
                )
                expired += cursor.rowcount
            # Periodic tombstone purge: evict expired jobs whose retention period has lapsed
            purged = con.execute("DELETE FROM async_jobs WHERE state='expired' AND updated_at<?", (now - self.result_ttl_seconds,)).rowcount
            # Progress is inserted only for an existing job under the same lock.
            # Sweep old orphans once, then only when a job was actually purged.
            if purged or not self._progress_orphans_checked:
                con.execute("DELETE FROM async_job_progress WHERE NOT EXISTS (SELECT 1 FROM async_jobs j WHERE j.job_id=async_job_progress.job_id)")
            # Older cancellation requests may still carry a long original lease.
            # Cancellation stops renewal, so bound the recovery grace from its timestamp.
            con.execute(
                "UPDATE async_jobs SET lease_until=MIN(lease_until,updated_at+?) "
                "WHERE state='running' AND cancel_requested=1 AND lease_until>updated_at+?",
                (_CANCEL_RECOVERY_GRACE_SECONDS, _CANCEL_RECOVERY_GRACE_SECONDS),
            )
            stuck = con.execute("SELECT job_id, action, attempts, cancel_requested, payload_json, trace_id FROM async_jobs WHERE state='running' AND lease_until<?", (now,)).fetchall()
            for s_id, s_action, s_att, s_canc, payload_json, trace_id in stuck:
                s_attempts = int(s_att or 0)
                if s_canc or (s_attempts > 0 and not self._can_replay_after_interruption(s_action, payload_json, s_attempts)):
                    state = "outcome_unknown"
                    error = ("async job outcome unknown after cancellation and lease expiry" if s_canc
                             else "async job outcome unknown after lease expiry; safe replay unavailable")
                    changed = con.execute(
                        "UPDATE async_jobs SET state=?,lease_until=0,dispatch_not_before=0,error=?,updated_at=? "
                        "WHERE job_id=? AND state='running' AND lease_until<? AND attempts=? AND cancel_requested=?",
                        (state, error, now, str(s_id), now, s_attempts, s_canc),
                    ).rowcount
                    if not changed:
                        continue
                    if trace_id:
                        unknown_traces.append((str(trace_id), error))
                    interrupted_jobs.append(str(s_id))
                else:
                    con.execute(
                        "UPDATE async_jobs SET state='queued',lease_until=0,dispatch_not_before=0,updated_at=? "
                        "WHERE job_id=? AND state='running' AND lease_until<? AND attempts=? AND cancel_requested=?",
                        (now, str(s_id), now, s_attempts, s_canc),
                    )
            rows = con.execute(
                """SELECT job_id FROM async_jobs
                   WHERE state='queued' AND dispatch_not_before<=? AND lease_until<?
                   ORDER BY (
                       COALESCE(CAST(json_extract(payload_json, '$.priority') AS INTEGER), 0) +
                       MIN(9, MAX(0, CAST((? - created_at) / 30.0 AS INTEGER)))
                   ) DESC, created_at ASC""",
                (now, now, now),
            ).fetchall()
            delayed_ids = set(self._delayed_dispatch)
            active_rows = con.execute("SELECT job_id FROM async_jobs WHERE state IN ('queued','running')").fetchall()
            active_ids = {str(r[0]) for r in active_rows}
            for jid in list(self._events.keys()):
                if jid not in active_ids:
                    self._events[jid].set()
                    self._events.pop(jid, None)
            con.commit()
            self._progress_orphans_checked = True
        self._stats["expired"] += int(expired or 0)
        for job_id in interrupted_jobs:
            self._event(job_id).set()
        if self.debug_traces is not None:
            for trace_id, error in unknown_traces:
                try:
                    self.debug_traces.finish(trace_id, state="outcome_unknown", error=error)
                except Exception:
                    pass
        for (job_id,) in rows[:self.max_pending]:
            # A retry reuses the job event; clear the previous attempt's
            # completion signal before a delayed or immediate next attempt.
            self._event(str(job_id)).clear()
            if str(job_id) not in delayed_ids:
                self._dispatch(str(job_id))

    def __enter__(self) -> "AsyncJobManager":
        return self

    def __exit__(self, _exc_type: Any, _exc: Any, _tb: Any) -> None:
        self.close()

    def close(self) -> dict[str, bool] | None:
        self._shutdown.set()
        with self._lock:
            waiters = list(self._events.values())
            workers = list(self._workers)
            dispatchers = list(self._dispatchers)
            delayed = list(self._delayed_dispatch.values())
            resource_release_workers = list(self._resource_release_workers.values())
            self._delayed_dispatch.clear()
            self._resource_release_waiters.clear()
        persistence_error = None
        try:
            with self._lock:
                if not getattr(self, "_close_persisted", False):
                    with closing(self._connect()) as con:
                        con.execute(
                            "UPDATE async_jobs SET cancel_requested=1,"
                            "state=CASE WHEN state='queued' AND attempts=0 THEN 'cancelled' "
                            "WHEN state='queued' THEN 'outcome_unknown' ELSE state END,"
                            "error=CASE WHEN state='queued' AND attempts>0 "
                            "THEN 'async job outcome unknown after shutdown' ELSE error END,updated_at=? "
                            "WHERE state IN ('queued','running')", (time.time(),)
                        )
                        con.commit()
                    self._close_persisted = True
        except sqlite3.Error as exc:
            # Complete local cleanup before surfacing durable cancellation failure.
            persistence_error = exc
        for timer in delayed:
            timer.cancel()
        for event in waiters:
            event.set()
        for job_id in {key[0] if isinstance(key, tuple) else key for key in list(self._processes)}:
            self._cleanup_processes(job_id)
        deadline = time.monotonic() + 1.5
        current = threading.current_thread()
        for worker in dispatchers + workers + resource_release_workers:
            if worker is current:
                continue
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            if isinstance(worker, threading.Thread):
                if worker.is_alive():
                    worker.join(timeout=remaining)
            else:
                try:
                    worker.result(timeout=remaining)
                except TimeoutError:
                    pass
                except Exception:
                    pass
        with self._lock:
            self._dispatchers = {
                worker for worker in self._dispatchers
                if (worker.is_alive() if isinstance(worker, threading.Thread) else not worker.done())
            }
            self._workers = {
                worker for worker in self._workers
                if isinstance(worker, threading.Thread) and worker.is_alive()
            } | {
                worker for worker in self._workers
                if isinstance(worker, Future) and not worker.done()
            }
            workers_pending = bool(self._dispatchers or self._workers) or any(
                worker.is_alive() for worker in resource_release_workers
            )
        if persistence_error is not None:
            raise persistence_error
        if workers_pending:
            return {"success": False, "cleanup_unconfirmed": True}
        return None

    def stats(self) -> dict[str, Any]:
        def read() -> dict[str, int]:
            with closing(self._connect()) as con:
                return {str(state): int(count) for state, count in con.execute("SELECT state,COUNT(*) FROM async_jobs GROUP BY state")}
        all_counts = retry_busy(read, retries=3)
        counts = dict(sorted(all_counts.items())[: self.stats_max_items])
        with self._lock:
            current_stats = dict(self._stats)
        return {"enabled": self.enabled, "counts": counts, "counts_total": len(all_counts), "counts_truncated": len(all_counts) > self.stats_max_items, "counts_limit": self.stats_max_items, "wait_max_seconds": self.wait_max_seconds, **current_stats}
