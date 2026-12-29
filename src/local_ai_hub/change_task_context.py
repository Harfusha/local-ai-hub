"""Root-scoped task and verification candidates for a change plan."""
from __future__ import annotations

from pathlib import Path, PurePosixPath
from sqlite3 import Error as SqliteError
from typing import Any

from .agent_task_models import _task_matches_scope
from .change_python_bindings import annotate_python_import_evidence

_MAX_TASKS = 8
_MAX_ASSOCIATION_CANDIDATES = 16
_MAX_CONFIGURATION_FACTS = 2048
_MAX_CONFIGURATION_GROUPS_PER_KEY = 32
_MAX_CONFIGURATION_RELATIONS = 4096
_MAX_DEPENDENCY_RELATIONS = 64
_MAX_CHANGED_TEST_PATHS = 2048
_MAX_CHANGED_TEST_RELATIONS = 4096
_MANIFEST_LOCKFILES = {
    "Cargo.toml": ("Cargo.lock",),
    "Gemfile": ("Gemfile.lock",),
    "Pipfile": ("Pipfile.lock",),
    "composer.json": ("composer.lock",),
    "deno.json": ("deno.lock",),
    "deno.jsonc": ("deno.lock",),
    "go.mod": ("go.sum",),
    "mix.exs": ("mix.lock",),
    "package.json": ("package-lock.json", "npm-shrinkwrap.json", "pnpm-lock.yaml", "yarn.lock", "bun.lock", "bun.lockb"),
    "pubspec.yaml": ("pubspec.lock",),
    "pyproject.toml": ("pdm.lock", "poetry.lock", "uv.lock"),
}
_BUILD_ROOT_MARKERS = {"CMakeLists.txt", "meson.build", "BUILD", "BUILD.bazel", "WORKSPACE", "WORKSPACE.bazel"}


def scoped_tasks(store: Any, root: str, task_id: str = "") -> tuple[list[Any], bool]:
    if store is None:
        if task_id:
            raise ValueError("Scoped task store unavailable")
        return [], False
    if task_id:
        task = store.get(task_id)
        if task is None or not _task_matches_scope(task, root, task_id, require_current_snapshot=False):
            raise ValueError("Scoped task not found")
        return [task], False
    # This read presents verification freshness against the current sources.
    # An older source snapshot must remain visible as stale evidence; it grants
    # no mutation authority. Project and worktree identity remain mandatory.
    page = store.list_tasks(
        status=None, limit=_MAX_TASKS + 1, repo_root=root, require_current_snapshot=False,
    )
    tasks = [task for task in page.tasks if _task_matches_scope(task, root, require_current_snapshot=False)]
    return tasks[:_MAX_TASKS], len(tasks) > _MAX_TASKS or bool(getattr(page, "has_more", False))


def current_task_revision(services: Any, root: str) -> str:
    tracker = getattr(services, "repo_state", None)
    fingerprint = getattr(tracker, "fingerprint", None)
    if not callable(fingerprint):
        return ""
    try:
        result = fingerprint(root, force=True)
    except Exception:
        return ""
    if not isinstance(result, dict) or result.get("success") is False or result.get("degraded") or result.get("stale"):
        return ""
    revision = result.get("fingerprint")
    return revision if isinstance(revision, str) and revision and len(revision) <= 512 else ""


def _affected_paths(task: Any, root: str) -> set[str]:
    paths = set()
    for raw in task.checkpoint.affected_paths[:256]:
        try:
            path = Path(raw)
            if path.is_absolute():
                path = path.relative_to(root)
            relative = PurePosixPath(path.as_posix())
            if relative.is_absolute() or ".." in relative.parts or not relative.parts:
                continue
            paths.add(relative.as_posix())
        except (TypeError, ValueError):
            continue
    return paths


def _record_candidate_edge_class(dependency_plan: dict[str, Any], edge_class: str) -> None:
    coverage = dependency_plan.get("coverage")
    if not isinstance(coverage, dict):
        return
    candidate_only = coverage.get("candidate_only_edge_classes", [])
    candidate_only = candidate_only if isinstance(candidate_only, list) else []
    if edge_class not in candidate_only:
        candidate_only.append(edge_class)
    coverage["candidate_only_edge_classes"] = sorted(candidate_only)
    unmodeled = coverage.get("unmodeled_edge_classes")
    if isinstance(unmodeled, list):
        coverage["unmodeled_edge_classes"] = [item for item in unmodeled if item != edge_class]


def _record_observed_edge_class(
    dependency_plan: dict[str, Any], edge_class: str, *, unmodeled_class: str | None = None,
) -> None:
    coverage = dependency_plan.get("coverage")
    if not isinstance(coverage, dict):
        return
    observed = coverage.get("observed_edge_classes", [])
    observed = observed if isinstance(observed, list) else []
    if edge_class not in observed:
        observed.append(edge_class)
    coverage["observed_edge_classes"] = sorted(observed)
    candidate_only = coverage.get("candidate_only_edge_classes")
    if isinstance(candidate_only, list):
        coverage["candidate_only_edge_classes"] = [item for item in candidate_only if item != (unmodeled_class or edge_class)]
    unmodeled = coverage.get("unmodeled_edge_classes")
    if isinstance(unmodeled, list):
        coverage["unmodeled_edge_classes"] = [item for item in unmodeled if item != (unmodeled_class or edge_class)]


def _manifest_lockfile_candidates(result: dict[str, Any]) -> tuple[list[dict[str, Any]], int]:
    groups_by_path: dict[str, str] = {}
    for group in result.get("clusters", []):
        if not isinstance(group, dict) or not isinstance(group.get("group_key"), str):
            continue
        for path in group.get("files", []):
            if not isinstance(path, str) or not path or "\\" in path or ":" in path:
                continue
            parsed = PurePosixPath(path)
            if parsed.is_absolute() or any(part in {"", ".", ".."} for part in path.split("/")):
                continue
            groups_by_path[path] = group["group_key"]

    pairs = set()
    for manifest_path, manifest_group in groups_by_path.items():
        manifest = PurePosixPath(manifest_path)
        for lockfile in _MANIFEST_LOCKFILES.get(manifest.name, ()):
            lock_path = (manifest.parent / lockfile).as_posix()
            lock_group = groups_by_path.get(lock_path)
            if lock_group and lock_group != manifest_group:
                pairs.add((tuple(sorted((manifest_group, lock_group))), tuple(sorted((manifest_path, lock_path)))))
    ordered_pairs = sorted(pairs)
    candidates = [{
        "group_keys": list(group_keys),
        "paths": list(paths),
        "kind": "manifest_lockfile_pair_candidate",
        "certainty": "uncertain_candidate",
        "ordering_applied": False,
    } for group_keys, paths in ordered_pairs[:_MAX_ASSOCIATION_CANDIDATES]]
    return candidates, max(0, len(ordered_pairs) - len(candidates))


