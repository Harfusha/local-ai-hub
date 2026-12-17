from __future__ import annotations

import sqlite3
from contextlib import closing
from typing import Any

from .telemetry import (
    _percentile,
)
from .telemetry_attempts import inference_attempt_error_type, inference_attempt_status
from .telemetry_cache import timeline_cache_observation
from .sqlite_support import connect_sqlite


class TelemetryQueryMixin:
    def tail(self, limit: int = 20) -> list[dict[str, Any]]:
        if not self.enabled:
            return []
        self.flush(0.5)
        limit = max(1, min(int(limit), 100))
        try:
            with closing(self._connect()) as con:
                rows = con.execute(
                    """SELECT id,created_at,event_type,agent,request_id,action,stage,model,cache_hit,coalesced,input_tokens,cache_read_tokens,output_tokens,
                              avoided_cloud_tokens,duration_ms,queue_wait_ms,wait_count,wait_duration_ms,success,status_code,cache_layer,fallback_used,degraded,error_type,error_fingerprint,route
                       FROM events ORDER BY id DESC LIMIT ?""", (limit,)
                ).fetchall()
        except (sqlite3.OperationalError, sqlite3.DatabaseError):
            return []
        return [
            {
                "id": r[0], "created_at": r[1], "event_type": r[2], "agent": r[3], "request_id": r[4],
                "action": r[5], "stage": r[6], "model": r[7], "cache_hit": bool(r[8]), "coalesced": bool(r[9]),
                "input_tokens": r[10], "cache_read_tokens": r[11], "output_tokens": r[12], "net_cloud_token_delta_est": r[13], "duration_ms": r[14],
                "queue_wait_ms": r[15], "wait_count": r[16], "wait_duration_ms": r[17], "success": bool(r[18]), "status_code": r[19], "cache_layer": r[20],
                "fallback_used": bool(r[21]), "degraded": bool(r[22]), "error_type": r[23], "error_fingerprint": r[24],
                "route": r[25],
            }
            for r in rows
        ]

    def request_metrics(self, request_id: str) -> dict[str, Any]:
        """Return bounded numeric telemetry for one request, without event payloads."""
        empty = {
            "available": False,
            "inference_events": 0,
            "cache_hits": 0,
            "cache_hit_rate": None,
            "input_tokens": 0,
            "cache_read_tokens": 0,
            "output_tokens": 0,
            "avoided_cloud_tokens": 0,
            "gross_avoided_cloud_tokens": 0,
            "net_cloud_token_delta": 0,
            "coalesced_calls": 0,
            "inference_attempts": 0,
            "inference_attempts_status": "unknown",
            "last_attempt_at": None,
            "last_attempt_status": "unknown",
            "last_attempt_error_type": None,
            "last_attempt_success": None,
        }
        request_id = str(request_id or "").strip()
        if not self.enabled or not request_id or len(request_id) > 128:
            return empty
        if not self.flush(0.5):
            return empty
        try:
            with closing(self._connect()) as con:
                con.execute("BEGIN")
                row = con.execute(
                    """SELECT COUNT(*),
                              SUM(CASE WHEN event_type='inference' THEN 1 ELSE 0 END),
                              SUM(CASE WHEN event_type='inference' AND cache_hit=1 THEN 1 ELSE 0 END),
                              SUM(CASE WHEN event_type='inference' THEN input_tokens ELSE 0 END),
                              SUM(CASE WHEN event_type='inference' THEN cache_read_tokens ELSE 0 END),
                              SUM(CASE WHEN event_type='inference' THEN output_tokens ELSE 0 END),
                              SUM(avoided_cloud_tokens),
                              SUM(gross_avoided_cloud_tokens),
                              SUM(net_cloud_token_delta),
                              SUM(CASE WHEN event_type='inference' AND coalesced=1 THEN 1 ELSE 0 END),
                              SUM(CASE WHEN event_type='stage' AND stage='inference_attempt' THEN 1 ELSE 0 END),
                              SUM(CASE WHEN event_type='inference' AND (cache_hit=1 OR coalesced=1)
                                       THEN 1 ELSE 0 END)
                       FROM events WHERE request_id=?""",
                    (request_id,),
                ).fetchone()
                last_attempt = con.execute(
                    """SELECT created_at, success, error_type FROM events
                       WHERE request_id=? AND event_type='stage' AND stage='inference_attempt'
                       ORDER BY created_at DESC, id DESC LIMIT 1""",
                    (request_id,),
                ).fetchone()
        except (sqlite3.OperationalError, sqlite3.DatabaseError):
            return empty
        inference_events = int(row[1] or 0)
        cache_hits = int(row[2] or 0)
        attempts = int(row[10] or 0)
        attempt_status = inference_attempt_status(last_attempt[1], last_attempt[2]) if last_attempt else "unknown"
        return {
            "available": inference_events > 0 or attempts > 0,
            "inference_events": inference_events,
            "cache_hits": cache_hits,
            "cache_hit_rate": round(cache_hits / inference_events, 4) if inference_events else None,
            "input_tokens": int(row[3] or 0),
            "cache_read_tokens": int(row[4] or 0),
            "output_tokens": int(row[5] or 0),
            "avoided_cloud_tokens": int(row[6] or 0),
            "gross_avoided_cloud_tokens": int(row[7] or 0),
            "net_cloud_token_delta": int(row[8] or 0),
            "coalesced_calls": int(row[9] or 0),
            "inference_attempts": attempts,
            "inference_attempts_status": (
                "observed" if attempts else
                "observed_zero" if inference_events and int(row[11] or 0) == inference_events else "unknown"
            ),
            "last_attempt_at": float(last_attempt[0]) if last_attempt else None,
            "last_attempt_status": attempt_status,
            "last_attempt_error_type": (
                inference_attempt_error_type(last_attempt[1], last_attempt[2]) if last_attempt else None
            ),
            "last_attempt_success": True if attempt_status == "success" else False if attempt_status == "failure" else None,
        }
    def recent_http(self, limit: int = 50, *, _flush: bool = True) -> list[dict[str, Any]]:
        """Return recent persisted API requests for the operator request history."""
        if not self.enabled:
            return []
        if _flush:
            self.flush(0.5)
        limit = max(1, min(int(limit), 200))
        try:
            with closing(self._connect()) as con:
                rows = con.execute(
                    """SELECT id,created_at,request_id,agent,root,action,status_code,duration_ms,success,error_type,route
                       FROM events WHERE event_type='http' ORDER BY id DESC LIMIT ?""", (limit,)
                ).fetchall()
        except (sqlite3.OperationalError, sqlite3.DatabaseError):
            return []
        return [
            {
                "id": int(row[0]), "created_at": float(row[1]), "request_id": row[2], "agent": row[3],
                "root": row[4], "action": row[5], "status_code": int(row[6] or 0),
                "duration_ms": float(row[7] or 0), "success": bool(row[8]), "error_type": row[9],
                "route": str(row[10] or "") or None,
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
                    """SELECT duration_ms FROM events WHERE event_type='http' AND action=?
                       ORDER BY id DESC LIMIT ?""",
                    (str(action)[:160], bounded),
                ).fetchall()
            values = [float(row[0] or 0.0) for row in rows]
            if not values:
                return {"samples": 0, "p95_duration_ms": None, "p99_duration_ms": None, "state": "empty"}
            return {
                "samples": len(values),
                "p95_duration_ms": _percentile(values, 0.95),
                "p99_duration_ms": _percentile(values, 0.99),
            }
        except (sqlite3.OperationalError, sqlite3.DatabaseError):
            return {**missing, "state": "unavailable"}

    def get_timeline_page(
        self,
        limit: int = 100,
        *,
        before_id: int | None = None,
        event_type: str | None = None,
        _flush: bool = True,
    ) -> dict[str, Any]:
        """Return a recent chronological page with a cursor for older events."""
        if not self.enabled:
            return {"enabled": False, "timeline": [], "next_cursor": None, "has_more": False}
        if _flush:
            self.flush(0.2)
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
        try:
            with closing(self._connect()) as con:
                sql = """SELECT id, created_at, event_type, request_id, agent, root, action,
                              duration_ms, success, avoided_cloud_tokens, error_type, route,
                              stage, status_code, trace_id, model, cache_hit, coalesced,
                              cache_layer, bypass_reason, task_type
                       FROM events"""
                conditions: list[str] = []
                values: list[Any] = []
                if event_type is not None:
                    conditions.append("event_type = ?")
                    values.append(event_type)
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
            attempt_status = inference_attempt_status(row[8], row[10]) if is_inference_attempt else None
            return {
                "id": int(row[0]),
                "timestamp": float(row[1]),
                "created_at": float(row[1]),
                "event_type": str(row[2]),
                "request_id": str(row[3] or ""),
                "agent": str(row[4] or ""),
                "project": str(row[5] or ""),
                "action": str(row[6] or ""),
                "duration_ms": float(row[7] or 0),
                "success": (
                    True if attempt_status == "success"
                    else False if attempt_status == "failure"
                    else None if is_inference_attempt
                    else bool(row[8])
                ),
                "net_tokens_saved": int(row[9] or 0),
                "error_type": str(row[10] or ""),
                "route": str(row[11] or ""),
                "stage": str(row[12] or ""),
                "status_code": int(row[13] or 0),
                "trace_id": str(row[14] or "") or None,
                "model": str(row[15] or "") or None,
                **timeline_cache_observation(row[2], row[16], row[17], row[18]),
                "bypass_reason": str(row[19] or "") or None,
                "task_type": str(row[20] or ""),
                **({
                    "attempt_transport_success": bool(row[8]) if row[8] is not None else None,
                    "attempt_status": attempt_status,
                    "attempt_error_type": inference_attempt_error_type(row[8], row[10]),
                } if is_inference_attempt else {}),
            }

        timeline = [project_timeline_row(row) for row in page_rows]
        return {
            "enabled": True,
            "timeline": timeline,
            "next_cursor": int(page_rows[0][0]) if has_more and page_rows else None,
            "has_more": has_more,
        }
