"""MCP status must not advertise capabilities hidden by its own schema."""

import asyncio
from types import SimpleNamespace

import pytest

from local_ai_hub.mcp_server import _effective_mcp_capabilities
from local_ai_hub import mcp_server
from local_ai_hub.features import FeatureSet, project_runtime_capabilities


@pytest.mark.parametrize(("backend", "expected"), [
    (None, "unavailable"),
    (SimpleNamespace(is_enabled=lambda: False), "disabled"),
    (SimpleNamespace(is_enabled=lambda: True, is_loaded=lambda: True), "loaded"),
])
@pytest.mark.parametrize("profile", ["compact", "standard"])
def test_status_tool_accepts_actual_reranker_states(monkeypatch, backend, expected, profile):
    features = FeatureSet({})
    capabilities = project_runtime_capabilities(features.capability_status(), backend)
    monkeypatch.setattr(mcp_server, "FEATURES", features)
    monkeypatch.setattr(mcp_server.CLIENT, "get", lambda *_a, **_kw: {
        "success": True, "hub_online": True, "version": "fixture",
        "capabilities": capabilities,
    })
    monkeypatch.setattr(mcp_server.CLIENT, "post", lambda *_a, **_kw: {"success": True})
    result = asyncio.run(mcp_server.mcp.call_tool("local_ai_status", {"response_profile": profile}))[1]
    assert result["success"] is True, result.get("error")
    # Retired neural rerankers must not be re-advertised by an old backend.
    assert "reranking" not in capabilities
    assert "reranking" not in result["capabilities"]
    assert result["capabilities"]["search_summaries"]["available"] == capabilities["search_summaries"]["available"]


def test_adapter_disable_does_not_replace_server_evaluation_or_advertise_actions(monkeypatch):
    adapter = FeatureSet({"models": {"primary": "fixture-text"}, "hardware": {"profile": "high"},
                          "features": {"bounded_local_work": False}})
    remote = FeatureSet({"models": {"primary": "fixture-text"}, "hardware": {"profile": "high"}}).capability_status()
    remote["bounded_local_work"].update(state="red", evidence_reason="latency_budget_exceeded")
    monkeypatch.setattr(mcp_server, "FEATURES", adapter)
    monkeypatch.setattr(mcp_server.CLIENT, "get", lambda *_a, **_kw: {
        "hub_online": True, "version": "fixture", "capabilities": remote,
    })
    monkeypatch.setattr(mcp_server.CLIENT, "post", lambda *_a, **_kw: {"success": True})
    result = mcp_server.local_ai_status(response_profile="standard")
    cell = result["capabilities"]["bounded_local_work"]
    assert cell["available"] is False and cell["operational_state"] == "feature_disabled"
    assert cell["reason"] == "disabled_in_mcp_adapter"
    assert cell["state"] == "red" and cell["evidence_reason"] == "latency_budget_exceeded"
    assert not cell.get("eligible_actions")
    assert remote["bounded_local_work"]["eligible_actions"] == ["submit", "continue"]


@pytest.mark.parametrize("profile", ["minimal", "standard"])
def test_failed_status_does_not_publish_adapter_defaults_as_live_capabilities(monkeypatch, profile):
    features = FeatureSet({})
    monkeypatch.setattr(mcp_server, "FEATURES", features)
    monkeypatch.setattr(mcp_server.CLIENT, "get", lambda *_a, **_kw: {
        "success": False, "hub_online": False, "status_code": 503,
        "error": "status unavailable", "retryable": True, "terminal": False,
    })
    monkeypatch.setattr(mcp_server.CLIENT, "post", lambda *_a, **_kw: {"success": True})
    result = mcp_server.local_ai_status(response_profile=profile)
    assert result["success"] is False and result["status_code"] == 503
    assert result["retryable"] is True and result["terminal"] is False
    assert not result.get("capabilities")


