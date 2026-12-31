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


def test_recipe_candidates_mcp_contract_is_read_only_and_registered():
    assert list(operation_actions("local_ai_recipe_candidates")) == ["list", "plan"]
    schema = operation_tool_input_schema("local_ai_recipe_candidates")
    assert schema["properties"]["action"]["enum"] == ["list", "plan"]
    assert schema["properties"]["request"]["type"] == "object"
    assert "root" not in schema["properties"]
    assert "state_dir" not in schema["properties"]
    registered = mcp_server.mcp._tool_manager._tools["local_ai_recipe_candidates"]
    assert registered.parameters["properties"]["action"]["enum"] == ["list", "plan"]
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
    plan = {"schema": "hub-recipe-discovery-plan/1", "execution": {"performed": False}}
    monkeypatch.setattr(mcp_server, "operation_enabled", lambda _features, _tool: True)
    monkeypatch.setattr(mcp_server, "validate_operation_arguments", lambda _tool, _action, _args: None)
    monkeypatch.setattr(mcp_server, "_compact", lambda result, _projection: result)
    monkeypatch.setattr(http_routes_post, "build_recipe_discovery_response", lambda actual: (plan if actual == request else {}))

    result = mcp_tools_recipe_candidates.local_ai_recipe_candidates(action="plan", request=request)

    assert result == {"success": True, **plan}


def test_recipe_candidates_mcp_plan_requires_request_object(monkeypatch):
    monkeypatch.setattr(mcp_server, "operation_enabled", lambda _features, _tool: True)
    monkeypatch.setattr(mcp_server, "validate_operation_arguments", lambda _tool, _action, _args: None)

    result = mcp_tools_recipe_candidates.local_ai_recipe_candidates(action="plan")

    assert result["error"] == "recipe_discovery_request_required"
    assert result["status_code"] == 400

