"""Verified work graph projected from Agent OS contracts and receipt gates."""
from __future__ import annotations

from collections import Counter, defaultdict, deque
import math
from collections.abc import Mapping, Sequence
import time
from typing import Any

EXECUTION_KEY = "verified_execution"
MUTATION_FRESHNESS_KEY = "_vee_criterion_mutation_freshness"
MAX_OBLIGATIONS = 512
MAX_REPOSITORY_RESOURCES = 8000
MAX_PREVIEW = 12
EVIDENCE_TYPES = frozenset({"source_review", "test", "benchmark"})


def _canonical(value: Any, label: str, limit: int = 512) -> str:
    if (type(value) is not str or not value or value != value.strip()
            or "\x00" in value or len(value) > limit):
        raise ValueError(f"{label} must be a bounded nonempty canonical string")
    return value


def normalize_exclusions(raw: Any) -> list[dict[str, str]]:
    """Exact, auditable exclusions; never accept globs or implicit path prefixes."""
    if type(raw) is not list or len(raw) > 128:
        raise ValueError("inventory exclusions must be a bounded array")
    result: list[dict[str, str]] = []
    seen: set[str] = set()
    for item in raw:
        if type(item) is not dict or set(item) != {"path", "reason"}:
            raise ValueError("inventory exclusion requires path and reason")
        path = _canonical(item["path"], "excluded path", 360)
        reason = _canonical(item["reason"], "exclusion reason", 240)
        if (any(c in path for c in "\\*?[]:")
                or any(ord(c) < 32 or 0xD800 <= ord(c) <= 0xDFFF for c in path)
                or any(part in {"", ".", ".."} for part in path.split("/"))):
            raise ValueError("inventory exclusion requires an exact relative path")
        if path in seen:
            raise ValueError("duplicate inventory exclusion")
        seen.add(path)
        result.append({"path": path, "reason": reason})
    return sorted(result, key=lambda item: item["path"])


