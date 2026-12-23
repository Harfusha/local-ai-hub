from __future__ import annotations

import json
from pathlib import Path

import pytest

from local_ai_hub.install_identity import (
    INSTALL_MANIFEST_NAME,
    read_state_owner_identity,
    state_directory_lease,
    transfer_state_owner,
)
from local_ai_hub.state_lifecycle import CURRENT_STATE_VERSION, write_state_version
from tools import update_install


PREVIOUS_VERSION = "8.2.1"
CANDIDATE_VERSION = "8.2.2"
INSTALL_ID = "update-install-owner-test"


def _write_install_manifest(install: Path) -> None:
    install.mkdir(parents=True, exist_ok=True)
    (install / INSTALL_MANIFEST_NAME).write_text(
        json.dumps(
            {
                "schema_version": 2,
                "product": "local-ai-hub",
                "install_id": INSTALL_ID,
                "install_root": str(install.resolve()),
                "managed_paths": [],
                "external_ownership": [],
            },
            sort_keys=True,
        ),
        encoding="utf-8",
    )


def _owner(install: Path):
    _write_install_manifest(install)
    from local_ai_hub.install_identity import read_install_identity

    return read_install_identity(install)


def _make_update_fixture(
    tmp_path: Path, monkeypatch, *, backup_enabled: bool = True, foreign_owner=None,
):
    source = tmp_path / "release"
    install = tmp_path / "install"
    state = tmp_path / "state"
    wheelhouse = tmp_path / "wheelhouse"
    recovery = tmp_path / "recovery"
    config = install / "config.toml"
    python = install / ".venv" / "python.exe"

    source.mkdir()
    for name in ("src", "skills", "tools", "plugins"):
        (source / name).mkdir()
    for name in ("src", "skills", "tools", "plugins"):
        (install / name).mkdir(parents=True)
    _owner(install)
    state.mkdir()
    if foreign_owner is not None:
        # Seed the foreign owner while directory is empty. The updater must
        # refuse to take this state even after a verified service stop.
        with state_directory_lease(state) as lease:
            transfer_state_owner(lease, expected_owner=None, new_owner=foreign_owner)
    (state / "service.managed").write_text("managed", encoding="utf-8")
    data = state / "agent_state.sqlite"
    data.write_bytes(b"pre-update-state\x00\x01")
    write_state_version(state, version=CURRENT_STATE_VERSION)
    config.write_text(
        "[local_ai_hub]\nconfig_schema_version = 1\n"
        f'[server]\nstate_dir = "{state.as_posix()}"\n'
        f"[setup]\nbackup_existing_configs = {'true' if backup_enabled else 'false'}\n",
        encoding="utf-8",
    )
    (install / "requirements-core.txt").write_text("", encoding="utf-8")
    python.parent.mkdir(parents=True, exist_ok=True)
    python.write_bytes(b"fixture python")

    monkeypatch.setattr(update_install, "configured_state", lambda _root: state)
    monkeypatch.setattr(update_install, "load_config", lambda *_args, **_kwargs: {
        "setup": {"backup_existing_configs": backup_enabled}
    })
    monkeypatch.setattr(update_install, "venv_python", lambda _venv: python)
    monkeypatch.setattr(update_install, "installed_version", lambda _root: PREVIOUS_VERSION)

    def stop_runtime(*_args, **_kwargs):
        (state / "service.disabled").write_text("disabled", encoding="utf-8")
        return True, "stopped"

    monkeypatch.setattr(update_install, "stop_existing_runtime", stop_runtime)
    monkeypatch.setattr(update_install, "install_runtime", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(update_install, "_release_crosses_embedding_reset_boundary", lambda *_args: False)
    monkeypatch.setattr(update_install, "write_install_report", lambda *_args, **_kwargs: None)
    from local_ai_hub import generated_assets

    monkeypatch.setattr(generated_assets, "validate_payload_replacement", lambda *_args, **_kwargs: None)
    from tools import agent_state_migration

    monkeypatch.setattr(
        agent_state_migration,
        "migrate_project_projection_ownership_on_update",
        lambda *_args, **_kwargs: {"status": "current"},
    )
    return source, install, state, wheelhouse, recovery, config, data


def _drive_update(
    monkeypatch, *, fail_start_version: str | None = None, foreign_owner=None,
):
    original_lease = state_directory_lease
    leases = []
    lease_state_dirs = []

    def capture_lease(state_dir, **kwargs):
        lease = original_lease(state_dir, **kwargs)
        leases.append(lease)
        lease_state_dirs.append(Path(state_dir).resolve())
        return lease

    monkeypatch.setattr(update_install, "state_directory_lease", capture_lease)
    events: list[str] = []
    backup_path: Path | None = None

    def migrate(state, **kwargs):
        nonlocal backup_path
        events.append("migrate")
        assert leases, "migration must run under a captured state lease"
        assert leases[-1].require_active(state) == state.resolve()
        assert kwargs["lease"].require_active(state) == state.resolve()
        assert kwargs["create_backup"] is True
        assert kwargs["backup_current"] is True
        assert read_state_owner_identity(state) is None
        backup_path = state.parent / "verified-state-backup"
        backup_path.write_bytes((state / "agent_state.sqlite").read_bytes())
        return {
            "status": "migrated",
            "version": CURRENT_STATE_VERSION,
            "backups": [str(backup_path)],
        }

    def restore_state(state, backup, *, lease):
        events.append("restore-state")
        assert lease.require_active(state) == state.resolve()
        assert Path(backup) == backup_path
        (state / "agent_state.sqlite").write_bytes(Path(backup).read_bytes())
        return None

    def start(_install, _python, version, **_kwargs):
        events.append("start-candidate" if version == CANDIDATE_VERSION else "start-previous")
        assert leases
        if version == CANDIDATE_VERSION:
            with pytest.raises(RuntimeError):
                leases[-1].require_active(lease_state_dirs[-1])
            if fail_start_version == version:
                raise RuntimeError("candidate readiness failed")
            assert read_state_owner_identity(lease_state_dirs[-1]) is not None
            (lease_state_dirs[-1] / "service.disabled").unlink(missing_ok=True)
        else:
            if foreign_owner is not None:
                pytest.fail("a runtime with a foreign state owner must not be restarted")
            assert read_state_owner_identity(lease_state_dirs[-1]) is None
            assert (lease_state_dirs[-1] / "agent_state.sqlite").read_bytes() == b"pre-update-state\x00\x01"
            (lease_state_dirs[-1] / "service.disabled").unlink(missing_ok=True)

    def replace_payload(_source, _install, _config, _files, **callbacks):
        stopped, detail = callbacks["before_commit"]()
        if not stopped:
            return False, detail
        try:
            activated = callbacks["after_swap"]()
        except (OSError, RuntimeError, ValueError) as exc:
            activated = (False, str(exc))
        if activated[0]:
            return True, activated[1]
        restored, restore_detail = callbacks["before_rollback"]()
        if restored:
            callbacks["after_rollback"]()
        return False, activated[1] or restore_detail

    monkeypatch.setattr(update_install, "run_state_migrations", migrate)
    monkeypatch.setattr(update_install, "restore_state_backup", restore_state)
    monkeypatch.setattr(update_install, "start_service", start)
    monkeypatch.setattr(update_install, "replace_install_payload", replace_payload)
    return events, leases, lease_state_dirs


def _run_update(tmp_path: Path, monkeypatch, *, backup_enabled: bool = True,
                fail_start_version: str | None = None, foreign_owner=None):
    source, install, state, wheelhouse, recovery, config, data = _make_update_fixture(
        tmp_path, monkeypatch, backup_enabled=backup_enabled, foreign_owner=foreign_owner,
    )
    events, leases, lease_state_dirs = _drive_update(
        monkeypatch, fail_start_version=fail_start_version, foreign_owner=foreign_owner,
    )
    result = update_install._activate_prepared(
        source, install, state, tmp_path / "wheel.whl", wheelhouse,
        CANDIDATE_VERSION, PREVIOUS_VERSION, CURRENT_STATE_VERSION, recovery, config,
    )
    return result, events, leases, lease_state_dirs, install, state, data


def test_update_claims_legacy_state_under_lease_and_releases_before_candidate_start(tmp_path, monkeypatch):
    result, events, leases, _lease_state_dirs, install, state, _data = _run_update(tmp_path, monkeypatch)

    assert result["success"] is True
    assert events == ["migrate", "start-candidate"]
    assert len(leases) == 1
    assert read_state_owner_identity(state) is not None
    assert read_state_owner_identity(state).install_root == install.resolve()


def test_update_candidate_start_failure_restores_state_and_legacy_owner_before_previous_start(
    tmp_path, monkeypatch,
):
    result, events, leases, _lease_state_dirs, _install, state, data = _run_update(
        tmp_path, monkeypatch, fail_start_version=CANDIDATE_VERSION,
    )

    assert result["success"] is False
    assert events == ["migrate", "start-candidate", "restore-state", "start-previous"]
    assert leases
    assert read_state_owner_identity(state) is None
    assert data.read_bytes() == b"pre-update-state\x00\x01"


def test_update_keeps_previous_service_stopped_when_state_owner_rollback_is_unverified(
    tmp_path, monkeypatch,
):
    # Simulate a restore helper that returns without restoring the captured
    # owner marker. The updater must detect the mismatch and keep both
    # runtimes stopped rather than restarting the previous version on state
    # whose ownership is unknown.
    monkeypatch.setattr(update_install, "restore_state_owner", lambda *_args: None)
    result, events, _leases, _lease_state_dirs, _install, state, _data = _run_update(
        tmp_path, monkeypatch, fail_start_version=CANDIDATE_VERSION,
    )

    assert result["success"] is False
    assert "restore-state" in events
    assert "start-previous" not in events
    assert (state / "service.disabled").is_file()
    assert read_state_owner_identity(state) is not None


def test_update_refuses_foreign_state_owner_before_state_migration(tmp_path, monkeypatch):
    foreign_install = tmp_path / "foreign-install"
    foreign_install.mkdir()
    from local_ai_hub.install_identity import INSTALL_MANIFEST_NAME, read_install_identity

    (foreign_install / INSTALL_MANIFEST_NAME).write_text(
        json.dumps({
            "schema_version": 2,
            "product": "local-ai-hub",
            "install_id": "foreign-install",
            "install_root": str(foreign_install.resolve()),
            "managed_paths": [],
            "external_ownership": [],
        }),
        encoding="utf-8",
    )
    foreign_owner = read_install_identity(foreign_install)
    result, events, _leases, _lease_state_dirs, _install, state, data = _run_update(
        tmp_path, monkeypatch, foreign_owner=foreign_owner,
    )

    assert result["success"] is False
    assert events == []
    assert read_state_owner_identity(state) == foreign_owner
    assert data.read_bytes() == b"pre-update-state\x00\x01"
    assert (state / "service.disabled").is_file()


def test_update_backs_up_legacy_state_even_when_optional_backups_are_disabled(tmp_path, monkeypatch):
    result, events, _leases, _lease_state_dirs, _install, state, data = _run_update(
        tmp_path, monkeypatch, backup_enabled=False,
    )

    assert result["success"] is True
    assert events == ["migrate", "start-candidate"]
    assert read_state_owner_identity(state) is not None
    assert data.read_bytes() == b"pre-update-state\x00\x01"
    assert not (state / "service.disabled").exists()
