import pytest

from local_ai_hub.recipe_discovery_alternatives import capability_recipe_matrix, plan_discovery_alternatives
from local_ai_hub.selected_pack_installer import selected_stock_recipe_candidates


def test_gpu_estimates_rank_over_budget_after_feasible_without_claiming_placement(monkeypatch, tmp_path):
    import local_ai_hub.recipe_discovery_alternatives as module

    candidates = [{"id": name, "model_id": name, "backend_id": "llama_cpp:rev:cuda",
                   "qualification_status": "candidate", "recipe": {}} for name in ("large", "small", "unknown")]
    plan = {"baseline": None, "hardware": {"available_resources": {"vram_mib": 1024}},
            "rejected_candidates": [{"candidate_id": c["id"], "reasons": ["candidate_not_qualified"]}
                                    for c in candidates]}
    def estimate(candidate, *_args):
        size = {"large": 2 * 1024**3, "small": 512 * 1024**2}.get(candidate["id"])
        return {"status": "gguf_full_offload_scenario", "estimated_vram_bytes": size} if size else {"status": "unavailable"}
    monkeypatch.setattr(module, "_estimate_local_gpu", estimate)
    result = module.plan_discovery_alternatives(
        plan, candidates, preferred_model_ids=("large",), local_model_paths={c["id"]: "local" for c in candidates},
        model_config={"recipe_discovery": {"models_root": str(tmp_path)}},
    )["alternatives"]
    assert result[-1]["candidate_id"] == "large"
    assert result[-1]["resource_assessment"]["status"] == "estimated_exceeds_available"
    assert result[-1]["resource_assessment"]["comparisons"]["vram"]["estimated_headroom_bytes"] == -1024**3
    assert result[-1]["resource_assessment"]["placement_verified"] is False
    assert "review_memory_estimate_and_placement" in result[-1]["next_actions"]
    assert next(r for r in result if r["candidate_id"] == "unknown")["resource_assessment"]["status"] == "unknown"
    assert next(r for r in result if r["candidate_id"] == "small")["resource_assessment"]["status"] == "within_reported_estimate"


@pytest.mark.parametrize("role,profile,action,flag,fields", [
    ("preprocessing", "gemma-cpu-short-4k", "evaluate_cpu_preprocessing_recipes", None, {"cases", "output_schema"}),
    ("embedding", "nomic-notebook-cpu-batch8-t4", "evaluate_cpu_embedding_recipes", "--embedding",
     {"dataset_json", "quality_floor"}),
    ("preprocessing", "qwen-cuda-short-q4-dflash2-n7", "evaluate_cuda_preprocessing_recipes", "--cuda",
     {"cases", "output_schema", "gpu_identity", "gpu_limit_mib"}),
    ("preprocessing", "qwen-cuda-long-q4-dflash2-n7", "evaluate_cuda_preprocessing_recipes", "--cuda",
     {"cases", "output_schema", "gpu_identity", "gpu_limit_mib"}),
])
def test_stock_alternatives_identify_existing_operator_comparison(role, profile, action, flag, fields):
    candidate = next(c for c in selected_stock_recipe_candidates(role) if c["id"] == profile)
    plan = {"baseline": None, "rejected_candidates": [
        {"candidate_id": profile, "reasons": ["candidate_not_qualified"]}]}
    row = plan_discovery_alternatives(plan, [candidate])["alternatives"][0]
    guidance = row["operator_comparison"]
    assert guidance["action"] == action
    assert fields <= set(guidance["request_fields"])
    assert guidance["baseline_recipe"] == candidate["recipe"]
    assert guidance["cli_template"][:2] == ["python", "tools/recipe_preprocessing_execute.py"]
    assert (flag in guidance["cli_template"]) if flag else not any(
        x in guidance["cli_template"] for x in ("--cuda", "--embedding"))
    assert guidance["execution_authorized"] is False
    assert guidance["installation_authorized"] is False


def test_local_estimation_uses_configured_central_root(monkeypatch, tmp_path):
    import local_ai_hub.recipe_discovery_alternatives as module

    configured = tmp_path / "configured"
    environment = tmp_path / "environment"
    monkeypatch.setenv("LOCAL_AI_HUB_MODELS_ROOT", str(environment))
    config = {"recipe_discovery": {"models_root": str(configured)}}
    assert module._configured_model_root(config) == configured
    assert module._configured_model_root(None) == environment
    assert module._configured_model_root({"recipe_discovery": {"models_root": "relative"}}) is None
    candidate = {"id": "cpu", "model_id": "model", "backend_id": "llama_cpp:rev:cpu",
                 "qualification_status": "candidate", "recipe": {}}
    plan = {"baseline": None, "rejected_candidates": [
        {"candidate_id": "cpu", "reasons": ["candidate_not_qualified"]}]}
    seen = []
    monkeypatch.setattr(module, "_estimate_local_cpu",
                        lambda candidate, path, root, deadline: seen.append(root) or {"status": "unavailable"})
    module.plan_discovery_alternatives(plan, [candidate], local_model_paths={"cpu": str(configured / "m.gguf")},
                                       model_config=config)
    assert seen == [configured]



@pytest.mark.parametrize("role,profile,metric,value", [
    ("preprocessing", "qwen-cuda-short-q4-dflash2-n7", "IFBench", 59.2),
    ("preprocessing", "gemma-cpu-short-4k", "MMLU Pro", 60.0),
    ("embedding", "nomic-notebook-cpu-batch8-t4", "MIRACL", 65.80),
    ("vision", "qwen-vision-nvfp4-b13584-cuda", "MMMU Pro Vision", 70.1),
])
def test_publisher_reference_is_scoped_to_declared_artifact(role, profile, metric, value):
    from local_ai_hub.recipe_discovery_alternatives import _comparison_evidence

    candidate = next(c for c in selected_stock_recipe_candidates(role) if c["id"] == profile)
    evidence = _comparison_evidence(candidate)
    review = evidence["publisher_reference_review"]
    assert evidence["documentation_review_scope"] == "original_model_card_only"
    assert review["role"] == role
    assert {row["name"]: row["value"] for row in review["benchmarks"]}[metric] == value
    assert review["artifact_identity_verified"] is False
    assert review["local_quality_verified"] is False
    altered = {**candidate, "artifact_provenance": [
        {**artifact, "revision": "0" * 40} for artifact in candidate["artifact_provenance"]
    ]}
    assert _comparison_evidence(altered)["publisher_reference_review"] is None


