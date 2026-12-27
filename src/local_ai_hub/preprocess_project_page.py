"""Bounded All projects preprocessing status pages."""
from __future__ import annotations

import time
from typing import Any

from .monotonic_deadline import current_deadline
from .registered_project_snapshot import MAX_REGISTRY_OFFSET, registered_project_roots


def preprocessing_projects_page(preprocessor: Any, *, offset: int, limit: int,
                                revision: str | None) -> tuple[int, dict[str, Any]]:
    from .preprocess_status import _derive_preprocess_status

    invalid = {"success": False, "error_code": "invalid_inventory_page", "terminal": True, "retryable": False}
    changed = {"success": False, "error_code": "inventory_changed", "terminal": True, "retryable": False}
    unavailable = {"success": False, "error_code": "inventory_unavailable", "terminal": False, "retryable": True}
    if (type(offset) is not int or not 0 <= offset <= MAX_REGISTRY_OFFSET
            or type(limit) is not int or not 1 <= limit <= 100
            or (revision is not None and (type(revision) is not str or len(revision) != 64
                or any(c not in "0123456789abcdef" for c in revision)))):
        return 400, invalid
    if offset and revision is None:
        return 400, {**invalid, "error_code": "inventory_revision_required"}
    parent = current_deadline()
    deadline = time.monotonic() + 3.0
    if parent is not None:
        deadline = min(deadline, parent.deadline)
    snapshot = registered_project_roots(preprocessor, deadline=deadline)
    if not snapshot.complete or snapshot.revision is None:
        return 503, unavailable
    if revision is not None and revision != snapshot.revision:
        return 409, changed
    if offset > len(snapshot.rows):
        return 400, invalid
    selected = tuple(row.root for row in snapshot.rows[offset:offset + limit])
    status = _derive_preprocess_status(preprocessor, selected_roots=selected)
    projects = {row["root"]: row for row in status["projects"]}
    after = registered_project_roots(preprocessor, deadline=deadline)
    if not after.complete:
        return 503, unavailable
    if after.revision != snapshot.revision or set(projects) != set(selected):
        return 409, changed
    end = offset + len(selected)
    status.pop("global_diagnostic", None)
    status["queue_summary"]["scope"] = "page"
    return 200, {**status, "scope": "all_projects", "summary_scope": "page",
                 "projects": [projects[root] for root in selected], "inventory_revision": snapshot.revision,
                 "revision_scope": "registered_roots", "registered_count": snapshot.registered_count,
                 "invalid_count": snapshot.invalid_count, "total_projects": len(snapshot.rows),
                 "offset": offset, "next_offset": end if end < len(snapshot.rows) else None}


def validate_preprocess_projects_page(status: Any, offset: int, limit: int, revision: str | None) -> dict[str, Any]:
    """Validate the server's bounded page without re-reading all projects."""
    if (type(offset) is not int or not 0 <= offset <= MAX_REGISTRY_OFFSET
            or type(limit) is not int or not 1 <= limit <= 100
            or (revision is not None and (type(revision) is not str or len(revision) != 64
                or any(c not in "0123456789abcdef" for c in revision)))):
        return {"success": False, "error_code": "invalid_inventory_page", "terminal": True, "retryable": False}
    if not isinstance(status, dict) or status.get("success") is not True:
        return status if isinstance(status, dict) else {"success": False, "error": "Invalid preprocessing status"}
    if status.get("outcome_unknown"):
        return {"success": False, "error_code": "inventory_outcome_unknown", "outcome_unknown": True}
    projects = status.get("projects")
    identity, total, next_offset = (status.get(k) for k in ("inventory_revision", "total_projects", "next_offset"))
    if (status.get("scope") != "all_projects" or type(status.get("offset")) is not int
            or status["offset"] != offset or "next_offset" not in status
            or (next_offset is not None and type(next_offset) is not int)
            or type(identity) is not str or len(identity) != 64
            or any(c not in "0123456789abcdef" for c in identity)
            or type(total) is not int or total < offset
            or not isinstance(projects, list) or len(projects) > limit
            or offset + len(projects) > total
            or next_offset != (offset + len(projects) if offset + len(projects) < total else None)
            or (next_offset is not None and not projects)):
        return {"success": False, "error_code": "invalid_inventory_page", "terminal": True, "retryable": False}
    if any(
        not isinstance(row, dict) or not isinstance(row.get("root"), str) or not row["root"] for row in projects
    ):
        return {"success": False, "error": "Invalid preprocessing inventory", "terminal": True, "retryable": False}
    if len({row["root"] for row in projects}) != len(projects):
        return {"success": False, "error": "Duplicate preprocessing roots", "terminal": True, "retryable": False}
    if offset and revision is None:
        return {"success": False, "error_code": "inventory_revision_required", "terminal": True, "retryable": False}
    if revision is not None and revision != identity:
        return {"success": False, "error_code": "inventory_changed", "terminal": True, "retryable": False}
    return status
