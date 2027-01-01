from pathlib import Path

import pytest

from local_ai_hub.recipe_candidate_store import RecipeCandidateStore, TrustedRecipeEvidence
from local_ai_hub.recipe_qualification_gate import (
    evaluate_recipe_qualification,
    qualify_and_publish_recipe_candidate,
)


def _spec():
    return {
        "workload": {"suite_id": "code-heldout-v1", "data_sha256": "a" * 64, "context_tokens": 4096},
        "seed": 31,
        "methodology": {"id": "quality-and-completion-v1", "version": 2},
    }


def _measurements(prefix, experiment_id, qualities, durations):
    rows = []
    for index, (quality, duration) in enumerate(zip(qualities, durations, strict=True)):
        rows.append({
            "measurement_id": f"{prefix}-{index}",
            "experiment_id": experiment_id,
            "quality_score": quality,
            "duration_ms": duration,
            "completed": True,
            "truncated": False,
            "fallback_used": False,
            "synthetic": False,
            "native_execution": True,
            "physical_device_placement": True,
            "cleanup_confirmed": True,
        })
    return rows


def _inputs():
    spec = _spec()
    baseline = _measurements("base", "baseline-id", [0.94, 0.95, 0.94], [118, 120, 122])
    candidate = _measurements("candidate", "candidate-id", [0.93, 0.94, 0.94], [96, 100, 103])
    thresholds = {
        "minimum_quality_score": 0.92,
        "maximum_quality_regression": 0.03,
        "minimum_repeats": 3,
        "maximum_completion_time_ms": 110,
        "maximum_duration_cv": 0.05,
        "minimum_speedup_ratio": 1.1,
        "required_metrics": ["quality_score", "duration_ms"],
    }
    return spec, baseline, candidate, thresholds


def test_passing_repeated_same_suite_receipts_are_promotion_ready():
    spec, baseline, candidate, thresholds = _inputs()

    result = evaluate_recipe_qualification(
        baseline_spec=spec,
        candidate_spec=spec,
        baseline_measurements=baseline,
        candidate_measurements=candidate,
        thresholds=thresholds,
        trusted_inputs=True,
    )

    assert result["promotion_ready"] is True
    assert result["status"] == "promotion_ready"
    assert result["unsupported_metrics"] == []
    assert result["metrics"]["median_completion_speedup"] >= 1.1


def test_unstable_baseline_blocks_promotion_even_with_fast_stable_candidate():
    spec, baseline, candidate, thresholds = _inputs()
    for row, duration in zip(baseline, (20, 120, 220), strict=True):
        row["duration_ms"] = duration
    result = evaluate_recipe_qualification(
        baseline_spec=spec, candidate_spec=spec, baseline_measurements=baseline,
        candidate_measurements=candidate, thresholds=thresholds, trusted_inputs=True,
    )
    assert result["promotion_ready"] is False
    assert "baseline_duration_unstable" in result["reasons"]
    assert result["metrics"]["baseline_duration_cv"] > thresholds["maximum_duration_cv"]


def test_quality_floor_failure_blocks_promotion():
    spec, baseline, candidate, thresholds = _inputs()
    candidate[0]["quality_score"] = 0.80

    result = evaluate_recipe_qualification(
        baseline_spec=spec, candidate_spec=spec, baseline_measurements=baseline,
        candidate_measurements=candidate, thresholds=thresholds, trusted_inputs=True,
    )

    assert result["promotion_ready"] is False
    assert "candidate_quality_below_floor" in result["reasons"]


def test_excessive_quality_regression_blocks_promotion():
    spec, baseline, candidate, thresholds = _inputs()
    candidate[0]["quality_score"] = 0.90
    thresholds["minimum_quality_score"] = 0.85

    result = evaluate_recipe_qualification(
        baseline_spec=spec, candidate_spec=spec, baseline_measurements=baseline,
        candidate_measurements=candidate, thresholds=thresholds, trusted_inputs=True,
    )

    assert result["promotion_ready"] is False
    assert "candidate_quality_regression_exceeds_limit" in result["reasons"]


def test_insufficient_repeats_block_promotion():
    spec, baseline, candidate, thresholds = _inputs()

    result = evaluate_recipe_qualification(
        baseline_spec=spec, candidate_spec=spec, baseline_measurements=baseline[:2],
        candidate_measurements=candidate[:2], thresholds=thresholds, trusted_inputs=True,
    )

    assert result["promotion_ready"] is False
    assert "baseline_repeat_count_below_minimum" in result["reasons"]
    assert "candidate_repeat_count_below_minimum" in result["reasons"]


