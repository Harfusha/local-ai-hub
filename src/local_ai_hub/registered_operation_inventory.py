"""Read-only, metadata-only global operation pages for registered repositories."""

from __future__ import annotations

import hashlib
import json
import math
import os
import sqlite3
import time
from contextlib import contextmanager
from collections.abc import Iterator
from typing import Any

from .registered_project_snapshot import MAX_REGISTRY_OFFSET, registered_project_roots
from .repository_scope import (
    RepositoryScopeError, authorized_missing_registration, authorized_repository_root, repository_authorization_scope,
)
from .sqlite_support import connect_sqlite
from .job_progress import job_progress
from .features import feature_allowed
from .monotonic_deadline import current_deadline

_PAGE_LIMIT = 100
_MAX_OFFSET = MAX_REGISTRY_OFFSET
_SCOPE_QUERY_BUDGET = 2.0
_TOTAL_QUERY_BUDGET = 3.0
_STORES = {
    "async_jobs": ("async_jobs", "path"),
    "work_orders": ("work_orchestrator", "path"),
    "swarms": ("swarm", "db_path"),
}


class OperationInventoryUnavailable(RuntimeError):
    """The available scope or store could not be read; never claim an empty page."""


class OperationInventoryDisabled(PermissionError):
    """The operator disabled coordination inventory."""


class OperationInventoryChanged(RuntimeError):
    """The authorized registration scope changed between pages."""


class OperationInventoryDeadline(OperationInventoryUnavailable):
    """The caller's deadline expired before a complete page was observed."""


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
    common = {"kind", "limit", "offset", "state", "sort", "descending", "scope_revision",
              "scope_offset", "scope_end", "registry_revision"}
    if not isinstance(query, dict) or set(query) - (common | {"job_action", "since_seconds"}):
        raise ValueError("Unsupported operation inventory query field")
    if any(not isinstance(value, list) or len(value) != 1 or not isinstance(value[0], str)
           for value in query.values()):
        raise ValueError("Operation inventory query fields must have one string value")
    values = {key: value[0] for key, value in query.items()}
    kind = values.get("kind")
    if kind not in _STORES:
        raise ValueError("Operation inventory kind must be async_jobs, work_orders, or swarms")
    for field in ("scope_revision", "registry_revision"):
        revision = values.get(field)
        if revision is not None and (len(revision) != 64 or any(c not in "0123456789abcdef" for c in revision)):
            raise ValueError("Invalid operation inventory scope revision")
    numbers: dict[str, int] = {}
    for field in ("scope_offset", "scope_end"):
        value = values.get(field)
        if value is not None:
            if not value.isascii() or not value.isdecimal() or len(value) > 10 or int(value) > _MAX_OFFSET:
                raise ValueError("Invalid operation inventory scope page")
            numbers[field] = int(value)
    numbers.setdefault("scope_offset", 0)
    if ((numbers["scope_offset"] or "scope_end" in numbers) and not values.get("registry_revision")
            or "scope_end" in numbers and numbers["scope_end"] <= numbers["scope_offset"]):
        raise ValueError("Operation scope continuation requires a registry revision and valid range")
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
        if (not value.isascii() or not value.isdecimal() or len(value) > 10
                or not minimum <= int(value) <= maximum):
            raise ValueError("Invalid operation inventory page or time filter")
        numbers[field] = int(value)
    if numbers["since_seconds"] not in {0, 3600, 86400, 604800, 2592000}:
        raise ValueError("Invalid operation inventory time filter")
    sort = values.get("sort", "updated_at" if kind == "swarms" else "created_at")
    if sort not in ({"created_at", "updated_at", "state"} |
                    ({"action"} if kind == "async_jobs" else set())):
        raise ValueError("Invalid operation inventory sort")
    direction = values.get("descending", "true")
    if direction not in {"true", "false"}:
        raise ValueError("Operation inventory descending must be true or false")
    return {
        **values, **numbers, "sort": sort, "descending": direction == "true",
        "state": values.get("state", ""), "job_action": values.get("job_action", ""),
    }


