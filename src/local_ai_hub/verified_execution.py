"""Verified work graph projected from Agent OS contracts and receipt gates."""
from __future__ import annotations

from collections import Counter, defaultdict, deque
import hashlib
import json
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
    if semantic_manifest is not None:
        if type(semantic_manifest) is not dict or set(semantic_manifest) != {
            "status", "candidate_paths", "candidate_links", "analysis",
        }:
            raise ValueError("invalid server-compiled semantic impact manifest")
        paths = semantic_manifest["candidate_paths"]
        links = semantic_manifest["candidate_links"]
        analysis = semantic_manifest["analysis"]
        if (semantic_manifest["status"] != "conservative_full_repository"
                or type(paths) is not list or any(type(path) is not str for path in paths)
                or paths != sorted(set(paths)) or type(links) is not list
                or type(analysis) is not dict
                or set(analysis) != {"status", "coverage_complete", "dependency_graph_complete", "truncated", "confidence", "freshness"}
                or type(analysis.get("status")) is not str
                or analysis.get("status") not in {"unavailable", "candidate_scan"}
                or any(type(analysis.get(key)) is not bool for key in (
                    "coverage_complete", "dependency_graph_complete", "truncated",
                ))
                or type(analysis.get("confidence")) not in {int, float}
                or not 0 <= analysis["confidence"] <= 1):
            raise ValueError("invalid server-compiled semantic impact manifest")
        freshness = analysis["freshness"]
        if (type(freshness) is not dict
                or set(freshness) != {"status", "checked_paths", "verified_count", "stale_count", "unknown_count"}
                or freshness.get("status") not in {
                    "verified_current", "stale", "unknown", "not_checked",
                    "verification_incomplete", "verification_budget_exceeded",
                }
                or any(type(freshness.get(key)) is not int or freshness[key] < 0
                       for key in ("checked_paths", "verified_count", "stale_count", "unknown_count"))
                or freshness["checked_paths"] != freshness["verified_count"] + freshness["stale_count"]
                or (freshness["status"] == "verified_current" and (
                    freshness["verified_count"] == 0 or freshness["stale_count"] or freshness["unknown_count"]
                ))
                or (freshness["status"] == "stale" and not freshness["stale_count"])
                or (freshness["status"] == "unknown" and not freshness["unknown_count"])
                or (freshness["status"] == "not_checked" and any(
                    freshness[key] for key in ("checked_paths", "verified_count", "stale_count", "unknown_count")
                ))
                or (freshness["status"] == "verification_budget_exceeded" and (
                    freshness["checked_paths"] or not freshness["unknown_count"]
                ))
                or (freshness["status"] == "verification_incomplete" and not freshness["unknown_count"])):
            raise ValueError("invalid server-compiled semantic impact freshness")
        seen_links: set[tuple[str, str]] = set()
        for link in links:
            if (type(link) is not dict or set(link) != {
                    "path", "relation", "symbols", "count", "edge_kinds", "edge_evidence",
                }
                    or type(link.get("path")) is not str or link["path"] not in paths
                    or type(link.get("relation")) is not str
                    or link.get("relation") not in {"likely_dependent", "suggested_test"}
                    or type(link.get("symbols")) is not list
                    or len(link["symbols"]) > 8
                    or any(type(symbol) is not str or not symbol or len(symbol) > 128 for symbol in link["symbols"])
                    or len(set(link["symbols"])) != len(link["symbols"])
                    or type(link.get("count")) is not int or link["count"] < 0
                    or type(link.get("edge_kinds")) is not list or len(link["edge_kinds"]) > 4
                    or link["edge_kinds"] != sorted(set(link["edge_kinds"]))
                    or any(kind not in {"calls", "imports", "inherits", "implements"} for kind in link["edge_kinds"])
                    or type(link.get("edge_evidence")) is not list or len(link["edge_evidence"]) > 8):
                raise ValueError("invalid semantic impact candidate link")
            evidence_keys: set[tuple[str, str, str, int]] = set()
            for edge in link["edge_evidence"]:
                if (type(edge) is not dict or set(edge) != {"kind", "source", "target", "line"}
                        or edge.get("kind") not in link["edge_kinds"]
                        or type(edge.get("source")) is not str or not edge["source"] or len(edge["source"]) > 128
                        or type(edge.get("target")) is not str or not edge["target"] or len(edge["target"]) > 128
                        or type(edge.get("line")) is not int or edge["line"] < 1):
                    raise ValueError("invalid semantic impact edge evidence")
                evidence_identity = (edge["kind"], edge["source"], edge["target"], edge["line"])
                if evidence_identity in evidence_keys:
                    raise ValueError("duplicate semantic impact edge evidence")
                evidence_keys.add(evidence_identity)
            identity = (link["path"], link["relation"])
            if identity in seen_links:
                raise ValueError("duplicate semantic impact candidate link")
            seen_links.add(identity)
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
    if exclusions and scope == "declared":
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
    if semantic_manifest is not None and not set(semantic_manifest["candidate_paths"]).issubset(resources):
        raise ValueError("semantic impact candidates must belong to the verified inventory")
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
        if type(check) is not dict or set(check) - {"name", "dimension", "priority", "risk", "verification_cost", "depends_on", "evidence_type"}:
            raise ValueError("invalid inventory check")
        name = _canonical(check.get("name"), "check name", 100)
        if ":" in name or name in check_names:
            raise ValueError("inventory check names must be unique and cannot contain ':'")
        check_names.add(name)
        dimension = _canonical(check.get("dimension", "general"), "dimension", 64)
        priority = check.get("priority", 0)
        if type(priority) is not int or not 0 <= priority <= 100:
            raise ValueError("inventory check priority must be an integer from 0 to 100")
        risk = check.get("risk")
        if risk is not None and (type(risk) is not int or not 1 <= risk <= 100):
            raise ValueError("inventory check risk must be an integer from 1 to 100")
        verification_cost = check.get("verification_cost")
        if verification_cost is not None and (type(verification_cost) is not int or not 1 <= verification_cost <= 100):
            raise ValueError("inventory check verification_cost must be an integer from 1 to 100")
        dependencies = check.get("depends_on", [])
        if type(dependencies) is not list or len(dependencies) > 64:
            raise ValueError("check dependencies must be a bounded array")
        for dependency in dependencies:
            _canonical(dependency, "check dependency", 100)
        if len(set(dependencies)) != len(dependencies) or name in dependencies:
            raise ValueError("invalid check dependencies")
        evidence = check.get("evidence_type")
        if type(evidence) is not str or evidence not in EVIDENCE_TYPES:
            raise ValueError("every inventory check requires an explicit evidence_type")
        normalized_checks.append({
            "name": name, "dimension": dimension, "priority": priority,
            **({"risk": risk} if risk is not None else {}),
            **({"verification_cost": verification_cost} if verification_cost is not None else {}),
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
            if "risk" in check:
                expected["risk"] = check["risk"]
            if "verification_cost" in check:
                expected["verification_cost"] = check["verification_cost"]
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
            "exclusions": exclusions,
            **({"exclusion_policy_sha256": exclusion_policy_digest} if exclusions else {}),
        },
    }


