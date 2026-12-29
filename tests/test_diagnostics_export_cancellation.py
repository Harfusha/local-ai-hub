"""Cancellation while streaming a SQLite snapshot into the encrypted archive."""

import sqlite3
from contextlib import closing, contextmanager
from types import SimpleNamespace

import pyzipper
import pytest

from local_ai_hub import diagnostics_export


def test_cancel_after_first_zip_chunk_removes_partial_archive_and_snapshot(tmp_path, monkeypatch):
    state = tmp_path / "state"
    state.mkdir()
    database = state / "telemetry.sqlite3"
    chunk_size = diagnostics_export._COPY_CHUNK_SIZE
    with closing(sqlite3.connect(database)) as connection, connection:
        connection.execute("CREATE TABLE events (payload BLOB)")
        connection.execute("INSERT INTO events VALUES (zeroblob(?))", (chunk_size * 3,))
    original = database.read_bytes()
    unrelated = tmp_path / "local-ai-hub-export-unrelated"
    unrelated.mkdir()
    sentinel = unrelated / "keep.txt"
    sentinel.write_bytes(b"untouched")

    zip_open = pyzipper.AESZipFile.open
    accepted = []
    writing = False

    @contextmanager
    def observe_member(archive, name, mode="r", **kwargs):
        nonlocal writing
        with zip_open(archive, name, mode, **kwargs) as stream:
            if name != "state/telemetry.sqlite3" or mode != "w":
                yield stream
                return

            def write(data):
                result = stream.write(data)
                accepted.append(len(data))
                return result

            writing = True
            try:
                yield SimpleNamespace(write=write)
            finally:
                writing = False

    def cancelled():
        if not writing or not accepted:
            return False
        snapshot, = tmp_path.glob("local-ai-hub-export-*/snapshot-*.sqlite3")
        assert snapshot.stat().st_size > sum(accepted)
        assert (snapshot.parent / "local-ai-hub-support.zip").is_file()
        return True

    monkeypatch.setattr(pyzipper.AESZipFile, "open", observe_member)
    with pytest.raises(RuntimeError, match="diagnostic export cancelled"):
        diagnostics_export.create_diagnostics_archive(
            state, source_root=tmp_path / "no-source", temp_dir=tmp_path, cancelled=cancelled,
        )

    assert accepted == [chunk_size]
    assert not writing
    assert list(tmp_path.glob("local-ai-hub-export-*")) == [unrelated]
    assert sentinel.read_bytes() == b"untouched"
    assert database.read_bytes() == original
