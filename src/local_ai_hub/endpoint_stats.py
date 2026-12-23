"""Persistent, unexpiring long-term telemetry for endpoints and MCP tools."""
from __future__ import annotations

import os
import hashlib
import ntpath
import re
import sqlite3
import threading
import time
from contextlib import closing
from pathlib import Path
from typing import Any, Sequence
from urllib.parse import quote

from .sqlite_support import connect_sqlite, write_transaction


LATENCY_BUCKET_LIMITS: tuple[float, ...] = (
    5.0, 10.0, 25.0, 50.0, 100.0, 250.0, 500.0, 1000.0, 2500.0, 5000.0, 10000.0, 30000.0, 60000.0
)
NUM_BUCKETS: int = len(LATENCY_BUCKET_LIMITS) + 1  # 14 buckets: b0..b13
_RECORD_CALL_LOCK_TIMEOUT_SECONDS = 0.05
_RECORD_CALL_SQLITE_TIMEOUT_SECONDS = 0.05

ENDPOINT_STATS_TABLE_SIGNATURE = (
    ("scope_root", "TEXT", 1, "''", 1),
    ("item_type", "TEXT", 1, None, 2),
    ("item_name", "TEXT", 1, None, 3),
    ("calls", "INTEGER", 1, "0", 0),
    ("success_calls", "INTEGER", 1, "0", 0),
    ("fail_calls", "INTEGER", 1, "0", 0),
    *((f"b{i}", "INTEGER", 1, "0", 0) for i in range(NUM_BUCKETS)),
    ("last_used", "REAL", 1, "0", 0),
)
ENDPOINT_CALL_IDS_TABLE_SIGNATURE = (
    ("seq", "INTEGER", 0, None, 1),
    ("event_id", "TEXT", 1, None, 0),
    ("created_at", "REAL", 1, None, 0),
)


def _table_signature(con: sqlite3.Connection, table: str) -> tuple[tuple[str, str, int, str | None, int], ...] | None:
    rows = con.execute(f'PRAGMA table_info("{table}")').fetchall()
    if not rows:
        return None
    return tuple(
        (str(row[1]), str(row[2]).upper(), int(row[3]), None if row[4] is None else str(row[4]), int(row[5]))
        for row in rows
    )

BUCKET_INTERVALS: tuple[tuple[float, float], ...] = (
    (0.0, 5.0),
    (5.0, 10.0),
    (10.0, 25.0),
    (25.0, 50.0),
    (50.0, 100.0),
    (100.0, 250.0),
    (250.0, 500.0),
    (500.0, 1000.0),
    (1000.0, 2500.0),
    (2500.0, 5000.0),
    (5000.0, 10000.0),
    (10000.0, 30000.0),
    (30000.0, 60000.0),
    (60000.0, 120000.0),
)


def get_latency_bucket_index(duration_ms: float) -> int:
    """Return bucket index 0..13 for a given duration in milliseconds."""
    val = float(duration_ms) if duration_ms > 0 else 0.0
    for idx, limit in enumerate(LATENCY_BUCKET_LIMITS):
        if val < limit:
            return idx
    return len(LATENCY_BUCKET_LIMITS)


def calculate_percentiles(bucket_counts: Sequence[int], total_calls: int) -> tuple[float, float, float]:
    """Calculate p50, p95, p99 latency in ms from histogram bucket counts."""
    if total_calls <= 0 or not bucket_counts:
        return 0.0, 0.0, 0.0

    def _calc_p(target_rank: float) -> float:
        accum = 0
        for idx, count in enumerate(bucket_counts):
            if count <= 0:
                continue
            if accum + count >= target_rank:
                low, high = BUCKET_INTERVALS[min(idx, len(BUCKET_INTERVALS) - 1)]
                if idx >= len(BUCKET_INTERVALS) - 1:
                    # The final bucket is open-ended; report its lower bound.
                    # The row is marked latency_censored because the true value
                    # may be arbitrarily higher.
                    return round(low, 1)
                offset = max(0.0, target_rank - accum)
                fraction = offset / count if count > 0 else 0.5
                val = low + fraction * (high - low)
                return max(0.0, round(val, 1))
            accum += count
        return round(BUCKET_INTERVALS[-1][0], 1)

    p50 = _calc_p(0.50 * total_calls)
    p95 = _calc_p(0.95 * total_calls)
    p99 = _calc_p(0.99 * total_calls)
    return p50, p95, p99