def expand_declared_inventory(
    criteria: Sequence[str], raw: Any,
) -> tuple[tuple[str, ...], Any]:
    """Compile a declared resource × check matrix into mandatory criteria.

    This is a generic input compiler, not proof that a repository inventory
    is exhaustive. Resource identity is opaque and does not authorize reads.
    """
    if type(raw) is not dict or "inventory" not in raw:
        return tuple(criteria), raw
    inventory = raw["inventory"]
    if (type(inventory) is not dict or not {"resources", "checks"}.issubset(inventory)
            or set(inventory) - {"resources", "checks", "scope", "partition", "base_revision", "include_mapped_tests", "policy_sha256", "exclusions", "exclusion_policy_sha256", "include_python_imports", "python_import_impact", "include_language_imports", "language_import_impact", "include_semantic_impact", "semantic_impact"}):
        raise ValueError("inventory must contain resources and checks")
    scope = inventory.get("scope", "declared")
    if scope not in ("declared", "repository", "changes"):
        raise ValueError("invalid inventory scope")
    base_revision = inventory.get("base_revision", "")
    if "base_revision" in inventory and (scope != "changes" or type(base_revision) is not str
            or len(base_revision) not in (40, 64) or any(c not in "0123456789abcdef" for c in base_revision)):
        raise ValueError("base_revision requires a full Git commit ID in changes scope")
    python_imports = inventory.get("include_python_imports", False)
    if type(python_imports) is not bool or ("include_python_imports" in inventory and scope not in {"changes", "repository"}):
        raise ValueError("invalid Python import impact scope")
    python_impact = inventory.get("python_import_impact")
    if python_impact is not None and (
        scope not in {"changes", "repository"} or not python_imports or type(python_impact) is not dict
        or set(python_impact) != {"status"}
        or python_impact.get("status") != "conservative_full_repository"
    ):
        raise ValueError("invalid server-compiled Python impact fallback")
    language_imports = inventory.get("include_language_imports", False)
    if type(language_imports) is not bool or ("include_language_imports" in inventory and scope not in {"changes", "repository"}):
        raise ValueError("invalid language import impact scope")
    language_impact = inventory.get("language_import_impact")
    if language_impact is not None and (
        scope not in {"changes", "repository"} or not language_imports or type(language_impact) is not dict
        or set(language_impact) != {"status"}
        or language_impact.get("status") != "conservative_full_repository"
    ):
        raise ValueError("invalid server-compiled language impact fallback")
    semantic_impact = inventory.get("include_semantic_impact", False)
    if (type(semantic_impact) is not bool
            or ("include_semantic_impact" in inventory and scope != "changes")
            or ("semantic_impact" in inventory and (scope != "changes" or not semantic_impact))):
        raise ValueError("invalid semantic impact scope")
    semantic_manifest = inventory.get("semantic_impact")
    if semantic_manifest is not None and (
        type(semantic_manifest) is not dict
        or set(semantic_manifest) != {"status", "candidate_paths"}
        or semantic_manifest.get("status") != "conservative_full_repository"
        or type(semantic_manifest.get("candidate_paths")) is not list
        or any(type(path) is not str for path in semantic_manifest.get("candidate_paths", []))
        or len(set(semantic_manifest.get("candidate_paths", [])) or []) != len(semantic_manifest.get("candidate_paths", []))
    ):
        raise ValueError("invalid server-compiled semantic impact manifest")
    mapped = inventory.get("include_mapped_tests", False)
    policy_digest = inventory.get("policy_sha256", "")
    if type(mapped) is not bool or ("include_mapped_tests" in inventory and scope != "changes"):
        raise ValueError("invalid mapped test scope")
    if mapped and (type(policy_digest) is not str or len(policy_digest) != 64
                   or any(c not in "0123456789abcdef" for c in policy_digest)):
        raise ValueError("mapped tests require a server-compiled project policy digest")
    if not mapped and "policy_sha256" in inventory:
        raise ValueError("unexpected mapped test policy digest")
    exclusions = normalize_exclusions(inventory.get("exclusions", []))
    if "exclusions" in inventory and scope == "declared":
        raise ValueError("exclusions require server-checked inventory scope")
    exclusion_policy_digest = inventory.get("exclusion_policy_sha256", "")
    if exclusions:
        if (type(exclusion_policy_digest) is not str or len(exclusion_policy_digest) != 64
                or any(c not in "0123456789abcdef" for c in exclusion_policy_digest)):
            raise ValueError("inventory exclusions require a server-compiled project policy digest")
    elif "exclusion_policy_sha256" in inventory:
        raise ValueError("unexpected inventory exclusion policy digest")
    resources = inventory["resources"]
    checks = inventory["checks"]
    if type(resources) is not list or not 1 <= len(resources) <= MAX_OBLIGATIONS:
        raise ValueError("inventory resources must be a nonempty bounded array")
    if type(checks) is not list or not 1 <= len(checks) <= 64:
        raise ValueError("inventory checks must be a nonempty bounded array")
    if len(resources) * len(checks) > MAX_OBLIGATIONS:
        raise ValueError("inventory matrix exceeds obligation limit; split the work into scoped tasks")
    for resource in resources:
        _canonical(resource, "resource", 360)
    if len(set(resources)) != len(resources):
        raise ValueError("duplicate inventory resource")
    if set(resources) & {item["path"] for item in exclusions}:
        raise ValueError("excluded paths cannot remain in the resource matrix")
    partition = inventory.get("partition")
    if "partition" in inventory:
        if scope not in ("repository", "changes") or type(partition) is not dict or set(partition) != {
            "index", "size", "total", "resource_count", "manifest_sha256",
        }:
            raise ValueError("repository partition requires a server compiled manifest")
        index, size = partition["index"], partition["size"]
        total, count = partition["total"], partition["resource_count"]
        digest = partition["manifest_sha256"]
        if (any(type(number) is not int for number in (index, size, total, count))
                or not 1 <= size <= MAX_OBLIGATIONS
                or not 1 <= count <= MAX_REPOSITORY_RESOURCES
                or total != (count + size - 1) // size
                or not 0 <= index < total
                or len(resources) != min(size, count - index * size)
                or type(digest) is not str or len(digest) != 64
                or any(char not in "0123456789abcdef" for char in digest)):
            raise ValueError("invalid repository partition manifest")
        if size * len(checks) > MAX_OBLIGATIONS:
            raise ValueError("partition size times check count exceeds obligation limit")
    check_names: set[str] = set()
    normalized_checks: list[dict[str, Any]] = []
    for check in checks:
        if type(check) is not dict or set(check) - {"name", "dimension", "priority", "depends_on", "evidence_type"}:
            raise ValueError("invalid inventory check")
        name = _canonical(check.get("name"), "check name", 100)
        if ":" in name or name in check_names:
            raise ValueError("inventory check names must be unique and cannot contain ':'")
        check_names.add(name)
        dimension = _canonical(check.get("dimension", "general"), "dimension", 64)
        priority = check.get("priority", 0)
        if type(priority) is not int or not 0 <= priority <= 100:
            raise ValueError("inventory check priority must be an integer from 0 to 100")
        dependencies = check.get("depends_on", [])
        if type(dependencies) is not list or len(dependencies) > 64:
            raise ValueError("check dependencies must be a bounded array")
        for dependency in dependencies:
            _canonical(dependency, "check dependency", 100)
        if len(set(dependencies)) != len(dependencies) or name in dependencies:
            raise ValueError("invalid check dependencies")
        evidence = check.get("evidence_type")
        if "evidence_type" in check and (type(evidence) is not str or evidence not in EVIDENCE_TYPES):
            raise ValueError("unsupported check evidence_type")
        normalized_checks.append({
            "name": name, "dimension": dimension, "priority": priority,
            **({"evidence_type": evidence} if evidence is not None else {}),
            **({"depends_on": list(dependencies)} if dependencies else {}),
        })
    if any(set(check.get("depends_on", [])) - check_names for check in normalized_checks):
        raise ValueError("check dependencies must refer to exact check names")
    supplied = raw.get("units", {})
    if type(supplied) is not dict:
        raise ValueError("execution units must be an object")
    units = dict(supplied)
    expanded = list(criteria)
    existing = set(expanded)
    for resource in resources:
        for check in normalized_checks:
            criterion = f"{check['name']}: {resource}"
            expected = {"dimension": check["dimension"], "priority": check["priority"]}
            if "evidence_type" in check:
                expected["evidence_type"] = check["evidence_type"]
            metadata = units.get(criterion, {})
            if type(metadata) is not dict or any(
                key in metadata and metadata[key] != value for key, value in expected.items()
            ):
                raise ValueError("inventory criterion metadata conflicts with check")
            check_dependencies = [f"{dependency}: {resource}" for dependency in check.get("depends_on", [])]
            dependencies = metadata.get("depends_on", [])
            if type(dependencies) is not list or any(type(dep) is not str for dep in dependencies):
                raise ValueError("invalid inventory criterion dependencies")
            # Explicit graph metadata may add prerequisites but cannot drop mandatory check prerequisites.
            units[criterion] = {**metadata, **expected, "depends_on": list(dict.fromkeys((*dependencies, *check_dependencies)))}
            if criterion not in existing:
                expanded.append(criterion)
                existing.add(criterion)
    if len(expanded) > MAX_OBLIGATIONS:
        raise ValueError("expanded execution exceeds obligation limit")
    return tuple(expanded), {
        **raw, "units": units,
        "inventory": {
            "resources": list(resources), "checks": normalized_checks,
            **({"scope": scope} if scope != "declared" else {}),
            **({"base_revision": base_revision} if base_revision else {}),
            **({"include_mapped_tests": True, "policy_sha256": policy_digest} if mapped else {}),
            **({"include_python_imports": True} if python_imports else {}),
            **({"python_import_impact": python_impact} if python_impact is not None else {}),
            **({"include_language_imports": True} if language_imports else {}),
            **({"language_import_impact": language_impact} if language_impact is not None else {}),
            **({"include_semantic_impact": True, "semantic_impact": semantic_manifest} if semantic_impact and semantic_manifest is not None else {}),
            **({"partition": dict(partition)} if partition is not None else {}),
            **({"exclusions": exclusions} if exclusions else {}),
            **({"exclusion_policy_sha256": exclusion_policy_digest} if exclusions else {}),
        },
    }


