from local_ai_hub.recipe_discovery import build_recipe_discovery_plan


def candidate(name, preferred=()):
    return {
        "id": name, "model_id": "approved@rev1", "backend_id": "runtime@1",
        "qualification_status": "qualified", "roles": ["embedding"],
        "requires": ["cpu"], "preferred_capabilities": list(preferred),
        "recipe": {"threads": 4},
    }


def measurement(name, quality, duration):
    return {
        "candidate_id": name, "measurement_id": name, "experiment_id": name,
        "comparison_key": "same-workload", "receipt_sha256": "a" * 64,
        "quality_score": quality, "duration_ms": duration, "completed": True,
        "truncated": False, "fallback_used": False, "synthetic": False,
        "native_execution": True, "physical_device_placement": True, "cleanup_confirmed": True,
    }


def plan(measurements, **options):
    return build_recipe_discovery_plan(
        hardware={"capabilities": {"cpu": True, "fast_ssd": True}},
        candidates=[candidate("preferred", ["fast_ssd"]), candidate("other")],
        role="embedding", measurements=measurements, trusted_measurements=True, **options,
    )


def test_measured_priority_precedes_preferred_capabilities():
    result = plan([measurement("preferred", 0.8, 200), measurement("other", 0.95, 100)])
    assert result["baseline"]["candidate_id"] == "other"


def test_measured_quality_floor_cannot_be_traded_for_speed():
    result = plan(
        [measurement("preferred", 0.7, 10), measurement("other", 0.95, 100)],
        priority=["speed", "quality"], benchmark_suite={"quality_floor": 0.9},
    )
    assert result["baseline"]["candidate_id"] == "other"
    assert {"candidate_id": "preferred", "reasons": ["measured_quality_below_floor"]} in result["rejected_candidates"]


def test_incomparable_workloads_are_not_ranked_against_each_other():
    first = measurement("preferred", 0.8, 200)
    second = {**measurement("other", 0.95, 10), "comparison_key": "different-workload"}
    result = plan([first, second])
    assert result["benchmark"]["ranking_comparison_key"] is None
    assert result["benchmark"]["comparison_state"] == "incomparable_groups"
    selected = plan([first, second], benchmark_suite={"comparison_key": "different-workload"})
    assert selected["benchmark"]["ranking_comparison_key"] == "different-workload"
    assert selected["baseline"]["candidate_id"] == "other"


def test_no_baseline_when_all_measured_candidates_fail_floor():
    result = plan([measurement("preferred", 0.7, 10), measurement("other", 0.8, 20)],
                  benchmark_suite={"quality_floor": 0.9})
    assert result["baseline"] is None
