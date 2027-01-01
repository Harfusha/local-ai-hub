from local_ai_hub.recipe_discovery import _experiment_id, build_recipe_discovery_plan
from local_ai_hub.http_routes_post import build_recipe_discovery_response
from local_ai_hub.recipe_candidate_store import RecipeCandidateStore, canonical_experiment_identity
from local_ai_hub.recipe_experiment_scheduler import run_recipe_experiment_schedule


def _candidate(candidate_id="qwen-cpu", **updates):
    value = {
        "id": candidate_id,
        "model_id": "approved-model@rev1",
        "backend_id": "cpu-runtime@1",
        "qualification_status": "qualified",
        "roles": ["fast_code"],
        "requires": ["avx2"],
        "preferred_capabilities": ["fast_ssd"],
        "min_resources": {"ram_gib": 8},
        "recipe": {"context_tokens": 4096},
        "experiment_options": [
            {"id": "threads-8", "parameters": {"threads": 8}, "expected_benefit": "higher throughput"},
            {"id": "flash-attention", "parameters": {"flash_attention": True}, "requires": ["flash_attention"]},
            {"id": "large-context", "parameters": {"context_tokens": 8192}, "requires_approval": True},
        ],
    }
    value.update(updates)
    return value


def test_qualified_portable_requirements_match_capabilities_not_host_identity():
    requirements = {"os": "windows", "architecture": "amd64", "isa_features": ["avx", "avx2"],
                    "minimum_logical_cores": 4, "minimum_physical_ram_bytes": 32 * 1024 ** 3}
    candidate = _candidate("stock", qualification_status="qualified", qualified_portable_requirements=requirements)
    static = {"os": "windows", "architecture": "x86_64", "cpu_isa_flags": ["avx", "avx2", "avx512f"],
              "logical_cpu_threads": 12, "installed_physical_ram_bytes": 64 * 1024 ** 3}
    for overrides, compatible in [
        ({}, True), ({"logical_cpu_threads": 4, "installed_physical_ram_bytes": 32 * 1024 ** 3}, True),
        ({"cpu_isa_flags": ["avx"]}, False), ({"installed_physical_ram_bytes": None}, False),
        ({"logical_cpu_threads": 2}, False), ({"os": "linux"}, False),
    ]:
        plan = build_recipe_discovery_plan(hardware={"capabilities": {"avx2": True},
            "available_resources": {"ram_gib": 16}, "static_capabilities": {**static, **overrides}},
            candidates=[candidate], role="fast_code")
        assert (plan["baseline"] is not None) is compatible


def test_runtime_distribution_platform_requires_matching_os_and_architecture():
    candidate = _candidate("stock", qualification_status="qualified",
                           runtime_distribution_manifest={"platform": "windows-amd64"})
    for static, expected in [
        ({"os": "windows", "architecture": "AMD64"}, None),
        ({"os": "linux", "architecture": "x86_64"}, "runtime_distribution_platform_mismatch"),
        ({"os": "windows", "architecture": "arm64"}, "runtime_distribution_platform_mismatch"),
        ({"os": "windows"}, "runtime_distribution_platform_unreported"),
    ]:
        plan = build_recipe_discovery_plan(
            hardware={"capabilities": {"avx2": True}, "available_resources": {"ram_gib": 16},
                      "static_capabilities": static},
            candidates=[candidate], role="fast_code",
        )
        if expected is None:
            assert plan["baseline"]["candidate_id"] == "stock"
        else:
            assert plan["baseline"] is None
            assert expected in plan["rejected_candidates"][0]["reasons"]


def test_pareto_does_not_assume_missing_metrics_are_equal():
    from local_ai_hub.recipe_discovery import _dominates

    fast = {"quality_score": 0.95, "duration_ms": 10}
    measured = {"quality_score": 0.9, "duration_ms": 20, "energy_j": 1}
    assert not _dominates(fast, measured)
    assert not _dominates(measured, fast)
    assert _dominates(fast, {"quality_score": 0.9, "duration_ms": 20})