def normalize_execution(criteria: Sequence[str], raw: Any) -> dict[str, Any]:
    """Validate contract metadata. Missing metadata means a mandatory independent unit."""
    if type(raw) is not dict or set(raw) - {"version", "profile", "units", "required_dimensions", "inventory", "host_continuation", "knowledge_guard"}:
        raise ValueError("invalid verified_execution contract")
    expanded, raw = expand_declared_inventory(criteria, raw)
    if tuple(criteria) != expanded:
        raise ValueError("inventory criteria must be present in the goal contract")
    if type(raw.get("version", 1)) is not int or raw.get("version", 1) != 1:
        raise ValueError("unsupported verified_execution version")
    if not 1 <= len(criteria) <= MAX_OBLIGATIONS or len(set(criteria)) != len(criteria):
        raise ValueError("verified_execution requires unique, nonempty bounded acceptance criteria")
    for criterion in criteria:
        _canonical(criterion, "criterion")
    profile = _canonical(raw.get("profile", "custom"), "profile", 64)
    knowledge_guard = raw.get("knowledge_guard", False)
    if type(knowledge_guard) is not bool:
        raise ValueError("knowledge_guard must be a boolean")
    host_continuation = raw.get("host_continuation", False)
    if type(host_continuation) is not bool:
        raise ValueError("host_continuation must be a boolean")
    supplied = raw.get("units", {})
    if type(supplied) is not dict or set(supplied) - set(criteria):
        raise ValueError("execution units must refer to exact acceptance criteria")
    units: dict[str, dict[str, Any]] = {}
    for criterion, metadata in supplied.items():
        if type(metadata) is not dict or set(metadata) - {"dimension", "depends_on", "priority", "evidence_type", "parent"}:
            raise ValueError("invalid execution unit metadata")
        dimension = _canonical(metadata.get("dimension", "general"), "dimension", 64)
        dependencies = metadata.get("depends_on", [])
        if type(dependencies) is not list or len(dependencies) > 64:
            raise ValueError("depends_on must be a bounded array")
        for dependency in dependencies:
            _canonical(dependency, "dependency")
        if (len(set(dependencies)) != len(dependencies) or criterion in dependencies
                or set(dependencies) - set(criteria)):
            raise ValueError("invalid execution dependency")
        priority = metadata.get("priority", 0)
        if type(priority) is not int or not 0 <= priority <= 100:
            raise ValueError("execution priority must be an integer from 0 to 100")
        evidence = metadata.get("evidence_type")
        if "evidence_type" in metadata and (type(evidence) is not str or evidence not in EVIDENCE_TYPES):
            raise ValueError("unsupported execution unit evidence_type")
        parent = metadata.get("parent")
        if parent is not None:
            _canonical(parent, "parent obligation")
            if parent not in criteria or parent == criterion:
                raise ValueError("invalid execution parent obligation")
        units[criterion] = {"dimension": dimension, "depends_on": list(dependencies), "priority": priority,
                            **({"evidence_type": evidence} if evidence is not None else {}),
                            **({"parent": parent} if parent is not None else {})}
    # Parent obligations aggregate direct child obligations in the same
    # completion graph, so a parent receipt cannot hide unfinished children.
    for criterion, metadata in tuple(units.items()):
        parent = metadata.get("parent")
        if parent is None:
            continue
        parent_metadata = units.setdefault(
            parent, {"dimension": "general", "depends_on": [], "priority": 0},
        )
        parent_metadata["depends_on"] = list(dict.fromkeys((*parent_metadata["depends_on"], criterion)))
    _order(criteria, units)
    dimensions = raw.get("required_dimensions", [])
    if type(dimensions) is not list or len(dimensions) > 64:
        raise ValueError("required_dimensions must be a bounded array")
    for dimension in dimensions:
        _canonical(dimension, "required dimension", 64)
    if len(set(dimensions)) != len(dimensions):
        raise ValueError("duplicate required dimension")
    actual = {units.get(c, {}).get("dimension", "general") for c in criteria}
    if set(dimensions) - actual:
        raise ValueError("required execution dimension has no acceptance criterion")
    _order(criteria, units)
    normalized = {"version": 1, "profile": profile, "units": units, "required_dimensions": list(dimensions)}
    if "inventory" in raw:
        normalized["inventory"] = raw["inventory"]
    if host_continuation:
        normalized["host_continuation"] = True
    if knowledge_guard:
        normalized["knowledge_guard"] = True
    return normalized


