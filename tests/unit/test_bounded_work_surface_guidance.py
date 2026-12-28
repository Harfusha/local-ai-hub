import pytest

from local_ai_hub.features import FeatureSet
from local_ai_hub.generator import (
    generate_antigravity_instructions,
    generate_global_policy,
    generate_mcp_tool_schemas,
    generate_skill_markdown,
    generate_skill_references,
)
from local_ai_hub.mcp_tool_descriptions import describe_work
from local_ai_hub.operation_contracts import operation_actions


@pytest.mark.parametrize("profile,configured", [
    ("cpu", True), ("integrated", True), ("low", True), ("balanced", True),
    ("medium", True), ("high", True), ("max", True), ("high", False),
])
def test_work_guidance_matches_exposed_actions(profile, configured):
    cfg = {
        "hardware": {"profile": profile},
        "models": {"general": "test:model" if profile not in {"cpu", "integrated"} else ""},
        "ollama": {"enabled": True},
        "work_orchestrator": {"enabled": True},
        "features": {"tasks": True, "bounded_local_work": configured, "work_orchestrator": True},
    }
    fs = FeatureSet(cfg)
    work = generate_mcp_tool_schemas(cfg)["local_ai_work"]
    actions = set(work["parameters"]["properties"]["action"]["enum"])
    allows_submit = configured and profile in {"balanced", "medium", "high", "max"}
    assert actions == set(fs.supported_work_actions())
    assert ("submit" in actions) is allows_submit
    assert ("continue" in actions) is allows_submit
    assert {"status", "wait", "get", "cancel"} <= actions

    def notes(tool):
        return " ".join(line for line in fs.specialized_trigger_lines() if f"`{tool}`" in line)

    outputs = [generate_global_policy(cfg), generate_skill_markdown(cfg), work["description"],
               generate_antigravity_instructions(cfg)]
    outputs += list(generate_skill_references(cfg).values())
    outputs += [describe_work(fs, lean, operation_actions, notes) for lean in (True, False)]
    if allows_submit:
        assert '`local_ai_work(action="submit"' in outputs[0]
        assert '`local_ai_work(action="submit"' in outputs[1]
        assert "No high/max profile" not in outputs[1]
        assert "Delegate, resume" in work["description"]
    else:
        for output in outputs:
            assert "bounded submission uses" not in output
            assert "Delegate, resume" not in output
            assert "Use when: bounded repository implementation is useful" not in output
            assert "Use when: bounded implementation is useful" not in output
            assert '`local_ai_work(action="submit"' not in output
        assert "existing repository work orders" in work["description"]
