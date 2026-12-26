"""Bounded All projects preprocessing status pages."""
from __future__ import annotations

import time
from typing import Any

from .monotonic_deadline import current_deadline
from .preprocess_status import _derive_preprocess_status
from .registered_project_snapshot import MAX_REGISTRY_OFFSET, registered_project_roots


def preprocessing_projects_page(preprocessor: Any, *, offset: int, limit: int,
                                revision: str | None) -> tuple[int, dict[str, Any]]:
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
