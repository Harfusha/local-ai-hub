"""Prepare and explicitly enqueue bounded batches of existing local captures."""
from __future__ import annotations

import hashlib
import json

from local_ai_hub.laya_decisions import DecisionCategory


def _eligible_query(task: str, *, count: bool = False):
    if task not in ("decision", "embedding", "preprocessing"):
        raise ValueError("unsupported teacher task")
    categories = tuple(item.value for item in DecisionCategory)
    placeholders = ",".join("?" for _ in categories)
    columns = "COUNT(*)" if count else "e.record_id, e.stage, e.updated_at"
    query = f"""
        SELECT {columns} FROM examples e
        WHERE e.stage IN ('raw', 'normalized')
          AND (EXISTS (SELECT 1 FROM json_each(e.task_types) WHERE value = ?)
               OR (? = 'decision' AND json_extract(e.sample_json, '$.role') IN ({placeholders})))
          AND CASE ?
                WHEN 'decision' THEN json_type(e.sample_json, '$.role') = 'text'
                                     AND json_type(e.sample_json, '$.allowed_options') = 'array'
                WHEN 'embedding' THEN json_type(e.sample_json, '$.input.query') = 'text'
                WHEN 'preprocessing' THEN json_type(e.sample_json, '$.input.source') = 'text'
              END
          AND NOT EXISTS (SELECT 1 FROM teacher_queue q WHERE q.record_id = e.record_id AND q.task = ?)
    """
    return query, (task, task, *categories, task, task)


def teacher_backlog_counts(store) -> dict[str, int]:
    """Count eligible unqueued captures without returning payloads or identifiers."""
    result = {}
    with store._connect() as db:
        for task in ("decision", "embedding", "preprocessing"):
            query, parameters = _eligible_query(task, count=True)
            result[task] = db.execute(query, parameters).fetchone()[0]
    return result


def plan_teacher_backfill(store, *, task: str, limit: int = 16, offset: int = 0,
                          strategy: str = "oldest") -> dict:
    if type(limit) is not int or not 1 <= limit <= 128 or type(offset) is not int or not 0 <= offset <= 1_000_000:
        raise ValueError("invalid teacher backfill bounds")
    if strategy not in ("oldest", "diverse"):
        raise ValueError("invalid teacher backfill strategy")
    query, parameters = _eligible_query(task)
    if strategy == "diverse":
        # Prefer independent groups, accounting for work already queued in each group.
        query = f"""
            WITH eligible AS ({query}),
            ranked AS (
                SELECT eligible.*, e.group_id, e.created_at,
                       ROW_NUMBER() OVER (PARTITION BY e.group_id ORDER BY e.created_at, e.record_id) AS position
                FROM eligible JOIN examples e USING (record_id)
            ),
            prior AS (
                SELECT e.group_id, COUNT(*) AS n FROM teacher_queue q
                JOIN examples e ON e.record_id = q.record_id WHERE q.task = ? GROUP BY e.group_id
            )
            SELECT ranked.record_id, ranked.stage, ranked.updated_at FROM ranked
            LEFT JOIN prior USING (group_id)
            ORDER BY COALESCE(prior.n, 0) + ranked.position, ranked.created_at, ranked.record_id
            LIMIT ? OFFSET ?
        """
        parameters = (*parameters, task)
    else:
        query += " ORDER BY e.created_at, e.record_id LIMIT ? OFFSET ?"
    with store._connect() as db:
        rows = db.execute(query, (*parameters, limit, offset)).fetchall()
    entries = [dict(row) for row in rows]
    plan = {"task": task, "limit": limit, "offset": offset, "entries": entries}
    if strategy != "oldest":
        plan["strategy"] = strategy
    # Bind confirmation to this store as well as the exact selected revisions.
    identity = {"database": str(store.path.resolve()), **plan}
    raw = json.dumps(identity, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    return {**plan, "plan_sha256": hashlib.sha256(raw).hexdigest(), "model_started": False}


def enqueue_teacher_backfill(store, *, task: str, limit: int = 16, offset: int = 0,
                             confirm_plan: str, capture_authorized: bool = False,
                             strategy: str = "oldest") -> dict:
    if capture_authorized is not True:
        raise PermissionError("explicit local capture authorization required")
    plan = plan_teacher_backfill(store, task=task, limit=limit, offset=offset, strategy=strategy)
    if not isinstance(confirm_plan, str) or confirm_plan != plan["plan_sha256"]:
        raise ValueError("teacher backfill plan changed or was not confirmed")
    queued, failed = [], []
    for entry in plan["entries"]:
        try:
            result = store.enqueue_teacher(entry["record_id"], task, capture_authorized=True,
                                           expected_updated_at=entry["updated_at"])
            queued.append(result["queue_id"])
        except (KeyError, ValueError, PermissionError):
            failed.append(entry["record_id"])
    return {"plan_sha256": plan["plan_sha256"], "queued_ids": queued, "failed_record_ids": failed,
            "model_started": False}
