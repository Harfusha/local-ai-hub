import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from local_ai_hub import diagnostics_export
from local_ai_hub.diagnostics_export import create_diagnostics_archive


def test_state_log_replacement_cannot_export_outside_state_root(tmp_path, monkeypatch):
    state = tmp_path / "state"
    state.mkdir()
    log = state / "hub.log"
    log.write_text("public fixture", encoding="utf-8")
    outside = tmp_path / "outside.log"
    outside.write_text("private fixture", encoding="utf-8")
    source = tmp_path / "hub"
    (source / "src" / "local_ai_hub").mkdir(parents=True)
    original_open = Path.open

    def redirected_open(path, *args, **kwargs):
        return original_open(outside if path == log else path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", redirected_open)
    with pytest.raises(ValueError, match="opened diagnostics source escapes approved root"):
        create_diagnostics_archive(state, source_root=source, temp_dir=tmp_path)


def test_sqlite_snapshot_rejects_redirected_connection(tmp_path, monkeypatch):
    root = tmp_path / "state"
    root.mkdir()
    source = root / "hub.sqlite3"
    outside = tmp_path / "outside.sqlite3"
    for path in (source, outside):
        with closing(sqlite3.connect(path)) as connection:
            connection.execute("CREATE TABLE fixture(value TEXT)")
    original_connect = diagnostics_export.connect_sqlite

    def redirected_connect(path, **kwargs):
        return original_connect(outside if path == source else path, **kwargs)

    monkeypatch.setattr(diagnostics_export, "connect_sqlite", redirected_connect)
    with pytest.raises(ValueError, match="SQLite diagnostics source changed"):
        diagnostics_export._snapshot_database(source, tmp_path / "snapshot.sqlite3", cancelled=None, approved_root=root)
    assert not (tmp_path / "snapshot.sqlite3").exists()


def test_sqlite_snapshot_includes_committed_wal_data(tmp_path):
    source = tmp_path / "hub.sqlite3"
    snapshot = tmp_path / "snapshot.sqlite3"
    with closing(sqlite3.connect(source)) as writer:
        assert writer.execute("PRAGMA journal_mode=WAL").fetchone()[0] == "wal"
        writer.execute("CREATE TABLE fixture(value TEXT)")
        writer.execute("INSERT INTO fixture VALUES ('committed')")
        writer.commit()
        diagnostics_export._snapshot_database(source, snapshot, cancelled=None, approved_root=tmp_path)
        with closing(sqlite3.connect(snapshot)) as reader:
            assert reader.execute("SELECT value FROM fixture").fetchall() == [("committed",)]
        assert writer.execute("SELECT value FROM fixture").fetchall() == [("committed",)]


@pytest.mark.parametrize("suffix", ["-wal", "-shm", "-journal"])
def test_sqlite_snapshot_rejects_nonregular_sidecar_before_connect(tmp_path, monkeypatch, suffix):
    source = tmp_path / "hub.sqlite3"
    with closing(sqlite3.connect(source)) as connection:
        connection.execute("CREATE TABLE fixture(value TEXT)")
    source.with_name(source.name + suffix).mkdir()

    def unexpected_connect(*args, **kwargs):
        pytest.fail("SQLite opened before sidecar validation")

    monkeypatch.setattr(diagnostics_export, "connect_sqlite", unexpected_connect)
    with pytest.raises(ValueError, match="SQLite diagnostics sidecar must be a regular file"):
        diagnostics_export._snapshot_database(source, tmp_path / "snapshot.sqlite3", cancelled=None, approved_root=tmp_path)