def test_recommendation_requires_trusted_quality_floor_before_speed():
    def measurement(candidate, quality, duration):
        return {
            "candidate_id": candidate, "experiment_id": candidate + "-experiment",
            "measurement_id": candidate + "-measurement", "comparison_key": "same-suite",
            "receipt_sha256": "a" * 64, "completed": True, "truncated": False,
            "fallback_used": False, "synthetic": False, "native_execution": True,
            "physical_device_placement": True, "cleanup_confirmed": True,
            "stable_repeated_runs": True,
            "quality_score": quality, "duration_ms": duration,
        }

    arguments = {
        "hardware": {"capabilities": {"avx2": True}, "available_resources": {"ram_gib": 16}},
        "candidates": [_candidate("fast"), _candidate("slow")],
        "role": "fast_code",
        "measurements": [measurement("fast", 0.8, 10), measurement("slow", 0.95, 100)],
        "priority": ["speed"],
    }
    plan = build_recipe_discovery_plan(**arguments, benchmark_suite={"quality_floor": 0.9},
                                       trusted_measurements=True)
    recommendation = plan["benchmark"]["recommendation"]
    assert recommendation["measurement"]["candidate_id"] == "slow"
    assert recommendation["activation_authorized"] is False
    for floor in (None, True, float("nan"), -1):
        plan = build_recipe_discovery_plan(**arguments, benchmark_suite={"quality_floor": floor},
                                           trusted_measurements=True)
        assert plan["benchmark"]["recommendation"]["measurement"] is None
    plan = build_recipe_discovery_plan(**arguments, benchmark_suite={"quality_floor": 0.9})
    assert plan["benchmark"]["recommendation"]["measurement"] is None
    for limit in ({"max_task_duration_ms": 50}, {"max_energy_j": 10},
                  {"max_peak_memory_mib": 100}, {"max_task_duration_ms": True}):
        plan = build_recipe_discovery_plan(**arguments, benchmark_suite={"quality_floor": 0.9, **limit},
                                           trusted_measurements=True)
        assert plan["benchmark"]["recommendation"]["measurement"] is None
    arguments["measurements"][1]["stable_repeated_runs"] = False
    plan = build_recipe_discovery_plan(**arguments, benchmark_suite={"quality_floor": 0.9},
                                       trusted_measurements=True)
    assert plan["benchmark"]["recommendation"]["measurement"] is None
    arguments["measurements"] = [measurement("slow", 0.99, 100), measurement("slow", 0.95, 20)]
    arguments["measurements"][1]["measurement_id"] = "fast-repeat"
    plan = build_recipe_discovery_plan(**arguments, benchmark_suite={"quality_floor": 0.9},
                                       trusted_measurements=True)
    assert plan["benchmark"]["recommendation"]["measurement"]["measurement_id"] == "fast-repeat"


def test_legacy_recipe_experiment_id_stays_stable_without_version_identity():
    candidate = _candidate()
    option = candidate["experiment_options"][0]
    legacy_id = _experiment_id(candidate, option)
    assert legacy_id == "e5d22ef85efea5b6141c301a37170e21cb287606f97c597beaa728738c5e671d"

    changed_base = _candidate(
        recipe={"context_tokens": 8192},
        provenance={"model": {"id": "different-id"}},
        host_name="station-two",
    )
    assert _experiment_id(changed_base, changed_base["experiment_options"][0]) == legacy_id


def test_versioned_recipe_experiment_id_binds_artifacts_and_base_recipe():
    candidate = _candidate(model_version="rev1")
    option = candidate["experiment_options"][0]
    baseline = _experiment_id(candidate, option)

    for field in ("artifact_set_sha256", "model_sha256", "runtime_sha256"):
        changed = _candidate(model_version="rev1", **{field: "b" * 64})
        assert _experiment_id(changed, changed["experiment_options"][0]) != baseline

    changed_recipe = _candidate(model_version="rev1", recipe={"context_tokens": 8192})
    assert _experiment_id(changed_recipe, changed_recipe["experiment_options"][0]) != baseline


def test_versioned_recipe_identity_uses_provenance_fields_not_host_descriptions():
    candidate = _candidate(provenance={"model": {"version": "rev1", "host": "station-one"}})
    option = candidate["experiment_options"][0]
    baseline = _experiment_id(candidate, option)

    different_host = _candidate(provenance={"model": {"version": "rev1", "host": "station-two"}})
    assert _experiment_id(different_host, different_host["experiment_options"][0]) == baseline

    different_version = _candidate(provenance={"model": {"version": "rev2", "host": "station-one"}})
    assert _experiment_id(different_version, different_version["experiment_options"][0]) != baseline

    runtime = _candidate(runtime_provenance={"version": "runtime-1"})
    runtime_id = _experiment_id(runtime, runtime["experiment_options"][0])
    changed_runtime = _candidate(runtime_provenance={"version": "runtime-2"})
    assert _experiment_id(changed_runtime, changed_runtime["experiment_options"][0]) != runtime_id


def _measurement(measurement_id, candidate_id, comparison_key, **metrics):
    value = {
        "measurement_id": measurement_id,
        "experiment_id": f"experiment-{measurement_id}",
        "candidate_id": candidate_id,
        "comparison_key": comparison_key,
        "completed": True,
        "truncated": False,
        "fallback_used": False,
        "synthetic": False,
        "native_execution": True,
        "physical_device_placement": True,
        "cleanup_confirmed": True,
        "receipt_sha256": "a" * 64,
    }
    value.update(metrics)
    return value


def test_same_capabilities_choose_same_recipe_without_machine_identity():
    candidate = _candidate()
    first = build_recipe_discovery_plan(
        hardware={"name": "station-one", "capabilities": {"avx2": True, "fast_ssd": True}, "available_resources": {"ram_gib": 16}},
        candidates=[candidate], role="fast_code",
    )
    second = build_recipe_discovery_plan(
        hardware={"name": "laptop-two", "capabilities": {"avx2": True, "fast_ssd": True}, "available_resources": {"ram_gib": 16}},
        candidates=[candidate], role="fast_code",
    )
    assert first["baseline"]["candidate_id"] == second["baseline"]["candidate_id"] == "qwen-cpu"
    assert first["hardware"]["hardware_identity_used"] is False
    assert first["baseline"]["activation_authorized"] is False


