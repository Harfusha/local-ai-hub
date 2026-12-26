import sqlite3

import pytest

from local_ai_hub.monotonic_deadline import DeadlineExceededError, MonotonicDeadline, deadline_scope
from local_ai_hub.sqlite_support import connect_sqlite, retry_busy


def test_busy_retry_stops_when_parent_budget_expires():
    calls = []
    deadline = MonotonicDeadline.from_timeout(10)

    def busy():
        calls.append(1)
        deadline.shorten_to(MonotonicDeadline.from_timeout(0))
        raise sqlite3.OperationalError("database is locked")

    with deadline_scope(deadline), pytest.raises(DeadlineExceededError):
        retry_busy(busy, retries=5)
    assert calls == [1]


def test_connection_uses_parent_lock_wait_budget():
    with deadline_scope(MonotonicDeadline.from_timeout(0.5)):
        con = connect_sqlite(":memory:", timeout_seconds=5)
        try:
            assert 0 < con.execute("PRAGMA busy_timeout").fetchone()[0] <= 500
        finally:
            con.close()


def test_expired_deadline_does_not_open_database():
    with deadline_scope(MonotonicDeadline.from_timeout(0)), pytest.raises(DeadlineExceededError):
        connect_sqlite(":memory:")
