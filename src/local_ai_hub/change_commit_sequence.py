"""Plan an exact staged commit sequence without writing Git objects."""
from __future__ import annotations

import hashlib
import json
import os
import re
from typing import Any

from .change_hunk_selection import patch_blob_pair, select_hunks
from .change_index_tree import index_tree_oid

_MAX_STEPS = 16
_MAX_PATHS = 64
_MAX_ATOM_ACCOUNTING = 4096
_MODES = {b"100644", b"100755", b"120000", b"160000"}


def _entries(raw: bytes, *, staged: bool) -> dict[bytes, tuple[bytes, bytes]]:
    if raw and not raw.endswith(b"\0"):
        raise ValueError("Incomplete tree inventory")
    entries = {}
    for row in raw.split(b"\0")[:-1]:
        meta, path = row.split(b"\t", 1)
        if staged:
            mode, oid, stage = meta.split(b" ")
            if stage != b"0":
                raise ValueError("Unmerged index")
        else:
            mode, kind, oid = meta.split(b" ")
            if kind not in {b"blob", b"commit"}:
                raise ValueError("Unsupported tree entry")
        if mode not in _MODES or not re.fullmatch(rb"[0-9a-f]{40}|[0-9a-f]{64}", oid) or path in entries:
            raise ValueError("Invalid tree entry")
        entries[path] = (mode, oid)
    return entries


def _blob_oid(content: bytes, parent: str) -> bytes:
    algorithm = "sha1" if len(parent) == 40 else "sha256" if len(parent) == 64 else ""
    if not algorithm:
        raise ValueError("Unsupported Git object format")
    digest = hashlib.new(algorithm, b"blob " + str(len(content)).encode() + b"\0" + content).hexdigest()
    return digest.encode("ascii")