def test_incompatible_and_unqualified_candidates_are_rejected_with_reasons():
    result = build_recipe_discovery_plan(
        hardware={"capabilities": {"avx2": True}, "available_resources": {"ram_gib": 4}},
        candidates=[_candidate("too-large"), _candidate("candidate", qualification_status="candidate")],
        role="fast_code",
    )
    reasons = {item["candidate_id"]: item["reasons"] for item in result["rejected_candidates"]}
    assert "resource_below_minimum:ram_gib" in reasons["too-large"]
    assert "candidate_not_qualified" in reasons["candidate"]
    assert result["baseline"] is None
    assert result["nearest_candidates"][0]["candidate_id"] == "too-large"


def test_unqualified_but_hardware_compatible_candidate_gets_gated_baseline_and_experiments():
    candidate = _candidate("candidate", qualification_status="candidate")
    result = build_recipe_discovery_plan(
        hardware={"capabilities": {"avx2": True, "fast_ssd": True}, "available_resources": {"ram_gib": 16}},
        candidates=[candidate], role="fast_code", benchmark_suite={"max_experiments": 3},
    )

    assert result["baseline"] is None
    assert result["compatible_candidates"] == []
    assert result["rejected_candidates"] == [{"candidate_id": "candidate", "reasons": ["candidate_not_qualified"]}]
    assert {item["option_id"] for item in result["experiments"]} == {"threads-8", "large-context"}
    schedule = result["benchmark"]["schedule"]
    assert [item["kind"] for item in schedule] == ["baseline", "optimization", "optimization"]
    assert schedule[0]["status"] == "qualification_baseline_needed"
    assert schedule[0]["candidate_qualification_status"] == "candidate"
    assert schedule[0]["scheduler_input"] is None
    assert all(item["execution_authorized"] is False for item in schedule)
    assert result["execution"]["performed"] is False


def test_unqualified_candidate_with_unknown_hard_capability_gets_no_experiment():
    candidate = _candidate("unknown-cuda", qualification_status="candidate", requires=["cuda"])
    result = build_recipe_discovery_plan(
        hardware={"capabilities": {}, "available_resources": {"ram_gib": 16}},
        candidates=[candidate], role="fast_code",
    )

    assert result["baseline"] is None
    assert result["experiments"] == []
    assert result["benchmark"]["schedule"] == []
    assert result["rejected_candidates"][0]["reasons"] == ["candidate_not_qualified", "missing_capability:cuda"]


def test_unqualified_baseline_uses_explicit_manifest_priority_not_candidate_id():
    long = _candidate("qwen-cuda-long", qualification_status="candidate", requires=[])
    long["qualification_baseline_priority"] = 1
    short = _candidate("qwen-cuda-short", qualification_status="candidate", requires=[])
    short["qualification_baseline_priority"] = 0

    first = build_recipe_discovery_plan(
        hardware={"capabilities": {}, "available_resources": {"ram_gib": 16}},
        candidates=[long, short], role="fast_code",
    )
    second = build_recipe_discovery_plan(
        hardware={"capabilities": {}, "available_resources": {"ram_gib": 16}},
        candidates=[short, long], role="fast_code",
    )

    assert first["benchmark"]["schedule"][0]["candidate_id"] == "qwen-cuda-short"
    assert second["benchmark"]["schedule"][0]["candidate_id"] == "qwen-cuda-short"


def test_rejected_recipe_is_not_reintroduced_as_a_qualification_candidate():
    candidate = _candidate("rejected", qualification_status="rejected")
    result = build_recipe_discovery_plan(
        hardware={"capabilities": {"avx2": True, "fast_ssd": True}, "available_resources": {"ram_gib": 16}},
        candidates=[candidate], role="fast_code",
    )

    assert result["experiments"] == []
    assert result["benchmark"]["schedule"] == []


