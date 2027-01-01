"""Interpret embedding results before publishing or retrying RAG work."""

from typing import Any

from .cache import _completed_cache_result


def shadow_outcome_unconfirmed(result: Any) -> bool:
    """Check owner completion before cancellation or HTTP projection drops evidence."""
    return (type(result) is not dict or type(result.get("success")) is not bool
            or any(result.get(key, False) is not False for key in
                   ("outcome_unknown", "cleanup_unconfirmed", "in_progress"))
            or result.get("terminal", True) is not True
            or result.get("cleanup_confirmed", True) is not True)


def unconfirmed_embedding_result(result: Any) -> dict[str, Any] | None:
    if (not isinstance(result, dict) or not result
            or any(result.get(key) for key in ("outcome_unknown", "cleanup_unconfirmed", "in_progress", "waiting", "_lah_partial_response"))
            or (any(result.get(key) for key in ("timed_out", "cancelled"))
                and not (result.get("operation_not_started") is True
                         or result.get("request_not_sent") is True
                         or result.get("_lah_backend_completed") is True))
            or result.get("state") in ("queued", "running")
            or (result.get("error_code") == "gpu_reserved" and result.get("retryable") is True
                and result.get("operation_not_started") is not True)):
        details = {}
        if isinstance(result, dict):
            for key in ("cancelled", "timed_out", "cleanup_unconfirmed"):
                if result.get(key) is True:
                    details[key] = True
            if type(result.get("job_id")) in (str, int):
                details["job_id"] = result["job_id"]
            if result.get("scheduler_state") in ("pending", "running", "completed", "failed", "cancelled"):
                details["scheduler_state"] = result["scheduler_state"]
        return {**details, "success": False, "error_code": "document_embedding_outcome_unknown",
                "outcome_unknown": True, "terminal": True, "retryable": False}
    if result.get("success") is True and not _completed_cache_result(result):
        return {"success": False, "error_code": "document_embedding_incomplete",
                "terminal": True, "retryable": False}
    return None
