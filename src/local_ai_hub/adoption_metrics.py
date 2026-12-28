"""Privacy-safe, bounded adoption telemetry aggregates."""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from contextlib import closing
import math
import os
import re
import sqlite3
import threading
import time
from numbers import Rational, Real
from typing import Any, Callable

from .operation_contracts import HARDWARE_PROFILE_ORDER, operation_contract
from .sqlite_support import connect_sqlite, is_busy_error


_MCP_ADAPTER_IDENTITIES = (
    "codex", "claude", "antigravity", "cursor", "windsurf", "devin",
    "gemini_cli", "opencode", "vscode", "generic_mcp",
)
# A protocol declaration is explicitly not a verified host or adapter.
_MCP_DECLARED_HTTP_IDENTITIES = ("http_declared_codex",)
_MCP_CLIENT_IDENTITIES = (*_MCP_ADAPTER_IDENTITIES, *_MCP_DECLARED_HTTP_IDENTITIES, "unknown")


def _safe_client_identity(value: Any) -> str:
    return value if type(value) is str and value in _MCP_CLIENT_IDENTITIES else "unknown"


def _client_attribution(value: str) -> str:
    if value in _MCP_DECLARED_HTTP_IDENTITIES:
        return "protocol_declared_unverified"
    if value in _MCP_ADAPTER_IDENTITIES:
        return "adapter_identity_unverified"
    return "unknown"


_IDENTIFIER = re.compile(r"^[a-z][a-z0-9_-]{0,63}$")
_OUTCOMES = {"used", "bypassed", "blocked", "failed", "recommended", "fallback_used", "outcome_unknown", "in_progress"}
_REASONS = {"policy", "unsupported", "unavailable", "timeout", "validation", "explicit_client_signal", "other"}
_FORBIDDEN = {"prompt", "source", "content", "path", "secret", "token", "password", "api_key"}


def _identifier(value: str, field: str) -> str:
    if type(value) is not str:
        raise ValueError(f"{field} must be a string")
    normalized = value.strip().lower()
    if not _IDENTIFIER.fullmatch(normalized) or normalized in _FORBIDDEN:
        raise ValueError(f"{field} must be a safe normalized identifier")
    return normalized


def _bucket_integer(value: int | float | None) -> int | None:
    if value is None or isinstance(value, bool) or not isinstance(value, Real):
        return None
    if isinstance(value, Rational):
        return int(value) if value >= 0 else None
    try:
        if not math.isfinite(value) or value < 0:
            return None
        return int(value)
    except (OverflowError, TypeError, ValueError):
        return None


def _duration_bucket(value: int | float | None) -> str | None:
    bucket_value = _bucket_integer(value)
    if bucket_value is None:
        return None
    if bucket_value <= 50: return "0-50ms"
    if bucket_value <= 250: return "51-250ms"
    if bucket_value <= 500: return "251-500ms"
    if bucket_value <= 2000: return "501ms-2s"
    return "2s+"


def _output_bucket(value: int | None) -> str | None:
    bucket_value = _bucket_integer(value)
    if bucket_value is None:
        return None
    if bucket_value <= 255: return "0-255B"
    if bucket_value <= 1023: return "256B-1KiB"
    if bucket_value <= 4095: return "1-4KiB"
    return "4KiB+"


@dataclass(frozen=True, slots=True)
class _AdoptionRow:
    day: str
    cutoff: str
    tool: str
    action: str
    intent: str
    outcome: str
    reason: str
    latency: str
    output: str
    client: str | None
    profile: str | None
    attempts: int
    retries: int


