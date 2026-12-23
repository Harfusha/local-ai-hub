"""Exercise interruption and late setup failures with real local state trees."""

from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from local_ai_hub.state_lifecycle import CURRENT_STATE_VERSION, read_state_version
from tests.test_state_migration_registry import _state_with_v6_agent_schema
from tools import agent_state_migration, setup, state_migrations


def _contents(root: Path) -> dict[str, bytes]:
    return {path.relative_to(root).as_posix(): path.read_bytes() for path in root.rglob("*") if path.is_file()}


def _state_snapshot(root: Path) -> dict[str, bytes | tuple[str, ...]]:
    result: dict[str, bytes | tuple[str, ...]] = {}
    for path in root.rglob("*"):
        if not path.is_file():
            continue
        key = path.relative_to(root).as_posix()
        content = path.read_bytes()
        if content.startswith(b"SQLite format 3\x00"):
            with closing(sqlite3.connect(path)) as connection:
                result[key] = tuple(connection.iterdump())
        else:
            result[key] = content
    return result


@pytest.mark.parametrize("interrupt_at", ["before_publication", "after_original_rename", "after_publication"])
def test_state_publication_interrupt_restores_original_before_propagating(tmp_path, monkeypatch, interrupt_at):
    state = tmp_path / "state"
    _state_with_v6_agent_schema(state)
    original = _contents(state)
    replace = state_migrations.os.replace

    def interrupt(source, target):
        source, target = Path(source), Path(target)
        publishing = source.name == "work" and source.parent.name.startswith(".state.migration-") and target == state
        moving_original = source == state and target.name.startswith(".state.pre-migration-")
        if interrupt_at == "before_publication" and publishing:
            raise KeyboardInterrupt("injected publication cancellation")
        replace(source, target)
        if (interrupt_at == "after_original_rename" and moving_original) or (
            interrupt_at == "after_publication" and publishing
        ):
            raise KeyboardInterrupt("injected publication cancellation")

    monkeypatch.setattr(state_migrations.os, "replace", interrupt)
    with pytest.raises(KeyboardInterrupt, match="injected publication cancellation"):
        state_migrations.run_state_migrations(state)

    assert _contents(state) == original
    assert read_state_version(state) == 6
    backup, = tmp_path.glob("state.backup-v6-*")
    assert state_migrations._verify_backup_manifest(backup)["source_version"] == 6
    assert not list(tmp_path.glob(".state.pre-migration-*"))
    assert not list(tmp_path.glob(".state.migration-*"))


@pytest.mark.parametrize("restore_error", [OSError, KeyboardInterrupt])
def test_failed_interrupt_recovery_retains_original_swap_backup_and_stage(tmp_path, monkeypatch, restore_error):
    state = tmp_path / "state"
    _state_with_v6_agent_schema(state)
    original = _contents(state)
    replace = state_migrations.os.replace

    def interrupt_and_refuse_restore(source, target):
        source, target = Path(source), Path(target)
        if source.name == "work" and source.parent.name.startswith(".state.migration-") and target == state:
            raise KeyboardInterrupt("injected publication cancellation")
        if source.name.startswith(".state.pre-migration-") and target == state:
            raise restore_error("injected restore failure")
        replace(source, target)

    monkeypatch.setattr(state_migrations.os, "replace", interrupt_and_refuse_restore)
    with pytest.raises(state_migrations.StateMigrationError, match="original could not be restored") as failure:
        state_migrations.run_state_migrations(state)

    assert failure.value.original_state_restored is False
    assert not state.exists()
    swap, = tmp_path.glob(".state.pre-migration-*")
    assert _contents(swap) == original
    assert str(swap) in str(failure.value)
    assert state_migrations._verify_backup_manifest(failure.value.backup_path)["source_version"] == 6
    stage, = tmp_path.glob(".state.migration-*")
    assert read_state_version(stage / "work") == CURRENT_STATE_VERSION


