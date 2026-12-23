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
    assert "for scoped implementation when useful" in skill
    assert "exact paths" in skill
    assert "optional command allowlists" in skill
    work_line = next(line for line in tools.splitlines() if line.startswith("- `local_ai_work`:"))
    assert "paths may narrow" in work_line and "commands are optional" in work_line


def test_workflow_allows_sufficient_native_evidence():
    workflow = generate_skill_references(qualified_work_config())["workflows.md"]
    assert "Use sufficient native or indexed evidence directly" in workflow
    assert "Optional Hub routes when useful" in workflow
    assert "native subagent ownership does not replace these calls" not in workflow