def test_full_candidate_and_suite_use_the_experiment_store_canonical_identity(tmp_path):
    candidate = _candidate("candidate", qualification_status="candidate")
    candidate.update(
        model_identity={"id": "approved/model", "revision": "r1", "sha256": "a" * 64},
        runtime_identity={"id": "llama-cpp", "version": "b13584", "closure_sha256": "b" * 64},
        capability_predicates={"requires": ["avx2"], "min_resources": {"ram_gib": 8}},
        runtime_supported_parameters=["threads", "context_tokens"],
    )
    suite = {
        "max_experiments": 3,
        "suite_id": "fast-code-heldout-v1",
        "data_sha256": "c" * 64,
        "seed": 13,
        "methodology": {"id": "quality-latency-v1"},
    }

    result = build_recipe_discovery_plan(
        hardware={"capabilities": {"avx2": True, "fast_ssd": True}, "available_resources": {"ram_gib": 16}},
        candidates=[candidate], role="fast_code", benchmark_suite=suite,
    )
    expected = canonical_experiment_identity(candidate, {
        "role": "fast_code",
        "workload": {"suite_id": suite["suite_id"], "data_sha256": suite["data_sha256"]},
        "seed": suite["seed"], "methodology": suite["methodology"],
        "config": candidate["recipe"],
    })

    assert result["benchmark"]["schedule"][0]["experiment_id"] == expected
    assert result["benchmark"]["schedule"][0]["experiment_identity_type"] == "recipe_experiment_store_v1"
    baseline_input = result["benchmark"]["schedule"][0]["scheduler_input"]
    assert baseline_input is not None
    assert canonical_experiment_identity(baseline_input["candidate"], baseline_input["spec"]) == expected
    assert all(
        item["experiment_identity_type"] == "recipe_experiment_store_v1"
        and canonical_experiment_identity(item["scheduler_input"]["candidate"], item["scheduler_input"]["spec"])
        == item["id"]
        for item in result["experiments"]
    )
    scheduled = run_recipe_experiment_schedule(
        RecipeCandidateStore(tmp_path),
        [{**baseline_input, "baseline": True}],
        authorized_experiment_ids={expected}, max_experiments=1,
        is_installed_and_admitted=lambda *_: True,
        runner=lambda *_: {"outcome": {"status": "unit_test"}},
        verify_receipts=lambda *_: None,
    )
    assert scheduled["results"][0]["experiment_id"] == expected
    assert scheduled["results"][0]["status"] == "unverified_attempt"
    assert RecipeCandidateStore(tmp_path).find_experiment(expected)["status"] == "unverified_attempt"


def test_only_supported_options_are_proposed_and_none_are_authorized():
    result = build_recipe_discovery_plan(
        hardware={"capabilities": {"avx2": True, "fast_ssd": True}, "available_resources": {"ram_gib": 16}},
        candidates=[_candidate()], role="fast_code",
    )
    options = {item["option_id"]: item for item in result["experiments"]}
    assert set(options) == {"threads-8", "large-context"}
    assert options["large-context"]["requires_approval"] is True
    assert all(item["execution_authorized"] is False for item in result["experiments"])
    assert all(item["supported_by_manifest"] == "unverified" for item in result["experiments"])
    assert result["execution"]["performed"] is False


def test_pareto_frontier_ignores_incomplete_truncated_and_other_comparison_sets():
    measurements = [
        _measurement("a", "a", "same", quality_score=0.9, duration_ms=100, energy_j=20),
        _measurement("b", "b", "same", quality_score=0.8, duration_ms=110, energy_j=25),
        _measurement("c", "c", "other", quality_score=0.7, duration_ms=90),
        _measurement("bad", "bad", "same", truncated=True, quality_score=1.0, duration_ms=1),
        _measurement("fallback", "fallback", "same", fallback_used=True, quality_score=1.0, duration_ms=1),
    ]
    result = build_recipe_discovery_plan(
        hardware={"capabilities": {"avx2": True, "fast_ssd": True}, "available_resources": {"ram_gib": 16}},
        candidates=[_candidate()], role="fast_code", measurements=measurements, trusted_measurements=True,
    )
    frontiers = {item["comparison_key"]: item["measurement_ids"] for item in result["benchmark"]["pareto_frontiers"]}
    assert frontiers == {"other": ["c"], "same": ["a"]}
    assert result["benchmark"]["baseline_required"] is True


def test_untrusted_or_incomplete_attempts_never_satisfy_baseline_receipt():
    hardware = {"capabilities": {"avx2": True, "fast_ssd": True}, "available_resources": {"ram_gib": 16}}
    candidate = _candidate()
    initial = build_recipe_discovery_plan(hardware=hardware, candidates=[candidate], role="fast_code")
    baseline_id = initial["benchmark"]["schedule"][0]["experiment_id"]
    attempt = {"experiment_id": baseline_id, "completed": True}
    untrusted = build_recipe_discovery_plan(
        hardware=hardware, candidates=[candidate], role="fast_code", measurements=[attempt],
        attempted_experiment_ids=[baseline_id],
    )
    assert untrusted["benchmark"]["baseline_required"] is True
    assert untrusted["benchmark"]["schedule"][0]["status"] == "attempted_unqualified"
    assert untrusted["benchmark"]["measurement_evidence"]["state"] == "unverified_input_ignored"

    tuning_id = initial["benchmark"]["schedule"][1]["experiment_id"]
    unverified_tuning = build_recipe_discovery_plan(
        hardware=hardware, candidates=[candidate], role="fast_code",
        measurements=[{"experiment_id": tuning_id, "completed": True}],
    )
    assert tuning_id in {item["experiment_id"] for item in unverified_tuning["benchmark"]["schedule"]}
    deduped_tuning = build_recipe_discovery_plan(
        hardware=hardware, candidates=[candidate], role="fast_code",
        attempted_experiment_ids=[tuning_id],
    )
    assert tuning_id not in {item["experiment_id"] for item in deduped_tuning["benchmark"]["schedule"]}

    incomplete = _measurement("baseline", candidate["id"], "same", quality_score=0.9, duration_ms=80)
    incomplete["experiment_id"] = baseline_id
    incomplete["native_execution"] = False
    verified_path = build_recipe_discovery_plan(
        hardware=hardware, candidates=[candidate], role="fast_code", measurements=[incomplete],
        trusted_measurements=True,
    )
    assert verified_path["benchmark"]["baseline_required"] is True
    assert verified_path["benchmark"]["measurement_evidence"]["qualified"] == 0