def test_comparison_links_only_pinned_publisher_cards():
    from local_ai_hub.recipe_discovery_alternatives import _comparison_evidence

    evidence = _comparison_evidence({
        "backend_id": "llama_cpp:rev:cpu",
        "artifact_provenance": [
            {"kind": "model", "sha256": "a" * 64, "repository": "org/model", "revision": "b" * 40},
            {"kind": "draft", "sha256": "c" * 64, "repository": "../bad", "revision": "d" * 40},
            {"kind": "model", "sha256": "e" * 64, "repository": "org/model", "revision": "main"},
        ],
    })
    cards = evidence["publisher_model_cards"]
    assert len(cards) == 1
    assert cards[0]["url"] == "https://huggingface.co/org/model/blob/" + "b" * 40 + "/README.md"
    assert cards[0]["reviewed"] is False and cards[0]["publisher_identity_verified"] is False
    assert evidence["runtime_documentation"]
    assert not _comparison_evidence({"backend_id": "other"})["runtime_documentation"]


def test_alternatives_expose_pinned_sources_without_claiming_comparable_benchmarks():
    candidate = {
        "id": "candidate", "model_id": "selected", "backend_id": "llama_cpp:rev:cpu",
        "qualification_status": "candidate", "recipe": {},
        "artifact_provenance": [{"kind": "model", "sha256": "a" * 64, "repository": "org/model",
                                 "revision": "rev", "size_bytes": 100}, {"sha256": "invalid"}],
        "runtime_distribution_manifest": {"sources": [
            {"sha256": "b" * 64, "source_url": "https://example.org/runtime", "size_bytes": 20}]},
        "qualification_evidence": "c" * 64, "historical_evidence_scope": "different-workload",
    }
    plan = {"baseline": None, "rejected_candidates": [
        {"candidate_id": "candidate", "reasons": ["candidate_not_qualified"]}]}
    row = plan_discovery_alternatives(plan, [candidate])["alternatives"][0]
    evidence = row["comparison_evidence"]
    assert len(evidence["model_artifact_references"]) == 1
    assert evidence["runtime_distribution_references"][0]["sha256"] == "b" * 64
    assert evidence["historical_receipt_sha256"] == "c" * 64
    assert evidence["historical_scope"] == "different-workload"
    assert evidence["comparable_benchmark_status"] == "requires_verified_same_workload_measurements"
    assert evidence["documentation_reviewed"] is False
    assert row["qualification_needed"] is True


def test_unmatched_guidance_exposes_only_declared_safe_optimization_options(tmp_path):
    import json
    from tools.recipe_discovery import _read_input
    from local_ai_hub.http_routes_post import build_recipe_discovery_response

    payload = {
        "role": "fast_code",
        "hardware": {"capabilities": {"avx2": False}, "available_resources": {"ram_gib": 4}},
        "candidates": [{
            "id": "cpu", "model_id": "approved", "backend_id": "llama_cpp:cpu",
            "qualification_status": "candidate", "roles": ["fast_code"], "requires": ["avx2"],
            "min_resources": {"ram_gib": 8}, "recipe": {"threads": 2},
            "qualified_portable_requirements": {"os": "windows", "architecture": "amd64",
                "isa_features": ["avx2"], "minimum_logical_cores": 4,
                "minimum_physical_ram_bytes": 8 * 1024 ** 3},
            "runtime_supported_parameters": ["threads", "device"],
            "experiment_options": [
                {"id": "threads", "parameters": {"threads": 4}, "expected_benefit": "throughput",
                 "risks": ["memory"]},
                {"id": "unknown", "parameters": {"unreported": 1}},
                {"id": "vulkan", "parameters": {"device": "vulkan"}},
                {"id": "flash", "parameters": {"threads": 2}, "requires": ["flash_attention"]},
            ],
        }],
    }
    source = tmp_path / "request.json"
    source.write_text(json.dumps(payload), encoding="utf-8")
    cli_plan = _read_input(str(source))
    api_plan = build_recipe_discovery_response(payload, config={})
    cli = cli_plan["fallback_guidance"]
    api = api_plan["fallback_guidance"]
    assert cli == api
    role_candidate = cli_plan["selected_role_candidate_reference"]
    assert role_candidate == api_plan["selected_role_candidate_reference"]
    assert role_candidate["tier_id"] == "fast"
    assert role_candidate["compatibility_status"] == "not_evaluated"
    assert role_candidate["execution_authorized"] is False
    assert role_candidate["installation_authorized"] is False
    assert role_candidate["activation_authorized"] is False
    assert api_plan.get("discovery_next_steps") is None
    next_steps = cli_plan["discovery_next_steps"]
    assert next_steps["execution_authorized"] is False
    assert next_steps["installation_authorized"] is False
    assert next_steps["excluded"][0]["candidate_id"] == "cpu"
    row = cli["candidates"][0]
    assert row["portable_requirements"]["isa_features"] == ["avx2"]
    assert [option["option_id"] for option in row["optimization_options"]] == ["threads", "flash"]
    assert row["optimization_options"][1]["prerequisites"] == {"flash_attention": "unknown"}
    assert all(not option["runnable"] and option["requires_approval"] for option in row["optimization_options"])
    assert not row["runnable"] and not cli["execution_authorized"]


def test_unmatched_custom_catalog_guidance_reaches_cli_and_api(tmp_path):
    import json
    from tools.recipe_discovery import _read_input
    from local_ai_hub.http_routes_post import build_recipe_discovery_response

    payload = {
        "role": "fast_code",
        "hardware": {
            "capabilities": {"avx2": False, "npu": None, "igpu": True},
            "available_resources": {"ram_gib": 4, "vram_gib": None},
            "static_capabilities": {"cpu_isa_flags": ["avx"], "architecture": "amd64"},
        },
        "candidates": [{
            "id": "test-cpu", "model_id": "test-model", "backend_id": "llama_cpp:cpu",
            "qualification_status": "candidate", "roles": ["fast_code"],
            "requires": ["avx2", "npu"], "forbids": ["igpu"],
            "min_resources": {"ram_gib": 8, "vram_gib": 2},
            "recipe": {"context_tokens": 4096}, "runtime_identity": {"revision": "test"},
        }],
    }
    source = tmp_path / "request.json"
    source.write_text(json.dumps(payload), encoding="utf-8")
    cli = _read_input(str(source))["fallback_guidance"]
    api = build_recipe_discovery_response(payload, config={})["fallback_guidance"]
    assert cli == api
    assert cli["hardware_snapshot"]["static_capabilities"]["cpu_isa_flags"] == ["avx"]
    assert cli["capability_status"] == {"avx2": "unsupported", "npu": "unknown", "igpu": "supported"}
    row = cli["candidates"][0]
    assert row["required_capabilities"] == {"avx2": "unsupported", "npu": "unknown"}
    assert row["forbidden_capabilities"] == {"igpu": "supported"}
    assert set(row["resource_gaps"]) == {"resource_below_minimum:ram_gib", "resource_unreported:vram_gib"}
    assert row["recipe"] == {"context_tokens": 4096}
    assert row["runtime_fingerprint"]["status"] == "not_observed"
    assert row["runnable"] is False and cli["native_qualification_proven"] is False
    assert cli["execution_authorized"] is False
    assert [step["action"] for step in cli["next_steps"]][-2:] == [
        "measure_repeated_baseline", "benchmark_supported_optimization_options",
    ]
    baseline = cli["next_steps"][-2]
    assert {"quality_score", "duration_ms"} <= set(baseline["metrics"])
    assert {"ttft_ms", "throughput_per_second", "peak_vram_mib", "energy_j",
            "cold_start_ms", "warm_start_ms"} <= set(baseline["optional_metrics"])
    assert baseline["measurement_method"]["reject_truncated_and_fallback_runs"] is True


