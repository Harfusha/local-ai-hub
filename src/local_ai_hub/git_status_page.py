"""Opt-in MCP pages over Git status names and categories, never file contents."""
from __future__ import annotations

import hashlib
import json
import re
from typing import Any

_PAGE_SIZE = 50
_MAX_OFFSET = 100_000
_CATEGORIES = (("modified", "modified"), ("staged", "staged"),
               ("untracked", "untracked"), ("conflicts", "conflict"))
PAGE_FIELDS = ("success", "status_complete", "is_git", "branch", "root", "file_offset",
               "inventory_revision", "total_entries", "entries", "request_id")


def paging_error(offset: Any, revision: Any) -> str | None:
    if offset is None and revision is None:
        return None
    if type(offset) is not int or not 0 <= offset <= _MAX_OFFSET:
        return "git_status pages require file_offset between 0 and 100000"
    if (offset or revision is not None) and (
            type(revision) is not str or not re.fullmatch(r"[a-f0-9]{64}", revision)):
        return "Continuing git_status requires expected_revision from the first page"
    return None


def invalid_page() -> dict[str, Any]:
    return {"success": False, "status_code": 502, "status_complete": False,
            "error_code": "git_status_incomplete", "error": "Git status inventory is incomplete",
            "terminal": True, "retryable": False}


def _name(value: Any) -> bool:
    return type(value) is str and bool(value) and "\0" not in value


def _rename(row: Any) -> bool:
    return (type(row) is dict and set(row) == {"kind", "from", "to"}
            and row["kind"] in ("rename", "copy") and _name(row["from"]) and _name(row["to"]))


def page_prefix(value: dict[str, Any], count: int) -> dict[str, Any]:
    """Only advance past complete rows that fit both MCP response channels."""
    end = value["file_offset"] + count
    more = end < value["total_entries"]
    result = {key: value[key] for key in PAGE_FIELDS if key in value}
    result.update(entries=value["entries"][:count], returned_count=count, has_more=more,
                  next_offset=end if more and end <= _MAX_OFFSET else None,
                  truncated=count < len(value["entries"]))
    if more and end > _MAX_OFFSET:
        result["continuation_reason"] = "page_window_limit"
    return result


def status_page(status: dict[str, Any], scope: str, offset: int, revision: str | None) -> dict[str, Any]:
    if status.get("is_git") is False:
        return {"success": False, "is_git": False, "status_code": 409, "terminal": True,
                "retryable": False, "error": "Git status pages require a Git working tree"}
    if (status.get("success") is not True or status.get("is_git") is not True
            or status.get("status_complete") is not True or status.get("truncated", False) is not False
            or not _name(status.get("root")) or not _name(status.get("branch"))):
        return invalid_page()
    entries: list[dict[str, str]] = []
    for field, kind in _CATEGORIES:
        paths = status.get(field)
        count = status.get(kind + "_count")
        if (type(paths) is not list or type(count) is not int or count != len(paths)
                or not all(_name(path) for path in paths)):
            return invalid_page()
        entries.extend({"kind": kind, "path": path} for path in paths)
    renames = status.get("renames")
    if type(renames) is not list or not all(_rename(row) for row in renames):
        return invalid_page()
    rename_count = status.get("rename_count", len(renames))
    if type(rename_count) is not int or rename_count != len(renames):
        return invalid_page()
    entries.extend(renames)
    identity = [status["root"], scope, status["branch"], entries]
    observed = hashlib.sha256(json.dumps(identity, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    if revision is not None and observed != revision:
        return {"success": False, "status_code": 409, "terminal": True, "retryable": False,
                "error_code": "git_status_inventory_changed",
                "error": "Git status inventory changed. Restart at file_offset=0 without expected_revision."}
    if offset > len(entries):
        return {"success": False, "status_code": 400, "terminal": True, "retryable": False,
                "error": "file_offset exceeds the Git status inventory"}
    page = {key: status[key] for key in ("root", "branch", "success", "is_git", "status_complete")}
    if _name(status.get("request_id")):
        page["request_id"] = status["request_id"]
    page.update(inventory_revision=observed, file_offset=offset, total_entries=len(entries),
                entries=entries[offset:offset + _PAGE_SIZE])
    return page_prefix(page, len(page["entries"]))


def valid_page(page: dict[str, Any]) -> bool:
    offset, total, entries = page.get("file_offset"), page.get("total_entries"), page.get("entries")
    if (type(offset) is not int or type(total) is not int or not 0 <= offset <= total
            or paging_error(offset, page.get("inventory_revision")) or not page.get("inventory_revision")
            or page.get("is_git") is not True or page.get("status_complete") is not True
            or not _name(page.get("root")) or not _name(page.get("branch"))
            or type(entries) is not list or len(entries) != min(_PAGE_SIZE, total - offset)):
        return False
    return all(_rename(row) or (
        type(row) is dict and set(row) == {"kind", "path"} and _name(row["path"])
        and row["kind"] in ("modified", "staged", "untracked", "conflict")
    ) for row in entries)