def test_mismatched_suite_identity_blocks_promotion():
    spec, baseline, candidate, thresholds = _inputs()
    other = {**spec, "workload": {**spec["workload"], "data_sha256": "b" * 64}}

    result = evaluate_recipe_qualification(
        baseline_spec=spec, candidate_spec=other, baseline_measurements=baseline,
        candidate_measurements=candidate, thresholds=thresholds, trusted_inputs=True,
    )

    assert result["promotion_ready"] is False
    assert result["reasons"] == ["baseline_candidate_workload_identity_mismatch"]


def test_missing_metric_and_unsupported_requirement_are_visible_and_fail_closed():
    spec, baseline, candidate, thresholds = _inputs()
    del candidate[0]["duration_ms"]
    thresholds["required_metrics"] = ["quality_score", "duration_ms", "energy_joules"]

    with pytest.raises(ValueError, match="recipe_qualification_candidate_required_metric_missing"):
        evaluate_recipe_qualification(
            baseline_spec=spec, candidate_spec=spec, baseline_measurements=baseline,
            candidate_measurements=candidate, thresholds=thresholds, trusted_inputs=True,
        )


def test_unsupported_required_metric_is_reported_without_treating_it_as_zero():
    spec, baseline, candidate, thresholds = _inputs()
    thresholds["required_metrics"].append("energy_joules")

    result = evaluate_recipe_qualification(
        baseline_spec=spec, candidate_spec=spec, baseline_measurements=baseline,
        candidate_measurements=candidate, thresholds=thresholds, trusted_inputs=True,
    )

    assert result["promotion_ready"] is False
    assert result["unsupported_metrics"] == ["energy_joules"]
    assert "required_metrics_unsupported_by_receipt_schema" in result["reasons"]


@pytest.mark.parametrize("trusted_inputs", [False, 1, None])
def test_untrusted_or_non_boolean_trust_assertion_is_rejected(trusted_inputs):
    spec, baseline, candidate, thresholds = _inputs()

    with pytest.raises(ValueError, match="recipe_qualification_trusted_inputs_required"):
        evaluate_recipe_qualification(
            baseline_spec=spec, candidate_spec=spec, baseline_measurements=baseline,
            candidate_measurements=candidate, thresholds=thresholds, trusted_inputs=trusted_inputs,
        )


def test_duplicate_or_incomplete_measurement_fails_closed():
    spec, baseline, candidate, thresholds = _inputs()
    candidate[1]["measurement_id"] = candidate[0]["measurement_id"]

    with pytest.raises(ValueError, match="recipe_qualification_candidate_measurement_duplicate"):
        evaluate_recipe_qualification(
            baseline_spec=spec, candidate_spec=spec, baseline_measurements=baseline,
            candidate_measurements=candidate, thresholds=thresholds, trusted_inputs=True,
        )


def test_mixed_experiment_id_repeats_are_rejected():
    spec, baseline, candidate, thresholds = _inputs()
    candidate[1]["experiment_id"] = "different-candidate-experiment"

    with pytest.raises(ValueError, match="recipe_qualification_candidate_experiment_identity_mismatch"):
        evaluate_recipe_qualification(
            baseline_spec=spec, candidate_spec=spec, baseline_measurements=baseline,
            candidate_measurements=candidate, thresholds=thresholds, trusted_inputs=True,
        )


def test_malformed_dataset_digest_is_rejected():
    spec, baseline, candidate, thresholds = _inputs()
    spec["workload"]["data_sha256"] = "z" * 64

    with pytest.raises(ValueError, match="recipe_qualification_data_digest_required"):
        evaluate_recipe_qualification(
            baseline_spec=spec, candidate_spec=spec, baseline_measurements=baseline,
            candidate_measurements=candidate, thresholds=thresholds, trusted_inputs=True,
        )


def _publishable_candidate():
    return {
        "id": "recipe-gate-test",
        "qualification_status": "candidate",
        "role": "embedding",
        "model_identity": {"id": "approved/embed", "revision": "rev-1", "sha256": "a" * 64},
        "runtime_identity": {"id": "cpu-runtime", "version": "1.0", "closure_sha256": "b" * 64},
        "capability_predicates": {"requires": ["avx2"]},
        "recipe": {"threads": 4},
    }


