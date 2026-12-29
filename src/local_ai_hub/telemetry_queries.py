from __future__ import annotations

import sqlite3
from contextlib import closing
from typing import Any

from .telemetry import (
    _percentile, _safe_debug_trace_id,
)
from .telemetry_attempts import (
    inference_attempt_count_status, inference_attempt_error_type, inference_attempt_status,
)
from .telemetry_cache import timeline_cache_observation
from .sqlite_support import connect_sqlite


def _unicode_casefold(value: str | None) -> str:
    return value.casefold() if isinstance(value, str) else ""


# Tool-call accounting stores a signed net separately from the legacy inference
# avoidance counter. A legacy-only tool row with no modern accounting receipt
# cannot establish a net result; preserve the historical non-tool projection.
_EVENT_TOKEN_DELTA_SQL = """CASE
    WHEN event_type='tool_accounting' AND avoided_cloud_tokens<>0
         AND net_cloud_token_delta=0 AND gross_avoided_cloud_tokens=0
         AND gross_input_tokens_avoided=0 AND gross_output_tokens_avoided=0
         AND agent_protocol_tokens=0 AND tool_request_tokens=0 AND tool_response_tokens=0
        THEN NULL
    WHEN event_type='tool_accounting' THEN net_cloud_token_delta
    ELSE avoided_cloud_tokens END"""


