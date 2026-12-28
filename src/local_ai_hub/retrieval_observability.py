"""Content-free retrieval diagnostics and retained daily aggregates."""
from __future__ import annotations

from contextlib import closing
from datetime import datetime, timedelta, timezone
import json
import sqlite3
import threading
import time
from typing import Any

_BACKENDS = {"request", "request_adaptive", "request_hybrid", "request_deterministic", "deterministic",
             "code_index", "preprocessor", "serena", "rag", "lexical", "path_inventory"}
_STATES = {"used", "skipped", "degraded", "pending", "failed", "timeout"}
_REASONS = {"none", "policy", "confident_builtin", "deadline", "unavailable", "busy", "error", "empty",
            "malformed", "fallback_failed", "unknown", "revision_unavailable", "disabled", "not_configured"}
_CACHES = {"hit", "miss", "coalesced", "unknown"}


class BackendTimings:
    """Measure execution time in the worker, including failed calls."""
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._times: dict[str, float] = {}
        self._queues: dict[str, float] = {}

    def submit(self, executor: Any, backend: str, function: Any, *args: Any, **kwargs: Any) -> Any:
        submitted = time.perf_counter()
        def run() -> Any:
            with self._lock:
                self._queues[backend] = (time.perf_counter() - submitted) * 1000
            return self.call(backend, function, *args, **kwargs)
        return executor.submit(run)

    def queue_snapshot(self) -> dict[str, float]:
        with self._lock:
            return dict(self._queues)

    def call(self, backend: str, function: Any, *args: Any, **kwargs: Any) -> Any:
        start = time.perf_counter()
        try:
            return function(*args, **kwargs)
        finally:
            elapsed = (time.perf_counter() - start) * 1000
            with self._lock:
                self._times[backend] = self._times.get(backend, 0.0) + elapsed

    def snapshot(self) -> dict[str, float]:
        with self._lock:
            return dict(self._times)


def emit_detail(telemetry: Any, backend: str, state: str, reason: str = "none", *,
                duration_ms: float | None = None, evidence_count: int | None = None,
                cache: str = "unknown", queue_ms: float | None = None,
                fallback_ms: float | None = None) -> None:
    if backend not in _BACKENDS or state not in _STATES or getattr(telemetry, "mode", None) in {"off", "minimal", "unavailable"}:
        return
    try:
        if telemetry is not None:
            from .retrieval_trace import trace_metadata
            telemetry.record_snapshot("retrieval_detail", {
                "backend": backend, "state": state, "reason": reason if reason in _REASONS else "unknown",
                "cache": cache if cache in _CACHES else "unknown",
                "duration_ms": round(max(0.0, duration_ms), 3) if duration_ms is not None else None,
                "evidence_count": max(0, int(evidence_count)) if evidence_count is not None else None,
                "queue_ms": round(max(0.0, queue_ms), 3) if queue_ms is not None else None,
                "fallback_ms": round(max(0.0, fallback_ms), 3) if fallback_ms is not None else None,
                **trace_metadata(),
            })
    except Exception:
        pass


def emit_context_details(telemetry: Any, result: dict[str, Any], timings: BackendTimings) -> None:
    retrieval = result.get("retrieval")
    if not isinstance(retrieval, dict):
        return
    states = retrieval.get("backend_states", {})
    if not isinstance(states, dict):
        return
    selection = retrieval.get("backend_selection") or {}
    warnings = retrieval.get("warnings") or []
    reasons = retrieval.get("backend_reasons") or {}
    elapsed = timings.snapshot()
    queues = timings.queue_snapshot()
    for backend, state in states.items():
        if backend not in _BACKENDS or backend == "request" or state not in _STATES:
            continue
        reason = reasons.get(backend, "none") if isinstance(reasons, dict) else "none"
        messages = [str(w) for w in warnings if str(w).startswith(backend)]
        if any("timeout" in w for w in messages):
            state, reason = "timeout", "deadline"
        elif any("busy" in w for w in messages):
            reason = "busy"
        elif state == "degraded" and reason == "none":
            reason = "error" if messages else "unavailable"
        elif state == "skipped" and reason == "none":
            reason = ("confident_builtin" if selection.get("decision") == "builtin_confident" else
                      "deadline" if selection.get("decision") == "deadline_exhausted" else "unknown")
        emit_detail(telemetry, backend, state, reason, duration_ms=elapsed.get(backend), queue_ms=queues.get(backend))


def emit_request_detail(telemetry: Any, result: dict[str, Any], duration_ms: float) -> None:
    cache_info = result.get("workspace_cache") or {}
    cache = ("coalesced" if result.get("coalesced") or (isinstance(cache_info, dict) and cache_info.get("coalesced"))
             else "hit" if result.get("cache_hit") or (isinstance(cache_info, dict) and cache_info.get("hit"))
             else "miss" if "cache_hit" in result or "workspace_cache" in result else "unknown")
    if isinstance(cache_info, dict) and cache == "unknown":
        cache = "unknown"
    evidence = result.get("evidence")
    count = len(evidence) if isinstance(evidence, list) else None
    success = result.get("success") is True
    source = result.get("context_source")
    retrieval = result.get("retrieval") or {}
    backend = ("request_adaptive" if source in {"adaptive-hybrid", "deterministic-fast-fallback"}
               or (isinstance(retrieval, dict) and retrieval.get("quality_first"))
               else "request_deterministic" if source in {"deterministic", "deterministic-fast"}
               else "request_hybrid" if source == "hybrid" else "request")
    emit_detail(telemetry, backend, "used" if success else "failed",
                "empty" if success and count == 0 else "none" if success else "error",
                duration_ms=duration_ms, evidence_count=count, cache=cache)


