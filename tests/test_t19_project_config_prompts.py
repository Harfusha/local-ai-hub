from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def test_install_and_update_prompts_link_current_project_config_policy() -> None:
    docs = ROOT / "docs"
    for name in ("INSTALL_PROMPT.md", "UPDATE_PROMPT.md"):
        prompt = (docs / name).read_text(encoding="utf-8")
        assert "(PROJECT_CONFIGURATION.md)" in prompt
        assert "(MCP_AND_AGENTS.md)" in prompt
        assert "`tools/list` is authoritative for enabled tools, actions and input shapes" in prompt
        assert "Do not copy a static catalog" in prompt

    project = (docs / "PROJECT_CONFIGURATION.md").read_text(encoding="utf-8")
    for contract in (
        "Primary repository root `.local-ai.toml`",
        "Current worktree root `.local-ai.worktree.toml`",
        "Explicit excludes and hard boundaries beat force includes",
        "`verification_rules` table maps exact task acceptance-criterion names",
        "`required_commands` is not a built-in global switch",
        "`ProjectContext.prioritize_paths(",
        "rank the complete candidate list",
        "repository-relative",
        "matching repository revision and config digest",
        "server-derived common-directory/namespace identity",
    ):
        assert contract in project
    assert project.index("Primary repository root `.local-ai.toml`") < project.index(
        "Current worktree root `.local-ai.worktree.toml`"
    )

    http = (docs / "HTTP_API.md").read_text(encoding="utf-8")
    assert "`POST /api/context/pack`" in http
    assert "`path_hints`, `directory_hints`, `exclude_paths` and `force_include_paths` lists in adaptive mode only" in http
    assert "rejects a caller-supplied digest" in http

    config = (docs / "CONFIGURATION.md").read_text(encoding="utf-8")
    assert '`[hardware].profile = "auto"`' in config
    assert "`[code_intelligence]` controls Serena enablement" in config
