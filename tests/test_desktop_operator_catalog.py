from __future__ import annotations

from tools.desktop_operator import build_argv


def test_instruction_stage_all_agents_omits_irrelevant_repository_root(tmp_path) -> None:
    argv, _ = build_argv(
        {
            "name": "Stage compressed instructions",
            "fields": {"model": "qwen2.5-coder:7b", "all-agents": True},
            "confirmed": True,
        }
    )

    assert "--all-agents" in argv
    assert "--model=qwen2.5-coder:7b" in argv
    assert "--root=" not in " ".join(argv)


def test_instruction_stage_single_repository_keeps_explicit_root(tmp_path) -> None:
    argv, _ = build_argv(
        {
            "name": "Stage compressed instructions",
            "root": str(tmp_path),
            "fields": {"model": "qwen2.5-coder:7b", "all-agents": False},
            "confirmed": True,
        }
    )

    assert "--all-agents" not in argv
    assert f"--root={tmp_path.resolve()}" in argv
    assert "--model=qwen2.5-coder:7b" in argv
