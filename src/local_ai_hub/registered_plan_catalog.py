"""Read-only, bounded All projects plan metadata for desktop summary views."""
from __future__ import annotations

import hashlib
import os
import re
import time
from pathlib import Path
from typing import Any

from .registered_project_snapshot import MAX_REGISTERED_ROOTS, registered_project_roots
from .repository_scope import RepositoryScopeError, authorized_repository_root, canonical_repository_root
from .features import feature_allowed
from .repo_plan.models import PlanLifecycle
from .repo_plan.schema_validation import MAX_PLAN_TASKS, PLAN_ID_REGEX, parse_plan_json
from .repo_plan.workspace import RepoPlanWorkspace
from .repo_plan.storage import _pin_windows_write_directories

CATALOG_ROOT_PAGE = 32
CATALOG_PLANS_PER_ROOT = 25
CATALOG_PLAN_READ_BUDGET = 250
CATALOG_DIRECTORY_SCAN_LIMIT = 4096
CATALOG_DEADLINE_SECONDS = 3.0
_REVISION = re.compile(r"[0-9a-f]{64}")
_LIFECYCLES = frozenset(item.value for item in PlanLifecycle)


def plan_catalog_query(query: Any) -> tuple[int, str | None, int, str | None]:
    """Strict pagination only. No synthetic root, mutation or arbitrary query."""
    if not isinstance(query, dict) or set(query).difference({"root_offset", "registry_revision", "plan_offset", "plan_revision"}):
        raise ValueError("invalid plan catalog pagination")
    offsets = query.get("root_offset", ["0"])
    revisions = query.get("registry_revision", [])
    if (not isinstance(offsets, list) or len(offsets) != 1
            or type(offsets[0]) is not str or not re.fullmatch(r"[0-9]{1,4}", offsets[0])):
        raise ValueError("invalid plan catalog root offset")
    offset = int(offsets[0])
    if not 0 <= offset <= MAX_REGISTERED_ROOTS:
        raise ValueError("invalid plan catalog root offset")
    revision = None
    if not isinstance(revisions, list):
        raise ValueError("invalid plan catalog registry revision")
    if revisions:
        if len(revisions) != 1 or type(revisions[0]) is not str or not _REVISION.fullmatch(revisions[0]):
            raise ValueError("invalid plan catalog registry revision")
        revision = revisions[0]
    plan_offsets = query.get("plan_offset", ["0"])
    plan_revisions = query.get("plan_revision", [])
    if (not isinstance(plan_offsets, list) or len(plan_offsets) != 1 or type(plan_offsets[0]) is not str
            or not re.fullmatch(r"[0-9]{1,4}", plan_offsets[0]) or int(plan_offsets[0]) > CATALOG_DIRECTORY_SCAN_LIMIT
            or not isinstance(plan_revisions, list) or len(plan_revisions) > 1
            or (plan_revisions and (type(plan_revisions[0]) is not str or not _REVISION.fullmatch(plan_revisions[0])))):
        raise ValueError("invalid plan catalog continuation")
    plan_offset = int(plan_offsets[0])
    plan_revision = plan_revisions[0] if plan_revisions else None
    if (offset or plan_offset) and revision is None:
        raise ValueError("plan catalog continuation requires a registry revision")
    if bool(plan_offset) != bool(plan_revision):
        raise ValueError("plan catalog continuation requires a directory revision")
    return offset, revision, plan_offset, plan_revision


def _plan_metadata(raw: bytes) -> dict[str, Any]:
    """Strict syntax + catalog fields only. This is not an executable plan validation."""
    data = parse_plan_json(raw)
    plan_id, title, lifecycle, tasks = (data.get(key) for key in ("id", "title", "lifecycle", "tasks"))
    if (type(data.get("schema_version")) is not int or data["schema_version"] != 1
            or type(plan_id) is not str or not PLAN_ID_REGEX.fullmatch(plan_id)
            or type(title) is not str or not title.strip() or len(title) > 256 or any(ord(ch) < 32 for ch in title)
            or type(lifecycle) is not str or lifecycle not in _LIFECYCLES
            or not isinstance(tasks, dict) or len(tasks) > MAX_PLAN_TASKS):
        raise ValueError("invalid plan catalog metadata")
    return {"id": plan_id, "title": title, "lifecycle": lifecycle, "task_count": len(tasks),
            "file_revision": hashlib.sha256(raw).hexdigest()}


class CatalogChanged(ValueError):
    pass


