"""Durable, once-only recording for authorized paired preprocessing runs."""
from __future__ import annotations

from copy import deepcopy
from pathlib import Path
from typing import Any

from .recipe_candidate_store import RecipeCandidateStore, canonical_experiment_identity
from .recipe_preprocessing_baselines import load_preprocessing_baseline, save_preprocessing_baseline
from .recipe_preprocessing_benchmark import (
    PreprocessingBenchmarkOwner, preprocessing_comparison_identity, run_recipe_preprocessing_comparison,
)


def run_recorded_preprocessing_comparison(
    state_dir: Path | str, owner: PreprocessingBenchmarkOwner, arms: dict, *,
    cases: list, output_schema: dict, hardware_sha256: str, authorized_comparison_id: str,
) -> dict[str, Any]:
    """Claim both experiments before execution. Uncertain claims remain held.

    Measurements are unreviewed and cannot qualify or activate either recipe.
    A partial claim is deliberately retained for operator review.
    """
    root = Path(state_dir)
    if not root.is_absolute() or not root.is_dir() or root.resolve() != root:
        raise ValueError("recipe_preprocessing_state_dir_invalid")
    arms, cases, output_schema = deepcopy((arms, cases, output_schema))
    inputs = dict(cases=cases, output_schema=output_schema, hardware_sha256=hardware_sha256)
    comparison_id = preprocessing_comparison_identity(arms, **inputs)
    if authorized_comparison_id != comparison_id:
        raise ValueError("recipe_preprocessing_authorization_required")
    from .recipe_preprocessing_benchmark import _digest
    baseline = arms["baseline"]
    baseline_id = canonical_experiment_identity(baseline["candidate"], baseline["spec"])
    identity = {"artifact_sha256": baseline["candidate"]["model_identity"]["sha256"],
                "runtime_sha256": baseline["candidate"]["runtime_identity"]["closure_sha256"],
                "hardware_sha256": hardware_sha256, "generation_sha256": _digest(baseline["spec"]["config"])}
    cached = load_preprocessing_baseline(root, experiment_id=baseline_id, identity=identity,
                                         cases=cases, output_schema=output_schema)
    store = RecipeCandidateStore(root)
    for arm in ("baseline", "candidate"):
        if arm == "baseline" and cached is not None:
            continue
        candidate, spec = arms[arm]["candidate"], arms[arm]["spec"]
        if not store.claim_experiment(candidate, spec):
            return {"comparison_id": comparison_id, "status": "already_claimed_or_attempted",
                    "blocked_arm": arm, "activation_authorized": False}
    result = run_recipe_preprocessing_comparison(
        owner, arms, **inputs, authorized_comparison_id=comparison_id, _cached_baseline=cached,
    )
    for arm in ("baseline", "candidate"):
        if arm == "baseline" and cached is not None:
            continue
        candidate, spec = arms[arm]["candidate"], arms[arm]["spec"]
        measurement = result["measurements"][arm]
        if measurement["experiment_id"] != canonical_experiment_identity(candidate, spec):
            raise RuntimeError("recipe_preprocessing_record_identity_mismatch")
        store.record_experiment(candidate, spec, outcome={
            "status": "observed_unreviewed", "comparison_id": comparison_id,
            "quality_score": measurement["quality_score"], "duration_ms": measurement["duration_ms"],
            "peak_ram_bytes": measurement["peak_ram_bytes"], "peak_vram_bytes": measurement["peak_vram_bytes"],
            "completed": measurement["completed"], "cleanup_confirmed": True,
        })
    if cached is None:
        try:
            result["baseline_cache_saved"] = save_preprocessing_baseline(
                root, experiment_id=baseline_id, evaluation=result["evaluation"],
            )
        except (OSError, ValueError):
            result["baseline_cache_saved"] = False
    return {**result, "status": "observed_unreviewed"}
