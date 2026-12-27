"""Bounded transfer of an already authorized, verified evidence receipt."""

from __future__ import annotations

from typing import Any

MAX_PAGE_CHARS = 50_000
MAX_SLICES = 16


def evidence_page_request(payload: dict[str, Any]) -> dict[str, Any] | None:
    """Validate a bounded HTTP request before opening or verifying evidence.

    An intentional unpaged get has no range fields and keeps its existing
    contract. A bounded request is either one explicit range or a slice list.
    """
    if not ({"offset", "max_chars", "slices"} & payload.keys()):
        return None
    if set(payload) - {"evidence_id", "verify", "offset", "max_chars", "slices"}:
        raise ValueError("evidence page request contains unsupported fields")
    if not isinstance(payload.get("evidence_id"), str) or not payload["evidence_id"]:
        raise ValueError("evidence_id must be a non-empty string")
    if "verify" in payload and type(payload["verify"]) is not bool:
        raise ValueError("verify must be a boolean")
    if "slices" in payload:
        if "offset" in payload or "max_chars" in payload:
            raise ValueError("slices cannot be combined with offset or max_chars")
        ranges = payload["slices"]
        if not isinstance(ranges, list) or not 1 <= len(ranges) <= MAX_SLICES:
            raise ValueError("slices must contain 1 to 16 ranges")
    else:
        if "offset" not in payload or "max_chars" not in payload:
            raise ValueError("evidence page requires both offset and max_chars")
        ranges = [{"offset": payload["offset"], "max_chars": payload["max_chars"]}]
    total = 0
    for part in ranges:
        if not isinstance(part, dict) or set(part) != {"offset", "max_chars"}:
            raise ValueError("each slice must contain only offset and max_chars")
        offset, limit = part["offset"], part["max_chars"]
        if type(offset) is not int or offset < 0:
            raise ValueError("offset must be a non-negative integer")
        if type(limit) is not int or not 1 <= limit <= MAX_PAGE_CHARS:
            raise ValueError("max_chars must be between 1 and 50000")
        total += limit
        if total > MAX_PAGE_CHARS:
            raise ValueError("combined slice max_chars cannot exceed 50000")
    return {"slices": ranges} if "slices" in payload else ranges[0]


def project_evidence_page(result: dict[str, Any], request: dict[str, Any]) -> dict[str, Any]:
    """Project the exact existing receipt; offsets are Unicode characters."""
    if result.get("success") is not True:
        return result
    text = result.get("text")
    if not isinstance(text, str):
        return {"success": False, "status_code": 502, "terminal": True, "retryable": False,
                "error": "Evidence text unavailable"}
    total = len(text)
    ranges = request["slices"] if "slices" in request else [request]
    if any(part["offset"] > total for part in ranges):
        return {"success": False, "status_code": 400, "terminal": True, "retryable": False,
                "error": "offset exceeds evidence length"}
    metadata = {key: value for key, value in result.items() if key != "text"}
    if "slices" in request:
        return {**metadata, "total_chars": total, "truncated": False,
                "slices": [{"offset": part["offset"],
                            "text": text[part["offset"]:part["offset"] + part["max_chars"]]}
                           for part in ranges]}
    offset, limit = request["offset"], request["max_chars"]
    end = min(total, offset + limit)
    next_offset = end if end < total else None
    return {**metadata, "text": text[offset:end], "offset": offset, "total_chars": total,
            "next_offset": next_offset, "truncated": offset != 0 or next_offset is not None}


def matches_verified_evidence_page(result: dict[str, Any], evidence_id: str,
                                   request: dict[str, Any]) -> bool:
    """Require the requested bounded page, not an old or malformed full reply."""
    total = result.get("total_chars")
    if (result.get("success") is not True or result.get("evidence_id") != evidence_id
            or "artifact_id" in result or type(total) is not int or total < 0
            or type(result.get("stale")) is not bool
            or type(result.get("source_verified")) is not bool
            or result["source_verified"] == result["stale"]):
        return False

    def matches(part: Any, requested: dict[str, Any]) -> bool:
        offset = requested["offset"]
        return (isinstance(part, dict) and type(part.get("offset")) is int
                and part["offset"] == offset and offset <= total
                and isinstance(part.get("text"), str)
                and len(part["text"]) == min(total - offset, requested["max_chars"]))

    if "slices" in request:
        rows = result.get("slices")
        return ("text" not in result and isinstance(rows, list) and len(rows) == len(request["slices"])
                and result.get("truncated") is False
                and all(matches(row, part) for row, part in zip(rows, request["slices"])))
    if "slices" in result or not matches(result, request) or "next_offset" not in result:
        return False
    end = request["offset"] + len(result["text"])
    next_offset = result["next_offset"]
    return ((next_offset is None if end == total else type(next_offset) is int and next_offset == end)
            and result.get("truncated") is (request["offset"] != 0 or end < total))
