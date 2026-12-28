"""Bounded All projects preprocessing status pages."""
from __future__ import annotations

import hashlib
import json
import logging
import os
import sqlite3
import threading
import time
from typing import Any

from .monotonic_deadline import current_deadline
from .registered_project_snapshot import MAX_REGISTRY_OFFSET, RegisteredProjectSnapshot, registered_project_roots
from .repository_scope import (RepositoryScopeError, authorized_missing_registration,
                               authorized_repository_root, repository_authorization_scope)


MAX_STATUS_PAGE_SIZE = 8

_LOG = logging.getLogger(__name__)
_FAILURE_LOCK = threading.Lock()
_LAST_FAILURE: dict[str, float] = {}


def _inventory_unavailable(stage: str, error: BaseException | None = None) -> dict[str, Any]:
    # Log only the stage and exception class, with no project paths or data.
    now = time.monotonic()
    with _FAILURE_LOCK:
        if now - _LAST_FAILURE.get(stage, float("-inf")) >= 30:
            _LAST_FAILURE[stage] = now
            detail = (getattr(error, "sqlite_errorname", None) or type(error).__name__) if error is not None else "incomplete"
            _LOG.warning("Project inventory unavailable at %s (%s)", stage, detail)
    return {"success": False, "error_code": "inventory_unavailable", "terminal": False, "retryable": True}


def authorized_registration(config: dict, root: str) -> bool:
    try:
        canonical = authorized_repository_root(config, root)
    except RepositoryScopeError as exc:
        canonical = authorized_missing_registration(config, root) if exc.code == "invalid_root" else None
    return canonical is not None and os.path.normcase(canonical) == os.path.normcase(root)


def _authorized_snapshot(preprocessor: Any, config: dict, deadline: float) -> RegisteredProjectSnapshot:
    snapshot = registered_project_roots(preprocessor, deadline=deadline, count_partial=False)
    if not snapshot.complete:
        return RegisteredProjectSnapshot(None, (), False, None)
    rows = []
    digest = hashlib.sha256()
    with repository_authorization_scope():
        for row in snapshot.rows:
            if time.monotonic() >= deadline:
                return RegisteredProjectSnapshot(None, (), False, None)
            if not authorized_registration(config, row.root):
                continue
            rows.append(row)
            digest.update(json.dumps([row.root, row.registered_at], ensure_ascii=True,
                                     separators=(",", ":")).encode("ascii") + b"\n")
    # Invalid rows have no authorized root. Only an unscoped caller may see
    # their count, and changes must invalidate its inventory revision.
    invalid = 0 if has_repository_scope(config) else snapshot.invalid_count
    digest.update(f"invalid:{invalid}".encode("ascii"))
    return RegisteredProjectSnapshot(len(rows) + invalid, tuple(rows), True, digest.hexdigest(), invalid)


def preprocessing_projects_page(preprocessor: Any, *, config: dict, offset: int, limit: int,
                                revision: str | None) -> tuple[int, dict[str, Any]]:
    from .preprocess_status import _derive_preprocess_status

    invalid = {"success": False, "error_code": "invalid_inventory_page", "terminal": True, "retryable": False}
    changed = {"success": False, "error_code": "inventory_changed", "terminal": True, "retryable": False}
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
    snapshot = _authorized_snapshot(preprocessor, config, deadline)
    if not snapshot.complete or snapshot.revision is None:
        return 503, _inventory_unavailable("registration_snapshot")
    if revision is not None and revision != snapshot.revision:
        return 409, changed
    if offset > len(snapshot.rows):
        return 400, invalid
    # Bound per-page SQL work even when clients request a larger page.
    page_limit = min(limit, MAX_STATUS_PAGE_SIZE)
    selected = tuple(row.root for row in snapshot.rows[offset:offset + page_limit])
    try:
        # Page reads must not wait on process-wide maintenance or statistics.
        # Those metrics remain available through the global status endpoint.
        status = _derive_preprocess_status(preprocessor, selected_roots=selected, read_deadline=deadline,
                                           include_global_metrics=False)
    except (sqlite3.Error, TimeoutError) as exc:
        return 503, _inventory_unavailable("status_read", exc)
    if time.monotonic() >= deadline:
        return 503, _inventory_unavailable("status_deadline")
    projects = {row["root"]: row for row in status["projects"]}
    after = _authorized_snapshot(preprocessor, config, deadline)
    if not after.complete:
        return 503, _inventory_unavailable("registration_recheck")
    if after.revision != snapshot.revision or set(projects) != set(selected):
        return 409, changed
    end = offset + len(selected)
    status.pop("global_diagnostic", None)
    if has_repository_scope(config):
        # These process-wide measurements include projects outside the caller scope.
        status.pop("storage_maintenance", None)
        status["ingestion_reuse_rate"] = None
    status["queue_summary"]["scope"] = "page"
    return 200, {**status, "scope": "all_projects", "summary_scope": "page",
                 "projects": [projects[root] for root in selected], "inventory_revision": snapshot.revision,
                 "revision_scope": "authorized_registered_roots", "registered_count": snapshot.registered_count,
                 "invalid_count": snapshot.invalid_count, "total_projects": len(snapshot.rows),
                 "offset": offset, "next_offset": end if end < len(snapshot.rows) else None}


def has_repository_scope(config: dict) -> bool:
    security = config.get("security", {})
    return not isinstance(security, dict) or "allowed_roots" in security


