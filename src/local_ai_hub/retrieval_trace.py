"""Opaque, short-lived retrieval operation identities and bounded trace reads."""
from __future__ import annotations

from contextlib import closing
from contextvars import ContextVar
from functools import wraps
import json
import re
import sqlite3
import uuid
from collections.abc import Callable
from typing import Any, Literal, ParamSpec, TypeVar, overload

P = ParamSpec("P")
R = TypeVar("R")

_trace: ContextVar[str] = ContextVar("retrieval_trace", default="")
_sequence: ContextVar[int] = ContextVar("retrieval_trace_sequence", default=0)


def current_retrieval_trace() -> str:
    return _trace.get()


def trace_metadata() -> dict[str, Any]:
    trace = _trace.get()
    if not trace:
        return {"trace_id": ""}
    sequence = _sequence.get() + 1
    _sequence.set(sequence)
    return {"trace_id": trace, "sequence": sequence}


@overload
def _retrieval_scope(function: Callable[P, R], attach: Literal[False]) -> Callable[P, R]: ...


@overload
def _retrieval_scope(function: Callable[P, R], attach: Literal[True]) -> Callable[P, R | dict[str, Any]]: ...


def _retrieval_scope(function: Callable[P, R], attach: bool) -> Callable[P, R | dict[str, Any]]:
    @wraps(function)
    def wrapped(*args: P.args, **kwargs: P.kwargs) -> R | dict[str, Any]:
        existing = _trace.get()
        token = _trace.set(existing or uuid.uuid4().hex)
        sequence_token = _sequence.set(0) if not existing else None
        try:
            result = function(*args, **kwargs)
            if attach and isinstance(result, dict):
                # An already-cancelled or interrupted operation may never
                # have emitted retrieval metadata. Do not invent a trace
                # pointer for that empty cancellation. Preserve the shared
                # correlation ID when this scope observed earlier events.
                if result.get("cancelled") is True and _sequence.get() == 0:
                    return result
                return {**result, "retrieval_trace_id": _trace.get()}
            return result
        finally:
            if sequence_token is not None:
                _sequence.reset(sequence_token)
            _trace.reset(token)
    return wrapped


def retrieval_operation(function: Callable[P, R]) -> Callable[P, R | dict[str, Any]]:
    return _retrieval_scope(function, True)


def retrieval_scope(function: Callable[P, R]) -> Callable[P, R]:
    return _retrieval_scope(function, False)


def retrieval_trace_page(telemetry: Any, trace_id: str, limit: int = 100) -> dict[str, Any]:
    if not isinstance(trace_id, str) or not re.fullmatch(r"[0-9a-f]{32}", trace_id):
        raise ValueError("invalid retrieval trace ID")
    limit = max(1, min(200, int(limit)))
    path = getattr(telemetry, "path", None)
    if path is None or not path.exists() or getattr(telemetry, "mode", None) in {"off", "minimal", "unavailable"}:
        return {"available": False, "reason": "telemetry_unavailable"}
    try:
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=1)) as con:
            rows = con.execute(
                "SELECT created_at,name,metrics_json FROM snapshots "
                "WHERE name IN ('retrieval_detail','retrieval_fallback','retrieval_quality') AND json_extract(metrics_json,'$.trace_id')=? "
                "ORDER BY created_at,id LIMIT ?", (trace_id, limit + 1)).fetchall()
        return {"available": True, "trace_id": trace_id, "truncated": len(rows) > limit,
                "events": [{"created_at": at, "name": name, "metrics": json.loads(payload)}
                           for at, name, payload in rows[:limit]]}
    except (sqlite3.Error, ValueError, OSError):
        return {"available": False, "reason": "telemetry_unavailable"}
