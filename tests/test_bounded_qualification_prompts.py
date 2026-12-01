from pathlib import Path
import tomllib

from local_ai_hub.generator import generate_skill_references


ROOT = Path(__file__).resolve().parents[1]
QUALIFIED_WORK_CONFIG = {
    "ollama": {"enabled": True},
    "hardware": {"profile": "high"},
    "features": {"bounded_local_work": True},
}


def test_install_update_prompts_link_qualified_bounded_work_guidance():
    for name in ("INSTALL_PROMPT.md", "UPDATE_PROMPT.md"):
        prompt = (ROOT / "docs" / name).read_text(encoding="utf-8")
        assert "(MODEL_CAPABILITIES.md)" in prompt
        assert "(VERIFIED_EXECUTION.md)" in prompt

    defaults = tomllib.loads((ROOT / "defaults.toml").read_text(encoding="utf-8"))
    assert defaults["work_orchestrator"]["tool_exploration"]["enabled"] is False
    workflow = generate_skill_references(QUALIFIED_WORK_CONFIG)["workflows.md"]
    for required in (
        "the user explicitly requests closed delegation",
        "profile `high` or `max`",
        "task/model quality has been evaluated",
        "`allowed_paths`",
        "`approved_commands`",
        "the primary agent checks the diff, actual test results and integration",
        "`local_exploration_status`",
        "It is not task completion or model qualification",
    ):
        assert required in workflow


def test_generated_bounded_workflow_requires_review_before_receipt_acceptance():
    workflow = generate_skill_references(QUALIFIED_WORK_CONFIG)["workflows.md"]
    for required in (
        '`receipt_status="recorded_unmapped"`',
        "awaiting primary-agent review and mapping",
        "not task completion",
        "older mutation generations stale",
        "`uncertain_verification_receipts` require reconciliation, not acceptance",
        "Independently inspect the workspace and actual tests",
    ):
        assert required in workflow

    verified = (ROOT / "docs" / "VERIFIED_EXECUTION.md").read_text(encoding="utf-8")
    assert "scope, owner/revision/mutation freshness" in verified
