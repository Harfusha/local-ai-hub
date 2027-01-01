from local_ai_hub.recipe_metrics import aggregate_optional, dominates


def test_pareto_accounts_for_latency_memory_throughput_and_missing_dimensions():
    base = {"quality_score": 0.9, "duration_ms": 100, "ttft_ms": 20,
            "peak_vram_mib": 1000, "throughput_per_second": 10}
    faster = {**base, "duration_ms": 80, "throughput_per_second": 12}
    assert dominates(faster, base)
    assert not dominates(base, faster)
    assert not dominates({**faster, "peak_vram_mib": 1100}, base)
    assert not dominates({**faster, "ttft_ms": None}, base)
    assert not dominates({**faster, "ttft_ms": float("nan")}, base)


def test_repeat_aggregation_requires_all_samples_and_keeps_peak():
    metrics = aggregate_optional([
        {"peak_memory_mib": 100, "ttft_ms": 10, "energy_j": 2},
        {"peak_memory_mib": 120, "ttft_ms": 30},
    ])
    assert metrics["peak_memory_mib"] == 120
    assert metrics["ttft_ms"] == 20
    assert metrics["energy_j"] is None


def test_preprocessing_measurements_use_mib_and_full_elapsed_throughput():
    from local_ai_hub.recipe_preprocessing_benchmark import preprocessing_observed_metrics

    rows = [{"elapsed_ms": 100, "output_tokens": 10, "ram_bytes": 2 ** 20,
             "vram_bytes": 0, "ttft_ms": 20},
            {"elapsed_ms": 300, "output_tokens": 30, "ram_bytes": 2 ** 21,
             "vram_bytes": 2 ** 20, "ttft_ms": None}]
    metrics = preprocessing_observed_metrics(rows)
    assert metrics == {"peak_memory_mib": 2, "peak_vram_mib": 1, "energy_j": None,
                       "cold_start_ms": None, "ttft_ms": None, "throughput_per_second": 100}
    rows[1]["ttft_ms"] = 40
    assert preprocessing_observed_metrics(rows)["ttft_ms"] == 30
    rows[0].update(phase="cold", cold_start_ms=50, energy_j=2)
    rows[1].update(phase="warm", energy_j=3)
    measured = preprocessing_observed_metrics(rows)
    assert measured["energy_j"] == 5 and measured["cold_start_ms"] == 50
    del rows[0]["energy_j"]
    assert preprocessing_observed_metrics(rows)["energy_j"] is None
    rows[1].update(phase="cold", cold_start_ms=None)
    assert preprocessing_observed_metrics(rows)["cold_start_ms"] is None


def test_discovery_limits_do_not_accept_missing_or_excessive_metrics():
    from local_ai_hub.recipe_discovery import build_recipe_discovery_plan

    candidate = {"id": "candidate", "model_id": "model", "backend_id": "cpu", "roles": ["embedding"],
                 "qualification_status": "qualified", "recipe": {}}
    measurement = {"candidate_id": "candidate", "experiment_id": "e", "measurement_id": "m",
                   "comparison_key": "group", "receipt_sha256": "a" * 64, "completed": True,
                   "truncated": False, "fallback_used": False, "synthetic": False, "native_execution": True,
                   "physical_device_placement": True, "cleanup_confirmed": True, "stable_repeated_runs": True,
                   "quality_score": 0.9, "duration_ms": 100, "ttft_ms": 20, "throughput_per_second": 10}

    def recommendation(**limits):
        return build_recipe_discovery_plan(
            hardware={"capabilities": {}}, candidates=[candidate], role="embedding", measurements=[measurement],
            trusted_measurements=True, benchmark_suite={"quality_floor": 0.85, **limits},
        )["benchmark"]["recommendation"]["measurement"]

    assert recommendation(max_ttft_ms=25, min_throughput_per_second=9) is not None
    assert recommendation(max_ttft_ms=19) is None
    assert recommendation(min_throughput_per_second=11) is None
    assert recommendation(max_peak_vram_mib=100) is None


def test_qualification_requires_measured_optional_metrics_and_respects_limits():
    from local_ai_hub.recipe_qualification_gate import evaluate_recipe_qualification

    spec = {"workload": {"suite_id": "suite", "data_sha256": "a" * 64},
            "seed": 1, "methodology": {"id": "fixed"}}
    flags = {"completed": True, "truncated": False, "fallback_used": False, "synthetic": False,
             "native_execution": True, "physical_device_placement": True, "cleanup_confirmed": True}
    baseline = [{**flags, "measurement_id": f"b{i}", "experiment_id": "base", "quality_score": 0.9,
                 "duration_ms": 100, "ttft_ms": 20, "throughput_per_second": 10} for i in range(3)]
    candidate = [{**row, "measurement_id": f"c{i}", "experiment_id": "candidate", "duration_ms": 80,
                  "ttft_ms": 15, "throughput_per_second": 12} for i, row in enumerate(baseline)]
    thresholds = {"minimum_quality_score": 0.85, "maximum_quality_regression": 0.01,
                  "minimum_repeats": 3, "maximum_completion_time_ms": 110, "maximum_duration_cv": 0.05,
                  "maximum_metrics": {"ttft_ms": 18}, "minimum_metrics": {"throughput_per_second": 11}}

    def evaluate():
        return evaluate_recipe_qualification(baseline_spec=spec, candidate_spec=spec, baseline_measurements=baseline,
                                             candidate_measurements=candidate, thresholds=thresholds, trusted_inputs=True)

    assert evaluate()["promotion_ready"] is True
    candidate[0]["ttft_ms"] = 25
    assert "candidate_metric_exceeds_limit:ttft_ms" in evaluate()["reasons"]
    del baseline[0]["throughput_per_second"]
    assert "baseline_required_metric_missing:throughput_per_second" in evaluate()["reasons"]
