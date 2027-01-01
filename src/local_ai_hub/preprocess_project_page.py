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
from contextvars import ContextVar

from .monotonic_deadline import current_deadline
from .registered_project_snapshot import MAX_REGISTRY_OFFSET, RegisteredProjectSnapshot, registered_project_roots
from .repository_scope import (RepositoryScopeError, authorized_missing_registration,
                               authorized_repository_root, repository_authorization_scope)


MAX_STATUS_PAGE_SIZE = 8
MAX_LIVE_STATUS_BATCH_SIZE = 100

# Only the bounded in-process reader may share a snapshot across pages.
_LIVE_SNAPSHOT: ContextVar[dict | None] = ContextVar("live_project_snapshot", default=None)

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


def authorized_registration(config: dict, root: str, preprocessor: Any | None = None) -> bool:
    try:
        canonical = authorized_repository_root(config, root)
    except RepositoryScopeError as exc:
        canonical = authorized_missing_registration(config, root) if exc.code == "invalid_root" else None
        if canonical is None and exc.code == "invalid_root" and preprocessor is not None:
            security = config.get("security", {})
            allowlist = security.get("allowed_roots") if isinstance(security, dict) else None
            normalized = os.path.normcase(os.path.normpath(root))
            exact_allowlist_match = isinstance(allowlist, list) and any(
                type(entry) is str and os.path.isabs(entry)
                and os.path.normcase(os.path.normpath(entry)) == normalized
                for entry in allowlist
            )
            if (exact_allowlist_match and not os.path.lexists(root)
                    and os.path.normcase(os.path.normpath(os.path.realpath(root))) == normalized):
                try:
                    registration = preprocessor._project_row(root)
                except Exception:
                    return False
                known_unavailable = (
                    registration is not None
                    and (
                        bool(registration["paused"])
                        or (
                            registration["status"] == "waiting"
                            and registration["last_error"] in {
                                "project_root_missing",
                                "project root volume unavailable",
                                "project root is not a directory",
                                "project root inaccessible",
                            }
                        )
                    )
                )
                if known_unavailable:
                    canonical = root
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
            if not authorized_registration(config, row.root, preprocessor):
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
    live = _LIVE_SNAPSHOT.get()
    shared = live is not None and live["preprocessor"] is preprocessor and live["config"] is config
    snapshot = live.get("snapshot") if shared else None
    if snapshot is None:
        snapshot = _authorized_snapshot(preprocessor, config, deadline)
        if shared and snapshot.complete and snapshot.revision is not None:
            live["snapshot"] = snapshot
    if not snapshot.complete or snapshot.revision is None:
        return 503, _inventory_unavailable("registration_snapshot")
    if revision is not None and revision != snapshot.revision:
        return 409, changed
    if offset > len(snapshot.rows):
        return 400, invalid
    # Bound per-page SQL work even when clients request a larger page.
    page_limit = min(limit, MAX_LIVE_STATUS_BATCH_SIZE if shared else MAX_STATUS_PAGE_SIZE)
    selected = tuple(row.root for row in snapshot.rows[offset:offset + page_limit])
    # Reserve time for the registration recheck after a slow status query.
    now = time.monotonic()
    read_deadline = now + max(0.0, deadline - now) * 0.75
    try:
        status = _derive_preprocess_status(preprocessor, selected_roots=selected, read_deadline=read_deadline,
                                           include_global_metrics=False, light_status=shared)
    except (sqlite3.Error, TimeoutError) as exc:
        if not isinstance(exc, TimeoutError) and getattr(exc, "sqlite_errorcode", None) != sqlite3.SQLITE_INTERRUPT:
            return 503, _inventory_unavailable("status_read", exc)
        # Registration is known independently of expensive derived counts.
        # Keep status and all counts unknown until the next successful read.
        status = {"success": True, "status_read_complete": False, "projects": [
            {"root": root, "status": "unknown", "status_read_complete": False} for root in selected
        ], "status_counts": {"unknown": len(selected)} if selected else {},
            "queue_summary": {}, "activity_snapshot": {"state": "unknown"}}
    if time.monotonic() >= deadline:
        return 503, _inventory_unavailable("status_deadline")
    projects = {row["root"]: row for row in status["projects"]}
    if not shared:
        after = _authorized_snapshot(preprocessor, config, deadline)
        if not after.complete:
            return 503, _inventory_unavailable("registration_recheck")
        if after.revision != snapshot.revision:
            return 409, changed
    if set(projects) != set(selected):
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


def scope_live_preprocessing(status: Any, config: dict, *, deadline: float, authorized_projects: bool = False) -> dict:
    """Project live status into the configured repository scope without inventing totals."""
    if (not isinstance(status, dict) or status.get("success") is not True
            or not isinstance(status.get("projects"), list)):
        return {"success": False, "projects": [], "scope_complete": False}
    if not authorized_projects and not has_repository_scope(config):
        return status
    projects = []
    with repository_authorization_scope():
        for row in status["projects"]:
            if time.monotonic() >= deadline or not isinstance(row, dict) or not isinstance(row.get("root"), str):
                return {"success": False, "projects": [], "scope_complete": False}
            if authorized_projects or authorized_registration(config, row["root"]):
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
    status_complete = all(row.get("status_read_complete", True) is True for row in projects)
    safe["status_read_complete"] = status_complete
    deferred = sum(row.get("filesystem_identity_state") == "deferred" for row in projects)
    queue = safe["queue_summary"]
    if not status_complete or deferred:
        # A deferred row uses "unavailable" regardless of its stored phase.
        # It cannot establish current queue totals, even on a complete read.
        for key in ("queued_projects", "running_slots", "waiting_projects", "waiting_indicator_projects",
                    "error_projects"):
            queue[key] = None
    if not status_complete:
        for key in ("paused_projects", "retry_cooldown_projects", "recheck_scheduled_projects"):
            queue[key] = None
    elif deferred and deferred == len(projects):
        recorded: dict[str, int] = {}
        for row in projects:
            state = row.get("recorded_status")
            if state not in ("queued", "running", "waiting", "paused", "error", "complete"):
                state = "unknown"
            recorded[state] = recorded.get(state, 0) + 1
        queue["recorded_status_counts"] = recorded
    activity = status.get("activity_snapshot", {})
    observed = (status_complete and isinstance(activity, dict) and activity.get("state") == "observed"
                and all(isinstance(row.get("step_activity"), dict)
                        and row["step_activity"].get("state") in ("executing", "reserved", "idle")
                        for row in projects))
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


