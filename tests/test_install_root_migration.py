from __future__ import annotations

from pathlib import Path

import pytest

from tools import setup


def _migration_fixture(tmp_path: Path):
    old_root = tmp_path / "checkout-install"
    source_root = tmp_path / "clean-source"
    state_dir = tmp_path / "existing-state"
    target = tmp_path / "managed-install"
    old_root.mkdir()
    source_root.mkdir()
    (old_root / "tools").mkdir()
    (old_root / "tools" / "service.py").write_text("# installed service\n", encoding="utf-8")
    (old_root / ".venv").mkdir()
    state_dir.mkdir()
    config = old_root / "config.toml"
    config.write_text(
        "[local_ai_hub]\nconfig_schema_version = 1\n"
        f'[setup]\ninstall_dir = "{old_root.as_posix()}"\ninstall_service = true\n'
        f'[server]\nstate_dir = "{state_dir.as_posix()}"\n'
        "[headless]\nenabled = true\n",
        encoding="utf-8",
    )
    setup.write_install_manifest(old_root)
    old_identity = setup.read_install_identity(old_root)
    with setup.state_directory_lease(state_dir) as lease:
        setup.transfer_state_owner(lease, expected_owner=None, new_owner=old_identity)
    (state_dir / "service.managed").write_text("managed fixture\n", encoding="utf-8")
    selected_config, cfg, selected_target = setup.select_config_source(config, target)
    return old_root, source_root, state_dir, target, config, old_identity, selected_config, cfg, selected_target


def test_install_root_migration_accepts_verified_owner_and_preserves_old_config(tmp_path):
    (old_root, source_root, state_dir, target, config, old_identity,
     selected_config, cfg, selected_target) = _migration_fixture(tmp_path)
    original_config = config.read_bytes()

    assert selected_config == config
    assert selected_target == target
    assert cfg["setup"]["install_dir"] == str(target)
    assert setup.validate_install_root_migration(
        old_root, selected_config, cfg, selected_target, source_root=source_root,
    ) == old_root
    assert setup.read_install_identity(old_root) == old_identity
    assert setup.read_state_owner_identity(state_dir) == old_identity
    assert config.read_bytes() == original_config
    assert not target.exists()


def test_install_root_migration_state_owner_transfer_is_cas_reversible(tmp_path):
    (old_root, _source_root, state_dir, _target, _config, old_identity,
     _selected_config, _cfg, _selected_target) = _migration_fixture(tmp_path)
    new_root = tmp_path / "new-managed-install"
    new_root.mkdir()
    setup.write_install_manifest(new_root)
    new_identity = setup.read_install_identity(new_root)

    with setup.state_directory_lease(state_dir) as lease:
        transfer = setup.transfer_setup_state_owner(
            lease, migration=True, previous_identity=old_identity,
            new_identity=new_identity, previous_owner=old_identity,
            state_was_empty=False, needs_legacy_adoption=False,
        )
        assert setup.read_state_owner_identity(state_dir) == new_identity
        setup.restore_state_owner(lease, transfer)

    assert setup.read_install_identity(old_root) == old_identity
    assert setup.read_state_owner_identity(state_dir) == old_identity


@pytest.mark.parametrize("occupied", ["file", "directory"])
def test_install_root_migration_refuses_any_existing_target(tmp_path, occupied):
    (old_root, source_root, _state_dir, target, _config, _identity,
     selected_config, cfg, selected_target) = _migration_fixture(tmp_path)
    if occupied == "file":
        target.write_text("user data", encoding="utf-8")
    else:
        target.mkdir()
        (target / "keep.txt").write_text("user data", encoding="utf-8")

    with pytest.raises(ValueError, match="target must not exist"):
        setup.validate_install_root_migration(
            old_root, selected_config, cfg, selected_target, source_root=source_root,
        )


def test_install_root_migration_refuses_state_owned_by_another_identity(tmp_path):
    (old_root, source_root, state_dir, target, _config, _identity,
     selected_config, cfg, selected_target) = _migration_fixture(tmp_path)
    foreign_root = tmp_path / "foreign-install"
    foreign_root.mkdir()
    setup.write_install_manifest(foreign_root)
    foreign_identity = setup.read_install_identity(foreign_root)
    with setup.state_directory_lease(state_dir) as lease:
        setup.transfer_state_owner(
            lease, expected_owner=setup.read_state_owner_identity(state_dir), new_owner=foreign_identity,
        )

    with pytest.raises(setup.StateMigrationPreflightError, match="different or unverifiable"):
        setup.validate_install_root_migration(
            old_root, selected_config, cfg, selected_target, source_root=source_root,
        )


def test_setup_routes_migration_to_new_target_without_replacing_source_config(tmp_path, monkeypatch):
    (old_root, source_root, state_dir, target, config, _identity,
     selected_config, _cfg, _selected_target) = _migration_fixture(tmp_path)
    original_config = config.read_bytes()
    monkeypatch.setattr(setup, "SOURCE_ROOT", source_root)
    monkeypatch.setattr(setup, "run_installation", lambda _args, source, cfg, install: (
        assert_config(source, cfg, install, selected_config, target, state_dir)
    ))

    monkeypatch.setattr(
        setup.sys, "argv",
        [
            "setup.py", "--config", str(config), "--install-dir", str(target),
            "--migrate-from", str(old_root), "--preserve-current-state",
            "--leave-managed-ollama-running", "--skip-model-pull", "--skip-ollama-install",
            "--skip-local-nlp-preload", "--skip-laya-runtime", "--non-interactive",
        ],
    )

    assert setup.main() == 0
    assert config.read_bytes() == original_config
    assert setup.read_state_owner_identity(state_dir) == _identity
    assert not target.exists()


