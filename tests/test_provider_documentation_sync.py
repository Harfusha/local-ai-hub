"""Protect portable instructions and executable examples against source drift."""
from __future__ import annotations

import ast
import json
from pathlib import Path
import re

import pytest

from local_ai_hub.agent_task_models import GoalContract
from local_ai_hub.features import FeatureSet
from local_ai_hub.generator import (
    generate_antigravity_instructions,
    generate_global_policy,
    generate_skill_markdown,
    generate_skill_references,
)
from local_ai_hub.operation_contracts import operation_actions, validate_operation_call
from local_ai_hub.verified_execution import contract_evidence_types
from tools.check_provider_assets import violations
from tools.sync_provider_docs import (
    expected_files,
    provider_capability_manifests,
    verify_provider_capability_cache,
    write_provider_capability_manifests,
)

ROOT = Path(__file__).resolve().parents[1]


def test_provider_snapshots_match_canonical_sources_without_hardware_probe(monkeypatch):
    from local_ai_hub import hardware

    def forbidden():
        raise AssertionError("portable documentation must not detect the editing host")

    monkeypatch.setattr(hardware, "detect_hardware", forbidden)
    stale = [str(path.relative_to(ROOT)) for path, content in expected_files().items()
             if not path.is_file() or path.read_bytes() != content]
    assert stale == []


def test_provider_cache_markers_invalidate_on_generation_and_verify_assets(tmp_path):
    import shutil

    from tools.sync_provider_docs import PROVIDERS

    root = tmp_path / "hub"
    for relative in (
        "defaults.toml", "AGENTS.md", "skills/local-ai-orchestrator/agents/openai.yaml",
        "skills/plan-led-work/SKILL.md", "plugins/codex/local-ai-hub/AGENTS.md",
        "plugins/gemini/local-ai-hub/GEMINI.md",
    ):
        target = root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / relative, target)
    for provider in PROVIDERS:
        (root / "plugins" / provider / "local-ai-hub").mkdir(parents=True, exist_ok=True)
    for path, content in expected_files(root).items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)

    write_provider_capability_manifests(root)
    assert all(verify_provider_capability_cache(root, provider) for provider in PROVIDERS)

    codex_marker = root / "plugins/codex/local-ai-hub/capability-generation.json"
    old_generation = json.loads(codex_marker.read_text(encoding="utf-8"))["capability_generation"]
    generated_input = root / "skills/local-ai-orchestrator/agents/openai.yaml"
    generated_input.write_bytes(generated_input.read_bytes() + b"\n# capability change\n")
    new_generation = json.loads(
        provider_capability_manifests(root)[codex_marker].decode("utf-8")
    )["capability_generation"]
    assert new_generation != old_generation
    assert not verify_provider_capability_cache(root, "codex")

    for path, content in expected_files(root).items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
    write_provider_capability_manifests(root)
    assert verify_provider_capability_cache(root, "codex")
    (root / "plugins/codex/local-ai-hub/skills/local-ai-orchestrator/SKILL.md").write_bytes(b"stale")
    assert not verify_provider_capability_cache(root, "codex")


def test_release_provider_asset_check_matches_current_operator_prompts():
    assert violations(ROOT) == []


def test_generated_task_creation_example_has_current_typed_obligations():
    skill = generate_skill_markdown({})
    line = next(line for line in skill.splitlines() if 'local_ai_coord(action="task_create",' in line)
    call = ast.parse(line.strip().strip("`"), mode="eval").body
    arguments = {keyword.arg: ast.literal_eval(keyword.value) for keyword in call.keywords}
    assert validate_operation_call("local_ai_coord", arguments) is None
    contract = GoalContract.from_dict(arguments["contract"])
    assert set(contract_evidence_types(contract)) == set(contract.acceptance_criteria)
    assert set(contract_evidence_types(contract).values()) == {"test"}


def test_mcp_guide_task_contract_passes_current_contract_parser():
    guide = (ROOT / "docs/MCP_AND_AGENTS.md").read_text(encoding="utf-8")
    examples = [json.loads(block) for block in re.findall(r"```json\n(.*?)\n```", guide, re.S)]
    assert examples
    for example in examples:
        contract = GoalContract.from_dict(example)
        assert set(contract_evidence_types(contract)) == set(contract.acceptance_criteria)


def test_generated_artifact_examples_use_action_specific_fields():
    reference = generate_skill_references({})["tools.md"]
    assert 'action="source", path="<relpath>", line_start=N, line_end=M, root=ABS_ROOT' in reference
    assert 'action="slice", path=' not in reference
    assert validate_operation_call("local_ai_artifact", {
        "action": "source", "root": "/example/repo", "path": "README.md",
        "line_start": 1, "line_end": 20,
    }) is None
    assert validate_operation_call("local_ai_artifact", {
        "action": "slice", "artifact_id": "returned-artifact", "offset": 0, "max_chars": 2000,
    }) is None


@pytest.mark.parametrize("profile", ["cpu", "integrated", "low", "balanced", "medium", "high", "max"])
def test_generated_action_examples_respect_profile_gates(profile):
    cfg = {
        "hardware": {"profile": profile},
        "features": {"local_semantic_analysis": True, "bounded_local_work": True},
    }
    features = FeatureSet(cfg)
    documents = {
        "skill": generate_skill_markdown(cfg),
        "policy": generate_global_policy(cfg),
        "antigravity": generate_antigravity_instructions(cfg),
        **generate_skill_references(cfg),
    }
    for name, document in documents.items():
        for tool, action in re.findall(r'(local_ai_\w+)\(action="([a-z_]+)"', document):
            assert action in operation_actions(tool, features), (profile, name, tool, action)


def test_shared_provider_guidance_uses_advertised_native_subagent_controls():
    for instruction in (generate_skill_markdown({}), generate_global_policy({})):
        assert "host's advertised native subagent tools and permissions" in instruction
        assert "approval boundaries" in instruction
        assert "Keep write scopes disjoint" in instruction
        assert "independent bounded implementation or an explicit user request" in instruction
        assert "multi_agent_v1__spawn_agent" not in instruction
        assert "allow_write" not in instruction
        assert "Codex handles native-subagent" not in instruction
        assert "Native Codex subagents" not in instruction
        assert "Codex controls subagent permissions" not in instruction


def test_prompt_sync_preserves_workflow_and_rejects_duplicate_policies(tmp_path, monkeypatch):
    from tools import sync_prompt_policies as sync
    from local_ai_hub.generator import generate_operator_prompt_guidance

    canonical = generate_operator_prompt_guidance()
    prompt = tmp_path / "INSTALL_PROMPT.md"
    prefix, suffix = "# Keep the installation workflow\n\n", "\n\nOperator notes stay here.\n"
    prompt.write_text(prefix + canonical.replace("## Agent instructions", "## Stale title") + suffix)
    monkeypatch.setattr(sync, "CANONICAL_PROMPT_PATHS", (prompt,))
    assert sync.check_prompt_policies()[0] is False
    assert sync.main(["--write"]) == 0
    assert prompt.read_text() == prefix + canonical + suffix
    prompt.write_text(prefix + canonical + canonical + suffix)
    assert sync.check_prompt_policies()[0] is False
    prompt.write_text(prefix + canonical + "\n<!-- BEGIN LOCAL AI HUB TOOL POLICY -->" + suffix)
    assert sync.check_prompt_policies()[0] is False
