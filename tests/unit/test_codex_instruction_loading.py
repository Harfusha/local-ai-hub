from __future__ import annotations

from pathlib import Path

from local_ai_hub.client_adapters.adapters.codex import CodexAdapter
from local_ai_hub.client_adapters.base import InstructionTarget
from local_ai_hub.client_adapters.instruction_engine import InstructionEngine
from local_ai_hub.repo_plan import host_adapters


def _managed_block(action: str) -> str:
    return (
        f"{host_adapters.PLANNER_BLOCK_START}\n"
        "## Local AI Hub instructions\n"
        f"- Use current MCP action: `{action}`.\n"
        f"{host_adapters.PLANNER_BLOCK_END}"
    )


def test_codex_uses_project_agents_file_and_preserves_live_mcp_tools() -> None:
    adapter = CodexAdapter()
    assert adapter.capabilities.instruction_targets == (InstructionTarget.AGENTS_MD,)

    active_tools = [
        {"name": "local_ai_repo", "inputSchema": {"type": "object"}},
        {"name": "local_ai_artifact", "inputSchema": {"type": "object"}},
    ]
    assert adapter.filter_tools(active_tools) == active_tools


def test_codex_clean_install_injects_managed_instructions(tmp_path: Path, monkeypatch) -> None:
    target = tmp_path / "AGENTS.md"
    monkeypatch.setattr(
        host_adapters, "get_managed_planner_instructions", lambda: _managed_block("local_ai_repo.search")
    )

    result = InstructionEngine("codex", repo_root=tmp_path).inject()

    assert result[str(target)] == {"success": True, "changed": True, "dry_run": False}
    content = target.read_text(encoding="utf-8")
    assert content.count(host_adapters.PLANNER_BLOCK_START) == 1
    assert "local_ai_repo.search" in content


def test_codex_update_refreshes_only_managed_instructions(tmp_path: Path, monkeypatch) -> None:
    target = tmp_path / "AGENTS.md"
    target.write_text("# User instructions\nKeep this text.\n", encoding="utf-8")
    engine = InstructionEngine("codex", repo_root=tmp_path)
    monkeypatch.setattr(
        host_adapters, "get_managed_planner_instructions", lambda: _managed_block("local_ai_repo.search")
    )
    engine.inject()

    monkeypatch.setattr(
        host_adapters, "get_managed_planner_instructions", lambda: _managed_block("local_ai_artifact.source")
    )
    updated = engine.inject()
    content = target.read_text(encoding="utf-8")

    assert updated[str(target)] == {"success": True, "changed": True, "dry_run": False}
    assert "# User instructions\nKeep this text." in content
    assert "local_ai_artifact.source" in content
    assert "local_ai_repo.search" not in content
    assert content.count(host_adapters.PLANNER_BLOCK_START) == 1
    assert engine.inject()[str(target)]["changed"] is False
