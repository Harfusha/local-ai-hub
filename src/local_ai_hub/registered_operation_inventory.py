"""Read-only, metadata-only global operation pages for registered repositories."""

from __future__ import annotations

import hashlib
import json
import math
import sqlite3
import time
from contextlib import contextmanager
from typing import Any

from .registered_project_snapshot import registered_project_roots
from .repository_scope import authorized_repository_root
from .sqlite_support import connect_sqlite
from .job_progress import job_progress

_PAGE_LIMIT = 100
_MAX_OFFSET = 100_000
_SCOPE_QUERY_BUDGET = 2.0
_TOTAL_QUERY_BUDGET = 3.0
_STORES = {
    "async_jobs": ("async_jobs", "path"),
    "work_orders": ("work_orchestrator", "path"),
    "swarms": ("swarm", "db_path"),
}


class OperationInventoryUnavailable(RuntimeError):
    """The available scope or store could not be read; never claim an empty page."""


def inventory_filter_query(kind: str, filters: Any) -> dict[str, list[str]]:
    """Translate typed MCP filters to the same validated HTTP query."""
    if filters is None:
        filters = {}
    if not isinstance(filters, dict) or set(filters) - {"state", "sort", "descending", "job_action", "since_seconds"}:
        raise ValueError("Invalid operation inventory filters")
    query = {"kind": [kind]}
    for key, value in filters.items():
        if key == "descending" and type(value) is bool:
            query[key] = ["true" if value else "false"]
        elif key == "since_seconds" and type(value) is int:
            query[key] = [str(value)]
        elif key in {"state", "sort", "job_action"} and type(value) is str:
            query[key] = [value]
        else:
            raise ValueError("Invalid operation inventory filter type")
    _query_fields(query)
    return query


def _query_fields(query: dict[str, list[str]]) -> dict[str, Any]:
    common = {"kind", "limit", "offset", "state", "sort", "descending"}
    if not isinstance(query, dict) or set(query) - (common | {"job_action", "since_seconds"}):
        raise ValueError("Unsupported operation inventory query field")
    if any(not isinstance(value, list) or len(value) != 1 or not isinstance(value[0], str)
           for value in query.values()):
        raise ValueError("Operation inventory query fields must have one string value")
    values = {key: value[0] for key, value in query.items()}
    kind = values.get("kind")
    if kind not in _STORES:
        raise ValueError("Operation inventory kind must be async_jobs, work_orders, or swarms")
    if kind != "async_jobs" and {"job_action", "since_seconds"}.intersection(values):
        raise ValueError("Job action and time filters apply only to async jobs")
    for field in ("state", "job_action"):
        value = values.get(field, "")
        if len(value) > 32 or value != value.strip() or any(ord(char) < 32 for char in value):
            raise ValueError("Invalid operation inventory filter")
    for field, default, minimum, maximum in (
        ("limit", 50, 1, _PAGE_LIMIT), ("offset", 0, 0, _MAX_OFFSET),
        ("since_seconds", 0, 0, 2_592_000),
    ):
        value = values.get(field, str(default))
        if (not value.isascii() or not value.isdecimal() or len(value) > 7
                or not minimum <= int(value) <= maximum):
            raise ValueError("Invalid operation inventory page or time filter")
        values[field] = int(value)
    if values["since_seconds"] not in {0, 3600, 86400, 604800, 2592000}:
        raise ValueError("Invalid operation inventory time filter")
    sort = values.get("sort", "updated_at" if kind == "swarms" else "created_at")
    if sort not in ({"created_at", "updated_at", "state"} |
                    ({"action"} if kind == "async_jobs" else set())):
        raise ValueError("Invalid operation inventory sort")
    direction = values.get("descending", "true")
    if direction not in {"true", "false"}:
        raise ValueError("Operation inventory descending must be true or false")
    return {
        **values, "sort": sort, "descending": direction == "true",
        "state": values.get("state", ""), "job_action": values.get("job_action", ""),
    }


