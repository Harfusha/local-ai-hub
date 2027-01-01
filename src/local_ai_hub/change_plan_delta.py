"""Derived change-plan baselines. Reuse metadata, never verification authority."""
from __future__ import annotations

import json
import re
from typing import Any

from .change_atoms import identity
from .change_dependencies import _dependency_units
from .change_plan_projection import project_change_plan

_HEX = re.compile(r"[0-9a-f]{64}")
MAX_DELTA_GROUPS = 2048
_MAX_GROUPS = MAX_DELTA_GROUPS


def _snapshot(result: dict[str, Any]) -> dict[str, dict[str, str]] | None:
    if (
        result.get("success") is not True or result.get("git_visible_observation_complete") is not True
        or result.get("comparison") is not None or result.get("inventory_scope") != "git_visible_changes"
    ):
        return None
    groups = result.get("clusters")
    if not isinstance(groups, list) or len(groups) > _MAX_GROUPS or any(not isinstance(group, dict) for group in groups):
        return None
    output = {}
    for group in groups:
        key, atoms = group.get("group_key"), group.get("observed_atom_ids")
        if (
            not isinstance(key, str) or not _HEX.fullmatch(key) or key in output
            or not isinstance(atoms, list) or not atoms
            or any(not isinstance(a, str) or not _HEX.fullmatch(a) for a in atoms)
        ):
            return None
        output[key] = identity("group-observation-v1", *sorted(atoms))
    # A group's own atom identity does not cover changed prerequisites.
    # Hash its reachable candidate graph as well, including cycles and
    # unresolved keys. This is only observed dependency context, not proof.
    edges: dict[str, list[str]] = {}
    for group in groups:
        key = group["group_key"]
        deps = group.get("dependency_group_candidates", [])
        # A compact projection cannot establish the complete dependency closure.
        if group.get("dependency_group_candidates_omitted", 0) != 0:
            return None
        if not isinstance(deps, list) or len(deps) > _MAX_GROUPS or any(
            not isinstance(dep, str) or not _HEX.fullmatch(dep) for dep in deps
        ):
            return None
        edges[key] = sorted(set(deps))
    node_digests = {
        node: identity("dependency-node-v1", node, output.get(node, "unresolved"), *edges.get(node, []))
        for node in set(output) | {dep for deps in edges.values() for dep in deps}
    }
    nodes = sorted(node_digests)
    graph = {node: set(edges.get(node, [])) for node in nodes}
    units = _dependency_units(graph)
    unit_by_node = {node: index for index, unit in enumerate(units) for node in unit}
    unit_reach: list[int] = []
    node_indexes = {node: index for index, node in enumerate(nodes)}
    for index, unit in enumerate(units):
        reached = 0
        dependencies = set()
        for node in unit:
            reached |= 1 << node_indexes[node]
            dependencies.update(unit_by_node[dep] for dep in graph[node] if unit_by_node[dep] != index)
        for dependency in dependencies:
            if dependency >= index:
                return None
            reached |= unit_reach[dependency]
        unit_reach.append(reached)
    snapshot = {}
    groups_by_key = {group["group_key"]: group for group in groups}
    # All groups in one strongly connected unit have the same reachable
    # dependency graph. Hash that exact canonical closure once per snapshot.
    dependency_digests: dict[int, str] = {}
    for key, digest in output.items():
        group = groups_by_key[key]
        unit_index = unit_by_node[key]
        dependency_digest = dependency_digests.get(unit_index)
        if dependency_digest is None:
            reached = unit_reach[unit_index]
            reached_digests = []
            while reached:
                bit = reached & -reached
                reached_digests.append(node_digests[nodes[bit.bit_length() - 1]])
                reached ^= bit
            dependency_digest = identity(
                "group-dependency-context-v2",
                *reached_digests,
            )
            dependency_digests[unit_index] = dependency_digest
        try:
            evidence_digest = _review_verification_digest(group)
        except (TypeError, ValueError, OverflowError):
            return None
        snapshot[key] = {
            "content": digest,
            "dependencies": dependency_digest,
            "review_verification": evidence_digest,
        }
    return snapshot


def _review_verification_digest(group: dict[str, Any]) -> str:
    """Fingerprint only currently exposed review and verification evidence."""
    fields = (
        "verification_status", "review_status", "review_evidence",
        "verification_evidence", "risks", "task_candidates", "local_ledger",
    )
    evidence = {field: group[field] for field in fields if field in group}
    canonical = json.dumps(evidence, ensure_ascii=True, sort_keys=True, separators=(",", ":"))
    return identity("group-review-verification-v1", canonical)


def _key(root: str, revision: str) -> str:
    return identity("change-plan-baseline-v3", root, revision)


def _continuation_revision(
    result: dict[str, Any], previous: str, current: dict[str, dict[str, str]],
    old: dict[str, dict[str, str]], cursor_offset: int,
) -> str:
    metadata = result.get("git_snapshot_metadata")
    metadata = metadata if isinstance(metadata, dict) else {}
    parts = [
        str(result.get("root", "")),
        str(metadata.get("git_dir", "")),
        str(result.get("snapshot_fingerprint", "")),
        str(result.get("observed_change_set_id", "")),
        previous,
        str(cursor_offset),
    ]
    for label, snapshot in (("current", current), ("previous", old)):
        parts.append(label)
        for key, values in sorted(snapshot.items()):
            parts.extend((key, values["content"], values["dependencies"], values["review_verification"]))
    return identity("change-delta-continuation-v1", *parts)