class TelemetryQueryMixin:
    def tail(self, limit: int = 20) -> list[dict[str, Any]]:
        return self.tail_page(limit)["events"]

    def tail_page(self, limit: int = 20) -> dict[str, Any]:
        """Return the bounded audit window and its measurement availability."""
        limit = max(1, min(int(limit), 100))
        empty = {"events": [], "limit": limit, "has_more": None, "total": None}
        if not self.enabled:
            return {**empty, "success": False, "state": "disabled"}
        if not self.flush(0.5):
            return {**empty, "success": False, "state": "flush_incomplete"}
        try:
            with closing(self._connect()) as con:
                rows = con.execute(
                    f"""SELECT id,created_at,event_type,agent,request_id,action,stage,model,cache_hit,coalesced,input_tokens,cache_read_tokens,output_tokens,
                              {_EVENT_TOKEN_DELTA_SQL},duration_ms,queue_wait_ms,wait_count,wait_duration_ms,success,status_code,cache_layer,fallback_used,degraded,error_type,error_fingerprint,route,cache_hit_measured,coalesced_measured,success_measured,cache_read_tokens_measured
                       FROM events ORDER BY id DESC LIMIT ?""", (limit + 1,)
                ).fetchall()
        except (sqlite3.OperationalError, sqlite3.DatabaseError):
            return {**empty, "success": False, "state": "storage_unavailable"}
        events = [
            {
                "id": r[0], "created_at": r[1], "event_type": r[2], "agent": r[3], "request_id": r[4],
                "action": r[5], "stage": r[6], "model": r[7],
                **timeline_cache_observation(r[2], r[8], r[9], r[20], r[26], r[27]),
                "input_tokens": r[10], "cache_read_tokens": r[11] if r[29] else None, "output_tokens": r[12], "net_cloud_token_delta_est": r[13], "duration_ms": r[14],
                "queue_wait_ms": r[15], "wait_count": r[16], "wait_duration_ms": r[17], "success": bool(r[18]) if r[28] == 1 else None, "status_code": r[19],
                "fallback_used": bool(r[21]), "degraded": bool(r[22]), "error_type": r[23], "error_fingerprint": r[24],
                "route": r[25],
            }
            for r in rows[:limit]
        ]
        return {"success": True, "state": "available", "events": events, "limit": limit,
                "has_more": len(rows) > limit, "total": None}

    def request_metrics(self, request_id: str) -> dict[str, Any]:
        """Return bounded numeric telemetry for one request, without event payloads."""
        empty = {
            "available": False,
            "telemetry_state": "unavailable",
            "inference_events": None,
            "cache_hits": None,
            "cache_hit_rate": None,
            "cache_observed_events": None,
            "input_tokens": None,
            "cache_read_tokens": None,
            "output_tokens": None,
            "avoided_cloud_tokens": None,
            "gross_avoided_cloud_tokens": None,
            "net_cloud_token_delta": None,
            "coalesced_calls": None,
            "inference_attempts": None,
            "inference_attempts_status": "unknown",
            "last_attempt_at": None,
            "last_attempt_status": "unknown",
            "last_attempt_error_type": None,
            "last_attempt_success": None,
        }
        request_id = str(request_id or "").strip()
        if not self.enabled:
            return {**empty, "telemetry_state": "disabled"}
        if not request_id or len(request_id) > 128:
            return {**empty, "telemetry_state": "invalid_request_id"}
        if not self.flush(0.5):
            return {**empty, "telemetry_state": "flush_incomplete"}
        try:
            with closing(self._connect()) as con:
                con.execute("BEGIN")
                row = con.execute(
                    """SELECT COUNT(*),
                              SUM(CASE WHEN event_type='inference' THEN 1 ELSE 0 END),
                              SUM(CASE WHEN event_type='inference' AND cache_hit=1 THEN 1 ELSE 0 END),
                              SUM(CASE WHEN event_type='inference' THEN input_tokens ELSE 0 END),
                              SUM(CASE WHEN event_type='inference' AND cache_read_tokens_measured=1 THEN cache_read_tokens END),
                              SUM(CASE WHEN event_type='inference' THEN output_tokens ELSE 0 END),
                              SUM(avoided_cloud_tokens),
                              SUM(gross_avoided_cloud_tokens),
                              SUM(net_cloud_token_delta),
                              SUM(CASE WHEN event_type='inference' AND coalesced=1 THEN 1 ELSE 0 END),
                              SUM(CASE WHEN event_type='stage' AND stage='inference_attempt' AND COALESCE(error_type,'')<>'http_redirect' THEN 1 ELSE 0 END),
                              SUM(CASE WHEN event_type='inference' AND (coalesced=1 OR (cache_hit=1 AND COALESCE(cache_layer,'')<>'stale-on-error'))
                                       THEN 1 ELSE 0 END),
                              SUM(CASE WHEN event_type='inference' AND (cache_hit_measured=1 OR cache_hit=1) THEN 1 ELSE 0 END)
                       FROM events WHERE request_id=?""",
                    (request_id,),
                ).fetchone()
                last_attempt = con.execute(
                    """SELECT created_at, CASE WHEN success_measured=1 THEN success END, error_type FROM events
                       WHERE request_id=? AND event_type='stage' AND stage='inference_attempt' AND COALESCE(error_type,'')<>'http_redirect'
                       ORDER BY created_at DESC, id DESC LIMIT 1""",
                    (request_id,),
                ).fetchone()
        except (sqlite3.OperationalError, sqlite3.DatabaseError):
            return {**empty, "telemetry_state": "storage_unavailable"}
        inference_events = int(row[1] or 0)
        cache_hits = int(row[2] or 0)
        cache_observed = int(row[12] or 0)
        attempts = int(row[10] or 0)
        attempt_count_status = inference_attempt_count_status(inference_events, int(row[11] or 0), attempts)
        attempt_status = inference_attempt_status(last_attempt[1], last_attempt[2]) if last_attempt else "unknown"
        return {
            "available": inference_events > 0 or attempts > 0,
            "telemetry_state": "available" if inference_events > 0 or attempts > 0 else "no_observations",
            "inference_events": inference_events,
            "cache_hits": cache_hits,
            "cache_observed_events": cache_observed,
            "cache_hit_rate": round(cache_hits / cache_observed, 4) if cache_observed else None,
            "input_tokens": int(row[3] or 0),
            "cache_read_tokens": int(row[4]) if row[4] is not None else None,
            "output_tokens": int(row[5] or 0),
            "avoided_cloud_tokens": int(row[6] or 0),
            "gross_avoided_cloud_tokens": int(row[7] or 0),
            "net_cloud_token_delta": int(row[8] or 0),
            "coalesced_calls": int(row[9] or 0),
            "inference_attempts": None if attempt_count_status == "unknown" else attempts,
            "inference_attempts_status": attempt_count_status,
            "last_attempt_at": float(last_attempt[0]) if last_attempt else None,
            "last_attempt_status": attempt_status,
            "last_attempt_error_type": (
                inference_attempt_error_type(last_attempt[1], last_attempt[2]) if last_attempt else None
            ),
            "last_attempt_success": True if attempt_status == "success" else False if attempt_status == "failure" else None,
        }
    def recent_http(self, limit: int = 50, *, _flush: bool = True,
                    scope: str | None = None, days: int = 30) -> list[dict[str, Any]]:
        """Return recent persisted API requests for the operator request history."""
        if not self.enabled:
            return []
        if _flush:
            self.flush(0.5)
        limit = max(1, min(int(limit), 200))
        cutoff = self._scope_cutoff(days, scope)[0] if scope is not None else None
        time_filter = " AND created_at>=?" if cutoff is not None else ""
        parameters = (cutoff, limit) if cutoff is not None else (limit,)
        try:
            with closing(self._connect()) as con:
                rows = con.execute(
                    """SELECT id,created_at,request_id,agent,root,action,status_code,duration_ms,success,error_type,route,success_measured,duration_measured,debug_trace_id
                       FROM events WHERE event_type='http'""" + time_filter + " ORDER BY id DESC LIMIT ?", parameters
                ).fetchall()
        except (sqlite3.OperationalError, sqlite3.DatabaseError):
            if scope is not None:
                raise
            return []
        return [
            {
                "id": int(row[0]), "created_at": float(row[1]), "request_id": row[2], "agent": row[3],
                "root": row[4], "action": row[5], "status_code": int(row[6] or 0),
                "duration_ms": float(row[7]) if row[12] == 1 else None, "success": bool(row[8]) if row[11] == 1 else None, "error_type": row[9],
                "route": str(row[10] or "") or None,
                "debug_trace_id": _safe_debug_trace_id(row[13]) or None,
            }
            for row in rows
        ]

    def http_latency_estimate(self, action: str, limit: int = 200) -> dict[str, Any]:
        """Return bounded endpoint history for opt-in foreground/async delivery choice."""
        missing = {"samples": None, "p95_duration_ms": None, "p99_duration_ms": None}
        if not self.enabled or getattr(self, "mode", "full") == "minimal":
            return {**missing, "state": "disabled"}
        bounded = max(1, min(int(limit), 500))
        try:
            # Delivery is a heuristic. Never drain the writer or wait on a
            # database lock to obtain a slightly fresher historical sample.
            with closing(connect_sqlite(self.path, read_only=True, timeout_seconds=0.001, wal=False)) as con:
                rows = con.execute(
                    """SELECT event_type, stage, success, success_measured, status_code,
                              cache_hit, coalesced, fallback_used, degraded, duration_ms, duration_measured
                       FROM events WHERE action=? ORDER BY created_at DESC, id DESC LIMIT 501""",
                    (str(action)[:160],),
                ).fetchall()
            # Bound the endpoint window before filtering. The action/created_at
            # index serves this even when no synchronous samples exist.
            candidates = [
                row for row in rows[:500]
                if row[0] == "http" and row[1] == "sync_completed" and row[4] == 200
                and not any(row[5:9])
            ]
            values = [
                float(row[9]) for row in candidates
                if row[3] == 1 and row[2] == 1 and row[10] == 1
            ][:bounded]
            unknown_success = any(row[3] != 1 or (row[2] == 1 and row[10] != 1) for row in candidates)
            window_limited = len(rows) > 500 and len(values) < bounded
            if not values:
                return {"samples": 0, "p95_duration_ms": None, "p99_duration_ms": None,
                        "state": "unknown" if unknown_success else "window_empty" if window_limited else "empty",
                        **({"window_limited": True} if window_limited else {})}
            return {
                "samples": len(values),
                "p95_duration_ms": _percentile(values, 0.95),
                "p99_duration_ms": _percentile(values, 0.99),
                **({"window_limited": True} if window_limited else {}),
            }
        except (sqlite3.OperationalError, sqlite3.DatabaseError):
            return {**missing, "state": "unavailable"}

    def get_timeline_page(
        self,
        limit: int = 100,
        *,
        before_id: int | None = None,
        event_type: str | None = None,
        search: str | None = None,
        _flush: bool = True,
    ) -> dict[str, Any]:
        """Return a recent chronological page with a cursor for older events."""
        if not self.enabled:
            return {"enabled": False, "state": "disabled", "snapshot_complete": False,
                    "timeline": [], "next_cursor": None, "has_more": False}
        flushed = self.flush(0.2) if _flush else None
        try:
            bounded_limit = max(1, min(int(limit), 500))
        except (TypeError, ValueError, OverflowError):
            bounded_limit = 100
        try:
            cursor = min(2**63 - 1, max(0, int(before_id))) if before_id is not None else None
        except (TypeError, ValueError, OverflowError):
            cursor = None
        if event_type is not None and (
            not isinstance(event_type, str) or not event_type or len(event_type) > 64
        ):
            raise ValueError("event_type must be a non-empty string of at most 64 characters")
        if search is not None and not isinstance(search, str):
            raise ValueError("search must be a string")
        normalized_search = search.strip() if isinstance(search, str) else ""
        if len(normalized_search) > 200 or "\x00" in normalized_search:
            raise ValueError("search must be at most 200 characters")
        try:
            with closing(self._connect()) as con:
                if normalized_search:
                    con.create_function("unicode_casefold", 1, _unicode_casefold, deterministic=True)
                sql = f"""SELECT id, created_at, event_type, request_id, agent, root, action,
                              duration_ms, success, {_EVENT_TOKEN_DELTA_SQL}, error_type, route,
                              stage, status_code, trace_id, model, cache_hit, coalesced,
                              cache_layer, bypass_reason, task_type, cache_hit_measured, coalesced_measured, success_measured, duration_measured
                       FROM events"""
                conditions: list[str] = []
                values: list[Any] = []
                if event_type is not None:
                    conditions.append("event_type = ?")
                    values.append(event_type)
                if normalized_search:
                    searchable_metadata = (
                        "CAST(id AS TEXT)", "request_id", "agent", "root", "action",
                        "error_type", "route", "stage", "CAST(status_code AS TEXT)",
                        "trace_id", "model", "bypass_reason", "task_type",
                    )
                    conditions.append("(" + " OR ".join(
                        f"instr(unicode_casefold(COALESCE({column}, '')), unicode_casefold(?)) > 0"
                        for column in searchable_metadata
                    ) + ")")
                    values.extend([normalized_search] * len(searchable_metadata))
                if cursor is not None:
                    conditions.append("id < ?")
                    values.append(cursor)
                if conditions:
                    sql += " WHERE " + " AND ".join(conditions)
                rows = con.execute(
                    sql + " ORDER BY id DESC LIMIT ?",
                    (*values, bounded_limit + 1),
                ).fetchall()
        except sqlite3.DatabaseError:
            # The HTTP boundary maps storage failures to a retryable 503.
            # Returning an empty terminal page would silently lose history.
            raise
        has_more = len(rows) > bounded_limit
        page_rows = list(reversed(rows[:bounded_limit]))
        def project_timeline_row(row: tuple[Any, ...]) -> dict[str, Any]:
            is_inference_attempt = row[2] == "stage" and row[12] == "inference_attempt"
            attempt_success = row[8] if row[23] == 1 else None
            attempt_status = inference_attempt_status(attempt_success, row[10]) if is_inference_attempt else None
            return {
                "id": int(row[0]),
                "timestamp": float(row[1]),
                "created_at": float(row[1]),
                "event_type": str(row[2]),
                "request_id": str(row[3] or ""),
                "agent": str(row[4] or ""),
                "project": str(row[5] or ""),
                "action": str(row[6] or ""),
                "duration_ms": float(row[7]) if row[24] == 1 and row[7] is not None else None,
                "success": (
                    True if attempt_status == "success"
                    else False if attempt_status == "failure"
                    else None if is_inference_attempt
                    else bool(row[8]) if row[23] == 1 else None
                ),
                "net_tokens_saved": int(row[9]) if row[9] is not None else None,
                "error_type": str(row[10] or ""),
                "route": str(row[11] or ""),
                "stage": str(row[12] or ""),
                "status_code": int(row[13] or 0),
                "trace_id": str(row[14] or "") or None,
                "model": str(row[15] or "") or None,
                **timeline_cache_observation(row[2], row[16], row[17], row[18], row[21], row[22]),
                "bypass_reason": str(row[19] or "") or None,
                "task_type": str(row[20] or ""),
                **({
                    "attempt_transport_success": bool(attempt_success) if attempt_success is not None else None,
                    "attempt_status": attempt_status,
                    "attempt_error_type": inference_attempt_error_type(attempt_success, row[10]),
                } if is_inference_attempt else {}),
            }

        timeline = [project_timeline_row(row) for row in page_rows]
        return {
            "enabled": True,
            "state": "flush_incomplete" if flushed is False else "available",
            "snapshot_complete": flushed,
            "timeline": timeline,
            "next_cursor": int(page_rows[0][0]) if has_more and page_rows else None,
            "has_more": has_more,
        }