def _publication_specs(candidate, spec):
    from local_ai_hub.recipe_candidate_store import canonical_experiment_identity

    proposed = {**spec, "config": {"threads": 2}}
    return proposed, canonical_experiment_identity(candidate, spec), canonical_experiment_identity(candidate, proposed)


def _publishable_evidence(candidate, prefix, experiment_id, qualities, durations):
    model = candidate["model_identity"]
    runtime = candidate["runtime_identity"]
    rows = []
    for index, (quality, duration) in enumerate(zip(qualities, durations, strict=True)):
        rows.append({
            "measurement_id": f"{prefix}-{index}",
            "experiment_id": experiment_id,
            "candidate_id": candidate["id"],
            "model_id": model["id"],
            "model_revision": model["revision"],
            "model_sha256": model["sha256"],
            "runtime_id": runtime["id"],
            "runtime_version": runtime["version"],
            "runtime_sha256": runtime["closure_sha256"],
            "completed": True,
            "truncated": False,
            "fallback_used": False,
            "synthetic": False,
            "native_execution": True,
            "physical_device_placement": True,
            "cleanup_confirmed": True,
            "receipt_sha256": __import__("hashlib").sha256(f"{prefix}-{index}".encode()).hexdigest(),
            "quality_score": quality,
            "duration_ms": duration,
        })
    return TrustedRecipeEvidence._from_trusted_caller(rows)


def test_passing_gate_publishes_qualified_candidate(tmp_path: Path):
    spec, _, _, thresholds = _inputs()
    candidate = _publishable_candidate()
    proposed_spec, baseline_id, proposed_id = _publication_specs(candidate, spec)
    baseline = _publishable_evidence(candidate, "base", baseline_id, [0.94, 0.95, 0.94], [118, 120, 122])
    proposed = _publishable_evidence(candidate, "candidate", proposed_id, [0.93, 0.94, 0.94], [96, 100, 103])
    store = RecipeCandidateStore(tmp_path)

    result = qualify_and_publish_recipe_candidate(
        store, candidate, baseline_spec=spec, candidate_spec=proposed_spec,
        baseline_evidence=baseline, candidate_evidence=proposed, thresholds=thresholds,
    )

    assert result["decision"]["promotion_ready"] is True
    assert result["publication"]["performed"] is True
    assert result["publication"]["candidate"]["qualification_status"] == "qualified"
    assert result["publication"]["candidate"]["recipe"] == {"threads": 2}
    review = result["publication"]["candidate"]["qualification_review"]
    assert review["candidate_experiment_id"] == proposed_id
    assert review["baseline_experiment_id"] == baseline_id
    assert review["activation_authorized"] is False
    assert len(store.list_versions(candidate["id"])) == 1


def test_publication_rejects_mismatched_experiment_evidence(tmp_path: Path):
    spec, _, _, thresholds = _inputs()
    candidate = _publishable_candidate()
    proposed_spec, baseline_id, _ = _publication_specs(candidate, spec)
    baseline = _publishable_evidence(candidate, "base", baseline_id, [0.94] * 3, [120] * 3)
    wrong = _publishable_evidence(candidate, "wrong", baseline_id, [0.94] * 3, [100] * 3)
    store = RecipeCandidateStore(tmp_path)
    with pytest.raises(ValueError, match="evidence_experiment_mismatch"):
        qualify_and_publish_recipe_candidate(
            store, candidate, baseline_spec=spec, candidate_spec=proposed_spec,
            baseline_evidence=baseline, candidate_evidence=wrong, thresholds=thresholds,
        )
    assert store.list_versions(candidate["id"]) == []


def test_rejected_gate_does_not_publish_candidate(tmp_path: Path):
    spec, _, _, thresholds = _inputs()
    candidate = _publishable_candidate()
    proposed_spec, baseline_id, proposed_id = _publication_specs(candidate, spec)
    baseline = _publishable_evidence(candidate, "base", baseline_id, [0.94, 0.95, 0.94], [118, 120, 122])
    proposed = _publishable_evidence(candidate, "candidate", proposed_id, [0.70, 0.71, 0.72], [96, 100, 103])
    store = RecipeCandidateStore(tmp_path)

    result = qualify_and_publish_recipe_candidate(
        store, candidate, baseline_spec=spec, candidate_spec=proposed_spec,
        baseline_evidence=baseline, candidate_evidence=proposed, thresholds=thresholds,
    )

    assert result["decision"]["promotion_ready"] is False
    assert result["publication"]["performed"] is False
    assert store.list_versions(candidate["id"]) == []


