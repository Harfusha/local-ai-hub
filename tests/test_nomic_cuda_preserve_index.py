"""Synthetic legacy/Nomic store preservation across setup and reset selection."""
from __future__ import annotations

from contextlib import closing
import hashlib
from pathlib import Path
import sqlite3
from types import SimpleNamespace

import pytest

from tools import embedding_reset as reset
from local_ai_hub.nomic_retrieval_config import nomic_cpu_index_filename, nomic_cuda_index_filename

LEGACY = "b" * 64
NOMIC = "a" * 64


def _db(path, fingerprint, marker=None):
    con = sqlite3.connect(path)
    try:
        con.execute("CREATE TABLE rag_meta(key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        con.execute("CREATE TABLE chunks(text TEXT, embedding TEXT, embedding_space TEXT)")
        con.execute("INSERT INTO rag_meta VALUES('index_fingerprint',?)", (fingerprint,))
        if marker is not None:
            con.execute("INSERT INTO rag_meta VALUES('embedding_reset_version',?)", (marker,))
        con.execute("INSERT INTO chunks VALUES('synthetic text','[0.1]','synthetic-space')")
        con.commit()
    finally:
        con.close()


def _make_state(root, *, selected=True, old_fingerprint=LEGACY,
                old_marker=reset.RESET_VERSION, new_fingerprint=NOMIC):
    _db(root / "rag.sqlite3", old_fingerprint, old_marker)
    con = sqlite3.connect(root / "cache.sqlite")
    try:
        con.execute("CREATE TABLE cache_entries(namespace TEXT, value_json TEXT)")
        con.execute("INSERT INTO cache_entries VALUES('embeddings','synthetic-vector')")
        con.execute("INSERT INTO cache_entries VALUES('commands','synthetic-record')")
        con.commit()
    finally:
        con.close()
    if selected:
        _db(root / nomic_cuda_index_filename(NOMIC), new_fingerprint)


def _file_digests(root):
    return {path.name: hashlib.sha256(path.read_bytes()).hexdigest()
            for path in root.iterdir() if path.is_file()}


def test_nomic_preserve_and_reset_guard_leave_both_indexes_and_cache_identical(tmp_path):
    _make_state(tmp_path)
    before = _file_digests(tmp_path)
    reset.verify_nomic_preserved_indexes(tmp_path, NOMIC)
    with pytest.raises(RuntimeError, match="retained Nomic"):
        reset.apply_embedding_reset(tmp_path, index_fingerprint=NOMIC, create_backup=False)
    assert reset.apply_embedding_reset(tmp_path, index_fingerprint=LEGACY, create_backup=False) == {
        "status": "already_applied", "backup": None}
    assert _file_digests(tmp_path) == before


@pytest.mark.parametrize("old_marker,old_fingerprint,new_fingerprint,selected", [
    (None, LEGACY, NOMIC, True), ("7.0", LEGACY, NOMIC, True),
    (reset.RESET_VERSION, NOMIC, NOMIC, True),
    (reset.RESET_VERSION, "not-a-fingerprint", NOMIC, True),
    (reset.RESET_VERSION, LEGACY, LEGACY, True),
    (reset.RESET_VERSION, LEGACY, NOMIC, False),
])
def test_nomic_preserve_refuses_wrong_or_missing_index_metadata(tmp_path, old_marker, old_fingerprint,
                                                               new_fingerprint, selected):
    _make_state(tmp_path, old_marker=old_marker, old_fingerprint=old_fingerprint,
                new_fingerprint=new_fingerprint, selected=selected)
    before = _file_digests(tmp_path)
    with pytest.raises(ValueError):
        reset.verify_nomic_preserved_indexes(tmp_path, NOMIC)
    assert _file_digests(tmp_path) == before


def test_legacy_only_reset_keeps_existing_behavior(tmp_path):
    _make_state(tmp_path, selected=False)
    legacy_next = "c" * 64
    result = reset.apply_embedding_reset(tmp_path, index_fingerprint=legacy_next, create_backup=False)
    assert result == {"status": "migrated", "backup": None}
    assert reset.verify_embedding_reset(tmp_path)
    with closing(sqlite3.connect(tmp_path / "rag.sqlite3")) as con:
        assert con.execute("SELECT text,embedding,embedding_space FROM chunks").fetchone() == (
            "synthetic text", "[]", "")
        assert con.execute("SELECT value FROM rag_meta WHERE key='index_fingerprint'").fetchone() == (legacy_next,)
    with closing(sqlite3.connect(tmp_path / "cache.sqlite")) as con:
        assert con.execute("SELECT namespace FROM cache_entries").fetchall() == [("commands",)]


def cpu_declaration():
    return {"nomic_cpu_retrieval": {
        "enabled": True, "model_dir": r"C:\AI\synthetic", "url": "http://127.0.0.1:19001",
        "runtime_fingerprint": "d" * 64, "cpu_capabilities_sha256": "e" * 64,
    }}


@pytest.mark.parametrize("dual", [False, True], ids=["cpu", "dual"])
def test_cpu_namespace_blocks_destructive_setup_and_update(monkeypatch, tmp_path, dual):
    from tools import setup, update_install
    from local_ai_hub import generated_assets

    cfg = cpu_declaration()
    if dual:
        cfg.update(explicit_declaration())
    def forbidden(*_args, **_kwargs):
        pytest.fail("destructive setup/update work started")
    monkeypatch.setattr(setup, "run_state_migrations", forbidden)
    expected_error = "cannot both be enabled" if dual else "preserve-current-state"
    with pytest.raises(ValueError, match=expected_error):
        setup.migrate_release_state(tmp_path, config=cfg)
    monkeypatch.setattr(setup, "install_phase", lambda *_: None)
    monkeypatch.setattr(setup, "log", lambda *_: None)
    monkeypatch.setattr(setup, "venv_python", forbidden)
    args = SimpleNamespace(skip_companion_skills=True, preserve_current_state=False, full_reinstall=True)
    assert setup.install_managed_runtime(args, tmp_path / "config.toml", cfg, tmp_path, {}) == 1
    args.preserve_current_state = True
    assert setup.install_managed_runtime(args, tmp_path / "config.toml", cfg, tmp_path, {}) == 1
    monkeypatch.setattr(generated_assets, "validate_payload_replacement", lambda *a, **k: None)
    monkeypatch.setattr(update_install, "read_install_identity", lambda *_: object())
    monkeypatch.setattr(update_install, "load_config", lambda *a, **k: cfg)
    monkeypatch.setattr(update_install, "venv_python", forbidden)
    recovery = tmp_path / "recovery"
    with pytest.raises(ValueError, match=expected_error):
        update_install._activate_prepared(
            tmp_path, tmp_path, tmp_path / "state", tmp_path / "candidate.whl", tmp_path,
            "8.2.2", "8.2.1", 8, recovery, tmp_path / "config.toml")
    assert not recovery.exists()


@pytest.mark.parametrize("suffix", ["", "-wal", "-shm", "-journal"])
def test_cpu_namespace_blocks_legacy_reset(tmp_path, suffix):
    _make_state(tmp_path, selected=False)
    (tmp_path / (nomic_cpu_index_filename(NOMIC) + suffix)).write_bytes(b"synthetic retained namespace")
    before = _file_digests(tmp_path)
    with pytest.raises(RuntimeError, match="retained Nomic"):
        reset.apply_embedding_reset(tmp_path, index_fingerprint=NOMIC, create_backup=False)
    assert _file_digests(tmp_path) == before


def test_setup_preserves_exact_cpu_namespace_not_cuda_lookalike(monkeypatch, tmp_path):
    from tools import setup

    _make_state(tmp_path, selected=False)
    _db(tmp_path / nomic_cpu_index_filename(NOMIC), NOMIC)
    with closing(sqlite3.connect(tmp_path / "agent_state.sqlite")) as con:
        con.execute("CREATE TABLE synthetic(id INTEGER)")
    (tmp_path / "pyproject.toml").write_text('[project]\nversion = "8.2.1"\n', encoding="utf-8")
    monkeypatch.setattr(setup, "SOURCE_ROOT", tmp_path)
    monkeypatch.setattr(setup, "inspect_state_migration_path", lambda _: {
        "status": "current", "version": setup._state_migrations_module.CURRENT_STATE_VERSION})
    monkeypatch.setattr(setup, "rag_index_fingerprint", lambda _: NOMIC)
    before = _file_digests(tmp_path)
    receipt = setup._verify_preservable_current_state(tmp_path, cpu_declaration())
    assert receipt["embedding_reset"] == "already_applied"
    assert _file_digests(tmp_path) == before
    (tmp_path / nomic_cpu_index_filename(NOMIC)).rename(tmp_path / nomic_cuda_index_filename(NOMIC))
    before = _file_digests(tmp_path)
    with pytest.raises(ValueError):
        setup._verify_preservable_current_state(tmp_path, cpu_declaration())
    assert _file_digests(tmp_path) == before


def explicit_declaration():
    return {"nomic_retrieval": {"enabled": True, "model_dir": r"C:\AI\synthetic",
                                "url": "http://127.0.0.1:19000"}}


def test_setup_requires_preserve_before_stop_or_conversion(monkeypatch, tmp_path):
    from tools import setup
    cfg = explicit_declaration()
    monkeypatch.setattr(setup, "run_state_migrations", lambda *a, **k: pytest.fail("state migration called"))
    with pytest.raises(ValueError, match="preserve-current-state"):
        setup.migrate_release_state(tmp_path, config=cfg)
    monkeypatch.setattr(setup, "install_phase", lambda *a, **k: None)
    monkeypatch.setattr(setup, "log", lambda *_: None)
    monkeypatch.setattr(setup, "perform_full_reinstall", lambda *a, **k: pytest.fail("reinstall called"))
    monkeypatch.setattr(setup, "stop_existing_runtime", lambda *a, **k: pytest.fail("stop called"))
    args = SimpleNamespace(skip_companion_skills=True, preserve_current_state=False, full_reinstall=True)
    assert setup.install_managed_runtime(args, tmp_path / "config.toml", cfg, tmp_path, {}) == 1


def test_setup_preserve_reads_distinct_old_and_nomic_metadata(monkeypatch, tmp_path):
    from tools import setup
    _make_state(tmp_path)
    con = sqlite3.connect(tmp_path / "agent_state.sqlite")
    try:
        con.execute("CREATE TABLE synthetic(id INTEGER)")
        con.commit()
    finally:
        con.close()
    (tmp_path / "pyproject.toml").write_text('[project]\nversion = "8.2.1"\n', encoding="utf-8")
    monkeypatch.setattr(setup, "SOURCE_ROOT", tmp_path)
    monkeypatch.setattr(setup, "inspect_state_migration_path", lambda _: {
        "status": "current", "version": setup._state_migrations_module.CURRENT_STATE_VERSION})
    monkeypatch.setattr(setup, "rag_index_fingerprint", lambda _: NOMIC)
    before = _file_digests(tmp_path)
    receipt = setup._verify_preservable_current_state(tmp_path, explicit_declaration())
    assert receipt["status"] == "preserved_current" and receipt["embedding_reset"] == "already_applied"
    assert receipt["embedding_reset_backup"] is None
    assert _file_digests(tmp_path) == before
    for legacy_config in ({}, {"nomic_retrieval": {"enabled": False}}):
        monkeypatch.setattr(setup, "rag_index_fingerprint", lambda _: LEGACY)
        assert setup._verify_preservable_current_state(tmp_path, legacy_config) == receipt
        assert _file_digests(tmp_path) == before


@pytest.mark.parametrize("suffix", ["-wal", "-shm", "-journal"])
def test_partial_nomic_namespace_sidecar_blocks_destructive_legacy_reset(tmp_path, suffix):
    _make_state(tmp_path, selected=False)
    (tmp_path / (nomic_cuda_index_filename(NOMIC) + suffix)).write_bytes(b"synthetic partial")
    before = _file_digests(tmp_path)
    with pytest.raises(RuntimeError, match="retained Nomic"):
        reset.apply_embedding_reset(tmp_path, index_fingerprint=NOMIC, create_backup=False)
    assert _file_digests(tmp_path) == before


def test_automatic_updater_refuses_nomic_before_recovery_or_stop(monkeypatch, tmp_path):
    from tools import update_install
    from local_ai_hub import generated_assets
    monkeypatch.setattr(generated_assets, "validate_payload_replacement", lambda *a, **k: None)
    monkeypatch.setattr(update_install, "read_install_identity", lambda *_: object())
    cfg = explicit_declaration()
    monkeypatch.setattr(update_install, "load_config", lambda *a, **k: cfg)
    class reached_normal_path(Exception):
        pass
    def normal_path(*args):
        raise reached_normal_path
    monkeypatch.setattr(update_install, "venv_python", normal_path)
    recovery = tmp_path / "recovery"
    def attempt():
        return update_install._activate_prepared(
            tmp_path, tmp_path, tmp_path / "state", tmp_path / "candidate.whl", tmp_path,
            "8.2.2", "8.2.1", 8, recovery, tmp_path / "config.toml")
    with pytest.raises(ValueError, match="preserve-current-state"):
        attempt()
    assert not recovery.exists()
    for previous_cfg in ({}, {"nomic_retrieval": {"enabled": False}}):
        cfg = previous_cfg
        with pytest.raises(reached_normal_path):
            attempt()
        assert not recovery.exists()
