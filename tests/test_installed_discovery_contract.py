"""Installed metadata, selectors and hook advice share the active feature gates."""
from copy import deepcopy
import json

import pytest

from local_ai_hub.features import FeatureSet
from local_ai_hub.generator import generate_mcp_tool_schemas, generate_global_policy, generate_skill_markdown
from local_ai_hub.operation_contracts import (
    HARDWARE_PROFILE_ORDER,
    OPERATION_CONTRACTS,
    operation_input_schema,
    operation_metadata,
    validate_operation_call,
)
from local_ai_hub.repo_plan import host_hooks


@pytest.mark.parametrize("profile", HARDWARE_PROFILE_ORDER)
def test_installed_metadata_matches_enabled_selector_and_nested_schemas(profile):
    config = {
        "hardware": {"profile": profile},
        "models": {"fast_code": "fixture-text"},
        "ollama": {"enabled": True},
        "features": {
            "local_semantic_analysis": True,
            "local_code_generation": True,
            "bounded_local_work": True,
        },
        "automation": {"enabled": True},
        "laya": {"enabled": False},
    }
    features = FeatureSet(config)
    schemas = generate_mcp_tool_schemas(config)
    expect_submit = profile in {"balanced", "medium", "high", "max"}
    assert features.work_orchestrator
    assert features.bounded_work_enabled is expect_submit
    assert ("submit" in features.supported_work_actions()) is expect_submit
    for tool, schema in schemas.items():
        selector = OPERATION_CONTRACTS[tool]["selector_field"]
        actions = schema["parameters"]["properties"][selector]["enum"]
        metadata = schema["x-operation-contract"]
        assert list(metadata["actions"]) == actions
        for action, contract in metadata["actions"].items():
            assert contract["input_schema"] == operation_input_schema(tool, action, features)
    coord = schemas["local_ai_coord"]
    assert "laya_decision" not in coord["x-operation-contract"]["actions"]
    assert "laya_decision" not in coord["parameters"]["properties"]["action"]["enum"]
    assert "laya_decision" not in json.dumps(coord)
    # These are advisory local operations. The active provider and request
    # resource envelope are checked at execution; hardware labels do not hide
    # them from the live action schema.
    assert "compress" in schemas["local_ai_task"]["x-operation-contract"]["actions"]
    assert "context" in schemas["local_ai_repo"]["x-operation-contract"]["actions"]


def test_bounded_work_is_discoverable_without_model_qualification():
    config = {"hardware": {"profile": "high"}, "models": {"fast_code": "fixture-text"}}
    features = FeatureSet(config)
    schema = generate_mcp_tool_schemas(config)["local_ai_work"]

    assert features.bounded_work_enabled
    assert "submit" in features.supported_work_actions()
    assert "submit" in schema["parameters"]["properties"]["action"]["enum"]
    assert "submit" in schema["x-operation-contract"]["actions"]


def test_portable_metadata_is_retained_and_installation_projection_is_detached():
    portable = operation_metadata("local_ai_coord")
    snapshot = deepcopy(portable)
    assert "laya_decision supports" in portable["actions"]["laya_decision"]["input_schema"]["properties"]["laya_operation"]["description"]
    features = FeatureSet({"laya": {"enabled": False}, "features": {"agent_os": False}})
    projected = operation_metadata("local_ai_coord", features)
    assert "laya_decision" in portable["actions"]
    assert "laya_decision" not in projected["actions"]
    assert "task_create" not in projected["actions"]
    projected["actions"].clear()
    assert operation_metadata("local_ai_coord") == snapshot
    assert operation_metadata("local_ai_coord", FeatureSet({"features": {"coord": False}})) == {}


def test_laya_disabled_action_cannot_be_dispatched():
    error = validate_operation_call(
        "local_ai_coord",
        {"action": "laya_decision", "root": "/fixture", "laya_operation": {"action": "evaluate_decision"}},
        FeatureSet({"laya": {"enabled": False}}),
    )
    assert error is not None
    assert error[0] == 400
    assert "invalid action" in error[1]


@pytest.mark.parametrize("host,event", [
    ("codex", "SessionStart"), ("codex", "SubagentStart"),
    ("claude", "SessionStart"), ("claude", "SubagentStart"),
    ("gemini_cli", "SessionStart"),
])
@pytest.mark.parametrize("enabled", [False, True])
def test_hooks_only_mention_laya_when_enabled_without_probing_hardware(tmp_path, monkeypatch, host, event, enabled):
    from local_ai_hub import config

    def load(*, probe_hardware, include_capability_evidence):
        assert probe_hardware is False
        assert include_capability_evidence is False
        return {"laya": {"enabled": enabled}}

    monkeypatch.setattr(config, "load_config", load)
    result = host_hooks.handle_host_event(tmp_path, host, {
        "hook_event_name": event, "session_id": "fixture", "cwd": str(tmp_path),
        "prompt": "private prompt must never enter advice",
    })
    advice = result["hookSpecificOutput"]["additionalContext"]
    from local_ai_hub.features import FeatureSet
    advertised = "laya_decision" in FeatureSet({"laya": {"enabled": enabled}}).supported_coord_actions()
    assert ("Laya" in advice) is advertised
    assert "Reuse evidence" in advice
    assert "local_ai_repo/search(root,query,limit)" in advice
    assert "permissions" in advice
    assert "private prompt" not in advice
    if advertised:
        assert "Laya: ready, typed advice only" in advice


def test_hook_configuration_failure_or_disabled_coord_keeps_exact_guidance(monkeypatch):
    from local_ai_hub import config

    def broken(**kwargs):
        raise config.ConfigError("fixture invalid configuration")

    monkeypatch.setattr(config, "load_config", broken)
    assert "Laya" not in host_hooks._host_context_guidance()
    monkeypatch.setattr(config, "load_config", lambda **kwargs: {
        "laya": {"enabled": True}, "features": {"coord": False},
    })
    assert "Laya" not in host_hooks._host_context_guidance()


def test_unknown_models_are_described_without_invented_capabilities():
    policy = generate_skill_markdown({"models": {"fast_code": "custom-72b"}})
    assert "`custom-72b` (configured for fast_code; task competence and host readiness unverified)" in policy


def test_disabled_laya_is_not_promoted_in_generated_provider_instructions():
    config = {"laya": {"enabled": False}}
    assert "Laya actively advises" not in generate_skill_markdown(config)
    assert "Laya advisories internally" not in generate_global_policy(config)
    assert "laya_decision" not in generate_skill_markdown(config)
