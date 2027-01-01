from local_ai_hub.recipe_discovery import build_recipe_discovery_plan


def test_undeclared_runtime_knobs_never_receive_scheduler_input():
    c = {**candidate("preferred"),
         "model_identity": {"id": "model", "revision": "r", "sha256": "a" * 64},
         "runtime_identity": {"id": "runtime", "version": "v", "closure_sha256": "b" * 64},
         "capability_predicates": {"requires": ["cpu"]},
         "runtime_supported_parameters": ["threads"],
         "experiment_options": [{"id": "threads", "parameters": {"threads": 2}},
                                {"id": "flash", "parameters": {"flash_attention": "on"}}]}
    args = {"hardware": {"capabilities": {"cpu": True}}, "candidates": [c], "role": "embedding"}
    suite = {"suite_id": "suite", "data_sha256": "c" * 64, "seed": 0, "methodology": {"id": "fixed"},
             "quality_floor": 0.9, "comparison_key": "same-workload"}
    initial = build_recipe_discovery_plan(**args, benchmark_suite=suite)
    baseline_id = initial["benchmark"]["schedule"][0]["experiment_id"]
    receipt = {**measurement("preferred", 0.95, 100), "experiment_id": baseline_id,
               "stable_repeated_runs": True}
    result = build_recipe_discovery_plan(**args, benchmark_suite=suite, measurements=[receipt],
                                         trusted_measurements=True)
    rows = {row["parameters"].get("flash_attention", "threads"): row
            for row in result["benchmark"]["schedule"] if row["kind"] == "optimization"}
    assert rows["threads"]["status"] == "planned" and rows["threads"]["scheduler_input"] is not None
    assert rows["on"]["status"] == "runtime_support_required"
    assert rows["on"]["missing_runtime_parameters"] == ["flash_attention"]
    assert rows["on"]["scheduler_input"] is None


def test_workload_identity_requires_valid_seed_and_methodology_id():
    from local_ai_hub.recipe_discovery import _scheduled_experiment_identity

    c = {**candidate("preferred"),
         "model_identity": {"id": "model", "revision": "r", "sha256": "a" * 64},
         "runtime_identity": {"id": "runtime", "version": "v", "closure_sha256": "b" * 64},
         "capability_predicates": {"requires": ["cpu"]}}
    suite = {"suite_id": "suite", "data_sha256": "c" * 64, "seed": 0, "methodology": {"id": "fixed"}}
    args = {"hardware": {"capabilities": {"cpu": True}}, "candidates": [c], "role": "embedding"}
    option = {"id": "threads", "parameters": {"threads": 2}}
    for field, value in (("seed", True), ("seed", ""), ("methodology", {}),
                         ("methodology", {"id": ""}), ("data_sha256", "invalid"), ("suite_id", "")):
        invalid = {**suite, field: value}
        result = build_recipe_discovery_plan(**args, benchmark_suite=invalid)
        assert result["benchmark"]["workload_identity_status"] == "incomplete"
        assert field in result["benchmark"]["workload_identity_fields_missing"]
        _, _, payload = _scheduled_experiment_identity(c, option, role="embedding", benchmark_suite=invalid)
        assert payload is None
    result = build_recipe_discovery_plan(**args, benchmark_suite=suite)
    assert result["benchmark"]["workload_identity_status"] == "complete"
    _, _, payload = _scheduled_experiment_identity(c, option, role="embedding", benchmark_suite=suite)
    assert payload is not None


def test_optimization_requires_stable_comparable_baseline_at_quality_floor():
    c = candidate("preferred")
    c["experiment_options"] = [{"id": "threads", "parameters": {"threads": 2}}]
    c["runtime_supported_parameters"] = ["threads"]
    args = {"hardware": {"capabilities": {"cpu": True}}, "candidates": [c], "role": "embedding"}
    suite = {"quality_floor": 0.9, "comparison_key": "same-workload"}
    initial = build_recipe_discovery_plan(**args, benchmark_suite=suite)
    baseline_id = initial["benchmark"]["schedule"][0]["experiment_id"]
    good = {**measurement("preferred", 0.95, 100), "experiment_id": baseline_id,
            "stable_repeated_runs": True}
    bad = {**good, "measurement_id": "bad", "quality_score": 0.8}
    for rows in ([good, bad], [bad, good], [{**good, "stable_repeated_runs": False}],
                 [{**good, "comparison_key": "other-workload"}]):
        result = build_recipe_discovery_plan(**args, benchmark_suite=suite,
                                             measurements=rows, trusted_measurements=True)
        assert result["benchmark"]["baseline_required"] is True
        optimizations = [row for row in result["benchmark"]["schedule"] if row["kind"] == "optimization"]
        assert all(row["status"] == "baseline_required" and row["scheduler_input"] is None
                   for row in optimizations)
    ready = build_recipe_discovery_plan(**args, benchmark_suite=suite, measurements=[good], trusted_measurements=True)
    assert ready["benchmark"]["baseline_required"] is False
    assert ready["benchmark"]["schedule"][1]["status"] == "planned"
    no_floor = build_recipe_discovery_plan(**args, measurements=[good], trusted_measurements=True)
    assert no_floor["benchmark"]["baseline_required"] is True
    assert no_floor["benchmark"]["schedule"][1]["status"] == "baseline_required"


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


