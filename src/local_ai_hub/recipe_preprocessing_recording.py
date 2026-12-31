"""Durable, once-only recording for authorized paired preprocessing runs."""
from __future__ import annotations

from copy import deepcopy
from pathlib import Path
from typing import Any

from .recipe_candidate_store import RecipeCandidateStore, canonical_experiment_identity
from .recipe_preprocessing_baselines import load_preprocessing_baseline, save_preprocessing_baseline
from .recipe_preprocessing_benchmark import (
    PreprocessingBenchmarkOwner, preprocessing_comparison_identity, preprocessing_observed_metrics,
    run_recipe_preprocessing_comparison,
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
    candidate, spec = arms["candidate"]["candidate"], arms["candidate"]["spec"]
    candidate_id = canonical_experiment_identity(candidate, spec)

    def already_claimed(arm: str) -> dict:
        return {"comparison_id": comparison_id, "status": "already_claimed_or_attempted",
                "blocked_arm": arm, "activation_authorized": False}

    if store.find_experiment(candidate_id) is not None or store.has_execution_claim(candidate_id):
        return already_claimed("candidate")
    if cached is None:
        if not store.claim_experiment(baseline["candidate"], baseline["spec"]):
            return already_claimed("baseline")
    elif not store.claim_experiment(candidate, spec):
        return already_claimed("candidate")
    baseline_cache_saved = False

    class CandidateAlreadyClaimed(Exception):
        pass

    def baseline_ready(evaluation: dict) -> None:
        nonlocal baseline_cache_saved
        try:
            baseline_cache_saved = save_preprocessing_baseline(root, experiment_id=baseline_id, evaluation=evaluation)
        except (OSError, ValueError):
            baseline_cache_saved = False
        rows = evaluation["cases"]["baseline"]
        store.record_experiment(baseline["candidate"], baseline["spec"], outcome={
            "status": "observed_unreviewed", "comparison_id": comparison_id,
            "quality_score": 1.0, "duration_ms": sum(row["elapsed_ms"] for row in rows),
            "peak_ram_bytes": max(row["ram_bytes"] for row in rows),
            "peak_vram_bytes": max(row["vram_bytes"] for row in rows),
            **preprocessing_observed_metrics(rows),
            "completed": True, "cleanup_confirmed": True,
        })
        if not store.claim_experiment(candidate, spec):
            raise CandidateAlreadyClaimed

    try:
        result = run_recipe_preprocessing_comparison(
            owner, arms, **inputs, authorized_comparison_id=comparison_id, _cached_baseline=cached,
            _on_baseline=baseline_ready if cached is None else None,
        )
    except CandidateAlreadyClaimed:
        return already_claimed("candidate")
    candidate, spec = arms["candidate"]["candidate"], arms["candidate"]["spec"]
    measurement = result["measurements"]["candidate"]
    if measurement["experiment_id"] != canonical_experiment_identity(candidate, spec):
        raise RuntimeError("recipe_preprocessing_record_identity_mismatch")
    store.record_experiment(candidate, spec, outcome={
        "status": "observed_unreviewed", "comparison_id": comparison_id,
        "quality_score": measurement["quality_score"], "duration_ms": measurement["duration_ms"],
        "peak_ram_bytes": measurement["peak_ram_bytes"], "peak_vram_bytes": measurement["peak_vram_bytes"],
        **{key: measurement.get(key) for key in ("peak_memory_mib", "peak_vram_mib", "ttft_ms", "throughput_per_second")},
        "completed": measurement["completed"], "cleanup_confirmed": True,
    })
    return {**result, "status": "observed_unreviewed", "baseline_cache_saved": baseline_cache_saved}