def _authorized_scope(app: Any, *, deadline: float, scope_offset: int = 0,
                      scope_end: int | None = None, registry_revision: str | None = None) -> tuple[tuple[str, ...], dict[str, Any]]:
    snapshot = registered_project_roots(app.preprocessor, deadline=deadline)
    registered = snapshot.registered_count
    if type(registered) is not int or registered < 0:
        raise OperationInventoryUnavailable("Registered repository inventory is unavailable")
    if registry_revision is not None and (not snapshot.complete or snapshot.revision != registry_revision):
        raise OperationInventoryChanged("Registered operation scope changed")
    end = len(snapshot.rows) if scope_end is None else scope_end
    if scope_offset > end or end > len(snapshot.rows):
        raise OperationInventoryChanged("Registered operation scope changed")
    roots: list[str] = []
    seen: set[str] = set()
    missing_roots: set[str] = set()
    checked = 0
    unavailable = 0
    with repository_authorization_scope():
        for row in snapshot.rows[scope_offset:end]:
            if time.monotonic() >= deadline:
                break
            checked += 1
            raw = row.root
            try:
                canonical = authorized_repository_root(app.config, raw)
            except RepositoryScopeError as exc:
                missing = (authorized_missing_registration(app.config, raw)
                           if exc.code == "invalid_root" else None)
                if missing is None:
                    if exc.code != "root_not_allowed":
                        unavailable += 1
                    continue
                missing_roots.add(missing)
                unavailable += 1
                continue
            except (OSError, RuntimeError, TypeError, ValueError):
                unavailable += 1
                continue
            # Operational records use exact registered physical roots.
            if (isinstance(raw, str) and raw and os.path.normcase(canonical) == os.path.normcase(raw)
                    and raw not in seen):
                seen.add(raw)
                roots.append(raw)
    if checked > registered:
        raise OperationInventoryUnavailable("Registered repository inventory is inconsistent")
    invalid = getattr(snapshot, "invalid_count", 0)
    excluded = checked - len(roots) - unavailable + len(missing_roots) + invalid
    observed_end = scope_offset + checked
    if scope_end is not None and observed_end != scope_end:
        raise OperationInventoryUnavailable("Operation scope page could not be observed within budget")
    if observed_end == scope_offset and observed_end < len(snapshot.rows):
        raise OperationInventoryUnavailable("Operation scope page could not advance")
    unchecked = registered - checked - invalid
    if unchecked < 0:
        raise OperationInventoryUnavailable("Registered repository inventory is inconsistent")
    partial = not snapshot.complete or excluded > 0 or unavailable > 0 or unchecked > 0
    scope_revision = hashlib.sha256(json.dumps(
        [snapshot.revision, scope_offset, observed_end, roots, sorted(missing_roots)], ensure_ascii=True, separators=(",", ":"),
    ).encode("utf-8")).hexdigest()
    return tuple(roots), {
        "registered_count": registered, "checked_count": checked + invalid,
        "invalid_count": invalid,
        "authorized_count": len(roots), "excluded_count": excluded,
        "unavailable_count": unavailable,
        "unchecked_count": unchecked, "partial": partial,
        "registry_complete": snapshot.complete is True,
        "registry_revision": snapshot.revision, "revision": scope_revision,
        "offset": scope_offset, "end": observed_end,
        "_missing_roots": sorted(missing_roots),
        "next_offset": observed_end if snapshot.complete and observed_end < len(snapshot.rows) and checked else None,
        "partitioned": scope_offset > 0 or observed_end < len(snapshot.rows),
    }