def test_nearest_candidate_reports_resource_shortfalls_and_unknowns():
    item = {**candidate("large"), "min_resources": {"ram_gib": 16, "vram_gib": 8, "disk_gib": 10}}
    result = build_recipe_discovery_plan(
        hardware={"capabilities": {"cpu": True}, "available_resources": {
            "ram_gib": 12, "vram_gib": None, "disk_gib": 20,
        }},
        candidates=[item], role="embedding",
    )
    gaps = result["nearest_candidates"][0]["resource_gaps"]
    assert gaps == [
        {"resource": "ram_gib", "required": 16, "available": 12, "shortfall": 4, "status": "below_minimum"},
        {"resource": "vram_gib", "required": 8, "available": None, "shortfall": None, "status": "unknown"},
    ]
    assert result["baseline"] is None


def test_qualified_vulkan_is_never_selected_or_scheduled():
    cpu = candidate("cpu")
    vulkan = {**candidate("vulkan"), "backend_id": "llama_cpp:rev:Vulkan"}
    required = {**candidate("requires-vulkan"), "requires": ["cpu", "vulkan"]}
    device = {**candidate("device-vulkan"), "recipe": {"device": "Vulkan:0"}}
    result = build_recipe_discovery_plan(
        hardware={"capabilities": {"cpu": True, "vulkan": True}},
        candidates=[vulkan, required, device, cpu], role="embedding",
    )
    assert result["baseline"]["candidate_id"] == "cpu"
    rejected = {row["candidate_id"]: row["reasons"] for row in result["rejected_candidates"]}
    assert all("backend_not_supported:vulkan" in rejected[name]
               for name in ("vulkan", "requires-vulkan", "device-vulkan"))
    assert [row["candidate_id"] for row in result["compatible_candidates"]] == ["cpu"]


def test_pareto_and_limits_use_worst_repeat_metrics():
    fast = {**measurement("preferred", 0.95, 10), "stable_repeated_runs": True, "energy_j": 1}
    slow = {**measurement("preferred", 0.95, 1000), "measurement_id": "preferred-slow",
            "receipt_sha256": "b" * 64, "stable_repeated_runs": True, "energy_j": None}
    other = {**measurement("other", 0.95, 100), "stable_repeated_runs": True, "energy_j": 2}
    result = plan([fast, slow, other], benchmark_suite={
        "quality_floor": 0.9, "max_task_duration_ms": 200, "max_energy_j": 3,
    })
    recommendation = result["benchmark"]["recommendation"]["measurement"]
    assert recommendation["candidate_id"] == "other"
    assert recommendation["aggregation"] == "worst_observed"
    frontier = result["benchmark"]["pareto_frontiers"][0]["measurement_ids"]
    assert "preferred" in frontier and "preferred-slow" in frontier
    assert "other" in frontier
    assert result["baseline"]["candidate_id"] == "other"


def test_one_good_repeat_cannot_hide_a_quality_failure():
    good = {**measurement("preferred", 0.99, 10), "stable_repeated_runs": True}
    bad = {**measurement("preferred", 0.7, 100), "measurement_id": "preferred-repeat",
           "receipt_sha256": "b" * 64, "stable_repeated_runs": True}
    other = {**measurement("other", 0.95, 100), "stable_repeated_runs": True}
    result = plan([good, bad, other], benchmark_suite={"quality_floor": 0.9})
    assert result["baseline"]["candidate_id"] == "other"
    assert result["benchmark"]["recommendation"]["measurement"]["candidate_id"] == "other"
    assert {"candidate_id": "preferred", "reasons": ["measured_quality_below_floor"]} in result["rejected_candidates"]


def test_ram_and_vram_priorities_use_measured_peaks():
    first = {**measurement("preferred", 0.95, 100), "stable_repeated_runs": True,
             "peak_memory_mib": 100, "peak_vram_mib": 700}
    second = {**measurement("other", 0.95, 100), "stable_repeated_runs": True,
              "peak_memory_mib": 200, "peak_vram_mib": 300}
    for priority, expected in ((["ram", "quality"], "preferred"), (["vram", "quality"], "other")):
        result = plan([first, second], priority=priority, benchmark_suite={"quality_floor": 0.9})
        assert result["baseline"]["candidate_id"] == expected
        assert result["benchmark"]["recommendation"]["measurement"]["candidate_id"] == expected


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