def _root_catalog(root: str, *, deadline: float, limit: int, plan_offset: int = 0,
                  plan_revision: str | None = None) -> tuple[dict[str, Any], int]:
    path = Path(root)
    row: dict[str, Any] = {
        "root": root, "root_id": hashlib.sha256(os.path.normcase(os.path.normpath(root)).encode("utf-8")).hexdigest(),
        "label": path.name or root, "plans": [], "state": "unknown", "partial": True,
        "invalid_plan_count": 0, "has_more_plans": None,
    }
    reads = 0
    try:
        if time.monotonic() >= deadline:
            return row, reads
        # Reuse the existing Windows root pin while the workspace resolves its
        # configuration. Every constructor handoff must retain the exact
        # already-authorized root rather than following a new redirection.
        with _pin_windows_write_directories(path, path, create=False):
            workspace = RepoPlanWorkspace(path, expected_canonical_root=path)
        if workspace.repo_root != path or workspace.storage.repo_root != path:
            row["state"] = "unavailable"
            return row, reads
        relative = workspace.plans_dir.relative_to(workspace.repo_root).as_posix()
        try:
            names, scan_partial, directory_revision = workspace.storage.catalog_plan_snapshot(
                relative, deadline=deadline, scan_limit=CATALOG_DIRECTORY_SCAN_LIMIT,
            )
        except FileNotFoundError:
            if plan_offset:
                raise CatalogChanged("Plan directory changed")
            # An authorized existing repository without a plan workspace is
            # a valid empty catalog, never a request to initialize it.
            try:
                current = canonical_repository_root(root)
                if os.path.normcase(str(current)) != os.path.normcase(root):
                    raise ValueError("repository changed")
                row.update(state="loaded", partial=False, has_more_plans=False)
            except Exception:
                row["state"] = "unavailable"
            return row, reads
        if plan_offset and (directory_revision != plan_revision or plan_offset >= len(names)):
            raise CatalogChanged("Plan directory changed")
        selected: dict[str, dict[str, Any]] = {}
        duplicate_ids: set[str] = set()
        invalid = 0
        for name in names[plan_offset:]:
            if reads >= limit or time.monotonic() >= deadline:
                break
            reads += 1
            try:
                raw = workspace.storage.read_catalog_plan_bytes(f"{relative}/{name}")
                metadata = _plan_metadata(raw)
                plan_id = metadata["id"]
                if plan_id in duplicate_ids:
                    invalid += 1
                    continue
                if plan_id in selected:
                    selected.pop(plan_id)
                    duplicate_ids.add(plan_id)
                    invalid += 2
                    continue
                selected[plan_id] = metadata
            except Exception:
                # No raw file paths, parse messages, task bodies or content in
                # a global summary. Scoped selection performs full validation.
                invalid += 1
        has_more = scan_partial or plan_offset + reads < len(names)
        row.update(plans=list(selected.values()), state="loaded", partial=has_more or invalid > 0,
                   invalid_plan_count=invalid, has_more_plans=has_more,
                   next_plan_offset=plan_offset + reads if has_more and not scan_partial and reads else None,
                   plan_revision=directory_revision if has_more and not scan_partial and reads else None)
        return row, reads
    except CatalogChanged:
        raise
    except Exception:
        row["state"] = "unavailable"
        return row, reads


