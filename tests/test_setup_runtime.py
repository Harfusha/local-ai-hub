from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

from tools import setup_runtime
from tools.update_transaction import installation_update_lock, update_recovery_path


@pytest.fixture
def installed_runtime(tmp_path: Path):
    install = tmp_path / "managed hub"
    runtime = install / ".venv"
    python = runtime / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    python.parent.mkdir(parents=True)
    python.write_text("previous interpreter", encoding="utf-8")
    python.chmod(0o755)
    (runtime / "pyvenv.cfg").write_text(
        f"version = {sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}\n",
        encoding="utf-8",
    )
    (runtime / "package.py").write_text("previous dependency", encoding="utf-8")
    (install / "state").mkdir()
    (install / "state/user.db").write_text("user data", encoding="utf-8")
    return install


def test_failed_dependency_upgrade_restores_original_and_preserves_candidate(installed_runtime):
    transaction = setup_runtime.SetupRuntimeTransaction(installed_runtime)
    transaction.prepare()
    (transaction.venv / "package.py").write_text("broken upgrade", encoding="utf-8")
    (transaction.venv / "new-package.py").write_text("partially installed", encoding="utf-8")

    restored, detail = transaction.rollback()

    assert restored, detail
    assert (transaction.venv / "package.py").read_text() == "previous dependency"
    assert not (transaction.venv / "new-package.py").exists()
    assert (transaction.failed / "package.py").read_text() == "broken upgrade"
    assert (installed_runtime / "state/user.db").read_text() == "user data"
    assert transaction.recovery.is_dir()
    assert transaction.rollback()[0] is True
    assert transaction.cleanup()[0] is True
    assert transaction.cleanup()[0] is True
    assert not transaction.recovery.exists()


@pytest.mark.parametrize("failure", [OSError("disk full"), KeyboardInterrupt()])
def test_interrupted_runtime_copy_keeps_original_and_blocks_a_second_installer(installed_runtime, monkeypatch, failure):
    transaction = setup_runtime.SetupRuntimeTransaction(installed_runtime)

    def partial_copy(source, target, **kwargs):
        Path(target).mkdir()
        (Path(target) / "incomplete.txt").write_text("partial copy", encoding="utf-8")
        raise failure

    monkeypatch.setattr(setup_runtime.shutil, "copytree", partial_copy)
    with pytest.raises(type(failure)):
        transaction.prepare()

    assert (transaction.backup / "package.py").read_text() == "previous dependency"
    assert json.loads((transaction.recovery / "update.json").read_text())["operation"] == "source_setup"
    with pytest.raises(RuntimeError, match="requires recovery"):
        with installation_update_lock(installed_runtime):
            pytest.fail("interrupted preparation must block a second installer")
    assert transaction.rollback()[0] is True
    assert (transaction.venv / "package.py").read_text() == "previous dependency"
    assert (transaction.failed / "incomplete.txt").read_text() == "partial copy"
    assert transaction.cleanup()[0] is True


def test_failed_fresh_install_restores_absence_of_runtime(tmp_path):
    transaction = setup_runtime.SetupRuntimeTransaction(tmp_path / "new install")
    transaction.prepare()
    transaction.venv.mkdir(parents=True)
    (transaction.venv / "partial.py").write_text("failed pip", encoding="utf-8")

    restored, detail = transaction.rollback()

    assert restored, detail
    assert not transaction.venv.exists()
    assert (transaction.failed / "partial.py").read_text() == "failed pip"
    assert transaction.cleanup()[0] is True


def test_restore_failure_retains_both_runtimes_and_can_be_retried(installed_runtime, monkeypatch):
    transaction = setup_runtime.SetupRuntimeTransaction(installed_runtime)
    transaction.prepare()
    (transaction.venv / "package.py").write_text("candidate", encoding="utf-8")
    replace = os.replace

    def fail_restore(source, target):
        if Path(source) == transaction.backup:
            raise PermissionError("runtime file is still open")
        return replace(source, target)

    with monkeypatch.context() as patch:
        patch.setattr(setup_runtime.os, "replace", fail_restore)
        restored, detail = transaction.rollback()

    assert restored is False
    assert "still open" in detail
    assert (transaction.backup / "package.py").read_text() == "previous dependency"
    assert (transaction.failed / "package.py").read_text() == "candidate"
    assert transaction.cleanup()[0] is False
    assert transaction.rollback()[0] is True
    assert (transaction.venv / "package.py").read_text() == "previous dependency"
    assert transaction.cleanup()[0] is True