class AdoptionMetricsStore:
    """Stores only daily low-cardinality aggregates; never raw tool payloads."""

    def __init__(self, state_dir: Path | str, *, retention_days: int = 35, max_actions: int = 256):
        if isinstance(state_dir, bool) or not isinstance(state_dir, (str, os.PathLike)):
            raise TypeError("state_dir must be a path string or path-like value")
        state_path = os.fspath(state_dir)
        if not isinstance(state_path, str):
            raise TypeError("state_dir must resolve to a string path")
        if "\x00" in state_path:
            raise ValueError("state_dir cannot contain a NUL character")
        if not state_path.strip():
            raise ValueError("state_dir cannot be blank")
        if type(retention_days) is not int or type(max_actions) is not int:
            raise TypeError("retention_days and max_actions must be integers")
        validated_retention_days = max(2, min(retention_days, 365))
        validated_max_actions = max(16, min(max_actions, 1024))
        self.path = Path(state_path) / "adoption_metrics.sqlite3"
        self.retention_days = validated_retention_days
        self.max_actions = validated_max_actions
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._initialize()

    def _connect(self, *, timeout_seconds: float = 5.0):
        return connect_sqlite(self.path, timeout_seconds=timeout_seconds)

    def _initialize(self) -> None:
        for attempt in range(5):
            try:
                with closing(self._connect(timeout_seconds=0.5)) as con:
                    con.execute("PRAGMA journal_mode=WAL")
                    con.execute("CREATE TABLE IF NOT EXISTS daily_adoption (day TEXT NOT NULL, tool TEXT NOT NULL, action TEXT NOT NULL, intent TEXT NOT NULL, outcome TEXT NOT NULL, reason TEXT NOT NULL DEFAULT '', latency_bucket TEXT NOT NULL DEFAULT '', output_bucket TEXT NOT NULL DEFAULT '', count INTEGER NOT NULL, PRIMARY KEY(day, tool, action, intent, outcome, reason, latency_bucket, output_bucket))")
                    con.execute("""CREATE TABLE IF NOT EXISTS daily_mcp_activity (
                        day TEXT NOT NULL, tool TEXT NOT NULL, action TEXT NOT NULL,
                        client TEXT NOT NULL, profile TEXT NOT NULL, outcome TEXT NOT NULL,
                        calls INTEGER NOT NULL, attempts INTEGER NOT NULL, retries INTEGER NOT NULL,
                        PRIMARY KEY(day, tool, action, client, profile, outcome))""")
                    con.execute("CREATE TABLE IF NOT EXISTS adoption_actions (tool TEXT NOT NULL, action TEXT NOT NULL, last_seen_day TEXT NOT NULL, PRIMARY KEY(tool, action))")
                    con.commit()
                return
            except sqlite3.OperationalError as exc:
                if not is_busy_error(exc) or attempt == 4:
                    raise
                time.sleep(min(0.02 * (2 ** attempt), 0.2))

    def record(
        self, tool: str, action: str, intent: str, outcome: str, *,
        fallback_reason: str | None = None, duration_ms: int | float | None = None,
        output_size: int | None = None, now: datetime | None = None,
        attempts: int = 0, retries: int = 0, client: str | None = None,
        profile: str | None = None, **unsafe: Any,
    ) -> None:
        self._write_row(self._prepare_row(
            tool, action, intent, outcome, fallback_reason=fallback_reason,
            duration_ms=duration_ms, output_size=output_size, now=now,
            attempts=attempts, retries=retries, client=client, profile=profile, **unsafe,
        ))

    def _prepare_row(
        self, tool: str, action: str, intent: str, outcome: str, *,
        fallback_reason: str | None = None, duration_ms: int | float | None = None,
        output_size: int | None = None, now: datetime | None = None,
        attempts: int = 0, retries: int = 0, client: str | None = None,
        profile: str | None = None, **unsafe: Any,
    ) -> _AdoptionRow:
        if client is not None:
            # Only fixed adapter/explicitly unverified protocol categories,
            # never raw request labels, headers, session IDs or versions.
            client = _safe_client_identity(client)
            if profile not in HARDWARE_PROFILE_ORDER:
                profile = "unknown"
        if type(attempts) is not int or type(retries) is not int or not 0 <= retries <= attempts:
            raise ValueError("invalid transport attempt counts")
        if unsafe:
            raise ValueError("telemetry fields must be safe normalized identifiers; prompts, source, content, secrets, and paths are rejected")
        tool = _identifier(tool, "tool")
        # A reserved payload-field word may also be an authored public action
        # name (currently repo/artifact "source"). Only that exact registered
        # tool/action pair is safe; arbitrary labels and raw fields stay denied.
        action_label = action.strip().lower() if type(action) is str else ""
        contract = operation_contract(tool) if action_label in _FORBIDDEN else None
        if (action_label in _FORBIDDEN and contract is not None
                and action_label in contract.get("actions", {})):
            action = action_label
        else:
            action = _identifier(action, "action")
        intent = _identifier(intent, "intent")
        outcome = _identifier(outcome, "outcome")
        if outcome not in _OUTCOMES:
            raise ValueError("outcome must be a supported aggregate")
        reason = ""
        if fallback_reason is not None:
            if type(fallback_reason) is not str:
                raise ValueError("fallback reason must be a string")
            reason = fallback_reason.strip().lower()
            if reason not in _REASONS:
                raise ValueError("fallback reason must be safe fallback category")
        if outcome in {"blocked", "failed", "bypassed"} and not reason:
            reason = "other"
        if now is not None and not isinstance(now, datetime):
            raise ValueError("now must be a datetime")
        current = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
        day = current.date().isoformat()
        latency = _duration_bucket(duration_ms)
        output = _output_bucket(output_size)
        return _AdoptionRow(day, (current.date() - timedelta(days=self.retention_days - 1)).isoformat(),
                            tool, action, intent, outcome, reason, latency or "", output or "",
                            client, profile, attempts, retries)

    def _write_row(self, row: _AdoptionRow, *, timeout_seconds: float | None = None,
                   write_allowed: Callable[[], bool] | None = None) -> bool:
        """Keep direct writes synchronous; a worker may bound its lock attempt."""
        deadline = time.monotonic() + timeout_seconds if timeout_seconds is not None else None
        if deadline is None:
            self._lock.acquire()
        elif not self._lock.acquire(timeout=max(0.0, deadline - time.monotonic())):
            raise TimeoutError("adoption metrics writer busy")
        try:
            connection = (self._connect() if deadline is None else
                          self._connect(timeout_seconds=max(0.001, deadline - time.monotonic())))
            with closing(connection) as con:
                if write_allowed is not None:
                    # Wait for the actual writer first, then recheck the live
                    # opt-in/owner. Queued work cannot persist stale consent.
                    con.execute("BEGIN IMMEDIATE")
                    if not write_allowed():
                        return False
                con.execute("INSERT INTO daily_adoption(day, tool, action, intent, outcome, reason, latency_bucket, output_bucket, count) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1) ON CONFLICT(day, tool, action, intent, outcome, reason, latency_bucket, output_bucket) DO UPDATE SET count = count + 1", (row.day, row.tool, row.action, row.intent, row.outcome, row.reason, row.latency, row.output))
                con.execute("INSERT INTO adoption_actions(tool, action, last_seen_day) VALUES (?, ?, ?) ON CONFLICT(tool, action) DO UPDATE SET last_seen_day = MAX(adoption_actions.last_seen_day, excluded.last_seen_day)", (row.tool, row.action, row.day))
                if row.client is not None:
                    con.execute("""INSERT INTO daily_mcp_activity VALUES (?, ?, ?, ?, ?, ?, 1, ?, ?)
                        ON CONFLICT(day, tool, action, client, profile, outcome) DO UPDATE SET
                        calls = calls + 1, attempts = attempts + excluded.attempts,
                        retries = retries + excluded.retries""",
                        (row.day, row.tool, row.action, row.client, row.profile, row.outcome, row.attempts, row.retries))
                con.execute("DELETE FROM daily_mcp_activity WHERE day < ?", (row.cutoff,))
                con.execute("DELETE FROM daily_adoption WHERE day < ?", (row.cutoff,))
                con.execute("DELETE FROM adoption_actions WHERE rowid NOT IN (SELECT rowid FROM adoption_actions ORDER BY last_seen_day DESC LIMIT ?)", (self.max_actions,))
                if write_allowed is not None and not write_allowed():
                    return False  # Closing rolls back the entire uncommitted row.
                con.commit()
            return True
        finally:
            self._lock.release()

    def record_explicit_bypass(self, tool: str, action: str, intent: str, *, reason: str = "explicit_client_signal", now: datetime | None = None) -> None:
        self.record(tool, action, intent, "bypassed", fallback_reason=reason, now=now)

    def report(
        self, *, days: int = 7, now: datetime | None = None,
        include_activity: bool = False, activity_limit: int = 32,
    ) -> dict[str, Any]:
        if isinstance(days, bool) or not isinstance(days, int):
            raise ValueError("days must be an integer")
        days = max(1, min(days, self.retention_days))
        if type(activity_limit) is not int or not 1 <= activity_limit <= 128:
            raise ValueError("activity_limit must be an integer between 1 and 128")
        if now is not None and not isinstance(now, datetime):
            raise ValueError("now must be a datetime")
        current = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
        end = current.date()
        start = end - timedelta(days=days - 1)
        start_text = start.isoformat()
        end_text = end.isoformat()
        with self._lock:
            with closing(self._connect()) as con:
                rows = con.execute("SELECT day, tool, action, outcome, reason, latency_bucket, output_bucket, count FROM daily_adoption WHERE day >= ? AND day <= ?", (start_text, end_text)).fetchall()
                if include_activity:
                    # Reuse the existing grouped-count read to obtain complete
                    # bounded per-client counts even when action groups truncate.
                    # Normalize unexpected legacy labels in SQL before exposure.
                    placeholders = ",".join("?" for _ in _MCP_CLIENT_IDENTITIES)
                    client_totals = con.execute(f"""SELECT
                        CASE WHEN client IN ({placeholders}) THEN client ELSE 'unknown' END AS client_label,
                        outcome, COUNT(*), SUM(calls), SUM(attempts), SUM(retries)
                        FROM (
                            SELECT client, outcome, SUM(calls) AS calls, SUM(attempts) AS attempts,
                                SUM(retries) AS retries FROM daily_mcp_activity
                            WHERE day BETWEEN ? AND ?
                            GROUP BY tool, action, client, profile, outcome
                        ) GROUP BY client_label, outcome""",
                        (*_MCP_CLIENT_IDENTITIES, start_text, end_text)).fetchall()
                    activity_group_count = sum(int(row[2]) for row in client_totals)
                    activity = con.execute("""SELECT tool, action, client, profile, outcome,
                        SUM(calls), SUM(attempts), SUM(retries) FROM daily_mcp_activity
                        WHERE day BETWEEN ? AND ? GROUP BY tool, action, client, profile, outcome
                        ORDER BY SUM(calls) DESC, tool, action, client, profile, outcome
                        LIMIT ?""", (start_text, end_text, activity_limit)).fetchall()
                dormant = con.execute("SELECT tool, action FROM adoption_actions WHERE last_seen_day < ? ORDER BY tool, action", (start_text,)).fetchall()
        daily = { (start + timedelta(days=index)).isoformat(): {"day": (start + timedelta(days=index)).isoformat(), **{outcome: 0 for outcome in _OUTCOMES}} for index in range(days) }
        totals = {outcome: 0 for outcome in _OUTCOMES}
        reasons: dict[str, int] = {}; failures: dict[str, int] = {}; latency: dict[str, int] = {}; output: dict[str, int] = {}; actions: dict[tuple[str, str, str], int] = {}
        for day, tool, action, outcome, reason, latency_bucket, output_bucket, count in rows:
            count = int(count)
            if day not in daily:
                daily[day] = {"day": day, **{o: 0 for o in _OUTCOMES}}
            if outcome in daily[day]:
                daily[day][outcome] += count
            else:
                daily[day][outcome] = count
            totals[outcome] = totals.get(outcome, 0) + count
            key = (tool, action, outcome); actions[key] = actions.get(key, 0) + count
            if outcome == "blocked" and reason: reasons[reason] = reasons.get(reason, 0) + count
            if outcome == "failed" and reason: failures[reason] = failures.get(reason, 0) + count
            if latency_bucket: latency[latency_bucket] = latency.get(latency_bucket, 0) + count
            if output_bucket: output[output_bucket] = output.get(output_bucket, 0) + count
        local_used = sum(
            count for (tool, _action, outcome), count in actions.items()
            if tool == "local_ai_task" and outcome == "used"
        )
        mcp_clients: dict[str, dict[str, Any]] = {}
        if include_activity:
            for label, outcome, _groups, calls, attempts, retries in client_totals:
                client = _safe_client_identity(label)
                row = mcp_clients.setdefault(client, {
                    "client": client, "client_attribution": _client_attribution(client),
                    "calls": 0, "attempts": 0, "retries": 0, "outcomes": {},
                })
                row["calls"] += int(calls)
                row["attempts"] += int(attempts)
                row["retries"] += int(retries)
                safe_outcome = outcome if outcome in _OUTCOMES else "unknown"
                row["outcomes"][safe_outcome] = row["outcomes"].get(safe_outcome, 0) + int(calls)
        return {
            "days": days,
            "daily": list(daily.values()),
            "totals": totals,
            "routing_adoption": {
                "local_recommended": totals.get("recommended", 0),
                "local_used": local_used,
                "bypassed": totals.get("bypassed", 0),
                "fallback_used": totals.get("fallback_used", 0),
            },
            **({"mcp_activity": [
                {"tool": tool, "action": action, "client": _safe_client_identity(client),
                 "client_attribution": _client_attribution(_safe_client_identity(client)), "profile": profile,
                 "outcome": outcome, "calls": calls, "attempts": attempts, "retries": retries}
                for tool, action, client, profile, outcome, calls, attempts, retries in activity
            ], "mcp_clients": sorted(mcp_clients.values(), key=lambda row: (-row["calls"], row["client"])),
            "mcp_activity_status": {
                "groups_returned": len(activity), "groups_total": activity_group_count,
                "row_limit": activity_limit, "truncated": activity_group_count > len(activity),
            }} if include_activity else {}),
            "action_adoption": [{"tool": tool, "action": action, "outcome": outcome, "count": count} for (tool, action, outcome), count in sorted(actions.items())],
            "blocked_reasons": [{"reason": key, "count": value} for key, value in sorted(reasons.items())],
            "terminal_failures": [{"reason": key, "count": value} for key, value in sorted(failures.items())],
            "dormant_actions": [f"{tool}:{action}" for tool, action in dormant],
            "latency_buckets": [{"bucket": key, "count": value} for key, value in sorted(latency.items())],
            "output_size_buckets": [{"bucket": key, "count": value} for key, value in sorted(output.items())],
        }