def _order(criteria: Sequence[str], units: Mapping[str, Any]) -> list[str]:
    """Stable topological order; reject cycles without recursive traversal."""
    children: dict[str, list[str]] = defaultdict(list)
    indegree: dict[str, int] = {}
    for criterion in criteria:
        dependencies = units.get(criterion, {}).get("depends_on", [])
        indegree[criterion] = len(dependencies)
        for dependency in dependencies:
            children[dependency].append(criterion)
    ready = deque(c for c in criteria if not indegree[c])
    ordered: list[str] = []
    while ready:
        criterion = ready.popleft()
        ordered.append(criterion)
        for child in children[criterion]:
            indegree[child] -= 1
            if not indegree[child]:
                ready.append(child)
    if len(ordered) != len(criteria):
        raise ValueError("verified_execution dependency graph contains a cycle")
    return ordered


def execution_projection(
    criteria: Sequence[str],
    config: dict[str, Any],
    *,
    satisfied: Sequence[str],
    unsatisfied: Sequence[str],
    stale: Sequence[str],
    receipt_ids: Mapping[str, str],
    receipt_gate_complete: bool,
    blockers: Sequence[str] = (),
    receipt_observed_at: Mapping[str, float] | None = None,
    include_verified_criteria: bool = False,
    confirmation_dependencies: Mapping[str, Sequence[str]] | None = None,
) -> dict[str, Any]:
    """Compute coverage from the canonical evaluator, never from claimed progress."""
    normalized = normalize_execution(criteria, config)
    units = normalized["units"]
    declared = set(criteria)
    for criterion, dependencies in (confirmation_dependencies or {}).items():
        if criterion not in declared or set(dependencies) - declared or criterion in dependencies:
            raise ValueError("invalid persisted problem confirmation dependencies")
        metadata = units.get(criterion, {})
        units[criterion] = {**metadata, "depends_on": list(dict.fromkeys((*metadata.get("depends_on", []), *dependencies)))}
    inventory = normalized.get("inventory")
    resource_checks = {
        f"{check['name']}: {resource}": (resource, check["name"])
        for resource in inventory["resources"] for check in inventory["checks"]
    } if inventory is not None else {}
    extra = list(dict.fromkeys(c for c in (*unsatisfied, *stale, *satisfied) if c not in declared))
    ordered = _order(criteria, units) + extra
    verified_receipts = set(satisfied) - set(unsatisfied) - set(stale)
    stale_set = set(stale)
    verified: set[str] = set()
    states: Counter[str] = Counter()
    dimensions: dict[str, Counter[str]] = defaultdict(Counter)
    rows: list[dict[str, Any]] = []
    verified_receipts_preview: list[dict[str, Any]] = []
    verified_receipt_count = 0
    dependency_stale: list[str] = []
    ready: list[dict[str, Any]] = []
    fanout: Counter[str] = Counter(dep for metadata in units.values() for dep in metadata["depends_on"])
    for criterion in ordered:
        metadata = units.get(criterion, {})
        dimension = metadata.get("dimension", "general" if criterion in declared else "project_verification")
        dependencies = metadata.get("depends_on", [])
        waiting = [dep for dep in dependencies if dep not in verified]
        superseded: list[str] = []
        if receipt_observed_at is not None and criterion in verified_receipts and not waiting:
            observed = receipt_observed_at.get(criterion, 0.0)
            for dep in dependencies:
                prerequisite = receipt_observed_at.get(dep, 0.0)
                if (not math.isfinite(observed) or not math.isfinite(prerequisite)
                        or observed <= 0 or prerequisite <= 0 or observed < prerequisite):
                    superseded.append(dep)
        if waiting:
            status = "dependency_blocked"
        elif superseded:
            status = "stale"
            dependency_stale.append(criterion)
        elif criterion in verified_receipts:
            status = "verified"
            verified.add(criterion)
        elif criterion in stale_set:
            status = "stale"
        else:
            status = "unverified"
        states[status] += 1
        dimensions[dimension]["total"] += 1
        dimensions[dimension][status] += 1
        row: dict[str, Any] = {
            "criterion": criterion, "dimension": dimension, "status": status,
            "priority": metadata.get("priority", 0), "dependent_count": fanout[criterion],
            **({"evidence_type": metadata["evidence_type"]} if "evidence_type" in metadata else {}),
            **({"parent": metadata["parent"]} if "parent" in metadata else {}),
        }
        if criterion in resource_checks:
            row["resource"], row["check"] = resource_checks[criterion]
        if waiting:
            row["waiting_on"] = waiting[:MAX_PREVIEW]
            row["waiting_on_count"] = len(waiting)
        if superseded:
            row["superseded_by"] = superseded[:MAX_PREVIEW]
            row["superseded_by_count"] = len(superseded)
        if status == "verified" and criterion in receipt_ids:
            row["verified_receipt_id"] = receipt_ids[criterion]
            verified_receipt_count += 1
            if len(verified_receipts_preview) < MAX_PREVIEW:
                verified_receipts_preview.append({
                    "criterion": criterion, "receipt_id": receipt_ids[criterion],
                    "dimension": dimension,
                    **({"evidence_type": metadata["evidence_type"]} if "evidence_type" in metadata else {}),
                    **({"parent": metadata["parent"]} if "parent" in metadata else {}),
                })
        if status != "verified":
            rows.append(row)
        if status in {"unverified", "stale"}:
            ready.append(row)
    ready.sort(key=lambda row: (-row["priority"], -row["dependent_count"], row["criterion"]))
    total = len(ordered)
    inventory_summary = ({
        "authority": "declared", "resources": len(inventory["resources"]),
        **({"impact_analysis": "static_python_imports"} if inventory.get("include_python_imports") else {}),
        **({"excluded_count": len(inventory["exclusions"]),
            "exclusions_preview": inventory["exclusions"][:MAX_PREVIEW]} if inventory.get("exclusions") else {}),
        "checks": len(inventory["checks"]),
        "obligations": len(inventory["resources"]) * len(inventory["checks"]),
        **({"partition": dict(inventory["partition"])} if "partition" in inventory else {}),
    } if inventory is not None else None)
    return {
        "version": 1, "profile": normalized["profile"],
        **({"verified_criteria": [criterion for criterion in ordered if criterion in verified]}
           if include_verified_criteria else {}),
        **({"inventory": inventory_summary} if inventory_summary is not None else {}),
        "coverage": {
            "total": total, "verified": len(verified),
            "unverified": states["unverified"], "stale": states["stale"],
            "dependency_blocked": states["dependency_blocked"],
        },
        "dimensions": {
            name: {"total": counts["total"], "verified": counts["verified"]}
            for name, counts in sorted(dimensions.items())
        },
        "receipt_gate_complete": receipt_gate_complete,
        **({"dependency_stale_criteria": dependency_stale} if dependency_stale else {}),
        "ready_for_completion_attempt": receipt_gate_complete and len(verified) == total and not blockers,
        "checkpoint_blocker_count": len(blockers),
        "next_obligation": ready[0] if ready else None,
        "remaining_preview": rows[:MAX_PREVIEW],
        "remaining_count": len(rows),
        "preview_truncated": len(rows) > MAX_PREVIEW,
        "verified_receipts_preview": verified_receipts_preview,
        "verified_receipt_count": verified_receipt_count,
        "verified_receipts_truncated": verified_receipt_count > len(verified_receipts_preview),
    }


