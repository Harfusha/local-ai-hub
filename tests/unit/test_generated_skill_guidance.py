import ast
from pathlib import Path

import pytest

from local_ai_hub.generator import (
    TOKEN_ECONOMIZER_SKILL_MD,
    generate_global_policy,
    generate_skill_markdown,
    generate_skill_references,
)
from local_ai_hub.operation_contracts import validate_operation_call


@pytest.mark.parametrize("render", [generate_global_policy, generate_skill_markdown])
def test_optional_work_never_becomes_a_routine_gate(render):
    guidance = render({"hardware": {"profile": "high"}, "ollama": {"enabled": True}})
    for obsolete in (
        "For code changes, create an Agent OS task",
        "Use Agent OS for every",
        "Default for Non-Trivial Tasks",
        "before finalizing non-trivial edits",
        "after one terminal Hub failure",
    ):
        assert obsolete not in guidance
    assert "terminal=true" in guidance and "retryable=false" in guidance
    assert "outcome_unknown" in guidance


@pytest.mark.parametrize("render", [generate_global_policy, generate_skill_markdown])
def test_disabled_routes_are_not_recommended(render):
    cfg = {"features": dict.fromkeys(("repo", "artifacts", "preprocessing"), False)}
    guidance = render(cfg)
    for tool in ("local_ai_repo(", "local_ai_artifact", "knowledge_query"):
        assert tool not in guidance
    if render is generate_skill_markdown:
        quick = guidance.split("## Quick start\n", 1)[1].split("\n## ", 1)[0]
        assert "- Example: Read one bounded source slice" in quick
        assert all(f"- {field}:" in quick for field in ("Trigger", "Skip", "Expected", "On failure"))


def test_quick_examples_match_operation_contracts(tmp_path):
    planner = Path(__file__).resolve().parents[2] / "skills/plan-led-work/SKILL.md"
    routing = Path(__file__).resolve().parents[2] / "skills/ollama-quality-routing/SKILL.md"
    for skill in (
        generate_skill_markdown({}),
        TOKEN_ECONOMIZER_SKILL_MD,
        planner.read_text(encoding="utf-8"),
        routing.read_text(encoding="utf-8"),
    ):
        quick = skill.split("## Quick start\n", 1)[1].split("\n## ", 1)[0]
        assert all(f"- {field}:" in quick for field in ("Trigger", "Skip", "Example", "Expected", "On failure"))
        example = next(line for line in quick.splitlines() if line.startswith("- Example: `local_ai_"))
        call = ast.parse(example.split("`", 2)[1], mode="eval").body
        args = {arg.arg: ast.literal_eval(arg.value) for arg in call.keywords}
        if "root" in args:
            assert args["root"] == "/repo"
            args["root"] = str(tmp_path)
        assert validate_operation_call(call.func.id, args) is None


def test_action_inventory_lives_in_the_reference():
    skill = generate_skill_markdown({})
    assert "references/tools.md" in skill
    assert "Active MCP tools and profile-enabled actions:" not in skill
    assert "find_files" in generate_skill_references({})["tools.md"]


def test_hidden_planner_and_task_controls_do_not_leak_into_instructions():
    cfg = {"features": {"coord": False, "agent_os": False}}
    for guidance in (generate_global_policy(cfg), generate_skill_markdown(cfg), *generate_skill_references(cfg).values()):
        for action in ("plan_board_view", "task_repair_session", "task_complete", "task_create", "task_checkpoint"):
            assert action not in guidance


def test_refactor_example_supplies_the_required_path():
    tools = generate_skill_references({})["tools.md"]
    line = next(line for line in tools.splitlines() if 'action="refactor_impact"' in line)
    assert 'path="<relpath>"' in line


def test_agent_os_guidance_keeps_tests_optional_for_routine_work():
    workflows = generate_skill_references({})["workflows.md"]
    assert "Tests are optional for ordinary work." in workflows
    assert "For formal acceptance, run only relevant bounded checks" in workflows
    assert "Run bounded tests with the agent host native command tool" not in workflows