def test_status_tool_accepts_missing_text_model(monkeypatch):
    features = FeatureSet({"models": {}})
    monkeypatch.setattr(mcp_server, "FEATURES", features)
    monkeypatch.setattr(mcp_server.CLIENT, "get", lambda *_a, **_kw: {
        "hub_online": True, "version": "fixture", "capabilities": features.capability_status(),
    })
    monkeypatch.setattr(mcp_server.CLIENT, "post", lambda *_a, **_kw: {"success": True})
    result = asyncio.run(mcp_server.mcp.call_tool("local_ai_status", {}))[1]
    cell = result["capabilities"]["bounded_assistance"]
    assert cell["available"] is False and cell["operational_state"] == "model_unavailable"
    assert cell["reason"] == "no_configured_local_model"


@pytest.mark.parametrize("profile", ["minimal", "standard"])
def test_invalid_availability_is_not_coerced_or_allowed_to_hide_other_capabilities(monkeypatch, profile):
    features = FeatureSet({"models": {"primary": "fixture-text"}})
    monkeypatch.setattr(mcp_server, "FEATURES", features)
    caps = features.capability_status()
    caps["semantic_analysis"]["available"] = "false"
    caps["embedding_retrieval"]["available"] = None
    monkeypatch.setattr(mcp_server.CLIENT, "get", lambda *_a, **_kw: {
        "hub_online": True, "version": "fixture", "capabilities": caps,
    })
    monkeypatch.setattr(mcp_server.CLIENT, "post", lambda *_a, **_kw: {"success": True})
    result = mcp_server.local_ai_status(response_profile=profile)
    assert result["success"] is True and result["degraded"] is True
    assert "semantic_analysis" not in result["capabilities"]
    assert "embedding_retrieval" not in result["capabilities"]
    assert result["capabilities"]["search_summaries"]["available"] is True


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


def test_legacy_search_summary_flag_does_not_hide_advisory_tool(monkeypatch):
    adapter = FeatureSet({"models": {"primary": "fixture-text"}, "hardware": {"profile": "high"}, "features": {"search_summaries": False}})
    monkeypatch.setattr(mcp_server, "FEATURES", adapter)
    monkeypatch.setattr(mcp_server.CLIENT, "get", lambda *args, **kwargs: {
        "hub_online": True,
        "capabilities": {"search_summaries": {
            "available": True, "state": "green", "operational_state": "available",
        }},
    })
    result = mcp_server.local_ai_status()
    assert result["capabilities"]["search_summaries"]["available"] is True


def test_advisory_status_omits_qualification_fields_when_no_quality_gate(monkeypatch):
    features = FeatureSet({"models": {"primary": "fixture-text"}, "hardware": {"profile": "high"}})
    monkeypatch.setattr(mcp_server, "FEATURES", features)
    monkeypatch.setattr(mcp_server.CLIENT, "get", lambda *_args, **_kwargs: {
        "hub_online": True,
        "capabilities": features.capability_status(),
    })

    result = mcp_server.local_ai_status(response_profile="standard")
    capability = result["capabilities"]["advisory_text"]

    assert capability["available"] is True
    assert capability["operational_state"] == "available"
    assert "qualified" not in capability
    assert "qualification_required" not in capability
    assert "qualification_state" not in capability
    assert "quality_gate" not in capability