def _exact_project_scope(root: str) -> str:
    """Return a stable hashed selector only for an absolute project root."""
    raw = str(root or "")
    if not raw or "\x00" in raw:
        return ""
    drive, _ = ntpath.splitdrive(raw)
    if drive and ntpath.isabs(raw):
        normalized = ntpath.normcase(ntpath.normpath(raw))
        if os.name == "nt":
            normalized = ntpath.normcase(os.path.realpath(raw))
        basename = ntpath.basename(normalized.rstrip("\\/")) or "root"
    elif os.path.isabs(raw):
        normalized = os.path.normcase(os.path.realpath(raw))
        basename = os.path.basename(normalized.rstrip("/")) or "root"
    else:
        return ""
    digest = hashlib.sha256(normalized.encode("utf-8")).hexdigest()
    return f"root:{digest}:{quote(basename, safe='')}"


def _scope_selector(root: str | None) -> tuple[str, str]:
    raw = str(root or "")
    if re.fullmatch(r"root:[0-9a-f]{64}:[A-Za-z0-9_.%~-]+", raw):
        return "exact", raw
    exact = _exact_project_scope(raw)
    return ("exact", exact) if exact else ("invalid", "")


def get_registered_surface_catalog() -> list[dict[str, str]]:
    """Return all known endpoints and MCP tools/actions to show uncalled items."""
    catalog: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()

    def _add(item_type: str, item_name: str) -> None:
        key = (item_type, item_name)
        if key not in seen:
            seen.add(key)
            catalog.append({"type": item_type, "name": item_name})

    # HTTP POST endpoints
    try:
        from .http_route_registry import POST_ROUTE_REGISTRY
        for rule in POST_ROUTE_REGISTRY:
            for path in sorted(rule.paths):
                _add("endpoint", path)
    except Exception:
        pass

    # Known HTTP GET endpoints
    get_paths = (
        "/api/status", "/api/live", "/api/live/status", "/api/metrics",
        "/api/models", "/api/mode", "/api/preprocess/status", "/api/project/config",
        "/api/rag/workspaces", "/api/telemetry/report", "/api/telemetry/endpoint-stats",
        "/api/doctor", "/api/hardware/gpu", "/api/hardware/system", "/api/db/query",
        "/api/audit/tail", "/api/logs/tail", "/api/benchmark/summary",
        "/health", "/ready"
    )
    try:
        from .http_route_registry import TELEMETRY_SAFE_GET_ROUTE_LABELS
        for path in sorted(TELEMETRY_SAFE_GET_ROUTE_LABELS):
            _add("endpoint", path)
    except Exception:
        pass
    for path in get_paths:
        _add("endpoint", path)

    # MCP tools & registered actions
    try:
        from .operation_contracts import (
            _ADOPTION_TOOL_NAMES,
            _STATUS_ACTIONS,
            _REPO_ACTIONS,
            _TASK_ACTIONS,
            _RAG_ACTIONS,
            _COORD_ACTIONS,
            _WORK_ACTIONS,
            _ARTIFACT_ACTIONS,
        )
        tool_action_map = {
            "local_ai_status": _STATUS_ACTIONS,
            "local_ai_repo": _REPO_ACTIONS,
            "local_ai_task": _TASK_ACTIONS,
            "local_ai_rag": _RAG_ACTIONS,
            "local_ai_coord": _COORD_ACTIONS,
            "local_ai_work": _WORK_ACTIONS,
            "local_ai_artifact": _ARTIFACT_ACTIONS,
        }
        for tool in _ADOPTION_TOOL_NAMES:
            _add("mcp", tool)
            for action in sorted(tool_action_map.get(tool, ())):
                _add("mcp", f"{tool}:{action}")
    except Exception:
        mcp_items = (
            "local_ai_status",
            "local_ai_task",
            "local_ai_task:review",
            "local_ai_task:second_opinion",
            "local_ai_task:explore",
            "local_ai_task:reason",
            "local_ai_task:compress",
            "local_ai_repo",
            "local_ai_repo:context",
            "local_ai_repo:search",
            "local_ai_repo:code_index",
            "local_ai_repo:solve",
            "local_ai_repo:review_diff",
            "local_ai_repo:security_audit",
            "local_ai_rag",
            "local_ai_rag:query",
            "local_ai_coord",
            "local_ai_coord:task_create",
            "local_ai_coord:task_checkpoint",
            "local_ai_coord:memory_record",
            "local_ai_coord:memory_find",
            "local_ai_work",
            "local_ai_artifact",
        )
        for m in mcp_items:
            _add("mcp", m)

    return catalog


