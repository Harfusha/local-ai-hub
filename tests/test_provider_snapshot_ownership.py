"""Portable checks cover tracked outputs, not installation-local skill copies."""

from tools.sync_provider_docs import expected_files


def test_portable_snapshots_exclude_ignored_local_skill_copies():
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    outputs = expected_files(root)
    assert root / "skills/token-economizer/SKILL.md" in outputs
    assert root / "skills/local-ai-orchestrator/SKILL.md" not in outputs
    assert root / "skills/local-ai-orchestrator/references/tools.md" not in outputs
    assert root / "plugins/codex/local-ai-hub/skills/local-ai-orchestrator/SKILL.md" in outputs
