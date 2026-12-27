"""Bounded metadata of individually scope-proven retained task events."""
from __future__ import annotations

import json
import math
import time
from contextlib import closing
from pathlib import Path
from typing import Any

from .agent_task_models import TaskScopeSnapshot
from .registered_task_board_preview import TASK_LIMIT, _identifier, _recorded_task_candidates
from .sqlite_support import connect_sqlite

EVENT_SCAN_LIMIT = 10
EVENT_LIMIT = 3


def _same_event_scope(raw: object, recorded: dict[str, Any], scope: TaskScopeSnapshot) -> bool:
    if not isinstance(raw, str) or len(raw) > 16384:
        return False
    try:
        value = json.loads(raw)
    except (ValueError, RecursionError):
        return False
    return (isinstance(value, dict)
            and set(value) == {"version", "project_id", "worktree_id", "repo_root", "snapshot_id"}
            and type(value.get("version")) is int and value["version"] == 4
            and value["repo_root"] == recorded["repo_root"] == scope.root
            and value["project_id"] == recorded["project_id"] == scope.project_id
            and value["worktree_id"] == recorded["worktree_id"] == scope.worktree_id
            and (value["snapshot_id"] is None or isinstance(value["snapshot_id"], str)))


def preview_recorded_task_events(task_store: Any, state_store: Any, scope: TaskScopeSnapshot) -> dict[str, Any]:
    """Only recently retained event rows with their own exact scope evidence; never infer stream ownership."""
    if (task_store is None or state_store is None or not getattr(task_store, "_initialized", False)
            or not getattr(state_store, "_initialized", False) or state_store.enabled is not True
            or task_store.state_store is not state_store):
        raise ValueError("Event metadata store unavailable")
    path = Path(state_store.db_path).resolve(strict=True)
    tasks = []
    safe_payload = "CASE WHEN json_valid(payload) THEN payload ELSE '{}' END"
    row_scope = (f"CASE WHEN kind = 'task.created' THEN json_extract({safe_payload}, '$.checkpoint.state_data._agent_task_scope') "
                 f"ELSE json_extract({safe_payload}, '$.state_data._agent_task_scope') END")
    with closing(connect_sqlite(path, read_only=True, wal=False, timeout_seconds=0.25)) as con:
        deadline = time.monotonic() + 1.0
        con.set_progress_handler(lambda: int(time.monotonic() >= deadline), 1000)
        con.execute("BEGIN")
        candidates, checked_tasks, invalid_tasks, more_tasks = _recorded_task_candidates(con, scope)
        for task in candidates:
            task_id = task["task_id"]
            chosen = []
            if _identifier(task_id, 195):
                # The last N recorded rows may include unscoped events. The
                # CTE bounds inspection before filtering by scope-bearing kind.
                # Never return the count, kind, cursor or sequence of unproven rows.
                rows = con.execute(
                    f"""WITH recent AS (
                        SELECT seq,kind,created_at,CASE WHEN kind IN ('task.created','task.checkpointed')
                            THEN payload END AS payload
                        FROM agent_events WHERE stream_id = ? ORDER BY seq DESC LIMIT ?
                    )
                    SELECT seq,kind,created_at,
                        CASE WHEN length({row_scope}) <= 16384 THEN {row_scope} END,
                        CASE WHEN kind = 'task.created' AND length(json_extract({safe_payload}, '$.task_id')) <= 195
                            THEN json_extract({safe_payload}, '$.task_id') END
                    FROM recent WHERE kind IN ('task.created','task.checkpointed') ORDER BY seq DESC""",
                    (f"task:{task_id}", EVENT_SCAN_LIMIT),
                ).fetchall()
                for seq, kind, created_at, raw_scope, created_task_id in rows:
                    if (type(seq) is not int or seq <= 0 or kind not in {"task.created", "task.checkpointed"}
                            or type(created_at) not in (int, float) or not math.isfinite(created_at) or created_at <= 0
                            or (kind == "task.created" and created_task_id != task_id)
                            or not _same_event_scope(raw_scope, task["recorded_scope"], scope)):
                        continue
                    chosen.append({"sequence": seq, "kind": kind, "created_at": created_at})
            tasks.append({
                "task_id": task_id, "status": task["status"], "updated_at": task["updated_at"],
                "events": chosen[:EVENT_LIMIT], "more_proven_in_sample": len(chosen) > EVENT_LIMIT,
            })
    if not scope.is_current():
        raise ValueError("Event metadata repository scope changed")
    return {
        "success": True, "scope": "recorded_checkout_event_metadata", "root": scope.root,
        "task_limit": TASK_LIMIT, "event_scan_limit": EVENT_SCAN_LIMIT, "event_limit": EVENT_LIMIT,
        "checked_tasks": checked_tasks, "invalid_tasks": invalid_tasks, "more_tasks": more_tasks,
        "task_sample_complete": not more_tasks and invalid_tasks == 0, "tasks": tasks,
    }
