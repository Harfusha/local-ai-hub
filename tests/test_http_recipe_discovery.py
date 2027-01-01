from __future__ import annotations

import pytest

from local_ai_hub.http_routes_post import build_recipe_discovery_response


def test_http_passes_central_model_configuration(monkeypatch, tmp_path):
    import local_ai_hub.recipe_discovery_alternatives as alternatives

    seen = []
    original = alternatives.plan_discovery_alternatives

    def capture(*args, **kwargs):
        seen.append(kwargs["model_config"])
        return original(*args, **kwargs)

    monkeypatch.setattr(alternatives, "plan_discovery_alternatives", capture)
    config = {"recipe_discovery": {"models_root": str(tmp_path)}}
    build_recipe_discovery_response({"candidate_catalog": "selected_stock_models", "role": "embedding",
                                     "hardware": {"capabilities": []}}, config=config)
    assert seen == [config]


def test_selected_model_catalog_stays_candidate_only_until_qualified():
    result = build_recipe_discovery_response({
        "candidate_catalog": "selected_stock_models",
        "hardware": {"capabilities": [], "available_resources": {"ram_gib": 16}},
        "role": "embedding",
    })

    assert result["schema"] == "hub-recipe-discovery-plan/1"
    assert result["compatible_candidates"] or result["rejected_candidates"]
    assert result["baseline"] is None or result["baseline"]["safe_fallback_eligible"] is False
    assert all("candidate_not_qualified" in row["reasons"] for row in result["rejected_candidates"])
    assert result["execution"]["performed"] is False
    assert result["hardware_evidence"] == {
        "source": "caller_supplied", "verified_physical_device": False,
        "snapshot": {"capabilities": [], "available_resources": {"ram_gib": 16}},
    }


def test_http_unmatched_stock_path_returns_actionable_candidate_evidence(monkeypatch):
    import local_ai_hub.http_routes_post as routes
    import local_ai_hub.selected_pack_installer as installer

    candidate = {
        "id": "cuda_candidate", "model_id": "approved/model",
        "backend_id": "llama_cpp:rev:cuda", "roles": ["embedding"],
        "qualification_status": "candidate", "requires": ["cuda"], "recipe": {"threads": 4},
        "runtime_identity": {"id": "llama.cpp", "version": "rev"},
        "artifact_set_sha256": "a" * 64, "runtime_distribution_manifest": {},
        "artifact_provenance": [], "runtime_supported_parameters": ["threads"],
        "experiment_options": [{
            "id": "threads-half", "parameters": {"threads": 2}, "expected_gain": 0,
            "expected_benefit": "Compare against repeated baseline.",
            "risks": ["throughput_may_decrease"], "requires_approval": True,
        }, {
            "id": "unsupported", "parameters": {"gpu_layers": 8}, "requires_approval": True,
        }, {
            "id": "unapproved", "parameters": {"threads": 1}, "requires_approval": False,
        }],
    }
    hardware = {
        "capabilities": {"cuda": True, "avx2": True, "igpu": True, "npu": True, "openvino": True},
        "available_resources": {"ram_mib": 8192, "vram_mib": 2048, "disk_free_bytes": 64 * 1024**3},
        "static_inventory": {
            "os": "windows", "platform": "windows-x64", "architecture": "x86_64",
            "cpu": {"logical_threads": 8, "isa_flags": ["avx2"]},
            "accelerators": {
                "gpus": [{"inventory_index": 0, "kind": "igpu", "vendor": "intel",
                          "backend": "openvino", "architecture": "xe", "compute_capability": None,
                          "integrated": True, "shared_memory": True, "reported_memory_mib": 2048,
                          "memory_kind": "shared", "runtime_available": True,
                          "supported_operations": ["embedding"], "supported_precisions": ["fp16"],
                          "runtime_binding_verified": False}],
                "npus": [{"inventory_index": 0, "kind": "npu", "vendor": "intel",
                          "backend": "openvino", "architecture": "npu", "compute_capability": None,
                          "integrated": None, "shared_memory": True, "reported_memory_mib": None,
                          "memory_kind": "shared", "runtime_available": True,
                          "supported_operations": None, "supported_precisions": None,
                          "runtime_binding_verified": False}],
            },
        },
    }
    unknown_candidate = {
        **candidate, "id": "unknown_gpu_candidate", "requires": ["mystery_device"],
        "min_resources": {"npu_memory_mib": 1024},
    }
    monkeypatch.setattr(installer, "selected_stock_recipe_candidates", lambda role: [candidate, unknown_candidate])
    monkeypatch.setattr(routes, "_persisted_recipe_experiment_ids", lambda _config=None: ([], True))

    result = build_recipe_discovery_response({
        "candidate_catalog": "selected_stock_models", "hardware": hardware, "role": "embedding",
    }, config=object())

    alternative = result["discovery_next_steps"]["alternatives"][0]
    assert result["hardware_evidence"]["snapshot"] == hardware
    assert alternative["runtime_fingerprint_evidence"] == {
        "status": "not_observed", "confidence": "unknown", "sha256": None,
        "declared_identity": {"id": "llama.cpp", "version": "rev"},
    }
    assert alternative["next_actions"] == [
        "verify_runtime_and_device_capabilities", "estimate_peak_memory",
        "obtain_artifact_and_execution_approval", "measure_repeated_baseline",
    ]
    assert result["execution"]["performed"] is False
    assert result["discovery_next_steps"]["execution_authorized"] is False
    gap = result["discovery_next_steps"]["capability_evidence_gaps"][0]
    assert gap["candidate_declaration"]["evidence"] == "candidate_declared_unverified"
    assert gap["missing_capabilities"] == ["mystery_device"]
    assert gap["missing_resources"] == ["npu_memory_mib"]
    assert gap["hardware_evidence"]["snapshot_reference"] == "hardware_evidence.snapshot"
    assert gap["runtime_fingerprint_evidence"] == {
        "status": "not_observed", "confidence": "unknown", "sha256": None,
        "declared_identity": {"id": "llama.cpp", "version": "rev"},
    }
    assert gap["optimization_plan"]["steps"][-1] == {
        "action": "benchmark_supported_single_parameter_changes", "status": "after_baseline",
        "compare_same_workload_seed_and_context": True,
    }
    assert gap["optimization_plan"]["qualification_claimed"] is False
    assert gap["optimization_plan"]["supported_parameters"] == ["threads"]
    assert gap["optimization_plan"]["parameter_evidence"] == "candidate_declared_unverified"
    assert gap["optimization_plan"]["proposed_experiments"] == [{
        "id": "threads-half", "parameters": {"threads": 2}, "expected_gain": 0,
        "expected_benefit": "Compare against repeated baseline.",
        "risks": ["throughput_may_decrease"], "requires_approval": True,
        "evidence": "candidate_declared_unverified",
    }]
    verification = gap["optimization_plan"]["verification"]
    assert verification["source"] == "hub_recipe_discovery_benchmark_contract"
    assert verification["required_metrics"] == ["quality_score", "duration_ms"]
    assert verification["acceptance"] == [
        "quality_floor_met", "completed_without_truncation", "no_hidden_fallback", "stable_repeated_runs",
    ]
    assert verification["measurement_method"]["reject_truncated_and_fallback_runs"] is True