def test_null_optional_metrics_are_safe_and_never_rank_as_measured_energy():
    measured = _measurement("one", "primary", "same", quality_score=0.8, duration_ms=90, energy_j=None)
    primary = _candidate("primary", quality_score=None)
    secondary = _candidate("secondary", requires=[], preferred_capabilities=[], quality_score=0.7)
    result = build_recipe_discovery_plan(
        hardware={"capabilities": {"avx2": True, "fast_ssd": True}, "available_resources": {"ram_gib": 16}},
        candidates=[primary, secondary], role="fast_code", measurements=[measured],
        priority=("energy", "quality"), trusted_measurements=True,
    )
    assert result["baseline"]["candidate_id"] in {"primary", "secondary"}
    assert result["benchmark"]["measurement_evidence"]["qualified"] == 1


def test_http_discovery_never_trusts_caller_supplied_measurement_receipts():
    result = build_recipe_discovery_response({
        "candidate_catalog": "selected_stock_models",
        "role": "embedding",
        "hardware": {"capabilities": {"cuda": True}, "available_resources": {"ram_gib": 32, "vram_gib": 16}},
        "measurements": [{
            "measurement_id": "caller-claim", "experiment_id": "caller-claim",
            "candidate_id": "nomic-cuda-batch64-t2", "comparison_key": "same",
            "completed": True, "truncated": False, "fallback_used": False,
            "synthetic": False, "native_execution": True, "cleanup_confirmed": True,
            "receipt_sha256": "a" * 64, "quality_score": 1.0, "duration_ms": 1.0,
        }],
    })
    assert result["benchmark"]["measurement_evidence"] == {
        "state": "unverified_input_ignored", "submitted": 1, "qualified": 0,
        "qualification_claims_accepted": False,
    }
    assert result["benchmark"]["baseline_required"] is True


def test_duplicate_candidate_ids_are_rejected_as_ambiguous():
    try:
        build_recipe_discovery_plan(
            hardware={"capabilities": {"avx2": True}, "available_resources": {"ram_gib": 16}},
            candidates=[_candidate(), _candidate()], role="fast_code",
        )
    except ValueError as exc:
        assert "duplicate candidate id" in str(exc)
    else:
        raise AssertionError("duplicate candidate IDs must fail")


def test_malformed_candidate_constraints_and_quality_are_rejected_explicitly():
    malformed = [
        _candidate("bad-requires", requires="avx2"),
        _candidate("bad-forbids", forbids={"cuda": True}),
        _candidate("bad-resources", min_resources={"ram_gib": "8"}),
        _candidate("bad-quality", quality_score="high"),
    ]
    result = build_recipe_discovery_plan(
        hardware={"capabilities": {"avx2": True}, "available_resources": {"ram_gib": 16}},
        candidates=malformed, role="fast_code",
    )
    reasons = {item["candidate_id"]: item["reasons"] for item in result["rejected_candidates"]}
    assert reasons["bad-requires"] == ["malformed_requires"]
    assert reasons["bad-forbids"] == ["malformed_forbids"]
    assert reasons["bad-resources"] == ["malformed_min_resources"]
    assert reasons["bad-quality"] == ["malformed_quality_score"]


def test_completed_experiment_identity_suppresses_exact_repeat():
    hardware = {"capabilities": {"avx2": True, "fast_ssd": True}, "available_resources": {"ram_gib": 16}}
    candidate = _candidate()
    initial = build_recipe_discovery_plan(hardware=hardware, candidates=[candidate], role="fast_code")
    known_id = next(item["id"] for item in initial["experiments"] if item["option_id"] == "threads-8")
    verified = _measurement("repeat", candidate["id"], "same", quality_score=0.9, duration_ms=80)
    verified["experiment_id"] = known_id
    repeated = build_recipe_discovery_plan(
        hardware=hardware, candidates=[candidate], role="fast_code",
        measurements=[verified], trusted_measurements=True,
    )
    assert all(item["id"] != known_id for item in repeated["experiments"])
    assert any(item["option_id"] == "large-context" for item in repeated["experiments"])


def test_malformed_priority_raises_input_error_instead_of_type_error():
    try:
        build_recipe_discovery_plan(
            hardware={"capabilities": {}, "available_resources": {}},
            candidates=[], role="fast_code", priority=[{"quality": True}],
        )
    except ValueError as exc:
        assert "priority must contain" in str(exc)
    else:
        raise AssertionError("malformed priority must fail validation")