def build_plan_catalog(config: dict[str, Any], preprocessor: Any, *, root_offset: int = 0,
                       registry_revision: str | None = None, plan_offset: int = 0,
                       plan_revision: str | None = None) -> tuple[int, dict[str, Any]]:
    """One bounded page from registered roots; no model, task body or mutation."""
    if (type(root_offset) is not int or not 0 <= root_offset <= MAX_REGISTERED_ROOTS
            or (registry_revision is not None and (type(registry_revision) is not str or not _REVISION.fullmatch(registry_revision)))
            or type(plan_offset) is not int or not 0 <= plan_offset <= CATALOG_DIRECTORY_SCAN_LIMIT
            or (plan_revision is not None and (type(plan_revision) is not str or not _REVISION.fullmatch(plan_revision)))
            or bool(plan_offset) != bool(plan_revision) or ((root_offset or plan_offset) and registry_revision is None)):
        return 400, {"success": False, "error_code": "invalid_catalog_pagination",
                     "error": "Invalid plan catalog pagination.", "terminal": True, "retryable": False}
    deadline = time.monotonic() + CATALOG_DEADLINE_SECONDS
    enabled = feature_allowed(config, "coord")
    snapshot = registered_project_roots(preprocessor if enabled else None, deadline=deadline)
    result: dict[str, Any] = {
        "success": True, "scope": "all_projects", "metadata_only": True, "available": snapshot.registered_count is not None,
        "registered_count": snapshot.registered_count, "registered_rows_observed": len(snapshot.rows),
        "registry_revision": snapshot.revision, "registration_snapshot_complete": snapshot.complete,
        "registry_unknown_count": (max(0, snapshot.registered_count - len(snapshot.rows))
                                   if snapshot.registered_count is not None else None),
        "root_offset": root_offset, "next_root_offset": None, "next_plan_offset": None,
        "next_plan_revision": None, "page_root_count": 0,
        "checked_count": 0, "unavailable_count": 0, "excluded_count": 0, "unknown_count": 0,
        "partial": not snapshot.complete, "projects": [],
    }
    if not enabled:
        result["reason"] = "capability_disabled"
        return 200, result
    if registry_revision is not None and registry_revision != snapshot.revision:
        return 409, {"success": False, "error_code": "catalog_changed",
                     "error": "Registered projects changed; refresh the plan catalog.",
                     "restart_root_offset": 0, "terminal": True, "retryable": False}
    if (root_offset or plan_offset) and (not snapshot.complete or root_offset >= len(snapshot.rows)):
        return 409, {"success": False, "error_code": "catalog_changed",
                     "error": "Registered projects changed; refresh the plan catalog.",
                     "restart_root_offset": 0, "terminal": True, "retryable": False}
    continuing_plans = bool(plan_offset)
    remaining_reads = CATALOG_PLAN_READ_BUDGET
    for registration in snapshot.rows[root_offset:root_offset + CATALOG_ROOT_PAGE]:
        if remaining_reads <= 0 or time.monotonic() >= deadline:
            break
        result["page_root_count"] += 1
        try:
            root = authorized_repository_root(config, registration.root)
            if os.path.normcase(os.path.normpath(root)) != os.path.normcase(os.path.normpath(registration.root)):
                if plan_offset:
                    raise CatalogChanged("Plan repository scope changed")
                result["excluded_count"] += 1
                continue
        except CatalogChanged:
            return 409, {"success": False, "error_code": "catalog_changed",
                         "error": "Plan repository scope changed; refresh the plan catalog.",
                         "restart_root_offset": 0, "terminal": True, "retryable": False}
        except RepositoryScopeError as exc:
            if plan_offset:
                return 409, {"success": False, "error_code": "catalog_changed",
                             "error": "Plan repository scope changed; refresh the plan catalog.",
                             "restart_root_offset": 0, "terminal": True, "retryable": False}
            # Never return a denied/unverified root path or exception message.
            if exc.code == "invalid_root":
                result["unavailable_count"] += 1
            else:
                result["excluded_count"] += 1
            continue
        except (OSError, ValueError, RuntimeError, TypeError):
            if plan_offset:
                return 409, {"success": False, "error_code": "catalog_changed",
                             "error": "Plan repository scope unavailable; refresh the plan catalog.",
                             "restart_root_offset": 0, "terminal": True, "retryable": False}
            result["unknown_count"] += 1
            continue
        try:
            row, reads = _root_catalog(root, deadline=deadline, limit=min(CATALOG_PLANS_PER_ROOT, remaining_reads),
                                       plan_offset=plan_offset, plan_revision=plan_revision)
        except CatalogChanged:
            return 409, {"success": False, "error_code": "catalog_changed",
                         "error": "Plan directory changed; refresh the plan catalog.",
                         "restart_root_offset": 0, "terminal": True, "retryable": False}
        except (UnicodeError, ValueError, OSError):
            if plan_offset:
                return 409, {"success": False, "error_code": "catalog_changed",
                             "error": "Plan directory unavailable; refresh the plan catalog.",
                             "restart_root_offset": 0, "terminal": True, "retryable": False}
            result["unknown_count"] += 1
            continue
        if plan_offset and row["state"] != "loaded":
            return 409, {"success": False, "error_code": "catalog_changed",
                         "error": "Plan directory unavailable; refresh the plan catalog.",
                         "restart_root_offset": 0, "terminal": True, "retryable": False}
        remaining_reads -= reads
        result["projects"].append(row)
        if row["state"] == "loaded":
            result["checked_count"] += 1
        elif row["state"] == "unavailable":
            result["unavailable_count"] += 1
        else:
            result["unknown_count"] += 1
        if row["partial"]:
            result["partial"] = True
        if row.get("next_plan_offset") is not None and snapshot.complete and snapshot.revision:
            result.update(next_root_offset=root_offset + result["page_root_count"] - 1,
                          next_plan_offset=row["next_plan_offset"], next_plan_revision=row["plan_revision"])
            return 200, result
        plan_offset, plan_revision = 0, None
    next_offset = root_offset + result["page_root_count"]
    more_roots = next_offset < len(snapshot.rows)
    if more_roots and snapshot.complete and result["page_root_count"] > 0:
        result["next_root_offset"] = next_offset
    if (root_offset or continuing_plans or more_roots or result["unavailable_count"] or result["excluded_count"]
            or result["unknown_count"]):
        result["partial"] = True
    return 200, result
