"""Project signed, compatible preprocessing recipes into stock discovery."""
from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
import re
from statistics import median

from .recipe_candidate_store import RecipeCandidateStore
from .recipe_discovery import _qualified_portable_failures
from .recipe_metrics import aggregate_optional
from .recipe_qualification_gate import valid_portable_requirements
from .recipe_stock_command import catalog_recipe_variant

_SHA = re.compile(r"[0-9a-f]{64}\Z")


def _project(record: dict, base: dict, hardware: dict | None) -> dict | None:
    review, rows = record.get("qualification_review"), record.get("benchmark_evidence")
    if (not isinstance(review, dict) or review.get("schema") != "hub-recipe-qualification-review/1"
            or review.get("status") != "promotion_ready" or review.get("activation_authorized") is not False
            or not valid_portable_requirements(review.get("portable_requirements"))
            or not isinstance(rows, list) or not 3 <= len(rows) <= 5):
        return None
    body = {key: value for key, value in review.items() if key != "review_sha256"}
    digest = hashlib.sha256(json.dumps(body, sort_keys=True, ensure_ascii=False,
                                      separators=(",", ":"), allow_nan=False).encode()).hexdigest()
    workload = review.get("workload_sha256")
    if (review.get("review_sha256") != digest or not isinstance(workload, str) or not _SHA.fullmatch(workload)
            or record.get("qualification_status") != "qualified" or record.get("role") not in base.get("roles", ())
            or record.get("candidate_id") != base["id"]
            or any(record.get(key) != base.get(key) for key in
                   ("model_identity", "runtime_identity", "capability_predicates"))
            or any(not isinstance(row, dict) or row.get("experiment_id") != review.get("candidate_experiment_id")
                   for row in rows)
            or sorted(row.get("receipt_sha256", "") for row in rows) != review.get("candidate_receipt_sha256")):
        return None
    try:
        catalog_recipe_variant(base, record.get("recipe"))
    except ValueError:
        return None
    quality = [row.get("quality_score") for row in rows]
    duration = [row.get("duration_ms") for row in rows]
    if (any(type(v) not in (int, float) or not math.isfinite(v) or not 0 <= v <= 1 for v in quality)
            or any(type(v) not in (int, float) or not math.isfinite(v) or v <= 0 for v in duration)):
        return None
    projected = {**base, "recipe": dict(record["recipe"]), "experiment_options": [],
                 "qualification_status": "qualified", "qualification_evidence": record["version"],
                 "qualified_portable_requirements": review["portable_requirements"],
                 "activation_authorized": False}
    if hardware is not None and _qualified_portable_failures(projected, hardware):
        return None
    version = record["version"]
    projected["qualified_measurement"] = {
        **aggregate_optional(rows), "candidate_id": base["id"], "measurement_id": version,
        "experiment_id": review["candidate_experiment_id"], "receipt_sha256": version,
        "comparison_key": workload, "quality_score": min(quality), "duration_ms": median(duration),
        "stable_repeated_runs": True, "completed": True, "truncated": False, "fallback_used": False,
        "synthetic": False, "native_execution": True, "physical_device_placement": True, "cleanup_confirmed": True,
    }
    return projected


def attach_incompatible_recipes(result: dict, recipes: list[dict]) -> None:
    guidance = result.get("fallback_guidance")
    if not isinstance(guidance, dict) or not recipes:
        return
    signed = sorted(recipes, key=lambda row: (len(row["differences"]), row["candidate_id"], row["qualified_version"]))
    guidance["nearest_qualified_recipes"] = (signed + guidance.get("nearest_qualified_recipes", []))[:5]


def qualified_preprocessing_candidates(state: Path | None, candidates: list[dict], hardware: dict, *,
                                       trusted_public_keys: tuple[str, ...] = (),
                                       preferred_version: str | None = None,
                                       incompatible_recipes: list[dict] | None = None) -> list[dict]:
    """Use only signed, compatible catalog variants; leave ambiguous workloads unselected."""
    from .recipe_qualification_signatures import bundled_signed_recipes, verify_recipe_record
    if preferred_version is not None and (not isinstance(preferred_version, str) or not _SHA.fullmatch(preferred_version)):
        raise ValueError("recipe_qualified_version_invalid")
    records = [row for row in (RecipeCandidateStore(state).list_versions() if state is not None else [])
               if verify_recipe_record(state, row, trusted_public_keys=trusted_public_keys)]
    versions = {row["version"] for row in records}
    for bundle in bundled_signed_recipes(trusted_public_keys=trusted_public_keys):
        row = bundle["record"]
        if row["version"] not in versions:
            records.append(row)
            versions.add(row["version"])
    result = []
    selected = False
    for base in candidates:
        matches = []
        for row in records:
            if preferred_version is not None and row.get("version") != preferred_version:
                continue
            projected = _project(row, base, None)
            if projected is None:
                continue
            failures = _qualified_portable_failures(projected, hardware)
            if failures:
                if incompatible_recipes is not None:
                    incompatible_recipes.append({
                        "candidate_id": base["id"], "model_id": base.get("model_id"),
                        "backend_id": base.get("backend_id"), "recipe": projected["recipe"],
                        "differences": failures, "resource_gaps": [],
                        "qualification_evidence": "signed_verified",
                        "qualified_version": projected["qualification_evidence"],
                        "portable_requirements": projected["qualified_portable_requirements"],
                        "compatible_on_this_host": False, "activation_authorized": False,
                    })
                continue
            matches.append(projected)
        if len({item["qualified_measurement"]["comparison_key"] for item in matches}) > 1:
            matches = []
        if matches:
            selected = True
            result.append(min(matches, key=lambda item: (-item["qualified_measurement"]["quality_score"],
                item["qualified_measurement"]["duration_ms"], item["qualification_evidence"])))
        else:
            result.append(base)
    if preferred_version is not None and not selected:
        raise ValueError("recipe_qualified_version_incompatible_or_unavailable")
    return result
