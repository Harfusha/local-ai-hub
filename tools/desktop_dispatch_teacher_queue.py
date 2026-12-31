"""Bounded desktop adapter for teacher queue inventory and idle controls."""
from __future__ import annotations

import re
from typing import Any


def dispatch_teacher_queue(control: Any, args: dict[str, Any]) -> dict[str, Any]:
    from tools.desktop_dispatch_models import _result_post

    if args.get("confirmed") is not True:
        raise ValueError("Explicit confirmation required.")
    action = args.get("queue_action")
    if action == "list":
        if set(args) - {"action", "confirmed", "queue_action", "status", "offset"}:
            raise ValueError("Invalid teacher queue inventory fields.")
        status, offset = args.get("status"), args.get("offset", 0)
        if status not in (None, "queued", "running", "paused", "verified", "abstained", "cancelled") or type(offset) is not int or not 0 <= offset <= 1000000:
            raise ValueError("Invalid teacher queue inventory bounds.")
        payload = {"action": "list", "limit": 25, "offset": offset}
        if status is not None:
            payload["status"] = status
    elif action == "control":
        if set(args) != {"action", "confirmed", "queue_action", "queue_id", "operation", "expected_revision", "confirm"}:
            raise ValueError("Exact teacher queue control fields required.")
        queue_id, operation, revision = args["queue_id"], args["operation"], args["expected_revision"]
        if (type(queue_id) is not str or re.fullmatch(r"[0-9a-f]{32}", queue_id) is None
                or operation not in ("pause", "resume", "cancel", "requeue")
                or type(revision) is not int or revision < 0 or args["confirm"] != operation):
            raise ValueError("Invalid teacher queue control identity or confirmation.")
        payload = {"action": "control", "queue_id": queue_id, "operation": operation,
                   "expected_revision": revision, "confirm": operation}
    else:
        raise ValueError("Unsupported teacher queue action.")
    # This helper preserves unknown mutation outcomes and never replays requests.
    return _result_post(control, "/api/model-training/teacher/queue", payload, timeout=30.0)
