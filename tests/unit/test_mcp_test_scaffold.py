import asyncio
import pytest
from mcp.shared.memory import create_connected_server_and_client_session
from types import SimpleNamespace

from local_ai_hub.features import FeatureSet
from local_ai_hub.http_server import _http_hardware_capability_error, _http_mode_policy
from local_ai_hub.operation_contracts import operation_actions
from local_ai_hub.service_code_assist import generate_tests


def test_cpu_mcp_test_scaffold_without_model_dispatch(monkeypatch, tmp_path):
    from local_ai_hub import mcp_server, mcp_tools_repo

    config = {"hardware": {"profile": "cpu"}, "_hardware": {"profile": "cpu"}}
    features = FeatureSet(config)
    assert not features.operation_enabled("local_ai_repo", "generate_tests")
    assert "generate_tests" in operation_actions("local_ai_repo", features)
    monkeypatch.setattr(mcp_server, "FEATURES", features)
    calls = []

    def post(path, payload, **kwargs):
        if path == "/api/telemetry/tool-accounting":
            return {"success": True}
        calls.append((path, payload))
        assert _http_hardware_capability_error(path, payload, config) is None
        return generate_tests(SimpleNamespace(code_index=None), payload)

    monkeypatch.setattr(mcp_server.CLIENT, "post", post)
    async def invoke():
        async with create_connected_server_and_client_session(mcp_server.mcp) as session:
            response = await session.call_tool("local_ai_repo", {"action": "generate_tests", "root": str(tmp_path),
                "query": "example", "path": "example.py", "template_only": True})
            assert not response.isError
            return response.structuredContent

    result = asyncio.run(invoke())
    assert result["success"] and result["method"] == "template-scaffold", result
    assert not result["complete"] and result["requires_review"]
    assert len(calls) == 1 and calls[0][1]["template_only"] is True
    rejected = mcp_tools_repo._local_ai_repo_impl(action="generate_tests", root=str(tmp_path), query="example")
    assert rejected["status_code"] == 403 and len(calls) == 1
    assert _http_hardware_capability_error("/api/generate_tests", {}, config)["status_code"] == 403
    assert mcp_server._classify_mcp_operation("local_ai_repo", {"action": "generate_tests", "template_only": True}) == ("generate_tests", False)
    assert mcp_server._classify_mcp_operation("local_ai_repo", {"action": "generate_tests"}) == ("generate_tests", True)
    assert _http_mode_policy("POST", "/api/generate_tests", {"template_only": True}) == "gaming_read"
    assert _http_mode_policy("POST", "/api/generate_tests", {}) == "blocked"


def test_scaffold_still_requires_repository_feature(monkeypatch, tmp_path):
    from local_ai_hub import mcp_server, mcp_tools_repo

    config = {"features": {"repo": False}, "hardware": {"profile": "cpu"}, "_hardware": {"profile": "cpu"}}
    features = FeatureSet(config)
    monkeypatch.setattr(mcp_server, "FEATURES", features)
    monkeypatch.setattr(mcp_server.CLIENT, "post", lambda *a, **k: pytest.fail("unexpected dispatch"))
    result = mcp_tools_repo._local_ai_repo_impl(action="generate_tests", root=str(tmp_path), template_only=True)
    assert result["status_code"] == 403
    assert _http_hardware_capability_error("/api/generate_tests", {"template_only": True}, config)["status_code"] == 403

