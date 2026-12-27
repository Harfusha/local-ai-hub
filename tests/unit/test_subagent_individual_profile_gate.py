import pytest

from local_ai_hub.features import FeatureSet
from local_ai_hub.generator import generate_mcp_tool_schemas, generate_skill_markdown
from local_ai_hub.ollama_subagents import OllamaSubagentCatalog
from local_ai_hub.operation_contracts import operation_input_schema


NAMES = ("qwen-explorer", "qwen-drafter", "qwen-critic")


@pytest.mark.parametrize("value", ["false", 1, None])
def test_malformed_subagent_flags_do_not_enable_dispatch(value):
    cfg = config({}, section_enabled=value)
    assert not FeatureSet(cfg).subagents
    assert not OllamaSubagentCatalog(cfg).enabled
    cfg = config({name: {"enabled": value} for name in NAMES})
    assert FeatureSet(cfg).subagent_profiles == ()
    assert not OllamaSubagentCatalog(cfg).enabled


def disabled(*names):
    return {name: {"enabled": False} for name in names}


def config(profiles, features=None, *, section_enabled=True):
    return {
        "hardware": {"profile": "high"},
        "features": {"tasks": True, **(features or {})},
        "ollama": {"enabled": True},
        "models": {"fast_code": "synthetic-model"},
        "ollama_subagents": {"enabled": section_enabled, "profiles": profiles},
    }


@pytest.mark.parametrize("profiles,flags,section_enabled,expected,enabled", [
    (disabled(*NAMES), {}, True, (), False),
    (disabled("qwen-explorer", "qwen-drafter"), {}, True, ("qwen-critic",), True),
    ({**disabled("qwen-drafter"), "Unknown-agent": {}}, {}, True,
     ("qwen-explorer", "qwen-critic"), True),
    ({}, {}, True, NAMES, True),
    ({}, {"subagents": False}, True, NAMES, False),
    ({}, {}, False, NAMES, False),
])
def test_effective_known_profiles_match_catalog_and_generated_integration(
    profiles, flags, section_enabled, expected, enabled,
):
    cfg = config(profiles, flags, section_enabled=section_enabled)
    fs = FeatureSet(cfg)
    catalog = OllamaSubagentCatalog(cfg)
    assert tuple(catalog.PROFILE_NAMES) == NAMES
    assert fs.subagent_profiles == expected
    assert fs.subagents is catalog.enabled is enabled
    assert fs.operation_enabled("local_ai_task", "delegate")

    for name in NAMES:
        if name in expected:
            assert catalog.resolve(name).name == name
        else:
            with pytest.raises(ValueError, match="profile is disabled"):
                catalog.resolve(name)
    with pytest.raises(ValueError, match="unknown Ollama subagent profile"):
        catalog.resolve("unknown-agent")

    # The same schema cache must support enabled/disabled/reenabled profiles.
    control = config({})
    generated_control = generate_mcp_tool_schemas(control)
    generated = generate_mcp_tool_schemas(cfg)
    again_control = generate_mcp_tool_schemas(control)
    for tool in ("local_ai_task", "local_ai_repo"):
        cp = generated_control[tool]["parameters"]["properties"]
        p = generated[tool]["parameters"]["properties"]
        acp = again_control[tool]["parameters"]["properties"]
        assert "profile" in cp and "profile" in acp
        assert ("profile" in p) is enabled
        assert ("profile" in operation_input_schema(tool, "delegate", fs)["properties"]) is enabled
        assert p["action"]["enum"] == cp["action"]["enum"] == acp["action"]["enum"]
        assert "delegate" in p["action"]["enum"]
        assert "preload_profile" in p
    assert "profile" in generated["local_ai_repo"]["parameters"]["properties"]["action"]["enum"]

    skill = generate_skill_markdown(cfg)
    assert ("## Local advisory subagents" in skill) is enabled
    if enabled:
        assert f'profile="{expected[0]}"' in skill
        for name in expected:
            assert f"`{name}`" in skill
    for name in set(NAMES) - set(expected if enabled else ()):
        assert f'profile="{name}"' not in skill
    assert 'profile="unknown-agent"' not in skill


def test_configured_custom_profile_is_shared_by_catalog_and_instructions():
    cfg = config({"source-review": {"model": "custom-model", "role": "review", "max_steps": 2},
                  "inactive": {"enabled": False}})
    features = FeatureSet(cfg)
    catalog = OllamaSubagentCatalog(cfg)
    assert features.subagent_profiles == (*NAMES, "source-review")
    profile = catalog.resolve("source-review")
    assert (profile.model, profile.role, profile.max_steps) == ("custom-model", "review", 2)
    with pytest.raises(ValueError, match="profile is disabled"):
        catalog.resolve("inactive")
    assert "`source-review`" in generate_skill_markdown(cfg)


def test_profile_default_uses_unambiguous_router_identity(monkeypatch):
    monkeypatch.setenv("COMPUTERNAME", "AdamPC")
    cfg = {"models": {"fast_code": "qwen2.5-coder:3b", "general": "current-model"},
           "ollama_subagents": {"profiles": {"source-review": {}}}}
    catalog = OllamaSubagentCatalog(cfg)
    assert catalog.resolve("source-review").model == "current-model"
    with pytest.raises(ValueError, match="retired"):
        catalog.resolve("source-review", model_override="qwen2.5-coder:3b")
    cfg["models"] = {"fast_code": "one", "heavy_code": "two"}
    with pytest.raises(ValueError, match="not configured"):
        catalog.resolve("source-review")
