from __future__ import annotations

import json
from types import SimpleNamespace

from local_ai_hub import mcp_server, mcp_tools_artifact, mcp_tools_rag, mcp_tools_status


def test_mcp_rag_and_artifact_return_typed_4xx_errors(monkeypatch) -> None:
    monkeypatch.setattr(mcp_server.FEATURES, "rag", True)
    res_empty_query = mcp_tools_rag.local_ai_rag(action="search", root="C:/repo", query="   ")
    assert res_empty_query["success"] is False
    assert res_empty_query["status_code"] == 400
    assert res_empty_query["terminal"] is True and res_empty_query["retryable"] is False

    monkeypatch.setattr(mcp_server.FEATURES, "rag", False)
    res_disabled = mcp_tools_rag.local_ai_rag(action="list")
    assert res_disabled["success"] is False
    assert res_disabled["status_code"] == 403
    assert res_disabled["unsupported"] is True and res_disabled["terminal"] is True

    res_bad_slices = mcp_tools_artifact.local_ai_artifact(
        action="list", slices=[{"offset": 0, "max_chars": 10}],
    )
    assert res_bad_slices["success"] is False
    assert res_bad_slices["status_code"] == 400
    assert res_bad_slices["terminal"] is True and res_bad_slices["retryable"] is False


def test_mcp_status_surfaces_operational_mode(monkeypatch) -> None:
    fake_client = SimpleNamespace(get=lambda _path: {
        "success": True,
        "hub_online": True,
        "version": "8.2.1",
        "hardware_profile": "high",
        "ollama_online": True,
        "gpu_admission_state": "available",
        "vram_pressure": "nominal",
        "operational_mode": "preprocessing",
        "capabilities": {},
    })
    monkeypatch.setattr(mcp_server, "CLIENT", fake_client)
    monkeypatch.setattr(mcp_server.FEATURES, "status", True)
    res = mcp_tools_status.local_ai_status(detail="brief")
    assert res["success"] is True
    assert res["operational_mode"] == "preprocessing"

def test_goal2_antigravity_compact_live_schema_preserves_action_authority(monkeypatch):
    from local_ai_hub.client_adapters.registry import ClientRegistry
    from local_ai_hub.features import FeatureSet
    from local_ai_hub.operation_contracts import operation_tool_input_schema
    features = FeatureSet({"hardware": {"profile": "high"}, "models": {"primary": "fixture"},
                           "features": {"repo": True, "agent_os": True}})
    provider = ClientRegistry.get("antigravity")
    generic = ClientRegistry.get("generic_mcp")
    assert provider.capabilities.compact_mcp_schemas is True
    assert generic.capabilities.compact_mcp_schemas is False
    monkeypatch.setattr(mcp_server, "_client_adapter", provider)
    compact = mcp_server._live_input_schema("local_ai_repo", features)
    assert compact == operation_tool_input_schema("local_ai_repo", features, compact=True)
    monkeypatch.setattr(mcp_server, "_client_adapter", generic)
    full = mcp_server._live_input_schema("local_ai_repo", features)
    assert full == operation_tool_input_schema("local_ai_repo", features, compact=False)
    assert compact["properties"]["action"] == full["properties"]["action"]
    assert set(compact["properties"]) == set(full["properties"])
    assert len(json.dumps(compact, separators=(",", ":"))) < len(json.dumps(full, separators=(",", ":")))
