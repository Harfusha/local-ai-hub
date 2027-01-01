"""Explicit publication of Nomic observations authenticated in this Hub process.

Disk hashes alone cannot establish provenance. After a restart, observations
remain reviewable but cannot be published through this in-process authority.
"""
from __future__ import annotations

import json
import math
import re
from statistics import median
import threading
from collections import OrderedDict
from pathlib import Path

from .recipe_candidate_store import RecipeCandidateStore, TrustedRecipeEvidence, canonical_experiment_identity
from .recipe_nomic_review import _bytes, _sha, review_recorded_nomic_observations

_lock = threading.Lock()
_observations: OrderedDict[tuple[str, str], bytes] = OrderedDict()
def _signed_qualification_measurement(record: dict) -> dict | None:
    """Project a verified signed review into one conservative comparable result."""
    review = record.get("qualification_review")
    rows = record.get("benchmark_evidence")
    if not isinstance(review, dict) or not isinstance(rows, list) or len(rows) != 3:
        return None
    workload = review.get("workload_sha256")
    if (type(workload) is not str or len(workload) != 64
            or any(ch not in "0123456789abcdef" for ch in workload)
            or review.get("status") != "eligible_for_review"):
        return None
    quality = [row.get("quality_score") for row in rows if isinstance(row, dict)]
    duration = [row.get("duration_ms") for row in rows if isinstance(row, dict)]
    if (len(quality) != 3 or len(duration) != 3
            or any(type(v) not in (int, float) or not math.isfinite(v) or not 0 <= v <= 1 for v in quality)
            or any(type(v) not in (int, float) or not math.isfinite(v) or v <= 0 for v in duration)):
        return None
    version = record["version"]
    return {"candidate_id": record["candidate_id"], "measurement_id": version,
            "experiment_id": version, "receipt_sha256": version, "comparison_key": workload,
            "quality_score": min(quality), "duration_ms": median(duration),
            "stable_repeated_runs": True, "completed": True, "truncated": False,
            "fallback_used": False, "synthetic": False, "native_execution": True,
            "physical_device_placement": True, "cleanup_confirmed": True}


def owned_qualified_stock_candidates(
    state_dir: Path | None, candidates: list[dict], *, trusted_public_keys: tuple[str, ...] = (),
    hardware: dict | None = None, preferred_version: str | None = None,
    incompatible_recipes: list[dict] | None = None,
) -> list[dict]:
    """Overlay exact stock recipes only after verifying a trusted signature."""
    from .recipe_qualification_signatures import bundled_signed_recipes, verify_recipe_record

    owned = [row for row in (RecipeCandidateStore(state_dir).list_versions() if state_dir is not None else [])
             if isinstance(row.get("qualification_review"), dict)
             and row["qualification_review"].get("status") in {"eligible_for_review", "promotion_ready"}
             and isinstance(row["qualification_review"].get("portable_requirements"), dict)
             and verify_recipe_record(state_dir, row, trusted_public_keys=trusted_public_keys)]
    local_versions = {row["version"] for row in owned}
    for bundle in bundled_signed_recipes(trusted_public_keys=trusted_public_keys):
        row = bundle["record"]
        if row["version"] not in local_versions and isinstance(
            row["qualification_review"].get("portable_requirements"), dict
        ):
            owned.append(row)
            local_versions.add(row["version"])
    from .recipe_discovery import _qualified_portable_failures

    if preferred_version is not None and (type(preferred_version) is not str or re.fullmatch(r"[a-f0-9]{64}", preferred_version) is None):
        raise ValueError("recipe_qualified_version_invalid")
    result = []
    selected = False
    # The generic signed review supports catalog variants as well as the base.
    # Reuse the same strict projection used for preprocessing.
    from .recipe_preprocessing_publication import _project

    for candidate in candidates:
        matches = [row for row in owned if row["candidate_id"] == candidate["id"]
                   and (preferred_version is None or row["version"] == preferred_version)]
        projected = []
        for row in matches:
            review = row["qualification_review"]
            if review.get("status") == "promotion_ready":
                item = _project(row, candidate, None)
                if item is None:
                    continue
            elif (review.get("status") == "eligible_for_review"
                  and row["role"] in candidate.get("roles", ())
                  and all(row.get(key) == candidate.get(key) for key in
                          ("model_identity", "runtime_identity", "capability_predicates", "recipe"))):
                measurement = _signed_qualification_measurement(row)
                if measurement is None:
                    continue
                item = {**candidate, "qualification_status": "qualified",
                        "qualified_portable_requirements": review["portable_requirements"],
                        "qualification_evidence": row["version"], "activation_authorized": False,
                        "qualified_measurement": measurement}
            else:
                continue
            if hardware is not None:
                failures = _qualified_portable_failures(item, hardware)
                if failures:
                    if incompatible_recipes is not None:
                        incompatible_recipes.append({
                            "candidate_id": candidate["id"], "model_id": candidate.get("model_id"),
                            "backend_id": candidate.get("backend_id"), "recipe": dict(item["recipe"]),
                            "differences": failures, "resource_gaps": [], "qualification_evidence": "signed_verified",
                            "qualified_version": row["version"],
                            "portable_requirements": item["qualified_portable_requirements"],
                            "compatible_on_this_host": False, "activation_authorized": False,
                        })
                    continue
            projected.append(item)
        if hardware is not None and len({item["qualified_measurement"]["comparison_key"] for item in projected}) > 1:
            projected = []
        if projected:
            selected = True
            candidate = min(projected, key=lambda item: (-item["qualified_measurement"]["quality_score"],
                item["qualified_measurement"]["duration_ms"], item["qualification_evidence"]))
        result.append(candidate)
    if preferred_version is not None and not selected:
        raise ValueError("recipe_qualified_version_incompatible_or_unavailable")
    return result