def _ensure_rollups(con: sqlite3.Connection) -> None:
    exists = con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='retrieval_daily'").fetchone()
    if exists:
        return
    con.execute("""CREATE TABLE retrieval_daily (
        day TEXT NOT NULL, family TEXT NOT NULL, backend TEXT NOT NULL, state TEXT NOT NULL,
        reason TEXT NOT NULL, cache TEXT NOT NULL, count INTEGER NOT NULL,
        duration_sum REAL NOT NULL, duration_count INTEGER NOT NULL, duration_max REAL NOT NULL,
        evidence_sum INTEGER NOT NULL, evidence_measured INTEGER NOT NULL,
        PRIMARY KEY(day,family,backend,state,reason,cache))""")
    # Include retained events from versions that only wrote snapshots.
    for created, name, payload in con.execute(
        "SELECT created_at,name,metrics_json FROM snapshots WHERE name IN ('retrieval_fallback','retrieval_detail')"
    ):
        _add_rollup(con, created, name, payload)


def _add_rollup(con: sqlite3.Connection, created: float, name: str, payload: str) -> None:
    try:
        data = json.loads(payload)
        if not isinstance(data, dict):
            return
        if name == "retrieval_fallback":
            if data.get("kind") not in {"adaptive_to_deterministic", "semantic_to_lexical"}:
                return
            backend, state, reason, cache = data["kind"], "used", str(data.get("reason", "other"))[:80], "unknown"
        else:
            backend_value, state_value = data.get("backend"), data.get("state")
            if not isinstance(backend_value, str) or not isinstance(state_value, str):
                return
            backend, state = backend_value, state_value
            if backend not in _BACKENDS or state not in _STATES:
                return
            reason_value, cache_value = data.get("reason"), data.get("cache")
            reason = reason_value if isinstance(reason_value, str) and reason_value in _REASONS else "unknown"
            cache = cache_value if isinstance(cache_value, str) and cache_value in _CACHES else "unknown"
        day = datetime.fromtimestamp(created, timezone.utc).date().isoformat()
        duration = data.get("duration_ms")
        measured = isinstance(duration, (float, int)) and not isinstance(duration, bool) and 0 <= duration <= 86400000
        evidence = data.get("evidence_count")
        evidence_measured = type(evidence) is int and 0 <= evidence <= 1000000
        duration = float(duration) if measured and isinstance(duration, (float, int)) else 0.0
        con.execute("""INSERT INTO retrieval_daily VALUES (?,?,?,?,?,?,1,?,?,?,?,?)
            ON CONFLICT(day,family,backend,state,reason,cache) DO UPDATE SET
            count=count+1, duration_sum=duration_sum+excluded.duration_sum,
            duration_count=duration_count+excluded.duration_count,
            duration_max=MAX(duration_max,excluded.duration_max),
            evidence_sum=evidence_sum+excluded.evidence_sum,
            evidence_measured=evidence_measured+excluded.evidence_measured""",
            (day, name, backend, state, reason, cache, duration, int(measured), duration,
             evidence if evidence_measured else 0, int(evidence_measured)))
    except (ValueError, TypeError, OverflowError):
        return


def rollup_retrieval_batch(con: sqlite3.Connection, snapshots: list[dict[str, Any]]) -> None:
    relevant = [row for row in snapshots if row["name"] in {"retrieval_fallback", "retrieval_detail"}]
    if not relevant:
        return
    if not con.in_transaction:
        con.execute("BEGIN")
    _ensure_rollups(con)
    for row in relevant:
        _add_rollup(con, row["created_at"], row["name"], row["metrics_json"])


def retained_retrieval_summary(telemetry: Any, days: int) -> dict[str, Any] | None:
    """Return None if the daily table has not been initialized yet."""
    path = getattr(telemetry, "path", None)
    if path is None or not path.exists():
        return None
    start = (datetime.now(timezone.utc).date() - timedelta(days=days - 1)).isoformat()
    try:
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=1)) as con:
            rows = con.execute("""SELECT day,family,backend,state,reason,cache,count,
                duration_sum,duration_count,duration_max,evidence_sum,evidence_measured
                FROM retrieval_daily WHERE day>=? ORDER BY day,family,backend,state,reason,cache""", (start,)).fetchall()
    except sqlite3.Error:
        return None
    daily, details = [], []
    for day, family, backend, state, reason, cache, count, duration, measured, maximum, evidence, evidence_measured in rows:
        if family == "retrieval_fallback":
            daily.append({"day": day, "kind": backend, "reason": reason, "count": count})
        else:
            details.append({"day": day, "backend": backend, "state": state, "reason": reason,
                            "cache": cache, "count": count, "latency_samples": measured,
                            "mean_latency_ms": round(duration / measured, 3) if measured else None,
                            "max_latency_ms": maximum if measured else None, "evidence_samples": evidence_measured,
                            "mean_evidence": round(evidence / evidence_measured, 3) if evidence_measured else None})
    health = {}
    from .retrieval_histograms import percentiles, quality_summary
    snapshot = getattr(telemetry, "_writer_snapshot", None)
    if callable(snapshot):
        writer = snapshot()
        health = {key: writer.get(key) for key in ("scope", "pending", "rejected_overflow", "lost_after_acceptance", "writer_errors", "accounting_balanced")}
    return {"available": True, "days": days, "total": sum(row["count"] for row in daily),
            "daily": daily, "details": details, "window": "utc_calendar_days", "writer_health": health,
            "latency_percentiles": percentiles(telemetry, start), "reviewed_quality": quality_summary(telemetry, start)}