def assert_config(source, cfg, install, expected_source, expected_target, expected_state):
    assert source == expected_source
    assert install == expected_target
    assert cfg["setup"]["install_dir"] == str(expected_target)
    assert Path(cfg["server"]["state_dir"]) == expected_state
    return 0


def test_setup_archives_incomplete_recovery_only_with_explicit_migration_flag(tmp_path, monkeypatch):
    (old_root, source_root, state_dir, target, config, _identity,
     _selected_config, _cfg, _selected_target) = _migration_fixture(tmp_path)
    recovery = old_root.with_name(f".{old_root.name}.auto-update-recovery")
    venv = recovery / ".venv"
    (venv / "Scripts").mkdir(parents=True)
    (venv / "Lib" / "site-packages").mkdir(parents=True)
    payload = venv / "Scripts" / "python.exe"
    payload.write_bytes(b"partial recovery bytes")
    monkeypatch.setattr(setup, "SOURCE_ROOT", source_root)
    monkeypatch.setattr(setup, "verify_migration_archive_preflight", lambda *_args: None)
    monkeypatch.setattr(setup, "run_installation", lambda *_args: 0)
    monkeypatch.setattr(
        setup.sys, "argv",
        [
            "setup.py", "--config", str(config), "--install-dir", str(target),
            "--migrate-from", str(old_root), "--archive-incomplete-recovery",
            "--preserve-current-state", "--leave-managed-ollama-running",
            "--skip-model-pull", "--skip-ollama-install", "--skip-local-nlp-preload",
            "--skip-laya-runtime", "--non-interactive",
        ],
    )

    assert setup.main() == 0
    archives = tuple(recovery.parent.glob(recovery.name + ".incomplete-*"))
    assert len(archives) == 1
    assert (archives[0] / ".venv" / "Scripts" / "python.exe").read_bytes() == b"partial recovery bytes"
    assert not recovery.exists()
    assert not target.exists()


def test_recovery_archive_preflight_accepts_only_matching_idle_install(tmp_path, monkeypatch):
    (old_root, _source_root, state_dir, _target, _config, identity,
     _selected_config, cfg, _selected_target) = _migration_fixture(tmp_path)

    class Client:
        def __init__(self, *, config_path, auto_start):
            assert config_path == str(old_root / "config.toml")
            assert auto_start is False

        def get(self, path, **_kwargs):
            if path == "/ready":
                return {"ready": True, "install_id": identity.install_id}
            assert path == "/api/status"
            return {
                "hub_online": True,
                "active_model": None,
                "scheduler": {
                    "switching": False,
                    "active_model": None,
                    "queued": 0,
                    "inflight": 0,
                    "inflight_background": 0,
                    "foreground_inflight": 0,
                    "background_queued": 0,
                    "foreground_queued": 0,
                    "pending_jobs_total": 0,
                    "active_batch_dispatched": 0,
                    "pending_jobs_truncated": False,
                    "pending_jobs": [],
                    "inflight_jobs": [],
                    "background_cpu": {"active_leases": 0},
                    "cpu_execution": {"inflight": 0, "preparing": False},
                    "background_gpu_lease": False,
                },
            }

        def close(self):
            pass

    monkeypatch.setattr("local_ai_hub.client.HubClient", Client)
    monkeypatch.setattr(setup, "_verify_preservable_current_state", lambda *_args: None)
    monkeypatch.setattr(
        setup, "state_directory_lease",
        lambda *_args, **_kwargs: pytest.fail("live preflight must not wait on the supervisor-owned state lease"),
    )

    setup.verify_migration_archive_preflight(old_root, state_dir, cfg, identity)


@pytest.mark.parametrize("failure", ["wrong_identity", "queued_work"])
def test_recovery_archive_preflight_rejects_identity_or_activity(tmp_path, monkeypatch, failure):
    (old_root, _source_root, state_dir, _target, _config, identity,
     _selected_config, cfg, _selected_target) = _migration_fixture(tmp_path)

    class Client:
        def __init__(self, **_kwargs):
            pass

        def get(self, path, **_kwargs):
            if path == "/ready":
                return {
                    "ready": True,
                    "install_id": "wrong-install" if failure == "wrong_identity" else identity.install_id,
                }
            scheduler = {
                "switching": False, "active_model": None, "queued": 0 if failure != "queued_work" else 1,
                "inflight": 0, "inflight_background": 0, "foreground_inflight": 0,
                "background_queued": 0, "foreground_queued": 0, "pending_jobs_total": 0,
                "active_batch_dispatched": 0, "pending_jobs_truncated": False, "pending_jobs": [],
                "inflight_jobs": [], "background_cpu": {"active_leases": 0},
                "cpu_execution": {"inflight": 0, "preparing": False}, "background_gpu_lease": False,
            }
            return {"hub_online": True, "active_model": None, "scheduler": scheduler}

        def close(self):
            pass

    monkeypatch.setattr("local_ai_hub.client.HubClient", Client)
    monkeypatch.setattr(setup, "_verify_preservable_current_state", lambda *_args: None)
    expected = "verified old Hub" if failure == "wrong_identity" else "queued or in-flight"
    with pytest.raises(RuntimeError, match=expected):
        setup.verify_migration_archive_preflight(old_root, state_dir, cfg, identity)