def test_failed_initial_rename_keeps_previous_runtime(installed_runtime, monkeypatch):
    transaction = setup_runtime.SetupRuntimeTransaction(installed_runtime)
    replace = os.replace

    def fail_runtime_move(source, target):
        if Path(source) == transaction.venv:
            raise PermissionError("cannot move runtime")
        return replace(source, target)

    monkeypatch.setattr(setup_runtime.os, "replace", fail_runtime_move)
    with pytest.raises(PermissionError, match="cannot move"):
        transaction.prepare()
    assert transaction.rollback()[0] is True
    assert (transaction.venv / "package.py").read_text() == "previous dependency"
    assert transaction.cleanup()[0] is True


def test_successful_commit_keeps_new_dependencies_and_removes_old_backup(installed_runtime):
    transaction = setup_runtime.SetupRuntimeTransaction(installed_runtime)
    transaction.prepare()
    (transaction.venv / "package.py").write_text("upgraded dependency", encoding="utf-8")
    assert transaction.cleanup()[0] is False
    assert (transaction.backup / "package.py").read_text() == "previous dependency"

    accepted, detail = transaction.commit()

    assert accepted, detail
    assert (transaction.venv / "package.py").read_text() == "upgraded dependency"
    assert not transaction.recovery.exists()
    assert transaction.rollback()[0] is False


def test_committed_cleanup_failure_is_reported_without_rolling_runtime_back(installed_runtime, monkeypatch):
    transaction = setup_runtime.SetupRuntimeTransaction(installed_runtime)
    transaction.prepare()
    (transaction.venv / "package.py").write_text("accepted dependency", encoding="utf-8")

    def fail_cleanup(path):
        raise PermissionError("backup is in use")

    with monkeypatch.context() as patch:
        patch.setattr(setup_runtime.shutil, "rmtree", fail_cleanup)
        cleaned, detail = transaction.commit()

    assert cleaned is False
    assert "backup is in use" in detail
    assert json.loads((transaction.recovery / "update.json").read_text())["status"] == "committed"
    assert transaction.rollback()[0] is False
    assert (transaction.venv / "package.py").read_text() == "accepted dependency"
    assert transaction.cleanup()[0] is True


@pytest.mark.parametrize("attribute", ["prefix", "executable"])
def test_installer_cannot_replace_the_python_it_is_running_in(installed_runtime, monkeypatch, attribute):
    transaction = setup_runtime.SetupRuntimeTransaction(installed_runtime)
    value = transaction.venv if attribute == "prefix" else transaction.venv / "bin/python"
    monkeypatch.setattr(setup_runtime.sys, attribute, str(value))

    with pytest.raises(ValueError, match="external Python"):
        transaction.prepare()

    assert not transaction.recovery.exists()
    assert (transaction.venv / "package.py").read_text() == "previous dependency"


def test_existing_recovery_is_preserved(installed_runtime):
    recovery = update_recovery_path(installed_runtime)
    recovery.mkdir()
    (recovery / "evidence.txt").write_text("previous attempt", encoding="utf-8")
    transaction = setup_runtime.SetupRuntimeTransaction(installed_runtime)
    with pytest.raises(RuntimeError, match="previous update"):
        transaction.prepare()
    assert transaction.rollback()[0] is True
    assert transaction.cleanup()[0] is True
    assert (recovery / "evidence.txt").read_text() == "previous attempt"
    assert (transaction.venv / "package.py").read_text() == "previous dependency"


def _symlink(source: Path, target: Path, *, directory: bool = False) -> None:
    try:
        source.symlink_to(target, target_is_directory=directory)
    except OSError as exc:
        pytest.skip(f"symlinks unavailable on this host: {exc}")


def test_linked_runtime_is_refused_without_touching_external_files(tmp_path):
    external = tmp_path / "external"
    external.mkdir()
    (external / "keep.txt").write_text("external", encoding="utf-8")
    install = tmp_path / "install"
    install.mkdir()
    _symlink(install / ".venv", external, directory=True)
    transaction = setup_runtime.SetupRuntimeTransaction(install)

    with pytest.raises(ValueError, match="linked"):
        transaction.prepare()

    assert (external / "keep.txt").read_text() == "external"
    assert not transaction.recovery.exists()


def test_opt_out_does_not_duplicate_reusable_runtime(installed_runtime, monkeypatch):
    monkeypatch.setattr(setup_runtime, "_can_reuse_runtime", lambda *_: True)
    transaction = setup_runtime.SetupRuntimeTransaction(installed_runtime, copy_reusable_runtime=False)

    transaction.prepare()

    assert transaction.backup.is_dir()
    assert not transaction.venv.exists()
    assert transaction.rollback()[0] is True
    assert transaction.venv.is_dir()
    assert transaction.cleanup()[0] is True


