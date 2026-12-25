from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest


def test_installed_runtime_identity_rejects_wrong_environment_and_source(tmp_path):
    from tools.setup_runtime import validate_installed_runtime_identity

    install = tmp_path / "install"
    prefix = install / ".venv"
    prefix.mkdir(parents=True)
    module = install / "src" / "local_ai_hub" / "__init__.py"
    module.parent.mkdir(parents=True)
    module.write_text("", encoding="utf-8")
    other = tmp_path / "other"
    other.mkdir()
    wrong_module = other / "__init__.py"
    wrong_module.write_text("", encoding="utf-8")
    identity = {"prefix": str(prefix), "module": str(module), "version": "1.0"}
    validate_installed_runtime_identity(install, "1.0", identity)
    for changed in ({"prefix": str(other)}, {"module": str(wrong_module)}, {"version": "0.9"}):
        with pytest.raises(ValueError):
            validate_installed_runtime_identity(install, "1.0", {**identity, **changed})


def test_setup_runtime_probe_uses_isolated_interpreter(tmp_path, monkeypatch):
    import json
    from types import SimpleNamespace
    from tools import setup

    install = tmp_path / "install"
    prefix = install / ".venv"
    prefix.mkdir(parents=True)
    module = install / "src" / "local_ai_hub" / "__init__.py"
    module.parent.mkdir(parents=True)
    module.write_text("", encoding="utf-8")
    (install / "pyproject.toml").write_text('[project]\nversion = "1.0"\n', encoding="utf-8")
    commands = []

    def run(command, **kwargs):
        commands.append(command)
        return SimpleNamespace(stdout=json.dumps({"prefix": str(prefix), "module": str(module), "version": "1.0"}))

    monkeypatch.setattr(setup, "run", run)
    setup.verify_installed_runtime(prefix / "python", install)
    assert commands[0][1:4] == ["-I", "-B", "-X"]
    assert "-c" in commands[0]


@pytest.mark.parametrize("ready,version,install_id,source_matches,accepted", [
    (True, "1.0", "expected", True, True), (False, "1.0", "expected", True, False),
    (True, "0.9", "expected", True, False), (True, "1.0", "other", True, False),
    (True, "1.0", None, True, False), (True, "1.0", "expected", False, False),
])
def test_setup_checks_live_service_readiness_and_version(tmp_path, monkeypatch, ready, version, install_id, source_matches, accepted):
    from local_ai_hub import client
    from local_ai_hub.runtime_source_identity import package_source_fingerprint
    from tools import setup
    from types import SimpleNamespace

    (tmp_path / "pyproject.toml").write_text('[project]\nversion = "1.0"\n', encoding="utf-8")
    package = tmp_path / "src" / "local_ai_hub"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text("", encoding="utf-8")
    fingerprint = package_source_fingerprint(package)
    events = []

    class Probe:
        def __init__(self, *, config_path, auto_start):
            events.append((config_path, auto_start))

        def get(self, path, **kwargs):
            events.append((path, kwargs))
            return {"ready": ready, "version": version, "install_id": install_id,
                    "runtime_source_sha256": fingerprint if source_matches else "0" * 64}

        def close(self):
            events.append("closed")

    monkeypatch.setattr(client, "HubClient", Probe)
    monkeypatch.setattr(setup, "read_install_identity", lambda _root: SimpleNamespace(install_id="expected"))
    if accepted:
        setup.verify_service_ready(tmp_path)
    else:
        with pytest.raises(RuntimeError, match="readiness"):
            setup.verify_service_ready(tmp_path)
    assert events == [(str(tmp_path / "config.toml"), False),
                      ("/ready", {"timeout": 5, "requires_heavy_work": False}), "closed"]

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


def test_native_preprocessing_setup_independent_of_general_models_and_download_opt_out(tmp_path, monkeypatch):
    import hashlib
    from local_ai_hub.llama_cpp_runtime import MANAGED_MODEL_ASSETS, LlamaCppManagedRuntime
    from tools.setup import provision_native_preprocessing_models
    model = "qwen3.5:4b-test-fixture"
    data = b"synthetic fixture"
    digest = hashlib.sha256(data).hexdigest()
    monkeypatch.setitem(MANAGED_MODEL_ASSETS, model, ("test", "revision", "test.gguf", len(data), digest))
    root = tmp_path / "central"
    cfg = {"server": {"state_dir": str(tmp_path / "state")}, "ollama": {"enabled": False},
           "llama_cpp": {"mode": "off"}, "features": {"tasks": False, "preprocessing": True, "pull_models_during_setup": True},
           "preprocessing": {"enabled": True, "model": model, "models_dir": str(root), "cascade_enabled": False,
                             "draft_model": "not-installed"}, "background_gpu": {"enabled": False, "cpu_fallback_enabled": True}}
    calls = []
    def fake_download(url, path, sha, max_bytes, timeout):
        calls.append((url, path, sha, max_bytes))
        path.write_bytes(data)
    monkeypatch.setattr(LlamaCppManagedRuntime, "_download", staticmethod(fake_download))
    assert provision_native_preprocessing_models(cfg, skip_download=True)["skipped"] == [model]
    assert not calls and not root.exists()
    assert provision_native_preprocessing_models(cfg)["ready"] == [model]
    assert len(calls) == 1 and calls[0][1] == root / "test.gguf"
    assert provision_native_preprocessing_models(cfg)["ready"] == [model]
    assert len(calls) == 1
    assert not (tmp_path / "state" / "models").exists()
    cfg["features"]["preprocessing"] = False
    assert provision_native_preprocessing_models(cfg)["status"] == "not_selected"