def _project_convention_candidates(result: dict[str, Any]) -> tuple[list[dict[str, Any]], int, bool]:
    # shortcut: infer package/build scope from changed markers only, upgrade when indexed ownership is available.
    groups_by_path: dict[str, str] = {}
    path_count = 0
    scan_truncated = False
    for group in result.get("clusters", []):
        if not isinstance(group, dict) or not isinstance(group.get("group_key"), str):
            continue
        for path in group.get("files", []):
            if path_count == _MAX_CHANGED_TEST_PATHS:
                scan_truncated = True
                break
            path_count += 1
            if (not isinstance(path, str) or not path or "\\" in path or ":" in path
                    or path.startswith("/") or any(part in {"", ".", ".."} for part in path.split("/"))):
                continue
            groups_by_path[path] = group["group_key"]
        if scan_truncated:
            break

    marker_names = set(_MANIFEST_LOCKFILES) | _BUILD_ROOT_MARKERS
    marker_names.update(lockfile for lockfiles in _MANIFEST_LOCKFILES.values() for lockfile in lockfiles)
    markers = [
        (
            "" if PurePosixPath(path).parent.as_posix() == "." else PurePosixPath(path).parent.as_posix(),
            path,
            group_key,
            "package_root_convention_candidate" if PurePosixPath(path).name in _MANIFEST_LOCKFILES else "build_root_convention_candidate",
        )
        for path, group_key in groups_by_path.items()
        if PurePosixPath(path).name in _MANIFEST_LOCKFILES or PurePosixPath(path).name in _BUILD_ROOT_MARKERS
    ]
    pairs = set()
    for path, target_group in groups_by_path.items():
        if PurePosixPath(path).name in marker_names:
            continue
        roots = [root for root, _, _, _ in markers if not root or path.startswith(root + "/")]
        if not roots:
            continue
        root = max(roots, key=len)
        for marker_root, marker_path, marker_group, kind in markers:
            if marker_root != root or marker_group == target_group:
                continue
            pairs.add((marker_group, target_group, root, marker_path, path, kind))

    ordered = sorted(pairs)
    candidates = [{
        "source_group_key": marker_group,
        "target_group_key": target_group,
        "project_root": root or ".",
        "marker_path": marker_path,
        "related_path": path,
        "kind": kind,
        "certainty": "uncertain_candidate",
        "ordering_applied": False,
    } for marker_group, target_group, root, marker_path, path, kind in ordered[:_MAX_ASSOCIATION_CANDIDATES]]
    return candidates, max(0, len(ordered) - len(candidates)), scan_truncated


def _migration_candidates(result: dict[str, Any]) -> tuple[list[dict[str, Any]], int]:
    directories: dict[str, list[tuple[int, str, str]]] = {}
    for group in result.get("clusters", []):
        if not isinstance(group, dict) or not isinstance(group.get("group_key"), str) or not group["group_key"]:
            continue
        for path in group.get("files", []):
            if not isinstance(path, str) or not path or "\\" in path or ":" in path:
                continue
            parsed = PurePosixPath(path)
            if (parsed.is_absolute() or any(part in {"", ".", ".."} for part in path.split("/"))
                    or not {part.casefold() for part in parsed.parts[:-1]} & {"migration", "migrations", "versions"}):
                continue
            stem = parsed.stem
            prefix = stem.split("_", 1)[0].split("-", 1)[0]
            if prefix[:1].casefold() == "v":
                prefix = prefix[1:]
            if not prefix.isdecimal() or len(prefix) > 18:
                continue
            directories.setdefault(parsed.parent.as_posix(), []).append((int(prefix), path, group["group_key"]))

    pairs = set()
    for migrations in directories.values():
        versions: dict[int, list[tuple[str, str]]] = {}
        for version, path, group_key in migrations:
            versions.setdefault(version, []).append((path, group_key))
        ordered = sorted(versions.items())
        for (source_version, source_rows), (target_version, target_rows) in zip(ordered, ordered[1:]):
            if len(source_rows) != 1 or len(target_rows) != 1 or target_version <= source_version:
                continue
            source_path, source_group = source_rows[0]
            target_path, target_group = target_rows[0]
            if source_group != target_group:
                pairs.add((source_version, target_version, source_path, target_path, source_group, target_group))

    ordered_pairs = sorted(pairs)
    candidates = [{
        "source_group_key": source_group,
        "target_group_key": target_group,
        "source_path": source_path,
        "target_path": target_path,
        "kind": "migration_sequence_candidate",
        "certainty": "uncertain_candidate",
        "ordering_applied": False,
    } for _, _, source_path, target_path, source_group, target_group in ordered_pairs[:_MAX_ASSOCIATION_CANDIDATES]]
    return candidates, max(0, len(ordered_pairs) - len(candidates))