def test_selected_model_catalog_rejects_ambiguous_caller_candidates():
    with pytest.raises(ValueError, match="cannot be combined"):
        build_recipe_discovery_response({
            "candidate_catalog": "selected_stock_models",
            "candidates": [],
            "hardware": {"capabilities": []},
            "role": "embedding",
        })


def test_http_planner_detects_local_hardware_when_not_supplied(monkeypatch):
    from local_ai_hub import recipe_discovery_hardware

    snapshot = {
        "capabilities": {"cpu": True},
        "available_resources": {"ram_mib": 4096},
        "static_inventory": {"cpu": {"name": "fixture"}},
        "sample_provenance": {"static_inventory": {"source": "fixture"}},
        "unknowns": ["cpu.isa: unknown"],
    }
    monkeypatch.setattr(
        recipe_discovery_hardware, "detect_recipe_discovery_hardware", lambda: snapshot
    )

    result = build_recipe_discovery_response({"candidates": [], "role": "embedding"})

    assert result["hardware_evidence"] == {
        "source": "local_detection", "verified_physical_device": False, "snapshot": snapshot
    }
    assert result["hardware"]["static_capabilities"] == ["cpu"]
    assert result["execution"]["performed"] is False


def test_http_forwards_attempt_ids_only_as_unverified_suppression_hints(monkeypatch):
    import local_ai_hub.http_routes_post as routes
    monkeypatch.setattr(routes, "_persisted_recipe_experiment_ids", lambda: ([], True))
    request = {
        "hardware": {"capabilities": {}, "available_resources": {"ram_gib": 16}},
        "candidates": [{
            "id": "recipe-cpu", "model_id": "approved/model", "backend_id": "cpu-runtime",
            "roles": ["embedding"], "qualification_status": "qualified",
            "requires": [], "recipe": {"threads": 4},
            "experiment_options": [{
                "id": "threads-8", "parameters": {"threads": 8}, "expected_gain": 0.1
            }],
        }],
        "role": "embedding",
    }
    initial = build_recipe_discovery_response(request)
    experiment_id = initial["benchmark"]["schedule"][0]["experiment_id"]

    result = build_recipe_discovery_response({**request, "attempted_experiment_ids": [experiment_id]})

    assert result["attempt_history"] == {
        "source": "caller_supplied", "verified_receipts": False, "persistent": False,
        "store_read_succeeded": True, "stored_id_count": 0,
    }
    assert result["benchmark"]["schedule"][0]["status"] == "attempted_unqualified"


