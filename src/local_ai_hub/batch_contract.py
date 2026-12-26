"""Public per-item recovery fields shared by batch artifacts and MCP."""

from typing import Any


BATCH_RECOVERY_FIELDS = (
    "operation_not_started", "request_not_sent", "outcome_unknown", "cleanup_unconfirmed",
    "in_progress", "partial", "output_truncated", "timed_out", "cancelled", "preempted",
    "terminal", "retryable", "error_code", "status_code", "request_id", "job_id",
    "scheduler_job_id", "scheduler_state", "next_action", "retry_after_seconds",
)


def restore_batch_recovery_fields(original: Any, projected: Any) -> None:
    """Keep bounded recovery metadata on corresponding projected rows."""
    if not isinstance(original, list) or not isinstance(projected, list) or len(original) != len(projected):
        return
    for before, after in zip(original, projected):
        if not isinstance(before, dict) or not isinstance(after, dict):
            continue
        if any(before.get(key) != after.get(key) for key in ("id", "success")):
            continue
        for key in BATCH_RECOVERY_FIELDS:
            value = before.get(key)
            if key == "partial" and before.get("_lah_partial_response") is True:
                after[key] = True
            elif key in before and (type(value) in (bool, int, float) or (
                isinstance(value, str) and len(value) <= 256
                and not any(ord(c) < 0x20 or 0x7F <= ord(c) <= 0x9F for c in value)
            )):
                after[key] = value
