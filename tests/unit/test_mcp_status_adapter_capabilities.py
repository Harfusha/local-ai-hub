"""MCP status must not advertise capabilities hidden by its own schema."""

from local_ai_hub.mcp_server import _effective_mcp_capabilities
from local_ai_hub import mcp_server
from local_ai_hub.features import FeatureSet


def test_backend_capabilities_are_intersected_with_adapter_configuration():
    backend = {
        "search_summaries": {"available": True, "state": "enabled_by_operator"},
        "semantic_analysis": {"available": True, "state": "enabled_by_operator"},
    }
    adapter = {
        "search_summaries": {"available": False, "state": "disabled_by_operator"},
        "semantic_analysis": {"available": True, "state": "enabled_by_operator"},
    }
    result = _effective_mcp_capabilities(backend, adapter)
    assert result["search_summaries"]["available"] is False
    assert result["search_summaries"]["reason"] == "disabled_in_mcp_adapter"
    assert result["semantic_analysis"]["available"] is True
    assert backend["search_summaries"]["available"] is True


def test_backend_unavailability_remains_authoritative():
    backend = {"search_summaries": {"available": False, "reason": "disabled_on_server"}}
    adapter = {"search_summaries": {"available": True}}
    assert _effective_mcp_capabilities(backend, adapter) == backend


def test_status_uses_adapter_capabilities_when_server_config_differs(monkeypatch):
    adapter = FeatureSet({"hardware": {"profile": "high"}, "features": {"search_summaries": False}})
    monkeypatch.setattr(mcp_server, "FEATURES", adapter)
    monkeypatch.setattr(mcp_server.CLIENT, "get", lambda *args, **kwargs: {
        "hub_online": True,
        "capabilities": {"search_summaries": {
            "available": True, "state": "green", "operational_state": "available",
        }},
    })
    result = mcp_server.local_ai_status()
    assert result["capabilities"]["search_summaries"]["available"] is False
    assert result["capabilities"]["search_summaries"]["reason"] == "disabled_in_mcp_adapter"


def test_generated_summary_guidance_defers_to_connected_adapter_schema():
    features = FeatureSet({"hardware": {"profile": "high"}, "features": {"search_summaries": True}})
    assert not features.search_summaries
    assert not any("summarize_results" in line for line in features.specialized_trigger_lines())

    # This minimal manifest is synthetic test input for the adapter guidance
    # projection only; it is not a qualification receipt or installed route.
    from local_ai_hub.model_capability_matrix import (
        ASSIST_OUTPUT_SCHEMAS, ASSIST_PROMPT_CONTRACT_ID, REPOSITORY_SEARCH_PURPOSE,
    )

    features = FeatureSet({
        "hardware": {"profile": "high"}, "features": {"search_summaries": True},
        "_assist_manifest": {"tasks": {"summarize": {"state": "green", "routes": [{
            "purpose": REPOSITORY_SEARCH_PURPOSE,
            "language": "*",
            "output_schema_id": ASSIST_OUTPUT_SCHEMAS["summarize"],
            "prompt_contract_id": ASSIST_PROMPT_CONTRACT_ID,
        }]}}},
    })
    assert features.search_summaries
    line = next(line for line in features.specialized_trigger_lines() if "summarize_results" in line)
    assert "connected MCP schema" in line