def ensure_qualified_recipe_local(state_dir: Path, version: str, *, trusted_public_keys: tuple[str, ...]) -> None:
    """Materialize only the selected trusted bundle during an authorized install."""
    from .recipe_qualification_signatures import bundled_signed_recipes, import_signed_recipe, verify_recipe_record

    for row in RecipeCandidateStore(state_dir).list_versions():
        if row.get("version") == version and verify_recipe_record(
            state_dir, row, trusted_public_keys=trusted_public_keys,
        ):
            return
    for bundle in bundled_signed_recipes(trusted_public_keys=trusted_public_keys):
        if bundle["record"]["version"] == version:
            import_signed_recipe(state_dir, bundle, trusted_public_keys=trusted_public_keys)
            return
    raise ValueError("recipe_qualified_version_unavailable")


def _remember_owned_observation(state_dir: Path, observation: dict) -> None:
    """Called only after the native owner result and attempt were validated."""
    raw = _bytes(observation)
    key = (str(state_dir), _sha(observation))
    with _lock:
        _observations[key] = raw
        _observations.move_to_end(key)
        while len(_observations) > 128:
            _observations.popitem(last=False)


def publish_owned_nomic_recipe(
    state_dir: Path, observation_sha256s: list[str], *, minimum_quality: float,
    maximum_quality_spread: float, maximum_duration_ratio: float,
    approved_review_sha256: str, operator_confirmed: bool,
) -> dict:
    """Publish a version after explicit approval. Never install or activate it."""
    if operator_confirmed is not True:
        raise ValueError("recipe_nomic_publication_confirmation_required")
    report = review_recorded_nomic_observations(
        state_dir, observation_sha256s, minimum_quality=minimum_quality,
        maximum_quality_spread=maximum_quality_spread, maximum_duration_ratio=maximum_duration_ratio,
    )
    if report["status"] != "eligible_for_review" or approved_review_sha256 != report["review_sha256"]:
        raise ValueError("recipe_nomic_publication_review_not_approved")
    with _lock:
        raw_rows = [_observations.get((str(state_dir), digest)) for digest in observation_sha256s]
    if any(raw is None for raw in raw_rows):
        raise ValueError("recipe_nomic_publication_live_provenance_missing")
    rows = [json.loads(raw) for raw in raw_rows]
    candidate = {**rows[0]["candidate"], "role": "embedding", "qualification_status": "qualified"}
    model, runtime = candidate["model_identity"], candidate["runtime_identity"]
    measurements = [{
        "measurement_id": digest, "experiment_id": row["experiment_id"], "candidate_id": candidate["id"],
        "receipt_sha256": digest, "model_id": model["id"], "model_revision": model["revision"],
        "model_sha256": model["sha256"], "runtime_id": runtime["id"], "runtime_version": runtime["version"],
        "runtime_sha256": runtime["closure_sha256"], "quality_score": row["quality_score"],
        "duration_ms": row["duration_ms"], "completed": True, "truncated": False, "fallback_used": False,
        "synthetic": False, "native_execution": True, "physical_device_placement": True, "cleanup_confirmed": True,
    } for digest, row in zip(observation_sha256s, rows)]
    store = RecipeCandidateStore(state_dir)
    record = store.publish(candidate, TrustedRecipeEvidence._from_trusted_caller(measurements),
                           qualification_review=report)
    from .recipe_qualification_signatures import sign_recipe_record

    try:
        sign_recipe_record(state_dir, record)
    except (OSError, ValueError):
        return {"success": False, "error_code": "recipe_publication_signature_unconfirmed",
                "publication_recorded": True, "candidate_version": record, "activation_authorized": False}
    # The group identifies the reviewed three-run methodology. Child receipts
    # retain their original observation hashes and identities in the outcome.
    first_spec = rows[0]["spec"]
    group_spec = {**first_spec, "methodology": {
        "id": first_spec["methodology"]["id"], "repeat_count": 3,
    }}
    group_id = canonical_experiment_identity(candidate, group_spec)
    group_measurements = [{**measurement, "experiment_id": group_id} for measurement in measurements]
    try:
        store.record_experiment(
            candidate, group_spec,
            outcome={"status": "reviewed_repeat_group", "review_sha256": approved_review_sha256,
                     "candidate_version": record["version"],
                     "child_experiment_ids": sorted(row["experiment_id"] for row in rows)},
            evidence=TrustedRecipeEvidence._from_trusted_caller(group_measurements),
        )
        for row, measurement in zip(rows, measurements, strict=True):
            store.record_experiment(
                candidate, row["spec"], outcome={"status": "reviewed_qualified",
                                                "review_sha256": approved_review_sha256,
                                                "candidate_version": record["version"]},
                evidence=TrustedRecipeEvidence._from_trusted_caller([measurement]),
            )
    except (OSError, ValueError):
        return {"success": False, "error_code": "recipe_experiment_recording_unconfirmed",
                "publication_recorded": True, "signature_recorded": True,
                "candidate_version": record, "activation_authorized": False}
    return {"candidate_version": record, "approved_review_sha256": approved_review_sha256,
            "activation_authorized": False}
