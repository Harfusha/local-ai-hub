from local_ai_hub.recipe_discovery import build_recipe_discovery_plan
from local_ai_hub.recipe_candidate_store import RecipeCandidateStore
from local_ai_hub.recipe_experiment_scheduler import (
    RecipeExperimentScheduleError, plan_recipe_discovery_experiments,
)
import pytest


def test_vulkan_optimization_is_never_scheduled():
    candidate = {
        "id": "cpu", "model_id": "approved", "backend_id": "cpu",
        "qualification_status": "qualified", "roles": ["embedding"], "requires": ["cpu"],
        "recipe": {"threads": 4},
        "experiment_options": [
            {"id": "vulkan-required", "parameters": {"threads": 2}, "requires": ["vulkan"]},
            {"id": "vulkan-device", "parameters": {"device": "Vulkan:0"}},
            {"id": "cpu-threads", "parameters": {"threads": 2}},
        ],
    }
    result = build_recipe_discovery_plan(
        hardware={"capabilities": {"cpu": True, "vulkan": True}}, candidates=[candidate], role="embedding",
    )
    assert [row["option_id"] for row in result["experiments"]] == ["cpu-threads"]


def test_optimization_requires_its_own_trusted_baseline_above_floor():
    candidate = {
        "id": "candidate", "model_id": "approved", "backend_id": "cpu",
        "qualification_status": "candidate", "roles": ["fast_code"], "requires": [],
        "recipe": {"threads": 2},
        "runtime_supported_parameters": ["threads"],
        "experiment_options": [{"id": "threads-4", "parameters": {"threads": 4}}],
    }
    args = dict(hardware={"capabilities": {}, "available_resources": {}}, candidates=[candidate],
                role="fast_code", benchmark_suite={"quality_floor": 0.9})
    initial = build_recipe_discovery_plan(**args)["benchmark"]["schedule"]
    baseline, optimization = initial
    assert optimization["status"] == "baseline_required"
    assert optimization["depends_on_experiment_id"] == baseline["experiment_id"]
    assert optimization["scheduler_input"] is None
    measurement = {
        "experiment_id": baseline["experiment_id"], "candidate_id": "candidate",
        "measurement_id": "receipt", "comparison_key": "suite", "receipt_sha256": "a" * 64,
        "completed": True, "truncated": False, "fallback_used": False, "synthetic": False,
        "native_execution": True, "physical_device_placement": True, "cleanup_confirmed": True,
        "quality_score": 0.95, "duration_ms": 100,
    }
    for trusted, quality, expected in ((False, 0.95, "baseline_required"),
                                       (True, 0.8, "baseline_required"), (True, 0.95, "planned")):
        repeated = [
            {
                **measurement,
                "measurement_id": f"receipt-{index}",
                "receipt_sha256": f"{index + 1:064x}",
                "quality_score": quality,
                "stable_repeated_runs": True,
            }
            for index in range(3)
        ]
        schedule = build_recipe_discovery_plan(
            **args, measurements=repeated, trusted_measurements=trusted,
        )["benchmark"]["schedule"]
        assert schedule[1]["status"] == expected
        assert schedule[1]["execution_authorized"] is False


def test_scheduler_keeps_deferred_rows_without_treating_them_as_missing_identity(tmp_path):
    candidate = {
        "id": "candidate", "model_id": "approved", "backend_id": "cpu",
        "qualification_status": "candidate", "roles": ["fast_code"], "requires": [],
        "recipe": {"threads": 2},
        "experiment_options": [{"id": "threads-4", "parameters": {"threads": 4}}],
    }
    plan = build_recipe_discovery_plan(hardware={"capabilities": {}}, candidates=[candidate], role="fast_code")
    store = RecipeCandidateStore(tmp_path)
    result = plan_recipe_discovery_experiments(store, plan, max_experiments=8)
    assert result["results"][1]["status"] == "baseline_required"
    plan["benchmark"]["schedule"][1]["depends_on_experiment_id"] = "wrong"
    with pytest.raises(RecipeExperimentScheduleError, match="baseline_dependency_invalid"):
        plan_recipe_discovery_experiments(store, plan, max_experiments=8)
