from local_ai_hub.generator import generate_skill_markdown, generate_skill_references
from work_qualification_support import qualified_work_config


def test_generated_workflow_keeps_receipts_optional_for_routine_work():
    workflow = generate_skill_references(qualified_work_config())["workflows.md"]
    assert "routine local work does not need a model benchmark, formal task contract" in workflow.casefold()


def test_generated_guidance_keeps_bounded_work_available_without_qualification_rituals():
    cfg = qualified_work_config()
    skill = generate_skill_markdown(cfg)
    workflow = generate_skill_references(cfg)["workflows.md"]
    tools = generate_skill_references(cfg)["tools.md"]
    for guidance in (skill, workflow):
        assert "current qualified bounded-work route" not in guidance
        assert "high or max hardware profile" not in guidance
    assert "primary agent" in skill
    assert "for matching bounded delegated implementation" in skill
    assert "exact paths" in skill
    assert "optional command allowlists" in skill
    work_line = next(line for line in tools.splitlines() if line.startswith("- `local_ai_work`:"))
    assert "paths may narrow" in work_line and "commands are optional" in work_line


def test_workflow_prefers_matching_bounded_hub_evidence():
    workflow = generate_skill_references(qualified_work_config())["workflows.md"]
    assert "Use matching Hub indexed or source evidence first" in workflow
    assert "Hub-first routes for matching operations" in workflow
    assert "native subagent ownership does not replace these calls" not in workflow