def test_normal_posix_venv_python_link_survives_copy_and_rollback(installed_runtime):
    if os.name == "nt":
        pytest.skip("stdlib POSIX venv interpreter symlinks")
    transaction = setup_runtime.SetupRuntimeTransaction(installed_runtime)
    python = transaction.venv / "bin/python"
    python.unlink()
    executable = Path(sys.executable).resolve()
    _symlink(python, executable)
    with (transaction.venv / "pyvenv.cfg").open("a", encoding="utf-8") as stream:
        stream.write(f"executable = {executable}\n")

    transaction.prepare()
    assert python.is_symlink()
    assert transaction.rollback()[0] is True
    assert python.is_symlink()
    assert python.resolve() == executable
    assert transaction.cleanup()[0] is True
    assert executable.is_file()


def test_unexpected_python_link_is_refused(installed_runtime, tmp_path):
    transaction = setup_runtime.SetupRuntimeTransaction(installed_runtime)
    python = transaction.venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    python.unlink()
    external = tmp_path / "unrecorded-python"
    external.write_text("external interpreter", encoding="utf-8")
    _symlink(python, external)

    with pytest.raises(ValueError, match="unexpected Python link"):
        transaction.prepare()
    assert not transaction.recovery.exists()
    assert external.read_text() == "external interpreter"


def test_missing_original_backup_never_discards_candidate(installed_runtime):
    transaction = setup_runtime.SetupRuntimeTransaction(installed_runtime)
    transaction.prepare()
    preserved = transaction.recovery / "manually-moved-original"
    transaction.backup.rename(preserved)
    (transaction.venv / "package.py").write_text("candidate", encoding="utf-8")

    restored, detail = transaction.rollback()

    assert restored is False
    assert "backup is missing" in detail
    assert (transaction.venv / "package.py").read_text() == "candidate"
    assert (preserved / "package.py").read_text() == "previous dependency"
    assert transaction.cleanup()[0] is False


def test_runtime_rollback_does_not_follow_a_replaced_recovery_path(installed_runtime, tmp_path):
    transaction = setup_runtime.SetupRuntimeTransaction(installed_runtime)
    transaction.prepare()
    saved = tmp_path / "saved recovery"
    transaction.recovery.rename(saved)
    external = tmp_path / "external"
    external.mkdir()
    (external / "keep.txt").write_text("keep", encoding="utf-8")
    _symlink(transaction.recovery, external, directory=True)

    restored, detail = transaction.rollback()

    assert restored is False
    assert "missing, replaced or linked" in detail
    assert (external / "keep.txt").read_text() == "keep"
    assert (saved / ".venv/package.py").read_text() == "previous dependency"


def test_cleanup_preserves_external_directory_link_targets(installed_runtime, tmp_path):
    external = tmp_path / "external cache"
    external.mkdir()
    (external / "keep.txt").write_text("external data", encoding="utf-8")
    transaction = setup_runtime.SetupRuntimeTransaction(installed_runtime)
    _symlink(transaction.venv / "cache", external, directory=True)

    transaction.prepare()
    assert transaction.commit()[0] is True
    assert transaction.commit()[0] is True

    assert (external / "keep.txt").read_text() == "external data"
    assert (transaction.venv / "cache").is_symlink()


def test_changed_restored_runtime_keeps_recovery_evidence(installed_runtime, tmp_path):
    transaction = setup_runtime.SetupRuntimeTransaction(installed_runtime)
    transaction.prepare()
    assert transaction.rollback()[0] is True
    transaction.venv.rename(tmp_path / "relocated runtime")

    assert transaction.rollback()[0] is False
    assert transaction.cleanup()[0] is False
    assert transaction.recovery.exists()


def test_minor_version_upgrade_rebuilds_runtime_without_deleting_hub_state(installed_runtime):
    transaction = setup_runtime.SetupRuntimeTransaction(installed_runtime)
    metadata = transaction.venv / "pyvenv.cfg"
    old_version = f"{sys.version_info.major}.{sys.version_info.minor - 1}.12"
    metadata.write_text(f"version = {old_version}\n", encoding="utf-8")

    transaction.prepare()

    assert not transaction.venv.exists(), "setup must create the venv using the current Python"
    assert (transaction.backup / "pyvenv.cfg").read_text() == f"version = {old_version}\n"
    assert (transaction.backup / "package.py").read_text() == "previous dependency"
    assert (installed_runtime / "state/user.db").read_text() == "user data"
    transaction.venv.mkdir()
    (transaction.venv / "package.py").write_text("new compatible dependency", encoding="utf-8")
    assert transaction.commit()[0] is True
    assert (transaction.venv / "package.py").read_text() == "new compatible dependency"
    assert (installed_runtime / "state/user.db").read_text() == "user data"