@contextmanager
def _read_store_connection(path: Any, *, deadline: float) -> Iterator[sqlite3.Connection]:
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
        from .work_contracts import _TERMINAL

        table = select_table = "work_orders"
        terminal = ",".join("'" + value + "'" for value in sorted(_TERMINAL))
        visible_state = (
            f"CASE WHEN state IN ({terminal}) AND json_valid(result_json) "
            "THEN CASE WHEN json_extract(result_json,'$.task_barrier_status')='pending_finalization' "
            "THEN 'finalizing' ELSE state END ELSE state END"
        )
        where = "root" + scope_sql
        columns = (
            f"root,work_id,{visible_state} AS state,created_at,updated_at,cancel_requested,"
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
        state_column = visible_state if kind == "work_orders" else f"{prefix}state"
        where += f" AND {state_column}=?"
        params.append(state)
    direction = "DESC" if options["descending"] else "ASC"
    # The identifier and sort column are both static validated names, never SQL
    # text supplied by the caller.
    total = int(con.execute(f"SELECT COUNT(*) FROM {table} WHERE {where}", params).fetchone()[0])
    sort_column = visible_state if kind == "work_orders" and options["sort"] == "state" else f"{prefix}{options['sort']}"
    rows = con.execute(
        f"SELECT {columns} FROM {select_table} WHERE {where} "
        f"ORDER BY {sort_column} {direction},{prefix}{identity} DESC LIMIT ? OFFSET ?",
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
    state = _identity(row["state"], maximum=32)
    item = {
        "root": root, identity: _identity(row[identity]),
        "state": state,
        "created_at": created, "updated_at": updated,
    }
    if kind in {"async_jobs", "work_orders"}:
        item["cancel_requested"] = bool(row["cancel_requested"])
        if row["task_id"]:
            item["task_id"] = _identity(row["task_id"])
    if kind == "async_jobs":
        progress, available = job_progress(state, row["progress_percent"])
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
    if not feature_allowed(getattr(app, "config", {}), "coord"):
        raise OperationInventoryDisabled("Coordination inventory is disabled")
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
    elif options["state"]:
        if kind == "swarms":
            from .swarm import SwarmState
            states = {state.value for state in SwarmState}
        else:
            from .work_contracts import _TERMINAL
            states = _TERMINAL | {"queued", "planning", "executing", "integrating", "verifying", "finalizing"}
        if options["state"] not in states:
            raise ValueError("Invalid operation state filter")
    started = time.monotonic()
    parent = current_deadline()
    scope_deadline = started + _SCOPE_QUERY_BUDGET
    total_deadline = started + _TOTAL_QUERY_BUDGET
    if parent is not None:
        scope_deadline = min(scope_deadline, parent.deadline)
        total_deadline = min(total_deadline, parent.deadline)

    def budget_error() -> OperationInventoryUnavailable:
        if parent is not None and parent.is_expired:
            return OperationInventoryDeadline("Operation inventory read budget exhausted")
        return OperationInventoryUnavailable("Operation inventory read budget exhausted")

    if time.monotonic() >= total_deadline:
        raise budget_error()
    try:
        scope_options = {}
        for field in ("scope_offset", "scope_end", "registry_revision"):
            if field in options and (field != "scope_offset" or options[field]):
                scope_options[field] = options[field]
        roots, scope = _authorized_scope(app, deadline=scope_deadline, **scope_options)
        missing_roots = frozenset(scope.pop("_missing_roots", ()))
        if time.monotonic() >= total_deadline:
            raise budget_error()
        if options.get("scope_revision") is not None and options["scope_revision"] != scope["revision"]:
            raise OperationInventoryChanged("Registered operation scope changed")
        total, items = 0, []
        if roots:
            with _read_store_connection(path, deadline=total_deadline) as con:
                total, rows = _page_rows(con, roots, options)
                allowed = frozenset(roots)
                items = [_project_row(kind, row, allowed) for row in rows]
                for item in items:
                    if item["root"] in missing_roots:
                        item["root_available"] = False
        if time.monotonic() >= total_deadline:
            raise budget_error()
    except (OperationInventoryUnavailable, OperationInventoryChanged):
        raise
    except (OSError, RuntimeError, TypeError, ValueError, sqlite3.Error) as exc:
        if time.monotonic() >= total_deadline:
            raise budget_error() from exc
        # Never echo SQLite errors, root paths, raw payloads, or a fake zero.
        raise OperationInventoryUnavailable("Operation inventory read is unavailable") from exc
    offset, limit = options["offset"], options["limit"]
    has_more = offset + len(items) < total
    next_offset = offset + len(items) if has_more and items and offset + len(items) <= _MAX_OFFSET else None
    # Counts from checked roots are exact for that subset only. Unchecked
    # registrations may contain more operations, even when this page is empty.
    total_complete = (scope["registry_complete"] and scope["unchecked_count"] == 0
                      and scope.get("unavailable_count", 0) == 0
                      and scope.get("invalid_count", 0) == 0)
    return {
        "success": True, "kind": kind, "items": items, "count": len(items),
        "returned_count": len(items), "total": total if total_complete else None,
        "known_total": total, "total_complete": total_complete, "limit": limit, "offset": offset,
        "has_more": has_more, "next_offset": next_offset,
        "pagination_limited": has_more and next_offset is None,
        "complete": offset == 0 and not has_more and not scope["partial"], "scope": scope,
    }
