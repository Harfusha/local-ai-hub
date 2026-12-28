"""Bounded daily latency histograms for retrieval observations."""
from __future__ import annotations

from contextlib import closing
from datetime import datetime, timezone
import json
import math
import sqlite3
from typing import Any

_BOUNDS: tuple[int, ...] = tuple(2 ** n for n in range(27)) + (86400000,)
_METRICS = ("duration_ms", "queue_ms", "fallback_ms")


def _bucket(value: float) -> int:
    return next((bound for bound in _BOUNDS if value <= bound), _BOUNDS[-1])


def _add(con: sqlite3.Connection, created: float, payload: str) -> None:
    try:
        data = json.loads(payload)
        backend, state = data.get("backend"), data.get("state")
        from .retrieval_observability import _BACKENDS, _STATES
        if backend not in _BACKENDS or state not in _STATES:
            return
        day = datetime.fromtimestamp(created, timezone.utc).date().isoformat()
        for metric in _METRICS:
            value = data.get(metric)
            if type(value) not in (int, float) or not math.isfinite(value) or not 0 <= value <= _BOUNDS[-1]:
                continue
            con.execute("""INSERT INTO retrieval_histogram VALUES (?,?,?,?,?,1)
                ON CONFLICT(day,backend,state,metric,bucket) DO UPDATE SET count=count+1""",
                (day, backend, state, metric, _bucket(value)))
    except (ValueError, TypeError, OverflowError):
        return


def update_histograms(con: sqlite3.Connection, snapshots: list[dict[str, Any]]) -> None:
    relevant = [row for row in snapshots if row["name"] == "retrieval_detail"]
    if not relevant:
        return
    exists = con.execute("SELECT 1 FROM sqlite_master WHERE name='retrieval_histogram'").fetchone()
    if not exists:
        con.execute("""CREATE TABLE retrieval_histogram (
            day TEXT, backend TEXT, state TEXT, metric TEXT, bucket INTEGER, count INTEGER,
            PRIMARY KEY(day,backend,state,metric,bucket))""")
        for created, payload in con.execute("SELECT created_at,metrics_json FROM snapshots WHERE name='retrieval_detail'"):
            _add(con, created, payload)
        con.execute("""CREATE INDEX IF NOT EXISTS idx_retrieval_trace
            ON snapshots(json_extract(metrics_json,'$.trace_id'),created_at)
            WHERE name IN ('retrieval_detail','retrieval_fallback')""")
    for row in relevant:
        _add(con, row["created_at"], row["metrics_json"])


def percentiles(telemetry: Any, start_day: str) -> list[dict[str, Any]]:
    path = getattr(telemetry, "path", None)
    if path is None or not path.exists():
        return []
    try:
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=1)) as con:
            rows = con.execute("""SELECT backend,metric,bucket,SUM(count) FROM retrieval_histogram
                WHERE day>=? GROUP BY backend,metric,bucket ORDER BY backend,metric,bucket""", (start_day,)).fetchall()
    except sqlite3.Error:
        return []
    groups: dict[tuple[str, str], list[tuple[int, int]]] = {}
    for backend, metric, bucket, count in rows:
        groups.setdefault((backend, metric), []).append((bucket, count))
    result = []
    for (backend, metric), buckets in groups.items():
        total = sum(count for _, count in buckets)
        def rank(percent: float) -> int:
            target, cumulative = math.ceil(total * percent), 0
            for bound, count in buckets:
                cumulative += count
                if cumulative >= target:
                    return bound
            return buckets[-1][0]
        result.append({"backend": backend, "metric": metric, "samples": total,
                       "p95_upper_ms": rank(.95), "p99_upper_ms": rank(.99)})
    return result


def update_quality(con: sqlite3.Connection, snapshots: list[dict[str, Any]]) -> None:
    relevant = [row for row in snapshots if row["name"] == "retrieval_quality"]
    if not relevant:
        return
    con.execute("""CREATE TABLE IF NOT EXISTS retrieval_quality_daily (
        day TEXT, k INTEGER, observations INTEGER, measured INTEGER,
        precision_sum REAL, recall_sum REAL, reciprocal_sum REAL, ndcg_sum REAL,
        PRIMARY KEY(day,k))""")
    for row in relevant:
        try:
            data = json.loads(row["metrics_json"])
            k = data.get("k")
            if type(k) is not int or not 1 <= k <= 128:
                continue
            names = ("precision_at_k", "recall_at_k", "reciprocal_rank", "ndcg_at_k")
            measured = data.get("available") is True and all(
                type(data.get(name)) in (int, float) and math.isfinite(data[name])
                and 0 <= data[name] <= 1.000001 for name in names)
            values = [min(1.0, data[name]) if measured else 0.0 for name in names]
            day = datetime.fromtimestamp(row["created_at"], timezone.utc).date().isoformat()
            con.execute("""INSERT INTO retrieval_quality_daily VALUES (?,?,1,?,?,?,?,?)
                ON CONFLICT(day,k) DO UPDATE SET observations=observations+1,
                measured=measured+excluded.measured, precision_sum=precision_sum+excluded.precision_sum,
                recall_sum=recall_sum+excluded.recall_sum, reciprocal_sum=reciprocal_sum+excluded.reciprocal_sum,
                ndcg_sum=ndcg_sum+excluded.ndcg_sum""", (day, k, int(measured), *values))
        except (ValueError, TypeError, OverflowError):
            continue


def quality_summary(telemetry: Any, start_day: str) -> list[dict[str, Any]]:
    path = getattr(telemetry, "path", None)
    if path is None or not path.exists():
        return []
    try:
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=1)) as con:
            rows = con.execute("""SELECT day,k,observations,measured,precision_sum,recall_sum,
                reciprocal_sum,ndcg_sum FROM retrieval_quality_daily WHERE day>=? ORDER BY day,k""",
                (start_day,)).fetchall()
    except sqlite3.Error:
        return []
    return [{"day": day, "k": k, "observations": count, "measured": measured,
             "precision_at_k": p / measured if measured else None,
             "recall_at_k": r / measured if measured else None,
             "reciprocal_rank": m / measured if measured else None,
             "ndcg_at_k": n / measured if measured else None, "scope": "reviewed_slate"}
            for day, k, count, measured, p, r, m, n in rows]
