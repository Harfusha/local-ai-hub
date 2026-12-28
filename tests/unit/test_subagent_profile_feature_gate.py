from types import SimpleNamespace
import sys

import pytest

import local_ai_hub
from local_ai_hub.features import FeatureSet
from local_ai_hub.mcp_tools_task import local_ai_task
from local_ai_hub.operation_contracts import operation_actions
from local_ai_hub.ollama_subagents import OllamaSubagentCatalog
from local_ai_hub.service_delegation import ServiceDelegationMixin
from local_ai_hub.tool_agent import ToolAwareLocalAgent


class ReachedProfileResolution(Exception):
    """Stop the genuine enabled path before any runtime inventory or inference."""


@pytest.mark.parametrize("features,section,expected", [
    ({}, {}, True),
    ({"subagents": True}, {"enabled": True}, True),
    ({"subagents": False}, {"enabled": True}, False),
    ({}, {"enabled": False}, False),
])
def test_named_subagent_opt_out_applies_before_actual_profile_dispatch(
    monkeypatch, features, section, expected,
):
    cfg = {
        "hardware": {"profile": "high"},
        "features": {"tasks": True, **features},
        "ollama": {"enabled": True},
        "models": {"fast_code": "synthetic-model"},
        "ollama_subagents": section,
    }
    catalog = OllamaSubagentCatalog(cfg)
    # Ordinary text tasks are independent of optional named profiles.
    fs = FeatureSet(cfg)
    assert fs.operation_enabled("local_ai_task", "delegate")
    assert fs.subagents is expected

    calls = []

    def fake_run(profile, task, root, **kwargs):
        calls.append((profile, task, root))
        return {"success": True}

    fake_service = SimpleNamespace(
        config=cfg, profile_catalog=catalog,
        tool_agent=SimpleNamespace(run_profile=fake_run),
    )
    result = ServiceDelegationMixin.delegate_profile(
        fake_service, {"profile": "qwen-explorer", "root": "C:/synthetic", "task": "inspect"},
    )
    assert result["success"] is expected
    assert calls == ([("qwen-explorer", "inspect", "C:/synthetic")] if expected else [])
    assert catalog.enabled is expected
    if not expected:
        assert result["unsupported"] is True

    def unexpected_resolution(*args, **kwargs):
        raise ReachedProfileResolution

    monkeypatch.setattr(catalog, "resolve_for_runtime", unexpected_resolution)
    fake_agent = SimpleNamespace(config=cfg, profile_catalog=catalog, services=SimpleNamespace(runtime=object()))
    if expected:
        with pytest.raises(ReachedProfileResolution):
            ToolAwareLocalAgent.run_profile(fake_agent, "qwen-explorer", "inspect", "C:/synthetic")
    else:
        result = ToolAwareLocalAgent.run_profile(fake_agent, "qwen-explorer", "inspect", "C:/synthetic")
        assert result["success"] is False and result["unsupported"] is True

class ReachedTaskContext(Exception):
    """Stop the genuine ordinary/enabled path before context reads."""


@pytest.mark.parametrize("features,section,profile,deny", [
    ({"subagents": False}, {"enabled": True}, "qwen-explorer", True),
    ({}, {"enabled": False}, "qwen-explorer", True),
    ({}, {}, "qwen-explorer", False),
    ({}, {"profiles": {"source-review": {"model": "synthetic-model"}}}, "source-review", False),
    ({}, {"profiles": {"source-review": {"enabled": False}}}, "source-review", True),
    ({"subagents": False}, {"enabled": True}, "", False),
])
def test_mcp_disabled_named_profile_fails_before_context_pack(
    monkeypatch, features, section, profile, deny,
):
    cfg = {
        "hardware": {"profile": "high"},
        "features": {"tasks": True, **features},
        "ollama": {"enabled": True},
        "models": {"fast_code": "synthetic-model"},
        "ollama_subagents": section,
    }
    observed = []

    def context(**kwargs):
        observed.append("context_pack")
        raise ReachedTaskContext

    fake_mcp = SimpleNamespace(
        operation_actions=operation_actions, FEATURES=FeatureSet(cfg),
        CFG=cfg, PROFILE_CATALOG=OllamaSubagentCatalog(cfg),
        is_rooted_path=lambda path: path == "C:/synthetic",
        configured_state_dir=lambda *args, **kwargs: "synthetic-state",
        load_operational_mode=lambda *args: None,
        operational_mode_gate_error=lambda *args, **kwargs: None,
        _validated_static_surface_active=lambda: None,
        _load_task_context=context,
    )
    # The actual MCP function uses this module for its boundaries. No real
    # installed configuration, user repository, context, or backend is read.
    monkeypatch.setitem(sys.modules, "local_ai_hub.mcp_server", fake_mcp)
    monkeypatch.setattr(local_ai_hub, "mcp_server", fake_mcp, raising=False)

    if deny:
        result = local_ai_task(action="delegate", task="inspect", root="C:/synthetic", profile=profile)
        assert result["success"] is False and result["unsupported"] is True
        assert "disabled" in result["error"]
        assert observed == []
    else:
        with pytest.raises(ReachedTaskContext):
            local_ai_task(action="delegate", task="inspect", root="C:/synthetic", profile=profile,
                          include_task_context=True, task_id="synthetic-task")
        assert observed == ["context_pack"]
