from __future__ import annotations

from local_ai_hub import mcp_server, mcp_tools_recipe_candidates
from local_ai_hub.operation_contracts import operation_actions, operation_tool_input_schema
from local_ai_hub.recipe_candidate_store import RecipeCandidateStore


def test_recipe_candidates_mcp_tool_lists_persisted_versions_without_execution(monkeypatch, tmp_path):
    versions = [{"candidate_id": "portable-qwen", "version": "a" * 64}]
    monkeypatch.setattr(mcp_server, "operation_enabled", lambda _features, _tool: True)
    monkeypatch.setattr(mcp_server, "validate_operation_arguments", lambda _tool, _action, _args: None)
    monkeypatch.setattr(mcp_server, "CFG", {"server": {"state_dir": str(tmp_path)}})
    monkeypatch.setattr(mcp_server, "_compact", lambda result, _projection: result)
    monkeypatch.setattr(
        RecipeCandidateStore,
        "list_versions",
        lambda self: versions,
    )

    result = mcp_tools_recipe_candidates.local_ai_recipe_candidates()

    assert result == {
        "success": True,
        "candidate_versions": versions,
        "execution": {"performed": False, "activation_performed": False},
    }


def test_recipe_candidates_mcp_records_and_reads_unverified_attempt_without_execution(monkeypatch, tmp_path):
    monkeypatch.setattr(mcp_server, "operation_enabled", lambda _features, _tool: True)
    monkeypatch.setattr(mcp_server, "validate_operation_arguments", lambda _tool, _action, _args: None)
    monkeypatch.setattr(mcp_server, "CFG", {"server": {"state_dir": str(tmp_path)}})
    monkeypatch.setattr(mcp_server, "_compact", lambda result, _projection: result)
    candidate = {
        "id": "new-qwen-recipe",
        "qualification_status": "candidate",
        "role": "preprocessing",
        "model_identity": {"id": "approved/qwen", "revision": "rev-1", "sha256": "a" * 64},
        "runtime_identity": {"id": "llama-cuda", "version": "b13584", "closure_sha256": "b" * 64},
        "capability_predicates": {"requires": ["cuda"]},
        "recipe": {"context": 4096},
    }
    spec = {
        "workload": {"suite_id": "preprocessing-smoke-v1", "data_sha256": "c" * 64},
        "seed": 7,
        "methodology": {"id": "fixed-quality-latency-v1"},
    }

    recorded = mcp_tools_recipe_candidates.local_ai_recipe_candidates(
        action="experiment_record", request={"candidate": candidate, "spec": spec, "outcome": {"note": "run requested"}},
    )
    assert recorded["success"] is True
    assert recorded["experiment"]["status"] == "unverified_attempt"
    assert recorded["execution"] == {"performed": False, "activation_performed": False}
    experiment_id = recorded["experiment"]["experiment_id"]
    loaded = mcp_tools_recipe_candidates.local_ai_recipe_candidates(
        action="experiment_get", request={"experiment_id": experiment_id},
    )
    assert loaded["experiment"]["record_id"] == recorded["experiment"]["record_id"]


def test_recipe_candidates_mcp_contract_is_registered():
    actions = ["list", "plan", "experiment_record", "experiment_get", "experiment_inspect", "experiment_plan"]
    assert list(operation_actions("local_ai_recipe_candidates")) == actions
    schema = operation_tool_input_schema("local_ai_recipe_candidates")
    assert schema["properties"]["action"]["enum"] == actions
    assert schema["properties"]["request"]["type"] == "object"
    assert "root" not in schema["properties"]
    assert "state_dir" not in schema["properties"]
    registered = mcp_server.mcp._tool_manager._tools["local_ai_recipe_candidates"]
    assert registered.parameters["properties"]["action"]["enum"] == actions
    assert registered.parameters["properties"]["request"]["type"] == "object"


def test_recipe_candidates_mcp_tool_rejects_disabled_feature(monkeypatch):
    monkeypatch.setattr(mcp_server, "operation_enabled", lambda _features, _tool: False)

    result = mcp_tools_recipe_candidates.local_ai_recipe_candidates()

    assert result["success"] is False
    assert result["unsupported"] is True
    assert result["terminal"] is True
    assert result["retryable"] is False


def test_recipe_candidates_mcp_plan_uses_existing_non_executing_discovery(monkeypatch):
    from local_ai_hub import http_routes_post

    request = {"role": "embedding", "hardware": {"capabilities": {}, "available_resources": {}}}
    plan = {
        "schema": "hub-recipe-discovery-plan/1",
        "execution": {"performed": False},
        "discovery_next_steps": {
            "status": "capability_evidence_required",
            "capability_evidence_gaps": [{
                "candidate_id": "cuda_candidate", "status": "unknown", "confidence": "unknown",
                "missing_capabilities": ["cuda"], "missing_resources": [], "runnable": False,
                "next_actions": ["verify_capability_evidence", "rebuild_recipe_discovery_plan"],
            }],
            "execution_authorized": False,
        },
    }
    monkeypatch.setattr(mcp_server, "operation_enabled", lambda _features, _tool: True)
    monkeypatch.setattr(mcp_server, "validate_operation_arguments", lambda _tool, _action, _args: None)
    monkeypatch.setattr(mcp_server, "_compact", lambda result, _projection: result)
    monkeypatch.setattr(http_routes_post, "build_recipe_discovery_response",
                        lambda actual, *, config=None: (plan if actual == request else {}))

    result = mcp_tools_recipe_candidates.local_ai_recipe_candidates(action="plan", request=request)

    assert result == {"success": True, **plan}


