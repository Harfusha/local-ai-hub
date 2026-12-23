from __future__ import annotations

from pathlib import Path

import pytest

from tools.auto_update import installed_version
from tools import update_transaction
from tools.update_transaction import replace_install_payload


def test_failed_upgrade_preserves_config_and_version_for_repeatable_retry(tmp_path: Path):
    source, install = tmp_path / "candidate", tmp_path / "install"
    for root in (source, install):
        for name in ("src", "skills", "tools", "plugins"):
            (root / name).mkdir(parents=True)

    old_config = "[setup]\nname = 'old'\n"
    migrated_config = "[setup]\nname = 'migrated'\n"
    old_runtime_config = "[runtime]\nname = 'old-runtime'\n"
    migrated_runtime_config = "[runtime]\nname = 'migrated-runtime'\n"
    config_source = tmp_path / "migrated.toml"
    runtime_config_source = tmp_path / "migrated.runtime.toml"
    config_source.write_text(migrated_config, encoding="utf-8")
    runtime_config_source.write_text(migrated_runtime_config, encoding="utf-8")
    (install / "config.toml").write_text(old_config, encoding="utf-8")
    (install / "config.runtime.toml").write_text(old_runtime_config, encoding="utf-8")
    (install / "pyproject.toml").write_text(
        '[project]\nname = "fixture"\nversion = "1.0.0"\n', encoding="utf-8",
    )
    (source / "pyproject.toml").write_text(
        '[project]\nname = "fixture"\nversion = "2.0.0"\n', encoding="utf-8",
    )

    failed, detail = replace_install_payload(
        source, install, config_source, ("pyproject.toml",),
        runtime_config_source=runtime_config_source,
        after_swap=lambda: (False, "fixture activation failed"),
    )

    assert not failed
    assert "fixture activation failed" in detail
    assert installed_version(install) == "1.0.0"
    assert (install / "config.toml").read_text(encoding="utf-8") == old_config
    assert (install / "config.runtime.toml").read_text(encoding="utf-8") == old_runtime_config
    assert not list(tmp_path.glob(".install.update-stage-*"))

    for _ in range(2):
        success, detail = replace_install_payload(
            source, install, config_source, ("pyproject.toml",),
            runtime_config_source=runtime_config_source,
        )
        assert success, detail
        assert installed_version(install) == "2.0.0"
        assert (install / "config.toml").read_text(encoding="utf-8") == migrated_config
        assert (install / "config.runtime.toml").read_text(encoding="utf-8") == migrated_runtime_config


@pytest.mark.parametrize(
    "interrupt_move",
    ["old-version-backup", "new-version-publish", "config-backup", "retired-file-backup"],
)
def test_interrupt_after_atomic_rename_restores_previous_version_and_config(
    tmp_path: Path, monkeypatch, interrupt_move: str,
):
    source, install = tmp_path / "candidate", tmp_path / "install"
    for root in (source, install):
        for name in ("src", "skills", "tools", "plugins"):
            (root / name).mkdir(parents=True)

    old_config = "[setup]\nname = 'old'\n"
    config_source = tmp_path / "migrated.toml"
    config_source.write_text("[setup]\nname = 'migrated'\n", encoding="utf-8")
    (install / "config.toml").write_text(old_config, encoding="utf-8")
    (install / "pyproject.toml").write_text(
        '[project]\nname = "fixture"\nversion = "1.0.0"\n', encoding="utf-8",
    )
    (source / "pyproject.toml").write_text(
        '[project]\nname = "fixture"\nversion = "2.0.0"\n', encoding="utf-8",
    )
    (install / "retired.txt").write_text("retired payload", encoding="utf-8")

    original_replace = update_transaction.os.replace
    interrupted = False

    def replace_then_interrupt(src: Path, dst: Path):
        nonlocal interrupted
        src_path, dst_path = Path(src), Path(dst)
        original_replace(src, dst)
        moved_old_version = src_path == install / "pyproject.toml" and dst_path.parent.name == "backup"
        published_new_version = src_path.parent.name == "payload" and src_path.name == "pyproject.toml"
        moved_old_config = src_path == install / "config.toml" and dst_path.parent.name == "backup"
        moved_retired_file = src_path == install / "retired.txt" and dst_path.parent.name == "backup"
        should_interrupt = {
            "old-version-backup": moved_old_version,
            "new-version-publish": published_new_version,
            "config-backup": moved_old_config,
            "retired-file-backup": moved_retired_file,
        }[interrupt_move]
        if should_interrupt and not interrupted:
            interrupted = True
            raise KeyboardInterrupt

    monkeypatch.setattr(update_transaction.os, "replace", replace_then_interrupt)
    success, detail = replace_install_payload(
        source, install, config_source, ("pyproject.toml",), retired_files=("retired.txt",),
    )

    assert interrupted
    assert not success
    assert "installation interrupted" in detail
    assert installed_version(install) == "1.0.0"
    assert (install / "config.toml").read_text(encoding="utf-8") == old_config
    assert (install / "retired.txt").read_text(encoding="utf-8") == "retired payload"
    assert not list(tmp_path.glob(".install.update-stage-*"))
