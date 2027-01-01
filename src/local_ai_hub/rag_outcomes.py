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
            or type(result.get("staging_retained", False)) is not bool
            or (result.get("staging_retained") is True and result.get("stale_candidate_retained") is True)
            or (result["success"] and any(result.get(key, False) is not False for key in (
                "operation_not_started", "request_not_sent", "cancelled", "timed_out",
                "partial", "degraded", "fallback", "stale_candidate_retained", "staging_retained")))
            or any(result.get(key, False) is not False for key in
                   ("outcome_unknown", "cleanup_unconfirmed", "source_cleanup_unconfirmed", "in_progress"))
            or result.get("terminal", True) is not True
            or result.get("cleanup_confirmed", True) is not True)


def retained_candidate_reference(result: dict[str, Any] | None) -> dict[str, Any]:
    if (result is not None and result.get("success") is True
            and result.get("candidate_only") is True
            and result.get("production_authorized") is False
            and result.get("activation_allowed") is False
            and result.get("full_coverage_verified") is False
            and result.get("owner_receipt_verified") is True
            and type(result.get("index_path")) is str
            and type(result.get("artifact_binding")) is dict):
        return {"stale_candidate_retained": True, "index_path": result["index_path"],
                "artifact_binding": result["artifact_binding"]}
    return {}


def cancelled_after_dispatch(result: dict[str, Any] | None = None) -> dict[str, Any]:
    return {"success": False, "error_code": "nomic_shadow_cancelled", "cancelled": True,
            "candidate_only": True, "production_authorized": False, "qualified": False,
            "activation_allowed": False, "terminal": True, "retryable": False,
            **({"staging_retained": True} if result and result.get("success") is False
               and result.get("staging_retained") is True else {}),
            **retained_candidate_reference(result)}


def released_shadow_result(result: dict[str, Any], *, stopped: bool) -> dict[str, Any]:
    """A released parent lease cannot establish the callback's outcome."""
    if shadow_outcome_unconfirmed(result):
        return {"success": False, "error_code": "nomic_shadow_cleanup_unconfirmed",
                "candidate_only": True, "production_authorized": False, "activation_allowed": False,
                "outcome_unknown": True, "cleanup_unconfirmed": True, "terminal": False, "retryable": False}
    if stopped:
        result = cancelled_after_dispatch(result)
    else:
        result = dict(result)
        result.pop("embeddings", None)
        result.pop("operation_not_started", None)
        result.pop("request_not_sent", None)
        if result.get("staging_retained") is True:
            # An unbound staging file is not a verified stale candidate.
            result.pop("index_path", None)
            result.pop("artifact_binding", None)
    result["cleanup_confirmed"] = True
    return result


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
