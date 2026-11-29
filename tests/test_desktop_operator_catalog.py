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


def test_memory_compaction_is_confirmed_scoped_and_bounded(tmp_path) -> None:
    import pytest

    with pytest.raises(ValueError, match="confirmation"):
        build_argv({"name": "Compact memory records", "root": str(tmp_path)})

    argv, operation = build_argv(
        {
            "name": "Compact memory records",
            "root": str(tmp_path),
            "fields": {"scope": "project", "limit": "25"},
            "confirmed": True,
        }
    )

    assert argv[:3] == ("memory", "--compact", "--no-auto-start")
    assert f"--root={tmp_path.resolve()}" in argv
    assert "--scope=project" in argv
    assert "--limit=25" in argv
    assert operation.mutation and operation.root

    with pytest.raises(ValueError, match="Invalid Optional memory scope"):
        build_argv({"name": "Compact memory records", "root": str(tmp_path),
                    "fields": {"scope": "repository"}, "confirmed": True})


def test_instruction_compression_uses_validated_staging_directory(tmp_path) -> None:
    import pytest

    staging = tmp_path / "staging"
    staging.mkdir()
    argv, _ = build_argv({
        "name": "Stage compressed instructions",
        "root": str(tmp_path),
        "fields": {"staging-dir": str(staging)},
        "confirmed": True,
    })
    assert f"--staging-dir={staging.resolve()}" in argv

    new_stage = tmp_path / "new" / "staging"
    argv, _ = build_argv({"name": "Stage compressed instructions", "root": str(tmp_path),
                          "fields": {"staging-dir": str(new_stage)}, "confirmed": True})
    assert f"--staging-dir={new_stage.resolve()}" in argv

    manifest = tmp_path / "manifest.json"
    manifest.write_text("{}", encoding="utf-8")
    with pytest.raises(ValueError, match="existing directory"):
        build_argv({"name": "Review staged instructions", "root": str(tmp_path),
                    "fields": {"manifest": str(manifest), "staging-dir": str(new_stage)}})