class EndpointStatsStore:
    """Stores persistent, non-expiring statistics for endpoints and MCP tools."""

    def __init__(self, state_dir: Path | str, *, enabled: bool = True) -> None:
        self.enabled = bool(enabled)
        self.state_dir = Path(state_dir)
        self.path = self.state_dir / "endpoint_stats.sqlite3"
        self._lock = threading.RLock()
        self._dropped_calls_lock = threading.Lock()
        self._dropped_calls = 0
        self._write_connection: sqlite3.Connection | None = None
        self.state_dir.mkdir(parents=True, exist_ok=True)
        if self.enabled:
            self._init_db()

    def _connect(
        self, timeout_seconds: float = 5.0, *, check_same_thread: bool = True, wal: bool = True,
    ) -> sqlite3.Connection:
        return connect_sqlite(
            self.path,
            timeout_seconds=timeout_seconds,
            check_same_thread=check_same_thread,
            wal=wal,
        )

    def close(self) -> None:
        """Close the reusable writer connection during shutdown."""
        with self._lock:
            connection, self._write_connection = self._write_connection, None
            if connection is not None:
                connection.close()

    def _note_dropped_call(self) -> None:
        with self._dropped_calls_lock:
            self._dropped_calls += 1

    def __del__(self) -> None:
        try:
            self.close()
        except Exception:
            pass

    def _init_db(self) -> None:
        with self._lock, closing(self._connect(wal=False)) as con:
            tables = {
                str(row[0]) for row in con.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
                )
            }
            if "endpoint_stats" in tables:
                raise RuntimeError("basename endpoint statistics require the offline updater migration")
            if tables - {"endpoint_stats_basename_archive", "endpoint_stats_exact", "endpoint_call_ids"}:
                raise RuntimeError("endpoint statistics database contains unsupported tables")
            if ("endpoint_stats_exact" in tables
                    and _table_signature(con, "endpoint_stats_exact") != ENDPOINT_STATS_TABLE_SIGNATURE):
                raise RuntimeError("unsupported exact endpoint statistics schema")
            if ("endpoint_call_ids" in tables
                    and _table_signature(con, "endpoint_call_ids") != ENDPOINT_CALL_IDS_TABLE_SIGNATURE):
                raise RuntimeError("unsupported endpoint call-id schema")
            con.execute("PRAGMA journal_mode=WAL")
            con.execute("PRAGMA synchronous=NORMAL")
            columns = [
                "scope_root TEXT NOT NULL DEFAULT ''",
                "item_type TEXT NOT NULL",
                "item_name TEXT NOT NULL",
                "calls INTEGER NOT NULL DEFAULT 0",
                "success_calls INTEGER NOT NULL DEFAULT 0",
                "fail_calls INTEGER NOT NULL DEFAULT 0",
            ]
            for i in range(NUM_BUCKETS):
                columns.append(f"b{i} INTEGER NOT NULL DEFAULT 0")
            columns.append("last_used REAL NOT NULL DEFAULT 0")
            columns.append("PRIMARY KEY(scope_root, item_type, item_name)")

            con.execute(f"CREATE TABLE IF NOT EXISTS endpoint_stats_exact ({', '.join(columns)})")
            con.execute("CREATE TABLE IF NOT EXISTS endpoint_call_ids (seq INTEGER PRIMARY KEY AUTOINCREMENT, event_id TEXT NOT NULL UNIQUE, created_at REAL NOT NULL)")
            con.execute("CREATE INDEX IF NOT EXISTS idx_endpoint_call_ids_created ON endpoint_call_ids(created_at)")
            if _table_signature(con, "endpoint_stats_exact") != ENDPOINT_STATS_TABLE_SIGNATURE:
                raise RuntimeError("unsupported exact endpoint statistics schema")
            if _table_signature(con, "endpoint_call_ids") != ENDPOINT_CALL_IDS_TABLE_SIGNATURE:
                raise RuntimeError("unsupported endpoint call-id schema")
            con.commit()

    def record_call(
        self,
        *,
        item_type: str,
        item_name: str,
        duration_ms: float,
        success: bool | None = True,
        root: str = "",
        event_id: str = "",
    ) -> None:
        """Record a call; None leaves its outcome unknown while retaining latency."""
        if not self.enabled:
            return
        clean_type = "mcp" if str(item_type).lower().strip() == "mcp" else "endpoint"
        clean_name = str(item_name).strip()[:200]
        if not clean_name:
            return
        if not isinstance(event_id, str) or len(event_id) > 128 or any(ord(ch) < 32 for ch in event_id):
            return
        safe_root = _exact_project_scope(root)
        b_idx = get_latency_bucket_index(duration_ms)
        is_succ = 1 if success is not None and bool(success) else 0
        is_fail = 1 if success is not None and not success else 0
        now = time.time()

        col_b = f"b{b_idx}"
        sql = f"""
        INSERT INTO endpoint_stats_exact(
            scope_root, item_type, item_name, calls, success_calls, fail_calls, {col_b}, last_used
        ) VALUES (?, ?, ?, 1, ?, ?, 1, ?)
        ON CONFLICT(scope_root, item_type, item_name) DO UPDATE SET
            calls = calls + 1,
            success_calls = success_calls + ?,
            fail_calls = fail_calls + ?,
            {col_b} = {col_b} + 1,
            last_used = ?
        """
        con: sqlite3.Connection | None = None
        if not self._lock.acquire(timeout=_RECORD_CALL_LOCK_TIMEOUT_SECONDS):
            self._note_dropped_call()
            return
        try:
            con = self._write_connection
            if con is None:
                con = self._connect(
                    timeout_seconds=_RECORD_CALL_SQLITE_TIMEOUT_SECONDS,
                    check_same_thread=False,
                )
                self._write_connection = con
            with write_transaction(
                con,
                max_duration_seconds=_RECORD_CALL_SQLITE_TIMEOUT_SECONDS,
                rollback_label="endpoint stats update",
            ):
                if event_id:
                    cursor = con.execute("INSERT OR IGNORE INTO endpoint_call_ids(event_id, created_at) VALUES (?, ?)", (event_id, now))
                    if cursor.rowcount == 0:
                        return
                con.execute(sql, (safe_root, clean_type, clean_name, is_succ, is_fail, now, is_succ, is_fail, now))
                if event_id:
                    con.execute("DELETE FROM endpoint_call_ids WHERE created_at < ? OR seq <= (SELECT MAX(seq) - 100000 FROM endpoint_call_ids)", (now - 7 * 86400,))
        except (sqlite3.Error, TimeoutError):
            self._note_dropped_call()
            if con is not None and self._write_connection is con:
                self._write_connection = None
                try:
                    con.close()
                except sqlite3.Error:
                    pass
        finally:
            self._lock.release()

    def get_stats(
        self,
        root: str | None = None,
        *,
        include_unused: bool = True,
        include_buckets: bool = False,
    ) -> dict[str, Any]:
        """Query statistics, optionally filtered to a project root or aggregated globally."""
        if not self.enabled:
            return {"success": False, "error": "endpoint stats disabled", "projects": [], "items": []}

        is_global = root is None or str(root).strip() in ("", "all", "__all__")
        scope_kind, target_root = _scope_selector(root)
        if not is_global and (scope_kind == "invalid" or not target_root):
            return {"success": False, "error": "expected absolute root or explicit project selector", "projects": [], "items": []}

        catalog = get_registered_surface_catalog()
        known_map: dict[tuple[str, str], dict[str, Any]] = {}
        for c in catalog:
            entry = {
                "type": c["type"],
                "name": c["name"],
                "calls": 0,
                "success_calls": 0,
                "fail_calls": 0,
                "unknown_calls": 0,
                "success_rate": None,
                "p50_ms": 0.0,
                "p95_ms": 0.0,
                "p99_ms": 0.0,
                "latency_censored": False,
                "latency_lower_bounds": [],
                "last_used": 0.0,
                "status": "unused",
                "issues": [],
            }
            if include_buckets:
                entry["bucket_counts"] = [0] * NUM_BUCKETS
            known_map[(c["type"], c["name"])] = entry

        projects: list[str] = []
        try:
            with closing(self._connect()) as con:
                con.execute("BEGIN")
                if is_global:
                    projects = [str(r[0]) for r in con.execute("SELECT DISTINCT scope_root FROM endpoint_stats_exact WHERE scope_root != '' ORDER BY scope_root").fetchall()]

                    # Global requests need dynamic names from every project.
                    db_items = con.execute("SELECT item_type, item_name FROM endpoint_stats_exact").fetchall()
                    for d_type, d_name in db_items:
                        key = (str(d_type), str(d_name))
                        if key not in known_map:
                            entry = {
                                "type": str(d_type),
                                "name": str(d_name),
                                "calls": 0,
                                "success_calls": 0,
                                "fail_calls": 0,
                                "unknown_calls": 0,
                                "success_rate": None,
                                "p50_ms": 0.0,
                                "p95_ms": 0.0,
                                "p99_ms": 0.0,
                                "latency_censored": False,
                                "latency_lower_bounds": [],
                                "last_used": 0.0,
                                "status": "unused",
                                "issues": [],
                            }
                            if include_buckets:
                                entry["bucket_counts"] = [0] * NUM_BUCKETS
                            known_map[key] = entry

                bucket_cols = ", ".join(f"b{i}" for i in range(NUM_BUCKETS))
                if is_global:
                    query = f"""
                    SELECT item_type, item_name,
                           SUM(calls), SUM(success_calls), SUM(fail_calls),
                           {', '.join(f'SUM(b{i})' for i in range(NUM_BUCKETS))},
                           MAX(last_used)
                    FROM endpoint_stats_exact
                    GROUP BY item_type, item_name
                    """
                    rows = con.execute(query).fetchall()
                else:
                    query = f"""
                    SELECT item_type, item_name,
                           calls, success_calls, fail_calls,
                           {bucket_cols},
                           last_used
                    FROM endpoint_stats_exact
                    WHERE scope_root = ?
                    """
                    rows = con.execute(query, (target_root,)).fetchall()

                for r in rows:
                    itype = str(r[0])
                    iname = str(r[1])
                    calls = int(r[2] or 0)
                    succ = int(r[3] or 0)
                    fail = int(r[4] or 0)
                    b_counts = [int(r[5 + i] or 0) for i in range(NUM_BUCKETS)]
                    l_used = float(r[5 + NUM_BUCKETS] or 0.0)

                    p50, p95, p99 = calculate_percentiles(b_counts, calls)
                    before_open_bucket = sum(b_counts[:-1])
                    latency_lower_bounds = [
                        key
                        for key, quantile in (("p50_ms", 0.50), ("p95_ms", 0.95), ("p99_ms", 0.99))
                        if b_counts[-1] > 0 and quantile * calls > before_open_bucket
                    ]
                    known = succ + fail
                    succ_rate = round((succ / known) * 100.0, 1) if known > 0 else None

                    issues: list[str] = []
                    status = "active"
                    if calls == 0:
                        status = "unused"
                    else:
                        if succ_rate is not None and succ_rate < 90.0:
                            issues.append("failing")
                        if p95 >= 1000.0:
                            issues.append("slow")
                        if issues:
                            status = issues[0]

                    entry = {
                        "type": itype,
                        "name": iname,
                        "calls": calls,
                        "success_calls": succ,
                        "fail_calls": fail,
                        "unknown_calls": max(0, calls - known),
                        "success_rate": succ_rate,
                        "p50_ms": p50,
                        "p95_ms": p95,
                        "p99_ms": p99,
                        "latency_censored": bool(b_counts and b_counts[-1] > 0),
                        "latency_lower_bounds": latency_lower_bounds,
                        "last_used": l_used,
                        "status": status,
                        "issues": issues,
                    }
                    if include_buckets:
                        entry["bucket_counts"] = b_counts
                    known_map[(itype, iname)] = entry
        except sqlite3.Error:
            return {"success": False, "error": "endpoint stats unavailable", "projects": [], "items": []}

        all_items = list(known_map.values())
        unused_count = sum(1 for it in all_items if it["calls"] == 0)
        slow_count = sum(1 for it in all_items if "slow" in it["issues"])
        failing_count = sum(1 for it in all_items if "failing" in it["issues"])

        if not include_unused:
            items = [it for it in all_items if it["calls"] > 0]
        else:
            items = all_items

        result = {
            "success": True,
            "window": "stored_since_reset",
            "latency_method": "fixed_histogram_bucket_estimate",
            "histogram_bucket_ceiling_ms": int(BUCKET_INTERVALS[-1][1]),
            "histogram_top_bucket_open_ended": True,
            "histogram_top_bucket_lower_bound_ms": int(BUCKET_INTERVALS[-1][0]),
            "dropped_calls_since_process_start": self._dropped_calls,
            "last_used_unit": "unix_seconds",
            "root": target_root if not is_global else "",
            "is_global": is_global,
            "project_scope_precision": "exact_root",
            "total_items": len(all_items),
            "unused_count": unused_count,
            "slow_count": slow_count,
            "failing_count": failing_count,
            "items": items,
        }
        if is_global:
            result["projects"] = projects
        return result

    def reset(self, root: str | None = None) -> bool:
        """Reset statistics globally or for a specific project."""
        if not self.enabled:
            return False
        is_global = root is None or str(root).strip() in ("", "all", "__all__")
        scope_kind, target_root = _scope_selector(root)
        if not is_global and (scope_kind == "invalid" or not target_root):
            return False
        try:
            with self._lock, closing(self._connect()) as con:
                if is_global:
                    con.execute("DELETE FROM endpoint_stats_exact")
                else:
                    con.execute("DELETE FROM endpoint_stats_exact WHERE scope_root = ?", (target_root,))
                con.commit()
            return True
        except sqlite3.Error:
            return False