def test_schedule_is_bounded_baseline_first_and_candidate_ranked():
    primary = _candidate("primary", experiment_options=[
        {"id": "low-gain", "parameters": {"threads": 4}, "expected_gain": 1},
        {"id": "high-gain", "parameters": {"threads": 8}, "expected_gain": 2},
    ])
    secondary = _candidate("secondary", requires=[], preferred_capabilities=[], experiment_options=[
        {"id": "very-high-gain", "parameters": {"batch": 8}, "expected_gain": 99},
    ])
    result = build_recipe_discovery_plan(
        hardware={"capabilities": {"avx2": True, "fast_ssd": True}, "available_resources": {"ram_gib": 16}},
        candidates=[secondary, primary], role="fast_code", benchmark_suite={"max_experiments": 3},
    )
    schedule = result["benchmark"]["schedule"]
    groups = result["benchmark"]["candidate_schedules"]
    assert [group["candidate_id"] for group in groups] == ["primary", "secondary"]
    assert sum(len(group["schedule"]) for group in groups) == 3
    assert len(schedule) == 2
    assert schedule[0]["kind"] == "baseline" and schedule[0]["mandatory"] is True
    assert schedule[1]["parameters"] == {"threads": 8}
    assert groups[1]["schedule"][0]["kind"] == "baseline"
    assert all(item["execution_authorized"] is False for group in groups for item in group["schedule"])
    selected = build_recipe_discovery_plan(
        hardware={"capabilities": {"avx2": True, "fast_ssd": True}, "available_resources": {"ram_gib": 16}},
        candidates=[secondary, primary], role="fast_code", benchmark_suite={"max_experiments": 1},
        schedule_candidate_id="secondary",
    )
    assert selected["benchmark"]["schedule"][0]["candidate_id"] == "secondary"
    assert len(selected["benchmark"]["candidate_schedules"]) == 1


def test_fallback_preserves_supplied_model_and_backend_provenance_without_claiming_proof():
    candidate = _candidate(
        model_revision="model-rev-3", model_sha256="a" * 64,
        backend_version="runtime-2.1", backend_sha256="b" * 64,
        manifest_provenance={"source": "registry", "manifest_sha256": "c" * 64},
    )
    result = build_recipe_discovery_plan(
        hardware={"capabilities": {"avx2": True, "fast_ssd": True}, "available_resources": {"ram_gib": 16}},
        candidates=[candidate], role="fast_code",
    )
    baseline = result["baseline"]
    assert baseline["status"] == "supplied_qualification_claim_unverified"
    assert baseline["safe_fallback_eligible"] is False
    assert baseline["provenance"]["model_revision"] == "model-rev-3"
    assert baseline["provenance"]["model_sha256"] == "a" * 64
    assert baseline["provenance"]["backend_version"] == "runtime-2.1"
    assert baseline["provenance"]["backend_sha256"] == "b" * 64
    assert baseline["provenance"]["manifest_provenance"]["manifest_sha256"] == "c" * 64
    assert "manifest_provenance_unverified" in result["evidence_gaps"]


def test_synthetic_hardware_matrix_selects_by_capabilities_not_identity():
    """Synthetic matrix only; no physical hardware or placement is proven."""
    candidates = [_candidate("cpu-generic", requires=[], preferred_capabilities=[])]
    definitions = [
        ("intel-igpu", ["igpu_intel", "openvino"], {"ram_gib": 16}),
        ("amd-igpu", ["igpu_amd", "openvino"], {"ram_gib": 16}),
        ("npu", ["npu", "openvino"], {"ram_gib": 16}),
        ("small-dgpu", ["cuda", "sm_89"], {"ram_gib": 16, "vram_gib": 8}),
        ("large-dgpu", ["cuda", "sm_120"], {"ram_gib": 32, "vram_gib": 32}),
        ("multi-gpu", ["cuda", "multi_gpu"], {"ram_gib": 64, "vram_gib": 64}),
    ]
    for candidate_id, required, resources in definitions:
        candidates.append(_candidate(
            candidate_id, requires=required, preferred_capabilities=required,
            min_resources={"ram_gib": 4, **({"vram_gib": 4} if "cuda" in required else {})},
        ))

    matrix = [
        ("Windows CPU", "windows", ["avx2"], {"ram_gib": 16}, "cpu-generic"),
        ("Linux CPU", "linux", ["avx2"], {"ram_gib": 16}, "cpu-generic"),
        ("macOS CPU", "macos", ["arm_neon"], {"ram_gib": 16}, "cpu-generic"),
        ("Intel iGPU", "windows", ["igpu_intel", "openvino"], {"ram_gib": 16}, "intel-igpu"),
        ("AMD iGPU", "linux", ["igpu_amd", "openvino"], {"ram_gib": 16}, "amd-igpu"),
        ("NPU", "windows", ["npu", "openvino"], {"ram_gib": 16}, "npu"),
        ("small dGPU", "linux", ["cuda", "sm_89"], {"ram_gib": 16, "vram_gib": 8}, "small-dgpu"),
        ("large dGPU", "windows", ["cuda", "sm_120"], {"ram_gib": 32, "vram_gib": 32}, "large-dgpu"),
        ("multi GPU", "linux", ["cuda", "multi_gpu"], {"ram_gib": 64, "vram_gib": 64}, "multi-gpu"),
    ]
    results = []
    for name, os_name, caps, resources, expected in matrix:
        result = build_recipe_discovery_plan(
            hardware={"name": name, "os": os_name, "capabilities": caps, "available_resources": resources},
            candidates=candidates, role="fast_code",
        )
        results.append(result["baseline"]["candidate_id"])
        assert result["baseline"]["candidate_id"] == expected
        assert result["hardware"]["hardware_identity_used"] is False

    assert results[:3] == ["cpu-generic"] * 3


