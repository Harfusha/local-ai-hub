"""Exact structural-search page receipt shared by HTTP and MCP."""

from __future__ import annotations

from typing import Any


# The structural scanner's returned matches and two-part cursor are one
# receipt. A compact result cannot advance that cursor over omitted rows.
STRUCTURAL_PAGE_FIELDS = (
    "success", "root", "pattern", "count", "matches", "files_scanned",
    "truncated", "complete", "has_more", "file_offset", "match_offset",
    "next_offset", "next_match_offset", "pagination", "inventory_revision",
    "revision_scope", "file_limit", "unscanned_file_count", "truncation_reasons",
    "read_errors", "parse_errors",
)


def is_structural_page(value: Any, tool: str, action: Any) -> bool:
    return (tool == "local_ai_repo" and action == "structural_search"
            and isinstance(value, dict) and value.get("success") is True)


def valid_structural_page(value: dict[str, Any]) -> bool:
    if any(key not in value for key in STRUCTURAL_PAGE_FIELDS):
        return False
    rows = value["matches"]
    if (not isinstance(rows, list) or type(value["count"]) is not int
            or not 0 <= value["count"] == len(rows) <= 1000):
        return False
    if any(not isinstance(row, dict) or type(row.get("line")) is not int or row["line"] < 1
           or not isinstance(row.get("file"), str) or not row["file"]
           or any(not isinstance(row.get(key), str) for key in ("structure", "description", "snippet"))
           for row in rows):
        return False
    if any(type(value[key]) is not bool for key in ("truncated", "complete", "has_more")):
        return False
    if any(type(value[key]) is not int or value[key] < 0 for key in (
            "files_scanned", "file_offset", "match_offset", "file_limit", "read_errors", "parse_errors")):
        return False
    if any(value[key] is not None and (type(value[key]) is not int or value[key] < 0)
           for key in ("next_offset", "next_match_offset", "unscanned_file_count")):
        return False
    revision = value["inventory_revision"]
    if revision is not None and (not isinstance(revision, str) or len(revision) != 64
                                 or any(c not in "0123456789abcdef" for c in revision)):
        return False
    return (all(isinstance(value[key], str) for key in ("root", "pattern", "pagination", "revision_scope"))
            and isinstance(value["truncation_reasons"], list)
            and all(isinstance(reason, str) for reason in value["truncation_reasons"]))


def invalid_structural_page() -> dict[str, Any]:
    return {"success": False, "status_code": 502, "terminal": True, "retryable": False,
            "error": "Structural search server returned an invalid page receipt. Update or repair Hub runtime."}