def _documentation_candidates(result: dict[str, Any]) -> tuple[list[dict[str, Any]], int, int]:
    groups_by_path: dict[str, str] = {}
    for group in result.get("clusters", []):
        if not isinstance(group, dict) or not isinstance(group.get("group_key"), str) or not group["group_key"]:
            continue
        for path in group.get("files", []):
            if (isinstance(path, str) and path and "\\" not in path and ":" not in path
                    and not path.startswith("/") and all(part not in {"", ".", ".."} for part in path.split("/"))):
                groups_by_path[path] = group["group_key"]

    relations = set()
    reference_paths_omitted = 0
    for group in result.get("clusters", []):
        if not isinstance(group, dict):
            continue
        source_group = group.get("group_key")
        changes = group.get("changes", [])
        for change in changes if isinstance(changes, list) else []:
            source_path = change.get("path") if isinstance(change, dict) else None
            if not isinstance(source_path, str) or groups_by_path.get(source_path) != source_group:
                continue
            if PurePosixPath(source_path).suffix.lower() not in {".md", ".markdown", ".mdx"}:
                continue
            atoms = change.get("atoms", [])
            for atom in atoms if isinstance(atoms, list) else []:
                refs = atom.get("documentation_references") if isinstance(atom, dict) else None
                if not isinstance(refs, dict):
                    continue
                for state in ("added", "removed"):
                    omitted = refs.get(f"{state}_omitted", 0)
                    if type(omitted) is int and omitted > 0:
                        reference_paths_omitted += omitted
                    targets = refs.get(state, [])
                    for target_path in targets[:_MAX_ASSOCIATION_CANDIDATES] if isinstance(targets, list) else []:
                        if (not isinstance(target_path, str) or not target_path or "\\" in target_path
                                or ":" in target_path or target_path.startswith("/")
                                or any(part in {"", ".", ".."} for part in target_path.split("/"))):
                            continue
                        target_group = groups_by_path.get(target_path)
                        if not target_group or target_group == source_group:
                            continue
                        relations.add((source_group, target_group, source_path, target_path, state))

    ordered = sorted(relations)
    candidates = [{
        "source_group_key": source_group,
        "target_group_key": target_group,
        "source_path": source_path,
        "target_path": target_path,
        "reference_state": state,
        "kind": "documentation_link_candidate",
        "certainty": "uncertain_candidate",
        "ordering_applied": False,
    } for source_group, target_group, source_path, target_path, state in ordered[:_MAX_ASSOCIATION_CANDIDATES]]
    return candidates, max(0, len(ordered) - len(candidates)), reference_paths_omitted


def _configuration_relations(result: dict[str, Any]) -> dict[str, Any]:
    locations_by_role: dict[str, dict[str, set[tuple[str, str]]]] = {
        "config_key_definition": {}, "config_key_reference": {},
    }
    fact_count = 0
    scan_truncated = False
    for group in result.get("clusters", []):
        if not isinstance(group, dict) or not isinstance(group.get("group_key"), str) or not group["group_key"]:
            continue
        group_key = group["group_key"]
        for change in group.get("changes", []):
            path = change.get("path") if isinstance(change, dict) else None
            if not isinstance(path, str) or not path or "\\" in path or ":" in path or path.startswith("/"):
                continue
            if any(part in {"", ".", ".."} for part in path.split("/")):
                continue
            atoms = change.get("atoms", []) if isinstance(change, dict) else []
            for atom in atoms if isinstance(atoms, list) else []:
                semantic = atom.get("semantic", {}) if isinstance(atom, dict) else {}
                symbols = semantic.get("symbols", []) if isinstance(semantic, dict) else []
                for fact in symbols if isinstance(symbols, list) else []:
                    if fact_count == _MAX_CONFIGURATION_FACTS:
                        scan_truncated = True
                        break
                    fact_count += 1
                    if (isinstance(fact, dict) and fact.get("fact_kind") in locations_by_role
                            and isinstance(fact.get("symbol"), str) and fact["symbol"]):
                        by_key = locations_by_role[fact["fact_kind"]]
                        locations = by_key.setdefault(fact["symbol"], set())
                        location = (group_key, path)
                        if location in locations or len(locations) < _MAX_CONFIGURATION_GROUPS_PER_KEY:
                            locations.add(location)
                        else:
                            scan_truncated = True
                if scan_truncated and fact_count == _MAX_CONFIGURATION_FACTS:
                    break
            if scan_truncated and fact_count == _MAX_CONFIGURATION_FACTS:
                break
        if scan_truncated and fact_count == _MAX_CONFIGURATION_FACTS:
            break

    soft_evidence: dict[tuple[str, str], set[tuple[str, str]]] = {}
    candidate_keys: dict[tuple[str, str], set[str]] = {}
    relation_scan_truncated = False
    for key in sorted(locations_by_role["config_key_definition"].keys()
                      & locations_by_role["config_key_reference"].keys()):
        definitions = sorted(locations_by_role["config_key_definition"][key])
        references = sorted(locations_by_role["config_key_reference"][key])
        if len(definitions) == 1:
            source_group, source_path = definitions[0]
            for target_group, target_path in references:
                if source_group == target_group:
                    continue
                pair = (source_group, target_group)
                if pair not in soft_evidence and len(soft_evidence) + len(candidate_keys) == _MAX_CONFIGURATION_RELATIONS:
                    relation_scan_truncated = True
                    break
                soft_evidence.setdefault(pair, set()).add((source_path, target_path))
        else:
            source_groups = {group for group, _ in definitions}
            target_groups = {group for group, _ in references}
            for source_group in sorted(source_groups):
                for target_group in sorted(target_groups):
                    if source_group == target_group:
                        continue
                    pair = (source_group, target_group)
                    if pair not in candidate_keys and len(soft_evidence) + len(candidate_keys) == _MAX_CONFIGURATION_RELATIONS:
                        relation_scan_truncated = True
                        break
                    candidate_keys.setdefault(pair, set()).add(key)
                if relation_scan_truncated:
                    break
        if relation_scan_truncated:
            break

    ordered_soft = sorted(soft_evidence.items())
    soft_dependencies = [{
        "source_group_key": source_group,
        "target_group_key": target_group,
        "kind": "configuration_key_reference",
        "evidence": [{"source": source_path, "target": target_path, "kind": "configuration_key_reference"}
                     for source_path, target_path in sorted(locations)[:16]],
        "evidence_omitted": max(0, len(locations) - 16),
    } for (source_group, target_group), locations in ordered_soft[:_MAX_DEPENDENCY_RELATIONS]]
    soft_omitted = max(0, len(ordered_soft) - len(soft_dependencies))
    ordered_candidates = sorted(candidate_keys.items())
    candidates = [{
        "source_group_key": source_group,
        "target_group_key": target_group,
        "matched_key_count": len(keys),
        "kind": "ambiguous_configuration_reference_candidate",
        "certainty": "uncertain_candidate",
        "ordering_applied": False,
    } for (source_group, target_group), keys in ordered_candidates[:_MAX_ASSOCIATION_CANDIDATES]]
    return {
        "soft_dependencies": soft_dependencies,
        "soft_dependencies_omitted": soft_omitted,
        "candidates": candidates,
        "candidates_omitted": max(0, len(ordered_candidates) - len(candidates)),
        "scan_truncated": scan_truncated or relation_scan_truncated,
    }