def scope_live_preprocessing(status: Any, config: dict, *, deadline: float) -> dict:
    """Project live status into the configured repository scope without inventing totals."""
    if (not isinstance(status, dict) or status.get("success") is not True
            or not isinstance(status.get("projects"), list)):
        return {"success": False, "projects": [], "scope_complete": False}
    if not has_repository_scope(config):
        return status
    projects = []
    with repository_authorization_scope():
        for row in status["projects"]:
            if time.monotonic() >= deadline or not isinstance(row, dict) or not isinstance(row.get("root"), str):
                return {"success": False, "projects": [], "scope_complete": False}
            if authorized_registration(config, row["root"]):
                projects.append(row)
    if time.monotonic() >= deadline:
        return {"success": False, "projects": [], "scope_complete": False}
    safe = {key: status[key] for key in ("success", "enabled", "paused", "phases", "snapshot_at",
            "max_preprocessing_projects", "scheduler_background_allowed", "cpu_background_allowed",
            "preprocessing_route_error", "rag_coverage_deferred", "legacy_content_ready_scope") if key in status}
    counts = {}
    for row in projects:
        state = row.get("status")
        if isinstance(state, str):
            counts[state] = counts.get(state, 0) + 1
    safe.update({"projects": projects, "scope_complete": True, "status_counts": counts,
                 "global_diagnostic": "Project status is limited to authorized registrations.",
                 "queue_summary": {
                     "scope": "authorized_registered", "registered_projects": len(projects),
                     "queued_projects": sum(r.get("status") == "queued" and not r.get("paused") for r in projects),
                     "running_slots": sum(r.get("status") == "running" and not r.get("paused") for r in projects),
                     "waiting_projects": sum(r.get("status") == "waiting" and not r.get("paused") for r in projects),
                     "waiting_indicator_projects": sum(bool(r.get("waiting")) for r in projects),
                     "paused_projects": sum(bool(r.get("paused")) for r in projects),
                     "error_projects": counts.get("error", 0),
                     "retry_cooldown_projects": sum(not r.get("paused") and (r.get("retry_in_seconds") or 0) > 0 for r in projects),
                     "recheck_scheduled_projects": sum(not r.get("paused") and (r.get("next_check_in_seconds") or 0) > 0 for r in projects),
                 }})
    if all(isinstance(row.get("content_coverage"), dict) for row in projects):
        from .preprocess_status import _registered_content_summary
        try:
            safe["registered_content_summary"] = _registered_content_summary(projects, scope="authorized_registered")
        except (KeyError, TypeError):
            pass
    activity = status.get("activity_snapshot", {})
    observed = (isinstance(activity, dict) and activity.get("state") == "observed"
                and all(isinstance(row.get("step_activity"), dict) for row in projects))
    safe["activity_snapshot"] = {
        "state": "observed" if observed else "unknown",
        "sampled_at": activity.get("sampled_at") if observed else None,
        "executing_projects": sum(r["step_activity"].get("state") == "executing" for r in projects) if observed else None,
        "reserved_projects": sum(r["step_activity"].get("state") == "reserved" for r in projects) if observed else None,
    }
    return safe


def public_preprocess_status(preprocessor: Any, config: dict, root: str | None = None,
                             *, include_vector_coverage: bool = False) -> tuple[int, dict]:
    """Authorize scoped status and bound the unpaged inventory response."""
    if root is None:
        if include_vector_coverage:
            return 400, {"success": False, "error_code": "project_root_required", "terminal": True, "retryable": False}
        status, page = preprocessing_projects_page(preprocessor, config=config, offset=0, limit=100, revision=None)
        if status == 200 and page.get("next_offset") is not None:
            return 409, {"success": False, "error_code": "pagination_required", "terminal": True, "retryable": False}
        return status, page

    def authorize():
        try:
            return authorized_repository_root(config, root)
        except RepositoryScopeError as exc:
            missing = authorized_missing_registration(config, root) if exc.code == "invalid_root" else None
            if missing is not None and not include_vector_coverage:
                return missing
            raise

    try:
        canonical = authorize()
        result = preprocessor.status(canonical, include_vector_coverage=True) if include_vector_coverage else preprocessor.status(canonical)
        if authorize() != canonical:
            raise RepositoryScopeError("Repository scope changed", "root_not_allowed", 403)
        return 200, result
    except RepositoryScopeError as exc:
        return exc.status_code, {"success": False, "error_code": exc.code, "terminal": True, "retryable": False}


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
    if "registered_count" in status or "invalid_count" in status:
        registered, invalid = status.get("registered_count"), status.get("invalid_count")
        if (type(registered) is not int or type(invalid) is not int or invalid < 0
                or registered != total + invalid):
            return {"success": False, "error_code": "invalid_inventory_summary",
                    "terminal": True, "retryable": False}
    if "status_counts" in status:
        counts = status["status_counts"]
        actual: dict[str, int] = {}
        for row in projects:
            state = row.get("status")
            if not isinstance(state, str) or not state:
                return {"success": False, "error_code": "invalid_inventory_summary",
                        "terminal": True, "retryable": False}
            actual[state] = actual.get(state, 0) + 1
        if (not isinstance(counts, dict) or any(type(n) is not int or n < 0 for n in counts.values())
                or counts != actual):
            return {"success": False, "error_code": "invalid_inventory_summary",
                    "terminal": True, "retryable": False}
    if offset and revision is None:
        return {"success": False, "error_code": "inventory_revision_required", "terminal": True, "retryable": False}
    if revision is not None and revision != identity:
        return {"success": False, "error_code": "inventory_changed", "terminal": True, "retryable": False}
    return status
