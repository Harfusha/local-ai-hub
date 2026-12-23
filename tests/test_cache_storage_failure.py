import sqlite3
from contextlib import closing

import pytest

from local_ai_hub.cache import SQLiteCache


@pytest.mark.parametrize("code", [sqlite3.SQLITE_FULL, sqlite3.SQLITE_IOERR, sqlite3.SQLITE_READONLY])
def test_storage_failure_does_not_quarantine_healthy_cache(tmp_path, monkeypatch, code):
    path = tmp_path / "cache.sqlite3"
    with closing(sqlite3.connect(path)) as connection, connection:
        connection.execute("CREATE TABLE preserved (value TEXT)")
        connection.execute("INSERT INTO preserved VALUES ('original')")
    original = path.read_bytes()

    def fail():
        error = sqlite3.OperationalError("simulated storage failure")
        error.sqlite_errorcode = code
        raise error

    monkeypatch.setattr(SQLiteCache, "_create_schema", lambda self: fail())
    cache = SQLiteCache(path, "storage-failure-test")
    assert cache._safe(fail, None) is None
    assert path.read_bytes() == original
    assert not list(tmp_path.glob("cache.sqlite3.corrupt-*"))
