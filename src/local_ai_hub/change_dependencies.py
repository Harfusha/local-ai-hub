"""Candidate change-group dependency ordering and hunk-to-symbol associations."""
from __future__ import annotations

import posixpath
import hashlib
import json
from contextlib import closing
from pathlib import Path, PurePosixPath
from typing import Any

_MAX_DEPENDENCY_RELATIONS = 64


def _dependency_coverage(input_scope: str, uncertain_candidates: list[dict[str, Any]],
                         relations: list[dict[str, Any]]) -> dict[str, Any]:
    """Classify only the candidate evidence actually returned with this graph."""
    workspace_observed = any(
        item.get("kind") == "workspace_package_dependency_candidate"
        for item in uncertain_candidates
    )
    kinds = {item.get("kind") for relation in relations for item in relation.get("evidence", [])
             if isinstance(item, dict)}
    classes = set()
    for kind in kinds:
        if kind in {"import_candidate", "python_ast_import_requires_provider", "js_ts_ast_import_requires_provider"}:
            classes.add("unique_import_resolution")
        if kind in {"import_removal_candidate", "python_ast_import_removal", "js_ts_ast_import_removal"}:
            classes.add("unique_import_removal_resolution")
        if kind == "python_ast_import_requires_provider":
            classes.add("complete_python_ast_import_ordering")
        if kind == "python_ast_import_removal":
            classes.add("complete_python_ast_import_removal_ordering")
        if kind == "js_ts_ast_import_requires_provider":
            classes.add("complete_js_ts_ast_import_ordering")
        if kind == "js_ts_ast_import_removal":
            classes.add("complete_js_ts_ast_import_removal_ordering")
    return {
        "complete": False,
        "input_scope": input_scope,
        "candidate_only_edge_classes": ["workspace_package_dependency"] if workspace_observed else [],
        "observed_edge_classes": sorted(classes),
        "unmodeled_edge_classes": [
            "unchanged_consumers", "symbol_and_call_graph", "task_associations",
            "test_mappings", "database_migrations", "configuration", "build_and_package",
            "implementation_documentation", "semantic_similarity", "project_conventions",
            *([] if workspace_observed else ["workspace_package_dependency"]),
        ],
        "reason": (
            "Current graph uses observed import facts and hash-only workspace package candidates; dependency coverage remains incomplete."
            if workspace_observed else
            "Current graph uses observed import facts; dependency coverage remains incomplete."
        ),
    }


def _overlaps(start: int, count: int, span: Any) -> bool:
    if not isinstance(span, list) or len(span) != 2:
        return False
    return count > 0 and start <= span[1] and start + count - 1 >= span[0]


def annotate_hunks(atom: dict[str, Any]) -> None:
    semantic = atom.get("semantic", {})
    symbols = semantic.get("symbols", []) if semantic.get("method") == "python_ast_v3" else []
    for hunk in atom.get("hunks", []):
        names = sorted({
            item.get("previous_symbol", item["symbol"]) for item in symbols
            if _overlaps(hunk["old_start"], hunk["old_count"], item.get("before_range"))
        } | {
            item["symbol"] for item in symbols
            if _overlaps(hunk["new_start"], hunk["new_count"], item.get("after_range"))
        })
        hunk["symbol_candidates"] = names[:8]
        hunk["symbol_candidates_omitted"] = max(0, len(names) - 8)
        hunk["association"] = "range_overlap" if names else "unknown"


def _python_module_paths(path: str, name: str, available: set[str]) -> set[str]:
    if name.startswith("."):
        level = len(name) - len(name.lstrip("."))
        parent = PurePosixPath(path).parent
        for _ in range(level - 1):
            if parent == PurePosixPath("."):
                return set()
            parent = parent.parent
        tail = name[level:].replace(".", "/")
        base = posixpath.normpath(posixpath.join(parent.as_posix(), tail))
        targets = {base + ".py", posixpath.join(base, "__init__.py")}
        return available & targets
    tail = name.replace(".", "/")
    matches = set()
    for candidate in available:
        if candidate in {tail + ".py", tail + "/__init__.py"} or candidate.endswith(("/" + tail + ".py", "/" + tail + "/__init__.py")):
            matches.add(candidate)
    return matches


