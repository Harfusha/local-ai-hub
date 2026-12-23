import sqlite3
from contextlib import closing

import pytest

from local_ai_hub.resilience import RecoveryJournal


@pytest.mark.parametrize("code", [sqlite3.SQLITE_FULL, sqlite3.SQLITE_IOERR, sqlite3.SQLITE_READONLY])
def test_storage_failure_preserves_existing_recovery_journal(tmp_path, monkeypatch, code):
    path = tmp_path / "recovery.sqlite3"
    with closing(sqlite3.connect(path)) as connection, connection:
        connection.execute("CREATE TABLE preserved (value TEXT)")
        connection.execute("INSERT INTO preserved VALUES ('original')")
    original = path.read_bytes()

    def fail_schema(self):
        error = sqlite3.OperationalError("simulated storage failure")
        error.sqlite_errorcode = code
        raise error

    monkeypatch.setattr(RecoveryJournal, "_create_schema", fail_schema)
    journal = RecoveryJournal(tmp_path)
    assert journal._journal_unavailable is True
    assert path.read_bytes() == original
    assert not list(tmp_path.glob("recovery.corrupt-*.sqlite3"))
    assert not (tmp_path / "recovery.unavailable").exists()
