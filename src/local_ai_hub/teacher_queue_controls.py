"""Revision-fenced operator controls for the local teacher queue."""
from __future__ import annotations

import json
import re
import time


def control_teacher_queue(store, *, queue_id: str, operation: str,
                          expected_revision: int, confirm: str) -> dict:
    """Change one idle job. Never interrupt a running worker or schedule inference."""
    if (type(queue_id) is not str or re.fullmatch(r"[0-9a-f]{32}", queue_id) is None
            or type(expected_revision) is not int or expected_revision < 0
            or operation not in ("pause", "resume", "cancel", "requeue")
            or confirm != operation):
        raise ValueError("valid queue identity, revision and matching confirmation required")
    if operation == "cancel":
        revision = store.cancel_teacher_job(queue_id, expected_revision=expected_revision)
        status = "cancelled"
    elif operation == "requeue":
        revision = store.requeue_teacher_job(queue_id, expected_revision=expected_revision)
        status = "queued"
    else:
        before, status = ("queued", "paused") if operation == "pause" else ("paused", "queued")
        now = time.time()
        # Match the store's writer transaction and event log. A racing claim
        # changes the revision, so an operator cannot suspend an active lease.
        with store._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT status, revision FROM teacher_queue WHERE queue_id=?", (queue_id,)).fetchone()
            if row is None:
                raise KeyError(queue_id)
            if row["revision"] != expected_revision or row["status"] != before:
                raise ValueError("teacher queue state changed or is not idle; reload before retrying")
            revision = expected_revision + 1
            db.execute("UPDATE teacher_queue SET status=?, revision=?, worker_id=NULL, lease_expires=NULL, updated_at=? WHERE queue_id=?",
                       (status, revision, now, queue_id))
            event = json.dumps({"status": status, "event": "operator_" + operation}, sort_keys=True)
            db.execute("INSERT INTO teacher_queue_events(queue_id, revision, event_json, created_at) VALUES (?, ?, ?, ?)",
                       (queue_id, revision, event, now))
    return {"success": True, "queue_id": queue_id, "status": status, "revision": revision}