def _js_module_paths(path: str, name: str, available: set[str]) -> set[str]:
    if not name.startswith("."):
        return set()
    base = posixpath.normpath(posixpath.join(posixpath.dirname(path), name))
    if base.startswith("../") or base == ".." or base.startswith("/"):
        return set()
    extensions = (".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".mts", ".cts", ".vue", ".svelte")
    targets = {base} | {base + ext for ext in extensions} | {base + "/index" + ext for ext in extensions}
    # TypeScript Node-style imports may name the emitted JS extension.
    for emitted, source_extensions in ((".js", (".ts", ".tsx")), (".mjs", (".mts",)), (".cjs", (".cts",))):
        if base.endswith(emitted):
            targets.update(base[:-len(emitted)] + ext for ext in source_extensions)
    return available & targets


def _python_import_path_confirmed(name: str, target: str) -> bool:
    # Absolute imports can resolve under arbitrary sys.path entries. A suffix
    # match outside the repository or conventional src root is only a lead.
    if name.startswith("."):
        return True
    tail = name.replace(".", "/")
    paths = {tail + ".py", tail + "/__init__.py"}
    return target in paths or (target.startswith("src/") and target[4:] in paths)


def _hard_python_import(fact: dict[str, Any], suffix: str, *, provider_removed: bool = False) -> bool:
    return (suffix == ".py" and fact.get("status") == "observed"
            and fact.get("method") == "python_ast_v3" and not provider_removed)


def _hard_js_ts_import(fact: dict[str, Any], suffix: str, *, provider_removed: bool = False) -> bool:
    return (suffix in {".cjs", ".cts", ".js", ".jsx", ".mjs", ".mts", ".ts", ".tsx"}
            and fact.get("status") == "observed" and fact.get("method") == "source_fact_delta_v6"
            and fact.get("imports_ast_complete") is True and not provider_removed)


def _hard_dependency_kind(kind: str) -> str:
    return {
        "python_ast_import_removal": "consumer_import_removed_before_provider_delete",
        "python_ast_import_requires_provider": "consumer_requires_provider",
        "js_ts_ast_import_removal": "consumer_import_removed_before_provider_delete",
        "js_ts_ast_import_requires_provider": "consumer_requires_provider",
    }.get(kind, kind)


def _dependency_units(edges: dict[str, set[str]]) -> list[list[str]]:
    """Order strongly connected groups as indivisible candidate units.

    Iterative Kosaraju avoids recursion limits on long dependency chains.
    Edges point from a consumer to its prerequisites.
    """
    visited: set[str] = set()
    finished: list[str] = []
    for root in sorted(edges):
        if root in visited:
            continue
        stack = [(root, False)]
        while stack:
            key, expanded = stack.pop()
            if expanded:
                finished.append(key)
                continue
            if key in visited:
                continue
            visited.add(key)
            stack.append((key, True))
            stack.extend((dep, False) for dep in sorted(edges[key], reverse=True) if dep not in visited)
    reverse: dict[str, set[str]] = {key: set() for key in edges}
    for key, deps in edges.items():
        for dep in deps:
            reverse[dep].add(key)
    components: list[list[str]] = []
    membership: dict[str, int] = {}
    for root in reversed(finished):
        if root in membership:
            continue
        component_id = len(components)
        members = []
        pending = [root]
        while pending:
            key = pending.pop()
            if key in membership:
                continue
            membership[key] = component_id
            members.append(key)
            pending.extend(reverse[key] - membership.keys())
        components.append(sorted(members))
    # Build the reverse condensation graph once. Counts track only unique
    # prerequisite components, not individual edges between their members.
    consumers: dict[int, set[int]] = {i: set() for i in range(len(components))}
    for key, deps in edges.items():
        own = membership[key]
        for dep in deps:
            prerequisite = membership[dep]
            if prerequisite != own:
                consumers[prerequisite].add(own)
    remaining = [0] * len(components)
    for targets in consumers.values():
        for target in targets:
            remaining[target] += 1
    units: list[list[str]] = []
    ready = sorted((i for i, count in enumerate(remaining) if count == 0), key=components.__getitem__)
    while ready:
        units.extend(components[i] for i in ready)
        next_ready = []
        for i in ready:
            for target in consumers[i]:
                remaining[target] -= 1
                if remaining[target] == 0:
                    next_ready.append(target)
        # Preserve the original sorted waves, not interleaved priority order.
        ready = sorted(next_ready, key=components.__getitem__)
    if len(units) != len(components):
        raise ValueError("Invalid component graph")
    return units


def annotate_dependencies(
    groups: list[dict[str, Any]], *, input_scope: str = "git_visible_changes",
    compact_result: bool = False,
) -> dict[str, Any]:
    """Order candidate groups by uniquely matched import paths, never assert completeness."""
    if input_scope not in {"git_visible_changes", "selected_paths", "committed_comparison"}:
        raise ValueError("Unsupported dependency input scope")
    owner = {path: group["group_key"] for group in groups for path in group["files"]}
    available = set(owner)
    declarations: dict[str, set[str]] = {}
    old_declarations: dict[str, set[str]] = {}
    package_providers: dict[str, set[tuple[str, str]]] = {}
    incomplete_declaration_paths: dict[str, str] = {}
    for group in groups:
        for change in group["changes"]:
            suffix = PurePosixPath(change["path"]).suffix.lower()
            atoms = change.get("atoms", [])
            if suffix in {".php", ".ctp"} and not atoms:
                incomplete_declaration_paths[change["path"]] = group["group_key"]
            for atom in change.get("atoms", []):
                semantic = atom.get("semantic", {})
                if (suffix in {".php", ".ctp"}
                        and (semantic.get("status") != "observed"
                             or semantic.get("declarations_truncated") is not False
                             or semantic.get("declarations_before_truncated") is not False)):
                    incomplete_declaration_paths[change["path"]] = group["group_key"]
                if semantic.get("status") == "observed":
                    for name in semantic.get("declarations_after", []):
                        declarations.setdefault(name.lower(), set()).add(change["path"])
                    for name in semantic.get("declarations_before", []):
                        old_declarations.setdefault(name.lower(), set()).add(change["path"])
                if (semantic.get("status") == "observed"
                        and semantic.get("package_identity_hashes_truncated") is False):
                    for digest in semantic.get("package_identity_hashes_after", []):
                        if isinstance(digest, str):
                            package_providers.setdefault(digest, set()).add((group["group_key"], change["path"]))
                annotate_hunks(atom)
    edges: dict[str, set[str]] = {group["group_key"]: set() for group in groups}
    hard_edges: dict[str, set[str]] = {group["group_key"]: set() for group in groups}
    evidence: dict[str, list[dict[str, str]]] = {key: [] for key in edges}
    evidence_omitted: dict[str, int] = {key: 0 for key in edges}
    soft_relation_evidence: dict[tuple[str, str, str], list[dict[str, str]]] = {}
    soft_relation_evidence_omitted: dict[tuple[str, str, str], int] = {}
    hard_relation_evidence: dict[tuple[str, str, str], list[dict[str, str]]] = {}
    hard_relation_evidence_omitted: dict[tuple[str, str, str], int] = {}

    def record_relation(source: str, target: str, item: dict[str, str]) -> None:
        key = (source, target, item["kind"])
        entries = soft_relation_evidence.setdefault(key, [])
        if item not in entries:
            if len(entries) < 16:
                entries.append(item)
            else:
                soft_relation_evidence_omitted[key] = soft_relation_evidence_omitted.get(key, 0) + 1

    def record_hard_relation(source: str, target: str, item: dict[str, str]) -> None:
        key = (source, target, item["kind"])
        entries = hard_relation_evidence.setdefault(key, [])
        if item not in entries:
            if len(entries) < 16:
                entries.append(item)
            else:
                hard_relation_evidence_omitted[key] = hard_relation_evidence_omitted.get(key, 0) + 1

    ambiguous = 0
    unmatched = 0
    incomplete_declaration_imports = 0
    import_observations = 0
    unavailable_scopes = 0
    truncated_scopes = 0
    removed_declarations = 0
    removed_paths = {change["path"] for group in groups for change in group["changes"]
                     if change.get("status") in {"D", "D ", " D", "D?"}}
    removal_edges = 0
    unresolved_removed_imports = 0
    uncertain_candidates: list[dict[str, Any]] = []
    uncertain_candidates_omitted = 0

    def record_unresolved_import(source_group: str, source_path: str, name: str,
                                matches: set[str], *, removal: bool = False,
                                incomplete_declaration_index: bool = False) -> None:
        nonlocal uncertain_candidates_omitted, unresolved_removed_imports, incomplete_declaration_imports
        if removal:
            unresolved_removed_imports += 1
        if incomplete_declaration_index:
            incomplete_declaration_imports += 1
        paths = sorted(matches)
        candidate_groups = sorted({owner[path] for path in paths if path in owner})
        resolution = "ambiguous" if len(paths) > 1 else "unmatched"
        kind = (
            f"incomplete_declaration_index_import_{'removal_' if removal else ''}candidate"
            if incomplete_declaration_index else
            f"{resolution}_{'import_removal' if removal else 'import'}_candidate"
        )
        item = {
            "source_group_key": source_group,
            "source": source_path,
            "import_name": name,
            "kind": kind,
            "candidate_group_keys": candidate_groups[:16],
            "candidate_groups_omitted": max(0, len(candidate_groups) - 16),
            "candidate_paths": paths[:16],
            "candidate_paths_omitted": max(0, len(paths) - 16),
        }
        if len(uncertain_candidates) < 256:
            uncertain_candidates.append(item)
        else:
            uncertain_candidates_omitted += 1
    for group in groups:
        key = group["group_key"]
        for change in group["changes"]:
            path = change["path"]
            suffix = PurePosixPath(path).suffix.lower()
            for atom in change.get("atoms", []):
                semantic = atom.get("semantic", {})
                if semantic.get("status") != "observed":
                    unavailable_scopes += 1
                if semantic.get("imports_truncated") or semantic.get("imports_before_truncated") or semantic.get("declarations_truncated") or semantic.get("declarations_before_truncated"):
                    truncated_scopes += 1
                if semantic.get("status") != "observed":
                    continue
                for name in semantic.get("imports_after", []):
                    import_observations += 1
                    if suffix == ".py":
                        matches = _python_module_paths(path, name, available)
                    elif suffix in {".php", ".ctp"}:
                        matches = declarations.get(name.lower(), set())
                        if not matches:
                            before_matches = old_declarations.get(name.lower(), set())
                            if len(before_matches) == 1:
                                old_path = next(iter(before_matches))
                                if old_path in removed_paths:
                                    matches = before_matches
                                else:
                                    # A renamed or removed declaration in a surviving file
                                    # is not a dependency proof. Surface it for review.
                                    removed_declarations += 1
                                    group["risks"] = sorted(set(group["risks"]) | {"import_candidate_points_to_removed_declaration"})
                    else:
                        matches = _js_module_paths(path, name, available)
                    if suffix in {".php", ".ctp"} and incomplete_declaration_paths:
                        record_unresolved_import(
                            key, path, name, set(matches) | set(incomplete_declaration_paths),
                            incomplete_declaration_index=True,
                        )
                        continue
                    if len(matches) != 1:
                        ambiguous += int(len(matches) > 1)
                        unmatched += int(not matches)
                        record_unresolved_import(key, path, name, matches)
                        continue
                    target = next(iter(matches))
                    other = owner[target]
                    if other == key:
                        continue
                    if target in removed_paths:
                        unresolved_removed_imports += 1
                        group["risks"] = sorted(set(group["risks"]) | {"import_candidate_points_to_removed_path"})
                    edges[key].add(other)
                    hard_python_import = (_hard_python_import(semantic, suffix, provider_removed=target in removed_paths)
                                          and _python_import_path_confirmed(name, target))
                    hard_js_ts_import = _hard_js_ts_import(semantic, suffix, provider_removed=target in removed_paths)
                    hard_import = hard_python_import or hard_js_ts_import
                    if hard_import:
                        hard_edges[key].add(other)
                    item = {
                        "source": path, "target": target,
                        "kind": ("python_ast_import_requires_provider" if hard_python_import else
                                 "js_ts_ast_import_requires_provider" if hard_js_ts_import else "import_candidate"),
                    }
                    if item not in evidence[key]:
                        if len(evidence[key]) < 16:
                            evidence[key].append(item)
                        else:
                            evidence_omitted[key] += 1
                    if hard_import:
                        record_hard_relation(key, other, item)
                    else:
                        record_relation(key, other, item)
                workspace_hashes = semantic.get("workspace_dependency_hashes_after", [])
                if (semantic.get("status") == "observed"
                        and semantic.get("workspace_dependency_hashes_truncated") is False
                        and semantic.get("package_identity_hashes_truncated") is False
                        and isinstance(workspace_hashes, list)):
                    for digest in workspace_hashes:
                        if not isinstance(digest, str):
                            continue
                        package_matches = sorted(
                            (group_key, candidate_path)
                            for group_key, candidate_path in package_providers.get(digest, set())
                            if group_key != key
                        )
                        candidate_groups = sorted({group_key for group_key, _ in package_matches})
                        candidate_paths = sorted({candidate_path for _, candidate_path in package_matches})
                        item = {
                            "source_group_key": key, "source": path,
                            "kind": "workspace_package_dependency_candidate",
                            "candidate_group_keys": candidate_groups[:16],
                            "candidate_groups_omitted": max(0, len(candidate_groups) - 16),
                            "candidate_paths": candidate_paths[:16],
                            "candidate_paths_omitted": max(0, len(candidate_paths) - 16),
                        }
                        if len(uncertain_candidates) < 256:
                            uncertain_candidates.append(item)
                        else:
                            uncertain_candidates_omitted += 1
                semantic = atom.get("semantic", {})
                # For a removed module, consumers must drop their imports
                # before the provider disappears. Only reverse the edge when
                # both sides of the import observation are available, and the
                # file has one observed scope (mixed stages are ambiguous).
                if (len(change.get("atoms", [])) != 1 or semantic.get("status") != "observed"
                        or semantic.get("imports_before_truncated") is not False
                        or semantic.get("imports_truncated") is not False):
                    continue
                removed_imports = set(semantic.get("imports_before", [])) - set(semantic.get("imports_after", []))
                for name in sorted(removed_imports):
                    if suffix in {".php", ".ctp"}:
                        matches = old_declarations.get(name.lower(), set())
                    elif suffix == ".py":
                        matches = _python_module_paths(path, name, available)
                    else:
                        matches = _js_module_paths(path, name, available)
                    if suffix in {".php", ".ctp"} and incomplete_declaration_paths:
                        record_unresolved_import(
                            key, path, name, set(matches) | set(incomplete_declaration_paths),
                            removal=True, incomplete_declaration_index=True,
                        )
                        continue
                    if len(matches) != 1:
                        record_unresolved_import(key, path, name, matches, removal=True)
                        continue
                    target = next(iter(matches))
                    other = owner[target]
                    if target not in removed_paths or other == key:
                        continue
                    hard_python_removal = (suffix == ".py" and semantic.get("method") == "python_ast_v3"
                                           and _python_import_path_confirmed(name, target))
                    hard_js_ts_removal = _hard_js_ts_import(semantic, suffix)
                    hard_removal = hard_python_removal or hard_js_ts_removal
                    if hard_removal:
                        hard_edges[other].add(key)
                    if key not in edges[other]:
                        removal_edges += 1
                    edges[other].add(key)
                    item = {
                        "source": target, "target": path,
                        "kind": ("python_ast_import_removal" if hard_python_removal else
                                 "js_ts_ast_import_removal" if hard_js_ts_removal else "import_removal_candidate"),
                    }
                    if item not in evidence[other]:
                        if len(evidence[other]) < 16:
                            evidence[other].append(item)
                        else:
                            evidence_omitted[other] += 1
                    if hard_removal:
                        record_hard_relation(other, key, {
                            "source": path, "target": target,
                            "kind": "python_ast_import_removal" if hard_python_removal else "js_ts_ast_import_removal",
                        })
                    else:
                        record_relation(other, key, item)
    remaining = {key: set(deps) for key, deps in hard_edges.items()}
    order = []
    order_count = 0
    while remaining:
        ready = sorted(key for key, deps in remaining.items() if not deps)
        if not ready:
            break
        if compact_result:
            order_count += len(ready)
        else:
            order.extend(ready)
        for key in ready:
            del remaining[key]
        for deps in remaining.values():
            deps.difference_update(ready)
    units = _dependency_units(hard_edges)
    membership = {key: unit for unit in units for key in unit}
    for group in groups:
        key = group["group_key"]
        component_keys = membership[key]
        candidates = sorted(edges[key])
        hard_candidates = sorted(hard_edges[key])
        group["dependency_component_keys"] = component_keys[:16] if compact_result else component_keys
        group["dependency_group_candidates"] = candidates[:16] if compact_result else candidates
        group["hard_dependency_group_candidates"] = hard_candidates[:16] if compact_result else hard_candidates
        if compact_result:
            group["dependency_component_keys_omitted"] = max(0, len(component_keys) - 16)
            group["dependency_group_candidates_omitted"] = max(0, len(candidates) - 16)
            group["hard_dependency_group_candidates_omitted"] = max(0, len(hard_candidates) - 16)
        group["dependency_evidence"] = evidence[key]
        group["dependency_evidence_omitted"] = evidence_omitted[key]
        if len(membership[key]) > 1:
            group["risks"] = sorted(set(group["risks"]) | {"dependency_cycle_requires_joint_commit"})
    hard_dependencies = []
    for relation, items in sorted(hard_relation_evidence.items()):
        source, target, relation_kind = relation
        hard_dependencies.append({
            "source_group_key": source,
            "target_group_key": target,
            "kind": _hard_dependency_kind(relation_kind),
            "evidence": items,
            "evidence_omitted": hard_relation_evidence_omitted.get(relation, 0),
        })
    soft_dependencies = []
    for relation, items in sorted(soft_relation_evidence.items()):
        source, target, kind = relation
        soft_dependencies.append({
            "source_group_key": source,
            "target_group_key": target,
            "kind": kind,
            "evidence": items,
            "evidence_omitted": soft_relation_evidence_omitted.get(relation, 0),
        })
    sequence_fields = (
        {"candidate_order_count": order_count, "blocked_group_keys_count": len(remaining),
         "candidate_commit_units_count": len(units)}
        if compact_result else
        {"candidate_order": order, "blocked_group_keys": sorted(remaining), "candidate_commit_units": units}
    )
    return {
        "method": "observed_import_edges_v4",
        "coverage": _dependency_coverage(input_scope, uncertain_candidates,
                                         hard_dependencies[:_MAX_DEPENDENCY_RELATIONS] + soft_dependencies[:_MAX_DEPENDENCY_RELATIONS]),
        "hard_dependencies": hard_dependencies[:_MAX_DEPENDENCY_RELATIONS],
        "hard_dependencies_omitted": max(0, len(hard_dependencies) - _MAX_DEPENDENCY_RELATIONS),
        "soft_dependencies": soft_dependencies[:_MAX_DEPENDENCY_RELATIONS],
        "soft_dependencies_omitted": max(0, len(soft_dependencies) - _MAX_DEPENDENCY_RELATIONS),
        "uncertain_candidates": uncertain_candidates,
        "uncertain_candidates_omitted": uncertain_candidates_omitted,
        **sequence_fields,
        "cyclic_unit_count": sum(len(unit) > 1 for unit in units),
        "ambiguous_import_count": ambiguous,
        "unmatched_import_count": unmatched,
        "incomplete_declaration_index_import_count": incomplete_declaration_imports,
        "observed_import_count": import_observations,
        "unavailable_semantic_scopes": unavailable_scopes,
        "truncated_import_or_declaration_scopes": truncated_scopes,
        "removed_declaration_import_candidates": removed_declarations,
        "removed_import_ordering_edges": removal_edges,
        "unresolved_removed_import_count": unresolved_removed_imports,
        "dependencies_verified": False,
    }


def advance_snapshot_dependency_graph(
    database: Path | str, session_id: str, *, finalization_state: dict[str, Any] | None = None,
    input_scope: str = "git_visible_changes", max_records: int = 64,
) -> dict[str, Any]:
    """Prepare one persisted, bounded graph-index page for the session transaction."""
    if input_scope not in {"git_visible_changes", "selected_paths", "committed_comparison"}:
        raise ValueError("Unsupported dependency input scope")
    from .change_snapshot_sessions import (
        MAX_GRAPH_BATCH_RECORDS, MAX_PAGE_BYTES, MAX_PATH_RECORD_BYTES,
        MAX_REVALIDATION_PAGE_PATHS, count_graph_records, count_path_records,
        read_path_page, verify_runtime_schema,
    )

    if type(max_records) is not int or not 1 <= max_records <= MAX_REVALIDATION_PAGE_PATHS:
        raise ValueError("Git snapshot graph batch limit is invalid")
    # Annotation pages validate the schema on the connection they use for reads.
    annotation_page = (
        isinstance(finalization_state, dict) and finalization_state.get("phase") == "graph_annotations"
    )
    if not annotation_page and not verify_runtime_schema(database):
        raise RuntimeError("Git snapshot dependency database is unavailable or corrupt")
    if finalization_state is None:
        phase_state: dict[str, Any] = {"phase": "graph_index", "cursor": "", "state": {"paths": 0, "input_scope": input_scope}}
    else:
        phase_state = finalization_state
    if (not isinstance(phase_state, dict) or phase_state.get("phase") not in {
            "graph_index", "graph_edges", "graph_scc", "graph_topology", "graph_annotations",
        }
            or not isinstance(phase_state.get("cursor"), str)
            or not isinstance(phase_state.get("state"), dict)):
        raise ValueError("Git snapshot dependency graph state is invalid")

    cursor = phase_state["cursor"]
    state = phase_state["state"]
    if state.get("input_scope") != input_scope:
        raise ValueError("Git snapshot dependency graph input scope changed")
    if phase_state["phase"] == "graph_scc":
        return _advance_snapshot_dependency_scc(database, session_id, phase_state, max_records=max_records)
    if phase_state["phase"] == "graph_topology":
        return _advance_snapshot_dependency_topology(database, session_id, phase_state, max_records=max_records)
    if phase_state["phase"] == "graph_edges":
        return _advance_snapshot_dependency_edges(database, session_id, phase_state, max_records=max_records)
    if phase_state["phase"] == "graph_annotations":
        return _advance_snapshot_dependency_annotations(database, session_id, phase_state, max_records=max_records)
    if type(state.get("paths")) is not int or state["paths"] < 0:
        raise ValueError("Git snapshot dependency graph state is invalid")
    page = read_path_page(database, session_id=session_id, after_path=cursor, limit=max_records)
    if not page:
        if (state["paths"] != count_path_records(database, session_id=session_id)
                or state["paths"] != count_graph_records(database, session_id=session_id, record_type="path_index")):
            raise RuntimeError("Git snapshot dependency graph index is incomplete")
        return {
            "complete": False, "phase": "graph_edges", "graph_records": [],
            "finalization_state": {
                "phase": "graph_edges", "cursor": "",
                "state": {**state, "stats": {key: 0 for key in (
                    "ambiguous", "unmatched", "imports", "unavailable", "truncated",
                    "removed_declarations", "removal_edges", "unresolved_removed",
                )}},
            },
        }

    graph_records: dict[tuple[str, str], dict[str, Any]] = {}
    for record in page:
        cluster = record.get("cluster")
        if not isinstance(cluster, dict) or not isinstance(cluster.get("group_key"), str):
            raise RuntimeError("Git snapshot path record has no finalized group")
        declarations: set[tuple[str, str]] = set()
        removed = False
        incomplete_declarations = False
        for change in cluster.get("changes", []):
            removed = removed or change.get("status") in {"D", "D ", " D", "D?"}
            suffix = PurePosixPath(change["path"]).suffix.lower()
            atoms = change.get("atoms", [])
            if suffix in {".php", ".ctp"} and not atoms:
                incomplete_declarations = True
            for atom in change.get("atoms", []):
                semantic = atom.get("semantic", {})
                if semantic.get("status") == "observed":
                    declarations.update((name.lower(), "after") for name in semantic.get("declarations_after", []))
                    declarations.update((name.lower(), "before") for name in semantic.get("declarations_before", []))
                if (suffix in {".php", ".ctp"}
                        and (semantic.get("status") != "observed"
                             or semantic.get("declarations_truncated") is not False
                             or semantic.get("declarations_before_truncated") is not False)):
                    incomplete_declarations = True
        graph_records[("path_index", record["path"])] = {
            "group_key": cluster["group_key"], "removed": removed,
            "declarations": [{"name": name, "stage": stage} for name, stage in sorted(declarations)],
            "risks": sorted(set(cluster.get("risks", []))),
        }
        graph_records[("dependency_node", cluster["group_key"])] = {}
        if incomplete_declarations:
            graph_records[("incomplete_declaration_scope", record["path"])] = {
                "path": record["path"], "group_key": cluster["group_key"],
            }
            graph_records[("incomplete_declaration_group", cluster["group_key"])] = {}
        path = record["path"]
        suffixes = {path, *(path[index + 1:] for index, char in enumerate(path) if char == "/")}
        for suffix in suffixes:
            digest = hashlib.sha256(suffix.encode("utf-8")).hexdigest()
            graph_records[(f"path_suffix_{digest}", path)] = {
                "path": path, "group_key": cluster["group_key"], "removed": removed, "suffix": suffix,
            }
            graph_records[(f"path_suffix_group_{digest}", cluster["group_key"])] = {"suffix": suffix}
        for name, stage in declarations:
            digest = hashlib.sha256(name.encode("utf-8")).hexdigest()
            graph_records[(f"declaration_{stage}_{digest}", record["path"])] = {
                "name": name, "group_key": cluster["group_key"], "removed": removed,
            }
            graph_records[(f"declaration_group_{stage}_{digest}", cluster["group_key"])] = {"name": name}

    graph_batch = [(kind, key, value) for (kind, key), value in sorted(graph_records.items())]
    graph_batch_bytes = 0
    graph_batch_within_record_budget = True
    for _, _, value in graph_batch:
        record_bytes = len(json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":")).encode("utf-8"))
        graph_batch_bytes += record_bytes
        graph_batch_within_record_budget = graph_batch_within_record_budget and record_bytes <= MAX_PATH_RECORD_BYTES
    if (len(graph_batch) > MAX_GRAPH_BATCH_RECORDS or graph_batch_bytes > MAX_PAGE_BYTES
            or not graph_batch_within_record_budget):
        # Path fanout varies substantially with directory depth and declarations.
        # Retry the same cursor with fewer whole paths; never persist a partial path index.
        if len(page) > 1:
            return advance_snapshot_dependency_graph(
                database, session_id, finalization_state=phase_state, input_scope=input_scope,
                max_records=max(1, len(page) // 2),
            )

    return {
        "complete": False, "phase": "graph_index",
        "graph_records": graph_batch,
        "finalization_state": {
            "phase": "graph_index", "cursor": page[-1]["path"],
            "state": {"paths": state["paths"] + len(page), "input_scope": input_scope},
        },
    }


def resolve_snapshot_dependency_import(
    database: Path | str, *, session_id: str, source_path: str, import_name: str, suffix: str, removal: bool = False,
) -> dict[str, Any]:
    if (not isinstance(source_path, str) or not source_path or not isinstance(import_name, str)
            or not import_name or len(import_name) > 4096 or not isinstance(suffix, str)):
        raise ValueError("invalid Git snapshot dependency import")
    from .change_snapshot_sessions import query_graph_keys, read_graph_record

    def lookup(types: list[str], group_types: list[str]) -> tuple[int, list[str], int, list[str]]:
        if not types:
            return 0, [], 0, []
        matches = query_graph_keys(database, session_id=session_id, record_types=types, limit=17)
        groups = query_graph_keys(database, session_id=session_id, record_types=group_types, limit=17)
        return matches["total"], matches["keys"], groups["total"], groups["keys"]

    if suffix == ".php" or suffix == ".ctp":
        stage = "before" if removal else "after"
        incomplete = query_graph_keys(
            database, session_id=session_id,
            record_types=["incomplete_declaration_scope"], limit=17,
        )
        if incomplete["total"]:
            incomplete_groups = query_graph_keys(
                database, session_id=session_id,
                record_types=["incomplete_declaration_group"], limit=17,
            )
            return {
                "count": incomplete["total"], "paths": incomplete["keys"],
                "group_count": incomplete_groups["total"], "groups": incomplete_groups["keys"], "stage": stage,
                "removed_declaration": False, "incomplete": True,
            }
        digest = hashlib.sha256(import_name.lower().encode("utf-8")).hexdigest()
        types = [f"declaration_{stage}_{digest}"]
        group_types = [f"declaration_group_{stage}_{digest}"]
        count, paths, group_count, groups = lookup(types, group_types)
        removed_declaration = False
        if not count and not removal:
            stage = "before"
            types = [f"declaration_before_{digest}"]
            group_types = [f"declaration_group_before_{digest}"]
            count, paths, group_count, groups = lookup(types, group_types)
            if count == 1:
                candidate = read_graph_record(
                    database, session_id=session_id, record_type=types[0], record_key=paths[0],
                )
                if candidate is not None and not candidate.get("removed"):
                    count, paths, group_count, groups = 0, [], 0, []
                    removed_declaration = True
        return {
            "count": count, "paths": paths, "group_count": group_count, "groups": groups,
            "stage": stage, "removed_declaration": removed_declaration,
        }

    targets: set[str] = set()
    if suffix == ".py":
        if import_name.startswith("."):
            level = len(import_name) - len(import_name.lstrip("."))
            parent = PurePosixPath(source_path).parent
            for _ in range(level - 1):
                if parent == PurePosixPath("."):
                    return {"count": 0, "paths": [], "group_count": 0, "groups": [],
                            "stage": "after", "removed_declaration": False}
                parent = parent.parent
            base = posixpath.normpath(posixpath.join(parent.as_posix(), import_name[level:].replace(".", "/")))
            targets.update((base + ".py", posixpath.join(base, "__init__.py")))
        else:
            tail = import_name.replace(".", "/")
            targets.update((tail + ".py", tail + "/__init__.py"))
    else:
        if not import_name.startswith("."):
            return {"count": 0, "paths": [], "group_count": 0, "groups": [],
                    "stage": "after", "removed_declaration": False}
        base = posixpath.normpath(posixpath.join(posixpath.dirname(source_path), import_name))
        if base.startswith("../") or base == ".." or base.startswith("/"):
            return {"count": 0, "paths": [], "group_count": 0, "groups": [],
                    "stage": "after", "removed_declaration": False}
        extensions = (".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".mts", ".cts", ".vue", ".svelte")
        targets.add(base)
        targets.update(base + ext for ext in extensions)
        targets.update(base + "/index" + ext for ext in extensions)
        for emitted, source_extensions in ((".js", (".ts", ".tsx")), (".mjs", (".mts",)), (".cjs", (".cts",))):
            if base.endswith(emitted):
                targets.update(base[:-len(emitted)] + ext for ext in source_extensions)

    digests = sorted({hashlib.sha256(target.encode("utf-8")).hexdigest() for target in targets})
    count, paths, group_count, groups = lookup(
        [f"path_suffix_{digest}" for digest in digests],
        [f"path_suffix_group_{digest}" for digest in digests],
    )
    return {
        "count": count, "paths": paths, "group_count": group_count, "groups": groups,
        "stage": "after", "removed_declaration": False,
    }


def _advance_snapshot_dependency_edges(
    database: Path | str, session_id: str, phase_state: dict[str, Any], *, max_records: int,
) -> dict[str, Any]:
    from .change_snapshot_sessions import count_graph_records, read_graph_record, read_graph_records, read_path_record

    state = phase_state["state"]
    stats = state.get("stats")
    stat_keys = (
        "ambiguous", "unmatched", "imports", "unavailable", "truncated",
        "removed_declarations", "removal_edges", "unresolved_removed",
    )
    if (not isinstance(stats, dict)
            or any(type(stats.get(key)) is not int or stats[key] < 0 for key in stat_keys)):
        raise ValueError("Git snapshot dependency graph counters are invalid")
    edge_paths = state.get("edge_paths", 0)
    if type(edge_paths) is not int or edge_paths < 0:
        raise ValueError("Git snapshot dependency edge cursor is invalid")
    graph_records: dict[tuple[str, str], dict[str, Any]] = {}

    def identity(*parts: str) -> str:
        return json.dumps(parts, ensure_ascii=True, separators=(",", ":"))

    page = read_graph_records(
        database, session_id=session_id, record_type="path_index",
        after_key=phase_state["cursor"], limit=max_records,
    )
    if not page:
        if edge_paths != count_graph_records(database, session_id=session_id, record_type="path_index"):
            raise RuntimeError("Git snapshot dependency edge resolution is incomplete")
        if not state.get("workspace_package_scan_done", False):
            dependencies = read_graph_records(
                database, session_id=session_id, record_type="workspace_package_dependency",
                after_key=state.get("workspace_package_after", ""), limit=max_records,
            )
            for dependency in dependencies:
                digest, source_group, source_path = (
                    dependency.get("digest"), dependency.get("source_group_key"), dependency.get("source"),
                )
                if (not isinstance(digest, str) or not isinstance(source_group, str)
                        or not isinstance(source_path, str)):
                    raise RuntimeError("Git snapshot workspace package dependency is corrupt")
                provider_type = f"workspace_package_provider_{digest}"
                provider_count = count_graph_records(
                    database, session_id=session_id, record_type=provider_type,
                )
                providers = read_graph_records(
                    database, session_id=session_id, record_type=provider_type,
                    limit=min(max_records, provider_count) if provider_count else 1,
                )
                matches: set[tuple[str, str]] = set()
                for provider in providers:
                    provider_group, provider_path = provider.get("group_key"), provider.get("path")
                    if (isinstance(provider_group, str) and isinstance(provider_path, str)
                            and provider_group != source_group):
                        matches.add((provider_group, provider_path))
                candidate_groups = sorted({group for group, _ in matches})
                candidate_paths = sorted({path for _, path in matches})
                candidate_kind = "workspace_package_dependency_candidate"
                value = {
                    "source_group_key": source_group, "source": source_path,
                    "kind": candidate_kind,
                    "candidate_group_keys": candidate_groups[:16],
                    "candidate_groups_omitted": max(0, provider_count - len(candidate_groups)),
                    "candidate_paths": candidate_paths[:16],
                    "candidate_paths_omitted": max(0, provider_count - len(candidate_paths)),
                }
                identity_key = hashlib.sha256(identity(source_group, source_path, digest).encode("ascii")).hexdigest()
                order_key = identity(source_path, source_group, identity_key, candidate_kind)
                graph_records[("uncertain_candidate", identity_key)] = value
                graph_records[("uncertain_candidate_order", order_key)] = value
            if dependencies:
                next_state = {**state, "workspace_package_after": dependencies[-1]["key"]}
                return {
                    "complete": False, "phase": "graph_edges",
                    "graph_records": [(kind, key, value) for (kind, key), value in sorted(graph_records.items())],
                    "finalization_state": {"phase": "graph_edges", "cursor": phase_state["cursor"], "state": next_state},
                }
            state = {**state, "workspace_package_scan_done": True}
        scc_state = {
            **state, "scc_subphase": "forward", "root_after": "", "stack_top": 0,
            "stack_next_seq": 0, "finish_count": 0, "reverse_index": -1,
            "component_id": 0, "component_member_count": 0, "cyclic_unit_count": 0,
        }
        return {
            "complete": False, "phase": "graph_scc", "graph_records": [],
            "finalization_state": {"phase": "graph_scc", "cursor": "", "state": scc_state},
        }

    def add_evidence(group_key: str, item: dict[str, str]) -> None:
        key = hashlib.sha256(identity(group_key, item["source"], item["target"], item["kind"]).encode("ascii")).hexdigest()
        graph_records[("dependency_evidence", key)] = {"group_key": group_key, "item": item}
        group_type = f"dependency_evidence_group_{hashlib.sha256(group_key.encode('utf-8')).hexdigest()}"
        graph_records[(group_type, key)] = {"item": item}

    def add_risk(group_key: str, risk: str) -> None:
        key = hashlib.sha256(identity(group_key, risk).encode("ascii")).hexdigest()
        graph_records[("dependency_risk", key)] = {"group_key": group_key, "risk": risk}
        group_type = f"dependency_risk_group_{hashlib.sha256(group_key.encode('utf-8')).hexdigest()}"
        graph_records[(group_type, risk)] = {}

    def add_relation(severity: str, source: str, target: str, kind: str, item: dict[str, str]) -> None:
        key = hashlib.sha256(identity(severity, source, target, kind, item["source"], item["target"]).encode("ascii")).hexdigest()
        relation_key = json.dumps([source, target, kind], ensure_ascii=True, separators=(",", ":"))
        relation_type = f"dependency_relation_items_{severity}_{hashlib.sha256(relation_key.encode('ascii')).hexdigest()}"
        item_key = hashlib.sha256(json.dumps(item, sort_keys=True, separators=(",", ":")).encode("ascii")).hexdigest()
        graph_records[(f"dependency_relation_{severity}", key)] = {
            "source_group_key": source, "target_group_key": target,
            "kind": kind, "evidence": [item],
        }
        graph_records[(f"dependency_relation_group_{severity}", relation_key)] = {
            "source_group_key": source, "target_group_key": target, "kind": kind,
        }
        graph_records[(relation_type, item_key)] = {"item": item}

    def add_edge(source: str, target: str) -> bool:
        key = identity(source, target)
        exists = (("dependency_edge", key) in graph_records
                  or read_graph_record(database, session_id=session_id,
                                       record_type="dependency_edge", record_key=key) is not None)
        value = {
            "source_group_key": source, "target_group_key": target,
        }
        graph_records[("dependency_edge", key)] = value
        source_type = hashlib.sha256(source.encode("utf-8")).hexdigest()
        target_type = hashlib.sha256(target.encode("utf-8")).hexdigest()
        graph_records[(f"dependency_edge_out_{source_type}", target)] = value
        graph_records[(f"dependency_edge_in_{target_type}", source)] = value
        return not exists

    def add_hard_edge(source: str, target: str) -> None:
        key = identity(source, target)
        value = {"source_group_key": source, "target_group_key": target}
        graph_records[("dependency_hard_edge", key)] = value
        source_type = hashlib.sha256(source.encode("utf-8")).hexdigest()
        target_type = hashlib.sha256(target.encode("utf-8")).hexdigest()
        graph_records[(f"dependency_hard_edge_out_{source_type}", target)] = value
        graph_records[(f"dependency_hard_edge_in_{target_type}", source)] = value

    def unresolved(group_key: str, path: str, name: str, match: dict[str, Any], *, removal: bool) -> None:
        resolution = "ambiguous" if match["count"] > 1 else "unmatched"
        stats["unresolved_removed"] += int(removal)
        if not match.get("incomplete"):
            stats[resolution] += 1
        value = {
            "source_group_key": group_key, "source": path, "import_name": name,
            "kind": (
                f"incomplete_declaration_index_import_{'removal_' if removal else ''}candidate"
                if match.get("incomplete") else
                f"{resolution}_{'import_removal' if removal else 'import'}_candidate"
            ),
            "candidate_group_keys": match["groups"][:16],
            "candidate_groups_omitted": max(0, match["group_count"] - 16),
            "candidate_paths": match["paths"][:16],
            "candidate_paths_omitted": max(0, match["count"] - 16),
        }
        key = hashlib.sha256(identity(group_key, path, name, str(removal)).encode("ascii")).hexdigest()
        if match.get("incomplete"):
            graph_records[("incomplete_declaration_import", key)] = {}
        graph_records[("uncertain_candidate", key)] = value
        order_key = json.dumps([path, group_key, name, value["kind"]], ensure_ascii=True, separators=(",", ":"))
        graph_records[("uncertain_candidate_order", order_key)] = value

    for indexed in page:
        path = indexed.get("key")
        group_key = indexed.get("group_key")
        if not isinstance(path, str) or not isinstance(group_key, str):
            raise RuntimeError("Git snapshot dependency path index is corrupt")
        path_record = read_path_record(database, session_id=session_id, path=path)
        cluster = path_record.get("cluster") if isinstance(path_record, dict) else None
        if not isinstance(cluster, dict) or cluster.get("group_key") != group_key:
            raise RuntimeError("Git snapshot dependency index no longer matches its stored path")
        facts = []
        for change in cluster.get("changes", []):
            for atom in change.get("atoms", []):
                semantic = atom.get("semantic", {})
                if (semantic.get("status") == "observed"
                        and semantic.get("package_identity_hashes_truncated") is False):
                    for digest in semantic.get("package_identity_hashes_after", []):
                        if isinstance(digest, str) and len(digest) == 64:
                            record_type = f"workspace_package_provider_{digest}"
                            record_key = hashlib.sha256(identity(group_key, change["path"]).encode("ascii")).hexdigest()
                            graph_records[(record_type, record_key)] = {
                                "group_key": group_key, "path": change["path"],
                            }
                if (semantic.get("status") == "observed"
                        and semantic.get("workspace_dependency_hashes_truncated") is False
                        and isinstance(semantic.get("workspace_dependency_hashes_after"), list)):
                    for digest in semantic["workspace_dependency_hashes_after"]:
                        if isinstance(digest, str) and len(digest) == 64:
                            record_key = hashlib.sha256(identity(group_key, change["path"], digest).encode("ascii")).hexdigest()
                            graph_records[("workspace_package_dependency", record_key)] = {
                                "digest": digest, "source_group_key": group_key, "source": change["path"],
                            }
                facts.append({
                    "path": change["path"], "status": semantic.get("status"),
                    "method": semantic.get("method"),
                    "imports_before": semantic.get("imports_before", []),
                    "imports_after": semantic.get("imports_after", []),
                    "imports_before_truncated": semantic.get("imports_before_truncated"),
                    "imports_truncated": semantic.get("imports_truncated"),
                    "imports_ast_complete": semantic.get("imports_ast_complete"),
                    "declarations_before_truncated": semantic.get("declarations_before_truncated"),
                    "declarations_truncated": semantic.get("declarations_truncated"),
                })
        suffix = PurePosixPath(path).suffix.lower()
        for fact in facts:
            if not isinstance(fact, dict) or not isinstance(fact.get("path"), str):
                raise RuntimeError("Git snapshot dependency facts are corrupt")
            if fact.get("status") != "observed":
                stats["unavailable"] += 1
            if any(fact.get(key) for key in (
                "imports_truncated", "imports_before_truncated",
                "declarations_truncated", "declarations_before_truncated",
            )):
                stats["truncated"] += 1
            imports_after = fact.get("imports_after", [])
            if not isinstance(imports_after, list) or any(not isinstance(name, str) for name in imports_after):
                raise RuntimeError("Git snapshot dependency imports are corrupt")
            if fact.get("status") != "observed":
                continue
            for name in imports_after:
                stats["imports"] += 1
                match = resolve_snapshot_dependency_import(
                    database, session_id=session_id, source_path=fact["path"],
                    import_name=name, suffix=suffix,
                )
                if match["removed_declaration"]:
                    stats["removed_declarations"] += 1
                    add_risk(group_key, "import_candidate_points_to_removed_declaration")
                    continue
                if match.get("incomplete"):
                    unresolved(group_key, fact["path"], name, match, removal=False)
                    continue
                if match["count"] != 1:
                    unresolved(group_key, fact["path"], name, match, removal=False)
                    continue
                target_path = match["paths"][0]
                target = read_graph_record(
                    database, session_id=session_id, record_type="path_index", record_key=target_path,
                )
                if target is None or target.get("group_key") not in match["groups"]:
                    raise RuntimeError("Git snapshot dependency index does not match its path record")
                target_group = target["group_key"]
                if target_group == group_key:
                    continue
                if target.get("removed"):
                    stats["unresolved_removed"] += 1
                    add_risk(group_key, "import_candidate_points_to_removed_path")
                add_edge(group_key, target_group)
                hard_python_import = (_hard_python_import(fact, suffix, provider_removed=target.get("removed") is True)
                                      and _python_import_path_confirmed(name, target_path))
                hard_js_ts_import = _hard_js_ts_import(fact, suffix, provider_removed=target.get("removed") is True)
                hard_import = hard_python_import or hard_js_ts_import
                if hard_import:
                    add_hard_edge(group_key, target_group)
                kind = ("python_ast_import_requires_provider" if hard_python_import else
                        "js_ts_ast_import_requires_provider" if hard_js_ts_import else "import_candidate")
                item = {"source": fact["path"], "target": target_path, "kind": kind}
                add_evidence(group_key, item)
                add_relation("hard" if hard_import else "soft", group_key, target_group, kind, item)

        if len(facts) != 1:
            continue
        fact = facts[0]
        if (fact.get("status") != "observed" or fact.get("imports_before_truncated") is not False
                or fact.get("imports_truncated") is not False):
            continue
        before, after = fact.get("imports_before", []), fact.get("imports_after", [])
        if (not isinstance(before, list) or not isinstance(after, list)
                or any(not isinstance(name, str) for name in (*before, *after))):
            raise RuntimeError("Git snapshot dependency removal facts are corrupt")
        for name in sorted(set(before) - set(after)):
            match = resolve_snapshot_dependency_import(
                database, session_id=session_id, source_path=fact["path"],
                import_name=name, suffix=suffix, removal=True,
            )
            if match.get("incomplete"):
                unresolved(group_key, fact["path"], name, match, removal=True)
                continue
            if match["count"] != 1:
                unresolved(group_key, fact["path"], name, match, removal=True)
                continue
            target_path = match["paths"][0]
            target = read_graph_record(
                database, session_id=session_id, record_type="path_index", record_key=target_path,
            )
            if target is None or target.get("group_key") not in match["groups"]:
                raise RuntimeError("Git snapshot dependency index does not match its path record")
            if not target.get("removed") or target["group_key"] == group_key:
                continue
            target_group = target["group_key"]
            hard_python = (suffix == ".py" and fact.get("method") == "python_ast_v3"
                           and _python_import_path_confirmed(name, target_path))
            hard_js_ts = _hard_js_ts_import(fact, suffix)
            hard = hard_python or hard_js_ts
            if hard:
                add_hard_edge(target_group, group_key)
            kind = ("python_ast_import_removal" if hard_python else
                    "js_ts_ast_import_removal" if hard_js_ts else "import_removal_candidate")
            item = {"source": target_path, "target": fact["path"], "kind": kind}
            if add_edge(target_group, group_key):
                stats["removal_edges"] += 1
            add_evidence(target_group, item)
            relation_item = (
                {"source": fact["path"], "target": target_path, "kind": kind} if hard else item
            )
            add_relation("hard" if hard else "soft", target_group, group_key, kind, relation_item)

    next_state = {**state, "stats": stats, "edge_paths": edge_paths + len(page)}
    return {
        "complete": False, "phase": "graph_edges",
        "graph_records": [(kind, key, value) for (kind, key), value in sorted(graph_records.items())],
        "finalization_state": {
            "phase": "graph_edges", "cursor": page[-1]["key"], "state": next_state,
        },
    }


def _advance_snapshot_dependency_scc(
    database: Path | str, session_id: str, phase_state: dict[str, Any], *, max_records: int,
) -> dict[str, Any]:
    from .change_snapshot_sessions import read_graph_record, read_graph_records

    state = dict(phase_state["state"])
    subphase = state.get("scc_subphase", "forward")
    if subphase not in {"forward", "reverse"}:
        raise ValueError("Git snapshot SCC phase is invalid")
    integer_keys = (
        "stack_top", "stack_next_seq", "finish_count", "component_id",
        "component_member_count", "cyclic_unit_count",
    )
    for key in integer_keys:
        value = state.get(key, 0)
        if type(value) is not int or value < 0:
            raise ValueError("Git snapshot SCC cursor is invalid")
        state[key] = value
    reverse_index = state.get("reverse_index", -1)
    if type(reverse_index) is not int or reverse_index < -1:
        raise ValueError("Git snapshot SCC reverse cursor is invalid")
    root_after = state.get("root_after", "")
    if not isinstance(root_after, str):
        raise ValueError("Git snapshot SCC root cursor is invalid")

    def seq_key(sequence: int) -> str:
        return f"{sequence:020d}"

    records: dict[tuple[str, str], dict[str, Any]] = {}

    def put(record_type: str, key: str, value: dict[str, Any]) -> None:
        records[(record_type, key)] = value

    def get_record(record_type: str, key: str) -> dict[str, Any] | None:
        value = records.get((record_type, key))
        if value is not None:
            return {**value, "key": key}
        stored: dict[str, Any] | None = read_graph_record(database, session_id=session_id, record_type=record_type, record_key=key)
        return stored

    def get_records(record_type: str, *, after_key: str = "", limit: int) -> list[dict[str, Any]]:
        page = {
            item["key"]: item for item in read_graph_records(
                database, session_id=session_id, record_type=record_type, after_key=after_key, limit=limit,
            )
        }
        page.update({
            key: {**value, "key": key} for (kind, key), value in records.items()
            if kind == record_type and key > after_key
        })
        return [page[key] for key in sorted(page)[:limit]]

    def push(node: str) -> None:
        previous = state["stack_top"]
        state["stack_next_seq"] += 1
        state["stack_top"] = state["stack_next_seq"]
        put("graph_dfs_stack", seq_key(state["stack_top"]), {
            "node": node, "after": "", "previous": previous,
        })

    budget = max_records
    next_phase = "graph_scc"
    while budget:
        if state["stack_top"] == 0:
            if subphase == "forward":
                roots = get_records("dependency_node", after_key=root_after, limit=1)
                if not roots:
                    subphase = "reverse"
                    reverse_index = state["finish_count"] - 1
                    break
                root = roots[0]["key"]
                root_after = root
                if get_record("graph_visited", root) is None:
                    put("graph_visited", root, {})
                    push(root)
                budget -= 1
                continue

            if reverse_index < 0:
                next_phase = "graph_topology"
                break
            finish = get_record("graph_finish", seq_key(reverse_index))
            if finish is None or not isinstance(finish.get("group_key"), str):
                raise RuntimeError("Git snapshot SCC finish order is incomplete")
            reverse_index -= 1
            root = finish["group_key"]
            if get_record("graph_membership", root) is not None:
                budget -= 1
                continue
            state["component_id"] += 1
            state["component_member_count"] = 1
            component_key = f"component:{state['component_id']:020d}"
            put("graph_membership", root, {
                "component_id": state["component_id"], "component_key": component_key,
            })
            put(f"graph_component_member_{state['component_id']:020d}", root, {})
            push(root)
            budget -= 1
            continue

        frame_key = seq_key(state["stack_top"])
        frame = get_record("graph_dfs_stack", frame_key)
        if (frame is None or not isinstance(frame.get("node"), str)
                or not isinstance(frame.get("after"), str)
                or type(frame.get("previous")) is not int):
            raise RuntimeError("Git snapshot SCC traversal stack is corrupt")
        node = frame["node"]
        direction = "out" if subphase == "forward" else "in"
        edge_type = f"dependency_hard_edge_{direction}_{hashlib.sha256(node.encode('utf-8')).hexdigest()}"
        adjacent = get_records(edge_type, after_key=frame["after"], limit=1)
        if not adjacent:
            state["stack_top"] = frame["previous"]
            if subphase == "forward":
                put("graph_finish", seq_key(state["finish_count"]), {"group_key": node})
                state["finish_count"] += 1
            elif state["stack_top"] == 0:
                component_key = f"component:{state['component_id']:020d}"
                put("graph_component", component_key, {
                    "component_id": state["component_id"],
                    "member_count": state["component_member_count"],
                })
                state["cyclic_unit_count"] += int(state["component_member_count"] > 1)
                state["component_member_count"] = 0
            budget -= 1
            continue

        edge = adjacent[0]
        child = edge.get("target_group_key") if subphase == "forward" else edge.get("source_group_key")
        if not isinstance(child, str):
            raise RuntimeError("Git snapshot dependency adjacency is corrupt")
        frame["after"] = edge["key"]
        put("graph_dfs_stack", frame_key, frame)
        visited_type = "graph_visited" if subphase == "forward" else "graph_membership"
        if get_record(visited_type, child) is None:
            if subphase == "forward":
                put("graph_visited", child, {})
            else:
                parent_membership = get_record("graph_membership", node)
                if parent_membership is None:
                    raise RuntimeError("Git snapshot SCC component membership is missing")
                component_id = parent_membership["component_id"]
                put("graph_membership", child, {
                    "component_id": component_id, "component_key": parent_membership["component_key"],
                })
                put(f"graph_component_member_{component_id:020d}", child, {})
                state["component_member_count"] += 1
            push(child)
        budget -= 1

    state["scc_subphase"] = subphase
    state["root_after"] = root_after
    state["reverse_index"] = reverse_index
    if next_phase == "graph_topology":
        state = {**state, "topology_subphase": "component_edges", "component_edge_cursor": "",
                 "component_cursor": "", "topology_wave": 0, "topology_cursor": "",
                 "component_edge_count": 0, "topology_active_component": "", "topology_member_cursor": "",
                 "topology_in_edge_cursor": "", "topology_order_count": 0,
                 "topology_order_position": 0}
        root_after = ""
    return {
        "complete": False, "phase": next_phase,
        "graph_records": [(kind, key, value) for (kind, key), value in sorted(records.items())],
        "finalization_state": {
            "phase": next_phase, "cursor": root_after,
            "state": state,
        },
    }


def _advance_snapshot_dependency_topology(
    database: Path | str, session_id: str, phase_state: dict[str, Any], *, max_records: int,
) -> dict[str, Any]:
    from .change_snapshot_sessions import count_graph_records, read_graph_record, read_graph_records

    state = dict(phase_state["state"])
    subphase = state.get("topology_subphase", "component_edges")
    if subphase not in {"component_edges", "component_counts", "order"}:
        raise ValueError("Git snapshot topology phase is invalid")
    records: dict[tuple[str, str], dict[str, Any]] = {}

    def put(kind: str, key: str, value: dict[str, Any]) -> None:
        records[(kind, key)] = value

    def get_record(kind: str, key: str) -> dict[str, Any] | None:
        value = records.get((kind, key))
        if value is not None:
            return {**value, "key": key}
        stored: dict[str, Any] | None = read_graph_record(database, session_id=session_id, record_type=kind, record_key=key)
        return stored

    def get_records(kind: str, *, after_key: str = "", limit: int) -> list[dict[str, Any]]:
        page = {
            item["key"]: item for item in read_graph_records(
                database, session_id=session_id, record_type=kind, after_key=after_key, limit=limit,
            )
        }
        page.update({
            key: {**value, "key": key} for (record_kind, key), value in records.items()
            if record_kind == kind and key > after_key
        })
        return [page[key] for key in sorted(page)[:limit]]

    def component_id(value: Any) -> int:
        if type(value) is not int or value < 1:
            raise RuntimeError("Git snapshot dependency component is corrupt")
        return value

    cursor = phase_state["cursor"]
    next_phase = "graph_topology"
    if subphase == "component_edges":
        page_size = max(1, min(max_records // 3, 170))
        edges = read_graph_records(
            database, session_id=session_id, record_type="dependency_hard_edge",
            after_key=cursor, limit=page_size,
        )
        if not edges:
            if state.get("component_edge_count", 0) != count_graph_records(
                    database, session_id=session_id, record_type="dependency_hard_edge"):
                raise RuntimeError("Git snapshot dependency component edges are incomplete")
            state.update(topology_subphase="component_counts", component_cursor="")
            cursor = ""
        else:
            for edge in edges:
                source, target = edge.get("source_group_key"), edge.get("target_group_key")
                if not isinstance(source, str) or not isinstance(target, str):
                    raise RuntimeError("Git snapshot dependency edge is corrupt")
                source_membership = read_graph_record(
                    database, session_id=session_id, record_type="graph_membership", record_key=source,
                )
                target_membership = read_graph_record(
                    database, session_id=session_id, record_type="graph_membership", record_key=target,
                )
                if source_membership is None or target_membership is None:
                    raise RuntimeError("Git snapshot dependency component membership is incomplete")
                source_id = component_id(source_membership.get("component_id"))
                target_id = component_id(target_membership.get("component_id"))
                if source_id != target_id:
                    source_key, target_key = f"{source_id:020d}", f"{target_id:020d}"
                    value = {"source_component_id": source_id, "target_component_id": target_id}
                    put("graph_component_edge", f"{source_key}:{target_key}", value)
                    put(f"graph_component_edge_out_{source_key}", target_key, value)
                    put(f"graph_component_edge_in_{target_key}", source_key, value)
            state["component_edge_count"] = state.get("component_edge_count", 0) + len(edges)
            cursor = edges[-1]["key"]
    elif subphase == "component_counts":
        components = read_graph_records(
            database, session_id=session_id, record_type="graph_component",
            after_key=state.get("component_cursor", ""), limit=max_records,
        )
        if not components:
            state.update(topology_subphase="order", topology_wave=0, topology_cursor="")
            cursor = ""
        else:
            for component in components:
                component_key = component["key"]
                cid = component_id(component.get("component_id"))
                member_type = f"graph_component_member_{cid:020d}"
                first_member = read_graph_records(
                    database, session_id=session_id, record_type=member_type, limit=1,
                )
                if not first_member:
                    raise RuntimeError("Git snapshot dependency component is empty")
                outgoing_type = f"graph_component_edge_out_{cid:020d}"
                count = count_graph_records(database, session_id=session_id, record_type=outgoing_type)
                component["dependency_count"] = count
                component["min_group_key"] = first_member[0]["key"]
                put("graph_component", component_key, {k: v for k, v in component.items() if k != "key"})
                if count == 0:
                    put("graph_topology_ready_0", first_member[0]["key"], {"component_id": cid})
                state["component_cursor"] = component_key
                cursor = component_key
    else:
        wave = state.get("topology_wave", 0)
        if type(wave) is not int or wave < 0:
            raise ValueError("Git snapshot topology wave is invalid")
        ready_type = f"graph_topology_ready_{wave}"
        budget = max_records
        while budget:
            active = state.get("topology_active_component", 0)
            if not active:
                ready = get_records(
                    ready_type, after_key=state.get("topology_cursor", ""), limit=1,
                )
                if not ready:
                    next_ready = get_records(f"graph_topology_ready_{wave + 1}", limit=1)
                    if next_ready:
                        wave += 1
                        state.update(topology_wave=wave, topology_cursor="")
                        ready_type = f"graph_topology_ready_{wave}"
                        continue
                    if count_graph_records(database, session_id=session_id, record_type="graph_component") == state.get("topology_order_count", 0):
                        next_phase = "graph_annotations"
                        break
                    raise RuntimeError("Git snapshot dependency topology is incomplete")
                active = component_id(ready[0].get("component_id"))
                state.update(topology_active_component=active, topology_cursor=ready[0]["key"],
                             topology_member_cursor="", topology_in_edge_cursor="")
                active_component = get_record("graph_component", f"component:{active:020d}")
                if active_component is None:
                    raise RuntimeError("Git snapshot topology component is missing")
                unit_key = f"{state.get('topology_order_count', 0):020d}"
                put("candidate_unit", unit_key, {
                    "component_id": active, "member_count": active_component["member_count"],
                })
                state["topology_order_count"] = state.get("topology_order_count", 0) + 1
                budget -= 1
                continue

            cid = component_id(active)
            member_page = get_records(
                f"graph_component_member_{cid:020d}",
                after_key=state.get("topology_member_cursor", ""), limit=1,
            )
            if member_page:
                position = state.get("topology_order_position", 0)
                if type(position) is not int or position < 0:
                    raise ValueError("Git snapshot topology order cursor is invalid")
                put("candidate_order", f"{position:020d}", {"group_key": member_page[0]["key"]})
                state["topology_order_position"] = position + 1
                state["topology_member_cursor"] = member_page[0]["key"]
                budget -= 1
                continue

            in_edges = get_records(
                f"graph_component_edge_in_{cid:020d}",
                after_key=state.get("topology_in_edge_cursor", ""), limit=1,
            )
            if in_edges:
                source_id = component_id(in_edges[0].get("source_component_id"))
                dependent_key = f"component:{source_id:020d}"
                dependent = get_record("graph_component", dependent_key)
                if dependent is None or type(dependent.get("dependency_count")) is not int:
                    raise RuntimeError("Git snapshot topology dependency count is corrupt")
                remaining = dependent["dependency_count"] - 1
                if remaining < 0:
                    raise RuntimeError("Git snapshot topology dependency count underflow")
                dependent["dependency_count"] = remaining
                put("graph_component", dependent_key, {k: v for k, v in dependent.items() if k != "key"})
                if remaining == 0:
                    put(f"graph_topology_ready_{wave + 1}", dependent["min_group_key"],
                        {"component_id": source_id})
                state["topology_in_edge_cursor"] = in_edges[0]["key"]
                budget -= 1
                continue

            state.update(topology_active_component=0, topology_member_cursor="", topology_in_edge_cursor="")
    return {
        "complete": False, "phase": next_phase,
        "graph_records": [(kind, key, value) for (kind, key), value in sorted(records.items())],
        "finalization_state": {"phase": next_phase, "cursor": cursor, "state": state},
    }


def _advance_snapshot_dependency_annotations(
    database: Path | str, session_id: str, phase_state: dict[str, Any], *, max_records: int,
) -> dict[str, Any]:
    from .change_snapshot_sessions import (
        MAX_REVALIDATION_PAGE_PATHS, _connect, count_graph_records, read_graph_record,
        read_graph_records, read_path_record, store_path_records,
    )

    state = phase_state["state"]
    stats = state.get("stats")
    stat_names = (
        "ambiguous", "unmatched", "imports", "unavailable", "truncated",
        "removed_declarations", "removal_edges", "unresolved_removed",
    )
    if (not isinstance(stats, dict)
            or any(type(stats.get(name)) is not int or stats[name] < 0 for name in stat_names)):
        raise ValueError("Git snapshot dependency graph counters are invalid")
    annotated = []
    with closing(_connect(database)) as read_db:
        page = read_graph_records(
            database, session_id=session_id, record_type="path_index",
            after_key=phase_state["cursor"], limit=max_records, connection=read_db,
        )
        for indexed in page:
            path, group_key = indexed["key"], indexed.get("group_key")
            if not isinstance(group_key, str):
                raise RuntimeError("Git snapshot dependency path index is corrupt")
            record = read_path_record(database, session_id=session_id, path=path, connection=read_db)
            if not isinstance(record, dict):
                raise RuntimeError("Git snapshot dependency path index no longer matches its stored path")
            cluster = record.get("cluster")
            if not isinstance(cluster, dict) or cluster.get("group_key") != group_key:
                raise RuntimeError("Git snapshot dependency path index no longer matches its stored path")
            membership = read_graph_record(
                database, session_id=session_id, record_type="graph_membership", record_key=group_key,
                connection=read_db,
            )
            if membership is None or type(membership.get("component_id")) is not int:
                raise RuntimeError("Git snapshot dependency component membership is incomplete")
            component_id = membership["component_id"]
            component_key = f"component:{component_id:020d}"
            component = read_graph_record(
                database, session_id=session_id, record_type="graph_component", record_key=component_key,
                connection=read_db,
            )
            if component is None or type(component.get("member_count")) is not int:
                raise RuntimeError("Git snapshot dependency component is incomplete")
            member_type = f"graph_component_member_{component_id:020d}"
            members = read_graph_records(
                database, session_id=session_id, record_type=member_type,
                limit=min(17, MAX_REVALIDATION_PAGE_PATHS), connection=read_db,
            )
            edge_type = f"dependency_edge_out_{hashlib.sha256(group_key.encode('utf-8')).hexdigest()}"
            candidates = read_graph_records(
                database, session_id=session_id, record_type=edge_type,
                limit=min(17, MAX_REVALIDATION_PAGE_PATHS), connection=read_db,
            )
            hard_edge_type = f"dependency_hard_edge_out_{hashlib.sha256(group_key.encode('utf-8')).hexdigest()}"
            hard_candidates = read_graph_records(
                database, session_id=session_id, record_type=hard_edge_type,
                limit=min(17, MAX_REVALIDATION_PAGE_PATHS), connection=read_db,
            )
            evidence_type = f"dependency_evidence_group_{hashlib.sha256(group_key.encode('utf-8')).hexdigest()}"
            evidence = read_graph_records(
                database, session_id=session_id, record_type=evidence_type,
                limit=min(17, MAX_REVALIDATION_PAGE_PATHS), connection=read_db,
            )
            risk_type = f"dependency_risk_group_{hashlib.sha256(group_key.encode('utf-8')).hexdigest()}"
            risks = read_graph_records(
                database, session_id=session_id, record_type=risk_type,
                limit=MAX_REVALIDATION_PAGE_PATHS, connection=read_db,
            )
            cluster.update(
                dependency_component_keys=[item["key"] for item in members[:16]],
                dependency_component_keys_omitted=max(0, component["member_count"] - 16),
                dependency_group_candidates=[item["key"] for item in candidates[:16]],
                dependency_group_candidates_omitted=max(0, count_graph_records(
                    database, session_id=session_id, record_type=edge_type, connection=read_db,
                ) - 16),
                hard_dependency_group_candidates=[item["key"] for item in hard_candidates[:16]],
                hard_dependency_group_candidates_omitted=max(0, count_graph_records(
                    database, session_id=session_id, record_type=hard_edge_type, connection=read_db,
                ) - 16),
                dependency_evidence=[item["item"] for item in evidence[:16]],
                dependency_evidence_omitted=max(0, count_graph_records(
                    database, session_id=session_id, record_type=evidence_type, connection=read_db,
                ) - 16),
                risks=sorted(set(indexed.get("risks", [])) | {item["key"] for item in risks}),
            )
            if component["member_count"] > 1:
                cluster["risks"] = sorted(set(cluster["risks"]) | {"dependency_cycle_requires_joint_commit"})
            for change in cluster.get("changes", []):
                for atom in change.get("atoms", []):
                    annotate_hunks(atom)
            record["cluster"] = cluster
            annotated.append(record)
    if page:
        store_path_records(database, session_id=session_id, records=annotated)
        return {
            "complete": False, "phase": "graph_annotations", "graph_records": [],
            "finalization_state": {
                "phase": "graph_annotations", "cursor": page[-1]["key"], "state": dict(state),
            },
        }

    def relations(severity: str) -> tuple[list[dict[str, Any]], int]:
        group_type = f"dependency_relation_group_{severity}"
        count = count_graph_records(database, session_id=session_id, record_type=group_type)
        groups = read_graph_records(
            database, session_id=session_id, record_type=group_type,
            limit=min(64, MAX_REVALIDATION_PAGE_PATHS),
        )
        output = []
        for group in groups:
            source, target, kind = group.get("source_group_key"), group.get("target_group_key"), group.get("kind")
            if not isinstance(source, str) or not isinstance(target, str) or not isinstance(kind, str):
                raise RuntimeError("Git snapshot dependency relation is corrupt")
            relation_key = json.dumps([source, target, kind], ensure_ascii=True, separators=(",", ":"))
            item_type = f"dependency_relation_items_{severity}_{hashlib.sha256(relation_key.encode('ascii')).hexdigest()}"
            total = count_graph_records(database, session_id=session_id, record_type=item_type)
            items = read_graph_records(
                database, session_id=session_id, record_type=item_type,
                limit=min(16, MAX_REVALIDATION_PAGE_PATHS),
            )
            evidence = sorted((item["item"] for item in items), key=lambda item: (
                item.get("source", ""), item.get("target", ""), item.get("kind", ""),
            ))
            output.append({
                "source_group_key": source, "target_group_key": target,
                "kind": _hard_dependency_kind(kind) if severity == "hard" else kind,
                "evidence": evidence, "evidence_omitted": max(0, total - 16),
            })
        return output, max(0, count - 64)

    hard, hard_omitted = relations("hard")
    soft, soft_omitted = relations("soft")
    uncertain_count = count_graph_records(
        database, session_id=session_id, record_type="uncertain_candidate_order",
    )
    uncertain_records: list[dict[str, Any]] = []
    uncertain_cursor = ""
    while len(uncertain_records) < 256:
        page = read_graph_records(
            database, session_id=session_id, record_type="uncertain_candidate_order",
            after_key=uncertain_cursor,
            limit=min(64, MAX_REVALIDATION_PAGE_PATHS, 256 - len(uncertain_records)),
        )
        if not page:
            break
        uncertain_records.extend(page)
        uncertain_cursor = page[-1]["key"]
    uncertain = [{key: value for key, value in item.items() if key != "key"} for item in uncertain_records]
    plan = {
        "method": "observed_import_edges_v4",
        "coverage": _dependency_coverage(state["input_scope"], uncertain, hard + soft),
        "hard_dependencies": hard, "hard_dependencies_omitted": hard_omitted,
        "soft_dependencies": soft, "soft_dependencies_omitted": soft_omitted,
        "uncertain_candidates": uncertain, "uncertain_candidates_omitted": max(0, uncertain_count - 256),
        "candidate_order_count": count_graph_records(database, session_id=session_id, record_type="candidate_order"),
        "blocked_group_keys_count": 0,
        "candidate_commit_units_count": count_graph_records(database, session_id=session_id, record_type="graph_component"),
        "cyclic_unit_count": state.get("cyclic_unit_count", 0),
        "ambiguous_import_count": stats["ambiguous"], "unmatched_import_count": stats["unmatched"],
        "incomplete_declaration_index_import_count": count_graph_records(
            database, session_id=session_id, record_type="incomplete_declaration_import",
        ),
        "observed_import_count": stats["imports"], "unavailable_semantic_scopes": stats["unavailable"],
        "truncated_import_or_declaration_scopes": stats["truncated"],
        "removed_declaration_import_candidates": stats["removed_declarations"],
        "removed_import_ordering_edges": stats["removal_edges"],
        "unresolved_removed_import_count": stats["unresolved_removed"],
        "dependencies_verified": False, "group_details_available": True,
        "group_details_mode": "details",
    }
    return {
        "complete": True, "phase": "complete", "dependency_plan": plan,
        "graph_records": [], "finalization_state": None,
    }
