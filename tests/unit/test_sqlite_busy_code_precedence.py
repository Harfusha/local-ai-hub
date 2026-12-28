"""Only genuine SQLite lock/busy codes authorize existing bounded retries."""
from __future__ import annotations

import sqlite3
from types import SimpleNamespace

import pytest

from local_ai_hub import http_server
from local_ai_hub.http_api_post import HttpPostHelpersMixin
from local_ai_hub.sqlite_support import is_busy_error, retry_busy


_MISSING = object()


@pytest.mark.parametrize(("cls", "code", "message", "busy", "storage"), (
    (sqlite3.OperationalError, sqlite3.SQLITE_BUSY, "fixture", True, False),
    (sqlite3.OperationalError, sqlite3.SQLITE_LOCKED, "fixture", True, False),
    (sqlite3.OperationalError, sqlite3.SQLITE_BUSY_RECOVERY, "fixture", True, False),
    (sqlite3.OperationalError, sqlite3.SQLITE_BUSY_SNAPSHOT, "fixture", True, False),
    (sqlite3.OperationalError, sqlite3.SQLITE_BUSY_TIMEOUT, "fixture", True, False),
    (sqlite3.OperationalError, sqlite3.SQLITE_LOCKED_SHAREDCACHE, "fixture", True, False),
    (sqlite3.OperationalError, sqlite3.SQLITE_LOCKED_VTAB, "fixture", True, False),
    (sqlite3.OperationalError, sqlite3.SQLITE_FULL, "private busy path", False, True),
    (sqlite3.OperationalError, sqlite3.SQLITE_IOERR, "private locked path", False, True),
    (sqlite3.OperationalError, sqlite3.SQLITE_IOERR_WRITE, "private locked path", False, True),
    (sqlite3.OperationalError, sqlite3.SQLITE_READONLY, "private busy path", False, True),
    (sqlite3.OperationalError, sqlite3.SQLITE_READONLY_CANTLOCK, "private locked path", False, True),
    (sqlite3.OperationalError, sqlite3.SQLITE_CORRUPT, "private locked path", False, False),
    (sqlite3.OperationalError, sqlite3.SQLITE_CONSTRAINT, "private busy path", False, False),
    (sqlite3.OperationalError, "5", "private locked path", False, False),
    (sqlite3.OperationalError, True, "private busy path", False, False),
    (sqlite3.OperationalError, -251, "private locked path", False, False),
    (sqlite3.OperationalError, 0, "private busy path", False, False),
    (sqlite3.OperationalError, _MISSING, "database is locked", True, False),
    (sqlite3.OperationalError, None, "database is busy", True, False),
    (sqlite3.OperationalError, _MISSING, "private error", False, False),
    (sqlite3.DatabaseError, sqlite3.SQLITE_BUSY, "private busy path", False, False),
    (RuntimeError, sqlite3.SQLITE_BUSY, "private locked path", False, False),
))
def test_typed_busy_precedence_controls_retry_and_claim_refusal(monkeypatch, cls, code, message, busy, storage):
    error = cls(message)
    if code is not _MISSING:
        error.sqlite_errorcode = code
    assert is_busy_error(error) is busy

    attempts = []

    def operation():
        attempts.append(1)
        if len(attempts) < 3:
            raise error
        return "fixture"

    if busy:
        assert retry_busy(operation, retries=3, base_delay_seconds=0, jitter=False) == "fixture"
        assert len(attempts) == 3
    else:
        try:
            retry_busy(operation, retries=3, base_delay_seconds=0, jitter=False)
        except Exception as observed:
            assert observed is error
        else:
            raise AssertionError("non-busy error should not be retried")
        assert len(attempts) == 1

    claims = []
    replies = []

    def begin(request_id, **kwargs):
        claims.append((request_id, kwargs))
        raise error

    recovery = SimpleNamespace(_journal_unavailable=False, _journal_unavailable_code=None, begin=begin)
    before = vars(recovery).copy()
    monkeypatch.setattr(http_server, "APP", SimpleNamespace(recovery=recovery))
    router = SimpleNamespace(
        _trace_request_id="fixture", _send=lambda status, receipt: replies.append((status, receipt)),
    )
    payload = {"action": "fixture"}
    assert HttpPostHelpersMixin._claim_recovery(router, "/api/fixture", payload) is False
    assert router._journal_finished is True
    assert claims == [("fixture", {"action": "/api/fixture", "payload": payload})]
    assert len(replies) == 1
    status, receipt = replies[0]
    assert status == 503 and receipt["success"] is False
    assert receipt["outcome_unknown"] is False
    assert receipt["retryable"] is busy and receipt["terminal"] is not busy
    assert receipt["error_code"] == ("request_journal_busy" if busy else "request_journal_error")
    if busy:
        assert receipt["retry_after_seconds"] == 1
    else:
        assert "retry_after_seconds" not in receipt
    if storage:
        assert receipt["journal_reason_code"] == "storage_unavailable"
    else:
        assert "journal_reason_code" not in receipt
    assert "private" not in repr(receipt)
    assert vars(recovery) == before