def test_alternatives_prefer_model_from_nearest_declared_qualified_recipe():
    candidates = [
        {"id": "a", "model_id": "other", "backend_id": "llama_cpp:cpu", "qualification_status": "candidate"},
        {"id": "z", "model_id": "approved", "backend_id": "llama_cpp:cpu", "qualification_status": "candidate"},
    ]
    plan = {"fallback_guidance": {"nearest_qualified_recipes": [
        {"model_id": "approved", "qualification_evidence": "candidate_declared"},
        {"model_id": "untrusted", "qualification_evidence": "unknown"},
    ]}, "rejected_candidates": [{"candidate_id": c["id"], "reasons": ["candidate_not_qualified"]} for c in candidates]}
    result = plan_discovery_alternatives(plan, candidates)
    assert result["model_preference_source"] == "declared_qualified_recipes"
    assert [row["candidate_id"] for row in result["alternatives"]] == ["z", "a"]
    explicit = plan_discovery_alternatives(plan, candidates, preferred_model_ids=("other",))
    assert explicit["model_preference_source"] == "caller"
    assert explicit["alternatives"][0]["candidate_id"] == "a"


def test_alternative_baseline_uses_benchmark_metric_contract():
    candidate = {"id": "cpu", "model_id": "model", "backend_id": "llama_cpp:cpu",
                 "qualification_status": "candidate", "recipe": {"threads": 4}}
    benchmark = {"required_metrics": ["quality_score", "duration_ms"],
                 "optional_metrics": ["ttft_ms", "cold_start_ms", "warm_start_ms"],
                 "measurement_method": {"reject_truncated_and_fallback_runs": True}}
    plan = {"rejected_candidates": [{"candidate_id": "cpu", "reasons": ["candidate_not_qualified", "missing_capability:avx2"]}],
            "benchmark": benchmark}
    gap = plan_discovery_alternatives(plan, [candidate])["capability_evidence_gaps"][0]
    step = next(s for s in gap["optimization_plan"]["steps"] if s["action"] == "measure_repeated_baseline")
    assert step["metrics"] == benchmark["required_metrics"]
    assert step["optional_metrics"] == benchmark["optional_metrics"]
    assert step["measurement_method"] == benchmark["measurement_method"]


def test_cli_tuning_policy_matches_api_and_requires_state(tmp_path, monkeypatch):
    import json
    from tools.recipe_discovery import _read_input
    from local_ai_hub.http_routes_post import build_recipe_discovery_response
    from local_ai_hub import state_paths

    payload = {"role": "fast_code", "hardware": {}, "candidates": [],
               "tuning_policy": {"quality_floor": 0.9, "maximum_quality_spread": 0.02,
                                 "maximum_duration_ratio": 1.1}}
    source = tmp_path / "request.json"
    source.write_text(json.dumps(payload), encoding="utf-8")
    monkeypatch.setattr(state_paths, "configured_state_dir", lambda *_a, **_kw: tmp_path)
    with pytest.raises(ValueError, match="recipe_tuning_state_unavailable"):
        _read_input(str(source))
    cli = _read_input(str(source), state_dir=str(tmp_path))
    api = build_recipe_discovery_response(payload, config={})
    for key in ("tuning", "tuning_by_candidate", "tuning_deferred_candidate_ids"):
        assert cli[key] == api[key]
    payload["tuning_policy"] = {"unexpected": True}
    source.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(ValueError, match="recipe_tuning_policy_invalid"):
        _read_input(str(source), state_dir=str(tmp_path))


def test_nearest_qualified_recipes_are_separate_from_unqualified_candidates(tmp_path):
    import json
    from tools.recipe_discovery import _read_input
    from local_ai_hub.http_routes_post import build_recipe_discovery_response

    base = {"model_id": "approved", "backend_id": "llama_cpp:cpu", "roles": ["fast_code"],
            "requires": ["avx2"], "recipe": {"threads": 4}, "min_resources": {"ram_gib": 8}}
    payload = {"role": "fast_code", "hardware": {"capabilities": {"avx2": False},
               "available_resources": {"ram_gib": 4}}, "candidates": [
        {**base, "id": "qualified", "qualification_status": "qualified"},
        {**base, "id": "draft", "qualification_status": "candidate"},
        {**base, "id": "other-role", "qualification_status": "qualified", "roles": ["embedding"]},
    ]}
    source = tmp_path / "request.json"
    source.write_text(json.dumps(payload), encoding="utf-8")
    cli = _read_input(str(source))["fallback_guidance"]
    api = build_recipe_discovery_response(payload, config={})["fallback_guidance"]
    assert cli == api
    nearest = cli["nearest_qualified_recipes"]
    assert [row["candidate_id"] for row in nearest] == ["qualified"]
    assert "unsupported_capability:avx2" in nearest[0]["differences"]
    assert "resource_below_minimum:ram_gib" in nearest[0]["differences"]
    assert nearest[0]["compatible_on_this_host"] is False


def test_unmatched_guidance_handles_malformed_candidates_without_inventing_evidence():
    from local_ai_hub.recipe_discovery import build_recipe_discovery_plan

    plan = build_recipe_discovery_plan(
        hardware={"capabilities": {"avx2": 1}},
        candidates=[{"id": "bad", "min_resources": {"ram": "unknown"}, "requires": ["avx2"]}, {}],
        role="fast_code",
    )
    row = plan["fallback_guidance"]["candidates"][0]
    assert row["required_capabilities"]["avx2"] == "unknown"
    assert "malformed_min_resources" in row["rejection_reasons"]
    assert row["runnable"] is False



