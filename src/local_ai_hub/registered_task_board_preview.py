"""Bounded read-only metadata for boards of exact recorded checkout tasks."""
from __future__ import annotations

import json
import math
import time
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from .agent_blackboard import scoped_board_id
from .agent_task_models import TaskScopeSnapshot, TaskStatus
from .sqlite_support import connect_sqlite

TASK_LIMIT = 5
SECTION_LIMIT = 3


def _identifier(value: object, limit: int) -> bool:
    return (isinstance(value, str) and 0 < len(value) <= limit and value.strip() == value
            and not any(ord(ch) < 32 or 127 <= ord(ch) <= 159 for ch in value))


def _recorded_task_candidates(con: Any, scope: TaskScopeSnapshot) -> tuple[list[dict[str, Any]], int, int, bool]:
    """Read recent exact recorded task identities inside an existing read transaction."""
    root = scope.root
    safe_checkpoint = "CASE WHEN json_valid(checkpoint) THEN checkpoint ELSE '{}' END"
    scope_path = "$.state_data._agent_task_scope"
    scope_json = f"json_extract({safe_checkpoint}, '{scope_path}')"
    tasks: list[dict[str, Any]] = []
    invalid_tasks = 0
    selected = con.execute(
        f"""SELECT CASE WHEN length(task_id) <= 200 THEN task_id END,
            CASE WHEN length(status) <= 64 THEN status END,
            CASE WHEN owner = 'canonical-git' THEN 'canonical-git' ELSE 'recorded' END,
            CASE WHEN length({scope_json}) <= 16384 THEN {scope_json} END,
            CASE WHEN typeof(updated_at) IN ('integer','real') THEN updated_at END
            FROM agent_tasks_projection
            WHERE json_type({safe_checkpoint}, '{scope_path}.version') = 'integer'
            AND json_extract({safe_checkpoint}, '{scope_path}.version') = 4
            AND json_extract({safe_checkpoint}, '{scope_path}.project_id') = ?
            AND (owner = 'canonical-git' OR json_extract({safe_checkpoint}, '{scope_path}.worktree_id') = ?)
            AND json_extract({safe_checkpoint}, '{scope_path}.repo_root') = ?
            ORDER BY updated_at DESC, task_id DESC LIMIT ?""",
        (scope.project_id, scope.worktree_id, root, TASK_LIMIT + 1),
    ).fetchall()
    seen = set()
    for task_id, status, owner, raw_scope, updated_at in selected[:TASK_LIMIT]:
        try:
            if (not _identifier(task_id, 200) or task_id in seen or not isinstance(owner, str)
                    or not isinstance(raw_scope, str) or len(raw_scope) > 16384):
                raise ValueError("Invalid task identity")
            recorded = json.loads(raw_scope)
            if (not isinstance(recorded, dict)
                    or set(recorded) != {"version", "project_id", "worktree_id", "repo_root", "snapshot_id"}
                    or type(recorded.get("version")) is not int or recorded["version"] != 4
                    or not isinstance(recorded["project_id"], str)
                    or not isinstance(recorded["worktree_id"], str)
                    or recorded["repo_root"] != root
                    or (recorded["snapshot_id"] is not None and not isinstance(recorded["snapshot_id"], str))):
                raise ValueError("Invalid task scope")
            task = SimpleNamespace(task_id=task_id, owner=owner, checkpoint=SimpleNamespace(
                state_data={"_agent_task_scope": recorded}))
            if not scope.matches(task, task_id, require_current_snapshot=False):
                raise ValueError("Foreign task scope")
            status = TaskStatus(status).value
            seen.add(task_id)
            if type(updated_at) not in (float, int) or not math.isfinite(updated_at) or updated_at <= 0:
                updated_at = None
        except (TypeError, ValueError, RecursionError):
            invalid_tasks += 1
            continue
        tasks.append({"task_id": task_id, "status": status, "updated_at": updated_at,
                      "recorded_scope": recorded})
    return tasks, min(len(selected), TASK_LIMIT), invalid_tasks, len(selected) > TASK_LIMIT


def preview_recorded_task_boards(task_store: Any, board_store: Any, scope: TaskScopeSnapshot) -> dict[str, Any]:
    """One bounded DB snapshot; no content, vector clocks, projection refresh, or global board listing."""
    if (task_store is None or board_store is None
            or not getattr(task_store, "_initialized", False)
            or not getattr(board_store, "_initialized", False)
            or task_store.state_store is not board_store.state_store
            or task_store.state_store.enabled is not True):
        raise ValueError("Board metadata store unavailable")
    path = Path(task_store.state_store.db_path).resolve(strict=True)
    if Path(board_store.db_path).resolve(strict=True) != path:
        raise ValueError("Board metadata store identity mismatch")
    root = scope.root
    tasks = []
    with closing(connect_sqlite(path, read_only=True, wal=False, timeout_seconds=0.25)) as con:
        deadline = time.monotonic() + 1.0
        con.set_progress_handler(lambda: int(time.monotonic() >= deadline), 1000)
        con.execute("BEGIN")
        candidates, checked_tasks, invalid_tasks, more_tasks = _recorded_task_candidates(con, scope)
        for task in candidates:
            task_id, status, updated_at = task["task_id"], task["status"], task["updated_at"]
            storage_id = scoped_board_id("task", root, task_id)
            sections = con.execute(
                """SELECT CASE WHEN length(section) <= 200 THEN section END,
                   CASE WHEN typeof(timestamp) IN ('integer','real') THEN timestamp END,
                   CASE WHEN typeof(version) = 'integer' THEN version END FROM agent_blackboard
                   WHERE board_id = ? ORDER BY section LIMIT ?""",
                (storage_id, SECTION_LIMIT + 1),
            ).fetchall()
            valid = []
            invalid_sections = 0
            for name, timestamp, version in sections[:SECTION_LIMIT]:
                if (not _identifier(name, 200) or type(version) is not int or version < 1
                        or type(timestamp) not in (int, float) or not math.isfinite(timestamp) or timestamp <= 0):
                    invalid_sections += 1
                    continue
                valid.append({"section": name, "timestamp": timestamp, "version": version})
            tasks.append({
                "task_id": task_id, "status": status, "updated_at": updated_at,
                "sections": valid, "checked_sections": min(len(sections), SECTION_LIMIT),
                "invalid_sections": invalid_sections, "more_sections": len(sections) > SECTION_LIMIT,
                "sections_complete": len(sections) <= SECTION_LIMIT and invalid_sections == 0,
            })
    if not scope.is_current():
        raise ValueError("Board metadata repository scope changed")
    return {
        "success": True, "scope": "recorded_checkout_board_metadata", "root": root,
        "task_limit": TASK_LIMIT, "section_limit": SECTION_LIMIT,
        "checked_tasks": checked_tasks, "invalid_tasks": invalid_tasks,
        "more_tasks": more_tasks, "complete": not more_tasks and invalid_tasks == 0
        and all(task["sections_complete"] for task in tasks),
        "tasks": tasks,
    }