def _authorized_scope(app: Any, *, deadline: float) -> tuple[tuple[str, ...], dict[str, Any]]:
    snapshot = registered_project_roots(app.preprocessor, deadline=deadline)
    registered = snapshot.registered_count
    if type(registered) is not int or registered < 0:
        raise OperationInventoryUnavailable("Registered repository inventory is unavailable")
    roots: list[str] = []
    seen: set[str] = set()
    checked = 0
    for row in snapshot.rows:
        if time.monotonic() >= deadline:
            break
        checked += 1
        raw = row.root
        try:
            canonical = authorized_repository_root(app.config, raw)
        except (OSError, RuntimeError, TypeError, ValueError):
            continue
        # The operational records use exact registered physical roots. A changed
        # alias/junction/case representation is not a new identity for this page.
        if isinstance(raw, str) and raw and canonical == raw and raw not in seen:
            seen.add(raw)
            roots.append(raw)
    if checked > registered:
        raise OperationInventoryUnavailable("Registered repository inventory is inconsistent")
    excluded = checked - len(roots)
    unchecked = registered - checked
    partial = not snapshot.complete or excluded > 0 or unchecked > 0
    scope_revision = hashlib.sha256(json.dumps(
        [snapshot.revision, roots], ensure_ascii=True, separators=(",", ":"),
    ).encode("utf-8")).hexdigest()
    return tuple(roots), {
        "registered_count": registered, "checked_count": checked,
        "authorized_count": len(roots), "excluded_count": excluded,
        "unchecked_count": unchecked, "partial": partial,
        "registry_revision": snapshot.revision, "revision": scope_revision,
    }


@contextmanager
def _read_store_connection(path: Any, *, deadline: float):
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise OperationInventoryUnavailable("Operation inventory read budget exhausted")
    con = connect_sqlite(path, timeout_seconds=min(0.75, remaining),
                         row_factory=sqlite3.Row, read_only=True, wal=False)
    try:
        con.execute("PRAGMA query_only=ON")
        con.set_progress_handler(lambda: int(time.monotonic() >= deadline), 1000)
        # The count and rows describe exactly the same database read snapshot.
        con.execute("BEGIN")
        yield con
    finally:
        con.close()


def _page_rows(
    con: sqlite3.Connection, roots: tuple[str, ...], options: dict[str, Any],
) -> tuple[int, list[sqlite3.Row]]:
    kind = options["kind"]
    # One bound JSON array supports the bounded registry snapshot without N
    # per-root queries or a platform-dependent SQLite parameter-count ceiling.
    scope_sql = " IN (SELECT value FROM json_each(?))"
    params: list[Any] = [json.dumps(roots, ensure_ascii=False, separators=(",", ":"))]
    state = options["state"]
    if kind == "async_jobs":
        root = "json_extract(j.payload_json,'$.root')"
        table = "async_jobs AS j"
        select_table = table + (" LEFT JOIN async_job_progress AS p"
                                " ON p.job_id=j.job_id AND p.attempt=j.attempts")
        # Match the existing indexed root-filter semantics. Invalid legacy JSON
        # cannot become a registered repository row.
        where = ("json_valid(j.payload_json) AND json_type(j.payload_json,'$.root')='text' AND "
                 + root + scope_sql)
        columns = (
            root + " AS root,j.job_id,j.action,j.state,j.created_at,j.updated_at,j.attempts,"
            "j.cancel_requested,j.task_id,p.progress_percent,"
            "CASE WHEN j.state IN ('failed','outcome_unknown') AND COALESCE(j.error,'')<>'' "
            "THEN 1 ELSE 0 END AS error_available"
        )
        prefix, identity = "j.", "job_id"
        if options["job_action"]:
            where += " AND j.action=?"
            params.append(options["job_action"])
        if options["since_seconds"]:
            where += " AND j.created_at>=?"
            params.append(time.time() - options["since_seconds"])
    elif kind == "work_orders":
        table = select_table = "work_orders"
        where = "root" + scope_sql
        columns = (
            "root,work_id,state,created_at,updated_at,cancel_requested,"
            "CASE WHEN json_valid(payload_json) THEN CASE WHEN "
            "json_type(payload_json,'$.task_id')='text' THEN "
            "json_extract(payload_json,'$.task_id') END END AS task_id"
        )
        prefix, identity = "", "work_id"
    else:
        table = select_table = "agent_swarms"
        where = "root" + scope_sql
        columns = "root,swarm_id,state,created_at,updated_at,receipt_id"
        prefix, identity = "", "swarm_id"
    if state:
        where += f" AND {prefix}state=?"
        params.append(state)
    direction = "DESC" if options["descending"] else "ASC"
    # The identifier and sort column are both static validated names, never SQL
    # text supplied by the caller.
    total = int(con.execute(f"SELECT COUNT(*) FROM {table} WHERE {where}", params).fetchone()[0])
    rows = con.execute(
        f"SELECT {columns} FROM {select_table} WHERE {where} "
        f"ORDER BY {prefix}{options['sort']} {direction},{prefix}{identity} DESC LIMIT ? OFFSET ?",
        (*params, options["limit"], options["offset"]),
    ).fetchall()
    return total, rows