def test_generated_summary_guidance_defers_to_connected_adapter_schema():
    features = FeatureSet({"models": {"primary": "fixture-text"}, "hardware": {"profile": "high"}, "features": {"search_summaries": True}})
    assert features.search_summaries
    assert any("summarize_results" in line for line in features.specialized_trigger_lines())

    # This minimal manifest is synthetic test input for the adapter guidance
    # projection only; it is not a qualification receipt or installed route.
    from local_ai_hub.model_capability_matrix import (
        ASSIST_OUTPUT_SCHEMAS, ASSIST_PROMPT_CONTRACT_ID, REPOSITORY_SEARCH_PURPOSE,
    )

    features = FeatureSet({
        "models": {"primary": "fixture-text"},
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
    assert "exact search results remain authoritative" in line


@pytest.mark.parametrize("diagnostics_enabled", [False, True])
def test_status_freshness_metadata_is_operational_over_mcp_wire(monkeypatch, diagnostics_enabled):
    features = FeatureSet({})
    monkeypatch.setattr(mcp_server, "FEATURES", features)
    monkeypatch.setattr(mcp_server, "agent_diagnostics_enabled", lambda *_args: diagnostics_enabled)
    monkeypatch.setattr(mcp_server.CLIENT, "get", lambda *_a, **_kw: {
        "success": True, "hub_online": True, "version": "fixture", "degraded": False,
        "capabilities": features.capability_status(),
        "gpu_admission_state": "available",
        "scheduler": {"active_model": None, "gpu_admission_state": "available"},
        "vram_pressure": "nominal",
        "vram_balancer": {
            "available": False, "telemetry_error": "sample_pending",
            "telemetry_sampling": True, "telemetry_stale": True,
            "telemetry_wait_timed_out": False,
        },
        "snapshot_cached": True, "snapshot_stale": False, "status_age_ms": 250,
    })
    monkeypatch.setattr(mcp_server.CLIENT, "post", lambda *_a, **_kw: {"success": True})

    result = asyncio.run(mcp_server.mcp.call_tool("local_ai_status", {"response_profile": "compact"}))[1]

    assert result["snapshot_cached"] is True
    assert result["snapshot_stale"] is False
    assert result["status_age_ms"] == 250
    assert result["active_model"] is None
    assert result["active_model_source"] == "scheduler"
    assert result["active_model_is_residency_proof"] is False
    assert result["gpu_admission_state"] == "available"
    assert result["vram_pressure"] == "nominal"
    assert result["vram_telemetry"] == {
        "available": False, "error": "sample_pending", "sampling": True,
        "stale": True, "wait_timed_out": False,
    }
    assert {"active_model_source", "active_model_is_residency_proof"} <= set(mcp_server._STATUS_PROTECTED_KEYS)


def test_status_residency_provenance_survives_response_budget_pressure():
    from local_ai_hub.response_budget import budget_response, json_tokens

    source = {
        "success": True,
        "active_model": None,
        "active_model_source": "scheduler",
        "active_model_is_residency_proof": False,
        "gpu_admission_state": "available",
        "vram_pressure": "nominal",
        "vram_telemetry": {
            "available": False, "error": "sample_pending", "sampling": True,
            "stale": True, "wait_timed_out": False,
        },
        "optional_detail": "diagnostic detail " * 2000,
    }
    compacted = budget_response(
        source,
        max_tokens=256,
        profile="compact",
        protected_keys=mcp_server._STATUS_PROTECTED_KEYS,
    )

    assert json_tokens(compacted) <= 256
    assert len(compacted.get("optional_detail", "")) < len(source["optional_detail"])
    assert compacted["active_model"] is None
    assert compacted["active_model_source"] == "scheduler"
    assert compacted["active_model_is_residency_proof"] is False
    assert compacted["gpu_admission_state"] == "available"
    assert compacted["vram_pressure"] == "nominal"
    assert compacted["vram_telemetry"]["error"] == "sample_pending"


@pytest.mark.parametrize("metadata", [
    {},
    {"snapshot_cached": "false", "snapshot_stale": 0, "status_age_ms": -1},
])
def test_status_does_not_invent_snapshot_freshness(monkeypatch, metadata):
    features = FeatureSet({})
    monkeypatch.setattr(mcp_server, "FEATURES", features)
    monkeypatch.setattr(mcp_server.CLIENT, "get", lambda *_a, **_kw: {
        "success": True, "hub_online": True, "capabilities": features.capability_status(),
        "scheduler": {"active_model": "fixture-text"}, **metadata,
    })
    result = asyncio.run(mcp_server.mcp.call_tool("local_ai_status", {}))[1]
    assert result["snapshot_cached"] is None
    assert result["snapshot_stale"] is None
    assert result["status_age_ms"] is None
    assert result["active_model"] == "fixture-text"
    assert result["active_model_source"] == "scheduler"
    assert result["active_model_is_residency_proof"] is False
