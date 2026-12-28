"""Safe, current references to retained server-captured debug traces."""
from __future__ import annotations

import re
from typing import Any


def valid_debug_trace_id(value: Any) -> bool:
    return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{32}", value) is not None


def filter_recent_http_trace_refs(status: Any, store: Any) -> Any:
    if not isinstance(status, dict):
        return status
    observability = status.get("observability")
    rows = observability.get("recent_http") if isinstance(observability, dict) else None
    if not isinstance(rows, list) or not any(isinstance(row, dict) and row.get("debug_trace_id") for row in rows):
        return status
    candidates = {row["debug_trace_id"] for row in rows
                  if isinstance(row, dict) and valid_debug_trace_id(row.get("debug_trace_id"))}
    retained = store.retained_ids(candidates) if store is not None and candidates else set()
    filtered = []
    for row in rows:
        if isinstance(row, dict) and "debug_trace_id" in row:
            row = {**row, "debug_trace_id": row["debug_trace_id"]
                   if valid_debug_trace_id(row["debug_trace_id"]) and row["debug_trace_id"] in retained else None}
        filtered.append(row)
    return {**status, "observability": {**observability, "recent_http": filtered}}