def contract_evidence_types(contract: Any) -> dict[str, str]:
    """Read explicit evidence kinds from the persisted structured contract."""
    profile = getattr(contract, "slo_profile", {})
    config = profile.get(EXECUTION_KEY) if isinstance(profile, Mapping) else None
    if not isinstance(config, Mapping):
        return {}
    return {
        criterion: metadata["evidence_type"]
        for criterion, metadata in config.get("units", {}).items()
        if isinstance(metadata, Mapping) and metadata.get("evidence_type") in EVIDENCE_TYPES
    }


def mutation_affected_criteria(
    criteria: Sequence[str], config: Mapping[str, Any],
    affected_paths: Sequence[str], affected_symbols: Sequence[str] = (),
    *, repository_root: str | None = None,
) -> set[str] | None:
    """Map exact file changes to graph obligations; return None on uncertainty."""
    if (not affected_paths or affected_symbols
            or any(type(path) is not str or not path or "\\" in path or path.startswith("/")
                   or any(part in {"", ".", ".."} for part in path.split("/"))
                   for path in affected_paths)):
        return None
    try:
        normalized = normalize_execution(criteria, dict(config))
    except (TypeError, ValueError):
        return None
    inventory = normalized.get("inventory")
    if (not isinstance(inventory, Mapping)
            or inventory.get("scope") not in {"repository", "changes"}
            or inventory.get("exclusions")
            or inventory.get("include_mapped_tests")
            or inventory.get("include_semantic_impact")
            or inventory.get("partition")):
        return None
    paths = set(affected_paths)
    resources = set(inventory.get("resources", ()))
    if not paths.issubset(resources):
        return None
    global_impact_files = {
        ".local-ai.toml", ".local-ai.worktree.toml", "pyproject.toml", "setup.cfg",
        "setup.py", "requirements.txt", "requirements-dev.txt", "uv.lock", "poetry.lock",
        "Pipfile", "Pipfile.lock", "package.json", "package-lock.json", "pnpm-lock.yaml",
        "yarn.lock", "Cargo.toml", "Cargo.lock", "go.mod", "go.sum", "Makefile",
        "CMakeLists.txt", "Dockerfile", "go.work", "tsconfig.json", "jsconfig.json",
        "pom.xml", "build.gradle", "build.gradle.kts", "settings.gradle",
        "settings.gradle.kts", "global.json", "Package.swift", "composer.json", "composer.lock",
    }
    if any(
        path.rsplit("/", 1)[-1] in global_impact_files
        or path.rsplit("/", 1)[-1].endswith((".csproj", ".sln", ".props", ".targets"))
        for path in paths
    ):
        return None

    python_suffix = ".py"
    language_suffixes = {
        ".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", ".go", ".rs",
        ".java", ".kt", ".kts", ".php", ".cs", ".c", ".h", ".cc", ".hh",
        ".cpp", ".hpp", ".hxx", ".cxx",
    }
    suffix_by_path = {path: "." + path.rsplit(".", 1)[-1].lower() if "." in path else "" for path in paths}
    python_paths = {path for path, suffix in suffix_by_path.items() if suffix == python_suffix}
    language_paths = {path for path, suffix in suffix_by_path.items() if suffix in language_suffixes}
    noncode_paths = paths - python_paths - language_paths
    if noncode_paths - {path for path in noncode_paths if path.lower().endswith((".md", ".txt"))}:
        return None
    impacted_paths = set(paths)
    if python_paths or language_paths:
        if not repository_root:
            return None
        if (python_paths and not inventory.get("include_python_imports")
                or language_paths and not inventory.get("include_language_imports")):
            return None
        try:
            from .execution_imports import (
                expand_import_dependents, language_import_dependents, python_import_dependents,
            )
            from .execution_inventory import repository_resources

            all_resources = repository_resources(repository_root)
            if inventory.get("scope") == "repository" and set(all_resources) != resources:
                return None
            deadline = time.monotonic() + 5.0
            if python_paths:
                reverse_python = python_import_dependents(
                    repository_root, all_resources, python_paths, deadline=deadline,
                )
                impacted_paths.update(expand_import_dependents(python_paths, reverse_python))
            if language_paths:
                reverse_language = language_import_dependents(
                    repository_root, all_resources, language_paths, deadline=deadline,
                )
                impacted_paths.update(expand_import_dependents(language_paths, reverse_language))
        except (OSError, RuntimeError, TypeError, ValueError):
            return None
        if not impacted_paths.issubset(resources):
            return None

    checks = inventory.get("checks", ())
    matrix = {f"{check['name']}: {resource}"
              for resource in resources for check in checks
              if isinstance(check, Mapping) and isinstance(check.get("name"), str)}
    if matrix != set(criteria):
        return None

    units = normalized["units"]
    impacted = {
        f"{check['name']}: {path}"
        for path in impacted_paths for check in checks
        if isinstance(check, Mapping) and isinstance(check.get("name"), str)
    }
    children: dict[str, set[str]] = defaultdict(set)
    for criterion, metadata in units.items():
        for dependency in metadata.get("depends_on", ()):
            children[dependency].add(criterion)
    queue = deque(impacted)
    while queue:
        dependency = queue.popleft()
        for child in children.get(dependency, ()):
            if child not in impacted:
                impacted.add(child)
                queue.append(child)
    return impacted