def _staged_hunk_atom(groups: list[dict[str, Any]], path: str) -> dict[str, Any]:
    atoms = [
        atom
        for group in groups
        for change in group.get("changes", [])
        if change.get("path") == path
        for atom in change.get("atoms", [])
        if atom.get("scope") == "staged"
    ]
    if len(atoms) != 1:
        raise ValueError("Partial commit requires one observed staged atom")
    atom = atoms[0]
    hunks = atom.get("hunks", [])
    if not isinstance(hunks, list):
        raise ValueError("Complete staged text-hunk observation required")
    ids = [hunk.get("hunk_id") for hunk in hunks if isinstance(hunk, dict)]
    if (atom.get("content_kind") != "text" or atom.get("hunks_truncated") is not False
            or len(ids) != len(hunks) or type(atom.get("hunk_count")) is not int or atom["hunk_count"] != len(ids)
            or not ids or len(ids) > 64
            or any(not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{64}", value) for value in ids)
            or len(set(ids)) != len(ids)
            or not isinstance(atom.get("atom_id"), str)
            or not re.fullmatch(r"[0-9a-f]{64}", atom["atom_id"])):
        raise ValueError("Complete staged text-hunk observation required")
    return {"atom_id": atom.get("atom_id"), "hunk_ids": ids}


def _atom_accounting(groups: list[dict[str, Any]], unavailable: list[dict[str, Any]],
                     steps: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Make every observed or unavailable working-tree scope visible in the preview."""
    if not isinstance(unavailable, list):
        raise ValueError("Invalid unavailable change scopes")
    step_assignments: dict[str, list[tuple[int, bool, list[str]]]] = {}
    for number, step in enumerate(steps, 1):
        whole_paths = step.get("whole_paths", step.get("paths", []))
        hunks = step.get("hunks", {})
        for path in whole_paths:
            step_assignments.setdefault(path, []).append((number, True, []))
        for path, ids in hunks.items():
            step_assignments.setdefault(path, []).append((number, False, ids))

    rows: dict[tuple[str, str, str], dict[str, Any]] = {}
    observed_scopes: set[tuple[str, str]] = set()
    expected_scopes: set[tuple[str, str]] = set()
    unavailable_scopes: set[tuple[str, str]] = set()

    def add_row(key: tuple[str, str, str], row: dict[str, Any]) -> None:
        if key not in rows and len(rows) >= _MAX_ATOM_ACCOUNTING:
            raise ValueError("Atom accounting exceeds the commit sequence budget")
        rows[key] = row

    for record in unavailable:
        if (not isinstance(record, dict) or not isinstance(record.get("path"), str)
                or not isinstance(record.get("scope"), str) or not isinstance(record.get("reason"), str)):
            raise ValueError("Invalid unavailable change scope")
        path, scope, reason = record["path"], record["scope"], record["reason"]
        if not path or "\0" in path or scope not in {"staged", "unstaged", "untracked", "worktree"}:
            raise ValueError("Invalid unavailable change scope")
        state = "blocked" if scope == "worktree" or reason == "unmerged" else "unobserved"
        row = {"path": path, "scope": scope, "disposition": state, "reason": reason}
        add_row((path, scope, ""), row)
        unavailable_scopes.add((path, scope))

    for group in groups:
        for change in group.get("changes", []):
            path, status = change.get("path"), change.get("status")
            if not isinstance(path, str) or not isinstance(status, str):
                raise ValueError("Invalid change inventory for atom accounting")
            if status in {"DD", "AU", "UD", "UA", "DU", "AA", "UU"}:
                expected_scopes.add((path, "worktree"))
            elif status == "D?":
                expected_scopes.add((path, "staged"))
                expected_scopes.add((path, "untracked"))
            elif status == "??":
                expected_scopes.add((path, "untracked"))
            elif len(status) == 2:
                if status[0] != " ":
                    expected_scopes.add((path, "staged"))
                if status[1] != " ":
                    expected_scopes.add((path, "unstaged"))
            else:
                raise ValueError("Invalid change status for atom accounting")
            atoms = change.get("atoms", [])
            if not isinstance(atoms, list):
                raise ValueError("Invalid change atoms for atom accounting")
            for atom in atoms:
                if not isinstance(atom, dict):
                    raise ValueError("Invalid observed change atom")
                atom_id, scope = atom.get("atom_id"), atom.get("scope")
                if (not isinstance(atom_id, str) or not re.fullmatch(r"[0-9a-f]{64}", atom_id)
                        or scope not in {"staged", "unstaged", "untracked"}):
                    raise ValueError("Invalid observed atom identity or scope")
                identity = (path, scope, atom_id)
                if identity in rows:
                    raise ValueError("Duplicate change atom identity")
                observed_scopes.add((path, scope))
                if scope == "staged":
                    assignments = step_assignments.get(path, [])
                    if not assignments:
                        raise ValueError("Observed staged atom is not assigned to the commit sequence")
                    add_row(identity, {
                        "path": path, "scope": scope, "atom_id": atom_id, "disposition": "included",
                        "step_numbers": sorted({item[0] for item in assignments}),
                        "hunk_ids": sorted({hunk for _, _, ids in assignments for hunk in ids}),
                        "whole_file": any(whole for _, whole, _ in assignments),
                    })
                else:
                    add_row(identity, {
                        "path": path, "scope": scope, "atom_id": atom_id,
                        "disposition": "excluded", "reason": "not_in_approved_index",
                    })

    if observed_scopes & unavailable_scopes:
        raise ValueError("A change scope cannot be both observed and unavailable")
    for path, scope in expected_scopes - observed_scopes - unavailable_scopes:
        add_row((path, scope, ""), {
            "path": path, "scope": scope, "disposition": "unobserved", "reason": "observation_missing",
        })
    return sorted(rows.values(), key=lambda row: (row["path"], row["scope"], row.get("atom_id", "")))


def plan_sequence(parent_raw: bytes, index_raw: bytes, parent: str, expected_tree: str,
                  sequence: Any, groups: list[dict[str, Any]], revision: str, *,
                  dependency_coverage: dict[str, Any], root: str = "",
                  hunk_sources: dict[str, dict[str, bytes]] | None = None,
                  unavailable_scopes: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    if not isinstance(sequence, list) or not 1 <= len(sequence) <= _MAX_STEPS:
        raise ValueError("Supply 1–16 ordered commit groups")
    coverage_lists = ("observed_edge_classes", "candidate_only_edge_classes", "unmodeled_edge_classes")
    if (not isinstance(dependency_coverage, dict)
            or type(dependency_coverage.get("complete")) is not bool
            or not isinstance(dependency_coverage.get("input_scope"), str)
            or not dependency_coverage["input_scope"] or len(dependency_coverage["input_scope"]) > 64
            or any(not isinstance(dependency_coverage.get(key), list)
                   or len(dependency_coverage[key]) > 256
                   or any(not isinstance(value, str) or not value or len(value) > 128
                          for value in dependency_coverage[key])
                   for key in coverage_lists)):
        # Dependency inference is advisory. Missing or older observations do
        # not change the exact staged tree that the operator approves.
        dependency_coverage = {"complete": False, "input_scope": "unknown",
                               **{key: [] for key in coverage_lists}}
    try:
        dependency_coverage_json = json.dumps(
            dependency_coverage, sort_keys=True, ensure_ascii=True,
            separators=(",", ":"), allow_nan=False,
        ).encode("utf-8")
    except (TypeError, ValueError):
        dependency_coverage_json = b""
    if not dependency_coverage_json or len(dependency_coverage_json) > 128 * 1024:
        dependency_coverage = {"complete": False, "input_scope": "unknown",
                               **{key: [] for key in coverage_lists}}
    before = _entries(parent_raw, staged=False)
    target = _entries(index_raw, staged=True)
    changed = {p for p in set(before) | set(target) if before.get(p) != target.get(p)}
    current = dict(before)
    whole_paths: set[str] = set()
    assigned_hunks: dict[str, set[str]] = {}
    assigned_steps: dict[str, set[int]] = {}
    hunk_metadata: dict[str, dict[str, Any]] = {}
    cumulative_hunks: dict[str, set[str]] = {}
    sources = hunk_sources or {}
    steps = []
    previous_tree = index_tree_oid(parent_raw_to_index(before), parent)
    if previous_tree is None:
        raise ValueError("Invalid parent tree")
    for number, step in enumerate(sequence):
        if not isinstance(step, dict) or set(step) not in ({"paths", "message"}, {"paths", "message", "hunks"}):
            raise ValueError("Each step requires paths and message, with optional hunk assignments")
        paths, message, hunks = step["paths"], step["message"], step.get("hunks", {})
        if (not isinstance(paths, list) or len(paths) > _MAX_PATHS
                or any(not isinstance(p, str) or not p or "\0" in p for p in paths)
                or len(set(paths)) != len(paths)
                or not isinstance(hunks, dict) or len(paths) + len(hunks) > _MAX_PATHS
                or any(not isinstance(p, str) or not p or "\0" in p for p in hunks)
                or set(paths).intersection(hunks)
                or not isinstance(message, str) or not message.strip() or len(message) > 4096
                or any(ord(c) < 32 and c not in "\n\t" for c in message)
                or (not paths and not hunks)):
            raise ValueError("Invalid sequence step")
        selected = {os.fsencode(p) for p in paths}
        if (selected & {os.fsencode(p) for p in whole_paths}
                or set(paths).intersection(assigned_hunks) or not selected <= changed):
            raise ValueError("Whole-path selections must partition exact staged paths")
        for path in paths:
            whole_paths.add(path)
            assigned_steps.setdefault(path, set()).add(number)
        for path in selected:
            if path in target:
                current[path] = target[path]
            else:
                current.pop(path, None)
        normalized_hunks: dict[str, list[str]] = {}
        for path, ids in hunks.items():
            raw_path = os.fsencode(path)
            if raw_path not in changed or path in whole_paths:
                raise ValueError("Hunk selections must target an unassigned staged path")
            if (not isinstance(ids, list) or not 1 <= len(ids) <= 64
                    or any(not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{64}", value) for value in ids)
                    or len(set(ids)) != len(ids)):
                raise ValueError("Each hunk path requires 1–64 distinct observed hunk IDs")
            observed = _staged_hunk_atom(groups, path)
            source = sources.get(path)
            if not isinstance(source, dict) or not isinstance(source.get("before"), bytes) or not isinstance(source.get("patch"), bytes):
                raise ValueError("Exact staged patch material is required for hunk commits")
            if path not in hunk_metadata:
                old_oid, new_oid, mode = patch_blob_pair(source["patch"])
                old_entry, new_entry = before.get(raw_path), target.get(raw_path)
                if (old_entry is None or new_entry is None or old_entry[0] != new_entry[0]
                        or old_entry[1].decode("ascii") != old_oid
                        or new_entry[1].decode("ascii") != new_oid or new_entry[0].decode("ascii") != mode
                        or source.get("atom_id") != observed["atom_id"]):
                    raise ValueError("Staged hunk source differs from observed parent, atom or index")
                hunk_metadata[path] = {"atom_id": observed["atom_id"], "hunk_ids": sorted(observed["hunk_ids"])}
            if not set(ids) <= set(observed["hunk_ids"]):
                raise ValueError("Unknown or stale staged hunk ID")
            current_ids = assigned_hunks.setdefault(path, set())
            if current_ids.intersection(ids):
                raise ValueError("A staged hunk may belong to only one commit")
            current_ids.update(ids)
            cumulative_hunks.setdefault(path, set()).update(ids)
            content, mode = select_hunks(source["before"], source["patch"], root, path, "staged",
                                         observed["atom_id"], sorted(cumulative_hunks[path]))
            current[raw_path] = (mode.encode("ascii"), _blob_oid(content, parent))
            normalized_hunks[path] = sorted(ids)
            assigned_steps.setdefault(path, set()).add(number)
        touched = set(paths) | set(hunks)
        tree = index_tree_oid(parent_raw_to_index(current), parent)
        if tree is None or tree == previous_tree:
            raise ValueError("Invalid or empty intermediate tree")
        steps.append({"paths": sorted(touched), "whole_paths": sorted(paths), "hunks": normalized_hunks,
                      "message": message, "tree_oid": tree, "parent_tree_oid": previous_tree})
        previous_tree = tree
    for raw_path in changed:
        path = os.fsdecode(raw_path)
        if path in whole_paths:
            continue
        observed = _staged_hunk_atom(groups, path)
        if assigned_hunks.get(path) != set(observed["hunk_ids"]):
            raise ValueError("Sequence must include every staged hunk exactly once")
        source = sources.get(path)
        content, mode = select_hunks(source["before"], source["patch"], root, path, "staged",
                                     observed["atom_id"], sorted(assigned_hunks[path]))
        if target[raw_path] != (mode.encode("ascii"), _blob_oid(content, parent)):
            raise ValueError("Staged hunk sequence does not reconstruct the exact index blob")
    if (whole_paths | set(assigned_hunks)) != {os.fsdecode(path) for path in changed} or previous_tree != expected_tree:
        raise ValueError("Sequence does not cover the exact approved index")
    group_steps: dict[str, tuple[int, int]] = {}
    dependency_advisories = []
    dependency_rows = []
    seen_dependency_groups: set[str] = set()
    dependency_edge_count = 0
    for group in groups:
        files = set(group.get("files", []))
        selected = files & assigned_steps.keys()
        if not selected:
            continue
        key = group.get("group_key")
        if not isinstance(key, str) or not key or len(key) > 128 or key in seen_dependency_groups:
            dependency_advisories.append("dependency_context_incomplete")
            continue
        positions = {step for path in selected for step in assigned_steps[path]}
        if selected != files or len(positions) != 1:
            dependency_advisories.append("partial_proposed_group")
        group_steps[key] = (min(positions), max(positions))
        seen_dependency_groups.add(key)
        dependencies = group.get("dependency_group_candidates", [])
        if not isinstance(dependencies, list):
            dependencies = []
            dependency_advisories.append("dependency_context_incomplete")
        if len(dependencies) > 256 or dependency_edge_count + min(len(dependencies), 256) > 4096:
            dependency_advisories.append("dependency_context_incomplete")
        dependencies = [
            dep for dep in dependencies[:min(256, max(0, 4096 - dependency_edge_count))]
            if isinstance(dep, str) and dep and len(dep) <= 128
        ]
        dependency_edge_count += len(dependencies)
        dependency_rows.append({"group_key": key, "dependencies": sorted(set(dependencies))})
    for row in dependency_rows:
        key = row["group_key"]
        if any(dep not in group_steps or group_steps[dep][1] > group_steps[key][0]
               for dep in row["dependencies"]):
            dependency_advisories.append("candidate_dependency_order")
    dependency_context_data = {
        "coverage": dependency_coverage,
        "relations": sorted(dependency_rows, key=lambda row: row["group_key"]),
    }
    if not dependency_coverage["complete"]:
        dependency_context_data["observed_change_set_id"] = revision
    dependency_context = json.dumps(
        dependency_context_data, sort_keys=True, ensure_ascii=True,
        separators=(",", ":"), allow_nan=False,
    ).encode("utf-8")
    if len(dependency_context) > 1024 * 1024:
        dependency_context = b"unavailable"
        dependency_advisories.append("dependency_context_incomplete")
    dependency_context_digest = hashlib.sha256(dependency_context).hexdigest()
    atom_accounting = _atom_accounting(groups, unavailable_scopes or [], steps)
    content = {"parent_oid": parent, "tree_oid": expected_tree, "observed_change_set_id": revision,
               "hunk_metadata": hunk_metadata, "steps": steps,
               "atom_accounting": atom_accounting,
               "dependency_context_digest": dependency_context_digest}
    # Dependency inference is diagnostic and may change independently of
    # the exact staged tree and approved sequence.
    approval_content = {key: value for key, value in content.items() if key != "dependency_context_digest"}
    digest = hashlib.sha256(json.dumps(approval_content, sort_keys=True, ensure_ascii=True, separators=(",", ":")).encode()).hexdigest()
    return {**content, "preview_digest": digest, "dependency_advisories": sorted(set(dependency_advisories)),
            "verification_status": "unknown", "commit_ready": False}


def parent_raw_to_index(entries: dict[bytes, tuple[bytes, bytes]]) -> bytes:
    return b"".join(mode + b" " + oid + b" 0\t" + path + b"\0"
                    for path, (mode, oid) in sorted(entries.items()))


def suggest_sequence(plan: dict[str, Any], expected_revision: str | None = None) -> dict[str, Any]:
    """Build an editable, read-only sequence proposal from the complete staged scope."""
    from .change_commit_preflight import commit_preflight

    if plan.get("success") is not True:
        return plan
    if plan.get("inventory_scope") != "git_visible_changes" or plan.get("comparison") is not None:
        return {"success": False, "error": "Complete working-tree inventory required"}
    revision = plan.get("observed_change_set_id")
    if expected_revision is not None and revision != expected_revision:
        return {"success": False, "error": "Observed revision changed; refresh the plan"}
    groups = plan.get("clusters", [])
    paths = sorted(change["path"] for group in groups for change in group["changes"]
                   if change["status"] != "??" and change["status"][0] != " ")
    if not paths:
        return {"success": False, "error": "No staged changes to propose"}
    preflight = commit_preflight(plan, paths, revision, allow_mixed="commit")
    if preflight.get("index_scope_matches_selection") is not True or not preflight.get("prospective_index_tree_oid"):
        return {"success": False, "error": "Staged selection requires review before sequence suggestion",
                "blockers": preflight.get("blockers", []), "commit_ready": False}
    selected = set(paths)
    by_key = {group["group_key"]: group for group in groups if selected.intersection(group["files"])}
    dependency_plan = plan.get("dependency_plan")
    units = dependency_plan.get("candidate_commit_units", []) if isinstance(dependency_plan, dict) else []
    units = units if isinstance(units, list) and all(isinstance(unit, list) for unit in units) else []
    seen = set()
    sequence = []
    for unit in [*units, *([key] for key in sorted(by_key))]:
        keys = [key for key in unit if key in by_key and key not in seen]
        if not keys:
            continue
        seen.update(keys)
        members = [by_key[key] for key in keys]
        message = members[0].get("suggested_commit_message", "") if len(members) == 1 else "chore: update related components"
        if not isinstance(message, str) or not message.strip() or len(message) > 100 or any(ord(c) < 32 for c in message):
            message = "chore: update reviewed changes"
        sequence.append({"paths": sorted({path for group in members for path in group["files"] if path in selected}), "message": message})
    if len(sequence) > _MAX_STEPS:
        sequence = [{"paths": paths, "message": "chore: update reviewed changes"}]
    if not sequence:
        return {"success": False, "error": "No staged changes to propose"}
    flattened = [path for step in sequence for path in step["paths"]]
    if sorted(flattened) != paths:
        return {"success": False, "error": "Proposal does not cover exact staged selection"}
    atom_accounting = _atom_accounting(
        groups, plan.get("unavailable_patch_scopes", []),
        [{"paths": step["paths"], "hunks": step.get("hunks", {})} for step in sequence],
    )
    return {"success": True, "sequence": sequence, "selected_paths": paths,
            "atom_accounting": atom_accounting,
            "observed_change_set_id": revision, "tree_oid": preflight["prospective_index_tree_oid"],
            "requires_allow_mixed_staged": any(
                change["path"] in selected and len(change["status"]) == 2
                and change["status"][0] != " " and change["status"][1] != " "
                for group in groups for change in group["changes"]
            ),
            "requires_explicit_review": True, "requires_sequence_preview": True,
            "verification_status": "unknown", "commit_ready": False}
