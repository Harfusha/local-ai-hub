"""Bounded file inventory for explicitly requested business-record browsing."""
from __future__ import annotations

import os
import time
from itertools import zip_longest
from typing import Any


_INVENTORY_SECONDS = 3.0
_MAX_DEPENDENCY_NODES = 64


_RecordKey = tuple[str, str]
_InventorySnapshot = tuple[list[_RecordKey], str]
_PageSourceChecks = dict[tuple[str, str, str, tuple[str, ...]], list[str]]


def _page_source_key(item: dict[str, Any]) -> tuple[str, str, str, tuple[str, ...]]:
    record = item["record"]
    return (record["kind"], record["id"], item["revision"],
            tuple(ref["content_digest"] for ref in record["evidence"]))


def _verify_page_dependencies(store: Any, page: list[dict[str, Any]], *,
                              source_checks: _PageSourceChecks | None = None
                              ) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
    """Verify a bounded dependency closure without scanning the full catalog."""
    from collections import deque

    from .evidence import EvidenceStore
    from .repo_knowledge import RepoPlanValidationError, _portable_evidence_freshness
    from .repo_knowledge_graph import _DEPENDENCY_TYPES, project_dependency_freshness

    def key(item: dict[str, Any]) -> _RecordKey:
        record = item["record"]
        return record["kind"], record["id"]

    def dependencies(item: dict[str, Any]) -> list[dict[str, Any]]:
        return [ref for ref in item["record"]["relations"] if ref["type"] in _DEPENDENCY_TYPES]

    pending = deque(key(item) for item in page if dependencies(item))
    if not pending:
        return page, []
    roots = {key(item): item for item in page}
    epoch = store.read_epoch()
    seen: set[_RecordKey] = set()
    nodes: dict[_RecordKey, dict[str, Any]] = {}
    alternates: dict[_RecordKey, str] = {}
    while pending and len(seen) < _MAX_DEPENDENCY_NODES:
        identity = pending.popleft()
        if identity in seen:
            continue
        seen.add(identity)
        try:
            item = store.get(*identity, verify_sources=False, _checkout_revisions=alternates)
        except (OSError, RepoPlanValidationError):
            continue
        if identity in roots and item["revision"] != roots[identity]["revision"]:
            continue
        # Only direct locator checks participate in dependency freshness. Do
        # not repeat assertion/verification-target reads for selected rows.
        states = [EvidenceStore.portable_source_status(ref, root=str(store.root))
                  for ref in item["record"]["evidence"]]
        item = {**item, "evidence_statuses": states, "freshness": _portable_evidence_freshness(states)}
        nodes[identity] = item
        pending.extend((ref["target_kind"], ref["target_id"]) for ref in dependencies(item)
                       if ref.get("target_revision"))

    # Individual record saves need not advance the batch epoch. Fence every
    # observed revision before using the graph, including non-page targets.
    for identity, item in nodes.items():
        try:
            current = store.get(*identity, verify_sources=False)
            if current["revision"] == item["revision"]:
                continue
        except (OSError, RepoPlanValidationError):
            pass
        return [{**row, "dependency_status": "stale" if row.get("dependency_status") == "stale" else "unknown"}
                if dependencies(row) else row for row in page], []

    store.require_read_epoch(epoch)
    projected, issues = project_dependency_freshness(list(nodes.values()), checkout_revisions=alternates)
    if source_checks is not None:
        # Request-local reuse only, after the complete observed revision fence.
        for identity in roots.keys() & nodes.keys():
            item = nodes[identity]
            source_checks[_page_source_key(item)] = item["evidence_statuses"]
    unvisited = set(pending) - seen
    for issue in issues:
        if (issue["code"] == "dependency_missing_or_unpinned" and issue["expected_revision"]
                and (issue["target_kind"], issue["target_id"]) in unvisited):
            issue["code"] = "dependency_verification_limit"
    by_key = {key(item): item for item in projected}
    result = []
    for item in page:
        if not dependencies(item):
            result.append(item)
            continue
        verified = by_key.get(key(item))
        status = verified.get("dependency_status", "unknown") if verified is not None else "unknown"
        # The small metadata catalog can already establish a stale revision
        # outside the source-verification budget. Unknown must not erase it.
        if status == "unknown" and item.get("dependency_status") == "stale":
            status = "stale"
        result.append({**item, "dependency_status": status})
    return result, issues[:128]


