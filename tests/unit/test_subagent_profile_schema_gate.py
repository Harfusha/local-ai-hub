import pytest

from local_ai_hub.features import FeatureSet
from local_ai_hub.generator import generate_mcp_tool_schemas
from local_ai_hub.operation_contracts import operation_input_schema, operation_parameters_schema


@pytest.mark.parametrize("features,section", [
    ({"subagents": False}, {"enabled": True}),
    ({}, {"enabled": False}),
])
def test_named_profile_schema_omission_is_feature_scoped_and_cache_safe(features, section):
    def config(flags, settings):
        return {
            "hardware": {"profile": "high"},
            "features": {"tasks": True, **flags},
            "ollama": {"enabled": True},
            "models": {"fast_code": "synthetic-model"},
            "ollama_subagents": settings,
        }

    enabled_cfg = config({}, {"enabled": True})
    disabled_cfg = config(features, section)
    enabled, disabled = FeatureSet(enabled_cfg), FeatureSet(disabled_cfg)
    assert enabled.subagents and not disabled.subagents

    # Compile both orders on the shared cache. The selector actions stay
    # identical; the named-profile input alone is governed by the capability.
    enabled_schemas = generate_mcp_tool_schemas(enabled_cfg)
    disabled_schemas = generate_mcp_tool_schemas(disabled_cfg)
    again_enabled = generate_mcp_tool_schemas(enabled_cfg)

    for tool in ("local_ai_task", "local_ai_repo"):
        ep = enabled_schemas[tool]["parameters"]["properties"]
        dp = disabled_schemas[tool]["parameters"]["properties"]
        ap = again_enabled[tool]["parameters"]["properties"]
        assert "profile" in ep and "profile" in ap and "profile" not in dp
        assert ep["action"]["enum"] == dp["action"]["enum"] == ap["action"]["enum"]
        assert "delegate" in dp["action"]["enum"]
        assert "preload_profile" in ep and "preload_profile" in dp and "preload_profile" in ap
        assert "profile" not in operation_parameters_schema(tool, disabled)["properties"]
        assert "profile" in operation_input_schema(tool, "delegate", enabled)["properties"]
        assert "profile" not in operation_input_schema(tool, "delegate", disabled)["properties"]

    # Repository action=profile is ordinary deterministic inspection, not a
    # named Ollama profile argument. It must remain available.
    assert "profile" in disabled_schemas["local_ai_repo"]["parameters"]["properties"]["action"]["enum"]
