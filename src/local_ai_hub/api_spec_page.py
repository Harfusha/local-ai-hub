"""Bounded pages of one retained static API-route extraction (no source reread)."""
from __future__ import annotations

import copy
from typing import Any

from .search_pagination import MAX_PAGE_SIZE, MAX_PAGE_WINDOW, pagination_bounds_error

API_SPEC_PAGE_DEFAULT = 50
API_SPEC_SNAPSHOT_CONTRACT = 1
API_SPEC_REVISION_SCOPE = "retained static route extraction; not live source verification"
API_SPEC_PAGE_FIELDS = (
    "success", "root", "framework", "openapi", "info", "total_endpoints", "endpoints",
    "offset", "limit", "returned_count", "has_more", "next_offset", "inventory_revision",
    "revision_scope", "coverage_complete", "coverage", "snapshot_retained", "continuation_available", "continuation_reason",
    "paths_omitted", "truncated",
)


def valid_revision(value: Any) -> bool:
    return (isinstance(value, str) and len(value) == 64
            and all(char in "0123456789abcdef" for char in value))


def api_spec_paging_error(limit: Any, offset: Any, expected_revision: Any) -> str | None:
    if limit is None:
        if type(offset) is int and offset == 0 and expected_revision is None:
            return None  # Explicitly unpaged direct HTTP/SDK document.
        return "API specification continuation requires an explicit limit"
    error = pagination_bounds_error(limit, offset)
    if error:
        return error
    if expected_revision is not None and not valid_revision(expected_revision):
        return "expected_revision must be a lowercase 64-character snapshot SHA-256 digest"
    if offset and expected_revision is None:
        return "nonzero API specification offset requires expected_revision from the returned inventory_revision"
    return None


def is_api_spec_page(value: Any, tool: str, action: Any) -> bool:
    return (tool == "local_ai_repo" and action == "api_spec"
            and isinstance(value, dict) and value.get("success") is True)


def _valid_rows(rows: Any) -> bool:
    return isinstance(rows, list) and all(
        isinstance(row, dict) and set(row) <= {"method", "path", "handler", "summary", "description", "file", "line"}
        and all(isinstance(row.get(key), str) and row[key] for key in ("method", "path", "file"))
        and type(row.get("line")) is int and row["line"] >= 1
        and all(key not in row or isinstance(row[key], str) for key in ("handler", "summary", "description"))
        for row in rows
    )


def _valid_coverage(value: dict[str, Any]) -> bool:
    coverage = value.get("coverage")
    if (not isinstance(coverage, dict) or set(coverage) != {
            "scope", "complete", "files_read", "skipped_files", "skipped_directories", "incomplete_reasons"}
            or coverage.get("scope") not in {"authoritative_registry", "supported_static_route_sources"}
            or type(value.get("coverage_complete")) is not bool
            or coverage.get("complete") is not value["coverage_complete"]
            or any(type(coverage.get(key)) is not int or coverage[key] < 0
                   for key in ("files_read", "skipped_files", "skipped_directories"))):
        return False
    reasons = coverage.get("incomplete_reasons")
    return (isinstance(reasons, list) and len(reasons) <= 16
            and all(isinstance(reason, str) and reason in {
                "source_outside_scope", "repository_identity_changed", "linked_source_skipped",
                "non_directory_source_component", "non_regular_source_skipped", "source_identity_unavailable",
                "source_byte_limit", "source_identity_changed", "binary_source_skipped", "source_unavailable",
                "static_spec_missing_or_invalid_paths", "source_parse_error", "directory_unavailable",
                "linked_or_non_directory_skipped",
            } for reason in reasons)
            and coverage["complete"] is (not reasons))


def valid_api_spec_snapshot(value: Any, root: str, framework: str | None) -> bool:
    return (isinstance(value, dict) and value.get("success") is True
            and value.get("root") == root and value.get("framework") == framework
            and valid_revision(value.get("inventory_revision"))
            and value.get("revision_scope") == API_SPEC_REVISION_SCOPE
            and type(value.get("total_endpoints")) is int
            and isinstance(value.get("endpoints"), list)
            and value["total_endpoints"] == len(value["endpoints"])
            and _valid_coverage(value)
            and isinstance(value.get("paths"), dict) and isinstance(value.get("info"), dict)
            and isinstance(value.get("openapi"), str))


