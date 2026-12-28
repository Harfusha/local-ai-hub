"""Strict additive graph steering, with dependency-selective receipt retirement."""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
import math
from typing import Any

from .execution_problems import problem_confirmation_dependencies
from .verified_execution import EXECUTION_KEY, _canonical, _order

GRAPH_REVISION_KEY = "execution_graph_revision"


def revise_graph(contract: Any, patch: Any, *, problems: Any) -> tuple[Any, set[str]]:
    """Return a normalized candidate and criteria whose old proofs must retire.

    Inventory membership and existing prerequisites are immutable. Check and
    obligation metadata can change, but affected proofs and dependent proofs
    retire. Additional obligations and prerequisites only strengthen work.
    """
    if type(patch) is not dict or set(patch) - {"add_criteria", "units", "checks", "required_dimensions"}:
        raise ValueError("invalid execution graph amendment")
    old = contract.slo_profile.get(EXECUTION_KEY)
    if not isinstance(old, Mapping):
        raise ValueError("graph amendment requires verified execution")
    added = patch.get("add_criteria", [])
    if type(added) is not list:
        raise ValueError("add_criteria must be an array")
    for criterion in added:
        _canonical(criterion, "added criterion")
    existing = tuple(contract.acceptance_criteria)
    if len(set(added)) != len(added) or set(added) & set(existing):
        raise ValueError("added criteria must be unique and new")
    criteria = (*existing, *added)
    raw_check_updates = patch.get("checks", {})
    if type(raw_check_updates) is not dict:
        raise ValueError("checks amendment must be an object")
    old_inventory = old.get("inventory")
    candidate_inventory = dict(old_inventory) if isinstance(old_inventory, Mapping) else None
    if raw_check_updates and candidate_inventory is None:
        raise ValueError("check metadata amendments require an inventory")
    if raw_check_updates:
        assert candidate_inventory is not None
        checks = candidate_inventory.get("checks")
        if type(checks) is not list:
            raise ValueError("inventory checks are invalid")
        known = {check.get("name") for check in checks if isinstance(check, Mapping)}
        if set(raw_check_updates) - known:
            raise ValueError("check amendments must refer to exact inventory checks")
        amended_checks = []
        for check in checks:
            update = raw_check_updates.get(check["name"])
            if update is None:
                amended_checks.append(dict(check))
                continue
            if type(update) is not dict or set(update) - {
                "dimension", "evidence_type", "priority", "risk", "verification_cost",
            }:
                raise ValueError("invalid inventory check metadata amendment")
            amended_checks.append({**check, **update})
        candidate_inventory["checks"] = amended_checks
    raw_units = patch.get("units", {})
    if type(raw_units) is not dict or set(raw_units) - set(criteria):
        raise ValueError("amendment units must refer to exact criteria")
    units = {name: dict(metadata) for name, metadata in old.get("units", {}).items()}
    if raw_check_updates:
        assert candidate_inventory is not None
        for check in candidate_inventory["checks"]:
            name = check["name"]
            update = raw_check_updates.get(name)
            if update is None:
                continue
            for resource in candidate_inventory["resources"]:
                criterion = f"{name}: {resource}"
                units[criterion] = {**units.get(criterion, {}), **update}
    for name, amendment in raw_units.items():
        if type(amendment) is not dict or set(amendment) - {
            "dimension", "evidence_type", "priority", "risk", "verification_cost", "depends_on",
        }:
            raise ValueError("invalid graph amendment unit")
        previous = units.get(name, {})
        if name in existing:
            if "depends_on" in amendment:
                deps = amendment["depends_on"]
                if type(deps) is not list or any(type(dep) is not str for dep in deps):
                    raise ValueError("invalid graph amendment prerequisites")
                if not set(previous.get("depends_on", [])).issubset(deps):
                    raise ValueError("existing graph prerequisites cannot be removed")
        units[name] = {**previous, **amendment}
    dimensions = patch.get("required_dimensions", old["required_dimensions"])
    if (type(dimensions) is not list or any(type(item) is not str for item in dimensions)
            or not set(old["required_dimensions"]).issubset(dimensions)):
        raise ValueError("required dimensions cannot be removed")
    candidate = replace(contract, acceptance_criteria=criteria, slo_profile={
        **contract.slo_profile,
        EXECUTION_KEY: {**old, "units": units, "required_dimensions": dimensions,
                        **({"inventory": candidate_inventory} if raw_check_updates else {})},
    })
    new = candidate.slo_profile[EXECUTION_KEY]
    new_inventory = new.get("inventory")
    if (tuple(candidate.acceptance_criteria) != criteria
            or (isinstance(old_inventory, Mapping) and isinstance(new_inventory, Mapping)
                and {key: value for key, value in new_inventory.items() if key != "checks"}
                != {key: value for key, value in old_inventory.items() if key != "checks"})
            or ((old_inventory is None) != (new_inventory is None))):
        raise ValueError("graph amendment cannot modify inventory")
    if candidate == contract:
        raise ValueError("graph amendment has no effect")
    combined = {name: dict(new["units"].get(name, {})) for name in criteria}
    for name, predecessors in problem_confirmation_dependencies(problems).items():
        if name not in combined or set(predecessors) - set(criteria):
            raise ValueError("problem confirmation graph contains unknown criteria")
        combined[name]["depends_on"] = sorted(set(combined[name].get("depends_on", [])) | set(predecessors))
    order = _order(criteria, combined)
    retired = set(added)
    for name in order:
        previous = old["units"].get(name, {})
        current = new["units"].get(name, {})
        previous_deps = set(previous.get("depends_on", []))
        current_deps = set(current.get("depends_on", []))
        metadata_changed = any(
            previous.get(field) != current.get(field)
            for field in ("dimension", "evidence_type")
        )
        if (metadata_changed or previous_deps != current_deps
                or retired.intersection(combined[name].get("depends_on", []))):
            retired.add(name)
    return candidate, retired


def revision_proof_cutoffs(history: Any) -> dict[str, float]:
    """Derive persistent freshness floors; replayed retired receipts cannot count."""
    if type(history) is not list or len(history) > 100:
        raise ValueError("invalid graph revision history")
    result: dict[str, float] = {}
    for revision in history:
        if type(revision) is not dict:
            raise ValueError("invalid graph revision record")
        if "retired_criteria" not in revision:
            continue
        names = revision["retired_criteria"]
        observed = revision.get("recorded_at")
        if (type(names) is not list or len(names) > 512
                or any(type(name) is not str or not name for name in names)
                or not isinstance(observed, (int, float)) or type(observed) not in (int, float)
                or not math.isfinite(observed)
                or observed < 0):
            raise ValueError("invalid graph revision freshness floor")
        for name in names:
            result[name] = max(result.get(name, 0.0), float(observed))
    return result