def test_qualified_path_does_not_propose_new_installation():
    result = plan_discovery_alternatives({"baseline": {"candidate_id": "known"}}, [])
    assert result["status"] == "qualified_path_available"
    assert result["alternatives"] == []
    assert result["execution_authorized"] is False


@pytest.mark.parametrize("preferred", [None, "existing", [""], [None]])
def test_preferred_model_ids_reject_malformed_values(preferred):
    with pytest.raises(ValueError, match="preferred_model_ids_invalid"):
        plan_discovery_alternatives({"baseline": None}, [], preferred_model_ids=preferred)


def test_runtime_fingerprint_is_explicitly_unknown_without_runtime_observation():
    candidate = {
        "id": "cpu", "model_id": "m", "backend_id": "llama_cpp:rev:cpu",
        "qualification_status": "candidate", "recipe": {}, "artifact_provenance": [],
        "runtime_identity": {"runtime": "llama.cpp", "revision": "rev"},
    }
    plan = {
        "baseline": None,
        "rejected_candidates": [{"candidate_id": "cpu", "reasons": ["candidate_not_qualified"]}],
        "benchmark": {"schedule": []},
    }

    result = plan_discovery_alternatives(plan, [candidate])

    assert result["alternatives"][0]["runtime_fingerprint_evidence"] == {
        "status": "not_observed", "confidence": "unknown", "sha256": None,
        "declared_identity": {"runtime": "llama.cpp", "revision": "rev"},
    }


def test_runtime_syntax_is_attached_only_to_matching_probed_schedule_rows():
    candidate = {"id": "cpu", "model_id": "m", "backend_id": "llama_cpp:rev:cpu",
                 "recipe": {}, "artifact_provenance": []}
    plan = {"baseline": None, "rejected_candidates": [{"candidate_id": "cpu", "reasons": ["candidate_not_qualified"]}],
            "benchmark": {"schedule": [
                {"candidate_id": "cpu", "experiment_id": "one", "kind": "baseline",
                 "runtime_command_state": "syntax_only", "command_template": ["server", "--help"]},
                {"candidate_id": "other", "experiment_id": "two", "kind": "baseline",
                 "runtime_command_state": "syntax_only", "command_template": ["other"]},
                {"candidate_id": "cpu", "experiment_id": "three", "kind": "optimization",
                 "runtime_command_state": "unavailable", "command_template": None},
            ]}}
    result = plan_discovery_alternatives(plan, [candidate])
    assert result["alternatives"][0]["runtime_syntax_evidence"] == [
        {"experiment_id": "one", "kind": "baseline", "command_template": ["server", "--help"],
         "state": "syntax_only"}]


def test_inventory_operation_and_precision_hints_remain_per_device_and_unverified():
    candidate = {"id": "gpu", "model_id": "model", "backend_id": "llama_cpp:rev:cuda",
                 "required_precision": "fp16"}
    plan = {"baseline": None, "role": "embedding", "rejected_candidates": [
        {"candidate_id": "gpu", "reasons": ["candidate_not_qualified"]}],
        "fallback_guidance": {"hardware_snapshot": {"static_inventory": {"accelerators": {"gpus": [
            {"inventory_index": 0, "backend": "cuda", "supported_operations": ["embedding"],
             "supported_precisions": None, "runtime_available": True},
            {"inventory_index": 1, "backend": "cuda", "supported_operations": ["generation"],
             "supported_precisions": ["fp16"], "runtime_available": True},
            {"inventory_index": 2, "backend": "openvino", "supported_operations": ["embedding"],
             "supported_precisions": ["fp16"]},
        ], "npus": []}}}}}
    result = plan_discovery_alternatives(plan, [candidate])
    row = result["alternatives"][0]
    evidence = row["hardware_execution_evidence"]
    assert evidence["device_placement"] == "unverified"
    assert evidence["supported_operations"] == "reported_unverified"
    assert evidence["supported_precisions"] == "reported_unverified"
    assert [(d["operation_status"], d["precision_status"]) for d in evidence["devices"]] == [
        ("reported_supported", "unknown"), ("unknown", "reported_supported")]
    assert all(d["runtime_binding_verified"] is False for d in evidence["devices"])
    assert result["execution_authorized"] is False


def test_unknown_capabilities_do_not_become_runnable_alternatives():
    candidates = [
        {"id": "cpu", "model_id": "existing", "backend_id": "llama_cpp:rev:cpu",
         "artifact_provenance": [{"size_bytes": 100}], "min_resources": {"ram_gib": 8},
         "runtime_supported_parameters": ["threads"], "recipe": {"threads": 4}},
        {"id": "gpu", "backend_id": "llama_cpp:rev:cuda"},
        {"id": "vk", "backend_id": "llama_cpp:rev:vulkan"},
        {"id": "other", "model_id": "other", "backend_id": "llama_cpp:rev:cpu",
         "artifact_provenance": [{"size_bytes": 10}]},
    ]
    plan = {"baseline": None, "rejected_candidates": [
        {"candidate_id": "cpu", "reasons": ["candidate_not_qualified"]},
        {"candidate_id": "gpu", "reasons": ["candidate_not_qualified", "missing_capability:cuda"]},
        {"candidate_id": "vk", "reasons": ["candidate_not_qualified"]},
        {"candidate_id": "other", "reasons": ["candidate_not_qualified"]},
    ]}
    result = plan_discovery_alternatives(plan, candidates, preferred_model_ids=("existing",))
    assert [row["candidate_id"] for row in result["alternatives"]] == ["cpu", "other"]
    assert [row["candidate_id"] for row in result["excluded"]] == ["gpu", "vk"]
    assert result["alternatives"][0]["resource_estimate"] == {
        "artifact_bytes": 100, "ram_bytes": None, "vram_bytes": None, "status": "artifact_size_only"}
    assert result["alternatives"][0]["minimum_requirements"] == {"ram_gib": 8}
    assert result["alternatives"][0]["runtime_parameter_evidence"] == "candidate_declared_unverified"
    assert result["alternatives"][0]["hardware_execution_evidence"] == {
        "supported_operations": "unknown", "supported_precisions": "unknown",
        "device_placement": "unverified",
    }
    assert result["alternatives"][0]["documentation"]
    gap = result["capability_evidence_gaps"][0]
    assert gap["candidate_declaration"]["evidence"] == "candidate_declared_unverified"
    assert gap["missing_capabilities"] == ["cuda"]
    assert gap["missing_resources"] == []
    assert gap["runtime_fingerprint_evidence"] == {
        "status": "not_observed", "confidence": "unknown", "sha256": None, "declared_identity": None,
    }
    assert gap["optimization_plan"]["status"] == "blocked_pending_capability_evidence"
    assert [step["action"] for step in gap["optimization_plan"]["steps"]] == [
        "verify_capability_evidence", "measure_available_resources", "rebuild_recipe_discovery_plan",
        "measure_repeated_baseline", "benchmark_supported_single_parameter_changes",
    ]
    assert gap["optimization_plan"]["execution_authorized"] is False
    assert gap["optimization_plan"]["qualification_claimed"] is False
    assert result["installation_authorized"] is False