def test_qualified_portable_recipe_round_trips_into_discovery(tmp_path: Path):
    from local_ai_hub.recipe_discovery import build_recipe_discovery_plan
    from local_ai_hub.recipe_qualification_signatures import sign_recipe_record

    spec, _, _, thresholds = _inputs()
    candidate = _publishable_candidate()
    candidate.update(model_id="approved/embed", backend_id="llama_cpp:build:cpu",
                     requires=["avx2"], portable_discovery=True,
                     runtime_supported_parameters=["threads"],
                     experiment_options=[{"id": "threads-two", "parameters": {"threads": 2},
                                          "expected_benefit": "Measure completion time", "risks": ["slower"]}])
    proposed_spec, baseline_id, proposed_id = _publication_specs(candidate, spec)
    baseline = _publishable_evidence(candidate, "base", baseline_id, [0.94, 0.95, 0.94], [118, 120, 122])
    proposed = _publishable_evidence(candidate, "candidate", proposed_id, [0.93, 0.94, 0.94], [96, 100, 103])
    requirements = {"os": "windows", "architecture": "amd64", "isa_features": ["avx2"],
                    "minimum_logical_cores": 4, "minimum_physical_ram_bytes": 8 * 1024**3}
    store = RecipeCandidateStore(tmp_path)
    result = qualify_and_publish_recipe_candidate(
        store, candidate, baseline_spec=spec, candidate_spec=proposed_spec,
        baseline_evidence=baseline, candidate_evidence=proposed, thresholds=thresholds,
        portable_requirements=requirements,
    )
    record = result["publication"]["candidate"]
    assert record["discovery_declaration"]["model_id"] == "approved/embed"
    assert record["discovery_declaration"]["experiment_options"] == candidate["experiment_options"]
    import json
    sign_recipe_record(tmp_path, record)
    signature = json.loads((tmp_path / "recipe-signing" / "receipts" / (record["version"] + ".json")).read_bytes())
    bundle = {"schema": "hub-signed-recipe-bundle/1", "record": record, "signature": signature}
    hardware = {"capabilities": {"cpu": True, "avx2": True},
                "static_capabilities": {"os": "windows", "architecture": "amd64", "cpu_isa_flags": ["avx2"],
                    "logical_cpu_threads": 8, "installed_physical_ram_bytes": 16 * 1024**3},
                "sample_provenance": {"cpu_isa": {"available": True}}}
    plan = build_recipe_discovery_plan(hardware=hardware, candidates=[], role="embedding",
        portable_recipe_bundles=[bundle], trusted_public_keys=(signature["public_key"],))
    assert plan["baseline"]["qualified_version"] == record["version"]
    assert plan["baseline"]["activation_authorized"] is False
    from local_ai_hub.recipe_release_catalog import project_portable_recipe_bundle
    projected = project_portable_recipe_bundle(bundle, trusted_keys=(signature["public_key"],), role="embedding")
    assert projected["experiment_options"] == candidate["experiment_options"]
    assert projected["runtime_supported_parameters"] == ["threads"]
    scheduled = [item for group in plan["benchmark"]["candidate_schedules"] for item in group["schedule"]]
    assert any(item["parameters"] == {"threads": 2} for item in scheduled)
    assert all(item["execution_authorized"] is False for item in scheduled)


@pytest.mark.parametrize("option", [
    {"id": "bad", "parameters": {"command": "execute"}},
    {"id": "bad", "parameters": {"threads": True}},
    {"id": "bad", "parameters": {"threads": 2}, "requires": ["cuda"]},
    {"id": "bad", "parameters": {"threads": 2}, "command": ["execute"]},
])
def test_portable_optimization_rejects_unbound_or_executable_options(option):
    from local_ai_hub.recipe_release_catalog import portable_discovery_declaration

    candidate = {"model_id": "model", "backend_id": "llama_cpp:build:cpu",
                 "capability_predicates": {"requires": ["avx2"]}, "requires": ["avx2"],
                 "runtime_supported_parameters": ["threads"], "experiment_options": [option]}
    with pytest.raises(ValueError, match="recipe_portable_optimization"):
        portable_discovery_declaration(candidate)
