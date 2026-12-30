import sqlite3
import sys
from contextlib import closing

import pytest

from tests.test_setup_state_owner import _install_fixture, setup


@pytest.fixture
def current_state(tmp_path, monkeypatch):
    state = tmp_path / "state"
    state.mkdir()
    with closing(sqlite3.connect(state / "agent_state.sqlite")) as connection:
        connection.execute("CREATE TABLE sample(value TEXT)")
        connection.commit()
    (state / "rag.sqlite3").write_bytes(b"synthetic")
    version = setup._state_migrations_module.CURRENT_STATE_VERSION
    plan = {"status": "current", "version": version, "backups": []}
    monkeypatch.setattr(setup, "inspect_state_migration_path", lambda _: plan)
    monkeypatch.setattr(setup, "version_parts", lambda _: (8, 0, 0))
    from tools import embedding_reset
    monkeypatch.setattr(embedding_reset, "_reset_marker_present", lambda *_: True)
    monkeypatch.setattr(setup, "rag_index_fingerprint", lambda _: "expected")
    return state, plan


def test_current_state_is_verified_without_mutation(current_state):
    state, plan = current_state
    before = {p.name: p.read_bytes() for p in state.iterdir()}
    report = setup._verify_preservable_current_state(state, {})
    assert report["status"] == "preserved_current"
    assert report["version"] == plan["version"]
    assert report["embedding_reset"] == "already_applied"
    assert report["backups"] == []
    assert report["project_state_migration"]["status"] == "deferred_preserve_current_state"
    assert report["project_projection_ownership_migration"]["status"] == "deferred_preserve_current_state"
    assert {p.name: p.read_bytes() for p in state.iterdir()} == before


@pytest.mark.parametrize("kind", ["old", "incompatible", "replay", "legacy", "legacy_wal",
                                  "invalid_db", "reset_missing", "reset_mismatch"])
def test_preserve_refuses_unverified_state(current_state, monkeypatch, kind):
    state, plan = current_state
    if kind == "old":
        plan["version"] -= 1
    elif kind == "incompatible":
        plan["status"] = "incompatible"
    elif kind == "replay":
        plan["replay_from_version"] = plan["version"] - 1
    elif kind == "legacy":
        (state / "agent_state.sqlite3").write_bytes(b"legacy")
    elif kind == "legacy_wal":
        (state / "agent_state.sqlite3-wal").write_bytes(b"legacy")
    elif kind == "invalid_db":
        (state / "agent_state.sqlite").write_bytes(b"invalid")
    elif kind == "reset_missing":
        (state / "rag.sqlite3").unlink()
    else:
        from tools import embedding_reset
        monkeypatch.setattr(embedding_reset, "_reset_marker_present", lambda *_: False)
    before = {p.name: p.read_bytes() for p in state.iterdir()}
    with pytest.raises((ValueError, OSError, RuntimeError)):
        setup._verify_preservable_current_state(state, {})
    assert {p.name: p.read_bytes() for p in state.iterdir()} == before


@pytest.mark.parametrize("other", ["--full-reinstall", "--no-backup-existing-state",
                                   "--state-backup-parent"])
def test_preserve_cli_rejects_conflicting_options(monkeypatch, tmp_path, other):
    arguments = ["setup.py", "--preserve-current-state", other]
    if other == "--state-backup-parent":
        arguments.append(str(tmp_path))
    monkeypatch.setattr(sys, "argv", arguments)
    with pytest.raises(SystemExit) as error:
        setup.main()
    assert error.value.code == 2


def test_preserved_state_survives_failed_activation(tmp_path, monkeypatch):
    install = setup.install_managed_runtime
    observed = {}
    readiness_calls = []

    def install_preserving(args, config_source, config, install_dir, choices):
        state = tmp_path / "state"
        with closing(sqlite3.connect(state / "agent_state.sqlite")) as connection:
            connection.execute("CREATE TABLE sample(value TEXT)")
            connection.commit()
        (state / "rag.sqlite3").write_bytes(b"synthetic")
        observed.update({p.name: p.read_bytes() for p in state.iterdir() if p.is_file()})
        args.preserve_current_state = True
        monkeypatch.setattr(setup, "inspect_state_migration_path", lambda _: {
            "status": "current", "version": setup._state_migrations_module.CURRENT_STATE_VERSION})
        monkeypatch.setattr(setup, "version_parts", lambda _: (8, 0, 0))
        from tools import embedding_reset
        monkeypatch.setattr(embedding_reset, "_reset_marker_present", lambda *_: True)
        monkeypatch.setattr(setup, "rag_index_fingerprint", lambda _: "expected")
        monkeypatch.setattr(setup, "migrate_release_state", lambda *_a, **_kw: pytest.fail("state migration ran"))
        monkeypatch.setattr(setup._state_migrations_module, "restore_state_backup",
                            lambda *_a, **_kw: pytest.fail("state restore ran"))
        def fail_readiness(_install):
            readiness_calls.append(True)
            if len(readiness_calls) == 1:
                raise RuntimeError("injected readiness failure")
        monkeypatch.setattr(setup, "verify_service_ready", fail_readiness)
        return install(args, config_source, config, install_dir, choices)

    monkeypatch.setattr(setup, "install_managed_runtime", install_preserving)
    result = _install_fixture(tmp_path, monkeypatch, claim_initial_state=True, activation_should_succeed=False)
    assert result["result"] == 1
    assert result["activation_observations"] and not result["activation_observations"][0][0]
    assert len(readiness_calls) == 2  # Failed candidate, then restored runtime.
    assert (result["install"] / setup.INSTALL_MANIFEST_NAME).read_bytes() == result["previous_manifest"]
    for name, content in observed.items():
        assert (result["state"] / name).read_bytes() == content
    assert setup.read_state_owner_identity(result["state"]) == result["previous_owner"]