def _cursor_fields(page: dict[str, Any], count: int) -> None:
    end = page["offset"] + count
    more = end < page["total_endpoints"]
    page["returned_count"] = count
    page["has_more"] = more
    page["continuation_available"] = more and page["snapshot_retained"] and end < MAX_PAGE_WINDOW
    if page["continuation_available"]:
        page["next_offset"] = end
        page["continuation_reason"] = None
    elif more:
        page["next_offset"] = None
        page["continuation_reason"] = ("page_window_limit" if end >= MAX_PAGE_WINDOW
                                       else "snapshot_not_retained")
    else:
        page["next_offset"] = None
        page["continuation_reason"] = None
    page["truncated"] = more or page["offset"] > 0


def api_spec_snapshot_page(snapshot: dict[str, Any], *, limit: int, offset: int,
                           retained: bool) -> dict[str, Any]:
    rows = copy.deepcopy(snapshot["endpoints"][offset:offset + limit])
    page = {key: copy.deepcopy(snapshot[key]) for key in (
        "success", "root", "framework", "openapi", "info", "total_endpoints", "inventory_revision",
        "revision_scope", "coverage_complete", "coverage",
    )}
    page.update(endpoints=rows, offset=offset, limit=limit, snapshot_retained=retained)
    _cursor_fields(page, len(rows))
    page["paths_omitted"] = offset != 0 or len(rows) != snapshot["total_endpoints"]
    if not page["paths_omitted"]:
        page["paths"] = copy.deepcopy(snapshot["paths"])
    return page


def valid_api_spec_page(value: Any) -> bool:
    if not isinstance(value, dict) or any(key not in value for key in API_SPEC_PAGE_FIELDS):
        return False
    rows = value["endpoints"]
    if (value["success"] is not True or not _valid_rows(rows)
            or type(value["returned_count"]) is not int or len(rows) != value["returned_count"]
            or type(value["total_endpoints"]) is not int or value["total_endpoints"] < 0
            or pagination_bounds_error(value["limit"], value["offset"]) is not None
            or len(rows) > value["limit"] or len(rows) > max(0, value["total_endpoints"] - value["offset"])
            or not valid_revision(value["inventory_revision"]) or value["revision_scope"] != API_SPEC_REVISION_SCOPE
            or not isinstance(value["root"], str) or not value["root"]
            or value["framework"] is not None and not isinstance(value["framework"], str)
            or not isinstance(value["openapi"], str) or not isinstance(value["info"], dict)
            or not _valid_coverage(value)
            or any(type(value[key]) is not bool for key in ("has_more", "snapshot_retained", "continuation_available", "paths_omitted", "truncated"))
            or (value["next_offset"] is not None and type(value["next_offset"]) is not int)
            or (value["offset"] < value["total_endpoints"] and not rows)):
        return False
    if value["paths_omitted"] is False and (not isinstance(value.get("paths"), dict)
            or value["offset"] != 0 or len(rows) != value["total_endpoints"]):
        return False
    if value["paths_omitted"] is True and "paths" in value:
        return False
    expected = dict(value)
    _cursor_fields(expected, len(rows))
    return (all(value[key] == expected[key] for key in ("has_more", "next_offset", "continuation_available", "continuation_reason"))
            and (not expected["truncated"] or value["truncated"]))


def api_spec_page_prefix(value: dict[str, Any], count: int, *, omit_paths: bool) -> dict[str, Any]:
    if not 0 <= count <= len(value["endpoints"]) or value["endpoints"] and not count:
        raise ValueError("API specification page prefix must make progress")
    page = {key: value[key] for key in API_SPEC_PAGE_FIELDS}
    page["endpoints"] = value["endpoints"][:count]
    _cursor_fields(page, count)
    page["truncated"] = page["truncated"] or value["truncated"] or count < len(value["endpoints"])
    page["paths_omitted"] = value["paths_omitted"] or omit_paths or count < len(value["endpoints"])
    if not page["paths_omitted"]:
        page["paths"] = value["paths"]
    if isinstance(value.get("request_id"), str):
        page["request_id"] = value["request_id"]
    return page


def invalid_api_spec_page() -> dict[str, Any]:
    return {"success": False, "status_code": 502, "terminal": True, "retryable": False,
            "error": "API specification server returned an invalid snapshot page; update or repair Hub runtime"}