def consecutive_failed_verifications(
    receipts: Sequence[Any], *, criterion: str, now: float,
    repository_revision: str, mutation_generation: int, valid_owners: set[str],
    window_seconds: int = 900,
) -> int:
    """Advisory count from bounded newest-first persisted receipt history."""
    seen: set[str] = set()
    for receipt in receipts[:128]:
        if (receipt.criterion != criterion
                or receipt.repository_revision != repository_revision
                or receipt.mutation_generation != mutation_generation
                or (valid_owners and receipt.owner not in valid_owners)):
            continue
        if not now - window_seconds <= receipt.observed_at <= now:
            continue
        if receipt.passed:
            break
        seen.add(receipt.receipt_id)
    return len(seen)


def evidence_progress(
    *, created_at: float, now: float, active: bool, complete: bool,
    observed_receipt_times: Sequence[float], threshold_seconds: int = 900,
    repeated_failure_count: int = 0, repeated_checkpoint_count: int = 0,
) -> dict[str, Any]:
    """Advisory evidence age, not an estimate of effort or proof of stagnation."""
    last_observation = max([created_at, *(t for t in observed_receipt_times if 0 < t <= now)])
    elapsed = max(0, int(now - last_observation))
    status = "recent_or_not_active"
    if active and not complete:
        if repeated_failure_count >= 3:
            status = "repeated_failed_verification"
        elif repeated_checkpoint_count >= 4:
            status = "repeated_checkpoint_pattern"
        elif elapsed >= threshold_seconds:
            status = "no_recent_verified_evidence"
    return {
        "status": status,
        **({"consecutive_failed_verifications": repeated_failure_count} if repeated_failure_count else {}),
        **({"repeated_checkpoints": repeated_checkpoint_count} if repeated_checkpoint_count else {}),
        "seconds_since_verified_observation_or_creation": elapsed,
        "threshold_seconds": threshold_seconds,
        "advisory": True,
    }


