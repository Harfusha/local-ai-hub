import sqlite3
from contextlib import closing

import pytest

from local_ai_hub.sqlite_support import retry_busy, write_transaction


def test_busy_write_recovers_after_lock_release(tmp_path):
    database = tmp_path / "contended.sqlite3"
    with closing(sqlite3.connect(database, timeout=0.01, isolation_level=None)) as owner, closing(
        sqlite3.connect(database, timeout=0.01, isolation_level=None)
    ) as writer:
        owner.execute("CREATE TABLE records (value TEXT NOT NULL)")

        def persist():
            with write_transaction(writer) as connection:
                connection.execute("INSERT INTO records VALUES ('recovered')")

        owner.execute("BEGIN IMMEDIATE")
        try:
            with pytest.raises(sqlite3.OperationalError, match="locked"):
                with write_transaction(writer) as connection:
                    connection.execute("INSERT INTO records VALUES ('unexpected')")
            assert not writer.in_transaction
            degraded = retry_busy(
                persist, retries=2, base_delay_seconds=0, fallback_degraded=True,
            )
            assert degraded["error_code"] == "database_locked"
        finally:
            owner.rollback()

        retry_busy(persist, retries=2, base_delay_seconds=0)
        assert not writer.in_transaction
        assert owner.execute("SELECT value FROM records").fetchall() == [("recovered",)]
