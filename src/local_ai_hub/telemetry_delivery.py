"""Classify completed HTTP work for optional delivery estimates."""

from typing import Any


from .delivery import HTTP_DELIVERY_ACTIONS


def async_admission_outcome(data: dict[str, Any]) -> str:
    if data.get("coalesced") is True and data.get("success") is True:
        return "coalesced"
    if data.get("idempotent_replay") is True:
        return "replayed"
    return "accepted" if data.get("success") is True else "rejected"


def http_delivery_stage(path: str, method: str, status: int, data: Any, *, journal_replay: bool = False) -> str:
    """Exclude queued, failed, and unclassified responses from latency samples."""
    if method.upper() != "POST" or path not in HTTP_DELIVERY_ACTIONS or not isinstance(data, dict):
        return ""
    if journal_replay:
        return "journal_replayed"
    delivery = data.get("delivery")
    if (status in {200, 202} and data.get("success") is True
            and isinstance(delivery, dict) and delivery.get("mode") == "async"):
        return "async_" + async_admission_outcome(data)
    if (status == 200 and data.get("success") is True
            and data.get("state") not in ("queued", "running", "pending")):
        return "sync_completed"
    return ""
