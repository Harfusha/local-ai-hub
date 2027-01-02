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