def test_unknown_capability_and_confirmed_unsupported_statuses_are_distinct():
    candidate = {"id": "gpu", "backend_id": "llama_cpp:rev:cuda", "qualification_status": "candidate"}
    unknown = plan_discovery_alternatives({"baseline": None, "rejected_candidates": [{
        "candidate_id": "gpu", "reasons": ["candidate_not_qualified", "missing_capability:cuda"],
    }]}, [candidate])
    unsupported = plan_discovery_alternatives({"baseline": None, "rejected_candidates": [{
        "candidate_id": "gpu", "reasons": ["candidate_not_qualified", "unsupported_capability:cuda"],
    }]}, [candidate])

    assert unknown["status"] == "capability_evidence_required"
    assert unknown["capability_evidence_gaps"][0]["confidence"] == "unknown"
    assert unsupported["status"] == "no_suitable_alternative"
    assert unsupported["capability_evidence_gaps"] == []
    assert unsupported["excluded"] == [{
        "candidate_id": "gpu", "reasons": ["unsupported_capability:cuda"],
    }]


def test_unreported_runtime_platform_is_actionable_but_mismatch_stays_unsupported():
    candidate = {
        "id": "cpu", "backend_id": "llama_cpp:rev:cpu", "qualification_status": "candidate",
        "runtime_distribution_manifest": {"platform": "windows-amd64"},
    }
    unknown = plan_discovery_alternatives({"baseline": None, "rejected_candidates": [{
        "candidate_id": "cpu", "reasons": [
            "candidate_not_qualified", "runtime_distribution_platform_unreported",
        ],
    }]}, [candidate])
    unsupported = plan_discovery_alternatives({"baseline": None, "rejected_candidates": [{
        "candidate_id": "cpu", "reasons": [
            "candidate_not_qualified", "runtime_distribution_platform_mismatch",
        ],
    }]}, [candidate])

    gap = unknown["capability_evidence_gaps"][0]
    assert gap["missing_runtime_evidence"] == ["runtime_distribution_platform_unreported"]
    assert "verify_runtime_platform" in gap["next_actions"]
    assert any(step["action"] == "verify_runtime_platform" for step in gap["optimization_plan"]["steps"])
    assert unsupported["capability_evidence_gaps"] == []
    assert unsupported["excluded"][0]["reasons"] == ["runtime_distribution_platform_mismatch"]
    assert unsupported["next_actions"] == [
        "inspect_local_runtime_and_model_inventory",
        "compare_compatible_formats_of_approved_models",
        "check_official_backend_support_for_role_and_device",
        "estimate_peak_memory_and_rebuild_discovery_plan",
    ]
    assert unsupported["execution_authorized"] is False
    assert unknown["next_actions"] == []


def test_unreported_memory_is_actionable_but_below_minimum_stays_unsupported():
    candidate = {
        "id": "gpu", "backend_id": "llama_cpp:rev:cuda", "qualification_status": "candidate",
        "min_resources": {"vram_gib": 8},
    }
    unknown = plan_discovery_alternatives({"baseline": None, "rejected_candidates": [{
        "candidate_id": "gpu", "reasons": ["candidate_not_qualified", "resource_unreported:vram_gib"],
    }]}, [candidate])
    unsupported = plan_discovery_alternatives({"baseline": None, "rejected_candidates": [{
        "candidate_id": "gpu", "reasons": ["candidate_not_qualified", "resource_below_minimum:vram_gib"],
    }]}, [candidate])

    assert unknown["status"] == "capability_evidence_required"
    gap = unknown["capability_evidence_gaps"][0]
    assert gap["missing_capabilities"] == []
    assert gap["missing_resources"] == ["vram_gib"]
    assert gap["runtime_fingerprint_evidence"]["confidence"] == "unknown"
    assert gap["optimization_plan"]["steps"][0] == {
        "action": "verify_capability_evidence", "status": "required", "items": [],
    }
    assert gap["optimization_plan"]["steps"][1] == {
        "action": "measure_available_resources", "status": "required", "items": ["vram_gib"],
    }
    assert gap["optimization_plan"]["qualification_claimed"] is False
    assert unsupported["status"] == "no_suitable_alternative"
    assert unsupported["capability_evidence_gaps"] == []


@pytest.mark.parametrize("status", ["rejected", "retired", "blocked", None])
def test_explicit_noncandidate_status_is_not_proposed_as_alternative(status):
    from local_ai_hub.recipe_discovery import build_recipe_discovery_plan

    base = {"model_id": "fixture-model", "backend_id": "llama_cpp:rev:cpu",
            "roles": ["embedding"], "requires": ["cpu"], "recipe": {}}
    eligible = {**base, "id": "candidate", "qualification_status": "candidate"}
    ineligible = {**base, "id": "other", "qualification_status": status}
    plan = build_recipe_discovery_plan(
        hardware={"capabilities": {"cpu": True}}, candidates=[eligible, ineligible],
        role="embedding",
    )
    result = plan_discovery_alternatives(plan, [eligible, ineligible])
    assert [row["candidate_id"] for row in result["alternatives"]] == ["candidate"]
    assert result["excluded"] == [
        {"candidate_id": "other", "reasons": ["qualification_status_not_candidate"]}
    ]
    assert result["execution_authorized"] is False
    assert result["installation_authorized"] is False


def test_backend_accelerator_is_required_even_when_requires_is_omitted():
    from local_ai_hub.recipe_discovery import build_recipe_discovery_plan

    candidate = {"id": "cuda", "model_id": "fixture-model",
                 "backend_id": "llama_cpp:b13584:cuda",
                 "qualification_status": "candidate", "roles": ["embedding"],
                 "requires": [], "recipe": {"gpu_layers": 99}}
    plan = build_recipe_discovery_plan(
        hardware={"capabilities": {"cuda": None}}, candidates=[candidate], role="embedding",
    )
    assert plan["baseline"] is None
    assert plan["rejected_candidates"][0]["reasons"] == [
        "candidate_not_qualified", "missing_capability:cuda",
    ]
    result = plan_discovery_alternatives(plan, [candidate])
    assert result["alternatives"] == []
    assert result["excluded"] == [{"candidate_id": "cuda", "reasons": ["missing_capability:cuda"]}]