def _identity(value: Any, *, maximum: int = 256) -> str:
    if (not isinstance(value, str) or not value or len(value) > maximum
            or value != value.strip() or any(ord(char) < 32 for char in value)):
        raise OperationInventoryUnavailable("Operation inventory contains an invalid identity")
    return value


def _project_row(kind: str, row: sqlite3.Row, roots: frozenset[str]) -> dict[str, Any]:
    identity = {"async_jobs": "job_id", "work_orders": "work_id", "swarms": "swarm_id"}[kind]
    root = _identity(row["root"], maximum=4096)
    if root not in roots:
        raise OperationInventoryUnavailable("Operation inventory root is outside the checked scope")
    created, updated = float(row["created_at"]), float(row["updated_at"])
    if not math.isfinite(created) or not math.isfinite(updated):
        raise OperationInventoryUnavailable("Operation inventory timestamps are invalid")
    item = {
        "root": root, identity: _identity(row[identity]),
        "state": _identity(row["state"], maximum=32),
        "created_at": created, "updated_at": updated,
    }
    if kind in {"async_jobs", "work_orders"}:
        item["cancel_requested"] = bool(row["cancel_requested"])
        if row["task_id"]:
            item["task_id"] = _identity(row["task_id"])
    if kind == "async_jobs":
        progress, available = job_progress(item["state"], row["progress_percent"])
        item.update(
            action=_identity(row["action"], maximum=32), attempts=int(row["attempts"]),
            progress_percent=progress if available else None, progress_available=available,
            error_available=bool(row["error_available"]),
        )
    elif kind == "swarms" and row["receipt_id"]:
        item["receipt_id"] = _identity(row["receipt_id"])
    return item


def read_registered_operation_inventory(app: Any, query: dict[str, list[str]]) -> dict[str, Any]:
    """Return bounded summaries; existing root-scoped detail/control remains authoritative."""
    options = _query_fields(query)
    kind = options["kind"]
    store_name, path_name = _STORES[kind]
    store = getattr(app, store_name, None)
    path = getattr(store, path_name, None)
    if path is None or getattr(app, "preprocessor", None) is None:
        raise OperationInventoryUnavailable("Operation inventory store or registration is unavailable")
    if kind == "async_jobs":
        if options["state"] and options["state"] not in getattr(store, "TERMINAL_STATES", set()) | {"queued", "running"}:
            raise ValueError("Invalid async-job state filter")
        if options["job_action"] and options["job_action"] not in getattr(store, "ACTIONS", set()):
            raise ValueError("Invalid async-job action filter")
    started = time.monotonic()
    try:
        roots, scope = _authorized_scope(app, deadline=started + _SCOPE_QUERY_BUDGET)
        total, items = 0, []
        if roots:
            with _read_store_connection(path, deadline=started + _TOTAL_QUERY_BUDGET) as con:
                total, rows = _page_rows(con, roots, options)
                allowed = frozenset(roots)
                items = [_project_row(kind, row, allowed) for row in rows]
    except OperationInventoryUnavailable:
        raise
    except (OSError, RuntimeError, TypeError, ValueError, sqlite3.Error) as exc:
        # Never echo SQLite errors, root paths, raw payloads, or a fake zero.
        raise OperationInventoryUnavailable("Operation inventory read is unavailable") from exc
    offset, limit = options["offset"], options["limit"]
    has_more = offset + len(items) < total
    next_offset = offset + len(items) if has_more and items and offset + len(items) <= _MAX_OFFSET else None
    return {
        "success": True, "kind": kind, "items": items, "count": len(items),
        "returned_count": len(items), "total": total, "limit": limit, "offset": offset,
        "has_more": has_more, "next_offset": next_offset,
        "pagination_limited": has_more and next_offset is None,
        "complete": offset == 0 and not has_more and not scope["partial"], "scope": scope,
    }