def test_unknown_and_explicitly_unsupported_capabilities_are_distinguished():
    candidate = _candidate("cuda-only", requires=["cuda"])
    unknown = build_recipe_discovery_plan(
        hardware={"capabilities": {}, "available_resources": {"ram_gib": 16}},
        candidates=[candidate], role="fast_code",
    )
    assert unknown["baseline"] is None
    assert unknown["hardware"]["unreported_required_capabilities"] == ["cuda"]
    assert unknown["rejected_candidates"][0]["reasons"] == ["missing_capability:cuda"]

    explicitly_unknown = build_recipe_discovery_plan(
        hardware={"capabilities": {"cuda": None}, "available_resources": {"ram_gib": 16}},
        candidates=[candidate], role="fast_code",
    )
    assert explicitly_unknown["hardware"]["capability_status"] == {"cuda": "unknown"}
    assert explicitly_unknown["hardware"]["unreported_required_capabilities"] == ["cuda"]

    unsupported = build_recipe_discovery_plan(
        hardware={"capabilities": {"cuda": False}, "available_resources": {"ram_gib": 16}},
        candidates=[candidate], role="fast_code",
    )
    assert unsupported["hardware"]["capability_status"] == {"cuda": "unsupported"}
    assert unsupported["hardware"]["unreported_required_capabilities"] == []
    assert unsupported["rejected_candidates"][0]["reasons"] == ["unsupported_capability:cuda"]


def test_plan_marks_runtime_knobs_and_resource_thresholds_without_claiming_support():
    candidate = _candidate(
        runtime_supported_parameters=["threads"],
        min_resources={"ram_gib": 8},
        experiment_options=[{
            "id": "runtime-knobs",
            "parameters": {"threads": 8, "kv_cache_type": "q8_0"},
            "estimated_resources": {"ram_gib": 10},
        }],
    )
    plan = build_recipe_discovery_plan(
        hardware={"capabilities": {"avx2": True}, "available_resources": {"ram_gib": 16}},
        candidates=[candidate], role="fast_code",
    )
    experiment = plan["experiments"][0]
    assert experiment["runtime_knob_evidence"] == {
        "proposed": ["kv_cache_type", "threads"],
        "manifest_declared_supported": ["threads"],
        "unknown": ["kv_cache_type"],
        "verification": "no-runtime-probe-or-trusted-manifest-proof",
    }
    assert experiment["resource_estimates"] == {
        "minimum_requirements": {"ram_gib": 8},
        "estimated": {"ram_gib": 10},
        "status": "candidate-declared-unverified",
    }
    assert plan["benchmark"]["measurement_method"]["include_full_task_completion_time"] is True
    assert "quality_floor" in plan["benchmark"]["measurement_method"]["thresholds_missing"]
    assert experiment["execution_authorized"] is False


def _versioned_negative_capability_candidate(status="qualified"):
    return _candidate(
        "portable-recipe-with-exclusion",
        qualification_status=status,
        model_identity={"id": "approved-model", "revision": "rev1", "sha256": "a" * 64},
        runtime_identity={"id": "cpu-runtime", "version": "1", "closure_sha256": "b" * 64},
        capability_predicates={"requires": ["avx2"], "forbids": ["incompatible_driver"]},
        forbids=["incompatible_driver"],
    )


