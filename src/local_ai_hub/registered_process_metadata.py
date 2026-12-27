"""Passive recorded task-bound daemon metadata; never poll or clean a process."""
from __future__ import annotations

import math
import os
import re
import time
from collections.abc import Mapping
from contextlib import closing
from itertools import islice
from pathlib import Path
from typing import Any

from .agent_task_models import TaskScopeSnapshot, _task_scope_root
from .registered_task_board_preview import TASK_LIMIT, _identifier, _recorded_task_candidates
from .sqlite_support import connect_sqlite

REGISTRY_SCAN_LIMIT = 128
PROCESS_LIMIT = 3
_DAEMON_ID = re.compile(r"dmn_[0-9a-f]{32}")


def _timestamp(value: object) -> bool:
    return type(value) in (int, float) and 0 < value <= 1e12 and math.isfinite(value)


def _recorded_daemon_sample(broker: Any, task_ids: set[str]) -> tuple[dict[str, list[dict[str, Any]]], bool, bool]:
    """Copy only bounded metadata, never access process handles or status helpers."""
    lock = getattr(broker, "_daemons_lock", None)
    if lock is None or not lock.acquire(timeout=0.1):
        return {}, False, False
    try:
        if not isinstance(broker._daemons, dict):
            return {}, False, False
        sampled = list(islice(broker._daemons.items(), REGISTRY_SCAN_LIMIT + 1))
        rows: dict[str, list[dict[str, Any]]] = {}
        for daemon_id, info in sampled[:REGISTRY_SCAN_LIMIT]:
            if (not isinstance(daemon_id, str) or _DAEMON_ID.fullmatch(daemon_id) is None
                    or not isinstance(info, dict) or info.get("daemon_id") != daemon_id):
                continue
            task_id = info.get("task_id")
            if not isinstance(task_id, str) or task_id not in task_ids:
                continue
            cwd, started, expires = info.get("cwd"), info.get("started_at"), info.get("expires_at")
            # Recovered registry entries have no cwd. Never infer ownership from
            # task_id alone because historical canonical task IDs can be reused.
            if (not isinstance(cwd, str) or not cwd or len(cwd) > 4096 or "\x00" in cwd
                    or not Path(cwd).is_absolute() or not _timestamp(started)
                    or not _timestamp(expires) or expires < started):
                continue
            stopped = info.get("process_tree_stopped") is True
            unresolved = info.get("cleanup_unconfirmed") is True
            cleanup = ("confirmed" if stopped and not unresolved else
                       "unconfirmed" if unresolved and not stopped else "not_measured")
            rows.setdefault(task_id, []).append({
                "daemon_id": daemon_id, "cwd": cwd, "started_at": started,
                "expires_at": expires, "recorded_cleanup": cleanup,
            })
        return rows, True, len(sampled) > REGISTRY_SCAN_LIMIT
    finally:
        lock.release()


def preview_recorded_processes(task_store: Any, broker: Any, scope: TaskScopeSnapshot) -> dict[str, Any]:
    """Bounded root task candidates and passive recorded process metadata only."""
    if (task_store is None or broker is None or not getattr(task_store, "_initialized", False)
            or broker.task_store is not task_store or task_store.state_store.enabled is not True):
        raise ValueError("Process metadata store unavailable")
    path = Path(task_store.state_store.db_path).resolve(strict=True)
    with closing(connect_sqlite(path, read_only=True, wal=False, timeout_seconds=0.25)) as con:
        deadline = time.monotonic() + 1.0
        con.set_progress_handler(lambda: int(time.monotonic() >= deadline), 1000)
        con.execute("BEGIN")
        candidates, checked_tasks, invalid_tasks, more_tasks = _recorded_task_candidates(con, scope)
    sampled, registry_observed, sample_limited = _recorded_daemon_sample(
        broker, {task["task_id"] for task in candidates})
    tasks = []
    for candidate in candidates:
        task_id = candidate["task_id"]
        observed = []
        # Task scope is already verified for the candidate. A process row has
        # additional broker policy and registered worktree/launch-time checks.
        if sampled.get(task_id) and _identifier(task_id, 200):
            policy = broker.authorize_auxiliary_action("daemon_status", endpoint="services.command", task_id=task_id)
            if isinstance(policy, dict) and policy.get("allowed") is True:
                task = task_store.get(task_id)
                if (task is not None and scope.matches(task, task_id, require_current_snapshot=False)
                        and _task_scope_root(task) == scope.root
                        and task.checkpoint.state_data.get("_agent_task_scope") == candidate["recorded_scope"]
                        and _timestamp(task.created_at)):
                    worktree = task.checkpoint.state_data.get("worktree")
                    registered = worktree.get("worktree_path") if isinstance(worktree, Mapping) else None
                    if (isinstance(registered, str) and registered and len(registered) <= 4096
                            and "\x00" not in registered and Path(registered).is_absolute() and worktree.get("success") is True):
                        try:
                            registered_path = Path(registered).resolve(strict=True)
                            if not registered_path.is_dir():
                                raise ValueError("Task worktree unavailable")
                            for row in sampled[task_id]:
                                if row["started_at"] < task.created_at:
                                    continue
                                try:
                                    cwd = Path(row["cwd"]).resolve(strict=True)
                                    if (not cwd.is_dir() or os.path.normcase(os.path.commonpath(
                                            [str(cwd), str(registered_path)])) != os.path.normcase(str(registered_path))):
                                        continue
                                except (OSError, RuntimeError, ValueError):
                                    continue
                                observed.append({key: row[key] for key in
                                                 ("daemon_id", "started_at", "expires_at", "recorded_cleanup")})
                        except (OSError, RuntimeError, ValueError):
                            pass
        observed.sort(key=lambda row: (row["started_at"], row["daemon_id"]), reverse=True)
        tasks.append({"task_id": task_id, "status": candidate["status"],
                      "processes": observed[:PROCESS_LIMIT], "more_proven_in_sample": len(observed) > PROCESS_LIMIT})
    if not scope.is_current():
        raise ValueError("Process metadata repository scope changed")
    return {"success": True, "scope": "recorded_checkout_process_metadata", "root": scope.root,
            "task_limit": TASK_LIMIT, "process_limit": PROCESS_LIMIT, "registry_scan_limit": REGISTRY_SCAN_LIMIT,
            "checked_tasks": checked_tasks, "invalid_tasks": invalid_tasks, "more_tasks": more_tasks,
            "task_sample_complete": not more_tasks and invalid_tasks == 0,
            "registry_observed": registry_observed, "registry_sample_limited": sample_limited,
            "live_status_checked": False, "tasks": tasks}