def test_catalog_discovery_exposes_complete_pinned_sources_without_new_authority(monkeypatch):
    import hashlib
    import json

    from local_ai_hub import selected_pack_installer as install
    from local_ai_hub import selected_stock_packs as stock
    import local_ai_hub.http_routes_post as routes

    monkeypatch.setattr(routes, "_persisted_recipe_experiment_ids", lambda: ([], True))
    hardware = {"capabilities": {"cuda": True}, "available_resources": {"ram_gib": 16, "vram_gib": 16}}
    suite = {"max_experiments": 2, "suite_id": "source-fixture-v1", "data_sha256": "c" * 64,
             "seed": 7, "methodology": {"id": "source-fixture"}}

    for role in ("embedding", "preprocessing", "vision"):
        candidates = install.selected_stock_recipe_candidates(role)
        request = {"role": role, "hardware": hardware, "benchmark_suite": suite}
        plan = build_recipe_discovery_response({**request, "candidate_catalog": "selected_stock_models"})
        supplied = build_recipe_discovery_response({**request, "candidates": candidates})
        assert "catalog_sources" not in supplied
        catalog = plan.pop("catalog_sources")
        next_steps = plan.pop("discovery_next_steps")
        assert next_steps["execution_authorized"] is False
        # Informational fields must not change the proposed schedule, its
        # canonical experiment IDs, hardware decisions or qualification.
        assert plan == supplied
        assert plan["baseline"] is None
        assert plan["execution"]["performed"] is False
        assert catalog == {
            "catalog": "selected_stock_models",
            "state": "source_declarations_only",
            "availability_verified": False,
            "activation_authorized": False,
            "external_distribution_allowed": False,
            "profiles": catalog["profiles"],
        }
        assert [row["candidate_id"] for row in catalog["profiles"]] == [row["id"] for row in candidates]
        for candidate, source in zip(candidates, catalog["profiles"], strict=True):
            profile_id = candidate["id"]
            profile = stock._profile(profile_id)
            portable = install.compose_portable_stock_pack(profile_id)
            manifest = json.loads(portable.manifest_bytes)
            assert source == {
                "candidate_id": profile_id,
                "artifact_set_sha256": hashlib.sha256(
                    install._canonical(manifest["artifact_provenance"])
                ).hexdigest(),
                "artifact_provenance": manifest["artifact_provenance"],
                "runtime_identity": candidate["runtime_identity"],
                "runtime_distribution_manifest": stock.RUNTIME_MANIFESTS[
                    profile["runtime"]["accelerator"]
                ].distribution_manifest(),
            }
            assert source["artifact_set_sha256"] == candidate["artifact_set_sha256"]
            assert source["runtime_identity"]["closure_sha256"] == manifest["runtime_closure_sha256"]
            assert all(row["repository"] and len(row["revision"]) == 40
                       for row in source["artifact_provenance"])
            assert all(member["sha256"] and member["size_bytes"] > 0
                       for member in source["artifact_provenance"])


def test_http_tuning_returns_each_candidate_with_shared_budget(tmp_path, monkeypatch):
    from local_ai_hub import http_routes_post as routes, recipe_experiment_scheduler, state_paths
    from tests.test_recipe_autotuning import inputs

    candidate, spec = inputs()
    schedules = [{"candidate_id": name, "schedule": [{"scheduler_input": {
        "candidate": {**candidate, "id": name}, "spec": spec,
    }}]} for name in ("first", "second")]
    monkeypatch.setattr(routes, "build_recipe_discovery_plan", lambda **_kwargs: {
        "schema": "hub-recipe-discovery-plan/1",
        "benchmark": {"max_experiments": 2, "candidate_schedules": schedules},
    })
    monkeypatch.setattr(recipe_experiment_scheduler, "plan_recipe_discovery_experiments", lambda *_a, **_kw: {})
    monkeypatch.setattr(state_paths, "configured_state_dir", lambda *_a, **_kw: tmp_path)
    result = routes.build_recipe_discovery_response({
        "candidates": [], "hardware": {}, "role": "preprocessing",
        "tuning_policy": {"quality_floor": 0.9, "maximum_quality_spread": 0.02,
                          "maximum_duration_ratio": 1.1},
    }, config={})
    assert [row["candidate_id"] for row in result["tuning_by_candidate"]] == ["first", "second"]
    assert result["tuning"] == result["tuning_by_candidate"][0]["tuning"]