def test_cpu_backend_rejects_positive_gpu_layer_recipe():
    from local_ai_hub.recipe_discovery import build_recipe_discovery_plan

    candidate = {"id": "cpu-gpu-layers", "model_id": "fixture-model",
                 "backend_id": "llama_cpp:b13584:cpu",
                 "qualification_status": "candidate", "roles": ["embedding"],
                 "requires": [], "recipe": {"gpu_layers": 99}}
    plan = build_recipe_discovery_plan(
        hardware={"capabilities": {"cpu": True}}, candidates=[candidate], role="embedding",
    )
    assert plan["baseline"] is None
    assert plan["rejected_candidates"][0]["reasons"] == [
        "candidate_not_qualified", "recipe_hardware_mismatch:gpu_layers_cpu_backend",
    ]


def test_real_catalog_can_propose_cpu_qualification():
    from local_ai_hub.recipe_discovery import build_recipe_discovery_plan

    candidates = selected_stock_recipe_candidates("embedding")
    plan = build_recipe_discovery_plan(hardware={"capabilities": {"cuda": False}, "static_capabilities": {"os": "windows", "architecture": "amd64"}},
                                       candidates=candidates, role="embedding")
    result = plan_discovery_alternatives(plan, candidates)
    assert result["status"] == "qualification_required"
    assert [row["candidate_id"] for row in result["alternatives"]] == ["nomic-notebook-cpu-batch8-t4"]


def test_unknown_capability_candidate_receives_resource_estimate(monkeypatch):
    from local_ai_hub import recipe_discovery_alternatives as module

    candidate = {
        "id": "gpu", "model_id": "model", "backend_id": "llama_cpp:rev:cuda",
        "qualification_status": "candidate", "recipe": {"gpu_layers": 99},
        "artifact_provenance": [{"size_bytes": 100}],
    }
    plan = {"baseline": None, "rejected_candidates": [
        {"candidate_id": "gpu", "reasons": ["candidate_not_qualified", "missing_capability:cuda"]},
    ]}
    monkeypatch.setattr(module, "_estimate_local_gpu", lambda *args: {
        "status": "gguf_full_offload_scenario", "estimated_vram_bytes": 200,
        "identity_verified": False, "placement_verified": False,
    })
    unknown = plan_discovery_alternatives(plan, [candidate])["capability_evidence_gaps"][0]
    assert unknown["resource_estimate"] == {
        "artifact_bytes": 100, "ram_bytes": None, "vram_bytes": None, "status": "artifact_size_only",
    }
    gap = plan_discovery_alternatives(
        plan, [candidate], local_model_paths={"gpu": "local.gguf"},
    )["capability_evidence_gaps"][0]
    assert gap["resource_estimate"]["vram_bytes"] == 200
    assert gap["resource_estimate"]["ram_bytes"] is None
    assert gap["resource_estimate"]["local_gpu_metadata"]["placement_verified"] is False
    assert gap["runnable"] is False


def test_gpu_header_scenario_is_unverified_and_rejects_partial_or_extra_artifacts(tmp_path, monkeypatch):
    import time
    from local_ai_hub import backend_execution_identity
    from local_ai_hub.recipe_discovery_alternatives import _estimate_local_gpu

    model = tmp_path / "model.gguf"
    model.write_bytes(b"fixture")
    candidate = {
        "backend_id": "llama_cpp:rev:cuda",
        "recipe": {"model_filename": model.name, "model_sha256": "a" * 64,
                   "context_length": 512, "parallel": 1, "gpu_layers": 99},
        "artifact_provenance": [{"kind": "model", "filename": model.name,
                                 "sha256": "a" * 64, "size_bytes": 7}],
    }
    calls = []

    def inspect(path, context, *, slots, deadline):
        calls.append((path, context, slots))
        return {"required_memory_bytes": 2000, "kv_cache_bytes": 500}

    monkeypatch.setattr(backend_execution_identity, "inspect_gguf_cpu_memory", inspect)
    deadline = time.monotonic() + 2
    result = _estimate_local_gpu(candidate, str(model), tmp_path, deadline)
    assert result["estimated_vram_bytes"] == 2000
    assert result["identity_verified"] is False
    assert result["placement_verified"] is False
    assert "host_staging_memory_unknown" in result["assumptions"]
    assert calls == [(model, 512, 1)]
    for changed in (
        {**candidate, "recipe": {**candidate["recipe"], "gpu_layers": 12}},
        {**candidate, "recipe": {**candidate["recipe"], "mmproj_filename": "projector.gguf"}},
        {**candidate, "artifact_provenance": candidate["artifact_provenance"] * 2},
        {**candidate, "backend_id": "llama_cpp:rev:openvino"},
    ):
        assert _estimate_local_gpu(changed, str(model), tmp_path, deadline)["status"] == "unavailable"
    assert len(calls) == 1


def test_gpu_scenario_is_exposed_as_advisory_in_alternatives(monkeypatch):
    from local_ai_hub import recipe_discovery_alternatives as module

    candidate = {"id": "gpu", "model_id": "model", "backend_id": "llama_cpp:rev:cuda",
                 "artifact_provenance": [{"size_bytes": 100}], "recipe": {"gpu_layers": 99}}
    monkeypatch.setattr(module, "_estimate_local_gpu", lambda *args: {
        "status": "gguf_full_offload_scenario", "estimated_vram_bytes": 200,
        "identity_verified": False, "placement_verified": False,
    })
    result = plan_discovery_alternatives({"baseline": None}, [candidate], local_model_paths={"gpu": "local.gguf"})
    estimate = result["alternatives"][0]["resource_estimate"]
    assert estimate["vram_bytes"] == 200 and estimate["ram_bytes"] is None
    assert estimate["status"] == "gguf_full_offload_scenario_advisory"
    assert estimate["local_gpu_metadata"]["placement_verified"] is False