def _inventory(store: Any) -> _InventorySnapshot | None:
    from .monotonic_deadline import current_deadline
    from .repo_knowledge import _DIR, _KINDS, _evidence_path_under_root, _identifier, _digest_value
    from .business_logic_record_pages import OVERVIEW_KINDS

    parent_deadline = current_deadline()
    deadline = min(time.monotonic() + _INVENTORY_SECONDS,
                   parent_deadline.deadline if parent_deadline else float("inf"))
    groups: list[list[_RecordKey]] = []
    identities = []
    for kind, directory in _KINDS.items():
        if kind not in OVERVIEW_KINDS:
            continue
        parent = store.root / _DIR / directory
        if not parent.exists() and not parent.is_symlink():
            groups.append([])
            continue
        if (_evidence_path_under_root(str(store.root), f"{_DIR}/{directory}", strict=True) != parent
                or not parent.is_dir()):
            return None
        entries = []
        with os.scandir(parent) as iterator:
            for entry in iterator:
                if time.monotonic() >= deadline:
                    return None
                info = entry.stat(follow_symlinks=False)
                identities.append((kind, entry.name, info.st_size, info.st_mtime_ns, info.st_ctime_ns))
                if entry.is_file(follow_symlinks=False) and entry.name.endswith(".json") and _identifier(entry.name[:-5]):
                    entries.append(entry.name[:-5])
        groups.append([(kind, item) for item in sorted(entries)])
    ordered = [item for row in zip_longest(*groups) for item in row if item is not None]
    return ordered, _digest_value(sorted(identities))


def paged_business_inventory(store: Any, offset: int, expected: str | None, limit: int,
                             project_id: str, *, snapshot: _InventorySnapshot | None = None,
                             source_checks: _PageSourceChecks | None = None) -> dict[str, Any] | None:
    """Return bounded pages of names; record and dependency validity remain separate."""
    from .repo_knowledge import RepoPlanValidationError, _digest_value
    from .business_logic_record_pages import is_business_record
    from .repo_knowledge_graph import _DEPENDENCY_TYPES

    if snapshot is None:
        snapshot = _inventory(store)
    if snapshot is None:
        return None
    entries, identity = snapshot
    # Non-business observations are filtered after reading, so the count is
    # an inventory count, not a count of verified business declarations.
    revision = _digest_value([project_id, identity])
    total = len(entries)
    status = "catalog_changed" if expected and expected != revision else "out_of_range" if offset > total else "inventory_incomplete"
    records = []
    issues = [{"kind": "inventory", "code": "paged_inventory_unverified"}]
    end = offset
    if status == "inventory_incomplete":
        end = min(offset + limit, total)
        for kind, record_id in entries[offset:end]:
            try:
                item = store.get(kind, record_id, verify_sources=False)
            except (OSError, RepoPlanValidationError):
                issues.append({"kind": kind, "code": "invalid_or_unavailable_record"})
                continue
            if is_business_record(item["record"]):
                has_dependencies = any(ref["type"] in _DEPENDENCY_TYPES for ref in item["record"]["relations"])
                records.append({**item, "dependency_status": "unknown" if has_dependencies else "not_applicable"})
    current = _inventory(store)
    if current is None:
        status, records, end = "inventory_unavailable", [], offset
    elif current != snapshot:
        status, records, end = "catalog_changed", [], offset
    def query(position: int) -> str:
        return f"business logic records page {position} {revision}"

    browsable = status == "inventory_incomplete"
    page = {"status": status, "offset": offset, "total": total, "total_is_complete": False,
            "total_basis": "candidate_record_files",
            "catalog_revision": revision, "restart_query": "business logic records page 0",
            "next_query": query(end) if browsable and end < total else None,
            "previous_query": query(max(0, offset - limit)) if browsable and offset else None}
    records, graph_issues = _verify_page_dependencies(store, records, source_checks=source_checks)
    return {"project_id": project_id, "complete": False, "issues": issues, "graph_issues": graph_issues,
            "match_count": total, "direct_match_count": total, "records": records, "truncated": True,
            "answer_status": "declarations_only", "query_mode": "business_logic_record_page",
            "business_logic_record_page": page}