@pytest.mark.parametrize("cleanup_directory", [".state.pre-migration-", ".state.migration-"])
def test_interrupt_during_cleanup_restores_verified_original(tmp_path, monkeypatch, cleanup_directory):
    state = tmp_path / "state"
    _state_with_v6_agent_schema(state)
    original = _state_snapshot(state)
    rmtree = state_migrations.shutil.rmtree

    def interrupt_cleanup(path, *args, **kwargs):
        if Path(path).name.startswith(cleanup_directory):
            # Even an interruption after the old swap has disappeared must not
            # leave newer state behind when the caller rolls back older code.
            rmtree(path, *args, **kwargs)
            raise KeyboardInterrupt("injected cleanup cancellation")
        return rmtree(path, *args, **kwargs)

    monkeypatch.setattr(state_migrations.shutil, "rmtree", interrupt_cleanup)
    with pytest.raises(KeyboardInterrupt, match="injected cleanup cancellation"):
        state_migrations.run_state_migrations(state)

    assert read_state_version(state) == 6
    assert _state_snapshot(state) == original
    failed, = tmp_path.glob(".state.failed-update-*")
    assert read_state_version(failed) == CURRENT_STATE_VERSION
    backup, = tmp_path.glob("state.backup-v6-*")
    assert state_migrations._verify_backup_manifest(backup)["source_version"] == 6


def test_failed_cleanup_recovery_reports_original_state_unconfirmed(tmp_path, monkeypatch):
    state = tmp_path / "state"
    _state_with_v6_agent_schema(state)
    rmtree = state_migrations.shutil.rmtree

    def interrupt_cleanup(path, *args, **kwargs):
        if Path(path).name.startswith(".state.pre-migration-"):
            rmtree(path, *args, **kwargs)
            raise KeyboardInterrupt("injected cleanup cancellation")
        return rmtree(path, *args, **kwargs)

    def fail_restore(*_args, **_kwargs):
        raise OSError("backup restoration unavailable")

    monkeypatch.setattr(state_migrations.shutil, "rmtree", interrupt_cleanup)
    monkeypatch.setattr(state_migrations, "restore_state_backup", fail_restore)
    with pytest.raises(state_migrations.StateMigrationError, match="original could not be restored") as failure:
        state_migrations.run_state_migrations(state)

    assert failure.value.original_state_restored is False
    assert read_state_version(state) == CURRENT_STATE_VERSION
    assert state_migrations._verify_backup_manifest(failure.value.backup_path)["source_version"] == 6
    assert len(list(tmp_path.glob(".state.migration-*"))) == 1


@pytest.mark.parametrize("race_at", ["during_conversion", "after_original_rename"])
def test_race_failure_confirms_newer_original_is_preserved_instead_of_replaying_backup(tmp_path, monkeypatch, race_at):
    state = tmp_path / "state"
    _state_with_v6_agent_schema(state)
    replace = state_migrations.os.replace

    def race_on_rename(source, target):
        replace(source, target)
        if Path(source) == state and Path(target).name.startswith(".state.pre-migration-"):
            (Path(target) / "newer-state.json").write_text('{"newer":true}', encoding="utf-8")

    def conversion(staged):
        (staged / "candidate.json").write_text("{}", encoding="utf-8")
        if race_at == "during_conversion":
            (state / "newer-state.json").write_text('{"newer":true}', encoding="utf-8")

    if race_at == "after_original_rename":
        monkeypatch.setattr(state_migrations.os, "replace", race_on_rename)

    with pytest.raises(state_migrations.StateMigrationError, match="state changed") as failure:
        state_migrations._apply_staged_state_change(state, 6, conversion)

    assert failure.value.original_state_restored is True
    assert read_state_version(state) == 6
    assert (state / "newer-state.json").read_text() == '{"newer":true}'
    assert not (state / "candidate.json").exists()
    assert not (failure.value.backup_path / "newer-state.json").exists()


