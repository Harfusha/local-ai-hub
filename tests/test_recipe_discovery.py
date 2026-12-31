from local_ai_hub.recipe_discovery import build_recipe_discovery_plan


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
        {"measurement_id": "a", "candidate_id": "a", "comparison_key": "same", "completed": True, "quality_score": 0.9, "duration_ms": 100, "energy_j": 20},
        {"measurement_id": "b", "candidate_id": "b", "comparison_key": "same", "completed": True, "quality_score": 0.8, "duration_ms": 110, "energy_j": 25},
        {"measurement_id": "c", "candidate_id": "c", "comparison_key": "other", "completed": True, "quality_score": 0.7, "duration_ms": 90},
        {"measurement_id": "bad", "candidate_id": "bad", "comparison_key": "same", "completed": True, "truncated": True, "quality_score": 1.0, "duration_ms": 1},
        {"measurement_id": "fallback", "candidate_id": "fallback", "comparison_key": "same", "completed": True, "fallback_used": True, "quality_score": 1.0, "duration_ms": 1},
    ]
    result = build_recipe_discovery_plan(
        hardware={"capabilities": {"avx2": True, "fast_ssd": True}, "available_resources": {"ram_gib": 16}},
        candidates=[_candidate()], role="fast_code", measurements=measurements,
    )
    frontiers = {item["comparison_key"]: item["measurement_ids"] for item in result["benchmark"]["pareto_frontiers"]}
    assert frontiers == {"other": ["c"], "same": ["a"]}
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
    repeated = build_recipe_discovery_plan(
        hardware=hardware, candidates=[candidate], role="fast_code",
        measurements=[{"experiment_id": known_id, "completed": True}],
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
    assert len(schedule) == 3
    assert schedule[0]["kind"] == "baseline" and schedule[0]["mandatory"] is True
    assert [item["parameters"] for item in schedule[1:]] == [{"threads": 8}, {"threads": 4}]
    assert all(item["execution_authorized"] is False for item in schedule)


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