def validate_criteria_revision(contract: Any, criteria: Sequence[str]) -> None:
    """Check the exact resulting structured contract before a plan is mutated."""
    from dataclasses import replace

    profile = getattr(contract, "slo_profile", {})
    if not isinstance(profile, Mapping) or EXECUTION_KEY not in profile:
        return
    candidate = replace(contract, acceptance_criteria=tuple(criteria))
    if (tuple(criteria) != candidate.acceptance_criteria
            or not set(contract.acceptance_criteria).issubset(candidate.acceptance_criteria)):
        raise ValueError("verified execution contract revisions must preserve existing obligations")


def execution_resume_summary(execution: Mapping[str, Any]) -> str:
    """Compact, explicit advisory handoff; no completion authorization."""
    if not execution:
        return "Verification status unavailable; call verify_completion before proceeding."
    counts = execution.get("coverage", {})
    problems = execution.get("problems", {})
    scope = execution.get("scope_check", {})
    inventory = execution.get("inventory", {})
    next_unit = execution.get("next_obligation")
    progress = execution.get("progress", {})
    parts = [
        "Verified execution (advisory snapshot; recheck with verify_completion):",
        f"coverage {counts.get('verified', 0)}/{counts.get('total', 0)}; "
        f"stale={counts.get('stale', 0)}; dependency-blocked={counts.get('dependency_blocked', 0)}; "
        f"open blocking problems={problems.get('blocking_open', 0)}",
        f"checkpoint blockers={execution.get('checkpoint_blocker_count', 0)}",
    ]
    if problems.get("deferred_open", 0) or problems.get("rejection_pending_evidence", 0):
        parts.append(f"Deferred open reports={problems.get('deferred_open', 0)}; "
                     f"rejections awaiting evidence={problems.get('rejection_pending_evidence', 0)}. "
                     "Dispositions never waive mandatory verification.")
    if isinstance(inventory, Mapping) and inventory.get("excluded_count", 0):
        parts.append(f"Explicit scope exclusions: {inventory['excluded_count']}; inspect task contract for rationale. "
                     "Coverage does not include excluded resources.")
    knowledge = execution.get("knowledge_check", {})
    if knowledge and knowledge.get("complete") is not True:
        parts.append(f"Required repository knowledge guard: {knowledge.get('status', 'unavailable')}; "
                     f"blocking findings={knowledge.get('blocking_count', 0)}. Inspect current knowledge before completion.")
    if scope and scope.get("complete") is not True:
        parts.append("Repository scope changed or unavailable; reconcile the scope before completion.")
    elif isinstance(next_unit, Mapping):
        parts.append(f"Next obligation: {next_unit.get('criterion', '')}")
        if next_unit.get("resource") and next_unit.get("check"):
            parts.append(f"Declared resource: {next_unit['resource']}; check: {next_unit['check']}")
        if next_unit.get("evidence_type"):
            parts.append(f"Required evidence: {next_unit['evidence_type']}")
        if next_unit.get("criterion") in problems.get("owner_handoff_criteria", []):
            parts.append("This confirmation requires an authorized task handoff to a different receipt owner.")
    elif execution.get("ready_for_completion_attempt") is True:
        parts.append("Evidence preview ready; run the authoritative completion gate.")
    else:
        parts.append("Completion not ready; inspect remaining obligations and blockers.")
    if progress.get("status") == "repeated_failed_verification":
        parts.append("Repeated failed verification of the next obligation; diagnose the failure before retrying.")
    if progress.get("status") == "repeated_checkpoint_pattern":
        parts.append("Repeated checkpoint pattern without new receipt mapping; diagnose the loop or hand off.")
    if progress.get("status") == "no_recent_verified_evidence":
        parts.append("No recent verified evidence; check for blocked or repetitive work.")
    return "\n".join(parts)
