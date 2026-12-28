"""Bounded, content-free retrieval fallback telemetry."""
from __future__ import annotations

from contextlib import closing
import json
import sqlite3
import time
from typing import Any

_REASONS = {
    "adaptive_stale_evidence", "adaptive_deadline_empty", "adaptive_optional_empty",
    "embedding_backend", "embedding_route_unavailable", "document_embedding_identity_mismatch",
    "embedding_identity_unavailable", "embedding_space_mismatch", "query_embedding_qualification_changed",
    "document_embedding_qualification_changed", "deadline_exceeded",
}
_KINDS = {"adaptive_to_deterministic", "semantic_to_lexical"}


def record_retrieval_fallback(telemetry: Any, kind: str, reason: Any) -> None:
    """Best effort. Telemetry failure must not change search behavior."""
    if kind not in _KINDS or getattr(telemetry, "mode", None) in {"off", "minimal", "unavailable"}:
        return
    reason = reason if isinstance(reason, str) and reason in _REASONS else "other"
    try:
        if telemetry is not None:
            from .retrieval_trace import trace_metadata
            telemetry.record_snapshot("retrieval_fallback", {"kind": kind, "reason": reason,
                                      **trace_metadata()})
    except Exception:
        pass


def retrieval_fallback_summary(telemetry: Any, days: int) -> dict[str, Any]:
    """Count retained events in the rolling UTC window without reading query text."""
    days = max(1, min(366, int(days)))
    if getattr(telemetry, "mode", None) in {"off", "minimal", "unavailable"} or getattr(telemetry, "enabled", True) is False:
        return {"available": False, "days": days, "reason": "telemetry_disabled_or_minimal"}
    from .retrieval_observability import retained_retrieval_summary
    retained = retained_retrieval_summary(telemetry, days)
    if retained is not None:
        return retained
    path = getattr(telemetry, "path", None)
    if path is None or not path.exists():
        return {"available": False, "days": days, "reason": "telemetry_unavailable"}
    try:
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=1)) as con:
            rows = con.execute(
                "SELECT strftime('%Y-%m-%d', created_at, 'unixepoch'), metrics_json, COUNT(*) "
                "FROM snapshots WHERE name=? AND created_at>=? GROUP BY 1, 2 ORDER BY 1, 2",
                ("retrieval_fallback", time.time() - days * 86400),
            ).fetchall()
        daily = []
        for day, payload, count in rows:
            item = json.loads(payload)
            if item.get("kind") in _KINDS:
                daily.append({"day": day, "kind": item["kind"], "reason": item.get("reason", "other"), "count": count})
        return {"available": True, "days": days, "total": sum(row["count"] for row in daily), "daily": daily}
    except (sqlite3.Error, OSError, ValueError, TypeError):
        return {"available": False, "days": days, "reason": "telemetry_unavailable"}
