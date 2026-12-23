from pathlib import Path

from local_ai_hub.features import FeatureSet
from local_ai_hub.generator import context_pack_guidance, generate_global_policy, generate_mcp_tool_schemas


def test_context_guidance_reuses_fresh_evidence_before_adaptive_retrieval() -> None:
    guidance = context_pack_guidance()

    assert "Reuse fresh sufficient repository evidence" in guidance
    assert "bounded indexed/source lookup directly" in guidance
    assert 'action="context", mode="adaptive"' in guidance
    assert "root is unindexed or its evidence is stale" in guidance
    assert "CALL `local_ai_repo(action=\"context\")` FIRST" not in guidance
    assert "preprocess once" not in guidance
    assert "context first for quality" not in generate_mcp_tool_schemas({})["local_ai_repo"]["description"]


def test_generated_policy_limits_registration_to_unindexed_roots() -> None:
    features = FeatureSet({"features": {"repo": True, "preprocessing": True}})
    recipe = "\n".join(features.recipe_lines())
    policy = generate_global_policy({})

    assert "Register an unindexed root with one idempotent preprocess call" in recipe
    assert "Register an unindexed root with one idempotent preprocess call" in policy
    assert "Inspect project config only when its settings affect the task" in policy
    assert "CALL `local_ai_repo(action=\"context\")` FIRST" not in policy
    assert "Never force-refresh or poll preprocessing" in recipe
    disabled = FeatureSet({"features": {"preprocessing": False}})
    assert "preprocess" not in "\n".join(disabled.recipe_lines())
    assert "`.local-ai.toml`" in policy
    assert "only when its settings affect the task" in policy
    assert "call the hub first" not in policy


def test_mcp_repository_descriptions_have_no_mandatory_context_gate() -> None:
    source_path = Path(__file__).resolve().parents[2] / "src" / "local_ai_hub" / "mcp_tool_descriptions.py"
    source = source_path.read_text(encoding="utf-8")

    assert "Call this before broad repository reads/searches" not in source
    assert "Call this before broad repository reads" not in source
    assert "MANDATORY GATE" not in source
    assert "Preprocess once per stable absolute root" not in source
    assert "Reuse fresh evidence and bounded indexed/source lookup for exact facts" in source


def test_orchestration_skill_reuses_fresh_evidence_before_context() -> None:
    root = Path(__file__).resolve().parents[2]
    skills_root = root / "skills"
    tool_orchestration = (skills_root / "tool-orchestration" / "SKILL.md").read_text(encoding="utf-8")
    orchestrator_root = root / "plugins" / "codex" / "local-ai-hub" / "skills" / "local-ai-orchestrator"
    orchestrator_agent = (orchestrator_root / "agents" / "openai.yaml").read_text(encoding="utf-8")
    orchestrator = (orchestrator_root / "SKILL.md").read_text(encoding="utf-8")

    assert "Reuse fresh repository evidence" in tool_orchestration
    assert "mandatory first repository step" not in tool_orchestration
    assert "`.local-ai.toml`" in tool_orchestration
    assert "evidence-backed exclusions" in tool_orchestration
    assert 'default_prompt: "Use $local-ai-orchestrator' in orchestrator_agent
    assert "with the tools exposed by the connected Hub" in orchestrator_agent
    assert "Reuse fresh sufficient repository evidence" in orchestrator
    assert "bounded indexed/source lookup directly" in orchestrator
    assert "Register a root with one idempotent" in orchestrator
    assert "only when it is unindexed" in orchestrator