@pytest.mark.parametrize("projection_error", [RuntimeError, KeyboardInterrupt])
def test_source_setup_restores_v6_state_when_post_schema_projection_fails(tmp_path, monkeypatch, projection_error):
    state = tmp_path / "state"
    _state_with_v6_agent_schema(state)
    operator_file = state / "operator.json"
    operator_file.write_text('{"preserve":true}', encoding="utf-8")
    original = _state_snapshot(state)
    source = tmp_path / "source"
    source.mkdir()
    (source / "pyproject.toml").write_text('[project]\nversion = "8.2.1"\n', encoding="utf-8")
    observed_versions = []

    def fail_projection(path):
        observed_versions.append(read_state_version(path))
        (path / "operator.json").write_text('{"partial":"conversion"}', encoding="utf-8")
        raise projection_error("injected projection failure")

    monkeypatch.setattr(setup, "SOURCE_ROOT", source)
    monkeypatch.setattr(agent_state_migration, "migrate_project_projection_ownership_on_update", fail_projection)
    monkeypatch.setattr(setup, "apply_embedding_reset", lambda *_args, **_kwargs: pytest.fail("must stop after projection failure"))

    with pytest.raises(projection_error, match="injected projection failure"):
        setup.migrate_release_state(state, config={})

    assert observed_versions == [CURRENT_STATE_VERSION]
    assert read_state_version(state) == 6
    assert _state_snapshot(state) == original
    backup, = tmp_path.glob("state.backup-v6-*")
    assert state_migrations._verify_backup_manifest(backup)["source_version"] == 6
    failed, = tmp_path.glob(".state.failed-update-*")
    assert read_state_version(failed) == CURRENT_STATE_VERSION
    assert (failed / "operator.json").read_text() == '{"partial":"conversion"}'


@pytest.mark.parametrize("restore_error", [OSError, KeyboardInterrupt])
def test_source_setup_reports_unconfirmed_projection_recovery_even_at_same_schema(
    tmp_path, monkeypatch, restore_error,
):
    state = tmp_path / "state"
    state_migrations.run_state_migrations(state)
    (state / "operator.json").write_text("original operator state", encoding="utf-8")
    source = tmp_path / "source"
    source.mkdir()
    (source / "pyproject.toml").write_text('[project]\nversion = "8.2.1"\n', encoding="utf-8")

    def fail_projection(path):
        assert read_state_version(path) == CURRENT_STATE_VERSION
        (path / "operator.json").write_text("partial projection", encoding="utf-8")
        raise RuntimeError("projection conversion failed")

    def fail_restore(*_args, **_kwargs):
        raise restore_error("original state restoration unavailable")

    monkeypatch.setattr(setup, "SOURCE_ROOT", source)
    monkeypatch.setattr(agent_state_migration, "migrate_project_projection_ownership_on_update", fail_projection)
    monkeypatch.setattr(setup._state_migrations_module, "restore_state_backup", fail_restore)

    with pytest.raises(setup._state_migrations_module.StateMigrationError) as failure:
        setup.migrate_release_state(state, config={})

    assert failure.value.original_state_restored is False
    assert "projection conversion failed" in str(failure.value)
    assert "original state restoration unavailable" in str(failure.value)
    assert str(failure.value.backup_path) in str(failure.value)
    assert state_migrations._verify_backup_manifest(failure.value.backup_path)["source_version"] == CURRENT_STATE_VERSION
    assert (failure.value.backup_path / "operator.json").read_text() == "original operator state"
    assert read_state_version(state) == CURRENT_STATE_VERSION
    assert (state / "operator.json").read_text() == "partial projection"