def test_failed_rebuild_restores_original_python_version_and_packages(installed_runtime):
    transaction = setup_runtime.SetupRuntimeTransaction(installed_runtime)
    metadata = transaction.venv / "pyvenv.cfg"
    old_config = f"version = {sys.version_info.major}.{sys.version_info.minor - 1}.9\n"
    metadata.write_text(old_config, encoding="utf-8")
    transaction.prepare()
    assert not transaction.venv.exists()
    transaction.venv.mkdir()
    (transaction.venv / "partial-package.py").write_text("failed rebuild", encoding="utf-8")

    restored, detail = transaction.rollback()

    assert restored, detail
    assert metadata.read_text() == old_config
    assert (transaction.venv / "package.py").read_text() == "previous dependency"
    assert not (transaction.venv / "partial-package.py").exists()
    assert (transaction.failed / "partial-package.py").read_text() == "failed rebuild"
    assert transaction.cleanup()[0] is True


def test_same_python_minor_reuses_existing_packages_across_patch_versions(installed_runtime):
    transaction = setup_runtime.SetupRuntimeTransaction(installed_runtime)
    metadata = transaction.venv / "pyvenv.cfg"
    recorded_version = f"version = {sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro + 1}\n"
    metadata.write_text(recorded_version, encoding="utf-8")

    transaction.prepare()

    assert (transaction.venv / "package.py").read_text() == "previous dependency"
    assert metadata.read_text() == recorded_version
    (transaction.venv / "package.py").write_text("candidate dependency", encoding="utf-8")
    assert (transaction.backup / "package.py").read_text() == "previous dependency"
    assert transaction.rollback()[0] is True
    assert (transaction.venv / "package.py").read_text() == "previous dependency"
    assert transaction.cleanup()[0] is True


@pytest.mark.parametrize("metadata_content", [None, "version = unknown\n", "version = 3.12.0\nversion = 3.12.1\n"])
def test_missing_or_invalid_runtime_metadata_is_repaired_without_discarding_backup(installed_runtime, metadata_content):
    transaction = setup_runtime.SetupRuntimeTransaction(installed_runtime)
    metadata = transaction.venv / "pyvenv.cfg"
    if metadata_content is None:
        metadata.unlink()
    else:
        metadata.write_text(metadata_content, encoding="utf-8")

    transaction.prepare()

    assert not transaction.venv.exists()
    assert (transaction.backup / "package.py").read_text() == "previous dependency"
    assert (installed_runtime / "state/user.db").read_text() == "user data"
    assert transaction.rollback()[0] is True
    assert (transaction.venv / "package.py").read_text() == "previous dependency"
    if metadata_content is None:
        assert not metadata.exists()
    else:
        assert metadata.read_text() == metadata_content
    assert transaction.cleanup()[0] is True


def test_missing_runtime_interpreter_forces_rebuild(installed_runtime):
    transaction = setup_runtime.SetupRuntimeTransaction(installed_runtime)
    python = transaction.venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    python.unlink()

    transaction.prepare()

    assert not transaction.venv.exists()
    assert (transaction.backup / "package.py").read_text() == "previous dependency"
    assert transaction.rollback()[0] is True
    assert not python.exists()
    assert transaction.cleanup()[0] is True


@pytest.mark.skipif(os.name == "nt", reason="POSIX executable permissions")
def test_non_executable_runtime_interpreter_forces_rebuild(installed_runtime):
    transaction = setup_runtime.SetupRuntimeTransaction(installed_runtime)
    python = transaction.venv / "bin/python"
    python.chmod(0o644)

    transaction.prepare()

    assert not transaction.venv.exists()
    assert transaction.rollback()[0] is True
    assert not os.access(python, os.X_OK)
    assert transaction.cleanup()[0] is True


def test_linked_runtime_metadata_is_refused_before_any_rebuild(installed_runtime, tmp_path):
    transaction = setup_runtime.SetupRuntimeTransaction(installed_runtime)
    metadata = transaction.venv / "pyvenv.cfg"
    outside = tmp_path / "external.cfg"
    metadata.rename(outside)
    _symlink(metadata, outside)

    with pytest.raises(ValueError, match="runtime metadata contains a link"):
        transaction.prepare()

    assert not transaction.recovery.exists()
    assert outside.is_file()
    assert (transaction.venv / "package.py").read_text() == "previous dependency"