def _changed_test_candidates(result: dict[str, Any]) -> tuple[list[dict[str, Any]], int, bool]:
    tests: dict[str, list[tuple[str, str]]] = {}
    implementations: dict[str, list[tuple[str, str]]] = {}
    test_directories = {"test", "tests", "spec", "specs", "__tests__"}
    path_count = 0
    scan_truncated = False
    for group in result.get("clusters", []):
        if not isinstance(group, dict):
            continue
        group_key = group.get("group_key")
        if not isinstance(group_key, str) or not group_key:
            continue
        for path in group.get("files", []):
            if path_count == _MAX_CHANGED_TEST_PATHS:
                scan_truncated = True
                break
            path_count += 1
            if not isinstance(path, str) or not path or "\\" in path or ":" in path:
                continue
            parsed = PurePosixPath(path)
            if parsed.is_absolute() or any(part in {"", ".", ".."} for part in path.split("/")):
                continue
            stem = parsed.stem.casefold()
            parts = {part.casefold() for part in parsed.parts[:-1]}
            is_test = bool(parts & test_directories)
            if stem.startswith("test_"):
                stem, is_test = stem[5:], True
            for suffix in (".test", ".spec", "_test", "_spec"):
                if stem.endswith(suffix):
                    stem, is_test = stem[:-len(suffix)], True
                    break
            if not stem:
                continue
            target = tests if is_test else implementations
            target.setdefault(stem, []).append((path, group_key))
        if scan_truncated:
            break

    relations = set()
    for stem in tests.keys() & implementations.keys():
        for test_path, test_group in tests[stem]:
            for source_path, source_group in implementations[stem]:
                if test_group != source_group:
                    relation = (source_group, test_group, source_path, test_path)
                    if relation not in relations:
                        if len(relations) == _MAX_CHANGED_TEST_RELATIONS:
                            scan_truncated = True
                            break
                        relations.add(relation)
            if scan_truncated and len(relations) == _MAX_CHANGED_TEST_RELATIONS:
                break
        if scan_truncated and len(relations) == _MAX_CHANGED_TEST_RELATIONS:
            break
    ordered = sorted(relations)
    candidates = [{
        "source_group_key": source_group,
        "target_group_key": test_group,
        "source_path": source_path,
        "target_path": test_path,
        "kind": "changed_test_name_candidate",
        "certainty": "uncertain_candidate",
        "ordering_applied": False,
    } for source_group, test_group, source_path, test_path in ordered[:_MAX_ASSOCIATION_CANDIDATES]]
    return candidates, max(0, len(ordered) - len(candidates)), scan_truncated


def task_verification_candidates(services: Any, task: Any, revision: str) -> dict[str, Any]:
    store = getattr(services, "verification_store", None)
    output: dict[str, Any] = {
        "task_id": task.task_id,
        "verification_scope": "whole_worktree_task_only",
        "commit_verified": False,
        "status": "unknown",
        "current_receipt_count": 0,
    }
    if store is None or not revision:
        return output
    result = store.completion(task.task_id, current_revision=revision)
    satisfied = set(result.satisfied_criteria)
    accepted = [
        receipt for receipt in result.receipts
        if receipt.passed and receipt.repository_revision == revision
        and receipt.criterion in satisfied
    ]
    criteria = sorted(set(result.satisfied_criteria) | set(result.unsatisfied_criteria) | set(result.stale_criteria))
    latest = {receipt.criterion: receipt for receipt in result.receipts}
    states = []
    for criterion in criteria[:8]:
        receipt = latest.get(criterion)
        if criterion in satisfied:
            status = "verified"
        elif criterion in result.stale_criteria:
            status = "stale"
        elif receipt is not None and not receipt.passed:
            status = "failed"
        elif criterion in result.unsatisfied_criteria:
            status = "needs_review"
        else:
            status = "unknown"
        states.append({
            "criterion": criterion, "status": status,
            "receipt_ids": [receipt.receipt_id] if receipt is not None else [],
        })
    output.update({
        "status": "task_completion_current" if result.complete else "task_completion_incomplete",
        "satisfied_count": len(satisfied),
        "unsatisfied_count": len(result.unsatisfied_criteria),
        "stale_count": len(result.stale_criteria),
        "acceptance_criteria": states,
        "acceptance_criteria_omitted": max(0, len(criteria) - len(states)),
        "current_receipt_count": len(accepted),
        "receipt_ids": [receipt.receipt_id for receipt in accepted[:8]],
        "receipt_ids_omitted": max(0, len(accepted) - 8),
    })
    return output


