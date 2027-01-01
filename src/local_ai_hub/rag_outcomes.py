"""Interpret embedding results before publishing or retrying RAG work."""

from typing import Any

from .cache import _completed_cache_result


def shadow_refusal_not_sent(result: dict[str, Any]) -> bool:
    """Recognize only typed refusals from the route gate, service or candidate owner."""
    code = result.get("error_code")
    if (type(code) is not str or result.get("success") is not False
            or result.get("operation_not_started") is not True or result.get("request_not_sent") is not True):
        return False

    # Busy means that the incumbent kept the route. No callback ran and
    # there is no outstanding cleanup, even though a later request can retry.
    busy = code == "embedding_route_busy"
    terminal = not busy
    if result.get("retryable") is not busy or result.get("terminal") is not terminal:
        return False
    base = {"success", "error_code", "operation_not_started", "request_not_sent", "retryable", "terminal"}
    if code in {"embedding_route_busy", "embedding_routes_closed", "embedding_route_unowned"}:
        return result.keys() == base

    if (not code.startswith("nomic_") or result.get("candidate_only") is not True
            or result.get("production_authorized") is not False):
        return False
    # Do not let an artifact, dispatch evidence or a future unknown field
    # turn a potentially started request into a safe-to-repeat refusal.
    extra = result.keys() - base - {"candidate_only", "production_authorized"}
    return (not extra
            or (extra == {"cleanup_confirmed"} and result["cleanup_confirmed"] is True)
            or (extra == {"qualified", "activation_allowed"}
                and result["qualified"] is False and result["activation_allowed"] is False))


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