def test_local_cpu_metadata_estimate_updates_ram_and_ranking(monkeypatch):
    from local_ai_hub import recipe_discovery_alternatives as alternatives_module

    candidates = [
        {"id": "preferred", "model_id": "existing", "backend_id": "llama_cpp:rev:cpu",
         "artifact_provenance": [{"size_bytes": 1}], "recipe": {}},
        {"id": "larger-ram", "model_id": "other", "backend_id": "llama_cpp:rev:cpu",
         "artifact_provenance": [{"size_bytes": 10}], "recipe": {}},
        {"id": "smaller-ram", "model_id": "third", "backend_id": "llama_cpp:rev:cpu",
         "artifact_provenance": [{"size_bytes": 20}], "recipe": {}},
        {"id": "fallback-small-artifact", "model_id": "fourth", "backend_id": "llama_cpp:rev:cpu",
         "artifact_provenance": [{"size_bytes": 2}], "recipe": {}},
    ]
    estimates = {
        "preferred": {"status": "gguf_header_estimate", "identity_verified": False,
                       "estimate": {"required_memory_bytes": 900}},
        "larger-ram": {"status": "gguf_header_estimate", "identity_verified": False,
                       "estimate": {"required_memory_bytes": 800}},
        "smaller-ram": {"status": "gguf_header_estimate", "identity_verified": False,
                        "estimate": {"required_memory_bytes": 300}},
        "fallback-small-artifact": {"status": "unavailable", "identity_verified": False},
    }
    inspected = []

    def estimate(candidate, path, model_root, deadline):
        inspected.append((candidate["id"], path, model_root))
        return estimates[candidate["id"]]

    monkeypatch.setattr(alternatives_module, "_estimate_local_cpu", estimate)
    result = plan_discovery_alternatives(
        {"baseline": None}, candidates, preferred_model_ids=("existing",),
        local_model_paths={candidate["id"]: f"/models/{candidate['id']}.gguf" for candidate in candidates},
    )

    assert [row["candidate_id"] for row in result["alternatives"]] == [
        "preferred", "smaller-ram", "larger-ram", "fallback-small-artifact",
    ]
    preferred = result["alternatives"][0]["resource_estimate"]
    assert preferred["artifact_bytes"] == 1
    assert preferred["ram_bytes"] == 900
    assert preferred["status"] == "gguf_header_estimate_advisory"
    assert preferred["local_cpu_metadata"]["identity_verified"] is False
    assert result["alternatives"][-1]["resource_estimate"] == {
        "artifact_bytes": 2, "ram_bytes": None, "vram_bytes": None,
        "status": "artifact_size_only",
        "local_cpu_metadata": {"status": "unavailable", "identity_verified": False},
    }
    assert len(inspected) == len(candidates)


def test_local_header_estimate_requires_canonical_matching_cpu_artifact(tmp_path, monkeypatch):
    import time
    from local_ai_hub import backend_execution_identity
    from local_ai_hub.recipe_discovery_alternatives import _estimate_local_cpu

    model = tmp_path / "model.gguf"
    model.write_bytes(b"fixture")
    candidate = {"backend_id": "llama_cpp:rev:cpu",
                 "recipe": {"model_filename": model.name, "model_sha256": "a" * 64,
                            "context_length": 512, "parallel": 2},
                 "artifact_provenance": [{"kind": "model", "filename": model.name,
                                          "sha256": "a" * 64, "size_bytes": 7}]}
    calls = []

    def inspect(path, context, *, slots, deadline):
        calls.append((path, context, slots))
        return {"required_memory_bytes": 1234}

    monkeypatch.setattr(backend_execution_identity, "inspect_gguf_cpu_memory", inspect)
    deadline = time.monotonic() + 2
    result = _estimate_local_cpu(candidate, str(model), tmp_path, deadline)
    assert result == {"status": "gguf_header_estimate", "identity_verified": False,
                      "estimate": {"required_memory_bytes": 1234}}
    assert calls == [(model, 512, 2)]
    assert _estimate_local_cpu(candidate, str(model), tmp_path / "other", deadline)["status"] == "unavailable"
    assert _estimate_local_cpu({**candidate, "backend_id": "llama_cpp:rev:cuda"},
                               str(model), tmp_path, deadline)["status"] == "unavailable"
    model.write_bytes(b"changed size")
    assert _estimate_local_cpu(candidate, str(model), tmp_path, deadline)["status"] == "unavailable"


def test_basalt_and_magnitude_return_backend_bound_evidence_gaps_without_authorizing_work():
    candidates = [
        {"id": "basalt-fast", "model_id": "basalt:minicpm5-15b-nvfp4-dspark-pr3129",
         "backend_id": "basalt:windows-x64-v0.11", "qualification_status": "candidate"},
        {"id": "basalt-main", "model_id": "basalt:qwen4-35b-a3b-stq3",
         "backend_id": "basalt:windows-x64-v0.11", "qualification_status": "candidate"},
        {"id": "magnitude-max", "backend_id": "magnitude:cuda", "qualification_status": "candidate"},
        {"id": "vulkan-route", "backend_id": "llama_cpp:rev:vulkan", "qualification_status": "candidate"},
    ]
    result = plan_discovery_alternatives(
        {"baseline": None, "rejected_candidates": [
            {"candidate_id": candidate["id"], "reasons": ["candidate_not_qualified"]}
            for candidate in candidates
        ]},
        candidates,
    )

    assert result["status"] == "backend_evidence_required"
    assert result["alternatives"] == []
    gaps = {row["candidate_id"]: row for row in result["backend_evidence_gaps"]}
    assert set(gaps) == {"basalt-fast", "basalt-main", "magnitude-max"}
    assert gaps["basalt-fast"]["observed_controls"] == []
    assert gaps["basalt-fast"]["runtime_evidence"] == "candidate-bound Basalt distribution manifest not found"
    assert {row["name"] for row in gaps["basalt-main"]["observed_controls"]} == {
        "context_tokens", "kv", "spec", "resident_budget_gib", "ram_cap_bytes", "vram_cap_bytes",
    }
    assert {row["name"] for row in gaps["magnitude-max"]["observed_controls"]} == {"context_tokens"}
    for gap in gaps.values():
        assert gap["supported_runtime_parameters"] == []
        assert gap["command_templates"] == []
        assert gap["missing_evidence"]
        assert all(step["execution_authorized"] is False for step in gap["advisory_schedule"])
        assert gap["execution_authorized"] is False
        assert gap["installation_authorized"] is False
        assert gap["activation_authorized"] is False
    assert result["excluded"] == [
        {"candidate_id": "basalt-fast", "reasons": ["backend_not_supported_for_discovery"]},
        {"candidate_id": "basalt-main", "reasons": ["backend_not_supported_for_discovery"]},
        {"candidate_id": "magnitude-max", "reasons": ["backend_not_supported_for_discovery"]},
        {"candidate_id": "vulkan-route", "reasons": ["backend_not_supported_for_discovery"]},
    ]
    assert result["execution_authorized"] is False
    assert result["installation_authorized"] is False
    assert result["activation_authorized"] is False