def attach_task_context(
    services: Any, result: dict[str, Any], tasks: list[Any], root: str,
    *, revision_before: str, truncated: bool,
) -> None:
    """Associate exact checkpoint paths, without inferring ownership or commit proof."""
    if result.get("success") is not True:
        return
    groups = result.get("clusters", [])
    revision_after = current_task_revision(services, root) if tasks else ""
    revision = revision_after if revision_after and revision_after == revision_before else ""
    linked: dict[str, dict[str, Any]] = {}
    paths_by_task = [(task, _affected_paths(task, root)) for task in tasks]
    for group in groups:
        files = set(group.get("files", []))
        matches = []
        for task, paths in paths_by_task:
            overlap = files & paths
            if not overlap:
                continue
            if task.task_id not in linked:
                linked[task.task_id] = task_verification_candidates(services, task, revision)
            matches.append({
                "task_id": task.task_id,
                "goal": str(task.contract.goal).replace("\r", " ").replace("\n", " ")[:160],
                "matching_path_count": len(overlap),
                "association": "checkpoint_path_overlap",
                "verification": linked[task.task_id],
            })
        group["task_candidates"] = matches[:4]
        group["task_candidates_omitted"] = max(0, len(matches) - 4)
    # Avoid returning a current verification claim if the task revision changed
    # while reading receipts. Existing Agent OS completion remains authoritative.
    if linked and revision and current_task_revision(services, root) != revision:
        for group in groups:
            for match in group.get("task_candidates", []):
                match["verification"] = {
                    "task_id": match["task_id"], "verification_scope": "whole_worktree_task_only",
                    "status": "revision_changed", "commit_verified": False, "current_receipt_count": 0,
                }
        revision = ""
    dependency_plan = result.get("dependency_plan")
    if isinstance(dependency_plan, dict):
        groups_by_task: dict[str, set[str]] = {}
        for group in groups:
            group_key = group.get("group_key")
            if not isinstance(group_key, str) or not group_key:
                continue
            for candidate in group.get("task_candidates", []):
                task_id = candidate.get("task_id") if isinstance(candidate, dict) else None
                if isinstance(task_id, str) and task_id:
                    groups_by_task.setdefault(task_id, set()).add(group_key)
        possible_relations = sum(len(group_keys) * (len(group_keys) - 1) // 2 for group_keys in groups_by_task.values())
        relations = []
        for task_id, group_keys in sorted(groups_by_task.items()):
            ordered_keys = sorted(group_keys)
            for index, source in enumerate(ordered_keys):
                for target in ordered_keys[index + 1:]:
                    if len(relations) == _MAX_ASSOCIATION_CANDIDATES:
                        break
                    relations.append({
                        "source_group_key": source,
                        "target_group_key": target,
                        "kind": "shared_task_association_candidate",
                        "certainty": "uncertain_candidate",
                        "ordering_applied": False,
                        "evidence": [{"task_id": task_id, "association": "checkpoint_path_overlap"}],
                    })
                if len(relations) == _MAX_ASSOCIATION_CANDIDATES:
                    break
            if len(relations) == _MAX_ASSOCIATION_CANDIDATES:
                break
        dependency_plan["uncertain_relations"] = relations
        dependency_plan["uncertain_relations_omitted"] = max(0, possible_relations - len(relations))
        if relations:
            _record_candidate_edge_class(dependency_plan, "task_associations")
    result["task_context"] = {
        "tasks_considered": len(tasks),
        "tasks_truncated": truncated,
        "linked_task_count": len(linked),
        "current_revision_observed": bool(revision),
        "scope": "checkpoint_path_overlap_only",
        "commit_receipt_reuse_authorized": False,
    }


def _removed_symbol_references(index: Any, result: dict[str, Any], root: str, paths: list[str]) -> dict[str, Any]:
    """Find name-only consumer hints for declarations absent from the current index."""
    output: dict[str, Any] = {
        "status": "unavailable", "complete": False, "certainty": "uncertain_candidate",
        "freshness": "not_checked", "ordering_applied": False, "candidates": [],
        "omitted": 0, "scan_truncated": False,
    }
    lookup = getattr(index, "find_referencing_symbols", None)
    if not callable(lookup):
        return output
    declaration_kinds = {
        "php_class", "php_trait", "php_interface", "php_enum", "php_function",
        "ts_class", "ts_interface", "ts_type", "ts_function", "ts_enum", "ts_const",
        "react_component", "react_hook", "async_function",
    }
    declarations: set[tuple[str, str]] = set()
    scanned = 0
    for group in result.get("clusters", []):
        if not isinstance(group, dict):
            continue
        for change in group.get("changes", []):
            if not isinstance(change, dict) or change.get("path") not in paths:
                continue
            for atom in change.get("atoms", []):
                if not isinstance(atom, dict) or not isinstance(atom.get("semantic"), dict):
                    continue
                semantic = atom["semantic"]
                output["scan_truncated"] |= semantic.get("symbols_truncated") is True
                symbols = semantic.get("symbols", [])
                for symbol in symbols if isinstance(symbols, list) else []:
                    scanned += 1
                    if scanned > _MAX_CONFIGURATION_FACTS:
                        output["scan_truncated"] = True
                        break
                    if not isinstance(symbol, dict):
                        continue
                    # Python's AST summary contains definitions with source ranges,
                    # rather than the fact_kind used by other language summaries.
                    before_range = symbol.get("before_range")
                    python_definition = (
                        semantic.get("method") == "python_ast_v3"
                        and isinstance(before_range, list) and len(before_range) == 2
                        and all(type(line) is int and line > 0 for line in before_range)
                        and before_range[0] <= before_range[1]
                    )
                    if not python_definition and symbol.get("fact_kind") not in declaration_kinds:
                        continue
                    types = symbol.get("types", [])
                    name = symbol.get("symbol")
                    if (python_definition and isinstance(types, list)
                            and ("renamed" in types or "moved" in types)
                            and isinstance(symbol.get("previous_symbol"), str)):
                        name = symbol["previous_symbol"]
                        removed = True
                    else:
                        removed = isinstance(types, list) and "removed" in types
                    if (removed and isinstance(name, str)
                            and len(name) <= 80 and all(part.isidentifier() for part in name.split("."))):
                        declarations.add((change["path"], name))
                if scanned > _MAX_CONFIGURATION_FACTS:
                    break
            if scanned > _MAX_CONFIGURATION_FACTS:
                break
        if scanned > _MAX_CONFIGURATION_FACTS:
            break
    output["status"] = "observed_name_candidates"
    names = sorted({name.rsplit(".", 1)[-1] for _, name in declarations})
    output["scan_truncated"] |= len(names) > 8
    candidates: set[tuple[str, str, str, int, str]] = set()
    failed = False
    for name in names[:8]:
        try:
            response = lookup(root, name)
        except (OSError, ValueError, RuntimeError, SqliteError):
            failed = True
            continue
        if not isinstance(response, dict) or response.get("success") is not True:
            failed = True
            continue
        references = response.get("references")
        if not isinstance(references, list):
            failed = True
            continue
        output["scan_truncated"] |= (
            len(references) > 100 or response.get("has_more") is True or response.get("truncated") is True
        )
        for ref in references[:100]:
            if not isinstance(ref, dict) or ref.get("symbol") != name:
                continue
            path, line, kind = ref.get("path"), ref.get("line"), ref.get("kind")
            if (not isinstance(path, str) or not 0 < len(path) <= 512 or path in paths
                    or "\\" in path or ":" in path or any(ord(c) < 32 for c in path)
                    or any(part in {"", ".", ".."} for part in path.split("/"))
                    or type(line) is not int or line < 1 or not isinstance(kind, str)):
                continue
            for source, declared in declarations:
                if declared.rsplit(".", 1)[-1] == name:
                    candidates.add((source, declared, path, line, kind[:80]))
    ordered = sorted(candidates)
    output["candidates"] = [
        {"source_path": source, "symbol": name, "consumer_path": path, "line": line,
         "kind": kind, "reason": "reference_name_match"}
        for source, name, path, line, kind in ordered[:_MAX_ASSOCIATION_CANDIDATES]
    ]
    annotate_python_import_evidence(root, output["candidates"])
    output["omitted"] = max(0, len(ordered) - _MAX_ASSOCIATION_CANDIDATES)
    if failed:
        output["status"] = "partial_lookup_failure"
    return output


def attach_index_impact(services: Any, result: dict[str, Any], root: str) -> None:
    """Offer bounded indexed consumer/test hints, not fresh dependency proof."""
    if result.get("success") is not True:
        return
    dependency_plan = result.get("dependency_plan")
    if isinstance(dependency_plan, dict):
        dependency_plan["removed_symbol_reference_candidates"] = _removed_symbol_references(None, result, root, [])
        dependency_plan["unchanged_consumer_candidates"] = {
            "status": "unavailable", "complete": False, "candidates": [], "omitted": 0,
            "certainty": "uncertain_candidate",
        }
        manifest_candidates, manifest_candidates_omitted = _manifest_lockfile_candidates(result)
        dependency_plan["manifest_lockfile_candidates"] = {
            "status": "observed_changed_paths",
            "complete": False,
            "candidates": manifest_candidates,
            "omitted": manifest_candidates_omitted,
        }
        if manifest_candidates:
            _record_candidate_edge_class(dependency_plan, "build_and_package")
        convention_candidates, convention_omitted, convention_scan_truncated = _project_convention_candidates(result)
        dependency_plan["project_convention_candidates"] = {
            "status": "observed_changed_paths",
            "complete": False,
            "candidates": convention_candidates,
            "omitted": convention_omitted,
            "scan_truncated": convention_scan_truncated,
        }
        if convention_candidates:
            _record_candidate_edge_class(dependency_plan, "project_conventions")
        migration_candidates, migration_candidates_omitted = _migration_candidates(result)
        dependency_plan["database_migration_candidates"] = {
            "status": "observed_changed_paths",
            "complete": False,
            "candidates": migration_candidates,
            "omitted": migration_candidates_omitted,
        }
        if migration_candidates:
            _record_candidate_edge_class(dependency_plan, "database_migrations")
        doc_candidates, doc_candidates_omitted, doc_refs_omitted = _documentation_candidates(result)
        dependency_plan["documentation_candidates"] = {
            "status": "observed_patch_references",
            "complete": False,
            "candidates": doc_candidates,
            "omitted": doc_candidates_omitted,
            "reference_paths_omitted": doc_refs_omitted,
        }
        if doc_candidates:
            _record_candidate_edge_class(dependency_plan, "implementation_documentation")
        config_relations = _configuration_relations(result)
        config_soft = config_relations["soft_dependencies"]
        soft_dependencies = dependency_plan.get("soft_dependencies", [])
        soft_dependencies = soft_dependencies if isinstance(soft_dependencies, list) else []
        soft_omitted = dependency_plan.get("soft_dependencies_omitted", 0)
        soft_omitted = soft_omitted if type(soft_omitted) is int and soft_omitted >= 0 else 0
        capacity = max(0, _MAX_DEPENDENCY_RELATIONS - len(soft_dependencies))
        dependency_plan["soft_dependencies"] = soft_dependencies + config_soft[:capacity]
        dependency_plan["soft_dependencies_omitted"] = (
            soft_omitted + config_relations["soft_dependencies_omitted"]
            + max(0, len(config_soft) - capacity)
        )
        dependency_plan["configuration_candidates"] = {
            "status": "observed_source_facts",
            "complete": False,
            "candidates": config_relations["candidates"],
            "omitted": config_relations["candidates_omitted"],
            "scan_truncated": config_relations["scan_truncated"],
            "soft_dependency_count": len(config_soft),
            "soft_dependencies_omitted": config_relations["soft_dependencies_omitted"]
            + max(0, len(config_soft) - capacity),
        }
        if config_soft and capacity:
            _record_observed_edge_class(dependency_plan, "configuration_key_reference", unmodeled_class="configuration")
        if config_relations["candidates"] and not config_soft[:capacity]:
            _record_candidate_edge_class(dependency_plan, "configuration")
        changed_test_candidates, changed_test_candidates_omitted, test_scan_truncated = _changed_test_candidates(result)
        dependency_plan["changed_test_candidates"] = {
            "status": "observed_changed_paths",
            "complete": False,
            "candidates": changed_test_candidates,
            "omitted": changed_test_candidates_omitted,
            "scope": "changed_path_test_name_conventions",
            "scan_truncated": test_scan_truncated,
        }
        if changed_test_candidates:
            _record_candidate_edge_class(dependency_plan, "test_mappings")
    output: dict[str, Any] = {
        "status": "unavailable", "freshness": "not_checked", "dependencies_verified": False,
        "verification_reuse_authorized": False,
    }
    result["indexed_impact"] = output
    index = getattr(services, "code_index", None)
    if index is None:
        return
    paths = sorted({path for group in result.get("clusters", []) for path in group.get("files", [])})
    if not paths:
        output["status"] = "no_changes"
        return
    if len(paths) > 64:
        output.update(status="path_budget_exceeded", omitted_changed_paths=len(paths) - 64)
        return
    if isinstance(dependency_plan, dict):
        removed = _removed_symbol_references(index, result, root, paths)
        dependency_plan["removed_symbol_reference_candidates"] = removed
        if removed["candidates"]:
            _record_candidate_edge_class(dependency_plan, "unchanged_consumers")
    try:
        impact = index.impact(root, paths, max_symbols=48, max_dependents=24, verify_freshness=True)
    except (OSError, ValueError, RuntimeError):
        return
    if not isinstance(impact, dict) or impact.get("success") is not True or impact.get("root") != root:
        return

    def candidates(key: str) -> list[str]:
        rows = impact.get(key, [])
        if not isinstance(rows, list):
            return []
        found: list[str] = []
        for row in rows[:8]:
            path = row.get("path") if isinstance(row, dict) else None
            if (isinstance(path, str) and 0 < len(path) <= 512 and "\0" not in path
                    and "\\" not in path and ":" not in path and not path.startswith("/")
                    and all(part not in {"", ".", ".."} for part in path.split("/"))
                    and all(ord(c) >= 32 for c in path)):
                if path not in found:
                    found.append(path)
        return found

    dependents = [p for p in candidates("likely_dependents") if p not in paths]
    tests = candidates("suggested_tests")
    indexed = impact.get("indexed_changed_files")
    freshness = impact.get("freshness")
    freshness = freshness if isinstance(freshness, dict) else {}
    known_status = {"verified_current_candidates", "stale_candidates", "verification_incomplete",
                    "verification_failed", "index_changed_during_verification", "no_candidates", "not_checked"}
    status = freshness.get("status")
    visible_paths = set(paths) | set(dependents[:8]) | set(tests[:8])
    def visible_status_paths(key: str) -> list[str]:
        values = freshness.get(key, [])
        return sorted({path for path in values if isinstance(path, str) and path in visible_paths})[:8] if isinstance(values, list) else []

    output.update(
        status="advisory_index_candidates",
        freshness=status if isinstance(status, str) and status in known_status else "not_checked",
        stale_candidate_paths=visible_status_paths("stale_paths"),
        unknown_candidate_paths=visible_status_paths("unknown_paths"),
        freshness_scope="bounded_content_hash_candidates_only",
        freshness_paths_omitted=freshness.get("omitted_path_count") if type(freshness.get("omitted_path_count")) is int else None,
        changed_path_count=len(paths),
        indexed_changed_path_count=indexed if type(indexed) is int and 0 <= indexed <= len(paths) else None,
        dependent_paths=dependents[:8], dependent_paths_omitted=max(0, len(impact.get("likely_dependents", [])) - 8) if isinstance(impact.get("likely_dependents"), list) else 0,
        test_paths=tests[:8], test_paths_omitted=max(0, len(impact.get("suggested_tests", [])) - 8) if isinstance(impact.get("suggested_tests"), list) else 0,
        input_scope="full_change_plan_scope_with_64_path_cap",
        index_scan_truncated=impact.get("truncated") is not False,
        complete=False,
    )
    if isinstance(dependency_plan, dict):
        changed_group_by_path = {
            path: group.get("group_key")
            for group in result.get("clusters", []) if isinstance(group, dict)
            for path in group.get("files", []) if isinstance(path, str)
        }
        changed_symbols: dict[str, set[str]] = {}
        changed_symbol_paths: dict[tuple[str, str], set[str]] = {}
        for row in impact.get("changed_symbols", [])[:48] if isinstance(impact.get("changed_symbols"), list) else []:
            if not isinstance(row, dict):
                continue
            name, path = row.get("name"), row.get("path")
            group_key = changed_group_by_path.get(path) if isinstance(path, str) else None
            if isinstance(name, str) and name and isinstance(group_key, str) and group_key:
                changed_symbols.setdefault(name, set()).add(group_key)
                changed_symbol_paths.setdefault((name, group_key), set()).add(path)

        freshness_status = output.get("freshness", "not_checked")
        freshness_info = impact.get("freshness")
        freshness_info = freshness_info if isinstance(freshness_info, dict) else {}
        stale_values = freshness_info.get("stale_paths", [])
        unknown_values = freshness_info.get("unknown_paths", [])
        stale_paths = {path for path in stale_values if isinstance(path, str)} if isinstance(stale_values, list) else set()
        unknown_paths = {path for path in unknown_values if isinstance(path, str)} if isinstance(unknown_values, list) else set()
        consumer_candidates = []
        rows = impact.get("likely_dependents", [])
        rows = rows[:8] if isinstance(rows, list) else []
        allowed_paths = set(dependents)
        for row in rows:
            if not isinstance(row, dict) or row.get("path") not in allowed_paths:
                continue
            path = row["path"]
            symbols = row.get("symbols", [])
            symbols = sorted({name for name in symbols if isinstance(name, str) and name in changed_symbols})[:8] if isinstance(symbols, list) else []
            source_groups = sorted({group for name in symbols for group in changed_symbols[name]})[:8]
            edge_kinds = row.get("edge_kinds", [])
            relation_kinds = sorted({kind for kind in edge_kinds if isinstance(kind, str) and 0 < len(kind) <= 40})[:8] if isinstance(edge_kinds, list) else []
            candidate_freshness = (
                "stale_candidate" if path in stale_paths
                else "unknown_candidate" if path in unknown_paths
                else "verified_current_candidate" if freshness_status == "verified_current_candidates"
                else "not_checked"
            )
            consumer_candidates.append({
                "path": path, "symbols": symbols, "source_group_keys": source_groups,
                "relation_kinds": relation_kinds,
                "freshness": candidate_freshness, "certainty": "uncertain_candidate",
            })
        dependency_plan["unchanged_consumer_candidates"] = {
            "status": "advisory_index_candidates",
            "complete": False,
            "candidates": consumer_candidates,
            "omitted": max(0, len(impact.get("likely_dependents", [])) - len(consumer_candidates))
            if isinstance(impact.get("likely_dependents"), list) else 0,
            "certainty": "uncertain_candidate",
            "scope": "full_change_plan_scope_with_64_path_cap",
        }
        if consumer_candidates:
            _record_candidate_edge_class(dependency_plan, "unchanged_consumers")
            if any(candidate["symbols"] for candidate in consumer_candidates):
                _record_candidate_edge_class(dependency_plan, "symbol_and_call_graph")

        changed_relations: dict[tuple[str, str, str], dict[str, set[str]]] = {}
        indexed_dependents = impact.get("likely_dependents", [])
        indexed_dependents = indexed_dependents[:24] if isinstance(indexed_dependents, list) else []
        for row in indexed_dependents:
            if not isinstance(row, dict):
                continue
            consumer_path = row.get("path")
            consumer_group = changed_group_by_path.get(consumer_path) if isinstance(consumer_path, str) else None
            symbols = row.get("symbols", [])
            if not isinstance(consumer_group, str) or not isinstance(symbols, list):
                continue
            names = sorted({name for name in symbols[:48] if isinstance(name, str) and name in changed_symbols})[:8]
            relation_kinds = row.get("edge_kinds", [])
            relation_kinds = relation_kinds if isinstance(relation_kinds, list) else []
            relation_kinds = sorted({kind for kind in relation_kinds[:8]
                                     if isinstance(kind, str) and 0 < len(kind) <= 40})[:8]
            for name in names:
                for provider_group in changed_symbols[name]:
                    if provider_group == consumer_group:
                        continue
                    key = (provider_group, consumer_group, consumer_path)
                    evidence = changed_relations.setdefault(
                        key, {"symbols": set(), "relation_kinds": set(), "provider_paths": set()},
                    )
                    evidence["symbols"].add(name)
                    evidence["relation_kinds"].update(relation_kinds)
                    evidence["provider_paths"].update(changed_symbol_paths.get((name, provider_group), set()))

        changed_candidates = []
        for (provider_group, consumer_group, consumer_path), evidence in sorted(changed_relations.items()):
            related_paths = evidence["provider_paths"] | {consumer_path}
            candidate_freshness = (
                "stale_candidate" if related_paths & stale_paths
                else "unknown_candidate" if related_paths & unknown_paths
                else "verified_current_candidate" if freshness_status == "verified_current_candidates"
                else "not_checked"
            )
            changed_candidates.append({
                "source_group_key": provider_group,
                "target_group_key": consumer_group,
                "target_path": consumer_path,
                "symbols": sorted(evidence["symbols"])[:8],
                "relation_kinds": sorted(evidence["relation_kinds"])[:8],
                "certainty": "uncertain_candidate",
                "freshness": candidate_freshness,
                "ordering_applied": False,
            })
            if len(changed_candidates) == _MAX_ASSOCIATION_CANDIDATES:
                break
        dependency_plan["changed_consumer_candidates"] = {
            "status": "advisory_index_candidates",
            "complete": False,
            "index_scan_truncated": impact.get("truncated") is not False,
            "candidates": changed_candidates,
            "omitted": max(0, len(changed_relations) - len(changed_candidates))
                       + max(0, len(impact.get("likely_dependents", [])) - len(indexed_dependents))
                       if isinstance(impact.get("likely_dependents"), list) else 0,
        }
        if changed_candidates:
            _record_candidate_edge_class(dependency_plan, "symbol_and_call_graph")

        test_relations: dict[tuple[str, str], dict[str, set[str]]] = {}
        static_test_refs: dict[tuple[str, str], list[dict[str, Any]]] = {}
        test_rows = impact.get("suggested_tests", [])
        test_rows = test_rows[:8] if isinstance(test_rows, list) else []
        symbol_rows = impact.get("changed_symbols", [])
        symbol_rows = symbol_rows[:48] if isinstance(symbol_rows, list) else []
        for row in test_rows:
            test_path = row.get("path") if isinstance(row, dict) else None
            if not isinstance(test_path, str) or test_path not in tests:
                continue
            test_stem = Path(test_path).stem.lower()
            for token in ("test_", "_test", ".test", "_spec", ".spec"):
                test_stem = test_stem.replace(token, "")
            matches: dict[str, dict[str, set[str]]] = {}
            for changed_path in paths:
                changed_stem = Path(changed_path).stem.lower()
                for token in ("test_", "_test", ".test", "_spec", ".spec"):
                    changed_stem = changed_stem.replace(token, "")
                if changed_stem and (changed_stem in test_stem or test_stem in changed_stem):
                    group_key = changed_group_by_path.get(changed_path)
                    if isinstance(group_key, str) and group_key:
                        matches.setdefault(group_key, {"changed_paths": set(), "symbols": set()})["changed_paths"].add(changed_path)
            test_path_folded = test_path.casefold()
            for symbol_row in symbol_rows:
                if not isinstance(symbol_row, dict):
                    continue
                name, changed_path = symbol_row.get("name"), symbol_row.get("path")
                group_key = changed_group_by_path.get(changed_path) if isinstance(changed_path, str) else None
                if isinstance(name, str) and name and name.casefold() in test_path_folded and isinstance(group_key, str):
                    evidence = matches.setdefault(group_key, {"changed_paths": set(), "symbols": set()})
                    evidence["changed_paths"].add(changed_path)
                    evidence["symbols"].add(name)
            from .source_test_references import find_test_source_references

            for ref in find_test_source_references(root, test_path, symbol_rows):
                changed_path = ref["source_path"]
                group_key = changed_group_by_path.get(changed_path)
                if isinstance(group_key, str):
                    evidence = matches.setdefault(group_key, {"changed_paths": set(), "symbols": set()})
                    evidence["changed_paths"].add(changed_path)
                    evidence["symbols"].add(ref["source_symbol"])
                    static_test_refs.setdefault((group_key, test_path), []).append(ref)
            for group_key, evidence in matches.items():
                test_relations[(group_key, test_path)] = evidence

        freshness_status = output.get("freshness", "not_checked")
        test_candidates = [{
            "source_group_key": group_key,
            "target_path": test_path,
            "kind": "test_mapping_candidate",
            "certainty": "uncertain_candidate",
            "freshness": "stale_candidate" if test_path in stale_paths else
                         "unknown_candidate" if test_path in unknown_paths else
                         "verified_current_candidate" if freshness_status == "verified_current_candidates" else "not_checked",
            "ordering_applied": False,
            "evidence": {
                "matched_changed_paths": sorted(evidence["changed_paths"])[:8],
                "matched_symbols": sorted(evidence["symbols"])[:8],
                **({"static_calls": static_test_refs[(group_key, test_path)]}
                   if (group_key, test_path) in static_test_refs else {}),
            },
        } for (group_key, test_path), evidence in sorted(test_relations.items())[:_MAX_ASSOCIATION_CANDIDATES]]
        dependency_plan["test_mapping_candidates"] = {
            "status": "advisory_index_candidates",
            "complete": False,
            "candidates": test_candidates,
            "omitted": max(0, len(test_relations) - len(test_candidates)) +
                       max(0, len(impact.get("suggested_tests", [])) - len(test_rows))
                       if isinstance(impact.get("suggested_tests"), list) else 0,
        }
        if test_candidates:
            _record_candidate_edge_class(dependency_plan, "test_mappings")
