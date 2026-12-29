from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("local_ai_hub_setup_state_owner", ROOT / "tools" / "setup.py")
assert SPEC and SPEC.loader
setup = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(setup)


class _RuntimeTransaction:
    preserved_runtime = False
    def __init__(self, install_dir: Path, **_kwargs):
        self.backup = install_dir / "recovery" / ".venv"
        self.recovery = install_dir / "recovery"

    def prepare(self):
        pass

    def rollback(self):
        return True, "runtime restored"


def _install_fixture(
    tmp_path: Path,
    monkeypatch,
    *,
    fail_owner_restore: bool = False,
    install_identity_present: bool = True,
    activation_should_succeed: bool = True,
    opaque_backup: bool = False,
    claim_initial_state: bool = False,
):
    install = tmp_path / "install"
    state = tmp_path / "state"
    install.mkdir()
    state.mkdir()
    (install / "config.toml").write_text("[server]\n", encoding="utf-8")
    manifest_path = install / setup.INSTALL_MANIFEST_NAME
    previous_manifest = None
    if install_identity_present:
        manifest_path = setup.write_install_manifest(install)
        previous_manifest = manifest_path.read_bytes()
    if claim_initial_state:
        identity = setup.read_install_identity(install)
        assert identity is not None
        with setup.state_directory_lease(state) as lease:
            setup.transfer_state_owner(lease, expected_owner=None, new_owner=identity)
    (state / "service.managed").write_text("enabled\n", encoding="utf-8")
    (state / "previous-data.txt").write_text("before\n", encoding="utf-8")
    (state / "state_version.json").write_text('{"version": 3}\n', encoding="utf-8")
    previous_owner = setup.read_state_owner_identity(state)
    assert (previous_owner is not None) == claim_initial_state
    original_state = {
        path.name: path.read_bytes()
        for path in state.iterdir()
        if path.is_file()
    }

    backup = tmp_path / "verified-backup"
    backup.mkdir()
    (backup / "service.managed").write_text("enabled\n", encoding="utf-8")
    (backup / "previous-data.txt").write_text("before\n", encoding="utf-8")
    (backup / "state_version.json").write_text('{"version": 3}\n', encoding="utf-8")

    if claim_initial_state:
        owner_file = ".local-ai-hub-state-owner.json"
        (backup / owner_file).write_bytes((state / owner_file).read_bytes())
    config = {"server": {"state_dir": str(state)}, "setup": {}}
    stopped = []
    starts = []
    migration_reports = []
    args = SimpleNamespace(
        skip_companion_skills=True,
        full_reinstall=False,
        skip_service=False,
        non_interactive=True,
        confirm_full_reinstall=None,
        progress_events=False,
        skip_ollama_install=True,
        leave_managed_ollama_running=False,
        skip_model_pull=True,
    )

    monkeypatch.setattr(setup, "install_phase", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(setup, "log", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(setup, "venv_python", lambda _path: Path(sys.executable))
    monkeypatch.setattr(setup, "stop_existing_runtime", lambda *_args, **_kwargs: (stopped.append(True) is None, "stopped"))
    monkeypatch.setattr(setup, "inspect_state_migration_path", lambda _state: {
        "status": "ready", "version": 3,
        **({"opaque_external_model_links": True} if opaque_backup else {}),
    })
    monkeypatch.setattr(setup, "_has_existing_project_migration_state", lambda _state: False)
    monkeypatch.setattr(setup, "SetupRuntimeTransaction", _RuntimeTransaction)
    monkeypatch.setattr(setup, "prepare_state_migration_runtime", lambda _install: Path(sys.executable))
    monkeypatch.setattr(setup, "run", lambda command, **_kwargs: starts.append(command) or SimpleNamespace(returncode=0))
    monkeypatch.setattr(setup, "verify_installed_runtime", lambda *_args: None)
    monkeypatch.setattr(setup, "ensure_ollama_for_setup", lambda *_args, **_kwargs: True)
    monkeypatch.setattr(setup, "pull_ollama_models", lambda *_args: {})
    monkeypatch.setattr(setup, "provision_native_preprocessing_models", lambda *_args, **_kwargs: {})
    monkeypatch.setattr(setup, "llama_cpp_managed_selected", lambda *_args: False)
    monkeypatch.setattr(setup, "ensure_llama_cpp_for_setup", lambda *_args: True)
    monkeypatch.setattr(setup, "install_persistent_service", lambda *_args: True)
    monkeypatch.setattr(setup, "verify_service_ready", lambda *_args: None)
    monkeypatch.setattr(setup, "load_hub_config", lambda *_args, **_kwargs: config)
    monkeypatch.setattr(setup._state_migrations_module, "read_state_version", lambda _state: 3)
    monkeypatch.setattr(setup._state_migrations_module, "_verify_backup_manifest", lambda _backup: {})
    monkeypatch.setattr(
        setup,
        "migrate_release_state",
        lambda *_args, **_kwargs: {"status": "migrated", "version": 3, "backups": [str(backup)]},
    )
    monkeypatch.setattr(setup, "write_migration_failure_report",
                        lambda *_args, **kwargs: migration_reports.append(kwargs))
    monkeypatch.setattr(setup, "write_setup_failure_report", lambda *_args, **_kwargs: None)
    if fail_owner_restore:
        def fail_restore(_lease, _transfer):
            raise setup.InstallIdentityError("injected owner restore failure")

        monkeypatch.setattr(setup, "restore_state_owner", fail_restore)

    transfer_observations = []
    rollback_observations = []
    rollback_finish_errors = []
    activation_observations = []
    original_transfer = setup.transfer_state_owner

    def observe_transfer(lease, **kwargs):
        transfer_observations.append((lease.active, bool(stopped), kwargs.get("legacy_adoption_owner")))
        return original_transfer(lease, **kwargs)

    monkeypatch.setattr(setup, "transfer_state_owner", observe_transfer)

    def run_transaction(_install, _config_source, *, before_commit, after_swap, before_rollback, after_rollback):
        allowed, detail = before_commit()
        assert allowed, detail
        activation = after_swap()
        activation_observations.append(activation)
        assert activation[0] is activation_should_succeed, activation[1]
        rollback_allowed, rollback_detail = before_rollback()
        rollback_observations.append((rollback_allowed, rollback_detail))
        if rollback_allowed:
            try:
                after_rollback()
            except setup.InstallIdentityError as exc:
                # The real transaction retains recovery when its completion callback fails.
                rollback_finish_errors.append(str(exc))
        return False

    monkeypatch.setattr(setup, "copy_install_tree", run_transaction)
    result = setup.install_managed_runtime(args, install / "config.toml", config, install, {})
    return {
        "result": result,
        "install": install,
        "state": state,
        "backup": backup,
        "previous_manifest": previous_manifest,
        "previous_owner": previous_owner,
        "original_state": original_state,
        "stopped": stopped,
        "starts": starts,
        "activation_observations": activation_observations,
        "transfer_observations": transfer_observations,
        "rollback_observations": rollback_observations,
        "rollback_finish_errors": rollback_finish_errors,
        "migration_reports": migration_reports,
    }


def test_install_managed_runtime_claims_state_owner_under_lease_after_verified_stop(tmp_path, monkeypatch):
    outcome = _install_fixture(tmp_path, monkeypatch)

    assert outcome["result"] == 1
    assert outcome["transfer_observations"]
    lease_active, stop_verified, legacy_owner = outcome["transfer_observations"][0]
    assert lease_active is True
    assert stop_verified is True
    assert legacy_owner == setup.read_install_identity(outcome["install"])
    assert setup.read_state_owner_identity(outcome["state"]) is None
    assert outcome["rollback_finish_errors"] == ["restored service state ownership is unverified"]
    assert not any(command[-1:] == ["start"] for command in outcome["starts"])


def test_install_managed_runtime_rollback_restores_manifest_owner_and_state(tmp_path, monkeypatch):
    outcome = _install_fixture(tmp_path, monkeypatch)

    assert outcome["result"] == 1
    assert outcome["rollback_observations"]
    rollback_verified, rollback_detail = outcome["rollback_observations"][0]
    assert rollback_verified, rollback_detail
    assert (outcome["install"] / setup.INSTALL_MANIFEST_NAME).read_bytes() == outcome["previous_manifest"]
    assert setup.read_state_owner_identity(outcome["state"]) == outcome["previous_owner"] is None
    assert (outcome["state"] / "previous-data.txt").read_text(encoding="utf-8") == "before\n"
    assert (outcome["state"] / "service.managed").read_text(encoding="utf-8") == "enabled\n"
    assert outcome["rollback_finish_errors"] == ["restored service state ownership is unverified"]
    assert not any(command[-1:] == ["start"] for command in outcome["starts"])


def test_install_managed_runtime_rollback_restarts_matching_claimed_owner(tmp_path, monkeypatch):
    outcome = _install_fixture(tmp_path, monkeypatch, claim_initial_state=True)
    assert outcome["result"] == 1
    assert outcome["rollback_observations"][0][0] is True
    assert outcome["rollback_finish_errors"] == []
    assert setup.read_state_owner_identity(outcome["state"]) == outcome["previous_owner"]
    assert outcome["previous_owner"] is not None
    assert any(command[-1:] == ["start"] for command in outcome["starts"])


def test_install_managed_runtime_does_not_start_service_when_owner_rollback_is_unverified(tmp_path, monkeypatch):
    outcome = _install_fixture(tmp_path, monkeypatch, fail_owner_restore=True)

    assert outcome["result"] == 1
    assert outcome["transfer_observations"]
    rollback_verified, rollback_detail = outcome["rollback_observations"][0]
    assert rollback_verified is False
    assert "injected owner restore failure" in rollback_detail
    assert not any(command[-1:] == ["start"] for command in outcome["starts"])


def test_fresh_install_refuses_unowned_nonempty_state_without_starting_service(tmp_path, monkeypatch):
    outcome = _install_fixture(
        tmp_path,
        monkeypatch,
        install_identity_present=False,
        activation_should_succeed=False,
    )

    assert outcome["result"] == 1
    assert outcome["activation_observations"] == []
    assert outcome["rollback_observations"] == []
    assert outcome["stopped"] == []
    assert outcome["transfer_observations"] == []
    report, = outcome["migration_reports"]
    assert report["stage"] == "preflight"
    assert report["error"].reason_code == "state_owner_missing_prior_install"
    assert report["error"].state_owner_status == "legacy_unclaimed"
    assert setup.read_state_owner_identity(outcome["state"]) is None
    for name, content in outcome["original_state"].items():
        assert (outcome["state"] / name).read_bytes() == content
    assert not any(command[-1:] == ["start"] for command in outcome["starts"])
    assert not (outcome["install"] / setup.INSTALL_MANIFEST_NAME).exists()



def test_legacy_unclaimed_opaque_backup_refuses_before_service_stop(tmp_path, monkeypatch):
    outcome = _install_fixture(tmp_path, monkeypatch, opaque_backup=True)
    assert outcome["result"] == 1
    assert outcome["stopped"] == outcome["starts"] == []
    assert outcome["activation_observations"] == outcome["rollback_observations"] == []
    assert outcome["transfer_observations"] == []
    report, = outcome["migration_reports"]
    assert report["stage"] == "preflight"
    assert report["error"].reason_code == "state_backup_opaque_links_unsupported"
    assert report["error"].state_owner_status == "legacy_unclaimed"
    assert setup.read_state_owner_identity(outcome["state"]) is None
    assert (outcome["install"] / setup.INSTALL_MANIFEST_NAME).read_bytes() == outcome["previous_manifest"]
    for name, content in outcome["original_state"].items():
        assert (outcome["state"] / name).read_bytes() == content


def test_staged_state_migration_swaps_state_while_preserving_lease_exclusion(tmp_path):
    state = tmp_path / "state"
    state.mkdir()
    (state / "current.txt").write_text("candidate\n", encoding="utf-8")

    def migrate(staged_state):
        (staged_state / "migrated.txt").write_text("complete\n", encoding="utf-8")
        return "migrated"

    with setup.state_directory_lease(state, timeout=0.1) as lease:
        _backup, _warnings, result = setup._state_migrations_module._apply_staged_state_change(
            state, 6, migrate, lease=lease,
        )
        assert result == "migrated"
        assert lease.active is True
        assert lease.state_dir == state.resolve()
        with pytest.raises(TimeoutError, match="timed out acquiring state directory lease"):
            with setup.state_directory_lease(state, timeout=0.1):
                pytest.fail("staged state migration admitted a concurrent lease")
    assert (state / "migrated.txt").read_text(encoding="utf-8") == "complete\n"
    assert (state / "current.txt").read_text(encoding="utf-8") == "candidate\n"