def test_capability_matrix_distinguishes_source_candidates_theory_and_unknowns():
    result = plan_discovery_alternatives({"baseline": None}, [])
    matrix = result["capability_recipe_matrix"]
    routes = {(row["backend"], row["status"]): row for row in matrix["backend_routes"]}

    assert matrix["schema"] == "hub.capability-recipe-matrix.v1"
    assert {"windows-x86_64", "linux-x86_64", "linux-arm64", "macos-arm64"} <= set(matrix["axes"]["os_architecture"])
    assert {"avx2", "avx512", "amx", "arm64-neon"} <= set(matrix["axes"]["cpu_isa"])
    assert routes[("cuda", "source_candidate")]["selector"].startswith("Windows x86_64 NVIDIA Blackwell")
    assert routes[("rocm-hip", "theoretical")]["qualification"].startswith("no Hub stock manifest")
    assert routes[("metal", "theoretical")]
    assert routes[("sycl", "theoretical")]
    assert routes[("openvino-npu", "theoretical")]
    assert routes[("unknown", "untested")]
    assert routes[("vulkan", "unsupported")]
    assert matrix["axes"]["memory_policy"]["shared_is_dedicated_vram"] is False
    assert matrix["axes"]["memory_policy"]["multi_device_memory_is_pooled"] is False
    assert matrix["automatic_promotion"] is False
    assert matrix["vision_role_contract"]["eligibility_basis"] == "exact_model_projector_runtime_memory_and_qualification"
    assert "minimum_profile" not in matrix["vision_role_contract"]
    assert matrix["vision_role_contract"]["dispatch_eligible"] is False
    vendor_routes = {row["role"]: row for row in matrix["vendor_candidate_routes"]}
    assert vendor_routes["embedding"]["candidate_backends"] == [
        "rocm-hip", "metal", "openvino-npu", "qualcomm-geniex-gguf",
    ]
    assert vendor_routes["embedding"]["index_reuse_on_route_change"] is False
    assert "native_device_placement_receipt" in vendor_routes["preprocessing"]["requirements"]
    assert vendor_routes["preprocessing"]["dflash2"] == "only_exact_validated_backend"
    targets = {row["role"]: row for row in matrix["role_targets"]}
    assert targets["fast"]["model"] == "MiniCPM5 15B-A2.5B NVFP4+DSpark"
    assert targets["fast"]["distribution"] == "Basalt"
    assert targets["main"]["model"] == "Qwen4 35B STQ3"
    assert targets["max"]["distribution"] == "Magnitude"
    assert targets["max"]["availability"] == "configured_route_required"
    assert matrix["model_role_contract"]["max"]["eligibility_basis"] == "exact_configured_route_and_current_resource_admission"
    assert "eligible_hardware_profiles" not in matrix["model_role_contract"]["max"]
    assert matrix["model_role_contract"]["max"]["admission"] == [
        "exact_configured_magnitude_route", "current_resource_admission",
        "measured_quality_latency_throughput_receipt",
    ]
    assert matrix["candidate_selection_policy"]["preferred_distributions"] == ["Basalt", "Magnitude"]
    assert "resource_admission" in matrix["candidate_selection_policy"]["preference_applies_only_after"]
    assert matrix["candidate_selection_policy"]["automatic_promotion"] is False
    assert targets["fast"]["availability"] == "unavailable_until_registered_recipe"
    assert targets["main"]["availability"] == "unavailable_until_registered_recipe"
    assert "unavailable provider means Max unavailable" in targets["max"]["notes"]
    assert "exact architecture, topology, compute and VRAM qualification" in targets["embedding"]["notes"]

    matrix["automatic_promotion"] = True
    assert capability_recipe_matrix()["automatic_promotion"] is False


@pytest.mark.parametrize("role,provider,tier", [
    ("fast_code", "basalt", "fast"),
    ("primary", "basalt", "main"),
    ("max", "magnitude", "max"),
])
def test_stock_catalog_missing_role_recipes_retain_exact_backend_guidance(tmp_path, role, provider, tier):
    import json
    from local_ai_hub.http_routes_post import build_recipe_discovery_response
    from local_ai_hub.model_tiers import selected_role_candidate_reference
    from tools.recipe_discovery import _read_input

    assert selected_stock_recipe_candidates(role) == []
    request = {"candidate_catalog": "selected_stock_models", "role": role,
               "hardware": {"capabilities": {"cuda": None}, "available_resources": {}}}
    source = tmp_path / "request.json"
    source.write_text(json.dumps(request), encoding="utf-8")
    config = {"server": {"state_dir": str(tmp_path / "state")}}
    cli = _read_input(str(source))
    api = build_recipe_discovery_response(request, config=config)
    expected = selected_role_candidate_reference(role)
    for result in (cli, api):
        assert result["selected_role_candidate_reference"] == expected
        assert result["baseline"] is None
        assert result["catalog_sources"]["profiles"] == []
        assert result["benchmark"]["schedule"] == []
        assert result["experiments"] == []
        guidance = result["discovery_next_steps"]
        assert guidance["status"] == "backend_evidence_required"
        assert guidance["alternatives"] == []
        assert len(guidance["backend_evidence_gaps"]) == 1
        gap = guidance["backend_evidence_gaps"][0]
        assert gap["candidate_id"] == f"selected-role:{tier}"
        assert gap["backend_id"] == f"{provider}:unverified"
        assert gap["model_id"] == expected["model_id"]
        assert gap["model_revision"] == expected["revision"]
        assert gap["artifact_kind"] == expected["artifact_kind"]
        assert gap["artifact_sha256"] == expected["artifact_sha256"]
        assert gap["supported_runtime_parameters"] == []
        assert gap["command_templates"] == []
        assert gap["missing_evidence"]
        assert all(gap[key] is False and guidance[key] is False for key in
                   ("execution_authorized", "installation_authorized", "activation_authorized"))
    assert cli["discovery_next_steps"] == api["discovery_next_steps"]


def test_selected_role_existing_exact_declaration_is_not_duplicated():
    from local_ai_hub.model_tiers import selected_role_candidate_reference

    reference = selected_role_candidate_reference("fast_code")
    candidate = {"id": "existing-fast", "model_id": reference["model_id"],
                 "revision": reference["revision"], "artifact_sha256": reference["artifact_sha256"],
                 "artifact_kind": reference["artifact_kind"], "backend_id": "basalt:unverified",
                 "qualification_status": "candidate", "role": "fast_code"}
    plan = {"baseline": None, "selected_role_candidate_reference": reference,
            "rejected_candidates": [{"candidate_id": "existing-fast", "reasons": ["candidate_not_qualified"]}]}
    result = plan_discovery_alternatives(plan, [candidate])
    assert [row["candidate_id"] for row in result["backend_evidence_gaps"]] == ["existing-fast"]
    assert len(plan["rejected_candidates"]) == 1
    assert candidate["id"] == "existing-fast"
    assert result["execution_authorized"] is False
