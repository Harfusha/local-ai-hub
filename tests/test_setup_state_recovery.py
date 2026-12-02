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

    def fail_restore(*_args):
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

    def fail_restore(*_args):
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