def test_native_setup_never_overwrites_wrong_registered_artifact(tmp_path, monkeypatch):
    import hashlib
    from local_ai_hub.llama_cpp_runtime import MANAGED_MODEL_ASSETS, LlamaCppManagedRuntime
    from tools.setup import provision_native_preprocessing_models
    model = "qwen3.5:4b-test-fixture"
    monkeypatch.setitem(MANAGED_MODEL_ASSETS, model, ("test", "rev", "test.gguf", 4, hashlib.sha256(b"good").hexdigest()))
    root = tmp_path / "central"
    root.mkdir()
    target = root / "test.gguf"
    target.write_bytes(b"evil")
    cfg = {"server": {"state_dir": str(tmp_path)}, "ollama": {"enabled": False},
           "features": {"preprocessing": True, "pull_models_during_setup": True},
           "preprocessing": {"model": model, "models_dir": str(root), "cascade_enabled": False}}
    monkeypatch.setattr(LlamaCppManagedRuntime, "_download", staticmethod(lambda *_a, **_kw: pytest.fail("must not overwrite")))
    assert provision_native_preprocessing_models(cfg)["unavailable"] == [model]
    assert target.read_bytes() == b"evil"


def test_verified_unchanged_runtime_never_moves_or_copies_even_without_backups(installed_runtime, monkeypatch):
    runtime = installed_runtime / '.venv'
    identity = runtime.stat().st_ino
    monkeypatch.setattr(setup_runtime.shutil, 'copytree', lambda *_a, **_kw: pytest.fail('must not copy'))
    transaction = setup_runtime.SetupRuntimeTransaction(
        installed_runtime, copy_reusable_runtime=False, preserve_runtime_in_place=True,
    )
    transaction.prepare()
    assert transaction.preserved_runtime
    assert runtime.stat().st_ino == identity
    assert not transaction.backup.exists()
    assert (runtime / 'package.py').read_text() == 'previous dependency'
    assert transaction.commit()[0] is True
    assert not transaction.recovery.exists()
    assert runtime.stat().st_ino == identity


def test_verified_unchanged_runtime_rollback_preserves_same_identity(installed_runtime):
    transaction = setup_runtime.SetupRuntimeTransaction(installed_runtime, preserve_runtime_in_place=True)
    transaction.prepare()
    identity = transaction.venv.stat().st_ino
    assert transaction.rollback()[0] is True
    assert transaction.cleanup()[0] is True
    assert transaction.venv.stat().st_ino == identity
    assert not transaction.backup.exists()


def test_preserve_runtime_refuses_mismatched_interpreter(installed_runtime):
    (installed_runtime / '.venv/pyvenv.cfg').write_text('version = 1.0.0\n', encoding='utf-8')
    transaction = setup_runtime.SetupRuntimeTransaction(installed_runtime, preserve_runtime_in_place=True)
    with pytest.raises(ValueError, match='verified reusable runtime'):
        transaction.prepare()
    assert (installed_runtime / '.venv/package.py').is_file()
    assert not transaction.backup.exists()


def test_prepare_setup_runtime_verified_environment_skips_every_pip_install(installed_runtime, monkeypatch):
    from tools import setup
    calls=[]
    monkeypatch.setattr(setup,'prepare_state_migration_runtime',lambda *_:pytest.fail('must not reinstall core'))
    monkeypatch.setattr(setup,'_add_runtime_site_packages',lambda python:calls.append(('site',python)))
    monkeypatch.setattr(setup,'run',lambda cmd,**_kw:calls.append(tuple(cmd[1:])))
    monkeypatch.setattr(setup,'verify_installed_runtime',lambda python,root:calls.append(('identity',root)))
    tx=setup_runtime.SetupRuntimeTransaction(installed_runtime,copy_reusable_runtime=False,preserve_runtime_in_place=True)
    python=setup.prepare_setup_runtime(installed_runtime,tx)
    assert python==setup.venv_python(installed_runtime/'.venv')
    assert calls==[('site',python),('-m','pip','check'),('identity',installed_runtime)]
    assert tx.commit()[0] is True