def test_versioned_fallback_requires_explicit_absence_of_forbidden_hardware():
    candidate = _versioned_negative_capability_candidate()
    generic = _candidate("generic-fallback", requires=[], preferred_capabilities=[])
    inventory_cases = [
        ({"avx2": True, "incompatible_driver": False}, None),
        ({"avx2": True, "incompatible_driver": True}, "forbidden_capability:incompatible_driver"),
        ({"avx2": True, "incompatible_driver": None}, "unreported_forbidden_capability:incompatible_driver"),
        ({"avx2": True}, "unreported_forbidden_capability:incompatible_driver"),
        (["avx2"], "unreported_forbidden_capability:incompatible_driver"),
        ({"avx2": True, "incompatible_driver": 0}, "unreported_forbidden_capability:incompatible_driver"),
    ]
    benchmark = {"suite_id": "portable-hardware-fixture", "data_sha256": "c" * 64,
                 "seed": 3, "methodology": {"id": "fixed-test"}}
    for inventory, reason in inventory_cases:
        plan = build_recipe_discovery_plan(
            hardware={"capabilities": inventory, "available_resources": {"ram_gib": 16}},
            candidates=[candidate], role="fast_code", benchmark_suite=benchmark,
        )
        expected_unknown = ["incompatible_driver"] if reason == "unreported_forbidden_capability:incompatible_driver" else []
        assert plan["hardware"]["unreported_forbidden_capabilities"] == expected_unknown
        if reason is None:
            assert plan["baseline"]["candidate_id"] == candidate["id"]
            assert plan["benchmark"]["schedule"][0]["scheduler_input"] is not None
            assert plan["benchmark"]["schedule"][0]["execution_authorized"] is False
        else:
            assert plan["baseline"] is None
            assert plan["experiments"] == []
            assert plan["benchmark"]["schedule"] == []
            assert plan["rejected_candidates"][0]["reasons"] == [reason]
            fallback = build_recipe_discovery_plan(
                hardware={"capabilities": inventory, "available_resources": {"ram_gib": 16}},
                candidates=[candidate, generic], role="fast_code",
            )
            assert fallback["baseline"]["candidate_id"] == generic["id"]
            assert fallback["baseline"]["activation_authorized"] is False


def test_unknown_forbidden_capability_blocks_unqualified_baseline_proposal():
    candidate = _versioned_negative_capability_candidate("candidate")
    benchmark = {"suite_id": "portable-hardware-fixture", "data_sha256": "c" * 64,
                 "seed": 3, "methodology": {"id": "fixed-test"}}
    absent = build_recipe_discovery_plan(
        hardware={"capabilities": {"avx2": True, "incompatible_driver": False},
                  "available_resources": {"ram_gib": 16}},
        candidates=[candidate], role="fast_code", benchmark_suite=benchmark,
    )
    assert absent["baseline"] is None
    assert absent["benchmark"]["schedule"][0]["status"] == "qualification_baseline_needed"
    assert absent["benchmark"]["schedule"][0]["execution_authorized"] is False
    assert absent["rejected_candidates"][0]["reasons"] == ["candidate_not_qualified"]

    unknown = build_recipe_discovery_plan(
        hardware={"capabilities": {"avx2": True}, "available_resources": {"ram_gib": 16}},
        candidates=[candidate], role="fast_code", benchmark_suite=benchmark,
    )
    assert unknown["rejected_candidates"][0]["reasons"] == [
        "candidate_not_qualified", "unreported_forbidden_capability:incompatible_driver",
    ]
    assert unknown["experiments"] == []
    assert unknown["benchmark"]["schedule"] == []
    assert unknown["hardware"]["unreported_forbidden_capabilities"] == ["incompatible_driver"]


def test_nonboolean_required_capability_is_consistently_reported_unknown():
    plan = build_recipe_discovery_plan(
        hardware={"capabilities": {"avx2": 1}, "available_resources": {"ram_gib": 16}},
        candidates=[_candidate()], role="fast_code",
    )
    assert plan["hardware"]["capability_status"] == {"avx2": "unknown"}
    assert plan["hardware"]["unreported_required_capabilities"] == ["avx2"]
    assert plan["hardware"]["unreported_forbidden_capabilities"] == []
    assert plan["baseline"] is None
    assert plan["rejected_candidates"][0]["reasons"] == ["missing_capability:avx2"]


def test_plan_exposes_exact_missing_recipe_execution_evidence(tmp_path):
    candidate = _versioned_negative_capability_candidate()
    benchmark = {"suite_id": "portable-hardware-fixture", "data_sha256": "c" * 64,
                 "seed": 3, "methodology": {"id": "fixed-test"}}
    plan = build_recipe_discovery_plan(
        hardware={"capabilities": {"avx2": True, "incompatible_driver": False},
                  "available_resources": {"ram_gib": 16}},
        candidates=[candidate], role="fast_code", benchmark_suite=benchmark,
    )

    blockers = [
        "recipe_bound_task_execution_api_missing",
        "task_run_origin_authentication_missing",
        "exact_model_revision_receipt_missing",
        "installed_artifact_admission_unavailable",
        "runtime_closure_receipt_missing",
        "cleanup_receipt_missing",
    ]
    assert plan["execution"]["performed"] is False
    assert plan["execution"]["execution_supported"] is False
    assert plan["execution"]["blockers"] == blockers
    assert all(blocker in plan["evidence_gaps"] for blocker in blockers)
    from local_ai_hub.recipe_candidate_store import RecipeCandidateStore
    from local_ai_hub.recipe_experiment_scheduler import plan_recipe_discovery_experiments
    schedule_plan = plan_recipe_discovery_experiments(
        RecipeCandidateStore(tmp_path), plan, max_experiments=8,
    )
    assert schedule_plan["execution_blockers"] == blockers