class AdoptionMetricsReporter:
    """Bounded process-local queue of normalized adoption aggregates only."""

    def __init__(self, allowed: Callable[[AdoptionMetricsStore], bool], *, capacity: int = 1024,
                 idle_seconds: float = 15.0, retry_seconds: float = 5.0, shutdown_seconds: float = 0.5):
        self._allowed = allowed
        self._capacity = capacity
        self._idle_seconds = idle_seconds
        self._retry_seconds = retry_seconds
        self._shutdown_seconds = shutdown_seconds
        self._condition = threading.Condition()
        self._queue: deque[tuple[AdoptionMetricsStore, _AdoptionRow, float]] = deque()
        self._thread: threading.Thread | None = None
        self._closed = False
        self._close_deadline = float("inf")
        self._inflight = 0
        self._written = 0
        self._dropped = 0
        self._policy_discarded = 0

    def submit(self, store: AdoptionMetricsStore, *args: Any, **kwargs: Any) -> None:
        # Capture observation day and validate/bucket every field before queueing.
        # The worker never retains arbitrary source, prompts or request metadata.
        row = store._prepare_row(*args, **kwargs)
        with self._condition:
            if self._closed or len(self._queue) >= self._capacity:
                self._dropped += 1
                return
            self._queue.append((store, row, time.monotonic() + self._retry_seconds))
            if self._thread is None or not self._thread.is_alive():
                self._thread = threading.Thread(target=self._run, name="local-ai-adoption-metrics", daemon=True)
                try:
                    self._thread.start()
                except RuntimeError:
                    self._thread = None
                    self._dropped += len(self._queue)
                    self._queue.clear()
                    return
            self._condition.notify()

    def _current_allowed(self, store: AdoptionMetricsStore) -> bool:
        try:
            return time.monotonic() < self._close_deadline and self._allowed(store)
        except Exception:
            return False

    def _write(self, store: AdoptionMetricsStore, row: _AdoptionRow, deadline: float) -> str:
        while True:
            remaining = min(deadline, self._close_deadline) - time.monotonic()
            if remaining <= 0:
                return "dropped"
            if not self._current_allowed(store):
                return "policy_discarded"
            try:
                written = store._write_row(row, timeout_seconds=min(0.05, remaining),
                                           write_allowed=lambda: time.monotonic() < deadline and self._current_allowed(store))
                if written:
                    return "written"
                return "dropped" if time.monotonic() >= min(deadline, self._close_deadline) else "policy_discarded"
            except (TimeoutError, sqlite3.OperationalError) as exc:
                if not isinstance(exc, TimeoutError) and not is_busy_error(exc):
                    return "dropped"
                # Busy attempts roll back before retry, never replay a committed row.
                time.sleep(min(0.025, max(0.0, remaining)))
            except Exception:
                return "dropped"

    def _run(self) -> None:
        while True:
            with self._condition:
                if not self._queue:
                    self._condition.wait_for(lambda: self._queue or self._closed, self._idle_seconds)
                if not self._queue or time.monotonic() >= self._close_deadline:
                    self._dropped += len(self._queue)
                    self._queue.clear()
                    self._thread = None
                    self._condition.notify_all()
                    return
                store, row, deadline = self._queue.popleft()
                self._inflight = 1
            result = self._write(store, row, deadline)
            with self._condition:
                if result == "written":
                    self._written += 1
                elif result == "policy_discarded":
                    self._policy_discarded += 1
                else:
                    self._dropped += 1
                self._inflight = 0
                self._condition.notify_all()

    def diagnostic_snapshot(self, *, enabled: bool, available: bool = True) -> dict[str, Any]:
        with self._condition:
            visible = enabled and available
            return {"state": "enabled" if visible else "unavailable" if enabled else "disabled", "scope": "process",
                    "queue_capacity": self._capacity if visible else None,
                    "queue_depth": len(self._queue) if visible else None,
                    "inflight": self._inflight if visible else None,
                    "written_events": self._written if visible else None,
                    "dropped_events": self._dropped if visible else None,
                    "policy_discarded_events": self._policy_discarded if visible else None}

    def wait_idle(self, timeout: float) -> bool:
        """Bounded explicit drain observation; not used by foreground MCP calls."""
        with self._condition:
            return self._condition.wait_for(lambda: not self._queue and not self._inflight, timeout)

    def close(self) -> None:
        with self._condition:
            if self._closed:
                return
            self._closed = True
            self._close_deadline = time.monotonic() + self._shutdown_seconds
            thread = self._thread
            self._condition.notify_all()
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=self._shutdown_seconds + 0.075)
        with self._condition:
            self._dropped += len(self._queue)
            self._queue.clear()
            self._condition.notify_all()