def test_source_setup_reports_unverified_partial_conversion_with_backups_disabled(tmp_path, monkeypatch):
    state = tmp_path / "state"
    state_migrations.run_state_migrations(state)
    operator_file = state / "operator.json"
    operator_file.write_text("original operator state", encoding="utf-8")
    source = tmp_path / "source"
    source.mkdir()

    def fail_projection(path):
        assert read_state_version(path) == CURRENT_STATE_VERSION
        operator_file.write_text("partial conversion", encoding="utf-8")
        raise RuntimeError("projection conversion failed")

    monkeypatch.setattr(setup, "SOURCE_ROOT", source)
    monkeypatch.setattr(agent_state_migration, "migrate_project_projection_ownership_on_update", fail_projection)

    with pytest.raises(RuntimeError, match="previous state recovery cannot be verified.*backup"):
        setup.migrate_release_state(state, config={}, create_backup=False)

    assert operator_file.read_text(encoding="utf-8") == "partial conversion"
    assert not list(tmp_path.glob("state.backup-*"))


def test_migration_backup_setting_is_opt_out_and_defaults_safe(tmp_path, monkeypatch):
    seen = []
    monkeypatch.setattr(setup, "SOURCE_ROOT", tmp_path)
    (tmp_path / "pyproject.toml").write_text('[project]\nversion = "8.2.1"\n', encoding="utf-8")
    monkeypatch.setattr(setup, "run_state_migrations", lambda state, **kwargs: seen.append(kwargs) or {"status": "ok"})
    monkeypatch.setattr(setup, "apply_embedding_reset", lambda *args, **kwargs: {"status": "skipped"})

    setup.migrate_release_state(tmp_path / "state-default", config={})
    setup.migrate_release_state(
        tmp_path / "state-opt-in", config={"setup": {"backup_existing_configs": True}},
    )
    setup.migrate_release_state(
        tmp_path / "state-opt-out", config={"setup": {"backup_existing_configs": False}},
    )

    assert seen[0]["create_backup"] is True and seen[0]["backup_current"] is True
    assert seen[1]["create_backup"] is True and seen[1]["backup_current"] is True
    assert seen[2]["create_backup"] is False and seen[2]["backup_current"] is False


def test_no_backup_opt_out_is_persisted_into_prepared_install_config(tmp_path, monkeypatch):
    import argparse

    install = tmp_path / "install"
    install.mkdir()
    source = tmp_path / "config.toml"
    source.write_text(
        f'[setup]\ninstall_dir = "{install.as_posix()}"\nbackup_existing_configs = true\n'
        f'[server]\nstate_dir = "{(install / "state").as_posix()}"\n'
        '[local_ai_hub]\nconfig_schema_version = 1\n',
        encoding="utf-8",
    )
    args = argparse.Namespace(
        persisted_setup_choices={}, persist_config_choices=False, no_backup_existing_state=True,
        profile=None, explicit_setup_choice_keys=set(), ollama_model=None,
    )
    monkeypatch.setattr(setup, "apply_setup_choices", lambda *_: None)
    monkeypatch.setattr(setup._setup_wizard_module, "config_fields_for_choices", lambda _keys: set())
    monkeypatch.setattr(setup, "run_config_migrations", lambda _path: None)
    with setup.prepared_setup_config(args, source, {"setup": {"install_dir": str(install), "backup_existing_configs": True}, "server": {"state_dir": str(install / "state")}}, install) as (prepared, effective):
        assert effective["setup"]["backup_existing_configs"] is False
        assert "backup_existing_configs = false" in prepared.read_text(encoding="utf-8")


def test_intermediate_migration_directories_are_gitignored():
    import subprocess

    root = Path(__file__).resolve().parents[1]
    result = subprocess.run(
        ["git", "check-ignore", "--no-index", "-v", ".state.migration-test/work", ".state.pre-migration-test/state.json"],
        cwd=root, capture_output=True, text=True, check=False,
    )
    assert result.returncode == 0
    assert ".state.migration-*/" in result.stdout
    assert ".state.pre-migration-*/" in result.stdout