def test_recipe_candidates_mcp_plan_preserves_unmatched_runtime_guidance(monkeypatch, tmp_path):
    monkeypatch.setattr(mcp_server, "operation_enabled", lambda _features, _tool: True)
    monkeypatch.setattr(mcp_server, "validate_operation_arguments", lambda _tool, _action, _args: None)
    monkeypatch.setattr(mcp_server, "CFG", {"server": {"state_dir": str(tmp_path)}})
    monkeypatch.setattr(mcp_server, "_compact", lambda result, _projection: result)
    request = {
        "role": "fast_code",
        "hardware": {
            "capabilities": {"cpu": True, "avx2": True, "cuda": False},
            "static_capabilities": {"cpu_isa_flags": ["avx2"], "cpu_isa_status": {"avx2": True}},
            "available_resources": {"ram_mib": 8192, "vram_mib": 0},
        },
        "candidates": [{
            "id": "cuda-fast-code", "model_id": "approved/model", "backend_id": "llama_cpp:build:cuda",
            "qualification_status": "qualified", "roles": ["fast_code"], "requires": ["avx2", "cuda"],
            "recipe": {"context_tokens": 4096}, "runtime_identity": {"id": "llama-cuda", "version": "pinned"},
            "runtime_supported_parameters": ["context_tokens", "threads"],
            "experiment_options": [{"id": "lower-context", "parameters": {"context_tokens": 2048}}],
        }],
    }

    result = mcp_tools_recipe_candidates.local_ai_recipe_candidates(action="plan", request=request)

    guidance = result["fallback_guidance"]
    row = guidance["candidates"][0]
    assert result["success"] is True
    assert row["required_capabilities"]["cuda"] == "unsupported"
    assert row["declared_runtime_parameters"] == ["context_tokens", "threads"]
    assert row["runtime_parameter_evidence"] == "candidate_declared_unverified"
    assert row["optimization_options"][0]["parameters"] == {"context_tokens": 2048}
    assert row["runtime_fingerprint"]["status"] == "not_observed"
    assert row["confidence"] == "unknown" and row["runnable"] is False
    assert guidance["execution_authorized"] is False


def test_recipe_candidates_mcp_plan_requires_request_object(monkeypatch):
    monkeypatch.setattr(mcp_server, "operation_enabled", lambda _features, _tool: True)
    monkeypatch.setattr(mcp_server, "validate_operation_arguments", lambda _tool, _action, _args: None)

    result = mcp_tools_recipe_candidates.local_ai_recipe_candidates(action="plan")

    assert result["error"] == "recipe_discovery_request_required"
    assert result["status_code"] == 400


def test_recipe_candidates_mcp_inspection_is_read_only_and_never_trusts_task_receipt(monkeypatch, tmp_path):
    monkeypatch.setattr(mcp_server, "operation_enabled", lambda _features, _tool: True)
    monkeypatch.setattr(mcp_server, "validate_operation_arguments", lambda _tool, _action, _args: None)
    monkeypatch.setattr(mcp_server, "CFG", {"server": {"state_dir": str(tmp_path)}})
    monkeypatch.setattr(mcp_server, "_compact", lambda result, _projection: result)
    candidate = {"id": "candidate", "model_identity": {"id": "model", "revision": "r1", "sha256": "a" * 64}}
    spec = {"workload": {"suite_id": "suite-v1", "data_sha256": "b" * 64}, "seed": 1,
            "methodology": {"id": "method-v1"}}
    request = {"candidate": candidate, "spec": spec, "run": {"complete": True},
               "qualification": {"passed": True, "cleanup_confirmed": True}}

    result = mcp_tools_recipe_candidates.local_ai_recipe_candidates(
        action="experiment_inspect", request=request,
    )

    assert result["success"] is True
    assert result["inspection"]["status"] == "unverified_attempt"
    assert result["inspection"]["trusted_measurements"] == []
    assert result["inspection"]["evidence_origin_authenticated"] is False
    assert "cleanup_receipt_unattested" in result["inspection"]["reasons"]


def test_recipe_experiment_http_inspection_never_publishes_task_evidence():
    from local_ai_hub.http_routes_post import build_recipe_experiment_response

    result = build_recipe_experiment_response({
        "action": "experiment_inspect", "candidate": {}, "spec": {},
        "run": {"complete": True}, "qualification": {"passed": True},
    })

    assert result["success"] is True
    assert result["inspection"]["status"] == "unverified_attempt"
    assert result["inspection"]["trusted_measurements"] == []
    assert result["inspection"]["experiment_id"] is None

