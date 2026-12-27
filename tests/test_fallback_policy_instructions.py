from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
HOST_COMMAND_POLICY = (
    "If the live schema has no action for an operation",
    "use the authorized native tool directly",
    "native fallback requires explicit `terminal=true` and `retryable=false`",
)


def test_native_fallback_policy_distinguishes_unknown_commands_and_is_synced() -> None:
    for relative_path in ("docs/INSTALL_PROMPT.md", "docs/UPDATE_PROMPT.md"):
        contents = (ROOT / relative_path).read_text(encoding="utf-8")
        assert "(MCP_AND_AGENTS.md)" in contents
        assert "Never claim that an unavailable tool ran" in contents
    project_policy = (ROOT / "AGENTS.md").read_text(encoding="utf-8")
    assert "Load the installed `local-ai-orchestrator` skill when available" in project_policy
    assert "A clone does not imply" in project_policy
    from local_ai_hub.generator import generate_skill_markdown
    skill = generate_skill_markdown({})
    for required_text in HOST_COMMAND_POLICY:
        assert required_text in skill
    for required_text in (
        "After calling an advertised Hub action, native fallback requires explicit `terminal=true` and `retryable=false`, except a bounded native read after read-only transport failure or an explicit mode rejection with `operation_not_started=true` and `outcome_unknown=false`.",
        "A transport failure without those fields permits only a bounded authorized native read for a positively read-only operation, never a repeated mutation or denial bypass.",
        "For `outcome_unknown` or `in_progress`, do independent work without polling or repeating the same operation.",
    ):
        assert required_text in skill