def normalize_execution(criteria: Sequence[str], raw: Any) -> dict[str, Any]:
    """Validate a complete contract with an explicit evidence kind per criterion."""
    if type(raw) is not dict or set(raw) - {"version", "profile", "units", "required_dimensions", "inventory", "host_continuation", "knowledge_guard", "require_independent_critic"}:
        raise ValueError("invalid verified_execution contract")
    expanded, raw = expand_declared_inventory(criteria, raw)
    if tuple(criteria) != expanded:
        raise ValueError("inventory criteria must be present in the goal contract")
    if "version" not in raw or type(raw["version"]) is not int or raw["version"] != 1:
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
    require_independent_critic = raw.get("require_independent_critic", False)
    if type(require_independent_critic) is not bool:
        raise ValueError("require_independent_critic must be a boolean")
    supplied = raw.get("units", {})
    if type(supplied) is not dict or set(supplied) - set(criteria):
        raise ValueError("execution units must refer to exact acceptance criteria")
    if (set(criteria) - set(supplied)
            or any(not isinstance(metadata, dict) or type(metadata.get("evidence_type")) is not str
                   or metadata.get("evidence_type") not in EVIDENCE_TYPES
                   for metadata in supplied.values())):
        raise ValueError("every criterion requires an explicit evidence_type")
    units: dict[str, dict[str, Any]] = {}
    for criterion, metadata in supplied.items():
        if type(metadata) is not dict or set(metadata) - {"dimension", "depends_on", "priority", "risk", "verification_cost", "evidence_type", "parent", "symbols"}:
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
        risk = metadata.get("risk")
        if risk is not None and (type(risk) is not int or not 1 <= risk <= 100):
            raise ValueError("execution risk must be an integer from 1 to 100")
        verification_cost = metadata.get("verification_cost")
        if verification_cost is not None and (type(verification_cost) is not int or not 1 <= verification_cost <= 100):
            raise ValueError("verification_cost must be an integer from 1 to 100")
        evidence = metadata.get("evidence_type")
        if type(evidence) is not str or evidence not in EVIDENCE_TYPES:
            raise ValueError("unsupported execution unit evidence_type")
        parent = metadata.get("parent")
        if parent is not None:
            _canonical(parent, "parent obligation")
            if parent not in criteria or parent == criterion:
                raise ValueError("invalid execution parent obligation")
        symbols = metadata.get("symbols", [])
        inventory = raw.get("inventory")
        inventory_paths = set(inventory.get("resources", [])) if isinstance(inventory, dict) else None
        if type(symbols) is not list or len(symbols) > 64:
            raise ValueError("execution symbols must be a bounded array")
        symbol_targets = []
        for target in symbols:
            if type(target) is not dict or set(target) != {"path", "name_path"}:
                raise ValueError("execution symbol target requires path and name_path")
            path = _canonical(target["path"], "symbol path", 360)
            name_path = _canonical(target["name_path"], "symbol name_path", 240)
            if ("\\" in path or path.startswith("/")
                    or any(part in {"", ".", ".."} for part in path.split("/"))
                    or (inventory_paths is not None and path not in inventory_paths)):
                raise ValueError("execution symbol path must be in the declared inventory")
            symbol_targets.append({"path": path, "name_path": name_path})
        symbol_targets.sort(key=lambda item: (item["path"], item["name_path"]))
        if len({(item["path"], item["name_path"]) for item in symbol_targets}) != len(symbol_targets):
            raise ValueError("duplicate execution symbol target")
        units[criterion] = {"dimension": dimension, "depends_on": list(dependencies), "priority": priority,
                            **({"risk": risk} if risk is not None else {}),
                            **({"verification_cost": verification_cost} if verification_cost is not None else {}),
                            **({"evidence_type": evidence} if evidence is not None else {}),
                            **({"symbols": symbol_targets} if symbol_targets else {}),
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
    if require_independent_critic:
        normalized["require_independent_critic"] = True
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
    blocking_criteria: Sequence[str] = (),
    obligation_offset: int = 0,
    obligation_limit: int = MAX_PREVIEW,
) -> dict[str, Any]:
    """Compute coverage from the canonical evaluator, never from claimed progress."""
    if type(obligation_offset) is not int or obligation_offset < 0:
        raise ValueError("obligation_offset must be a non-negative integer")
    if type(obligation_limit) is not int or not 1 <= obligation_limit <= MAX_PREVIEW:
        raise ValueError(f"obligation_limit must be between 1 and {MAX_PREVIEW}")
    normalized = normalize_execution(criteria, config)
    units = normalized["units"]
    preferred_blockers = set(blocking_criteria)
    if (len(preferred_blockers) != len(blocking_criteria)
            or any(type(criterion) is not str or criterion not in units for criterion in blocking_criteria)):
        raise ValueError("blocking criteria must be unique members of the execution contract")
    pending_dependencies = [dependency for criterion in preferred_blockers
                            for dependency in units[criterion]["depends_on"]]
    while pending_dependencies:
        dependency = pending_dependencies.pop()
        if dependency not in preferred_blockers:
            preferred_blockers.add(dependency)
            pending_dependencies.extend(units[dependency]["depends_on"])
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
    obligation_rows: list[dict[str, Any]] = []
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
            "depends_on": list(dependencies),
            **({"verification_cost": metadata["verification_cost"]}
               if "verification_cost" in metadata else {}),
            **({"risk": metadata["risk"]} if "risk" in metadata else {}),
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
        obligation_rows.append(row)
        if status != "verified":
            rows.append(row)
        if status in {"unverified", "stale"}:
            ready.append(row)
    ready.sort(key=lambda row: (row["criterion"] not in preferred_blockers,
                                -row["priority"], -row["dependent_count"],
                                -row.get("risk", 0),
                                row.get("verification_cost", 101),
                                row["criterion"]))
    total = len(ordered)
    page_offset = min(obligation_offset, total)
    obligation_page = obligation_rows[page_offset:page_offset + obligation_limit]
    next_offset = page_offset + len(obligation_page)
    snapshot_id = hashlib.sha256(json.dumps({
        "profile": normalized["profile"],
        "rows": obligation_rows,
        "receipt_gate_complete": receipt_gate_complete,
        "blockers": list(blockers),
    }, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()
    inventory_summary = ({
        "authority": "declared", "resources": len(inventory["resources"]),
        **({"impact_analysis": "static_python_imports"} if inventory.get("include_python_imports") else {}),
        "excluded_count": len(inventory["exclusions"]),
        "exclusions_preview": inventory["exclusions"][:MAX_PREVIEW],
        "checks": len(inventory["checks"]),
        "obligations": len(inventory["resources"]) * len(inventory["checks"]),
        **({"semantic_impact": {
            "status": "candidate_only",
            "coverage": "conservative_full_repository",
            "analysis": dict(inventory["semantic_impact"]["analysis"]),
            "candidate_count": len(inventory["semantic_impact"]["candidate_links"]),
            "candidate_links_preview": inventory["semantic_impact"]["candidate_links"][:MAX_PREVIEW],
            "preview_truncated": len(inventory["semantic_impact"]["candidate_links"]) > MAX_PREVIEW,
        }} if "semantic_impact" in inventory else {}),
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
        "obligations_preview": obligation_page,
        "obligation_page": {
            "offset": page_offset, "limit": obligation_limit, "total": total,
            "next_offset": next_offset if next_offset < total else None,
            "has_more": next_offset < total, "snapshot_id": snapshot_id,
        },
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
        "Gemfile", "Gemfile.lock", ".ruby-version", "Rakefile",
    }
    if any(
        path.rsplit("/", 1)[-1] in global_impact_files
        or path.rsplit("/", 1)[-1].endswith(".gemspec")
        or path.rsplit("/", 1)[-1].endswith((".csproj", ".sln", ".props", ".targets"))
        for path in paths
    ):
        return None

    python_suffix = ".py"
    language_suffixes = {
        ".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", ".go", ".rs", ".rb",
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
    repeated_checkpoint_cycle_count: int = 0, repeated_completion_attempt_count: int | None = 0,
    checkpoint_churn_count: int = 0,
    checkpoint_blocker_count: int = 0,
    blocking_problem_count: int = 0,
    active_operation_count: int | None = 0,
    scope_drift: bool = False, scope_incomplete: bool = False, knowledge_incomplete: bool = False,
) -> dict[str, Any]:
    """Advisory evidence age, not an estimate of effort or proof of stagnation."""
    last_observation = max([created_at, *(t for t in observed_receipt_times if 0 < t <= now)])
    elapsed = max(0, int(now - last_observation))
    status = "recent_or_not_active"
    if (active or checkpoint_blocker_count > 0) and not complete:
        if blocking_problem_count > 0:
            status = "open_blocking_problem"
        elif checkpoint_blocker_count > 0:
            status = "checkpoint_blocked"
        elif scope_drift:
            status = "scope_drift"
        elif scope_incomplete:
            status = "scope_incomplete"
        elif knowledge_incomplete:
            status = "knowledge_incomplete"
        elif repeated_failure_count >= 3:
            status = "repeated_failed_verification"
        elif repeated_completion_attempt_count is not None and repeated_completion_attempt_count >= 3:
            status = "repeated_completion_attempts"
        elif type(active_operation_count) is int and active_operation_count > 0:
            status = "active_operation"
        elif repeated_checkpoint_cycle_count >= 4:
            status = "checkpoint_cycle"
        elif repeated_checkpoint_count >= 4:
            status = "repeated_checkpoint_pattern"
        elif checkpoint_churn_count >= 6:
            status = "checkpoint_churn_without_evidence"
        elif repeated_completion_attempt_count is None:
            status = "completion_attempt_history_unavailable"
        elif elapsed >= threshold_seconds:
            status = "no_recent_verified_evidence"
    recommendations = {
        "open_blocking_problem": "Resolve the blocking problem or record an authorized signed disposition before proceeding.",
        "checkpoint_blocked": "Resolve the checkpoint blocker or wait for its approval before proceeding.",
        "scope_drift": "Reconcile the changed repository inventory, then verify affected obligations before proceeding.",
        "scope_incomplete": "Restore a complete approved inventory or revise the task scope through authorized steering.",
        "knowledge_incomplete": "Review the reported knowledge gap or contradiction and resolve it with current evidence.",
        "repeated_failed_verification": "Change the verification approach or record the blocker; do not repeat the same check.",
        "repeated_completion_attempts": "Stop retrying completion against the same evidence snapshot; resolve the blockers or obtain new evidence first.",
        "completion_attempt_history_unavailable": "Completion-attempt history is incomplete; inspect the task event stream before retrying completion.",
        "active_operation": "Wait for the task-bound operation to finish, or inspect its job state before changing strategy.",
        "checkpoint_cycle": "Stop alternating steps; choose the current unresolved obligation and produce new evidence or a concrete blocker.",
        "repeated_checkpoint_pattern": "Choose the current unresolved obligation and record new evidence or a concrete blocker.",
        "checkpoint_churn_without_evidence": "Confirm no long-running operation or approval wait is active; otherwise choose one unresolved obligation and obtain a verified receipt before changing checkpoints.",
        "no_recent_verified_evidence": "Check for an active long-running operation or approval wait before changing strategy.",
    }
    return {
        "status": status,
        **({"blocking_problems": blocking_problem_count} if blocking_problem_count else {}),
        **({"checkpoint_blockers": checkpoint_blocker_count} if checkpoint_blocker_count else {}),
        **({"active_operation_count": active_operation_count}
           if type(active_operation_count) is int and active_operation_count > 0 else {}),
        **({"consecutive_failed_verifications": repeated_failure_count} if repeated_failure_count else {}),
        **({"repeated_checkpoints": repeated_checkpoint_count} if repeated_checkpoint_count else {}),
        **({"repeated_checkpoint_cycle": repeated_checkpoint_cycle_count} if repeated_checkpoint_cycle_count else {}),
        **({"checkpoint_churn_count": checkpoint_churn_count} if checkpoint_churn_count else {}),
        **({"repeated_completion_attempts": repeated_completion_attempt_count}
           if repeated_completion_attempt_count else {}),
        **({"recommended_action": recommendations[status]} if status in recommendations else {}),
        "seconds_since_verified_observation_or_creation": elapsed,
        "threshold_seconds": threshold_seconds,
        "advisory": True,
    }


def validate_criteria_revision(
    contract: Any, criteria: Sequence[str], *, candidate_contract: Any | None = None,
) -> None:
    """Check the exact resulting structured contract before a plan is mutated."""
    from dataclasses import replace

    profile = getattr(contract, "slo_profile", {})
    if not isinstance(profile, Mapping) or EXECUTION_KEY not in profile:
        return
    if type(criteria) not in (tuple, list) or not 1 <= len(criteria) <= MAX_OBLIGATIONS:
        raise ValueError("verified_execution requires unique, nonempty bounded acceptance criteria")
    criteria = tuple(_canonical(item, "criterion") for item in criteria)
    if len(set(criteria)) != len(criteria):
        raise ValueError("verified_execution requires unique, nonempty bounded acceptance criteria")
    if not set(contract.acceptance_criteria).issubset(criteria):
        raise ValueError("verified execution contract revisions must preserve existing obligations")
    candidate = candidate_contract or replace(contract, acceptance_criteria=criteria)
    if criteria != candidate.acceptance_criteria:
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
    migration = execution.get("migration_recovery")
    if isinstance(migration, Mapping) and migration.get("required") is True:
        parts.append(
            f"Update migration requires owner review: {migration.get('reason', '')} "
            f"Action: {migration.get('action', '')}"
        )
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
    blocking_count = problems.get("blocking_open", 0)
    has_blocking_problems = type(blocking_count) is int and blocking_count > 0
    if has_blocking_problems:
        parts.append("Next action: resolve open blocking problem reports before continuing verification.")
        preview = problems.get("open_preview", [])
        blocking_preview = [
            item for item in preview
            if isinstance(item, Mapping) and item.get("blocking") is True
        ] if isinstance(preview, list) else []
        for item in blocking_preview[:3]:
            if type(item.get("id")) is str and type(item.get("criterion")) is str:
                parts.append(f"Blocking problem {item['id']} affects criterion {item['criterion']}.")
        if blocking_count > min(len(blocking_preview), 3):
            parts.append("Inspect the remaining blocking problem reports for their exact next steps.")
    if scope and scope.get("complete") is not True:
        parts.append("Repository scope changed or unavailable; reconcile the scope before completion.")
    elif not has_blocking_problems:
        if isinstance(next_unit, Mapping):
            parts.append(f"Next obligation: {next_unit.get('criterion', '')}")
            if next_unit.get("resource") and next_unit.get("check"):
                parts.append(f"Declared resource: {next_unit['resource']}; check: {next_unit['check']}")
            if next_unit.get("evidence_type"):
                parts.append(f"Required evidence: {next_unit['evidence_type']}")
            if type(next_unit.get("risk")) is int and 1 <= next_unit["risk"] <= 100:
                parts.append(f"Declared risk score: {next_unit['risk']}/100")
            if type(next_unit.get("verification_cost")) is int and 1 <= next_unit["verification_cost"] <= 100:
                parts.append(f"Declared verification cost estimate: {next_unit['verification_cost']}/100")
            if next_unit.get("criterion") in problems.get("owner_handoff_criteria", []):
                parts.append("This confirmation requires an authorized task handoff to a different receipt owner.")
        elif execution.get("ready_for_completion_attempt") is True:
            parts.append("Evidence preview ready; run the authoritative completion gate.")
        else:
            parts.append("Completion not ready; inspect remaining obligations and blockers.")
    if progress.get("status") == "checkpoint_blocked":
        parts.append("Checkpoint blocker is recorded; resolve it or wait for its approval before proceeding.")
    if progress.get("status") == "active_operation":
        parts.append("A task-bound async operation is queued or running; inspect its state before repeating work.")
    if progress.get("status") == "repeated_failed_verification":
        parts.append("Repeated failed verification of the next obligation; diagnose the failure before retrying.")
    if progress.get("status") == "repeated_completion_attempts":
        parts.append("Repeated completion attempts against the same evidence snapshot; resolve blockers or obtain new evidence first.")
    if progress.get("status") == "completion_attempt_history_unavailable":
        parts.append("Completion-attempt history is incomplete; inspect the task event stream before retrying completion.")
    if progress.get("status") == "repeated_checkpoint_pattern":
        parts.append("Repeated checkpoint pattern without new receipt mapping; diagnose the loop or hand off.")
    if progress.get("status") == "checkpoint_churn_without_evidence":
        parts.append("Checkpoint churn without verified evidence; confirm no operation or approval wait is active, then return to one unresolved obligation.")
    if progress.get("status") == "no_recent_verified_evidence":
        parts.append("No recent verified evidence; check for blocked or repetitive work.")
    return "\n".join(parts)