def test_recommendation_binds_exact_catalog_variant_only():
    from local_ai_hub.recipe_discovery import _scheduled_experiment_identity

    option = {"id": "threads-2", "parameters": {"threads": 2}}
    item = {**candidate("preferred"),
            "model_identity": {"id": "model", "revision": "r", "sha256": "a" * 64},
            "runtime_identity": {"id": "runtime", "version": "v", "closure_sha256": "b" * 64},
            "capability_predicates": {"requires": ["cpu"]}, "experiment_options": [option]}
    suite = {"suite_id": "suite", "data_sha256": "c" * 64, "seed": 0,
             "methodology": {"id": "quality-v1"}, "quality_floor": 0.9}
    identity, kind, _ = _scheduled_experiment_identity(item, option, role="embedding", benchmark_suite=suite)
    assert kind == "recipe_experiment_store_v1"
    observed = {**measurement("preferred", 0.95, 10), "experiment_id": identity, "stable_repeated_runs": True}
    def discover(row):
        return build_recipe_discovery_plan(hardware={"capabilities": {"cpu": True}}, candidates=[item],
                                           role="embedding", measurements=[row], trusted_measurements=True,
                                           benchmark_suite=suite)

    binding = discover(observed)["benchmark"]["recommendation"]["recipe_binding"]
    assert binding["status"] == "canonical_experiment"
    assert binding["recipe"] == {"threads": 2} and binding["spec"]["config"] == {"threads": 2}
    assert binding["activation_authorized"] is False
    unknown = discover({**observed, "experiment_id": "unknown"})["benchmark"]["recommendation"]["recipe_binding"]
    assert unknown["status"] == "unbound_measurement" and "recipe" not in unknown


def test_recommendation_binds_measured_combined_catalog_changes():
    from local_ai_hub.recipe_discovery import _scheduled_experiment_identity

    item = {**candidate("preferred"),
            "model_identity": {"id": "model", "revision": "r", "sha256": "a" * 64},
            "runtime_identity": {"id": "runtime", "version": "v", "closure_sha256": "b" * 64},
            "capability_predicates": {"requires": ["cpu"]},
            "recipe": {"threads": 4, "threads_batch": 4},
            "experiment_options": [{"id": "threads-2", "parameters": {"threads": 2}},
                                   {"id": "batch-2", "parameters": {"threads_batch": 2}}]}
    suite = {"suite_id": "suite", "data_sha256": "c" * 64, "seed": 0,
             "methodology": {"id": "quality-v1"}, "quality_floor": 0.9}
    config = {"threads": 2, "threads_batch": 2}
    identity, _, _ = _scheduled_experiment_identity(
        item, {"parameters": config}, role="embedding", benchmark_suite=suite)
    observed = {**measurement("preferred", 0.95, 10), "experiment_id": identity, "stable_repeated_runs": True}
    result = build_recipe_discovery_plan(hardware={"capabilities": {"cpu": True}}, candidates=[item],
                                         role="embedding", measurements=[observed],
                                         trusted_measurements=True, benchmark_suite=suite)
    binding = result["benchmark"]["recommendation"]["recipe_binding"]
    assert binding["status"] == "canonical_experiment"
    assert binding["recipe"] == config and binding["spec"]["config"] == config
    assert binding["option_ids"] == ["threads-2", "batch-2"]
    assert binding["activation_authorized"] is False


def test_resource_recommendation_requires_measured_primary_metric():
    result = plan([{**measurement("preferred", 0.95, 10), "stable_repeated_runs": True}],
                  priority=["vram", "quality"], benchmark_suite={"quality_floor": 0.9})
    assert result["benchmark"]["recommendation"]["state"] == "priority_evidence_required"
    assert result["benchmark"]["recommendation"]["measurement"] is None


def test_candidate_ranking_uses_best_floor_eligible_resource_measurement():
    high_quality = {**measurement("preferred", 0.99, 100), "stable_repeated_runs": True, "peak_memory_mib": 300}
    low_ram = {**measurement("preferred", 0.92, 100), "measurement_id": "preferred-low",
               "experiment_id": "preferred-low", "receipt_sha256": "b" * 64,
               "stable_repeated_runs": True, "peak_memory_mib": 100}
    below_floor = {**low_ram, "measurement_id": "preferred-bad", "experiment_id": "preferred-bad",
                   "receipt_sha256": "c" * 64, "quality_score": 0.8, "peak_memory_mib": 1}
    other = {**measurement("other", 0.95, 100), "stable_repeated_runs": True, "peak_memory_mib": 150}
    result = plan([high_quality, low_ram, below_floor, other], priority=["ram", "quality"],
                  benchmark_suite={"quality_floor": 0.9})
    assert result["baseline"]["candidate_id"] == "preferred"
    assert result["benchmark"]["recommendation"]["measurement"]["measurement_id"] == "preferred-low"