def remember_baseline(result: dict[str, Any], cache: Any) -> bool:
    revision = result.get("observed_change_set_id")
    root = result.get("root")
    snapshot = _snapshot(result)
    if cache is None or snapshot is None or not isinstance(root, str) or not isinstance(revision, str) or not _HEX.fullmatch(revision):
        return False
    try:
        cache.set(_key(root, revision), {"schema": 3, "groups": snapshot})
        return True
    except Exception:
        return False


def change_delta(
    result: dict[str, Any], cache: Any, previous: str | None, *, limit: int, offset: int,
    continuation_revision: str | None = None,
) -> dict[str, Any]:
    if type(limit) is not int or not 1 <= limit <= 8 or type(offset) is not int or not 0 <= offset <= 100000:
        return {"success": False, "error": "limit must be 1 through 8 and offset must be 0 through 100000",
                "commit_ready": False}
    if result.get("success") is not True:
        return result
    revision = result.get("observed_change_set_id")
    if not isinstance(revision, str) or not _HEX.fullmatch(revision):
        return {"success": False, "error": "Current observation revision unavailable; refresh the full summary"}
    if not isinstance(previous, str) or not _HEX.fullmatch(previous):
        return {"success": False, "error": "Delta requires a prior observed revision"}
    current = _snapshot(result)
    if cache is None or current is None:
        return {"success": False, "error": "Complete current worktree observation and cache required"}
    try:
        stored = cache.get(_key(result["root"], previous))
    except Exception:
        stored = None
    old = stored.get("groups") if isinstance(stored, dict) and stored.get("schema") == 3 else None
    if (
        not isinstance(old, dict) or len(old) > _MAX_GROUPS
        or any(not isinstance(k, str) or not _HEX.fullmatch(k) or not isinstance(v, dict)
               or set(v) != {"content", "dependencies", "review_verification"}
               or any(not isinstance(digest, str) or not _HEX.fullmatch(digest) for digest in v.values())
               for k, v in old.items())
    ):
        return {"success": False, "error": "Prior baseline unavailable or invalid; refresh the full summary"}
    page_revision = _continuation_revision(result, previous, current, old, offset)
    if offset > 0 and continuation_revision != page_revision:
        return {
            "success": False,
            "error": "Delta continuation is missing or stale; restart from offset 0 with the same prior revision",
            "restart_required": True,
            "commit_ready": False,
        }
    if offset == 0 and continuation_revision is not None and continuation_revision != page_revision:
        return {"success": False, "error": "Delta continuation revision does not match the current observation",
                "restart_required": True, "commit_ready": False}
    changed = {
        key for key, value in current.items()
        if old.get(key, {}).get("content") != value["content"]
        or old.get(key, {}).get("dependencies") != value["dependencies"]
    }
    removed = sorted(set(old) - set(current))
    content_changed = {key for key, value in current.items() if old.get(key, {}).get("content") != value["content"]}
    dependency_only = {
        key for key in changed - content_changed
        if old.get(key, {}).get("dependencies") != current[key]["dependencies"]
    }
    review_verification_changed = {
        key for key, value in current.items()
        if old.get(key, {}).get("review_verification") != value["review_verification"]
    }
    unchanged = len(current) - len(content_changed)
    delta = dict(result)
    updated = changed | review_verification_changed
    # Continuations fingerprint group content independently of input order.
    # Use the same canonical order on every page of that observation.
    delta["clusters"] = sorted(
        (g for g in result["clusters"] if g["group_key"] in updated),
        key=lambda group: group["group_key"],
    )
    delta["cluster_count"] = len(delta["clusters"])
    # Task and verification metadata can change independently. A dependency
    # context match is not a review or verification receipt.
    output = project_change_plan(delta, mode="summary", limit=limit, offset=offset)
    # Both inventories use the same page cursor, including deletion-only deltas.
    removed_page = removed[offset:offset + limit]
    has_more = offset + limit < max(len(updated), len(removed))
    final_page = not has_more
    output.update({
        "projection_mode": "delta",
        "has_more": has_more,
        "next_offset": offset + limit if has_more else None,
        "continuation_revision": _continuation_revision(
            result, previous, current, old, offset + limit,
        ) if has_more else None,
        "previous_observed_change_set_id": previous,
        "changed_group_count": len(changed),
        "updated_group_count": len(updated),
        "content_changed_group_count": len(content_changed),
        "dependency_context_only_changed_group_count": len(dependency_only),
        "review_verification_changed_group_count": len(review_verification_changed),
        "unchanged_content_group_count": unchanged,
        "removed_group_count": len(removed),
        "removed_group_keys": removed_page,
        "removed_group_keys_omitted": len(removed) - len(removed_page),
        "removed_group_offset": offset,
        # Preserve the previous baseline until all pages from this snapshot
        # have been delivered. If a caller stops early, repeating a delta may
        # duplicate evidence, but cannot silently skip it.
        "baseline_stored": remember_baseline(result, cache) if final_page else False,
        "verification_status": "unknown",
        "commit_ready": False,
    })
    return output