def bounded_live_preprocessing_status(preprocessor: Any, config: dict, *, deadline: float) -> tuple[int, dict]:
    """Share one authorized snapshot across pages and recheck before publishing."""
    parent = current_deadline()
    deadline = min(deadline, parent.deadline) if parent is not None else deadline
    live = {"preprocessor": preprocessor, "config": config}
    token = _LIVE_SNAPSHOT.set(live)
    try:
        status, result = _bounded_live_preprocessing_status(preprocessor, config, deadline=deadline)
        snapshot = live.get("snapshot")
        if status != 200 or snapshot is None:
            return status, result
        after = _authorized_snapshot(preprocessor, config, deadline)
        if not after.complete or time.monotonic() >= deadline:
            return 503, {"success": False, "scope_complete": False, "projects": [],
                         "error_code": "inventory_unavailable", "terminal": False, "retryable": True}
        if after.revision != snapshot.revision:
            return 409, {"success": False, "scope_complete": False, "projects": [],
                         "error_code": "inventory_changed", "terminal": True, "retryable": False}
        return status, result
    finally:
        _LIVE_SNAPSHOT.reset(token)


def _bounded_live_preprocessing_status(preprocessor: Any, config: dict, *, deadline: float) -> tuple[int, dict]:
    """Read authorized status pages once, within one deadline and registry revision.

    A partial page sequence cannot establish complete scope. Never retry a page
    or return partial project data as a complete inventory.
    """
    from .monotonic_deadline import MonotonicDeadline, deadline_scope

    def incomplete(status: int, code: str, *, retryable: bool = True) -> tuple[int, dict]:
        return status, {"success": False, "scope_complete": False, "projects": [],
                        "error_code": code, "terminal": not retryable, "retryable": retryable}

    with deadline_scope(MonotonicDeadline(deadline=deadline)) as budget:
        projects: list[dict] = []
        roots: set[str] = set()
        offset = 0
        revision = None
        total = None
        first = None
        activity_observed = True
        sampled_at = None
        page_count = 0
        while True:
            if time.monotonic() >= budget.deadline:
                return incomplete(503, "inventory_deadline")
            status, page = preprocessing_projects_page(
                preprocessor, config=config, offset=offset, limit=MAX_LIVE_STATUS_BATCH_SIZE, revision=revision
            )
            if time.monotonic() >= budget.deadline:
                return incomplete(503, "inventory_deadline")
            if status != 200:
                code = page.get("error_code", "inventory_unavailable") if isinstance(page, dict) else "inventory_unavailable"
                return incomplete(status, code, retryable=status >= 500)
            validated = validate_preprocess_projects_page(page, offset, MAX_LIVE_STATUS_BATCH_SIZE, revision)
            if validated.get("success") is not True:
                return incomplete(409, validated.get("error_code", "invalid_inventory_page"), retryable=False)
            if "registered_count" not in page or "invalid_count" not in page:
                return incomplete(409, "invalid_inventory_summary", retryable=False)
            if first is None:
                first = page
                revision = page["inventory_revision"]
                total = page["total_projects"]
            elif page["total_projects"] != total:
                return incomplete(409, "inventory_changed", retryable=False)
            rows = page["projects"]
            if any(row["root"] in roots for row in rows):
                return incomplete(409, "duplicate_inventory_root", retryable=False)
            roots.update(row["root"] for row in rows)
            projects.extend(rows)
            activity = page.get("activity_snapshot")
            if not isinstance(activity, dict) or activity.get("state") != "observed":
                activity_observed = False
            elif page_count == 0:
                sampled_at = activity.get("sampled_at")
            elif sampled_at != activity.get("sampled_at"):
                sampled_at = None
            page_count += 1
            next_offset = page["next_offset"]
            if next_offset is None:
                break
            if next_offset <= offset:
                return incomplete(409, "invalid_inventory_page", retryable=False)
            offset = next_offset

        if len(projects) != total or first is None:
            return incomplete(409, "invalid_inventory_page", retryable=False)
        combined = {**first, "projects": projects,
                    "activity_snapshot": {"state": "observed" if activity_observed else "unknown",
                                          "sampled_at": sampled_at if activity_observed else None}}
        # Each page uses the authorized snapshot. Recompute summaries from
        # authorized rows; the caller rechecks the registry before returning.
        result = scope_live_preprocessing(combined, config, deadline=budget.deadline, authorized_projects=True)
        if result.get("scope_complete") is not True:
            return incomplete(503, "inventory_deadline")
        result.update({"inventory_revision": revision, "revision_scope": "authorized_registered_roots",
                       "registered_count": first["registered_count"], "invalid_count": first["invalid_count"],
                       "total_projects": total, "scope": "all_projects", "summary_scope": "authorized_registered"})
        result["activity_snapshot"]["sampling_scope"] = "sequential_pages" if page_count > 1 else "page"
        return 200, result