def test_unchanged_manifest_dependency_repair_reuses_copy_and_only_resolves_core_group(installed_runtime, monkeypatch):
    from tools import setup
    calls=[]
    monkeypatch.setattr(setup,'prepare_state_migration_runtime',lambda *_:pytest.fail('must not rebuild a compatible repair candidate'))
    monkeypatch.setattr(setup,'_add_runtime_site_packages',lambda python:calls.append(('site',python)))
    monkeypatch.setattr(setup,'run',lambda cmd,**_kw:calls.append(tuple(cmd[1:])))
    monkeypatch.setattr(setup,'verify_installed_runtime',lambda python,root:calls.append(('identity',root)))
    tx=setup_runtime.SetupRuntimeTransaction(installed_runtime,copy_reusable_runtime=True)
    python=setup.prepare_setup_runtime(installed_runtime,tx,repair_groups=('requirements-core.txt',))
    assert tx.reused_runtime and not tx.preserved_runtime
    assert calls==[('-m','pip','install','--disable-pip-version-check','-r',str(installed_runtime/'requirements-core.txt')),
                   ('site',python),('-m','pip','check'),('identity',installed_runtime)]
    assert (tx.backup/'package.py').read_text()=='previous dependency'
    (tx.venv/'package.py').write_text('failed repair',encoding='utf-8')
    assert tx.rollback()[0] is True
    assert (tx.venv/'package.py').read_text()=='previous dependency'
    assert tx.cleanup()[0] is True


def test_preserve_runtime_rejects_replaced_directory_between_verification_and_prepare(installed_runtime):
    tx=setup_runtime.SetupRuntimeTransaction(installed_runtime,preserve_runtime_in_place=True)
    original=installed_runtime/'original-runtime'
    tx.venv.rename(original)
    setup_runtime.shutil.copytree(original,tx.venv)
    with pytest.raises(ValueError,match='verified reusable runtime'):
        tx.prepare()
    assert (original/'package.py').is_file() and (tx.venv/'package.py').is_file()


@pytest.mark.parametrize('repair_groups', [('requirements-openvino.txt',), ('requirements-ast-index.txt', 'requirements-openvino.txt')])
def test_only_stale_optional_groups_enter_resolver_before_migration(installed_runtime, monkeypatch, repair_groups):
    from tools import setup
    calls = []
    monkeypatch.setattr(setup, 'prepare_state_migration_runtime', lambda *_: pytest.fail('must not rebuild healthy core'))
    monkeypatch.setattr(setup, '_add_runtime_site_packages', lambda python: calls.append(('site', python)))
    monkeypatch.setattr(setup, 'run', lambda cmd, **_kw: calls.append(tuple(cmd[1:])))
    monkeypatch.setattr(setup, 'verify_installed_runtime', lambda python, root: calls.append(('identity', root)))
    tx = setup_runtime.SetupRuntimeTransaction(installed_runtime, copy_reusable_runtime=True)
    python = setup.prepare_setup_runtime(installed_runtime, tx, repair_groups=repair_groups)
    expected = ('-m', 'pip', 'install', '--disable-pip-version-check', *(part for name in repair_groups for part in ('-r', str(installed_runtime/name))))
    assert calls == [expected, ('site', python), ('-m', 'pip', 'check'), ('identity', installed_runtime)]
    assert tx.rollback()[0] is True
    assert (tx.venv/'package.py').read_text() == 'previous dependency'
    assert tx.cleanup()[0] is True


def test_failed_optional_repair_restores_previous_runtime_before_state_changes(installed_runtime, monkeypatch):
    import subprocess
    from tools import setup
    tx = setup_runtime.SetupRuntimeTransaction(installed_runtime, copy_reusable_runtime=True)
    original_id = tx.venv.stat().st_ino
    def fail_repair(command, **_kw):
        assert command[1:4] == ['-m', 'pip', 'install']
        (tx.venv/'package.py').write_text('failed candidate dependency', encoding='utf-8')
        raise subprocess.CalledProcessError(1,command)
    monkeypatch.setattr(setup,'run',fail_repair)
    monkeypatch.setattr(setup,'verify_installed_runtime',lambda *_a:pytest.fail('must not activate failed candidate'))
    with pytest.raises(subprocess.CalledProcessError):
        setup.prepare_setup_runtime(installed_runtime,tx,repair_groups=('requirements-openvino.txt',))
    assert tx.rollback()[0] is True
    assert tx.venv.stat().st_ino == original_id
    assert (tx.venv/'package.py').read_text() == 'previous dependency'
    assert (installed_runtime/'state/user.db').read_text() == 'user data'
    assert tx.cleanup()[0] is True
