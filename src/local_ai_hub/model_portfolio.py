"""Bounded, side-effect-free portfolio planning from the shared manifest.

This produces recommendations only. Provisioning, deletion and model ownership
remain with setup and installation transactions; no inference is performed here.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any


def _positive_int(value: Any) -> int:
    return value if type(value) is int and value > 0 else 0


def _coverage_key(route: Mapping[str, Any]) -> tuple[str, ...]:
    return tuple(str(route.get(key, "")) for key in
                 ("task_kind", "purpose", "language", "domain", "modality"))


def plan_model_portfolio(
    manifest: Mapping[str, Any], installed: Sequence[Mapping[str, Any]], *,
    max_models: int = 3, disk_budget_bytes: int = 0, memory_budget_bytes: int = 0,
    required_tasks: Sequence[str] = (), authorized_candidates: Sequence[Mapping[str, Any]] = (),
) -> dict[str, Any]:
    """Choose an inclusion-minimal installed set covering qualified task scopes.

    Search is bounded to the manifest's routes, not an external catalog. Quality
    has already passed the task rubric. Selection prioritizes required task
    coverage, then new covered scopes, then measured cost. It never uses model
    size as evidence of competence and never treats a role label as a new weight.
    """
    if type(max_models) is not int or not 1 <= max_models <= 16:
        raise ValueError("max_models must be between 1 and 16")
    if any(type(value) is not int or value < 0 for value in (disk_budget_bytes, memory_budget_bytes)):
        raise ValueError("resource limits must be nonnegative integers")
    if not isinstance(required_tasks, (list, tuple)) or any(type(kind) is not str for kind in required_tasks):
        raise ValueError("required_tasks must contain task names")
    inventory = [item for item in installed if isinstance(item, Mapping)] if isinstance(installed, (list, tuple)) else []
    if len(inventory) > 512 or len(authorized_candidates) > 128:
        raise ValueError("portfolio candidate set exceeds its explicit bound")
    by_digest: dict[str, dict[str, Any]] = {}
    tasks = manifest.get("tasks", {}) if isinstance(manifest, Mapping) else {}
    for kind, cell in tasks.items() if isinstance(tasks, Mapping) else ():
        if not isinstance(cell, Mapping) or cell.get("state") != "green":
            continue
        for route in cell.get("routes", ()):
            if not isinstance(route, Mapping):
                continue
            digest = route.get("model_digest")
            if type(digest) is not str or not digest:
                continue
            weights = [item for item in inventory if item.get("model_digest") == digest
                       and item.get("installed") is True and item.get("identity_verified") is True]
            if not weights:
                continue
            sizes = [_positive_int(item.get("size_bytes")) for item in weights]
            size = max(sizes, default=0)
            if not size:
                continue
            perf = route.get("performance", {})
            perf = perf if isinstance(perf, Mapping) else {}
            peak = _positive_int(perf.get("peak_memory_bytes"))
            if not peak or (memory_budget_bytes and peak > memory_budget_bytes):
                continue
            entry = by_digest.setdefault(digest, {
                "model_digest": digest, "models": set(), "size_bytes": size,
                "coverage": set(), "task_kinds": set(), "routes": [], "p95_total_ms": 0.0,
                "peak_memory_bytes": peak,
            })
            entry["models"].add(route["model"])
            entry["coverage"].add(_coverage_key(route))
            entry["task_kinds"].add(kind)
            entry["routes"].append(dict(route))
            entry["size_bytes"] = max(entry["size_bytes"], size)
            entry["peak_memory_bytes"] = max(entry["peak_memory_bytes"], peak)
            # This is a conservative representative measured route cost, not a
            # synthetic semantic quality score or a sum of simultaneous loads.
            entry["p95_total_ms"] = max(entry["p95_total_ms"], float(route.get("p95_total_ms", 0)))
    candidates = list(by_digest.values())
    candidates.sort(key=lambda entry: entry["model_digest"])
    if len(candidates) > 64:
        raise ValueError("portfolio has more than 64 eligible weight identities")
    selected: list[dict[str, Any]] = []
    covered: set[tuple[str, ...]] = set()
    covered_kinds: set[str] = set()
    required = set(required_tasks)
    remaining_disk = disk_budget_bytes
    while len(selected) < max_models:
        feasible = [entry for entry in candidates if entry not in selected and entry["coverage"] - covered
                    and (not disk_budget_bytes or entry["size_bytes"] <= remaining_disk)]
        if not feasible:
            break
        feasible.sort(key=lambda entry: (
            -len((entry["task_kinds"] & required) - covered_kinds),
            -len(entry["coverage"] - covered), entry["p95_total_ms"],
            entry["size_bytes"], entry["model_digest"],
        ))
        chosen = feasible[0]
        selected.append(chosen)
        covered.update(chosen["coverage"])
        covered_kinds.update(chosen["task_kinds"])
        if disk_budget_bytes:
            remaining_disk -= chosen["size_bytes"]
    # Greedy set cover can retain a model made redundant by a later choice.
    # Remove those weights without sacrificing any obtained task scope.
    for entry in tuple(reversed(selected)):
        others: set[tuple[str, ...]] = set()
        for candidate in selected:
            if candidate is not entry:
                others.update(candidate["coverage"])
        if entry["coverage"] <= others:
            selected.remove(entry)
    selected_digests = {entry["model_digest"] for entry in selected}
    alternatives: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in inventory:
        digest = item.get("model_digest")
        if type(digest) is not str or digest in selected_digests or digest in seen:
            continue
        seen.add(digest)
        alternatives.append({"model": item.get("model"), "model_digest": digest,
                             "reason": "qualified_optional_alternative" if digest in by_digest else "installed_unqualified_or_outside_budget",
                             "preserve_existing": True})
    for item in authorized_candidates:
        if not isinstance(item, Mapping) or item.get("evaluation_authorized") is not True:
            continue
        alternatives.append({"model": item.get("model"), "model_digest": item.get("model_digest"),
                             "reason": "evaluation_candidate_requires_download_consent",
                             "download_required": True, "qualified": False})
    return {
        "schema_version": 1, "generation_id": manifest.get("generation_id"),
        "selected": [{"model_digest": entry["model_digest"], "models": sorted(entry["models"]),
                      "size_bytes": entry["size_bytes"], "task_kinds": sorted(entry["task_kinds"]),
                      "routes": entry["routes"], "reason": "installed_qualified_task_coverage"}
                     for entry in selected],
        "alternatives": alternatives,
        "covered_task_kinds": sorted(covered_kinds), "missing_required_tasks": sorted(required - covered_kinds),
        "disk_bytes": sum(entry["size_bytes"] for entry in selected),
        "max_loaded_models": 1, "download_plan": [], "requires_download_consent": True,
        "selection_scope": "bounded_inclusion_minimal_qualified_coverage",
    }
