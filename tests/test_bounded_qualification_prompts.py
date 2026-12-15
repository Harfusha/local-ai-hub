from pathlib import Path
import tomllib

from local_ai_hub.generator import generate_skill_references
from work_qualification_support import qualified_work_config


ROOT = Path(__file__).resolve().parents[1]
QUALIFIED_WORK_CONFIG = qualified_work_config()


def test_install_update_prompts_link_current_bounded_work_guidance():
    for name in ("INSTALL_PROMPT.md", "UPDATE_PROMPT.md"):
        prompt = (ROOT / "docs" / name).read_text(encoding="utf-8")
        assert "(MODEL_CAPABILITIES.md)" in prompt
        assert "(VERIFIED_EXECUTION.md)" in prompt

    defaults = tomllib.loads((ROOT / "defaults.toml").read_text(encoding="utf-8"))
    assert defaults["work_orchestrator"]["tool_exploration"]["enabled"] is False
    workflow = generate_skill_references(QUALIFIED_WORK_CONFIG)["workflows.md"]
    for required in (
        '`local_ai_work(action="submit", mode="bounded")`',
        "absolute root and task",
        "`allowed_paths` is optional and can narrow work further",
        "Provide `approved_commands` only when the worker needs to run commands",
        "Routine local work does not need a model benchmark",
    ):
        assert required in workflow
    assert "high` or `max" not in workflow
    assert "qualified bounded-work route" not in workflow


def test_generated_bounded_workflow_keeps_real_scope_and_publication_limits():
    workflow = generate_skill_references(QUALIFIED_WORK_CONFIG)["workflows.md"]
    for required in (
        "absolute root and task",
        "`allowed_paths` is optional",
        "`approved_commands`",
        "command results",
        "Network access and Git publication stay disabled",
    ):
        assert required in workflow

    verified = (ROOT / "docs" / "VERIFIED_EXECUTION.md").read_text(encoding="utf-8")
    assert "scope, owner/revision/mutation freshness" in verified
