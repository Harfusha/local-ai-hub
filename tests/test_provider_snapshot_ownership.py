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


def test_asset_check_ignores_installation_local_orchestrator(tmp_path, monkeypatch):
    from tools import check_provider_assets as assets

    (tmp_path / "pyproject.toml").write_text('[project]\nversion="1"\n', encoding="utf-8")
    token = tmp_path / "skills/token-economizer/SKILL.md"
    token.parent.mkdir(parents=True)
    token.write_text("token", encoding="utf-8")
    monkeypatch.setattr(assets, "expected_skills", lambda _root: {
        "local-ai-orchestrator/SKILL.md": "generated", "token-economizer/SKILL.md": "token",
    })
    monkeypatch.setattr(assets, "TOKEN_ECONOMIZER_SKILL_MD", "token")
    monkeypatch.setattr(assets, "PROVIDER_MANIFESTS", {})
    monkeypatch.setattr(assets, "CANONICAL_PROMPT_PATHS", ())
    monkeypatch.setattr(assets, "check_prompt_policies", lambda _paths: ([], []))
    assert assets.violations(tmp_path) == []
    token.write_text("stale", encoding="utf-8")
    assert len(assets.violations(tmp_path)) == 1
